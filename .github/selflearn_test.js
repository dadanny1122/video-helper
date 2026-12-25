// 「自己學會」的測試（v3.31.0，docs/infra/09-自己學會.md）：網站改版時，播一部就學會影片放在哪
// 假網站、假影片、假 CDN，全部不連網，跑的是真的 video-helper.user.js。用法：node .github/selflearn_test.js video-helper.user.js
'use strict';
const fs = require('fs'), path = require('path');
const { chromium } = require('playwright');
const FILE = process.argv[2] || path.join(__dirname, '../video-helper.user.js');
const SRC = fs.readFileSync(FILE, 'utf8').replace(/\r\n/g, '\n');
let fails = 0, n = 0;
const ok = (c, m) => { n++; if (!c) fails++; console.log((c ? '✅ ' : '❌ ') + m); };
const J = JSON.stringify, attr = s => String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');

/* ---------- 假影片：每部有自己的編號、標題、權杖、長度 ---------- */
const video = i => {
  const num = 481230077 + i * 7919, id = ['ph', 'a', 'xhQ', 'k', 'zz'][i % 5] + (num * 31).toString(36);
  const v = { i, num, id, dur: 600 + i * 37, title: `秘密標題${i}號影片`, hs: i % 4 === 3 ? [720, 480, 240] : [1080, 720, 480, 240], tok: 'tK9' + (num * 977).toString(36) + 'q8Zr1Lm4Xw7Yb2' };
  v.path = `/v${num % 100}/${num}`;
  v.url = (host, f) => `https://${host}${v.path}/${f}?validfrom=1798000000&validto=1798010000&hash=${v.tok}`;
  return v;
};
const V = [...Array(8)].map((_, i) => video(i));
const REL = [...Array(3)].map((_, i) => video(40 + i));                    // 相關影片：長得一樣，但不是這部
const all = [...V, ...REL], MANY = [...REL, ...V.slice(0, 4)];
const media = dur => '#EXTM3U\n#EXT-X-TARGETDURATION:10\n' + [...Array(Math.ceil(dur / 10))].map((_, i, a) => `#EXTINF:${i === a.length - 1 ? dur - 10 * (a.length - 1) : 10},\nseg${i}.ts`).join('\n') + '\n#EXT-X-ENDLIST\n';
const master = (v, hs) => '#EXTM3U\n' + hs.map(h => `#EXT-X-STREAM-INF:BANDWIDTH=${h * 2000},RESOLUTION=${Math.round(h * 16 / 9)}x${h}\nindex-${h}.m3u8?hash=${v.tok}`).join('\n') + '\n';
function mp4(dur, h) {
  const b = Buffer.alloc(400);
  b.writeUInt32BE(24, 0); b.write('ftypisom', 4); b.writeUInt32BE(300, 24); b.write('moov', 28);
  b.writeUInt32BE(108, 32); b.write('mvhd', 36); b.writeUInt32BE(1000, 52); b.writeUInt32BE(Math.round(dur * 1000), 56);
  b.writeUInt32BE(92, 150); b.write('tkhd', 154); b.writeUInt32BE(h << 16, 158 + 80);
  return b;
}
// 假 CDN：權杖不對就 403
function cdn(u) {
  const v = all.find(x => u.pathname.startsWith(x.path + '/'));
  if (!v) return null;
  if (u.searchParams.get('hash') !== v.tok) return { status: 403, body: 'no' };
  const f = u.pathname.slice(v.path.length + 1), m = /(\d+)/.exec(f);
  if (f === 'master.m3u8') return { body: master(v, v.hs) };
  if (/^\d+p\/master\.m3u8$/.test(f)) return { body: master(v, [+m[1]]) };           // Pornhub：一種畫質一份總表
  if (/index-\d+\.m3u8$/.test(f)) return { body: media(v.dur) };
  if (/\.mp4$/.test(f)) return { type: 'video/mp4', body: mp4(v.dur, +m[1]) };
  return null;
}

