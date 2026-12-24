#!/usr/bin/env python3
"""EXE 的「內容 → 詳細資料」：產品名稱、版本（簽章申請要求每版都要有，而且跟程式的 VERSION 一致）。
用法：python -I .github/exe_version.py 1.54.1 version_info.txt    → 給 pyinstaller --version-file
      python -I .github/exe_version.py --check 1.54.1 VideoHelper.exe → 打包後核對（要 pefile，requirements.txt 有）
"""
import re
import sys

NAME = 'Video Helper'


def make(v):
    if not re.fullmatch(r'\d+\.\d+\.\d+', v):
        raise SystemExit(f'::error title=EXE 版本資訊::版本格式不對：{v!r}')
    n = tuple(int(x) for x in v.split('.')) + (0,)
    s = {'CompanyName': 'dadanny1122 (open source)', 'FileDescription': 'Video Helper - video download manager', 'FileVersion': v,
         'InternalName': 'VideoHelper', 'LegalCopyright': 'Copyright (c) 2026 dadanny1122. MIT License', 'OriginalFilename': 'VideoHelper.exe',
         'ProductName': NAME, 'ProductVersion': v}
    rows = ', '.join(f'StringStruct({k!r}, {x!r})' for k, x in s.items())
    return (f'VSVersionInfo(ffi=FixedFileInfo(filevers={n}, prodvers={n}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n'
            f"  kids=[StringFileInfo([StringTable('040904B0', [{rows}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n")


def check(v, exe):
    import pefile
    pe = pefile.PE(exe, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
    got = {k.decode(): x.decode() for g in getattr(pe, 'FileInfo', []) for i in g if i.Key == b'StringFileInfo' for t in i.StringTable for k, x in t.entries.items()}
    bad = {k: got.get(k) for k, want in (('ProductName', NAME), ('ProductVersion', v), ('FileVersion', v)) if got.get(k) != want}
    if bad:
        raise SystemExit(f'::error title=EXE 版本資訊::不對：{bad}')
    print(f'::notice title=EXE 版本資訊::{got["ProductName"]} {got["ProductVersion"]}')


if __name__ == '__main__':
    for st in (sys.stdout, sys.stderr):                # python -I 會忽略 PYTHONIOENCODING；Windows 預設 cp1252 印不出中文
        st.reconfigure(encoding='utf-8')
    if sys.argv[1] == '--check':
        check(sys.argv[2], sys.argv[3])
    else:
        with open(sys.argv[2], 'w', encoding='utf-8') as f:
            f.write(make(sys.argv[1]))
