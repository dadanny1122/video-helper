"""下載完先看影片有沒有缺一段（vh_check.py）：python .github/check_test.py

不需要 ffmpeg：測試用的 MP4 是這裡自己拼出來的（只有索引和空的影像資料），下載走真的 run_download ＋本機假伺服器。
"""
# ruff: noqa: E501
import http.server
import logging
import os
import random
import struct
import sys
import tempfile
import threading
import time

HOME = tempfile.mkdtemp(prefix="vhcheck_")
os.environ.update(VIDEO_HELPER_HOME=HOME, VH_NEXUS_ROOT=os.path.join(HOME, "nexus"), NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
ROOT = os.environ.get("VH_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import vh_check as VC  # noqa: E402
import video_helper_app as a  # noqa: E402

VC.log.disabled = True
PASS, FAIL = [], []


def ok(cond, what):
    (PASS if cond else FAIL).append(what)
    print(("✅ " if cond else "❌ ") + what)


# ---------- 自己拼 MP4 ----------
def box(kind, *body):
    b = b"".join(body)
    return struct.pack(">I4s", len(b) + 8, kind) + b


def full(kind, *body, v=0):
    return box(kind, struct.pack(">I", v << 24), *body)


def trak(kind, runs, scale=1000, offset=0.0):
    """runs：[(幾格, 每格幾秒)]；offset：開頭空幾秒"""
    stts = full(b"stts", struct.pack(">I", len(runs)), *[struct.pack(">II", c, round(d * scale)) for c, d in runs])
    mdia = box(b"mdia", full(b"mdhd", struct.pack(">IIII", 0, 0, scale, 0), b"\0" * 4),
               full(b"hdlr", b"\0" * 4, kind, b"\0" * 13), box(b"minf", box(b"stbl", stts)))
    edts = box(b"edts", full(b"elst", struct.pack(">I", 2), struct.pack(">IiI", round(offset * 1000), -1, 0x10000),
                             struct.pack(">IiI", 0, 0, 0x10000))) if offset else b""
    return box(b"trak", edts, mdia)


def mp4(video=((600, .1),), audio=((600, .1),), moov_first=True, extra=b"", size=4000, voff=0.0, aoff=0.0):
    traks = ([trak(b"vide", video, offset=voff)] if video else []) + ([trak(b"soun", audio, offset=aoff)] if audio else [])
    moov = box(b"moov", full(b"mvhd", struct.pack(">IIII", 0, 0, 1000, 0), b"\0" * 80), *traks, extra)
    head, mdat = box(b"ftyp", b"isom\0\0\2\0isomavc1"), box(b"mdat", b"\x5a" * size)
    return head + (moov + mdat if moov_first else mdat + moov)


GOOD = mp4()                                             # 60 秒
GAP = ((280, .1), (1, 4.1), (279, .1))                   # 0:28 起空了 4 秒，總長還是 60
BAD = mp4(video=GAP, audio=GAP)
LOGIN = "<!DOCTYPE html><html>請先登入無線網路</html>".encode() * 40


def look(data, expected=0):
    p = os.path.join(HOME, "x.mp4")
    with open(p, "wb") as f:
        f.write(data)
    return VC.inspect(p, expected)


def kind(data, expected=0):
    r = look(data, expected)
    return "ok" if r is None else ("broken" if r.broken else "warn")


# ---------- 只看索引 ----------
r = look(BAD)
ok(r and not r.broken and r.text == "完成，但 0:28～0:32 可能缺一段", f"兩軌同時空 4 秒 → 警告寫出時間（{r}）")
ok(kind(mp4(video=GAP, audio=((279, .1), (1, 3.9), (282, .1)))) == "warn", "兩軌空的時間差一點點 → 一樣抓到")
ok(kind(mp4(video=((120, .1),), audio=((120, .1),)), 60) == "warn", "網頁寫 60 秒、檔案只有 12 秒 → 警告")
ok(kind(mp4(audio=((540, .1),))) == "warn", "聲音比影像短 6 秒 → 警告")
normal = {
    "一般": mp4(), "只有聲音": mp4(video=()), "只有影像": mp4(audio=()), "可變幀率": mp4(video=[(1, .5), (1, .1), (1, .9)] * 40),
    "聲音晚 3 秒開始": mp4(audio=((570, .1),), aoff=3), "影像晚 2.5 秒開始": mp4(video=((575, .1),), voff=2.5),
    "聲音比影像短 1 秒": mp4(audio=((590, .1),)), "只有影像那軌空（本來就這樣）": mp4(video=GAP),
    "索引在後面": mp4(moov_first=False), "投影片（每格 5 秒）": mp4(video=((12, 5.0),)), "一張圖配聲音": mp4(video=((1, 60.0),)),
    "分段式": mp4(video=(), audio=(), extra=box(b"mvex")) , "後面多一點垃圾": GOOD + b"\x01\x02\x03\x04\x05\x06\x07\x08\x09",
}
wrong = {k: look(v, 60) for k, v in normal.items() if look(v, 60)}
ok(not wrong, f"{len(normal)} 種正常影片 0 誤報（{wrong}）")
ok(kind(GOOD, 61) == "ok" and kind(GOOD, 0) == "ok", "網頁多寫 1 秒、或沒寫長度 → 不警告")
broken = {"登入頁": LOGIN, "空檔": b"", "索引在後面、下載一半": mp4(moov_first=False)[:2000], "索引在前面、下載一半": GOOD[:len(GOOD) - 2000],
          "長度 0": mp4(video=((0, .1),), audio=())}
got = {k: kind(v) for k, v in broken.items()}
ok(set(got.values()) == {"broken"}, f"根本不是完整影片的都算失敗（{got}）")
ok(all(kind(x) == "ok" for x in (b"\x47" + b"\0" * 999, b"\x1a\x45\xdf\xa3" + b"\0" * 99, os.urandom(3000).replace(b"<", b"="))), "不是 MP4 → 照舊當作完成")
ok(VC.inspect(os.path.join(HOME, "沒有這個檔.mp4")) is None, "檢查本身出錯 → 照舊當作完成")

# 2 小時：30fps 影像＋聲音，最壞情況每一格長度都分開記
big = mp4(video=[(1, .033), (1, .034)] * 108000, audio=[(1, .021), (1, .022)] * 167000, size=10)
p = os.path.join(HOME, "big.mp4")
with open(p, "wb") as f:
    f.write(big)
t = time.perf_counter()
r = VC.inspect(p, 7200)
sec = time.perf_counter() - t
ok(sec < 0.5, f"2 小時的索引（{len(big) // 1000000} MB）{sec:.3f} 秒看完")

rnd, worst = random.Random(1), 0
seeds = [mp4(video=GAP), mp4(moov_first=False), mp4(audio=((570, .1),), aoff=3), BAD]
for i in range(1000):
    b = bytearray(seeds[i % len(seeds)])
    m = b.find(b"moov") - 4
    for _ in range(rnd.randint(1, 20)):
        how, at = rnd.randrange(4), rnd.randrange(max(0, m), min(len(b) - 8, m + 700))
        if rnd.random() < .2:
            at = rnd.randrange(len(b) - 8)
        if how == 0:
            b[at] = rnd.randrange(256)
        elif how == 1:
            b[at:at + 4] = b"\xff\xff\xff\xff"
        elif how == 2:
            b[at:at + 4] = rnd.choice([b"\0\0\0\0", b"\0\0\0\1", b"\x7f\xff\xff\xff", b"\0\0\0\x08"])
        else:
            del b[max(at, 16):]
            break
    t = time.perf_counter()
    look(bytes(b), 60)                                  # 丟例外就整個失敗
    worst = max(worst, time.perf_counter() - t)
ok(worst < 1, f"1000 種壞掉的 MP4 都不當掉，最慢 {worst:.3f} 秒")

# ---------- 真的下載 ----------
PLAN, ATTEMPT = [], [0]


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        what = PLAN[min(max(ATTEMPT[0], 1), len(PLAN)) - 1]
        if what == 404 and ATTEMPT[0]:
            return self.send_error(404)
        data, length = what if isinstance(what, tuple) else (GOOD if what == 404 else what, True)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        if length:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
srv.handle_error = lambda *x: None
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/v.mp4"
PAGE = "https://www.xvideos.com/video.abc123/test"
real_probe = a._probe_size


def probe(u, h):                                        # 每一次下載剛好問一次大小 → 用來數第幾次
    ATTEMPT[0] += 1
    return real_probe(u, h)


a._probe_size = probe
a._short_nap = lambda n: 0


def download(*plan):
    PLAN[:], ATTEMPT[0] = plan, 0
    out = tempfile.mkdtemp(dir=HOME)
    fmt = {"id": "mp4", "height": 720, "size": 1000, "exact": True, "audio": True, "direct": True, "url": URL, "headers": {},
           "media": {"url": URL, "referer": PAGE, "title": "片"}}
    try:
        path, warn = a.run_download(PAGE, fmt, out, stats={})
        err = ""
        with open(path, "rb") as f:
            content = f.read()
    except Exception as e:
        path, warn, err, content = None, None, str(e), None
    return {"warn": warn, "err": err, "content": content, "files": sorted(os.listdir(out)), "tries": ATTEMPT[0], "path": path}


r = download(GOOD)
ok(r["tries"] == 1 and r["warn"] is None and r["content"] == GOOD, f"正常影片：下載一次、沒有警告（{r['tries']} 次 {r['warn']} {r['err']}）")
r = download(BAD, GOOD)
ok(r["tries"] == 2 and r["warn"] is None and r["content"] == GOOD and len(r["files"]) == 1 and "(2)" not in r["files"][0],
   f"第一次缺一段 → 自動重新下載，只留好的那一個、檔名不變（{r['tries']} {r['warn']} {r['files']}）")
r = download(BAD, BAD)
ok(r["tries"] == 2 and r["warn"] == "完成，但 0:28～0:32 可能缺一段" and r["content"] == BAD and len(r["files"]) == 1,
   f"兩次都缺 → 只試一次、檔案留著、回傳警告（{r['tries']} {r['warn']} {r['files']}）")
r = download(BAD, 404)
ok(r["warn"] and r["content"] == BAD and len(r["files"]) == 1, f"重新下載失敗 → 第一次的檔案還在（{r['warn']} {r['err'][:60]} {r['files']}）")
for name, what in (("下載時變成登入頁", LOGIN), ("沒寫大小、送一半就斷（索引在前）", (GOOD[:len(GOOD) // 2], False)),
                   ("沒寫大小、送一半就斷（索引在後）", (mp4(moov_first=False)[:2000], False))):
    r = download(what)
    info = a.classify_error(r["err"])
    ok(r["err"] and info["kind"] == "network" and info["max"] == 8 and r["files"] == [],
       f"{name} → 失敗、會重試、不留假影片（{r['err'][:50]!r} {info['kind']} {r['files']}）")

# 「可能缺一段」的紀錄不算下載過：從瀏覽器重送要能再下載
f = os.path.join(HOME, "有.mp4")
open(f, "wb").close()
rec = {"status": a.DONE, "file": f, "url": PAGE, "error": "完成，但 0:28～0:32 可能缺一段"}
ok(a.find_downloaded([rec], PAGE) is None and a.find_downloaded([dict(rec, error="")], PAGE), "缺一段的不會被當成「已經下載過」跳過")

ok(VC.log.name.split(".")[0] == a.log.name, f"檢查結果要寫得進錯誤日誌（{VC.log.name}）")
print(f"\n通過 {len(PASS)}、失敗 {len(FAIL)}")
if FAIL:
    print("::error title=影片檢查::" + "；".join(FAIL)[:900])
os._exit(1 if FAIL else 0)
