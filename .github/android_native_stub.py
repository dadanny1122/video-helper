#!/usr/bin/env python3
"""桌面 Firefox 測試用的「假 App」（Native Messaging host，P2-3）
Firefox 每次 sendNativeMessage 會開一個這個程式、送一則、等一則回覆；
connectNative 會開一個一直連著的（長連線）。收到的都記在 $VH_STUB_DIR/in.jsonl，
測試寫進 $VH_STUB_DIR/cmd.jsonl 的訊息，由長連線那個程式送給擴充（扮演 App 問腳本選單、點選單）。
"""
import json
import os
import struct
import sys
import threading
import time

D = os.environ.get('VH_STUB_DIR') or '/tmp/vh-stub'
os.makedirs(D, exist_ok=True)
lock = threading.Lock()


def log(kind, m):
    with open(os.path.join(D, 'in.jsonl'), 'a', encoding='utf-8') as f:
        f.write(json.dumps({'kind': kind, 'pid': os.getpid(), 't': time.time(), 'm': m}, ensure_ascii=False) + '\n')


def read():
    h = sys.stdin.buffer.read(4)
    if len(h) < 4:
        return None
    n = struct.unpack('=I', h)[0]
    return json.loads(sys.stdin.buffer.read(n))


def send(o):
    b = json.dumps(o).encode()
    with lock:
        sys.stdout.buffer.write(struct.pack('=I', len(b)) + b)
        sys.stdout.buffer.flush()


def pump():
    path, pos = os.path.join(D, 'cmd.jsonl'), 0
    while True:
        try:
            with open(path, encoding='utf-8') as f:
                f.seek(pos)
                data = f.read()
                pos = f.tell()
            for line in data.splitlines():
                if line.strip():
                    send(json.loads(line))
        except FileNotFoundError:
            pass
        time.sleep(0.2)


started = False
while True:
    m = read()
    if m is None:
        break
    if isinstance(m, dict) and m.get('action'):
        log('msg', m)
        send({'ok': True})
    else:
        log('port', m)
        if not started:
            started = True
            threading.Thread(target=pump, daemon=True).start()
