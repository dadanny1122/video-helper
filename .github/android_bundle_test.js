// Android 內建擴充打包結果測試（P2-2，docs/mobile/03 §6 L1）
// 用 Playwright（Chromium）模擬「background 動態註冊：設定快照＋page-bundle.js」在網頁程式之前執行：
// - 快照同步讀得到（開了「分頁偽裝」→ 標題變「未命名文件」）
// - 祕密（配對密碼、回饋代碼）不會進快照
// - 網頁看不到 GM_*、快照、設定物件
// - 只在腳本宣告的網站跑（@match、@include 已知網域）
// 用法：node .github/android_bundle_test.js android/app/src/gecko/assets/videohelper
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { chromium } = require('playwright');

const dir = process.argv[2] || 'android/app/src/gecko/assets/videohelper';
const bundle = fs.readFileSync(path.join(dir, 'page-bundle.js'), 'utf8');
const cfg = JSON.parse(fs.readFileSync(path.join(dir, 'config.json'), 'utf8'));
const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'manifest.json'), 'utf8'));
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

// 1. background 的快照程式碼（在 Node 裡載入 background.js，假的 browser 物件）
const T = {};
const sandbox = { globalThis: null, __VH_TEST__: T, URL, fetch: (u, i) => (T.fetchImpl ? T.fetchImpl(u, i) : new Promise(() => {})),
  setTimeout, clearTimeout, console, AbortController, Uint8Array, ArrayBuffer, Response, Headers,
  crypto: require('crypto').webcrypto,
  browser: { runtime: { id: 'video-helper@app', getManifest: () => manifest, getURL: x => 'moz-extension://vh/' + x, onMessage: { addListener() {} },
                        sendNativeMessage: (app, m) => { T.native.push(m); return Promise.resolve(T.nativeReply ? T.nativeReply(m) : '{"ok":true}'); }, connectNative() { const q = { posted: [], onMessage: { addListener(f) { q.rx = f; } }, onDisconnect: { addListener() {} }, postMessage(o) { q.posted.push(o); } }; T.port = q; return q; } },
             tabs: { onRemoved: { addListener() {} }, query: () => Promise.resolve([]),
                     sendMessage: (tab, m) => { T.tabMsgs.push({ tab, m }); return Promise.resolve(m.t === 'dl.go' ? (T.goReply || { ok: true }) : undefined); },
                     get: id => Promise.resolve({ id, url: T.tabUrl }), goBack: id => { T.wentBack = id; },
                     onUpdated: { addListener(f) { T.upd.add(f); }, removeListener(f) { T.upd.delete(f); } } },
             webRequest: { onBeforeSendHeaders: { addListener() {} }, onCompleted: { addListener() {} }, onErrorOccurred: { addListener() {} },
                           onHeadersReceived: { addListener(f, filter, extra) { T.hdr.set(f, { filter, extra }); }, removeListener(f) { T.hdr.delete(f); } },
                           onResponseStarted: { addListener(f, filter) { T.started.set(f, filter); }, removeListener(f) { T.started.delete(f); } } },
             storage: { local: { get: () => Promise.resolve({}), set: o => { T.stored = o; return Promise.resolve(); } } },
             contentScripts: { register: o => { T.regs.push(o); return Promise.resolve({ unregister() {} }); } } } };
T.native = []; T.regs = []; T.tabMsgs = []; T.hdr = new Map(); T.started = new Map(); T.upd = new Set();
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync(path.join(dir, 'background.js'), 'utf8'), sandbox);
const KEY = 'a'.repeat(64);
const snap = T.snapshotCode({ settings: { disguise: true }, bridgeToken: 'SECRET-PAIR', fb_tokens: ['SECRET-FB'], mobile_mode: 'auto' }, KEY);
ok(!/SECRET/.test(snap), '快照不含祕密（bridgeToken、fb_tokens）');
ok(/disguise/.test(snap) && /mobile_mode/.test(snap) && snap.includes(KEY), '快照含一般設定和握手密語');

// 2. 打包內容
ok(manifest.version === cfg.fullVersion && /^\d+\.\d+\.\d+\.\d+$/.test(manifest.version), `manifest 版本 ${manifest.version}`);
ok(cfg.matches.every(m => manifest.permissions.includes(m)), `網站權限＝腳本的網站（${cfg.matches.length} 個）`);
ok(!manifest.permissions.includes('<all_urls>') && !manifest.permissions.includes('*://*/*'), '沒有「所有網站」權限');
ok(bundle.indexOf('const GM_info') < bundle.indexOf('// ==UserScript=='), '相容層在腳本前面');

