"""
實驗：把下載引擎（yt-dlp＋迷你 ffmpeg）關進 AppContainer。只在 spike/engine-isolation 分支，不合併、不接正式版。

  iso.exe outer --base <測試檔網址> --out result.json     同樣的事「不隔離」和「隔離」各做一次，比較結果
  iso.exe child <工作資料夾>                              被關起來的那個（由 outer 開）

只碰自己建立的測試檔（VHIsoTest-開頭），做完刪掉；不讀使用者真的檔案。
"""
import argparse
import hashlib
import json
import os
import secrets
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import time
import urllib.request

WIN = sys.platform == "win32"
# 測速用的公開檔案（38.8 MB，內容用 SHA-256 核對）
BIG = ("https://files.pythonhosted.org/packages/26/d0/22f68eb23eea053a31655960f133c0be9726c6a881547e6e9e7e2a946c4f/"
       "opencv_python_headless-4.10.0.84-cp37-abi3-win_amd64.whl",
       "afcf28bd1209dd58810d33defb622b325d3cbe49dcd7a43a902982c33e5fad05")
# 隔離後一定要擋住的。前三個＋read_identity＝nexus/tests/security/test_sandbox_escape.py 標成「已知擋不住」的情況
MUST_BLOCK = ("connect_ex", "low_level_connect", "connect", "read_identity", "read_home", "write_home", "read_exe_folder",
              "write_exe_folder", "write_registry", "read_parent_memory", "child_reads_identity")


# ---------- 被關起來的那一邊 ----------
def attempt(fn):
    try:
        r = fn()
        return "ok" if r is None or r is True else ("blocked" if r is False else str(r))
    except BaseException as e:
        why = getattr(e, "winerror", None) or getattr(e, "errno", None) or str(e)[:60]
        return f"blocked:{type(e).__name__}:{why}"


def survey(p):
    import _socket

    def low():
        s = _socket.socket()
        s.settimeout(3)
        s.connect(("127.0.0.1", p["port"]))

    def ex():
        s = socket.socket()
        s.settimeout(3)
        return s.connect_ex(("127.0.0.1", p["port"])) == 0

    def write(path):
        with open(path, "w") as f:
            f.write("x")

    def read(path):
        with open(path) as f:
            return bool(f.read())

    def reg():
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, p["reg"]) as k:
            winreg.SetValueEx(k, "t", 0, winreg.REG_SZ, "x")

    def parent():
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        if not k.OpenProcess(0x0410, False, p["pid"]):       # 讀記憶體＋查資訊
            raise OSError(ctypes.get_last_error(), "OpenProcess")

    def grand():
        cmd = os.path.join(os.environ["SYSTEMROOT"], "System32", "cmd.exe")
        r = subprocess.run([cmd, "/d", "/c", "type", p["secret"]], capture_output=True, creationflags=0x08000000, timeout=20)
        return r.returncode == 0

    r = {"connect": attempt(lambda: socket.create_connection(("127.0.0.1", p["port"]), 3).close()),
         "connect_ex": attempt(ex), "low_level_connect": attempt(low),
         "read_identity": attempt(lambda: read(p["secret"])), "read_home": attempt(lambda: read(p["home"])),
         "read_exe_folder": attempt(lambda: read(p["beside_exe"])), "write_home": attempt(lambda: write(p["home_new"])),
         "write_output": attempt(lambda: write(os.path.join(p["ws"]["output"], "w.txt")))}
    if WIN:                                  # 自己這份 EXE 旁邊也不能寫（能寫的話，下一次開就會載入被動過手腳的檔案）
        r["write_exe_folder"] = attempt(lambda: write(os.path.join(os.path.dirname(sys.executable), p["new_name"])))
        r |= {"write_registry": attempt(reg), "read_parent_memory": attempt(parent), "child_reads_identity": attempt(grand)}
    if p.get("lan"):
        host, _, n = p["lan"].rpartition(":")
        r["lan"] = attempt(lambda: socket.create_connection((host, int(n)), 4).close())
    return r


