#!/usr/bin/env python3
"""P3-2a：核對 Gradle 下載回來、會包進 App 的第三方程式庫是不是 android/deps.lock.json 記的那個檔（SHA-256）。
在單元測試之後、打包 APK 之前跑（那時 Gradle 已經下載好）。找不到或指紋不對就失敗。
用法：python3 -I .github/android_deps_check.py [Gradle 快取資料夾]"""
import hashlib
import json
import pathlib
import sys

root = pathlib.Path(__file__).resolve().parent.parent
cache = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path.home() / '.gradle/caches/modules-2/files-2.1'
bad = 0
for f in json.loads((root / 'android/deps.lock.json').read_text(encoding='utf-8'))['files']:
    got = {hashlib.sha256(p.read_bytes()).hexdigest() for p in cache.rglob(f['file'])}
    if got == {f['sha256']}:
        print(f"::notice title=程式庫指紋::{f['file']} OK")
    else:
        bad = 1
        print(f"::error title=程式庫指紋::{f['file']}：{'找不到' if not got else '不對 ' + '、'.join(sorted(got))}（預期 {f['sha256']}）")
sys.exit(bad)
