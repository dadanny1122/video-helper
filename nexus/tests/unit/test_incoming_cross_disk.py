"""下載資料夾和半成品在不同磁碟：下載資料夾裡的正式檔名一定是完整的影片（當掉、空間不夠、檔案被鎖）"""
import errno
import os
import shutil
import subprocess
import sys

import pytest

from nexus.core.errors import NexusError
from nexus.master import incoming as inc
from nexus.storage.db import Database
from nexus.storage.repo import Repo
from nexus.tasks.service import TaskService
from nexus.tests.unit.test_incoming import CS, _prep, _put

DATA = bytes(range(256)) * 64                           # 16 KB
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


class _Failing:
    """寫進下載資料夾寫到一半：丟例外，或整個程式直接消失"""
    def __init__(self, f, die):
        self.f, self.die = f, die

    def write(self, b):
        self.f.write(bytes(b[:100]))
        self.f.flush()
        self.die()

    def __getattr__(self, k):
        return getattr(self.f, k)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


def _cross_disk(setattr_, dest):
    """假裝下載資料夾在另一顆磁碟：從外面改名進來一律 EXDEV（資料夾裡面自己改名可以）"""
    real = os.rename

    def rename(a, b, *x, **kw):
        inside = [os.path.realpath(p).startswith(os.path.realpath(dest) + os.sep) for p in (a, b)]
        if inside[0] != inside[1]:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real(a, b, *x, **kw)
    setattr_(os, "rename", rename)
    setattr_(shutil, "_winapi", None) if hasattr(shutil, "_winapi") else None   # Windows 的 copy2 不要走系統複製


def _break_writes(setattr_, dest, die):
    import builtins
    real = builtins.open

    def open_(file, mode="r", *a, **kw):
        f = real(file, mode, *a, **kw)
        if str(file).startswith(os.path.realpath(dest)) and set(mode) & set("wxa+"):
            return _Failing(f, die)
        return f
    setattr_(builtins, "open", open_)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(inc, "CHUNK_SIZE", CS)
    monkeypatch.setattr(inc, "SPACE_MARGIN", 0)
    monkeypatch.setattr(inc, "RENAME_WAIT", 0, raising=False)
    db = Database(str(tmp_path / "n.db"))
    db.migrate()
    dest = tmp_path / "下載"
    dest.mkdir()
    i = inc.Incoming(db, str(tmp_path / "incoming"), dest_dir=lambda: str(dest))
    row = _prep(db, TaskService(db, Repo(db)), i, DATA)
    for n in range(row["chunks_total"]):
        _put(i, row, n, DATA)
    yield db, i, dest, row["upload_id"]
    db.close()


def _videos(dest):
    return sorted(os.listdir(dest))


def _assert_delivered_once(i, dest, uid):
    out = i.complete(i.get(uid))
    assert _videos(dest) == ["影片.mp4"]
    assert (dest / "影片.mp4").read_bytes() == DATA
    assert out["master_path"] == os.path.realpath(dest / "影片.mp4")
    assert not os.path.exists(i.part_path(uid))


def test_cross_disk_delivers_whole_file(env, monkeypatch):
    _, i, dest, uid = env
    _cross_disk(monkeypatch.setattr, str(dest))
    _assert_delivered_once(i, dest, uid)


def _crash_child(tmp_path, dest, uid, how):
    """另開一個 Python 跑 complete()，在指定的地方用 os._exit 模擬被強制關掉"""
    code = f"""
import os, sys
from nexus.master import incoming as inc
from nexus.storage.db import Database
from nexus.tests.unit import test_incoming_cross_disk as t
dest = {str(dest)!r}
db = Database({str(tmp_path / "n.db")!r})
i = inc.Incoming(db, {str(tmp_path / "incoming")!r}, dest_dir=lambda: dest)
how = {how!r}
if how != "same_disk_after_rename":
    t._cross_disk(setattr, dest)
if how == "mid_copy":
    t._break_writes(setattr, dest, lambda: os._exit(9))
else:                                   # 改完名、要記成「收完」的那一刻被關掉
    update = i._update
    i._update = lambda c, u, **f: os._exit(9) if f.get("status") == "done" else update(c, u, **f)
i.complete(i.get({uid!r}))
"""
    r = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": ROOT}, capture_output=True)
    assert r.returncode == 9, r.stderr.decode("utf-8", "replace")


def test_killed_mid_copy_leaves_no_partial_video(env, tmp_path, monkeypatch):
    _, i, dest, uid = env
    _crash_child(tmp_path, dest, uid, "mid_copy")
    assert [x for x in _videos(dest) if x.endswith(".mp4")] == []      # 只可能有暫存檔
    assert os.path.getsize(i.part_path(uid)) == len(DATA)
    _cross_disk(monkeypatch.setattr, str(dest))
    assert i.clean_temps() == 1                                        # Master 重開
    _assert_delivered_once(i, dest, uid)                               # 節點接著 complete


