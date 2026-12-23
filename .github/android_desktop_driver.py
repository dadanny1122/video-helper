#!/usr/bin/env python3
"""桌面 Firefox 測試共用的小工具（.github/android_ext_desktop.py 用）：直接用 HTTP 跟 geckodriver 說話（WebDriver 協定），
不用任何第三方套件；另外做一個「別的擴充」給共存測試。
P5-1 從 android_spike_desktop.py（P2-1 驗證，已拿掉）留下來的部分；驗證結果在 docs/mobile/05-P2-1技術驗證結果.md。
"""
import base64
import io
import json
import socket
import urllib.request
import zipfile


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class WebDriver:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'
        self.sid = None

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b'{}').get('value')

    def start(self):
        caps = {'capabilities': {'alwaysMatch': {'browserName': 'firefox', 'moz:firefoxOptions': {'args': ['-headless']}}}}
        v = self.call('POST', '/session', caps)
        self.sid = v['sessionId']
        return v.get('capabilities', {})

    def install(self, xpi_bytes):
        return self.call('POST', f'/session/{self.sid}/moz/addon/install',
                         {'addon': base64.b64encode(xpi_bytes).decode(), 'temporary': True})

    def go(self, url):
        self.call('POST', f'/session/{self.sid}/url', {'url': url})

    def js(self, script):
        return self.call('POST', f'/session/{self.sid}/execute/sync', {'script': script, 'args': []})

    def quit(self):
        try:
            self.call('DELETE', f'/session/{self.sid}')
        except Exception:
            pass


OTHER_ID = 'vh-other@test'


def other_xpi():
    """另一個也在 Pornhub 網頁世界跑程式的擴充：不帶密語去叫同名的握手函式，再留一個自己的。
    P2-3 實機就是這種擴充讓真正的相容層握不到手，之後握手才改成要帶密語。"""
    manifest = {
        'manifest_version': 2, 'name': 'VH other extension (test)', 'version': '0.0.1',
        'browser_specific_settings': {'gecko': {'id': OTHER_ID}},
        'permissions': ['*://*.pornhub.com/*'],
        'content_scripts': [{'matches': ['*://*.pornhub.com/*'], 'js': ['main.js'], 'world': 'MAIN',
                             'run_at': 'document_start', 'all_frames': True}],
    }
    js = """'use strict';
try { if (typeof window.__videoHelperHs === 'function') window.__videoHelperHs(function () {}); } catch (e) {}
window.__vhHs = function () { return null; };
"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json', json.dumps(manifest))
        z.writestr('main.js', js)
    return buf.getvalue()
