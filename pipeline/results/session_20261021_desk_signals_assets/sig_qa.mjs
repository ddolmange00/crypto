// 데스크 검증 신호 패널·차트 표식 확인(2026-10-21): headless Chrome(임시 프로필) → 개발 서버 → 폭별 화면 캡처 + 가로 넘침 검사.
// 사용: node desk_qa.mjs <url> <outDir> [widths=1707,1440,1280,390]
// 검사: 문서 가로 넘침, 화면 안에서 가로 스크롤이 생긴 칸(스크롤 폭 > 보이는 폭), 콘솔 오류·예외. 데스크 코드·서버에는 아무것도 쓰지 않는다.
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const [, , url, outDir, widthList = '1707,1440,1280,390'] = process.argv;
const H = 950, PORT = 9337, CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
mkdirSync(outDir, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const profile = path.resolve(outDir, 'chrome-profile');
const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, '--window-size=1707,950',
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
let ws;
const OVERFLOW = `(() => { const d = document.documentElement, out = [];
  if (d.scrollWidth > d.clientWidth + 1) { out.push('document ' + d.scrollWidth + '>' + d.clientWidth);
    const clipped = el => { for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) if (/(auto|scroll|hidden)/.test(getComputedStyle(a).overflowX)) return true; return false; };
    const wide = [...document.querySelectorAll('body *')].filter(el => el.offsetParent && !el.closest('[hidden]') && el.getBoundingClientRect().right > innerWidth + 1 && !clipped(el));
    const base = d.scrollWidth, cand = [...document.querySelectorAll('.page:not([hidden]) *, .gbar, .top, .rail')]; let hit = null;
    for (const el of cand) { const o = el.style.display; el.style.display = 'none'; const w = d.scrollWidth; el.style.display = o; if (w < base) hit = el; }
    if (hit) out.push('  culprit: ' + hit.tagName + '.' + (typeof hit.className === 'string' ? hit.className : '') + '#' + hit.id + ' ' + (hit.outerHTML || '').slice(0, 160));
    const all = [...document.querySelectorAll('body *')].filter(el => !el.closest('[hidden]') && el.getBoundingClientRect().right > innerWidth + 1 && el.getBoundingClientRect().width > 0);
    all.filter(el => !all.includes(el.parentElement)).slice(0, 4).forEach(el => out.push('  top-wide: ' + el.tagName + '.' + (typeof el.className === 'string' ? el.className : '') + '#' + el.id + ' w=' + Math.round(el.getBoundingClientRect().width) + ' ov=' + getComputedStyle(el.parentElement).overflowX));
    wide.filter(el => ![...el.children].some(ch => wide.includes(ch))).slice(0, 4).forEach(el => out.push('  wide: ' + (el.id ? '#' + el.id : (el.className && el.className.baseVal === undefined ? el.className : el.tagName)) + ' right=' + Math.round(el.getBoundingClientRect().right))); }
  document.querySelectorAll('main *').forEach(el => { if (!el.offsetParent || el.closest('[hidden]')) return; const cs = getComputedStyle(el);
    if (!/(auto|scroll)/.test(cs.overflowX) || el.closest('.mtape')) return; if (el.scrollWidth > el.clientWidth + 1) out.push((el.id ? '#' + el.id : el.className || el.tagName) + ' ' + el.scrollWidth + '>' + el.clientWidth); });
  return out; })()`;
try {
  let targets = null;
  for (let i = 0; i < 160 && !targets; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); if (r.ok) targets = await r.json(); } catch { await sleep(250); } }
  ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }); });
  let seq = 0; const pending = new Map(), problems = [];
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pending.set(id, m => m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result)); ws.send(JSON.stringify({ id, method, params })); });
  ws.addEventListener('message', ev => { const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Runtime.exceptionThrown') problems.push('exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text));
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') problems.push('error: ' + m.params.args.map(a => a.value ?? a.description ?? '').join(' ')); });
  const js = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
  await send('Page.enable'); await send('Runtime.enable');
  const shot = async (name, full) => { const m = full ? await js('({ w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight })') : null;
    const r = await send('Page.captureScreenshot', { format: 'png', ...(full ? { clip: { x: 0, y: 0, width: m.w, height: Math.min(m.h, 6000), scale: 1 }, captureBeyondViewport: true } : {}) });
    writeFileSync(path.join(outDir, name + '.png'), Buffer.from(r.data, 'base64')); };
  const report = {};
  for (const W of widthList.split(',').map(Number)) {
    await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: W < 600 });
    await send('Page.navigate', { url }); let ready = false;
    for (let i = 0; i < 240 && !ready; i++) { ready = await js('!!window.__desk').catch(() => false); if (!ready) await sleep(250); }
    if (!ready) throw new Error('desk did not start at ' + W);
    await sleep(1500); await js(`dispatchEvent(new KeyboardEvent('keydown', { key: 'x' })); true`); await sleep(1200);
    await js(`document.querySelector('[data-go="obs"]').click(); true`); await sleep(2600);
    await js(`document.querySelector('[data-tool="sig"]').click(); true`); await sleep(1800);
    const r = report[W] = {};
    r.h4 = await js(OVERFLOW); await shot(`${W}_BTC_4h_sig`, false);
    for (const x of [300, 500, 700, 900]) { await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y: 400 }); await sleep(120); }
    if (W === 1707) {
      await js(`document.querySelector('#obsPanel .pin').scrollTop = 900; true`); await sleep(300); await shot(`${W}_BTC_4h_sig_lower`, false);
      await js(`document.querySelector('#tfSeg [data-tf="d1"]').click(); true`); await sleep(2600); await js(`document.querySelector('[data-tool="sig"]').click(); true`); await sleep(1500);
      r.d1 = await js(OVERFLOW); await shot(`${W}_BTC_1d_sig`, false);
      await js(`document.querySelector('#sigSeg [data-sigf="1"]').click(); true`); await sleep(1500); await shot(`${W}_BTC_1d_sig_all`, false);
      await js(`document.querySelector('[data-osym="ETH"]').click(); true`); await sleep(2600); await js(`document.querySelector('[data-tool="sig"]').click(); true`); await sleep(1500); await shot(`${W}_ETH_1d_sig_all`, false);
      await js(`document.querySelector('[data-osym="BNB"]').click(); true`); await sleep(2600); await js(`document.querySelector('[data-tool="sig"]').click(); true`); await sleep(1500); await shot(`${W}_BNB_1d_sig_all`, false);
      await js(`document.querySelector('#tfSeg [data-tf="h1"]').click(); true`); await sleep(2600); await js(`document.querySelector('[data-tool="sig"]').click(); true`); await sleep(1500); await shot(`${W}_BNB_1h_sig_all`, false);
      await js(`document.querySelector('#themeBtn').click(); true`); await sleep(1500); await shot(`light_${W}_sig`, false); await js(`document.querySelector('#themeBtn').click(); true`);
    }
  }
  const facts = await js(`(() => ({ trail: [...document.querySelectorAll('#trail .tb2')].map(b => b.innerText), sig: (document.querySelector('#sigBox') || {}).innerText?.replace(/\s+/g, ' ').slice(0, 900), meta: (document.querySelector('#sigMeta') || {}).innerText }))()`);
  console.log(JSON.stringify({ report, facts, problems: problems.slice(0, 30) }, null, 1));
} finally { try { ws && ws.close(); } catch {} proc.kill(); }
