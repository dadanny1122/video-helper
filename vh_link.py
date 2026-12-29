"""手機連動（P7-1，docs/link/00-手機電腦一套.md）：同一個 Wi-Fi 裡，手機 App 把影片交給這台電腦下載，看得到進度。

預設關閉。打開後：
  1. 只聽家裡網路的網卡（192.168.x、10.x、172.16～31.x）；對方也要是這些位址，公網位址一律不收
  2. 全程加密（TLS 1.2 以上）。電腦有自己的金鑰，手機配對時記住它的指紋，之後指紋不對就不連（擋假電腦）
  3. 配對：手機先交出「承諾值」，兩邊再交換隨機數，各自算出 6 位數。中間有人冒充的話，兩邊的號碼會不一樣；
     承諾值讓他沒辦法先試再改，只能碰運氣（一百萬分之一）。號碼由使用者看著手機、在電腦上輸入
  4. 之後每個請求都由手機晶片裡的私鑰簽章（拿不出來、複製不走）；電腦只存公鑰，設定檔被偷走也冒充不了手機
  5. 只能做三件事：加入支援網站的影片、看「這支手機自己送的」進度、取消自己的配對。不能改設定、不能刪檔
     在電腦上另外允許的手機（P7-2，vh_watch.py），還能看「下載完成的影片」；看不到檔案位置，只能寫「看到第幾秒」（P7-3）
  6. 每條連線自己一個執行緒握手、有時間上限：連上來不說話的人卡不住別人

協定的固定答案在 docs/link/vectors.json，電腦版和 Android 的測試用同一份。
"""
import base64
import binascii
import ctypes
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import uuid
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler

import vh_inbox
import vh_watch
from nexus.master.ratelimit import RateLimiter
from nexus.net import guard, sites

log = logging.getLogger("video_helper")

PROTOCOL = 1
PORTS = tuple(range(47341, 47346))
FIND_PORT = 47341                       # UDP：手機用廣播找電腦（電腦的位址會變）
PAIR_SECONDS = 300
PAIR_MAX_STARTS = 10                    # 一次配對最多接受幾次嘗試（冒充的人能碰運氣的次數）
PAIR_MAX_FAILS = 5
MAX_PHONES = 5
MAX_BODY = 16 * 1024
MAX_CONNS, MAX_CONNS_PER_IP = 32, 8
REQUEST_SECONDS = 30                    # 從等請求到收完，最多這麼久
HANDSHAKE_SECONDS = 10
SKEW_MS = 5 * 60_000
BORN_SLACK_MS = 50                        # 推算「這次啟動的時間」的時鐘誤差（見 authenticate）
MAX_JOBS = 200
LIMITS = {"any": (240, 60), "pair": (30, 60), "wait": (120, 60), "send": (30, 60), "find": (60, 60), "seen": (60, 60),
          "media": (600, 60)}                   # 看影片：一塊 1 MB，一分鐘 600 塊＝約 80 Mbps
MAX_WATCHERS, WATCH_SECONDS = 2, 20     # 最多幾支手機同時看；多久沒來拿就算沒在看
LAN = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
STATUS = {"讀取中": "reading", "等待中": "waiting", "下載中": "running", "暫停": "paused", "等重試": "retry",
          "需要處理": "action", "失敗": "failed", "完成": "done", "取消": "cancelled"}
_NONCE = re.compile(r"[A-Za-z0-9_-]{22}")
_HEX32, _HEX64 = re.compile(r"[0-9a-f]{32}"), re.compile(r"[0-9a-f]{64}")
_BIDI = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")


# ---------- 協定（跟 Android 一樣的算法；docs/link/vectors.json）----------

def _sha(*parts) -> str:
    return hashlib.sha256("|".join(parts).encode("ascii")).hexdigest()


def commit_of(phone_fp, phone_nonce):
    return _sha("vhlink-commit", phone_fp, phone_nonce)


def code_of(server_fp, phone_fp, phone_nonce, server_nonce):
    """兩邊各自算的 6 位數；電腦指紋、手機指紋、兩個隨機數任何一個不同，號碼就不同"""
    return f"{int(_sha('vhlink-code', server_fp, phone_fp, phone_nonce, server_nonce)[:16], 16) % 1_000_000:06d}"


def find_tag(server_fp, nonce):
    return _sha("vhlink-find", server_fp, nonce)[:32]


def signed_text(server_fp, method, path, time_ms, nonce, body: bytes) -> bytes:
    """手機要簽的內容；含電腦指紋，所以給 A 電腦的請求不能拿去給 B 電腦用"""
    return "\n".join(("vhlink1", server_fp, method, path, str(time_ms), nonce, hashlib.sha256(body).hexdigest())).encode("utf-8")


def is_lan(ip) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and any(a in n for n in LAN)


