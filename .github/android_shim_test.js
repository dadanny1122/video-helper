// Android WebView 對照組的 GM 相容層測試（docs/mobile/01 V-A）：
// 用 Playwright 模擬 WebView：先放一個假的 vhBridge（像 addWebMessageListener 注入的），
// 再用 App 一樣的方式包「相容層＋原版腳本」在文件一開始注入 → 檢查腳本核心功能能跑、網頁拿不到橋接
// 用法：node .github/android_shim_test.js video-helper.user.js
'use strict';
const fs = require('fs');
const { chromium, devices } = require('playwright');
const user = fs.readFileSync(process.argv[2] || 'video-helper.user.js', 'utf8');
const shim = fs.readFileSync('android/app/src/webview/assets/gm-shim.js', 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

const PAGE = `<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>t</title>
<script>var flashvars_1 = { video_title: 'test video', mediaDefinitions: [ { format: 'mp4', videoUrl: 'https://www.pornhub.com/video/get_media?s=x' } ] };
window.__pageSawBridge = typeof window.vhBridge;</script></head>
<body><div id="player"><video></video></div></body></html>`;

// 假的原生端：跟 Kotlin 一樣的白名單；xhr 回固定內容；download 記錄
const fakeNative = `(() => {
  window.confirm = () => true; window.alert = () => {};   // App 的 WebChromeClient 會顯示對話框；測試直接按確定
  const log = window.__native = [];
  const ALLOWED = ['set', 'menu', 'clip', 'xhr', 'download'];
  const bridge = { onmessage: null, postMessage(s) {
    const m = JSON.parse(s); const reply = o => setTimeout(() => bridge.onmessage && bridge.onmessage({ data: JSON.stringify(Object.assign({ id: m.id }, o)) }), 0);
    if (!ALLOWED.includes(m.action)) { log.push(['reject', m.action]); return reply({ ok: false, error: 'not allowed' }); }
    log.push(['accept', m.action, m.url || m.key || '', m.referer || '']);
    if (m.action === 'xhr') {
      if (/get_media/.test(m.url)) return reply({ status: 200, headers: 'content-type: application/json', body: btoa(JSON.stringify([{ quality: '240', videoUrl: 'https://ev.phncdn.com/v/240.mp4' }])) });
      if (m.method === 'HEAD') return reply({ status: 200, headers: 'content-length: 12345678', body: '' });
      const b = new Uint8Array(32); b.set([0x66, 0x74, 0x79, 0x70], 4);
      return reply({ status: 206, headers: 'content-type: video/mp4', body: btoa(String.fromCharCode(...b)) });
    }
    if (m.action === 'download') { reply({ final: false, progress: 1, loaded: 5, total: 10 }); return reply({ ok: true }); }
  } };
  Object.defineProperty(window, 'vhBridge', { value: bridge, configurable: true, writable: true });
})();`;

const wrapped = store => `(function(){\nconst __VH_STORE__=${JSON.stringify(store)};\n${shim}\n` +
  `if(!/(^|\\.)github\\.io$/.test(location.hostname)){\n${user}\n}\n})();`;

(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ ...devices['Pixel 7'], locale: 'zh-TW' });
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await ctx.route('**/*', r => {
    const u = r.request().url();
    if (/get_media/.test(u)) return r.fulfill({ status: 404, body: '' });   // 網頁自己的 fetch 拿不到 → 腳本會改走 gmXhr（橋接）
    if (new URL(u).hostname === 'www.pornhub.com') return r.fulfill({ contentType: 'text/html; charset=utf-8', body: PAGE });
    return r.abort();
  });
  await p.addInitScript(fakeNative + '\n' + wrapped({ settings: {}, __version: '9.9.9' }));
  await p.goto('https://www.pornhub.com/view_video.php?viewkey=abc');
  await p.waitForTimeout(1500);

  ok(await p.evaluate(() => window.__pageSawBridge) === 'undefined', '網頁自己的程式看不到 vhBridge（相容層先收走了）');
  ok(await p.evaluate(() => !!document.querySelector('.vh-ui')), '腳本介面出現（盾牌／下載鈕）');
  const btn = p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first();
  ok(await btn.count() === 1, '找到影片 → 右下有 ⬇ 下載（找畫質走 gmXhr → 橋接）');
  await btn.tap(); await p.waitForTimeout(800);
  const panel = btn.locator('xpath=following-sibling::div[1]');
  ok(/240p/.test(await panel.innerText()), '畫質清單有 240p');
  await panel.locator('span', { hasText: '⬇ 下載' }).first().tap();
  await p.waitForTimeout(1000);
  const log = await p.evaluate(() => window.__native);
  const dl = log.find(x => x[1] === 'download');
  ok(!!dl && /240\.mp4$/.test(dl[2]), '下載交給原生（download 動作）');
  ok(!!dl && /pornhub\.com\/view_video/.test(dl[3]), '下載帶 Referer（網頁網址）');
  ok(log.some(x => x[1] === 'xhr' && /240\.mp4/.test(x[2])), '下載前先檢查影片開頭（probe 走橋接）');
  ok(/下載完成/.test(await panel.innerText()), '面板顯示下載完成');
  ok(log.some(x => x[1] === 'menu'), '暴力猴選單 → 送給 App 選單');
  // 設定保存：改功能開關 → 送 set 給原生
  await p.evaluate(() => { /* 腳本自己的 store.set 會呼叫 GM_setValue */ });
  ok(!errors.length, '沒有網頁錯誤 ' + errors.join(' '));

  // 設定快照：GM_getValue 同步讀得到預載值（模擬上次存的「手機模式：關」）
  const p2 = await ctx.newPage();
  await p2.addInitScript(fakeNative + '\n' + wrapped({ settings: {}, mobile_mode: 'off', __version: '9.9.9' }));
  await p2.goto('https://www.pornhub.com/view_video.php?viewkey=abc');
  await p2.waitForTimeout(1200);
  const panelBtn = p2.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first();
  await panelBtn.tap(); await p2.waitForTimeout(800);
  ok(/送到電腦版/.test(await panelBtn.locator('xpath=following-sibling::div[1]').innerText()), 'GM_getValue 同步讀到預載設定（手機模式關 → 出現送到電腦版）');

  await b.close();
  console.log(fails ? `❌ ${fails} 項沒過` : '✅ 全部通過');
  process.exit(fails ? 1 : 0);
})();
