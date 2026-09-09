/* Deterministic response ordering: real watch loader/skeleton, in-memory DOM and fetch only. */
'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');

const source = readFileSync(path.join(__dirname, '../scripts/ops/desk/opportunity.js'), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}

function fixture(symbol = 'BTCUSDT', tf = '15m', realRenderer = false) {
  const elements = new Map(), requests = [], intervals = [], renders = [], errors = [], mounts = [];
  const frames = [], paints = [], aiLoads = [];
  let now = 100000, builds = 0;
  class Element {
    constructor(id = '') { this.id = id; this.children = []; this.style = {}; this.open = false; }
    get innerHTML() { return this.html || ''; }
    get textContent() { return this.text || ''; }
    set textContent(value) { this.innerHTML = value; }
    set innerHTML(value) {
      for (const child of [...this.children]) child.remove();
      this.html = String(value);
      this.text = String(value);
      for (const match of String(value).matchAll(/\bid="([^"]+)"/g)) this.appendChild(new Element(match[1]));
    }
    get firstChild() { return this.children[0] || null; }
    appendChild(child) {
      child.parent = this;
      this.children.push(child);
      if (child.id) elements.set(child.id, child);
      return child;
    }
    insertBefore(child, before) {
      this.appendChild(child);
      this.children.pop();
      this.children.splice(this.children.indexOf(before), 0, child);
    }
    remove() {
      for (const child of [...this.children]) child.remove();
      if (elements.get(this.id) === this) elements.delete(this.id);
      if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this);
    }
    addEventListener() {}
  }
  for (const id of ['watch-main', 'watch-strip', 'watch-desc', 'watch-meta']) elements.set(id, new Element(id));
  const sandbox = {
    curSym: symbol, curTf: tf, curPage: 'observe', deskViews: {observe: 'symbol'},
    lastWatch: null, watchTimer: null, tvKey: '', showTv: false, lastStatus: null, realRenderer,
    WATCH_POLL_MS: 12000, MISSING_DISPLAY: '미확인', TV_ATTRIB: '',
    TF_KR: {'15m': '15분', '1h': '1시간'},
    TF_MS: {'15m': 900000, '1h': 3600000},
    esc: value => String(value ?? ''), num: value => String(value), pct: value => String(value),
    isNum: value => value != null && Number.isFinite(Number(value)), countDisplay: value => String(value),
    cell: (label, value) => `<span>${label}: ${value}</span>`,
    Date: class extends Date { static now() { return now; } },
    console: {error: (...args) => errors.push(args.map(String).join(' '))},
    document: {hidden: false, createElement: () => new Element()},
    $: id => elements.get(id) || null,
    setIfChanged: (id, html) => { const el = elements.get(id); if (el && el.innerHTML !== html) el.innerHTML = html; },
    symTabs() {}, emptyState: (...parts) => parts.join(' · '), whyText: (_, reason) => reason,
    configureWatchPanels: () => { builds++; },
    dataFail: id => { elements.get(id).innerHTML = 'fixture: 조회 실패'; },
    setInterval: fn => { intervals.push(fn); return intervals.length; },
    requestAnimationFrame: fn => { frames.push(fn); return frames.length; },
    paintWatchChart: (...args) => paints.push(args),
    aiLoad: () => aiLoads.push(sandbox.curSym),
    fetch(url) {
      const parsed = new URL(url, 'http://fixture.invalid');
      assert.equal(parsed.pathname, '/api/observe', 'fixture must never access another endpoint');
      const pending = deferred();
      const req = {
        symbol: parsed.searchParams.get('symbol'), tf: parsed.searchParams.get('tf'),
        payload(label = 'snapshot') {
          return {symbol: this.symbol, chart_tf: this.tf, label,
            description: `${this.symbol} ${this.tf} ${label}`, tradingview: `BINANCE:${this.symbol}.P`,
            candles: [{t: 1000000, o: 10, h: 11, l: 9, c: 10, label}]};
        },
        succeed(label) { pending.resolve({ok: true, status: 200, json: () => Promise.resolve(this.payload(label))}); },
        fail() { pending.reject(new Error('fixture network failure')); },
        httpFail() { pending.resolve({ok: false, status: 503, json: () => Promise.resolve({error: 'fixture unavailable'})}); },
        jsonLater() {
          const body = deferred();
          pending.resolve({ok: true, status: 200, json: () => body.promise});
          return body;
        },
      };
      requests.push(req);
      return pending.promise;
    },
    render(j, silent) {
      renders.push({symbol: j.symbol, tf: j.chart_tf, label: j.label, silent});
      elements.get('watch-strip').innerHTML = `${j.symbol} ${j.chart_tf} ${j.label}`;
      elements.get('watch-desc').textContent = j.description;
      elements.get('watch-meta').textContent = '';
      assert.ok(elements.get('bot-chart'), 'recovery must restore the chart skeleton');
      elements.get('bot-chart').textContent = j.label;
    },
    mount: symbol => mounts.push(symbol),
  };
  vm.createContext(sandbox);
  vm.runInContext(source + `
    if (!realRenderer) fillWatch = render;
    loadWatchAi = aiLoad;
    flashSet = setIfChanged;
    mountTv = mount;
    globalThis.watchState = () => ({lastWatch, watchStaleSince, watchWarmPromise});
  `, sandbox, {filename: 'opportunity.js'});
  return {
    sandbox, requests, intervals, renders, errors, mounts, paints, aiLoads,
    frame() { const batch = frames.splice(0); batch.forEach(fn => fn()); },
    drainFrames() { while (frames.length) this.frame(); },
    state: () => sandbox.watchState(),
    el: id => elements.get(id),
    builds: () => builds,
    advance: ms => { now += ms; },
    load(sym = sandbox.curSym, nextTf = sandbox.curTf, keep = true) {
      sandbox.curSym = sym; sandbox.curTf = nextTf;
      return sandbox.loadWatch(keep);
    },
    poll() { assert.equal(intervals.length, 1, 'one watch poller'); intervals[0](); },
  };
}
async function seed(h, label = 'seed') {
  h.load(); h.requests.at(-1).succeed(label); await flush();
  assert.equal(h.state().lastWatch.label, label);
}
function assertCurrent(h, symbol, tf, label) {
  const current = h.state().lastWatch;
  assert.ok(current);
  assert.equal(current.symbol, symbol);
  assert.equal(current.chart_tf, tf);
  assert.equal(current.label, label);
  assert.equal(h.el('watch-strip').innerHTML, `${symbol} ${tf} ${label}`);
}
function assertCleared(h) {
  assert.equal(h.state().lastWatch, null);
  assert.equal(h.state().watchStaleSince, null);
  assert.equal(h.el('watch-strip').innerHTML, '');
  assert.equal(h.el('watch-desc').textContent, '');
  assert.equal(h.el('watch-stale'), undefined);
}

