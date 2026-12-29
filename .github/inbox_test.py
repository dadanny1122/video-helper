"""收件不遺失（build.yml，Windows；Linux 用 xvfb-run）：python .github/inbox_test.py
手機、瀏覽器把影片送到電腦，電腦回了 ok，之後不管在哪一刻當掉，重開都還在，也不會變成兩筆。
真的開視窗、真的走網路（手機＝link_test.py 的 Phone，瀏覽器＝真的 HTTP），只連 127.0.0.1；只有「讀網頁」和「下載」是假的。

--latency：送 200 部，量電腦多久回覆（舊版程式也能跑，用來比較）
"""
# ruff: noqa: E501
import builtins
import http.client
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

OUTSIDE = []                                                     # 想連到這台電腦以外的地方：全部擋下、記起來，最後要是 0


def _only_here(fn, where):
    def run(*x, **k):
        host = where(*x)
        if host is not None and host not in ("127.0.0.1", "localhost", b"127.0.0.1", "0.0.0.0"):
            OUTSIDE.append(str(host))
            raise OSError(f"測試不准連外面：{host}")
        return fn(*x, **k)
    return run


for _k in ("connect", "connect_ex"):                             # 要在載入程式之前換掉
    setattr(socket.socket, _k, _only_here(getattr(socket.socket, _k), lambda s, addr: addr[0] if s.type == socket.SOCK_STREAM and isinstance(addr, tuple) else None))
    # UDP 的 connect 不算：那是問「平常用哪張網卡」，不會送出任何東西（vh_link.lan_addresses、nexus）
socket.getaddrinfo = _only_here(socket.getaddrinfo, lambda host, *x: None if host == socket.gethostname() else host)       # 查自己的名字不算

CHILD = len(sys.argv) > 2 and sys.argv[1] == "--child"           # 給「程式被強制關掉」用的分身
os.environ["VIDEO_HELPER_HOME"] = LOGS = sys.argv[2] if CHILD else tempfile.mkdtemp()     # 日誌只有一份，放第一個資料夾
os.environ["VH_NEXUS_ROOT"] = os.path.join(LOGS, "nexus")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".github"))
import tkinter as tk  # noqa: E402

import link_test as P  # noqa: E402  手機的演員
import vh_queue as VQ  # noqa: E402
import video_helper_app as a  # noqa: E402

a.check_update = lambda q: None                                  # 不連外面


def too_early(url, *x, **k):
    """程式一打開（測試還沒換成假的）就自己去讀網頁或下載：不可以"""
    EARLY.append(url)
    raise RuntimeError("還沒按繼續就連網")


EARLY = []
a.analyze_url = a.analyze_media = a.run_download = too_early
a.BRIDGE_PORTS = P.free_ports()
LINK_PORTS = P.free_ports()
_serve = a.ThreadingHTTPServer.serve_forever
a.ThreadingHTTPServer.serve_forever = lambda self, poll_interval=.02: _serve(self, poll_interval)      # 關掉時不用每次等半秒（要關幾百次）
if a.I18N:
    a.I18N.set_lang("zh")
fails, passed, WINDOWS, ROOTS = [], 0, [], []                               # 開過的視窗都留著（原因看 resume_test.py）
SITE = "https://www.xvideos.com/video."


def page(name):
    return f"{SITE}{name}/secret-{name}"


def ok(cond, msg):
    global passed
    print(("✅ " if cond else "❌ ") + msg, flush=True)
    if cond:
        passed += 1
    else:
        fails.append(msg)
        print(f"::error title=收件不遺失::{msg}", flush=True)
    return cond


# ---------- 停電：在第 at 個點把整台電腦停掉，之後一個位元組都寫不進去 ----------
class Crash(BaseException):
    """不是 Exception：程式裡的 except 都接不到，跟真的當掉一樣"""


class Power:
    def __init__(self):
        self.armed, self.off, self.n, self.at, self.names = False, False, 0, 0, []
        self.lock = threading.Lock()

    def arm(self, at):
        self.armed, self.off, self.n, self.at, self.names = True, False, 0, at, []

    def tick(self, name):
        if not self.armed:
            return
        with self.lock:
            if not self.off:
                self.n += 1
                self.names.append(name)
                self.off = self.n == self.at
            if self.off:
                raise Crash(name)


POWER = Power()
threading.excepthook = lambda e: None if issubclass(e.exc_type, Crash) else threading.__excepthook__(e)
REAL = {k: getattr(os, k) for k in ("fsync", "replace", "remove")}


