'use strict';
// P2-1 驗證：background（docs/mobile/03 §9 的 V1～V7）
// 只做測試、只記數字；結果用 Native Messaging 送給 App（App 選單「P2 驗證結果」），
// 桌面 Firefox 沒有 App，就由 relay.js 寫到網頁的 data-vh-spike 給自動測試讀
const APP = 'videohelper';
const MATCHES = browser.runtime.getManifest().content_scripts[0].matches;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const STATE = { api: null, snap: null, snap2: null, pages: [], net: [], v7: [], errors: [], bgStart: Date.now(), snapReadyMs: null };

async function report(kind, data) {
  const msg = { action: 'spike.report', kind, data };
  for (let i = 0; i < 6; i++) {
    try {
      await Promise.race([browser.runtime.sendNativeMessage(APP, msg), sleep(3000).then(() => { throw new Error('timeout'); })]);
      return true;
    } catch (e) { await sleep(500); }
  }
  return false;                                    // 桌面 Firefox 沒有原生程式：正常
}

// ---- API 盤點：GeckoView 實際有哪些（不靠 Firefox 文件推論）----
async function inventory() {
  const t = f => { try { const v = f(); return v === undefined ? 'undefined' : typeof v; } catch (e) { return 'error:' + e.message; } };
  let info = null;
  try { info = browser.runtime.getBrowserInfo ? await browser.runtime.getBrowserInfo() : null; } catch (e) { info = { error: String(e) }; }
  STATE.api = {
    ua: navigator.userAgent,
    browser: info,
    manifest_version: browser.runtime.getManifest().manifest_version,
    'contentScripts.register': t(() => browser.contentScripts.register),
    'scripting.registerContentScripts': t(() => browser.scripting.registerContentScripts),
    'scripting.executeScript': t(() => browser.scripting.executeScript),
    'userScripts': t(() => browser.userScripts),
    'userScripts.register': t(() => browser.userScripts.register),
    'tabs.executeScript': t(() => browser.tabs.executeScript),
    'webNavigation.onCommitted': t(() => browser.webNavigation.onCommitted),
    'webRequest.onBeforeSendHeaders': t(() => browser.webRequest.onBeforeSendHeaders),
    'webRequest.filterResponseData': t(() => browser.webRequest.filterResponseData),
    'storage.local': t(() => browser.storage.local),
    'storage.session': t(() => browser.storage.session),
    'runtime.connectNative': t(() => browser.runtime.connectNative),
    'runtime.sendNativeMessage': t(() => browser.runtime.sendNativeMessage),
    'downloads.download': t(() => browser.downloads.download),
    'permissions.request': t(() => browser.permissions.request),
  };
  report('api', STATE.api);
}

// ---- V2：同步設定快照（動態註冊一段 MAIN world 程式碼，每次網頁回報後換新數字）----
let snapReg = null, snapN = 0;
async function registerSnap() {
  snapN++;
  const code = `window.__VH_SNAP__ = ${JSON.stringify({ n: snapN, at: Date.now() })};`;
  try {
    if (snapReg) { await snapReg.unregister(); snapReg = null; }
    // 快照和 main.js 放同一筆註冊（快照在前）：桌面 Firefox 實測「動態註冊的比 manifest 的晚跑」，分開註冊會讀不到
    snapReg = await browser.contentScripts.register({ matches: MATCHES, js: [{ code }, { file: 'main.js' }], runAt: 'document_start', allFrames: true, world: 'MAIN' });
    STATE.snap = { ok: true, n: snapN };
  } catch (e) { STATE.snap = { ok: false, n: snapN, error: String(e) }; }
}
async function registerSnap2() {
  // 替代方案：scripting.registerContentScripts（只能用檔案，不能塞動態內容）
  try {
    await browser.scripting.registerContentScripts([{ id: 'vh-snap2', js: ['snap2.js'], matches: MATCHES, runAt: 'document_start', allFrames: true, world: 'MAIN', persistAcrossSessions: false }]);
    STATE.snap2 = { ok: true };
  } catch (e) { STATE.snap2 = { ok: false, error: String(e) }; }
}

// ---- V4：background 發請求 → 帶不帶網站 Cookie、改不改得了 Referer、Range ----
const PROVIDERS = {
  'httpbin.org': o => ({ cookies: o + '/cookies', headers: o + '/headers', range: o + '/range/2048' }),
  'postman-echo.com': o => ({ cookies: o + '/cookies', headers: o + '/headers', range: null }),
  '127.0.0.1': o => ({ cookies: o + '/vh-echo/cookies', headers: o + '/vh-echo/headers', range: o + '/vh-echo/range' }),
};
let refererWanted = '';
const seenTabIds = new Set();
browser.webRequest.onBeforeSendHeaders.addListener(d => {
  const hs = d.requestHeaders || [];
  const i = hs.findIndex(h => h.name.toLowerCase() === 'x-vh-spike');
  if (i < 0) return {};
  seenTabIds.add(d.tabId);
  hs.splice(i, 1);                                 // 內部記號不能送出去
  const r = hs.findIndex(h => h.name.toLowerCase() === 'referer');
  if (r >= 0) hs.splice(r, 1);
  hs.push({ name: 'Referer', value: refererWanted });
  return { requestHeaders: hs };
}, { urls: ['https://httpbin.org/*', 'https://postman-echo.com/*', 'http://127.0.0.1/*'] }, ['blocking', 'requestHeaders']);

