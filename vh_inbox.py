"""收件匣（docs/infra/13-收件不遺失.md）：手機、瀏覽器送來的影片，先寫進硬碟才回「收到了」。不碰視窗，測試在 .github/inbox_test.py

inbox.json 一筆是「誰送的 ↔ 他的編號 ↔ 現在怎樣」，三種樣子：
・讀取中：還沒讀網頁，留著網址，重開後才知道要讀哪一部
・排隊：已經在 queue.json 裡（任務上寫著同一個 ticket），這裡就不留網址
・完成／取消／失敗／需要處理：只留片名、網站名稱、原因，給手機看

寫檔的順序（任何一點當掉，最壞只是多讀一次網頁）：
1. 收到：寫進 inbox.json → 才回 ok。回覆前當掉：對方沒收到 ok 會重送，手機的編號一樣，認得是同一筆
2. 讀完：任務連同 ticket 先寫進 queue.json → 才把這裡的網址丟掉。中間當掉：重開看到 queue.json 裡有這個 ticket，就知道讀過了
3. 做完：先在這裡記結果 → 才從 queue.json 拿掉。中間當掉：重開看到這裡記著完成，就不再放回佇列
反過來寫的話，2 會不見、3 會查不到結果。
"""
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from collections import OrderedDict

import vh_queue as VQ
from nexus.net import sites

log = logging.getLogger("video_helper")

NEW, QUEUED = "讀取中", "排隊"
DONE, CANCELLED, FAILED, NEEDS_ACTION = "完成", "取消", "失敗", "需要處理"      # 跟任務的狀態同樣的字
OVER = (DONE, CANCELLED, FAILED, NEEDS_ACTION)
WARNING = "完成，但"            # 影片可能不完整的警告（vh_check）都用這幾個字開頭；手機也要看得到
MAX_EACH = 200                  # 每支手機、瀏覽器各記幾筆（跟 vh_link.MAX_JOBS 一樣）
MAX_URL = 10_000                # 跟 Bridge 一次最多收的大小一樣
MAX_NEW = 500                   # 還沒讀取的最多幾部；滿了就先不收，不能為了收新的把答應過的丟掉
BROWSER = "browser"             # 來源：手機編號、BROWSER，或空字串（配對取消了，只剩影片要讀）
_TICKET, _JID = re.compile(r"[0-9a-f]{16}"), re.compile(r"[0-9a-f]{32}")


class InboxFull(Exception):
    """還沒讀取的太多了"""


def _plain(s, n=300):
    """給人看的字：網址拿掉（錯誤訊息常常會帶著網址）"""
    return re.sub(r"https?://\S+", "…", s if isinstance(s, str) else "").strip()[:n]


def _site(url):
    return sites.site_name(urllib.parse.urlsplit(url).hostname or "") or ""


