'use strict';
// V-C：background 是唯一能叫原生的地方（docs/mobile/01 §7）
const APP = 'videohelper';
// 原生回 JSON 文字；超過 5 秒沒回應也算失敗（Pixel 實測：送給不存在的 nativeApp 會一直沒回應）
const withTimeout = p => Promise.race([p, new Promise(r => setTimeout(() => r({ ok: false, error: '5 秒沒回應（視為拒絕）' }), 5000))]);
const parse = r => { if (typeof r === 'string') { try { return JSON.parse(r); } catch (e) { return { ok: false, error: 'bad reply' }; } } return r; };
const nativeTo = (app, msg) => withTimeout(browser.runtime.sendNativeMessage(app, msg).then(parse, e => ({ ok: false, error: String(e) })));
const native = msg => nativeTo(APP, msg);

browser.runtime.onMessage.addListener(async (m, sender) => {
  // 只收自己的內容腳本（同一個擴充、來自分頁）
  if (sender.id !== browser.runtime.id || !sender.tab) return { ok: false, error: 'sender' };
  if (m && m.type === 'download' && m.trusted === true && typeof m.url === 'string') {
    return native({ action: 'download.start', url: m.url, trusted: true });
  }
  if (m && m.type === 'selftest') {
    // 防線第二層：就算有壞東西送到原生，原生也要拒絕。這些「應該全部被拒」，只有 ping 應該過
    const cases = [
      ['ping', { action: 'ping' }, true],
      ['不在白名單的動作', { action: 'fs.read', path: '/sdcard' }, false],
      ['http 網址', { action: 'download.start', url: 'http://dadanny1122.github.io/x', trusted: true }, false],
      ['白名單外的網域', { action: 'download.start', url: 'https://evil.example/x.mp4', trusted: true }, false],
      ['不是使用者點擊', { action: 'download.start', url: 'https://dadanny1122.github.io/video-helper/android/probe.txt', trusted: false }, false],
      ['不是物件', 'download.start', false],
      // P2-5b：download.start 已移除；download.request 只給 video-helper@app，探針叫不到（每個擴充各自的白名單）
      ['探針不能叫 download.request', { action: 'download.request', id: '0'.repeat(32), tabId: 1, frameId: 0, pageUrl: 'https://www.pornhub.com/x', url: 'https://ev.phncdn.com/x.mp4', name: 'x', ts: Date.now() }, false],
    ];
    const out = [];
    for (const [name, msg, expect] of cases) {
      const r = await native(msg);
      out.push({ name, expect, got: !!(r && r.ok), pass: !!(r && r.ok) === expect, error: r && r.error });
    }
    // 換錯的 nativeApp 名稱
    const wrong = await nativeTo('other-app', { action: 'ping' });
    out.push({ name: '錯的 nativeApp', expect: false, got: !!(wrong && wrong.ok), pass: !(wrong && wrong.ok), error: wrong && wrong.error });
    return { ok: true, cases: out };
  }
  return { ok: false, error: 'unknown' };
});
