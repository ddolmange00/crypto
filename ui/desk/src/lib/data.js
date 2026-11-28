// 데스크 데이터: 피드 스냅샷(/api/v1/feed — 히스토리·파생, 5분 주기) + readmodel 축(/api/v1/rm — 실시간, 1분 컷).
// 화면은 시안과 같은 모양의 객체 D를 읽는다. 없는 값은 null로 두고 0으로 바꾸지 않는다.
export const SYMS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB'];
const e8 = (v) => (v == null ? null : Number(v) / 1e8);

async function json(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${url} ${r.status}`);
  return r.json();
}

export async function axis(name) {
  const rows = [];
  let meta = null;
  // Matches the surface's declared row budget; exceeding it is an explicit refusal.
  for (let page = 0; page < 250; page++) {
    const d = await json(`/api/v1/rm/${name}?page=${page}&size=200${meta ? `&gen=${meta.gen}` : ''}`);
    if (!Array.isArray(d.rows) || !Number.isSafeInteger(d.total) || d.total < 0 || d.total > 50000
        || d.page !== page || d.size !== 200 || !Number.isSafeInteger(d.gen)
        || !Number.isSafeInteger(d.as_of) || !d.ledger_ref || !d.policy_fingerprint) throw new Error(`${name}: invalid page contract`);
    if (meta && ['gen', 'as_of', 'total', 'ledger_ref', 'policy_fingerprint', 'state'].some(k => d[k] !== meta[k])) throw new Error(`${name}: generation changed`);
    meta ||= { as_of: d.as_of, state: d.state, gen: d.gen, total: d.total,
      ledger_ref: d.ledger_ref, policy_fingerprint: d.policy_fingerprint, reason_codes: d.reason_codes };
    rows.push(...d.rows);
    if (rows.length > d.total || (rows.length < d.total && d.rows.length !== 200)) throw new Error(`${name}: incomplete page`);
    if (rows.length === d.total) {
      if (new Set(rows.map(r => r.key)).size !== rows.length || rows.some(r => typeof r.key !== 'string')) throw new Error(`${name}: duplicate/missing row identity`);
      return { ...meta, rows };
    }
  }
  throw new Error(`${name}: row budget exceeded`);
}

const NAMES = ['assets', 'map', 'derivs', 'interpretation', 'capital', 'campaigns', 'orders', 'cardbook', 'whynot', 'health', 'capability'];

// 지금 가동 섀도우 = BTC 묶음 계좌(10-30 00:00 KST~, 정민님 10-29): 지지 눌림 롱 + 돌파 롱 + 20일 신저가 숏 · 5배 · 증거금 20 %(scripts/ops/crypto_shadow_mix.py).
// 계좌·포지션·대기 주문·체결·성적을 5분마다 데스크 피드 shadow_mix/{book,model,commander}.json 에 쓴다. 홈·자동매매·기록이 이것만 읽는다(커널 축 아님).
export const ENGINE_FEED = 'shadow_mix';
async function loadEngine(D) {
  const got = await Promise.allSettled(['book', 'model', 'commander'].map((n) => json(`/api/v1/feed/${ENGINE_FEED}/${n}.json`)));
  const bad = got.slice(0, 2).find((r) => r.status === 'rejected');
  D.eng = bad ? { error: String(bad.reason), book: null, model: null, cmd: null }
    : { error: null, book: got[0].value, model: got[1].value, cmd: got[2].status === 'fulfilled' ? got[2].value : null };
}
export async function readDecisionBundle() {
  let failure;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      // Drain the entire attempt before retrying; failed pages must not leave
      // overlapping requests from earlier attempts consuming the surface budget.
      const settled = await Promise.allSettled(NAMES.map(axis));
      const failed = settled.find(r => r.status === 'rejected');
      if (failed) throw failed.reason;
      const got = settled.map(r => r.value);
      const economic = got.filter((_, i) => NAMES[i] !== 'health');
      if (economic.some(a => ['as_of', 'ledger_ref', 'policy_fingerprint'].some(k => a[k] !== economic[0][k]))) throw new Error('engine axes changed during read');
      return Object.fromEntries(NAMES.map((n, i) => [n, got[i]]));
    } catch (error) { failure = error; }
  }
  throw failure;
}

async function loadFeed(D) {
  const [market, ...syms] = await Promise.all([json('/api/v1/feed/market.json'), ...SYMS.map((s) => json(`/api/v1/feed/sym/${s}.json`))]);
  D.feedAt = market.at;
  for (const k of ['fear_greed', 'stablecoin', 'us_daily', 'dvol_btc', 'opt', 'alt', 'macro', 'packages']) D[k] = market[k];
  D.calendar = market.macro ? market.macro.up.map((u) => [u.t, u.kind]) : [];
  SYMS.forEach((s, i) => {
    const f = syms[i];
    const cur = D.symbols[s] || {};
    D.symbols[s] = Object.assign(cur, {
      digits: f.digits, lakeEnd: f.lake_end, feedM1: f.m1, m15: f.m15, h1: f.h1, h4: f.h4, d1long: f.d1long, cvd: f.cvd, oi: f.oi, funding: f.funding, lsr: f.lsr,
      hier: { strong: f.strong, short: f.short, refs: f.refs, vp: f.vp, n_engine_near: 0 },
    });
  });
}

// View strength (engine v60 D-48, map.v1 columns 27~35): the highest member TF, member counts per TF
// (MO1·W1·D1·H4·H1, highest first) and per producer (swing pivots · period levels · volume nodes).
// Generations before v60 have no strength columns: every field is null and `members` is null.
const count = v => v == null || !Number.isFinite(Number(v)) ? null : Number(v);
const MEMBER_TFS = [['MO1', 'members_mo1'], ['W1', 'members_w1'], ['D1', 'members_d1'], ['H4', 'members_h4'], ['H1', 'members_h1'], ['M15', 'members_m15']];
export function viewStrength(r) {
  const known = MEMBER_TFS.filter(([, k]) => count(r[k]) != null);
  return { topTf: r.top_tf ?? null, members: known.length ? known.map(([tf, k]) => [tf, count(r[k])]).filter(([, n]) => n > 0) : null,
    pivots: count(r.swing_pivots), periodLevels: count(r.period_levels), volumeNodes: count(r.volume_nodes) };
}
const levelIdOf = viewId => { try { return JSON.parse(viewId).level_id ?? null; } catch { return null; } };

// TF-specific views carry distinct geometry and lifecycle even when their level_id matches.
// Map rows without `kind` come from generations before the trend rows: they are views.
// `level_id` is the identity expected to survive map revisions (`sub_index` may change).
export function engineLevels(rows, s) {
  return rows.filter(r => r.symbol === s && (r.kind ?? 'VIEW') === 'VIEW' && r.lo_e8 != null && r.hi_e8 != null)
    .map(r => ({ key: r.key, view_id: r.view_id, levelId: levelIdOf(r.view_id), tf: r.tf, lo: e8(r.lo_e8), hi: e8(r.hi_e8),
      grade: r.grade ?? null, blocking: r.blocking ?? null, phase: r.phase ?? null,
      relative_position: r.relative_position ?? null, source_ref: r.source_ref, strength: viewStrength(r) }))
    .sort((a, b) => a.lo - b.lo || a.key.localeCompare(b.key));
}

// D-70 indicator overlay views (map rows `OVERLAY_<LINE>`, e.g. OVERLAY_EMA20): never blocking, never a
// target — an IND_PULLBACK card anchors on one (cardbook `anchor_line` = the same <LINE>).
export function engineOverlays(rows, s) {
  return rows.filter(r => r.symbol === s && String(r.kind || '').startsWith('OVERLAY_') && r.lo_e8 != null && r.hi_e8 != null)
    .map(r => ({ key: r.key, tf: r.tf, line: String(r.kind).slice(8), lo: e8(r.lo_e8), hi: e8(r.hi_e8) }))
    .sort((a, b) => a.lo - b.lo || a.key.localeCompare(b.key));
}

// Engine trend facts per scenario lane (H1·H4): the lane's last native observation as projected.
// No rows = the runtime that wrote this generation does not project trend yet.
export function engineTrend(rows, s) {
  return rows.filter(r => r.symbol === s && r.kind === 'TREND')
    .map(r => ({ tf: r.tf, status: r.status ?? 'MISSING', reason: r.reason ?? null,
      direction: r.direction ?? null, health: r.health ?? null, maturity: r.maturity ?? null, hazard: r.hazard ?? null,
      mapBias: r.map_bias ?? null, mapBiasSource: r.map_bias_source ?? null, flow: r.flow ?? null, nearMajor: r.near_major ?? null,
      roomUp: e8(r.room_up_atr_e8), roomDown: e8(r.room_down_atr_e8), at: r.available_at_us ?? null, validUntil: r.valid_until_us ?? null }))
    .sort((a, b) => String(a.tf).localeCompare(String(b.tf)));
}

function liveFromDerivs(rows, s) {
  const dv = rows.filter((r) => r.symbol === s);
  const pick = {};
  dv.forEach((r) => { pick[r.kind] = r; });
  const v = (k, f) => (pick[k] && pick[k][f] != null ? e8(pick[k][f]) : null);
  return {
    live: {
      oi: v('OPEN_INTEREST', 'value_e8'), funding_pct: pick.FUNDING_RATE && pick.FUNDING_RATE.rate_e8 != null ? e8(pick.FUNDING_RATE.rate_e8) * 100 : null,
      lsr: v('POSITIONING', 'value_e8'), top_lsr: v('POSITIONING', 'secondary_e8'), hl_oi: v('HYPERLIQUID_OI', 'value_e8'), gex: v('GEX', 'value_e8'),
      call_wall: v('CALL_WALL', 'price_e8'), put_wall: v('PUT_WALL', 'price_e8'),
      trades: dv.filter((r) => r.kind === 'TRADE_MINUTE').map((r) => [Math.floor(r.source_at_us / 1e6), e8(r.taker_buy_e8), e8(r.taker_sell_e8)]).sort((a, b) => a[0] - b[0]).slice(-60),
    },
    liq: dv.filter((r) => r.kind === 'LIQ_BUCKET').map((r) => [e8(r.lo_e8), e8(r.hi_e8), e8(r.long_liq_e8) || 0, e8(r.short_liq_e8) || 0]),
    bookState: pick.BOOK_UNAVAILABLE ? pick.BOOK_UNAVAILABLE.reason || 'BOOK_UNAVAILABLE' : null,
  };
}

export async function refreshLive(D) {
  let A;
  try {
    A = await readDecisionBundle();
    D.liveError = null;
    D.liveAt = Date.now();
  } catch (error) {
    D.liveError = String(error);
    A = Object.fromEntries(NAMES.map(n => [n, { ...(D.rm[n] || { rows: [], state: 'UNAVAILABLE' }), error: D.liveError }]));
  }
  D.rm = A;
  D.control = await json('/api/v1/control').catch(() => null);
  await loadEngine(D);
  for (const s of SYMS) {
    const S = D.symbols[s];
    const bars = A.assets.rows.filter((r) => r.symbol === s && r.kind === 'BAR' && r.tf === 'M1' && r.open_e8)
      .map((r) => [Math.floor(r.open_time_us / 1e6), e8(r.open_e8), e8(r.high_e8), e8(r.low_e8), e8(r.close_e8), e8(r.volume_e8) || 0]);
    const m = new Map((S.feedM1 || []).map((r) => [r[0], r]));
    bars.forEach((r) => m.set(r[0], r));
    S.m1 = [...m.values()].sort((a, b) => a[0] - b[0]);
    const sum = A.assets.rows.find((r) => r.symbol === s && r.kind === 'SUMMARY');
    S.price = sum && sum.price_e8 ? e8(sum.price_e8) : S.m1.length ? S.m1[S.m1.length - 1][4] : null;
    S.priceBasis = sum?.price_basis ?? 'DESK_FEED';
    S.priceAt = sum?.price_as_of_us ?? null;
    S.levels = engineLevels(A.map.rows, s);
    S.overlays = engineOverlays(A.map.rows, s);
    S.trend = engineTrend(A.map.rows, s);
    Object.assign(S, liveFromDerivs(A.derivs.rows, s));
    if (S.hier) S.hier.n_engine_near = S.levels.filter((z) => S.price && z.lo < S.price * 1.03 && z.hi > S.price * 0.97).length;
  }
  return D;
}

export async function loadDesk() {
  const D = { symbols: {}, rm: {}, control: null, eng: null };
  await loadFeed(D);
  await refreshLive(D);
  D.reloadFeed = () => loadFeed(D);
  return D;
}
