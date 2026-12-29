"""下載時不讓電腦睡著：python .github/awake_test.py（不連網；Linux 用 xvfb-run）

・用假的 SetThreadExecutionState 記錄開關：完成、暫停、取消、失敗、下載執行緒當掉，10 秒內都要放開
・等重試、聽寫中要擋；用電池（預設）、關掉設定不擋
・Windows：再用真的 API，拿 powercfg /requests 看一次（要系統管理員；CI 一定要看得到）
"""
# ruff: noqa: E501
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time

HOME = tempfile.mkdtemp(prefix="vhawake_")
os.environ.update(VIDEO_HELPER_HOME=HOME, VH_NEXUS_ROOT=os.path.join(HOME, "nexus"))
ROOT = os.environ.get("VH_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tkinter as tk  # noqa: E402

import vh_awake as VA  # noqa: E402
import video_helper_app as a  # noqa: E402

logging.getLogger("video_helper").disabled = True
FAIL = []


def ok(cond, what):
    print(("✅ " if cond else "❌ ") + what, flush=True)
    if not cond:
        FAIL.append(what)
        print(f"::error title=睡眠測試::{what}", flush=True)


CALLS = []                       # (旗標, 執行緒)
ON, OFF = VA.ES_CONTINUOUS | VA.ES_SYSTEM_REQUIRED, VA.ES_CONTINUOUS


def fake_api(flags):
    CALLS.append((flags, threading.get_ident()))
    return 1


battery = [False]
real_on_battery, VA.on_battery = VA.on_battery, lambda: battery[0]
out = tempfile.mkdtemp(dir=HOME)
root = tk.Tk()
app = a.App(root)
app.keeper = VA.Keeper(fake_api)
app.settings["keep_history"] = False


def held():
    return bool(CALLS) and CALLS[-1][0] == ON


def wait(cond, sec=10):
    end = time.time() + sec
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.02)
    return bool(cond())


gate = threading.Event()         # 放開假下載
mode = ["ok"]


class Die(BaseException):
    """模擬下載執行緒整個掛掉：不會回任何訊息給視窗"""


def fake_download(url, fmt, folder, cancel_event=None, keep_partials=None, **kw):
    while not gate.wait(0.05):
        if cancel_event.is_set():
            raise a.Paused() if keep_partials() else a.Cancelled()
    if mode[0] == "die":
        raise Die()
    if mode[0] != "ok":
        raise RuntimeError(mode[0])
    path = os.path.join(folder, "v.mp4")
    open(path, "wb").write(b"x")
    return path, ""


threading.excepthook = lambda args: None if args.exc_type is Die else sys.__excepthook__(args.exc_type, args.exc_value, args.exc_traceback)
app.download_fn = fake_download
a.messagebox.askyesno = lambda *x, **k: True


def start(how="ok", n=0):
    mode[0] = how
    gate.clear()
    app.queue.tasks.clear()
    app.queue_paused = False
    a.HOSTS.h.clear()
    a.NET.ok()
    app.queue.add({"url": f"https://example.com/{how[:3]}{n}", "title": "t", "fmt": {"height": 720}, "out": out})
    app.pump()
    ok(wait(held), f"下載中擋睡眠（{how}）")
    return app.queue.tasks[0]


# ---- 五種結束 ----
t = start()
ok(not wait(lambda: not held(), 2.5), "下載還在跑就一直擋著")
gate.set()
ok(wait(lambda: t["status"] == a.DONE and not held()), "完成後放開")

t = start(n=1)
app.toggle_pause()
ok(wait(lambda: not held()) and wait(lambda: t["status"] == a.PAUSED), "暫停後放開")

t = start(n=2)
app.cancel()
ok(wait(lambda: not held()) and wait(lambda: t["status"] == a.CANCELLED), "取消後放開")

t = start("HTTP Error 404: Not Found")
gate.set()
ok(wait(lambda: t["status"] == a.NEEDS_ACTION and not held()), "失敗後放開")

