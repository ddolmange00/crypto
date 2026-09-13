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
 * 기본: node tests/desk_chart_harness.mjs — 현재 활성 인라인 차트 61개 계약.
 * 비활성 모듈 호환성(⑤~⑧ 포함):
 *   node tests/desk_chart_harness.mjs --dormant-modules --compat-shell <이전 모듈형 shell.html>
 * 이전 모듈형 셸은 명시적인 fixture 입력이며 현재 앱 검증 합계에 포함하지 않는다.
 * 실패 시 exit 1 + 사유 출력.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const HERE = dirname(fileURLToPath(import.meta.url));
const DEFAULT_UI_PATH = join(HERE, '..', 'scripts', 'ops', 'desk', 'shell.html');
const DORMANT_MODULES = process.argv.includes('--dormant-modules');
const compatIndex = process.argv.indexOf('--compat-shell');
const compatShell = compatIndex < 0 ? null : process.argv[compatIndex + 1];
if (DORMANT_MODULES && (!compatShell || compatShell.startsWith('--'))) {
  throw new Error('--dormant-modules requires --compat-shell <previous modular shell.html>; the active inline shell cannot stand in for it.');
}
if (!DORMANT_MODULES && compatIndex >= 0) throw new Error('--compat-shell is only valid with --dormant-modules');
const UI_PATH = DORMANT_MODULES ? compatShell : (process.env.DESK_UI_PATH || DEFAULT_UI_PATH);
const UI_DIR = dirname(DEFAULT_UI_PATH);

const failures = [];
const notes = [];
function check(name, cond, detail) {
  if (cond) notes.push(`  ok   ${name}`);
  else failures.push(`  FAIL ${name}${detail ? ' — ' + detail : ''}`);
}

// Observe emitted ink, not production theme tokens or CSS/computed-style globals.
function rgba(color) {
  if (/^#[\da-f]{6}$/i.test(color || '')) {
    return [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16)).concat(1);
  }
  const m = String(color).match(/^rgba?\(([^)]+)\)$/);
  if (!m) return [NaN, NaN, NaN, NaN];
  const values = m[1].split(',').map(Number);
  return values.length === 3 ? [...values, 1] : values;
}
function contrast(color, background = '#ffffff') {
  const fg = rgba(color), bg = rgba(background);
  const luminance = rgb => rgb.slice(0, 3).map(v => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }).reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const a = luminance(fg.slice(0, 3).map((c, i) => c * fg[3] + bg[i] * (1 - fg[3])));
  const b = luminance(bg);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
function sameRgb(a, b) { return rgba(a).slice(0, 3).every((v, i) => v === rgba(b)[i]); }
function amberFill(color) {
  const [r, g, b, a] = rgba(color);
  return r > g && g > b && a > 0 && a < 0.25 && contrast(color) > 1.05;
}

