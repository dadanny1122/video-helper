"""V3 PR5：沙箱裡的 video.download——socket 層網路檢查、錯誤分類、yt-dlp 設定（用假的 YoutubeDL，開發環境連不到真網站）"""
import http.server
import os
import socket
import sys
import threading

import pytest

from nexus.sandbox import video
from nexus.sandbox.child import ChildError
from nexus.sandbox.workspace import Workspace


@pytest.fixture(autouse=True)
def _restore_socket():
    import sys
    saved = {m: sys.modules.get(m, "absent") for m in video.BYPASS_LIBS}
    yield
    video.uninstall_net_guard()
    for m, v in saved.items():
        if v == "absent":
            sys.modules.pop(m, None)
        else:
            sys.modules[m] = v


def test_bypass_network_libs_blocked():
    # 沙箱子程序是全新程序，這些套件一定還沒載入；測試程序可能被別的測試先載入了 → 先拿掉，才是真實情況
    for m in video.BYPASS_LIBS:
        sys.modules.pop(m, None)
    video.install_net_guard(resolve_override=public)
    for m in ("curl_cffi", "websockets", "requests"):
        with pytest.raises(ImportError):
            __import__(m)


def public(*_):
    return ["93.184.216.34"]


# ---------- socket 層 ----------
def test_guard_allows_listed_host_on_443():
    video.install_net_guard(resolve_override=public)
    res = socket.getaddrinfo("www.pornhub.com", 443)
    assert res[0][4][0] == "93.184.216.34"


@pytest.mark.parametrize("host,port", [("example.com", 443), ("www.pornhub.com", 80), ("www.pornhub.com", 8443),
                                       ("127.0.0.1", 443), ("localhost", 443), ("jable.tv", 443)])
def test_guard_blocks_unlisted_or_bad_port(host, port):
    video.install_net_guard(resolve_override=public)
    with pytest.raises(video.GuardBlocked) as e:
        socket.getaddrinfo(host, port)
    assert video.NET_MARK in str(e.value)


def test_guard_blocks_dns_rebinding_to_lan():
    video.install_net_guard(resolve_override=lambda *_: ["192.168.1.10"])
    with pytest.raises(video.GuardBlocked):
        socket.getaddrinfo("cdn.phncdn.com", 443)


def test_connect_only_to_checked_ips():
    video.install_net_guard(resolve_override=public)
    s = socket.socket()
    try:
        with pytest.raises(video.GuardBlocked):                 # 沒經過 getaddrinfo 檢查的 IP，直接連也不行
            s.connect(("127.0.0.1", 9))
    finally:
        s.close()


def test_guard_error_is_oserror_so_ytdlp_reports_it():
    assert issubclass(video.GuardBlocked, OSError)


# ---------- 錯誤分類 ----------
@pytest.mark.parametrize("msg,code,retry", [
    (f"{video.NET_MARK} x 不在清單", "NET_BLOCKED", False),
    ("HTTP Error 429: Too Many Requests", "RATE_LIMITED", True),
    ("HTTP Error 404: Not Found", "NOT_FOUND", False),
    ("This video has been removed", "NOT_FOUND", False),
    ("[Errno 28] No space left on device", "DISK_FULL", False),
    ("The read operation timed out", "NETWORK", True),
    ("HTTP Error 503: Service Unavailable", "NETWORK", True),
    ("Unsupported URL: https://x", "INVALID_INPUT", False),
    ("something weird", "ADAPTER_ERROR", False),
    ("[PornHub] 658229bd52f10: Unable to download webpage: HTTP Error 410: Gone", "SITE_REFUSED", False),
    ("HTTP Error 403: Forbidden", "SITE_REFUSED", False),
])
def test_classify(msg, code, retry):
    assert video.classify(msg) == (code, retry)


# ---------- yt-dlp 設定 ----------
def test_opts_never_let_ffmpeg_download_and_no_proxy_or_cookies(tmp_path):
    ws = Workspace(str(tmp_path))
    o = video.build_opts({"output": ws.output, "tmp": ws.tmp}, "720", 1000, lambda d: None)
    assert o["external_downloader"] == {"default": "native", "m3u8": "native", "dash": "native"}
    assert o["proxy"] == "" and o["cookiefile"] is None and o["cachedir"] is False
    assert o["paths"]["home"] == ws.output and o["max_filesize"] == 1000 and o["noplaylist"]
    assert "height<=720" in o["format"]


