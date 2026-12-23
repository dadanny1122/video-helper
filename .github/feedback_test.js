// 意見回饋測試（v1.49.0，docs/infra/04-意見回饋與回饋獎勵規格.md）
//   ① 字數規則：腳本、新介面、Worker 三份 FB-RULE 跟 .github/feedback/rule.js 一模一樣，cases.json 全對（Python 由 feedback_test.py 比）
//   ② Worker：/feedback 收到 → 轉 Discord（不會 @ 到人）→ 回簽好的代碼；字數不夠、灌水、重複、太長都擋；/回饋者 給身分組、同一組代碼不能給兩個人
// 用法：node .github/feedback_test.js
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const ROOT = path.join(__dirname, '..');
let fails = 0;
const ok = (c, m) => { console.log((c ? '✅ ' : '❌ ') + m); if (!c) fails++; };

const block = (src) => {
  const a = src.indexOf('// FB-RULE-START'), b = src.indexOf('// FB-RULE-END');
  return a < 0 || b < 0 ? null : src.slice(a, b).split('\n').map((l) => l.trim()).join('\n');
};
const ref = fs.readFileSync(path.join(__dirname, 'feedback', 'rule.js'), 'utf8');
for (const f of ['video-helper.user.js', 'webui/app.js', 'cloudflare/worker.js']) {
  ok(block(fs.readFileSync(path.join(ROOT, f), 'utf8')) === block(ref), `字數規則：${f} 跟共用版一模一樣`);
}
const R = new Function(ref + '\nreturn { fbRule, fbMask };')();
for (const c of JSON.parse(fs.readFileSync(path.join(__dirname, 'feedback', 'cases.json'), 'utf8'))) {
  const t = c.text === 'LONG' ? c.unit.repeat(c.repeat) : c.text;
  const r = R.fbRule(t);
  ok(r.cjk === c.cjk && r.words === c.words && r.ok === c.ok && r.too_long === !!c.too_long,
    `規則：「${t.slice(0, 24)}」→ 中 ${r.cjk}、英 ${r.words}、${r.ok ? '可以送' : '不能送'}`);
}
ok(R.fbMask('看 https://x.com/a?b=1 和 www.y.com/z 這裡') === '看 [網址已移除] 和 [網址已移除] 這裡', '網址會被刪掉');

