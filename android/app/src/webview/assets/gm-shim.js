// Video Helper WebView 對照組：精簡 GM 相容層（docs/mobile/01 §5）
// 由 App 包成：(function(){ const __VH_STORE__=…; <這個檔> ; <mux.js> ; <video-helper.user.js> })();
// 在文件一開始、網頁自己的程式之前執行（addDocumentStartJavaScript）
const __B = window.vhBridge;
// 原生橋接物件先收進閉包，再試著從 window 拿掉：網頁的程式比我們晚跑，拿掉成功就看不到（V-C 會檢查）
try { delete window.vhBridge; } catch (e) {}
try { if (window.vhBridge) Object.defineProperty(window, 'vhBridge', { value: undefined, configurable: false }); } catch (e) {}
const __pending = new Map();
const __menu = [];
let __seq = 0;
const __call = (msg, cb) => { const id = ++__seq; if (cb) __pending.set(id, cb); __B && __B.postMessage(JSON.stringify(Object.assign({ id }, msg))); return id; };
if (__B) __B.onmessage = ev => {
  let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
  if (m.menu != null) { const f = __menu[m.menu]; if (f) try { f[1](); } catch (e) {} return; }
  const cb = __pending.get(m.id); if (!cb) return;
  if (m.final !== false) __pending.delete(m.id);
  cb(m);
};
const __b64ToBuf = s => { const bin = atob(s || ''); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u.buffer; };

const GM_getValue = (k, d) => (Object.prototype.hasOwnProperty.call(__VH_STORE__, k) ? __VH_STORE__[k] : d);
const GM_setValue = (k, v) => { __VH_STORE__[k] = v; __call({ action: 'set', key: String(k), value: JSON.stringify(v) }); };
const GM_registerMenuCommand = (name, fn) => { __menu.push([String(name), fn]); __call({ action: 'menu', names: __menu.map(x => x[0]) }); };
const GM_setClipboard = t => { __call({ action: 'clip', text: String(t).slice(0, 100000) }); };
const GM_info = { script: { version: (__VH_STORE__.__version || '?') }, scriptHandler: 'VideoHelper WebView PoC' };
const unsafeWindow = window;
const GM_xmlhttpRequest = o => {
  let aborted = false;
  const id = __call({ action: 'xhr', method: o.method || 'GET', url: String(o.url), headers: o.headers || {},
    data: typeof o.data === 'string' ? o.data : null, timeout: o.timeout || 0, referer: location.href }, r => {
    if (aborted) return;
    if (r.error) { const f = r.timeout ? (o.ontimeout || o.onerror) : (o.onerror || o.ontimeout); if (f) f({ error: r.error }); return; }
    const buf = __b64ToBuf(r.body);
    let response = buf, text = '';
    try { text = new TextDecoder().decode(buf); } catch (e) {}
    if (o.responseType === 'blob') response = new Blob([buf]);
    else if (o.responseType !== 'arraybuffer') response = text;
    o.onload && o.onload({ status: r.status, statusText: '', responseHeaders: r.headers || '', response, responseText: text, finalUrl: r.finalUrl || o.url, readyState: 4 });
  });
  return { abort() { aborted = true; __pending.delete(id); } };
};
const GM_download = o => {
  __call({ action: 'download', url: String(o.url), name: String(o.name || 'video.mp4'), headers: o.headers || {}, referer: location.href }, r => {
    if (r.progress != null) { o.onprogress && o.onprogress({ loaded: r.loaded || 0, total: r.total || 0 }); return; }
    if (r.ok) o.onload && o.onload(); else o.onerror && o.onerror({ error: r.error || '下載失敗' });
  });
};