# ---------- 整個流程（假的 YoutubeDL） ----------
class FakeYDL:
    info = {}
    fail = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        if self.fail:
            raise Exception(self.fail)
        return dict(self.info)

    def process_ie_result(self, info, download=True):
        for h in self.opts["progress_hooks"]:
            h({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 10, "eta": 5})
        with open(os.path.join(self.opts["paths"]["home"], f"{info['title']} [{info['id']}].mp4"), "wb") as f:
            f.write(b"v" * 100)


def go(tmp_path, params, info=None, fail=None):
    ws = Workspace(str(tmp_path))
    events = []
    FakeYDL.info = info or {"id": "abc", "title": "Clip", "height": 720,
                            "requested_formats": [{"protocol": "m3u8_native", "url": "https://hls.phncdn.com/a.m3u8"},
                                                  {"protocol": "https", "url": "https://ev.phncdn.com/a.m4a"}]}
    FakeYDL.fail = fail
    r = video.run_video_download({"url": "https://www.pornhub.com/view_video.php?viewkey=abc", **params},
                                 {"output": ws.output, "tmp": ws.tmp}, emit=lambda e, **kw: events.append((e, kw)),
                                 error_cls=ChildError, ydl_cls=FakeYDL, resolve_override=public)
    return r, events, ws


def test_success_writes_into_output_and_reports(tmp_path):
    r, events, ws = go(tmp_path, {})
    assert r["site"] == "Pornhub" and r["id"] == "abc" and r["height"] == 720
    assert os.listdir(ws.output) == ["Clip [abc].mp4"]
    assert any(e == "progress" and kw["progress"] == 0.5 for e, kw in events)
    assert events[-1] == ("progress", {"progress": 1.0})


def test_bad_page_url_refused_before_ytdlp(tmp_path):
    ws = Workspace(str(tmp_path))
    with pytest.raises(ChildError) as e:
        video.run_video_download({"url": "https://jable.tv/videos/x/"}, {"output": ws.output, "tmp": ws.tmp},
                                 emit=lambda *a, **k: None, error_cls=ChildError, ydl_cls=FakeYDL)
    assert e.value.code == "NET_BLOCKED"


def test_media_server_not_in_list_refused(tmp_path):
    info = {"id": "x", "title": "t", "requested_formats": [{"protocol": "https", "url": "https://evil-cdn.example/v.mp4"}]}
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, info=info)
    assert e.value.code == "NET_BLOCKED"


@pytest.mark.parametrize("proto", ["rtmp", "f4m", "ism", "websocket_frag"])
def test_unsupported_protocols_refused(tmp_path, proto):
    info = {"id": "x", "title": "t", "requested_formats": [{"protocol": proto, "url": "https://ev.phncdn.com/v"}]}
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, info=info)
    assert e.value.code == "PROTOCOL_UNSUPPORTED"


def test_playlist_refused(tmp_path):
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, info={"_type": "playlist", "entries": []})
    assert e.value.code == "INVALID_INPUT"


def test_too_big_refused_before_download(tmp_path):
    info = {"id": "x", "title": "t", "requested_formats": [{"protocol": "https", "url": "https://ev.phncdn.com/v",
                                                             "filesize": 10 << 30}]}
    with pytest.raises(ChildError) as e:
        go(tmp_path, {"_max_output_bytes": 8 << 30}, info=info)
    assert e.value.code == "TOO_BIG"


def test_ytdlp_errors_are_classified(tmp_path):
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, fail="ERROR: [PornHub] abc: HTTP Error 429: Too Many Requests")
    assert e.value.code == "RATE_LIMITED" and e.value.retryable
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, fail=f"<urlopen error {video.NET_MARK} 192.168.1.1 是內網>")
    assert e.value.code == "NET_BLOCKED" and video.NET_MARK not in e.value.message


