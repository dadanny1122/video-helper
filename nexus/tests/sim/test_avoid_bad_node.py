"""
排程避開有問題的節點（虛擬時間；真的 Registry／TaskService／Scheduler／Dispatcher）：
  ・拒收、沒來拿、沒確認 → 這個任務暫時避開那台（30 秒起、每次加倍、最多 10 分鐘）；只有「不支援這種任務」永久避開
  ・失敗過的任務有別台就換台；磁碟滿、沙箱壞有別台才重試
  ・同一台連續失敗 3 次 → 暫停派給它 5 分鐘
"""
import contextlib

import pytest

from nexus import NEXUS_VERSION, PROTOCOL_VERSION
from nexus.tests.sim import world as W
from nexus.tests.sim.world import DONE_VALUES, T0, Node, Sleep, World, virtual


@contextlib.contextmanager
def world(seed=3):
    w = World(seed)
    try:
        with virtual(w):
            w.open_db()
            w.master_boot()
            yield w
    finally:
        w.close()


def manual_node(w):
    """不跑模擬節點的迴圈：心跳、拿任務、ACK 都由測試送"""
    n = w.add_node()
    n.die()
    n.seq = 0
    return n


def beat(w, n, accepting=True):
    n.seq += 1
    body = {"resources": {"platform": "windows"}, "adapters": {"test.sleep": "1.0"}, "accepting": accepting, "running": []}
    w.registry.heartbeat(w.repo.get_device(n.device_id), n.seq, NEXUS_VERSION, PROTOCOL_VERSION, "IDLE", body=body)


def live(w, seconds, *nodes):
    """時間往前走，節點照樣每 5 秒送心跳"""
    end = w.now + seconds
    while w.now < end:
        for n in nodes:
            beat(w, n)
        w.run_until(min(end, w.now + 5))


def offers(w, n):
    return [m for m in w.dispatcher.inbox(w.repo.get_device(n.device_id), 0)["messages"] if m["kind"] == "task"]


def reply(w, n, m, accept, reason=""):
    body = {k: m[k] for k in ("task_id", "attempt_id", "lease_id")} | {"accept": accept, "reason": reason}
    return w.dispatcher.ack(w.repo.get_device(n.device_id), body)


def next_offer(w, n, limit=700):
    """節點一直在線上、一直來拿：回傳（下一次派給它要等幾秒, 訊息）"""
    start = w.now
    while w.now - start < limit:
        live(w, 1, n)
        got = offers(w, n)
        if got:
            return w.now - start, got[0]
    return None, None


def reasons(w, tid, n):
    last = w.tasks.tr.decisions_of(tid)[-1]
    return next(c["reasons"] for c in last["candidates"] if c["device_id"] == n.device_id)


def test_declined_task_comes_back_after_accepting_again():
    with world() as w:
        n = manual_node(w)
        beat(w, n)
        tid = w.add_task()
        live(w, 2, n)
        reply(w, n, offers(w, n)[0], False, "NOT_ACCEPTING")
        live(w, 10, n)
        assert offers(w, n) == []                                   # 剛拒收：先避開
        assert "avoid" in reasons(w, tid, n)
        waited, _ = next_offer(w, n)
        assert waited is not None and waited + 10 <= 60


def test_waits_double_up_to_ten_minutes():
    with world() as w:
        n = manual_node(w)
        beat(w, n)
        w.add_task()
        _, m = next_offer(w, n)
        waits = []
        for _ in range(7):
            reply(w, n, m, False, "FULL")
            waited, m = next_offer(w, n)
            waits.append(waited)
        for got, want in zip(waits, (30, 60, 120, 240, 480, 600, 600), strict=True):
            assert want <= got <= want + 3, waits


def test_unsupported_stays_excluded():
    with world() as w:
        n = manual_node(w)
        beat(w, n)
        tid = w.add_task()
        _, m = next_offer(w, n)
        reply(w, n, m, False, "ADAPTER_UNSUPPORTED")
        assert next_offer(w, n)[0] is None
        assert "declined" in reasons(w, tid, n)