/* ---------- 假網站：A＝現在的寫法、B＝改版後 ---------- */
// page：放在網頁裡的資料；start：按播放時播放器做的事（回傳要播的網址）
const PLAYER = `
  window.__play = async (u, dur, h) => {
    const v = document.getElementById('main'), set = o => { for (const k in o) Object.defineProperty(v, k, { configurable: true, get: () => o[k] }); };
    if (/m3u8/.test(u)) {
      let t = await (await fetch(u)).text(), b = u;
      if (/STREAM-INF/.test(t)) { b = new URL(t.split('\\n').find(l => l && l[0] !== '#'), u).href; t = await (await fetch(b)).text(); }
      set({ currentSrc: 'blob:https://x/1' });
    } else set({ currentSrc: u });
    set({ duration: dur, videoHeight: h, videoWidth: Math.round(h * 16 / 9), currentTime: 3, paused: false });
  };`;
const j = f => async (u, v) => ({ type: 'application/json', body: J(f(v, u)) });
const FORMS = {
  Pornhub: {
    host: 'www.pornhub.com', cdn: 'ev-h.phncdn.com', url: v => `/view_video.php?viewkey=${v.id}`,
    A: { page: v => `<script>var flashvars_${v.num} = ${J({ video_title: v.title, video_duration: v.dur, mediaDefinitions: [...v.hs.map(h => ({ format: 'hls', quality: String(h), videoUrl: v.url('ev-h.phncdn.com', h + 'p/master.m3u8') })), { format: 'mp4', quality: [], videoUrl: `https://www.pornhub.com/video/get_media?s=${v.tok}&v=${v.num}` }] })};</script>`,
      start: v => `Object.entries(window).find(([k])=>k.startsWith('flashvars_'))[1].mediaDefinitions[0].videoUrl`, api: { '/video/get_media': j(v => v.hs.map(h => ({ format: 'mp4', quality: String(h), videoUrl: v.url('ev-h.phncdn.com', h + '.mp4') }))) } },
    B: { page: v => `<script>window.__PLAYER__ = ${J({ video: { name: v.title, sources: { hls: Object.fromEntries(v.hs.map(h => [h + 'p', { src: v.url('ev-h.phncdn.com', h + 'p/master.m3u8') }])) } } })};</script>`, start: () => `Object.values(__PLAYER__.video.sources.hls)[0].src` },
  },
  XVideos: {
    host: 'www.xvideos.com', cdn: 'cdn77.xvideos-cdn.com', url: v => `/video.${v.id}/some_slug_${v.i}`,
    A: { page: v => `<script>html5player.setVideoTitle('${v.title}');html5player.setVideoUrlLow('${v.url('cdn77.xvideos-cdn.com', '240.mp4')}');html5player.setVideoHLS('${v.url('cdn77.xvideos-cdn.com', 'master.m3u8')}');</script>`, pre: 'window.html5player={setVideoTitle(){},setVideoUrlLow(){},setVideoHLS(u){window.__h=u}};', start: () => `__h` },
    B: { page: v => `<div id="xv-player" data-config="${attr(J({ t: v.title, files: { hls: v.url('cdn77.xvideos-cdn.com', 'master.m3u8') } }))}"></div>`, start: () => `JSON.parse(document.getElementById('xv-player').dataset.config).files.hls` },
    // 真實網站測到的（2026-12-25）：總表在腳本開始看之前就載完，按播放時只看得到其中一種畫質的清單
    P: { page: v => `<div id="xv-player" data-config="${attr(J({ t: v.title, files: { hls: v.url('cdn77.xvideos-cdn.com', 'master.m3u8') } }))}"></div><script>window.__m=fetch(JSON.parse(document.getElementById('xv-player').dataset.config).files.hls).then(async r=>new URL((await r.text()).split('\\n').find(l=>l&&l[0]!=='#'),r.url).href)</script>`, start: () => `await __m` },
  },
  YouPorn: {
    host: 'www.youporn.com', cdn: 'ev-ph.ypncdn.com', url: v => `/watch/${v.num}/slug/`,
    A: { page: v => `<script>window.page_params={video:{"playervars":{"mediaDefinitions": [{"format":"mp4","videoUrl":"https:\\/\\/www.youporn.com\\/media\\/mp4\\/?s=${v.tok}&v=${v.num}"}]}}};</script>`,
      start: v => `(await (await fetch(page_params.video.playervars.mediaDefinitions[0].videoUrl)).json())[0].videoUrl`, api: { '/media/mp4/': j(v => v.hs.map(h => ({ format: 'mp4', quality: String(h), videoUrl: v.url('ev-ph.ypncdn.com', h + '.mp4') }))) } },
    // 改版後：播放時才去要，而且頁面一開始就先要了三部「相關影片」，網址長得一模一樣
    B: { page: v => `<script id="__NEXT_DATA__" type="application/json">${J({ props: { watch: { id: v.num, title: v.title } } })}</script><script>[${REL.map(r => r.num)}].forEach(i=>fetch('/api/v2/streams/'+i));</script>`,
      start: v => `(await (await fetch('/api/v2/streams/'+JSON.parse(__NEXT_DATA__.textContent).props.watch.id)).json()).data.streams[0].file`, api: { '/api/v2/streams/': j(v => ({ data: { streams: v.hs.map(h => ({ label: h + 'p', file: v.url('ev-ph.ypncdn.com', h + '.mp4') })) } })) } },
  },
  YouJizz: {
    host: 'www.youjizz.com', cdn: 'cdne.youjizz.com', url: v => `/videos/slug-${v.num}.html`,
    A: { page: v => `<script>var dataEncodings = ${J(v.hs.map(h => ({ quality: String(h), filename: v.url('cdne.youjizz.com', h + '.mp4').slice(6) })))};</script>`, start: () => `'https:'+dataEncodings[0].filename` },
    B: { page: v => `<script>var playerCfg = {title:'${v.title}',enc:{${v.hs.map(h => `res${h}:{file:'${v.url('cdne.youjizz.com', h + '.mp4')}',type:'mp4'}`).join(',')}}};</script>`, start: () => `Object.values(playerCfg.enc)[0].file` },
    // 同一頁有好幾部影片的資料。C：用影片編號當鍵；D：排成清單，這部影片每次在不同位置
    C: { page: v => `<script>window.__data = ${J({ byId: Object.fromEntries(MANY.map(x => [x.num, { title: x.title, hls: x.url('cdne.youjizz.com', 'master.m3u8') }])) })};</script>`, start: v => `__data.byId['${v.num}'].hls` },
    D: { page: v => `<script>window.__data = ${J({ items: MANY.map((_, i) => MANY[(i + v.i * 2) % MANY.length]).map(x => ({ id: x.num, title: x.title, hls: x.url('cdne.youjizz.com', 'master.m3u8') })) })};</script>`, start: v => `__data.items.find(x=>x.id===${v.num}).hls` },
    // E：好幾部影片排在一起，沒寫編號也沒寫畫質
    E: { page: v => `<script>window.__data = ${J({ items: MANY.map((_, i) => MANY[(i + v.i * 2) % MANY.length]).map(x => ({ f: x.url('cdne.youjizz.com', '480.mp4') })) })};</script>`, start: v => `__data.items[${(MANY.indexOf(v) - v.i * 2 + 2 * MANY.length) % MANY.length}].f` },
  },
  SpankBang: {
    host: 'spankbang.com', cdn: 'vdownload.sb-cd.com', url: v => `/${v.id}/video/slug`,
    A: { page: v => `<script>var stream_data = {${v.hs.map(h => `'${h}p': ['${v.url('vdownload.sb-cd.com', h + '.mp4')}']`).join(', ')}, 'm3u8': [], 'length': ${v.dur}};</script>`, start: () => `Object.values(stream_data)[0][0]` },
    B: { page: v => `<script type="application/json" id="player-data">${J({ v: { t: v.title, st: v.hs.map(h => ({ h, u: v.url('vdownload.sb-cd.com', h + '.mp4') })) } })}</script>`, start: () => `JSON.parse(document.getElementById('player-data').textContent).v.st[0].u` },
  },
  // 只擋廣告的網站：不可以有這個功能
  Eporner: { host: 'www.eporner.com', cdn: 'cdn.eporner.com', url: v => `/video-${v.id}/slug/`,
    B: { page: v => `<script>window.__d=${J({ f: { a: v.url('cdn.eporner.com', '480.mp4') } })}</script>`, start: () => `__d.f.a` } },
  xHamster: {
    host: 'xhamster.com', cdn: 'video-nss.xhcdn.com', url: v => `/videos/slug-${v.id}`,
    // 網站換了沒人會解的加密：只有播放器知道
    A: { page: v => `<script>window.initials=${J({ videoModel: { title: v.title, id: v.num }, xplayerSettings: { sources: { hls: { h264: { url: '63' + Buffer.from(v.url('video-nss.xhcdn.com', 'master.m3u8')).map(b => b ^ 0x5a).toString('hex') } } } } })};</script>`,
      start: () => `(()=>{const h=initials.xplayerSettings.sources.hls.h264.url.slice(2);let o='';for(let i=0;i<h.length;i+=2)o+=String.fromCharCode(parseInt(h.substr(i,2),16)^0x5a);return o;})()` },
    // 真實網站測到的：網址是加密的，但 <link rel=preload> 裡有一份沒加密的
    C: { page: v => `<link rel="preload" as="fetch" href="${attr(v.url('video-nss.xhcdn.com', 'master.m3u8'))}">`, start: () => `document.querySelector('link').href` },
  },
};
const html = (f, v, o) => `<!doctype html><html><head><meta charset="utf-8"><title>${v.title} - site</title>${o.dur === false ? '' : `<meta property="video:duration" content="${o.dur || v.dur}">`}<script>${f.pre || ''}${PLAYER}
  window.go = async () => __play(${f.start(v)}, ${v.dur}, ${v.hs[0]});
  window.ad = () => { const v = document.getElementById('ad'); for (const [k, x] of Object.entries({ currentSrc: 'https://ads.example.com/ad.mp4', duration: 30, currentTime: 5, paused: false, videoHeight: 720, videoWidth: 1280 })) Object.defineProperty(v, k, { get: () => x }); };
  </script></head><body><h1>${v.title}</h1>${f.page(v)}<video id="ad"></video><video id="main"></video></body></html>`;

