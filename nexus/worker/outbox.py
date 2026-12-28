"""
節點的「待送回報」（M1，docs/nexus/12）：做完、失敗、取消、開始傳回這幾種回報，**送出前先存到硬碟**，Master 收下才刪。
原本只在記憶體裡重送 5 次（約 13 秒）就放棄：Master 剛好關著、或節點被強制關掉，做好的結果就不見了，Master 會叫人重做。
  ・同一筆永遠用同一個 event_id 和 seq 重送 → Master 會去重，重送幾次都一樣
  ・Master 說「永遠不會收」（REJECTED）也刪，不然會一直送
  ・換了身分（重新配對）就清掉：舊身分的回報，新的 Master 不會認得
  ・檔案壞掉 → 改名 .bad、從空的開始，節點照樣打得開；硬碟寫不進去 → 先放記憶體，之後再試
這裡只管「存、輪到誰、什麼時候再試」，不連網；真的送出去的是 executor。
"""
import json
import logging
import os
import tempfile
import threading
import time

from nexus.core.errors import NexusError
from nexus.core.models import parse_utc, utcnow

log = logging.getLogger("nexus.worker.outbox")
SCHEMA = 1
DURABLE = ("UPLOADING", "SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED")      # 弄丟了會讓任務卡住或白做的回報
# 這些代碼＝再送幾次都一樣，刪掉。憑證類的不算：身分作廢了就不會再送，重新配對時整批清掉
REJECTED = ("EVENT_OUT_OF_ORDER", "INVALID_TRANSITION", "TASK_NOT_ASSIGNED", "TASK_NOT_FOUND", "SCHEMA_INVALID", "PAYLOAD_TOO_LARGE")
# 天數：Master 關一個長假再開也補得到；再久的話使用者多半已經自己處理了，結果裡有檔案路徑，也不該一直留著
KEEP_SECONDS = 7 * 86400
# 筆數：心跳的 running 最多 64 個，超過 Master 會整份能力丟掉。執行中最多 4 個，所以這裡最多 60 筆。
#   正常一個任務只有一筆；積到 40 筆還送不出去就先不接新任務（不接比丟掉安全）
STOP_ACCEPT_AT = 40
MAX_EVENTS = 60
# 連不上 Master：1、2、4…最多 30 秒試一次（Master 一開，很快就補上；一次連線很便宜）
CONNECT_BACKOFF_MAX = 30
# 連得上但現在不收（暫停中、內部錯誤…）：那一筆自己等，不擋別筆
RETRY_BACKOFF_MAX = 60


