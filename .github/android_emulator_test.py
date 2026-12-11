#!/usr/bin/env python3
"""P2-8 模擬器 CI：x86_64 GeckoView（debug 版 APK）裝在 Android 模擬器上，確認
1. 內建版關：腳本不跑（盾牌、評估框、⬇ 都沒有）
2. 內建版開：等到 ext.ready 才開頁，腳本有跑
3. 裝 uBlock Origin（固定版本、核對 sha256；權限確認框照樣跳，用 uiautomator 按「安裝」）
4. 內建版開＋uBO：兩個一起跑，腳本照樣有跑、uBO 是啟用的
5. 內建版關＋uBO：腳本不跑
網路全部經代理導到這支程式的假網站（不碰真網站）；網頁自己數 .vh-ui，回報給假網站。
測試入口（intent extra）只有 debug 版有：android/app/src/geckoDebug/.../TestHooks.kt。
模擬器不是 Pixel：這裡抓「會不會壞」，手機行為以 Pixel 實機為準。
用法：python3 -I .github/android_emulator_test.py <debug.apk> <ublock.xpi> <輸出資料夾>
"""
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time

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
XPI_BYTES = open(XPI, 'rb').read()


class Site(http.server.BaseHTTPRequestHandler):
    """代理伺服器兼假網站：GeckoView 的 http 請求都送來這裡；https（CONNECT）一律拒絕"""
    def log_message(self, *a):
        pass

    def reply(self, code, body=b'', ctype='text/plain'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        self.reply(502)

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        path = re.sub(r'^https?://[^/]+', '', self.path)
        if path.startswith('/vh-test/report'):
            q = dict(x.split('=', 1) for x in path.split('?', 1)[1].split('&') if '=' in x)
            REPORTS[q.get('c')] = {'ui': int(q.get('ui', -1)), 'ms': int(q.get('ms', -1)), 'host': host}
            return self.reply(204)
        if host == 'example.com' and path == '/vh-test/ubo.xpi':
            return self.reply(200, XPI_BYTES, 'application/x-xpinstall')
        if host == 'www.pornhub.com' and path.startswith('/view_video.php'):
            # 「關」的案例要等滿 20 秒才算沒出現；「開」的案例出現就回報（至少等 2 秒讓介面長齊）
            body = (PAGE % (20001 if 'off' in path else 2000)).encode()
            return self.reply(200, body, 'text/html; charset=utf-8')
        return self.reply(404)

    do_POST = do_HEAD = do_GET


def adb(*a, check=True, timeout=120):
    r = subprocess.run(['adb', *a], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"adb {' '.join(a)}：{r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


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


results = []


def ok(name, cond, detail=''):
    results.append({'name': name, 'ok': bool(cond), 'detail': detail})
    print(f"{'✅' if cond else '❌'} {name}{'：' + detail if detail else ''}", flush=True)
    print(f"::notice title=P2-8 模擬器 {name}::{'通過' if cond else '不通過'}｜{detail}", flush=True)


def page_case(name, builtin, expect_ui, timeout=90):
    c = f"{name.split()[0]}-{builtin}"
    launch({'vh.test.builtin': builtin}, f'http://www.pornhub.com/view_video.php?viewkey={c}')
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
       f'網頁回報 {rep}' if rep else '網頁沒回報（頁面沒載入？）')
    cr = crashed()
    ok(f'{name}：App 沒當掉', not cr, ' / '.join(cr[:3]))
    return m


def ext_list(m):
    lst = [x for x in m if x.get('kind') == 'test-ext-list']
    return lst[-1]['exts'] if lst else []


def main():
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    # GeckoView 設定檔：所有 http／https 走代理（10.0.2.2＝模擬器看到的主機）；關掉 HTTPS-First，假網站用 http
    cfg = os.path.join(OUT, 'geckoview-config.yaml')
    with open(cfg, 'w') as f:
        f.write('prefs:\n'
                '  network.proxy.type: 1\n'
                f'  network.proxy.http: "10.0.2.2"\n  network.proxy.http_port: {PORT}\n'
                f'  network.proxy.ssl: "10.0.2.2"\n  network.proxy.ssl_port: {PORT}\n'
                '  network.proxy.no_proxies_on: ""\n'
                '  network.proxy.allow_hijacking_localhost: true\n'
                '  dom.security.https_first: false\n'
                '  dom.security.https_only_mode: false\n')
    adb('push', cfg, f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    adb('shell', 'chmod', '644', f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    adb('install', '-r', '-g', APK, timeout=300)
    adb('shell', 'am', 'set-debug-app', '--persistent', PKG)
    print(adb('shell', 'getprop', 'ro.build.version.release').strip(), 'API', adb('shell', 'getprop', 'ro.build.version.sdk').strip(), flush=True)

    # 暖身：第一次開 GeckoView 要解壓、建 profile，很慢；等內建擴充裝好再開始算
    launch({'vh.test.builtin': 'on'})
    ok('第一次啟動：內建版回報 ext.ready', wait(lambda: any(x.get('kind') == 'ext-ready' for x in metrics()), 180) is not None)

    page_case('1 內建版關', 'off', expect_ui=False)
    page_case('2 內建版開', 'on', expect_ui=True)

    # 3 裝 uBO：從假網站下載固定版本的 xpi（CI 已核對 sha256）；權限確認框照樣跳，按「安裝」
    launch({'vh.test.builtin': 'on', 'vh.test.install': 'http://example.com/vh-test/ubo.xpi'})
    ok('3 裝 uBO：跳出權限確認、按下「安裝」', tap_text('安裝', 90))
    inst = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-install'], 90)
    ok('3 裝 uBO：安裝完成', bool(inst and inst[-1].get('ok')), json.dumps(inst and inst[-1], ensure_ascii=False))
    ubo = [e for e in (wait(lambda: ext_list(metrics()), 30) or []) if e.get('id') == 'uBlock0@raymondhill.net']
    ok('3 裝 uBO：uBO 是啟用的', bool(ubo and ubo[0].get('enabled')), json.dumps(ubo, ensure_ascii=False))

    m = page_case('4 內建版開＋uBO', 'on', expect_ui=True)
    lst = ext_list(m)
    ok('4 內建版開＋uBO：兩個都是啟用的',
       any(e['id'] == 'uBlock0@raymondhill.net' and e['enabled'] for e in lst) and any(e['id'] == 'video-helper@app' and e['enabled'] for e in lst),
       json.dumps(lst, ensure_ascii=False))
    page_case('5 內建版關＋uBO', 'off', expect_ui=False)

    adb('shell', 'screencap', '-p', '/sdcard/vh-last.png', check=False)
    adb('pull', '/sdcard/vh-last.png', os.path.join(OUT, 'last.png'), check=False)
    with open(os.path.join(OUT, 'logcat.txt'), 'w') as f:
        f.write(adb('logcat', '-d', '-s', 'VHMetrics:I', 'VHPort:*', 'GeckoConsole:*', check=False))
    fails = [r['name'] for r in results if not r['ok']]
    with open(os.path.join(OUT, 'emulator.json'), 'w', encoding='utf-8') as f:
        json.dump({'results': results, 'reports': REPORTS}, f, ensure_ascii=False, indent=1)
    print(f"{len(results) - len(fails)}/{len(results)} 通過", flush=True)
    if fails:
        print('::error title=P2-8 模擬器::不通過：' + '、'.join(fails), flush=True)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