// ---- Worker ----
(async () => {
  const mod = await import(path.join(ROOT, 'cloudflare', 'worker.js'));
  const worker = mod.default;
  const kv = new Map();
  const KV = {
    get: async (k, type) => { const v = kv.get(k); return v == null ? null : type === 'json' ? JSON.parse(v) : v; },
    put: async (k, v) => { kv.set(k, v); },
  };
  const sent = [], roles = [];
  globalThis.fetch = async (url, init = {}) => {
    if (String(url).startsWith('https://discord.test/webhook')) { sent.push(JSON.parse(init.body)); return new Response(null, { status: 204 }); }
    if (String(url).includes('/roles/')) { roles.push(url); rolesM.push([init.method, String(url).split('/').pop(), String(url).split('/')[8]]); return new Response(null, { status: 204 }); }
    return new Response('{}', { status: 404 });
  };
  // Discord 互動要驗簽章：測試自己產生一組「假 Discord」金鑰
  const dk = crypto.generateKeyPairSync('ed25519');
  const dpub = dk.publicKey.export({ format: 'der', type: 'spki' }).subarray(-32).toString('hex');
  const rolesM = [];
  const env = { FEEDBACK_KV: KV, DISCORD_FEEDBACK_WEBHOOK: 'https://discord.test/webhook/1', FEEDBACK_ROLE_ID: '999', GUILD_ID: 'g1',
    FEEDBACK_ROLE_SILVER: '888', FEEDBACK_ROLE_GOLD: '777', DISCORD_PROGRESS_WEBHOOK: 'https://discord.test/webhook/progress',
    DISCORD_PUBLIC_KEY: dpub, DISCORD_BOT_TOKEN: 'x' };
  const post = (body, ip = '1.2.3.4') => worker.fetch(new Request('https://w.test/feedback', { method: 'POST', body: JSON.stringify(body),
    headers: { 'CF-Connecting-IP': ip } }), env, { waitUntil() {} }).then(async (r) => ({ status: r.status, ...(await r.json()) }));
  const good = (n) => ({ kind: 'suggest', text: `第${n}則：這個工具很好用但是希望可以多一點功能 @everyone https://evil.example/x`, app: 'desktop', ver: '1.49.0', lang: 'zh' });

  const r1 = await post(good(1));
  ok(r1.status === 200 && r1.ok && /^VH1\./.test(r1.token), '送出成功、拿到代碼');
  const m = sent[0] || {};
  ok(m.allowed_mentions && Array.isArray(m.allowed_mentions.parse) && m.allowed_mentions.parse.length === 0, 'Discord 不會 @ 到任何人（@everyone 沒效）');
  ok(m.embeds && !/evil\.example/.test(m.embeds[0].description) && /\[網址已移除\]/.test(m.embeds[0].description), '網址被刪掉才貼到 Discord');
  ok(m.embeds && !/1\.2\.3\.4/.test(JSON.stringify(m)), 'Discord 看不到 IP');
  ok(![...kv.keys()].some((k) => k.includes('1.2.3.4')) && ![...kv.values()].some((v) => String(v).includes('1.2.3.4')), 'KV 裡沒有原本的 IP（只存雜湊）');
  // 代碼要能用公鑰驗
  const pub = (await (await worker.fetch(new Request('https://w.test/feedback/pubkey'), env, {})).json()).pub;
  const [, p, s] = r1.token.split('.');
  const key = crypto.createPublicKey({ key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), Buffer.from(pub, 'base64url')]), format: 'der', type: 'spki' });
  ok(crypto.verify(null, Buffer.from(p), key, Buffer.from(s, 'base64url')), '代碼用公鑰驗證通過（電腦版、腳本可以離線驗）');
  ok(r1.pub === pub, '回應附上公鑰');

  ok((await post({ ...good(9), text: '太短了' })).status === 400, '字數不夠 → 400');
  ok((await post({ ...good(9), text: '好'.repeat(40) })).status === 400, '一直重複同一個字 → 400');
  ok((await post({ ...good(9), text: '好用'.repeat(600) })).status === 400, '超過 1000 字 → 400');
  ok((await post({ ...good(9), kind: 'hack' })).status === 400, '類型不對 → 400');
  ok((await post(good(1))).status === 409, '一模一樣的內容 → 409（不收）');
  ok((await post(good(2))).status === 200 && (await post(good(3))).status === 200, '同一個人第 2、3 則可以');
  const r4 = await post(good(4));
  ok(r4.status === 429, '同一個人一小時第 4 則 → 429（每小時最多 3 則）');
  ok((await post(good(5), '5.6.7.8')).status === 200, '別人不受影響');
  ok(sent.length === 4, `Discord 總共收到 4 則（${sent.length}）`);
  ok((await worker.fetch(new Request('https://w.test/feedback', { method: 'POST', body: 'x'.repeat(9000) }), env, {})).status === 413, '太大的請求 → 413');
  const noEnv = await worker.fetch(new Request('https://w.test/feedback', { method: 'POST', body: JSON.stringify(good(7)) }), {}, {});
  ok(noEnv.status === 503, '還沒設定好 → 503');

  // /回饋者
  const interact = async (code, uid, name = 'feedback-role', perms = '0') => {
    const body = JSON.stringify({ type: 2, guild_id: 'g1', member: { user: { id: uid }, permissions: perms }, data: { name, options: [{ name: 'code', value: code }] } });
    const ts = '1700000000';
    const sig = crypto.sign(null, Buffer.from(ts + body), dk.privateKey).toString('hex');
    const r = await worker.fetch(new Request('https://w.test/', { method: 'POST', body, headers: { 'X-Signature-Ed25519': sig, 'X-Signature-Timestamp': ts } }), env, { waitUntil() {} });
    return (await r.json()).data.content;
  };
  ok(/你現在是 🥉/.test(await interact(r1.token, 'u1')) && roles[0].includes('/guilds/g1/members/u1/roles/999'), '/回饋者 真代碼 → 給銅牌身分組');
  ok(/已經用過/.test(await interact(r1.token, 'u1')), '同一個人再用同一組 → 不重複算');
  ok(/別人用過/.test(await interact(r1.token, 'u2')), '同一組代碼給別人用 → 拒絕');
  ok(/代碼不對/.test(await interact(r1.token.slice(0, -20) + (r1.token.at(-20) === 'B' ? 'C' : 'B') + r1.token.slice(-19), 'u3')), '改過的代碼 → 拒絕');
  ok(/代碼不對/.test(await interact('VH1.abc.def', 'u3')), '亂打 → 拒絕');

  // ---- 回饋等級（銅 1／銀 3／金 10，1 小時內只算 1 組）----
  const RealDate = Date; let shift = 0;
  globalThis.Date = class extends RealDate { constructor(...a) { if (a.length) super(...a); else super(RealDate.now() + shift); } static now() { return RealDate.now() + shift; } };
  const toks = [];
  for (let n = 0; n < 11; n++) {
    shift = (n + 1) * 2 * 3600 * 1000;           // 每組相差 2 小時
    const r = await post({ ...good(100 + n), text: `第${100 + n}則：希望可以多一點功能，這個工具真的很好用喔` }, `9.9.9.${n}`);
    toks.push(r.token);
  }
  const same = (await post({ ...good(200), text: '同一小時的另一則：希望下載可以再快一點，謝謝開發者' }, '9.9.8.1')).token;  // 跟 toks[10] 同一小時
  globalThis.Date = RealDate;
  ok(toks.every(Boolean) && same, '產生 12 組不同時間的代碼');
  rolesM.length = 0;
  await interact(toks[0], 'u9');
  ok(rolesM.some(([m, r, u]) => m === 'PUT' && r === '999' && u === 'u9'), '1 則 → 銅');
  await interact(toks[1], 'u9');
  rolesM.length = 0;
  const t3 = await interact(toks[2], 'u9');
  ok(/🥈/.test(t3) && rolesM.some(([m, r]) => m === 'PUT' && r === '888') && rolesM.some(([m, r]) => m === 'DELETE' && r === '999')
    && !rolesM.some(([m, r]) => m === 'PUT' && r !== '888'), '3 則 → 銀，拿掉銅（只留最高的）');
  for (let n = 3; n < 9; n++) await interact(toks[n], 'u9');
  rolesM.length = 0;
  const t10 = await interact(toks[9], 'u9');
  ok(/🥇/.test(t10) && /10 則/.test(t10) && rolesM.some(([m, r]) => m === 'PUT' && r === '777') && rolesM.some(([m, r]) => m === 'DELETE' && r === '888'), '10 則 → 金，拿掉銀');
  await interact(toks[10], 'u9');
  const tSame = await interact(same, 'u9');
  ok(/1 小時內只算 1 組/.test(tSame) && /11 則/.test(tSame), '同一小時的第二組不算（還是 11 則）');
  ok(/別人用過/.test(await interact(same, 'u8')), '不算的代碼也不能轉給別人');
  // /感謝
  sent.length = 0;
  const id6 = JSON.parse(Buffer.from(toks[0].split('.')[1], 'base64url')).id.slice(0, 6);
  ok(/只有伺服器管理員/.test(await interact('#' + id6, 'u1', 'thanks', '0')) && !sent.length, '/感謝：不是管理員 → 拒絕');
  ok(/已貼到/.test(await interact('#' + id6, 'admin', 'thanks', '32')) && sent[0] && sent[0].content.includes('<@u9>')
    && JSON.stringify(sent[0].allowed_mentions) === JSON.stringify({ users: ['u9'] }), '/感謝：管理員 → #進度 tag 兌換的人（只 tag 他）');
  ok(/匿名/.test(await interact('#abcdef', 'admin', 'thanks', '8')) && /匿名/.test(sent[1].content) && sent[1].allowed_mentions.users.length === 0, '/感謝：沒人兌換 → 寫匿名');
  ok(/6 個字/.test(await interact('hello', 'admin', 'thanks', '32')), '/感謝：編號格式不對 → 說明');

  // 電腦版（Python）也驗得過 Worker 簽的代碼
  const py = require('child_process').spawnSync(process.env.PYTHON || 'python3', ['-I', '-c',
    'import sys,json; sys.path.insert(0, sys.argv[1]); import vh_feedback as F; d=json.loads(sys.argv[2]); ' +
    // 改簽章中間的一個字。不能只把結尾換成 AA：約 6% 的簽章本來就是 AA 結尾，等於沒改（P6-1）
    't=d["t"]; bad=t[:-20] + ("B" if t[-20] != "B" else "C") + t[-19:]; ' +
    'print("OK" if F.verify_token(d["t"], d["p"]) and F.rewards([d["t"]], d["p"])["level"] == "bronze" and not F.verify_token(bad, d["p"]) else "BAD")',
    ROOT, JSON.stringify({ t: r1.token, p: pub })], { encoding: 'utf8' });
  ok(/OK/.test(py.stdout), '電腦版（Python）驗得過 Worker 的代碼、改過的不過' + (py.stderr ? '：' + py.stderr.slice(-200) : ''));

  console.log(fails ? `❌ ${fails} 項沒過` : '全部通過');
  process.exit(fails ? 1 : 0);
})().catch((e) => { console.log('❌ ' + (e.stack || e)); process.exit(1); });