// background 收訊息的檢查（sender 由瀏覽器給，這裡模擬）
const bg = async () => {
  T.setCfg(cfg);
  const S = (url, frameId = 0) => ({ id: 'video-helper@app', tab: { id: 7 }, frameId, url });
  const ph = 'https://www.pornhub.com/view_video.php?viewkey=x';
  ok((await T.onContent({ t: 'hs' }, S(ph))).key && (await T.onContent({ t: 'hs' }, S(ph))).key.length === 64, 'background：自己的網站拿得到握手密語');
  ok(!(await T.onContent({ t: 'hs' }, S('https://evil.example/'))).key, 'background：不在清單的網站拿不到密語');
  ok(!(await T.onContent({ t: 'hs' }, { id: 'other@ext', tab: { id: 7 }, frameId: 0, url: ph })).key, 'background：別的擴充送的不理');
  ok((await T.onContent({ t: 'set', k: 'lang', v: '"en"' }, S(ph))).ok && T.stored && T.stored.gm.lang === 'en', 'background：存設定');
  ok(T.regs.length > 0 && T.regs[T.regs.length - 1].js[0].code.includes('"lang":"en"'), 'background：存設定後快照立刻換新');
  ok(!(await T.onContent({ t: 'set', k: 'bridgeToken', v: '"x"' }, S(ph))).ok, 'background：祕密的鍵不收');
  ok(!(await T.onContent({ t: 'set', k: 'x', v: 'x'.repeat(300000) }, S(ph))).ok, 'background：太大的值不收');
  ok(!(await T.onContent({ t: 'set', k: 'x', v: '{bad' }, S(ph))).ok, 'background：不是 JSON 不收');
  ok(!(await T.onContent({ t: 'menu', names: ['a'] }, S(ph, 3))).ok, 'background：iframe 的選單不收');
  ok((await T.onContent({ t: 'menu', names: ['a', 'b'] }, S(ph))).ok, 'background：最上層的選單收');
  let okClip = 0;
  for (let i = 0; i < 35; i++) if ((await T.onContent({ t: 'clip', text: 'hi' }, S(ph))).ok) okClip++;
  const nClip = T.native.filter(m => m.action === 'clipboard.set').length;
  ok(okClip === 30 && nClip === 30, `background：剪貼簿每分鐘最多 30 次（實際 ${okClip}、送給 App ${nClip}）`);
  ok(!(await T.onContent({ t: 'clip', text: 'x'.repeat(20000) }, { ...S(ph), tab: { id: 8 } })).ok, 'background：剪貼簿太長不收');
};

// relay 單元測試（Node 模擬 Firefox 的 exportFunction／cloneInto）：亂來的呼叫不能害真正的相容層握不到手
// GeckoView 能傳給 App 的訊息形狀（GeckoBundle）：陣列裡不能放陣列、同一個陣列不能混不同型別
// （P2-3 實機：回覆裡有一個「陣列的陣列」→ GeckoView 整則丟掉，App 只看到「5 秒沒回應」）
function bundleProblem(v, path = '') {
  if (v === null || ['string', 'number', 'boolean'].includes(typeof v)) return null;
  if (Array.isArray(v)) {
    if (v.some(Array.isArray)) return path + '：陣列裡放陣列';
    const kinds = new Set(v.map(x => (x === null ? 'null' : typeof x)));
    kinds.delete('null');
    if (kinds.size > 1) return path + '：陣列混了不同型別 ' + [...kinds].join('/');
    for (let i = 0; i < v.length; i++) { const p = bundleProblem(v[i], path + '[' + i + ']'); if (p) return p; }
    return null;
  }
  if (typeof v === 'object') {
    for (const [k, x] of Object.entries(v)) { if (x === undefined) continue; const p = bundleProblem(x, path + '.' + k); if (p) return p; }
    return null;
  }
  return path + '：不支援的型別 ' + typeof v;
}
const portTest = async () => {
  T.connect();
  const q = T.port;
  ok(q && q.posted.some(m => m.type === 'hello'), 'background：開長連線並打招呼');
  await T.onContent({ t: 'menu', names: ['a', 'b'] }, { id: 'video-helper@app', tab: { id: 9 }, frameId: 0, url: 'https://www.xvideos.com/' });
  await T.onContent({ t: 'hs' }, { id: 'video-helper@app', tab: { id: 9 }, frameId: 0, url: 'https://www.xvideos.com/' });
  await q.rx({ type: 'menu.get', url: 'https://www.xvideos.com', req: 5 });
  const r = q.posted.find(m => m.type === 'menu.list' && m.req === 5);
  ok(r && r.tabId === 9 && r.names.length === 2 && r.how === 'url', `background：App 問選單 → 用網址找到分頁（${r && r.how}）`);
  const bad = q.posted.concat(T.native).map(m => bundleProblem(m, m.type || m.action)).filter(Boolean);
  ok(bad.length === 0, '送給 App 的每一則都是 GeckoView 傳得了的形狀' + (bad.length ? '：' + bad.join('；') : ''));
};

