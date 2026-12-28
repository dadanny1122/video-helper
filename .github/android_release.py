#!/usr/bin/env python3
"""P5-2：Android 正式發布用的工具（.github/workflows/android-release.yml；PR 的發布演練也跑同一支）。
版本和簽章指紋都寫在 android/gradle.properties。

  plan                       要不要發布（輸出 publish、version、tag 給後面的步驟）
  wait-ci                    等同一個 commit 的 android.yml 全部通過
  latest                     印出 releases/latest 的 tag
  check-latest <tag>         發布後核對：電腦版的「最新版」沒有被換掉
  sign <未簽章> <輸出>        簽章，並核對憑證指紋、套件名、版本
  meta <APK> <libs 資料夾> <輸出資料夾>  SBOM、元件清單、SHA256SUMS、發布說明
  selftest                   不連網的自我測試

金鑰只從環境變數讀（VH_KEYSTORE_B64、VH_KEYSTORE_PASSWORD），不印出來，用完馬上刪檔。
"""
import base64
import contextlib
import glob
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = 'io.github.dadanny1122.videohelper'
ALIAS = 'videohelper'
TAG = 'android-v'


def fail(msg):
    print(f'::error title=Android 發布::{msg}')
    raise SystemExit(1)


def notice(msg):
    print(f'::notice title=Android 發布::{msg}', flush=True)


def props(text=None):
    if text is None:
        with open(os.path.join(ROOT, 'android/gradle.properties'), encoding='utf-8') as f:
            text = f.read()
    return dict(re.findall(r'^([\w.]+)=(.*?)\s*$', text, re.M))


def version_tuple(v):
    m = re.fullmatch(r'(0|[1-9]\d*)\.(\d|[1-9]\d)\.(\d|[1-9]\d)', v)
    if not m:
        fail(f'版本要是 X.Y.Z，第二、三段最多 99：{v}')
    return tuple(int(x) for x in m.groups())


def version_code(v):
    a, b, c = version_tuple(v)
    return a * 10000 + b * 100 + c


def cert_of(p):
    c = p.get('vhReleaseCertSha256', '').replace(':', '').lower()
    if c and not re.fullmatch(r'[0-9a-f]{64}', c):
        fail('vhReleaseCertSha256 不是 64 位的 SHA-256')
    return c


def decide(p, tags):
    """回傳 (要不要發布, 原因)"""
    v = p['vhVersionName']
    new = version_tuple(v)
    if not cert_of(p):
        return False, '還沒有正式簽章金鑰（gradle.properties 的 vhReleaseCertSha256 是空的），不發布'
    done = [version_tuple(t[len(TAG):]) for t in tags if re.fullmatch(re.escape(TAG) + r'\d+\.\d+\.\d+', t)]
    if new in done:
        return False, f'v{v} 已經發布過，不重複發布'
    if done and new < max(done):
        fail(f'v{v} 比已發布的 v{".".join(map(str, max(done)))} 舊，手機沒辦法覆蓋更新')
    return True, f'準備發布 v{v}（版本碼 {version_code(v)}）'


def notes_for(text, v):
    """版本標題後面可以接說明文字；抓不到或是空的就停下來，不發布空白說明"""
    m = re.search(r'^## v' + re.escape(v) + r'(?![\d.])[^\n]*\n(.*?)(?=^## |\Z)', text, re.S | re.M)
    if not m or not m.group(1).strip():
        fail(f'android/CHANGELOG.md 沒有 v{v} 的說明')
    return m.group(1).strip()


