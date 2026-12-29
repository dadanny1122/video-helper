#!/usr/bin/env python3
"""P2-8 模擬器 CI：x86_64 GeckoView（debug 版 APK）裝在 Android 模擬器上，確認
1. 內建版關：腳本不跑（盾牌、評估框、⬇ 都沒有）
2. 內建版開：等到 ext.ready 才開頁，腳本有跑
3. 裝 uBlock Origin（固定版本、核對 sha256；權限確認框照樣跳，用 uiautomator 按「安裝」）
4. 內建版開＋uBO：兩個一起跑，腳本照樣有跑、uBO 是啟用的
5. 內建版關＋uBO：腳本不跑
（P2-10 方案 B：3～5、A3、A4 這些跟 uBO 有關的項目在模擬器上「只記錄、不算通過條件」——模擬器裝不住 uBO（http 裝了重開會消失、
 https 裝不上），Pixel 實機正常（40→100 分、重開都在）；uBO 共存以 Pixel 實機為準。說明：docs/mobile/08 §6）
A1～A4 擋廣告（真實資源類型）：測試頁用 8 種方式載入已知廣告網路的資源（寫在 HTML 裡的 script／img／iframe、
   網頁程式動態加的 script／img／iframe、fetch、XHR），每種用不同的子網域；代理有沒有收到連線＝有沒有被擋。
   A1 內建版關、沒有 uBO（基準：8 種都要連得出去，證明量法有效）／A2 內建版開／A3 內建版開＋uBO／A4 內建版關＋uBO：擋下 ≥ 1 種。
   腳本只擋得到網頁程式發出的請求（寫在 HTML 最前面的會被瀏覽器先載，腳本只能讓它不執行），所以 A2 不要求 8 種全擋。
R1 舊版 APK 留下的測試擴充會自動移除（P5-1）。
G1～G8 只用加密連線、打不開的說明頁、網頁程序被收走後重開、全螢幕、清除瀏覽資料（P6-2；真的砍掉網頁程序）。
U1～U5 新版提示（P5-3；U4、U5：沒按按鈕就關掉，下次再提示）；W1 只連隱私說明列出的主機（P5-3）；K1 當機紀錄（P5-6，真的閃退一次）。
P1～P7 家裡的電腦（P7-1b）：連真的 vh_link.py（這台主機的 127.0.0.1＝模擬器的 10.0.2.2），真的點畫面配對、送影片、看進度、取消配對。
P13 接著看（P7-3b）：離開 App 前的位置有存到電腦，再打開從那裡開始，也能從頭播。
P8～P12 看電腦裡的影片（P7-2c）：沒打勾看不到、清單、真的用 MediaPlayer 播、離開 App 就關掉、要過螢幕鎖（模擬器真的設 PIN）。
J1～J5 下載工作資料庫（P3-1b）：寫入假工作 → 強制停止 → 重開，確認恢復結果（不連網）。
B1～B9 背景下載（P3-3）：假下載跑在真的系統排程上：關螢幕、通知、暫停／取消、系統叫停、砍程序、強制停止（不連網）。
S1～S7 驗證和存檔（P3-4）：真的「下載」資料夾和影片解析，壞檔擋下、中途被停能接回來（不連網）；S8 退回舊程式的資料庫（P5-5）。
L1～L4 下載清單（P3-5a）：真的點畫面上的暫停、繼續、取消（不連網）。L5～L6（P3-6）：「清除」要確認、按鈕有紀錄。
D1～D3 按了「下載」之後走新方式或舊方式（P3-5b，不連網）。
N1～N8 真的連網下載（P3-6b）：正式的 NetFetcher／Downloader／Finisher 對這支程式的假影片網站（直接 TLS，port 8889，測試 CA）：
   正常、中途斷線、錯誤頁、轉址到內網、轉址到別的網站、不支援續傳、檔案中途換了、下載中程序被砍（kill -9）。
   App 只改了最底層的 socket（接到 10.0.2.2）和 DNS 結果（回公開 IP），網址、憑證、檢查都照正式的走。
網路全部經代理導到這支程式的假網站（不碰真網站）；網頁自己數 .vh-ui，回報給假網站。

https（正式測試路徑：Android 使用者憑證）
- pornhub.com 在 HSTS 預載名單裡，GeckoView 一定走 https。現場產生測試用 CA（2 天、簽完丟私鑰），代理用它簽的憑證回假網站。
- 測試 CA 用 adb root 裝進「這台模擬器」的使用者憑證（/data/misc/user/0/cacerts-added），測試設定檔
  （/data/local/tmp/<套件>-geckoview-config.yaml，只有 debug 版讀）開 security.enterprise_roots.enabled。
- 用實際 TLS 交握驗證：GeckoView 要接受測試 CA 簽的憑證才算過；沒有任何忽略憑證錯誤的設定。
- Android 版 GeckoView 不採用 profile 憑證庫中手動加入的 CA 作為此測試的信任來源，因此 profile cert9.db CA 驗證不適用於
  目前 Android 測試架構。正式測試改採 Android 使用者憑證 HTTPS。此調整不代表停用 TLS 驗證，也不代表正式版允許自簽憑證。
  （證據與經過：docs/mobile/08-P2-8模擬器測試說明.md）

http 備案：只有 https 那條路建不起來（實際 TLS 驗證沒過）才用；測試設定檔關 HSTS 預載、走 http 把功能案例跑完。
http 備案的結果只說明功能有沒有壞，不算 https 通過（結果 HTTP_FALLBACK_*，job 照樣失敗）。

結果（emulator.json 的 status，也印成 ::notice title=P2-8 結果）：
  HTTPS_USER_CA_PASS／HTTPS_USER_CA_FAIL／HTTP_FALLBACK_PASS／HTTP_FALLBACK_FAIL／INCONCLUSIVE（環境問題、沒跑完）
只有 HTTPS_USER_CA_PASS 是 exit 0。連續通過次數用 .github/emulator_streak.py 算。

測試入口（intent extra）只有 debug 版有：android/app/src/geckoDebug/.../TestHooks.kt。
模擬器不是 Pixel：這裡抓「會不會壞」，手機行為以 Pixel 實機為準。
需要 openssl。用法：python3 -I .github/android_emulator_test.py <debug.apk> <ublock.xpi> <輸出資料夾>
"""
import base64
import hashlib
import http.server
import json
import os
import re
import shlex
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import zipfile

PKG = 'io.github.dadanny1122.videohelper'
ACT = PKG + '/.MainActivity'
PORT = 8888
APK, XPI, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)

# 假影片頁：跟桌面測試一樣有 flashvars；網頁等最多 20 秒，數腳本的介面元素（.vh-ui），回報給假網站
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>vh-test</title><script>
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div><script>
(function () {
  var c = new URLSearchParams(location.search).get('viewkey'), t0 = Date.now(), MIN = %d;
  function tick() {
    var n = document.querySelectorAll('.vh-ui').length, dt = Date.now() - t0;
    if ((n > 0 && dt >= MIN) || dt > 20000) { new Image().src = '/vh-test/report?c=' + c + '&ui=' + n + '&ms=' + dt; return; }
    setTimeout(tick, 250);
  }
  tick();
})();
</script></body></html>"""
# P6-2：c＝案例代號；回報「打開時有沒有上次留下的 Cookie 和網站資料」，再各寫一份；go＝1 秒後前往的網址；點一下畫面＝全螢幕
P62_PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>p62</title></head>
<body style="background:#246;color:#fff;height:100vh"><h1>P62</h1><script>
(function () {
  var q = new URLSearchParams(location.search), ck = /vhp62=1/.test(document.cookie) ? 1 : 0, ls = localStorage.getItem('vhp62') ? 1 : 0;
  document.cookie = 'vhp62=1; max-age=86400; path=/'; localStorage.setItem('vhp62', '1');
  new Image().src = '/vh-test/p62r?c=' + q.get('c') + '&ck=' + ck + '&ls=' + ls + '&t=' + Date.now();
  document.addEventListener('click', function () { document.documentElement.requestFullscreen(); });
  if (q.get('go')) setTimeout(function () { location.href = q.get('go'); }, 1000);
})();
</script></body></html>"""
P62 = {}                                     # c → [{'ck':…, 'ls':…}, …]：每載入一次多一筆
NOCONTENT = []                               # /vh-test/nocontent 被打開的時間
PLAIN_URLS = []                              # 沒加密送出來的完整請求（只有測試網址）
REPORTS = {}
# P5-3：App 和瀏覽器核心自己會連的地方，要跟 docs/android/privacy.html 一致（android_release.py selftest 會核對）。多連了別的主機就不通過
KNOWN_HOSTS = {
    'dadanny1122.github.io',                       # 首頁（練習場）、隱私說明
    'firefox.settings.services.mozilla.com', 'firefox-settings-attachments.cdn.mozilla.net', 'content-signature-2.cdn.mozilla.net',
    'services.addons.mozilla.org', 'versioncheck-bg.addons.mozilla.org', 'versioncheck.addons.mozilla.org', 'addons.mozilla.org',
    'safebrowsing.googleapis.com', 'aus5.mozilla.org', 'push.services.mozilla.com',
}
KNOWN_HTTP = {'firefox-portal-detection.com'}  # 瀏覽器核心確認網路通不通（Mozilla bug 2049252），本來就是沒加密的 http；只准這一個，也要寫在隱私說明
PLAIN = []                                   # 沒加密的 http 請求（主機名稱）；測試網站以外的只准 KNOWN_HTTP
TLS = {'ok': [], 'err': [], 'refused': []}   # 代理看到的 https 連線（主機名稱），失敗時用來判斷原因
TEST_HOSTS = ('www.pornhub.com', 'example.com', 'ev.phncdn.com')
CTX = None
XPI_BYTES = open(XPI, 'rb').read()
# 擋廣告測試頁：每種載入方式用自己的子網域（都在腳本的 AD_DOMAINS 和 uBO 的預設清單裡）
AD_RES = {
    'HTML script': 's-script.exoclick.com', 'HTML img': 's-img.trafficjunky.net', 'HTML iframe': 's-frame.doubleclick.net',
    '動態 script': 'd-script.exosrv.com', '動態 img': 'd-img.juicyads.com', '動態 iframe': 'd-frame.adnxs.com',
    'fetch': 'd-fetch.googlesyndication.com', 'XHR': 'd-xhr.popads.net',
}
# 外觀過濾探針：EasyList 等常見的通用隱藏規則會藏的元素；被藏（display:none 或沒有大小）＝uBO 的過濾清單有載入、內容腳本有跑。
# 內建版沒有 uBO 時（A2）也量一次當對照，分得出是誰藏的
COSMETIC = ['ins.adsbygoogle', 'div#ad_banner', 'div.adsbox', 'div.ad-banner', 'div#google_ads_iframe_1', 'div.advertisement']
ADS_PAGE = ("""<!doctype html><html><head><meta charset="utf-8"><title>ads</title>
<script src="https://%(HTML script)s/ad.js"></script></head><body><div id="player"><video></video></div>
<img src="https://%(HTML img)s/b.gif"><iframe src="https://%(HTML iframe)s/f.html"></iframe>
<ins class="adsbygoogle" data-ad-client="ca-pub-1" style="display:block;width:300px;height:50px">x</ins>
<div id="ad_banner" style="width:300px;height:50px">x</div><div class="adsbox" style="width:300px;height:50px">x</div>
<div class="ad-banner" style="width:300px;height:50px">x</div><div id="google_ads_iframe_1" style="width:300px;height:50px">x</div>
<div class="advertisement" style="width:300px;height:50px">x</div>
<script>
(function () {
  var q = new URLSearchParams(location.search), c = q.get('c'), r = q.get('r') || '1';
  var COS = %(__cos__)s;
  function add(tag, src) { try { var e = document.createElement(tag); e.src = src; document.body.appendChild(e); } catch (x) {} }
  add('script', 'https://%(動態 script)s/ad.js'); add('img', 'https://%(動態 img)s/b.gif'); add('iframe', 'https://%(動態 iframe)s/f.html');
  try { fetch('https://%(fetch)s/x').catch(function () {}); } catch (x) {}
  try { var x = new XMLHttpRequest(); x.open('GET', 'https://%(XHR)s/x'); x.send(); } catch (e) {}
  setTimeout(function () {
    var hidden = COS.filter(function (sel) { var e = document.querySelector(sel); if (!e) return true; var cs = getComputedStyle(e);
      return cs.display === 'none' || cs.visibility === 'hidden' || e.getBoundingClientRect().height === 0; });
    new Image().src = '/vh-test/report?c=' + c + '&r=' + r + '&ui=' + document.querySelectorAll('.vh-ui').length + '&ms=8000&cos=' + encodeURIComponent(hidden.join('|'));
    // 第二輪：第一輪回報後，從這頁打開算滿 15 秒再重新載入同一頁（App 不重開，uBO 有時間初始化）
    var d = parseInt(q.get('d') || '15', 10) * 1000 - 8000;
    if (r === '1') setTimeout(function () { location.href = location.pathname + '?c=' + c + '&r=2'; }, Math.max(1000, d));
  }, 8000);
})();
</script></body></html>""" % dict(AD_RES, __cos__=json.dumps(COSMETIC))).encode()
REFUSED_T = []   # (時間, 主機)：代理拒絕的 https 連線，依時間切出每一輪
ADS_HITS = []    # (時間, c, r)：測試頁每一輪被載入的時間
MODE = {'scheme': 'https', 'label': ''}   # 走哪種連線；http 備案時名稱前面加「（http 備案）」
RUN = {'status': 'INCONCLUSIVE', 'https': {}, 'fallback': {'used': False}, 'setup': {}}
results = []


