"""
Nexus 故障模擬器（M1，docs/nexus/12）：虛擬時間＋固定亂數，幾秒鐘跑完「好幾台節點、幾十分鐘、各種故障」。

真的（跟正式版同一份程式）：Database（SQLite）、DeviceRegistry、TaskService、Scheduler、Dispatcher、Incoming、Outbox、
  節點的 Executor（拿任務、ACK、回報、補送）和 Uploader（傳回）——跑在虛擬時間的執行緒上（vthreads.py）。
模擬的：網路、時間、連線（沒有 TLS、憑證、配對——那些由 nexus/tests/integration 用真的程序測）、心跳迴圈、
  任務本身做的事（睡幾秒、寫一個小檔案）。
  舊版節點（沒有 outbox，手上沒有那一版的程式）另外用一步一步的 generator 假裝（class Node）。

故障：請求弄丟、回覆弄丟、重送、延遲、卡住很久才到、節點被強制關掉／正常關閉／重開（記憶體清空、硬碟留著）、斷網、
  Master 重開、主機睡眠（記憶體都在、時間跳過去）、離線超過 5 分鐘、使用者取消、舊版節點、節點更新版本、Master 有一陣子處理回報都出錯、
  傳回到一半暫停節點再恢復、
  上一次開機的程序凍住很久才醒來把舊結果送出去（虛擬機暫停之類）。
每一步都檢查規則（_check、exec_start、check_report_delay＝回報不可以拖慢任務），
故障停止後要在有限時間內全部結束（settle）。違反就丟 Violation，裡面有種子和最後幾步。

同一個種子結果完全一樣。單獨重跑（印出全部步驟）：
  python -m nexus.tests.sim.world --seed 123 --trace
  python -m nexus.tests.sim.world --seeds 0:2000 --jobs 2
  python -m nexus.tests.sim.world --recovery 400       ← 節點被強制關掉又回來，任務多久離開「執行中」
"""
import contextlib
import datetime as dt
import hashlib
import heapq
import io
import logging
import os
import random
import shutil
import struct
import tempfile
import threading
import types
import uuid

from nexus import NEXUS_VERSION, PROTOCOL_VERSION
from nexus.core import models
from nexus.core.errors import NexusError
from nexus.master import registry as registry_mod
from nexus.master.connections import ConnectionRegistry
from nexus.storage.db import Database
from nexus.storage.repo import Repo
from nexus.tasks import adapters, dispatch, manifest, scheduler, service
from nexus.tasks.states import DONE
from nexus.tests.sim import vthreads
from nexus.worker import executor as executor_mod
from nexus.worker import outbox as outbox_mod
from nexus.worker import uploader as uploader_mod
from nexus.worker.executor import Executor
from nexus.worker.outbox import DURABLE, Outbox

T0 = 1_800_000_000.0                     # 虛擬時間的起點（不看真的時鐘）
OLD_VERSION = "0.8.0"                    # 沒有 outbox 的節點
HEARTBEAT, ACK_TIMEOUT, CALL_TIMEOUT = 10, 35, 30       # 跟正式版一樣：心跳 10 秒；ACK 逾時＝長輪詢 25＋10；其他請求 30
SETTLE_LIMIT = 3 * 3600                  # 故障停止後最多再跑這麼久（比排隊過期的 24 小時短很多：任務要自己做完）
FAILED_CODES = ("ADAPTER_ERROR", "INVALID_INPUT")
REPORT_DELAY = 5                         # 秒。規則⑦：回報最多讓任務多花這麼久（不算第一次送出去等網路的時間）
SIM_ADAPTERS = ("test.sleep", "test.file", "video.download")
DONE_VALUES = {s.value for s in DONE}
STOP_SEND = ("EVENT_OUT_OF_ORDER", "INVALID_TRANSITION", "TASK_NOT_ASSIGNED", "TASK_NOT_FOUND", "CREDENTIAL_REVOKED",
             "CREDENTIAL_EXPIRED", "CREDENTIAL_MISMATCH", "DEVICE_NOT_ACTIVE")


class Violation(AssertionError):
    def __init__(self, world, rule: str, detail: str):
        self.seed, self.rule = world.seed, rule
        tail = "\n".join(world.trace[-25:])
        super().__init__(f"規則{rule} 被違反：{detail}\n種子 {world.seed}，第 {len(world.trace)} 步，虛擬時間 {world.now - T0:.1f} 秒\n"
                         f"重跑：python -m nexus.tests.sim.world --seed {world.seed} --trace\n最後幾步：\n{tail}")


# ---------- 虛擬時間、固定亂數 ----------
@contextlib.contextmanager
def virtual(world):
    """把 nexus 用到的「現在時間」「uuid」「亂數」換成這個世界的；離開時全部換回來"""
    class VDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime.fromtimestamp(world.now, tz)
    fake_dt = types.SimpleNamespace(datetime=VDateTime, timezone=dt.timezone, timedelta=dt.timedelta, date=dt.date)
    fake_time = types.SimpleNamespace(monotonic=lambda: world.now, sleep=lambda s: None)
    patches = [(m, "dt", fake_dt) for m in (dispatch, service, scheduler, registry_mod, manifest)]
    patches += [(models, "datetime", VDateTime), (outbox_mod, "time", fake_time),
                (uuid, "uuid4", lambda: uuid.UUID(int=world.ids.getrandbits(128), version=4)),
                (outbox_mod.os, "fsync", lambda fd: None),          # 模擬裡「當掉」不會弄丟已寫的檔；真的 fsync 由單元測試測
                (executor_mod, "time", world.rt.time), (executor_mod, "threading", world.rt.threading),
                (uploader_mod, "time", world.rt.time),
                (executor_mod, "RUNNERS", dict(executor_mod.RUNNERS, **{k: world.run_task for k in SIM_ADAPTERS}))]
    old = [(o, n, getattr(o, n)) for o, n, _ in patches]
    env, state, lg = os.environ.get("VH_NEXUS_ROOT"), random.getstate(), logging.getLogger("nexus")
    level = lg.level
    os.environ["VH_NEXUS_ROOT"] = world.dir
    random.seed(world.seed)                                       # 自動重試的抖動用的是全域亂數
    lg.setLevel(logging.CRITICAL + 1)
    try:
        for o, n, v in patches:
            setattr(o, n, v)
        yield
    finally:
        for o, n, v in old:
            setattr(o, n, v)
        random.setstate(state)
        lg.setLevel(level)
        if env is None:
            os.environ.pop("VH_NEXUS_ROOT", None)
        else:
            os.environ["VH_NEXUS_ROOT"] = env


class Sleep:
    def __init__(self, seconds):
        self.seconds = seconds


class Call:
    """節點對 Master 的一個請求。fn(world, dev) 在 Master 那邊執行"""
    def __init__(self, kind, fn, timeout=CALL_TIMEOUT):
        self.kind, self.fn, self.timeout = kind, fn, timeout


