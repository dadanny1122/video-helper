"""
video.download 在節點上的接線（executor.run_video_download → SandboxRunner）。
用假的 SandboxRunner：不開子程序、不連網，哪個系統都能跑。沙箱本身由 test_sandbox_* 和 integration 測。
"""
import os
import threading
import time
import types

import pytest

from nexus.sandbox import runner as sandbox_runner
from nexus.worker import executor

URL = "https://www.xvideos.com/video.abc/x"
LIMIT = 12345                      # 任務允許的輸出大小
BUDGET = 60.0                      # 任務剩下的執行時間


class Fake:
    """假的 SandboxRunner：記下怎麼被叫的，回傳事先放好的結果"""

    def __init__(self):
        self.result, self.events = None, []
        self.built = self.task = self.kwargs = None

    def __call__(self, root, dest_dir, limits=None, extra_path=None):
        self.built = (root, dest_dir)
        return self

    def run(self, task, **kwargs):
        self.task, self.kwargs = task, kwargs
        for ev in self.events:
            kwargs["on_event"](ev)
        return self.result


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(sandbox_runner, "SandboxRunner", f)
    return f


class Cfg(dict):
    pass


@pytest.fixture
def ctx(tmp_path):
    progress = []
    c = executor.Ctx(time.monotonic() + BUDGET, threading.Event(), progress.append)
    c.cfg = Cfg(download_dir=str(tmp_path / "dl"))
    c.cfg.path = str(tmp_path / "worker.json")
    c.limits, c.seen = {"max_output_bytes": LIMIT}, progress
    return c


def result(status, **kw):
    return sandbox_runner.RunResult(status, **kw)


def test_success_passes_files_and_video_info_back(fake, ctx, tmp_path):
    f = {"name": "a.mp4", "size": 5, "sha256": "a" * 64, "path": str(tmp_path / "dl" / "a.mp4")}
    fake.result = result("succeeded", files=[f | {"extra": 1}],
                         result={"title": "片名", "site": "xvideos", "id": "abc", "height": 720, "secret": "x"})
    fake.events = [{"progress": 0.5}, {}]
    out = executor.run_video_download({"url": URL}, ctx)
    assert out == {"files": [f], "title": "片名", "site": "xvideos", "id": "abc", "height": 720}
    assert ctx.seen == [0.5, 0.0]
    assert fake.task == {"type": "video.download", "params": {"url": URL}}
    assert fake.built == (os.path.join(str(tmp_path), "sandbox"), str(tmp_path / "dl"))


def test_cancel_flag_time_left_and_size_limit_reach_the_sandbox(fake, ctx, monkeypatch):
    # 時鐘固定住：Windows 的 monotonic 一格約 16 毫秒，同一格裡算 (現在＋60)−現在 會因為浮點捨入變成 60.00000000000006
    monkeypatch.setattr(executor, "time", types.SimpleNamespace(monotonic=lambda: 1000.0))
    ctx.deadline = 1000.0 + BUDGET
    fake.result = result("succeeded")
    executor.run_video_download({"url": URL}, ctx)
    assert fake.kwargs["cancel"] is ctx.cancel                           # 同一個旗標，之後按取消沙箱才收得到
    assert fake.kwargs["max_output_bytes"] == LIMIT
    assert fake.kwargs["timeout"] == BUDGET


def test_failure_keeps_the_error_code_and_message(fake, ctx):
    fake.result = result("failed", code="NETWORK", message="連不上")
    with pytest.raises(executor.AdapterFailure) as e:
        executor.run_video_download({"url": URL}, ctx)
    assert e.value.code == "NETWORK" and str(e.value) == "連不上"


def test_cancelled_sandbox_is_reported_as_cancelled(fake, ctx):
    fake.result = result("cancelled", code="CANCELLED")
    with pytest.raises(executor.Cancelled):
        executor.run_video_download({"url": URL}, ctx)


def test_timed_out_sandbox_is_reported_as_timed_out(fake, ctx):
    fake.result = result("timed_out", code="TIMED_OUT")
    with pytest.raises(executor.TimedOut):                               # 不能變成一般失敗（Master 的重試規則不同）
        executor.run_video_download({"url": URL}, ctx)