t = start("die")
app.queue.add({"url": "https://example.com/next", "title": "u", "fmt": {"height": 720}, "out": out})   # 後面還有排隊的也一樣
gate.set()
ok(wait(lambda: not held()), "下載執行緒當掉後放開")

# ---- 等重試、用電池、設定 ----
t = start("Connection reset by peer")
gate.set()
ok(wait(lambda: t["status"] == a.RETRY_WAIT) and not wait(lambda: not held(), 2.5), "短暫等重試也擋著")
app.toggle_pause()
ok(wait(lambda: not held()), "等重試時按暫停就放開")

t = start(n=3)
battery[0] = True
ok(wait(lambda: not held()), "改用電池（預設）就放開")
app.settings["keep_awake_battery"] = True
ok(wait(held), "打開「用電池時也要」就擋")
app.settings["keep_awake"] = False
ok(wait(lambda: not held()), "設定關掉就放開")
app.settings["keep_awake"], app.settings["keep_awake_battery"], battery[0] = True, False, False
ok(wait(held), "插回電源、打開設定又擋")
gate.set()
ok(wait(lambda: not held()), "完成後放開")

# ---- 聽寫中；完成的詢問視窗開著沒人按，也要放開 ----
video = os.path.join(out, "s.mp4")
open(video, "wb").write(b"x")
sub_gate, asked = threading.Event(), []


def fake_subtitles(v, *x, **k):
    sub_gate.wait(30)
    return {"orig": v + ".srt", "zh": None, "dual": None, "lang": "en", "count": 1}


def asking(*x, **k):             # 像真的對話框：停在這裡，事件迴圈照跑
    asked.append(wait(lambda: not held()))
    return False


def button(w, text):
    for c in w.winfo_children():
        if c.winfo_class() == "TButton" and str(c.cget("text")) == text:
            return c
        found = button(c, text)
        if found:
            return found


a.make_subtitles, a.messagebox.askyesno = fake_subtitles, asking
app.subtitle_dialog(files=[video])
button(app.sub_win, "開始").invoke()
ok(wait(held), "聽寫中擋睡眠")
sub_gate.set()
ok(wait(lambda: asked), "聽寫完成跳出詢問")
ok(asked == [True], "詢問視窗還開著就放開了")
ok(all(th == threading.get_ident() for _, th in CALLS), "開和關都在同一個執行緒")
ok(all(f in (ON, OFF) for f, _ in CALLS), "只擋睡眠，不管螢幕")

none = VA.Keeper(None)
none.set(True)
none.set(False)
ok(not none.held, "沒有 API（非 Windows）：什麼都不做也不出錯")
if sys.platform != "win32":
    ok(VA.Keeper().api is None and real_on_battery() is False, "非 Windows 不碰系統")


# ---- 真的 API ----
def requests():
    r = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:
        return None
    return r.stdout.split("SYSTEM:", 1)[-1].split("AWAYMODE:", 1)[0].lower()


if sys.platform == "win32":
    real = VA.Keeper()
    real.set(True)
    ok(real.held, "真的 SetThreadExecutionState 呼叫成功")
    real.set(False)
    app.keeper = VA.Keeper()
    a.messagebox.askyesno = lambda *x, **k: True
    if requests() is None:
        ok(not os.environ.get("GITHUB_ACTIONS"), "powercfg /requests 要系統管理員：這台沒驗到，靠 CI")
    else:
        me = "\\" + os.path.basename(sys.executable).lower()
        app.queue.tasks.clear()
        app.queue_paused = False
        gate.clear()
        mode[0] = "ok"
        app.queue.add({"url": "https://example.com/real", "title": "r", "fmt": {"height": 720}, "out": out})
        app.pump()
        ok(wait(lambda: app.keeper.held) and me in requests(), "powercfg：下載中看得到這個程式擋睡眠")
        print("::notice title=powercfg::" + " ".join(requests().split()))
        gate.set()
        ok(wait(lambda: not app.keeper.held) and me not in requests(), "powercfg：完成後看不到了")

print("全部通過" if not FAIL else f"{len(FAIL)} 項失敗")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
