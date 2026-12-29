"""下載不白費（v1.55.0，docs/infra/08-下載不白費.md）：用自己開的假影片網站，把每一種「下載到一半壞掉」真的演一次。

用法：python .github/resume_test.py        （要有 tkinter；Linux 用 xvfb-run）
      只連 127.0.0.1，不連外面的網站
"""
# ruff: noqa: E501
import glob
import hashlib
import http.server
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time

CHILD = len(sys.argv) > 2 and sys.argv[1] == "--child"           # 給「程式被強制關掉」用的分身
HOME = sys.argv[2] if CHILD else tempfile.mkdtemp()
os.environ["VIDEO_HELPER_HOME"] = HOME
os.environ["VH_NEXUS_ROOT"] = os.path.join(HOME, "nexus")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import vh_queue as VQ  # noqa: E402
import video_helper_app as a  # noqa: E402

fails, passed = 0, 0
PAGE = "https://www.xvideos.com/video.abc123/test"

WINDOWS = []                      # 開過的視窗都留著：舊的如果被下載的執行緒回收，Tcl 會讓整個程式中止（Tcl_AsyncDelete）


def new_app():
    import tkinter as tk
    WINDOWS.append(a.App(tk.Tk()))
    return WINDOWS[-1]


def ok(cond, msg):
    global fails, passed
    print(("✅ " if cond else "❌ ") + msg, flush=True)
    if cond:
        passed += 1
    else:
        fails += 1
        print(f"::error title=下載不白費::{msg}", flush=True)


# ---------- 假影片網站 ----------
def blob(seed, n):
    return random.Random(seed).randbytes(n)


