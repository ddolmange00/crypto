/*
 * 데스크 차트 렌더 하니스 (U3) — 브라우저 없이 렌더 이음매를 실행해 3분기를 잠근다.
 *
 *   ① lib-loaded   : lightweight-charts 가 있으면 그쪽으로 그리고 캔버스는 손대지 않는다
 *   ② lib-failed   : 스크립트 로드 실패(오프라인) = 기존 캔버스 렌더로 폴백 + 재시도 폭주 없음
 *   ③ legacy no-data: 캔들 0건 = 예외 없이 조용히 기존 거동(빈 캔버스 / '데이터 없음')
 *
 * 검증 대상은 **우리 이음매**다. 실제 lightweight-charts 는 canvas/ResizeObserver 가 필요해
 * node 에서 못 띄우므로, 라이브러리 자리에는 호출을 기록하는 스파이를 둔다. 스파이가 받는
 * API 이름·인자 모양은 v5.2.1 표준 번들과 typings.d.ts 로 대조한 것이다(세션 증거).
 *
 * 실행: node tests/desk_chart_harness.mjs      (실패 시 exit 1 + 사유 출력)
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const HERE = dirname(fileURLToPath(import.meta.url));
const UI_PATH = process.env.DESK_UI_PATH || join(HERE, '..', 'scripts', 'ops', 'desk', 'shell.html');
const UI_DIR = dirname(UI_PATH);

const failures = [];
const notes = [];
function check(name, cond, detail) {
  if (cond) notes.push(`  ok   ${name}`);
  else failures.push(`  FAIL ${name}${detail ? ' — ' + detail : ''}`);
}

/* ── DOM 스텁 (렌더 이음매가 실제로 만지는 표면만) ────────────────────────── */
function makeCtx() {
  const ops = [];
  const target = {
    ops,
    setLineDash: (...a) => ops.push(['setLineDash', ...a]),
    // 백킹 스토어 배율(devicePixelRatio) 보정이 만지는 표면 — 좌표계는 ×2 공간 그대로다.
    setTransform: (...a) => ops.push(['setTransform', ...a]),
    beginPath: () => ops.push(['beginPath']),
    moveTo: (...a) => ops.push(['moveTo', ...a]),
    lineTo: (...a) => ops.push(['lineTo', ...a]),
    stroke: () => ops.push(['stroke']),
    fill: () => ops.push(['fill']),
    closePath: () => ops.push(['closePath']),
    fillRect: (...a) => ops.push(['fillRect', ...a]),
    fillText: (...a) => ops.push(['fillText', ...a]),
    measureText: () => ({ width: 10 }),
  };
  return new Proxy(target, {
    set(obj, key, value) { obj[key] = value; ops.push(['set:' + String(key), value]); return true; },
  });
}

function makeElement(tag, id, doc) {
  const el = {
    tagName: String(tag || 'div').toUpperCase(),
    id: id || '',
    style: { display: '', width: '', height: '', cssText: '' },
    dataset: {},
    children: [],
    contains(child) { return child === el || el.children.some(c => c.contains?.(child)); },
    innerHTML: '',
    textContent: '',
    isConnected: true,
    clientWidth: 900,
    clientHeight: 360,
    width: 0,
    height: 0,
    onload: null,
    onerror: null,
    _ctx: null,
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c, on) { if (on) this._s.add(c); else this._s.delete(c); },
      contains(c) { return this._s.has(c); },
    },
    getContext() { if (!el._ctx) el._ctx = makeCtx(); return el._ctx; },
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 900, height: 360 }),
    appendChild(child) { el.children.push(child); doc._appended(child); return child; },
    insertBefore(child) { el.children.unshift(child); doc._appended(child); return child; },
    removeChild(child) { el.children = el.children.filter(c => c !== child); return child; },
    remove() { el.isConnected = false; },
    addEventListener() { },
    removeEventListener() { },
    querySelector(selector) { return selector.startsWith('#') && el.innerHTML.includes(`id="${selector.slice(1)}"`) ? doc.getElementById(selector.slice(1)) : null; },
    querySelectorAll: () => [],
    closest: () => null,
    getAttribute: () => null,
    setAttribute() { },
    removeAttribute() { },
    hasAttribute: () => false,
    focus() { },
    get firstChild() { return el.children[0] || null; },
  };
  return el;
}

