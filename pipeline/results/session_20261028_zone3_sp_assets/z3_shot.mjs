// Headless Chrome → 데스크 개발 서버(:5180) 캡처. 브라우저의 /api/v1/feed/zone3_sp/* 요청만 로컬 폴더 파일로 응답(서버·원장 무관).
// 사용: node z3_shot.mjs <feedDir> <outDir> <label> [sym=XRP] [width=1707]
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, readFileSync, existsSync } from 'node:fs';
import path from 'node:path';

const [, , feedDir, outDir, label, sym = 'XRP', width = '1707'] = process.argv;
const W = Number(width), H = 950, PORT = 9335, URL = 'http://127.0.0.1:5180/';
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
mkdirSync(outDir, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const profile = path.resolve(outDir, 'chrome-profile');
const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, `--window-size=${W},${H}`,
  '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
let ws;
try {
  let targets = null;
  for (let i = 0; i < 160 && !targets; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); if (r.ok) targets = await r.json(); } catch { await sleep(250); } }
  const page = targets.find(t => t.type === 'page');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }); });
  let seq = 0; const pending = new Map(), problems = [], served = new Set();
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, m => m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result)); ws.send(JSON.stringify({ id, method, params })); });
  ws.addEventListener('message', async ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') problems.push('exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type)) problems.push(`${m.params.type}: ` + m.params.args.map(a => a.value ?? a.description ?? '').join(' '));
    if (m.method === 'Fetch.requestPaused') {
      const { requestId, request } = m.params, name = request.url.split('/zone3_sp/')[1].split('?')[0], f = path.join(feedDir, name);
      served.add(name);
      if (existsSync(f)) await send('Fetch.fulfillRequest', { requestId, responseCode: 200, responseHeaders: [{ name: 'content-type', value: 'application/json' }], body: readFileSync(f).toString('base64') });
      else await send('Fetch.fulfillRequest', { requestId, responseCode: 404, responseHeaders: [{ name: 'content-type', value: 'text/plain' }], body: Buffer.from('not found').toString('base64') });
    }
  });
  const js = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Fetch.enable', { patterns: [{ urlPattern: '*/api/v1/feed/zone3_sp/*', requestStage: 'Request' }] });
  await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: URL });
  let ready = false;
  for (let i = 0; i < 240 && !ready; i++) { ready = await js('!!window.__desk').catch(() => false); if (!ready) await sleep(250); }
  if (!ready) { console.log('problems', JSON.stringify(problems.slice(0, 20))); throw new Error('desk did not start'); }
  await sleep(2500);
  const rect = sel => js(`(() => { const e = document.querySelector('${sel}'); if (!e) return null; const r = e.getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height }; })()`);
  const shot = async (name, top, bottom) => {
    const a = await rect(top), b = await rect(bottom); if (!a || !b) { problems.push(`no element ${top}/${bottom}`); return; }
    const clip = { x: 0, y: Math.max(0, a.y - 8), width: W, height: Math.min(4000, b.y + b.h - a.y + 16), scale: 1 };
    const r = await send('Page.captureScreenshot', { format: 'png', clip, captureBeyondViewport: true });
    const file = path.join(outDir, `${label}_${name}.png`); writeFileSync(file, Buffer.from(r.data, 'base64')); console.log('saved', file);
  };
  const txt = sel => js(`(() => { const e = document.querySelector('${sel}'); return e ? e.innerText.replace(/\\s+/g, ' ').slice(0, 700) : null; })()`);
  // 홈
  for (const pg of ['brief', 'trade']) { await js(`document.querySelector('[data-go="${pg}"]').click(); true`); await sleep(900); console.log('overflow', pg, await js(`document.scrollingElement.scrollWidth + '/' + innerWidth`)); if (process.env.WHO) console.log('wide', pg, await js(`JSON.stringify([...document.querySelectorAll('#pg-' + '${pg}' + ' *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && !e.closest('.tbl-wrap')).slice(0, 12).map(e => (e.id ? '#' + e.id : e.tagName + '.' + e.className) + ':' + Math.round(e.getBoundingClientRect().right)))`)); }
  await js(`document.querySelector('[data-go="brief"]').click(); true`); await sleep(900);
  await shot('home_assets', '#eqChips', '#fillsMini');
  for (const s of ['#eqChips', '#posMini', '#fillsMini']) console.log(s, '|', await txt(s));
  // 자동매매
  await js(`document.querySelector('[data-go="trade"]').click(); true`); await sleep(1500);
  await shot('trade_top', '#tradeChips', '#symNow');
  for (const s of ['#tradeChips', '#perfBox', '#symNow']) console.log(s, '|', await txt(s));
  for (const t of ['pos', 'ord', 'closed', 'risk']) {
    await js(`document.querySelector('#tTabs [data-t="${t}"]').click(); true`); await sleep(600);
    const sel = { pos: '#posFull', ord: '#ordBody', closed: '#closedBody', risk: '#riskGates' }[t];
    await shot(`trade_${t}`, '#tTabs', sel); console.log(sel, '|', await txt(sel));
  }
  // 관찰 차트(4시간) + 섀도우 엔진 칸
  await js(`document.querySelector('[data-go="obs"]').click(); true`); await sleep(1500);
  await js(`document.querySelector('[data-osym="${sym}"]').click(); true`); await sleep(1500);
  await js(`document.querySelector('#tfSeg [data-tf="h4"]').click(); true`); await sleep(2500);
  await shot(`${sym}_h4_chart`, '#tfSeg', '#dataNote');
  console.log('#sigTer', '|', await txt('#sigTer'));
  const st = await rect('#sigTer'); if (st) { const r = await send('Page.captureScreenshot', { format: 'png', clip: { x: st.x, y: st.y, width: st.w, height: Math.min(st.h, 1600), scale: 1 }, captureBeyondViewport: true });
    writeFileSync(path.join(outDir, `${label}_${sym}_sigTer.png`), Buffer.from(r.data, 'base64')); }
  // 설정 대화상자
  await js(`(() => { const b = document.querySelector('[data-gcfg="terdien"]'); if (b) b.click(); return !!b; })()`).then(v => console.log('dialog btn', v)); await sleep(700);
  const dl = await rect('dialog[open]'); if (dl) { const r = await send('Page.captureScreenshot', { format: 'png', clip: { x: dl.x, y: dl.y, width: dl.w, height: Math.min(dl.h, 1400), scale: 1 }, captureBeyondViewport: true });
    writeFileSync(path.join(outDir, `${label}_dialog.png`), Buffer.from(r.data, 'base64')); console.log('dialog', await txt('dialog[open]')); }
  console.log('served', [...served].join(','));
  console.log('problems', JSON.stringify(problems.slice(0, 20)));
} finally {
  try { ws && ws.close(); } catch {}
  proc.kill();
}
