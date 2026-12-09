'use strict';
// P2-1 V5：每次 background 啟動（＝安裝／換版本）記下版本，再告訴 App；看升版、降版後 storage 還在不在
(async () => {
  const v = browser.runtime.getManifest().version;
  const s = await browser.storage.local.get('seen');
  const seen = (s.seen || []).concat(v);
  await browser.storage.local.set({ seen });
  for (let i = 0; i < 20; i++) {
    try {
      await browser.runtime.sendNativeMessage('videohelper', { action: 'spike.report', kind: 'ver', data: { version: v, seen } });
      return;
    } catch (e) { await new Promise(r => setTimeout(r, 500)); }
  }
})();