/* ── DOM 스텁 (렌더 이음매가 실제로 만지는 표면만) ────────────────────────── */
function makeCtx() {
  const ops = [], paints = [];
  let path = [], dash = [];
  const paint = (kind, args, color) => paints.push({
    kind, args, color, path: [...path], dash: [...dash], lineWidth: target.lineWidth,
  });
  const target = {
    ops, paints, fillStyle: '#000000', strokeStyle: '#000000', lineWidth: 1,
    setLineDash: (...a) => { dash = [...a[0]]; ops.push(['setLineDash', ...a]); },
    // 백킹 스토어 배율(devicePixelRatio) 보정이 만지는 표면 — 좌표계는 ×2 공간 그대로다.
    setTransform: (...a) => ops.push(['setTransform', ...a]),
    beginPath: () => { path = []; ops.push(['beginPath']); },
    moveTo: (...a) => { path.push(['moveTo', ...a]); ops.push(['moveTo', ...a]); },
    lineTo: (...a) => { path.push(['lineTo', ...a]); ops.push(['lineTo', ...a]); },
    stroke: () => { paint('stroke', [], target.strokeStyle); ops.push(['stroke']); },
    fill: () => { paint('fill', [], target.fillStyle); ops.push(['fill']); },
    closePath: () => ops.push(['closePath']),
    // 빗각 투영선은 가격 영역에 클립해 그린다 — 그 표면도 스파이가 기록한다.
    save: () => ops.push(['save']),
    restore: () => ops.push(['restore']),
    rect: (...a) => { path.push(['rect', ...a]); ops.push(['rect', ...a]); },
    clip: () => ops.push(['clip']),
    fillRect: (...a) => { paint('fillRect', a, target.fillStyle); ops.push(['fillRect', ...a]); },
    fillText: (...a) => { paint('fillText', a, target.fillStyle); ops.push(['fillText', ...a]); },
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
        timeScale: () => ({
          fitContent() { chart.fitted += 1; },
          setVisibleLogicalRange(range) { chart.logicalRange = range; },
        }),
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

/* ── 활성 인라인 / 명시적 비활성 모듈 호환성을 별도 소스로 실행 ─────────── */
const HTML = readFileSync(UI_PATH, 'utf-8');
const commonMatch = HTML.match(/<script>\s*(const H =[\s\S]*?)<\/script>/);
if (!commonMatch) throw new Error('공통 셸 스크립트를 찾지 못했습니다');
const common = commonMatch[1];
if (DORMANT_MODULES && /const LWC_SRC\s*=/.test(common)) {
  throw new Error('Compatibility fixture must be the previous modular shell, not the active inline document.');
}
const modules = DORMANT_MODULES
  ? ['charts.js', 'ops.js', 'opportunity.js', 'portfolio.js', 'research.js', 'learning.js']
    .map(name => readFileSync(join(UI_DIR, name), 'utf-8'))
  : [];
const SRC = [common, ...modules].join('\n');
// 하니스 전용 후미(프로덕션 파일 미변경): 스크립트 렉시컬 스코프의 상태를 관측·주입한다.
const EPILOGUE = `
;globalThis.__probe = () => ({ lwcState, LWC_SRC, TV_ATTRIB, lastPerfSeries, lastWatch });
;globalThis.__setWatch = (v) => { lastWatch = v; };
;globalThis.__setPerf = (v) => { lastPerfSeries = v; };
;globalThis.__setPage = (v) => { curPage = v; };
;globalThis.__seriesCount = () => lwcSeriesCharts.size;
${DORMANT_MODULES ? ';globalThis.__setTradingView = v => { deskViews.trading = v; };' : ''}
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
    matchMedia: () => ({ matches: false, addEventListener() { }, removeEventListener() { } }),
    dispatchEvent() { }, Event: class { },
    devicePixelRatio: 2,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  new vm.Script(SRC + EPILOGUE, { filename: DORMANT_MODULES ? 'dormant-desk-module-compat.js' : 'active-desk-inline.js' }).runInContext(sandbox);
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
    /* U14 근거리 다중-터치 수평선 — 구조 S/R 과 **다른 파티션**이라 전폭 선이 아니라 창
       길이만큼만 긋는다. `window_seconds` 는 서버가 생산자 표(levels/book.
       NEAR_STRUCTURE_WINDOW_BARS)에서 곱해 내려보내는 값이고, 3m 근거리 창 = 50봉 × 180초
       = 9,000초다(= 이 15분 차트에서 10봉). 파생식이 생산자 표와 붙어 있는지는 python 쪽
       계약 테스트가 잠근다(tests/test_crypto_desk.py). */
    near: {
      recorded: true, reason: null, truncated: 0,
      levels: [{
        id: 'BTCUSDT:3m:swing:feedfacefeedface',
        low: 60190, price: 60200, high: 60210,
        role: 'support', role_kr: '지지', timeframe: '3m',
        touch_count: 5, rejection_count: 3,
        newest_touch_at: (T0 + 24 * TF) / 1000, confirmed_at: (T0 + 26 * TF) / 1000,
        strength: 0.42, distance_pct: -0.18, window_seconds: 9000,
      }],
    },
  },
};
const PLAN = {
  side: 'long', stop: 59800, tp1: 60900,
  entry_low: 60100, entry_high: 60250,
  pending_legs: [{ leg_id: 'leg-1', role: 'core', entry_low: 60100, entry_high: 60250 }],
};
/* 마커 = 방향(롱/숏)·역할(진입/추가/부분청산/보호주문)·실현 R 을 싣는 /api/observe 계약.
   구 fixture 는 entry 불리언뿐이라 "롱인지 숏인지"를 검증할 수 없었다(2026-09-13). */
const MARKERS = [
  { ts: new Date(T0 + 5 * TF).toISOString(), price: 60070, entry: true, action: 'entry',
    side: 'long', quantity: 0.3, net_r: null, close_reason: null, label: '진입' },
  { ts: new Date(T0 + 9 * TF).toISOString(), price: 60110, entry: true, action: 'add',
    side: 'long', quantity: 0.1, net_r: null, close_reason: null, label: '추가 진입' },
  { ts: new Date(T0 + 14 * TF).toISOString(), price: 60160, entry: true, action: 'entry',
    side: 'short', quantity: 0.2, net_r: null, close_reason: null, label: '진입' },
  { ts: new Date(T0 + 20 * TF).toISOString(), price: 60220, entry: false, action: 'reduce',
    side: 'long', quantity: 0.2, net_r: 0.82, close_reason: 'manage:target_zone_reached',
    label: '부분 청산' },
  { ts: new Date(T0 + 24 * TF).toISOString(), price: 60180, entry: false, action: 'protect',
    side: 'short', quantity: 0.2, net_r: -1.04, close_reason: 'protect:stop', label: '보호주문 체결 (SL/TP)' },
];
/* 빗각 도면 = 서버가 확정봉에서 적합한 회귀선/추세선. confirmed_at 앞은 사후 구간(파선).
   회귀 빗각은 **시간지평 3개**(S/M/L)다 — 같은 색조에 굵기 1/2/3, 알파 0.9/0.7/0.5. */
const DRAWINGS = [
  { kind: 'regression', tf: '15m', horizon: 'S', from: { t: T0 + 15 * TF, price: 60150 },
    to: { t: T0 + 34 * TF, price: 60340 }, confirmed_at: T0 + 29 * TF + TF,
    slope_atr_per_bar: 0.42, lookback: 64, bars_required: 64, horizon_seconds: 57600,
    t_stat: 3.1, r2: 0.42, degrees_ui: 22.8, basis: 'log_close', price_axis: 'linear',
    label: '15m 빗각 S · 16시간 · 64봉 · +0.42 ATR/봉 · t 3.1' },
  { kind: 'regression', tf: '15m', horizon: 'M', from: { t: T0 + 8 * TF, price: 60050 },
    to: { t: T0 + 34 * TF, price: 60400 }, confirmed_at: T0 + 29 * TF + TF,
    slope_atr_per_bar: 0.18, lookback: 288, bars_required: 288, horizon_seconds: 259200,
    t_stat: 5.4, r2: 0.31, degrees_ui: 10.2, basis: 'log_close', price_axis: 'linear',
    label: '15m 빗각 M · 3일 · 288봉 · +0.18 ATR/봉 · t 5.4' },
  { kind: 'regression', tf: '15m', horizon: 'L', from: { t: T0 + 2 * TF, price: 59900 },
    to: { t: T0 + 34 * TF, price: 60500 }, confirmed_at: T0 + 29 * TF + TF,
    slope_atr_per_bar: 0.07, lookback: 2016, bars_required: 2016, horizon_seconds: 1814400,
    t_stat: 9.8, r2: 0.22, degrees_ui: 4.0, basis: 'log_close', price_axis: 'linear',
    label: '15m 빗각 L · 3주 · 2016봉 · +0.07 ATR/봉 · t 9.8' },
  { kind: 'trendline', tf: '15m', role: 'resistance', from: { t: T0 + 4 * TF, price: 60800 },
    to: { t: T0 + 34 * TF, price: 60900 }, confirmed_at: T0 + 8 * TF, touches: 3,
    calc_window: 26, price_axis: 'linear', label: '저항 추세선 · 3회 접촉' },
  { kind: 'trendline', tf: '15m', role: 'support', from: { t: T0 + 6 * TF, price: 59500 },
    to: { t: T0 + 34 * TF, price: 59800 }, confirmed_at: T0 + 10 * TF, touches: 2,
    calc_window: 24, price_axis: 'linear', label: '지지 추세선 · 2회 접촉' },
];
const DAILY = Array.from({ length: 12 }, (_, i) => ({
  date: `2026-08-${String(i + 1).padStart(2, '0')}`, pnl: i % 3 === 0 ? -12.5 : 8.25, cumulative: i * 3,
}));

/* ── ① lib-loaded ────────────────────────────────────────────────────────── */
{
  const spy = makeLibSpy();
  const h = boot({ scriptMode: 'ok' });
  h.sandbox.window.LightweightCharts = spy.lib;

  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true, DRAWINGS);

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
    && rgba(volS.data[1].color)[0] > rgba(volS.data[1].color)[2], `n=${volS?.data?.length}`);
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
    && bandOps.some(o => o[0] === 'style' && (DORMANT_MODULES ? amberFill(o[1]) : /255,214,10/.test(o[1]))), JSON.stringify(bandOps));
  /* U14 근거리 수평선 — 전폭 가격선으로는 그릴 수 없어 primitive 로 간다. 스파이가 attached 에
     넘기는 chart 는 null 이므로(스파이 계약) 여기서는 **부착과 층**만 잠근다: 좌표·라벨 기하는
     아래 캔버스 경로(②-8c)가 같은 판정 함수(watchNearLevels)로 검증한다. */
  const nearPrim = candleS?.primitives?.[1];
  check('①-12b 근거리 수평선 primitive 부착(구조 밴드와 별개 층)',
    !!nearPrim && nearPrim !== band && nearPrim.paneViews()[0].zOrder() === 'top',
    JSON.stringify((candleS?.primitives || []).length));
  const mk = spy.log.seriesMarkers[0]?.markers || [];
  check('①-14 마커 5개 = 롱▲(아래) / 숏▼(위) / 청산●', mk.length === MARKERS.length
    && mk[0].shape === 'arrowUp' && mk[0].position === 'belowBar'
    && mk[2].shape === 'arrowDown' && mk[2].position === 'aboveBar'
    && mk[3].shape === 'circle' && mk[4].shape === 'circle', JSON.stringify(mk));
  check('①-14b 방향색 = 캔들 상승/하락 상수 재사용', mk[0].color === candleS.options.upColor
    && mk[2].color === candleS.options.downColor, `${mk[0]?.color}|${mk[2]?.color}|${candleS?.options?.upColor}`);
  check('①-14c 추가 진입 = 같은 모양·작은 크기', mk[1].shape === 'arrowUp' && mk[1].size < mk[0].size
    && /추가/.test(mk[1].text), JSON.stringify(mk[1]));
  check('①-14d 청산 색 = 실현 R 부호(+상승색 / -하락색)', mk[3].color === candleS.options.upColor
    && mk[4].color === candleS.options.downColor, `${mk[3]?.color}|${mk[4]?.color}`);
  check('①-14e 청산 텍스트 = 역할 + 실현 R', mk[3].text === '청산 +0.8R' && mk[4].text === '보호 -1.0R',
    `${mk[3]?.text}|${mk[4]?.text}`);
  check('①-15 마커 시간 = 캔들 시각에 스냅', mk.every(m => candleS.data.some(b => b.time === m.time)), JSON.stringify(mk));
  // 빗각(대각선) — 도면 5개(회귀 S/M/L + 추세선 2)가 (사후 파선 + 확정 실선) 두 조각씩 = 10개.
  const lineS = chart?.series.filter(s => s.kind === 'Line') || [];
  check('①-15b 빗각 = 도면당 파선+실선 2조각', lineS.length === 10
    && lineS.filter(l => l.options.lineStyle === spy.lib.LineStyle.Dashed).length === 5
    && lineS.filter(l => l.options.lineStyle === spy.lib.LineStyle.Solid).length === 5,
    JSON.stringify(lineS.map(l => [l.options.lineStyle, l.options.title, l.data?.length])));
  check('①-15c 빗각 = 2점 선분 · 마지막 값/가격선/크로스헤어 표식 없음', lineS.every(l => l.data?.length === 2
    && l.options.lastValueVisible === false && l.options.priceLineVisible === false
    && l.options.crosshairMarkerVisible === false), '');
  check('①-15d 빗각은 세로 창을 끌지 않는다', lineS.every(l => l.options.autoscaleInfoProvider() === null), '');
  check('①-15e 빗각 색 = 회귀 강조색(3지평 알파) + 저항/지지 역할색',
    ['0.9', '0.7', '0.5'].every(a => lineS.some(l => String(l.options.color) === `rgba(255,214,10,${a})`))
    && lineS.some(l => /255,69,58/.test(String(l.options.color)))
    && lineS.some(l => /10,132,255/.test(String(l.options.color))),
    JSON.stringify(lineS.map(l => l.options.color)));
  check('①-15e2 지평 굵기 = S 1 · M 2 · L 3 (추세선은 1)',
    lineS.filter(l => String(l.options.color) === 'rgba(255,214,10,0.9)').every(l => l.options.lineWidth === 1)
    && lineS.filter(l => String(l.options.color) === 'rgba(255,214,10,0.7)').every(l => l.options.lineWidth === 2)
    && lineS.filter(l => String(l.options.color) === 'rgba(255,214,10,0.5)').every(l => l.options.lineWidth === 3)
    && lineS.filter(l => /255,69,58|10,132,255/.test(String(l.options.color))).every(l => l.options.lineWidth === 1),
    JSON.stringify(lineS.map(l => [l.options.color, l.options.lineWidth])));
  check('①-15f 라벨은 확정(실선) 조각만 — 사후 조각은 무명',
    lineS.filter(l => l.options.title).length === 5
    && lineS.filter(l => l.options.title).every(l => l.options.lineStyle === spy.lib.LineStyle.Solid),
    JSON.stringify(lineS.map(l => [l.options.title, l.options.lineStyle])));
  check('①-15f2 라벨이 지평·시간·봉수를 말한다(데이터만, 해석 없음)',
    ['빗각 S · 16시간 · 64봉', '빗각 M · 3일 · 288봉', '빗각 L · 3주 · 2016봉']
      .every(text => lineS.some(l => String(l.options.title).includes(text))),
    JSON.stringify(lineS.map(l => l.options.title).filter(Boolean)));
  check('①-15g 확정 이후 실선이 우측 투영 끝까지 간다',
    lineS.some(l => l.options.lineStyle === spy.lib.LineStyle.Solid
      && l.data[1].time === Math.floor((T0 + 34 * TF) / 1000)), '');
  check('①-15h 기본 시야 = 최근 150봉 창(fitContent 대체)',
    chart.logicalRange && chart.logicalRange.to === CANDLES.length + 3
    && chart.logicalRange.from === Math.max(0, CANDLES.length - 150), JSON.stringify(chart.logicalRange));

  // 통계 차트도 같은 이음매를 탄다
  h.sandbox.paintSeriesChart('ch-daily', [
    { data: DAILY.map(d => d.pnl), bars: true, name: '일 PnL' },
    { data: DAILY.map(d => d.cumulative), color: '#475569', width: 1.5, name: '누적' },
  ], { zero: true, labels: DAILY.map(d => d.date), times: DAILY.map(d => h.sandbox.chartDaySec(d.date)), digits: 0 });
  const perfChart = spy.log.charts[1];
  const perfCanvas = h.doc.getElementById('ch-daily');
  check('①-16 통계 차트 = 막대+선 시리즈', perfChart?.series.map(s => s.kind).join(',') === 'Histogram,Line',
    perfChart?.series.map(s => s.kind).join(','));
  check('①-17 통계 차트도 캔버스 미사용', (perfCanvas._ctx?.ops.length || 0) === 0, `ops=${perfCanvas._ctx?.ops.length}`);
  check('①-18 막대 부호별 색', rgba(perfChart?.series[0].data[0].color)[2] > rgba(perfChart?.series[0].data[0].color)[0], '');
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

  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true, DRAWINGS);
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
  const bandIdx = ops.findIndex(o => o[0] === 'set:fillStyle' && amberFill(o[1]));
  check('②-7 진입밴드 음영(앰버) = 전폭 사각형', bandIdx > 0 && ops[bandIdx + 1]?.[0] === 'fillRect'
    && ops[bandIdx + 1][3] > 1000, JSON.stringify(ops[bandIdx + 1]));
  check('②-8 마커 ▲▼● + 방향·결과 라벨', ops.some(o => o[0] === 'fillText' && String(o[1]) === '▲')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '▼')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '●')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '롱 진입')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '숏 진입')
    && ops.some(o => o[0] === 'fillText' && String(o[1]) === '청산 +0.8R'), '');
  const clipAt = ops.findIndex(o => o[0] === 'clip');
  check('②-8b 빗각 = 클립된 파선/실선 세그먼트 10개', clipAt > 0
    && ops.slice(clipAt).filter(o => o[0] === 'setLineDash' && Array.isArray(o[1]) && o[1][0] === 5).length === 5
    && ops.slice(clipAt).filter(o => o[0] === 'setLineDash' && Array.isArray(o[1]) && o[1].length === 0).length >= 5,
    JSON.stringify(ops.slice(clipAt).filter(o => o[0] === 'setLineDash').slice(0, 12)));
  /* U14: 근거리 수평선이 **전폭 구조선과 다른 기하**로 나간다 — 창 길이만큼의 짧은 점선 +
     터치/되돌림 수 라벨. 전폭 판정은 자기 교정식이다(같은 렌더의 구조선 길이와 비교하므로
     캔버스 폭 상수를 테스트가 따로 갖지 않는다). 라벨은 값과 이름만 담는다(§7-6-b). */
  const paints = canvas._ctx?.paints || [];
  const zoneStroke = paints.find(p => p.kind === 'stroke' && p.dash[0] === 7 && p.dash[1] === 5);
  const nearStroke = paints.find(p => p.kind === 'stroke' && p.lineWidth === 1.6
    && p.dash[0] === 2 && p.dash[1] === 6);
  const span = (p) => (p && p.path.length === 2 ? p.path[1][1] - p.path[0][1] : 0);
  check('②-8c 근거리 = 창 길이만큼의 짧은 점선 + 터치/되돌림 라벨',
    span(zoneStroke) > 0 && span(nearStroke) > 0 && span(nearStroke) < span(zoneStroke) * 0.5
    && nearStroke.path[0][1] > 0
    && ops.some(o => o[0] === 'fillText' && /지지 · .* · 3m · 터치 5 · 되돌림 3/.test(String(o[1]))),
    JSON.stringify({ zone: span(zoneStroke), near: span(nearStroke) }));
  check('②-9 컨테이너 전환', box.style.display === 'none' && canvas.style.display === '', '');

  // 폴링(재렌더)에서 CDN 을 다시 때리지 않는다 — 실패는 실패로 유지.
  // 로더 promise 의 .then 이 실제로 돌아간 뒤(마이크로태스크 flush) 다시 그려야 유효한 검증이다.
  await Promise.resolve();
  await Promise.resolve();
  h.sandbox.paintWatchChart(CANDLES, MARKERS, STRUCTURE, PLAN, TF, true, DRAWINGS);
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
  try { h.sandbox.paintSeriesChart('ch-uw', [{ data: [], color: '#2563aa', name: '낙폭' }], { zero: true, labels: [], times: [], digits: 1 }); }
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

if (DORMANT_MODULES) {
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

/* ── ⑧ Light HTS contract: actual LWC options and canvas paint output ──────
 * Text >= 4.5:1, essential marks >= 3:1 on white/offwhite. Grid and translucent
 * areas are deliberately quieter. Exercise real producers (all four performance
 * charts), including positive/negative bars, both candle directions and no data.
 * No theme extraction: a broken palette must fail even if both renderers agree.
 */
const LIGHT_SURFACES = ['#ffffff', '#f8fafc'];
const legible = (color, minimum) => LIGHT_SURFACES.every(bg => contrast(color, bg) >= minimum);
const lightSurface = color => rgba(color)[3] === 1 && contrast(color, '#000000') >= 18;
const gridVisible = color => sameRgb(color, '#e2e7ee') && contrast(color) >= 1.15 && contrast(color) <= 1.5;
const MIXED_CANDLES = CANDLES.map((c, i) => i % 2 ? { ...c, o: c.c, c: c.o } : { ...c });
const PERF_DATA = {
  daily: DAILY,
  mtm_curve: DAILY.map(d => ({ ts: d.date + 'T00:00:00Z', equity_pct: d.cumulative, realized_pct: d.pnl })),
  growth_curve: DAILY.map(d => ({ date: d.date, growth_pct: d.cumulative })),
  underwater: DAILY.map(d => ({ date: d.date, drawdown_pct: -Math.abs(d.pnl) })),
  growth_benchmark: DAILY.map(d => ({ date: d.date, btc_cum_pct: 2 })),
};
const PERF_IDS = ['ch-daily', 'ch-mtm', 'ch-growth', 'ch-uw'];
function nativeSurface(chart) {
  const o = chart?.options;
  return lightSurface(o?.layout?.background?.color) && sameRgb(o?.layout?.textColor, '#475569')
    && legible(o?.layout?.textColor, 4.5) && gridVisible(o?.grid?.horzLines?.color)
    && ['vertLine', 'horzLine'].every(axis => legible(o?.crosshair?.[axis]?.color, 3)
      && contrast('#ffffff', o?.crosshair?.[axis]?.labelBackgroundColor) >= 4.5);
}
function canvasSurface(canvas) {
  const p = canvas?._ctx?.paints || [], first = p[0];
  const labels = p.filter(x => x.kind === 'fillText');
  const grids = p.filter(x => x.kind === 'stroke' && gridVisible(x.color));
  return first?.kind === 'fillRect' && lightSurface(first.color)
    && first.args.join() === [0, 0, canvas.clientWidth * 2, canvas.clientHeight * 2].join()
    && labels.length > 0 && labels.every(x => legible(x.color, 4.5))
    && grids.length >= 5 && grids.every(x => x.lineWidth === 1);
}
{
  const h = boot({ scriptMode: 'ok' }), spy = makeLibSpy();
  h.sandbox.LightweightCharts = spy.lib;
  h.sandbox.paintWatchChart(MIXED_CANDLES, MARKERS, STRUCTURE, PLAN, TF, true);
  const chart = spy.log.charts[0], candle = chart.series.find(s => s.kind === 'Candlestick');
  const volume = chart.series.find(s => s.kind === 'Histogram');
  check('⑧-L1 관찰 LWC 밝은 바탕·축 4.5:1·격자·크로스헤어', nativeSurface(chart)
    && gridVisible(chart.options.grid.vertLines.color));
  check('⑧-L2 관찰 몸통·심지·경계 방향색과 현재가 선 3:1',
    ['upColor', 'borderUpColor', 'wickUpColor'].every(k => sameRgb(candle.options[k], '#c24147') && legible(candle.options[k], 3))
    && ['downColor', 'borderDownColor', 'wickDownColor'].every(k => sameRgb(candle.options[k], '#2563aa') && legible(candle.options[k], 3))
    && legible(candle.options.priceLineColor, 3));
  check('⑧-L3 양방향 거래량 = 흰색 합성 후에도 3:1', volume.data.length === MIXED_CANDLES.length
    && volume.data.every((p, i) => sameRgb(p.color, i % 2 ? '#2563aa' : '#c24147') && legible(p.color, 3)));
  const labeled = candle.priceLines.filter(l => l.axisLabelVisible);
  check('⑧-L4 구조·대기 가격라벨 색 4.5:1 / 단기·매물대 선 3:1', labeled.length === 4
    && labeled.every(l => legible(l.color, 4.5))
    && [60180, 60300].every(price => candle.priceLines.some(l => l.price === price && legible(l.color, 3))));
  const markers = spy.log.seriesMarkers[0].markers;
  check('⑧-L5 진입·청산 마커 = 지정 앰버·4.5:1', markers.length === 2
    && markers.every(m => sameRgb(m.color, '#9a6500') && legible(m.color, 4.5)));
  const ctx = makeCtx();
  candle.primitives[0].paneViews()[0].renderer().draw({
    useMediaCoordinateSpace: fn => fn({ context: ctx, mediaSize: { width: 800, height: 360 } }),
  });
  check('⑧-L6 진입 음영 = 보이는 옅은 앰버·마커 가독성 유지', ctx.paints.length === 1
    && amberFill(ctx.paints[0].color) && contrast(ctx.paints[0].color) < 1.5);

  h.sandbox.renderPerfCharts(PERF_DATA);
  for (const id of PERF_IDS) {
    const chart = spy.log.charts.find(c => c.container.id === id + '-lwc');
    check('⑧-L ' + id + ' 실생산 성과 차트 밝은 바탕·축·격자', nativeSurface(chart));
    const series = chart?.series || [];
    check('⑧-L ' + id + ' 실제 막대·비교선·영역 경계 3:1', series.length === (id === 'ch-uw' ? 1 : 2)
      && series.every(s => s.data?.length > 0 && (s.kind === 'Histogram'
        ? s.data.every(p => sameRgb(p.color, p.value >= 0 ? '#c24147' : '#2563aa') && legible(p.color, 3))
        : s.kind === 'Baseline'
        ? legible(s.options.topLineColor, 3) && legible(s.options.bottomLineColor, 3)
          && contrast(s.options.bottomFillColor1) > 1.05 && contrast(s.options.bottomFillColor1) < 1.5
        : legible(s.options.color, 3))));
  }
}
{
  const h = boot({ scriptMode: 'fail' });
  h.sandbox.paintWatchChart(MIXED_CANDLES, MARKERS, STRUCTURE, PLAN, TF, true);
  const canvas = h.doc.getElementById('bot-chart'), paints = canvas._ctx.paints;
  check('⑧-C1 오프라인 관찰 = 밝은 바탕·전 라벨 4.5:1·얇은 격자', canvasSurface(canvas));
  const bodies = paints.filter(p => p.kind === 'fillRect' && rgba(p.color)[3] === 1
    && (sameRgb(p.color, '#c24147') || sameRgb(p.color, '#2563aa')));
  check('⑧-C2 실제 양방향 캔들 몸통·심지 3:1', bodies.length === MIXED_CANDLES.length
    && bodies.every((p, i) => sameRgb(p.color, i % 2 ? '#2563aa' : '#c24147') && legible(p.color, 3))
    && paints.filter(p => p.kind === 'stroke' && p.dash.length === 0
      && (sameRgb(p.color, '#c24147') || sameRgb(p.color, '#2563aa'))).length === MIXED_CANDLES.length);
  const volume = paints.filter(p => p.kind === 'fillRect' && rgba(p.color)[3] > 0.25 && rgba(p.color)[3] < 1);
  check('⑧-C3 실제 양방향 거래량 = 흰색 합성 후 3:1', volume.length === MIXED_CANDLES.length
    && volume.every((p, i) => sameRgb(p.color, i % 2 ? '#2563aa' : '#c24147') && legible(p.color, 3)));
  const current = paints.find(p => p.kind === 'fillText' && /^현재 /.test(p.args[0]));
  const annotations = paints.filter(p => p.kind === 'fillText' && /^[▲▼]$/.test(p.args[0]));
  check('⑧-C4 실제 현재가·앰버 마커 잉크 4.5:1', sameRgb(current?.color, '#475569')
    && annotations.length === 2 && annotations.every(p => sameRgb(p.color, '#9a6500') && legible(p.color, 4.5)));
  const supporting = paints.filter(p => p.kind === 'stroke' && p.dash.length > 0);
  check('⑧-C5 실제 구조·단기·매물대·도면·현재가 선 3:1', supporting.length === 7
    && supporting.every(p => legible(p.color, 3)));
  const band = paints.filter(p => p.kind === 'fillRect' && amberFill(p.color));
  check('⑧-C6 실제 진입 음영 = 보이는 옅은 앰버', band.length === 1 && contrast(band[0].color) < 1.5);

  h.sandbox.renderPerfCharts(PERF_DATA);
  for (const id of PERF_IDS) {
    const canvas = h.doc.getElementById(id), paints = canvas._ctx?.paints || [];
    check('⑧-C ' + id + ' 실생산 성과 차트 밝은 바탕·전 라벨·격자', canvasSurface(canvas));
    // Multi-point paths are the actual performance series; axes/grid have <= 3 vertices.
    const lines = paints.filter(p => p.kind === 'stroke' && p.path.length > 3);
    const bars = paints.filter(p => p.kind === 'fillRect'
      && (sameRgb(p.color, '#c24147') || sameRgb(p.color, '#2563aa')));
    const area = paints.filter(p => p.kind === 'fill');
    check('⑧-C ' + id + ' 실제 막대·비교선·영역 경계 3:1', lines.length === (id === 'ch-daily' || id === 'ch-uw' ? 1 : 2)
      && lines.every(p => legible(p.color, 3))
      && (id !== 'ch-daily' || (bars.length === DAILY.length && bars.every((p, i) =>
        sameRgb(p.color, DAILY[i].pnl >= 0 ? '#c24147' : '#2563aa') && legible(p.color, 3))))
      && (id !== 'ch-uw' || (area.length === 1 && contrast(area[0].color) > 1.05 && contrast(area[0].color) < 1.5)));
  }
  h.sandbox.paintSeriesChart('ch-empty', [{ data: [] }], { times: [] });
  const empty = h.doc.getElementById('ch-empty')._ctx.paints;
  check('⑧-C7 데이터 없음 = 밝은 바탕·실제 안내문 4.5:1', lightSurface(empty[0]?.color)
    && empty.some(p => p.kind === 'fillText' && p.args[0] === '데이터 없음' && legible(p.color, 4.5)));
}
{
  const h = boot({ scriptMode: 'ok' });
  h.sandbox.__setPerf(PERF_DATA);
  h.sandbox.renderPerfCharts(PERF_DATA);
  const initial = h.doc.getElementById('ch-daily');
  const lightBeforeLoad = canvasSurface(initial);
  await Promise.resolve(); await Promise.resolve();
  const charts = h.getLib().log.charts;
  check('⑧-T1 지연 CDN 도착 전후 밝은 차트 유지', lightBeforeLoad && initial.style.display === 'none'
    && charts.length === 4 && charts.every(nativeSurface));
}

} // Explicit dormant-module compatibility only; none of ⑤~⑧ runs in active mode.

const total = notes.length + failures.length;
console.log(`desk chart render harness [${DORMANT_MODULES ? 'DORMANT module compatibility — not active UI' : 'ACTIVE inline UI'}] — ${total - failures.length}/${total} pass`);
if (!DORMANT_MODULES) console.log('Dormant module contracts ⑤–⑧ are preserved in --dormant-modules mode and excluded from the active total.');
for (const n of notes) console.log(n);
for (const f of failures) console.log(f);
if (failures.length) {
  console.log(`\n${failures.length}건 실패`);
  process.exit(1);
}
