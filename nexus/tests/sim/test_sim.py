"""
M1 故障模擬（world.py）：
  ・一批固定種子都不能違反規則；同一個種子結果要一模一樣
  ・反向測試：把正式程式裡的保護拿掉，模擬器一定要抓得到（抓不到＝模擬器沒用）
  ・驗收數字：節點被強制關掉又回來，任務多久離開「執行中」；做完時 Master 關 30 秒／10 分鐘
節點跑的是正式版的 executor.py／uploader.py（虛擬時間的執行緒，見 vthreads.py）。
CI 只跑一小批（60 個隨機種子）；要跑多：python -m nexus.tests.sim.world --seeds 0:2000 --jobs 2
"""
import contextlib
import inspect
import re
import textwrap

import pytest

from nexus.tasks import dispatch
from nexus.tests.sim.world import (
    REPORT_DELAY,
    Violation,
    finish_while_master_down,
    percentiles,
    recovery_time,
    run_seed,
    work_time_while_master_down,
)
from nexus.worker.executor import Executor
from nexus.worker.outbox import Outbox

CI_SEEDS = 60
_batch = {}


def batch_seed(seed):
    """CI 那批種子，每個只跑一次（下面兩支測試共用）"""
    if seed not in _batch:
        _batch[seed] = run_seed(seed)                    # 違反會丟 Violation：訊息裡有種子、重跑指令、最後幾步
    return _batch[seed]


@contextlib.contextmanager
def without(cls, method, old, new):
    """改正式程式的原始碼（只在記憶體裡）：old 一定要剛好出現一次，程式改了、保護不見了，這裡就會先失敗"""
    raw = cls.__dict__[method]
    src = textwrap.dedent(inspect.getsource(getattr(cls, method)))
    assert src.count(old) == 1, f"{cls.__name__}.{method} 找不到要拿掉的保護：{old}"
    scope, code = {}, re.sub(r"^@staticmethod\n", "", src).replace(old, new)
    exec(compile(code, f"<{method} 拿掉保護>", "exec"), getattr(cls, method).__globals__, scope)
    setattr(cls, method, staticmethod(scope[method]) if isinstance(raw, staticmethod) else scope[method])
    try:
        yield
    finally:
        setattr(cls, method, raw)


D = dispatch.Dispatcher
# 名字 → (怎麼拿掉, 已知抓得到的種子)。先試已知的種子（快）；程式或劇本改了對不上，就從 0 開始找
_no_retry_light = 'light = etype == "PROGRESS"'
_quiet = "quiet_until[0] = time.monotonic() + max(10.0, 10 * (time.monotonic() - t0))"
MUTANTS = {
    "outbox 不存檔": (lambda: without(Outbox, "_save", "self._unsaved = False", "os.remove(self.path); self._unsaved = False"), (19, 29)),
    "心跳不報還沒送到的": (lambda: without(Executor, "reported_ids", "self.outbox.task_ids()", "[]"), (10, 29)),
    "不看寬限": (lambda: without(D, "_lost_on_node", "< RECONCILE_GRACE_SECONDS", "< 0"), (4, 27)),
    "只看一次、舊心跳也算": (lambda: without(
        D, "_idle_beats", "if len(beats) < 2",
        "if beats:\n        return None if t['task_id'] in beats[-1][2] else _now()\n    if len(beats) < 2"), (29, 50)),
    "不檢查 attempt 是否過期": (lambda: without(D, "event", 'if t["current_attempt_id"] != a["attempt_id"]:', "if False:"), (144, 202)),
    "舊節點也自動重試": (lambda: without(D, "_keeps_results", "seen = [", "return True\n    seen = ["), (4, 90)),
    "不管節點中途更新過版本": (lambda: without(D, "_keeps_results", 'seen.append(json.loads(r[0]).get("previous"))', "pass"), (510, 731)),
    "失聯後忘記使用者按過取消": (lambda: without(D, "_lose_tasks", '{"error_code": CANCEL_REQUESTED}', "{}"), (416, 417)),
    "傳回中暫停、恢復後不接回": (lambda: without(D, "_was_returning", "rows = ", "return False\n    rows = "), (10, 12)),
    # 下面兩個改的是節點程式（真的 executor.py）：規則⑦要抓得到
    "進度回報跟其他回報一樣重試（拿掉 #119）": (lambda: without(Executor, "_sender", _no_retry_light, "light = False"), (0, 3)),
    "送不出去不歇一陣（#119 的後半）": (lambda: without(Executor, "_sender", _quiet, "pass"), (0, 3)),
}


