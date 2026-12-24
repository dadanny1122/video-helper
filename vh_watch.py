"""P7-2 手機看電腦裡的影片：電腦這邊的「書架」（docs/link/01-手機看電腦裡的影片.md）。連線、簽章、權限在 vh_link.py。

手機只拿得到編號，換不回檔案位置；只有下載紀錄裡「完成」的影片有編號。
紀錄也不能盡信（可以從備份檔匯入，也可能被別的程式改），所以每讀一塊都從頭檢查一次。
"""
import hashlib
import hmac
import logging
import os
import re
import secrets
import stat
import threading
import urllib.parse

import vh_extras as VX

log = logging.getLogger("video_helper")

EXT = (".mp4", ".m4v", ".mov", ".mkv", ".webm")
PAGE = 50
MAX_BLOCK = 1 << 20
DONE = "完成"
_ROUTE = re.compile(r"/v1/(?:videos/(?P<page>[1-9][0-9]{0,2})|thumb/(?P<thumb>[0-9a-f]{32})"
                    r"|media/(?P<id>[0-9a-f]{32})/(?P<ver>[0-9a-f]{16})/(?P<at>0|[1-9][0-9]{0,14})/(?P<size>[1-9][0-9]{0,6}))", re.ASCII)
_JUNK = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")


class WatchError(Exception):
    """GONE：不給看（不說是哪一項不符）；CHANGED：檔案換過了，手機要重新拿清單；BAD_FIELDS：參數不對"""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def is_video(head: bytes) -> bool:
    """看檔案開頭是不是真的影片（副檔名可以亂取）"""
    return head[4:8] == b"ftyp" or head[:4] == b"\x1aE\xdf\xa3"


def inside(path, folder) -> bool:
    a, b = (os.path.normcase(os.path.normpath(x)) for x in (path, folder))
    return a.startswith(b.rstrip("\\/") + os.sep)


def path_ok(path, download_dir="") -> bool:
    """只看字，不碰檔案：網路路徑光是「看在不在」就會連過去，所以要先擋"""
    if not isinstance(path, str) or "\0" in path or os.path.splitext(path)[1].lower() not in EXT or not os.path.isabs(path):
        return False
    if ":" in path[2:]:                                  # 藏在別的檔案後面的資料流
        return False
    if VX.is_network_path(path):                         # 下載資料夾本來就設在 NAS 的人，只收那裡面的
        return VX.is_network_path(download_dir) and inside(path, download_dir)
    return True


class Shelf:
    """history()：回 (版本號, 紀錄清單, 有沒有保留紀錄)；download_dir()：現在的下載資料夾；thumb(路徑)：JPEG、None（還在做）或 b""（做不出來）"""

    def __init__(self, folder, history, download_dir=lambda: "", thumb=None):
        self.folder, self.history, self.download_dir, self.thumb = folder, history, download_dir, thumb
        self.lock = threading.Lock()
        self.key = None
        self.index = (None, {})

    def _secret(self):
        with self.lock:
            if self.key is None:
                p = os.path.join(self.folder, "media.key")
                try:
                    with open(p, "rb") as f:
                        k = f.read(33)
                except OSError:
                    k = b""
                if len(k) != 32:
                    k = secrets.token_bytes(32)
                    os.makedirs(self.folder, exist_ok=True)
                    with open(p, "wb") as f:
                        f.write(k)
                self.key = k
            return self.key

    def _mac(self, *parts):
        return hmac.new(self._secret(), "|".join(map(str, parts)).encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()

    def _id(self, path):
        return self._mac("id", os.path.normcase(os.path.normpath(path)))[:32]

    def _ver(self, st):
        return self._mac("ver", st.st_size, st.st_mtime_ns)[:16]

    def _rows(self):
        """編號 → 紀錄（新的在前；同一個檔案只留最新的一筆）。紀錄沒變就不重算"""
        version, items, _ = self.history()
        with self.lock:
            if self.index[0] == version and version is not None:
                return self.index[1]
        out, folder = {}, self.download_dir()
        for r in items:
            if isinstance(r, dict) and r.get("status") == DONE and path_ok(r.get("file"), folder):
                out.setdefault(self._id(r["file"]), r)
        with self.lock:
            self.index = (version, out)
        return out

    def _path(self, vid):
        r = self._rows().get(vid)
        p = r and r.get("file")                          # 紀錄可能剛被改過：不靠當初算編號時的樣子
        if not p or r.get("status") != DONE or not path_ok(p, self.download_dir()) or not hmac.compare_digest(self._id(p), vid):
            raise WatchError("GONE")
        return p

    def _open(self, vid):
        """檢查完才給：回 (打開的檔案, 資訊)。之後都用這個檔案代碼，不再用路徑打開第二次"""
        p, f = self._path(vid), None
        try:
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):             # 捷徑、連結點、裝置
                raise WatchError("GONE")
            f = open(p, "rb", buffering=0)
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not is_video(f.read(12)):
                raise WatchError("GONE")
            return f, st
        except BaseException as e:
            if f:
                f.close()
            if isinstance(e, (OSError, ValueError)):
                raise WatchError("GONE") from None
            raise

    # ---- 手機的三種請求 ----
    def list(self, page):
        rows = list(self._rows().items())
        out = []
        for vid, r in rows[(page - 1) * PAGE:page * PAGE]:
            try:
                st = os.lstat(r["file"])
            except (OSError, ValueError, KeyError):
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            t = _JUNK.sub("", str(r.get("title") or "")).strip()
            host = (urllib.parse.urlsplit(str(r.get("url") or "")).hostname or "") if "//" in str(r.get("url") or "") else ""
            h = r.get("height")
            out.append({"id": vid, "ver": self._ver(st), "title": "" if re.match(r"https?://", t, re.I) else t[:200],
                        "site": ".".join(host.split(".")[-2:])[:60], "height": h if type(h) is int else 0, "size": st.st_size,
                        "time": _JUNK.sub("", str(r.get("time") or ""))[:16]})
        return {"videos": out, "page": page, "pages": max(1, -(-len(rows) // PAGE)), "history": bool(self.history()[2])}

    def block(self, vid, ver, at, size):
        if size > MAX_BLOCK:
            raise WatchError("BAD_FIELDS")
        f, st = self._open(vid)
        with f:
            if not hmac.compare_digest(self._ver(st), ver):
                raise WatchError("CHANGED")
            if at >= st.st_size:
                raise WatchError("BAD_FIELDS")
            f.seek(at)
            want, out = min(size, st.st_size - at), bytearray()
            while len(out) < want:
                b = f.read(want - len(out))
                if not b:
                    raise WatchError("CHANGED")          # 讀到一半變短了
                out += b
            return bytes(out)

    def picture(self, vid):
        f, _ = self._open(vid)
        f.close()
        b = self.thumb(self._path(vid)) if self.thumb else b""
        if b is None:
            raise WatchError("LATER")
        if not b:
            raise WatchError("NO_THUMB")
        return b


def route(path):
    """→ (種類, 參數)；不認得回 None"""
    m = _ROUTE.fullmatch(path)
    if not m:
        return None
    if m["page"]:
        return "list", (int(m["page"]),)
    if m["thumb"]:
        return "picture", (m["thumb"],)
    return "block", (m["id"], m["ver"], int(m["at"]), int(m["size"]))
