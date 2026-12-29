"""CI 用：把 iso.exe 放到下載資料夾，用「基本使用者」權限開（runas /trustlevel:0x20000），等結果、寫成註解。"""
import json
import os
import shutil
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
src, base, out = sys.argv[1:4]
folder = os.path.join(os.environ["USERPROFILE"], "Downloads")
os.makedirs(folder, exist_ok=True)
exe, tmp = os.path.join(folder, "iso.exe"), os.path.join(folder, "iso-result.json")
shutil.copyfile(src, exe)
before = subprocess.run(["icacls", exe], capture_output=True).stdout
for p in (tmp, out):
    if os.path.exists(p):
        os.remove(p)
r = subprocess.run(["runas", "/trustlevel:0x20000", f"{exe} outer --base {base} --out {tmp}"], capture_output=True)
print("runas", r.returncode, r.stdout[-300:], r.stderr[-300:])
end = time.time() + 30 * 60
while not os.path.exists(tmp) and time.time() < end:
    time.sleep(2)
if not os.path.exists(tmp):
    print("::error title=隔離實驗::等不到結果（runas 可能沒開起來，或程式當掉）")
    sys.exit(1)
shutil.copyfile(tmp, out)
with open(out, encoding="utf-8") as f:
    d = json.load(f)
print(json.dumps(d, ensure_ascii=False, indent=1))
bad = list(d["bad"])
if d.get("admin"):
    bad.append("這次還是系統管理員權限，不能證明一般人能用")
if subprocess.run(["icacls", exe], capture_output=True).stdout != before:
    bad.append("EXE 的檔案權限跟原本不一樣（沒有還原）")


def note(kind, title, x):
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    print(f"::{kind} title={title}::" + s[:3500].replace("%", "%25").replace("\r", "").replace("\n", "%0A"))


note("notice", "環境", {k: d.get(k) for k in ("windows", "admin", "frozen", "boxed_no_grant")})
note("notice", "不隔離", d.get("plain", {}))
note("notice", "隔離", d.get("boxed", {}))
note("notice", "下載", {k: d.get(k) for k in ("hls_plain", "hls_boxed", "truststore_boxed")})
note("notice", "速度", {k: d.get(k) for k in ("speed", "slower_percent", "start_plain", "start_boxed")})
for b in bad[:4]:
    note("error", "沒過", b)
sys.exit(1 if bad else 0)
