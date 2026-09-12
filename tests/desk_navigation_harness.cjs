/* Offline navigation latency regression. DESK_NAV_RECORD_ONLY=1 records baseline without failing desired behavior. */
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),out=process.env.DESK_NAV_OUT||fs.mkdtempSync(path.join(os.tmpdir(),'desk-navigation-'));
const source=process.env.DESK_NAV_SHELL||path.join(root,'scripts/ops/desk/shell.html');
const recordOnly=process.env.DESK_NAV_RECORD_ONLY==='1',origin='http://desk.fixture';
fs.mkdirSync(out,{recursive:true});
const at='2026-09-09T16:00:00+00:00';
const fixtures={
 '/api/status':{bot_alive:true,autotrade_enabled:true,kill_active:false,universe:['BTCUSDT','ETHUSDT'],open_positions:1,today:{fills:1}},
 '/api/trade':{available:true,positions_available:true,performance:{seed:10000,today_realized:0},open_positions:[],today:{fills:0,gate_decisions:4,manage_decisions:0},kill:{available:true,kill_entries:0},market_view:{available:true,bias_kr:'중립 · 방향 확인',symbols:[]},gate:{recent:[],top_reasons:[]},scenario_queue:{rows:[]}},
 '/api/overview':{available:true,account:{balance:10000,return_pct:0,today_realized:0},summary:{},costs:{},recent_exits:[],regret_items:[]},
 '/api/markets':{as_of:at,crypto:[{symbol:'BTC',last:60000,change_pct:0,volume_quote:100000000}],calendar:[{label:'금리 발표',d_days:.2,at_utc:at,time_axis:{kst_display:'09-10 01:00 KST',et_display:'09-09 12:00',et_zone:'EDT',dst_label:'서머타임'}}],us_indices:[],calendar_guide:{},news:[]},
 '/api/briefing':{available:true,kst_day:'2026-09-10',desk_view:{market:['달러 움직임 확인'],crypto:['범위 안에서 거래 중'],btc:['상단 저항 돌파 확인']},ai:{thesis:'범위 유지, 확인 후 방향 판단',stale:false,evidence_as_of:at,generated_at:at,model:'fixture',crypto_state:'예시 시장 상태'},sections:[],recent_days:[]},
 '/api/observe':{available:true,symbol:'BTCUSDT',name:'BTC',description:'가격과 구조',candles:[],markers:[],drawings:[],drawings_reason:null,chart_cutoff:{tf:'15m',fetched_at:null,last_closed_close_ms:null},observed:{},live:{},live_structure:{levels:{}},live_bar_flow:[],direction:{},direction_panel:{},momentum:{},momentum_meta:{},plan:{},data_catalog:{fixture:{value:1}}},
 '/api/roster':{available:true,rows:[],count:0},'/api/graduation':{available:true,proposals:[]},
 '/api/insights':{available:true,insights:[{severity:'주의',title:'비용 부담 검토',evidence:'수수료가 위험 단위에 비해 큼',action:'스톱 폭과 비용을 함께 검증',dials:['fee_rate']}],strategies:[],dial_overrides:{},dial_note:'예시'},
 '/api/rejected':{available:true,rows:[],missed:{reject_top:[]},outcome_reason:'사후 측정 대기'},
 '/api/replay/setup':{available:true,run:{},datasets:[{id:'sample',symbol:'BTCUSDT',start:'2026-09-01',end:'2026-09-09',files:9,missing:0}],strategies:[{id:'S',name:'지지 회복',style:'swing',sides:'long'}],bundles:[]},
 '/api/replay/entries':{entries:[]},'/api/replay/dials':{available:true,dials:[]},'/api/bundle_drafts':{drafts:[]},
 '/api/perf_series':{available:false,reason:'시계열 미측정'},'/api/funnel':{available:false,reason:'샘플 미측정'},
 '/api/logs':{lines:[]},'/api/llm/status':{connection:{ready:true}},'/api/llm/reviews':{available:true,reviews:{},manage_shadow:{},read_errors:[]},
};
// Sparse source cells and simultaneous hypotheses exercise the active inline UI.
const expires='2026-09-10T00:00:00+00:00';
const evidenceItems=[['4h','structure',-.55],['1h','context',.12],['15m','setup',.7],['5m','trigger',null]].map(([timeframe,role,strength])=>
 ({ref_id:'evidence-'+timeframe,group:'price_structure',timeframe,role,strength,raw_digest:'raw-'+timeframe,available_at:at,expires_at:expires,reason:'closed_bar_atr_slope'}));
