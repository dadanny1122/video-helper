#!/usr/bin/env python3
"""P2-2／P2-3 桌面 Firefox 測試：把打包好的內建擴充（video-helper@app）暫時裝進桌面 Firefox，
用本機代理伺服器假裝成 Pornhub 等網站、用 .github/android_native_stub.py 假裝成 App，確認：
- background 動態註冊「設定快照＋page-bundle.js」成功，腳本真的在網頁裡跑、回報 App（ext.ready）
- 網頁看不到 GM_*、快照、握手函式；不在清單的網站不跑
- P2-3：App 問腳本選單拿得到；點了選單會執行；腳本存的設定（GM_setValue）重新整理後還在
桌面 Firefox 不是 GeckoView：這裡是程式正確性的參考，手機以 Pixel 實機為準。
用法：python3 -I .github/android_ext_desktop.py android/app/src/gecko/assets/videohelper
"""
import http.server
import importlib.util
import io
import re
import tempfile
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('spike', os.path.join(ROOT, '.github', 'android_spike_desktop.py'))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>原本的標題</title><script>
window.__leak = { gmInfo: typeof GM_info, gmGet: typeof GM_getValue, snap: typeof __VH_SNAP__, cfg: typeof __VH_CFG__, hs: typeof __videoHelperHs };
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div></body></html>""".encode()


# P2-4：有畫質清單的假影片頁；網頁自己不能連網（CSP connect-src 'none'），腳本只能透過擴充（GM_xmlhttpRequest）拿
PAGE_XHR = """<!doctype html><html><head><meta charset="utf-8"><title>t</title><script>
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [ { format: 'mp4', videoUrl: 'https://www.pornhub.com/video/get_media?s=x' } ] };
</script></head><body><div id="player"><video></video></div></body></html>""".encode()
SEEN = []          # 代理看到的請求（方法、網域、路徑、Referer、有沒有網站 Cookie）
CTX = None         # https 用的自簽憑證（只有這個測試瀏覽器接受）


class TLSHandler(http.server.BaseHTTPRequestHandler):
    """https（CONNECT 進來、解開 TLS 之後）的假網站"""
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype, extra=()):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)) if self.command != 'HEAD' or not body else str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def handle_any(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        SEEN.append({'method': self.command, 'host': host, 'path': self.path, 'referer': self.headers.get('Referer'),
                     'cookie': 'vh=1' in (self.headers.get('Cookie') or ''), 'range': self.headers.get('Range')})
        if host == 'www.pornhub.com' and self.path.startswith('/view_video.php'):
            return self.reply(200, PAGE_XHR if 'viewkey=xhr' in self.path else PAGE, 'text/html; charset=utf-8',
                              [('Set-Cookie', 'vh=1; Path=/; Secure'), ('Content-Security-Policy', "connect-src 'none'")])
        if host == 'www.pornhub.com' and self.path.startswith('/video/get_media'):
            return self.reply(200, json.dumps([{'quality': '240', 'videoUrl': 'https://ev.phncdn.com/v/240.mp4'}]).encode(), 'application/json')
        if host == 'ev.phncdn.com':
            if self.command == 'HEAD':
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Content-Length', '91226112')   # 87MB：比 64MB 上限大（P2-4 實機：大檔案的 HEAD 被擋）
                self.end_headers()
                return
            return self.reply(206, bytes([0, 0, 0, 24]) + b'ftypmp42' + bytes(88), 'video/mp4')
        return self.reply(404, b'', 'text/plain')

    do_GET = do_HEAD = do_POST = handle_any


class Proxy(http.server.BaseHTTPRequestHandler):
    """代理伺服器：Firefox 所有 http／https 請求都送來這裡，我們自己回假網頁（不會碰到真網站）"""
    def log_message(self, *a):
        pass

    def do_CONNECT(self):
        self.send_response(200, 'Connection Established')
        self.end_headers()
        try:
            conn = CTX.wrap_socket(self.connection, server_side=True)
            TLSHandler(conn, self.client_address, self.server)
        except Exception:
            pass
        self.close_connection = True

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        body, code = (PAGE, 200) if host in ('www.pornhub.com', 'cn.pornhub.com', 'xhamster2.com', 'example.com') else (b'', 404)
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


STUB = os.path.join(ROOT, '.github', 'android_native_stub.py')


def stub_log(d):
    try:
        with open(os.path.join(d, 'in.jsonl'), encoding='utf-8') as f:
            return [json.loads(x) for x in f if x.strip()]
    except FileNotFoundError:
        return []


def stub_cmd(d, o):
    with open(os.path.join(d, 'cmd.jsonl'), 'a', encoding='utf-8') as f:
        f.write(json.dumps(o, ensure_ascii=False) + '\n')


def stub_wait(d, pred, sec=10):
    end = time.time() + sec
    while time.time() < end:
        hit = [x for x in stub_log(d) if pred(x)]
        if hit:
            return hit[-1]
        time.sleep(0.2)
    return None


class WD(S.WebDriver):
    def alert_text(self, sec=5):
        end = time.time() + sec
        while time.time() < end:
            try:
                return self.call('GET', f'/session/{self.sid}/alert/text')
            except Exception:
                time.sleep(0.2)
        return None

    def alert_accept(self):
        try:
            self.call('POST', f'/session/{self.sid}/alert/accept', {})
        except Exception:
            pass

    def start_proxy(self, port):
        prefs = {
            'network.proxy.type': 1, 'network.proxy.http': '127.0.0.1', 'network.proxy.http_port': port,
            'network.proxy.no_proxies_on': '', 'network.proxy.allow_hijacking_localhost': True,
            'dom.security.https_first': False, 'dom.security.https_only_mode': False,
            # pornhub.com 在瀏覽器內建的「一律 HTTPS」清單（HSTS preload）：關掉才會走我們的 http 假網頁；
            # https 也指到我們的代理（不支援 CONNECT → 連不出去），保證測試不會碰到真網站
            'network.stricttransportsecurity.preloadlist': False,
            'network.proxy.ssl': '127.0.0.1', 'network.proxy.ssl_port': port,
        }
        caps = {'capabilities': {'alwaysMatch': {'browserName': 'firefox', 'acceptInsecureCerts': True,
                'moz:firefoxOptions': {'args': ['-headless'], 'prefs': prefs}}}}
        v = self.call('POST', '/session', caps)
        self.sid = v['sessionId']
        return v.get('capabilities', {})


def xpi(d):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(d)):
            z.write(os.path.join(d, name), name)
    return buf.getvalue()


def main():
    ext = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'android', 'app', 'src', 'gecko', 'assets', 'videohelper')
    gd = shutil.which('geckodriver') or os.path.join(os.environ.get('GECKOWEBDRIVER', ''), 'geckodriver')
    global CTX
    import ssl
    certdir = tempfile.mkdtemp(prefix='vh-cert-')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=vh-test',
                    '-keyout', os.path.join(certdir, 'k.pem'), '-out', os.path.join(certdir, 'c.pem')],
                   check=True, capture_output=True)
    CTX = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    CTX.load_cert_chain(os.path.join(certdir, 'c.pem'), os.path.join(certdir, 'k.pem'))
    pp = S.free_port()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', pp), Proxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # 假 App：Native Messaging host 設定檔（Linux 桌面 Firefox 讀 ~/.mozilla/native-messaging-hosts/）
    stub_dir = tempfile.mkdtemp(prefix='vh-stub-')
    hosts = os.path.expanduser('~/.mozilla/native-messaging-hosts')
    os.makedirs(hosts, exist_ok=True)
    with open(os.path.join(hosts, 'videohelper.json'), 'w', encoding='utf-8') as f:
        json.dump({'name': 'videohelper', 'description': 'Video Helper test stub', 'path': STUB, 'type': 'stdio',
                   'allowed_extensions': ['video-helper@app']}, f)
    dp = S.free_port()
    proc = subprocess.Popen([gd, '--port', str(dp), '--log', 'error'], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                            env=dict(os.environ, VH_STUB_DIR=stub_dir))
    wd = WD(dp)
    for _ in range(50):
        try:
            urllib.request.urlopen(wd.base + '/status', timeout=2)
            break
        except Exception:
            time.sleep(0.2)
    fails = []

    def ok(name, cond, detail=''):
        print(f"{'✅' if cond else '❌'} {name}{'：' + detail if detail else ''}")
        print(f"::notice title=P2-2 桌面 {name}::{'通過' if cond else '不通過'}｜{detail}")
        if not cond:
            fails.append(name)

    def visit(url, wait=3):
        wd.go(url)
        time.sleep(wait)
        return wd.js("""return { ui: document.querySelectorAll('.vh-ui').length, title: document.title, hs: typeof window.__videoHelperHs,
                                  leak: window.__leak || null, snapNow: typeof window.__VH_SNAP__ };""")

    try:
        caps = wd.start_proxy(pp)
        print(f"Firefox {caps.get('browserVersion')}")
        addon_id = wd.install(xpi(ext))
        ok('安裝內建擴充', addon_id == 'video-helper@app', str(addon_id))
        # 同時裝 P2-1 的驗證擴充（也在 Pornhub 的網頁世界跑程式）：P2-3 實機就是它先呼叫同名握手函式，
        # 害真正的相容層握不到手。現在要證明「別的擴充也在跑」時一切照常
        other = wd.install(S.xpi())
        ok('同時裝另一個也在網頁世界跑程式的擴充', other == 'vh-spike@app', str(other))
        # P2-8：等 background 回報 ext.ready（內容腳本註冊好了）才開頁，跟 App 的 openFirst 一樣；不再固定睡 2 秒
        ready = stub_wait(stub_dir, lambda x: x['kind'] == 'msg' and x['m'].get('action') == 'ext.ready', 15)
        ok('開頁前先收到 ext.ready', bool(ready and ready['m'].get('ok')), json.dumps(ready and ready['m'], ensure_ascii=False))
        r = visit('http://www.pornhub.com/view_video.php?viewkey=test')
        ok('腳本在 Pornhub 假網頁有跑', r['ui'] > 0, f"{r['ui']} 個介面元素")
        leak = r['leak'] or {}
        ok('網頁看不到 GM_*、設定、快照、握手函式', all(leak.get(k) == 'undefined' for k in ('gmInfo', 'gmGet', 'snap', 'cfg', 'hs')) and r['snapNow'] == 'undefined' and r['hs'] == 'undefined', json.dumps(leak))
        ok('沒開分頁偽裝時標題不變', r['title'] == '原本的標題', r['title'])
        ok('跟 App 的長連線', bool(stub_wait(stub_dir, lambda x: x['kind'] == 'port' and x['m'].get('type') == 'hello')))

        # P2-3：App 問腳本選單 → 點「手機模式」→ 重新整理 → 再點一次，值要接著變（設定有存起來、快照有換新）
        url = 'http://www.pornhub.com/view_video.php?viewkey=test'
        req = [0]

        def menu():
            req[0] += 1
            n = req[0]
            stub_cmd(stub_dir, {'type': 'menu.get', 'url': url, 'req': n})
            x = stub_wait(stub_dir, lambda x: x['kind'] == 'port' and x['m'].get('type') == 'menu.list' and x['m'].get('req') == n, 5)
            return (x['m']['tabId'], x['m']['names']) if x else (-1, [])

        def invoke(pattern):
            tab, names = menu()
            i = next((k for k, v in enumerate(names) if re.search(pattern, v)), -1)
            if i >= 0:
                stub_cmd(stub_dir, {'type': 'menu.invoke', 'tabId': tab, 'i': i})
            return tab, names, i

        tab, names, i = invoke(r'手機模式|Phone mode')
        ok('App 拿得到腳本選單', tab >= 0 and len(names) >= 5, f'分頁 {tab}，{len(names)} 項：{names[:4]}')
        a1 = wd.alert_text()
        wd.alert_accept()
        ok('點選單會執行（手機模式 → 開）', bool(a1) and bool(re.search(r'[:：]\s*(on|開)\b', a1)), repr(a1))
        visit(url)
        _, _, _ = invoke(r'手機模式|Phone mode')
        a2 = wd.alert_text()
        wd.alert_accept()
        ok('設定重新整理後還在（再點一次 → 關）', bool(a2) and bool(re.search(r'[:：]\s*(off|關)\b', a2)), repr(a2))

        # 存完設定「馬上」重新整理（腳本的切換語言就是這樣）：本機假網頁幾乎 0 延遲，是最難的情況
        _, names_before, li = invoke(r'English|中文')
        time.sleep(4)
        _, names_after = menu()
        en_before = any('Diagnose' in n for n in names_before)
        switched = bool(names_after) and any('Diagnose' in n for n in names_after) != en_before
        ok('存設定後馬上重新整理也讀得到（切換語言）', li >= 0 and switched, f'前：{names_before[:2]}｜後：{names_after[:2]}')
        # 同一頁的盾牌也要跟選單同一種語言（P2-3 實機：選單變了、盾牌沒變）
        shield = wd.js("return [...document.querySelectorAll('.vh-ui')].map(e => e.innerText).join(' | ').slice(0, 300);") or ''
        menu_en = any('Diagnose' in n for n in names_after)
        shield_en = 'Blocked' in shield
        shield_zh = '已攔截' in shield
        ok('切換語言後盾牌跟選單同一種語言', (menu_en and shield_en) or (not menu_en and shield_zh), f'選單英文={menu_en}｜盾牌：{shield[:80]}')

        # P2-4：真的 https、真的擴充 background 發請求（網頁自己連不了網，只能靠 GM_xmlhttpRequest）
        SEEN.clear()
        page_url = 'https://www.pornhub.com/view_video.php?viewkey=xhr'
        wd.go(page_url)
        time.sleep(4)
        gm = [x for x in SEEN if 'get_media' in x['path']]
        ok('腳本透過擴充要到畫質清單（https）', bool(gm), json.dumps(gm, ensure_ascii=False))
        ok('擴充的請求帶分頁網址當 Referer', bool(gm) and all(x['referer'] == page_url for x in gm), str([x['referer'] for x in gm]))
        ok('擴充的請求帶網站自己的 Cookie', bool(gm) and all(x['cookie'] for x in gm))
        clicked = wd.js("""const b = [...document.querySelectorAll('div.vh-ui > div')].find(e => /^⬇ (下載|Download)$/.test(e.textContent.trim()));
                           if (b) b.click(); return !!b;""")
        ok('拿到畫質清單後出現下載按鈕', bool(clicked))
        time.sleep(3)
        panel = wd.js("return [...document.querySelectorAll('.vh-ui')].map(e => e.innerText).join(' | ');") or ''
        heads = [x for x in SEEN if x['host'] == 'ev.phncdn.com' and x['method'] == 'HEAD']
        ok('下載面板列出 240p、檔案大小（HEAD 經擴充；87MB 比 64MB 上限大也要照實顯示）',
           '240p' in panel and bool(heads) and '91 MB' in panel, panel.replace('\n', ' ')[:200])   # 91226112 bytes，腳本用 1MB＝10^6
        ok('影音網域的請求也帶 Referer', bool(heads) and all(x['referer'] == page_url for x in heads))
        # Firefox 自己的背景連線（更新、設定同步等）不算
        others = sorted({x['host'] for x in SEEN if not re.search(r'mozilla|firefox|mozaws|mozgcp', x['host'])} - {'www.pornhub.com', 'ev.phncdn.com'})
        ok('沒有連到其他網站', not others, str(others))

        r = visit('http://cn.pornhub.com/')
        ok('cn.pornhub.com 有跑', r['ui'] > 0)
        r = visit('http://xhamster2.com/')
        ok('@include 已知網域 xhamster2.com 有跑', r['ui'] > 0)
        r = visit('http://example.com/')
        ok('不在清單的網站不跑', r['ui'] == 0)
    finally:
        wd.quit()
        proc.terminate()
        srv.shutdown()
        print('::group::假 App 收到的訊息')
        for x in stub_log(stub_dir):
            m = x['m']
            if isinstance(m, dict) and m.get('type') == 'menu.list':
                m = {**m, 'names': m.get('names', [])[:3] + ['…']}
            print(json.dumps({'kind': x['kind'], 'm': m}, ensure_ascii=False)[:300])
        print('::endgroup::')
    if fails:
        print(f"::error::P2-2 桌面 Firefox 測試沒過：{'、'.join(fails)}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
