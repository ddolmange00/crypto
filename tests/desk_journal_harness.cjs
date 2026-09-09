/* Real browser contract. Requires an existing playwright installation via NODE_PATH.
   Every request is fulfilled in memory; no bot, real stores, or external network. */
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname,'..');
const out = process.env.DESK_JOURNAL_QA_DIR;
const origin = 'http://127.0.0.1:9103';
const at = '2026-09-09T16:00:00+00:00';
const position = (id, state='closed') => ({position_id:id,symbol:'SOLUSDT',side:'long',state,
  opened_at:at,closed_at:state==='closed'?at:null,entry_reason:'지지 구간 종가 회복',
  exit_reason:'protective_stop',exit_reason_label:'보호 스톱 도달',realized_net_pnl:-2.5});
const detail = id => ({schema_version:1,available:true,as_of:at,position:position(id),
  original_entry:{status:'complete',clock_quality:'sealed',thesis:{claim:'지지 구간 종가 회복',
    eligibility_conditions:['15분 종가 확인'],disqualifiers:['구조 저점 이탈']},
    entry_band:{low:102.7,high:102.8},invalidation:{boundary:102.45,observation_rule:'종가 이탈'},
    risk:{armed_stop:102.4},targets:[{band:{low:103.5,high:103.6},exit_frac:1}],
    trigger:{observed_at:at,facts:{trigger_event:'지지 회복',trigger_timeframe:'15분',trigger_confirmation:'종가'}}},
  current_geometry:{stop_loss:102.6,take_profit_1:103.5},
  events:[{event_id:'e',kind:'entry',at,price:102.8,quantity:2},
    ...[1,2,3].map(n=>({event_id:'m'+n,kind:'manage',at,action:'hold',action_label:'보유 유지',
      situation:'healthy_pullback',situation_label:'건강한 눌림',reason:'hold',context_status:'complete',context:{id:n}})),
    {event_id:'x',kind:'exit',at,reason:'protective_stop',reason_label:'보호 스톱 도달',price:102.68,quantity:2}],
  retrospective:{available:false,reason:'사후 복기 대기'},missing:[],sources:[]});