// GM_xmlhttpRequest 的規則與流程（P2-4）
const xhrTest = async () => {
  T.setCfg(cfg);
  const P = (url, method = 'GET', page = 'https://www.pornhub.com/view_video.php?viewkey=x') => T.xhrPolicy({ url, method }, page);
  ok(P('https://ev.phncdn.com/v/240.mp4') === null && P('https://ev.phncdn.com/v/240.mp4', 'HEAD') === null, 'xhr 規則：Pornhub 網頁 → 自己的影音網域 phncdn.com 可以');
  ok(P('https://www.pornhub.com/video/get_media?s=x') === null, 'xhr 規則：自己的網頁網域可以（畫質清單）');
  const deny = {
    'http 不行': ['http://ev.phncdn.com/x.mp4'], '別的網站不行': ['https://evil.example/x'], '別的下載網站的網域也不行': ['https://xvideos-cdn.com/x.mp4'],
    '指定連接埠不行': ['https://ev.phncdn.com:8443/x'], 'IP 網址不行': ['https://1.2.3.4/x'], '電腦版（127.0.0.1）不行': ['http://127.0.0.1:47321/ping'],
    '網址帶帳密不行': ['https://u:p@ev.phncdn.com/x'], '影音網域只能讀（POST 不行）': ['https://ev.phncdn.com/x', 'POST'],
    '意見回饋只能 POST': ['https://vh-discord.dadanny1122.workers.dev/feedback', 'GET'], '意見回饋只能送到 /feedback': ['https://vh-discord.dadanny1122.workers.dev/other', 'POST'],
  };
  for (const [name, [u, m]] of Object.entries(deny)) ok(P(u, m) !== null, `xhr 規則：${name}（${P(u, m)}）`);
  ok(P('https://ev.phncdn.com/x', 'GET', 'https://missav.ws/abc') === 'site-no-xhr', 'xhr 規則：只擋廣告的網站（MissAV）不准發請求');
  ok(P('https://vh-discord.dadanny1122.workers.dev/feedback', 'POST', 'https://missav.ws/abc') === null, 'xhr 規則：意見回饋從哪個網站都能送');

  const S = { id: 'video-helper@app', tab: { id: 21 }, frameId: 0, url: 'https://www.pornhub.com/view_video.php?viewkey=x#t=1' };
  let seen = null, hdrs = null;
  T.fetchImpl = (u, init) => {
    seen = { u, init };
    hdrs = T.onSendHeaders({ tabId: -1, originUrl: 'moz-extension://vh/_generated_background_page.html', requestId: 'r1',
      requestHeaders: Object.entries(init.headers).map(([name, value]) => ({ name, value })).concat([{ name: 'Referer', value: 'moz-extension://vh/' }]) });
    return Promise.resolve(new Response(new Uint8Array([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, 1, 2]), { status: 206, headers: { 'content-type': 'video/mp4' } }));
  };
  T.tabMsgs.length = 0;
  await T.onContent({ t: 'xhr', id: 1, method: 'GET', url: 'https://ev.phncdn.com/v/240.mp4', responseType: 'arraybuffer',
                      headers: { Range: 'bytes=0-9', Referer: 'https://evil.example/', Cookie: 'x=1', Origin: 'https://evil.example' } }, S);
  await new Promise(r => setTimeout(r, 30));
  const sent = Object.keys(seen.init.headers).filter(k => k !== 'x-vh-req');
  ok(JSON.stringify(sent) === '["range"]', `xhr：網頁給的 Referer／Cookie／Origin 都不送，只留 Range（${sent}）`);
  ok(seen.init.credentials === 'include', 'xhr：帶網站自己的 Cookie（瀏覽器的，不是網頁給的）');
  const ref = (hdrs.requestHeaders || []).filter(h => h.name.toLowerCase() === 'referer').map(h => h.value);
  ok(ref.length === 1 && ref[0] === 'https://www.pornhub.com/view_video.php?viewkey=x', `xhr：Referer 由擴充用分頁網址填（${ref}）`);
  ok(!(hdrs.requestHeaders || []).some(h => h.name.toLowerCase() === 'x-vh-req'), 'xhr：內部記號不會送出去');
  const done = T.tabMsgs.find(x => x.m.t === 'xhr.done' && x.m.id === 1);
  ok(done && done.tab === 21 && done.m.status === 206 && done.m.body.byteLength === 10 && /content-type: video\/mp4/.test(done.m.headers),
     'xhr：結果只送回發出請求的那個分頁（狀態、標頭、10 bytes）');
  const outsider = T.onSendHeaders({ tabId: 3, originUrl: 'https://www.pornhub.com/', requestId: 'r9', requestHeaders: [{ name: 'Referer', value: 'https://www.pornhub.com/' }] });
  ok(JSON.stringify(outsider) === '{}', 'xhr：網頁自己的請求不碰（webRequest 只改自己 background 發的）');

  const run = async (msg, impl) => { T.fetchImpl = impl; T.tabMsgs.length = 0; await T.onContent(msg, S); await new Promise(r => setTimeout(r, 30)); return (T.tabMsgs.find(x => x.m.t === 'xhr.done') || {}).m || {}; };
  let r = await run({ t: 'xhr', id: 2, url: 'https://evil.example/x' }, () => { throw new Error('不該送出'); });
  ok(r.denied && /host-not-allowed/.test(r.error), 'xhr：不允許的網址根本不送出、直接回錯誤');
  r = await run({ t: 'xhr', id: 3, url: 'https://ev.phncdn.com/big.mp4' }, () => Promise.resolve(new Response('x', { headers: { 'content-length': String(100 * 1024 * 1024) } })));
  ok(/太大/.test(r.error || ''), 'xhr：超過 64MB 不收');
  r = await run({ t: 'xhr', id: 31, method: 'HEAD', url: 'https://ev.phncdn.com/big.mp4' },
                () => Promise.resolve(new Response(null, { status: 200, headers: { 'content-length': String(400 * 1024 * 1024) } })));
  ok(!r.error && r.status === 200 && /content-length: 419430400/.test(r.headers || ''), `xhr：HEAD 問大檔案（400MB）的大小照實回答（P2-4 實機）（${r.error || 'OK'}）`);
  r = await run({ t: 'xhr', id: 4, url: 'https://ev.phncdn.com/r' }, () => Promise.resolve({ url: 'https://evil.example/landing', status: 200, statusText: '', headers: new Headers(), body: null }));
  ok(/轉址/.test(r.error || ''), 'xhr：被轉址到別的網站 → 結果不交給網頁');
  let fb = null;
  r = await run({ t: 'xhr', id: 5, method: 'POST', url: 'https://vh-discord.dadanny1122.workers.dev/feedback', data: '{"text":"hi"}', headers: { 'Content-Type': 'application/json' } },
                (u, init) => { fb = init; return Promise.resolve(new Response('{"ok":true}', { status: 200 })); });
  ok(r.status === 200 && fb.credentials === 'omit' && fb.body === '{"text":"hi"}' && fb.headers['content-type'] === 'application/json', 'xhr：意見回饋 POST 可以，而且不帶任何 Cookie');
  T.fetchImpl = () => new Promise(() => {});
  T.tabMsgs.length = 0;
  for (let i = 0; i < 9; i++) await T.onContent({ t: 'xhr', id: 100 + i, url: 'https://ev.phncdn.com/slow' + i }, { ...S, tab: { id: 22 } });
  await new Promise(r2 => setTimeout(r2, 30));
  ok(T.tabMsgs.some(x => x.m.id === 108 && /同時太多/.test(x.m.error || '')), 'xhr：同一個分頁最多同時 8 個請求');
  T.fetchImpl = null;
};

