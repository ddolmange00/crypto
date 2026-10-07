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
  for (let page = 0; page < 40; page++) {
    const d = await json(`/api/v1/rm/${name}?page=${page}&size=200`);
    meta = meta || { as_of: d.as_of, state: d.state, gen: d.gen, total: d.total };
    rows.push(...d.rows);
    if (!d.rows.length || rows.length >= d.total) break;
  }
  return { ...meta, rows };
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

// 엔진 지도 뷰를 레벨 단위로 합친다(같은 level_id의 하위 뷰 = 한 구역). readmodel 지도에는 등급·차단 표시가 없어 grade = null.
function engineLevels(rows, s) {
  const out = new Map();
  rows.filter((r) => r.symbol === s && r.lo_e8 && r.hi_e8).forEach((r) => {
    let id = r.key;
    try { id = JSON.parse(r.view_id).level_id; } catch { /* key 그대로 */ }
    const lo = e8(r.lo_e8), hi = e8(r.hi_e8), z = out.get(id);
    if (!z) out.set(id, { tf: r.tf, lo, hi, grade: null, blocking: true, phase: r.phase });
    else { z.lo = Math.min(z.lo, lo); z.hi = Math.max(z.hi, hi); if (z.tf !== r.tf) z.tf = 'H1+H4'; }
  });
  return [...out.values()].sort((a, b) => a.lo - b.lo);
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
  const names = ['assets', 'map', 'derivs', 'interpretation', 'capital', 'campaigns', 'orders', 'cardbook', 'whynot', 'health', 'capability'];
  const got = await Promise.all(names.map((n) => axis(n).catch((e) => ({ error: String(e), rows: [] }))));
  const A = Object.fromEntries(names.map((n, i) => [n, got[i]]));
  D.rm = A;
  D.control = await json('/api/v1/control').catch(() => null);
  for (const s of SYMS) {
    const S = D.symbols[s];
    const bars = A.assets.rows.filter((r) => r.symbol === s && r.kind === 'BAR' && r.tf === 'M1' && r.open_e8)
      .map((r) => [Math.floor(r.open_time_us / 1e6), e8(r.open_e8), e8(r.high_e8), e8(r.low_e8), e8(r.close_e8), e8(r.volume_e8) || 0]);
    const m = new Map((S.feedM1 || []).map((r) => [r[0], r]));
    bars.forEach((r) => m.set(r[0], r));
    S.m1 = [...m.values()].sort((a, b) => a[0] - b[0]);
    const sum = A.assets.rows.find((r) => r.symbol === s && r.kind === 'SUMMARY');
    S.price = sum && sum.price_e8 ? e8(sum.price_e8) : S.m1.length ? S.m1[S.m1.length - 1][4] : null;
    S.levels = engineLevels(A.map.rows, s);
    Object.assign(S, liveFromDerivs(A.derivs.rows, s));
    if (S.hier) S.hier.n_engine_near = S.levels.filter((z) => S.price && z.lo < S.price * 1.03 && z.hi > S.price * 0.97).length;
  }
  D.liveAt = Date.now();
  return D;
}

export async function loadDesk() {
  const D = { symbols: {}, rm: {}, control: null };
  await loadFeed(D);
  await refreshLive(D);
  D.reloadFeed = () => loadFeed(D);
  return D;
}
