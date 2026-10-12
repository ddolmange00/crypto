// Headless Chrome (temp profile) → desk dev server → 관찰 화면 캡처. 의존성 없음(Node 24 내장 WebSocket·fetch).
// 사용: node cdp_shot.mjs <url> <outDir> <label> [sym=BTC] [tf=h4] [width=1680]
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const [, , url, outDir, label, sym = 'BTC', tf = 'h4', width = '1680'] = process.argv;
const W = Number(width), H = 1300, PORT = 9333;
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
mkdirSync(outDir, { recursive: true });
const profile = path.join(outDir, 'chrome-profile');
const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, `--window-size=${W},${H}`,
  '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws;
try {
  let targets = null;
  for (let i = 0; i < 60 && !targets; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); if (r.ok) targets = await r.json(); } catch { await sleep(250); } }
  const page = targets.find(t => t.type === 'page');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }); });
  let seq = 0; const pending = new Map(), problems = [];
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') problems.push('exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type)) problems.push(`${m.params.type}: ` + m.params.args.map(a => a.value ?? a.description ?? '').join(' '));
  });
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, m => m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result)); ws.send(JSON.stringify({ id, method, params })); });
  const js = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await send('Page.navigate', { url });
  let ready = false;
  for (let i = 0; i < 200 && !ready; i++) { ready = await js('!!window.__desk').catch(() => false); if (!ready) await sleep(250); }
  if (!ready) { console.log('problems', JSON.stringify(problems.slice(0, 20))); throw new Error('desk did not start'); }
  await sleep(1200);
  await js(`dispatchEvent(new KeyboardEvent('keydown', { key: 'x' })); true`);
  await sleep(900);
  await js(`document.querySelector('[data-go="obs"]').click(); true`);
  await sleep(1500);
  await js(`document.querySelector('[data-osym="${sym}"]').click(); true`);
  await sleep(1200);
  await js(`document.querySelector('#tfSeg [data-tf="${tf}"]').click(); true`);
  await sleep(2500);
  const rect = sel => js(`(() => { const r = document.querySelector('${sel}').getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; })()`);
  const shot = async (name, top, bottom) => {
    const a = await rect(top), b = await rect(bottom);
    const clip = { x: 0, y: Math.max(0, a.y - 8), width: W, height: b.y + b.h - a.y + 16, scale: 1 };
    const r = await send('Page.captureScreenshot', { format: 'png', clip, captureBeyondViewport: true });
    const file = path.join(outDir, `${label}_${name}.png`); writeFileSync(file, Buffer.from(r.data, 'base64')); console.log('saved', file, JSON.stringify(clip));
  };
  await shot(`${sym}_${tf}_synth`, '#synth', '#synth');
  await shot(`${sym}_${tf}_chart`, '.obs .toolbar', '#dataNote');
  const layout = `(() => { const c = document.querySelector('#mainChart'), top0 = c.getBoundingClientRect().top;
    const rows = [...c.querySelectorAll('table tr')].map(r => Math.round(r.getBoundingClientRect().top - top0) + '+' + Math.round(r.getBoundingClientRect().height));
    const labs = ['#mainLabel', '#paneVol', '#paneOi', '#paneFund'].map(id => { const e = document.querySelector(id); return id + '=' + (e.hidden ? 'hidden' : (e.style.top || '(css)')); });
    return { chartH: c.clientHeight, charts: c.querySelectorAll('.tv-lightweight-charts').length, canvases: c.querySelectorAll('canvas').length, rows, labs, synthRows: document.querySelectorAll('#synth .cr').length, trendFacts: document.querySelectorAll('#synth .fact').length }; })()`;
  console.log('layout', JSON.stringify(await js(layout)));
  // 재생성 경로: 같은 봉 버튼을 두 번 더 눌러도 차트·캔버스가 쌓이지 않아야 한다
  for (let i = 0; i < 2; i++) { await js(`document.querySelector('#tfSeg [data-tf="${tf}"]').click(); true`); await sleep(1500); }
  console.log('after-rebuild', JSON.stringify(await js(layout)));
  // 종합 칸 대화상자: 해석 규칙 버튼 · 첫 행 · 배경 눌러 닫기
  const dlgShot = async name => { const b = await js(`(() => { const d = document.querySelector('#dlg'); if (!d.open) return null; const r = d.getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; })()`);
    if (!b) { console.log('dialog', name, 'NOT OPEN'); return; }
    const r = await send('Page.captureScreenshot', { format: 'png', clip: { x: b.x, y: b.y, width: b.w, height: Math.min(b.h, H), scale: 1 } });
    const file = path.join(outDir, `${label}_${name}.png`); writeFileSync(file, Buffer.from(r.data, 'base64')); console.log('saved', file); };
  if (process.env.SIM_TREND) {  // 합성 엔진 추세 행(READY·STALE·UNAVAILABLE·MISSING)을 페이지 메모리에만 넣고 다시 그린다
    await js(`(() => { const H = 3600e6, h1 = Math.floor(Date.now() * 1000 / H) * H, h4 = Math.floor(Date.now() * 1000 / (4 * H)) * 4 * H, S = window.__desk.symbols;
      S.BTC.trend = [{ tf: 'H1', status: 'READY', direction: 'Up', health: 'Weakening', maturity: 'Late', hazard: 'Rising', mapBias: 'Up', mapBiasSource: 'D1', flow: 'Range', nearMajor: true, roomUp: 1.25, roomDown: null, at: h1, validUntil: h1 + H },
        { tf: 'H4', status: 'STALE', reason: 'LANE_CLOSE_OVERDUE', direction: 'Range', health: 'Healthy', maturity: 'Mid', hazard: 'Low', mapBias: 'Up', mapBiasSource: 'D1', flow: 'Range', nearMajor: false, roomUp: 2.4, roomDown: 0.8, at: h4 - 8 * H, validUntil: h4 - 4 * H }];
      S.ETH.trend = [{ tf: 'H1', status: 'UNAVAILABLE', reason: 'NO_TREND_CONTEXT_AT_LANE_CLOSE', at: h1, validUntil: h1 + H }, { tf: 'H4', status: 'MISSING', reason: 'NO_LANE_CLOSE_SINCE_START', at: null, validUntil: null }];
      document.querySelector('[data-osym="${sym}"]').click(); return true; })()`); await sleep(1500);
    console.log('sim-trend', JSON.stringify(await js(layout)));
    await shot(`${sym}_sim_trend_synth`, '#synth', '#synth');
    await js(`document.querySelector('[data-go="brief"]').click(); true`); await sleep(1500);
    await shot('brief_sim_trend_regime', '#regimeHead', '#regimeHead');
    await js(`document.querySelector('[data-go="obs"]').click(); true`); await sleep(1200);
  }
  if (process.env.DRAG_TEST) {  // 가격 칸 아래 경계를 60px 끌어 내림 → 이름표가 따라오고, 재생성(봉 버튼) 뒤에도 비율 유지
    const sep = await js(`(() => { const c = document.querySelector('#mainChart'); c.scrollIntoView({ block: 'center' }); const rows = [...c.querySelectorAll('table tr')], r0 = rows[0].getBoundingClientRect(), b = c.getBoundingClientRect(); return { x: b.left + b.width * 0.4, y: r0.bottom + 0.5 }; })()`);
    await sleep(400);
    const mouse = (type, y, extra = {}) => send('Input.dispatchMouseEvent', { type, x: sep.x, y, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1, ...extra });
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: sep.x, y: sep.y, buttons: 0 }); await sleep(150);
    await mouse('mousePressed', sep.y); for (let k = 1; k <= 6; k++) { await mouse('mouseMoved', sep.y + k * 10); await sleep(40); } await mouse('mouseReleased', sep.y + 60); await sleep(600);
    console.log('after-drag', JSON.stringify(await js(layout)));
    await js(`document.querySelector('#tfSeg [data-tf="${tf}"]').click(); true`); await sleep(1800);
    console.log('after-drag-rebuild', JSON.stringify(await js(layout)));
    await shot(`${sym}_${tf}_after_drag`, '.obs .toolbar', '#dataNote');
  }
  if (process.env.SIM_ERROR) {  // readmodel 조회 실패: 추세 행 없음/있음 두 경우의 엔진 칸 문구
    const text = () => js(`document.querySelector('#synth .sb').innerText.replace(/\\s+/g, ' ').slice(0, 160)`);
    await js(`window.__desk.liveError = 'simulated'; window.__desk.symbols['${sym}'].trend = []; document.querySelector('[data-osym="${sym}"]').click(); true`); await sleep(1200);
    console.log('sim-error-empty', await text());
    await js(`window.__desk.symbols['${sym}'].trend = [{ tf: 'H1', status: 'READY', direction: 'Down', health: 'Broken', maturity: 'Early', hazard: 'High', mapBias: 'Neutral', mapBiasSource: 'Range', flow: 'Down', nearMajor: false, roomUp: null, roomDown: 3.2, at: 1, validUntil: 2 }]; document.querySelector('[data-osym="${sym}"]').click(); true`); await sleep(1200);
    console.log('sim-error-rows', await text());
    await js(`window.__desk.liveError = null; true`);
  }
  if (process.env.SIM_MISSING) {  // 데이터가 빈 지표 칸: 칸 번호 당김·이름표 숨김 확인(페이지 메모리만 바꿈)
    await js(`${JSON.stringify(process.env.SIM_MISSING.split(','))}.forEach(k => { window.__desk.symbols['${sym}'][k] = []; }); document.querySelector('#tfSeg [data-tf="${tf}"]').click(); true`); await sleep(1800);
    console.log('sim-missing', process.env.SIM_MISSING, JSON.stringify(await js(layout)));
    await shot(`${sym}_${tf}_missing_${process.env.SIM_MISSING.replace(/,/g, '-')}`, '.obs .toolbar', '#dataNote');
  }
  if (process.env.ALL_PAGES) {  // 모든 메뉴 화면을 차례로 그려 오류가 없는지(기록 화면 리플레이 차트 = zoneLayer)
    for (const id of ['brief', 'obs', 'trade', 'strat', 'bt', 'sys', 'log']) {
      await js(`document.querySelector('[data-go="${id}"]').click(); true`); await sleep(1600);
      const st = await js(`(() => { const p = document.querySelector('#pg-${id}'); return { shown: !p.hidden, canvases: p.querySelectorAll('canvas').length, h: Math.round(p.getBoundingClientRect().height) }; })()`);
      console.log('page', id, JSON.stringify(st));
    }
    await js(`document.querySelector('[data-go="obs"]').click(); true`); await sleep(1200);
  }
  if (process.env.SHOT_DIALOGS) {  // 종합 칸 대화상자: 해석 규칙 버튼 · 펀딩 행 · 배경 눌러 닫기
    await js(`document.querySelector('#synth').scrollIntoView(); document.querySelector('#rulesBtn').click(); true`); await sleep(600); await dlgShot('rules_dialog');
    await js(`const d = document.querySelector('#dlg'); d.dispatchEvent(new MouseEvent('click', { bubbles: true })); true`); await sleep(300);
    console.log('backdrop-close', await js(`!document.querySelector('#dlg').open`));
    await js(`document.querySelector('#synth .cr[data-rule="펀딩"]').click(); true`); await sleep(600); await dlgShot('rule_funding');
    await js(`document.querySelector('#dlg [data-close]').click(); true`); await sleep(300);
  }
  console.log('problems', JSON.stringify(problems.slice(0, 20)));
} finally {
  try { ws && ws.close(); } catch { /* closing */ }
  proc.kill();
}