// GM_download（P2-5d，docs/mobile/03 §4.4）：網址規則、送給 App 的形狀、確認後補標頭、轉址／IP 檢查、結果只回發出請求的分頁
const dlTest = async () => {
  T.setCfg(cfg);
  const cases = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'nexus', 'net', 'guard_cases.json'), 'utf8'));
  const badIp = cases.ip.filter(c => T.ipIsPublic(c.ip) !== c.public).map(c => c.ip);
  ok(badIp.length === 0, `dl：公開 IP 判斷跟 guard.py／UrlGuard.kt 共用的 ${cases.ip.length} 個案例一樣` + (badIp.length ? '（不符：' + badIp.join('、') + '）' : ''));
  const PG = 'https://www.pornhub.com/view_video.php?viewkey=x';
  ok(T.dlPolicy('https://ev.phncdn.com/v/240.mp4', PG) === null, 'dl 規則：Pornhub 分頁 → phncdn.com 可以');
  for (const u of ['https://evil.example/x.mp4', 'https://mp4.xvideos-cdn.com/x.mp4', 'http://ev.phncdn.com/x.mp4', 'https://127.0.0.1/x.mp4', 'https://vh-discord.dadanny1122.workers.dev/feedback'])
    ok(T.dlPolicy(u, PG) !== null, `dl 規則：${u} 不行（${T.dlPolicy(u, PG)}）`);
  ok(T.dlName('../a\nb') === '_a_b' && T.dlName('') === 'video.mp4' && T.dlName('x'.repeat(300)).length === 120, 'dl：檔名清理（路徑、控制字元、空的、太長）');
  // 開頭的點和空白要一起拿掉：App 不收「.」開頭的檔名（DownloadPolicy.nameOk），留著就不能下載
  ok(T.dlName('. . . 標題.mp4') === '標題.mp4' && T.dlName(' .3000.. a.mp4') === 'a.mp4' && T.dlName('. . .') === 'video.mp4', `dl：標題開頭是「. . .」（${T.dlName('. . . 標題.mp4')}）`);

  const S = { id: 'video-helper@app', tab: { id: 31 }, frameId: 0, url: PG + '#t=5' };
  const last = () => T.native[T.native.length - 1];
  const toTab = t => T.tabMsgs.filter(x => x.m.t === t);
  T.connect();
  T.native.length = 0; T.tabMsgs.length = 0;
  T.nativeReply = m => JSON.stringify(m.action === 'download.request' ? { ok: true, pending: true, id: m.id } : { ok: true });
  await T.onContent({ t: 'dl', id: 1, url: 'https://ev.phncdn.com/v/240.mp4?h=1', name: 'a.mp4', size: 86790356, headers: { Referer: 'https://evil/' } }, S);
  const rq = last();
  const keys = Object.keys(rq || {}).sort().join(',');
  ok(rq && rq.action === 'download.request' && keys === 'action,frameId,id,name,pageUrl,size,tabId,ts,url', `dl：送給 App 的欄位固定、不含 referer（${keys}）`);
  ok(rq && /^[0-9a-f]{32}$/.test(rq.id) && rq.tabId === 31 && rq.frameId === 0 && rq.pageUrl === PG && rq.size === 86790356, 'dl：id 由擴充產生、分頁和網址用瀏覽器給的 sender（去掉 #）');
  const id = rq.id;

  T.native.length = 0;
  await T.onContent({ t: 'dl', id: 2, url: 'https://ev.phncdn.com/v/x.mp4', name: 'b' }, { ...S, frameId: 3 });
  ok(T.native.length === 0, 'dl：iframe 不能叫下載');
  await T.onContent({ t: 'dl', id: 3, url: 'https://evil.example/x.mp4', name: 'b' }, S);
  ok(T.native.length === 0 && toTab('dl.done').some(x => x.m.id === 3 && !x.m.ok), 'dl：不允許的網址根本不問 App，直接回錯誤');

  // 使用者按「下載」→ 確認分頁還在同一頁 → 登記補標頭 → 叫 relay 點連結
  T.tabUrl = PG; T.tabMsgs.length = 0;
  await T.onPortMsg({ type: 'download.decision', id, ok: true });
  const go = toTab('dl.go')[0];
  ok(go && go.tab === 31 && go.m.url === 'https://ev.phncdn.com/v/240.mp4?h=1' && go.m.page === PG, 'dl：確認後叫「發出請求的分頁」的 relay 點連結');
  const [[onHdr, reg]] = [...T.hdr.entries()];
  ok(reg.filter.tabId === 31 && JSON.stringify(reg.filter.types) === '["main_frame"]' && reg.extra.includes('blocking'), 'dl：補標頭只看這個分頁的整頁導覽');
  const H = (url, statusCode, headers, ip) => onHdr({ url, statusCode, ip, responseHeaders: Object.entries(headers).map(([name, value]) => ({ name, value })) });
  ok(JSON.stringify(H('https://other.phncdn.com/x', 200, {})) === '{}', 'dl：別的網址不碰');
  ok(JSON.stringify(H('https://ev.phncdn.com/v/240.mp4?h=1', 302, { Location: 'https://cv.phncdn.com/v/240.mp4' })) === '{}', 'dl：轉到同網站的伺服器 → 放行、記下新網址');
  const out = H('https://cv.phncdn.com/v/240.mp4', 200, { 'Content-Type': 'video/mp4', 'content-disposition': 'inline' }, '93.184.216.34');
  const cd = (out.responseHeaders || []).filter(h => h.name.toLowerCase() === 'content-disposition');
  ok(cd.length === 1 && cd[0].value === 'attachment', 'dl：只對那一個回應補 Content-Disposition: attachment（原本的 inline 拿掉）');
  ok(T.hdr.size === 0, 'dl：補完就拿掉監聽（只生效一次）');
  T.tabMsgs.length = 0;
  await T.onPortMsg({ type: 'download.progress', id, bytes: 1000, total: 86790356 });
  await T.onPortMsg({ type: 'download.done', id, ok: true, bytes: 86790356 });
  const pr = toTab('dl.progress')[0], dn = toTab('dl.done')[0];
  ok(pr && pr.tab === 31 && pr.m.id === 1 && pr.m.loaded === 1000 && dn && dn.m.id === 1 && dn.m.ok, 'dl：進度和結果只送回發出請求的分頁（用腳本自己的編號）');
  ok(T.dls.size === 0, 'dl：完成後清掉');

  const start = async (n, url = 'https://ev.phncdn.com/v/' + n + '.mp4') => {
    T.native.length = 0; await T.onContent({ t: 'dl', id: n, url, name: 'n' }, S); return last().id;
  };
  let i2 = await start(10);
  T.tabMsgs.length = 0; await T.onPortMsg({ type: 'download.decision', id: i2, ok: false });
  ok(toTab('dl.done').some(x => x.m.id === 10 && !x.m.ok && /取消/.test(x.m.error)) && T.hdr.size === 0, 'dl：使用者按取消 → 告訴腳本、不登記補標頭');
  i2 = await start(11);
  T.tabUrl = 'https://www.pornhub.com/view_video.php?viewkey=OTHER'; T.tabMsgs.length = 0;
  await T.onPortMsg({ type: 'download.decision', id: i2, ok: true });
  ok(toTab('dl.done').some(x => x.m.id === 11 && /換頁/.test(x.m.error)) && toTab('dl.go').length === 0, 'dl：分頁已經換頁 → 不點連結（07 §2-3）');
  T.tabUrl = PG;
  i2 = await start(12);
  await T.onPortMsg({ type: 'download.decision', id: i2, ok: true });
  let h2 = [...T.hdr.keys()][0];
  T.tabMsgs.length = 0;
  ok(h2({ url: 'https://ev.phncdn.com/v/12.mp4', statusCode: 302, responseHeaders: [{ name: 'Location', value: 'https://evil.example/x.mp4' }] }).cancel === true &&
     toTab('dl.done').some(x => x.m.id === 12 && !x.m.ok), 'dl：轉到別的網站 → 取消請求、告訴腳本');
  i2 = await start(13);
  await T.onPortMsg({ type: 'download.decision', id: i2, ok: true });
  h2 = [...T.hdr.keys()][0];
  ok(h2({ url: 'https://ev.phncdn.com/v/13.mp4', statusCode: 200, ip: '10.0.0.5', responseHeaders: [] }).cancel === true, 'dl：伺服器 IP 是內網 → 取消');
  i2 = await start(14);
  await T.onPortMsg({ type: 'download.decision', id: i2, ok: true });
  T.tabMsgs.length = 0;
  for (const f of T.upd) f(31, { url: 'https://ev.phncdn.com/v/14.mp4' });
  ok(T.wentBack === 31 && toTab('dl.done').some(x => x.m.id === 14 && !x.m.ok), 'dl：補標頭沒對上、分頁被導去播影片 → 回上一頁＋告訴腳本（07 §2-2）');
  const bad = T.port.posted.concat(T.native).map(m => bundleProblem(m, m.type || m.action)).filter(Boolean);
  ok(bad.length === 0, 'dl：送給 App 的每一則都是 GeckoView 傳得了的形狀' + (bad.length ? '：' + bad.join('；') : ''));
  T.nativeReply = null;
};

