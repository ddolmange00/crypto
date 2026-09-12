/* ══════════════════════════════════════════════════════════════════════════════
   U3 차트 스택 — TradingView lightweight-charts + 캔버스 폴백

   구조: 렌더러를 고르는 이음매 함수가 축마다 하나씩(paintWatchChart·paintSeriesChart).
   라이브러리가 실려 있으면 lightweight-charts, 아니면 **기존 캔버스 렌더**(drawCandles·
   drawSeries)로 그린다. 데스크는 노트북이 망 밖에 있을 때도 정상 화면이어야 하므로
   캔버스 렌더는 폐기 대상이 아니라 **동등한 오프라인 경로**다(삭제 금지).

   귀속: lightweight-charts 는 Apache-2.0 이며 TradingView 는 "차트 옆에 보이는 귀속 링크"를
   요구한다. TV_ATTRIB 를 템플릿 상수로 하드 배선해 설정·플래그로 끌 수 없게 한다
   (루트 NOTICE 에 라이선스 고지 동반). 제거 = 라이선스 위반.

   API 는 v5.2.1 표준 번들·타입정의로 실검증했다(createChart / addSeries(CandlestickSeries|
   HistogramSeries|LineSeries|BaselineSeries) / createPriceLine / removePriceLine /
   createSeriesMarkers / attachPrimitive / autoscaleInfoProvider / subscribeCrosshairMove).
   버전은 고정 핀이며, 올릴 때 위 심볼을 그 버전 d.ts 로 다시 대조한다(v5 에서 v4 의
   addCandlestickSeries·setMarkers 가 이미 제거된 전례).
   ══════════════════════════════════════════════════════════════════════════════ */
const LWC_SRC = 'https://unpkg.com/lightweight-charts@5.2.1/dist/lightweight-charts.standalone.production.js';
const LWC_INTEGRITY = 'sha384-KkYqTZlM13Zya6fVUF3IGCBOQ1ehFeJVVgxaVvD/0MebineF9EI8Jkd3NnWNChqN';
const LWC_TIMEOUT_MS = 5000;   // 오프라인에서 화면이 늦게 뜨지 않도록 상한을 둔다
const TV_ATTRIB = '<div class="tv-attrib">Charts by '
  + '<a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">TradingView</a></div>';
let lwcPromise = null, lwcState = 'idle', lwcPending = null;   // idle | loading | ready | failed
// Light HTS palette shared by the native chart and the offline canvas renderer.
// Keep text and primary lines opaque; tint secondary marks and area overlays.
const CHART_THEME = {
  surface: '#ffffff', text: '#475569', grid: '#e2e7ee', border: '#cbd5e1',
  up: '#c24147', down: '#2563aa', annotation: '#9a6500', target: '#166534',
  secondary: '#64748b',
  volumeUp: 'rgba(194,65,71,0.75)', volumeDown: 'rgba(37,99,170,0.75)',
  entryFill: 'rgba(154,101,0,0.10)', drawdownFill: 'rgba(37,99,170,0.12)',
  levelRgb: { resistance: '194,65,71', support: '37,99,170', node: '71,85,105' },
};

function lwcLib() {
  const L = window.LightweightCharts;
  return (L && typeof L.createChart === 'function' && L.CandlestickSeries) ? L : null;
}
function lwcLoad() {
  if (lwcLib()) { lwcState = 'ready'; return Promise.resolve(lwcLib()); }
  if (lwcPromise) return lwcPromise;
  lwcState = 'loading';
  lwcPromise = new Promise((resolve) => {
    let settled = false;
    const settle = () => {
      if (settled) return;
      settled = true;
      const lib = lwcLib();
      lwcState = lib ? 'ready' : 'failed';
      resolve(lib);
    };
    const s = document.createElement('script');
    s.src = LWC_SRC;
    s.integrity = LWC_INTEGRITY;
    s.crossOrigin = 'anonymous';
    s.async = true;
    s.onload = settle; s.onerror = settle;
    setTimeout(settle, LWC_TIMEOUT_MS);
    document.head.appendChild(s);
  });
  return lwcPromise;
}
/* 캔버스로 그린 뒤 라이브러리가 도착하면 한 번만 다시 그린다. 실패 판정(offline)이면
   폴링마다 네트워크를 재시도하지 않는다 — 실패는 실패로 두고 캔버스로 산다. */
function lwcWhenReady(repaint) {
  if (lwcState === 'failed' || lwcState === 'ready') return;
  const first = lwcPending === null;
  lwcPending = repaint;
  if (first) lwcLoad().then((lib) => { const fn = lwcPending; lwcPending = null; if (lib && fn) fn(); });
}

/* ── 관찰 차트: 두 렌더러가 공유하는 데이터 판정(이원화 방지) ── */
const LV_ROLE_KR = { resistance: '저항', support: '지지', node: '매물대' };
const LV_ROLE_RGB = CHART_THEME.levelRgb;
function lvColor(role, alpha) { return `rgba(${LV_ROLE_RGB[role] || LV_ROLE_RGB.node},${alpha})`; }
/* 구조층 = 서버가 합류·중복을 이미 병합해 역할당 5개 이하로 낸 **구간(live_structure.zones)**
   이다. 구 구현은 원시 levels(가까운 지지 10 + 저항 10 + 노드 8)를 그대로 뿌려 15분 차트에
   0.1~0.4% 간격 점선이 ~28개 찍혔다 — 2026-09-05 대표님 "지지 저항선이 너무 미친듯이
   촘촘하다". 원인은 근거가 많아서가 아니라 화면이 봇의 '구간' 사고를 안 따랐기 때문이고,
   구조 구간 카드는 이미 같은 zones 를 쓰고 있었다(차트만 원시선에 남아 있던 이원화).

   층: zone(구조 밴드 low~high + 중심선) · micro(15분 토글, 얇은 파선) · node(1h+ 매물대만).
   굵기는 증거의 **서수 2개**만 쓴다 — 합류 2 이상이거나 확인 3회 이상이면 2, 그 외(2회
   확인 단일 근거)는 1. 새 수치 임계는 만들지 않는다.
   역할 표시 = '현재가 기준' 재분류(2026-08-01 대표님 실지적): 서버 role 라벨은 계산 시점
   가격 기준이라, 현재가 아래 구간은 서버가 뭐라 부르든 지지로 그린다(매물대는 종류 유지). */
