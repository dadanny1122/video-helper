// ==UserScript==
// @name         Video Helper
// @name:en      Video Helper
// @name:zh-TW   Video Helper
// @namespace    https://github.com/dadanny1122/video-helper
// @version      3.31.3
// @description  安全防護（擋彈窗、跳轉、危險下載）、省流模式（廣告不下載）、影片狀態、隱藏廣告、自動略過廣告、載入時間評估、一鍵下載
// @description:zh-TW 安全防護（擋彈窗、跳轉、危險下載）、省流模式（廣告不下載）、影片狀態、隱藏廣告、自動略過廣告、載入時間評估、一鍵下載
// @description:en Blocks pop-ups, forced redirects and dangerous downloads; stops ad networks from loading (saves bandwidth); hides and skips video ads; shows playback status and load-time estimates; one-click download with quality picker on supported sites. English and Traditional Chinese interface (follows your browser language; switch with the 🌐 button in the shield panel).
// @author       dadanny1122
// @license      MIT
// @homepageURL  https://github.com/dadanny1122/video-helper
// @supportURL   https://github.com/dadanny1122/video-helper/issues
// @match        *://*.pornhub.com/*
// @match        *://*.xvideos.com/*
// @match        *://*.xnxx.com/*
// @match        *://*.youporn.com/*
// @match        *://*.redtube.com/*
// @match        *://*.jable.tv/*
// @match        *://*.hanime1.me/*
// @match        *://*.eporner.com/*
// @match        *://*.hqporner.com/*
// @match        *://*.beeg.com/*
// @match        *://*.sxyprn.com/*
// @match        *://*.spankbang.com/*
// @match        *://*.xmoviesforyou.com/*
// @match        *://*.porntrex.com/*
// @match        *://*.youjizz.com/*
// @match        *://*.pornone.com/*
// @match        *://*.3movs.com/*
// @match        *://*.tube8.com/*
// @match        *://*.porndig.com/*
// @match        *://*.cumlouder.com/*
// @match        *://*.txxx.com/*
// @match        *://*.porndoe.com/*
// @match        *://*.vporn.com/*
// @include      /^https?:\/\/([^\/]*\.)?xhamster\d*\.(com|desi|one)\//
// @include      /^https?:\/\/([^\/]*\.)?missav[^\/]*\//
// @require      https://cdn.jsdelivr.net/npm/mux.js@6.3.0/dist/mux.min.js#sha256=94cc4bb58e26b96e9160bd9fd7fe0eeae171f0ffb80086e570f8991e1f210ffa
// @grant        GM_download
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @grant        GM_info
// @grant        GM_setClipboard
// @grant        unsafeWindow
// @grant        GM.xmlHttpRequest
// @grant        GM.getValue
// @grant        GM.setValue
// @grant        GM.setClipboard
// @grant        GM.info
// @connect      *
// @connect      127.0.0.1
// @run-at       document-start
// @inject-into  page
// ==/UserScript==

/*
 * 架構說明
 *   第一層 核心：共用工具、設定、提示介面
 *   第二層 網站轉接器（SITES）：每個網站開哪些功能、影片網址在哪
 *   第三層 功能模組（MODULES）：安全防護、隱藏廣告、跳廣告、評估、列表標示、下載
 *
 * 加新網站 → 在 SITES 加一筆
 * 加新功能 → 在 MODULES 加一個，再到網站的 features 裡打開
 */

