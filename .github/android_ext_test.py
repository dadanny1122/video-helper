#!/usr/bin/env python3
"""android/tools/bundle_ext.py 的單元測試（P2-2，docs/mobile/03 §2.4）
- 版本號：腳本或擴充升版 → 整體版本一定變大
- 版本鎖：改了擴充沒升版 → 失敗；升版沒更新鎖 → 失敗
- @include：腳本加了新的 @include 沒列網域 → 打包失敗；列錯網域 → 失敗
- 打包：網站權限只有腳本的網站、mux.js 指紋不對 → 失敗
用法：python3 -I .github/android_ext_test.py [mux.min.js 路徑]
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('bundle_ext', os.path.join(ROOT, 'android', 'tools', 'bundle_ext.py'))
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

fails = 0


def ok(cond, msg):
    global fails
    print(('✅ ' if cond else '❌ ') + msg)
    if not cond:
        fails += 1


def raises(f):
    try:
        f()
    except B.BuildError as e:
        return str(e)
    return None


V = B.version_tuple
fv = B.full_version
ok(fv('0.1.0', '3.29.0') == '0.1.32900.0', '版本號：0.1.0＋腳本 3.29.0 → 0.1.32900.0')
ok(V(fv('0.1.0', '3.29.0')) < V(fv('0.1.0', '3.29.1')) < V(fv('0.1.0', '3.30.0')) < V(fv('0.1.0', '4.0.0')), '腳本升版 → 版本變大')
ok(V(fv('0.1.0', '3.29.0')) < V(fv('0.1.1', '3.29.0')), '擴充 patch 升版 → 版本變大')
ok(V(fv('0.1.9', '9.99.99')) < V(fv('0.2.0', '3.0.0')), '擴充 minor 升版 → 比任何腳本版本都大')
ok(raises(lambda: B.script_code('3.100.0')) is not None, '腳本版本第二段超過 99 → 擋下（避免撞號）')
ok(raises(lambda: B.script_code('3.29')) is not None, '腳本版本不是 X.Y.Z → 擋下')

# 版本鎖
tmp = tempfile.mkdtemp()
try:
    src = os.path.join(tmp, 'src')
    shutil.copytree(B.SRC, src)
    lock = os.path.join(src, 'ext.lock.json')
    ok(B.check_lock(src, lock) == [], '目前的 ext.lock.json 跟原始檔一致')
    with open(os.path.join(src, 'background.js'), 'a', encoding='utf-8') as f:
        f.write('\n// change\n')
    errs = B.check_lock(src, lock)
    ok(errs and '沒升' in errs[0], f'改了擴充沒升版 → 失敗（{errs[0] if errs else ""}）')
    ok(raises(lambda: B.update_lock(src, lock)) is not None, '沒升版不能直接更新鎖')
    m = json.load(open(os.path.join(src, 'manifest.json'), encoding='utf-8'))
    a, b, c = m['version'].split('.')
    m['version'] = f'{a}.{b}.{int(c) + 1}'
    json.dump(m, open(os.path.join(src, 'manifest.json'), 'w', encoding='utf-8'))
    errs = B.check_lock(src, lock)
    ok(errs and 'update-lock' in errs[0], '升版了但鎖沒更新 → 失敗')
    B.update_lock(src, lock)
    ok(B.check_lock(src, lock) == [], '升版＋更新鎖 → 通過')
    m['version'] = '0.0.9'
    json.dump(m, open(os.path.join(src, 'manifest.json'), 'w', encoding='utf-8'))
    ok(raises(lambda: B.update_lock(src, lock)) is not None, '不能把版本改小')
finally:
    shutil.rmtree(tmp)

# @include 與打包計畫
script = open(B.SCRIPT, encoding='utf-8').read()
inc = {k: v for k, v in json.load(open(os.path.join(B.SRC, 'include-domains.json'), encoding='utf-8')).items() if not k.startswith('_')}
p = B.plan(script, inc)
meta = B.userscript_meta(script)
ok(len(p['hosts']) == sum(1 for k, _ in meta if k == 'match'), f"每個 @match 都有（{len(p['hosts'])} 個）")
ok(len(p['includes']) == sum(1 for k, _ in meta if k == 'include'), f"每個 @include 都處理（{len(p['includes'])} 個）")
extra = script.replace('// @include      /^https?:\\/\\/([^\\/]*\\.)?missav', '// @include      /^https?:\\/\\/([^\\/]*\\.)?newsite\\//\n// @include      /^https?:\\/\\/([^\\/]*\\.)?missav', 1)
ok(extra != script and raises(lambda: B.plan(extra, inc)) is not None, '腳本加了新的 @include 沒列網域 → 打包失敗')
bad = dict(inc)
k0 = next(iter(bad))
bad[k0] = bad[k0] + ['example.com']
ok(raises(lambda: B.plan(script, bad)) is not None, 'include-domains.json 列了不符合的網域 → 失敗')

# 實際打包（有 mux.js 才測）
mux = sys.argv[1] if len(sys.argv) > 1 else None
if mux and os.path.exists(mux):
    out = tempfile.mkdtemp()
    try:
        lock = B.build(os.path.join(out, 'x'), mux)
        man = json.load(open(os.path.join(out, 'x', 'manifest.json'), encoding='utf-8'))
        hosts = [x for x in man['permissions'] if '://' in x]
        xs = B.xhr_sites()
        media = {f'*://*.{h}/*' for x in xs for h in x['media'] + x['page']}
        want = set(p['matches']) | media | {f"https://{p['feedback']['host']}/*"}
        ok(set(hosts) == want, f'網站權限＝腳本的網站＋這些網站自己的影音網域（sites.json）＋意見回饋（{len(hosts)} 個）')
        ok(not any(h in ('<all_urls>', '*://*/*') for h in hosts), '沒有「所有網站」權限')
        ok(set(man['permissions']) - set(hosts) == {'nativeMessaging', 'geckoViewAddons', 'storage', 'webRequest', 'webRequestBlocking'},
           f"其他權限最小（{sorted(set(man['permissions']) - set(hosts))}；webRequest 只用來替自己的請求填 Referer）")
        cfgj = json.load(open(os.path.join(out, 'x', 'config.json'), encoding='utf-8'))
        ok(cfgj['xhr']['feedback'] == {'host': 'vh-discord.dadanny1122.workers.dev', 'path': '/feedback'}, '意見回饋網址從腳本讀出來')
        ok(len(cfgj['xhr']['sites']) == len(json.load(open(B.SITES, encoding='utf-8'))['sites']), 'sites.json 每個網站都帶進去')
        ok(lock['fullVersion'] == man['version'], 'bundle.lock.json 版本一致')
        ok(all(len(h) == 64 for h in lock['files'].values()), 'bundle.lock.json 每個檔都有 SHA-256')
        badmux = os.path.join(out, 'bad.js')
        open(badmux, 'w').write('x')
        ok(raises(lambda: B.build(os.path.join(out, 'y'), badmux)) is not None, 'mux.js 指紋不對 → 打包失敗')
    finally:
        shutil.rmtree(out)
else:
    print('ℹ 沒給 mux.min.js，跳過實際打包測試')

print('\n' + (f'❌ {fails} 項沒過' if fails else '✅ 全部通過'))
sys.exit(1 if fails else 0)
