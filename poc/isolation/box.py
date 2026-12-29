"""
把一個程式放進 AppContainer 跑，拿得到它印的東西（實驗用，不接正式版）。

nexus/sandbox/appcontainer.py 只會「跑完看結束碼」；這裡多了：輸出管線、環境變數、只給容器看得到的資料夾。
結構和 Win32 宣告直接用那邊的，不重寫一份。
"""
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

from nexus.sandbox import appcontainer as A

HANDLE_LIST = 0x00020002            # PROC_THREAD_ATTRIBUTE_HANDLE_LIST：只繼承指定的 handle
STARTF_USESTDHANDLES = 0x100
CREATE_UNICODE_ENVIRONMENT = 0x400
GENERIC_READ, OPEN_EXISTING = 0x80000000, 3
FILE_SHARE_RW = 3


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


def _api():
    k32, adv, _ = A._api()
    H = ctypes.POINTER(wintypes.HANDLE)
    k32.CreatePipe.argtypes = [H, H, ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD]
    k32.CreatePipe.restype = wintypes.BOOL
    k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    k32.SetHandleInformation.restype = wintypes.BOOL
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    e = ctypes.WinDLL("userenv")
    e.GetAppContainerFolderPath.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    e.GetAppContainerFolderPath.restype = ctypes.c_long
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    return k32, adv, e


