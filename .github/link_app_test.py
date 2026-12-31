"""手機連動接到電腦版之後的測試（真的視窗、真的連線；Linux 用 xvfb-run）：python .github/link_app_test.py [截圖資料夾]"""
# ruff: noqa: E501
import gc
import json
import os
import secrets
import sys
import tempfile
import threading
import time

HOME = os.environ["VIDEO_HELPER_HOME"] = tempfile.mkdtemp()
os.environ["VH_NEXUS_ROOT"] = os.path.join(HOME, "nexus")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, ".github"))
import tkinter as tk  # noqa: E402
from tkinter import ttk  # noqa: E402

import link_test as P  # noqa: E402  手機的演員
import video_helper_app as a  # noqa: E402
import webui  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
N = [0]


def ok(cond, what):
    if not cond:
        raise SystemExit(f"::error title=手機連動（視窗）::失敗：{what}")
    N[0] += 1
    print("  ✓", what, flush=True)


class FakeWindow:
    def show(self): pass
    def hide(self): pass
    def restore(self): pass
    def destroy(self): pass


host = webui.Host()
host.window = FakeWindow()
root = tk.Tk()
app = a.App(root, web=host)
host.loaded = True                                         # 假的網頁不會自己說「好了」：不設的話 25 秒後會跳提醒視窗卡住測試
if a.I18N:
    a.I18N.set_lang("zh")                                  # 測試機可能是英文系統


def drain(sec=0.3, until=None):
    end = time.time() + sec
    while time.time() < end and not (until and until()):
        root.update()
        time.sleep(0.02)


def bg(fn):
    """手機在另一條執行緒，視窗要繼續動"""
    box = {}

    def run():
        try:
            box["r"] = fn()
        except Exception as e:
            box["e"] = e
    th = threading.Thread(target=run)
    th.start()
    while th.is_alive():
        root.update()
        time.sleep(0.01)
    if "e" in box:
        raise box["e"]
    return box["r"]


def texts(w):
    out = []
    for c in w.winfo_children():
        if isinstance(c, (ttk.Label, ttk.Button)):
            out.append(str(c.cget("text")))
        out += texts(c)
    return out


def shown_texts(w):
    """只算真的放在畫面上的"""
    return [str(c.cget("text")) for c in walk(w) if isinstance(c, ttk.Label) and c.winfo_manager()]


def entries(w):
    return [c for c in walk(w) if isinstance(c, ttk.Entry)]


def walk(w):
    for c in w.winfo_children():
        yield c
        yield from walk(c)


def press(w, label):
    for c in w.winfo_children():
        if isinstance(c, ttk.Button) and str(c.cget("text")) == label:
            c.invoke()
            return True
        if press(c, label):
            return True
    return False


def shot(name):
    if SHOTS:
        from PIL import ImageGrab
        drain(0.8)
        w = app.phone_win
        x, y = w.winfo_rootx(), w.winfo_rooty()
        ImageGrab.grab((x, y, x + w.winfo_width(), y + w.winfo_height()), xdisplay=os.environ.get("DISPLAY")).save(os.path.join(SHOTS, name + ".png"))


drain()
ok(not app.link.running and app.phone_state().startswith("關閉中"), "預設關閉，不開任何埠")
ports = P.free_ports()
app.link.addresses, app.link.ports, app.link.find_port = (lambda: ["127.0.0.1"]), ports[:2], ports[2]
page = "https://www.xvideos.com/video.abc123/x"
fmt = {"height": 720, "size": 1000, "url": "https://x", "ext": "mp4", "label": "720p"}
app.analyze_fn = lambda url: ("測試影片", 60, [dict(fmt)], 50.0)
gate = threading.Event()


def fake_download(*args, **kw):
    gate.wait(20)
    raise a.Cancelled() if hasattr(a, "Cancelled") else RuntimeError("測試結束")


app.download_fn = fake_download
box = bg(lambda: host.act("phone", None))
drain(0.5)
ok(box["ok"] and app.phone_win.winfo_exists(), "新介面的按鈕打得開小視窗")
shot("phone-1-off")
pressed = press(app.phone_win, "配對手機")
ok(pressed and app.link.pairing() and app.settings["link_enabled"], f"按「配對手機」：打開服務、開始收手機 {app.link_error}")
drain(0.6)
HINT = "公用網路"
ok(not any(HINT in t for t in shown_texts(app.phone_win)), "私人網路：不顯示提醒")
app.phone_code_var.set("12")                               # 號碼打到一半
a.VL.public_addresses = lambda: {"127.0.0.1"}
drain(6, lambda: any(HINT in t for t in shown_texts(app.phone_win)))
ok(any(HINT in t for t in shown_texts(app.phone_win)), "Windows 當成公用網路：配對時提醒")
ok(app.phone_code_var.get() == "12" and "12" in [e.get() for e in entries(app.phone_win)], "提醒出現時，打到一半的號碼還在")
drain(0.3)
hint = next(c for c in walk(app.phone_win) if isinstance(c, ttk.Label) and HINT in str(c.cget("text")))
ok(hint.winfo_height() >= hint.winfo_reqheight()
   and hint.winfo_rooty() + hint.winfo_height() <= app.phone_win.winfo_rooty() + app.phone_win.winfo_height(), "提醒整段都看得到，沒有被視窗切掉")
