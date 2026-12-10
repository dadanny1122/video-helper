'use strict';
// Video Helper Android 內建擴充：relay（ISOLATED world，manifest 固定註冊）
// docs/mobile/05 D1：固定註冊的比動態註冊（快照＋相容層＋腳本）早跑 → 這裡先留一個握手函式 __videoHelperHs
// 1. 握手要帶「這次 App 啟動的密語」：密語只放在快照裡（相容層讀完就刪），網頁拿不到。
//    密語不對的呼叫一律不理、也不會讓通道作廢（P2-3 實機：別的擴充先來呼叫同名函式，害真正的相容層握不到手）
// 2. 相容層 → 這裡：只收「一段文字」（JSON），自己解析、只轉送認得的類型（05 D2：不碰網頁世界的物件）
// 3. background → 相容層：腳本選單被點了（menu.invoke）
(() => {
  const page = window.wrappedJSObject;
  if (!page) return;
  const TYPES = ['set', 'menu', 'clip', 'xhr', 'xhr.abort', 'stat', 'dl'];
  const NAME = '__videoHelperHs';
  let recv = null, proof = null, verified = false, dead = false, badTakes = 0, lateTakes = 0;
  const queue = [];
  const posts = {};                                    // 診斷：相容層送來幾則（依類型；被丟掉的也算）

  const deliver = msg => { try { if (recv && verified) recv(cloneInto(msg, window)); } catch (e) {} };
  const forward = m => browser.runtime.sendMessage(m).catch(() => {});
  const fromMain = function (raw) {
    if (dead || typeof raw !== 'string' || raw.length > 300000) return;
    let m;
    try { m = JSON.parse(raw); } catch (e) { return; }
    if (!m || typeof m !== 'object' || !TYPES.includes(m.t)) return;
    posts[m.t] = (posts[m.t] || 0) + 1;
    if (verified) forward(m);
    else if (queue.length < 50) queue.push(m);
  };
  const take = function (r, p) {
    if (recv || dead) { lateTakes++; return null; }   // 只能握一次
    if (typeof p !== 'string' || p.length !== 64) { badTakes++; return null; }   // 格式不對：不理，繼續等真正的相容層
    try { delete page[NAME]; } catch (e) {}
    recv = r; proof = p;
    browser.runtime.sendMessage({ t: 'hs' }).then(res => {
      if (res && typeof res.key === 'string' && res.key === proof) {
        verified = true;
        queue.splice(0).forEach(forward);
      } else { dead = true; recv = null; queue.length = 0; }
    }, () => { dead = true; recv = null; });
    // 密語對不對要問 background（非同步）；不對就作廢（格式對但內容錯＝有人亂猜，不給第二次）
    return exportFunction(fromMain, window);
  };

  try { page[NAME] = exportFunction(take, window); } catch (e) {}
  // 相容層沒拿走（例如腳本沒在這個框框跑）→ 收回
  const revoke = () => { try { if (!recv) delete page[NAME]; } catch (e) {} };
  document.addEventListener('readystatechange', revoke, { once: true });

  // 新頁面開始：清掉上一頁的腳本選單
  if (window.top === window) forward({ t: 'reset' });

  // 診斷：載入完 4 秒，把自己的狀態告訴 background（只有最上層；只記有沒有、幾個）；App 開選單時 background 也會再問一次
  const diag = () => ({
    host: location.hostname, offered: !!page, took: !!recv, proofLen: proof ? proof.length : 0, verified, dead, queued: queue.length,
    badTakes, lateTakes, posts: Object.assign({}, posts),
    stillThere: (() => { try { return typeof page[NAME]; } catch (e) { return 'err'; } })(),
  });
  if (window.top === window) {
    addEventListener('load', () => setTimeout(() => forward({ t: 'diag', d: diag() }), 4000), { once: true });
  }

  browser.runtime.onMessage.addListener(m => {
    if (m && m.t === 'diag?') return window.top === window ? Promise.resolve(diag()) : undefined;
    if (m && m.t === 'menu.invoke' && Number.isInteger(m.i) && m.i >= 0 && m.i < 100) deliver({ t: 'menu.invoke', i: m.i });
    // GM_xmlhttpRequest 的結果（body 是二進位；擴充 → 網頁可以傳二進位，05 D2）
    if (m && m.t === 'xhr.done' && Number.isInteger(m.id)) deliver(m);
    // GM_download（P2-5d）：進度、結果
    if (m && (m.t === 'dl.progress' || m.t === 'dl.done') && Number.isInteger(m.id))
      deliver({ t: m.t, id: m.id, ok: !!m.ok, error: String(m.error || '').slice(0, 200), loaded: Number(m.loaded) || 0, total: Number(m.total) || 0 });
    // 使用者在原生確認畫面按了下載 → 由這一頁點連結（瀏覽器自己帶 Cookie、Referer）。
    // 只有最上層、而且「這一頁就是發出請求的那一頁」才點（返回快取裡的舊頁也會收到訊息，07 §2-3）
    if (m && m.t === 'dl.go' && window.top === window) {
      const same = (a, b) => { try { const x = new URL(a), y = new URL(b); return x.origin + x.pathname.replace(/\/+$/, '') + x.search === y.origin + y.pathname.replace(/\/+$/, '') + y.search; } catch (e) { return false; } };
      if (typeof m.url !== 'string' || !/^https:\/\//.test(m.url) || !same(location.href, m.page)) return Promise.resolve({ ok: false });
      // 連結不放進頁面：點擊事件傳不到網頁和腳本（P2-5d 實機：放進頁面的點擊被攔下，分頁沒有導覽）
      const a = document.createElement('a');
      a.href = m.url; a.rel = 'noopener';
      const notPrevented = a.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
      console.log('[VHdl] relay click', notPrevented ? 'sent' : 'PREVENTED');
      return Promise.resolve({ ok: true, prevented: !notPrevented });
    }
  });
})();
