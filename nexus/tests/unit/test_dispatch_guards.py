"""
派送層的把關條件（nexus/tasks/dispatch.py）：每一條改壞了，這裡要有測試失敗。
真的 Database／DeviceRegistry／TaskService／Scheduler／Dispatcher，節點的請求由測試直接呼叫；時間是假的，不用真的等。
秒數都從模組和任務的 manifest 讀，改常數不用改測試。
"""
import datetime as real_dt
import hashlib
import io
import json
import types
import uuid

import pytest

from nexus import NEXUS_VERSION, PROTOCOL_VERSION
from nexus.core import models
from nexus.core.errors import NexusError
from nexus.master import registry as registry_mod
from nexus.master.connections import ConnectionRegistry
from nexus.storage.db import Database
from nexus.storage.repo import Repo
from nexus.tasks import dispatch, manifest, scheduler, service

STEP = 20          # 假時間一次最多走這麼久就清查一次（正式是每秒；跳太大不像正常運作）
DATA = b"video-bytes"
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    clock = [real_dt.datetime(2027, 1, 1, tzinfo=real_dt.timezone.utc)]

    class Now(real_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]
    fake = types.SimpleNamespace(datetime=Now, timezone=real_dt.timezone, timedelta=real_dt.timedelta, date=real_dt.date)
    for mod in (dispatch, service, scheduler, registry_mod, manifest):
        monkeypatch.setattr(mod, "dt", fake)
    monkeypatch.setattr(models, "datetime", Now)
    monkeypatch.setenv("VH_NEXUS_ROOT", str(tmp_path))
    db = Database(":memory:")
    db.migrate()
    yield Bench(db, tmp_path, clock)
    db.close()


class Bench:
    def __init__(self, db, root, clock):
        self.clock, self.seq, self.ev_seq = clock, 0, 0
        self.repo = Repo(db)
        cfg = {"renew_before_days": 14, "supersede_overlap_hours": 24, "device_cert_days": 90}
        self.registry = registry_mod.DeviceRegistry(db, self.repo, None, ConnectionRegistry(), cfg)
        self.tasks = service.TaskService(db, self.repo)
        self.d = dispatch.Dispatcher(self.tasks, self.registry)
        self.d.incoming.dest_dir = lambda: str(root / "recv")
        self.d.incoming.free_bytes = lambda p: 1 << 40
        self.did = str(uuid.uuid4())
        with db.tx() as c:
            self.repo.insert_device(c, dict(device_id=self.did, name="n0", platform="windows", agent_version=NEXUS_VERSION,
                                            protocol_version=PROTOCOL_VERSION, status="ACTIVE", public_key_fingerprint="n0",
                                            created_at=models.utcnow()))

    def dev(self):
        return self.repo.get_device(self.did)

    def beat(self, *running):
        self.seq += 1
        body = {"resources": {"platform": "windows"}, "adapters": {"test.sleep": "1.0", "test.file": "1.0"}, "running": list(running)}
        self.registry.heartbeat(self.dev(), self.seq, NEXUS_VERSION, PROTOCOL_VERSION, "IDLE", body=body)

    def jump(self, seconds):
        """只撥時鐘，不清查"""
        self.clock[0] += real_dt.timedelta(seconds=seconds)

    def advance(self, seconds):
        while seconds > 0:
            self.jump(min(STEP, seconds))
            seconds -= STEP
            self.d.sweep()

    def skip(self, seconds):
        """很長一段時間：先直接跳過去清查一次，再照常走到超過開機寬限（不用一步一步走完，測試才快）"""
        self.jump(seconds)
        self.d.sweep()
        self.advance(dispatch.BOOT_GRACE_SECONDS + STEP)

    def offer(self, kind="test.sleep"):
        """派出去、節點拿到了、還沒 ACK。回傳 ACK 要送的內容"""
        params = {"seconds": 30} if kind == "test.sleep" else {"size_mb": 1, "return_to_master": True}
        self.beat()
        self.tid = self.tasks.create(kind, params)["task_id"]
        self.d.scheduler.run_once()
        m = self.d.inbox(self.dev(), 0)["messages"][0]
        self.aid = m["attempt_id"]
        return {"task_id": self.tid, "attempt_id": self.aid, "lease_id": m["lease_id"], "accept": True}

    def running(self, kind="test.sleep"):
        assert self.d.ack(self.dev(), self.offer(kind))["start"]
        self.event("RUNNING")

    def uploading(self):
        self.running("test.file")
        self.file = {"name": "a.mp4", "size": len(DATA), "sha256": SHA, "path": "/node/a.mp4"}
        assert self.event("UPLOADING", {"result": {"files": [self.file]}})["status"] == "UPLOADING"

    def event(self, etype, data=None):
        self.ev_seq += 1
        return self.d.event(self.dev(), self.tid, dict(event_id=str(uuid.uuid4()), attempt_id=self.aid, seq=self.ev_seq,
                                                        type=etype, data=data or {}))

    def upload_open(self):
        return self.d.upload_open(self.dev(), self.tid, {"attempt_id": self.aid, "file_index": 0})["upload_id"]

    @property
    def task(self):
        return self.tasks.get(self.tid)

    def limits(self):
        return json.loads(self.task["manifest_json"])["limits"]