def test_real_ytdlp_cannot_reach_lan_through_listed_domain(tmp_path):
    """真的 yt-dlp：網域在清單、但解析到內網 → 我們的 socket 檢查擋下，錯誤分類成 NET_BLOCKED（不是一般網路錯誤）"""
    pytest.importorskip("yt_dlp")
    ws = Workspace(str(tmp_path))
    with pytest.raises(ChildError) as e:
        video.run_video_download({"url": "https://www.pornhub.com/view_video.php?viewkey=ph0000000000"},
                                 {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                 error_cls=ChildError, resolve_override=lambda *_: ["127.0.0.1"])
    assert e.value.code == "NET_BLOCKED", (e.value.code, e.value.message)
    assert os.listdir(ws.output) == []


def test_worker_without_sandbox_does_not_offer_video_download(monkeypatch):
    from nexus.worker import executor as ex

    class A:
        cfg = {}
    monkeypatch.setattr(ex, "_SANDBOX", {"isolation": "none", "reasons": ["不是 Windows"]})
    e = ex.Executor(A())
    assert "video.download" not in e.versions and "test.echo" in e.versions


def test_site_refused_not_retried_and_explained(tmp_path):
    from nexus.tasks.states import NON_RETRYABLE_ERRORS, RETRYABLE_ERRORS
    with pytest.raises(ChildError) as e:
        go(tmp_path, {}, fail="ERROR: [PornHub] x: Unable to download webpage: HTTP Error 410: Gone")
    assert e.value.code == "SITE_REFUSED" and not e.value.retryable and "送到電腦版" in e.value.message
    assert "SITE_REFUSED" in NON_RETRYABLE_ERRORS and "SITE_REFUSED" not in RETRYABLE_ERRORS


# ---------- V3.1：瀏覽器交來的影片位址 ----------
def test_master_checks_media_url_same_site_and_ttl():
    from nexus.tasks import adapters, manifest
    spec = adapters.get("video.download")
    page = "https://cn.pornhub.com/view_video.php?viewkey=658229bd52f10"
    good = {"url": page, "media_url": "https://ev-h.phncdn.com/hls/videos/x/master.m3u8?validto=1&hash=a", "title": "片名"}
    assert adapters.check_params(spec, good) == []
    for bad in ("https://www.xvideos-cdn.com/v.mp4",       # 不同網站（U-02）
                "https://127.0.0.1/v.mp4", "https://evil.example/v.mp4", "http://ev-h.phncdn.com/v.mp4"):  # U-03
        assert adapters.check_params(spec, {**good, "media_url": bad}), bad
    m = manifest.build("video.download", good)
    assert manifest.validate(m) == []
    left = manifest.parse_utc(m["expires_at"]) - manifest.parse_utc(m["created_at"])
    assert left.total_seconds() == pytest.approx(24 * 3600, abs=2)      # 排隊期限跟貼網址一樣


def test_child_downloads_media_url_without_opening_page(tmp_path):
    seen = {}

    class Y(FakeYDL):
        def __init__(self, opts):
            super().__init__(opts)
            seen["opts"] = opts

        def extract_info(self, url, download=False):
            seen["url"] = url
            return {"id": "master", "title": "master", "requested_formats": [{"protocol": "m3u8_native",
                                                                              "url": "https://ev-h.phncdn.com/a.m3u8"}]}
    ws = Workspace(str(tmp_path))
    media = "https://ev-h.phncdn.com/hls/videos/x/master.m3u8?validto=1"
    page = "https://www.pornhub.com/view_video.php?viewkey=abc"
    r = video.run_video_download({"url": page, "media_url": media, "title": "My: 100% clip"},
                                 {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                 error_cls=ChildError, ydl_cls=Y, resolve_override=public)
    o = seen["opts"]
    assert seen["url"] == media and o["force_generic_extractor"] and o["http_headers"]["Referer"] == page
    assert o["outtmpl"]["default"].startswith("My_ 100%% clip") and r["site"] == "Pornhub"


def test_child_refuses_media_from_other_site(tmp_path):
    ws = Workspace(str(tmp_path))
    with pytest.raises(ChildError) as e:
        video.run_video_download({"url": "https://www.pornhub.com/view_video.php?viewkey=abc",
                                  "media_url": "https://cdn.xvideos-cdn.com/v.mp4"},
                                 {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                 error_cls=ChildError, ydl_cls=FakeYDL, resolve_override=public)
    assert e.value.code == "NET_BLOCKED"


def test_expired_media_url_message(tmp_path):
    class Y(FakeYDL):
        fail = "ERROR: [generic] master: HTTP Error 403: Forbidden"
    ws = Workspace(str(tmp_path))
    with pytest.raises(ChildError) as e:
        video.run_video_download({"url": "https://www.pornhub.com/view_video.php?viewkey=abc",
                                  "media_url": "https://ev-h.phncdn.com/v.mp4"},
                                 {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                 error_cls=ChildError, ydl_cls=Y, resolve_override=public)
    assert e.value.code == "SITE_REFUSED" and not e.value.retryable
    assert "影片位址過期了，請在網頁上重新交一次" in e.value.message


PH_PAGE = "https://www.pornhub.com/view_video.php?viewkey=abc"
PH_MEDIA = "https://ev-h.phncdn.com/v.mp4"


def fallback(tmp_path, media_error, page_error=None):
    """假的 yt-dlp：影片位址回 media_error；網頁回 page_error（None＝成功）。回傳（結果或例外, 開過的網址與設定, 工作資料夾）"""
    ws = Workspace(str(tmp_path))
    calls = []

    class Y(FakeYDL):
        def __init__(self, opts):
            super().__init__(opts)
            self.o = opts

        def extract_info(self, url, download=False):
            calls.append((url, self.o))
            err = media_error if url == PH_MEDIA else page_error
            if err:
                if url == PH_MEDIA:
                    with open(f"{ws.tmp}/half.part", "wb") as f:
                        f.write(b"x")
                raise RuntimeError(err)
            return {"id": "abc", "title": "網頁標題", "height": 720,
                    "requested_formats": [{"protocol": "https", "url": PH_MEDIA}]}
    try:
        out = video.run_video_download({"url": PH_PAGE, "media_url": PH_MEDIA, "title": "片名"},
                                       {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                       error_cls=ChildError, ydl_cls=Y, resolve_override=public)
    except ChildError as e:
        out = e
    return out, calls, ws


@pytest.mark.parametrize("err", ["HTTP Error 403: Forbidden", "HTTP Error 410: Gone"])
def test_expired_media_url_falls_back_to_page(tmp_path, err):
    out, calls, ws = fallback(tmp_path, err)
    assert [u for u, _ in calls] == [PH_MEDIA, PH_PAGE] and out["site"] == "Pornhub"
    page = calls[1][1]
    assert "force_generic_extractor" not in page and "http_headers" not in page       # 照一般開網頁的方式
    assert page["outtmpl"]["default"].startswith("片名")                                 # 檔名照瀏覽器給的標題
    assert os.listdir(ws.tmp) == []                                                    # 第一次的半成品清掉了


def test_other_media_errors_do_not_open_the_page(tmp_path):
    out, calls, _ = fallback(tmp_path, "HTTP Error 404: Not Found")
    assert out.code == "NOT_FOUND" and [u for u, _ in calls] == [PH_MEDIA]


@pytest.mark.parametrize("page_error,code,retry", [("HTTP Error 410: Gone", "SITE_REFUSED", False),
                                                   ("Unsupported URL", "SITE_REFUSED", False),
                                                   ("The read operation timed out", "NETWORK", True)])
def test_page_fallback_also_fails(tmp_path, page_error, code, retry):
    out, calls, _ = fallback(tmp_path, "HTTP Error 403: Forbidden", page_error)
    assert len(calls) == 2 and (out.code, out.retryable) == (code, retry)
    assert "影片位址過期了，請在網頁上重新交一次" in out.message


def test_media_mode_sends_browser_user_agent(tmp_path):
    ws = Workspace(str(tmp_path))
    o = video.build_opts({"output": ws.output, "tmp": ws.tmp}, "best", 1, lambda d: None, referer="https://www.pornhub.com/x")
    assert o["http_headers"]["User-Agent"].startswith("Mozilla/5.0") and "Chrome" in o["http_headers"]["User-Agent"]


# ---------- T10：缺切片不能回報成功（真的 yt-dlp＋本機假影片伺服器） ----------
SEGMENTS = 15
SEG = b"x" * 1000


@pytest.fixture
def hls(monkeypatch):
    """回傳 run(broken, media=...)：broken＝{"media"／"page": (壞掉的切片編號, HTTP 狀態)}。
    只把網址換成本機伺服器，下載用的是 build_opts＋真的 yt-dlp。"""
    yt_dlp = pytest.importorskip("yt_dlp")
    broken = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            _, side, name = self.path.split("/")
            if name == "index.m3u8":
                lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:4", "#EXT-X-PLAYLIST-TYPE:VOD"]
                for i in range(SEGMENTS):
                    lines += ["#EXTINF:4,", f"{i}.ts"]
                body = "\n".join(lines + ["#EXT-X-ENDLIST"]).encode()
            else:
                missing, status = broken.get(side, ((), 404))
                if int(name.split(".")[0]) in missing:
                    self.send_error(status)
                    return
                body = SEG
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    opened = []

    class Y(yt_dlp.YoutubeDL):
        def __init__(self, opts):
            super().__init__({**opts, "fixup": "never", "fragment_retries": 1, "retries": 1})

        def extract_info(self, url, *a, **k):
            side = "media" if url == PH_MEDIA else "page"
            opened.append(side)
            return super().extract_info(f"{base}/{side}/index.m3u8", *a, **k)

    # 本機伺服器不在網站清單裡：網路檢查另外有測試，這裡關掉
    monkeypatch.setattr(video, "install_net_guard", lambda **_: None)
    monkeypatch.setattr(video.guard, "static_check", lambda u, **_: "www.pornhub.com")

    def run(tmp_path, what=None, *, media=True):
        broken.clear()
        broken.update(what or {})
        opened.clear()
        ws = Workspace(str(tmp_path))
        try:
            out = video.run_video_download({"url": PH_PAGE, **({"media_url": PH_MEDIA} if media else {})},
                                           {"output": ws.output, "tmp": ws.tmp}, emit=lambda *a, **k: None,
                                           error_cls=ChildError, ydl_cls=Y)
        except ChildError as e:
            out = e
        sizes = [os.path.getsize(os.path.join(ws.output, n)) for n in os.listdir(ws.output)]
        return out, list(opened), sizes

    yield run
    server.shutdown()
    server.server_close()


def test_complete_hls_video_succeeds(tmp_path, hls):
    out, opened, sizes = hls(tmp_path)
    assert isinstance(out, dict) and opened == ["media"] and sizes == [SEGMENTS * len(SEG)]


@pytest.mark.parametrize("missing", [(0,), (7,), (14,), (3, 4, 5, 6, 7)], ids=["head", "middle", "tail", "five"])
def test_missing_fragment_is_a_retryable_failure(tmp_path, hls, missing):
    out, _, sizes = hls(tmp_path, {"media": (missing, 404)})
    assert isinstance(out, ChildError), sizes
    assert (out.code, out.retryable) == ("NETWORK", True) and sizes == []


@pytest.mark.parametrize("status", [403, 410])
def test_fragments_refused_midway_reopens_page(tmp_path, hls, status):
    """第 8 片起位址過期：改開網頁拿新位址，拿到完整影片"""
    out, opened, sizes = hls(tmp_path, {"media": (range(7, SEGMENTS), status)})
    assert opened == ["media", "page"] and isinstance(out, dict) and sizes == [SEGMENTS * len(SEG)]


@pytest.mark.parametrize("media", [True, False], ids=["media_url", "page_only"])
def test_fragments_refused_midway_never_saves_short_video(tmp_path, hls, media):
    refused = (range(7, SEGMENTS), 403)
    out, opened, sizes = hls(tmp_path, {"media": refused, "page": refused}, media=media)
    assert opened == (["media", "page"] if media else ["page"])
    assert isinstance(out, ChildError), sizes
    assert (out.code, out.retryable) == ("NETWORK", True) and sizes == []


@pytest.mark.parametrize("msg,code,retry", [
    ("ERROR: fragment 1 not found, unable to continue", "NETWORK", True),
    ("ERROR: \r[download] Got error: HTTP Error 404: Not Found. Giving up after 5 retries", "NETWORK", True),
    ("ERROR: \r[download] Got error: HTTP Error 429: Too Many Requests. Giving up after 5 retries",
     "RATE_LIMITED", True),
    ("ERROR: \r[download] Got error: [Errno 28] No space left on device. Giving up after 5 retries",
     "DISK_FULL", False),
])
def test_fragment_errors_are_classified(msg, code, retry):
    assert video.classify(msg) == (code, retry)
