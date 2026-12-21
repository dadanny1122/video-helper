// Android 內建擴充攻擊測試（P2-6，docs/mobile/03 §4.1、§4.2、§4.4、§8）
// 在 Node 裡載入打包好的 background.js、relay.js（假的 browser 物件），扮演惡意網頁／別的擴充／別的分頁／重送，
// 確認每一招都被擋下。手機上才看得到的部分（原生確認畫面擋點擊、BUSY）見 PR 的實機報告。
// 用法：node .github/android_attack_test.js android/app/src/gecko/assets/videohelper
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const dir = process.argv[2] || 'android/app/src/gecko/assets/videohelper';
const cfg = JSON.parse(fs.readFileSync(path.join(dir, 'config.json'), 'utf8'));
const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
let fails = 0, n = 0;
const ok = (c, m) => { n++; console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };
const tick = (ms = 20) => new Promise(r => setTimeout(r, ms));

// ---------- background（假的 browser）----------
const T = { native: [], tabMsgs: [], hdr: new Map(), started: new Map(), upd: new Set(), tabUrl: {} };
const sandbox = { globalThis: null, __VH_TEST__: T, URL, setTimeout, clearTimeout, console: { log() {}, warn() {}, error() {} },
  AbortController, Uint8Array, ArrayBuffer, Response, Headers, crypto: require('crypto').webcrypto,
  fetch: () => new Promise(() => {}),
  browser: {
    runtime: { id: 'video-helper@app', getManifest: () => manifest, getURL: x => 'moz-extension://vh/' + x, onMessage: { addListener() {} },
      sendNativeMessage: (app, m) => { T.native.push(m); return Promise.resolve(JSON.stringify(m.action === 'download.request' ? { ok: true, pending: true, id: m.id } : { ok: true })); },
      connectNative() { const q = { posted: [], onMessage: { addListener(f) { q.rx = f; } }, onDisconnect: { addListener() {} }, postMessage(o) { q.posted.push(o); } }; T.port = q; return q; } },
    tabs: { onRemoved: { addListener(f) { T.removed = f; } }, query: () => Promise.resolve([]),
      sendMessage: (tab, m, o) => { T.tabMsgs.push({ tab, m, frame: o && o.frameId }); return Promise.resolve(m.t === 'dl.go' ? { ok: true } : undefined); },
      get: id => Promise.resolve({ id, url: T.tabUrl[id] }), goBack() {},
      onUpdated: { addListener(f) { T.upd.add(f); }, removeListener(f) { T.upd.delete(f); } } },
    webRequest: { onBeforeSendHeaders: { addListener() {} }, onCompleted: { addListener() {} }, onErrorOccurred: { addListener() {} },
      onHeadersReceived: { addListener(f, filter) { T.hdr.set(f, filter); }, removeListener(f) { T.hdr.delete(f); } },
      onResponseStarted: { addListener(f, filter) { T.started.set(f, filter); }, removeListener(f) { T.started.delete(f); } } },
    storage: { local: { get: () => Promise.resolve({}), set: () => Promise.resolve() } },
    contentScripts: { register: () => Promise.resolve({ unregister() {} }) } } };
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync(path.join(dir, 'background.js'), 'utf8'), sandbox);
T.setCfg(cfg);
T.connect();

const PH = 'https://www.pornhub.com/view_video.php?viewkey=a';
const XV = 'https://www.xvideos.com/video1/x';
const S = (tab, url = PH, extra = {}) => Object.assign({ id: 'video-helper@app', tab: { id: tab }, frameId: 0, url }, extra);
const dlMsgs = (tab, t) => T.tabMsgs.filter(x => x.tab === tab && x.m.t === t);