class Site(http.server.BaseHTTPRequestHandler):
    """代理伺服器兼假網站：測試網站的 https 用測試 CA 簽的憑證回；其他網站的 https 一律拒絕"""
    def log_message(self, *a):
        pass

    def reply(self, code, body=b'', ctype='text/plain'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        host = self.path.split(':')[0]
        if host not in TEST_HOSTS:          # 其他網站（uBO 更新清單、Mozilla 服務）一律拒絕
            TLS['refused'].append(host)
            REFUSED_T.append((time.time(), host))
            return self.reply(502)
        self.send_response(200, 'Connection Established')
        self.end_headers()
        try:
            conn = CTX.wrap_socket(self.connection, server_side=True)
            TLS['ok'].append(host)
            Site(conn, self.client_address, self.server)
        except Exception as e:
            TLS['err'].append(f'{host}: {e}'[:200])
        self.close_connection = True

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        path = re.sub(r'^https?://[^/]+', '', self.path)
        if host not in TEST_HOSTS:
            PLAIN.append(host)
        if self.path.startswith('http://'):
            PLAIN_URLS.append(self.path)
        if path.startswith('/vh-test/p62r'):
            q = dict(x.split('=', 1) for x in path.split('?', 1)[1].split('&') if '=' in x)
            P62.setdefault(q.get('c'), []).append({k: int(q.get(k, -1)) for k in ('ck', 'ls')})
            return self.reply(204)
        if path.startswith('/vh-test/p62'):
            return self.reply(200, P62_PAGE, 'text/html; charset=utf-8')
        if path.startswith('/vh-test/nocontent'):     # 204：瀏覽器不換頁
            NOCONTENT.append(time.time())
            return self.reply(204)
        if path.startswith('/vh-test/report'):
            q = dict(x.split('=', 1) for x in path.split('?', 1)[1].split('&') if '=' in x)
            rec = {'ui': int(q.get('ui', -1)), 'ms': int(q.get('ms', -1)), 'host': host, 't': time.time()}
            if 'cos' in q:
                import urllib.parse
                rec['cos_hidden'] = [x for x in urllib.parse.unquote(q['cos']).split('|') if x]
            REPORTS[q.get('c') + ('#' + q['r'] if 'r' in q else '')] = rec
            return self.reply(204)
        if host == 'example.com' and path == '/vh-test/ubo.xpi':
            return self.reply(200, XPI_BYTES, 'application/x-xpinstall')
        if host == 'www.pornhub.com' and path.startswith('/vh-test/ads'):
            q = dict(x.split('=', 1) for x in (path.split('?', 1) + [''])[1].split('&') if '=' in x)
            ADS_HITS.append((time.time(), q.get('c'), q.get('r', '1')))
            return self.reply(200, ADS_PAGE, 'text/html; charset=utf-8')
        if host == 'www.pornhub.com' and path.startswith('/view_video.php'):
            # 「關」的案例要等滿 20 秒才算沒出現；「開」的案例出現就回報（至少等 2 秒讓介面長齊）
            body = (PAGE % (20001 if 'off' in path else 2000)).encode()
            return self.reply(200, body, 'text/html; charset=utf-8')
        return self.reply(404)

    do_POST = do_HEAD = do_GET


# ---------- P3-6b 假影片網站：直接 TLS（不經代理），App 的 OkHttp 連這裡 ----------
NET_PORT = 8889
_HERE = os.path.dirname(os.path.abspath(__file__))
_VIDEO = open(os.path.join(_HERE, '..', 'android', 'app', 'src', 'geckoDebug', 'assets', 'vhtest', 'video.mp4'), 'rb').read()


def _padded(fill, n=3 << 20):
    """測試影片後面接一個 free 方塊撐到 3 MB（還是合法的 MP4，播放器跳過 free）；fill 不同＝內容不同的兩版"""
    return _VIDEO + struct.pack('>I', 8 + n) + b'free' + bytes([fill]) * n


NET_A, NET_B = _padded(0), _padded(0x5A)
NET = {'hits': [], 'dropped': set(), 'lock': threading.Lock()}


class Media(http.server.BaseHTTPRequestHandler):
    """/vh-net/<情況>.mp4：ok 正常（支援 Range、ETag "a1"）、drop 第一次完整下載送一半就斷、html 錯誤頁、
    redir-private 轉到查得到內網 IP 的主機、redir-other 轉到別的網站、norange 不支援 Range（第一次也會斷）、
    etag 第一次送一半就斷、之後檔案換成另一版（ETag "b2"）、slow 很慢（給砍程序用）"""
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        case = self.path.split('?')[0].rsplit('/', 1)[-1].removesuffix('.mp4')
        rng, ifr = self.headers.get('Range'), self.headers.get('If-Range')
        with NET['lock']:
            NET['hits'].append({'host': host, 'case': case, 'range': rng, 'ifrange': ifr, 'ref': self.headers.get('Referer'),
                                'cookie': self.headers.get('Cookie')})
        self.close_connection = True
        if host != 'ev.phncdn.com' or not self.path.startswith('/vh-net/'):
            return self._head(404, 0, 'text/plain')
        if case == 'html':
            body = b'<html><body>error</body></html>' + b' ' * 100000
            self._head(200, len(body), 'text/html')
            return self._body(body)
        if case.startswith('redir-'):
            to = 'https://cdn-private.phncdn.com/vh-net/ok.mp4' if case == 'redir-private' else 'https://evil.example.org/vh-net/ok.mp4'
            return self._head(302, 0, 'text/plain', {'Location': to})
        data, etag = NET_A, '"a1"'
        if case == 'etag' and case in NET['dropped']:
            data, etag = NET_B, '"b2"'
        ranged = case != 'norange'
        m = re.fullmatch(r'bytes=(\d+)-(\d*)', rng or '')
        extra = {'ETag': etag}
        if ranged:
            extra['Accept-Ranges'] = 'bytes'
        if ranged and m and (ifr is None or ifr == etag) and int(m.group(1)) < len(data):
            a = int(m.group(1))
            b = min(int(m.group(2)) if m.group(2) else len(data) - 1, len(data) - 1)
            extra['Content-Range'] = f'bytes {a}-{b}/{len(data)}'
            self._head(206, b - a + 1, 'video/mp4', extra)
            return self._body(data[a:b + 1], slow=case == 'slow')
        self._head(200, len(data), 'video/mp4', extra)
        # 「完整下載」那一次（沒帶 Range；探測一定帶 Range）送一半就斷線
        if rng is None and case in ('drop', 'norange', 'etag') and case not in NET['dropped']:
            NET['dropped'].add(case)
            return self._body(data[:len(data) // 2])
        self._body(data, slow=case == 'slow')

    def _head(self, code, n, ctype, extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(n))
        self.send_header('Connection', 'close')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _body(self, b, slow=False):
        try:
            step = 64 * 1024
            for i in range(0, len(b), step):
                self.wfile.write(b[i:i + step])
                if slow:
                    time.sleep(0.25)          # 約 256 KB/s：3 MB 要十幾秒，CI 有時間在中途砍程序
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass


def net_server():
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', NET_PORT), Media)
    srv.socket = CTX.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def net_case(ca_b64):
    """P3-6b：真的連網下載（正式的下載程式對假影片網站）"""
    L = MODE['label']
    sha_a, sha_b = hashlib.sha256(NET_A).hexdigest(), hashlib.sha256(NET_B).hexdigest()

    def hits(case=None, host='ev.phncdn.com'):
        with NET['lock']:
            return [h for h in NET['hits'] if h['host'] == host and (case is None or h['case'] == case)]

    def result(mode, sec):
        return (wait(lambda: [x for x in metrics() if x.get('kind') == 'test-net' and x.get('mode') == mode and 'ok' in x], sec) or [{}])[-1]
    launch({'vh.test.builtin': 'off', 'vh.test.net': 'run', 'vh.test.netCa': ca_b64})
    r = result('run', 240)
    d = json.dumps(r, ensure_ascii=False)
    done = lambda n, sha: r.get(f'r{n}') == 'done::64x64' and r.get(f'sha{n}') == sha and r.get(f'n{n}') == 1
    resumed = lambda case, etag: [h for h in hits(case) if (h['range'] or '').startswith('bytes=') and not h['range'].startswith('bytes=0-')
                                  and h['ifrange'] == etag]
    ok(L + 'N1 正常下載：存好、內容和 SHA-256 跟網站上的一樣', r.get('ok') and done(1, sha_a), d)
    ok(L + 'N2 中途斷線：用 Range 從斷掉的地方接著下載，內容一樣', done(2, sha_a) and bool(resumed('drop', '"a1"')), d)
    ok(L + 'N3 網站給錯誤頁：擋下，沒存檔', (r.get('r3') or '').startswith('failed:fake_file:') and r.get('n3') == 0, d)
    ok(L + 'N4 轉址到內網：擋下，沒連過去', r.get('r4') == 'failed:private_ip:NET_PRIVATE_IP' and r.get('n4') == 0
       and not hits(host='cdn-private.phncdn.com'), d)
    ok(L + 'N5 轉址到別的網站：擋下，沒連過去', (r.get('r5') or '').startswith('failed:blocked:') and r.get('n5') == 0
       and not hits(host='evil.example.org'), d)
    full6 = [h for h in hits('norange') if h['range'] is None]
    ok(L + 'N6 網站不支援續傳：斷線後從頭下載，內容一樣', done(6, sha_a) and len(full6) >= 2, d + '｜完整下載 %d 次' % len(full6))
    ok(L + 'N7 檔案中途被換掉：發現後從頭下載，存到的是新版、沒有混在一起', done(7, sha_b) and bool(resumed('etag', '"a1"')), d)
    ok(L + 'N8a 測試檔都清掉、沒帶 Cookie', r.get('left') == 0 and not [h for h in hits() if h['cookie']], d)

    # 下載中程序被砍：kill -9（模擬器有 root），重開後接著下載
    launch({'vh.test.builtin': 'off', 'vh.test.net': 'kill', 'vh.test.netCa': ca_b64})
    got = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-net' and x.get('ev') == 'progress' and x.get('bytes', 0) >= 1 << 20], 120)
    pid = ([x.get('pid') for x in metrics() if x.get('kind') == 'test-net' and x.get('ev') == 'start'] or [None])[-1]
    killed = bool(got and pid) and adb('shell', 'kill', '-9', str(pid), check=False) is not None
    time.sleep(3)
    before = len(hits('slow'))
    launch({'vh.test.builtin': 'off', 'vh.test.net': 'after', 'vh.test.netCa': ca_b64})
    b = result('after', 180)
    d = json.dumps(b, ensure_ascii=False)
    later = hits('slow')[before:]
    from_mid = [h for h in later if re.fullmatch(r'bytes=(\d+)-', h['range'] or '') and int(h['range'][6:-1]) >= 1 << 20]
    ok(L + 'N8 下載中程序被砍：重開後是「已中斷」，從中間接著下載，內容一樣、只有一個檔',
       killed and b.get('ok') and b.get('s8') == 'interrupted' and b.get('have8', 0) >= 1 << 20 and b.get('r8') == 'done::64x64'
       and b.get('sha8') == sha_a and b.get('n8') == 1 and bool(from_mid) and b.get('left') == 0, d + f'｜killed={killed}')


def make_certs():
    """測試用 CA（只活 2 天、只存在這次 CI）＋假網站憑證（www.pornhub.com、example.com）；私鑰簽完就刪"""
    d = os.path.join(OUT, 'tls')
    os.makedirs(d, exist_ok=True)

    def sh(*a):
        subprocess.run(a, check=True, capture_output=True, cwd=d)
    sh('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '2',
       '-subj', '/CN=Video Helper CI Test CA', '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
    sh('openssl', 'req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'leaf.key', '-out', 'leaf.csr', '-subj', '/CN=www.pornhub.com')
    with open(os.path.join(d, 'leaf.ext'), 'w') as f:
        f.write('subjectAltName=' + ','.join('DNS:' + h for h in TEST_HOSTS) + '\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n')
    sh('openssl', 'x509', '-req', '-in', 'leaf.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out', 'leaf.pem', '-days', '2', '-extfile', 'leaf.ext')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.path.join(d, 'leaf.pem'), os.path.join(d, 'leaf.key'))
    os.remove(os.path.join(d, 'ca.key'))
    os.remove(os.path.join(d, 'leaf.key'))
    return ctx, os.path.join(d, 'ca.pem')


def adb(*a, check=True, timeout=120):
    r = subprocess.run(['adb', *a], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"adb {' '.join(a)}：{r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def user_store(ca):
    """把測試 CA 裝進這台模擬器的「使用者憑證」（adb root；只有 CI 的模擬器，不碰手機、不進 APK）"""
    adb('root', check=False)
    adb('wait-for-device', timeout=60)
    time.sleep(3)
    h = subprocess.run(['openssl', 'x509', '-subject_hash_old', '-noout', '-in', ca], capture_output=True, text=True, check=True).stdout.strip()
    dst = f'/data/misc/user/0/cacerts-added/{h}.0'
    adb('push', ca, f'/data/local/tmp/{h}.0')
    out = adb('shell', f'mkdir -p /data/misc/user/0/cacerts-added && cp /data/local/tmp/{h}.0 {dst} && chown system:system {dst} '
                       f'&& chmod 644 {dst} && (restorecon {dst} 2>/dev/null; true) && ls -lZ {dst}', check=False).strip()
    adb('shell', 'rm', '-f', f'/data/local/tmp/{h}.0', check=False)
    root = adb('shell', 'id -u', check=False).strip() == '0'
    return dst in out, f'root={root}｜{out[-200:]}'


def write_config(extra=()):
    """GeckoView 測試設定檔（只有 debug 版讀；release 版的 TestHooks 是空殼）：所有 http／https 走代理（10.0.2.2＝模擬器看到的主機）"""
    text = ('prefs:\n'
            '  network.proxy.type: 1\n'
            f'  network.proxy.http: "10.0.2.2"\n  network.proxy.http_port: {PORT}\n'
            f'  network.proxy.ssl: "10.0.2.2"\n  network.proxy.ssl_port: {PORT}\n'
            '  network.proxy.no_proxies_on: ""\n'
            '  network.proxy.allow_hijacking_localhost: true\n'
            # 擋廣告量法靠「代理有沒有收到連線」：關掉預先連線、DNS 預取、預測，免得瀏覽器在擋之前就先連（只在測試設定檔）
            '  network.http.speculative-parallel-limit: 0\n'
            '  network.dns.disablePrefetch: true\n'
            '  network.predictor.enabled: false\n'
            + ''.join(f'  {k}: {v}\n' for k, v in extra))
    cfg = os.path.join(OUT, 'geckoview-config.yaml')
    with open(cfg, 'w') as f:
        f.write(text)
    adb('push', cfg, f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    adb('shell', 'chmod', '644', f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    RUN.setdefault('configs', []).append(text)


def metrics():
    """logcat 裡 VHMetrics 標籤的 JSON（只有種類、時間、狀態，不含網址）"""
    out = []
    for line in adb('logcat', '-d', '-s', 'VHMetrics:I', '-v', 'raw', check=False).splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def crashed():
    return [l for l in adb('logcat', '-d', '-b', 'crash', check=False).splitlines() if PKG in l or 'FATAL' in l]


def wait(pred, sec):
    end = time.time() + sec
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(1)
    return None


def tap_text(text, sec=60):
    """uiautomator 找畫面上文字剛好是 text 的元件，點它的中心（權限確認框的「安裝」）"""
    def find():
        adb('shell', 'uiautomator', 'dump', '/sdcard/vh-ui.xml', check=False)
        xml = adb('shell', 'cat', '/sdcard/vh-ui.xml', check=False)
        m = re.search(r'text="%s"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"' % re.escape(text), xml)
        return m and [int(x) for x in m.groups()]
    b = wait(find, sec)
    if not b:
        return False
    adb('shell', 'input', 'tap', str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2))
    return True


TRACE = {'on': False, 'label': ''}


def addon_snapshot():
    """診斷用：強制關閉 App 之前，記下 profile 的擴充紀錄（extensions.json 裡有沒有 uBO）和這段時間 Gecko 的 addons 紀錄"""
    if not TRACE['on']:
        return
    try:
        lines = [l for l in adb('logcat', '-d', check=False).splitlines() if 'addons.' in l][-12:]
        ej = adb('shell', f"run-as {PKG} sh -c 'cat files/mozilla/*/extensions.json 2>/dev/null'", check=False)
        # uBO 的安裝檔還在不在 profile 的擴充資料夾（Gecko 啟動掃描時找不到檔案就會把紀錄刪掉）
        xpis = adb('shell', f"run-as {PKG} sh -c 'ls -la files/mozilla/*/extensions/ 2>&1; ls -la files/mozilla/*/extensions/staged/ 2>&1'", check=False)
        st = adb('shell', f"run-as {PKG} sh -c 'stat -c %n:%s:%Y files/mozilla/*/extensions.json files/mozilla/*/addonStartup.json.lz4 2>/dev/null'", check=False)
        RUN.setdefault('addon_trace', []).append({'after': TRACE['label'], 'ubo_in_extensions_json': UBO_ID in ej,
                                                   'ubo_xpi_file': UBO_ID in xpis, 'extensions_dir': xpis.strip().splitlines()[-12:],
                                                   'files': st.strip().splitlines(), 'addons_log': lines})
    except Exception as e:
        RUN.setdefault('addon_trace', []).append({'after': TRACE['label'], 'error': str(e)[:200]})


def settle():
    """強制停止後，系統排程收到廣播才會取消這個 App 的背景工作。模擬器忙的時候廣播會晚到，把重開後新排的下載也取消掉
    （2026-12-23 PR #79：bg-stop reason 13、B2～B8 連帶失敗）→ 等已經送出的廣播都處理完再開 App"""
    try:
        adb('shell', 'am', 'wait-for-broadcast-barrier', '--flush-broadcast-loopers', check=False, timeout=60)
    except subprocess.TimeoutExpired:
        print('等廣播超過 60 秒，照樣繼續', flush=True)


def launch(extras, url=None, label=''):
    addon_snapshot()
    TRACE['label'] = label or json.dumps(extras, ensure_ascii=False)
    adb('shell', 'am', 'force-stop', PKG)
    settle()
    adb('logcat', '-c', check=False)
    adb('logcat', '-b', 'crash', '-c', check=False)
    cmd = ['shell', 'am', 'start', '-W', '-n', ACT, '--el', 'vh.test.readyWaitMs', '30000']
    for k, v in extras.items():
        cmd += ['--es', k, v]
    if url:
        # adb shell 會把參數交給手機上的 sh 再解讀一次：網址裡的 & 不加引號，後半段會被切掉（2026-12-24 PR #91：G1、G2 沒測到）
        cmd += ['-a', 'android.intent.action.VIEW', '-d', shlex.quote(url)]
    adb(*cmd)


DIAG = {'on': False}   # True＝目前的項目只記錄、不算通過條件（P2-10 方案 B：模擬器上跟 uBO 有關的）


def ok(name, cond, detail=''):
    if DIAG['on']:
        results.append({'name': '（診斷）' + name, 'ok': bool(cond), 'detail': detail, 'diag': True})
        print(f"{'✅' if cond else '➖'}（診斷，不算通過條件）{name}{'：' + detail if detail else ''}", flush=True)
        return
    results.append({'name': name, 'ok': bool(cond), 'detail': detail})
    print(f"{'✅' if cond else '❌'} {name}{'：' + detail if detail else ''}", flush=True)
    # GitHub 每個步驟最多只顯示 10 則 notice、10 則 warning：通過的只印在紀錄和摘要，不通過的才發 warning，
    # 留位置給最後的「P2-8 結果」notice（.github/emulator_streak.py 靠它算連續通過）
    if not cond:
        print(f"::warning title=P2-8 不通過 {name}::{detail[:900]}", flush=True)


def tls_check(title, key):
    """實際 TLS 驗證：開假網站，GeckoView 要接受測試 CA 簽的憑證才算過（沒有忽略憑證錯誤的設定）"""
    n0, e0 = len(TLS['ok']), len(TLS['err'])
    launch({'vh.test.builtin': 'off'}, f'https://www.pornhub.com/view_video.php?viewkey={key}-off')
    rep = wait(lambda: REPORTS.get(f'{key}-off'), 60)
    good = rep is not None and len(TLS['err']) == e0 and len(TLS['ok']) > n0
    detail = f"交握成功 {len(TLS['ok']) - n0} 次、失敗 {TLS['err'][e0:][:3]}、網頁回報 {rep}"
    ok(title, good, detail)
    return good, detail


def page_case(name, builtin, expect_ui, timeout=90):
    c = f"{name.split()[0]}-{builtin}"
    name = MODE['label'] + name
    n_tls = len(TLS['ok'])
    launch({'vh.test.builtin': builtin}, f"{MODE['scheme']}://www.pornhub.com/view_video.php?viewkey={c}")
    rep = wait(lambda: REPORTS.get(c), timeout)
    m = metrics()
    ready = [x for x in m if x.get('kind') == 'ext-ready']
    gate = [x for x in m if x.get('kind') == 'ready-gate']
    if builtin == 'on':
        ok(f'{name}：開頁前收到 ext.ready', gate and gate[-1].get('ready') is True and ready and ready[-1].get('ok') is True,
           json.dumps({'gate': gate[-1:] and {k: gate[-1].get(k) for k in ('waitedMs', 'ready')},
                       'ready': ready[-1:] and {k: ready[-1].get(k) for k in ('ok', 'version', 'matches', 'ms')}}, ensure_ascii=False))
    ui = rep['ui'] if rep else None
    ok(f'{name}：腳本{"有跑" if expect_ui else "沒跑"}', rep is not None and ((ui > 0) if expect_ui else (ui == 0)),
       f'網頁回報 {rep}' if rep else f"網頁沒回報（https 成功 {len(TLS['ok']) - n_tls} 次、失敗 {TLS['err'][-2:]}）")
    cr = crashed()
    ok(f'{name}：App 沒當掉', not cr, ' / '.join(cr[:3]))
    return m


UBO_ID = 'uBlock0@raymondhill.net'


def UBO_URL():
    """uBO 從 http 安裝（P2-10 實驗：改 https 會 InstallException: -1、裝不上，可能是擴充安裝只信任瀏覽器內建根憑證；
    不為了測試降低安全設定，所以留在 http。模擬器上 uBO 的項目只記錄，見 docs/mobile/08 §6）"""
    return 'http://example.com/vh-test/ubo.xpi'


def ubo_rules():
    """uBO 內建的過濾清單裡，8 個測試網域各自出現在哪些檔案（確認測試資源真的對得到 uBO 的規則，不是假設）"""
    out = {}
    try:
        z = zipfile.ZipFile(XPI)
        texts = {n: z.read(n).decode('utf-8', 'ignore') for n in z.namelist()
                 if n.startswith('assets/') and not n.endswith(('.json', '.png', '.svg')) and z.getinfo(n).file_size < 20_000_000}
        for t, h in AD_RES.items():
            base = '.'.join(h.split('.')[-2:])
            pat = re.compile(r'(^|\|\||[\s.])' + re.escape(base) + r'(\^|$|\s|/)', re.M)
            out[t] = {'domain': base, 'lists': sorted(n for n, txt in texts.items() if pat.search(txt))[:8]}
        out['_files'] = len(texts)
        # 外觀過濾探針的選擇器有沒有出現在 uBO 內建清單（通用隱藏規則 ##選擇器）；沒出現的探針，藏不藏都不能當證據
        cos = {}
        for sel in COSMETIC:
            core = re.sub(r'^[a-z]+', '', sel)            # ins.adsbygoogle → .adsbygoogle；div#ad_banner → #ad_banner
            pat = re.compile(r'(^|,)\s*##(' + re.escape(sel) + '|' + re.escape(core) + r')\s*$', re.M)
            cos[sel] = sorted(n for n, txt in texts.items() if pat.search(txt))[:6]
        out['_cosmetic'] = cos
    except Exception as e:
        out['_error'] = str(e)[:200]
    return out


def ubo_logs():
    """logcat 裡跟 uBO 有關的行（GeckoView 有開 consoleOutput；沒有就是空的＝無法從這裡觀測）"""
    return [l for l in adb('logcat', '-d', check=False).splitlines() if re.search(r'uBlock|uBO|raymondhill', l)][-15:]


def window_of(key, r):
    """第 r 輪的時間範圍：測試頁被載入 → 網頁回報"""
    hit = [t for t, c, rr in ADS_HITS if c == key and rr == r]
    rep = REPORTS.get(f'{key}#{r}')
    return (hit[-1] if hit else None, rep['t'] if rep else None), rep


def round_result(key, r):
    (t0, t1), rep = window_of(key, r)
    if t0 is None or t1 is None:
        return {'page_reported': False}
    seen = {h for t, h in REFUSED_T if t0 - 0.5 <= t <= t1 + 1}
    blocked = [t for t, h in AD_RES.items() if h not in seen]
    other = sorted({h for t, h in REFUSED_T if t0 - 0.5 <= t <= t1 + 1} - set(AD_RES.values()))
    return {'page_reported': True, 'blocked': blocked, 'attempted': [t for t in AD_RES if t not in blocked],
            'cos_hidden': rep.get('cos_hidden', []), 'other_https': other[:20]}


def ubo_state(lists):
    """每個時間點 uBO 在不在清單、是否啟用"""
    out = {}
    for x in lists:
        u = [e for e in x.get('exts', []) if e.get('id') == UBO_ID]
        out[str(x.get('at'))] = ('啟用' if u[0].get('enabled') else '停用') if u else '不在清單'
    return out


def ad_case(name, builtin, expect, ubo=False, r2_after=15, list_at='0,5,15,25'):
    """擋廣告（真實資源類型）兩輪：第 1 輪＝App 冷啟動第一頁（真實體驗，記錄）；第 2 輪＝同一個 App 15 秒後重新載入。
    expect：'base'＝兩輪 8 種都要連得出去；'r1'＝第 1 輪至少擋 1 種（內建版）；'r2'＝第 2 輪至少擋 1 種（uBO 的組）"""
    name = MODE['label'] + name
    key = re.sub(r'[^A-Za-z0-9-]', '', f"ads{name.split()[0]}-{builtin}")
    launch({'vh.test.builtin': builtin, 'vh.test.listAt': list_at}, f"{MODE['scheme']}://www.pornhub.com/vh-test/ads?c={key}&r=1&d={r2_after}", label=name)
    wait(lambda: REPORTS.get(f'{key}#1'), 60)
    wait(lambda: REPORTS.get(f'{key}#2'), r2_after + 60)
    time.sleep(3)
    m = metrics()
    lists = [x for x in m if x.get('kind') == 'test-ext-list']
    r1, r2 = round_result(key, '1'), round_result(key, '2')
    rec = {'round1_cold': r1, 'round2_after_15s': r2, 'ubo_in_list': ubo_state(lists), 'ubo_logs': ubo_logs() if ubo else []}
    RUN.setdefault('adblock', {})[name] = rec
    n1, n2 = len(r1.get('blocked', [])), len(r2.get('blocked', []))
    d = f"第 1 輪（冷啟動）擋 {n1}/8：{'、'.join(r1.get('blocked', [])) or '（沒有）'}｜第 2 輪（15 秒後）擋 {n2}/8：{'、'.join(r2.get('blocked', [])) or '（沒有）'}"
    if ubo:
        d += f"｜uBO 在清單：{rec['ubo_in_list']}｜外觀過濾藏起 {len(r2.get('cos_hidden', []))}/{len(COSMETIC)}"
    if expect == 'diag':
        print(f'（診斷，不算通過條件）{name}：{d}', flush=True)
        return rec
    if expect == 'base':
        good = r1.get('page_reported') and r2.get('page_reported') and n1 == 0 and n2 == 0
        title = '兩輪 8 種都連得出去（量法有效）'
    elif expect == 'r1':
        good = r1.get('page_reported') and n1 >= 1
        title = '第 1 輪至少擋下 1 種'
    else:
        good = r2.get('page_reported') and n2 >= 1
        title = '第 2 輪（等 15 秒後）至少擋下 1 種'
    ok(f'{name}：{title}', good, d)
    return rec


def diagnose_ubo(a2, a3, a4):
    """照審查訂的判讀表，把 uBO 的情況分類（只根據觀察到的；看不到的寫「無法觀測」）"""
    def s(rec):
        r2 = rec['round2_after_15s']
        present = any(v == '啟用' for v in rec['ubo_in_list'].values())
        last = rec['ubo_in_list'].get('25', rec['ubo_in_list'].get('15', '無紀錄'))
        return r2, present, last
    out = {}
    a2b = set(a2['round2_after_15s'].get('blocked', [])) if a2 else set()
    a2c = set(a2['round2_after_15s'].get('cos_hidden', [])) if a2 else set()
    for nm, rec, base, cbase in (('A3', a3, a2b, a2c), ('A4', a4, set(), set())):
        if not rec:
            continue
        r2, present, last = s(rec)
        extra = sorted(set(r2.get('blocked', [])) - base)
        cos = sorted(set(r2.get('cos_hidden', [])) - cbase)
        lists_loaded = '有證據（外觀過濾藏起 ' + '、'.join(cos) + '）' if cos else '無法從頁面觀測到（外觀過濾沒有藏任何探針）'
        if last != '啟用':
            verdict = 'uBO 仍未出現在清單／未啟用 → 支持載入或註冊問題（檢查 Extension Manager）'
        elif extra and cos:
            verdict = 'uBO 出現且有額外攔截 → 支持初始化延遲假說（再看第 1 輪冷啟動）'
        elif extra:
            verdict = 'uBO 出現且有額外攔截（外觀過濾沒觀測到）→ 傾向初始化延遲'
        elif cos:
            verdict = 'uBO 已初始化、過濾清單有載入（外觀過濾生效）但網路請求沒有額外攔截 → 初始化延遲假說不成立，查 GeckoView 與 uBO 的網路攔截相容性'
        else:
            verdict = 'uBO 出現但沒有額外攔截、也看不到過濾清單生效 → 可能是規則或攔截機制問題（看 ubo_rules、ubo_logs）'
        out[nm] = {'extra_blocked_vs_baseline': extra, 'cosmetic_extra': cos, 'filter_lists_loaded': lists_loaded,
                   'ubo_last_state': last, 'verdict': verdict}
    return out


def ext_list(m):
    lst = [x for x in m if x.get('kind') == 'test-ext-list']
    return lst[-1]['exts'] if lst else []


def jobs_case():
    """P3-1b 下載工作資料庫：寫入假工作 → 強制停止（launch 開頭會做）→ 重開，用真的 SQLite 確認恢復結果"""
    L = MODE['label']

    def run(mode):
        launch({'vh.test.builtin': 'off', 'vh.test.jobs': mode})
        r = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-jobs' and x.get('mode') == mode], 60)
        return r[-1] if r else {}
    a = run('seed')
    ok(L + 'J1 下載工作：寫入、取消會刪掉', a.get('ok') and a.get('states') == '1:running,2:verifying,3:paused,4:done', json.dumps(a, ensure_ascii=False))
    b = run('check')
    d = json.dumps(b, ensure_ascii=False)
    ok(L + 'J2 強制停止後重開：下載中、驗證中變成已中斷，其他不變', b.get('ok') and b.get('states') == '1:interrupted,2:interrupted,3:paused,4:done', d)
    ok(L + 'J3 已下載量以 .part 實際大小為準，續傳資料還在', b.get('bytes') == 5000 and b.get('total') == 9000 and b.get('etag') is True and b.get('urlKept') is True, d)
    ok(L + 'J4 完成、取消的網址已從資料庫檔案清掉', b.get('doneUrlGone') is True and b.get('cancelUrlGone') is True, d)
    ok(L + 'J5 同一個程序不會重複恢復（下載中不被誤標）', b.get('again') == 'running', d)


def old_ext_case():
    """P5-1 舊版 APK 留下的測試擴充：先裝一個同 id 的（只有 debug 版有），再用正式的清理函式移除"""
    launch({'vh.test.builtin': 'off', 'vh.test.oldExt': 'run'})
    look = lambda ev: [x for x in metrics() if x.get('kind') == 'test-old-ext' and x.get('ev') == ev]
    after = (wait(lambda: look('after') or look('error'), 60) or [{}])[-1]
    before = (look('before') or [{}])[-1]
    done = [x for x in metrics() if x.get('kind') == 'ext-retired']
    ok(MODE['label'] + 'R1 舊版留下的測試擴充會移除，其他擴充還在',
       before.get('n') == 1 and after.get('n') == 0 and after.get('all') == before.get('all', 0) - 1 and after.get('all') >= 1
       and any(x.get('ok') and x.get('id') == 'vh-probe@app' for x in done),
       json.dumps({'before': before, 'after': after, 'retired': done}, ensure_ascii=False))


def update_case():
    """P5-3 新版提示：假裝 GitHub 有新版／沒有新版（debug 版不連真的 GitHub）"""
    L = MODE['label']

    def got():
        return [x.get('result') for x in metrics() if x.get('kind') == 'app-update']

    def screen():
        adb('shell', 'uiautomator', 'dump', '/sdcard/vh-ui.xml', check=False)
        return adb('shell', 'cat', '/sdcard/vh-ui.xml', check=False)
    new, keep = {'vh.test.builtin': 'off', 'vh.test.update': '9.9.9'}, {'vh.test.updateKeep': '1'}      # keep＝不清掉「上次檢查的時間」
    popup = lambda: wait(lambda: '有新版 v9.9.9' in screen(), 60)  # noqa: E731
    launch(new)
    first = popup()
    time.sleep(2)
    launch({**new, **keep})                      # 沒按任何按鈕就被關掉（2026-12-25 實機遇到）
    ok(L + 'U4 提示還沒按就關掉 App：下次打開再提示', bool(first) and bool(popup()) and got() == ['Newer'], str(got()))
    later = tap_text('稍後', 30)
    time.sleep(2)
    launch({**new, **keep})
    ready = wait(lambda: 'text="⋮"' in screen(), 60)      # App 開好了（內建版關著時不會記 ready-gate，不能等那個）
    time.sleep(5)
    asked, shown = got(), '有新版' in screen()
    ok(L + 'U5 按了「稍後」：一天內不再檢查', bool(later) and bool(ready) and asked == [] and not shown,
       json.dumps({'按到稍後': bool(later), 'App 開好了': bool(ready), '又檢查了': asked, '又提示了': shown}, ensure_ascii=False))
    launch({'vh.test.builtin': 'off', 'vh.test.update': '9.9.9'})
    x = wait(lambda: (lambda u: u if '有新版 v9.9.9' in u else None)(screen()), 60) or ''
    ok(L + 'U1 有新版：開 App 就提示，按「略過這一版」', bool(x) and got() == ['Newer'] and tap_text('略過這一版', 30), str(got()))
    time.sleep(2)                                # 讓「略過」寫進設定檔，再強制停止
    launch({'vh.test.builtin': 'off', 'vh.test.update': '9.9.9'})
    r = wait(got, 60)
    time.sleep(3)
    ok(L + 'U2 略過的版本不再提示', r == ['Newer'] and '有新版' not in screen(), str(r))
    launch({'vh.test.builtin': 'off', 'vh.test.update': '0.0.1'})
    r = wait(got, 60)
    time.sleep(3)
    ok(L + 'U3 已經是最新版：不提示', r == ['Latest'] and '有新版' not in screen(), str(r))


def crash_case():
    """P5-6 當機紀錄：真的讓 App 閃退一次，重開後看得到位置、看不到訊息裡的網址"""
    launch({'vh.test.builtin': 'off', 'vh.test.crash': 'now'})
    died = wait(lambda: 'VHSECRET' in adb('logcat', '-d', '-b', 'crash', check=False), 60)
    time.sleep(3)
    launch({'vh.test.builtin': 'off', 'vh.test.crash': 'check'})
    r = (wait(lambda: [x for x in metrics() if x.get('kind') == 'test-crash'], 60) or [{}])[-1]
    ok(MODE['label'] + 'K1 閃退後重開：有位置和原因、沒有網址和檔名、可以清除',
       bool(died) and r.get('n') == 1 and r.get('where') is True and r.get('cause') is True and r.get('secret') is False
       and r.get('exit') == '閃退｜App' and r.get('cleared') is True, json.dumps(r, ensure_ascii=False))


def hosts_case():
    """P5-3：到這裡為止（還沒裝 uBO），App 自己連過的主機都要在隱私說明裡"""
    seen = set(TLS['refused']) - set(AD_RES.values())
    extra = sorted(seen - KNOWN_HOSTS)
    RUN['hosts'] = {'https': sorted(seen), 'http': sorted(set(PLAIN) - set(AD_RES.values()))}
    http = sorted(set(RUN['hosts']['http']) - KNOWN_HTTP)
    ok(MODE['label'] + 'W1 只連隱私說明列出的主機', bool(seen) and not extra and not http,
       f"不在清單：{extra}｜不該有的 http：{http}｜全部 https：{sorted(seen)}｜全部 http：{RUN['hosts']['http']}")


def bg_case():
    """P3-3 背景下載：debug 版的假下載（不連網）跑在真的 Android 系統排程上。工作 1、3、4 很大，2 很小"""
    L = MODE['label']
    JOB = '4000'

    def ev(kind, n=None, pid=None):
        return [x for x in metrics() if x.get('kind') == 'test-bg' and x.get('ev') == kind and (n is None or x.get('id') == n) and (pid is None or x.get('pid') != pid)]

    def last(n):
        p = ev('progress', n)
        return p[-1]['n'] if p else 0

    def grows(n, more, sec=40, pid=None):
        base = last(n)
        return wait(lambda: (lambda p: p and p[-1]['n'] >= base + more and p[-1])(ev('progress', n, pid)), sec)

    def button(action, n):
        adb('shell', f"am broadcast -n {PKG}/io.github.dadanny1122.videohelper.TransferActionReceiver -a {action} -d vhjob:b{n.zfill(31)}")

    def rerun(n, more, pid=None):
        """系統自己會再執行，但要等一段時間（退避）→ 催它一下"""
        for _ in range(4):
            got = grows(n, more, 12, pid)
            if got:
                return got
            adb('shell', 'cmd', 'jobscheduler', 'run', '-f', PKG, JOB, check=False)
        return None

    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'start'})
    a = wait(lambda: ev('start'), 60) or [{}]
    ok(L + 'B1 背景下載：系統接受排程、開始下載', a[-1].get('scheduled') is True and bool(grows('1', 2)), json.dumps(a[-1], ensure_ascii=False))
    n = len([x for x in metrics() if x.get('kind') == 'bg-start'])
    ok(L + 'B9 連續加 4 個，系統背景工作只開始一次', n == 1, f'開始 {n} 次')
    adb('shell', 'input', 'keyevent', 'HOME')
    adb('shell', 'input', 'keyevent', 'SLEEP')
    ok(L + 'B2 回到桌面、關螢幕後繼續下載', bool(grows('1', 10)), f"進度 {last('1')}")
    adb('shell', 'input', 'keyevent', 'WAKEUP')
    notes = adb('shell', 'dumpsys', 'notification', '--noredact', check=False)
    ok(L + 'B3 有下載通知，而且沒有片名', f'pkg={PKG}' in notes and '還有 3 部排隊' in notes and 'VHSECRETNAME' not in notes,
       '｜'.join(l.strip()[:120] for l in notes.splitlines() if 'android.text' in l)[:400])
    button('pause', '1')
    p = wait(lambda: ev('end', '1'), 20) or [{}]
    ok(L + 'B4 通知按鈕：暫停第 1 個，第 2 個做完，接著做第 3 個',
       p[-1].get('state') == 'paused' and bool(wait(lambda: ev('end', '2'), 30)) and bool(grows('3', 3)), json.dumps(p[-1], ensure_ascii=False))
    out = adb('shell', 'cmd', 'jobscheduler', 'timeout', PKG, JOB, check=False).strip()
    s = wait(lambda: [x for x in metrics() if x.get('kind') == 'bg-stop'], 20) or [{}]
    n = last('3')
    g = rerun('3', 2)
    ok(L + 'B5 系統叫停後自動從原本的進度繼續', s[-1].get('again') is True and bool(g) and g['n'] > n > 0, f'{out}｜{s[-1]}｜{n} → {g}')
    n = last('3')
    pid = adb('shell', 'pidof', PKG, check=False).strip()
    adb('shell', f'kill -9 {pid}', check=False)
    g = rerun('3', 2, pid=int(pid or 0))
    ok(L + 'B6 程序被砍掉後，系統重新叫起來、從原本的進度繼續', bool(g) and g['n'] > n > 0, f'pid {pid}｜{n} → {g}')
    button('cancel', '3')
    ok(L + 'B7 通知按鈕：取消第 3 個，接著做第 4 個', bool(wait(lambda: [x for x in ev('end', '3') if x['state'] == 'removed'], 20)) and bool(grows('4', 2)))
    if any(not r['ok'] for r in results if r['name'].startswith(L + 'B')):
        # launch 會清掉 logcat → 有失敗就先留一份完整的系統紀錄，才查得到是誰停掉工作
        with open(os.path.join(OUT, 'logcat-bg.txt'), 'w', encoding='utf-8') as f:
            f.write(adb('logcat', '-d', '-b', 'main,system,events', check=False))
    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'check'})           # launch 會先強制停止
    c = wait(lambda: ev('check'), 60) or [{}]
    ok(L + 'B8 強制停止後重開：沒有卡在「下載中」或「等待」', c[-1].get('states', '').split(',')[0] == '1:paused' and c[-1]['states'].endswith('4:interrupted')
       and '3:' not in c[-1]['states'] and 'queued' not in c[-1]['states'] and 'running' not in c[-1]['states'], json.dumps(c[-1], ensure_ascii=False))
    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'off'})
    wait(lambda: ev('off'), 60)


