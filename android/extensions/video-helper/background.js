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


// ---- GM_xmlhttpRequest（P2-4，docs/mobile/03 §3、§4）----
// 規則：只准 https、443、不准 IP／帳密網址；只准「發出請求的那個分頁所在網站」的影音／網頁網域（nexus/net/sites.json，
// 跟電腦版同一份清單）；只擋廣告的網站一律不准；意見回饋只准 POST 到 /feedback。Referer 由這裡用分頁網址填，不用網頁給的。
const XHR = { maxBytes: 64 * 1024 * 1024, perTab: 8, minTimeout: 1000, maxTimeout: 120000, bodyMax: 16384 };
const xhrInflight = new Map();                   // `${tab}:${id}` → AbortController
const refByMarker = new Map();                   // 內部記號 → Referer
const refByRequest = new Map();                  // webRequest requestId → Referer（轉址後同一個 requestId）
const hostIn = (h, list) => list.some(d => h === d || h.endsWith('.' + d));
const isIp = h => /^\d+\.\d+\.\d+\.\d+$/.test(h) || h.includes(':') || h === 'localhost';

function siteOf(pageHost) { return cfg.xhr.sites.find(s => hostIn(pageHost, s.page)) || null; }
function xhrPolicy(m, senderUrl) {
  let u;
  try { u = new URL(String(m.url)); } catch (e) { return 'bad-url'; }
  if (u.protocol !== 'https:') return 'not-https';
  if (u.username || u.password) return 'credentials-in-url';
  if (u.port && u.port !== '443') return 'port';
  if (isIp(u.hostname)) return 'ip';
  const method = String(m.method || 'GET').toUpperCase();
  const fb = cfg.xhr.feedback;
  if (fb && u.hostname === fb.host) return method === 'POST' && u.pathname === fb.path ? null : 'feedback-only-post';
  const site = siteOf(hostOf(senderUrl));
  if (!site) return 'site-no-xhr';
  if (!hostIn(u.hostname, site.media.concat(site.page))) return 'host-not-allowed';
  if (method !== 'GET' && method !== 'HEAD') return 'method';
  return null;
}
const allHosts = () => cfg.xhr.sites.flatMap(s => s.media.concat(s.page)).concat(cfg.xhr.feedback ? [cfg.xhr.feedback.host] : []);

// 診斷：每種結果幾次（只記數字：2xx／4xx、不允許的原因、逾時、錯誤）
function reply(sender, msg, why) {
  const k = why === 'toobig' ? 'toobig' : why ? 'deny:' + why : msg.error ? (msg.timeout ? 'timeout' : 'err') : 's' + String(msg.status || 0).charAt(0) + 'xx';
  stats.xhr[k] = (stats.xhr[k] || 0) + 1;
  browser.tabs.sendMessage(sender.tab.id, Object.assign({ t: 'xhr.done' }, msg), { frameId: sender.frameId }).catch(() => {});
}

