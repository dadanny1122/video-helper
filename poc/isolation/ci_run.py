"""CI 用：把 iso.exe 放到下載資料夾，用「基本使用者」權限開（runas /trustlevel:0x20000），等結果、寫成註解。"""
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")


def note(kind, title, x):
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    print(f"::{kind} title={title}::" + s[:3500].replace("%", "%25").replace("\r", "").replace("\n", "%0A"))


def summary(folder):
    """10 次合在一起看速度：每一對（同一輪的隔離、不隔離）算比值，取中位數；附 95% 區間"""
    pairs, cpus, ok = [], [], 0
    files = [os.path.join(d, f) for d, _, fs in os.walk(folder) for f in fs if f.endswith(".json")]
    for p in files:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        ok += not d.get("bad")
        for key, out in (("speed", pairs), ("cpu", cpus)):
            for a, b in zip(d.get(key, {}).get("plain", []), d.get(key, {}).get("boxed", [])):
                if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0:
                    out.append(b / a)

    def stat(x):
        if not x:
            return None
        rnd = random.Random(1)
        boot = sorted(statistics.median(rnd.choices(x, k=len(x))) for _ in range(4000))
        return {"慢多少%": round((statistics.median(x) - 1) * 100, 1), "95%區間": [round((boot[i] - 1) * 100, 1) for i in (100, 3899)],
                "幾對": len(x)}
    r = {"幾份結果": len(files), "全部符合": ok, "下載時間": stat(pairs), "CPU 時間": stat(cpus)}
    good = len(files) == 10 and ok == 10 and pairs and r["下載時間"]["慢多少%"] <= 10
    note("notice" if good else "error", "總結", r)
    return 0 if good else 1


if sys.argv[1] == "summary":
    sys.exit(summary(sys.argv[2]))
src, base, out = sys.argv[1:4]
folder = os.path.join(os.environ["USERPROFILE"], "Downloads")
os.makedirs(folder, exist_ok=True)
exe, tmp = os.path.join(folder, "iso.exe"), os.path.join(folder, "iso-result.json")
shutil.copyfile(src, exe)
files = set(os.listdir(folder))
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
if set(os.listdir(folder)) - files - {os.path.basename(tmp)}:
    bad.append("下載資料夾多了東西沒刪掉")


note("notice", "環境", {k: d.get(k) for k in ("windows", "admin", "frozen", "copy", "acl", "temp", "used")})
note("notice", "不隔離", d.get("plain", {}))
note("notice", "隔離", d.get("boxed", {}))
note("notice", "下載", {k: d.get(k) for k in ("hls_plain", "hls_boxed", "truststore_boxed", "ffmpeg_only")})
note("notice", "速度", {k: d.get(k) for k in ("speed", "cpu", "slower_percent", "start_plain", "start_boxed")})
for b in bad[:5]:
    note("error", "沒過", b)
sys.exit(1 if bad else 0)
