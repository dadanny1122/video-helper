"""
任務不要被時間錯殺（虛擬時間，world.py）：
  ・排隊期限 24 小時（瀏覽器交的、貼網址的一樣）；開始過的任務重試時不看排隊期限
  ・主機電腦睡眠再醒來 → 當成剛開機，先等節點補送，不直接判逾時
  ・真的超過執行上限的任務還是會逾時
"""
import collections
import contextlib
import types

import pytest

from nexus.tasks import dispatch, manifest
from nexus.tests.sim.world import DONE_VALUES, T0, World, sleep_while_finishing, virtual
from nexus.worker.executor import Executor

PAGE = "https://www.xvideos.com/video.abc/x"
MEDIA = "https://video-cdn.xvideos-cdn.com/a/b.mp4"


def video(w, seconds, media=True, **opts):
    """參數跟瀏覽器「交給節點」一樣（media=False＝電腦版新增任務貼網址）"""
    params = {"url": PAGE, "return_to_master": True, **({"media_url": MEDIA} if media else {})}
    t = w.tasks.create("video.download", params, actor="browser", **opts)
    assert t["status"] == "QUEUED", t["error_message"]
    w.plan[t["task_id"]] = dict(seconds=seconds, fail=0, progress_every=60, max=t["max_attempts"])
    return t["task_id"]


@contextlib.contextmanager
def world(seed=1):
    w = World(seed)
    try:
        with virtual(w):
            w.open_db()
            w.master_boot()
            yield w
    finally:
        w.close()


@pytest.mark.parametrize("media", [True, False], ids=["瀏覽器交", "貼網址"])
def test_ten_videos_on_one_node_all_succeed(media):
    with world() as w:
        w.add_node()
        ids = [video(w, 12 * 60, media) for _ in range(10)]
        w.run_until(T0 + 6 * 3600, lambda: all(w.seen_t.get(i) in DONE_VALUES for i in ids))
        got = collections.Counter(w.tasks.get(i)["error_code"] or w.tasks.get(i)["status"] for i in ids)
        assert got == {"SUCCEEDED": 10}


@pytest.mark.parametrize("minute", [61, 100])
def test_node_killed_after_an_hour_is_still_retried(minute):
    with world(2) as w:
        n = w.add_node()
        t = video(w, 7000, False, max_attempts=3)
        w.run_until(T0 + 5)
        w.run_until(T0 + minute * 60)
        assert w.seen_t[t] == "RUNNING"
        n.die()
        w.at(5, n.boot)
        w.run_until(w.now + 200)
        x = w.tasks.get(t)
        assert (x["status"], x["attempt_count"]) == ("RUNNING", 2), x["error_message"]


def test_queued_time_limit_is_a_day_and_only_for_never_started(monkeypatch):
    for params in ({"url": PAGE}, {"url": PAGE, "media_url": MEDIA}):
        m = manifest.build("video.download", params)
        assert (manifest.parse_utc(m["expires_at"]) - manifest.parse_utc(m["created_at"])).total_seconds() == pytest.approx(86400, abs=2)
    with world() as w:                                            # 沒有節點
        never, started = video(w, 60), video(w, 60)
        with w.db.tx() as c:
            c.execute("UPDATE tasks SET attempt_count=1 WHERE task_id=?", (started,))
        monkeypatch.setattr(dispatch.manifest, "expired", lambda m: True)
        with w.db.tx() as c:                                      # 清查先用 expires_at 欄位挑
            c.execute("UPDATE tasks SET expires_at='2000-01-01T00:00:00Z'")
        w.dispatcher.sweep()
        assert (w.tasks.get(never)["status"], w.tasks.get(never)["error_code"]) == ("CANCELLED", "QUEUE_EXPIRED")
        assert w.tasks.get(started)["status"] == "QUEUED"


@pytest.mark.parametrize("down,limit", [(1800, 1200), (3 * 3600, 7200), (8 * 3600, 7200)], ids=["0.5h", "3h", "8h"])
def test_master_sleep_keeps_finished_work(down, limit):
    got = collections.Counter(sleep_while_finishing(seed, down, limit) for seed in range(20))
    assert got == {("SUCCEEDED", None, 1): 20}


@pytest.mark.parametrize("sleep", [0, 100], ids=["沒睡", "睡一下"])
def test_real_overrun_still_times_out(sleep):
    """Master 收不到節點的回報（心跳正常）→ 只能靠 Master 自己判逾時；睡醒只是晚 2 分鐘，保護還在
    （睡很久的話節點會先被判離線 →「狀態不明」，跟 Master 重開一樣，是原本的行為，這裡不測）"""
    with world(3) as w:
        w.add_node()
        t = w.add_task("test.sleep", seconds=600, progress_every=1000, max_runtime_seconds=100)
        w.run_until(T0 + 60, lambda: t in w.execs)
        started = w.now
        w.sick_until = float("inf")
        if sleep:
            w.run_until(w.now + 20)
            w.master_sleep(sleep)
            w.run_until(w.now + sleep + 1)
            woke = w.now
            w.run_until(woke + 100)
            assert w.tasks.get(t)["status"] == "RUNNING"          # 剛醒：先給節點補送的時間
            w.run_until(woke + 150)
        else:
            w.run_until(started + 90)
            assert w.tasks.get(t)["status"] == "RUNNING"
            w.run_until(started + 130)
        assert (w.tasks.get(t)["status"], w.tasks.get(t)["error_code"]) == ("FAILED", "TIMED_OUT")


def test_node_accepts_a_retry_after_the_queue_deadline(tmp_path):
    """節點和 Master 要一致：排隊期限只有 Master 看（只管沒開始過的），節點不能把重試的任務當過期拒收"""
    cfg = types.SimpleNamespace(path=str(tmp_path / "node.json"), get=lambda k, d=None: d)
    agent = types.SimpleNamespace(cfg=cfg, probe=types.SimpleNamespace(snapshot=lambda: {}))
    m = manifest.build("test.echo", {"text": "重試"}, ttl_seconds=-60)
    assert manifest.expired(m)
    offer = {"task_id": m["task_id"], "manifest": m, "manifest_sha256": manifest.sha256(m)}
    assert Executor(agent, versions={"test.echo": "1.0"}).check(offer) == ""


def test_started_task_is_retried_after_the_queue_deadline():
    """開始過的任務：過了排隊期限節點才當掉 → 一樣重做（Master 的重試和清查都不能拿期限擋它；節點那邊看上一個測試）"""
    with world(4) as w:
        n = w.add_node()
        t = video(w, 3000, False, max_attempts=3, ttl_seconds=600)
        w.run_until(T0 + 1200)
        assert w.seen_t[t] == "RUNNING"
        n.die()
        w.at(5, n.boot)
        w.run_until(w.now + 300)
        x = w.tasks.get(t)
        assert (x["status"], x["attempt_count"]) == ("RUNNING", 2), (x["status"], x["error_message"])
