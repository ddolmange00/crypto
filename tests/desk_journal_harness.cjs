/* Fixture-only browser contract. All requests are intercepted; no operating runtime.
   Use the already installed Playwright via NODE_PATH. Optional screenshots: DESK_JOURNAL_QA_DIR. */
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname,'..');
const out = process.env.DESK_JOURNAL_QA_DIR;
const origin = 'http://127.0.0.1:9103';
const at = '2026-09-09T16:00:00+00:00', newer = '2026-09-09T17:00:00+00:00';
const position = (id, state='closed') => ({position_id:id,symbol:'SOLUSDT',side:'long',state,
  opened_at:at,closed_at:state==='closed'?at:null,entry_reason:'지지 구간 종가 회복',
  exit_reason:'protective_stop',exit_reason_label:'보호 스톱 도달',realized_net_pnl:-2.5});
const records = ['first','second',...Array.from({length:23},(_,i)=>'scenario-'+String(i).padStart(12,'0')+':leg1:SOLUSDT:long')].map(id=>position(id));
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
const daily=Array.from({length:14},(_,i)=>({date:'2026-09-'+String(i+1).padStart(2,'0'),pnl:i%2?-2:3,cumulative:i}));
const series={available:true,daily,mtm_curve:[],growth_curve:[],underwater:[],growth_benchmark:[],kpi:{}};

