#!/usr/bin/env python3
"""P6-1（docs/infra/07-打包流程加固.md）：workflow 的安全規則，PR 改了 .github 就檢查。

  R1  拿得到寫入權限或簽章身分的工作，不能安裝第三方套件（pip、npm、npx…），也不能打包
  R2  pip 一定要 --require-hashes；npm 只能 npm ci --ignore-scripts；不能用 npx
  R3  拿得到寫入權限的工作只能用 GitHub 官方的 actions/*（例外寫在 ALLOW_ACTIONS）
  R4  發布用的 workflow（RELEASE）不能用快取：快取大家共用，別的工作能放東西進去
  R5  每個 workflow 都要寫 permissions，不能用 write-all
  R6  一律不准 pull_request_target
  R7  Windows 的步驟用 pwsh（沒寫 shell 就是它）連跑好幾個指令時，只看得到最後一個的成敗，前面失敗照樣綠燈
      → 寫 shell: bash，或下一行檢查 $LASTEXITCODE（2026-12-24 發現有測試因此假綠燈了一個多月）

用法：python3 .github/workflow_rules.py [資料夾]
      python3 .github/workflow_rules.py --selftest
"""
import glob
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RELEASE = ('build.yml', 'android-release.yml')
# 發布 Android 用的，版本用 commit SHA 鎖住；之後做「發布後鎖定」時換成 gh 指令
ALLOW_ACTIONS = {('android-release.yml', 'softprops/action-gh-release')}
INSTALL = re.compile(r'\b(?:pip3?|pipx|uv|npm|npx|yarn|pnpm|gem|cargo|go)\s+(?:-\S+\s+)*(?:install|i|ci|add|get|download|exec|run|pip)\b|\bnpx\s|\bpyinstaller\s|\bgradlew?\s')
PIP = re.compile(r'\bpip3?\s+(?:-\S+\s+)*(?:install|download)\b[^\n;|&]*')
# 會回傳成敗代碼的外部程式（PowerShell 自己的指令出錯會直接停，不算）
NATIVE = re.compile(r'^(?:&\s*)?(?:python3?|pip3?|node|npm|npx|git|gh|pyinstaller|ruff|pytest|curl|\./\S+|\S+\.exe)\b')
NPM = re.compile(r'\bnpm\s+(?:-\S+\s+)*(?:install|i|ci|add|exec)\b[^\n;|&]*')


def steps_text(run):
    """拿掉註解和行尾的反斜線，指令才會完整"""
    return re.sub(r'\\\n\s*', ' ', '\n'.join(x for x in run.splitlines() if not x.lstrip().startswith('#')))


def hidden_failures(run):
    """pwsh 裡，後面還有別的指令、又沒檢查 $LASTEXITCODE 的外部程式"""
    lines = [x.strip() for x in run.replace('`\n', ' ').splitlines() if x.strip()]
    return [a for a, b in zip(lines, lines[1:]) if NATIVE.match(a) and 'LASTEXITCODE' not in a + b]


def writes(perm):
    if isinstance(perm, str):
        return ['write-all'] if perm == 'write-all' else []
    return sorted(k for k, v in (perm or {}).items() if v == 'write')


def check(name, wf):
    bad = []
    on = wf.get('on', wf.get(True)) or {}          # YAML 1.1 把 on 讀成 True
    events = [on] if isinstance(on, str) else list(on)
    if 'pull_request_target' in events:
        bad.append(f'{name}：R6 用了 pull_request_target')
    if 'permissions' not in wf:
        bad.append(f'{name}：R5 沒有寫 permissions')
    for job, b in (wf.get('jobs') or {}).items():
        where = f'{name}／{job}'
        w = writes(b.get('permissions', wf.get('permissions')))
        if 'write-all' in w:
            bad.append(f'{where}：R5 write-all')
        windows = 'windows' in str(b.get('runs-on', '')) + str(b.get('strategy', ''))
        shell = next((x['run']['shell'] for x in (b.get('defaults') or {}, wf.get('defaults') or {}) if (x.get('run') or {}).get('shell')), None)
        for s in b.get('steps') or []:
            uses, run = s.get('uses', '').split('@')[0], steps_text(s.get('run') or '')
            if w and uses and not uses.startswith(('actions/', './')) and (name, uses) not in ALLOW_ACTIONS:
                bad.append(f'{where}：R3 有寫入權限（{"、".join(w)}）卻用了第三方 action {uses}')
            if re.match(r'pwsh|powershell', s.get('shell') or shell or ('pwsh' if windows else 'bash')):
                for cmd in hidden_failures(run):
                    bad.append(f'{where}：R7 pwsh 會蓋掉這行的失敗，改用 shell: bash：{cmd[:80]}')
            if w and INSTALL.search(run):
                bad.append(f'{where}：R1 有寫入權限（{"、".join(w)}）卻安裝套件或打包：{INSTALL.search(run).group(0).strip()}')
            for cmd in PIP.findall(run):
                if '--require-hashes' not in cmd:
                    bad.append(f'{where}：R2 pip 沒有核對指紋：{cmd.strip()[:80]}')
            for cmd in NPM.findall(run):
                if not re.search(r'\bnpm\s+(?:-\S+\s+)*ci\b', cmd) or '--ignore-scripts' not in cmd:
                    bad.append(f'{where}：R2 npm 要用 npm ci --ignore-scripts：{cmd.strip()[:80]}')
            if re.search(r'\bnpx\s', run):
                bad.append(f'{where}：R2 不要用 npx（會自己上網抓套件）')
            if name in RELEASE:
                cached = str((s.get('with') or {}).get('cache', ''))
                if uses == 'actions/cache' or cached or (uses.startswith('gradle/') and (s.get('with') or {}).get('cache-disabled') is not True):
                    bad.append(f'{where}：R4 發布流程不能用快取（{uses}）')
    return bad


