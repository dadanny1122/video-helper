"""M1 節點的待送回報（nexus/worker/outbox.py）：存檔、重開、換身分、上限、壞檔、退避"""
import json
import os
import subprocess
import sys

import pytest

from nexus.core.errors import NexusError
from nexus.worker import outbox as ob
from nexus.worker.outbox import Outbox


def ev(n, etype="SUCCEEDED", task=None):
    return {"event_id": f"e{n}", "task_id": task or f"t{n}", "attempt_id": f"a{n}", "seq": n, "type": etype, "data": {"result": {"n": n}}}


@pytest.fixture
def clock(monkeypatch):
    class T:
        t = 1000.0
        monotonic = staticmethod(lambda: T.t)
        sleep = staticmethod(lambda s: None)
    monkeypatch.setattr(ob, "time", T)
    return T


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "outbox.json")


def test_saved_before_sending_and_survives_reopen(path, clock):
    b = Outbox(path, "d1")
    assert b.add("d1", ev(1, "UPLOADING")) and b.add("d1", ev(2))
    assert b.due() is None                                              # 任務自己正在送 → 補送不搶
    b2 = Outbox(path, "d1")                                             # 節點被強制關掉再開：記憶體全沒了
    assert b2.task_ids() == ["t1", "t2"]
    first = b2.due()
    assert (first["event_id"], first["seq"], first["data"]) == ("e1", 1, {"result": {"n": 1}})   # 同一個 event_id、seq
    assert b2.settle("e1") and Outbox(path, "d1").task_ids() == ["t2"]  # Master 收下 → 硬碟上也刪了


@pytest.mark.parametrize("code,gone", [("INVALID_TRANSITION", True), ("EVENT_OUT_OF_ORDER", True), ("TASK_NOT_FOUND", True),
                                       ("DEVICE_SUSPENDED", False), ("INTERNAL_ERROR", False), ("RATE_LIMITED", False),
                                       ("CREDENTIAL_EXPIRED", False)])
def test_only_permanent_rejection_deletes(path, clock, code, gone):
    b = Outbox(path, "d1")
    b.add("d1", ev(1))
    assert b.settle("e1", NexusError(code)) is gone
    assert Outbox(path, "d1").task_ids() == ([] if gone else ["t1"])


def test_new_identity_clears(path, clock):
    b = Outbox(path, "d1")
    b.add("d1", ev(1))
    b.bind("d2")
    assert b.task_ids() == [] and Outbox(path, "d1").task_ids() == []
    assert b.add("d1", ev(2)) is False                                  # 舊身分的任務這時才做完：不存，不能用新身分回報
    b.add("d2", ev(3))
    assert Outbox(path, "d9").task_ids() == []                          # 檔案跟現在的身分不符
    assert Outbox(path, None).task_ids() == []


@pytest.mark.parametrize("body", [b"", b"{", b"\xff\xfe\x00", b"[]", b'{"device_id":"d1","events":[{"event_id":1}]}',
                                  b'{"device_id":"d1","events":null}'])
def test_broken_file_does_not_stop_the_node(path, clock, body):
    with open(path, "wb") as f:
        f.write(body)
    b = Outbox(path, "d1")
    assert b.task_ids() == [] and os.path.isfile(path + ".bad")
    b.add("d1", ev(1))
    assert Outbox(path, "d1").task_ids() == ["t1"]


def test_killed_while_writing_leaves_old_or_new_file(path):
    """寫到一半被強制關掉（在 fsync 時、取代之前直接結束程序）→ 看到的是完整的舊版"""
    code = ("import os,sys\nfrom nexus.worker import outbox as ob\nb=ob.Outbox(sys.argv[1],'d1')\n"
            "e=lambda n:dict(event_id=f'e{n}',task_id=f't{n}',attempt_id='a',seq=n,type='SUCCEEDED',data={})\n"
            "b.add('d1',e(1))\nos.fsync=lambda fd:os._exit(9)\nb.add('d1',e(2))\n")
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    assert subprocess.run([sys.executable, "-c", code, path], cwd=root, timeout=60).returncode == 9
    assert Outbox(path, "d1").task_ids() == ["t1"]


def test_limits_days_and_count(path, clock, monkeypatch):
    b = Outbox(path, "d1")
    for n in range(ob.STOP_ACCEPT_AT):
        assert not b.crowded()
        b.add("d1", ev(n))
    assert b.crowded()                                                  # 先不接新任務，不是丟資料
    for n in range(100, 100 + ob.MAX_EVENTS):
        b.add("d1", ev(n))
    assert len(b.task_ids()) == ob.MAX_EVENTS and b.task_ids()[-1] == f"t{99 + ob.MAX_EVENTS}"
    monkeypatch.setattr(ob, "utcnow", lambda: "2099-01-01T00:00:00Z")
    assert b.due() is None and Outbox(path, "d1").task_ids() == []      # 超過 7 天


def test_backoff_connection_vs_single_refusal(path, clock):
    b = Outbox(path, "d1")
    for n in (1, 2):
        b.add("d1", ev(n))
        b.settle(f"e{n}", ConnectionRefusedError())                     # 兩個任務自己送都失敗
    waits = []
    for _ in range(8):
        t0 = clock.t
        while b.due() is None:
            clock.t += 0.5
        waits.append(clock.t - t0)
        b.settle("e1", TimeoutError())
    assert waits[0] <= 2 and max(waits) == ob.CONNECT_BACKOFF_MAX and waits == sorted(waits)
    clock.t += 60
    assert b.due()["event_id"] == "e1"
    b.settle("e1", NexusError("INTERNAL_ERROR"))                        # 這筆 Master 暫時不收 → 它自己等
    assert b.due()["event_id"] == "e2"                                  # 不擋別筆
    b.settle("e2", NexusError("RATE_LIMITED", retry_after=17))
    clock.t += 1.5
    assert b.due()["event_id"] == "e1"
    clock.t += 14
    assert b.due() is None
    clock.t += 2
    assert b.due()["event_id"] == "e2"


def test_disk_write_failure_keeps_it_in_memory(path, clock, monkeypatch):
    b = Outbox(path, "d1")
    real = os.replace
    monkeypatch.setattr(ob.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("防毒開著")))
    b.add("d1", ev(1))
    b.settle("e1", ConnectionError())
    assert b.task_ids() == ["t1"] and not os.path.exists(path)
    assert [x for x in os.listdir(os.path.dirname(path)) if x.endswith(".tmp")] == []
    monkeypatch.setattr(ob.os, "replace", real)
    clock.t += 5
    assert b.due()["event_id"] == "e1" and Outbox(path, "d1").task_ids() == ["t1"]     # 之後補存


def test_file_is_plain_json_without_secrets(path, clock):
    b = Outbox(path, "d1")
    b.add("d1", ev(1))
    raw = json.load(open(path, encoding="utf-8"))
    assert set(raw) == {"schema", "device_id", "events"}
    assert set(raw["events"][0]) == {"event_id", "task_id", "attempt_id", "seq", "type", "data", "created_at"}
