"""同一個資料夾只開一個電腦版視窗（T21）。只用標準庫：在載入下載器、視窗之前就要做完。

開兩個的話各自讀一份設定、紀錄、佇列、收件匣，後存的會把先存的蓋掉。
  claim()       開啟時搶鎖（Windows：具名 mutex；其他：檔案鎖）。程式當掉或被強制關掉，系統自己放開。
  搶不到        寫 show.signal 叫原本那個視窗跳出來，它收走（刪掉）了自己就結束。
                一直沒人收、鎖卻放開了（原本那個正在結束）→ 自己接手開起來。
不擋：--worker 節點、--selftest、--verify-self；沙箱子程序和更新小幫手在這之前就分出去了；
      更新時的交接（--after-update／--update-failed）等舊版放手，等不到也照開。
"""
import hashlib
import os
import sys
import time

SIGNAL = "show.signal"
ACK_WAIT = 10        # 秒：等原本那個視窗收走信號
HANDOFF_WAIT = 20    # 秒：更新交接時等舊版放手（小幫手 60 秒沒等到啟動成功就換回舊版，要比它短很多）
NO_LOCK = ("--worker", "--selftest", "--verify-self")
HANDOFF = ("--after-update", "--update-failed")
_held = None         # 留著＝鎖住


def data_dir():
    """設定、紀錄、日誌都放這裡（Windows：%APPDATA%\\VideoHelper）"""
    base = os.environ.get("VIDEO_HELPER_HOME")          # 測試時可以指定別的位置
    if not base:
        if sys.platform.startswith("win") and os.environ.get("APPDATA"):
            base = os.path.join(os.environ["APPDATA"], "VideoHelper")
        else:
            base = os.path.join(os.path.expanduser("~"), ".video_helper")
    os.makedirs(base, exist_ok=True)
    return base


def lock_name(folder):
    """Windows 的 mutex 名稱：帶資料夾位置的雜湊，不同的資料夾互不相干"""
    p = os.path.normcase(os.path.realpath(folder))
    return "Local\\VideoHelper-" + hashlib.sha256(p.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _try_lock(folder):
    """搶到回 True；別人拿著回 False。鎖本身壞掉（很少見）當成搶到：寧可多開，不能打不開"""
    global _held
    try:
        if sys.platform.startswith("win"):
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
            k.CreateMutexW.restype = wintypes.HANDLE
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            h = k.CreateMutexW(None, False, lock_name(folder))
            err = ctypes.get_last_error()
            if not h:
                return err != 5                     # 拒絕存取＝另一個（用系統管理員開的）拿著
            if err == 183:                          # ERROR_ALREADY_EXISTS
                k.CloseHandle(h)
                return False
            _held = h
            return True
        import errno
        import fcntl
        f = open(os.path.join(folder, "instance.lock"), "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            return e.errno not in (errno.EAGAIN, errno.EACCES)
        _held = f
        return True
    except Exception:
        return True


def _signal_path(folder):
    return os.path.join(folder, SIGNAL)


def take_show(folder=None):
    """原本那個視窗定時呼叫：有人叫我跳出來嗎？（收走信號＝回覆他「收到了」）"""
    try:
        os.remove(_signal_path(folder or data_dir()))
        return True
    except OSError:
        return False


def _ask_show(folder):
    if sys.platform.startswith("win"):
        try:                    # 剛被點開的這個程序才有權把視窗拉到最前面，把權利讓給原本那個
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:
            pass
    try:
        with open(_signal_path(folder), "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
        return True
    except OSError:
        return False


def claim(argv, ack_wait=ACK_WAIT, handoff_wait=HANDOFF_WAIT, sleep=time.sleep):
    """True＝照常啟動；False＝已經有一個了，叫它跳出來，自己結束"""
    if any(a in argv for a in NO_LOCK):
        return True
    try:
        folder = data_dir()
    except OSError:
        return True
    handoff = any(a in argv for a in HANDOFF)
    if _try_lock(folder):
        take_show(folder)                           # 上次當掉留下的信號
        return True
    asked = False if handoff else _ask_show(folder)
    end = time.monotonic() + (handoff_wait if handoff else ack_wait)
    while time.monotonic() < end:
        sleep(0.1)
        if asked and not os.path.exists(_signal_path(folder)):
            return False
        if _try_lock(folder):
            take_show(folder)
            return True
    return handoff


def bring_to_front():
    """把自己的視窗拉到最前面（縮小的先還原；藏起來的要先由呼叫端顯示）"""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = (proc, wintypes.LPARAM)
        u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u.IsWindowVisible.argtypes = u.IsIconic.argtypes = u.SetForegroundWindow.argtypes = (wintypes.HWND,)
        u.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
        found = []

        def each(h, _):
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == os.getpid() and u.IsWindowVisible(h):
                buf = ctypes.create_unicode_buffer(200)
                u.GetWindowTextW(h, buf, 200)
                if "Video Helper" in buf.value:
                    found.append(h)
            return True
        u.EnumWindows(proc(each), 0)
        for h in reversed(found):                   # 原本在最上面的（例如密碼框）最後處理，留在最上面
            if u.IsIconic(h):
                u.ShowWindowAsync(h, 9)             # SW_RESTORE：原本是最大化就回最大化
            flags = 0x0001 | 0x0002 | 0x4000        # NOSIZE | NOMOVE | ASYNCWINDOWPOS
            u.SetWindowPos(h, -1, 0, 0, 0, 0, flags)   # 先最上層再取消：沒拿到焦點也會蓋到別的視窗上面
            u.SetWindowPos(h, -2, 0, 0, 0, 0, flags)
            u.SetForegroundWindow(h)
    except Exception:
        pass