const relayTest = async () => {
  const page = {};
  const sent = [];
  const rs = { console, setTimeout, addEventListener() {}, JSON,
    exportFunction: f => f, cloneInto: x => x,
    document: { addEventListener() {} },
    browser: { runtime: { sendMessage: m => { sent.push(m); return Promise.resolve(m.t === 'hs' ? { key: KEY } : { ok: true }); },
                          onMessage: { addListener(f) { rs.listener = f; } } } } };
  rs.location = { hostname: 'www.pornhub.com' };
  rs.window = { wrappedJSObject: page, top: null };
  rs.window.top = rs.window;
  vm.runInNewContext(fs.readFileSync(path.join(dir, 'relay.js'), 'utf8'), rs);
  ok(typeof page.__videoHelperHs === 'function', 'relay：留了握手函式（新名字 __videoHelperHs）');
  ok(page.__videoHelperHs(() => {}) === null && page.__videoHelperHs(() => {}, 'x') === null, 'relay：沒帶密語／格式不對 → 不理');
  ok(typeof page.__videoHelperHs === 'function', 'relay：亂來的呼叫之後握手函式還在（不會害真正的相容層）');
  const got = [];
  const send = page.__videoHelperHs(m => got.push(m), KEY);
  ok(typeof send === 'function' && page.__videoHelperHs === undefined, 'relay：帶對密語 → 握手成功、函式收回');
  send(JSON.stringify({ t: 'menu', names: ['a'] }));
  send({ t: 'menu', names: ['不是文字'] });
  await new Promise(r => setTimeout(r, 20));
  ok(sent.some(m => m.t === 'hs') && sent.filter(m => m.t === 'menu').length === 1, 'relay：驗證通過後才轉送，而且只轉送文字訊息');
  ok(page.__videoHelperHs === undefined || page.__videoHelperHs(() => {}, KEY) === null, 'relay：只能握一次');
  send(JSON.stringify({ t: 'stat', dup: 1 }));
  const d = await rs.listener({ t: 'diag?' });
  ok(d && d.host === 'www.pornhub.com' && d.verified && d.posts.menu === 1 && d.posts.stat === 1,
     `relay：background 問狀態 → 回「相容層送了幾則」（${JSON.stringify(d && d.posts)}）`);
};

