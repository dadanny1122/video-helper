"""M1 自動核對的規則，一條一條測（虛擬時間；真的 Registry／TaskService／Dispatcher，心跳和事件由測試自己送）"""
import contextlib
import json
import uuid

import pytest

from nexus import NEXUS_VERSION, PROTOCOL_VERSION
from nexus.core.errors import NexusError
from nexus.tests.sim.world import OLD_VERSION, World, virtual


class Bench:
    def __init__(self, w, version):
        self.w, self.version, self.seq, self.ev_seq = w, version, 0, 0
        w.open_db()
        w.master_boot()
        self.node = w.add_node(version)
        self.node.die()                                                # 不用模擬節點，心跳由測試送
        self.did = self.node.device_id

    def beat(self, *running, seq=None):
        self.seq = self.seq + 1 if seq is None else seq
        body = {"resources": {"platform": "windows"}, "adapters": {"test.sleep": "1.0"}, "running": list(running)}
        self.w.registry.heartbeat(self.w.repo.get_device(self.did), self.seq, self.version, PROTOCOL_VERSION, "IDLE", body=body)

    def wait(self, seconds):
        self.w.run_until(self.w.now + seconds)

    def dev(self):
        return self.w.repo.get_device(self.did)

    def event(self, etype, data=None, attempt=None):
        self.ev_seq += 1
        return self.w.dispatcher.event(self.dev(), self.tid, dict(event_id=str(uuid.uuid4()), attempt_id=attempt or self.aid,
                                                                  seq=self.ev_seq, type=etype, data=data or {}))

    def accept(self, **opts):
        """派一個任務、接受、開始跑"""
        self.beat()
        self.tid = self.w.add_task(seconds=30, **opts)
        self.wait(2)
        m = self.w.dispatcher.inbox(self.dev(), 0)["messages"][0]
        self.aid = m["attempt_id"]
        assert self.w.dispatcher.ack(self.dev(), {k: m[k] for k in ("task_id", "attempt_id", "lease_id")} | {"accept": True})["start"]
        self.event("RUNNING")
        self.ran = self.aid
        return self

    @property
    def task(self):
        return self.w.tasks.get(self.tid)

    def attempts(self):
        return [(a["status"], a["error_code"]) for a in self.w.tasks.tr.attempts_of(self.tid)]


@pytest.fixture
def bench():
    with contextlib.ExitStack() as stack:
        def make(version=NEXUS_VERSION):
            w = World(1)
            stack.callback(w.close)
            stack.enter_context(virtual(w))
            return Bench(w, version)
        yield make


def test_needs_grace_and_two_new_heartbeats(bench):
    b = bench().accept()
    for _ in range(4):                                                 # 40 秒內怎麼報都不算
        b.wait(10)
        b.beat()
    assert b.task["status"] == "RUNNING"
    b.wait(10)
    b.beat()                                                           # 寬限後第一次
    b.wait(5)
    assert b.task["status"] == "RUNNING"
    b.beat()                                                           # 第二次
    b.wait(1)
    assert b.task["status"] in ("QUEUED", "SCHEDULED") and b.attempts()[0] == ("LOST", "NODE_LOST_TASK")
    assert b.event("PROGRESS", attempt=b.ran) == {"stale": True, "stop": True}       # 舊的晚到 → 只記錄，叫它停


def test_listed_once_resets_the_count(bench):
    b = bench().accept()
    b.wait(50)
    for running in ((), (b.tid,), (), (b.tid,), ()):
        b.beat(*running)
        b.wait(2)
    assert b.task["status"] == "RUNNING"


def test_old_heartbeat_arriving_late_does_not_count(bench):
    b = bench().accept()
    b.wait(50)
    b.beat(seq=9)
    b.beat(seq=8)                                                      # 序號倒退：舊心跳晚到，或節點又重開了
    b.wait(2)
    assert b.task["status"] == "RUNNING"


def test_master_restart_starts_counting_again(bench):
    b = bench().accept()
    b.wait(50)
    b.beat()
    b.w.master_down()
    b.w.master_boot()
    b.beat()
    b.wait(2)
    assert b.task["status"] == "RUNNING"
    b.beat()
    b.wait(1)
    assert b.attempts()[0] == ("LOST", "NODE_LOST_TASK")