shot("phone-1b-public")
a.VL.public_addresses = lambda: {"192.168.99.99"}          # 別張網卡是公用的，跟我們沒關係
drain(6, lambda: not any(HINT in t for t in shown_texts(app.phone_win)))
ok(not any(HINT in t for t in shown_texts(app.phone_win)), "改好了（或是別張網卡）：提醒自己消失")
app.phone_code_var.set("")
ph = P.Phone(app.link.port, "Pixel 11 Pro")
st, code = bg(ph.begin)
app.phone_code_var.set("000000" if code != "000000" else "000001")
app.phone_confirm()
drain(0.2)
ok(any("號碼不對" in t for t in texts(app.phone_win)), "輸入錯的號碼：說明原因")
app.phone_code_var.set(f"{code[:3]} {code[3:]}")
shot("phone-2-pairing")
app.phone_confirm()
drain(0.7)
ok(len(app.settings["link_phones"]) == 1 and any("Pixel 11 Pro" in t for t in texts(app.phone_win)), "輸入手機上的號碼：配對完成，清單看得到")
shot("phone-3-paired")
ph.pin = ph.candidate
r = bg(lambda: ph.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": page, "height": 720, "title": "測試影片"}))
ok(r[0] == 200, "手機送影片")
drain(5, lambda: any(t["status"] == a.RUNNING for t in app.queue.tasks))
ok(len(app.queue.tasks) == 1 and app.queue.tasks[0]["url"] == page, "電腦的下載清單出現這一部")
app.queue.tasks[0]["progress"] = 37.4
row = bg(lambda: ph.call("GET", "/v1/jobs"))[1]["jobs"][0]
ok(row["status"] == "running" and row["progress"] == 37 and row["title"] == "測試影片", "手機看得到「下載中 37%」")
for _ in range(2):
    r = bg(lambda: ph.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": page, "height": 720}))
drain(1)
ok(len(app.queue.tasks) == 1, "同一部送兩次：不會重複下載")
saved = json.load(open(os.path.join(HOME, "settings.json"), encoding="utf-8"))
ok(saved["link_enabled"] is True and len(saved["link_phones"]) == 1, "設定有存，下次打開自動開")
back = os.path.join(HOME, "b.json")
a.export_backup(back, app.settings)
ok('"theme"' in open(back, encoding="utf-8").read() and "link_" not in open(back, encoding="utf-8").read(), "匯出設定不含配對資料")
logp = os.path.join(HOME, "video_helper.log")
txt = open(logp, encoding="utf-8").read()
ok("手機送來：XVideos" in txt and "abc123" not in txt and code not in txt, "日誌沒有影片網址、沒有配對號碼")
# ---- P7-2 手機看電腦裡的影片：電腦上打勾才行 ----
from tkinter import simpledialog  # noqa: E402
CHECK = "可以看這台電腦下載好的影片"


def box_of():
    return next(c for c in walk(app.phone_win) if isinstance(c, ttk.Checkbutton) and str(c.cget("text")) == CHECK)


film = os.path.join(HOME, "片子.mp4")
with open(film, "wb") as f:
    f.write(b"\0\0\0\x20ftypisom" + os.urandom(5000))
app.history.add(title="看得到的片", url=page, height=1080, status=a.DONE, file=film, size=5012, error="")
app.history.add(title="失敗的片", url=page, height=1080, status=a.FAILED, file=film, size=0, error="x")
asked = []
a.messagebox.askyesno = lambda t, m, **k: asked.append(m) and False
ok(not box_of().var.get() and bg(lambda: ph.call("GET", "/v1/videos/1"))[1]["error"] == "NOT_ALLOWED", "配對好的手機：預設不能看影片")
box_of().invoke()
drain(0.2)
ok(asked and "Pixel 11 Pro" in asked[0] and not box_of().var.get() and bg(lambda: ph.call("GET", "/v1/videos/1"))[1]["error"] == "NOT_ALLOWED", "打勾會說明手機看得到什麼；按「否」就不打開")
a.messagebox.askyesno = lambda *x, **k: True
app.settings["lock_pin"] = a.VX.make_pin("2468", 1000)
pins = ["1111", None, "2468"]
simpledialog.askstring = lambda *x, **k: pins.pop(0)
for _ in range(2):
    box_of().invoke()
    drain(0.2)
    ok(not box_of().var.get() and bg(lambda: ph.call("GET", "/v1/videos/1"))[1]["error"] == "NOT_ALLOWED", "有密碼鎖：密碼錯、按取消都不能打開")
box_of().invoke()
drain(0.2)
ok(not pins and box_of().var.get(), "密碼對了才打開")
shot("phone-3b-watch")
app.lock_now()
vs = bg(lambda: ph.call("GET", "/v1/videos/1"))[1]["videos"]
ok([v["title"] for v in vs] == ["看得到的片"] and vs[0]["height"] == 1080, "電腦鎖著時手機還是能看；只有完成的影片")
b = bg(lambda: ph.call("GET", f"/v1/media/{vs[0]['id']}/{vs[0]['ver']}/0/1048576"))
with open(film, "rb") as f:
    ok(b == (200, f.read()), "手機讀到的跟電腦上的檔案一樣")
code = bg(lambda: ph.call("GET", f"/v1/thumb/{vs[0]['id']}"))[1]
ok(isinstance(code, bytes) or code["error"] in ("LATER", "NO_THUMB"), "縮圖：有、還在做、或做不出來")
r = bg(lambda: ph.call("POST", "/v1/seen", {"id": vs[0]["id"], "ver": vs[0]["ver"], "at": 754, "len": 1500}))
app.web_publish()
ok(r[0] == 200 and "12:34" not in json.dumps(host.state) and not host.hist, "手機存了看到哪裡；電腦鎖著時不顯示")
app.settings["lock_pin"] = None
app.lock.locked = False
app.web.locked = False
drain(0.2)
app.web_publish()
ok([h["seen"] for h in host.hist] == ["", "手機看到 12:34"], f"下載紀錄顯示手機看到哪裡 {[h['seen'] for h in host.hist]}")
old = host.state["hist_ver"]
drain(0.8)
CLEAR = "清除「手機看到哪裡」"
shot("phone-3c-seen")
ok(press(app.phone_win, CLEAR) and CLEAR not in texts(app.phone_win), "小視窗的清除按鈕，清完就收起來")
app.web_publish()
ok([h["seen"] for h in host.hist] == ["", ""] and host.state["hist_ver"] != old, "清除後紀錄上也不見了")
bg(lambda: ph.call("POST", "/v1/seen", {"id": vs[0]["id"], "ver": vs[0]["ver"], "at": 60, "len": 1500}))
keep = list(app.history.items)
app.history.clear()
ok(app.link.shelf.seen.latest() == {}, "刪掉下載紀錄：看到哪裡也刪掉")
app.history.items = keep
app.history.save()
box_of().invoke()
drain(0.2)
ok(not box_of().var.get() and bg(lambda: ph.call("GET", "/v1/videos/1"))[1]["error"] == "NOT_ALLOWED", "取消打勾：馬上不能看")
with open(os.path.join(HOME, "video_helper.log"), encoding="utf-8") as f:
    t = f.read()
ok("手機看了 1 部影片" in t and "看得到的片" not in t and "片子.mp4" not in t, "日誌只記看了 1 部，沒有片名和檔名")
ok(press(app.phone_win, "取消配對") and not app.settings["link_phones"], "取消配對")
ok(bg(lambda: ph.call("GET", "/v1/jobs"))[1]["error"] == "NOT_PAIRED", "取消後手機馬上不能用")
port = app.link.port
ok(press(app.phone_win, "關閉手機連動") and not app.link.running and app.settings["link_enabled"] is False, "關閉服務")
app.phone_win.destroy()
# 英文版：小視窗裡不能有中文
if a.I18N:
    a.I18N.set_lang("en")
    app.phone_dialog()
    press(app.phone_win, "Pair a phone") or drain(0.5)
    press(app.phone_win, "Pair a phone")
    drain(0.8)
    left = [t for t in texts(app.phone_win) if a.I18N.CJK.search(t)]
    ok(not left and any("Phone link" in t or "phone" in t for t in texts(app.phone_win)), f"英文版沒有漏翻 {left[:3]}")
    shot("phone-4-en")
# 視窗的東西只能由視窗這條執行緒回收（不然會卡死）：自動回收要關著，由 poll 負責，而且真的有在收


class Junk:
    who = []

    def __del__(self):
        Junk.who.append(threading.get_ident())


j = Junk()
j.me = j
del j
x = [[i] for i in range(200000)]                 # 平常這樣就會觸發自動回收
del x
ok(not gc.isenabled() and not Junk.who, "自動回收關著")
drain(4, lambda: Junk.who)
ok(Junk.who == [threading.get_ident()], "視窗自己每 2 秒回收一次，記憶體不會一直長")
# ---- 手機看到的狀態要跟電腦一樣（放在取消配對之後：重新配對一支） ----
gate.set()
drain(3, lambda: not app.queue.running())
a.I18N and a.I18N.set_lang("zh")
app.queue.tasks.clear()
app.history.clear()
app.settings["skip_downloaded"] = True
if app.phone_win.winfo_exists():
    app.phone_win.destroy()
app.phone_dialog()
drain(0.3)
press(app.phone_win, "配對手機") or (drain(0.8), press(app.phone_win, "配對手機"))
drain(0.8)
ph = P.Phone(app.link.port, "第二支手機")
code = bg(ph.begin)[1]
app.phone_code_var.set(code)
app.phone_confirm()
drain(0.7)
ph.pin = ph.candidate
started, go, says = [], threading.Event(), [None]


def fake_download2(url, fmt, out_dir, **kw):
    started.append(url)
    go.wait(20)
    path = os.path.join(HOME, f"完成{len(started)}.mp4")
    with open(path, "wb") as f:
        f.write(b"x")
    return path, says[0]


def push(url):
    n = bg(lambda: ph.call("POST", "/v1/jobs", {"id": secrets.token_hex(16), "url": url, "height": 720, "title": "片"}))[1]["ticket"]
    drain(3, lambda: app.remote[n]["status"] != "讀取中")
    return n


def row_of(n):
    return next((j["status"], j["error"]) for j in bg(lambda: ph.call("GET", "/v1/jobs"))[1]["jobs"] if j["ticket"] == n)


app.queue_paused = False
app.download_fn = fake_download2
one, two = page.replace("abc123", "one1"), page.replace("abc123", "two2")
k1 = push(one)
drain(5, lambda: started)
k2 = push(one)
ok(row_of(k1)[0] == "running" and row_of(k2) == ("running", ""), f"下載中又送一次：手機看到下載中，不是「沒有下載」 {row_of(k2)}")
go.set()
drain(6, lambda: not app.queue.running())
ok(row_of(k1) == ("done", "") and row_of(k2) == ("done", "") and len(started) == 1, f"下載完兩筆都是完成，只下載一次 {row_of(k2)} {len(started)}")
app.queue.tasks.clear()                                    # 電腦上清掉了，靠下載紀錄認得
k3 = push(one)
ok(row_of(k3) == ("done", "") and len(started) == 1, f"早就下載好的再送：手機看到完成 {row_of(k3)}")
says[0] = a.CHECK_WARNING + "可能缺一段"
k4 = push(two)
drain(6, lambda: len(started) == 2 and not app.queue.running())
ok(row_of(k4) == ("done", says[0]), f"電腦說可能缺一段：手機也看得到 {row_of(k4)}")
k5 = "tk-browser"
app.remote_register(k5, two, 720)
drain(1)
app.remote[k5].update(status=a.DONE, error=says[0])
ok(app.remote_status(k5)["error"] == "", "瀏覽器腳本看到的照舊")
app.queue.tasks.clear()
app.save_queue()
app.remote.clear()                                         # 跟重開一樣：只剩硬碟上的收件匣知道
ok(row_of(k4) == ("done", says[0]) and row_of(k2) == ("done", ""), f"重開電腦版之後狀態不變 {row_of(k4)}")
app.settings["keep_history"] = False                       # 不留紀錄的人，收件匣也是空的：靠佇列裡的任務回答
k6 = push(page.replace("abc123", "six6"))
drain(6, lambda: len(started) == 3 and not app.queue.running())
ok(row_of(k6) == ("done", says[0]), f"關掉「保留下載紀錄」：警告一樣看得到 {row_of(k6)}")
app.settings["keep_history"] = True
app.phone_win.destroy()
drain(1.2)
# 從系統匣結束：視窗關掉之後，同一輪 poll 不能再去更新畫面（以前日誌會多一個 TclError）
errors = []
root.report_callback_exception = lambda t, e, tb: errors.append(f"{t.__name__}: {e}")
app._tick = 9                                              # 下一輪剛好要更新標題列
app.q.put(("tray_quit", None))
try:
    drain(10, lambda: app.quitting)
except tk.TclError:
    pass                                                   # 視窗已經關了，測試自己的 update() 會丟這個
ok(app.quitting and not errors, f"從系統匣結束：沒有留下錯誤 {errors[:1]}")
ok(not app.link.running, "關程式：服務一起關")
print(f"::notice title=手機連動（視窗）::{N[0]} 項全部通過", flush=True)      # 下一行直接離開，不 flush 就印不出來
os._exit(0)