def lan_addresses() -> list:
    """這台電腦在家裡網路的位址（不用 getaddrinfo：不要混進「連過哪些網站」的紀錄）"""
    out = set()
    try:
        out.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:                                     # 平常上網用的那張網卡（UDP connect 不會真的送東西出去）
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            out.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted((a for a in out if is_lan(a)), key=lambda a: (not a.startswith("192.168."), a))


# ---- Windows 把目前的網路當成「公用」還是「私人」（防火牆預設只放行私人網路）----

class _IpString(ctypes.Structure):
    pass


_IpString._fields_ = [("next", ctypes.POINTER(_IpString)), ("ip", ctypes.c_char * 16), ("mask", ctypes.c_char * 16),
                      ("context", ctypes.c_uint32)]


class _Adapter(ctypes.Structure):       # IP_ADAPTER_INFO，只寫到用得到的欄位
    pass


_Adapter._fields_ = [("next", ctypes.POINTER(_Adapter)), ("combo", ctypes.c_uint32), ("name", ctypes.c_char * 260),
                     ("desc", ctypes.c_char * 132), ("alen", ctypes.c_uint32), ("addr", ctypes.c_ubyte * 8),
                     ("index", ctypes.c_uint32), ("type", ctypes.c_uint32), ("dhcp", ctypes.c_uint32),
                     ("current", ctypes.c_void_p), ("ips", _IpString), ("gateways", _IpString)]


def _chain(node):
    while True:
        yield node.ip.decode("ascii", "replace")
        if not node.next:
            return
        node = node.next.contents


def _adapters() -> dict:
    """網卡編號 → 位址；只算有閘道的（真的接到路由器）。VMware 這類虛擬網卡沒有閘道，常被當成公用，不能算"""
    fn = ctypes.WinDLL("iphlpapi").GetAdaptersInfo
    size = ctypes.c_ulong(0)
    fn(None, ctypes.byref(size))
    if not size.value:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    if fn(buf, ctypes.byref(size)):
        return {}
    out, a = {}, ctypes.cast(buf, ctypes.POINTER(_Adapter)).contents
    while True:
        if any(g not in ("", "0.0.0.0") for g in _chain(a.gateways)):
            out[uuid.UUID(a.name.decode("ascii"))] = [ip for ip in _chain(a.ips) if ip not in ("", "0.0.0.0")]
        if not a.next:
            return out
        a = a.next.contents


def _com(ptr, slot, *args):
    """叫 COM 介面的第 slot 個函式；回傳 HRESULT"""
    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *(type(a) for a in args))(table[slot])(ptr, *args)


def _categories() -> dict:
    """網卡編號 → 0 公用／1 私人／2 網域（Windows 的 INetworkListManager，不用系統管理員、不開別的程式）"""
    ole = ctypes.WinDLL("ole32")
    ole.CoCreateInstance.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_void_p]
    out, held = {}, []

    def take(ptr, slot):
        """叫一個「把結果放在最後一個參數」的函式，拿到的介面記下來，最後一起放掉"""
        p = ctypes.c_void_p()
        if _com(ptr, slot, ctypes.cast(ctypes.byref(p), ctypes.c_void_p)) != 0 or not p.value:
            return None
        held.append(p)
        return p

    started = ole.CoInitializeEx(None, 0) in (0, 1)
    try:
        m = ctypes.c_void_p()
        if ole.CoCreateInstance(uuid.UUID("DCB00C01-570F-4A9B-8D69-199FDBA5723B").bytes_le, None, 0x17,
                                uuid.UUID("DCB00000-570F-4A9B-8D69-199FDBA5723B").bytes_le, ctypes.byref(m)) or not m.value:
            return {}
        held.append(m)
        conns = take(m, 9)                                    # GetNetworkConnections
        while conns:
            conn, n = ctypes.c_void_p(), ctypes.c_uint32(0)
            if _com(conns, 8, ctypes.c_uint32(1), ctypes.cast(ctypes.byref(conn), ctypes.c_void_p),       # Next
                    ctypes.cast(ctypes.byref(n), ctypes.c_void_p)) != 0 or not conn.value:
                break
            held.append(conn)
            guid, cat = ctypes.create_string_buffer(16), ctypes.c_int(-1)
            net = take(conn, 7)                               # GetNetwork
            if (net and _com(conn, 12, ctypes.cast(guid, ctypes.c_void_p)) == 0               # GetAdapterId
                    and _com(net, 18, ctypes.cast(ctypes.byref(cat), ctypes.c_void_p)) == 0):   # GetCategory
                out[uuid.UUID(bytes_le=guid.raw)] = cat.value
        return out
    finally:
        for p in reversed(held):
            _com(p, 2)                                        # Release
        if started:
            ole.CoUninitialize()


def public_addresses() -> set:
    """這台電腦的位址裡，Windows 當成「公用網路」的；問不到就當作沒有（只是用來提醒，不能擋住配對）"""
    if sys.platform != "win32":
        return set()
    try:
        cats = _categories()
        return {ip for g, ips in _adapters().items() if cats.get(g) == 0 for ip in ips if is_lan(ip)}
    except Exception as e:
        log.info("手機連動：問不到網路類型（%s）", type(e).__name__)
        return set()