def save_case():
    """P3-4 驗證和存檔：真的 MediaStore 和 MediaExtractor（不連網）"""
    L = MODE['label']

    def run(mode):
        launch({'vh.test.builtin': 'off', 'vh.test.save': mode})
        r = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-save' and x.get('mode') == mode], 60)
        return r[-1] if r else {}
    a = run('run')
    d = json.dumps(a, ensure_ascii=False)
    ok(L + 'S1 存檔：內容和 SHA-256 正確、看得到、.part 已刪、記下實際解析度', a.get('r1') == 'done:64x64' and a.get('same') is True and a.get('partGone') is True and a.get('n1') == 1, d)
    ok(L + 'S2 只有聲音的檔被擋下，沒有存', a.get('r2') == 'failed:NO_VIDEO' and a.get('n2') == 0, d)
    ok(L + 'S3 被截斷的檔被擋下，沒有存', a.get('r3') == 'failed:MP4_TRUNCATED' and a.get('n3') == 0, d)
    ok(L + 'S4 舊版資料庫升級後資料還在', a.get('upgrade') is True, d)
    ok(L + 'S8 退回舊程式：下載清單還在或安全重建，之後再升級也不出錯（P5-5）', a.get('down') is True and a.get('upAgain') is True and a.get('rebuilt') is True, d)
    b = run('after')
    d = json.dumps(b, ensure_ascii=False)
    ok(L + 'S5 存到一半被強制停止：重開後存好，只有一個檔', a.get('ok') and b.get('s4') == 'interrupted' and b.get('r4') == 'done:64x64' and b.get('n4') == 1, d)
    # P3-6a：完成結果後面帶實際解析度（測試影片 64x64）；S6 是上次已存好、這次沒再讀影片，所以是空的
    ok(L + 'S6 已存好但還沒記成完成就被停：重開後不會存兩份', a.get('ok') and b.get('s5') == 'interrupted' and b.get('r5') == 'done:' and b.get('n5') == 1, d)
    ok(L + 'S7 測試檔都清掉了', b.get('ok') is True and b.get('left') == 0, d)