def selftest():
    def one(perm='read', name='x.yml', top=True, on='push', **step):
        wf = {'on': {on: None}, 'jobs': {'j': {'permissions': {'contents': perm}, 'steps': [step]}}}
        if top:
            wf['permissions'] = {}
        return [re.search(r'R\d', x).group(0) for x in check(name, wf)]
    ok = 'pip install --require-hashes -r a.txt'
    assert one(run=ok) == [] and one('write', run=ok) == ['R1']
    assert one('write', run='python3 -I .github/x.py\ngit push') == []
    assert one(run='pip install -q playwright') == ['R2'] and one(run='python -m pip install \\\n  -q foo') == ['R2']
    assert one(run='# pip install foo') == [] and one(run='pip install \\\n --require-hashes -r a.txt') == []
    assert one(run=ok + ' && pip install b') == ['R2']
    assert one(run='npm ci --prefix .github --ignore-scripts') == [] and one(run='npm ci') == ['R2'] and one(run='npm install --no-save a@1') == ['R2']
    assert one(run='npx playwright install') == ['R2'] and one('write', run='npx a') == ['R1', 'R2']
    assert one('write', run='pyinstaller --onefile a.py') == ['R1'] and one(run='pyinstaller --onefile a.py') == []
    assert one('write', run='gradle --no-daemon build') == ['R1'] and one('write', run='git add android/gradle.properties x') == []
    assert one('write', uses='evil/act@1') == ['R3'] and one('write', uses='actions/checkout@1') == [] and one(uses='evil/act@1') == []
    assert one('write', name='android-release.yml', uses='softprops/action-gh-release@1') == []
    assert one(name='build.yml', uses='actions/cache@1') == ['R4'] and one(uses='actions/cache@1') == []
    assert one(name='build.yml', uses='gradle/actions/setup-gradle@1') == ['R4']
    assert one(name='build.yml', uses='gradle/actions/setup-gradle@1', **{'with': {'cache-disabled': True}}) == []
    assert one(name='build.yml', uses='actions/setup-python@1', **{'with': {'cache': 'pip'}}) == ['R4']
    assert one(top=False, run='true') == ['R5'] and one(on='pull_request_target', run='true') == ['R6']
    assert [re.search(r'R\d', x).group(0) for x in check('x', {'on': 'push', 'permissions': 'write-all', 'jobs': {'j': {'steps': [{'run': ok}]}}})] == ['R5', 'R1']
    # R7：pwsh 連跑兩個，第一個失敗看不到
    def win(run, on='windows-latest', **step):
        return [re.search(r'R\d', x).group(0) for x in check('x', {'on': 'push', 'permissions': {}, 'jobs': {'j': {'runs-on': on, 'steps': [{'run': run, **step}]}}})]
    two = 'python a.py\npython b.py\n'
    assert win(two) == ['R7'] and win(two, shell='pwsh') == ['R7'] and win(two, shell='bash') == [] and win(two, on='ubuntu-24.04') == []
    assert win(two, on='ubuntu-24.04', shell='pwsh') == ['R7'] and win('python a.py') == [] and win('$x = 1\npython a.py') == []
    assert win('python a.py\nif ($LASTEXITCODE -ne 0) { exit 1 }\nWrite-Output ok') == [] and win('./a.exe | Tee-Object x\nWrite-Output ok') == ['R7']
    # 上層的權限會傳給沒寫 permissions 的工作
    assert len(check('x', {True: 'push', 'permissions': {'contents': 'write'}, 'jobs': {'j': {'steps': [{'run': ok}]}}})) == 1
    print('selftest OK')


def main():
    if sys.argv[1:] == ['--selftest']:
        return selftest()
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'workflows')
    files = sorted(glob.glob(os.path.join(d, '*.yml')) + glob.glob(os.path.join(d, '*.yaml')))
    bad = []
    for p in files:
        with open(p, encoding='utf-8') as f:
            bad += check(os.path.basename(p), yaml.safe_load(f))
    for x in bad:
        print(f'::error title=workflow 規則::{x}')
    if bad or not files:
        raise SystemExit(1)
    print(f'::notice title=workflow 規則::{len(files)} 個 workflow 都符合 R1～R7')


if __name__ == '__main__':
    main()
