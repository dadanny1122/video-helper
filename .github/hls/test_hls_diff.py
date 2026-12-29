"""差異測試：同一份 m3u8 給三份解析器，結果要一樣。
腳本 parseMaster／parseMedia（真的程式，node 跑）、Android Hls.kt（照原樣翻寫，hls_kt_port.py）、電腦版 first_segment_url（真的程式）"""
import io
import json
import os
import random
import subprocess
import sys
import tempfile

import pytest

os.environ.setdefault("VIDEO_HELPER_HOME", tempfile.mkdtemp())
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("VH_ROOT") or next(p for p in (os.path.abspath(os.path.join(HERE, *[".."] * i)) for i in range(1, 6)) if os.path.isfile(os.path.join(p, "video_helper_app.py")))
sys.path[:0] = [ROOT, HERE]
import hls_kt_port as K  # noqa: E402
import video_helper_app as a  # noqa: E402

BASE = "https://cdn.example.com/a/b/m.m3u8?t=1"
URLS = ["s1.ts", "../x/s.ts", "/r/s.ts", "?p=1", "//cdn2.example.com/s.ts", "https://c.example.com/s.ts?a=1,2", "a b.ts", "片.ts", "a%20b.ts", "./s.ts", "../../../../s.ts", "s.ts?a=x/y"]
R = random.Random(20261229)


def script(cases):
    p = subprocess.run(["node", os.path.join(HERE, "hls_diff.js"), os.path.join(ROOT, "video-helper.user.js")], input=json.dumps(cases), capture_output=True, text=True,
                       timeout=60, env={k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"})
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def master():
    """符合 RFC 8216 的畫質總表"""
    out = ["#EXTM3U", "#EXT-X-VERSION:4"]
    if R.random() < .4:
        out.append(f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="x, y",DEFAULT=YES,URI="{R.choice(URLS)}"')
    for h in R.sample([144, 240, 360, 480, 720, 1080, 2160], R.randint(1, 5)):
        at = [f"BANDWIDTH={R.randint(1, 9) * 100000}", f"RESOLUTION={h * 2}x{h}", f"AVERAGE-BANDWIDTH={R.randint(1, 9)}", 'CODECS="avc1.4d401f,mp4a.40.2"', 'AUDIO="a"', "FRAME-RATE=30.000"]
        out += ["#EXT-X-STREAM-INF:" + ",".join(R.sample(at[:2], 2) + R.sample(at[2:], R.randint(0, 4))), R.choice(URLS)]
        if R.random() < .2:
            out += [f"#EXT-X-STREAM-INF:BANDWIDTH={R.randint(1, 99) * 10000 + 1},RESOLUTION={h * 2}x{h}", R.choice(URLS)]
    if R.random() < .3:
        out += ['#EXT-X-STREAM-INF:BANDWIDTH=64000,CODECS="mp4a.40.2"', "audio.m3u8"]
    return R.choice(["\n", "\r\n"]).join(out) + "\n"


def media():
    out = ["#EXTM3U", "#EXT-X-TARGETDURATION:10"]
    if R.random() < .3:
        out.append(f'#EXT-X-MAP:URI="{R.choice(URLS)}"')
    if R.random() < .4:
        out.append("#EXT-X-KEY:" + R.choice(["METHOD=NONE", 'METHOD=AES-128,URI="k"', "METHOD=SAMPLE-AES,URI=\"skd://x\""]))
    for _ in range(R.randint(1, 8)):
        out += [f"#EXTINF:{R.choice(['10', '9.96', '4.0', '0.5'])},{R.choice(['', 't, x'])}", R.choice(URLS)]
    return "\n".join([*out, "#EXT-X-ENDLIST", ""])


def test_master():
    texts = [master() for _ in range(1500)]
    for t, js in zip(texts, script([{"kind": "master", "text": t, "base": BASE} for t in texts])):
        kt, problem = K.parse_master(t, BASE)
        assert problem is None
        assert {v["height"]: (v["url"], v["bw"], v.get("audio")) for v in js} == {v["height"]: (v["url"], v["bw"], v["audio"]) for v in kt}, t


# 腳本看到 #EXT-X-KEY 的 URI 字串裡有「METHOD=NONE」就當成沒加密（手機版判斷是對的）。
# 修要改腳本、升版號，另外處理；修好時這裡會變紅，把這個標記拿掉
@pytest.mark.xfail(strict=True, reason="腳本把金鑰位址裡的 METHOD=NONE 當成沒加密；下次腳本更新時和 PR #130 一起修")
def test_media_method_inside_key_uri():
    t = '#EXTM3U\n#EXT-X-KEY:URI="k?METHOD=NONE",METHOD=AES-128\n#EXTINF:10,\ns.ts\n#EXT-X-ENDLIST\n'
    assert script([{"kind": "media", "text": t, "base": BASE}])[0]["encrypted"] == K.parse_media(t, BASE)["encrypted"]


def test_media():
    texts = [media() for _ in range(1500)]
    for t, js in zip(texts, script([{"kind": "media", "text": t, "base": BASE} for t in texts])):
        kt = K.parse_media(t, BASE)
        assert js["encrypted"] == kt["encrypted"], t                    # 加密的說成沒加密 → 會下載出一個打不開的檔
        assert (js["segs"], js["init"], js["byterange"], round(js["dur"], 6)) == (kt["segs"], kt["init"], kt["byterange"], round(kt["dur"], 6)), t


def test_desktop_first_segment():
    """電腦版測速拿到的片段，是腳本看到的某個畫質的第一段（不能是清單或只有聲音的）"""
    orig = a.urllib.request.urlopen
    try:
        for _ in range(300):
            m, s = master(), media()
            heads = [v["url"] for v in K.parse_master(m, BASE)[0]]
            seen = []

            def fake(req, timeout=None, m=m, s=s, seen=seen):
                seen.append(req.full_url)
                return io.BytesIO((m if len(seen) == 1 else s).encode())
            a.urllib.request.urlopen = fake
            got = a.first_segment_url(BASE, {})
            assert len(seen) == 2 and got
            assert not seen[1].endswith("audio.m3u8") and heads
            assert K.resolve(got, BASE) == K.parse_media(s, K.resolve(seen[1], BASE))["segs"][0]
    finally:
        a.urllib.request.urlopen = orig


def test_port_matches_shared_cases():
    """翻寫的版本要過專案原本那份 cases.json（Kotlin 的 HlsTest 用的同一份），不然上面的比較沒有意義"""
    with open(os.path.join(ROOT, ".github", "hls", "cases.json"), encoding="utf-8") as f:
        for c in json.load(f):
            if c["kind"] == "media":
                r = K.parse_media(c["text"], c["base"])
                assert {k: r[k] for k in c["expect"]} == c["expect"], c["name"]
            else:
                got = [{k: v[k] for k in ("height", "bw", "url", "audio") if v[k] is not None} for v in K.parse_master(c["text"], c["base"])[0]]
                assert sorted(got, key=lambda v: v["height"]) == c["expect"], c["name"]