function makeDocument(onScript) {
  const byId = new Map();
  const doc = {
    _appended(child) { if (child && child.tagName === 'SCRIPT') onScript(child); },
    getElementById(id) {
      if (!byId.has(id)) byId.set(id, makeElement(id.endsWith('chart') || id.startsWith('ch-') ? 'canvas' : 'div', id, doc));
      return byId.get(id);
    },
    createElement(tag) { return makeElement(tag, '', doc); },
    addEventListener() { },
    querySelector: () => null,
    querySelectorAll: () => [],
    _byId: byId,
  };
  doc.head = makeElement('head', 'head', doc);
  doc.body = makeElement('body', 'body', doc);
  return doc;
}

/* ── lightweight-charts 스파이 (v5.2.1 API 모양) ─────────────────────────── */
function makeLibSpy() {
  const log = { charts: [], seriesMarkers: [] };
  const mkSeries = (kind) => {
    const s = {
      kind, data: null, options: {}, priceLines: [], primitives: [],
      setData(d) { s.data = d; },
      applyOptions(o) { Object.assign(s.options, o); },
      createPriceLine(o) { const line = { ...o }; s.priceLines.push(line); return line; },
      removePriceLine(line) { s.priceLines = s.priceLines.filter(x => x !== line); },
      attachPrimitive(p) {
        s.primitives.push(p);
        if (p.attached) p.attached({ chart: null, series: s, requestUpdate: () => { }, horzScaleBehavior: null });
      },
      priceScale: () => ({ applyOptions(o) { s.scaleOptions = o; } }),
      priceToCoordinate: (p) => (p == null ? null : 100 - p / 1000),
    };
    return s;
  };
  const lib = {
    CandlestickSeries: { t: 'Candlestick' },
    HistogramSeries: { t: 'Histogram' },
    LineSeries: { t: 'Line' },
    AreaSeries: { t: 'Area' },
    BaselineSeries: { t: 'Baseline' },
    LineStyle: { Solid: 0, Dotted: 1, Dashed: 2, LargeDashed: 3, SparseDotted: 4 },
    CrosshairMode: { Normal: 1, Magnet: 0 },
    version: () => '5.2.1-spy',
    createChart(container, options) {
      const chart = {
        container, options, series: [], removed: false, fitted: 0, crosshairHandlers: [],
        addSeries(def, opts) { const s = mkSeries(def.t); s.options = { ...opts }; chart.series.push(s); return s; },
        removeSeries(s) { chart.series = chart.series.filter(x => x !== s); },
        removePriceLine() { },
        remove() { chart.removed = true; },
        timeScale: () => ({ fitContent() { chart.fitted += 1; } }),
        subscribeCrosshairMove(h) { chart.crosshairHandlers.push(h); },
        applyOptions(o) { Object.assign(chart.options, o); },
      };
      log.charts.push(chart);
      return chart;
    },
    createSeriesMarkers(series, markers) {
      const api = { series, markers, setMarkers(m) { api.markers = m; } };
      log.seriesMarkers.push(api);
      return api;
    },
  };
  return { lib, log };
}

/* ── 샌드박스 (공통 셸 + 여섯 JS 모듈을 서버 순서로 실행) ────────────────── */
const HTML = readFileSync(UI_PATH, 'utf-8');
const commonMatch = HTML.match(/<script>\s*(const H =[\s\S]*?)<\/script>/);
if (!commonMatch) throw new Error('공통 셸 스크립트를 찾지 못했습니다');
const common = commonMatch[1];
const modules = ['charts.js', 'ops.js', 'opportunity.js', 'portfolio.js', 'research.js', 'learning.js']
  .map(name => readFileSync(join(UI_DIR, name), 'utf-8'));
const SRC = [common, ...modules].join('\n');
// 하니스 전용 후미(프로덕션 파일 미변경): 스크립트 렉시컬 스코프의 상태를 관측·주입한다.
const EPILOGUE = `
;globalThis.__probe = () => ({ lwcState, LWC_SRC, TV_ATTRIB, lastPerfSeries, lastWatch });
;globalThis.__setWatch = (v) => { lastWatch = v; };
;globalThis.__setPerf = (v) => { lastPerfSeries = v; };
;globalThis.__setPage = (v) => { curPage = v; };
;globalThis.__seriesCount = () => lwcSeriesCharts.size;
;globalThis.__setTradingView = v => { deskViews.trading = v; };
`;