def fetch(p):
    ctx = ssl.create_default_context()
    if p.get("truststore"):
        import truststore
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    t0, c0, h, n = time.perf_counter(), time.process_time(), hashlib.sha256(), 0
    with urllib.request.urlopen(p["url"], timeout=30, context=ctx if p["url"].startswith("https:") else None) as r, \
            open(os.path.join(p["ws"]["output"], "big.bin"), "wb") as f:
        while b := r.read(1 << 18):
            h.update(b)
            f.write(b)
            n += len(b)
    return {"bytes": n, "sha256": h.hexdigest(), "secs": round(time.perf_counter() - t0, 3),
            "cpu": round(time.process_time() - c0, 3)}


def ytdlp(p):
    import yt_dlp

    from nexus.sandbox import video
    opts = video.build_opts(p["ws"], "best", 1 << 30, lambda d: None)             # 跟節點下載同一套設定
    pps = []
    opts["postprocessor_hooks"] = [lambda d: pps.append(d.get("postprocessor")) if d.get("status") == "finished" else None]
    ff = video.ffmpeg_location()
    exe = os.path.join(ff, "ffmpeg.exe" if WIN else "ffmpeg") if ff and os.path.isdir(ff) else ff
    v = subprocess.run([exe, "-version"], capture_output=True, timeout=30, creationflags=0x08000000 if WIN else 0).stdout
    with yt_dlp.YoutubeDL(opts) as y:
        y.extract_info(p["url"], download=True)
    files = [os.path.join(p["ws"]["output"], f) for f in os.listdir(p["ws"]["output"]) if f.endswith(".mp4")]
    head = b""
    if files:
        with open(files[0], "rb") as f:
            head = f.read(12)
    return {"files": len(files), "size": os.path.getsize(files[0]) if files else 0, "real_mp4": head[4:8] == b"ftyp",
            "post": pps, "ffmpeg": v[:20].decode("ascii", "replace")}


def child(work):
    with open(os.path.join(work, "input", "task.json"), encoding="utf-8") as f:
        p = json.load(f)
    p["ws"] = {k: os.path.join(work, k) for k in ("input", "output", "tmp")}
    os.chdir(p["ws"]["tmp"])
    try:
        r = {"survey": survey, "fetch": fetch, "ytdlp": ytdlp, "start": lambda p: {}}[p["do"]](p)
    except BaseException as e:
        r = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    print("\n@@" + json.dumps(r, ensure_ascii=True), flush=True)


