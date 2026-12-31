"""屬性測試：硬碟上的檔案、備份檔、手機的請求、發布資料、檔名怎麼亂，都要成立的事（不是只看有沒有丟例外）。
跑法：python -m pytest .github/test_desktop_props.py -q（不開視窗、不連網；亂數固定，每次結果一樣）"""
import json
import math
import os
import re
import sys
import tempfile
import time

HOME = os.environ["VIDEO_HELPER_HOME"] = tempfile.mkdtemp()
ROOT = os.environ.get("VH_ROOT") or next(p for p in (os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * i)) for i in range(1, 6))
                                         if os.path.isfile(os.path.join(p, "video_helper_app.py")))
sys.path.insert(0, ROOT)
import pytest  # noqa: E402
import vh_extras as VX  # noqa: E402
import vh_inbox as VB  # noqa: E402
import vh_link as VL  # noqa: E402
import vh_queue as VQ  # noqa: E402
import vh_updater as VU  # noqa: E402
import vh_watch as VW  # noqa: E402
import video_helper_app as a  # noqa: E402
from hypothesis import HealthCheck, example, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from nexus.sandbox.workspace import sanitize_filename  # noqa: E402

fixed = settings(max_examples=150, derandomize=True, deadline=None, database=None, suppress_health_check=list(HealthCheck))
NOW = int(time.time())
STATUS = (a.PAUSED, a.FAILED, a.NEEDS_ACTION)
weird_num = st.sampled_from([0, -1, 1, 10**400, -(10**400), math.inf, math.nan, 1e308, True, NOW])
weird_text = st.sampled_from(["", "\0", "\ud83d", "http://[", "https://www.pornhub.com/x", "..", "\u202e", "a" * 5000, "暫停", "完成"]) | st.text(max_size=20)
junk = st.recursive(st.none() | st.booleans() | weird_num | weird_text, lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=5), c, max_size=3),
                    max_leaves=5)


def mutate(base, extra=()):
    """正常的一筆，把其中幾欄換成怪東西"""
    return st.dictionaries(st.sampled_from([*base, *extra]), junk, max_size=3).map(lambda m: {**base, **m})


def put(name, text):
    p = os.path.join(HOME, name)
    with open(p, "w", encoding="utf-8", errors="surrogatepass") as f:
        f.write(text)
    return p


# ---------- 讀壞檔 ----------
TASK = {"url": "https://www.pornhub.com/x", "title": "t", "out": HOME, "status": a.PAUSED, "added": NOW, "size": 1, "progress": 5, "root": os.path.join(HOME, "a"),
        "sig": "s", "note": "", "tickets": ["0" * 16], "fmt": {"id": "1", "height": 720, "media": {"url": "https://a.phncdn.com/x", "referer": "r", "title": "t"}}}


@fixed
@given(st.lists(mutate(TASK) | junk, max_size=4))
def test_queue_file(rows):
    """怎樣的 queue.json 都讀得回來；讀回來的再存、再讀，一個字都不差"""
    q = VQ.QueueStore(put("queue.json", json.dumps({"tasks": rows})))
    got, _ = q.load(STATUS, NOW)
    packed = [VQ.pack(t, t["status"]) for t in got]
    q.save(packed)
    again, bad = VQ.QueueStore(q.path).load(STATUS, NOW)
    clean = json.loads(json.dumps(packed, ensure_ascii=False).encode("utf-8", "replace"))
    assert bad == 0 and [VQ.pack(t, t["status"]) for t in again] == clean


@pytest.mark.parametrize("raw", ["", "[]", "null", '{"tasks":' + "[" * 100_000, "\ufeff{}", '{"tasks":[],"x":' + "9" * 5000 + "}", "\x00" * 100])
def test_queue_file_broken(raw):
    """整份壞掉：當作沒有任務，原檔留成 .bad，程式打得開"""
    p = put("broken.json", raw)
    assert VQ.QueueStore(p).load(STATUS)[0] == []
    if raw not in ("", "[]", "null") and not raw.startswith('{"tasks":[],'):
        assert os.path.exists(p + ".bad") or not raw.startswith('{"tasks":[[')


ITEM = {"ticket": "0" * 16, "src": "a" * 16, "id": "b" * 32, "at": NOW, "status": VB.NEW, "url": "https://www.pornhub.com/x", "media": None, "height": 720,
        "title": "", "site": "", "error": ""}


@fixed
@given(st.lists(mutate(ITEM) | junk, max_size=4))
@example([dict(ITEM, at=10**400)])
def test_inbox_file(rows):
    """怎樣的 inbox.json 都讀得回來；留下來的每一筆都合規，再讀一次一樣"""
    p = put("inbox.json", json.dumps({"items": rows}))
    one = VB.Inbox(p, lambda: True, a.App.inbox_check)
    one.load({"a" * 16: 1}, True)
    for x in one.items.values():
        assert x["status"] != VB.NEW or a.App.inbox_check(x["src"], x["url"], x["media"])
    two = VB.Inbox(p, lambda: True, a.App.inbox_check)
    assert two.load({"a" * 16: 1}, True) == 0
    assert json.dumps(list(two.items.values())) == json.dumps(json.loads(json.dumps(list(one.items.values()), ensure_ascii=False).encode("utf-8", "replace")))


