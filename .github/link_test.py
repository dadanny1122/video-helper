"""手機連動的測試（build.yml，Windows；本機 Linux 也能跑）：python .github/link_test.py
真的開 vh_link.LinkServer（真 TLS、真金鑰），用 Phone 演手機，也演壞人。Phone 就是協定的參考寫法，Android 照同一份 docs/link/vectors.json。
"""
import base64
import hashlib
import json
import os
import random
import re
import secrets
import socket
import ssl
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8")
import http.client  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

import vh_link as L  # noqa: E402
import vh_watch as W  # noqa: E402

VECTORS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "link", "vectors.json")
N = [0]
PAGE = "https://www.xvideos.com/video.abc123/x"


def ok(cond, what):
    if not cond:
        raise SystemExit(f"::error title=手機連動測試::失敗：{what}")
    N[0] += 1
    print("  ✓", what)


class Settings(dict):
    saves = 0

    def save(self):
        self.saves += 1
        json.dumps(self)


def fp_of(key):
    der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return der, hashlib.sha256(der).hexdigest()


class Phone:
    """手機該做的事"""

    def __init__(self, port, name="Pixel 測試"):
        self.port, self.name = port, name
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.der, self.fp = fp_of(self.key)
        self.pin, self.offset = None, 0

    def raw(self, method, path, body=None, headers=None, timeout=10):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE       # 不看名字和發行者，下面自己核對指紋
        c = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=timeout, context=ctx)
        try:
            c.connect()
            pub = x509.load_der_x509_certificate(c.sock.getpeercert(True)).public_key()
            seen = hashlib.sha256(pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
            if self.pin and seen != self.pin:
                raise ConnectionError("PIN")                             # 一個位元組都還沒送出去
            self.seen = seen
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            data = r.read()
            if (r.getheader("Content-Type") or "").startswith("application/octet-stream"):
                return r.status, data
            return r.status, json.loads(data) if data else {}
        finally:
            c.close()

    def post(self, path, d):
        return self.raw("POST", path, json.dumps(d).encode(), {"Content-Type": "application/json"})

    def begin(self):
        """送承諾值、交換隨機數 → 手機上顯示的 6 位數"""
        np = secrets.token_hex(16)
        st, r = self.post("/v1/pair/start", {"name": self.name, "pub": base64.b64encode(self.der).decode(), "commit": L.commit_of(self.fp, np)})
        if st != 200:
            return st, r
        self.sid, server = r["sid"], self.seen
        st, r2 = self.post("/v1/pair/reveal", {"sid": self.sid, "nonce": np})
        if st != 200:
            return st, r2
        self.candidate = server
        return 200, L.code_of(server, self.fp, np, r["nonce"])

    def sign(self, method, path, body, ts=None, nonce=None, fp=None, key=None):
        ts = ts or int(time.time() * 1000) + self.offset
        nonce = nonce or base64.urlsafe_b64encode(secrets.token_bytes(16)).decode().rstrip("=")
        sig = (key or self.key).sign(L.signed_text(fp or self.pin, method, path, ts, nonce, body), ec.ECDSA(hashes.SHA256()))
        return {"X-VH-Phone": self.fp[:16], "X-VH-Time": str(ts), "X-VH-Nonce": nonce, "X-VH-Sign": base64.b64encode(sig).decode(),
                "Content-Type": "application/json"}

    def call(self, method, path, d=None, **k):
        body = json.dumps(d).encode() if d is not None else b""
        return self.raw(method, path, body or None, self.sign(method, path, body, **k))

    def pair(self, srv):
        srv.open_pairing()
        st, code = self.begin()
        assert st == 200, code
        good, why = srv.confirm(code)
        assert good, why
        assert self.post("/v1/pair/wait", {"sid": self.sid})[1]["state"] == "approved"
        self.pin = self.candidate
        return self


def free_ports():
    socks = [socket.socket() for _ in range(3)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


def make(settings=None, folder=None, limits=None, ports=None, find_port=None, **k):
    got = []
    status = {}

    def on_job(ticket, url, h, media):
        got.append((ticket, url, h, media))
        status[ticket] = {"status": "讀取中", "progress": 0, "title": url, "error": ""}
    free = free_ports()
    s = L.LinkServer(settings if settings is not None else Settings(link_phones={}), folder or tempfile.mkdtemp(), "9.9.9", on_job, status.get,
                     pc_name="測試電腦", addresses=lambda: ["127.0.0.1"], ports=ports or free[:2], find_port=find_port or free[2],
                     limits=limits or {**L.LIMITS, "any": (100000, 60), "pair": (100000, 60), "wait": (100000, 60), "send": (100000, 60), "find": (100000, 60)}, **k)
    s.got, s.status = got, status
    s.start()
    return s


def vectors():
    """算法的固定答案：Android 的單元測試讀同一份"""
    v = {"server_fp": "a" * 63 + "1", "phone_fp": "b" * 63 + "2", "phone_nonce": "0123456789abcdef" * 2, "server_nonce": "fedcba9876543210" * 2,
         "find_nonce": "AAECAwQFBgcICQoLDA0ODw", "method": "POST", "path": "/v1/jobs", "time": 1798000000000, "body": '{"title":"中文"}'}
    v["commit"] = L.commit_of(v["phone_fp"], v["phone_nonce"])
    v["code"] = L.code_of(v["server_fp"], v["phone_fp"], v["phone_nonce"], v["server_nonce"])
    v["find_tag"] = L.find_tag(v["server_fp"], v["find_nonce"])
    v["signed_text"] = L.signed_text(v["server_fp"], v["method"], v["path"], v["time"], v["find_nonce"], v["body"].encode()).decode()
    return v


def t_vectors():
    if "--write-vectors" in sys.argv:
        with open(VECTORS, "w", encoding="utf-8", newline="\n") as f:
            json.dump(vectors(), f, ensure_ascii=False, indent=1)
            f.write("\n")
    with open(VECTORS, encoding="utf-8") as f:
        ok(json.load(f) == vectors(), "固定答案跟 docs/link/vectors.json 一樣（Android 用同一份）")


def t_pair_and_send():
    st = Settings(link_phones={})
    s = make(st)
    p = Phone(s.port)
    ok(p.begin()[0] == 403, "沒按「配對手機」時，配對一律拒絕")
    p.pair(s)
    ok(len(st["link_phones"]) == 1 and st.saves >= 1, "配對成功，存了一支手機")
    blob = json.dumps(st)
    ok("PRIVATE" not in blob and set(next(iter(st["link_phones"].values()))) == {"name", "pub", "paired", "last", "uses"}, "電腦只存公鑰，沒有能冒充手機的東西")
    code, i = p.call("GET", "/v1/info")
    ok(code == 200 and i["name"] == "測試電腦" and "xvideos.com" in i["sites"], "問得到電腦名稱和支援的網站")
    jid = secrets.token_hex(16)
    code, r = p.call("POST", "/v1/jobs", {"id": jid, "url": PAGE, "height": 720, "title": "片名"})
    ok(code == 200 and s.got[-1][1:] == (PAGE, 720, None), "送網頁網址")
    code, r2 = p.call("POST", "/v1/jobs", {"id": jid, "url": PAGE, "height": 720, "title": "片名"})
    ok(r2["ticket"] == r["ticket"] and len(s.got) == 1, "Wi-Fi 斷一下重送同一筆：不會下載兩次")
    media = "https://cdn77-vid.xvideos-cdn.com/a/b.mp4"
    code, r3 = p.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": PAGE, "media": media, "title": "片名"})
    ok(code == 200 and s.got[-1][3] == {"url": media, "referer": PAGE, "title": "片名"}, "送影片真正的位址")
    s.status[r["ticket"]] = {"status": "下載中", "progress": 42, "title": "片名", "error": ""}
    code, js = p.call("GET", "/v1/jobs")
    row = next(j for j in js["jobs"] if j["ticket"] == r["ticket"])
    ok(row["status"] == "running" and row["progress"] == 42 and js["jobs"][0]["ticket"] == r3["ticket"], "看得到進度，新的在前面")
    s.status[r["ticket"]]["title"] = "好\ud83d片"
    code, js = p.call("GET", "/v1/jobs")
    ok(code == 200 and next(j for j in js["jobs"] if j["ticket"] == r["ticket"])["title"] == "好?片", "片名有壞掉的字元：進度照樣看得到")
    q = Phone(s.port, "第二支").pair(s)
    ok(q.call("GET", "/v1/jobs")[1] == {"jobs": []}, "別支手機送的看不到")
    ok(s.unpair(p.fp[:16]) and p.call("GET", "/v1/jobs")[1]["error"] == "NOT_PAIRED", "電腦取消配對：馬上不能用")
    ok(q.call("POST", "/v1/unpair", {})[1] == {"ok": True} and not st["link_phones"], "手機自己取消配對：收得到回覆，電腦也刪掉")
    s.stop()


def t_restart():
    st, d = Settings(link_phones={}), tempfile.mkdtemp()
    s = make(st, d)
    p = Phone(s.port).pair(s)
    s.stop()
    s = make(st, d)
    p.port = s.port
    ok(p.call("GET", "/v1/info")[0] == 200, "電腦版重開：指紋不變，不用重新配對")
    ports = []
    for _ in range(3):
        s.stop()
        ports.append(s.start())
    ok(len(set(ports)) == 1, "關掉馬上再打開：還是同一個埠")
    p.port = s.port

    def find():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.settimeout(0.5)
            u.sendto(json.dumps({"q": "vhlink1", "n": "A" * 22, "t": L.find_tag(p.pin, "A" * 22)}).encode(), ("127.0.0.1", s.find_port))
            try:
                return json.loads(u.recv(500))["p"] == s.port
            except OSError:
                return False
    end = time.time() + 12
    while not find() and time.time() < end:
        time.sleep(0.3)
    ok(find(), "關掉馬上再打開：手機還是找得到電腦")
    s.stop()
    with open(os.path.join(d, "server.pw"), "wb") as f:
        f.write(b"x" * 32)
    s = make(st, d)
    p.port = s.port
    ok(not st["link_phones"], "電腦的金鑰壞掉：做新的，舊配對全部作廢")
    try:
        p.call("GET", "/v1/info")
        ok(False, "指紋不對還連")
    except ConnectionError:
        ok(True, "電腦指紋變了：手機一個字都不送就斷線")
    s.stop()


def t_mitm():
    """中間人：對手機裝成電腦、對電腦裝成手機"""
    s = make()
    same = 0
    for _ in range(6):
        s.open_pairing()
        evil = make()                                    # 壞人自己的金鑰
        evil.open_pairing()
        victim = Phone(evil.port)
        _, shown = victim.begin()                        # 手機連到壞人，顯示的號碼
        attacker = Phone(s.port)
        attacker.begin()                                 # 壞人同時去連真的電腦
        good, _why = s.confirm(shown)                    # 使用者照手機輸入到真的電腦
        same += good
        evil.stop()
    ok(same == 0 and not s.phones(), "中間人冒充：兩邊號碼不同，電腦不會放行")
    # 偷換：先看到電腦的隨機數才決定自己的 → 承諾值對不起來
    s.open_pairing()
    a = Phone(s.port)
    st, r = a.post("/v1/pair/start", {"name": "x", "pub": base64.b64encode(a.der).decode(), "commit": L.commit_of(a.fp, secrets.token_hex(16))})
    st, r = a.post("/v1/pair/reveal", {"sid": r["sid"], "nonce": secrets.token_hex(16)})
    ok(st == 403 and r["error"] == "BAD_COMMIT", "交換後才換隨機數（想湊出一樣的號碼）：拒絕")
    s.stop()


def t_pair_limits():
    s = make()
    s.open_pairing()
    ok(s.confirm("123456")[0] is False, "還沒有手機連過來時，輸入什麼都不算")
    p = Phone(s.port)
    _, code = p.begin()
    wrong = f"{(int(code) + 1) % 1000000:06d}"
    res = [s.confirm(wrong) for _ in range(L.PAIR_MAX_FAILS)]
    ok(not any(r[0] for r in res) and not s.pairing() and s.confirm(code)[0] is False, "輸入錯 5 次：停止配對，之後打對也不行")
    ok(p.post("/v1/pair/wait", {"sid": p.sid})[1]["state"] == "denied", "手機看得到「沒有成功」")
    s.open_pairing()
    n = 0
    while Phone(s.port).begin()[0] == 200:
        n += 1
    ok(n == L.PAIR_MAX_STARTS and not s.pairing() and s.pair_note, "有人在網路上一直亂試：10 次就停，而且會告訴使用者")
    s.open_pairing()
    s.pair_until = time.monotonic() - 1
    ok(Phone(s.port).begin()[0] == 403, "超過 5 分鐘：配對自動失效")
    s.open_pairing()
    a, b = Phone(s.port, "路人"), Phone(s.port, "我的")
    a.begin()
    _, mine = b.begin()
    ok(s.confirm(mine) == (True, "我的") and a.post("/v1/pair/wait", {"sid": a.sid})[1]["state"] == "denied", "有人同時搶著配對：只有號碼對的那支成功")
    for i in range(L.MAX_PHONES - 1):
        Phone(s.port, f"p{i}").pair(s)
    s.open_pairing()
    _, c = Phone(s.port).begin()
    ok(s.confirm(c)[0] is False and len(s.phones()) == L.MAX_PHONES, "最多 5 支手機")
    s.stop()
    s = make()
    s.open_pairing()
    p = Phone(s.port, "\u202e壞\x00名\n字" + "長" * 99)
    s.confirm(p.begin()[1])
    nm = next(iter(s.phones().values()))["name"]
    ok(nm.startswith("壞名字") and len(nm) == 40, "手機名稱：去掉控制字元和反轉方向的字元，最多 40 字")
    s.stop()


def t_replay_after_restart():
    st, folder = Settings(link_phones={}), tempfile.mkdtemp()
    s = make(st, folder)
    p = Phone(s.port).pair(s)
    body = json.dumps({"id": secrets.token_hex(16), "url": PAGE}).encode()
    h = p.sign("POST", "/v1/jobs", body)
    ok(p.raw("POST", "/v1/jobs", body, h)[0] == 200, "（對照）重開前正常的請求會過")
    s.stop()
    time.sleep(1)                       # 啟動時間的比較有 50 毫秒寬限；這裡驗「重開前 1 秒簽的」照樣拒收
    s = make(st, folder)
    p.port = s.port
    r = p.raw("POST", "/v1/jobs", body, h)[1]
    ok(r.get("error") == "CLOCK", "電腦版重開後，重開前簽的請求不能原封不動再送")
    p.offset = r["now"] - int(time.time() * 1000)
    ok(p.call("GET", "/v1/jobs")[0] == 200, "重開後手機重新簽就能用")
    s.stop()


class CoarseClock:
    """Windows（Python 3.12）的 time.time()／time.monotonic()：約 16 毫秒才跳一格、兩者格子不一定對齊、monotonic 只到整數毫秒"""
    TICK = 0.015625

    def __init__(self):
        self.epoch, self.t, self.phase = time.time(), 0.0, 0.0   # t＝真正過了幾秒

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return (self.epoch + self.t) // self.TICK * self.TICK

    def monotonic(self):
        return int((self.t + self.phase) // self.TICK * self.TICK * 1000) / 1000


def t_start_clock():
    """剛開好就收到的請求：兩種時鐘的格子沒對齊時，不能算成「啟動前簽的」"""
    s = make()
    p = Phone(s.port).pair(s)
    s.stop()
    clock, rnd, real = CoarseClock(), random.Random(1), L.time

    def ask(born_to_sign):
        """開好後幾秒簽的（負的＝啟動前簽的）→ 錯誤代碼；收下是 OK"""
        clock.t, clock.phase = rnd.uniform(1000, 2000), rnd.uniform(0, clock.TICK)
        s.born = clock.monotonic()
        born = clock.t
        clock.t = born + born_to_sign
        h = p.sign("GET", "/v1/info", b"", ts=int(clock.time() * 1000))
        clock.t = max(born, clock.t) + rnd.uniform(0, 0.005)     # 送到電腦
        try:
            s.authenticate(h, "GET", "/v1/info", b"")
        except L.LinkError as e:
            return e.body["error"]
        return "OK"
    L.time = clock
    try:
        soon = [ask(rnd.uniform(0, 0.02)) for _ in range(300)]
        old = [ask(-1) for _ in range(300)]
    finally:
        L.time = real
    ok(soon == ["OK"] * 300, f"時鐘一格 16 毫秒、剛開好就收到請求：300 次誤拒 {300 - soon.count('OK')} 次")
    ok(old == ["CLOCK"] * 300, f"啟動前 1 秒簽的：300 次拒收 {old.count('CLOCK')} 次")


def t_unlucky_moments():
    """剛好碰在一起的情況：號碼撞在一起、請求處理到一半被取消配對、舊請求隔很久又送來"""
    # 兩支手機的 6 位數一樣（一百萬分之一，這裡直接固定號碼）：分不出使用者看的是哪一支，兩支都不收
    s = make()
    real_code, L.code_of = L.code_of, lambda *a: "123456"
    try:
        s.open_pairing()
        for name in ("路人", "我的"):
            Phone(s.port, name).begin()
        good = s.confirm("123456")[0]
    finally:
        L.code_of = real_code
    ok(not good and not s.phones(), "兩支手機的號碼剛好一樣：兩支都不收")
    s.stop()

    # 驗簽章的時候，使用者在電腦上按了取消配對
    s = make()
    p = Phone(s.port).pair(s)
    h = p.sign("GET", "/v1/info", b"")                   # 先簽好，下面換掉的函式只有電腦會用到
    real_text = L.signed_text

    def unpair_then_text(*a):
        s.unpair(p.fp[:16])
        return real_text(*a)
    L.signed_text = unpair_then_text
    try:
        r = p.raw("GET", "/v1/info", None, h)[1]
    finally:
        L.signed_text = real_text
    ok(r.get("error") == "NOT_PAIRED" and not s.phones(), "驗簽章時剛好取消配對：拒絕，也不會把那支手機寫回去")
    s.stop()

    # 收件匣寫硬碟的時候取消配對：那一筆才剛寫進去，取消配對時的清理掃不到它
    class Box:
        rows = []

        def phone_jobs(self):
            return {}

        def keep(self, *a):
            pass

        def add(self, ticket, *a):
            s.unpair(p.fp[:16])
            self.rows.append(ticket)

        def drop(self, ticket):
            self.rows.remove(ticket)
    box = Box()
    s = make(inbox=box)
    p = Phone(s.port).pair(s)
    try:
        p.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": PAGE})
    except (OSError, http.client.HTTPException):
        pass                                             # 取消配對會切斷這條連線，收不到回覆是正常的
    end = time.time() + 10
    while s.conns and time.time() < end:                 # 等電腦把這個請求處理完
        time.sleep(0.05)
    ok(not s.conns and not s.got and not box.rows, "存檔時剛好取消配對：不下載，收件匣也不留")
    s.stop()

    # 防重放的記錄要留到簽章過期為止。簽章時間前後可差 5 分鐘，所以同一份請求最長快 10 分鐘內都還「沒過期」
    s = make()
    p = Phone(s.port).pair(s)
    ahead, later = 295, 590
    p.offset = ahead * 1000
    h = p.sign("GET", "/v1/jobs", b"")
    ok(p.raw("GET", "/v1/jobs", None, h)[0] == 200, "（對照）第一次送會過")
    real = L.time
    L.time = types.SimpleNamespace(time=lambda: real.time() + later, monotonic=lambda: real.monotonic() + later, sleep=real.sleep)
    try:
        p.offset = later * 1000
        fresh = p.call("GET", "/v1/jobs")[0]             # 這支手機再送一個新請求（電腦會順便清掉太舊的記錄）
        r = p.raw("GET", "/v1/jobs", None, h)[1]
    finally:
        L.time = real
    ok(fresh == 200 and r.get("error") == "REPLAY", "快 10 分鐘後重送舊請求：還記得，拒絕")
    s.stop()


def t_forge():
    s = make()
    p = Phone(s.port).pair(s)
    body = json.dumps({"id": secrets.token_hex(16), "url": PAGE}).encode()
    h = p.sign("POST", "/v1/jobs", body)
    ok(p.raw("POST", "/v1/jobs", body, h)[0] == 200, "（對照）正常的請求會過")
    ok(p.raw("POST", "/v1/jobs", body, h)[1]["error"] == "REPLAY", "錄下來重送：拒絕")
    h = p.sign("POST", "/v1/jobs", body)
    ok(p.raw("POST", "/v1/jobs", body.replace(b"abc123", b"zzz999"), h)[1]["error"] == "BAD_SIGNATURE", "內容被改過：拒絕")
    ok(p.raw("POST", "/v1/unpair", body, h)[1]["error"] == "BAD_SIGNATURE", "拿 A 功能的簽章去用 B 功能：拒絕")
    ok(p.raw("GET", "/v1/jobs", None, p.sign("GET", "/v1/jobs", b"", fp="0" * 64))[1]["error"] == "BAD_SIGNATURE", "給別台電腦的請求拿來這裡用：拒絕")
    ok(p.raw("GET", "/v1/jobs", None, p.sign("GET", "/v1/jobs", b"", key=ec.generate_private_key(ec.SECP256R1())))[1]["error"] == "BAD_SIGNATURE", "知道手機編號但沒有私鑰：拒絕")
    ok(p.raw("GET", "/v1/jobs")[1]["error"] == "NOT_PAIRED" and p.raw("GET", "/v1/secret")[1]["error"] == "NOT_PAIRED", "沒簽章：什麼都問不到，也看不出有哪些功能")
    code, r = p.call("GET", "/v1/jobs", ts=int(time.time() * 1000) - 6 * 60_000)
    ok(r["error"] == "CLOCK" and abs(r["now"] - time.time() * 1000) < 5000, "手機時間差太多：拒絕，並告訴手機現在幾點")
    p.offset = -3600_000
    r = p.call("GET", "/v1/jobs")[1]
    p.offset += r["now"] - (int(time.time() * 1000) + p.offset)
    ok(p.call("GET", "/v1/jobs")[0] == 200, "手機照電腦的時間修正後就能用")
    p.offset = 0
    before = len(s.nonces.get(p.fp[:16], {}))
    for _ in range(50):
        p.raw("GET", "/v1/jobs", None, p.sign("GET", "/v1/jobs", b"", key=ec.generate_private_key(ec.SECP256R1())))
    ok(len(s.nonces[p.fp[:16]]) == before, "亂簽的請求不佔記憶體")
    s.stop()


def t_urls():
    s = make()
    p = Phone(s.port).pair(s)
    n = len(s.got)

    def send(**k):
        return p.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": PAGE, **k})
    bad = [({"url": "http://www.xvideos.com/a"}, "NET_SCHEME"), ({"url": "https://127.0.0.1/a"}, None), ({"url": "https://192.168.1.1/a"}, None),
           ({"url": "https://evilxvideos.com/a"}, "NET_HOST"), ({"url": "https://www.xvideos.com:8443/a"}, "NET_PORT"),
           ({"url": "https://a@www.xvideos.com/a"}, "NET_USERINFO"), ({"url": "file:///c:/x"}, "NET_SCHEME"),
           ({"media": "https://example.com/v.mp4"}, "NET_HOST"), ({"media": "https://ev-h.phncdn.com/v.mp4"}, "NET_OTHER_SITE"),
           ({"height": "720"}, "BAD_FIELDS"), ({"height": True}, "BAD_FIELDS"), ({"id": "../x"}, "BAD_FIELDS"), ({"out": "C:/Windows"}, "BAD_FIELDS"),
           ({"title": 5}, "BAD_FIELDS"), ({"url": "https://www.xvideos.com/" + "a" * 3000}, "BAD_FIELDS"), ({"url": None}, "BAD_FIELDS")]
    for d, code in bad:
        st, r = send(**d)
        if not (st == 400 and (code is None or r["error"] == code)):
            ok(False, f"應該拒絕：{d} → {st} {r}")
    ok(len(s.got) == n, f"{len(bad)} 種不合規的內容（內網位址、別的網站、想指定存檔位置…）全部拒絕")
    ok(p.raw("POST", "/v1/jobs", b"[1]", p.sign("POST", "/v1/jobs", b"[1]"))[0] == 400, "不是物件的 JSON：拒絕")
    big = b'{"a":"' + b"x" * L.MAX_BODY + b'"}'
    try:
        code = p.raw("POST", "/v1/jobs", big, p.sign("POST", "/v1/jobs", big))[0]
    except (OSError, http.client.HTTPException):
        code = 413                                       # 電腦不讀完就掛斷，有時連原因都收不到，也是拒絕
    ok(code == 413, "內容太大：不讀就拒絕")
    deep = b'{"a":' + b"[" * 8000 + b"]" * 8000 + b"}"
    ok(p.raw("POST", "/v1/jobs", deep, p.sign("POST", "/v1/jobs", deep))[0] == 400, "幾千層括號的 JSON：拒絕，不會當掉")
    s.stop()


def t_network():
    s = make()
    p = Phone(s.port).pair(s)
    silent = [socket.create_connection(("127.0.0.1", s.port)) for _ in range(L.MAX_CONNS_PER_IP - 1)]
    time.sleep(0.3)
    t = time.time()
    ok(p.call("GET", "/v1/info")[0] == 200 and time.time() - t < 3, "7 個人連上來不說話：手機照樣能用")
    extra = [socket.create_connection(("127.0.0.1", s.port)) for _ in range(6)]
    time.sleep(0.3)
    ok(len(s.conns) <= L.MAX_CONNS_PER_IP, "同一個位址最多 8 條連線，多的直接掛掉")
    for x in silent + extra:
        x.close()
    old, L.REQUEST_SECONDS = L.REQUEST_SECONDS, 2
    try:
        ctx = ssl._create_unverified_context()
        c = ctx.wrap_socket(socket.create_connection(("127.0.0.1", s.port)))
        c.sendall(b"GET /v1/info HTTP/1.1\r\n")
        t, gone = time.time(), False
        c.settimeout(1)
        while time.time() - t < 12 and not gone:         # 每秒擠一點點，想一直佔著
            try:
                c.sendall(b"X-A: b\r\n")
                gone = c.recv(1) == b""
            except (socket.timeout, TimeoutError):
                pass
            except OSError:
                gone = True
        ok(gone, "一次只送一點點、想一直佔著連線：時間到就切斷")
    finally:
        L.REQUEST_SECONDS = old
    raw = socket.create_connection(("127.0.0.1", s.port), timeout=5)
    raw.sendall(b"GET /v1/info HTTP/1.1\r\nHost: x\r\n\r\n")
    try:
        got = raw.recv(200)
    except OSError:
        got = b""
    ok(b"HTTP/" not in got, "沒加密的連線：不回應")
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        ctx.maximum_version = ssl.TLSVersion.TLSv1_1
        ctx.wrap_socket(socket.create_connection(("127.0.0.1", s.port)))
        ok(False, "TLS 1.1 還能連")
    except (ssl.SSLError, OSError, ValueError):
        ok(s.ctx.minimum_version >= ssl.TLSVersion.TLSv1_2, "舊的加密版本（TLS 1.1）：拒絕")
    port = s.port
    s.stop()
    time.sleep(1.2)
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        ok(False, "關掉後還連得上")
    except OSError:
        ok(True, "關掉之後：埠真的關了")
    ok(all(L.is_lan(a) for a in ("192.168.1.5", "10.0.0.2", "172.31.255.1")) and not any(
        L.is_lan(a) for a in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "169.254.169.254", "::1", "x", "127.0.0.1")), "只認家裡網路的位址")
    ok(all(L.is_lan(a) for a in L.lan_addresses()), "找到的網卡位址都是家裡網路的")
    s = make(limits={**L.LIMITS, "any": (5, 60)})
    codes = [Phone(s.port).raw("GET", "/v1/info")[0] for _ in range(8)]
    ok(codes.count(429) >= 2, "太頻繁：要他等")
    s.stop()


def t_address_change():
    addrs = [["127.0.0.1"]]
    s = make()
    s.addresses = lambda: addrs[0]
    p = Phone(s.port).pair(s)
    addrs[0] = []
    end = time.time() + 15
    while time.time() < end and s.listeners:
        time.sleep(0.2)
    ok(not s.listeners, "Wi-Fi 斷了：不再聽舊的位址")
    addrs[0] = ["127.0.0.1"]
    end = time.time() + 15
    while time.time() < end and not s.listeners:
        time.sleep(0.2)
    ok(p.call("GET", "/v1/info")[0] == 200, "Wi-Fi 回來：自己重新打開，不用重配對")
    s.stop()


def t_find():
    s = make()
    n = "AAECAwQFBgcICQoLDA0ODw"

    def ask(d, wait=0.7):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.settimeout(wait)
            u.sendto(d if isinstance(d, bytes) else json.dumps(d).encode(), ("127.0.0.1", s.find_port))
            try:
                return json.loads(u.recv(500))
            except (socket.timeout, TimeoutError, OSError):
                return None
    ok(ask({"q": "vhlink1", "n": n}) is None, "平常：陌生人在網路上問，不出聲")
    r = ask({"q": "vhlink1", "n": n, "t": L.find_tag(s.identity.fp, n)}, 3)
    ok(r == {"r": "vhlink1", "n": n, "p": s.port}, "配對過的手機找得到自己的電腦")
    ok(ask({"q": "vhlink1", "n": n, "t": L.find_tag("0" * 64, n)}) is None, "找別台電腦的：不出聲")
    s.open_pairing()
    r = ask({"q": "vhlink1", "n": n}, 3)
    ok(r and r["name"] == "測試電腦" and r["p"] == s.port, "正在配對時：回答電腦名稱")
    for junk in (b"", b"\xff" * 400, b"[]", b'{"q":"vhlink1","n":5}', b"[" * 500):
        ask(junk, 0.2)
    ok(ask({"q": "vhlink1", "n": n}, 3), "收到亂七八糟的資料之後還活著")
    s.stop()


def t_parallel():
    s = make()
    p = Phone(s.port).pair(s)
    bad, jid = [], secrets.token_hex(16)

    def work():
        for _ in range(5):
            try:
                st, r = p.call("POST", "/v1/jobs", {"id": jid, "url": PAGE})
                if st != 200:
                    bad.append(r)
            except Exception as e:
                bad.append(repr(e))
    ts = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ok(not bad and len(s.got) == 1, f"同時送 30 次同一筆：只加一次 {bad[:2]}")
    s.stop()


def t_http_strict():
    s = make()
    ctx = ssl._create_unverified_context()

    def raw(data):
        with ctx.wrap_socket(socket.create_connection(("127.0.0.1", s.port), timeout=5)) as c:
            c.sendall(data)
            out = b""
            try:
                while True:
                    b = c.recv(4096)
                    if not b:
                        break
                    out += b
            except OSError:
                pass
            return out
    two = b"POST /v1/pair/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\nContent-Type: application/json\r\n\r\n0\r\n\r\nGET /v1/info HTTP/1.1\r\n\r\n"
    r = raw(two)
    ok(r.count(b"HTTP/1.1 ") == 1 and b"400" in r.split(b"\r\n")[0], "夾帶第二個請求（request smuggling）：只回一次就斷線")
    r = raw(b"POST /v1/jobs HTTP/1.1\r\nContent-Length: -5\r\nContent-Type: application/json\r\n\r\n")
    ok(b" 400 " in r.split(b"\r\n")[0], "長度是負數：拒絕")
    r = raw(b"BREW /v1/info HTTP/1.1\r\n\r\n")
    ok(not re.search(rb"python|video", r, re.I), "錯誤回覆不洩漏是什麼程式")
    s.stop()


def serve(folder):
    """給模擬器測試用（android_emulator_test.py）：真的服務，用固定的埠；從 stdin 收一行一個 JSON 指令，回一行 JSON"""
    import shutil
    st = Settings(link_phones={})
    film = os.path.join(folder, "watch.mp4")
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pc", "watch.mp4"), film)
    rows = [{"status": "完成", "file": film, "title": "電腦裡的片", "url": PAGE, "height": 180, "time": "2026-12-25 01:00"}]
    shelf = W.Shelf(folder, lambda: (len(rows), list(rows), True))
    s = make(st, folder, ports=L.PORTS, find_port=L.FIND_PORT, shelf=shelf)
    say = lambda **k: print(json.dumps(k, ensure_ascii=False), flush=True)  # noqa: E731
    say(port=s.port)
    for line in sys.stdin:
        d = json.loads(line)
        c = d.pop("cmd")
        if c == "open":
            s.open_pairing()
            say(ok=True)
        elif c == "confirm":
            good, text = s.confirm(d["code"])
            say(ok=good, text=text)
        elif c == "status":
            s.status[s.got[-1][0]] = d
            say(ok=True)
        elif c == "watch":
            say(ok=all([s.set_watch(p, d["on"]) for p in s.phones()]))
        elif c == "seen":
            say(at=list(shelf.seen.latest().values()))
        elif c == "stop":
            s.stop()
            say(ok=True)
        elif c == "start":
            say(port=s.start())
        else:
            say(phones=[p["name"] for p in s.phones().values()], got=s.got, pairing=s.pairing())


def t_watch():
    """P7-2 手機看電腦裡的影片：正常的手機看得到、讀得對；其他想得到的偷讀方法都要失敗"""
    d, link = tempfile.mkdtemp(), tempfile.mkdtemp()

    def put(name, body=None, head=b"\0\0\0\x20ftypisom"):
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(head + (os.urandom(3000) if body is None else body))
        return p
    big = put("片名.mp4", os.urandom((2 << 20) + 777))
    secret = put("secret.txt")
    fake = put("fake.mp4", b"MZ" * 900, b"MZ\x90\0" * 3)                       # 副檔名是影片，內容不是
    rows, ver = [], [1]

    def rec(path, status="完成", **k):
        return dict({"status": status, "file": path, "title": os.path.basename(str(path)), "url": PAGE, "height": 1080, "time": "2026-12-25 01:00"}, **k)

    def history(*r):
        rows[:] = r
        ver[0] += 1
    touched, real = [], (os.lstat, os.stat)
    pics = {}
    shelf = W.Shelf(link, lambda: (ver[0], list(rows), True), lambda: "", lambda p: pics.get(p))
    history(rec(big, title="好片\u202e\n"), rec(secret), rec(fake), rec(put("no.mp4"), "失敗"), rec(put("url.webm", None, b"\x1aE\xdf\xa3" * 3), title=PAGE), rec(big, title="舊的一筆"))
    st = Settings(link_phones={})
    s = make(st, limits={k: (100000, 60) for k in L.LIMITS}, shelf=shelf)
    p = Phone(s.port).pair(s)
    pid = p.fp[:16]

    def get(path, who=None):
        return (who or p).call("GET", path)
    vid0 = "0" * 32
    asks = ("/v1/videos/1", f"/v1/thumb/{vid0}", f"/v1/media/{vid0}/{'0' * 16}/0/10")
    ok(all(get(a) == (403, {"error": "NOT_ALLOWED"}) for a in asks) and get("/v1/info")[1]["watch"] is False, "剛配對的手機：預設不能看，三種請求都拒絕")
    ok(p.raw("GET", asks[0])[1]["error"] == "NOT_PAIRED", "沒簽章的：連有沒有權限都問不到")
    ok(s.set_watch(pid, True) and get("/v1/info")[1]["watch"] is True and not s.set_watch("f" * 16, True), "在電腦上允許這支手機")
    code, r = get("/v1/videos/1")
    ok(code == 200 and [v["title"] for v in r["videos"]] == ["好片", "fake.mp4", ""] and r["pages"] == 1, f"清單：只有完成的影片、同一個檔案一筆、片名是網址就不給 {r}")
    text = json.dumps(r, ensure_ascii=False)
    ok(d not in text and "http" not in text and "video.abc123" not in text and set(r["videos"][0]) == {"id", "ver", "title", "site", "height", "size", "time"}, "清單沒有檔案位置、沒有網址")
    v, bad = r["videos"][0], r["videos"][1]
    whole, at = b"", 0
    while at < v["size"]:
        code, b = get(f"/v1/media/{v['id']}/{v['ver']}/{at}/{1 << 20}")
        ok(code == 200 and isinstance(b, bytes), f"讀一塊 {at}")
        whole, at = whole + b, at + len(b)
    with open(big, "rb") as f:
        ok(whole == f.read(), "一塊一塊讀完，跟原檔一個位元組都不差")
    ok(get(f"/v1/media/{bad['id']}/{bad['ver']}/0/10")[1] == {"error": "GONE"}, "副檔名是影片、內容不是：不給")

    base = f"/v1/media/{v['id']}/{v['ver']}"
    for x in (f"{base}/0/0", f"{base}/0/{(1 << 20) + 1}", f"{base}/{v['size']}/1", f"{base}/{'9' * 15}/1", f"{base}/-1/5", f"{base}/00/5", f"{base}/0/5/", f"{base}/0/5?x=1",
              f"{base}/٠/5", f"/v1/media/../{v['ver']}/0/5", f"/v1/media/{v['id'].upper()}/{v['ver']}/0/5" if v["id"] != v["id"].upper() else f"{base}/x/5",
              "/v1/media/C:%5Cx.mp4/0/0/5", "/v1/videos/0", "/v1/videos/1000", "/v1/thumb/..%2f..%2fsettings.json"):
        try:
            code, r = get(x)
        except (UnicodeError, ValueError):                 # 手機端自己就送不出去的字
            continue
        ok(code == 400 and r["error"] == "BAD_FIELDS", f"壞參數：{x[:60]}")
    ok(get(f"/v1/media/{vid0}/{v['ver']}/0/5")[1]["error"] == "GONE", "亂猜的編號")
    ok(get(f"/v1/media/{shelf._id(secret)}/{v['ver']}/0/5")[1]["error"] == "GONE", "就算知道編號怎麼算，不在名單上的檔案也拿不到")
    ok(p.call("POST", "/v1/videos/1", {})[0] == 404 and p.call("POST", base + "/0/5", {})[0] == 404, "只能讀，沒有寫入的請求")

    # 動過手腳的紀錄：路徑指到別的地方。網路路徑連「看在不在」都不可以（一看就會連過去）
    unc = ["\\\\evil\\s\\a.mp4", "//evil/s/a.mp4", "\\\\?\\UNC\\evil\\s\\a.mp4", "\\\\.\\pipe\\a.mp4"]
    odd = [secret, "a.mp4", os.path.join(d, "x.mp4:evil.mp4") if sys.platform == "win32" else "x:y.mp4", big + "\0.mp4", d, None, 5, ["a.mp4"], ""]
    watch_net = lambda f: lambda q, *a, **k: (touched.append(q) if "evil" in str(q) else None, f(q, *a, **k))[1]     # noqa: E731
    os.lstat, os.stat = watch_net(real[0]), watch_net(real[1])
    try:
        history(*[rec(x) for x in unc + odd])
        ok(get("/v1/videos/1")[1]["videos"] == [] and not touched, "動過手腳的紀錄：一筆都不列，也沒有去碰網路路徑")
        for x in unc:
            ok(get(f"/v1/media/{shelf._id(x)}/{v['ver']}/0/5")[1]["error"] == "GONE" and get(f"/v1/thumb/{shelf._id(x)}")[1]["error"] == "GONE", f"直接用編號要 {x!r}")
        ok(not touched, "還是沒有去碰網路路徑")
    finally:
        os.lstat, os.stat = real
    # 下載資料夾設在 NAS。用 Windows 的路徑規則算（在 Linux 跑測試也一樣）：\\\\nas\\v 是最上層，「..」爬不出去；子資料夾就爬得出去，要擋
    import ntpath

    class Win:
        path, sep = ntpath, "\\"
    keep, W.os = W.os, Win
    try:
        dl = "//nas/v/dl"
        good = [("//nas/v/dl/a.mp4", dl), ("//NAS/V/DL/sub/a.mp4", "\\\\nas\\v\\dl\\"), ("//nas/v/a.mp4", "//nas/v"), ("C:\\v\\a.mp4", dl), ("C:\\v\\a.mp4", "")]
        evil = [("//nas/v/dl/../x/a.mp4", dl), ("//nas/v/dl/../../../evil/a.mp4", dl), ("//nas/v/dl2/a.mp4", dl), ("//nas/v2/a.mp4", "//nas/v"), ("//evil/v/dl/a.mp4", dl),
                ("//nasty/v/a.mp4", "//nas"), ("//evil/s/a.mp4", "C:\\x"), ("//evil/s/a.mp4", ""), ("\\\\?\\UNC\\evil\\s\\a.mp4", dl), ("C:\\v\\x.mp4:evil.mp4", ""), ("a.mp4", ""), ("C:a.mp4", "")]
        ok([x for x in good if not W.path_ok(*x)] == [], "下載資料夾在 NAS 或本機：裡面的影片收得到")
        ok([x for x in evil if W.path_ok(*x)] == [], "下載資料夾在 NAS：外面的、別台電腦的、用 .. 爬出去的都不收")
    finally:
        W.os = keep
    link_to = os.path.join(d, "link.mp4")
    try:
        os.symlink(big, link_to)
        history(rec(link_to))
        ok(get("/v1/videos/1")[1]["videos"] == [] and get(f"/v1/media/{shelf._id(link_to)}/{v['ver']}/0/5")[1]["error"] == "GONE", "捷徑（symlink）：不跟過去")
    except OSError:
        print("  - 這台電腦不能建 symlink，略過")

    # 檔案、紀錄中途變了
    history(rec(big))
    put("片名.mp4", os.urandom(5000))
    ok(get(f"{base}/0/5")[1] == {"error": "CHANGED"}, "播到一半檔案被換掉：說換過了，不會混在一起")
    v = get("/v1/videos/1")[1]["videos"][0]
    base = f"/v1/media/{v['id']}/{v['ver']}"
    ok(get(f"{base}/0/5")[0] == 200, "重新拿清單就能看")
    history()
    ok(get(f"{base}/0/5")[1]["error"] == "GONE", "電腦刪掉紀錄：馬上拿不到")
    history(rec(big))
    ok(get(f"{base}/0/5")[0] == 200, "名單先建好")
    rows[0]["file"] = secret                                # 紀錄被改了，版本號沒變
    ok(get(f"{base}/0/5")[1]["error"] == "GONE", "紀錄偷偷改成別的檔案：不給")
    rows[0]["file"] = put("other.mp4")
    ok(get(f"{base}/0/5")[1]["error"] == "GONE", "改成另一部真的影片也不給：編號跟檔案要對得上")
    history(*[rec(put(f"m{i}.mp4")) for i in range(60)])
    a, b = get("/v1/videos/1")[1], get("/v1/videos/2")[1]
    ok(len(a["videos"]) == 50 and len(b["videos"]) == 10 and a["pages"] == 2 and not {x["id"] for x in a["videos"]} & {x["id"] for x in b["videos"]}, "一頁 50 部")

    # 片名有壞掉的字元（半個表情符號）：只有那個字變成 ?，清單照樣拿得到
    history(rec(big, title="好\ud83d片"), rec(put("next.mp4"), title="下一部", time="\ud800"))
    ok([x["title"] for x in get("/v1/videos/1")[1]["videos"]] == ["好?片", "下一部"], "片名有壞掉的字元：清單不會整個打不開")

    # 縮圖
    history(rec(big))
    ok(get(f"/v1/thumb/{v['id']}")[1]["error"] == "LATER", "縮圖還在做")
    pics[big] = b"\xff\xd8jpeg"
    ok(get(f"/v1/thumb/{v['id']}") == (200, b"\xff\xd8jpeg"), "縮圖")
    pics[big] = b""
    ok(get(f"/v1/thumb/{v['id']}")[1]["error"] == "NO_THUMB", "做不出縮圖")

    # 幾支手機同時看、關掉權限、取消配對
    v = get("/v1/videos/1")[1]["videos"][0]
    base = f"/v1/media/{v['id']}/{v['ver']}"
    q, z = Phone(s.port, "第二支").pair(s), Phone(s.port, "第三支").pair(s)
    ok(get(f"{base}/0/5", q)[1]["error"] == "NOT_ALLOWED", "別支手機有權限，不代表這支也有")
    s.set_watch(q.fp[:16], True)
    s.set_watch(z.fp[:16], True)
    ok(get(f"{base}/0/5")[0] == 200 and get(f"{base}/0/5", q)[0] == 200 and get(f"{base}/0/5", z) == (429, {"error": "BUSY"}), "最多兩支手機同時看")
    s.watching[q.fp[:16]] = (v["id"], time.monotonic() - 60)
    ok(get(f"{base}/0/5", z)[0] == 200, "有一支不看了，第三支就能看")

    def held(who):
        """開著一條連線，拿到一塊之後留著"""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        c = http.client.HTTPSConnection("127.0.0.1", who.port, timeout=5, context=ctx)
        c.request("GET", f"{base}/0/5", headers=who.sign("GET", f"{base}/0/5", b""))
        r = c.getresponse()
        assert r.status == 200 and len(r.read()) == 5
        return c

    def dead(c, who):
        try:
            c.sock.settimeout(3)
            return c.sock.recv(1) == b""
        except TimeoutError:
            return False                                   # 連線還開著
        except OSError:
            return True
    c = held(p)
    s.set_watch(pid, False)
    ok(dead(c, p) and get(f"{base}/0/5")[1]["error"] == "NOT_ALLOWED" and get("/v1/jobs")[0] == 200, "關掉權限：正在播的馬上切斷；送影片的功能不受影響")
    s.watching.clear()
    c = held(q)
    s.unpair(q.fp[:16])
    ok(dead(c, q) and get(f"{base}/0/5", q)[1]["error"] == "NOT_PAIRED", "取消配對：正在播的馬上切斷")
    ok(all(m.get("watch") is not True for k, m in st["link_phones"].items() if k != z.fp[:16]), "權限跟著每一支手機")
    s.stop()

    s = make(Settings(link_phones={}), limits={**L.LIMITS, "any": (20, 60), "media": (5, 60)}, shelf=shelf)
    p = Phone(s.port).pair(s)
    s.set_watch(p.fp[:16], True)
    codes = [get(f"{base}/0/5")[0] for _ in range(7)]
    ok(codes[:5] == [200] * 5 and codes[-1] == 429 and get("/v1/jobs")[0] == 200, f"讀太快就擋，而且不會佔掉送影片的額度 {codes}")
    s.stop()
    s = make(Settings(link_phones={}))
    p = Phone(s.port).pair(s)
    i = p.call("GET", "/v1/info")[1]
    ok(i["features"] == ["jobs"] and p.call("GET", "/v1/videos/1")[1]["error"] == "NOT_FOUND", "沒有書架的版本：不說自己有這個功能")
    s.stop()
    again = W.Shelf(link, lambda: (1, [rec(big)], True))
    ok(again._id(big) == v["id"], "電腦版重開：編號不變（之後接著看要用）")


def t_seen():
    """P7-3 手機看到哪裡：只有允許看影片的手機能寫，只能寫數字，互相看不到，檔案裡看不出是哪一部"""
    d, link = tempfile.mkdtemp(), tempfile.mkdtemp()
    path = os.path.join(link, "seen.json")

    def put(name, n=3000):
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(b"\0\0\0\x20ftypisom" + os.urandom(n))
        return p
    films = [put("祕密片名.mp4"), put("b.mp4")]
    rows, ver = [], [0]

    def history(*files):
        rows[:] = [{"status": "完成", "file": f, "title": os.path.basename(f), "url": PAGE, "height": 720, "time": "2026-12-25 10:00"} for f in files]
        ver[0] += 1
    history(*films)
    new = lambda: W.Shelf(link, lambda: (ver[0], list(rows), True))  # noqa: E731
    shelf, st, big = new(), Settings(link_phones={}), {k: (100000, 60) for k in L.LIMITS}
    s = make(st, limits=big, shelf=shelf)
    p, q = Phone(s.port).pair(s), Phone(s.port, "第二支").pair(s)

    def seen(v, at, n=1500, who=None, **k):
        return (who or p).call("POST", "/v1/seen", dict({"id": v["id"], "ver": v["ver"], "at": at, "len": n}, **k))

    def videos(who=None):
        return (who or p).call("GET", "/v1/videos/1")[1]["videos"]

    def disk():
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None
    s.set_watch(q.fp[:16], True)
    v, w = videos(q)
    ok(seen(v, 60) == (403, {"error": "NOT_ALLOWED"}) and disk() is None, "沒有權限的手機：不能存，檔案沒有出現")
    ok(seen({"id": "0" * 32, "ver": "0" * 16}, 5)[1]["error"] == "NOT_ALLOWED" and seen(v, "x")[1]["error"] == "NOT_ALLOWED", "沒有權限的手機：問不出編號對不對")
    ok(p.raw("POST", "/v1/seen", b"{}", {"Content-Type": "application/json"})[1]["error"] == "NOT_PAIRED", "沒簽章的：不理")
    s.set_watch(p.fp[:16], True)
    ok("resume" in p.call("GET", "/v1/info")[1]["features"] and all("at" not in x for x in videos()), "還沒看過：清單沒有位置")
    ok(seen(v, 754) == (200, {"ok": True}) and [x.get("at") for x in videos()] == [754, None], "存了 12:34，清單拿得到")
    ok(all("at" not in x for x in videos(q)), "別支手機看不到")
    ok(shelf.marks() == {films[0]: 754} and W.clock(754) == "12:34" and W.clock(3725) == "1:02:05", "電腦知道是哪一部、看到哪裡")
    t = disk()
    ok("祕密" not in t and ".mp4" not in t and d not in t and json.dumps(d)[1:-1] not in t and "http" not in t and "abc123" not in t, "存檔裡沒有片名、網址、檔案位置")
    for bad in ({"at": -1}, {"at": 1501}, {"len": 86401}, {"at": 1.5}, {"at": "5"}, {"at": True}, {"at": None}, {"at": 10 ** 40, "len": 10 ** 41}, {"len": "x"}, {"id": "../" + "0" * 29},
                {"id": films[0]}, {"id": v["id"].upper() + "A"}, {"id": 5}, {"id": [v["id"]]}, {"ver": ""}, {"ver": None}, {"path": "C:\\x"}, {"title": "x"}):
        x = dict(bad)
        r = seen(v, x.pop("at", 5), x.pop("len", 1500), **x)
        ok(r == (400, {"error": "BAD_FIELDS"}) and disk() == t, f"壞參數：不收，檔案沒有變 {str(bad)[:60]}")
    ok(p.call("POST", "/v1/seen", {"id": v["id"], "ver": v["ver"], "at": 5})[1]["error"] == "BAD_FIELDS", "少一個欄位")
    ok(seen({"id": "0" * 32, "ver": v["ver"]}, 5)[1]["error"] == "GONE" and seen({"id": v["id"], "ver": "0" * 16}, 5)[1]["error"] == "CHANGED" and disk() == t, "不在名單上、版本不對：不存")
    ok(p.call("GET", "/v1/seen")[0] == 404, "只能存，不能另外拿整份")

    again = new()
    ok(again.seen.of(p.fp[:16])[v["id"]][:3] == [v["ver"], 754, 1500], "電腦版重開：還在")
    seen(w, 90, who=q)
    ok(shelf.marks() == {films[0]: 754, films[1]: 90}, "兩支手機各看各的")
    ok(seen(v, 0)[0] == 200 and "at" not in videos()[0] and seen(v, 0)[0] == 200, "0＝清掉，清兩次也沒事")
    seen(v, 100)
    put("祕密片名.mp4", 4000)
    ok("at" not in videos()[0] and videos()[0]["ver"] != v["ver"], "檔案換過了：舊的位置不給")
    v = videos()[0]
    seen(v, 100)
    history(films[1])
    shelf.tidy()
    ok(v["id"] not in disk() and w["id"] in disk(), "刪掉紀錄：那一部的位置也刪掉，別部還在")
    history(*films)
    ok("at" not in videos()[0], "紀錄再加回來也不會冒出來")
    seen(v, 100)
    s.set_watch(p.fp[:16], False)
    ok(seen(v, 200)[1]["error"] == "NOT_ALLOWED", "取消權限：不能再存")
    s.unpair(p.fp[:16])
    ok(p.fp[:16] not in disk() and q.fp[:16] in disk(), "取消配對：那支手機的刪掉，別支還在")

    class Slow(W.Shelf):
        def check_mark(self, x):
            r = super().check_mark(x)
            s.unpair(q.fp[:16])                              # 檢查檔案的時候，使用者剛好在電腦上取消配對
            return r
    s.shelf = Slow(link, shelf.history)
    try:
        seen(w, 95, who=q)
    except (OSError, http.client.HTTPException):
        pass                                                 # 取消配對會把這條連線切斷
    ok(q.fp[:16] not in disk() and s.shelf.seen.latest() == {}, "檢查到一半被取消配對：不會又寫回去")
    s.stop()

    # 塞滿、壞檔
    big_one = W.Seen(path)
    pid = "a" * 16
    for i in range(W.MAX_SEEN + 5):
        big_one.put(pid, f"{i:032x}", "0" * 16, 5, 10)
    big_one.put(pid, f"{5:032x}", "0" * 16, 6, 10)             # 又看了一次：變成最新的
    big_one.put(pid, "f" * 32, "0" * 16, 5, 10)
    got = big_one.of(pid)
    ok(len(got) == W.MAX_SEEN and f"{5:032x}" in got and f"{6:032x}" not in got and "f" * 32 in got, "最多 200 部，刪最久沒看的")
    good = ["0" * 16, 5, 10, 1]
    for text, want in (("{", {}), ("[1]", {}), ("[" * 100000, {}), ('{"a": 1}', {}),
                       (json.dumps({pid: {"1" * 32: good, "../x": good, "2" * 32: ["0" * 16, "5", 10, 1], "3" * 32: ["0" * 16, 50, 10, 1], "4" * 32: 7}, "壞": {"1" * 32: good}}), {"1" * 32: 5})):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        ok(W.Seen(path).latest() == want, f"存檔壞掉或被改過：不對的丟掉，不會當掉 {text[:20]!r}")
    s = make(Settings(link_phones={}), limits={**big, "seen": (3, 60)}, shelf=new())
    ok(s.shelf.seen.latest() == {}, "開服務時：已經沒配對的手機留下的刪掉")
    p = Phone(s.port).pair(s)
    s.set_watch(p.fp[:16], True)
    v = videos()[0]
    ok([seen(v, 40)[0] for _ in range(4)] == [200, 200, 200, 429] and len(videos()) == 2, "存太快就擋，看影片不受影響")
    s.stop()


def t_public_network():
    """Windows 的網路類型：跟 PowerShell 問到的一樣；在 GitHub 的測試機上真的改成公用、私人各看一次"""
    if sys.platform != "win32":
        ok(L.public_addresses() == set(), "不是 Windows：不提醒")
        return
    import subprocess
    import uuid

    def ps(cmd):
        return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, check=True, timeout=90).stdout.strip()
    ask = ("Get-NetConnectionProfile | ForEach-Object { $a = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue; "
           "if ($a) { \"$($a.InterfaceGuid) $([int]$_.NetworkCategory) $($_.InterfaceIndex)\" } }")
    rows = [x.split() for x in ps(ask).splitlines() if x.strip()]
    cats = L._categories()
    ok(rows and all(cats.get(uuid.UUID(g)) == int(c) for g, c, _ in rows), f"網路類型跟 Windows 說的一樣（{len(rows)} 個）")
    cards = L._adapters()
    mine = [(uuid.UUID(g), c, i) for g, c, i in rows if any(L.is_lan(ip) for ip in cards.get(uuid.UUID(g), []))]
    ok(all(ip in L.lan_addresses() for g, _, _ in mine for ip in cards[g] if L.is_lan(ip)), "網卡的位址對得上")
    if not os.environ.get("GITHUB_ACTIONS"):
        return                                             # 不要動自己電腦的網路設定
    ok(mine, "測試機有接到路由器的網卡")
    g, old, idx = mine[0]
    ips = {ip for ip in cards[g] if L.is_lan(ip)}
    try:
        for name, want in (("Public", True), ("Private", False)):
            ps(f"Set-NetConnectionProfile -InterfaceIndex {idx} -NetworkCategory {name}")
            ok((ips <= L.public_addresses()) == want and bool(ips & L.public_addresses()) == want, f"改成 {name}：{'要' if want else '不'}提醒")
    finally:
        if old in ("0", "1"):
            ps(f"Set-NetConnectionProfile -InterfaceIndex {idx} -NetworkCategory {'Private' if old == '1' else 'Public'}")
    for _ in range(200):
        L.public_addresses()
    ok(True, "連問 200 次不會壞")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(sys.argv[2])
        sys.exit(0)
    for fn in (t_vectors, t_pair_and_send, t_restart, t_mitm, t_pair_limits, t_unlucky_moments, t_forge, t_replay_after_restart, t_start_clock, t_urls, t_network, t_address_change, t_find, t_parallel, t_http_strict,
               t_watch, t_seen, t_public_network):
        print(fn.__name__)
        fn()
    print(f"::notice title=手機連動測試::{N[0]} 項全部通過")
