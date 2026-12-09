#!/usr/bin/env python3
"""P2-1 桌面 Firefox 參考測試（docs/mobile/03 §6 L2 的第一版）

把 Android 用的同一份驗證擴充（android/app/src/gecko/assets/vhspike）暫時裝進 GitHub Actions 的
桌面 Firefox，對本機假網頁跑 V1～V4、V7，確認「擴充程式本身寫對了」。
桌面 Firefox 不是 GeckoView：這裡通過不代表手機一定通過，Pixel 實機結果才算數。

不用任何第三方套件：直接用 HTTP 跟 geckodriver 說話（WebDriver 協定）。
用法：python3 -I .github/android_spike_desktop.py [輸出 JSON 路徑]
"""
import base64
import http.server
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, 'android', 'app', 'src', 'gecko', 'assets', 'vhspike')

# 網頁最前面的程式：記下「網頁開始跑的那一刻」看不看得到我們的東西
PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><script>
window.__VH_PAGE_FIRST__ = performance.now();
window.__VH_PAGE_SAW_HS__ = typeof window.__vhHs;
window.__VH_PAGE_SAW_SNAP__ = typeof window.__VH_SNAP__;
window.__VH_PAGE_SAW_REC__ = typeof window.__VH_REC_JSON__;
</script></head><body><p>vh spike</p><script>var later = 1;</script></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json', extra=()):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split('?')[0]
        if p in ('/vh-spike/', '/vh-spike-dyn/'):
            return self.send(200, PAGE, 'text/html; charset=utf-8')
        if p == '/vh-echo/setcookie':
            return self.send(302, b'', 'text/plain', [('Set-Cookie', 'vhspike=1; Path=/'), ('Location', '/vh-spike/?vh-net=1')])
        if p == '/vh-echo/cookies':
            jar = {}
            for part in (self.headers.get('Cookie') or '').split(';'):
                if '=' in part:
                    k, v = part.strip().split('=', 1)
                    jar[k] = v
            return self.send(200, json.dumps({'cookies': jar}).encode())
        if p == '/vh-echo/headers':
            return self.send(200, json.dumps({'headers': dict(self.headers.items())}).encode())
        if p == '/vh-echo/range':
            data = bytes(i & 255 for i in range(2048))
            if (self.headers.get('Range') or '') == 'bytes=0-99':
                return self.send(206, data[:100], 'application/octet-stream', [('Content-Range', 'bytes 0-99/2048')])
            return self.send(200, data, 'application/octet-stream')
        return self.send(404, b'{}')


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class WebDriver:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'
        self.sid = None

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b'{}').get('value')

    def start(self):
        caps = {'capabilities': {'alwaysMatch': {'browserName': 'firefox', 'moz:firefoxOptions': {'args': ['-headless']}}}}
        v = self.call('POST', '/session', caps)
        self.sid = v['sessionId']
        return v.get('capabilities', {})

    def install(self, xpi_bytes):
        return self.call('POST', f'/session/{self.sid}/moz/addon/install',
                         {'addon': base64.b64encode(xpi_bytes).decode(), 'temporary': True})

    def go(self, url):
        self.call('POST', f'/session/{self.sid}/url', {'url': url})

    def js(self, script):
        return self.call('POST', f'/session/{self.sid}/execute/sync', {'script': script, 'args': []})

    def quit(self):
        try:
            self.call('DELETE', f'/session/{self.sid}')
        except Exception:
            pass


def xpi():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(EXT)):
            z.write(os.path.join(EXT, name), name)
    return buf.getvalue()


def results(wd):
    s = wd.js('return document.documentElement.dataset.vhSpike || null')
    return json.loads(s) if s else None


