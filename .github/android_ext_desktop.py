#!/usr/bin/env python3
"""P2-2 桌面 Firefox 測試：把打包好的內建擴充（video-helper@app）暫時裝進桌面 Firefox，
用本機代理伺服器假裝成 Pornhub 等網站，確認：
- background 動態註冊「設定快照＋page-bundle.js」成功，腳本真的在網頁裡跑
- 網頁看不到 GM_*、快照；不在清單的網站不跑
桌面 Firefox 不是 GeckoView：這裡是程式正確性的參考，手機以 Pixel 實機為準。
用法：python3 -I .github/android_ext_desktop.py android/app/src/gecko/assets/videohelper
"""
import http.server
import importlib.util
import io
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
window.__leak = { gmInfo: typeof GM_info, gmGet: typeof GM_getValue, snap: typeof __VH_SNAP__, cfg: typeof __VH_CFG__ };
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div></body></html>""".encode()


class Proxy(http.server.BaseHTTPRequestHandler):
    """代理伺服器：Firefox 所有 http 請求都送來這裡，我們自己回假網頁"""
    def log_message(self, *a):
        pass

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        body, code = (PAGE, 200) if host in ('www.pornhub.com', 'cn.pornhub.com', 'xhamster2.com', 'example.com') else (b'', 404)
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class WD(S.WebDriver):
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
        caps = {'capabilities': {'alwaysMatch': {'browserName': 'firefox',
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
    pp = S.free_port()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', pp), Proxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dp = S.free_port()
    proc = subprocess.Popen([gd, '--port', str(dp), '--log', 'error'], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
        return wd.js("""return { ui: document.querySelectorAll('.vh-ui').length, title: document.title,
                                  leak: window.__leak || null, snapNow: typeof window.__VH_SNAP__ };""")

    try:
        caps = wd.start_proxy(pp)
        print(f"Firefox {caps.get('browserVersion')}")
        addon_id = wd.install(xpi(ext))
        ok('安裝內建擴充', addon_id == 'video-helper@app', str(addon_id))
        time.sleep(2)                                     # background 註冊內容腳本
        r = visit('http://www.pornhub.com/view_video.php?viewkey=test')
        ok('腳本在 Pornhub 假網頁有跑', r['ui'] > 0, f"{r['ui']} 個介面元素")
        leak = r['leak'] or {}
        ok('網頁看不到 GM_*、設定、快照', all(leak.get(k) == 'undefined' for k in ('gmInfo', 'gmGet', 'snap', 'cfg')) and r['snapNow'] == 'undefined', json.dumps(leak))
        ok('沒開分頁偽裝時標題不變', r['title'] == '原本的標題', r['title'])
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
    if fails:
        print(f"::error::P2-2 桌面 Firefox 測試沒過：{'、'.join(fails)}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
