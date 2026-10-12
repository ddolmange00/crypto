import assert from 'node:assert/strict';
import test from 'node:test';
import { axis, readDecisionBundle, refreshLive, engineLevels, engineTrend, SYMS } from '../../ui/desk/src/lib/data.js';
import { readScenarioCards, readScenarioState, readScenarioEvaluations } from '../../ui/desk/src/lib/scenario-projection.js';

const page = (url, total = 0, changes = {}) => {
  const u = new URL(url, 'http://fixture');
  const index = Number(u.searchParams.get('page'));
  return { page: index, size: 200, total, gen: 7, as_of: 1000000, state: total ? 'READY' : 'EMPTY',
    ledger_ref: 'run:7:hash', policy_fingerprint: 'policy',
    rows: Array.from({ length: Math.min(200, Math.max(0, total - index * 200)) }, (_, i) => ({ key: String(index * 200 + i) })), ...changes };
};
const reply = body => ({ ok: true, json: async () => body });

test('all 8,201 rows are read with one generation and duplicate keys are refused', async () => {
  const requests = [];
  globalThis.fetch = async url => { requests.push(url); return reply(page(url, 8201)); };
  assert.equal((await axis('map')).rows.length, 8201);
  assert.equal(requests.length, 42);
  assert.ok(requests.slice(1).every(url => url.endsWith('&gen=7')));
  globalThis.fetch = async url => reply(page(url, 201, url.includes('page=1') ? { rows: [{ key: '0' }] } : {}));
  await assert.rejects(axis('map'), /duplicate/);
});

test('a changed generation or missing page cannot be reported as a full axis', async () => {
  globalThis.fetch = async url => reply(page(url, 201, url.includes('page=1') ? { gen: 8 } : {}));
  await assert.rejects(axis('map'), /generation changed/);
  globalThis.fetch = async url => reply(page(url, 201, { rows: [] }));
  await assert.rejects(axis('map'), /incomplete/);
});

test('economic axes share one cut; independently refreshed heartbeat generation is allowed', async () => {
  globalThis.fetch = async url => reply(page(url, 0, url.includes('/health?') ? { gen: 999 } : {}));
  assert.equal((await readDecisionBundle()).health.gen, 999);
  globalThis.fetch = async url => reply(page(url, 0, url.includes('/map?') ? { ledger_ref: 'another-cut' } : {}));
  await assert.rejects(readDecisionBundle(), /axes changed/);
});

test('failure retains original rows and their last successful time and reports unavailable', async () => {
  const D = { symbols: Object.fromEntries(SYMS.map(s => [s, { feedM1: [], levels: [] }])), rm: {}, liveAt: 123 };
  globalThis.fetch = async url => url.includes('/control') ? reply({}) : reply(page(url));
  await refreshLive(D);
  const confirmed = D.liveAt;
  D.rm.cardbook.rows = [{ key: 'native', kind: 'SUMMARY', symbol: 'BTC', card_id: 'native' }];
  globalThis.fetch = async () => { throw new Error('offline'); };
  await refreshLive(D);
  assert.equal(D.liveAt, confirmed);
  assert.equal(D.rm.cardbook.rows[0].key, 'native');
  assert.match(readScenarioState(D.rm, 'BTC'), /조회 실패/);
});

test('same level in H1 and H4 preserves two view geometries, phase and blocking truth', () => {
  const rows = [
    { key: 'h1', symbol: 'BTC', view_id: '{"level_id":"same"}', tf: 'H1', lo_e8: '100000000', hi_e8: '200000000', phase: 'Held', blocking: false, grade: 'Minor' },
    { key: 'h4', symbol: 'BTC', view_id: '{"level_id":"same"}', tf: 'H4', lo_e8: '90000000', hi_e8: '210000000', phase: 'Break', blocking: true, grade: 'Major' },
  ];
  const levels = engineLevels(rows, 'BTC');
  assert.equal(levels.length, 2);
  assert.deepEqual(levels.find(z => z.tf === 'H1'), { key: 'h1', view_id: rows[0].view_id, tf: 'H1', lo: 1, hi: 2, phase: 'Held', blocking: false, grade: 'Minor', relative_position: null, source_ref: undefined });
  assert.equal(engineLevels([{ ...rows[0], blocking: undefined }], 'BTC')[0].blocking, null);
});

