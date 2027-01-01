// HLS（m3u8）解析測試：直接從腳本裡拿出 parseMaster／parseMedia／resolveMedia 來跑固定的假資料（.github/hls/cases.json）
// 用法：node .github/hls_test.js video-helper.user.js
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const src = fs.readFileSync(process.argv[2] || 'video-helper.user.js', 'utf8');

// 從腳本裡找出某個函式的完整原始碼（數大括號，跳過字串和正規表示式裡的括號）
function grab(name) {
  const m = new RegExp(`(?:async )?function ${name}\\s*\\(`).exec(src);
  if (!m) throw new Error('腳本裡找不到 ' + name);
  let i = src.indexOf('{', m.index), depth = 0, q = null;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (q) { if (c === '\\') j++; else if (c === q) q = null; continue; }
    if (c === "'" || c === '"' || c === '`') { q = c; continue; }
    if (c === '/' && src[j + 1] === '/') { j = src.indexOf('\n', j); continue; }
    if (c === '/' && /[(,=:!&|?{};]\s*$/.test(src.slice(Math.max(0, j - 20), j))) {   // 正規表示式
      for (j++; j < src.length && src[j] !== '/'; j++) { if (src[j] === '\\') j++; else if (src[j] === '[') { while (src[++j] !== ']') if (src[j] === '\\') j++; } }
      continue;
    }
    if (c === '{') depth++;
    if (c === '}' && --depth === 0) return src.slice(m.index, j + 1);
  }
  throw new Error(name + ' 的括號沒對上');
}

const files = {};
const ctx = { URL, files, fetched: [], getData: async (u) => { await new Promise(r => setImmediate(r)); ctx.fetched.push(u); if (!(u in files)) throw new Error('404 ' + u); return files[u]; } };
vm.createContext(ctx);
for (const f of ['absUrl', 'parseMaster', 'parseMedia', 'resolveMedia', 'badSegment', 'downloadHls']) vm.runInContext(grab(f), ctx);

const cases = JSON.parse(fs.readFileSync(path.join(__dirname, 'hls', 'cases.json'), 'utf8'));
let bad = 0;
const plain = x => JSON.parse(JSON.stringify(x));
for (const c of cases) {
  try {
    if (c.kind === 'master') {
      const got = plain(ctx.parseMaster(c.text, c.base)).map(v => { const o = { height: v.height, bw: v.bw, url: v.url }; if (v.audio) o.audio = v.audio; return o; });
      assert.deepStrictEqual(got.sort((a, b) => a.height - b.height), c.expect);
    } else {
      const got = plain(ctx.parseMedia(c.text, c.base));
      assert.deepStrictEqual({ segs: got.segs, dur: got.dur, init: got.init, encrypted: got.encrypted, byterange: !!got.byterange, ended: got.ended }, c.expect);
    }
    console.log('✔', c.name);
  } catch (e) {
    bad++;
    console.log(`::error title=HLS 解析::${c.name}：${e.message.split('\n').slice(0, 6).join(' ')}`);
  }
}

