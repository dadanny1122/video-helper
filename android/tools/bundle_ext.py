#!/usr/bin/env python3
"""Video Helper Android 內建擴充打包工具（docs/mobile/03 §2.4、P2-2）

    python3 -I android/tools/bundle_ext.py build --mux mux.min.js [--out 資料夾]
        把 android/extensions/video-helper/ ＋ 原版腳本 ＋ mux.js 打包成 APK 裡的擴充
        （預設輸出 android/app/src/gecko/assets/videohelper/，這個資料夾不進 git）
    python3 -I android/tools/bundle_ext.py check-lock    改了擴充沒升版 → 失敗（CI 用）
    python3 -I android/tools/bundle_ext.py update-lock   升版後更新 ext.lock.json

版本號＝<擴充 major>.<擴充 minor>.<腳本版本碼>.<擴充 patch>
例：擴充 0.1.0＋腳本 3.29.0 → 0.1.32900.0。腳本或擴充任一個升版，整體版本就變大，
App 的 ensureBuiltIn 看到版本不同才會換新（P2-1 V5 實測：同版本不重裝）。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, 'android', 'extensions', 'video-helper')
SCRIPT = os.path.join(ROOT, 'video-helper.user.js')
OUT = os.path.join(ROOT, 'android', 'app', 'src', 'gecko', 'assets', 'videohelper')
LOCK = os.path.join(SRC, 'ext.lock.json')
SITES = os.path.join(ROOT, 'nexus', 'net', 'sites.json')       # 支援下載網站的唯一來源（電腦版、節點、Android 共用）
SOURCE_FILES = ['manifest.json', 'background.js', 'relay.js', 'shim.js', 'include-domains.json']


class BuildError(Exception):
    pass


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(p):
    with open(p, 'rb') as f:
        return sha256_bytes(f.read())


def userscript_meta(text):
    m = re.search(r'// ==UserScript==\n(.*?)// ==/UserScript==', text, re.S)
    if not m:
        raise BuildError('腳本沒有 ==UserScript== 標頭')
    out = []
    for line in m.group(1).splitlines():
        mm = re.match(r'//\s+@(\S+)\s+(.*\S)\s*$', line)
        if mm:
            out.append((mm.group(1), mm.group(2)))
    return out


def script_code(version):
    parts = version.split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise BuildError(f'腳本版本格式不是 X.Y.Z：{version}')
    a, b, c = map(int, parts)
    if b > 99 or c > 99:
        raise BuildError(f'腳本版本 {version} 的第二、三段超過 99，版本碼會撞號，請改這個工具的規則')
    return a * 10000 + b * 100 + c


def full_version(ext_version, script_version):
    parts = ext_version.split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise BuildError(f'擴充版本格式不是 X.Y.Z：{ext_version}')
    major, minor, patch = parts
    return f'{int(major)}.{int(minor)}.{script_code(script_version)}.{int(patch)}'


def version_tuple(v):
    return tuple(int(x) for x in v.split('.'))


def match_host(pattern):
    m = re.match(r'^\*://\*\.([a-z0-9.-]+)/\*$', pattern)
    if not m:
        raise BuildError(f'不認得的 @match 格式（只支援 *://*.網域/*）：{pattern}')
    return m.group(1)


def plan(script_text, include_domains):
    meta = userscript_meta(script_text)
    version = next((v for k, v in meta if k == 'version'), None)
    if not version:
        raise BuildError('腳本沒有 @version')
    hosts = [match_host(v) for k, v in meta if k == 'match']
    includes = [v for k, v in meta if k == 'include']
    extra = []
    for inc in includes:
        if inc not in include_domains:
            raise BuildError(f'腳本的 @include 沒有在 include-domains.json 列網域：{inc}')
        rx = re.match(r'^/(.*)/([a-z]*)$', inc)
        for d in include_domains[inc]:
            if not re.search(rx.group(1), f'https://{d}/'):
                raise BuildError(f'include-domains.json 的 {d} 不符合它的 @include：{inc}')
            extra.append(d)
    require = next((v for k, v in meta if k == 'require' and 'mux' in v), None)
    if not require or '#sha256=' not in require:
        raise BuildError('腳本的 mux.js @require 沒有 #sha256=')
    mux_url, mux_sha = require.split('#sha256=')
    matches = [f'*://*.{h}/*' for h in hosts + extra]
    fb = re.search(r"const FEEDBACK_URL = '(https://[^'/]+)'", script_text)
    return {
        'feedback': {'host': fb.group(1)[len('https://'):], 'path': '/feedback'} if fb else None,
        'scriptVersion': version,
        'hosts': hosts,
        'includes': includes,
        'includeDomains': extra,
        'matches': matches,
        'mux': {'url': mux_url, 'sha256': mux_sha},
    }


def source_hashes(src=SRC):
    return {name: sha256_file(os.path.join(src, name)) for name in SOURCE_FILES}


def read_json(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def xhr_sites(path=SITES):
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    out = []
    for s in data['sites']:
        page = [d for d in s['page'] if re.fullmatch(r'[a-z0-9.-]+', d)]
        media = [d for d in s['media'] if re.fullmatch(r'[a-z0-9.-]+', d)]
        if len(page) != len(s['page']) or len(media) != len(s['media']):
            raise BuildError(f"sites.json 的 {s.get('name')} 有不正常的網域")
        out.append({'name': s['name'], 'page': page, 'media': media})
    return out


def build(out, mux_path, src=SRC, script_path=SCRIPT):
    with open(script_path, encoding='utf-8') as f:
        script = f.read()
    manifest = read_json(os.path.join(src, 'manifest.json'))
    inc = {k: v for k, v in read_json(os.path.join(src, 'include-domains.json')).items() if not k.startswith('_')}
    p = plan(script, inc)
    with open(mux_path, 'rb') as f:
        mux = f.read()
    if sha256_bytes(mux) != p['mux']['sha256']:
        raise BuildError('mux.js 指紋跟腳本 @require 寫的不一樣')
    full = full_version(manifest['version'], p['scriptVersion'])

    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    manifest['version'] = full
    xs = xhr_sites()
    xhr_hosts = sorted({h for x in xs for h in x['media'] + x['page']} - set(p['hosts'] + p['includeDomains']))
    extra_perm = [f'*://*.{h}/*' for h in xhr_hosts]
    if p['feedback']:
        extra_perm.append(f"https://{p['feedback']['host']}/*")
    manifest['permissions'] = list(manifest['permissions']) + p['matches'] + extra_perm
    for cs in manifest.get('content_scripts', []):
        cs['matches'] = p['matches']                # relay 跟腳本同一批網站
    cfg = {'scriptVersion': p['scriptVersion'], 'fullVersion': full, 'hosts': p['hosts'] + p['includeDomains'],
           'includes': p['includes'], 'matches': p['matches'],
           'xhr': {'sites': xs, 'feedback': p['feedback']}}
    with open(os.path.join(src, 'shim.js'), encoding='utf-8') as f:
        shim = f.read()
    bundle = ('(function () {\n'
              f'const __VH_CFG__ = {json.dumps({k: cfg[k] for k in ("scriptVersion", "fullVersion", "hosts", "includes")}, ensure_ascii=False)};\n'
              + shim + '\n;\n'
              + mux.decode('utf-8') + '\n;\n'
              'if (__vhRun) {\n' + script + '\n}\n'
              '})();\n')
    files = {
        'manifest.json': json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
        'config.json': json.dumps(cfg, ensure_ascii=False, indent=2) + '\n',
        'background.js': open(os.path.join(src, 'background.js'), encoding='utf-8').read(),
        'relay.js': open(os.path.join(src, 'relay.js'), encoding='utf-8').read(),
        'page-bundle.js': bundle,
    }
    for name, text in files.items():
        with open(os.path.join(out, name), 'w', encoding='utf-8') as f:
            f.write(text)
    lock = {
        'extensionId': manifest['browser_specific_settings']['gecko']['id'],
        'fullVersion': full,
        'scriptVersion': p['scriptVersion'],
        'mux': p['mux'],
        'files': {name: sha256_file(os.path.join(out, name)) for name in sorted(files)},
        'userscriptSha256': sha256_file(script_path),
        'sitesJsonSha256': sha256_file(SITES),
    }
    with open(os.path.join(out, 'bundle.lock.json'), 'w', encoding='utf-8') as f:
        f.write(json.dumps(lock, ensure_ascii=False, indent=2) + '\n')
    return lock


def check_lock(src=SRC, lock_path=None):
    """回傳錯誤訊息清單；空的＝通過"""
    lock_path = lock_path or os.path.join(src, 'ext.lock.json')
    if not os.path.exists(lock_path):
        return ['沒有 ext.lock.json，請跑 update-lock']
    lock = read_json(lock_path)
    version = read_json(os.path.join(src, 'manifest.json'))['version']
    now = source_hashes(src)
    changed = sorted(n for n in SOURCE_FILES if lock['files'].get(n) != now[n])
    errors = []
    if changed and lock['version'] == version:
        errors.append(f'改了擴充（{"、".join(changed)}）但 manifest.json 的 version 沒升（還是 {version}）；升版後跑 update-lock')
    elif changed:
        errors.append(f'version 已升到 {version}，但 ext.lock.json 沒更新；請跑 update-lock')
    elif lock['version'] != version:
        errors.append(f'manifest.json version {version} 跟 ext.lock.json 的 {lock["version"]} 不一樣；請跑 update-lock')
    return errors


def update_lock(src=SRC, lock_path=None):
    lock_path = lock_path or os.path.join(src, 'ext.lock.json')
    version = read_json(os.path.join(src, 'manifest.json'))['version']
    old = read_json(lock_path) if os.path.exists(lock_path) else {}
    if old and old.get('files') != source_hashes(src) and old.get('version') == version:
        raise BuildError(f'檔案改了但 manifest.json 的 version 還是 {version}，先升版再更新鎖')
    if old and version_tuple(version) < version_tuple(old.get('version', '0.0.0')):
        raise BuildError('不能把版本改小')
    lock = {'version': version, 'files': source_hashes(src)}
    with open(lock_path, 'w', encoding='utf-8') as f:
        f.write(json.dumps(lock, ensure_ascii=False, indent=2) + '\n')
    return lock


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    b.add_argument('--mux', required=True)
    b.add_argument('--out', default=OUT)
    sub.add_parser('check-lock')
    sub.add_parser('update-lock')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'build':
            errs = check_lock()
            if errs:
                raise BuildError('；'.join(errs))
            lock = build(a.out, a.mux)
            print(f"::notice title=內建擴充::video-helper@app {lock['fullVersion']}（腳本 {lock['scriptVersion']}）")
        elif a.cmd == 'check-lock':
            errs = check_lock()
            if errs:
                raise BuildError('；'.join(errs))
            print('ext.lock.json OK')
        else:
            print(json.dumps(update_lock(), ensure_ascii=False))
    except BuildError as e:
        print(f'::error::{e}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
