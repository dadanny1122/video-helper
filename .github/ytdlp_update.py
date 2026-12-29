"""yt-dlp 出新版時，準備好「一鍵合併」的更新（維護風險 #3）
網站改版 → yt-dlp 社群通常幾天內修好 → 這支每天檢查 PyPI，有新版就：
  1. requirements.txt 的 yt-dlp 換新版本＋新指紋（指紋從 PyPI 官方拿，並用 pip --require-hashes 實際下載核對）
  2. 電腦版 VERSION 加 0.0.1、CHANGELOG 寫一段
  3. 推到分支 bot/ytdlp-<版本>，開 PR（開不了就給「建立 PR」的連結）
你按「合併」→ build.yml 照常跑全部測試（含 S3 相容性），過了才發布新的 EXE。
機器人推不進 main（S4 規則），所以一定要你按合併。

合併會觸發發布，所以準備時會跟最新的電腦版 tag（v1.*）比對會打包進 EXE 的檔案：
除了 yt-dlp、版號、更新內容以外還有改動 → 不寫「其他功能沒變」，PR 標題加「⚠ 不可單獨發布」並列出檔案。

另外每天看 yt-dlp 上游（watch）：釘住的版本之後有沒有改到 9 個下載網站的程式，有就通知 #進度（同一個修改只通知一次）。
只通知，不換版本、不用 nightly。

用法：python3 -I .github/ytdlp_update.py check     → 印 current／latest，GITHUB_OUTPUT 寫 newer=1/0
      python3 -I .github/ytdlp_update.py apply      → 改檔案（不 commit）；PR_TEXT_DIR 有設就寫 title／body／commit 三個檔
      python3 -I .github/ytdlp_update.py watch [--dry-run]  → 看上游、通知（--dry-run 只印，不發、不記錄）
      python3 -I .github/ytdlp_update.py selftest
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQ = os.path.join(ROOT, "requirements.txt")
APP = os.path.join(ROOT, "video_helper_app.py")
LOG = os.path.join(ROOT, "CHANGELOG.md")
BLOCK = re.compile(r"^yt-dlp==(?P<v>\S+) \\\n(?:    --hash=sha256:[0-9a-f]{64}(?: \\)?\n)+", re.M)

UPSTREAM = "yt-dlp/yt-dlp"
STATE = os.path.join(".github", "ytdlp_watch_state.json")     # 放在 bot-data 分支
# 名稱要跟 nexus/net/sites.json 一樣（ytdlp_test.py 會核對）
SITE_FILES = {"Pornhub": "pornhub", "XVideos": "xvideos", "XNXX": "xnxx", "YouPorn": "youporn", "RedTube": "redtube",
              "xHamster": "xhamster", "Tube8": "tube8", "YouJizz": "youjizz", "SpankBang": "spankbang"}


def vt(s):
    return tuple(int(x) for x in re.findall(r"\d+", s))


def current(text=None):
    m = BLOCK.search(text if text is not None else open(REQ, encoding="utf-8").read())
    if not m:
        raise SystemExit("requirements.txt 找不到 yt-dlp 那段")
    return m.group("v")


def pypi(ver=None):
    url = f"https://pypi.org/pypi/yt-dlp/{ver}/json" if ver else "https://pypi.org/pypi/yt-dlp/json"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "VideoHelper-CI"}), timeout=30) as r:
        return json.load(r)


def new_block(ver, hashes):
    lines = [f"yt-dlp=={ver} \\"] + [f"    --hash=sha256:{h} \\" for h in sorted(hashes)]
    lines[-1] = lines[-1][:-2]
    return "\n".join(lines) + "\n"


def replace_block(text, ver, hashes):
    return BLOCK.sub(lambda m: new_block(ver, hashes), text, count=1)


def bump(version):
    a, b, c = (int(x) for x in version.split("."))
    return f"{a}.{b}.{c + 1}"


def git(*args):
    r = subprocess.run(["git", "-C", ROOT, *args], capture_output=True)
    if r.returncode:
        raise SystemExit(f"git {args[0]} 失敗：" + r.stderr.decode("utf-8", "replace")[-500:])
    return r.stdout.decode("utf-8", "surrogateescape")


def latest_app_tag():
    """最新的電腦版 tag（不算 android-v*、userscript-v*）。找不到就停：不知道發布過什麼，不能說「沒有其他改動」"""
    tags = [t for t in git("tag", "-l", "v1.*").split() if re.fullmatch(r"v1\.\d+\.\d+", t)]
    if not tags:
        raise SystemExit("找不到電腦版的 v1.* tag（checkout 要 fetch-depth: 0）")
    return max(tags, key=vt)


def bundled(path):
    """這個檔案改了，打包出來的 EXE 會不會不一樣（CHANGELOG 是更新內容本身，不算）"""
    if path.startswith("nexus/tests/"):
        return False
    return (path.startswith(("nexus/", "webui/", ".github/ffmpeg/"))
            or re.fullmatch(r"vh_\w+\.py", path) is not None
            or path in ("video_helper_app.py", "requirements.txt", ".github/exe_version.py", ".github/workflows/build.yml"))


def recipe(text):
    """build.yml 裡會影響 EXE 內容的部分：ffmpeg 版本、Python 版本、pyinstaller 參數（只改測試步驟不算）"""
    lines = re.findall(r"^\s*(?:FFMPEG_TAG|FFMPEG_COMMIT|python-version):.*$", text, re.M)
    cmd = re.search(r"^\s*pyinstaller --.*\n(?:\s+--.*\n|\s+video_helper_app\.py.*\n)*", text, re.M)
    return "\n".join(lines) + "\n" + cmd.group(0) if cmd else text       # 認不出打包指令 → 整個檔案比


def essence(path, text):
    """拿掉「這次自動更新本來就會改」的部分"""
    if text is None:
        return None
    text = text.replace("\r\n", "\n")
    if path == "requirements.txt":
        return BLOCK.sub("", text)
    if path == "video_helper_app.py":
        return re.sub(r'^VERSION = "[^"]+"', "VERSION", text, count=1, flags=re.M)
    if path == ".github/workflows/build.yml":
        return recipe(text)
    return text


def release_diff():
    """(最新的電腦版 tag, 之後改過而且還沒發布的打包檔案)"""
    tag = latest_app_tag()
    released = set(git("ls-tree", "-r", "-z", "--name-only", tag).split("\0"))
    changed = []
    for path in git("diff", "--name-only", "--no-renames", "-z", tag).split("\0"):
        if not path or not bundled(path):
            continue
        old = git("show", f"{tag}:{path}") if path in released else None
        full = os.path.join(ROOT, path)
        new = None
        if os.path.exists(full):
            with open(full, encoding="utf-8", errors="surrogateescape", newline="") as f:
                new = f.read()
        if essence(path, old) != essence(path, new):
            changed.append(path)
    return tag, sorted(changed)


def pr_text(old, ver, tag, changed):
    """(PR 標題, PR 內文, commit 訊息)"""
    title = f"下載核心 yt-dlp 更新到 {ver}"
    body = f"yt-dlp {old} → {ver}（指紋已用 pip --require-hashes 核對）。合併後 build.yml 會跑全部測試，過了才發布新 EXE。"
    if not changed:
        return title, body, title + "（網站改版的修正會跟著進來）\n"
    title = "⚠ 不可單獨發布：" + title
    body = (f"**⚠ 不可單獨發布。** {tag} 之後，main 上還有 {len(changed)} 個會打包進 EXE 的檔案改過、還沒發布。"
            f"合併這個 PR 會把它們一起發出去，而 CHANGELOG 沒有寫它們的更新內容。\n\n"
            f"yt-dlp {old} → {ver}（指紋已用 pip --require-hashes 核對）。\n\n"
            f"改過的檔案（以準備這個 PR 當下的 main 為準）：\n" + "".join(f"- `{p}`\n" for p in changed))
    return title, body, title + "\n\n" + body


def apply(ver, hashes, old, diff=None):
    tag, changed = diff or release_diff()           # 改檔案之前先比；比不出來就停
    req = open(REQ, encoding="utf-8").read()
    open(REQ, "w", encoding="utf-8").write(replace_block(req, ver, hashes))
    app = open(APP, encoding="utf-8").read()
    m = re.search(r'^VERSION = "([^"]+)"', app, re.M)
    nv = bump(m.group(1))
    app = app[:m.start(1)] + nv + app[m.end(1):]
    open(APP, "w", encoding="utf-8").write(app)
    log = open(LOG, encoding="utf-8").read()
    entry = (f"## v{nv} 下載核心 yt-dlp 更新到 {ver}\n"
             f"- yt-dlp {old} → {ver}：網站改版後 yt-dlp 社群修好的下載問題，這版都會跟著修好\n"
             + (f"- ⚠ 不只換 yt-dlp：這版也包含 {tag} 之後累積、還沒寫進更新內容的其他改動\n\n" if changed else
                "- 這次只換 yt-dlp（自動準備、你確認後才發布），其他功能沒變\n\n"))
    i = log.index("## ")
    open(LOG, "w", encoding="utf-8").write(log[:i] + entry + log[i:])
    return nv


def verify_hashes(ver, hashes):
    """真的用 pip --require-hashes 下載一次，指紋對不上就失敗"""
    with tempfile.TemporaryDirectory() as d:
        req = os.path.join(d, "r.txt")
        open(req, "w").write(new_block(ver, hashes))
        r = subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--no-deps", "--require-hashes",
                            "-r", req, "-d", d], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("yt-dlp 指紋核對失敗：" + r.stderr[-800:])


def out(**kw):
    p = os.environ.get("GITHUB_OUTPUT")
    for k, v in kw.items():
        print(f"{k}={v}")
        if p:
            with open(p, "a") as f:
                f.write(f"{k}={v}\n")


def github(path):
    """唯讀查 GitHub API（上游是公開的；有 GH_TOKEN 只是為了不被限流）"""
    head = {"User-Agent": "VideoHelper-CI", "Accept": "application/vnd.github+json"}
    token = os.environ.get("GH_TOKEN", "").strip()
    if token:
        head["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request("https://api.github.com/" + path, headers=head), timeout=30) as r:
        return json.load(r)


def upstream_changes(pinned, api):
    """釘住的版本之後，上游改到下載網站程式的 commit（舊到新）"""
    base = api(f"repos/{UPSTREAM}/commits/{pinned}")
    since = base["commit"]["committer"]["date"]
    found = {}
    for site, module in SITE_FILES.items():
        path = f"yt_dlp/extractor/{module}.py"
        api(f"repos/{UPSTREAM}/contents/{path}")        # 上游搬家、改名 → 這裡 404 失敗，不能默默變成「沒改動」
        query = urllib.parse.urlencode({"path": path, "since": since, "per_page": 100})
        for c in api(f"repos/{UPSTREAM}/commits?{query}"):
            if c["sha"] == base["sha"]:
                continue
            item = found.setdefault(c["sha"], {"sha": c["sha"], "date": c["commit"]["committer"]["date"],
                                               "title": c["commit"]["message"].split("\n")[0], "sites": []})
            item["sites"].append(site)
    return sorted(found.values(), key=lambda x: x["date"])


def discord(title, body, link):
    """用現有的 discord_notify.py 發；它失敗也回 0，所以看它有沒有印「已貼到」"""
    with tempfile.TemporaryDirectory() as d:
        md = os.path.join(d, "watch.md")
        with open(md, "w", encoding="utf-8") as f:
            f.write(body)
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(os.path.dirname(os.path.abspath(__file__)), "discord_notify.py"),
                            title, md, link], capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout + r.stderr)
    return r.returncode == 0 and r.stdout.startswith("已貼到 Discord")


def watch(pinned, state_path, send=discord, api=github, dry=False):
    done = []
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            done = json.load(f)["notified"]
    new = [c for c in upstream_changes(pinned, api) if c["sha"] not in done][:10]      # 一次 10 筆，其餘明天
    if not new:
        print(f"yt-dlp {pinned} 之後，下載網站的程式沒有新的改動")
        return
    latest = api(f"repos/{UPSTREAM}/releases/latest")["tag_name"]
    lines = []
    for c in new:
        out_yet = api(f"repos/{UPSTREAM}/compare/{latest}...{c['sha']}")["status"] in ("behind", "identical")
        release = f"正式版已出（{latest} 已經包含）" if out_yet else f"正式版還沒出（目前最新是 {latest}）"
        lines.append(f"**{'、'.join(c['sites'])}**：{c['date'][5:10]}（UTC）上游改了程式，{release}\n"
                     f"{c['title']}\nhttps://github.com/{UPSTREAM}/commit/{c['sha']}")
    sites = [s for s in SITE_FILES if any(s in c["sites"] for c in new)]
    title = "🔧 yt-dlp 上游改到下載網站：" + "、".join(sites)
    body = "\n\n".join(lines) + (f"\n\n電腦版現在用的是 yt-dlp {pinned}。這只是通知，不會自動換版本（也不用 nightly）。"
                                  "「改了程式」不一定是修下載，看標題判斷。")
    link = f"https://github.com/{UPSTREAM}/commit/{new[-1]['sha']}"
    if dry:
        print(title + "\n" + body + "\n" + link)
        return
    if not send(title, body, link):
        raise SystemExit("通知沒有送出去，不記錄，下次再試")
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"notified": (done + [c["sha"] for c in new])[-300:]}, f, indent=1)
        f.write("\n")


def main():
    for st in (sys.stdout, sys.stderr):              # python -I 在 Windows 預設印不出中文
        st.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "selftest":
        return selftest()
    cur = current()
    if cmd == "watch":
        return watch(cur, os.path.join(ROOT, STATE), dry="--dry-run" in sys.argv)
    info = pypi()
    latest = info["info"]["version"]
    if info["info"].get("yanked") or vt(latest) <= vt(cur):
        out(current=cur, latest=latest, newer=0)
        return
    files = pypi(latest)["urls"]
    hashes = [f["digests"]["sha256"] for f in files if not f.get("yanked")]
    if not hashes:
        raise SystemExit("PyPI 上沒有 yt-dlp " + latest + " 的檔案")
    if cmd == "check":
        out(current=cur, latest=latest, newer=1)
        return
    verify_hashes(latest, hashes)
    tag, changed = release_diff()
    nv = apply(latest, hashes, cur, (tag, changed))
    folder = os.environ.get("PR_TEXT_DIR")
    if folder:
        for name, text in zip(("title", "body", "commit"), pr_text(cur, latest, tag, changed)):
            with open(os.path.join(folder, "pr_" + name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    out(current=cur, latest=latest, newer=1, app_version=nv, base_tag=tag, unreleased=len(changed))


def selftest():
    sample = ("x==1 \\\n    --hash=sha256:" + "a" * 64 + "\n"
              "yt-dlp==2026.10.26 \\\n    --hash=sha256:" + "1" * 64 + " \\\n    --hash=sha256:" + "2" * 64 + "\n"
              "    # via -r requirements.in\n")
    assert current(sample) == "2026.10.26"
    t = replace_block(sample, "2026.11.23", ["f" * 64, "e" * 64])
    assert "yt-dlp==2026.11.23 \\\n    --hash=sha256:" + "e" * 64 + " \\\n    --hash=sha256:" + "f" * 64 + "\n    # via" in t, t
    assert "1" * 64 not in t and t.startswith("x==1")
    assert bump("1.46.0") == "1.46.1"
    assert vt("2026.11.23") > vt("2026.10.26") and vt("2026.1.5") < vt("2026.10.26")
    assert current() and vt(current())
    print("selftest OK")


if __name__ == "__main__":
    main()