(function () {
  'use strict';

  // v3.29.7（Android P2-9）防重複執行：同一個網頁只跑一份。暴力猴和 Android 內建版都開著、或腳本被注入兩次時，
  // 兩份都在網頁本身執行（@inject-into page），第二份看到記號就整個不跑，只在主控台留一行。
  // 記號放在 window 自己的屬性（不可改、不可刪）：網頁不能先放一個假的讓腳本不跑——
  // 腳本在 document-start 跑，比網頁的程式早；HTML 裡 id="__vhRunning" 的元素不是 window 自己的屬性，也騙不過。
  try {
    const KEY = '__vhRunning';
    const mine = 'vh:' + ((typeof GM_info !== 'undefined' && GM_info.script && GM_info.script.version) || '?');
    const d = Object.getOwnPropertyDescriptor(window, KEY);
    if (d && typeof d.value === 'string' && d.value.startsWith('vh:')) {
      console.info(`[Video Helper] 這個網頁已經有一份在跑（${d.value.slice(3)}），這份（${mine.slice(3)}）不跑`);
      return;
    }
    Object.defineProperty(window, KEY, { value: mine, writable: false, configurable: false, enumerable: false });
  } catch (e) {}

  // v3.29.10（P2 收尾 F1）點腳本按鈕的備援：有些網站（xHamster 手機版）在觸控時取消預設動作，手機瀏覽器就不產生 click，
  // 腳本的按鈕（都是聽 click）點了沒反應；但 pointer 事件照常會到。Pixel 診斷：按鈕上面沒有東西蓋住（3.29.9 topAt）。
  // 做法：只看「觸控、點在腳本介面上、輕點（移動 < 10px、0.7 秒內放開）」；放開後 0.5 秒內按鈕沒收到 click，就替它補一次 click。
  // 一般網站 click 會正常到，不會補；滑鼠不處理。最近 12 個事件記在 tapTrace（🔧 診斷看得到），補了幾次記在 tapFixed。
  const tapTrace = [];
  let tapFixed = 0;
  try {
    const inUi = t => t && t.closest && t.closest('.vh-ui') ? t : null;
    let down = null, pending = null;
    const note = (e, extra) => {
      if (!inUi(e.target)) return;
      const rec = { type: e.type, pt: e.pointerType || '', t: Date.now() % 100000, ...extra };
      tapTrace.push(rec);
      if (tapTrace.length > 12) tapTrace.shift();
      setTimeout(() => { rec.prevented = e.defaultPrevented; }, 0);   // 網頁有沒有取消預設動作（整個傳遞結束後才看得到）
    };
    addEventListener('pointerdown', e => {
      note(e);
      down = e.isTrusted && e.pointerType === 'touch' && inUi(e.target) ? { x: e.clientX, y: e.clientY, t: Date.now(), el: e.target } : null;
    }, true);
    addEventListener('pointerup', e => {
      note(e);
      if (!down || !e.isTrusted || e.pointerType !== 'touch' || Date.now() - down.t > 700 || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 10) { down = null; return; }
      const el = down.el;
      down = null;
      if (!el.isConnected) return;
      pending = { el, timer: setTimeout(() => {
        if (!pending || pending.el !== el) return;
        pending = null;
        if (!el.isConnected) return;
        tapFixed++;
        tapTrace.push({ type: 'vh-fix-click', t: Date.now() % 100000 });
        try { el.click(); } catch (er) {}
      }, 500) };
    }, true);
    addEventListener('click', e => {
      note(e, { trusted: e.isTrusted });
      if (pending && e.isTrusted && (e.target === pending.el || (e.target.contains && e.target.contains(pending.el)) || (pending.el.contains && pending.el.contains(e.target)))) {
        clearTimeout(pending.timer); pending = null;               // 正常的 click 到了，不用補
      }
    }, true);
    ['touchstart', 'touchend'].forEach(t => addEventListener(t, note, true));
  } catch (e) {}
  var VH_EN = false;                                   // v3.23.0 英文版：設定讀到之後才決定（下面 I18N 那段）
  function T(s) { return VH_EN ? vhTr(s) : s; }

  /* ==================================================================
   * 第一層：核心
   * ================================================================== */

  const PW = typeof unsafeWindow !== 'undefined' ? unsafeWindow : window;

  // ---- 處理「配對密碼」時用的內建函式：一啟動就存一份原版 ----
  // 腳本跑在網頁裡（@inject-into page），網站之後可以把 JSON.parse、prompt 之類的換掉偷看內容；
  // 腳本比網站的程式早執行，所以先存起來的一定是原版（攻擊模擬測試：.github/attack_test.js）
  const SAFE = (() => {
    const apply = Reflect.apply, parse = JSON.parse, stringify = JSON.stringify, prompt = window.prompt;
    return {
      parse: t => apply(parse, JSON, [t]),
      stringify: v => apply(stringify, JSON, [v]),
      prompt: (msg) => apply(prompt, window, [msg]),
      digits: t => { let o = ''; t = '' + t; for (let i = 0; i < t.length; i++) { const c = t[i]; if (c >= '0' && c <= '9') o += c; } return o; },
    };
  })();

  // ---- 相容不同的腳本管理器 ----
  // 電腦：暴力猴（GM_xxx 舊寫法）；iPhone：Safari 的 Userscripts 等（多半只有 GM.xxx 新寫法）
  // 每個功能：先用舊寫法 → 沒有就用新寫法 → 再沒有就用瀏覽器內建的方法頂替
  const GMN = typeof GM !== 'undefined' ? GM : {};
  const gmInfo = typeof GM_info !== 'undefined' ? GM_info : (GMN.info || { script: { version: '?' }, scriptHandler: '?' });
  const gmXhr = typeof GM_xmlhttpRequest === 'function' ? GM_xmlhttpRequest
    : typeof GMN.xmlHttpRequest === 'function' ? (o => { GMN.xmlHttpRequest(o); })
    : (o => {                                        // 最後手段：一般的 fetch（只抓得到允許跨網站讀取的檔案）
        fetch(o.url, { method: o.method || 'GET', headers: o.headers, body: o.data })
          .then(async r => {
            const response = o.responseType === 'arraybuffer' ? await r.arrayBuffer()
              : o.responseType === 'blob' ? await r.blob() : await r.text();
            o.onload && o.onload({ status: r.status, response, responseText: typeof response === 'string' ? response : '',
                                   responseHeaders: [...r.headers].map(([k, v]) => k + ': ' + v).join('\r\n'), finalUrl: r.url });
          })
          .catch(e => { o.onerror ? o.onerror(e) : o.ontimeout && o.ontimeout(e); });
      });
  const NATIVE_DL = typeof GM_download === 'function';   // 有沒有「直接存檔」的能力（iPhone 的 Userscripts 沒有）
  // Android App 內建版：MP4 下載每次都會跳 App 自己的確認畫面（網頁偽造不了），頁內就不再問一次（docs/mobile/03 §12.1-3）
  const NATIVE_CONFIRM = typeof GM_info === 'object' && !!GM_info && GM_info.scriptHandler === 'VideoHelper Android' && NATIVE_DL;
  // v3.29.11：切片影片也交給 App（背景抓片段、合成 MP4，docs/mobile/09 §6.10）；網址要是 .m3u8 App 才認得
  const appHls = s => NATIVE_CONFIRM && s.kind === 'hls' && !s._page && (() => { try { return /\.m3u8$/i.test(new URL(s.url).pathname); } catch (e) { return false; } })();
  const gmDownload = typeof GM_download === 'function' ? GM_download
    : (o => {                                        // 沒有 GM_download：先抓成檔案，再用「下載連結」存
        gmXhr({ url: o.url, headers: o.headers, responseType: 'blob', onprogress: o.onprogress,
          onload: r => {
            try {
              const a = document.createElement('a');
              a.href = URL.createObjectURL(r.response instanceof Blob ? r.response : new Blob([r.response]));
              a.download = o.name; document.body.appendChild(a); a.click(); a.remove();
              setTimeout(() => URL.revokeObjectURL(a.href), 60000);
              o.onload && o.onload();
            } catch (e) { o.onerror && o.onerror({ error: e.message }); }
          },
          onerror: e => o.onerror && o.onerror({ error: (e && e.message) || '下載失敗' }) });
      });
  const gmClip = typeof GM_setClipboard === 'function' ? GM_setClipboard
    : typeof GMN.setClipboard === 'function' ? (t => GMN.setClipboard(t))
    : (t => { try { navigator.clipboard.writeText(t); } catch (e) {} });
  const gmMenuRaw = typeof GM_registerMenuCommand === 'function' ? GM_registerMenuCommand
    : typeof GMN.registerMenuCommand === 'function' ? ((n, f) => GMN.registerMenuCommand(n, f))
    : (() => {});                                    // 沒有選單就算了（功能都還能從盾牌面板用）
  const gmMenu = (n, f) => gmMenuRaw(T(n), f);       // v3.23.0：英文模式選單也翻
  const gmGetValue = k => (typeof GM_getValue === 'function' ? GM_getValue(k) : undefined);
  const gmSetValue = (k, v) => { if (typeof GM_setValue === 'function') GM_setValue(k, v); else if (GMN.setValue) GMN.setValue(k, v); };
  const IS_TOP = window.top === window.self;
  const HOST = location.hostname;
  const baseOf = h => h.split('.').slice(-2).join('.');
  const HOME = baseOf(HOST);

  // ---- 設定（存在暴力猴裡，所有網站共用）----
  // 網站的 localStorage 網站自己和它載入的廣告程式都讀得到，而暴力猴裡的資料是所有網站合在一起的
  // （例如每個網站的載入速度紀錄）→ 能同步讀暴力猴的時候，一律不抄到網站裡、也不讀網站裡的。
  // 不能同步讀的管理器（例如 Greasemonkey 4）才用 localStorage：那時讀寫的本來就只有這一站自己的資料。
  // 祕密（配對密碼、回饋代碼）任何情況都不放網站的 localStorage
  const isSecret = k => k === 'bridgeToken' || k === 'fb_tokens';   // 不用 Set.has：網站可以把它換掉騙腳本
  const SITE_STORE = typeof GM_getValue !== 'function';
  if (!SITE_STORE) {
    // 清掉舊版抄進網站的備份
    for (const k of ['vqSamples', 'userBlock', 'settings', 'bossUrl', 'bossMode', 'speed', 'estPos', 'mobile_mode', 'lang', 'beta', 'bridgePort', 'fb_theme', 'fb_pub', 'vh_health']) {
      try { localStorage.removeItem('vh_' + k); } catch (e) {}
    }
  }
  try { localStorage.removeItem('vh_bridgeToken'); } catch (e) {}   // 清掉舊版留下的
  const store = {
    get(k, d) {
      try { const v = gmGetValue(k); if (v !== undefined) return v; } catch (e) {}
      if (SITE_STORE && !isSecret(k)) {
        try { const b = localStorage.getItem('vh_' + k); if (b !== null) return JSON.parse(b); } catch (e) {}
      }
      return d;
    },
    set(k, v) {
      try { gmSetValue(k, v); } catch (e) {}
      if (SITE_STORE && !isSecret(k)) { try { localStorage.setItem('vh_' + k, JSON.stringify(v)); } catch (e) {} }
    },
  };
  const settings = store.get('settings', {});
  // v3.28.0 M1：手機（Pixel＋Firefox 等）→ 面板改成左右各留 8px 的滿版、按鈕變大、藏掉手機用不到的「送到電腦版／交給節點」
  // 判斷：觸控螢幕＋螢幕小（不看 userAgent，會被偽裝）；暴力猴選單「📱 手機模式」可以手動改成開／關
  const IS_MOBILE = (() => {
    const mode = store.get('mobile_mode', 'auto');
    if (mode === 'on') return true;
    if (mode === 'off') return false;
    try { return matchMedia('(pointer:coarse)').matches && Math.min(screen.width, screen.height) < 820; } catch (e) { return false; }
  })();
  const fitMobile = (el, bottom) => {
    if (!IS_MOBILE || !el) return;
    Object.assign(el.style, { left: '8px', right: '8px', width: 'auto', minWidth: '0', maxWidth: 'none', boxSizing: 'border-box' });
    if (bottom) el.style.bottom = bottom;
  };
  // v3.29.2 手機：網頁比螢幕寬的時候（Pornhub 重新整理後約寬 172px），手機瀏覽器會把「版面範圍」撐得比看得到的畫面大，
  // position:fixed 的盾牌、⬇、面板貼在那個範圍的角落 → 跑到畫面外（看起來像消失、或被切一半；暴力猴、Android 內建版都會）。
  // 修法：只在手機上，量每個腳本介面現在實際在哪，跟「看得到的畫面」（visualViewport）比，用 CSS translate 把差距補回來；
  // 左右都有設定的（滿版面板）寬度改成看得到的畫面寬。用量的、不假設瀏覽器怎麼算，所以沒有變寬的時候差距是 0、什麼都不變。
  // 用 translate（不是 transform），不會跟淡入動畫打架。電腦不跑。
  const vvPin = (() => {
    if (!IS_MOBILE || !window.visualViewport || window.top !== window) return () => {};
    const vv = window.visualViewport;
    const px = v => (/^-?[\d.]+px$/.test(v || '') ? parseFloat(v) : null);
    const one = el => {
      if (!el.isConnected || getComputedStyle(el).position !== 'fixed') return;
      const st = el.style;
      const l = px(st.left), r = px(st.right), t = px(st.top), b = px(st.bottom);
      if (l !== null && r !== null) { el.dataset.vhStretchW = '1'; }
      if (t !== null && b !== null) { el.dataset.vhStretchH = '1'; }
      if (el.dataset.vhStretchW) st.width = Math.max(0, vv.width - (l || 0) - (r || 0)) + 'px';
      if (el.dataset.vhStretchH) st.height = Math.max(0, vv.height - (t || 0) - (b || 0)) + 'px';
      const rc = el.getBoundingClientRect();
      if (!rc.width && !rc.height) return;
      const want = (a, z, off, size, len) => a !== null ? off + a : z !== null ? off + size - z - len : null;
      const wx = want(l, r, vv.offsetLeft, vv.width, rc.width);
      const wy = want(t, b, vv.offsetTop, vv.height, rc.height);
      const cur = (st.translate || '0px 0px').split(' ').map(v => parseFloat(v) || 0);
      const nx = wx === null ? cur[0] : Math.round(cur[0] + wx - rc.left);
      const ny = wy === null ? (cur[1] || 0) : Math.round((cur[1] || 0) + wy - rc.top);
      const next = (nx || ny) ? nx + 'px ' + ny + 'px' : '';
      if (st.translate !== next) st.translate = next;
    };
    let queued = false;
    const all = () => {
      queued = false;
      // 最上層的介面，和「沒有樣式的外框」裡面的（例如 ⬇ 按鈕、下載面板放在一個普通 div 裡）
      for (const el of document.querySelectorAll('body > .vh-ui, body > .vh-ui > *')) {
        try {
          if (el.parentElement !== document.body && getComputedStyle(el.parentElement).position === 'fixed') continue;   // 跟著外框走
          one(el);
        } catch (e) {}
      }
    };
    const soon = () => { if (!queued) { queued = true; requestAnimationFrame(all); } };
    const start = () => {
      vv.addEventListener('resize', soon); vv.addEventListener('scroll', soon);
      addEventListener('resize', soon); addEventListener('scroll', soon, { passive: true });
      try { new MutationObserver(soon).observe(document.body, { childList: true }); } catch (e) {}
      setInterval(soon, 1000);                          // 網頁自己長寬變了（不會發事件）也會跟上
      soon();
    };
    if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
    return soon;
  })();
  // v3.26.0 回饋解鎖的限定配色（docs/infra/04-意見回饋與回饋獎勵規格.md F4）
  const VH_ACCENTS = { aurora: ['#3ee6a8', '#3fa9ff'], dusk: ['#ff9a5a', '#c06cff'], blackgold: ['#f5d27a', '#b8862b'] };
  const VH_ACCENT = VH_ACCENTS[store.get('fb_theme', '')] || ['#57c8ff', '#8b7cff'];
  // 預設全部開啟；有標 defaultOff 的（老闆鍵、分頁偽裝）預設關閉，要自己打開
  const isOn = name => (name in settings ? settings[name] !== false : !(MODULES[name] && MODULES[name].defaultOff));

  // ---- v3.23.0 英文版（規格 docs/i18n/00-英文版規格.md）----
  // 中文原文當鑰匙、下面的 I18N_EN 是翻譯；找不到就照原文（不會壞）。翻譯規則跟電腦版 webui/i18n.js 一樣（.github/i18n_check.py 核對）。
  // 腳本自己的畫面（class="vh-ui"）用 vhWatch() 看著，字一出現就換英文；網頁本身的字完全不碰。
  // 語言：store 'lang'＝auto（瀏覽器是 zh 開頭就中文，其他英文）／zh／en；盾牌面板「🌐 English／中文」或暴力猴選單切換
  // I18N-ENGINE-START
  const I18N_EN = /*I18N_EN*/{"exact":{"不是影片":"not video","這可能是直播，或清單還沒完整":"This may be a live stream, or the playlist is not complete yet","⚠ 這可能是直播，或清單還沒完整":"⚠ This may be a live stream, or the playlist is not complete yet","現在下載只會拿到清單裡已經有的部分，影片可能不完整":"Downloading now only saves what is already in the playlist, so the video may be incomplete","仍要下載":"Download anyway","不下載":"Don't download","暫停":"paused","⏸ 已暫停":"⏸ Paused","等重試":"waiting to retry","🔁 等一下自動重試":"🔁 Will retry automatically","需要處理":"needs attention","✋ 需要處理":"✋ Needs attention","腳本管理器不准下載 .mp4：到 Tampermonkey 的設定 →「下載」，把 .mp4 加進允許清單，或改用「🖥 送到電腦版」":"Your script manager blocks .mp4 downloads: in Tampermonkey settings → \"Downloads\", add .mp4 to the whitelist, or use \"🖥 Send to Desktop\"","腳本管理器的下載功能沒有開：到它的設定打開「下載」，或改用「🖥 送到電腦版」":"Downloads are turned off in your script manager: enable them in its settings, or use \"🖥 Send to Desktop\"","瀏覽器沒有給腳本管理器下載權限：到它的設定允許「下載」，或改用「🖥 送到電腦版」":"Your script manager has no download permission: allow it in its settings, or use \"🖥 Send to Desktop\"","這個瀏覽器不支援直接下載，請改用「🖥 送到電腦版」":"This browser does not support direct downloads; please use \"🖥 Send to Desktop\"","\n\n⚠ 檔案很大，下載完成前請不要關閉這個分頁":"\n\n⚠ This is a big file — don't close this tab until it finishes","(沒有網址)":"(no URL)","(空)":"(empty)",".ts（轉 MP4 失敗，請用 VLC 播放）":".ts (MP4 conversion failed — play it with VLC)","720p 以上是切片，在瀏覽器裡下載完要轉 MP4，大檔建議用「🖥 送到電腦版」":"720p and above are segmented and must be converted to MP4 in the browser; for big files use \"🖥 Send to Desktop\"","MP4 直連":"direct MP4","MissAV 常換網址；換到不是 missav 開頭的網址時腳本不會啟動":"MissAV changes domains often; the script won't run on domains not starting with missav","Pornhub 改版時，網站專屬規則可能失效（盾牌數字突然變很少就是徵兆）":"When Pornhub changes its site, its specific rules may stop working (a sudden drop in the shield count is the sign)","⏳ 影片載入中…":"⏳ Loading video…","⏳ 排隊中":"⏳ Queued","⏳ 緩衝中…":"⏳ Buffering…","⏸ 暫停":"⏸ Paused","⏸ 這個分頁先暫停擋廣告":"⏸ Pause ad blocking on this tab","⏸ 這個分頁暫停擋廣告中（點這裡恢復）":"⏸ Ad blocking paused on this tab (click to resume)","⏹ 播完了":"⏹ Finished","① 開啟影片檔（推薦）":"① Open the video file (recommended)","② 在這頁下載（大檔可能失敗）":"② Download on this page (big files may fail)","■ 已取消":"■ Cancelled","已取消":"Cancelled","▶ 恢復擋廣告":"▶ Resume ad blocking","▶ 播放中":"▶ Playing","▶ 現在恢復":"▶ Resume now","⚙ 功能開關":"⚙ Features","⚠ 檔案很大，下載完成前請不要關閉這個分頁":"⚠ This is a big file — don't close this tab until it finishes","⚠ 還沒量到網速（播一下影片就會有）":"⚠ Speed not measured yet (play a video to measure)","✅ 下載完成":"✅ Downloaded","✅ 可以送出了":"✅ Ready to send","✅ 完成":"✅ Done","✅ 已經可以播放了":"✅ Ready to play","✅ 已複製":"✅ Copied","✅ 診斷資料已複製，直接貼給開發者就好":"✅ Diagnostics copied — just paste them to the developer","✅ 誤擋回報已複製，貼給開發者就好。\n\n要先看影片的話，可以按「⏸ 這個分頁先暫停擋廣告」。":"✅ Report copied — just paste it to the developer.\n\nTo watch the video now, press \"⏸ Pause ad blocking on this tab\".","✓ 網站自己的影片／圖片伺服器（封鎖了影片會播不了）":"✓ The site's own video/image server (blocking it breaks videos)","❌ 下載失敗：":"❌ Download failed: ","❌ 代碼不對（或這個瀏覽器不能驗證）":"❌ Invalid code (or this browser can't verify it)","❌ 失敗":"❌ Failed","❌ 載入失敗：":"❌ Failed to load: ","❌ 連不到意見回饋服務，等一下再試":"❌ Can't reach the feedback service — try again later","⬇ 下載":"⬇ Download","⬇ 下載中":"⬇ Downloading","⭐ 加入中…":"⭐ Adding…","⭐ 已加入電腦版的稍後下載清單":"⭐ Added to the desktop app's Download later list","⭐ 已經在稍後下載清單裡了":"⭐ Already in the Download later list","⭐ 從稍後清單送到電腦版中…":"⭐ Sending from the later list to the desktop app…","⭐ 稍後下載":"⭐ Download later","「允許通知」常被拿來推送垃圾訊息和假的中毒警告":"\"Allow notifications\" is often abused for spam and fake virus warnings","一層蓋住整個畫面的透明東西，點哪裡都會開廣告":"An invisible layer over the page that opens ads wherever you click","一鍵下載（右下角）":"One-click download (bottom right)","上次實測":"last measured","下載中":"Downloading","下載中（請勿關閉分頁）：":"Downloading (don't close the tab): ","下載失敗":"Download failed","不提供下載":"No downloads","不提供下載（內容多為動畫公司作品的轉載）":"No downloads (content is mostly reuploaded anime studio work)","不提供下載（內容多為片商作品的轉載）":"No downloads (content is mostly reuploaded studio work)","不確定":"Unsure","不讓網頁內的廣告程式執行":"Stopped an in-page ad script from running","中文 16 個字以上，或英文 20 個單字以上":"At least 20 English words (or 16 Chinese characters)","交給電腦版找畫質":"Let the desktop app find qualities","以 720p 預估":"estimated at 720p","低畫質（約 240p）":"Low (about 240p)","先記在電腦版的「稍後下載」清單，晚點在電腦版一次下載":"Save it to the desktop app's \"Download later\" list and download them all at once later","內建已擋":"Blocked by default","其他":"Other","分":"min","分頁偽裝（標題、小圖示換成「未命名文件」）":"Disguise tab (title and icon become \"Untitled document\")","切片":"segments","切片轉 MP4 的工具已載入":"Segment-to-MP4 tool loaded","切片轉 MP4 的工具沒載入，下載會存成 .ts":"Segment-to-MP4 tool not loaded — downloads will be saved as .ts","列表頁縮圖顯示載入時間":"Show load time on list thumbnails","別的網站放進來的框框（這個網站只留自己的框框）":"Frame from another site (only the site's own frames are kept)","剛加入下載，還沒在真網站測過；讀不到畫質時會「交給電腦版」":"Downloads newly added, not yet tested on the live site; falls back to the desktop app if qualities can't be read","剛加入下載，還沒有這個網站專屬的擋廣告規則":"Downloads newly added; no site-specific ad rules yet","剛加入下載；跟 YouPorn 同一家公司，有問題請回報":"Downloads newly added; same company as YouPorn — please report problems","剛加入，還沒有這個網站專屬的擋廣告規則；有漏掉的廣告請回報":"Newly added — no site-specific ad rules yet; please report ads that get through","剛加入；跟 Pornhub 同一家公司，有問題請回報":"Newly added; same company as Pornhub — please report problems","剛加入；跟 XVideos 用同一套方法，有問題請回報":"Newly added; works like XVideos — please report problems","加入":"Add","加密的網址會自動解開；網站換新加密法時，先按播放就讀得到畫質":"Encrypted links are decoded automatically; if the site changes its encryption, press play first and the qualities will show up","先按播放，畫質就會出現":"Press play first, then the qualities show up","還沒讀到影片網址；播放後這裡會自動更新":"No video link yet — this list updates by itself once the video is playing","💡 先按播放，這裡就會列出各個畫質":"💡 Press play first and the qualities will be listed here","原因：":"Reason: ","取消":"Cancelled","叫節點（另一台電腦或同機的節點）在沙箱裡下載，檔案存在節點那台":"Have a node (another computer, or a node on this one) download it in its sandbox; the file is saved on the node","可能偶爾卡":"may stutter sometimes","回饋 1 則：🥉 徽章＋🎨 限定配色；3 則：🥈＋🧪 搶先試用；10 則：🥇":"1 feedback: 🥉 badge + 🎨 exclusive colors; 3: 🥈 + 🧪 early access; 10: 🥇","回饋 1 則：🥉 徽章＋🎨 限定配色；3 則：🥈＋🧪 搶先試用；10 則：🥇＋黑金配色":"1 feedback: 🥉 badge + 🎨 exclusive colors; 3: 🥈 + 🧪 early access; 10: 🥇 + black-gold colors","圖片":"Images","在你的個人黑名單裡":"On your personal blocklist","在網頁本身執行（擋廣告的功能才有效）":"Running in the page itself (needed for ad blocking)","夕暮":"Dusk","大小未知":"size unknown","失敗":"Failed","安全防護（擋彈窗、跳轉、危險下載）":"Protection (blocks pop-ups, redirects, dangerous downloads)","安裝檔（.exe、.apk 等）常是病毒；看影片不需要安裝任何程式":"Installers (.exe, .apk, etc.) are often malware; you never need to install anything to watch videos","完成":"Done","實測":"measured","寫在網頁最開頭的廣告程式仍會被瀏覽器先下載（腳本只能讓它不執行）":"Ad scripts at the very top of the page are still downloaded by the browser (the script can only stop them from running)","封鎖":"Block","尚未量到網速，先播一下影片會比較準":"Speed not measured yet — play the video a bit for a better estimate","已下載":"Downloaded","已取消配對":"Pairing cancelled","已清除":"Cleared","已知的廣告網路":"Known ad network","已知限制":"Known limitations","影片":"Video","影片前廣告設定":"Pre-roll ad settings","影片和圖片常放在網站自己的另一個網域（例如 phncdn.com），封鎖前先確認不是它":"Videos and images are often on the site's own other domain (e.g. phncdn.com) — make sure it isn't that before blocking","影片狀態與載入品質紀錄（只存數字，可清除）":"Video status and load-quality records (numbers only, clearable)","影片開始播放後，點 Safari 的「分享」→「儲存到檔案」":"Once it plays, tap Safari's \"Share\" → \"Save to Files\"","意見回饋還沒設定好（開發者還沒填 Worker 網址）":"Feedback isn't set up yet (the developer hasn't configured it)","我確定要開啟":"Yes, open it","找不到 moov":"moov not found","找不到影片片段":"No video segments found","找不到電腦版。請先打開 Video Helper 電腦版（要當 Master 的那台），並配對瀏覽器。":"Desktop app not found. Open Video Helper Desktop (the Master computer) and pair the browser.","找不到電腦版。請先打開 Video Helper 電腦版，並在「③ 設定」按「🔗 配對瀏覽器…」。\n（網址已經幫你複製，切到電腦版也會自動偵測）":"Desktop app not found. Open Video Helper Desktop and press \"Pair browser\".\n(The link is already copied; the desktop app also picks it up automatically)","找不到電腦版。請先打開 Video Helper 電腦版，並配對瀏覽器。":"Desktop app not found. Open Video Helper Desktop and pair the browser.","拿掉影片前廣告設定":"Removed pre-roll ad settings","按兩下 Esc 要跳到哪個網頁？":"Which page should double-Esc jump to?","播放器找不到廣告設定，就不會去要影片前廣告":"Without ad settings the player doesn't request pre-roll ads","擋下危險檔案下載":"Blocked a dangerous download","擋下危險檔案下載：":"Blocked a dangerous download: ","擋下廣告請求（還沒下載就擋掉）":"Blocked an ad request (before it downloaded)","擋下廣告連結":"Blocked an ad link","擋下廣告連結（會開新分頁到別的網站）":"Blocked an ad link (would open another site in a new tab)","擋下彈出視窗":"Blocked a pop-up","擋下自動跳轉":"Blocked an automatic redirect","擋下透明廣告點擊層":"Blocked a transparent ad overlay","擋下通知權限請求":"Blocked a notification request","擋下隱藏的彈窗連結":"Blocked a hidden pop-up link","改完會自動重新整理網頁":"The page reloads automatically after changes","時間未知":"time unknown","最近攔截":"Recently blocked","會卡，建議降畫質":"will stutter — lower the quality","會貼到開發者的 Discord 頻道。只送類型、內容和腳本版本，不會送你正在看的網址；內容裡的網址會自動刪掉。":"Posted to the developer's Discord channel. Only the type, your text and the script version are sent — never the page you're watching; links in your text are removed automatically.","未命名文件":"Untitled document","未知原因":"unknown reason","未知錯誤":"Unknown error","格式不支援或網址失效":"Unsupported format or dead link","框框":"Frames","極光":"Aurora","檔案在「下載」資料夾":"The file is in your Downloads folder","檢查中…（第一次要下載清單，約幾秒）":"Checking… (the first time downloads the list, a few seconds)","沒有在網頁本身執行，擋廣告可能無效（暴力猴設定或版本問題）":"Not running in the page itself — ad blocking may not work (Violentmonkey setting or version issue)","沒有影片資料":"No video data","沒有找到已知的廣告":"No known ads found","清除紀錄":"Clear records","準備中…":"Preparing…","片段資料不完整":"Segment data incomplete","用電腦版下載：大檔不吃瀏覽器記憶體，可以關掉網頁、在背景下載":"Download with the desktop app: big files don't use browser memory, and you can close the page while it downloads","用電腦版裡的公開廣告清單比對（免費）；有設定 AI 金鑰才會再問 AI。只給建議，封不封鎖你決定":"Checked against the public ad list in the desktop app (free); the AI is only asked if you set a key. These are suggestions — you decide what to block","畫質總表一層包一層太多，請改用「送到電腦版」":"The quality list is nested too deep — use \"Send to Desktop\" instead","畫質總表是空的，找不到可以下載的畫質":"The quality list is empty — nothing to download","目前沒有":"None yet","目錄大小不一致":"Index size mismatch","省流模式（廣告不下載，網速留給影片）":"Data saver (ads aren't downloaded, bandwidth goes to the video)","秒":"s","程式":"Scripts","符合這個網站的擋廣告規則（參考 uBlock Origin 規則庫）":"Matches this site's ad rules (based on the uBlock Origin rule set)","第一次使用，請輸入電腦版顯示的 6 位數配對碼：\n（電腦版 →「③ 設定」→「🔗 配對瀏覽器…」）":"First time: enter the 6-digit pairing code shown in the desktop app:\n(Desktop app → \"Pair browser\")","等待中":"Waiting","粗估":"rough guess","約 ":"about ","網站專屬擋廣告規則（擋影片前廣告等）":"Site-specific ad rules (pre-roll ads, etc.)","網站自己放廣告用的網址":"The site's own ad address","網路錯誤":"Network error","網頁做了看不見的連結再自己點它，是彈窗廣告的手法":"The page made an invisible link and clicked it itself — a pop-up ad trick","網頁內的廣告程式":"In-page ad script","網頁想偷開新分頁或彈出視窗，開到別的網站（常趁你按播放時一起開）":"The page tried to sneak open a new tab or pop-up to another site (often when you press play)","網頁想把你帶去別的網站，但不是你點的":"The page tried to send you to another site without your click","聲音":"Audio","腳本比電腦版舊，請在暴力猴按「檢查更新」":"The script is older than the desktop app — press \"Check for updates\" in Violentmonkey","自動略過影片前廣告":"Auto-skip pre-roll ads","被中斷":"Aborted","複製下面的內容：":"Copy the text below:","要先打開電腦版（廣告清單在電腦版裡）":"Open the desktop app first (the ad list lives there)","要回報這個網站壞了嗎？\n\n會開 GitHub 的回報表單（要有 GitHub 帳號，內容公開）。\n只會附上網站名稱和腳本版本，不會附上你正在看的網址。\n\n沒有 GitHub 帳號的話，按「🔧 診斷」把資料貼給開發者就好。":"Report this site as broken?\n\nThis opens a GitHub report form (needs a GitHub account; reports are public).\nOnly the site name and script version are attached — never the page you're watching.\n\nNo GitHub account? Press \"🔧 Diagnose\" and paste the data to the developer instead.","解碼錯誤":"Decode error","解除封鎖":"Unblock","計算中":"Calculating","設定可以存檔":"Settings can be saved","設定存不了，功能開關和黑名單會不見":"Settings can't be saved — feature switches and the blocklist will be lost","誤擋回報":"False-block report","請複製下面的內容：":"Please copy the text below:","讀取中":"Reading","讀取各畫質大小中…":"Reading sizes of each quality…","貼上回饋代碼（VH1. 開頭）":"Paste a feedback code (VH1.…)","資料":"Data","載入品質紀錄":"Load-quality records","載入時間評估框（右上角）":"Load-time estimate box (top right)","轉換成 MP4 中…":"Converting to MP4…","追蹤":"Tracking","送出":"Send","送出中…":"Sending…","這個分頁先暫停擋廣告、擋彈窗嗎？\n\n網頁會重新整理。關掉這個分頁就會自動恢復，其他分頁不受影響。":"Pause ad and pop-up blocking on this tab?\n\nThe page will reload. It resumes automatically when you close the tab; other tabs aren't affected.","這個分頁暫停擋廣告中":"Ad blocking is paused on this tab","這個分頁還沒有攔截任何東西":"Nothing blocked on this tab yet","這個畫質的影片位址不是 https，節點不收":"This quality's video address isn't https, so the node won't accept it","這個網站開啟的功能":"Features on for this site","這是誤擋？":"Blocked by mistake?","這部影片有加密，不能下載":"This video is encrypted and can't be downloaded","這個畫質的聲音另外放，還不支援，請選別的畫質":"This quality keeps its audio in a separate stream, which isn't supported yet — pick another quality","等你在確認畫面按「下載」…":"Waiting for you to tap Download in the confirmation…","合成 MP4 中…":"Building the MP4…","這部影片有加密，瀏覽器這邊不能下載，請用「送到電腦版」":"This video is encrypted and can't be downloaded in the browser — use \"Send to Desktop\"","這部影片的片段格式瀏覽器不支援，請用「送到電腦版」":"The browser doesn't support this video's segment format — use \"Send to Desktop\"","這部影片的聲音另外放，瀏覽器下載會沒有聲音，請用「送到電腦版」":"This video's audio is stored separately, so a browser download would be silent — use \"Send to Desktop\"","這頁連到的其他網站":"Other sites this page connects to","連結會開新分頁到別的網站，是常見的廣告手法":"The link opens another site in a new tab — a common ad trick","連線失敗":"Connection failed","逾時":"Timed out","選擇畫質":"Choose quality","還不支援這個功能。":"doesn't support this yet.","還不能下載這個網站。":"can't download from this site yet.","還沒有紀錄（看影片時會自動記錄，只存數字）":"No records yet (recorded automatically while watching; numbers only)","配對失敗":"Pairing failed","量測網速中…":"Measuring speed…","關掉分頁就會自動恢復":"It resumes automatically when you close the tab","關閉":"Close","隱藏廣告（別的網站放進來的框框、透明點擊層）":"Hide ads (frames from other sites, transparent click layers)","電腦版會自動選最高畫質":"The desktop app picks the best quality automatically","順暢":"smooth","預先載入":"Preload","預設":"Default","高畫質（約 360～480p）":"High (about 360–480p)","黑金":"Black gold","點一下收合 / 展開；按住可以拖到別的位置（雙擊還原位置）":"Click to collapse/expand; drag to move (double-click to reset position)","點一下：查看這頁連到的其他網站":"Click: see other sites this page connects to","（滿 3 次才會開始校正）":"(correction starts after 3 records)","（黑名單是空的）":"(the blocklist is empty)","｜太久的話，重按下載改用「① 開啟影片檔」":" | if it takes too long, press download again and use \"① Open the video file\"","🌐 English":"🌐 English","🌐 中文":"🌐 中文","🎉 謝謝！你的回饋代碼（電腦版或 Discord /回饋者 可以用）：":"🎉 Thank you! Your feedback code (works in the desktop app and with the Discord command /feedback-role):","🎨 解鎖限定配色（下面可以換）":"🎨 Exclusive color themes unlocked (switch below)","🎨 配色：":"🎨 Colors:","🐞 問題":"🐞 Problem","🐞 回報網站壞了":"🐞 Report a broken site","👍 稱讚":"👍 Praise","💡 建議":"💡 Suggestion","💬 其他":"💬 Other","💬 意見回饋":"💬 Feedback","📄 影片還沒開始，以下為預估":"📄 Video hasn't started — estimates below","📋 查看這頁連到的其他網站（封鎖廣告）":"📋 See other sites this page connects to (block ads)","📋 複製我的黑名單":"📋 Copy my blocklist","📱 這台裝置不能直接存檔，選一種方式：":"📱 This device can't save files directly — pick one:","📺 廣告中，以下為預估":"📺 Ad playing — estimates below","📺 廣告播放中":"📺 Ad playing","🔎 尋找影片中":"🔎 Looking for the video","🔎 讀取中":"🔎 Reading","🔧 診斷":"🔧 Diagnose","🔧 診斷（複製給開發者）":"🔧 Diagnose (copy for the developer)","🖥 送到電腦版":"🖥 Send to Desktop","🖥 送到電腦版中…":"🖥 Sending to Desktop…","🖥 電腦版：已送出，等電腦版回應…":"🖥 Desktop: sent, waiting for the desktop app…","🖥 電腦版：已送出，請到電腦版「① 下載影片」看進度":"🖥 Desktop: sent — check progress in the desktop app","🖥 電腦版：連不上了（可能已關閉）":"🖥 Desktop: can't connect (maybe closed)","🖥 電腦版：需要重新配對":"🖥 Desktop: needs pairing again","🖧 交給節點":"🖧 Send to node","🖧 交給節點中…":"🖧 Sending to node…","🚨 老闆鍵要跳到的網頁…":"🚨 Panic key destination…","🥇 金牌支持者":"🥇 Gold supporter","🥈 銀牌支持者":"🥈 Silver supporter","🥉 銅牌支持者":"🥉 Bronze supporter","🧪 搶先試用新功能":"🧪 Try new features early","🧪 解鎖搶先試用":"🧪 Early access unlocked","🩺 狀態檢查":"🩺 Health check","檢查影片檔中…":"Checking the video file…","老闆鍵（Esc 快速按兩下；手機：三指點一下或快速點兩下盾牌 → 靜音、暫停、跳到安全網頁）":"Panic key (press Esc twice; on phones: tap with three fingers or double-tap the shield → mute, pause, jump to a safe page)","手機不能下載這個畫質（要用電腦版）":"This quality can't be downloaded on a phone (needs the desktop app)","📱 手機模式（自動／開／關）":"📱 Phone mode (auto / on / off)","📱 手機模式：":"📱 Phone mode: ","\n（重新整理網頁後生效）":"\n(takes effect after reloading the page)","自動":"auto","開":"on","關":"off","🚨 老闆鍵：跳走／蓋假畫面":"🚨 Panic key: jump away / cover screen","🚨 老闆鍵改成「蓋假畫面」：影片暫停、蓋上一份假文件；再用同一個方法按一次就回來，從原本的秒數繼續":"🚨 Panic key set to \"cover screen\": the video pauses under a fake document; do the same gesture again to come back where you left off","🚨 老闆鍵改成「跳走」：直接跳到安全網頁":"🚨 Panic key set to \"jump away\": go straight to the safe page","切出去自動暫停（切到別的分頁、App 或關螢幕時，影片暫停）":"Pause when leaving (pause the video when you switch tabs or apps, or turn off the screen)","影片一開始先靜音（自己按才有聲音）":"Start videos muted (sound only when you turn it on)","這部影片":"This video","🧠 這是腳本自己學會找到的；按播放後會再核對一次":"🧠 The script found these by itself; they are checked again once you press play","網站改版時自己學（播一次就學會）":"Learn by itself when a site changes (play one video once)","⚠ 正在下載的可能是別部影片，請取消後重新打開這個面板再選一次":"⚠ The file being downloaded may be a different video. Cancel, open this panel again and pick again"},"patterns":[["已經抓好 {a}/{b} 段：再按一次「⬇ 下載」選同一個畫質，會接著抓。還是不行就重新整理網頁，或改用「🖥 送到電腦版」","{a}/{b} segments are already downloaded: press \"⬇ Download\" again and pick the same quality to continue. If that fails, reload the page or use \"🖥 Send to Desktop\""],["第 {a} 段下載失敗（{b}）","Segment {a} failed ({b})"],["{a}（{b}）","{a} ({b})"],["{a}（{b}）{c}","{a} ({b}) {c}"],["{a}：{b}","{a}: {b}"],["{a}，{b}","{a}, {b}"],["{a}、{b}","{a}, {b}"],["{a}「{b}」","{a} \"{b}\""],["{a} 秒","{a} s"],["{a} 分 {b} 秒","{a} min {b} s"],["{a} 分","{a} min"],["卡頓 {a} 次（共 {b} 秒）","stalled {a} times ({b} s total)"],["❌ 載入失敗：{a}","❌ Failed to load: {a}"],["🛡 已攔截 {a} 次","🛡 Blocked {a}"],["省下 {a} 個廣告請求","saved {a} ad requests"],["原因：{a}","Reason: {a}"],["🔍 檢查這 {a} 個是不是廣告","🔍 Check whether these {a} are ads"],["建議封鎖 {a} 個（紅字），確認後按「封鎖」","Suggest blocking {a} (in red); press \"Block\" to confirm"],["擋 {a}","blocked {a}"],["載入 {a}{b}","loaded {a}{b}"],["載入 {a}","loaded {a}"],["{a} 是這個網站自己的影片／圖片伺服器，封鎖後影片可能播不了。\n確定要封鎖嗎？","{a} is this site's own video/image server; blocking it may break videos.\nBlock it anyway?"],["我的黑名單：{a} 個網域｜封鎖後重新整理網頁生效","My blocklist: {a} domains | takes effect after reloading the page"],["我的黑名單：{a} 個網域","My blocklist: {a} domains"],["封鎖後重新整理網頁生效","takes effect after reloading the page"],["開始播放：約 {a}","Starts playing: about {a}"],["依你過去 {a} 次校正","corrected from your last {a} plays"],["實際開始播放：{a}","Actually started: {a}"],["預估 {a}","estimated {a}"],["網速：{a} Mbps（{b}）","Speed: {a} Mbps ({b})"],["影片長度：{a}","Length: {a}"],["畫質：{a}","Quality: {a}"],["整部載完：約 {a}","Full load: about {a}"],["{a} {b}｜建議最高 {c}","{a} {b} | best suggested {c}"],["建議最高 {a}","best suggested {a}"],["🚫 已擋 {a} 個廣告請求，網速留給影片","🚫 Blocked {a} ad requests — bandwidth goes to the video"],["以 720p、{a} Mbps 估算整部載完時間","Full load time estimated at 720p, {a} Mbps"],["第 {a} 段下載失敗","Segment {a} failed to download"],["電腦版 v{a} 太舊，","Desktop app v{a} is too old: "],["電腦版 v{a} 太舊，{b}","Desktop app v{a} is too old: {b}"],["請到這裡下載最新的 VideoHelper.exe：{a}","download the latest VideoHelper.exe here: {a}"],["電腦版回應錯誤（{a}）","Desktop app error ({a})"],["🖥 電腦版：{a}{b}","🖥 Desktop: {a}{b}"],["🖥 電腦版：{a}","🖥 Desktop: {a}"],["🖧 已交給節點（任務 {a}）\n到電腦版「⚙ 進階設定 → 📋 節點任務」看進度；影片位址有時效，請在 30 分鐘內派出去","🖧 Sent to node (task {a})\nCheck progress under Nexus in the desktop app; the video address expires, so it must be dispatched within 30 minutes"],["確定要下載嗎？\n\n{a}（{b}）\n{c}｜{d}{e}","Download this?\n\n{a} ({b})\n{c} | {d}{e}"],["以 {a} Mbps（{b}）估算","estimated at {a} Mbps ({b})"],["{a}%{b}｜剩約 {c}","{a}%{b} | about {c} left"],["剩約 {a}","about {a} left"],["下載中，已等 {a} 秒（這台裝置看不到進度）","Downloading, waited {a} s (this device can't show progress)"],["已下載 {a}","Downloaded {a}"],["{a}/{b} 段","segment {a}/{b}"],["🩺 狀態檢查（{a}）","🩺 Health check ({a})"],["腳本版本：v{a}","Script version: v{a}"],["{a} 網速：{b} Mbps（{c}）","{a} speed: {b} Mbps ({c})"],["記錄了 {a} 次「實際開始播放」的時間","Recorded {a} \"actually started\" times"],["實際約是預估的 {a} 倍，評估框已自動校正","actual is about {a}× the estimate; the box corrects for it automatically"],["功能開關（{a}）","Features ({a})"],["約 {a}","about {a}"],["下載失敗：{a}","Download failed: {a}"],["擋下危險檔案下載：{a}","Blocked a dangerous download: {a}"],["太長了（最多 {a} 字）","Too long (max {a} characters)"],["還差 {a} 個中文字，或 {b} 個英文單字","{b} more English words (or {a} more Chinese characters) needed"],["送不出去（{a}），等一下再試","Couldn't send ({a}) — try again later"],["🎉 謝謝！你的回饋代碼（電腦版或 Discord /回饋者 可以用）：\n{a}\n\n{b}","🎉 Thank you! Your feedback code (works in the desktop app and with the Discord command /feedback-role):\n{a}\n\n{b}"],["\n🎨 解鎖限定配色（下面可以換）","\n🎨 Exclusive color themes unlocked (switch below)"],["\n🧪 解鎖搶先試用","\n🧪 Early access unlocked"],["{a}（回饋 {b} 則）","{a} ({b} feedback)"],["❌ {a}","❌ {a}"],["網站拒絕下載（狀態 {a}{b}）{c}","The site refused the download (status {a}{b}){c}"],["\n伺服器回：{a}","\nServer replied: {a}"],["📱 手機模式：{a}\n（重新整理網頁後生效）","📱 Phone mode: {a}\n(takes effect after reloading the page)"]],"ignore":["跳過","跳过","略過","略过","廣告","广告","[Video Helper] 整理 MP4 失敗，改存分段式","網站：{a}（{b}）","腳本：v{a}｜{b}｜{c}","否","在網頁本身執行：{a}","找到影片：{a} 個｜開啟的功能：{b}","[網站壞了] {a}（腳本 v{b}）","[網址已移除]"]}/*END_I18N_EN*/;
  const vhTr = (() => {
    const D = I18N_EN, CJK = /[㐀-鿿豈-﫿]/;
    const PUNCT = { '：': ': ', '（': ' (', '）': ')', '，': ', ', '。': '. ', '、': ', ', '「': '"', '」': '"', '『': '"', '』': '"',
      '！': '!', '？': '?', '；': '; ', '｜': ' | ', '・': ' · ', '～': '–', '　': ' ', '【': '[', '】': ']', '《': '"', '》': '"' };
    const SEPS = /(｜|・|；|。)/, SEP1 = ['｜', '・', '；', '。'];
    const balanced = (x) => x.split('（').length === x.split('）').length && x.split('(').length === x.split(')').length;   // 括號要成對
    const edge = (c) => /[\s\p{P}\p{S}]/u.test(c);
    const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
    for (const zh of Object.keys(D.exact)) {           // 多行的句子也拆成一行一行
      const a = zh.split('\n'), b = D.exact[zh].split('\n');
      if (a.length > 1 && a.length === b.length) a.forEach((x, i) => { if (x.trim() && CJK.test(x) && !has(D.exact, x)) D.exact[x] = b[i]; });
    }
    const reEsc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const PATS = (D.patterns || []).map(([zh, en]) => {
      const names = [];
      const body = zh.split(/(\{\w+\})/).map((p) => /^\{\w+\}$/.test(p) ? (names.push(p.slice(1, -1)), zh.includes('\n') ? '([\\s\\S]+?)' : '([^\\n]+?)') : reEsc(p)).join('');
      const lit = zh.replace(/\{\w+\}/g, '');
      return { re: new RegExp('^' + body + '$'), names, en, lit: lit.length, cjk: CJK.test(lit) };
    }).sort((a, b) => b.lit - a.lit);
    const fixPunct = (x) => x.replace(/[：（），。、「」『』！？；｜・～　【】《》]/g, (c) => PUNCT[c]).replace(/ {2,}/g, ' ').replace(/\( /g, '(');
    function pattern(x, glue = false) {
      for (const p of PATS) {
        if (p.cjk === glue) continue;
        const m = p.re.exec(x);
        if (!m) continue;
        const v = {}; p.names.forEach((n, i) => { v[n] = tr(m[i + 1]); });
        return p.en.replace(/\{(\w+)\}/g, (_, n) => (has(v, n) ? v[n] : ''));
      }
      return null;
    }
    const core = (x) => (has(D.exact, x) ? D.exact[x] : pattern(x));
    function tr(s) {
      s = String(s == null ? '' : s);
      if (!CJK.test(s)) return s;
      let r = core(s);
      if (r !== null) return r;
      const cs = [...s];
      let a = 0, b = cs.length;
      while (a < b && edge(cs[a])) a++;
      while (b > a && edge(cs[b - 1])) b--;
      if ((a > 0 || b < cs.length) && a < b) {
        for (const [x, y] of [[a, cs.length], [0, b], [a, b]]) {
          r = (x === 0 && y === cs.length) || !balanced(cs.slice(x, y).join('')) ? null : core(cs.slice(x, y).join(''));
          if (r !== null) return fixPunct(cs.slice(0, x).join('')) + r + fixPunct(cs.slice(y).join('')).trimEnd();
        }
      }
      if (s.includes('\n')) return s.split('\n').map(tr).join('\n');
      if (SEPS.test(s)) {
        const parts = s.split(SEPS).filter((p) => p !== '');
        if (parts.length > 1) return parts.map((p) => (SEP1.includes(p) ? fixPunct(p) : tr(p))).join('').trim();
      }
      r = pattern(s, true);
      if (r === null && (a > 0 || b < cs.length) && a < b) {
        r = pattern(cs.slice(a, b).join(''), true);
        if (r !== null) r = fixPunct(cs.slice(0, a).join('')) + r + fixPunct(cs.slice(b).join('')).trimEnd();
      }
      return r === null ? s : r;
    }
    return tr;
  })();
  // I18N-ENGINE-END
  const LANG_PICK = store.get('lang', 'auto');
  const LANG = LANG_PICK === 'en' || LANG_PICK === 'zh' ? LANG_PICK : (/^zh\b/i.test(navigator.language || '') ? 'zh' : 'en');
  VH_EN = LANG === 'en';
  const VH_MO = window.MutationObserver;              // 先存原版（網站之後換掉也不影響）
  // 腳本自己的一塊畫面：現在的字和之後放進去的字都換成英文
  function vhWatch(el) {
    if (!VH_EN || !el || el.__vhWatch) return el;
    el.__vhWatch = true;
    const CJK = /[㐀-鿿豈-﫿]/, ATTRS = ['title', 'placeholder'];
    const doText = (n) => { const v = n.nodeValue; if (!v || !CJK.test(v)) return; const t = v.trim(), o = vhTr(t); if (o !== t) n.nodeValue = v.replace(t, () => o); };
    const doEl = (e) => { for (const a of ATTRS) { const v = e.getAttribute && e.getAttribute(a); if (v && CJK.test(v)) e.setAttribute(a, vhTr(v)); } };
    const walk = (root) => {
      if (root.nodeType === 3) return doText(root);
      if (root.nodeType !== 1) return;
      doEl(root);
      const w = document.createTreeWalker(root, 5);      // 元素＋文字
      for (let n = w.nextNode(); n; n = w.nextNode()) n.nodeType === 3 ? doText(n) : doEl(n);
    };
    walk(el);
    try {
      new VH_MO((list) => {
        for (const m of list) {
          if (m.type === 'characterData') doText(m.target);
          else if (m.type === 'attributes') doEl(m.target);
          else for (const n of m.addedNodes) walk(n);
        }
      }).observe(el, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    } catch (e) {}
    return el;
  }
  // 跳出來的對話框（alert／confirm／prompt）
  const vhAlert = (m) => window.alert(T(m));
  const vhConfirm = (m) => window.confirm(T(m));
  const vhPrompt = (m, d) => window.prompt(T(m), d);
  function setLang(l) { store.set('lang', l); location.reload(); }

  // ---- 網址判斷 ----
  const DANGER_EXT = /\.(exe|msi|apk|bat|cmd|scr|vbs|ps1|jar|dmg|pkg|com)$/i;

  function isExternal(url) {
    try {
      const u = new URL(url, location.href);
      return /^https?:$/.test(u.protocol) && baseOf(u.hostname) !== HOME;
    } catch (e) { return false; }
  }

  // 偽裝網址：自己網站的 /pop?url=https://廣告商... → 取出裡面真正的目的地
  function unwrap(url) {
    try {
      const u = new URL(url, location.href);
      for (const v of u.searchParams.values()) if (/^https?:\/\//i.test(v)) return v;
    } catch (e) {}
    return url;
  }

  // 這個網址開出去，是不是廣告（直接開到別的網站、包著別的網站、或是網站自己的廣告路徑）
  function isAdTarget(url) {
    return isExternal(url) || isExternal(unwrap(url)) || isAd(url);
  }

  function isDangerous(url) {
    try { return DANGER_EXT.test(new URL(url, location.href).pathname); }
    catch (e) { return false; }
  }

  // ---- 已知的廣告網路（成人網站常用的 + 一般大型廣告商）----
  const AD_DOMAINS = [
    'trafficjunky.net', 'trafficjunky.com', 'exoclick.com', 'exosrv.com', 'exdynsrv.com', 'pemsrv.com',
    'juicyads.com', 'tsyndicate.com', 'trafficstars.com', 'realsrv.com', 'magsrv.com',
    'popads.net', 'popcash.net', 'propellerads.com', 'adsterra.com', 'clickadu.com',
    'hilltopads.net', 'ero-advertising.com', 'a-ads.com', 'doubleclick.net',
    'googlesyndication.com', 'adnxs.com',
  ];
  const AD_RE = new RegExp('(^|\\.)(' + AD_DOMAINS.map(d => d.replace(/\./g, '\\.')).join('|') + ')$');

  // 使用者自己封鎖的網域（個人黑名單）
  const userBlock = new Set(store.get('userBlock', []));

  // 有些網站的廣告是從「自己的網址」拿的（例如 Pornhub 的 /_xa/ads），由網站轉接器設定
  let siteAdPath = null;

  function isAd(url) {
    try {
      const u = new URL(url, location.href);
      if (siteAdPath && baseOf(u.hostname) === HOME && siteAdPath.test(u.pathname)) return true;
      // ExoClick 的廣告程式不管放在哪個網域，檔名都叫 ad-provider.js（XVideos 影片前廣告就是它）
      if (/\/ad-provider\.js$/.test(u.pathname)) return true;
      return AD_RE.test(u.hostname) || userBlock.has(baseOf(u.hostname));
    } catch (e) { return false; }
  }

  // ---- 格式化 ----
  function fmt(sec) {
    if (!isFinite(sec) || sec < 0) return '計算中';
    if (sec < 60) return sec.toFixed(1) + ' 秒';
    sec = Math.round(sec);                             // 先進位再拆，才不會出現「1 分 60 秒」
    return Math.floor(sec / 60) + ' 分 ' + sec % 60 + ' 秒';
  }

  function fmtSize(bytes) {
    if (bytes >= 1e9) return (bytes / 1e9).toFixed(2) + ' GB';
    return (bytes / 1e6).toFixed(0) + ' MB';
  }

  function parseDur(str) {
    if (!str) return 0;
    if (/^\d+$/.test(str)) return Number(str);
    const m = str.match(/PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/);
    if (!m) return 0;
    return (+m[1] || 0) * 3600 + (+m[2] || 0) * 60 + (+m[3] || 0);
  }

  // ---- 網速（量到就存起來，所有網站共用）----
  const BITRATE = { 240: 0.5, 360: 0.8, 480: 1.5, 720: 3, 1080: 5.5, 1440: 9, 2160: 16 };

  function bitrateFor(h) {
    if (!h) return BITRATE[720];
    let best = 240;
    for (const k of Object.keys(BITRATE).map(Number)) if (h >= k) best = k;
    return BITRATE[best];
  }

  function measureSpeed() {
    const entries = performance.getEntriesByType('resource')
      .filter(e => e.transferSize > 100000 && e.responseEnd - e.responseStart > 0)
      .slice(-10);
    if (entries.length) {
      let bytes = 0, ms = 0;
      for (const e of entries) { bytes += e.transferSize; ms += e.responseEnd - e.responseStart; }
      const mbps = bytes * 8 / (ms / 1000) / 1e6;
      store.set('speed', mbps);
      return { mbps, source: '實測' };
    }
    const saved = store.get('speed', 0);
    if (saved) return { mbps: saved, source: '上次實測' };
    if (navigator.connection && navigator.connection.downlink) {
      return { mbps: navigator.connection.downlink, source: '粗估' };
    }
    return null;
  }

  function ratingOf(ratio) { return ratio >= 2 ? '🟢' : ratio >= 1.2 ? '🟡' : '🔴'; }

  // ---- 載入品質紀錄：每個網站最近 20 次「實際開始播放秒數 ÷ 預估秒數」----
  function startupSamples(site) {
    const all = store.get('vqSamples', {}) || {};
    return Array.isArray(all[site]) ? all[site] : [];
  }

  function recordStartup(ratio) {
    if (!isFinite(ratio) || ratio < 0.05 || ratio > 20) return;     // 太離譜的（例如網頁卡住）不記
    const all = store.get('vqSamples', {}) || {};
    const key = HOME;
    all[key] = [ratio, ...startupSamples(key)].slice(0, 20);
    store.set('vqSamples', all);
  }

  function startupFactor() {
    const xs = startupSamples(HOME).slice().sort((a, b) => a - b);
    if (xs.length < 3) return [null, xs.length];
    const m = xs.length % 2 ? xs[(xs.length - 1) / 2] : (xs[xs.length / 2 - 1] + xs[xs.length / 2]) / 2;
    return [Math.min(5, Math.max(0.2, m)), xs.length];
  }

  // 「開始播放要多久」的原始預估（還沒校正）：先載 5 秒影片的時間 + 0.5 秒
  function startupEstimate(height) {
    const sp = measureSpeed();
    return sp ? bitrateFor(height) * 5 / sp.mbps + 0.5 : null;
  }

  function statusLine(vq) {
    if (!vq) return '';
    const stall = vq.stalls ? `｜卡頓 ${vq.stalls} 次（共 ${(vq.stallMs / 1000).toFixed(1)} 秒）` : '';
    const text = {
      searching: '🔎 尋找影片中',
      loading: shared.adShowing ? '📺 廣告播放中' : '⏳ 影片載入中…',
      ready: '✅ 已經可以播放了',
      playing: '▶ 播放中' + stall,
      buffering: '⏳ 緩衝中…' + stall,
      paused: '⏸ 暫停' + stall,
      ended: '⏹ 播完了' + stall,
      error: '❌ 載入失敗：' + vq.error,
    }[vq.state] || '';
    return text ? `<b>${text}</b><br>` : '';
  }

  function recommend(mbps) {
    const keys = Object.keys(BITRATE).map(Number).reverse();
    for (const k of keys) if (mbps / BITRATE[k] >= 1.2) return k + 'p';
    return '240p';
  }

  // ---- 網路請求 ----
  function gmGet(url, type) {
    return new Promise((resolve, reject) => {
      gmXhr({
        method: 'GET', url, responseType: type, timeout: 30000,
        onload: r => (r.status >= 200 && r.status < 300) ? resolve(r.response) : reject(new Error('HTTP ' + r.status)),
        onerror: () => reject(new Error('連線失敗')),
        ontimeout: () => reject(new Error('逾時')),
      });
    });
  }

  async function getData(url, type) {
    // v3.30.0：fetch 自己沒有時間限制，伺服器收了不回就會永遠等下去 → 60 秒沒收完就放棄，改走下面那條
    const ac = typeof AbortController === 'function' ? new AbortController() : null;
    const timer = setTimeout(() => ac && ac.abort(), 60000);
    try {
      const r = await fetch(url, ac ? { signal: ac.signal } : {});
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return type === 'text' ? await r.text() : await r.arrayBuffer();
    } catch (e) {
      return gmGet(url, type);
    } finally {
      clearTimeout(timer);
    }
  }

  // v3.27.1：手機 Firefox 下載 Pornhub 只拿到 213 B 的錯誤訊息 → 請求都帶上「從這個網頁來的」
  const FROM_PAGE = () => ({ Referer: location.href });

  /* v3.27.1：下載 MP4 前先抓開頭 1KB，確認伺服器給的真的是影片；
   * 不是的話回傳錯誤說明（狀態碼＋伺服器回的前幾個字），不要存一個壞檔 */
  function probeMp4(url) {
    return new Promise(resolve => {
      gmXhr({
        method: 'GET', url, timeout: 15000, responseType: 'arraybuffer',
        headers: { ...FROM_PAGE(), Range: 'bytes=0-1023' },
        onload: r => {
          const b = new Uint8Array(r.response || new ArrayBuffer(0));
          const type = ((r.responseHeaders || '').match(/content-type:\s*([^\r\n;]+)/i) || [])[1] || '';
          const box = String.fromCharCode(...b.slice(4, 8));
          const okStatus = r.status === 200 || r.status === 206;
          if (okStatus && (/^video\//i.test(type) || ['ftyp', 'moov', 'mdat', 'free', 'styp'].includes(box))) return resolve(null);
          let text = '';
          try { text = new TextDecoder().decode(b.slice(0, 300)).replace(/\s+/g, ' ').trim(); } catch (e) {}
          resolve(`網站拒絕下載（狀態 ${r.status || '?'}${type ? '，' + type : ''}）${text ? '\n伺服器回：' + text.slice(0, 160) : ''}`);
        },
        onerror: () => resolve(null),     // 抓不到開頭就照原本方式下載，不擋
        ontimeout: () => resolve(null),
      });
    });
  }

  function getSize(url) {
    return new Promise(resolve => {
      gmXhr({
        method: 'HEAD', url, timeout: 10000, headers: FROM_PAGE(),
        onload: r => {
          const m = (r.responseHeaders || '').match(/content-length:\s*(\d+)/i);
          resolve(m ? +m[1] : 0);
        },
        onerror: () => resolve(0),
        ontimeout: () => resolve(0),
      });
    });
  }

  // ---- 這個分頁暫停擋廣告（存在 sessionStorage：只對這個分頁有效，關掉分頁就恢復）----
  const PAUSABLE = ['security', 'siteRules', 'saveData', 'hideAds', 'autoSkip'];
  const PAUSED = (() => { try { return sessionStorage.getItem('vh_paused') === '1'; } catch (e) { return false; } })();
  function setPaused(on) {
    try { if (on) sessionStorage.setItem('vh_paused', '1'); else sessionStorage.removeItem('vh_paused'); } catch (e) {}
    location.reload();
  }

  // ---- 攔截紀錄：每次擋了什麼、為什麼擋（最近 50 筆，只在這個分頁，不存檔）----
  const WHY = [
    ['擋下彈出視窗', '網頁想偷開新分頁或彈出視窗，開到別的網站（常趁你按播放時一起開）'],
    ['擋下危險檔案下載', '安裝檔（.exe、.apk 等）常是病毒；看影片不需要安裝任何程式'],
    ['擋下廣告連結', '連結會開新分頁到別的網站，是常見的廣告手法'],
    ['擋下隱藏的彈窗連結', '網頁做了看不見的連結再自己點它，是彈窗廣告的手法'],
    ['擋下自動跳轉', '網頁想把你帶去別的網站，但不是你點的'],
    ['擋下通知權限請求', '「允許通知」常被拿來推送垃圾訊息和假的中毒警告'],
    ['擋下透明廣告點擊層', '一層蓋住整個畫面的透明東西，點哪裡都會開廣告'],
  ];
  const whyOf = msg => (WHY.find(([k]) => msg.startsWith(k)) || [null, ''])[1];
  const hostOf = url => { try { return new URL(url, location.href).hostname; } catch (e) { return ''; } };
  const events = [];
  function logEvent(what, why, url) {
    const host = url ? hostOf(url) : '';
    const last = events[0];
    if (last && last.what === what && last.host === host) {          // 同一件事連續發生 → 合併成一筆
      last.n++; last.time = new Date().toLocaleTimeString();
      return;
    }
    events.unshift({ what, why, host, url: url ? String(url).split('?')[0].slice(0, 200) : '', n: 1,
                     time: new Date().toLocaleTimeString() });
    events.length = Math.min(events.length, 50);
  }

  // v3.31.1：複製出去的診斷、誤擋回報不帶網址：只留「哪個網站」和網址的長相（影片編號、片名、權杖都變成 *）
  const shapeOf = raw => {
    try {
      const u = new URL(raw, location.href);
      if (!/^https?:$/.test(u.protocol)) return u.protocol + '*';
      return u.hostname + u.pathname.split('/').map(x => !x || /^(videos?|watch|view_video\.php|embed|get_media|media|hls|mp4|ads?|_xa|fla|pop|lvcsm|abck-banners|api|v\d|(master|index)\.m3u8)$/i.test(x) ? x : '*' + (/\.[a-z][a-z0-9]{1,4}$/i.exec(x) || [''])[0]).join('/');
    } catch (e) { return '*'; }
  };
  const noUrls = text => text.replace(/(?:blob:)?(?:https?:)?\/\/[^\s"'\\<>]+/gi, shapeOf);

  // 「這是誤擋」→ 複製一份回報（不含網址）
  function reportWrong(ev) {
    const text = noUrls(JSON.stringify({
      type: '誤擋回報', version: (gmInfo.script && gmInfo.script.version) || '?',
      site: (typeof site !== 'undefined' && site) ? site.name : HOST, page: location.href.split('?')[0],
      event: ev, recent: events.slice(0, 10),
    }, null, 1));
    navigator.clipboard.writeText(text).then(
      () => vhAlert('✅ 誤擋回報已複製，貼給開發者就好。\n\n要先看影片的話，可以按「⏸ 這個分頁先暫停擋廣告」。'),
      () => vhPrompt('請複製下面的內容：', text));
  }

  // ---- 左下角盾牌 + 提示 ----
  const ui = {
    count: 0, saved: 0, blockedHosts: {}, actions: {}, shield: null, toasts: null, pending: [], realOpen: null,

    report(msg, url) {
      logEvent(msg, whyOf(msg), url);
      this.count++;
      this.pending.push([msg, url]);
      this.flush();
    },

    flush() {
      if (!document.body || !IS_TOP) return;
      if (!this.shield) {
        this.shield = document.createElement('div');
        this.shield.className = 'vh-ui'; vhWatch(this.shield);
        this.shield.style.cssText = 'position:fixed;bottom:20px;left:20px;z-index:2147483647;background:linear-gradient(135deg,rgba(16,185,129,.95),rgba(14,165,233,.95));' +
          'color:#fff;padding:7px 14px;border-radius:999px;box-shadow:0 8px 24px rgba(14,165,233,.35),0 0 0 1px rgba(255,255,255,.18) inset;letter-spacing:.2px;font:bold 13px Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;cursor:pointer;';
        this.shield.title = '點一下：查看這頁連到的其他網站';
        // v3.29.9（P2 收尾 F3）：點兩下盾牌（老闆鍵）時不要選到盾牌上的字（GeckoView 會把連點兩下當成選字）
        Object.assign(this.shield.style, { userSelect: 'none', webkitUserSelect: 'none', webkitTouchCallout: 'none' });
        if (IS_MOBILE) Object.assign(this.shield.style, { left: '12px', bottom: '16px', padding: '9px 16px', fontSize: '14px' });
        // v3.28.0：手機老闆鍵＝快速點兩下盾牌（老闆鍵有開才有效；第一下照樣打開面板）
        let shieldTap = 0;
        this.shield.addEventListener('click', () => {
          const now = Date.now();
          if (shared.bossGo && now - shieldTap < 450) { shieldTap = 0; shared.bossGo(); return; }
          shieldTap = now;
          this.openPanel();
        });
        this.toasts = document.createElement('div');
        this.toasts.className = 'vh-ui'; vhWatch(this.toasts);
        this.toasts.style.cssText = 'position:fixed;bottom:60px;left:20px;z-index:2147483647;display:flex;' +
          'flex-direction:column-reverse;gap:6px;max-width:360px;';
        if (IS_MOBILE) Object.assign(this.toasts.style, { left: '8px', right: '8px', maxWidth: 'none' });
        const css = document.createElement('style');      // 設計語言：品牌色 #57C8FF → #8B7CFF（電腦版、即時介面共用；回饋解鎖的限定配色會換掉）
        css.textContent = '@keyframes vhIn{from{opacity:0;transform:translateY(6px) scale(.98)}to{opacity:1;transform:none}}' +
          '.vh-ui [style*="cursor:pointer"]{transition:filter .15s ease,transform .15s ease}' +
          '.vh-ui [style*="cursor:pointer"]:hover{filter:brightness(1.15)}' +
          '.vh-ui [style*="cursor:pointer"]:active{transform:scale(.97)}' +
          '.vh-ui ::-webkit-scrollbar{width:8px}.vh-ui ::-webkit-scrollbar-thumb{background:rgba(255,255,255,.18);border-radius:8px}' +
          '.vh-ui b{font-weight:700;letter-spacing:.2px}' +
          '.vh-ui[style*="backdrop-filter"]::before,.vh-ui [style*="backdrop-filter"]::before{content:"";position:absolute;top:0;left:18px;' +
          `right:18px;height:1px;background:linear-gradient(90deg,transparent,${VH_ACCENT[0]},${VH_ACCENT[1]},transparent);pointer-events:none}`;
        document.body.append(css, this.shield, this.toasts);
      }
      this.shield.textContent = PAUSED ? '⏸ 這個分頁暫停擋廣告中（點這裡恢復）'
        : `🛡 已攔截 ${this.count} 次` + (this.saved ? `｜省下 ${this.saved} 個廣告請求` : '');
      if (PAUSED) this.shield.style.background = 'linear-gradient(135deg,rgba(245,158,11,.97),rgba(234,88,12,.97))';
      while (this.pending.length) this.toast(...this.pending.shift());
    },

    // ---- 收集器：列出這頁連到的其他網站 ----
    openPanel() {
      if (this.panel) {
        const wasList = this.panel.dataset.kind === 'list';
        this.panel.remove(); this.panel = null;
        if (wasList) return;   // 再點一次盾牌 = 關閉清單
      }

      // 統計每個網域連了幾次（實際載入的 + 被擋的）
      const stat = {};
      for (const e of performance.getEntriesByType('resource')) {
        let h; try { h = new URL(e.name).hostname; } catch (err) { continue; }
        const b = baseOf(h);
        if (b === HOME) continue;
        stat[b] = stat[b] || { n: 0, blocked: 0, how: {}, hosts: {} };
        stat[b].n++;
        stat[b].hosts[h] = 1;                              // 完整網址（例如 s.pemsrv.com），拿來比對廣告清單
        const how = { img: '圖片', script: '程式', xmlhttprequest: '資料', fetch: '資料', beacon: '追蹤',
          iframe: '框框', video: '影片', audio: '聲音', css: 'CSS', link: '預先載入', other: '其他' }[e.initiatorType] || e.initiatorType;
        stat[b].how[how] = 1;
      }
      for (const [b, n] of Object.entries(this.blockedHosts)) {
        stat[b] = stat[b] || { n: 0, blocked: 0, how: {}, hosts: {} };
        stat[b].blocked += n;
      }
      const rows = Object.entries(stat).sort((a, b) => (b[1].n + b[1].blocked) - (a[1].n + a[1].blocked));

      const p = this.panel = document.createElement('div');
      p.className = 'vh-ui'; vhWatch(p);
      p.dataset.kind = 'list';
      p.style.cssText = 'position:fixed;bottom:60px;left:20px;z-index:2147483647;background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;color:#fff;' +
        'padding:12px 14px;border-radius:16px;font:13px/1.6 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;width:380px;max-height:70vh;overflow-y:auto;' +
        'box-shadow:0 20px 60px rgba(0,0,0,.5),0 0 0 1px rgba(0,0,0,.25);';
      fitMobile(p);
      if (PAUSED) {
        const pb = document.createElement('div');
        pb.style.cssText = 'margin-bottom:10px;padding:8px;background:rgba(212,146,10,.20);border:1px solid rgba(212,146,10,.35);border-radius:10px;';
        pb.innerHTML = '⏸ <b>這個分頁暫停擋廣告中</b><br><small>關掉分頁就會自動恢復</small> ';
        const go = document.createElement('span');
        go.textContent = '▶ 現在恢復';
        go.style.cssText = 'cursor:pointer;background:#16a34a;padding:2px 10px;border-radius:8px;';
        go.addEventListener('click', () => setPaused(false));
        pb.appendChild(go);
        p.appendChild(pb);
      }

      // 最近攔截了什麼、為什麼
      const evBox = document.createElement('div');
      evBox.innerHTML = '<b>最近攔截</b>' + (events.length ? '' : '<div style="opacity:.7;font-size:12px">這個分頁還沒有攔截任何東西</div>');
      for (const ev of events.slice(0, 12)) {
        const row = document.createElement('div');
        row.style.cssText = 'margin-top:4px;padding:4px 8px;background:rgba(255,255,255,.06);border-radius:10px;font-size:12px;';
        const head = document.createElement('div');
        head.textContent = `${ev.time}　${T(ev.what)}${ev.n > 1 ? ` ×${ev.n}` : ''}${ev.host ? (VH_EN ? ` (${ev.host})` : `（${ev.host}）`) : ''}`;
        const why = document.createElement('div');
        why.style.cssText = 'opacity:.7;';
        why.textContent = ev.why ? '原因：' + ev.why : '';
        const wrong = document.createElement('span');
        wrong.textContent = '這是誤擋？';
        wrong.style.cssText = 'float:right;color:#8cf;text-decoration:underline;cursor:pointer;';
        wrong.addEventListener('click', () => reportWrong(ev));
        head.prepend(wrong);
        row.append(head, why);
        evBox.appendChild(row);
      }
      p.appendChild(evBox);

      const hostsTitle = document.createElement('div');
      hostsTitle.innerHTML = '<br><b>這頁連到的其他網站</b><div style="opacity:.7;font-size:12px">' +
        '影片和圖片常放在網站自己的另一個網域（例如 phncdn.com），封鎖前先確認不是它</div>';
      p.appendChild(hostsTitle);

      if (!rows.length) p.insertAdjacentHTML('beforeend', '<div style="margin-top:8px">目前沒有</div>');

      // 🤖 問 AI：判斷還沒被內建規則擋的網域
      const aiTags = {};                                   // 網域 → 顯示 AI 結果的那一格
      const OWN = new Set((site && site.ownDomains) || []);
      const unknown = rows.map(([b]) => b).filter(b => !AD_RE.test(b) && !OWN.has(b)).slice(0, 30);
      if (unknown.length) {
        const aiBar = document.createElement('div');
        aiBar.style.cssText = 'margin-top:6px;font-size:12px;';
        const aiBtn = document.createElement('span');
        aiBtn.textContent = `🔍 檢查這 ${unknown.length} 個是不是廣告`;
        aiBtn.title = '用電腦版裡的公開廣告清單比對（免費）；有設定 AI 金鑰才會再問 AI。只給建議，封不封鎖你決定';
        aiBtn.style.cssText = 'cursor:pointer;background:#7c5cff;padding:3px 10px;border-radius:8px;';
        const aiMsg = document.createElement('span');
        aiMsg.style.cssText = 'margin-left:8px;opacity:.8;';
        aiBtn.addEventListener('click', async () => {
          if (aiBtn.dataset.busy) return;
          aiBtn.dataset.busy = '1';
          aiMsg.textContent = '檢查中…（第一次要下載清單，約幾秒）';
          try {
            const hostMap = {};
            for (const d of unknown) hostMap[d] = Object.keys(stat[d].hosts || {}).slice(0, 20);
            const res = await askAi(unknown, hostMap);
            let n = 0;
            for (const [d, r] of Object.entries(res)) {
              const tag = aiTags[d];
              if (!tag) continue;
              tag.textContent = (r.block ? '⚠ ' : r.label === '不確定' ? '？ ' : '✓ ') + r.label + (r.reason ? '：' + r.reason : '');
              tag.style.color = r.block ? '#ff8a80' : r.label === '不確定' ? '#bbb' : '#a5d6a7';
              if (r.block) n++;
            }
            aiMsg.textContent = n ? `建議封鎖 ${n} 個（紅字），確認後按「封鎖」` : '沒有找到已知的廣告';
          } catch (err) {
            aiMsg.textContent = '❌ ' + err.message;
          }
          delete aiBtn.dataset.busy;
        });
        aiBar.append(aiBtn, aiMsg);
        p.appendChild(aiBar);
      }

      for (const [b, st] of rows) {
        const builtIn = AD_RE.test(b);
        const mine = userBlock.has(b);
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;align-items:center;gap:8px;margin-top:6px;padding:4px 8px;background:rgba(255,255,255,.06);border-radius:10px;';
        const name = document.createElement('div');
        name.style.cssText = 'flex:1;min-width:0;';
        const dom = document.createElement('div');
        dom.style.cssText = 'font-weight:bold;word-break:break-all;';
        dom.textContent = b;
        const tag = aiTags[b] = document.createElement('div');   // 「🔍 檢查」的結果會填在這裡
        tag.style.cssText = 'font-size:11px;';
        if (OWN.has(b)) {
          tag.textContent = '✓ 網站自己的影片／圖片伺服器（封鎖了影片會播不了）';
          tag.style.color = '#a5d6a7';
        }
        const info = document.createElement('div');
        info.style.cssText = 'font-size:11px;opacity:.6;';
        name.append(dom, tag, info);
        const hows = Object.keys(st.how).join('、');
        info.textContent = (st.blocked ? `擋 ${st.blocked}` : '') + (st.blocked && st.n ? '｜' : '') +
          (st.n ? `載入 ${st.n}${hows ? '（' + hows + '）' : ''}` : '');
        const btn = document.createElement('span');
        btn.style.cssText = 'cursor:pointer;padding:2px 8px;border-radius:8px;font-size:12px;white-space:nowrap;';
        if (builtIn) {
          btn.textContent = '內建已擋';
          btn.style.background = '#16a34a';
          btn.style.cursor = 'default';
        } else {
          btn.textContent = mine ? '解除封鎖' : '封鎖';
          btn.style.background = mine ? 'rgba(255,255,255,.14)' : OWN.has(b) ? 'rgba(255,255,255,.14)' : '#dc2626';
          btn.addEventListener('click', () => {
            if (!userBlock.has(b) && OWN.has(b) &&
                !vhConfirm(`${b} 是這個網站自己的影片／圖片伺服器，封鎖後影片可能播不了。\n確定要封鎖嗎？`)) return;
            if (userBlock.has(b)) userBlock.delete(b); else userBlock.add(b);
            store.set('userBlock', [...userBlock]);
            btn.textContent = userBlock.has(b) ? '解除封鎖' : '封鎖';
            btn.style.background = userBlock.has(b) ? 'rgba(255,255,255,.14)' : '#dc2626';
          });
        }
        row.append(name, btn);
        p.appendChild(row);
      }

      const foot = document.createElement('div');
      foot.style.cssText = 'margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;';
      const copy = document.createElement('span');
      copy.textContent = '📋 複製我的黑名單';
      copy.style.cssText = 'cursor:pointer;background:#2f7cf6;padding:3px 10px;border-radius:8px;';
      copy.addEventListener('click', () => {
        const text = [...userBlock].join('\n') || '（黑名單是空的）';
        navigator.clipboard.writeText(text).then(() => { copy.textContent = '✅ 已複製'; }, () => { vhPrompt('複製下面的內容：', text); });
      });
      const note = document.createElement('div');
      note.style.cssText = 'font-size:12px;opacity:.7;width:100%;';
      note.textContent = `我的黑名單：${userBlock.size} 個網域｜封鎖後重新整理網頁生效`;
      const mkBtn = (text, color, fn) => {
        const b = document.createElement('span');
        b.textContent = text;
        b.style.cssText = `cursor:pointer;background:${color};padding:3px 10px;border-radius:8px;`;
        b.addEventListener('click', fn);
        return b;
      };
      const settingsBtn = mkBtn('⚙ 功能開關', 'rgba(255,255,255,.14)', () => this.actions.settings && this.actions.settings());
      const diagBtn = mkBtn('🔧 診斷', '#7c5cff', () => this.actions.diagnose && this.actions.diagnose());
      const healthBtn = mkBtn('🩺 狀態檢查', '#0d9488', () => this.actions.health && this.actions.health());
      const reportBtn = mkBtn('🐞 回報網站壞了', '#dc2626', () => this.actions.report && this.actions.report());
      const fbBtn = mkBtn('💬 意見回饋', '#2563eb', () => this.actions.feedback && this.actions.feedback());   // v3.26.0
      const pauseBtn = PAUSED
        ? mkBtn('▶ 恢復擋廣告', '#16a34a', () => setPaused(false))
        : mkBtn('⏸ 這個分頁先暫停擋廣告', '#b7791f', () => {
          if (vhConfirm('這個分頁先暫停擋廣告、擋彈窗嗎？\n\n網頁會重新整理。關掉這個分頁就會自動恢復，其他分頁不受影響。')) setPaused(true);
        });
      const langBtn = mkBtn(VH_EN ? '🌐 中文' : '🌐 English', 'rgba(255,255,255,.14)', () => setLang(VH_EN ? 'zh' : 'en'));   // v3.23.0
      foot.append(copy, settingsBtn, healthBtn, diagBtn, reportBtn, fbBtn, pauseBtn, langBtn, note);
      p.appendChild(foot);

      document.body.appendChild(p);
    },

    toast(msg, url) {
      const t = document.createElement('div');
      t.style.cssText = 'background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;color:#fff;padding:8px 12px;border-radius:12px;' +
        'font:13px/1.5 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;box-shadow:0 12px 32px rgba(0,0,0,.4);word-break:break-all;';
      const line = document.createElement('div');
      line.textContent = '🛡 ' + msg;
      t.appendChild(line);
      if (url) {
        const host = document.createElement('div');
        host.style.cssText = 'opacity:.7;font-size:12px;';
        try { host.textContent = new URL(url, location.href).hostname; } catch (e) {}
        const go = document.createElement('span');
        go.textContent = '我確定要開啟';
        go.style.cssText = 'color:#8cf;text-decoration:underline;cursor:pointer;font-size:12px;';
        go.addEventListener('click', () => { t.remove(); if (ui.realOpen) ui.realOpen.call(PW, url, '_blank', 'noopener'); });
        t.append(host, go);
      }
      this.toasts.appendChild(t);
      setTimeout(() => t.remove(), 7000);
    },
  };

  /* ==================================================================
   * 第二層：網站轉接器
   * ================================================================== */

  const ALL = ['security', 'saveData', 'autoSkip', 'videoStatus', 'estimator', 'listLabels', 'download', 'selfLearn', 'bossKey', 'leavePause', 'startMuted', 'disguise'];

  // 只擋廣告、不下載的網站共用的功能清單
  const ADBLOCK_ONLY = ['security', 'saveData', 'hideAds', 'autoSkip', 'videoStatus', 'estimator', 'listLabels', 'bossKey', 'leavePause', 'startMuted', 'disguise'];
  const TUBE_LIMITS = ['不提供下載', '剛加入，還沒有這個網站專屬的擋廣告規則；有漏掉的廣告請回報'];

  const SITES = [
    {
      name: 'Pornhub',
      match: /(^|\.)pornhub\.com$/,
      features: ALL,
      // 影片前廣告清單、側邊廣告都是跟 Pornhub 自己的 /_xa/ads… 要的
      adPath: /^\/_xa\/ads/,
      // 網站自己的影片、圖片伺服器：封鎖了網站就壞掉
      ownDomains: ['phncdn.com'],
      // 以下參考 uBlock Origin 的規則庫（uBlockOrigin/uAssets），用自己的程式碼重新實作
      rules: {
        // uBlock：pornhub.*##.watchpageAd 等 → 藏起廣告區塊
        hide: ['.watchpageAd', '.middleAdContainer', '.mgp_overlayContainer', '#pb_block', '.js-adsRemoveButton',
          '.ad-tabSplit', '#js-abContainterMain', '.emptyBlockSpace', '#relatedVideosCenter > .wrapVideoBlock',
          'a[href^="http://ads.trafficjunky.net/"]', '.livesex', '.realsex', '.joinNowCPPBtn', '.js_joinNowCPPBtn',
          'div[id^="customSkin"]'],
        // uBlock：+js(set, abp1, 1) → 設定一個值，讓網站改走比較少廣告的版本
        setGlobals: { abp1: 1 },
        // uBlock：+js(acs, Object.defineProperty, trafficjunky)、+js(rmnt, script, /interstitial/)
        //   → 網頁裡的程式，同一組的字「全部都有」才不讓它執行（條件嚴格，避免誤傷正常程式）
        blockInlineScript: [[/trafficjunky/, /Object\.defineProperty/], [/\/interstitial\?/]],
        // uBlock：+js(nostif, adsbytrafficjunkycontext) → 取消「幾秒後載入廣告」的計時器
        blockTimeout: [/adsbytrafficjunkycontext/],
        // 影片前廣告的設定改名，播放器就找不到（概念同 uBlock 的 json-prune）
        renameKeys: ['adRollGlobalConfig'],
      },
      isVideoPage: () => location.pathname.includes('view_video'),
      findSources: findPhSources,
      limits: ['寫在網頁最開頭的廣告程式仍會被瀏覽器先下載（腳本只能讓它不執行）',
               'Pornhub 改版時，網站專屬規則可能失效（盾牌數字突然變很少就是徵兆）'],
    },
    {
      name: 'XVideos',
      match: /(^|\.)xvideos\.com$/,
      features: ALL,
      // uBlock：||xvideos.com/lvcsm/abck-banners/
      adPath: /^\/lvcsm\/abck-banners\//,
      ownDomains: ['xvideos-cdn.com'],
      rules: {
        // uBlock：xvideos.com##a[href*="/go.php?"][href*="&ad="]
        hide: ['a[href*="/go.php?"][href*="&ad="]'],
        // uBlock：+js(aeld, click, ShouldShow) → 不讓「點哪裡都開廣告」的監聽器裝上去
        blockListeners: [{ type: 'click', match: /ShouldShow/ }],
      },
      isVideoPage: () => /setVideo(UrlHigh|UrlLow|HLS)/.test(document.documentElement.innerHTML),
      findSources: findXvSources,
      limits: ['720p 以上是切片，在瀏覽器裡下載完要轉 MP4，大檔建議用「🖥 送到電腦版」'],
    },
    {
      name: 'XNXX',
      match: /(^|\.)xnxx\.com$/,
      features: ALL,
      // 跟 XVideos 同一家公司，播放器寫法一樣
      ownDomains: ['xnxx-cdn.com', 'xvideos-cdn.com'],
      rules: { blockListeners: [{ type: 'click', match: /ShouldShow/ }] },
      isVideoPage: () => /setVideo(UrlHigh|UrlLow|HLS)/.test(document.documentElement.innerHTML),
      findSources: findXvSources,
      limits: ['剛加入；跟 XVideos 用同一套方法，有問題請回報'],
    },
    {
      name: 'xHamster',
      match: /(^|\.)xhamster\d*\.(com|desi|one)$/,
      features: ALL,
      ownDomains: ['xhcdn.com'],
      watch: xhWatch,
      isVideoPage: () => /\/videos\//.test(location.pathname) || !!(PW.initials && PW.initials.xplayerSettings),
      findSources: findXhSources,
      limits: ['加密的網址會自動解開；網站換新加密法時，先按播放就讀得到畫質'],
    },
    {
      name: 'YouPorn',
      match: /(^|\.)youporn\.com$/,
      features: ALL,
      // 跟 Pornhub 同一套廣告系統：影片前廣告向網站自己的 /_xa/ads… 要、看完回報到 /_xa/fla/log
      adPath: /^\/_xa\/(ads|fla)/,
      ownDomains: ['ypncdn.com'],
      rules: { renameKeys: ['adRollGlobalConfig'] },   // 影片前廣告的設定，改名後播放器就找不到
      isVideoPage: () => /mediaDefinition/.test(document.documentElement.innerHTML),
      findSources: findAyloSources,
      limits: ['剛加入；跟 Pornhub 同一家公司，有問題請回報'],
    },
    {
      name: 'RedTube',
      match: /(^|\.)redtube\.com$/,
      features: ALL,
      // 跟 Pornhub 同一套廣告系統：影片前廣告向網站自己的 /_xa/ads… 要、看完回報到 /_xa/fla/log
      adPath: /^\/_xa\/(ads|fla)/,
      ownDomains: ['rdtcdn.com'],
      rules: { renameKeys: ['adRollGlobalConfig'] },   // 影片前廣告的設定，改名後播放器就找不到
      isVideoPage: () => /mediaDefinition/.test(document.documentElement.innerHTML),
      findSources: findAyloSources,
      limits: ['剛加入；跟 Pornhub 同一家公司，有問題請回報'],
    },
    // 盜版轉貼站：只開防護和隱藏廣告
    // 不開下載：內容多為片商作品的轉載
    { name: 'Jable', match: /(^|\.)jable\.tv$/,
      features: ['security', 'saveData', 'hideAds', 'autoSkip', 'videoStatus', 'estimator', 'listLabels', 'bossKey', 'leavePause', 'startMuted', 'disguise'],
      limits: ['不提供下載（內容多為片商作品的轉載）'] },
    // MissAV：按播放時會開 /pop?url=廣告商 的新分頁
    // 不開下載：內容多為片商作品的轉載
    { name: 'MissAV', match: /(^|\.)missav[^.]*\.[a-z]+$/, adPath: /^\/pop/,
      features: ['security', 'saveData', 'hideAds', 'autoSkip', 'videoStatus', 'estimator', 'listLabels', 'bossKey', 'leavePause', 'startMuted', 'disguise'],
      limits: ['不提供下載（內容多為片商作品的轉載）', 'MissAV 常換網址；換到不是 missav 開頭的網址時腳本不會啟動'] },
    // 其他影片網站（參考 ThePornDude 的影片網站排行）：只開擋廣告、預估時間，不開下載
    //   這些網站很多影片是片商作品的轉載；xHamster 之後測試穩定再考慮加下載
    { name: 'Eporner', match: /(^|\.)eporner\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'HQporner', match: /(^|\.)hqporner\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'Beeg', match: /(^|\.)beeg\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'YourPorn', match: /(^|\.)sxyprn\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    // SpankBang：使用者上傳為主 → 開下載。影片位址在網頁的 stream_data 裡（跟 yt-dlp 讀的地方一樣）
    { name: 'SpankBang', match: /(^|\.)spankbang\.com$/, features: [...ALL, 'hideAds'], ownDomains: ['sb-cd.com'],
      isVideoPage: () => /\/video\//.test(location.pathname), findSources: findSbSources,
      limits: ['剛加入下載，還沒在真網站測過；讀不到畫質時會「交給電腦版」'] },
    { name: 'XMoviesForYou', match: /(^|\.)xmoviesforyou\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'PornTrex', match: /(^|\.)porntrex\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    // YouJizz：使用者上傳為主 → 開下載。影片位址在網頁的 dataEncodings 裡（各畫質的 MP4）
    { name: 'YouJizz', match: /(^|\.)youjizz\.com$/, features: [...ALL, 'hideAds'],
      // 播放器（Fluid Player）的影片前廣告：蓋在影片上的透明「點了就開廣告」層、廣告的按鈕
      rules: { hide: ['.vast_clickthrough_layer', '[id^="vast_clickthrough_layer"]', '.fluid_ad_cta'],
               // 全螢幕時會重新播廣告：網站呼叫 fluidPlayer(…, { vastOptions: 廣告清單 }) → 把清單拿掉
               pruneCallArgs: [{ fn: 'fluidPlayer', keys: ['vastOptions'] }] },
      isVideoPage: () => /\/videos\//.test(location.pathname), findSources: findYjSources,
      limits: ['剛加入下載，還沒有這個網站專屬的擋廣告規則'] },
    { name: 'PornOne', match: /(^|\.)(pornone|vporn)\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: '3Movs', match: /(^|\.)3movs\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    // Tube8：跟 YouPorn、RedTube 同一家（Aylo），影片清單一樣叫 mediaDefinition
    { name: 'Tube8', match: /(^|\.)tube8\.com$/, features: [...ALL, 'hideAds'], ownDomains: ['t8cdn.com'],
      adPath: /^\/_xa\/(ads|fla)/, rules: { renameKeys: ['adRollGlobalConfig'] },
      isVideoPage: () => /mediaDefinition/.test(document.documentElement.innerHTML), findSources: findAyloSources,
      limits: ['剛加入下載；跟 YouPorn 同一家公司，有問題請回報'] },
    { name: 'PornDig', match: /(^|\.)porndig\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'CumLouder', match: /(^|\.)cumlouder\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'TXXX', match: /(^|\.)txxx\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    { name: 'PornDoe', match: /(^|\.)porndoe\.com$/, features: ADBLOCK_ONLY, limits: TUBE_LIMITS },
    // Hanime1：動畫轉貼站
    // 不開下載：內容多為動畫公司作品的轉載
    { name: 'Hanime1', match: /(^|\.)hanime1\.me$/,
      features: ['security', 'saveData', 'hideAds', 'autoSkip', 'videoStatus', 'estimator', 'listLabels', 'bossKey', 'leavePause', 'startMuted', 'disguise'],
      limits: ['不提供下載（內容多為動畫公司作品的轉載）', '剛加入，還沒有這個網站專屬的擋廣告規則；有漏掉的廣告請回報'] },
  ];

  const site = SITES.find(s => s.match.test(HOST));
  if (!site) return;
  siteAdPath = site.adPath || null;
  if (site.rules) site.features = ['siteRules', ...site.features];

  // ---- XVideos：影片網址藏在網頁原始碼 ----
  async function findXvSources() {
    const html = document.documentElement.innerHTML;
    const pick = re => { const m = html.match(re); return m ? m[1].replace(/\\\//g, '/') : null; };
    const title = pick(/setVideoTitle\(\s*'([^']*)'/) || document.title;
    const list = [];

    const hls = pick(/setVideoHLS\(\s*'([^']+)'/);
    if (hls) {
      try {
        for (const v of parseMaster(await getData(hls, 'text'), hls)) {
          list.push({ label: v.height + 'p', height: v.height, kind: 'hls', url: v.url, bw: v.bw, audio: v.audio });
        }
      } catch (e) {}
    }
    const high = pick(/setVideoUrlHigh\(\s*'([^']+)'/);
    const low = pick(/setVideoUrlLow\(\s*'([^']+)'/);
    if (high) list.push({ label: '高畫質（約 360～480p）', height: 480, kind: 'mp4', url: high });
    if (low) list.push({ label: '低畫質（約 240p）', height: 240, kind: 'mp4', url: low });

    list.sort((a, b) => b.height - a.height);
    return { title, list };
  }

  // ---- YouPorn、RedTube（跟 Pornhub 同一家 Aylo）：影片清單寫在網頁裡的 mediaDefinition(s) ----
  // 從網頁原始碼找出 "mediaDefinitions": [ … ] 這一段，括號配對後當 JSON 讀
  function readJsonArrayAfter(html, keyRe) {
    const m = keyRe.exec(html);
    if (!m) return null;
    let i = html.indexOf('[', m.index + m[0].length - 1), depth = 0, inStr = false, esc = false;
    if (i < 0) return null;
    for (let j = i; j < html.length && j < i + 200000; j++) {
      const c = html[j];
      if (inStr) { if (esc) esc = false; else if (c === '\\') esc = true; else if (c === '"') inStr = false; continue; }
      if (c === '"') inStr = true;
      else if (c === '[') depth++;
      else if (c === ']' && --depth === 0) {
        try { return JSON.parse(html.slice(i, j + 1)); } catch (e) { return null; }
      }
    }
    return null;
  }

  async function findAyloSources() {
    const html = document.documentElement.innerHTML;
    const og = document.querySelector('meta[property="og:title"]');
    const title = (og && og.content) || document.title;
    const defs = readJsonArrayAfter(html, /["']?mediaDefinitions?["']?\s*[:=]\s*/g) || [];
    const list = [];
    // MP4：清單裡的網址要再問一次，才拿到各畫質（跟 Pornhub 一樣）
    for (const d of defs.filter(d => d && d.format === 'mp4' && d.videoUrl)) {
      try {
        const arr = JSON.parse(await getData(new URL(d.videoUrl, location.href).href, 'text'));
        for (const x of Array.isArray(arr) ? arr : []) {
          const h = +x.quality;
          if (x.videoUrl && h && !list.some(y => y.height === h)) list.push({ label: h + 'p', height: h, kind: 'mp4', url: x.videoUrl });
        }
      } catch (e) {}
      break;
    }
    for (const d of defs) {
      if (!d || d.format !== 'hls' || !d.videoUrl) continue;
      const h = +(Array.isArray(d.quality) ? d.quality[0] : d.quality);
      if (!h || list.some(x => x.height === h)) continue;
      list.push({ label: h + 'p', height: h, kind: 'hls', url: new URL(d.videoUrl, location.href).href });
    }
    list.sort((a, b) => b.height - a.height);
    return { title, list };
  }

  // ---- YouJizz：dataEncodings = [{ quality: "720", filename: "//…h264.mp4?…" }, …]（也有 .m3u8 的）----
  async function findYjSources() {
    const og = document.querySelector('meta[property="og:title"]');
    const title = (og && og.content) || document.title;
    const encs = (Array.isArray(PW.dataEncodings) && PW.dataEncodings)
      || readJsonArrayAfter(document.documentElement.innerHTML, /dataEncodings\s*=\s*/g) || [];
    const list = [];
    for (const e of encs) {                          // 先收 MP4（下載最快、不用接片段）
      const h = parseInt(e && e.quality, 10);
      const f = e && e.filename;
      if (!h || typeof f !== 'string' || /\.m3u8/.test(f) || list.some(x => x.height === h)) continue;
      list.push({ label: h + 'p', height: h, kind: 'mp4', url: new URL(f, location.href).href });
    }
    for (const e of encs) {                          // MP4 沒有的畫質才用 HLS
      const h = parseInt(e && e.quality, 10);
      const f = e && e.filename;
      if (!h || typeof f !== 'string' || !/\.m3u8/.test(f) || list.some(x => x.height === h)) continue;
      list.push({ label: h + 'p', height: h, kind: 'hls', url: new URL(f, location.href).href });
    }
    list.sort((a, b) => b.height - a.height);
    if (!list.length) list.push({ label: '交給電腦版找畫質', height: 0, kind: 'page', url: '' });
    return { title, list };
  }

  // ---- SpankBang：stream_data = { '240p': ['網址'], '720p': [...], 'm3u8': [...] } ----
  async function findSbSources() {
    const og = document.querySelector('meta[property="og:title"]');
    const title = (og && og.content) || document.title;
    let sd = PW.stream_data;
    if (!sd || typeof sd !== 'object') {             // 不是全域變數時，從網頁原始碼裡撈
      sd = {};
      const m = document.documentElement.innerHTML.match(/stream_data\s*=\s*\{([\s\S]*?)\}\s*;/);
      if (m) for (const x of m[1].matchAll(/['"]([\w]+)['"]\s*:\s*\[\s*['"]([^'"]+)['"]/g)) sd[x[1]] = [x[2]];
    }
    const list = [];
    for (const [k, v] of Object.entries(sd)) {
      const u = Array.isArray(v) ? v[0] : v;
      const h = k === '4k' ? 2160 : parseInt(k, 10);
      if (!h || typeof u !== 'string' || !/^(https?:)?\/\//.test(u) || list.some(x => x.height === h)) continue;
      list.push({ label: h + 'p', height: h, kind: /\.m3u8/.test(u) || /^m3u8/.test(k) ? 'hls' : 'mp4', url: new URL(u, location.href).href });
    }
    list.sort((a, b) => b.height - a.height);
    if (!list.length) list.push({ label: '交給電腦版找畫質', height: 0, kind: 'page', url: '' });
    return { title, list };
  }

  // ---- xHamster：影片資訊在網頁的 window.initials 裡（xplayerSettings.sources）----
  // 網址被網站加密成一串 16 進位字（例如 "050dc4c6…"）：
  //   第 1 個位元組＝用哪一種算法（1～7），第 2～5 個＝起始數字（seed），後面＝密文
  //   用算法產生一串「鑰匙」位元組，跟密文逐個 XOR 就還原成網址（跟 yt-dlp 的解法一樣）
  // 解不出來時（網站常換加密法；2026-12 又換了一次），改用播放器自己載入的清單網址：按播放後就讀得到（v3.29.12）
  // 還沒播放就先給一行「交給電腦版找畫質」（電腦版的 yt-dlp 會處理）
  const xhSeen = [];                                 // 這一頁的播放器載入過的 .m3u8（舊 → 新）
  let xhOnSeen = null;                               // 又看到新的清單時通知下載面板
  function xhNote(name) {
    try {
      const u = new URL(name);
      if (u.protocol !== 'https:' || !/(^|\.)xhcdn\.com$/.test(u.hostname) || !/\.m3u8$/i.test(u.pathname)) return;
      if (xhSeen.includes(u.href)) return;
      xhSeen.push(u.href);
      if (xhSeen.length > 20) xhSeen.shift();
      if (xhOnSeen) xhOnSeen();
    } catch (e) {}
  }
  // 只看瀏覽器的載入紀錄，不改網頁的程式；一開始就看，才不會漏掉
  function xhWatch() {
    new PerformanceObserver(l => { for (const e of l.getEntries()) xhNote(e.name); }).observe({ type: 'resource', buffered: true });
  }
  // 從看到的清單裡找「畫質總表」：網址有 /multi= 的先試，其他的由新到舊；單一畫質的清單讀出來是空的，會跳過
  async function xhFromPlayer() {
    const isMulti = u => /\/multi=/.test(u);
    const urls = [...xhSeen].reverse();
    for (const u of [...urls.filter(isMulti), ...urls.filter(u => !isMulti(u))].slice(0, 5)) {
      try {
        const list = parseMaster(await getData(u, 'text'), u).filter(v => v.height)
          .map(v => ({ label: v.height + 'p', height: v.height, kind: 'hls', url: v.url, bw: v.bw, audio: v.audio }));
        if (list.length) return list.sort((a, b) => b.height - a.height);
      } catch (e) {}
    }
    return null;
  }
  function xhDecodeHex(hex) {
    if (!/^[0-9a-f]{12,}$/i.test(hex)) return null;
    const b = hex.match(/../g).map(x => parseInt(x, 16));
    let s = b[1] | (b[2] << 8) | (b[3] << 16) | (b[4] << 24);
    const M = Math.imul;                             // 32 位元乘法（跟網站的算法一樣會溢位）
    const ALGO = {
      1: () => (s = (M(s, 1664525) + 1013904223) | 0),
      2: () => { let t = s ^ (s << 13); t ^= t >>> 17; return (s = t ^ (t << 5)); },
      3: () => { s = (s + 0x9e3779b9) | 0; let t = s ^ (s >>> 16); t = M(t, 0x85ebca77); t ^= t >>> 13; t = M(t, 0xc2b2ae3d); return t ^ (t >>> 16); },
      4: () => { s = (s + 0x6d2b79f5) | 0; let t = (s << 7) | (s >>> 25); t = (t + 0x9e3779b9) | 0; t ^= t >>> 11; return M(t, 0x27d4eb2d); },
      5: () => { let t = s ^ (s << 7); t ^= t >>> 9; t ^= t << 8; return (s = (t + 0xa5a5a5a5) | 0); },
      6: () => { s = (M(s, 0x2c9277b5) + 0xac564b05) | 0; const t = s ^ (s >>> 18); return t >>> ((s >>> 27) & 31); },
      7: () => { s = (s + 0x9e3779b9) | 0; let t = s ^ (s << 5); t = M(t, 0x7feb352d); t ^= t >>> 15; return M(t, 0x846ca68b); },
    };
    const next = ALGO[b[0]];
    if (!next) return null;                          // 網站換了新算法 → 交給電腦版
    let out = '';
    for (let i = 5; i < b.length; i++) out += String.fromCharCode(b[i] ^ (next() & 0xff));
    return out;
  }
  // 網址可能是：一般網址、整串都是密文、或只有路徑第一段是密文
  function xhUrl(raw) {
    if (typeof raw !== 'string' || !raw) return null;
    let u = /^[0-9a-f]+$/i.test(raw) ? xhDecodeHex(raw) : raw;
    if (!u || !/^(https?:)?\/\//.test(u)) return null;
    try {
      const p = new URL(u, location.href);
      const m = p.pathname.match(/^\/([0-9a-f]{12,})([/,].+)$/i);
      if (m) { const d = xhDecodeHex(m[1]); if (!d) return null; p.pathname = '/' + d + m[2]; }
      return p.href;
    } catch (e) { return null; }
  }
  async function findXhSources() {
    const ini = PW.initials || {};
    const vm = ini.videoModel || {};
    const title = vm.title || (document.querySelector('meta[property="og:title"]') || {}).content || document.title;
    const srcs = (ini.xplayerSettings && ini.xplayerSettings.sources) || {};
    const list = [];
    const add = item => { if (item.height && !list.some(x => x.height === item.height)) list.push(item); };
    // 先試 h264（Windows 內建播放器都能播），都失敗才用 av1
    const cands = [];
    for (const codec of ['h264', 'av1', 'mp4']) {
      const h = srcs.hls && srcs.hls[codec];
      if (h) cands.push(h.url, h.fallback);
      const std = srcs.standard && srcs.standard[codec];
      for (const x of Array.isArray(std) ? std : []) cands.push({ q: x.quality || x.label, u: x.url }, { q: x.quality || x.label, u: x.fallback });
    }
    if (srcs.hls && !srcs.hls.h264) cands.push(srcs.hls.url, srcs.hls.fallback);
    const tried = new Set();
    for (const c of cands) {
      const u = xhUrl(c && typeof c === 'object' ? c.u : c);
      if (!u || tried.has(u)) continue;
      tried.add(u);
      if (/\.m3u8(\?|$)/.test(u)) {
        if (list.length) continue;                   // 已經有一份畫質清單就夠了（備用網址不用再抓）
        try {
          for (const v of parseMaster(await getData(u, 'text'), u)) add({ label: v.height + 'p', height: v.height, kind: 'hls', url: v.url, bw: v.bw, audio: v.audio });
        } catch (e) {}
      } else {
        const h = parseInt(c && c.q, 10);
        if (h) add({ label: h + 'p', height: h, kind: 'mp4', url: u });
      }
    }
    list.sort((a, b) => b.height - a.height);
    if (!list.length && (vm.id || ini.xplayerSettings)) {
      list.push({ label: '交給電腦版找畫質', height: 0, kind: 'page', url: '', wait: true });
      return { title, list, refresh: xhFromPlayer, onSeen: f => { xhOnSeen = f; } };
    }
    return { title, list };
  }

  // ---- Pornhub：影片網址在 flashvars 變數裡 ----
  async function findPhSources() {
    const key = Object.keys(PW).find(k => k.startsWith('flashvars_'));
    if (!key) return { title: document.title, list: [] };
    const fv = PW[key];
    const title = fv.video_title || document.title;
    const defs = fv.mediaDefinitions || [];
    const list = [];

    const mp4Def = defs.find(d => d.format === 'mp4' && d.videoUrl);
    if (mp4Def) {
      try {
        const arr = JSON.parse(await getData(mp4Def.videoUrl, 'text'));
        for (const d of arr) {
          if (d.videoUrl) list.push({ label: d.quality + 'p', height: +d.quality, kind: 'mp4', url: d.videoUrl });
        }
      } catch (e) {}
    }
    for (const d of defs) {
      if (d.format !== 'hls' || !d.videoUrl) continue;
      const h = +(Array.isArray(d.quality) ? d.quality[0] : d.quality);
      if (!h || list.some(x => x.height === h)) continue;
      list.push({ label: h + 'p', height: h, kind: 'hls', url: d.videoUrl });
    }

    list.sort((a, b) => b.height - a.height);
    return { title, list };
  }

  /* ==================================================================
   * 第三層：功能模組
   *   early: true → 網頁一開始就啟動（要比廣告程式早）
   *   其他的 → 網頁載入完成後才啟動，而且只在主頁面（不在框框裡）
   * ================================================================== */

  const shared = { adShowing: false, mainPaths: new Set(), dlAllow: new Set() };   // dlAllow：App 內建版確認過、要導過去下載的影片網址（擋自動跳轉放行）

  const MODULES = {

    /* ---------- 安全防護 ---------- */
    security: {
      label: '安全防護（擋彈窗、跳轉、危險下載）',
      early: true,
      run() {
        // 1. 擋彈出視窗、偷開新分頁
        try {
          ui.realOpen = PW.open;
          PW.open = function (url, ...rest) {
            const u = url ? String(url) : '';
            if (!u || u === 'about:blank' || isAdTarget(u)) { ui.report('擋下彈出視窗', u ? unwrap(u) : null); return null; }
            if (isDangerous(u)) { ui.report('擋下危險檔案下載', null); return null; }
            return ui.realOpen.call(PW, url, ...rest);
          };
        } catch (e) {}

        // 2. 擋廣告連結和危險檔案
        document.addEventListener('click', e => {
          const a = e.target && e.target.closest && e.target.closest('a[href]');
          if (!a || a.closest('.vh-ui')) return;
          const href = a.href;
          if (isDangerous(href)) {
            e.preventDefault(); e.stopImmediatePropagation();
            ui.report('擋下危險檔案下載：' + href.split('/').pop().split('?')[0], null);
          } else if ((a.target === '_blank' && isAdTarget(href)) || isAd(href)) {
            e.preventDefault(); e.stopImmediatePropagation();
            ui.report('擋下廣告連結（會開新分頁到別的網站）', unwrap(href));
          }
        }, true);

        // 2b. 「看不見的連結，用程式自己點一下」開彈窗的招數
        try {
          const realClick = PW.HTMLAnchorElement.prototype.click;
          PW.HTMLAnchorElement.prototype.click = function () {
            const href = this.href || '';
            if (!this.closest('.vh-ui') && !href.startsWith('blob:') &&
                ((this.target === '_blank' && isAdTarget(href)) || isAd(href))) {
              ui.report('擋下隱藏的彈窗連結', unwrap(href));
              return;
            }
            return realClick.call(this);
          };
        } catch (e) {}

        // 3. 擋自動跳轉
        try {
          const nav = PW.navigation;
          if (nav) nav.addEventListener('navigate', e => {
            const url = e.destination && e.destination.url;
            if (!url || !e.cancelable) return;
            if (shared.bossUrl && url === shared.bossUrl) return;   // 老闆鍵自己要跳的，放行
            if (shared.dlAllow.has(url)) return;                     // App 內建版：使用者在原生確認畫面按了下載（P2-5d）
            if (isDangerous(url)) { e.preventDefault(); ui.report('擋下危險檔案下載', null); }
            else if (isAd(url) || (!e.userInitiated && isAdTarget(url))) { e.preventDefault(); ui.report('擋下自動跳轉', unwrap(url)); }
          });
        } catch (e) {}

        // 4. 擋「允許通知」
        try {
          if (PW.Notification) {
            PW.Notification.requestPermission = function () {
              ui.report('擋下通知權限請求', null);
              return Promise.resolve('denied');
            };
          }
        } catch (e) {}

        document.addEventListener('DOMContentLoaded', () => ui.flush());
      },
    },

    /* ---------- 網站專屬規則（參考 uBlock 規則庫）---------- */
    siteRules: {
      label: '網站專屬擋廣告規則（擋影片前廣告等）',
      early: true,
      run() {
        const R = site.rules;

        // 1. 藏起廣告區塊：網頁一開始就加上 CSS
        if (R.hide && R.hide.length) {
          const style = document.createElement('style');
          style.textContent = R.hide.join(',\n') + ' { display: none !important; }';
          // 網頁剛開始時可能連 <html> 都還沒有，等它出現再加
          const addStyle = () => {
            const root = document.head || document.documentElement;
            if (root) { root.appendChild(style); return true; }
            return false;
          };
          if (!addStyle()) {
            const mo = new MutationObserver(() => { if (addStyle()) mo.disconnect(); });
            mo.observe(document, { childList: true, subtree: true });
          }
        }

        // 2. 設定固定值（網站之後改不掉）
        for (const [k, v] of Object.entries(R.setGlobals || {})) {
          try { Object.defineProperty(PW, k, { get: () => v, set: () => {}, configurable: true }); } catch (e) {}
        }

        // 2b. 網站呼叫播放器時，把設定裡的廣告清單拿掉（例如 Fluid Player 的 vastOptions）
        //     概念同 uBlock 的 json-prune：播放器根本拿不到廣告，全螢幕、重播都不會再跳
        for (const p of R.pruneCallArgs || []) {
          const wrap = f => {
            if (typeof f !== 'function' || f.__vhWrapped) return f;
            const w = function (...args) {
              for (const a of args) {
                if (!a || typeof a !== 'object') continue;
                for (const k of p.keys) if (k in a) { try { delete a[k]; ui.blockedHosts['影片前廣告設定'] = 1; } catch (e) {} }
              }
              return f.apply(this, args);
            };
            Object.assign(w, f);
            w.__vhWrapped = true;
            return w;
          };
          try {
            let cur = wrap(PW[p.fn]);
            Object.defineProperty(PW, p.fn, { get: () => cur, set: v => { cur = wrap(v); }, configurable: true });
          } catch (e) {}
        }

        // 3. 取消特定的計時器
        if (R.blockTimeout && R.blockTimeout.length) {
          try {
            const realST = PW.setTimeout;
            PW.setTimeout = function (fn, ...rest) {
              let code = '';
              try { code = typeof fn === 'function' ? Function.prototype.toString.call(fn) : String(fn); } catch (e) {}
              if (R.blockTimeout.some(re => re.test(code))) return 0;
              return realST.call(this, fn, ...rest);
            };
          } catch (e) {}
        }

        // 4. 不讓特定的點擊監聽器裝上去
        if (R.blockListeners && R.blockListeners.length) {
          try {
            const realAEL = PW.EventTarget.prototype.addEventListener;
            PW.EventTarget.prototype.addEventListener = function (type, fn, ...rest) {
              if (fn && R.blockListeners.some(b => b.type === type)) {
                let code = '';
                try { code = Function.prototype.toString.call(typeof fn === 'function' ? fn : fn.handleEvent); } catch (e) {}
                if (R.blockListeners.some(b => b.type === type && b.match.test(code))) return;
              }
              return realAEL.call(this, type, fn, ...rest);
            };
          } catch (e) {}
        }

        // 5. 網頁裡直接寫的程式：執行前先檢查
        //    - 含影片設定（flashvars）的：絕對不擋，只把廣告設定改名
        //    - 含廣告關鍵字的：不讓它執行
        // 例："adRollGlobalConfig": → "vhOff_adRollGlobalConfig":
        const keyRes = (R.renameKeys || []).map(k => ({ key: k, re: new RegExp('(["\']?)' + k + '\\1(\\s*:)', 'g') }));
        const handleScript = sc => {
          if (sc.src || sc.dataset.vhChecked) return;
          sc.dataset.vhChecked = '1';
          const text = sc.textContent;
          if (!text) return;
          if (/flashvars_/.test(text)) {
            let t = text;
            for (const { key, re } of keyRes) t = t.replace(re, '$1vhOff_' + key + '$1$2');
            if (t !== text) {
              sc.textContent = t; ui.saved++; ui.blockedHosts['影片前廣告設定'] = 1;
              logEvent('拿掉影片前廣告設定', '播放器找不到廣告設定，就不會去要影片前廣告', '');
            }
            return;
          }
          if ((R.blockInlineScript || []).some(group => group.every(re => re.test(text)))) {
            sc.type = 'javascript/blocked';
            ui.saved++;
            ui.blockedHosts['網頁內的廣告程式'] = (ui.blockedHosts['網頁內的廣告程式'] || 0) + 1;
            logEvent('不讓網頁內的廣告程式執行', '符合這個網站的擋廣告規則（參考 uBlock Origin 規則庫）', '');
          }
        };
        new MutationObserver(muts => {
          for (const m of muts) for (const n of m.addedNodes) {
            if (n.tagName === 'SCRIPT') handleScript(n);
            else if (n.querySelectorAll) n.querySelectorAll('script:not([src])').forEach(handleScript);
          }
        }).observe(document.documentElement || document, { childList: true, subtree: true });

        // 6. 保險：影片設定如果是用別的方式出現的，也在前幾秒內把廣告設定拿掉
        if (keyRes.length) {
          const started = Date.now();
          const timer = setInterval(() => {
            for (const k of Object.keys(PW)) {
              if (!k.startsWith('flashvars_') || !PW[k] || typeof PW[k] !== 'object') continue;
              for (const key of R.renameKeys) {
                if (key in PW[k]) { try { delete PW[k][key]; ui.blockedHosts['影片前廣告設定'] = 1; } catch (e) {} }
              }
            }
            if (Date.now() - started > 5000) clearInterval(timer);
          }, 20);
        }
      },
    },

    /* ---------- 省流模式 ---------- */
    saveData: {
      label: '省流模式（廣告不下載，網速留給影片）',
      early: true,
      run() {
        // 盜版轉貼站：別的網站放進來的框框幾乎都是廣告，一律不載入
        const strictFrames = site.features.includes('hideAds');
        const KEEP = /(google\.com\/recaptcha|recaptcha\.net|hcaptcha\.com|challenges\.cloudflare\.com)/;
        let pendingUpdate = false;
        const saved = url => {
          try { const b = baseOf(new URL(url, location.href).hostname); ui.blockedHosts[b] = (ui.blockedHosts[b] || 0) + 1; } catch (e) {}
          let why = '已知的廣告網路';
          try {
            const u = new URL(url, location.href);
            if (userBlock.has(baseOf(u.hostname))) why = '在你的個人黑名單裡';
            else if (siteAdPath && baseOf(u.hostname) === HOME && siteAdPath.test(u.pathname)) why = '網站自己放廣告用的網址';
            else if (!AD_RE.test(u.hostname)) why = '別的網站放進來的框框（這個網站只留自己的框框）';
          } catch (e) {}
          logEvent('擋下廣告請求（還沒下載就擋掉）', why, url);
          ui.saved++;
          if (!pendingUpdate) { pendingUpdate = true; setTimeout(() => { pendingUpdate = false; ui.flush(); }, 500); }
        };

        const shouldBlock = (tag, url) =>
          isAd(url) || (tag === 'IFRAME' && strictFrames && isExternal(url) && !KEEP.test(url));

        // 1. 網頁程式設定廣告網址的那一刻就攔下（這時候還沒開始下載）
        const TAGS = ['IFRAME', 'SCRIPT', 'IMG', 'VIDEO', 'AUDIO', 'SOURCE', 'EMBED'];
        const srcsetIsAd = v => String(v).split(',').some(part => isAd(part.trim().split(/\s+/)[0]));
        const hookProp = (Ctor, prop, test) => {
          try {
            const d = Object.getOwnPropertyDescriptor(Ctor.prototype, prop);
            if (!d || !d.set) return;
            Object.defineProperty(Ctor.prototype, prop, {
              get: d.get, configurable: true, enumerable: d.enumerable,
              set(v) { if (test(this, String(v))) { saved(String(v)); return; } d.set.call(this, v); },
            });
          } catch (e) {}
        };
        hookProp(PW.HTMLIFrameElement, 'src', (el, v) => shouldBlock('IFRAME', v));
        hookProp(PW.HTMLScriptElement, 'src', (el, v) => shouldBlock('SCRIPT', v));
        hookProp(PW.HTMLImageElement, 'src', (el, v) => isAd(v));
        hookProp(PW.HTMLImageElement, 'srcset', (el, v) => srcsetIsAd(v));
        hookProp(PW.HTMLMediaElement, 'src', (el, v) => isAd(v));     // 影片前廣告常從這裡來
        hookProp(PW.HTMLSourceElement, 'src', (el, v) => isAd(v));
        hookProp(PW.HTMLSourceElement, 'srcset', (el, v) => srcsetIsAd(v));
        try {
          const realSetAttr = PW.Element.prototype.setAttribute;
          PW.Element.prototype.setAttribute = function (name, value) {
            const n = String(name).toLowerCase();
            if (TAGS.includes(this.tagName) &&
                ((n === 'src' && shouldBlock(this.tagName, String(value))) || (n === 'srcset' && srcsetIsAd(value)))) {
              saved(String(value)); return;
            }
            return realSetAttr.call(this, name, value);
          };
        } catch (e) {}

        // 1b. 網頁程式一次塞一整段 HTML 進來：先把裡面的廣告網址拿掉
        const AD_ATTR = /\s(src|srcset|data-src)\s*=\s*(["'])([^"']*)\2/gi;
        const cleanHtml = html => {
          if (typeof html !== 'string' || html.length > 500000) return html;
          return html.replace(AD_ATTR, (all, attr, q, url) => {
            if (url.split(',').some(part => isAd(part.trim().split(/\s+/)[0]))) { saved(url); return ''; }
            return all;
          });
        };
        try {
          const d = Object.getOwnPropertyDescriptor(PW.Element.prototype, 'innerHTML');
          Object.defineProperty(PW.Element.prototype, 'innerHTML', {
            get: d.get, configurable: true, enumerable: d.enumerable,
            set(v) { d.set.call(this, cleanHtml(v)); },
          });
          const realIAH = PW.Element.prototype.insertAdjacentHTML;
          PW.Element.prototype.insertAdjacentHTML = function (pos, html) { return realIAH.call(this, pos, cleanHtml(html)); };
          const realWrite = PW.document.write;
          PW.document.write = function (...a) { return realWrite.apply(this, a.map(cleanHtml)); };
        } catch (e) {}

        // 2. 網頁原始碼裡直接寫的廣告元素：一出現就拔掉
        const checkOne = el => {
          if (!el || el.nodeType !== 1 || el.closest && el.closest('.vh-ui')) return;
          const tag = el.tagName;
          if (!TAGS.includes(tag)) return;
          const url = el.getAttribute('src') || '';
          const set = el.getAttribute('srcset') || '';
          if (!(url && shouldBlock(tag, url)) && !(set && srcsetIsAd(set))) return;
          if (tag === 'SCRIPT') el.type = 'javascript/blocked';   // 不讓它執行
          el.removeAttribute('src');
          el.removeAttribute('srcset');
          el.remove();
          saved(url || set);
        };
        const observer = new MutationObserver(muts => {
          for (const m of muts) {
            if (m.type === 'attributes') { checkOne(m.target); continue; }
            for (const n of m.addedNodes) {
              checkOne(n);
              if (n.querySelectorAll) n.querySelectorAll('script[src], iframe[src], img[src], img[srcset], video[src], audio[src], source, embed[src]').forEach(checkOne);
            }
          }
        });
        observer.observe(document.documentElement || document, {
          childList: true, subtree: true, attributes: true, attributeFilter: ['src', 'srcset'],
        });

        // 3. 網頁程式偷偷跟廣告伺服器要資料：直接回空的
        try {
          const realFetch = PW.fetch;
          PW.fetch = function (input, ...rest) {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (isAd(url)) { saved(url); return Promise.reject(new TypeError('blocked by Video Helper')); }
            return realFetch.call(this, input, ...rest);
          };
        } catch (e) {}
        try {
          const proto = PW.XMLHttpRequest.prototype;
          const realOpen = proto.open;
          proto.open = function (method, url, ...rest) {
            if (isAd(String(url))) { saved(String(url)); return realOpen.call(this, 'GET', 'data:,', ...rest); }
            return realOpen.call(this, method, url, ...rest);
          };
        } catch (e) {}
        try {
          const realBeacon = PW.navigator.sendBeacon;
          PW.navigator.sendBeacon = function (url, ...rest) {
            if (isAd(String(url))) { saved(String(url)); return true; }
            return realBeacon.call(this, url, ...rest);
          };
        } catch (e) {}

        document.addEventListener('DOMContentLoaded', () => ui.flush());
      },
    },

    /* ---------- 隱藏廣告 ---------- */
    hideAds: {
      label: '隱藏廣告（別的網站放進來的框框、透明點擊層）',
      run() {
        // 驗證碼、登入用的框框不要藏
        const KEEP = /(google\.com\/recaptcha|recaptcha\.net|hcaptcha\.com|challenges\.cloudflare\.com)/;
        let hidden = 0;

        setInterval(() => {
          // 1. 別的網站放進來的框框（橫幅、浮動廣告）
          for (const f of document.querySelectorAll('iframe:not([data-vh])')) {
            f.dataset.vh = '1';
            const src = f.getAttribute('src') || '';
            if (!src || KEEP.test(src) || !isExternal(src)) continue;
            f.style.setProperty('display', 'none', 'important');
            hidden++;
          }

          // 2. 蓋在整個畫面上的透明層（點哪裡都會開廣告）
          for (const el of document.querySelectorAll('body > div, body > a')) {
            if (el.dataset.vh || el.classList.contains('vh-ui')) continue;
            const cs = getComputedStyle(el);
            if (cs.position !== 'fixed' && cs.position !== 'absolute') continue;
            const r = el.getBoundingClientRect();
            const covers = r.width >= innerWidth * 0.8 && r.height >= innerHeight * 0.8;
            const invisible = +cs.opacity < 0.1 || (!el.innerText.trim() && !el.querySelector('img,video,canvas'));
            if (covers && invisible && +cs.zIndex > 100) {
              el.dataset.vh = '1';
              el.style.setProperty('pointer-events', 'none', 'important');
              el.style.setProperty('display', 'none', 'important');
              ui.report('擋下透明廣告點擊層', null);
            }
          }

          if (hidden) { ui.count += hidden; hidden = 0; ui.flush(); }
        }, 1000);
      },
    },

    /* ---------- 自動略過廣告 ---------- */
    /* ---------- 老闆鍵：Esc 快速按兩下 → 靜音、暫停、跳到安全網頁 ----------
     * 在影片播放器的 iframe 裡按也有效（early：每個 frame 都裝）
     * 用 location.replace：按「上一頁」不會回到影片，直接回到更早的網頁 */
    bossKey: {
      label: '老闆鍵（Esc 快速按兩下；手機：三指點一下或快速點兩下盾牌 → 靜音、暫停、跳到安全網頁）',
      defaultOff: true,
      early: true,
      run() {
        const target = () => store.get('bossUrl', 'https://www.google.com/');
        const coverMode = () => store.get('bossMode', 'jump') === 'cover';   // v3.29.0：jump＝跳走、cover＝蓋假畫面（再按一次回來）
        let last = 0;
        const MSG = 'vhBossKey';
        const RESUME = 'vhBossResume';
        // 暫停時記住原本的狀態，掀開假畫面時才能恢復（從原本的秒數繼續）
        const held = [];
        const hold = () => {
          for (const v of document.querySelectorAll('video, audio')) {
            try { held.push({ v, muted: v.muted, playing: !v.paused }); v.muted = true; v.pause(); } catch (e) {}
          }
        };
        const release = () => {
          for (const h of held.splice(0)) {
            try { h.v.muted = h.muted; if (h.playing) { const r = h.v.play(); if (r && r.catch) r.catch(() => {}); } } catch (e) {}
          }
        };
        if (!IS_TOP) window.addEventListener('message', e => { if (e.data && e.data[RESUME] === 1 && e.source === window.top) release(); });
        // ---- 假畫面：看起來像一份普通文件（不放任何品牌），影片在後面暫停 ----
        let cover = null, oldTitle = '';
        const uncover = () => {
          if (!cover) return;
          cover.remove(); cover = null;
          if (document.title === T('未命名文件') && oldTitle) { try { document.title = oldTitle; } catch (e) {} }
          release();
          for (const f of document.querySelectorAll('iframe')) { try { f.contentWindow.postMessage({ [RESUME]: 1 }, '*'); } catch (e) {} }
        };
        const coverUp = () => {
          hold();
          try { if (document.fullscreenElement) document.exitFullscreen(); } catch (e) {}   // 全螢幕時假畫面會被影片擋住
          oldTitle = document.title;
          try { document.title = T('未命名文件'); } catch (e) {}
          const c = cover = document.createElement('div');
          c.className = 'vh-ui';
          c.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#f1f3f4;overflow:hidden;cursor:text;' +
            'font:15px/1.6 Arial,"Noto Sans TC","Microsoft JhengHei",sans-serif;color:#202124;';
          const bar = '<div style="height:12px;margin:10px 0;background:#e3e5e8;border-radius:3px;width:W%"></div>';
          const lines = [92, 97, 88, 95, 60, 0, 94, 90, 97, 72, 0, 96, 89, 93, 55].map(w => (w ? bar.replace('W', w) : '<div style="height:18px"></div>')).join('');
          c.innerHTML = '<div style="height:48px;background:#fff;border-bottom:1px solid #dadce0;display:flex;align-items:center;padding:0 16px;gap:10px">' +
            '<div style="width:22px;height:28px;background:#4a86e8;border-radius:3px"></div><div style="font-size:17px">' + T('未命名文件') + '</div></div>' +
            '<div style="max-width:780px;margin:24px auto;background:#fff;min-height:110vh;padding:56px 48px;box-shadow:0 1px 3px rgba(60,64,67,.3)">' +
            '<div style="height:20px;width:45%;background:#d7dadf;border-radius:3px;margin-bottom:26px"></div>' + lines + '</div>';
          (document.body || document.documentElement).appendChild(c);
        };
        const go = () => {
          if (!IS_TOP) {
            // 在播放器的內嵌網頁（iframe）裡按的：瀏覽器不准內嵌網頁用 Esc 換掉整個分頁，
            // 以前會改成讓內嵌網頁自己跳 Google → Google 不給嵌 → 播放器那格變黑。
            // 現在改成通知最外層的網頁，由它來跳（或蓋假畫面）
            hold();
            try { window.top.postMessage({ [MSG]: 1 }, '*'); } catch (e) {}
            return;
          }
          if (coverMode()) { if (cover) uncover(); else coverUp(); return; }
          for (const v of document.querySelectorAll('video, audio')) { try { v.muted = true; v.pause(); } catch (e) {} }
          try { document.title = ''; } catch (e) {}
          const url = new URL(target()).href;
          shared.bossUrl = url;                                    // 先報備，「擋自動跳轉」才不會攔下來
          // 1. 先用白色畫面蓋住整個網頁：就算跳轉被擋，別人也看不到內容
          try {
            const c = document.createElement('div');
            c.style.cssText = 'position:fixed;inset:0;background:#fff;z-index:2147483647;cursor:default';
            (document.body || document.documentElement).appendChild(c);
          } catch (e) {}
          // 2. 等這一下 Esc 處理完才跳：Esc 本身是瀏覽器的「停止載入」，同一下開始的跳轉會被它取消
          //    （播放中網頁一直在下載影片 → 以前會變成影片黑掉、網頁沒跳走）
          setTimeout(() => { try { location.replace(url); } catch (e) {} }, 0);
          // 3. 1 秒後還在原網頁 → 換一種方法再跳一次
          //    （一樣用 replace：用 href 的話影片頁會留在「上一頁」裡）
          setTimeout(() => { if (!document.hidden && location.href !== url) { try { location.replace(url); } catch (e) {} } }, 1000);
        };
        shared.bossGo = go;   // v3.28.0：給「快速點兩下盾牌」用
        // v3.28.0 手機老闆鍵：三指同時點一下（不移動、0.5 秒內放開）
        let tri = null;
        window.addEventListener('touchstart', e => {
          if (e.touches.length >= 3) {
            const t = [...e.touches].map(x => [x.clientX, x.clientY]);
            tri = { at: Date.now(), t };
          }
        }, { capture: true, passive: true });
        window.addEventListener('touchmove', e => {
          if (!tri) return;
          const moved = [...e.touches].some((x, i) => tri.t[i] && Math.hypot(x.clientX - tri.t[i][0], x.clientY - tri.t[i][1]) > 30);
          if (moved) tri = null;
        }, { capture: true, passive: true });
        window.addEventListener('touchend', e => {
          if (tri && e.touches.length === 0) {
            const quick = Date.now() - tri.at < 500;
            tri = null;
            if (quick) go();
          }
        }, { capture: true, passive: true });
        // 最外層：收到內嵌播放器的通知就跳（只會跳到你設定的安全網頁，別人亂送也只是跳走而已）
        if (IS_TOP) window.addEventListener('message', e => { if (e.data && e.data[MSG] === 1) go(); });
        // 兩下之間 0.7 秒內都算；全螢幕時第一下 Esc 會被瀏覽器拿去「退出全螢幕」、網頁收不到
        // → 把「退出全螢幕」也當成按了一下，全螢幕時一樣按兩下就有效
        const press = e => {
          const now = Date.now();
          if (now - last < 700) {
            last = 0;
            if (e) { e.preventDefault(); e.stopImmediatePropagation(); }   // 不讓瀏覽器把這下 Esc 當「停止載入」
            go();
            return;
          }
          last = now;
        };
        window.addEventListener('keydown', e => {
          if (e.key === 'Escape' && !e.repeat) press(e);
        }, true);
        for (const ev of ['fullscreenchange', 'webkitfullscreenchange']) {
          document.addEventListener(ev, () => {
            if (!(document.fullscreenElement || document.webkitFullscreenElement)) press();
          }, true);
        }
        if (IS_TOP) {
          try {
            gmMenu('🚨 老闆鍵要跳到的網頁…', () => {
              const u = vhPrompt('按兩下 Esc 要跳到哪個網頁？', target());
              if (u && /^https?:\/\//.test(u.trim())) store.set('bossUrl', u.trim());
            });
            gmMenu('🚨 老闆鍵：跳走／蓋假畫面', () => {
              const next = coverMode() ? 'jump' : 'cover';
              store.set('bossMode', next);
              vhAlert(next === 'cover'
                ? '🚨 老闆鍵改成「蓋假畫面」：影片暫停、蓋上一份假文件；再用同一個方法按一次就回來，從原本的秒數繼續'
                : '🚨 老闆鍵改成「跳走」：直接跳到安全網頁');
            });
          } catch (e) {}
        }
      },
    },

    /* ---------- v3.29.0 切出去自動暫停：切到別的分頁／App、關螢幕時影片暫停（回來不自動播） ---------- */
    leavePause: {
      label: '切出去自動暫停（切到別的分頁、App 或關螢幕時，影片暫停）',
      defaultOff: true,
      early: true,
      run() {
        const pauseAll = () => {
          if (!document.hidden) return;
          for (const v of document.querySelectorAll('video, audio')) { try { if (!v.paused) v.pause(); } catch (e) {} }
        };
        document.addEventListener('visibilitychange', pauseAll, true);
        window.addEventListener('pagehide', () => { for (const v of document.querySelectorAll('video, audio')) { try { v.pause(); } catch (e) {} } }, true);
      },
    },

    /* ---------- v3.29.0 預設靜音：每支影片第一次播放時先靜音，自己按才有聲音 ---------- */
    startMuted: {
      label: '影片一開始先靜音（自己按才有聲音）',
      defaultOff: true,
      early: true,
      run() {
        const seen = new WeakSet();
        document.addEventListener('play', e => {
          const v = e.target;
          if (!(v instanceof HTMLMediaElement) || seen.has(v)) return;
          seen.add(v);                     // 只管第一次：之後你自己打開聲音就不再動它
          v.muted = true;
        }, true);
      },
    },

    /* ---------- 分頁偽裝：分頁標題、小圖示換成看起來像在寫文件 ---------- */
    disguise: {
      label: '分頁偽裝（標題、小圖示換成「未命名文件」）',
      defaultOff: true,
      early: true,
      run() {
        if (!IS_TOP) return;
        const TITLE = '未命名文件';
        const ICON = 'data:image/svg+xml,' + encodeURIComponent(
          '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3 1h7l3 3v11H3z" fill="#4285f4"/>' +
          '<path d="M10 1v3h3" fill="#a1c2fa"/><path d="M5 7h6M5 9h6M5 11h4" stroke="#fff" stroke-width="1"/></svg>');
        let busy = false;
        const apply = () => {
          if (busy) return;
          busy = true;
          try {
            if (document.title !== TITLE) document.title = TITLE;
            const head = document.head || document.documentElement;
            for (const l of document.querySelectorAll('link[rel~="icon"]')) if (!l.dataset.vh) l.remove();
            if (!document.querySelector('link[data-vh="icon"]') && head) {
              const l = document.createElement('link');
              l.rel = 'icon'; l.href = ICON; l.dataset.vh = 'icon';
              head.appendChild(l);
            }
          } finally { busy = false; }
        };
        apply();
        // 網站改標題或換小圖示就改回來（只在真的有變時才處理，不拖慢網頁）
        new MutationObserver(ms => {
          if (document.title !== TITLE || ms.some(m => [...m.addedNodes].some(n => n.nodeName === 'LINK' && !n.dataset.vh))) apply();
        }).observe(document, { childList: true, subtree: true, characterData: true });   // 用 document：腳本啟動時網頁可能還沒建好
        document.addEventListener('DOMContentLoaded', apply);
      },
    },

    autoSkip: {
      label: '自動略過影片前廣告',
      run() {
        // 只看播放器裡面：網頁別處的「廣告」「Skip」跟影片廣告無關
        const PLAYER = /player|mgp|fluid|video-?js|vjs|video[-_]?(wrap|container|box|holder)|html5video|videoad|video-ad/i;
        const skipWords = ['skip', '跳過', '跳过', '略過', '略过'];
        // 按鈕要整句就是「跳過廣告」；「Skip menu」「Skip intro」這種不按
        const SKIP = /^(skip( (this )?(ads?|advert|advertisement))?|skip to( the)? video|(跳過|跳过|略過|略过) ?(此)?(廣告|广告)?)$/;
        const adTexts = ['ad', '廣告', '广告'];

        const realClick = el => {
          ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(type => {
            el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true }));
          });
        };
        // 假的跳過按鈕：按下去會去別的網站
        const isFake = el => {
          const a = el.closest('a[href]');
          return !!(a && (isExternal(a.href) || isDangerous(a.href)));
        };

        // 這部影片的播放器：往上找名字像播放器、或大小跟影片差不多的外框（不到 body；高出影片很多的是整頁版面）
        const playerOf = v => {
          const vr = v.getBoundingClientRect();
          const maxH = Math.max(vr.height, 200) * 1.5 + 100;
          let root = null;
          for (let e = v.parentElement; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
            const r = e.getBoundingClientRect();
            if (r.height > maxH) break;
            const snug = r.width <= vr.width * 1.15 + 8 && r.height <= vr.height * 1.25 + 60;
            if (!root || snug || PLAYER.test(e.id + ' ' + e.getAttribute('class'))) root = e;
          }
          return root;
        };

        // 按跳過按鈕；回傳播放器裡有沒有廣告字樣
        const scan = root => {
          let found = false;
          for (const el of [root, ...root.querySelectorAll('button, div, span, a')]) {
            // 先用便宜的 textContent 挑，innerText 每次都要算版面
            const raw = (el.textContent || '').toLowerCase();
            if (!skipWords.some(w => raw.includes(w)) && (el.children.length || !adTexts.includes(raw.trim()))) continue;
            if (el.offsetParent === null || el.closest('.vh-ui')) continue;
            const text = (el.innerText || '').trim().toLowerCase();
            const words = text.replace(/\s+/g, ' ').replace(/^[^a-z一-鿿\d]+|[^a-z一-鿿\d]+$/g, '');
            if (SKIP.test(words) && !isFake(el)) realClick(el);
            if (el.children.length === 0 && adTexts.includes(text)) found = true;
          }
          return found;
        };

        // 正片的網址（下載功能從網頁讀到的）→ 不管旁邊寫什麼都不跳
        const isMain = v => {
          try { return shared.mainPaths.has(new URL(v.currentSrc).pathname); } catch (e) { return false; }
        };

        const videos = document.getElementsByTagName('video');   // 即時清單：沒有影片的頁面等於什麼都不做
        const players = new WeakMap();                           // 播放器 → { dirty, ad }
        const poked = new WeakSet();                             // 剛有播放事件的影片
        // 播放器有變化（內容改了、影片在播）才重新檢查
        for (const type of ['loadedmetadata', 'durationchange', 'play', 'playing', 'timeupdate']) {
          document.addEventListener(type, e => { if (e.target.nodeName === 'VIDEO') poked.add(e.target); }, true);
        }

        setInterval(() => {
          let adShowing = false;
          for (const v of videos) {
            const root = playerOf(v);
            if (!root) continue;
            let p = players.get(root);
            if (!p) {
              p = { dirty: true, ad: false };
              players.set(root, p);
              new MutationObserver(() => { p.dirty = true; }).observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
            }
            if (poked.delete(v)) p.dirty = true;
            if (p.dirty) { p.dirty = false; p.ad = scan(root); }
            if (!p.ad) continue;
            adShowing = true;
            if (v.duration && v.duration < 120 && v.currentTime < v.duration - 0.5 && !isMain(v)) {
              v.muted = true;
              v.currentTime = v.duration;
            }
          }
          shared.adShowing = adShowing;
        }, 300);
      },
    },

    /* ---------- 影片狀態與載入品質紀錄 ----------
     * 聽播放器的事件，知道影片現在是：載入中、播放中、緩衝卡住、暫停、出錯
     * 「開始播放要多久」量的是：正片開始載入（loadstart）→ 可以開始播（canplay）
     *   這段時間跟你什麼時候按播放無關，也不含廣告
     * 量到後跟當時的預估比，記下比例（只存數字，依網站分開）；評估框用最近 20 次的中位數校正預估
     */
    videoStatus: {
      label: '影片狀態與載入品質紀錄（只存數字，可清除）',
      early: true,                 // 網頁一開始就聽，才量得到正片什麼時候開始載入
      run() {
        if (!IS_TOP) return;
        const vq = shared.vq = { state: 'searching', stalls: 0, stallMs: 0, startup: null, estAtStart: null, error: '' };
        const ERR = { 1: '被中斷', 2: '網路錯誤', 3: '解碼錯誤', 4: '格式不支援或網址失效' };
        const info = new WeakMap();          // 每個 <video>：最近一次開始載入的時間
        let stallFrom = 0;
        const isMain = v => isFinite(v.duration) && v.duration > 120;

        const on = (v, type) => {
          const now = performance.now();
          const inf = info.get(v);
          if (type === 'loadstart') { inf.loadstart = now; return; }
          if (!isMain(v)) return;                             // 廣告、預覽小影片不管
          if (type === 'canplay' && vq.startup === null) {
            vq.startup = (now - inf.loadstart) / 1000;
            vq.estAtStart = startupEstimate(v.videoHeight) || shared.startEstRaw || null;
            if (vq.estAtStart) recordStartup(vq.startup / vq.estAtStart);
            if (vq.state === 'searching' || vq.state === 'loading') vq.state = v.paused ? 'ready' : 'playing';
          } else if (type === 'playing') {
            if (stallFrom) { vq.stallMs += now - stallFrom; stallFrom = 0; }
            vq.state = 'playing';
          } else if (type === 'waiting') {
            if (vq.state !== 'playing' && vq.state !== 'buffering') return;   // 還沒開始播時的等待不算卡頓
            if (!stallFrom) { stallFrom = now; vq.stalls++; }
            vq.state = 'buffering';
          } else if (type === 'pause') {
            if (!v.ended && vq.state !== 'error') vq.state = 'paused';
          } else if (type === 'ended') {
            vq.state = 'ended';
          } else if (type === 'error') {
            vq.state = 'error';
            vq.error = ERR[v.error && v.error.code] || '未知錯誤';
          }
        };

        const attach = v => {
          if (info.has(v)) return;
          // 太晚才找到（網頁已經在播了）→ 這次不記錄開始時間，避免記到錯的數字
          const late = v.readyState >= 3;
          info.set(v, { loadstart: performance.now() });
          for (const t of ['loadstart', 'canplay', 'playing', 'waiting', 'pause', 'ended', 'error']) {
            v.addEventListener(t, () => on(v, t));
          }
          if (late && isMain(v)) {
            if (vq.startup === null) vq.startup = -1;
            vq.state = v.paused ? 'paused' : 'playing';
          }
        };

        const scan = () => {
          document.querySelectorAll('video').forEach(attach);
          if (vq.state === 'searching' && [...document.querySelectorAll('video')].some(isMain)) vq.state = 'loading';
        };
        new MutationObserver(scan).observe(document, { childList: true, subtree: true });
        scan();
        setInterval(scan, 1000);
      },
    },

    /* ---------- 影片頁評估框 ---------- */
    estimator: {
      label: '載入時間評估框（右上角）',
      run() {
        const getMain = () => {
          const v = [...document.querySelectorAll('video')].find(x => isFinite(x.duration) && x.duration > 120);
          if (v) return { sec: v.duration, height: v.videoHeight, fromPage: false };
          const meta = document.querySelector(
            'meta[property="video:duration"], meta[property="og:duration"], meta[itemprop="duration"]');
          if (meta) {
            const s = parseDur(meta.content);
            if (s > 120) return { sec: s, height: 0, fromPage: true };
          }
          for (const sc of document.querySelectorAll('script[type="application/ld+json"]')) {
            const m = sc.textContent.match(/"duration"\s*:\s*"([^"]+)"/);
            const s = m ? parseDur(m[1]) : 0;
            if (s > 120) return { sec: s, height: 0, fromPage: true };
          }
          return null;
        };

        let collapsed = false;
        const box = document.createElement('div');
        box.className = 'vh-ui'; vhWatch(box);
        box.style.cssText = 'position:fixed;top:10px;right:20px;z-index:2147483647;background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;' +
          'color:#fff;padding:8px 12px;border-radius:8px;font:14px/1.6 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;cursor:move;' +
          'white-space:nowrap;display:none;touch-action:none;user-select:none;';
        box.title = '點一下收合 / 展開；按住可以拖到別的位置（雙擊還原位置）';
        if (IS_MOBILE) Object.assign(box.style, { right: '8px', whiteSpace: 'normal', maxWidth: 'calc(100vw - 16px)', fontSize: '12px', padding: '6px 10px' });
        document.body.appendChild(box);

        // 位置：使用者拖過就用拖的位置；沒拖過就自動放在網站「固定在上方的選單」下面，不擋到它
        let pos = store.get('estPos', null);             // { right, top }
        const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
        const headerBottom = () => {
          let bottom = 0;
          for (const x of [PW.innerWidth - 40, PW.innerWidth - 200]) {
            for (const el of document.elementsFromPoint(x, 15)) {
              if (el === box || el.closest('.vh-ui') || el === document.body || el === document.documentElement) continue;
              let e = el;
              while (e && e !== document.body) {
                const p = getComputedStyle(e).position;
                if (p === 'fixed' || p === 'sticky') {
                  const r = e.getBoundingClientRect();
                  if (r.top <= 5 && r.bottom < 220) bottom = Math.max(bottom, r.bottom);
                  break;
                }
                e = e.parentElement;
              }
            }
          }
          return bottom;
        };
        // v3.29.7：範圍用「看得到的畫面」（手機用 visualViewport；網頁比螢幕寬時 innerWidth 會比畫面大，框會被夾在畫面外）。
        // 存下的位置超出畫面（換手機、轉橫直、網站版面變了）→ 拉回畫面內，第一次修正時把修好的位置存回去
        const viewW = () => (IS_MOBILE && PW.visualViewport ? PW.visualViewport.width : PW.innerWidth);
        const viewH = () => (IS_MOBILE && PW.visualViewport ? PW.visualViewport.height : PW.innerHeight);
        let posChecked = false;
        const place = () => {
          const w = box.offsetWidth || 200, h = box.offsetHeight || 40;
          const right = pos ? pos.right : 20;
          const top = pos ? pos.top : headerBottom() + 10;
          const r = clamp(right, 0, Math.max(0, viewW() - w)), t = clamp(top, 0, Math.max(0, viewH() - h));
          box.style.right = r + 'px';
          box.style.top = t + 'px';
          if (pos && !posChecked && box.offsetWidth) {
            posChecked = true;
            if (r !== pos.right || t !== pos.top) { pos = { right: r, top: t }; store.set('estPos', pos); }
          }
        };
        // v3.29.7：手機上在框上滑動＝捲動網頁（以前會被當成拖動，框跟著手指跑掉）；要拖的話先按住不動約 0.35 秒。
        // 框是 touch-action:none（拖的時候網頁不能跟著捲），所以滑動時由這裡自己捲網頁。滑鼠照舊：按下移動就是拖。
        const HOLD_MS = 350;
        let drag = null;
        box.addEventListener('pointerdown', e => {
          // v3.29.2：起點用框自己設定的 right／top，不用畫面上量到的位置——手機上 vvPin 會用 translate 把框挪進看得到的畫面，
          // 量到的位置已經含那段位移，再寫回 right 等於多挪一次（Pixel 實機：拖一下框就跑到左邊畫面外，還存起來每個網站都歪）
          const r = box.getBoundingClientRect();
          const sr = parseFloat(box.style.right), stp = parseFloat(box.style.top);
          drag = { x: e.clientX, y: e.clientY, right: isFinite(sr) ? sr : PW.innerWidth - r.right, top: isFinite(stp) ? stp : r.top,
                   moved: false, scrolled: false, touch: e.pointerType === 'touch', t0: Date.now(), ly: e.clientY, lx: e.clientX };
          try { box.setPointerCapture(e.pointerId); } catch (err) {}
        });
        box.addEventListener('pointermove', e => {
          if (!drag) return;
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
          if (!drag.moved && !drag.scrolled && Math.hypot(dx, dy) < 8) return;
          if (drag.touch && !drag.moved && (drag.scrolled || Date.now() - drag.t0 < HOLD_MS)) {
            drag.scrolled = true;                       // 沒按住就滑 → 捲網頁，不拖框
            PW.scrollBy(drag.lx - e.clientX, drag.ly - e.clientY);
            drag.lx = e.clientX; drag.ly = e.clientY;
            return;
          }
          drag.moved = true;
          pos = { right: drag.right - dx, top: drag.top + dy };
          place();
        });
        box.addEventListener('pointerup', () => {
          if (!drag) return;
          if (drag.moved) store.set('estPos', pos);
          else if (!drag.scrolled) collapsed = !collapsed;   // 沒有拖、也沒有捲 → 當成點一下
          drag = null;
        });
        box.addEventListener('pointercancel', () => {   // 系統把手勢收走（來電、切 App）：當作沒發生，不存位置
          if (drag && drag.moved) { pos = store.get('estPos', null); place(); }
          drag = null;
        });
        box.addEventListener('dblclick', () => { pos = null; store.set('estPos', null); place(); });
        // v3.29.8：點評估框的動作不要再傳給網頁（Pixel 驗收：XVideos 收到這下點擊，網站自己的程式就想跳轉）
        ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'touchstart', 'touchend', 'contextmenu']
          .forEach(t => box.addEventListener(t, e => e.stopPropagation()));

        setInterval(() => {
          const main = getMain();
          if (!main) { box.style.display = 'none'; return; }
          box.style.display = 'block';
          place();
          if (collapsed) { box.textContent = '⏱'; return; }

          const speed = measureSpeed();
          if (!speed) { box.textContent = '量測網速中…'; return; }

          const need = bitrateFor(main.height);
          const ratio = speed.mbps / need;
          const ratingText = ratio >= 2 ? '順暢' : ratio >= 1.2 ? '可能偶爾卡' : '會卡，建議降畫質';
          const header = shared.adShowing ? '📺 廣告中，以下為預估<br>' : main.fromPage ? '📄 影片還沒開始，以下為預估<br>' : '';

          // 開始播放的預估：原始值存起來給「影片狀態」記錄；有足夠紀錄就校正
          const raw = startupEstimate(main.height) || (need * 5 / speed.mbps + 0.5);
          shared.startEstRaw = raw;
          const [f, n] = startupFactor();
          const vq = shared.vq;
          let startLine = `開始播放：約 ${fmt(raw * (f || 1))}` + (f ? `（依你過去 ${n} 次校正）` : '');
          if (vq && vq.startup !== null && vq.startup >= 0) {
            startLine = `實際開始播放：${fmt(vq.startup)}` + (vq.estAtStart ? `（預估 ${fmt(vq.estAtStart * (f || 1))}）` : '');
          }

          box.innerHTML = statusLine(vq) + header +
            `網速：${speed.mbps.toFixed(1)} Mbps（${speed.source}）<br>` +
            `影片長度：${fmt(main.sec)}<br>` +
            `畫質：${main.height ? main.height + 'p' : '以 720p 預估'}<br>` +
            `${startLine}<br>` +
            `整部載完：約 ${fmt(need * main.sec / speed.mbps)}<br>` +
            `${ratingOf(ratio)} ${ratingText}｜建議最高 ${recommend(speed.mbps)}` +
            (ui.saved ? `<br>🚫 已擋 ${ui.saved} 個廣告請求，網速留給影片` : '');
        }, 1000);
      },
    },

    /* ---------- 列表頁縮圖標示 ---------- */
    listLabels: {
      label: '列表頁縮圖顯示載入時間',
      run() {
        const parseThumbTime = t => {
          let m = t.match(/^(?:(\d+):)?(\d{1,2}):(\d{2})$/);
          if (m) return (+m[1] || 0) * 3600 + (+m[2]) * 60 + (+m[3]);
          m = t.match(/^(?:(\d+)\s*h)?\s*(?:(\d+)\s*min)?$/i);
          if (m && (m[1] || m[2])) return (+m[1] || 0) * 3600 + (+m[2] || 0) * 60;
          m = t.match(/^(\d+)\s*sec$/i);
          return m ? +m[1] : 0;
        };

        setInterval(() => {
          const speed = measureSpeed();
          if (!speed) return;
          const need = BITRATE[720];
          const ratio = speed.mbps / need;

          for (const el of document.querySelectorAll('span, div, var')) {
            if (el.dataset.vhDone || el.children.length > 0) continue;
            // 先用便宜的 textContent 挑掉不是時間的，innerText 每次都要算版面
            if (parseThumbTime((el.textContent || '').trim()) < 60) continue;
            if (el.closest('[class*="player"], [id*="player"], .vh-ui')) continue;
            const sec = parseThumbTime((el.innerText || '').trim());
            if (sec < 60) continue;

            el.dataset.vhDone = '1';
            const fullSec = need * sec / speed.mbps;
            const tag = document.createElement('span');
            tag.textContent = ` ${ratingOf(ratio)} ${fullSec < 60 ? Math.round(fullSec) + '秒' : Math.round(fullSec / 60) + '分'}`;
            tag.style.cssText = 'font-size:11px;margin-left:4px;';
            tag.title = `以 720p、${speed.mbps.toFixed(1)} Mbps 估算整部載完時間`;
            el.appendChild(tag);
          }
        }, 1500);
      },
    },

    /* ---------- 一鍵下載 ---------- */
    download: {
      label: '一鍵下載（右下角）',
      async run() {
        const known = site.isVideoPage && site.isVideoPage();
        const learn = selfLearn && active.includes('selfLearn') ? selfLearn : null;
        if (!known && !(learn && learn.page())) return;        // 網站改版時，isVideoPage 可能也認不出來 → 改看網址
        let src = null;
        try { if (known) src = await site.findSources(); } catch (e) { if (!learn) throw e; console.warn('[Video Helper]', 'findSources', e); }
        if (learn && learn.page()) src = await learn.help(src || { title: document.title, list: [] }, buildDownloadUI);
        if (src && src.list.length) buildDownloadUI(src);
      },
    },

    /* ---------- 自己學會：網站改版、找不到影片時才用（程式在下面 selfLearn，由上面的 download 呼叫）---------- */
    selfLearn: { label: '網站改版時自己學（播一次就學會）', run() {} },
  };

  /* ---------- 自己學會的核心（v3.31.0）：播得出來，就抓得到 ----------
   *
   *   truth()   裁判：現在播的正片是哪個網址
   *   learn()   拿裁判的答案，反過來找網頁把它藏在哪，寫成「規則」
   *   run()     在還沒播的網頁套用規則，核對過才給
   *
   * 規則是純資料：只有「去哪裡拿」，沒有程式碼、沒有這部影片的網址和標題。
   * env 由外面給：{ min 正片最短秒數, insecure 測試用, sameSite(host), get(url, {range}) }
   */
  function makeLearner(env) {
    'use strict';
    const MAX_TEXT = 2e6;
    const log = [];                                   // 這一頁收到的文字回應（只放在記憶體，離開網頁就沒了）
    const seen = [];                                  // 瀏覽器載入紀錄裡看到的清單／影片網址
    let cost = 0;                                     // 我們在網頁裡多花的毫秒

    /* ---------- 記錄網頁收到什麼：只看，不改 ---------- */
    function note(url, method, body, text) {
      if (!text || text.length > MAX_TEXT || log.length >= 300) return;
      try { log.push({ url: new URL(url, location.href).href, method, body: typeof body === 'string' ? body : '', text }); } catch (e) {}
    }
    // 別的使用者腳本（例如正式的 Video Helper）自己發的請求不能算：那是它的本事，不是網頁給的線索
    // 正式腳本也會包住 fetch，所以網頁發的請求一樣會經過它。要看呼叫的路上有沒有「網頁的程式」，全部都是使用者腳本才算它發的
    const frames = () => ((new Error().stack || '').match(/(?:https?|blob|chrome-extension|moz-extension):[^\s)]+/g) || []).map(x => x.replace(/(:\d+)+$/, ''));
    const own = new Set(frames());
    // 呼叫的路上只有自己（不只包 fetch 的這一格）＝ Video Helper 自己發的
    const byScript = () => { const a = frames(), f = a.filter(x => !own.has(x)); return f.length ? f.every(x => /\.user\.js/.test(x)) : a.length > 3; };
    function watch(win) {
      const fetch0 = win.fetch;
      if (typeof fetch0 === 'function') {
        win.fetch = function (input, init) {
          const p = fetch0.apply(this, arguments);
          const t0 = performance.now();
          if (byScript()) return p;
          p.then(r => {
            try {
              const type = r.headers.get('content-type') || '';
              const size = +(r.headers.get('content-length') || 0);
              if (size > MAX_TEXT || !/json|xml|text|mpegurl|javascript/i.test(type)) return;
              const url = r.url || (typeof input === 'string' ? input : input.url || String(input));
              const method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
              r.clone().text().then(x => note(url, method, init && init.body, x), () => {});
            } catch (e) {}
          }, () => {});
          cost += performance.now() - t0;
          return p;                                   // 原封不動交回去
        };
      }
      const XP = win.XMLHttpRequest && win.XMLHttpRequest.prototype;
      if (XP) {
        const info = new WeakMap(), open0 = XP.open, send0 = XP.send;
        XP.open = function (method, url) { info.set(this, { method: String(method).toUpperCase(), url: String(url) }); return open0.apply(this, arguments); };
        XP.send = function (body) {
          const i = info.get(this);
          if (i && !byScript()) {
            this.addEventListener('load', () => {
              const t0 = performance.now();
              try {
                const rt = this.responseType;
                const text = rt === '' || rt === 'text' ? this.responseText : rt === 'json' ? JSON.stringify(this.response) : '';
                if (text && /^\s*[[{<#"]/.test(text)) note(this.responseURL || i.url, i.method, body, text);
              } catch (e) {}
              cost += performance.now() - t0;
            });
          }
          return send0.apply(this, arguments);
        };
      }
      try {                                           // 上面沒看到的（例如在 Worker 裡連線），至少知道網址
        new win.PerformanceObserver(l => {
          for (const e of l.getEntries()) if (/\.(m3u8|mp4)(\?|$)/i.test(e.name) && !seen.includes(e.name)) { seen.push(e.name); if (seen.length > 30) seen.shift(); }
        }).observe({ type: 'resource', buffered: true });
      } catch (e) {}
    }

    /* ---------- 讀資料（不用 eval） ---------- */
    // 寬鬆的讀法：吃得下 JSON，也吃得下 {a:'b'} 這種 JS 寫法；看不懂就丟例外
    function loose(s, start) {
      let i = start;
      const ws = () => { while (i < s.length && /\s/.test(s[i])) i++; };
      const ESC = { n: '\n', t: '\t', r: '\r', b: '\b', f: '\f' };
      const str = q => {
        let o = ''; i++;
        while (i < s.length && s[i] !== q) {
          if (s[i] === '\\') {
            const c = s[++i];
            if (c === 'u') { o += String.fromCharCode(parseInt(s.substr(i + 1, 4), 16)); i += 4; }
            else if (c === 'x') { o += String.fromCharCode(parseInt(s.substr(i + 1, 2), 16)); i += 2; }
            else o += ESC[c] || c;
          } else o += s[i];
          i++;
        }
        if (s[i] !== q) throw new Error('bad string');
        i++;
        return o;
      };
      const WORD = { true: true, false: false, null: null, undefined: null, '!0': true, '!1': false, 'void 0': null };
      const val = depth => {
        if (depth > 40) throw new Error('too deep');
        ws();
        const c = s[i];
        if (c === '{') {
          const o = {}; i++;
          for (;;) {
            ws();
            if (s[i] === '}') { i++; return o; }
            let k;
            if (s[i] === '"' || s[i] === "'") k = str(s[i]);
            else { const m = /^[\w$]+/.exec(s.slice(i, i + 80)); if (!m) throw new Error('bad data'); k = m[0]; i += k.length; }
            ws();
            if (s[i++] !== ':') throw new Error('bad data');
            o[k] = val(depth + 1);
            ws();
            if (s[i] === ',') i++; else if (s[i] !== '}') throw new Error('bad data');
          }
        }
        if (c === '[') {
          const a = []; i++;
          for (;;) {
            ws();
            if (s[i] === ']') { i++; return a; }
            a.push(val(depth + 1));
            ws();
            if (s[i] === ',') i++; else if (s[i] !== ']') throw new Error('bad data');
          }
        }
        if (c === '"' || c === "'") return str(c);
        const m = /^(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|true|false|null|undefined|!0|!1|void 0)/i.exec(s.slice(i, i + 40));
        if (!m) throw new Error('bad data');
        i += m[0].length;
        return Object.prototype.hasOwnProperty.call(WORD, m[0]) ? WORD[m[0]] : +m[0];
      };
      const v = val(0);
      return [v, i];
    }
    const isObj = v => !!v && typeof v === 'object';
    // 從 { 或 [ 開始，找到對應的結尾（比一個字一個字讀快很多）；找不到回 -1
    function endOf(s, i) {
      const re = /"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[{}[\]]/g;
      re.lastIndex = i;
      let depth = 0, m;
      while ((m = re.exec(s))) {
        if (m[0] === '{' || m[0] === '[') depth++;
        else if ((m[0] === '}' || m[0] === ']') && --depth === 0) return re.lastIndex;
      }
      return -1;
    }
    function parseText(t) {
      const s = t.trim();
      if (/^[[{"]/.test(s)) {
        try { return JSON.parse(s); } catch (e) {}
        try { return loose(s, 0)[0]; } catch (e) {}
      }
      if (/^<(\?xml|[A-Za-z])/.test(s) && !/^<(!doctype|html)/i.test(s)) {
        const x = new DOMParser().parseFromString(s, 'text/xml');
        if (!x.querySelector('parsererror')) {
          const conv = n => {
            const o = {};
            for (const a of n.attributes) o['@' + a.name] = a.value;
            const text = [...n.childNodes].filter(c => c.nodeType === 3 || c.nodeType === 4).map(c => c.nodeValue).join('').trim();
            if (text) o['#text'] = text;
            for (const c of n.children) (o[c.tagName] = o[c.tagName] || []).push(conv(c));
            return o;
          };
          return conv(x.documentElement);
        }
      }
      return null;
    }

    // 網頁上所有「資料來源」：[記號, 值]。script＝JSON 區塊、var＝程式裡的物件、str＝程式裡的字串、attr＝標籤屬性、resp＝連線回應
    // want：套用規則時只要某一個記號，其他的不用讀，省時間
    function sources(want) {
      const out = [], need = k => !want || want.k === k, hit = id => !want || wild(id) === want.id;
      if (need('script') || need('var') || need('str')) for (const el of document.querySelectorAll('script:not([src])')) {
        const t = el.textContent;
        if (t.length < 20 || t.length > 3e6) continue;
        const id = el.id ? '#' + el.id : '';
        if (/json/.test(el.type)) {
          const name = id || 'type=' + el.type;
          const v = need('script') && hit(name) ? parseText(t) : null;
          if (v) out.push([{ k: 'script', id: name }, v]);
          continue;
        }
        if (need('var')) vars(t, id, want, hit, out);
        if (need('str')) {
          const count = {};
          for (const q of t.matchAll(/([\w$.]{2,60})\s*[=:(]\s*(?:\[\s*1\s*,\s*|"[^"]{0,40}"\s*,\s*)?("(?:[^"\\]|\\.){8,}"|'(?:[^'\\]|\\.){8,}')/g)) {
            const k = count[q[1]] = (count[q[1]] || 0) + 1, name = id + q[1] + '~' + k;
            if (k >= 20 || !hit(name)) continue;
            try { out.push([{ k: 'str', id: name }, loose(q[2], 0)[0]]); } catch (e) {}
          }
        }
      }
      if (need('attr')) for (const el of document.querySelectorAll(want ? `[${CSS.escape(want.a)}]` : '*')) {
        if (el.closest('.vh-ui')) continue;                    // 自己畫的東西不算
        const nm = el.tagName.toLowerCase() + (el.getAttribute('name') ? `[name="${el.getAttribute('name')}"]`
          : el.getAttribute('property') ? `[property="${el.getAttribute('property')}"]`
            : el.id && !/\d{3}/.test(el.id) ? '#' + el.id
              : /^link$/i.test(el.tagName) ? ['rel', 'as'].filter(k => el.getAttribute(k)).map(k => `[${k}="${el.getAttribute(k)}"]`).join('') : '');   // <link> 每頁數量不一樣，不能只算第幾個
        if (!hit(nm)) continue;
        for (const a of el.attributes) {
          if (a.value.length < 3 || /^(class|style|srcset|on\w+)$/.test(a.name) || (want && a.name !== want.a)) continue;
          const v = /^\s*[[{]/.test(a.value) ? parseText(a.value) : a.value;
          if (v != null) out.push([{ k: 'attr', id: nm, a: a.name }, v]);
        }
      }
      if (need('resp')) for (const r of log) { const v = parseText(r.text); if (v != null) out.push([{ k: 'resp', r }, v]); }
      return out;
    }
    // 程式裡的物件：名字 = {…}、名字: […]、名字({…})
    function vars(t, id, want, hit, out) {
      const re = /([\w$.[\]'"-]{1,60})\s*[=:(]\s*(?=[[{])/g;
      const inside = want ? want.id.replace(/^#[^A-Za-z_$]*/, '').split('#')[0] : '';
      let m, n = 0;
      while ((m = re.exec(t)) && n < 400) {
        const start = re.lastIndex, end = endOf(t, start);
        if (end < 0 || end - start <= 20) continue;
        const mine = hit(id + m[1]);
        if (want && !mine && inside && !t.slice(start, end).includes(inside)) { re.lastIndex = end; continue; }   // 裡面沒有要找的名字，整塊跳過
        const s = t.slice(start, end);
        let v;
        try { v = JSON.parse(s); } catch (e) { try { v = loose(s, 0)[0]; } catch (x) { continue; } }              // 不是資料（是程式）：往裡面找
        re.lastIndex = end; n++;
        if (mine) out.push([{ k: 'var', id: id + m[1] }, v]);
      }
    }

    /* ---------- 小工具 ---------- */
    const norm = u => { try { const x = new URL(u, location.href); return /^https?:$/.test(x.protocol) ? x : null; } catch (e) { return null; } };
    const urlish = s => /^(https?:)?\/\/[^\s"'<>]+$|^\/[^\s"'<>]*\.[a-z0-9]{2,5}(\?|$)/i.test(s);
    const b64 = s => { try { return /^[\w+/=-]{12,}$/.test(s) ? atob(s.replace(/-/g, '+').replace(/_/g, '/')) : ''; } catch (e) { return ''; } };
    const DEC = {
      raw: s => s,
      b64,
      rb64: s => b64([...s].reverse().join('')),
      uri: s => { try { return /%/.test(s) ? decodeURIComponent(s) : ''; } catch (e) { return ''; } },
    };
    const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    // 名字裡的影片編號換成 #（flashvars_12345 → flashvars_#）
    const wild = s => String(s).replace(/[0-9a-f]{8}-[0-9a-f-]{20,}/gi, '#').replace(/\d{4,}/g, '#');
    const INNER = { url: /https?:(?:\/\/|\\\/\\\/)[^\s"'<>\x00-\x1f]+/, b64url: /https?:\/\/[^\s"'<>\x00-\x1f]+/ };
    const inner = (s, how) => {
      const m = (how === 'b64url' ? b64(String(s)) : String(s)).match(INNER[how]);
      return m ? m[0].replace(/\\\//g, '/') : '';
    };
    // 走訪每個字和數字。路徑的一格是字串（欄位名稱），或 {re}（名稱帶編號）、{sub}（字串裡面包著網址）
    function* leaves(v, p = [], d = 0) {
      if (typeof v === 'string' || typeof v === 'number') {
        yield [p, String(v)];
        if (typeof v === 'string' && v.length > 20) {
          const a = /^https?:/.test(v) ? '' : inner(v, 'url');
          if (a && a !== v) yield [p.concat({ sub: 'url' }), a];
          const b = inner(v, 'b64url');
          if (b && b !== v && b !== a) yield [p.concat({ sub: 'b64url' }), b];
        }
      } else if (isObj(v) && d < 30) for (const k in v) yield* leaves(v[k], p.concat(k), d + 1);
    }
    const step = (a, k) => a == null ? a
      : typeof k !== 'object' ? a[k]
        : k.sub ? inner(a, k.sub)
          : !isObj(a) ? undefined
            : k.by ? only(Object.keys(a).filter(x => String(get(a[x], k.by)) === pageIds()[k.id]), a)
              : k.id ? a[k.pre + pageIds()[k.id] + k.suf]
                : only(Object.keys(a).filter(x => wild(x) === k.re), a);
    // 同一頁可能有好幾部影片的資料：分不出是哪一部就不要，不可以拿第一個
    const only = (ks, a) => ks.length === 1 ? a[ks[0]] : undefined;
    const get = (v, p) => p.reduce(step, v);
    // 把路徑裡跟「這部影片」有關的部分換成「去網頁網址拿編號」：
    //   鍵就是編號 {"123456": …} → {id, pre, suf}；清單裡有一格寫著編號 [{id: 123456, …}] → {id, by}；其他帶編號的名稱 → {re}
    const star = (p, root) => {
      const ids = Object.entries(pageIds()).filter(([, v]) => v.length >= 4 && /\d/.test(v)).sort((a, b) => b[1].length - a[1].length);
      return p.map((k, i) => {
        if (typeof k === 'object') return k;
        for (const [id, v] of ids) if (k.includes(v)) {
          const [pre, suf] = [k.slice(0, k.indexOf(v)), k.slice(k.indexOf(v) + v.length)];
          if (wild(pre + suf) === pre + suf) return { id, pre, suf };
        }
        const list = root && get(root, p.slice(0, i));
        if (Array.isArray(list) && list.length > 1 && isObj(list[k])) for (const [q, x] of leaves(list[k])) {
          if (q.length > 3 || q.some(y => typeof y === 'object' || /\d/.test(y))) continue;
          const id = (ids.find(([, v]) => v === x) || [])[0];
          if (id && list.filter(y => String(get(y, q)) === x).length === 1) return { id, by: q };
        }
        return wild(k) === k ? k : { re: wild(k) };
      });
    };
    // 同一個人的瀏覽器算出來才一樣的短碼：用來認「這是學的時候那一部」，不存網址
    const mark = s => { let h = env.salt >>> 0; for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619) >>> 0; return h; };

    const LADDER = [144, 240, 270, 360, 432, 480, 540, 576, 720, 1080, 1440, 2160];
    const quality = o => {
      const s = String(o);
      if (s.length > 40) return 0;
      if (/^4k$/i.test(s.trim())) return 2160;
      for (const m of s.matchAll(/(\d{3,4})/g)) if (LADDER.includes(+m[1])) return +m[1];
      return 0;
    };
    // 這個畫質標籤跟正在播的畫面對得上嗎？（寬銀幕、直式影片的高度不會剛好是 720）
    const fits = (q, T) => !!q && (!T.h || [T.h, T.w].some(x => x && q >= x * .95 && q <= x * 1.05) || (q >= T.h * .95 && q <= T.h * 1.9));

    /* ---------- 裁判 ---------- */
    const listDur = t => [...t.matchAll(/#EXTINF:\s*([\d.]+)/g)].reduce((a, m) => a + +m[1], 0);
    const isMaster = t => /#EXT-X-STREAM-INF/.test(t);
    const variants = t => new Set([...t.matchAll(/RESOLUTION=(\d+x\d+)/g)].map(m => m[1])).size;
    function mainVideo() {
      return [...document.querySelectorAll('video')]
        .filter(v => isFinite(v.duration) && v.duration > env.min && v.currentTime > 0)
        .sort((a, b) => (b.paused ? 0 : 1) - (a.paused ? 0 : 1) || b.duration - a.duration)[0] || null;
    }
    async function truth() {
      const v = mainVideo();
      if (!v) return null;
      const T = { dur: v.duration, h: v.videoHeight || 0, w: v.videoWidth || 0 };
      if (/^https?:/.test(v.currentSrc) && !/\.m3u8(\?|$)/i.test(v.currentSrc)) return { ...T, url: v.currentSrc, kind: 'file' };
      const near = t => Math.abs(listDur(t) - T.dur) < Math.max(1.5, T.dur * .02);
      const find = () => log.filter(r => /^\s*#EXTM3U/.test(r.text) && /#EXTINF/.test(r.text) && near(r.text)).pop();
      const master = u => { const path = new URL(u).pathname; return log.find(r => isMaster(r.text) && r.text.split(/\r?\n/).some(l => {
        if (!l.trim() || l.trim()[0] === '#') return false;
        try { return new URL(l.trim(), r.url).pathname === path; } catch (e) { return false; }
      })); };
      let med = find(), mas = med && master(med.url);
      if (!mas) {                                     // 沒看到清單或總表的內容（在 Worker 裡抓的，或比腳本早載完）→ 自己再讀一次
        for (const u of seen.filter(x => /\.m3u8(\?|$)/i.test(x) && !log.some(r => r.url === x)).slice(-6)) {
          const r = await env.get(u);
          if (r && r.text) note(u, 'GET', '', r.text);
        }
        med = med || find();
        mas = med && master(med.url);
      }
      if (!med) return null;
      // 總表裡只有一種畫質（Pornhub 就是這樣）→ 其他畫質要到網頁資料裡找，不能當成「全部都有了」
      return { ...T, url: (mas || med).url, media: med.url, kind: mas && variants(mas.text) > 1 ? 'master' : 'media' };
    }

    /* ---------- 學 ---------- */
    // 網址裡可能是影片編號的部分。用「第幾段」記，不能用長度排序（每部影片的長度都不一樣）
    const COMMON = /^(videos?|watch|view_video\.php|embed|play|player|media|index\.\w+|[a-z]{2})$/i;
    function pageIds() {
      const out = {};
      const add = (k, v) => {
        if (!v || v.length < 3 || COMMON.test(v)) return;
        out[k] = v;
        (v.match(/[A-Za-z0-9_]*\d[A-Za-z0-9_]*/g) || []).filter(x => x.length >= 3 && x !== v).slice(0, 4).forEach((x, j) => { out[k + '.' + j] = x; });
      };
      decodeURIComponent(location.pathname).split('/').filter(Boolean).forEach((v, i) => add('p' + i, v));
      for (const [k, v] of new URLSearchParams(location.search)) add('q:' + k, v);
      return out;
    }
    // 看起來像權杖、簽章、到期時間的東西：不可以存進規則
    const SECRET_KEY = /tok|sig|hash|auth|sess|expire|valid|key|hdnea|hmac|jwt|csrf|user|uid|ip$/i;
    const secret = s => s.length >= 20 && /\d/.test(s) && /[a-z]/i.test(s) || /^\d{10}(\d{3})?$/.test(s) || /^eyJ/.test(s);

    // 把一個請求變成範本：編號挖空（⟦第幾段⟧）、權杖拿掉。改不乾淨就回 null（只能被動等網頁自己發，不能重送）
    function template(r) {
      const u = new URL(r.url);
      let from = null, active = r.method === 'GET' && env.sameSite(u.hostname), known = 0;
      const ids = Object.entries(pageIds()).sort((a, b) => b[1].length - a[1].length);
      const state = [];
      const fill = s => {
        for (const [k, v] of ids) if (s === v || (v.length >= 5 && s.includes(v))) { known++; return s.split(v).join(`⟦${k}⟧`); }
        if (s.length >= 4 && s.length < 400 && (/\d/.test(s))) {
          if (!state.length) for (const [src, v] of sources()) if (src.k !== 'resp') for (const [p, x] of leaves(v)) if (x.length >= 4 && x.length < 400) state.push([src, p, x, v]);
          const hit = state.find(x => x[2] === s) || state.find(x => x[2].length > s.length && new RegExp(`(^|[=/:_-])${esc(s)}(?=\\D|$)`).test(x[2]) && /^\d{5,}$/.test(s));
          if (hit && (!from || from.v === s)) {
            const sub = hit[2] === s ? null : wild(hit[2].slice(0, hit[2].indexOf(s))).slice(-12);
            from = { v: s, src: { k: hit[0].k, id: wild(hit[0].id), a: hit[0].a }, p: star(hit[1], hit[3]), sub };
            known++;
            return '⟦s⟧';
          }
        }
        return null;
      };
      const parts = u.pathname.split('/').map(s => {
        const d = decodeURIComponent(s), f = d && fill(d);
        if (f) return f;
        if (secret(d) || /\d{5,}/.test(d)) { active = false; return '*'; }   // 認不出來的編號：不能照抄，會拿到別部影片
        return d;
      });
      const query = [];
      for (const [k, v] of u.searchParams) {
        const f = v && fill(v);
        if (f) query.push([k, f]);
        else if (secret(v) || (SECRET_KEY.test(k) && v.length > 6)) continue;
        else if (/^\d{5,}$/.test(v)) active = false;                         // 不知道是什麼的長數字
        else query.push([k, v]);
      }
      if (!known) active = false;                                            // 沒有任何編號：重送只會拿到學的那一部
      if (from) delete from.v;
      return { m: r.method, host: u.hostname, path: parts.join('/'), query, active, from };
    }
    // 挖空的地方要填這一頁的編號才算同一個請求：頁面也會去要「相關影片」的資料，網址長得一樣
    function matcher(t, ids) {
      let miss = false;
      const put = (s, f) => s.replace(/⟦(.+?)⟧|[^⟦]+/g, (m, k) => {
        if (k === undefined) return f(m);
        if (ids[k] == null) { miss = true; return ''; }
        return f(ids[k]);
      });
      const re = new RegExp('^' + t.path.split('/').map(x => x === '*' ? '[^/]+' : put(x, esc)).join('/') + '$');
      const query = t.query.filter(([, v]) => /⟦/.test(v)).map(([k, v]) => [k, put(v, x => x)]);
      const loosePath = t.path.includes('*');
      return { miss, loose: loosePath, put, test: x => { const u = new URL(x.url); return x.method === t.m && u.hostname === t.host && re.test(decodeURIComponent(u.pathname)) && query.every(([k, v]) => u.searchParams.get(k) === v); } };
    }

    async function learn() {
      const t0 = performance.now();
      const T = await truth();
      if (!T) return { err: 'no-video' };
      const target = norm(T.url), key = target.origin + target.pathname, tpath = decodeURIComponent(target.pathname);
      // 網址後面要帶權杖的話，光靠編號拼不出來，不用試「拼網址」那種規則
      const signed = [...target.searchParams].some(([k, v]) => secret(v) || SECRET_KEY.test(k));
      const S = sources(), found = [];
      for (const [src, v] of S) {
        // 播放之後才出現的 <video src>、<source src> 不能當線索：下一頁還沒播就沒有
        if (src.k === 'attr' && /^video\b/.test(src.id) && src.a === 'src') continue;
        for (const [p, s] of leaves(v)) {
          for (const d in DEC) {
            const x = DEC[d](s);
            if (!x || x.length < 4) continue;
            const depth = p.length + (src.k === 'resp' ? 1 : src.k === 'str' ? 8 : 0) + (d === 'raw' ? 0 : 2);
            if (urlish(x)) {
              const n = norm(x);
              if (n && n.origin + n.pathname === key) found.push({ src, root: v, p, d, how: 'url', cost: depth + (n.href === target.href ? 0 : 20) });
            } else if (!signed && d === 'raw' && x.length >= 5 && x.length < 300 && /[\d/]/.test(x) && tpath.includes(x)) {
              const i = tpath.indexOf(x);
              found.push({ src, root: v, p, d, how: 'part', pre: target.origin + tpath.slice(0, i), suf: tpath.slice(i + x.length), cost: 40 + depth - Math.min(20, x.length / 4) });
            }
          }
        }
      }
      if (!found.length) return { err: 'not-found', T, ms: performance.now() - t0 };
      found.sort((a, b) => a.cost - b.cost);
      const rules = [];
      for (const c of found.slice(0, 12)) {
        const r = { how: c.how, d: c.d, kind: T.kind, p: star(c.p, c.root), not: mark(target.pathname) };
        if (c.how === 'part') {
          if ((c.pre + c.suf).split(/[/_.?=&-]/).some(x => secret(x) || /^\d{6,}$/.test(x))) continue;   // 前後還有別的編號：換一部就不對
          r.pre = c.pre; r.suf = c.suf;
        }
        r.src = c.src.k === 'resp' ? { k: 'resp', t: template(c.src.r) } : { k: c.src.k, id: wild(c.src.id), a: c.src.a, n: S.filter(([s]) => s.k === c.src.k && wild(s.id) === wild(c.src.id) && s.a === c.src.a).findIndex(([s]) => s === c.src) };
        if (T.kind !== 'master') r.sib = siblings(c, T);
        if (clean(r)) rules.push(r);
      }
      return { T, rules: rules.slice(0, 6), ms: performance.now() - t0, err: rules.length ? '' : 'not-clean' };
    }

    // 找同一層的其他畫質：從最裡面往外找，有「畫質標籤」的那一層才算
    function siblings(c, T) {
      let fallback = null;
      for (let i = c.p.length - 1; i >= 0; i--) {
        const par = get(c.root, c.p.slice(0, i)), me = c.p[i], tail = c.p.slice(i + 1);
        if (!isObj(par) || typeof me === 'object') continue;
        const like = Object.keys(par).filter(k => { const x = get(par[k], tail); return typeof x === 'string' && (c.how === 'part' ? x.length > 3 : urlish(DEC[c.d](x))); });
        if (like.length < 2) continue;
        if (Array.isArray(par)) {
          if (isObj(par[me])) for (const [q, s] of leaves(par[me])) if (!urlish(s) && fits(quality(s), T) && new Set(like.map(k => quality(get(par[k], q)))).size > 1) return { i, qf: star(q) };
          fallback = { i, qf: null };
        } else if (fits(quality(me), T)) return { i, key: 1 };
        else if (!fallback) fallback = { i, key: 1 };
      }
      return fallback;
    }

    // 存之前的最後一關：規則裡不可以有這部影片的編號、標題，也不可以有像權杖的東西
    function clean(r) {
      const s = JSON.stringify(r);
      const words = [...Object.values(pageIds()).filter(x => x.length >= 5 && /\d/.test(x)), document.title.slice(0, 40)].filter(x => x && x.length >= 5);
      if (words.some(w => s.includes(w))) return false;
      return !(s.match(/[A-Za-z0-9_-]{20,}/g) || []).some(secret);
    }

    /* ---------- 用：還沒播的網頁 ---------- */
    const MEDIA = /^\s*#EXTM3U|^.{4}(ftyp|styp|moov)/s;
    async function apply(r) {
      let vals = [];
      if (r.src.k === 'resp') {
        const t = r.src.t, ids = pageIds();
        if (t.from) {                                 // 編號不在網址裡，在網頁資料的某個地方
          for (const [, v] of sources(t.from.src)) {
            let x = get(v, t.from.p);
            if (x == null) continue;
            x = String(x);
            if (t.from.sub != null) { const m = new RegExp(esc(t.from.sub).replace(/#/g, '\\d{4,}') + '(\\d{5,})').exec(x); x = m && m[1]; }
            if (x) { ids.s = x; break; }
          }
        }
        const same = matcher(t, ids), hits = log.filter(same.test);
        // 有認不出來的編號（*）又不只一個候選 → 分不出哪個是這部影片，寧可不要
        if (!same.miss && !(same.loose && new Set(hits.map(x => x.url.split('?')[0])).size > 1)) vals = hits.map(x => parseText(x.text));
        if (!hits.length && t.active && t.m === 'GET' && env.sameSite(t.host)) {      // 網頁還沒去要 → 只對同一個網站、只用 GET 補問一次
          const u = new URL('https://' + t.host);
          if (env.insecure) u.protocol = location.protocol, u.port = location.port;
          u.pathname = t.path.split('/').map(s => encodeURIComponent(same.put(s, x => x))).join('/');
          for (const [k, v] of t.query) u.searchParams.set(k, same.put(v, x => x));
          if (!same.miss) { const x = await env.get(u.href); if (x && x.text) vals = [parseText(x.text)]; }
        }
      } else {
        const all = sources(r.src).map(x => x[1]);
        vals = r.src.n < all.length ? [all[r.src.n]] : [];                            // 同樣的記號有好幾個時，要同一個位置
      }
      const make = x => {
        if (typeof x !== 'string' && typeof x !== 'number') return null;
        const n = r.how === 'part' ? norm(r.pre + encodeURI(x) + r.suf) : urlish(DEC[r.d](String(x))) ? norm(DEC[r.d](String(x))) : null;
        return n && mark(n.pathname) !== r.not ? n.href : null;                       // 跟學的那一部一樣＝抓錯了
      };
      for (const v of vals) {
        if (v == null) continue;
        const out = [];
        if (r.sib) {
          const par = get(v, r.p.slice(0, r.sib.i)), tail = r.p.slice(r.sib.i + 1);
          if (isObj(par)) for (const k in par) {
            const u = make(get(par[k], tail));
            if (u && !out.some(o => o.url === u)) out.push({ url: u, height: r.sib.key ? quality(k) : r.sib.qf ? quality(get(par[k], r.sib.qf)) : 0 });
          }
        } else { const u = make(get(v, r.p)); if (u) out.push({ url: u, height: 0 }); }
        if (out.length) return out;
      }
      return [];
    }

    // MP4 檔頭：畫面高度、長度
    function mp4Info(b) {
      const u32 = i => ((b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3]) >>> 0;
      const at = name => { for (let i = 4; i < b.length - 100; i++) if (b[i] === name.charCodeAt(0) && b[i + 1] === name.charCodeAt(1) && b[i + 2] === name.charCodeAt(2) && b[i + 3] === name.charCodeAt(3)) return i + 4; return -1; };
      const o = { height: 0, dur: 0 };
      const m = at('mvhd');
      if (m > 0) o.dur = b[m] ? u32(m + 28) / u32(m + 20) : u32(m + 16) / u32(m + 12);
      const t = at('tkhd');
      if (t > 0) { const h = u32(t + (b[t] ? 92 : 80)) >>> 16; if (h > 100 && h < 5000) o.height = h; }
      return o;
    }
    // 網頁自己說這部影片多長（沒寫就 0）
    function pageDur() {
      const iso = s => { const m = /^PT?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.\d+)?S)?$/.exec(s || ''); return m ? (+m[1] || 0) * 3600 + (+m[2] || 0) * 60 + (+m[3] || 0) : /^\d+$/.test(s || '') ? +s : 0; };
      const meta = document.querySelector('meta[property="video:duration"], meta[property="og:duration"], meta[property="og:video:duration"], meta[itemprop="duration"]');
      let d = meta ? iso(meta.content) : 0;
      if (!d) for (const s of document.querySelectorAll('script[type="application/ld+json"]')) { const m = s.textContent.match(/"duration"\s*:\s*"([^"]+)"/); if (m && (d = iso(m[1]))) break; }
      return d;
    }
    // 一個網址的長度：清單就把片段加起來，MP4 讀檔頭。讀不到回 0
    async function durOf(url) {
      const r = await env.get(url, { range: 400000 });
      if (!r) return 0;
      if (/^\s*#EXTM3U/.test(r.text)) {
        if (!isMaster(r.text)) return listDur(r.text);
        const l = r.text.split(/\r?\n/).map(x => x.trim()).find(x => x && x[0] !== '#');
        const q = l && await env.get(new URL(l, url).href);
        return q ? listDur(q.text) : 0;
      }
      return mp4Info(r.bytes).dur;
    }

    // 套用規則。核對：① 真的抓得到 ② 真的是影片 ③ 不是學的那一部 ④ 網頁有寫長度的話要對得上
    async function run(rules) {
      const t0 = performance.now(), want = pageDur();
      for (let i = 0; i < rules.length; i++) {
        const list = await apply(rules[i]);
        const good = [];
        for (const x of list.slice(0, 12)) {
          const r = await env.get(x.url, { range: x.height ? 2048 : 400000 });
          if (!r || !MEDIA.test(r.text.slice(0, 64))) continue;
          if (!x.height && !/^\s*#EXTM3U/.test(r.text)) x.height = mp4Info(r.bytes).height;
          x.hls = /^\s*#EXTM3U/.test(r.text);
          if (isMaster(r.text)) x.master = r.text;
          good.push(x);
        }
        if (!good.length) continue;
        // 同一部影片的各畫質，長度一定一樣。沒有畫質標籤、或同一個高度出現兩次的時候要查：可能是「好幾部影片」的清單
        const sib = rules[i].sib;
        if (good.length > 1 && sib && (!sib.key && !sib.qf || new Set(good.map(x => x.height)).size < good.length)) {
          const ds = await Promise.all(good.map(x => durOf(x.url)));
          if (ds.some(d => !d || Math.abs(d - ds[0]) > 1.5)) continue;
        }
        if (want > env.min) {
          const d = await durOf(good[0].url);
          if (d && Math.abs(d - want) > Math.max(3, want * .03)) return { list: [], bad: 'length', rule: i, ms: performance.now() - t0 };
        }
        return { list: good, rule: i, ms: performance.now() - t0 };
      }
      return { list: [], ms: performance.now() - t0 };
    }

    return { watch, truth, learn, run, mainVideo, durOf, isMaster, log, seen, cost: () => cost };
  }

  /* ---------- 自己學會（v3.31.0，docs/infra/09-自己學會.md）----------
   * 只有「現在的方法找不到影片」時才會動：
   *   ① 上次在這個網站學過 → 不用播就先試，核對過才列出來
   *   ② 沒學過 → 請你按播放，看播放器正在用哪個網址，記下網頁把它藏在哪，下一部就不用先播
   *   ③ 播放後再跟播放器核對一次；抓到別部影片 → 換成對的、丟掉那條規則；錯兩次就不再用學的，改成每次都先播
   * 現在的方法找得到的時候：不包 fetch、不讀網頁、不連線、不存東西。
   * 規則只有「去哪裡拿」，沒有網址、標題、權杖，只存在腳本管理器裡（不放網站的 localStorage）。
   */
  const selfLearn = (() => {
    // 影片頁的網址長相（2026-12-25 在真實網站核對過，SpankBang 除外）。列表頁（例如 XVideos 的 /videos-…）不能算
    const page = { Pornhub: /^\/view_video\.php/, XVideos: /^\/video[.\d]/, XNXX: /^\/video-\w+\//, xHamster: /^\/videos\/[^/]+-\w+\/?$/, YouPorn: /^\/watch\/\d+/,
      RedTube: /^\/\d{4,}\/?$/, Tube8: /^\/porn-video\/\d+/, YouJizz: /^\/videos\/[^/]+\.html/, SpankBang: /^\/\w+\/video\// }[site.name];
    const HAS_GM = typeof GM_getValue === 'function' && typeof GM_setValue === 'function';
    if (!page || !IS_TOP || !HAS_GM) return null;            // 只擋廣告的網站沒有這個功能
    const VER = 1;                                           // 規則的寫法改了就 +1，舊的不用
    const load = () => { try { const v = gmGetValue('sl_' + site.name); if (!v || v.v !== VER) return { v: VER };
      if (v.at && Date.now() - v.at > 30 * 864e5) { delete v.bad; delete v.at; } return v; } catch (e) { return { v: VER }; } };
    const save = v => { try { gmSetValue('sl_' + site.name, v); } catch (e) {} };
    const okHost = h => h.includes('.') && !/^[\d.]+$/.test(h) && !h.includes(':') && !/(^|\.)(localhost|local|lan|internal|home|arpa)$/i.test(h);
    // 只用 https、不連內部網路、最多讀 3 MB
    const get = (url, opt = {}) => new Promise(resolve => {
      let u, req, done = false;
      try { u = new URL(url); } catch (e) { return resolve(null); }
      if (u.protocol !== 'https:' || !okHost(u.hostname)) return resolve(null);
      const end = v => { if (!done) { done = true; resolve(v); } };
      req = gmXhr({
        method: 'GET', url: u.href, responseType: 'arraybuffer', timeout: 15000,
        headers: { ...FROM_PAGE(), ...(opt.range ? { Range: `bytes=0-${opt.range - 1}` } : {}) },
        onprogress: e => { if (e.loaded > 3e6) { end(null); try { req.abort(); } catch (x) {} } },
        onload: r => {
          if (!(r.status >= 200 && r.status < 300) || !r.response) return end(null);
          const bytes = new Uint8Array(r.response);
          end({ bytes, text: [0x7b, 0x5b, 0x22, 0x23, 0x3c, 0x20, 0x0a, 0x0d, 0xef].includes(bytes[0]) ? new TextDecoder().decode(bytes) : String.fromCharCode(...bytes.slice(0, 64)) });
        },
        onerror: () => end(null), ontimeout: () => end(null), onabort: () => end(null),
      });
    });
    let L = null, onSeen = null, fixed = null;
    const start = () => {
      if (L) return;
      const st = load();
      if (!st.salt) { st.salt = crypto.getRandomValues(new Uint32Array(1))[0] || 1; save(st); }
      L = makeLearner({ min: 120, insecure: false, salt: st.salt, get, sameSite: h => h === HOST || baseOf(h) === HOME });
      L.watch(PW);
    };
    const pathOf = u => { try { return new URL(u, location.href).pathname; } catch (e) { return ''; } };
    // 變成下載面板看得懂的清單；總表就展開成各個畫質
    const toList = found => {
      const out = [];
      for (const x of found) {
        const v = x.master ? parseMaster(x.master, x.url).filter(y => y.height) : [];
        if (v.length) v.forEach(y => out.push({ label: y.height + 'p', height: y.height, kind: 'hls', url: y.url, bw: y.bw, audio: y.audio }));
        else out.push({ label: x.height ? x.height + 'p' : '這部影片', height: x.height || 0, kind: x.hls ? 'hls' : 'mp4', url: x.url });
      }
      const seen = new Set();
      return out.sort((a, b) => b.height - a.height || (a.kind === 'mp4' ? -1 : 1)).filter(x => !seen.has(x.height) && seen.add(x.height));
    };
    // 每一個都要是正在播的這一部，有一個不是就算抓錯；讀不到長度就說不知道
    async function check(found, T) {
      let blind = false;
      for (const x of found) {
        const ps = [pathOf(x.url), ...(x.master ? parseMaster(x.master, x.url).map(y => pathOf(y.url)) : [])];
        if (ps.includes(pathOf(T.url)) || (T.media && ps.includes(pathOf(T.media)))) continue;
        const d = await L.durOf(x.url);
        if (!d) blind = true; else if (Math.abs(d - T.dur) > 1.5) return 'wrong';
      }
      return blind ? '?' : 'ok';
    }
    // 等你按播放 → 學 → 把這一部的畫質列出來
    async function follow(given) {
      const here = location.pathname + location.search;
      for (let i = 0; i < 1800; i++) {
        await new Promise(r => setTimeout(r, 1000));
        if (location.pathname + location.search !== here) return;
        const v = L.mainVideo();
        if (!v || v.currentTime < .5) continue;
        if (v.mediaKeys) return;                             // 有 DRM：不碰
        const T = await L.truth();
        if (!T) continue;
        const st = load(), was = given.length ? await check(given, T) : '';
        if (was === 'ok') { delete st.bad; delete st.at; save(st); return; }
        if (was === 'wrong') { st.bad = (st.bad || 0) + 1; st.at = Date.now(); delete st.rules; }   // 記時間：30 天後可以重新學
        const k = await L.learn();
        if (k.rules && k.rules.length && !(st.bad >= 2)) st.rules = k.rules;
        save(st);
        if (was === '?') return;                             // 沒辦法核對：原本的清單留著
        // 這一部：用剛學到的規則拿全部畫質；拿到的要包含正在播的那個，不然就只給正在播的
        let now = k.rules && k.rules.length ? (await L.run(k.rules.map(r => ({ ...r, not: -1 })))).list : [];
        if (!now.length || await check(now, T) !== 'ok') {
          const m = await get(T.url, { range: 400000 });
          now = [{ url: T.url, height: T.h, hls: !!m && /^\s*#EXTM3U/.test(m.text), master: m && L.isMaster(m.text) ? m.text : '' }];
        }
        now.forEach(x => { if (!x.height && now.length === 1) x.height = T.h; });
        fixed = toList(now);
        if (onSeen) onSeen(was === 'wrong');
        return;
      }
    }
    return {
      page: () => page.test(location.pathname),
      // 上次在這個網站找不到 → 這次從一開始就看網頁收到什麼資料
      early() { if (load().on) start(); },
      // show：現在沒東西可以給、連播放器都還沒出現（例如影片下架的網頁）→ 先不放按鈕，播了找到再叫它
      async help(src, show) {
        const st = load();
        if (src.list.some(x => x.url && x.kind !== 'page')) { if (st.on) { delete st.on; save(st); } return src; }
        if (!st.on) { st.on = 1; save(st); }
        start();
        const rules = st.rules && !(st.bad >= 2) && !L.mainVideo() ? st.rules : null;
        // 最多等 12 秒，不讓「⬇ 下載」一直不出來
        const given = rules ? await Promise.race([L.run(rules).then(x => x.list, () => []), new Promise(f => setTimeout(() => f([]), 12000))]) : [];
        follow(given).catch(e => console.warn('[Video Helper]', 'selfLearn', e));
        const list = toList(given);
        if (!list.length && !src.list.length && !document.querySelector('video')) {
          onSeen = () => { onSeen = null; if (fixed && fixed.length) show({ title: src.title, learned: true, list: fixed }); };
          return src;
        }
        return {
          title: src.title, learned: true,
          list: list.length ? list : [{ label: '交給電腦版找畫質', height: 0, kind: 'page', url: '', wait: true }],
          refresh: async () => fixed || (!list.length && src.refresh ? src.refresh() : null),
          onSeen: f => { onSeen = f; if (src.onSeen) src.onSeen(f); },
        };
      },
    };
  })();

  /* ---------- 下載模組用到的工具 ---------- */

  function safeName(s) { return s.replace(/[\\/:*?"<>|]/g, '_').trim().slice(0, 100) || 'video'; }
  function absUrl(u, base) { return new URL(u, base).href; }

  // 讀「畫質總表」（測試：.github/hls_test.js＋.github/hls/cases.json）
  //   ・BANDWIDTH 只認真的 BANDWIDTH（不是 AVERAGE-BANDWIDTH）
  //   ・只有聲音的項目（沒解析度）有影像畫質時就不列；同一個畫質留頻寬最高的
  //   ・聲音另外放（EXT-X-MEDIA TYPE=AUDIO 帶 URI）→ audio 記下聲音清單網址（瀏覽器下載會沒聲音，要交給電腦版）
  //   ・一行網址壞掉只跳過那一行；最多看 200 個畫質
  function parseMaster(text, base) {
    const lines = text.split(/\r?\n/).map(l => l.trim());
    const attr = (l, k) => { const m = l.match(new RegExp('(?:^|[:,])\\s*' + k + '\\s*=\\s*("[^"]*"|[^,]*)')); return m ? m[1].trim().replace(/^"|"$/g, '') : null; };
    const audio = {};
    for (const l of lines) {
      if (!l.startsWith('#EXT-X-MEDIA:') || attr(l, 'TYPE') !== 'AUDIO' || !attr(l, 'URI')) continue;
      const g = attr(l, 'GROUP-ID');
      try { if (g && !(g in audio)) audio[g] = absUrl(attr(l, 'URI'), base); } catch (e) {}
    }
    const out = [];
    for (let i = 0; i < lines.length && out.length < 200; i++) {
      if (!lines[i].startsWith('#EXT-X-STREAM-INF')) continue;
      const res = lines[i].match(/RESOLUTION=\d+x(\d+)/);
      const bw = +(attr(lines[i], 'BANDWIDTH') || 0) || 0;
      const name = (attr(lines[i], 'NAME') || '').match(/^(\d+)p?$/);
      let j = i + 1;
      while (j < lines.length && (!lines[j] || lines[j].startsWith('#'))) {
        if (lines[j].startsWith('#EXT-X-STREAM-INF')) break;       // 這一項沒有網址
        j++;
      }
      if (j >= lines.length || lines[j].startsWith('#')) continue;
      let url;
      try { url = absUrl(lines[j], base); } catch (e) { continue; }
      const v = { url, height: res ? +res[1] : (name ? +name[1] : 0), bw };
      const g = attr(lines[i], 'AUDIO');
      if (g && audio[g]) v.audio = audio[g];
      out.push(v);
    }
    const video = out.some(v => v.height) ? out.filter(v => v.height) : out;
    const best = new Map();
    for (const v of video) if (!best.has(v.height) || v.bw > best.get(v.height).bw) best.set(v.height, v);
    return [...best.values()];
  }

  // 讀「片段清單」
  function parseMedia(text, base) {
    const segs = [];
    let dur = 0, init = null, encrypted = false, byterange = false, ended = false;
    for (const raw of text.split(/\r?\n/)) {
      const l = raw.trim();
      if (l.startsWith('#EXTINF:')) dur += parseFloat(l.slice(8)) || 0;
      else if (l.startsWith('#EXT-X-BYTERANGE')) byterange = true;      // 同一個檔切很多段：瀏覽器這邊不支援
      else if (l.startsWith('#EXT-X-MAP')) {
        const m = l.match(/URI="([^"]+)"/);
        if (m) init = absUrl(m[1], base);
        if (/BYTERANGE=/.test(l)) byterange = true;
      }
      else if (l.startsWith('#EXT-X-KEY') && !/METHOD=NONE/.test(l)) encrypted = true;
      else if (l.startsWith('#EXT-X-ENDLIST')) ended = true;           // 沒有這行＝直播或清單還沒完整
      else if (l && !l.startsWith('#')) segs.push(absUrl(l, base));
    }
    return { segs, dur, init, encrypted, byterange, ended };
  }

  // 畫質總表 → 最高畫質的片段清單（最多往下 3 層，避免總表指來指去無限繞）
  async function resolveMedia(url, bw = 0, depth = 0, audio = null) {
    if (depth > 3) throw new Error('畫質總表一層包一層太多，請改用「送到電腦版」');
    const text = await getData(url, 'text');
    if (text.includes('#EXT-X-STREAM-INF')) {
      const v = parseMaster(text, url).sort((a, b) => b.height - a.height)[0];
      if (!v) throw new Error('畫質總表是空的，找不到可以下載的畫質');
      return resolveMedia(v.url, v.bw || bw, depth + 1, v.audio || audio);
    }
    return Object.assign(parseMedia(text, url), { bw, audio });
  }

  async function estimateSize(s) {
    if (s.kind === 'page') return { bytes: 0, exact: false };
    if (s.kind === 'mp4') return { bytes: await getSize(s.url), exact: true };
    try {
      s.media = await resolveMedia(s.url, s.bw || 0);
      const bps = s.media.bw || bitrateFor(s.height) * 1e6;
      return { bytes: bps * s.media.dur / 8, exact: false };
    } catch (e) {
      return { bytes: 0, exact: false };
    }
  }

  // 用 mux.js 把 .ts 片段轉成 .mp4（失敗就回傳 null，改存 .ts）
  /* 把「分段式 MP4」（mux.js 轉出來的、或網站本身給的 fMP4 切片）整理成「一般的 MP4」
   *
   * 分段式 MP4：檔頭幾乎是空的，影像聲音一段一段放，每段自己帶小目錄（moof）。
   *   有些播放器（例如 Windows 媒體播放器）對這種檔案很挑：長度顯示 00:00:00、不能拖、甚至打不開。
   * 一般的 MP4：檔頭（moov）有完整的目錄：每一格畫面多大、多長、哪些是關鍵畫面、放在檔案哪裡。
   *   這就是 ffmpeg 平常輸出的格式，所有播放器都能開。
   *
   * 做法：讀每一段的小目錄 → 合成一份完整目錄 → 輸出 [檔頭, 目錄, 資料區標頭, 各段資料]。
   *   影片資料本身只是「指過去」，不會再複製一份，所以大檔也不會多吃一倍記憶體。
   */
  function defragmentMp4(parts) {
    const u32 = (b, i) => ((b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3]) >>> 0;
    const s32 = (b, i) => (b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3];
    const u64 = (b, i) => u32(b, i) * 4294967296 + u32(b, i + 4);
    const typeAt = (b, i) => String.fromCharCode(b[i + 4], b[i + 5], b[i + 6], b[i + 7]);
    function list(b, start, end) {
      const out = [];
      for (let i = start; i + 8 <= end;) {
        let size = u32(b, i), hdr = 8;
        if (size === 1) { size = u64(b, i + 8); hdr = 16; } else if (size === 0) size = end - i;
        if (size < hdr || i + size > end) break;
        out.push({ t: typeAt(b, i), s: i, e: i + size, c: i + hdr });
        i += size;
      }
      return out;
    }
    const child = (b, box, t) => list(b, box.c, box.e).find(x => x.t === t) || null;
    const raw = (b, box) => b.subarray(box.s, box.e);

    // ---- 讀檔頭（init）：每條軌道的基本資料 ----
    const init = parts[0];
    const moov = list(init, 0, init.length).find(x => x.t === 'moov');
    if (!moov) throw new Error('找不到 moov');
    const mvhd = child(init, moov, 'mvhd');
    const movieTs = u32(init, mvhd.c + (init[mvhd.c] === 1 ? 20 : 12));
    const tracks = new Map();
    for (const trak of list(init, moov.c, moov.e).filter(x => x.t === 'trak')) {
      const tkhd = child(init, trak, 'tkhd'), mdia = child(init, trak, 'mdia');
      const mdhd = child(init, mdia, 'mdhd'), hdlr = child(init, mdia, 'hdlr'), minf = child(init, mdia, 'minf');
      const stbl = child(init, minf, 'stbl');
      const id = u32(init, tkhd.c + (init[tkhd.c] === 1 ? 20 : 12));
      // 原本的「影音對齊」設定（edit list）：例如「影像晚 66 毫秒開始」，要原樣帶過去
      let edits = null;
      const edts = child(init, trak, 'edts'), elst = edts && child(init, edts, 'elst');
      if (elst) {
        const v1 = init[elst.c] === 1, n = u32(init, elst.c + 4);
        edits = [];
        for (let k = 0, q = elst.c + 8; k < n; k++) {
          const dur = v1 ? u64(init, q) : u32(init, q);
          const mt = v1 ? (s32(init, q + 8) * 4294967296 + u32(init, q + 12)) : s32(init, q + 4);
          q += v1 ? 16 : 8;
          edits.push({ dur, mt, rate: init.subarray(q, q + 4) });
          q += 4;
        }
      }
      tracks.set(id, {
        edits,
        id, tkhd: raw(init, tkhd), mdhd: raw(init, mdhd), hdlr: raw(init, hdlr),
        mhd: raw(init, child(init, minf, 'vmhd') || child(init, minf, 'smhd') || child(init, minf, 'nmhd')),
        dinf: child(init, minf, 'dinf') ? raw(init, child(init, minf, 'dinf')) : null,
        stsd: raw(init, child(init, stbl, 'stsd')),
        ts: u32(init, mdhd.c + (init[mdhd.c] === 1 ? 20 : 12)),
        video: typeAt(init, hdlr.c + 4) === 'vide',
        def: { dur: 0, size: 0, flags: 0 },
        sizes: [], durs: [], ctos: [], sync: [], chunks: [], firstDts: null,
      });
    }
    const mvex = child(init, moov, 'mvex');
    if (mvex) for (const trex of list(init, mvex.c, mvex.e).filter(x => x.t === 'trex')) {
      const tr = tracks.get(u32(init, trex.c + 4));
      if (tr) tr.def = { dur: u32(init, trex.c + 12), size: u32(init, trex.c + 16), flags: u32(init, trex.c + 20) };
    }

    // ---- 讀每一段的小目錄（moof）----
    const chunks = [];                                   // 依出現順序：{ track, data }
    for (let pi = 1; pi < parts.length; pi++) {
      const b = parts[pi];
      for (const moof of list(b, 0, b.length).filter(x => x.t === 'moof')) {
        let prevEnd = moof.s;
        for (const traf of list(b, moof.c, moof.e).filter(x => x.t === 'traf')) {
          const tfhd = child(b, traf, 'tfhd');
          const fl = u32(b, tfhd.c) & 0xffffff;
          const tr = tracks.get(u32(b, tfhd.c + 4));
          if (!tr) continue;
          let q = tfhd.c + 8;
          let base = (fl & 0x20000) ? moof.s : prevEnd;
          if (fl & 0x1) { base = u64(b, q); q += 8; }
          if (fl & 0x2) q += 4;
          let dDur = tr.def.dur, dSize = tr.def.size, dFlags = tr.def.flags;
          if (fl & 0x8) { dDur = u32(b, q); q += 4; }
          if (fl & 0x10) { dSize = u32(b, q); q += 4; }
          if (fl & 0x20) { dFlags = u32(b, q); q += 4; }
          const tfdt = child(b, traf, 'tfdt');
          if (tfdt && tr.firstDts === null) tr.firstDts = b[tfdt.c] === 1 ? u64(b, tfdt.c + 4) : u32(b, tfdt.c + 4);
          for (const trun of list(b, traf.c, traf.e).filter(x => x.t === 'trun')) {
            const v1 = b[trun.c] === 1, tf = u32(b, trun.c) & 0xffffff, n = u32(b, trun.c + 4);
            let r = trun.c + 8, ptr = base;
            if (tf & 0x1) { ptr = base + s32(b, r); r += 4; }
            let firstFlags = null;
            if (tf & 0x4) { firstFlags = u32(b, r); r += 4; }
            const start = ptr;
            for (let k = 0; k < n; k++) {
              const d = (tf & 0x100) ? u32(b, r) : dDur; if (tf & 0x100) r += 4;
              const sz = (tf & 0x200) ? u32(b, r) : dSize; if (tf & 0x200) r += 4;
              let sf = (tf & 0x400) ? u32(b, r) : dFlags; if (tf & 0x400) r += 4;
              if (k === 0 && firstFlags !== null) sf = firstFlags;
              const cto = (tf & 0x800) ? (v1 ? s32(b, r) : u32(b, r)) : 0; if (tf & 0x800) r += 4;
              tr.durs.push(d); tr.sizes.push(sz); tr.ctos.push(cto); tr.sync.push(!(sf & 0x10000));
              ptr += sz;
            }
            if (ptr > b.length) throw new Error('片段資料不完整');
            if (n) { const c = { track: tr, data: b.subarray(start, ptr), count: n }; tr.chunks.push(c); chunks.push(c); }
            prevEnd = ptr;
          }
        }
      }
    }
    if (!chunks.length) throw new Error('沒有影片資料');

    // ---- 寫出一般的 MP4 ----
    const enc = s => [...s].map(c => c.charCodeAt(0));
    const cat = arrs => { const n = arrs.reduce((a, x) => a + x.length, 0); const o = new Uint8Array(n); let i = 0; for (const x of arrs) { o.set(x, i); i += x.length; } return o; };
    const be32 = v => [(v >>> 24) & 255, (v >>> 16) & 255, (v >>> 8) & 255, v & 255];
    const be64 = v => [...be32(Math.floor(v / 4294967296)), ...be32(v >>> 0)];
    const box = (t, ...kids) => { const body = cat(kids.map(k => k instanceof Uint8Array ? k : new Uint8Array(k))); return cat([new Uint8Array([...be32(body.length + 8), ...enc(t)]), body]); };
    const full = (t, v, f, ...kids) => box(t, [v, (f >>> 16) & 255, (f >>> 8) & 255, f & 255], ...kids);
    const rle = arr => { const out = []; for (const x of arr) { const l = out[out.length - 1]; if (l && l[1] === x) l[0]++; else out.push([1, x]); } return out; };
    const setDur = (src, off32, off64, value) => {            // 複製一個 box 並改掉它的長度欄位
      const b = src.slice(); const v1 = b[8] === 1;
      b.fill(0, 12, v1 ? 28 : 20);                            // 建立／修改時間歸零（mux.js 寫的是 1904 年）
      if (v1) b.set(be64(value), off64); else b.set(be32(Math.min(value, 0xffffffff)), off32);
      return b;
    };

    const mdatPayload = chunks.reduce((a, c) => a + c.data.length, 0);
    const big = mdatPayload > 0xfff00000;                     // 超過 4 GB：用 64 位元的位置
    let movieDur = 0;
    const buildMoov = offsets => {
      const traks = [];
      for (const tr of tracks.values()) {
        if (!tr.sizes.length) continue;
        const mediaDur = tr.durs.reduce((a, x) => a + x, 0);
        const lead = tr.firstDts ? Math.round(tr.firstDts * movieTs / tr.ts) : 0;   // 這條軌道晚開始的時間
        // 影音對齊：原本有 edit list 就沿用（重新算長度），沒有的話用「晚開始的時間」補一段空白
        let edits = null;
        if (tr.edits && tr.edits.length) {
          edits = tr.edits.map(x => ({ ...x }));
          for (const x of edits) {
            if (x.mt >= 0 && x.dur === 0) x.dur = Math.max(0, Math.round((mediaDur - x.mt) * movieTs / tr.ts));
          }
        } else if (lead > 0) {
          edits = [{ dur: lead, mt: -1, rate: new Uint8Array([0, 1, 0, 0]) },
                   { dur: Math.round(mediaDur * movieTs / tr.ts), mt: 0, rate: new Uint8Array([0, 1, 0, 0]) }];
        }
        const trackDur = edits ? edits.reduce((a, x) => a + x.dur, 0) : Math.round(mediaDur * movieTs / tr.ts);
        movieDur = Math.max(movieDur, trackDur);
        const stbl = [tr.stsd];
        const stts = rle(tr.durs);                                                    // 每格畫面的長度（連續相同的合併）
        stbl.push(full('stts', 0, 0, [...be32(stts.length), ...stts.flatMap(([n, d]) => [...be32(n), ...be32(d)])]));
        if (tr.ctos.some(x => x !== 0)) {
          const ct = rle(tr.ctos), neg = tr.ctos.some(x => x < 0);
          stbl.push(full('ctts', neg ? 1 : 0, 0, [...be32(ct.length), ...ct.flatMap(([n, o]) => [...be32(n), ...be32(o >>> 0)])]));
        }
        if (tr.video && tr.sync.some(x => !x)) {
          const idx = []; tr.sync.forEach((x, i) => { if (x) idx.push(i + 1); });
          stbl.push(full('stss', 0, 0, [...be32(idx.length), ...idx.flatMap(be32)]));
        }
        const sc = []; tr.chunks.forEach((c, i) => { const l = sc[sc.length - 1]; if (!l || l[1] !== c.count) sc.push([i + 1, c.count]); });
        stbl.push(full('stsc', 0, 0, [...be32(sc.length), ...sc.flatMap(([f, n]) => [...be32(f), ...be32(n), ...be32(1)])]));
        stbl.push(full('stsz', 0, 0, [...be32(0), ...be32(tr.sizes.length), ...tr.sizes.flatMap(be32)]));
        const offs = tr.chunks.map(c => offsets.get(c));
        stbl.push(big ? full('co64', 0, 0, [...be32(offs.length), ...offs.flatMap(be64)])
                      : full('stco', 0, 0, [...be32(offs.length), ...offs.flatMap(be32)]));
        const minf = box('minf', tr.mhd, ...(tr.dinf ? [tr.dinf] : []), box('stbl', ...stbl));
        const mdia = box('mdia', setDur(tr.mdhd, 24, 32, mediaDur), tr.hdlr, minf);
        const parts2 = [setDur(tr.tkhd, 28, 36, trackDur)];
        if (edits) {
          parts2.push(box('edts', full('elst', 0, 0, [...be32(edits.length),
            ...edits.flatMap(x => [...be32(Math.min(x.dur, 0xffffffff)), ...be32(x.mt >>> 0), ...x.rate])])));
        }
        traks.push(box('trak', ...parts2, mdia));
      }
      const mv = init.subarray(mvhd.s, mvhd.e);
      return box('moov', setDur(mv, 24, 32, movieDur), ...traks);
    };

    const ftyp = box('ftyp', enc('isom'), be32(512), enc('isom'), enc('iso2'), enc('avc1'), enc('mp41'));
    // 先用假的位置算出目錄多大，再填真正的位置（目錄放在資料前面，播放器一打開就讀得到）
    const fake = new Map(chunks.map(c => [c, 0]));
    const moovSize = buildMoov(fake).length;
    const mdatHdr = big ? new Uint8Array([...be32(1), ...enc('mdat'), ...be64(mdatPayload + 16)])
                        : new Uint8Array([...be32(mdatPayload + 8), ...enc('mdat')]);
    let pos = ftyp.length + moovSize + mdatHdr.length;
    const real = new Map();
    for (const c of chunks) { real.set(c, pos); pos += c.data.length; }
    const moovOut = buildMoov(real);
    if (moovOut.length !== moovSize) throw new Error('目錄大小不一致');
    return [ftyp, moovOut, mdatHdr, ...chunks.map(c => c.data)];
  }

  function tsToMp4(parts) {
    const mux = typeof muxjs !== 'undefined' ? muxjs : (window.muxjs || PW.muxjs);
    if (!mux) return null;
    try {
      const out = [];
      let gotInit = false;
      const tm = new mux.mp4.Transmuxer();
      tm.on('data', seg => {
        if (!gotInit) { out.push(new Uint8Array(seg.initSegment)); gotInit = true; }
        out.push(new Uint8Array(seg.data));
      });
      for (const p of parts) { tm.push(p); tm.flush(); }
      return gotInit ? out : null;
    } catch (e) {
      return null;
    }
  }

  // 整理成一般的 MP4；萬一失敗，就存原本的分段式 MP4（VLC 一定能播）
  function toNormalMp4(parts) {
    try { return defragmentMp4(parts); }
    catch (e) { console.warn('[Video Helper] 整理 MP4 失敗，改存分段式', e); return parts; }
  }

  function saveBlob(parts, type, fileName) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(parts, { type }));
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }

  // 這一段真的是影片嗎？網站有時用「狀態 200」回一個錯誤網頁，接進去影片就壞了（v3.30.0）
  function badSegment(b) {
    if (!b.length) return true;
    let i = 0;
    while (i < b.length && i < 64 && (b[i] === 32 || b[i] === 9 || b[i] === 10 || b[i] === 13 || b[i] === 0xEF || b[i] === 0xBB || b[i] === 0xBF)) i++;
    return b[i] === 60 || b[i] === 123;      // 「<」網頁、「{」JSON；影片片段不會這樣開頭
  }

  // 切片下載：同時抓 6 段，失敗重試 5 次（等 1、2、4、8 秒）
  // v3.30.0：有一段救不回來就全部停（以前其他線會繼續抓）；抓好的留在 s._got，同一頁再按一次從缺的那幾段接著抓
  async function downloadHls(s, baseName, onProgress, onStage, anyway) {
    const media = s.media || await resolveMedia(s.url, s.bw || 0);
    if (media.encrypted) throw new Error('這部影片有加密，瀏覽器這邊不能下載，請用「送到電腦版」');
    // 這兩種瀏覽器這邊做不好（會沒聲音／重複抓同一個大檔），交給電腦版的 yt-dlp
    if (media.audio || s.audio) throw new Error('這部影片的聲音另外放，瀏覽器下載會沒有聲音，請用「送到電腦版」');
    if (media.byterange) throw new Error('這部影片的片段格式瀏覽器不支援，請用「送到電腦版」');
    if (!media.segs.length) throw new Error('找不到影片片段');
    // 清單沒結束就下載，拿到的可能只是前面一小段 → 先問（按「仍要下載」才會帶 anyway 進來）
    if (!media.ended && !anyway) throw Object.assign(new Error('這可能是直播，或清單還沒完整'), { noEnd: true });

    const total = media.segs.length;
    // 每一段用網址（不含 ? 後面的時效參數）認：重新拿過網址也接得起來，換了影片就不會接錯
    const key = u => u.split(/[?#]/)[0];
    const names = media.segs.map(key), same = new Set(names).size === total;
    const kept = same && s._got && s._got.total === total ? s._got.parts : new Map();
    s._got = { total, parts: kept };
    const parts = names.map(k => kept.get(k));
    const todo = parts.map((p, i) => i).filter(i => !parts[i]);
    let done = total - todo.length, stopped = null;
    if (done) onProgress(done, total);

    async function fetchSeg(i) {
      for (let t = 0; ; t++) {
        try {
          const b = new Uint8Array(await getData(media.segs[i], 'arraybuffer'));
          if (badSegment(b)) throw new Error('不是影片');
          return b;
        } catch (e) {
          if (stopped) return null;
          if (t >= 4) throw new Error(`第 ${i + 1} 段下載失敗（${e.message}）`);
          await new Promise(r => setTimeout(r, 1000 * 2 ** t));
          if (stopped) return null;
        }
      }
    }
    async function worker() {
      while (!stopped && todo.length) {
        const i = todo.shift();
        try {
          const b = await fetchSeg(i);
          if (!b) return;
          parts[i] = b;
          if (same) kept.set(names[i], b);
          if (!stopped) onProgress(++done, total);
        } catch (e) { stopped = stopped || e; }
      }
    }
    await Promise.all(Array.from({ length: 6 }, worker));
    if (stopped) {
      s.media = null;                         // 片段網址可能過期了：下次重新讀清單
      const have = parts.filter(Boolean).length;
      throw new Error(stopped.message + (same && have ? `\n已經抓好 ${have}/${total} 段：再按一次「⬇ 下載」選同一個畫質，會接著抓。還是不行就重新整理網頁，或改用「🖥 送到電腦版」` : ''));
    }
    s._got = null;

    // 片段本身就是 MP4 格式 → 直接接起來
    if (media.init) {
      parts.unshift(new Uint8Array(await getData(media.init, 'arraybuffer')));
      saveBlob(toNormalMp4(parts), 'video/mp4', baseName + '.mp4');
      return baseName + '.mp4';
    }

    // .ts 片段 → 轉成 MP4
    onStage('轉換成 MP4 中…');
    await new Promise(r => setTimeout(r, 50));
    const mp4 = tsToMp4(parts);
    if (mp4) {
      saveBlob(toNormalMp4(mp4), 'video/mp4', baseName + '.mp4');
      return baseName + '.mp4';
    }
    saveBlob(parts, 'video/mp2t', baseName + '.ts');
    return baseName + '.ts（轉 MP4 失敗，請用 VLC 播放）';
  }

  /* ---------- 電腦版連動：把影片送進電腦版的下載佇列 ----------
   * 電腦版只聽 127.0.0.1；第一次要輸入電腦版顯示的 6 位數配對碼，之後用配對拿到的密碼。
   * 用暴力猴的 GM_xmlhttpRequest 送（一般網頁的 fetch 送不過去，電腦版也會拒絕一般網頁）。
   */
  const BRIDGE_PORTS = [47321, 47322, 47323, 47324, 47325];

  function bridgeReq(method, port, path, body, token) {
    return new Promise(resolve => {
      // 一次寫好整個物件（不要 headers[x] = 密碼：網站可以在原型上埋 setter 攔截）
      // X-VH：自訂標頭，一般網頁要送這個會被瀏覽器先問過電腦版（而電腦版不答應）
      const headers = body
        ? (token ? { 'X-VH': '1', 'Content-Type': 'application/json', 'X-VH-Token': token } : { 'X-VH': '1', 'Content-Type': 'application/json' })
        : (token ? { 'X-VH': '1', 'X-VH-Token': token } : { 'X-VH': '1' });
      gmXhr({
        method, url: `http://127.0.0.1:${port}${path}`, headers, timeout: 3000,
        data: body ? SAFE.stringify(body) : undefined,
        onload: r => { let d = {}; try { d = SAFE.parse(r.responseText || '{}'); } catch (e) {} resolve({ status: r.status, data: d }); },
        onerror: () => resolve({ status: 0, data: {} }),
        ontimeout: () => resolve({ status: 0, data: {} }),
      });
    });
  }

  /* 能力協商：電腦版在 /ping 回答「我是哪一版、會做哪些事（features）、收哪些網站（sites）」
   * 腳本會自動更新、電腦版要自己下載 → 兩邊版本常常不同。電腦版太舊時直接說清楚，不要丟看不懂的錯誤 */
  const DESKTOP_DL = 'https://github.com/dadanny1122/video-helper/releases/latest';
  let desktopCaps = null;
  const verLt = (a, b) => {
    const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number);
    for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0);
    return false;
  };
  // 1.23.0 以前的電腦版不會回 features／sites → 照版本推算
  const LEGACY_FEATURES = { enqueue: '1.0.0', status: '1.0.0', media: '1.10.0', classify: '1.13.0' };   // S3 測試對照過歷史版本
  const LEGACY_SITES = { 'tube8.com': '1.17.0', 'youjizz.com': '1.17.0', 'spankbang.com': '1.17.0' };
  function desktopLacks(feature, host) {
    const c = desktopCaps;
    if (!c) return '';
    const old = `電腦版 v${c.version || '?'} 太舊，`;
    const fix = `\n請到這裡下載最新的 VideoHelper.exe：${DESKTOP_DL}`;
    if (c.api > BRIDGE_API) return `腳本比電腦版舊，請在暴力猴按「檢查更新」`;
    // 沒有 features 的舊電腦版：表上沒有的功能（例如 node）一律當作沒有
    if (feature && (c.features ? !c.features.includes(feature)
                              : !LEGACY_FEATURES[feature] || verLt(c.version, LEGACY_FEATURES[feature])))
      return old + '還不支援這個功能。' + fix;
    if (host) {
      const ok = c.sites ? c.sites.some(d => host === d || host.endsWith('.' + d))
        : !Object.keys(LEGACY_SITES).some(d => (host === d || host.endsWith('.' + d)) && verLt(c.version, LEGACY_SITES[d]));
      if (!ok) return old + '還不能下載這個網站。' + fix;
    }
    return '';
  }
  const BRIDGE_API = 1;

  async function findBridge() {
    const last = store.get('bridgePort', 0);
    for (const port of [last, ...BRIDGE_PORTS.filter(p => p !== last)].filter(Boolean)) {
      const r = await bridgeReq('GET', port, '/ping');
      if (r.status === 200 && r.data.app === 'VideoHelper') {
        store.set('bridgePort', port);
        const d = r.data;
        desktopCaps = { version: String(d.version || ''), api: Number(d.api) || 0,
          features: Array.isArray(d.features) ? d.features.map(String) : null,
          sites: Array.isArray(d.sites) ? d.sites.map(String) : null };
        return port;
      }
    }
    return 0;
  }

  // 送一個請求給電腦版；還沒配對（401）就請使用者輸入配對碼，配好再送一次
  async function bridgeCall(port, path, body) {
    let r = await bridgeReq('POST', port, path, body, store.get('bridgeToken', ''));
    if (r.status === 401) {
      const code = SAFE.prompt(T('第一次使用，請輸入電腦版顯示的 6 位數配對碼：\n（電腦版 →「③ 設定」→「🔗 配對瀏覽器…」）'));
      if (!code) throw new Error('已取消配對');
      const p = await bridgeReq('POST', port, '/pair', { code: SAFE.digits(code) });
      if (p.status !== 200 || !p.data.token) throw new Error(p.data.error || '配對失敗');
      store.set('bridgeToken', p.data.token);
      r = await bridgeReq('POST', port, path, body, p.data.token);
    }
    return r;
  }

  // 判斷網域是不是廣告（電腦版先查免費的公開廣告清單，有設定金鑰才再問 AI）
  // 只送網域名稱和網站名稱。hosts：每個網域實際連到的完整網址。回傳 {網域: {label, reason, block}}
  async function askAi(domains, hosts) {
    const port = await findBridge();
    if (!port) throw new Error('要先打開電腦版（廣告清單在電腦版裡）');
    const lack = desktopLacks('classify');
    if (lack) throw new Error(lack);
    const r = await bridgeCall(port, '/classify', { site: site ? site.name : HOST, domains, hosts });
    if (r.status !== 200) throw new Error(r.data.error || `電腦版回應錯誤（${r.status}）`);
    return r.data.results || {};
  }

  // 回傳一個 ticket（之後拿來查進度），失敗就丟出錯誤訊息
  // s：畫質清單裡的一項（有影片真正的位址）。一起送過去，電腦版就不用自己再開一次網頁
  //    （有些網站會擋不是瀏覽器的程式開網頁，例如 Pornhub 回 410）
  async function sendToDesktop(s, title) {
    const url = location.href.split('#')[0];
    const height = s.height || null;                 // 0（交給電腦版找畫質）→ 用電腦版的預設畫質
    const port = await findBridge();
    if (!port) {
      try { gmClip(url); } catch (e) {}
      throw new Error('找不到電腦版。請先打開 Video Helper 電腦版，並在「③ 設定」按「🔗 配對瀏覽器…」。\n（網址已經幫你複製，切到電腦版也會自動偵測）');
    }
    const lack = desktopLacks(s.url ? 'media' : 'enqueue', location.hostname.toLowerCase());
    if (lack) throw new Error(lack);
    const media = s.url ? new URL(s.url, location.href).href : '';
    const r = await bridgeCall(port, '/enqueue',
      { url, height, media, kind: s.kind, title: String(title || '').slice(0, 300) });
    if (r.status !== 200) throw new Error(r.data.error || `電腦版回應錯誤（${r.status}）`);
    return { port, ticket: r.data.ticket };
  }

  // v3.25.0「⭐ 稍後下載」：只送網頁網址和標題給電腦版的稍後清單（不送影片位址：它過一陣子就失效）
  async function sendLater(title) {
    const url = location.href.split('#')[0];
    const port = await findBridge();
    if (!port) throw new Error('找不到電腦版。請先打開 Video Helper 電腦版，並配對瀏覽器。');
    const lack = desktopLacks('later', location.hostname.toLowerCase());
    if (lack) throw new Error(lack);
    const r = await bridgeCall(port, '/later', { url, title: String(title || '').slice(0, 200) });
    if (r.status !== 200) throw new Error(r.data.error || `電腦版回應錯誤（${r.status}）`);
    return !!r.data.added;
  }

  // 電腦版「稍後清單」用瀏覽器打開擋程式的網站（Pornhub）時，網址後面會加 #vh-later → 自動送最高畫質到電腦版
  async function laterAutoSend(src, el) {
    if (location.hash !== '#vh-later') return;
    try { history.replaceState(null, '', location.href.split('#')[0]); } catch (e) {}
    const pick = src.list.filter(s => s.url && s.kind !== 'page').sort((a, b) => (b.height || 0) - (a.height || 0))[0] || src.list[0];
    if (!pick) return;
    el.style.display = 'block';
    el.textContent = '⭐ 從稍後清單送到電腦版中…';
    try {
      const { port, ticket } = await sendToDesktop(pick, src.title);
      watchDesktop(el, port, ticket);
    } catch (err) {
      el.textContent = '⭐ ' + err.message;
    }
  }

  // V3.1「交給節點」：把網頁網址＋影片真正的位址交給電腦版（Master），由節點在沙箱裡下載
  // （網站擋程式開網頁時也能用，例如 Pornhub 回 410；電腦版會把所有參數重新檢查一次）
  async function sendToNode(s, title) {
    const url = location.href.split('#')[0];
    const port = await findBridge();
    if (!port) throw new Error('找不到電腦版。請先打開 Video Helper 電腦版（要當 Master 的那台），並配對瀏覽器。');
    const lack = desktopLacks('node', location.hostname.toLowerCase());
    if (lack) throw new Error(lack);
    const media = new URL(s.url, location.href).href;
    if (!media.startsWith('https://')) throw new Error('這個畫質的影片位址不是 https，節點不收');
    const r = await bridgeCall(port, '/node', { url, media, title: String(title || '').slice(0, 200) });
    if (r.status !== 200) throw new Error(r.data.error || `電腦版回應錯誤（${r.status}）`);
    return r.data.task_id;
  }

  // 每 2 秒問一次進度，顯示在 el 裡，直到結束
  function watchDesktop(el, port, ticket) {
    const icon = { '讀取中': '🔎 讀取中', '等待中': '⏳ 排隊中', '下載中': '⬇ 下載中', '完成': '✅ 完成', '失敗': '❌ 失敗', '取消': '■ 已取消',
      '暫停': '⏸ 已暫停', '等重試': '🔁 等一下自動重試', '需要處理': '✋ 需要處理' };
    let misses = 0;
    const tick = async () => {
      const r = await bridgeReq('GET', port, `/status?ticket=${ticket}`, null, store.get('bridgeToken', ''));
      if (r.status !== 200) {
        // 剛送出時電腦版可能還沒記好，或電腦版正忙；多等幾次再下結論
        if (++misses <= 5) { el.textContent = '🖥 電腦版：已送出，等電腦版回應…'; setTimeout(tick, 2000); return; }
        el.textContent = r.status === 0 ? '🖥 電腦版：連不上了（可能已關閉）'
          : r.status === 401 ? '🖥 電腦版：需要重新配對'
          : '🖥 電腦版：已送出，請到電腦版「① 下載影片」看進度';
        return;
      }
      misses = 0;
      const d = r.data;
      const prog = d.status === '下載中' ? ` ${d.progress || 0}%` : '';
      el.textContent = `🖥 電腦版：${icon[d.status] || d.status}${prog}` + (d.error ? `（${d.error}）` : '');
      // 「需要處理」也是結束：電腦版在等使用者，不會自己往下走（以前會一直問到關網頁）；暫停中就問慢一點
      if (!['完成', '失敗', '取消', '需要處理'].includes(d.status)) setTimeout(tick, d.status === '暫停' ? 10000 : 2000);
    };
    tick();
  }

  function buildDownloadUI(src) {
    for (const item of src.list) {          // 記下正片網址，自動略過廣告時不能跳它
      try {
        const u = new URL(item.url, location.href);
        if (/^https?:$/.test(u.protocol) && u.pathname.length > 1) shared.mainPaths.add(u.pathname);
      } catch (e) {}
    }
    const wrap = document.createElement('div');
    wrap.className = 'vh-ui'; vhWatch(wrap);
    document.body.appendChild(wrap);

    const btn = document.createElement('div');
    btn.textContent = '⬇ 下載';
    btn.style.cssText = `position:fixed;bottom:20px;right:20px;z-index:2147483647;background:linear-gradient(135deg,${VH_ACCENT[0]},${VH_ACCENT[1]});color:#fff;` +
      'padding:11px 20px;border-radius:999px;letter-spacing:.3px;font:bold 15px Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;cursor:pointer;box-shadow:0 10px 30px rgba(139,124,255,.45),0 0 0 1px rgba(255,255,255,.2) inset;';
    const panel = document.createElement('div');
    panel.style.cssText = 'position:fixed;bottom:70px;right:20px;z-index:2147483647;background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;' +
      'color:#fff;padding:12px 14px;border-radius:16px;font:14px/1.7 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;min-width:260px;' +
      'max-height:70vh;overflow-y:auto;display:none;';
    if (IS_MOBILE) {
      Object.assign(btn.style, { right: '12px', bottom: '16px' });
      fitMobile(panel, '72px');
      panel.style.maxHeight = '65vh';
    }
    wrap.append(btn, panel);

    let busy = false;
    const desk = document.createElement('div');     // 顯示電腦版那邊的進度
    // v3.25.0：從電腦版「稍後清單」打開的（#vh-later）→ 自動送到電腦版
    const laterBox = document.createElement('div');
    laterBox.style.cssText = 'position:fixed;bottom:70px;right:20px;z-index:2147483646;background:rgba(15,19,29,.88);color:#9cf;padding:8px 12px;' +
      'border-radius:12px;font:12px/1.6 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;white-space:pre-line;display:none;max-width:320px;';
    wrap.append(laterBox);
    laterAutoSend(src, laterBox);

    let turn = 0;                                    // 重畫時，前一次還沒讀完的就不要再畫
    btn.addEventListener('click', () => {
      if (busy || panel.style.display === 'block') {
        panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
        return;
      }
      showList();
    });
    // 還沒讀到畫質、面板開著：播放器一載入清單就自動更新
    if (src.onSeen) src.onSeen(wrong => {
      if (wrong && busy) {                           // 已經在下載了才發現清單是別部影片的：不能不說
        const w = document.createElement('div');
        w.style.cssText = 'margin-bottom:6px;font-size:12px;color:#ff9b9b;';
        w.textContent = '⚠ 正在下載的可能是別部影片，請取消後重新打開這個面板再選一次';
        panel.prepend(w);
      } else if (src.refresh && !busy && panel.style.display === 'block') showList();
    });

    async function showList() {
      const my = ++turn;
      panel.style.display = 'block';
      panel.textContent = '讀取各畫質大小中…';
      if (src.refresh) {
        const found = await src.refresh();
        if (found) { src.list = found; src.refresh = null; }
        if (my !== turn) return;
      }

      const speed = measureSpeed();
      const mbps = speed ? speed.mbps : 0;
      // App：同一個畫質有一般 MP4 就不列切片（直接下載比較快，也不用合成）。XVideos 的「約 360～480p」不算同一個畫質
      const list = NATIVE_CONFIRM ? src.list.filter(s => s.kind !== 'hls' || !src.list.some(o => o.kind === 'mp4' && o.label === s.height + 'p')) : src.list;
      const results = await Promise.all(list.map(estimateSize));
      if (my !== turn || busy) return;

      panel.innerHTML = '<b>選擇畫質</b>';
      // v3.25.0「⭐ 稍後下載」：先記在電腦版的清單，晚點一次下載
      const later = document.createElement('span');
      later.textContent = '⭐ 稍後下載';
      later.title = '先記在電腦版的「稍後下載」清單，晚點在電腦版一次下載';
      later.style.cssText = 'float:right;padding:1px 8px;border-radius:8px;background:#b8860b;font-size:12px;cursor:pointer;';
      later.addEventListener('click', async e => {
        e.stopPropagation();
        desk.textContent = '⭐ 加入中…';
        try {
          desk.textContent = await sendLater(src.title) ? '⭐ 已加入電腦版的稍後下載清單' : '⭐ 已經在稍後下載清單裡了';
        } catch (err) {
          desk.textContent = '⭐ ' + err.message;
        }
      });
      if (!IS_MOBILE) panel.prepend(later);   // 稍後下載清單在電腦版，手機用不到
      list.forEach((s, i) => {
        const { bytes, exact } = results[i];
        const sizeText = bytes ? (exact ? '' : '約 ') + fmtSize(bytes) : '大小未知';
        const timeText = bytes && mbps ? '約 ' + fmt(bytes * 8 / (mbps * 1e6)) : '時間未知';
        const typeText = s.kind === 'hls' ? '切片' : s.kind === 'page' ? '電腦版會自動選最高畫質' : 'MP4';

        const row = document.createElement('div');
        row.style.cssText = 'margin-top:6px;padding:6px 8px;background:rgba(255,255,255,.06);border-radius:10px;cursor:pointer;';
        row.innerHTML = `<b>${s.label}</b> <small>（${typeText}）</small><br><small>${sizeText}｜${timeText}</small>`;
        // 「🖥」：送到電腦版下載（不在瀏覽器裡下載）
        const toPc = document.createElement('span');
        toPc.textContent = '🖥 送到電腦版';
        toPc.title = '用電腦版下載：大檔不吃瀏覽器記憶體，可以關掉網頁、在背景下載';
        toPc.style.cssText = 'float:right;margin-left:8px;padding:1px 8px;border-radius:8px;background:#2f7cf6;font-size:12px;';
        toPc.addEventListener('click', async e => {
          e.stopPropagation();
          desk.textContent = '🖥 送到電腦版中…';
          try {
            const { port, ticket } = await sendToDesktop(s, src.title);
            watchDesktop(desk, port, ticket);
          } catch (err) {
            desk.textContent = '🖥 ' + err.message;
          }
        });
        if (IS_MOBILE) {
          // 手機：電腦版只聽同一台電腦（127.0.0.1），手機送不過去 → 換成一顆明顯的「⬇ 下載」（點了往上冒到整行的下載）
          if (s.kind === 'page') {
            row.style.cursor = 'default';
            if (s.wait) row.innerHTML = '<b>先按播放，畫質就會出現</b><br><small style="opacity:.75">還沒讀到影片網址；播放後這裡會自動更新</small>';
            else row.insertAdjacentHTML('beforeend', '<br><small style="opacity:.75">手機不能下載這個畫質（要用電腦版）</small>');
          } else {
            const dl = document.createElement('span');
            dl.textContent = '⬇ 下載';
            dl.style.cssText = `float:right;margin-left:8px;padding:8px 16px;border-radius:999px;background:linear-gradient(135deg,${VH_ACCENT[0]},${VH_ACCENT[1]});font-size:14px;font-weight:700;`;
            row.prepend(dl);
          }
        } else row.prepend(toPc);
        // 「🖧」：交給節點（另一台電腦）下載——只有拿得到影片真正位址的畫質才有
        if (!IS_MOBILE && s.url && s.kind !== 'page') {
          const toNode = document.createElement('span');
          toNode.textContent = '🖧 交給節點';
          toNode.title = '叫節點（另一台電腦或同機的節點）在沙箱裡下載，檔案存在節點那台';
          toNode.style.cssText = 'float:right;margin-left:6px;padding:1px 8px;border-radius:8px;background:#7c5cff;font-size:12px;';
          toNode.addEventListener('click', async e => {
            e.stopPropagation();
            desk.textContent = '🖧 交給節點中…';
            try {
              const id = await sendToNode(s, src.title);
              desk.textContent = `🖧 已交給節點（任務 ${String(id).slice(0, 8)}）\n到電腦版「⚙ 進階設定 → 📋 節點任務」看進度；影片位址有時效，請在 30 分鐘內派出去`;
            } catch (err) {
              desk.textContent = '🖧 ' + err.message;
            }
          });
          row.prepend(toNode);
        }
        row.addEventListener('click', () => {
          if (s.kind === 'page') { if (!IS_MOBILE) toPc.click(); return; }   // 這行只能交給電腦版（手機送不過去）
          const big = bytes > 2e9 ? '\n\n⚠ 檔案很大，下載完成前請不要關閉這個分頁' : '';
          if (!((s.kind === 'mp4' && NATIVE_CONFIRM) || appHls(s)) && !vhConfirm(`確定要下載嗎？\n\n${s.label}（${typeText}）\n${sizeText}｜${timeText}${big}`)) return;
          startDownload(s, bytes);
        });
        panel.appendChild(row);
      });

      const note = document.createElement('div');
      note.style.cssText = 'margin-top:8px;font-size:12px;opacity:.7;';
      note.textContent = mbps ? `以 ${mbps.toFixed(1)} Mbps（${speed.source}）估算` : '尚未量到網速，先播一下影片會比較準';
      panel.appendChild(note);
      if (src.learned && list.some(s => s.kind !== 'page')) {
        const how = document.createElement('div');
        how.style.cssText = 'margin-top:4px;font-size:12px;color:#ffd479;';
        how.textContent = '🧠 這是腳本自己學會找到的；按播放後會再核對一次';
        panel.appendChild(how);
      }
      if (!IS_MOBILE && list.some(s => s.wait)) {
        const tip = document.createElement('div');
        tip.style.cssText = 'margin-top:4px;font-size:12px;color:#ffd479;';
        tip.textContent = '💡 先按播放，這裡就會列出各個畫質';
        panel.appendChild(tip);
      }
      desk.style.cssText = 'margin-top:6px;font-size:12px;white-space:pre-line;color:#9cf;';
      panel.appendChild(desk);
    }

    async function startDownload(s, bytes, anyway) {
      busy = true;
      const baseName = safeName(src.title) + (s.height ? '_' + s.height + 'p' : '');
      panel.innerHTML = `下載中（請勿關閉分頁）：<br><small>${baseName}</small><br><span class="vh-prog">準備中…</span>`;
      const prog = panel.querySelector('.vh-prog');
      const t0 = Date.now();

      const ok = name => { busy = false; panel.innerHTML = `✅ 下載完成<br><small>${name}<br>檔案在「下載」資料夾</small>`; };
      // 管理器回的英文代碼換成看得懂的（v3.30.0）
      const why = c => ({
        not_whitelisted: '腳本管理器不准下載 .mp4：到 Tampermonkey 的設定 →「下載」，把 .mp4 加進允許清單，或改用「🖥 送到電腦版」',
        not_enabled: '腳本管理器的下載功能沒有開：到它的設定打開「下載」，或改用「🖥 送到電腦版」',
        not_permitted: '瀏覽器沒有給腳本管理器下載權限：到它的設定允許「下載」，或改用「🖥 送到電腦版」',
        not_supported: '這個瀏覽器不支援直接下載，請改用「🖥 送到電腦版」',
      })[c] || c || '未知原因';
      const fail = msg => { busy = false; panel.textContent = msg === '已取消' ? '■ 已取消' : '❌ 下載失敗：' + msg; panel.style.whiteSpace = 'pre-line'; };   // 純文字：msg 可能含伺服器回的字
      let showFrac = (frac, extra) => {
        const el = (Date.now() - t0) / 1000;
        prog.textContent = `${(frac * 100).toFixed(0)}%${extra}｜剩約 ${fmt(el / frac - el)}`;
      };

      // iPhone（Userscripts）等沒有 GM_download 的管理器：整個檔案要先抓進記憶體、看不到進度，常像卡住
      // → 先給「直接開啟影片檔」（用 Safari 分享 → 儲存到檔案，不佔記憶體），也可以選在這頁下載
      if (s.kind === 'mp4' && !NATIVE_DL && !s._here) {
        busy = false;
        panel.innerHTML = `📱 這台裝置不能直接存檔，選一種方式：<br><small>${baseName}</small>`;
        const open = document.createElement('a');
        open.href = s.url; open.target = '_blank'; open.rel = 'noopener';
        open.textContent = '① 開啟影片檔（推薦）';
        open.style.cssText = 'display:block;margin-top:8px;padding:8px 10px;border-radius:8px;background:#2f7cf6;color:#fff;text-align:center;text-decoration:none;';
        const tip = document.createElement('div');
        tip.style.cssText = 'font-size:12px;opacity:.8;margin-top:4px;';
        tip.textContent = '影片開始播放後，點 Safari 的「分享」→「儲存到檔案」';
        const here = document.createElement('button');
        here.textContent = '② 在這頁下載（大檔可能失敗）';
        here.style.cssText = 'display:block;width:100%;margin-top:8px;padding:6px;border-radius:8px;border:1px solid #888;background:transparent;color:inherit;';
        here.onclick = () => startDownload({ ...s, _here: true }, bytes);
        panel.append(open, tip, here);
        return;
      }
      // 沒有進度回報時，至少讓人知道還在跑（每秒更新等待秒數；太久給提示）
      let gotProgress = false;
      const tick = setInterval(() => {
        if (gotProgress || !busy) return clearInterval(tick);
        const sec = Math.round((Date.now() - t0) / 1000);
        prog.textContent = `下載中，已等 ${sec} 秒（這台裝置看不到進度）` +
          (sec >= 60 && s.kind === 'mp4' && !NATIVE_DL ? '｜太久的話，重按下載改用「① 開啟影片檔」' : '');
      }, 1000);
      const origShow = showFrac;
      showFrac = (f, e) => { gotProgress = true; origShow(f, e); };

      // 清單沒有結束標記：停下來讓使用者選（anyway 只管這一次，下次按照樣再問）
      const askNoEnd = () => {
        busy = false; clearInterval(tick);
        panel.textContent = '';
        const line = (text, css) => { const d = document.createElement('div'); d.textContent = text; d.style.cssText = css; panel.appendChild(d); };
        line('⚠ 這可能是直播，或清單還沒完整', 'font-weight:700;');
        line('現在下載只會拿到清單裡已經有的部分，影片可能不完整', 'font-size:12px;opacity:.8;margin-top:4px;');
        const button = (text, css, fn) => {
          const b = document.createElement('button');
          b.textContent = text;
          b.style.cssText = 'display:block;width:100%;margin-top:8px;padding:8px;border-radius:8px;border:1px solid #888;color:inherit;cursor:pointer;' + css;
          b.onclick = fn;
          panel.appendChild(b);
        };
        button('仍要下載', 'background:transparent;', () => startDownload(s, bytes, true));
        button('不下載', 'background:rgba(255,255,255,.12);', () => { panel.textContent = '■ 已取消'; });
      };

      // App 自己存切片影片時不收沒結束的清單 → 選了「仍要下載」就改在網頁裡抓
      if (appHls(s) && !anyway) {
        if (s.media && !s.media.ended && !s.media.encrypted && !s.media.audio && !s.audio) return askNoEnd();
        // 這兩種 App 也會擋；先看得出來就不用跳確認畫面
        const no = s.media && s.media.encrypted ? '這部影片有加密，不能下載' : (s.audio || (s.media && s.media.audio)) ? '這個畫質的聲音另外放，還不支援，請選別的畫質' : '';
        if (no) { clearInterval(tick); return fail(no); }
        prog.textContent = '等你在確認畫面按「下載」…'; gotProgress = true;
        document.querySelectorAll('video').forEach(v => { try { v.pause(); } catch (e) {} });
        gmDownload({
          url: new URL(s.url).href,
          name: baseName + '.mp4',
          size: bytes > 0 ? Math.round(bytes) : undefined,                  // 估計的，只給確認畫面看
          onprogress: e => {
            if (!e.loaded) return;
            if (!e.total) { prog.textContent = '已下載 ' + fmtSize(e.loaded); return; }
            if (e.loaded >= e.total) { prog.textContent = '合成 MP4 中…'; return; }
            showFrac(e.loaded / e.total, '');
          },
          onload: () => ok(baseName + '.mp4'),
          onerror: e => {
            // Android 13 以下或選了舊方式：App 不收，照以前在網頁裡下載
            if (e && e.error === 'HLS_OLD') { clearInterval(tick); return startDownload({ ...s, _page: true }, bytes); }
            fail((e && e.error) || '未知原因');
          },
        });
      } else if (s.kind === 'mp4') {
        prog.textContent = '檢查影片檔中…';
        const bad = await probeMp4(s.url);
        if (bad) { clearInterval(tick); return fail(bad); }
        // App 內建版：確認後由擴充把這一頁導到影片網址（App 接手存檔），先報備，「擋自動跳轉」才不會攔下來
        const allow = NATIVE_CONFIRM ? [s.url, (() => { try { return new URL(s.url).href; } catch (e) { return s.url; } })()] : [];
        allow.forEach(u => shared.dlAllow.add(u));
        // App 內建版：播放器跟下載同時讀同一部影片時，影片伺服器會把下載卡住（P2-5d 實機：87MB 兩次中途停住；暫停後一次下完）
        if (NATIVE_CONFIRM) document.querySelectorAll('video').forEach(v => { try { v.pause(); } catch (e) {} });
        const unallow = () => allow.forEach(u => shared.dlAllow.delete(u));
        gmDownload({
          url: s.url,
          headers: FROM_PAGE(),
          name: baseName + '.mp4',
          size: Number.isInteger(bytes) && bytes > 0 ? bytes : undefined,   // App 內建版用來核對大小（其他管理器不認這個欄位）
          onprogress: e => {
            const total = e.total || bytes;
            if (!e.loaded) return;
            if (!total) { gotProgress = true; prog.textContent = '已下載 ' + fmtSize(e.loaded); return; }
            showFrac(e.loaded / total, '');
          },
          onload: () => { unallow(); ok(baseName + '.mp4'); },
          onerror: e => { unallow(); fail(why(e && e.error)); },
        });
      } else {
        // 切片是抓在這個分頁的記憶體裡：關掉或跳走就全沒了 → 瀏覽器先問一下
        const stay = e => { e.preventDefault(); e.returnValue = ''; };
        window.addEventListener('beforeunload', stay);
        try {
          const name = await downloadHls(s, baseName,
            (d, total) => showFrac(d / total, `｜${d}/${total} 段`),
            text => { prog.textContent = text; }, anyway);
          ok(name);
        } catch (e) {
          if (e.noEnd) askNoEnd(); else fail(e.message);
        } finally {
          window.removeEventListener('beforeunload', stay);
        }
      }
    }
  }

  /* ==================================================================
   * 啟動
   * ================================================================== */

  // 這個分頁暫停時，擋廣告相關的功能先不開（評估框、下載等照常）
  const active = site.features.filter(isOn).filter(n => !(PAUSED && PAUSABLE.includes(n)));
  if (PAUSED && IS_TOP) document.addEventListener('DOMContentLoaded', () => ui.flush());

  // 暴力猴選單：每個功能一個開關
  if (IS_TOP) {
    try {
      for (const name of site.features) {
        const on = isOn(name);
        gmMenu(`${on ? '✅' : '⬜'} ${MODULES[name].label}`, () => {
          settings[name] = !on;
          store.set('settings', settings);
          location.reload();
        });
      }
    } catch (e) {}
  }

  // 🩺 狀態檢查：一眼看出腳本每個部分有沒有正常運作，以及這個網站的功能和已知限制
  ui.actions.health = () => {
    if (ui.panel) { ui.panel.remove(); ui.panel = null; }
    const p = ui.panel = document.createElement('div');
    p.className = 'vh-ui'; vhWatch(p);
    p.style.cssText = 'position:fixed;bottom:60px;left:20px;z-index:2147483647;background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;color:#fff;' +
      'padding:12px 14px;border-radius:16px;font:13px/1.7 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;width:400px;max-height:75vh;overflow-y:auto;' +
      'box-shadow:0 20px 60px rgba(0,0,0,.5),0 0 0 1px rgba(0,0,0,.25);';
    fitMobile(p);
    const add = (html) => { const d = document.createElement('div'); d.innerHTML = html; p.appendChild(d); return d; };
    const esc = t => String(t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const ok = (cond, good, bad, warn) => cond ? `✅ ${good}` : (warn ? `⚠ ${bad}` : `❌ ${bad}`);

    let storeOk = false;
    try { const t = String(Date.now()); store.set('vh_health', t); storeOk = store.get('vh_health') === t; } catch (e) {}
    const hooked = active.includes('saveData') ? !/native code/.test(String(PW.fetch)) : true;
    const hasMux = typeof muxjs !== 'undefined' || !!(window.muxjs || PW.muxjs);
    const sp = measureSpeed();
    const ver = (gmInfo.script && gmInfo.script.version) || '?';

    add(`<b>🩺 狀態檢查（${esc(site.name)}）</b>`);
    add(`腳本版本：v${esc(ver)}`);
    add(ok(hooked, '在網頁本身執行（擋廣告的功能才有效）', '沒有在網頁本身執行，擋廣告可能無效（暴力猴設定或版本問題）'));
    add(ok(storeOk, '設定可以存檔', '設定存不了，功能開關和黑名單會不見'));
    if (active.includes('download')) add(ok(hasMux, '切片轉 MP4 的工具已載入', '切片轉 MP4 的工具沒載入，下載會存成 .ts', true));
    add(sp ? `${sp.source === '實測' ? '✅' : '⚠'} 網速：${sp.mbps.toFixed(1)} Mbps（${esc(sp.source)}）` : '⚠ 還沒量到網速（播一下影片就會有）');

    add('<br><b>這個網站開啟的功能</b>');
    for (const name of site.features) add(`${isOn(name) ? '✅' : '⬜'} ${esc(MODULES[name].label)}`);
    if (site.limits && site.limits.length) {
      add('<br><b>已知限制</b>');
      for (const l of site.limits) add(`・${esc(l)}`);
    }

    const n = startupSamples(HOME).length;
    const [f] = startupFactor();
    add('<br><b>載入品質紀錄</b>');
    const rec = add(n ? `記錄了 ${n} 次「實際開始播放」的時間` + (f ? `，實際約是預估的 ${f.toFixed(2)} 倍，評估框已自動校正` : '（滿 3 次才會開始校正）')
                      : '還沒有紀錄（看影片時會自動記錄，只存數字）');
    if (n) {
      const clr = document.createElement('span');
      clr.textContent = '清除紀錄';
      clr.style.cssText = 'margin-left:8px;color:#8cf;text-decoration:underline;cursor:pointer;';
      clr.addEventListener('click', () => {
        const all = store.get('vqSamples', {}) || {};
        delete all[HOME];
        store.set('vqSamples', all);
        rec.textContent = '已清除';
      });
      rec.appendChild(clr);
    }
    const close = add('<br><span style="color:#8cf;text-decoration:underline;cursor:pointer">關閉</span>');
    close.addEventListener('click', () => { p.remove(); ui.panel = null; });
    document.body.appendChild(p);
  };

  // 網頁上的「功能開關」面板（不依賴暴力猴選單，手機也能用）
  ui.actions.settings = () => {
    if (ui.panel) { ui.panel.remove(); ui.panel = null; }
    const p = ui.panel = document.createElement('div');
    p.className = 'vh-ui'; vhWatch(p);
    p.style.cssText = 'position:fixed;bottom:60px;left:20px;z-index:2147483647;background:rgba(15,19,29,.88);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;color:#fff;' +
      'padding:12px 14px;border-radius:16px;font:14px/1.8 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;width:360px;box-shadow:0 20px 60px rgba(0,0,0,.5),0 0 0 1px rgba(0,0,0,.25);';
    fitMobile(p);
    p.innerHTML = `<b>功能開關（${site.name}）</b><div style="opacity:.7;font-size:12px">改完會自動重新整理網頁</div>`;
    for (const name of site.features) {
      const row = document.createElement('label');
      row.style.cssText = 'display:flex;gap:8px;align-items:center;cursor:pointer;margin-top:4px;';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = isOn(name);
      cb.addEventListener('change', () => {
        settings[name] = cb.checked;
        store.set('settings', settings);
        location.reload();
      });
      const txt = document.createElement('span');
      txt.textContent = MODULES[name].label;
      row.append(cb, txt);
      p.appendChild(row);
    }
    const close = document.createElement('div');
    close.textContent = '關閉';
    close.style.cssText = 'margin-top:8px;cursor:pointer;color:#8cf;text-decoration:underline;font-size:13px;';
    close.addEventListener('click', () => { p.remove(); ui.panel = null; });
    p.appendChild(close);
    document.body.appendChild(p);
  };

  // FB-RULE-START 意見回饋字數規則（跟電腦版 vh_feedback.py、腳本、新介面、Worker 同一套；.github/feedback_test.* 會比對）
  const FB_CJK = /[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]/;
  const FB_URL = /(?:https?:\/\/|www\.)\S+/gi;
  const FB_WORD = /[A-Za-z0-9]+(?:'[A-Za-z]+)?/g;
  const FB_NEED_CJK = 16, FB_NEED_WORDS = 20, FB_MAX = 1000;
  function fbRuns(items, keep) {
    let n = 0;
    for (let i = 0; i < items.length;) {
      let j = i;
      while (j < items.length && items[j] === items[i]) j++;
      if (!keep || keep(items[i])) n += j - i > 5 ? 1 : j - i;
      i = j;
    }
    return n;
  }
  function fbRule(text) {
    const raw = text == null ? '' : String(text);
    const clean = raw.replace(FB_URL, ' ');
    const cjk = fbRuns(Array.from(clean), (c) => FB_CJK.test(c));
    const words = fbRuns((clean.match(FB_WORD) || []).map((w) => w.toLowerCase()));
    const tooLong = Array.from(raw).length > FB_MAX;
    return { cjk, words, too_long: tooLong, ok: (cjk >= FB_NEED_CJK || words >= FB_NEED_WORDS) && !tooLong };
  }
  function fbMask(text) { return String(text).replace(FB_URL, '[網址已移除]'); }
  // FB-RULE-END

  // ---- v3.26.0 意見回饋＋回饋獎勵（送到開發者的 Discord；只送類型、內容、版本，不送網址）----
  const FEEDBACK_URL = 'https://vh-discord.dadanny1122.workers.dev';   // 跟電腦版 vh_feedback.FEEDBACK_URL 同一個 Cloudflare Worker
  const FB_PUBKEY = 'uxr-uJFENv6QW2uwAExFfkX1kZcpYyud4rEl70GoIM8';      // Worker 的簽名公鑰（GET /feedback/pubkey）
  const FB_KINDS = { suggest: '💡 建議', bug: '🐞 問題', praise: '👍 稱讚', other: '💬 其他' };
  const fbTokens = () => (store.get('fb_tokens', []) || []).filter(t => typeof t === 'string' && t.length < 400).slice(-50);
  const fbB64 = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - s.length % 4) % 4)), c => c.charCodeAt(0));
  async function fbCheck(token, trusted) {
    // 代碼：VH1.<內容>.<簽章>；手動貼的要用公鑰驗（瀏覽器不支援 Ed25519 就不收）；剛從 Worker 拿到的直接收
    try {
      const [tag, p, sig] = String(token).trim().split('.');
      if (tag !== 'VH1' || !p || !sig) return null;
      const d = JSON.parse(new TextDecoder().decode(fbB64(p)));
      if (d.v !== 1 || !/^[0-9a-f]{16}$/.test(d.id)) return null;
      if (trusted) return d;
      const pub = FB_PUBKEY || store.get('fb_pub', '');
      if (!pub || !crypto.subtle) return null;
      const key = await crypto.subtle.importKey('raw', fbB64(pub), { name: 'Ed25519' }, false, ['verify']);
      return await crypto.subtle.verify({ name: 'Ed25519' }, key, fbB64(sig), new TextEncoder().encode(p)) ? d : null;
    } catch (e) { return null; }
  }
  const fbIds = () => new Set(fbTokens().map(t => { try { return JSON.parse(new TextDecoder().decode(fbB64(t.split('.')[1]))).id; } catch (e) { return ''; } }).filter(Boolean));
  const fbLevel = n => n >= 10 ? '🥇 金牌支持者' : n >= 3 ? '🥈 銀牌支持者' : n >= 1 ? '🥉 銅牌支持者' : '';
  const fbSave = t => { const ts = fbTokens(); if (!ts.includes(t)) { ts.push(t); store.set('fb_tokens', ts.slice(-50)); } };
  ui.actions.feedback = () => {
    if (ui.panel) { ui.panel.remove(); ui.panel = null; }
    const p = ui.panel = document.createElement('div');
    p.className = 'vh-ui'; vhWatch(p);
    p.style.cssText = 'position:fixed;bottom:60px;left:20px;z-index:2147483647;background:rgba(15,19,29,.92);backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);border:1px solid rgba(255,255,255,.10);animation:vhIn .18s ease both;color:#fff;' +
      'padding:12px 14px;border-radius:16px;font:14px/1.7 Inter,"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;width:380px;box-shadow:0 20px 60px rgba(0,0,0,.5);';
    fitMobile(p);
    const el = (tag, css, text) => { const e = document.createElement(tag); if (css) e.style.cssText = css; if (text != null) e.textContent = text; return e; };
    const n = fbIds().size;
    p.append(el('b', '', '💬 意見回饋'), el('div', 'font-size:12px;opacity:.75', '會貼到開發者的 Discord 頻道。只送類型、內容和腳本版本，不會送你正在看的網址；內容裡的網址會自動刪掉。'));
    const kind = el('select', 'margin-top:6px;width:100%;background:#1b2133;color:#fff;border:1px solid rgba(255,255,255,.15);border-radius:8px;padding:4px');
    for (const [k, v] of Object.entries(FB_KINDS)) { const o = el('option', '', v); o.value = k; kind.append(o); }
    const ta = el('textarea', 'margin-top:6px;width:100%;box-sizing:border-box;height:110px;background:#1b2133;color:#fff;border:1px solid rgba(255,255,255,.15);border-radius:8px;padding:6px;font:inherit;resize:vertical');
    ta.maxLength = 1100;
    ta.placeholder = VH_EN ? 'At least 20 English words (or 16 Chinese characters)' : '中文 16 個字以上，或英文 20 個單字以上';
    const cnt = el('div', 'font-size:12px;opacity:.8;margin-top:2px', '');
    const send = el('span', `display:inline-block;margin-top:6px;cursor:pointer;background:linear-gradient(135deg,${VH_ACCENT[0]},${VH_ACCENT[1]});padding:4px 14px;border-radius:10px;`, '送出');
    const upd = () => {
      const r = fbRule(ta.value);
      cnt.textContent = r.too_long ? `太長了（最多 ${FB_MAX} 字）` : r.ok ? '✅ 可以送出了'
        : `還差 ${FB_NEED_CJK - r.cjk} 個中文字，或 ${FB_NEED_WORDS - r.words} 個英文單字`;
      send.style.opacity = r.ok ? '1' : '.45';
      return r.ok;
    };
    ta.addEventListener('input', upd); upd();
    const out = el('div', 'font-size:13px;margin-top:6px;white-space:pre-wrap', '');
    let busy = false;
    send.addEventListener('click', () => {
      if (busy || !upd()) return;
      if (!FEEDBACK_URL) { out.textContent = '意見回饋還沒設定好（開發者還沒填 Worker 網址）'; return; }
      busy = true; send.textContent = '送出中…';
      gmXhr({ method: 'POST', url: FEEDBACK_URL + '/feedback', headers: { 'Content-Type': 'application/json' }, timeout: 20000,
        data: JSON.stringify({ kind: kind.value, text: fbMask(ta.value), app: 'script', ver: String((gmInfo.script || {}).version || '?'), lang: VH_EN ? 'en' : 'zh' }),
        onload: async r => {
          busy = false; send.textContent = '送出';
          let d = {}; try { d = JSON.parse(r.responseText || '{}'); } catch (e) {}
          if (!(r.status === 200 && d.ok && d.token && await fbCheck(d.token, true))) { out.textContent = '❌ ' + (d.msg || `送不出去（${r.status}），等一下再試`); return; }
          if (d.pub && !FB_PUBKEY && !store.get('fb_pub', '')) store.set('fb_pub', String(d.pub).slice(0, 100));   // 第一次記下 Worker 的公鑰
          fbSave(d.token); ta.value = ''; upd();
          const m = fbIds().size;
          out.textContent = ['🎉 謝謝！你的回饋代碼（電腦版或 Discord /回饋者 可以用）：', d.token, '', fbLevel(m),
            m === 1 ? '🎨 解鎖限定配色（下面可以換）' : '', m === 3 ? '🧪 解鎖搶先試用' : ''].filter((x, i) => x || i === 2).join('\n');
          rewards();
        },
        onerror: () => { busy = false; send.textContent = '送出'; out.textContent = '❌ 連不到意見回饋服務，等一下再試'; },
        ontimeout: () => { busy = false; send.textContent = '送出'; out.textContent = '❌ 連不到意見回饋服務，等一下再試'; } });
    });
    // 好處：徽章、限定配色、搶先試用；也可以貼電腦版拿到的代碼
    const box = el('div', 'margin-top:8px;border-top:1px solid rgba(255,255,255,.1);padding-top:6px;font-size:13px');
    const rewards = () => {
      box.textContent = '';
      const m = fbIds().size;
      box.append(el('div', '', m ? `${fbLevel(m)}（回饋 ${m} 則）` : '回饋 1 則：🥉 徽章＋🎨 限定配色；3 則：🥈＋🧪 搶先試用；10 則：🥇＋黑金配色'));
      if (m >= 1) {
        const row = el('div', 'display:flex;gap:6px;align-items:center;margin-top:4px', null);
        row.append(el('span', '', '🎨 配色：'));
        for (const [k, v] of [['', '預設'], ['aurora', '極光'], ['dusk', '夕暮']].concat(m >= 10 ? [['blackgold', '黑金']] : [])) {
          const b = el('span', `cursor:pointer;padding:1px 8px;border-radius:8px;background:${store.get('fb_theme', '') === k ? 'rgba(255,255,255,.25)' : 'rgba(255,255,255,.08)'}`, v);
          b.addEventListener('click', () => { store.set('fb_theme', k); location.reload(); });
          row.append(b);
        }
        box.append(row);
      }
      if (m >= 3) {
        const lab = el('label', 'display:flex;gap:6px;align-items:center;margin-top:4px;cursor:pointer', null);
        const cb = el('input'); cb.type = 'checkbox'; cb.checked = !!store.get('beta', false);
        cb.addEventListener('change', () => store.set('beta', cb.checked));
        lab.append(cb, el('span', '', '🧪 搶先試用新功能'));
        box.append(lab);
      }
      const imp = el('div', 'display:flex;gap:6px;margin-top:6px', null);
      const inp = el('input', 'flex:1;background:#1b2133;color:#fff;border:1px solid rgba(255,255,255,.15);border-radius:8px;padding:2px 6px');
      inp.placeholder = VH_EN ? 'Paste a feedback code (VH1.…)' : '貼上回饋代碼（VH1. 開頭）';
      const ok = el('span', 'cursor:pointer;padding:1px 10px;border-radius:8px;background:rgba(255,255,255,.12)', '加入');
      ok.addEventListener('click', async () => {
        const t = inp.value.trim();
        if (await fbCheck(t, false)) { fbSave(t); inp.value = ''; rewards(); } else out.textContent = '❌ 代碼不對（或這個瀏覽器不能驗證）';
      });
      imp.append(inp, ok);
      box.append(imp);
    };
    rewards();
    const close = el('div', 'margin-top:8px;cursor:pointer;color:#8cf;text-decoration:underline;font-size:13px', '關閉');
    close.addEventListener('click', () => { p.remove(); ui.panel = null; });
    p.append(kind, ta, cnt, send, out, box, close);
    document.body.appendChild(p);
  };

  if (IS_TOP) {
    try { gmMenu('📋 查看這頁連到的其他網站（封鎖廣告）', () => { ui.flush(); ui.openPanel(); }); } catch (e) {}
  }

  // ---- 診斷：背景自動記錄，使用者點一下就複製 ----
  const diag = { videos: {}, adSeen: [], startedAt: Date.now() };
  if (IS_TOP) {
    const t = () => ((Date.now() - diag.startedAt) / 1000).toFixed(1) + 's';
    const sample = () => {
      document.querySelectorAll('video').forEach((v, i) => {
        const src = v.currentSrc || v.src || '(沒有網址)';
        const key = i + '|' + src.slice(0, 200);
        if (!diag.videos[key]) diag.videos[key] = { i, src: src.slice(0, 300), firstSeen: t(), durations: [] };
        const d = isFinite(v.duration) ? Math.round(v.duration) : String(v.duration);
        const rec = diag.videos[key];
        if (rec.durations[rec.durations.length - 1] !== d) rec.durations.push(d);
      });
      if (shared.adShowing && diag.adSeen.length < 5) diag.adSeen.push(t());
    };
    setInterval(sample, 1000);

    ui.actions.diagnose = () => {
        sample();
        const fvKey = Object.keys(PW).find(k => k.startsWith('flashvars_'));
        const fv = fvKey ? PW[fvKey] : null;
        const report = {
          version: gmInfo.script && gmInfo.script.version,
          manager: gmInfo.scriptHandler,
          injectInto: gmInfo.injectInto,
          pageHooked: PW.fetch !== undefined && !/native code/.test(String(PW.fetch)),
          site: site.name, page: location.href.split('?')[0],
          features: active,
          videos: Object.values(diag.videos),
          adLabelSeenAt: diag.adSeen,
          iframes: [...document.querySelectorAll('iframe')].map(f => f.getAttribute('src') ? shapeOf(f.getAttribute('src')) : '(空)'),
          flashvarsAdKeys: fv ? Object.keys(fv).filter(k => /ad/i.test(k)) : null,
          adRollConfig: fv && fv.adRollGlobalConfig ? JSON.stringify(fv.adRollGlobalConfig).slice(0, 1500) : null,
          blocked: ui.blockedHosts,
          paused: PAUSED,
          recentEvents: events.slice(0, 20),
          userBlockStored: store.get('userBlock', null),
          storageTest: (() => { try { const t = Date.now(); gmSetValue('vh_test', t); return gmGetValue('vh_test') === t ? 'ok' : 'mismatch'; } catch (e) { return 'error: ' + e.message; } })(),
          // v3.29.8（Android P2-9）介面跑出畫面時用：畫面大小、body／html 會影響 position:fixed 的樣式、每個最上層介面的位置
          layout: (() => {
            try {
              const vv = PW.visualViewport;
              const cs = el => {
                const c = getComputedStyle(el);
                return { position: c.position, transform: c.transform, filter: c.filter, perspective: c.perspective, contain: c.contain,
                         willChange: c.willChange, overflow: c.overflow, width: c.width, height: c.height, top: c.top, left: c.left, zoom: c.zoom };
              };
              const r = el => { const b = el.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
              return {
                mobile: IS_MOBILE, dpr: PW.devicePixelRatio, inner: [PW.innerWidth, PW.innerHeight],
                vv: vv ? { w: Math.round(vv.width), h: Math.round(vv.height), x: Math.round(vv.offsetLeft), y: Math.round(vv.offsetTop), scale: vv.scale } : null,
                doc: { clientW: document.documentElement.clientWidth, scrollW: document.documentElement.scrollWidth, scrollX: Math.round(PW.scrollX), scrollY: Math.round(PW.scrollY) },
                html: cs(document.documentElement), body: cs(document.body),
                bodyClass: String(document.body.className || '').slice(0, 200),
                ui: [...document.querySelectorAll('body > .vh-ui, body > .vh-ui > *')]
                  .filter(e => getComputedStyle(e).position === 'fixed').slice(0, 15)
                  .map(e => ({ text: (e.innerText || '').trim().slice(0, 12), rect: r(e),
                               style: { left: e.style.left, right: e.style.right, top: e.style.top, bottom: e.style.bottom, translate: e.style.translate, display: e.style.display },
                               // v3.29.9（P2 收尾 F1）：按鈕中心點上面最上層是誰（xHamster 按鈕點不到：是不是被網頁的東西蓋住）
                               topAt: (() => {
                                 const b = e.getBoundingClientRect();
                                 if (!b.width || !b.height) return null;
                                 return document.elementsFromPoint(b.left + b.width / 2, b.top + b.height / 2).slice(0, 4).map(x => {
                                   const c = getComputedStyle(x);
                                   return { tag: x.tagName.toLowerCase(), id: (x.id || '').slice(0, 40), cls: String(x.className || '').slice(0, 60),
                                            ours: !!x.closest('.vh-ui'), z: c.zIndex, pos: c.position, pe: c.pointerEvents };
                                 });
                               })() })),
                // 瀏覽器「最上層」的東西（<dialog> 對話框、popover、全螢幕）會蓋在所有 z-index 之上
                topLayer: (() => {
                  const q = sel => { try { return [...document.querySelectorAll(sel)].slice(0, 3).map(x => x.tagName.toLowerCase() + (x.id ? '#' + x.id : '') + (x.className ? '.' + String(x.className).split(/\s+/)[0] : '')); } catch (e) { return 'n/a'; } };
                  return { modal: q(':modal'), popover: q(':popover-open'), fullscreen: document.fullscreenElement ? document.fullscreenElement.tagName : null,
                           inert: q('[inert]'), htmlPE: getComputedStyle(document.documentElement).pointerEvents, bodyPE: getComputedStyle(document.body).pointerEvents };
                })(),
              };
            } catch (e) { return 'error: ' + e.message; }
          })(),
          tapTrace: tapTrace.slice(), tapFixed,
          otherHosts: [...new Set(performance.getEntriesByType('resource').map(e => {
            try { return baseOf(new URL(e.name).hostname); } catch (er) { return ''; }
          }))].filter(h => h && h !== HOME),
        };
        const text = noUrls(JSON.stringify(report, null, 1));
        // v3.29.9（P2 收尾 F4）：先用暴力猴／內建版的剪貼簿（不需要使用者手勢，從 App 的腳本選單按也寫得進去）；
        // 都沒有才用網頁的剪貼簿，再不行就跳複製框
        const hasGmClip = typeof GM_setClipboard === 'function' || typeof GMN.setClipboard === 'function';
        if (hasGmClip) {
          try { gmClip(text); vhAlert('✅ 診斷資料已複製，直接貼給開發者就好'); return; } catch (e) {}
        }
        navigator.clipboard.writeText(text).then(
          () => vhAlert('✅ 診斷資料已複製，直接貼給開發者就好'),
          () => vhPrompt('請複製下面的內容：', text));
    };
    try { gmMenu('🔧 診斷（複製給開發者）', ui.actions.diagnose); } catch (e) {}

    // v3.24.0 回報網站壞了：開 GitHub 的回報表單（公開的，所以不附網址、不附封鎖清單，只附網站名和版本）
    ui.actions.report = () => {
      if (!vhConfirm('要回報這個網站壞了嗎？\n\n會開 GitHub 的回報表單（要有 GitHub 帳號，內容公開）。\n只會附上網站名稱和腳本版本，不會附上你正在看的網址。\n\n沒有 GitHub 帳號的話，按「🔧 診斷」把資料貼給開發者就好。')) return;
      sample();
      const ver = (gmInfo.script && gmInfo.script.version) || '?';
      const auto = [
        `網站：${site.name}（${HOME}）`,
        `腳本：v${ver}｜${gmInfo.scriptHandler || '?'}｜${VH_EN ? 'en' : 'zh'}`,
        `在網頁本身執行：${PW.fetch !== undefined && !/native code/.test(String(PW.fetch)) ? '是' : '否'}`,
        `找到影片：${Object.keys(diag.videos).length} 個｜開啟的功能：${active.join('、')}`,
      ].join('\n');
      const q = new URLSearchParams({ template: 'site-broken.yml', title: `[網站壞了] ${site.name}（腳本 v${ver}）`,
        site: site.name, version: ver, auto });
      const url = 'https://github.com/dadanny1122/video-helper/issues/new?' + q.toString();
      try { (ui.realOpen || PW.open).call(PW, url, '_blank', 'noopener,noreferrer'); } catch (e) { vhPrompt('請複製下面的內容：', url); }
    };
    try { gmMenu('🐞 回報網站壞了', ui.actions.report); } catch (e) {}
    try {
      gmMenu('📱 手機模式（自動／開／關）', () => {
        const next = { auto: 'on', on: 'off', off: 'auto' }[store.get('mobile_mode', 'auto')] || 'auto';
        store.set('mobile_mode', next);
        vhAlert('📱 手機模式：' + { auto: '自動', on: '開', off: '關' }[next] + '\n（重新整理網頁後生效）');
      });
    } catch (e) {}
    try { gmMenu('💬 意見回饋', () => ui.actions.feedback()); } catch (e) {}
    try { gmMenu(VH_EN ? '🌐 中文' : '🌐 English', () => setLang(VH_EN ? 'zh' : 'en')); } catch (e) {}   // v3.23.0 語言
  }

  // 要早啟動的（安全防護）
  // 每個都包起來：一個功能出錯，不會讓其他功能（例如安全防護）跟著停掉
  for (const name of active) {
    if (!MODULES[name].early) continue;
    try { MODULES[name].run(); } catch (e) { console.warn('[Video Helper]', name, e); }
  }

  if (IS_TOP && site.watch && active.includes('download')) { try { site.watch(); } catch (e) { console.warn('[Video Helper]', 'watch', e); } }
  if (selfLearn && active.includes('download') && active.includes('selfLearn')) { try { selfLearn.early(); } catch (e) { console.warn('[Video Helper]', 'selfLearn', e); } }

  // 網頁載入完成後啟動其他功能（只在主頁面）
  function startLate() {
    if (!IS_TOP) return;
    performance.setResourceTimingBufferSize(1000);
    performance.addEventListener('resourcetimingbufferfull', () => performance.clearResourceTimings());
    for (const name of active) {
      if (MODULES[name].early) continue;
      try { MODULES[name].run(); } catch (e) { console.warn('[Video Helper]', name, e); }
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startLate);
  else startLate();
})();