def list_case():
    """P3-5a 下載清單：真的點畫面（假下載，不連網）。工作 1、3、4 很大，2 很小"""
    L = MODE['label']

    def ui():
        adb('shell', 'uiautomator', 'dump', '/sdcard/vh-ui.xml', check=False)
        return adb('shell', 'cat', '/sdcard/vh-ui.xml', check=False)

    def ended(n, state):
        return bool(wait(lambda: [x for x in metrics() if x.get('kind') == 'test-bg' and x.get('ev') == 'end' and x.get('id') == n and x.get('state') == state], 30))

    def texts(x):
        return '｜'.join(t for t in re.findall(r'text="([^"]+)"', x))[:600]
    # 模擬器預設畫面很小，清單後面幾列會在畫面外、uiautomator 看不到 → 暫時換成一般手機大小
    adb('shell', 'wm', 'size', '1080x2400')
    adb('shell', 'wm', 'density', '400')
    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'start'})
    wait(lambda: [x for x in metrics() if x.get('kind') == 'test-bg' and x.get('ev') == 'progress'], 60)
    opened = tap_text('⋮', 30) and tap_text('下載清單…', 30)
    x = wait(lambda: (lambda u: u if 'VHSECRETNAME1.mp4' in u else None)(ui()), 30) or ''
    ok(L + 'L1 清單：打得開，看得到下載中和等待中', bool(opened) and '下載中｜' in x and x.count('text="等待中"') == 3, texts(x))
    ok(L + 'L2 按「暫停」：第 1 個暫停，接著做下一個', tap_text('暫停', 30) and ended('1', 'paused') and ended('2', 'done'))
    shown = wait(lambda: '已暫停｜' in ui(), 20)
    tapped = tap_text('繼續', 30)
    x = wait(lambda: (lambda u: u if '下載清單' in u and '已暫停｜' not in u else None)(ui()), 20) or ''
    ok(L + 'L3 按「繼續」：排回等待', bool(shown) and tapped and 'VHSECRETNAME1.mp4' in x, texts(x))
    ok(L + 'L4 按「取消」要再確認一次，才真的取消', tap_text('取消', 30) and tap_text('取消下載', 30) and ended('3', 'removed'))
    # P3-6：實機上完成的那一列被誤按「清除」不見了 → 也要確認，按「不要」什麼都不變
    def acts():
        return [x.get('act') for x in metrics() if x.get('kind') == 'list-act']
    has2 = wait(lambda: 'VHSECRETNAME2.mp4' in ui(), 20)
    asked = tap_text('清除', 30) and tap_text('不要', 30)
    kept = wait(lambda: (lambda u: u if '下載清單' in u and 'VHSECRETNAME2.mp4' in u and 'text="拿掉"' not in u else None)(ui()), 20)
    ok(L + 'L5 按「清除」要再確認，按「不要」那一列還在', bool(has2) and asked and bool(kept) and '清除' not in acts(), str(acts()))
    gone = tap_text('清除', 30) and tap_text('拿掉', 30) and wait(lambda: (lambda u: '下載清單' in u and 'VHSECRETNAME2.mp4' not in u)(ui()), 20)
    a = acts()
    ok(L + 'L6 按「拿掉」才拿掉；按過的按鈕都有紀錄', bool(gone) and a.count('清除') == 1 and {'暫停', '繼續', '取消'} <= set(a), str(a))
    adb('shell', 'wm', 'size', 'reset')
    adb('shell', 'wm', 'density', 'reset')
    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'off'})
    wait(lambda: [x for x in metrics() if x.get('kind') == 'test-bg' and x.get('ev') == 'off'], 60)


