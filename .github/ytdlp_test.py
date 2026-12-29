"""ytdlp_update.py 的測試（不連網、不發通知）
  1. 更新說明：main 上還有沒發布的改動時，不能說「其他功能沒變」
  2. 上游通知：用固定下來的 2026-12-07～12-13 歷史重播

用法：python3 -I .github/ytdlp_test.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
with open(os.path.join(HERE, "fixtures", "ytdlp_history.json"), encoding="utf-8") as _f:
    HISTORY = json.load(_f)


def load():
    spec = importlib.util.spec_from_file_location("ytdlp_update", os.path.join(HERE, "ytdlp_update.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def req(ytdlp="2026.11.23", other="1.0"):
    return (f"other=={other} \\\n    --hash=sha256:{'a' * 64}\n"
            f"yt-dlp=={ytdlp} \\\n    --hash=sha256:{'b' * 64}\n    # via -r requirements.in\n")


BUILD = """env:
  FFMPEG_TAG: n7.1.6
  FFMPEG_COMMIT: abc
jobs:
  build:
    steps:
      - run: python .github/ci_smoke.py
      - name: Build exe
        run: >
          pyinstaller --onefile --add-data "webui;webui"
          video_helper_app.py
"""


class Notes(unittest.TestCase):
    """假的小 repo：打了 v1.54.1 的 tag 之後再改東西"""

    def setUp(self):
        self.u = load()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.write("requirements.txt", req())
        self.write("video_helper_app.py", 'VERSION = "1.54.1"\nprint(1)\n')
        self.write("CHANGELOG.md", "# 電腦版更新內容\n\n## v1.54.1 舊的\n")
        for p in ("vh_queue.py", "webui/app.js", "nexus/tasks/a.py", "nexus/tests/t.py", "docs/a.md", "android/A.kt"):
            self.write(p, "1\n")
        self.write(".github/workflows/build.yml", BUILD)
        self.git("init", "-q")
        self.commit()
        for t in ("v1.9.0", "v1.54.1", "android-v9.0.0", "userscript-v3.0.0"):
            self.git("tag", t)
        self.u.ROOT = self.d
        self.u.REQ, self.u.APP, self.u.LOG = (os.path.join(self.d, n) for n in
                                              ("requirements.txt", "video_helper_app.py", "CHANGELOG.md"))

    def git(self, *a):
        subprocess.run(["git", "-C", self.d, "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "core.autocrlf=false", *a], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def write(self, path, text):
        p = os.path.join(self.d, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def entry(self):
        self.u.apply("2026.12.12", ["c" * 64], "2026.11.23")
        return self.read(self.u.LOG).split("## v1.54.1 舊的")[0]

    def changed(self):
        return self.u.release_diff()[1]

    def test_unreleased_code_never_says_nothing_else_changed(self):
        for p in ("vh_queue.py", "webui/app.js", "nexus/tasks/a.py"):
            self.write(p, "2\n")
        self.write("vh_new.py", "1\n")
        self.commit()
        e = self.entry()
        self.assertNotIn("其他功能沒變", e)
        self.assertIn("v1.54.1 之後", e)
        tag, changed = self.u.release_diff()
        self.assertEqual(tag, "v1.54.1")
        self.assertEqual(changed, ["nexus/tasks/a.py", "vh_new.py", "vh_queue.py", "webui/app.js"])
        title, body, commit = self.u.pr_text("2026.11.23", "2026.12.12", tag, changed)
        self.assertTrue(title.startswith("⚠ 不可單獨發布"), title)
        self.assertTrue(commit.startswith(title + "\n\n"), commit)
        for p in changed:
            self.assertIn(f"- `{p}`", body)

    def test_nothing_else_changed_is_same_as_before(self):
        for p in ("nexus/tests/t.py", "docs/a.md", "android/A.kt"):
            self.write(p, "2\n")
        self.write(".github/workflows/build.yml", BUILD.replace("ci_smoke.py", "ci_smoke.py --more"))
        self.commit()
        self.assertEqual(self.entry(), "# 電腦版更新內容\n\n"
                         "## v1.54.2 下載核心 yt-dlp 更新到 2026.12.12\n"
                         "- yt-dlp 2026.11.23 → 2026.12.12：網站改版後 yt-dlp 社群修好的下載問題，這版都會跟著修好\n"
                         "- 這次只換 yt-dlp（自動準備、你確認後才發布），其他功能沒變\n\n")
        # 換完 yt-dlp、版號、更新內容之後再比一次，也還是「沒有其他改動」
        self.assertEqual(self.changed(), [])
        title, body, commit = self.u.pr_text("2026.11.23", "2026.12.12", "v1.54.1", [])
        self.assertEqual(title, "下載核心 yt-dlp 更新到 2026.12.12")
        self.assertEqual(body, "yt-dlp 2026.11.23 → 2026.12.12（指紋已用 pip --require-hashes 核對）。"
                               "合併後 build.yml 會跑全部測試，過了才發布新 EXE。")
        self.assertEqual(commit, "下載核心 yt-dlp 更新到 2026.12.12（網站改版的修正會跟著進來）\n")

    def test_other_package_app_code_and_exe_recipe_count(self):
        self.write("requirements.txt", req("2026.12.01"))
        self.write("video_helper_app.py", 'VERSION = "1.55.0"\nprint(1)\n')
        self.commit()
        self.assertEqual(self.changed(), [])
        self.write("requirements.txt", req("2026.12.01", other="2.0"))
        self.write("video_helper_app.py", 'VERSION = "1.55.0"\nprint(2)\n')
        self.write(".github/workflows/build.yml", BUILD.replace("--onefile", "--onefile --windowed"))
        self.commit()
        self.assertEqual(self.changed(), [".github/workflows/build.yml", "requirements.txt", "video_helper_app.py"])

    def test_without_release_tag_stops_before_writing(self):
        self.git("tag", "-d", "v1.9.0", "v1.54.1")
        before = self.read(self.u.LOG)
        with self.assertRaises(SystemExit):
            self.entry()
        self.assertEqual(self.read(self.u.LOG), before)
        self.assertEqual(self.read(self.u.REQ), req())

    def test_everything_build_yml_packs_is_compared(self):
        text = open(os.path.join(ROOT, ".github", "workflows", "build.yml"), encoding="utf-8").read()
        packed = [m + ".py" for m in re.findall(r"--hidden-import (vh_\w+)", text)]
        packed += [m.split(";")[0] for m in re.findall(r'--add-data "([^"]+)"', text)]
        self.assertGreater(len(packed), 8)
        for p in packed:
            if p != "CHANGELOG.md":                                   # 更新內容本身不算改動
                self.assertTrue(self.u.bundled(p + "/x" if p == "webui" else p), p)
        self.assertIn("pyinstaller --onefile", self.u.recipe(text))
        self.assertIn("FFMPEG_COMMIT", self.u.recipe(text))


def fake_github(now):
    """只回答 watch() 會問的幾種 GitHub API，而且只看得到 now 之前的東西"""
    released = [r for r in HISTORY["releases"] if r["published"] <= now]

    def api(path):
        p = urllib.parse.urlsplit(path)
        tail = p.path.removeprefix("repos/yt-dlp/yt-dlp/")
        q = dict(urllib.parse.parse_qsl(p.query))
        if tail == "releases/latest":
            return {"tag_name": released[-1]["tag"]}
        if tail.startswith("contents/"):
            return {}
        if tail == "commits":
            return [{"sha": c["sha"], "commit": {"committer": {"date": c["date"]}, "message": c["title"] + "\n\n內文"}}
                    for c in HISTORY["commits"] if c["path"] == q["path"] and q["since"] <= c["date"] <= now]
        if tail.startswith("commits/"):
            r = next(r for r in released if r["tag"] == tail.split("/")[1])
            return {"sha": r["sha"], "commit": {"committer": {"date": r["date"]}}}
        if tail.startswith("compare/"):
            tag, sha = tail.split("/")[1].split("...")
            end = next(r for r in released if r["tag"] == tag)["date"]
            date = next(c["date"] for c in HISTORY["commits"] if c["sha"] == sha)
            return {"status": "behind" if date <= end else "ahead"}
        raise AssertionError("沒料到的 API：" + path)
    return api


class Watch(unittest.TestCase):
    def setUp(self):
        self.u = load()
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.state = os.path.join(d, "state.json")
        self.sent = []
        self.ok = True

    def send(self, title, body, link):
        self.sent.append((title, body, link))
        return self.ok

    def run_at(self, now, pinned="2026.11.23"):
        before = len(self.sent)
        self.u.watch(pinned, self.state, send=self.send, api=fake_github(now))
        return self.sent[before:]

    def test_replay_2026_12_07_to_13(self):
        days = {d: self.run_at(f"2026-12-{d:02d}T01:37:00Z") for d in range(7, 14)}   # 每天台灣 09:37
        self.assertEqual([d for d, s in days.items() if s], [10])                     # 只在 12-10 通知一次
        title, body, link = days[10][0]
        self.assertIn("xHamster", title)
        self.assertIn("12-09", body)
        self.assertIn("正式版還沒出（目前最新是 2026.12.06）", body)
        self.assertNotIn("Pornhub", title + body)                                     # 看不到未來的事
        self.assertTrue(link.endswith("/commit/0a59d9c4b443130b73c1853acfd0ab660313add6"), link)

    def test_says_when_release_is_out_and_only_new_ones(self):
        (title, body, _), = self.run_at("2026-12-13T01:37:00Z")
        self.assertIn("正式版已出（2026.12.12 已經包含）", body)
        self.assertEqual(self.run_at("2026-12-14T01:37:00Z"), [])
        (title, body, _), = self.run_at("2026-12-19T01:37:00Z")
        self.assertIn("Pornhub", title)
        self.assertNotIn("xHamster", title + body)

    def test_pinned_version_already_has_it(self):
        self.assertEqual(self.run_at("2026-12-13T01:37:00Z", pinned="2026.12.12"), [])

    def test_failed_send_is_retried_next_day(self):
        self.ok = False
        with self.assertRaises(SystemExit):
            self.run_at("2026-12-10T01:37:00Z")
        self.assertFalse(os.path.exists(self.state))
        self.ok = True
        self.assertEqual(len(self.run_at("2026-12-11T01:37:00Z")), 1)
        self.assertEqual(self.run_at("2026-12-12T01:37:00Z"), [])

    def test_dry_run_sends_nothing_and_records_nothing(self):
        self.u.watch("2026.11.23", self.state, send=self.send, api=fake_github("2026-12-10T01:37:00Z"), dry=True)
        self.assertEqual(self.sent, [])
        self.assertFalse(os.path.exists(self.state))

    def test_real_sender_without_webhook_is_not_success(self):
        old = os.environ.pop("DISCORD_WEBHOOK", None)
        try:
            self.assertFalse(self.u.discord("t", "b", "https://example.invalid"))
        finally:
            if old is not None:
                os.environ["DISCORD_WEBHOOK"] = old

    def test_covers_every_download_site(self):
        with open(os.path.join(ROOT, "nexus", "net", "sites.json"), encoding="utf-8") as f:
            names = {s["name"] for s in json.load(f)["sites"]}
        self.assertEqual(set(self.u.SITE_FILES), names)


if __name__ == "__main__":
    for st in (sys.stdout, sys.stderr):             # python -I 在 Windows 預設印不出中文
        st.reconfigure(encoding="utf-8")
    unittest.main(warnings="ignore")           # 被測的舊程式沒關檔案，Windows 上會洗版
