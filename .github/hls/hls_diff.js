// 差異測試的腳本端：stdin 收 [{kind,text,base}]，用腳本裡真正的 parseMaster／parseMedia 跑，stdout 回結果
'use strict';
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const from = src.indexOf('  function absUrl('), to = src.indexOf('  // 畫質總表 → 最高畫質的片段清單');
if (from < 0 || to < from) throw new Error('腳本裡找不到 absUrl～parseMedia');
const ctx = vm.createContext({ URL });
vm.runInContext(src.slice(from, to), ctx);
const out = JSON.parse(fs.readFileSync(0, 'utf8')).map(c => {
  try { return ctx[c.kind === 'master' ? 'parseMaster' : 'parseMedia'](c.text, c.base); } catch (e) { return { error: String(e.message) }; }
});
process.stdout.write(JSON.stringify(out));
