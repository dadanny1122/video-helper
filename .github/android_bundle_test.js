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
const sandbox = { globalThis: null, __VH_TEST__: T, fetch: () => new Promise(() => {}), setTimeout, console,
  browser: { runtime: { getManifest: () => manifest, getURL: x => x, sendNativeMessage: () => Promise.resolve() },
             storage: { local: { get: () => Promise.resolve({}) } }, contentScripts: { register: () => Promise.resolve({ unregister() {} }) } } };
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync(path.join(dir, 'background.js'), 'utf8'), sandbox);
const snap = T.snapshotCode({ settings: { disguise: true }, bridgeToken: 'SECRET-PAIR', fb_tokens: ['SECRET-FB'], mobile_mode: 'on' });
ok(!/SECRET/.test(snap), '快照不含祕密（bridgeToken、fb_tokens）');
ok(/disguise/.test(snap) && /mobile_mode/.test(snap), '快照含一般設定');

// 2. 打包內容
ok(manifest.version === cfg.fullVersion && /^\d+\.\d+\.\d+\.\d+$/.test(manifest.version), `manifest 版本 ${manifest.version}`);
ok(cfg.matches.every(m => manifest.permissions.includes(m)), `網站權限＝腳本的網站（${cfg.matches.length} 個）`);
ok(!manifest.permissions.includes('<all_urls>') && !manifest.permissions.includes('*://*/*'), '沒有「所有網站」權限');
ok(bundle.indexOf('const GM_info') < bundle.indexOf('// ==UserScript=='), '相容層在腳本前面');

const PAGE = `<!doctype html><html><head><title>原本的標題</title><script>
window.__leak = { gmInfo: typeof GM_info, gmGet: typeof GM_getValue, snap: typeof __VH_SNAP__, cfg: typeof __VH_CFG__,
                  run: typeof __vhRun, secret: Object.keys(window).join(',').includes('SECRET-' + 'PAIR') };
var flashvars_1 = { video_title: 'test video', mediaDefinitions: [] };
</script></head><body><div id="player"><video></video></div></body></html>`;

(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext()).newPage();
  await page.route('**/*', r => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE }));
  await page.addInitScript({ content: snap + '\n' + bundle });
  const errors = [];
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
