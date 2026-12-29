"""續傳不白費、卡住會放手：python .github/stall_test.py（只連自己開的本機假伺服器）

・已經有半成品，接著下載時第一下遇到 503 → 等一下再問，不能改走一般下載從頭來
・每條連線很慢時按暫停，2 秒內停
・伺服器幾乎停住／完全不給資料 → 當成逾時、保留半成品、讓下一部開始
・使用者把速度上限設很低時，不能誤判成卡住
為了不要真的等 60 秒，測試把「多久算卡住」調短（正式值另外核對）。
"""
# ruff: noqa: E501
import glob
import hashlib
import http.server
import logging
import os
import random
import sys
import tempfile
import threading
import time

HOME = tempfile.mkdtemp(prefix="vhstall_")
os.environ.update(VIDEO_HELPER_HOME=HOME, VH_NEXUS_ROOT=os.path.join(HOME, "nexus"), NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
ROOT = os.environ.get("VH_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import video_helper_app as a  # noqa: E402

logging.getLogger("vh").disabled = True
PASS, FAIL = [], []


def ok(cond, what):
    (PASS if cond else FAIL).append(what)
    print(("✅ " if cond else "❌ ") + what, flush=True)


SIZE = 16_000_000
DATA = random.Random(1).randbytes(SIZE)
S = {"mode": "ok", "sent": 0, "refuse": 0}
STOP = threading.Event()


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *x):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        mode = S["mode"]
        rng = self.headers.get("Range") if not mode.startswith("norange") else None
        if S["refuse"] and self.headers.get("Range") == "bytes=0-0":
            S["refuse"] -= 1
            self.send_response(503)
            self.send_header("Content-Length", "0")
            return self.end_headers()
        p, q = (rng or "bytes=0-").split("=")[1].split("-")
        x, y = int(p), int(q or SIZE - 1)
        self.send_response(206 if rng else 200)
        if rng:
            self.send_header("Content-Range", f"bytes {x}-{y}/{SIZE}")
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(y - x + 1))
        self.end_headers()
        if self.command == "HEAD":
            return
        step, wait = {"ok": (65536, 0), "steady": (65536, .1), "slow": (2000, .25), "crawl": (10, .25),
                      "silent": (0, 0), "norange": (10, .25), "norange-silent": (0, 0), "capped": (65536, 0)}[mode]
        if y == x:
            step, wait = 1, 0
        try:
            while x <= y and not STOP.is_set():
                if not step:
                    STOP.wait(60)
                    return
                b = DATA[x:min(y + 1, x + step)]
                self.wfile.write(b)
                self.wfile.flush()
                x += len(b)
                if rng and y > int(p):
                    S["sent"] += len(b)
                time.sleep(wait)
        except OSError:
            pass


class Srv(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *x):
        pass


srv = Srv(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/v.mp4"
PAGE = "https://www.xvideos.com/video.abc123/test"


def leftover(dest):
    return sum(os.path.getsize(p) for p in glob.glob(glob.escape(dest) + ".part[0-9]*"))


def pull(dest, pause_after=None, limit=40):
    """跑 parallel_download；回傳 (例外, 花的秒數, 按暫停後幾秒停)"""
    ev, box, t0 = threading.Event(), [], time.monotonic()

    def run():
        try:
            box.append(a.parallel_download(URL, {}, dest, cancel_event=ev, keep_partials=lambda: True))
        except BaseException as e:
            box.append(e)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    pressed = None
    if pause_after is not None:
        th.join(pause_after)
        pressed = time.monotonic()
        ev.set()
    th.join(limit)
    if th.is_alive():
        ev.set()
        th.join(limit)
        return "還沒停", time.monotonic() - t0, None
    return box[0], time.monotonic() - t0, pressed and time.monotonic() - pressed


def half(name):
    """先做出一份半成品（抓到兩成就暫停）"""
    dest = os.path.join(HOME, name)
    S.update(mode="steady", sent=0, refuse=0)
    ev, box = threading.Event(), []

    def run():
        try:
            box.append(a.parallel_download(URL, {}, dest, cancel_event=ev, keep_partials=lambda: True))
        except BaseException as e:
            box.append(e)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    while th.is_alive() and leftover(dest) < SIZE * .2:
        time.sleep(.02)
    ev.set()
    th.join(30)
    return dest, leftover(dest), box[0]


# ---------- 半成品＋一次 503 ----------
ok(a.STALL_SECONDS == 60 and a.STALL_BYTES == 65536 and a.STALL_SECONDS + a.READ_TIMEOUT <= 90, "正式的門檻：60 秒收不到 64 KB；最慢 90 秒內放手")
dest, kept, r = half("a.mp4")
ok(isinstance(r, a.Paused) and SIZE * .1 < kept < SIZE * .95, f"先下載一部分再暫停（{kept / 1e6:.1f} MB）")
S.update(mode="ok", sent=0, refuse=1)
r, _, _ = pull(dest)
ok(isinstance(r, dict) and r["resumed"] == kept, f"接著下載時第一下 503：等一下再問，還是接著抓（{type(r).__name__}）")
ok(os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).digest() == hashlib.sha256(DATA).digest(), "完成的檔案 SHA-256 一樣")
ok(S["sent"] < SIZE - kept + 7 * a.CHECK_TAIL, f"只多抓了 {S['sent'] / 1e6:.1f} MB")