const lc = o => Object.fromEntries(Object.entries(o || {}).map(([k, v]) => [k.toLowerCase(), v]));
async function netTest(origin, host) {
  const P = PROVIDERS[host](origin);
  const out = { host, at: Date.now() };
  const j = async (u, init) => { const r = await fetch(u, init); return { status: r.status, body: await r.json() }; };
  try { out.cookieInclude = lc((await j(P.cookies, { credentials: 'include' })).body.cookies).vhspike === '1'; } catch (e) { out.cookieIncludeErr = String(e); }
  try { out.cookieOmit = lc((await j(P.cookies, { credentials: 'omit' })).body.cookies).vhspike === '1'; } catch (e) { out.cookieOmitErr = String(e); }
  refererWanted = origin + '/vh-spike-referer';
  try {
    const h = lc((await j(P.headers, { headers: { 'X-VH-Spike': '1' }, credentials: 'omit' })).body.headers);
    out.referer = h.referer || null;
    out.refererOk = h.referer === refererWanted;
    out.markerLeaked = 'x-vh-spike' in h;
    out.originHeader = h.origin || null;
  } catch (e) { out.refererErr = String(e); }
  try { out.plainReferer = lc((await j(P.headers, { credentials: 'omit' })).body.headers).referer || null; } catch (e) { out.plainRefererErr = String(e); }
  if (P.range) {
    try {
      const r = await fetch(P.range, { headers: { Range: 'bytes=0-99' } });
      out.rangeStatus = r.status; out.rangeLen = (await r.arrayBuffer()).byteLength;
    } catch (e) { out.rangeErr = String(e); }
  }
  out.listenerTabIds = [...seenTabIds];
  STATE.net.push(out);
  report('net', out);
}
const wantsNet = u => {
  try {
    const x = new URL(u);
    if ((x.hostname === 'httpbin.org' || x.hostname === 'postman-echo.com') && x.pathname === '/cookies') return x.hostname;
    if (x.hostname === '127.0.0.1' && x.search.includes('vh-net=1')) return '127.0.0.1';
  } catch (e) {}
  return null;
};

// ---- V7：@include 新網域：網址符合時才用 tabs.executeScript 補注入，量注入得多早 ----
const V7_RE = /^(https:\/\/dadanny1122\.github\.io\/video-helper\/dash\/|http:\/\/127\.0\.0\.1:\d+\/vh-spike-dyn\/)/;
const V7_CODE = `(() => {
  const rec = { readyState: document.readyState, hasRoot: !!document.documentElement,
    scriptsBefore: document.scripts ? document.scripts.length : -1, t: performance.now() };
  try {
    const s = document.createElement('script');
    s.textContent = 'document.documentElement.dataset.vhV7 = String(document.scripts.length - 1) + "|" + (typeof window.__VH_PAGE_FIRST__)';
    (document.head || document.documentElement).appendChild(s); s.remove();
    rec.mainSaw = document.documentElement.dataset.vhV7 || null;
  } catch (e) { rec.mainErr = String(e); }
  browser.runtime.sendMessage({ type: 'v7', url: location.href.slice(0, 200), rec });
})();`;
browser.webNavigation.onCommitted.addListener(d => {
  if (d.frameId !== 0 || !V7_RE.test(d.url)) return;
  browser.tabs.executeScript(d.tabId, { frameId: 0, runAt: 'document_start', code: V7_CODE })
    .catch(e => { const r = { url: d.url.slice(0, 200), error: String(e) }; STATE.v7.push(r); report('v7', r); });
});

browser.runtime.onMessage.addListener(async (m, sender) => {
  if (sender.id !== browser.runtime.id || !sender.tab) return { ok: false };
  if (m.type === 'echo') return { data: m.data };
  if (m.type === 'bigbuf') { const u = new Uint8Array(1048576); for (let i = 0; i < u.length; i++) u[i] = i & 255; return { data: u.buffer }; }
  if (m.type === 'results') return STATE;
  if (m.type === 'v7') { const r = { url: m.url, rec: m.rec }; STATE.v7.push(r); report('v7', r); return { ok: true }; }
  if (m.type === 'page') {
    const r = { url: m.url, senderUrl: (sender.url || '').slice(0, 200), tabId: sender.tab.id, frameId: sender.frameId, main: m.main, relay: m.relay, pageSaw: m.pageSaw, snapNow: snapN };
    r.msSinceBgStart = Date.now() - STATE.bgStart;
    STATE.pages.push(r);
    report(STATE.pages.length === 1 ? 'cold' : 'page', r);   // App 開啟後的第一頁另外標記（冷啟動）
    await registerSnap();                            // 下一次載入要看到新數字
    const host = wantsNet(sender.url || '');
    if (host) netTest(new URL(sender.url).origin, host);
    return { ok: true };
  }
  return { ok: false };
});

(async () => {
  try { await inventory(); } catch (e) { STATE.errors.push('inventory ' + e); }
  await registerSnap();
  STATE.snapReadyMs = Date.now() - STATE.bgStart;      // background 啟動到動態腳本註冊好要多久（冷啟動第一頁會不會漏）
  await registerSnap2();
  report('state', { snap: STATE.snap, snap2: STATE.snap2, snapReadyMs: STATE.snapReadyMs });
})();
