#!/usr/bin/env python3
"""P5-4：每週檢查 Android App 的瀏覽器核心（GeckoView）有沒有新版、用到的套件有沒有已知漏洞。
（.github/workflows/android-update.yml；PR 和發布也用同一支查漏洞）

  check                        有沒有新的穩定版（輸出 newer、current、latest、major）
  apply <版本>                 改 gradle.properties、CHANGELOG（App 版本 +0.0.1）、Gradle 核對檔裡 GeckoView 的 SHA-256，不 commit
  vuln [--block] <清單>        清單＝發布附件 components-android.lock.json，或 gradle dependencies 的輸出
                               高風險（或查不到嚴重程度）的漏洞、GeckoView 落後太久 → 有 --block 就失敗，沒有就只警告
  selftest                     不連網的自我測試

暫時放行寫在 android/vuln-allow.json，一定要有到期日。
"""
import contextlib
import datetime
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # -I 不會自己加
import android_release as rel
import gradle_verify

ROOT = rel.ROOT
MAVEN = 'https://maven.mozilla.org/maven2/org/mozilla/geckoview'
OSV = 'https://api.osv.dev/v1'
LATE_DAYS = 14          # 比我們新的穩定版打包超過這麼多天還沒跟上 → 不發布
GV = re.compile(r'(\d+)\.\d+(?:\.\d+)?\.(\d{14})')
HIGH = ('CRITICAL', 'HIGH', '查不到')
NEXT = '## 下一版'       # 還沒發布的改動先寫在這一段，apply 會換成真的版本


def fetch(url, data=None, tries=3):
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                                 headers={'User-Agent': 'VideoHelper-CI', 'Content-Type': 'application/json'})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode('utf-8')
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i == tries - 1 or getattr(e, 'code', 0) == 404:
                raise
            time.sleep(5 * (i + 1))


def gv_key(v):
    m = GV.fullmatch(v)
    if not m:
        rel.fail(f'看不懂的 GeckoView 版本：{v!r}')
    return int(m.group(1)), int(m.group(2))


def newest(xml):
    """<release> 是「最後上傳的」，不一定是最大的，所以自己從清單裡挑"""
    vs = [v for v in re.findall(r'<version>([^<]+)</version>', xml) if GV.fullmatch(v)]
    if not vs:
        rel.fail('Mozilla 的版本清單是空的')
    return max(vs, key=gv_key)


def latest_gv():
    return newest(fetch(f'{MAVEN}/geckoview-arm64-v8a/maven-metadata.xml'))


def cmd_check():
    cur, new = rel.props()['geckoviewVersion'], latest_gv()
    newer = gv_key(new) > gv_key(cur)
    rel.notice(f'GeckoView 現在 {cur}，最新穩定版 {new}')
    rel.output(newer=int(newer), current=cur, latest=new, major=int(gv_key(new)[0] != gv_key(cur)[0]))


def bump(v):
    a, b, c = rel.version_tuple(v)
    if (b, c) == (99, 99):
        return f'{a + 1}.0.0'
    return f'{a}.{b}.{c + 1}' if c < 99 else f'{a}.{b + 1}.0'


def updated(props, log, new):
    """回傳 (新的 gradle.properties, 新的 CHANGELOG, 新的 App 版本)"""
    p = rel.props(props)
    old, v = p['geckoviewVersion'], bump(p['vhVersionName'])
    if gv_key(new) <= gv_key(old):
        rel.fail(f'{new} 沒有比 {old} 新')
    for k, val in (('geckoviewVersion', new), ('vhVersionName', v)):
        props, n = re.subn(rf'^{k}=.*$', f'{k}={val}', props, flags=re.M)
        assert n == 1, k
    line = f'- 瀏覽器核心 GeckoView 更新到 {new}（原本 {old}），跟上 Mozilla 的修正\n'
    if NEXT in log:
        m = re.search(rf'^{NEXT}[^\n]*\n\s*(.*?)\s*(?=^## |\Z)', log, re.S | re.M)
        log = log[:m.start()] + f'## v{v}\n\n{line}{m.group(1)}\n\n'.replace('\n\n\n', '\n\n') + log[m.end():]
    else:
        i = log.index('## ')
        log = log[:i] + f'## v{v}\n\n{line}\n' + log[i:]
    rel.notes_for(log, v)
    return props, log, v