for (const selection of ['symbol', 'timeframe']) {
  for (const outcome of ['success', 'failure']) {
    test(`captured ${selection} rejects ${outcome} even before the next request starts`, async () => {
      const h = fixture(); h.load();
      if (selection === 'symbol') h.sandbox.curSym = 'ETHUSDT'; else h.sandbox.curTf = '1h';
      if (outcome === 'success') h.requests[0].succeed('old'); else h.requests[0].fail();
      await flush();
      assertCleared(h); assert.equal(h.renders.length, 0); assert.equal(h.errors.length, 0);
    });
  }
}

for (const phase of ['initial', 'polling']) {
  for (const selection of ['symbol', 'timeframe']) {
    for (const outcome of ['success', 'failure']) {
      test(`${phase}: late ${outcome} cannot overwrite newer ${selection}`, async () => {
        const h = fixture();
        if (phase === 'polling') { await seed(h); h.poll(); } else h.load();
        const old = h.requests.at(-1);
        const symbol = selection === 'symbol' ? 'ETHUSDT' : 'BTCUSDT';
        const tf = selection === 'timeframe' ? '1h' : '15m';
        h.load(symbol, tf);
        h.requests.at(-1).succeed('new'); await flush();
        const count = h.renders.length;
        if (outcome === 'success') old.succeed('old'); else old.fail();
        await flush();
        assertCurrent(h, symbol, tf, 'new');
        assert.equal(h.renders.length, count);
        assert.equal(h.state().watchStaleSince, null);
        assert.equal(h.errors.length, 0);
      });
    }
  }
  for (const outcome of ['success', 'failure']) {
    test(`${phase}: generation rejects older ${outcome} for identical symbol/TF`, async () => {
      const h = fixture();
      if (phase === 'polling') { await seed(h); h.poll(); } else h.load();
      const old = h.requests.at(-1);
      // A manual refresh may supersede a pending poll; recurring polls themselves coalesce.
      const requestCount = h.requests.length;
      h.load();
      assert.equal(h.requests.length, requestCount + 1);
      h.requests.at(-1).succeed('latest'); await flush();
      if (outcome === 'success') old.succeed('old'); else old.fail();
      await flush();
      assertCurrent(h, 'BTCUSDT', '15m', 'latest');
      assert.equal(h.state().watchStaleSince, null);
      assert.equal(h.errors.length, 0);
    });
  }
}

