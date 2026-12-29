"""同一個資料夾只開一個電腦版視窗（T21；真的開子程式、真的視窗，不連外面）：
python .github/one_window_test.py [只跑名字含這些字的題目…]

・連點 5 次只有 1 個視窗，第 2 次起把原視窗叫出來（縮小、縮到系統匣都要叫得回來）
・強制關掉後馬上能再開
・不能擋：--worker、沙箱子程序、--update-watchdog、更新時新舊版交接、不同的 VIDEO_HELPER_HOME

資料夾、設定全在暫存目錄；手機連動、瀏覽器連動關掉（不占真正在用的連接埠）。只認自己開的程序的視窗。
"""
# ruff: noqa: E501
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.environ.get("VH_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "video_helper_app.py")
WIN = sys.platform == "win32"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

if WIN:
    import ctypes
    from ctypes import wintypes
    U = ctypes.WinDLL("user32", use_last_error=True)
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    U.EnumWindows.argtypes = (PROC, wintypes.LPARAM)
    U.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    U.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    for _f in (U.IsWindowVisible, U.IsIconic):
        _f.argtypes = (wintypes.HWND,)
    U.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    U.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

procs = []


def ok(c, m):
    if not c:
        raise AssertionError(m)


class _Entry(ctypes.Structure if WIN else object):
    if WIN:
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("pri", ctypes.c_long),
                    ("flags", wintypes.DWORD), ("exe", ctypes.c_wchar * 260)]


def family(pids):
    """連子程序一起算（虛擬環境的 python.exe 只是跳板，視窗在它的子程序）"""
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Entry))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    snap, e, rows = k.CreateToolhelp32Snapshot(2, 0), _Entry(), []
    e.size = ctypes.sizeof(e)
    more = k.Process32FirstW(snap, ctypes.byref(e))
    while more:
        rows.append((e.pid, e.parent, e.exe.lower()))
        more = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return set(pids) | {pid for pid, parent, exe in rows if parent in pids and exe.startswith("python")}


def windows(*ps):
    """這些程序的主視窗（看得到的）"""
    pids = family({p.pid for p in ps if p.poll() is None})
    found = []

    def each(h, _):
        pid = wintypes.DWORD()
        U.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and U.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(200)
            U.GetWindowTextW(h, buf, 200)
            if buf.value.startswith("Video Helper v"):
                found.append(h)
        return True
    U.EnumWindows(PROC(each), 0)
    return found


def shown(*ps):
    return [h for h in windows(*ps) if not U.IsIconic(h)]