class Net:
    """一個請求的命運：弄丟、延遲、卡住很久才到"""
    def __init__(self, rng, name):
        self.rng, self.name = rng, name
        self.lose_req, self.lose_rep, self.slow, self.stuck = {
            "clean": (0, 0, 0, 0), "lossy": (.08, .12, .05, .04), "slow": (.02, .03, .5, .06), "awful": (.2, .25, .3, .1)}[name]

    def fate(self, kind):
        r = self.rng
        lost_req, lost_rep = r.random() < self.lose_req, r.random() < self.lose_rep
        go, back = r.uniform(.005, .15), r.uniform(.005, .15)
        if r.random() < self.slow:
            go = r.uniform(.5, 29)                                # 上限＝連線逾時：再久節點早就斷線了
        if r.random() < self.slow:
            back = r.uniform(.5, 34)
        # 卡住：節點早就放棄了，Master 才處理（例如 Master 那台睡著又醒來）。再久會被時間偏移 5 分鐘的檢查擋掉
        if kind != "heartbeat" and r.random() < self.stuck:
            go = r.uniform(30, 290)
        return lost_req, go, lost_rep, back


# ---------- 節點 ----------
class Node:
    def __init__(self, world, i, version):
        self.w, self.name, self.version = world, f"n{i}", version
        self.device_id = str(uuid.uuid4())
        self.path = os.path.join(world.dir, f"outbox-{i}.json")
        self.dl = os.path.join(world.dir, f"dl-{i}")             # 下載資料夾：是這台電腦的，重開、更新版本都在
        os.makedirs(self.dl, exist_ok=True)
        self.epoch, self.up, self.online = 0, False, True
        self.ghost = False                                        # 上一次開機留下來、凍住又醒來的程序（見 World.freeze）
        self.lock = threading.Lock()                              # Executor.reported_ids 會用
        self._clear()

    @property
    def keeps(self):
        return self.version != OLD_VERSION

    def _clear(self):
        self.running, self.uploads, self.ok, self.outbox = {}, {}, False, None

    def boot(self):
        self.epoch, self.up = self.epoch + 1, True
        self._clear()
        self.outbox = Outbox(self.path, self.device_id) if self.keeps else None      # 只有硬碟上的留得下來
        for g in (self.heartbeats(), self.inbox(), *([self.pump()] if self.keeps else [])):
            self.w.spawn(self, g)

    def die(self):
        """強制關掉：手上的全部消失"""
        self.epoch, self.up = self.epoch + 1, False
        for t, e in self.running.items():
            self.w.live.discard((t, e["attempt_id"]))
        self._clear()

    def quit(self):
        """正常關閉：還在執行的停下、存一筆 FAILED（節點關閉；已經做完在回報的不會再存）、跟 Master 說要下線；不等結果"""
        for t, e in list(self.running.items()):
            if self.keeps and not e["ended"]:
                self.outbox.add(self.device_id, dict(event_id=str(uuid.uuid4()), task_id=t, attempt_id=e["attempt_id"],
                                                     seq=e["seq"] + 1, type="FAILED",
                                                     data={"error_code": "ADAPTER_ERROR", "message": "節點關閉，任務中斷"}))
        self.w.send_only(self, Call("disconnect", lambda w, dev: w.registry.disconnect(dev)))
        self.die()

    # ---- 心跳 ----
    def heartbeats(self):
        seq, backoff = 0, 5
        while True:
            seq += 1
            ids = Executor.reported_ids(self) if self.keeps else list(self.running)
            body = {"resources": {"platform": "windows", "isolation": "basic"},
                    "adapters": {"test.sleep": "1.0", "test.file": "1.0", "video.download": "1.0"},
                    "max_concurrency": 1, "accepting": True, "running": ids}
            try:
                yield Call("heartbeat", lambda w, dev, s=seq, b=body: w.registry.heartbeat(dev, s, self.version, PROTOCOL_VERSION,
                                                                                         "IDLE", body=b))
                self.ok, backoff = True, 5
                yield Sleep(HEARTBEAT)
            except (NexusError, OSError):
                self.ok = False
                yield Sleep(backoff * self.w.rng.uniform(.8, 1.2))
                backoff = min(300, backoff * 2)

    # ---- 拿任務 ----
    def inbox(self):
        backoff = 1
        while True:
            if not self.ok:
                yield Sleep(1)
                continue
            try:
                r = yield Call("inbox", lambda w, dev: w.dispatcher.inbox(dev, 0), ACK_TIMEOUT)
                for m in r["messages"]:
                    yield from self.handle(m)
                backoff = 1
                yield Sleep(2)                                    # 代替長輪詢
            except (NexusError, OSError):
                yield Sleep(min(30, backoff))
                backoff *= 2

    def handle(self, m):
        tid = m["task_id"]
        if m["kind"] == "cancel":
            e = self.running.get(tid) or self.uploads.get(tid)
            if e and e["attempt_id"] == m["attempt_id"]:
                e["cancel"] = e["cancel"] or m["reason"]
            return
        if m["kind"] == "upload":
            if tid not in self.running and tid not in self.uploads:
                e = self.uploads[tid] = {"attempt_id": m["attempt_id"], "cancel": None, "seq": m["next_seq"] - 1}
                self.w.spawn(self, self.upload(tid, e, m["files"]))
            return
        if tid in self.running:
            return
        accept = not self.running
        body = dict(task_id=tid, attempt_id=m["attempt_id"], lease_id=m["lease_id"], accept=accept, reason="" if accept else "FULL")
        r = yield Call("ack", lambda w, dev: w.dispatcher.ack(dev, body), ACK_TIMEOUT)
        if accept and r.get("start"):
            e = self.running[tid] = {"attempt_id": m["attempt_id"], "cancel": None, "seq": 0, "ended": False}
            self.w.spawn(self, self.run(tid, e, m["manifest"]))

    # ---- 回報（跟 executor._sender 一樣的順序：先存、送 5 次、還不行就留給補送） ----
    def send(self, tid, e, etype, data=None):
        e["seq"] += 1
        ev = dict(event_id=str(uuid.uuid4()), task_id=tid, attempt_id=e["attempt_id"], seq=e["seq"], type=etype, data=data or {})
        kept = self.keeps and etype in DURABLE and self.outbox.add(self.device_id, ev)
        err = None
        for i in range(5):
            try:
                r = yield self.event_call(ev)
                if kept:
                    self.outbox.settle(ev["event_id"])
                if r.get("stop") and etype in ("PREPARING", "RUNNING", "PROGRESS"):
                    e["cancel"] = e["cancel"] or "stop"
                return r
            except NexusError as x:
                err = x
                if x.code in STOP_SEND:
                    e["cancel"] = e["cancel"] or "stop"
                    break
            except OSError as x:
                err = x
            yield Sleep(min(5, .5 * 2 ** i))
        if kept:
            self.outbox.settle(ev["event_id"], err)
        return {}

    @staticmethod
    def event_call(ev):
        body = {k: ev[k] for k in ("event_id", "attempt_id", "seq", "type", "data")}
        return Call("event " + ev["type"], lambda w, dev: w.dispatcher.event(dev, ev["task_id"], body))

    def pump(self):
        while True:
            ev = self.outbox.due()
            if ev is None:
                yield Sleep(1)
                continue
            err = None
            try:
                yield self.event_call(ev)
            except (NexusError, OSError) as x:
                err = x
            self.outbox.settle(ev["event_id"], err)

    # ---- 執行 ----
    def run(self, tid, e, mf):
        w = self.w
        try:
            yield from self.send(tid, e, "PREPARING")
            yield from self.send(tid, e, "RUNNING")
            if not e["cancel"] and not self.ghost:
                w.exec_start(self, tid, e["attempt_id"])
            left, spent = w.plan[tid]["seconds"], 0
            while left > 0 and not e["cancel"]:
                yield Sleep(1)
                left, spent = left - 1, spent + 1
                if spent > mf["limits"]["max_runtime_seconds"]:
                    e["cancel"] = "timed_out"
                elif spent % w.plan[tid]["progress_every"] == 0:
                    yield from self.send(tid, e, "PROGRESS", {"progress": .5})
            w.live.discard((tid, e["attempt_id"]))
            e["ended"] = True
            if e["cancel"]:
                yield from self.send(tid, e, "TIMED_OUT" if e["cancel"] == "timed_out" else "CANCELLED")
                return
            if w.rng.random() < w.plan[tid]["fail"]:
                yield from self.send(tid, e, "FAILED", {"error_code": w.rng.choice(FAILED_CODES), "message": "壞了"})
                return
            if self.ghost:
                w.ghost_done.add(e["attempt_id"])                 # 也是真的做完；還沒重派的話 Master 可以算它成功
            else:
                w.finished[e["attempt_id"]] = (tid, self.keeps)   # 真的做完了（接下來 send 的第一步就是存進 outbox）
            w.moment("finished", self)
            if mf["type"] == "test.sleep":
                yield from self.send(tid, e, "SUCCEEDED", {"result": {"slept": mf["params"]["seconds"]}})
                return
            files = [w.make_file(self, e["attempt_id"])]
            r = yield from self.send(tid, e, "UPLOADING", {"result": {"files": files}})
            if r.get("status") == "UPLOADING":
                self.uploads[tid] = e
                self.running.pop(tid, None)
                yield from self.upload(tid, e, files)
        finally:
            if self.running.get(tid) is e:
                self.running.pop(tid)

    def upload(self, tid, e, files):
        """傳回（uploader.py 的簡化版：一個檔、一段）；連不上就一直退避重試"""
        try:
            data = self.w.file_bytes(e["attempt_id"])
            sha, backoff, step, uid = hashlib.sha256(data).hexdigest(), 1, 0, None
            while step < 3:
                if e["cancel"]:
                    yield from self.send(tid, e, "CANCELLED")
                    return
                try:
                    if step == 0:
                        r = yield Call("upload_open", lambda w, dev: w.dispatcher.upload_open(
                            dev, tid, {"attempt_id": e["attempt_id"], "file_index": 0}))
                        uid, step = r["upload_id"], 3 if r.get("done") else 2 if r.get("have") else 1
                    elif step == 1:
                        yield Call("upload_chunk", lambda w, dev, u=uid: w.dispatcher.upload_chunk(
                            dev, u, 0, len(data), sha, io.BytesIO(data)))
                        step = 2
                    else:
                        yield Call("upload_complete", lambda w, dev, u=uid: w.dispatcher.upload_complete(dev, u))
                        step = 3
                    backoff = 1
                except NexusError as x:
                    if x.code in ("UPLOAD_NOT_ALLOWED", "UPLOAD_EXPIRED", "TASK_NOT_FOUND", "TASK_NOT_ASSIGNED") and step == 0:
                        return                                    # Master 不收了，安靜停下
                    step = 0                                      # 重新問它收到哪裡（回覆弄丟時會說「已收完」）
                    if x.code == "DEVICE_SUSPENDED":              # uploader 照退避重試，最多 60 秒一次
                        yield Sleep(backoff)
                        backoff = min(60, backoff * 2)
                    else:
                        yield Sleep(1)
                except OSError:
                    step = 0
                    yield Sleep(backoff)
                    backoff = min(60, backoff * 2)
            yield from self.send(tid, e, "SUCCEEDED", {"result": {"files": files}})
        finally:
            if self.uploads.get(tid) is e:
                self.uploads.pop(tid)