class Box(A.Container):
    """用完一定要 close()：會把加過的檔案權限拿掉、刪掉容器設定檔"""

    def __init__(self, name):
        self.granted = []
        super().__init__(name)
        self.profile = name
        self.k32b, self.advb, self.envb = _api()
        p = ctypes.c_void_p()
        if not self.advb.ConvertSidToStringSidW(self.sid, ctypes.byref(p)):
            raise A.ProbeError(f"拿不到容器的 SID 字串（{ctypes.get_last_error()}）")
        self.sid_text = ctypes.wstring_at(p.value)
        self.k32.LocalFree(p)
        q = ctypes.c_void_p()                       # …\\AppData\\Local\\Packages\\<名稱>\\AC，Windows 建容器時就開好、容器可讀寫
        self.folder = ""
        if self.envb.GetAppContainerFolderPath(self.sid_text, ctypes.byref(q)) >= 0 and q.value:
            self.folder = ctypes.wstring_at(q.value)
            ctypes.windll.ole32.CoTaskMemFree(q)

    def env_for(self, env, ws, where="profile"):
        """Windows 開容器裡的程式時，會把 LOCALAPPDATA、TEMP、TMP 改成
        <給它的 LOCALAPPDATA>\\Packages\\<名稱>\\AC（\\Temp），不管我們原本給什麼。那個位置不存在的話，
        單一 EXE 解壓縮會退回用「.」，python312.dll 就載入失敗（第一次 CI 就是這樣）。

        profile：給真的 LOCALAPPDATA，用 Windows 幫容器開好的資料夾，刪容器時一起刪（路徑也短）
        workspace：指到工作資料夾，自己先把位置開好；broken：照舊（重現問題用）"""
        env = dict(env)
        if where == "profile":
            if not self.folder:
                raise A.ProbeError("拿不到容器的資料夾")
            env["LOCALAPPDATA"] = os.environ["LOCALAPPDATA"]
            os.makedirs(os.path.join(self.folder, "Temp"), exist_ok=True)
        elif where == "workspace":
            env["LOCALAPPDATA"] = ws.tmp
            os.makedirs(os.path.join(ws.tmp, "Packages", self.profile, "AC", "Temp"), exist_ok=True)
        return env

    def _icacls(self, *args):
        exe = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "icacls.exe")
        p = subprocess.run([exe, *args], capture_output=True, creationflags=A.CREATE_NO_WINDOW, timeout=60)
        return p.returncode

    def allow(self, path, right):
        """right：RX（讀、執行）或 M（讀寫）。資料夾會連裡面一起。只動自己有權改的檔案，不需要系統管理員"""
        rule = f"*{self.sid_text}:" + ("(OI)(CI)" if os.path.isdir(path) else "") + f"({right})"
        rc = self._icacls(path, "/grant", rule, "/Q")
        if rc != 0:
            raise A.ProbeError(f"改不了檔案權限（icacls {rc}）")
        self.granted.append(path)

    def spawn_wait(self, args, *, cwd, env, job, timeout, net=True):
        """回傳 (結束碼, 輸出 bytes, 秒數)。stdout、stderr 走同一條管線。net=False：連網路也不給"""
        import msvcrt
        k = self.k32b
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        rd, wr = wintypes.HANDLE(), wintypes.HANDLE()
        if not k.CreatePipe(ctypes.byref(rd), ctypes.byref(wr), ctypes.byref(sa), 0):
            raise A.ProbeError(f"CreatePipe 失敗（{ctypes.get_last_error()}）")
        rd, wr = rd.value, wr.value
        k.SetHandleInformation(rd, 1, 0)                                  # 讀的那頭不給子程序
        nul = k.CreateFileW("NUL", GENERIC_READ, FILE_SHARE_RW, ctypes.byref(sa), OPEN_EXISTING, 0, None)
        sc = A.SECURITY_CAPABILITIES(self.sid, ctypes.cast(self.caps, ctypes.POINTER(A.SID_AND_ATTRIBUTES)), 1, 0) if net \
            else A.SECURITY_CAPABILITIES(self.sid, None, 0, 0)
        handles = (wintypes.HANDLE * 2)(wr, nul)
        size = ctypes.c_size_t(0)
        k.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        buf = (ctypes.c_byte * size.value)()
        if not k.InitializeProcThreadAttributeList(buf, 2, 0, ctypes.byref(size)):
            raise A.ProbeError(f"InitializeProcThreadAttributeList 失敗（{ctypes.get_last_error()}）")
        pi, out = A.PROCESS_INFORMATION(), []
        t0 = time.perf_counter()
        try:
            for attr, val in ((A.PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, sc), (HANDLE_LIST, handles)):
                if not k.UpdateProcThreadAttribute(buf, 0, attr, ctypes.byref(val), ctypes.sizeof(val), None, None):
                    raise A.ProbeError(f"UpdateProcThreadAttribute 失敗（{ctypes.get_last_error()}）")
            si = A.STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(A.STARTUPINFOEXW)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = nul, wr, wr
            si.lpAttributeList = ctypes.cast(buf, ctypes.c_void_p)
            pairs = sorted(env.items(), key=lambda x: x[0].upper())
            block = ctypes.create_unicode_buffer("".join(f"{a}={b}\0" for a, b in pairs) + "\0")
            flags = A.EXTENDED_STARTUPINFO_PRESENT | A.CREATE_SUSPENDED | A.CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
            if not k.CreateProcessW(args[0], line, None, None, True, flags, ctypes.cast(block, ctypes.c_void_p), cwd,
                                    ctypes.byref(si), ctypes.byref(pi)):
                raise A.ProbeError(f"開程序失敗（Windows 錯誤 {ctypes.get_last_error()}）")
            if not k.AssignProcessToJobObject(job.handle, pi.hProcess):
                k.TerminateProcess(pi.hProcess, 1)
                raise A.ProbeError(f"放不進 Job（{ctypes.get_last_error()}）")
            k.CloseHandle(wr)                                             # 我們這邊的寫入端要關掉，才讀得到結尾
            wr = None
            f = os.fdopen(msvcrt.open_osfhandle(rd, os.O_RDONLY), "rb")
            rd = None                                                     # 之後由 f 負責關

            def pump():
                with f:
                    out.append(f.read())
            reader = threading.Thread(target=pump, daemon=True)
            reader.start()
            k.ResumeThread(pi.hThread)
            if k.WaitForSingleObject(pi.hProcess, int(timeout * 1000)) != A.WAIT_OBJECT_0:
                job.terminate()
                k.WaitForSingleObject(pi.hProcess, 5000)
            code = wintypes.DWORD()
            k.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
            secs = time.perf_counter() - t0
            reader.join(10)
            return int(code.value), b"".join(out), secs
        finally:
            for h in (pi.hThread, pi.hProcess, wr, rd, nul):
                if h:
                    k.CloseHandle(h)
            k.DeleteProcThreadAttributeList(buf)

    def close(self):
        left = []
        for p in self.granted:
            if os.path.exists(p) and self._icacls(p, "/remove:g", f"*{self.sid_text}", "/Q") != 0:
                left.append(p)
        self.granted = left
        super().close()
        top = os.path.dirname(self.folder) if self.folder else ""
        self.folder_left = bool(top) and os.path.basename(top).lower() == self.profile.lower() and os.path.exists(top)