fixtures['/api/observe'].decision={schema:'desk_market_decision.v1',symbol:'BTCUSDT',queried_at:at,status:'partial',state_digest:'saved-source-digest',
 market_state:{as_of:at,horizon:'4h/1h/15m/5m',trend_strength:-.55,reversal_pressure:.7,regime:'trend',transition_reason:'source_revised',items:evidenceItems,
 evidence_refs:['evidence-4h'],counter_evidence_refs:['evidence-1h','evidence-15m'],unavailable_refs:['trend:5m:missing']},
 hypotheses:['continuation','countertrend','reversal'].map((kind,i)=>({hypothesis_id:'h-'+i,kind,side:i?'long':'short',weight:i?.25:.5,state:'active',created_at:at,expires_at:expires,
  strategy_id:'fixture-'+i,horizon:'swing',invalidation_refs:['구조 지지 이탈'],source_state_digest:'saved-source-digest',context_matches_current:true})),
 timeline:[{event_id:'event-1',kind:'market_state',at,available_at:at,reason:'source_revised',source_state_digest:'saved-source-digest'}]};
const metric=(name,value,unit='BTC')=>({series_id:name,identity:{provider:'fixture',metric:name,asset:'BTC',chain:'bitcoin',venue:'binance',population:'fixture_population',population_version:'1',period:'5m',unit},
 status:'current',reason:'fixture_received',metadata:{evidence_kind:'observation',available_at:at,received_at:at,measurement_end:at,raw_digest:'fixture-raw',computation_admissibility:'usable',coverage_numerator:3,coverage_denominator:3},
 recorded_value:value,decision_value:value,history:[-10,-5,0].map((minutes,i)=>({captured_at:new Date(Date.parse(at)+minutes*60000).toISOString(),actual:i===1?null:i*value,status:'current'}))});
