#!/usr/bin/env python3
"""P2-8 模擬器 CI：x86_64 GeckoView（debug 版 APK）裝在 Android 模擬器上，確認
1. 內建版關：腳本不跑（盾牌、評估框、⬇ 都沒有）
2. 內建版開：等到 ext.ready 才開頁，腳本有跑
3. 裝 uBlock Origin（固定版本、核對 sha256；權限確認框照樣跳，用 uiautomator 按「安裝」）
4. 內建版開＋uBO：兩個一起跑，腳本照樣有跑、uBO 是啟用的
5. 內建版關＋uBO：腳本不跑
A1～A4 擋廣告（真實資源類型）：測試頁用 8 種方式載入已知廣告網路的資源（寫在 HTML 裡的 script／img／iframe、
   網頁程式動態加的 script／img／iframe、fetch、XHR），每種用不同的子網域；代理有沒有收到連線＝有沒有被擋。
   A1 內建版關、沒有 uBO（基準：8 種都要連得出去，證明量法有效）／A2 內建版開／A3 內建版開＋uBO／A4 內建版關＋uBO：擋下 ≥ 1 種。
   腳本只擋得到網頁程式發出的請求（寫在 HTML 最前面的會被瀏覽器先載，腳本只能讓它不執行），所以 A2 不要求 8 種全擋。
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
import http.server
import json
import os
import re
import ssl
import subprocess
import sys
import threading
import time
import traceback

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
REPORTS = {}
TLS = {'ok': [], 'err': [], 'refused': []}   # 代理看到的 https 連線（主機名稱），失敗時用來判斷原因
TEST_HOSTS = ('www.pornhub.com', 'example.com')
CTX = None
XPI_BYTES = open(XPI, 'rb').read()
# 擋廣告測試頁：每種載入方式用自己的子網域（都在腳本的 AD_DOMAINS 和 uBO 的預設清單裡）
AD_RES = {
    'HTML script': 's-script.exoclick.com', 'HTML img': 's-img.trafficjunky.net', 'HTML iframe': 's-frame.doubleclick.net',
    '動態 script': 'd-script.exosrv.com', '動態 img': 'd-img.juicyads.com', '動態 iframe': 'd-frame.adnxs.com',
    'fetch': 'd-fetch.googlesyndication.com', 'XHR': 'd-xhr.popads.net',
}
ADS_PAGE = ("""<!doctype html><html><head><meta charset="utf-8"><title>ads</title>
<script src="https://%(HTML script)s/ad.js"></script></head><body><div id="player"><video></video></div>
<img src="https://%(HTML img)s/b.gif"><iframe src="https://%(HTML iframe)s/f.html"></iframe>
<script>
(function () {
  var c = new URLSearchParams(location.search).get('c');
  function add(tag, src) { try { var e = document.createElement(tag); e.src = src; document.body.appendChild(e); } catch (x) {} }
  add('script', 'https://%(動態 script)s/ad.js'); add('img', 'https://%(動態 img)s/b.gif'); add('iframe', 'https://%(動態 iframe)s/f.html');
  try { fetch('https://%(fetch)s/x').catch(function () {}); } catch (x) {}
  try { var r = new XMLHttpRequest(); r.open('GET', 'https://%(XHR)s/x'); r.send(); } catch (x) {}
  setTimeout(function () { new Image().src = '/vh-test/report?c=' + c + '&ui=' + document.querySelectorAll('.vh-ui').length + '&ms=8000'; }, 8000);
})();
</script></body></html>""" % AD_RES).encode()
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
        if path.startswith('/vh-test/report'):
            q = dict(x.split('=', 1) for x in path.split('?', 1)[1].split('&') if '=' in x)
            REPORTS[q.get('c')] = {'ui': int(q.get('ui', -1)), 'ms': int(q.get('ms', -1)), 'host': host}
            return self.reply(204)
        if host == 'example.com' and path == '/vh-test/ubo.xpi':
            return self.reply(200, XPI_BYTES, 'application/x-xpinstall')
        if host == 'www.pornhub.com' and path.startswith('/vh-test/ads'):
            return self.reply(200, ADS_PAGE, 'text/html; charset=utf-8')
        if host == 'www.pornhub.com' and path.startswith('/view_video.php'):
            # 「關」的案例要等滿 20 秒才算沒出現；「開」的案例出現就回報（至少等 2 秒讓介面長齊）
            body = (PAGE % (20001 if 'off' in path else 2000)).encode()
            return self.reply(200, body, 'text/html; charset=utf-8')
        return self.reply(404)

    do_POST = do_HEAD = do_GET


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


def launch(extras, url=None):
    adb('shell', 'am', 'force-stop', PKG)
    adb('logcat', '-c', check=False)
    adb('logcat', '-b', 'crash', '-c', check=False)
    cmd = ['shell', 'am', 'start', '-W', '-n', ACT, '--el', 'vh.test.readyWaitMs', '30000']
    for k, v in extras.items():
        cmd += ['--es', k, v]
    if url:
        cmd += ['-a', 'android.intent.action.VIEW', '-d', url]
    adb(*cmd)


def ok(name, cond, detail=''):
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


def ad_case(name, builtin, expect):
    """擋廣告（真實資源類型）：expect='base'＝8 種都要連得出去；'some'＝至少擋下 1 種"""
    name = MODE['label'] + name
    key = f"ads{name.split()[0]}-{builtin}".replace('（', '').replace('）', '')
    key = re.sub(r'[^A-Za-z0-9-]', '', key)
    n0 = len(TLS['refused'])
    launch({'vh.test.builtin': builtin}, f"{MODE['scheme']}://www.pornhub.com/vh-test/ads?c={key}")
    rep = wait(lambda: REPORTS.get(key), 60)
    time.sleep(2)
    seen = set(TLS['refused'][n0:])
    attempted = [t for t, h in AD_RES.items() if h in seen]
    blocked = [t for t, h in AD_RES.items() if h not in seen]
    RUN.setdefault('adblock', {})[name] = {'blocked': blocked, 'attempted': attempted, 'page_reported': rep is not None}
    good = rep is not None and (len(attempted) == len(AD_RES) if expect == 'base' else len(blocked) >= 1)
    ok(f'{name}：{"8 種都連得出去（量法有效）" if expect == "base" else "至少擋下 1 種"}', good,
       f"擋下 {len(blocked)}/{len(AD_RES)}：{'、'.join(blocked) or '（沒有）'}" + ('' if rep else '｜網頁沒回報'))


def ext_list(m):
    lst = [x for x in m if x.get('kind') == 'test-ext-list']
    return lst[-1]['exts'] if lst else []


def run_cases():
    L = MODE['label']
    page_case('1 內建版關', 'off', expect_ui=False)
    ad_case('A1 擋廣告：內建版關、沒有 uBO', 'off', 'base')
    page_case('2 內建版開', 'on', expect_ui=True)
    ad_case('A2 擋廣告：內建版開', 'on', 'some')
    # 3 裝 uBO：從假網站下載固定版本的 xpi（CI 已核對 sha256）；權限確認框照樣跳，按「安裝」
    launch({'vh.test.builtin': 'on', 'vh.test.install': 'http://example.com/vh-test/ubo.xpi'})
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
    ad_case('A3 擋廣告：內建版開＋uBO', 'on', 'some')
    page_case('5 內建版關＋uBO', 'off', expect_ui=False)
    ad_case('A4 擋廣告：內建版關＋uBO', 'off', 'some')


def main():
    global CTX
    CTX, ca = make_certs()
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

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
    run_cases()
    cases_ok = all(r['ok'] for r in results if r['name'] != results[0]['name']) if results else False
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
    fails = [r['name'] for r in results if not r['ok']]
    with open(os.path.join(OUT, 'emulator.json'), 'w', encoding='utf-8') as f:
        json.dump({**RUN, 'results': results, 'reports': REPORTS, 'tls': TLS}, f, ensure_ascii=False, indent=1)
    msg = {'HTTPS_USER_CA_PASS': 'https 路徑全部通過', 'HTTPS_USER_CA_FAIL': 'https 路徑有案例不通過',
           'HTTP_FALLBACK_PASS': 'https 沒通，http 備案的功能案例通過（不算 https 通過）',
           'HTTP_FALLBACK_FAIL': 'https 沒通，http 備案也有案例不通過',
           'INCONCLUSIVE': '環境問題、沒跑完（不算通過）'}[st]
    print(f"::notice title=P2-8 結果::{st}｜{msg}｜{len(results) - len(fails)}/{len(results)} 項通過", flush=True)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(f"### P2-8 模擬器：`{st}`\n{msg}\n\n" + ''.join(f"- {'✅' if r['ok'] else '❌'} {r['name']}\n" for r in results))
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