function watchChartLevels(st, lastPx, showMicro) {
  const zones = (st && st.zones) || {};
  const items = [];
  const pushZone = (z, layer) => {
    const mid = Number(z && z.mid);
    if (!isFinite(mid) || mid <= 0) return;
    const a = isFinite(Number(z.low)) ? Number(z.low) : mid;
    const b = isFinite(Number(z.high)) ? Number(z.high) : mid;
    const role = mid > lastPx ? 'resistance' : 'support';
    const conf = Number(z.confluence) || 1;
    const touches = isNum(z.touch_count) ? Number(z.touch_count) : null;
    const tfs = (z.timeframes || []).join('+');
    const meta = [tfs || 'TF 미확인'];
    const short = [tfs || 'TF?'];
    if (conf >= 2) { meta.push(conf + '중 합류'); short.push(conf + '중'); }
    if (touches !== null && touches > 0) { meta.push(touches + '회 확인'); short.push(touches + '회'); }
    items.push({
      price: mid, low: Math.min(a, b), high: Math.max(a, b), role, layer,
      weight: (conf >= 2 || (touches !== null && touches >= 3)) ? 2 : 1,
      head: LV_ROLE_KR[role], sub: short.join(' ·'),
      label: `${LV_ROLE_KR[role]} · ${meta.join(' · ')}`,
    });
  };
  for (const z of [...(zones.supports || []), ...(zones.resistances || [])]) pushZone(z, 'zone');
  if (showMicro) {
    for (const z of [...(zones.micro_supports || []), ...(zones.micro_resistances || [])]) pushZone(z, 'micro');
  }
  /* 매물대(POC/LVN)는 구조 시간축(1h+)만 — 저TF 매물대는 봇 관리층도 구조로 읽지 않는다. */
  for (const n of (((st && st.levels) || {}).nodes || [])) {
    const price = Number(n && n.price);
    if (!n || !n.structural || !isFinite(price) || price <= 0) continue;
    const tfs = (n.timeframes || []).join('+') || n.timeframe || '';
    items.push({ price, low: price, high: price, role: 'node', layer: 'node', weight: 1,
      head: LV_ROLE_KR.node, sub: tfs,
      label: `${LV_ROLE_KR.node}${tfs ? ' · ' + tfs : ''}${n.kind ? ' · ' + n.kind : ''}` });
  }
  // 층 우선순위(구조 → 단기 → 매물대) 안에서 증거가 굵은 순으로 두고, 서버가 내려준
  // 수수료 자(separation_fraction) 안쪽에서 겹치는 뒤 항목만 지운다. 자를 못 받았으면
  // 아무것도 숨기지 않는다(임의 상수로 근거를 지우지 않는다).
  const order = { zone: 0, micro: 1, node: 2 };
  items.sort((a, b) => (order[a.layer] - order[b.layer]) || (b.weight - a.weight));
  const sep = Number(st && st.separation_fraction);
  if (!isFinite(sep) || sep <= 0) return items;
  const kept = [];
  for (const x of items) {
    if (!kept.some(y => Math.abs(y.price - x.price) / x.price < sep)) kept.push(x);
  }
  return kept;
}
function watchChartRange(candles, levels, plan) {
  const prices = candles.flatMap(c => [c.h, c.l]);
  let lo = Math.min(...prices), hi = Math.max(...prices);
  for (const x of levels) {
    if (x.layer === 'zone' && x.price > lo * 0.985 && x.price < hi * 1.015) {
      lo = Math.min(lo, x.low); hi = Math.max(hi, x.high);
    }
  }
  if (plan) {
    for (const p of [plan.stop, plan.tp1, ...(plan.pending_legs || []).flatMap(x => [x.entry_low, x.entry_high])]) {
      if (p != null && p > lo * 0.97 && p < hi * 1.03) { lo = Math.min(lo, p); hi = Math.max(hi, p); }
    }
  }
  const pad = (hi - lo) * 0.06;
  return { lo: lo - pad, hi: hi + pad };
}
function watchEntryBands(plan) {
  if (!plan) return [];
  const legs = (plan.pending_legs && plan.pending_legs.length)
    ? plan.pending_legs : [{ entry_low: plan.entry_low, entry_high: plan.entry_high }];
  return legs.filter(x => x.entry_low != null && x.entry_high != null)
    .map(x => ({ low: Math.min(x.entry_low, x.entry_high), high: Math.max(x.entry_low, x.entry_high) }));
}

/* ── 이음매 ①: 관찰(봇 시야) 가격 차트 ──
   ``st`` = ``live_structure`` 전체(zones·levels.nodes·separation_fraction) — 두 렌더러가
   같은 구조 판정을 쓰도록 구간·자를 한 객체로 받는다. */
function paintWatchChart(candles, markers, st, plan, tfMs, showMicro) {
  const box = $('bot-chart-lwc'), canvas = $('bot-chart');
  const useCanvas = () => {
    if (box) box.style.display = 'none';
    if (canvas) canvas.style.display = '';
    drawCandles(canvas, candles, markers, st, plan, tfMs, showMicro);
  };
  const lib = lwcLib();
  if (!lib || !box || !candles || !candles.length) {
    useCanvas();
    if (candles && candles.length) {
      lwcWhenReady(refreshVisibleWatchFromChart);
    }
    return;
  }
  try {
    if (canvas) canvas.style.display = 'none';
    box.style.display = '';
    renderWatchLwc(lib, box, candles, markers, st || {}, plan, tfMs, showMicro);
    setChartFallbackNote('');
  } catch (err) {
    // 실패를 조용히 캔버스로 덮지 않는다 — 사유를 그 자리에 남기고 폴백한다.
    console.error('lightweight-charts 관찰 차트 렌더 실패', err);
    lwcWatchDispose();
    setChartFallbackNote('고급 차트 렌더 실패 — 기본 렌더로 표시합니다 (' + ((err && err.message) || err) + ')');
    useCanvas();
  }
}
function setChartFallbackNote(text) {
  const el = $('chart-fallback');
  if (el) el.textContent = text || '';
}

