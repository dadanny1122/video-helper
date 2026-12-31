"""排隊超過 500 個：後面能做的要排得到、過期要清得到；「沒選到」的決策紀錄每個任務只留一筆"""
import pytest

from nexus.core.models import utcnow
from nexus.storage.db import Database
from nexus.storage.repo import Repo
from nexus.tasks import scheduler as scheduler_mod
from nexus.tasks.dispatch import Dispatcher
from nexus.tasks.scheduler import Scheduler
from nexus.tasks.service import TaskService

RES = {"cpu_count": 8, "cpu_load": 0.2, "memory_available_mb": 8000, "disk_free_mb": 50000, "platform": "windows"}
PAST = "2000-01-01T00:00:00Z"


@pytest.fixture
def env(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    db.migrate()
    repo = Repo(db)
    svc = TaskService(db, repo)
    yield svc, repo, Scheduler(svc, repo)
    db.close()


def add_device(svc, repo, did="a", slots=1):
    with svc.db.tx() as c:
        repo.insert_device(c, dict(device_id=did, name=f"pc-{did}", platform="windows", agent_version="0.2.0",
                                   protocol_version="1.1", status="ACTIVE", public_key_fingerprint="fp-" + did,
                                   created_at=utcnow(), connection_state="CONNECTED", last_seen_at=utcnow()))
    capabilities(svc, did, slots)


def capabilities(svc, did="a", slots=1, memory=8000):
    svc.tr.upsert_capabilities(did, {**RES, "memory_available_mb": memory}, {"test.echo": "1.0"}, slots, True)


def add(svc, n=1, **kw):
    return [svc.create("test.echo", {"text": "x"}, **kw)["task_id"] for _ in range(n)]


def sql(svc, q, *args):
    with svc.db.tx() as c:
        return c.execute(q, args).fetchall()


@pytest.mark.parametrize("blocked", [500, 2000])
def test_runnable_task_behind_blocked_ones_is_scheduled(env, blocked):
    svc, repo, sch = env
    add_device(svc, repo)
    add(svc, blocked, min_memory_mb=64000)
    good, = add(svc)
    sch.run_once()
    assert svc.get(good)["status"] == "SCHEDULED"


def test_tasks_waiting_for_retry_take_no_place(env):
    svc, repo, sch = env
    add_device(svc, repo)
    add(svc, 500)
    sql(svc, "UPDATE tasks SET attempt_count=1, retry_at='2099-01-01T00:00:00Z'")
    good, = add(svc)
    assert sch.run_once() == [(good, "a")]


def test_priority_then_age_across_batches(env, monkeypatch):
    monkeypatch.setattr(scheduler_mod, "QUEUE_BATCH", 3)
    svc, repo, sch = env
    add_device(svc, repo, slots=3)
    add(svc, 4, min_memory_mb=64000, priority=5)                  # 排最前面、但沒節點能做
    low, = add(svc, priority=-1)
    older, newer = add(svc), add(svc)
    high, = add(svc, priority=3)
    assert [t for t, d in sch.run_once() if d] == [high, older[0], newer[0]]
    assert svc.get(low)["status"] == "QUEUED"


def test_stops_looking_once_every_node_is_full(env, monkeypatch):
    monkeypatch.setattr(scheduler_mod, "QUEUE_BATCH", 3)
    svc, repo, sch = env
    add_device(svc, repo)
    ids = add(svc, 10)
    assert [t for t, _ in sch.run_once()] == ids[:3]              # 第一批照舊全部看完（畫面要有原因），後面不看


def test_only_latest_unchosen_decision_is_kept(env):
    svc, repo, sch = env
    add_device(svc, repo)
    t, = add(svc, min_memory_mb=64000)
    for i in range(6):
        capabilities(svc, slots=1, memory=8000 if i % 2 else 100000000)
        capabilities(svc, slots=1, memory=100 + i)
        sql(svc, "UPDATE devices SET connection_state=?", "CONNECTED" if i % 2 else "STALE")
        sch.run_once()
    ds = svc.tr.decisions_of(t)
    assert len(ds) == 1 and ds[0]["chosen_device_id"] is None
    assert "not_connected" not in ds[0]["candidates"][0]["reasons"]          # 是最後那一次的
    sql(svc, "UPDATE devices SET connection_state='CONNECTED'")
    capabilities(svc, memory=100000)
    sch.run_once()
    assert [d["chosen_device_id"] for d in svc.tr.decisions_of(t)].count("a") == 1
    # 重做時又排不到：選到過的紀錄照舊保留，沒選到的還是只有一筆
    sql(svc, "UPDATE tasks SET status='QUEUED', assigned_device_id=NULL")
    capabilities(svc, memory=100)
    sch.run_once()
    assert sorted(d["chosen_device_id"] or "" for d in svc.tr.decisions_of(t)) == ["", "a"]


# ---------- 清查也不能只看前面 500 個 ----------
class _Reg:
    def __init__(self, repo):
        self.repo, self.beats = repo, {}


def test_sweep_cancels_expired_task_behind_500(env):
    svc, repo, _ = env
    add(svc, 500)
    late, = add(svc)
    sql(svc, "UPDATE tasks SET expires_at=?, manifest_json=json_set(manifest_json,'$.expires_at',?) WHERE task_id=?",
        PAST, PAST, late)
    Dispatcher(svc, _Reg(repo)).sweep()
    assert (svc.get(late)["status"], svc.get(late)["error_code"]) == ("CANCELLED", "QUEUE_EXPIRED")


def test_sweep_expires_upload_behind_500(env):
    svc, repo, _ = env
    add(svc, 501)
    sql(svc, "UPDATE tasks SET status='UPLOADING', updated_at=?", PAST)
    Dispatcher(svc, _Reg(repo)).sweep()
    assert sql(svc, "SELECT count(*) FROM tasks WHERE status='UPLOADING'")[0][0] == 0
