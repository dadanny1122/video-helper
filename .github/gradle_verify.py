#!/usr/bin/env python3
"""P6-2b：Android 打包用到的每一個套件都核對 SHA-256（說明：docs/infra/12-Gradle相依核對.md）。
清單是 android/gradle/verification-metadata.xml：這個檔在，Gradle 就會自己核對，對不上就停止打包。
這支不做核對，只管清單本身：

  check                 清單在不在、有沒有被改成比較鬆的設定、跟現在的 GeckoView 版本和 deps.lock.json 對不對得上
  blank                 把清單清成只剩設定（重新產生之前用）
  compare <甲> <乙>      甲＝repo 裡的，乙＝剛剛重新下載算出來的；少了或不一樣就失敗，多出來的只提醒
  selftest              不連網的自我測試

每週的 GeckoView 更新由 android_update.py 呼叫 bump()，只換 GeckoView 那幾筆，其他一個字都不動。
"""
import contextlib
import glob
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REL = 'android/gradle/verification-metadata.xml'
FILE = os.path.join(ROOT, *REL.split('/'))
MAVEN = 'https://maven.mozilla.org/maven2'
GECKO = 'org.mozilla.geckoview'
NEED = ('geckoview-arm64-v8a', 'geckoview-x86_64')       # 手機用、模擬器測試用
NS = 'https://schema.gradle.org/dependency-verification'
SHA = re.compile(r'[0-9a-f]{64}')
BLANK = f'''<?xml version="1.0" encoding="UTF-8"?>
<verification-metadata xmlns="{NS}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="{NS} {NS}/dependency-verification-1.4.xsd">
   <configuration>
      <verify-metadata>true</verify-metadata>
      <verify-signatures>false</verify-signatures>
   </configuration>
   <components>
   </components>
</verification-metadata>
'''


def fail(msg):
    print(f'::error title=Gradle 核對檔::{msg}')
    raise SystemExit(1)


def notice(msg):
    print(f'::notice title=Gradle 核對檔::{msg}', flush=True)


def read(path):
    if not os.path.exists(path):
        fail(f'找不到 {os.path.basename(path)}：沒有這個檔，Gradle 就完全不核對')
    with open(path, encoding='utf-8') as f:
        return f.read()


def parse(text):
    """→ (設定有哪些問題, {(group, name, version, 檔名): {sha256…}})"""
    root, bad, out = ET.fromstring(text), [], {}
    q = '{%s}' % NS
    conf = root.find(q + 'configuration')
    vals = {} if conf is None else {x.tag.replace(q, ''): (x.text or '').strip() for x in conf}
    if vals.get('verify-metadata') != 'true':
        bad.append('verify-metadata 不是 true（.pom、.module 就不核對了）')
    for k in vals:
        if k not in ('verify-metadata', 'verify-signatures'):
            bad.append(f'設定多了 {k}（例如 trusted-artifacts 會讓一部分套件不核對）')
    for c in root.iter(q + 'component'):
        for a in c.iter(q + 'artifact'):
            key = (c.get('group'), c.get('name'), c.get('version'), a.get('name'))
            sums = {x.get('value') for x in a.iter() if x.tag in (q + 'sha256', q + 'also-trust')}
            if key in out or not sums or not all(SHA.fullmatch(s or '') for s in sums):
                bad.append(f'{key[3]} 的 SHA-256 寫法不對或重複')
            if len(sums) > 1:
                bad.append(f'{key[3]} 有 {len(sums)} 個 SHA-256（只能有一個；重新產生時舊的沒清掉就會這樣）')
            out[key] = sums
    return bad, out


def problems(text, gecko, locked, props):
    bad, have = parse(text)
    if not have:
        bad.append('清單是空的')
    for n in NEED:
        got = [k for k in have if k[:3] == (GECKO, n, gecko)]
        kinds = {k[3].rsplit('.', 1)[-1] for k in got}
        if 'aar' not in kinds or not kinds & {'module', 'pom'}:         # 有 .module 時 Gradle 不讀 .pom，所以清單裡只會有一種
            bad.append(f'沒有 {n} {gecko}（gradle.properties 現在用的版本）')
    for f in locked:
        if [v for k, v in have.items() if k[3] == f['file']] != [{f['sha256']}]:
            bad.append(f"{f['file']} 跟 android/deps.lock.json 對不起來")
    if re.search(r'^\s*(systemProp\.)?org\.gradle\.dependency\.verification', props, re.M):
        bad.append('gradle.properties 改了 org.gradle.dependency.verification（會關掉核對）')
    return bad


def switched_off(texts):
    """workflow 裡把核對關掉的寫法"""
    return [n for n, t in texts if re.search(r'--dependency-verification|(?<!\w)-F[ =]?(?:off|lenient)\b|org\.gradle\.dependency\.verification', t)]


