'use strict';
// P2-5-0 下載路徑驗證（測試專用，不合併；docs/mobile/07）：background 這一邊
// App（SpikeDownload.kt）經長連線叫「開始」→ 找到目前分頁 → 內容腳本找 MP4 網址 → 這裡先 HEAD 問大小 →
// 告訴 App 要等哪個網域的下載 → 內容腳本點 <a download>（M1）或導過去（M2）→ GeckoView 的 onExternalResponse 由 App 接
// 觀察：真正送出去的 Referer 是哪一種、伺服器回什麼（只記網域和種類，不記完整網址）
// T3：只對「這個分頁、這一個網址」的第一個請求補上完整網址的 Referer，補完立刻拿掉監聽
(() => {
  const APP = 'videohelper';
  const MEDIA = ['*://*.phncdn.com/*', '*://*.xvideos-cdn.com/*', '*://*.pornhub.com/*', '*://*.xvideos.com/*'];
  const tabUrl = new Map();                         // tabId → 最上層網址（內容腳本報到時記）
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const noHash = u => String(u || '').split('#')[0];
  const same = (a, b) => { try { const x = new URL(a), y = new URL(b); return x.origin + x.pathname === y.origin + y.pathname; } catch (e) { return false; } };
  const hostOf = u => { try { return new URL(u).hostname; } catch (e) { return ''; } };
  let port = null, tries = 0;
  const post = o => { try { if (port) port.postMessage(o); } catch (e) {} };

  browser.runtime.onMessage.addListener((m, s) => {
    if (m && m.t === 'dl.hello' && s.id === browser.runtime.id && s.tab && s.frameId === 0) tabUrl.set(s.tab.id, noHash(s.url));
  });
  browser.tabs.onRemoved.addListener(t => tabUrl.delete(t));

  // ---- HEAD 問大小：background 自己發的請求（tabId -1）補 Referer、拿掉內部記號 ----
  const headRef = new Map();                        // 記號 → Referer
  browser.webRequest.onBeforeSendHeaders.addListener(d => {
    const hs = d.requestHeaders || [];
    const i = hs.findIndex(h => h.name.toLowerCase() === 'x-vh-dl');
    if (i < 0) return {};
    const ref = headRef.get(hs[i].value);
    hs.splice(i, 1);
    for (let k = hs.length - 1; k >= 0; k--) if (hs[k].name.toLowerCase() === 'referer') hs.splice(k, 1);
    if (ref) hs.push({ name: 'Referer', value: ref });
    return { requestHeaders: hs };
  }, { urls: MEDIA, tabId: -1 }, ['blocking', 'requestHeaders']);

  async function head(url, pageUrl) {
    const mark = 'h' + Math.random().toString(36).slice(2);
    headRef.set(mark, pageUrl);
    try {
      const r = await fetch(url, { method: 'HEAD', headers: { 'x-vh-dl': mark }, credentials: 'include', cache: 'no-store' });
      return { headStatus: r.status, headLen: Number(r.headers.get('content-length') || -1), headType: String(r.headers.get('content-type') || ''),
               headRedirected: r.redirected, headFinalHost: hostOf(r.url) };
    } catch (e) { return { headStatus: -1, headError: String(e).slice(0, 160) }; } finally { headRef.delete(mark); }
  }

  const refKind = (v, pageUrl) => {
    if (!v) return 'none';
    try {
      const o = new URL(pageUrl).origin;
      if (v === o || v === o + '/') return 'origin';
      if (noHash(v) === noHash(pageUrl)) return 'full-page';
      if (v.startsWith(o)) return 'same-site-other';
    } catch (e) {}
    return 'other';
  };

  // ---- 這一次下載：分頁限定的監聽（90 秒後全部拿掉）----
  function watch(tab, url, pageUrl, addRef, test) {
    const filter = { urls: MEDIA, tabId: tab };
    let injected = false, seen = 0;
    const inject = d => {
      if (injected || !same(d.url, url)) return {};
      injected = true;
      browser.webRequest.onBeforeSendHeaders.removeListener(inject);   // 用完立刻拿掉
      const hs = (d.requestHeaders || []).filter(h => h.name.toLowerCase() !== 'referer');
      hs.push({ name: 'Referer', value: pageUrl });
      post({ type: 'dl.obs', test, what: 'referer-injected', reqType: d.type, host: hostOf(d.url) });
      return { requestHeaders: hs };
    };
    const sent = d => {
      if (!same(d.url, url)) return;
      seen++;
      const r = (d.requestHeaders || []).find(h => h.name.toLowerCase() === 'referer');
      post({ type: 'dl.obs', test, what: 'request', n: seen, reqType: d.type, host: hostOf(d.url), referer: refKind(r && r.value, pageUrl) });
    };
    const got = d => {
      if (!same(d.url, url)) return;
      const h = n => { const x = (d.responseHeaders || []).find(y => y.name.toLowerCase() === n); return x ? String(x.value) : ''; };
      post({ type: 'dl.obs', test, what: 'response', reqType: d.type, status: d.statusCode, host: hostOf(d.url),
             len: Number(h('content-length') || -1), ctype: h('content-type'), disposition: h('content-disposition') ? 'yes' : 'no' });
    };
    // 方案 1（使用者 2026-12-10 決定）：這個分頁、這一個網址的回應只改一次：Content-Disposition 換成 attachment，
    // 讓 GeckoView 當成「下載」交給 App（onExternalResponse），而不是在分頁裡直接播；用完立刻拿掉監聽
    let attached = false;
    const attach = d => {
      if (attached || !same(d.url, url)) return {};
      attached = true;
      browser.webRequest.onHeadersReceived.removeListener(attach);
      const hs = d.responseHeaders || [];
      const had = hs.find(h => h.name.toLowerCase() === 'content-disposition');
      const out = hs.filter(h => h.name.toLowerCase() !== 'content-disposition');
      out.push({ name: 'Content-Disposition', value: 'attachment' });
      post({ type: 'dl.obs', test, what: 'disposition-set', reqType: d.type, status: d.statusCode, host: hostOf(d.url),
             before: had ? (/^\s*inline/i.test(had.value) ? 'inline' : 'other') : 'none' });
      return { responseHeaders: out };
    };
    browser.webRequest.onHeadersReceived.addListener(attach, filter, ['blocking', 'responseHeaders']);
    if (addRef) browser.webRequest.onBeforeSendHeaders.addListener(inject, filter, ['blocking', 'requestHeaders']);
    browser.webRequest.onSendHeaders.addListener(sent, filter, ['requestHeaders']);
    browser.webRequest.onHeadersReceived.addListener(got, filter, ['responseHeaders']);
    setTimeout(() => {
      try { browser.webRequest.onBeforeSendHeaders.removeListener(inject); } catch (e) {}
      try { browser.webRequest.onHeadersReceived.removeListener(attach); } catch (e) {}
      try { browser.webRequest.onSendHeaders.removeListener(sent); } catch (e) {}
      try { browser.webRequest.onHeadersReceived.removeListener(got); } catch (e) {}
    }, 90000);
  }

  async function pickTab(url) {
    for (const [id, u] of tabUrl) if (same(u, url)) return id;
    try {
      const t = await Promise.race([browser.tabs.query({ active: true }), sleep(800).then(() => [])]);
      for (const x of t || []) if (tabUrl.has(x.id)) return x.id;
    } catch (e) {}
    let last = null;
    for (const id of tabUrl.keys()) last = id;
    return last;
  }

  async function go(m) {
    const test = String(m.test || '?');
    const tab = await pickTab(String(m.url || ''));
    if (tab == null) return post({ type: 'dl.err', test, error: 'no tab (open the video page first)' });
    const pageUrl = tabUrl.get(tab) || '';
    let f;
    try { f = await browser.tabs.sendMessage(tab, { t: 'dl.find', want: { quality: String(m.quality || '') } }, { frameId: 0 }); }
    catch (e) { f = { error: String(e).slice(0, 160) }; }
    if (!f || !f.url) return post({ type: 'dl.err', test, error: 'find: ' + (f && f.error) });
    const h = await head(f.url, pageUrl);
    watch(tab, f.url, pageUrl, !!m.addRef, test);
    post(Object.assign({ type: 'dl.armed', test, host: hostOf(f.url), label: f.label, pageHost: hostOf(pageUrl), method: String(m.method) }, h));
    await sleep(500);                               // 讓 App 先準備好接
    let r;
    try { r = await browser.tabs.sendMessage(tab, { t: 'dl.click', url: f.url, method: m.method, name: 'vh-spike-' + test + '.mp4' }, { frameId: 0 }); }
    catch (e) { r = { ok: false, error: String(e).slice(0, 160) }; }
    post({ type: 'dl.clicked', test, ok: !!(r && r.ok), error: String((r && r.error) || '') });
  }

  function connect() {
    try {
      const p = browser.runtime.connectNative(APP);
      port = p;
      p.onMessage.addListener(m => { if (m && m.type === 'dl.go') go(m).catch(e => post({ type: 'dl.err', test: String(m.test), error: String(e).slice(0, 160) })); });
      p.onDisconnect.addListener(() => { if (port === p) port = null; if (++tries < 5) setTimeout(connect, 2000); });   // 桌面 Firefox 沒有 App：試幾次就算了
    } catch (e) { port = null; if (++tries < 5) setTimeout(connect, 2000); }
  }
  connect();
})();