const PAGE = `<!doctype html><html><head><title>原本的標題</title><script>
window.__leak = { gmInfo: typeof GM_info, gmGet: typeof GM_getValue, snap: typeof __VH_SNAP__, cfg: typeof __VH_CFG__, hs: typeof __videoHelperHs,
                  run: typeof __vhRun, secret: Object.keys(window).join(',').includes('SECRET-' + 'PAIR') };
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div></body></html>`;

// P2-4：有畫質清單（get_media）的 Pornhub 假網頁：腳本開下載面板時會用 GM_xmlhttpRequest 去要
const PAGE_XHR = `<!doctype html><html><head><title>t</title><script>
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [ { format: 'mp4', videoUrl: 'https://www.pornhub.com/video/get_media?s=x' } ] };
</script></head><body><div id="player"><video></video></div></body></html>`;

(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext()).newPage();
  // get_media：網頁自己 fetch 拿不到（真實網站常擋）→ 腳本改用 GM_xmlhttpRequest，這樣才測得到擴充那條路
  await page.route('**/*', r => (/get_media/.test(r.request().url()) ? r.abort() : r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8',
    body: /viewkey=xhr/.test(r.request().url()) ? PAGE_XHR : PAGE })));
  await bg();
  await relayTest();
  await xhrTest();
  await portTest();
  await dlTest();
  // 假的 relay：模擬擴充留的一次性握手函式，記下相容層送出的每一則訊息
  const fakeRelay = `window.__msgs = []; window.__hsProof = null;
    window.__videoHelperHs = function (recv, proof) { window.__hsProof = proof; window.__recv = recv; delete window.__videoHelperHs;
      return raw => window.__msgs.push(raw); };`;
  await page.addInitScript({ content: fakeRelay + '\n' + snap + '\n' + bundle });
  page.on('dialog', d => { dialogs.push(d.message()); d.accept(); });
  const errors = [];
  const dialogs = [];
  page.on('pageerror', e => errors.push(String(e)));

  const visit = async url => {
    await page.goto(url);
    await page.waitForTimeout(1500);
    return page.evaluate(() => ({
      ui: document.querySelectorAll('.vh-ui').length,
      title: document.title,
      leak: window.__leak,
      snapNow: typeof window.__VH_SNAP__,
      secretInDom: ['PAIR', 'FB'].some(x => document.documentElement.outerHTML.includes('SECRET-' + x)),
    }));
  };

  const ph = await visit('https://www.pornhub.com/view_video.php?viewkey=test');
  ok(ph.ui > 0, `Pornhub 假網頁：腳本有跑（${ph.ui} 個介面元素）`);
  ok(ph.title === '未命名文件', `快照同步讀得到：分頁偽裝生效（標題「${ph.title}」）`);
  ok(ph.leak && ph.leak.gmInfo === 'undefined' && ph.leak.gmGet === 'undefined' && ph.leak.cfg === 'undefined' && ph.leak.run === 'undefined',
     `網頁看不到 GM_*／設定（${JSON.stringify(ph.leak)}）`);
  ok(ph.leak && ph.leak.snap === 'undefined' && ph.snapNow === 'undefined', '網頁看不到快照（讀完就拿掉）');
  ok(!ph.leak.secret && !ph.secretInDom, '網頁找不到祕密');
  ok(ph.leak.hs === 'undefined', '握手函式在網頁開始跑之前就被拿走');
  const ch = await page.evaluate(() => ({ proof: window.__hsProof, msgs: window.__msgs.slice() }));
  ok(ch.proof === KEY, '握手帶了快照裡的密語');
  ok(ch.msgs.length > 0 && ch.msgs.every(m => typeof m === 'string'), `相容層送出的都是文字（${ch.msgs.length} 則）`);
  const menu = ch.msgs.map(m => JSON.parse(m)).filter(m => m.t === 'menu').pop();
  ok(menu && menu.names.some(n => /診斷|Diagnose/.test(n)) && menu.names.length >= 5, `腳本選單送出 ${menu ? menu.names.length : 0} 項`);
  const mi = menu ? menu.names.findIndex(n => /手機模式|Phone mode/.test(n)) : -1;
  await page.evaluate(i => window.__recv({ t: 'menu.invoke', i }), mi);
  await page.waitForTimeout(500);
  const sets = (await page.evaluate(() => window.__msgs.slice())).map(m => JSON.parse(m)).filter(m => m.t === 'set');
  ok(sets.some(m => m.k === 'mobile_mode' && m.v === '"on"'), '點腳本選單「手機模式」→ 送出存設定 mobile_mode=on');
  ok(dialogs.some(d => /手機模式|Phone mode/.test(d)), '腳本選單的動作有執行（跳出提示）');
  const menuMsgs = ch.msgs.map(m => JSON.parse(m)).filter(m => m.t === 'menu').length;
  ok(menuMsgs <= 2, `腳本選單合併送（一頁 ${menuMsgs} 則，以前 18 則）`);

  // P2-4：腳本開下載面板 → GM_xmlhttpRequest 要畫質清單、檔案大小 → 擴充（這裡假裝）回結果 → 面板列出畫質
  await page.goto('https://www.pornhub.com/view_video.php?viewkey=xhr');
  const answered = new Set();
  const seenXhr = [];
  const respond = async ms => {           // 假裝擴充：有 xhr 請求就回答（畫質清單 JSON、檔案大小）
    for (let k = 0; k < ms / 150; k++) {
      const msgs = (await page.evaluate(() => window.__msgs.slice())).map(m => JSON.parse(m)).filter(m => m.t === 'xhr' && !answered.has(m.id));
      for (const m of msgs) {
        answered.add(m.id);
        seenXhr.push(m);
        await page.evaluate(m => {
          const enc = s => new TextEncoder().encode(s).buffer;
          const done = /get_media/.test(m.url)
            ? { status: 200, headers: 'content-type: application/json', body: enc(JSON.stringify([{ quality: '240', videoUrl: 'https://ev.phncdn.com/v/240.mp4' }])) }
            : { status: 200, headers: 'content-length: 12345678\r\ncontent-type: video/mp4', body: new ArrayBuffer(0) };
          window.__recv(Object.assign({ t: 'xhr.done', id: m.id, statusText: 'OK', finalUrl: m.url }, done));
        }, m);
      }
      await page.waitForTimeout(150);
    }
  };
  await respond(3000);
  ok(seenXhr.some(m => /get_media/.test(m.url) && m.method === 'GET'), `腳本用 GM_xmlhttpRequest 要畫質清單（${seenXhr.length} 個請求）`);
  const btn = page.locator('div.vh-ui > div', { hasText: /^⬇ (下載|Download)$/ }).first();
  const hasBtn = await btn.count();
  ok(hasBtn > 0, '拿到畫質清單後出現下載按鈕');
  if (hasBtn) {
    await btn.click();
    await respond(3000);
    const panel = await page.evaluate(() => [...document.querySelectorAll('.vh-ui')].map(e => e.innerText).join(' | '));
    ok(/240p/.test(panel), '擴充回的結果交給腳本 → 下載面板列出 240p');
    ok(seenXhr.some(m => m.method === 'HEAD') && /MB/.test(panel), `檔案大小（HEAD）也拿得到（${(panel.match(/[\d.]+ ?MB/) || [''])[0]}）`);
  }

  // P2-4 實機修正：同一頁被注入兩份（換快照的瞬間新舊註冊重疊）→ 只能跑一份，而且第一份的通道照常能用
  const page2 = await (await browser.newContext()).newPage();
  await page2.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
  const twice = fakeRelay + '\n' + snap + '\n' + bundle + '\n' + snap + '\n' + bundle;
  await page2.addInitScript({ content: twice });
  page2.on('pageerror', e => errors.push('雙份：' + String(e)));
  await page2.goto('https://www.pornhub.com/view_video.php?viewkey=test');
  await page2.waitForTimeout(1500);
  const dup = await page2.evaluate(() => ({ ui: document.querySelectorAll('.vh-ui').length, snap: typeof window.__VH_SNAP__,
    msgs: window.__msgs.map(m => JSON.parse(m)) }));
  ok(dup.ui === ph.ui, `注入兩份也只跑一份（介面元素 ${dup.ui} 個，單份是 ${ph.ui} 個）`);
  ok(dup.snap === 'undefined', '注入兩份：第二份的快照（含密語）也拿掉了');
  ok(dup.msgs.some(m => m.t === 'stat' && m.dup === 1) && dup.msgs.filter(m => m.t === 'menu').length >= 1,
     '注入兩份：第一份的通道照常能用，並回報擋下了 1 份');
  // 先兩份快照、再兩份腳本的順序也一樣
  const page3 = await (await browser.newContext()).newPage();
  await page3.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
  await page3.addInitScript({ content: fakeRelay + '\n' + snap + '\n' + snap + '\n' + bundle + '\n' + bundle });
  await page3.goto('https://www.pornhub.com/view_video.php?viewkey=test');
  await page3.waitForTimeout(1500);
  const dup3 = await page3.evaluate(() => ({ ui: document.querySelectorAll('.vh-ui').length, snap: typeof window.__VH_SNAP__ }));
  ok(dup3.ui === ph.ui && dup3.snap === 'undefined', `快照、快照、腳本、腳本的順序：也只跑一份（${dup3.ui} 個）`);

  // P2-9（腳本 3.29.7 起）：暴力猴版和內建版都開著（兩個來源各注入一份）→ 只能跑一份
  // 暴力猴版用原始腳本＋最簡單的 GM 函式模擬（@inject-into page：跟內建版一樣在網頁本身執行）
  const raw = fs.readFileSync(path.join(__dirname, '..', 'video-helper.user.js'), 'utf8');
  const rawVer = (raw.match(/^\/\/ @version\s+(\S+)/m) || [])[1];
  const vmCopy = `(function () {
    const GM_info = { script: { version: ${JSON.stringify(rawVer)}, name: 'Video Helper' }, scriptHandler: 'Violentmonkey', injectInto: 'page' };
    const GM_getValue = (k, d) => d, GM_setValue = () => {}, GM_registerMenuCommand = () => {}, GM_setClipboard = () => {};
    const GM_download = () => {}, GM_xmlhttpRequest = () => ({ abort() {} }), unsafeWindow = window;
    const GM = { info: GM_info, getValue: async (k, d) => d, setValue: async () => {}, setClipboard: () => {}, xmlHttpRequest: () => ({ abort() {} }) };
    ${raw}
  })();`;
  const pageWith = async (content, tag) => {
    const pg = await (await browser.newContext()).newPage();
    await pg.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
    const logs = [];
    pg.on('console', m => logs.push(m.text()));
    pg.on('pageerror', e => errors.push(tag + '：' + String(e)));
    await pg.addInitScript({ content });
    await pg.goto('https://www.pornhub.com/view_video.php?viewkey=test');
    await pg.waitForTimeout(1500);
    const r = await pg.evaluate(() => {
      const before = window.__vhRunning;
      try { window.__vhRunning = 'vh:fake'; } catch (e) {}
      try { delete window.__vhRunning; } catch (e) {}
      return { ui: document.querySelectorAll('.vh-ui').length, shields: [...document.querySelectorAll('.vh-ui')].filter(e => /🛡/.test(e.textContent || '') && !e.querySelector('.vh-ui')).length,
               before, after: window.__vhRunning };
    });
    r.skipped = logs.filter(t => /已經有一份在跑/.test(t)).length;
    return r;
  };
  const vmOnly = await pageWith(vmCopy, '暴力猴版一份');
  ok(vmOnly.ui > 0, `暴力猴版（原始腳本 ${rawVer}）單獨跑：有介面（${vmOnly.ui} 個）`);
  const both = await pageWith(fakeRelay + '\n' + snap + '\n' + bundle + '\n' + vmCopy, '內建版＋暴力猴版');
  ok(both.ui === ph.ui && both.skipped === 1, `內建版＋暴力猴版：只跑一份（介面 ${both.ui} 個，內建版單份 ${ph.ui} 個；主控台「不跑」${both.skipped} 次）`);
  const both2 = await pageWith(vmCopy + '\n' + fakeRelay + '\n' + snap + '\n' + bundle, '暴力猴版＋內建版');
  ok(both2.ui === vmOnly.ui && both2.skipped === 1, `暴力猴版先、內建版後：也只跑一份（介面 ${both2.ui} 個，暴力猴版單份 ${vmOnly.ui} 個）`);
  const vm2 = await pageWith(vmCopy + '\n' + vmCopy, '暴力猴版兩份');
  ok(vm2.ui === vmOnly.ui && vm2.skipped === 1, `暴力猴版注入兩份：只跑一份（介面 ${vm2.ui} 個）`);
  ok(both.before === 'vh:' + rawVer && both.after === both.before, `網頁改不掉、刪不掉「已在跑」的記號（${both.before} → ${both.after}）`);

  // P2-10（Q4 的要求）：重新載入、SPA 換頁、腳本更新都不能多跑一份，也不能讓腳本從此跑不起來
  const SKIP = t => /已經有一份在跑/.test(t);
  const openWith = async (content, tag) => {
    const pg = await (await browser.newContext()).newPage();
    await pg.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
    const logs = [];
    pg.on('console', m => logs.push(m.text()));
    pg.on('pageerror', e => errors.push(tag + '：' + String(e)));
    await pg.addInitScript({ content });
    await pg.goto('https://www.pornhub.com/view_video.php?viewkey=test');
    await pg.waitForTimeout(1500);
    return { pg, logs };
  };
  const stateOf = pg => pg.evaluate(() => ({ ui: document.querySelectorAll('.vh-ui').length, mark: window.__vhRunning }));
  {
    const { pg, logs } = await openWith(fakeRelay + '\n' + snap + '\n' + bundle + '\n' + vmCopy, '重新載入');
    const a = await stateOf(pg);
    const s1 = logs.filter(SKIP).length;
    await pg.reload();
    await pg.waitForTimeout(1500);
    const b = await stateOf(pg);
    const s2 = logs.filter(SKIP).length - s1;
    ok(a.ui === ph.ui && b.ui === a.ui && s1 === 1 && s2 === 1, `重新載入（內建版＋暴力猴版）：每次都只跑一份、介面還在（${a.ui} → ${b.ui} 個；「不跑」${s1}＋${s2} 次）`);
    await pg.evaluate(() => { history.pushState({}, '', '/view_video.php?viewkey=spa2'); dispatchEvent(new PopStateEvent('popstate')); });
    await pg.waitForTimeout(1500);
    const c = await stateOf(pg);
    const s3 = logs.filter(SKIP).length - s1 - s2;
    ok(c.ui > 0 && s3 === 0 && c.mark === b.mark, `SPA 換頁：沒有多跑一份、介面還在（${c.ui} 個，記號 ${c.mark}）`);
  }
  {
    const { pg } = await openWith(vmCopy, '只有暴力猴版');
    const seen = [(await stateOf(pg)).ui];
    for (let i = 0; i < 2; i++) { await pg.reload(); await pg.waitForTimeout(1500); seen.push((await stateOf(pg)).ui); }
    ok(seen.every(n => n === vmOnly.ui), `只有一份時連續重新載入 3 次，每次都正常跑（${seen.join('、')} 個）——不會從此跑不起來`);
  }
  const newer = vmCopy.replace(JSON.stringify(rawVer), '"9.9.9"');
  const mixed = await pageWith(newer + '\n' + vmCopy, '新舊兩版');
  ok(mixed.ui === vmOnly.ui && mixed.skipped === 1 && mixed.before === 'vh:9.9.9', `腳本更新的瞬間新舊兩版都注入：只跑先到的那份（${mixed.before}，介面 ${mixed.ui} 個）`);
  const onlyNew = await pageWith(newer, '只有新版');
  ok(onlyNew.ui === vmOnly.ui && onlyNew.skipped === 0, `更新完只剩新版：正常跑（介面 ${onlyNew.ui} 個）`);

  const cn = await visit('https://cn.pornhub.com/');
  ok(cn.ui > 0, 'cn.pornhub.com（台灣會被轉到這裡）也有跑');
  const xh = await visit('https://xhamster2.com/');
  ok(xh.ui > 0, '@include 已知網域（xhamster2.com）有跑');
  const mv = await visit('https://missav.ws/');
  ok(mv.ui > 0, '@include 已知網域（missav.ws）有跑');
  const other = await visit('https://example.com/');
  ok(other.ui === 0, '不在清單的網站不跑');
  const fake = await visit('https://pornhub.com.evil.example/');
  ok(fake.ui === 0, '假冒網域（pornhub.com.evil.example）不跑');

  ok(errors.length === 0, '沒有網頁錯誤' + (errors.length ? '：' + errors.slice(0, 3).join(' | ') : ''));
  await browser.close();
  console.log(fails ? `\n❌ ${fails} 項沒過` : '\n✅ 全部通過');
  process.exit(fails ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
