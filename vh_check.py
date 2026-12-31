"""下載完、說「完成」以前先看一下影片有沒有缺一段（只讀 MP4 的索引 moov：不解碼、不開其他程式）

inspect(路徑, 網頁寫的秒數, 檔名=None) → None（看不出問題，或這種檔案看不懂）或 Problem：
  broken=True   拿到的根本不是一部完整的影片（網頁、沒有索引、長度 0、檔案斷掉）→ 這次下載算失敗
  broken=False  能播，但可能缺一段 → 檔案留著，只告訴使用者
看不懂的（不是 MP4、分段式 MP4、索引太大、內容怪到讀不下去）一律回 None：寧可漏抓，不能冤枉好檔案。
有給檔名（Nexus 節點下載、傳回的檔案）時多看幾項：副檔名是 .mp4／.m4v，開頭卻不是任何一種影片；
.webm／.mkv 開頭不是 EBML；.m4a 開頭不是 ftyp → broken。打不開（被占用）再試一次，還是不行回警告。
"""
import array
import logging
import os
import struct
import sys
import time
from collections import namedtuple

log = logging.getLogger("video_helper")

Problem = namedtuple("Problem", "broken text")

MAX_MOOV = 64 * 1024 * 1024
MAX_BOXES = 200000           # 再多就不看了（避免壞檔讓迴圈跑很久）
GAP = 1.0                    # 一格超過這麼久＝中間空了
TS_SEARCH = 64 * 1024        # MPEG-TS 前面可能有雜訊，往後找這麼多
OPEN_WAIT = 0.5              # 檔案打不開（防毒軟體正在掃）→ 等一下再試一次


def _clock(sec):
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _boxes(b, start, end):
    """b[start:end] 裡的每個 box → (種類, 內容開頭, 內容結尾)；長度不合理就停"""
    for _ in range(MAX_BOXES):
        if start + 8 > end:
            return
        n, kind = struct.unpack_from(">I4s", b, start)
        head = 8
        if n == 1:
            if start + 16 > end:
                return
            n, head = struct.unpack_from(">Q", b, start + 8)[0], 16
        elif n == 0:
            n = end - start
        if n < head or start + n > end:
            return
        yield kind, start + head, start + n
        start += n


def _child(b, start, end, *path):
    for want in path:
        for kind, s, e in _boxes(b, start, end):
            if kind == want:
                start, end = s, e
                break
        else:
            return None
    return start, end


def _is_ts(f, head):
    """MPEG-TS（188 位元組一包）或 M2TS（192）；前面可以有 ID3 標籤或一點雜訊"""
    if head[:1] == b"G" and head[188:189] == b"G" and head[376:377] in (b"G", b""):
        return True
    start = 0
    if head[:3] == b"ID3" and len(head) >= 10:          # 標籤長度是每個位元組 7 bit
        start = 10 + ((head[6] & 127) << 21 | (head[7] & 127) << 14 | (head[8] & 127) << 7 | (head[9] & 127))
    f.seek(start)
    data = f.read(TS_SEARCH)
    for step in (188, 192):
        i = data.find(b"G")
        while 0 <= i < len(data) - 4 * step:
            if data[i:i + 4 * step + 1:step] == b"GGGGG":  # 連續 5 包才算，亂數碰不到
                return True
            i = data.find(b"G", i + 1)
    return False