def p62_case():
    """P6-2：加密連線、說明頁、網頁程序被收走、全螢幕、清除瀏覽資料。用真的畫面操作，不走捷徑"""
    import urllib.parse
    L = MODE['label']
    off = {'vh.test.builtin': 'off'}

    def url(c, go=''):
        return f"{MODE['scheme']}://www.pornhub.com/vh-test/p62?c={c}" + ('&go=' + urllib.parse.quote(go, safe='') if go else '')

    def seen(c, n=1, sec=60):
        return wait(lambda: len(P62.get(c, [])) >= n, sec)

    def got(kind, **kv):
        return [x for x in metrics() if x.get('kind') == kind and all(x.get(k) == v for k, v in kv.items())]

    def ui():
        adb('shell', 'uiautomator', 'dump', '/sdcard/vh-ui.xml', check=False)
        return adb('shell', 'cat', '/sdcard/vh-ui.xml', check=False)

    def kill_tabs():
        """砍掉這個 App 的網頁程序（App 自己的程序不動），跟系統記憶體不夠時一樣"""
        ps = [l.split() for l in adb('shell', 'ps', '-A', '-o', 'PID,NAME', check=False).splitlines()]
        pids = [p[0] for p in ps if len(p) == 2 and p[1].startswith(PKG + ':') and 'tab' in p[1].lower()]
        if pids:
            adb('shell', 'kill', '-9', *pids, check=False)
        return len(pids)

    def j(**kv):
        return json.dumps(kv, ensure_ascii=False)

    def bar():
        """網址列現在的字"""
        m = re.search(r'text="([^"]*)"[^>]*class="android\.widget\.EditText"', ui())
        return m.group(1) if m else ''
    adb('shell', 'wm', 'size', '1080x2400')
    adb('shell', 'wm', 'density', '400')

    if MODE['scheme'] == 'https':
        launch(off, url('G1', 'http://example.com/vh-test/p62?c=G1h'))
        hit = seen('G1h')
        leak = [u for u in PLAIN_URLS if 'G1h' in u]
        ok(L + 'G1 點到 http 的網址：自動改走 https，沒有送出沒加密的請求', bool(hit) and not leak, j(到達=P62.get('G1h'), 沒加密=leak))
        launch(off, url('G2', 'http://nohttps.example.org/vhsecret'))
        e = wait(lambda: got('load-error'), 60) or []
        leak = [u for u in PLAIN_URLS if 'vhsecret' in u]
        ok(L + 'G2 網站沒有 https：擋下來並顯示說明頁，網址沒有外洩', bool(e) and not leak and 'nohttps.example.org' in TLS['refused'], j(error=e, leak=leak, 試過連線='nohttps.example.org' in TLS['refused']))
        shown = wait(lambda: (lambda b: b if 'nohttps.example.org' in b and 'vh-test/p62' not in b else None)(bar()), 20)
        ok(L + 'G9 網址列：打不開的說明頁顯示打不開的那個網址', bool(shown), j(網址列=bar()))

    NOCONTENT.clear()
    launch(off, url('G10', f"{MODE['scheme']}://www.pornhub.com/vh-test/nocontent"))
    first = seen('G10')
    hit = wait(lambda: NOCONTENT, 60)
    time.sleep(3)
    shown = bar()
    ok(L + 'G10 網址列：沒有換頁的網址（204）不顯示，還是目前這一頁',
       bool(first) and bool(hit) and 'c=G10' in shown and '/vh-test/nocontent' not in shown, j(網址列=shown, 有打開204=bool(hit)))

    launch(off, url('G3'))
    first = seen('G3')
    n = kill_tabs()
    back = seen('G3', 2)
    ok(L + 'G3 正在看的網頁程序被砍：自己重新打開同一頁', bool(first) and n > 0 and bool(back) and bool(got('tab-revived')),
       j(砍掉=n, load=P62.get('G3'), lost=got('tab-lost'), revived=got('tab-revived')))

    launch(off, url('G4'))
    first = seen('G4')
    adb('shell', 'input', 'keyevent', '223')     # 關螢幕＝App 到背景
    time.sleep(5)
    n = kill_tabs()
    time.sleep(6)
    early = got('tab-revived')
    adb('shell', 'input', 'keyevent', '224')
    adb('shell', 'wm', 'dismiss-keyguard', check=False)
    back = seen('G4', 2)
    ok(L + 'G4 在背景時網頁程序被收走：背景不重開，回到畫面才重開同一頁', bool(first) and n > 0 and not early and bool(back),
       j(砍掉=n, 太早重開=early, load=P62.get('G4'), lost=got('tab-lost'), revived=got('tab-revived')))

    launch(off, url('G5'))
    seen('G5')
    time.sleep(2)
    adb('shell', 'input', 'tap', '540', '1300')
    on = wait(lambda: got('full', on=True), 30)
    time.sleep(2)
    x = ui()
    adb('shell', 'input', 'keyevent', '4')
    gone = wait(lambda: got('full', on=False), 30)
    time.sleep(2)
    y = ui()
    ok(L + 'G5 全螢幕：網址列收起來；按返回先離開全螢幕，網頁還在',
       bool(on) and 'text="⋮"' not in x and bool(gone) and 'text="⋮"' in y and len(P62.get('G5', [])) == 1,
       j(full=got('full'), 全螢幕時有選單鈕='text="⋮"' in x, 離開後有選單鈕='text="⋮"' in y, load=P62.get('G5')))

    def ext_files():
        """擴充功能自己的資料檔（內建版的設定存在這裡）"""
        t = adb('shell', f"run-as {PKG} sh -c 'ls -d files/mozilla/*/storage/default/moz-extension*/idb/*.sqlite 2>/dev/null'", check=False)
        return sorted(re.findall(r'moz-extension\S+\.sqlite', t))

    def visit(c):
        launch(off, url(c))
        seen(c)
        return (P62.get(c) or [{}])[-1]
    visit('G6a')
    kept = visit('G6b')
    ext0 = ext_files()
    asked = tap_text('⋮', 30) and tap_text('清除瀏覽資料…', 30) and tap_text('清除', 30)
    done = wait(lambda: got('clear-data'), 60) or [{}]
    ext1 = ext_files()
    after = visit('G6c')
    ok(L + 'G6 清除瀏覽資料：清之前留得住，清完 Cookie 和網站資料都沒了',
       kept == {'ck': 1, 'ls': 1} and bool(asked) and done[-1].get('ok') is True and after == {'ck': 0, 'ls': 0},
       j(清之前=kept, 清除=done[-1], 清之後=after))
    ok(L + 'G7 清除瀏覽資料：擴充功能自己的資料還在', bool(ext0) and set(ext0) <= set(ext1), j(前=ext0, 後=ext1))
    asked = tap_text('⋮', 30) and tap_text('清除瀏覽資料…', 30) and tap_text('每次開 App 都清', 30)
    time.sleep(2)                                # 讓設定寫進檔案，再強制停止
    auto = visit('G8')
    d = got('clear-data')
    undo = tap_text('⋮', 30) and tap_text('清除瀏覽資料…', 30) and tap_text('關閉自動清除', 30)
    time.sleep(2)
    again = visit('G8b')
    ok(L + 'G8 每次開 App 都清：重開就清掉；關閉之後會留住',
       bool(asked) and auto == {'ck': 0, 'ls': 0} and bool(d and d[-1].get('ok')) and bool(undo) and again == {'ck': 1, 'ls': 1},
       j(自動清除後=auto, clear=d, 關閉後=again))
    adb('shell', 'wm', 'size', 'reset')
    adb('shell', 'wm', 'density', 'reset')