let lwcWatch = null;   // { host, chart, candle, vol, lines, markers, band }
function lwcWatchDispose() {
  if (lwcWatch) lwcWatch.chart.remove();
  lwcWatch = null;
}
function renderWatchLwc(lib, host, candles, markers, st, plan, tfMs, showMicro) {
  // lightweight-charts 계약: 시간축은 초 단위·오름차순·중복 없음.
  const bars = [], vols = [];
  let prevT = -Infinity;
  for (const c of candles) {
    const t = Math.floor(Number(c.t) / 1000);
    if (!isFinite(t) || t <= prevT || c.o == null || c.h == null || c.l == null || c.c == null) continue;
    prevT = t;
    bars.push({ time: t, open: c.o, high: c.h, low: c.l, close: c.c });
  if (isNum(c.v)) {
    vols.push({ time: t, value: Number(c.v), color: c.c >= c.o ? CHART_THEME.volumeUp : CHART_THEME.volumeDown });
  }
  }
  if (bars.length < 2) throw new Error(`유효 캔들 ${bars.length}개 — 시간축 조립 불가`);

  const fresh = !lwcWatch || lwcWatch.host !== host;
  if (fresh) {
    lwcWatchDispose();
    host.innerHTML = '';
    const chart = lib.createChart(host, {
      autoSize: true,
      layout: { background: { color: CHART_THEME.surface }, textColor: CHART_THEME.text,
                fontSize: 11, attributionLogo: true },
      grid: { vertLines: { color: CHART_THEME.grid }, horzLines: { color: CHART_THEME.grid } },
      rightPriceScale: { borderColor: CHART_THEME.border, scaleMargins: { top: 0.05, bottom: 0.16 } },
      timeScale: { borderColor: CHART_THEME.border, timeVisible: true, secondsVisible: false },
      crosshair: { mode: lib.CrosshairMode.Normal,
        vertLine: { color: CHART_THEME.secondary, labelBackgroundColor: CHART_THEME.text },
        horzLine: { color: CHART_THEME.secondary, labelBackgroundColor: CHART_THEME.text } },
      localization: { locale: 'ko-KR' },
    });
    // 국내 관례 유지: 상승 빨강 / 하락 파랑. 마지막가 점선 = 캔버스판 '현재' 선의 네이티브 대응.
    const candle = chart.addSeries(lib.CandlestickSeries, {
      upColor: CHART_THEME.up, downColor: CHART_THEME.down,
      borderUpColor: CHART_THEME.up, borderDownColor: CHART_THEME.down,
      wickUpColor: CHART_THEME.up, wickDownColor: CHART_THEME.down,
      priceLineVisible: true, priceLineColor: CHART_THEME.text,
      priceLineStyle: lib.LineStyle.Dashed, priceLineWidth: 1,
    });
    const vol = chart.addSeries(lib.HistogramSeries, {
      priceScaleId: '', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
    });
    vol.priceScale().applyOptions({ scaleMargins: { top: 0.88, bottom: 0 } });
    lwcWatch = { host, chart, candle, vol, lines: new Map(), markers: null, band: null };
  }

  const levels = watchChartLevels(st, bars[bars.length - 1].close, showMicro);
  // 세로 창은 정제된 bars 로 계산한다(결손 봉이 섞이면 NaN 창이 나와 스케일이 깨진다).
  const range = watchChartRange(bars.map(b => ({ h: b.high, l: b.low })), levels, plan);
  if (!isFinite(range.lo) || !isFinite(range.hi)) throw new Error('가격 창 계산 실패');
  // 캔버스판과 같은 세로 창(구조 레벨·도면을 시야에 넣는 lo/hi) 을 강제한다 — 창이 바뀐 폴링에서만.
  if (!lwcWatch.range || lwcWatch.range.lo !== range.lo || lwcWatch.range.hi !== range.hi) {
    lwcWatch.candle.applyOptions({ autoscaleInfoProvider: () => ({ priceRange: { minValue: range.lo, maxValue: range.hi } }) });
    lwcWatch.range = { lo: range.lo, hi: range.hi };
  }
  // 렌더 최적화(2026-09-05): 12초 폴링은 보통 마지막 1~2봉만 바뀐다. 같은 창(첫 봉 시각 동일)이면
  // 전량 setData 대신 바뀐 꼬리 봉만 update — lightweight-charts 가 권장하는 증분 경로다. 심볼/TF
  // 전환·봉 수 급변·첫 봉 이동(창 슬라이드)은 전량 교체로 돌아간다.
  const prevBars = lwcWatch.bars;
  const incremental = !fresh && Array.isArray(prevBars) && prevBars.length >= 2
    && bars.length >= prevBars.length && bars.length - prevBars.length <= 2
    && bars[0].time === prevBars[0].time;
  if (incremental) {
    const from = Math.max(0, prevBars.length - 2);
    for (let i = from; i < bars.length; i++) {
      const b = bars[i], p = prevBars[i];
      if (!p || p.time !== b.time || p.open !== b.open || p.high !== b.high || p.low !== b.low || p.close !== b.close) {
        lwcWatch.candle.update(b);
        lwcWatch.vol.update(vols[i]);
      }
    }
  } else {
    lwcWatch.candle.setData(bars);
    lwcWatch.vol.setData(vols);
  }
  lwcWatch.bars = bars;

  // 가격선은 확정봉 기반이라 12초 폴링 사이에 거의 변하지 않는다 — 전량 파괴·재생성(최대 ~80개)
  // 대신 키(역할·가격·라벨)로 diff 해 사라진 것만 지우고 새로 생긴 것만 만든다.
  const specs = [];
  const addLine = (key, o) => specs.push({ key, o });
  for (const x of levels) {
    if (x.price < range.lo || x.price > range.hi) continue;
    if (x.layer === 'zone' && x.high > x.low) {
      // 구간의 경계 두 줄(밴드) — 중심선 하나로 접으면 '어디까지가 그 구간인지'가 사라진다.
      for (const edge of [x.low, x.high]) addLine(`edge:${x.role}:${edge}`,
        { price: edge, color: lvColor(x.role, 0.5), lineWidth: 1,
          lineStyle: lib.LineStyle.SparseDotted, axisLabelVisible: false, title: '' });
    }
    addLine(`lv:${x.role}:${x.layer}:${x.price}:${x.label || ''}`, x.layer === 'zone'
      ? { price: x.price, color: lvColor(x.role, 1), lineWidth: x.weight, lineStyle: lib.LineStyle.Dashed,
          axisLabelVisible: true, title: x.label }
      : x.layer === 'micro'
      ? { price: x.price, color: lvColor(x.role, 0.75), lineWidth: 1, lineStyle: lib.LineStyle.Dashed,
          axisLabelVisible: false, title: '' }
      : { price: x.price, color: lvColor(x.role, 0.75), lineWidth: 1, lineStyle: lib.LineStyle.SparseDotted,
          axisLabelVisible: false, title: '' });
  }
  if (plan) {
    // 트리거 전 도면이지 활성 손절/익절이 아니다 — 얇은 점선 + '대기' 라벨(캔버스판과 동일 계약).
    if (plan.stop != null && plan.stop >= range.lo && plan.stop <= range.hi) {
      addLine(`plan:stop:${plan.stop}`,
        { price: plan.stop, color: CHART_THEME.up, lineWidth: 1, lineStyle: lib.LineStyle.Dashed,
          axisLabelVisible: true, title: '대기손절' });
    }
    if (plan.tp1 != null && plan.tp1 >= range.lo && plan.tp1 <= range.hi) {
      addLine(`plan:tp1:${plan.tp1}`,
        { price: plan.tp1, color: CHART_THEME.target, lineWidth: 1, lineStyle: lib.LineStyle.Dashed,
          axisLabelVisible: true, title: '대기익절' });
    }
  }
  const kept = new Map();
  for (const s of specs) {
    if (kept.has(s.key)) continue;   // 같은 좌표·역할이 겹치면 선 하나로 족하다
    const prev = lwcWatch.lines.get(s.key);
    if (prev) { lwcWatch.lines.delete(s.key); kept.set(s.key, prev); }
    else kept.set(s.key, lwcWatch.candle.createPriceLine(s.o));
  }
  for (const stale of lwcWatch.lines.values()) lwcWatch.candle.removePriceLine(stale);
  lwcWatch.lines = kept;

  // 진입밴드 음영: lightweight-charts 에 박스 도형 API 가 없다 → 공식 권장 경로인 series primitive.
  if (!lwcWatch.band) {
    lwcWatch.band = makeEntryBandPrimitive();
    lwcWatch.candle.attachPrimitive(lwcWatch.band);
  }
  lwcWatch.band.setBands(watchEntryBands(plan));

  const t0 = candles[0].t, t1 = candles[candles.length - 1].t + tfMs;
  const nearestBar = (sec) => {
    let best = bars[0].time, dist = Infinity;
    for (const b of bars) { const d = Math.abs(b.time - sec); if (d < dist) { dist = d; best = b.time; } }
    return best;
  };
  const mk = (markers || []).map((m) => {
    const ts = Date.parse(m.ts);
    if (!(ts >= t0 && ts <= t1)) return null;
    return { time: nearestBar(Math.floor(ts / 1000)), position: m.entry ? 'belowBar' : 'aboveBar',
             shape: m.entry ? 'arrowUp' : 'arrowDown', color: CHART_THEME.annotation,
             text: (m.entry ? '진입' : '청산') + (m.price != null ? ' ' + num(m.price, 1) : '') };
  }).filter(Boolean).sort((a, b) => a.time - b.time);
  if (lwcWatch.markers) lwcWatch.markers.setMarkers(mk);
  else lwcWatch.markers = lib.createSeriesMarkers(lwcWatch.candle, mk);

  if (fresh) lwcWatch.chart.timeScale().fitContent();   // 이후 폴링에서는 대표님 줌/팬을 보존
}
/* 진입밴드(대기 도면) 음영 primitive — 가격 2좌표를 팬 전폭 사각형으로 칠한다. */
function makeEntryBandPrimitive() {
  const state = { series: null, bands: [], requestUpdate: null };
  const renderer = {
    draw(target) {
      if (!state.series || !state.bands.length) return;
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        ctx.fillStyle = CHART_THEME.entryFill;
        for (const b of state.bands) {
          const yHigh = state.series.priceToCoordinate(b.high);
          const yLow = state.series.priceToCoordinate(b.low);
          if (yHigh == null || yLow == null) continue;
          ctx.fillRect(0, Math.min(yHigh, yLow), mediaSize.width, Math.max(2, Math.abs(yLow - yHigh)));
        }
      });
    },
  };
  const view = { zOrder: () => 'bottom', renderer: () => renderer };
  return {
    attached(param) { state.series = param.series; state.requestUpdate = param.requestUpdate; },
    detached() { state.series = null; state.requestUpdate = null; },
    paneViews() { return [view]; },
    updateAllViews() { /* 밴드는 가격 고정이라 뷰 캐시가 없다 — draw 시 좌표를 즉시 계산한다 */ },
    setBands(bands) {
      state.bands = bands || [];
      if (state.requestUpdate) state.requestUpdate();
    },
  };
}

