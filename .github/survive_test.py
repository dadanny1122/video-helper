"""電腦版不能因為一件事出錯就整個停住、或把使用者的資料蓋掉（真的視窗，不連外面；Linux 用 xvfb-run）：
python .github/survive_test.py [只跑名字含這些字的題目…]

・下載資料夾不見了（隨身碟拔掉、網路硬碟斷線）：打得開、佇列暫停不算失敗、接回去按「繼續」做得完
・設定／紀錄／佇列被別的程式鎖住：等一下；還是不行就結束，硬碟上的內容一個字都不改
・設定檔某一欄型別不對：那一欄用預設值，原檔留 .bad
・匯入備份：型別不對整個拒絕；要嘛全做、要嘛都不做
・下載紀錄很多筆：第一部還認得、存滿只說一次、匯入超過上限照實說
・下載執行緒整個當掉：那一部等重試（次數用完才失敗）、半成品留著，後面排隊的照樣下載
・Windows 的網路錯誤：看錯誤代碼認（中文系統的訊息沒有英文關鍵字），斷線逾時重試 8 次

每一題自己開一個子程式，資料夾、設定全在暫存目錄（HOME 也換掉，不會碰到真正的「下載」資料夾）。
"""
# ruff: noqa: E501
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.environ.get("VH_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------- 子程式共用的開頭 ----------
PRELUDE = r'''
import builtins, json, os, shutil, sys, threading, time
home, root = sys.argv[1:3]
os.environ.update(VIDEO_HELPER_HOME=home, VH_NEXUS_ROOT=os.path.join(home, "nexus"), HOME=home, USERPROFILE=home)
sys.path.insert(0, root)
import tkinter as tk
import webui, vh_queue as VQ, video_helper_app as a
a.check_update = lambda *x, **k: None
SETTINGS = os.path.join(home, "settings.json"); HISTORY = os.path.join(home, "history.json")
QUEUE = os.path.join(home, "queue.json"); LATER = os.path.join(home, "later.json")
good = os.path.join(home, "dl"); os.makedirs(good)
blocker = os.path.join(home, "usb")                      # 這個位置是一個「檔案」時，裡面的資料夾一定建不出來＝隨身碟拔掉
gone = os.path.join(blocker, "Videos")

def unplug():
    shutil.rmtree(blocker, ignore_errors=True)
    open(blocker, "w").close()

def plug():
    os.remove(blocker); os.makedirs(gone)

def out(**kw):
    print("@@" + json.dumps(kw)); sys.stdout.flush()

def read(p):
    with open(p, "rb") as f:
        return f.read().decode("utf-8")

def put(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)

def base_settings(**kw):
    put(SETTINGS, dict({"setup_seen": True, "tray_always": False, "download_dir": good}, **kw))

class Window:
    def __getattr__(self, n): return lambda *x, **k: None

def open_app():
    host = webui.Host(); host.window = Window(); r = tk.Tk(); errs = []
    r.report_callback_exception = lambda *x: errs.append(x[0].__name__)
    app = a.App(r, web=host)
    a.retry_wait_seconds = lambda *k, **kw: 0
    fmt = {"id": "1", "height": 720, "size": 5, "exact": True, "audio": True, "direct": True, "url": "u", "headers": {}}
    app.analyze_fn = lambda u: ("片名", 10, [dict(fmt)], 0)
    def fake_download(url, f, folder, **k):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, url.split("/")[-2] + ".mp4")
        with open(p, "wb") as fh:
            fh.write(b"12345")
        return p, ""
    app.download_fn = fake_download
    return r, app, host

def drain(r, sec, until=None):
    end = time.time() + sec
    while time.time() < end and not (until and until()):
        r.update(); time.sleep(.01)

def page(i):
    return f"https://www.xvideos.com/video.abc{i}/x"

def task(app, i, folder):
    return app.enqueue({"url": page(i), "title": f"片{i}", "out": folder, "size": 5,
                        "fmt": {"id": "1", "height": 720, "size": 5, "exact": True, "audio": True, "direct": True, "url": "u", "headers": {}}})

def said(app, host, folder):
    """使用者看得到「找不到下載資料夾 X」：新介面的數據卡或通知"""
    app.web_publish()
    words = [k.get("sub", "") for k in host.state.get("kpis", [])] + [n["text"] for n in host.state.get("notices", [])]
    return any("找不到下載資料夾" in w and folder in w for w in words)
'''

N = [0]
FAILED = []


def child(code, timeout=90):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
               **{k: "http://127.0.0.1:9" for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}}     # 萬一有漏換的，也連不出去
        script = os.path.join(d, "child.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(PRELUDE + code + "\nos._exit(0)\n")
        home = os.path.join(d, "home")
        os.makedirs(home)
        try:
            p = subprocess.run([sys.executable, script, home, ROOT], capture_output=True, encoding="utf-8", errors="replace",
                               timeout=timeout, env=env, cwd=d)
        except subprocess.TimeoutExpired:
            raise AssertionError("子程式沒有結束")
    got = [json.loads(x[2:]) for x in p.stdout.splitlines() if x.startswith("@@")]
    if not got:
        err = [x for x in p.stderr.strip().splitlines() if x.strip()]
        raise AssertionError(f"程式打不開（結束碼 {p.returncode}）：{err[-1] if err else '沒有輸出'}")
    return dict(got[-1], returncode=p.returncode)


def test(fn):
    TESTS.append(fn)
    return fn


TESTS = []


def ok(cond, what):
    if not cond:
        raise AssertionError(what)


# ---------- Windows 的錯誤代碼（中文系統的訊息沒有英文關鍵字） ----------

WIN_NET = """
10053|連線已被您主機上的軟體中止。|An established connection was aborted by the software in your host machine|network
10054|遠端主機已強制關閉一個現存的連線。|An existing connection was forcibly closed by the remote host|network
10060|連線嘗試失敗，因為連線對象有一段時間並未正確回應。|A connection attempt failed because the connected party did not properly respond|timeout
10061|無法連線，因為目標電腦拒絕連線。|No connection could be made because the target machine actively refused it|network
10051|通訊端操作嘗試連線到一個無法連線的網路。|A socket operation was attempted to an unreachable network|network
10065|通訊端操作嘗試連線到一個無法連線的主機。|A socket operation was attempted to an unreachable host|network
"""


@test
def windows_error_table():
    r = child(r'''
rows = [
    ("[WinError 10050] 通訊端操作遇到網路已停止運作。", "network"),
    ("[WinError 10052] 由於保持作用的活動偵測到失敗，所以連線已中斷。", "network"),
    ("<urlopen error [WinError 10064] 通訊端操作失敗，因為目的地主機已停止運作。>", "network"),
    ("ERROR: [download] Got error: [WinError 10054] 遠端主機已強制關閉一個現存的連線。", "network"),
    ("ERROR: unable to download video data: <urlopen error [WinError 10060] 連線嘗試失敗>", "timeout"),
    ("[WinError 3] 系統找不到指定的路徑。: 'E:\\Videos'", "folder_gone"),
    ("[WinError 21] 裝置尚未就緒。", "folder_gone"),
    ("[WinError 53] 找不到網路路徑。: '\\\\nas\\v'", "folder_gone"),
    (OSError(0, "連線已中止", None, 10053) if os.name == "nt" else "[WinError 10053] x", "network"),
    ("ffprobe and ffmpeg not found. Please install or provide the path using --ffmpeg-location", "ffmpeg"),
    ("ERROR: ffmpeg not found. Please install", "ffmpeg"),
    ("You have requested merging of multiple formats but ffmpeg is not installed", "ffmpeg"),
    # 其他分類不變
    ("HTTP Error 404: Not Found", "http_404"),
    ("HTTP Error 403: Forbidden", "http_403"),
    ("HTTP Error 410: Gone", "http_410"),
    ("HTTP Error 429: Too Many Requests", "http_429"),
    ("HTTP Error 503: Service Unavailable", "http_5xx"),
    ("[Errno 28] No space left on device", "disk_full"),
    ("[WinError 112] 磁碟空間不足。", "disk_full"),
    ("[WinError 112] There is not enough space on the disk", "disk_full"),
    ("[WinError 39] The disk is full", "disk_full"),
    ("[WinError 39] 磁碟已滿。", "disk_full"),
    ("The read operation timed out", "timeout"),
    ("Connection reset by peer", "network"),
    ("[Errno 11001] getaddrinfo failed", "network"),
    ("ERROR: Unsupported URL: https://example.test/", "invalid_url"),
    ("ERROR: Postprocessing: ffmpeg exited with code 1", "ffmpeg"),
    ("[Errno 13] Permission denied: 'C:\\x.mp4'", "unknown"),
    ("[WinError 5] 存取被拒。", "unknown"),
    ("[WinError 100540] x", "unknown"),
]
out(n=len(rows), wrong=[[str(m), k, a.classify_error(m)["kind"]] for m, k in rows if a.classify_error(m)["kind"] != k])
''')
    ok(r["n"] >= 20 and not r["wrong"], f"分類不對（訊息, 應該, 實際）：{r['wrong']}")


@test
def windows_network_errors_retry_eight_times():
    r = child(r'''
base_settings()
r, app, host = open_app()
app.queue_paused = True
got = []
for i, line in enumerate(x for x in WIN_NET.strip().splitlines()):
    code, zh, en, kind = line.split("|")
    for lang, m in (("zh", zh), ("en", en)):
        t = task(app, len(got), good)
        n = 0
        while t["status"] != a.FAILED and n < 20:
            t["status"] = a.RUNNING
            app.on_download_error((t["id"], f"<urlopen error [WinError {code}] {m}>"))
            n += t["status"] == a.RETRY_WAIT
        got.append([code, lang, n, a.classify_error(f"[WinError {code}] {m}")["kind"] == kind])
out(got=got)
'''.replace("WIN_NET.strip()", repr(WIN_NET.strip()) + ".strip()"))
    ok(len(r["got"]) == 12 and all(n == 8 and k for _, _, n, k in r["got"]), f"（代碼, 語言, 重試次數, 分類對）：{r['got']}")


@test
def folder_error_code_while_folder_is_there():
    r = child(r'''
base_settings()
r, app, host = open_app()
drain(r, .8)
calls, real = [], app.download_fn
def flaky(url, f, folder, **k):
    if "abc1/" in url:
        calls.append(1)
        raise OSError("[WinError 53] 找不到網路路徑。")
    return real(url, f, folder, **k)
app.download_fn = flaky
t = task(app, 1, good); u = task(app, 2, good)
drain(r, 25, lambda: t["status"] == a.FAILED and u["status"] == a.DONE)
out(calls=len(calls), status=[t["status"], u["status"]], paused=app.queue_paused, note=[str(h.get("error")) for h in app.history.items])
''')
    ok(r["calls"] == 4 and r["status"] == ["失敗", "完成"] and not r["paused"], f"資料夾明明在：試幾次就好，不能讓整個佇列停住：{r}")
    ok("資料夾不見了" in str(r["note"]), f"失敗原因沒說清楚：{r}")


# ---------- 壞資料、只刪自己的檔案 ----------

@test
def queue_over_limit_says_so_and_cancel_keeps_other_video():
    r = child(r'''
base_settings()
r, app, host = open_app()
app.queue_paused = True
fmt = {"id": "1", "height": 720}
for i in range(VQ.MAX_TASKS + 1):
    app.queue.add({"url": page(i), "title": "t", "fmt": dict(fmt), "out": good, "size": 1})
app.save_queue(); app.save_queue(); app.refresh_queue(); app.web_publish()
said = [n["text"] for n in host.state.get("notices", []) if "超過" in n["text"]]
kept = len(json.loads(read(QUEUE))["tasks"])
head = app.qhead.cget("text")
for n in ("Mr.mp4.part", "Mr.Fox.mp4"):
    open(os.path.join(good, n), "w").close()
app.drop_partials({"root": os.path.join(good, "Mr"), "out": good, "sig": "https:1"})
out(said=len(said), kept=kept, head=head, files=sorted(os.listdir(good)))
''')
    ok(r["said"] == 1 and r["kept"] == 500 and "只記得前 500 部" in r["head"], f"超過 500 部要說：{r}")
    ok(r["files"] == ["Mr.Fox.mp4"], f"只能刪自己的半成品：{r}")


# ---------- 下載執行緒整個當掉 ----------

# Die 不是 Exception：一般的 except 接不到，跟「執行緒直接掛掉」一樣
DIE = r'''
class Die(BaseException):
    pass
threading.excepthook = lambda x: None
base_settings()
r, app, host = open_app()
drain(r, .8)
real = app.download_fn
a.retry_wait_seconds = lambda *x, **k: 300       # 停在「等重試」看得到
a.HOSTS.bad = lambda *x: 0                        # 網站冷卻是另一回事
'''


@test
def dead_worker_next_one_still_downloads():
    r = child(DIE + r'''
part = os.path.join(good, "半成品.mp4.part")
def dies(url, f, folder, **k):
    if "abc1/" not in url:
        return real(url, f, folder, **k)
    open(part, "wb").write(b"123")
    k["stats"].update(root=part[:-9], sig="s1")
    raise Die()
app.download_fn = dies
t = task(app, 1, good); u = task(app, 2, good)
drain(r, 20, lambda: u["status"] == a.DONE)
out(status=[t["status"], u["status"]], tries=t.get("tries"), root=t.get("root") == part[:-9], sig=t.get("sig"),
    part=os.path.isfile(part), note=t.get("note"))
''')
    ok(r["status"][1] == "完成", f"後面排隊的沒有開始下載：{r}")
    ok(r["status"][0] == "等重試" and r["tries"] == 1, f"當掉的那一部要等重試：{r}")
    ok(r["root"] and r["sig"] == "s1" and r["part"], f"半成品和接續資料要留著：{r}")


@test
def dead_worker_gives_up_and_keeps_partial():
    r = child(DIE + r'''
part = os.path.join(good, "半成品.mp4.part")
calls = []
def dies(url, f, folder, **k):
    calls.append(1)
    open(part, "wb").write(b"123")
    k["stats"].update(root=part[:-9], sig="s1")
    raise Die()
app.download_fn = dies
a.retry_wait_seconds = lambda *x, **k: 0
t = task(app, 1, good)
drain(r, 20, lambda: t["status"] == a.FAILED)
out(status=t["status"], calls=len(calls), part=os.path.isfile(part), root=t.get("root") == part[:-9], running=app.queue.count(a.RUNNING))
''')
    ok(r["status"] == "失敗" and r["calls"] == 2 and not r["running"], f"重試一次還是當掉就標失敗：{r}")
    ok(r["root"] and r["part"], f"失敗了半成品也要留著：{r}")


@test
def dead_worker_while_handling_an_error():
    r = child(DIE + r'''
def fails(url, f, folder, **k):
    if "abc1/" not in url:
        return real(url, f, folder, **k)
    raise RuntimeError("Connection reset by peer")
app.download_fn = fails
ask = a.FOLDERS.ok
def broken(path, *wait, **kw):            # 只有下載執行緒會帶 wait：處理錯誤的途中又出錯
    if wait or kw:
        raise ValueError("x")
    return ask(path)
a.FOLDERS.ok = broken
t = task(app, 1, good); u = task(app, 2, good)
drain(r, 20, lambda: u["status"] == a.DONE)
out(status=[t["status"], u["status"]])
''')
    ok(r["status"] == ["等重試", "完成"], f"處理錯誤時又出錯，佇列一樣要繼續：{r}")


@test
def dead_worker_after_cancel_stays_cancelled():
    r = child(DIE + r'''
def dies(url, f, folder, cancel_event=None, **k):
    if "abc1/" not in url:
        return real(url, f, folder, **k)
    cancel_event.wait(10)
    raise Die()
app.download_fn = dies
a.messagebox.askyesno = lambda *x, **k: True
t = task(app, 1, good); u = task(app, 2, good)
drain(r, 5, lambda: t["status"] == a.RUNNING)
app.cancel()
drain(r, 20, lambda: u["status"] == a.DONE)
out(status=[t["status"], u["status"]])
''')
    ok(r["status"] == ["取消", "完成"], f"按了取消才當掉，不能又跑去重試：{r}")


# ---------- 下載資料夾不見了 ----------

@test
def opens_when_folder_is_gone():
    r = child(r'''
unplug(); base_settings(download_dir=gone)
r, app, host = open_app()
drain(r, 1.5); n = app._tick; drain(r, 1)
out(alive=app._tick > n, web=bool(host.state and "tasks" in host.state), said=said(app, host, gone))
''')
    ok(r["alive"] and r["web"], f"視窗沒有在跑：{r}")
    ok(r["said"], "畫面沒有說找不到下載資料夾")


@test
def unplug_while_running():
    r = child(r'''
base_settings()
r, app, host = open_app()
drain(r, .8)
unplug(); app.settings["download_dir"] = gone
app.remote_register("ab" * 8, page(1), 720)
drain(r, .5); n = app._tick; drain(r, 3)
out(ticks=app._tick - n, status=[t["status"] for t in app.queue.tasks], paused=app.queue_paused,
    out_dir=[t["out"] == gone for t in app.queue.tasks], said=said(app, host, gone), elsewhere=os.listdir(good))
''')
    ok(r["ticks"] >= 25, f"送片後 3 秒 poll 只有 {r['ticks']} 次")
    ok(r["status"] == ["等待中"] and r["paused"], f"應該留在佇列、暫停：{r}")
    ok(r["out_dir"] == [True] and r["elsewhere"] == [], f"偷偷改存到別的地方了：{r}")
    ok(r["said"], "畫面沒有說找不到下載資料夾")


@test
def five_queued_then_plug_back():
    r = child(r'''
os.makedirs(gone); base_settings(download_dir=gone)
r, app, host = open_app()
app.queue_paused = True
ts = [task(app, i, gone) for i in range(5)]
unplug()
calls, real = [], app.download_fn
app.download_fn = lambda *x, **k: (calls.append(1), real(*x, **k))[1]
app.queue_paused = False; app.pump(); drain(r, 3)
before = [t["status"] for t in ts]; paused = app.queue_paused
app.toggle_pause(); drain(r, 1)                                   # 還沒接回去就按「繼續」：再暫停一次，不會變失敗
again = [t["status"] for t in ts]; paused2 = app.queue_paused; started = len(calls)
plug(); app.toggle_pause()
drain(r, 20, lambda: all(t["status"] == a.DONE for t in ts))
out(started=started, before=before, paused=paused, again=again, paused2=paused2, after=[t["status"] for t in ts], files=len(os.listdir(gone)))
''')
    ok(r["before"] == ["等待中"] * 5 and r["paused"], f"拔掉之後：{r}")
    ok(r["started"] == 0, f"資料夾不在還是開始下載了：{r}")
    ok(r["again"] == ["等待中"] * 5 and r["paused2"], f"沒接回去就按繼續：{r}")
    ok(r["after"] == ["完成"] * 5 and r["files"] == 5, f"接回去按繼續：{r}")


@test
def unplug_in_the_middle():
    r = child(r'''
os.makedirs(gone); base_settings(download_dir=gone)
r, app, host = open_app()
real = app.download_fn
def pulled(url, f, folder, **k):
    unplug()
    raise FileNotFoundError(2, "No such file or directory", folder)
app.download_fn = pulled
t = task(app, 1, gone); task(app, 2, gone)
drain(r, 3)
mid = [x["status"] for x in app.queue.tasks]; paused = app.queue_paused
app.download_fn = real; plug(); app.toggle_pause()
drain(r, 20, lambda: all(x["status"] == a.DONE for x in app.queue.tasks))
out(mid=mid, paused=paused, after=[x["status"] for x in app.queue.tasks])
''')
    ok(r["mid"] == ["等待中"] * 2 and r["paused"], f"下載到一半拔掉：{r}")
    ok(r["after"] == ["完成"] * 2, f"接回去：{r}")


@test
def restart_while_unplugged_keeps_progress():
    r = child(r'''
unplug(); base_settings(download_dir=gone)
put(QUEUE, {"format": 1, "tasks": [{"url": page(1), "title": "片", "out": gone, "root": os.path.join(gone, "片"), "sig": "s",
                                    "progress": 60, "status": "暫停", "added": time.time(), "fmt": {"id": "1", "height": 720}}]})
r, app, host = open_app()
drain(r, 1)
t = app.queue.tasks[0]
out(progress=t["progress"], root=t["root"] == os.path.join(gone, "片"), sig=t["sig"])
''')
    ok(r["progress"] == 60 and r["root"] and r["sig"] == "s", f"資料夾不在時重開，接著下載的資料被清掉：{r}")


@test
def slow_network_folder_does_not_freeze():
    r = child(r'''
base_settings()
r, app, host = open_app()
drain(r, .8)
slow = os.path.join(home, "nas")
real = os.makedirs
def stuck(p, *x, **k):
    if str(p) == slow:
        time.sleep(8); raise OSError("network")
    return real(p, *x, **k)
os.makedirs = stuck
app.settings["download_dir"] = slow; app._web_dk = None
task(app, 1, slow)
worst = 0; last = time.time(); n = app._tick; end = last + 3
while time.time() < end:
    r.update(); time.sleep(.01)
    now = time.time(); worst = max(worst, now - last); last = now
out(ticks=app._tick - n, worst=worst, status=app.queue.tasks[0]["status"])
''')
    ok(r["ticks"] >= 20 and r["worst"] < 1, f"網路資料夾沒回應時視窗卡住：{r}")
    ok(r["status"] == "等待中", f"還不知道資料夾在不在，不該開始或失敗：{r}")


@test
def one_bad_event():
    r = child(r'''
base_settings()
r, app, host = open_app()
drain(r, .8)
app.on_boom = lambda d: 1 / 0
got = []
app.on_mark = got.append
app.q.put(("boom", None)); app.q.put(("no_such_event", None)); app.q.put(("mark", 1))
app._poll_once()                                                  # 壞掉的那兩件丟掉就好，同一輪就要處理到後面的
same_round = got == [1]
drain(r, .3)
app.remote_register("ab" * 8, page(1), 720)
n = app._tick; drain(r, 3, lambda: len(app.queue.tasks) == 1); drain(r, .5)
out(same_round=same_round, alive=app._tick > n + 3, queue=len(app.queue.tasks))
''')
    ok(r["same_round"] and r["alive"] and r["queue"] == 1, f"一件事出錯，後面的就不處理了：{r}")


# ---------- 檔案被鎖住 ----------

SEED = r'''
base_settings(bridge_tokens=["tok1"], lock_pin={"salt": "00", "hash": "00"}, rate_limit_mbps=20, last_version=a.VERSION)
put(HISTORY, [{"title": f"片{i}", "status": "完成", "url": "https://x/"} for i in range(300)])
put(QUEUE, {"format": 1, "tasks": [{"url": page(1), "title": "片", "out": good, "status": "暫停", "added": time.time(), "fmt": {"id": "1", "height": 720}}]})
put(LATER, [{"url": page(2), "title": "稍後"}])
ALL = (SETTINGS, HISTORY, QUEUE, LATER)
before = {p: read(p) for p in ALL}
real_open = builtins.open
'''


@test
def locked_briefly():
    r = child(SEED + r'''
free_at = time.time() + 4
def locked(f, mode="r", *x, **k):
    if str(f) in ALL and "r" in mode and time.time() < free_at:
        raise PermissionError(13, "Permission denied", str(f))
    return real_open(f, mode, *x, **k)
builtins.open = locked
r, app, host = open_app()
builtins.open = real_open
drain(r, .5)
s = json.loads(read(SETTINGS))
out(tokens=s.get("bridge_tokens"), pin=s.get("lock_pin"), rate=s.get("rate_limit_mbps"), history=len(json.loads(read(HISTORY))),
    queue=len(app.queue.tasks), later=len(app.later.items), bad=[x for x in os.listdir(home) if x.endswith(".bad")])
''')
    ok(r["tokens"] == ["tok1"] and r["pin"] and r["rate"] == 20, f"設定變了：{r}")
    ok(r["history"] == 300 and r["queue"] == 1 and r["later"] == 1 and not r["bad"], f"資料變了：{r}")


def stays_locked(name):
    r = child(SEED + f'''
target = os.path.join(home, {name!r})
''' + r'''
def locked(f, mode="r", *x, **k):
    if str(f) == target and "r" in mode:
        raise PermissionError(13, "Permission denied", str(f))
    return real_open(f, mode, *x, **k)
builtins.open = locked
VQ.READ_WAIT = 1
shown = []
from tkinter import messagebox
messagebox.showerror = lambda title, msg, **k: shown.append(msg)
real_exit = os._exit
def leaving(code):
    builtins.open = real_open
    out(shown=shown, code=code, same=[os.path.basename(p) for p in ALL if read(p) != before[p]])
    real_exit(code)
os._exit = leaving
import runpy
sys.argv = ["video_helper_app.py", "--classic"]
threading.Timer(30, lambda: leaving(99)).start()                  # 沒結束＝照樣開起來了
runpy.run_path(os.path.join(root, "video_helper_app.py"), run_name="__main__")
''')
    ok(r["code"] == 1 and r["returncode"] == 1, f"{name} 一直鎖著，程式應該結束：{r}")
    ok(len(r["shown"]) == 1 and name in r["shown"][0], f"沒有告訴使用者是哪個檔案：{r}")
    ok(r["same"] == [], f"硬碟上的內容被改了：{r}")


@test
def locked_forever_settings():
    stays_locked("settings.json")


@test
def locked_forever_history():
    stays_locked("history.json")


@test
def locked_forever_queue():
    stays_locked("queue.json")


@test
def locked_forever_later():
    stays_locked("later.json")


# ---------- 設定檔某一欄型別不對 ----------

WRONG = r'''
def wrong_values(d):
    """跟預設值型別不同的 5 個值"""
    pool = ["x", 7, 1.5, True, [1], {"a": 1}, None, float("nan")]
    def fine(v):
        if d is None:
            return v is None or isinstance(v, dict)
        if isinstance(d, bool):
            return isinstance(v, bool)
        if isinstance(d, (int, float)):
            return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v
        return isinstance(v, type(d)) and type(d) is str
    bad = [v for v in pool if not fine(v)]
    if isinstance(d, list):
        bad = ["x", 7, {"a": 1}, None, [1]]
    if isinstance(d, dict):
        bad = ["x", 7, [1], None, {"a": 1}]
    return bad[:5]
'''


@test
def every_field_wrong_type():
    r = child(WRONG + r'''
wrong, fail = [], []
for k, d in a.DEFAULT_SETTINGS.items():
    for i, v in enumerate(wrong_values(d)):
        put(SETTINGS, {"setup_seen": True, "bridge_tokens": ["keep"], k: v})
        if os.path.exists(SETTINGS + ".bad"):
            os.remove(SETTINGS + ".bad")
        raw = read(SETTINGS)
        try:
            s = a.Settings(SETTINGS)
            got = s.data[k]
            right = got == d or (k == "bridge_tokens" and got == []) or (isinstance(d, dict) and got == {})
            if not right or type(got) is not type(d) or (k != "bridge_tokens" and s["bridge_tokens"] != ["keep"]):
                fail.append(f"{k}={v!r} → {got!r}")
            elif not os.path.exists(SETTINGS + ".bad") or read(SETTINGS + ".bad") != raw:
                fail.append(f"{k}={v!r}：沒有留 .bad")
        except Exception as e:
            fail.append(f"{k}={v!r}：{type(e).__name__}")
        wrong.append(k)
out(n=len(wrong), fields=len(set(wrong)), fail=fail[:8], nfail=len(fail))
''')
    ok(r["n"] == r["fields"] * 5, f"有欄位沒有餵滿 5 種：{r}")
    ok(r["nfail"] == 0, f"{r['nfail']} 種沒有退回預設值：{r['fail']}")


@test
def good_values_are_kept():
    r = child(r'''
keep = {"download_dir": good, "rate_limit_mbps": 2.5, "mbps": 33, "sched_start": 23, "sched_end": 0, "lock_pin": {"salt": "00", "hash": "00"},
        "bridge_tokens": ["a" * 64], "bridge_meta": {"a" * 64: {"uses": 1}}, "link_phones": {"p": {"name": "手機", "pub": "k", "uses": 0}},
        "ai_usage": {"2026-12": {"classify": {"calls": 1, "in": 2, "out": 3}}}, "seg_state": {"xvideos.com": {"level": 1, "stable": 0, "hold": 0}},
        "ai_cache": {"a.com": {"verdict": "ad", "reason": "", "t": 1}}, "keep_history": False, "fb_tokens": ["t"], "from_a_newer_version": [1]}
put(SETTINGS, keep)
s = a.Settings(SETTINGS)
out(diff=[k for k in keep if s.data[k] != keep[k]], bad=os.path.exists(SETTINGS + ".bad"))
''')
    ok(r["diff"] == [] and not r["bad"], f"正確的值被改掉：{r}")


@test
def app_opens_with_wrong_types():
    for i in range(5):
        r = child(WRONG + f'''
i = {i}
''' + r'''
conf = {k: wrong_values(d)[i] for k, d in a.DEFAULT_SETTINGS.items() if k not in ("tray_always", "setup_seen")}
put(SETTINGS, dict(conf, setup_seen=True, tray_always=False))
r, app, host = open_app()
drain(r, 1.5); n = app._tick; drain(r, 1)
out(alive=app._tick > n, web=bool(host.state and "tasks" in host.state))
''')
        ok(r["alive"] and r["web"], f"第 {i + 1} 組：{r}")


# ---------- 匯入備份 ----------

IMPORT = r'''
base_settings(default_quality="720")
put(HISTORY, [{"title": "原本的", "status": "完成", "url": "https://x/old", "time": "2026-01-01 00:00"}])
r, app, host = open_app()
drain(r, .5)
shown = []
from tkinter import messagebox
messagebox.showerror = lambda title, msg, **k: shown.append(("error", msg))
messagebox.showinfo = lambda title, msg, **k: shown.append(("info", msg))
before = {p: read(p) for p in (SETTINGS, HISTORY)}
def backup(settings=None, history=None):
    p = os.path.join(home, "b.json")
    d = {"kind": a.BACKUP_KIND, "settings": {"default_quality": "480"} if settings is None else settings}
    if history is not False:
        d["history"] = [{"title": "新的", "status": "完成", "url": "https://x/new", "time": "2026-02-02 00:00"}] if history is None else history
    put(p, d)
    return p
def unchanged():
    return (all(json.loads(read(p)) == json.loads(before[p]) for p in before) and app.settings["default_quality"] == "720"
            and [x["title"] for x in app.history.items] == ["原本的"])
'''


@test
def import_rejects_wrong_types():
    r = child(IMPORT + r'''
row = {"title": "新的", "status": "完成", "url": "https://x/new", "time": "2026-02-02 00:00"}
cases = [("rate_limit_mbps", dict(settings={"default_quality": "480", "rate_limit_mbps": "fast"})),
         ("seg_state", dict(settings={"seg_state": "x"})),
         ("filename_template", dict(settings={"filename_template": [1]})),
         ("sched_start", dict(settings={"sched_start": None})),
         ("keep_history", dict(settings={"keep_history": "no"})),
         ("settings", dict(settings=[1])),
         ("history", dict(history={"a": 1})),
         ("history", dict(history=[row, "x"])),
         ("url", dict(history=[row, dict(row, url=5)])),
         ("time", dict(history=[dict(row, time=7)])),
         ("height", dict(history=[dict(row, height="720")])),
         ("size", dict(history=[dict(row, size="big")])),
         ("title", dict(history=[dict(row, title=["x"])]))]
fail = []
for word, kw in cases:
    shown.clear()
    app.import_settings(backup(**kw))
    if not (len(shown) == 1 and shown[0][0] == "error" and word in shown[0][1] and unchanged()):
        fail.append([word, shown[:1], unchanged()])
n = app._tick; drain(r, 1)
out(fail=fail[:4], nfail=len(fail), alive=app._tick > n)
''')
    ok(r["nfail"] == 0 and r["alive"], f"{r['nfail']} 種壞備份沒有整個拒絕：{r['fail']}")


@test
def import_all_or_nothing():
    r = child(IMPORT + r'''
real = VQ.write_json
res = {}
for name, target in (("settings", SETTINGS), ("history", HISTORY)):
    def full(p, obj, target=target, hit=[]):
        if p == target and not hit:
            hit.append(1); raise OSError(28, "No space left on device")
        return real(p, obj)
    VQ.write_json = full; shown.clear()
    app.import_settings(backup())
    VQ.write_json = real
    res[name] = [shown[0][0] if shown else "", unchanged()]
shown.clear()
app.import_settings(backup())
s = json.loads(read(SETTINGS))
res["ok"] = [shown[0][0], s["default_quality"], sorted(x["title"] for x in json.loads(read(HISTORY)))]
out(**res)
''')
    ok(r["settings"] == ["error", True], f"設定存不進去：{r}")
    ok(r["history"] == ["error", True], f"紀錄存不進去，設定卻改了：{r}")
    ok(r["ok"] == ["info", "480", ["原本的", "新的"]], f"正常匯入：{r}")


# ---------- 下載紀錄很多筆 ----------

# rows(n)：n 筆下載完成、檔案還在的紀錄（新的在前，最後一筆是第 0 部）
ROWS = r'''
import vh_watch as VW
film = os.path.join(good, "f.mp4")
open(film, "wb").close()

def rows(n):
    return [{"title": f"第{i}部", "url": page(i), "file": film if i else os.path.join(good, "first.mp4"), "status": a.DONE,
             "height": 720, "size": 5, "time": "2026-01-01 00:00", "error": ""} for i in range(n - 1, -1, -1)]
open(os.path.join(good, "first.mp4"), "wb").close()

def full_notices(app):
    return sum("存滿" in n["text"] for n in app.notices)
'''


@test
def first_download_is_still_known():
    r = child(ROWS + r'''
res = {}
for n in (501, 5000):
    put(HISTORY, rows(n - 1))
    h = a.History(HISTORY)
    h.add(url=page(n), title="新的", status=a.DONE, file=film, height=720, size=5)
    h = a.History(HISTORY)
    shelf = VW.Shelf(os.path.join(home, "link"), lambda: (1, h.items, True), lambda: good)
    last = shelf.list(shelf.list(1)["pages"])["videos"]
    res[str(n)] = [len(h.items), bool(a.find_downloaded(h.items, page(0))), "第0部" in [v["title"] for v in last]]
out(**res)
''')
    ok(r["501"] == [501, True, True] and r["5000"] == [5000, True, True], f"重複偵測、手機清單要認得第一部：{r}")


@test
def big_history_in_the_app():
    r = child(ROWS + r'''
base_settings()
put(HISTORY, rows(4999))
r, app, host = open_app()
told = [full_notices(app)]
for i in (9001, 9002):
    app.history.add(url=page(i), title="新的", status=a.DONE, file=film, height=720, size=5)
    told.append(full_notices(app))
host.hist, app._web_hver = None, None
seen = []
for _ in range(3):
    app.web_publish()
    seen.append([host.history({})["total"], host.state["hist_ver"]])
oldest = host.history({"text": "第1部"})["total"]
app.refresh_history()
tree = [len(app.htree.get_children())]
app.web_use_classic()
tree.append(len(app.htree.get_children()))
out(told=told, seen=seen, oldest=oldest, tree=tree, flag=json.loads(read(SETTINGS)).get("history_full_told"))
''')
    ok(r["told"] == [0, 1, 1] and r["flag"] is True, f"存滿要說一次、只說一次：{r}")
    ok([x[0] for x in r["seen"]] == [500, 5000, 5000], f"剛打開先送最近的，下一輪補齊：{r}")
    ok(r["seen"][0][1] != r["seen"][1][1] and r["seen"][1][1] == r["seen"][2][1], f"補齊時版本號要變，網頁才會重拿：{r}")
    ok(r["oldest"] >= 1 and r["tree"] == [500, 5000], f"舊紀錄搜得到、舊視窗看得到全部：{r}")


@test
def full_history_is_not_told_again():
    r = child(ROWS + r'''
base_settings(history_full_told=True)
put(HISTORY, rows(5000))
r, app, host = open_app()
app.history.add(url=page(9001), title="新的", status=a.DONE, file=film, height=720, size=5)
out(told=full_notices(app), n=len(app.history.items))
''')
    ok(r["told"] == 0 and r["n"] == 5000, f"上次說過了：{r}")


@test
def import_keeps_up_to_the_limit():
    r = child(ROWS + r'''
base_settings()
put(HISTORY, rows(4999))
r, app, host = open_app()
shown = []
from tkinter import messagebox
messagebox.showinfo = lambda title, msg, **k: shown.append(msg)
p = os.path.join(home, "b.json")
put(p, {"kind": a.BACKUP_KIND, "settings": {}, "history": [
    {"title": f"舊{i}", "url": page(8000 + i), "status": a.DONE, "time": f"2025-01-0{i} 00:00"} for i in (1, 2, 3)]})
app.import_settings(p)
kept = [x["title"] for x in app.history.items if x["title"].startswith("舊")]
out(n=len(app.history.items), kept=kept, msg=shown[-1], told=full_notices(app))
''')
    ok(r["n"] == 5000 and r["kept"] == ["舊3"], f"超過上限留新的：{r}")
    ok("1 筆新的下載紀錄" in r["msg"] and "最舊的 2 筆沒有留下" in r["msg"] and r["told"] == 1, f"要照實說：{r}")


@test
def failed_import_leaves_no_full_notice():
    r = child(ROWS + r'''
base_settings()
put(HISTORY, rows(4999))
r, app, host = open_app()
from tkinter import messagebox
said = []
messagebox.showerror = lambda title, msg, **k: said.append(msg)
p = os.path.join(home, "b.json")
put(p, {"kind": a.BACKUP_KIND, "settings": {}, "history": [{"title": "新的", "url": page(9001), "status": a.DONE, "time": "2027-01-01 00:00"}]})
real = VQ.write_json
def no_room(path, obj, *x, **k):
    if path == HISTORY and len(obj) > 4999:
        raise OSError("滿了")
    real(path, obj, *x, **k)
VQ.write_json = no_room
app.import_settings(p)
out(failed=len(said), n=len(app.history.items), told=full_notices(app), flag=json.loads(read(SETTINGS)).get("history_full_told"))
''')
    ok(r["failed"] == 1 and r["n"] == 4999, f"匯入要失敗、還原：{r}")
    ok(r["told"] == 0 and not r["flag"], f"沒匯入成功，不能說存滿了：{r}")


@test
def full_again_after_clear_is_told_again():
    r = child(ROWS + r'''
base_settings(history_full_told=True)
put(HISTORY, rows(5000))
r, app, host = open_app()
app.history.clear()
app.history.items = rows(4999)
app.history.add(url=page(9001), title="新的", status=a.DONE, file=film, height=720, size=5)
out(told=full_notices(app))
''')
    ok(r["told"] == 1, f"清空以後再存滿要再說一次：{r}")


if __name__ == "__main__":
    for t in TESTS:
        if len(sys.argv) > 1 and not any(w in t.__name__ for w in sys.argv[1:]):
            continue
        N[0] += 1
        try:
            t()
            print("  ✓", t.__name__, flush=True)
        except AssertionError as e:
            FAILED.append(t.__name__)
            print("  ✗", t.__name__, "：", str(e)[:400], flush=True)
    if FAILED:
        print(f"::error title=電腦版不能整個停住::{len(FAILED)}/{N[0]} 題失敗：{'、'.join(FAILED)}")
        raise SystemExit(1)
    print(f"全部通過（{N[0]} 題）")
