#!/usr/bin/env python3
"""P5-1：正式版（release）APK 不能有除錯入口。打包後直接檢查 APK 檔，不靠「程式應該沒包進去」的推論。
1. 原始碼：遠端除錯、console 輸出、about:config、設定檔都由 TestHooks 決定，release 的 TestHooks 是關的
2. assets：只有內建的 Video Helper，沒有測試擴充、測試影片
3. 程式（dex）：沒有測試用的 intent 名稱、舊的驗證擴充
4. manifest：不能 debuggable、不准明文連線、換手機時不搬資料；我們自己的元件只有主畫面對外開放
用法：python3 -I .github/android_release_check.py <release.apk>
      python3 -I .github/android_release_check.py --expect-debug <debug.apk>   反向確認：debug 版每一類都要抓得到
"""
import glob
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'android', 'app', 'src')
PKG = 'io.github.dadanny1122.videohelper'
JAVA = os.path.join('java', *PKG.split('.'))
BAD_ASSETS = ('assets/vhprobe', 'assets/vhspike', 'assets/vhtest')
BAD_DEX = (b'vh.test.', b'vhtest/', b'vhprobe', b'vhspike', b'spike.report')
A = '{http://schemas.android.com/apk/res/android}'


def source_problems():
    """最後的值看不進 APK（被最佳化掉），所以核對原始碼的寫法"""
    out = []
    with open(os.path.join(SRC, 'gecko', JAVA, 'MainActivity.kt'), encoding='utf-8') as f:
        main = f.read()
    for call, want in (('consoleOutput', 'TestHooks.ENABLED'), ('remoteDebuggingEnabled', 'TestHooks.ENABLED'),
                       ('aboutConfigEnabled', 'TestHooks.ENABLED'), ('configFilePath', 'TestHooks.CONFIG_FILE')):
        got = re.findall(r'\.%s\(([^)]*)\)' % call, main)
        if got != [want]:
            out.append(f'原始碼：{call} 應該是 {want}，現在是 {got}')
    with open(os.path.join(SRC, 'geckoRelease', JAVA, 'TestHooks.kt'), encoding='utf-8') as f:
        hooks = f.read()
    if 'const val ENABLED = false' not in hooks or 'const val CONFIG_FILE = ""' not in hooks:
        out.append('原始碼：release 的 TestHooks 沒有關掉')
    return out


def manifest_xml(apk):
    sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or ''
    tools = sorted(glob.glob(os.path.join(sdk, 'cmdline-tools', '*', 'bin', 'apkanalyzer')))
    if not tools:
        raise SystemExit('::error title=正式版檢查::找不到 apkanalyzer')
    return subprocess.run([tools[-1], 'manifest', 'print', apk], check=True, capture_output=True, text=True, encoding='utf-8').stdout


def manifest_problems(xml):
    root = ET.fromstring(xml)
    app = root.find('application')
    out = []
    if app.get(A + 'debuggable') == 'true':
        out.append('manifest：debuggable')
    if app.get(A + 'usesCleartextTraffic') != 'false':
        out.append('manifest：沒有禁止明文連線')
    if not app.get(A + 'dataExtractionRules'):
        out.append('manifest：沒有排除換手機時的資料搬移')
    exported = [e.get(A + 'name') for e in app if e.get(A + 'exported') == 'true']
    ours = [n for n in exported if n and (n.startswith(PKG) or n.startswith('.'))]
    if [n.split('.')[-1] for n in ours] != ['MainActivity']:
        out.append(f'manifest：對外開放的元件不是只有主畫面 {ours}')
    info = {'權限': [e.get(A + 'name') for e in root.findall('uses-permission')], '對外開放的元件': exported}
    return out, info


def apk_problems(apk):
    out = []
    with zipfile.ZipFile(apk) as z:
        names = z.namelist()
        if 'assets/videohelper/manifest.json' not in names:
            out.append('assets：找不到內建的 Video Helper')
        bad = sorted({n for n in names if n.startswith(BAD_ASSETS)})
        if bad:
            out.append(f'assets：有測試檔案 {bad[:5]}')
        dex = [n for n in names if re.fullmatch(r'classes\d*\.dex', n)]
        if not dex:
            out.append('dex：找不到程式')
        found = sorted({m.decode() for n in dex for m in BAD_DEX if m in z.read(n)})
        if found:
            out.append(f'dex：有測試入口 {found}')
    return out


def main(argv):
    debug = '--expect-debug' in argv
    apks = [a for a in argv if not a.startswith('--')]
    if len(apks) != 1:
        raise SystemExit('::error title=正式版檢查::要剛好一個 APK：' + '、'.join(apks))
    m, info = manifest_problems(manifest_xml(apks[0]))
    probs = apk_problems(apks[0]) + m
    if debug:
        miss = [k for k in ('assets：有測試檔案', 'dex：有測試入口', 'manifest：debuggable') if not any(p.startswith(k) for p in probs)]
        print('debug 版抓到：', probs)
        if miss:
            print('::error title=正式版檢查::檢查失效，debug 版沒抓到：' + '、'.join(miss))
        return 1 if miss else 0
    probs += source_problems()
    for k, v in info.items():
        print(f'{k}：' + '、'.join(str(x) for x in v))
    for p in probs:
        print('::error title=正式版檢查::' + p)
    if not probs:
        print('::notice title=正式版檢查::通過，沒有測試擴充、測試入口、遠端除錯')
    return 1 if probs else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
