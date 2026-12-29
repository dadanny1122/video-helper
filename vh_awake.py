"""下載、聽寫的時候不讓電腦睡著（只擋睡眠，螢幕照常可以關）。

Windows 的 SetThreadExecutionState 是「跟著執行緒」的：開和關一定要在同一個執行緒呼叫
（電腦版一律在視窗的主執行緒）；程式結束或當掉時 Windows 會自己放開。其他系統什麼都不做。
擋不住使用者自己按睡眠、闔上蓋子，也不能把已經睡著的電腦叫醒。
"""
import ctypes
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001          # 不加 ES_DISPLAY_REQUIRED：螢幕可以關


def _win_api():
    if sys.platform != "win32":
        return None
    f = ctypes.windll.kernel32.SetThreadExecutionState
    f.argtypes, f.restype = [ctypes.c_uint], ctypes.c_uint
    return f


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def on_battery():
    """現在用電池嗎（查不到、桌上型電腦、其他系統都當成有插電）"""
    if sys.platform != "win32":
        return False
    st = _PowerStatus()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st))) and st.ACLineStatus == 0


class Keeper:
    def __init__(self, api="windows"):
        self.api = _win_api() if api == "windows" else api
        self.held = False

    def set(self, want):
        """要不要擋睡眠；狀態沒變就不呼叫。呼叫失敗（回 0）下次再試"""
        want = bool(want)
        if self.api and want != self.held and self.api(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0)):
            self.held = want