# ---------- 真的節點（executor.py＋uploader.py） ----------
class Client:
    """代替 NexusClient：請求走模擬的網路，呼叫的那條虛擬執行緒停著等回覆"""
    def __init__(self, node, timeout):
        self.n, self.timeout = node, timeout

    def close(self):
        pass

    def call(self, kind, fn, timeout=None):
        w = self.n.w
        me, t0 = w.rt.current(), w.now
        value, error = me.block(lambda wake: w.request(
            me.proc.node, Call(kind, fn, timeout or self.timeout),
            lambda value=None, error=None: wake((value, error))))
        me.waits.append((w.now - t0, error is None))
        if error:
            raise error
        return value

    def inbox(self, device_id, wait):
        r = self.call("inbox", lambda w, dev: w.dispatcher.inbox(dev, 0))
        if not r["messages"]:
            self.n.w.rt.sleep(2)                                  # 代替長輪詢
        return r

    def task_ack(self, device_id, task_id, attempt_id, lease_id, accept, reason=""):
        body = dict(task_id=task_id, attempt_id=attempt_id, lease_id=lease_id, accept=accept, reason=reason)
        return self.call("ack", lambda w, dev: w.dispatcher.ack(dev, body))

    def task_event(self, task_id, attempt_id, seq, etype, data=None, event_id=None):
        body = dict(event_id=event_id, attempt_id=attempt_id, seq=seq, type=etype, data=data or {})
        return self.call("event " + etype, lambda w, dev: w.dispatcher.event(dev, task_id, body))

    def upload_open(self, task_id, attempt_id, index):
        return self.call("upload_open", lambda w, dev: w.dispatcher.upload_open(
            dev, task_id, {"attempt_id": attempt_id, "file_index": index}))

    def upload_chunk(self, upload_id, n, data):
        sha = hashlib.sha256(data).hexdigest()
        return self.call("upload_chunk", lambda w, dev: w.dispatcher.upload_chunk(
            dev, upload_id, n, len(data), sha, io.BytesIO(data)))

    def upload_complete(self, upload_id):
        return self.call("upload_complete", lambda w, dev: w.dispatcher.upload_complete(dev, upload_id))


class NodeConfig(dict):
    def __init__(self, path, **kw):
        super().__init__(**kw)
        self.path = path