def code_of(fn):
    with pytest.raises(NexusError) as e:
        fn()
    return e.value.code


# ---------- ACK ----------
def test_ack_with_another_lease_id_is_refused(bench):
    ack = bench.offer()
    assert code_of(lambda: bench.d.ack(bench.dev(), ack | {"lease_id": str(uuid.uuid4())})) == "LEASE_EXPIRED"
    assert bench.task["status"] == "DISPATCHED"
    assert bench.d.ack(bench.dev(), ack)["start"] is True                 # 對照：正確的 lease 會過


def test_ack_after_lease_expired_before_sweep_gets_to_it(bench):
    ack = bench.offer()
    bench.jump(dispatch.LEASE_SECONDS + 1)                                # 清查（每秒）還沒輪到，ACK 剛好先到
    assert bench.d.ack(bench.dev(), ack)["start"] is False
    assert bench.task["status"] == "QUEUED" and bench.task["attempt_count"] == 0


# ---------- 傳回 ----------
def test_success_is_refused_until_every_file_has_arrived(bench):
    bench.uploading()
    assert code_of(lambda: bench.event("SUCCEEDED", {"result": {"files": [bench.file]}})) == "UPLOAD_INCOMPLETE"
    assert bench.task["status"] == "UPLOADING"


def test_chunks_are_refused_once_the_task_is_no_longer_returning(bench):
    bench.uploading()
    uid = bench.upload_open()
    bench.tasks.cancel(bench.tid, "owner", "x")
    assert bench.task["status"] != "UPLOADING"
    send = lambda: bench.d.upload_chunk(bench.dev(), uid, 0, len(DATA), SHA, io.BytesIO(DATA))  # noqa: E731
    assert code_of(send) == "UPLOAD_NOT_ALLOWED"
    assert code_of(lambda: bench.d.upload_complete(bench.dev(), uid)) == "UPLOAD_NOT_ALLOWED"


def suspend_resume(bench):
    bench.registry.suspend(bench.did, "owner", "x")
    assert bench.task["status"] == "UNKNOWN"
    bench.registry.resume(bench.did, "owner", "x")


def lost_while_returning(bench, resume_hook=True):
    """傳回到一半被暫停再恢復。resume_hook=False：恢復時沒人接回（舊版留下來的、或通知那一下 Master 當掉）"""
    bench.uploading()
    if not resume_hook:
        bench.registry.on_device_change = lambda d, st: st != "ACTIVE" and bench.d.device_changed(d, st)
    suspend_resume(bench)


def test_resume_puts_the_returning_task_straight_back(bench):
    bench.uploading()
    uid = bench.upload_open()
    suspend_resume(bench)
    assert bench.task["status"] == "UPLOADING" and bench.task["error_code"] is None
    assert [a["status"] for a in bench.tasks.tr.attempts_of(bench.tid)] == ["RUNNING"]
    m = bench.d.inbox(bench.dev(), 0)["messages"]                        # 馬上提醒，不用等 60 秒
    assert [x["kind"] for x in m] == ["upload"] and bench.d.inbox(bench.dev(), 0)["messages"] == []
    assert bench.d.upload_chunk(bench.dev(), uid, 0, len(DATA), SHA, io.BytesIO(DATA)) == {"received": 0}


def test_report_arriving_before_the_resume_hook_is_not_thrown_away(bench):
    lost_while_returning(bench, resume_hook=False)
    uid = bench.d.incoming.of_task(bench.tid)[0]["upload_id"]
    assert bench.event("PROGRESS")["status"] == "UPLOADING"
    bench.d.upload_chunk(bench.dev(), uid, 0, len(DATA), SHA, io.BytesIO(DATA))
    bench.d.upload_complete(bench.dev(), uid)
    assert bench.event("SUCCEEDED", {"result": {"files": [bench.file]}})["status"] == "SUCCEEDED"


def test_cancel_before_suspend_is_not_turned_back_into_returning(bench):
    bench.uploading()
    bench.tasks.cancel(bench.tid, "owner", "x")
    suspend_resume(bench)
    assert bench.task["status"] == "UNKNOWN"
    assert bench.event("PROGRESS")["status"] == "CANCELLING"


def test_any_failure_with_the_file_on_the_node_can_be_returned_again(bench):
    bench.uploading()
    bench.registry.suspend(bench.did, "owner", "x")
    bench.tasks.mark_failed(bench.tid, "owner", "不等了")
    bench.registry.resume(bench.did, "owner", "x")
    bench.d.sweep()                                                      # 半成品清掉，收件紀錄還在
    assert bench.d.can_retry_return(bench.task)
    assert bench.d.retry_return(bench.tid)["status"] == "UPLOADING"
    assert [x["kind"] for x in bench.d.inbox(bench.dev(), 0)["messages"]] == ["upload"]
    assert bench.upload_open()


