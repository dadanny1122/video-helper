'use strict';
// P2-1 驗證（docs/mobile/03 §9）：MAIN world（網頁本身的執行環境）這一邊
// 由 background 動態註冊，跟設定快照放在同一筆註冊裡（快照在前）→ 驗證順序有保證
// 只記錄數字，不改網頁行為。結果存成字串放在 window.__VH_REC_JSON__，給 relay.js（ISOLATED）讀
(() => {
  const rec = {
    world: 'MAIN',
    t: performance.now(),
    top: window.top === window,
    readyState: document.readyState,
    hasRoot: !!document.documentElement,
    // V1：這一刻網頁已經出現幾個 <script>？0＝我們比網頁所有程式都早
    scriptsBefore: document.scripts ? document.scripts.length : -1,
    pageMarker: typeof window.__VH_PAGE_FIRST__ !== 'undefined',
  };
  try { rec.early = window.__VH_EARLY__ ? JSON.parse(window.__VH_EARLY__) : null; } catch (e) { rec.early = { err: String(e) }; }
  try { delete window.__VH_EARLY__; } catch (e) {}
  // V2：background 動態註冊的「設定快照」有沒有比我們早到
  try { rec.snap = window.__VH_SNAP__ ? JSON.parse(JSON.stringify(window.__VH_SNAP__)) : null; } catch (e) { rec.snapErr = String(e); }
  try { delete window.__VH_SNAP__; } catch (e) {}
  rec.snapGone = !('__VH_SNAP__' in window);
  rec.snap2 = window.__VH_SNAP2__ === 1;                 // scripting.registerContentScripts（world MAIN、檔案）
  try { delete window.__VH_SNAP2__; } catch (e) {}

  // V3：跟 relay（ISOLATED）握手。誰先跑誰「留函式」，後跑的完成；完成後兩邊都刪掉
  let send = null;
  const pending = new Map();
  let seq = 0;
  const recv = msg => {
    try {
      const p = pending.get(msg.id);
      if (p) { pending.delete(msg.id); p(msg.payload); }
    } catch (e) { rec.recvErr = String(e); }
  };
  try {
    if (typeof window.__vhHs === 'function') {
      rec.hsBy = 'relay-offer';
      send = window.__vhHs(recv);
      try { delete window.__vhHs; } catch (e) {}
    } else {
      rec.hsBy = 'main-offer';
      window.__vhHs = s => { send = s; try { delete window.__vhHs; } catch (e) {} return recv; };
    }
  } catch (e) { rec.hsErr = String(e); }

  const save = () => { try { window.__VH_REC_JSON__ = JSON.stringify(rec); } catch (e) {} };
  save();

  const call = (type, data) => new Promise((res, rej) => {
    if (typeof send !== 'function') return rej(new Error('沒有通道'));
    const id = ++seq;
    pending.set(id, res);
    // 網頁 → 擴充只送「一段文字」（JSON）：桌面 Firefox 實測擴充讀不到網頁世界的二進位物件（Permission denied），
    // 而且只收文字也比較安全（擴充不用去碰網頁的物件）
    try { send(JSON.stringify({ id, type, b64: data || null })); } catch (e) { pending.delete(id); return rej(e); }
    setTimeout(() => { if (pending.delete(id)) rej(new Error('5 秒沒回應')); }, 5000);
  });

  const run = async () => {
    rec.ranAt = Math.round(performance.now());
    rec.hsGone = !('__vhHs' in window);
    rec.hsReady = typeof send === 'function';
    save();
    // V3＋V4b：MAIN → ISOLATED → background → 回來，64KB 二進位
    try {
      const u = new Uint8Array(65536).map((_, i) => i & 255);
      let bin = '';
      for (let i = 0; i < u.length; i += 8192) bin += String.fromCharCode.apply(null, u.subarray(i, i + 8192));
      const r = await call('echo', btoa(bin));
      const d = r && r.data;
      rec.echoType = Object.prototype.toString.call(d);
      rec.echoOk = !!d && d.byteLength === 65536 && new Uint8Array(d)[300] === (300 & 255);
    } catch (e) { rec.echoErr = String(e && e.message || e); }
    save();
    // V4b：background → MAIN 1MB（GM_xmlhttpRequest 回傳影片片段的情況）
    try {
      const t = performance.now();
      const r = await call('bigbuf');
      const d = r && r.data;
      rec.bigType = Object.prototype.toString.call(d);
      rec.bigOk = !!d && d.byteLength === 1048576 && new Uint8Array(d)[1048575] === 255;
      rec.bigMs = Math.round(performance.now() - t);
    } catch (e) { rec.bigErr = String(e && e.message || e); }
    rec.done = true;
    save();
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run, { once: true });
  else setTimeout(run, 0);

  // V6：<a download> 存 blob（腳本 720p 以上 HLS 的存檔方式）→ App 的 onExternalResponse 收不收得到完整內容
  if (rec.top && location.hash === '#vh-spike-blob') {
    addEventListener('load', () => {
      try {
        const u = new Uint8Array(1048576);
        u.set([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70]);       // 前 8 個位元組像 MP4（ftyp）
        u[1048575] = 255;
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([u], { type: 'video/mp4' }));
        a.download = 'vh-spike-blob.mp4';
        document.body.appendChild(a); a.click(); a.remove();
        rec.blobClicked = true;
      } catch (e) { rec.blobErr = String(e); }
      save();
    }, { once: true });
  }
})();