async function doXhr(m, sender) {
  const tab = sender.tab.id;
  const id = Number(m.id);
  if (!Number.isInteger(id) || id <= 0) return;
  const why = xhrPolicy(m, sender.url);
  if (why) return reply(sender, { id, error: '不允許：' + why, denied: true }, why);
  const mine = [...xhrInflight.keys()].filter(k => k.startsWith(tab + ':')).length;
  if (mine >= XHR.perTab) return reply(sender, { id, error: '同時太多請求' });
  const u = new URL(String(m.url));
  const method = String(m.method || 'GET').toUpperCase();
  const feedback = cfg.xhr.feedback && u.hostname === cfg.xhr.feedback.host;
  const headers = {};
  const h = m.headers && typeof m.headers === 'object' ? m.headers : {};
  for (const [k, v] of Object.entries(h)) {
    const n = String(k).toLowerCase();
    if (n === 'range' || n === 'accept' || (n === 'content-type' && method === 'POST')) headers[n] = String(v).slice(0, 200);
  }
  let body;
  if (method === 'POST') {
    if (typeof m.data !== 'string' || m.data.length > XHR.bodyMax) return reply(sender, { id, error: '送出的內容太大或不是文字' });
    body = m.data;
  }
  const marker = 'm' + id + '.' + Math.random().toString(36).slice(2);
  refByMarker.set(marker, feedback ? null : stripHash(sender.url));
  headers['x-vh-req'] = marker;
  const key = tab + ':' + id;
  const ac = new AbortController();
  xhrInflight.set(key, ac);
  let timedOut = false;
  const timeout = Math.min(Math.max(Number(m.timeout) || 30000, XHR.minTimeout), XHR.maxTimeout);
  const timer = setTimeout(() => { timedOut = true; ac.abort(); }, timeout);
  try {
    const res = await fetch(u.href, { method, headers, body, credentials: feedback ? 'omit' : 'include', signal: ac.signal, cache: 'no-store', redirect: 'follow' });
    // 轉址到別的網站 → 結果不交給網頁
    if (res.url && res.url !== u.href && xhrPolicy({ url: res.url, method: method === 'HEAD' ? 'HEAD' : 'GET' }, sender.url) && !feedback) {
      ac.abort();
      return reply(sender, { id, error: '不允許：轉址到 ' + hostOf(res.url) }, 'redirect');
    }
    // 只有真的要收內容時才看大小；HEAD 只問大小、沒有內容，大檔案也要照實回答
    // （P2-4 實機：Pornhub 每個畫質都超過 64MB，HEAD 全被這行擋掉 → 大小未知）
    const len = Number(res.headers.get('content-length') || 0);
    if (method !== 'HEAD' && len > XHR.maxBytes) { ac.abort(); return reply(sender, { id, error: '檔案太大（' + len + ' bytes）' }, 'toobig'); }
    let buf = new ArrayBuffer(0);
    if (method !== 'HEAD' && res.body) {
      const reader = res.body.getReader();
      const parts = [];
      let n = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        n += value.byteLength;
        if (n > XHR.maxBytes) { ac.abort(); return reply(sender, { id, error: '檔案太大（超過 ' + XHR.maxBytes + ' bytes）' }, 'toobig'); }
        parts.push(value);
      }
      const all = new Uint8Array(n);
      let o = 0;
      for (const p of parts) { all.set(p, o); o += p.byteLength; }
      buf = all.buffer;
    }
    const hdr = [...res.headers].map(([k, v]) => k + ': ' + v).join('\r\n');
    reply(sender, { id, status: res.status, statusText: res.statusText, headers: hdr, finalUrl: res.url || u.href, body: buf });
  } catch (e) {
    reply(sender, { id, error: timedOut ? '逾時' : (ac.signal.aborted ? '已取消' : '網路錯誤：' + String(e && e.message || e).slice(0, 120)), timeout: timedOut });
  } finally {
    clearTimeout(timer);
    xhrInflight.delete(key);
    refByMarker.delete(marker);
  }
}

// 只處理「自己 background 發的請求」（tabId -1、來自自己的擴充網址）：拿掉內部記號、填 Referer
const ownRequest = d => d.tabId === -1 && String(d.originUrl || d.documentUrl || '').startsWith(browser.runtime.getURL(''));
function onSendHeaders(d) {
  stats.wr++;
  if (!ownRequest(d)) return {};
  const hs = d.requestHeaders || [];
  let ref = refByRequest.get(d.requestId);
  const i = hs.findIndex(x => x.name.toLowerCase() === 'x-vh-req');
  if (i >= 0) {
    ref = refByMarker.get(hs[i].value);
    hs.splice(i, 1);
    if (ref !== undefined) {
      refByRequest.set(d.requestId, ref);
      if (refByRequest.size > 500) refByRequest.delete(refByRequest.keys().next().value);
    }
  }
  if (ref === undefined) return { requestHeaders: hs };
  for (let k = hs.length - 1; k >= 0; k--) if (hs[k].name.toLowerCase() === 'referer') hs.splice(k, 1);
  if (ref) hs.push({ name: 'Referer', value: ref });
  return { requestHeaders: hs };
}
const forgetRequest = d => { refByRequest.delete(d.requestId); };
// tabId: -1＝只看「不屬於任何分頁」的請求（就是自己 background 發的）；網頁自己的請求（圖片、影片片段）完全不經過這裡，
// 不會因為擴充變慢（P2-4 實機：Pornhub 頁面要 1～2 分鐘才載完，先排除這個可能）
function installWebRequest() {
  const filter = { urls: allHosts().map(h => '*://*.' + h + '/*'), tabId: -1 };
  browser.webRequest.onBeforeSendHeaders.addListener(onSendHeaders, filter, ['blocking', 'requestHeaders']);
  browser.webRequest.onCompleted.addListener(forgetRequest, filter);
  browser.webRequest.onErrorOccurred.addListener(forgetRequest, filter);
}