// resolveMedia：選最高畫質、空的總表、自己指自己（不能無限繞）
(async () => {
  const B = 'https://cdn.example.com/m.m3u8';
  const checks = [
    ['選最高畫質、帶頻寬', async () => {
      files[B] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1x360\nlow.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=9,RESOLUTION=1x1080\nhi.m3u8\n';
      files['https://cdn.example.com/hi.m3u8'] = '#EXTM3U\n#EXTINF:2,\n1.ts\n';
      const r = await ctx.resolveMedia(B);
      assert.strictEqual(r.segs[0], 'https://cdn.example.com/1.ts');
      assert.strictEqual(r.bw, 9);
    }],
    ['畫質總表是空的 → 清楚的錯誤（不是 TypeError）', async () => {
      files[B] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n';
      await assert.rejects(ctx.resolveMedia(B), e => !(e instanceof TypeError) && /畫質/.test(e.message));
    }],
    ['總表指向自己 → 停下來（不會無限繞）', async () => {
      files[B] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1x720\nm.m3u8\n';
      await assert.rejects(ctx.resolveMedia(B), e => /層|太多/.test(e.message));
    }],
    ['聲音另外放 → 標記出來', async () => {
      files[B] = '#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",URI="au.m3u8"\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1x720,AUDIO="a"\nv.m3u8\n';
      files['https://cdn.example.com/v.m3u8'] = '#EXTM3U\n#EXTINF:2,\n1.ts\n';
      const r = await ctx.resolveMedia(B);
      assert.strictEqual(r.audio, 'https://cdn.example.com/au.m3u8');
    }],
  ];
  // 下載流程（downloadHls）：遇到不支援的情況要在抓任何片段之前就停，錯誤訊息要講清楚
  const M = 'https://cdn.example.com/media.m3u8';
  const stop = (name, playlist, re, src = {}) => [name, async () => {
    files[M] = playlist;
    ctx.fetched.length = 0;
    await assert.rejects(ctx.downloadHls({ url: M, ...src }, 'x', () => {}, () => {}), e => re.test(e.message));
    assert.deepStrictEqual(ctx.fetched.filter(u => !/\.m3u8/.test(u)), [], '不應該抓任何片段');
  }];
  checks.push(
    stop('有加密 → 停下、說「加密」、沒抓片段', '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="k.key"\n#EXTINF:4,\n0.ts\n', /加密/),
    stop('SAMPLE-AES 也算加密', '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="k"\n#EXTINF:4,\n0.ts\n', /加密/),
    stop('BYTERANGE → 停下、叫你送到電腦版', '#EXTM3U\n#EXTINF:4,\n#EXT-X-BYTERANGE:10@0\nall.ts\n', /送到電腦版/),
    stop('聲音另外放 → 停下、叫你送到電腦版', '#EXTM3U\n#EXTINF:4,\n0.ts\n', /聲音/, { audio: 'https://cdn.example.com/au.m3u8' }),
    stop('沒有片段 → 停下', '#EXTM3U\n#EXT-X-ENDLIST\n', /找不到影片片段/),
  );
  // v3.30.0：抓片段的過程壞掉（等待時間縮短成 1/200）
  const seg = i => { const b = new Uint8Array(400); b[0] = 0x47; b[1] = i; return b.buffer; };
  const run = (n, get) => {
    const st = { n: 0, saved: null, prog: [] };
    ctx.setTimeout = (f, ms) => setTimeout(f, ms / 200);
    ctx.tsToMp4 = () => null; ctx.saveBlob = p => { st.saved = p; };
    ctx.getData = async u => { st.n++; await new Promise(r => setTimeout(r, 2)); return get(+/(\d+)\.ts/.exec(u)[1], u, st); };
    st.src = (q = '') => ({ ended: true, segs: Array.from({ length: n }, (_, i) => `https://cdn.example.com/${i}.ts${q}`) });
    st.go = s => ctx.downloadHls(s, 'x', d => st.prog.push(d), () => {});
    return st;
  };
  const whole = (st, n) => { assert.strictEqual(st.saved.length, n); st.saved.forEach((b, i) => assert.strictEqual(b[1], i, `第 ${i} 段順序不對`)); };
  checks.push(
    ['有一段救不回來 → 全部停，不會在背後繼續抓', async () => {
      const st = run(100, i => { if (i === 10) throw new Error('HTTP 403'); return seg(i); });
      await assert.rejects(st.go({ media: st.src() }), e => /第 11 段/.test(e.message) && /再按一次/.test(e.message));
      const at = st.n; await new Promise(r => setTimeout(r, 120));
      assert.ok(st.n - at <= 5, `停了之後又抓了 ${st.n - at} 段`);
      assert.strictEqual(st.saved, null);
    }],
    ['再按一次（網址換過）→ 只抓缺的，順序正確', async () => {
      let broken = true;
      const st = run(60, i => { if (broken && i >= 40) throw new Error('HTTP 403'); return seg(i); });
      const s = { media: st.src('?e=1') };
      await assert.rejects(st.go(s));
      assert.strictEqual(s.media, null, '要重新讀清單');
      broken = false; st.n = 0; s.media = st.src('?e=2');
      await st.go(s);
      whole(st, 60);
      assert.ok(st.n <= 26, `只該抓缺的，卻抓了 ${st.n} 段`);
      assert.strictEqual(s._got, null, '完成後要放掉記憶體');
    }],
    ['同一個畫質換成另一部影片 → 不會接到舊的', async () => {
      let broken = true;
      const st = run(20, i => { if (broken && i === 19) throw new Error('x'); return seg(i); });
      const s = { media: st.src() };
      await assert.rejects(st.go(s));
      broken = false; st.n = 0;
      s.media = { ended: true, segs: Array.from({ length: 20 }, (_, i) => `https://cdn.example.com/other/${i}.ts`) };
      await st.go(s);
      assert.strictEqual(st.n, 20);
    }],
    ['狀態 200 但內容是網頁 → 不算成功', async () => {
      const st = run(20, i => i === 5 ? new TextEncoder().encode('\n<!doctype html>error').buffer : seg(i));
      await assert.rejects(st.go({ media: st.src() }), e => /第 6 段/.test(e.message));
      assert.strictEqual(st.saved, null);
    }],
    ['空的片段 → 不算成功', async () => {
      const st = run(5, i => i === 2 ? new ArrayBuffer(0) : seg(i));
      await assert.rejects(st.go({ media: st.src() }));
    }],
    ['偶爾失敗 → 自己重試，結果完整', async () => {
      const miss = {};
      const st = run(40, i => { miss[i] = (miss[i] || 0) + 1; if (i % 7 === 0 && miss[i] < 4) throw new Error('斷線'); return seg(i); });
      await st.go({ media: st.src() });
      whole(st, 40);
      assert.strictEqual(st.prog[st.prog.length - 1], 40);
    }],
    ['每一段網址只差在參數（認不出來）→ 照樣能下載，但不接續', async () => {
      const st = run(10, (i, u) => seg(+/n=(\d+)/.exec(u)[1]));
      const s = { media: { ended: true, segs: Array.from({ length: 10 }, (_, i) => `https://cdn.example.com/0.ts?n=${i}`) } };
      await st.go(s);
      whole(st, 10);
    }],
  );
  // 沒有結束標記（直播或清單還沒完整）：一律先停下來問；使用者選「仍要下載」才抓
  const open2 = '#EXTM3U\n#EXTINF:4,\n0.ts\n#EXTINF:4,\n1.ts\n';
  const noEnd = (name, playlist, src, anyway, want) => [name, async () => {
    const st = run(2, i => seg(i));
    const get = ctx.getData;
    ctx.getData = async (u, k) => k === 'text' ? playlist : get(u, k);
    const go = ctx.downloadHls({ url: M, ...src }, 'x', () => {}, () => {}, anyway);
    if (want) { await go; whole(st, want); } else {
      await assert.rejects(go, e => e.noEnd === true && /直播，或清單還沒完整/.test(e.message));
      assert.strictEqual(st.n, 0, '不應該抓任何片段');
      assert.strictEqual(st.saved, null);
    }
  }];
  checks.push(
    noEnd('沒有結束標記 → 先問，不抓片段', open2, {}, undefined, 0),
    noEnd('沒有結束標記（清單是估大小時先讀好的）→ 一樣先問', open2, { media: { ended: false, segs: ['https://cdn.example.com/0.ts'] } }, undefined, 0),
    noEnd('選了「仍要下載」→ 照清單裡有的下載', open2, {}, true, 2),
    noEnd('有結束標記 → 不問，照舊下載', open2 + '#EXT-X-ENDLIST\n', {}, undefined, 2),
  );
  for (const [name, fn] of checks) {
    try { await Promise.race([fn(), new Promise((_, no) => setTimeout(() => no(new Error('超過 2 秒沒結束（可能無限繞圈）')), 2000))]); console.log('✔', name); } catch (e) { bad++; console.log(`::error title=HLS 解析::${name}：${e.message}`); }
  }
  console.log(bad ? `${bad} 個沒過` : `全部 ${cases.length + checks.length} 個都過`);
  process.exit(bad ? 1 : 0);
})();
