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
const sandbox = { globalThis: null, __VH_TEST__: T, URL, fetch: () => new Promise(() => {}), setTimeout, console,
  crypto: require('crypto').webcrypto,
  browser: { runtime: { id: 'video-helper@app', getManifest: () => manifest, getURL: x => x, onMessage: { addListener() {} },
                        sendNativeMessage: (app, m) => { T.native.push(m); return Promise.resolve('{"ok":true}'); }, connectNative() { const q = { posted: [], onMessage: { addListener(f) { q.rx = f; } }, onDisconnect: { addListener() {} }, postMessage(o) { q.posted.push(o); } }; T.port = q; return q; } },
             tabs: { onRemoved: { addListener() {} }, query: () => Promise.resolve([]), sendMessage: () => Promise.resolve() },
             storage: { local: { get: () => Promise.resolve({}), set: o => { T.stored = o; return Promise.resolve(); } } },
             contentScripts: { register: o => { T.regs.push(o); return Promise.resolve({ unregister() {} }); } } } };
T.native = []; T.regs = [];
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

const relayTest = async () => {
  const page = {};
  const sent = [];
  const rs = { console, setTimeout, addEventListener() {}, JSON,
    exportFunction: f => f, cloneInto: x => x,
    document: { addEventListener() {} },
    browser: { runtime: { sendMessage: m => { sent.push(m); return Promise.resolve(m.t === 'hs' ? { key: KEY } : { ok: true }); },
                          onMessage: { addListener() {} } } } };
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
};

const PAGE = `<!doctype html><html><head><title>原本的標題</title><script>
window.__leak = { gmInfo: typeof GM_info, gmGet: typeof GM_getValue, snap: typeof __VH_SNAP__, cfg: typeof __VH_CFG__, hs: typeof __videoHelperHs,
                  run: typeof __vhRun, secret: Object.keys(window).join(',').includes('SECRET-' + 'PAIR') };
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div></body></html>`;

(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext()).newPage();
  await page.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
  await bg();
  await relayTest();
  await portTest();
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