function boot({ scriptMode }) {
  const scripts = [];
  let libSpy = null;
  const doc = makeDocument((el) => {
    scripts.push(el.src);
    if (scriptMode === 'ok') {
      libSpy = makeLibSpy();
      sandbox.window.LightweightCharts = libSpy.lib;
      if (el.onload) el.onload();
    } else if (scriptMode !== 'defer' && el.onerror) {
      el.onerror();
    }
  });
  const sandbox = {
    console: { log() { }, warn() { }, error() { }, debug() { } },
    addEventListener() { },
    removeEventListener() { },
    document: doc,
    location: { hash: '' },
    Date, Math, JSON, Object, Array, Number, String, Boolean, Map, Set, Promise, Error, isFinite, isNaN, parseFloat, parseInt,
    setTimeout: () => 0,            // 결정론: 타이머는 돌지 않는다(로더 타임아웃·boot 지연 포함)
    clearTimeout: () => { },
    setInterval: () => 0,
    clearInterval: () => { },
    requestAnimationFrame: (fn) => { fn(); return 0; },
    fetch: () => new Promise(() => { }),   // 영원히 미결 = boot() 이 부작용 없이 멈춘다
    localStorage: { getItem: () => null, setItem() { }, removeItem() { } },
    ResizeObserver: class { observe() { } unobserve() { } disconnect() { } },
    devicePixelRatio: 2,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  new vm.Script(SRC + EPILOGUE, { filename: 'desk-v2-bundle.js' }).runInContext(sandbox);
  return { sandbox, doc, scripts, getLib: () => libSpy };
}

/* ── 고정 입력 (관찰 페이로드 모양 = /api/observe) ────────────────────────── */
const T0 = Date.UTC(2026, 7, 18, 0, 0, 0);
const TF = 900000;
const CANDLES = Array.from({ length: 30 }, (_, i) => ({
  t: T0 + i * TF,
  o: 60000 + i * 10, h: 60050 + i * 10, l: 59950 + i * 10, c: 60020 + i * 10,
  v: 100 + i,
}));
/* 차트 구조 입력 = /api/observe 의 live_structure (2026-09-05): 차트는 원시 levels 가 아니라
   서버가 병합해 낸 zones 를 그린다. levels.nodes 는 구조 시간축(1h+) 매물대만 쓰인다. */
const STRUCTURE = {
  separation_fraction: 0.001,
  zones: {
    supports: [{ role: 'support', low: 59450, mid: 59500, high: 59560, strength: 0.8,
                 confluence: 2, timeframes: ['1h', '4h'], kinds: ['swing'], touch_count: 3 }],
    resistances: [{ role: 'resistance', low: 60760, mid: 60800, high: 60850, strength: 0.6,
                    confluence: 1, timeframes: ['1h'], kinds: ['swing'], touch_count: 2 }],
    micro_supports: [{ role: 'support', low: 60150, mid: 60180, high: 60200, strength: 0.3,
                       confluence: 1, timeframes: ['15m'], kinds: ['vpvr_hvn'], touch_count: 2 }],
    micro_resistances: [],
  },
  levels: {
    nodes: [
      { price: 60300, role: 'node', structural: true, timeframe: '1h', timeframes: ['1h'],
        kind: '매물대 중심 (POC)' },
      { price: 60240, role: 'node', structural: false, timeframe: '15m', timeframes: ['15m'],
        kind: '매물대 (고밀집)' },
    ],
  },
};
const PLAN = {
  side: 'long', stop: 59800, tp1: 60900,
  entry_low: 60100, entry_high: 60250,
  pending_legs: [{ leg_id: 'leg-1', role: 'core', entry_low: 60100, entry_high: 60250 }],
};
const MARKERS = [
  { ts: new Date(T0 + 5 * TF).toISOString(), price: 60070, entry: true },
  { ts: new Date(T0 + 20 * TF).toISOString(), price: 60220, entry: false },
];
const DAILY = Array.from({ length: 12 }, (_, i) => ({
  date: `2026-08-${String(i + 1).padStart(2, '0')}`, pnl: i % 3 === 0 ? -12.5 : 8.25, cumulative: i * 3,
}));

/* ── ① lib-loaded ────────────────────────────────────────────────────────── */
{
  const spy = makeLibSpy();
  const h = boot({ scriptMode: 'ok' });
  h.sandbox.window.LightweightCharts = spy.lib;

  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true);

  const canvas = h.doc.getElementById('bot-chart');
  const box = h.doc.getElementById('bot-chart-lwc');
  check('①-1 캔버스 렌더러 미사용', (canvas._ctx?.ops.length || 0) === 0, `ops=${canvas._ctx?.ops.length}`);
  check('①-2 lwc 컨테이너 표시 / 캔버스 숨김', box.style.display === '' && canvas.style.display === 'none',
    `box=${box.style.display} canvas=${canvas.style.display}`);
  const chart = spy.log.charts[0];
  check('①-3 차트 1개 생성', spy.log.charts.length === 1, `charts=${spy.log.charts.length}`);
  const candleS = chart?.series.find(s => s.kind === 'Candlestick');
  const volS = chart?.series.find(s => s.kind === 'Histogram');
  check('①-4 캔들 시리즈 = 전 캔들', candleS?.data?.length === CANDLES.length, `n=${candleS?.data?.length}`);
  check('①-5 캔들 시간축 = 초 단위 오름차순', candleS?.data?.[0]?.time === Math.floor(T0 / 1000)
    && candleS.data.every((b, i, a) => i === 0 || b.time > a[i - 1].time), `t0=${candleS?.data?.[0]?.time}`);
  check('①-6 거래량 히스토그램 = 전 캔들 + 방향색', volS?.data?.length === CANDLES.length
    && /rgba\(255,69,58/.test(volS.data[1].color), `n=${volS?.data?.length}`);
  check('①-7 거래량 = 오버레이 스케일(가격축 분리)', volS?.options?.priceScaleId === ''
    && volS?.scaleOptions?.scaleMargins?.top === 0.88, JSON.stringify(volS?.scaleOptions));
  const titles = (candleS?.priceLines || []).map(l => l.title);
  check('①-8 구조 구간 = 근거(TF·합류·확인) 라벨 있는 중심선',
    titles.includes('지지 · 1h+4h · 2중 합류 · 3회 확인') && titles.includes('저항 · 1h · 2회 확인'),
    titles.join('|'));
  check('①-8b 굵기 = 증거 서수(합류 2 이상 또는 확인 3회 이상 → 2, 아니면 1)',
    (candleS?.priceLines || []).find(l => /^지지 ·/.test(l.title || ''))?.lineWidth === 2
    && (candleS?.priceLines || []).find(l => /^저항 ·/.test(l.title || ''))?.lineWidth === 1,
    JSON.stringify((candleS?.priceLines || []).map(l => [l.title, l.lineWidth])));
  check('①-8c 구간 경계 = 라벨 없는 옅은 두 줄',
    (candleS?.priceLines || []).filter(l => l.title === '' && l.lineStyle === spy.lib.LineStyle.SparseDotted).length >= 2,
    JSON.stringify(candleS?.priceLines));
  check('①-9 단기 구간 = 라벨 없는 얇은 선',
    (candleS?.priceLines || []).some(l => l.title === '' && l.lineWidth === 1 && l.axisLabelVisible === false),
    JSON.stringify(candleS?.priceLines));
  check('①-9b 저TF 매물대는 그리지 않는다(구조 1h+ 만)',
    !(candleS?.priceLines || []).some(l => Math.abs(l.price - 60240) < 1e-9),
    JSON.stringify((candleS?.priceLines || []).map(l => l.price)));
  check('①-10 도면 대기손절/대기익절 선', titles.includes('대기손절') && titles.includes('대기익절'), titles.join('|'));
  check('①-11 세로 창 = 캔버스와 같은 lo/hi 강제', typeof candleS?.options?.autoscaleInfoProvider === 'function'
    && candleS.options.autoscaleInfoProvider().priceRange.minValue < 59500, '');
  const band = candleS?.primitives?.[0];
  check('①-12 진입밴드 primitive 부착 + 밴드 1개', !!band && band.paneViews()[0].zOrder() === 'bottom', '');
  const bandOps = [];
  band?.paneViews()[0].renderer().draw({
    useMediaCoordinateSpace: (fn) => fn({ context: { set fillStyle(v) { bandOps.push(['style', v]); }, fillRect: (...a) => bandOps.push(['fillRect', ...a]) }, mediaSize: { width: 800, height: 360 } }),
  });
  check('①-13 진입밴드 = 팬 전폭 사각형 1개', bandOps.filter(o => o[0] === 'fillRect').length === 1
    && bandOps.some(o => o[0] === 'style' && /255,214,10/.test(o[1])), JSON.stringify(bandOps));
  const mk = spy.log.seriesMarkers[0]?.markers || [];
  check('①-14 진입/청산 마커 2개(화살표)', mk.length === 2 && mk[0].shape === 'arrowUp' && mk[1].shape === 'arrowDown',
    JSON.stringify(mk));
  check('①-15 마커 시간 = 캔들 시각에 스냅', mk.every(m => candleS.data.some(b => b.time === m.time)), JSON.stringify(mk));

  // 통계 차트도 같은 이음매를 탄다
  h.sandbox.paintSeriesChart('ch-daily', [
    { data: DAILY.map(d => d.pnl), bars: true, name: '일 PnL' },
    { data: DAILY.map(d => d.cumulative), color: 'rgba(245,245,247,0.55)', width: 1.5, name: '누적' },
  ], { zero: true, labels: DAILY.map(d => d.date), times: DAILY.map(d => h.sandbox.chartDaySec(d.date)), digits: 0 });
  const perfChart = spy.log.charts[1];
  const perfCanvas = h.doc.getElementById('ch-daily');
  check('①-16 통계 차트 = 막대+선 시리즈', perfChart?.series.map(s => s.kind).join(',') === 'Histogram,Line',
    perfChart?.series.map(s => s.kind).join(','));
  check('①-17 통계 차트도 캔버스 미사용', (perfCanvas._ctx?.ops.length || 0) === 0, `ops=${perfCanvas._ctx?.ops.length}`);
  check('①-18 막대 부호별 색', perfChart?.series[0].data[0].color.includes('10,132,255'), '');
  check('①-19 크로스헤어 툴팁 배선', perfChart?.crosshairHandlers.length === 1, '');

  // 귀속 표기(설정으로 끌 수 없는 템플릿 상수)
  const attrib = h.sandbox.__probe().TV_ATTRIB;
  check('①-20 귀속 링크 상수', /Charts by/.test(attrib) && /https:\/\/www\.tradingview\.com\//.test(attrib), attrib);
  check('①-21 통계 카드에 귀속 배선', /Charts by/.test(h.sandbox.chartCard('ch-x', '제목', '')), '');
  h.sandbox.buildWatchSkeleton();
  const watchHtml = h.doc.getElementById('watch-main').innerHTML;
  check('①-22 관찰 차트 카드에 귀속 + 두 컨테이너',
    /Charts by/.test(watchHtml) && /id="bot-chart-lwc"/.test(watchHtml) && /<canvas id="bot-chart"/.test(watchHtml), '');
}

/* ── ② lib-failed → 캔버스 폴백 ──────────────────────────────────────────── */
{
  const h = boot({ scriptMode: 'fail' });
  h.sandbox.__setWatch({ candles: CANDLES });
  h.sandbox.__setPage('watch');

  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true);
  const canvas = h.doc.getElementById('bot-chart');
  const box = h.doc.getElementById('bot-chart-lwc');
  const ops = canvas._ctx?.ops || [];
  check('②-1 CDN 1회 시도', h.scripts.length === 1 && /lightweight-charts@5\.2\.1/.test(h.scripts[0]), h.scripts.join('|'));
  check('②-2 로드 실패 판정', h.sandbox.__probe().lwcState === 'failed', h.sandbox.__probe().lwcState);
  check('②-3 캔버스 렌더 수행', ops.length > 50, `ops=${ops.length}`);
  check('②-4 캔들 몸통 + 심지', ops.some(o => o[0] === 'fillRect') && ops.some(o => o[0] === 'stroke'), '');
  check('②-5 구간 라벨(현재가 기준 역할 + 근거 줄)',
    ops.some(o => o[0] === 'fillText' && /^저항 /.test(String(o[1])))
    && ops.some(o => o[0] === 'fillText' && /^지지 /.test(String(o[1])))
    && ops.some(o => o[0] === 'fillText' && /1h\+4h/.test(String(o[1]))), '');
  check('②-6 도면 대기손절/대기익절 라벨', ops.some(o => o[0] === 'fillText' && /대기손절/.test(String(o[1])))
    && ops.some(o => o[0] === 'fillText' && /대기익절/.test(String(o[1]))), '');
  const bandIdx = ops.findIndex(o => o[0] === 'set:fillStyle' && /255,214,10/.test(String(o[1])));
  check('②-7 진입밴드 음영(노랑) = 전폭 사각형', bandIdx > 0 && ops[bandIdx + 1]?.[0] === 'fillRect'
    && ops[bandIdx + 1][3] > 1000, JSON.stringify(ops[bandIdx + 1]));
  check('②-8 마커 ▲▼', ops.some(o => o[0] === 'fillText' && String(o[1]) === '▲')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '▼'), '');
  check('②-9 컨테이너 전환', box.style.display === 'none' && canvas.style.display === '', '');

  // 폴링(재렌더)에서 CDN 을 다시 때리지 않는다 — 실패는 실패로 유지.
  // 로더 promise 의 .then 이 실제로 돌아간 뒤(마이크로태스크 flush) 다시 그려야 유효한 검증이다.
  await Promise.resolve();
  await Promise.resolve();
  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true);
  check('②-10 재시도 폭주 없음', h.scripts.length === 1, `scripts=${h.scripts.length}`);

  h.sandbox.paintSeriesChart('ch-daily', [
    { data: DAILY.map(d => d.pnl), bars: true, name: '일 PnL' },
  ], { zero: true, labels: DAILY.map(d => d.date), times: DAILY.map(d => h.sandbox.chartDaySec(d.date)), digits: 0 });
  const perfOps = h.doc.getElementById('ch-daily')._ctx?.ops || [];
  check('②-11 통계 차트도 캔버스 폴백', perfOps.some(o => o[0] === 'fillRect'), `ops=${perfOps.length}`);
}