for (const phase of ['initial', 'polling', 'warm']) {
  for (const departure of ['page', 'view']) {
    for (const outcome of ['success', 'failure']) {
      test(`${phase}: ${departure} departure ignores late ${outcome}`, async () => {
        const h = fixture();
        if (phase === 'polling') { await seed(h); h.poll(); }
        else { if (phase === 'warm') h.sandbox.warmWatchAtBoot(); h.load(); }
        const request = h.requests.at(-1), count = h.renders.length, before = h.state().lastWatch;
        if (departure === 'page') h.sandbox.curPage = 'trading'; else h.sandbox.deskViews.observe = 'sources';
        if (outcome === 'success') request.succeed('late'); else request.fail();
        await flush();
        assert.equal(h.state().lastWatch, before);
        assert.equal(h.renders.length, count);
        assert.equal(h.requests.length, phase === 'polling' ? 2 : 1, 'no stale warm fallback');
        assert.equal(h.errors.length, 0);
        assert.equal(h.state().watchStaleSince, null);
        assert.equal(h.mounts.length, 0);
      });
    }
  }
}

for (const selection of ['symbol', 'timeframe']) {
  for (const failure of ['network', 'HTTP']) {
    test(`selection ${selection}: keepSkeleton clears previous display even on ${failure} failure`, async () => {
      const h = fixture(); await seed(h);
      h.poll(); h.requests.at(-1).fail(); await flush();
      assert.ok(h.state().watchStaleSince);
      const beforeBuilds = h.builds();
      if (selection === 'symbol') h.load('ETHUSDT'); else h.sandbox.setTf('1h');
      assertCleared(h);
      assert.equal(h.builds(), beforeBuilds + 1, 'selection changes rebuild reparented panels');
      if (failure === 'HTTP') h.requests.at(-1).httpFail(); else h.requests.at(-1).fail();
      await flush(); assertCleared(h);
      assert.match(h.el('watch-main').innerHTML, /조회 실패/);
      h.sandbox.toggleTv(); assert.equal(h.mounts.length, 0, 'TV cannot resurrect old selection');
      h.poll(); h.requests.at(-1).succeed('recovered'); await flush();
      assertCurrent(h, h.sandbox.curSym, h.sandbox.curTf, 'recovered');
    });
  }
}