@pytest.mark.parametrize("fetch", [False, True], ids=["沒來拿", "沒確認"])
def test_silent_node_is_skipped_for_a_while(fetch):
    with world() as w:
        a, b = sorted((manual_node(w), manual_node(w)), key=lambda n: n.device_id)       # 同分 → 先選 a
        beat(w, a)
        beat(w, b)
        tid = w.add_task()
        live(w, 2, a, b)
        if fetch:
            assert offers(w, a)
        live(w, 35, a, b)
        assert w.tasks.get(tid)["assigned_device_id"] == b.device_id


class Bad(Node):
    """收下任務 3 秒後一律回報失敗；別的節點照常做"""
    code = "NETWORK"

    def run(self, tid, e, mf):
        yield from self.send(tid, e, "PREPARING")
        yield from self.send(tid, e, "RUNNING")
        yield Sleep(3)
        e["ended"] = True
        yield from self.send(tid, e, "FAILED", {"error_code": self.code, "message": "這台有問題"})
        self.running.pop(tid, None)


def bad_node(w, monkeypatch, code):
    with monkeypatch.context() as m:
        m.setattr(W, "Node", Bad)
        n = w.add_node()
    n.code = code
    return n


def videos(w, count):
    ids = []
    for _ in range(count):
        params = {"url": "https://www.xvideos.com/video.abc/x", "return_to_master": True}     # 模擬節點做完一定傳回
        t = w.tasks.create("video.download", params)
        w.plan[t["task_id"]] = dict(seconds=300, fail=0.0, progress_every=1000, max=t["max_attempts"])
        ids.append(t["task_id"])
    return ids


@pytest.mark.parametrize("code", ["NETWORK", "DISK_FULL", "SANDBOX_UNAVAILABLE"])
def test_one_bad_node_does_not_sink_the_batch(monkeypatch, code):
    with world() as w:
        w.add_node()
        bad_node(w, monkeypatch, code)
        w.run_until(T0 + 5)
        ids = videos(w, 12)
        w.run_until(T0 + 3 * 3600, lambda: all(w.seen_t.get(i) in DONE_VALUES for i in ids))
        assert [w.seen_t[i] for i in ids].count("SUCCEEDED") >= 10
        assert all(w.tasks.get(i)["attempt_count"] <= w.tasks.get(i)["max_attempts"] for i in ids)


@pytest.mark.parametrize("code", ["DISK_FULL", "SANDBOX_UNAVAILABLE"])
def test_no_other_node_means_no_retry(monkeypatch, code):
    with world() as w:
        bad_node(w, monkeypatch, code)
        w.run_until(T0 + 5)
        tid, = videos(w, 1)
        w.run_until(T0 + 600)
        t = w.tasks.get(tid)
        assert (t["status"], t["error_code"], t["attempt_count"]) == ("FAILED", code, 1)


def test_three_failures_in_a_row_pause_the_node(monkeypatch):
    with world() as w:
        n = bad_node(w, monkeypatch, "ADAPTER_ERROR")
        w.run_until(T0 + 5)
        for _ in range(3):
            tid = w.add_task(max_attempts=1)
            w.run_until(w.now + 30, lambda i=tid: w.seen_t.get(i) == "FAILED")
        fourth = w.add_task(max_attempts=1)
        w.run_until(w.now + 280)
        assert w.seen_t[fourth] == "QUEUED" and reasons(w, fourth, n) == ["paused"]
        w.run_until(w.now + 60)
        assert w.seen_t[fourth] == "FAILED"                          # 5 分鐘到了就再給它，不會永久卡住
        fifth = w.add_task(max_attempts=1)
        w.run_until(w.now + 60)
        assert w.seen_t[fifth] == "QUEUED"                           # 又失敗 → 再停 5 分鐘


@pytest.mark.parametrize("code", ["NOT_FOUND", "SITE_REFUSED", "INVALID_INPUT"])
def test_failures_caused_by_the_task_do_not_pause(monkeypatch, code):
    with world() as w:
        bad_node(w, monkeypatch, code)
        w.run_until(T0 + 5)
        for _ in range(5):
            tid = w.add_task(max_attempts=1)
            w.run_until(w.now + 30, lambda i=tid: w.seen_t.get(i) == "FAILED")
            assert w.seen_t[tid] == "FAILED"
