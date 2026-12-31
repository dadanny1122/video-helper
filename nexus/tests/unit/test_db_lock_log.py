"""資料庫鎖的診斷紀錄：拿不到鎖時要指得出是誰拿著；交易太久要分出等鎖／內容／COMMIT；紀錄不能有參數"""
import logging
import re
import sqlite3
import threading
import time

import pytest

from nexus.storage.db import Database

SECRET = "SECRET-token-https://example.invalid/x"
INSERT = "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)"


@pytest.fixture
def db(tmp_path):
    d = Database(str(tmp_path / "n.db"))
    d.migrate()
    return d


def test_locked_writes_name_the_holder(db, caplog):
    held, release, errors = threading.Event(), threading.Event(), []

    def hold():
        with db.tx() as c:                                      # HOLDER 這一行要出現在紀錄裡
            c.execute(INSERT, ("h", SECRET))
            held.set()
            release.wait(20)

    def try_tx():
        try:
            with db.tx():
                pass
        except sqlite3.OperationalError as e:
            errors.append(str(e))

    def try_single():
        try:
            db.conn().execute(INSERT, ("s", SECRET))
        except sqlite3.OperationalError as e:
            errors.append(str(e))

    holder = threading.Thread(target=hold, name="holder-thread")
    caplog.set_level(logging.WARNING, "nexus.db")
    holder.start()
    assert held.wait(5)
    others = [threading.Thread(target=f, name=f.__name__) for f in (try_tx, try_single)]
    for t in others:
        t.start()
    time.sleep(6)                                               # 超過 busy_timeout（5 秒）
    release.set()
    for t in [*others, holder]:
        t.join(10)
    assert errors == ["database is locked"] * 2                # 行為不變：照樣丟出、不重試
    with open(__file__, encoding="utf-8") as f:
        line = next(i for i, s in enumerate(f, 1) if "# HOLDER" in s)
    locked = {re.search(r"op=(\w+)", m)[1]: m for m in caplog.messages if "[db-lock] locked" in m}
    assert set(locked) == {"BEGIN", "INSERT"}
    for m in locked.values():
        assert float(re.search(r"waited=([\d.]+)s", m)[1]) >= 4.5
        holder_part = m.split("holders=[")[1]
        assert "tx thread=holder-thread" in holder_part and f"test_db_lock_log.py:{line}" in holder_part, m
        assert float(re.search(r"held=([\d.]+)s", holder_part)[1]) >= 4.5
    slow = [m for m in caplog.messages if "slow tx" in m]
    assert len(slow) == 1 and f"test_db_lock_log.py:{line}" in slow[0]
    assert re.search(r"wait=0\.\d+s body=[56]\.\d+s commit=\d+\.\d+s", slow[0]), slow[0]
    assert SECRET not in caplog.text and "example.invalid" not in caplog.text


def test_normal_writes_log_nothing(db, caplog):
    caplog.set_level(logging.WARNING, "nexus.db")
    with db.tx() as c:
        c.execute(INSERT, ("a", SECRET))
    db.conn().execute(INSERT, ("b", SECRET))
    with pytest.raises(RuntimeError), db.tx():
        raise RuntimeError("x")
    assert not caplog.messages
    assert db._writers.describe(skip=None) == "none-recorded"   # 放掉鎖（含 ROLLBACK）後名單要清空
