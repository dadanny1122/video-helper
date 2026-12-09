'use strict';
// Video Helper Android 內建擴充：background（docs/mobile/03、05）
// 1. 把「設定快照＋page-bundle.js」動態註冊成同一筆 MAIN world 內容腳本（05 D1：快照在前才讀得到）
// 2. 註冊好了告訴 App（ext.ready），App 等到這個才開第一頁
// 3. 相容層經 relay 送來的：存設定（set）、腳本選單（menu）、剪貼簿（clip）
// 4. 跟 App 開一條長連線（connectNative）：App 要選單清單、使用者點了選單
// 判斷誰送來的，一律看瀏覽器給的 sender（哪個分頁、哪個框框、什麼網址），不看訊息自己說什麼（03 §4.1）
const APP = 'videohelper';
// 祕密不進快照（快照在網頁世界）：配對密碼 Android 用不到、回饋代碼 Android 暫不支援（使用者決定 Q3）
const SECRET_KEYS = ['bridgeToken', 'fb_tokens'];
const LIMITS = { key: 100, value: 256 * 1024, menu: 50, menuName: 120, clip: 16384, clipPerMin: 30 };
const started = Date.now();
// 這次啟動的握手密語：只放進快照（相容層讀完就刪）、relay 驗證用；網頁拿不到
const HS_KEY = [...crypto.getRandomValues(new Uint8Array(32))].map(b => b.toString(16).padStart(2, '0')).join('');

let cfg = null;
let gm = {};
let reg = null;
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function tellApp(msg) {
  for (let i = 0; i < 10; i++) {
    try { return await browser.runtime.sendNativeMessage(APP, msg); } catch (e) { await sleep(300); }
  }
  return null;
}

function snapshotCode(values, key) {
  const v = {};
  for (const k of Object.keys(values || {})) if (!SECRET_KEYS.includes(k)) v[k] = values[k];
  return `Object.defineProperty(window, '__VH_SNAP__', { value: ${JSON.stringify({ v, key })}, configurable: true, writable: true });`;
}

// ---- 註冊：先註冊新的再拿掉舊的（中間不會有空窗）；連續改設定時合併成一次（最多同時一個在跑）----
let registering = null, again = false;
async function register() {
  if (registering) { again = true; return registering; }
  registering = (async () => {
    do {
      again = false;
      const next = await browser.contentScripts.register({
        matches: cfg.matches,
        js: [{ code: snapshotCode(gm, HS_KEY) }, { file: 'page-bundle.js' }],
        runAt: 'document_start',
        allFrames: true,
        world: 'MAIN',
      });
      const old = reg;
      reg = next;
      if (old) await old.unregister();
    } while (again);
  })();
  try { await registering; } finally { registering = null; }
}

// ---- 誰送來的：只收自己的內容腳本、而且是腳本宣告的網站 ----
function hostOk(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return false;
    if (cfg.hosts.some(d => u.hostname === d || u.hostname.endsWith('.' + d))) return true;
    return cfg.includes.some(src => { const m = /^\/(.*)\/([a-z]*)$/.exec(src); return m && new RegExp(m[1], m[2]).test(url); });
  } catch (e) { return false; }
}

// ---- 腳本選單：每個分頁只記最上層框框的 ----
const menus = new Map();                         // tabId → { names, url, at }
const clipTimes = new Map();                     // tabId → [時間…]
const hsReq = new Map();                         // tabId → 握手驗證次數（找不到選單時給 App 看，方便查原因）
const stripHash = u => String(u || '').split('#')[0];
// 比對網址：不管 #、結尾的 /（App 網址列和瀏覽器給的網址可能差這些）
const normUrl = u => { try { const x = new URL(u); return x.origin + x.pathname.replace(/\/+$/, '') + x.search; } catch (e) { return stripHash(u); } };