def _wrong_content(f, head, ext):
    """內容跟副檔名對不上 → 說明文字；看得過去 → None"""
    if ext in (".webm", ".mkv") and head[:4] != b"\x1a\x45\xdf\xa3":
        return "副檔名是 WebM／MKV，內容卻不是影片"
    if ext == ".m4a" and head[4:8] != b"ftyp":
        return "副檔名是 M4A，內容卻不是聲音"
    if ext in (".mp4", ".m4v") and head[4:8] != b"ftyp":
        # 開頭不是 ftyp 但還是能播的：沒有 ftyp 的舊 QuickTime、MKV／WebM、FLV、MPEG-TS（切片接起來沒換包裝）
        if not (head[4:8] in (b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot")
                or head[:4] == b"\x1a\x45\xdf\xa3" or head[:3] == b"FLV" or _is_ts(f, head)):
            return "副檔名是 MP4，內容卻不是影片"
    return None


def _moov(path, ext=""):
    """回傳 (moov 的內容, 是不是分段式) 或 Problem 或 None（看不懂）"""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(512)
        if not size:
            return Problem(True, "檔案是空的")
        if head.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith((b"<!doctype html", b"<html", b"<head")):
            return Problem(True, "拿到的是網頁，不是影片")
        wrong = _wrong_content(f, head, ext)
        if wrong:
            return Problem(True, wrong)
        if head[4:8] != b"ftyp":
            return None
        f.seek(0)
        pos, moov, fragmented = 0, None, False
        for _ in range(MAX_BOXES):
            if pos + 8 > size:
                break
            f.seek(pos)
            h = f.read(16)
            n, kind = struct.unpack_from(">I4s", h)
            skip = 8
            if n == 1 and len(h) == 16:
                n, skip = struct.unpack_from(">Q", h, 8)[0], 16
            elif n == 0:
                n = size - pos
            if n < skip:
                break                                    # 後面接了看不懂的東西
            if pos + n > size:
                if kind in (b"moov", b"mdat", b"moof"):
                    return Problem(True, "影片檔缺了後面的部分")
                break
            if kind == b"moof":
                fragmented = True
            if kind == b"moov":
                if n > MAX_MOOV:
                    return None
                f.seek(pos + skip)
                moov = f.read(n - skip)
            pos += n
        else:
            return None
    if moov is None:
        return Problem(True, "影片檔沒有索引（下載到一半就斷了）")
    return moov, fragmented


def _track(b, start, end, movie_scale):
    """一軌 → (種類, 開頭空白秒數, 總長秒數, [(空隙開始, 結束)])；不是影像／聲音回 None"""
    hdlr = _child(b, start, end, b"mdia", b"hdlr")
    mdhd = _child(b, start, end, b"mdia", b"mdhd")
    stts = _child(b, start, end, b"mdia", b"minf", b"stbl", b"stts")
    if not (hdlr and mdhd and stts):
        return None
    kind = b[hdlr[0] + 8:hdlr[0] + 12]
    if kind not in (b"vide", b"soun"):
        return None
    scale = struct.unpack_from(">I", b, mdhd[0] + (20 if b[mdhd[0]] else 12))[0]
    offset = 0.0
    elst = _child(b, start, end, b"edts", b"elst")
    if elst and movie_scale:                             # 開頭的空白（這一軌晚一點才開始）
        v = b[elst[0]]
        if struct.unpack_from(">I", b, elst[0] + 4)[0]:
            length, media = struct.unpack_from(">Qq" if v else ">Ii", b, elst[0] + 8)
            if media == -1:
                offset = length / movie_scale
    n = min(struct.unpack_from(">I", b, stts[0] + 4)[0], (stts[1] - stts[0] - 8) // 8)
    table = array.array("I", b[stts[0] + 8:stts[0] + 8 + 8 * n])
    if sys.byteorder == "little":
        table.byteswap()
    counts, deltas = table[0::2], table[1::2]
    total = sum(c * d for c, d in zip(counts, deltas))
    gaps = []
    if n and max(deltas) > GAP * scale and sum(counts) > 1:          # 只有一格＝一張圖當影像，不算
        t = 0
        for c, d in zip(counts, deltas):
            if c == 1 and d > GAP * scale:               # 缺一段＝某一格特別長（連續很多格都長是本來就慢）
                gaps.append((offset + t / scale, offset + (t + d) / scale))
            t += c * d
    return kind, offset, total / scale, gaps


def _analyze(moov, fragmented, expected):
    if fragmented or _child(moov, 0, len(moov), b"mvex"):
        return None                                      # 分段式：長度不在索引裡，看不出來
    mvhd = _child(moov, 0, len(moov), b"mvhd")
    movie_scale = struct.unpack_from(">I", moov, mvhd[0] + (20 if moov[mvhd[0]] else 12))[0] if mvhd else 0
    tracks = [t for kind, s, e in _boxes(moov, 0, len(moov)) if kind == b"trak"
              for t in [_track(moov, s, e, movie_scale)] if t and t[2] > 0]
    if not tracks:
        return Problem(True, "影片長度是 0")
    tracks.sort(key=lambda t: t[0] != b"vide")
    # 影像和聲音在差不多的時間都空了（只有一軌空的：有些影片本來就這樣）
    for a, b in tracks[0][3]:
        if all(any(x < b + 2 and y > a - 2 for x, y in t[3]) for t in tracks[1:]):
            return Problem(False, f"完成，但 {_clock(a)}～{_clock(b)} 可能缺一段")
    total = max(t[1] + t[2] for t in tracks)
    if expected and expected - total > max(3, expected * .02):
        return Problem(False, f"完成，但影片只有 {_clock(total)}（網頁寫 {_clock(expected)}），可能缺一段")
    video = max((t[1] + t[2] for t in tracks if t[0] == b"vide"), default=0)      # 比「播到第幾秒」：有些軌本來就晚一點開始
    audio = max((t[1] + t[2] for t in tracks if t[0] == b"soun"), default=0)
    if video and audio and abs(video - audio) > max(2, max(video, audio) * .02):
        return Problem(False, f"完成，但影像和聲音的長度差了 {abs(video - audio):.0f} 秒，可能不完整")
    return None


def inspect(path, expected=0, name=None):
    """看檔案；檢查本身出錯（打不開、內容怪）→ 記日誌、當作沒問題。
    有給檔名的：打不開不能默默算沒問題 → 再試一次，還是不行回警告"""
    ext = os.path.splitext(name)[1].lower() if name else ""
    for again in (bool(name), False):
        try:
            got = _moov(path, ext)
            if got is None or isinstance(got, Problem):
                return got
            return _analyze(*got, expected if isinstance(expected, (int, float)) else 0)
        except FileNotFoundError:
            log.exception("影片檢查沒跑完（照常當作完成）")
            return None
        except OSError:
            if again:
                time.sleep(OPEN_WAIT)
                continue
            log.exception("影片檢查打不開檔案")
            return Problem(False, "完成，但檔案打不開，沒能檢查是不是完整") if name else None
        except Exception:
            log.exception("影片檢查沒跑完（照常當作完成）")
            return None
