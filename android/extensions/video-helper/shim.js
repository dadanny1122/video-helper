// Video Helper Android 內建擴充：GM 相容層（docs/mobile/03 §3、05 D1／D2）
// android/tools/bundle_ext.py 把它包成 page-bundle.js：
//   (function () { const __VH_CFG__ = {…}; <這個檔>; <mux.js>; if (__vhRun) { <video-helper.user.js> } })();
// 跟 background 動態註冊的「設定快照」放在同一筆註冊（快照在前），所以這裡一定讀得到快照。
// 所有 GM_* 都是這個函式裡的區域變數：網頁看不到、也改不到它們本身。

// 先存原版（網頁之後換掉 JSON 也不影響我們）
const __vhStringify = JSON.stringify;
const __vhParse = JSON.parse;
const __vhHas = Object.prototype.hasOwnProperty;

// 設定快照：{ v: 設定值, key: 這次 App 啟動的握手密語 }；讀完就從 window 拿掉（網頁的程式比我們晚跑，看不到）
const __VH_SNAP = (() => {
  try {
    const s = window.__VH_SNAP__;
    delete window.__VH_SNAP__;
    return (s && typeof s === 'object') ? s : {};
  } catch (e) { return {}; }
})();
const __vhStore = (__VH_SNAP.v && typeof __VH_SNAP.v === 'object') ? __VH_SNAP.v : {};

// 跟 relay（ISOLATED）握手：relay 先跑、留了函式 __videoHelperHs；我們帶密語證明自己是相容層
const __vhMenu = [];
const __vhRecv = msg => {
  try {
    if (msg && msg.t === 'menu.invoke') {
      const f = __vhMenu[msg.i | 0];
      if (f) f[1]();
    }
  } catch (e) {}
};
const __vhSend = (() => {
  try {
    const hs = window.__videoHelperHs;
    try { delete window.__videoHelperHs; } catch (e) {}
    if (typeof hs === 'function' && typeof __VH_SNAP.key === 'string') {
      const s = hs(__vhRecv, __VH_SNAP.key);
      return typeof s === 'function' ? s : null;
    }
  } catch (e) {}
  return null;
})();
const __vhPost = o => { try { if (__vhSend) __vhSend(__vhStringify(o)); } catch (e) {} };

// 只在腳本宣告的網站跑：@match 的網域，或 @include 的正規表示式（擴充註冊時已先篩過，這裡再核對一次）
const __vhRun = (() => {
  try {
    const h = location.hostname;
    if (__VH_CFG__.hosts.some(d => h === d || h.endsWith('.' + d))) return true;
    return __VH_CFG__.includes.some(src => {
      const m = /^\/(.*)\/([a-z]*)$/.exec(src);
      return m ? new RegExp(m[1], m[2]).test(location.href) : false;
    });
  } catch (e) { return false; }
})();

const GM_info = {
  script: { name: 'Video Helper', version: __VH_CFG__.scriptVersion },
  scriptHandler: 'VideoHelper Android',
  version: __VH_CFG__.fullVersion,
  injectInto: 'page',
};
const unsafeWindow = window;

// 讀：同步讀快照（＋這一頁自己寫過的值）
const GM_getValue = (k, d) => (__vhHas.call(__vhStore, k) ? __vhStore[k] : d);
// 寫：先改這一頁的副本（立刻讀得到，跟暴力猴一樣），再送給 background 存起來（下一頁的快照就有）
const GM_setValue = (k, v) => {
  k = String(k);
  let s;
  try { s = __vhStringify(v); } catch (e) { return; }
  if (s === undefined) return;
  try { __vhStore[k] = __vhParse(s); } catch (e) { return; }
  __vhPost({ t: 'set', k, v: s });
};
// 腳本選單：送到 App 的「腳本選單…」；點了由 background → relay 送回來
const GM_registerMenuCommand = (name, fn) => {
  if (typeof fn !== 'function' || __vhMenu.length >= 50) return -1;
  __vhMenu.push([String(name).slice(0, 120), fn]);
  __vhPost({ t: 'menu', names: __vhMenu.map(x => x[0]) });
  return __vhMenu.length - 1;
};
// 剪貼簿：交給 App（Android 系統剪貼簿）
const GM_setClipboard = text => { __vhPost({ t: 'clip', text: String(text).slice(0, 16384) }); };
// GM_xmlhttpRequest、GM_download 在 P2-4、P2-5 接上；還沒接上前腳本會用自己的備用方法（fetch、下載連結）