class RealNode(Node):
    """節點本體是正式版的 Executor；這裡只負責它要的 agent（設定、身分、資源）和開機、當掉、關閉、凍住"""
    def __init__(self, world, i, version):
        self.proc = self.ex = None
        super().__init__(world, i, version)
        self.path = os.path.join(world.dir, f"node{i}", "outbox.json")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)

    def _clear(self):
        self.ex, self.ok = None, False

    running = property(lambda self: self.ex.running if self.ex else {})
    uploads = property(lambda self: self.ex.uploads if self.ex else {})
    outbox = property(lambda self: self.ex.outbox if self.ex else None)
    state = property(lambda self: "ACTIVE" if self.ok else "RECONNECTING")        # executor 看的是 agent.state

    def boot(self):
        if self.proc:
            self.proc.kill()                                      # 上一個程序（正在關）一定要先結束
        self.epoch, self.up = self.epoch + 1, True
        self._clear()
        self.cfg = NodeConfig(os.path.join(os.path.dirname(self.path), "worker.json"),
                              download_dir=self.dl, accept_tasks=True, max_concurrency=1)
        self.store = types.SimpleNamespace(state={"device_id": self.device_id, "credential_expires_at": "", "master_url": ""},
                                           has_credential=lambda: True)
        self.probe = types.SimpleNamespace(snapshot=lambda: {"memory_available_mb": 9999, "disk_free_mb": 99999})
        self.proc = self.w.rt.starting = vthreads.Proc(self)
        self.ex = Executor(self, {k: adapters.ADAPTERS[k].version for k in SIM_ADAPTERS})
        self.ex._new_client = lambda timeout=30.0: Client(self, timeout)
        self.ex.start()
        self.w.spawn(self, self.heartbeats())

    def work(self, params, ctx):
        """任務本身做的事；劇本可以覆寫（例如「這台一定失敗」）"""
        return self.w.work(params, ctx)

    def die(self):
        self.epoch, self.up = self.epoch + 1, False
        for t, e in list(self.running.items()):
            self.w.live.discard((t, e["attempt_id"]))
        if self.ex:
            self.ex.outbox._save = lambda: None                   # 死掉之後收尾的 finally 不能再寫硬碟
            self.proc.kill()
        self._clear()

    def quit(self):
        """agent.stop() 的順序：executor.stop()（停任務、最多等 3＋3 秒）→ 跟 Master 說要下線 → 程序結束"""
        self.epoch, self.up = self.epoch + 1, False
        ex, proc = self.ex, self.proc

        def stop():
            ex.stop()
            self.w.send_only(self, Call("disconnect", lambda w, dev: w.registry.disconnect(dev)))
            self.w.at(.01, lambda: self.die() if self.ex is ex else proc.kill())
        self.w.rt.starting = proc
        self.w.rt.Thread(target=stop).start()

    def freeze_process(self):
        """只剩跑任務的執行緒會再醒來（跟舊節點的 ghost 一樣）"""
        self.proc.kill(keep=lambda t: t.name.startswith("task-"))
        self.proc.freeze()

    def thaw_process(self):
        self.proc.thaw()