class HalfFile:
    """寫檔：開檔、寫到一半、寫完還沒 fsync 都可以停電"""

    def __init__(self, path, *x, **k):
        self.name = os.path.basename(path)
        POWER.tick(f"{self.name} 開檔前")
        self.f, self.buf = builtins.open(path, *x, **k), []

    def write(self, s):
        self.buf.append(s)

    def flush(self):
        s, self.buf = "".join(self.buf), []
        if s:
            self.f.write(s[:len(s) // 2])
            self.f.flush()
            POWER.tick(f"{self.name} 寫到一半")
            self.f.write(s[len(s) // 2:])
        self.f.flush()

    def fileno(self):
        return self.f.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *x):
        try:
            if x[0] is None:
                self.flush()
        finally:
            self.f.close()


def _fsync(fd):
    POWER.tick("fsync 前")
    REAL["fsync"](fd)


def _around(name):
    def run(p, *x):
        if not str(p).endswith((".json", ".tmp")):
            return REAL[name](p, *x)
        POWER.tick(f"{os.path.basename(p)} {name} 前")
        REAL[name](p, *x)
        POWER.tick(f"{os.path.basename(p)} {name} 後")
    return run


def hook_disk():
    VQ.open = lambda p, mode="r", *x, **k: HalfFile(p, mode, *x, **k) if "w" in mode else builtins.open(p, mode, *x, **k)
    os.fsync, os.replace, os.remove = _fsync, _around("replace"), _around("remove")


def _step(cls, name):
    """這個處理步驟的前後也各算一個點"""
    fn = getattr(cls, name)

    def run(self, *x, **k):
        POWER.tick(f"{name} 前")
        r = fn(self, *x, **k)
        POWER.tick(f"{name} 後")
        return r
    setattr(cls, name, run)


for _n in ("phone_register", "remote_register", "on_remote_enqueue", "on_remote_analyzed", "on_remote_failed", "enqueue", "finish_task"):
    _step(a.App, _n)
_step(a.VL.LinkServer, "add_job")


# ---------- 一台電腦（資料夾留著，記憶體每次都是新的）----------
class Pc:
    def __init__(self, home, listen=True, web=None):
        os.environ["VIDEO_HELPER_HOME"] = self.home = home
        os.environ["VH_NEXUS_ROOT"] = os.path.join(home, "nexus")
        self.out = os.path.join(home, "影片")
        os.makedirs(self.out, exist_ok=True)
        root = tk.Tk()
        ROOTS.append(root)                                       # 開到一半當掉的，視窗也不能被別的執行緒回收
        after = root.after
        root.after = lambda ms, *x: after(ms if ms == "idle" else min(int(ms), 10) if ms <= 100 else ms, *x)    # 視窗的 0.1 秒縮成 0.01 秒，測試快一點
        root.report_callback_exception = self.broken
        self.errors, self.reads, self.pulls = [], [], []
        self.gate, self.read_gate = threading.Event(), threading.Event()
        self.gate.set()
        self.read_gate.set()
        self.app = app = a.App(root, web=web)
        WINDOWS.append(app)
        app.analyze_fn, app.download_fn = self.read, self.pull
        app.analyze_media_fn = lambda m, h: self.read(m["referer"])
        if listen:
            app.link.addresses, app.link.ports, app.link.find_port = (lambda: ["127.0.0.1"]), LINK_PORTS[:2], LINK_PORTS[2]
            app.link.limiter = a.VL.RateLimiter({k: (100000, 60) for k in a.VL.LIMITS})
            app.link.start()
            app.bridge.rate_ok = lambda: True
            app.bridge.start()

    def broken(self, t, e, tb):
        if not issubclass(t, Crash):
            self.errors.append(f"{t.__name__}: {e}")

    def read(self, url):
        POWER.tick("讀網頁前")
        self.reads.append(url)
        self.read_gate.wait(60)
        name = re.search(r"video\.([a-z0-9]+)/", url)[1]
        if name.startswith("bad"):
            raise RuntimeError(f"網站沒有回應 {url}")
        POWER.tick("讀網頁後")
        return f"片名{name}", 60, [{"id": "x", "height": 720, "size": 1000, "exact": True, "audio": True, "direct": True, "url": "", "headers": {}}], 0

    def pull(self, url, fmt, out, on_progress=None, stats=None, cancel_event=None, **k):
        """假下載：檔名的規則跟真的一樣（同一個任務接著寫同一個檔，別的任務會變成「 (2)」）"""
        POWER.tick("下載前")
        self.pulls.append(url)
        name = re.search(r"video\.([a-z0-9]+)/", url)[1]
        root = (stats.get("resume") or {}).get("root") or VQ.pick_root(os.path.join(out, f"片名{name}"))
        stats["root"] = root
        with builtins.open(root + ".mp4.part", "w") as f:
            f.write("x")
        end = time.time() + 5                                    # 真的下載要好幾秒，這時檔名早就存好了
        while time.time() < end and not POWER.off:
            on_progress(300, 1000, 1000, 1)
            if not self.app.settings["keep_history"] or any(t["root"] == root for t in json.loads(self.app.qstore._last or "[]")):
                break
            time.sleep(.02)
        while not self.gate.wait(.02):
            if cancel_event.is_set():
                raise a.Paused() if k["keep_partials"]() else a.Cancelled()
        POWER.tick("下載完、還沒回報")
        REAL["replace"](root + ".mp4.part", root + ".mp4")
        return root + ".mp4", None

    # ---- 讓視窗動 ----
    def run(self, until=None, sec=10):
        end = time.time() + sec
        while time.time() < end and not POWER.off:
            self.app.root.update()
            if until and until():
                return True
            time.sleep(.002)
        return bool(until and until())

    def bg(self, fn):
        box = {}

        def work():
            try:
                box["r"] = fn()
            except Exception as e:
                box["r"] = (0, {"error": type(e).__name__})
        th = threading.Thread(target=work)
        th.start()
        while th.is_alive():
            if not POWER.off:
                self.app.root.update()
            time.sleep(.002)
        return box["r"]

    # ---- 送件 ----
    def phone(self, ph, method, path, d=None):
        ph.port = self.app.link.port
        return self.bg(lambda: ph.call(method, path, d))

    def send(self, ph, name, jid=None, **k):
        return self.phone(ph, "POST", "/v1/jobs", {"id": jid or secrets.token_hex(16), "url": page(name), "height": 720, "title": f"片名{name}", **k})

    def jobs(self, ph):
        r = self.phone(ph, "GET", "/v1/jobs")[1]
        return {j["id"]: j for j in r.get("jobs", [])}

    def web(self, method, path, d=None):
        def go():
            c = http.client.HTTPConnection("127.0.0.1", self.app.bridge.port, timeout=10)
            try:
                c.request(method, path, json.dumps(d) if d else None, {"X-VH": "1", "X-VH-Token": TOKEN, "Content-Type": "application/json"})
                r = c.getresponse()
                return r.status, json.loads(r.read())
            finally:
                c.close()
        return self.bg(go)

    def enqueue(self, name):
        return self.web("POST", "/enqueue", {"url": page(name), "height": 720, "title": f"片名{name}"})

    def close(self, clean=False):
        """clean＝使用者正常結束；不然就是當掉：什麼都不存，直接消失"""
        self.gate.set()
        self.read_gate.set()
        if clean:
            self.app.quit_app()
            return
        POWER.off = POWER.armed = True                           # 還在跑的執行緒也不能再寫東西
        self.app.quitting = True
        self.app.link.stop()
        self.app.bridge.stop()
        if self.app.nexus:
            self.app.nexus.close()
        self.app.root.destroy()
        for t in threading.enumerate():                          # 等舊的都死透，才算斷電
            if t is not threading.current_thread() and getattr(t, "_target", None) and t.name.startswith("Thread-"):
                t.join(.5)
        POWER.arm(0)
        POWER.armed = False

    def done(self, name):
        return [r for r in self.app.history.items if r["url"] == page(name) and r["status"] == a.DONE]

    def files(self, name):
        return [f for f in os.listdir(self.out) if f.startswith(f"片名{name}") and f.endswith(".mp4")]


def text_in(folder):
    """整個資料夾（含日誌、.tmp、.bad）的內容，找有沒有留下不該留的字"""
    out = {}
    for d, _, fs in os.walk(folder):
        for f in fs:
            with builtins.open(os.path.join(d, f), "rb") as h:
                out[os.path.relpath(os.path.join(d, f), folder)] = h.read().decode("utf-8", "replace")
    return out


def leaks(folder, *words):
    return sorted({f"{f}:{w}" for f, s in text_in(folder).items() for w in words if w in s})


def fresh(**settings):
    """已經配對好的新電腦：從樣板複製"""
    d = os.path.join(tempfile.mkdtemp(), "pc")
    shutil.copytree(TEMPLATE, d)
    p = os.path.join(d, "settings.json")
    s = json.load(builtins.open(p, encoding="utf-8"))
    s.update(download_dir=os.path.join(d, "影片"), **settings)
    json.dump(s, builtins.open(p, "w", encoding="utf-8"))
    return d


def template():
    """配對一支手機、一個瀏覽器"""
    global TOKEN
    TOKEN = ""
    pc = Pc(tempfile.mkdtemp())
    for k, v in (("setup_seen", True), ("tray_always", False), ("show_home", False), ("ui", "classic")):
        pc.app.settings[k] = v
    ph, other = P.Phone(pc.app.link.port).pair(pc.app.link), P.Phone(pc.app.link.port, "第二支").pair(pc.app.link)
    TOKEN = pc.web("POST", "/pair", {"code": pc.app.bridge.new_pair_code()})[1]["token"]
    pc.app.settings.save()
    pc.close()
    return pc.home, ph, other


def inbox_text(home):
    p = os.path.join(home, "inbox.json")
    return builtins.open(p, encoding="utf-8").read() if os.path.exists(p) else ""


# ---------- 分身：等著被強制關掉 ----------
def child():
    global TOKEN
    a.BRIDGE_PORTS, LINK_PORTS[:] = [int(sys.argv[3])], [int(x) for x in sys.argv[4:7]]
    TOKEN = ""
    pc = Pc(sys.argv[2])
    pc.app.bridge.rate_ok = lambda: True
    (pc.gate if sys.argv[7] == "pull" else pc.read_gate).clear()
    if OUTSIDE or EARLY:
        sys.exit("分身想連外面")
    print("READY", pc.app.link.port, pc.app.bridge.port, flush=True)
    while True:
        pc.app.root.update()
        time.sleep(.005)


if CHILD:
    child()
TEMPLATE, PHONE, OTHER = template()


# ---------- 量回覆要多久 ----------
def latency(n=200, **settings):
    pc = Pc(fresh(**settings))
    pc.read_gate.clear()                                         # 都還沒讀完：收件匣最滿的時候
    media = "https://cdn77-vid.xvideos-cdn.com/" + "a" * 300 + ".mp4"
    ms, good = [], 0
    for i in range(n):
        d = {"id": secrets.token_hex(16), "url": page(f"t{i}"), "media": media, "height": 720, "title": "片名" * 20}
        box = {}

        def one():
            PHONE.port = pc.app.link.port
            t = time.perf_counter()
            box["r"] = PHONE.call("POST", "/v1/jobs", d)
            box["ms"] = (time.perf_counter() - t) * 1000
        pc.bg(one)
        ms.append(box["ms"])
        good += box["r"][0] == 200
    pc.close()
    ms.sort()
    return ms[n // 2], ms[int(n * .95)], good


if "--latency" in sys.argv:
    for name, k in (("保留紀錄", {}), ("不留紀錄", {"keep_history": False})):
        p50, p95, good = latency(**k)
        print(f"{name}：200 次成功 {good}，p50 {p50:.1f} 毫秒、p95 {p95:.1f} 毫秒", flush=True)
    os._exit(0)

hook_disk()

# ---------- 1. 回了 ok，還沒讀完就當掉 ----------
home = fresh()
pc = Pc(home)
pc.read_gate.clear()
jid = secrets.token_hex(16)
r1, r2 = pc.send(PHONE, "aa", jid), pc.enqueue("bb")
pc.run(lambda: len(pc.reads) == 2)
pc.close()
pc = Pc(home)
js = pc.jobs(PHONE)
ok(r1[0] == r2[0] == 200 and js.get(jid, {}).get("status") == "paused", f"剛回 ok 就當掉：重開後手機查得到（等電腦按繼續）{js.get(jid, {}).get('status')}")
st, d = pc.web("GET", f"/status?ticket={r2[1]['ticket']}")
ok(st == 200 and d["status"] == a.PAUSED, f"瀏覽器送的也查得到 {st} {d.get('status')}")
again = pc.send(PHONE, "aa", jid)
ok(again[1].get("ticket") == r1[1]["ticket"], "重開後手機用同一個 id 重送：認得，是同一筆")
pc.run(sec=.6)
ok(not pc.reads and not pc.pulls and not EARLY, "重開後不會自己連網（包括程式一打開的那一刻）")
ok("還沒讀取 2" in pc.app.qhead.cget("text") and "繼續" in pc.app.btn_pause.cget("text"), "畫面說還有 2 部沒讀取，按鈕是「繼續」")
if "繼續" in pc.app.btn_pause.cget("text"):
    pc.app.toggle_pause()
pc.run(lambda: pc.done("aa") and pc.done("bb"), 5)
js = pc.jobs(PHONE)
ok(len(pc.done("aa")) == len(pc.done("bb")) == 1 and js.get(jid, {}).get("status") == "done" and js[jid]["title"] == "片名aa", "按「繼續」：兩部都讀取、下載完成，手機看到完成")
ok(not pc.errors, f"視窗沒有出錯 {pc.errors[:1]}")
pc.run(sec=.1)
ok(not leaks(home, "secret-aa", "secret-bb").count("inbox.json:secret-aa") and "secret" not in inbox_text(home), "處理完的收件匣不留網址")
pc.close()
pc = Pc(home)
js = pc.jobs(PHONE)
ok(js.get(jid, {}).get("status") == "done" and js[jid]["title"] == "片名aa" and js[jid]["progress"] == 100, "再重開：手機還是看得到「完成」和片名")
ok(pc.web("GET", f"/status?ticket={r2[1]['ticket']}")[1].get("status") == a.DONE, "瀏覽器也是")
again = pc.send(PHONE, "aa", jid)
pc.run(sec=.2)
ok(again[1].get("ticket") == r1[1]["ticket"] and not pc.reads, "下載完成後重開，同一個 id 重送：不會再下載一次")
pc.app.history.clear()
ok(not leaks(home, "片名aa"), f"刪掉下載紀錄：收件匣裡的片名也不留 {leaks(home, '片名aa')}")
ok(pc.jobs(PHONE).get(jid, {}).get("title") == "XVideos", "手機看到的是網站名稱，不是空白")

# ---------- 2. 各種狀態重開後都對 ----------
pc.close()
home = fresh()
pc = Pc(home)
pc.gate.clear()
ids = {n: secrets.token_hex(16) for n in ("run", "wait", "bad1", "gone")}
for n in ids:
    pc.send(PHONE, n, ids[n])
    pc.run(lambda: page(n) in pc.reads)
    pc.run(lambda: pc.jobs(PHONE)[ids[n]]["status"] != "reading", 3)
live = {n: pc.jobs(PHONE)[i]["status"] for n, i in ids.items()}
ok(live == {"run": "running", "wait": "waiting", "bad1": "failed", "gone": "waiting"}, f"（對照）沒重開時的狀態 {live}")
t = next(t for t in pc.app.queue.tasks if t["url"] == page("gone"))
pc.app.queue.remove(t["id"])
pc.app.refresh_queue()
bad = [r for r in pc.app.history.items if r["url"] == page("bad1")]
ok(len(bad) == 1 and "網站沒有回應" in bad[0]["error"], "讀取失敗：電腦的下載紀錄看得到，也寫了原因")
pc.run(lambda: "片名run" in str(text_in(home).get("queue.json")), 3)
pc.close()
pc = Pc(home)
js = pc.jobs(PHONE)
now = {n: js.get(i, {}).get("status") for n, i in ids.items()}
ok(now == {"run": "paused", "wait": "paused", "bad1": "failed", "gone": "cancelled"}, f"重開後：下載中和排隊的＝暫停、失敗、在電腦移除的＝取消 {now}")
ok("網站沒有回應" in js.get(ids["bad1"], {}).get("error", "") and "secret" not in inbox_text(home), "失敗的原因還在，但不留網址")
if pc.app.queue.count(a.PAUSED):
    pc.app.toggle_pause()
pc.run(lambda: pc.done("run") and pc.done("wait"), 5)
ok({n: pc.jobs(PHONE).get(i, {}).get("status") for n, i in ids.items()} == {"run": "done", "wait": "done", "bad1": "failed", "gone": "cancelled"},
   "按繼續之後：手機看得到完成")
# 取消配對：只刪那一支的
o = secrets.token_hex(16)
pc.send(OTHER, "oo", o)
pc.run(lambda: pc.done("oo"))
pid = PHONE.fp[:16]
had = pid in inbox_text(home)
pc.app.link.unpair(pid)
ok(had and pid not in inbox_text(home) and ids["run"] not in inbox_text(home) and o in inbox_text(home), "取消配對：硬碟上那支手機的紀錄刪掉，別支的還在")
pc.app.link.unpair(OTHER.fp[:16])
ok(had and not os.path.exists(os.path.join(home, "inbox.json")), "全部沒了：檔案刪掉")
pc.close()

# 還沒讀取就取消配對：手機的資料刪掉，答應過的影片還在
home = fresh()
pc = Pc(home)
pc.read_gate.clear()
pc.send(PHONE, "keep")
pc.close()
pc = Pc(home)
pc.app.link.unpair(pid)
pc.close()
pc = Pc(home)
ok(pid not in inbox_text(home) and page("keep") in inbox_text(home), "還沒讀取就取消配對：手機的資料刪掉，影片還留著")
if "繼續" in pc.app.btn_pause.cget("text"):
    pc.app.toggle_pause()
ok([r.get("phone") for r in pc.app.remote.values()] == [True], "不知道是誰送的，照手機算（權限比較小）")
pc.run(lambda: pc.done("keep"), 5)
ok(len(pc.done("keep")) == 1 and not inbox_text(home), "按繼續照樣下載，做完就全部刪掉")
pc.close()

# ---------- 3. 硬碟寫不進去 ----------
class Full:
    """開檔、fsync、換檔其中一步丟「硬碟滿了」"""

    def __init__(self, where, only=""):
        self.where, self.only = where, only

    def __enter__(self):
        def boom(p="", *x, **k):
            if self.where == "fsync" or self.only in str(p):
                raise OSError(28, "No space left on device")
            return self.old(p, *x, **k)
        self.mod = VQ if self.where == "open" else os
        self.old = getattr(self.mod, self.where)
        if self.where == "open":
            setattr(VQ, "open", lambda p, mode="r", *x, **k: boom(p, mode, *x, **k) if "w" in mode else builtins.open(p, mode, *x, **k))
        else:
            setattr(os, self.where, boom)

    def __exit__(self, *x):
        setattr(self.mod, self.where, self.old)


home = fresh()
pc = Pc(home)
for where in ("open", "fsync", "replace"):
    jid = secrets.token_hex(16)
    with Full(where):
        r1, r2 = pc.send(PHONE, f"full{where}", jid), pc.enqueue(f"web{where}")
        pc.run(sec=.1)
        n = len(pc.jobs(PHONE)), len(pc.reads), len(pc.app.queue.tasks)
    ok(r1 == (503, {"error": "DISK_ERROR"}) and r2[0] == 503 and "硬碟" in r2[1]["error"], f"硬碟滿了（{where}）：手機、瀏覽器都收到清楚的錯誤 {r1} {r2}")
    ok(n == (0, 0, 0) and not leaks(home, f"full{where}", f"web{where}"), f"硬碟滿了（{where}）：記憶體也還原，不留一半的檔案 {n}")
    r1, r2 = pc.send(PHONE, f"full{where}", jid), pc.enqueue(f"web{where}")
    pc.run(lambda: pc.done(f"full{where}") and pc.done(f"web{where}"))
    ok(r1[0] == r2[0] == 200 and len(pc.done(f"full{where}")) == 1, f"清出空間後（{where}）：同一個 id 再送就好")
    pc.phone(PHONE, "GET", "/v1/info")
    pc.close()
    home = fresh()
    pc = Pc(home)
pc.read_gate.clear()
with Full("fsync"):
    pc.send(PHONE, "refused")
pc.send(PHONE, "after")
ok(page("after") in inbox_text(home) and page("refused") not in inbox_text(home), "說過沒收下的，之後也不會偷偷存進去")
pc.close()
pc = Pc(home := fresh())
pc.gate.clear()                       # 假下載停在完成前：做完的任務本來就會丟掉網址，慢的電腦上會在檢查前就做完
with Full("open", "queue.json"):                                 # 收件匣存得進去，佇列存不進去
    r1 = pc.send(PHONE, "half")
    pc.run(lambda: page("half") in pc.pulls)
    ok(r1[0] == 200 and page("half") in inbox_text(home), "佇列存不進去時，收件匣還留著網址（先存佇列、再丟網址）")
    pc.close()
pc = Pc(home)
if "繼續" in pc.app.btn_pause.cget("text"):
    pc.app.toggle_pause()
pc.run(lambda: pc.done("half"), 5)
ok(len(pc.done("half")) == 1, "這時當掉也不會不見")

# 同一筆同時送兩次，第一次還沒寫進硬碟：第二次不能搶先回 ok
gate, order = threading.Event(), []
real = VQ.write_json


def slow(path, obj):
    if path.endswith("inbox.json"):
        gate.wait(3)
        order.append("存好")
    real(path, obj)


VQ.write_json = slow
jid, got = secrets.token_hex(16), []


def one():
    r = PHONE.call("POST", "/v1/jobs", {"id": jid, "url": page("twice"), "height": 720})
    order.append("回覆")
    got.append(r)


PHONE.port = pc.app.link.port
ths = [threading.Thread(target=one) for _ in range(2)]
for t in ths:
    t.start()
pc.run(sec=.5)
gate.set()
pc.bg(lambda: [t.join() for t in ths])
VQ.write_json = real
ok(order[0] == "存好" and got[0] == got[1] and got[0][0] == 200, f"同一筆同時送兩次：都等寫進硬碟才回，是同一筆 {order}")
pc.close()

# ---------- 4. 不留紀錄的人：硬碟上不能有網址、片名 ----------
home = fresh(keep_history=False)
from webui import Host  # noqa: E402


class FakeWindow:
    show = hide = restore = destroy = lambda self: None


host = Host()
host.window = FakeWindow()
size = os.path.getsize(os.path.join(LOGS, "video_helper.log"))
pc = Pc(home, web=host)
pc.read_gate.clear()
pc.gate.clear()
r1, r2 = pc.send(PHONE, "pp"), pc.enqueue("qq")
pc.run(lambda: len(pc.reads) == 2)
w = ("secret-pp", "secret-qq", "片名pp", "片名qq")
seen = leaks(home, *w)
pc.read_gate.set()
pc.run(lambda: pc.pulls)
seen += leaks(home, *w)
pc.gate.set()
pc.run(lambda: len(pc.files("pp") + pc.files("qq")) == 2)
pc.run(sec=.3)
seen += leaks(home, *w)
with builtins.open(os.path.join(LOGS, "video_helper.log"), "rb") as f:
    f.seek(size)
    s = f.read().decode("utf-8", "replace")
ok(r1[0] == r2[0] == 200 and not seen, f"關掉「保留下載紀錄」：收件、讀取、下載、完成，資料夾裡都找不到網址和片名 {sorted(set(seen))}")
ok(not any(x in s for x in w), f"日誌也沒有 {[x for x in w if x in s]}")
ok(pc.jobs(PHONE)[next(iter(pc.jobs(PHONE)))]["status"] == "done", "手機當下還是看得到完成（跟以前一樣）")
pc.close()
home = fresh()                                                   # 新介面：通知和「繼續」按鈕
pc = Pc(home)
pc.read_gate.clear()
pc.send(PHONE, "ui")
pc.close()
pc = Pc(home, web=host)
pc.app.web_publish()
ok(any("還有 1 部剛收到、還沒讀取" in n["text"] for n in host.state["notices"]) and host.state["paused"], "新介面：通知說還有 1 部沒讀取，按鈕是「繼續」")
pc.app.web_toggle_pause(None)
pc.run(lambda: pc.done("ui"), 5)
pc.app.web_publish()
ok(len(pc.done("ui")) == 1 and not host.state["paused"], "新介面按繼續：讀取、下載完成")
pc.close()
home = fresh()                                                   # 原本保留，用到一半關掉
pc = Pc(home)
pc.read_gate.clear()
pc.send(PHONE, "off")
had = page("off") in inbox_text(home)
pc.app.web_set({"key": "keep_history", "value": False})
ok(had and not leaks(home, "secret-off"), "用到一半關掉「保留下載紀錄」：收件匣馬上刪掉")
pc.read_gate.set()
pc.run(lambda: pc.files("off"))
ok(pc.files("off") and not leaks(home, "secret-off"), "已經收下的這次照樣下載")
pc.close()

# ---------- 5. 檔案被改過、壞掉 ----------
home = fresh()
pc = Pc(home)
pc.read_gate.clear()
jid = secrets.token_hex(16)
pc.send(PHONE, "good", jid)
pc.close()
p = os.path.join(home, "inbox.json")
if ok(os.path.exists(p), "還沒讀取的存在 inbox.json"):
    data = json.load(builtins.open(p, encoding="utf-8"))
    base = data["items"][0]
    evil = [{"url": "https://evil.example/v"}, {"url": "file:///c:/windows/x"}, {"url": "https://127.0.0.1/x"}, {"url": "http://www.xvideos.com/video.aa/x"},
            {"url": page("x") + "a" * 5000}, {"url": None}, {"url": 5}, {"media": "https://evil.example/v.mp4"}, {"media": "https://ev-h.phncdn.com/v.mp4"},
            {"media": {"url": "x"}}, {"src": "../../x"}, {"src": "f" * 16}, {"id": "x"}, {"status": "亂寫"}, {"at": "昨天"}, {"at": time.time() - 40 * 86400}, {"ticket": "../x"}, {"src": "browser", "url": "https://evil.example/v"}]
    n0 = len(evil)
    data["items"] += [dict(base, **{"ticket": secrets.token_hex(8), "id": secrets.token_hex(16), **e}) for e in evil] + [None, 5, [], {}, "x"]
    json.dump(data, builtins.open(p, "w", encoding="utf-8"))
    pc = Pc(home)
    js = pc.jobs(PHONE)
    pc.app.toggle_pause()
    pc.run(lambda: pc.done("good"))
    pc.run(sec=.3)
    # src 換成沒配對過的手機：當成「來源不明」，影片本身是合規的，照樣讀（同一部，不會變兩筆）
    ok(list(js) == [jid] and set(pc.reads) == {page("good")} and len(pc.done("good")) == 1, f"改過的 {n0 + 5} 筆：不合規的都丟掉，好的那筆照樣能用 {set(pc.reads)}")
    pc.close()
    for junk in ("", "{", "[]", "5", '{"items": 5}', '{"items": {"a": 1}}', "\0" * 500, "[" * 100000):
        builtins.open(p, "w", encoding="utf-8").write(junk)
        pc = Pc(home)
        r = pc.send(PHONE, "junk")
        if not ok(r[0] == 200 and not pc.errors, f"收件匣壞掉（{junk[:12]!r}）：程式照開、照收"):
            break
        pc.close()

# ---------- 6. 數量上限 ----------
home = fresh()
pc = Pc(home)
if hasattr(pc.app, "inbox"):
    box = pc.app.inbox
    real, VQ.write_json = VQ.write_json, lambda *x: None         # 只看規則，不用真的寫 500 次
    for i in range(230):
        box.add(f"{i:016x}", pid, f"{i:032x}", page(f"n{i}"), 720, None)
        if i < 220:
            box.finish(f"{i:016x}", a.DONE, "x")
    mine = [x for x in box.items.values() if x["src"] == pid]
    ok(len(mine) == a.VL.MAX_JOBS and sum(x["status"] == "讀取中" for x in mine) == 10, f"每支手機最多記 {a.VL.MAX_JOBS} 筆，先忘掉做完的")
    n = 0
    try:
        for i in range(1000, 3000):
            box.add(f"{i:016x}", "browser", "", page(f"m{i}"), 720, None)
            n += 1
    except a.VB.InboxFull:
        pass
    ok(sum(x["status"] == "讀取中" for x in box.items.values()) == a.VB.MAX_NEW and n < 2000, f"還沒讀取的一部都不會被擠掉；到 {a.VB.MAX_NEW} 部就先不收")
    ok(pc.send(PHONE, "more") == (429, {"error": "RATE_LIMITED", "wait": 60}) and pc.enqueue("more")[0] == 429, "滿了：請對方等一下再送，不會回 ok")
    VQ.write_json = real
else:
    ok(False, "每支手機的上限（沒有收件匣）")
pc.close()

# ---------- 7. 稍後清單：確定進硬碟，存不進去要記日誌 ----------
import vh_extras as VX  # noqa: E402

ll = VX.LaterList(os.path.join(home, "later.json"), a.video_key)
calls = []
os.fsync = lambda fd: calls.append(1) or REAL["fsync"](fd)
ll.add(page("later"), "稍後")
os.fsync = _fsync
ok(calls and VX.LaterList(ll.path, a.video_key).items[0]["title"] == "稍後", "稍後清單：確定寫進硬碟（fsync）")
logs = []
hd = logging.Handler()
hd.emit = lambda r: logs.append(r.getMessage())
a.log.addHandler(hd)
with Full("open"):
    try:
        said = ll.add(page("later2"), "稍後2")
    except OSError:
        said = "OSError"
a.log.removeHandler(hd)
ok(said == "OSError" and len(ll.items) == 1 and ll.add(page("later2"), "稍後2") is True, "稍後清單存不進去：不會說加入了，空出來之後再加得進去")
pc = Pc(fresh())
with Full("open", "later.json"):
    st = pc.web("POST", "/later", {"url": page("later3"), "title": "稍後3"})
ok(st[0] == 503 and "硬碟" in st[1].get("error", "") and pc.web("POST", "/later", {"url": page("later3")})[1].get("added") is True, f"瀏覽器按「稍後下載」：存不進硬碟就說沒加入 {st}")
pc.close()
ok(any("稍後" in x for x in logs) and not any("later2" in x for x in logs), "稍後清單存不進去：日誌有記（不含網址）")

# ---------- 8. 真的把程式強制關掉 ----------
for mode in ("read", "pull"):
    home = fresh()
    ports = P.free_ports() + P.free_ports()
    proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", home, *map(str, ports[:4]), mode], stdout=subprocess.PIPE, text=True, encoding="utf-8")
    for line in proc.stdout:
        if line.startswith("READY"):
            break
    _, PHONE.port, bport = line.split()
    PHONE.port = int(PHONE.port)
    jid = secrets.token_hex(16)
    r1 = PHONE.call("POST", "/v1/jobs", {"id": jid, "url": page("kill"), "height": 720})
    c = http.client.HTTPConnection("127.0.0.1", int(bport), timeout=10)
    c.request("POST", "/enqueue", json.dumps({"url": page("kilw"), "height": 720}), {"X-VH": "1", "X-VH-Token": TOKEN, "Content-Type": "application/json"})
    r2 = c.getresponse()
    r2 = r2.status, json.loads(r2.read())
    if mode == "pull":
        end = time.time() + 20
        while time.time() < end and not os.path.exists(os.path.join(home, "影片", "片名kill.mp4.part")):
            time.sleep(.02)
    proc.kill()                                                  # read：回了 ok 馬上關；pull：下載到一半關
    proc.wait()
    pc = Pc(home)
    js = pc.jobs(PHONE)
    s2 = pc.web("GET", f"/status?ticket={r2[1].get('ticket')}")
    ok(r1[0] == r2[0] == 200 and js.get(jid, {}).get("status") == "paused" and s2[0] == 200 and not pc.reads, f"程式被強制關掉（{mode}）：重開都還在 {js.get(jid, {}).get('status')} {s2[0]}")
    if "繼續" in pc.app.btn_pause.cget("text"):
        pc.app.toggle_pause()
    pc.run(lambda: pc.done("kill") and pc.done("kilw"), 5)
    pc.send(PHONE, "kill", jid)
    pc.run(sec=.2)
    ok(len(pc.done("kill")) == len(pc.done("kilw")) == 1 == len(pc.files("kill")), f"按繼續：各下載一次（{mode}）")
    pc.close()


# ---------- 9. 每一個點都當一次 ----------
def life(pc, acks, ids):
    """一輩子：手機送一部、瀏覽器送一部、手機再送一部讀不到的；每一部都走到底"""
    for who, name in ((PHONE, "one"), (None, "two"), (PHONE, "bad3")):
        r = pc.send(who, name, ids[name]) if who else pc.enqueue(name)
        if r[0] == 200:
            acks[name] = r[1]["ticket"]
        if POWER.off or not pc.run(lambda: settled(pc, name), 8):
            return


def settled(pc, name):
    return any(r["url"] == page(name) for r in pc.app.history.items) and not pc.app.queue.running()


def check(home, acks, ids):
    """重開之後 → 有問題就回一句話"""
    pc = Pc(home)
    try:
        js = pc.jobs(PHONE)
        for n, tk_ in acks.items():
            st = js.get(ids[n], {}).get("status", "gone") if n != "two" else pc.web("GET", f"/status?ticket={tk_}")[1].get("status", "gone")
            if st == "gone":
                return f"回過 ok 的不見了（{n}）"
        pc.run(sec=.05)
        if pc.reads or pc.pulls or EARLY:
            return "沒按繼續就自己連網"
        for n in ("one", "two", "bad3"):                         # 沒收到 ok 的人會再送一次；收到的手機也可能重送
            if n == "two" and n in acks:
                continue
            r = pc.enqueue(n) if n == "two" else pc.send(PHONE, n, ids[n])
            if r[0] != 200:
                return f"重送被拒絕（{n}）{r}"
            if acks.setdefault(n, r[1]["ticket"]) != r[1]["ticket"]:
                return f"同一個 id 變成兩筆（{n}）"
        if "繼續" in pc.app.btn_pause.cget("text"):
            pc.app.toggle_pause()

        def final():
            j = pc.jobs(PHONE)
            return [j.get(ids["one"], {}).get("status"), pc.web("GET", f"/status?ticket={acks['two']}")[1].get("status"), j.get(ids["bad3"], {}).get("status")]
        busy = ("reading", "waiting", "running", "paused", a.WAITING, a.RUNNING, a.PAUSED, "讀取中")
        pc.run(lambda: not any(x in busy for x in final()), 8)
        pc.run(lambda: not pc.app.queue.running() and not pc.app.queue.next_waiting() and not getattr(pc.app, "unread", None), 5)
        got = final()
        if got[0] != "done" or got[2] != "failed" or not (got[1] == a.DONE or (got[1] == a.FAILED and len(pc.done("two")) == 1)):
            return f"最後的狀態不對 {got}"
        for n in ("one", "two"):
            if len(pc.done(n)) != 1 or len(pc.files(n)) != 1:
                return f"{n} 應該剛好一筆，紀錄 {len(pc.done(n))}、檔案 {pc.files(n)}"
        if len(pc.app.queue.tasks) != pc.app.queue.count(a.DONE):
            return f"佇列還有多的 {[t['status'] for t in pc.app.queue.tasks]}"
        if "secret" in inbox_text(home) or os.path.exists(os.path.join(home, "queue.json")):
            return "都做完了還留著網址"
        return f"視窗出錯 {pc.errors[0]}" if pc.errors else ""
    finally:
        pc.close()


def second_life(pc, acks, ids):
    """重開之後按「繼續」，三部都走到底"""
    pc.app.toggle_pause()
    pc.run(lambda: all(settled(pc, n) for n in ids) and not pc.app.queue.next_waiting(), 8)


def unread_home(acks, ids):
    """三部都回過 ok、都還沒讀完就當掉的電腦"""
    pc = Pc(fresh())
    pc.read_gate.clear()
    for n in ids:
        r = pc.enqueue(n) if n == "two" else pc.send(PHONE, n, ids[n])
        acks[n] = r[1]["ticket"]
    pc.close()
    return pc.home


def every_point(what, prepare, live, least):
    """從第 1 個點開始，每個點都從頭來一次、當在那裡、重開檢查，直到整條路走完都沒當"""
    step = int(os.environ.get("INBOX_STEP", "1"))                # 平常每個點都跑；除錯時可以跳著跑
    at, points, broken, t0 = 1, 0, [], time.time()
    while True:
        acks, ids = {}, {"one": secrets.token_hex(16), "two": "", "bad3": secrets.token_hex(16)}
        home = prepare(acks, ids)
        pc = None
        POWER.arm(at)
        try:
            pc = Pc(home)                                        # 打開程式的時候也會寫檔，一樣可能當掉
            live(pc, acks, ids)
        except Crash:
            pass
        hit, names = POWER.off, POWER.names[:]
        if pc:
            pc.close()
        POWER.arm(0)
        POWER.armed = False
        if not hit:
            break
        points += 1
        why = check(home, dict(acks), ids)
        if why:
            broken.append(f"第 {at} 點（{names[-1]}）：{why}")
            if len(broken) <= 12:
                print("   ✗", broken[-1], flush=True)
        shutil.rmtree(os.path.dirname(home), ignore_errors=True)
        at += step
    ok(points >= least // step and not broken, f"當機點列舉（{what}）：整條路 {len(names)} 個點，當了 {points} 次，{len(broken)} 次出問題（{time.time() - t0:.0f} 秒）")
    print(f"   點的種類：{'、'.join(sorted(set(names)))}")
    return points


points = every_point("收件到下載完", lambda acks, ids: fresh(), life, 60)
points += every_point("重開後按繼續", unread_home, second_life, 60)

p95 = [latency(60, keep_history=k)[1] for k in (False, True)]
print(f"   手機送件 p95：不存檔 {p95[0]:.1f} 毫秒、存檔 {p95[1]:.1f} 毫秒")
ok(not OUTSIDE and not EARLY, f"整個測試對 127.0.0.1 以外的連線：{len(OUTSIDE)} 次 {sorted(set(OUTSIDE))[:3]}")
print(f"通過 {passed}、失敗 {len(fails)}")
if not fails:
    print(f"::notice title=收件不遺失::{passed} 項都通過；{points} 個當機點都不遺失、不重複；送件 p95 不存檔 {p95[0]:.0f}、存檔 {p95[1]:.0f} 毫秒", flush=True)
sys.stdout.flush()
os._exit(1 if fails else 0)
