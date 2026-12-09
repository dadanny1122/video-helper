#!/usr/bin/env python3
"""Video Helper Android PoC 量測（docs/mobile/01 §6、§8 A-12）

在「接著 Pixel 的電腦」上跑（USB 偵錯打開、adb 找得到手機）：
    python measure.py --url https://dadanny1122.github.io/video-helper/practice/ --seconds 60
會依序量三個 App（GeckoView PoC、WebView PoC、Firefox 對照），每個：
  1. 冷啟動時間（am start -W，量 3 次取中位數）
  2. 打開網址 → 請你在手機上按播放 → 量 N 秒內的
     - 記憶體：App 所有程序 PSS 加總（WebView 的網頁程序是系統 WebView 的獨立程序，另外列）
     - CPU：/proc/<pid>/stat 的 CPU 秒數差
     - 電量：batterystats 估算 mAh（用 dumpsys battery unplug 假裝沒充電；量完會還原）
     - 溫度
  3. APK 大小（手機上實際安裝的檔案）
結果印成表格，並存成 measure-<時間>.json。只用 adb，不連網、不讀其他 App 的資料。
"""
import argparse
import json
import re
import statistics
import subprocess
import sys
import time

APPS = {
    "gecko": ("io.github.dadanny1122.videohelper", "io.github.dadanny1122.videohelper/.MainActivity"),
    "webview": ("io.github.dadanny1122.videohelper.webview", "io.github.dadanny1122.videohelper.webview/io.github.dadanny1122.videohelper.MainActivity"),
    "firefox": ("org.mozilla.firefox", None),
}
WEBVIEW_PROC = re.compile(r"webview|chromium|sandboxed_process", re.I)


def adb(*a, check=True):
    r = subprocess.run(["adb", *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise SystemExit(f"adb {' '.join(a)} 失敗：{r.stderr.strip()}")
    return r.stdout


def sh(cmd):
    return adb("shell", cmd)


def installed(pkg):
    return f"package:{pkg}" in sh(f"pm list packages {pkg}")


def is_own(name, pkg):
    # 只算這個 App 自己的程序：名稱等於套件名，或「套件名:子程序」。
    # 不能用 startswith(pkg)：WebView 版套件名「….videohelper.webview」也以 Gecko 版的開頭。
    return name == pkg or name.startswith(pkg + ":")


def procs(pkg, with_webview):
    out = {}
    for line in sh("ps -A -o PID,NAME").splitlines()[1:]:
        p = line.split()
        if len(p) < 2:
            continue
        pid, name = p[0], p[1]
        if is_own(name, pkg) or (with_webview and WEBVIEW_PROC.search(name)):
            out[pid] = name
    return out


def pss_kb(pid):
    m = re.search(r"TOTAL PSS:\s*(\d+)", sh(f"dumpsys meminfo {pid}")) or re.search(r"TOTAL\s+(\d+)", sh(f"dumpsys meminfo {pid}"))
    return int(m.group(1)) if m else 0


def cpu_ticks(pid):
    s = sh(f"cat /proc/{pid}/stat 2>/dev/null").strip()
    if not s:
        return 0
    f = s.rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])   # utime + stime（從狀態欄位算起的第 14、15 欄）


def cold_start(component, url, pkg):
    times = []
    for _ in range(3):
        adb("shell", "am", "force-stop", pkg)
        time.sleep(1.5)
        if component:
            out = sh(f"am start -W -n {component} -a android.intent.action.VIEW -d '{url}'")
        else:
            out = sh(f"am start -W -a android.intent.action.VIEW -d '{url}' {pkg}")
        m = re.search(r"TotalTime:\s*(\d+)", out)
        if m:
            times.append(int(m.group(1)))
        time.sleep(4)
    return statistics.median(times) if times else None


def app_uid(pkg):
    # Android 17 的 dumpsys package 已經沒有 userId=，改用 list packages -U（要比對完整套件名）
    for line in sh(f"cmd package list packages -U {pkg}").splitlines():
        m = re.match(r"package:(\S+)\s+uid:(\d+)", line.strip())
        if m and m.group(1) == pkg:
            return int(m.group(2))
    m = re.search(r"(?:userId|appId)=(\d+)", sh(f"dumpsys package {pkg}"))
    return int(m.group(1)) if m else None


def battery_uid_mah(pkg):
    """回傳 (總 mAh, 用電池時的 mAh)。
    dumpsys batterystats 的格式（Android 17 實測）：
      UID u0a375: 1.89 bg: 0.768
          screen=1.12 cpu=0.664 … wifi=0.0849 wifi:bg=0.0849
          (on battery, screen on) screen=0.872 cpu=0.653 wifi=0.0771 …
          (not on battery, screen on) …
    「on battery」那幾行＝dumpsys battery unplug 之後的量測期間；把不含「:」的項目加起來。"""
    u = app_uid(pkg)
    if u is None:
        return None, None
    tag = f"u0a{u % 100000 - 10000}" if u % 100000 >= 10000 else str(u)
    lines = sh(f"dumpsys batterystats --charged {pkg}").splitlines()
    total, on_batt = None, None
    for i, line in enumerate(lines):
        m = re.match(rf"\s*UID {tag}:\s*([\d.]+)", line)
        if not m:
            continue
        total = float(m.group(1))
        for sub in lines[i + 1:]:
            if re.match(r"\s*UID ", sub) or not sub.startswith("    "):
                break
            if re.match(r"\s*\(on battery", sub):
                parts = re.findall(r"(\S+?)=([\d.]+)", sub.split(")", 1)[1])
                on_batt = round((on_batt or 0) + sum(float(v) for k, v in parts if ":" not in k), 4)
        break
    return total, on_batt