// 診斷（P2-3 實機：選單訊息完全沒到 background）：收到幾則、為什麼被拒、relay 自己的狀態；只記數字和網域
const stats = { rx: {}, rej: {}, lastRej: null, relay: null };
const hostOf = u => { try { return new URL(u).hostname; } catch (e) { return String(u || '').slice(0, 40); } };
function reject(why, m, sender) {
  stats.rej[why] = (stats.rej[why] || 0) + 1;
  stats.lastRej = { why, t: m && m.t, host: hostOf(sender.url), tab: sender.tab ? sender.tab.id : null, frame: sender.frameId };
  return { ok: false };
}

async function onContent(m, sender) {
  stats.rx[m && m.t] = (stats.rx[m && m.t] || 0) + 1;
  if (!cfg) return reject('nocfg', m, sender);
  if (sender.id !== browser.runtime.id) return reject('id', m, sender);
  if (!sender.tab) return reject('notab', m, sender);
  if (!hostOk(sender.url || '')) return reject('host', m, sender);
  const tab = sender.tab.id;
  const top = sender.frameId === 0;
  if (m.t === 'diag') { if (top) stats.relay = { tab, host: hostOf(sender.url), ...(m.d || {}) }; return { ok: true }; }
  if (m.t === 'hs') { hsReq.set(tab, (hsReq.get(tab) || 0) + 1); return { key: HS_KEY }; }   // relay 驗證握手用（relay 是擴充自己的程式）
  if (m.t === 'reset') { if (top) menus.delete(tab); return { ok: true }; }
  if (m.t === 'set') {
    if (typeof m.k !== 'string' || !m.k || m.k.length > LIMITS.key || SECRET_KEYS.includes(m.k)) return { ok: false };
    if (typeof m.v !== 'string' || m.v.length > LIMITS.value) return { ok: false };
    let val;
    try { val = JSON.parse(m.v); } catch (e) { return { ok: false }; }
    gm[m.k] = val;
    await register();                            // 先換快照（下一頁就讀得到），再寫進儲存
    await browser.storage.local.set({ gm });
    return { ok: true };
  }
  if (m.t === 'menu') {
    if (!top || !Array.isArray(m.names) || m.names.length > LIMITS.menu) return { ok: false };
    const names = m.names.filter(n => typeof n === 'string').map(n => n.slice(0, LIMITS.menuName));
    menus.set(tab, { names, url: normUrl(sender.url), at: Date.now() });
    return { ok: true };
  }
  if (m.t === 'clip') {
    if (typeof m.text !== 'string' || m.text.length > LIMITS.clip) return { ok: false };
    const now = Date.now();
    const times = (clipTimes.get(tab) || []).filter(t => now - t < 60000);
    if (times.length >= LIMITS.clipPerMin) return { ok: false };
    times.push(now); clipTimes.set(tab, times);
    const r = await tellApp({ action: 'clipboard.set', text: m.text });
    return { ok: !!r };
  }
  return { ok: false };
}
browser.runtime.onMessage.addListener(onContent);
browser.tabs.onRemoved.addListener(tab => { menus.delete(tab); clipTimes.delete(tab); hsReq.delete(tab); });