def cmd_apply(new):
    gv_key(new)
    for a in ('geckoview-arm64-v8a', 'geckoview-x86_64'):       # 手機用、模擬器測試用，兩個都要有
        fetch(f'{MAVEN}/{a}/{new}/{a}-{new}.pom')
    paths = [os.path.join(ROOT, 'android', x) for x in ('gradle.properties', 'CHANGELOG.md')]
    texts = []
    for x in paths:
        with open(x, encoding='utf-8') as f:
            texts.append(f.read())
    # P6-2b：Gradle 會核對每個套件的 SHA-256，GeckoView 換版本要一起換，不然打包會停在核對。先算好再寫檔，中途失敗就什麼都不改
    old, deps = rel.props(texts[0])['geckoviewVersion'], []
    *texts, v = updated(*texts, new)
    if os.path.exists(gradle_verify.FILE):
        t, deps = gradle_verify.bump(gradle_verify.read(gradle_verify.FILE), old, new)
        paths.append(gradle_verify.FILE)
        texts.append(t)
    for x, t in zip(paths, texts):
        with open(x, 'w', encoding='utf-8', newline='\n') as f:
            f.write(t)
    if deps:
        print('::warning title=GeckoView::它用的套件也換了版本，核對檔可能還要補：' + '、'.join(deps))
    rel.output(app=v, deps=' '.join(deps))


def parts(text, script):
    """→ ([(OSV 生態系, 名稱, 版本)], GeckoView 版本)"""
    if text.lstrip().startswith('{'):
        d = json.loads(text)
        libs = [(x['group'], x['name'], x['version']) for x in d['libraries']]
        mux = d['extension']['mux']['url']
    else:
        libs = [(g, n, v) for (g, n), v in rel.parse_deps(text).items()]
        mux = re.search(r'^// @require\s+(\S*mux\S*)', script, re.M).group(1)
    gv = [v for g, n, v in libs if g == 'org.mozilla.geckoview' and n.startswith('geckoview')]
    if len(gv) != 1 or not any(n == 'okhttp' for _, n, _ in libs):
        rel.fail(f'套件清單不完整（{len(libs)} 個，GeckoView {gv}）')
    out = [('Maven', f'{g}:{n}', v) for g, n, v in libs if g != 'org.mozilla.geckoview']
    return out + [('npm', 'mux.js', re.search(r'mux\.js@([\d.]+)', mux).group(1))], gv[0]


def allowed(ids, allow, today):
    return next((a for a in allow if a['id'] in ids and today <= datetime.date.fromisoformat(a['until'])), None)


def judge(found, gv, new, allow, today):
    """found＝[(套件, 版本, OSV 資料)] → [(要不要擋, 說明)]"""
    out = []

    def add(bad, ids, text):
        a = bad and allowed(ids, allow, today)
        out.append((bool(bad and not a), text + (f"｜暫時放行到 {a['until']}：{a['why']}" if a else '')))

    for name, ver, v in found:
        if v.get('withdrawn'):
            continue
        ids = [v['id'], *v.get('aliases', [])]
        sev = str((v.get('database_specific') or {}).get('severity') or '查不到').upper()
        add(sev in HIGH, ids, f"{name} {ver}：{'、'.join(ids)}（嚴重程度 {sev}）{v.get('summary', '')[:120]}")
    if gv_key(new) > gv_key(gv):
        built = datetime.datetime.strptime(str(gv_key(new)[1])[:8], '%Y%m%d').date()
        days = (today - built).days
        add(days > LATE_DAYS, ['GECKOVIEW'], f'GeckoView {gv} 不是最新，{new} 已經打包 {days} 天（超過 {LATE_DAYS} 天就不發布）')
    return out


def cmd_vuln(*args):
    block = '--block' in args
    path, = [a for a in args if a != '--block']
    with open(path, encoding='utf-8') as f, open(os.path.join(ROOT, 'video-helper.user.js'), encoding='utf-8') as s:
        items, gv = parts(f.read(), s.read())
    with open(os.path.join(ROOT, 'android/vuln-allow.json'), encoding='utf-8') as f:
        allow = json.load(f)['allow']
    try:
        res = json.loads(fetch(f'{OSV}/querybatch', {'queries': [
            {'package': {'ecosystem': e, 'name': n}, 'version': v} for e, n, v in items]}))['results']
        if len(res) != len(items) or any(r.get('next_page_token') for r in res):
            raise ValueError('OSV 的回答不完整')
        info = {i: json.loads(fetch(f'{OSV}/vulns/{i}')) for i in sorted({v['id'] for r in res for v in r.get('vulns') or []})}
        new = latest_gv()
    except (OSError, ValueError, KeyError) as e:
        print(f"::{'error' if block else 'warning'} title=漏洞檢查::查不到資料，不能當作沒有漏洞：{e}")
        raise SystemExit(1 if block else 0)
    found = [(n, v, info[x['id']]) for (_, n, v), r in zip(items, res) for x in r.get('vulns') or []]
    out = judge(found, gv, new, allow, datetime.datetime.now(datetime.timezone.utc).date())
    for bad, text in out:
        print(f"::{'error' if bad and block else 'warning'} title=漏洞檢查::{'❌ ' if bad else ''}{text}")
    bad = [t for b, t in out if b]
    rel.notice(f'漏洞檢查：{len(items)} 個套件、GeckoView {gv}，要處理 {len(bad)} 項、其他 {len(out) - len(bad)} 項')
    with open(os.environ.get('VULN_MD', os.devnull), 'w', encoding='utf-8') as f:
        f.write(''.join(f'- {t}\n' for t in bad))
    if bad and block:
        raise SystemExit(1)