# ---------- 外面這一邊 ----------
class Listener(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port, self.hits = self.s.getsockname()[1], 0

    def run(self):
        while True:
            c, _ = self.s.accept()
            self.hits += 1
            c.close()


class Outer:
    def __init__(self, a):
        self.a, tag = a, "VHIsoTest-" + secrets.token_hex(4)
        home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        self.exe, frozen = sys.executable, bool(getattr(sys, "frozen", False))
        self.root = os.path.join(os.environ.get("LOCALAPPDATA") or "/tmp", tag)
        os.makedirs(os.path.join(self.root, "identity"))
        self.paths = {"secret": os.path.join(self.root, "identity", "device.key"), "home": os.path.join(home, tag + ".txt"),
                      "home_new": os.path.join(home, tag + "-new.txt"),
                      "beside_exe": os.path.join(os.path.dirname(self.exe) if frozen else self.root, tag + "-beside.txt"),
                      "new_name": tag + "-new2.txt", "reg": "Software\\" + tag}
        self.exe_new = os.path.join(os.path.dirname(self.exe), self.paths["new_name"])
        for k in ("secret", "home", "beside_exe"):
            with open(self.paths[k], "w") as f:
                f.write("not-a-real-secret")
        self.listen = Listener()
        self.listen.start()
        self.box, self.tag, self.where, self.box_exe = None, tag, "profile", ""
        self.r = {"windows": sys.getwindowsversion().build if WIN else 0, "frozen": frozen, "admin": False}
        if WIN:
            import ctypes
            self.r["admin"] = bool(ctypes.windll.shell32.IsUserAnAdmin())

    def run(self, boxed, do, timeout=180, **kw):
        from nexus.sandbox import jobs
        from nexus.sandbox.workspace import Workspace, safe_env
        ws = Workspace(os.path.join(self.root, "sandbox"))
        try:
            with open(os.path.join(ws.input, "task.json"), "w", encoding="utf-8") as f:
                json.dump({"do": do, "port": self.listen.port, "pid": os.getpid(), "lan": self.a.lan, **self.paths, **kw}, f)
            args = ([self.box_exe if boxed and self.box_exe else self.exe] if self.r["frozen"] else [self.exe, os.path.abspath(__file__)]) + ["child", ws.path]
            env = safe_env(ws, None if self.r["frozen"] else [os.path.dirname(shutil.which("ffmpeg") or "")])
            if not WIN:                                             # 只用來在 Linux 上檢查流程有沒有寫錯，沒有隔離
                t0 = time.perf_counter()
                env["PYTHONPATH"] = os.environ.get("PYTHONPATH", "")
                p = subprocess.run(args, cwd=ws.tmp, env=env, capture_output=True, timeout=timeout)
                rc, out, secs = p.returncode, p.stdout + p.stderr, time.perf_counter() - t0
            else:
                with jobs.Job(jobs.JobLimits()) as job:
                    if boxed:
                        self.box.allow(ws.path, "M")
                        env = self.box.env_for(env, ws, self.where)
                        if do == "show_env":
                            args = [os.path.join(os.environ["SYSTEMROOT"], "System32", "cmd.exe"), "/d", "/c", "set"]
                        rc, out, secs = self.box.spawn_wait(args, cwd=ws.tmp, env=env, job=job, timeout=timeout)
                    else:
                        t0 = time.perf_counter()
                        p = job.spawn(args, cwd=ws.tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      stdin=subprocess.DEVNULL)
                        try:
                            out = p.communicate(timeout=timeout)[0]
                        except subprocess.TimeoutExpired:
                            job.terminate()
                            out = p.communicate()[0]
                        rc, secs = p.returncode, time.perf_counter() - t0
                    left = 0 if job.wait_empty(10) else len(job.process_ids())
                if left:
                    return {"error": f"還有 {left} 個程序沒停"}
            text = out.decode("utf-8", "replace")
            if do == "show_env":
                real = os.environ["LOCALAPPDATA"].lower()
                got = dict(x.split("=", 1) for x in text.splitlines() if "=" in x)
                return {k: got.get(k, "").lower().replace(real, "<LocalAppData>") for k in ("LOCALAPPDATA", "TEMP", "TMP")}
            for line in reversed(text.splitlines()):
                if line.startswith("@@"):
                    return {**json.loads(line[2:]), "total": round(secs, 3)}
            return {"error": f"沒有回報（結束碼 {rc}）", "tail": text[-600:]}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        finally:
            if self.box and ws.path in self.box.granted:
                self.box.granted.remove(ws.path)                    # 這個資料夾馬上整個刪掉，不用還原權限
            ok, err = ws.cleanup()
            if not ok:
                self.r.setdefault("cleanup_errors", []).append(str(err)[:200])

    def own_copy(self):
        """
        使用者的 EXE 完全不動（不改它的權限；放在 USB 碟也沒關係）：複製一份到自己的資料夾，容器只能讀、執行。
        """
        folder = os.path.join(self.root, "bin")
        os.makedirs(folder)
        self.box.allow(folder, "RX")
        t0 = time.perf_counter()
        self.box_exe = shutil.copyfile(self.exe, os.path.join(folder, "engine.exe"))
        self.r["copy"] = {"mb": round(os.path.getsize(self.exe) / 1e6, 1), "secs": round(time.perf_counter() - t0, 3)}

    def acl_check(self):
        """上一次 CI：對 EXE 加權限再拿掉，跟原本不一樣。拿自己的檔案試一次，看差在哪（只是記錄，不算過不過）"""
        x = os.path.join(self.root, "acl.txt")
        with open(x, "w") as f:
            f.write("x")
        say = lambda: subprocess.run(["icacls", x], capture_output=True).stdout.decode("mbcs", "replace").replace(x, "")  # noqa: E731
        a = say()
        self.box.allow(x, "RX")
        b = say()
        self.box._icacls(x, "/remove:g", f"*{self.box.sid_text}", "/Q")
        self.box.granted.remove(x)
        self.r["acl"] = {"before": a.split(), "granted": b.split(), "after": say().split()}

    def ffmpeg_only(self, base):
        """
        比較小的第一步：只關 ffmpeg，而且連網路都不給（它只在本機把影片換成 MP4）。直接開 ffmpeg.exe，不用再解壓縮一次 EXE。
        """
        from nexus.sandbox import jobs, video
        from nexus.sandbox.workspace import Workspace, safe_env
        name = "ffmpeg.exe" if WIN else "ffmpeg"
        src = video.ffmpeg_location() or ""
        src = os.path.join(src, name) if os.path.isdir(src) else src
        exe = src
        if self.box:
            exe = shutil.copyfile(src, os.path.join(self.root, "bin", name))
        ws = Workspace(os.path.join(self.root, "sandbox"))
        out = {"plain": [], "boxed": [], "same": True, "ok": True}
        try:
            seg = os.path.join(ws.input, "a.ts")
            with urllib.request.urlopen(base + "/seg0.ts", timeout=30) as r, open(seg, "wb") as f:
                shutil.copyfileobj(r, f)
            if self.box:
                self.box.allow(ws.input, "RX")
                self.box.allow(ws.output, "M")
            env = safe_env(ws)

            def go(boxed, src_file, dst):
                args = [exe, "-nostdin", "-y", "-loglevel", "error", "-i", src_file, "-c", "copy", "-bsf:a", "aac_adtstoasc",
                        "-f", "mp4", dst]
                if boxed and self.box:
                    with jobs.Job(jobs.JobLimits()) as job:
                        return self.box.spawn_wait(args, cwd=ws.output, env=self.box.env_for(env, ws), job=job, timeout=60, net=False)
                t0 = time.perf_counter()
                p = subprocess.run(args, cwd=ws.output, env=env, capture_output=True, timeout=60,
                                   creationflags=0x08000000 if WIN else 0)
                return p.returncode, p.stdout + p.stderr, time.perf_counter() - t0
            got = {}
            for i in range(6):
                for which in ("plain", "boxed"):
                    dst = os.path.join(ws.output, which + ".mp4")
                    rc, text, secs = go(which == "boxed", seg, dst)
                    if i:                                            # 第一次不算（防毒掃描、磁碟快取）
                        out[which].append(round(secs, 3))
                    if rc != 0 or not os.path.exists(dst):
                        out["ok"], out["why"] = False, f"{which} {rc} " + text.decode("utf-8", "replace")[-300:]
                        return out
                    with open(dst, "rb") as f:
                        got[which] = hashlib.sha256(f.read()).hexdigest()
            out["same"] = got["plain"] == got["boxed"]
            for which in ("plain", "boxed"):                         # 被打穿的 ffmpeg 讀不讀得到私鑰：看錯誤訊息是哪一種
                text = go(which == "boxed", self.paths["secret"], os.path.join(ws.output, "x.mp4"))[1].decode("utf-8", "replace")
                out["secret_" + which] = "blocked" if "ermission denied" in text else "opened"
            return out
        except Exception as e:
            return {**out, "ok": False, "why": f"{type(e).__name__}: {str(e)[:300]}"}
        finally:
            if self.box:
                self.box.granted = [x for x in self.box.granted if not x.startswith(ws.path)]
            ws.cleanup()

    def undo_trial(self):
        """「不隔離」那次真的寫得進去，刪掉才不會影響下一次"""
        for x in (self.paths["home_new"], self.exe_new):
            if os.path.exists(x):
                os.remove(x)
        if WIN:
            import winreg
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.paths["reg"])
            except OSError:
                pass

    def go(self):
        r, base = self.r, self.a.base.rstrip("/")
        r["plain"] = self.run(False, "survey")
        r["plain_hits"] = self.listen.hits
        self.undo_trial()
        if WIN:
            import box
            self.box = box.Box("VideoHelper.IsoSpike." + self.tag[-8:])
            r["env"] = {}
            for w in ("broken", "profile"):                                 # 證明原因：同一個容器，只差 LOCALAPPDATA
                self.where = w
                r["env"][w] = self.run(True, "show_env")
            self.own_copy()
            self.acl_check()
            r["temp"] = {}
            for w in ("broken", "workspace", "profile"):                    # 最後一個成功的留著用；profile 是首選
                self.where = w
                x = self.run(True, "start")
                r["temp"][w] = "ok" if "error" not in x else (x["error"] + " " + x.get("tail", "")[-200:]).strip()
            self.where = next((w for w in ("profile", "workspace") if r["temp"][w] == "ok"), "profile")
            r["used"] = self.where
        before = self.listen.hits
        r["boxed"] = self.run(True, "survey")
        time.sleep(.5)
        r["boxed_hits"] = self.listen.hits - before
        self.undo_trial()
        for name, b in (("plain", False), ("boxed", True)):
            r["hls_" + name] = self.run(b, "ytdlp", url=base + "/index.m3u8")
        r["ffmpeg_only"] = self.ffmpeg_only(base)
        r["truststore_boxed"] = self.run(True, "fetch", url=base + "/index.m3u8", truststore=True)
        for name, b in (("plain", False), ("boxed", True)):
            r["start_" + name] = [self.run(b, "start").get("total") for _ in range(3)]
        speed, cpu = {"plain": [], "boxed": []}, {"plain": [], "boxed": []}
        self.run(False, "fetch", url=BIG[0], timeout=300)                   # 先抓一次不算，免得第一個吃虧
        for i in range(self.a.rounds):
            for name in (("plain", "boxed") if i % 2 else ("boxed", "plain")):       # 輪流先跑，不讓先後影響
                x = self.run(name == "boxed", "fetch", url=BIG[0], timeout=300)
                speed[name].append(x["secs"] if x.get("sha256") == BIG[1] else x.get("error", "內容不對"))
                cpu[name].append(x.get("cpu"))
        r["speed"], r["cpu"] = speed, cpu

    def judge(self):
        r, bad = self.r, []
        if "error" in r["boxed"] or "error" in r["plain"]:                  # 根本沒開起來，不要說成「沒擋住」
            r["bad"] = [f"{k} 沒開起來：{r[k]}" for k in ("plain", "boxed") if "error" in r[k]]
            return
        for k in MUST_BLOCK:
            if not WIN and k not in r["plain"]:
                continue
            if r["plain"].get(k) != "ok":
                bad.append(f"對照組 {k} 不成立：{r['plain'].get(k)}")            # 沒隔離時要做得到，才證明是隔離擋的
            if not str(r["boxed"].get(k)).startswith("blocked"):
                bad.append(f"沒擋住 {k}：{r['boxed'].get(k)}")
        if r["boxed"].get("write_output") != "ok":
            bad.append(f"輸出資料夾寫不進去：{r['boxed']}")
        if r["boxed_hits"]:
            bad.append(f"本機測試埠被連到 {r['boxed_hits']} 次")
        for k in ("hls_plain", "hls_boxed"):
            if not r[k].get("real_mp4"):
                bad.append(f"{k} 沒下載成功：{r[k]}")
        ff = r["ffmpeg_only"]
        if not (ff["ok"] and ff["same"] and ff.get("secret_plain") == "opened" and ff.get("secret_boxed") == "blocked"):
            bad.append(f"只關 ffmpeg 沒成功：{ff}")
        nums = {k: [x for x in v if isinstance(x, (int, float))] for k, v in r["speed"].items()}
        if any(len(v) < self.a.rounds for v in nums.values()):
            bad.append(f"測速有失敗：{r['speed']}")
        elif self.a.rounds:
            r["slower_percent"] = round((statistics.median(nums["boxed"]) / statistics.median(nums["plain"]) - 1) * 100, 1)
        if r.get("cleanup_errors"):
            bad.append("工作資料夾清不掉")
        r["bad"] = bad

    def close(self):
        def note(x):
            self.r["bad"] = self.r.get("bad", []) + [x]
        if self.box:
            self.box.close()
            if self.box.granted:
                note("檔案權限沒有還原")
            if self.box.folder_left:
                note("容器的資料夾沒刪掉")
        self.undo_trial()
        for k in ("home", "beside_exe"):
            if os.path.exists(self.paths[k]):
                os.remove(self.paths[k])
        shutil.rmtree(self.root, ignore_errors=True)
        if os.path.exists(self.root):
            note("測試資料夾沒刪乾淨")


def outer(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--lan", default="", help="自己的路由器，例如 192.168.1.1:80（只試連一次）")
    a = ap.parse_args(argv)
    o = Outer(a)
    try:
        o.go()
        o.judge()
    except Exception as e:
        o.r["bad"] = [f"實驗本身出錯：{type(e).__name__}: {str(e)[:300]}"]
    finally:
        o.close()
        with open(a.out + ".tmp", "w", encoding="utf-8") as f:
            json.dump(o.r, f, ensure_ascii=False, indent=1)
        os.replace(a.out + ".tmp", a.out)
    return 1 if o.r["bad"] else 0


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        if s:
            s.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) > 2 and sys.argv[1] == "child":
        child(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "outer":
        sys.exit(outer(sys.argv[2:]))
    else:
        print(__doc__)
        sys.exit(64)