def lost(b):
    b.wait(50)
    b.beat()
    b.beat()
    b.wait(1)


@pytest.mark.parametrize("version,opts", [(OLD_VERSION, {}), (NEXUS_VERSION, {"max_attempts": 1})])
def test_no_auto_retry_for_old_nodes_or_used_up_attempts(bench, version, opts):
    b = bench(version).accept(**opts)
    lost(b)
    t = b.task
    assert (t["status"], t["error_code"], t["attempt_count"]) == ("FAILED", "NODE_LOST_TASK", 1)
    assert ("版本舊" in t["error_message"]) is (version == OLD_VERSION)     # 看得出為什麼沒有自動重做


def test_node_updated_after_accepting_is_still_old(bench):
    b = bench(OLD_VERSION).accept()
    b.version = NEXUS_VERSION                                          # 關掉、更新、重開
    lost(b)
    assert b.task["status"] == "FAILED"


def test_cancelling_becomes_cancelled(bench):
    b = bench().accept()
    b.w.cancel(b.tid)
    assert b.task["status"] == "CANCELLING"
    lost(b)
    assert b.task["status"] == "CANCELLED" and b.attempts() == [("LOST", "NODE_LOST_TASK")]


def test_unknown_goes_through_reconciling(bench):
    b = bench().accept()
    b.wait(320)
    assert b.task["status"] == "UNKNOWN"
    b.beat()
    b.wait(10)
    b.beat()
    b.wait(1)
    acts = [(a["action"], json.loads(a["details_json"]).get("previous")) for a in reversed(b.w.repo.audit_tail(50, b.tid))]
    i = acts.index(("task.unknown", "RUNNING"))
    assert acts[i + 1:i + 4] == [("task.reconciling", "UNKNOWN"), ("task.failed", "RECONCILING"), ("task.queued", "FAILED")]


def test_cancel_before_going_silent_is_remembered(bench):
    b = bench().accept()
    b.w.cancel(b.tid)
    b.wait(320)
    assert b.task["status"] == "UNKNOWN"
    b.beat(b.tid)
    b.event("PROGRESS")                                                # 還在跑 → 接回「取消中」，下次拿任務會再收到取消
    assert b.task["status"] == "CANCELLING"
    assert [m["kind"] for m in b.w.dispatcher.inbox(b.dev(), 0)["messages"]] == ["cancel"]
    assert b.event("CANCELLED")["status"] == "CANCELLED"


def test_suspended_or_revoked_is_left_to_the_user(bench):
    b = bench().accept()
    b.w.registry.suspend(b.did, "owner", "測試")
    lost(b)
    assert b.task["status"] == "UNKNOWN"
    b.w.registry.resume(b.did, "owner", "測試")
    b.w.registry.revoke(b.did, "owner", "測試")
    lost(b)
    assert b.task["status"] == "UNKNOWN"


def test_events_after_silence_do_not_kill_the_task(bench):
    """接受之後馬上斷網、變成狀態不明，節點回來才補到「準備／開始」：原本會被拒絕，節點就把任務停掉"""
    b = bench()
    b.accept()
    b.wait(320)
    assert b.event("PREPARING")["status"] == "RUNNING" and b.event("RUNNING")["status"] == "RUNNING"


def test_timed_out_report_without_the_earlier_ones(bench):
    """「準備／開始」都沒送到、只補到「逾時」：要記成逾時，不能被拒絕（拒絕了會被當成不見、又重跑一次）"""
    b = bench()
    b.event = lambda *a, **k: None
    b.accept()
    del b.event
    assert b.task["status"] == "ACCEPTED"
    assert b.event("TIMED_OUT")["status"] == "FAILED" and b.task["error_code"] == "TIMED_OUT"


def test_refuses_heartbeat_it_cannot_read(bench):
    b = bench().accept()
    b.wait(50)
    b.beat()
    b.beat("不是 id")                                                  # 整份能力不合格：不能拿來證明「沒在跑」
    b.beat()
    b.wait(1)
    assert b.task["status"] == "RUNNING"


def test_registry_still_needs_an_accepted_task(bench):
    b = bench().accept()
    with pytest.raises(NexusError):
        b.event("CANCELLED")                                           # 使用者沒按取消，節點自己說取消 → 不收（之後由核對處理）