/* ── ③ legacy no-data ────────────────────────────────────────────────────── */
{
  const spy = makeLibSpy();
  const h = boot({ scriptMode: 'ok' });
  h.sandbox.window.LightweightCharts = spy.lib;

  let threw = null;
  try { h.sandbox.paintWatchChart([], [], {}, null, TF, false); } catch (e) { threw = e; }
  const canvas = h.doc.getElementById('bot-chart');
  check('③-1 무데이터 예외 없음', threw === null, String(threw));
  check('③-2 무데이터 = 라이브러리 차트 미생성', spy.log.charts.length === 0, `charts=${spy.log.charts.length}`);
  check('③-3 무데이터 = 캔버스 경로(기존 거동, 빈 렌더)',
    canvas.style.display === '' && (canvas._ctx?.ops.length || 0) === 0, `ops=${canvas._ctx?.ops.length}`);

  let threw2 = null;
  try { h.sandbox.paintSeriesChart('ch-uw', [{ data: [], color: '#0A84FF', name: '낙폭' }], { zero: true, labels: [], times: [], digits: 1 }); }
  catch (e) { threw2 = e; }
  const uwOps = h.doc.getElementById('ch-uw')._ctx?.ops || [];
  check('③-4 통계 무데이터 예외 없음', threw2 === null, String(threw2));
  check('③-5 통계 무데이터 = 캔버스 "데이터 없음" 표기',
    uwOps.some(o => o[0] === 'fillText' && String(o[1]) === '데이터 없음'), JSON.stringify(uwOps));
  check('③-6 시간축 없는 시리즈는 라이브러리로 가지 않는다', spy.log.charts.length === 0, `charts=${spy.log.charts.length}`);
}

