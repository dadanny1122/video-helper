"""
M1 自動核對＋回報不遺失（docs/nexus/12）：真的 Master（TLS、SQLite）＋真的節點程序
  ・節點被強制關掉又回來 → 自動重派並成功（原本卡到執行上限，影片是 2 小時）
  ・ACK 的回覆弄丟 → 不會永遠停在「節點已接受」
  ・做完時 Master 剛好關著 30 秒 → 結果補送成功，而且只執行一次
測試把寬限縮短（正式 45 秒），心跳 1 秒一次（正式 10 秒）；正式的數字由 nexus/tests/sim 用虛擬時間量。
"""
import json
import os
import subprocess
import sys
import time

import pytest

from nexus.core.errors import NexusError
from nexus.tasks import dispatch
from nexus.tests.integration.conftest import Master

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def wait_for(pred, timeout=20):
    t = time.time()
    while time.time() - t < timeout:
        if pred():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def m(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "RECONCILE_GRACE_SECONDS", 4, raising=False)
    monkeypatch.setattr(dispatch, "UPLOAD_NUDGE_SECONDS", 1)
    mm = Master(tmp_path / "m", auto_dispatch=True, tick=0.2)
    yield mm
    mm.stop()


class Node:
    """另一個程序裡的節點；kill() 是強制關掉（Windows＝TerminateProcess，其他＝SIGKILL），不會有任何收尾"""

    def __init__(self, m, root, name):
        self.m, self.root, self.name, self.p = m, str(root), name, None
        os.makedirs(self.root, exist_ok=True)
        self.start(m.registry.pair.new())
        assert wait_for(lambda: self.dev("PENDING"), 40)
        self.device_id = self.dev("PENDING")["device_id"]
        m.registry.approve(self.device_id, "owner", "ok")
        assert wait_for(lambda: m.registry.tr.capabilities(self.device_id), 30)

    def dev(self, status):
        return next((d for d in self.m.repo.list_devices() if d["name"] == self.name and d["status"] == status), None)

    def start(self, code="-"):
        self.p = subprocess.Popen([sys.executable, "-m", "nexus.tests.integration.worker_proc", self.root, self.m.url, code, self.name],
                                  cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def kill(self):
        self.p.kill()
        self.p.wait(10)

    def runs(self, task_id):
        try:
            with open(os.path.join(self.root, "runs.log"), encoding="utf-8") as f:
                return sum(1 for x in f if x.startswith(task_id))
        except FileNotFoundError:
            return 0


@pytest.fixture
def nodes(m, tmp_path):
    made = []

    def make(name):
        n = Node(m, tmp_path / name, name)
        made.append(n)
        return n
    yield make
    for n in made:
        if n.p.poll() is None:
            n.kill()


def st(m, tid):
    return m.tasks.get(tid)["status"]


def master_down(m, seconds):
    """關掉 Master（丟掉所有記憶體）→ 等幾秒 → 同一個埠、同一個資料庫再開"""
    m.dispatcher.stop()
    m.server.stop()
    m.db.close()
    time.sleep(seconds)
    m.open()


def test_killed_node_comes_back_and_task_is_redone(m, nodes):
    n = nodes("pc-kill")
    hold = os.path.join(n.root, "hold")
    open(hold, "w").close()                                          # 第一次執行停在原地，保證關掉的時候它正在做
    t = m.tasks.create("test.sleep", {"seconds": 4})
    # 兩個條件都要等：Master 記成執行中、節點也真的開始做了（Master 比節點早知道，慢機器上中間有空檔）
    assert wait_for(lambda: st(m, t["task_id"]) == "RUNNING" and n.runs(t["task_id"]) == 1, 90), m.tasks.get(t["task_id"])
    n.kill()
    os.remove(hold)
    n.start()
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 90), m.tasks.get(t["task_id"])
    d = m.tasks.detail(t["task_id"])
    assert [a["status"] for a in d["attempts"]] == ["LOST", "SUCCEEDED"] and n.runs(t["task_id"]) == 2
    assert d["attempts"][0]["error_code"] == "NODE_LOST_TASK"
    assert "NODE_LOST_TASK" in json.dumps([x["details_json"] for x in d["audit"]])      # 稽核看得出為什麼重派


def test_lost_ack_reply_does_not_stick(m, nodes):
    n = nodes("pc-ack")
    real, lost = m.dispatcher.ack, []

    def ack(dev, body):
        r = real(dev, body)
        if r.get("start") and not lost:
            lost.append(body["attempt_id"])
            raise NexusError("INTERNAL_ERROR")                       # Master 已經記成「接受」，節點卻沒收到 start
        return r
    m.dispatcher.ack = ack
    t = m.tasks.create("test.echo", {"text": "x"})
    assert wait_for(lambda: lost)
    assert st(m, t["task_id"]) == "ACCEPTED" and n.runs(t["task_id"]) == 0
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 40), m.tasks.get(t["task_id"])
    assert n.runs(t["task_id"]) == 1


def last_progress_in(m, tid):
    """最後一次進度也收到了 → 接下來要送的就是「完成」（進度送不出去也會重試十幾秒，會把時間拖長、測不到重點）"""
    return any(json.loads(e["data_json"]).get("progress", 0) > 0.6 for e in m.tasks.tr.events_of(tid))


def test_finished_while_master_is_down_30s(m, nodes):
    """節點的重試參數沒有縮短：直接送約 13 秒放棄 → 存著的回報由補送接手"""
    n = nodes("pc-down")
    t = m.tasks.create("test.sleep", {"seconds": 3})
    assert wait_for(lambda: last_progress_in(m, t["task_id"]))
    master_down(m, 30)
    assert n.runs(t["task_id"]) == 1
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 60), m.tasks.get(t["task_id"])
    assert n.runs(t["task_id"]) == 1 and m.tasks.get(t["task_id"])["attempt_count"] == 1


