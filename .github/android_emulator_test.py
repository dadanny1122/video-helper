#!/usr/bin/env python3
"""P2-8 模擬器 CI：x86_64 GeckoView（debug 版 APK）裝在 Android 模擬器上，確認
1. 內建版關：腳本不跑（盾牌、評估框、⬇ 都沒有）
2. 內建版開：等到 ext.ready 才開頁，腳本有跑
3. 裝 uBlock Origin（固定版本、核對 sha256；權限確認框照樣跳，用 uiautomator 按「安裝」）
4. 內建版開＋uBO：兩個一起跑，腳本照樣有跑、uBO 是啟用的
5. 內建版關＋uBO：腳本不跑
網路全部經代理導到這支程式的假網站（不碰真網站）；網頁自己數 .vh-ui，回報給假網站。
https：pornhub.com 在 HSTS 預載名單裡，GeckoView 一定改走 https。所以現場產生測試用 CA，代理用它簽的憑證回假網站；
依序試：(A) certutil 加進 App profile 的 cert9.db（debug 版 run-as）→ 沒通就 (1) 診斷，再 (2) adb root 裝進模擬器的
使用者憑證＋測試設定檔開 security.enterprise_roots.enabled → 還沒通就 (C) http 備案（測試設定檔關 HSTS 預載）把功能案例跑完。
http 備案不算 TLS 通過：TLS 項目照樣不通過、job 失敗。全部只在模擬器和測試設定檔；App、release、手機都不動。
需要 openssl、certutil（libnss3-tools）。
測試入口（intent extra）只有 debug 版有：android/app/src/geckoDebug/.../TestHooks.kt。
模擬器不是 Pixel：這裡抓「會不會壞」，手機行為以 Pixel 實機為準。
用法：python3 -I .github/android_emulator_test.py <debug.apk> <ublock.xpi> <輸出資料夾>
"""
import http.server
import json
import os
import re
import shutil
import ssl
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
TLS = {'ok': [], 'err': [], 'refused': []}   # 代理看到的 https 連線（主機名稱），失敗時用來判斷原因
TEST_HOSTS = ('www.pornhub.com', 'example.com')
CTX = None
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
        if host == 'www.pornhub.com' and path.startswith('/view_video.php'):
            # 「關」的案例要等滿 20 秒才算沒出現；「開」的案例出現就回報（至少等 2 秒讓介面長齊）
            body = (PAGE % (20001 if 'off' in path else 2000)).encode()
            return self.reply(200, body, 'text/html; charset=utf-8')
        return self.reply(404)

    do_POST = do_HEAD = do_GET


def make_certs():
    """測試用 CA（只活 2 天、只存在這次 CI）＋假網站憑證（www.pornhub.com、example.com）"""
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
    os.remove(os.path.join(d, 'ca.key'))       # 簽完就丟，不留在 artifact
    os.remove(os.path.join(d, 'leaf.key'))
    return ctx, os.path.join(d, 'ca.pem')


CA_NICK = 'VH CI Test CA'
DB_FILES = ('cert9.db', 'cert9.db-wal', 'cert9.db-shm', 'cert9.db-journal')


def runas(cmd, check=False):
    """在 App 身分下跑 shell 指令（debug 版才能 run-as）"""
    return adb('shell', f"run-as {PKG} sh -c '{cmd}'", check=check)


def pull(path, dst):
    r = subprocess.run(['adb', 'exec-out', 'run-as', PKG, 'cat', path], capture_output=True)
    with open(dst, 'wb') as f:
        f.write(r.stdout)
    return r.returncode == 0


def app_procs():
    """這個 App 的所有程序（主程序、GeckoView 的 :tab／:gpu／:media 子程序）"""
    return [x for x in adb('shell', 'ps', '-A', '-o', 'NAME', check=False).split() if x == PKG or x.startswith(PKG + ':')]


def stop_app():
    adb('shell', 'am', 'force-stop', PKG)
    left = wait(lambda: not app_procs() or None, 15)
    return left is not None, app_procs()


def sqlite_check(path):
    import sqlite3
    try:
        c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        r = c.execute('PRAGMA integrity_check').fetchone()[0]
        mode = c.execute('PRAGMA journal_mode').fetchone()[0]
        c.close()
        return r, mode
    except Exception as e:
        return f'error: {e}', ''