def test_a_revoked_node_cannot_be_asked_to_return_again(bench):
    """撤銷是終態：節點再也連不上來。讓人按了「重新傳回」只會停在「傳回中」到 24 小時逾時"""
    bench.uploading()
    bench.registry.suspend(bench.did, "owner", "x")
    bench.tasks.mark_failed(bench.tid, "owner", "不等了")
    bench.registry.resume(bench.did, "owner", "x")
    assert bench.d.can_retry_return(bench.task) and not bench.d.return_revoked(bench.task)
    bench.registry.revoke(bench.did, "owner", "x")
    assert not bench.d.can_retry_return(bench.task) and bench.d.return_revoked(bench.task)
    assert code_of(lambda: bench.d.retry_return(bench.tid)) == "INVALID_TRANSITION"
    assert bench.task["status"] == "FAILED"


def test_failure_before_any_file_cannot_be_returned(bench):
    bench.running("test.file")
    bench.event("FAILED", {"error_code": "INVALID_INPUT"})
    assert bench.task["status"] == "FAILED" and not bench.d.can_retry_return(bench.task)
    assert code_of(lambda: bench.d.retry_return(bench.tid)) == "INVALID_TRANSITION"


def two_idle_heartbeats(bench):
    """節點在線上，寬限過後連續兩次心跳都沒有這個任務"""
    bench.advance(dispatch.RECONCILE_GRACE_SECONDS + 5)
    bench.beat()
    bench.advance(10)
    bench.beat()
    bench.advance(2)


def test_unknown_task_with_file_on_node_goes_back_to_returning(bench):
    lost_while_returning(bench, resume_hook=False)
    assert bench.task["status"] == "UNKNOWN"
    two_idle_heartbeats(bench)
    assert bench.task["status"] == "UPLOADING" and bench.task["attempt_count"] == 1


def test_revoked_node_leaves_the_returning_task_for_the_user(bench):
    bench.uploading()
    bench.registry.revoke(bench.did, "owner", "x")
    bench.d.sweep()
    assert bench.task["status"] == "UNKNOWN" and bench.task["attempt_count"] == 1


def test_file_on_node_is_never_downloaded_again_automatically(bench):
    lost_while_returning(bench, resume_hook=False)
    bench.event("PROGRESS")                                              # 節點回來繼續回報 → 離開「狀態不明」
    assert bench.task["status"] != "UNKNOWN"
    two_idle_heartbeats(bench)
    # 仍在傳回，或判失敗讓人按「重新傳回」都可以；就是不能自動排回去重抓一次
    assert bench.task["status"] in ("FAILED", "UPLOADING") and bench.task["attempt_count"] == 1


def test_upload_that_keeps_moving_is_not_abandoned(bench):
    bench.uploading()
    for _ in range(dispatch.UPLOAD_EXPIRY_SECONDS // 1800 + 4):          # 超過期限兩小時，但每半小時都有動靜
        bench.skip(1800)
        bench.upload_open()
    assert bench.task["status"] == "UPLOADING"
    bench.skip(dispatch.UPLOAD_EXPIRY_SECONDS)                           # 對照：真的沒動靜就放棄
    assert bench.task["status"] == "FAILED" and bench.task["error_code"] == "TRANSFER_EXPIRED"


# ---------- 逾時 ----------
def test_timeout_leaves_grace_for_the_node_to_stop_itself(bench):
    bench.running()
    limit, grace = bench.limits()["max_runtime_seconds"], dispatch.TIMEOUT_GRACE_SECONDS
    bench.advance(limit + 2)                                             # 剛過上限一點點：節點自己的逾時回報還在路上
    assert bench.task["status"] == "RUNNING"
    bench.advance(grace + 2)
    assert bench.task["status"] == "FAILED" and bench.task["error_code"] == "TIMED_OUT"


# ---------- Master 自己驗證結果 ----------
def video_task():
    m = manifest.build("video.download", {"url": "https://www.xvideos.com/video.abc/x"})
    return {"type": "video.download", "manifest_json": json.dumps(m)}, m["limits"]["max_output_bytes"]


def check(**change):
    task, _ = video_task()
    f = {"name": "a.mp4", "size": 5, "sha256": "a" * 64, "path": "/node/a.mp4"}
    return dispatch.Dispatcher.verify(task, {"files": [f | change]})[0]


def test_normal_result_is_accepted():
    assert check() and check(size=video_task()[1])


@pytest.mark.parametrize("name", ["..\\..\\evil.exe", "../evil.exe", "a/b.mp4", "a:b"])
def test_result_name_cannot_carry_a_path(name):
    assert not check(name=name)


def test_result_bigger_than_the_task_allows_is_refused():
    assert not check(size=video_task()[1] + 1)


@pytest.mark.parametrize("sha", ["../../x", "A" * 64, "a" * 63, "a" * 65, "g" * 64])
def test_result_hash_must_be_sha256_hex(sha):
    assert not check(sha256=sha)