// ---- GM_download（P2-5d，docs/mobile/03 §4.4）----
// 流程：相容層送 dl → 這裡照網址規則檢查 → download.request 給 App（原生再檢查一次、跳確認畫面）
//   → App 用長連線告訴我們使用者的決定 → 確認分頁還在同一頁 → 登記「這個分頁＋這一個網址、只一次」
//   → 叫那一頁的 relay 點連結（瀏覽器自己下載：帶網站 Cookie、自己的 Referer）
//   → webRequest 只對那一個回應補 Content-Disposition: attachment（GeckoView 才會交給 App 存，不是在分頁裡播）
//   → 轉址每一次都重新檢查（最多 5 次）；伺服器 IP 不是公開位址就中止 → App 存檔、回報進度與結果 → 送回發出請求的分頁
const DL = { askMs: 120000, armMs: 30000, maxRedirects: 5, nativeMs: 5000, perTab: 3 };
const dls = new Map();                           // id（32 hex，這裡產生）→ 一筆下載
const randHex = n => [...crypto.getRandomValues(new Uint8Array(n))].map(b => b.toString(16).padStart(2, '0')).join('');
// 開頭的點和空白要一起拿掉（「. . . 標題」只拿掉第一個點，剩下的還是「.」開頭，App 會拒絕）
const dlName = n => String(n || '').replace(/[\\/:*?"<>|\u0000-\u001f\u007f]/g, '_').replace(/^[.\s]+/, '').slice(0, 120).trim() || 'video.mp4';
const DL_TEXT = {
  BUSY: '已經有一個下載在等你確認', RATE: '下載太頻繁，等一分鐘再試', REPLAY: '重複的下載要求', STALE: '要求過期了，再按一次下載',
  NET_OTHER_SITE: '影片不在這個網站的伺服器上', NET_PAGE_NOT_SITE: '這個網站不支援下載', HTTP_STATUS: '網站沒有給檔案（狀態碼不對）',
  BAD_TYPE: '網站回的不是影片', TOO_SMALL: '檔案太小，不像影片（可能是錯誤頁）', SIZE_MISMATCH: '檔案大小跟查到的不一樣',
  HLS_OLD: 'HLS_OLD',                              // 腳本認這個代碼：舊方式存不了切片影片，改在網頁裡下載（P4-4）
  SAVE_FAILED: '存檔失敗', NO_BODY: '網站沒有給內容', native: 'App 沒有回應',
};
const dlText = code => DL_TEXT[code] || (/^(NET_|not-|host-|site-|port|ip|credentials|bad-url)/.test(String(code)) ? '這個網址不能下載（' + code + '）' : '下載失敗（' + String(code).slice(0, 40) + '）');
function dlPolicy(url, pageUrl) {
  const fb = cfg.xhr.feedback;
  if (fb && hostOf(url) === fb.host) return 'host-not-allowed';
  return xhrPolicy({ url, method: 'GET' }, pageUrl);
}
// 公開網路位址才算（跟原生 UrlGuard.ipIsPublic、nexus/net/guard.py 同一份測試案例 nexus/net/guard_cases.json）
function ipIsPublic(ip) {
  let s = String(ip || '').split('%')[0];
  const v4 = t => { const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(t); if (!m) return null;
    const b = m.slice(1).map(Number); return b.every((x, i) => x <= 255 && String(x) === m[i + 1]) ? b : null; };
  const in4 = (b, net, bits) => { const n = net.split('.').map(Number); let k = bits;
    for (let i = 0; i < 4 && k > 0; i++, k -= 8) { const mask = k >= 8 ? 255 : (0xff << (8 - k)) & 255; if ((b[i] & mask) !== (n[i] & mask)) return false; } return true; };
  const pub4 = b => ![['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12],
    ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.88.99.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24],
    ['203.0.113.0', 24], ['224.0.0.0', 4], ['240.0.0.0', 4]].some(([n, k]) => in4(b, n, k));
  let b4 = v4(s);
  if (b4) return pub4(b4);
  if (!s.includes(':') || s.length > 45 || !/^[0-9a-fA-F:.]+$/.test(s)) return false;
  let tail = null;
  const lc = s.lastIndexOf(':');
  if (s.slice(lc + 1).includes('.')) { tail = v4(s.slice(lc + 1)); if (!tail) return false; s = s.slice(0, lc + 1) + '0:0'; }
  if (s.split('::').length > 2) return false;
  const g = p => (p ? p.split(':') : []);
  let parts;
  if (s.includes('::')) { const [l, r] = s.split('::'); const L = g(l), R = g(r); if (L.length + R.length > 7) return false;
    parts = L.concat(Array(8 - L.length - R.length).fill('0'), R); } else parts = g(s);
  if (parts.length !== 8 || parts.some(p => !/^[0-9a-fA-F]{1,4}$/.test(p))) return false;
  const w = parts.map(p => parseInt(p, 16));
  if (tail) { w[6] = tail[0] * 256 + tail[1]; w[7] = tail[2] * 256 + tail[3]; }
  if (w.slice(0, 5).every(x => x === 0) && w[5] === 0xffff) return pub4([w[6] >> 8, w[6] & 255, w[7] >> 8, w[7] & 255]);
  const pre = (bits, ...ws) => { let k = bits; for (let i = 0; k > 0; i++, k -= 16) { const mask = k >= 16 ? 0xffff : (0xffff << (16 - k)) & 0xffff;
    if ((w[i] & mask) !== ((ws[i] || 0) & mask)) return false; } return true; };
  if (w.every(x => x === 0)) return false;                                        // ::
  if (w.slice(0, 7).every(x => x === 0) && w[7] === 1) return false;              // ::1
  return !(pre(48, 0x64, 0xff9b, 1) || pre(64, 0x100) || pre(23, 0x2001) || pre(32, 0x2001, 0xdb8) || pre(16, 0x2002) ||
           pre(7, 0xfc00) || pre(10, 0xfe80) || pre(8, 0xff00));
}
const dlToTab = (d, msg) => browser.tabs.sendMessage(d.tab, Object.assign({ id: d.sid }, msg), { frameId: 0 }).catch(() => {});
function dlDisarm(d) {
  clearTimeout(d.timer); clearTimeout(d.armTimer);
  try { if (d.onHdr) browser.webRequest.onHeadersReceived.removeListener(d.onHdr); } catch (e) {}
  try { if (d.onStart) browser.webRequest.onResponseStarted.removeListener(d.onStart); } catch (e) {}
  try { if (d.onUpd) browser.tabs.onUpdated.removeListener(d.onUpd); } catch (e) {}
  d.onHdr = d.onStart = d.onUpd = null;
}
function dlFinish(id, ok, error, quiet) {
  const d = dls.get(id);
  if (!d) return;
  console.log('[VHdl] finish', ok ? 'ok' : 'fail', d.state, String(error || '').slice(0, 60));
  dlDisarm(d); dls.delete(id);
  stats.dl[ok ? 'ok' : 'fail'] = (stats.dl[ok ? 'ok' : 'fail'] || 0) + 1;
  if (!quiet) dlToTab(d, { t: 'dl.done', ok: !!ok, error: ok ? '' : String(error || '下載失敗') });
}
const nativeCall = msg => Promise.race([tellApp(msg), sleep(DL.nativeMs).then(() => null)])
  .then(r => { if (typeof r === 'string') { try { return JSON.parse(r); } catch (e) { return null; } } return r; });

async function dlRequest(m, sender) {
  const tab = sender.tab.id;
  const sid = Number(m.id);
  const reply = (d, error) => { dlToTab(d, { t: 'dl.done', ok: false, error }); return { ok: false }; };
  if (sender.frameId !== 0 || !Number.isInteger(sid) || sid < 1 || typeof m.url !== 'string' || m.url.length > 2048) return reject('dl', m, sender);
  const why = dlPolicy(m.url, sender.url);
  if (why) return reply({ tab, sid }, dlText(why));
  if ([...dls.values()].filter(x => x.tab === tab && x.state !== 'native').length >= DL.perTab) return reply({ tab, sid }, '這個分頁的下載太多了');
  const id = randHex(16);
  const d = { id, tab, sid, url: m.url, cur: m.url, pageUrl: stripHash(sender.url), state: 'ask', redirects: 0 };
  dls.set(id, d);
  const req = { action: 'download.request', id, tabId: tab, frameId: 0, pageUrl: d.pageUrl, url: m.url, name: dlName(m.name), ts: Date.now() };
  if (Number.isInteger(m.size) && m.size > 0) req.size = m.size;
  const r = await nativeCall(req);
  if (!r || !r.ok) { dlFinish(id, false, dlText((r && r.error) || 'native')); return { ok: false }; }
  d.timer = setTimeout(() => dlFinish(id, false, '確認畫面太久沒回應'), DL.askMs);
  return { ok: true };
}

function dlArm(d) {
  d.state = 'armed';
  const filter = { urls: allHosts().map(h => '*://*.' + h + '/*'), tabId: d.tab, types: ['main_frame'] };
  d.onHdr = det => dlHeaders(d, det);
  d.onStart = det => {
    if (det.url !== d.cur) return;
    try { browser.webRequest.onResponseStarted.removeListener(d.onStart); } catch (e) {}
    d.onStart = null;
    if (det.ip && !ipIsPublic(det.ip)) {                       // 寫檔前中止（App 刪掉半成品）
      try { if (port) port.postMessage({ type: 'download.abort', id: d.id }); } catch (e) {}
      dlFinish(d.id, false, '影片伺服器的位址不安全，已中止');
    }
  };
  // 補標頭沒對上 → 分頁會被導去直接播影片（07 §2-2）→ 回上一頁＋告訴腳本
  d.onUpd = (tabId, info) => {
    if (tabId !== d.tab || !info.url || d.state !== 'armed' || stripHash(info.url) !== stripHash(d.cur)) return;
    try { browser.tabs.goBack(d.tab); } catch (e) {}
    dlFinish(d.id, false, '下載沒有開始（網頁被導去播放影片，已回上一頁）');
  };
  browser.webRequest.onHeadersReceived.addListener(d.onHdr, filter, ['blocking', 'responseHeaders']);
  browser.webRequest.onResponseStarted.addListener(d.onStart, filter);
  browser.tabs.onUpdated.addListener(d.onUpd);
  d.armTimer = setTimeout(() => { if (d.state === 'armed') dlFinish(d.id, false, '下載沒有開始（逾時）'); }, DL.armMs);
}

function dlHeaders(d, det) {
  console.log('[VHdl] headers', hostOf(det.url), det.statusCode, det.url === d.cur ? 'match' : 'other', d.state);   // 手機上看 adb logcat（只記網域）
  if (det.url !== d.cur || d.state !== 'armed') return {};
  const hs = det.responseHeaders || [];
  const st = det.statusCode;
  if (st >= 300 && st < 400) {
    const loc = (hs.find(h => h.name.toLowerCase() === 'location') || {}).value;
    let next = null;
    try { next = new URL(loc, det.url).href; } catch (e) {}
    if (!next || ++d.redirects > DL.maxRedirects || dlPolicy(next, d.pageUrl)) {
      dlFinish(d.id, false, next ? '影片轉到不允許的地方，已停止' : '轉址格式不對');
      return { cancel: true };
    }
    d.cur = next;
    return {};
  }
  if (st < 200 || st >= 300) { dlFinish(d.id, false, dlText('HTTP_STATUS') + '（' + st + '）'); return { cancel: true }; }
  if (det.ip && !ipIsPublic(det.ip)) { dlFinish(d.id, false, '影片伺服器的位址不安全，已中止'); return { cancel: true }; }
  const out = hs.filter(h => h.name.toLowerCase() !== 'content-disposition');
  out.push({ name: 'Content-Disposition', value: 'attachment' });
  d.state = 'saving';
  try { browser.webRequest.onHeadersReceived.removeListener(d.onHdr); } catch (e) {}
  d.onHdr = null;
  clearTimeout(d.armTimer);
  dlToTab(d, { t: 'dl.progress', loaded: 0, total: 0 });
  return { responseHeaders: out };
}

async function dlDecision(m) {
  const d = dls.get(String(m.id));
  if (!d || d.state !== 'ask') return;
  clearTimeout(d.timer);
  if (!m.ok) return dlFinish(d.id, false, '已取消');
  let t = null;
  try { t = await browser.tabs.get(d.tab); } catch (e) {}
  if (!t || normUrl(t.url) !== normUrl(d.pageUrl)) return dlFinish(d.id, false, '分頁已經換頁，沒有下載');   // 07 §2-3
  dlArm(d);
  const r = await browser.tabs.sendMessage(d.tab, { t: 'dl.go', url: d.url, page: d.pageUrl }, { frameId: 0 }).catch(() => null);
  console.log('[VHdl] go', r ? (r.ok ? 'sent' : 'page-changed') : 'no-reply');
  if (r && r.prevented) stats.dl.prevented = (stats.dl.prevented || 0) + 1;
  if (!r || !r.ok) dlFinish(d.id, false, '頁面已經換了，沒有下載');
  else if (r.prevented) dlFinish(d.id, false, '點擊被網頁攔下，沒有下載');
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
const stats = { rx: {}, rej: {}, lastRej: null, relay: null, xhr: {}, dl: {}, dup: 0, wr: 0 };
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
  if (m.t === 'stat') { if (top && Number.isInteger(m.dup) && m.dup > 0 && m.dup < 100) stats.dup += m.dup; return { ok: true }; }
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
  if (m.t === 'xhr') { doXhr(m, sender); return { ok: true }; }           // 結果另外用 xhr.done 送回去
  if (m.t === 'dl') return dlRequest(m, sender);                          // 結果另外用 dl.progress／dl.done 送回去
  if (m.t === 'xhr.abort') { const ac = xhrInflight.get(tab + ':' + Number(m.id)); if (ac) ac.abort(); return { ok: true }; }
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
browser.tabs.onRemoved.addListener(tab => {
  menus.delete(tab); clipTimes.delete(tab); hsReq.delete(tab);
  for (const d of [...dls.values()]) if (d.tab === tab && d.state !== 'saving') dlFinish(d.id, false, '', true);   // 還沒開始存的取消；存檔中的讓 App 存完
  for (const [k, ac] of xhrInflight) if (k.startsWith(tab + ':')) ac.abort();     // 分頁關了，還在跑的請求都停掉
});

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
      if (p.tab != null) {                         // 問那一頁的 relay 現在的狀態（最多等 300ms，問不到就用載入時記的）
        const d = await Promise.race([browser.tabs.sendMessage(p.tab, { t: 'diag?' }, { frameId: 0 }).catch(() => null), sleep(300).then(() => null)]);
        if (d && typeof d === 'object') stats.relay = Object.assign({ tab: p.tab, fresh: true }, d);
      }
      console.log('[VHPort] bg tx', m.req, 'names=' + (e ? e.names.length : 0), p.how, 'menus=' + menus.size);
      // GeckoView 傳給 App 的訊息只能是簡單的形狀（P2-3 實機：陣列裡放陣列 → 整則被丟掉「Invalid event data property」）
      // → 診斷資料一律先轉成一段文字
      port.postMessage({ type: 'menu.list', req: m.req, tabId: e ? p.tab : -1, names: e ? e.names : [], how: p.how, ms: Date.now() - t0,
                         dbg: JSON.stringify({ active: p.active, menuTabs: [...menus.keys()], hs: Object.fromEntries(hsReq),
                                               rx: stats.rx, rej: stats.rej, lastRej: stats.lastRej, relay: stats.relay, portRx: stats.portRx,
                                               xhr: stats.xhr, dl: stats.dl, dup: stats.dup, wr: stats.wr }) });
    } else if (m.type === 'download.decision') {
      await dlDecision(m);
    } else if (m.type === 'download.native') {                 // P3-5b：App 自己在背景下載，網頁不用動，只等進度和結果
      const d = dls.get(String(m.id));
      if (d && d.state === 'ask') { clearTimeout(d.timer); d.state = 'native'; }
    } else if (m.type === 'download.progress') {
      const d = dls.get(String(m.id));
      if (d) dlToTab(d, { t: 'dl.progress', loaded: Number(m.bytes) || 0, total: Number(m.total) > 0 ? Number(m.total) : 0 });
    } else if (m.type === 'download.done') {
      const d = dls.get(String(m.id));
      if (d) dlFinish(d.id, !!m.ok, m.ok ? '' : (typeof m.text === 'string' && m.text ? m.text.slice(0, 80) : dlText(String(m.why || 'SAVE_FAILED'))));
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
    installWebRequest();
    await register();
  } catch (e) { error = String(e); }
  await tellApp({ action: 'ext.ready', ok: !error, version: browser.runtime.getManifest().version,
                  matches: cfg ? cfg.matches.length : 0, ms: Date.now() - started, error });
  connect();
})();

// 給自動測試用（不會被網頁叫到：網頁沒有擴充 API）
if (typeof globalThis.__VH_TEST__ === 'object') Object.assign(globalThis.__VH_TEST__, { snapshotCode, onContent, hostOk, onPort, connect, xhrPolicy, onSendHeaders, refByMarker, setCfg: c => { cfg = c; },
  ipIsPublic, dlPolicy, dlName, dls, dlHeaders, dlDecision, onPortMsg: m => onPort(m) });