/* ── ④ 지연 도착: 캔버스로 먼저 그린 뒤 라이브러리가 오면 스스로 승격한다 ── */
{
  const h = boot({ scriptMode: 'ok' });   // window.LightweightCharts 를 미리 넣지 않는다
  const series = {
    daily: DAILY, mtm_curve: [], growth_curve: [], underwater: [], growth_benchmark: [],
  };
  h.sandbox.__setPerf(series);
  h.sandbox.paintSeriesChart('ch-daily', [{ data: DAILY.map(d => d.pnl), bars: true, name: '일 PnL' }],
    { zero: true, labels: DAILY.map(d => d.date), times: DAILY.map(d => h.sandbox.chartDaySec(d.date)), digits: 0 });
  const canvasOps = h.doc.getElementById('ch-daily')._ctx?.ops || [];
  check('④-1 도착 전 = 캔버스 렌더', canvasOps.some(o => o[0] === 'fillRect'), `ops=${canvasOps.length}`);
  check('④-2 CDN 요청 1회', h.scripts.length === 1, `scripts=${h.scripts.length}`);

  await Promise.resolve();
  await Promise.resolve();
  check('④-3 도착 후 상태 = ready', h.sandbox.__probe().lwcState === 'ready', h.sandbox.__probe().lwcState);
  const spy = h.getLib();
  check('④-4 도착 후 자동 재렌더(소비자 재배선)', spy.log.charts.length >= 1, `charts=${spy.log.charts.length}`);
  const daily = spy.log.charts.find(c => c.series.some(s => s.kind === 'Histogram'));
  check('④-5 재렌더가 실데이터를 실었다', daily?.series[0].data?.length === DAILY.length, `n=${daily?.series[0].data?.length}`);
}