def gh(*args):
    r = subprocess.run(['gh', *args], capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        fail(f'gh {args[0]} {args[1]} 失敗：{r.stderr.strip()[:300]}')
    return r.stdout


def repo():
    return os.environ['GITHUB_REPOSITORY']


def output(**kv):
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a', encoding='utf-8') as f:
        for k, v in kv.items():
            f.write(f'{k}={v}\n')


def cmd_plan():
    p = props()
    # tag 和發布都看：tag 在、發布被刪掉的版本也不能重用
    refs = json.loads(gh('api', f'repos/{repo()}/git/matching-refs/tags/{TAG}'))
    ok, why = decide(p, [r['ref'][len('refs/tags/'):] for r in refs])
    if ok:
        with open(os.path.join(ROOT, 'android/CHANGELOG.md'), encoding='utf-8') as f:
            notes_for(f.read(), p['vhVersionName'])
    notice(why)
    output(publish='1' if ok else '0', version=p['vhVersionName'], tag=TAG + p['vhVersionName'])


def ci_state(runs):
    """runs＝這個 commit 在 main 上的 android.yml；回傳 success／wait／missing／其他（失敗原因）"""
    runs = [r for r in runs if r['event'] in ('push', 'workflow_dispatch') and r['head_branch'] == 'main']
    if not runs:
        return 'missing'
    if any(r['conclusion'] == 'success' for r in runs):
        return 'success'
    if any(r['status'] != 'completed' for r in runs):
        return 'wait'
    return str(max(runs, key=lambda r: r['id'])['conclusion'])


def cmd_wait_ci(minutes=75):
    sha = os.environ['GITHUB_SHA']
    start = time.time()
    while True:
        runs = json.loads(gh('api', f'repos/{repo()}/actions/workflows/android.yml/runs?head_sha={sha}&per_page=50'))['workflow_runs']
        st, waited = ci_state(runs), (time.time() - start) / 60
        if st == 'success':
            return notice(f'{sha[:7]} 的 Android CI 全部通過')
        if st not in ('wait', 'missing'):
            fail(f'{sha[:7]} 的 Android CI 沒過（{st}），不發布')
        if (st == 'missing' and waited > 10) or waited > minutes:
            fail(f'等不到 {sha[:7]} 的 Android CI（{st}）。到 Actions 手動跑一次「Android PoC」（選 main），過了再重跑這個')
        time.sleep(30)


def cmd_latest():
    print(json.loads(gh('api', f'repos/{repo()}/releases/latest'))['tag_name'])


def cmd_check_latest(before):
    now = json.loads(gh('api', f'repos/{repo()}/releases/latest'))['tag_name']
    # 期間剛好發布新電腦版也算正常（v 開頭）；變成 Android 版就會弄壞電腦版的一鍵更新
    if not re.fullmatch(r'v\d+\.\d+\.\d+', now):
        fail(f'releases/latest 變成 {now}（原本 {before}），電腦版一鍵更新會壞。馬上到發布頁把 Android 版勾成 pre-release')
    notice(f'releases/latest 還是電腦版 {now}')


def sdk_tool(name):
    sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or ''
    hits = glob.glob(os.path.join(sdk, 'build-tools', '*', name)) + glob.glob(os.path.join(sdk, 'cmdline-tools', '*', 'bin', name))
    if not hits:
        fail(f'找不到 {name}')
    return max(hits, key=lambda p: [int(x) for x in re.findall(r'\d+', p)])


def run(cmd, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', env=env)
    if r.returncode:
        fail(f'{os.path.basename(cmd[0])} 失敗：{(r.stderr or r.stdout).strip()[:500]}')
    return r.stdout


def signer_certs(text):
    return set(re.findall(r'certificate SHA-256 digest: ([0-9a-f]{64})', text))


def cmd_sign(src, dst, want=None):
    p = props()
    want = (want or cert_of(p)).lower()
    b64, pw = (os.environ.get(k, '').strip() for k in ('VH_KEYSTORE_B64', 'VH_KEYSTORE_PASSWORD'))
    if not b64 or not pw:
        fail('讀不到金鑰（environment android-release 的兩個 secret）')
    if not want:
        fail('沒有憑證指紋可以核對')
    apksigner = sdk_tool('apksigner')
    fd, ks = tempfile.mkstemp(suffix='.p12')            # mkstemp：只有自己讀得到
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(base64.b64decode(b64))
        run([apksigner, 'sign', '--ks', ks, '--ks-type', 'PKCS12', '--ks-key-alias', ALIAS,
             '--ks-pass', 'env:VH_PW', '--key-pass', 'env:VH_PW', '--out', dst, src], env={**os.environ, 'VH_PW': pw})
    finally:
        os.remove(ks)
    got = signer_certs(run([apksigner, 'verify', '--print-certs', dst]))
    if got != {want}:
        os.remove(dst)
        fail(f'簽章憑證不對：{"、".join(sorted(got)) or "讀不到"}（預期 {want}）')
    aa = sdk_tool('apkanalyzer')
    v = p['vhVersionName']
    for what, exp in (('application-id', PKG), ('version-name', v), ('version-code', str(version_code(v)))):
        val = run([aa, 'manifest', what, dst]).strip()
        if val != exp:
            fail(f'APK 的 {what} 是 {val}，應該是 {exp}')
    notice(f'已簽章 v{v}，憑證指紋 {want}')


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def parse_deps(text):
    """gradle dependencies 的樹 → {(group, name): 實際版本}；(c)＝只是版本限制，不算"""
    out = {}
    for line in text.splitlines():
        m = re.search(r'--- ([\w.-]+):([\w.-]+)(?::(\{[^}]*\}|[^\s{]+))?(?: -> (\S+))?((?: \([*cn]\))*)\s*$', line)
        if not m or '(c)' in m.group(5):
            continue
        g, n, v, to = m.group(1), m.group(2), m.group(3), m.group(4)
        if to and to.count(':') == 2:
            g, n, v = to.split(':')
        elif to:
            v = to
        if not v or v.startswith('{'):
            fail(f'看不懂的依賴：{line.strip()}')
        out[(g, n)] = v
    return out


def parse_hashes(text):
    """sha256sum 的輸出（./group/name/version/sha1/檔名）→ {(group, name, version): [{file, sha256}]}"""
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r'([0-9a-f]{64})  \./([^/]+)/([^/]+)/([^/]+)/[^/]+/([^/]+)', line)
        if m and not m.group(5).endswith('-sources.jar'):
            out.setdefault(m.group(2, 3, 4), []).append({'file': m.group(5), 'sha256': m.group(1)})
    return out


def cmd_meta(apk, libdir, out, cert=None):
    p = props()
    v, cert = p['vhVersionName'], cert or cert_of(p)
    texts = {}
    for fn in ('deps.txt', 'sha256.txt', 'bundle.lock.json'):
        with open(os.path.join(libdir, fn), encoding='utf-8') as f:
            texts[fn] = f.read()
    deps, hashes, bundle = parse_deps(texts['deps.txt']), parse_hashes(texts['sha256.txt']), json.loads(texts['bundle.lock.json'])
    names = {n for _, n in deps}
    if not any(n.startswith('geckoview') for n in names) or 'okhttp' not in names:
        fail(f'依賴清單不完整，找不到 GeckoView 或 OkHttp：{sorted(names)[:10]}')
    libs = [{'group': g, 'name': n, 'version': ver, 'files': sorted(hashes.get((g, n, ver), []), key=lambda x: x['file'])}
            for (g, n), ver in sorted(deps.items())]
    for x in libs:
        if x['name'].startswith('geckoview') and not x['files']:
            fail(f"沒有 {x['name']} {x['version']} 的檔案指紋")
    os.makedirs(out, exist_ok=True)
    name = os.path.basename(apk)

    def write(fn, data):
        with open(os.path.join(out, fn), 'w', encoding='utf-8') as f:
            f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2) + '\n')

    write('components-android.lock.json', {
        'format': 1, 'app': {'package': PKG, 'version': v, 'versionCode': version_code(v), 'file': name,
                             'size': os.path.getsize(apk), 'sha256': sha256(apk), 'signerCertSha256': cert},
        'commit': os.environ.get('GITHUB_SHA', ''), 'extension': bundle, 'libraries': libs})
    comps = [{'type': 'library', 'group': x['group'], 'name': x['name'], 'version': x['version'],
              'purl': f"pkg:maven/{x['group']}/{x['name']}@{x['version']}",
              'hashes': [{'alg': 'SHA-256', 'content': x['files'][0]['sha256']}] if len(x['files']) == 1 else []} for x in libs]
    comps += [{'type': 'library', 'name': 'mux.js', 'version': re.search(r'mux\.js@([\d.]+)', bundle['mux']['url']).group(1),
               'hashes': [{'alg': 'SHA-256', 'content': bundle['mux']['sha256']}]},
              {'type': 'application', 'name': 'video-helper.user.js', 'version': bundle['scriptVersion'],
               'hashes': [{'alg': 'SHA-256', 'content': bundle['userscriptSha256']}]}]
    write('sbom-android.cdx.json', {
        'bomFormat': 'CycloneDX', 'specVersion': '1.5', 'version': 1, 'serialNumber': f'urn:uuid:{uuid.uuid4()}',
        'metadata': {'component': {'type': 'application', 'name': PKG, 'version': v, 'hashes': [{'alg': 'SHA-256', 'content': sha256(apk)}]}},
        'components': comps})
    write('SHA256SUMS', ''.join(f'{sha256(x)}  {os.path.basename(x)}\n' for x in
                                [apk, os.path.join(out, 'components-android.lock.json'), os.path.join(out, 'sbom-android.cdx.json')]))
    with open(os.path.join(ROOT, 'android/CHANGELOG.md'), encoding='utf-8') as f:
        notes = notes_for(f.read(), v)
    write('release_notes.md', f'''{notes}

**安裝**：手機下載 `{name}` 打開，照畫面允許「安裝不明應用程式」；裝完建議把這個權限關回去。
手機上如果有 2026-12-23 以前的舊測試版（名稱一樣是「Video Helper」），要先移除才能裝，舊版 App 裡的設定、擴充功能和下載清單會清空，已經下載好的影片會留著。

🔒 檔案指紋（SHA-256）：`{sha256(apk)}`
🔑 簽章憑證指紋（每一版都一樣）：`{cert}`
確認沒被換掉（最可靠）：`gh attestation verify {name} -R {os.environ.get('GITHUB_REPOSITORY', 'dadanny1122/video-helper')} --signer-workflow {os.environ.get('GITHUB_REPOSITORY', 'dadanny1122/video-helper')}/.github/workflows/android-release.yml --source-ref refs/heads/main --deny-self-hosted-runners`
附件：`sbom-android.cdx.json`＝用了哪些套件和版本、`components-android.lock.json`＝每個元件的指紋
''')
    notice(f'{len(comps)} 個元件，APK {os.path.getsize(apk) / 1048576:.1f} MB，SHA-256 {sha256(apk)}')