const heat=metric('liquidation_heatmap_model1',{x_axis:[Date.parse(at)/1000-300,Date.parse(at)/1000],y_axis:[59000,60000],amounts:[[null,0],[50,100]]},'vendor_model_amount');
heat.identity.provider='coinglass';heat.metadata.evidence_kind='model';heat.metadata.computation_admissibility='unusable';heat.metadata.model_issued_at=null;heat.decision_value=null;
fixtures['/api/observe'].source_evidence={schema:'desk_source_evidence.v1',symbol:'BTCUSDT',as_of:at,available:true,series:[heat,metric('open_interest_quantity',120),metric('funding_rate_snapshot',0,'fraction'),metric('basis_fraction',.001,'fraction'),metric('exchange_netflow',-10),metric('whale_entity_count',4,'entities')]};
fixtures['/api/observe'].candles=Array.from({length:48},(_,i)=>({t:Date.parse(at)-(47-i)*900000,
 o:60000+i*12,c:60000+i*12+Math.sin(i)*90,h:60120+i*12,l:59880+i*12,v:10+i}));
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'chrome'}),errors=[],requests=[],active=new Map(),duplicates=[];
 let p;
 let phase='boot',delays={},statuses={};
 try {
 p=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
 p.on('pageerror',e=>errors.push(String(e)));
 await p.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url());
  if(req.method()!=='GET'){errors.push('Unexpected mutation '+req.method()+' '+u.pathname);return route.abort();}
  if(u.origin===origin&&u.pathname==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync(source,'utf8')});
  if(!u.pathname.startsWith('/api/'))return route.abort();
  const key=u.pathname+u.search,which=phase,at=Date.now();requests.push({phase:which,key,at});
  if(active.get(key))duplicates.push({phase:which,key,at});active.set(key,(active.get(key)||0)+1);
  try {
   if(delays[u.pathname])await new Promise(r=>setTimeout(r,delays[u.pathname]));
   const body=structuredClone(fixtures[u.pathname]||{available:false,reason:'offline fixture'});
   if(u.pathname==='/api/observe'){body.symbol=u.searchParams.get('symbol')||'BTCUSDT';body.chart_tf=u.searchParams.get('tf')||'15m';if(body.decision)body.decision.symbol=body.symbol;if(body.source_evidence)body.source_evidence.symbol=body.symbol;}
   await route.fulfill({status:statuses[u.pathname]||200,contentType:'application/json',body:JSON.stringify(body)});
  }catch(e){if(!p.isClosed())errors.push(String(e));}finally{active.set(key,Math.max(0,(active.get(key)||1)-1));}
 });
 const settle=()=>p.waitForTimeout(200),go=async hash=>{await p.evaluate(h=>location.hash=h,hash);await settle();};
 await p.goto(origin+'/#brief:today');await p.waitForSelector('#brief-ai',{timeout:15000});await settle();
 phase='macro-delayed';delays={'/api/hyperliquid/cohort':1500,'/api/perf_series':1500};
 // Age only the fixture's cache clock so normal navigation really has work in flight.
 await p.evaluate(()=>{if(typeof briefSnapshot!=='undefined'&&briefSnapshot)briefSnapshot.completedAt=0;void loadBrief({reuse:true});});await p.waitForTimeout(40);
 assert.equal(requests.filter(r=>r.phase==='macro-delayed'&&['/api/hyperliquid/cohort','/api/perf_series'].includes(r.key)).length,2,'both unrelated delayed feeds must actually start');
 const start=Date.now();await p.evaluate(()=>setBriefLens('macro'));
 await p.waitForSelector('#brief-macro',{state:'visible',timeout:5000});
 const macroFirstPaintMs=Date.now()-start;
 await p.waitForTimeout(1700);delays={};
 assert.equal(await p.evaluate(()=>location.hash),'#brief:macro','late feed completion must preserve the selected lens');
 assert.ok(await p.locator('#brief-macro').isVisible());
 phase='trade-entry';await go('trade:ops');await settle();
 phase='trade-tabs';
 for(const tab of ['strat','perf','strat','perf']){await p.evaluate(v=>setTradeView(v),tab);await settle();}
 const tradeTabOpsFetches=requests.filter(r=>r.phase==='trade-tabs'&&r.key==='/api/trade').length;
 phase='watch-entry';await go('watch');await p.waitForSelector('#bot-chart');await settle();
 await p.evaluate(()=>window.__navigationChart=document.getElementById('bot-chart'));
 phase='watch-leave';await go('trade:ops');
 phase='watch-revisit';await go('watch');await settle();
 const watchChartRetained=await p.evaluate(()=>window.__navigationChart===document.getElementById('bot-chart'));
 phase='duplicate-setup';await go('brief:today');await p.waitForTimeout(400);
 phase='duplicate-get';delays={'/api/markets':350,'/api/briefing':350};
 await p.evaluate(async()=>{if(typeof briefSnapshot!=='undefined'&&briefSnapshot)briefSnapshot.completedAt=0;return Promise.all([loadBrief({reuse:true}),loadBrief({reuse:true})]);});await p.waitForTimeout(450);delays={};
 assert.ok(requests.some(r=>r.phase==='duplicate-get'&&r.key==='/api/markets'),'coalescing scenario must perform a real mocked GET');
 const duplicateInFlightGets=duplicates.filter(r=>r.phase==='duplicate-get');
 const staleResponses=[];
 for(const kind of ['trade','perf']){
  phase=kind+'-out-of-order';await go(kind==='trade'?'trade:ops':'trade:perf');await settle();
  const race=await p.evaluate(async ({kind,fixture})=>{
   const original=window.fetch,url=kind==='trade'?'/api/trade':'/api/overview';let release,count=0;
   const payload=symbol=>kind==='trade'?{...fixture,open_positions:[{symbol,direction:'LONG',leverage:1,entry_price:100,mark_price:100}]}:{...fixture,recent_exits:[{symbol,side:'LONG',net_r:0}]};
   window.fetch=(target,...args)=>target===url?Promise.resolve({ok:true,clone(){return this;},json:()=>++count===1?new Promise(resolve=>release=resolve):Promise.resolve(payload('LATESTUSDT'))}):original(target,...args);
   const loader=kind==='trade'?loadTrade:loadPerf,host=kind==='trade'?'trade-tab-body':'perf-left';
   try{
    const pending=loader();for(let i=0;!release&&i<200;i++)await new Promise(resolve=>setTimeout(resolve,5));
    if(!release)throw new Error('first response body was not held');
    await loader();const newestRendered=document.getElementById(host).textContent.includes('LATESTUSDT');
    release(payload('STALEUSDT'));await pending;
    return {kind,newestRendered,newestPreserved:document.getElementById(host).textContent.includes('LATESTUSDT'),staleDisplayed:document.getElementById(host).textContent.includes('STALEUSDT')};
   }finally{window.fetch=original;}
  },{kind,fixture:fixtures[kind==='trade'?'/api/trade':'/api/overview']});
  staleResponses.push(race);assert.ok(race.newestRendered&&race.newestPreserved&&!race.staleDisplayed,JSON.stringify(race));
 }
 phase='watch-failure-preservation';await go('watch');await p.waitForSelector('#bot-chart');await settle();
 const watchFailures=[];
 for(const status of [503,200]){
  await p.evaluate(()=>window.__lastGoodWatch=lastWatch);
  const saved=fixtures['/api/observe'];statuses['/api/observe']=status;fixtures['/api/observe']={available:false,reason:'fixture observation unavailable '+status};
  try{
   await p.evaluate(()=>loadWatch(true));await p.waitForSelector('#watch-stale');
   await p.waitForFunction(expected=>document.getElementById('watch-stale')?.textContent.includes(expected),'fixture observation unavailable '+status);
   const state=await p.evaluate(()=>({sameGood:lastWatch===window.__lastGoodWatch,available:lastWatch.available,chartRetained:!!document.getElementById('bot-chart'),stale:document.getElementById('watch-stale').textContent}));
   watchFailures.push({status,...state});assert.ok(state.sameGood&&state.available&&state.chartRetained,JSON.stringify(state));
  }finally{fixtures['/api/observe']=saved;delete statuses['/api/observe'];}
  await p.evaluate(()=>loadWatch(true));await p.waitForSelector('#watch-stale',{state:'detached'});
 }
 phase='dx-source-contract';await go('watch');await settle();
 assert.equal(await p.locator('.dx-hypothesis').count(),3);
 assert.match(await p.locator('[data-series="funding_rate_snapshot"] td').first().textContent(),/^0(?:\.0+)?fraction$/);
 const cells=await p.evaluate(()=>{const ctx=document.getElementById('watch-source-heatmap').getContext('2d');return {missing:[...ctx.getImageData(100,220,1,1).data],zero:[...ctx.getImageData(100,40,1,1).data]};});
 assert.notDeepEqual(cells.missing,cells.zero,'sparse missing and explicit zero cells must differ');
 await p.locator('#watch-source-heatmap').focus();await p.keyboard.press('ArrowLeft');await p.keyboard.press('ArrowDown');
 assert.ok((await p.locator('#watch-heatmap-detail').textContent()).includes('미관측'));
 const irregular=structuredClone(heat);irregular.series_id='different-model-definition';irregular.identity.venue='bybit';
 irregular.recorded_value={x_axis:[Date.parse(at)/1000-900,Date.parse(at)/1000-600,Date.parse(at)/1000],y_axis:[58000,59000,62000],amounts:[[1,2,3],[4,5,6],[7,8,9]]};
 fixtures['/api/observe'].source_evidence.series.push(irregular);
 await p.evaluate(data=>renderSourceEvidence(data,data.symbol),fixtures['/api/observe'].source_evidence);
 await p.getByLabel('청산 분포 모델 정의').selectOption(irregular.series_id);
 assert.ok((await p.locator('#watch-source-charts').textContent()).includes('bybit'));
 const gaps=await p.evaluate(()=>{const c=document.getElementById('watch-source-heatmap'),ctx=c.getContext('2d'),r=c.getBoundingClientRect();
  c.dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+425*r.width/640,clientY:r.top+136*r.height/300}));
  return {gap:[...ctx.getImageData(425,136,1,1).data],value:[...ctx.getImageData(149,238,1,1).data]};});
 assert.notDeepEqual(gaps.gap,gaps.value,'irregular coordinate gaps must remain empty');
 assert.match(await p.locator('#watch-heatmap-detail').textContent(),/좌표 사이 미관측/);
 await p.getByLabel('청산 분포 모델 정의').selectOption(heat.series_id);
 await p.screenshot({path:path.join(out,'watch-source-detail.png')});
 fixtures['/api/trade'].open_positions=Array.from({length:8},(_,i)=>({position_id:'parent-'+i,symbol:'BTCUSDT',direction:'LONG',qty:.01,leverage:2,entry_price:60000,mark_price:60500,unrealized_pnl_usdt:5,roe_pct:1.67,stop_loss:59000,take_profit_1:62000}));
 fixtures['/api/trade'].trade_campaigns={schema:'desk_trade_campaigns.v1',available:true,as_of:at,campaigns:Array.from({length:8},(_,i)=>({trade_campaign_id:'campaign-'+i,symbol:'BTCUSDT',opened_at:at,initial_risk_budget_cash:10+i,fee_cash:1,cumulative_net_cash:-1,loss_high_water_cash:1,
  layers:[{layer_id:'layer-'+i,parent_position_id:'parent-'+i,planned_leg_id:'leg-'+i,entry_role:i?'conviction':'scout',open_qty:.01,realized_pnl:0,remaining_initial_risk_cash:10,fill_ids:['fill-'+i]}]}))};
 const targetCoordinate={symbol:'BTCUSDT',as_of:at,valuation_price:60000,binding_digest:'target-fixture',
  decision_revision:1,policy_version:'joint-allocation-exposure-v1',source_state_digest:'fixture-observation'};
 fixtures['/api/trade'].trade_campaigns.exposure_targets={
  symbols:[{...targetCoordinate,target_long_notional_usdt:4800,target_short_notional_usdt:0,gross_notional_usdt:4800,net_notional_usdt:4800}],
  campaigns:Array.from({length:8},(_,i)=>({...targetCoordinate,campaign_id:'campaign-'+i,side:'long',target_notional_usdt:600})),
  parents:Array.from({length:8},(_,i)=>({...targetCoordinate,campaign_id:'campaign-'+i,side:'long',parent_position_id:'parent-'+i,requested_notional_usdt:750,target_notional_usdt:600}))};
 fixtures['/api/trade'].trade_campaigns.exposure_basis={positions:Array.from({length:8},(_,i)=>({position_id:'parent-'+i,symbol:'BTCUSDT',side:'long',quantity:.01})),
  orders:[{position_id:'parent-7',symbol:'BTCUSDT',position_side:'long',action:'reduce',requested_quantity:null,cumulative_filled_quantity:0,close_position:true}]};
 await go('trade:ops');await p.evaluate(()=>loadTrade());await settle();
 await p.locator('[data-position-select="parent-1"]').focus();await p.keyboard.press('Enter');await settle();
 assert.ok((await p.locator('#trade-right').textContent()).includes('campaign-1'));
 assert.ok(!(await p.locator('#trade-right').textContent()).includes('campaign-0'));
 await p.evaluate(()=>loadTrade());await settle();
 assert.equal(await p.locator('[data-position-select="parent-1"]').getAttribute('aria-pressed'),'true');
 assert.equal(await p.locator('[data-position-select]').count(),8);
 await p.locator('[data-position-select="parent-7"]').click();
 assert.ok((await p.locator('#trade-right').textContent()).includes('campaign-7'));
 const exposureRows=await p.locator('.dx-exposure-ladder tbody tr').allTextContents();
 assert.equal(exposureRows.length,4);
 assert.match(exposureRows[0],/4,800/);
 assert.match(exposureRows[3],/600/);
 assert.match(await p.locator('.dx-exposure-ladder tbody tr').nth(3).locator('td').nth(2).textContent(),/600/,'pending full close uses actual remaining quantity');
 assert.ok(!exposureRows[3].includes('4,800'),'each parent must keep its allocated target');
 const layouts=[];
 for(const width of [1440,1920,375,320]){
  await p.setViewportSize({width,height:width===1920?1080:900});
  for(const hash of ['brief:today','watch','trade:ops','btest','grow']){
   phase='dx-layout-'+width+'-'+hash;await go(hash);await settle();
   await p.evaluate(()=>{let el=document.querySelector('.screen.on');while(el){el.scrollTop=0;el=el.parentElement;}window.scrollTo(0,0);});
   const layout=await p.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,screen:document.querySelector('.screen.on')?.id,
    sourceOrder:curPage==='watch'?[document.getElementById('watch-decision-state'),document.getElementById('watch-hypotheses'),document.querySelector('#watch-main .watch-chart-grid'),document.getElementById('watch-evidence-scoreboard')].map(el=>el?.getBoundingClientRect().top):null}));
   layouts.push({hash,...layout});
   await p.screenshot({path:path.join(out,`${hash.replace(':','-')}-${width}.png`),fullPage:hash==='watch'});
  }
 }
 assert.ok(layouts.every(x=>x.scroll<=x.width+1),'page overflow: '+JSON.stringify(layouts.filter(x=>x.scroll>x.width+1)));
 for(const layout of layouts.filter(x=>x.hash==='watch'&&x.width<650))assert.ok(layout.sourceOrder.every((v,i,a)=>!i||v>=a[i-1]),'narrow DOM visual reading order');
 const zoomLayouts=[];await p.setViewportSize({width:1440,height:1000});
 await p.evaluate(()=>document.documentElement.style.zoom='2');
 for(const hash of ['brief:today','watch','trade:ops','btest','grow']){
  await go(hash);await settle();
  const layout=await p.evaluate(()=>{const status=document.getElementById('top-status'),last=status.lastElementChild;
   return {width:innerWidth,scroll:document.documentElement.scrollWidth,statusFits:last.getBoundingClientRect().right<=status.getBoundingClientRect().right+1};});
  zoomLayouts.push({hash,...layout});
  await p.screenshot({path:path.join(out,`${hash.replace(':','-')}-css-zoom-200.png`)});
 }
 assert.ok(zoomLayouts.every(x=>x.scroll<=x.width+1),'CSS 200% page overflow: '+JSON.stringify(zoomLayouts));
 assert.ok(zoomLayouts.every(x=>x.statusFits),'CSS 200% must retain full kill/position status');
 await p.evaluate(()=>document.documentElement.style.zoom='');
 fs.writeFileSync(path.join(out,'fixture_payloads.json'),JSON.stringify(fixtures,null,2));
 const result={source,recordOnly,macroFirstPaintMs,tradeTabOpsFetches,watchChartRetained,duplicateInFlightGets,staleResponses,watchFailures,layouts,zoomLayouts,cells,gaps,errors,requests,duplicates};
 fs.writeFileSync(path.join(out,'navigation.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify({out,macroFirstPaintMs,tradeTabOpsFetches,watchChartRetained,duplicateInFlightGets:duplicateInFlightGets.length,errors}));
 assert.deepEqual(errors,[]);
 if(!recordOnly){assert.ok(macroFirstPaintMs<750,'unrelated delayed feeds must not block macro first paint');assert.equal(tradeTabOpsFetches,0,'trade subtab switches must not reload ops');assert.equal(watchChartRetained,true,'watch revisit must retain chart DOM');assert.deepEqual(duplicateInFlightGets,[],'concurrent GETs must coalesce');}
 }finally{if(p){await p.unrouteAll({behavior:'ignoreErrors'});await p.close({runBeforeUnload:false});}await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
