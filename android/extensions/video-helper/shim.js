// Video Helper Android 內建擴充：GM 相容層（docs/mobile/03 §3、05 D1／D2）
// android/tools/bundle_ext.py 把它包成 page-bundle.js：
//   (function () { const __VH_CFG__ = {…}; <這個檔>; <mux.js>; if (__vhRun) { <video-helper.user.js> } })();
// 跟 background 動態註冊的「設定快照」放在同一筆註冊（快照在前），所以這裡一定讀得到快照。
// 所有 GM_* 都是這個函式裡的區域變數：網頁看不到、也改不到它們本身。

// 先存原版（網頁之後換掉 JSON 也不影響我們）
const __vhStringify = JSON.stringify;
const __vhParse = JSON.parse;
const __vhHas = Object.prototype.hasOwnProperty;
const __vhQueue = queueMicrotask;                 // 合併送選單用（網頁之後換掉也不影響）
const __vhTD = TextDecoder;
const __vhBlob = Blob;
const __vhAB = ArrayBuffer;

// 設定快照：{ v: 設定值, key: 這次 App 啟動的握手密語 }；讀完就從 window 拿掉（網頁的程式比我們晚跑，看不到）
const __VH_SNAP = (() => {
  try {
    const s = window.__VH_SNAP__;
    delete window.__VH_SNAP__;
    return (s && typeof s === 'object') ? s : {};
  } catch (e) { return {}; }
})();
const __vhStore = (__VH_SNAP.v && typeof __VH_SNAP.v === 'object') ? __VH_SNAP.v : {};

// 同一頁只跑一份：background 換快照時「新的先註冊、舊的再拿掉」，剛好在那一瞬間開始載入的網頁會被放進兩份。
// P2-4 實機（Pornhub，www 轉到 cn 的同時腳本在存設定）：第二份握不到手 → 沒有 GM_xmlhttpRequest → 大小未知。
// 第一份在 window 留一個拿不掉的記號；後面的看到就不跑（快照上面已經先刪掉了，不會留給網頁）。
// 記號只能是我們放的：網頁的程式一定比 document_start 的我們晚跑。萬一設不上去，照樣跑（不能讓腳本永遠起不來）。
let __vhDupSeen = 0;
const __vhFirst = (() => {
  const MARK = '__videoHelperBundle';
  try {
    const prev = Object.getOwnPropertyDescriptor(window, MARK);
    if (prev && typeof prev.value === 'function') { try { prev.value(); } catch (e) {} return false; }
    if (prev) return true;
    Object.defineProperty(window, MARK, {
      value: () => { if (++__vhDupSeen <= 5) __vhPost({ t: 'stat', dup: 1 }); },   // 告訴 background 有幾份被擋下（診斷）
      configurable: false, enumerable: false, writable: false,
    });
  } catch (e) {}
  return true;
})();

