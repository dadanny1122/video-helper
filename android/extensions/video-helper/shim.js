// Video Helper Android 內建擴充：GM 相容層（P2-2 骨架；docs/mobile/03 §3、05 D1）
// android/tools/bundle_ext.py 把它包成 page-bundle.js：
//   (function () { const __VH_CFG__ = {…}; <這個檔>; <mux.js>; if (__vhRun) { <video-helper.user.js> } })();
// 跟 background 動態註冊的「設定快照」放在同一筆註冊（快照在前），所以這裡一定讀得到快照。
// 所有 GM_* 都是這個函式裡的區域變數：網頁看不到、也改不到它們本身。

// 設定快照：讀完就從 window 拿掉（網頁的程式比我們晚跑，看不到）
const __VH_SNAP = (() => {
  try {
    const s = window.__VH_SNAP__;
    delete window.__VH_SNAP__;
    return (s && typeof s === 'object') ? s : {};
  } catch (e) { return {}; }
})();
const __vhHas = Object.prototype.hasOwnProperty;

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
// P2-2：只讀快照；寫入（GM_setValue）、選單、剪貼簿、請求、下載在 P2-3～P2-5 接上。
// 還沒接上的功能，腳本會用自己的備用方法（localStorage 備份、fetch、下載連結）。
const GM_getValue = (k, d) => (__vhHas.call(__VH_SNAP, k) ? __VH_SNAP[k] : d);