def pc_case():
    """P7-1b 家裡的電腦。電腦那邊是真的服務（.github/link_test.py --serve），金鑰用真的 Android Keystore"""
    import tempfile
    L = MODE['label']
    py = os.environ.get('VH_PC_PYTHON') or sys.executable
    pc = subprocess.Popen([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'link_test.py'), '--serve', tempfile.mkdtemp()],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8', env=dict(os.environ, PYTHONIOENCODING='utf-8'))

    def ask(cmd, **k):
        pc.stdin.write(json.dumps(dict(k, cmd=cmd), ensure_ascii=False) + '\n')
        pc.stdin.flush()
        return json.loads(pc.stdout.readline())

    def ui():
        adb('shell', 'uiautomator', 'dump', '/sdcard/vh-ui.xml', check=False)
        return adb('shell', 'cat', '/sdcard/vh-ui.xml', check=False)

    def see(*words, sec=30):
        """畫面上同時出現這些字 → 回傳畫面，沒有回 None"""
        return wait(lambda: (lambda x: x if all(w in x for w in words) else None)(ui()), sec)

    def texts():
        return '｜'.join(t for t in re.findall(r'text="([^"]+)"', ui()))[:700]

    def screen(url=None, ready=None):
        launch({'vh.test.builtin': 'off'}, url)
        wait(ready, 60) if ready else time.sleep(4)
        return tap_text('⋮', 30) and tap_text('家裡的電腦…', 30)

    def dial():
        if not tap_text('自己輸入電腦位址', 30):
            return False
        x = see('電腦的位址', 'android.widget.EditText') or ''
        m = re.search(r'class="android\.widget\.EditText"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x)
        if not m:
            return False
        b = [int(v) for v in m.groups()]
        adb('shell', 'input', 'tap', str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2))
        time.sleep(1)
        adb('shell', 'input', 'text', '10.0.2.2')
        time.sleep(1)
        return tap_text('連線', 30)
    adb('shell', 'wm', 'size', '1080x2400')
    adb('shell', 'wm', 'density', '400')
    try:
        port = json.loads(pc.stdout.readline())['port']
        opened = screen()
        miss = tap_text('配對', 30) and see('找不到電腦', sec=40)
        ok(L + 'P1 還沒配對：打得開；找不到電腦時說怎麼辦', bool(opened) and port == 47341 and bool(miss), texts())
        ok(L + 'P2 電腦沒在等配對：說得出原因', dial() and bool(see('電腦現在沒有在等配對')), texts())
        ask('open')
        shown = dial() and see('等你在電腦輸入')
        m = re.search(r'content-desc="(\d{6})"', shown or '')
        bad = ask('confirm', code='%06d' % ((int(m.group(1)) + 1) % 1000000)) if m else {}
        good = ask('confirm', code=m.group(1)) if m else {}
        asked = see('電腦有沒有顯示「配對完成」？', sec=40)
        paired = bool(asked) and tap_text('有', 30) and see('電腦：測試電腦', '連得到', sec=40)
        info = ask('info')
        ok(L + 'P3 配對：輸錯不行、輸入手機上的 6 位數才行，確認後連得到', bool(m) and bad.get('ok') is False and good.get('ok') is True and bool(paired) and len(info['phones']) == 1,
           json.dumps({'錯的': bad, '對的': good, '手機': info['phones'], '畫面': texts()}, ensure_ascii=False))
        page = f"{MODE['scheme']}://www.pornhub.com/vh-test/p62?c=PC4"
        opened = screen(page, lambda: P62.get('PC4'))                           # App 重開過：配對、金鑰都要還在
        sent = opened and tap_text('把這一頁送到電腦', 40) and wait(lambda: ask('info')['got'], 30)
        reading = bool(sent) and bool(see('（讀取中的影片）', sec=30))               # 先看到「讀取中」才給片名：片名沒跟著換就一定抓得到
        if sent:
            ask('status', status='下載中', progress=42, title='測試片', error='')
        prog = reading and see('測試片', '下載中 42%', sec=30)
        ok(L + 'P4 重開 App 後把這一頁送到電腦，看得到進度', bool(sent) and sent[-1][1] == page and sent[-1][3] is None and bool(prog),
           json.dumps({'電腦收到': sent, '畫面': texts()}, ensure_ascii=False))
        launch({'vh.test.builtin': 'off', 'vh.test.pcask': '1'})
        asked = see('要下載這部影片嗎？', '送到電腦', sec=40)
        time.sleep(1.5)                                 # 出現後 0.8 秒內按不下去
        n = len(ask('info')['got'])
        tap_text('送到電腦', 30)
        got = wait(lambda: (lambda g: g if len(g) > n else None)(ask('info')['got']), 30) or [[None] * 4]
        ok(L + 'P5 確認畫面按「送到電腦」：片名、畫質、影片位址都對', bool(asked) and got[-1][1:] == ['https://www.xvideos.com/video.abc123/x', 720, {
            'url': 'https://cdn77-vid.xvideos-cdn.com/a/v.mp4', 'referer': 'https://www.xvideos.com/video.abc123/x', 'title': '測試片'}], json.dumps(got[-1], ensure_ascii=False))
        ask('stop')
        opened = screen()
        off = see('連不到電腦', sec=40)
        ask('start')
        on = see('✅ 連得到', sec=40)
        ok(L + 'P6 電腦關掉：說連不到；電腦回來：自己恢復', bool(opened) and bool(off) and bool(on), texts())
        # P7-2c 看電腦裡的影片
        def watch(why, sec):
            return wait(lambda: next((m for m in reversed(metrics()) if m.get('kind') == 'pc-watch' and m.get('what') == why), None), sec) or {}
        no = tap_text('看電腦裡的影片', 40) and see('電腦還沒有允許這支手機看影片', sec=40)
        ok(L + 'P8 電腦沒打勾：看不到清單，說得出要去哪裡打勾', bool(no) and '電腦裡的片' not in no, texts())
        ask('watch', on=True)
        shown = tap_text('再試一次', 30) and see('電腦裡的片', 'xvideos.com・180p', sec=40)
        ok(L + 'P9 打勾之後看得到清單，沒有網址和檔案位置', bool(shown) and 'video.abc123' not in shown and 'watch.mp4' not in shown, texts())
        secure = any(PKG in w and re.search(r'\bSECURE\b', w) for w in adb('shell', 'dumpsys', 'window', 'windows', check=False).split('Window #'))
        began = tap_text('電腦裡的片', 30) and watch('start', 60)
        time.sleep(6)                                               # 播一下；控制列自己收起來
        hidden = '退 10 秒' not in ui()
        # 暫停：控制列回來、畫面靜止。用觸控操作時，第一下空白鍵會被 Android 拿去「離開觸控模式」，App 收不到
        # （2026-12-25 PR #100：影片一路播完），所以先用耳機的播放／暫停鍵，不行再按兩次空白鍵
        a = used = None
        for key in ('KEYCODE_MEDIA_PLAY_PAUSE', 'KEYCODE_SPACE', 'KEYCODE_SPACE'):
            adb('shell', 'input', 'keyevent', key)
            a, used = re.search(r'text="(0):(\d\d)／1:00"', see('播放', '／1:00', sec=10) or ''), key
            if a:
                break
        moved = a and tap_text('進 10 秒', 30) and wait(lambda: (lambda b: b if b and int(b.group(1)) * 60 + int(b.group(2)) >= int(a.group(2)) + 9 else None)(
            re.search(r'text="(\d+):(\d\d)／1:00"', ui())), 30)
        back = tap_text('關閉', 30) and see('電腦裡的片', '只能看', sec=30)
        end = watch('close', 20)
        ok(L + 'P10 真的播得出來、暫停、跳 10 秒、關掉回到清單', bool(began) and began.get('w') == 320 and began.get('sec') == 60 and hidden and bool(a) and int(a.group(2)) >= 2
           and bool(moved) and bool(back) and end.get('seeks') == 1 and end.get('why') == '',
           json.dumps({'開始': began, '收起控制': hidden, '暫停在': a and a.group(0), '按鍵': used, '跳之後': moved and moved.group(0), '結束': end, '畫面': texts()}, ensure_ascii=False))
        tap_text('電腦裡的片', 30)
        time.sleep(4)
        adb('shell', 'input', 'keyevent', 'KEYCODE_HOME')
        left = wait(lambda: len([m for m in metrics() if m.get('kind') == 'pc-watch' and m.get('what') == 'close']) >= 2, 20)
        time.sleep(3)                                                   # 離開之後才問：App 在背景也要送得完（太早問會拿到 P10 存的）
        at = (ask('seen')['at'] or [0])[0]
        adb('shell', 'am', 'start', '-W', '-n', ACT)
        again = see('家裡的電腦', '連得到', sec=40)
        ok(L + 'P11 離開 App：播放和清單都關掉；視窗不能截圖', bool(left) and bool(again) and '電腦裡的片' not in again and secure, json.dumps({'關掉': bool(left), '不能截圖': secure, '畫面': texts()}, ensure_ascii=False))
        try:
            pin = adb('shell', 'locksettings', 'set-pin', '2468', check=False)
            tap_text('看電腦裡的影片', 40)
            time.sleep(6)
            locked = '電腦裡的片' not in ui()
            adb('shell', 'input', 'text', '2468')
            adb('shell', 'input', 'keyevent', 'KEYCODE_ENTER')
            free = see('電腦裡的片', '只能看', sec=40)
            ok(L + 'P12 有螢幕鎖：輸入 PIN 才看得到清單', locked and bool(free) and '沒有設螢幕鎖' not in free, json.dumps({'設 PIN': pin.strip()[:80], '鎖著': locked, '畫面': texts()}, ensure_ascii=False))
            listed = f'看到 0:{at:02d}' in (free or '')
            n = len([m for m in metrics() if m.get('kind') == 'pc-watch' and m.get('what') == 'start'])
            tap_text('電腦裡的片', 30)
            began = wait(lambda: (lambda s: s[-1] if len(s) > n else None)([m for m in metrics() if m.get('kind') == 'pc-watch' and m.get('what') == 'start']), 60) or {}
            where = lambda: (lambda b: int(b.group(1)) * 60 + int(b.group(2)) if b else None)(re.search(r'text="(\d+):(\d\d)／1:00"', ui()))  # noqa: E731
            adb('shell', 'input', 'keyevent', 'KEYCODE_MEDIA_PLAY_PAUSE')     # 播放中控制列會自己收起來，先暫停
            line = see(f'從 0:{at:02d} 接著看', '從頭播', sec=20)
            here = where()
            tap_text('從頭播', 30)
            time.sleep(2)
            adb('shell', 'input', 'keyevent', 'KEYCODE_MEDIA_PLAY_PAUSE')
            top = wait(where, 20)
            ok(L + 'P13 接著看：電腦記得離開時的位置，再打開從那裡開始；「從頭播」會回到開頭', at >= 10 and listed and began.get('from') == at and bool(line)
               and here is not None and at - 1 <= here <= at + 25 and top is not None and top < at,
               json.dumps({'電腦記的': at, '清單有寫': listed, '開始': began, '有說明': bool(line), '暫停在': here, '從頭播之後': top, '畫面': texts()}, ensure_ascii=False))
        finally:
            adb('shell', 'locksettings', 'clear', '--old', '2468', check=False)
        opened = screen()
        gone = tap_text('取消配對', 30) and see('取消和「測試電腦」的配對') and tap_text('取消配對', 30) and see('自己輸入電腦位址', sec=40)
        info = ask('info')
        ok(L + 'P7 手機取消配對：兩邊都忘掉', bool(gone) and info['phones'] == [], json.dumps({'電腦上的手機': info['phones'], '畫面': texts()}, ensure_ascii=False))
    except (ValueError, OSError, KeyError) as e:
        ok(L + 'P0 電腦服務要一直活著', False, f'{type(e).__name__}：{e}')
    finally:
        pc.kill()
        adb('shell', 'wm', 'size', 'reset')
        adb('shell', 'wm', 'density', 'reset')


