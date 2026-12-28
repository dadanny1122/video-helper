#!/usr/bin/env python3
"""電腦版的發布說明：從 CHANGELOG.md 拿這一版的內容，加上檔案指紋（build.yml 打包完之後跑）。
用法：python -I .github/release_notes.py <版本> <EXE> <輸出>
      python -I .github/release_notes.py --selftest
標題後面可以接文字（## v1.54.2 修好某某問題）。找不到或是空的就失敗，不發布空白說明。
"""
import hashlib
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def section(text, v):
    m = re.search(r'^## v' + re.escape(v) + r'(?![\d.])[^\n]*\n(.*?)(?=^## |\Z)', text, re.S | re.M)
    if not m or not m.group(1).strip():
        raise SystemExit(f'::error title=發布說明::CHANGELOG.md 沒有 v{v} 的內容')
    return m.group(1).strip()


def body(text, v, sha):
    return (section(text, v) + '\n\n下載 VideoHelper.exe 雙擊即可使用。'
            f'\n\n🔒 檔案指紋（SHA-256）：`{sha}`'
            '\n確認沒被換掉（任選一種）：① `certutil -hashfile VideoHelper.exe SHA256` 結果一模一樣；'
            '② 驗 GitHub 簽章（最可靠）：`gh attestation verify VideoHelper.exe -R dadanny1122/video-helper --signer-workflow dadanny1122/video-helper/.github/workflows/build.yml --source-ref refs/heads/main --deny-self-hosted-runners`'
            '\n附件：`sbom.cdx.json`＝用了哪些套件和版本、`audit.md`＝漏洞掃描結果、`VideoHelper.exe.intoto.jsonl`＝簽章證明\n')


def selftest():
    t = '# 標題\n\n## v1.2.0 後面有字\n- 甲\n\n## v1.2\n- 乙\n\n## v1.1.0\n\n## v1.0.0\n- 丙\n'
    assert section(t, '1.2.0') == '- 甲' and section(t, '1.2') == '- 乙' and section(t, '1.0.0') == '- 丙'
    for bad in ('1.1.0', '9.9.9'):
        try:
            section(t, bad)
        except SystemExit:
            continue
        raise AssertionError(bad)
    assert 'abc' in body(t, '1.2', 'abc')
    print('selftest OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        selftest()
    else:
        ver, exe, out = sys.argv[1:]
        with open(exe, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(ROOT, 'CHANGELOG.md'), encoding='utf-8') as f:
            notes = body(f.read(), ver, digest)
        with open(out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(notes)
