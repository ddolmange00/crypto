// 크립토 섀도우 데스크 — 화면 로직. 데이터 = 데스크 피드(/api/v1/feed, 히스토리·파생) + readmodel(/api/v1/rm, 실시간).
// 주문·계좌 경로 없음(읽기 전용). 데스크가 계산한 값은 화면에 '시안 계산'으로 표시한다.
import { LightweightCharts } from './lwc.js';
import { makePanels } from './panels.js';
import { loadDesk, refreshLive } from './data.js';

export async function startDesk() {

  try { const th = localStorage.getItem('desk-theme'); if (th === 'light' || th === 'dark') document.documentElement.dataset.theme = th; } catch (e) { /* 저장소 막힘 — 다크 기본 */ }
  const D = await loadDesk();
  window.__desk = D;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const SYMS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB'];
  const S = D.symbols;
  // 요약 우선 배치(2026-10-19 정민님 시안 B 채택)
  {
    // 브리핑: 시장 지표 칸(알트 시즌·청산 군집·가격×OI·공포·스테이블·옵션)을 아래 3칸 격자로 — 그리기 전에 옮긴다
    const mkt = document.createElement('section'); mkt.className = 'mkt'; mkt.innerHTML = '<p class="mkt-h">시장 지표</p>';
    const left = $('#pg-brief .grid.brief > .col');
    [$('#altBox')?.closest('.pn'), ...left.querySelectorAll(':scope > .row2, :scope > .row3')].forEach(n => n && mkt.append(n));
    ($('#briefBot') || $('#pg-brief .grid.brief')).after(mkt);
    document.addEventListener('click', e => {
      const t = e.target.closest('[data-fold]'); if (!t) return;
      const key = t.dataset.fold, el = document.documentElement;
      el.toggleAttribute(key);
      $$(`[data-fold="${key}"]`).forEach(b => b.textContent = el.hasAttribute(key) ? b.dataset.on : b.dataset.off);
    });
  }
  const dg = s => S[s].digits;
  const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fp = (s, v) => v == null || !isFinite(v) ? '—' : v.toLocaleString('en-US', { minimumFractionDigits: dg(s), maximumFractionDigits: dg(s) });
  const pct = (v, k = 2) => v == null || !isFinite(v) ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(k) + '%';
  const cls = v => v == null || !isFinite(v) ? 'faint' : v >= 0 ? 'up' : 'down';
  const last = s => S[s].m1[S[s].m1.length - 1][4];
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const ns = 'http://www.w3.org/2000/svg';
  const mk = (t, at, p) => { const e = document.createElementNS(ns, t); for (const k in at) e.setAttribute(k, at[k]); if (p) p.appendChild(e); return e; };
  const kst = (t, o) => new Date(t * 1000).toLocaleString('ko-KR', Object.assign({ month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Seoul' }, o || {}));
  const kday = t => new Date(t * 1000).toLocaleDateString('ko-KR', { month: 'numeric', day: 'numeric', timeZone: 'Asia/Seoul' });
  const hhmmss = d => d.toLocaleTimeString('en-GB', { hour12: false, timeZone: 'Asia/Seoul' });
  const visible = () => !reduce && document.visibilityState === 'visible';
  // 시세 시각 = 마지막 1분봉 마감. t초 시점 가격 = 그때까지 마감한 봉의 종가(1분봉이 덮으면 1분봉, 아니면 1시간봉) —
  // 형성 중인 1시간봉 끝값을 'N시간 전'으로 쓰지 않는다(10-12 예측력 조사 §8-4).
  const nowOf = s => { const m = S[s].m1; return m.length ? m[m.length - 1][0] + 60 : Date.now() / 1000; };
  const closeBy = (bars, dur, t) => { let lo = 0, hi = bars.length - 1, k = -1; while (lo <= hi) { const mid = (lo + hi) >> 1; if (bars[mid][0] + dur <= t) { k = mid; lo = mid + 1; } else hi = mid - 1; } return k < 0 ? null : bars[k][4]; };
  const priceAt = (s, t) => (S[s].m1.length && S[s].m1[0][0] + 60 <= t ? closeBy(S[s].m1, 60, t) : null) ?? closeBy(S[s].h1, 3600, t);
  const changeSec = (s, sec) => { const prev = priceAt(s, nowOf(s) - sec); return prev ? (last(s) / prev - 1) * 100 : null; };
  const change = (s, hours) => changeSec(s, hours * 3600);
  const vol24 = s => { const t0 = nowOf(s) - 86400; return S[s].m1.filter(r => r[0] >= t0).reduce((a, b) => a + b[5] * b[4], 0); };
  function atr(bars, n) { let a = null; for (let i = 1; i < bars.length; i++) { const tr = Math.max(bars[i][2] - bars[i][3], Math.abs(bars[i][2] - bars[i - 1][4]), Math.abs(bars[i][3] - bars[i - 1][4])); a = a == null ? tr : (a * (n - 1) + tr) / n; } return a; }
  function daily(s) { if (S[s].d1) return S[s].d1; const m = new Map(); S[s].h1.forEach(r => { const k = r[0] - (r[0] % 86400); const g = m.get(k); if (!g) m.set(k, [k, r[1], r[2], r[3], r[4], r[5]]); else { g[2] = Math.max(g[2], r[2]); g[3] = Math.min(g[3], r[3]); g[4] = r[4]; g[5] += r[5]; } }); return (S[s].d1 = [...m.values()]); }
  function oiChange7(s) { const oi = S[s].oi; if (!oi.length || S[s].live.oi == null) return null; const tr = Date.now() / 1000 - 7 * 86400; let k = oi.length - 1; while (k > 0 && oi[k][0] > tr) k--; return (S[s].live.oi / oi[k][1] - 1) * 100; }

  // ── 엔진 구역 · 원본 카드 표시 · 큰 틀 · 패턴 ──
  const roleOf = (z, p) => z.hi < p ? 'sup' : z.lo > p ? 'res' : 'in';
  function near(s) {
    const p = last(s), bl = S[s].levels.filter(z => z.blocking);
    return { p, below: bl.filter(z => z.hi < p).sort((a, b) => b.hi - a.hi), above: bl.filter(z => z.lo > p).sort((a, b) => a.lo - b.lo), inside: bl.filter(z => z.lo <= p && z.hi >= p) };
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
    // 칸 경계는 끌어서 크기를 바꿀 수 있다(이름표는 ResizeObserver로 따라가고, 바꾼 비율은 1분 갱신 뒤에도 유지).
    return { height: h, layout: { background: { color: 'transparent' }, textColor: css('--ink3'), fontFamily: 'JetBrains Mono, monospace', fontSize: 11,
        panes: { separatorColor: css('--line2'), separatorHoverColor: 'rgba(217,119,87,0.28)', enableResize: true } },
      grid: { vertLines: { color: css('--grid') }, horzLines: { color: css('--grid') } },
      rightPriceScale: { borderColor: css('--line'), minimumWidth: 78 }, timeScale: { borderColor: css('--line'), timeVisible: true, secondsVisible: false, rightOffset: 6 },
      crosshair: { mode: 0, vertLine: { color: css('--ink3'), labelBackgroundColor: css('--s3') }, horzLine: { color: css('--ink3'), labelBackgroundColor: css('--s3') } },
      localization: { priceFormatter: v => v.toLocaleString('en-US', { minimumFractionDigits: PD, maximumFractionDigits: PD }), timeFormatter: t => kst(t) } };
  }
  const withFmt = (h, f) => { const o = chartOpts(h); o.localization = { ...o.localization, priceFormatter: f }; return o; };
  const candleOpts = () => ({ upColor: css('--up'), downColor: css('--down'), borderVisible: false, wickUpColor: css('--up'), wickDownColor: css('--down') });
  const toC = bars => bars.map(r => ({ time: r[0], open: r[1], high: r[2], low: r[3], close: r[4] }));
  // 차트 안 겹침 레이어. 캔들 시리즈의 칸(가격 칸 0)에만 그려진다 — 보조지표는 별도 칸이라 덮지 않는다.
  // topFn이 있으면 같은 레이어가 캔들 위 층도 그린다(띠는 캔들 아래, 이름표는 캔들 위).
  class Layer {
    constructor(drawFn, z, topFn) { this.drawFn = drawFn; this.z = z || 'bottom'; this.topFn = topFn || null; this.on = true; this.data = null; }
    attached(p) { this.chart = p.chart; this.series = p.series; this.req = p.requestUpdate; }
    detached() { this.series = null; }
    updateAllViews() {}
    set(on) { this.on = on; if (this.req) this.req(); }
    paneViews() { const L = this, view = (z, fn) => ({ zOrder: () => z, renderer: () => ({ draw: target => { if (!L.on || !L.series || !L.data) return; target.useBitmapCoordinateSpace(sc => { const c = sc.context; c.save(); fn(c, sc, L); c.restore(); }); } }) });
      return L.topFn ? [view(L.z, L.drawFn), view('top', L.topFn)] : [view(L.z, L.drawFn)]; }
  }
  const font = (sc, px, w) => `${w || 400} ${Math.round(px * sc.verticalPixelRatio)}px "Noto Sans KR", sans-serif`;
  const RGB = { sup: '77,143,255', res: '255,90,106', in: '217,119,87', ref: '140,138,132' };
  // 이름표 칩(어두운 바탕 + 글자 1~2줄). 반환 = 칩 높이(비트맵 px).
  function chip(c, sc, x, yTop, lines, col) {
    const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, pad = 5 * hr, lh = 13.5 * r;
    c.font = font(sc, 11, 600); const w1 = c.measureText(lines[0]).width; c.font = font(sc, 10.5); const w2 = lines[1] ? c.measureText(lines[1]).width : 0;
    const w = Math.max(w1, w2) + 2 * pad, h = (lines[1] ? 2 : 1) * lh + 5 * r;
    c.fillStyle = css('--chip-bg'); c.fillRect(x, yTop, w, h); c.fillStyle = `rgba(${col},0.9)`; c.fillRect(x, yTop, 2 * hr, h);
    c.textAlign = 'left'; c.textBaseline = 'alphabetic'; c.font = font(sc, 11, 600); c.fillStyle = `rgba(${col},1)`; c.fillText(lines[0], x + pad, yTop + lh);
    if (lines[1]) { c.font = font(sc, 10.5); c.fillStyle = css('--ink2'); c.fillText(lines[1], x + pad, yTop + 2 * lh - 1 * r); }
    return h;
  }

  const TFT = { MO1: '월봉', W1: '주봉', D1: '일봉', H4: '4H', H1: '1H', M15: '15m', M5: '5m', M1: '1m' };
  // 겹침 확인용 사각형 목록(비트맵 px). 위 22px은 차트 제목 자리.
  const boxes = () => { const used = []; return { fits: (x, y, w, h, Hb) => y >= 22 && y + h <= Hb && !used.some(u => x < u[2] && x + w > u[0] && y < u[3] && y + h > u[1]), add: (x, y, w, h) => used.push([x, y, x + w, y + h]) }; };
  // 엔진 기록 시각(초) → 그 시각을 품은 차트 봉의 시작 시각. 차트 범위 밖이면 null.
  const barSnap = (bars, dur) => t => { if (!bars.length || t == null || t < bars[0][0] || t >= bars[bars.length - 1][0] + dur) return null;
    let lo = 0, hi = bars.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (bars[mid][0] <= t) lo = mid; else hi = mid - 1; } return bars[lo][0]; };
  function liqLayer() {
    // 오른쪽 끝에서 inset(px)만큼 비운다(엔진 구간 기둥 자리)
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, W = sc.bitmapSize.width - (L.data.inset || 0) * sc.horizontalPixelRatio, mx = L.data.max, maxW = W * 0.24;
      L.data.rows.forEach(b => { const y1 = L.series.priceToCoordinate(b[1]), y2 = L.series.priceToCoordinate(b[0]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(r, Math.abs(y2 - y1) * r - 1), wl = b[2] / mx * maxW, ws = b[3] / mx * maxW;
        c.fillStyle = 'rgba(74,141,255,0.5)'; c.fillRect(W - wl - ws, top, wl, h); c.fillStyle = 'rgba(255,84,104,0.5)'; c.fillRect(W - ws, top, ws, h); });
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.9)'; c.textAlign = 'right'; c.fillText('청산 군집 · 파랑 롱 청산 · 빨강 숏 청산', W - 6 * sc.horizontalPixelRatio, sc.bitmapSize.height - 8 * r); }, 'bottom');
  }
  function vpLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, W = sc.bitmapSize.width, maxW = W * 0.16, mx = L.data.max;
      L.data.rows.forEach(b => { const y1 = L.series.priceToCoordinate(b[1]), y2 = L.series.priceToCoordinate(b[0]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(1, Math.abs(y2 - y1) * r - 1); c.fillStyle = b[3] ? 'rgba(217,119,87,0.55)' : 'rgba(200,198,192,0.16)'; c.fillRect(0, top, b[2] / mx * maxW, h); });
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(217,119,87,0.9)'; c.textAlign = 'left'; c.fillText('거래량 프로파일 · 금색 = 최다 거래 가격', 6 * sc.horizontalPixelRatio, sc.bitmapSize.height - 8 * r); }, 'bottom');
  }
  function frameLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width;
      c.setLineDash([6 * hr, 4 * hr]); c.lineWidth = 1.2 * r; c.textAlign = 'right';
      const used = [];
      L.data.forEach(x => { const y = L.series.priceToCoordinate(x.p); if (y == null || y < 0 || y * r > sc.bitmapSize.height) return; c.strokeStyle = 'rgba(155,123,214,0.85)'; c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r - 4 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        const parts = x.label.split(' · '); c.font = font(sc, 10.5, 500); c.fillStyle = 'rgba(196,178,240,1)'; c.fillText(`${parts[0]}${parts.length > 1 ? ' 외 ' + (parts.length - 1) : ''} ${x.p.toLocaleString('en-US', { maximumFractionDigits: PD })}`, W * 0.74, ly); });
      c.setLineDash([]); }, 'bottom');
  }
  function patLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, ts = L.chart.timeScale(), P = L.data;
      const pt = q => [ts.timeToCoordinate(q[0]), L.series.priceToCoordinate(q[1])];
      const u0 = pt(P.upper[0]), u1 = pt(P.upper[1]), l0 = pt(P.lower[0]), l1 = pt(P.lower[1]);
      if ([u0, u1, l0, l1].some(q => q[0] == null || q[1] == null)) return;
      c.fillStyle = 'rgba(155,123,214,0.12)'; c.beginPath(); c.moveTo(u0[0] * hr, u0[1] * r); c.lineTo(u1[0] * hr, u1[1] * r); c.lineTo(l1[0] * hr, l1[1] * r); c.lineTo(l0[0] * hr, l0[1] * r); c.closePath(); c.fill();
      c.strokeStyle = 'rgba(155,123,214,0.95)'; c.lineWidth = 1.8 * r;
      [[u0, u1], [l0, l1]].forEach(([a, b]) => { const ex = b[0] + (b[0] - a[0]) * 0.15, ey = b[1] + (b[1] - a[1]) * 0.15; c.beginPath(); c.moveTo(a[0] * hr, a[1] * r); c.lineTo(b[0] * hr, b[1] * r); c.stroke(); c.setLineDash([4 * hr, 4 * hr]); c.beginPath(); c.moveTo(b[0] * hr, b[1] * r); c.lineTo(ex * hr, ey * r); c.stroke(); c.setLineDash([]); }); }, 'top');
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
  // 차트 EMA 선: 첫 n개 종가의 단순평균에서 시작(그 앞은 빈 값). 마지막 봉은 형성 중 값까지 따라간다(차트 관행).
  const ema = (vals, n) => { const k = 2 / (n + 1); let e = null; return vals.map((v, i) => i < n - 1 ? null : (e = e == null ? vals.slice(0, n).reduce((a, b) => a + b, 0) / n : v * k + e * (1 - k))); };
  // 판정용 EMA = 엔진과 같은 정의(crypto-map trend/indicators.rs compute_warmed_ema): 마감 봉의 마지막 3×기간 종가, 첫 기간 단순평균에서 시작.
  const warmedEma = (closes, n) => { if (closes.length < 3 * n) return null; const w = closes.slice(-3 * n), k = 2 / (n + 1); let e = w.slice(0, n).reduce((a, b) => a + b, 0) / n; for (let i = n; i < w.length; i++) e = k * w[i] + (1 - k) * e; return e; };
  const closedCloses = (s, bars, dur) => { const t = nowOf(s); return bars.filter(r => r[0] + dur <= t).map(r => r[4]); };

  // ── 제안 구조(데스크 계산, 엔진 개선안): 1년 매물대 + 일·주봉 스윙 = 강한 구간, 1H 스윙 + 3일 매물 = 단기 레벨 ──
  const HI = s => S[s].hier;
  const zrole = (z, p) => z.hi < p ? 'sup' : z.lo > p ? 'res' : 'in';
  const zname = (z, p) => `${z.tier === '강' ? '강한 ' : ''}${z.hi < p ? '지지' : z.lo > p ? '저항' : '현재 구간'}`;
  const zwhy = z => [z.vol ? `1년 거래 ${z.vol}%` : null, `반응 ${z.touch}회`, z.piv ? `스윙 ${z.piv}` : null].filter(Boolean).join(' · ');
  function hzLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      L.data.forEach(z => { const y1 = L.series.priceToCoordinate(z.hi), y2 = L.series.priceToCoordinate(z.lo); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(2 * r, Math.abs(y2 - y1) * r), col = RGB[z.role], strong = z.tier === '강';
        c.fillStyle = `rgba(${col},${strong ? 0.17 : 0.09})`; c.fillRect(0, top, W, h);
        const lw = Math.max(1, r * (strong ? 2 : 1)); c.fillStyle = `rgba(${col},${strong ? 0.9 : 0.5})`; c.fillRect(0, top, W, lw); c.fillRect(0, top + h - lw, W, lw);
        const ly = top + 15 * r; if (used.some(u => Math.abs(u - ly) < 28 * r)) return; used.push(ly);  // 이름표 두 줄(이름·근거) 높이만큼 띄운다
        c.font = font(sc, 11.5, 600); c.textAlign = 'left'; c.fillStyle = `rgba(${col},1)`; c.fillText(`${z.name} ${z.lo.toLocaleString('en-US', { maximumFractionDigits: PD })}–${z.hi.toLocaleString('en-US', { maximumFractionDigits: PD })}`, 10 * hr, ly);
        c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.95)'; c.fillText(z.why, 10 * hr, ly + 13 * r); }); }, 'bottom');
  }
  function shortLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      c.setLineDash([5 * hr, 4 * hr]); c.lineWidth = 1.2 * r; c.textAlign = 'right';
      L.data.forEach(q => { const y = L.series.priceToCoordinate(q.p); if (y == null || y < 0 || y * r > sc.bitmapSize.height) return; const col = RGB[q.role]; c.strokeStyle = `rgba(${col},0.85)`; c.beginPath(); c.moveTo(W * 0.35, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r - 4 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        c.font = font(sc, 10.5, 500); c.fillStyle = `rgba(${col},1)`; c.fillText(`단기 ${q.role === 'sup' ? '지지' : '저항'} ${q.p.toLocaleString('en-US', { maximumFractionDigits: PD })} · ${q.label}`, W - 8 * hr, ly); });
      c.setLineDash([]); }, 'top');
  }
  function vpvrLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, V = L.data, mx = Math.max(...V.prof), maxW = W * 0.2;
      V.prof.forEach((v, i) => { const y1 = L.series.priceToCoordinate(V.edges[i + 1]), y2 = L.series.priceToCoordinate(V.edges[i]); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(1, Math.abs(y2 - y1) * r - 0.5), inVA = V.edges[i] >= V.val && V.edges[i + 1] <= V.vah;
        c.fillStyle = inVA ? 'rgba(200,198,192,0.22)' : 'rgba(200,198,192,0.1)'; c.fillRect(0, top, v / mx * maxW, h); });
      const y = L.series.priceToCoordinate(V.poc); if (y != null) { c.strokeStyle = 'rgba(217,119,87,0.9)'; c.lineWidth = 1.5 * r; c.setLineDash([2 * hr, 3 * hr]); c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke(); c.setLineDash([]);
        c.font = font(sc, 10.5, 600); c.fillStyle = 'rgba(217,119,87,1)'; c.textAlign = 'left'; c.fillText(`1년 최다 거래가(POC) ${V.poc.toLocaleString('en-US', { maximumFractionDigits: PD })}`, maxW + 8 * hr, y * r - 5 * r); }  // 프로파일 끝 옆: 왼쪽 강한 구간 이름표와 겹치지 않게
      c.font = font(sc, 10.5); c.fillStyle = 'rgba(176,174,168,0.9)'; c.textAlign = 'left'; c.fillText('VPVR 1년(4시간봉) · 진한 막대 = 거래 70% 구간', 6 * hr, sc.bitmapSize.height - 8 * r); }, 'bottom');
  }
  function refsLayer() {
    return new Layer((c, sc, L) => { const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, used = [];
      c.setLineDash([1.5 * hr, 3 * hr]); c.lineWidth = 1 * r; c.textAlign = 'right';
      L.data.refs.forEach(x => { const y = L.series.priceToCoordinate(x.p); if (y == null || y < 0 || y * r > sc.bitmapSize.height) return; c.strokeStyle = 'rgba(176,174,168,0.7)'; c.beginPath(); c.moveTo(0, y * r); c.lineTo(W, y * r); c.stroke();
        const ly = y * r + 12 * r; if (used.some(u => Math.abs(u - ly) < 13 * r)) return; used.push(ly);
        c.font = font(sc, 10.5); c.fillStyle = 'rgba(200,198,192,1)'; c.fillText(`${x.name} ${x.p.toLocaleString('en-US', { maximumFractionDigits: PD })} · 지금 ${x.p < L.data.p ? '아래(지지 후보)' : '위(저항 후보)'}`, W * 0.62, ly); });
      c.setLineDash([]); }, 'top');
  }

  // ── 글로벌 바 · 메뉴 · 모션 ──
  // ── 글로벌 바: /api/v1/control + readmodel(capital·campaigns·orders·health) ──
  const rmRows = a => (D.rm[a] && D.rm[a].rows) || [];
  const e16 = v => v == null ? null : Number(v) / 1e16;
  const e8n = v => v == null ? null : Number(v) / 1e8;
  const usd = v => v == null ? '—' : (v < 0 ? '−$' : '$') + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // 자본·포지션·대기 주문·체결 = 지금 가동 섀도우 엔진(지지 눌림 ZONE3-SP v1, 데스크 피드 zone3_sp/book·model·commander — scripts/ops/crypto_zone3_sp.py).
  // 옛 시나리오 엔진 축(campaigns·orders·whynot·cardbook)은 2026-10-28 화면에서 뺐다(멈춘 엔진을 현재처럼 보이던 결함).
  const ENG_SYMS = ['BTC'];   // 10-30~ 섀도우 계좌 = BTC 묶음(지지 눌림 롱 · 돌파 롱 · 20일 신저가 숏) — 다른 종목 표식은 엔진 계산만(계좌 밖)
  const engBook = () => (D.eng && D.eng.book) || null;
  const engModel = () => (D.eng && D.eng.model) || null;
  const engInit = () => engBook()?.equity0 ?? null;
  const engClosedEq = () => engBook()?.equity ?? null;
  const engUnreal = () => engBook()?.open_pnl ?? null;
  const capEquity = () => engBook()?.nav ?? null;
  const positions = () => engBook()?.positions || [];
  const openOrders = () => engBook()?.pending || [];
  const engClosed = () => (engBook()?.fills || []).filter(f => f.kind === '청산');
  // 재생 포지션 = 엔진 시작 전에 체결돼 아직 열린 것. 묶음 자리(종목당 3)는 차지하지만 계좌 손익에는 안 센다 — 숨기지 않고 따로 표시.
  const replayOpen = () => engBook()?.replay_open || [];
  const rpTag = '<span class="lev" title="엔진 시작 전 체결 — 계좌 손익에 안 셈">재생</span>';
  const engCurve = () => ({ pts: engBook()?.curve || [], dd: engBook()?.dd_closed_basis ?? 0 });
  const engMissing = () => D.eng && D.eng.error ? '섀도우 엔진 결과 없음 — 엔진이 꺼져 있거나 첫 실행 전' : '섀도우 엔진 결과 읽는 중';
  const engWhy = s => engModel()?.now?.[s]?.reason || null;
  const stTag = st => st ? `<span class="lev">${st}</span>` : '';
  const engFill = f => f.kind === '진입' ? `${f.sym} ${f.strat || ''} ${f.side === '숏' ? '숏' : '롱'} 체결 · ${fp(f.sym, f.px)}`
    : `${f.sym} ${f.strat || ''} ${esc(f.why)} · <span class="${cls(f.r)}">${f.r >= 0 ? '+' : '−'}${Math.abs(f.r).toFixed(2)}R · ${usd(f.pnl)}</span>`;
  const BAD_STATES = ['UNREADABLE', 'DEGRADED', 'Degraded', 'FAILED', 'Failed', 'STALE', 'Stale', 'Unavailable', 'SIZE_ALERT'];
  // 엔진 상태 코드 → 한국어(화면에 snake_case·해시를 띄우지 않는다, R1). 표에 없으면 원문.
  const CODE_KO = { CHECKPOINT: '체크포인트', CHECKPOINT_EXCEEDS_8MIB_ALERT: '크기 경보(8MiB 초과)', SIZE_ALERT: '크기 경보', TRUNCATED: '정리됨', READABLE: '읽기 가능', LAST_ATTEMPT_SUCCEEDED: '최근 게시 성공',
    RETENTION_AUDIT: '보존 감사', OPERATOR_RECEIPT_SCOPE: '운영 조작 영수증', ACTIVATION_RECEIPT_SCOPE: '활성화 영수증', HISTORICAL_APPLICATION_CUT_NOT_IN_CURRENT_CACHE: '과거 적용분(현재 캐시 밖)',
    ORIGINAL_HISTORICAL_APPLICATION_CUT_NOT_IN_CURRENT_CACHE: '원래 과거 적용분(현재 캐시 밖)', Missing: '없음', OrderbookL2: '오더북 L2', Ready: '정상', Clear: '해제' };
  const codeKo = v => v == null ? '' : CODE_KO[v] ?? String(v).replace(/[A-Za-z][A-Za-z0-9_]+/g, w => CODE_KO[w] ?? w);
  const warnings = () => [...(D.liveError ? [D.liveError] : []), ...rmRows('health').filter(r => BAD_STATES.includes(r.state)).map(r => `${codeKo(r.kind)}: ${codeKo(r.reason || r.state)}`), ...rmRows('capability').filter(r => BAD_STATES.includes(r.state)).map(r => `${r.symbol || ''} ${codeKo(r.capability)}: ${codeKo(r.state)}`)];
  let bookLive = false;
  function renderGbar() {
    const c = D.control || {}, eq = capEquity(), w = warnings(), lag = c.decision_age_s;
    const wn = $('#warnN'); if (wn) { wn.hidden = !w.length; wn.textContent = w.length; }
    $('#gbar').innerHTML = `<span class="gi"><span class="dot ${c.runtime_live ? 'live' : 'bad'}"></span>봇 <b>${c.runtime_live ? '응답 있음' : c.bot_desired ? '응답 없음' : '미확인'}</b></span>
      <span class="gi"><span class="dot ${c.autotrade_on ? 'ok' : 'off'}"></span>진입 권한 <b>${c.authority_mode == null ? '미확인' : c.autotrade_on ? '허가 상태' : '차단'}</b></span>
      <span class="gi"><span class="dot ${c.kill_flatten ? 'bad' : 'off'}"></span>전량 청산 킬 <b>${c.authority_mode == null ? '미확인' : c.kill_flatten ? '켜짐' : '꺼짐'}</b></span>
      <span class="gsep"></span><span class="gi"><span class="dot ${lag != null && lag < 120 ? 'ok' : 'warn'}"></span>엔진 결과 <b class="num">${D.liveError ? '조회 실패' : lag == null ? '—' : lag < 120 ? lag + '초 전' : lag < 5400 ? Math.round(lag / 60) + '분 전' : lag < 172800 ? Math.round(lag / 3600) + '시간 전' : Math.round(lag / 86400) + '일 전'}</b></span>
      <span class="gi"><span class="dot ${bookLive ? 'ok' : 'warn'}"></span>오더북 <b id="gBook">${bookLive ? '실시간' : '연결 중'}</b></span>
      <span class="gsep"></span><span class="gi">평가금 <b class="num">${usd(eq)}</b></span><span class="gi">포지션 <b class="num">${positions().length}</b></span><span class="gi">대기 주문 <b class="num">${openOrders().length}</b></span>
      <span class="gsep"></span><button class="gi" data-go="sys" style="border:0;background:transparent;padding:0"><span class="dot ${w.length ? 'warn' : 'ok'}"></span>경고 <b class="num">${w.length}</b></button>`;
  }
  renderGbar();
  const PAGES = [['brief', '브리핑'], ['obs', '관찰'], ['trade', '자동매매'], ['strat', '전략'], ['bt', '백테스트'], ['sys', '시스템'], ['log', '기록']];
  const PAGE_ICON = { brief: 'M5 4h11l3 3v13H5zM8 9h8M8 13h8M8 17h5', obs: 'M7 4v16M17 4v16M5 8h4v7H5zM15 6h4v6h-4z', trade: 'M3 12h4l3-7 4 14 3-7h4', strat: 'M4 6h16M4 12h10M4 18h6M18 15l3 3-3 3',
    bt: 'M4 19h16M6 15l4-5 3 3 5-7', sys: 'M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01', log: 'M12 7v5l3 2M3 12a9 9 0 1 0 3-6.7M3 4v4h4' };
  $('#menu').innerHTML = PAGES.map(([id, l], i) => `<button class="mi" type="button" data-go="${id}" aria-label="${l}"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${PAGE_ICON[id]}"/></svg><span class="tip" aria-hidden="true">${l}<span class="k">${i + 1}</span></span></button>`).join('');
  // 테마 전환: 차트 색은 그릴 때 읽으므로 지금 화면을 다시 그린다
  $('#themeBtn').addEventListener('click', () => { const el = document.documentElement, nx = el.dataset.theme === 'light' ? 'dark' : 'light'; el.dataset.theme = nx;
    try { localStorage.setItem('desk-theme', nx); } catch (e) { /* 저장 실패해도 이번 화면은 바뀜 */ } renderGbar(); renderPage(page); });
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
    mk('text', { x: W - 4, y: 14, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'JetBrains Mono' }, svg).textContent = fmtv(hi);
    mk('text', { x: W - 4, y: H - 20, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'JetBrains Mono' }, svg).textContent = fmtv(lo);
    if (labels) { mk('text', { x: 6, y: H - 4, fill: css('--ink3'), 'font-size': 10.5, 'font-family': 'JetBrains Mono' }, svg).textContent = labels[0]; mk('text', { x: W - 52, y: H - 4, fill: css('--ink3'), 'font-size': 10.5, 'text-anchor': 'end', 'font-family': 'JetBrains Mono' }, svg).textContent = labels[1]; }
  }
  // 차트 재생성: 같은 칸의 이전 차트를 지우고 새로 만든다(1분 갱신에서 차트가 쌓이지 않게)
  function freshChart(el, opts) { if (el.__chart) { el.__chart.remove(); el.__chart = null; } const c = LightweightCharts.createChart(el, opts); el.__chart = c; return c; }
  const nowS = () => Date.now() / 1000;
  // 엔진 포지션 → 표시 값. 방향 = 계좌 side(롱 · 숏), 고정 익절 없음. 가격·손익 = 엔진 마지막 계산(5분 주기) 기준.
  function posView(p) {
    const s = p.sym, cur = p.mark_px ?? last(s), dir = p.side === '숏' ? -1 : 1;
    return { s, side: dir < 0 ? 'short' : 'long', dir, lev: p.lev, entry: p.entry, cur, qty: p.qty, stop: p.stop_now, stop0: p.stop0, notional: p.notional, pnl: p.pnl,
      chg: p.entry && cur != null ? dir * (cur / p.entry - 1) * 100 : null, rNow: p.r, riskMoney: p.risk_money, riskPct: p.risk_pct, margin: p.margin,
      be: !!p.breakeven, opened: p.t_fill * 1e6, strat: p.strat, adds: p.adds || 0, raw: p };
  }
  const sideTag = p => `${p.strat ? stTag(p.strat) + ' ' : ''}<span class="side ${p.side}">${p.side === 'long' ? '롱' : '숏'}</span>${p.lev ? ` <span class="lev">격리 ${p.lev}x</span>` : ''}`;
  const rrCell = c => c.rNow == null ? '<span class="faint">—</span>' : `<div class="rrt num" style="margin:0"><span class="${cls(c.rNow)}">${c.rNow >= 0 ? '+' : '−'}${Math.abs(c.rNow).toFixed(2)}R</span><span>${c.rPlan ? '1:' + c.rPlan.toFixed(1) : ''}</span></div>`;
  function buildBrief() {
    const b7 = change('BTC', 168);
    const fgNow = D.fear_greed[D.fear_greed.length - 1];
    $('#briefVerdict').innerHTML = verdictHtml('BTC', `BTC <em>${fp('BTC', last('BTC'))}</em> · 24시간 ${pct(change('BTC', 24))} · 7일 ${pct(b7)} · 공포·탐욕 ${fgNow[1]}(${FGK[fgNow[2]] || fgNow[2]})`, true);
    const alts = SYMS.slice(1).filter(s => change(s, 168) > b7).length, O = D.opt;
    $('#regime').innerHTML = regimeChips()
      + (O ? `<span class="rg">변동성 <b>${O.flip && last('BTC') > O.flip ? '감마 위 · 눌림' : '감마 아래 · 확대'}</b></span>` : '') + `<span class="rg">알트 강도 <b>${alts}/4 BTC보다 강함</b></span>`;
    $('#symTable tbody').innerHTML = SYMS.map(s => {
      const n = near(s), c24 = change(s, 24), c7 = change(s, 168), live = S[s].live, o7 = oiChange7(s), lo = n.below[0], hi = n.above[0], pos = lo && hi ? (n.p - lo.hi) / (hi.lo - lo.hi) * 100 : null;
      return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="num">${fp(s, n.p)}</td><td><div class="two num"><span class="${cls(c24)}">${pct(c24)}</span><span class="${cls(c7)}" style="font-size:12px">${pct(c7)}</span></div></td><td>${sparkSvg(S[s].h4.slice(-180).map(r => r[4]), c7 >= 0)}</td>
        <td class="ztxt num muted">${S[s].levels.length ? `${lo ? `아래 ${TFT[lo.tf]} ${fp(s, lo.hi)} <span class="down">${pct((lo.hi / n.p - 1) * 100, 1)}</span>` : '아래 없음'}<br>${hi ? `위 ${TFT[hi.tf]} ${fp(s, hi.lo)} <span class="up">${pct((hi.lo / n.p - 1) * 100, 1)}</span>` : '위 없음'}${n.inside.length ? ' · <span class="chip">차단 구간 안</span>' : ''}` : '<span class="faint">지도 없음</span>'}</td>
        <td>${pos == null ? '<span class="faint">—</span>' : `<div class="lvbar"><i style="left:${Math.max(0, Math.min(100, pos))}%"></i></div>`}</td>
        <td class="num muted">$${(vol24(s) / 1e6).toLocaleString('en-US', { maximumFractionDigits: 0 })}M</td>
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
      lab.sort((a, b) => a.y - b.y).forEach((l, i, arr) => { if (i && l.y - arr[i - 1].y < 15) l.y = arr[i - 1].y + 15; mk('text', { x: W - 104, y: l.y + 4, fill: colr[l.x], 'font-size': 12, 'font-family': 'JetBrains Mono', 'font-weight': 600 }, svg).textContent = `${l.x} ${pct(l.v, 1)}`; });
      const h0 = S.BTC.h1; mk('text', { x: 0, y: H - 2, fill: css('--ink3'), 'font-size': 11, 'font-family': 'JetBrains Mono' }, svg).textContent = kday(h0[h0.length - N][0]);
      mk('text', { x: W - 110, y: H - 2, fill: css('--ink3'), 'font-size': 11, 'text-anchor': 'end', 'font-family': 'JetBrains Mono' }, svg).textContent = kday(h0[h0.length - 1][0]);
    })();
    (function btcLiqChart() {
      PD = dg('BTC'); const ch = freshChart($('#btcLiq'), chartOpts(270)), bars = S.BTC.h4.slice(-180), cs = ch.addCandlestickSeries(candleOpts()); cs.setData(toC(bars));
      const lo = Math.min(...bars.map(r => r[3])), hi = Math.max(...bars.map(r => r[2]));
      const lq = liqLayer(); lq.data = liqBins('BTC', lo, hi, 60); cs.attachPrimitive(lq); ch.timeScale().fitContent();
    })();
    (function quad() {
      const svg = $('#quad'), W = 360, H = 240, cx = W / 2, cy = H / 2 - 8; svg.innerHTML = '';
      mk('line', { x1: 20, x2: W - 10, y1: cy, y2: cy, stroke: css('--line2') }, svg); mk('line', { x1: cx, x2: cx, y1: 10, y2: H - 34, stroke: css('--line2') }, svg);
      const lab = (x, y, t, a) => { mk('text', { x, y, fill: css('--ink3'), 'font-size': 11, 'text-anchor': a || 'start', 'font-family': 'Noto Sans KR' }, svg).textContent = t; };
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
        mk('text', { x: c[0], y: c[1] + 11, fill: css('--ink'), 'font-size': 12, 'font-weight': 600, 'font-family': 'JetBrains Mono' }, g).textContent = label; });
      const b = pts.find(p => p.s === 'BTC');
      $('#quadNote').textContent = b ? `BTC 가격 ${pct(b.dp)}, 미결제약정 ${pct(b.doi)} — ${b.dp >= 0 ? (b.doi >= 0 ? '신규 레버리지 롱 유입' : '숏 커버링 성격') : (b.doi >= 0 ? '신규 숏 유입' : '롱 청산 성격')}. 점 옆 숫자 = OI 7일 변화.` : '';
    })();
    const fg = D.fear_greed, fgl = fg[fg.length - 1];
    $('#fgMeta').innerHTML = `<b class="num" style="color:var(--ink);font-size:14px">${fgl[1]}</b> ${FGK[fgl[2]] || fgl[2]} · ${fgl[0].slice(5)}`;
    lineSvg($('#fgChart'), fg.map(r => [r[0], r[1]]), 300, 120, css('--accent'), v => v.toFixed(0), [fg[0][0].slice(5), fgl[0].slice(5)]);
    const scs = D.stablecoin, scl = scs[scs.length - 1], sc30 = scs[Math.max(0, scs.length - 31)];
    $('#scMeta').innerHTML = `<b class="num" style="color:var(--ink);font-size:14px">$${scl[1].toFixed(0)}B</b> 30일 <span class="${cls(scl[1] - sc30[1])}">${pct((scl[1] / sc30[1] - 1) * 100)}</span>`;
    lineSvg($('#scChart'), scs, 300, 120, css('--ok'), v => '$' + v.toFixed(0) + 'B', [scs[0][0].slice(5), scl[0].slice(5)]);
    briefOpt(); briefAlt(); if (typeof PANEL !== 'undefined') PANEL.briefNews();
    // 자산: 섀도우 엔진 계좌(시작 $10,000 + 청산 손익 + 열린 거래 평가). 곡선 = 엔진 시작 0 % → 청산마다 → 지금(평가 포함).
    const eq = capEquity(), ce = engClosedEq(), un = engUnreal(), bk = engBook(), init = engInit();
    $('#eqChips').innerHTML = `<span class="rg">평가금 <b class="num">${usd(eq)}</b></span><span class="rg">실현 손익 <b class="num ${ce == null ? 'faint' : cls(ce - init)}">${usd(ce == null ? null : ce - init)}</b></span><span class="rg">미실현 <b class="num ${un == null ? 'faint' : cls(un)}">${usd(un)}</b></span><span class="rg">BTC 30일 <b class="num ${cls(change('BTC', 720))}">${pct(change('BTC', 720))}</b></span>`;
    { const c = freshChart($('#eqMini'), withFmt(190, v => v.toFixed(1) + '%')), h = S.BTC.h1.slice(-720), t0 = h[0][0], tn = h[h.length - 1][0];
      c.addLineSeries({ color: '#c4c2bc', lineWidth: 1.5, title: 'BTC 보유', priceLineVisible: false }).setData(h.map(r => ({ time: r[0], value: (r[4] / h[0][4] - 1) * 100 })));
      if (eq != null && bk && bk.started_at != null && init) {
        const pc = v => (v / init - 1) * 100, all = engCurve().pts;
        const before = all.filter(p => p[0] <= t0).pop(), pts = [...(before ? [[t0, before[1]]] : []), ...all.filter(p => p[0] > t0 && p[0] < tn), [tn, eq]];
        const seen = new Map(); pts.forEach(([t, v]) => seen.set(t, v));
        c.addLineSeries({ color: css('--accent'), lineWidth: 2, title: '평가금', priceLineVisible: false }).setData([...seen].sort((a, b) => a[0] - b[0]).map(([time, v]) => ({ time, value: pc(v) })));
      }
      c.timeScale().fitContent(); }
    const ps = positions().map(posView), wait = openOrders().length;
    const rpo = replayOpen(), rpRows = rpo.map(r => `<tr class="click" data-sym="${r.sym}"><td><b>${r.sym}</b> ${stTag(r.strat)} <span class="side ${r.side === '숏' ? 'short' : 'long'}">${r.side === '숏' ? '숏' : '롱'}</span> ${rpTag}</td><td class="num muted">${fp(r.sym, r.entry)} → ${fp(r.sym, r.mark_px)}</td><td class="num faint">계좌 밖</td><td>${rrCell({ rNow: r.r })}</td></tr>`).join('');
    $('#posMini tbody').innerHTML = ps.length || rpo.length ? ps.map(p => `<tr class="click" data-sym="${p.s}"><td><b>${p.s}</b> ${sideTag(p)}</td><td class="num muted">${fp(p.s, p.entry)} → ${fp(p.s, p.cur)}</td><td class="num ${p.pnl == null ? 'faint' : cls(p.pnl)}">${usd(p.pnl)}</td><td>${rrCell(p)}</td></tr>`).join('') + rpRows
      : `<tr><td colspan="4" class="faint">${bk ? `열린 포지션 없음 — 대기 주문 ${wait}건${wait ? '' : engWhy('BTC') ? ` · 지지 눌림 BTC ${esc(engWhy('BTC'))}` : ''}` : engMissing()}</td></tr>`;
    // 최근 사건: 엔진 시작 뒤 체결·청산 · 걸려 있는 지정가 매수
    const ev = [...(bk ? bk.fills : []).map(f => [f.t * 1e6, engFill(f)]),
      ...openOrders().map(o => [o.t_arm * 1e6, `${o.sym} ${o.strat} 대기 · ${fp(o.sym, o.px)} ${o.cancel_side === '아래' ? '넘으면' : '닿으면'} ${o.side === '숏' ? '매도' : '매수'}`])].sort((a, b) => b[0] - a[0]).slice(0, 5);
    $('#fillsMini').innerHTML = ev.length ? ev.map(([t, x]) => `<div><span>${x}</span><span class="num faint">${kst(t / 1e6)}</span></div>`).join('') : `<p class="faint" style="font-size:13px">${bk ? `엔진 시작(${kst(bk.started_at)}) 뒤 체결·주문 없음` : engMissing()}</p>`;
  }
  // ── 서랍 ──
  function openDrawer(s) {
    const n = near(s), live = S[s].live;
    $('#drawer').innerHTML = `<div class="pn-h"><h2 style="font-size:18px">${s} <span class="num" style="font-weight:500">${fp(s, n.p)}</span></h2><button class="btn" id="dClose">닫기</button></div>
      <div class="chips"><span class="chip">24h <b class="num ${cls(change(s, 24))}">${pct(change(s, 24))}</b></span><span class="chip">7일 <b class="num ${cls(change(s, 168))}">${pct(change(s, 168))}</b></span><span class="chip">펀딩 <b class="num">${live.funding_pct == null ? '—' : live.funding_pct.toFixed(4) + '%'}</b></span><span class="chip">롱숏 <b class="num">${live.lsr == null ? '—' : live.lsr.toFixed(2)}</b></span></div>
      <div style="height:220px" id="dChart"></div>
      <dl class="kv num"><dt>미결제약정</dt><dd>${live.oi == null ? '—' : live.oi.toLocaleString('en-US', { maximumFractionDigits: 0 })}</dd><dt>OI 7일</dt><dd>${pct(oiChange7(s), 1)}</dd></dl>
      <button class="btn pri" data-open-obs="${s}">관찰에서 열기</button>`;
    $('#drawer').classList.add('open'); $('#scrim').classList.add('open');
    PD = dg(s); const c = LightweightCharts.createChart($('#dChart'), chartOpts(220)), cs = c.addCandlestickSeries(candleOpts()), bars = S[s].h1.slice(-24 * 10); cs.setData(toC(bars));
    c.timeScale().fitContent();
  }
  const closeDrawer = () => { $('#drawer').classList.remove('open'); $('#scrim').classList.remove('open'); };
  document.addEventListener('click', e => {
    const r = e.target.closest('tr[data-sym]'); if (r) openDrawer(r.dataset.sym);
    if (e.target.closest('#dClose') || e.target === $('#scrim')) closeDrawer();
    const o = e.target.closest('[data-open-obs]'); if (o) { closeDrawer(); obsSym = o.dataset.openObs; go('obs'); }
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeDrawer(); });

  // ── 관찰 ──
  let obsSym = 'BTC', tf = 'h4', mainChart = null, keepRange = null, paneWatch = null, paneStretch = null; const autoSel = {};
  // 기본으로 켜는 것 = 엔진이 실제로 쓰는 것(지도 구간·카드·발화·체결)과 엔진 청산 지도. 데스크 자체 계산(제안 구간·단기 레벨·VPVR·기준선·패턴)은 꺼 둔다.
  // 이동평균 설정(트레이딩뷰식): 종류·기간·색·두께·보이기. 브라우저에 기억한다(뷰어별 편의 설정 — 봇과 무관).
  const MA_KEY = 'desk.ma.v2';
  const MA_DEFAULT = [{ type: 'SMA', n: 21, color: '#d97757', w: 1, on: true }, { type: 'SMA', n: 60, color: '#9b7bd6', w: 1, on: true }, { type: 'SMA', n: 120, color: '#6e8bb3', w: 1.5, on: true },
    { type: 'SMA', n: 200, color: '#c8c6c0', w: 1.5, on: false }, { type: 'SMA', n: 7, color: '#f2c14e', w: 1, on: false },
    { type: 'EMA', n: 20, color: '#e9a24a', w: 1, on: false, note: '엔진 추세 판단 기준' }, { type: 'EMA', n: 50, color: '#8a8780', w: 1, on: false, note: '엔진 추세 판단 기준' }];
  const MA_PALETTE = ['#f2c14e', '#e9a24a', '#d97757', '#c4687a', '#9b7bd6', '#6e8bb3', '#4fb3a6', '#c8c6c0', '#8a8780'];
  let MA_CFG = (() => { try {
    const v2 = JSON.parse(localStorage.getItem(MA_KEY) || 'null'); if (Array.isArray(v2) && v2.length) return v2;
    const v1 = JSON.parse(localStorage.getItem('desk.ma.v1') || 'null');  // 이전 설정은 유지하고 엔진 기준 EMA 20·50만 덧붙인다
    if (Array.isArray(v1) && v1.length) return [...v1, ...MA_DEFAULT.filter(d => d.type === 'EMA' && !v1.some(x => x.type === 'EMA' && x.n === d.n)).map(x => ({ ...x }))];
  } catch (e) { /* 저장값 읽기 실패 — 기본값 */ } return null; })() || MA_DEFAULT.map(x => ({ ...x }));
  const saveMa = () => { try { localStorage.setItem(MA_KEY, JSON.stringify(MA_CFG)); } catch (e) { /* 저장 불가 — 이번 화면에서만 */ } };
  const maName = m => `${m.type === 'EMA' ? 'EMA' : '이평'} ${m.n}`;
  const MTF_KEY = 'desk.mtf.v3';
  // [키, 이름, 봉 초, 스윙 좌우 k, 바탕 진하기]
  const MTF_TF = [['d1', '일봉', 86400, 3, 0.15], ['h4', '4시간', 14400, 3, 0.12], ['h1', '1시간', 3600, 3, 0.09], ['m15', '15분', 900, 4, 0.07]];
  const mtfPref = (() => { try { return JSON.parse(localStorage.getItem(MTF_KEY) || 'null'); } catch (e) { return null; } })() || { tfs: { m15: true, h1: true, h4: true, d1: true }, n: 2, labels: true };
  const saveMtf = () => { try { localStorage.setItem(MTF_KEY, JSON.stringify(mtfPref)); } catch (e) { /* 저장 불가 */ } };
  const OV = [['liq', '청산 군집', '', 'var(--up)', true],
    ['ema', 'EMA 20·50', '엔진 추세 판단 기준', '#d97757', false], ['vwap', 'VWAP(일)', '', '#9b7bd6', false], ['bb', '볼린저 20·2', '', '#6e8bb3', false],
    ['strong', '데스크 제안 구간', '엔진 미사용', '#8c8a84', false], ['short', '데스크 단기 레벨', '엔진 미사용 · 1시간 이하 봉', '#8c8a84', false],
    ['vpvr', 'VPVR 1년', '데스크 계산', '#c8c6c0', false], ['refs', '지난주·지난달 고저', '돌파 추종 자리(10-22 연구)', '#b0aea8', false], ['pat', '피벗 추세선 패턴', '시안 계산 · 검증 전', 'var(--vio)', false]];
  const ovOn = Object.fromEntries(OV.map(o => [o[0], o[4]]));
  const OV_DESK = ['strong', 'short', 'vpvr', 'refs'];
  const OV_SIGPANEL = ['pat'];  // 신호 패널에서 켜고 끈다(시안 패턴)
  const ovBtn = ([k, l, n, c]) => `<button class="ov" type="button" data-ov="${k}" aria-pressed="${ovOn[k]}" style="--c:${c}"><i style="background:${c}"></i><span class="lb">${l}${n ? `<small>${n}</small>` : ''}</span><span class="sw" aria-hidden="true"></span></button>`;
  // 지표 패널 = 트레이딩뷰식 한 줄 목록(이름 · 눈 · 톱니바퀴). 세부 선택은 설정 창 안에서만(정민님 10-22 "다 펼쳐놓지 말고").
  const EYE = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const GEAR = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>';
  const IND = [
    { k: 'g_mtf', name: '지지·저항', sub: '15분·1시간·4시간·일봉 · 지금 봉으로 계산', cfg: 'mtf', on: true },
    { k: 'g_ma', name: '이동평균', sub: '단순·지수 · 기간·색·두께는 설정', cfg: 'ma', on: true },
    { k: 'terdien', name: '섀도우 엔진', sub: '돌파 + 지지 눌림 · 상자·지지 구간 · 추적 손절선', cfg: 'terdien' },
    { k: 'vwap', name: 'VWAP(일)' }, { k: 'bb', name: '볼린저 20·2' },
    { k: 'liq', name: '청산 군집' },
    { k: 'g_desk', name: '데스크 참고 레벨', sub: '봇 미사용', members: ['strong', 'short', 'vpvr', 'refs'], on: false }];
  IND.forEach(g => { if (g.k.startsWith('g_')) ovOn[g.k] = g.on; });
  // TERDIEN 지표 설정(브라우저 기억): 하단 점수 칸 · 차트 표식 · 표시 등급 · 실제 잡는 매매만
  const TER_KEY = 'desk.terdien.v3';  // V3(10-26): 기본 = 열린 거래 + 최근 끝난 10개(경로까지 보이게)
  const terPref = (() => { try { return JSON.parse(localStorage.getItem(TER_KEY) || 'null'); } catch (e) { return null; } })() || { on: true, line: false, marks: true, grade: '중', taken: true };
  terPref.line = false;  // V2 = 신호 엔진 — 연속 점수 칸 없음(실시간 판단 점수는 신호마다)
  if (!terPref.rr) terPref.rr = 'recent';
  const saveTer = () => { try { localStorage.setItem(TER_KEY, JSON.stringify(terPref)); } catch (e) { /* 저장 불가 — 이번 화면에서만 */ } };
  ovOn.terdien = terPref.on !== false;
  const GRP_OF = {}; IND.forEach(g => (g.members || []).forEach(m => { GRP_OF[m] = g.k; }));
  const eff = k => GRP_OF[k] ? ovOn[GRP_OF[k]] && ovOn[k] : ovOn[k];
  const NO_DATA = {};
  const eyeRow = (k, name, sub, cfg) => `<div class="irow"><span class="nm">${name}${sub ? `<small>${sub}</small>` : ''}</span>`
    + `<button class="iconbtn eye" type="button" data-eye="${k}" aria-pressed="${!!ovOn[k]}" aria-label="${name} 보이기" title="보이기">${EYE}</button>`
    + (cfg ? `<button class="iconbtn" type="button" data-gcfg="${cfg}" aria-label="${name} 설정" title="설정">${GEAR}</button>` : '<span class="iconbtn" aria-hidden="true"></span>') + `</div>`;
  function renderOvs() {
    $('#ovs').innerHTML = IND.map(g => eyeRow(g.k, g.name, g.sub, g.members ? g.k : g.cfg)).join('')
      + `<p class="cap" style="margin-top:10px">섀도우 엔진·검증 신호·시안 패턴은 신호 패널에서도 켜고 끕니다.</p>`;
  }
  renderOvs();
  // 그룹 설정 창: 구성 항목 켜고 끄기(바로 적용). 데이터가 없는 항목은 이유와 함께 비활성.
  function grpDialog(gk) {
    const g = IND.find(x => x.k === gk); if (!g) return;
    const row = m => { const o = OV.find(x => x[0] === m), nd = NO_DATA[m];
      return `<label class="sigrow"><input type="checkbox" data-gm="${m}" ${ovOn[m] && !nd ? 'checked' : ''} ${nd ? 'disabled' : ''}><span class="nm"><i class="dot" style="background:${o[3]}"></i> ${o[1]}</span><span class="sst">${nd || o[2] || ''}</span></label>`; };
    openDlg(`<div class="pn-h"><h2>${g.name} 설정</h2><button class="btn" data-close="1">닫기</button></div>${g.members.map(row).join('')}`);
  }
  const renderOvLeg = () => { $('#ovLeg').innerHTML = (ovOn.g_mtf ? `<span><i style="--c:#ff5a6a"></i>지지·저항 ${MTF_TF.filter(([k]) => mtfPref.tfs[k]).map(x => x[1]).join('·')}</span>` : '') + OV.filter(o => eff(o[0]) && !NO_DATA[o[0]]).map(([, l, , c]) => `<span><i style="--c:${c}"></i>${l}</span>`).join('')
    + (ovOn.g_ma ? MA_CFG.filter(m => m.on).map(m => `<span><i style="--c:${m.color}"></i>${maName(m)}</span>`).join('') : '')
    + (ovOn.terdien ? `<span><i style="--c:var(--accent)"></i>섀도우 엔진</span>` : ''); };
  renderOvLeg();
  const H = {};
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-ov]'); if (b) { const k = b.dataset.ov; ovOn[k] = !ovOn[k]; $$(`[data-ov="${k}"]`).forEach(x => x.setAttribute('aria-pressed', String(ovOn[k]))); applyOv(); return; }
    const ey = e.target.closest('[data-eye]'); if (ey) { const k = ey.dataset.eye; ovOn[k] = !ovOn[k]; $$(`[data-eye="${k}"]`).forEach(x => x.setAttribute('aria-pressed', String(ovOn[k])));
      if (k === 'terdien') { terPref.on = ovOn.terdien; saveTer(); rebuildObs(); return; }  // 하단 칸이 생기고 없어지므로 다시 그린다
      applyOv(); return; }
    const gc = e.target.closest('[data-gcfg]'); if (gc) { const k = gc.dataset.gcfg; if (k === 'ma') maDialog(); else if (k === 'mtf') mtfDialog(); else if (k === 'terdien') terDialog(); else grpDialog(k); return; }
    if (e.target.closest('[data-ma-cfg]')) { maDialog(); return; }
    if (e.target.closest('[data-ma-add]')) { readMaDialog(); MA_CFG.push({ type: 'SMA', n: 50, color: MA_PALETTE[MA_CFG.length % MA_PALETTE.length], w: 1, on: true }); maDialog(); return; }
    const q = e.target.closest('[data-ma-quick]'); if (q) { readMaDialog(); const [t, n] = q.dataset.maQuick.split(':'); MA_CFG.push({ type: t, n: +n, color: MA_PALETTE[MA_CFG.length % MA_PALETTE.length], w: 1, on: true }); maDialog(); return; }
    const del = e.target.closest('[data-ma-del]'); if (del) { readMaDialog(); MA_CFG.splice(+del.dataset.maDel, 1); maDialog(); return; }
    if (e.target.closest('[data-ma-reset]')) { MA_CFG = MA_DEFAULT.map(x => ({ ...x })); maDialog(); return; }
    if (e.target.closest('[data-ma-apply]')) { readMaDialog(); saveMa(); dlg().close(); if (page === 'obs') { keepRange = mainChart ? mainChart.timeScale().getVisibleLogicalRange() : null; buildObs(obsSym); } }
  });
  document.addEventListener('change', e => { const m = e.target.closest('[data-gm]'); if (!m) return; ovOn[m.dataset.gm] = m.checked; applyOv(); });
  // ── 시간대별 지지·저항(데스크 계산, 2026-10-22 정민님 "15분 지지·저항도 봐야 단타 손절·익절 판단, 상위 TF 화면에서도 남아 있어야").
  //    엔진 지도는 15분 구간을 내보내지 않고(실측 M15 VIEW 0) 상주가 꺼지면 판단이 멈춘다. 그래서 데스크가 지금 봉으로 계산한다(봇 미사용).
  //    정의: 그 시간대 확정 스윙 고저(좌우 k봉) → 0.35·ATR 안 군집 → 현재가 위·아래 가장 가까운 N개(2회 이상 닿은 군집 우선).
  //    그리기: 띠 대신 선. 군집이 처음 생긴 봉부터 오른쪽 끝까지, 시간대마다 굵기·선 모양, 오른쪽 이름표. 어느 시간대 차트에서든 켜 둔 시간대를 다 그린다.
  // 고르는 법(10-22 정민님 "진짜 밀린 곳·진짜 반등한 곳", sr_reaction.py 검증):
  //  저항 = 스윙 고점(좌우 k봉) 뒤 10봉 안에 1.5 ATR 이상 밀렸고, 그 뒤 종가로 한 번도 안 넘은 고점. 지지 = 거울(반등·안 깨짐).
  //  강도 = 밀림(반등) 크기 ATR. 같은 시간대 1.2 ATR 간격(강한 것 우선) → 현재가 위·아래 가까운 n개.
  //  연구: 이런 자리는 다시 오면 우연보다 잘 뚫리고(4H 저항 −2~−6%p), 종가 돌파 뒤 롱은 20봉 돌파보다 좋다(4H 3ATR+ +0.22/+0.22/+0.77R).
  function mtfZones(bars, k, p, n) {
    if (!bars || bars.length < 60) return [];
    const N = bars.length, A = [], zs = [];
    let a0 = null; for (let i = 1; i < N; i++) { const tr = Math.max(bars[i][2] - bars[i][3], Math.abs(bars[i][2] - bars[i - 1][4]), Math.abs(bars[i][3] - bars[i - 1][4])); a0 = a0 == null ? tr : (a0 * 13 + tr) / 14; A[i] = a0; }
    const aNow = A[N - 1]; if (!(aNow > 0)) return [];
    for (let i = k; i < N - k; i++) { const a = A[i]; if (!(a > 0)) continue;
      let hi = true, lo = true; for (let j = i - k; j <= i + k; j++) { if (bars[j][2] > bars[i][2]) hi = false; if (bars[j][3] < bars[i][3]) lo = false; }
      for (const res of [hi ? true : null, lo ? false : null]) { if (res == null) continue;
        const px = res ? bars[i][2] : bars[i][3]; let react = 0, done = -1;
        for (let j = i + 1; j < Math.min(N, i + 11); j++) { const m = (res ? px - bars[j][3] : bars[j][2] - px) / a; if (m > react) react = m; if (done < 0 && m >= 1.5) done = j; }
        if (done < 0) continue;
        let broken = false; for (let j = done + 1; j < N; j++) if (res ? bars[j][4] > px : bars[j][4] < px) { broken = true; break; }
        if (broken) continue;
        zs.push({ px, react, t0: bars[i][0], res }); } }
    const keep = [];
    zs.sort((x, y) => y.react - x.react).forEach(z => { if (keep.every(q => Math.abs(q.px - z.px) >= 1.2 * aNow)) keep.push(z); });
    const half = 0.15 * aNow, mk = (z, role) => ({ lo: z.px - half, hi: z.px + half, mid: z.px, n: z.react >= 3 ? 3 : 2, react: z.react, t0: z.t0, role, atr: aNow });
    const above = keep.filter(z => z.res && z.px > p).sort((x, y) => x.px - y.px).slice(0, n).map(z => mk(z, 'res'));
    const below = keep.filter(z => !z.res && z.px < p).sort((x, y) => y.px - x.px).slice(0, n).map(z => mk(z, 'sup'));
    return [...above, ...below];
  }
  function mtfLayer() {
    return new Layer((c, sc, L) => { const d = L.data; if (!d) return; const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width - 34 * hr, ts = L.chart.timeScale(), used = [];
      d.sets.forEach(({ name, fill, zs }) => zs.forEach(z => { const y1 = L.series.priceToCoordinate(z.hi), y2 = L.series.priceToCoordinate(z.lo); if (y1 == null || y2 == null) return;
        const top = Math.min(y1, y2) * r, h = Math.max(2 * r, Math.abs(y2 - y1) * r);
        let x0 = 0; const b = d.snap(z.t0); if (b != null) { const xx = ts.timeToCoordinate(b); if (xx != null) x0 = Math.max(0, xx * hr); }
        const col = RGB[z.role], strong = z.n >= 2;
        c.fillStyle = `rgba(${col},${fill * (strong ? 1.25 : 0.8)})`; c.fillRect(x0, top, W - x0, h);
        c.fillStyle = `rgba(${col},${strong ? 0.75 : 0.45})`; c.fillRect(x0, top, W - x0, Math.max(1, r)); c.fillRect(x0, top + h - Math.max(1, r), W - x0, Math.max(1, r));
        const ly = top + h / 2 + 4 * r;
        if (d.labels && !used.some(u => Math.abs(u - ly) < 13 * r)) { used.push(ly); c.font = font(sc, 10.5, 600); c.textAlign = 'right'; c.fillStyle = `rgba(${col},0.95)`;
          c.fillText(`${name} ${z.role === 'res' ? '저항' : '지지'} ${z.mid.toLocaleString('en-US', { maximumFractionDigits: PD })} · ${z.react.toFixed(1)}ATR ${z.role === 'res' ? '밀림' : '반등'}`, W - 6 * hr, ly); } })); }, 'bottom');
  }
  function mtfDialog() {
    openDlg(`<div class="pn-h"><h2>지지·저항 설정 · 시간대별</h2><button class="btn" data-close="1">닫기</button></div>
      ${MTF_TF.map(([k, name]) => `<label class="sigrow"><input type="checkbox" data-mtf-tf="${k}" ${mtfPref.tfs[k] ? 'checked' : ''}><span class="nm">${name} 지지·저항</span><span class="sst">${k === 'm15' ? '단타 손절·익절 참고 · 가장 옅게' : k === 'd1' ? '가장 진하게 · 우선' : ''}</span></label>`).join('')}
      <label class="sigrow"><input type="checkbox" data-mtf-labels="1" ${mtfPref.labels ? 'checked' : ''}><span class="nm">이름표</span><span class="sst">오른쪽에 시간대·역할·가격·닿은 횟수</span></label>
      <div class="sigrow" style="cursor:default"><span></span><span class="nm">현재가 위·아래 각 <select data-mtf-n="1">${[1, 2, 3, 4, 5].map(v => `<option value="${v}" ${mtfPref.n === v ? 'selected' : ''}>${v}</option>`).join('')}</select>개</span></div>
      <p class="cap">저항 = 실제로 1.5 ATR 이상 밀렸고 아직 종가로 안 뚫린 고점 · 지지 = 실제로 1.5 ATR 이상 반등했고 아직 안 깨진 저점. 진할수록 크게 밀림(반등). 상위 시간대 우선, 지금 보는 봉 0.8 ATR 간격.<br>연구(10-22): 이 자리는 반등 자리가 아니라 돌파 추종 자리입니다 — 다시 오면 우연보다 잘 뚫리고, 저항을 종가로 넘은 뒤 롱은 20봉 돌파보다 성적이 좋았습니다(4시간 3ATR 이상 밀린 저항 +0.22/+0.22/+0.77R). 데스크 계산이며 봇은 아직 쓰지 않습니다.</p>`);
  }
  document.addEventListener('change', e => {
    const t = e.target.closest('[data-mtf-tf]'); if (t) { mtfPref.tfs[t.dataset.mtfTf] = t.checked; saveMtf(); buildMtf(); return; }
    if (e.target.closest('[data-mtf-labels]')) { mtfPref.labels = e.target.checked; saveMtf(); buildMtf(); return; }
    if (e.target.closest('[data-mtf-n]')) { mtfPref.n = +e.target.value; saveMtf(); buildMtf(); }
  });
  function buildMtf() {
    const ctx = H.sigCtx; if (!ctx || !H.mtf) return; const s = ctx.s, p = last(s);
    const src = { m15: S[s].m15, h1: S[s].h1, h4: S[s].h4, d1: S[s].d1long }, taken = [], sets = [];
    // 간격 기준 = 지금 보는 차트의 ATR(시간대가 섞여도 화면에서 붙어 보이지 않게). 상위 시간대가 먼저 자리를 차지한다.
    const gap = 0.8 * (atr(ctx.bars.slice(-200), 14) || 0); let inside = 0;
    MTF_TF.forEach(([k, name, , kk, fill]) => {
      if (!mtfPref.tfs[k]) return;
      const out = [];
      mtfZones(src[k], kk, p, mtfPref.n + 2).forEach(z => {
        const room = z.role === 'in' ? inside < 1 : out.filter(q => q.role === z.role).length < mtfPref.n;  // 개수 = 시간대별, 간격 = 화면 공통
        if (room && taken.every(q => z.hi + gap < q.lo || z.lo - gap > q.hi)) { out.push(z); taken.push(z); if (z.role === 'in') inside++; } });
      sets.push({ name, fill, zs: out }); });
    H.mtf.data = { snap: barSnap(ctx.bars, ctx.dur), labels: mtfPref.labels, sets };
    H.mtf.set(ovOn.g_mtf);
  }
  // 설정 창: 줄마다 보이기 · 종류(단순/지수) · 기간 · 색 · 두께 · 삭제. [적용]을 눌러야 차트가 바뀐다.
  function maDialog() {
    const has = (t, n) => MA_CFG.some(m => m.type === t && m.n === n);
    const quick = t => [7, 9, 12, 14, 20, 21, 26, 30, 50, 55, 60, 100, 120, 200, 300].map(n => `<button class="btn ghost" type="button" data-ma-quick="${t}:${n}" ${has(t, n) ? 'disabled' : ''}>${n}</button>`).join('');
    openDlg(`<div class="pn-h"><h2>이동평균 설정 · 단순(SMA)·지수(EMA)</h2><button class="btn" data-close="1">닫기</button></div>
      <p class="faint" style="font-size:12.5px;margin:0 0 10px">지금 보는 봉 기준입니다. 4시간봉 화면의 60 = 4시간봉 60개, 일봉 화면의 60 = 60일. 엔진 추세 판단은 EMA 20·50을 씁니다.</p>
      <div style="display:grid;grid-template-columns:auto 1fr;gap:4px 8px;align-items:center;margin-bottom:10px;font-size:12.5px"><span class="faint">단순 빠른 추가</span><div style="display:flex;flex-wrap:wrap;gap:2px">${quick('SMA')}</div><span class="faint">지수 빠른 추가</span><div style="display:flex;flex-wrap:wrap;gap:2px">${quick('EMA')}</div></div>
      <table class="t" id="maTbl"><thead><tr><th class="l">보이기</th><th class="l">종류</th><th>기간</th><th>색</th><th>두께</th><th></th></tr></thead><tbody>${MA_CFG.map((m, i) => `<tr data-ma-row="${i}">
        <td class="l"><input type="checkbox" data-f="on" ${m.on ? 'checked' : ''} aria-label="보이기"></td>
        <td class="l"><select data-f="type" aria-label="종류"><option value="SMA" ${m.type !== 'EMA' ? 'selected' : ''}>단순(SMA)</option><option value="EMA" ${m.type === 'EMA' ? 'selected' : ''}>지수(EMA)</option></select></td>
        <td><input type="number" data-f="n" min="2" max="500" value="${m.n}" style="width:72px" aria-label="기간"></td>
        <td><input type="color" data-f="color" value="${m.color}" aria-label="색"></td>
        <td><select data-f="w" aria-label="두께">${[1, 1.5, 2, 3].map(w => `<option value="${w}" ${+m.w === w ? 'selected' : ''}>${w}</option>`).join('')}</select></td>
        <td><button class="btn" type="button" data-ma-del="${i}">삭제</button>${m.note ? `<div class="faint" style="font-size:11px;margin-top:2px">${m.note}</div>` : ''}</td></tr>`).join('')}</tbody></table>
      <div style="display:flex;gap:8px;margin-top:12px"><button class="btn" type="button" data-ma-add="1">+ 이동평균 추가</button><button class="btn" type="button" data-ma-reset="1">기본값</button><span style="flex:1"></span><button class="btn pri" type="button" data-ma-apply="1">적용</button></div>`);
  }
  function readMaDialog() {
    $$('#maTbl [data-ma-row]').forEach(tr => { const m = MA_CFG[+tr.dataset.maRow]; if (!m) return; const f = k => tr.querySelector(`[data-f="${k}"]`);
      m.on = f('on').checked; m.type = f('type').value; m.n = Math.max(2, Math.min(500, Math.round(+f('n').value || m.n))); m.color = f('color').value; m.w = +f('w').value; });
  }
  function applyOv() {
    ['strong', 'short', 'vpvr', 'liq', 'refs', 'pat'].forEach(k => { if (H[k]) H[k].set(eff(k) && (k !== 'short' || ['m1', 'm15', 'h1'].includes(tf))); });
    if (H.mtf) H.mtf.set(ovOn.g_mtf);
    if (H.terRR) H.terRR.set(ovOn.terdien && (terPref.rr || 'live') !== 'off' && !!H.terRR.data);
    if (H.cs) H.cs.setMarkers([...(H.sigMarks || []), ...(ovOn.terdien ? H.terMarks || [] : [])].sort((a, b) => a.time - b.time));
    ['ema', 'vwap', 'bb'].forEach(k => (H[k] || []).forEach(s => s.applyOptions({ visible: ovOn[k] })));
    (H.ma || []).forEach((sr, i) => sr && MA_CFG[i] && sr.applyOptions({ visible: ovOn.g_ma && MA_CFG[i].on }));
    $('#patLabel').hidden = !ovOn.pat || !H.patName;
    renderOvLeg();
  }
  const TOOLS = [['trend', '추세', 'M3 17l6-6 4 4 8-8M14 7h7v7'], ['book', '호가', 'M4 6h10M4 10h14M4 14h8M4 18h12'], ['ind', '지표', 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5'],
    ['sig', '신호', 'M5 21V4h12l-2.5 4 2.5 4H5'], ['liq', '청산', 'M12 3c3 4 6 7 6 11a6 6 0 0 1-12 0c0-4 3-7 6-11z'], ['opt', '옵션', 'M4 20V10M10 20V4M16 20v-8M22 20H2'], ['der', '파생', 'M4 20V14M9 20V9M14 20v-4M19 20V5'], ['news', '뉴스', 'M5 4h11l3 3v13H5zM8 9h8M8 13h8'], ['ev', '일정', 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4']];
  let tool = 'sig';
  $('#trail').innerHTML = TOOLS.map(([k, n, d]) => `<button class="tb2" type="button" data-tool="${k}" aria-pressed="${k === tool}"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>${n}</button>`).join('');
  function setTool(k) { tool = k; $$('#trail .tb2').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.tool === k))); $$('#obsPanel .pp').forEach(pp => { pp.hidden = pp.dataset.pp !== k; }); $('#obsPanel .pin').scrollTop = 0; }
  document.addEventListener('click', e => { const b = e.target.closest('[data-tool]'); if (b) setTool(b.dataset.tool); });
  setTool(tool);
  $('#symTabs').innerHTML = SYMS.map(s => `<button class="st" data-osym="${s}" aria-pressed="${s === 'BTC'}"><b>${s}</b><span class="num ${cls(change(s, 24))}">${pct(change(s, 24))}</span></button>`).join('');
  $('#symTabs').addEventListener('click', e => { const b = e.target.closest('[data-osym]'); if (!b) return; obsSym = b.dataset.osym; buildObs(obsSym); });
  $('#tfSeg').addEventListener('click', e => { const b = e.target.closest('[data-tf]'); if (!b) return; tf = b.dataset.tf; buildObs(obsSym); });
  const DUR = { m1: 60, m15: 900, h1: 3600, h4: 14400, d1: 86400 }, SPAN = { m1: 600, m15: 400, h1: 360, h4: 300, d1: 400 };
  const barsOf = (s, k) => k === 'd1' ? S[s].d1long : S[s][k];
  // 칸 이름표(HTML)를 실제 칸 위쪽에 맞춘다. 라이브러리는 칸을 추가한 뒤 몇 프레임에 걸쳐 배치를 정하므로
  // 칸이 차트 안에 다 들어오고 두 프레임 연속 같은 위치일 때 붙이고, 그 뒤 칸 크기가 바뀌면(경계 끌기) 다시 맞춘다. 없는 칸의 이름표는 숨긴다.
  const readPaneTops = (chart, paneOf) => { const box = $('#mainChart').getBoundingClientRect(), ps = chart.panes();
    return ['vol', 'oi', 'fund', 'ter'].map(k => { if (paneOf[k] == null) return null; const el = ps[paneOf[k]] && ps[paneOf[k]].getHTMLElement(), r = el && el.getBoundingClientRect();
      return r && r.height && r.bottom <= box.bottom + 1 ? Math.round(r.top - box.top) : NaN; }); };
  const applyPaneTops = tops => ['#paneVol', '#paneOi', '#paneFund', '#paneTer'].forEach((id, k) => { const lab = $(id), t = tops[k]; if (Number.isNaN(t)) return; lab.hidden = t == null; if (t != null) lab.style.top = (t + 4) + 'px'; });
  function placePaneLabels(chart, paneOf, tries = 0, prev = '') {
    requestAnimationFrame(() => {
      if (mainChart !== chart) return;
      const tops = readPaneTops(chart, paneOf), key = tops.join();
      if ((tops.some(Number.isNaN) || key !== prev) && tries < 30) { placePaneLabels(chart, paneOf, tries + 1, key); return; }
      applyPaneTops(tops.map(t => Number.isNaN(t) ? null : t));
      if (paneWatch) paneWatch.disconnect();
      paneWatch = new ResizeObserver(() => { if (mainChart === chart) applyPaneTops(readPaneTops(chart, paneOf)); });
      chart.panes().forEach(p => { const el = p.getHTMLElement(); if (el) paneWatch.observe(el); });
    });
  }
  function buildObs(s) {
    $$('[data-osym]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.osym === s)));
    $$('#tfSeg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.tf === tf)));
    if (mainChart) { paneStretch = mainChart.panes().map(p => p.getStretchFactor()); if (paneWatch) { paneWatch.disconnect(); paneWatch = null; } mainChart.remove(); mainChart = null; }
    const bars = barsOf(s, tf), p = last(s), c24 = change(s, 24); PD = dg(s);
    $('#oSym').textContent = s; $('#oPx').textContent = fp(s, p); $('#oChg').className = 'num ' + cls(c24); $('#oChg').textContent = pct(c24);
    const ch = k => changeSec(s, k * 60);
    $('#oChips').innerHTML = [['5분', ch(5)], ['15분', ch(15)], ['1시간', change(s, 1)], ['4시간', change(s, 4)], ['1일', change(s, 24)], ['7일', change(s, 168)]].map(([k, v]) => `<span class="chip">${k} <b class="num ${cls(v)}">${pct(v)}</b></span>`).join('');
    const span = { m1: '1분봉 ' + (bars.length / 1440).toFixed(1) + '일', m15: '15분봉 ' + (bars.length / 96).toFixed(0) + '일', h1: '1시간봉 ' + (bars.length / 24).toFixed(0) + '일', h4: '4시간봉 ' + (bars.length / 6).toFixed(0) + '일', d1: '일봉 ' + (bars.length / 365).toFixed(1) + '년' }[tf];
    $('#mainLabel').innerHTML = `${s} · ${span} · ${bars.length.toLocaleString('en-US')}봉`;
    $('#dataNote').innerHTML = `<details class="why"><summary>데이터 출처</summary><p>봉 = 레이크(~${kst(S[s].lakeEnd)}) + 공개 시세 보충 + 상주 엔진 실시간 1분봉. 구간·카드·발화·체결 = 엔진 readmodel(지도·카드북·주문 축). 차단 = 엔진이 T1·T2·여유 R 계산에 쓰는 장애물 구간. 마우스를 올리면 그 가격의 구간·카드 전부. 데스크 제안 구간·단기 레벨·VPVR = 데스크 계산(엔진 미사용, 겹쳐 보기에서 켬).</p></details>`;
    const chart = LightweightCharts.createChart($('#mainChart'), chartOpts($('#mainChart').clientHeight)); mainChart = chart;
    const cs = chart.addCandlestickSeries({ ...candleOpts(), priceFormat: { type: 'price', precision: dg(s), minMove: Math.pow(10, -dg(s)) } });
    // 가격 칸(칸 0)은 위아래 여백만 둔다(위 = 차트 이름표, 아래 = VPVR·청산 군집 범례 자리). 보조지표는 아래 칸 1~3.
    cs.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.06 } }); cs.setData(toC(bars));
    const vis = bars.slice(-SPAN[tf]), vLo = Math.min(...vis.map(r => r[3])), vHi = Math.max(...vis.map(r => r[2])), pad = (vHi - vLo) * 0.08;
    const inView = (lo, hi) => hi > vLo - pad && lo < vHi + pad;
    // 겹침 레이어(아래 → 위): VPVR · 데스크 제안 구간 · 청산 · 단기 · 기준선 · 패턴
    const vv = vpvrLayer(); vv.data = HI(s).vp; cs.attachPrimitive(vv); H.vpvr = vv;
    const hz = hzLayer(); hz.data = HI(s).strong.filter(z => inView(z.lo, z.hi)).map(z => ({ ...z, role: zrole(z, p), name: zname(z, p), why: zwhy(z) })); cs.attachPrimitive(hz); H.strong = hz;
    const dur = DUR[tf], snap = barSnap(bars, dur), INSET = 34;
    const lq = liqLayer(); lq.data = { ...liqBins(s, vLo - pad, vHi + pad, 70), inset: INSET }; cs.attachPrimitive(lq); H.liq = lq;
    const sh = shortLayer(); sh.data = HI(s).short; cs.attachPrimitive(sh); H.short = sh;
    const mt = mtfLayer(); mt.data = null; cs.attachPrimitive(mt); H.mtf = mt;
    const rf = refsLayer(); rf.data = { refs: HI(s).refs.filter(x => inView(x.p, x.p)), p }; cs.attachPrimitive(rf); H.refs = rf;
    H.cs = cs;
    // 마우스 설명: 그 봉의 섀도우 엔진·검증 신호
    const tip = $('#zoneTip'); tip.hidden = true;
    chart.subscribeCrosshairMove(param => {
      if (!param.point || param.paneIndex !== 0) { tip.hidden = true; return; }
      const sg = param.time != null && H.sigAt ? H.sigAt.get(param.time) || [] : [];
      const tg = param.time != null && H.terAt && ovOn.terdien ? H.terAt.get(param.time) || [] : [];
      const price = cs.coordinateToPrice(param.point.y); if (price == null) { tip.hidden = true; return; }
      if (!sg.length && !tg.length) { tip.hidden = true; return; }
      tip.innerHTML = tg.map(m => terTip(s, m)).join('') + sg.map(m => sigTip(s, m)).join('');
      tip.hidden = false; const box = $('#mainChart'), tw = tip.offsetWidth, th = tip.offsetHeight;
      tip.style.left = Math.max(4, Math.min(box.clientWidth - tw - 90, param.point.x + 16)) + 'px'; tip.style.top = Math.max(4, Math.min(box.clientHeight - th - 4, param.point.y + 16)) + 'px';
    });
    const A = atr(bars.slice(-200), 14), pt = pattern(bars, A);
    H.pat = null; H.patName = null; if (pt) { const pa = patLayer(); pa.data = pt; cs.attachPrimitive(pa); H.pat = pa; H.patName = pt.name; }
    $('#patLabel').innerHTML = pt ? `패턴: <b>${pt.name}</b> · 피벗 고점 ${pt.nH}·저점 ${pt.nL} · 오차 ${pt.err.toFixed(2)} ATR <span class="calc">시안 계산 · 봇 미사용</span>` : '';
    // 지표
    const closes = bars.map(r => r[4]), e20 = ema(closes, 20), e50 = ema(closes, 50), quiet = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    H.ema = [chart.addLineSeries({ ...quiet, color: '#d97757', lineWidth: 1 }), chart.addLineSeries({ ...quiet, color: '#8a8780', lineWidth: 1 })];
    const line = vals => bars.map((r, i) => vals[i] == null ? { time: r[0] } : { time: r[0], value: vals[i] });
    H.ema[0].setData(line(e20)); H.ema[1].setData(line(e50));
    // 단순 이동평균(지금 보는 봉 기준 — 4시간봉 화면의 이평 60 = 4시간봉 60개). 봉 수가 모자라면 그리지 않는다.
    H.ma = MA_CFG.map(m => { const n = m.n, sr = chart.addLineSeries({ ...quiet, color: m.color, lineWidth: m.w, visible: ovOn.g_ma && m.on });
      const vals = m.type === 'EMA' ? ema(closes, n) : (() => { let sum = 0; return bars.map((r, i) => { sum += r[4]; if (i >= n) sum -= bars[i - n][4]; return i >= n - 1 ? sum / n : null; }); })();
      sr.setData(bars.map((r, i) => vals[i] == null || (m.type === 'EMA' && i < n - 1) ? { time: r[0] } : { time: r[0], value: vals[i] })); return sr; });
    let day = null, pv = 0, vv2 = 0; const vw = bars.map(r => { const d = Math.floor((r[0] + 9 * 3600) / 86400); if (d !== day) { day = d; pv = 0; vv2 = 0; } const tp = (r[2] + r[3] + r[4]) / 3; pv += tp * r[5]; vv2 += r[5]; return { time: r[0], value: vv2 ? pv / vv2 : tp }; });
    H.vwap = [chart.addLineSeries({ ...quiet, color: '#9b7bd6', lineWidth: 1 })]; H.vwap[0].setData(vw);
    const bb = bars.map((r, i) => { if (i < 19) return null; const w = closes.slice(i - 19, i + 1), m = w.reduce((a, b) => a + b, 0) / 20, sd = Math.sqrt(w.reduce((a, b) => a + (b - m) ** 2, 0) / 20); return [r[0], m + 2 * sd, m - 2 * sd]; }).filter(Boolean);
    H.bb = [0, 1].map(j => { const sr = chart.addLineSeries({ ...quiet, color: 'rgba(110,139,179,0.8)', lineWidth: 1 }); sr.setData(bb.map(x => ({ time: x[0], value: x[1 + j] }))); return sr; });
    // 아래 지표 칸 1~3(시간축 공유, 봉 시각 as-of 정렬). 칸마다 가격축이 따로라 가격 눈금이 내려오지 않는다.
    // 지표 눈금은 숨기고 현재값은 칸 이름표에 쓴다(가격 표기 형식이 차트 전체에 하나라 지표 단위로 못 찍는다).
    const asOf = (src, gapMax) => { if (!src.length) return []; const out = []; let j = 0; const t0 = src[0][0], t1 = src[src.length - 1][0] + gapMax;
      for (const r of bars) { const tt = r[0] + dur - 1; if (tt < t0 || r[0] > t1) continue; while (j + 1 < src.length && src[j + 1][0] <= tt) j++; out.push({ time: r[0], value: src[j][1] }); } return out; };
    // 칸 번호는 실제로 그리는 칸 순서대로 준다(라이브러리는 빈 번호를 다음 칸으로 당긴다). 높이 비율 = 가격 59% · 13 · 13 · 15.
    const share = [0.59], paneOf = {}, openPane = (k, part) => (paneOf[k] = share.push(part) - 1);
    const scale = (id, at, top, bottom) => chart.priceScale(id, at).applyOptions({ scaleMargins: { top, bottom }, visible: false });
    const pVol = openPane('vol', 0.13);
    chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false }, pVol).setData(bars.map(r => ({ time: r[0], value: r[5], color: r[4] >= r[1] ? 'rgba(255,90,106,0.45)' : 'rgba(77,143,255,0.45)' }))); scale('vol', pVol, 0.24, 0);
    let acc = 0; const cvd = asOf(S[s].cvd.map(r => [r[0], (acc += r[1])]), 900);
    if (cvd.length) { chart.addLineSeries({ priceScaleId: 'cvd', color: css('--accent'), lineWidth: 1.5, ...quiet }, pVol).setData(cvd); scale('cvd', pVol, 0.24, 0.06); }
    const oiD = asOf(S[s].oi, 900), lsD = asOf(S[s].lsr, 900), pOi = oiD.length || lsD.length ? openPane('oi', 0.13) : null;
    if (oiD.length) { chart.addAreaSeries({ priceScaleId: 'oi', lineColor: css('--ok'), topColor: 'rgba(55,207,163,0.22)', bottomColor: 'rgba(55,207,163,0.02)', lineWidth: 1.5, ...quiet }, pOi).setData(oiD); scale('oi', pOi, 0.24, 0.06); }
    if (lsD.length) { chart.addLineSeries({ priceScaleId: 'lsr', color: '#c4c2bc', lineWidth: 1, ...quiet }, pOi).setData(lsD); scale('lsr', pOi, 0.24, 0.06); }
    const fuD = asOf(S[s].funding, 8 * 3600), pFund = fuD.length ? openPane('fund', 0.15) : null;
    if (fuD.length) { chart.addHistogramSeries({ priceScaleId: 'fund', priceLineVisible: false, lastValueVisible: false }, pFund).setData(fuD.map(d => ({ ...d, color: d.value >= 0 ? 'rgba(255,90,106,0.55)' : 'rgba(77,143,255,0.55)' }))); scale('fund', pFund, 0.24, 0.06); }
    // TERDIEN 점수 칸: 막대 = 방향 우위(롱 점수 − 숏 점수) / 2 — 빨강 = 롱 쪽 유리 · 파랑 = 숏 쪽 유리, 진할수록 한쪽 점수가 상등급(+0.5 이상).
    //   값은 피드가 오면 채운다(buildTer). 롱·숏 점수 자체는 칸 이름표와 마우스 설명에 쓴다.
    H.terL = null;
    if (ovOn.terdien && terPref.line) { const pTer = openPane('ter', 0.15);
      H.terL = chart.addHistogramSeries({ priceScaleId: 'ter', priceLineVisible: false, lastValueVisible: false }, pTer);
      H.terL.createPriceLine({ price: 0, color: 'rgba(160,158,152,0.45)', lineWidth: 1, lineStyle: 0, axisLabelVisible: false, title: '' });
      scale('ter', pTer, 0.08, 0.08); }
    $('#paneTer').innerHTML = H.terL ? 'TERDIEN 점수 · 계산 중' : '';
    const factors = paneStretch && paneStretch.length === share.length ? paneStretch : share;  // 사용자가 끌어 바꾼 비율 유지(칸 수가 같을 때)
    chart.panes().forEach((pn, i) => pn.setStretchFactor(factors[i]));
    const L0 = S[s].live;
    $('#paneVol').innerHTML = `거래량 · <span style="color:var(--accent)">테이커 순매수 누적(CVD)</span>`;
    $('#paneOi').innerHTML = `<span class="okc">미결제약정</span> ${L0.oi == null ? '' : L0.oi.toLocaleString('en-US', { maximumFractionDigits: 0 })} (7일 ${pct(oiChange7(s), 1)}) · <span style="color:#c4c2bc">롱숏비</span> ${L0.lsr == null ? '' : L0.lsr.toFixed(2)}`;
    $('#paneFund').innerHTML = `펀딩 ${L0.funding_pct == null ? '' : L0.funding_pct.toFixed(4) + '%'}`;
    placePaneLabels(chart, paneOf);
    // 1분 갱신 때는 보던 확대·위치를 유지한다
    chart.timeScale().setVisibleLogicalRange(keepRange || { from: bars.length - SPAN[tf], to: bars.length + 28 }); keepRange = null;
    H.sigMarks = []; H.sigAt = null; H.sigCtx = { s, bars, dur }; buildMtf();
    const sg = sigGeoLayer(); sg.data = null; cs.attachPrimitive(sg); H.sigGeo = sg;
    const trr = terRRLayer(); trr.data = null; cs.attachPrimitive(trr); H.terRR = trr;
    H.terMarks = []; H.terAt = null; H.terDoc = null;
    applyOv(); buildBook(s); buildSynth(s); buildDeriv(s); buildOpt(s); buildTrendPanel(s); buildLiqPanel(s); buildFundHeat(); buildEvPanel(); buildSigPanel(); buildTer();
  }
  function rebuildObs() { if (page !== 'obs' || !mainChart) { applyOv(); return; } keepRange = mainChart.timeScale().getVisibleLogicalRange(); buildObs(obsSym); }
  // ── TERDIEN 지표(2026-10-22 정민님 "우리만의 지표"): 연구에서 고정한 점수 모델(A안 4시간 추세 점수 + CFTC 기관 포지션·청산 추정)을
  //    최근 봉에 그대로 적용한 값. 선 = 4시간 봉 마감마다 "지금 롱/숏으로 들어가면 받을 점수", 표식 = 추세 신호 5종이 뜬 자리의 점수·등급·물량 배수.
  //    모델은 신호가 뜬 자리로 학습했으므로 신호 없는 봉의 선 값은 참고용 맥락. 봇은 쓰지 않는다.
  const TER_GRADE_OK = { '상': ['상'], '중': ['상', '중'], '하': ['상', '중', '하'] };
  const zTxt = v => v == null ? '—' : `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)}`;
  const terShow = m => (m.grade === '재생' || m.grade === '고정' || m.grade === '대기' || (TER_GRADE_OK[terPref.grade] || TER_GRADE_OK['중']).includes(m.grade)) && (!terPref.taken || m.taken || m.status === '대기') && (terPref.groups || {})[m.group] !== false;
  function buildTer() {
    const ctx = H.sigCtx; if (!ctx || !ovOn.terdien) { renderTerSide(null); if (H.terRR) H.terRR.set(false); return; }
    PANEL.terdien(ctx.s).then(({ doc, model }) => { if (H.sigCtx !== ctx) return;
      if (!doc || !doc.marks) { renderTerSide(null); return; }  // 엔진이 아직 한 번도 안 돎(피드 없음) — 신호 패널에 사유
      H.terDoc = { doc, model }; const { bars, dur } = ctx;
      // 늦게 끝난 원천(데이터 끝보다 48시간, 주간 발표인 CFTC는 10일 넘게 이전) — 점수는 그 시각 값으로 계속 채워지므로 이름과 날짜를 밝힌다
      const stale = Object.entries(doc.sources || {}).filter(([k, t]) => t == null || t < doc.data_end - (k.startsWith('CFTC') ? 240 : 48) * 3600).map(([k, t]) => `${k} ${t == null ? '없음' : kday(t) + '까지'}`);
      H.terStale = stale.length ? `<span class="warnc">오래된 원천: ${esc(stale.join(' · '))}</span>` : '';
      if (H.terL && doc.line && doc.line.length) { const L = []; let j = -1; const src = doc.line;
        for (const r of bars) { const tt = r[0] + dur; if (tt < src[0][0] || r[0] > src[src.length - 1][0] + 14400) continue; while (j + 1 < src.length && src[j + 1][0] <= tt) j++; if (j < 0) continue;
          const [, zl, zs] = src[j]; if (zl == null || zs == null) continue; const v = (zl - zs) / 2, strong = Math.max(zl, zs) >= 0.5;
          L.push({ time: r[0], value: v, color: v >= 0 ? `rgba(255,90,106,${strong ? 0.85 : 0.35})` : `rgba(77,143,255,${strong ? 0.85 : 0.35})` }); }
        H.terL.setData(L); const lz = src[src.length - 1];
        $('#paneTer').innerHTML = `<b style="font-weight:600">TERDIEN 추세 점수</b> <span class="up">롱 ${zTxt(lz[1])}</span> · <span class="down">숏 ${zTxt(lz[2])}</span> · 막대 = 롱−숏 우위, 진한 막대 = 한쪽이 상등급 · <span class="faint">${kst(doc.data_end)}까지 데이터</span>${H.terStale ? ' · ' + H.terStale : ''}`; }
      const snap = barSnap(bars, dur), grp = new Map(); H.terAt = new Map();
      const ms = terPref.marks ? doc.marks.filter(terShow) : [];
      ms.forEach(m => { const time = snap(m.t - 1); if (time == null) return; H.terAt.set(time, [...(H.terAt.get(time) || []), m]); const key = time + (m.long ? 'L' : 'S'); const g = grp.get(key);
        if (!g) grp.set(key, { ...m, time, n: 1 }); else { g.n++; if ((m.z ?? -9) > (g.z ?? -9)) Object.assign(g, { grade: m.grade, z: m.z }); } });
      const gs = [...grp.values()].sort((a, b) => a.time - b.time), cut = gs.length - (dur >= 86400 ? 5 : 8);
      // V2: 방향 화살표(청산 군집 막대 위에서도 읽히게) — 엔진 시작 뒤 신호 = 진한 색·크게, 재생 = 같은 색 조금 옅게
      H.terMarks = gs.map((g, i) => { const solid = !g.replay;
        return { time: g.time, position: g.long ? 'belowBar' : 'aboveBar', shape: g.long ? 'arrowUp' : 'arrowDown', color: solid ? css(g.long ? '--up' : '--down') : (g.long ? 'rgba(255,90,106,0.85)' : 'rgba(110,165,255,0.9)'),
          text: i < cut ? '' : `${{ BASE: 'B', ADD: 'A', TL: 'T', BRK: 'B', SP: 'S', T20: 'T' }[g.sig] || 'T'}${['상', '중', '하'].includes(g.grade) ? g.grade : ''}${g.n > 1 ? '×' + g.n : ''}`, size: solid ? 2.4 : 1.8 }; });
      // 손익 박스: 진행 중 신호 + 대기 주문 전부 + (설정) 최근 끝난 신호.
      if (H.terRR) { const live = ms.filter(m => m.status === '진행 중' || m.status === '대기'), done = terPref.rr === 'recent' ? ms.filter(m => m.status !== '진행 중' && m.status !== '대기').slice(-10) : [];
        H.terRR.data = terPref.rr === 'off' ? null : { items: [...done, ...live], snap, last: bars[bars.length - 1][0], dur, s: ctx.s }; H.terRR.set(terPref.rr !== 'off'); }
      renderTerSide(doc); applyOv(); });
  }
  // 손익비 박스(트레이딩뷰 롱·숏 포지션 도구처럼): 신호 봉에서 시작해 청산 봉까지(진행 중이면 30봉 폭), 기준가~목표 = 초록, 기준가~손절 = 빨강.
  // 고정 목표가 없는 돌파(BASE)는 엔진 규칙 그대로: 초록 = 추적 시작 자리(+1R), 그 뒤는 최고 유리가에서 4 ATR 뒤 따라가는 손절(점선, 지금 값).
  // 기본은 옅게 + 신호 이름만. 신호 패널에서 고른 신호(H.terFocus)는 진하게 + 가격 이름표.
  const terKey = m => `${m.sig}|${m.t}`;
  function terRRLayer() {
    return new Layer((c, sc, L) => { const d = L.data; if (!d || !d.items.length) return;
      const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width - 34 * hr, ts = L.chart.timeScale(), bw = (ts.options().barSpacing || 6) * hr;
      const X = t => { if (t == null) return null; if (t > d.last + d.dur) return W; const b = d.snap(t); if (b == null) return null; const x = ts.timeToCoordinate(b); return x == null ? null : x * hr; };
      const Y = p => { const y = L.series.priceToCoordinate(p); return y == null ? null : y * r; };
      const focus = H.terFocus, items = focus ? d.items.filter(m => terKey(m) === focus) : d.items;
      items.forEach(m => { const live = m.status === '진행 중', on = !!focus;
        // V3 돌파: 상자(직전 12봉 고저, 금색 점선) — 대기 주문이면 위 돌파가(주황 점선)·취소선(회색 점선)을 지금까지 긋고 끝
        if (m.box) { const bx0 = X(m.box.t0), bx1 = X(m.box.t1 - 1), by0 = Y(m.box.hi), by1 = Y(m.box.lo);
          if (![bx0, bx1, by0, by1].some(v => v == null)) { c.strokeStyle = `rgba(201,162,39,${on ? 0.9 : 0.6})`; c.lineWidth = r; c.setLineDash([4 * hr, 3 * hr]);
            c.strokeRect(bx0, by0, Math.max(2 * hr, bx1 - bx0), Math.max(2 * r, by1 - by0)); c.setLineDash([]); }
          if (m.status === '대기') { const ya = Y(m.trigger), yc = Y(m.cancel), xa = m.sig === 'SP' ? bx0 : bx1 ?? X(m.t - 1); if (xa == null || ya == null) return;
            c.setLineDash([5 * hr, 4 * hr]); c.lineWidth = 1.2 * r; c.strokeStyle = 'rgba(255,170,90,0.9)'; c.beginPath(); c.moveTo(xa, ya); c.lineTo(W, ya); c.stroke();
            if (yc != null) { c.strokeStyle = 'rgba(160,160,160,0.6)'; c.beginPath(); c.moveTo(xa, yc); c.lineTo(W, yc); c.stroke(); }
            c.setLineDash([]); c.font = font(sc, 10, 500); c.textAlign = 'left'; c.fillStyle = 'rgba(255,190,120,0.95)';
            // 오른쪽 지지·저항 이름표 띠(약 190px)와 겹치지 않게 상자 끝에서 왼쪽으로 당김
            const lt = `${m.sig === 'SP' ? '지정가 매수' : '돌파 대기'} ${fpS(d.s, m.trigger)} · ${kst(m.expire_t)}까지`;
            const lw = c.measureText(lt).width, lx = Math.max(0, Math.min(xa + 4 * hr, W - 190 * hr - lw));
            c.fillText(lt, lx, ya - 4 * r); return; } }
        const x0 = X((m.fill_t ?? m.t) - 1); if (x0 == null) return;
        const xe = live ? null : X(m.exit_t - 1), x1 = Math.min(W, xe != null ? Math.max(xe, x0 + 6 * hr) : (m.path ? W : x0 + 30 * bw));
        const w = Math.max(6 * hr, x1 - x0), R = Math.abs(m.entry - m.stop), tgt = m.target ?? (m.trail ? m.trail.arm : null), t20 = m.sig === 'T20';
        const ye = Y(m.entry), ys = Y(m.stop), yt = tgt == null ? null : Y(tgt); if (ye == null || ys == null || (yt == null && !t20)) return;
        const a = on ? 1 : live ? 0.55 : 0.35;
        if (yt != null) { c.fillStyle = `rgba(55,207,163,${0.17 * a})`; c.fillRect(x0, Math.min(ye, yt), w, Math.abs(yt - ye)); }
        c.fillStyle = `rgba(255,90,106,${0.17 * a})`; c.fillRect(x0, Math.min(ye, ys), w, Math.abs(ys - ye));
        c.lineWidth = r; c.strokeStyle = `rgba(224,224,224,${0.75 * a})`; c.beginPath(); c.moveTo(x0, ye); c.lineTo(x0 + w, ye); c.stroke();
        if (yt != null) { c.strokeStyle = `rgba(55,207,163,${0.55 * a})`; c.strokeRect(x0, Math.min(ye, yt), w, Math.abs(yt - ye)); }
        c.strokeStyle = `rgba(255,90,106,${0.55 * a})`; c.strokeRect(x0, Math.min(ye, ys), w, Math.abs(ys - ye));
        const yn = m.trail && m.trail.now != null ? Y(m.trail.now) : null;  // 지금 따라가는 손절
        if (m.path && m.path.length) {  // V3: 손절·추적선이 실제로 올라간 경로(계단) + 불타기(✚) + 청산(×)
          c.strokeStyle = `rgba(255,170,90,${Math.min(1, 1.3 * a)})`; c.lineWidth = 1.4 * r; c.beginPath(); let px = null, py = null;
          m.path.forEach(([t, v]) => { const xx = Math.max(x0, X(t - 1) ?? x0), yy = Y(v); if (yy == null) return; if (px == null) c.moveTo(xx, yy); else { c.lineTo(xx, py); c.lineTo(xx, yy); } px = xx; py = yy; });
          if (px != null) c.lineTo(x0 + w, py); c.stroke();
          (m.adds || []).forEach(([t, v]) => { const xx = X(t - 1), yy = Y(v); if (xx == null || yy == null) return; const s2 = 4 * r;
            c.strokeStyle = `rgba(255,170,90,${Math.min(1, 1.5 * a)})`; c.lineWidth = 2 * r; c.beginPath(); c.moveTo(xx - s2, yy); c.lineTo(xx + s2, yy); c.moveTo(xx, yy - s2); c.lineTo(xx, yy + s2); c.stroke(); });
          if (!live && m.exit_px != null && xe != null) { const yy = Y(m.exit_px), s2 = 4 * r; if (yy != null) { c.strokeStyle = (m.r || 0) > 0 ? 'rgba(55,207,163,0.95)' : 'rgba(170,170,170,0.9)'; c.lineWidth = 1.6 * r;
            c.beginPath(); c.moveTo(xe - s2, yy - s2); c.lineTo(xe + s2, yy + s2); c.moveTo(xe - s2, yy + s2); c.lineTo(xe + s2, yy - s2); c.stroke(); } } }
        else if (yn != null) { c.strokeStyle = `rgba(255,170,90,${0.9 * a})`; c.setLineDash([4 * hr, 3 * hr]); c.beginPath(); c.moveTo(x0, yn); c.lineTo(x0 + w, yn); c.stroke(); c.setLineDash([]); }
        c.textAlign = 'left'; const lx = x0 + 4 * hr;
        if (!on) { if (live) { c.font = font(sc, 10, 500); c.fillStyle = `rgba(224,224,224,0.8)`; c.fillText(`${m.name}`, lx, ye - 4 * r); } return; }
        c.font = font(sc, 11, 600); const ys3 = [ye, yt, ys].filter(v => v != null), yTop = Math.min(...ys3), yBot = Math.max(...ys3);
        const ft = (txt, y) => { const tw = c.measureText(txt).width, x = Math.max(2 * hr, Math.min(lx, W - tw - 4 * hr)), col = c.fillStyle;  // 오른쪽 끝(좁은 화면)에서 잘리지 않게 안쪽으로
          c.fillStyle = 'rgba(12,12,12,0.86)'; c.fillRect(x - 3 * hr, y - 12 * r, tw + 6 * hr, 16 * r); c.fillStyle = col; c.fillText(txt, x, y); };  // 지지·저항 이름표 위에서도 읽히게 바탕
        if (!t20) { c.fillStyle = 'rgba(55,207,163,0.98)'; ft(m.target == null ? (m.trail.kind === 'swing4h' ? `+1R ${fpS(d.s, tgt)} 닿으면 본절 → 4시간 스윙 저점 아래 추적` : `+1R ${fpS(d.s, tgt)} 닿으면 ${m.trail.atr_m} ATR 뒤 추적 손절`) : `목표 ${fpS(d.s, tgt)} · +${(Math.abs(tgt - m.entry) / R).toFixed(1)}R`, m.long ? yTop + 13 * r : yBot - 5 * r); }
        if (yn != null) { c.fillStyle = 'rgba(255,170,90,0.98)'; ft(t20 ? `청산선(10일 최고가) 지금 ${fpS(d.s, m.trail.now)}` : `추적 손절 지금 ${fpS(d.s, m.trail.now)}`, yn + (m.long ? 13 : -5) * r); }
        c.fillStyle = 'rgba(255,122,110,0.98)'; ft(`손절 ${fpS(d.s, m.stop)} · −1R`, m.long ? yBot - 5 * r : yTop + 13 * r);
        c.fillStyle = 'rgba(236,236,236,0.98)'; ft(`${m.name} ${m.long ? '롱' : '숏'} · 기준 ${fpS(d.s, m.entry)} · 계좌 위험 ${(m.size ?? 0).toFixed(1)}%${m.r != null ? ` · 결과 ${m.r >= 0 ? '+' : '−'}${Math.abs(m.r).toFixed(2)}R` : ''}`, ye - 5 * r);
        (m.geo || []).forEach(g => { const col = m.long ? RGB.res : RGB.sup;
          if (g.type === 'box') { const gx0 = X(g.t0), gx1 = X(g.t1 + (m.tf === '1D' ? 86400 : m.tf === '1H' ? 3600 : 14400) - 1), gy0 = Y(g.hi), gy1 = Y(g.lo); if ([gx0, gx1, gy0, gy1].some(v => v == null)) return;
            c.strokeStyle = `rgba(${col},${g.role === 'channel' ? 0.3 : 0.6})`; c.lineWidth = r; c.strokeRect(gx0, gy0, Math.max(2 * hr, gx1 - gx0), Math.max(2 * r, gy1 - gy0)); }
          else if (g.type === 'line') { const gx0 = X(g.t0), gx1 = X(g.t1), gy0 = Y(g.p0), gy1 = Y(g.p1); if ([gx0, gx1, gy0, gy1].some(v => v == null)) return;
            c.strokeStyle = `rgba(${col},0.9)`; c.lineWidth = 1.3 * r; c.setLineDash(g.role === 'neck' ? [5 * hr, 4 * hr] : []); c.beginPath(); c.moveTo(gx0, gy0); c.lineTo(gx1, gy1); c.stroke(); c.setLineDash([]); }
          else if (g.type === 'pt') { const x = X(g.t), y = Y(g.p); if (x == null || y == null) return; c.fillStyle = `rgba(${col},0.95)`; c.beginPath(); c.arc(x, y, 3 * r, 0, Math.PI * 2); c.fill(); } }); });
    }, 'bottom');
  }
  const fpS = (s, v) => v == null ? '—' : v.toLocaleString('en-US', { maximumFractionDigits: PD });
  // 실시간 판단 점수 B 항목(엔진 live_score) — 신호 방향 기준(+ = 그 방향 진입에 유리)
  const B_NAME = { oi: '미결제약정 변화', flow: '테이커 흐름', fund: '펀딩 쏠림', g_ls: '개인 롱숏비(역)', top_ls: '큰손 롱숏비', liq: '4시간 청산', book: '호가 20단', whale: '하이퍼리퀴드 고래' };
  const terStat = m => { if (m.sig === 'SP') return `${m.replay ? '재생 · 엔진 시작 전 구간(판정 표본 아님) · ' : ''}증거금 ${m.margin_pct ?? '—'}% × ${m.lev ?? '—'}배${m.trail && m.trail.be ? ' · 본전 올림' : ''}${m.mtm_r != null ? ` · 지금 ${m.mtm_r >= 0 ? '+' : '−'}${Math.abs(m.mtm_r).toFixed(2)}R` : ''}${m.pnl != null ? ` · ${usd(m.pnl)}` : m.pnl_open != null ? ` · ${usd(m.pnl_open)}` : ''}`;
    if (m.sig === 'T20') return `${m.replay ? '재생 · 엔진 시작 전 구간(판정 표본 아님) · ' : ''}본절 없음 · 10일 최고가 닿으면 청산${m.mtm_r != null ? ` · 지금 ${m.mtm_r >= 0 ? '+' : '−'}${Math.abs(m.mtm_r).toFixed(2)}R` : ''}`;
    if (m.sig === 'BRK') return `${m.replay ? '재생 · 엔진 시작 전 구간(판정 표본 아님) · ' : ''}불타기 ${(m.adds || []).length}회${m.trail && m.trail.be ? ' · 본절 올림' : ''}${m.mtm_r != null ? ` · 지금 ${m.mtm_r >= 0 ? '+' : '−'}${Math.abs(m.mtm_r).toFixed(2)}R` : ''}`;
    if (m.replay) return '재생 · 엔진 시작 전 구간(동결 모델 학습 표본 안이라 성과 아님)'; const B = m.B; if (!B) return '';
    return `실시간 판단 ${Object.entries(B.parts || {}).map(([k, v]) => `${B_NAME[k] || k} <span class="${v >= 0 ? 'okc' : 'warnc'}">${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)}</span>`).join(' · ')}`; };
  const T1_NAME = { 1: '상승', 0: '횡보', '-1': '하락' };
  const terGradeTxt = m => m.sig === 'T20' ? `20일 최저가 ${fpS(H.sigCtx ? H.sigCtx.s : 'BTC', m.level20)} 이탈 · 일봉 EMA200 아래${m.replay ? ' · 재생' : ''}` : m.sig === 'SP' ? `지지 ${fpS(H.sigCtx ? H.sigCtx.s : 'BTC', m.box ? m.box.lo : null)}~${fpS(H.sigCtx ? H.sigCtx.s : 'BTC', m.box ? m.box.hi : null)}${m.replay ? ' · 재생' : ''}` : m.sig === 'BRK' ? `BTC ${T1_NAME[m.btc_t1] || '—'} 국면${m.replay ? ' · 재생' : ''}` : m.grade === '재생' ? '재생' : `실시간 판단 ${zTxt(m.z)} · 크기 ×${m.B ? m.B.mult.toFixed(2) : '1.00'}`;
  // 돌파(BASE) 청산 = 엔진 규칙: +1R 닿으면 최고 유리가에서 4 ATR 뒤 따라가는 손절, 상한 20 ATR(≈ +10R) · 16일
  const terTrailTxt = (s, m) => m.trail && m.trail.kind === 'd10' ? `본절 없음 · 직전 10일 최고가에 닿으면 청산${m.trail.now != null ? `(지금 ${fp(s, m.trail.now)})` : ''}` : m.trail && m.trail.kind === 'swing4h' ? `+1R ${fp(s, m.trail.arm)} 닿으면 본절 → 4시간 스윙 저점 − 0.1 ATR 추적${m.trail.now != null ? `(지금 ${fp(s, m.trail.now)})` : ''} · 고정 익절 없음 · 최대 30일` : m.trail ? `+1R ${fp(s, m.trail.arm)} 닿으면 최고가에서 ${m.trail.atr_m} ATR 뒤 추적 손절${m.trail.now != null ? `(지금 ${fp(s, m.trail.now)})` : ''} · 상한 ${fp(s, m.trail.cap)}(+${m.trail.cap_r.toFixed(0)}R)` : '추적 손절';
  const terTip = (s, m) => { const md = H.terDoc && H.terDoc.model, R = Math.abs(m.entry - m.stop);
    return `<div class="zt"><b class="${m.long ? 'up' : 'down'}">● 섀도우 엔진 ${m.long ? '롱' : '숏'} · ${esc(m.name)} · ${terGradeTxt(m)}</b>
      <span>${kst(m.t)} 마감 · 기준 ${fp(s, m.entry)} · 손절 ${fp(s, m.stop)} · ${m.target != null ? `목표 ${fp(s, m.target)} (+${(Math.abs(m.target - m.entry) / R).toFixed(1)}R)` : terTrailTxt(s, m)} · 계좌 위험 ${(m.size ?? 0).toFixed(1)}%</span>
      <span>결과 ${esc(m.status)}${m.r != null ? ` ${m.r >= 0 ? '+' : '−'}${Math.abs(m.r).toFixed(2)}R` : ''}</span><span>${terStat(m)}</span></div>`; };
  function renderTerSide(doc) {
    const box = $('#sigTer'); if (!box) return;
    let h = eyeRow('terdien', '섀도우 엔진 신호', '돌파 + 지지 눌림 + 20일 신저가 숏 · 가상 체결 · 실주문 없음', 'terdien');
    const md0 = H.terDoc && H.terDoc.model;
    if (!doc && ovOn.terdien) h += `<p class="faint" style="font-size:12px;margin:4px 0 6px">섀도우 엔진 결과 없음 — 엔진이 꺼져 있거나 첫 실행 전(켜지면 데스크 피드가 5분마다 돌립니다)</p>`;
    if (md0 && md0.tally && ovOn.terdien) { const T = (x, nm) => `<tr><td class="l">${nm}</td><td class="num">${x.n}건</td><td class="num ${x.avg_r == null ? '' : cls(x.avg_r)}">${x.avg_r == null ? '—' : (x.avg_r >= 0 ? '+' : '−') + Math.abs(x.avg_r).toFixed(2) + 'R'}</td><td class="num">${x.t == null ? '—' : (x.t < 0 ? '−' : '') + Math.abs(x.t).toFixed(1)}</td><td class="num ${x.equity == null ? '' : cls(x.equity - 1)}">${x.equity == null ? '—' : (x.equity >= 1 ? '+' : '−') + Math.abs((x.equity - 1) * 100).toFixed(1) + '%'}</td></tr>`;
      h += `<div class="ph2" style="margin:10px 0 4px"><h3 style="font-size:13.5px">섀도우 성적 · ${kday(md0.started_at)} 시작</h3><span class="meta">판정 = ${md0.pass_rules ? Object.entries(md0.pass_rules).map(([k, p]) => `${k} ${p.min_n}건`).join(' · ') : md0.pass_rule ? md0.pass_rule.min_n + '건' : '—'} · 평균 R &gt; 0 · t ≥ 2</span></div>
        <table class="t" style="font-size:12.5px"><thead><tr><th class="l">방식</th><th>청산</th><th>평균</th><th>t</th><th>계좌</th></tr></thead><tbody>${T(md0.tally, md0.engine === 'shadow_mix' ? '섞음 계좌' : md0.engine === 'zone3_sp' ? '엔진 시작 뒤' : md0.engine === 'breakout_v3' ? '돌파 엔진' : '엔진(실시간 판단 반영)')}${Object.entries(md0.tally.by || {}).map(([k, v]) => T(v, k)).join('')}${md0.replay ? T(md0.replay, `재생 ${kday(Date.parse(md0.anchor) / 1000)}~`) : ''}</tbody></table>
        <p class="faint" style="font-size:12px;margin:2px 0 6px">${esc(md0.tally.verdict)}</p>`; }
    if (doc && ovOn.terdien && H.sigCtx) { const s = H.sigCtx.s, md = H.terDoc && H.terDoc.model, live = doc.marks.filter(m => m.status === '진행 중' && terShow(m)).sort((a, b) => b.t - a.t);
      // 거래소 기준 합산 포지션(양방향 모드): 같은 방향 진입은 한 포지션으로 합쳐진다(수량 가중 평균 단가). 신호마다 손절·익절은 자기 수량만큼의 청산 전용 주문.
      // 위험 = 신호별 손절 시 계좌 손실 합(1회 위험 1% × 물량 배수). 교차 증거금 전제(10-22 exchange_sim: 교차 0건 강제청산, 격리 최대 레버리지 49건).
      const sideBox = L => { const ls = live.filter(m => m.long === L); if (!ls.length) return '';
        const q = ls.map(m => m.size / Math.abs(m.entry - m.stop)), Q = q.reduce((a, b) => a + b, 0), avg = ls.reduce((a, m, i) => a + q[i] * m.entry, 0) / Q, risk = ls.reduce((a, m) => a + m.size, 0);
        return `<div style="display:flex;justify-content:space-between;gap:8px;font-size:12.5px;padding:3px 0"><b class="${L ? 'up' : 'down'}" style="font-weight:600">${L ? '롱' : '숏'} 합산 ${ls.length}건</b><span class="num" style="color:var(--ink2)">평균 단가 ${fp(s, avg)} · 손절 다 나면 계좌 −${risk.toFixed(1)}%</span></div>`; };
      if (live.length) h += `<div style="margin:10px 0 2px;padding:6px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)"><div class="faint" style="font-size:12px;margin-bottom:2px">거래소 기준 합산 포지션 · ${md && md.rule && md.rule.leverage ? `격리 ${md.rule.leverage}배` : '양방향 모드 · 교차 증거금'}</div>${sideBox(true)}${sideBox(false)}</div>`;
      h += `<div class="ph2" style="margin:12px 0 4px"><h3 style="font-size:13.5px">지금 열린 가상 거래</h3><span class="meta">${live.length}개 · 누르면 차트에 손익 박스</span></div>`;
      h += live.length ? live.map(m => { const R = Math.abs(m.entry - m.stop);
        const fk = terKey(m), fo = H.terFocus === fk;
        return `<div data-terfocus="${esc(fk)}" role="button" tabindex="0" aria-pressed="${fo}" title="차트에서 이 신호의 손익 박스만 진하게 보기" style="padding:7px 6px 7px 6px;margin:0 -6px;border-bottom:1px solid var(--line);font-size:12.5px;cursor:pointer;border-radius:4px;${fo ? 'background:var(--bg3, #1a1a1a)' : ''}"><div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline"><b class="${m.long ? 'up' : 'down'}" style="font-weight:600">● ${m.long ? '롱' : '숏'} ${esc(m.name)}</b><span class="num faint">${kst(m.t)}</span></div>
        <div style="color:var(--ink3);margin-top:1px">${terGradeTxt(m)} · 계좌 위험 ${m.size.toFixed(1)}%</div>
        <div class="num" style="color:var(--ink2);margin-top:1px">기준 ${fp(s, m.entry)} · 손절 ${fp(s, m.stop)} · ${m.target != null ? `목표 ${fp(s, m.target)}` : terTrailTxt(s, m)}</div>
        <div class="num" style="color:var(--ink2);margin-top:1px">계좌 기준 손절 시 −${m.size.toFixed(1)}%${m.target != null ? ` · 목표 시 +${(Math.abs(m.target - m.entry) / R * m.size).toFixed(1)}%` : ` · +1R마다 +${m.size.toFixed(1)}%`} · 포지션 크기 계좌의 ${(100 * m.size / 100 / (Math.abs(m.entry - m.stop) / m.entry)).toFixed(0)}%</div>
        <div style="color:var(--ink3);font-size:12px;margin-top:1px">${terStat(m)}</div></div>`; }).join('')
        : `<p class="faint" style="font-size:12px;margin:2px 0 6px">열린 가상 거래 없음</p>`;
      const wait = doc.marks.filter(m => m.status === '대기' && terShow(m));
      const waitSP = wait.filter(m => m.sig === 'SP'), waitB = wait.filter(m => m.sig !== 'SP');
      if (waitSP.length) h += `<div class="ph2" style="margin:14px 0 4px"><h3 style="font-size:13.5px">대기 중인 지지 지정가 매수</h3><span class="meta">${waitSP.length}개</span></div>` + waitSP.map(m => `<div style="padding:5px 0;border-bottom:1px solid var(--line);font-size:12.5px"><div style="display:flex;justify-content:space-between;gap:8px"><b class="up" style="font-weight:600">● 롱 지지 상단 지정가</b><span class="num faint">${kst(m.expire_t)}까지</span></div><div class="num" style="color:var(--ink2);margin-top:1px">${fp(s, m.trigger)} 닿으면 매수 · ${fp(s, m.cancel)} 위로 멀어지면 취소 · 손절 ${fp(s, m.stop)} · 계좌 위험 ${m.size.toFixed(1)}%</div></div>`).join('');
      if (waitB.length) h += `<div class="ph2" style="margin:14px 0 4px"><h3 style="font-size:13.5px">대기 중인 돌파 주문</h3><span class="meta">${waitB.length}개</span></div>` + waitB.map(m => `<div style="padding:5px 0;border-bottom:1px solid var(--line);font-size:12.5px"><div style="display:flex;justify-content:space-between;gap:8px"><b class="up" style="font-weight:600">● 롱 돌파 대기</b><span class="num faint">${kst(m.expire_t)}까지</span></div><div class="num" style="color:var(--ink2);margin-top:1px">${fp(s, m.trigger)} 넘으면 진입 · ${fp(s, m.cancel)} 먼저 깨지면 취소 · 손절 ${fp(s, m.stop)} · 위험 ${m.size.toFixed(1)}%</div><div style="color:var(--ink3);font-size:12px;margin-top:1px">${terGradeTxt(m)}</div></div>`).join('');
      const done = doc.marks.filter(m => m.status !== '진행 중' && m.status !== '대기' && terShow(m)).slice(-8).reverse();
      if (done.length) h += `<div class="ph2" style="margin:14px 0 4px"><h3 style="font-size:13.5px">최근 끝난 거래</h3></div><table class="t" style="font-size:12.5px"><thead><tr><th class="l">신호</th><th>발생</th><th>결과</th><th>R</th></tr></thead><tbody>${done.map(m => `<tr><td class="l ${m.long ? 'up' : 'down'}">${esc(m.name)} ${m.long ? '롱' : '숏'}${m.replay ? ' <span class="faint">재생</span>' : ''}</td><td class="num muted">${kday(m.t)}</td><td>${esc(m.status)}</td><td class="num ${cls(m.r || 0)}">${m.r == null ? '—' : (m.r >= 0 ? '+' : '−') + Math.abs(m.r).toFixed(2) + 'R'}</td></tr>`).join('')}</tbody></table>`; }
    box.innerHTML = h;
  }
  document.addEventListener('click', e => { const f = e.target.closest('[data-terfocus]'); if (!f) return; H.terFocus = H.terFocus === f.dataset.terfocus ? null : f.dataset.terfocus;
    if (H.terDoc) renderTerSide(H.terDoc.doc); if (H.terRR) { const m = H.terFocus && H.terRR.data && H.terRR.data.items.find(x => terKey(x) === H.terFocus);
      if (H.terFocus && !m && H.terDoc) { const mm = H.terDoc.doc.marks.find(x => terKey(x) === H.terFocus); if (mm && H.terRR.data) H.terRR.data.items.push(mm); }
      H.terRR.set(true); }
    // 고른 신호가 화면 밖이면 그 봉으로 옮긴다
    const mm = H.terFocus && H.terDoc && H.terDoc.doc.marks.find(x => terKey(x) === H.terFocus), ctx = H.sigCtx;
    if (mm && ctx && mainChart) { const i = ctx.bars.findIndex(b => b[0] + ctx.dur > mm.t - 1), rg = mainChart.timeScale().getVisibleLogicalRange();
      if (i >= 0 && rg && (i < rg.from || i > rg.to)) { const span = rg.to - rg.from; mainChart.timeScale().setVisibleLogicalRange({ from: i - span * 0.3, to: i + span * 0.7 }); } } });
  function terDialog() {
    const md = H.terDoc && H.terDoc.model, grp = terPref.groups || {}, lr = md && md.live_rule, ru = md && md.rule;
    const opt = (k, name, sub) => `<label class="sigrow"><input type="checkbox" data-ter-opt="${k}" ${terPref[k] ? 'checked' : ''}><span class="nm">${name}</span><span class="sst">${sub}</span></label>`;
    const groupRow = (gk, name, sub) => `<label class="sigrow"><input type="checkbox" data-ter-grp="${gk}" ${grp[gk] !== false ? 'checked' : ''}><span class="nm">${name}</span><span class="sst">${sub}</span></label>`;
    const pct1 = v => v == null ? '—' : (v * 100).toFixed(1);
    openDlg(`<div class="pn-h"><h2>섀도우 엔진 설정</h2><button class="btn" data-close="1">닫기</button></div>
      <p class="ovgrp">묶음</p>
      ${groupRow('BRK', '돌파 롱 (B)', `4시간 12봉 상자 위 + 0.1 ATR 역지정가 3일(아래가 먼저 깨지면 취소) · 손절 상자 중간 · +1R에 진입가 + 0.3 % 본절 · 불타기 절반 2번`)}
      ${groupRow('SP', '지지 눌림 롱 (S)', `상승 장세 · 주요 지지 상단 지정가 24시간 · 손절 지지 하단 − 1 ATR(1시간) · +2R에 평단 + 0.3 % 본절`)}
      ${groupRow('T20', '20일 신저가 숏 (T)', `하락장(일봉 < EMA200) · 일봉 종가가 20일 최저가를 깨면 숏 · 손절 + 2 ATR(일봉) · 10일 최고가 닿으면 청산`)}
      <p class="cap">계좌 = BTC만 · 배율 ${ru ? ru.leverage : '—'}배 · 진입마다 증거금 ${ru ? pct1(ru.margin_frac) : '—'}% · 전략마다 1건. 다른 종목 표식은 엔진 계산만(계좌 밖).</p>
      <p class="ovgrp">표시</p>
      ${opt('marks', '신호 표식', '체결 자리 · 옅은 표식 = 엔진 시작 전 재생')}
      <div class="sigrow" style="cursor:default"><span></span><span class="nm">손익 박스 <select data-ter-rr="1">${[['live', '열린 거래'], ['recent', '열린 거래 + 최근 끝난 10개'], ['off', '끄기']].map(([v, l]) => `<option value="${v}" ${(terPref.rr || 'live') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></span></div>
      <p class="ovgrp">규칙</p>
      <p class="cap">돌파: 4시간 마감마다 직전 12봉 고저 상자(금색 점선) 위 + 0.1 ATR에 역지정가 매수를 3일 겁니다(주황 점선). 상자 아래 − 0.1 ATR이 먼저 깨지면 취소(회색 점선).</p>
      <p class="cap">지지 눌림: 일봉 종가가 EMA50 위이고 4시간 추세가 +1일 때, 가격이 가장 가까운 주요 지지 구간(4시간·일봉·1시간 매물대·피벗·기간 고저·FVG를 합친 구간, 금색 점선 상자) 위 0.25 ATR(1시간)~1 ATR(4시간) 안으로 천천히(4시간 고점 대비 1.5 ATR 미만) 내려오면 구간 상단에 지정가 매수를 24시간 겁니다(주황 점선). 1 ATR(4시간) 위로 멀어지면 취소(회색 점선).</p>
      <p class="cap">20일 신저가 숏: 일봉 종가가 EMA200 아래일 때 직전 20일 최저가 아래로 마감하면 다음 분 숏. 손절 = 진입가 + 2 ATR(일봉 20), 직전 10일 최고가에 닿으면 청산(주황 점선).</p>
      <p class="cap">청산: 고정 익절 없음. 돌파는 +1R, 지지 눌림은 +2R에 손절을 진입가 + 0.3 %(10-30 00:00 KST 전 체결은 진입가)로 올리고, 그 뒤 확정된 4시간 스윙 저점 − 0.1 ATR을 따라 올리기만 합니다(주황 계단). 최대 30일. 제외: BTC 1년 고점 대비 ${ru ? pct1(ru.btc_ath_min) : '—'}% 이하 · 자기 30일 저점 대비 +${ru ? pct1(ru.rally30_max) : '—'}% 초과. 가상 체결만 하고 주문은 내지 않습니다.</p>
      <p class="cap">성격: 거래의 대부분이 작은 손실·본전으로 끝나고 수익은 큰 추세 몇 번에서 나옵니다. 판정 = 엔진 시작 뒤 ${md && md.pass_rule ? md.pass_rule.min_n : '—'}건 · 평균 R &gt; 0 · t ≥ ${md && md.pass_rule ? md.pass_rule.t_ge : '—'}.</p>`);
  }
  document.addEventListener('change', e => {
    const o = e.target.closest('[data-ter-opt]'); if (o) { terPref[o.dataset.terOpt] = o.checked; saveTer(); if (o.dataset.terOpt === 'line') rebuildObs(); else buildTer(); return; }
    const g = e.target.closest('[data-ter-grp]'); if (g) { terPref.groups = { ...(terPref.groups || {}), [g.dataset.terGrp]: g.checked }; saveTer(); buildTer(); return; }
    if (e.target.closest('[data-ter-rr]')) { terPref.rr = e.target.value; saveTer(); buildTer(); return; }
    if (e.target.closest('[data-ter-grade]')) { terPref.grade = e.target.value; saveTer(); buildTer(); }
  });
  // 검증 신호: 패널(목록·성적표)을 그리고 같은 목록을 차트 마커로 — 같은 봉·같은 방향 신호는 한 표식에 이름을 묶는다(2개 넘으면 +n)
  // 이름 글자는 최근 표식 6개(일봉 4개)에만 붙인다(일봉 3년 화면에서 글자 겹침 방지). 나머지는 화살표만, 마우스를 올리면 이름·결과.
  function sigMarkers(ms, bars, dur) {
    const snap = barSnap(bars, dur), grp = new Map(); H.sigAt = new Map();
    ms.forEach(m => { const time = snap(m.t - 1); if (time == null) return; const long = m.dir === '롱', key = time + (long ? 'L' : 'S');
      const g = grp.get(key) || { time, long, labels: [] }, lb = PANEL.sigLabel(m.g, true); if (!g.labels.includes(lb)) g.labels.push(lb); grp.set(key, g);
      H.sigAt.set(time, [...(H.sigAt.get(time) || []), m]); });
    const gs = [...grp.values()].sort((a, b) => a.time - b.time), cut = gs.length - (dur >= 86400 ? 4 : 6);
    return gs.map((g, i) => ({ time: g.time, position: g.long ? 'belowBar' : 'aboveBar', shape: g.long ? 'arrowUp' : 'arrowDown', color: css(g.long ? '--up' : '--down'),
      text: i < cut ? '' : g.labels.slice(0, 2).join('·') + (g.labels.length > 2 ? ` +${g.labels.length - 2}` : '') }));
  }
  const sigTip = (s, m) => `<div class="zt"><b class="${m.dir === '롱' ? 'up' : 'down'}">${m.dir === '롱' ? '▲' : '▼'} ${esc(PANEL.sigLabel(m.g))} ${esc(m.dir)} · 검증 신호</b>
      <span>${kst(m.t)} 마감 · 기준 ${fp(s, m.entry)} · 손절 ${fp(s, m.stop)}${m.target != null ? ` · 목표 ${fp(s, m.target)}` : ' · 1R 뒤 계단 추적'}</span>
      ${m.clear ? '<span>목표(3R)까지 저항 없음 — 연구상 성적이 더 좋은 자리</span>' : ''}${m.stack ? `<span>같은 방향 겹친 신호 ${m.stack}개</span>` : ''}<span>결과 ${esc(m.state)}${m.r != null ? ` ${m.r >= 0 ? '+' : '−'}${Math.abs(m.r).toFixed(2)}R` : ''} · 과거 ${['앞', '뒤', '2026'].map(k => `${k} ${m.g.stats[k].n}건 ${(m.g.stats[k].win * 100).toFixed(0)}% ${m.g.stats[k].r >= 0 ? '+' : '−'}${Math.abs(m.g.stats[k].r).toFixed(2)}R`).join(' · ')}</span></div>`;
  function buildSigPanel() {
    const ctx = H.sigCtx; if (!ctx) return;
    PANEL.signals(ctx.s).then(res => { if (res == null || H.sigCtx !== ctx) return;
      H.sigMarks = sigMarkers(res.marks, ctx.bars, ctx.dur);
      if (H.sigGeo) { H.sigGeo.data = { marks: res.marks, geo: res.geo, lines: res.lines, snap: barSnap(ctx.bars, ctx.dur), last: ctx.bars[ctx.bars.length - 1][0], dur: ctx.dur }; H.sigGeo.set(true); }
      applyOv(); });
  }
  function fillSigToggles() {
    const pat = $('#sigPat');
    if (pat) pat.innerHTML = eyeRow('pat', '시안 패턴', '피벗 추세선 · 검증 전');
    renderTerSide(H.terDoc ? H.terDoc.doc : null);  // 신호 패널이 다시 그려지면 TERDIEN 줄도 다시 채운다
  }
  // 판정 모양(피드 geo: box·line·pt, 시각 = 신호 봉 시작) + 진입·손절·목표선(진행 중 + 최근 3개). 롱 = 빨강 · 숏 = 파랑.
  const TF_SEC = { '4H': 14400, '1D': 86400 };
  function sigGeoLayer() {
    return new Layer((c, sc, L) => {
      const d = L.data; if (!d || !d.marks || !d.marks.length) return;
      const r = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width, ts = L.chart.timeScale();
      const X = t => { if (t == null) return null; if (t > d.last + d.dur) return W; const b = d.snap(t); if (b == null) return null; const x = ts.timeToCoordinate(b); return x == null ? null : x * hr; };
      const Y = p => { const y = L.series.priceToCoordinate(p); return y == null ? null : y * r; };
      if (d.geo) d.marks.forEach(m => { const col = m.dir === '롱' ? RGB.res : RGB.sup, span = TF_SEC[m.tf] || 14400;
        (m.geo || []).forEach(g => {
          if (g.type === 'box') { const x0 = X(g.t0), x1 = X(g.t1 + span - 1), y0 = Y(g.hi), y1 = Y(g.lo); if ([x0, x1, y0, y1].some(v => v == null)) return;
            c.fillStyle = `rgba(${col},${g.role === 'channel' ? 0.04 : 0.09})`; c.fillRect(x0, y0, Math.max(2 * hr, x1 - x0), Math.max(2 * r, y1 - y0));
            c.strokeStyle = `rgba(${col},${g.role === 'channel' ? 0.25 : 0.55})`; c.lineWidth = r; c.strokeRect(x0, y0, Math.max(2 * hr, x1 - x0), Math.max(2 * r, y1 - y0)); }
          else if (g.type === 'line') { const x0 = X(g.t0), x1 = X(g.t1), y0 = Y(g.p0), y1 = Y(g.p1); if ([x0, x1, y0, y1].some(v => v == null)) return;
            c.strokeStyle = `rgba(${col},0.9)`; c.lineWidth = 1.4 * r; c.setLineDash(g.role === 'neck' ? [5 * hr, 4 * hr] : []); c.beginPath(); c.moveTo(x0, y0); c.lineTo(x1, y1); c.stroke(); c.setLineDash([]); }
          else if (g.type === 'pt') { const x = X(g.t), y = Y(g.p); if (x == null || y == null) return; c.fillStyle = `rgba(${col},0.95)`; c.beginPath(); c.arc(x, y, 3.2 * r, 0, Math.PI * 2); c.fill(); }
        }); });
      if (d.lines) { const latest = {}; d.marks.filter(m => m.state === '진행 중').forEach(m => { if (!latest[m.id] || latest[m.id].t < m.t) latest[m.id] = m; }); const pick = Object.values(latest);
        pick.forEach(m => { const x0 = X(m.t), x1 = m.exit_t ? X(m.exit_t) : W; if (x0 == null || x1 == null) return;
          [[m.entry, '224,224,224', [], '기준'], [m.stop, '255,122,69', [4 * hr, 3 * hr], '손절'], [m.target, '55,207,163', [4 * hr, 3 * hr], '목표 3R']].forEach(([p, col, dash, name]) => { if (p == null) return; const y = Y(p); if (y == null) return;
            c.strokeStyle = `rgba(${col},0.85)`; c.lineWidth = r; c.setLineDash(dash); c.beginPath(); c.moveTo(x0, y); c.lineTo(Math.max(x0 + 8 * hr, x1), y); c.stroke(); c.setLineDash([]);
            if (m.state === '진행 중') { c.font = font(sc, 10.5); c.textAlign = 'left'; c.fillStyle = `rgba(${col},0.95)`; c.fillText(name, x0 + 4 * hr, y - 3 * r); } }); }); }
    }, 'bottom');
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
    mk('text', { x: 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'font-family': 'JetBrains Mono' }, svg).textContent = fp(s, pLo); mk('text', { x: W - 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'text-anchor': 'end', 'font-family': 'JetBrains Mono' }, svg).textContent = fp(s, pHi);
    mk('text', { x: W / 2, y: Hh - 2, fill: css('--ink3'), 'font-size': 10, 'text-anchor': 'middle', 'font-family': 'Noto Sans KR' }, svg).textContent = '누적 깊이(20단)';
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
    if (!has) { $('#optChips').innerHTML = `<p class="faint" style="font-size:13px">${s === 'BTC' ? '옵션 요약 미수신' : '옵션은 BTC만 봅니다(데리비트 공개 호가). BTC 탭에서 열립니다.'}</p>`; ['#optStrike', '#optTerm', '#optPain'].forEach(id => { $(id).innerHTML = ''; }); return; }
    const p = last(s), nx = O.pains.slice().sort((a, b) => b[3] - a[3])[0];
    $('#optChips').innerHTML = [['감마 노출', `${O.gex_total_m >= 0 ? '+' : ''}${O.gex_total_m.toFixed(0)}M`, O.gex_total_m >= 0 ? '딜러가 움직임을 눌러 줌' : '딜러가 움직임을 키움'], ['감마 반전', fp(s, O.flip), p > O.flip ? `현재가가 ${pct((p / O.flip - 1) * 100, 1)} 위` : '현재가가 아래'],
      ['콜 월 · 풋 월', `${fp(s, O.call_wall)} · ${fp(s, O.put_wall)}`, '현재가 위·아래 최대 미결제'], ['풋/콜', `미결제 ${O.pc_oi.toFixed(2)} · 거래 ${O.pc_vol == null ? '—' : O.pc_vol.toFixed(2)}`, O.pc_oi < 0.7 ? '콜 쪽 쏠림' : '균형'],
      ['내재 vs 실현', `${O.dvol} vs ${O.rv30}`, O.dvol < O.rv30 ? '옵션이 싸다 — 변동 확대 대비' : '옵션이 비싸다'], ['최대 만기 맥스페인', nx ? `${fp(s, nx[2])} (${nx[0]})` : '—', nx ? `${nx[1].toFixed(0)}일 뒤 · 미결제 ${Math.round(nx[3]).toLocaleString('en-US')} BTC` : '']]
      .map(([k, v, m]) => `<div style="padding:6px 0;border-bottom:1px solid var(--line)"><div style="display:flex;justify-content:space-between;gap:8px"><span class="faint" style="font-size:12.5px">${k}</span><b class="num" style="font-size:13.5px;font-weight:500">${v}</b></div><span class="muted" style="font-size:12px">${m}</span></div>`).join('');
    // 1) 행사가별 미결제(콜 위 · 풋 아래 막대) + 순감마 막대
    const all = O.strikes.filter(k => k[0] >= p * 0.8 && k[0] <= p * 1.25).sort((a, b) => b[0] - a[0]), step = Math.max(1, Math.ceil(all.length / 22)), ks = all.filter((k, i) => i % step === 0);
    const W = 300, RH = 15, Hh = ks.length * RH + 8, mo = Math.max(1e-9, ...ks.map(k => Math.max(k[1], k[2]))), cx0 = 170, yk = v => { const i = ks.findIndex(k => k[0] <= v); return i < 0 ? Hh - 4 : 4 + i * RH; };
    let svg = `<svg viewBox="0 0 ${W} ${Hh}" class="svgbox" role="img" aria-label="행사가별 콜·풋 미결제"><line x1="${cx0}" x2="${cx0}" y1="0" y2="${Hh}" stroke="${css('--line2')}"/>`;
    ks.forEach((k, i) => { const y = 4 + i * RH, cw = k[1] / mo * 120, pw = k[2] / mo * 120;
      svg += `<text x="0" y="${y + 11}" fill="${css('--ink3')}" font-size="12" font-family="JetBrains Mono">${Math.round(k[0] / 1000)}k</text><rect x="${cx0}" y="${y}" width="${cw}" height="${RH - 4}" fill="${css('--up')}" opacity="0.7"/><rect x="${cx0 - pw}" y="${y}" width="${pw}" height="${RH - 4}" fill="${css('--down')}" opacity="0.7"/>`; });
    [[p, css('--accent'), '0'], [O.flip, css('--vio'), '4 3'], [nx ? nx[2] : null, css('--ink2'), '2 3']].forEach(([v, c, dash]) => { if (v == null) return; const y = yk(v); svg += `<line x1="40" x2="${W}" y1="${y}" y2="${y}" stroke="${c}" stroke-width="${dash === '0' ? 2 : 1}" ${dash === '0' ? '' : `stroke-dasharray="${dash}"`}/>`; });
    svg += `</svg><p class="faint" style="font-size:12px;margin:4px 0 8px">파랑 풋(왼쪽) · 빨강 콜(오른쪽) · <span style="color:var(--accent)">— 현재가</span> · <span style="color:var(--vio)">┄ 감마 반전</span> · ┄ 최대 만기 맥스페인</p>`;
    $('#optStrike').innerHTML = svg;
    // 2) 만기 구조: ATM IV 선 + 25델타 스큐 막대
    const tm = O.term.filter(t => t[4] > 300), W2 = 300, H2 = 200, ivs = tm.map(t => t[2]), lo = Math.min(...ivs) - 2, hi = Math.max(...ivs) + 2, xx = i => 30 + i / Math.max(1, tm.length - 1) * (W2 - 50), yy = v => 20 + (hi - v) / (hi - lo) * 110;
    let s2 = `<svg viewBox="0 0 ${W2} ${H2}" class="svgbox"><path d="M${tm.map((t, i) => `${xx(i)},${yy(t[2])}`).join('L')}" fill="none" stroke="${css('--accent')}" stroke-width="1.8"/>`;
    tm.forEach((t, i) => { s2 += `<circle cx="${xx(i)}" cy="${yy(t[2])}" r="2.5" fill="${css('--accent')}"/><text x="${xx(i)}" y="${yy(t[2]) - 6}" fill="${css('--ink2')}" font-size="10" text-anchor="middle" font-family="JetBrains Mono">${t[2]}</text>`;
      if (t[3] != null) s2 += `<rect x="${xx(i) - 5}" y="${t[3] >= 0 ? 165 - Math.min(20, t[3] * 8) : 165}" width="10" height="${Math.min(20, Math.abs(t[3]) * 8)}" fill="${t[3] >= 0 ? css('--down') : css('--up')}" opacity="0.8"/>`;
      s2 += `<text x="${xx(i)}" y="${H2 - 2}" fill="${css('--ink3')}" font-size="9.5" text-anchor="middle" font-family="JetBrains Mono">${t[1] < 1 ? '<1' : t[1].toFixed(0)}일</text>`; });
    s2 += `<line x1="20" x2="${W2 - 10}" y1="165" y2="165" stroke="${css('--line2')}"/><text x="0" y="14" fill="${css('--accent')}" font-size="10.5" font-family="Noto Sans KR">ATM 내재변동성(%)</text><text x="0" y="138" fill="${css('--ink3')}" font-size="10.5" font-family="Noto Sans KR">25델타 스큐 · 파랑 = 풋이 비쌈</text></svg>`;
    $('#optTerm').innerHTML = s2;
    $('#optPain').innerHTML = `<table class="t" style="font-size:12.5px;margin-top:8px"><thead><tr><th>만기</th><th>맥스페인</th><th>현재가 대비</th></tr></thead><tbody>${O.pains.slice(0, 8).map(r => `<tr><td class="num">${r[0]} <span class="faint">${r[1].toFixed(0)}일</span></td><td class="num">${fp(s, r[2])}</td><td class="num ${cls(r[2] - p)}">${pct((r[2] / p - 1) * 100, 1)}</td></tr>`).join('')}</tbody></table>`;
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
      <p class="muted" style="font-size:13px">BTC보다 강한 메이저 알트 30일 ${o30}/4 · 90일 ${o90}/4 <span class="faint">(${Object.entries(A.rel90).map(([k, v]) => `${k} ${pct(v, 1)}`).join(' · ')})</span></p>
      <details class="why"><summary>판정 규칙</summary><p>ETH/BTC가 50일 평균 위에서 30일 +5%↑, 바스켓/BTC 30일 상승, 90일 기준 3/4 이상 BTC 초과(알트코인 시즌 지수의 75% 기준을 메이저 4종에 적용). 도미넌스는 지금 값만 있다(CoinGecko 공개) — 이력은 매일 기록하는 수집이 쌓여야 본다.</p></details>`;
    lineSvg($('#ebChart'), eb, 400, 120, css('--vio'), v => v.toFixed(4), [kday(eb[0][0]), kday(eb[eb.length - 1][0])]);
    const y = v => { const vs = eb.map(r => r[1]), lo = Math.min(...vs), hi = Math.max(...vs); return 10 + (hi - v) / (hi - lo || 1) * 90; }; mk('line', { x1: 6, x2: 344, y1: y(ma50), y2: y(ma50), stroke: css('--ink2'), 'stroke-dasharray': '4 3' }, $('#ebChart'));
    lineSvg($('#bkChart'), bk, 400, 120, css('--ok'), v => v.toFixed(2), [kday(bk[0][0]), kday(bk[bk.length - 1][0])]);
  }
  // ── 종합: 엔진 추세 사실(readmodel) · 포지셔닝(역발상·미검증) · 맥락(가중 0). 합산 롱/숏 점수는 두지 않는다 —
  //    10-12 예측력 조사(pipeline/results/session_20261012_signal_predictiveness.md §7)에서 데스크 방향대로 맞는 신호가 사전 기준을 하나도 넘지 못했다.
  const usChg = (id, n) => { const a = (D.us_daily[id] || []).map(r => r[1] / 1e8); return a.length > n ? (a[a.length - 1] / a[a.length - 1 - n] - 1) * 100 : null; };
  const usLast = id => { const a = D.us_daily[id] || []; return a.length ? a[a.length - 1][1] / 1e8 : null; };
  // [신호, 쓰임, 표시 규칙, 근거(문헌·관행), 10-12 실측(IC = 선행 수익 순위상관, + = 데스크가 쓰는 방향대로 맞음), 확인 사항]
  // 쓰임 = 포지셔닝(역발상·미검증) · 맥락(가중 0, 롱/숏 판단에 쓰지 않음) · 제외(종합에서 뺌, 원값은 다른 칸).
  const RULES = [
    ['롱숏비(개인 계정) 역발상', '포지셔닝', '2.5↑ 숏 쪽 우위 −1 · 3.5↑ −2 · 0.8↓ 롱 쪽 우위 +1 (상위 트레이더 보너스 없음)', '개인 쏠림 반대편 우위(바이낸스 롱숏비 관행)', '1d +0.029 · 3d +0.048 · 7d +0.056, 4/4 심볼·전후반 + — CI가 0을 포함해 미검출(양 쪽)', '섀도우 검증 1순위 후보 · 임계가 심볼 공통 절대값이라 XRP는 2.5↑가 시간의 76%'],
    ['펀딩', '포지셔닝', '0.05%↑ 롱 과열 · 0.1%↑ 강한 과열 · −0.03%↓ 숏 쏠림 (표시만)', '바이낸스 기준 금리 0.01%/8h', '점수 IC ≈0(임계 발화 3%) · 원값 역발상 1d +0.024 · 3d +0.028(CI 0 포함)', '예측 가중 0 · 한 번만 표시(전에는 단기·중기에 이중 반영)'],
    ['4시간 변화', '맥락', '|변화| 1.5%↑면 "급변 — 되돌림 경향(약함)"으로만 표시, 롱/숏 판정 없음', '전에 인용한 Liu·Tsyvinski는 일·주 단위 모멘텀 — 4시간 근거 아님', '4h IC −0.051 [−0.063, −0.039] · 1d −0.023(부호 반대 = 되돌림), 1σ당 약 8bps < 왕복 비용 10bps', '부호를 뒤집어 롱/숏 근거로 쓰지 않음'],
    ['4시간 추세(EMA 20·50)', '맥락', '상태만: 상승 정렬 · 50선 위 · 혼조 · 50선 아래 · 하락 정렬', 'Moskowitz·Ooi·Pedersen(선물 58종 · 1~12개월) — 자산·지평 불일치', '4h −0.020 [−0.036, −0.004](부호 반대) · 1~7d 음 쪽', 'EMA는 엔진과 같은 계산(마감 봉의 마지막 3×기간, 단순평균 시작) — 상태는 EMA 순서만 보므로 엔진 방향(EMA 순서·기울기·확정 스윙 3중 일치)과 다를 수 있음'],
    ['일봉 추세(EMA 50·200)', '맥락', '장기 국면 상태만', 'Faber(10개월 이평 · 월간 위험 필터) — 목적 불일치', '1~7d −0.019 ~ −0.048(미검출, 음 쪽)', 'EMA는 엔진과 같은 계산(마감 일봉) — 엔진 지도 편향(일봉 방향 3중 일치)과 다를 수 있음'],
    ['BTC 대비 상대강도(30일)', '맥락', '알트만, 상태만', '알트 베타 위 상대강도 관행', '7d −0.053(미검출, 음 쪽)', ''],
    ['공포·탐욕', '맥락', '값과 구간 이름만', 'alternative.me 구간 정의', '4h +0.014 · 1d +0.021 · 3d −0.010 · 7d +0.001(미검출)', ''],
    ['스테이블코인 공급(30일)', '맥락', '증감만', '대기 매수력(온체인 리서치 관행)', '미검출(전반 + · 후반 −)', ''],
    ['달러·금리·VIX', '맥락', 'DXY 30일 변화 · VIX 수준만', 'BTC와 달러·위험회피의 역상관(기간 의존)', '미검출 · DXY는 가정과 반대쪽으로 기움(7d −0.098, CI 0 포함)', ''],
    ['청산 군집(±3%)', '맥락', '위·아래 비중만', '청산 연쇄 관행', '측정 불가 — 엔진 추정 산출물이라 과거 재생 금지', ''],
    ['옵션 25델타 스큐·풋/콜', '맥락', 'BTC만, 값만', '하방 보험 수요 · 콜 쏠림', '측정 불가 — 과거 옵션 체인 없음', ''],
    ['테이커 매수 비중(15분)', '제외', '—', 'Cont·Kukanov·Stoikov(동시점 가격 충격 모형) — 예측 근거 아님', '4h −0.019 · 1d −0.015(부호 반대)', '원값은 파생 칸 "최근 1분 테이커"'],
    ['가격 × 미결제약정(7일)', '제외', '—', '파생 포지션 사분면 관행', '전 지평 음 쪽(7d −0.059) · 4H EMA와 순위상관 0.75(중복)', '원값은 브리핑 "가격 × 미결제약정"'],
    ['강한 구간 안 위치', '제외', '—', '매물대·지지저항 반응', 'IC +0.002 ~ −0.012(미검출) · 10-12 레벨 정지력 = 무작위', '차트의 강한 구간은 데스크 제안(엔진 미사용)'],
    ['호가 잔량 불균형(20단)', '제외', '—', '깊이 불균형(허수 주문 위험)', '측정 불가 — 과거 깊이 없음', '전에도 점수에 연결되지 않았음']];
  const USE_KO = { 포지셔닝: '포지셔닝 · 역발상 · 미검증', 맥락: '맥락 · 가중 0', 제외: '종합에서 제외' };
  const FGK = { Greed: '탐욕', Fear: '공포', 'Extreme Fear': '극공포', 'Extreme Greed': '극탐욕', Neutral: '중립' };
  // 포지셔닝·맥락 신호의 지금 값. tone = 포지셔닝 판정(−2~+2)만, 맥락은 방향을 매기지 않는다.
  function readSignals(s) {
    const p = last(s), out = [], add = (name, val, mean, tone) => { const r = RULES.find(x => x[0] === name); out.push({ name, use: r ? r[1] : '맥락', val, mean, tone: tone ?? null }); };
    const L = S[s].live.lsr, T = S[s].live.top_lsr;
    if (L != null) { const sc = L >= 3.5 ? -2 : L >= 2.5 ? -1 : L <= 0.8 ? 1 : 0;
      add('롱숏비(개인 계정) 역발상', `${L.toFixed(2)} · 상위 ${T == null ? '—' : T.toFixed(2)}`, sc < 0 ? `개인이 롱에 쏠림 → 숏 쪽 우위 가능(${sc})` : sc > 0 ? `개인이 숏에 쏠림 → 롱 쪽 우위 가능(+${sc})` : '쏠림 크지 않음(0)', sc); }
    const f = S[s].live.funding_pct; if (f != null) add('펀딩', f.toFixed(4) + '%', f >= 0.1 ? '강한 롱 과열' : f >= 0.05 ? '롱 과열' : f <= -0.03 ? '숏 쏠림' : '중립');
    const c4 = change(s, 4); add('4시간 변화', pct(c4), Math.abs(c4) >= 1.5 ? `급${c4 > 0 ? '등' : '락'} — 되돌림 경향(약함, 비용 이하)` : '급변 아님');
    const c4h = closedCloses(s, S[s].h4, 14400), e20 = warmedEma(c4h, 20), e50 = warmedEma(c4h, 50), t4 = e20 == null || e50 == null ? null : p > e20 && e20 > e50 ? 2 : p > e50 ? 1 : p < e20 && e20 < e50 ? -2 : p < e50 ? -1 : 0;
    if (t4 != null) add('4시간 추세(EMA 20·50)', `EMA20 ${fp(s, e20)} · EMA50 ${fp(s, e50)}`, ['하락 정렬', '50선 아래', '혼조', '50선 위', '상승 정렬'][t4 + 2]);
    const dc = closedCloses(s, S[s].d1long, 86400), d50 = warmedEma(dc, 50), d200 = warmedEma(dc, 200), tl = d50 == null || d200 == null ? null : p > d50 && d50 > d200 ? 2 : p > d200 ? 1 : p < d50 && d50 < d200 ? -2 : p < d200 ? -1 : 0;
    if (tl != null) add('일봉 추세(EMA 50·200)', `EMA50 ${fp(s, d50)} · EMA200 ${fp(s, d200)}`, ['장기 하락 정렬', '200일선 아래', '혼조', '200일선 위', '장기 상승 정렬'][tl + 2]);
    if (s !== 'BTC') { const r30 = change(s, 720) - change('BTC', 720); add('BTC 대비 상대강도(30일)', pct(r30, 1) + 'p', r30 >= 5 ? 'BTC보다 강함' : r30 <= -5 ? 'BTC보다 약함' : 'BTC와 비슷'); }
    const fgl = D.fear_greed[D.fear_greed.length - 1]; add('공포·탐욕', String(fgl[1]), FGK[fgl[2]] || String(fgl[2] ?? ''));
    const sc = D.stablecoin, s30 = (sc[sc.length - 1][1] / sc[Math.max(0, sc.length - 31)][1] - 1) * 100; add('스테이블코인 공급(30일)', pct(s30, 1), s30 >= 2 ? '늘어남' : s30 <= -1 ? '줄어듦' : '보합');
    const dx = usChg('DTWEXBGS', 21), vix = usLast('VIXCLS'); add('달러·금리·VIX', `DXY 30일 ${pct(dx, 1)} · VIX ${vix == null ? '—' : vix.toFixed(1)}`, vix == null ? '—' : vix >= 25 ? '위험 회피' : vix <= 15 ? '위험 선호' : '중립');
    const up = S[s].liq.filter(q => q[0] > p && q[0] < p * 1.03).reduce((a, q) => a + q[3], 0), dn = S[s].liq.filter(q => q[1] < p && q[1] > p * 0.97).reduce((a, q) => a + q[2], 0);
    if (up + dn > 0) add('청산 군집(±3%)', `위 ${(up / (up + dn) * 100).toFixed(0)}% · 아래 ${(dn / (up + dn) * 100).toFixed(0)}%`, up > dn * 1.5 ? '위쪽 숏 청산이 많음' : dn > up * 1.5 ? '아래쪽 롱 청산이 많음' : '양쪽 비슷');
    if (s === 'BTC' && D.opt) { const t30 = D.opt.term.filter(x => x[3] != null && x[1] >= 15).sort((a, b) => Math.abs(a[1] - 30) - Math.abs(b[1] - 30))[0];
      add('옵션 25델타 스큐·풋/콜', `스큐 ${t30 ? `${t30[3] >= 0 ? '+' : ''}${t30[3]}%p(${t30[0]})` : '—'} · 풋/콜 ${D.opt.pc_oi.toFixed(2)}`, t30 && t30[3] >= 3 ? '하방 보험 수요 큼' : D.opt.pc_oi <= 0.7 ? '콜 쏠림' : '중립'); }
    return out;
  }
  // 엔진 추세 사실(readmodel 지도 축 TREND 행) 표시
  const DIR_KO = { Up: '상승', Down: '하락', Range: '박스', Transition: '전환', Unknown: '미확인' };
  const HEALTH_KO = { Healthy: '건강', Weakening: '약화', Broken: '깨짐', Unknown: '미확인' };
  const MAT_KO = { Early: '초기', Mid: '중기', Late: '후기', Exhausted: '소진', Unknown: '미확인' };
  const HAZ_KO = { Low: '낮음', Rising: '높아지는 중', High: '높음', Confirmed: '전환 확정' };
  const BIAS_KO = { Up: '상승', Down: '하락', Neutral: '중립' };
  // 지도 편향 출처(crypto-map alignment.rs compute_map_bias): 일봉 방향 → 없으면 주봉 방향 → 둘 다 박스면 중립. 일봉·주봉 중 하나라도
  // 전환이면 출처가 Transition으로 바뀐다(편향이 상승·하락이어도) — 그래서 '판정 없음'이 아니라 '전환 중' 표시로 읽는다.
  const srcText = t => ({ D1: '일봉 기준', W1: '주봉 기준(일봉 방향 없음)', Range: '일봉·주봉 박스', Transition: t.mapBias === 'Neutral' ? '일봉·주봉 전환·미확인' : '일봉·주봉 중 하나가 전환 중' })[t.mapBiasSource] || esc(t.mapBiasSource);
  const TST_KO = { STALE: '지연 — 다음 마감이 지남', UNAVAILABLE: '산출 불가(봉 공백·입력 없음)', MISSING: '첫 마감 전' };
  const TF_KO = { M15: '15분', H1: '1시간', H4: '4시간' };
  const dirCls = d => d === 'Up' ? 'up' : d === 'Down' ? 'down' : 'faint';
  const hasFacts = t => t.status === 'READY' || t.status === 'STALE';
  const freshest = T => T.filter(t => t.status === 'READY').sort((a, b) => (b.at || 0) - (a.at || 0))[0] || T.filter(t => t.status === 'STALE').sort((a, b) => (b.at || 0) - (a.at || 0))[0];
  const atrRoom = (v, side) => v == null ? `${side} 주요 구역 없음` : v === 0 ? `${side} 주요 구역에 맞닿음` : `${side} 주요 구역까지 ${v.toFixed(1)} ATR`;
  const roomsText = t => t.roomUp === 0 && t.roomDown === 0 ? '주요 구역 안' : `${atrRoom(t.roomUp, '위')} · ${atrRoom(t.roomDown, '아래')}`;
  // 브리핑 국면 칩: BTC 엔진 추세 + 롱숏비 포지셔닝(합산 점수 없음)
  function regimeChips() {
    const T = S.BTC.trend || [], src = freshest(T);
    const chips = T.map(t => `<span class="rg">BTC ${TF_KO[t.tf] || esc(t.tf)} <b class="${t.status === 'READY' ? dirCls(t.direction) : 'faint'}">${hasFacts(t) ? DIR_KO[t.direction] || esc(t.direction) : TST_KO[t.status] || esc(t.status)}</b></span>`);
    if (src) chips.push(`<span class="rg">지도 편향 <b class="${dirCls(src.mapBias)}">${BIAS_KO[src.mapBias] || '—'}</b><span class="faint">${srcText(src)}</span></span>`);
    if (!T.length) chips.push(`<span class="rg">엔진 추세 <b class="faint">${D.liveError ? '조회 실패' : 'readmodel 미수신'}</b></span>`);
    const L = S.BTC.live.lsr; if (L != null) chips.push(`<span class="rg">롱숏비 <b class="num">${L.toFixed(2)}</b><span class="faint">${L >= 2.5 ? '개인 롱 쏠림' : L <= 0.8 ? '개인 숏 쏠림' : '쏠림 작음'}</span></span>`);
    return chips.join('');
  }
  // ── 요약 문장 재료. 거리 = 현재가 대비 %와 1시간 ATR(14, 마감 봉) 배수. 구간 = 엔진 지도(readmodel 지도 축 VIEW 행). ──
  const atrH1 = s => { const t = nowOf(s), b = S[s].h1.filter(r => r[0] + 3600 <= t).slice(-200); return b.length > 15 ? atr(b, 14) : null; };
  const away = (s, from, to) => { const a = atrH1(s); return `${pct((to / from - 1) * 100)}${a ? ` · ${(Math.abs(to - from) / a).toFixed(1)} ATR` : ''}`; };
  // 숫자 뒤 조사: 마지막 숫자 읽기에 받침이 있으면(0 영·1 일·3 삼·6 육·7 칠·8 팔) 앞 형태(을·이), 없으면 뒤 형태(를·가)
  const josa = (num, withB, without) => /[013678]$/.test(String(num).replace(/[^0-9]/g, '')) ? withB : without;
  // 최근 4시간: 고점·저점이 엔진 1H 구간에 들어갔으면 언제·어느 구간이었고 지금까지 얼마나 움직였는지(더 최근 쪽 하나),
  // 그리고 지금 1H 구간 위치와 다음 1H 저항·지지까지 거리. 들어감 = 고점 ≥ 구간 아래 끝(저항) · 저점 ≤ 구간 위 끝(지지).
  function motion(s) {
    const p = last(s), t = nowOf(s), w = S[s].m1.filter(r => r[0] >= t - 4 * 3600), V = S[s].levels.filter(z => z.tf === 'H1');
    if (!w.length) return '최근 4시간 1분봉 없음';
    const hiBar = w.reduce((m, r) => r[2] > m[2] ? r : m), loBar = w.reduce((m, r) => r[3] < m[3] ? r : m);
    if (!V.length) return `최근 4시간 범위 ${fp(s, loBar[3])}–${fp(s, hiBar[2])} · 엔진 1H 구간 없음`;
    const ago = r => { const m = Math.max(1, Math.round((t - r[0] - 60) / 60)); return m >= 60 ? `${Math.floor(m / 60)}시간 ${m % 60}분 전` : `${m}분 전`; };
    const zr = z => `${fp(s, z.lo)}–${fp(s, z.hi)}`;
    const res = V.filter(z => z.lo > p && z.lo <= hiBar[2]).sort((a, b) => b.lo - a.lo)[0], sup = V.filter(z => z.hi < p && z.hi >= loBar[3]).sort((a, b) => a.hi - b.hi)[0];
    const inside = V.find(z => z.lo <= p && z.hi >= p), up = V.filter(z => z.lo > p).sort((a, b) => a.lo - b.lo)[0], dn = V.filter(z => z.hi < p).sort((a, b) => b.hi - a.hi)[0];
    const lvl = (z, name, edge, same) => !z ? `${name} 없음` : z === same ? `그 ${name}까지 ${away(s, p, edge(z))}` : `다음 ${name} ${zr(z)}(${away(s, p, edge(z))})`;
    const tail = same => [inside ? `지금 1H ${inside.blocking ? '차단 ' : ''}구간 ${zr(inside)} 안` : null, lvl(up, '1H 저항', z => z.lo, same), lvl(dn, '1H 지지', z => z.hi, same)].filter(Boolean).join(' · ');
    if (res && (!sup || hiBar[0] > loBar[0]))
      return `4시간 고점 ${fp(s, hiBar[2])}(${ago(hiBar)})${josa(fp(s, hiBar[2]), '이', '가')} 1H 저항 ${zr(res)}${hiBar[2] > res.hi ? `${josa(fp(s, res.hi), '을', '를')} 잠깐 넘은` : ' 안까지 들어간'} 뒤 ${pct((p / hiBar[2] - 1) * 100)} · ${tail(res)}`;
    if (sup)
      return `4시간 저점 ${fp(s, loBar[3])}(${ago(loBar)})${josa(fp(s, loBar[3]), '이', '가')} 1H 지지 ${zr(sup)}${loBar[3] < sup.lo ? `${josa(fp(s, sup.hi), '을', '를')} 잠깐 깬` : ' 안까지 들어간'} 뒤 ${pct((p / loBar[3] - 1) * 100)} · ${tail(sup)}`;
    return `최근 4시간 1H 구간 접촉 없음(범위 ${fp(s, loBar[3])}–${fp(s, hiBar[2])}) · ${tail(null)}`;
  }
  // BTC 옵션: 감마 노출, 감마 반전까지 거리, 내재 vs 30일 실현
  function optionsPhrase(s, p) {
    const O = D.opt; if (s !== 'BTC' || !O) return '';
    return `감마 노출 ${O.gex_total_m >= 0 ? '+' : '−'}${Math.abs(O.gex_total_m).toFixed(0)}M${O.flip ? ` · 감마 반전 ${fp(s, O.flip)}(${pct((O.flip / p - 1) * 100)}) ${p > O.flip ? '위 → 큰 움직임이 눌리는 쪽' : '아래 → 움직임이 커지는 쪽'}` : ''} · 내재변동성 ${O.dvol} ${O.dvol < O.rv30 ? '<' : '≥'} 30일 실현 ${O.rv30}${O.dvol < O.rv30 ? '(옵션이 쌈)' : ''}`;
  }
  // 요약 = 첫 줄(가격·엔진 구간까지 거리) + 단기·엔진·카드·옵션 줄
  function verdictHtml(s, head, em) {
    const p = last(s), opt = optionsPhrase(s, p);
    // 머리 줄 = 가격·변화만, 나머지는 이름 붙은 줄로(한 문단에 숫자를 몰지 않는다)
    return `<p class="vhead">${head}</p>
      <dl class="vgrid"><dt>단기</dt><dd>${motion(s)}</dd>${opt ? `<dt>옵션</dt><dd>${opt}</dd>` : ''}</dl>`;
  }
  function buildSynth(s) {
    const p = last(s);
    const sig = readSignals(s), toneCls = t => t == null || t === 0 ? 'muted' : t < 0 ? 'down' : 'up';
    // 행 = 신호 · 값 / 의미(두 줄). 누르면 그 신호의 근거·10-12 실측.
    const row = x => `<button class="cr" data-rule="${esc(x.name)}" title="${esc(`${x.name} · ${x.val} · ${x.mean}`)}"><span class="nm">${x.name}</span><span class="vl num">${x.val}</span><span class="dt ${toneCls(x.tone)}">${x.mean}</span></button>`;
    const block = (title, meta, body, cap) => `<section class="sb"><div class="pn-h"><b>${title}</b><span class="meta">${meta}</span></div>${body}${cap ? `<p class="cap">${cap}</p>` : ''}</section>`;
    $('#synth').innerHTML = `<div class="pn-h"><h2>${s} 지금 — 종합</h2><span><button class="btn ghost fold-btn" data-fold="data-synth-open" data-off="근거 보기" data-on="근거 접기">${document.documentElement.hasAttribute('data-synth-open') ? '근거 접기' : '근거 보기'}</button></span></div>
      <div class="verdict" style="font-size:16px">${verdictHtml(s, `<b class="num">${fp(s, p)}</b> · 1시간 ${pct(change(s, 1))} · 24시간 ${pct(change(s, 24))}`)}</div>
      <div class="row3 synth3">
        ${block('포지셔닝', '미검증', sig.filter(x => x.use === '포지셔닝').map(row).join('') || '<p class="faint">입력 없음</p>', '')}
        ${block('맥락', '판단에 안 씀', sig.filter(x => x.use === '맥락').map(row).join(''), '')}</div>`;
  }
  const dlg = () => $('#dlg');
  function openDlg(html, wide) { dlg().classList.toggle('wide', !!wide); dlg().innerHTML = html; if (!dlg().open) dlg().showModal(); }
  // 해석 규칙 표(종합 칸 '해석 규칙' 버튼) · 신호 하나의 근거(종합 칸 각 행). 행 대화상자는 지금 값과 지평별 점수 기여를 같이 보여 준다.
  const ruleRow = r => `<tr><td class="l">${r[0]}</td><td class="l">${USE_KO[r[1]] || r[1]}</td><td class="l faint" style="white-space:normal">${r[2]}</td><td class="l faint" style="white-space:normal">${r[3]}</td><td class="l" style="white-space:normal">${r[4]}</td><td class="l faint" style="white-space:normal">${r[5] || '—'}</td></tr>`;
  const rulesDialog = () => `<div class="pn-h"><h2>해석 규칙 · 10-12 예측력 조사 반영</h2><button class="btn" data-close="1">닫기</button></div>
    <p class="faint" style="font-size:12.5px">단일 가중평균 점수와 롱/숏 우세 라벨을 없앴습니다. 10-12 조사(RESEARCH 2022-08~2025-03 · BTC·ETH·SOL·XRP · 30일 블록 부트스트랩, <code>pipeline/results/session_20261012_signal_predictiveness.md</code>)에서 데스크 방향대로 맞는 신호는 사전 기준을 하나도 넘지 못했고, 넘은 것은 모두 부호 반대(4시간 급변 뒤 되돌림)였으며 크기도 왕복 비용보다 작았습니다. 그래서 ① 엔진 추세 사실은 설명용으로 그대로, ② 롱숏비 역발상만 포지셔닝(미검증)으로, ③ 나머지는 가중 0 맥락으로 보여 줍니다. IC = 선행 수익과의 순위상관(+ = 데스크가 쓰는 방향대로 맞음).</p>
    <p class="faint" style="font-size:12.5px">엔진 추세 사실 = readmodel 지도 축 TREND 행 — 1H·4H 레인의 마지막 마감 관측: 방향(EMA20/50 순서 · 기울기 · 확정 스윙 패턴이 모두 같을 때만 상승/하락), 건강도, 성숙도, 전환 위험, 지도 편향(D1 → W1). 실측: 1H 방향 4h −0.027(부호 반대), 지도 편향 1d −0.042 · 3d −0.072(이 창, 앞 구간은 +), 건강도·성숙도 구분 미검출.</p>
    <div class="tbl-wrap"><table class="t"><thead><tr><th class="l">신호</th><th class="l">쓰임</th><th class="l">표시 규칙</th><th class="l">근거(문헌·관행)</th><th class="l">10-12 실측</th><th class="l">확인 사항</th></tr></thead><tbody>${RULES.map(ruleRow).join('')}</tbody></table></div>`;
  function ruleDialog(name, s) {
    const r = RULES.find(x => x[0] === name); if (!r) return null;
    const x = readSignals(s).find(v => v.name === name), dd = v => `<dd style="text-align:left">${v}</dd>`;
    return `<div class="pn-h"><h2>${esc(r[0])}</h2><button class="btn" data-close="1">닫기</button></div>
      <dl class="kv" style="grid-template-columns:96px 1fr"><dt>지금 (${s})</dt>${dd(x ? esc(`${x.val} · ${x.mean}`) : '이번 계산에 없음 — 입력 없음')}<dt>쓰임</dt>${dd(USE_KO[r[1]] || r[1])}<dt>표시 규칙</dt>${dd(r[2])}<dt>근거</dt>${dd(r[3])}<dt>10-12 실측</dt>${dd(r[4])}${r[5] ? `<dt>확인 사항</dt>${dd(r[5])}` : ''}</dl>`;
  }
  document.addEventListener('click', e => {
    if (e.target.closest('[data-close]')) dlg().close();
    if (e.target.closest('#rulesBtn')) openDlg(rulesDialog(), true);
    const cb = e.target.closest('[data-rule]'); if (cb) { const html = ruleDialog(cb.dataset.rule, obsSym); if (html) openDlg(html); }
  });
  dlg().addEventListener('click', e => { if (e.target === dlg()) dlg().close(); });

  // ── 자동매매: 섀도우 엔진(지지 눌림 ZONE3-SP v1) — 요약 줄 · 성과 · 종목별 지금 · 포지션 · 대기 주문 · 청산 내역 · 위험 ──
  function buildTrade() {
    const eq = capEquity(), ce = engClosedEq(), un = engUnreal(), bk = engBook(), md = engModel(), init = engInit(), ps = positions().map(posView), od = openOrders();
    const cl = engClosed(), cur = engCurve(), tl = md && md.tally, rule = (md && md.rule) || {};
    const held = sec => { if (!sec) return '—'; const h = sec / 3600; return h < 48 ? `${h.toFixed(h < 10 ? 1 : 0)}시간` : `${(h / 24).toFixed(1)}일`; };
    const rTxt = v => v == null ? '<span class="faint">—</span>' : `<span class="${cls(v)}">${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)}R</span>`;
    const ageMin = md ? (Date.now() / 1000 - md.at) / 60 : null;
    $('#tradeChips').innerHTML = `<span class="rg">평가금 <b class="num">${usd(eq)}</b></span><span class="rg">실현 손익 <b class="num ${ce == null ? 'faint' : cls(ce - init)}">${usd(ce == null ? null : ce - init)}</b></span><span class="rg">미실현 <b class="num ${un == null ? 'faint' : cls(un)}">${usd(un)}</b></span><span class="rg">포지션 <b class="num">${ps.length}</b>${replayOpen().length ? ` <span class="faint">· 재생 ${replayOpen().length}</span>` : ''}</span><span class="rg">대기 주문 <b class="num">${od.length}</b></span><span class="rg"><span class="dot ${ageMin != null && ageMin < 15 ? 'live' : 'warn'}"></span>엔진 <b>${ageMin == null ? '결과 없음' : `${Math.round(ageMin)}분 전 계산`}</b></span>`;
    const tab = (k, t) => { const b = $(`#tTabs [data-t="${k}"]`); if (b) b.textContent = t; };
    const nRp = replayOpen().length;
    tab('pos', `포지션 ${ps.length}${nRp ? ` · 재생 ${nRp}` : ''}`); tab('ord', `대기 주문 ${od.length}`); tab('closed', `청산 내역 ${tl ? tl.n : cl.length}`);
    // 성과: 엔진 시작 뒤 끝난 거래만(판정 표본). 재생(기준일 뒤 같은 규칙)은 규칙을 고를 때 본 구간이라 참고로만.
    if (tl) {
      const rp = md.replay, prs = md.pass_rules || {};
      const vdT = v => v == null ? '' : v === '통과' ? '<span class="okc">통과</span>' : v === '불합격' ? '<span class="badc">불합격</span>' : esc(v);
      const row = (nm, x, acct) => { const n = x.n || 0, w = Math.round((x.win || 0) * n);
        return `<tr><td class="l">${nm}</td><td class="num">${n}</td><td class="num">${n ? w : '—'}</td><td class="num">${n ? n - w : '—'}</td><td class="num">${n ? (w / n * 100).toFixed(0) + '%' : '—'}</td><td class="num">${rTxt(x.avg_r)}</td><td class="num">${x.t == null ? '—' : (x.t < 0 ? '−' : '') + Math.abs(x.t).toFixed(2)}</td><td class="num ${acct ? cls(x.ret) : ''}">${acct ? pct(x.ret * 100) : '—'}</td><td class="num">${acct && n ? (x.dd_closed_basis * 100).toFixed(1) + '%' : '—'}</td><td>${acct ? '' : vdT(x.verdict)}</td></tr>`; };
      $('#perfBox').innerHTML = `<div class="tbl-wrap"><table class="t"><thead><tr><th class="l">전략</th><th>끝난 거래</th><th>승</th><th>패</th><th>승률</th><th>평균 R</th><th>t</th><th>계좌</th><th>최대 낙폭</th><th>판정</th></tr></thead><tbody>${row('BTC 묶음 계좌', tl, true)}${Object.entries(tl.by || {}).map(([k, v]) => row(k, v, false)).join('')}</tbody></table></div>
        <p class="faint" style="font-size:12.5px;margin-top:8px">계좌 시작 ${kst(md.started_at)} 뒤 끝난 거래만 셉니다 · 판정(전략별) = ${Object.entries(prs).map(([k, p]) => `${k} ${p.min_n}건`).join(' · ')} 이상 · 평균 R &gt; 0 · t ≥ 2${rp ? ` · 참고: ${kday(Date.parse(md.anchor) / 1000)}부터 같은 크기 재생 ${rp.n}건 ${pct((rp.equity - 1) * 100)} · 낙폭 ${(rp.dd_closed_basis * 100).toFixed(0)}% (규칙을 고를 때 본 구간 — 판정 아님)` : ''}</p>`;
    } else $('#perfBox').innerHTML = `<p class="faint">${engMissing()}</p>`;
    // 종목별 지금: 열린 묶음(최대 3) → 손절선까지 거리 · 대기 지정가 → 지정가까지 거리 · 둘 다 없으면 규칙이 막은 이유
    $('#symNow tbody').innerHTML = !bk ? `<tr><td colspan="5" class="faint">${engMissing()}</td></tr>` : ENG_SYMS.map(s => {
      const os = ps.filter(p => p.s === s), ws = od.filter(o => o.sym === s), rs0 = replayOpen().filter(r => r.sym === s), px = S[s] ? last(s) : null;
      const byS = (xs, f) => ['돌파', '지지', '신저가'].map(st => { const y = xs.filter(x => x.strat === st); return y.length ? f(st, y) : ''; }).filter(Boolean).join(' · ');
      const rpTxt = rs0.length ? byS(rs0, (st, y) => `${st} 재생 ${y.length} ${rTxt(y.reduce((a, x) => a + (x.r || 0), 0))}(계좌 밖)`) : '';
      if (os.length) { const p = os[0], rs = os.reduce((a, x) => a + (x.rNow || 0), 0); return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="l">${byS(os, (st, y) => `${st} 진행 ${y.length} ${rTxt(y.reduce((a, x) => a + (x.rNow || 0), 0))}`)}${os.some(x => x.be) ? ' · 본전 이상' : ''}${rpTxt ? ' · ' + rpTxt : ''}${ws.length ? ' · ' + byS(ws, (st, y) => `${st} 대기 ${y.length}`) : ''}</td><td class="num">${fp(s, p.stop)} <span class="faint">손절선</span></td><td class="num muted">${p.stop && px ? pct((p.stop / px - 1) * 100) : '—'}</td><td class="num muted">${os.reduce((a, x) => a + (x.riskPct || 0), 0).toFixed(1)}%</td></tr>`; }
      if (rs0.length) { const r0 = rs0[0]; return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="l">${rpTxt}${ws.length ? ` · 대기 ${ws.length}` : ''}</td><td class="num">${fp(s, r0.stop_now)} <span class="faint">손절선</span></td><td class="num muted">${r0.stop_now && px ? pct((r0.stop_now / px - 1) * 100) : '—'}</td><td class="num muted">—</td></tr>`; }
      if (ws.length) { const w = ws[ws.length - 1]; return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="l">${byS(ws, (st, y) => `${st} 대기 ${y.length}`)} · ${kst(w.t_expire)}까지</td><td class="num">${fp(s, w.px)} <span class="faint">${w.cancel_side === '아래' ? '넘으면' : '닿으면'} ${w.side === '숏' ? '매도' : '매수'}</span></td><td class="num muted">${w.px && px ? pct((w.px / px - 1) * 100) : '—'}</td><td class="num muted">${w.risk_pct.toFixed(1)}%</td></tr>`; }
      return `<tr class="click" data-sym="${s}"><td><b>${s}</b></td><td class="l faint" colspan="4">대기 주문 없음 — 지지: ${esc(engWhy(s) || '이유 미기록')} · 돌파: 다음 4시간 마감에 상자 계산 · 숏: ${esc((md && md.t20_now && md.t20_now.reason) || '이유 미기록')}</td></tr>`;
    }).join('');
    const rpFull = replayOpen().map(r => `<tr class="click" data-sym="${r.sym}"><td><b>${r.sym}</b> ${stTag(r.strat)} <span class="side ${r.side === '숏' ? 'short' : 'long'}">${r.side === '숏' ? '숏' : '롱'}</span> ${rpTag}</td><td class="num">${fp(r.sym, r.mark_px)}<div class="faint" style="font-size:12px">${fp(r.sym, r.entry)}</div></td><td class="faint" colspan="2">엔진 시작 전 체결 — 계좌 손익에 안 셈 · ${rTxt(r.r)}</td><td class="num muted">${fp(r.sym, r.stop_now)}<div class="faint" style="font-size:12px">${r.breakeven ? '본전 이상' : '첫 손절 ' + fp(r.sym, r.stop0)}</div></td><td class="faint">—</td><td class="faint">—</td><td class="muted">${kst(r.t_fill)}</td></tr>`).join('');
    $('#posFull tbody').innerHTML = ps.length || rpFull ? ps.map(p => `<tr class="click" data-sym="${p.s}"><td><b>${p.s}</b> ${sideTag(p)}</td><td class="num">${fp(p.s, p.cur)}<div class="faint" style="font-size:12px">${fp(p.s, p.entry)}</div></td><td class="num muted">${p.qty == null ? '—' : p.qty.toLocaleString('en-US', { maximumFractionDigits: 4 })} · ${p.notional == null ? '—' : '$' + Math.round(p.notional).toLocaleString('en-US')}</td><td class="num ${p.pnl == null ? 'faint' : cls(p.pnl)}">${usd(p.pnl)}<div style="font-size:12px">${rTxt(p.rNow)}</div></td><td class="num muted">${fp(p.s, p.stop)}<div class="faint" style="font-size:12px">${p.be ? '본전 이상' : '첫 손절 ' + fp(p.s, p.stop0)}</div></td><td class="num muted">${p.riskPct == null ? '—' : p.riskPct.toFixed(1) + '%'} · ${usd(p.riskMoney)}</td><td class="num muted">${usd(p.margin)}${p.adds ? `<div class="faint" style="font-size:12px">불타기 ${p.adds}회</div>` : ''}</td><td class="muted">${p.opened ? kst(p.opened / 1e6) : '—'}</td></tr>`).join('') + rpFull
      : `<tr><td colspan="8" class="faint">${bk ? `열린 포지션 없음 — 대기 주문 ${od.length}건` : engMissing()}</td></tr>`;
    $('#ordBody').innerHTML = od.length ? od.slice().sort((a, b) => b.t_arm - a.t_arm).map(o => `<tr><td class="num">${kst(o.t_arm)}</td><td><b>${o.sym}</b> <span class="side ${o.side === '숏' ? 'short' : 'long'}">${o.side === '숏' ? '숏' : '롱'}</span></td><td class="l">${o.kind}${o.liq_skip ? ' <span class="warnc">손절폭이 강제청산 거리 안 — 체결돼도 건너뜀</span>' : ''}</td><td class="num">${fp(o.sym, o.px)}</td><td class="num muted">${fp(o.sym, o.cancel)} <span class="faint">${o.cancel_side}</span></td><td class="num muted">${fp(o.sym, o.stop0)}</td><td class="num muted">${o.risk_pct.toFixed(1)}%</td><td class="num muted">${kst(o.t_expire)}</td></tr>`).join('')
      : `<tr><td colspan="8" class="faint">${bk ? '대기 주문 없음' : engMissing()}</td></tr>`;
    $('#closedBody').innerHTML = cl.length ? cl.map(f => `<tr><td class="num">${kst(f.t)} <b style="font-family:var(--f-sans)">${f.sym}</b></td><td class="l">${stTag(f.strat)} ${esc(f.why)}</td><td class="num muted">${fp(f.sym, f.entry)} → ${fp(f.sym, f.px)}</td><td class="num">${rTxt(f.r)}</td><td class="num ${cls(f.pnl)}">${usd(f.pnl)}</td><td class="num muted">${held(f.t - f.t_fill)}</td><td class="num muted">${usd(f.margin)}</td></tr>`).join('')
      : `<tr><td colspan="7" class="faint">${bk ? '엔진 시작 뒤 끝난 거래 없음' : engMissing()}</td></tr>`;
    const expo = ps.reduce((a, p) => a + (p.notional ?? 0), 0), mg = ps.reduce((a, p) => a + (p.margin ?? 0), 0);
    const dEnd = bk && bk.data_end ? Math.min(...Object.values(bk.data_end)) : null;
    $('#riskGates').innerHTML = !md ? gates([['warn', '엔진', engMissing()]]) : gates([[ageMin < 15 ? 'ok' : 'warn', '엔진', `${Math.round(ageMin)}분 전 계산 · 1분봉 ${dEnd ? kst(dEnd) : '—'}까지 · 5분마다`],
      ['ok', '노출', ps.length ? `${['long', 'short'].map(sd => { const x = ps.filter(p => p.side === sd).reduce((a, p) => a + (p.notional ?? 0), 0); return x ? `${sd === 'long' ? '롱' : '숏'} $${Math.round(x).toLocaleString('en-US')}` : ''; }).filter(Boolean).join(' · ')} · 평가금의 ${eq ? (expo / eq * 100).toFixed(0) : '—'}% · 증거금 ${usd(mg)}` : '열린 포지션 없음'],
      ['ok', '크기 규칙', `BTC만 · 배율 ${rule.leverage || '—'}배 고정 · 진입마다 증거금 = 계좌의 ${((rule.margin_frac || 0) * 100).toFixed(0)}% · 전략마다 한 번에 ${rule.stack || '—'}건 · 손절폭 ${((rule.liq_dist || 0) * 100).toFixed(1)}% 이상(강제청산 거리) 건너뜀 · 펀딩 반영${md.funding && md.funding.stale ? ' · <span class="warnc">펀딩 자료 늦음</span>' : ''}`],
      ['ok', '돌파 롱', '4시간 마감마다 직전 12봉 상자 위 + 0.1 ATR 역지정가 3일 · 손절 = 상자 중간 · +1R에 손절을 진입가 + 0.3 %로 → 4시간 스윙 저점 추적 · 스윙 저점이 오를 때마다 절반씩 2번 불타기'],
      ['ok', '지지 눌림 롱', '상승 장세(일봉 EMA50 위 · 4시간 추세 +1)에서 가장 가까운 주요 지지 위로 천천히 내려오면 지지 상단 지정가 24시간 · 손절 = 지지 하단 − 1 ATR(1시간) · +2R에 손절을 평단 + 0.3 %로 → 4시간 스윙 저점 추적'],
      ['ok', '20일 신저가 숏', '하락장(일봉 종가 < EMA200)에서 일봉 종가가 직전 20일 최저가를 깨면 숏 · 손절 = 진입가 + 2 ATR(일봉 20) · 직전 10일 최고가에 닿으면 청산 · 본절 없음'],
      ['ok', '청산 공통', '고정 익절 없음 · 최대 30일(돌파 · 지지) · 10-30 00:00 KST 전 체결은 이전 규칙(+1R에 진입가 본절)'],
      ['ok', '제외', `BTC 1년 고점 대비 −${Math.abs((rule.btc_ath_min || 0) * 100).toFixed(1)}% 이하 · 자기 30일 저점 대비 +${((rule.rally30_max || 0) * 100).toFixed(1)}% 초과 급등`]]);
  }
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
    $('#pkgMeta').innerHTML = `${b.title}`;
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
    const cards = rmRows('cardbook').filter(r => r.kind === 'SUMMARY' && (r.package_id || '') === b.id).length, c = D.control || {};
    $('#pkgConn').innerHTML = gates([[activeOf(b.id) ? 'live' : 'off', '상주 엔진', activeOf(b.id) ? `활성 ${activeOf(b.id)} · 권한 ${c.autotrade_on ? '진입 허용' : '진입 차단'} · 지금 카드 ${cards}` : '활성 레지스트리에 없음'], ['ok', '관찰 화면', '원래 패키지 판본에 묶인 엔진 카드·단계·평가 표시'], ['off', '백테스트', '실행 기록 연결 대기'], ['off', '활성화·교체', '커맨더 경유 · 대표님 승인 · 데스크는 읽기 전용']]);
    $('#rcpMeta').innerHTML = rc ? `${rc.id} ${rc.version} · 조건 ${rc.conditions.length}개` : '';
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
    KILL_FLATTEN: '킬 청산', EMERGENCY: '비상 청산', TRAIL_STOP: '추적 익절', MARGIN: '증거금', SCOUT_UNCONFIRMED: '정찰 미확인', PYRAMID_RETEST_FAIL: '불타기 재시험 실패', HTF_REVERSAL: '상위 TF 반전', THESIS: '논지 소멸', CHECKPOINT: '점검 청산' };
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
        c.addLineSeries({ color: '#d97757', lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }).setData(pts); }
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
        <label class="faint" style="font-size:12.5px">레지스트리</label><div class="seg" id="btReg"><button data-reg="draft" aria-pressed="true">초안(메이저 1.0.12)</button><button data-reg="operating">운영</button></div>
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
      $('#sysChips').innerHTML = `<span class="rg"><span class="dot ${c.runtime_live ? 'live' : 'bad'}"></span>엔진 <b>${c.runtime_live ? '응답 있음' : '응답 없음'}</b></span><span class="rg"><span class="dot ${D.liveError ? 'warn' : 'ok'}"></span>판단 조회 <b>${D.liveError ? '실패' : '응답 확인'}</b></span><span class="rg"><span class="dot ${bookLive ? 'ok' : 'warn'}"></span>오더북 <b>${bookLive ? '실시간' : '연결 안 됨'}</b></span>${st ? `<span class="rg">저장 <b>${st.watermark} · 여유 ${(Number(st.free_bytes) / 1e9).toFixed(0)}GB</b></span>` : ''}<span class="rg"><span class="dot ${w.length ? 'warn' : 'ok'}"></span>경고 <b>${w.length}</b></span>${w.length ? `<span class="faint" style="font-size:12.5px">${w.join(' · ')}</span>` : ''}`; }
    const ax = Object.entries(D.rm).map(([k, v]) => [k, v]), st = s => s === 'READY' ? 'ok' : s === 'EMPTY' ? 'off' : 'warn';
    const AXK = { assets: '시세·봉', map: '엔진 지도', derivs: '파생·청산맵', interpretation: '해석(거시·심리)', capital: '자본', campaigns: '캠페인', orders: '주문', cardbook: '카드', whynot: '퍼널', health: '건강', capability: '기능' };
    $('#freshTable tbody').innerHTML = ax.map(([k, v]) => `<tr><td>${AXK[k] || k}</td><td class="num muted">${ago(v.as_of)}</td><td class="faint">엔진 컷(1분)</td><td><span class="dot ${st(v.state)}" style="margin-right:6px"></span>${({ READY: '정상', EMPTY: '비어 있음' })[v.state] || v.state || (v.error ? '읽기 실패' : '—')}${v.total != null ? ` · ${v.total}행` : ''}</td></tr>`).join('')
      + `<tr><td>데스크 피드</td><td class="num muted">${ago(D.feedAt * 1e6)}</td><td class="faint">5분</td><td><span class="dot ${Date.now() / 1000 - D.feedAt < 900 ? 'ok' : 'warn'}" style="margin-right:6px"></span>${Date.now() / 1000 - D.feedAt < 900 ? '정상' : '늦음'}</td></tr>`
      + SYMS.map(s => `<tr><td>${s} 레이크 1분봉</td><td class="num muted">${kst(S[s].lakeEnd)}</td><td class="faint">봉인 주기</td><td class="faint">이후 구간은 공개 시세로 보충</td></tr>`).join('');
    const H = rmRows('health'), sv = [];
    H.forEach(r => { const KO = { RUNTIME: '상주 엔진', STORAGE: '저장', LEDGER_WAL: '원장 WAL', CONTROL_INBOX: '운영자 inbox', CHECKPOINT: '체크포인트', PROJECTION: '읽기 모델 게시', TRANSPORT_WORKER: '수집 워커', ACTIVE_PACKAGE: '활성 패키지', LEDGER_QUEUE: '원장 대기열' };
      const bad = BAD_STATES.includes(r.state); let v = codeKo(r.reason || r.value || r.state || '');
      if (r.kind === 'RETENTION_AUDIT') v = r.state ? codeKo(r.state) : '기록됨';
      if (r.kind === 'STORAGE') v = `여유 ${(Number(r.free_bytes) / 1e9).toFixed(0)}GB · 사용 ${(Number(r.used_bytes) / 1e9).toFixed(1)}GB / 상한 ${(Number(r.cap_bytes) / 1e9).toFixed(0)}GB · ${r.watermark}`;
      if (r.kind === 'RUNTIME') v = `${r.authority_mode === 'Entries' ? '진입 차단' : codeKo(r.authority_mode)} · 킬 세대 ${r.kill_epoch} · ${ago(r.heartbeat_us)}`;
      if (r.kind === 'TRANSPORT_WORKER') v = `${r.value} · ${ago(r.source_received_at_us)}`;
      if (r.kind === 'CHECKPOINT') v = r.used_bytes == null ? '실제 게시 용량 미확인' : `${(Number(r.used_bytes) / 1048576).toFixed(2)}MiB · 경보 기준 ${(Number(r.cap_bytes) / 1048576).toFixed(0)}MiB${r.state === 'SIZE_ALERT' ? ' · 크기 초과' : ''} · ${ago(r.observed_at_us)}`;
      sv.push([bad ? 'warn' : r.kind === 'RUNTIME' ? 'live' : 'ok', KO[r.kind] || codeKo(r.kind), v]); });
    // 수집 워커는 한 줄로 묶고(이상 있는 것만 따로), 이름은 접어 둔다
    const wk = sv.filter(x => x[1] === '수집 워커'), wkBad = wk.filter(x => x[0] === 'warn'), rest = sv.filter(x => x[1] !== '수집 워커');
    if (wk.length) rest.push([wkBad.length ? 'warn' : 'ok', `수집 워커 ${wk.length}개`, wkBad.length ? `${wkBad.length}개 이상` : `전부 정상 · ${wk[0][2].split(' · ').pop()}`]);
    $('#services').innerHTML = gates(rest) + (wk.length ? `<details class="why" style="margin-top:6px"><summary>수집 워커 목록</summary><p>${wk.map(x => esc(x[2])).join('<br>')}</p></details>` : '') + gates(rmRows('capability').filter(r => r.state !== 'Ready').map(r => ['warn', `${r.symbol || ''} ${codeKo(r.capability)}`, `${codeKo(r.state)}${r.reason ? ' · ' + codeKo(r.reason) : ''}`]));
  }
  // ── 기록: 엔진 상태 기록(health) · 섀도우 엔진 사건. 리플레이 = 최근 24시간 BTC 1분봉 + 엔진 지도 ──
  let tlK = 'all';
  function timelineRows() {
    const out = [];
    rmRows('health').forEach(r => { const t = r.heartbeat_us || r.observed_at_us || r.last_success_us || r.as_of_us; if (t) out.push([BAD_STATES.includes(r.state) ? 'warn' : 'eng', t, `${r.kind}${r.reason ? ' · ' + r.reason : ''}${r.state ? ' · ' + r.state : ''}`]); });
    // 섀도우 엔진 사건: 대기 지정가 · 엔진 시작 뒤 체결·청산(지난 사건 전체는 원장 data/runtime_v3/zone3_sp/ledger.jsonl)
    openOrders().forEach(o => out.push(['card', o.t_arm * 1e6, `${o.sym} ${o.strat} 대기 · ${fp(o.sym, o.px)} ${o.cancel_side === '아래' ? '넘으면' : '닿으면'} ${o.side === '숏' ? '매도' : '매수'}`]));
    (engBook()?.fills || []).forEach(f => out.push(['card', f.t * 1e6, engFill(f)]));
    if (D.control) out.push(['op', Date.now() * 1000, `현재 권한: ${D.control.autotrade_on ? '자동매매 켜짐' : '자동매매 꺼짐(진입 차단)'}${D.control.kill_flatten ? ' · 킬 켜짐' : ''}`]);
    return out.sort((a, b) => b[1] - a[1]);
  }
  const drawTL = () => { const rows = timelineRows().filter(x => tlK === 'all' || x[0] === tlK); $('#timeline').innerHTML = rows.length ? rows.slice(0, 60).map(([k, t, x]) => `<div><span><span class="dot ${k === 'warn' ? 'warn' : k === 'card' ? 'off' : 'ok'}" style="margin-right:8px"></span>${x}</span><span class="num faint">${kst(t / 1e6)}</span></div>`).join('') : '<p class="faint">기록 없음</p>'; };
  $('#tlSeg').addEventListener('click', e => { const b = e.target.closest('[data-k]'); if (!b) return; tlK = b.dataset.k; $$('#tlSeg button').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawTL(); });
  function buildLog() {
    PD = 1; const ch = LightweightCharts.createChart($('#rpChart'), chartOpts(340)), cs = ch.addCandlestickSeries(candleOpts()), bars = S.BTC.m1.slice(-1440);
    const draw = k => { const sub = bars.slice(0, k + 1), t = sub[sub.length - 1]; cs.setData(toC(sub));
      ch.timeScale().setVisibleLogicalRange({ from: sub.length - 240, to: sub.length + 4 }); $('#rpTime').textContent = kst(t[0]);
      $('#rpState').textContent = ''; };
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
      return `<rect x="${x}" y="${z >= 0 ? 75 - z * 20 : 75}" width="22" height="${Math.abs(z) * 20}" fill="${css('--vio')}" opacity="0.7"/><rect x="${x + 26}" y="${rv >= 0 ? 75 - rv / maxR * 60 : 75}" width="22" height="${Math.abs(rv) / maxR * 60}" fill="${rv >= 0 ? css('--up') : css('--down')}"/><text x="${x + 24}" y="146" fill="${css('--ink3')}" font-size="10" text-anchor="middle" font-family="JetBrains Mono">${r.date.slice(2, 7)}</text>`; }).join('')}<text x="636" y="12" fill="${css('--ink3')}" font-size="11" text-anchor="end" font-family="Noto Sans KR">보라 = 놀람 z · 빨강/파랑 = BTC 24시간</text></svg>`;
    openDlg(`<div class="pn-h"><h2>${KN[kind]}</h2><button class="btn" data-close="1">닫기</button></div>${head}
      <div class="pn"><div class="pn-h"><h2>지난 ${rows.length}번</h2><span class="meta">실제 = 발표일 최초 값 · 예상 = 예측시장 내재</span></div>${chart}
      <div class="tbl-wrap"><table class="t"><thead><tr><th>발표</th><th>예상</th><th>실제</th><th>놀람 z</th><th class="l">해석</th><th>BTC 1시간</th><th>4시간</th><th>24시간</th></tr></thead><tbody>${rows.slice().reverse().map(r => `<tr><td class="num">${r.date}</td><td class="num">${fmtv(r.implied)}</td><td class="num">${fmtv(r.actual)}</td><td class="num">${r.z == null ? '—' : r.z.toFixed(2)}</td><td class="l">${dirKo(r.dir)}</td>${(r.react || [null, null, null]).map(v => `<td class="num ${v == null ? 'faint' : cls(v)}">${pct(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      <p class="faint" style="font-size:12px">해석 규칙 = 물가·금리 놀람 z &gt; +0.5 숏 우호 · &lt; −0.5 롱 우호, 고용은 혼재(레이크 macro_surprise 규칙과 같음). 놀람 z = (실제 − 예상) ÷ 이전 놀람들의 표준편차. 놀람 z·해석은 레이크 macro_surprise 값 그대로(2026-10-07 FOMC·고용 예상치 단위 원본 수정).</p></div>`);
  }
  const PANEL = makePanels({ $, $$, D, S, SYMS, esc, fp, pct, cls, kst, css, last, change, readSignals, motion, hasFacts, freshest, roomsText, TST_KO, DIR_KO, HEALTH_KO, MAT_KO, HAZ_KO, BIAS_KO, srcText, TFT,
    getBook: () => book, obsSym: () => obsSym, KN, consText, eventPopup, onSigScope: () => buildSigPanel(), fillSigToggles: () => fillSigToggles(), openDlg: (h, w) => openDlg(h, w), EYE, GEAR });
  function buildTrendPanel(s) { PANEL.trend(s); }
  function buildLiqPanel(s) { PANEL.liq(s); }
  function buildFundHeat() { PANEL.fundHeat(); }
  function buildEvPanel() { PANEL.events(); PANEL.news(obsSym); }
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
    const md = engModel(), age = md ? (Date.now() / 1000 - md.at) / 60 : null;
    const lines = [['엔진', md ? `섀도우 지지 눌림 · ${Math.round(age)}분 전 계산 · 열린 거래 ${positions().length} · 대기 주문 ${openOrders().length} · 엔진 시작 뒤 청산 ${md.tally.n}건` : engMissing(), age != null && age < 15 ? 'ok' : 'warn'],
      ['시세', `1분봉 ${SYMS.length}종 · 마지막 ${kst(S.BTC.m1[S.BTC.m1.length - 1][0])}`, 'ok'], ['지도', `엔진 지도 ${mapN}/5 · 4H 구간 ${SYMS.reduce((a, s) => a + S[s].levels.filter(z => z.tf === 'H4').length, 0)} · 1H ${SYMS.reduce((a, s) => a + S[s].levels.filter(z => z.tf === 'H1').length, 0)}`, mapN < 5 ? 'warn' : 'ok'],
      ['피드', `${Math.round(feedAge / 60)}분 전 · 옵션 ${D.opt ? D.opt.n + '종목' : '없음'} · 다음 ${M && M.up[0] ? KN[M.up[0].kind] : '—'}`, feedAge < 900 ? 'ok' : 'warn']];
    $('#bootLines').innerHTML = lines.map(([k, v, tone]) => `<li class="bl tone-${tone}"><span class="mk">${tone === 'ok' ? '✓' : '⚠'}</span><span class="lb">${k}</span><span class="vl">${v}</span></li>`).join('');
    let frameId = 0, staticDelay = 0, ended = false;
    const done = () => {
      if (ended) return;
      ended = true; cancelAnimationFrame(frameId); clearTimeout(staticDelay);
      removeEventListener('keydown', done); root.removeEventListener('pointerdown', done);
      root.classList.add('gone'); setTimeout(() => root.remove(), 700);
    };
    addEventListener('keydown', done); root.addEventListener('pointerdown', done);
    if (reduce || innerWidth < 2 || innerHeight < 2) {  // a hidden or background tab has no size: show the static splash instead of failing startup
      $('#splSub').textContent = SUB; root.querySelectorAll('.bl').forEach(l => l.classList.add('on')); staticDelay = setTimeout(done, 700); return; }
    const cv = $('#splCanvas'), ctx = cv.getContext('2d'), dpr = Math.min(2, devicePixelRatio || 1), W = innerWidth, Hh = innerHeight; cv.width = W * dpr; cv.height = Hh * dpr; cv.style.width = W + 'px'; cv.style.height = Hh + 'px'; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const off = document.createElement('canvas'), fs = Math.min(W * 0.16, Hh * 0.2); off.width = W; off.height = fs * 1.4; const oc = off.getContext('2d'); oc.font = `700 ${fs}px "JetBrains Mono", monospace`; oc.textAlign = 'center'; oc.textBaseline = 'middle'; oc.fillStyle = '#fff'; oc.fillText('CRYPTO', W / 2, fs * 0.7);
    const data = oc.getImageData(0, 0, W, off.height).data, pts = [], pitch = Math.max(3, fs / 26), oy = Hh * 0.38 - fs * 0.7;
    for (let y = 0, row = 0; y < off.height; y += pitch * 0.866, row++) for (let x = row % 2 ? pitch / 2 : 0; x < W; x += pitch) if (data[((y | 0) * W + (x | 0)) * 4 + 3] > 128) pts.push([x, y + oy]);
    const P = pts.map(([hx, hy]) => { const a = Math.random() * Math.PI * 2, r = Math.max(W, Hh) * (0.5 + Math.random() * 0.4); return { hx, hy, x: W / 2 + Math.cos(a) * r, y: Hh * 0.4 + Math.sin(a) * r * 0.6, vx: 0, vy: 0 }; });
    $('#splText').style.top = (oy + fs * 1.35) + 'px';
    const COL = ['#f4e3bf', '#ecc77b', '#d97757', '#c98a2e'];
    const frame = now => { if (ended) return; const el = now - t0; ctx.clearRect(0, 0, W, Hh);
      P.forEach(p => { p.vx = (p.vx + (p.hx - p.x) * 0.045) * 0.82; p.vy = (p.vy + (p.hy - p.y) * 0.045) * 0.82; p.x += p.vx; p.y += p.vy; const sp = Math.min(3, Math.hypot(p.vx, p.vy) / 4 | 0); ctx.fillStyle = COL[sp]; ctx.fillRect(p.x, p.y, pitch * 0.62, pitch * 0.62); });
      if (el > 450) { const k = Math.floor((el - 450) / 45); $('#splSub').textContent = SUB.split('').map((c, i) => i < k || c === ' ' ? c : GL[Math.floor(Math.random() * GL.length)]).join(''); $('#splSub').classList.add('on'); }
      root.querySelectorAll('.bl').forEach((l, i) => { if (el > 900 + i * 170) l.classList.add('on'); });
      if (el < 2000) frameId = requestAnimationFrame(frame); else { $('#splSub').textContent = SUB; done(); } };
    frameId = requestAnimationFrame(frame);
  })();

  go('brief');
  // 1분마다 readmodel 갱신(엔진 컷 주기), 5분마다 피드 갱신. 계산 캐시를 비우고 지금 화면만 다시 그린다.
  let ticks = 0;
  setInterval(async () => {
    try {
      ticks++; if (ticks % 5 === 0) await D.reloadFeed();
      await refreshLive(D);
      renderGbar(); if (!(dlg().open)) { if (page === 'obs' && mainChart) keepRange = mainChart.timeScale().getVisibleLogicalRange(); renderPage(page); }
    } catch (e) { console.warn('[desk] 갱신 실패', e); }
  }, 60000);

}