(async()=>{
  if(out) fs.mkdirSync(out,{recursive:true});
  const browser = await chromium.launch({headless:true,channel:'chrome'});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
    const errors=[], blocked=[], matrix=[], focusFailures=[];
    let mode='normal', slow=false, seenSlow;
    let slowReached=new Promise(resolve=>seenSlow=resolve);
    page.on('pageerror',error=>errors.push(String(error)));
    await page.route('**/*', async route=>{
      const req=route.request(), u=new URL(req.url());
      if(u.origin!==origin || req.method()!=='GET') {blocked.push(req.method()+' '+u.origin);return route.abort();}
      if(u.pathname==='/') return route.fulfill({contentType:'text/html; charset=utf-8',body:fs.readFileSync(path.join(root,'scripts/ops/desk/shell.html'))});
      if(/^\/desk\/[a-z]+\.js$/.test(u.pathname)) return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(path.join(root,'scripts/ops',u.pathname.slice(1)))});
      if(u.pathname==='/api/trade/journal') {
        const id=u.searchParams.get('position_id');
        if(slow && id==='first') {seenSlow();await new Promise(resolve=>setTimeout(resolve,250));}
        if(mode==='error') return route.fulfill({json:{available:false,reason:'임시 원장 조회 실패'}});
        const payload=detail(id);
        if(mode==='missing') {payload.original_entry={status:'missing'};payload.position.entry_reason=null;payload.events=[];}
        if(mode==='hostile') payload.original_entry.thesis.claim='<img src=x onerror="window.injected=true">'+ '장문'.repeat(300);
        if(mode==='bulk') payload.events=[payload.events[0], ...Array.from({length:20},(_,i)=>({event_id:'decision-'+i,kind:'manage',at,action:'hold',reason:'판단 '+i})),payload.events.at(-1)];
        return route.fulfill({json:payload});
      }
      if(u.pathname==='/api/status') return route.fulfill({json:{data_ok:true,bot_alive:true,kill_active:false,open_positions:0,universe:['SOLUSDT']}});
      if(u.pathname==='/api/trade') return route.fulfill({json:{available:true,kill:{kill_entries:false},open_positions:[],
        processes:{bot:{verdict:'정상'}},trade_journal:{available:true,closed_positions:mode==='bulk'
          ? Array.from({length:25},(_,i)=>position('scenario-'+String(i).padStart(12,'0')+':leg1:SOLUSDT:long'))
          : [position('first'),position('second')],closed_limit:50}}});
      return route.fulfill({json:{available:false,reason:'QA 미측정 응답'}});
    });
    await page.goto(origin+'/#ops');
    await page.waitForSelector('#app.on');
    await page.waitForSelector('#trade-evidence-heading');
    assert.match(await page.locator('#trade-evidence').innerText(),/first/);
    assert.match(await page.locator('#trade-evidence').innerText(),/보유 판단 3회/);
    assert.equal(await page.locator('#trade-evidence').getByText('사후 복기 대기',{exact:true}).count(),0);
    await page.getByRole('tab',{name:'사후 복기',exact:true}).click();
    assert.match(await page.locator('#trade-evidence-content').innerText(),/사후 복기 대기/);
    await page.getByRole('tab',{name:'사후 복기',exact:true}).press('ArrowLeft');
    assert.equal(await page.getByRole('tab',{name:'당시 결정',exact:true}).getAttribute('aria-selected'),'true');
    await page.evaluate(()=>loadTradeEvidence());
    if(await page.evaluate(()=>document.activeElement.id)!=='trade-tab-decision') focusFailures.push('poll lost active tab');
    // An older response must never repaint a subsequently selected trade.
    slow=true;
    await page.evaluate(()=>{selectTrade('first');});
    await slowReached;
    await page.locator('button[data-position-id="second"]').click();
    await page.waitForFunction(()=>document.querySelector('.evidence-source')?.textContent.includes('second'));
    await page.waitForTimeout(350);
    assert.match(await page.locator('.evidence-source').innerText(),/second/);
    slow=false;
    await page.evaluate(()=>loadTrade());
    await page.waitForFunction(()=>document.querySelector('.evidence-source')?.textContent.includes('second'));
    assert.equal(await page.locator('button[data-position-id="second"]').getAttribute('aria-pressed'),'true');
    mode='error'; await page.evaluate(()=>loadTradeEvidence());
    assert.match(await page.locator('#trade-evidence').innerText(),/임시 원장 조회 실패/);
    assert.equal(await page.locator('#trade-evidence-heading').count(),0);
    mode='missing'; await page.locator('[data-trade-retry]').click();
    await page.waitForSelector('#trade-evidence-heading');
    assert.match(await page.locator('#trade-evidence').innerText(),/원래 진입 논지가 남아 있지 않습니다/);
    mode='hostile'; await page.evaluate(()=>loadTradeEvidence());
    assert.equal(await page.evaluate(()=>window.injected),undefined);
    assert.equal(await page.locator('#trade-evidence img').count(),0);
    mode='normal'; await page.evaluate(()=>loadTradeEvidence());
    await page.setViewportSize({width:375,height:1000});
    slow=true; slowReached=new Promise(resolve=>seenSlow=resolve);
    await page.evaluate(()=>{selectTrade('first');});
    await slowReached;
    await page.locator('[data-trade-back]').click();
    await page.waitForTimeout(350);
    if(await page.evaluate(()=>document.activeElement.dataset.positionId)!=='first') focusFailures.push('late response stole list focus');
    slow=false;
    mode='bulk'; await page.setViewportSize({width:1440,height:1000});
    await page.evaluate(()=>loadTrade());
    assert.equal(await page.locator('#trade-journal-list button[data-position-id]').count(),10);
    const labels=await page.locator('#trade-journal-list button[data-position-id]').allTextContents();
    assert.notEqual(labels[0],labels[1]);
    await page.locator('[data-trade-more]').click();
    await page.waitForFunction(()=>document.querySelectorAll('#trade-journal-list button[data-position-id]').length===20);
    const older=page.locator('details[data-fold$=":older-events"]');
    assert.equal(await older.getAttribute('open'),null);
    await older.locator(':scope > summary').click();
    assert.match(await older.innerText(),/진입 체결/);
    mode='normal'; await page.reload();await page.waitForSelector('#trade-evidence-heading');
    for(const width of [320,375,720,1440,1920]) {
      await page.setViewportSize({width,height:1000});
      if(width<=760) {
        await page.evaluate(()=>document.body.classList.remove('trade-detail-open'));
        await page.locator('button[data-position-id="first"]').click();
        await page.waitForSelector('#trade-evidence-heading');
        assert.equal(await page.locator('.decision-list').isVisible(),false);
        await page.locator('[data-trade-back]').click();
        assert.equal(await page.locator('.decision-list').isVisible(),true);
        await page.locator('button[data-position-id="first"]').click();
      }
      for(const screen of ['ops','opportunity','portfolio','research','learning']) {
        await page.evaluate(s=>go(s),screen);
        await page.waitForTimeout(100);
        await page.locator('#pg-'+screen).evaluate(e=>e.scrollTop=0);
        const size=await page.locator('#pg-'+screen).evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth}));
        assert.ok(size.scroll<=size.width+1,`${screen} ${width}: ${JSON.stringify(size)}`);
        matrix.push({screen,viewport:width,...size});
        if(out) await page.screenshot({path:path.join(out,screen+'-'+width+'.png')});
      }
      await page.evaluate(()=>go('ops'));
    }
    assert.deepEqual(errors,[]);
    assert.deepEqual(focusFailures,[]);
    assert.deepEqual(blocked,[]);
    if(out) fs.writeFileSync(path.join(out,'journal-browser.json'),JSON.stringify({matrix,errors,blocked},null,2));
    console.log(JSON.stringify({checks:'selection, race, polling, tabs, missing, failure, escaping, mobile, 25 viewports',matrix,errors,blocked}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
