/* U5 자체 추정 청산 분포 패널 — 렌더 계약(브라우저 불필요, node vm 만 사용).
 *
 * 파이썬 쪽 계약 테스트(tests/test_crypto_desk.py)는 shell.html 에 어떤 문자열이 있는지를 잠그고,
 * 이 하니스는 그 문자열들이 실제로 "무엇을 그리는지"를 잠근다 — 세 상태(이력 없음 / 산출 거부 /
 * 정상 면) 각각에서 화면이 빈칸을 이름으로 부르는지, 가정 표와 채점표가 나오는지, 저장된 문자열이
 * 이스케이프되는지. 패널이 추정을 실제 청산처럼 보이게 만드는 경로가 전부 여기서 막힌다.
 *
 *   node tests/desk_liquidation_estimate_harness.cjs
 */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const shell = process.env.DESK_SHELL
  || path.join(path.resolve(__dirname, '..'), 'scripts/ops/desk/shell.html');
const html = fs.readFileSync(shell, 'utf8');
const start = html.indexOf('function liquidationEstimateNote()');
const end = html.indexOf('function drawSourceHeatmap');
assert.ok(start > 0 && end > start, 'liquidationEstimateNote() not found in the shell');

// The shell's own helpers, restated minimally so the renderer runs without booting the page.
const prelude = `
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isNum=v=>v!=null&&Number.isFinite(Number(v));
const num=(v,d)=>isNum(v)?Number(v).toFixed(d):'미산출';
const fmtDeskTime=v=>v?String(v).slice(0,16).replace('T',' '):'미확인';
let lastLiquidationEstimate=null;
`;
const context = vm.createContext({});
new vm.Script(
  prelude + html.slice(start, end)
  + '\nthis.render=(e)=>{lastLiquidationEstimate=e;return liquidationEstimateNote();};'
).runInContext(context);
const render = context.render;

// 1) 이력이 없으면 빈칸이 아니라 "왜 없는지"가 뜬다.
const absent = render(null);
assert.match(absent, /자체 추정 이력 미확인/);

// 2) 산출을 거부했으면 사유가 화면에 있고, 숫자를 지어내지 않는다.
const refused = render({
  schema: 'desk_liquidation_estimate.v1', symbol: 'BTCUSDT', status: 'refused',
  estimate_reason: 'maintenance_bracket_table_missing',
  not_a_ledger: '추정치입니다. 실제 청산 원장이 아니며 공급자 모델도 아닙니다.',
});
assert.match(refused, /maintenance_bracket_table_missing/);
assert.match(refused, /기본값으로 대체하지 않습니다/);

// 3) 정상 면이면 가정 표 + 지평별 채점 + 표본 분모 경고가 전부 나온다.
const full = render({
  schema: 'desk_liquidation_estimate.v1', symbol: 'BTCUSDT', status: 'estimated',
  decision_at: '2026-09-13T12:00:00+00:00', cell_count: 63, assumption_count: 3,
  assumptions: [
    {path: 'leverage_prior.version', value: 'engineering_prior_v1_major'},
    {path: 'maintenance_bracket.basis', value: 'unverified_flat_single_tier'},
    {path: 'policy.decay.half_life_seconds', value: 28800},
  ],
  evaluation_summary: [{horizon_seconds: 3600, scored: 4, with_prints: 3,
                        capture_ratio_mean: 0.2513, prints_observed_total: 11}],
  not_a_ledger: '추정치입니다. 실제 청산 원장이 아니며 공급자 모델도 아닙니다.',
  denominator_note: '실현 비교 분모는 바이낸스 표본 스트림입니다(심볼당 1초 최대 1건).',
});
for (const needle of ['가정 3개', 'engineering_prior_v1_major', 'policy.decay.half_life_seconds',
                      '1시간 지평', '25.1%', '(n=3)', '전체 청산량 대비 비율이 아닙니다',
                      '실제 청산 원장이 아니']) {
  assert.ok(full.includes(needle), '패널에 없음: ' + needle);
}
assert.ok(full.includes('<table>') && full.includes('<details'), '가정은 접힌 표로 나와야 한다');

// 4) 저장소에서 온 문자열은 마크업이 아니라 텍스트다.
const hostile = render({
  schema: 'desk_liquidation_estimate.v1', symbol: 'BTCUSDT', status: 'estimated',
  decision_at: '2026-09-13T12:00:00+00:00', cell_count: 1, assumption_count: 1,
  assumptions: [{path: '<img src=x onerror=alert(1)>', value: '"><script>bad()</script>'}],
  evaluation_summary: [], not_a_ledger: 'x', denominator_note: 'y',
});
assert.ok(!hostile.includes('<img src=x') && !hostile.includes('<script>bad'),
          '저장 문자열은 이스케이프되어야 한다');

console.log('desk liquidation-estimate panel: 4/4 render contracts OK');
