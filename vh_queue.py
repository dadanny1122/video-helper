"""下載不白費（v1.55.0，規格 docs/infra/08-下載不白費.md）：不碰視窗的部分，測試在 .github/resume_test.py

・QueueStore：還沒下載完的任務存進 queue.json，當機、停電、關掉程式之後還在
・pick_root：檔名撞到別的影片就加「 (2)」，絕對不蓋掉、不接到別人的檔案上
・drop_files：只刪「這次下載自己建立的」檔名（認不出來就留著），而且一定要在它的下載資料夾裡
・write_json／read_json：先寫暫存檔、確定寫進硬碟才換掉；讀到壞掉的檔案先留一份，不會被空的蓋過去
"""
import glob
import json
import logging
import os
import re
import sys
import time

log = logging.getLogger("video_helper")

KEEP_DAYS = 30                  # 放超過這麼久沒動的任務就不留了（影片位址早就過期）
MAX_TASKS = 500
DENIED = (401, 403, 404, 410)   # 下載到一半出現這些：幾乎都是影片位址過期，重試同一個位址沒有用
READ_WAIT = 8.0                 # 檔案被防毒、同步軟體鎖住時最多等幾秒


class Locked(OSError):
    """檔案在，可是一直讀不到。不能當成空的：之後一存檔就把原本的內容蓋掉了"""

    def __init__(self, path):
        super().__init__(f"讀不到 {path}")
        self.path = path