HIST = {"status": a.DONE, "file": put("v.mp4", "\0\0\0\x18ftypmp42" + "0" * 99), "url": "https://www.pornhub.com/x", "title": "t", "height": 1, "time": "2026-01-01", "size": 1}


@fixed
@given(st.lists(mutate(HIST), min_size=1, max_size=3))
@example([dict(HIST, url="http://[")])
def test_shelf_list(rows):
    """一筆壞紀錄不能害手機看不到其他影片"""
    good = dict(HIST, file=put("ok.mp4", "\0\0\0\x18ftypmp42" + "1" * 50))
    out = VW.Shelf(HOME, lambda: (None, [*rows, good], True)).list(1)
    assert any(v["size"] == os.path.getsize(good["file"]) for v in out["videos"])
    json.dumps(out)


@fixed
@given(st.integers(0, 130), st.integers(1, VW.MAX_BLOCK + 2))
def test_block_is_slice(at, size):
    """/v1/media 的每一塊就是檔案那一段，不多不少"""
    with open(HIST["file"], "rb") as f:
        raw = f.read()
    s = VW.Shelf(HOME, lambda: (1, [HIST], True))
    v = s.list(1)["videos"][0]
    r = VW.route(f"/v1/media/{v['id']}/{v['ver']}/{at}/{size}")
    if at >= len(raw) or size > VW.MAX_BLOCK:
        with pytest.raises(VW.WatchError):
            s.block(*r[1])
    else:
        assert s.block(*r[1]) == raw[at:at + size]


# ---------- 備份檔 ----------

@fixed
@given(st.dictionaries(st.sampled_from([k for k in a.DEFAULT_SETTINGS if k not in a.NOT_EXPORTED]), junk, max_size=4) | junk, st.lists(mutate(HIST) | junk, max_size=3) | junk)
@example({"sched_start": None}, None)
@example({"rate_limit_mbps": [1]}, None)
@example({}, [dict(HIST, time=5), HIST])
def test_backup(sets, hist):
    """匯入只有兩種結果：說「這不是備份檔」（ValueError），或拿到型別正確的設定；合併紀錄不能做到一半才出錯"""
    p = put("bak.json", json.dumps({"kind": a.BACKUP_KIND, "settings": sets, "history": hist}))
    try:
        got, h, _ = a.import_backup(p)
    except ValueError:
        return
    for k, v in got.items():
        d = a.DEFAULT_SETTINGS[k]
        assert isinstance(v, (int, float) if type(d) in (int, float) else type(d)), (k, v)
        assert not isinstance(v, str) or not VX.is_network_path(v)
    old = a.History(os.path.join(HOME, "h.json"))
    old.items = [dict(HIST)]
    old.merge(h or [])
    assert all(isinstance(r, dict) and (not r.get("file") or VX.is_media_name(r["file"])) for r in old.items)


# ---------- 半成品只刪自己的 ----------
name = st.sampled_from(["Mr", "Mr.Fox", "Mr.temp", "Mr.f", "影片", "影片.final", "a.b", "a", "Mr (2)", "a.mp4", "f1"])


@fixed
@given(st.permutations(["Mr", "Mr.Fox", "Mr.temp", "影片", "影片.final", "a", "a.b", "a.mp4"]))
def test_drop_only_own(order):
    """兩部不同的影片：取消其中一部，不能刪到另一部已經下載好的"""
    with tempfile.TemporaryDirectory(dir=HOME) as d:
        first = VQ.pick_root(os.path.join(d, order[0]))          # 先開始、暫停中
        open(first + ".mp4.part", "wb").close()
        for n in order[1:]:
            open(VQ.pick_root(os.path.join(d, n)) + ".mp4", "wb").close()
        VQ.drop_files(first, d)
        assert len([f for f in os.listdir(d) if f.endswith(".mp4")]) == len(order) - 1


def files(d, *names):
    for n in names:
        open(os.path.join(d, n), "wb").close()


