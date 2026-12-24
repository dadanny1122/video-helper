#!/usr/bin/env python3
"""從 requirements.txt 挑出幾個套件（連同版本和指紋），測試就能用跟電腦版一模一樣的版本，又不用裝 Windows 專用的套件。
用法：python3 -I .github/ci/pick.py yt-dlp truststore > /tmp/r.txt && pip install --require-hashes --no-deps -r /tmp/r.txt
      python3 -I .github/ci/pick.py --selftest
要自己把相依套件也寫進來（--no-deps 不會自動裝）；少了哪個，測試會直接 import 失敗。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BLOCK = re.compile(r'^([A-Za-z0-9_.-]+)==\S+ \\\n(?:    --hash=sha256:[0-9a-f]{64}(?: \\)?\n)+', re.M)


def norm(n):
    return re.sub(r'[-_.]+', '-', n).lower()


def pick(text, names):
    have = {norm(m.group(1)): m.group(0) for m in BLOCK.finditer(text)}
    miss = [n for n in names if norm(n) not in have]
    if miss or not names:
        raise SystemExit(f'::error::requirements.txt 沒有這些套件（或沒有指紋）：{miss or "沒有指定名稱"}')
    return ''.join(have[norm(n)] for n in names)


def selftest():
    h = '    --hash=sha256:' + 'a' * 64
    t = f'# x\nFoo_Bar==1.0 \\\n{h} \\\n{h}\n    # via y\nbaz==2 \\\n{h}\nnohash==3\n'
    assert pick(t, ['foo-bar']) == f'Foo_Bar==1.0 \\\n{h} \\\n{h}\n'
    assert pick(t, ['baz', 'foo.bar']).startswith('baz==2')
    for bad in (['nohash'], ['zzz'], []):
        try:
            pick(t, bad)
        except SystemExit:
            continue
        raise AssertionError(bad)
    print('selftest OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        with open(os.path.join(ROOT, 'requirements.txt'), encoding='utf-8') as f:
            sys.stdout.write(pick(f.read(), sys.argv[1:]))