/* ---------- 開一個瀏覽器分頁，裝上測試腳本 ---------- */
let browser;
async function world(src, { also = '' } = {}) {
  const ctx = await browser.newContext({ locale: 'zh-TW' }), store = {}, sent = [], errors = [];
  let site = null, opt = {}, mark = 0;
  const serve = async (url, from, headers = {}) => {
    const u = new URL(url);
    sent.push({ url, from, headers });
    if (site && u.hostname === site.f.host) {
      for (const k in site.form.api || {}) if (u.pathname.startsWith(k)) {
        const v = all.find(x => url.includes(String(x.num)));
        return v ? site.form.api[k](u, v) : { status: 404, body: '' };
      }
      const v = opt.path === u.pathname ? V[0] : all.find(x => site.f.url(x) === u.pathname + u.search);
      if (v && opt.gone) return { type: 'text/html; charset=utf-8', body: '<!doctype html><title>x</title><body>這部影片下架了</body>' };
      if (v) return { type: 'text/html; charset=utf-8', body: html(site.form, v, opt) };
      return { status: 404, body: '' };
    }
    return cdn(u) || { status: 404, body: '' };
  };
  await ctx.route('**/*', async r => {
    const a = await serve(r.request().url(), 'page');
    r.fulfill({ status: a.status || 200, contentType: a.type || 'application/vnd.apple.mpegurl', headers: { 'access-control-allow-origin': '*' }, body: a.body });
  });
  await ctx.exposeFunction('__gm', async (url, headers) => { const a = await serve(url, 'gm', headers); return { status: a.status || 200, body: Buffer.from(a.body).toString('base64') }; });
  await ctx.exposeFunction('__set', (k, v) => { store[k] = v; });
  const p = await ctx.newPage();
  p.on('pageerror', e => errors.push(String(e)));
  await p.exposeFunction('__store', () => store);
  const open = async (name, form, v, o = {}) => {
    const f = FORMS[name];
    site = { f, form: f[form] }; opt = o; mark = sent.length;
    await p.goto('about:blank');
    if (open.id) await open.id.dispose();
    open.id = await p.addInitScript(`(() => { if (location.protocol === 'about:') return; const S = ${J(store)}; window.__menu = {}; window.__clip = '';
      window.GM_getValue = (k, d) => k in S ? JSON.parse(JSON.stringify(S[k])) : d;
      window.GM_setValue = (k, v) => { S[k] = JSON.parse(JSON.stringify(v)); window.__set(k, S[k]); };
      window.GM_registerMenuCommand = (n, f) => { window.__menu[n] = f; }; window.GM_setClipboard = t => { window.__clip = t; };
      window.GM_info = { script: { version: 't' }, scriptHandler: 'Violentmonkey' }; window.unsafeWindow = window; window.GM_download = () => {};
      window.GM_xmlhttpRequest = o => { let stop = false; window.__gm(o.url, o.headers || {}).then(r => { if (stop) return; const b = Uint8Array.from(atob(r.body), c => c.charCodeAt(0)); o.onload && o.onload({ status: r.status, response: o.responseType === 'arraybuffer' ? b.buffer : new TextDecoder().decode(b), responseText: '', responseHeaders: '' }); }, () => o.onerror && o.onerror({})); return { abort() { stop = true; } }; };
    })();\nif (location.protocol !== 'about:') { ${also}\n;${src}\n}`);
    await p.goto(`https://${f.host}${o.path || f.url(v)}`);
  };
  const btn = () => p.evaluate(() => { const b = [...document.querySelectorAll('.vh-ui div')].find(x => x.textContent === '⬇ 下載'); return !!b; });
  const until = async (f, ms = 15000) => { for (const t = Date.now(); Date.now() - t < ms;) { if (await f()) return true; await p.waitForTimeout(100); } return false; };
  // 打開下載面板，回傳列出來的畫質，和這段時間去讀了哪些影片網址
  const text = () => p.evaluate(() => { const b = [...document.querySelectorAll('.vh-ui div')].find(x => x.textContent === '⬇ 下載'); return b ? b.nextElementSibling.innerText : ''; });
  const list = async (want = /\d+p|先按播放|找畫質/) => {
    if (!await until(btn, 14000)) return { rows: [], text: '', urls: [] };
    if (!await text() ) await p.evaluate(() => [...document.querySelectorAll('.vh-ui div')].find(x => x.textContent === '⬇ 下載').click());
    await until(async () => want.test(await text()) && !/讀取各畫質/.test(await text()));
    await p.waitForTimeout(200);
    const t = await text();
    return { text: t, rows: (t.match(/^.*?(\d+p|找畫質) ?（/gm) || []).map(x => /(\d+p|找畫質)/.exec(x)[1]), urls: sent.slice(mark).filter(x => x.from === 'gm' && /\/v\d+\//.test(x.url)).map(x => x.url) };
  };
  // 真的按第一個畫質下載，看它去抓哪一部
  const grab = async () => { const at = sent.length; await p.evaluate(() => { window.confirm = () => true; [...document.querySelectorAll('.vh-ui b')].find(x => /^\d+p$/.test(x.textContent)).click(); });
    const f = () => sent.slice(at).filter(x => x.from === 'gm' && /\/v\d+\//.test(x.url)).map(x => x.url); await until(() => f().length > 1); return f(); };
  const play = async () => { await p.evaluate(() => window.go()); };
  return { ctx, p, store, sent, errors, open, list, play, until, text, btn, grab, sl: k => store['sl_' + k] };
}
const own = (urls, v) => urls.length > 0 && urls.every(u => u.includes(String(v.num)));
const names = v => v.hs.map(h => h + 'p').join();

(async () => {
  browser = await chromium.launch({ executablePath: process.env.CHROME || undefined, args: ['--no-sandbox'] });

  const jobs = [], job = f => jobs.push(f);           // 各段互不相干，四個一起跑
  // 1. 網站正常：完全不介入
  for (const name of ['Pornhub', 'XVideos', 'YouPorn', 'YouJizz', 'SpankBang']) job(async () => {
    const w = await world(SRC); await w.open(name, 'A', V[0]);
    const a = await w.list(); await w.play(); await w.p.waitForTimeout(1800);
    ok(a.rows.length >= 3 && !/🧠/.test(a.text) && !w.sl(name), `${name} 正常：照原本的方法列出 ${a.rows.length} 種畫質，沒有學、沒有存任何東西`);
    await w.ctx.close();
  });

  // 2. 網站改版：第 1 部先播就列得出來，第 2 部起不用播
  for (const name of ['Pornhub', 'XVideos', 'YouPorn', 'YouJizz', 'SpankBang']) job(async () => {
    const w = await world(SRC); await w.open(name, 'B', V[0]);
    const a = await w.list();
    ok(/先按播放/.test(a.text), `${name} 改版後第 1 部：請你先按播放`);
    await w.play();
    const okList = await w.until(async () => /\d+p ?（/.test(await w.text()));
    const b = await w.list(/\d+p ?（/);
    ok(okList && b.rows.join() === names(V[0]), `${name} 播了之後自己列出來（${b.rows}）`);
    let good = 0;
    for (const v of [V[1], V[3]]) { await w.open(name, 'B', v); const c = await w.list(/\d+p ?（/); if (c.rows.join() === names(v) && own(c.urls, v) && /🧠/.test(c.text)) good++; else console.log('   ', name, v.i, c); }
    ok(good === 2, `${name} 換 2 部：還沒播就列出全部畫質，而且都是那一部的（${good}/2）`);
    const kept = J(w.store) + await w.p.evaluate(() => JSON.stringify({ ...localStorage }));
    ok(!all.some(v => kept.includes(String(v.num)) || kept.includes(v.id) || kept.includes(v.tok) || kept.includes(v.title)) && !(await w.p.evaluate(() => Object.keys(localStorage).some(k => /sl_/.test(k)))), `${name} 存下來的沒有影片編號、標題、權杖，網站也讀不到規則`);
    await w.open(name, 'A', V[2]); const d = await w.list();
    ok(!/🧠/.test(d.text) && d.rows.length >= 3 && !w.sl(name).on, `${name} 網站恢復：自動回到原本的方法`);
    ok(!w.errors.length, `${name} 沒有程式錯誤 ${w.errors.slice(0, 1)}`);
    await w.ctx.close();
  });

  job(async () => {
    const w = await world(SRC); await w.open('XVideos', 'P', V[0]); await w.list(); await w.play(); await w.until(async () => /\d+p ?（/.test(await w.text()));
    const a = await w.list(/\d+p ?（/); await w.open('XVideos', 'P', V[1]); const c = await w.list(/\d+p ?（/);
    ok(a.rows.join() === names(V[0]) && c.rows.join() === names(V[1]) && own(c.urls, V[1]), `總表比腳本早載完：第 1 部也列得出全部畫質（${a.rows}），第 2 部不用播（${c.rows}）`);
    await w.ctx.close();
  });

  // 3. xHamster 的加密解不開：從 <link> 學到，第 2 部不用播
  job(async () => {
    const w = await world(SRC); await w.open('xHamster', 'C', V[0]); await w.list(); await w.play(); await w.until(async () => /\d+p ?（/.test(await w.text()));
    await w.open('xHamster', 'C', V[1]); const c = await w.list(/\d+p ?（/);
    ok(c.rows.join() === names(V[1]) && own(c.urls, V[1]), `xHamster 第 2 部：還沒播就列出來（${c.rows}）`);
    await w.ctx.close();
  });

  // 4. 學錯的規則：播放後發現，換成對的；錯兩次就不再用
  job(async () => {
    const w = await world(SRC); await w.open('YouJizz', 'C', V[0], { dur: false }); await w.list(); await w.play(); await w.until(async () => /\d+p ?（/.test(await w.text()));
    const evil = () => { const r = JSON.parse(J(w.sl('YouJizz'))); r.rules = r.rules.slice(0, 1).map(x => ({ ...x, p: x.p.map(k => typeof k === 'object' ? String(V[3].num) : k), not: -1 })); w.store.sl_YouJizz = r; };   // 改成永遠指到第 4 部
    for (const [i, v] of [[1, V[1]], [2, V[2]]]) {
      evil(); await w.open('YouJizz', 'C', v, { dur: false });
      const a = await w.list(/\d+p ?（/); const before = own(a.urls, V[3]);
      await w.play(); await w.until(() => (w.sl('YouJizz') || {}).bad === i); await w.p.waitForTimeout(1500);
      const last = await w.grab();
      ok(before && w.sl('YouJizz').bad === i && own(last, v), `規則指到別部影片（第 ${i} 次）：播放後發現，清單換成對的`);
    }
    ok(!w.sl('YouJizz').rules, '錯兩次：不再用學的規則');
    await w.open('YouJizz', 'C', V[0], { dur: false }); const z = await w.list();
    ok(/先按播放/.test(z.text), '之後每一部都請你先播');
    await w.ctx.close();
  });

  // 5. 好幾部影片排在一起、沒寫是哪部：不亂給
  job(async () => {
    const w = await world(SRC); await w.open('YouJizz', 'E', V[3], { dur: false }); await w.list(); await w.play(); await w.until(async () => /\d+p ?（/.test(await w.text()));
    await w.open('YouJizz', 'E', V[1], { dur: false }); const a = await w.list();
    ok(/先按播放/.test(a.text), '分不出是哪一部：請你先播，不亂給');
    await w.ctx.close();
  });

  // 6. 不該動的時候不動
  job(async () => {
    const w = await world(SRC); await w.open('Eporner', 'B', V[0]); await w.play(); await w.p.waitForTimeout(2500);
    ok(!await w.btn() && !Object.keys(w.store).some(k => /^sl_/.test(k)), '只擋廣告的網站：沒有下載、也沒有學');
    await w.ctx.close();
    const x = await world(SRC); await x.open('Pornhub', 'B', V[0], { gone: true }); await x.p.waitForTimeout(2500);
    ok(!await x.btn(), '影片下架的網頁：不會冒出下載按鈕');
    await x.ctx.close();
    const l = await world(SRC); await l.open('XVideos', 'B', V[0], { path: '/videos-i-like' }); await l.play(); await l.p.waitForTimeout(2500);
    ok(!await l.btn() && !l.sl('XVideos'), '列表頁（/videos-i-like）：不會被當成影片頁');
    await l.ctx.close();
    const y = await world(SRC); y.store.settings = { selfLearn: false }; await y.open('Pornhub', 'B', V[0]); await y.play(); await y.p.waitForTimeout(2500);
    ok(!await y.btn() && !y.sl('Pornhub'), '開關關掉：跟以前一樣，什麼都不做');
    await y.ctx.close();
  });

  // 7. 反過來：拿掉保護，測試真的會失敗
  job(async () => {
    const cut = (a, b) => { if (SRC.split(a).length !== 2) throw new Error('找不到要拿掉的那一行：' + a.slice(0, 50)); return SRC.replace(a, () => b); };
    const w = await world(cut("if (ds.some(d => !d || Math.abs(d - ds[0]) > 1.5)) continue;", ''));
    await w.open('YouJizz', 'E', V[3], { dur: false }); await w.list(); await w.play(); await w.until(async () => !!(w.sl('YouJizz') || {}).rules);
    await w.open('YouJizz', 'E', V[1], { dur: false }); const a = await w.list();
    ok(!/先按播放/.test(a.text), '（反向）不查長度 → 真的會拿好幾部影片來列');
    await w.ctx.close();
    const x = await world(cut('const only = (ks, a) => ks.length === 1 ? a[ks[0]] : undefined;', 'const only = (ks, a) => a[ks[0]];').replace("for (const [id, v] of ids) if (k.includes(v)) {", "for (const [id, v] of []) {"));
    await x.open('YouJizz', 'C', V[3], { dur: false }); await x.list(); await x.play(); await x.until(async () => !!(x.sl('YouJizz') || {}).rules);
    await x.open('YouJizz', 'C', V[1], { dur: false }); const b = await x.list();
    ok(b.urls.length && !own(b.urls, V[1]), '（反向）不認影片編號 → 真的會拿到別部影片');
    await x.ctx.close();
  });
  job(async () => {
    const cut = (a, b) => { if (SRC.split(a).length !== 2) throw new Error('找不到要拿掉的那一行：' + a.slice(0, 50)); return SRC.replace(a, () => b); };
    const w = await world(cut("given.length ? await check(given, T) : ''", "given.length ? 'ok' : ''"));
    await w.open('YouJizz', 'C', V[0], { dur: false }); await w.list(); await w.play(); await w.until(async () => /\d+p ?（/.test(await w.text()));
    const r = JSON.parse(J(w.sl('YouJizz'))); r.rules = r.rules.slice(0, 1).map(x => ({ ...x, p: x.p.map(k => typeof k === 'object' ? String(V[3].num) : k), not: -1 })); w.store.sl_YouJizz = r;
    await w.open('YouJizz', 'C', V[1], { dur: false }); await w.list(/\d+p ?（/); await w.play(); await w.p.waitForTimeout(3500);
    ok(own(await w.grab(), V[3]), '（反向）播放後不核對 → 真的會一直給別部影片');
    await w.ctx.close();
    const x = await world(cut("if (src.list.some(x => x.url && x.kind !== 'page')) {", 'if (false) {'));
    await x.open('Pornhub', 'A', V[0]); await x.list();
    ok(!!x.sl('Pornhub'), '（反向）不分好壞都學 → 正常的網站也會被動到');
    await x.ctx.close();
  });
  const work = async () => { for (let f; (f = jobs.shift());) await f().catch(e => ok(false, '測試本身出錯：' + String(e.stack).slice(0, 400))); };
  await Promise.all([work(), work(), work(), work()]);
  await browser.close();
  console.log(fails ? `❌ ${n} 項裡 ${fails} 項沒過` : `✅ ${n} 項全部通過`);
  process.exit(fails ? 1 : 0);
})().catch(e => { console.log('❌ ' + e.stack); process.exit(1); });
