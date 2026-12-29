// 手機版測試（腳本 v3.28.0，M1）：用 Playwright 模擬 Pixel 手機
// - 盾牌、⬇ 按鈕、下載面板都在螢幕裡
// - 下載面板沒有「送到電腦版／交給節點／稍後下載」，每行有「⬇ 下載」；按了會帶 Referer 下載
// - 下載前先檢查影片開頭，伺服器回錯誤頁就不存檔
// - 手機老闆鍵：三指點一下、快速點兩下盾牌
// - v3.29.0：老闆鍵「蓋假畫面」（再按一次回來）、切出去自動暫停、預設靜音
// - v3.29.2：看得到的畫面比網頁版面小（放大／網頁比螢幕寬）時，盾牌、⬇、面板都還在看得到的畫面裡
// - 對照組：電腦模式還是有「送到電腦版」
// - 沒有結束標記的切片清單：先問，按「仍要下載」才下載（瀏覽器和 App 內建版）
// 用法：node .github/userscript_mobile_test.js video-helper.user.js
'use strict';
const fs = require('fs');
const { chromium, devices } = require('playwright');
const src = fs.readFileSync(process.argv[2] || 'video-helper.user.js', 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

const PAGE = `<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>t</title>
<script>var flashvars_1 = { video_title: 'test video', mediaDefinitions: [
  { format: 'mp4', videoUrl: 'https://www.pornhub.com/video/get_media?s=x' } ] };</script></head>
<body style="margin:0"><div id="player"><video></video></div><div style="height:2000px"></div></body></html>`;

// bad＝true：影片伺服器回 403 錯誤頁（模擬手機 Firefox 下載只拿到 213 B）
const initScript = ({ bad, boss, store: extra, hls, app }) => `(() => {
  window.__dl = []; window.__xhr = [];
  // 假的播放狀態（測試網頁的 <video> 沒有真的影片）：play()／pause() 只改 paused
  const st = new WeakMap();
  Object.defineProperty(HTMLMediaElement.prototype, 'paused', { configurable: true, get() { return st.get(this) !== false; } });
  HTMLMediaElement.prototype.play = function () { st.set(this, false); this.dispatchEvent(new Event('play')); return Promise.resolve(); };
  HTMLMediaElement.prototype.pause = function () { st.set(this, true); };
  const store = ${JSON.stringify(extra || (boss ? { settings: { bossKey: true }, bossUrl: 'https://safe.example/' } : {}))};
  window.GM_getValue = (k, d) => (k in store ? store[k] : d);
  window.GM_setValue = (k, v) => { store[k] = v; };
  window.GM_registerMenuCommand = () => {};
  window.GM_xmlhttpRequest = o => {
    window.__xhr.push({ url: o.url, method: o.method || 'GET', headers: o.headers || {} });
    setTimeout(() => {
      if (${!!hls} && /\\.m3u8$/.test(o.url)) return o.onload({ status: 200, responseText: '', response: '#EXTM3U\\n#EXTINF:4,\\n0.ts\\n#EXTINF:4,\\n1.ts\\n' + (${!!(hls && hls.ended)} ? '#EXT-X-ENDLIST\\n' : '') });
      if (/\\.ts$/.test(o.url)) return o.onload({ status: 200, response: new Uint8Array(400).fill(0x47).buffer });
      if (/get_media/.test(o.url)) return o.onload({ status: 200, responseText: '', response: JSON.stringify([{ quality: '240', videoUrl: 'https://ev.phncdn.com/v/240.mp4' }]) });
      if (o.method === 'HEAD') return o.onload({ status: 200, responseHeaders: 'content-length: 12345678' });
      if (${bad}) {
        const t = new TextEncoder().encode('<?xml version="1.0"?><Error><Code>AccessDenied</Code></Error>');
        return o.onload({ status: 403, responseHeaders: 'content-type: application/xml', response: t.buffer });
      }
      const b = new Uint8Array(32); b.set([0x66, 0x74, 0x79, 0x70], 4);
      return o.onload({ status: 206, responseHeaders: 'content-type: video/mp4', response: b.buffer });
    }, 0);
    return { abort() {} };
  };
  window.GM_download = o => { window.__dl.push({ url: o.url, headers: o.headers || {} }); setTimeout(() => o.onload && o.onload(), 0); };
  window.GM_setClipboard = () => {};
  window.GM_info = { script: { version: '9.9.9' }, scriptHandler: '${app ? 'VideoHelper Android' : 'Violentmonkey'}' };
  window.unsafeWindow = window; window.muxjs = {};
  window.confirm = () => true; window.alert = () => {};
})();\n` + src;

const HLS_PAGE = PAGE.replace("format: 'mp4', videoUrl: 'https://www.pornhub.com/video/get_media?s=x'", "format: 'hls', quality: '480', videoUrl: 'https://ev-h.phncdn.com/hls/v.m3u8'");

const inView = (box, vw, vh) => box && box.x >= 0 && box.y >= 0 && box.x + box.width <= vw + 0.5 && box.y + box.height <= vh + 0.5;

async function open(b, device, opts) {
  const ctx = await b.newContext({ ...device, locale: 'zh-TW' });
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await ctx.route('**/*', r => {
    const h = new URL(r.request().url()).hostname;
    if (/get_media/.test(r.request().url())) return r.fulfill({ contentType: 'application/json', body: JSON.stringify([{ quality: '240', videoUrl: 'https://ev.phncdn.com/v/240.mp4' }]) });
    if (h === 'www.pornhub.com') return r.fulfill({ contentType: 'text/html; charset=utf-8', body: opts.hls ? HLS_PAGE : PAGE });
    if (h === 'safe.example') return r.fulfill({ contentType: 'text/html', body: '<title>safe</title>safe' });
    return r.abort();
  });
  await p.addInitScript(initScript(opts));
  await p.goto('https://www.pornhub.com/view_video.php?viewkey=abc');
  await p.waitForTimeout(1500);
  return { ctx, p, errors };
}

(async () => {
  const b = await chromium.launch();
  const phone = devices['Pixel 7'];
  const { width: vw, height: vh } = phone.viewport;

  // ---- 1. 手機：版面＋下載 ----
  {
    const { ctx, p, errors } = await open(b, phone, { bad: false });
    const btn = p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first();
    ok(inView(await btn.boundingBox(), vw, vh), '手機：右下 ⬇ 按鈕整顆在螢幕裡');
    const shield = p.locator('div.vh-ui', { hasText: '🛡' }).first();
    if (await shield.count()) ok(inView(await shield.boundingBox(), vw, vh), '手機：盾牌在螢幕裡');
    await btn.tap();
    await p.waitForTimeout(800);
    const panel = btn.locator('xpath=following-sibling::div[1]');
    const text = await panel.innerText();
    ok(/240p/.test(text), '手機：下載面板有 240p');
    ok(!/送到電腦版|交給節點|稍後下載/.test(text), '手機：沒有「送到電腦版／交給節點／稍後下載」');
    ok(inView(await panel.boundingBox(), vw, vh), '手機：下載面板在螢幕裡（沒有超出左右）');
    const dl = panel.locator('span', { hasText: '⬇ 下載' }).first();
    ok(await dl.count() === 1, '手機：每行有「⬇ 下載」按鈕');
    const db = await dl.boundingBox();
    ok(db && db.height >= 32, `手機：「⬇ 下載」夠大好按（高 ${db && db.height.toFixed(0)}px）`);
    await dl.tap();
    await p.waitForTimeout(800);
    const dls = await p.evaluate(() => window.__dl);
    ok(dls.length === 1 && dls[0].url.endsWith('240.mp4'), '手機：按「⬇ 下載」開始下載 240p');
    ok(dls[0] && /pornhub\.com\/view_video/.test(dls[0].headers.Referer || ''), '手機：下載帶 Referer（從這個網頁來的）');
    const probe = (await p.evaluate(() => window.__xhr)).find(x => x.headers.Range);
    ok(probe && /^bytes=0-/.test(probe.headers.Range), '下載前先抓開頭檢查是不是影片');
    ok(/下載完成/.test(await panel.innerText()), '手機：顯示下載完成');
    ok(!errors.length, '手機：沒有網頁錯誤 ' + errors.join(' '));
    await ctx.close();
  }

  // ---- 2. 伺服器回錯誤頁：不存檔、顯示原因 ----
  {
    const { ctx, p, errors } = await open(b, phone, { bad: true });
    const btn = p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first();
    await btn.tap(); await p.waitForTimeout(800);
    const panel = btn.locator('xpath=following-sibling::div[1]');
    await panel.locator('span', { hasText: '⬇ 下載' }).first().tap();
    await p.waitForTimeout(800);
    ok((await p.evaluate(() => window.__dl)).length === 0, '錯誤頁：沒有存檔');
    const t = await panel.innerText();
    ok(/網站拒絕下載/.test(t) && /403/.test(t) && /AccessDenied/.test(t), '錯誤頁：顯示狀態碼和伺服器回的字');
    ok(await panel.locator('Error, Code').count() === 0, '錯誤頁：伺服器的字當純文字顯示（沒變成 HTML）');
    ok(!errors.length, '錯誤頁：沒有網頁錯誤 ' + errors.join(' '));
    await ctx.close();
  }

  // ---- 3. 手機老闆鍵 ----
  for (const how of ['三指點一下', '快速點兩下盾牌']) {
    const { ctx, p } = await open(b, phone, { bad: false, boss: true });
    if (how === '三指點一下') {
      await p.evaluate(() => {
        const mk = (n) => [...Array(n)].map((_, i) => new Touch({ identifier: i, target: document.body, clientX: 100 + i * 40, clientY: 300 }));
        const fire = (type, touches, changed) => window.dispatchEvent(new TouchEvent(type, { touches, changedTouches: changed, bubbles: true }));
        fire('touchstart', mk(3), mk(3));
        fire('touchend', [], mk(3));
      });
    } else {
      const shield = p.locator('div.vh-ui', { hasText: '🛡' }).first();
      await shield.tap(); await p.waitForTimeout(150); await shield.tap();
    }
    await p.waitForURL(/safe\.example/, { timeout: 4000 }).catch(() => {});
    ok(/safe\.example/.test(p.url()), `手機老闆鍵：${how} → 跳到安全網頁`);
    await ctx.close();
  }

  // ---- 3b. v3.29.0：蓋假畫面模式、切出去自動暫停、預設靜音 ----
  {
    const { ctx, p, errors } = await open(b, phone, { store: {
      settings: { bossKey: true, leavePause: true, startMuted: true }, bossMode: 'cover', bossUrl: 'https://safe.example/' } });
    const tri = () => p.evaluate(() => {
      const mk = n => [...Array(n)].map((_, i) => new Touch({ identifier: i, target: document.body, clientX: 100 + i * 40, clientY: 300 }));
      window.dispatchEvent(new TouchEvent('touchstart', { touches: mk(3), changedTouches: mk(3) }));
      window.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: mk(3) }));
    });
    // 預設靜音：第一次播放被靜音；自己打開聲音後再播放不會又被靜音
    ok(await p.evaluate(() => { const v = document.querySelector('video'); v.muted = false; v.play(); return v.muted; }), '預設靜音：第一次播放先靜音');
    ok(await p.evaluate(() => { const v = document.querySelector('video'); v.muted = false; v.pause(); v.play(); return !v.muted; }), '預設靜音：自己打開聲音後不會再被靜音');
    // 蓋假畫面：三指點一下 → 蓋上、暫停、網址不變；再點一次 → 掀開、繼續播放、聲音還原
    await tri(); await p.waitForTimeout(300);
    const c1 = await p.evaluate(() => ({ cover: [...document.querySelectorAll('div.vh-ui')].some(d => /未命名文件/.test(d.textContent) && getComputedStyle(d).position === 'fixed' && d.offsetHeight > 500),
      paused: document.querySelector('video').paused, title: document.title }));
    ok(c1.cover && c1.paused, '蓋假畫面：蓋上了、影片暫停');
    ok(c1.title === '未命名文件', '蓋假畫面：分頁標題變「未命名文件」');
    ok(!/safe\.example/.test(p.url()), '蓋假畫面：沒有跳走（再按一次可以回來）');
    await tri(); await p.waitForTimeout(300);
    const c2 = await p.evaluate(() => ({ cover: [...document.querySelectorAll('div.vh-ui')].some(d => /未命名文件/.test(d.textContent) && d.offsetHeight > 500),
      paused: document.querySelector('video').paused, muted: document.querySelector('video').muted, title: document.title }));
    ok(!c2.cover && !c2.paused && !c2.muted, '蓋假畫面：再點一次掀開、繼續播放、聲音照原本');
    ok(c2.title !== '未命名文件', '蓋假畫面：標題換回來');
    // 切出去自動暫停
    const lp = await p.evaluate(() => {
      const v = document.querySelector('video'); v.play();
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
      document.dispatchEvent(new Event('visibilitychange'));
      return v.paused;
    });
    ok(lp, '切出去自動暫停：切到別的 App 時影片暫停');
    ok(!errors.length, '老闆鍵新功能：沒有網頁錯誤 ' + errors.join(' '));
    await ctx.close();
  }

  // ---- 3c. v3.29.2：看得到的畫面比版面小（Pixel 實機：Pornhub 重新整理後網頁寬 172px，盾牌、⬇ 跑到畫面外）----
  // Chromium 的手機模擬不會因為網頁變寬就撐大版面，所以用「放大 2 倍再捲到右下」做出一樣的情況：position:fixed 貼在版面角落、不在看得到的畫面裡
  {
    const { ctx, p, errors } = await open(b, phone, { bad: false });
    await p.evaluate(() => { const m = document.createElement('meta'); m.setAttribute('property', 'video:duration'); m.content = '600'; document.head.append(m); });
    const cdp = await ctx.newCDPSession(p);
    const inVV = () => p.evaluate(() => {
      const v = visualViewport, out = {};
      const chk = (name, el) => {
        if (!el) { out[name] = 'missing'; return; }
        const r = el.getBoundingClientRect();
        out[name] = r.left >= v.offsetLeft - 1 && r.top >= v.offsetTop - 1 && r.right <= v.offsetLeft + v.width + 1 && r.bottom <= v.offsetTop + v.height + 1
          ? 'in' : `out ${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.right)},${Math.round(r.bottom)} vv ${Math.round(v.offsetLeft)},${Math.round(v.offsetTop)},${Math.round(v.width)}x${Math.round(v.height)}`;
      };
      chk('shield', [...document.querySelectorAll('div.vh-ui')].find(d => /🛡/.test(d.textContent) && getComputedStyle(d).position === 'fixed'));
      chk('btn', [...document.querySelectorAll('div.vh-ui > div')].find(d => /^⬇ 下載$/.test(d.textContent)));
      const panel = [...document.querySelectorAll('div.vh-ui > div')].find(d => /240p/.test(d.textContent) && getComputedStyle(d).display !== 'none');
      if (panel) chk('panel', panel);
      return out;
    });
    // 先確認：還沒修的話，放大後盾牌和 ⬇ 真的會在畫面外（證明這個測試做得出實機的情況）
    await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: 2 });
    await p.evaluate(() => window.scrollTo(0, 0));
    await p.waitForTimeout(400);
    const vv = await p.evaluate(() => [visualViewport.width, visualViewport.scale]);
    ok(vv[1] === 2, `放大 2 倍：看得到的畫面寬 ${Math.round(vv[0])}px（版面 ${vw}px）`);
    await p.waitForTimeout(1200);                      // 每秒至少對齊一次
    let r = await inVV();
    ok(r.shield === 'in', `放大後：盾牌在看得到的畫面裡（${r.shield}）`);
    ok(r.btn === 'in', `放大後：⬇ 在看得到的畫面裡（${r.btn}）`);
    // 捲到右下（看得到的畫面移到版面中間偏右下）
    await p.mouse.wheel(300, 600);
    await p.waitForTimeout(600);
    r = await inVV();
    const off = await p.evaluate(() => [Math.round(visualViewport.offsetLeft), Math.round(visualViewport.offsetTop)]);
    ok(r.shield === 'in' && r.btn === 'in', `捲動後（畫面位移 ${off}）：盾牌、⬇ 還在畫面裡（${r.shield}／${r.btn}）`);
    await p.evaluate(() => [...document.querySelectorAll('div.vh-ui > div')].find(d => /^⬇ 下載$/.test(d.textContent)).click());
    await p.waitForTimeout(1500);
    r = await inVV();
    ok(r.panel === 'in', `放大後打開下載面板：整個在畫面裡、沒有被切（${r.panel}）`);
    // 載入時間評估框：放大＋捲動後拖一下（往下 30px），框只能跟著手指移動 30px，不能多跑一段位移（Pixel 實機：拖完跑到左邊畫面外）
    const est = await p.evaluate(async () => {
      const box = [...document.querySelectorAll('.vh-ui')].find(d => /cursor: move/.test(d.style.cssText));
      if (!box) return 'missing';
      box.style.display = 'block';
      await new Promise(r => setTimeout(r, 1200));
      const a = box.getBoundingClientRect();
      const ev = (t, x, y) => box.dispatchEvent(new PointerEvent(t, { bubbles: true, clientX: x, clientY: y, pointerId: 7 }));
      const x0 = a.left + 10, y0 = a.top + 5;
      ev('pointerdown', x0, y0); ev('pointermove', x0, y0 + 15); ev('pointermove', x0, y0 + 30); ev('pointerup', x0, y0 + 30);
      await new Promise(r => setTimeout(r, 1200));
      const b = box.getBoundingClientRect(), v = visualViewport;
      return { a: [a.left, a.right, a.top].map(Math.round), b: [b.left, b.right, b.top, b.bottom].map(Math.round), vv: [v.offsetLeft, v.offsetTop, v.width, v.height].map(Math.round), tr: box.style.translate, right: box.style.right, moved: Math.round(b.top - a.top), inVV: b.left >= v.offsetLeft - 1 && b.right <= v.offsetLeft + v.width + 1 && b.top >= v.offsetTop - 1 && b.bottom <= v.offsetTop + v.height + 1 };
    });
    ok(est !== 'missing' && Math.abs(est.moved - 30) <= 2 && est.inVV, `放大後拖動評估框往下 30px：框移動 ${est.moved}px、還在畫面裡（${JSON.stringify(est)}）`);
    // 回到原本大小 → 位移拿掉，回原位
    await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: 1 });
    await p.evaluate(() => window.scrollTo(0, 0));
    await p.waitForTimeout(1500);
    const back = await p.evaluate(() => [...document.querySelectorAll('div.vh-ui, div.vh-ui > div')].map(d => d.style.translate).filter(Boolean));
    ok(back.length === 0, `回到原本大小：介面都回原位、沒有殘留位移（${back.join(',') || '無'}）`);
    const btnBox = await p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first().boundingBox();
    ok(inView(btnBox, vw, vh), '回到原本大小：⬇ 在右下角');
    ok(!errors.length, '畫面對齊：沒有網頁錯誤 ' + errors.join(' '));
    await ctx.close();
  }

  // ---- 4. 對照組：電腦還是有「送到電腦版」，盾牌單點不會跳走 ----
  {
    const { ctx, p } = await open(b, { viewport: { width: 1280, height: 800 } }, { bad: false, boss: true });
    const btn = p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first();
    await btn.click(); await p.waitForTimeout(800);
    const text = await btn.locator('xpath=following-sibling::div[1]').innerText();
    ok(/送到電腦版/.test(text) && /稍後下載/.test(text), '電腦：還是有「送到電腦版」「稍後下載」');
    ok(!/safe\.example/.test(p.url()), '電腦：沒有亂跳走');
    const tr = await p.evaluate(() => [...document.querySelectorAll('div.vh-ui, div.vh-ui > div')].map(d => d.style.translate).filter(Boolean));
    ok(tr.length === 0, '電腦：介面位置照原本（沒有手機的畫面對齊）');
    await ctx.close();
  }

  // ---- 沒有結束標記的清單（直播或清單還沒完整）：先問，按「仍要下載」才下載 ----
  for (const [who, app, ended] of [['瀏覽器', false, false], ['App', true, false], ['瀏覽器', false, true], ['App', true, true]]) {
    for (const choose of ended ? ['—'] : ['不下載', '仍要下載']) {
      const { ctx, p, errors } = await open(b, phone, { hls: { ended }, app });
      await p.locator('div.vh-ui > div', { hasText: /^⬇ 下載$/ }).first().tap();
      await p.waitForTimeout(800);
      await p.getByText('⬇ 下載', { exact: true }).last().tap();
      await p.waitForTimeout(1200);
      const state = () => p.evaluate(() => ({ dl: window.__dl.length, seg: window.__xhr.filter(x => /\.ts$/.test(x.url)).length, text: document.body.innerText }));
      const got = () => state().then(s => (app ? s.dl : s.seg));      // App：交給 App；瀏覽器：自己抓片段
      const tag = `${who}、${ended ? '有' : '沒有'}結束標記`;
      if (ended) {
        ok(await got() > 0 && !(await state()).text.includes('仍要下載'), `${tag}：不問，照舊下載`);
      } else {
        const s = await state();
        ok(s.dl === 0 && s.seg === 0 && s.text.includes('這可能是直播，或清單還沒完整') && s.text.includes('仍要下載'), `${tag}：先問，還沒下載任何東西`);
        const btn = p.getByRole('button', { name: choose, exact: true });
        if (await btn.count()) await btn.tap();
        await p.waitForTimeout(1200);
        const after = await state();
        if (choose === '不下載') ok(after.dl === 0 && after.seg === 0 && after.text.includes('已取消'), `${tag}：按「不下載」→ 沒有下載`);
        else {
          // App 自己會拒絕沒結束的清單 → 改在網頁裡抓
          ok(after.seg === 2 && after.dl === 0 && after.text.includes('下載完成'), `${tag}：按「仍要下載」→ 在網頁裡下載`);
        }
      }
      ok(!errors.length, `${tag}：沒有網頁錯誤 ${errors.join(' ')}`);
      await ctx.close();
    }
  }

  await b.close();
  console.log(fails ? `❌ ${fails} 項沒過` : '✅ 全部通過');
  process.exit(fails ? 1 : 0);
})();