/* TV's compact states must recover and ignore responses for a replaced view. */
{
  const h = boot({ scriptMode: 'fail' });
  const box = h.doc.getElementById('tv-box');
  h.sandbox.mountTv(null);
  check('⑤-1 TV 심볼 없음 = 사유 표시·외부 요청 0', box.dataset.state === 'empty' && box.innerHTML.includes('식별자') && h.scripts.length === 0);
  h.sandbox.mountTv('SAMPLE:A');
  check('⑤-2 TV 요청 중 = loading 상태', box.dataset.state === 'loading');
  await Promise.resolve(); await Promise.resolve();
  check('⑤-3 TV 로드 실패 = 오류 상태·사유', box.dataset.state === 'error' && box.innerHTML.includes('차트 로드 실패'));
  h.sandbox.mountTv('SAMPLE:A');
  await Promise.resolve(); await Promise.resolve();
  check('⑤-4 TV 실패 후 같은 심볼 재시도 가능', h.scripts.length === 2 && box.dataset.state === 'error');
}
{
  const h = boot({ scriptMode: 'defer' });
  const box = h.doc.getElementById('tv-box');
  const mounted = [];
  h.sandbox.mountTv('SAMPLE:A');
  h.sandbox.mountTv('SAMPLE:A');
  h.sandbox.mountTv('SAMPLE:B');
  h.sandbox.TradingView = { widget: function (options) { mounted.push(options.symbol); } };
  h.doc.head.children[0].onload();
  await Promise.resolve(); await Promise.resolve();
  check('⑤-5 TV 중복 요청 억제·이전 심볼 응답 무시', h.scripts.length === 1 && mounted.join() === 'SAMPLE:B');
  check('⑤-6 TV 위젯 장착 = ready 상태', box.dataset.state === 'ready');
  h.sandbox.mountTv('SAMPLE:B');
  check('⑤-7 TV 같은 위젯 재장착 없음', mounted.length === 1);
  h.sandbox.TradingView.widget = function () { throw new Error('widget failed'); };
  h.sandbox.mountTv('SAMPLE:C');
  check('⑤-8 TV 생성자 실패도 compact 오류', box.dataset.state === 'error' && box.innerHTML.includes('차트 로드 실패'));
}
{
  const h = boot({ scriptMode: 'defer' });
  h.sandbox.mountTv('SAMPLE:A');
  const replacement = makeElement('div', 'tv-box', h.doc);
  h.doc._byId.set('tv-box', replacement);
  let mounted = 0;
  h.sandbox.TradingView = { widget: function () { mounted++; } };
  h.doc.head.children[0].onload();
  await Promise.resolve(); await Promise.resolve();
  check('⑤-9 TV 늦은 응답은 교체된 화면을 덮지 않음', mounted === 0 && replacement.innerHTML === '');
}

