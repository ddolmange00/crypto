// 크립토 섀도우 데스크 — 화면 로직. 데이터 = 데스크 피드(/api/v1/feed, 히스토리·파생) + readmodel(/api/v1/rm, 실시간).
// 주문·계좌 경로 없음(읽기 전용). 데스크가 계산한 값은 화면에 '시안 계산'으로 표시한다.
import { LightweightCharts } from './lwc.js';
import { loadDesk, refreshLive } from './data.js';

export async function startDesk() {

  const D = await loadDesk();
  window.__desk = D;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const SYMS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB'];
  const S = D.symbols;
  const dg = s => S[s].digits;
  const fp = (s, v) => v == null || !isFinite(v) ? '—' : v.toLocaleString('en-US', { minimumFractionDigits: dg(s), maximumFractionDigits: dg(s) });
  const pct = (v, k = 2) => v == null || !isFinite(v) ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(k) + '%';
  const cls = v => v >= 0 ? 'up' : 'down';
  const last = s => S[s].m1[S[s].m1.length - 1][4];
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const ns = 'http://www.w3.org/2000/svg';
  const mk = (t, at, p) => { const e = document.createElementNS(ns, t); for (const k in at) e.setAttribute(k, at[k]); if (p) p.appendChild(e); return e; };
  const kst = (t, o) => new Date(t * 1000).toLocaleString('ko-KR', Object.assign({ month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Seoul' }, o || {}));
  const kday = t => new Date(t * 1000).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' });
  const hhmmss = d => d.toLocaleTimeString('en-GB', { hour12: false, timeZone: 'Asia/Seoul' });
  const visible = () => !reduce && document.visibilityState === 'visible';
  function change(s, hours) { const h = S[s].h1; const prev = h[Math.max(0, h.length - 1 - hours)][4]; return (last(s) / prev - 1) * 100; }
  const vol24 = s => S[s].h1.slice(-24).reduce((a, b) => a + b[5] * b[4], 0);
  function atr(bars, n) { let a = null; for (let i = 1; i < bars.length; i++) { const tr = Math.max(bars[i][2] - bars[i][3], Math.abs(bars[i][2] - bars[i - 1][4]), Math.abs(bars[i][3] - bars[i - 1][4])); a = a == null ? tr : (a * (n - 1) + tr) / n; } return a; }
  function daily(s) { if (S[s].d1) return S[s].d1; const m = new Map(); S[s].h1.forEach(r => { const k = r[0] - (r[0] % 86400); const g = m.get(k); if (!g) m.set(k, [k, r[1], r[2], r[3], r[4], r[5]]); else { g[2] = Math.max(g[2], r[2]); g[3] = Math.min(g[3], r[3]); g[4] = r[4]; g[5] += r[5]; } }); return (S[s].d1 = [...m.values()]); }
  function oiChange7(s) { const oi = S[s].oi; if (!oi.length || S[s].live.oi == null) return null; const tr = Date.now() / 1000 - 7 * 86400; let k = oi.length - 1; while (k > 0 && oi[k][0] > tr) k--; return (S[s].live.oi / oi[k][1] - 1) * 100; }

  // ── 엔진 구역 · 시나리오(패키지 규칙으로 데스크 계산) · 큰 틀 · 패턴 ──
  const tierOf = z => !z.blocking ? 0 : z.tf === 'H1+H4' ? 3 : z.tf === 'H4' ? 2 : 1;
  const roleOf = (z, p) => z.hi < p ? 'sup' : z.lo > p ? 'res' : 'in';
  function near(s) {
    const p = last(s), bl = S[s].levels.filter(z => z.blocking);
    return { p, below: bl.filter(z => z.hi < p).sort((a, b) => b.hi - a.hi), above: bl.filter(z => z.lo > p).sort((a, b) => a.lo - b.lo), inside: bl.filter(z => z.lo <= p && z.hi >= p) };
  }
  const scCache = {};
  function scenarios(s) {
    if (scCache[s]) return scCache[s];
    const n = near(s), p = n.p, A = atr(S[s].h1.slice(-200), 14), L = [];
    if (!S[s].levels.length) return (scCache[s] = { A, list: [], n });
    const sup = n.below[0], sup2 = n.below[1], res = n.above[0], res2 = n.above[1];
    const room = (e, st, t) => t == null ? null : Math.abs(t - e) / Math.abs(e - st);
    if (sup) { const e = sup.hi, st = sup.lo - 0.25 * A, t1 = res ? res.lo : null;
      L.push({ name: '지지 반등 롱', side: 'long', zone: sup, entry: e, stop: st, emerg: st - 0.1 * A, t1, t2: res2 ? res2.lo : null, r: room(e, st, t1), dist: (sup.hi / p - 1) * 100,
        trig: '구역 터치 후 5분봉 반전 캔들, 또는 구역 아래 스윕 뒤 복귀', stages: ['5분 반전·스윕 복귀 → 정찰 진입', '1시간 마감이 구역 위 유지 → 확인 추가', '새 저점이 더 낮지 않게 확정 → 계획된 3단계'], inval: `1시간 마감이 ${fp(s, sup.lo)} 아래` }); }
    if (sup) { const e = sup.lo, st = sup.hi + 0.25 * A, t1 = sup2 ? sup2.hi : null;
      L.push({ name: '지지 이탈 숏', side: 'short', zone: sup, entry: e, stop: st, emerg: st + 0.1 * A, t1, t2: n.below[2] ? n.below[2].hi : null, r: room(e, st, t1), dist: (sup.lo / p - 1) * 100,
        trig: '1시간 마감이 구역 아래 → 되돌림이 구역 하단에서 막힘', stages: ['1시간 이탈 마감 → 대기', '되돌림이 구역 하단에서 거부 → 진입', '다음 1시간 마감도 아래 → 추가'], inval: `1시간 마감이 ${fp(s, sup.hi)} 위로 복귀` }); }
    if (res) { const e = res.hi, st = res.lo - 0.25 * A, t1 = res2 ? res2.lo : null;
      L.push({ name: '저항 돌파 롱', side: 'long', zone: res, entry: e, stop: st, emerg: st - 0.1 * A, t1, t2: n.above[2] ? n.above[2].lo : null, r: room(e, st, t1), dist: (res.hi / p - 1) * 100,
        trig: '1시간 마감이 구역 위 → 되돌림이 구역 상단에서 지지', stages: ['1시간 돌파 마감 → 대기', '되돌림 지지 확인 → 진입', '직전 고점 돌파 → 추가'], inval: `1시간 마감이 ${fp(s, res.lo)} 아래로 복귀` }); }
    if (res) { const e = res.lo, st = res.hi + 0.25 * A, t1 = sup ? sup.hi : null;
      L.push({ name: '저항 돌파 실패 숏', side: 'short', zone: res, entry: e, stop: st, emerg: st + 0.1 * A, t1, t2: sup2 ? sup2.hi : null, r: room(e, st, t1), dist: (res.lo / p - 1) * 100,
        trig: '구역 위로 찔렀다가 1시간 마감이 구역 안·아래 → 5분 반전', stages: ['5분 반전·스윕 복귀 → 정찰 진입', '1시간 마감 구역 아래 유지 → 확인 추가', '새 고점 실패 확정 → 3단계'], inval: `1시간 마감이 ${fp(s, res.hi)} 위` }); }
    const best = L.filter(x => x.r != null).sort((a, b) => b.r - a.r)[0];
    L.forEach(x => { x.best = x === best; x.ok = x.r != null && x.r >= 1.2; });
    return (scCache[s] = { A, list: L, n });
  }
  function bigFrame(s) {
    const d = daily(s), out = []; if (d.length < 10) return out;
    const wk = t => Math.floor((t / 86400 + 3) / 7), lastW = wk(d[d.length - 1][0]), pw = d.filter(b => wk(b[0]) === lastW - 1);
    if (pw.length) out.push({ p: Math.max(...pw.map(b => b[2])), label: '지난주 고점' }, { p: Math.min(...pw.map(b => b[3])), label: '지난주 저점' });
    const mo = t => { const x = new Date(t * 1000); return x.getUTCFullYear() * 12 + x.getUTCMonth(); }, lastM = mo(d[d.length - 1][0]), pm = d.filter(b => mo(b[0]) === lastM - 1);
    if (pm.length) out.push({ p: Math.max(...pm.map(b => b[2])), label: '지난달 고점' }, { p: Math.min(...pm.map(b => b[3])), label: '지난달 저점' });
    out.push({ p: Math.max(...d.map(b => b[2])), label: '90일 고점' }, { p: Math.min(...d.map(b => b[3])), label: '90일 저점' });
    const k = 3; for (let i = k; i < d.length - k; i++) { const w = d.slice(i - k, i + k + 1);
      if (d[i][2] === Math.max(...w.map(b => b[2]))) out.push({ p: d[i][2], label: '일봉 스윙 고점' });
      if (d[i][3] === Math.min(...w.map(b => b[3]))) out.push({ p: d[i][3], label: '일봉 스윙 저점' }); }
    const ded = []; out.forEach(x => { const e = ded.find(y => Math.abs(y.p / x.p - 1) < 0.004); if (!e) ded.push({ ...x }); else if (!e.label.includes(x.label)) e.label += ' · ' + x.label; });
    return ded;
  }
  function pattern(bars, A) {
    const b = bars.slice(-Math.min(bars.length, 140)), k = 3, H = [], L = [];
    for (let i = k; i < b.length - k; i++) { const w = b.slice(i - k, i + k + 1);
      if (b[i][2] === Math.max(...w.map(x => x[2]))) H.push([i, b[i][2]]); if (b[i][3] === Math.min(...w.map(x => x[3]))) L.push([i, b[i][3]]); }
    const h = H.slice(-4), l = L.slice(-4); if (h.length < 2 || l.length < 2) return null;
    const fit = pts => { const m = pts.length, sx = pts.reduce((a, p) => a + p[0], 0), sy = pts.reduce((a, p) => a + p[1], 0), sxx = pts.reduce((a, p) => a + p[0] * p[0], 0), sxy = pts.reduce((a, p) => a + p[0] * p[1], 0); const sl = (m * sxy - sx * sy) / ((m * sxx - sx * sx) || 1); return { sl, ic: (sy - sl * sx) / m }; };
    const fh = fit(h), fl = fit(l), u = A || 1, sh = fh.sl / u, sl = fl.sl / u, flat = 0.03, near1 = (a, c) => Math.abs(a - c) / Math.max(Math.abs(a), Math.abs(c)) < 0.35;
    let name;
    if (Math.abs(sh) < flat && Math.abs(sl) < flat) name = '박스권(수평 레인지)';
    else if (sh < -flat && sl > flat) name = '대칭 삼각수렴';
    else if (Math.abs(sh) < flat && sl > flat) name = '상승 삼각형';
    else if (sh < -flat && Math.abs(sl) < flat) name = '하강 삼각형';
    else if (sh > 0 && sl > 0) name = near1(sh, sl) ? '상승 채널' : sl > sh ? '상승 쐐기' : '상승 확산';
    else if (sh < 0 && sl < 0) name = near1(sh, sl) ? '하락 채널' : sh < sl ? '하락 쐐기' : '하락 확산';
    else name = '확산형';
    const i0 = Math.min(h[0][0], l[0][0]), i1 = b.length - 1, at = (f, i) => f.ic + f.sl * i;
    // 품질 문턱: 피벗이 선에서 0.8 ATR 넘게 벗어나거나 20봉 미만이면 패턴 없음으로 둔다(억지 선 금지)
    const err = Math.max(...h.map(q => Math.abs(q[1] - at(fh, q[0]))), ...l.map(q => Math.abs(q[1] - at(fl, q[0])))) / u;
    if (err > 0.8 || i1 - i0 < 20 || at(fh, i1) <= at(fl, i1)) return null;
    return { name, upper: [[b[i0][0], at(fh, i0)], [b[i1][0], at(fh, i1)]], lower: [[b[i0][0], at(fl, i0)], [b[i1][0], at(fl, i1)]], nH: h.length, nL: l.length, err };
  }

  // ── 차트 공용 ──
  let PD = 2;
  function chartOpts(h) {
    return { height: h, layout: { background: { color: 'transparent' }, textColor: css('--ink3'), fontFamily: 'IBM Plex Mono, monospace', fontSize: 11 },
      grid: { vertLines: { color: 'rgba(255,255,255,0.03)' }, horzLines: { color: 'rgba(255,255,255,0.045)' } },
      rightPriceScale: { borderColor: css('--line'), minimumWidth: 78 }, timeScale: { borderColor: css('--line'), timeVisible: true, secondsVisible: false, rightOffset: 6 },
      crosshair: { mode: 0, vertLine: { color: '#55545a', labelBackgroundColor: '#2a2a2e' }, horzLine: { color: '#55545a', labelBackgroundColor: '#2a2a2e' } },
      localization: { priceFormatter: v => v.toLocaleString('en-US', { minimumFractionDigits: PD, maximumFractionDigits: PD }), timeFormatter: t => kst(t) } };
  }
  const withFmt = (h, f) => { const o = chartOpts(h); o.localization = { ...o.localization, priceFormatter: f }; return o; };
  const candleOpts = () => ({ upColor: css('--up'), downColor: css('--down'), borderVisible: false, wickUpColor: css('--up'), wickDownColor: css('--down') });
  const toC = bars => bars.map(r => ({ time: r[0], open: r[1], high: r[2], low: r[3], close: r[4] }));
  // 차트 안 겹침 레이어. 캔들 칸(clip 비율) 밖은 잘라서 아래 지표 칸을 침범하지 않게 한다.
  class Layer {
    constructor(drawFn, z, clip) { this.drawFn = drawFn; this.z = z || 'bottom'; this.clip = clip == null ? 1 : clip; this.on = true; this.data = null; }
    attached(p) { this.chart = p.chart; this.series = p.series; this.req = p.requestUpdate; }
    detached() { this.series = null; }
    updateAllViews() {}
    set(on) { this.on = on; if (this.req) this.req(); }
    paneViews() { const L = this; return [{ zOrder: () => L.z, renderer: () => ({ draw: target => { if (!L.on || !L.series || !L.data) return; target.useBitmapCoordinateSpace(sc => { const c = sc.context; c.save(); c.beginPath(); c.rect(0, 0, sc.bitmapSize.width, sc.bitmapSize.height * L.clip); c.clip(); L.drawFn(c, sc, L); c.restore(); }); } }) }]; }
  }
  const font = (sc, px, w) => `${w || 400} ${Math.round(px * sc.verticalPixelRatio)}px "IBM Plex Sans KR", sans-serif`;
  const RGB = { sup: '77,143,255', res: '255,90,106', in: '217,164,65', ref: '140,138,132' };
  function zoneLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width;
      const used = [];
      L.data.forEach(z => { const y1 = L.series.priceToCoordinate(z.hi), y2 = L.series.priceToCoordinate(z.lo); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(1.5 * r, Math.abs(y2 - y1) * r), t = tierOf(z), col = z.blocking ? RGB[z.role] : RGB.ref, focus = z.focus !== false;
        if (focus) { c.fillStyle = `rgba(${col},${[0.06, 0.1, 0.14, 0.2][t]})`; c.fillRect(0, top, W, h); }
        c.fillStyle = `rgba(${col},${focus ? [0.3, 0.45, 0.6, 0.85][t] : [0.08, 0.12, 0.16, 0.22][t]})`; const lw = Math.max(1, r * (focus && t === 3 ? 1.5 : 1)); c.fillRect(0, top, W, lw); c.fillRect(0, top + h - lw, W, lw);
        if (z.label) { const ly = top - 4 * r; if (used.some(u => Math.abs(u - ly) < 14 * r)) return; used.push(ly); c.font = font(sc, 11, 600); c.fillStyle = `rgba(${col},1)`; c.textAlign = 'left'; c.fillText(z.label, 8 * hr, ly); } }); }, 'bottom', clip);
  }
  function liqLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, W = sc.bitmapSize.width, mx = L.data.max, maxW = W * 0.24;
      L.data.rows.forEach(b => { const y1 = L.series.priceToCoordinate(b[1]), y2 = L.series.priceToCoordinate(b[0]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(r, Math.abs(y2 - y1) * r - 1), wl = b[2] / mx * maxW, ws = b[3] / mx * maxW;
        c.fillStyle = 'rgba(255,90,106,0.5)'; c.fillRect(W - wl - ws, top, wl, h); c.fillStyle = 'rgba(77,143,255,0.5)'; c.fillRect(W - ws, top, ws, h); });
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.9)'; c.textAlign = 'right'; c.fillText('청산 군집 · 빨강 롱 · 파랑 숏', W - 6 * sc.horizontalPixelRatio, sc.bitmapSize.height * L.clip - 8 * r); }, 'bottom', clip);
  }
  function vpLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, W = sc.bitmapSize.width, maxW = W * 0.16, mx = L.data.max;
      L.data.rows.forEach(b => { const y1 = L.series.priceToCoordinate(b[1]), y2 = L.series.priceToCoordinate(b[0]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(1, Math.abs(y2 - y1) * r - 1); c.fillStyle = b[3] ? 'rgba(217,164,65,0.55)' : 'rgba(200,198,192,0.16)'; c.fillRect(0, top, b[2] / mx * maxW, h); });
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(217,164,65,0.9)'; c.textAlign = 'left'; c.fillText('거래량 프로파일 · 금색 = 최다 거래 가격', 6 * sc.horizontalPixelRatio, sc.bitmapSize.height * L.clip - 8 * r); }, 'bottom', clip);
  }
  function frameLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width;
      c.setLineDash([6 * hr, 4 * hr]); c.lineWidth = 1.2 * r; c.textAlign = 'right';
      const used = [];
      L.data.forEach(x => { const y = L.series.priceToCoordinate(x.p); if (y == null) return; c.strokeStyle = 'rgba(155,123,214,0.85)'; c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r - 4 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        const parts = x.label.split(' · '); c.font = font(sc, 10.5, 500); c.fillStyle = 'rgba(196,178,240,1)'; c.fillText(`${parts[0]}${parts.length > 1 ? ' 외 ' + (parts.length - 1) : ''} ${x.p.toLocaleString('en-US', { maximumFractionDigits: PD })}`, W * 0.74, ly); });
      c.setLineDash([]); }, 'bottom', clip);
  }
  function patLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, ts = L.chart.timeScale(), P = L.data;
      const pt = q => [ts.timeToCoordinate(q[0]), L.series.priceToCoordinate(q[1])];
      const u0 = pt(P.upper[0]), u1 = pt(P.upper[1]), l0 = pt(P.lower[0]), l1 = pt(P.lower[1]);
      if ([u0, u1, l0, l1].some(q => q[0] == null || q[1] == null)) return;
      c.fillStyle = 'rgba(155,123,214,0.12)'; c.beginPath(); c.moveTo(u0[0] * hr, u0[1] * r); c.lineTo(u1[0] * hr, u1[1] * r); c.lineTo(l1[0] * hr, l1[1] * r); c.lineTo(l0[0] * hr, l0[1] * r); c.closePath(); c.fill();
      c.strokeStyle = 'rgba(155,123,214,0.95)'; c.lineWidth = 1.8 * r;
      [[u0, u1], [l0, l1]].forEach(([a, b]) => { const ex = b[0] + (b[0] - a[0]) * 0.15, ey = b[1] + (b[1] - a[1]) * 0.15; c.beginPath(); c.moveTo(a[0] * hr, a[1] * r); c.lineTo(b[0] * hr, b[1] * r); c.stroke(); c.setLineDash([4 * hr, 4 * hr]); c.beginPath(); c.moveTo(b[0] * hr, b[1] * r); c.lineTo(ex * hr, ey * r); c.stroke(); c.setLineDash([]); }); }, 'top', clip);
  }
  function liqBins(s, lo, hi, nb) {
    const step = (hi - lo) / nb, rows = Array.from({ length: nb }, (_, i) => [lo + i * step, lo + (i + 1) * step, 0, 0]);
    S[s].liq.forEach(q => { const m = (q[0] + q[1]) / 2; if (m <= lo || m >= hi) return; const k = Math.min(nb - 1, Math.floor((m - lo) / step)); rows[k][2] += q[2]; rows[k][3] += q[3]; });
    return { rows: rows.filter(x => x[2] + x[3] > 0), max: Math.max(1e-9, ...rows.map(x => x[2] + x[3])) };
  }
  function vpBins(bars, nb) {
    const lo = Math.min(...bars.map(r => r[3])), hi = Math.max(...bars.map(r => r[2])), step = (hi - lo) / nb, rows = Array.from({ length: nb }, (_, i) => [lo + i * step, lo + (i + 1) * step, 0, 0]);
    bars.forEach(b => { const a = Math.max(0, Math.floor((b[3] - lo) / step)), z = Math.min(nb - 1, Math.floor((b[2] - lo) / step)); for (let k = a; k <= z; k++) rows[k][2] += b[5] / (z - a + 1); });
    const max = Math.max(...rows.map(x => x[2])); rows.forEach(x => { x[3] = x[2] === max ? 1 : 0; }); return { rows, max };
  }
  const ema = (vals, n) => { const k = 2 / (n + 1); let e = vals[0]; return vals.map(v => (e = v * k + e * (1 - k))); };

  // ── 제안 구조(데스크 계산, 엔진 개선안): 1년 매물대 + 일·주봉 스윙 = 강한 구간, 1H 스윙 + 3일 매물 = 단기 레벨 ──
  const HI = s => S[s].hier;
  function hnear(s) { const p = last(s), z = HI(s).strong; return { p, below: z.filter(x => x.hi < p).sort((a, b) => b.hi - a.hi), above: z.filter(x => x.lo > p).sort((a, b) => a.lo - b.lo), inside: z.filter(x => x.lo <= p && x.hi >= p) }; }
  const zrole = (z, p) => z.hi < p ? 'sup' : z.lo > p ? 'res' : 'in';
  const zname = (z, p) => `${z.tier === '강' ? '강한 ' : ''}${z.hi < p ? '지지' : z.lo > p ? '저항' : '현재 구간'}`;
  const zwhy = z => [z.vol ? `1년 거래 ${z.vol}%` : null, `반응 ${z.touch}회`, z.piv ? `스윙 ${z.piv}` : null].filter(Boolean).join(' · ');
  const plCache = {};
  function plans(s) {
    if (plCache[s]) return plCache[s];
    const n = hnear(s), p = n.p, A = atr(S[s].h4.slice(-200), 14), inn = n.inside[0], mid = inn ? (inn.lo + inn.hi) / 2 : null;
    const sups = [...(inn && p > mid ? [inn] : []), ...n.below], ress = [...(inn && p <= mid ? [inn] : []), ...n.above];
    const shorts = HI(s).short, stIn = (z, role) => shorts.filter(q => q.role === role && q.p >= z.lo * 0.997 && q.p <= z.hi * 1.003);
    const room = (e, st, t) => t == null ? null : Math.abs(t - e) / Math.abs(e - st);
    const L = [];
    const sup = sups[0], res = ress[0];
    if (sup) { const ins = stIn(sup, 'sup'), e = Math.min(sup.hi, ins.length ? ins[0].p : sup.hi, p), st = sup.lo - 0.25 * A, t1 = res ? res.lo : null, t2 = ress[1] ? ress[1].lo : null;
      L.push({ name: '지지 반등 롱', side: 'long', zone: sup, entry: e, stop: st, emerg: st - 0.1 * A, t1, t2, r: room(e, st, t1), dist: (e / p - 1) * 100, inner: ins,
        trig: '구간 안에서 5분 거부 캔들 또는 1분 스윕 뒤 복귀(SCOUT)', stages: ['5분 거부·1분 스윕 복귀 → 정찰 진입', '1시간·4시간 마감이 구간 위 유지(HELD) → 확인 추가', '새 스윙 저점 확정 → 확신 추가(승자만)'], inval: `4시간 마감이 ${fp(s, sup.lo)} 아래` }); }
    if (sup) { const w = sup.hi - sup.lo, e = sup.lo, st = sup.lo + Math.max(0.5 * A, 0.35 * w), t1 = sups[1] ? sups[1].hi : null, t2 = sups[2] ? sups[2].hi : null;
      L.push({ name: '지지 이탈 숏', side: 'short', zone: sup, entry: e, stop: st, emerg: st + 0.1 * A, t1, t2, r: room(e, st, t1), dist: (e / p - 1) * 100, inner: [],
        trig: '4시간 마감이 구간 아래(수용) → 아래에서 되돌림이 구간 하단에 막힘', stages: ['이탈 마감 → 대기', '되돌림 거부(RETEST_REJECT) → 진입', '다음 마감도 아래 유지 → 추가'], inval: `4시간 마감이 ${fp(s, sup.lo + 0.5 * w)} 위로 복귀` }); }
    if (res) { const w = res.hi - res.lo, e = res.hi, st = res.hi - Math.max(0.5 * A, 0.35 * w), t1 = ress[1] ? ress[1].lo : null, t2 = ress[2] ? ress[2].lo : null;
      L.push({ name: '저항 돌파 롱', side: 'long', zone: res, entry: e, stop: st, emerg: st - 0.1 * A, t1, t2, r: room(e, st, t1), dist: (e / p - 1) * 100, inner: [],
        trig: '4시간 마감이 구간 위(수용) → 되돌림이 구간 상단에서 지지', stages: ['돌파 마감 → 대기', '되돌림 지지(RETEST_HOLD) → 진입', '직전 고점 돌파 → 추가'], inval: `4시간 마감이 ${fp(s, res.hi - 0.5 * w)} 아래로 복귀` }); }
    if (res) { const ins = stIn(res, 'res'), e = Math.max(res.lo, ins.length ? ins[0].p : res.lo, p), st = res.hi + 0.25 * A, t1 = sup ? sup.hi : null, t2 = sups[1] ? sups[1].hi : null;
      L.push({ name: '저항 거부 숏', side: 'short', zone: res, entry: e, stop: st, emerg: st + 0.1 * A, t1, t2, r: room(e, st, t1), dist: (e / p - 1) * 100, inner: ins,
        trig: '구간 안에서 5분 거부 캔들 또는 1분 스윕 뒤 복귀(SCOUT)', stages: ['5분 거부·1분 스윕 복귀 → 정찰 진입', '마감이 구간 아래 유지(HELD) → 확인 추가', '새 스윙 고점 실패 확정 → 확신 추가(승자만)'], inval: `4시간 마감이 ${fp(s, res.hi)} 위` }); }
    const best = L.filter(x => x.r != null).sort((a, b) => b.r - a.r)[0];
    L.forEach(x => { x.best = x === best; x.ok = x.r != null && x.r >= 1.2; });
    return (plCache[s] = { A, list: L, n });
  }
  function hzLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      L.data.forEach(z => { const y1 = L.series.priceToCoordinate(z.hi), y2 = L.series.priceToCoordinate(z.lo); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(2 * r, Math.abs(y2 - y1) * r), col = RGB[z.role], strong = z.tier === '강';
        c.fillStyle = `rgba(${col},${strong ? 0.17 : 0.09})`; c.fillRect(0, top, W, h);
        const lw = Math.max(1, r * (strong ? 2 : 1)); c.fillStyle = `rgba(${col},${strong ? 0.9 : 0.5})`; c.fillRect(0, top, W, lw); c.fillRect(0, top + h - lw, W, lw);
        const ly = top + 15 * r; if (used.some(u => Math.abs(u - ly) < 15 * r)) return; used.push(ly);
        c.font = font(sc, 11.5, 600); c.textAlign = 'left'; c.fillStyle = `rgba(${col},1)`; c.fillText(`${z.name} ${z.lo.toLocaleString('en-US', { maximumFractionDigits: PD })}–${z.hi.toLocaleString('en-US', { maximumFractionDigits: PD })}`, 10 * hr, ly);
        c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.95)'; c.fillText(z.why, 10 * hr, ly + 13 * r); }); }, 'bottom', clip);
  }
  function shortLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      c.setLineDash([5 * hr, 4 * hr]); c.lineWidth = 1.2 * r; c.textAlign = 'right';
      L.data.forEach(q => { const y = L.series.priceToCoordinate(q.p); if (y == null) return; const col = RGB[q.role]; c.strokeStyle = `rgba(${col},0.85)`; c.beginPath(); c.moveTo(W * 0.35, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r - 4 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        c.font = font(sc, 10.5, 500); c.fillStyle = `rgba(${col},1)`; c.fillText(`단기 ${q.role === 'sup' ? '지지' : '저항'} ${q.p.toLocaleString('en-US', { maximumFractionDigits: PD })} · ${q.label}`, W - 8 * hr, ly); });
      c.setLineDash([]); }, 'top', clip);
  }
  function vpvrLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, V = L.data, mx = Math.max(...V.prof), maxW = W * 0.2;
      V.prof.forEach((v, i) => { const y1 = L.series.priceToCoordinate(V.edges[i + 1]), y2 = L.series.priceToCoordinate(V.edges[i]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(1, Math.abs(y2 - y1) * r - 0.5), inVA = V.edges[i] >= V.val && V.edges[i + 1] <= V.vah;
        c.fillStyle = inVA ? 'rgba(200,198,192,0.22)' : 'rgba(200,198,192,0.1)'; c.fillRect(0, top, v / mx * maxW, h); });
      const y = L.series.priceToCoordinate(V.poc); if (y != null) { c.strokeStyle = 'rgba(217,164,65,0.9)'; c.lineWidth = 1.5 * r; c.setLineDash([2 * hr, 3 * hr]); c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke(); c.setLineDash([]);
        c.font = font(sc, 10.5, 600); c.fillStyle = 'rgba(217,164,65,1)'; c.textAlign = 'left'; c.fillText(`1년 최다 거래가(POC) ${V.poc.toLocaleString('en-US', { maximumFractionDigits: PD })}`, 10 * hr, y * r - 5 * r); }
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.9)'; c.textAlign = 'left'; c.fillText('VPVR 1년(4시간봉) · 진한 막대 = 거래 70% 구간', 6 * hr, sc.bitmapSize.height * L.clip - 8 * r); }, 'bottom', clip);
  }
  function refsLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      c.setLineDash([1.5 * hr, 3 * hr]); c.lineWidth = 1 * r; c.textAlign = 'right';
      L.data.refs.forEach(x => { const y = L.series.priceToCoordinate(x.p); if (y == null) return; c.strokeStyle = 'rgba(176,174,168,0.7)'; c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r + 12 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        c.font = font(sc, 10.5); c.fillStyle = 'rgba(200,198,192,1)'; c.fillText(`${x.name} ${x.p.toLocaleString('en-US', { maximumFractionDigits: PD })} · 지금 ${x.p < L.data.p ? '아래(지지 후보)' : '위(저항 후보)'}`, W * 0.62, ly); });
      c.setLineDash([]); }, 'top', clip);
  }
  // 손익비 박스(TradingView 포지션 도구처럼): 마지막 봉부터 오른쪽 끝까지
  function rrLayer(clip) {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, P = L.data, x0 = L.chart.timeScale().timeToCoordinate(P.t0);
      if (x0 == null) return; const X0 = x0 * hr + 4 * hr, n = P.items.length, w = Math.max(70 * hr, (W - X0 - 4 * hr) / n - 4 * hr);
      P.items.forEach((it, k) => { const X = X0 + k * (w + 4 * hr), ye = L.series.priceToCoordinate(it.entry), ys = L.series.priceToCoordinate(it.stop), yt = L.series.priceToCoordinate(it.t1); if ([ye, ys, yt].some(v => v == null)) return;
        c.fillStyle = 'rgba(255,122,69,0.22)'; c.fillRect(X, Math.min(ye, ys) * r, w, Math.abs(ys - ye) * r);
        c.fillStyle = 'rgba(55,207,163,0.2)'; c.fillRect(X, Math.min(ye, yt) * r, w, Math.abs(yt - ye) * r);
        c.fillStyle = 'rgba(238,237,233,0.95)'; c.fillRect(X, ye * r - r, w, 2 * r);
        c.font = font(sc, 10.5, 600); c.textAlign = 'left';
        c.fillStyle = 'rgba(55,207,163,1)'; c.fillText(`T1 +${it.rr.toFixed(2)}R`, X + 4 * hr, (yt < ye ? yt + 13 : yt - 5) * r);
        c.fillStyle = 'rgba(255,122,69,1)'; c.fillText('손절 −1R', X + 4 * hr, (ys > ye ? ys - 5 : ys + 13) * r);
        c.fillStyle = 'rgba(238,237,233,1)'; c.fillText(it.name, X + 4 * hr, ye * r - 5 * r); }); }, 'top', clip);
  }

  // ── 글로벌 바 · 메뉴 · 모션 ──
  // ── 글로벌 바: /api/v1/control + readmodel(capital·campaigns·orders·health) ──
  const rmRows = a => (D.rm[a] && D.rm[a].rows) || [];
  const e16 = v => v == null ? null : Number(v) / 1e16;
  const e8n = v => v == null ? null : Number(v) / 1e8;
  const usd = v => v == null ? '—' : (v < 0 ? '−$' : '$') + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const capEquity = () => { const r = rmRows('capital').find(x => x.kind === 'EQUITY'); return r ? e16(r.equity_e16) : null; };
  const capClosed = () => rmRows('capital').find(x => x.kind === 'CLOSED_ACCOUNTING') || null;
  const positions = () => rmRows('campaigns').filter(r => r.qty_e8 != null && Number(r.qty_e8) !== 0 && r.symbol);
  const BAD_STATES = ['UNREADABLE', 'DEGRADED', 'Degraded', 'FAILED', 'Failed', 'STALE', 'Stale', 'Unavailable'];
  const warnings = () => [...rmRows('health').filter(r => BAD_STATES.includes(r.state)).map(r => `${r.kind}: ${r.reason || r.state}`), ...rmRows('capability').filter(r => BAD_STATES.includes(r.state)).map(r => `${r.symbol || ''} ${r.capability}: ${r.state}`)];
  let bookLive = false;
  function renderGbar() {
    const c = D.control || {}, eq = capEquity(), w = warnings(), lag = c.heartbeat_age_s;
    $('#gbar').innerHTML = `<span class="mode">SHADOW</span>
      <span class="gi"><span class="dot ${c.runtime_live ? 'live' : 'bad'}"></span>봇 <b>${c.runtime_live ? '실시간' : c.bot_desired ? '응답 없음' : '꺼짐'}</b></span>
      <span class="gi"><span class="dot ${c.autotrade_on ? 'ok' : 'off'}"></span>자동매매 <b>${c.autotrade_on ? '켜짐' : '꺼짐'}</b></span>
      <span class="gi"><span class="dot ${c.kill_flatten ? 'bad' : 'off'}"></span>킬 <b>${c.kill_flatten ? '켜짐' : '꺼짐'}</b></span>
      <span class="gsep"></span><span class="gi"><span class="dot ${lag != null && lag < 120 ? 'ok' : 'warn'}"></span>엔진 결과 <b class="num">${lag == null ? '—' : lag + '초 전'}</b></span>
      <span class="gi"><span class="dot ${bookLive ? 'ok' : 'warn'}"></span>오더북 <b id="gBook">${bookLive ? '실시간' : '연결 중'}</b></span>
      <span class="gsep"></span><span class="gi">평가금 <b class="num">${usd(eq)}</b></span><span class="gi">포지션 <b class="num">${positions().length}</b></span><span class="gi">대기 주문 <b class="num">${rmRows('orders').length}</b></span>
      <span class="gsep"></span><button class="gi" data-go="sys" style="border:0;background:transparent;padding:0"><span class="dot ${w.length ? 'warn' : 'ok'}"></span>경고 <b class="num">${w.length}</b></button>`;
  }
  renderGbar();
  const PAGES = [['brief', '브리핑'], ['obs', '관찰'], ['trade', '자동매매'], ['strat', '전략'], ['bt', '백테스트'], ['sys', '시스템'], ['log', '기록']];
  $('#menu').innerHTML = PAGES.map(([id, l]) => `<button class="mi" data-go="${id}">${l}</button>`).join('');
  const built = {}; let page = 'brief';
  function capSvgs(root) { (root || document).querySelectorAll('svg[viewBox]').forEach(s => { const w = +s.getAttribute('viewBox').split(/\s+/)[2]; if (w) s.style.maxWidth = Math.round(w * 1.15) + 'px'; }); }
  function renderPage(id) { try { if (id === 'brief') buildBrief(); if (id === 'obs') buildObs(obsSym); if (id === 'trade') buildTrade(); if (id === 'strat') buildStrat(); if (id === 'bt') buildBt(); if (id === 'sys') buildSys(); if (id === 'log') { drawTL(); if (!built.log) { built.log = 1; buildLog(); } } capSvgs($('#pg-' + id)); } catch (e) { console.error('[desk] 화면 그리기 실패', id, e); } }
  function go(id) {
    PAGES.forEach(([p]) => { $('#pg-' + p).hidden = p !== id; });
    $$('.mi').forEach(b => b.dataset.go === id ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
    page = id; requestAnimationFrame(() => { renderPage(id); reveal($('#pg-' + id)); });
    window.scrollTo({ top: 0 });
  }
  document.addEventListener('click', e => { const b = e.target.closest('[data-go]'); if (b) go(b.dataset.go); });
  const clock = () => { $('#clock').textContent = hhmmss(new Date()) + ' KST'; }; clock(); setInterval(clock, 1000);
  // 등장: 이미 보이는 상태가 기본이고, 보이는 탭에서만 Web Animations로 덧입힌다(숨은 탭에서 비어 보이지 않게).
  function reveal(root) {
    if (!visible()) return;
    [...root.querySelectorAll('.pn, .regime-head')].filter(el => el.offsetParent).slice(0, 24).forEach((el, i) => el.animate([{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], { duration: 420, delay: i * 35, easing: 'cubic-bezier(.22,1,.36,1)', fill: 'backwards' }));
    [...root.querySelectorAll('[data-scr]')].forEach(scramble);
  }
  function scramble(el) {
    const final = el.dataset.final || el.textContent; el.dataset.final = final; let f = 0;
    const id = setInterval(() => { f++; el.textContent = final.replace(/[0-9]/g, (d, i) => (i / final.length) * 10 < f ? d : String(Math.floor(Math.random() * 10))); if (f >= 12) { clearInterval(id); el.textContent = final; } }, 40);
  }
  function drawIn(path) { if (!visible()) return; const L = path.getTotalLength(); path.style.strokeDasharray = L; path.style.strokeDashoffset = L; requestAnimationFrame(() => { path.style.transition = 'stroke-dashoffset 1200ms cubic-bezier(.22,1,.36,1)'; path.style.strokeDashoffset = 0; }); }

  // ── 브리핑 ──
  function sparkSvg(arr, up) {
    const w = 96, h = 26, lo = Math.min(...arr), hi = Math.max(...arr), pts = arr.map((v, i) => [i / (arr.length - 1) * w, 2 + (hi - v) / (hi - lo || 1) * (h - 4)]);
    return `<svg class="spark" viewBox="0 0 ${w} ${h}"><path d="M${pts.map(p => p.join(',')).join('L')}" fill="none" stroke="${up ? css('--up') : css('--down')}" stroke-width="1.4"/><circle cx="${pts[pts.length - 1][0] - 1.5}" cy="${pts[pts.length - 1][1]}" r="2.2" fill="${css('--accent')}"/></svg>`;
  }
  function lineSvg(svg, arr, W, H, color, fmtv, labels) {
    svg.innerHTML = ''; if (!arr || arr.length < 2) return; const vs = arr.map(r => r[1]), lo = Math.min(...vs), hi = Math.max(...vs);
    const pts = vs.map((v, i) => [6 + i / (vs.length - 1) * (W - 56), 10 + (hi - v) / (hi - lo || 1) * (H - 30)]);
    mk('path', { d: 'M' + pts.map(p => p.join(',')).join('L') + `L${pts[pts.length - 1][0]},${H - 18}L6,${H - 18}Z`, fill: color, opacity: 0.12 }, svg);
    drawIn(mk('path', { d: 'M' + pts.map(p => p.join(',')).join('L'), fill: 'none', stroke: color, 'stroke-width': 1.6 }, svg));
    const e = pts[pts.length - 1]; mk('circle', { cx: e[0], cy: e[1], r: 3, fill: css('--accent') }, svg);
    mk('text', { x: W - 4, y: 14, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'IBM Plex Mono' }, svg).textContent = fmtv(hi);
    mk('text', { x: W - 4, y: H - 20, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'IBM Plex Mono' }, svg).textContent = fmtv(lo);
    if (labels) { mk('text', { x: 6, y: H - 4, fill: css('--ink3'), 'font-size': 10.5, 'font-family': 'IBM Plex Mono' }, svg).textContent = labels[0]; mk('text', { x: W - 52, y: H - 4, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'IBM Plex Mono' }, svg).textContent = labels[1]; }
  }
  // 차트 재생성: 같은 칸의 이전 차트를 지우고 새로 만든다(1분 갱신에서 차트가 쌓이지 않게)
  function freshChart(el, opts) { if (el.__chart) { el.__chart.remove(); el.__chart = null; } const c = LightweightCharts.createChart(el, opts); el.__chart = c; return c; }
  const nowS = () => Date.now() / 1000;
  function posView(r) {
    const s = r.symbol, side = /SHORT|SELL/i.test(r.side || '') ? 'short' : 'long', dir = side === 'long' ? 1 : -1, entry = e8n(r.average_e8 || r.entry_average_e8), cur = e8n(r.mark_e8) || last(s), qty = e8n(r.qty_e8),
      stop = e8n(r.realtime_stop_e8 || r.close_stop_e8), tlo = e8n(r.target_lo_e8), thi = e8n(r.target_hi_e8), tgt = tlo != null && thi != null ? (side === 'long' ? tlo : thi) : null, lev = r.leverage || null,
      notional = entry && qty ? entry * qty : null, pnl = e16(r.unrealized_e16) ?? (entry && qty ? (cur - entry) * qty * dir : null), risk = entry && stop ? Math.abs(entry - stop) : null;
    return { s, side, dir, entry, cur, qty, stop, tgt, lev, notional, pnl, roe: pnl != null && notional && lev ? pnl / (notional / lev) * 100 : null, rNow: risk ? (cur - entry) * dir / risk : null, rPlan: risk && tgt ? Math.abs(tgt - entry) / risk : null, status: r.status, opened: r.opened_at_us, raw: r };
  }
  const sideTag = p => `<span class="side ${p.side}">${p.side === 'long' ? '롱' : '숏'}</span>${p.lev ? ` <span class="lev">격리 ${p.lev}x</span>` : ''}`;
  const rrCell = c => c.rNow == null ? '<span class="faint">—</span>' : `<div class="rrt num" style="margin:0"><span class="${cls(c.rNow)}">${c.rNow >= 0 ? '+' : '−'}${Math.abs(c.rNow).toFixed(2)}R</span><span>${c.rPlan ? '1:' + c.rPlan.toFixed(1) : ''}</span></div>`;
  function buildBrief() {
    const b7 = change('BTC', 168);
    const tint = b7 > 2 ? ['rgb(255 90 106 / 0.35)', 'rgb(217 164 65 / 0.25)'] : b7 < -2 ? ['rgb(77 143 255 / 0.35)', 'rgb(155 123 214 / 0.25)'] : ['rgb(217 164 65 / 0.3)', 'rgb(77 143 255 / 0.2)'];
    $('#regimeHead').style.setProperty('--tint1', tint[0]); $('#regimeHead').style.setProperty('--tint2', tint[1]);
    const bh = hnear('BTC'), bp = candidates('BTC').top, comp = composite(signals('BTC'));
    $('#briefVerdict').innerHTML = `BTC <em>${fp('BTC', bh.p)}</em>, 7일 ${pct(b7)} · 공포·탐욕 ${D.fear_greed[D.fear_greed.length - 1][1]}. ${bh.inside[0] ? `지금 <em>${fp('BTC', bh.inside[0].lo)}–${fp('BTC', bh.inside[0].hi)}</em> 매물 구간 안. ` : ''}아래 ${bh.below[0] ? zname(bh.below[0], bh.p) + ' <em>' + fp('BTC', bh.below[0].lo) + '–' + fp('BTC', bh.below[0].hi) + '</em>' : '—'}, 위 ${bh.above[0] ? zname(bh.above[0], bh.p) + ' <em>' + fp('BTC', bh.above[0].lo) + '–' + fp('BTC', bh.above[0].hi) + '</em>' : '—'}. ${motion('BTC')}. ${bp.length ? '지금 볼 시나리오: ' + bp.slice(0, 2).map(x => `${x.layer === '단기' ? '' : '장기 '}${x.name} ${fp('BTC', x.entry)}(${x.r.toFixed(1)}R)`).join(', ') + '.' : '조건 맞는 시나리오 없음 — 기다리는 자리.'}`;
    const alts = SYMS.slice(1).filter(s => change(s, 168) > b7).length, O = D.opt;
    $('#regime').innerHTML = comp.map(c => `<span class="rg">BTC ${c.h} <b class="${c.v >= 15 ? 'up' : c.v <= -15 ? 'down' : ''}">${c.v >= 0 ? '+' : '−'}${Math.abs(c.v).toFixed(0)} ${c.label}</b></span>`).join('')
      + (O ? `<span class="rg">변동성 <b>${O.flip && bh.p > O.flip ? '감마 위 · 눌림' : '감마 아래 · 확대'}</b></span>` : '') + `<span class="rg">알트 강도 <b>${alts}/4 BTC보다 강함</b></span>`;
    $('#symTable tbody').innerHTML = SYMS.map(s => {
      const n = hnear(s), c24 = change(s, 24), c7 = change(s, 168), live = S[s].live, o7 = oiChange7(s), lo = n.below[0], hi = n.above[0], pos = lo && hi ? (n.p - lo.hi) / (hi.lo - lo.hi) * 100 : null;
      return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="num">${fp(s, n.p)}</td><td class="num ${cls(c24)}">${pct(c24)}</td><td class="num ${cls(c7)}">${pct(c7)}</td><td class="num muted">$${(vol24(s) / 1e6).toLocaleString('en-US', { maximumFractionDigits: 0 })}M</td><td>${sparkSvg(S[s].h4.slice(-180).map(r => r[4]), c7 >= 0)}</td>
        <td class="num muted">${lo ? `${fp(s, lo.hi)} <span class="faint">${pct((lo.hi / n.p - 1) * 100, 1)}</span>` : '—'}${hi ? ` · ${fp(s, hi.lo)} <span class="faint">${pct((hi.lo / n.p - 1) * 100, 1)}</span>` : ''}${n.inside.length ? ' <span class="chip">구간 안</span>' : ''}</td>
        <td>${pos == null ? '<span class="faint">—</span>' : `<div class="lvbar"><i style="left:${Math.max(0, Math.min(100, pos))}%"></i></div>`}</td>
        <td class="num ${o7 == null ? 'faint' : cls(o7)}">${pct(o7, 1)}</td>
        <td class="num ${live.funding_pct == null ? 'faint' : cls(live.funding_pct)}">${live.funding_pct == null ? '—' : (live.funding_pct >= 0 ? '+' : '') + live.funding_pct.toFixed(4) + '%'}</td>
        <td class="num">${live.lsr == null ? '—' : live.lsr.toFixed(2)}</td></tr>`;
    }).join('');
    (function rs() {
      const svg = $('#rsChart'), W = 900, H = 210, N = 24 * 30, colr = { BTC: css('--ink'), ETH: '#9b7bd6', SOL: css('--ok'), XRP: css('--accent'), BNB: '#c97c5d' }; svg.innerHTML = '';
      const ser = SYMS.map(x => { const h = S[x].h1.slice(-N); return { x, v: h.map(r => (r[4] / h[0][4] - 1) * 100) }; });
      const all = ser.flatMap(r => r.v), lo = Math.min(...all), hi = Math.max(...all), y = v => 10 + (hi - v) / (hi - lo) * (H - 30);
      mk('line', { x1: 0, x2: W - 100, y1: y(0), y2: y(0), stroke: css('--line2') }, svg);
      const lab = []; ser.forEach(r => { const pts = r.v.map((v, i) => [i / (r.v.length - 1) * (W - 110), y(v)]);
        drawIn(mk('path', { d: 'M' + pts.map(p => p.join(',')).join('L'), fill: 'none', stroke: colr[r.x], 'stroke-width': r.x === 'BTC' ? 2.2 : 1.4, opacity: r.x === 'BTC' ? 1 : 0.85 }, svg));
        lab.push({ x: r.x, y: pts[pts.length - 1][1], v: r.v[r.v.length - 1] }); });
      lab.sort((a, b) => a.y - b.y).forEach((l, i, arr) => { if (i && l.y - arr[i - 1].y < 15) l.y = arr[i - 1].y + 15; mk('text', { x: W - 104, y: l.y + 4, fill: colr[l.x], 'font-size': 12, 'font-family': 'IBM Plex Mono', 'font-weight': 600 }, svg).textContent = `${l.x} ${pct(l.v, 1)}`; });
      const h0 = S.BTC.h1; mk('text', { x: 0, y: H - 2, fill: css('--ink3'), 'font-size': 11, 'font-family': 'IBM Plex Mono' }, svg).textContent = kday(h0[h0.length - N][0]);
      mk('text', { x: W - 110, y: H - 2, fill: css('--ink3'), 'font-size': 11, 'text-anchor': 'end', 'font-family': 'IBM Plex Mono' }, svg).textContent = kday(h0[h0.length - 1][0]);
    })();
    (function btcLiqChart() {
      PD = dg('BTC'); const ch = freshChart($('#btcLiq'), chartOpts(270)), bars = S.BTC.h4.slice(-180), cs = ch.addCandlestickSeries(candleOpts()); cs.setData(toC(bars));
      const lo = Math.min(...bars.map(r => r[3])), hi = Math.max(...bars.map(r => r[2]));
      const lq = liqLayer(1); lq.data = liqBins('BTC', lo, hi, 60); cs.attachPrimitive(lq); ch.timeScale().fitContent();
    })();
    (function quad() {
      const svg = $('#quad'), W = 360, H = 240, cx = W / 2, cy = H / 2 - 8; svg.innerHTML = '';
      mk('line', { x1: 20, x2: W - 10, y1: cy, y2: cy, stroke: css('--line2') }, svg); mk('line', { x1: cx, x2: cx, y1: 10, y2: H - 34, stroke: css('--line2') }, svg);
      const lab = (x, y, t, a) => { mk('text', { x, y, fill: css('--ink3'), 'font-size': 11, 'text-anchor': a || 'start', 'font-family': 'IBM Plex Sans KR' }, svg).textContent = t; };
      lab(W - 12, 20, '가격↑ OI↑ 신규 롱 유입', 'end'); lab(24, 20, '가격↓ OI↑ 신규 숏 유입'); lab(24, H - 40, '가격↓ OI↓ 롱 청산'); lab(W - 12, H - 40, '가격↑ OI↓ 숏 커버링', 'end'); lab(cx, H - 14, '7일 가격 변화 →', 'middle');
      const pts = SYMS.map(s => { const o = oiChange7(s); return o == null ? null : { s, dp: change(s, 168), doi: o }; }).filter(Boolean);
      if (!pts.length) return;
      const mx = Math.max(...pts.map(p => Math.abs(p.dp)), 1) * 1.15, my = Math.max(...pts.map(p => Math.abs(p.doi)), 1) * 1.15;
      $('#quadMeta').textContent = '7일 변화';
      const boxes = [], hit = b => boxes.some(o => b.x < o.x + o.w && b.x + b.w > o.x && b.y < o.y + o.h && b.y + b.h > o.y);
      const P2 = pts.map(p => ({ ...p, x: cx + p.dp / mx * (cx - 60), y: cy - p.doi / my * (cy - 44) }));
      P2.forEach(p => boxes.push({ x: p.x - 6, y: p.y - 6, w: 12, h: 12 }));
      P2.forEach(p => { const g = mk('g', {}, svg), label = `${p.s} ${pct(p.doi, 0)}`, w = label.length * 7.2, h = 14;
        mk('circle', { cx: p.x, cy: p.y, r: 6, fill: css('--accent') }, g);
        const cand = [[p.x + 9, p.y - 7, 'start'], [p.x - 9 - w, p.y - 7, 'start'], [p.x - w / 2, p.y - 24, 'start'], [p.x - w / 2, p.y + 10, 'start'], [p.x + 9, p.y - 22, 'start'], [p.x + 9, p.y + 8, 'start']];
        const c = cand.find(([x, y]) => !hit({ x, y, w, h }) && x >= 0 && x + w <= W) || cand[0]; boxes.push({ x: c[0], y: c[1], w, h });
        mk('text', { x: c[0], y: c[1] + 11, fill: css('--ink'), 'font-size': 12, 'font-weight': 600, 'font-family': 'IBM Plex Mono' }, g).textContent = label; });
      const b = pts.find(p => p.s === 'BTC');
      $('#quadNote').textContent = b ? `BTC 가격 ${pct(b.dp)}, 미결제약정 ${pct(b.doi)} — ${b.dp >= 0 ? (b.doi >= 0 ? '신규 레버리지 롱 유입' : '숏 커버링 성격') : (b.doi >= 0 ? '신규 숏 유입' : '롱 청산 성격')}. 점 옆 숫자 = OI 7일 변화.` : '';
    })();
    const fg = D.fear_greed, fgl = fg[fg.length - 1], FGK = { Greed: '탐욕', Fear: '공포', 'Extreme Fear': '극공포', 'Extreme Greed': '극탐욕', Neutral: '중립' };
    $('#fgMeta').innerHTML = `<b class="num" style="color:var(--ink);font-size:14px">${fgl[1]}</b> ${FGK[fgl[2]] || fgl[2]} · ${fgl[0].slice(5)}`;
    lineSvg($('#fgChart'), fg.map(r => [r[0], r[1]]), 300, 120, css('--accent'), v => v.toFixed(0), [fg[0][0].slice(5), fgl[0].slice(5)]);
    const scs = D.stablecoin, scl = scs[scs.length - 1], sc30 = scs[Math.max(0, scs.length - 31)];
    $('#scMeta').innerHTML = `<b class="num" style="color:var(--ink);font-size:14px">$${scl[1].toFixed(0)}B</b> 30일 <span class="${cls(scl[1] - sc30[1])}">${pct((scl[1] / sc30[1] - 1) * 100)}</span>`;
    lineSvg($('#scChart'), scs, 300, 120, css('--ok'), v => '$' + v.toFixed(0) + 'B', [scs[0][0].slice(5), scl[0].slice(5)]);
    briefOpt(); briefAlt();
    // 자산: 섀도우 원장 자본(capital 축). 체결 전에는 곡선 대신 BTC 30일 참고선만 그린다.
    const eq = capEquity(), cl = capClosed(), realized = cl ? e16(cl.realized_e16) : null, fees = cl ? e16(cl.fees_e16) : null;
    $('#eqChips').innerHTML = `<span class="rg">평가금 <b class="num">${usd(eq)}</b></span><span class="rg">실현 손익 <b class="num ${cls(realized || 0)}">${usd(realized)}</b></span><span class="rg">수수료 <b class="num">${usd(fees)}</b></span><span class="rg">BTC 30일 <b class="num ${cls(change('BTC', 720))}">${pct(change('BTC', 720))}</b></span>`;
    { const c = freshChart($('#eqMini'), withFmt(190, v => v.toFixed(1) + '%')), h = S.BTC.h1.slice(-720);
      c.addLineSeries({ color: '#c4c2bc', lineWidth: 1.5, title: 'BTC 보유', priceLineVisible: false }).setData(h.map(r => ({ time: r[0], value: (r[4] / h[0][4] - 1) * 100 })));
      if (eq != null) c.addLineSeries({ color: css('--accent'), lineWidth: 2, title: '평가금', priceLineVisible: false }).setData([{ time: h[h.length - 1][0], value: 0 }]);
      c.timeScale().fitContent(); }
    const ps = positions().map(posView);
    $('#posMini tbody').innerHTML = ps.length ? ps.map(p => `<tr class="click" data-sym="${p.s}"><td><b>${p.s}</b> ${sideTag(p)}</td><td class="num muted">${fp(p.s, p.entry)} → ${fp(p.s, p.cur)}</td><td class="num ${p.roe == null ? 'faint' : cls(p.roe)}">${pct(p.roe)}</td><td>${rrCell(p)}</td></tr>`).join('') : '<tr><td colspan="4" class="faint">열린 포지션 없음</td></tr>';
    const od = rmRows('orders').slice().sort((a, b) => (b.filled_at_us || b.created_at_us || 0) - (a.filled_at_us || a.created_at_us || 0)).slice(0, 5);
    $('#fillsMini').innerHTML = od.length ? od.map(o => `<div><span>${o.symbol || ''} ${/SHORT|SELL/i.test(o.side || '') ? '숏' : '롱'} ${o.kind || ''} · ${o.state || ''}</span><span class="num faint">${o.filled_at_us || o.created_at_us ? kst((o.filled_at_us || o.created_at_us) / 1e6) : ''}</span></div>`).join('') : '<p class="faint" style="font-size:13px">체결·주문 없음 — 권한이 진입 차단이거나 조건 맞는 카드가 없음</p>';
  }
  // ── 서랍 ──
  function openDrawer(s) {
    const n = near(s), live = S[s].live;
    $('#drawer').innerHTML = `<div class="pn-h"><h2 style="font-size:18px">${s} <span class="num" style="font-weight:500">${fp(s, n.p)}</span></h2><button class="btn" id="dClose">닫기</button></div>
      <div class="chips"><span class="chip">24h <b class="num ${cls(change(s, 24))}">${pct(change(s, 24))}</b></span><span class="chip">7일 <b class="num ${cls(change(s, 168))}">${pct(change(s, 168))}</b></span><span class="chip">펀딩 <b class="num">${live.funding_pct == null ? '—' : live.funding_pct.toFixed(4) + '%'}</b></span><span class="chip">롱숏 <b class="num">${live.lsr == null ? '—' : live.lsr.toFixed(2)}</b></span></div>
      <div style="height:220px" id="dChart"></div>
      <dl class="kv num"><dt>아래 차단 구역</dt><dd>${zr(s, n.below[0])}</dd><dt>위 차단 구역</dt><dd>${zr(s, n.above[0])}</dd><dt>미결제약정</dt><dd>${live.oi == null ? '—' : live.oi.toLocaleString('en-US', { maximumFractionDigits: 0 })}</dd><dt>OI 7일</dt><dd>${pct(oiChange7(s), 1)}</dd></dl>
      <button class="btn pri" data-open-obs="${s}">관찰에서 열기</button>`;
    $('#drawer').classList.add('open'); $('#scrim').classList.add('open');
    PD = dg(s); const c = LightweightCharts.createChart($('#dChart'), chartOpts(220)), cs = c.addCandlestickSeries(candleOpts()), bars = S[s].h1.slice(-24 * 10); cs.setData(toC(bars));
    const lo = Math.min(...bars.map(r => r[3])), hi = Math.max(...bars.map(r => r[2])), zl = zoneLayer(1);
    zl.data = S[s].levels.filter(z => z.blocking && z.lo < hi && z.hi > lo).map(z => ({ ...z, role: roleOf(z, n.p) })); cs.attachPrimitive(zl); c.timeScale().fitContent();
  }
  const closeDrawer = () => { $('#drawer').classList.remove('open'); $('#scrim').classList.remove('open'); };
  document.addEventListener('click', e => {
    const r = e.target.closest('tr[data-sym]'); if (r) openDrawer(r.dataset.sym);
    if (e.target.closest('#dClose') || e.target === $('#scrim')) closeDrawer();
    const o = e.target.closest('[data-open-obs]'); if (o) { closeDrawer(); obsSym = o.dataset.openObs; go('obs'); }
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeDrawer(); });

  // ── 관찰 ──
  let obsSym = 'BTC', tf = 'h4', mainChart = null, keepRange = null; const autoSel = {};
  const OV = [['strong', '강한 지지·저항 구간', '제안 · 1년 매물대+스윙', 'var(--accent)', true], ['short', '단기 지지·저항', '1시간 이하 봉에서 · 1H 스윙·3일 매물', 'var(--down)', true], ['vpvr', 'VPVR 1년', '', '#c8c6c0', true],
    ['liq', '청산 군집', '', 'var(--up)', true], ['refs', '지난주·지난달 고저', '', '#b0aea8', false], ['engine', '엔진 지도(현재)', '봇이 지금 보는 구역', 'var(--bad)', false],
    ['plan', '손익비 박스', '고른 시나리오', 'var(--ok)', true], ['pat', '패턴', '시안 계산 · 봇 미사용', 'var(--vio)', false], ['ema', 'EMA 20·50', '', '#d9a441', true], ['vwap', 'VWAP(일)', '', '#9b7bd6', false], ['bb', '볼린저 20·2', '', '#6e8bb3', false]];
  const ovOn = Object.fromEntries(OV.map(o => [o[0], o[4]]));
  $('#ovs').innerHTML = OV.map(([k, l, n, c]) => `<button class="ov" data-ov="${k}" aria-pressed="${ovOn[k]}" style="--c:${c}"><i></i>${l}${n ? ` <small>${n}</small>` : ''}</button>`).join('');
  const H = {};
  $('#ovs').addEventListener('click', e => { const b = e.target.closest('[data-ov]'); if (!b) return; const k = b.dataset.ov; ovOn[k] = !ovOn[k]; b.setAttribute('aria-pressed', String(ovOn[k])); applyOv(); });
  function applyOv() {
    ['strong', 'short', 'vpvr', 'liq', 'refs', 'engine', 'plan', 'pat'].forEach(k => { if (H[k]) H[k].set(ovOn[k] && (k !== 'short' || ['m1', 'm15', 'h1'].includes(tf))); });
    ['ema', 'vwap', 'bb'].forEach(k => (H[k] || []).forEach(s => s.applyOptions({ visible: ovOn[k] })));
    $('#patLabel').hidden = !ovOn.pat || !H.patName;
  }
  $('#symTabs').innerHTML = SYMS.map(s => `<button class="st" data-osym="${s}" aria-pressed="${s === 'BTC'}"><b>${s}</b><span class="num ${cls(change(s, 24))}">${pct(change(s, 24))}</span></button>`).join('');
  $('#symTabs').addEventListener('click', e => { const b = e.target.closest('[data-osym]'); if (!b) return; obsSym = b.dataset.osym; buildObs(obsSym); });
  $('#tfSeg').addEventListener('click', e => { const b = e.target.closest('[data-tf]'); if (!b) return; tf = b.dataset.tf; buildObs(obsSym); });
  const DUR = { m1: 60, m15: 900, h1: 3600, h4: 14400, d1: 86400 }, SPAN = { m1: 600, m15: 400, h1: 360, h4: 300, d1: 400 };
  const barsOf = (s, k) => k === 'd1' ? S[s].d1long : S[s][k];
  function buildObs(s) {
    $$('[data-osym]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.osym === s)));
    $$('#tfSeg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.tf === tf)));
    if (mainChart) { mainChart.remove(); mainChart = null; }
    const bars = barsOf(s, tf), p = last(s), c24 = change(s, 24); PD = dg(s);
    $('#oSym').textContent = s; $('#oPx').textContent = fp(s, p); $('#oChg').className = 'num ' + cls(c24); $('#oChg').textContent = pct(c24);
    const m1 = S[s].m1, ch = k => (m1[m1.length - 1][4] / m1[Math.max(0, m1.length - 1 - k)][4] - 1) * 100;
    $('#oChips').innerHTML = [['5분', ch(5)], ['15분', ch(15)], ['1시간', change(s, 1)], ['4시간', change(s, 4)], ['1일', change(s, 24)], ['7일', change(s, 168)]].map(([k, v]) => `<span class="chip">${k} <b class="num ${cls(v)}">${pct(v)}</b></span>`).join('');
    const span = { m1: '1분봉 ' + (bars.length / 1440).toFixed(1) + '일', m15: '15분봉 ' + (bars.length / 96).toFixed(0) + '일', h1: '1시간봉 ' + (bars.length / 24).toFixed(0) + '일', h4: '4시간봉 ' + (bars.length / 6).toFixed(0) + '일', d1: '일봉 ' + (bars.length / 365).toFixed(1) + '년' }[tf];
    $('#mainLabel').textContent = `${s} · ${span} · ${bars.length.toLocaleString('en-US')}봉`;
    $('#dataNote').innerHTML = `봉 = 레이크(~${kst(S[s].lakeEnd)}) + 공개 시세 보충 + 상주 엔진 실시간 1분봉 · 강한 구간·단기 레벨·VPVR = 데스크 제안 산출 <span class="calc">시안 계산</span>(엔진 개선안) · 엔진 지도 = readmodel 지도 축 · 현재가 ±3% 안 엔진 구역 ${HI(s).n_engine_near}개`;
    const chart = LightweightCharts.createChart($('#mainChart'), chartOpts($('#mainChart').clientHeight)); mainChart = chart;
    const cs = chart.addCandlestickSeries({ ...candleOpts(), priceFormat: { type: 'price', precision: dg(s), minMove: Math.pow(10, -dg(s)) } });
    cs.priceScale().applyOptions({ scaleMargins: { top: 0.04, bottom: 0.41 } }); cs.setData(toC(bars));
    const vis = bars.slice(-SPAN[tf]), vLo = Math.min(...vis.map(r => r[3])), vHi = Math.max(...vis.map(r => r[2])), pad = (vHi - vLo) * 0.08, CL = 0.59;
    const inView = (lo, hi) => hi > vLo - pad && lo < vHi + pad;
    // 겹침 레이어(아래 → 위): VPVR · 엔진 지도 · 강한 구간 · 청산 · 단기 · 기준선 · 손익비 · 패턴
    const vv = vpvrLayer(CL); vv.data = HI(s).vp; cs.attachPrimitive(vv); H.vpvr = vv;
    const en = zoneLayer(CL); en.data = S[s].levels.filter(z => z.blocking && inView(z.lo, z.hi)).map(z => ({ ...z, role: roleOf(z, p), focus: false })); cs.attachPrimitive(en); H.engine = en;
    const hz = hzLayer(CL); hz.data = HI(s).strong.filter(z => inView(z.lo, z.hi)).map(z => ({ ...z, role: zrole(z, p), name: zname(z, p), why: zwhy(z) })); cs.attachPrimitive(hz); H.strong = hz;
    const lq = liqLayer(CL); lq.data = liqBins(s, vLo - pad, vHi + pad, 70); cs.attachPrimitive(lq); H.liq = lq;
    const sh = shortLayer(CL); sh.data = HI(s).short; cs.attachPrimitive(sh); H.short = sh;
    const rf = refsLayer(CL); rf.data = { refs: HI(s).refs.filter(x => inView(x.p, x.p)), p }; cs.attachPrimitive(rf); H.refs = rf;
    const cd = candidates(s); if (!autoSel[s]) { autoSel[s] = 1; if (cd.top[0]) sel.add(cd.top[0].key); }
    const chosen = cd.all.filter(x => sel.has(x.key) && x.t1 != null);
    H.plan = null; if (chosen.length) { const rr = rrLayer(CL); rr.data = { t0: bars[bars.length - 1][0], items: chosen.map(x => ({ entry: x.entry, stop: x.stop, t1: x.t1, rr: x.r, name: x.layer === '단기' ? x.name : '장기 ' + x.name })) }; cs.attachPrimitive(rr); H.plan = rr; }
    const A = atr(bars.slice(-200), 14), pt = pattern(bars, A);
    H.pat = null; H.patName = null; if (pt) { const pa = patLayer(CL); pa.data = pt; cs.attachPrimitive(pa); H.pat = pa; H.patName = pt.name; }
    $('#patLabel').innerHTML = pt ? `패턴: <b>${pt.name}</b> · 피벗 고점 ${pt.nH}·저점 ${pt.nL} · 오차 ${pt.err.toFixed(2)} ATR <span class="calc">시안 계산 · 봇 미사용</span>` : '';
    // 지표
    const closes = bars.map(r => r[4]), e20 = ema(closes, 20), e50 = ema(closes, 50), quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    H.ema = [chart.addLineSeries({ ...quiet, color: '#d9a441', lineWidth: 1 }), chart.addLineSeries({ ...quiet, color: '#8a8780', lineWidth: 1 })];
    H.ema[0].setData(bars.map((r, i) => ({ time: r[0], value: e20[i] }))); H.ema[1].setData(bars.map((r, i) => ({ time: r[0], value: e50[i] })));
    let day = null, pv = 0, vv2 = 0; const vw = bars.map(r => { const d = Math.floor((r[0] + 9 * 3600) / 86400); if (d !== day) { day = d; pv = 0; vv2 = 0; } const tp = (r[2] + r[3] + r[4]) / 3; pv += tp * r[5]; vv2 += r[5]; return { time: r[0], value: vv2 ? pv / vv2 : tp }; });
    H.vwap = [chart.addLineSeries({ ...quiet, color: '#9b7bd6', lineWidth: 1 })]; H.vwap[0].setData(vw);
    const bb = bars.map((r, i) => { if (i < 19) return null; const w = closes.slice(i - 19, i + 1), m = w.reduce((a, b) => a + b, 0) / 20, sd = Math.sqrt(w.reduce((a, b) => a + (b - m) ** 2, 0) / 20); return [r[0], m + 2 * sd, m - 2 * sd]; }).filter(Boolean);
    H.bb = [0, 1].map(j => { const sr = chart.addLineSeries({ ...quiet, color: 'rgba(110,139,179,0.8)', lineWidth: 1 }); sr.setData(bb.map(x => ({ time: x[0], value: x[1 + j] }))); return sr; });
    // 아래 지표 칸(시간축 공유, 봉 시각 as-of 정렬)
    const dur = DUR[tf];
    const asOf = (src, gapMax) => { if (!src.length) return []; const out = []; let j = 0; const t0 = src[0][0], t1 = src[src.length - 1][0] + gapMax;
      for (const r of bars) { const tt = r[0] + dur - 1; if (tt < t0 || r[0] > t1) continue; while (j + 1 < src.length && src[j + 1][0] <= tt) j++; out.push({ time: r[0], value: src[j][1] }); } return out; };
    const pane = (id, top, bottom) => chart.priceScale(id).applyOptions({ scaleMargins: { top, bottom }, visible: false });
    chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false }).setData(bars.map(r => ({ time: r[0], value: r[5], color: r[4] >= r[1] ? 'rgba(255,90,106,0.45)' : 'rgba(77,143,255,0.45)' }))); pane('vol', 0.62, 0.27);
    let acc = 0; const cvd = asOf(S[s].cvd.map(r => [r[0], (acc += r[1])]), 900);
    if (cvd.length) { chart.addLineSeries({ priceScaleId: 'cvd', color: css('--accent'), lineWidth: 1.5, ...quiet }).setData(cvd); pane('cvd', 0.62, 0.27); }
    const oiD = asOf(S[s].oi, 900); if (oiD.length) { chart.addAreaSeries({ priceScaleId: 'oi', lineColor: css('--ok'), topColor: 'rgba(55,207,163,0.22)', bottomColor: 'rgba(55,207,163,0.02)', lineWidth: 1.5, ...quiet }).setData(oiD); pane('oi', 0.75, 0.14); }
    const lsD = asOf(S[s].lsr, 900); if (lsD.length) { chart.addLineSeries({ priceScaleId: 'lsr', color: '#c4c2bc', lineWidth: 1, ...quiet }).setData(lsD); pane('lsr', 0.75, 0.14); }
    const fuD = asOf(S[s].funding, 8 * 3600); if (fuD.length) { chart.addHistogramSeries({ priceScaleId: 'fund', priceLineVisible: false, lastValueVisible: false }).setData(fuD.map(d => ({ ...d, color: d.value >= 0 ? 'rgba(255,90,106,0.55)' : 'rgba(77,143,255,0.55)' }))); pane('fund', 0.88, 0.01); }
    const L0 = S[s].live;
    $('#paneVol').innerHTML = `거래량 · <span style="color:var(--accent)">테이커 순매수 누적(CVD)</span>`;
    $('#paneOi').innerHTML = `<span class="okc">미결제약정</span> ${L0.oi == null ? '' : L0.oi.toLocaleString('en-US', { maximumFractionDigits: 0 })} (7일 ${pct(oiChange7(s), 1)}) · 롱숏비 ${L0.lsr == null ? '' : L0.lsr.toFixed(2)}`;
    $('#paneFund').innerHTML = `펀딩 ${L0.funding_pct == null ? '' : L0.funding_pct.toFixed(4) + '%'}`;
    // 1분 갱신 때는 보던 확대·위치를 유지한다
    chart.timeScale().setVisibleLogicalRange(keepRange || { from: bars.length - SPAN[tf], to: bars.length + 28 }); keepRange = null;
    applyOv(); buildBook(s); buildSynth(s); buildLadder(s); buildDeriv(s); buildOpt(s);
  }
  // 오더북: 공개 스냅샷에서 시작, 이후 움직임은 시안용 흉내(실제 데스크 = 상주 엔진 depth 스트림)
  let bookTimer = null, book = null;
  function renderBook(s) {
    const asks = book.asks.slice(0, 12), bids = book.bids.slice(0, 12), mx = Math.max(...[...asks, ...bids].map(r => r[1]));
    let ca = 0; const askRows = asks.map(r => (ca += r[1], [r[0], r[1], ca])).reverse();
    let cb = 0; const bidRows = bids.map(r => (cb += r[1], [r[0], r[1], cb]));
    const row = (side, r) => `<div class="r ${side}"><div class="d" style="width:${r[1] / mx * 100}%"></div><span>${fp(s, r[0])}</span><span>${r[1].toLocaleString('en-US', { maximumFractionDigits: 3 })}</span><span class="faint">${r[2].toLocaleString('en-US', { maximumFractionDigits: 2 })}</span></div>`;
    const spread = book.asks[0][0] - book.bids[0][0];
    $('#ob').innerHTML = `<div class="r hdr"><span>가격</span><span>수량</span><span>누적</span></div>` + askRows.map(r => row('ask', r)).join('') + `<div class="mid"><b class="num">${fp(s, (book.asks[0][0] + book.bids[0][0]) / 2)}</b><span class="faint">스프레드 ${fp(s, spread)} · ${(spread / book.bids[0][0] * 1e4).toFixed(2)}bp</span></div>` + bidRows.map(r => row('bid', r)).join('');
    const sb = book.bids.slice(0, 20).reduce((a, r) => a + r[1], 0), sa = book.asks.slice(0, 20).reduce((a, r) => a + r[1], 0);
    $('#imb').style.width = (sb / (sb + sa) * 100) + '%'; $('#imbTxt').textContent = (sb / (sb + sa) * 100).toFixed(0) + '% 매수';
    const svg = $('#depth'); svg.innerHTML = ''; const W = 320, Hh = 110, B = book.bids.slice(0, 20), K = book.asks.slice(0, 20), pLo = B[B.length - 1][0], pHi = K[K.length - 1][0];
    let c1 = 0, c2 = 0; const bc = B.map(r => [r[0], (c1 += r[1])]), kc = K.map(r => [r[0], (c2 += r[1])]), cm = Math.max(c1, c2);
    const x = v => (v - pLo) / (pHi - pLo) * W, y = v => Hh - 14 - v / cm * (Hh - 22);
    const area = (arr, col) => { const line = arr.map(a => `${x(a[0])},${y(a[1])}`).join('L'); mk('path', { d: `M${line}L${x(arr[arr.length - 1][0])},${Hh - 14}L${x(arr[0][0])},${Hh - 14}Z`, fill: col, opacity: 0.25 }, svg); mk('path', { d: 'M' + line, fill: 'none', stroke: col, 'stroke-width': 1.4 }, svg); };
    area(bc, css('--up')); area(kc, css('--down'));
    mk('text', { x: 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'font-family': 'IBM Plex Mono' }, svg).textContent = fp(s, pLo); mk('text', { x: W - 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'text-anchor': 'end', 'font-family': 'IBM Plex Mono' }, svg).textContent = fp(s, pHi);
    mk('text', { x: W / 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'text-anchor': 'middle', 'font-family': 'IBM Plex Sans KR' }, svg).textContent = '누적 깊이(20단)';
  }
  // 호가: 데스크 서버 옆 중계(crypto_book_relay.py — 바이낸스 공개 depth 20단 500ms)가 쓰는 스냅샷을 1초마다 읽는다.
  let bookTimer2 = null, bookSym = null;
  function buildBook(s) {
    if (bookSym === s && bookTimer2) return;
    clearInterval(bookTimer2); bookSym = s; book = null; bookLive = false; $('#obMeta').innerHTML = '호가 중계 연결 중…';
    const pull = async () => {
      if ($('#pg-obs').hidden) return;
      try {
        const r = await fetch(`/api/v1/feed/book/${s}.json`, { cache: 'no-store' }); if (!r.ok) throw new Error(r.status);
        const m = await r.json(), age = Date.now() / 1000 - m.at;
        book = { bids: m.b, asks: m.a }; bookLive = age < 10; renderBook(s);
        $('#obMeta').innerHTML = bookLive ? `실시간 · 바이낸스 공개 깊이 20단 · ${age.toFixed(1)}초 전` : `<span class="warnc">호가 중계 ${Math.round(age)}초 지연</span>`;
        const g = $('#gBook'); if (g) g.textContent = bookLive ? '실시간' : '지연';
      } catch (e) { bookLive = false; $('#obMeta').innerHTML = '<span class="warnc">호가 중계 응답 없음</span>'; $('#ob').innerHTML = '<p class="faint" style="font-size:12.5px">데스크 서버의 호가 중계(crypto_book_relay)가 응답하지 않습니다 — 데스크 서버를 다시 켜면 함께 올라옵니다.</p>'; }
    };
    pull(); bookTimer2 = setInterval(pull, 1000);
  }
  function buildScen(s, sc) {
    if (!sc.list.length) { $('#scenGrid').innerHTML = `<p class="faint">${s} — 위아래 강한 구간이 없습니다.</p>`; return; }
    const p = last(s);
    $('#scenGrid').innerHTML = sc.list.map(x => {
      const w = x.r == null ? 0 : Math.min(100, x.r / 3 * 100), z = x.zone;
      const st = x.r == null ? ['dead', '다음 구간 없음'] : !x.ok ? ['dead', '여유 R 부족'] : Math.abs(x.dist) < 0.5 ? ['best', '접근 중'] : ['', '대기'];
      return `<div class="sc ${st[0]}"><h3><span>${x.name} <span class="side ${x.side}">${x.side === 'long' ? '롱' : '숏'}</span></span><span class="chip">${st[1]}</span></h3>
        <span class="muted">${zname(z, p)} <b class="num" style="color:var(--ink)">${fp(s, z.lo)}–${fp(s, z.hi)}</b> <span class="faint">${zwhy(z)} · 진입가까지 ${pct(x.dist, 2)}</span></span>
        ${x.inner.length ? `<span class="faint" style="font-size:12.5px">구간 안 단기 레벨: ${x.inner.map(q => `<b class="num" style="color:var(--ink2)">${fp(s, q.p)}</b>`).join(' · ')}</span>` : ''}
        <dl class="stg"><dt>발화</dt><dd>${x.trig}</dd>${x.stages.map((t, i) => `<dt>${i + 1}단계</dt><dd>${t}</dd>`).join('')}
        <dt>진입</dt><dd class="num">${fp(s, x.entry)}</dd><dt>손절</dt><dd class="num">논지 ${fp(s, x.stop)} · 비상 ${fp(s, x.emerg)} <span class="faint">(4H ATR ${fp(s, sc.A)})</span></dd>
        <dt>목표</dt><dd class="num">${x.t1 == null ? '—' : 'T1 ' + fp(s, x.t1)}${x.t2 == null ? '' : ' · T2 ' + fp(s, x.t2)} <span class="faint">다음 강한 구간</span></dd><dt>무효화</dt><dd>${x.inval}</dd>
        <dt>관리</dt><dd class="faint">T1에서 전술분 익절, 러너는 다음 구간까지 · 정렬에 따라 비중 조정(관리 매트릭스)</dd></dl>
        <div class="rr"><div class="pn-h" style="font-size:12.5px"><span class="faint">여유 R = T1까지 ÷ 손절까지</span><b class="num ${x.ok ? 'okc' : 'badc'}">${x.r == null ? '—' : x.r.toFixed(2) + 'R'}</b></div><div class="track"><i style="width:${w}%;background:${x.ok ? css('--ok') : css('--bad')}"></i><span class="need" style="left:${1.2 / 3 * 100}%"></span></div><div class="pn-h faint" style="font-size:11px"><span>0R</span><span>하한 1.2R</span><span>3R</span></div></div></div>`;
    }).join('');
  }
  function buildLadder(s) {
    const svg = $('#ladder'); svg.innerHTML = ''; const W = 360, Hh = 420, p = last(s), lo = p * 0.85, hi = p * 1.15, y = v => 22 + (hi - v) / (hi - lo) * (Hh - 46);
    [-0.1, -0.05, 0.05, 0.1].forEach(k => { const v = p * (1 + k); mk('line', { x1: 40, x2: W, y1: y(v), y2: y(v), stroke: css('--line'), 'stroke-dasharray': '2 4' }, svg); mk('text', { x: 0, y: y(v) + 4, fill: css('--ink3'), 'font-size': 10.5, 'font-family': 'IBM Plex Mono' }, svg).textContent = pct(k * 100, 0); });
    mk('text', { x: 48, y: 11, fill: css('--ink2'), 'font-size': 11, 'font-family': 'IBM Plex Sans KR' }, svg).textContent = '제안 구조';
    mk('text', { x: W, y: 11, fill: css('--ink2'), 'font-size': 11, 'text-anchor': 'end', 'font-family': 'IBM Plex Sans KR' }, svg).textContent = `엔진 지도 · ±3% 안 ${HI(s).n_engine_near}개`;
    HI(s).strong.filter(z => z.hi > lo && z.lo < hi).forEach((z, i) => { const role = zrole(z, p), col = role === 'res' ? css('--up') : role === 'sup' ? css('--down') : css('--accent'), strong = z.tier === '강', op = strong ? 0.7 : 0.4;
      const r = mk('rect', { x: 48, y: y(z.hi), width: strong ? 150 : 110, height: Math.max(3, y(z.lo) - y(z.hi)), fill: col, opacity: op, rx: 2 }, svg);
      mk('text', { x: 52, y: y(z.hi) + Math.min(12, Math.max(3, y(z.lo) - y(z.hi)) / 2 + 4), fill: css('--ink'), 'font-size': 10, 'font-family': 'IBM Plex Mono' }, svg).textContent = `${fp(s, z.lo)}–${fp(s, z.hi)}`;
      if (visible()) r.animate([{ opacity: 0, transform: 'translateX(-8px)' }, { opacity: op, transform: 'none' }], { duration: 420, delay: i * 40, easing: 'cubic-bezier(.22,1,.36,1)', fill: 'backwards' }); });
    HI(s).short.forEach(q => mk('line', { x1: 48, x2: 210, y1: y(q.p), y2: y(q.p), stroke: q.role === 'sup' ? css('--down') : css('--up'), 'stroke-dasharray': '3 3', 'stroke-width': 1 }, svg));
    S[s].levels.filter(z => z.blocking && z.hi > lo && z.lo < hi).forEach(z => { const role = roleOf(z, p); mk('rect', { x: 250, y: y(z.hi), width: 60, height: Math.max(1.5, y(z.lo) - y(z.hi)), fill: role === 'res' ? css('--up') : role === 'sup' ? css('--down') : css('--accent'), opacity: 0.45 }, svg); });
    if (!S[s].levels.length) mk('text', { x: 280, y: Hh / 2, fill: css('--ink3'), 'font-size': 11, 'text-anchor': 'middle', 'font-family': 'IBM Plex Sans KR' }, svg).textContent = '엔진 지도 없음';
    mk('line', { x1: 40, x2: W, y1: y(p), y2: y(p), stroke: css('--accent'), 'stroke-width': 1.5 }, svg);
    mk('text', { x: 0, y: y(p) + 4, fill: css('--accent'), 'font-size': 10.5, 'font-family': 'IBM Plex Sans KR' }, svg).textContent = '현재';
    mk('text', { x: 48, y: Hh - 4, fill: css('--ink3'), 'font-size': 10.5, 'font-family': 'IBM Plex Sans KR' }, svg).textContent = '넓은 막대 = 강한 구간 · 점선 = 단기';
  }
  function miniLine(svg, arr, W, Hh, color) {
    svg.innerHTML = ''; if (arr.length < 2) return; const vs = arr.map(r => r[1]), lo = Math.min(...vs), hi = Math.max(...vs);
    const pts = vs.map((v, i) => [i / (vs.length - 1) * (W - 4), 4 + (hi - v) / (hi - lo || 1) * (Hh - 8)]);
    drawIn(mk('path', { d: 'M' + pts.map(p => p.join(',')).join('L'), fill: 'none', stroke: color, 'stroke-width': 1.4 }, svg));
  }
  function buildDeriv(s) {
    const L0 = S[s].live, wk = Date.now() / 1000 - 7 * 86400, f = a => a.filter(r => r[0] >= wk);
    const rows = [['미결제약정', L0.oi == null ? '—' : L0.oi.toLocaleString('en-US', { maximumFractionDigits: 0 }), `7일 ${pct(oiChange7(s), 1)}`, f(S[s].oi), css('--ok')],
      ['펀딩(8시간)', L0.funding_pct == null ? '—' : L0.funding_pct.toFixed(4) + '%', L0.funding_pct > 0.03 ? '롱 과열' : L0.funding_pct < -0.01 ? '숏 우세' : '중립', f(S[s].funding), css('--accent')],
      ['롱숏 비율 (전체 · 상위)', `${L0.lsr == null ? '—' : L0.lsr.toFixed(2)} · ${L0.top_lsr == null ? '—' : L0.top_lsr.toFixed(2)}`, L0.lsr > 2 ? '개인 롱 쏠림' : '균형', f(S[s].lsr), '#c4c2bc'],
      ['하이퍼리퀴드 OI', L0.hl_oi == null ? '—' : L0.hl_oi.toLocaleString('en-US', { maximumFractionDigits: 0 }), L0.oi ? `바이낸스의 ${(L0.hl_oi / L0.oi * 100).toFixed(0)}%` : '', [], ''],
      ['최근 1분 테이커', L0.trades.length ? (() => { const t = L0.trades[L0.trades.length - 1]; return `${(t[1] / (t[1] + t[2]) * 100).toFixed(0)}% 매수`; })() : '—', '체결 공격 방향', L0.trades.map(t => [t[0], t[1] / (t[1] + t[2] || 1)]), css('--up')]];
    $('#derivBox').innerHTML = rows.map(([k, v, d], i) => `<div style="display:grid;grid-template-columns:auto 120px;justify-content:start;gap:14px;align-items:center;border-bottom:1px solid var(--line);padding-bottom:10px"><div><span class="faint" style="font-size:12.5px">${k}</span><div><b class="num" style="font-size:18px">${v}</b> <span class="muted" style="font-size:12.5px">${d}</span></div></div><svg viewBox="0 0 120 34" style="width:120px;height:34px" id="dv${i}"></svg></div>`).join('');
    rows.forEach((r, i) => { if (r[3].length) miniLine($('#dv' + i), r[3], 120, 34, r[4]); });
  }
  // ── BTC 옵션(데리비트 공개 호가 요약으로 계산): 행사가별 미결제·감마, 감마 반전, 만기별 맥스페인·ATM IV·25델타 스큐 ──
  function buildOpt(s) {
    const O = D.opt, has = s === 'BTC' && !!O;
    $('#optSection').hidden = !has; if (!has) return;
    const p = last(s), nx = O.pains.slice().sort((a, b) => b[3] - a[3])[0];
    $('#optChips').innerHTML = [['감마 노출', `${O.gex_total_m >= 0 ? '+' : ''}${O.gex_total_m.toFixed(0)}M`, O.gex_total_m >= 0 ? '딜러가 움직임을 눌러 줌' : '딜러가 움직임을 키움'], ['감마 반전', fp(s, O.flip), p > O.flip ? `현재가가 ${pct((p / O.flip - 1) * 100, 1)} 위` : '현재가가 아래'],
      ['콜 월 · 풋 월', `${fp(s, O.call_wall)} · ${fp(s, O.put_wall)}`, '현재가 위·아래 최대 미결제'], ['풋/콜', `미결제 ${O.pc_oi.toFixed(2)} · 거래 ${O.pc_vol == null ? '—' : O.pc_vol.toFixed(2)}`, O.pc_oi < 0.7 ? '콜 쪽 쏠림' : '균형'],
      ['내재 vs 실현', `${O.dvol} vs ${O.rv30}`, O.dvol < O.rv30 ? '옵션이 싸다 — 변동 확대 대비' : '옵션이 비싸다'], ['최대 만기 맥스페인', nx ? `${fp(s, nx[2])} (${nx[0]})` : '—', nx ? `${nx[1].toFixed(0)}일 뒤 · 미결제 ${Math.round(nx[3]).toLocaleString('en-US')} BTC` : '']]
      .map(([k, v, m]) => `<div><span class="faint" style="font-size:12px">${k}</span><div><b class="num" style="font-size:16px">${v}</b></div><span class="muted" style="font-size:12px">${m}</span></div>`).join('');
    // 1) 행사가별 미결제(콜 위 · 풋 아래 막대) + 순감마 막대
    const ks = O.strikes.filter(k => k[0] >= p * 0.75 && k[0] <= p * 1.3), W = 640, Hh = 230, x = k => 40 + (k - p * 0.75) / (p * 0.55) * (W - 60), mo = Math.max(...ks.map(k => Math.max(k[1], k[2]))), mg = Math.max(...ks.map(k => Math.abs(k[3])));
    let svg = `<svg viewBox="0 0 ${W} ${Hh}" class="svgbox"><line x1="40" x2="${W - 20}" y1="100" y2="100" stroke="${css('--line2')}"/>`;
    ks.forEach(k => { const cx = x(k[0]); svg += `<rect x="${cx - 2}" y="${100 - k[1] / mo * 80}" width="4" height="${k[1] / mo * 80}" fill="${css('--up')}" opacity="0.75"/><rect x="${cx - 2}" y="100" width="4" height="${k[2] / mo * 80}" fill="${css('--down')}" opacity="0.75"/>`;
      svg += `<rect x="${cx - 2}" y="${k[3] >= 0 ? 205 - k[3] / mg * 20 : 205}" width="4" height="${Math.abs(k[3]) / mg * 20}" fill="${k[3] >= 0 ? css('--ok') : css('--bad')}"/>`; });
    [[p, css('--accent'), '현재'], [O.flip, css('--vio'), '감마 반전'], [nx ? nx[2] : null, css('--ink2'), '맥스페인']].forEach(([v, c, t], i) => { if (v == null) return; svg += `<line x1="${x(v)}" x2="${x(v)}" y1="14" y2="${Hh - 6}" stroke="${c}" stroke-dasharray="${i ? '3 3' : ''}"/><text x="${x(v) + 4}" y="${12 + i * 15}" fill="${c}" font-size="11" font-family="IBM Plex Sans KR">${t} ${fp(s, v)}</text>`; });
    [p * 0.8, p * 0.9, p * 1.1, p * 1.2].forEach(v => { svg += `<text x="${x(v)}" y="${Hh - 2}" fill="${css('--ink3')}" font-size="10" text-anchor="middle" font-family="IBM Plex Mono">${Math.round(v / 1000)}k</text>`; });
    svg += `<text x="0" y="60" fill="${css('--up')}" font-size="10.5" font-family="IBM Plex Sans KR">콜</text><text x="0" y="140" fill="${css('--down')}" font-size="10.5" font-family="IBM Plex Sans KR">풋</text><text x="0" y="205" fill="${css('--ok')}" font-size="10.5" font-family="IBM Plex Sans KR">순감마</text></svg>`;
    $('#optStrike').innerHTML = svg;
    // 2) 만기 구조: ATM IV 선 + 25델타 스큐 막대
    const tm = O.term.filter(t => t[4] > 300), W2 = 420, H2 = 200, ivs = tm.map(t => t[2]), lo = Math.min(...ivs) - 2, hi = Math.max(...ivs) + 2, xx = i => 30 + i / Math.max(1, tm.length - 1) * (W2 - 50), yy = v => 20 + (hi - v) / (hi - lo) * 110;
    let s2 = `<svg viewBox="0 0 ${W2} ${H2}" class="svgbox"><path d="M${tm.map((t, i) => `${xx(i)},${yy(t[2])}`).join('L')}" fill="none" stroke="${css('--accent')}" stroke-width="1.8"/>`;
    tm.forEach((t, i) => { s2 += `<circle cx="${xx(i)}" cy="${yy(t[2])}" r="2.5" fill="${css('--accent')}"/><text x="${xx(i)}" y="${yy(t[2]) - 6}" fill="${css('--ink2')}" font-size="10" text-anchor="middle" font-family="IBM Plex Mono">${t[2]}</text>`;
      if (t[3] != null) s2 += `<rect x="${xx(i) - 5}" y="${t[3] >= 0 ? 165 - Math.min(20, t[3] * 8) : 165}" width="10" height="${Math.min(20, Math.abs(t[3]) * 8)}" fill="${t[3] >= 0 ? css('--down') : css('--up')}" opacity="0.8"/>`;
      s2 += `<text x="${xx(i)}" y="${H2 - 2}" fill="${css('--ink3')}" font-size="9.5" text-anchor="middle" font-family="IBM Plex Mono">${t[1] < 1 ? '<1' : t[1].toFixed(0)}일</text>`; });
    s2 += `<line x1="20" x2="${W2 - 10}" y1="165" y2="165" stroke="${css('--line2')}"/><text x="0" y="14" fill="${css('--accent')}" font-size="10.5" font-family="IBM Plex Sans KR">ATM 내재변동성(%)</text><text x="0" y="138" fill="${css('--ink3')}" font-size="10.5" font-family="IBM Plex Sans KR">25델타 스큐 · 파랑 = 풋이 비쌈</text></svg>`;
    $('#optTerm').innerHTML = s2;
    $('#optPain').innerHTML = `<table class="t"><thead><tr><th>만기</th><th>남은 일</th><th>맥스페인</th><th>현재가 대비</th><th>미결제(BTC)</th></tr></thead><tbody>${O.pains.map(r => `<tr><td class="num">${r[0]}</td><td class="num">${r[1].toFixed(0)}</td><td class="num">${fp(s, r[2])}</td><td class="num ${cls(r[2] - p)}">${pct((r[2] / p - 1) * 100, 1)}</td><td class="num muted">${Math.round(r[3]).toLocaleString('en-US')}</td></tr>`).join('')}</tbody></table>`;
  }
  // ── 브리핑: BTC 옵션 요약 · 알트 시즌 신호 ──
  function briefOpt() {
    const O = D.opt, p = last('BTC'); if (!O) return;
    $('#optBrief').innerHTML = `<dl class="kv num" style="margin:0"><dt>감마 노출</dt><dd>${O.gex_total_m >= 0 ? '+' : ''}${O.gex_total_m.toFixed(0)}M</dd><dt>감마 반전</dt><dd>${fp('BTC', O.flip)} <span class="faint">${pct((O.flip / p - 1) * 100, 1)}</span></dd><dt>콜 월 · 풋 월</dt><dd>${Math.round(O.call_wall / 1000)}k · ${Math.round(O.put_wall / 1000)}k</dd><dt>풋/콜 미결제</dt><dd>${O.pc_oi.toFixed(2)}</dd><dt>내재 vs 실현</dt><dd>${O.dvol} · ${O.rv30}</dd></dl>
      <p class="muted" style="font-size:12.5px;margin-top:6px">${p > O.flip ? '감마 반전 위 — 딜러 헤지가 급등락을 눌러 주는 구간' : '감마 반전 아래 — 움직임이 커지기 쉬운 구간'}. ${O.dvol < O.rv30 ? '내재변동성이 실현보다 낮아 변동 확대에 대비.' : ''}</p>`;
  }
  function briefAlt() {
    const A = D.alt; if (!A) return;
    const eb = A.ethbtc.slice(-365), ma50 = eb.slice(-50).reduce((a, r) => a + r[1], 0) / 50, ebNow = eb[eb.length - 1][1], eb30 = (ebNow / eb[eb.length - 31][1] - 1) * 100;
    const bk = A.basket, bk30 = (bk[bk.length - 1][1] / bk[bk.length - 31][1] - 1) * 100, o90 = Object.values(A.rel90).filter(v => v > 0).length, o30 = Object.values(A.rel30).filter(v => v > 0).length;
    const sc = (ebNow > ma50 && eb30 > 5 ? 1 : 0) + (bk30 > 0 ? 1 : 0) + (o90 >= 3 ? 1 : 0);
    const verdict = sc >= 2 ? '알트 순환 초기 신호' : sc === 1 ? '혼재 — BTC 주도 속 일부 알트 강세' : 'BTC 주도';
    $('#altBox').innerHTML = `<div class="regime"><span class="rg">BTC 도미넌스 <b class="num">${A.btc_d}%</b></span><span class="rg">ETH <b class="num">${A.eth_d}%</b></span><span class="rg">스테이블 <b class="num">${A.stable_d}%</b></span><span class="rg">전체 시총 <b class="num">$${A.mcap_t.toFixed(2)}T</b> <span class="${cls(A.mcap_24h)} num">${pct(A.mcap_24h, 1)}</span></span><span class="rg">판정 <b>${verdict}</b></span></div>
      <div class="row2" style="margin-top:8px"><div><div class="pn-h"><span class="faint" style="font-size:12px">ETH/BTC 1년 · 점선 = 50일 평균</span><span class="num ${cls(eb30)}" style="font-size:12px">30일 ${pct(eb30, 1)}</span></div><svg class="svgbox" id="ebChart" viewBox="0 0 400 120"></svg></div>
      <div><div class="pn-h"><span class="faint" style="font-size:12px">알트 4종 바스켓 / BTC 1년</span><span class="num ${cls(bk30)}" style="font-size:12px">30일 ${pct(bk30, 1)}</span></div><svg class="svgbox" id="bkChart" viewBox="0 0 400 120"></svg></div></div>
      <p class="muted" style="font-size:12.5px">BTC보다 강한 메이저 알트: 30일 ${o30}/4 · 90일 ${o90}/4 (${Object.entries(A.rel90).map(([k, v]) => `${k} ${pct(v, 1)}`).join(' · ')}). 판정 규칙 = ETH/BTC가 50일 평균 위에서 30일 +5%↑, 바스켓/BTC 30일 상승, 90일 기준 3/4 이상 BTC 초과(알트코인 시즌 지수의 75% 기준을 메이저 4종에 적용).</p>
      <p class="faint" style="font-size:12px">도미넌스는 지금 값만 <span class="real">실제</span>(CoinGecko 공개). 이력은 무료 소스가 없어 매일 기록하는 수집이 필요합니다 — 쌓이면 "도미넌스 하락 + BTC 상승" 같은 순환 신호를 직접 봅니다.</p>`;
    lineSvg($('#ebChart'), eb, 400, 120, css('--vio'), v => v.toFixed(4), [kday(eb[0][0]), kday(eb[eb.length - 1][0])]);
    const y = v => { const vs = eb.map(r => r[1]), lo = Math.min(...vs), hi = Math.max(...vs); return 10 + (hi - v) / (hi - lo || 1) * 90; }; mk('line', { x1: 6, x2: 344, y1: y(ma50), y2: y(ma50), stroke: css('--ink2'), 'stroke-dasharray': '4 3' }, $('#ebChart'));
    lineSvg($('#bkChart'), bk, 400, 120, css('--ok'), v => v.toFixed(2), [kday(bk[0][0]), kday(bk[bk.length - 1][0])]);
  }
  // ── 종합 해석: 신호별 판정(−2~+2) × 가중치 → 지평별 점수(−100~+100). 초기 가중치·임계값은 문헌·업계 관행 기준이고 섀도우로 다듬는다 ──
  const emaLast = (vals, n) => { const k = 2 / (n + 1); let e = vals[0]; vals.forEach(v => { e = v * k + e * (1 - k); }); return e; };
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const step = (x, cuts) => { for (const [lim, sc] of cuts) if (x >= lim) return sc; return cuts[cuts.length - 1][1]; };
  const usChg = (id, n) => { const a = (D.us_daily[id] || []).map(r => r[1] / 1e8); return a.length > n ? (a[a.length - 1] / a[a.length - 1 - n] - 1) * 100 : null; };
  const usLast = id => { const a = D.us_daily[id] || []; return a.length ? a[a.length - 1][1] / 1e8 : null; };
  const RULES = [
    ['단기', '4시간 모멘텀', 1.0, '±0.5% → ±1, ±1.5% → ±2', '단기 시계열 모멘텀(Liu·Tsyvinski 2021 크립토 모멘텀)'],
    ['단기', '테이커 매수 비중(15분)', 0.8, '55%↑ +1 · 65%↑ +2 · 45%↓ −1 · 35%↓ −2', '주문흐름 불균형이 단기 가격을 이끈다(Cont·Kukanov·Stoikov 2014)'],
    ['단기', '호가 잔량 불균형(20단)', 0.4, '매수 60%↑ +1 · 40%↓ −1', '깊이 불균형은 신호가 약하고 허수 주문 위험 → 낮은 가중'],
    ['단기', '청산 군집 자석(±3%)', 0.6, '위 숏 청산이 아래 롱 청산의 1.5배↑ +1, 반대 −1', '청산 연쇄로 가격이 군집 쪽으로 끌리는 업계 관행'],
    ['단기·중기', '펀딩 쏠림', 0.6, '0.05%↑ −1 · 0.1%↑ −2 · −0.03%↓ +1(쏠림 반대)', '바이낸스 기준 금리 0.01%/8h, 과열 구간 역발상'],
    ['중기', '가격 × 미결제약정(7일)', 1.0, '가격↑OI↑ +1 · 가격↑OI↓ +0.5 · 가격↓OI↑ −1 · 가격↓OI↓ −0.5, 변화 3%↑면 ×2', '파생 포지션 해석의 표준 사분면'],
    ['중기', '롱숏비(개인 계정) 역발상', 0.6, '2.5↑ −1 · 3.5↑ −2 · 0.8↓ +1, 상위 트레이더가 더 롱이면 +0.5', '개인 쏠림 반대편 우위(바이낸스 롱숏비 관행)'],
    ['중기', '강한 구간 안 위치', 1.0, '강한 지지 2% 이내 +1 · 강한 저항 2% 이내 −1 · 구간 안 하단 +0.5 / 상단 −0.5', '매물대·지지저항(VPVR) 반응'],
    ['중기', '4시간 추세(EMA 20·50)', 1.0, '가격>EMA20>EMA50 +2 · 가격>EMA50 +1 · 반대 −1/−2', '추세 추종(Moskowitz·Ooi·Pedersen 2012)'],
    ['중기', 'BTC 대비 상대강도(30일)', 0.6, '+5%↑ +1 · −5%↓ −1 (알트만)', '알트는 BTC 베타 위에 상대강도만큼 더 움직인다'],
    ['중기', '옵션 25델타 스큐(약 30일)', 0.5, '풋이 3%p↑ 비쌈 −1 · 콜이 2%p↑ 비쌈 +1 (BTC만)', '스큐 = 하방 보험 수요(공포) 지표'],
    ['중기', '옵션 풋/콜 미결제(전체)', 0.3, '0.7↓ +0.5 · 1.0↑ −0.5 (BTC만)', '콜 쏠림 = 상방 기대'],
    ['중기', '공포·탐욕', 0.5, '80↑ −1 · 20↓ +1 · 55~75 +0.5 · 25~45 −0.5', 'alternative.me 구간 정의 + 극단 역발상'],
    ['장기', '일봉 추세(EMA 50·200)', 1.2, '가격>EMA50>EMA200 +2 · 가격>EMA200 +1 · 반대 −1/−2', '200일선 체제 판단(Faber 2007 계열)'],
    ['장기', '스테이블코인 공급(30일)', 0.8, '+2%↑ +1 · +4%↑ +2 · −1%↓ −1', '스테이블코인 = 대기 매수력(온체인 리서치 관행)'],
    ['장기', '달러·금리·VIX', 0.6, 'DXY 30일 +2%↑ −1 / −2%↓ +1 · VIX 25↑ −1 / 15↓ +0.5', 'BTC와 달러·위험회피의 역상관(기간 의존)']];
  function signals(s) {
    const p = last(s), m1 = S[s].m1, out = [], add = (hz, name, sc, val, mean) => { const r = RULES.find(x => x[1] === name); out.push({ hz, name, sc: clamp(sc, -2, 2), w: r ? r[2] : 0.5, val, mean }); };
    const c4 = change(s, 4); add('단기', '4시간 모멘텀', step(c4, [[1.5, 2], [0.5, 1], [-0.5, 0], [-1.5, -1], [-Infinity, -2]]), pct(c4), c4 >= 0.5 ? '단기 상승 흐름' : c4 <= -0.5 ? '단기 하락 흐름' : '방향 약함');
    const tr = S[s].live.trades.slice(-15), tb = tr.reduce((a, t) => a + t[1], 0), ts = tr.reduce((a, t) => a + t[2], 0), tk = tb + ts ? tb / (tb + ts) : 0.5;
    add('단기', '테이커 매수 비중(15분)', tk >= 0.65 ? 2 : tk >= 0.55 ? 1 : tk <= 0.35 ? -2 : tk <= 0.45 ? -1 : 0, (tk * 100).toFixed(0) + '%', tk < 0.45 ? '시장가 매도 우세' : tk > 0.55 ? '시장가 매수 우세' : '균형');
    const bk = S[s].book; if (bk) { const sb = bk.bids.slice(0, 20).reduce((a, r) => a + r[1], 0), sa = bk.asks.slice(0, 20).reduce((a, r) => a + r[1], 0), im = sb / (sb + sa); add('단기', '호가 잔량 불균형(20단)', im > 0.6 ? 1 : im < 0.4 ? -1 : 0, (im * 100).toFixed(0) + '% 매수', im > 0.6 ? '아래 받침 두꺼움' : im < 0.4 ? '위 매도벽 두꺼움' : '균형'); }
    const up = S[s].liq.filter(q => q[0] > p && q[0] < p * 1.03).reduce((a, q) => a + q[3], 0), dn = S[s].liq.filter(q => q[1] < p && q[1] > p * 0.97).reduce((a, q) => a + q[2], 0);
    add('단기', '청산 군집 자석(±3%)', up > dn * 1.5 ? 1 : dn > up * 1.5 ? -1 : 0, `위 ${(up / (up + dn || 1) * 100).toFixed(0)}% · 아래 ${(dn / (up + dn || 1) * 100).toFixed(0)}%`, up > dn * 1.5 ? '위쪽 숏 청산이 더 많아 위로 끌림' : dn > up * 1.5 ? '아래 롱 청산이 더 많아 아래로 끌림' : '양쪽 비슷');
    const f = S[s].live.funding_pct; if (f != null) add('단기·중기', '펀딩 쏠림', f >= 0.1 ? -2 : f >= 0.05 ? -1 : f <= -0.03 ? 1 : 0, f.toFixed(4) + '%', f >= 0.05 ? '롱 과열' : f <= -0.03 ? '숏 쏠림(되감기 위험)' : '중립');
    const dp = change(s, 168), doi = oiChange7(s); if (doi != null) { let sc = dp >= 0 ? (doi >= 0 ? 1 : 0.5) : (doi >= 0 ? -1 : -0.5); if (Math.abs(dp) > 3) sc *= 2;
      add('중기', '가격 × 미결제약정(7일)', sc, `가격 ${pct(dp, 1)} · OI ${pct(doi, 1)}`, dp >= 0 ? (doi >= 0 ? '신규 롱 유입이 상승을 받침' : '숏 청산성 상승(힘 약함)') : (doi >= 0 ? '신규 숏 유입' : '롱 정리 하락')); }
    const L = S[s].live.lsr, T = S[s].live.top_lsr; if (L != null) add('중기', '롱숏비(개인 계정) 역발상', (L >= 3.5 ? -2 : L >= 2.5 ? -1 : L <= 0.8 ? 1 : 0) + (T != null && T > L ? 0.5 : 0), `${L.toFixed(2)} · 상위 ${T == null ? '—' : T.toFixed(2)}`, L >= 2.5 ? '개인이 롱에 쏠림 → 반대 우위' : T != null && T > L ? '상위 트레이더가 더 롱' : '쏠림 크지 않음');
    const hn = hnear(s); { let sc = 0, why = '구간 사이'; const b = hn.below[0], a = hn.above[0], i = hn.inside[0];
      if (i) { const pos = (p - i.lo) / (i.hi - i.lo); sc = pos < 0.35 ? 0.5 : pos > 0.65 ? -0.5 : 0; why = `${fp(s, i.lo)}–${fp(s, i.hi)} 구간 ${pos < 0.35 ? '하단' : pos > 0.65 ? '상단' : '가운데'}`; }
      if (b && b.tier === '강' && (p / b.hi - 1) < 0.02) { sc += 1; why = `강한 지지 ${fp(s, b.hi)} 바로 위`; }
      if (a && a.tier === '강' && (a.lo / p - 1) < 0.02) { sc -= 1; why = `강한 저항 ${fp(s, a.lo)} 바로 아래`; }
      add('중기', '강한 구간 안 위치', sc, why, sc > 0 ? '지지 쪽에 가까움' : sc < 0 ? '저항 쪽에 가까움' : '어느 쪽도 가깝지 않음'); }
    const c4h = S[s].h4.map(r => r[4]), e20 = emaLast(c4h, 20), e50 = emaLast(c4h, 50), t4 = p > e20 && e20 > e50 ? 2 : p > e50 ? 1 : p < e20 && e20 < e50 ? -2 : p < e50 ? -1 : 0;
    add('중기', '4시간 추세(EMA 20·50)', t4, `EMA20 ${fp(s, e20)} · EMA50 ${fp(s, e50)}`, ['강한 하락 정렬', '50선 아래', '혼조', '50선 위', '상승 정렬'][t4 + 2]);
    if (s !== 'BTC') { const r30 = (change(s, 720) - change('BTC', 720)); add('중기', 'BTC 대비 상대강도(30일)', r30 >= 5 ? 1 : r30 <= -5 ? -1 : 0, pct(r30, 1) + 'p', r30 >= 5 ? 'BTC보다 강함' : r30 <= -5 ? 'BTC보다 약함' : 'BTC와 비슷'); }
    if (s === 'BTC' && D.opt) { const t30 = D.opt.term.filter(x => x[3] != null && x[1] >= 15).sort((a, b) => Math.abs(a[1] - 30) - Math.abs(b[1] - 30))[0];
      if (t30) add('중기', '옵션 25델타 스큐(약 30일)', t30[3] >= 3 ? -1 : t30[3] <= -2 ? 1 : 0, `${t30[3] >= 0 ? '+' : ''}${t30[3]}%p (${t30[0]})`, t30[3] >= 3 ? '하방 보험 수요 큼' : t30[3] <= -2 ? '콜 선호' : '중립');
      add('중기', '옵션 풋/콜 미결제(전체)', D.opt.pc_oi <= 0.7 ? 0.5 : D.opt.pc_oi >= 1 ? -0.5 : 0, D.opt.pc_oi.toFixed(2), D.opt.pc_oi <= 0.7 ? '콜 쏠림(상방 기대)' : '중립'); }
    const fg = D.fear_greed[D.fear_greed.length - 1][1]; add('중기', '공포·탐욕', fg >= 80 ? -1 : fg <= 20 ? 1 : fg >= 55 && fg <= 75 ? 0.5 : fg >= 25 && fg <= 45 ? -0.5 : 0, String(fg), fg >= 80 ? '극탐욕 — 과열' : fg <= 20 ? '극공포 — 반대 매수' : fg >= 55 ? '탐욕 — 추세 우호' : '공포 쪽');
    const dc = S[s].d1long.map(r => r[4]), d50 = emaLast(dc, 50), d200 = emaLast(dc, 200), tl = p > d50 && d50 > d200 ? 2 : p > d200 ? 1 : p < d50 && d50 < d200 ? -2 : p < d200 ? -1 : 0;
    add('장기', '일봉 추세(EMA 50·200)', tl, `EMA50 ${fp(s, d50)} · EMA200 ${fp(s, d200)}`, ['장기 하락 정렬', '200일선 아래', '혼조', '200일선 위', '장기 상승 정렬'][tl + 2]);
    const sc = D.stablecoin, s30 = (sc[sc.length - 1][1] / sc[Math.max(0, sc.length - 31)][1] - 1) * 100; add('장기', '스테이블코인 공급(30일)', s30 >= 4 ? 2 : s30 >= 2 ? 1 : s30 <= -1 ? -1 : 0, pct(s30, 1), s30 >= 2 ? '대기 매수력 증가' : s30 <= -1 ? '유동성 유출' : '보합');
    const dx = usChg('DTWEXBGS', 21), vix = usLast('VIXCLS'); add('장기', '달러·금리·VIX', (dx == null ? 0 : dx >= 2 ? -1 : dx <= -2 ? 1 : 0) + (vix == null ? 0 : vix >= 25 ? -1 : vix <= 15 ? 0.5 : 0), `DXY 30일 ${pct(dx, 1)} · VIX ${vix == null ? '—' : vix.toFixed(1)}`, (vix != null && vix <= 15 ? '위험 선호 환경' : vix >= 25 ? '위험 회피' : '중립'));
    return out;
  }
  const HZ = ['단기', '중기', '장기'];
  function composite(sig) {
    return HZ.map(h => { const xs = sig.filter(x => x.hz.includes(h)), W = xs.reduce((a, x) => a + x.w, 0), v = W ? xs.reduce((a, x) => a + x.w * x.sc, 0) / W * 50 : 0;
      return { h, v, xs, label: v >= 40 ? '롱 강하게 우세' : v >= 15 ? '롱 우세' : v <= -40 ? '숏 강하게 우세' : v <= -15 ? '숏 우세' : '중립' }; });
  }
  // 단기 층 시나리오(설계 논의 대상): 단기 레벨 기준, 목표 = 다음 단기 레벨 또는 구간 끝
  function shortPlans(s) {
    const p = last(s), A = atr(S[s].h1.slice(-200), 14), q = HI(s).short, sup = q.filter(x => x.role === 'sup').sort((a, b) => b.p - a.p), res = q.filter(x => x.role === 'res').sort((a, b) => a.p - b.p), hn = hnear(s), L = [];
    const room = (e, st, t) => t == null ? null : Math.abs(t - e) / Math.abs(e - st);
    sup.slice(0, 2).forEach((z, i) => { const st = z.p - Math.max(0.5 * A, z.p * 0.0025), t1 = res[0] ? res[0].p : hn.inside[0] ? hn.inside[0].hi : null, t2 = res[1] ? res[1].p : null;
      L.push({ layer: '단기', name: '단기 지지 반등 롱', side: 'long', zone: { lo: z.p, hi: z.p }, lvl: z, entry: z.p, stop: st, emerg: st - 0.1 * A, t1, t2, r: room(z.p, st, t1), dist: (z.p / p - 1) * 100, inner: [],
        trig: `${fp(s, z.p)} 터치 뒤 1분 스윕 복귀 또는 5분 거부`, stages: ['스윕 복귀 → 진입(작은 비중)', '15분 마감 유지 → 추가', '—'], inval: `15분 마감이 ${fp(s, st)} 아래` }); });
    res.slice(0, 2).forEach(z => { const st = z.p + Math.max(0.5 * A, z.p * 0.0025), t1 = sup[0] ? sup[0].p : hn.inside[0] ? hn.inside[0].lo : null, t2 = sup[1] ? sup[1].p : null;
      L.push({ layer: '단기', name: '단기 저항 거부 숏', side: 'short', zone: { lo: z.p, hi: z.p }, lvl: z, entry: z.p, stop: st, emerg: st + 0.1 * A, t1, t2, r: room(z.p, st, t1), dist: (z.p / p - 1) * 100, inner: [],
        trig: `${fp(s, z.p)} 터치 뒤 1분 스윕 복귀 또는 5분 거부`, stages: ['스윕 복귀 → 진입(작은 비중)', '15분 마감 아래 유지 → 추가', '—'], inval: `15분 마감이 ${fp(s, st)} 위` }); });
    return L;
  }
  function candidates(s) {
    const comp = composite(signals(s)), sh = comp[0].v, md = comp[1].v;
    const all = [...plans(s).list.map(x => ({ ...x, layer: '장기' })), ...shortPlans(s)];
    all.forEach((x, i) => { x.key = s + ':' + i; const bias = x.layer === '단기' ? sh : md, dir = x.side === 'long' ? 1 : -1; x.align = bias * dir >= 15 ? '같은 방향' : bias * dir <= -15 ? '반대 방향' : '중립';
      x.near = Math.abs(x.dist) <= (x.layer === '단기' ? 1.2 : 4); x.meaningful = x.r != null && x.r >= 1.2 && x.near && x.align !== '반대 방향';
      x.rank = (x.r || 0) / (1 + Math.abs(x.dist)) * (x.align === '같은 방향' ? 1.3 : 1); });
    return { comp, all, top: all.filter(x => x.meaningful).sort((a, b) => b.rank - a.rank).slice(0, 4) };
  }
  // 최근 4시간 단기 움직임 서술: 어느 단기 레벨을 맞고 어디로 가는지
  function motion(s) {
    const p = last(s), w = S[s].m1.slice(-240), hi = Math.max(...w.map(r => r[2])), lo = Math.min(...w.map(r => r[3])), q = HI(s).short, c1 = change(s, 1);
    const hitR = q.filter(x => x.role === 'res' && Math.abs(hi / x.p - 1) < 0.0015)[0], hitS = q.filter(x => x.role === 'sup' && Math.abs(lo / x.p - 1) < 0.0015)[0];
    const nextDn = q.filter(x => x.p < p).sort((a, b) => b.p - a.p)[0], nextUp = q.filter(x => x.p > p).sort((a, b) => a.p - b.p)[0];
    if (hitR && c1 < 0) return `단기 저항 ${fp(s, hitR.p)}을 맞고 내려와 ${nextDn ? '단기 지지 ' + fp(s, nextDn.p) : '아래 구간'} 쪽으로 가는 중`;
    if (hitS && c1 > 0) return `단기 지지 ${fp(s, hitS.p)}에서 받치고 ${nextUp ? '단기 저항 ' + fp(s, nextUp.p) : '위 구간'} 쪽으로 가는 중`;
    return c1 >= 0 ? `최근 1시간 ${pct(c1)}, ${nextUp ? '다음 단기 저항 ' + fp(s, nextUp.p) : '위 구간'} 쪽` : `최근 1시간 ${pct(c1)}, ${nextDn ? '다음 단기 지지 ' + fp(s, nextDn.p) : '아래 구간'} 쪽`;
  }
  let sel = new Set();
  function buildSynth(s) {
    const cd = candidates(s), comp = cd.comp, p = last(s), hn = hnear(s), i = hn.inside[0];
    const where = i ? `${zname(i, p)} <b class="num">${fp(s, i.lo)}–${fp(s, i.hi)}</b> 안` : `${hn.below[0] ? zname(hn.below[0], p) + ' <b class="num">' + fp(s, hn.below[0].hi) + '</b>' : '—'}와 ${hn.above[0] ? zname(hn.above[0], p) + ' <b class="num">' + fp(s, hn.above[0].lo) + '</b>' : '—'} 사이`;
    const topOf = c => c.xs.slice().sort((a, b) => Math.abs(b.w * b.sc) - Math.abs(a.w * a.sc)).slice(0, 2).filter(x => x.sc).map(x => `${x.name} ${x.sc > 0 ? '+' : '−'}`).join(', ') || '뚜렷한 신호 없음';
    const vol = s === 'BTC' && D.opt ? ` 변동성: 옵션 감마 ${D.opt.gex_total_m >= 0 ? '+' : ''}${D.opt.gex_total_m.toFixed(0)}M${D.opt.flip ? `(감마 반전 ${fp(s, D.opt.flip)} ${p > D.opt.flip ? '위 → 큰 움직임이 눌리는 쪽' : '아래 → 움직임이 커지는 쪽'})` : ''}, 내재변동성 ${D.opt.dvol} ${D.opt.dvol < D.opt.rv30 ? '< 실현 ' + D.opt.rv30 + ' — 옵션이 싸다(변동 확대 대비)' : '> 실현 ' + D.opt.rv30}.` : '';
    const sc = cd.top.length ? ` 지금 볼 시나리오: ${cd.top.slice(0, 2).map(x => `${x.layer === '단기' ? '' : '장기 '}${x.name} ${fp(s, x.entry)}(${x.r.toFixed(1)}R)`).join(', ')}.` : ' 지금 조건 맞는 시나리오 없음 — 기다리는 자리.';
    const col = v => v >= 15 ? 'up' : v <= -15 ? 'down' : 'faint';
    $('#synth').innerHTML = `<div class="pn-h"><h2>${s} 지금 — 종합</h2><span class="meta">신호 ${signals(s).length}개 · 1분마다 갱신(상주 컷) · 가중치·임계값 = 문헌·관행 초기값 <span class="calc">섀도우로 보정</span> <button class="btn" id="rulesBtn" style="padding:1px 8px;margin-left:6px">해석 규칙</button></span></div>
      <p class="verdict" style="font-size:16px">${fp(s, p)} — ${where}. ${motion(s)}.${sc}${vol}</p>
      <div class="row3" style="gap:10px 18px">${comp.map(c => `<div class="hzc"><div class="pn-h"><b>${c.h}</b><span class="num ${col(c.v)}" style="font-weight:600">${c.v >= 0 ? '+' : '−'}${Math.abs(c.v).toFixed(0)} · ${c.label}</span></div>
        <div class="gauge"><i style="left:${50 + c.v / 2}%"></i></div><p class="faint" style="font-size:12px">${topOf(c)}</p>
        <div class="contrib">${c.xs.map(x => `<button class="cb" data-rule="${x.name}"><span>${x.name}</span><span class="num faint">${x.val}</span><span class="bar2"><i style="${x.sc >= 0 ? 'left:50%' : 'right:50%'};width:${Math.abs(x.sc * x.w) / 2.4 * 50}%;background:${x.sc >= 0 ? css('--up') : css('--down')}"></i></span><span class="muted">${x.mean}</span></button>`).join('')}</div></div>`).join('')}</div>`;
    buildScenList(s, cd);
  }
  function buildScenList(s, cd) {
    const card = x => `<div class="sc ${x.layer === '단기' ? '' : 'best'}" style="cursor:default"><h3><span><span class="chip">${x.layer}</span> ${x.name} <span class="side ${x.side}">${x.side === 'long' ? '롱' : '숏'}</span></span><b class="num okc">${x.r.toFixed(2)}R</b></h3>
      <span class="muted num">진입 ${fp(s, x.entry)} · 손절 ${fp(s, x.stop)} · T1 ${fp(s, x.t1)} <span class="faint">(${pct(x.dist, 2)})</span></span><span class="faint" style="font-size:12.5px">${x.layer === '단기' ? '단기 점수' : '중기 점수'}와 ${x.align}</span>
      <div style="display:flex;gap:6px"><button class="btn" data-sdet="${x.key}">자세히</button><button class="btn ${sel.has(x.key) ? 'pri' : ''}" data-sshow="${x.key}">${sel.has(x.key) ? '차트에서 빼기' : '차트에 표시'}</button></div></div>`;
    const rest = cd.all.filter(x => !cd.top.includes(x));
    $('#scenGrid').innerHTML = (cd.top.length ? cd.top.map(card).join('') : '<p class="faint">조건이 맞는 시나리오가 없습니다 — 기다리는 자리입니다.</p>') + `<p style="grid-column:1/-1"><button class="btn" data-srest="1">나머지 ${rest.length}개 보기(여유 R 부족·멀거나 방향 반대)</button></p>`;
    window.__cands = cd.all;
  }
  function scenDetail(x, s) {
    return `<div class="pn-h"><h2>${x.layer === '단기' ? '' : '장기 · '}${x.name} <span class="side ${x.side}">${x.side === 'long' ? '롱' : '숏'}</span></h2><button class="btn" data-close="1">닫기</button></div>
      <p class="muted">${x.layer === '장기' ? `${zname(x.zone, last(s))} <b class="num">${fp(s, x.zone.lo)}–${fp(s, x.zone.hi)}</b> · ${zwhy(x.zone)}` : `단기 레벨 <b class="num">${fp(s, x.lvl.p)}</b> · ${x.lvl.label}`} · 진입가까지 ${pct(x.dist, 2)} · ${x.layer === '단기' ? '단기' : '중기'} 점수와 ${x.align}</p>
      <dl class="stg" style="grid-template-columns:64px 1fr;display:grid;gap:6px 12px;margin:0"><dt class="faint">발화</dt><dd>${x.trig}</dd>${x.stages.filter(t => t !== '—').map((t, i) => `<dt class="faint">${i + 1}단계</dt><dd>${t}</dd>`).join('')}
      <dt class="faint">진입</dt><dd class="num">${fp(s, x.entry)}</dd><dt class="faint">손절</dt><dd class="num">논지 ${fp(s, x.stop)} · 비상 ${fp(s, x.emerg)}</dd><dt class="faint">목표</dt><dd class="num">T1 ${fp(s, x.t1)}${x.t2 ? ' · T2 ' + fp(s, x.t2) : ''}</dd><dt class="faint">무효화</dt><dd>${x.inval}</dd>
      <dt class="faint">여유 R</dt><dd class="num ${x.r >= 1.2 ? 'okc' : 'badc'}">${x.r == null ? '—' : x.r.toFixed(2) + 'R'} (하한 1.2R)</dd><dt class="faint">관리</dt><dd class="faint">${x.layer === '장기' ? 'T1 전술 익절 · 러너는 다음 강한 구간 · 정렬별 비중(관리 매트릭스)' : 'T1 대부분 익절 · 작은 러너 · 본전 이동 빠르게'}</dd></dl>
      <div style="display:flex;gap:6px"><button class="btn pri" data-sshow="${x.key}">${sel.has(x.key) ? '차트에서 빼기' : '차트에 표시'}</button></div>
      <p class="faint" style="font-size:12px">${x.layer === '단기' ? '단기 층은 지금 패키지에 없습니다 — 시나리오 패키지 재설계 때 논의할 안입니다.' : '구간 = 데스크 제안 구조. 엔진 지도와 다를 수 있습니다.'} <span class="calc">시안 계산</span></p>`;
  }
  const dlg = () => $('#dlg');
  function openDlg(html) { dlg().innerHTML = html; if (!dlg().open) dlg().showModal(); }
  document.addEventListener('click', e => {
    const d1 = e.target.closest('[data-sdet]'); if (d1) { const x = window.__cands.find(c => c.key === d1.dataset.sdet); openDlg(scenDetail(x, obsSym)); }
    const sh = e.target.closest('[data-sshow]'); if (sh) { const k = sh.dataset.sshow; sel.has(k) ? sel.delete(k) : sel.add(k); if (dlg().open) dlg().close(); buildObs(obsSym); document.querySelector('#mainChart').scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' }); }
    if (e.target.closest('[data-srest]')) { const cd = window.__cands.filter(x => !x.meaningful); openDlg(`<div class="pn-h"><h2>나머지 시나리오</h2><button class="btn" data-close="1">닫기</button></div><div class="tbl-wrap"><table class="t"><thead><tr><th>층</th><th class="l">시나리오</th><th>진입</th><th>여유 R</th><th>거리</th><th class="l">왜 빠졌나</th><th></th></tr></thead><tbody>${cd.map(x => `<tr><td>${x.layer}</td><td class="l">${x.name}</td><td class="num">${fp(obsSym, x.entry)}</td><td class="num ${x.r >= 1.2 ? 'okc' : 'badc'}">${x.r == null ? '—' : x.r.toFixed(2) + 'R'}</td><td class="num">${pct(x.dist, 2)}</td><td class="l faint">${[x.r == null || x.r < 1.2 ? '여유 R 부족' : null, !x.near ? '멀다' : null, x.align === '반대 방향' ? '점수와 반대' : null].filter(Boolean).join(' · ')}</td><td><button class="btn" data-sdet="${x.key}" style="padding:1px 8px">자세히</button></td></tr>`).join('')}</tbody></table></div>`); }
    if (e.target.closest('[data-close]')) dlg().close();
    if (e.target.closest('#rulesBtn')) openDlg(`<div class="pn-h"><h2>해석 규칙 · 초기 가중치</h2><button class="btn" data-close="1">닫기</button></div><p class="faint" style="font-size:12.5px">판정 −2~+2 × 가중치 → 지평별 가중 평균 × 50 = 점수(−100~+100). ±15 중립 밖, ±40 강함. 값은 문헌·업계 관행으로 정한 초기값이고 섀도우 결과로 다듬습니다.</p><div class="tbl-wrap"><table class="t"><thead><tr><th>지평</th><th class="l">신호</th><th>가중치</th><th class="l">임계값</th><th class="l">근거</th></tr></thead><tbody>${RULES.map(r => `<tr><td>${r[0]}</td><td class="l">${r[1]}</td><td class="num">${r[2]}</td><td class="l faint" style="white-space:normal">${r[3]}</td><td class="l faint" style="white-space:normal">${r[4]}</td></tr>`).join('')}</tbody></table></div>`);
    const cb = e.target.closest('[data-rule]'); if (cb) { const r = RULES.find(x => x[1] === cb.dataset.rule); if (r) openDlg(`<div class="pn-h"><h2>${r[1]}</h2><button class="btn" data-close="1">닫기</button></div><dl class="kv" style="grid-template-columns:80px 1fr"><dt>지평</dt><dd style="text-align:left">${r[0]}</dd><dt>가중치</dt><dd style="text-align:left" class="num">${r[2]}</dd><dt>임계값</dt><dd style="text-align:left">${r[3]}</dd><dt>근거</dt><dd style="text-align:left">${r[4]}</dd></dl>`); }
  });
  dlg().addEventListener('click', e => { if (e.target === dlg()) dlg().close(); });
  // ── 자동매매: capital · campaigns · orders · whynot 축 ──
  function buildTrade() {
    const eq = capEquity(), cl = capClosed(), perf = rmRows('capital').filter(r => r.trades != null), ps = positions().map(posView), od = rmRows('orders'), c = D.control || {};
    $('#tradeChips').innerHTML = `<span class="rg">평가금 <b class="num">${usd(eq)}</b></span><span class="rg">실현 <b class="num">${usd(cl ? e16(cl.realized_e16) : null)}</b></span><span class="rg">수수료 <b class="num">${usd(cl ? e16(cl.fees_e16) : null)}</b></span><span class="rg">펀딩 <b class="num">${usd(cl ? e16(cl.funding_e16) : null)}</b></span><span class="rg">포지션 <b class="num">${ps.length}</b></span><span class="rg">대기 주문 <b class="num">${od.length}</b></span><span class="rg">권한 <b>${c.autotrade_on ? '진입 허용' : c.kill_flatten ? '킬(청산)' : '진입 차단'}</b></span>`;
    $('#perfBox').innerHTML = perf.length ? `<div class="tbl-wrap"><table class="t"><thead><tr><th>구분</th><th>거래</th><th>승</th><th>패</th><th>승률</th><th>PF</th><th>기대값</th></tr></thead><tbody>${perf.map(r => `<tr><td>${r.package_id || r.symbol || r.side || r.key}</td><td class="num">${r.trades}</td><td class="num">${r.wins ?? '—'}</td><td class="num">${r.losses ?? '—'}</td><td class="num">${r.win_rate_e8 == null ? '—' : (e8n(r.win_rate_e8) * 100).toFixed(0) + '%'}</td><td class="num">${r.profit_factor_e8 == null ? '—' : e8n(r.profit_factor_e8).toFixed(2)}</td><td class="num">${usd(e16(r.expectancy_e16))}</td></tr>`).join('')}</tbody></table></div>` : '<p class="faint">청산된 캠페인이 아직 없습니다 — 평가금 곡선·승률·R 분포는 첫 청산부터 쌓입니다.</p>';
    const fun = rmRows('whynot').filter(r => r.kind === 'FUNNEL_COUNTER'), max = Math.max(1, ...fun.map(r => r.count || 0));
    const RKO = { LATE_BARS_NO_ENTRY: '봉이 늦게 와서 진입 안 함', ROOM_TOO_SMALL: '목표까지 여유 R 부족', NOT_NEAREST_LEVEL: '가장 가까운 레벨 아님', PACKAGE_CONDITION: '패키지 조건 불충족', COST_TOO_HIGH: '비용 대비 목표 부족', DUPLICATE: '같은 자리 중복' };
    $('#funnel').innerHTML = fun.length ? fun.sort((a, b) => b.count - a.count).map((r, i) => `<div class="fn"><span class="muted">${r.stage || ''}</span><div class="bar"><i style="width:${Math.max(1.5, r.count / max * 100)}%;animation-delay:${i * 80}ms"></i></div><span class="num" style="text-align:right">${r.count.toLocaleString('en-US')}</span></div>`).join('') : '<p class="faint">퍼널 집계 없음</p>';
    $('#reasons').innerHTML = fun.length ? fun.map(r => `<div><span>${RKO[r.reason] || r.reason} <span class="faint">(${r.stage})</span></span><span class="num muted">${r.count.toLocaleString('en-US')}</span></div>`).join('') : '<p class="faint">탈락 기록 없음</p>';
    $('#posFull tbody').innerHTML = ps.length ? ps.map(p => `<tr class="click" data-sym="${p.s}"><td><b>${p.s}</b> ${sideTag(p)}</td><td class="num">${fp(p.s, p.entry)}</td><td class="num">${fp(p.s, p.cur)}</td><td class="num muted">${p.qty == null ? '—' : p.qty.toLocaleString('en-US')} · ${p.notional == null ? '—' : '$' + Math.round(p.notional).toLocaleString('en-US')}</td><td class="num muted">${p.notional && p.lev ? '$' + Math.round(p.notional / p.lev) : '—'}</td><td class="num ${p.roe == null ? 'faint' : cls(p.roe)}">${pct(p.roe)}</td><td class="num ${p.pnl == null ? 'faint' : cls(p.pnl)}">${usd(p.pnl)}</td><td>${rrCell(p)}</td><td class="num muted">${fp(p.s, p.stop)} · ${fp(p.s, p.tgt)}</td><td class="num faint">—</td><td class="muted">${p.opened ? kst(p.opened / 1e6) : '—'}</td><td class="num muted">—</td><td><span class="chip">${p.status || '—'}</span></td></tr>`).join('') : '<tr><td colspan="13" class="faint">열린 포지션 없음</td></tr>';
    $('#ordBody').innerHTML = od.length ? od.map(o => `<tr><td class="num">${o.created_at_us ? kst(o.created_at_us / 1e6) : '—'}</td><td><b>${o.symbol || ''}</b> <span class="side ${/SHORT|SELL/i.test(o.side || '') ? 'short' : 'long'}">${/SHORT|SELL/i.test(o.side || '') ? '숏' : '롱'}</span></td><td class="l">${o.kind || ''}${o.reduce_only ? ' · 감축 전용' : ''}</td><td class="num">${o.limit_e8 ? fp(o.symbol, e8n(o.limit_e8)) : '—'}</td><td class="num">${o.fill_price_e8 ? fp(o.symbol, e8n(o.fill_price_e8)) : '—'}</td><td class="num">${o.qty_e8 ? e8n(o.qty_e8) : '—'}</td><td>${o.state || '—'}</td></tr>`).join('') : '<tr><td colspan="7" class="faint">주문 없음 — 섀도우 원장 주문은 거래소로 나가지 않습니다</td></tr>';
    const closed = rmRows('campaigns').filter(r => /CLOSED|EXIT/i.test(r.status || r.event || ''));
    $('#closedBody').innerHTML = closed.length ? closed.map(r => `<tr><td class="num">${r.event_at_us ? kst(r.event_at_us / 1e6) : '—'} <b style="font-family:var(--f-sans)">${r.symbol || ''}</b></td><td>${r.side || ''}</td><td class="num muted">${r.average_e8 ? fp(r.symbol, e8n(r.average_e8)) : '—'}</td><td class="num">—</td><td class="num ${cls(e16(r.net_e16) || 0)}">${usd(e16(r.net_e16))}</td><td class="num muted">—</td><td class="l muted">${r.reason || r.management_reason || ''}</td></tr>`).join('') : '<tr><td colspan="7" class="faint">청산 내역 없음</td></tr>';
    const g = v => v === true ? '<span class="okc">통과</span>' : v === false ? '<span class="badc">실패</span>' : '<span class="faint">—</span>';
    $('#whyTable tbody').innerHTML = SYMS.map(s => { const b = scenarios(s).list.find(x => x.best), auth = c.autotrade_on ? '<span class="okc">허용</span>' : '<span class="badc">진입 차단</span>';
      if (!b) return `<tr><td><b>${s}</b></td><td class="l faint">엔진 지도 구역 없음</td><td>—</td><td class="l">${g(false)}</td><td class="l">${g(null)}</td><td class="l">${g(null)}</td><td class="l">${g(null)}</td><td class="l">${g(null)}</td><td class="l">${auth}</td><td class="l">엔진 지도에 이 심볼 구역이 없음</td></tr>`;
      const far = Math.abs(b.dist) >= 0.4, block = !b.ok ? '여유 R 부족 — 다음 구역이 너무 가까움' : far ? `가격이 구역 밖(${pct(b.dist, 2)})` : c.autotrade_on ? '트리거 대기' : '권한(진입 차단)';
      return `<tr><td><b>${s}</b></td><td class="l">${b.name} <span class="faint num">${fp(s, b.zone.lo)}–${fp(s, b.zone.hi)}</span></td><td class="num ${b.ok ? 'okc' : 'badc'}">${b.r.toFixed(2)}R</td><td class="l">${g(true)}</td><td class="l">${g(null)}</td><td class="l">${g(b.ok)}</td><td class="l">${b.ok ? (far ? '<span class="warnc">미도달</span>' : '<span class="okc">근접</span>') : g(null)}</td><td class="l">${b.ok ? g(true) : g(null)}</td><td class="l">${auth}</td><td class="l">${block}</td></tr>`; }).join('');
    $('#riskGates').innerHTML = gates([[c.autotrade_on ? 'ok' : 'bad', '권한', c.autotrade_on ? '진입 허용' : c.kill_flatten ? '킬 — 진입 차단·청산' : '진입 차단(커맨더에서 자동매매 켜기)'], [c.runtime_live ? 'ok' : 'bad', '엔진', c.runtime_live ? `결과 ${c.heartbeat_age_s}초 전` : '응답 없음'],
      [rmRows('capability').some(r => r.state === 'Degraded') ? 'warn' : 'ok', '데이터 기능', rmRows('capability').filter(r => r.state !== 'Ready').map(r => `${r.symbol || ''} ${r.capability} ${r.state}`).join(' · ') || '모두 정상'],
      ...rmRows('capital').filter(r => r.long_exposure_e16 != null || r.net_exposure_e16 != null).map(r => ['ok', '노출', `롱 ${usd(e16(r.long_exposure_e16))} · 숏 ${usd(e16(r.short_exposure_e16))} · 순 ${usd(e16(r.net_exposure_e16))}`])]);
  }
  function posChart() {}
  $('#tTabs').addEventListener('click', e => { const b = e.target.closest('[data-t]'); if (!b) return; $$('#tTabs .it').forEach(x => x.setAttribute('aria-pressed', String(x === b))); $$('#pg-trade .ipanel').forEach(pn => { pn.hidden = pn.dataset.p !== b.dataset.t; }); reveal($('#pg-trade')); });
  // ── 전략 · 시스템 ──
  const gates = rows => rows.map(([c, k, v]) => `<div class="gate"><span class="dot ${c}"></span><span>${k}</span><span class="faint">${v}</span></div>`).join('');
  // ── 전략: 패키지 번들(strategies/packages)과 연결 ──
  const PK = D.packages, PKN = { MAJOR_REJECTION: '메이저 레벨 거부', MAJOR_ACCEPTANCE: '메이저 구조 돌파', REFERENCE_A: '참조 A', REFERENCE_B: '참조 B' };
  const TRG = { REJECT: '거부 캔들', SWEEP_RECLAIM: '스윕 뒤 회복', SWEEP_RETURN: '스윕 뒤 복귀', LEVEL_HELD: '구간 유지', NEW_SWING_CONFIRMED: '새 스윙 확정', ACCEPT: '반대쪽 수용', RETEST_REJECT: '리테스트 거부', RETEST_HOLD: '리테스트 유지', E_RT_BREACH: '실시간 비상선 이탈', CLOSE_BREAK: '종가 이탈', PULLBACK_RESUME: '눌림 뒤 재개', CLOSE_BEYOND: '종가 돌파' };
  const TFK = { M1: '1분', M5: '5분', M15: '15분', H1: '1시간', H4: '4시간', D1: '일봉', STF: '카드 TF' };
  const STG = { SCOUT: '정찰', CONFIRMATION: '확인', CONVICTION: '확신' };
  const condTxt = c => { const pr = c.predicate || {}; const k = Object.keys(pr)[0], v = pr[k]; return `${TRG[v] || (k === 'evidence_conflict' ? v + ' 증거 충돌' : v || '—')} · ${TFK[c.timeframe] || c.timeframe || ''}`; };
  const recipeOf = b => PK.recipes.find(r => b.recipes && b.recipes[0] && r.id === b.recipes[0].id);
  let pkSel = 'MAJOR_REJECTION';
  const activeOf = id => { const r = rmRows('health').find(x => x.kind === 'ACTIVE_PACKAGE' && (x.value || '').startsWith(id + ' ')); return r ? r.value.split(' ')[1] : null; };
  function buildStrat() {
    $('#pkgTable tbody').innerHTML = PK.bundles.map(b => { const ref = b.id.startsWith('REFERENCE'); return `<tr class="click" data-pk="${b.id}" style="${b.id === pkSel ? 'background:var(--s1)' : ''}"><td><b>${PKN[b.id] || b.id}</b></td><td class="num">${b.version} <span class="faint">(${b.versions.length}판)</span></td><td class="l"><span class="chip">${b.lifecycle === 'DRAFT' ? '초안' : b.lifecycle}</span></td><td class="l muted" style="white-space:normal;max-width:360px">${(b.title || '').split('—').pop().trim()}</td>
      <td class="muted">${b.scope ? b.scope.symbols.length + '종 · ' + b.scope.scenario_tfs.map(x => TFK[x] || x).join('·') : '—'}</td><td class="num">${b.scenario && b.scenario.limits ? b.scenario.limits.min_room_r + 'R' : '—'}</td><td class="muted">${b.management ? '공통 매트릭스' : '—'}</td>
      <td class="${b.verification && b.verification.economic_status === 'UNMEASURED' ? 'warnc' : ''}">${b.verification ? (b.verification.economic_status === 'UNMEASURED' ? '미측정' : b.verification.economic_status) : '—'}</td><td class="muted">${activeOf(b.id) ? '상주 활성 ' + activeOf(b.id) : '적재 안 됨'}</td><td><button class="btn" data-go="bt" style="padding:2px 8px">기록 →</button></td></tr>`; }).join('');
    const b = PK.bundles.find(x => x.id === pkSel), rc = recipeOf(b);
    $('#pkgTitle').textContent = `${PKN[b.id] || b.id} ${b.version}`;
    $('#pkgMeta').innerHTML = `${b.title} <span class="real">실제</span>`;
    const st = (b.entry && b.entry.stages) || [];
    $('#pkgDetail').innerHTML = `<dl class="kv" style="grid-template-columns:110px 1fr"><dt>대상</dt><dd style="text-align:left">${b.scope.symbols.join(' · ')} · ${b.scope.scenario_tfs.map(x => TFK[x]).join(' · ')} 카드 · 변형 ${b.scope.variants.join(', ')}</dd>
        <dt>엔진 호환</dt><dd style="text-align:left" class="num">${(b.engines || []).join(', ')}</dd><dt>카드 생성</dt><dd style="text-align:left">구간 등급 MAJOR · 여유 R ≥ ${b.scenario.limits.min_room_r} · 카드 수명 ${b.scenario.limits.max_ttl_bars}봉</dd>
        <dt>정렬</dt><dd style="text-align:left">문이 아니라 다이얼 — 정렬이 크기·러너·여유 R을 조정</dd><dt>판본</dt><dd style="text-align:left" class="num">${b.versions.join(' · ')}</dd></dl>
      <div><div class="pn-h"><b>진입 단계</b><span class="meta">번들 <code>[entry.stages]</code> + 레시피 조건</span></div>${st.map(x => { const cid = x.when && x.when.condition ? x.when.condition.condition_id : null, c = cid && rc ? rc.conditions.find(k => k.id === cid) : null;
        const pre = { SCOUT: 'scout_', CONFIRMATION: 'confirm_' }[x.stage], rcs = !c && pre && rc ? rc.conditions.filter(k => k.id.startsWith(pre)) : [];
        return `<div class="gate"><span class="dot ok"></span><span><b>${STG[x.stage] || x.stage}</b> <span class="muted">${c ? condTxt(c) : rcs.length ? rcs.map(condTxt).join(' 또는 ') : '앞 단계 뒤'}</span></span><span class="faint num">${cid || rcs.map(k => k.id).join(' · ')}</span></div>`; }).join('')}</div>
      ${rc && rc.hypothesis ? `<div><div class="pn-h"><b>가설</b><span class="meta">레시피 ${rc.id} ${rc.version}</span></div><p class="muted" style="font-size:13.5px">${rc.hypothesis.economic}</p><p class="faint" style="font-size:12.5px;margin-top:6px">반증 조건: ${(rc.hypothesis.refuted_by || []).join(' / ')}</p></div>` : ''}
      <div><div class="pn-h"><b>검증</b></div><p class="muted" style="font-size:13.5px">경제성 ${b.verification.economic_status === 'UNMEASURED' ? '미측정' : b.verification.economic_status} · 반례 ${b.verification.counterexamples.length}건(${b.verification.counterexamples.join(', ')}) · 고정 시험 ${b.verification.fixtures.length}개</p></div>`;
    const mg = b.management, bd = mg && mg.bindings ? mg.bindings[0] : {}, fx = w => !w ? '—' : w.condition ? (rc ? condTxt(rc.conditions.find(k => k.id === w.condition.condition_id) || {}) : w.condition.condition_id) : w.fact && w.fact.always ? '항상' : w.fact && w.fact.alignment ? '정렬 ' + w.fact.alignment : JSON.stringify(w);
    $('#pkgMgmt').innerHTML = `<div class="gate"><span class="dot ok"></span><span>불타기(PYRAMID) 조건</span><span class="faint">${fx(bd.pyramid_when)}</span></div><div class="gate"><span class="dot ok"></span><span>러너 승격(PROMOTE)</span><span class="faint">${fx(bd.promote_when)}</span></div><div class="gate"><span class="dot ok"></span><span>재계획(REPLAN)</span><span class="faint">${fx(bd.replan_when)}</span></div>
      <div class="tbl-wrap" style="margin-top:8px"><table class="t"><thead><tr><th>정렬</th><th>전술 익절 / 러너</th><th>크기</th><th class="l">불타기</th></tr></thead><tbody><tr><td>순방향(WITH)</td><td class="num">40 / 60</td><td class="num">×1.0</td><td class="l">가능</td></tr><tr><td>중립</td><td class="num">60 / 40</td><td class="num">×0.7</td><td class="l">승격 뒤만</td></tr><tr><td>역방향(AGAINST)</td><td class="num">100 / 0</td><td class="num">×0.5</td><td class="l">불가</td></tr></tbody></table></div>
      <div class="reasons" style="margin-top:8px"><div><span>상위 TF 반대 구조 확정</span><span class="faint">추가 주문 취소 · 러너 0 · 보유 유지(청산 아님)</span></div><div><span>보호 2선</span><span class="faint">종가 손절 + 실시간 비상선 · 손절은 위험 늘리는 쪽으로 후퇴 금지</span></div><div><span>1R 보장</span><span class="faint">불타기 뒤에도 비상선 전량 청산 손실 ≤ 계획 1R</span></div><div><span>금지</span><span class="faint">돌파 봉 추격 · 소진 상태 불타기 · 근거 없는 물타기</span></div></div>`;
    const cards = rmRows('cardbook').filter(r => (r.package_id || '') === b.id).length, c = D.control || {};
    $('#pkgConn').innerHTML = gates([[activeOf(b.id) ? 'live' : 'off', '상주 엔진', activeOf(b.id) ? `활성 ${activeOf(b.id)} · 권한 ${c.autotrade_on ? '진입 허용' : '진입 차단'} · 지금 카드 ${cards}` : '활성 레지스트리에 없음'], ['ok', '관찰 화면', '심볼별 시나리오가 이 패키지 진입 규칙(정찰·확인·확신)으로 계산'], ['off', '백테스트', '실행 기록 연결 대기'], ['off', '활성화·교체', '커맨더 경유 · 대표님 승인 · 데스크는 읽기 전용']]);
    $('#rcpMeta').innerHTML = rc ? `${rc.id} ${rc.version} · 조건 ${rc.conditions.length}개 <span class="real">실제</span>` : '';
    $('#rcpDetail').innerHTML = rc ? `<div class="tbl-wrap"><table class="t"><thead><tr><th>조건</th><th class="l">무엇</th><th>기준</th></tr></thead><tbody>${rc.conditions.map(c => `<tr><td class="num faint">${c.id}</td><td class="l">${condTxt(c)}</td><td class="faint">${c.anchor || ''}</td></tr>`).join('')}</tbody></table></div>` : '';
  }
  document.addEventListener('click', e => { const r = e.target.closest('tr[data-pk]'); if (r && !e.target.closest('[data-go]')) { pkSel = r.dataset.pk; buildStrat(); } });
  buildStrat();

  // ── 백테스트: 사전 등록 실행 → 레이크 재생(crypto-runtime replay). 데스크는 읽기 전용이라 실행은 커맨더 작업으로 ──
  // 백테스트: 요청 = POST /api/v1/requests/backtest(검증·대기열 3) → 커맨더 job이 replay 실행 → deskfeed/backtests.json
  let btData = null, btSel = null, btPoll = null;
  const BT_REASON = { 'scenario:NOT_ACTIVE': '레벨 비활성', 'scenario:PACKAGE_INELIGIBLE': '패키지 조건 불충족', 'scenario:ROOM_FAIL': '여유 R 부족', 'scenario:COST_FAIL': '비용 대비 목표 부족', 'scenario:PACKAGE_ROOM_FAIL': '패키지 여유 R 부족', 'scenario:DUPLICATE': '같은 자리 중복',
    'trigger:NOT_QUALIFIED:NotTriggered': '발화 조건 미충족', 'trigger:NOT_QUALIFIED:NoQualifyingEvent': '자격 사건 없음', 'trigger:NOT_QUALIFIED:Expired': '시간 만료', 'trigger:NO_TRACK_FACTS': '추적 사실 없음', 'trigger:PACKAGE_ENTRY_UNKNOWN': '패키지 진입 미상', 'trigger:NO_GEOMETRY': '손절·목표 기하 없음', 'trigger:PACKAGE_REVIEW_BLOCKED': '패키지 검토 차단',
    'scenario:NOT_READY:BARS_H1': '1시간봉 준비 전', 'scenario:NOT_READY:BARS_H4': '4시간봉 준비 전', 'trigger:NO_TRACK': '추적 대상 없음', 'trigger:BUILD_ZONE_NO_ROOM': '진입 구역 여유 없음',
    'trigger:EVENT_WINDOW': '지표 발표 앞뒤 정지', 'campaign:OPENED': '캠페인 개시', 'trigger:MANAGE_INCREASE_BLOCKED:EventWindow': '증액 막힘 · 발표 시간', 'trigger:MANAGE_INCREASE_BLOCKED:ProtectionDebt': '증액 막힘 · 보호 부채',
    'trigger:MANAGE_INCREASE_BLOCKED:SCENARIO_BASIS_REVISED': '증액 막힘 · 시나리오 근거 수정', 'trigger:MANAGE_INCREASE_BLOCKED:ThesisDegrade': '증액 막힘 · 논지 약화', 'trigger:MANAGE_INCREASE_BLOCKED:UnknownUnsupported': '증액 막힘 · 미지원 사유' };
  const btLabel = r => r.request && r.request.from ? `${r.request.from.slice(5)} → ${r.request.to.slice(5)}` : (r.request && r.request.label) || r.id;
  async function loadBt() { try { const res = await fetch('/api/v1/feed/backtests.json', { cache: 'no-store' }); btData = res.ok ? await res.json() : null; } catch (e) { btData = null; } }
  function bars(el, obj) { const e = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]), mx = Math.max(1, ...e.map(x => x[1])); el.innerHTML = e.length ? e.map(([k, v]) => `<div class="fn" style="grid-template-columns:minmax(0,190px) minmax(0,1fr) 64px"><span class="muted" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${k}">${BT_REASON[k] || k}</span><div class="bar"><i style="width:${Math.max(1.5, v / mx * 100)}%"></i></div><span class="num" style="text-align:right">${v.toLocaleString('en-US')}</span></div>`).join('') : '<p class="faint">없음</p>'; }
  // 결과 차트: deskfeed/bt/<id>.json = 엔진 계좌 표본(평가금) · 캠페인(개시·청산·손절선·체결) · 그 재생이 읽은 레이크 봉
  let btDet = null, btDrawn = null, btPxSym = null, btPxChart = null;
  const EXIT_KO = { STRUCTURE_STOP: '구조 손절', TACTICAL_TP: '전술 익절', T1_FULL: '1차 목표 전량', T1_NEAR_REJECT: '1차 목표 앞 거절', T1_REJECT_RUNNER: '1차 거절·러너', T1_BREAK_FAIL: '돌파 실패',
    KILL_FLATTEN: '킬 청산', EMERGENCY: '비상 청산', MARGIN: '증거금', SCOUT_UNCONFIRMED: '정찰 미확인', PYRAMID_RETEST_FAIL: '불타기 재시험 실패', HTF_REVERSAL: '상위 TF 반전', THESIS: '논지 소멸', CHECKPOINT: '점검 청산' };
  const exitKo = x => { if (!x) return '—'; const k = String(x).replace(/[{}"]/g, '').split(':')[0]; return EXIT_KO[k] || k; };
  const rgba = (hex, a) => { const h = hex.replace('#', ''); if (h.length < 6) return hex; const n = parseInt(h.slice(0, 6), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };
  const uniqT = pts => { const out = []; pts.forEach(p => { if (out.length && out[out.length - 1].time >= p.time) out[out.length - 1] = { ...p, time: out[out.length - 1].time }; else out.push(p); }); return out; };
  async function loadBtDetail(r) {
    if (!r.detail) return null;
    if (btDet && btDet.id === r.id) return btDet;
    try { const res = await fetch(`/api/v1/feed/bt/${r.id}.json`, { cache: 'no-store' }); btDet = res.ok ? await res.json() : null; } catch (e) { btDet = null; }
    return btDet;
  }
  function drawBtEquity(d) {
    const init = d.init || 0, pts = uniqT(d.equity.filter(x => x[1] != null).map(x => ({ time: x[0], value: x[1] })));
    const c = freshChart($('#btEq'), withFmt(300, v => '$' + v.toLocaleString('en-US', { maximumFractionDigits: 0 })));
    const up = css('--up'), dn = css('--down');
    c.addBaselineSeries({ baseValue: { type: 'price', price: init }, topLineColor: up, bottomLineColor: dn, topFillColor1: rgba(up, 0.22), topFillColor2: rgba(up, 0.02),
      bottomFillColor1: rgba(dn, 0.02), bottomFillColor2: rgba(dn, 0.22), lineWidth: 2, priceLineVisible: false, lastValueVisible: true }).setData(pts);
    c.timeScale().setVisibleLogicalRange({ from: -4, to: pts.length + 2 });
    let peak = -Infinity, mdd = 0; pts.forEach(p => { peak = Math.max(peak, p.value); mdd = Math.max(mdd, peak > 0 ? (peak - p.value) / peak : 0); });
    const end = pts.length ? pts[pts.length - 1].value : null;
    $('#btEqMeta').innerHTML = end == null ? '표본 없음' : `시작 ${usd(init)} → <b class="${cls(end - init)}">${usd(end)}</b> · ${pct(init ? (end / init - 1) * 100 : 0)} · 최대 낙폭 ${(mdd * 100).toFixed(2)}%${d.equity_truncated ? ' · 표본 상한 도달' : ''}`;
  }
  function drawBtPrice(d, sym, focus) {
    const tf = d.tf_s || 300, snap = t => t - t % tf, bars = d.bars[sym] || [];
    PD = dg(sym);
    const o = chartOpts(300); o.timeScale = { ...o.timeScale, rightOffset: 4 }; const c = freshChart($('#btPx'), o); btPxChart = c;
    const cs = c.addCandlestickSeries({ ...candleOpts(), priceFormat: { type: 'price', precision: dg(sym), minMove: Math.pow(10, -dg(sym)) } });
    cs.setData(toC(bars));
    if (!bars.length) { $('#btPx').insertAdjacentHTML('beforeend', '<p class="faint" style="position:absolute;inset:40% 0 auto;text-align:center">이 기간 레이크 봉 없음</p>'); return; }
    const camps = d.campaigns.filter(x => x.symbol === sym).slice(0, 80), marks = [];
    camps.forEach(k => {
      const long = /LONG/.test(k.side || ''), col = long ? css('--up') : css('--down');
      k.fills.forEach(f => { const add = f[3] === 'add';
        marks.push(add ? { time: snap(f[0]), position: long ? 'belowBar' : 'aboveBar', shape: long ? 'arrowUp' : 'arrowDown', color: col, text: long ? '롱' : '숏' }
          : { time: snap(f[0]), position: long ? 'aboveBar' : 'belowBar', shape: 'circle', color: '#c4c2bc', text: k.closed_at && Math.abs(f[0] - k.closed_at) < tf && k.r != null ? `${k.r >= 0 ? '+' : '−'}${Math.abs(k.r).toFixed(2)}R` : '' }); });
      const end = k.closed_at || bars[bars.length - 1][0];
      if (k.stops.length) { const pts = uniqT(k.stops.map(s => ({ time: snap(s[0]), value: s[1] })).concat([{ time: snap(end), value: k.stops[k.stops.length - 1][1] }]));
        c.addLineSeries({ color: '#d9a441', lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }).setData(pts); }
      if (k.entry_px != null && k.opened_at) c.addLineSeries({ color: rgba(col, 0.7), lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false })
        .setData(uniqT([{ time: snap(k.opened_at), value: k.entry_px }, { time: snap(end), value: k.entry_px }]));
    });
    cs.setMarkers(marks.sort((a, b) => a.time - b.time));
    if (focus) c.timeScale().setVisibleRange({ from: snap(focus.opened_at || focus.closed_at) - 30 * tf, to: snap(focus.closed_at || bars[bars.length - 1][0]) + 30 * tf });
    else c.timeScale().setVisibleLogicalRange({ from: -12, to: bars.length + 4 });  // 왼쪽 여백: 첫 봉의 표식 글자가 잘리지 않게
  }
  function renderBtCamps(d) {
    const cs = d.campaigns;
    $('#btOrders').innerHTML = cs.length ? `<table class="t"><thead><tr><th class="l">심볼</th><th>방향</th><th>개시</th><th>청산</th><th>진입가</th><th>청산가</th><th class="l">사유</th><th>순손익</th><th>R</th></tr></thead><tbody>${cs.map((k, i) => `<tr class="click" data-btc="${i}"><td class="l"><b>${k.symbol}</b> <span class="faint">${k.stf || ''}</span></td><td class="${/LONG/.test(k.side || '') ? 'up' : 'down'}">${/LONG/.test(k.side || '') ? '롱' : '숏'}</td><td class="num muted">${k.opened_at ? kst(k.opened_at) : '—'}</td><td class="num muted">${k.closed_at ? kst(k.closed_at) : '보유 중'}</td><td class="num">${k.entry_px != null ? fp(k.symbol, k.entry_px) : '—'}</td><td class="num">${k.exit_px != null ? fp(k.symbol, k.exit_px) : '—'}</td><td class="l muted">${exitKo(k.exit)}</td><td class="num ${cls(k.net || 0)}">${k.net != null ? usd(k.net) : '—'}</td><td class="num ${cls(k.r || 0)}">${k.r != null ? k.r.toFixed(2) : '—'}</td></tr>`).join('')}</tbody></table>`
      : '<p class="faint" style="font-size:12.5px">이 실행에서 열린 캠페인 없음 — 탈락 사유는 왼쪽 퍼널</p>';
  }
  async function btCharts(r) {
    const box = $('#btCharts'), d = r.state === 'DONE' ? await loadBtDetail(r) : null;
    if (!d) { box.hidden = true; btDrawn = null; return false; }
    renderBtCamps(d);
    if (btDrawn === d.id) return true;  // 5초 폴링마다 다시 그리지 않는다(확대 유지)
    box.hidden = false; btDrawn = d.id;
    const syms = d.request.symbols, count = s => d.campaigns.filter(k => k.symbol === s).length;
    btPxSym = syms.slice().sort((a, b) => count(b) - count(a))[0];
    $('#btSym').innerHTML = syms.map(s => `<button data-bps="${s}" aria-pressed="${s === btPxSym}">${s}${count(s) ? ` <span class="faint">${count(s)}</span>` : ''}</button>`).join('');
    drawBtEquity(d); drawBtPrice(d, btPxSym);
    return true;
  }
  function btDetail(r) {
    if (!r || r.state !== 'DONE') { $('#btCharts').hidden = true; btDrawn = null; }
    if (!r) { $('#btTitle').textContent = '결과'; $('#btMeta').textContent = ''; $('#btChips').innerHTML = '<span class="faint">실행 기록을 누르면 결과가 나옵니다</span>'; ['#btDrop', '#btFunnel', '#btOrders'].forEach(id => { $(id).innerHTML = ''; }); $('#btTrans tbody').innerHTML = ''; return; }
    $('#btTitle').textContent = `결과 · ${btLabel(r)} · ${(r.request && r.request.symbols || []).join(' ')}`;
    $('#btMeta').textContent = r.source === 'desk' ? `${r.request && r.request.registry === 'operating' ? '운영' : '초안'} 레지스트리 · 엔진 바이너리 ${r.binary_sha256 ? r.binary_sha256.slice(0, 8) : '—'}` : '이전 세션 기록(pipeline/results)';
    if (r.state !== 'DONE') { $('#btChips').innerHTML = `<span class="rg">상태 <b>${r.state === 'RUNNING' ? '실행 중' : '실패'}</b></span>${r.error ? `<span class="faint" style="font-size:12.5px;white-space:pre-wrap">${r.error.slice(-400)}</span>` : ''}`; ['#btDrop', '#btFunnel', '#btOrders'].forEach(id => { $(id).innerHTML = ''; }); $('#btTrans tbody').innerHTML = ''; return; }
    $('#btChips').innerHTML = [['카드', r.cards], ['캠페인', r.campaigns], ['주문(끝 시점)', r.orders], ['체결 기록', r.fills], ['실현', usd(r.realized)], ['수수료', usd(r.fees)], ['펀딩', usd(r.funding)], ['순손익', usd(r.net)], ['적격 관측', r.funnel && r.funnel.observed_eligible]].map(([k, v]) => `<span class="rg">${k} <b class="num">${v ?? '—'}</b></span>`).join('')
      + `<span class="rg">판정 <b>${(r.campaigns || 0) < 20 ? '표본 부족 — 경제성 판단 불가' : '표본 충분'}</b></span>`;
    bars($('#btDrop'), r.funnel && r.funnel.dropped); bars($('#btFunnel'), r.funnel && r.funnel.stage_reasons);
    $('#btTrans tbody').innerHTML = Object.entries(r.transitions || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${k}</td><td class="num">${v.toLocaleString('en-US')}</td></tr>`).join('');
    btCharts(r).then(ok => { if (!ok) btOrderRows(r); });
  }
  function btOrderRows(r) {
    const rows = r.order_rows || [];
    $('#btOrders').innerHTML = rows.length ? `<table class="t"><thead><tr>${Object.keys(rows[0]).slice(0, 8).map(k => `<th class="l">${k}</th>`).join('')}</tr></thead><tbody>${rows.slice(0, 60).map(o => `<tr>${Object.keys(rows[0]).slice(0, 8).map(k => `<td class="l num">${typeof o[k] === 'object' ? JSON.stringify(o[k]).slice(0, 40) : String(o[k] ?? '').slice(0, 40)}</td>`).join('')}</tr>`).join('')}</tbody></table>` : '<p class="faint">주문·체결 없음</p>';
  }
  async function buildBt() {
    if (!$('#btFrom')) {
      const end = new Date(S.BTC.lakeEnd * 1000), d2 = end.toISOString().slice(0, 10), d1 = new Date(end.getTime() - 11 * 86400e3).toISOString().slice(0, 10);
      $('#btForm').innerHTML = `<label class="faint" style="font-size:12.5px">기간(UTC, 최대 31일 · 레이크 봉인 ${d2}까지)</label><div style="display:flex;gap:8px;align-items:center"><input type="date" id="btFrom" value="${d1}" class="btn"> → <input type="date" id="btTo" value="${d2}" class="btn"></div>
        <label class="faint" style="font-size:12.5px">심볼</label><div class="chips" id="btSyms">${SYMS.map(s => `<button class="st" data-bts="${s}" aria-pressed="true"><b>${s}</b></button>`).join('')}</div>
        <label class="faint" style="font-size:12.5px">레지스트리</label><div class="seg" id="btReg"><button data-reg="draft" aria-pressed="true">초안(메이저 1.0.11)</button><button data-reg="operating">운영</button></div>
        <button class="btn pri" id="btGo" style="justify-self:start">백테스트 실행</button><p class="faint" id="btMsg" style="font-size:12.5px">재생은 낮은 우선순위로 돌고, 3일 ≈ 3분 · 11일 ≈ 12분 걸립니다(디버그 빌드). 홀드아웃 잠금 구간은 엔진이 거부합니다.</p>`;
      $('#btSyms').addEventListener('click', e => { const b = e.target.closest('[data-bts]'); if (b) b.setAttribute('aria-pressed', String(b.getAttribute('aria-pressed') !== 'true')); });
      $('#btReg').addEventListener('click', e => { const b = e.target.closest('[data-reg]'); if (b) $$('#btReg button').forEach(x => x.setAttribute('aria-pressed', String(x === b))); });
      $('#btGo').addEventListener('click', async () => {
        const body = { from: $('#btFrom').value, to: $('#btTo').value, symbols: $$('#btSyms [aria-pressed="true"]').map(b => b.dataset.bts), registry: $('#btReg [aria-pressed="true"]').dataset.reg };
        $('#btGo').disabled = true;
        try { const r = await fetch('/api/v1/requests/backtest', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); const j = await r.json().catch(() => ({}));
          $('#btMsg').innerHTML = r.ok ? `<span class="okc">요청 접수 ${j.id} — 1분 안에 시작합니다</span>` : `<span class="badc">거부: ${j.error || r.status}</span>`; }
        catch (e) { $('#btMsg').innerHTML = `<span class="badc">요청 실패: ${e}</span>`; }
        $('#btGo').disabled = false; await loadBt(); renderBt();
      });
      $('#btSym').addEventListener('click', e => { const b = e.target.closest('[data-bps]'); if (!b || !btDet) return; btPxSym = b.dataset.bps; $$('#btSym button').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawBtPrice(btDet, btPxSym); });
      $('#btOrders').addEventListener('click', e => { const tr = e.target.closest('tr[data-btc]'); if (!tr || !btDet) return; const k = btDet.campaigns[+tr.dataset.btc]; btPxSym = k.symbol;
        $$('#btSym button').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.bps === k.symbol))); drawBtPrice(btDet, k.symbol, k); $('#btPx').scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' }); });
      $('#btRuns').addEventListener('click', e => { const tr = e.target.closest('tr[data-btid]'); if (!tr) return; btSel = tr.dataset.btid; renderBt(); });
    }
    await loadBt(); renderBt();
    clearInterval(btPoll); btPoll = setInterval(async () => { if ($('#pg-bt').hidden) return; await loadBt(); renderBt(); }, 5000);
  }
  function renderBt() {
    const runs = (btData && btData.runs) || [], q = (btData && btData.queued) || [];
    $('#btQueue').innerHTML = `${btData && btData.running ? '<span class="warnc">실행 중</span> · ' : ''}대기 ${q.length}건 · 행을 누르면 아래 결과`;
    $('#btRuns tbody').innerHTML = q.map(x => `<tr><td class="faint">${x.id}</td><td class="l muted">${x.request.from} → ${x.request.to} · ${x.request.symbols.join(' ')}</td><td class="warnc">대기</td><td colspan="7"></td></tr>`).join('')
      + (runs.length ? runs.map(r => `<tr class="click" data-btid="${r.id}" style="${r.id === btSel ? 'background:var(--s1)' : ''}"><td><b>${r.source === 'desk' ? '데스크' : '기록'}</b> <span class="faint num">${r.id.slice(-6)}</span></td><td class="l muted">${btLabel(r)} · ${(r.request && r.request.symbols || []).length}종</td><td class="${r.state === 'DONE' ? 'okc' : r.state === 'RUNNING' ? 'warnc' : 'badc'}">${r.state === 'DONE' ? '완료' : r.state === 'RUNNING' ? '실행 중' : '실패'}</td><td class="num">${r.cards ?? '—'}</td><td class="num">${r.campaigns ?? '—'}</td><td class="num">${r.orders ?? '—'}</td><td class="num">${r.fills ?? '—'}</td><td class="num ${r.net ? cls(r.net) : ''}">${usd(r.net)}</td><td class="num">${usd(r.fees)}</td><td class="num muted">${r.seconds ? Math.round(r.seconds / 60) + '분' : '—'}</td></tr>`).join('') : '<tr><td colspan="10" class="faint">실행 기록 없음</td></tr>');
    btDetail(runs.find(r => r.id === btSel) || null);
  }

  // ── 시스템: health · capability · 축 시각 · 피드 시각 ──
  const ago = us => { if (!us) return '—'; const s = Math.max(0, Date.now() / 1000 - us / 1e6); return s < 90 ? Math.round(s) + '초 전' : s < 5400 ? Math.round(s / 60) + '분 전' : s < 172800 ? Math.round(s / 3600) + '시간 전' : Math.round(s / 86400) + '일 전'; };
  function buildSys() {
    { const c = D.control || {}, st = rmRows('health').find(r => r.kind === 'STORAGE'), w = warnings();
      $('#sysChips').innerHTML = `<span class="rg"><span class="dot ${c.runtime_live ? 'live' : 'bad'}"></span>엔진 <b>${c.runtime_live ? '실시간' : '응답 없음'}</b></span><span class="rg"><span class="dot ok"></span>데스크 서버 <b>정상</b></span><span class="rg"><span class="dot ${bookLive ? 'ok' : 'warn'}"></span>오더북 <b>${bookLive ? '실시간' : '연결 안 됨'}</b></span>${st ? `<span class="rg">저장 <b>${st.watermark} · 여유 ${(Number(st.free_bytes) / 1e9).toFixed(0)}GB</b></span>` : ''}<span class="rg"><span class="dot ${w.length ? 'warn' : 'ok'}"></span>경고 <b>${w.length}</b></span>${w.length ? `<span class="faint" style="font-size:12.5px">${w.join(' · ')}</span>` : ''}`; }
    const ax = Object.entries(D.rm).map(([k, v]) => [k, v]), st = s => s === 'READY' ? 'ok' : s === 'EMPTY' ? 'off' : 'warn';
    const AXK = { assets: '시세·봉', map: '엔진 지도', derivs: '파생·청산맵', interpretation: '해석(거시·심리)', capital: '자본', campaigns: '캠페인', orders: '주문', cardbook: '카드', whynot: '퍼널', health: '건강', capability: '기능' };
    $('#freshTable tbody').innerHTML = ax.map(([k, v]) => `<tr><td>${AXK[k] || k}</td><td class="num muted">${ago(v.as_of)}</td><td class="faint">엔진 컷(1분)</td><td><span class="dot ${st(v.state)}" style="margin-right:6px"></span>${v.state || (v.error ? '읽기 실패' : '—')}${v.total != null ? ` · ${v.total}행` : ''}</td></tr>`).join('')
      + `<tr><td>데스크 피드</td><td class="num muted">${ago(D.feedAt * 1e6)}</td><td class="faint">5분</td><td><span class="dot ${Date.now() / 1000 - D.feedAt < 900 ? 'ok' : 'warn'}" style="margin-right:6px"></span>${Date.now() / 1000 - D.feedAt < 900 ? '정상' : '늦음'}</td></tr>`
      + SYMS.map(s => `<tr><td>${s} 레이크 1분봉</td><td class="num muted">${kst(S[s].lakeEnd)}</td><td class="faint">봉인 주기</td><td class="faint">이후 구간은 공개 시세로 보충</td></tr>`).join('');
    const H = rmRows('health'), sv = [];
    H.forEach(r => { const KO = { RUNTIME: '상주 엔진', STORAGE: '저장', LEDGER_WAL: '원장 WAL', CONTROL_INBOX: '운영자 inbox', CHECKPOINT: '체크포인트', PROJECTION: '읽기 모델 게시', TRANSPORT_WORKER: '수집 워커', ACTIVE_PACKAGE: '활성 패키지', LEDGER_QUEUE: '원장 대기열' };
      const bad = BAD_STATES.includes(r.state); let v = r.reason || r.value || r.state || '';
      if (r.kind === 'STORAGE') v = `여유 ${(Number(r.free_bytes) / 1e9).toFixed(0)}GB · 사용 ${(Number(r.used_bytes) / 1e9).toFixed(1)}GB / 상한 ${(Number(r.cap_bytes) / 1e9).toFixed(0)}GB · ${r.watermark}`;
      if (r.kind === 'RUNTIME') v = `${r.authority_mode === 'Entries' ? '진입 차단' : r.authority_mode} · kill epoch ${r.kill_epoch} · ${ago(r.heartbeat_us)}`;
      if (r.kind === 'TRANSPORT_WORKER') v = `${r.value} · ${ago(r.source_received_at_us)}`;
      sv.push([bad ? 'warn' : r.kind === 'RUNTIME' ? 'live' : 'ok', KO[r.kind] || r.kind, v]); });
    $('#services').innerHTML = gates(sv) + gates(rmRows('capability').filter(r => r.state !== 'Ready').map(r => ['warn', `${r.symbol || ''} ${r.capability}`, `${r.state}${r.reason ? ' · ' + r.reason : ''}`]));
  }
  // ── 기록: 엔진 상태 기록(health) · 주문 · 캠페인 사건. 리플레이 = 최근 24시간 BTC 1분봉 + 엔진 지도 ──
  let tlK = 'all';
  function timelineRows() {
    const out = [];
    rmRows('health').forEach(r => { const t = r.heartbeat_us || r.observed_at_us || r.last_success_us || r.as_of_us; if (t) out.push([BAD_STATES.includes(r.state) ? 'warn' : 'eng', t, `${r.kind}${r.reason ? ' · ' + r.reason : ''}${r.state ? ' · ' + r.state : ''}`]); });
    rmRows('orders').forEach(o => { const t = o.filled_at_us || o.created_at_us; if (t) out.push(['card', t, `${o.symbol} ${o.kind || '주문'} · ${o.state || ''}`]); });
    rmRows('campaigns').forEach(c => { if (c.event_at_us) out.push(['card', c.event_at_us, `${c.symbol || ''} ${c.event || c.status || ''}${c.reason ? ' · ' + c.reason : ''}`]); });
    if (D.control) out.push(['op', Date.now() * 1000, `현재 권한: ${D.control.autotrade_on ? '자동매매 켜짐' : '자동매매 꺼짐(진입 차단)'}${D.control.kill_flatten ? ' · 킬 켜짐' : ''}`]);
    return out.sort((a, b) => b[1] - a[1]);
  }
  const drawTL = () => { const rows = timelineRows().filter(x => tlK === 'all' || x[0] === tlK); $('#timeline').innerHTML = rows.length ? rows.slice(0, 60).map(([k, t, x]) => `<div><span><span class="dot ${k === 'warn' ? 'warn' : k === 'card' ? 'off' : 'ok'}" style="margin-right:8px"></span>${x}</span><span class="num faint">${kst(t / 1e6)}</span></div>`).join('') : '<p class="faint">기록 없음</p>'; };
  $('#tlSeg').addEventListener('click', e => { const b = e.target.closest('[data-k]'); if (!b) return; tlK = b.dataset.k; $$('#tlSeg button').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawTL(); });
  function buildLog() {
    PD = 1; const ch = LightweightCharts.createChart($('#rpChart'), chartOpts(340)), cs = ch.addCandlestickSeries(candleOpts()), bars = S.BTC.m1.slice(-1440), zl = zoneLayer(1); cs.attachPrimitive(zl);
    const draw = k => { const sub = bars.slice(0, k + 1), t = sub[sub.length - 1], w = sub.slice(-240); cs.setData(toC(sub));
      const lo = Math.min(...w.map(r => r[3])), hi = Math.max(...w.map(r => r[2])); zl.data = S.BTC.levels.filter(z => z.blocking && z.lo < hi * 1.003 && z.hi > lo * 0.997).map(z => ({ ...z, role: roleOf(z, t[4]) })); if (zl.req) zl.req();
      ch.timeScale().setVisibleLogicalRange({ from: sub.length - 240, to: sub.length + 4 }); $('#rpTime').textContent = kst(t[0]);
      const inZ = S.BTC.levels.filter(z => z.blocking && z.lo <= t[4] && z.hi >= t[4]); $('#rpState').textContent = inZ.length ? `구역 안 ${fp('BTC', inZ[0].lo)}–${fp('BTC', inZ[0].hi)} · 카드 없음` : '구역 밖 · 카드 없음'; };
    $('#rpRange').addEventListener('input', e => draw(+e.target.value)); draw(+$('#rpRange').value);
    let tm = null; $('#rpPlay').addEventListener('click', () => { if (tm) { clearInterval(tm); tm = null; $('#rpPlay').textContent = '재생'; return; } $('#rpPlay').textContent = '멈춤';
      tm = setInterval(() => { const r = $('#rpRange'); if (+r.value >= +r.max) { clearInterval(tm); tm = null; $('#rpPlay').textContent = '재생'; return; } r.value = +r.value + 3; draw(+r.value); }, 60); });
  }

  // ── 상단 테이프(속도 결합 마키) — 출처: RewampUI velocity-marquee-text(Palak, MIT) 계산을 주식 데스크 rewamp.ts 방식으로 다시 씀 ──
  (function tape() {
    const us = (id, l, f) => { const a = (D.us_daily[id] || []).map(r => [r[0], r[1] / 1e8]); if (a.length < 2) return ''; const v = a[a.length - 1][1], c = (v / a[a.length - 2][1] - 1) * 100; return `<span class="tp"><b>${l}</b> <span class="num">${f(v)}</span> <span class="num ${cls(c)}">${pct(c)}</span> <span class="faint">전일 마감</span></span>`; };
    const items = SYMS.map(s => `<span class="tp"><b>${s}</b> <span class="num">${fp(s, last(s))}</span> <span class="num ${cls(change(s, 24))}">${pct(change(s, 24))}</span></span>`).join('')
      + (D.alt ? `<span class="tp"><b>BTC.D</b> <span class="num">${D.alt.btc_d}%</span></span><span class="tp"><b>전체 시총</b> <span class="num">$${D.alt.mcap_t.toFixed(2)}T</span> <span class="num ${cls(D.alt.mcap_24h)}">${pct(D.alt.mcap_24h, 1)}</span></span>` : '')
      + us('SP500', 'S&P 500', v => v.toFixed(0)) + us('VIXCLS', 'VIX', v => v.toFixed(2)) + us('DTWEXBGS', '달러지수', v => v.toFixed(2)) + us('DGS10', '미 10년물', v => v.toFixed(2) + '%')
      + `<span class="tp"><b>공포·탐욕</b> <span class="num">${D.fear_greed[D.fear_greed.length - 1][1]}</span></span>`;
    const track = $('#tapeTrack'); track.innerHTML = items + items;
    let x = 0, rate = 1, target = 1, v = 0, lastT = performance.now(), drag = null; const BASE = 40;
    const frame = now => { const dt = Math.min(0.05, (now - lastT) / 1000); lastT = now;
      if (!drag) { let left = dt; while (left > 1e-6) { const h = Math.min(0.008, left); const a = -400 * (rate - target) - 50 * v; v += a * h; rate += v * h; left -= h; } }
      const half = track.scrollWidth / 2; x -= rate * BASE * dt; if (x <= -half) x += half; if (x > 0) x -= half; track.style.transform = `translate3d(${x}px,0,0)`;
      requestAnimationFrame(frame); };
    if (!reduce) requestAnimationFrame(frame);
    const el = $('#mtape'); el.addEventListener('wheel', e => { rate = Math.max(-6, Math.min(6, rate + e.deltaY * 0.015)); }, { passive: true });
    el.addEventListener('pointerdown', e => { drag = { x: e.clientX, t: performance.now() }; el.setPointerCapture(e.pointerId); });
    el.addEventListener('pointermove', e => { if (!drag) return; const now = performance.now(), dx = e.clientX - drag.x, dts = Math.max(0.008, (now - drag.t) / 1000); x += dx; rate = Math.max(-6, Math.min(6, -(dx / dts) / BASE)); drag = { x: e.clientX, t: now }; });
    el.addEventListener('pointerup', () => { drag = null; v = 0; });
  })();

  // ── 브리핑 달력: 월 격자 + 다음 이벤트 + 이벤트 팝업(과거 결과·BTC 반응·이번 예상·해석) ──
  const M = D.macro, KN = M ? M.name : {}, KU = M ? M.unit : {};
  const calEvents = () => { const ev = []; if (!M) return ev; Object.entries(M.hist).forEach(([k, rows]) => rows.slice(-6).forEach(r => ev.push({ t: r.t, kind: k, past: true, r }))); M.up.forEach(u => ev.push({ t: u.t, kind: u.kind, past: false, u })); return ev; };
  let calMonth = (() => { const n = new Date(); return [n.getFullYear(), n.getMonth()]; })();
  const kday2 = t => { const x = new Date(t * 1000 + 9 * 3600 * 1000); return [x.getUTCFullYear(), x.getUTCMonth(), x.getUTCDate()]; };
  function buildCal() {
    const [Y, Mo] = calMonth, first = new Date(Date.UTC(Y, Mo, 1)), start = first.getUTCDay(), days = new Date(Date.UTC(Y, Mo + 1, 0)).getUTCDate(), today = kday2(Date.now() / 1000), evs = calEvents();
    const cells = []; for (let i = 0; i < start; i++) cells.push('<div class="cd off"></div>');
    for (let d = 1; d <= days; d++) { const es = evs.filter(e => { const k = kday2(e.t); return k[0] === Y && k[1] === Mo && k[2] === d; }); const isT = today[0] === Y && today[1] === Mo && today[2] === d;
      cells.push(`<div class="cd ${isT ? 'today' : ''}"><span class="dn">${d}</span>${es.map(e => `<button class="ev ${e.past ? 'past' : ''} k-${e.kind}" data-ev="${e.kind}:${e.t}">${e.kind}</button>`).join('')}</div>`); }
    $('#calGrid').innerHTML = `<div class="pn-h" style="margin-bottom:6px"><button class="btn" data-calm="-1" style="padding:1px 8px">‹</button><b>${Y}년 ${Mo + 1}월</b><button class="btn" data-calm="1" style="padding:1px 8px">›</button></div>
      <div class="cg">${['일', '월', '화', '수', '목', '금', '토'].map(x => `<div class="cw">${x}</div>`).join('')}${cells.join('')}</div>`;
    const nx = M && M.up[0];
    if (nx) { const cons = consText(nx); $('#calNext').innerHTML = `<div class="pn-h"><span><b>${KN[nx.kind]}</b> · ${kst(nx.t)} KST</span><span class="num warnc" id="calCd"></span></div><p class="muted" style="font-size:13px">${cons}</p><p class="faint" style="font-size:12px">발표 앞뒤 30분 신규 진입 멈춤 · 누르면 과거 결과와 해석</p>`; $('#calNext').dataset.ev = `${nx.kind}:${nx.t}`; }
  }
  function consText(u) {
    const parts = [];
    if (u.ff && u.ff.forecast) parts.push(`이코노미스트 예상 ${u.ff.forecast}(이전 ${u.ff.previous || '—'})`);
    if (u.kind === 'CPI' && u.kalshi && u.kalshi.mean != null) parts.push(`예측시장 내재 ${u.kalshi.mean.toFixed(2)}%`);
    if (u.kind === 'FOMC' && Array.isArray(u.kalshi)) parts.push('예측시장 ' + u.kalshi.filter(x => x[1] >= 0.05).map(x => `${x[0]} ${(x[1] * 100).toFixed(0)}%`).join(' · '));
    return parts.length ? parts.join(' · ') : '예상치 아직 없음(발표 주간에 이코노미스트 예상이 들어옴)';
  }
  setInterval(() => { const el = $('#calCd'); if (!el || !M || !M.up[0]) return; const s = Math.max(0, M.up[0].t - Date.now() / 1000); el.textContent = `${Math.floor(s / 86400)}일 ${String(Math.floor(s % 86400 / 3600)).padStart(2, '0')}:${String(Math.floor(s % 3600 / 60)).padStart(2, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`; }, 1000);
  const dirKo = d => d === 'SUPPORTS_SHORT' ? '<span class="down">숏 우호</span>' : d === 'SUPPORTS_LONG' ? '<span class="up">롱 우호</span>' : d === 'MIXED' ? '<span class="faint">혼재</span>' : d === 'NEUTRAL' ? '<span class="faint">예상 부합</span>' : '—';
  function eventPopup(kind, t) {
    const rows = M.hist[kind].filter(r => r.actual != null || r.react).slice(-8), st = M.stats[kind], u = M.up.find(x => x.kind === kind && x.t === t), past = M.hist[kind].find(r => r.t === t), unit = KU[kind];
    const fmtv = v => v == null ? '—' : kind === 'NFP' ? Math.round(v).toLocaleString('en-US') : kind === 'FOMC' ? (v > 0 ? '+' : '') + Math.round(v) : v.toFixed(2);
    const hot = kind === 'NFP' ? '예상보다 강하게' : kind === 'FOMC' ? '예상보다 매파(인상 쪽)' : '예상보다 높게', cool = kind === 'NFP' ? '예상보다 약하게' : kind === 'FOMC' ? '예상보다 비둘기(인하 쪽)' : '예상보다 낮게';
    const head = u ? `<div class="pn"><div class="pn-h"><h2>이번 발표 · ${kst(u.t)} KST</h2><span class="meta">D-${Math.ceil((u.t - Date.now() / 1000) / 86400)}</span></div><p class="muted">${consText(u)}</p>
        <div class="row2" style="margin-top:6px"><div class="sc" style="border-top-color:var(--down)"><h3><span>${hot} 나오면</span><span>${kind === 'NFP' ? '혼재' : '숏 우호'}</span></h3><span class="muted" style="font-size:13px">과거 ${st.hot_n}번 · BTC 24시간 평균 <b class="num ${cls(st.hot_avg24 || 0)}">${pct(st.hot_avg24, 2)}</b></span><span class="faint" style="font-size:12.5px">${kind === 'NFP' ? '고용 강세 = 금리 인하 지연이지만 경기 호조 — 방향이 갈림' : '물가·금리 부담 → 위험자산 약세 쪽'}</span></div>
        <div class="sc" style="border-top-color:var(--up)"><h3><span>${cool} 나오면</span><span>${kind === 'NFP' ? '혼재' : '롱 우호'}</span></h3><span class="muted" style="font-size:13px">과거 ${st.cool_n}번 · BTC 24시간 평균 <b class="num ${cls(st.cool_avg24 || 0)}">${pct(st.cool_avg24, 2)}</b></span><span class="faint" style="font-size:12.5px">${kind === 'NFP' ? '고용 약세 = 인하 기대 ↑ 이지만 침체 우려' : '인하 기대 ↑ → 위험자산 강세 쪽'}</span></div></div>
        <p class="faint" style="font-size:12.5px">발표 뒤 24시간 BTC 평균 절대 변동 ${st.abs_avg24}% · 앞뒤 30분 신규 진입 멈춤. 결과가 들어오면 이 칸이 "실제 vs 예상 · 놀람 크기 · 해석"으로 바뀝니다.</p></div>`
      : past ? `<div class="pn"><div class="pn-h"><h2>결과 · ${past.date}</h2></div><p class="verdict" style="font-size:15px">실제 <b class="num">${fmtv(past.actual)}${unit}</b> · 예측시장 예상 <b class="num">${fmtv(past.implied)}${unit}</b> · 놀람 z <b class="num">${past.z == null ? '—' : past.z.toFixed(2)}</b> → ${dirKo(past.dir)}</p><p class="muted">BTC 반응 1시간 ${pct(past.react && past.react[0])} · 4시간 ${pct(past.react && past.react[1])} · 24시간 ${pct(past.react && past.react[2])}</p></div>` : '';
    const maxR = Math.max(...rows.map(r => r.react ? Math.abs(r.react[2] || 0) : 0), 1);
    const chart = `<svg viewBox="0 0 640 150" class="svgbox"><line x1="0" x2="640" y1="75" y2="75" stroke="${css('--line2')}"/>${rows.map((r, i) => { const x = 20 + i * 78, z = r.z == null ? 0 : Math.max(-3, Math.min(3, r.z)), rv = r.react && r.react[2] != null ? r.react[2] : 0;
      return `<rect x="${x}" y="${z >= 0 ? 75 - z * 20 : 75}" width="22" height="${Math.abs(z) * 20}" fill="${css('--vio')}" opacity="0.7"/><rect x="${x + 26}" y="${rv >= 0 ? 75 - rv / maxR * 60 : 75}" width="22" height="${Math.abs(rv) / maxR * 60}" fill="${rv >= 0 ? css('--up') : css('--down')}"/><text x="${x + 24}" y="146" fill="${css('--ink3')}" font-size="10" text-anchor="middle" font-family="IBM Plex Mono">${r.date.slice(2, 7)}</text>`; }).join('')}<text x="636" y="12" fill="${css('--ink3')}" font-size="11" text-anchor="end" font-family="IBM Plex Sans KR">보라 = 놀람 z · 빨강/파랑 = BTC 24시간</text></svg>`;
    openDlg(`<div class="pn-h"><h2>${KN[kind]}</h2><button class="btn" data-close="1">닫기</button></div>${head}
      <div class="pn"><div class="pn-h"><h2>지난 ${rows.length}번</h2><span class="meta">실제 = 발표일 최초 값 · 예상 = 예측시장 내재 · BTC = 레이크 1분봉 <span class="real">실제</span></span></div>${chart}
      <div class="tbl-wrap"><table class="t"><thead><tr><th>발표</th><th>예상</th><th>실제</th><th>놀람 z</th><th class="l">해석</th><th>BTC 1시간</th><th>4시간</th><th>24시간</th></tr></thead><tbody>${rows.slice().reverse().map(r => `<tr><td class="num">${r.date}</td><td class="num">${fmtv(r.implied)}</td><td class="num">${fmtv(r.actual)}</td><td class="num">${r.z == null ? '—' : r.z.toFixed(2)}</td><td class="l">${dirKo(r.dir)}</td>${(r.react || [null, null, null]).map(v => `<td class="num ${v == null ? 'faint' : cls(v)}">${pct(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      <p class="faint" style="font-size:12px">해석 규칙 = 물가·금리 놀람 z &gt; +0.5 숏 우호 · &lt; −0.5 롱 우호, 고용은 혼재(레이크 macro_surprise 규칙과 같음). 놀람 z = (실제 − 예상) ÷ 이전 놀람들의 표준편차. 놀람 z·해석은 레이크 macro_surprise 값 그대로(2026-10-07 FOMC·고용 예상치 단위 원본 수정).</p></div>`);
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-calm]'); if (b) { calMonth = [calMonth[0], calMonth[1] + +b.dataset.calm]; if (calMonth[1] < 0) calMonth = [calMonth[0] - 1, 11]; if (calMonth[1] > 11) calMonth = [calMonth[0] + 1, 0]; buildCal(); }
    const ev = e.target.closest('[data-ev]'); if (ev) { const [k, t] = ev.dataset.ev.split(':'); eventPopup(k, +t); }
  });
  buildCal();

  // ── 시작 화면(약 2초): 입자가 모여 CRYPTO → 부제 해독 → 실제 점검 줄 → 커튼. 출처: 주식 데스크 Splash.svelte(RewampUI character-scramble-text, MIT) ──
  (function splash() {
    const root = $('#splash'); if (!root) return;
    const SUB = 'CRYPTO TRADING DESK', GL = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', t0 = performance.now();
    const c = D.control || {}, feedAge = Date.now() / 1000 - D.feedAt, mapN = SYMS.filter(s => S[s].levels.length).length;
    const lines = [['엔진', c.runtime_live ? `실시간 · 결과 ${c.heartbeat_age_s}초 전 · ${c.autotrade_on ? '자동매매 켜짐' : '진입 차단'}` : '응답 없음', c.runtime_live ? 'ok' : 'warn'],
      ['시세', `1분봉 ${SYMS.length}종 · 마지막 ${kst(S.BTC.m1[S.BTC.m1.length - 1][0])}`, 'ok'], ['지도', `제안 강한 구간 ${SYMS.reduce((a, s) => a + HI(s).strong.length, 0)}개 · 엔진 지도 ${mapN}/5`, mapN < 5 ? 'warn' : 'ok'],
      ['피드', `${Math.round(feedAge / 60)}분 전 · 옵션 ${D.opt ? D.opt.n + '종목' : '없음'} · 다음 ${M && M.up[0] ? KN[M.up[0].kind] : '—'}`, feedAge < 900 ? 'ok' : 'warn']];
    $('#bootLines').innerHTML = lines.map(([k, v, tone]) => `<li class="bl tone-${tone}"><span class="mk">${tone === 'ok' ? '✓' : '⚠'}</span><span class="lb">${k}</span><span class="vl">${v}</span></li>`).join('');
    const done = () => { root.classList.add('gone'); setTimeout(() => root.remove(), 700); };
    if (reduce || innerWidth < 2 || innerHeight < 2) {  // a hidden or background tab has no size: show the static splash instead of failing startup
      $('#splSub').textContent = SUB; root.querySelectorAll('.bl').forEach(l => l.classList.add('on')); setTimeout(done, 700); return; }
    const cv = $('#splCanvas'), ctx = cv.getContext('2d'), dpr = Math.min(2, devicePixelRatio || 1), W = innerWidth, Hh = innerHeight; cv.width = W * dpr; cv.height = Hh * dpr; cv.style.width = W + 'px'; cv.style.height = Hh + 'px'; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const off = document.createElement('canvas'), fs = Math.min(W * 0.16, Hh * 0.2); off.width = W; off.height = fs * 1.4; const oc = off.getContext('2d'); oc.font = `700 ${fs}px "IBM Plex Mono", monospace`; oc.textAlign = 'center'; oc.textBaseline = 'middle'; oc.fillStyle = '#fff'; oc.fillText('CRYPTO', W / 2, fs * 0.7);
    const data = oc.getImageData(0, 0, W, off.height).data, pts = [], pitch = Math.max(3, fs / 26), oy = Hh * 0.38 - fs * 0.7;
    for (let y = 0, row = 0; y < off.height; y += pitch * 0.866, row++) for (let x = row % 2 ? pitch / 2 : 0; x < W; x += pitch) if (data[((y | 0) * W + (x | 0)) * 4 + 3] > 128) pts.push([x, y + oy]);
    const P = pts.map(([hx, hy]) => { const a = Math.random() * Math.PI * 2, r = Math.max(W, Hh) * (0.5 + Math.random() * 0.4); return { hx, hy, x: W / 2 + Math.cos(a) * r, y: Hh * 0.4 + Math.sin(a) * r * 0.6, vx: 0, vy: 0 }; });
    $('#splText').style.top = (oy + fs * 1.35) + 'px';
    const COL = ['#f4e3bf', '#ecc77b', '#d9a441', '#c98a2e'];
    const frame = now => { const el = now - t0; ctx.clearRect(0, 0, W, Hh);
      P.forEach(p => { p.vx = (p.vx + (p.hx - p.x) * 0.045) * 0.82; p.vy = (p.vy + (p.hy - p.y) * 0.045) * 0.82; p.x += p.vx; p.y += p.vy; const sp = Math.min(3, Math.hypot(p.vx, p.vy) / 4 | 0); ctx.fillStyle = COL[sp]; ctx.fillRect(p.x, p.y, pitch * 0.62, pitch * 0.62); });
      if (el > 450) { const k = Math.floor((el - 450) / 45); $('#splSub').textContent = SUB.split('').map((c, i) => i < k || c === ' ' ? c : GL[Math.floor(Math.random() * GL.length)]).join(''); $('#splSub').classList.add('on'); }
      root.querySelectorAll('.bl').forEach((l, i) => { if (el > 900 + i * 170) l.classList.add('on'); });
      if (el < 2000) requestAnimationFrame(frame); else { $('#splSub').textContent = SUB; done(); } };
    requestAnimationFrame(frame);
    const skip = () => { root.classList.add('gone'); setTimeout(() => root.remove(), 500); removeEventListener('keydown', skip); };
    addEventListener('keydown', skip); root.addEventListener('pointerdown', skip);
  })();

  go('brief');
  // 1분마다 readmodel 갱신(엔진 컷 주기), 5분마다 피드 갱신. 계산 캐시를 비우고 지금 화면만 다시 그린다.
  let ticks = 0;
  setInterval(async () => {
    try {
      ticks++; if (ticks % 5 === 0) await D.reloadFeed();
      await refreshLive(D);
      for (const k in scCache) delete scCache[k]; for (const k in plCache) delete plCache[k];
      renderGbar(); if (!(dlg().open)) { if (page === 'obs' && mainChart) keepRange = mainChart.timeScale().getVisibleLogicalRange(); renderPage(page); }
    } catch (e) { console.warn('[desk] 갱신 실패', e); }
  }, 60000);

}