(async () => {
  // ===== A. 網頁冒充相容層（relay）=====
  const page = {};
  const sent = [];
  let listener = null;
  const rs = { console: { log() {} }, setTimeout, addEventListener() {}, JSON, URL, MouseEvent: function () {},
    exportFunction: f => f, cloneInto: x => x, document: { addEventListener() {}, createElement: () => ({}) },
    location: { hostname: 'www.pornhub.com', href: PH },
    browser: { runtime: { sendMessage: m => { sent.push(m); return Promise.resolve(m.t === 'hs' ? { key: 'b'.repeat(64) } : { ok: true }); },
                          onMessage: { addListener(f) { listener = f; } } } } };
  rs.window = { wrappedJSObject: page, top: null };
  rs.window.top = rs.window;
  vm.runInNewContext(fs.readFileSync(path.join(dir, 'relay.js'), 'utf8'), rs);
  const hs = page.__videoHelperHs;
  ok(hs(() => {}) === null && hs(() => {}, 'short') === null && hs(() => {}, 123) === null, 'A1 網頁亂猜握手（沒密語／格式不對）→ 不給通道，也不會讓通道作廢');
  const fake = hs(() => {}, 'a'.repeat(64));
  await tick();
  ok(typeof fake === 'function', 'A2（前提）格式對但密語錯 → 先給一個函式，等 background 驗證');
  sent.length = 0;
  fake(JSON.stringify({ t: 'dl', id: 1, url: 'https://ev.phncdn.com/x.mp4' }));
  fake(JSON.stringify({ t: 'clip', text: 'x' }));
  await tick();
  ok(sent.length === 0, 'A2 密語錯 → 通道作廢，之後送什麼都不轉給 background（下載、剪貼簿）');
  ok(hs(() => {}, 'b'.repeat(64)) === null, 'A3 作廢後就算猜對密語也不給第二次（不能先搶後試）');
  const assigned = [];
  page.location = { assign: u => assigned.push(u) };
  const r1 = await listener({ t: 'dl.go', url: 'https://ev.phncdn.com/x.mp4', page: 'https://www.pornhub.com/view_video.php?viewkey=OTHER' });
  const r2 = await listener({ t: 'dl.go', url: 'http://ev.phncdn.com/x.mp4', page: PH });
  ok(r1.ok === false && r2.ok === false && assigned.length === 0, 'A4 舊頁面（返回快取）或非 https 收到 dl.go → 不導覽（07 §2-3）');
  const r3 = await listener({ t: 'dl.go', url: 'https://ev.phncdn.com/x.mp4', page: PH + '#t=3' });
  ok(r3.ok === true && assigned.length === 1, 'A4（對照）同一頁（只差 #）才導覽');

  // 第二個 relay：正確握手後，網頁世界送的東西只轉認得的類型
  const page2 = {}; const sent2 = []; let l2 = null;
  const rs2 = Object.assign({}, rs, { browser: { runtime: { sendMessage: m => { sent2.push(m); return Promise.resolve(m.t === 'hs' ? { key: 'c'.repeat(64) } : { ok: true }); }, onMessage: { addListener(f) { l2 = f; } } } } });
  rs2.window = { wrappedJSObject: page2, top: null }; rs2.window.top = rs2.window;
  vm.runInNewContext(fs.readFileSync(path.join(dir, 'relay.js'), 'utf8'), rs2);
  const ch = page2.__videoHelperHs(() => {}, 'c'.repeat(64));
  await tick();
  sent2.length = 0;
  for (const t of ['dl.go', 'menu.invoke', 'xhr.done', 'dl.done', 'hs', 'diag?', 'download.request', 'download.native', 'download.done']) ch(JSON.stringify({ t, url: 'https://ev.phncdn.com/x.mp4' }));
  ch({ t: 'dl' }); ch('x'.repeat(300001)); ch('{bad json');
  await tick();
  ok(sent2.length === 0, `A5 網頁世界送 background／App 專用的類型、非文字、超大、壞 JSON → 全部丟掉（送出 ${sent2.length} 則）`);

  // ===== B. 別的擴充、沒有分頁、別的網站 =====
  T.native.length = 0;
  const dl = (s, url = 'https://ev.phncdn.com/v/1.mp4', id = 1) => T.onContent({ t: 'dl', id, url, name: 'x.mp4' }, s);
  await dl(S(1, PH, { id: 'evil@addon' }));
  await dl({ id: 'video-helper@app', frameId: 0, url: PH });
  await dl(S(1, 'https://evil.example/page'));
  await dl(S(1, 'https://missav.ws/abc'));
  await dl(S(1, PH, { frameId: 2 }));
  ok(T.native.length === 0, 'B1 別的擴充、沒有分頁、別的網站、只擋廣告的網站、iframe 叫下載 → 都不會問 App');
  for (const u of ['http://ev.phncdn.com/x.mp4', 'https://ev.phncdn.com:8443/x.mp4', 'https://u:p@ev.phncdn.com/x.mp4', 'https://127.0.0.1/x.mp4',
    'https://[::1]/x.mp4', 'https://mp4.xvideos-cdn.com/x.mp4', 'https://phncdn.com.evil.example/x.mp4', 'https://vh-discord.dadanny1122.workers.dev/feedback'])
    await dl(S(2), u);
  ok(T.native.length === 0, 'B2 不准的影片網址（http、別的埠、帳密、IP、別的網站的 CDN、相似網域、回饋網址）→ 不會問 App');
  await T.onContent({ t: 'dl', id: 1, url: 'https://ev.phncdn.com/x.mp4', name: 'x', headers: { Referer: 'https://evil/' }, referer: 'https://evil/', pageUrl: 'https://evil/' }, S(3));
  const q = T.native[T.native.length - 1];
  ok(q && q.pageUrl === PH && !('referer' in q) && !('headers' in q), 'B3 網頁自己帶的 Referer／頁面網址不採用（頁面網址用瀏覽器給的 sender）');

  // ===== C. 跨分頁 =====
  T.tabUrl = { 10: PH, 11: XV };
  T.native.length = 0; T.tabMsgs.length = 0;
  await T.onContent({ t: 'dl', id: 7, url: 'https://ev.phncdn.com/v/a.mp4', name: 'a' }, S(10));
  const idA = T.native[0].id;
  await T.onPortMsg({ type: 'download.decision', id: idA, ok: true });
  const go = T.tabMsgs.filter(x => x.m.t === 'dl.go');
  ok(go.length === 1 && go[0].tab === 10 && go[0].frame === 0, 'C1 確認後只叫「發出請求的分頁」的最上層點連結');
  ok([...T.hdr.values()].every(f => f.tabId === 10), 'C2 補標頭只看那一個分頁（別的分頁的同一個網址不會被改成下載）');
  await T.onPortMsg({ type: 'download.progress', id: idA, bytes: 5, total: 10 });
  await T.onPortMsg({ type: 'download.done', id: idA, ok: true });
  ok(T.tabMsgs.filter(x => /^dl\./.test(x.m.t) && x.tab !== 10).length === 0, 'C3 進度、結果只送回分頁 10，不會送到別的分頁');
  T.tabMsgs.length = 0;
  await T.onPortMsg({ type: 'menu.invoke', tabId: 11, i: 0 });
  ok(T.tabMsgs.length === 0, 'C4 App 叫沒有選單的分頁執行選單 → 不送');

  // ===== D. 重送、偽造的 App 訊息 =====
  T.native.length = 0; T.tabMsgs.length = 0;
  await T.onPortMsg({ type: 'download.decision', id: idA, ok: true });
  await T.onPortMsg({ type: 'download.decision', id: 'f'.repeat(32), ok: true });
  await T.onPortMsg({ type: 'download.done', id: 'f'.repeat(32), ok: true });
  ok(T.tabMsgs.length === 0 && T.hdr.size === 0, 'D1 已經結束或不存在的 id 再送「按了下載」／「完成」→ 什麼都不做（不會再點連結、不會補標頭）');
  await T.onContent({ t: 'dl', id: 8, url: 'https://ev.phncdn.com/v/b.mp4', name: 'b' }, S(10));
  const idB = T.native[0].id;
  await T.onPortMsg({ type: 'download.decision', id: idB, ok: false });
  await T.onPortMsg({ type: 'download.decision', id: idB, ok: true });
  ok(T.tabMsgs.filter(x => x.m.t === 'dl.go').length === 0, 'D2 取消之後再送「按了下載」→ 不會下載');
  ok(new Set(T.native.map(m => m.id)).size === T.native.length && T.native.every(m => /^[0-9a-f]{32}$/.test(m.id)), 'D3 每個請求的 id 都是擴充自己產生的 128 bit 亂數，不會重複');

  // ===== E. 連發、轉址、IP =====
  T.native.length = 0; T.tabMsgs.length = 0;
  for (let i = 0; i < 5; i++) await T.onContent({ t: 'dl', id: 20 + i, url: 'https://ev.phncdn.com/v/' + i + '.mp4', name: 'n' }, S(12));
  ok(T.native.length === 3 && dlMsgs(12, 'dl.done').filter(x => /太多/.test(x.m.error)).length === 2, `E1 同一個分頁連發 5 個 → 只有 3 個問 App，其他直接拒絕（問了 ${T.native.length} 個）`);
  T.removed(12);
  ok([...T.dls.values()].every(d => d.tab !== 12), 'E2 分頁關掉 → 還在等確認的請求全部取消');
  T.tabUrl[13] = PH; T.native.length = 0;
  await T.onContent({ t: 'dl', id: 30, url: 'https://ev.phncdn.com/v/r.mp4', name: 'r' }, S(13));
  await T.onPortMsg({ type: 'download.decision', id: T.native[0].id, ok: true });
  const h = [...T.hdr.keys()][0];
  let cur = 'https://ev.phncdn.com/v/r.mp4', last = null;
  for (let i = 1; i <= 6; i++) { const nx = 'https://ev' + i + '.phncdn.com/v/r.mp4'; last = h({ url: cur, statusCode: 302, responseHeaders: [{ name: 'Location', value: nx }] }); cur = nx; if (last.cancel) break; }
  ok(last && last.cancel === true, 'E3 同網站轉址超過 5 次 → 取消');
  for (const ip of ['10.0.0.1', '127.0.0.1', '169.254.169.254', '::1', 'fd00::1', '::ffff:127.0.0.1', '::ffff:7f00:1', '100.64.1.1'])
    ok(!T.ipIsPublic(ip), `E4 伺服器 IP ${ip} 算內網／保留位址`);

  // ===== F. P3-5b App 自己在背景下載 =====
  T.tabUrl[20] = PH; T.native.length = 0; T.tabMsgs.length = 0; T.hdr.clear(); T.upd.clear();
  await T.onContent({ t: 'dl', id: 1, url: 'https://ev.phncdn.com/v/bg.mp4', name: 'bg' }, S(20));
  const idF = T.native[0].id;
  await T.onPortMsg({ type: 'download.native', id: idF });
  ok(T.tabMsgs.every(x => x.m.t !== 'dl.go') && T.hdr.size === 0 && T.upd.size === 0, 'F1 走背景下載 → 網頁不會被叫去點連結，也不會補標頭');
  await T.onPortMsg({ type: 'download.decision', id: idF, ok: true });
  ok(T.tabMsgs.every(x => x.m.t !== 'dl.go') && T.hdr.size === 0, 'F2 已經走背景下載，再送「按了下載」→ 不會又用舊方式下載一次');
  await T.onPortMsg({ type: 'download.progress', id: idF, bytes: 5, total: 10 });
  ok(dlMsgs(20, 'dl.progress').length === 1, 'F3 進度照樣送回發出請求的分頁');
  for (let i = 0; i < 4; i++) { T.native.length = 0; await T.onContent({ t: 'dl', id: 50 + i, url: 'https://ev.phncdn.com/v/q' + i + '.mp4', name: 'n' }, S(20)); if (T.native[0]) await T.onPortMsg({ type: 'download.native', id: T.native[0].id }); }
  ok(dlMsgs(20, 'dl.done').length === 0, 'F4 背景下載排隊中的不佔「同一分頁 3 個」的額度');
  await T.onPortMsg({ type: 'download.done', id: idF, ok: false, why: 'X', text: '已暫停，可以到「下載清單」繼續' });
  const fd = dlMsgs(20, 'dl.done');
  ok(fd.length === 1 && fd[0].m.id === 1 && fd[0].m.ok === false && /已暫停/.test(fd[0].m.error), 'F5 結果和文字送回那一個下載');
  T.native.length = 0; T.tabMsgs.length = 0;
  T.removed(20);
  ok([...T.dls.values()].every(d => d.tab !== 20) && T.tabMsgs.length === 0, 'F6 分頁關掉 → 擴充不再追蹤（App 繼續下載）');
  const before = T.dls.size;
  await T.onPortMsg({ type: 'download.native', id: 'f'.repeat(32) });
  ok(T.dls.size === before && T.tabMsgs.length === 0, 'F7 不存在的 id → 什麼都不做');

  console.log(`\n${n - fails}/${n} 通過`);
  process.exit(fails ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