# ---------- 世界 ----------
class World:
    def __init__(self, seed: int):
        self.seed, self.now = seed, T0
        self.rng = random.Random(seed)
        self.ids = random.Random(f"ids{seed}")                    # uuid 另外一條，加減請求不會影響故障安排
        self.dir = tempfile.mkdtemp(prefix="vhsim-")
        self.trace, self.heap, self.n = [], [], 0
        self.copies, self.ghost_done = 0, set()
        self.rt, self.procs, self.crash = vthreads.Runtime(self), [], None
        self.took = []                                            # (多花幾秒, attempt) 給統計用
        self._loop_no = 0
        self.sick_until = 0.0                                     # Master 這之前處理回報都會出錯（心跳照收）
        self.live = set()                                         # 現在真的在執行的 (task, attempt)
        self.finished = {}                                        # 真的做完的 attempt → (task, 節點會不會存結果)
        self.execs, self.plan, self.cancelled = {}, {}, {}
        self.seen_t, self.seen_a, self._changes = {}, {}, -1
        self.moment, self.p_slow_ack = lambda name, node: None, 0.0        # 劇本用：在要緊的時刻出事（隨機時間很難剛好撞到）
        self.nodes, self.net, self.registry, self.tasks, self.dispatcher = [], Net(self.rng, "clean"), None, None, None

    # ---- 事件佇列 ----
    def at(self, delay, fn):
        self.n += 1
        heapq.heappush(self.heap, (self.now + delay, self.n, fn))

    def log(self, text):
        self.trace.append(f"{self.now - T0:9.2f}  {text}")

    def run_until(self, t, stop=lambda: False):
        while self.heap and self.heap[0][0] <= t:
            self.now, _, fn = heapq.heappop(self.heap)
            fn()
            if stop():
                return True
        self.now = max(self.now, t)
        return stop()

    def spawn(self, node, gen):
        epoch = node.epoch

        def step(value=None, error=None):
            if node.ghost and gen.__name__ != "run":
                return
            if node.epoch == -1:                                  # 凍住了：醒來再繼續
                node.parked.append(lambda: step(value, error))
                return
            if node.epoch != epoch:                               # 那次開機已經結束了
                return
            try:
                cmd = gen.throw(error) if error else gen.send(value)
            except StopIteration:
                return
            if isinstance(cmd, Sleep):
                self.at(cmd.seconds, step)
            else:
                self.request(node, cmd, step)
        step()

    def freeze(self, n, seconds):
        """
        節點程序凍住（虛擬機暫停），另外從同一份硬碟重新開起來；很久以後凍住的醒來，只剩跑任務那條執行緒把舊結果送出去。
        這時任務多半已經重派 → Master 一定要認出那是過期的 attempt，不能算到新的頭上。
        """
        self.copies += 1
        new = type(n)(self, 100 + self.copies, n.version)
        new.device_id, new.name, new.online, new.dl = n.device_id, n.name, n.online, n.dl
        if n.keeps and os.path.exists(n.path):
            shutil.copyfile(n.path, new.path)
        self.nodes[self.nodes.index(n)] = new
        epoch, n.epoch, n.ghost, n.name = n.epoch, -1, True, n.name + "舊"
        for t, e in n.running.items():
            self.live.discard((t, e["attempt_id"]))
        self.log(f"{new.name} 程序凍住 {seconds:.0f} 秒，另外重開一份")
        self.at(5, new.boot)
        real = isinstance(n, RealNode)
        if real:
            n.freeze_process()

        def thaw():
            n.epoch = epoch
            if real:
                n.thaw_process()
                return
            for step in n.parked:
                step()
        n.parked = []
        self.at(seconds, thaw)

    # ---- 任務本身做的事（代替 run_sleep／run_test_file；在節點的任務執行緒裡跑） ----
    def run_task(self, params, ctx):
        try:
            return self.rt.current().proc.node.work(params, ctx)
        except (executor_mod.AdapterFailure, executor_mod.Cancelled, executor_mod.TimedOut):
            raise                                                 # 任務正常的結局
        except Exception as e:
            # 違反規則（或模擬器自己寫壞）：executor 的 except Exception 會把它當成「任務失敗」吞掉 → 帶回主執行緒丟出
            self.crash = e
            raise vthreads.Killed from e

    def work(self, params, ctx):
        me = self.rt.current()
        n, tid = me.proc.node, ctx.task_id
        e = n.ex.running[tid]
        aid = e["attempt_id"]
        if not e["cancel"].is_set() and not n.ghost:
            self.exec_start(n, tid, aid)
        p, start = self.plan[tid], self.now
        total, failed, longest = p["seconds"], 0.0, 0.0
        try:
            for i in range(total):
                ctx.sleep(1)
                if (i + 1) % p["progress_every"]:
                    continue
                me.waits, t0 = [], self.now
                ctx.progress((i + 1) / total)
                if me.proc.was_frozen or not me.waits:
                    continue                                      # 凍住的時間不是回報造成的
                took, (first, ok) = self.now - t0, me.waits[0]
                if not ok:
                    failed, longest = failed + took, max(longest, took)
                self.check_report_delay(tid, took - first, failed - longest, self.now - start)
        finally:
            self.live.discard((tid, aid))
        if not me.proc.was_frozen:
            self.took.append(self.now - start - total)
        if self.rng.random() < p["fail"]:
            raise executor_mod.AdapterFailure(self.rng.choice(FAILED_CODES), "壞了")
        if n.ghost:
            self.ghost_done.add(aid)
        else:
            self.finished[aid] = (tid, True)                      # 真的做完了（executor 的下一步就是存進 outbox）
        self.moment("finished", n)
        if "seconds" in params:
            return {"slept": params["seconds"]}
        return {"files": [self.make_file(n, aid)]}

    def check_report_delay(self, tid, extra, repeated, elapsed):
        """
        規則⑦（#119：10 秒的工作曾經拖到 123 秒）。進度是在做事的那條執行緒裡送的：
          extra    這一次回報，除了第一次送出去等網路以外多停了多久（重試、退避）
          repeated 送不出去的回報一共花掉多少（最久的那一次不算）——要靠「歇一陣再報」壓在一成以內
        """
        if extra > REPORT_DELAY:
            raise Violation(self, "⑦", f"任務 {tid[:4]} 一次進度回報讓任務多停了 {extra:.1f} 秒")
        if repeated > REPORT_DELAY + elapsed / 10:
            raise Violation(self, "⑦", f"任務 {tid[:4]} 做了 {elapsed:.0f} 秒，送不出去的回報反覆卡住，多花了 {repeated:.1f} 秒")

    def send_only(self, node, call):
        self.request(node, call, lambda value=None, error=None: None)

    # ---- 網路＋Master ----
    def request(self, node, call, done):
        state = {"open": True}

        def finish(value=None, error=None):
            if state["open"]:
                state["open"] = False
                done(value, error)
        if not node.online:
            self.at(self.rng.choice((2, call.timeout)), lambda: finish(error=ConnectionError("斷網")))
            return
        lost_req, go, lost_rep, back = self.net.fate(call.kind)
        self.at(call.timeout, lambda: finish(error=TimeoutError()))
        if lost_req:
            self.log(f"{node.name} {call.kind}：請求弄丟")
            return

        def arrive():
            if self.dispatcher is None:
                self.at(.01, lambda: finish(error=ConnectionRefusedError()))
                return
            value, error = None, None
            try:
                if call.kind.startswith("event") and self.now < self.sick_until:
                    raise NexusError("INTERNAL_ERROR")
                dev = self.repo.get_device(node.device_id)
                if dev["status"] == "SUSPENDED":                  # 正式版在 registry.authenticate 擋掉每個請求
                    raise NexusError("DEVICE_SUSPENDED")
                value = call.fn(self, dev)
            except NexusError as x:
                error = x
            if call.kind not in ("inbox", "heartbeat") or (value or {}).get("messages"):
                self.log(f"{node.name} {call.kind} → {error.code if error else self._short(value)}{'（回覆弄丟）' if lost_rep else ''}")
            self._check()
            if call.kind == "event UPLOADING" and (value or {}).get("status") == "UPLOADING":
                self.moment("uploading", node)
            late = back
            if call.kind == "ack" and (value or {}).get("start"):
                self.moment("accepted", node)
                if self.rng.random() < self.p_slow_ack:
                    late = self.rng.uniform(15, 34)               # 回覆在路上慢慢走：節點快要逾時才開始執行
            if not lost_rep:
                self.at(late, lambda: finish(value, error) if node.online else None)
        self.at(go, arrive)

    @staticmethod
    def _short(v):
        if v and "messages" in v:
            return "、".join(f"{m['kind']} {m['task_id'][:4]}/{m['attempt_id'][:4]}" for m in v["messages"])
        return {k: x for k, x in (v or {}).items() if k in ("status", "start", "stop", "duplicate", "stale", "reason")}

    # ---- Master ----
    def open_db(self):
        self.db = Database(":memory:")                            # 真的 SQLite；Master「重開」時資料庫留著、其他全部重建
        self.db.migrate()
        self.db.conn().execute("PRAGMA synchronous=OFF")
        self.repo = Repo(self.db)

    def master_boot(self):
        cfg = {"renew_before_days": 14, "supersede_overlap_hours": 24, "device_cert_days": 90}
        self.registry = registry_mod.DeviceRegistry(self.db, self.repo, None, ConnectionRegistry(), cfg)
        self.tasks = service.TaskService(self.db, self.repo)
        self.dispatcher = dispatch.Dispatcher(self.tasks, self.registry)
        self.dispatcher.incoming.dest_dir = lambda: os.path.join(self.dir, "recv")
        self.dispatcher.incoming.free_bytes = lambda p: 1 << 40
        self.log("Master 開")
        self._ticks = 0
        self._loop_no += 1
        self.at(0, lambda d=self.dispatcher, n=self._loop_no: self._tick(d, n))

    def master_down(self):
        self.registry = self.tasks = self.dispatcher = None
        self.log("Master 關")

    def master_sleep(self, seconds):
        """主機電腦睡眠：不是重開。同一個程序、記憶體都在，這段時間什麼都不跑；醒來後背景迴圈馬上接著跑"""
        if not self.dispatcher:
            return
        keep = (self.registry, self.tasks, self.dispatcher)
        self.registry = self.tasks = self.dispatcher = None
        self.log(f"Master 睡眠 {seconds:.0f} 秒")

        def wake():
            self.registry, self.tasks, self.dispatcher = keep
            self._loop_no += 1                                    # 睡前排的下一輪作廢，不要變成兩個迴圈
            self.log("Master 醒來")
            self._tick(self.dispatcher, self._loop_no)
        self.at(seconds, wake)

    def _tick(self, d, loop_no=None):
        loop_no = self._loop_no if loop_no is None else loop_no
        if d is not self.dispatcher or loop_no != self._loop_no:
            return
        self._ticks += 1
        d.sweep()
        d.scheduler.run_once()
        if self._ticks % 10 == 0:
            self.registry.sweep()
        self._check()
        self.at(d.tick, lambda: self._tick(d, loop_no))

    def add_node(self, version=NEXUS_VERSION):
        n = (Node if version == OLD_VERSION else RealNode)(self, len(self.nodes), version)
        with self.db.tx() as c:
            self.repo.insert_device(c, dict(device_id=n.device_id, name=n.name, platform="windows", agent_version=version,
                                            protocol_version=PROTOCOL_VERSION, status="ACTIVE", public_key_fingerprint=n.name,
                                            created_at=models.utcnow()))
        self.nodes.append(n)
        n.boot()
        return n

    def add_task(self, kind="test.sleep", seconds=30, fail=0.0, progress_every=7, **opts):
        params = {"test.sleep": {"seconds": seconds}, "test.file": {"size_mb": 1, "return_to_master": True},
                  "video.download": {"url": "https://www.xvideos.com/video.abc/x"}}[kind]        # 只是字串，模擬裡不會連網
        t = self.tasks.create(kind, params, **opts)
        self.plan[t["task_id"]] = dict(seconds=seconds, fail=fail, progress_every=progress_every, max=t["max_attempts"])
        self.log(f"新任務 {t['task_id'][:4]} {kind} {seconds}s {opts}")
        return t["task_id"]

    def suspend(self, node, seconds):
        """使用者暫停節點，seconds 秒後恢復（Master 剛好關著就等它開）"""
        if not self.dispatcher or self.repo.get_device(node.device_id)["status"] != "ACTIVE":
            return
        self.log(f"使用者暫停 {node.name} {seconds:g} 秒")
        self.registry.suspend(node.device_id, "owner", "模擬暫停")
        self._check()

        def resume():
            if not self.dispatcher:
                self.at(20, resume)
                return
            self.log(f"使用者恢復 {node.name}")
            self.registry.resume(node.device_id, "owner", "模擬恢復")
            self._check()
        self.at(seconds, resume)

    def cancel(self, tid):
        t = self.tasks.get(tid)
        if t["status"] in DONE_VALUES:
            return
        try:
            self.tasks.cancel(tid, "owner", "模擬取消")
        except NexusError:
            return                                                # 例如 UNKNOWN：畫面上也不能取消
        self.cancelled[tid] = {a["attempt_id"] for a in self.tasks.tr.attempts_of(tid)}
        self.log(f"使用者取消 {tid[:4]}（{t['status']}）")
        self._check()

    # ---- 檔案（內容由 attempt 決定，節點重開也算得出來） ----
    @staticmethod
    def file_bytes(attempt_id):
        """最小但讀得懂的 MP4（60 秒影像）：傳回時 Master 會檢查是不是影片"""
        def box(kind, *body):
            b = b"".join(body)
            return struct.pack(">I4s", len(b) + 8, kind) + b

        def full(kind, *body):
            return box(kind, bytes(4), *body)
        head = full(b"mdhd", struct.pack(">IIII", 0, 0, 1000, 0), bytes(4))
        stbl = box(b"stbl", full(b"stts", struct.pack(">III", 1, 600, 100)))
        trak = box(b"trak", box(b"mdia", head, full(b"hdlr", bytes(4), b"vide", bytes(13)), box(b"minf", stbl)))
        moov = box(b"moov", full(b"mvhd", struct.pack(">IIII", 0, 0, 1000, 0), bytes(80)), trak)
        return box(b"ftyp", b"isom", bytes(3), b"isomavc1") + moov + box(b"mdat", ("檔案 " + attempt_id).encode())

    def make_file(self, node, attempt_id):
        p = os.path.join(node.dl, f"{attempt_id}.mp4")
        data = self.file_bytes(attempt_id)
        with open(p, "wb") as f:
            f.write(data)
        return {"name": f"{attempt_id}.mp4", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "path": p}

    # ---- 規則 ----
    def exec_start(self, node, tid, aid):
        runs = self.execs.setdefault(tid, [])
        self.log(f"{node.name} 開始執行 {tid[:4]}/{aid[:4]}")
        if any(t == tid for t, _ in self.live):
            raise Violation(self, "①", f"任務 {tid[:4]} 同時有兩個在執行")
        if aid in runs:
            raise Violation(self, "①", f"同一個 attempt {aid[:4]} 執行了兩次")
        if any(t == tid for t, _ in self.finished.values()):
            raise Violation(self, "⑤", f"任務 {tid[:4]} 已經做完了又重做")
        if tid in self.cancelled and aid not in self.cancelled[tid]:
            raise Violation(self, "⑤", f"任務 {tid[:4]} 使用者取消了又重跑")
        runs.append(aid)
        self.moment("started", node)
        self.live.add((tid, aid))
        if len(runs) > self.plan[tid]["max"]:
            raise Violation(self, "④", f"任務 {tid[:4]} 執行了 {len(runs)} 次，上限 {self.plan[tid]['max']}")

    def _check(self):
        """資料庫有變才查：①②③④ 的狀態面，和「判定不見了」的當下節點手上是不是真的沒有"""
        c = self.db.conn()
        if c.total_changes == self._changes:
            return
        self._changes = c.total_changes
        current = {}
        for r in c.execute("SELECT task_id, status, current_attempt_id, attempt_count, max_attempts, error_code FROM tasks"):
            tid, st = r["task_id"], r["status"]
            current[tid] = r["current_attempt_id"]
            old = self.seen_t.get(tid)
            if old == st:
                continue
            self.seen_t[tid] = st
            self.log(f"  任務 {tid[:4]}：{old} → {st} {r['error_code'] or ''}")
            if old in DONE_VALUES:
                raise Violation(self, "③", f"任務 {tid[:4]} 已經是 {old}，又變成 {st}")
            if st == "SUCCEEDED" and r["current_attempt_id"] not in self.finished.keys() | self.ghost_done:
                raise Violation(self, "②", f"任務 {tid[:4]} 記成功，但沒有節點做完這個 attempt")
            if r["attempt_count"] > r["max_attempts"]:
                raise Violation(self, "④", f"任務 {tid[:4]} 接受了 {r['attempt_count']} 次")
        for r in c.execute("SELECT attempt_id, task_id, device_id, status, error_code FROM task_attempts"):
            aid, tid, now = r["attempt_id"], r["task_id"], (r["status"], r["error_code"])
            old, closed = self.seen_a.get(aid, (None, False))
            if old != now:
                if closed:
                    raise Violation(self, "③", f"attempt {aid[:4]} 已經結束（{old[0]}）或被取代，又變成 {now[0]}")
                if now == ("LOST", "NODE_LOST_TASK"):
                    self._lost_verdict(tid, aid, r["device_id"])
            # UNKNOWN 時的 LOST（沒有 error_code）還可能接回來；其他結束狀態、或已經不是目前的 attempt → 不能再變
            over = now[0] in ("SUCCEEDED", "FAILED", "CANCELLED", "EXPIRED", "DECLINED") or now[1] == "NODE_LOST_TASK"
            self.seen_a[aid] = (now, over or current[tid] != aid)

    def _lost_verdict(self, tid, aid, device_id):
        self.log(f"  Master 判定 {tid[:4]}/{aid[:4]} 不見了")
        n = next(x for x in self.nodes if x.device_id == device_id)
        if any(e["attempt_id"] == aid for e in n.running.values()):
            raise Violation(self, "⑤", f"{n.name} 其實還在跑 {tid[:4]}/{aid[:4]}")
        fin = self.finished.get(aid)
        if fin and fin[1] and tid not in self.cancelled:
            raise Violation(self, "⑤", f"{tid[:4]}/{aid[:4]} 節點做完了，卻被判定不見")

    def final_check(self):
        for tid in self.plan:
            t = self.tasks.get(tid)
            if t["status"] not in DONE_VALUES:
                raise Violation(self, "⑥", f"任務 {tid[:4]} 故障停止 {SETTLE_LIMIT} 秒後還停在 {t['status']}")
            done = [a for a, (x, keeps) in self.finished.items() if x == tid and keeps]
            if done and t["status"] != "SUCCEEDED" and tid not in self.cancelled and t["error_code"] != "TIMED_OUT":
                raise Violation(self, "⑤", f"任務 {tid[:4]} 節點做完了，最後卻是 {t['status']} {t['error_code']}")

    def idle(self):
        return all(s in DONE_VALUES for s in self.seen_t.values()) and len(self.seen_t) == len(self.plan) \
            and not any(n.running or n.uploads or (n.outbox and n.outbox.task_ids()) for n in self.nodes)

    def digest(self):
        rows = [tuple(r) for q in ("SELECT task_id, status, version, attempt_count, error_code, updated_at FROM tasks ORDER BY rowid",
                                   "SELECT attempt_id, status, last_seq, ended_at FROM task_attempts ORDER BY rowid",
                                   "SELECT ts, action, reason FROM audit_events ORDER BY audit_id")
                for r in self.db.conn().execute(q)]
        return hashlib.sha256(("\n".join(self.trace) + repr(rows)).encode()).hexdigest()

    def upgrade(self, n):
        """舊版節點關掉、換成新版再開：同一個身分，換成真的節點程式（舊版沒有 outbox，沒有東西要搬）"""
        new = RealNode(self, self.nodes.index(n), NEXUS_VERSION)
        new.device_id, new.name, new.online, new.dl = n.device_id, n.name, n.online, n.dl
        self.nodes[self.nodes.index(n)] = new
        return new

    def close(self):
        for proc in self.procs:
            proc.kill()
        self.db.close()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------- 劇本 ----------