@pytest.mark.parametrize("sig,mine,others", [
    ("", ["Mr.mp4.part", "Mr.mp4.part3", "Mr.mp4.parts.json"], ["Mr.Fox.mp4", "Mr.f137.mp4", "Mr.temp.mp4", "Mr.srt"]),
    ("https:137+https:140", ["Mr.f137.mp4", "Mr.f140.m4a.part", "Mr.temp.mp4"], ["Mr.Fox.mp4", "Mr.f22.mp4", "Mr.f1370.mp4"]),
    ("m3u8_native:hls-720p", ["Mr.mp4", "Mr.temp.mp4", "Mr.mp4.part-Frag7"], ["Mr.final.mp4", "Mr.fhls-1080p.mp4"]),
])
def test_drop_made_files_only(sig, mine, others):
    """只刪這次下載建立的檔名；.temp 要原始檔還在（轉檔途中）才算自己的"""
    with tempfile.TemporaryDirectory(dir=HOME) as d:
        files(d, *mine, *others)
        assert VQ.drop_files(os.path.join(d, "Mr"), d, sig=sig) == len(mine)
        assert sorted(os.listdir(d)) == sorted(others)


def test_finished_cleanup_keeps_other_temp():
    """A 下載完清暫存檔，不能把另一部叫「A.temp」的影片清掉"""
    with tempfile.TemporaryDirectory(dir=HOME) as d:
        files(d, "A.mp4", "A.temp.mp4", "A.mp4.part")
        assert VQ.drop_files(os.path.join(d, "A"), d, temp_only=True) == 1
        assert sorted(os.listdir(d)) == ["A.mp4", "A.temp.mp4"]


# ---------- 佇列超過上限 ----------
def test_queue_over_limit_is_told_once():
    """queue.json 只存前 500 部：超過要說，不能默默不見"""
    said = []
    app = a.App.__new__(a.App)
    app.add_notice = lambda *x: said.append(x[1])
    for full in (False, True, True, False, True):
        app.warn_queue_full(full)
    assert len(said) == 2 and str(VQ.MAX_TASKS) in said[0]


# ---------- 手機連動的請求 ----------
class Set(dict):
    def save(self): pass


@settings(fixed, max_examples=400)
@given(st.sampled_from(["/v1/jobs", "/v1/seen", "/v1/unpair", "/v1/pair/start", "/v1/pair/reveal", "/v1/pair/wait", "/v1/x"]),
       mutate({"id": "b" * 32, "url": "https://www.pornhub.com/x", "media": None, "height": 720, "title": "t"}, ("ver", "at", "len", "sid", "nonce", "commit", "pub")) | junk)
def test_link_handle(path, body):
    """手機送什麼來都只有「好」或「有代碼的拒絕」，不會變成內部錯誤；收下的工作網址一定合規"""
    jobs = []
    s = VL.LinkServer(Set(link_phones={"a" * 16: {"name": "p", "pub": "", "watch": True}}), HOME, "1", lambda *x: jobs.append(x), lambda t: None, pc_name="pc",
                      limits={k: (10**6, 60) for k in VL.LIMITS}, shelf=VW.Shelf(HOME, lambda: (1, [HIST], True)))
    s.authenticate = lambda *x: "a" * 16
    s.pair_until, s.port = time.monotonic() + 99, 1
    try:
        out = s.handle("192.168.1.2", object(), "POST", path, {"Content-Type": "application/json"}, json.dumps(body).encode())
        json.dumps(out)
    except VL.LinkError as e:
        assert 400 <= e.status < 500 and re.fullmatch(r"[A-Z_]+", e.body["error"])
    for _, url, h, media in jobs:
        assert VL.check_job(url, (media or {}).get("url")) is None and (h is None or 0 < h <= 4320)


# ---------- 一鍵更新 ----------
REL = {"tag_name": "v9.9.9", "html_url": "u", "body": "", "assets": [{"name": n, "digest": "sha256:" + "0" * 64, "size": 3, "browser_download_url": "https://github.com/x"}
                                                                for n in (VU.EXE_NAME, VU.LOCK_NAME)]}


@fixed
@given(mutate(REL))
def test_update_never_passes(rel):
    """發布資料怎麼亂改：看不懂就丟例外（start_update 會收），看得懂的也過不了指紋核對"""
    p = put("exe.new", "abc")
    try:
        r = VU.latest_release(lambda u: (200, rel), "o/r")
    except Exception:
        return
    try:
        assert VU.verify(p, r, lambda u: (404, None), "o/r", b"{}")
    except TypeError:
        pass


# ---------- 節點存檔名 ----------

@settings(fixed, max_examples=600)
@given(st.text(max_size=300) | st.lists(st.sampled_from(["CON", "nul", ".", " ", "a", "😀" * 40, "字" * 60, ":", "/", "\\", "..", ".mp4", "COM1", "\n", "\x7f"]), max_size=8).map("".join))
def test_node_filename(title):
    """節點存檔名：沒有路徑、沒有保留名稱、再清一次結果一樣"""
    n = sanitize_filename(title + ".mp4")
    assert n and not set(n) & set('<>:"/\\|?*') and min(map(ord, n)) >= 32 and n not in (".", "..") and n == n.strip(" .")
    assert not re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", n.split(".")[0]) and sanitize_filename(n) == n