class Outbox:
    def __init__(self, path: str, device_id: str | None = None):
        self.path = path
        self.device_id = device_id
        self.lock = threading.RLock()
        self._events = []                # 照發生順序；檔案裡就是這幾筆
        self._busy = set()               # 正在送的 event_id（任務自己在送，或補送中）→ 不要兩邊一起送
        self._retry = {}                 # event_id → (試了幾次, 什麼時候再試)
        self._hold = (0, 0.0)            # 連不上：(連續幾次, 什麼時候再試)，整批一起等
        self._unsaved = False
        self._load()

    # ---- 檔案 ----
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            events = [self._checked(e) for e in raw["events"]]
            owner = raw["device_id"]
        except FileNotFoundError:
            return
        except Exception as e:                                # 壞檔不能讓節點打不開
            log.warning("待送回報的檔案讀不懂（%s），改名 .bad、從空的開始", type(e).__name__)
            try:
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass
            return
        if not self.device_id or owner != self.device_id:
            log.info("待送回報是別的身分的，清掉 %d 筆", len(events))
            self._save()
            return
        self._events = events[-MAX_EVENTS:]
        self._expire()

    @staticmethod
    def _checked(e: dict) -> dict:
        e = {k: e[k] for k in ("event_id", "task_id", "attempt_id", "seq", "type", "data", "created_at")}
        ok = all(isinstance(e[k], str) for k in ("event_id", "task_id", "attempt_id")) and isinstance(e["seq"], int) \
            and e["type"] in DURABLE and isinstance(e["data"], dict)
        if not ok:
            raise ValueError("欄位不對")
        parse_utc(e["created_at"])
        return e

    def _save(self):
        """暫存檔 → fsync → 取代：斷電或被強制關掉，看到的一定是完整的舊版或新版"""
        body = json.dumps({"schema": SCHEMA, "device_id": self.device_id, "events": self._events}, ensure_ascii=False)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", prefix=".outbox-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            for i in range(5):
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:                       # Windows：防毒或備份軟體剛好開著這個檔
                    if i == 4:
                        raise
                    time.sleep(0.05)
            self._unsaved = False
        except OSError as e:
            self._unsaved = True                              # 記憶體裡還有，照樣會送；下次輪到補送時再存一次
            log.warning("待送回報存不進硬碟：%s", e)
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def _expire(self):
        now = parse_utc(utcnow())
        old = [e for e in self._events if (now - parse_utc(e["created_at"])).total_seconds() > KEEP_SECONDS]
        if old:
            log.warning("待送回報超過 %d 天還送不出去，放棄 %d 筆", KEEP_SECONDS // 86400, len(old))
            self._drop({e["event_id"] for e in old})

    def _drop(self, ids: set):
        self._events = [e for e in self._events if e["event_id"] not in ids]
        self._busy -= ids
        for i in ids:
            self._retry.pop(i, None)
        self._save()

    # ---- 身分 ----
    def bind(self, device_id: str | None):
        """現在的身分；跟存著的不一樣（重新配對）→ 舊的全部清掉"""
        with self.lock:
            if device_id == self.device_id:
                return
            self.device_id = device_id
            self._retry, self._hold = {}, (0, 0.0)
            had, self._events, self._busy = bool(self._events), [], set()
            if had or os.path.isfile(self.path):
                self._save()

    # ---- 存、刪 ----
    def add(self, device_id: str, ev: dict) -> bool:
        """送出前先存。存進來就算「正在送」，送完要呼叫 settle()。身分已經換掉的任務不存（回 False）"""
        with self.lock:
            if not device_id or device_id != self.device_id:
                return False
            self._events.append({**ev, "data": ev.get("data") or {}, "created_at": utcnow()})
            self._busy.add(ev["event_id"])
            extra = self._events[:-MAX_EVENTS]
            if extra:                                         # STOP_ACCEPT_AT 就不接新任務了，正常到不了這裡
                log.warning("待送回報太多，丟掉最舊的 %d 筆", len(extra))
                self._drop({e["event_id"] for e in extra})
            else:
                self._save()
            return True

    def settle(self, event_id: str, error: Exception | None = None) -> bool:
        """這次送的結果。error=None＝Master 回 200（含重複、過期的 attempt）。回傳「這筆結束了」"""
        with self.lock:
            self._busy.discard(event_id)
            if not any(e["event_id"] == event_id for e in self._events):
                return True
            now = time.monotonic()
            if error is None or isinstance(error, NexusError):
                self._hold = (0, 0.0)                         # 連得上
            if error is None or (isinstance(error, NexusError) and error.code in REJECTED):
                if error is not None:
                    log.info("Master 不收這筆回報（%s），不再送", error.code)
                self._drop({event_id})
                return True
            if isinstance(error, NexusError):
                n = self._retry.get(event_id, (0, 0))[0]
                wait = error.retry_after or min(RETRY_BACKOFF_MAX, 2 ** n)
                self._retry[event_id] = (n + 1, now + wait)
            else:
                n = self._hold[0]
                self._hold = (n + 1, now + min(CONNECT_BACKOFF_MAX, 2 ** min(n, 10)))
            return False

    # ---- 補送 ----
    def due(self) -> dict | None:
        """輪到哪一筆（標成「正在送」，送完要 settle）；都還沒到時間就回 None"""
        with self.lock:
            if self._unsaved:
                self._save()
            self._expire()
            now = time.monotonic()
            if now < self._hold[1]:
                return None
            for e in self._events:
                if e["event_id"] not in self._busy and now >= self._retry.get(e["event_id"], (0, 0.0))[1]:
                    self._busy.add(e["event_id"])
                    return dict(e)
            return None

    # ---- 給心跳、接任務用 ----
    def task_ids(self) -> list[str]:
        with self.lock:
            return list(dict.fromkeys(e["task_id"] for e in self._events))

    def crowded(self) -> bool:
        with self.lock:
            return len(self._events) >= STOP_ACCEPT_AT
