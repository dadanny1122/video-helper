#!/usr/bin/env python3
"""用 Tamarin 跑 security/vhlink.spthy：完整版每一條都要通過，拿掉任一道保護要找到指定的攻擊。

只在 Linux x86_64 跑（CI）。工具的版本和 SHA-256 寫死在下面，指紋不對就停。
用法：python3 -I .github/proof_check.py [模型檔]
"""
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

TOOLS = {
    "tamarin": ("https://github.com/tamarin-prover/tamarin-prover/releases/download/1.12.0/"
                "tamarin-prover-1.12.0-linux64-ubuntu.tar.gz",
                "201be06f469e47cff554df6ca93db8366fc2c69d70c61fcbd1370a1074b469c6"),
    "maude": ("https://github.com/maude-lang/Maude/releases/download/Maude3.5.1/Maude-3.5.1-linux-x86_64.zip",
              "72ed1ca87e3b3d0dfc6ee1436baf154bf04c45ff97d521bec040c5e8dfc8f92c"),
}

LEMMAS = ("model_works", "pc_pairs_only_my_phone", "phone_trusts_only_my_pc", "pc_obeys_only_my_phone",
          "no_command_runs_twice")
# 每個版本「應該找到攻擊」的那幾條，其餘都要通過（跟模型檔頭的表格一樣）
ATTACKS = {
    None: (),
    "NOCOMMIT": ("pc_pairs_only_my_phone", "phone_trusts_only_my_pc", "pc_obeys_only_my_phone"),
    "NOBIND": ("phone_trusts_only_my_pc",),
    "NOCONFIRM": ("phone_trusts_only_my_pc",),
    "NONONCE": ("no_command_runs_twice",),
}
LINE = re.compile(r"^\s*(\w+) \((?:all-traces|exists-trace)\): (verified|falsified|analysis incomplete)", re.M)


def fetch(name, dest):
    url, sha = TOOLS[name]
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        sys.exit(f"::error title=形式化證明::{name} 的 SHA-256 不對：{got}")
    if url.endswith(".zip"):
        zipfile.ZipFile(io.BytesIO(data)).extractall(dest)
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            t.extractall(dest, filter="data")
    want = "tamarin-prover" if name == "tamarin" else "maude"
    for root, _, files in os.walk(dest):
        if want in files:
            path = os.path.join(root, want)
            os.chmod(path, 0o755)
            return path
    sys.exit(f"::error title=形式化證明::{name} 壓縮檔裡找不到 {want}")


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else "security/vhlink.spthy"
    bad = []
    with tempfile.TemporaryDirectory() as tmp:
        tamarin = fetch("tamarin", os.path.join(tmp, "tamarin"))
        maude = fetch("maude", os.path.join(tmp, "maude"))
        for flag, attacks in ATTACKS.items():
            name = flag or "完整版"
            cmd = [tamarin, f"--with-maude={maude}", "--prove", model] + ([f"-D={flag}"] if flag else [])
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                               env={**os.environ, "LC_ALL": "C.UTF-8"})
            got = dict(LINE.findall(p.stdout))
            expect = {x: "falsified" if x in attacks else "verified" for x in LEMMAS}
            print(f"{name}: " + ", ".join(f"{x}={got.get(x, '沒有結果')}" for x in LEMMAS))
            if p.returncode or got != expect:
                wrong = {x: got.get(x) for x in set(got) | set(expect) if got.get(x) != expect.get(x)}
                bad.append(f"{name}：結束碼 {p.returncode}，不符 {wrong}")
                print((p.stdout + p.stderr)[-3000:])
    for b in bad:
        print(f"::error title=形式化證明::{b}")
    if not bad:
        print("::notice title=形式化證明::完整版 5 條通過；4 個反證都找到指定的攻擊")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
