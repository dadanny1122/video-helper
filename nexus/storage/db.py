"""
SQLite 連線與升級。每個執行緒自己一條連線（ThreadingHTTPServer 每請求一執行緒）。
WAL、外鍵開、busy_timeout 5 秒。
"""
import logging
import os
import shutil
import sqlite3
import sys
import threading
import time

from nexus.core.models import utcnow
from nexus.storage.migrations import LATEST, MIGRATIONS

log = logging.getLogger("nexus.db")

# 診斷用（只記紀錄、不改行為）。紀錄裡只有執行緒名稱、檔名:行號、SQL 第一個字、秒數；不放參數、金鑰、網址。
SLOW_SECONDS = 1.0
_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def _caller(depth: int = 3) -> str:
    """呼叫端最靠近的幾層（不含這個檔），例如 storage/repo.py:118<master/server.py:398"""
    f, out = sys._getframe(1), []
    while f is not None and len(out) < depth:
        name = f.f_code.co_filename
        if name != __file__:
            out.append("/".join(name.replace("\\", "/").split("/")[-2:]) + f":{f.f_lineno}")
        f = f.f_back
    return "<".join(out)


class _Writers:
    """現在誰在寫：拿著寫入鎖的交易，和正在執行的單句寫入"""

    def __init__(self):
        self._lock = threading.Lock()
        self._now = {}                              # 連線 id → (種類, 執行緒, 呼叫位置, 開始時間)

    def add(self, key, kind: str, where: str):
        with self._lock:
            self._now[key] = (kind, threading.current_thread().name, where, time.monotonic())

    def remove(self, key):
        with self._lock:
            self._now.pop(key, None)

    def describe(self, skip) -> str:
        with self._lock:
            others = [v for k, v in self._now.items() if k != skip]
        now = time.monotonic()
        # tx 的時間是拿到鎖之後算起；single 還可能在排隊，所以叫 pending
        return "; ".join(f"{kind} thread={th} at={at} {'held' if kind == 'tx' else 'pending'}={now - t:.2f}s"
                         for kind, th, at, t in others) or "none-recorded"


class _Connection(sqlite3.Connection):
    writers: _Writers = None

    def execute(self, sql, *args):
        op = sql.split(None, 1)[0].upper() if sql.strip() else ""
        single = self.writers is not None and op in _WRITES and not self.in_transaction
        if single:
            self.writers.add(id(self), "single", _caller())
        t = time.monotonic()
        try:
            return super().execute(sql, *args)
        except sqlite3.OperationalError as e:
            if self.writers is not None and "locked" in str(e):
                log.warning("[db-lock] locked: op=%s waited=%.2fs thread=%s at=%s holders=[%s]", op, time.monotonic() - t,
                            threading.current_thread().name, _caller(), self.writers.describe(skip=id(self)))
            raise
        finally:
            if single:
                took = time.monotonic() - t
                if took > SLOW_SECONDS:
                    log.warning("[db-lock] slow single write: op=%s total=%.2fs thread=%s at=%s", op, took,
                                threading.current_thread().name, _caller())
                self.writers.remove(id(self))


class MigrationError(Exception):
    def __init__(self, msg, backup_path=None):
        super().__init__(msg)
        self.backup_path = backup_path


class Database:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._local = threading.local()
        self._writers = _Writers()

    # ---- 連線 ----
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=5, isolation_level=None,    # autocommit；交易自己 BEGIN
                                factory=_Connection)
            c.writers = self._writers
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=5000")
            self._local.conn = c
        return c

    def close(self):
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    class _Tx:
        def __init__(self, c):
            self.c = c

        def __enter__(self):
            self.t0 = time.monotonic()
            self.c.execute("BEGIN IMMEDIATE")
            self.t1 = time.monotonic()
            self.where = _caller()
            self.c.writers.add(id(self.c), "tx", self.where)
            return self.c

        def __exit__(self, et, ev, tb):
            t2 = time.monotonic()
            end = "COMMIT" if et is None else "ROLLBACK"
            try:
                self.c.execute(end)
            finally:
                t3 = time.monotonic()
                if not self.c.in_transaction:      # COMMIT 失敗時交易還開著、鎖還在 → 名單上要繼續留著
                    self.c.writers.remove(id(self.c))
                if t3 - self.t0 > SLOW_SECONDS:
                    log.warning("[db-lock] slow tx: wait=%.2fs body=%.2fs %s=%.2fs thread=%s at=%s", self.t1 - self.t0,
                                t2 - self.t1, end.lower(), t3 - t2, threading.current_thread().name, self.where)
            return False

    def tx(self):
        """with db.tx() as c: …  同一個交易裡做狀態改變＋寫稽核（規格 11.2）"""
        return self._Tx(self.conn())

    # ---- 升級 ----
    def user_version(self) -> int:
        return int(self.conn().execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> dict:
        """
        回傳 {"from": 舊版, "to": 新版, "backup": 備份路徑或 None}
        失敗：rollback、還原備份、丟 MigrationError（原資料不動，Master 不該啟動）
        """
        c = self.conn()
        cur = self.user_version()
        if cur > LATEST:
            raise MigrationError(f"資料庫版本 {cur} 比程式支援的 {LATEST} 新，請更新程式")
        if cur == LATEST:
            return {"from": cur, "to": cur, "backup": None}
        backup = None
        if cur > 0 and os.path.isfile(self.path):
            backup = f"{self.path}.bak-v{cur}-{int(time.time())}"
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            shutil.copy2(self.path, backup)
        try:
            c.execute("BEGIN IMMEDIATE")
            for ver in range(cur + 1, LATEST + 1):
                self._run_script(c, MIGRATIONS[ver])
                c.execute(f"PRAGMA user_version={ver}")
            c.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)", (str(LATEST),))
            c.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('last_migration_at', ?)", (utcnow(),))
            c.execute("INSERT OR IGNORE INTO schema_meta(key, value) VALUES ('created_at', ?)", (utcnow(),))
            c.execute("COMMIT")
        except Exception as e:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
            self.close()
            if backup:
                shutil.copy2(backup, self.path)
                for ext in ("-wal", "-shm"):
                    try:
                        os.remove(self.path + ext)
                    except FileNotFoundError:
                        pass
            raise MigrationError(f"資料庫升級失敗（{cur}→{LATEST}）：{e}", backup_path=backup) from e
        log.info("資料庫升級 %s → %s%s", cur, LATEST, f"（備份：{backup}）" if backup else "")
        return {"from": cur, "to": LATEST, "backup": backup}

    @staticmethod
    def _run_script(c, script: str):
        # executescript 會自己 COMMIT，破壞我們的交易 → 逐句執行
        for stmt in _split_sql(script):
            c.execute(stmt)


def _split_sql(script: str):
    """用分號切，但 TRIGGER 的 BEGIN…END; 要當一句"""
    out, buf, in_trigger = [], [], False
    for line in script.splitlines():
        s = line.strip()
        if not s or s.startswith("--"):
            continue
        buf.append(line)
        up = s.upper()
        if up.startswith("CREATE TRIGGER"):
            in_trigger = True
        if in_trigger:
            if up.endswith("END;"):
                out.append("\n".join(buf))
                buf, in_trigger = [], False
        elif s.endswith(";"):
            out.append("\n".join(buf))
            buf = []
    if buf:
        out.append("\n".join(buf))
    return out
