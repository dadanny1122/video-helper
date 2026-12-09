'use strict';
// P2-1 驗證：ISOLATED world（擴充自己的內容腳本世界）這一邊
// 1. 跟 MAIN 握手（Firefox 的 exportFunction／cloneInto），轉送 MAIN 的請求給 background
// 2. 網頁載入完，把 MAIN 和自己的紀錄送給 background（只有最上層框框）
// 3. 把 background 的總結果寫在 <html data-vh-spike>（桌面 Firefox 自動測試讀這個）
(() => {
  const R = {
    world: 'ISOLATED',
    t: performance.now(),
    readyState: document.readyState,
    scriptsBefore: document.scripts ? document.scripts.length : -1,
    hasExportFunction: typeof exportFunction === 'function',
    hasCloneInto: typeof cloneInto === 'function',
    hasWrapped: !!window.wrappedJSObject,
  };
  const top = window.top === window;
  const page = window.wrappedJSObject;
  let recv = null;

  const deliver = (id, payload) => {
    try {
      const msg = cloneInto({ id, payload }, window);
      recv(msg);
      R.delivered = (R.delivered || 0) + 1;
    } catch (e) { R.deliverErr = String(e); }
  };

  // MAIN 送來的請求：只收一段文字（typeof 檢查不會執行網頁的程式），自己解析
  const fromMain = function (raw) {
    let id, type, data = null;
    try {
      if (typeof raw !== 'string' || raw.length > 200000) { R.rejected = (R.rejected || 0) + 1; return; }
      const req = JSON.parse(raw);
      id = Number(req.id); type = String(req.type);
      if (typeof req.b64 === 'string') {
        const s = atob(req.b64); const u = new Uint8Array(s.length);
        for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
        data = u.buffer;
      }
    } catch (e) { R.copyErr = String(e); return; }
    if (!['echo', 'bigbuf'].includes(type)) return;      // 只轉送認得的類型
    browser.runtime.sendMessage({ type, data })
      .then(res => deliver(id, res), e => { R.sendErr = String(e); });
  };

  try {
    if (page && typeof page.__vhHs === 'function') {
      R.hsBy = 'main-offer';
      recv = page.__vhHs(exportFunction(fromMain, window));
      try { delete page.__vhHs; } catch (e) {}
    } else if (page) {
      R.hsBy = 'relay-offer';
      page.__vhHs = exportFunction(function (r) {
        recv = r;
        try { delete page.__vhHs; } catch (e) {}
        return exportFunction(fromMain, window);
      }, window);
    }
  } catch (e) { R.hsErr = String(e); }

  if (!top) return;

  const readMain = () => {
    try { const s = page && page.__VH_REC_JSON__; return typeof s === 'string' ? JSON.parse(s) : null; }
    catch (e) { return { readErr: String(e) }; }
  };
  const pageSaw = () => {
    try {
      return {
        hs: String(page.__VH_PAGE_SAW_HS__),
        snap: String(page.__VH_PAGE_SAW_SNAP__),
        rec: String(page.__VH_PAGE_SAW_REC__),
      };
    } catch (e) { return null; }
  };

  let sent = false;
  const report = () => {
    if (sent) return;
    sent = true;
    R.recvReady = typeof recv === 'function';
    browser.runtime.sendMessage({ type: 'page', url: location.href.slice(0, 200), main: readMain(), relay: R, pageSaw: pageSaw() })
      .catch(e => { R.reportErr = String(e); });
    // 給桌面自動測試：每秒把 background 的總結果寫到 <html data-vh-spike>，最多 30 秒
    let n = 0;
    const tick = () => {
      browser.runtime.sendMessage({ type: 'results' }).then(res => {
        try { document.documentElement.dataset.vhSpike = JSON.stringify(res); } catch (e) {}
      }, () => {});
      if (++n < 30) setTimeout(tick, 1000);
    };
    tick();
  };
  // 等 MAIN 的測試做完（rec.done），最多等到 load 後 15 秒
  const waitDone = () => {
    let n = 0;
    const poll = () => {
      const m = readMain();
      if ((m && m.done) || ++n > 50) return report();
      setTimeout(poll, 300);
    };
    poll();
  };
  addEventListener('load', waitDone, { once: true });
  setTimeout(report, 25000);
})();