(async()=>{
  if(out) fs.mkdirSync(out,{recursive:true});
  const browser = await chromium.launch({headless:true,channel:'chrome'});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
    const errors=[], blocked=[], matrix=[], requests=[];
    let mode='normal', pageMode='normal', incoming=false, tradeError=false, revision=0, slowMatch=null;
    function delayNext(kind,key) {
      let entered,release;
      const reached=new Promise(resolve=>entered=resolve), gate=new Promise(resolve=>release=resolve);
      slowMatch={kind,key,entered,gate};
      return {reached,release};
    }
    page.on('pageerror',error=>errors.push(String(error)));
    await page.route('**/*', async route=>{
      const req=route.request(), u=new URL(req.url());
      if(u.origin!==origin || req.method()!=='GET') {
        // Known pinned chart CDN is deliberately unavailable: exercise the real canvas fallback.
        if(u.href==='https://unpkg.com/lightweight-charts@5.2.1/dist/lightweight-charts.standalone.production.js') return route.abort();
        blocked.push(req.method()+' '+u.href); return route.abort();
      }
      requests.push(u.pathname+u.search);
      if(u.pathname==='/') return route.fulfill({contentType:'text/html; charset=utf-8',body:fs.readFileSync(path.join(root,'scripts/ops/desk/shell.html'))});
      if(/^\/desk\/[a-z]+\.js$/.test(u.pathname)) return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(path.join(root,'scripts/ops',u.pathname.slice(1)))});
      if(u.pathname==='/api/trade/journal') {
        const id=u.searchParams.get('position_id'), number=Number(u.searchParams.get('page')||0);
        let payload;
        if(id) {
          payload=detail(id);
          payload.as_of=revision?newer:at;
          if(mode==='error') payload={available:false,reason:'임시 원장 조회 실패'};
          if(mode==='missing') {payload.original_entry={status:'missing'};payload.position.entry_reason=null;payload.events=[];}
          if(mode==='hostile') payload.original_entry.thesis.claim='<img src=x onerror="window.injected=true">'+'장문'.repeat(300);
          if(mode==='bulk') payload.events=[payload.events[0],...Array.from({length:400},(_,i)=>({event_id:'decision-'+i,kind:'manage',at,action:'hold',reason:'판단 '+i,context:{index:i,note:'상세 입력'}})),payload.events.at(-1)];
        } else {
          assert.equal(u.searchParams.get('page_size'),'10');
          if(number>0) assert.ok(u.searchParams.get('as_of'),'page>0 requires stable snapshot');
          const snapshot=u.searchParams.get('as_of') || (incoming?newer:at);
          const all=incoming&&Date.parse(snapshot)===Date.parse(newer)?[position('new-arrival'),...records]:records;
          payload={available:true,closed_positions:all.slice(number*10,number*10+10),page:number,page_size:10,as_of:snapshot,
            has_previous:number>0,has_next:(number+1)*10<all.length,scan_complete:true,page_complete:true,total_closed:all.length};
          if(pageMode==='incomplete') Object.assign(payload,{has_next:null,scan_complete:false,page_complete:false,total_closed:null,truncated:true});
          if(pageMode==='error') payload={available:false,reason:'목록 응답 실패'};
          if(pageMode==='mismatch') payload.as_of=newer;
          if(pageMode==='empty') Object.assign(payload,{closed_positions:[],has_next:false,total_closed:0});
        }
        const match=slowMatch;
        if(match && match.kind===(id?'detail':'page') && match.key===(id||number)) {slowMatch=null;match.entered();await match.gate;}
        return route.fulfill({json:payload});
      }
      if(u.pathname==='/api/status') return route.fulfill({json:{data_ok:true,bot_alive:true,kill_active:false,open_positions:0,universe:['SOLUSDT']}});
      if(u.pathname==='/api/trade') return route.fulfill({json:{available:!tradeError,positions_available:!tradeError,kill:{kill_entries:false},open_positions:[],processes:{bot:{verdict:'정상'}}}});
      if(u.pathname==='/api/overview') return route.fulfill({json:{available:true,account:{},summary:{},recent_exits:[],costs:{reason:'비용 미측정'}}});
      if(u.pathname==='/api/perf_series') return route.fulfill({json:series});
      return route.fulfill({json:{available:false,reason:'QA 미측정 응답'}});
    });
    await page.goto(origin+'/#trading:history');
    await page.waitForSelector('#trade-evidence-heading');
    await page.evaluate(()=>clearPageTimers());
    const rowIds=()=>page.locator('#trade-journal-list button[data-position-id]').evaluateAll(buttons=>buttons.map(b=>b.dataset.positionId));
    assert.deepEqual(await rowIds(),records.slice(0,10).map(p=>p.position_id));
    tradeError=true; await page.evaluate(()=>loadTrade());
    assert.match(await page.locator('#trade-left').innerText(),/데이터 조회에 실패/);
    tradeError=false; await page.evaluate(()=>loadTrade());
    assert.match(await page.locator('#trade-left').innerText(),/보유 포지션/);
    assert.equal(await page.locator('[data-trade-more]').count(),0);
    assert.ok(!requests.some(r=>r.startsWith('/api/perf_series')),'history must not load performance charts');
    assert.match(await page.locator('#trade-evidence').innerText(),/first/);
    assert.equal(await page.locator('.evidence-tabs [tabindex="0"]').count(),1);
    await page.getByRole('tab',{name:'판단·체결',exact:true}).click();
    assert.match(await page.locator('#trade-evidence').innerText(),/보유 판단 3회/);
    await page.getByRole('tab',{name:'사후 복기',exact:true}).click();
    assert.match(await page.locator('#trade-evidence-content').innerText(),/사후 복기 대기/);
    await page.getByRole('tab',{name:'사후 복기',exact:true}).press('Home');
    assert.equal(await page.getByRole('tab',{name:'당시 결정',exact:true}).getAttribute('aria-selected'),'true');
    revision++;
    await page.evaluate(()=>loadTradeEvidence());
    assert.equal(await page.evaluate(()=>document.activeElement.id),'trade-tab-decision');

    // A new closed row cannot shift either the current page or subsequent arrows.
    incoming=true;
    await page.locator('[data-journal-page="next"]').focus();
    await page.evaluate(()=>loadTradePage());
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.journalPage),'next');
    assert.deepEqual(await rowIds(),records.slice(0,10).map(p=>p.position_id));
    await page.locator('[data-journal-page="next"]').click();
    await page.waitForFunction(()=>document.querySelector('.journal-pagination')?.textContent.includes('2페이지')&&!document.querySelector('.journal-pagination')?.textContent.includes('읽는 중'));
    assert.deepEqual(await rowIds(),records.slice(10,20).map(p=>p.position_id));
    await page.locator('[data-journal-page="next"]').click();
    await page.waitForFunction(()=>document.querySelectorAll('#trade-journal-list button[data-position-id]').length===5);
    assert.deepEqual(await rowIds(),records.slice(20).map(p=>p.position_id));
    assert.equal(await page.locator('[data-journal-page="next"]').isDisabled(),true);
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.journalPage),'previous');
    await page.locator('[data-journal-page="previous"]').click();
    await page.waitForFunction(()=>document.querySelectorAll('#trade-journal-list button[data-position-id]').length===10);
    assert.deepEqual(await rowIds(),records.slice(10,20).map(p=>p.position_id));
    assert.ok(requests.filter(r=>r.startsWith('/api/trade/journal?page=')&&new URL(origin+r).searchParams.has('as_of')).every(r=>Date.parse(new URL(origin+r).searchParams.get('as_of'))===Date.parse(at)));

    // A slow page response must never overwrite a newer page, including its snapshot.
    const pageDelay=delayNext('page',0);
    await page.evaluate(()=>{loadTradePage({page:0,user:true});}); await pageDelay.reached;
    await page.evaluate(()=>loadTradePage({page:2,user:true}));
    pageDelay.release(); await page.waitForTimeout(80);
    assert.deepEqual(await rowIds(),records.slice(20).map(p=>p.position_id));
    assert.match(await page.locator('.journal-pagination').innerText(),/3페이지/);
    pageMode='incomplete'; await page.evaluate(()=>loadTradePage());
    assert.match(await page.locator('#trade-journal-list').innerText(),/마지막 페이지 여부 미확인/);
    assert.doesNotMatch(await page.locator('#trade-journal-list').innerText(),/전체 25건/);
    assert.equal(await page.locator('[data-journal-page="next"]').isDisabled(),true);
    assert.equal(await page.locator('[data-journal-retry]').count(),1);
    pageMode='normal'; await page.locator('[data-journal-retry]').click();
    await page.waitForFunction(()=>!document.querySelector('[data-journal-retry]'));
    pageMode='mismatch'; await page.evaluate(()=>loadTradePage());
    assert.match(await page.locator('#trade-journal-list').innerText(),/시점·범위/);
    pageMode='error'; await page.evaluate(()=>loadTradePage());
    assert.match(await page.locator('#trade-journal-list').innerText(),/목록 응답 실패/);
    assert.deepEqual(await rowIds(),records.slice(20).map(p=>p.position_id));
    pageMode='normal'; await page.locator('[data-journal-refresh]').click();
    await page.waitForFunction(()=>document.querySelector('#trade-journal-list [data-position-id]')?.dataset.positionId==='new-arrival');
    assert.equal(new URL(origin+requests.filter(r=>r.startsWith('/api/trade/journal?page=')).at(-1)).searchParams.has('as_of'),false);
    await page.evaluate(()=>loadTradePage());
    assert.equal(new URL(origin+requests.filter(r=>r.startsWith('/api/trade/journal?page=')).at(-1)).searchParams.get('as_of'),newer);
    await page.locator('button[data-position-id="first"]').focus();
    await page.locator('#trade-journal-list .xscroll').evaluate(el=>{el.scrollTop=180;el.scrollLeft=70;});
    const listScroll=await page.locator('#trade-journal-list .xscroll').evaluate(el=>({top:el.scrollTop,left:el.scrollLeft}));
    await page.evaluate(()=>loadOps());
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.positionId),'first');
    assert.deepEqual(await page.locator('#trade-journal-list .xscroll').evaluate(el=>({top:el.scrollTop,left:el.scrollLeft})),listScroll);

    const detailDelay=delayNext('detail','first');
    await page.evaluate(()=>{selectTrade('first');}); await detailDelay.reached;
    await page.locator('button[data-position-id="second"]').click();
    await page.waitForFunction(()=>document.querySelector('.evidence-source')?.textContent.includes('second'));
    detailDelay.release(); await page.waitForTimeout(80);
    assert.match(await page.locator('.evidence-source').innerText(),/second/);
    mode='error'; await page.evaluate(()=>loadTradeEvidence());
    assert.match(await page.locator('#trade-evidence').innerText(),/임시 원장 조회 실패/);
    assert.equal(await page.locator('#trade-evidence-heading').count(),0);
    mode='missing'; await page.locator('[data-trade-retry]').click();
    await page.waitForSelector('#trade-evidence-heading');
    assert.match(await page.locator('#trade-evidence').innerText(),/원래 진입 논지가 남아 있지 않습니다/);
    mode='hostile'; await page.evaluate(()=>loadTradeEvidence());
    assert.equal(await page.evaluate(()=>window.injected),undefined);
    assert.equal(await page.locator('#trade-evidence img').count(),0);

    // All 402 records remain inspectable inside a bounded, independently scrollable body.
    mode='bulk'; await page.evaluate(()=>loadTradeEvidence());
    await page.getByRole('tab',{name:'판단·체결',exact:true}).click();
    const older=page.locator('details[data-fold$=":older-events"]');
    assert.equal(await older.getAttribute('open'),null);
    const before=await page.locator('#trade-evidence').boundingBox();
    await older.locator(':scope > summary').click();
    assert.equal(await page.locator('.evidence-event').count(),402);
    assert.match(await older.innerText(),/진입 체결/);
    const after=await page.locator('#trade-evidence').boundingBox();
    assert.ok(Math.abs(before.height-after.height)<2,'fold must not expand outer evidence panel');
    const scroll=await page.locator('.evidence-scroll').evaluate(el=>({height:el.clientHeight,full:el.scrollHeight,overflow:getComputedStyle(el).overflowY}));
    assert.ok(scroll.height>0&&scroll.full>scroll.height+500&&['auto','scroll'].includes(scroll.overflow),JSON.stringify(scroll));
    const raw=page.locator('details[data-fold="second:event-decision-30"]');
    await raw.locator(':scope > summary').click();
    await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop=1800);
    await raw.locator(':scope > summary').focus();
    await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop=1800);
    const scrollBefore=await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop);
    revision++;
    await page.evaluate(()=>loadTradeEvidence());
    assert.equal(await older.evaluate(el=>el.open),true);
    assert.equal(await raw.evaluate(el=>el.open),true);
    assert.equal(await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop),scrollBefore);
    assert.equal(await page.evaluate(()=>document.activeElement.closest('details')?.dataset.fold),'second:event-decision-30');
    await page.getByRole('tab',{name:'당시 결정',exact:true}).click();
    await page.getByRole('tab',{name:'판단·체결',exact:true}).click();
    assert.equal(await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop),scrollBefore);
    await page.evaluate(()=>selectTrade('first'));
    assert.equal(await page.getByRole('tab',{name:'당시 결정',exact:true}).getAttribute('aria-selected'),'true');
    assert.equal(await page.locator('.evidence-scroll').evaluate(el=>el.scrollTop),0);
    await page.evaluate(()=>selectTrade('second'));
    await page.getByRole('tab',{name:'판단·체결',exact:true}).click();
    assert.equal(await older.evaluate(el=>el.open),false,'selection change clears previous record folds');

    // Mobile back while a response is pending must return focus to the list.
    mode='normal'; await page.setViewportSize({width:375,height:1000});
    const mobileDelay=delayNext('detail','first');
    await page.evaluate(()=>{selectTrade('first');});await mobileDelay.reached;
    await page.locator('[data-trade-back]').click();
    mobileDelay.release();await page.waitForTimeout(80);
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.positionId),'first');
    assert.equal(await page.locator('.decision-list').isVisible(),true);

    for(const width of [320,375,720,1440,1920]) {
      await page.setViewportSize({width,height:1000});
      await page.evaluate(()=>chooseDeskView('trading','performance'));
      await page.waitForSelector('#perf-charts > .chart-card');
      await page.evaluate(()=>clearPageTimers());
      assert.equal(await page.locator('#perf-charts > .chart-card').count(),4);
      const cards=await page.locator('#perf-charts > .chart-card').evaluateAll(els=>els.map(el=>{const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};}));
      assert.ok(Math.max(...cards.map(c=>c.height))-Math.min(...cards.map(c=>c.height))<2,JSON.stringify(cards));
      for(let i=0;i<cards.length;i++) for(let j=i+1;j<cards.length;j++) if(Math.abs(cards[i].y-cards[j].y)<2) assert.ok(Math.abs(cards[i].height-cards[j].height)<2);
      // Faithful DOM shape checks CSS isolation from the library's internal layout table.
      const internal=await page.locator('#ch-daily-lwc').evaluate(host=>{
        const el=document.createElement('div');el.className='tv-lightweight-charts';el.innerHTML='<table><tbody><tr><td>axis</td></tr></tbody></table>';host.append(el);
        const table=el.querySelector('table'), td=el.querySelector('td'), css=getComputedStyle(table), cell=getComputedStyle(td);
        const result={display:css.display,overflow:css.overflowX,padding:cell.paddingTop};el.remove();return result;
      });
      assert.equal(internal.display,'table');assert.ok(parseFloat(internal.padding)<=1,JSON.stringify(internal));assert.notEqual(internal.overflow,'auto');
      const size=await page.locator('#pg-trading').evaluate(el=>({width:el.clientWidth,scroll:el.scrollWidth}));
      if(size.scroll>size.width+1) console.error('Overflow:',await page.locator('#pg-trading').evaluate(el=>[...el.querySelectorAll('*')].filter(x=>x.getBoundingClientRect().width&&x.getBoundingClientRect().right>el.getBoundingClientRect().right+1).slice(0,18).map(x=>({tag:x.tagName,id:x.id,cls:x.className,text:x.textContent.slice(0,160),parent:x.parentElement.outerHTML.slice(0,450),right:x.getBoundingClientRect().right,width:x.getBoundingClientRect().width,display:getComputedStyle(x).display,overflow:getComputedStyle(x).overflowX}))));
      assert.ok(size.scroll<=size.width+1,`${width}: ${JSON.stringify(size)}`);
      matrix.push({viewport:width,cards,...size});
      if(out) await page.screenshot({path:path.join(out,'performance-'+width+'.png')});
      const link=page.locator('[data-journal-open]').first();
      const id=await link.getAttribute('data-journal-open');
      await link.click();
      await page.waitForFunction(id=>document.querySelector('.evidence-source')?.textContent.includes(id),id);
      assert.equal(await page.locator('#trade-history').isVisible(),true);
      if(width<=760) {
        assert.equal(await page.locator('.decision-list').isVisible(),false);
        await page.locator('[data-trade-back]').click();
        assert.equal(await page.locator('.decision-list').isVisible(),true);
      }
    }
    await page.evaluate(()=>clearPageTimers());
    pageMode='empty';await page.evaluate(()=>{resetTradeEvidence(null);return loadTradePage({refresh:true,user:true});});
    assert.match(await page.locator('#trade-journal-list').innerText(),/종결 거래가 없습니다/);
    assert.equal(await page.locator('[data-journal-page="next"]').isDisabled(),true);
    assert.equal(await page.locator('#trade-evidence-heading').count(),0);
    assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);
    if(out) fs.writeFileSync(path.join(out,'journal-browser.json'),JSON.stringify({matrix,errors,blocked},null,2));
    console.log(JSON.stringify({checks:'25 records/3 pages, stable snapshots, no append, page/detail races, incomplete/error/empty, tabs, 402 events, folds/scroll/focus, mobile, 4 aligned chart cards, CSS table isolation, real record links',matrix,errors,blocked}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