def test_finished_then_killed_while_master_is_down(m, nodes, tmp_path):
    """做完、Master 關著、節點也被強制關掉：重開後照樣補送，而且接得上傳回"""
    m.dispatcher.incoming.dest_dir = lambda: str(tmp_path / "recv")
    n = nodes("pc-both")
    t = m.tasks.create("test.file", {"size_mb": 1, "return_to_master": True})
    t2 = m.tasks.create("test.sleep", {"seconds": 3})
    assert wait_for(lambda: last_progress_in(m, t2["task_id"]), 40)      # 第一個傳完、第二個快跑完
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 20)
    m.dispatcher.stop()
    m.server.stop()
    m.db.close()
    box = os.path.join(n.root, "worker", "outbox.json")
    assert wait_for(lambda: os.path.isfile(box) and t2["task_id"] in open(box, encoding="utf-8").read(), 15)
    n.kill()
    n.start()
    time.sleep(1)
    m.open()
    assert wait_for(lambda: st(m, t2["task_id"]) == "SUCCEEDED", 60), m.tasks.get(t2["task_id"])
    assert n.runs(t2["task_id"]) == 1
    assert wait_for(lambda: t2["task_id"] not in open(box, encoding="utf-8").read(), 10)


@pytest.fixture
def agent(m, tmp_path):
    """同一個程序裡的節點（可以直接看它的狀態）"""
    from nexus.core.config import Config
    from nexus.worker.agent import WorkerAgent
    from nexus.worker.credstore import CredStore
    os.environ["VH_NEXUS_ROOT"] = str(tmp_path / "pc-in")
    c = Config("worker")
    c["download_dir"] = str(tmp_path / "pc-in" / "dl")
    a = WorkerAgent(c, CredStore(str(tmp_path / "pc-in" / "identity")), heartbeat_seconds=1, poll_seconds=0.3)
    a.executor.poll_wait = 1
    a.start()
    a.pair(m.url, m.registry.pair.new(), "pc-in")
    m.registry.approve(a.store.state["device_id"], "owner", "ok")
    assert wait_for(lambda: m.registry.tr.capabilities(a.store.state["device_id"]))
    yield a
    a.stop(disconnect=False)


def test_waiting_report_is_listed_but_does_not_take_a_slot(m, agent, tmp_path):
    """Master 收回報一直出錯：任務留在心跳裡（不會被判定不見），但照樣接下一個；好了以後補送，傳回也接得上"""
    m.dispatcher.incoming.dest_dir = lambda: str(tmp_path / "recv")
    real, broken = m.dispatcher.event, [True]

    def event(dev, task_id, body):
        if broken[0] and body["type"] == "UPLOADING":
            raise NexusError("INTERNAL_ERROR")
        return real(dev, task_id, body)
    m.dispatcher.event = event
    t = m.tasks.create("test.file", {"size_mb": 1, "return_to_master": True})
    did = agent.store.state["device_id"]
    assert wait_for(lambda: agent.executor.outbox.task_ids() == [t["task_id"]] and not agent.executor.running_ids(), 40)
    assert wait_for(lambda: m.registry.last_running.get(did) == [t["task_id"]])
    t2 = m.tasks.create("test.echo", {"text": "插隊"})
    assert agent.executor.check({**m.dispatcher._offer_msg(t2, dict(attempt_id="a", lease_id="l", lease_expires_at=""))}) == ""
    time.sleep(6)                                                    # 比寬限（4 秒）＋兩次心跳久
    assert st(m, t["task_id"]) == "RUNNING"
    broken[0] = False
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 90), m.tasks.get(t["task_id"])
    assert m.tasks.get(t["task_id"])["attempt_count"] == 1 and json.loads(m.tasks.get(t["task_id"])["result_json"])["returned"]
    assert wait_for(lambda: st(m, t2["task_id"]) == "SUCCEEDED", 30)


def test_pairing_again_drops_reports_of_the_old_identity(m, agent):
    box = agent.executor.outbox
    old = agent.store.state["device_id"]
    ev = {"event_id": "e", "task_id": "t", "attempt_id": "a", "seq": 1, "type": "SUCCEEDED", "data": {}}
    agent.executor._stop.set()                                       # 先不要補送
    assert box.add(old, ev)
    agent.pair(m.url, m.registry.pair.new(), "pc-in")
    assert box.task_ids() == [] and agent.store.state["device_id"] != old
    assert not box.add(old, ev) and "SUCCEEDED" not in open(box.path, encoding="utf-8").read()


def test_master_down_does_not_slow_the_running_task(m, agent):
    """
    進度只是給人看的：Master 關著時，不能每報一次進度就卡十幾秒。
    原本每次進度都重試 5 次（約 13 秒）；影片最多報 20 次，會拖到超過執行上限，好好的任務變成 TIMED_OUT。
    """
    t = m.tasks.create("test.sleep", {"seconds": 10})                 # 自己要 10 秒，每秒報一次進度
    assert wait_for(lambda: st(m, t["task_id"]) == "RUNNING", 30)
    t0 = time.monotonic()
    m.dispatcher.stop()
    m.server.stop()
    m.db.close()
    try:
        assert wait_for(lambda: agent.executor.outbox.task_ids() == [t["task_id"]], 200), "結果一直沒做出來"
        took = time.monotonic() - t0
    finally:
        m.open()
    print("took", round(took, 1))
    assert took < 14, f"10 秒的工作花了 {took:.0f} 秒"
    assert wait_for(lambda: st(m, t["task_id"]) == "SUCCEEDED", 60)    # 結果照樣補送、只做一次
    assert m.tasks.get(t["task_id"])["attempt_count"] == 1