// 跟 relay（ISOLATED）握手：relay 先跑、留了函式 __videoHelperHs；我們帶密語證明自己是相容層
const __vhMenu = [];
const __vhXhr = new Map();                        // id → 腳本給的 GM_xmlhttpRequest 參數（onload 等）
const __vhRecv = msg => {
  try {
    if (msg && msg.t === 'menu.invoke') {
      const f = __vhMenu[msg.i | 0];
      if (f) f[1]();
    } else if (msg && msg.t === 'xhr.done') {
      __vhXhrDone(msg);
    } else if (msg && (msg.t === 'dl.progress' || msg.t === 'dl.done')) {
      __vhDlMsg(msg);
    }
  } catch (e) {}
};
const __vhSend = (() => {
  if (!__vhFirst) return null;                      // 重複的那份不握手（握手函式第一份已經拿走了）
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
  if (!__vhFirst) return false;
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
// 同一輪註冊的合併成一則送（P2-3 實機：一頁送 18 次，05 §5 F5）
let __vhMenuQueued = false;
const GM_registerMenuCommand = (name, fn) => {
  if (typeof fn !== 'function' || __vhMenu.length >= 50) return -1;
  __vhMenu.push([String(name).slice(0, 120), fn]);
  if (!__vhMenuQueued) {
    __vhMenuQueued = true;
    __vhQueue(() => { __vhMenuQueued = false; __vhPost({ t: 'menu', names: __vhMenu.map(x => x[0]) }); });
  }
  return __vhMenu.length - 1;
};
// 剪貼簿：交給 App（Android 系統剪貼簿）
const GM_setClipboard = text => { __vhPost({ t: 'clip', text: String(text).slice(0, 16384) }); };
// 跨網站請求：交給 background 照規則發（只准這個網站自己的影音／網頁網域，03 §4）
// 沒有通道（握手失敗）就不提供，腳本會改用自己的備用方法（一般 fetch）
let __vhXhrSeq = 0;
const __vhHeader = (all, name) => { const m = new RegExp('^' + name + ':\\s*([^\\r\\n]*)', 'im').exec(all || ''); return m ? m[1] : ''; };
function __vhXhrDone(msg) {
  const o = __vhXhr.get(msg.id);
  if (!o) return;
  __vhXhr.delete(msg.id);
  const call = (f, a) => { try { if (typeof f === 'function') f(a); } catch (e) {} };
  if (msg.error) {
    call(msg.timeout ? (o.ontimeout || o.onerror) : (o.onerror || o.ontimeout), { error: String(msg.error), status: 0, readyState: 4 });
    call(o.onloadend, { status: 0, readyState: 4 });
    return;
  }
  const buf = msg.body instanceof __vhAB ? msg.body : new __vhAB(0);
  let text = '';
  try { text = new __vhTD().decode(buf); } catch (e) {}
  const type = String(o.responseType || '').toLowerCase();
  let response = text;
  if (type === 'arraybuffer') response = buf;
  else if (type === 'blob') response = new __vhBlob([buf], { type: __vhHeader(msg.headers, 'content-type') });
  else if (type === 'json') { try { response = __vhParse(text); } catch (e) { response = null; } }
  const r = { status: msg.status, statusText: msg.statusText || '', responseHeaders: msg.headers || '', response,
              responseText: type === 'arraybuffer' || type === 'blob' ? '' : text, finalUrl: msg.finalUrl, readyState: 4 };
  call(o.onload, r);
  call(o.onloadend, r);
}
const GM_xmlhttpRequest = __vhSend ? (o => {
  o = o || {};
  const id = ++__vhXhrSeq;
  const headers = {};
  if (o.headers && typeof o.headers === 'object') for (const k of Object.keys(o.headers)) headers[String(k)] = String(o.headers[k]);
  __vhXhr.set(id, o);
  __vhPost({ t: 'xhr', id, method: String(o.method || 'GET'), url: String(o.url), headers,
             data: typeof o.data === 'string' ? o.data : null, timeout: Number(o.timeout) || 0, responseType: String(o.responseType || '') });
  return {
    abort() {
      if (!__vhXhr.delete(id)) return;
      __vhPost({ t: 'xhr.abort', id });
      try { if (typeof o.onabort === 'function') o.onabort({ status: 0 }); } catch (e) {}
    },
  };
}) : undefined;
// 存檔：交給 App（每次都跳原生確認畫面，P2-5d、docs/mobile/03 §4.4）。網頁給的 headers 不用（Referer 由瀏覽器自己送）
// 沒有通道就不提供，腳本會改用自己的備用方法（下載連結）
// 從亂數開始：背景下載可能在換頁之後才完成，編號重複的話會被當成新頁面的下載（P3-5b）
let __vhDlSeq = Math.floor(Math.random() * 2 ** 40);
const __vhDl = new Map();
function __vhDlMsg(msg) {
  const o = __vhDl.get(msg.id);
  if (!o) return;
  const call = (f, a) => { try { if (typeof f === 'function') f(a); } catch (e) {} };
  if (msg.t === 'dl.progress') { call(o.onprogress, { loaded: msg.loaded, total: msg.total, lengthComputable: msg.total > 0 }); return; }
  __vhDl.delete(msg.id);
  if (msg.ok) call(o.onload, {});
  else call(o.onerror, { error: String(msg.error || '下載失敗') });
}
const GM_download = __vhSend ? ((a, b) => {
  const o = typeof a === 'string' ? { url: a, name: b } : (a || {});
  const id = ++__vhDlSeq;
  __vhDl.set(id, o);
  __vhPost({ t: 'dl', id, url: String(o.url), name: String(o.name || ''), size: Number.isInteger(o.size) ? o.size : undefined });
  return { abort() {} };
}) : undefined;