class Inbox:
    """enabled()：有沒有開「保留下載紀錄」，沒開就完全不寫；check(來源, 網址, 影片位址)：合不合規（重開時再驗一次）"""

    def __init__(self, path, enabled, check):
        self.path, self.enabled, self.check = path, enabled, check
        self.lock = threading.RLock()
        self.items = OrderedDict()      # ticket → 一筆（內容不改，要改就整筆換掉）
        self.last = {}                  # ticket → 任務最後的樣子（使用者把任務移除時，才知道原本是失敗還是取消）
        self._disk = None               # 硬碟上現在的內容；None＝還不知道

    # ---- 硬碟 ----
    def _write(self):
        rows = list(self.items.values())
        key = json.dumps(rows, ensure_ascii=False, sort_keys=True)
        if key == self._disk:
            return
        if not rows:
            self._erase(".tmp", "")
        else:
            for i in range(3):
                try:
                    VQ.write_json(self.path, {"format": 1, "items": rows})
                    break
                except PermissionError:         # Windows：防毒剛好打開這個檔，等一下就好
                    if i == 2:
                        raise
                    time.sleep(0.05)
        self._disk = key

    def _erase(self, *tails):
        for t in tails:
            try:
                os.remove(self.path + t)
            except FileNotFoundError:
                pass

    def _flush(self):
        """改記錄用的：存不進去只記日誌，硬碟上還是舊的（最多重開後多讀一次），下次有變動會再存"""
        try:
            self._write()
        except OSError:
            log.exception("收件匣存不進去")

    def purge(self):
        """關掉「保留下載紀錄」：硬碟上什麼都不留"""
        with self.lock:
            self.items.clear()
            self.last.clear()
            try:
                self._erase(".tmp", ".bad", "")
                self._disk = "[]"
            except OSError:
                self._disk = None
                log.exception("收件匣刪不掉")

    # ---- 收件（連線的執行緒）----
    def add(self, ticket, src, jid, url, height, media, title=""):
        """寫進硬碟才回來。存不進去丟 OSError、太多丟 InboxFull，這兩種都當作沒收到"""
        with self.lock:
            if not self.enabled():
                return
            if sum(x["status"] == NEW for x in self.items.values()) >= MAX_NEW:
                raise InboxFull
            before = self.items.copy()
            self.items[ticket] = {"ticket": ticket, "src": src, "id": jid, "at": int(time.time()), "status": NEW,
                                  "url": url, "height": height, "media": (media or {}).get("url"),
                                  "title": (media or {}).get("title") or title or ""}
            self._trim(src)
            try:
                self._write()
            except BaseException:
                self.items = before
                try:
                    self._erase(".tmp")
                except OSError:
                    pass
                raise

    def _trim(self, src):
        """超過上限：先忘掉做完的，再來是排隊的（影片在 queue.json）；還沒讀取的只忘掉是誰送的"""
        mine = [k for k, x in self.items.items() if x["src"] == src]
        extra = len(mine) - MAX_EACH
        if extra > 0:
            rank = {NEW: 2, QUEUED: 1}
            for k in sorted(mine, key=lambda k: rank.get(self.items[k]["status"], 0))[:extra]:
                self._forget(k)

    def _forget(self, ticket):
        x = self.items[ticket]
        if x["status"] == NEW:
            self.items[ticket] = dict(x, src="", id="")
        else:
            del self.items[ticket]

    def drop(self, ticket):
        with self.lock:
            if self.items.pop(ticket, None):
                self._flush()

    def keep(self, phones, browser=True):
        """只留這些手機的（取消配對）；還沒讀取的影片已經答應了，留著讀，但忘掉是誰送的"""
        with self.lock:
            for k in [k for k, x in self.items.items()
                      if x["src"] and not (browser if x["src"] == BROWSER else x["src"] in phones)]:
                self._forget(k)
            self._flush()

    # ---- 之後的變化（視窗的執行緒）----
    def _finish(self, ticket, status, title, error):
        x = self.items.get(ticket)
        if not x or x["status"] in OVER:
            return
        if not x["src"]:                        # 沒有人會來問了
            del self.items[ticket]
            return
        self.items[ticket] = {"ticket": ticket, "src": x["src"], "id": x["id"], "at": x["at"], "status": status,
                              "site": x.get("site") or _site(x.get("url") or ""), "title": _plain(title),
                              "error": _plain(error) if status not in (DONE, CANCELLED) or status == DONE and str(error or "").startswith(WARNING) else ""}

    def finish(self, ticket, status, title="", error=""):
        """沒有變成任務就結束的（讀取失敗、已經下載過）"""
        with self.lock:
            self._finish(ticket, status, title, error)
            self._flush()

    def settle(self, tasks):
        """順序 3 的前半：要在 queue.json 存檔「之前」呼叫，把已經結束、或被使用者移除的任務記下來"""
        with self.lock:
            if not self.items:
                return
            here = {k: t for t in tasks for k in t.get("tickets") or ()}
            for k, t in here.items():
                self.last[k] = (t["status"], t.get("title"), t.get("note"))
                if t["status"] in (DONE, CANCELLED):
                    self._finish(k, *self.last[k])
            for k in [k for k in self.last if k not in here]:
                status, title, note = self.last.pop(k)
                self._finish(k, status if status in OVER else CANCELLED, title, note)
            self._flush()

    def queued(self, tickets):
        """順序 2 的後半：這些 ticket 的任務已經在硬碟的 queue.json 裡了，網址可以丟掉"""
        with self.lock:
            for k in tickets:
                x = self.items.get(k)
                if not x or x["status"] in (QUEUED, DONE, CANCELLED):
                    continue
                if x["src"]:
                    self.items[k] = {"ticket": k, "src": x["src"], "id": x["id"], "at": x["at"], "status": QUEUED,
                                     "site": x.get("site") or _site(x.get("url") or "")}
                else:
                    del self.items[k]
            self._flush()

    def forget_titles(self, titles, everything=False):
        """下載紀錄刪掉了：這裡的片名、原因也不留（只剩網站名稱）"""
        with self.lock:
            for k, x in self.items.items():
                if x["status"] in OVER and (x["title"] or x["error"]) and (everything or x["title"] in titles):
                    self.items[k] = dict(x, title="", error="")
            self._flush()

    # ---- 查 ----
    def get(self, ticket):
        with self.lock:
            return self.items.get(ticket)

    def unread(self):
        with self.lock:
            return OrderedDict((k, x) for k, x in self.items.items() if x["status"] == NEW)

    def phone_jobs(self):
        """給 LinkServer：手機編號 → {ticket: {"id", "at"}}，重開後才認得重送的"""
        out = {}
        with self.lock:
            for k, x in self.items.items():
                if x["src"] not in ("", BROWSER):
                    out.setdefault(x["src"], OrderedDict())[k] = {"id": x["id"], "at": x["at"]}
        return out

    # ---- 打開程式 ----
    def load(self, phones, browser):
        """讀回來；每一筆都重新檢查，不合規的丟掉。回傳丟掉幾筆"""
        with self.lock:
            try:
                bad = self.path + ".bad"            # 壞掉的檔留著給人看，但裡面有網址，不能一直放著
                if os.path.exists(bad) and time.time() - os.path.getmtime(bad) > VQ.KEEP_DAYS * 86400:
                    os.remove(bad)
            except OSError:
                pass
            try:
                raw = VQ.read_json(self.path, dict, {})
            except RecursionError:                  # 幾萬層括號
                raw = {}
            rows = raw.get("items")
            if not isinstance(rows, list):
                rows = []
                if os.path.exists(self.path):       # 看不懂、讀不到：先移開，不要被新的蓋掉
                    try:
                        os.replace(self.path, self.path + ".bad")
                    except OSError:
                        log.exception("收件匣移不開")
            bad = 0
            for d in rows:
                x = self._clean(d)
                if x and x["ticket"] not in self.items:
                    self.items[x["ticket"]] = x
                else:
                    bad += 1
            self.keep(phones, browser)
            return bad

    def _clean(self, d):
        """一筆 → 檢查過、只留認得的欄位；不對就 None"""
        if not isinstance(d, dict):
            return None
        g = d.get
        src, jid, at, status = g("src"), g("id"), g("at"), g("status")
        phone = src not in ("", BROWSER)
        if (not isinstance(g("ticket"), str) or not _TICKET.fullmatch(g("ticket")) or not isinstance(src, str)
                or (phone and not _TICKET.fullmatch(src)) or not isinstance(jid, str) or (phone and not _JID.fullmatch(jid))
                or type(at) is not int or not 0 <= at < 1 << 53 or not 0 <= time.time() - at + 86400 <= (VQ.KEEP_DAYS + 1) * 86400):
            return None
        x = {"ticket": g("ticket"), "src": src, "id": jid if phone else "", "at": at, "status": status}
        if status == NEW:
            url, media, h = g("url"), g("media"), g("height")
            if (not isinstance(url, str) or len(url) > MAX_URL or not (media is None or isinstance(media, str) and 0 < len(media) < 4000)
                    or not self.check(src, url, media)):
                return None
            x.update(url=url, media=media, height=h if type(h) is int and 0 < h <= 100_000 else None,
                     title=g("title")[:300] if isinstance(g("title"), str) else "")
        elif status == QUEUED:
            x["site"] = _plain(g("site"), 40)
        elif status in OVER:
            x.update(site=_plain(g("site"), 40), title=_plain(g("title")), error=_plain(g("error")))
        else:
            return None
        return x

    def match(self, tasks):
        """queue.json 也讀完之後對一次帳：不該再放回佇列的任務（這裡記著已經完成、取消）→ 回傳它們"""
        with self.lock:
            here = {k for t in tasks for k in t.get("tickets") or ()}
            for k in [k for k, x in self.items.items() if x["status"] == QUEUED and k not in here]:
                del self.items[k]               # 任務已經不在了（太舊被丟掉、queue.json 壞掉）：不知道結果，不要亂說
            return [t for t in tasks if any((self.get(k) or {}).get("status") in (DONE, CANCELLED) for k in t.get("tickets") or ())]