@pytest.mark.parametrize("how", ["after_rename", "same_disk_after_rename"])
def test_killed_after_rename_does_not_deliver_twice(env, tmp_path, monkeypatch, how):
    _, i, dest, uid = env
    _crash_child(tmp_path, dest, uid, how)
    assert _videos(dest) == ["影片.mp4"] and i.get(uid)["status"] == "open"
    if how == "after_rename":
        _cross_disk(monkeypatch.setattr, str(dest))
    _assert_delivered_once(i, dest, uid)


def test_destination_full_five_times_then_ok(env, monkeypatch):
    _, i, dest, uid = env
    _cross_disk(monkeypatch.setattr, str(dest))

    def full():
        raise OSError(errno.ENOSPC, "No space left on device")
    with monkeypatch.context() as m:
        _break_writes(m.setattr, str(dest), full)
        for _ in range(5):
            with pytest.raises(NexusError) as e:
                i.complete(i.get(uid))
            assert e.value.code == "MASTER_DISK_FULL" and e.value.retry_after == inc.DISK_WAIT_SECONDS
            assert _videos(dest) == []
            assert open(i.part_path(uid), "rb").read() == DATA
            assert i.progress(i.get(uid)["task_id"])["disk_full"]
    _assert_delivered_once(i, dest, uid)
    assert not i.progress(i.get(uid)["task_id"])["disk_full"]


def test_rename_briefly_locked_is_retried(env, monkeypatch):
    _, i, dest, uid = env
    _cross_disk(monkeypatch.setattr, str(dest))
    crossing, left = os.rename, {"n": 3}

    def locked(a, b, *x, **kw):
        if str(a).endswith(".vhpart") and left["n"]:
            left["n"] -= 1
            raise PermissionError(errno.EACCES, "防毒軟體正在掃描")
        return crossing(a, b, *x, **kw)
    monkeypatch.setattr(os, "rename", locked)
    _assert_delivered_once(i, dest, uid)
    assert left["n"] == 0


@pytest.mark.parametrize("cross", [False, True])
def test_rename_locked_for_good_keeps_part(env, monkeypatch, cross):
    _, i, dest, uid = env
    if cross:
        _cross_disk(monkeypatch.setattr, str(dest))

    def locked(a, b, *x, **kw):
        raise PermissionError(errno.EACCES, "鎖住了")
    with monkeypatch.context() as m:
        m.setattr(os, "rename", locked)
        with pytest.raises(NexusError) as e:
            i.complete(i.get(uid))
        assert e.value.code == "INTERNAL_ERROR" and e.value.retry_after
    assert _videos(dest) == [] and os.path.getsize(i.part_path(uid)) == len(DATA)


def test_resent_complete_with_old_row_keeps_result(env):
    """節點等太久又送一次：第二個請求拿到的是舊資料列，不能把已經收完的重設掉"""
    _, i, dest, uid = env
    old = i.get(uid)
    first = i.complete(old)
    assert i.complete(old)["master_path"] == first["master_path"]
    assert i.get(uid)["status"] == "done" and _videos(dest) == ["影片.mp4"]


def test_clean_temps_only_removes_own_names(env):
    _, i, dest, uid = env
    mine = dest / f"vh-incoming-{uid}.vhpart"
    others = ["影片.mp4", "別人的.vhpart", "vh-incoming-abc.vhpart", f"vh-incoming-{uid}.vhpart.mp4", f"x-vh-incoming-{uid}.vhpart"]
    for n in [mine.name, *others]:
        (dest / n).write_bytes(b"x")
    assert i.clean_temps() == 1
    assert _videos(dest) == sorted(others)
    i.dest_dir = lambda: str(dest / "不存在")
    assert i.clean_temps() == 0


def test_master_start_cleans_temps(tmp_path):
    """Master 啟動（開始收檔之前）就清掉上次當掉留下的暫存檔"""
    from nexus.tests.integration.conftest import Master
    old = os.environ.get("VH_NEXUS_ROOT")
    m = Master(tmp_path / "m")
    try:
        m.dispatcher.incoming.dest_dir = lambda: str(tmp_path)
        stale = tmp_path / "vh-incoming-00000000-0000-0000-0000-000000000000.vhpart"
        stale.write_bytes(b"x")
        m.server.stop()
        m.server.start()
        assert not stale.exists()
    finally:
        m.stop()
        if old is None:
            os.environ.pop("VH_NEXUS_ROOT", None)
        else:
            os.environ["VH_NEXUS_ROOT"] = old