def cmd_check():
    with open(os.path.join(ROOT, 'android/gradle.properties'), encoding='utf-8') as f:
        props = f.read()
    with open(os.path.join(ROOT, 'android/deps.lock.json'), encoding='utf-8') as f:
        locked = json.load(f)['files']
    text = read(FILE)
    bad = problems(text, re.search(r'^geckoviewVersion=(\S+)', props, re.M).group(1), locked, props)
    wf = []
    for p in glob.glob(os.path.join(ROOT, '.github/workflows/*.yml')):
        with open(p, encoding='utf-8') as f:
            wf.append((os.path.basename(p), f.read()))
    bad += [f'{n} 關掉了 Gradle 的核對' for n in switched_off(wf)]
    for x in bad:
        print(f'::error title=Gradle 核對檔::{x}')
    if bad:
        raise SystemExit(1)
    notice(f'{len(parse(text)[1])} 個檔案都有 SHA-256，設定沒有放鬆')


def cmd_blank():
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE, 'w', encoding='utf-8', newline='\n') as f:
        f.write(BLANK)


def diff(old, new):
    """→ (缺的, 不一樣的, 多出來的)"""
    return (sorted(new.keys() - old.keys()), sorted(k for k in new.keys() & old.keys() if new[k] != old[k]), sorted(old.keys() - new.keys()))


def cmd_compare(a, b):
    (_, old), (bad, new) = parse(read(a)), parse(read(b))
    if bad or not new:
        fail('重新產生的清單有問題：' + '；'.join(bad[:3] or ['是空的']))
    lost, changed, extra = diff(old, new)
    for t, ks in (('缺少', lost), ('SHA-256 不一樣', changed)):
        for k in ks:
            print(f"::error title=Gradle 核對檔::{t}：{':'.join(k[:3])} {k[3]}" if ks.index(k) < 5 else f"{t}：{':'.join(k[:3])} {k[3]}")
    if extra:
        print(f"::warning title=Gradle 核對檔::有 {len(extra)} 筆現在用不到了，可以換成重新產生的檔：" + '、'.join(k[3] for k in extra[:5]))
    if changed:
        print('::error title=Gradle 核對檔::⚠ 同一個版本的檔案內容變了。先不要更新清單，查清楚是不是套件被換掉')
    if lost or changed:
        fail(f'重新下載 {len(new)} 個檔案：缺 {len(lost)}、不一樣 {len(changed)}。只有缺的話，下載這次的 artifact「gradle-verification-metadata」放進 {REL}')
    notice(f'重新下載 {len(new)} 個檔案，SHA-256 全部跟清單一樣')


def fetch(url, tries=3):
    """→ (sha256, 開頭 1 MB 的內容)。AAR 有好幾十 MB，邊下載邊算"""
    for i in range(tries):
        try:
            h, head = hashlib.sha256(), b''
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'VideoHelper-CI'}), timeout=60) as r:
                size = int(r.headers.get('Content-Length') or -1)
                n = 0
                while chunk := r.read(1 << 20):
                    h.update(chunk)
                    n += len(chunk)
                    head = head or chunk
            if size >= 0 and n != size:
                raise ConnectionError(f'只收到 {n}／{size}')
            return h.hexdigest(), head
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if i == tries - 1 or getattr(e, 'code', 0) == 404:
                raise
            time.sleep(5 * (i + 1))


def pom_deps(pom):
    """GeckoView 自己要用的套件（group:name:version）"""
    m = '{http://maven.apache.org/POM/4.0.0}'
    ds = ET.fromstring(pom).find(m + 'dependencies')
    # 只留套件名會用到的字：這串會寫進 PR 說明
    return {':'.join(re.sub(r'[^\w.-]', '', d.findtext(m + t) or '') for t in ('groupId', 'artifactId', 'version')) for d in (ds if ds is not None else [])}


def bump(text, old, new, get=fetch):
    """GeckoView 換版本：只改那幾筆 → (新的清單, GeckoView 新增或換版本的相依套件)"""
    names, changed = [], set()

    def one(m):
        name = m.group('name')
        names.append(name)
        rows = []
        for f in re.findall(r'<artifact name="([^"]+)"', m.group(0)):
            to = f.replace(old, new)
            if to == f:
                fail(f'看不懂的檔名：{f}')
            base = f"{MAVEN}/{GECKO.replace('.', '/')}/{name}"
            sha = get(f'{base}/{new}/{to}')[0]
            rows.append(f'         <artifact name="{escape(to)}">\n            <sha256 value="{sha}" origin="{escape(MAVEN)}"/>\n         </artifact>\n')
        # 清單裡通常沒有 .pom（Gradle 讀的是 .module），所以另外讀；只拿來提醒，不寫進清單
        changed.update(pom_deps(get(f'{base}/{new}/{name}-{new}.pom')[1]) - pom_deps(get(f'{base}/{old}/{name}-{old}.pom')[1]))
        return f'<component group="{GECKO}" name="{name}" version="{new}">\n{"".join(rows)}      </component>'

    text = re.sub(rf'<component group="{re.escape(GECKO)}" name="(?P<name>[\w.-]+)" version="{re.escape(old)}">.*?</component>', one, text, flags=re.S)
    if sorted(names) != sorted(NEED):
        fail(f'清單裡的 GeckoView {old} 是 {names}，應該是 {list(NEED)}')
    parse(text)
    return text, sorted(changed)