def clean_name(s, fallback):
    s = _BIDI.sub("", str(s or ""))
    return "".join(c for c in s if c.isprintable()).strip()[:40] or fallback


def check_job(url, media):
    """網址都要是支援的網站（https、443、沒有帳密、不是 IP），影片位址要跟網頁同一個網站；不對回傳代碼"""
    try:
        page = guard.static_check(url, kind="page")
        if not media:
            return None
        host = guard.static_check(media, kind="any")
    except guard.NetBlocked as e:
        return e.code
    return None if sites.site_name(page) == sites.site_name(host) else "NET_OTHER_SITE"


class LinkError(Exception):
    def __init__(self, status, code, **more):
        super().__init__(code)
        self.status, self.body = status, {"error": code, **more}


# ---------- 電腦的身分 ----------

class Identity:
    """電腦自己的金鑰和憑證（私鑰用 Windows DPAPI 保護）。手機認的是公鑰指紋，不是憑證上寫的名字"""

    def __init__(self, folder):
        from nexus.identity.keystore import KeyStore
        self.dir, self.fresh = folder, False
        self.ks = KeyStore(folder)
        self.cert_path = os.path.join(folder, "server.crt")
        try:
            self.fp = self._load()
        except Exception as e:               # 沒有，或換了 Windows 帳號解不開 → 做新的（手機要重新配對）
            if self.ks.exists("server"):
                log.warning("手機連動：原本的金鑰讀不到（%s），換一把新的，手機要重新配對", type(e).__name__)
            self._make()
            self.fp, self.fresh = self._load(), True

    def _load(self):
        from nexus.identity import certs
        key = self.ks.load_private_key("server")
        with open(self.cert_path, encoding="utf-8") as f:
            cert = certs.load_cert(f.read())
        fp = certs.public_key_fingerprint(cert.public_key())
        if fp != certs.public_key_fingerprint(key.public_key()):
            raise ValueError("憑證和金鑰不是一對")
        return fp

    def _make(self):
        import datetime as dt

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.x509.oid import NameOID

        from nexus.identity import certs
        key = certs.new_key()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "local")])      # 不寫電腦名稱、不寫是什麼程式
        now = dt.datetime.now(dt.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True).sign(key, hashes.SHA256()))
        self.ks.save_private_key("server", key)
        with open(self.cert_path, "w", encoding="utf-8") as f:
            f.write(certs.pem(cert))

    def tls(self):
        from nexus.core.tls import stdlib_ssl_context
        keyfile, pw = self.ks.key_pem_path_and_password("server")

        def cfg(ctx):
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(self.cert_path, keyfile, password=pw)
        return stdlib_ssl_context(ssl.PROTOCOL_TLS_SERVER, cfg)


# ---------- 服務 ----------