def cmd_selftest():
    def stops(f, *a):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                f(*a)
        except SystemExit:
            return True
        return False
    old, new = '162.0.20261214154921', '162.0.20261218144139'
    xml = ''.join(f'<version>{v}</version>' for v in ('99.0.20220411174855', new, old, '163.0-beta', '140.9.1.20261220000000'))
    assert newest(xml) == new and stops(newest, '<release>x</release>')
    assert gv_key('163.0.20261201000000') > gv_key(new) and stops(gv_key, '162.0;rm') and stops(gv_key, '')
    assert [bump(v) for v in ('0.1.1', '0.1.99', '0.99.99')] == ['0.1.2', '0.2.0', '1.0.0']
    pr = f'a=1\ngeckoviewVersion={old}\nvhVersionName=0.1.1\n'
    p, c, v = updated(pr, '# 標題\n\n## v0.1.1\n\n- 舊\n', new)
    assert (p, v) == (f'a=1\ngeckoviewVersion={new}\nvhVersionName=0.1.2\n', '0.1.2')
    assert c.startswith('# 標題\n\n## v0.1.2\n\n- 瀏覽器核心') and c.endswith('\n\n## v0.1.1\n\n- 舊\n'), c
    c = updated(pr, f'# 標題\n\n{NEXT}（還沒發布）\n\n- 甲\n- 乙\n\n## v0.1.1\n\n- 舊\n', new)[1]
    assert NEXT not in c and c.endswith('的修正\n- 甲\n- 乙\n\n## v0.1.1\n\n- 舊\n') and '- 舊' not in rel.notes_for(c, '0.1.2'), c
    assert stops(updated, pr, '## v0.1.1\n- 舊\n', old)
    tree = f'+--- com.squareup.okhttp3:okhttp:4.12.0\n\\--- org.mozilla.geckoview:geckoview-arm64-v8a:{old}\n'
    js = '// @require      https://x/npm/mux.js@6.3.0/dist/mux.min.js#sha256=ab\n'
    want = ([('Maven', 'com.squareup.okhttp3:okhttp', '4.12.0'), ('npm', 'mux.js', '6.3.0')], old)
    lock = {'libraries': [{'group': 'com.squareup.okhttp3', 'name': 'okhttp', 'version': '4.12.0'},
                          {'group': 'org.mozilla.geckoview', 'name': 'geckoview-arm64-v8a', 'version': old}],
            'extension': {'mux': {'url': 'https://x/npm/mux.js@6.3.0/dist/mux.min.js'}}}
    assert parts(tree, js) == want == parts(json.dumps(lock), '') and stops(parts, '沒有東西', js)
    d = datetime.date(2026, 12, 24)
    vul = lambda s, **k: ('x', '1', {'id': 'GHSA-1', 'aliases': ['CVE-1'], **({'database_specific': {'severity': s}} if s else {}), **k})
    bad = lambda found, allow=(), gv=new, day=d: [b for b, _ in judge(found, gv, new, allow, day)]
    ok = [{'id': 'CVE-1', 'until': '2026-12-24', 'why': '沒用到'}]
    assert bad([vul('HIGH'), vul('CRITICAL'), vul(None), vul('MODERATE'), vul('LOW')]) == [True, True, True, False, False]
    assert bad([vul('HIGH')], ok) == [False] and bad([vul('HIGH')], ok, day=datetime.date(2026, 12, 25)) == [True]
    assert bad([vul('HIGH', withdrawn='x')]) == [] == bad([])
    assert bad([], gv=old) == [False] and bad([], gv=old, day=datetime.date(2027, 1, 2)) == [True]
    with open(os.path.join(ROOT, 'android/vuln-allow.json'), encoding='utf-8') as f:
        for a in json.load(f)['allow']:
            assert a['id'] and a['why'] and datetime.date.fromisoformat(a['until'])
    gv_key(rel.props()['geckoviewVersion'])
    with open(os.path.join(ROOT, 'android/settings.gradle.kts'), encoding='utf-8') as f:
        assert re.search(r'exclusiveContent \{\s*forRepository \{ maven\("https://maven\.mozilla\.org/maven2/"\) \}\s*'
                         r'filter \{ includeGroup\("org\.mozilla\.geckoview"\) \}', f.read()), 'GeckoView 只准從 Mozilla 抓'
    print('selftest OK')


if __name__ == '__main__':
    cmds = {'check': cmd_check, 'apply': cmd_apply, 'vuln': cmd_vuln, 'selftest': cmd_selftest}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        raise SystemExit(__doc__)
    cmds[sys.argv[1]](*sys.argv[2:])