@pytest.mark.parametrize("start", range(0, CI_SEEDS, 20))
def test_random_faults_never_break_the_rules(start):
    for seed in range(start, start + 20):
        batch_seed(seed)


def test_suspend_while_returning_is_really_exercised():
    """傳回中被暫停（UPLOADING → UNKNOWN）要真的走得到，不然上面的 0 違反不代表什麼"""
    assert sum(batch_seed(s)["returning_lost"] for s in range(CI_SEEDS)) >= 2


@pytest.mark.parametrize("name", [n for n in MUTANTS if "#119" in n])
def test_slow_reporting_is_caught_by_the_delay_rule(name):
    """不能只是「有東西違反」：要是規則⑦抓到的，而且 CI 這批種子裡就抓得到"""
    with MUTANTS[name][0]():
        for seed in range(CI_SEEDS):
            try:
                run_seed(seed)
            except Violation as e:
                assert e.rule == "⑦", str(e)
                return
    pytest.fail(f"拿掉「{name}」，{CI_SEEDS} 個種子都沒抓到")


@pytest.mark.parametrize("down", [30, 600])
def test_master_down_does_not_slow_the_work(down):
    """#119 原本的情況：10 秒的工作，Master 關著，曾經拖到 123 秒"""
    for seed in range(5):
        assert work_time_while_master_down(seed, down) <= 10 + REPORT_DELAY


def test_without_the_119_fix_the_10_second_job_drags():
    remove = MUTANTS["進度回報跟其他回報一樣重試（拿掉 #119）"][0]
    with remove(), pytest.raises(Violation) as e:
        work_time_while_master_down(0, 600)
    assert e.value.rule == "⑦"


def test_same_seed_same_result():
    a, b = run_seed(7), run_seed(7)
    assert a["digest"] == b["digest"] and a["trace"] == b["trace"] and run_seed(8)["digest"] != a["digest"]


@pytest.mark.parametrize("name", MUTANTS)
def test_removing_a_protection_is_caught(name):
    remove, known = MUTANTS[name]
    with remove():
        for seed in (*known, *range(150)):
            try:
                run_seed(seed)
            except Violation as e:
                assert f"--seed {seed} --trace" in str(e)          # 看得出怎麼重跑
                break
        else:
            pytest.fail(f"拿掉「{name}」，150 個種子都沒抓到")
    run_seed(seed)                                       # 保護放回去，同一個種子就沒事


def test_killed_node_recovery_time():
    """驗收 1：≤ 75 秒（正式的 10 秒心跳、45 秒寬限；修之前是執行上限 7200＋15 秒）"""
    p = percentiles([recovery_time(s) for s in range(40)])
    assert p["max"] <= 75, p


def test_before_the_fix_it_took_two_hours(monkeypatch):
    monkeypatch.setattr(dispatch.Dispatcher, "_reconcile", lambda self: [])
    assert 7000 < recovery_time(1) < 7300


@pytest.mark.parametrize("down", [30, 600])
@pytest.mark.parametrize("kind", ["test.sleep", "test.file"])
def test_finish_while_master_is_down(down, kind):
    """驗收 2。第二種：執行上限很短，Master 回來時早就「超過上限」了，也要先等節點補送，不能直接判逾時"""
    for seed in range(5):
        for opts in ({}, {"max_runtime_seconds": 25}):
            status, runs, _ = finish_while_master_down(seed, down, kind, **opts)
            assert (status, runs) == ("SUCCEEDED", 1), (seed, opts)


def test_without_boot_grace_the_finished_work_is_thrown_away(monkeypatch):
    monkeypatch.setattr(dispatch, "BOOT_GRACE_SECONDS", 0)
    assert finish_while_master_down(0, 100, max_runtime_seconds=25)[0] == "FAILED"