class LinkServer:
    """settings：要有 link_phones（{編號: {name, pub, paired, last, uses}}）和 save()
    on_job(ticket, url, height, media)、get_status(ticket)：跟瀏覽器連動用的一樣，在連線的執行緒裡呼叫"""

    def __init__(self, settings, folder, version, on_job, get_status, pc_name=None, addresses=lan_addresses, ports=PORTS,
                 find_port=FIND_PORT, limits=None, shelf=None, inbox=None):
        self.shelf, self.watching = shelf, {}               # 正在看的：手機編號 → (影片編號, 上次來拿的時間)
        self.settings, self.folder, self.version = settings, folder, version
        self.on_job, self.get_status = on_job, get_status
        self.pc_name = clean_name(pc_name or socket.gethostname(), "PC")
        self.addresses, self.ports, self.find_port = addresses, ports, find_port
        self.limiter = RateLimiter(limits or LIMITS)
        self.lock = threading.RLock()
        self.identity = self.ctx = self.port = None
        self.listeners = {}                 # 位址 → socket
        self.udp = None
        self.conns = {}                     # 編號 → [socket, ip, 期限, 手機編號]
        self.nonces = {}                    # 手機編號 → {nonce: 時間}
        self.born = time.monotonic()        # nonces 只記得住這一次啟動以後的
        self.inbox = inbox                  # 收件匣（vh_inbox.py）：寫進硬碟才回 ok
        self.jobs = inbox.phone_jobs() if inbox else {}     # 手機編號 → {ticket: {"id", "at"}}
        self.send_lock = threading.Lock()   # 收件一次一筆：同一筆同時來兩次，第二次要等第一次寫進硬碟
        self.pair_until, self.pair_starts, self.pair_fails, self.sessions = 0.0, 0, 0, {}
        self.pair_note = ""
        self._stop = threading.Event()

    # ---- 開關 ----
    @property
    def running(self):
        return self.port is not None

    def start(self):
        with self.lock:
            if self.running:
                return self.port
            addrs = self.addresses()
            if not addrs:
                raise RuntimeError("這台電腦沒有連到家裡的網路（找不到 192.168、10、172.16～31 開頭的位址）")
            self.identity = Identity(self.folder)
            if self.identity.fresh and self.phones():
                self._save_phones({})
            if self.shelf:
                self.shelf.seen.keep(phones=self.phones())
            if self.inbox:
                self.inbox.keep(self.phones())
            self.ctx = self.identity.tls()
            self._stop = threading.Event()
            for port in self.ports:
                try:
                    self.listeners = {a: self._listen(a, port) for a in addrs}
                except OSError:
                    self._close_listeners()
                    continue
                self.port = port
                break
            else:
                raise RuntimeError(f"連接埠 {self.ports[0]}～{self.ports[-1]} 都被占用")
            for s in self.listeners.values():
                self._spawn(self._accept, s, self._stop)
            self._open_udp()
            self._spawn(self._watch, self._stop)
            log.info("手機連動：開啟，埠 %d，%d 張網卡", self.port, len(self.listeners))
            return self.port

    def stop(self):
        with self.lock:
            was, self.port = self.running, None
            self._stop.set()
            self._close_listeners()
            if self.udp:
                self._end(self.udp)
                self.udp = None
            self.close_pairing()
            conns = list(self.conns.values())
        for c in conns:
            self._cut(c[0])
        if was:
            log.info("手機連動：關閉")

    @staticmethod
    def _spawn(fn, *a):
        threading.Thread(target=fn, args=a, name="vh-link", daemon=True).start()

    @staticmethod
    def _listen(addr, port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Windows 的 REUSEADDR 會讓別的程式搶走同一個埠 → 用 EXCLUSIVEADDRUSE
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if sys.platform == "win32" else socket.SO_REUSEADDR, 1)
            s.bind((addr, port))
            s.listen(32)
            s.settimeout(1)
        except OSError:
            s.close()
            raise
        return s

    def _close_listeners(self):
        for s in self.listeners.values():
            self._end(s)
        self.listeners = {}

    def _watch(self, stop):
        """每 5 秒：切掉拖太久的連線；電腦換了位址（重新連 Wi-Fi）就跟著換"""
        n = 0
        while not stop.wait(5):
            n += 1
            if self.udp is None:                              # 剛才被占用（例如關掉馬上再打開）→ 再試，不然手機一直找不到
                with self.lock:
                    if not stop.is_set():
                        self._open_udp()
            now = time.monotonic()
            with self.lock:
                late = [c[0] for c in self.conns.values() if c[2] < now]
            for s in late:
                self._cut(s)
            if n % 2:
                continue
            try:
                want = set(self.addresses())
            except Exception:
                continue
            with self.lock:
                if stop.is_set():
                    return
                for a in set(self.listeners) - want:
                    self._end(self.listeners.pop(a))
                for a in want - set(self.listeners):
                    try:
                        self.listeners[a] = self._listen(a, self.port)
                    except OSError:
                        continue
                    self._spawn(self._accept, self.listeners[a], stop)

    # ---- 連線 ----
    def _accept(self, lst, stop):
        while not stop.is_set():
            try:
                s, addr = lst.accept()
            except socket.timeout:
                continue
            except OSError:
                if stop.is_set() or lst.fileno() < 0:
                    return
                time.sleep(0.2)
                continue
            ip = addr[0]
            with self.lock:
                same = sum(c[1] == ip for c in self.conns.values())
                ok = (is_lan(ip) or ip.startswith("127.")) and len(self.conns) < MAX_CONNS and same < MAX_CONNS_PER_IP
                if ok:
                    key = object()
                    self.conns[key] = [s, ip, time.monotonic() + HANDSHAKE_SECONDS, None]
            if not ok:
                s.close()
                continue
            self._spawn(self._serve, key, s, ip)

    def _serve(self, key, raw, ip):
        """每條連線自己的執行緒：握手也在這裡做，慢的人只卡住自己"""
        s = raw
        try:
            raw.settimeout(HANDSHAKE_SECONDS)
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)       # 不然標頭和內容分兩次送，常常會卡 40 毫秒
            s = self.ctx.wrap_socket(raw, server_side=True, do_handshake_on_connect=False)
            with self.lock:
                self.conns[key][0] = s
            s.do_handshake()
            s.settimeout(REQUEST_SECONDS)
            _Handler(s, (ip, 0), self, key)
        except Exception as e:                # 斷線、握手失敗：不寫日誌（別人亂連就會洗版）
            log.debug("手機連動：連線結束 %s", type(e).__name__)
        finally:
            with self.lock:
                self.conns.pop(key, None)
            try:
                s.close()
            except OSError:
                pass

    @staticmethod
    def _cut(s):
        try:
            socket.socket.shutdown(s, socket.SHUT_RDWR)      # 不經過 SSLSocket.shutdown：它會動到別的執行緒正在用的狀態
        except OSError:
            pass

    @classmethod
    def _end(cls, s):
        """關掉聽的 socket：先叫醒正在等的執行緒，埠才會馬上放開（不然最多要再等 1 秒，馬上重開就會換到別的埠）"""
        cls._cut(s)
        s.close()

    # ---- 找電腦（UDP）----
    def _open_udp(self):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            u.bind(("0.0.0.0", self.find_port))              # 廣播只有這樣收得到；內容不對、不是家裡網路的一律不回
            u.settimeout(1)
        except OSError:
            u.close()
            log.debug("手機連動：自動尋找用的埠被占用，等一下再試")
            return
        self.udp = u
        self._spawn(self._find_loop, u, self._stop)

    def _find_loop(self, u, stop):
        while not stop.is_set():
            try:
                data, addr = u.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                if stop.is_set() or u.fileno() < 0:
                    return
                time.sleep(0.05)                              # Windows：對方關掉後會收到 WSAECONNRESET，不是真的壞掉
                continue
            try:
                r = self.find_reply(data, addr[0])
                if r:
                    u.sendto(r, addr)
            except Exception:
                continue

    def find_reply(self, data, ip):
        if not (is_lan(ip) or ip.startswith("127.")) or self.limiter.check(ip, "find"):
            return None
        q = json.loads(data.decode("ascii"))
        if not isinstance(q, dict) or q.get("q") != "vhlink1" or not _NONCE.fullmatch(str(q.get("n"))):
            return None
        r = {"r": "vhlink1", "n": q["n"], "p": self.port}
        if "t" in q:                                          # 配對過的手機找自己的電腦：不是找我就不出聲
            if not hmac.compare_digest(str(q["t"]).encode(), find_tag(self.identity.fp, q["n"]).encode()):
                return None
        elif not self.pairing():                              # 沒配對過的：只有正在配對時才回
            return None
        else:
            r["name"] = self.pc_name
        return json.dumps(r).encode("ascii")

    # ---- 配對 ----
    def open_pairing(self):
        with self.lock:
            self.pair_until, self.pair_starts, self.pair_fails, self.sessions = time.monotonic() + PAIR_SECONDS, 0, 0, {}
            self.pair_note = ""

    def close_pairing(self):
        """不再接受新的手機；已經配對好的那筆留著，手機才問得到結果"""
        with self.lock:
            self.pair_until = 0.0
            for s in self.sessions.values():
                if s["state"] != "approved":
                    s["state"] = "denied"

    def pairing(self):
        return self.running and time.monotonic() < self.pair_until

    def pair_left(self):
        return max(0, int(self.pair_until - time.monotonic())) if self.running else 0

    def _pair_start(self, d, ip):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        from nexus.identity import certs
        if not self.pairing():
            raise LinkError(403, "NOT_PAIRING")
        try:
            pub = serialization.load_der_public_key(base64.b64decode(str(d.get("pub")), validate=True))
            if not isinstance(pub, ec.EllipticCurvePublicKey) or not isinstance(pub.curve, ec.SECP256R1):
                raise ValueError
        except Exception:
            raise LinkError(400, "BAD_KEY") from None
        commit = str(d.get("commit"))
        if not _HEX64.fullmatch(commit):
            raise LinkError(400, "BAD_FIELDS")
        with self.lock:
            if self.pair_starts >= PAIR_MAX_STARTS:
                self.pair_until = 0.0
                self.pair_note = "嘗試太多次，已經停止配對。如果不是你按的，可能有人在同一個網路上亂試"
                raise LinkError(403, "NOT_PAIRING")
            self.pair_starts += 1
            sid, nonce = secrets.token_hex(16), secrets.token_hex(16)
            der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
            self.sessions[sid] = {"name": clean_name(d.get("name"), "手機"), "pub": base64.b64encode(der).decode(),
                                  "fp": certs.public_key_fingerprint(pub), "commit": commit, "nonce": nonce,
                                  "code": None, "state": "waiting"}
        return {"sid": sid, "nonce": nonce, "name": self.pc_name}

    def _session(self, d):
        s = self.sessions.get(str(d.get("sid")))
        if not s:
            raise LinkError(404, "NO_SESSION")
        return s

    def _pair_reveal(self, d, ip):
        with self.lock:
            s, nonce = self._session(d), str(d.get("nonce"))
            if s["state"] != "waiting" or s["code"] or not self.pairing():
                raise LinkError(403, "NOT_PAIRING")
            if not _HEX32.fullmatch(nonce) or not hmac.compare_digest(commit_of(s["fp"], nonce), s["commit"]):
                s["state"] = "denied"
                raise LinkError(403, "BAD_COMMIT")
            s["code"] = code_of(self.identity.fp, s["fp"], nonce, s["nonce"])
        return {"ok": True}

    def _pair_wait(self, d, ip):
        with self.lock:
            s = self._session(d)
            return {"state": "denied" if s["state"] == "waiting" and not self.pairing() else s["state"]}

    def confirm(self, code):
        """使用者在電腦輸入手機上的 6 位數 → (成功, 手機名稱或原因)"""
        code = re.sub(r"\D", "", str(code))
        with self.lock:
            if not self.pairing():
                return False, self.pair_note or "配對時間到了，請重新按「配對手機」"
            if len(code) != 6:
                return False, "號碼是 6 位數"
            ready = [s for s in self.sessions.values() if s["code"] and s["state"] == "waiting"]
            if not ready:
                return False, "還沒有手機連過來。請先在手機按「家裡的電腦」→「配對」"
            hit = [s for s in ready if hmac.compare_digest(s["code"], code)]
            if len(hit) != 1:
                self.pair_fails += 1
                if self.pair_fails >= PAIR_MAX_FAILS:
                    self.close_pairing()
                    self.pair_note = "輸入錯誤太多次，已經停止配對"
                    return False, self.pair_note
                return False, "號碼不對。請照手機上的輸入；如果確定沒打錯，不要繼續，可能有人在中間冒充"
            s, phones = hit[0], self.phones()
            if s["fp"][:16] not in phones and len(phones) >= MAX_PHONES:
                return False, f"最多配對 {MAX_PHONES} 支手機，請先取消一支"
            phones[s["fp"][:16]] = {"name": s["name"], "pub": s["pub"], "paired": time.time(), "last": 0, "uses": 0}
            self._save_phones(phones)
            s["state"] = "approved"
            self.close_pairing()
            log.info("手機連動：配對成功（目前 %d 支）", len(phones))
            return True, s["name"]

    # ---- 已配對的手機 ----
    def phones(self) -> dict:
        return dict(self.settings["link_phones"] or {})

    def _save_phones(self, phones):
        self.settings["link_phones"] = phones
        self.settings.save()

    def unpair(self, pid, keep=None):
        """馬上生效：連著的也切斷（keep＝手機自己取消時，留著這條連線把回覆送完）"""
        with self.lock:
            phones = self.phones()
            gone = phones.pop(pid, None)
            if gone:
                self._save_phones(phones)
            self.jobs.pop(pid, None)
            self.watching.pop(pid, None)
            self.nonces.pop(pid, None)
            if self.shelf:
                self.shelf.seen.keep(phones=phones)
            if self.inbox:
                self.inbox.keep(phones)
            socks = [c[0] for k, c in self.conns.items() if c[3] == pid and k is not keep]
        for s in socks:
            self._cut(s)
        return gone is not None

    def set_watch(self, pid, on):
        """電腦上的開關：這支手機能不能看影片。關掉馬上生效，正在播的也切斷"""
        with self.lock:
            phones = self.phones()
            if pid not in phones:
                return False
            phones[pid] = dict(phones[pid], watch=bool(on))
            self._save_phones(phones)
            self.watching.pop(pid, None)
            socks = [] if on else [c[0] for c in self.conns.values() if c[3] == pid]
        for s in socks:
            self._cut(s)
        log.info("手機連動：%s一支手機看影片", "允許" if on else "不再允許")
        return True

    def may_watch(self, pid):
        return bool(self.shelf) and (self.phones().get(pid) or {}).get("watch") is True

    def watch(self, pid, path):
        """看影片的請求（已經驗過簽章）"""
        if not self.shelf:
            raise LinkError(404, "NOT_FOUND")
        if not self.may_watch(pid):
            raise LinkError(403, "NOT_ALLOWED")
        r = vh_watch.route(path)
        if not r:
            raise LinkError(400, "BAD_FIELDS")
        kind, args = r
        if kind == "block":
            now = time.monotonic()
            with self.lock:
                busy = [p for p, (_, t) in self.watching.items() if p != pid and now - t < WATCH_SECONDS]
                if len(busy) >= MAX_WATCHERS:
                    raise LinkError(429, "BUSY")
                old = self.watching.get(pid)
        if kind == "list":
            args += (self.shelf.seen.of(pid),)               # 只有自己的，看不到別支手機的
        out = self._shelf(getattr(self.shelf, kind), *args)
        if kind == "block":
            with self.lock:
                self.watching[pid] = (args[0], now)
            if not old or old[0] != args[0] or now - old[1] > 600:
                log.info("手機看了 1 部影片")                              # 不寫片名、不寫是哪支手機
        return out

    @staticmethod
    def _shelf(fn, *args):
        try:
            return fn(*args)
        except vh_watch.WatchError as e:
            raise LinkError({"BAD_FIELDS": 400, "CHANGED": 409}.get(e.code, 404), e.code) from None

    def mark(self, pid, d):
        """P7-3 手機說看到第幾秒。檢查檔案可能很慢（NAS），不能鎖著做；寫之前再看一次權限，剛好被取消配對時不會又寫回去"""
        if not self.shelf:
            raise LinkError(404, "NOT_FOUND")
        if not self.may_watch(pid):
            raise LinkError(403, "NOT_ALLOWED")
        what = self._shelf(self.shelf.check_mark, d)
        with self.lock:
            if not self.may_watch(pid):
                raise LinkError(403, "NOT_ALLOWED")
            self.shelf.seen.put(pid, *what)
        return {"ok": True}

    def authenticate(self, headers, method, path, body):
        """→ 手機編號；不對就丟 LinkError。先驗簽章才記 nonce：沒配對的人塞不爆記憶體"""
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        pid, ts, nonce, sig = (headers.get(k) or "" for k in ("X-VH-Phone", "X-VH-Time", "X-VH-Nonce", "X-VH-Sign"))
        with self.lock:
            m = self.phones().get(pid)
        if not m:
            raise LinkError(401, "NOT_PAIRED")
        if not re.fullmatch(r"[0-9]{1,15}", ts) or not _NONCE.fullmatch(nonce) or len(sig) > 200:
            raise LinkError(400, "BAD_FIELDS")
        try:
            serialization.load_der_public_key(base64.b64decode(m["pub"])).verify(
                base64.b64decode(sig, validate=True), signed_text(self.identity.fp, method, path, ts, nonce, body),
                ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, binascii.Error, ValueError):
            raise LinkError(401, "BAD_SIGNATURE") from None
        now = int(time.time() * 1000)
        since = now - int((time.monotonic() - self.born) * 1000)  # 這次啟動的時間（照現在的時鐘算）
        # Windows 上這兩種時鐘約 16 毫秒才跳一格，又不一定同時跳：since 會偏晚幾毫秒到幾十毫秒，
        # 剛開好就收到的正常請求會被當成啟動前簽的，所以這個比較容許 50 毫秒（5 分鐘那條規則不變）。
        # 重開前簽的請求要擠進寬限，簽完、舊的關掉、新的開好得在 50 毫秒內做完；關掉再打開電腦版遠比這久。
        if abs(now - int(ts)) > SKEW_MS or int(ts) < since - BORN_SLACK_MS:   # 啟動前簽的不收：用過沒用過已經不記得了
            raise LinkError(401, "CLOCK", now=now)            # 手機時間不準：照電腦的時間再送一次
        with self.lock:
            phones = self.phones()
            m = phones.get(pid)
            if not m:                                         # 驗簽章的這一瞬間剛好被取消配對
                raise LinkError(401, "NOT_PAIRED")
            seen = self.nonces.setdefault(pid, {})
            if nonce in seen:
                raise LinkError(401, "REPLAY")
            for k in [k for k, t in seen.items() if now - t > 2 * SKEW_MS + 60_000]:
                del seen[k]
            seen[nonce] = now
            save = time.time() - m.get("last", 0) > 60        # 「最後使用」一分鐘最多存一次檔
            phones[pid] = dict(m, last=time.time() if save else m.get("last", 0), uses=m.get("uses", 0) + 1)
            self.settings["link_phones"] = phones
            if save:
                self.settings.save()
        return pid

    # ---- 請求 ----
    def info(self, pid):
        return {"app": "VideoHelper", "version": self.version, "protocol": PROTOCOL, "name": self.pc_name,
                "features": ["jobs"] + (["watch", "resume"] if self.shelf else []), "watch": self.may_watch(pid), "sites": list(sites.page_hosts())}

    def add_job(self, pid, d):
        jid, url, media, h = d.get("id"), d.get("url"), d.get("media"), d.get("height")
        if (not isinstance(jid, str) or not _HEX32.fullmatch(jid) or not isinstance(url, str) or len(url) > 2048
                or not (media is None or (isinstance(media, str) and 0 < len(media) < 4000))
                or not (h is None or (type(h) is int and 0 < h <= 4320))
                or not (d.get("title") is None or isinstance(d["title"], str)) or set(d) - {"id", "url", "media", "height", "title"}):
            raise LinkError(400, "BAD_FIELDS")
        bad = check_job(url, media)
        if bad:
            raise LinkError(400, bad)
        title = (d.get("title") or "")[:300]
        with self.send_lock:
            with self.lock:
                old = next((t for t, j in self.jobs.get(pid, {}).items() if j["id"] == jid), None)
            if old:                                           # Wi-Fi 斷一下手機會重送：同一筆不要加兩次
                return {"ok": True, "ticket": old}
            ticket = secrets.token_hex(8)
            if self.inbox:                                    # 不能鎖著 self.lock 等硬碟：別的連線會卡住
                try:
                    self.inbox.add(ticket, pid, jid, url, h, {"url": media, "title": title} if media else None, title)
                except vh_inbox.InboxFull:
                    raise LinkError(429, "RATE_LIMITED", wait=60) from None
                except OSError as e:
                    log.error("手機連動：收件匣存不進去（%s），沒有收下", type(e).__name__)
                    raise LinkError(503, "DISK_ERROR") from None
            with self.lock:
                paired = pid in self.phones()
                if paired:
                    mine = self.jobs.setdefault(pid, OrderedDict())
                    mine[ticket] = {"id": jid, "at": int(time.time())}
                    while len(mine) > MAX_JOBS:
                        mine.popitem(last=False)
            if not paired:                                    # 存檔的時候剛好被取消配對
                if self.inbox:
                    self.inbox.drop(ticket)
                raise LinkError(401, "NOT_PAIRED")
            self.on_job(ticket, url, h, {"url": media, "referer": url, "title": title} if media else None)
        log.info("手機送來：%s", sites.site_name(urllib.parse.urlsplit(url).hostname or "") or "?")
        return {"ok": True, "ticket": ticket}

    def list_jobs(self, pid):
        with self.lock:
            mine = list(self.jobs.get(pid, {}).items())[-50:][::-1]
        out = []
        for ticket, j in mine:
            st = self.get_status(ticket) or {}
            out.append({"ticket": ticket, "id": j["id"], "at": j["at"], "status": STATUS.get(st.get("status"), "gone"),
                        "progress": st.get("progress") or 0, "title": str(st.get("title") or "")[:200],
                        "error": str(st.get("error") or "")[:300]})
        return {"jobs": out}

    PAIR = {"/v1/pair/start": ("pair", "_pair_start"), "/v1/pair/reveal": ("pair", "_pair_reveal"), "/v1/pair/wait": ("wait", "_pair_wait")}

    def handle(self, ip, key, method, path, headers, body):
        """→ 回覆內容；所有失敗都是 LinkError"""
        def limit(kind):
            wait = self.limiter.check(ip, kind)
            if wait:
                raise LinkError(429, "RATE_LIMITED", wait=wait)
        media = method == "GET" and path.startswith(("/v1/videos/", "/v1/thumb/", "/v1/media/"))
        limit("media" if media else "any")
        if method == "POST":
            if (headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                raise LinkError(400, "BAD_FIELDS")
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, RecursionError):
                raise LinkError(400, "BAD_FIELDS") from None
            if not isinstance(data, dict):
                raise LinkError(400, "BAD_FIELDS")
        if method == "POST" and path in self.PAIR:
            kind, fn = self.PAIR[path]
            limit(kind)
            return getattr(self, fn)(data, ip)
        route = {("GET", "/v1/info"): self.info, ("GET", "/v1/jobs"): self.list_jobs,
                 ("POST", "/v1/jobs"): lambda p: self.add_job(p, data),
                 ("POST", "/v1/seen"): lambda p: self.mark(p, data),
                 ("POST", "/v1/unpair"): lambda p: {"ok": self.unpair(p, key)}}.get((method, path))
        pid = self.authenticate(headers, method, path, body)  # 沒配對的人連「有沒有這個功能」都問不到
        with self.lock:
            if key in self.conns:
                self.conns[key][3] = pid
        if media:
            return self.watch(pid, path)
        if not route:
            raise LinkError(404, "NOT_FOUND")
        if method == "POST" and path in ("/v1/jobs", "/v1/seen"):
            limit("send" if path == "/v1/jobs" else "seen")
        return route(pid)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "local", ""
    error_message_format, error_content_type = "", "text/plain"

    def __init__(self, sock, addr, link, key):
        self.link, self.key = link, key
        super().__init__(sock, addr, None)

    def log_message(self, *a):
        pass

    def handle(self):
        self.close_connection = False
        while not self.close_connection:
            with self.link.lock:
                c = self.link.conns.get(self.key)
                if not c or not self.link.running:
                    return
                c[2] = time.monotonic() + REQUEST_SECONDS
            self.handle_one_request()

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def _go(self, method):
        try:
            n = self.headers.get("Content-Length")
            if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,9}", n or "0") or (method == "GET" and int(n or 0)):
                raise LinkError(400, "BAD_FIELDS")
            if int(n or 0) > MAX_BODY:
                raise LinkError(413, "TOO_BIG")
            body = self.rfile.read(int(n or 0))
            if len(body) != int(n or 0):
                self.close_connection = True
                return
            status, out = 200, self.link.handle(self.client_address[0], self.key, method, self.path, self.headers, body)
        except LinkError as e:
            status, out = e.status, e.body
            self.close_connection = True                      # 出錯就斷線：body 可能沒讀完，不能接著讀下一個請求
        except (OSError, ssl.SSLError):
            self.close_connection = True
            return
        except Exception:
            log.exception("手機連動：內部錯誤")
            status, out = 500, {"error": "INTERNAL"}
            self.close_connection = True
        raw = out if isinstance(out, bytes) else json.dumps(out, ensure_ascii=False).encode("utf-8", "replace")     # 片名可能有壞掉的字元
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream" if isinstance(out, bytes) else "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