def temperature():
    m = re.search(r"temperature:\s*(\d+)", sh("dumpsys battery"))
    return int(m.group(1)) / 10 if m else None


def apk_size(pkg):
    total = 0
    for line in sh(f"pm path {pkg}").splitlines():
        path = line.replace("package:", "").strip()
        s = sh(f"stat -c %s '{path}'").strip()
        total += int(s) if s.isdigit() else 0
    return total


def measure(name, url, seconds, interactive):
    pkg, comp = APPS[name]
    if not installed(pkg):
        print(f"⏭ {name}：手機上沒裝 {pkg}，跳過")
        return None
    print(f"\n=== {name}（{pkg}）")
    r = {"app": name, "package": pkg, "apk_bytes": apk_size(pkg)}
    r["cold_start_ms_median"] = cold_start(comp, url, pkg)
    print(f"  冷啟動中位數：{r['cold_start_ms_median']} ms")
    if interactive:
        input("  👉 請在手機上按播放（或做要量的動作），按 Enter 開始量…")
    with_wv = name == "webview"
    ps = procs(pkg, with_wv)
    sh("dumpsys batterystats --reset")
    sh("dumpsys battery unplug")
    t0 = {pid: cpu_ticks(pid) for pid in ps}
    temp0 = temperature()
    time.sleep(seconds)
    ps2 = procs(pkg, with_wv)
    cpu = sum(max(0, cpu_ticks(pid) - t0.get(pid, 0)) for pid in ps2) / 100.0   # Linux 一般 100 ticks/秒
    mem = {ps2[pid]: pss_kb(pid) for pid in ps2}
    r["mah"], r["mah_on_battery"] = battery_uid_mah(pkg)
    sh("dumpsys battery reset")
    r.update({
        "seconds": seconds,
        "cpu_seconds": round(cpu, 2),
        "cpu_percent_one_core": round(100 * cpu / seconds, 1),
        "pss_kb_app": sum(v for k, v in mem.items() if k.startswith(pkg)),
        "pss_kb_webview_procs": sum(v for k, v in mem.items() if not k.startswith(pkg)),
        "processes": mem,
        "temp_start_c": temp0, "temp_end_c": temperature(),
        "vhmetrics": [json.loads(l.split("VHMetrics:", 1)[1]) for l in adb("logcat", "-d", "-s", "VHMetrics:I", check=False).splitlines() if "VHMetrics:" in l][-50:],
    })
    print(f"  記憶體 PSS：App {r['pss_kb_app'] / 1024:.0f} MB＋WebView 程序 {r['pss_kb_webview_procs'] / 1024:.0f} MB｜CPU {r['cpu_seconds']} 秒（單核 {r['cpu_percent_one_core']}%）｜電量估 {r['mah']} mAh｜溫度 {temp0}→{r['temp_end_c']}°C")
    adb("shell", "am", "force-stop", pkg)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://dadanny1122.github.io/video-helper/practice/")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--apps", default="gecko,webview,firefox")
    ap.add_argument("--no-prompt", action="store_true", help="不等你按播放（只量開網頁後閒置）")
    a = ap.parse_args()
    dev = [l for l in adb("devices").splitlines()[1:] if l.strip().endswith("device")]
    if len(dev) != 1:
        raise SystemExit("要剛好接一台手機（adb devices）")
    info = {"model": sh("getprop ro.product.model").strip(), "android": sh("getprop ro.build.version.release").strip(),
            "webview": re.search(r"versionName=(\S+)", sh("dumpsys package com.google.android.webview")) and
            re.search(r"versionName=(\S+)", sh("dumpsys package com.google.android.webview")).group(1),
            "url": a.url, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    adb("logcat", "-c", check=False)
    res = [m for m in (measure(n, a.url, a.seconds, not a.no_prompt) for n in a.apps.split(",")) if m]
    out = {"device": info, "results": res}
    fn = time.strftime("measure-%Y%m%d-%H%M%S.json")
    with open(fn, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"\n| App | APK MB | 冷啟動 ms | PSS MB（App＋WebView） | CPU 秒 | mAh（總／用電池時） |\n|---|---|---|---|---|---|")
    for r in res:
        print(f"| {r['app']} | {r['apk_bytes'] / 1048576:.1f} | {r['cold_start_ms_median']} | {r['pss_kb_app'] / 1024:.0f}＋{r['pss_kb_webview_procs'] / 1024:.0f} | {r['cpu_seconds']} | {r['mah']}／{r['mah_on_battery']} |")
    print(f"\n已存：{fn}（把這個檔的內容貼給 Claude 就好）")


if __name__ == "__main__":
    sys.exit(main())