for (const symbol of ['BTCUSDT', 'ETHUSDT']) {
  test(`warm reuse retains actual ${symbol}/15m provenance`, async () => {
    const h = fixture(symbol);
    h.sandbox.warmWatchAtBoot(); h.load(); h.load();
    assert.equal(h.requests.length, 1);
    h.requests[0].succeed('warm'); await flush();
    assertCurrent(h, symbol, '15m', 'warm');
    assert.equal(h.renders.length, 1);
    assert.equal(h.state().watchWarmPromise, null);
  });
}
for (const mismatch of ['symbol', 'timeframe', 'expired']) {
  test(`warm ${mismatch} cannot supply a different request`, async () => {
    const h = fixture('ETHUSDT'); h.sandbox.warmWatchAtBoot();
    if (mismatch === 'expired') h.advance(15001);
    const symbol = mismatch === 'symbol' ? 'BTCUSDT' : 'ETHUSDT';
    const tf = mismatch === 'timeframe' ? '1h' : '15m';
    h.load(symbol, tf); assert.equal(h.requests.length, 2);
    h.requests[1].succeed('fresh'); await flush();
    h.requests[0].succeed('wrong-warm'); await flush();
    assertCurrent(h, symbol, tf, 'fresh'); assert.equal(h.renders.length, 1);
  });
}
test('warm reuse includes the 15-second freshness boundary', async () => {
  const h = fixture(); h.sandbox.warmWatchAtBoot(); h.advance(15000); h.load();
  assert.equal(h.requests.length, 1); h.requests[0].succeed('boundary'); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'boundary');
});
for (const outcome of ['success', 'failure']) {
  test(`superseded warm ${outcome} cannot repaint or start a fallback`, async () => {
    const h = fixture(); h.sandbox.warmWatchAtBoot(); h.load(); h.load('ETHUSDT');
    h.requests[1].succeed('new'); await flush();
    if (outcome === 'success') h.requests[0].succeed('old'); else h.requests[0].fail();
    await flush(); assertCurrent(h, 'ETHUSDT', '15m', 'new');
    assert.equal(h.requests.length, 2); assert.equal(h.renders.length, 1);
  });
}
test('active warm failure falls back to its captured request and exposes fallback failure', async () => {
  const h = fixture('ETHUSDT'); h.sandbox.warmWatchAtBoot(); h.load();
  h.requests[0].fail(); await flush();
  assert.equal(h.requests.length, 2);
  assert.equal(h.requests[1].symbol, 'ETHUSDT'); assert.equal(h.requests[1].tf, '15m');
  h.requests[1].fail(); await flush(); assertCleared(h);
  assert.match(h.el('watch-main').innerHTML, /조회 실패/);
});
test('stale warm completion cannot clear a replacement warm promise', async () => {
  const h = fixture(); h.sandbox.warmWatchAtBoot(); h.load(); h.load('ETHUSDT');
  h.sandbox.warmWatchAtBoot(); const replacement = h.state().watchWarmPromise;
  h.requests[0].succeed('old'); await flush();
  assert.equal(h.state().watchWarmPromise, replacement);
  h.load(); h.requests[2].succeed('replacement'); await flush();
  h.requests[1].succeed('superseded'); await flush();
  assertCurrent(h, 'ETHUSDT', '15m', 'replacement');
});
test('slow initial load survives repeated polls and polling resumes after it completes', async () => {
  const h = fixture(); h.load();
  for (let i = 0; i < 3; i++) { h.advance(12000); h.poll(); }
  assert.equal(h.requests.length, 1);
  h.requests[0].succeed('initial'); await flush(); assertCurrent(h, 'BTCUSDT', '15m', 'initial');
  h.poll(); assert.equal(h.requests.length, 2); h.requests[1].succeed('poll'); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'poll');
});
test('latest failure cannot be replaced by an older same-selection success', async () => {
  const h = fixture(); h.load(); h.load(); h.requests[1].fail(); await flush();
  h.requests[0].succeed('old'); await flush(); assertCleared(h);
  assert.match(h.el('watch-main').innerHTML, /조회 실패/);
});
test('returning to a symbol rejects its first visit response', async () => {
  const h = fixture(); h.load(); h.load('ETHUSDT'); h.load('BTCUSDT');
  h.requests[2].succeed('return'); await flush(); h.requests[0].succeed('first'); h.requests[1].fail(); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'return'); assert.equal(h.errors.length, 0);
});
test('response body resolving after timeframe switch is discarded', async () => {
  const h = fixture(); h.load(); const body = h.requests[0].jsonLater(); await flush();
  h.sandbox.setTf('1h'); h.requests[1].succeed('hour'); await flush();
  body.resolve(h.requests[0].payload('quarter')); await flush();
  assertCurrent(h, 'BTCUSDT', '1h', 'hour');
});
test('same-selection polling failure marks the retained snapshot stale and recovery clears it', async () => {
  const h = fixture(); await seed(h); const builds = h.builds();
  h.poll(); h.requests.at(-1).fail(); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'seed'); assert.ok(h.state().watchStaleSince);
  assert.match(h.el('watch-stale').textContent, /갱신 실패/);
  const since = h.state().watchStaleSince;
  h.advance(5000); h.poll(); h.requests.at(-1).fail(); await flush();
  assert.equal(h.state().watchStaleSince, since);
  h.poll(); h.requests.at(-1).succeed('recovery'); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'recovery');
  assert.equal(h.state().watchStaleSince, null); assert.equal(h.el('watch-stale'), undefined);
  assert.equal(h.builds(), builds, 'same selection preserves existing panel DOM');
});
test('polling detects selection changes made without loadWatch', async () => {
  const h = fixture(); await seed(h); h.sandbox.curSym = 'ETHUSDT'; h.poll();
  assertCleared(h); h.requests.at(-1).fail(); await flush(); assertCleared(h);
});
test('empty selection clears previous state and invalidates pending polling', async () => {
  const h = fixture(); await seed(h); h.poll(); const pending = h.requests.at(-1);
  h.load(''); assertCleared(h); assert.match(h.el('watch-main').innerHTML, /관찰 대기/);
  const count = h.requests.length; pending.succeed('late'); await flush(); h.poll();
  assert.equal(h.requests.length, count); assertCleared(h);
});
test('inactive load and hidden polling never start requests', async () => {
  const h = fixture(); h.sandbox.curPage = 'trading'; await h.load();
  h.sandbox.curPage = 'observe'; h.sandbox.deskViews.observe = 'context'; await h.load();
  assert.equal(h.requests.length, 0); assert.equal(h.intervals.length, 0);
  h.sandbox.deskViews.observe = 'symbol'; await seed(h); h.sandbox.document.hidden = true; h.poll();
  assert.equal(h.requests.length, 1);
});
test('empty selection cleanup also runs outside the active observe/symbol page', async () => {
  const h = fixture(); await seed(h); h.poll();
  h.sandbox.curPage = 'trading'; h.sandbox.deskViews.observe = 'sources';
  h.load(''); assertCleared(h); assert.match(h.el('watch-main').innerHTML, /서버 유니버스 미수신/);
  h.requests[1].succeed('late'); await flush(); assertCleared(h);
  assert.equal(h.requests.length, 2);
});
test('slow polling failure is not starved by later interval ticks', async () => {
  const h = fixture(); await seed(h); h.poll();
  for (let i = 0; i < 3; i++) { h.advance(12000); h.poll(); }
  assert.equal(h.requests.length, 2); h.requests[1].fail(); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'seed'); assert.ok(h.state().watchStaleSince);
  h.poll(); h.requests[2].succeed('recovered'); await flush();
  assertCurrent(h, 'BTCUSDT', '15m', 'recovered');
});
for (const change of ['symbol', 'timeframe', 'page', 'view', 'skeleton']) {
  test(`real renderer: queued frame is discarded after ${change} changes`, async () => {
    const h = fixture('BTCUSDT', '15m', true); await seed(h);
    h.frame(); // Pause between the two animation frames, where reparenting/selection can occur.
    if (change === 'symbol') h.load('ETHUSDT');
    else if (change === 'timeframe') h.sandbox.setTf('1h');
    else if (change === 'page') h.sandbox.curPage = 'trading';
    else if (change === 'view') h.sandbox.deskViews.observe = 'sources';
    else h.load('BTCUSDT', '15m', false);
    h.drainFrames(); assert.equal(h.paints.length, 0);
    if (h.requests.length > 1) {
      h.requests[1].succeed('new'); await flush(); h.drainFrames();
      assert.equal(h.paints.length, 1);
      assert.equal(h.paints[0][0][0].label, 'new');
      assert.equal(h.paints[0][4], change === 'timeframe' ? 3600000 : 900000);
    }
  });
}
test('real renderer: only the latest committed snapshot can paint a queued chart', async () => {
  const h = fixture('BTCUSDT', '15m', true); await seed(h);
  h.poll(); h.requests[1].succeed('new'); await flush(); h.drainFrames();
  assert.equal(h.paints.length, 1); assert.equal(h.paints[0][0][0].label, 'new');
});
test('real renderer: failed new selection cannot expose the previously queued chart', async () => {
  const h = fixture('BTCUSDT', '15m', true); await seed(h);
  h.load('ETHUSDT'); h.requests[1].fail(); await flush(); h.drainFrames();
  assertCleared(h); assert.equal(h.paints.length, 0);
});
test('real renderer: malformed polling response clears partial output instead of retaining a false success', async () => {
  const h = fixture('BTCUSDT', '15m', true); await seed(h); h.poll();
  const body = h.requests[1].jsonLater();
  body.resolve({...h.requests[1].payload('bad'), direction: {groups: {}}});
  await flush(); h.drainFrames(); assertCleared(h); assert.equal(h.paints.length, 0);
  assert.match(h.el('watch-main').innerHTML, /조회 실패/);
});
test('real renderer: library refresh cannot refill hidden or mismatched selection', async () => {
  const h = fixture('BTCUSDT', '15m', true); await seed(h); h.drainFrames();
  const j = h.state().lastWatch, before = h.el('watch-strip').innerHTML, aiCount = h.aiLoads.length;
  h.sandbox.deskViews.observe = 'sources'; h.sandbox.fillWatch(j, true);
  h.sandbox.deskViews.observe = 'symbol'; h.sandbox.curSym = 'ETHUSDT'; h.sandbox.fillWatch(j, true);
  h.sandbox.curSym = 'BTCUSDT'; h.sandbox.curTf = '1h'; h.sandbox.fillWatch(j, true);
  assert.equal(h.el('watch-strip').innerHTML, before); assert.equal(h.aiLoads.length, aiCount);
});

for (const polling of [false, true]) for (const key of ['symbol', 'chart_tf']) {
  test(`mismatched response ${key}, polling=${polling}, is never committed`, async () => {
    const h = fixture();
    if (polling) { await seed(h); h.poll(); } else h.load();
    const request=h.requests.at(-1), body=request.jsonLater();
    body.resolve({...request.payload('wrong'),[key]:key==='symbol'?'ETHUSDT':'1h'});
    await flush();
    if(polling){assertCurrent(h,'BTCUSDT','15m','seed');assert.ok(h.state().watchStaleSince);}
    else {assertCleared(h);assert.match(h.el('watch-main').innerHTML,/조회 실패/);}
  });
}