def wait(wd, cond, sec):
    end = time.time() + sec
    r = None
    while time.time() < end:
        try:
            r = results(wd)
            if r and cond(r):
                return r
        except Exception:
            pass
        time.sleep(0.5)
    return r


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else None
    gd = shutil.which('geckodriver') or os.path.join(os.environ.get('GECKOWEBDRIVER', ''), 'geckodriver')
    if not os.path.exists(gd):
        print('::error::找不到 geckodriver')
        return 1
    hp = free_port()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', hp), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{hp}'

    dp = free_port()
    proc = subprocess.Popen([gd, '--port', str(dp), '--log', 'error'], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    wd = WebDriver(dp)
    for _ in range(50):
        try:
            urllib.request.urlopen(wd.base + '/status', timeout=2)
            break
        except Exception:
            time.sleep(0.2)
    fails, notes = [], []
    try:
        caps = wd.start()
        notes.append(f"Firefox {caps.get('browserVersion')}")
        wd.install(xpi())
        time.sleep(2)                                   # 等 background 註冊快照
        wd.go(base + '/vh-echo/setcookie')              # → /vh-spike/?vh-net=1（第 1 頁＋V4）
        r = wait(wd, lambda r: len(r['pages']) >= 1 and len(r['net']) >= 1, 40)
        wd.go(base + '/vh-spike/?n=2')
        r = wait(wd, lambda r: len(r['pages']) >= 2, 30)
        wd.go(base + '/vh-spike-dyn/')                  # V7：不在固定清單的網址，靠 webNavigation 補注入
        time.sleep(4)
        wd.go(base + '/vh-spike/?n=3')
        r = wait(wd, lambda r: len(r['pages']) >= 3 and len(r['v7']) >= 1, 30)
    finally:
        wd.quit()
        proc.terminate()
        srv.shutdown()

    if not r:
        print('::error::擴充沒有產生任何結果（可能沒裝上或內容腳本沒跑）')
        return 1
    if out_path:
        os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(r, f, ensure_ascii=False, indent=2)

    pages = r['pages']
    mains = [p.get('main') or {} for p in pages]
    print('::group::原始紀錄（每頁 MAIN／ISOLATED）')
    for p in pages:
        print(json.dumps({'url': p.get('url'), 'main': p.get('main'), 'relay': p.get('relay'), 'pageSaw': p.get('pageSaw')}, ensure_ascii=False))
    print('::endgroup::')

    def check(name, ok, detail):
        print(f"{'✅' if ok else '❌'} {name}：{detail}")
        print(f"::notice title=P2-1 桌面 {name}::{'通過' if ok else '不通過'}｜{detail}")
        if not ok:
            fails.append(name)

    check('V1 MAIN 比網頁早', len(mains) >= 3 and all(m.get('scriptsBefore') == 0 and not m.get('pageMarker') for m in mains)
          and all((m.get('early') or {}).get('scriptsBefore') == 0 for m in mains),
          f"動態={[m.get('scriptsBefore') for m in mains]}｜固定={[(m.get('early') or {}).get('scriptsBefore') for m in mains]}｜註冊花 {r.get('snapReadyMs')} ms")
    snaps = [((m.get('snap') or {}).get('n')) for m in mains]
    check('V2 動態快照', all(isinstance(n, int) for n in snaps) and all(b > a for a, b in zip(snaps, snaps[1:]))
          and all(m.get('snapGone') for m in mains) and all((p.get('pageSaw') or {}).get('snap') == 'undefined' for p in pages),
          f"n={snaps}｜註冊={r.get('snap')}｜替代={r.get('snap2')}")
    check('V3 私密通道', all(m.get('hsReady') and m.get('hsGone') and m.get('echoOk') for m in mains)
          and all((p.get('pageSaw') or {}).get('hs') == 'undefined' for p in pages),
          f"誰先={[m.get('hsBy') for m in mains]}｜網頁看到握手={[(p.get('pageSaw') or {}).get('hs') for p in pages]}｜錯誤={[m.get('hsErr') or m.get('echoErr') for m in mains]}")
    check('V4b 1MB 傳到網頁', all(m.get('bigOk') for m in mains), f"{[m.get('bigMs') for m in mains]} ms｜{[m.get('bigErr') for m in mains if m.get('bigErr')]}")
    net = (r.get('net') or [{}])[-1]
    check('V4 背景請求', bool(net.get('cookieInclude') and net.get('refererOk') and not net.get('markerLeaked')
                         and net.get('rangeStatus') == 206 and net.get('rangeLen') == 100),
          json.dumps(net, ensure_ascii=False))
    v7 = (r.get('v7') or [{}])[-1]
    rec = v7.get('rec') or {}
    # V7 在桌面只當參考，不擋 CI（重點是手機上的時機）
    print(f"ℹ V7 補注入（參考）：{json.dumps(v7, ensure_ascii=False)}")
    print(f"::notice title=P2-1 桌面 V7（參考）::注入時 script 數={rec.get('scriptsBefore')}｜readyState={rec.get('readyState')}｜MAIN 看到={rec.get('mainSaw')}｜錯誤={v7.get('error')}")
    api = r.get('api') or {}
    print('API：' + json.dumps(api, ensure_ascii=False))
    print('｜'.join(notes))
    if fails:
        print(f"::error::桌面 Firefox 參考測試沒過：{'、'.join(fails)}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