def button_case():
    """P3-5b 按了「下載」之後走新方式還是舊方式（假下載，不連網）"""
    launch({'vh.test.builtin': 'off', 'vh.test.btn': '1'})
    r = (wait(lambda: [x for x in metrics() if x.get('kind') == 'test-btn'], 90) or [{}])[-1]
    d = json.dumps(r, ensure_ascii=False)
    L = MODE['label']
    ok(L + 'D1 預設走背景下載', r.get('default') == 'new' and r.get('otherSite') == 'new', d)
    ok(L + 'D2 選了舊方式 → 不進背景佇列', r.get('setting') == 'old' and r.get('settingJob') is False, d)
    ok(L + 'D3 「改用舊方式」只有下一次有效', r.get('once') == 'old' and r.get('after') == 'new', d)
    launch({'vh.test.builtin': 'off', 'vh.test.bg': 'off'})
    wait(lambda: [x for x in metrics() if x.get('kind') == 'test-bg' and x.get('ev') == 'off'], 60)


def run_cases(ca_b64):
    L = MODE['label']
    net_case(ca_b64)
    old_ext_case()
    update_case()
    crash_case()
    jobs_case()
    bg_case()
    save_case()
    list_case()
    button_case()
    pc_case()
    page_case('1 內建版關', 'off', expect_ui=False)
    ad_case('A1 擋廣告：內建版關、沒有 uBO', 'off', 'base')
    page_case('2 內建版開', 'on', expect_ui=True)
    a2 = ad_case('A2 擋廣告：內建版開', 'on', 'r1')
    hosts_case()
    p62_case()                         # 在 W1 之後：這裡會故意去連沒有 https 的網站
    # 3 裝 uBO：從假網站下載固定版本的 xpi（CI 已核對 sha256）；權限確認框照樣跳，按「安裝」
    TRACE['on'] = True                 # 從這裡開始，每次重開 App 前記下擴充紀錄（找 uBO 在哪一步不見）
    DIAG['on'] = True                  # 方案 B：從裝 uBO 開始的項目只記錄、不算通過條件
    launch({'vh.test.builtin': 'on', 'vh.test.install': UBO_URL()}, label='3 裝 uBO')
    ok(L + '3 裝 uBO：跳出權限確認、按下「安裝」', tap_text('安裝', 90))
    inst = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-install'], 90)
    ok(L + '3 裝 uBO：安裝完成', bool(inst and inst[-1].get('ok')), json.dumps(inst and inst[-1], ensure_ascii=False))
    ubo = [e for e in (wait(lambda: ext_list(metrics()), 30) or []) if e.get('id') == 'uBlock0@raymondhill.net']
    ok(L + '3 裝 uBO：uBO 是啟用的', bool(ubo and ubo[0].get('enabled')), json.dumps(ubo, ensure_ascii=False))
    m = page_case('4 內建版開＋uBO', 'on', expect_ui=True)
    lst = ext_list(m)
    ok(L + '4 內建版開＋uBO：兩個都是啟用的',
       any(e['id'] == 'uBlock0@raymondhill.net' and e['enabled'] for e in lst) and any(e['id'] == 'video-helper@app' and e['enabled'] for e in lst),
       json.dumps(lst, ensure_ascii=False))
    a3 = ad_case('A3 擋廣告：內建版開＋uBO', 'on', 'r2', ubo=True)
    page_case('5 內建版關＋uBO', 'off', expect_ui=False)
    a4 = ad_case('A4 擋廣告：內建版關＋uBO', 'off', 'r2', ubo=True)
    RUN['ubo_diagnosis'] = diagnose_ubo(a2, a3, a4)
    for nm, v in RUN['ubo_diagnosis'].items():
        print(f"::notice title=P2-10 uBO 判讀 {nm}::{v['verdict']}", flush=True)
    DIAG['on'] = False