class Site:
    """files：檔名 → 內容；stop_after：送出這麼多位元組之後開始壞掉；mode：怎麼壞"""

    def __init__(self):
        self.files, self.stop_after, self.mode, self.sent, self.slow, self.deny = {}, None, "ok", 0, 0, set()
        self.lock = threading.Lock()
        site = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *x):
                pass

            def fail(self, code):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def broken(self):
                return site.stop_after is not None and site.sent >= site.stop_after

            def do_HEAD(self):
                self.do_GET(True)

            def do_GET(self, head=False):
                name = self.path.strip("/").split("?")[0]
                body = site.files.get(name)
                if body is None:
                    return self.fail(404)
                if name in site.deny or (self.broken() and site.mode.isdigit()):
                    return self.fail(int(site.mode) if site.mode.isdigit() else 403)
                if self.broken() and site.mode == "cut":
                    self.close_connection = True
                    return self.connection.close()
                rng, total = self.headers.get("Range"), len(body)
                x, y = 0, total - 1
                if rng:
                    p, q = rng.split("=")[1].split("-")
                    x, y = int(p), min(int(q) if q else y, y)
                    if site.mode == "wrong_range" and x > 0:
                        x, y = 0, y - x                                   # 給錯位置
                self.send_response(206 if rng else 200)
                if rng:
                    self.send_header("Content-Range", f"bytes {x}-{y}/{total}")
                self.send_header("Content-Type", "application/vnd.apple.mpegurl" if name.endswith("m3u8") else "video/mp4")
                self.send_header("Content-Length", str(y - x + 1))
                self.end_headers()
                if head:
                    return
                for i in range(x, y + 1, 65536):
                    if self.broken():
                        self.close_connection = True
                        return self.connection.close()
                    c = body[i:min(i + 65536, y + 1)]
                    try:
                        self.wfile.write(c)
                    except OSError:
                        return
                    if rng:                                               # 只算下載的，不算 yt-dlp 看影片資訊那次
                        with site.lock:
                            site.sent += len(c)
                    if site.slow:
                        time.sleep(site.slow)

        class S(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *x):
                pass
        self.srv = S(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def reset(self, stop=None, mode="ok", slow=0):
        self.stop_after, self.mode, self.slow = -1, "cut", 0     # 先讓舊的連線斷乾淨，才不會算到下一輪
        nap(.15)
        self.stop_after, self.mode, self.sent, self.slow = stop, mode, 0, slow
        self.deny = set()


def child():
    """分身：開程式、加一部影片開始下載，等著被強制關掉"""
    app = new_app()
    base, out = sys.argv[3], sys.argv[4]
    fmt = {"id": sys.argv[5], "height": 720, "size": SIZE, "exact": True, "audio": True, "direct": True, "url": base + "v.mp4",
           "headers": {}, "media": {"url": base + "v.mp4", "referer": PAGE, "title": "被強制關掉"}}
    app.enqueue({"url": PAGE, "title": "被強制關掉", "fmt": fmt, "size": SIZE, "out": out})
    while True:
        app.root.update()
        time.sleep(0.02)


SIZE = 24_000_000
if CHILD:
    child()
    sys.exit()

nap = a.time.sleep
site = Site()
A, B = blob(1, SIZE), blob(2, SIZE)
site.files.update({"v.mp4": A, "v2.mp4": A, "b.mp4": B, "longer.mp4": A + b"x" * 1000})
work = tempfile.mkdtemp()


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def leftover(dest):
    return sum(os.path.getsize(p) for p in glob.glob(glob.escape(dest) + ".part[0-9]*"))


def pull(name, dest, **k):
    return a.parallel_download(site.base + name, {}, dest, **k)


def broken(name, dest, mode, frac=.6, **k):
    """下載到 frac 就壞掉；回傳例外"""
    site.reset(int(SIZE * frac), mode, slow=0.002)
    try:
        pull(name, dest, **k)
    except Exception as e:
        site.reset()
        return e
    site.reset()
    return None


# 等待縮短：測的是流程，不是等多久
a.time.sleep = lambda s: nap(min(s, .02))

# ---------- 1. 分段下載：壞掉之後接得回來，內容一個位元組都不差 ----------
for mode, name in (("403", "位址過期 403"), ("410", "位址過期 410"), ("cut", "斷線")):
    d = os.path.join(work, f"1-{mode}.mp4")
    e = broken("v.mp4", d, mode)
    kept = leftover(d)
    ok(e is not None and kept > SIZE * .4, f"{name}：失敗時留著 {kept / 1e6:.0f}/{SIZE / 1e6:.0f} MB（{type(e).__name__}）")
    ok((VQ.denied_code(e) == int(mode)) if mode.isdigit() else a.classify_error(str(e))["retry"], f"{name}：錯誤種類認得出來")
    r = pull("v2.mp4", d)                                   # 換一個新的位址
    ok(md5(d) == hashlib.md5(A).hexdigest(), f"{name}：換新位址接著下載，跟原檔一模一樣")
    ok(site.sent < SIZE - kept + 7 * a.CHECK_TAIL and r["resumed"] == kept, f"{name}：第二次只抓了 {site.sent / 1e6:.0f} MB，沒有從頭來")
    ok(glob.glob(glob.escape(d) + ".*") == [], f"{name}：完成後沒有留下暫存檔")

for parts in (1, 2, 4):                                     # 智慧分段把段數調低了
    d = os.path.join(work, f"1p{parts}.mp4")
    broken("v.mp4", d, "cut")
    kept = leftover(d)
    r = pull("v.mp4", d, parts=parts)
    ok(r and r["resumed"] == kept and md5(d) == hashlib.md5(A).hexdigest(), f"上次 6 段、這次改 {parts} 條線：照樣接得起來")

d = os.path.join(work, "tail.mp4")                          # 停電：檔案大小對、尾巴是 0
broken("v.mp4", d, "cut")
with open(d + ".part2", "r+b") as f:
    f.seek(-200_000, 2)
    f.write(bytes(200_000))
pull("v.mp4", d)
ok(md5(d) == hashlib.md5(A).hexdigest(), "停電把半成品的尾巴弄壞：看得出來，那一段重抓，結果正確")

d = os.path.join(work, "swap.mp4")                          # 網站換成另一部，剛好一樣大
broken("v.mp4", d, "403")
pull("b.mp4", d)
ok(md5(d) == hashlib.md5(B).hexdigest(), "新位址是不同內容但一樣大：不會把兩部接在一起")

d = os.path.join(work, "size.mp4")
broken("v.mp4", d, "403")
pull("longer.mp4", d)
ok(md5(d) == hashlib.md5(site.files["longer.mp4"]).hexdigest(), "檔案大小變了：從頭下載，結果正確")

d = os.path.join(work, "wrong.mp4")
site.reset(None, "wrong_range")
try:
    r = pull("v.mp4", d)
except Exception:
    r = None
ok(r is None and not os.path.exists(d), "伺服器給錯位置的資料：不會存成壞掉的影片")
site.reset()

d = os.path.join(work, "perm.mp4")                          # 某一段寫不進去：以前會安靜地少一段
os.makedirs(d + ".part3")
try:
    pull("v.mp4", d)
    r = "成功"
except Exception as e:
    r = e
ok(r != "成功" and not os.path.exists(d), f"有一段寫不進硬碟：回報失敗（{type(r).__name__}）")

# ---------- 2. 硬碟空間 ----------
real_free = a._free_space
d = os.path.join(work, "full.mp4")
broken("v.mp4", d, "cut")
kept = leftover(d)
a._free_space = lambda p: 50_000_000
try:
    pull("v.mp4", d)
    e = None
except Exception as x:
    e = x
ok(e and a.classify_error(str(e))["kind"] == "disk_full" and leftover(d) == kept, f"空間不夠：一開始就說（{e}），半成品留著")
a._free_space = lambda p: SIZE + a.SPACE_MARGIN - 1          # 夠下載、不夠放兩份
pull("v.mp4", d)
a._free_space = real_free
ok(md5(d) == hashlib.md5(A).hexdigest() and glob.glob(glob.escape(d) + ".*") == [], "空間只夠放一份：邊接邊刪，結果正確")

# ---------- 3. 整個下載流程：檔名、切片影片 ----------
SEG = [blob(100 + i, 300_000 + i) for i in range(20)]
site.files.update({f"s{i:02}.ts": b"\x47" + s for i, s in enumerate(SEG)})
site.files["a.m3u8"] = ("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n" + "".join(f"#EXTINF:2.0,\ns{i:02}.ts\n" for i in range(20))
                        + "#EXT-X-ENDLIST\n").encode()
HLS = sum(len(s) + 1 for s in SEG)
a.FFMPEG = None                                             # 切片是亂數，不轉檔，只看有沒有少


ids = {}                                                    # 格式代號照 yt-dlp 給的


def fmt_of(name, title, h=720):
    media = {"url": site.base + name, "referer": PAGE, "title": title}
    hls = name.endswith("m3u8")
    return {"id": ids.get(hls, "0"), "height": h, "size": SIZE, "exact": True, "audio": True,
            "direct": not hls, "url": media["url"], "headers": {}, "media": media}


def run(name, title, out, **k):
    f = fmt_of(name, title)
    return a.run_download(PAGE, f, out, **k)


for n in ("v.mp4", "a.m3u8"):
    ids[n.endswith("m3u8")] = a.analyze_media(fmt_of(n, "t")["media"], 720)[2][0]["id"]
out = os.path.join(work, "out")
os.makedirs(out)
p1, _ = run("v.mp4", "同名 影片", out)
srt = os.path.splitext(p1)[0] + ".srt"
open(srt, "w").write("使用者自己的字幕")
site.reset(slow=0.003)
ev = threading.Event()
try:
    run("b.mp4", "同名 影片", out, cancel_event=ev, on_progress=lambda *x: ev.set())
    r = "沒停"
except a.Cancelled:
    r = "取消"
site.reset()
ok(r == "取消" and md5(p1) == hashlib.md5(A).hexdigest() and os.path.exists(srt), "下載同名的另一部、中途取消：原本的影片和字幕都還在")
ok(sorted(os.listdir(out)) == sorted([os.path.basename(p1), os.path.basename(srt)]), "取消之後沒有留下暫存檔")
p2, _ = run("b.mp4", "同名 影片", out)
ok(p2 != p1 and "(2)" in p2 and md5(p1) == hashlib.md5(A).hexdigest() and md5(p2) == hashlib.md5(B).hexdigest(),
   f"同名的兩部都留著：{os.path.basename(p1)}、{os.path.basename(p2)}")

for parts in (1, 6):
    for stop, mode in ((8, "403"), (8, "404")):
        t = f"切片{parts}-{mode}"
        site.reset()
        site.mode, site.deny = mode, {f"s{i:02}.ts" for i in range(stop, 20)}
        st = {"parts": parts}
        try:
            p, w = run("a.m3u8", t, out, stats=st)
            r = f"回報完成，{os.path.getsize(p) / HLS:.0%}"
        except Exception as e:
            r = e
        ok(isinstance(r, Exception) and a.classify_error(str(r))["kind"] == f"http_{mode}" and st.get("stage") == "download",
           f"切片影片第 {stop} 片之後 {mode}（同時 {parts} 片）：回報失敗，不會存成短一截的影片（{str(r)[:70]}）")
        site.reset()
        p, w = run("a.m3u8", t, out, stats={"parts": parts, "resume": {"root": st["root"], "sig": st["sig"]}})
        ok(open(p, "rb").read() == b"".join(b"\x47" + s for s in SEG), f"切片影片（同時 {parts} 片）：接著下載，20 片都在、順序對")
        ok(VQ.own_files(st["root"]) == [p], "切片影片：完成後沒有留下暫存檔")

# ---------- 3b. 長檔名（T12）：照字數截、整條路徑不超過 240 字 ----------
def units(p):                                                     # Windows 算路徑長度的方式（表情符號算 2）
    return len(os.path.abspath(p).encode("utf-16-le")) // 2


site.files["tiny.mp4"] = blob(7, 20_000)
TITLES = {"中文": "這是一個很長的中文影片標題用來確認照字數截斷", "日文": "これはとても長い日本語の動画タイトルですよろしく",
          "英文": "A very long English video title used to check truncation ", "表情": "😀🎬✨🔥💯🎉👍🌸🍣🚀"}
names = os.path.join(work, "names")
for lang, base in TITLES.items():
    folder, bad, shortest = os.path.join(names, lang), [], 999
    os.makedirs(folder)
    for i in range(10):
        title = f"{i:02}" + (base * 20)[:30 + i * 15]                  # 32～167 字
        try:
            p, _ = run("tiny.mp4", title, folder)
            if not os.path.isfile(p) or units(p) > 240:
                bad.append((i, units(p)))
            elif len(title) <= 100 and lang != "表情":
                shortest = min(shortest, len(os.path.basename(p)) - len(title))
        except Exception as e:
            bad.append((i, str(e)[:80]))
    ok(not bad and len(os.listdir(folder)) == 10, f"{lang}標題 10 個都存得起來 {bad[:3]}")
    if lang != "表情":
        ok(shortest >= 0, f"{lang}標題 100 字以內完整保留（不是照位元組截）")

ep = os.path.join(names, "集數")
os.makedirs(ep)
series = ("很長的連續劇標題" * 20)[:94]
e1, _ = run("tiny.mp4", series + " 第1集", ep)
e2, _ = run("tiny.mp4", series + " 第2集", ep)
ok("第1集" in e1 and "第2集" in e2 and "(2)" not in e2, "集數在 100 字內：第 1 集和第 2 集檔名不同")

deep = os.path.join(names, "深" * 40, "層" * 40)
deep = os.path.join(deep, "x" * max(1, 150 - units(deep)))           # 資料夾本身約 150 字
os.makedirs(deep)
for title in ("影" * 100, "😀" * 100):
    site.reset(slow=.02)
    ev, st = threading.Event(), {}
    try:
        run("b.mp4", title, deep, stats=st, cancel_event=ev, keep_partials=lambda: True,
            on_progress=lambda done, *x: ev.set() if done > SIZE // 3 else None)
    except a.Paused:
        pass
    except Exception as e:
        st["error"] = str(e)[:100]
    partials = glob.glob(glob.escape(deep) + os.sep + "*")
    longest = max(map(units, partials), default=999)
    ok(longest <= 240 and "[720p]" in st.get("root", ""), f"很深的資料夾：暫存檔最長 {longest} 字（上限 240），畫質標記還在 {st.get('error', '')}")
    site.reset()
    p, _ = run("b.mp4", title, deep, stats={"resume": {"root": st.get("root", ""), "sig": st.get("sig", "")}})
    ok(units(p) <= 240 and md5(p) == hashlib.md5(B).hexdigest() and site.sent < SIZE, f"很深的資料夾：接著下載完成（{units(p)} 字）")
    for f in glob.glob(glob.escape(deep) + os.sep + "*"):
        os.remove(f)
ok(units(VQ.fit_root(os.path.join(deep, "影" * 100 + " [720p]"), 60) + "x" * 55) <= 240, "格式代號很長時留更多空間")

# 更新前留下的半成品：佇列裡存好的檔名比新上限長，照樣用它接
old = os.path.join(names, "舊" * 40)
old = os.path.join(old, "y" * max(1, 135 - units(old)))
os.makedirs(old)
keep_tpl, keep_fit = dict(a.FILENAME_TEMPLATES), VQ.fit_root
a.FILENAME_TEMPLATES[a.DEFAULT_TEMPLATE] = "%(title).100B%(height& [{}p]|)s.%(ext)s"
VQ.fit_root = lambda root, *x, **k: root                             # 舊版沒有限制路徑長度
site.reset(slow=.02)
ev, st = threading.Event(), {}
try:
    run("b.mp4", "q" * 100, old, stats=st, cancel_event=ev, keep_partials=lambda: True,
        on_progress=lambda done, *x: ev.set() if done > SIZE // 2 else None)
except a.Paused:
    pass
a.FILENAME_TEMPLATES.update(keep_tpl)
VQ.fit_root = keep_fit
site.reset()
p, _ = run("b.mp4", "q" * 100, old, stats={"resume": {"root": st["root"], "sig": st["sig"]}})
ok(p == st["root"] + ".mp4" and units(p) > 190 and md5(p) == hashlib.md5(B).hexdigest() and site.sent < SIZE * .9,
   f"舊的半成品（檔名比新上限長）接得起來：只多抓 {site.sent / SIZE:.0%}")

# ---------- 4. 佇列存檔 ----------
qp = os.path.join(work, "queue.json")
S = VQ.QueueStore(qp)
good = VQ.pack({"url": PAGE, "title": "a", "out": out, "fmt": fmt_of("v.mp4", "a"), "added": time.time(), "progress": 40}, a.PAUSED)
ok(S.save([good]) and not S.save([good]), "佇列：有變才寫硬碟")
ts, bad = VQ.QueueStore(qp).load((a.PAUSED,))
ok(len(ts) == 1 and ts[0]["fmt"]["media"]["url"] == site.base + "v.mp4" and ts[0]["progress"] == 0, "佇列：讀得回來；半成品不在就從 0 開始")
keep = os.path.join(work, "別人的.mp4")
open(keep, "w").write("x")
evil = dict(good, root=os.path.splitext(keep)[0])
json.dump({"tasks": [evil, dict(good, added=1, root=os.path.splitext(keep)[0]), {"url": 5}, None, dict(good, url="file:///c:/x")]}, open(qp, "w"))
ts, bad = VQ.QueueStore(qp).load((a.PAUSED,))
ok(len(ts) == 1 and not ts[0]["root"] and bad == 4 and os.path.exists(keep), "佇列檔被改過：指到下載資料夾外面的不理，也不會刪外面的檔案")
open(qp, "w").write('{"tasks": [{"url": "ht')
ts, bad = VQ.QueueStore(qp).load((a.PAUSED,))
ok(ts == [] and os.path.exists(qp + ".bad"), "佇列檔寫到一半壞掉：照樣打得開，壞的留一份")
hp = os.path.join(work, "history.json")
open(hp, "w").write('[{"title": "舊')
h = a.History(hp)
h.add(title="新", url="u", status=a.DONE)
ok(len(h.items) == 1 and "舊" in open(hp + ".bad").read(), "下載紀錄壞掉：不會被空的蓋過去，留一份 .bad")
ok(VQ.TEMP_RE.match(".mp4.part-Frag12") and VQ.TEMP_RE.match(".fhls-720.mp4.part") and not VQ.TEMP_RE.match(".srt")
   and not VQ.TEMP_RE.match(".mp4.txt") and not VQ.TEMP_RE.match(" (2).mp4"), "只認自己的暫存檔")

# ---------- 5. 真的程式：重拿位址、從網頁重送、關掉再打開、被強制關掉 ----------
app = new_app()
app.settings["download_dir"] = out


def until(fn, sec=40):
    end = time.time() + sec
    while time.time() < end:
        app.root.update()
        if fn():
            return True
        nap(0.02)
    return False


def add(title, name="v.mp4", url=PAGE):
    return app.enqueue({"url": url, "title": title, "fmt": fmt_of(name, title), "size": SIZE, "out": out})


calls = []


def page_ok(url):
    calls.append(url)
    site.reset()
    return "t", 60, [dict(fmt_of("v2.mp4", "t"), media=None)], 0


def page_blocked(url):
    calls.append(url)
    raise RuntimeError("HTTP Error 410: Gone")


app.analyze_fn = lambda url: (page_ok(url)[0], 60, [fmt_of("v2.mp4", "t")], 0)
site.reset(int(SIZE * .6), "403", slow=.002)
t = add("自動重拿")
ok(until(lambda: t["status"] in (a.DONE, a.NEEDS_ACTION, a.FAILED)) and t["status"] == a.DONE and len(calls) == 1,
   f"下載到一半位址過期：自己重拿、自己下載完（{t['status']}）")
ok(site.sent < SIZE * .8 and md5(app.history.items[0]["file"]) == hashlib.md5(A).hexdigest(), f"重拿之後只抓了 {site.sent / 1e6:.0f}/{SIZE / 1e6:.0f} MB，內容正確")

app.analyze_fn = page_blocked
site.reset(int(SIZE * .6), "403", slow=.002)
t = add("要重送")
ok(until(lambda: t["status"] == a.NEEDS_ACTION), "網站擋程式、拿不到新位址：停下來等使用者")
kept, root0 = leftover(t["root"] + ".mp4"), t["root"]
ok("送到電腦版" in t["note"] and abs(t["progress"] - kept / SIZE * 100) < 2 and kept > SIZE * .4, f"說清楚要怎麼做：{t['note']}")
app.remote["tk0"] = {"task_id": t["id"]}
st = app.remote_status("tk0")
ok(st["status"] == a.NEEDS_ACTION and "送到電腦版" in st["error"], f"網頁上也看得到要怎麼做：{st['error']}")
site.reset()
app.on_remote_enqueue(("tk1", PAGE, 720, {"url": site.base + "v2.mp4", "referer": PAGE, "title": "要重送"}))
app.analyze_media_fn = lambda m, h: (m["title"], 60, [dict(fmt_of("v2.mp4", m["title"]))], 0)
n = len(app.queue.tasks)
ok(until(lambda: t["status"] == a.DONE) and len(app.queue.tasks) == n and site.sent < SIZE * .8 + 7 * a.CHECK_TAIL,
   f"從網頁再送一次：接在原本那一筆，只多抓 {site.sent / 1e6:.0f} MB")
ok(app.remote["tk1"]["status"] == a.DONE and md5(root0 + ".mp4") == hashlib.md5(A).hexdigest(), "網頁上也看得到完成，內容正確")

site.reset(int(SIZE * .6), "403", slow=.002)
t = add("不要了")
until(lambda: t["status"] == a.NEEDS_ACTION)
other = os.path.join(out, "不要了.mp4.txt")
open(other, "w").write("x")
app.clear_done_tasks()
ok(not VQ.own_files(t["root"] or os.path.join(out, "不要了 [720p]")) and os.path.exists(other), "清掉失敗的任務：半成品一起刪，旁邊別的檔案不動")

site.reset(slow=.01)                                         # 正常關掉
t = add("關掉再開")
until(lambda: t["progress"] > 30)
t9 = add("還在排隊", url=PAGE.replace("abc123", "zzz999"))
app.quit_app()
saved = json.load(open(os.path.join(HOME, "queue.json"), encoding="utf-8"))["tasks"]
ok([x["title"] for x in saved] == ["關掉再開", "還在排隊"] and saved[0]["root"], "下載到一半關掉程式：兩部都記得")
app = new_app()
app.analyze_fn = page_blocked
ok(app.restored == 2 and [x["status"] for x in app.queue.tasks] == [a.PAUSED] * 2 and app.queue.tasks[0]["progress"] >= 25, "重新打開：都在，先暫停，不會自己連網")
site.reset()
until(lambda: False, .5)
ok(site.sent == 0, "還沒按繼續之前沒有下載")
t = app.queue.tasks[0]
kept = leftover(t["root"] + ".mp4")
app.toggle_pause()
ok(until(lambda: all(x["status"] == a.DONE for x in app.queue.tasks)) and md5(app.history.items[1]["file"]) == hashlib.md5(A).hexdigest(),
   "按「繼續」：從斷掉的地方接，兩部都完成")
ok(kept > SIZE * .2 and site.sent < 2 * SIZE - kept + 7 * a.CHECK_TAIL, f"已經有的 {kept / 1e6:.0f} MB 沒有重抓（兩部一共抓 {site.sent / 1e6:.0f} MB，含接之前的比對）")
ok(not os.path.exists(os.path.join(HOME, "queue.json")), "都完成了：queue.json 不留（裡面有網址）")
app.quit_app()

site.reset(slow=.02)                                         # 強制關掉（當機、停電）
home2 = tempfile.mkdtemp()
env = dict(os.environ)
p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", home2, site.base, out, ids[False]], env=env)
end = time.time() + 60
while time.time() < end and site.sent < SIZE * .5:
    nap(.05)
p.kill()
p.wait()
site.reset()
qf = os.path.join(home2, "queue.json")
rows = json.load(open(qf, encoding="utf-8"))["tasks"] if os.path.exists(qf) else []
ok(len(rows) == 1 and rows[0]["root"], "程式被強制關掉：佇列裡還有這一部，也記得半成品在哪")
for f in ("queue.json",):
    if rows:
        shutil.copy(qf, os.path.join(HOME, f))
app = new_app()
t = app.queue.tasks[0] if app.queue.tasks else {"status": "沒有", "root": ""}
kept = leftover(t["root"] + ".mp4") if t["root"] else 0
app.toggle_pause()
ok(until(lambda: t["status"] == a.DONE) and md5(app.history.items[0]["file"]) == hashlib.md5(A).hexdigest() and site.sent < SIZE - kept + 7 * a.CHECK_TAIL,
   f"重新打開接著下載：已經有 {kept / 1e6:.0f} MB，只多抓 {site.sent / 1e6:.0f} MB，內容正確")

app.settings["keep_history"] = False                         # 不想留紀錄的人
site.reset(slow=.01)
t = add("不留紀錄")
until(lambda: t["progress"] > 20)
ok(not os.path.exists(os.path.join(HOME, "queue.json")), "關掉「保留下載紀錄」：不會寫 queue.json")
app.quit_app()
ok(not glob.glob(os.path.join(glob.escape(out), "不留紀錄*")), "關掉「保留下載紀錄」：結束時半成品也刪掉（跟以前一樣）")

shutil.rmtree(work, ignore_errors=True)
print(f"通過 {passed}、失敗 {fails}")
if not fails:
    print(f"::notice title=下載不白費::{passed} 項都通過（斷線、位址過期、停電、同名、切片缺片、空間不足、關掉再開、強制關閉）")
sys.exit(1 if fails else 0)