def snapshot(src_dir, dst_dir, name):
    """一致性備份：SQLite backup API 把（主檔＋WAL）合成一個乾淨的資料庫檔，不直接複製可能不一致的檔案"""
    import sqlite3
    src = sqlite3.connect(os.path.join(src_dir, name))
    dst = sqlite3.connect(os.path.join(dst_dir, name))
    with dst:
        src.backup(dst)
    dst.execute('PRAGMA journal_mode=DELETE')
    src.close()
    dst.close()


def ca_listed(d):
    out = subprocess.run(['certutil', '-L', '-d', 'sql:' + d], capture_output=True, text=True).stdout
    line = [l for l in out.splitlines() if l.startswith(CA_NICK)]
    return bool(line) and 'C' in line[0].split()[-1].split(',')[0], (line[0].strip() if line else '')


def trust_ca(ca):
    """把測試 CA 加進每一個 GeckoView profile 的 cert9.db，每一步都留紀錄（emulator.json 的 trust）：
    1. App 和子程序全部停掉才動檔案  2. 列出所有 profile、哪個在用  3. 列出 cert9.db／-wal／-shm／-journal
    4. 拉回電腦 → SQLite backup 成一致的檔案 → integrity_check → certutil 加 CA
    5. 推到同一個資料夾的暫存檔、核對大小，再刪舊的 -wal／-shm／-journal、rename 換上（同資料夾 rename 是原子動作），舊檔留 .vh-bak
    6. 從手機重新拉回 → integrity_check → certutil 確認 CA 在、信任是 C"""
    log = {'profiles': [], 'procs_before': [], 'ok': False}
    stopped, left = stop_app()
    log['procs_before'] = left
    if not stopped:
        log['error'] = f'App 停不掉：{left}'
        return False, log
    log['profiles_ini'] = runas('cat files/mozilla/profiles.ini 2>/dev/null')[:800]
    dbs = [x for x in runas('find files -name cert9.db').split() if x.endswith('/cert9.db')]
    if not dbs:
        log['error'] = 'profile 裡找不到 cert9.db'
        return False, log
    for db_path in dbs:
        prof = os.path.dirname(db_path)
        p = {'profile': prof, 'files': {}, 'steps': []}
        log['profiles'].append(p)
        # 哪個 profile 在用：看 prefs.js 等最近有沒有被寫（mtime）
        p['recent'] = runas(f'stat -c "%n %s %Y" {prof}/prefs.js {prof}/times.json {prof}/storage.sqlite 2>/dev/null').strip()
        for n in DB_FILES + ('key4.db',):
            st = runas(f'stat -c "%s %Y" {prof}/{n} 2>/dev/null').strip()
            p['files'][n] = st or '（沒有）'
        tag = re.sub(r'[^A-Za-z0-9_.-]', '_', prof)
        raw = os.path.join(OUT, 'nssdb', tag, 'raw')
        clean = os.path.join(OUT, 'nssdb', tag, 'clean')
        back = os.path.join(OUT, 'nssdb', tag, 'device-after')
        for d in (raw, clean, back):
            os.makedirs(d, exist_ok=True)
        try:
            for n in DB_FILES + ('key4.db', 'key4.db-wal', 'key4.db-shm', 'key4.db-journal'):
                if p['files'].get(n, '（沒有）') != '（沒有）' or n.startswith('key4.db'):
                    if runas(f'test -f {prof}/{n} && echo y').strip() == 'y':
                        pull(f'{prof}/{n}', os.path.join(raw, n))
            for n in ('cert9.db', 'key4.db'):
                snapshot(raw, clean, n)
            p['steps'].append({'raw_integrity': sqlite_check(os.path.join(raw, 'cert9.db')), 'clean_integrity': sqlite_check(os.path.join(clean, 'cert9.db'))})
            r = subprocess.run(['certutil', '-A', '-d', 'sql:' + clean, '-n', CA_NICK, '-t', 'C,,', '-i', ca], capture_output=True, text=True)
            has, line = ca_listed(clean)
            integ = sqlite_check(os.path.join(clean, 'cert9.db'))
            p['steps'].append({'certutil_add': r.returncode, 'stderr': r.stderr.strip()[:200], 'ca_in_local_copy': line, 'integrity': integ})
            if r.returncode or not has or integ[0] != 'ok':
                p['result'] = '電腦上加 CA 失敗'
                continue
            # 換檔前再確認一次 App 沒在跑（資料庫沒被使用）
            stopped, left = stop_app()
            if not stopped:
                p['result'] = f'換檔前 App 又在跑：{left}'
                continue
            local = os.path.join(clean, 'cert9.db')
            size = os.path.getsize(local)
            adb('push', local, '/data/local/tmp/vh-cert9.db')
            adb('shell', f"cat /data/local/tmp/vh-cert9.db | run-as {PKG} sh -c 'cat > {prof}/cert9.db.vh-new'")
            adb('shell', 'rm', '-f', '/data/local/tmp/vh-cert9.db', check=False)
            got = runas(f'stat -c %s {prof}/cert9.db.vh-new').strip()
            if got != str(size):
                p['result'] = f'推上去大小不對：{got} ≠ {size}'
                runas(f'rm -f {prof}/cert9.db.vh-new')
                continue
            runas(f'cp {prof}/cert9.db {prof}/cert9.db.vh-bak; rm -f {prof}/cert9.db-wal {prof}/cert9.db-shm {prof}/cert9.db-journal; mv {prof}/cert9.db.vh-new {prof}/cert9.db')
            # 從手機重新拉回驗證（key4.db 用剛剛的一致性備份，certutil -L 需要它）
            pull(f'{prof}/cert9.db', os.path.join(back, 'cert9.db'))
            shutil.copy(os.path.join(clean, 'key4.db'), os.path.join(back, 'key4.db'))
            integ = sqlite_check(os.path.join(back, 'cert9.db'))
            has, line = ca_listed(back)
            left_files = {n: runas(f'stat -c %s {prof}/{n} 2>/dev/null').strip() or '（沒有）' for n in DB_FILES}
            p['steps'].append({'device_integrity': integ, 'ca_on_device': line, 'files_after': left_files})
            p['result'] = 'ok' if integ[0] == 'ok' and has else '手機上的檔案沒有 CA 或資料庫不完整'
        except Exception as e:
            p['result'] = f'例外：{e}'[:300]
    log['ok'] = all(p.get('result') == 'ok' for p in log['profiles'])
    return log['ok'], log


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