/* ── 이음매 ②: 성과 통계 차트(막대/선/점선/영역) ── */
/* 시간축(초). 실패는 NaN 으로 남겨 두고, 유효 시각이 2개 미만이면 캔버스로 간다(축을 지어내지 않는다). */
function chartDaySec(date) {
  const t = Date.parse(String(date) + 'T00:00:00Z');
  return isFinite(t) ? Math.floor(t / 1000) : NaN;
}
function chartTsSec(ts) {
  const t = Date.parse(String(ts));
  return isFinite(t) ? Math.floor(t / 1000) : NaN;
}
const lwcSeriesCharts = new Map();   // canvasId -> { host, chart, series: [{api,name}] }
function lwcSeriesDispose(id) {
  const st = lwcSeriesCharts.get(id);
  if (st) { st.chart.remove(); lwcSeriesCharts.delete(id); }
}
function paintSeriesChart(id, seriesList, opts = {}) {
  const box = $(id + '-lwc'), canvas = $(id);
  const useCanvas = () => {
    lwcSeriesDispose(id);
    if (box) box.style.display = 'none';
    if (canvas) canvas.style.display = '';
    drawSeries(canvas, seriesList, opts);
  };
  const lib = lwcLib();
  // 시간축이 없으면(날짜·ts 파싱 불가) 인덱스축을 시간인 척 그리지 않는다 — 캔버스가 정직하다.
  const usableTimes = (opts.times || []).filter(t => isFinite(t)).length;
  if (!lib || !box || usableTimes < 2) {
    useCanvas();
    if (!lib && usableTimes >= 2) lwcWhenReady(() => { if (lastPerfSeries) renderPerfCharts(lastPerfSeries); });
    return;
  }
  try {
    if (canvas) canvas.style.display = 'none';
    box.style.display = '';
    renderSeriesLwc(lib, id, box, seriesList, opts);
  } catch (err) {
    console.error('lightweight-charts 통계 차트 렌더 실패: ' + id, err);
    lwcSeriesDispose(id);
    useCanvas();
  }
}
function renderSeriesLwc(lib, id, host, seriesList, opts) {
  const digits = opts.digits != null ? opts.digits : 1;
  let st = lwcSeriesCharts.get(id);
  const fresh = !st || st.host !== host;
  if (fresh) {
    lwcSeriesDispose(id);
    host.innerHTML = '';
    const chart = lib.createChart(host, {
      autoSize: true,
      layout: { background: { color: CHART_THEME.surface }, textColor: CHART_THEME.text,
                fontSize: 10, attributionLogo: true },
      grid: { vertLines: { visible: false }, horzLines: { color: CHART_THEME.grid } },
      rightPriceScale: { borderColor: CHART_THEME.border, scaleMargins: { top: 0.12, bottom: 0.08 } },
      timeScale: { borderColor: CHART_THEME.border, timeVisible: false },
      crosshair: { mode: lib.CrosshairMode.Normal,
        vertLine: { color: CHART_THEME.secondary, labelBackgroundColor: CHART_THEME.text },
        horzLine: { color: CHART_THEME.secondary, labelBackgroundColor: CHART_THEME.text } },
      handleScale: { axisPressedMouseMove: false },
      localization: { locale: 'ko-KR' },
    });
    st = { host, chart, series: [] };
    lwcSeriesCharts.set(id, st);
    chart.subscribeCrosshairMove((param) => lwcSeriesTip(id, param));
  }
  for (const s of st.series) st.chart.removeSeries(s.api);
  st.series = [];

  const times = opts.times || [];
  const points = (data) => {
    const out = [];
    let prev = -Infinity;
    for (let i = 0; i < data.length; i++) {
      const t = times[i], v = data[i];
      if (!isFinite(t) || t <= prev || v == null || !isFinite(v)) continue;
      prev = t;
      out.push({ time: t, value: Number(v) });
    }
    return out;
  };
  const priceFormat = { type: 'price', precision: digits, minMove: Math.pow(10, -digits) };
  const common = { priceLineVisible: false, lastValueVisible: false, priceFormat };
  for (const s of seriesList) {
    const pts = points(s.data || []);
    let api;
    if (s.bars) {
      api = st.chart.addSeries(lib.HistogramSeries, { ...common, base: 0 });
      api.setData(pts.map(p => ({ ...p, color: p.value >= 0 ? CHART_THEME.up : CHART_THEME.down })));
    } else if (s.fill) {
      // 0 기준 채움(언더워터) — 캔버스판이 0선까지 칠하던 것과 같은 의미를 baseline 이 준다.
      api = st.chart.addSeries(lib.BaselineSeries, {
        ...common, baseValue: { type: 'price', price: 0 },
        topLineColor: s.color, topFillColor1: s.fill, topFillColor2: s.fill,
        bottomLineColor: s.color, bottomFillColor1: s.fill, bottomFillColor2: s.fill,
        lineWidth: Math.max(1, Math.round(s.width || 2)),
      });
      api.setData(pts);
    } else {
      api = st.chart.addSeries(lib.LineSeries, {
        ...common, color: s.color, lineWidth: Math.max(1, Math.round(s.width || 2)),
        lineStyle: s.dash ? lib.LineStyle.Dashed : lib.LineStyle.Solid,
      });
      api.setData(pts);
    }
    st.series.push({ api, name: s.name || '' });
  }
  if (fresh) st.chart.timeScale().fitContent();   // 이후 폴링에서는 대표님 줌/팬을 보존(관찰 차트와 동일 계약)
}
function lwcSeriesTip(id, param) {
  const tip = $(id + '-tip'), st = lwcSeriesCharts.get(id);
  if (!tip || !st) return;
  if (!param.point || param.time == null || !param.seriesData) { tip.classList.remove('on'); return; }
  const bits = st.series.map((s) => {
    const d = param.seriesData.get(s.api);
    const v = d == null ? null : (d.value != null ? d.value : d.close);
    return v == null ? null : `${s.name ? s.name + ' ' : ''}${Number(v).toFixed(2)}`;
  }).filter(Boolean);
  if (!bits.length) { tip.classList.remove('on'); return; }
  tip.textContent = `${fmtDeskTime(Number(param.time), {dateOnly:true})} · ${bits.join(' · ')}`;
  tip.classList.add('on');
  tip.style.left = Math.max(8, param.point.x + 12) + 'px';
  tip.style.top = Math.max(8, param.point.y - 28) + 'px';
}

