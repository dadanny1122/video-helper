'use strict';
// Video Helper Android 內建擴充：relay（ISOLATED world，manifest 固定註冊）
// docs/mobile/05 D1：固定註冊的比動態註冊（快照＋相容層＋腳本）早跑 → 這裡先留一個一次性握手函式 __vhHs
// 1. 握手要帶「這次 App 啟動的密語」：密語只放在快照裡（相容層讀完就刪），網頁拿不到。
//    萬一相容層沒跑到（例如註冊還沒好），網頁就算搶到 __vhHs 也通不過驗證 → 通道作廢
// 2. 相容層 → 這裡：只收「一段文字」（JSON），自己解析、只轉送認得的類型（05 D2：不碰網頁世界的物件）
// 3. background → 相容層：腳本選單被點了（menu.invoke）
(() => {
  const page = window.wrappedJSObject;
  if (!page) return;
  const TYPES = ['set', 'menu', 'clip'];
  let recv = null, proof = null, verified = false, dead = false;
  const queue = [];

  const deliver = msg => { try { if (recv && verified) recv(cloneInto(msg, window)); } catch (e) {} };
  const forward = m => browser.runtime.sendMessage(m).catch(() => {});
  const fromMain = function (raw) {
    if (dead || typeof raw !== 'string' || raw.length > 300000) return;
    let m;
    try { m = JSON.parse(raw); } catch (e) { return; }
    if (!m || typeof m !== 'object' || !TYPES.includes(m.t)) return;
    if (verified) forward(m);
    else if (queue.length < 50) queue.push(m);
  };
  const take = function (r, p) {
    if (recv || dead) return null;                    // 只能握一次
    try { delete page.__vhHs; } catch (e) {}
    if (typeof p !== 'string' || p.length !== 64) { dead = true; return null; }
    recv = r; proof = p;
    browser.runtime.sendMessage({ t: 'hs' }).then(res => {
      if (res && typeof res.key === 'string' && res.key === proof) {
        verified = true;
        queue.splice(0).forEach(forward);
      } else { dead = true; recv = null; queue.length = 0; }
    }, () => { dead = true; recv = null; });
    return exportFunction(fromMain, window);
  };

  try { page.__vhHs = exportFunction(take, window); } catch (e) {}
  // 相容層沒拿走（例如腳本沒在這個框框跑）→ 收回
  const revoke = () => { try { if (!recv) delete page.__vhHs; } catch (e) {} };
  document.addEventListener('readystatechange', revoke, { once: true });

  // 新頁面開始：清掉上一頁的腳本選單
  if (window.top === window) forward({ t: 'reset' });

  // 診斷：載入完 4 秒，把自己的狀態告訴 background（只有最上層；只記有沒有、幾個）
  if (window.top === window) {
    addEventListener('load', () => setTimeout(() => forward({ t: 'diag', d: {
      offered: !!page, took: !!recv, proofLen: proof ? proof.length : 0, verified, dead, queued: queue.length,
      stillThere: (() => { try { return typeof page.__vhHs; } catch (e) { return 'err'; } })(),
    } }), 4000), { once: true });
  }

  browser.runtime.onMessage.addListener(m => {
    if (m && m.t === 'menu.invoke' && Number.isInteger(m.i) && m.i >= 0 && m.i < 100) deliver({ t: 'menu.invoke', i: m.i });
  });
})();