MODE = {'scheme': 'https', 'label': ''}   # 走哪種連線；http 備案時名稱前面加「（http 備案）」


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


def ext_list(m):
    lst = [x for x in m if x.get('kind') == 'test-ext-list']
    return lst[-1]['exts'] if lst else []


def write_config(extra=()):
    """GeckoView 測試設定檔（只有 debug 版讀）：所有 http／https 走代理（10.0.2.2＝模擬器看到的主機）；extra＝這一階段多加的設定"""
    cfg = os.path.join(OUT, 'geckoview-config.yaml')
    with open(cfg, 'w') as f:
        f.write('prefs:\n'
                '  network.proxy.type: 1\n'
                f'  network.proxy.http: "10.0.2.2"\n  network.proxy.http_port: {PORT}\n'
                f'  network.proxy.ssl: "10.0.2.2"\n  network.proxy.ssl_port: {PORT}\n'
                '  network.proxy.no_proxies_on: ""\n'
                '  network.proxy.allow_hijacking_localhost: true\n'
                + ''.join(f'  {k}: {v}\n' for k, v in extra))
    adb('push', cfg, f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    adb('shell', 'chmod', '644', f'/data/local/tmp/{PKG}-geckoview-config.yaml')
    with open(os.path.join(OUT, f'geckoview-config-{len(extra)}.yaml'), 'w') as f:
        f.write(open(cfg).read())


def tls_check(title, key):
    """實際 TLS 驗證：開假網站，GeckoView 要接受測試 CA 簽的憑證才算過（沒有忽略憑證錯誤的設定）"""
    n0, e0 = len(TLS['ok']), len(TLS['err'])
    launch({'vh.test.builtin': 'off'}, f'https://www.pornhub.com/view_video.php?viewkey={key}-off')
    rep = wait(lambda: REPORTS.get(f'{key}-off'), 60)
    good = rep is not None and len(TLS['err']) == e0 and len(TLS['ok']) > n0
    ok(title, good, f"交握成功 {len(TLS['ok']) - n0} 次、失敗 {TLS['err'][e0:][:3]}、網頁回報 {rep}")
    return good


def sha(path):
    import hashlib
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()[:16] if os.path.exists(path) else ''


def diagnose(trust, tls_dir):
    """(1) 診斷：NSS 自己驗證假網站憑證；GeckoView 開過之後憑證庫有沒有被動過、CA 還在不在"""
    d = {}
    for p in trust.get('profiles', []):
        prof = p['profile']
        tag = re.sub(r'[^A-Za-z0-9_.-]', '_', prof)
        base = os.path.join(OUT, 'nssdb', tag)
        after, later = os.path.join(base, 'device-after'), os.path.join(base, 'device-later')
        os.makedirs(later, exist_ok=True)
        x = {}
        # NSS 驗證：在拉回來的憑證庫副本加入假網站憑證，用 certutil -V 驗 SSL 伺服器用途
        v = os.path.join(base, 'verify')
        if os.path.exists(os.path.join(after, 'cert9.db')):
            shutil.copytree(after, v, dirs_exist_ok=True)
            subprocess.run(['certutil', '-A', '-d', 'sql:' + v, '-n', 'vh-leaf', '-t', ',,', '-i', os.path.join(tls_dir, 'leaf.pem')], capture_output=True)
            r = subprocess.run(['certutil', '-V', '-d', 'sql:' + v, '-n', 'vh-leaf', '-u', 'V'], capture_output=True, text=True)
            x['nss_verify'] = (r.stdout + r.stderr).strip()[-300:]
        # GeckoView 開過（TLS 驗證那次）之後再拉一次
        stop_app()
        pull(f'{prof}/cert9.db', os.path.join(later, 'cert9.db'))
        if os.path.exists(os.path.join(after, 'key4.db')):
            shutil.copy(os.path.join(after, 'key4.db'), os.path.join(later, 'key4.db'))
        x['sha_written'] = sha(os.path.join(after, 'cert9.db'))
        x['sha_after_gecko'] = sha(os.path.join(later, 'cert9.db'))
        x['changed_by_gecko'] = x['sha_written'] != x['sha_after_gecko']
        x['ca_after_gecko'] = ca_listed(later)[1]
        x['files_now'] = {n: runas(f'stat -c "%s %Y" {prof}/{n} 2>/dev/null').strip() or '（沒有）' for n in DB_FILES}
        d[prof] = x
    ok('(1) 診斷：NSS 驗證假網站憑證、GeckoView 開過後的憑證庫', True, json.dumps(d, ensure_ascii=False)[:1500])
    return d


def user_store(ca):
    """(2) 把測試 CA 裝進模擬器的「使用者憑證」（adb root；只有模擬器）"""
    adb('root', check=False)
    adb('wait-for-device', timeout=60)
    time.sleep(3)
    h = subprocess.run(['openssl', 'x509', '-subject_hash_old', '-noout', '-in', ca], capture_output=True, text=True, check=True).stdout.strip()
    dst = f'/data/misc/user/0/cacerts-added/{h}.0'
    adb('push', ca, f'/data/local/tmp/{h}.0')
    out = adb('shell', f'mkdir -p /data/misc/user/0/cacerts-added && cp /data/local/tmp/{h}.0 {dst} && chown system:system {dst} '
                       f'&& chmod 644 {dst} && (restorecon {dst} 2>/dev/null; true) && ls -lZ {dst}', check=False).strip()
    whoami = adb('shell', 'id -u', check=False).strip()
    return dst in out, f'root={whoami == "0"}｜{out[-200:]}'


def finish(trust, stopped=''):
    adb('shell', 'screencap', '-p', '/sdcard/vh-last.png', check=False)
    adb('pull', '/sdcard/vh-last.png', os.path.join(OUT, 'last.png'), check=False)
    with open(os.path.join(OUT, 'logcat.txt'), 'w') as f:
        f.write(adb('logcat', '-d', '-s', 'VHMetrics:I', 'VHPort:*', 'GeckoConsole:*', check=False))
    fails = [r['name'] for r in results if not r['ok']]
    with open(os.path.join(OUT, 'emulator.json'), 'w', encoding='utf-8') as f:
        json.dump({'results': results, 'reports': REPORTS, 'tls': TLS, 'trust': trust, 'stopped': stopped}, f, ensure_ascii=False, indent=1)
    print(f"{len(results) - len(fails)}/{len(results)} 通過", flush=True)
    if fails:
        print('::error title=P2-8 模擬器::不通過：' + '、'.join(fails), flush=True)
    return 1 if fails else 0




def main():
    global CTX
    CTX, ca = make_certs()
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    # GeckoView 設定檔：所有 http／https 走代理（10.0.2.2＝模擬器看到的主機）；HSTS 照常（pornhub 走 https）
    write_config()
    adb('install', '-r', '-g', APK, timeout=300)
    adb('shell', 'am', 'set-debug-app', '--persistent', PKG)
    print(adb('shell', 'getprop', 'ro.build.version.release').strip(), 'API', adb('shell', 'getprop', 'ro.build.version.sdk').strip(), flush=True)

    # 暖身：第一次開 GeckoView 要解壓、建 profile，很慢；等內建擴充裝好再開始算
    launch({'vh.test.builtin': 'on'})
    ok('第一次啟動：內建版回報 ext.ready', wait(lambda: any(x.get('kind') == 'ext-ready' for x in metrics()), 180) is not None)
    # profile 建好了才有 cert9.db：停掉 App、加入測試 CA
    # ---- (A) GeckoView profile 的憑證庫 ----
    good, TRUST = trust_ca(ca)
    ok('測試 CA 加進每個 GeckoView profile 的憑證庫（手機上重新拉回驗證）', good,
       json.dumps([{k: p.get(k) for k in ('profile', 'result')} for p in TRUST['profiles']], ensure_ascii=False))
    https = good and tls_check('實際 TLS 連線（profile 憑證庫）：GeckoView 信任測試 CA', '0a')
    TRUST['method'] = 'profile cert9.db' if https else ''
    if not https:
        TRUST['diagnose'] = diagnose(TRUST, os.path.dirname(ca))
        # ---- (B) Android 使用者憑證＋enterprise_roots（只寫在測試設定檔）----
        put, detail = user_store(ca)
        ok('(2) 測試 CA 裝進模擬器的使用者憑證', put, detail)
        write_config([('security.enterprise_roots.enabled', 'true')])
        https = put and tls_check('(2) 實際 TLS 連線（Android 使用者憑證＋enterprise_roots）：GeckoView 信任測試 CA', '0b')
        TRUST['method'] = 'android user store + enterprise_roots' if https else ''
    if not https:
        # ---- (C) 兩種 https 都沒通：http 備案（測試設定檔關掉 HSTS 預載名單），只為了把功能案例跑完 ----
        # 這組結果不算 TLS 通過；上面的 TLS 項目照樣是「不通過」，job 會失敗（目前只警告）
        write_config([('network.stricttransportsecurity.preloadlist', 'false')])
        MODE.update(scheme='http', label='（http 備案）')
        TRUST['method'] = 'http fallback（HSTS 預載關閉，只在測試設定檔）'

    page_case('1 內建版關', 'off', expect_ui=False)
    page_case('2 內建版開', 'on', expect_ui=True)

    # 3 裝 uBO：從假網站下載固定版本的 xpi（CI 已核對 sha256）；權限確認框照樣跳，按「安裝」
    launch({'vh.test.builtin': 'on', 'vh.test.install': 'http://example.com/vh-test/ubo.xpi'})
    ok(MODE['label'] + '3 裝 uBO：跳出權限確認、按下「安裝」', tap_text('安裝', 90))
    inst = wait(lambda: [x for x in metrics() if x.get('kind') == 'test-install'], 90)
    ok(MODE['label'] + '3 裝 uBO：安裝完成', bool(inst and inst[-1].get('ok')), json.dumps(inst and inst[-1], ensure_ascii=False))
    ubo = [e for e in (wait(lambda: ext_list(metrics()), 30) or []) if e.get('id') == 'uBlock0@raymondhill.net']
    ok(MODE['label'] + '3 裝 uBO：uBO 是啟用的', bool(ubo and ubo[0].get('enabled')), json.dumps(ubo, ensure_ascii=False))

    m = page_case('4 內建版開＋uBO', 'on', expect_ui=True)
    lst = ext_list(m)
    ok(MODE['label'] + '4 內建版開＋uBO：兩個都是啟用的',
       any(e['id'] == 'uBlock0@raymondhill.net' and e['enabled'] for e in lst) and any(e['id'] == 'video-helper@app' and e['enabled'] for e in lst),
       json.dumps(lst, ensure_ascii=False))
    page_case('5 內建版關＋uBO', 'off', expect_ui=False)

    return finish(TRUST)


if __name__ == '__main__':
    sys.exit(main())