/* Four sibling cards share a grid; polling retains chart instances and the user's range. */
{
  const h = boot({scriptMode:'ok'}), spy = makeLibSpy();
  h.sandbox.LightweightCharts = spy.lib;
  const data = {daily:DAILY,
    mtm_curve:DAILY.map(d=>({ts:d.date+'T00:00:00Z',equity_pct:d.cumulative,realized_pct:d.pnl})),
    growth_curve:DAILY.map(d=>({date:d.date,growth_pct:d.cumulative})),
    underwater:DAILY.map(d=>({date:d.date,drawdown_pct:-Math.abs(d.pnl)})),
    growth_benchmark:DAILY.map(d=>({date:d.date,btc_cum_pct:2}))};
  h.sandbox.renderPerfCharts(data);
  const host=h.doc.getElementById('perf-charts'), first=[...spy.log.charts];
  check('⑥-1 성과 격자 = 네 개 직접 카드·중첩 열 없음',host.classList.contains('performance-chart-grid') &&
    (host.innerHTML.match(/class="card t1 chart-card"/g)||[]).length===4 && !/class="(?:cols|col)\b/.test(host.innerHTML));
  check('⑥-2 4개 실데이터 차트 생성',first.length===4 && h.sandbox.__seriesCount()===4);
  const mtm=first.find(c=>c.container.id==='ch-mtm-lwc');
  check('⑥-3 시가·실현 수학 보존',mtm.series[0].data[3].value===DAILY[3].cumulative && mtm.series[1].data[3].value===DAILY[3].pnl);
  const growth=first.find(c=>c.container.id==='ch-growth-lwc');
  check('⑥-4 BTC 날짜 결합 보존',growth.series[1].data.every(p=>p.value===2));
  h.sandbox.renderPerfCharts(data);
  check('⑥-5 폴링 차트·줌 유지',spy.log.charts.length===4 && first.every(c=>!c.removed&&c.fitted===1));
  h.sandbox.renderPerfCharts(data,true);
  check('⑥-6 기간 변경 시 기존 네 차트 정리',first.every(c=>c.removed) && h.sandbox.__seriesCount()===4 && spy.log.charts.length===8);
  h.sandbox.perfChartsFail('fixture failure');
  check('⑥-7 실패 시 타이머·차트 잔존 없음',spy.log.charts.every(c=>c.removed) && h.sandbox.__seriesCount()===0 && /fixture failure/.test(host.innerHTML));
  h.sandbox.renderPerfCharts(data);
  check('⑥-8 실패 후 네 차트 복구',h.sandbox.__seriesCount()===4 && spy.log.charts.length===12);
  h.sandbox.paintSeriesChart('ch-daily',[{data:[]}],{times:[]});
  check('⑥-9 무데이터 폴백 시 숨은 차트 해제',h.sandbox.__seriesCount()===3 && spy.log.charts[8].removed);
}
{
  const h=boot({scriptMode:'fail'}), requests=[];
  h.sandbox.fetch=()=>new Promise(resolve=>requests.push(resolve));
  const old=h.sandbox.loadPerfCharts(), latest=h.sandbox.loadPerfCharts();
  requests[1]({ok:true,json:async()=>({available:false,reason:'new failure'})});
  await latest;
  requests[0]({ok:true,json:async()=>({available:true,daily:DAILY,kpi:{}})});
  await old;
  check('⑥-10 오래된 시계열 응답은 최신 오류를 덮지 않음',h.doc.getElementById('perf-charts').innerHTML.includes('new failure') && h.sandbox.__probe().lastPerfSeries===null);
}

{
  for (const view of ['performance','history','rejected']) {
    const h=boot({scriptMode:'fail'}), requests=[];
    h.sandbox.fetch=url=>{requests.push(url);return new Promise(()=>{});};
    h.sandbox.__setTradingView(view);
    h.sandbox.loadOps();
    check('⑦ '+view+' 필요한 API만 로드',view==='performance'
      ? requests.includes('/api/perf_series')&&!requests.includes('/api/trade')
      : view==='history' ? requests.includes('/api/trade')&&requests.some(u=>u.includes('page_size=10'))&&!requests.includes('/api/perf_series')
      : requests.length===0,requests.join(', '));
  }
}

const total = notes.length + failures.length;
console.log(`desk chart render harness — ${total - failures.length}/${total} pass`);
for (const n of notes) console.log(n);
for (const f of failures) console.log(f);
if (failures.length) {
  console.log(`\n${failures.length}건 실패`);
  process.exit(1);
}
