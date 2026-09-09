/* node tests/desk_backtest_harness.cjs <existing Playwright node_modules>
   Real browser + in-memory API fixtures only. No server, bot or real data access. */
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const {chromium} = require(require.resolve('playwright', {paths: [process.argv[2] || root]}));

(async () => {
  const browser = await chromium.launch({headless: true, channel: 'chrome'});
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 900}});
    const errors = [], calls = [], runs = [];
    let setupError = false, entriesError = false, setupDelay = false, releaseSetup;
    const setup = {
      datasets: [
        {id: 'one', symbol: 'BTCUSDT', start: '2026-06-01', end: '2026-06-05', files: 10, missing: 0},
        {id: 'two', symbol: 'ETHUSDT', start: '2026-07-01', end: '2026-07-10', files: 12, missing: 0},
      ],
      strategies: [{id: 'A', name: '전략 A', style: 'swing', sides: 'long'}, {id: 'B', name: '전략 B', style: 'day', sides: 'short'}],
      bundles: [{file: 'bundle.json', bundle_id: '테스트 번들', strategy_id: 'B', steps: 2, valid: true}],
      run: {status: 'idle'},
    };
    let entries = [{id: 'first', label: '첫 성적', source_kr: '런'}, {id: 'second', label: '둘째 성적', source_kr: '런'}];
    const html = `<!doctype html><html><body>
      <div id="btest-meta"></div><div id="btest-strip"></div>
      <section id="run"><div id="btest-right"></div></section>
      <section id="drafts" hidden><textarea id="nl-strategy"></textarea><div id="nl-note"></div><div id="btest-left-extra"></div></section>
      <section id="compare" hidden><div id="btest-variation"></div><div id="btest-compare"></div><div id="research-trials"></div></section>
      <script>
      let curPage='backtest', deskViews={backtest:'run'}, btPollTimer=null;
      const $=id=>document.getElementById(id), H={'Content-Type':'application/json'}, MISSING_DISPLAY='미확인';
      const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
      const cell=(k,v)=>'<span>'+k+': '+v+'</span>', countDisplay=(v,u='')=>String(v??'미확인')+u;
      const isNum=v=>v!=null&&Number.isFinite(Number(v));
      const toast=v=>{window.lastToast=v;}, dataFail=(id)=>{$(id).textContent='조회 실패';};
      window.confirm=()=>true;
      window.setInterval=fn=>{window.pollTick=fn;return 1;};
      window.clearInterval=()=>{window.pollTick=null;};
      function chooseDeskView(page,view){deskViews[page]=view;for(const v of ['run','compare','drafts'])$(v).hidden=v!==view;return loadBacktest();}
      </script></body></html>`;
    page.on('pageerror', e => errors.push(String(e)));
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      assert.equal(url.origin, 'http://fixture.test');
      if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: html});
      calls.push(url.pathname);
      if (url.pathname === '/api/replay/setup') {
        if (setupDelay) await new Promise(resolve => releaseSetup = resolve);
        return route.fulfill({status: setupError ? 503 : 200, json: setup});
      }
      if (url.pathname === '/api/replay/run') {
        runs.push(req.postDataJSON());
        return route.fulfill({json: {started: 'fixture'}});
      }
      if (url.pathname === '/api/replay/status') return route.fulfill({json: {status:'running', total_ticks:100, progress_pct:20}});
      if (url.pathname === '/api/replay/entries') return route.fulfill({json: {available:!entriesError, entries, reason:'fixture error'}});
      if (url.pathname === '/api/replay/dials') return route.fulfill({json: {available:true, dials:[{key:'threshold',value:3}]}});
      if (url.pathname === '/api/replay/compare') return route.fulfill({json: {
        available:true, a:entries.find(e=>e.id===url.searchParams.get('a')), b:entries.find(e=>e.id===url.searchParams.get('b')),
        rows:[{group:'손익',label:'실현손익',a:1,b:2,delta:1,digits:2,unit:'USDT'}], warnings:['선택 구간이 다릅니다'],
      }});
      if (url.pathname === '/api/bundle_drafts') return route.fulfill({json: {drafts:[{draft_id:1,text:'지지 회복 후 진입'}]}});
      if (url.pathname === '/api/trials') return route.fulfill({json: {available:true,produced:true,trial_count:2}});
      throw new Error('Unexpected fixture request '+req.method()+' '+url.pathname);
    });
    await page.goto('http://fixture.test/');
    await page.addScriptTag({content:fs.readFileSync(path.join(root, 'scripts/ops/desk/research.js'), 'utf8')});
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-start-date').inputValue(), '2026-06-01');
    assert.equal(await page.locator('#bt-end-date').getAttribute('max'), '2026-06-05');
    assert.match(await page.locator('#bt-date-help').innerText(), /UTC.*23:59:59.999/);
    assert.deepEqual(calls, ['/api/replay/setup']);
    assert.equal(runs.length, 0);

    await page.selectOption('#bt-strategy', 'B');
    await page.selectOption('#bt-bundle', 'bundle.json');
    assert.equal(await page.locator('#bt-strategy').isDisabled(), true);
    await page.fill('#bt-start-date', '2026-06-02');
    await page.fill('#bt-end-date', '2026-06-04');
    await page.locator('#bt-start-date').focus();
    await page.evaluate(()=>{window.savedDateInput=$('bt-start-date');return loadBacktest();});
    assert.equal(await page.evaluate(()=>window.savedDateInput===$('bt-start-date')),true);
    assert.equal(await page.evaluate(()=>document.activeElement.id),'bt-start-date');
    setup.bundles.push({file:'new.json',bundle_id:'새 번들',strategy_id:'A',steps:0,valid:true});
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-06-02');
    assert.equal(await page.locator('#bt-end-date').inputValue(),'2026-06-04');
    assert.equal(await page.locator('#bt-strategy').inputValue(),'B');
    assert.equal(await page.locator('#bt-bundle').inputValue(),'bundle.json');
    assert.equal(await page.evaluate(()=>document.activeElement.id),'bt-start-date');

    await page.selectOption('#bt-dataset','two');
    assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-07-01');
    assert.equal(await page.locator('#bt-end-date').getAttribute('max'),'2026-07-10');
    await page.selectOption('#bt-dataset','one');
    assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-06-02');
    await page.fill('#bt-end-date','2026-06-01');
    assert.equal(await page.locator('#bt-run-button').isDisabled(),true);
    await page.evaluate(()=>btRun());
    await page.fill('#bt-end-date','');
    await page.evaluate(()=>btRun());
    assert.equal(runs.length,0);
    await page.fill('#bt-end-date','2026-06-04');
    await page.evaluate(()=>btRun());
    assert.deepEqual(runs[0],{dataset:'one',strategy:'',bundle:'bundle.json',start_date:'2026-06-02',end_date:'2026-06-04'});
    await page.selectOption('#bt-bundle','');
    await page.evaluate(()=>btRun());
    assert.equal(runs[1].strategy,'B');

    setupError=true;
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-06-02');
    assert.match(await page.locator('#btest-meta').innerText(),/조회 실패/);
    setupError=false;
    setup.run={status:'running',progress_pct:10,total_ticks:100};
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-run-button').isDisabled(),true);
    const offpageBefore=calls.length;
    await page.evaluate(async()=>{curPage='home';await window.pollTick();await loadBacktest();await btLoadEntries();await loadTrials();});
    assert.equal(calls.length,offpageBefore);
    assert.equal(await page.evaluate(()=>btPollTimer),null);
    // An in-flight setup response cannot revive polling after leaving the page.
    setupDelay=true;
    await page.evaluate(()=>{curPage='backtest';window.slowLoad=loadBacktest();});
    await page.waitForFunction(()=>true);
    while (!releaseSetup) await new Promise(resolve=>setTimeout(resolve,10));
    await page.evaluate(()=>{curPage='home';});
    setupDelay=false; releaseSetup();
    await page.evaluate(()=>window.slowLoad);
    assert.equal(await page.evaluate(()=>btPollTimer),null);

    setup.run={status:'idle'};
    await page.evaluate(()=>{curPage='backtest';return chooseDeskView('backtest','compare');});
    assert.ok(calls.includes('/api/replay/entries') && calls.includes('/api/trials'));
    assert.equal(calls.includes('/api/bundle_drafts'),false);
    await page.selectOption('#bt-cmp-a','first');
    await page.selectOption('#bt-cmp-b','second');
    await page.evaluate(()=>btCompare());
    assert.match(await page.locator('#bt-cmp-body').innerText(),/선택 구간이 다릅니다/);
    entries.unshift({id:'third',label:'셋째 성적',source_kr:'런'});
    await page.selectOption('#bt-var-strategy','A');
    await page.waitForSelector('input[data-dial="threshold"]');
    await page.fill('input[data-dial="threshold"]','7');
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-cmp-a').inputValue(),'first');
    assert.equal(await page.locator('#bt-cmp-b').inputValue(),'second');
    assert.match(await page.locator('#bt-cmp-body').innerText(),/선택 구간이 다릅니다/);
    assert.equal(await page.locator('input[data-dial="threshold"]').inputValue(),'7');
    setup.strategies.push({id:'C',name:'추가 전략',style:'day'});
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-var-strategy').inputValue(),'A');
    assert.equal(await page.locator('input[data-dial="threshold"]').inputValue(),'7');
    entriesError=true;
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-cmp-a').inputValue(),'first');
    assert.equal(await page.locator('#bt-cmp-b').inputValue(),'second');
    assert.match(await page.locator('#bt-entries-note').innerText(),/조회 실패/);
    entriesError=false;
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#bt-cmp-a').inputValue(),'first');
    assert.match(await page.locator('#bt-cmp-body').innerText(),/선택 구간이 다릅니다/);
    await page.evaluate(()=>chooseDeskView('backtest','drafts'));
    await page.fill('#nl-strategy','새 전략 초안 작성 중');
    await page.selectOption('#bt-strat','B');
    await page.evaluate(()=>loadBacktest());
    assert.equal(await page.locator('#nl-strategy').inputValue(),'새 전략 초안 작성 중');
    assert.equal(await page.locator('#bt-strat').inputValue(),'B');
    await page.evaluate(()=>chooseDeskView('backtest','run'));
    assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-06-02');
    assert.equal(await page.locator('#bt-end-date').inputValue(),'2026-06-04');
    assert.deepEqual(errors,[]);
    // The current lead-owned shell/router must invoke the same module and IDs.
    const shellPage = await browser.newPage({viewport:{width:1440,height:1000}});
    const shellErrors=[];
    shellPage.on('pageerror', error=>shellErrors.push(String(error)));
    await shellPage.route('**/*', async route=>{
      const req=route.request(), url=new URL(req.url());
      if(url.origin!=='http://fixture.test') return route.abort();
      assert.equal(req.method(),'GET','shell integration must never start a real replay');
      if(url.pathname==='/') return route.fulfill({contentType:'text/html',body:fs.readFileSync(path.join(root,'scripts/ops/desk/shell.html'),'utf8')});
      if(/^\/desk\/[a-z]+\.js$/.test(url.pathname)) return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(path.join(root,'scripts/ops',url.pathname.slice(1)),'utf8')});
      if(url.pathname==='/api/replay/setup') return route.fulfill({json:setup});
      if(url.pathname==='/api/replay/entries') return route.fulfill({json:{available:true,entries}});
      if(url.pathname==='/api/bundle_drafts') return route.fulfill({json:{drafts:[]}});
      if(url.pathname==='/api/trials') return route.fulfill({json:{available:true,produced:false}});
      return route.fulfill({json:{available:false,data_ok:false,reason:'fixture-only unavailable'}});
    });
    await shellPage.goto('http://fixture.test/#backtest:run');
    await shellPage.waitForSelector('#bt-start-date');
    await shellPage.fill('#bt-start-date','2026-06-02');
    await shellPage.click('#nav-backtest-compare');
    await shellPage.waitForSelector('#bt-cmp-a');
    assert.equal(await shellPage.locator('#bt-start-date').isVisible(),false);
    await shellPage.click('#nav-backtest-drafts');
    await shellPage.waitForSelector('#nl-strategy');
    await shellPage.fill('#nl-strategy','라우터 이동 후에도 보존');
    await shellPage.click('#nav-backtest-run');
    await shellPage.waitForSelector('#bt-start-date');
    assert.equal(await shellPage.locator('#bt-start-date').inputValue(),'2026-06-02');
    assert.deepEqual(shellErrors,[]);
    console.log('PASS: date constraints, UTC copy, interval POST, strategy/bundle precedence, poll/focus preservation, dataset memory, comparison and drafts, offpage and stale-response guards. All API calls fixture-only.');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
