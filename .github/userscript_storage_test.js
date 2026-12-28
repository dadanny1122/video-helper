// 設定儲存測試：網站的 localStorage 網站自己和廣告都讀得到，所以暴力猴裡的資料（所有網站合在一起）不能抄進去。
// 做法：整支腳本在三個假網站上跑（全部攔下來，不連外），假的 GM_* 共用同一份儲存；
//       用假的影片事件讓腳本照平常的路記下「載入速度」，再看每一站自己的 localStorage 裡有什麼。
// 用法：node .github/userscript_storage_test.js video-helper.user.js
'use strict';
const fs = require('fs');
const { chromium } = require('playwright');
const src = fs.readFileSync(process.argv[2] || 'video-helper.user.js', 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

const HOSTS = ['www.pornhub.com', 'www.xvideos.com', 'www.xnxx.com'];
const PAGE = '<!doctype html><html><head><title>t</title></head><body><video></video></body></html>';

// 舊版抄進網站的備份（裡面有別站的紀錄），以及網站自己放的假設定
const OLD = { vh_vqSamples: '{"example-other.com":[1.2]}', vh_userBlock: '["ads.example-other.com"]', vh_bossUrl: '"https://planted.example/"', vh_vh_health: '"1"' };

// gm = 'sync'：暴力猴、Android 內建版（可以同步讀）；'async'：Greasemonkey 4（只有 GM.getValue／GM.setValue）
async function visit(browser, host, gmStore, gm, preload) {
  const ctx = await browser.newContext();
  await ctx.route('**/*', r => new URL(r.request().url()).hostname === host
    ? r.fulfill({ contentType: 'text/html; charset=utf-8', body: PAGE }) : r.abort());
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await p.addInitScript(`(() => {
    for (const [k, v] of Object.entries(${JSON.stringify(preload)})) localStorage.setItem(k, v);
    const store = ${JSON.stringify(gmStore)};
    window.__gm = store;
    const get = (k, d) => (k in store ? JSON.parse(store[k]) : d), set = (k, v) => { store[k] = JSON.stringify(v); };
    if (${JSON.stringify(gm)} === 'sync') { window.GM_getValue = get; window.GM_setValue = set; }
    else window.GM = { getValue: async (k, d) => get(k, d), setValue: async (k, v) => set(k, v) };
    window.GM_registerMenuCommand = () => {};
    window.GM_xmlhttpRequest = o => { setTimeout(() => o.onerror && o.onerror({}), 0); return { abort() {} }; };
    window.GM_download = () => {}; window.GM_setClipboard = () => {};
    window.GM_info = { script: { version: 'test' }, scriptHandler: 'test' };
    window.unsafeWindow = window; window.muxjs = {};
    // 假影片：10 分鐘、720p
    Object.defineProperty(HTMLMediaElement.prototype, 'duration', { get: () => 600, configurable: true });
    Object.defineProperty(HTMLVideoElement.prototype, 'videoHeight', { get: () => 720, configurable: true });
    Object.defineProperty(navigator, 'connection', { value: { downlink: 10 }, configurable: true });
  })();\n` + src);
  await p.goto(`https://${host}/`);
  await p.waitForTimeout(1300);                       // 腳本每秒掃一次影片
  await p.evaluate(() => {
    const v = document.querySelector('video');
    v.dispatchEvent(new Event('loadstart'));
    return new Promise(done => setTimeout(() => { v.dispatchEvent(new Event('canplay')); done(); }, 800));
  });
  await p.waitForTimeout(300);
  const out = await p.evaluate(() => ({
    gm: { ...window.__gm },
    ls: Object.fromEntries(Object.keys(localStorage).filter(k => k.startsWith('vh_')).map(k => [k, localStorage.getItem(k)])),
  }));
  await ctx.close();
  return { ...out, errors };
}

(async () => {
  const browser = await chromium.launch();

  // 1. 能同步讀的管理器：三站逛完，任何一站的網站儲存都沒有腳本的東西
  let gm = {};
  for (const host of HOSTS) {
    const r = await visit(browser, host, gm, 'sync', OLD);
    gm = r.gm;
    ok(!r.errors.length, `${host}：沒有網頁錯誤 ${r.errors.join(' ')}`);
    ok(!Object.keys(r.ls).length, `${host}：網站的 localStorage 裡沒有腳本的資料（舊備份清掉了）${Object.keys(r.ls).length ? ' → ' + JSON.stringify(r.ls) : ''}`);
  }
  const sites = Object.keys(JSON.parse(gm.vqSamples || '{}')).sort();
  ok(sites.join() === 'pornhub.com,xnxx.com,xvideos.com', `載入速度紀錄照樣存在腳本管理器裡（${sites.join('、')}）`);
  ok(!/example-other|planted/.test(JSON.stringify(gm)), '網站自己放的假資料不會被腳本收進來');

  // 2. 只能非同步讀的管理器：設定仍靠網站儲存記住，但只會有這一站自己的紀錄
  let gm4 = {};
  const first = await visit(browser, HOSTS[0], gm4, 'async', {});
  gm4 = first.gm;
  const second = await visit(browser, HOSTS[1], gm4, 'async', {});
  const keys = Object.keys(JSON.parse(second.ls.vh_vqSamples || '{}'));
  ok(keys.join() === 'xvideos.com', `Greasemonkey 4：第二站的網站儲存只有自己的紀錄（${keys.join('、') || '空的'}）`);
  ok(!second.errors.length, `Greasemonkey 4：沒有網頁錯誤 ${second.errors.join(' ')}`);

  await browser.close();
  console.log(fails ? `❌ ${fails} 項沒過` : '✅ 全部通過');
  process.exit(fails ? 1 : 0);
})();
