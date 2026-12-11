#!/usr/bin/env python3
"""P2-9：PR 檢查版本有沒有升（規則：改腳本 @version +1；改 Android 內建擴充要升 manifest version）。
- video-helper.user.js 跟基準分支不一樣 → @version 一定要比基準大（X.Y.Z 逐段比）
- android/extensions/video-helper/ 有改 → manifest.json 的 version 一定要比基準大（ext.lock.json 另有 bundle_ext.py check-lock 核對）
用法：python3 -I .github/version_check.py <基準 commit，例如 origin/main>
"""
import json
import re
import subprocess
import sys

BASE = sys.argv[1] if len(sys.argv) > 1 else 'origin/main'


def git(*a):
    return subprocess.run(['git', *a], capture_output=True, text=True)


def changed(path):
    return bool(git('diff', '--name-only', BASE, 'HEAD', '--', path).stdout.strip())


def tup(v):
    if not re.fullmatch(r'\d+(\.\d+)*', v or ''):
        raise SystemExit(f'::error::版本格式不對：{v!r}')
    return tuple(int(x) for x in v.split('.'))


def script_ver(text):
    m = re.search(r'^// @version\s+(\S+)', text, re.M)
    return m and m.group(1)


errors = []
if changed('video-helper.user.js'):
    old = script_ver(git('show', f'{BASE}:video-helper.user.js').stdout)
    new = script_ver(open('video-helper.user.js', encoding='utf-8').read())
    if not old or tup(new) <= tup(old):
        errors.append(f'改了 video-helper.user.js，但 @version 沒升（基準 {old}，現在 {new}）')
    else:
        print(f'✅ 腳本 @version {old} → {new}')
else:
    print('腳本沒改')
if changed('android/extensions/video-helper/'):
    o = git('show', f'{BASE}:android/extensions/video-helper/manifest.json').stdout
    old = json.loads(o)['version'] if o else None
    new = json.load(open('android/extensions/video-helper/manifest.json', encoding='utf-8'))['version']
    if old and tup(new) <= tup(old):
        errors.append(f'改了 android/extensions/video-helper，但 manifest version 沒升（基準 {old}，現在 {new}）')
    else:
        print(f'✅ 內建擴充 version {old} → {new}')
else:
    print('內建擴充沒改')
for e in errors:
    print(f'::error title=版本沒升::{e}')
sys.exit(1 if errors else 0)