def main():
    global CTX
    CTX, ca = make_certs()
    RUN['ubo_rules'] = ubo_rules()      # 8 個測試網域在 uBO 內建清單裡的哪些檔案（先確認規則對得到）
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    net_server()
    with open(ca) as f:
        ca_b64 = base64.b64encode(ssl.PEM_cert_to_DER_cert(f.read())).decode()

    # ---- 準備（任何一步沒成功＝環境問題，結果 INCONCLUSIVE，不算通過也不算失敗）----
    put, detail = user_store(ca)
    RUN['setup']['user_ca'] = detail
    if not put:
        RUN['setup']['error'] = '測試 CA 裝不進模擬器的使用者憑證（adb root？）'
        return
    write_config([('security.enterprise_roots.enabled', 'true')])
    adb('install', '-r', '-g', APK, timeout=300)
    adb('shell', 'am', 'set-debug-app', '--persistent', PKG)
    RUN['setup']['android'] = adb('shell', 'getprop', 'ro.build.version.release').strip() + ' API ' + adb('shell', 'getprop', 'ro.build.version.sdk').strip()
    # 暖身：第一次開 GeckoView 要解壓、建 profile，很慢；等內建擴充裝好再開始算
    launch({'vh.test.builtin': 'on'})
    if wait(lambda: any(x.get('kind') == 'ext-ready' for x in metrics()), 180) is None:
        RUN['setup']['error'] = '第一次啟動 3 分鐘內沒收到 ext.ready'
        return
    RUN['setup']['warmup'] = 'ok'

    # ---- https（Android 使用者憑證）：實際 TLS 驗證 ----
    good, detail = tls_check('https 實際 TLS 連線（Android 使用者憑證）：GeckoView 信任測試 CA', '0')
    RUN['https'] = {'ok': good, 'detail': detail}
    if not good:
        # ---- http 備案：https 建不起來才用；測試設定檔關 HSTS 預載，只為了把功能案例跑完 ----
        RUN['https']['reason'] = 'GeckoView 不接受測試 CA 簽的憑證（細節見 detail、tls）'
        RUN['fallback'] = {'used': True, 'reason': 'https 實際 TLS 驗證沒過'}
        write_config([('network.stricttransportsecurity.preloadlist', 'false')])
        MODE.update(scheme='http', label='（http 備案）')
    run_cases(ca_b64)
    cases_ok = all(r['ok'] for r in results if r['name'] != results[0]['name'] and not r.get('diag')) if results else False
    if good:
        RUN['status'] = 'HTTPS_USER_CA_PASS' if cases_ok else 'HTTPS_USER_CA_FAIL'
    else:
        RUN['status'] = 'HTTP_FALLBACK_PASS' if cases_ok else 'HTTP_FALLBACK_FAIL'
        RUN['fallback']['cases_ok'] = cases_ok


def finish():
    try:
        adb('shell', 'screencap', '-p', '/sdcard/vh-last.png', check=False)
        adb('pull', '/sdcard/vh-last.png', os.path.join(OUT, 'last.png'), check=False)
        with open(os.path.join(OUT, 'logcat.txt'), 'w') as f:
            f.write(adb('logcat', '-d', '-s', 'VHMetrics:I', 'VHPort:*', 'GeckoConsole:*', check=False))
    except Exception:
        pass
    st = RUN['status']
    fails = [r['name'] for r in results if not r['ok'] and not r.get('diag')]
    req = [r for r in results if not r.get('diag')]
    diag = [r for r in results if r.get('diag')]
    with open(os.path.join(OUT, 'emulator.json'), 'w', encoding='utf-8') as f:
        json.dump({**RUN, 'results': results, 'reports': REPORTS, 'tls': TLS}, f, ensure_ascii=False, indent=1)
    msg = {'HTTPS_USER_CA_PASS': 'https 路徑全部通過', 'HTTPS_USER_CA_FAIL': 'https 路徑有案例不通過',
           'HTTP_FALLBACK_PASS': 'https 沒通，http 備案的功能案例通過（不算 https 通過）',
           'HTTP_FALLBACK_FAIL': 'https 沒通，http 備案也有案例不通過',
           'INCONCLUSIVE': '環境問題、沒跑完（不算通過）'}[st]
    print(f"::notice title=P2-8 結果::{st}｜{msg}｜必要 {len(req) - len(fails)}/{len(req)} 項通過｜診斷 {sum(r['ok'] for r in diag)}/{len(diag)}（只記錄）", flush=True)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(f"### P2-8 模擬器：`{st}`\n{msg}\n\n" + ''.join(f"- {'✅' if r['ok'] else ('➖' if r.get('diag') else '❌')} {r['name']}\n" for r in results))
    if fails:
        print('::error title=P2-8 模擬器::不通過：' + '、'.join(fails), flush=True)
    if st == 'INCONCLUSIVE':
        print(f"::error title=P2-8 模擬器::INCONCLUSIVE：{RUN['setup'].get('error', '')}", flush=True)
    return 0 if st == 'HTTPS_USER_CA_PASS' else 1


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        RUN['status'] = 'INCONCLUSIVE'
        RUN['setup']['error'] = f'例外：{e}'[:300]
        traceback.print_exc()
    sys.exit(finish())