function chartCard(id, title, legend) {
  return `<div class="card t1 chart-card"><h3>${title} ${legend ? `<span class="note">${legend}</span>` : ''}</h3>
    <div class="chart-wrap"><div class="chart-lwc" id="${id}-lwc" style="width:100%;height:180px;display:none"></div>
    <canvas id="${id}" style="width:100%;height:180px"></canvas>
    <div class="chart-tip" id="${id}-tip"></div></div>${TV_ATTRIB}</div>`;
}
function sliceSeries(arr, period, dateKey) {
  if (!arr || !arr.length || period === 'all') return arr || [];
  const days = period === '7' ? 7 : 30;
  // 일별 시리즈는 서버가 현재 KST 날까지 무거래일을 채운 연속 달력이다. ``현재-168h``로
  // 자르면 DST/실행시각 때문에 7일 또는 8일이 될 수 있으므로 행 개수로 KST 달력일을 자른다.
  const dateOnly = arr.every(x => x && /^\d{4}-\d{2}-\d{2}$/.test(String(x[dateKey] || x.date || '')));
  if (dateOnly) return arr.slice(-days);
  // try date field
  const withDate = arr.filter(x => x && (x[dateKey] || x.date || x.ts));
  if (withDate.length) {
    const cut = Date.now() - days * 86400000;
    return arr.filter(x => {
      const d = x[dateKey] || x.date || x.ts;
      const t = Date.parse(d);
      return isFinite(t) ? t >= cut : true;
    });
  }
  // mtm points denser — take last N approx
  const n = period === '7' ? Math.min(arr.length, 200) : Math.min(arr.length, 400);
  return arr.slice(-n);
}
/* 캔버스 폴백의 백킹 스토어 배율 — 렌더 좌표계는 기존 ×2 공간을 그대로 두고 백킹 스토어만 실제
   화면 배율에 맞춘다. dpr=2 면 변환이 항등이라 지금 화면과 동일하고, 1(외부 모니터)에서는 글자가
   찌그러지지 않으며 3(고밀도)에서는 선명해진다. */