def write_json(path, obj, indent=1):
    """先寫 .tmp、確定進硬碟，再換掉：寫到一半停電，原本的檔案還在。
    errors="replace"：片名裡壞掉的字元（半個表情符號）變成 ?，不會害整份檔案都存不了"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", errors="replace") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=indent))     # dumps 比 dump 快很多（C 寫的編碼器）
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, kind, default):
    """讀 JSON；檔案在但內容壞了 → 改名成 .bad 留著（不然下次存檔就把它蓋掉了），回傳 default。
    讀不到（被鎖住）→ 等一下再試，READ_WAIT 秒後還是不行就丟 Locked"""
    end = time.monotonic() + READ_WAIT
    try:
        while True:
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                break
            except FileNotFoundError:
                return default
            except OSError as e:
                if time.monotonic() >= end:
                    log.error("一直讀不到 %s（%s）", os.path.basename(path), type(e).__name__)
                    raise Locked(path) from e
                time.sleep(0.2)
        if not isinstance(data, kind):
            raise ValueError("格式不對")
        return data
    except (ValueError, RecursionError) as e:   # JSONDecodeError、UnicodeDecodeError 都是 ValueError；幾萬層括號是 RecursionError
        log.error("%s 壞掉了（%s），改名成 .bad 留著", os.path.basename(path), e)
        try:
            os.replace(path, path + ".bad")
        except OSError:
            log.exception("壞掉的檔案改名失敗")
        return default


# ---------- 暫存檔 ----------

def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def inside(path, folder):
    """path 在 folder 裡面（不含 folder 自己）；queue.json 被改過也不能拿來刪別的地方的檔案"""
    try:
        a, b = _norm(path), _norm(folder)
        return a != b and os.path.commonpath([a, b]) == b
    except (ValueError, TypeError):             # 不同磁碟、不是字串
        return False


# 下載會產生的檔名（檔名後面那一段）：.mp4、.f137.mp4（影像聲音分開抓）、.mp4.part、.mp4.part0、.mp4.part-Frag3、.temp.mp4…
# 只認影音的副檔名：使用者放在旁邊的字幕、文字檔不算，也絕對不會被刪
_EXT = r"(?:mp4|m4a|m4v|webm|mkv|mov|ts|flv|3gp|mp3|aac|ogg|opus|unknown_video)"
_TMP = r"(?:\.part\d*|\.parts\.json|\.ytdl|\.joining|\.part-Frag\d+(?:\.part)?)"
TEMP_RE = re.compile(rf"^(?:\.temp\.{_EXT}|\.(?:f[\w.+-]{{1,60}}\.)?{_EXT}{_TMP}?)$", re.I)
TEMP_ONLY = re.compile(rf"^\.temp\.{_EXT}$|{_TMP}$", re.I)


def own_files(root, temp_only=False):
    """root（不含副檔名的完整路徑）這個下載留下的檔案；temp_only＝只要暫存檔，不含已經完整的"""
    out = []
    for p in glob.glob(glob.escape(root) + ".*"):
        tail = p[len(root):]
        if TEMP_RE.match(tail) and os.path.isfile(p) and (not temp_only or TEMP_ONLY.search(tail)):
            out.append(p)
    return sorted(out)


def made_files(root, temp_only=False, sig=""):
    """own_files 裡面「確定是這次下載建立的」，只有這些可以刪。
    own_files 只看名字，「Mr」會認到別部影片「Mr.Fox.mp4」（像 .f<格式>.mp4），「A」會認到「A.temp.mp4」。
    ・.f<格式>.mp4：格式代號要是這次下載的（sig＝「協定:代號+協定:代號」）
    ・.temp.mp4：轉檔途中才有，那時原始檔一定還在；完成後的清理（temp_only）不碰"""
    ids = "|".join(re.escape(i) for i in (p.partition(":")[2] for p in str(sig or "").split("+")) if i)
    src = rf"(?:\.f(?:{ids}))?\.{_EXT}" if ids else rf"\.{_EXT}"
    ours = re.compile(rf"^{src}{_TMP}?$", re.I)
    found = own_files(root)
    converting = not temp_only and any(re.match(rf"^{src}$", p[len(root):], re.I) for p in found)
    return [p for p in found
            if (ours.match(p[len(root):]) and (not temp_only or TEMP_ONLY.search(p[len(root):])))
            or (converting and re.match(rf"^\.temp\.{_EXT}$", p[len(root):], re.I))]


def drop_files(root, folder, temp_only=False, sig=""):
    """刪掉這個下載留下的檔案，回傳刪了幾個"""
    if not root or not inside(root, folder):
        return 0
    n = 0
    for p in made_files(root, temp_only, sig):
        try:
            os.remove(p)
            n += 1
        except OSError:
            log.exception("刪除暫存檔失敗：%s", p)
    return n


PATH_LIMIT = 240        # Windows 整條路徑（含暫存檔的尾巴）最多幾個字；系統上限 260，留一點給搬到子資料夾
NAME_BYTES = 255        # 其他系統：一個檔名最多幾個位元組


def _units(s):
    """Windows 算長度的方式：表情符號算 2"""
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def fit_root(root, tail, windows=None):
    """新下載的檔名太長就把標題截短（畫質標記留著）。tail＝之後還會接在後面的字數。
    佇列裡已經存好的 root 不能拿來呼叫：改了名字就接不起來"""
    windows = sys.platform == "win32" if windows is None else windows
    folder, base = os.path.split(root)
    m = re.search(r" \[\d+p\]$", base)
    mark = m.group() if m else ""
    title = base[:len(base) - len(mark)]
    tail += 5                                   # pick_root 撞名時加的「 (99)」

    def fits(t):
        if windows:
            return _units(os.path.abspath(folder)) + 1 + _units(t + mark) + tail <= PATH_LIMIT
        return len((t + mark).encode("utf-8", "surrogatepass")) + tail <= NAME_BYTES

    if fits(title):
        return root
    while len(title) > 8 and not fits(title):   # 資料夾深到連 8 個字都放不下：只能這樣了
        title = title[:-1]
    return os.path.join(folder, (title.rstrip(" .") or "video") + mark)


def pick_root(root, limit=99):
    """這個檔名有人用了（完成的影片，或別的任務留下的半成品）→ 換成「檔名 (2)」「檔名 (3)」…"""
    for i in range(1, limit + 1):
        cand = root if i == 1 else f"{root} ({i})"
        if not own_files(cand):
            return cand
    return f"{root} ({int(time.time())})"


def denied_code(err):
    """錯誤（例外或文字）裡的 401／403／404／410；沒有就 None"""
    code = getattr(err, "code", None) or getattr(err, "status", None)
    if code in DENIED:
        return code
    m = re.search(r"\b(?:http error|error|status)[ :]*(40[134]|410)\b", str(err), re.I)
    return int(m.group(1)) if m else None


# ---------- 佇列存檔 ----------

_STR = {"url": 4000, "title": 400, "out": 1000, "note": 300, "root": 1200, "sig": 200}


def _clean_media(m):
    if not isinstance(m, dict) or not all(isinstance(m.get(k), str) for k in ("url", "referer")):
        return None
    if not m["url"].startswith(("https://", "http://")) or len(m["url"]) > 4000:
        return None
    return {"url": m["url"], "referer": m["referer"][:4000], "title": str(m.get("title") or "")[:300]}


def _num(v, lo=0, hi=1 << 53):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else 0


def pack(t, status):
    """任務 → 要存的樣子：只留重新下載需要的欄位（不存 cookie、標頭）"""
    f = t.get("fmt") or {}
    d = {k: str(t.get(k) or "")[:n] for k, n in _STR.items()}
    d.update(status=status, size=_num(t.get("size")), progress=round(_num(t.get("progress"), 0, 100)),
             added=_num(t.get("added")),
             fmt={"id": str(f.get("id") or ""), "height": _num(f.get("height"), 0, 20000), "size": _num(f.get("size")),
                  "exact": bool(f.get("exact")), "audio": bool(f.get("audio")), "direct": bool(f.get("direct")),
                  "url": "", "headers": {}})
    media = _clean_media(f.get("media"))
    if media:
        d["fmt"]["media"] = media
    ks = t.get("tickets")                       # 收件匣（vh_inbox.py）的哪幾筆變成這個任務；不是送來的就沒有這一欄
    ks = [k for k in ks if isinstance(k, str) and re.fullmatch(r"[0-9a-f]{16}", k)][:50] if isinstance(ks, list) else []
    if ks:
        d["tickets"] = ks
    return d


def unpack(d, statuses, now):
    """存檔裡的一筆 → 任務；看不懂、太舊的回傳 None"""
    if not isinstance(d, dict) or not isinstance(d.get("fmt"), dict) or d.get("status") not in statuses:
        return None
    if not str(d.get("url") or "").startswith(("https://", "http://")) or not d.get("out") or not d["fmt"].get("id"):
        return None
    t = pack(d, d["status"])
    if t["added"] and now - t["added"] > KEEP_DAYS * 86400:
        return None
    if t["root"] and not inside(t["root"], t["out"]):
        t["root"] = ""
    # 半成品不見了 → 從頭下載；整個下載資料夾現在不在（隨身碟拔掉）看不出來，先留著
    if not t["root"] or (os.path.isdir(t["out"]) and not own_files(t["root"])):
        t.update(root="", sig="", progress=0)
    return t


class QueueStore:
    def __init__(self, path):
        self.path = path
        self._last = None
        self.ok = True                  # 硬碟上的跟最後一次 save 的一樣

    def load(self, statuses, now=None):
        """回傳 (任務清單, 太舊或壞掉而丟掉的筆數)"""
        now = now or time.time()
        raw = read_json(self.path, dict, {})
        rows = raw.get("tasks") if isinstance(raw.get("tasks"), list) else []
        out, bad = [], 0
        for d in rows[:MAX_TASKS]:
            t = unpack(d, statuses, now)
            if t:
                out.append(t)
                continue
            bad += 1
            if isinstance(d, dict) and isinstance(d.get("out"), str):      # 不要的任務，半成品也不留
                drop_files(str(d.get("root") or ""), d["out"], temp_only=True, sig=d.get("sig"))
        return out, bad

    def save(self, rows):
        """rows：pack() 過的；跟上次一樣就不寫硬碟。沒有任務就把檔案刪掉（不留網址）"""
        key = json.dumps(rows, ensure_ascii=False, sort_keys=True)
        self.ok = True
        if key == self._last:
            return False
        try:
            if rows:
                write_json(self.path, {"format": 1, "tasks": rows[:MAX_TASKS]})
            else:
                for p in (self.path, self.path + ".tmp"):
                    if os.path.exists(p):
                        os.remove(p)
            self._last = key
            return True
        except OSError:
            self.ok = False
            log.exception("儲存佇列失敗")
            return False