def cmd_selftest():
    def stops(f, *a):
        try:
            with contextlib.redirect_stdout(io.StringIO()):     # 故意測錯誤，不要在 CI 印出 ::error
                f(*a)
        except SystemExit:
            return True
        return False
    c = 'ab' * 32
    base = {'vhVersionName': '0.2.0', 'vhReleaseCertSha256': c}
    assert version_code('0.1.0') == 100 and version_code('1.2.3') == 10203
    assert all(stops(version_code, v) for v in ('1.2', '1.100.0', '1.2.3-poc', '01.2.3', '1.02.3'))
    assert decide({**base, 'vhReleaseCertSha256': ''}, [])[0] is False
    assert decide(base, ['android-v0.1.0', 'v1.54.1', 'userscript-v3.29.12'])[0] is True
    assert decide(base, ['android-v0.2.0'])[0] is False
    assert stops(decide, base, ['android-v0.10.0']) and stops(decide, {**base, 'vhReleaseCertSha256': 'xyz'}, [])
    assert cert_of({'vhReleaseCertSha256': ':'.join(['AB'] * 32)}) == c
    log = '# 標題\n\n## v0.1.0（第一版，後面有字）\n\n- 甲\n\n## v0.1.00\n- 乙\n\n## v0.0.9\n'
    assert notes_for(log, '0.1.0') == '- 甲' and stops(notes_for, log, '0.0.9') and stops(notes_for, log, '0.3.0')
    r = {'id': 1, 'event': 'push', 'head_branch': 'main', 'status': 'completed', 'conclusion': 'success'}
    assert ci_state([]) == ci_state([{**r, 'event': 'pull_request'}]) == 'missing'
    assert ci_state([r]) == 'success' and ci_state([{**r, 'conclusion': 'failure'}]) == 'failure'
    assert ci_state([{**r, 'status': 'in_progress', 'conclusion': None}]) == 'wait'
    assert ci_state([{**r, 'conclusion': 'cancelled'}, {**r, 'id': 2}]) == 'success'
    tree = '''geckoReleaseRuntimeClasspath - Resolved
+--- org.jetbrains.kotlin:kotlin-stdlib:2.4.21
|    \\--- org.jetbrains:annotations:13.0 -> 23.0.0
+--- com.squareup.okhttp3:okhttp:{strictly 4.12.0} -> 4.12.0
|    +--- com.squareup.okio:okio:3.6.0 (c)
|    \\--- com.squareup.okio:okio:3.6.0 (*)
+--- a.b:old:1.0 -> c.d:new:2.0
\\--- org.mozilla.geckoview:geckoview-arm64-v8a:162.0.1
'''
    d = parse_deps(tree)
    assert d == {('org.jetbrains.kotlin', 'kotlin-stdlib'): '2.4.21', ('org.jetbrains', 'annotations'): '23.0.0',
                 ('com.squareup.okhttp3', 'okhttp'): '4.12.0', ('com.squareup.okio', 'okio'): '3.6.0', ('c.d', 'new'): '2.0',
                 ('org.mozilla.geckoview', 'geckoview-arm64-v8a'): '162.0.1'}, d
    h = parse_hashes(f'{c}  ./com.a/b/1.0/0123/b-1.0.aar\n{c}  ./com.a/b/1.0/0456/b-1.0-sources.jar\n')
    assert h == {('com.a', 'b', '1.0'): [{'file': 'b-1.0.aar', 'sha256': c}]}, h
    assert signer_certs(f'Signer #1 certificate SHA-256 digest: {c}\nSigner #1 certificate SHA-1 digest: 12') == {c}
    p = props()
    version_code(p['vhVersionName'])
    cert_of(p)
    with open(os.path.join(ROOT, 'android/CHANGELOG.md'), encoding='utf-8') as f:
        notes_for(f.read(), p['vhVersionName'])
    # P5-3：模擬器測試允許的主機都要寫在隱私說明裡
    with open(os.path.join(ROOT, '.github/android_emulator_test.py'), encoding='utf-8') as f:
        t = f.read()
    hosts, plain = (re.findall(r"'([a-z0-9.-]+\.[a-z]+)'", re.search(p, t, re.S | re.M).group(1))
                    for p in (r'^KNOWN_HOSTS = \{(.*?)^\}', r'^KNOWN_HTTP = \{(.*?)\}'))
    with open(os.path.join(ROOT, 'docs/android/privacy.html'), encoding='utf-8') as f:
        page = f.read()
    miss = [h for h in [*hosts, *plain, 'api.github.com'] if h not in page]
    assert len(hosts) > 5 and plain and not miss, f'隱私說明沒寫：{miss}'
    print('selftest OK')


if __name__ == '__main__':
    cmds = {'plan': cmd_plan, 'wait-ci': cmd_wait_ci, 'latest': cmd_latest, 'check-latest': cmd_check_latest,
            'sign': cmd_sign, 'meta': cmd_meta, 'selftest': cmd_selftest}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        raise SystemExit(__doc__)
    cmds[sys.argv[1]](*sys.argv[2:])