function fitCanvasDpr(canvas, ctx) {
  const dpr = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
  canvas.width = Math.round(canvas.clientWidth * dpr);
  canvas.height = Math.round(canvas.clientHeight * dpr);
  ctx.setTransform(dpr / 2, 0, 0, dpr / 2, 0, 0);
  return { W: canvas.clientWidth * 2, Hh: canvas.clientHeight * 2 };
}
function drawCandles(canvas, candles, markers, st, plan, tfMs, showMicro) {
  if (!canvas || !candles.length) return;
  const ctx = canvas.getContext('2d');
  const { W, Hh } = fitCanvasDpr(canvas, ctx);
  ctx.fillStyle = CHART_THEME.surface;
  ctx.fillRect(0, 0, W, Hh);
  const PADR = 150, volH = Math.round(Hh * 0.12), priceH = Hh - volH - 8;
  // 구간 선별·역할 재분류·세로 창은 lightweight-charts 경로와 같은 판정을 쓴다(이원화 방지).
  const kept = watchChartLevels(st || {}, candles[candles.length - 1].c, showMicro);
  const { lo, hi } = watchChartRange(candles, kept, plan);
  const X = (i) => (i / (candles.length - 1)) * (W - PADR - 16) + 8;
  const Y = (v) => priceH - ((v - lo) / (hi - lo)) * (priceH - 20) - 10;
  // Thin guides on the same price/time window; leave plot geometry unchanged.
  ctx.strokeStyle = CHART_THEME.grid; ctx.lineWidth = 1; ctx.setLineDash([]);
  for (let i = 0; i <= 4; i++) {
    const y = Y(lo + (hi - lo) * i / 4), x = X((candles.length - 1) * i / 4);
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W - PADR, y); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(x, 10); ctx.lineTo(x, priceH - 10); ctx.stroke();
  }
  const measuredVolumes = candles.filter(c => isNum(c.v)).map(c => Number(c.v));
  const vmax = Math.max(...measuredVolumes, 1);
  const bw = Math.max(2, (W - PADR - 24) / candles.length * 0.62);
  candles.forEach((c, i) => {
    if (!isNum(c.v)) return;
    const h = (Number(c.v) / vmax) * (volH - 4);
    ctx.fillStyle = c.c >= c.o ? CHART_THEME.volumeUp : CHART_THEME.volumeDown;
    ctx.fillRect(X(i) - bw / 2, Hh - h - 2, bw, h);
  });
  const inRange = kept.filter(x => x.price >= lo && x.price <= hi);
  for (const x of inRange.filter(x0 => x0.layer === 'zone' && x0.high > x0.low)) {
    const top = Y(Math.min(hi, x.high)), bottom = Y(Math.max(lo, x.low));
    ctx.fillStyle = lvColor(x.role, 0.09);
    ctx.fillRect(0, top, W - PADR, Math.max(2, bottom - top));
  }
  for (const x of inRange.filter(x0 => x0.layer !== 'zone')) {
    // 단기 구간 = 얇은 파선 · 매물대 = 더 옆은 점선(구조 구간과 한눈에 구분).
    ctx.strokeStyle = lvColor(x.role, 0.75); ctx.lineWidth = 1;
    ctx.setLineDash(x.layer === 'micro' ? [4, 4] : [2, 6]);
    ctx.beginPath(); ctx.moveTo(0, Y(x.price)); ctx.lineTo(W - PADR, Y(x.price)); ctx.stroke();
  }
  const labeled = [];
  for (const x of inRange.filter(x0 => x0.layer === 'zone').sort((a, b) => Y(a.price) - Y(b.price))) {
    ctx.strokeStyle = lvColor(x.role, 1); ctx.lineWidth = x.weight; ctx.setLineDash([7, 5]);
    ctx.beginPath(); ctx.moveTo(0, Y(x.price)); ctx.lineTo(W - PADR + 4, Y(x.price)); ctx.stroke();
    // 우측 여백(150px)에는 좌표 한 줄이 한계라 근거(TF·합류·확인)는 아래 작은 줄로 내린다 —
    // 같은 사실을 lightweight-charts 는 축 라벨 제목(x.label)에 통째로 싣는다.
    labeled.push({ y: Y(x.price), color: lvColor(x.role, 1),
                   text: `${x.head} ${num(x.price, 1)}`, sub: x.sub });
  }
  if (plan) {
    // 이 도면은 항상 '대기'(트리거 전 시나리오 — 활성 포지션 SL/TP 아님, 2026-08-01 대표님
    // 실지적: 굵은 실선이 활성 손절처럼 읽혔다) — 얇은 점선 + '대기' 라벨로 완화.
    if (plan.stop != null && plan.stop >= lo && plan.stop <= hi) {
      ctx.strokeStyle = CHART_THEME.up; ctx.lineWidth = 1.4; ctx.setLineDash([4, 5]);
      ctx.beginPath(); ctx.moveTo(0, Y(plan.stop)); ctx.lineTo(W - PADR + 4, Y(plan.stop)); ctx.stroke();
      labeled.push({ y: Y(plan.stop), color: CHART_THEME.up, text: '대기손절 ' + num(plan.stop, 1) });
    }
    if (plan.tp1 != null && plan.tp1 >= lo && plan.tp1 <= hi) {
      ctx.strokeStyle = CHART_THEME.target; ctx.lineWidth = 1.4; ctx.setLineDash([4, 5]);
      ctx.beginPath(); ctx.moveTo(0, Y(plan.tp1)); ctx.lineTo(W - PADR + 4, Y(plan.tp1)); ctx.stroke();
      labeled.push({ y: Y(plan.tp1), color: CHART_THEME.target, text: '대기익절 ' + num(plan.tp1, 1) });
    }
    for (const band of watchEntryBands(plan)) {
      ctx.fillStyle = CHART_THEME.entryFill;
      ctx.fillRect(0, Math.min(Y(band.low), Y(band.high)), W - PADR,
        Math.abs(Y(band.high) - Y(band.low)) || 2);
    }
  }
  ctx.setLineDash([]);
  candles.forEach((c, i) => {
    const up = c.c >= c.o;
    ctx.strokeStyle = ctx.fillStyle = up ? CHART_THEME.up : CHART_THEME.down;
    ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.moveTo(X(i), Y(c.h)); ctx.lineTo(X(i), Y(c.l)); ctx.stroke();
    ctx.fillRect(X(i) - bw / 2, Math.min(Y(c.o), Y(c.c)), bw, Math.max(2, Math.abs(Y(c.c) - Y(c.o))));
  });
  const last = candles[candles.length - 1].c;
  ctx.strokeStyle = CHART_THEME.text; ctx.lineWidth = 1.2; ctx.setLineDash([3, 4]);
  ctx.beginPath(); ctx.moveTo(0, Y(last)); ctx.lineTo(W - PADR + 4, Y(last)); ctx.stroke(); ctx.setLineDash([]);
  labeled.push({ y: Y(last), color: CHART_THEME.text, text: '현재 ' + num(last, 1), bold: true });
  labeled.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labeled.length; i++) {
    if (labeled[i].y - labeled[i - 1].y < 28) labeled[i].y = labeled[i - 1].y + 28;
  }
  for (const L of labeled) {
    const y = Math.min(Hh - 6, Math.max(16, L.y + 6));
    ctx.fillStyle = L.color; ctx.font = (L.bold ? '600 ' : '') + '17px -apple-system';
    ctx.fillText(L.text, W - PADR + 10, y);
    if (L.sub) {
      ctx.fillStyle = CHART_THEME.text; ctx.font = '11px -apple-system';
      ctx.fillText(L.sub, W - PADR + 10, Math.min(Hh - 1, y + 12));
    }
  }
  const t0 = candles[0].t, t1 = candles[candles.length - 1].t + tfMs;
  (markers || []).forEach(m => {
    const ts = Date.parse(m.ts); if (!(ts >= t0 && ts <= t1)) return;
    const i = Math.min(candles.length - 1, Math.max(0, Math.round((ts - t0) / tfMs)));
    ctx.fillStyle = CHART_THEME.annotation; ctx.font = '22px -apple-system';
    ctx.fillText(m.entry ? '▲' : '▼', X(i) - 8, Y(m.price) + (m.entry ? 26 : -12));
  });
}
function drawSeries(canvas, seriesList, opts = {}) {
  if (!canvas) return;
  const tip = $(canvas.id + '-tip');
  const ctx = canvas.getContext('2d');
  const { W, Hh } = fitCanvasDpr(canvas, ctx);
  ctx.fillStyle = CHART_THEME.surface;
  ctx.fillRect(0, 0, W, Hh);
  const padL = 52, padR = 12, padT = 12, padB = 28;
  const all = seriesList.flatMap(s => s.data).filter(v => v != null && isFinite(v));
  if (!all.length) {
    ctx.fillStyle = CHART_THEME.text; ctx.font = '22px -apple-system';
    ctx.fillText('데이터 없음', padL, Hh / 2); return;
  }
  let lo = Math.min(...all, opts.zero ? 0 : Infinity), hi = Math.max(...all, opts.zero ? 0 : -Infinity);
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  const nMax = Math.max(...seriesList.map(s => s.data.length), 1);
  const X = (i, n) => padL + (n <= 1 ? 0 : (i / (n - 1)) * (W - padL - padR));
  const Y = (v) => padT + (1 - (v - lo) / (hi - lo)) * (Hh - padT - padB);

  // axes
  ctx.strokeStyle = CHART_THEME.border; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(padL, padT); ctx.lineTo(padL, Hh - padB); ctx.lineTo(W - padR, Hh - padB); ctx.stroke();
  ctx.fillStyle = CHART_THEME.text; ctx.font = '18px -apple-system';
  const ticks = 4;
  for (let i = 0; i <= ticks; i++) {
    const v = lo + (hi - lo) * (i / ticks);
    const y = Y(v);
    ctx.fillText(v.toFixed(opts.digits != null ? opts.digits : 1), 4, y + 5);
    ctx.strokeStyle = CHART_THEME.grid;
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
  }
  if (opts.labels && opts.labels.length) {
    const labs = opts.labels;
    const idxs = [0, Math.floor((labs.length - 1) / 2), labs.length - 1];
    ctx.fillStyle = CHART_THEME.text;
    idxs.forEach(i => {
      if (labs[i] == null) return;
      ctx.fillText(String(labs[i]).slice(5, 10) || String(labs[i]).slice(0, 10), X(i, labs.length) - 20, Hh - 6);
    });
  }
  if (lo < 0 && hi > 0) {
    ctx.strokeStyle = CHART_THEME.secondary; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(padL, Y(0)); ctx.lineTo(W - padR, Y(0)); ctx.stroke();
  }
  for (const s of seriesList) {
    const n = s.data.length;
    if (s.bars) {
      const bw = Math.max(2, (W - padL - padR) / n * 0.65);
      for (let i = 0; i < n; i++) {
        const v = s.data[i]; if (v == null) continue;
        ctx.fillStyle = v >= 0 ? CHART_THEME.up : CHART_THEME.down;
        ctx.fillRect(X(i, n) - bw / 2, Math.min(Y(0), Y(v)), bw, Math.abs(Y(v) - Y(0)) || 1);
      }
      continue;
    }
    ctx.strokeStyle = s.color; ctx.lineWidth = s.width || 2.2;
    if (s.dash) ctx.setLineDash([6, 5]); else ctx.setLineDash([]);
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < n; i++) {
      const v = s.data[i]; if (v == null) continue;
      if (!started) { ctx.moveTo(X(i, n), Y(v)); started = true; } else ctx.lineTo(X(i, n), Y(v));
    }
    ctx.stroke(); ctx.setLineDash([]);
    if (s.fill) {
      ctx.lineTo(X(n - 1, n), Y(Math.max(lo, 0))); ctx.lineTo(X(0, n), Y(Math.max(lo, 0)));
      ctx.closePath(); ctx.fillStyle = s.fill; ctx.fill();
    }
  }
  // hover
  canvas.onmousemove = (ev) => {
    if (!tip) return;
    const rect = canvas.getBoundingClientRect();
    const x = (ev.clientX - rect.left) * (W / rect.width);
    const n = nMax;
    const i = Math.max(0, Math.min(n - 1, Math.round((x - padL) / Math.max(1, (W - padL - padR)) * (n - 1))));
    const bits = seriesList.map(s => {
      const v = s.data[i];
      return v == null ? null : `${s.name || ''}${s.name ? ' ' : ''}${Number(v).toFixed(2)}`;
    }).filter(Boolean);
    const lab = (opts.labels && opts.labels[i]) ? opts.labels[i] + ' · ' : '';
    tip.textContent = lab + bits.join(' · ');
    tip.classList.add('on');
    tip.style.left = Math.min(rect.width - 120, Math.max(8, ev.clientX - rect.left + 12)) + 'px';
    tip.style.top = Math.max(8, ev.clientY - rect.top - 28) + 'px';
  };
  canvas.onmouseleave = () => { if (tip) tip.classList.remove('on'); };
}
let perfChartsHost = null;   // 카드 4장을 심어 둔 #perf-charts — 같은 호스트면 다시 만들지 않는다
let perfSeriesRequest = 0, perfPaintRequest = 0;
const perfChartIds = ['ch-daily', 'ch-mtm', 'ch-growth', 'ch-uw'];
function renderPerfCharts(s, rebuild) {
  const daily = sliceSeries(s.daily || [], perfPeriod, 'date');
  const mtm = sliceSeries(s.mtm_curve || [], perfPeriod, 'ts');
  const growth = sliceSeries(s.growth_curve || [], perfPeriod, 'date');
  const uw = sliceSeries(s.underwater || [], perfPeriod, 'date');
  const bench = s.growth_benchmark || [];
  // 15초 폴링마다 호스트를 갈아끼우면 차트 4개가 매번 파괴·재생성되고 대표님 줌이 리셋된다.
  // 카드가 이미 살아 있으면 데이터만 다시 싣는다(기간 전환 등 재구성이 필요할 때만 rebuild).
  const host = $('perf-charts');
  if (!host) return;
  const paint = ++perfPaintRequest;
  host.classList.add('performance-chart-grid');
  if (rebuild || perfChartsHost !== host || !host.querySelector('#ch-daily-lwc')) {
    perfChartIds.forEach(lwcSeriesDispose);
    host.innerHTML = chartCard('ch-daily', 'KST 달력일별 실현손익 (USDT)', '무거래일 포함 · 막대 · 빨강 이익 · 파랑 손실') +
      chartCard('ch-mtm', '시가평가 자산 (%)', '실현+미실현 · 회색=실현만') +
      chartCard('ch-growth', '성장 vs BTC (%)', '실선 내 성장 · 점선 BTC') +
      chartCard('ch-uw', '언더워터 (고점 대비 %)', '');
    perfChartsHost = host;
  }
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (paint !== perfPaintRequest || host !== $('perf-charts')) return;
    paintSeriesChart('ch-daily', [
      { data: daily.map(d => d.pnl), bars: true, name: '일 PnL' },
      { data: daily.map(d => d.cumulative), color: CHART_THEME.text, width: 1.5, name: '누적' },
    ], { zero: true, labels: daily.map(d => d.date + (d.observed_zero === true ? ' · 관측 0' : '')), times: daily.map(d => chartDaySec(d.date)), digits: 0 });
    paintSeriesChart('ch-mtm', [
      { data: mtm.map(p => p.equity_pct), color: CHART_THEME.up, name: '시가%' },
      { data: mtm.map(p => p.realized_pct), color: CHART_THEME.secondary, width: 1.5, name: '실현%' },
    ], { zero: true, labels: mtm.map(p => (p.ts || '').slice(0, 10)), times: mtm.map(p => chartTsSec(p.ts)), digits: 1 });
    const gDates = growth.map(p => p.date);
    const bMap = Object.fromEntries(bench.map(p => [p.date, p.btc_cum_pct]));
    paintSeriesChart('ch-growth', [
      { data: growth.map(p => p.growth_pct), color: CHART_THEME.up, name: '성장' },
      { data: gDates.map(d => bMap[d] ?? null), color: CHART_THEME.secondary, width: 1.5, dash: true, name: 'BTC' },
    ], { zero: true, labels: gDates, times: gDates.map(chartDaySec), digits: 1 });
    paintSeriesChart('ch-uw', [
      { data: uw.map(p => p.drawdown_pct), color: CHART_THEME.down, fill: CHART_THEME.drawdownFill, name: '낙폭' },
    ], { zero: true, labels: uw.map(p => p.date), times: uw.map(p => chartDaySec(p.date)), digits: 1 });
  }));
}
function perfChartsFail(reason) {
  // 실패를 빈 화면으로 위장하지 않는다(T2 검수) — 사유를 그 자리에 표기.
  perfChartsHost = null;   // 카드가 사라졌다 = 다음 성공 렌더는 호스트부터 다시 만든다
  ++perfPaintRequest;
  perfChartIds.forEach(lwcSeriesDispose);
  lastPerfSeries = null;
  window._perfExtraStrip = '';
  paintPerfStrip();
  $('perf-charts').innerHTML =
    `<div class="empty">성과 시계열을 불러오지 못했습니다${reason ? ' — ' + esc(String(reason)) : ''}</div>`;
}
function paintPerfStrip() {
  const extra = (window._perfSecondaryStrip || '') + (window._perfExtraStrip || '');
  const html = (window._perfBaseStrip || '') + (extra
    ? `<details class="performance-metrics-details" data-fold="performance-secondary"><summary>승률·비용·자산곡선 지표</summary><div class="strip performance-secondary-strip">${extra}</div></details>` : '');
  if (typeof setTradeHTML === 'function') setTradeHTML('perf-strip', html);
  else setIfChanged('perf-strip', html);
}
function loadPerfCharts() {
  const request = ++perfSeriesRequest;
  return fetch('/api/perf_series').then(r => { if (!r.ok) throw new Error('성과 시계열 조회 실패'); return r.json(); }).then(s => {
    if (request !== perfSeriesRequest) return;
    if (!s.available) { perfChartsFail(s.reason); return; }
    lastPerfSeries = s;
    const k = s.kpi || {};
    const badge = k.reconstruction_verified === true
      ? '<span class="chip dim">원장 재구성 검증됨</span>'
      : (k.reconstruction_verified === false ? '<span class="chip bad">재구성 검증 실패</span>'
        : '<span class="chip dim">재구성 미검증</span>');
    const mtmPct = (k.final_equity != null && k.seed) ? 100 * (k.final_equity / k.seed - 1) : null;
    window._perfExtraStrip =
      cell('시가평가', k.final_equity != null
        ? `${num(k.final_equity)}${mtmPct != null ? ' ' + pct(mtmPct) : ''}` : MISSING_DISPLAY) +
      cell('미실현', fmtQuoteWithPct(k.unrealized_now, k.seed)) +
      cell('최대 낙폭', k.max_drawdown_pct != null ? pct(k.max_drawdown_pct) : MISSING_DISPLAY) +
      cell('BTC 알파', k.alpha_vs_btc_pct != null ? pct(k.alpha_vs_btc_pct) : `<span class="missing" style="font-size:11px">${MISSING_DISPLAY} · ${esc(k.alpha_blank_reason || '사유 미기재')}</span>`) +
      `<div class="cell"><span class="k">원장 검증</span><span class="v sm">${badge}</span></div>`;
    paintPerfStrip();
    renderPerfCharts(s);
  }).catch(err => { if (request === perfSeriesRequest) perfChartsFail(err && err.message); });
}