def until(cond, secs):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def new_home(**settings):
    home = tempfile.mkdtemp(prefix="vh-one-")
    st = dict({"setup_seen": True, "tray_always": False, "bridge_enabled": False, "link_enabled": False,
               "show_home": False, "download_dir": os.path.join(home, "dl"), "close_action": "下載中才詢問"}, **settings)
    with open(os.path.join(home, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    return home


def env_for(home):
    dead = "http://127.0.0.1:9"                      # 檢查更新之類的連線一律連不出去
    return dict(os.environ, VIDEO_HELPER_HOME=home, VH_NEXUS_ROOT=os.path.join(home, "nexus"), HOME=home,
                HTTP_PROXY=dead, HTTPS_PROXY=dead, http_proxy=dead, https_proxy=dead, PYTHONUTF8="1")


def start(home, *args):
    p = subprocess.Popen([sys.executable, APP, *(args or ["--classic"])], env=env_for(home),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append(p)
    return p


def first(home):
    p = start(home)
    ok(until(lambda: shown(p), 40), "第一個視窗沒有開起來")
    time.sleep(1)
    return p


def exits_quickly(p):
    t = time.time()
    ok(until(lambda: p.poll() is not None, 3), f"第 2 個 3 秒內沒有自己結束（視窗數 {len(windows(p))}）")
    ok(p.returncode == 0, f"第 2 個的結束代碼是 {p.returncode}")
    return time.time() - t


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def five_clicks_one_window():
    home = new_home()
    ps = [start(home) for _ in range(5)]             # 第一個還沒開好就又點了 4 次
    ok(until(lambda: shown(*ps), 40), "一個視窗都沒開起來")
    until(lambda: sum(p.poll() is None for p in ps) == 1, 15)
    time.sleep(3)
    alive = [p for p in ps if p.poll() is None]
    ok(len(alive) == 1 and len(windows(*ps)) == 1, f"連點 5 次：{len(alive)} 個程式、{len(windows(*ps))} 個視窗")
    for _ in range(4):
        exits_quickly(start(home))
    ok(len(windows(*ps, *procs[-4:])) == 1, "視窗多出來了")


@test
def second_click_restores_minimized():
    home = new_home()
    a = first(home)
    h = shown(a)[0]
    U.ShowWindow(h, 6)                               # SW_MINIMIZE
    ok(until(lambda: U.IsIconic(h), 5), "沒有縮小")
    b = start(home)
    ok(until(lambda: shown(a), 3), "3 秒內沒有把原本的視窗叫出來（縮小中）")
    exits_quickly(b)


@test
def second_click_restores_from_tray():
    home = new_home(close_action="一律縮到系統匣", tray_always=True)
    a = first(home)
    U.PostMessageW(shown(a)[0], 0x0010, 0, 0)        # WM_CLOSE → 縮到系統匣
    ok(until(lambda: not windows(a), 8), "沒有縮到系統匣")
    b = start(home)
    ok(until(lambda: shown(a), 3), "3 秒內沒有把原本的視窗叫出來（在系統匣）")
    exits_quickly(b)


@test
def killed_then_reopen():
    home = new_home()
    a = first(home)
    a.kill()
    a.wait(10)
    b = start(home)
    ok(until(lambda: shown(b), 40), "強制關掉後開不起來")


@test
def other_home_not_blocked():
    a = first(new_home())
    b = start(new_home())
    ok(until(lambda: shown(b), 40) and a.poll() is None, "不同資料夾的第二個開不起來")


@test
def helpers_not_blocked():
    """畫面開著時：節點、沙箱子程序、更新小幫手、自我檢查照樣能跑"""
    home = new_home()
    a = first(home)
    node = start(home, "--worker", "--headless")     # 沒配對過：一直在等，不會因為畫面開著就結束
    time.sleep(6)
    ok(node.poll() is None or node.returncode != 0, f"節點被擋掉了（{node.returncode}）")
    for args, want in ((["--update-watchdog", "not json"], 1),):   # 走到小幫手自己的程式才會是這個代碼
        p = start(home, *args)
        ok(until(lambda: p.poll() is not None, 20) and p.returncode == want, f"{args[0]} 被擋掉了（{p.returncode}）")
    sys.path.insert(0, ROOT)
    import vh_single
    for flag in ("--worker", "--selftest", "--verify-self"):
        r = subprocess.run([sys.executable, "-c", f"import vh_single,sys; sys.exit(0 if vh_single.claim(['x', {flag!r}]) else 5)"],
                           cwd=ROOT, env=env_for(home), timeout=30)
        ok(r.returncode == 0, f"{flag} 被擋掉了")
    ok(a.poll() is None and shown(a), "原本的視窗不見了")


@test
def update_handoff_waits_for_old():
    for flag, arg in (("--after-update", "1.0.0"), ("--update-failed", "9.9.9")):
        home = new_home()
        a = first(home)
        b = start(home, flag, arg, "--classic")
        time.sleep(4)
        ok(b.poll() is None, f"{flag}：舊版還沒關完，新版就自己結束了")
        a.kill()
        a.wait(10)
        ok(until(lambda: shown(b), 40), f"{flag}：舊版關掉後新版沒開起來")
        b.kill()
        b.wait(10)


@test
def update_handoff_never_blocked():
    home = new_home()
    a = first(home)
    b = start(home, "--after-update", "1.0.0", "--classic")
    ok(until(lambda: shown(b), 45), "舊版一直沒關：新版還是要開起來（不然會被換回舊版）")
    ok(a.poll() is None, "舊的被關掉了")


@test
def old_one_is_closing():
    """點下去的時候原本那個正在結束：它沒回應就放手了 → 新的接手開起來"""
    home = new_home()
    holder = subprocess.Popen([sys.executable, "-c", "import vh_single,time; vh_single.claim(['x']); print('held', flush=True); time.sleep(3)"],
                              cwd=ROOT, env=env_for(home), stdout=subprocess.PIPE, text=True)
    procs.append(holder)
    ok(holder.stdout.readline().strip() == "held", "鎖沒搶到")
    b = start(home)
    ok(until(lambda: shown(b), 40), "原本那個結束後，新的沒有開起來")


if __name__ == "__main__":
    if not WIN:
        print("只在 Windows 跑（要數視窗）")
        sys.exit(0)
    want = sys.argv[1:]
    failed = []
    run = [t for t in TESTS if not want or any(w in t.__name__ for w in want)]
    for t in run:
        t0 = time.time()
        try:
            t()
            print(f"PASS {t.__name__}（{time.time() - t0:.0f} 秒）", flush=True)
        except Exception as e:
            failed.append(t.__name__)
            print(f"FAIL {t.__name__}：{type(e).__name__}: {e}", flush=True)
            print(f"::error title=單一視窗::{t.__name__}：{e}", flush=True)
        finally:
            for p in procs:
                if p.poll() is None:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
                    p.wait(10)
            procs.clear()
    print(f"{len(run) - len(failed)}/{len(run)} 通過")
    sys.exit(1 if failed else 0)