test('trend rows stay out of the level views and keep the lane facts, times and status as projected', () => {
  const rows = [
    { key: 'v', symbol: 'BTC', tf: 'H1', lo_e8: '100000000', hi_e8: '200000000', kind: 'VIEW' },
    { key: 'old', symbol: 'BTC', tf: 'H4', lo_e8: '90000000', hi_e8: '210000000' },
    { key: 'BTC:H4:TREND', symbol: 'BTC', tf: 'H4', kind: 'TREND', status: 'STALE', reason: 'LANE_CLOSE_OVERDUE', direction: 'Range', health: 'Healthy', maturity: 'Mid', hazard: 'Low',
      map_bias: 'Up', map_bias_source: 'D1', flow: 'Range', near_major: false, room_up_atr_e8: '240000000', room_down_atr_e8: null, available_at_us: 10, valid_until_us: 20 },
    { key: 'BTC:H1:TREND', symbol: 'BTC', tf: 'H1', kind: 'TREND', status: 'MISSING', reason: 'NO_LANE_CLOSE_SINCE_START' },
    { key: 'ETH:H1:TREND', symbol: 'ETH', tf: 'H1', kind: 'TREND', status: 'READY', direction: 'Up' },
  ];
  assert.deepEqual(engineLevels(rows, 'BTC').map(z => z.key), ['old', 'v']);  // sorted by price; kind null = view
  const trend = engineTrend(rows, 'BTC');
  assert.deepEqual(trend.map(t => [t.tf, t.status]), [['H1', 'MISSING'], ['H4', 'STALE']]);
  assert.equal(trend[0].direction, null);
  assert.deepEqual({ ...trend[1] }, { tf: 'H4', status: 'STALE', reason: 'LANE_CLOSE_OVERDUE', direction: 'Range', health: 'Healthy', maturity: 'Mid', hazard: 'Low',
    mapBias: 'Up', mapBiasSource: 'D1', flow: 'Range', nearMajor: false, roomUp: 2.4, roomDown: null, at: 10, validUntil: 20 });
  assert.deepEqual(engineTrend(rows.slice(0, 2), 'BTC'), []);
});

test('native plans keep prices, net room, lifecycle and pin despite a conflicting desk price', () => {
  const row = { key: 'card', kind: 'SUMMARY', symbol: 'BTC', card_id: 'card', side: 'Long', tf: 'H1', variant: 'SbS', status: 'Watching', card_revision: 3,
    package_id: 'MAJOR', package_version: '1.2.3', entry_e8: '10000000000', thesis_e8: '9500000000', emergency_e8: '9400000000',
    t1_e8: '11000000000', t2_e8: '12000000000', net_room_e8: '123000000', entry_allowed: false };
  const rm = { cardbook: { ...page('/cardbook'), rows: [row] }, whynot: { rows: [] } };
  for (const price of [82, 83000]) {
    const [card] = readScenarioCards(rm, 'BTC', price);
    assert.equal(card.entry, 100);
    assert.equal(card.stop, 95);
    assert.equal(card.t1, 110);
    assert.equal(card.r, 1.23);
    assert.equal(card.status, 'Watching');
    assert.equal(card.package, 'MAJOR 1.2.3');
    assert.equal(card.entryAllowed, false);
  }
  rm.cardbook.rows = [];
  assert.deepEqual(readScenarioCards(rm, 'BTC', 82), []);
  assert.match(readScenarioState(rm, 'BTC'), /카드 0개/);
});

test('zero cards retain actual earlier evaluation and distinguish common refusal from package eligibility', () => {
  const common = { symbol: 'BTC', tf: 'H1', at_us: 1000000, evaluation_ref: 'original-evaluation', plan_scope: 'LAST_SCENARIO_EVALUATION' };
  const rows = [
    { ...common, key: 'summary', kind: 'SCENARIO_EVALUATION', evaluation_state: 'OBSERVED', reason: 'CREATION_REFUSED', created_count: 0, omitted: 0 },
    { ...common, key: 'refusal', candidate_ref: 'refusal', kind: 'CREATION_REFUSAL', reason: 'PACKAGE_ROOM_FAIL', net_room_e8: '120000000' },
    { ...common, key: 'package', candidate_ref: 'package', kind: 'CREATION_PACKAGE', package_id: 'EXACT', package_version: '1.2.3', evaluation_state: 'ELIGIBLE' },
    { ...common, key: 'atom', candidate_ref: 'package', kind: 'CREATION_ATOM', reference: 'native-input', truth: 'Unknown', issue: 'Missing' },
    { key: 'lifetime', kind: 'FUNNEL_COUNTER', reason: 'ROOM_FAIL', count: 9000 },
  ];
  const rm = { cardbook: { rows: [], state: 'EMPTY' }, whynot: { rows, as_of: 999000000, state: 'READY' } };
  const [evaluation] = readScenarioEvaluations(rm, 'BTC');
  assert.equal(evaluation.native.at_us, 1000000);
  assert.equal(evaluation.candidates.length, 2);
  assert.equal(evaluation.candidates[1].atoms[0].issue, 'Missing');
  assert.equal(evaluation.candidates[1].entry_allowed, undefined);
  assert.deepEqual(readScenarioCards(rm, 'BTC', 83000), []);
  assert.deepEqual(readScenarioEvaluations(rm, 'ETH'), []);
  assert.match(readScenarioState(rm, 'BTC'), /최근 H1\/H4/);
  rows[0].omitted = 3;
  assert.match(readScenarioState(rm, 'BTC'), /일부만/);
  rows[0].evaluation_state = 'INPUTS_UNAVAILABLE';
  rows[0].issue = 'MissingViews';
  assert.match(readScenarioState(rm, 'BTC'), /필수 입력 부족/);
  rm.whynot.error = 'offline';
  assert.equal(readScenarioEvaluations(rm, 'BTC')[0].stale, true);
  assert.match(readScenarioState(rm, 'BTC'), /조회 실패/);
});
