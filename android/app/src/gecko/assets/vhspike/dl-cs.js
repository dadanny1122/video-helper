'use strict';
// P2-5-0 下載路徑驗證（測試專用，不合併；docs/mobile/07）：影片頁的最上層框框（ISOLATED world）
// 1. 找出要下載的 MP4 網址（XVideos：setVideoUrlLow；Pornhub：flashvars 的 mp4 清單裡指定畫質）
// 2. 照 background 的指示：M1＝做一個 <a href download> 點下去；M2＝整個分頁直接導到 MP4 網址
// 不碰 Video Helper 的正式擴充、腳本；網頁世界只讀（wrappedJSObject），不寫任何東西進去
(() => {
  if (window.top !== window) return;
  const host = location.hostname;
  const isXv = /(^|\.)xvideos\.com$/.test(host);
  const isPh = /(^|\.)pornhub\.com$/.test(host);
  if (!isXv && !isPh) return;
  browser.runtime.sendMessage({ t: 'dl.hello' }).catch(() => {});

  // 用網頁自己的 fetch（帶網站 Cookie、同網站），拿不到就用內容腳本的
  const pageFetch = (u, init) => {
    try { if (typeof content !== 'undefined' && content.fetch) return content.fetch(u, init); } catch (e) {}
    return fetch(u, init);
  };

  async function find(want) {
    const html = document.documentElement.innerHTML;
    if (isXv) {
      const m = html.match(/setVideoUrlLow\(\s*'([^']+)'/);
      return m ? { url: m[1].replace(/\\\//g, '/'), label: 'low-mp4' } : { error: 'no setVideoUrlLow' };
    }
    const page = window.wrappedJSObject;
    let key = null;
    for (const k of Object.keys(page)) if (k.startsWith('flashvars_')) { key = k; break; }
    if (!key) return { error: 'no flashvars' };
    const defs = page[key].mediaDefinitions || [];
    let mp4 = null;
    for (let i = 0; i < defs.length; i++) if (defs[i] && defs[i].format === 'mp4' && defs[i].videoUrl) { mp4 = String(defs[i].videoUrl); break; }
    if (!mp4) return { error: 'no mp4 definition' };
    const r = await pageFetch(new URL(mp4, location.href).href, { credentials: 'include' });
    const arr = JSON.parse(await r.text());
    const list = Array.isArray(arr) ? arr.filter(x => x && x.videoUrl) : [];
    if (!list.length) return { error: 'empty mp4 list (status ' + r.status + ')' };
    const hit = list.find(x => String(x.quality) === String(want.quality))
      || list.slice().sort((a, b) => (+a.quality) - (+b.quality))[0];
    return { url: String(hit.videoUrl), label: String(hit.quality) + 'p' };
  }

  browser.runtime.onMessage.addListener(m => {
    if (!m || typeof m.t !== 'string') return;
    if (m.t === 'dl.find') return find(m.want || {}).catch(e => ({ error: String(e).slice(0, 200) }));
    if (m.t === 'dl.click') {
      if (m.method === 'M2') { setTimeout(() => location.assign(m.url), 50); return Promise.resolve({ ok: true }); }
      try {
        const a = document.createElement('a');
        a.href = m.url;
        a.download = String(m.name || 'vh-spike.mp4');
        a.rel = 'noopener';
        a.style.display = 'none';
        (document.body || document.documentElement).appendChild(a);
        a.click();
        a.remove();
        return Promise.resolve({ ok: true });
      } catch (e) { return Promise.resolve({ ok: false, error: String(e).slice(0, 200) }); }
    }
  });
})();
