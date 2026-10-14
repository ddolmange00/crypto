// Headless Chrome(임시 프로필) → 데스크 개발 서버 → 관찰·브리핑 화면 캡처. 의존성 없음(Node 24 내장 WebSocket·fetch).
// 사용: node cdp_shot.mjs <url> <outDir> <label> [sym=BTC] [tfs=h4,h1,m15] [width=1680]
// MOCK_V60=1 → readmodel 응답(map·cardbook·orders)에 v60 지도 강도 열(crypto-8c 10-13 확정: top_tf · members_mo1~h1 ·
//   swing_pivots · period_levels · volume_nodes)과 모의 카드·주문·체결을 브라우저 요청 가로채기(CDP Fetch)로만 덧붙인다.
//   데스크 코드·서버·원장에는 아무것도 쓰지 않는다. 값은 키 해시로 정한 가짜(모양 확인용).
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const [, , url, outDir, label, sym = 'BTC', tfList = 'h4,h1,m15', width = '1680'] = process.argv;
const W = Number(width), H = 1300, PORT = 9334, SURFACE = 'http://127.0.0.1:9113';
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
mkdirSync(outDir, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function readAxis(name) {
  const rows = []; let meta = null;
  for (let page = 0; page < 250; page++) {
    const d = await (await fetch(`${SURFACE}/api/v1/rm/${name}?page=${page}&size=200${meta ? `&gen=${meta.gen}` : ''}`)).json();
    meta ||= d; rows.push(...d.rows); if (rows.length >= d.total) break;
  }
  return rows;
}
// ── 모의 v60 자료(결정적: 키 해시로 값을 정한다) ──
const hash = s => { let h = 2166136261; for (const ch of s) { h ^= ch.charCodeAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };
const e8 = v => String(Math.round(v * 1e8));
function strengthOf(r) {
  const h = hash(r.key), tfs = ['MO1', 'W1', 'D1', 'H4', 'H1'], lowest = r.tf === 'H4' ? 3 : 4, top = 1 + h % lowest;  // 레인보다 낮은 TF 멤버는 없다
  const out = { top_tf: tfs[top] }; tfs.forEach((tf, i) => { out[`members_${tf.toLowerCase()}`] = i < top || i > lowest ? 0 : (h >>> (3 + i * 3)) % 3 + (i === top ? 1 : 0); });
  const n = tfs.reduce((a, tf) => a + out[`members_${tf.toLowerCase()}`], 0), sw = Math.min(n, 1 + (h >>> 20) % 3), pl = Math.min(n - sw, (h >>> 23) % 2);
  return { ...out, swing_pivots: sw, period_levels: pl, volume_nodes: n - sw - pl };
}
function mockCards(map, now) {
  const views = map.filter(r => (r.kind ?? 'VIEW') === 'VIEW' && r.symbol === sym), v = r => ({ ...r, lo: Number(r.lo_e8) / 1e8, hi: Number(r.hi_e8) / 1e8 });
  const sup = views.filter(r => r.tf === 'H1' && r.relative_position === 'Above').map(v).sort((a, b) => b.hi - a.hi);
  const res = views.filter(r => r.tf === 'H4' && r.relative_position === 'Below').map(v).sort((a, b) => a.lo - b.lo);
  const blockUp = views.filter(r => r.blocking && r.relative_position === 'Below').map(v).sort((a, b) => a.lo - b.lo);
  const blockDn = views.filter(r => r.blocking && r.relative_position === 'Above').map(v).sort((a, b) => b.hi - a.hi);
  if (!sup[1] || !res[0] || !blockUp[1] || !blockDn[1]) return { book: [], orders: [] };
  const us = s => Math.round(s * 1e6), card = (id, variant, side, tf, z, status, thesis, emerg, t1, t2, room, created, extra = {}) => ({
    key: id, kind: 'SUMMARY', plan_scope: 'CURRENT_SCENARIO', card_id: id, symbol: sym, side, tf, variant, status, card_revision: 1, source_ref: `card:${id}:1`,
    entry_e8: e8(side === 'Long' ? z.hi : z.lo), order_limit_e8: e8(side === 'Long' ? z.hi : z.lo), lo_e8: e8(z.lo), hi_e8: e8(z.hi), thesis_e8: e8(thesis), emergency_e8: e8(emerg),
    t1_e8: e8(t1), t2_e8: e8(t2), t2_kind: 'VIEW', net_room_e8: e8(room), room_verdict: 'Pass', created_at_us: us(created), revised_at_us: us(created), ttl_deadline_us: us(now + 6 * 3600),
    creation_source: 'MinuteTouch', alignment: 'With', rank: 'Primary', entry_allowed: true, package_id: 'MOCK_V60', package_version: '0.0.0', ...extra });
  const stage = (id, ord, name, filled, z) => ({ key: `${id}:stage:${ord}`, kind: 'STAGE', plan_scope: 'CURRENT_SCENARIO', card_id: id, symbol: sym, ordinal: ord, stage: name, filled, anchor_kind: 'BUILD_ZONE', lo_e8: e8(z.lo), hi_e8: e8(z.hi) });
  const a = sup[0], b = sup[1], c = res[0], w = x => x.hi - x.lo;
  const book = [
    card('mock-sbr', 'SbR', 'Long', 'H1', a, 'Armed', a.lo - w(a) * 0.4, a.lo - w(a) * 1.2, blockUp[0].lo, blockUp[1].lo, 1.8, now - 3 * 3600 - 600),
    stage('mock-sbr', 0, 'Scout', false, a), stage('mock-sbr', 1, 'Confirmation', false, a), stage('mock-sbr', 2, 'Conviction', false, a),
    card('mock-rfr', 'RfR', 'Short', 'H4', c, 'Triggered', c.hi + w(c) * 0.4, c.hi + w(c) * 1.1, blockDn[0].hi, blockDn[1].hi, 2.3, now - 9 * 3600, { trigger_source: 'mock' }),
    stage('mock-rfr', 0, 'Scout', false, c), stage('mock-rfr', 1, 'Confirmation', false, c),
    card('mock-sbs', 'SbS', 'Long', 'H1', b, 'Triggered', b.lo - w(b) * 0.4, b.lo - w(b) * 1.2, blockUp[0].lo, blockUp[1].lo, 2.9, now - 14 * 3600),
    stage('mock-sbs', 0, 'Scout', true, b), stage('mock-sbs', 1, 'Confirmation', false, b)];
  const orders = [{ key: 'mock-ord', kind: 'ORDER', intent_hash: 'mock-ord', symbol: sym, campaign_id: 'mock-camp', side: 'Long', reduce_only: false, card_id: 'mock-sbs', created_at_us: us(now - 7 * 3600 + 60), limit_e8: e8(b.hi), state: 'Filled' },
    { key: 'mock-ord:fill:0', kind: 'FILL', intent_hash: 'mock-ord', symbol: sym, campaign_id: 'mock-camp', ordinal: 0, qty_e8: e8(0.01), fill_price_e8: e8((b.lo + b.hi) / 2), filled_at_us: us(now - 7 * 3600 + 240) }];
  return { book, orders };
}

const profile = path.resolve(outDir, 'chrome-profile');
const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, `--window-size=${W},${H}`,
  '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
let ws;
try {
  const now = Math.floor(Date.now() / 60000) * 60;
  const mock = process.env.MOCK_V60 ? mockCards(await readAxis('map'), now) : null;
  if (mock) console.log('mock rows', mock.book.length, mock.orders.length);
  let targets = null;
  for (let i = 0; i < 160 && !targets; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); if (r.ok) targets = await r.json(); } catch { await sleep(250); } }
  const page = targets.find(t => t.type === 'page');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }); });
  let seq = 0; const pending = new Map(), problems = [];
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, m => m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result)); ws.send(JSON.stringify({ id, method, params })); });
  ws.addEventListener('message', async ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') problems.push('exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type)) problems.push(`${m.params.type}: ` + m.params.args.map(a => a.value ?? a.description ?? '').join(' '));
    if (m.method === 'Fetch.requestPaused') {  // 모의 열 주입(이 브라우저 응답에만)
      const { requestId, request } = m.params;
      try {
        const got = await send('Fetch.getResponseBody', { requestId }), d = JSON.parse(got.base64Encoded ? Buffer.from(got.body, 'base64').toString('utf8') : got.body);
        if (/\/rm\/map\?/.test(request.url)) d.rows = d.rows.map(r => (r.kind ?? 'VIEW') === 'VIEW' ? { ...r, ...strengthOf(r) } : r);
        const add = /\/rm\/cardbook\?/.test(request.url) ? mock.book : /\/rm\/orders\?/.test(request.url) ? mock.orders : null;
        if (add && add.length) { if (d.page === 0) d.rows = [...d.rows, ...add]; d.total += add.length; d.state = 'READY'; }
        await send('Fetch.fulfillRequest', { requestId, responseCode: 200, responseHeaders: [{ name: 'content-type', value: 'application/json' }], body: Buffer.from(JSON.stringify(d)).toString('base64') });
      } catch (e) { problems.push('mock: ' + e.message); await send('Fetch.continueRequest', { requestId }).catch(() => {}); }
    }
  });
  const js = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
  await send('Page.enable'); await send('Runtime.enable');
  if (mock) await send('Fetch.enable', { patterns: ['map', 'cardbook', 'orders'].map(a => ({ urlPattern: `*/api/v1/rm/${a}?*`, requestStage: 'Response' })) });
  await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await send('Page.navigate', { url });
  let ready = false;
  for (let i = 0; i < 240 && !ready; i++) { ready = await js('!!window.__desk').catch(() => false); if (!ready) await sleep(250); }
  if (!ready) { console.log('problems', JSON.stringify(problems.slice(0, 20))); throw new Error('desk did not start'); }
  await sleep(1200);
  await js(`dispatchEvent(new KeyboardEvent('keydown', { key: 'x' })); true`); await sleep(900);
  const rect = sel => js(`(() => { const r = document.querySelector('${sel}').getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; })()`);
  const shot = async (name, top, bottom) => {
    const a = await rect(top), b = await rect(bottom);
    const clip = { x: 0, y: Math.max(0, a.y - 8), width: W, height: b.y + b.h - a.y + 16, scale: 1 };
    const r = await send('Page.captureScreenshot', { format: 'png', clip, captureBeyondViewport: true });
    const file = path.join(outDir, `${label}_${name}.png`); writeFileSync(file, Buffer.from(r.data, 'base64')); console.log('saved', file);
  };
  await shot('brief_top', '#regimeHead', '#symTable');
  await js(`document.querySelector('[data-go="obs"]').click(); true`); await sleep(1500);
  await js(`document.querySelector('[data-osym="${sym}"]').click(); true`); await sleep(1200);
  await shot(`${sym}_synth`, '#synth', '#synth');
  for (const tf of tfList.split(',')) {
    await js(`document.querySelector('#tfSeg [data-tf="${tf}"]').click(); true`); await sleep(2200);
    await shot(`${sym}_${tf}_chart`, '.obs .toolbar', '#dataNote');
  }
  // 마우스 설명: 가격 칸 위에서 세로로 훑어 구간 설명이 뜨는 첫 위치에서 캡처
  const box = await js(`(() => { const c = document.querySelector('#mainChart'); c.scrollIntoView({ block: 'start' }); const b = c.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height, sx: scrollX, sy: scrollY }; })()`);
  await sleep(500);
  let tipAt = null;
  for (let f = 0.30; f <= 0.58 && !tipAt; f += 0.01) {
    const x = box.x + box.w * 0.55, y = box.y + box.h * f;
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y }); await sleep(90);
    if (await js(`!document.querySelector('#zoneTip').hidden`)) tipAt = { x, y };
  }
  console.log('tooltip', JSON.stringify(tipAt), tipAt ? await js(`document.querySelector('#zoneTip').innerText.replace(/\\s+/g, ' ').slice(0, 400)`) : '');
  if (tipAt) { const r = await send('Page.captureScreenshot', { format: 'png', clip: { x: box.x + box.sx, y: box.y + box.sy, width: box.w, height: Math.min(box.h, H - box.y), scale: 1 } });
    writeFileSync(path.join(outDir, `${label}_${sym}_hover.png`), Buffer.from(r.data, 'base64')); console.log('saved hover'); }
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 5, y: 5 });
  await shot(`${sym}_ladder_scen`, '#scenGrid', '#obsLower');
  if (process.env.TOGGLES) {  // 겹쳐 보기 버튼마다 끄고 다시 켜기 + 시나리오 카드 '차트에 표시'를 차례로 눌러 가격선 지우기·다시 만들기
    const n = await js(`document.querySelectorAll('#ovs .ov').length`);
    for (let i = 0; i < n; i++) for (let k = 0; k < 2; k++) { await js(`document.querySelectorAll('#ovs .ov')[${i}].click(); true`); await sleep(200); }
    const sh = await js(`document.querySelectorAll('[data-sshow]').length`);
    for (let i = 0; i < sh; i++) { await js(`document.querySelectorAll('[data-sshow]')[${i}].click(); true`); await sleep(1200); }
    await js(`document.querySelector('#ovs [data-ov="plan"]').click(); true`); await sleep(300); await js(`document.querySelector('#ovs [data-ov="plan"]').click(); true`); await sleep(300);
    console.log('toggles', n, 'card-select-clicks', sh, JSON.stringify(await js(`(() => ({ pressed: [...document.querySelectorAll('#ovs .ov')].filter(b => b.getAttribute('aria-pressed') === 'true').length, canvases: document.querySelectorAll('#mainChart canvas').length, selected: [...document.querySelectorAll('[data-sshow]')].filter(b => b.classList.contains('pri')).length }))()`)));
    await shot(`${sym}_after_toggles`, '.obs .toolbar', '#dataNote');
  }
  const facts = await js(`(() => ({ ovs: [...document.querySelectorAll('#ovs .ov')].map(b => b.innerText.replace(/\\s+/g, ' ') + '=' + b.getAttribute('aria-pressed')),
    verdict: document.querySelector('#synth .verdict').innerText.replace(/\\s+/g, ' '), note: document.querySelector('#dataNote').innerText.replace(/\\s+/g, ' '),
    briefVerdict: document.querySelector('#briefVerdict').innerText.replace(/\\s+/g, ' '), canvases: document.querySelectorAll('#mainChart canvas').length }))()`);
  console.log('facts', JSON.stringify(facts, null, 1));
  if (process.env.ALL_PAGES) {
    for (const id of ['brief', 'obs', 'trade', 'strat', 'bt', 'sys', 'log']) {
      await js(`document.querySelector('[data-go="${id}"]').click(); true`); await sleep(1600);
      console.log('page', id, JSON.stringify(await js(`(() => { const p = document.querySelector('#pg-${id}'); return { shown: !p.hidden, canvases: p.querySelectorAll('canvas').length }; })()`)));
    }
  }
  console.log('problems', JSON.stringify(problems.slice(0, 20)));
} finally {
  try { ws && ws.close(); } catch {}
  proc.kill();
}
