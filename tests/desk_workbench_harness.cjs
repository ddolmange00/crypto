/* Task navigation and source-backed panels, with every response isolated in memory. */
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),origin='http://127.0.0.1:9103';
const out=process.env.DESK_WORKBENCH_QA_DIR;
const at='2026-09-09T16:00:00+00:00';
const fixtures={
 '/api/status':{bot_alive:true,autotrade_enabled:true,kill_active:false,universe:['BTCUSDT','ETHUSDT'],open_positions:1,today:{fills:1}},
 '/api/trade':{available:true,positions_available:true,performance:{seed:10000,today_realized:0},open_positions:[],today:{fills:0,gate_decisions:4,manage_decisions:0},kill:{available:true,kill_entries:0},market_view:{available:true,bias_kr:'중립 · 방향 확인',symbols:[]},gate:{recent:[],top_reasons:[]},scenario_queue:{rows:[]}},
 '/api/overview':{available:true,account:{balance:10000,return_pct:0,today_realized:0},summary:{},costs:{},recent_exits:[],regret_items:[]},
 '/api/markets':{as_of:at,crypto:[{symbol:'BTC',last:60000,change_pct:0,volume_quote:100000000}],calendar:[{label:'금리 발표',d_days:.2,at_utc:at,time_axis:{kst_display:'09-10 01:00 KST',et_display:'09-09 12:00',et_zone:'EDT',dst_label:'서머타임'}}],us_indices:[],calendar_guide:{},news:[]},
 '/api/briefing':{available:true,kst_day:'2026-09-10',desk_view:{market:['달러 움직임 확인'],crypto:['범위 안에서 거래 중'],btc:['상단 저항 돌파 확인']},ai:{thesis:'범위 유지, 확인 후 방향 판단',stale:false,evidence_as_of:at,generated_at:at,model:'fixture',crypto_state:'예시 시장 상태'},sections:[],recent_days:[]},
 '/api/observe':{available:true,symbol:'BTCUSDT',name:'BTC',description:'가격과 구조',candles:[],markers:[],observed:{},live:{},live_structure:{levels:{}},live_bar_flow:[],direction:{},direction_panel:{},momentum:{},momentum_meta:{},plan:{},data_catalog:{fixture:{value:1}}},
 '/api/roster':{available:true,rows:[],count:0},'/api/graduation':{available:true,proposals:[]},
 '/api/insights':{available:true,insights:[{severity:'주의',title:'비용 부담 검토',evidence:'수수료가 위험 단위에 비해 큼',action:'스톱 폭과 비용을 함께 검증',dials:['fee_rate']}],strategies:[],dial_overrides:{},dial_note:'예시'},
 '/api/rejected':{available:true,rows:[],missed:{reject_top:[]},outcome_reason:'사후 측정 대기'},
 '/api/replay/setup':{available:true,run:{},datasets:[{id:'sample',symbol:'BTCUSDT',start:'2026-09-01',end:'2026-09-09',files:9,missing:0}],strategies:[{id:'S',name:'지지 회복',style:'swing',sides:'long'}],bundles:[]},
 '/api/replay/entries':{entries:[]},'/api/replay/dials':{available:true,dials:[]},'/api/bundle_drafts':{drafts:[]},
 '/api/perf_series':{available:false,reason:'시계열 미측정'},'/api/funnel':{available:false,reason:'샘플 미측정'},
 '/api/logs':{lines:[]},'/api/llm/status':{connection:{ready:true}},'/api/llm/reviews':{available:true,reviews:{},manage_shadow:{},read_errors:[]},
};
(async()=>{
 if(out)fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({headless:true,channel:'chrome'});
 try{
 const page=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'}),errors=[],requests=[];
 page.on('pageerror',e=>errors.push(String(e)));
 page.on('console',m=>{if(m.type()==='error')console.error(m.text());});
 await page.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url());requests.push(req.method()+' '+u.pathname);
  if(u.origin!==origin||req.method()!=='GET')return route.abort();
  if(u.pathname==='/')return route.fulfill({contentType:'text/html; charset=utf-8',body:fs.readFileSync(path.join(root,'scripts/ops/desk/shell.html'))});
  if(/^\/desk\/[a-z]+\.js$/.test(u.pathname))return route.fulfill({contentType:'text/javascript',body:fs.readFileSync(path.join(root,'scripts/ops',u.pathname.slice(1)))});
  let body=fixtures[u.pathname]||{available:false,reason:'fixture unavailable'};
  if(u.pathname==='/api/trade/journal')body=u.searchParams.has('position_id')?{available:true,position:{position_id:u.searchParams.get('position_id'),symbol:'BTCUSDT',side:'long'},events:[]}:{available:true,closed_positions:[],page:0,page_size:10,as_of:at,has_next:false,has_previous:false,scan_complete:true,page_complete:true,total_closed:0};
  if(u.pathname==='/api/observe')body={...body,symbol:u.searchParams.get('symbol')};
  return route.fulfill({contentType:'application/json',body:JSON.stringify(body)});
 });
 await page.goto(origin+'/#briefing');await page.locator('#pg-briefing.on #briefing-board .desk-panel').first().waitFor();
 assert.deepEqual(await page.locator('#rail-nav button').allTextContents(),['01브리핑1','02자동매매2','03관측3','04백테스트4','05자가발전5']);
 assert.match(await page.locator('#briefing-summary').innerText(),/오늘 실현 손익/);
 assert.match(await page.locator('#briefing-summary').innerText(),/0/);
 const cases=[['briefing','브리핑'],['trading:performance','자동매매'],['trading:history','자동매매'],['trading:rejected','자동매매'],['observe:symbol','관측'],['observe:context:macro','관측'],['observe:scenarios','관측'],['observe:sources','관측'],['backtest:run','백테스트'],['backtest:compare','백테스트'],['backtest:drafts','백테스트'],['development:diagnosis','자가발전'],['development:strategies','자가발전'],['development:policy','자가발전'],['development:health','자가발전']];
 const matrix=[];
 for(const width of [320,375,720,1440,1920]){
  await page.setViewportSize({width,height:1000});
  for(const [hash,title] of cases){
   await page.evaluate(h=>{location.hash=h;},'#'+hash);
   const main=hash.split(':')[0];await page.locator('#pg-'+main+'.on').waitFor();await page.waitForTimeout(80);
   assert.equal(await page.locator('.screen.on h1').innerText(),title);
   assert.equal(await page.locator('.screen.on').count(),1);
   const box=await page.locator('.screen.on').evaluate(el=>({width:el.clientWidth,scroll:el.scrollWidth}));
   assert.ok(box.scroll<=box.width+1,hash+' '+width+' horizontal overflow '+JSON.stringify(box));
   const visiblePanes=await page.locator('.screen.on > .content > .desk-pane:visible').count();
   assert.equal(visiblePanes,main==='briefing'?0:1,hash+' has mixed page contents');
   if(hash==='trading:history'){assert.equal(await page.locator('#perf-charts').isVisible(),false);assert.equal(await page.locator('#trade-journal-list').isVisible(),true);}
   if(hash==='trading:performance')assert.equal(await page.locator('#trade-journal-list').isVisible(),false);
   matrix.push({width,hash,...box});
   if(out&&[375,1440].includes(width)&&['briefing','observe:symbol','development:diagnosis'].includes(hash))await page.screenshot({path:path.join(out,hash.replaceAll(':','-')+'-'+width+'.png')});
  }
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.evaluate(()=>{location.hash='#observe:symbol';});await page.locator('#symbol-lenses').waitFor();
 await page.getByRole('button',{name:'지지·저항',exact:true}).click();assert.equal(await page.locator('#symbol-levels').isVisible(),true);assert.equal(await page.locator('#symbol-chart').isVisible(),false);
 await page.getByRole('button',{name:'LLM·판단 원본',exact:true}).click();assert.equal(await page.locator('#symbol-analysis').isVisible(),true);
 await page.evaluate(()=>{location.hash='#observe:sources';});await page.locator('#catalogue-scroll').waitFor();
 assert.match(await page.locator('#catalogue-scroll').innerText(),/data_catalog/);
 await page.evaluate(()=>{location.hash='#backtest:run';});await page.locator('#bt-start-date').waitFor();
 await page.locator('#bt-start-date').fill('2026-09-03');await page.locator('#bt-end-date').fill('2026-09-05');
 await page.evaluate(()=>loadBtest());assert.equal(await page.locator('#bt-start-date').inputValue(),'2026-09-03');
 await page.locator('#nav-backtest-run').focus();await page.keyboard.press('ArrowRight');await page.locator('#backtest-compare:visible').waitFor();
 assert.equal(await page.locator('#nav-backtest-compare').getAttribute('aria-selected'),'true');
 // Account failure remains unknown, while an observed empty account is zero.
 fixtures['/api/trade'].positions_available=false;fixtures['/api/trade'].positions_reason='fixture ledger failed';
 await page.evaluate(()=>{location.hash='#briefing';});await page.evaluate(()=>loadBriefingDesk());
 assert.match(await page.locator('#briefing-board').innerText(),/보유 포지션 미확인/);
 assert.doesNotMatch(await page.locator('#briefing-board').innerText(),/현재 보유 포지션이 없습니다/);
 assert.match(await page.locator('#briefing-summary').innerText(),/현금잔고/);
 assert.doesNotMatch(await page.locator('#briefing-summary').innerText(),/평가 자산/);
 await page.evaluate(()=>{location.hash='#trading:history';});await page.evaluate(()=>loadTrade());
 assert.match(await page.locator('#trade-left').innerText(),/보유 포지션 미확인/);
 fixtures['/api/trade'].positions_available=true;fixtures['/api/trade'].open_positions=[{position_id:'brief-position',symbol:'BTCUSDT',direction:'long',entry_price:60000,mark_price:60100,stop_loss:59000,unrealized_pnl_usdt:100}];
 await page.setViewportSize({width:375,height:1000});
 await page.evaluate(()=>{location.hash='#briefing';});await page.evaluate(()=>loadBriefingDesk());
 await page.locator('[data-open-position]').click();await page.locator('#trade-evidence:visible #trade-evidence-heading').waitFor();
 assert.equal(await page.evaluate(()=>selectedTradeId),'brief-position');
 // Actual saved outcomes show their individual economics basis; missing stays explicit.
 fixtures['/api/rejected']={available:true,count:2,limit:50,as_of:at,rows:[{root_id:'r1',symbol:'BTCUSDT',side:'long',strategy_id:'fixture',evaluated_at:at,status:'evaluable',reasons:['fixture risk reason'],outcomes_complete:true,outcomes:[{counterfactual_id:'o1',horizon_kind:'immediate_root_book',horizon_seconds:0,economics_basis:'full_trade',model_version:'fixture-model',status:'evaluable',net_pnl_quote:-2,net_r:-.2,fee_quote:2,funding_quote:0,evaluated_at:at}]},{root_id:'r2',symbol:'ETHUSDT',side:'short',strategy_id:'fixture',evaluated_at:at,status:'unmeasured',reasons:['no inputs'],outcomes_complete:false,reason:'counterfactual_scan_incomplete',outcomes:[]}]};
 await page.evaluate(()=>{location.hash='#trading:rejected';});await page.evaluate(()=>loadRejectedTrades());
 await page.locator('.rejected-root').first().locator('summary').first().click();
 assert.match(await page.locator('.rejected-root').first().innerText(),/거절 시점 체결 비용/);
 assert.match(await page.locator('.rejected-root').first().innerText(),/-2/);
 await page.locator('.rejected-root').last().locator('summary').first().click();
 assert.match(await page.locator('.rejected-root').last().innerText(),/조회가 불완전/);
 // Polling must retain the chosen log filter.
 await page.evaluate(()=>{location.hash='#development:health';});await page.evaluate(()=>loadLogs('ERROR'));
 await page.evaluate(()=>loadDevelopmentDesk());await page.waitForTimeout(100);
 assert.equal(await page.evaluate(()=>selectedLogLevel),'ERROR');
 assert.equal(await page.locator('[data-log-level="ERROR"]').getAttribute('aria-pressed'),'true');
 // Older failed catalogue responses cannot overwrite a newer symbol result.
 await page.evaluate(()=>{location.hash='#observe:sources';});await page.locator('#catalogue-scroll').waitFor();
 const catalogue=await page.evaluate(async()=>{
   const nativeFetch=fetch,pending=[];window.fetch=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
   try{curSym='BTCUSDT';const old=loadObservationCatalogue();curSym='ETHUSDT';const latest=loadObservationCatalogue();
     pending[1].resolve({ok:true,json:async()=>({symbol:'ETHUSDT',sentinel:'latest'})});await latest;
     pending[0].reject(new Error('old failure'));await old;return $('observe-inventory').textContent;
   }finally{window.fetch=nativeFetch;}
 });
 assert.match(catalogue,/ETHUSDT/);assert.doesNotMatch(catalogue,/old failure/);
 assert.deepEqual(errors,[]);
 assert.equal(requests.some(r=>r.startsWith('POST')),false);
 if(out)fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({matrix,errors,requests},null,2));
 process.stdout.write(JSON.stringify({cases:matrix.length,errors,sourceContracts:'PASS',navigation:'PASS',backtestInputRetention:'PASS',reviewRegressions:'PASS',font:await page.evaluate(()=>getComputedStyle(document.body).fontFamily)})+'\n');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
