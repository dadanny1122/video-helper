"""
虛擬時間的執行緒：讓真的節點程式（nexus/worker/executor.py＋uploader.py）跑在故障模擬器裡。
做法：每條都是真的執行緒，但一次只放行一條（接力棒）；time.sleep／Event.wait／join／連線都變成虛擬時間的事件，
所以同一個種子結果一樣。world 要有 at(delay, fn)、now、procs（list）、crash。
  Proc＝一次開機的程序：裡面的執行緒可以整批砍掉（當掉）或凍住（虛擬機暫停）。
"""
import threading
import types

RealThread, RealSemaphore = threading.Thread, threading.Semaphore


def _baton():
    """接力棒：一開始是鎖著的，release()＝交出去、acquire()＝等到拿到。比 Semaphore 快很多（切換很頻繁）"""
    lock = threading.Lock()
    lock.acquire()
    return lock


class Killed(BaseException):
    """程序沒了：在執行緒停住的地方丟出來。不是 Exception，正式程式的 except Exception 接不到"""


class Proc:
    def __init__(self, node):
        self.node, self.w = node, node.w
        self.threads, self.parked, self.frozen, self.was_frozen = [], [], False, False
        self.w.procs.append(self)

    def kill(self, keep=lambda t: False):
        for t in list(self.threads):
            if not keep(t):
                t.kill()

    def freeze(self):
        self.frozen = self.was_frozen = True

    def thaw(self):
        self.frozen = False
        parked, self.parked = self.parked, []
        for wake in parked:
            wake()


class Runtime:
    """一個世界一份：提供給正式程式用的假 time／threading"""
    def __init__(self, world):
        self.w, self.cur, self.starting = world, threading.local(), None
        rt = self

        class Thread(VThread):
            def __init__(self, target=None, args=(), name="", daemon=True):
                super().__init__(rt, target, args, name)

        class Event(VEvent):
            def __init__(self):
                super().__init__(rt)

        self.Thread, self.Event = Thread, Event
        self.time = types.SimpleNamespace(monotonic=lambda: world.now, time=lambda: world.now, sleep=self.sleep)
        self.threading = types.SimpleNamespace(Thread=Thread, Event=Event, Lock=threading.Lock, RLock=threading.RLock,
                                               Semaphore=RealSemaphore, local=threading.local)

    def current(self) -> "VThread | None":
        return getattr(self.cur, "t", None)

    def sleep(self, seconds):
        self.current().block(lambda wake: self.w.at(seconds, wake))


class VThread:
    def __init__(self, rt, target, args, name):
        self.rt, self.target, self.args, self.name = rt, target, args, name
        me = rt.current()
        self.proc = me.proc if me else rt.starting
        self.go, self.back = _baton(), _baton()
        self.dead = self.done = False
        self.value, self.tok, self.joiners, self.waits = None, 0, [], []

    def start(self):
        self.proc.threads.append(self)

        def main():
            self.go.acquire()
            self.rt.cur.t = self
            try:
                if not self.dead:
                    self.target(*self.args)
            except Killed:
                pass
            except BaseException as e:                  # 模擬器抓到違反規則、或測試程式自己壞了 → 帶回主執行緒丟出
                self.rt.w.crash = e
            self.done = True
            self.back.release()
        RealThread(target=main, daemon=True).start()
        self.rt.w.at(0, lambda: self.resume(None, 0))

    def is_alive(self):
        return not self.done

    def resume(self, value, tok):
        """只能從主執行緒（事件佇列）呼叫：放行這條，等它再停下來"""
        if self.done or tok != self.tok:
            return
        if self.proc.frozen:
            self.proc.parked.append(lambda: self.resume(value, tok))
            return
        self.tok += 1
        self.value = value
        self.go.release()
        self.back.acquire()
        if self.done:
            self.proc.threads.remove(self)
            for j in self.joiners:
                j()
        e, self.rt.w.crash = self.rt.w.crash, None
        if e:
            raise e

    def block(self, arm):
        """讓出：arm(wake) 安排什麼時候叫醒；回傳叫醒時給的值"""
        if self.dead:
            raise Killed
        tok = self.tok
        arm(lambda v=None: self.resume(v, tok))
        self.back.release()
        self.go.acquire()
        if self.dead:
            raise Killed
        return self.value

    def join(self, timeout=None):
        me = self.rt.current()
        if me is None or self.done:
            return

        def arm(wake):
            self.joiners.append(lambda: self.rt.w.at(0, wake))
            if timeout is not None:
                self.rt.w.at(timeout, wake)
        me.block(arm)

    def kill(self):
        if self.done:
            return
        self.dead = True
        self.tok += 1
        self.go.release()
        self.back.acquire()
        self.proc.threads.remove(self)


class VEvent:
    def __init__(self, rt):
        self.rt, self.flag, self.waiting = rt, False, []

    def is_set(self):
        return self.flag

    def clear(self):
        self.flag = False

    def set(self):
        self.flag = True
        waiting, self.waiting = self.waiting, []
        for wake in waiting:
            self.rt.w.at(0, wake)

    def wait(self, timeout=None):
        if self.flag:
            return True
        armed = []

        def arm(wake):
            armed.append(wake)
            self.waiting.append(wake)
            if timeout is not None:
                self.rt.w.at(timeout, wake)
        self.rt.current().block(arm)
        if armed[0] in self.waiting:
            self.waiting.remove(armed[0])
        return self.flag