def cmd_selftest():
    def stops(f, *a, **k):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                f(*a, **k)
        except SystemExit:
            return True
        return False
    old, new = '162.0.20261218144139', '163.0.20270101000000'
    sha = lambda b: hashlib.sha256(b).hexdigest()
    pom = lambda *d: ('<project xmlns="http://maven.apache.org/POM/4.0.0"><dependencies>' + ''.join(
        '<dependency><groupId>%s</groupId><artifactId>%s</artifactId><version>%s</version></dependency>' % tuple(x.split(':')) for x in d) + '</dependencies></project>').encode()

    def comp(g, n, v, files):
        return f'      <component group="{g}" name="{n}" version="{v}">\n' + ''.join(
            f'         <artifact name="{f}">\n            <sha256 value="{s}" origin="Generated by Gradle"/>\n         </artifact>\n' for f, s in files) + '      </component>\n'
    ok = sha(b'okhttp')
    body = comp('com.squareup.okhttp3', 'okhttp', '4.12.0', [('okhttp-4.12.0.jar', ok)]) + ''.join(
        comp(GECKO, n, old, [(f'{n}-{old}.{e}', sha((n + e).encode())) for e in ('aar', 'module')]) for n in NEED)      # 跟真的清單一樣：沒有 .pom
    good = BLANK.replace('   </components>', body + '   </components>')
    lock, props = [{'file': 'okhttp-4.12.0.jar', 'sha256': ok}], f'geckoviewVersion={old}\n'
    P = lambda t=good, g=old, l=lock, p=props: problems(t, g, l, p)
    assert P() == [], P()
    assert parse(BLANK) == ([], {}) and P(BLANK)
    assert P(good.replace('.module"', '.pom"')) == [] and P(good.replace('.module"', '.txt"')) and P(good.replace('.aar"', '.txt"'))
    assert P(g=new) and P(l=[{'file': 'okhttp-4.12.0.jar', 'sha256': sha(b'x')}])
    assert P(good.replace('<verify-metadata>true', '<verify-metadata>false'))
    assert P(good.replace('</configuration>', '<trusted-artifacts><trust group="com"/></trusted-artifacts></configuration>'))
    assert P(good.replace(ok, 'abc')) and P(p=props + 'org.gradle.dependency.verification=off\n') and P(p='systemProp.org.gradle.dependency.verification=lenient\n')
    assert P(good.replace(f'value="{ok}" origin="Generated by Gradle"/>', f'value="{ok}"><also-trust value="{sha(b"y")}"/></sha256>'))
    assert switched_off([('a', 'gradle -F off x'), ('b', 'gradle --dependency-verification=lenient'), ('c', 'curl -F "a=b" -Foo'), ('d', 'gradle build')]) == ['a', 'b']
    # 比較：一樣／少／被換／多
    a = parse(good)[1]
    k = next(iter(a))
    assert diff(a, a) == ([], [], []) and diff({x: a[x] for x in a if x != k}, a)[0] == [k] == diff({**a, k: {ok[::-1]}}, a)[1]
    assert diff({**a, ('g', 'n', '1', 'f'): {ok}}, a)[2] == [('g', 'n', '1', 'f')]
    assert pom_deps(pom('a:b:1\n`x`$(id)')) == {'a:b:1xid'} and pom_deps(b'<project/>') == set()
    # 換 GeckoView：只動那兩個，其他原封不動
    seen = []

    def get(url):
        seen.append(url)
        extra = ('org.x:y:2',) if new in url else ()
        b = pom('org.x:keep:1', *(extra or ('org.x:y:1',))) if url.endswith('.pom') else url.encode()
        return sha(b), b
    t, dep = bump(good, old, new, get)
    assert dep == ['org.x:y:2'] and old not in t and P(t, new, lock, props) == [] and len(parse(t)[1]) == len(a)
    assert '.pom"' not in t and t.count(ok) == 1 and good.split('<component group="org.mozilla')[0] == t.split('<component group="org.mozilla')[0]
    assert all(u.startswith(MAVEN + '/org/mozilla/geckoview/geckoview-') for u in seen)
    assert bump(good, old, new, lambda u: (sha(b''), pom('org.x:keep:1')))[1] == []
    assert stops(bump, BLANK, old, new, get) and stops(bump, good, '1.0.20200101000000', new, get)
    assert stops(bump, good.replace('geckoview-x86_64', 'geckoview-other'), old, new, get)
    print('selftest OK')


if __name__ == '__main__':
    cmds = {'check': cmd_check, 'blank': cmd_blank, 'compare': cmd_compare, 'selftest': cmd_selftest}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        raise SystemExit(__doc__)
    cmds[sys.argv[1]](*sys.argv[2:])
