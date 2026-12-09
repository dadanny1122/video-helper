'use strict';
// P2-1：固定（manifest）註冊的 MAIN world 小腳本，只記「固定註冊」的時機，跟動態註冊的 main.js 比較
window.__VH_EARLY__ = JSON.stringify({
  t: performance.now(),
  scriptsBefore: document.scripts ? document.scripts.length : -1,
  snapSeen: typeof window.__VH_SNAP__,
  mainSeen: typeof window.__VH_REC_JSON__,
});