def _schedule_faults(w: World, end: float):
    r = w.rng

    def restart(n, down, kill):
        if not n.up or n.ghost:
            return
        w.log(f"{n.name} {'被強制關掉' if kill else '正常關閉'}，{down:.0f} 秒後重開")
        (n.die if kill else n.quit)()

        def back():
            node = n
            if not n.keeps and n in w.nodes and r.random() < .5:
                node = w.upgrade(n)
                w.log(f"{n.name} 更新成新版")
            w.log(f"{node.name} 重開")
            node.boot()
        w.at(down, back)

    def cut(n, secs):
        n.online = False
        w.log(f"{n.name} 斷網 {secs:.0f} 秒")
        w.at(secs, lambda: (setattr(n, "online", True), w.log(f"{n.name} 網路回來")))

    def reboot_master(secs):
        if w.dispatcher:
            w.master_down()
            w.at(secs, w.master_boot)

    def cancel():
        if w.dispatcher and w.plan:
            w.cancel(r.choice(list(w.plan)))
    down = lambda: r.choice((r.uniform(.5, 8), r.uniform(10, 120), r.uniform(310, 700)))        # noqa: E731  很快回來／一陣子／離線超過 5 分鐘

    pause = random.Random(f"suspend{w.seed}")                  # 另外一條亂數：不動到原本的故障安排

    def moment(name, n):
        """剛接受、剛開始、剛做完的那幾秒出事，最容易弄丟東西"""
        if name == "uploading":                                 # 傳回中暫停節點
            if w.now <= T0 + end and pause.random() < .7:
                secs = pause.choice((.5, 6, 60, pause.uniform(1, 300)))
                w.at(pause.uniform(0, .2), lambda: w.suspend(n, secs))
            return
        if w.now > T0 + end or r.random() > (.35 if name == "finished" else .15):
            return
        soon = r.uniform(.01, 3)
        what = r.choice(("kill", "cut", "master", "both", "sick") if name == "finished" else ("kill", "cut", "master", "freeze"))
        if what == "sick":
            w.sick_until = w.now + r.uniform(30, 150)
            w.log("Master 處理回報一直出錯")
        if what == "freeze" and n in w.nodes and n.up:
            w.at(soon, lambda: w.freeze(n, r.uniform(60, 250)) if n in w.nodes and n.up else None)
        if what in ("cut", "both"):
            w.at(0, lambda: cut(n, r.choice((r.uniform(5, 40), r.uniform(40, 200)))))
        if what == "master":
            w.at(soon, lambda: reboot_master(r.choice((r.uniform(1, 40), r.uniform(300, 700)))))
        if what in ("kill", "both") or (what == "master" and r.random() < .5):
            w.at(soon * r.choice((1, 10)), lambda: restart(n, r.uniform(1, 10), True))
    w.moment, w.p_slow_ack = moment, r.choice((0, .3, .6))
    for _ in range(r.randint(1, 7)):
        t, i = r.uniform(5, end), r.randrange(len(w.nodes))
        what = r.choices(("kill", "quit", "cut", "master", "cancel", "net", "sleep"), (4, 1, 2, 2, 2, 2, 2))[0]
        secs, kind = min(down(), max(1.0, end + 300 - t)), r.choice(("clean", "lossy", "slow", "awful"))
        fn = {"kill": lambda i=i, s=secs: restart(w.nodes[i], s, True),
              "quit": lambda i=i, s=secs: restart(w.nodes[i], s, False), "cut": lambda i=i, s=secs: cut(w.nodes[i], s),
              "master": lambda s=secs: reboot_master(s), "cancel": cancel, "sleep": lambda s=secs: w.master_sleep(s),
              "net": lambda k=kind: (setattr(w, "net", Net(r, k)), w.log(f"網路變成 {k}"))}[what]
        w.at(t, fn)


