'use strict';
// Video Helper Android 內建擴充：background（P2-2 骨架）
// 1. 把「設定快照＋page-bundle.js」動態註冊成同一筆 MAIN world 內容腳本（docs/mobile/05 D1：快照在前才讀得到）
// 2. 註冊好了告訴 App（ext.ready），App 等到這個才開第一頁
const APP = 'videohelper';
// 祕密不進快照（快照在網頁世界）：配對密碼 Android 用不到、回饋代碼 Android 暫不支援（使用者決定 Q3）
const SECRET_KEYS = ['bridgeToken', 'fb_tokens'];
const started = Date.now();
let reg = null;

const sleep = ms => new Promise(r => setTimeout(r, ms));
async function tellApp(msg) {
  for (let i = 0; i < 10; i++) {
    try { await browser.runtime.sendNativeMessage(APP, msg); return true; } catch (e) { await sleep(300); }
  }
  return false;
}

function snapshotCode(gm) {
  const snap = {};
  for (const k of Object.keys(gm || {})) if (!SECRET_KEYS.includes(k)) snap[k] = gm[k];
  return `Object.defineProperty(window, '__VH_SNAP__', { value: ${JSON.stringify(snap)}, configurable: true, writable: true });`;
}

async function register(cfg) {
  const { gm } = await browser.storage.local.get('gm');
  const next = await browser.contentScripts.register({
    matches: cfg.matches,
    js: [{ code: snapshotCode(gm) }, { file: 'page-bundle.js' }],
    runAt: 'document_start',
    allFrames: true,
    world: 'MAIN',
  });
  const old = reg;
  reg = next;                                  // 先註冊新的再拿掉舊的：中間不會有空窗
  if (old) await old.unregister();
}

(async () => {
  let cfg = null, error = null;
  try {
    cfg = await (await fetch(browser.runtime.getURL('config.json'))).json();
    await register(cfg);
  } catch (e) { error = String(e); }
  await tellApp({ action: 'ext.ready', ok: !error, version: browser.runtime.getManifest().version,
                  matches: cfg ? cfg.matches.length : 0, ms: Date.now() - started, error });
})();

// 給自動測試用（不會被網頁叫到：網頁沒有擴充 API）
if (typeof globalThis.__VH_TEST__ === 'object') globalThis.__VH_TEST__.snapshotCode = snapshotCode;
