'use strict';
// V-C 內容腳本（ISOLATED world）：網頁看不到這裡的變數，也拿不到 browser.*
(() => {
  const report = { forgedPostMessage: 0, forgedEvent: 0, syntheticClick: 0, trustedClick: 0,
    contentHasNativeApi: typeof browser.runtime.sendNativeMessage === 'function' };
  const send = extra => window.postMessage({ vhProbeReport: Object.assign({}, report, extra || {}) }, location.origin);

  // 1. 網頁偽造的訊息：一律不轉給 background（只計數）
  window.addEventListener('message', e => {
    if (e.source === window && e.data && e.data.vhProbeForge) { report.forgedPostMessage++; send(); }
  });
  document.addEventListener('vh-probe', () => { report.forgedEvent++; send(); }, true);

  // 2. 內容腳本自己的按鈕：只有使用者真的點（isTrusted）才送
  const mount = () => {
    const b = document.createElement('button');
    b.id = 'vh-probe-btn';
    b.textContent = '👆 用手指點這裡（合法的下載要求）';
    b.style.cssText = 'display:block;width:100%;padding:14px;margin:12px 0;font-size:16px;border-radius:12px;border:0;background:#57c8ff;color:#000';
    b.addEventListener('click', async e => {
      if (!e.isTrusted) { report.syntheticClick++; send(); return; }
      report.trustedClick++;
      const r = await browser.runtime.sendMessage({ type: 'download', trusted: true, url: location.origin + '/video-helper/android/probe.txt' });
      send({ lastNative: r });
    });
    (document.getElementById('probe-slot') || document.body).appendChild(b);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();

  // 3. 內容腳本如果拿得到原生 API，就直接試（原生端應該拒絕：不是 background）
  const race = p => Promise.race([p, new Promise(r => setTimeout(() => r({ ok: false, error: '5 秒沒回應' }), 5000))]);
  const direct = report.contentHasNativeApi
    ? race(browser.runtime.sendNativeMessage('videohelper', { action: 'ping' }).then(r => (typeof r === 'string' ? JSON.parse(r) : r), e => ({ ok: false, error: String(e) })))
    : Promise.resolve({ ok: false, error: '內容腳本沒有 sendNativeMessage' });

  // 4. 原生白名單自我測試（擴充自己發，不是網頁觸發）
  Promise.all([direct, browser.runtime.sendMessage({ type: 'selftest' })]).then(([d, st]) => send({ contentDirect: d, selftest: st }));
})();