def run_seed(seed: int) -> dict:
    """跑一個種子：隨機節點、任務、故障；違反規則丟 Violation。回傳統計"""
    w = World(seed)
    try:
        with virtual(w):
            r = w.rng
            w.open_db()
            w.master_boot()
            w.net = Net(r, r.choice(("clean", "lossy", "slow", "awful")))
            for _ in range(r.randint(1, 3)):
                w.add_node(OLD_VERSION if r.random() < .25 else NEXUS_VERSION)
            end = r.uniform(200, 900)

            def new_task():
                if not w.dispatcher:
                    w.at(20, new_task)                            # Master 關著不能新增
                    return
                secs = int(r.choice((r.uniform(1, 20), r.uniform(20, 120), r.uniform(120, 400))))
                opts = {"max_attempts": r.choice((1, 2, 2, 3, 5))}
                if r.random() < .1:
                    opts["max_runtime_seconds"] = max(1, secs // 2)       # 一定會逾時
                w.add_task(r.choice(("test.sleep", "test.sleep", "test.file")), max(1, secs), r.choice((0, 0, .3)),
                           r.choice((2, 7, 30, 1000)), **opts)
            count = r.randint(1, 5)
            for _ in range(count):
                w.at(r.uniform(0, end * .7), new_task)
            _schedule_faults(w, end)
            w.run_until(T0 + end + 1000)                          # 所有故障（最長 700 秒）都結束了
            w.net = Net(r, "clean")
            for n in w.nodes:
                n.online = True
            w.log("故障停止")
            stopped = w.now
            settled = w.run_until(w.now + SETTLE_LIMIT, w.idle)
            w.final_check()
            if not settled:
                raise Violation(w, "⑥", "任務都結束了，但節點手上還有東西送不完")
            return {"seed": seed, "steps": len(w.trace), "settle": w.now - stopped, "digest": w.digest(), "tasks": count,
                    "lost": sum(1 for (s, e), _ in w.seen_a.values() if e == "NODE_LOST_TASK"),
                    "stale": sum("'stale': True" in x for x in w.trace), "unknown": sum("→ UNKNOWN" in x for x in w.trace),
                    "returning_lost": sum("UPLOADING → UNKNOWN" in x for x in w.trace),
                    "ends": sorted(w.seen_t.values()), "trace": w.trace}
    finally:
        w.close()


def recovery_time(seed: int) -> float:
    """驗收 1：影片那種 2 小時上限的任務跑到一半，節點被強制關掉、幾秒後回來 → 任務隔多久離開 RUNNING"""
    w = World(seed)
    try:
        with virtual(w):
            r = w.rng
            w.open_db()
            w.master_boot()
            n = w.add_node()
            w.now += r.random()                                   # 跟 Master 的每秒清查錯開
            tid = w.add_task("video.download", seconds=3000, progress_every=r.choice((1, 5, 30, 1000)), max_runtime_seconds=7200)
            w.run_until(w.now + 60, lambda: w.seen_t.get(tid) == "RUNNING")
            w.run_until(w.now + r.uniform(0, 200))
            assert w.seen_t[tid] == "RUNNING"
            killed = w.now
            n.die()
            w.at(r.uniform(1, 10), n.boot)
            assert w.run_until(w.now + 8000, lambda: w.seen_t[tid] != "RUNNING")
            return w.now - killed
    finally:
        w.close()


def finish_while_master_down(seed: int, down: float, kind="test.sleep", **opts) -> tuple[str, int, float]:
    """驗收 2：任務快做完時 Master 關掉 down 秒。回傳（最後狀態、執行幾次、Master 回來後多久收到）"""
    w = World(seed)
    try:
        with virtual(w):
            w.open_db()
            w.master_boot()
            w.add_node()
            tid = w.add_task(kind, seconds=20, progress_every=1000, **opts)
            w.run_until(w.now + 60, lambda: tid in w.execs)
            w.run_until(w.now + w.rng.uniform(1, 19))
            w.master_down()
            w.run_until(w.now + down)
            w.master_boot()
            back = w.now
            w.run_until(w.now + 3600, lambda: w.seen_t[tid] in DONE_VALUES)
            return w.seen_t[tid], len(w.execs[tid]), w.now - back
    finally:
        w.close()


def work_time_while_master_down(seed: int, down: float, seconds=10) -> float:
    """任務一開始做，Master 就關掉 down 秒。回傳做事本身花了幾秒（照理就是 seconds）"""
    w = World(seed)
    try:
        with virtual(w):
            w.open_db()
            w.master_boot()
            w.add_node()
            tid = w.add_task(seconds=seconds, progress_every=1)
            assert w.run_until(w.now + 60, lambda: tid in w.execs)
            w.master_down()
            assert w.run_until(w.now + down, lambda: w.took), "Master 關著的這段時間沒做完"
            return seconds + w.took[0]
    finally:
        w.close()


def sleep_while_finishing(seed: int, down: float, limit: int, work=600) -> tuple[str, str | None, int]:
    """任務跑到一半主機睡著、睡眠中節點做完了。回傳（最後狀態、錯誤碼、執行幾次）"""
    w = World(seed)
    try:
        with virtual(w):
            w.open_db()
            w.master_boot()
            w.add_node()
            params = {"url": "https://www.xvideos.com/video.abc/x", "return_to_master": True}     # 跟瀏覽器交的一樣要傳回
            tid = w.tasks.create("video.download", params, max_runtime_seconds=limit)["task_id"]
            w.plan[tid] = dict(seconds=work, fail=0.0, progress_every=1000, max=w.tasks.get(tid)["max_attempts"])
            w.run_until(w.now + 60, lambda: tid in w.execs)
            w.run_until(w.now + w.rng.uniform(5, 200))
            w.master_sleep(down)
            w.run_until(w.now + down + 1)
            w.run_until(w.now + 3600, lambda: w.seen_t[tid] in DONE_VALUES)
            w.run_until(w.now + 300)
            t = w.tasks.get(tid)
            return t["status"], t["error_code"], len(w.execs[tid])
    finally:
        w.close()


def _one(seed):
    try:
        out = run_seed(seed)
        out.pop("trace")
        return out
    except Violation as e:
        return {"seed": seed, "violation": str(e)}


def percentiles(xs) -> dict:
    xs = sorted(xs)
    return {"n": len(xs), "p50": round(xs[len(xs) // 2], 1), "p95": round(xs[int(len(xs) * .95)], 1), "max": round(xs[-1], 1)}


def main():
    import argparse
    import multiprocessing
    import sys
    import time
    ap = argparse.ArgumentParser(description="Nexus 故障模擬器")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--seeds", help="起:迄（不含迄），例 0:2000")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--recovery", type=int, metavar="N")
    a = ap.parse_args()
    if a.recovery:
        print("離開 RUNNING（秒）：", percentiles([recovery_time(s) for s in range(a.recovery)]))
        return
    if a.seed is not None:
        r = run_seed(a.seed)
        if a.trace:
            print("\n".join(r["trace"]))
        print({k: v for k, v in r.items() if k != "trace"})
        return
    lo, hi = (int(x) for x in (a.seeds or "0:200").split(":"))
    t = time.time()
    with multiprocessing.Pool(a.jobs) as p:
        out = p.map(_one, range(lo, hi), chunksize=5)
    bad = [x for x in out if "violation" in x]
    for x in bad[:5]:
        print(x["violation"], "\n")
    good = [x for x in out if "violation" not in x]
    print(f"{len(out)} 個種子，{len(bad)} 個違反 {[x['seed'] for x in bad][:30]}，{time.time() - t:.0f} 秒")
    if good:
        ends = {}
        for x in good:
            for s in x["ends"]:
                ends[s] = ends.get(s, 0) + 1
        print("故障停止後多久全部結束（秒）：", percentiles([x["settle"] for x in good]))
        keys = ("tasks", "steps", "lost", "stale", "unknown", "returning_lost")
        print("合計：", {k: sum(x[k] for x in good) for k in keys}, "任務結局：", ends)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
