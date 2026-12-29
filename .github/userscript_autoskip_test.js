// 自動略過廣告：只管播放器裡面，不能動到正片和網頁其他地方
// - 90 秒短片、播放器外寫「廣告／Ad」→ 照常播，不跳到最後
// - 播放器外的跳過按鈕、播放器裡不是整句「跳過廣告」的按鈕 → 一次都不點
// - 9 個下載網站各一種播放器結構：廣告照樣跳過（結構是依各播放器常見寫法做的模擬，不是從真網站抓的）
// - 正片的網址不跳
// - 1000／5000 個影片項目的列表頁：版面讀取次數有上限（次數固定，不看時間）
// 不連網：所有網址都由測試回答。用法：node .github/userscript_autoskip_test.js video-helper.user.js
'use strict';
const fs = require('fs');
const { chromium } = require('playwright');
const src = fs.readFileSync(process.argv[2] || 'video-helper.user.js', 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

// 無聲的 WAV：長度準確，不需要另外放影片檔
function wav(sec) {
  const rate = 8000, n = rate * sec, b = Buffer.alloc(44 + n, 128);
  b.write('RIFF', 0); b.writeUInt32LE(36 + n, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(rate, 24); b.writeUInt32LE(rate, 28);
  b.writeUInt16LE(1, 32); b.writeUInt16LE(8, 34); b.write('data', 36); b.writeUInt32LE(n, 40);
  return b;
}
const CLIPS = { '/main.wav': wav(90), '/ad.wav': wav(30) };

const GM = `(() => { const s = {}; Object.assign(window, { GM_getValue: (k, d) => k in s ? s[k] : d, GM_setValue: (k, v) => { s[k] = v; }, GM_registerMenuCommand() {}, GM_download() {}, GM_setClipboard() {},
  GM_xmlhttpRequest: o => { setTimeout(() => o.onerror && o.onerror({}), 0); return { abort() {} }; }, GM_info: { script: { version: 't' }, scriptHandler: 'Violentmonkey' }, unsafeWindow: window, muxjs: {} });
  const d = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'innerText'); window.__n = 0;
  Object.defineProperty(HTMLElement.prototype, 'innerText', { ...d, get() { window.__n++; return d.get.call(this); } });
  window.__c = [];
  addEventListener('click', e => { const t = e.target.closest('[data-k]'); if (t) { e.preventDefault(); window.__c.push(t.dataset.k); } }, true); })();`;

let browser;
async function open(host, body, path = '/x') {
  const ctx = await browser.newContext({ locale: 'zh-TW' });
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await ctx.route('**/*', r => {
    const u = new URL(r.request().url());
    const clip = CLIPS[u.pathname];
    if (clip) {
      const m = /bytes=(\d+)-(\d*)/.exec(r.request().headers().range || '');
      const a = m ? +m[1] : 0, z = m && m[2] ? +m[2] : clip.length - 1;
      return r.fulfill({ status: m ? 206 : 200, body: clip.subarray(a, z + 1),
        headers: { 'Content-Type': 'audio/wav', 'Accept-Ranges': 'bytes', ...(m ? { 'Content-Range': `bytes ${a}-${z}/${clip.length}` } : {}) } });
    }
    if (r.request().resourceType() === 'document') {
      return r.fulfill({ contentType: 'text/html; charset=utf-8', body: `<!doctype html><meta charset=utf-8><title>t</title><body>${body}</body>` });
    }
    return r.abort();
  });
  await p.addInitScript(GM + '\n' + src);
  await p.goto(`https://${host}${path}`);
  await p.waitForTimeout(800);
  return { ctx, p, errors };
}
const play = p => p.evaluate(() => document.querySelectorAll('video').forEach(v => { v.muted = true; v.play().catch(() => {}); }));
const state = p => p.evaluate(() => {
  const v = document.querySelector('video');
  return { dur: Math.round(v.duration), at: Math.round(v.currentTime * 10) / 10, ended: v.ended, clicks: [...new Set(window.__c)].sort() };
});
const video = (file = 'main') => `<video src="/${file}.wav" muted controls style="width:640px;height:360px"></video>`;

// ---- 9 個下載網站：[網域, 播放器裡的廣告]。每個都有廣告字樣＋一個跳過按鈕（data-k="skip"）----
const mgp = (outer, label, btn) => `<div id="${outer}"><div class="mgp_videoWrapper">${video('ad')}</div><div class="mgp_adRollEventCatcher"><span>${label}</span><div class="mgp_adRollSkipButton" data-k="skip">${btn}</div></div></div>`;
const xv = `<div id="video-player-bg"><div id="html5video">${video('ad')}<div class="videoad-title"><span>Ad</span></div><a href="#" class="videoad-skip" data-k="skip">Skip Ad</a></div></div>`;
const SITES = [
  ['www.pornhub.com', mgp('player', 'Ad', 'Skip Ad')],
  ['www.youporn.com', mgp('videoContainer', 'Advertisement</span><span>Ad', 'Skip ad ▶|')],
  ['www.redtube.com', mgp('redtube-player', '廣告', '跳過<b>廣告</b>')],
  ['www.tube8.com', mgp('playerContainer', '广告', '跳过广告')],
  ['www.xvideos.com', xv],
  ['www.xnxx.com', xv],
  ['xhamster.com', `<div class="xplayer">${video('ad')}<div class="xplayer-ads-block"><div>Ad</div><button data-k="skip">SKIP AD &gt;&gt;</button></div></div>`],
  ['www.youjizz.com', `<div class="fluid_video_wrapper" id="fluid_video_wrapper_v">${video('ad')}<div class="ad_label">Ad</div><div class="skip_button" data-k="skip">\n  Skip \n </div></div>`],
  ['spankbang.com', `<div id="video_container" class="video-js">${video('ad')}<div class="vjs-overlay"><span>廣告</span></div><button data-k="skip">略過廣告</button></div>`],
];

(async () => {
  browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND'] });

  // ---- 1. 正片和播放器外面 ----
  const outside = `<div class="side"><span>廣告</span><span>Ad</span><div style="width:300px;height:100px">banner</div>
    <button data-k="out1">Skip</button><button data-k="out2">Skip Ad</button><div data-k="out3">跳過廣告</div><button data-k="out4">Skip menu</button></div>`;
  for (const [name, body] of [
    ['播放器有外框', `<div id="player">${video()}</div>${outside}`],
    ['影片和側欄包在同一塊', `<div class="content">${video()}${outside}<div style="height:900px"></div></div>`],
    ['影片直接放在 body', video() + outside],
  ]) {
    const { ctx, p, errors } = await open('www.pornhub.com', body);
    await play(p); await p.waitForTimeout(4000);
    const s = await state(p);
    ok(s.dur === 90 && !s.ended && s.at >= 3 && s.at <= 6, `${name}：90 秒短片播 4 秒後在 ${s.at} 秒`);
    ok(!s.clicks.length, `${name}：播放器外的按鈕點了 ${s.clicks.length} 個（${s.clicks}）`);
    ok(!errors.length, `${name}：沒有腳本錯誤 ${errors.join('; ')}`);
    await ctx.close();
  }

  // ---- 2. 9 個下載網站的廣告照樣跳過 ----
  for (const [host, body] of SITES) {
    const { ctx, p, errors } = await open(host, body);
    await play(p); await p.waitForTimeout(1500);
    const s = await state(p);
    ok(s.dur === 30 && s.at >= 29 && s.clicks.join() === 'skip' && !errors.length,
      `${host}：廣告跳到 ${s.at}／${s.dur} 秒，按了 [${s.clicks}] ${errors.join('; ')}`);
    await ctx.close();
  }

  // ---- 3. 播放器裡：按鈕要整句符合；之後才出現的也要按得到（影片沒在播也一樣）----
  {
    const { ctx, p } = await open('www.pornhub.com', `<div id="player">${video()}<div id="ov" style="display:none"><button data-k="late">Skip Ad</button></div></div>`);
    await p.evaluate(() => {
      for (const [k, h] of [['menu', 'Skip menu'], ['intro', 'Skip intro'], ['count', 'Skip in 5'], ['upsell', '跳過廣告升級'], ['ok1', 'Skip Ads'], ['ok2', '略过广告']]) {
        const d = document.createElement('div'); d.textContent = h; d.dataset.k = k; document.querySelector('#player').appendChild(d);
      }
      const a = document.createElement('a'); a.href = 'https://ads.example/x'; a.textContent = 'Skip'; a.dataset.k = 'fake'; document.querySelector('#player').appendChild(a);
    });
    await p.waitForTimeout(800);
    let c = (await state(p)).clicks.join();
    ok(c === 'ok1,ok2', `播放器裡只按整句的跳過廣告：按了 ${c}`);
    await p.evaluate(() => { document.querySelector('#ov').style.display = 'block'; });
    await p.waitForTimeout(800);
    c = (await state(p)).clicks.join();
    ok(c === 'late,ok1,ok2', `藏著的按鈕顯示出來之後有按：按了 ${c}`);
    await ctx.close();
  }

  // ---- 4. 正片的網址不跳（播放器裡剛好有「Ad」字樣）；同一個播放器換成廣告網址就照跳 ----
  {
    const { ctx, p } = await open('www.xvideos.com',
      `<script>var html5player = { setVideoUrlHigh() {}, setVideoTitle() {} }; html5player.setVideoUrlHigh('https://www.xvideos.com/main.wav');</script>
       <div id="html5video">${video()}<span>Ad</span></div>`);
    await play(p); await p.waitForTimeout(2500);
    let s = await state(p);
    ok(!s.ended && s.at < 6, `正片網址：播到 ${s.at}／${s.dur} 秒`);
    await p.evaluate(() => { const v = document.querySelector('video'); v.src = '/ad.wav'; v.play().catch(() => {}); });
    await p.waitForTimeout(1500);
    s = await state(p);
    ok(s.dur === 30 && s.at >= 29, `換成廣告網址：跳到 ${s.at}／${s.dur} 秒`);
    await ctx.close();
  }

  // ---- 5. 列表頁的負擔 ----
  const item = i => `<li><div class="w"><div><a href="/v?k=${i}"><img width=9 height=9></a><div><var>12:3${i % 10}</var></div></div><div><span><a href="/v?k=${i}">影片標題 ${i} 一二三四五六七</a></span></div><span>Ad</span></div></li>`;
  for (const [n, extra, name] of [[1000, '', '1000 項列表頁'], [5000, '', '5000 項列表頁'], [1000, '<div id="player"><video></video></div>', '1000 項＋播放器']]) {
    const { ctx, p } = await open('www.pornhub.com', `${extra}<ul>${Array.from({ length: n }, (_, i) => item(i)).join('')}</ul>`);
    await p.waitForTimeout(2500);
    const a = await p.evaluate(() => window.__n); await p.waitForTimeout(3000);
    const got = (await p.evaluate(() => window.__n)) - a;
    ok(got <= 100, `${name}：靜止時 3 秒讀版面文字 ${got} 次（上限 100）`);
    await ctx.close();
  }

  await browser.close();
  process.exit(fails ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