# ---------- 很慢時按暫停 ----------
S.update(mode="slow", refuse=0)                         # 每條 8 KB/s
r, _, stopped = pull(os.path.join(HOME, "b.mp4"), pause_after=2)
ok(isinstance(r, a.Paused) and stopped is not None and stopped <= 2, f"每條 8 KB/s：按暫停 {stopped and round(stopped, 1)} 秒停")

# ---------- 卡住 ----------
real = a.STALL_SECONDS, a.READ_TIMEOUT
a.STALL_SECONDS, a.READ_TIMEOUT = 4, 3
for mode, name in (("crawl", "幾乎停住（每秒 40 位元組）"), ("silent", "一點資料都不給")):
    dest, kept, _ = half(f"c-{mode}.mp4")
    S.update(mode=mode)
    r, sec, _ = pull(dest, limit=20)
    info = a.classify_error(str(r))
    ok(isinstance(r, Exception) and info["kind"] == "timeout" and sec < 10, f"{name}：{sec:.1f} 秒當成逾時（{str(r)[:40]}）")
    ok(leftover(dest) >= kept > 0, f"{name}：半成品還在（{leftover(dest) / 1e6:.1f} MB）")

# 一般下載（伺服器不支援分段）也一樣
for mode, name in (("norange", "一般下載幾乎停住"), ("norange-silent", "一般下載一點資料都不給")):
    S.update(mode=mode)
    out = tempfile.mkdtemp(dir=HOME)
    fmt = {"id": "mp4", "height": 720, "size": SIZE, "exact": True, "audio": True, "direct": True, "url": URL, "headers": {},
           "media": {"url": URL, "referer": PAGE, "title": "片"}}
    box, ev, t0 = [], threading.Event(), time.monotonic()


    def general():
        try:
            box.append(a.run_download(PAGE, fmt, out, cancel_event=ev, stats={}))
        except BaseException as e:
            box.append(e)


    th = threading.Thread(target=general, daemon=True)
    th.start()
    th.join(40)
    r = "還沒停" if th.is_alive() else box[0]
    ev.set()
    ok(isinstance(r, Exception) and a.classify_error(str(r))["kind"] == "timeout", f"{name}：{time.monotonic() - t0:.0f} 秒當成逾時（{str(r)[-40:]}）")

# ---------- 速度上限很低不能誤判 ----------
a.STALL_SECONDS = 2
a.THROTTLE.set_mbps(.05)                                # 約 6 KB/s：2 秒收不到 64 KB 是正常的
st = a._Stall()
slow_ok = True
for i in range(1, 9):
    time.sleep(.5)
    slow_ok &= not st.check(i * 3125)                   # 剛好照上限在收
ok(slow_ok, "速度上限 0.05 Mbps、照上限在收 → 不算卡住")
st = a._Stall()
time.sleep(2.1)
ok(st.check(0), "有上限但完全沒收到 → 還是算卡住")
a.THROTTLE.set_mbps(0)
a.STALL_SECONDS, a.READ_TIMEOUT = real

STOP.set()
print(f"\n通過 {len(PASS)}、失敗 {len(FAIL)}")
if FAIL:
    print("::error title=續傳與卡住::" + "；".join(FAIL)[:900])
os._exit(1 if FAIL else 0)