// ---- 跟 App 的長連線：App 要選單、使用者點了選單 ----
let port = null, portTries = 0;
// 找「App 現在畫面上那個分頁」：先比 App 給的網址（GeckoView 真正載入的網址，不用等）；
// 再問瀏覽器哪個是目前分頁（P2-3 實機：這個查詢在手機上有時很慢，最多等 800ms）；最後用最近註冊選單的分頁
async function pickTab(url) {
  const want = normUrl(url);
  let best = null;
  for (const [id, e] of menus) if (e.url === want && (best == null || e.at > menus.get(best).at)) best = id;
  if (best != null) return { tab: best, how: 'url', active: null };
  let active = null;
  try {
    const tabs = await Promise.race([browser.tabs.query({ active: true }), sleep(800).then(() => null)]);
    if (tabs) {
      active = tabs.map(t => t.id);
      for (const t of tabs) if (menus.has(t.id)) return { tab: t.id, how: 'active', active };
    } else active = 'timeout';
  } catch (e) { active = 'error'; }
  for (const [id, e] of menus) if (Date.now() - e.at < 600000 && (best == null || e.at > menus.get(best).at)) best = id;
  return { tab: best, how: best != null ? 'recent' : 'none', active };
}
async function onPort(m) {
  stats.portRx = (stats.portRx || 0) + 1;          // 診斷：App 透過長連線送來幾則
  console.log('[VHPort] bg rx', m && m.type, m && m.req, 'port=' + !!port);   // 手機上看 adb logcat（GeckoConsole）
  if (!m || typeof m !== 'object' || !port) return;
  try {
    if (m.type === 'menu.get') {
      const t0 = Date.now();
      let p;
      try { p = await pickTab(m.url); } catch (e) { p = { tab: null, how: 'error:' + String(e).slice(0, 80), active: null }; }
      const e = p.tab != null ? menus.get(p.tab) : null;
      console.log('[VHPort] bg tx', m.req, 'names=' + (e ? e.names.length : 0), p.how, 'menus=' + menus.size);
      // GeckoView 傳給 App 的訊息只能是簡單的形狀（P2-3 實機：陣列裡放陣列 → 整則被丟掉「Invalid event data property」）
      // → 診斷資料一律先轉成一段文字
      port.postMessage({ type: 'menu.list', req: m.req, tabId: e ? p.tab : -1, names: e ? e.names : [], how: p.how, ms: Date.now() - t0,
                         dbg: JSON.stringify({ active: p.active, menuTabs: [...menus.keys()], hs: Object.fromEntries(hsReq),
                                               rx: stats.rx, rej: stats.rej, lastRej: stats.lastRej, relay: stats.relay, portRx: stats.portRx }) });
    } else if (m.type === 'menu.invoke') {
      const e = menus.get(m.tabId);
      if (e && Number.isInteger(m.i) && m.i >= 0 && m.i < e.names.length) {
        browser.tabs.sendMessage(m.tabId, { t: 'menu.invoke', i: m.i }, { frameId: 0 }).catch(() => {});
      }
    }
  } catch (e) {
    console.error('[VHPort] bg error', String(e));
    // 一定要回：App 那邊才不會只看到「1.5 秒沒回應」
    try { if (m.type === 'menu.get') port.postMessage({ type: 'menu.list', req: m.req, tabId: -1, names: [], how: 'error:' + String(e).slice(0, 120) }); } catch (e2) {}
  }
}
function connect() {
  try {
    const p = browser.runtime.connectNative(APP);
    port = p;
    p.onMessage.addListener(onPort);
    p.onDisconnect.addListener(() => {
      console.warn('[VHPort] bg disconnected', p.error ? String(p.error.message || p.error) : '');
      if (port === p) port = null;
      setTimeout(connect, ++portTries < 5 ? 2000 : 30000);
    });
    p.postMessage({ type: 'hello', version: browser.runtime.getManifest().version });
    console.log('[VHPort] bg connected');
  } catch (e) {
    console.error('[VHPort] bg connect failed', String(e));
    port = null;
    setTimeout(connect, ++portTries < 5 ? 2000 : 30000);   // 連不上也要再試（以前這裡沒有重試）
  }
}

(async () => {
  let error = null;
  try {
    cfg = await (await fetch(browser.runtime.getURL('config.json'))).json();
    gm = (await browser.storage.local.get('gm')).gm || {};
    await register();
  } catch (e) { error = String(e); }
  await tellApp({ action: 'ext.ready', ok: !error, version: browser.runtime.getManifest().version,
                  matches: cfg ? cfg.matches.length : 0, ms: Date.now() - started, error });
  connect();
})();

// 給自動測試用（不會被網頁叫到：網頁沒有擴充 API）
if (typeof globalThis.__VH_TEST__ === 'object') Object.assign(globalThis.__VH_TEST__, { snapshotCode, onContent, hostOk, onPort, connect, setCfg: c => { cfg = c; } });
