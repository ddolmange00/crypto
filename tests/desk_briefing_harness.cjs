/* Offline browser regression for the active five-page shell. Every API is an in-memory fixture; no runtime writes.
 * Run with installed Playwright available in NODE_PATH: node tests/desk_briefing_harness.cjs
 */
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),out=process.env.DESK_BROWSER_OUT||fs.mkdtempSync(path.join(require('node:os').tmpdir(),'desk-briefing-')),origin='http://127.0.0.1:9103';
fs.mkdirSync(out,{recursive:true});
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

const now=Date.now(), iso=new Date(now).toISOString();
fixtures['/api/briefing'].ai={thesis:'BTC는 범위 상단에서 저항을 확인 중입니다. 돌파 추격보다 지지 유지와 거래량 회복을 확인합니다.',crypto_state:'BTC 대비 상대강도는 ETH가 앞서지만, 코어 심볼의 24시간 수익률은 모두 음수입니다. 단기 반등과 추세 전환을 구분해야 합니다.',structure_read:'현재가 위 78,600 저항, 아래 76,900 지지. 확정봉 종가로 범위를 확인합니다.',tactical_plan:'기존 포지션의 손절과 다음 이벤트를 먼저 점검합니다.',catalyst_watch:'오늘 CPI 발표가 예정되어 있습니다. 발표 이전 추정과 발표 이후 실제 수치를 분리합니다.',risk_watch:'호가가 얇아지는 구간의 슬리피지와 레버리지 노출을 점검합니다.',us_impact:'달러와 나스닥의 동반 움직임을 확인합니다.',evidence_ids:['market:BTC:20260910','risk:epoch43'],evidence_as_of:iso,generated_at:iso,stale:false,model:'fixture',caveats:'공개 관측과 저장 원장 기준이며 미래 수익을 보장하지 않습니다.'};
fixtures['/api/status'].universe=['BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT','BNBUSDT'];
fixtures['/api/status'].data_ok=true;
fixtures['/api/markets'].crypto=['BTC','ETH','SOL','XRP','BNB'].map((s,i)=>({symbol:s,last:[77926.7,2451.6,101.04,1.3908,719.99][i],change_pct:[-.64,-1.21,-2.06,-1.27,-4.38][i],volume_quote:11823000000/(i+1)}));
fixtures['/api/markets'].as_of=iso;fixtures['/api/markets'].as_of_kst=iso;
fixtures['/api/markets'].global={btc_dominance:58.5,total_mcap_change_24h:-3.51};
fixtures['/api/markets'].calendar=[2,20,52].map((h,i)=>({kind:['CPI','FOMC','NFP'][i],label:['미국 소비자물가 CPI','FOMC 금리 결정 및 기자회견','미국 비농업 고용보고서'][i],at_utc:new Date(now+h*3600000).toISOString(),d_days:h/24,time_axis:{kst_iso:new Date(now+h*3600000).toISOString(),kst_display:'09-10 21:30 KST',et_display:'09-10 08:30',et_zone:'EDT',dst_label:'서머타임'}}));
fixtures['/api/markets'].us_indices=[{name:'나스닥100',price:23500,change_pct:-.86,is_equity:true,market_open:false,source_time:{kst_display:'09-10 05:00 KST'}},{name:'DXY',price:99.32,change_pct:.31,source_time:{kst_display:'09-10 07:00 KST'}},{name:'S&P500',price:6520,change_pct:-.24,is_equity:true,market_open:false,source_time:{kst_display:'09-10 05:00 KST'}}];
fixtures['/api/markets'].news=Array.from({length:5},(_,i)=>({title:'시장 뉴스 '+(i+1)+' — 주요 거래소의 기관 참여 확대와 미국 경제지표를 앞둔 가상자산 시장 변동성 점검',source:'fixture',link:'https://example.com/news/'+i}));
fixtures['/api/markets'].briefing_source_health=[{source:'시장 데이터',status:'OK',row_count:5,last_success_at:iso,stale:false},{source:'공개 인물',status:'DELAYED',row_count:0,last_success_at:null,stale:true}];
fixtures['/api/markets'].macro_releases={rows:[{kind:'CPI',event_id:'CPI-20260910',actual:2.8,survey_consensus:2.9,previous_initial:3,unit:'%',analysis:{what_changed:'실제값이 예상보다 낮았습니다.',confirmation:'발표 후 BTC/달러 반응 확인',counter_case:'서비스 물가 재가속',invalidates_at:'다음 수정치 확인',missing_fields:['components']}}]};
fixtures['/api/markets'].calendar_guide={CPI:{name:'소비자물가',what:'물가 변화',good:'예상보다 낮은 물가',bad:'물가 재가속',confirm:'실제와 예상 → 달러와 금리 → BTC 반응'}};
fixtures['/api/trade'].market_view={available:true,bias_kr:'중립',inputs_active:true,symbols:fixtures['/api/status'].universe.map((s,i)=>({short:s.replace('USDT',''),anchor:i===0,rank:i,rank_of:4}))};
fixtures['/api/trade'].order_books={symbols:fixtures['/api/status'].universe.map((s,i)=>({short:s.replace('USDT',''),available:true,bid_share_pct:36+i*8,age_s:1}))};
fixtures['/api/trade'].open_positions=[{position_id:'fixture-position-1',plan:{enter1_low:718,enter1_high:722,add_plan:{kind:'reserve_only',note:'추가 자본 예약, 구간 미정'}},symbol:'BNBUSDT',direction:'SHORT',leverage:8,qty:2,entry_price:720,mark_price:714.7,stop_loss:725.7,take_profit_1:701.5,unrealized_pnl_usdt:10.6,roe_pct:5.89,mark_observed_at:iso,mark_age_min:0,mark_source:'fixture local mark',unrealized_basis:'(진입 − 마크) × 수량 · 비용 미반영',current_r_at:iso,current_r:.53,sl_distance_pct:1.54,sl_distance_r:1.1,tp1_distance_pct:1.85,tp1_distance_r:1.32,mfe_r:.73,hold_min:134,per_unit_risk:10}];
fixtures['/api/trade'].performance={seed:10000,today_realized:-84.52};
fixtures['/api/perf_series']={available:true,kpi:{final_equity:10126.8,seed:10000}};
fixtures['/api/briefing'].today_exit_count=6;
fixtures['/api/briefing'].recent_days=Array.from({length:7},(_,i)=>({date:'2026-09-'+String(10-i).padStart(2,'0'),count:i+1,net_r_sum:i%2?-.82:.32,observed:true}));
fixtures['/api/briefing'].costs={fees_paid:399.98,funding_pnl:.5,funding_settlements_n:18,funding_settlements_total:.5,realized_pnl_gross:-549.08,fee_share_of_realized_loss:72.8,fee_share_basis:'수수료 ÷ 실현손실 × 100',net_after_costs:-948.56,net_after_costs_basis:'실현손익 − 수수료 + 펀딩'};
fixtures['/api/briefing'].funnel={available:true,kst_day:'2026-09-10',as_of_kst:iso,calendar_day_denominator:{all_time_display:'41',basis:'KST 달력일'},unit_note:'각 단계의 단위가 달라 단계간 전환율은 계산하지 않습니다.',axes:['03 의견 발화','04 시나리오 물질화','고유 시나리오','05 leg 상태·watch 보류','06 평가','고유 인텐트','재판정','07 체결 ENTRY·ADD','종결 상태'].map((label,i)=>({label,unit:i===3?'leg / 5초 틱':'행',today:{display:i===3?'leg 의도 발행 1 · watch 보류 49 · gate 보류 0':String(730-i*60),valid_n:2025,missing_n:0},all_time:{display:i===3?'leg 의도 발행 1 · watch 보류 9558 · gate 보류 7842':String(22396-i*400),valid_n:41373,missing_n:0}}))};
fixtures['/api/trade'].decisions=Array.from({length:6},(_,i)=>({symbol:'BNBUSDT',ts:iso,situation:'구조 유지 · 추세 확인',action:'HOLD'}));
fixtures['/api/briefing'].sections=[{title:'오늘 성적',lines:['종결 6건 · 합계 net-R -0.82R']},{title:'심볼별 성적',lines:['BNB: -0.42R','ETH: -0.40R']}];
fixtures['/api/hyperliquid/cohort']={rows:['ETH','HYPE','BTC','SOL','XRP','ZEC','LIT','PUMP'].map((asset,i)=>({asset,wallet_count:18+i,long_notional:43000000+i*300000,short_notional:150000000-i*12000000,notional_long_ratio:.36+i*.06})),cohort_counts:{whale:21,proven_trader:60},successful_wallets:80,attempted_wallets:80};


// Rich, reproducible contracts: monthly history, saved evidence, paginated source material.
const evidenceId=i=>'ev_'+i.toString(16).padStart(64,'0');
const digest=i=>'digest-'+i;
const detailById=new Map();
function material(kind,i){
 const number=(kind==='news'?100:200)+i,id=evidenceId(number);
 const row={source_id:kind+'-'+i,evidence_id:id,title:kind+' '+i+' <img src=x onerror="globalThis.sourceInjected=true">',display_name:kind==='people'?'공개 인물 '+i:undefined,source:'공식 출처',excerpt:'보존된 원문 '+i,url:'https://example.com/'+kind+'/'+i,link:'https://example.com/'+kind+'/'+i,published_at_utc:iso,mapped_assets:['BTC'],interpretation:{state:'ready',summary:'한국어 요약 '+kind+' '+i}};
 detailById.set(id,{available:true,raw_snapshot:row,desk_evidence:{evidence_id:id,input_digest:digest(number)},desk_interpretation:{state:'ready',result:{evidence_id:id,input_digest:digest(number),summary:'상세 한국어 '+kind+' '+i,findings:[{kind:'direction',text:'조건부 방향 영향 '+i,refs:[id]},{kind:'countercase',text:'반대 가능성 <script>globalThis.sourceInjected=true</script>',refs:[id]}],caveats:'관측과 예측 구분'}}});return row;
}
fixtures['/api/markets'].news=Array.from({length:14},(_,i)=>material('news',i));
fixtures['/api/markets'].public_figures={rows:Array.from({length:20},(_,i)=>material('people',i))};
const points=Array.from({length:72},(_,i)=>{const d=new Date(Date.UTC(2020,8+i,1));return {period:d.toISOString().slice(0,7),actual:i===65?null:2+i*.015,previous_initial:i?2+(i-1)*.015:null,survey_consensus:i%3===0?2.1:null,source_url:'https://example.com/official/'+i};});
fixtures['/api/markets'].macro_history={available:true,note:'공식 월별 fixture',series:[{kind:'CPI',label:'소비자물가 · 전년비',unit:'%',points},{kind:'NFP',label:'비농업 고용',unit:'천명',points:points.map(p=>({...p,actual:p.actual===null?null:p.actual*100}))}]};
fixtures['/api/markets'].macro_releases.rows=[{kind:'CPI',actual:3.065,unit:'%',reference_period:points.at(-1).period,released_at_utc:iso,analysis:{what_changed:'실제와 예상 비교',confirmation:'BTC 반응 확인',counter_case:'반대 근거'}},{kind:'CPI',actual:null,survey_consensus:2.9,scheduled_at_utc:new Date(now+7200000).toISOString(),unit:'%'}];
const whale=fixtures['/api/hyperliquid/cohort'];whale.captured_at=iso;
whale.rows.forEach((r,i)=>{r.source_id='whale-'+r.asset;r.evidence_id=evidenceId(300+i);r.interpretation={state:'ready',summary:r.asset+' 포지션 변화 요약'};detailById.set(r.evidence_id,{available:true,raw_snapshot:r,desk_evidence:{evidence_id:r.evidence_id,input_digest:digest(300+i)},desk_interpretation:{state:'ready',result:{evidence_id:r.evidence_id,input_digest:digest(300+i),summary:r.asset+' 공개지갑 상세 해석',findings:[],caveats:'동일 모집단과 수집률 확인'}}});});
whale.history=whale.rows.flatMap((r,j)=>Array.from({length:40},(_,i)=>({asset:r.asset,captured_at:new Date(now-(39-i)*86400000).toISOString(),net_notional:(i-20)*100000+j*3000,coverage_ratio:i===36?.8:1,same_cohort_as_previous:i!==37})));
fixtures['/api/trade'].funnel=fixtures['/api/briefing'].funnel;
fixtures['/api/overview'].costs=fixtures['/api/briefing'].costs;
const fixtureZones=(role,count)=>Array.from({length:count},(_,i)=>({role,low:60000+i*100,high:60050+i*100,mid:60025+i*100,distance_pct:(role==='support'?-1:1)*(i+1)/10,strength:.7,timeframes:['1h','4h'],kinds:['확정봉 지지저항 합류'],confluence:2,source_close_at:Math.floor(now/1000)-3600}));
fixtures['/api/observe'].live_structure={available:true,as_of:now/1000,source:'fixture confirmed candles',levels:{},zones:{supports:fixtureZones('support',5),resistances:fixtureZones('resistance',5),micro_supports:fixtureZones('support',3),micro_resistances:fixtureZones('resistance',3)}};
fixtures['/api/observe'].tradingview='BINANCE:BTCUSDT';
fixtures['/api/trade'].decisions=Array.from({length:35},(_,i)=>({symbol:'BNBUSDT',ts:iso,situation:'fixture 관리 판정 '+i+' · 손절 거리와 현재 노출을 재확인합니다.',action:'HOLD'}));
// Long signed amounts exercise wrapping instead of silently clipped KPI values.
Object.assign(fixtures['/api/overview'].account,{seed:10000,balance:12345678.9,total_realized_net:-1234567.89});

(async()=>{
 const html=fs.readFileSync(path.join(root,'scripts/ops/desk/shell.html'),'utf8');
 const browser=await chromium.launch({headless:true,channel:'chrome'});
 const checks=[],errors=[],matrix=[],unexpected=[];let fail=[],tvScriptLoads=0;
 try{
 const p=await browser.newPage({viewport:{width:1920,height:1100},reducedMotion:'reduce'});
 p.on('pageerror',e=>errors.push(String(e)));
 p.on('console',m=>{if(m.type()==='error'&&!/ERR_FAILED|status of 503/.test(m.text()))errors.push(m.text());});
 await p.route('**/*',async r=>{const u=new URL(r.request().url());
   if(r.request().method()!=='GET'){unexpected.push(r.request().method()+' '+u.pathname);return r.abort();}
   if(u.href==='https://s3.tradingview.com/tv.js'){
    tvScriptLoads++;
    return r.fulfill({contentType:'application/javascript',body:'window.__tvCalls=[];window.TradingView={widget:function(options){window.__tvCalls.push(options);var node=document.createElement("div");node.className="fixture-tv-widget";node.textContent=options.symbol+" / "+options.interval;document.getElementById(options.container_id).appendChild(node);}};'});
   }
   if(u.origin!==origin)return r.abort();
   if(u.pathname==='/')return r.fulfill({contentType:'text/html',body:html});
   if(u.pathname==='/api/observe'){
    const symbol=u.searchParams.get('symbol')||'BTCUSDT';
    return r.fulfill({contentType:'application/json',body:JSON.stringify({...fixtures[u.pathname],symbol,name:symbol.replace('USDT',''),tradingview:'BINANCE:'+symbol})});
   }
   if(u.pathname==='/api/trade/journal'){const id=u.searchParams.get('position_id');if(!id){const pg=Number(u.searchParams.get('page')||0);return r.fulfill({contentType:'application/json',body:JSON.stringify({available:true,as_of:iso,scan_complete:true,page_complete:true,has_next:pg===0,closed_positions:[{position_id:'closed-'+pg,symbol:'BTCUSDT',side:'long',closed_at:iso,realized_net_pnl:pg?0:-3,exit_reason_label:'보호 스톱 도달'}]})});}return r.fulfill({contentType:'application/json',body:JSON.stringify({available:true,position:{position_id:id,entry_reason:'원장 진입 이유 '+id},entry_reading:{available:true,summary:'원장 진입 이유 '+id,logic:['저장된 진입 논리'],observed_trigger:['진입 구간 바깥 확인은 기록되지 않음'],conditions:['회복 확인'],disqualifiers:['지지 이탈'],expected_path:'저항 재시험'},original_entry:{clock_quality:'sealed',thesis:{claim:'원장 진입 이유 '+id,eligibility_conditions:['회복 확인'],disqualifiers:['지지 이탈'],expected_path:'저항 재시험'},entry_band:{low:718,high:722}},missing:[],events:[]})});}
   if(u.pathname==='/api/interpretation')return r.fulfill({contentType:'application/json',body:JSON.stringify(detailById.get(u.searchParams.get('evidence_id'))||{available:false})});
   if(u.pathname.startsWith('/api/'))return r.fulfill({status:fail.includes(u.pathname)?503:200,contentType:'application/json',body:JSON.stringify(fixtures[u.pathname]||{available:false,reason:'fixture'})});
   return r.abort();
 });
 const check=async(name,fn)=>{await fn();checks.push(name);console.log('PASS '+name);};
 const settle=()=>p.waitForTimeout(140);
 const go=async hash=>{await p.evaluate(h=>{location.hash=h;},hash);await settle();};
 const overlap=()=>p.evaluate(()=>{const es=[...document.querySelectorAll('#brief-left > .brief-panel')];const bad=[];for(let i=0;i<es.length;i++)for(let j=i+1;j<es.length;j++){const a=es[i].getBoundingClientRect(),b=es[j].getBoundingClientRect();if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)bad.push([es[i].id,es[j].id]);}return bad;});
 await p.goto(origin+'/#brief:today');await p.waitForSelector('#brief-markets');await settle();
 await p.screenshot({path:path.join(out,'today-first-1920.png'),fullPage:true});
 console.log('FIRST_SCREENSHOT '+path.join(out,'today-first-1920.png'));
 await check('today order, merged markets, transferred operational cards',async()=>{
  assert.deepEqual(await p.locator('#brief-left > section').evaluateAll(es=>es.slice(0,4).map(e=>e.id)),['brief-ai','brief-markets','brief-positions','brief-account']);
  assert.equal(await p.locator('#brief-markets > .market-combined').count(),1);
  assert.equal(await p.locator('#brief-markets h3').filter({hasText:'크립토 시장'}).count(),1);
  assert.equal(await p.locator('#brief-markets h3').filter({hasText:'미국 시장'}).count(),1);
  assert.equal(await p.locator('#brief-funnel,#brief-decisions,#brief-recent,#brief-costs').count(),0);
 });
 await check('crypto state appears once in the default visible briefing',async()=>{
  const matches=p.getByText(fixtures['/api/briefing'].ai.crypto_state,{exact:true});
  const visible=[];for(const item of await matches.all())if(await item.isVisible())visible.push(await item.innerText());
  assert.equal(visible.length,1,'expanded market reading must not repeat in the AI summary');
  assert.ok(await p.locator('#brief-markets').getByText(fixtures['/api/briefing'].ai.crypto_state,{exact:true}).isVisible());
 });
 await check('position money, ROE, prices, geometry and escaped provenance survive mixed missing values',async()=>{
  const saved=fixtures['/api/trade'].open_positions,base=saved[0];
  try{
   fixtures['/api/trade'].open_positions=[10.6,-4.6,0,null].map((pnl,i)=>({...base,symbol:['BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT'][i],unrealized_pnl_usdt:pnl,roe_pct:pnl===null?null:pnl,mark_source:'fixture <img src=x onerror="globalThis.positionInjected=true">',current_r_at:'<script>globalThis.positionInjected=true</script>',mark_observed_at:i===3?'<img src=x onerror="globalThis.positionInjected=true">':iso}));
   await p.evaluate(()=>loadBrief());await settle();
   const records=p.locator('#brief-positions .position-record');assert.equal(await records.count(),4);
   for(const [i,state,money] of [[0,'이익 중','+10.6 USDT'],[1,'손실 중','-4.6 USDT'],[2,'평가손익 0','0 USDT'],[3,'손익 미확인','평가손익 미수집']]){
    assert.match(await records.nth(i).locator('header').innerText(),new RegExp(state));
    assert.ok((await records.nth(i).locator('.position-pnl').innerText()).includes(money));
   }
   const facts=await records.first().locator('.position-facts').innerText();
   for(const label of ['진입가 → 현재 마크','ROE · 추정 진입증거금 대비','손절가 · 남은 거리','익절1 · 남은 거리','진행 R','최고 도달 (MFE)','수량 · 레버리지','보유 시간'])assert.ok(facts.includes(label),label);
   for(const value of ['720','714.7','725.7','701.5','1.10R','1.32R','8'])assert.ok(facts.includes(value),value);
   const summary=await p.locator('#brief-positions .position-summary').innerText();assert.match(summary,/확인분 소계/);assert.match(summary,/3\/4건 확인/);assert.match(summary,/\+6 USDT/);
   assert.match(await records.first().locator('.position-basis').first().innerText(),/0분 경과/);
   assert.match(await records.first().locator('.position-basis').first().innerText(),/<img src=x/);
   assert.equal(await p.locator('#brief-positions img,#brief-positions script').count(),0);assert.equal(await p.evaluate(()=>Boolean(globalThis.positionInjected)),false);
   fixtures['/api/trade'].open_positions=fixtures['/api/trade'].open_positions.slice(0,3);await p.evaluate(()=>loadBrief());await settle();
   assert.match(await p.locator('#brief-positions .position-summary').innerText(),/평가손익 합계/);
  }finally{fixtures['/api/trade'].open_positions=saved;await p.evaluate(()=>loadBrief());await settle();}
 });
 await check('position ledger failure and transport failure are distinct from confirmed zero positions',async()=>{
  const trade=fixtures['/api/trade'],saved=trade.open_positions;
  try{
   trade.open_positions=[];trade.positions_available=false;trade.positions_reason='fixture 원장 조회 실패';
   await p.evaluate(()=>loadBrief());await settle();assert.match(await p.locator('#brief-positions').innerText(),/조회 실패/);assert.doesNotMatch(await p.locator('#brief-positions').innerText(),/현재 보유 0건|열린 포지션 0건/);
   await go('trade:ops');await p.evaluate(()=>loadTrade());await settle();assert.match(await p.locator('#trade-left').innerText(),/조회 실패/);assert.doesNotMatch(await p.locator('#trade-left').innerText(),/열린 포지션 없음/);
   trade.positions_available=true;await p.evaluate(()=>loadTrade());await settle();assert.match(await p.locator('#trade-left').innerText(),/현재 포지션 0건/);assert.equal(await p.locator('.position-slot.vacant').count(),6);
   await go('brief:today');await p.evaluate(()=>loadBrief());await settle();assert.match(await p.locator('#brief-positions').innerText(),/현재 보유 0건/);
   fail=['/api/trade'];await p.evaluate(()=>loadBrief());await settle();assert.match(await p.locator('#brief-positions').innerText(),/조회 실패/);assert.doesNotMatch(await p.locator('#brief-positions').innerText(),/현재 보유 0건/);
  }finally{fail=[];trade.open_positions=saved;trade.positions_available=true;delete trade.positions_reason;await go('brief:today');await p.evaluate(()=>loadBrief());await settle();}
 });
 await check('both order book renderers preserve missing, nonfinite, zero and signed imbalance',async()=>{
  await go('watch');await p.waitForSelector('#side-orderbook',{state:'attached'});
  const results=await p.evaluate(()=>{
   const host=document.getElementById('side-orderbook'),saved=host.innerHTML;
   try{return [undefined,null,NaN,Infinity,-Infinity,0,-.25,.25].map(value=>{
    const book={short:'BTC',available:true,bid_share_pct:50,window_bps:10,age_s:1};
    if(value!==undefined)book.imbalance=value;
    const row=document.createElement('div');row.innerHTML=obiRow(book);
    renderOrderBookCard({order_book:book});
    const compact=row.querySelector('.obi-row > .v'),detail=host.querySelector('.obi-legend > span:nth-child(2)');
    return {compact:compact.textContent,compactReason:row.textContent,detail:detail.textContent,compactTone:compact.className,detailTone:detail.className,markup:row.innerHTML+host.innerHTML};
   });}finally{host.innerHTML=saved;}
  });
  for(const row of results.slice(0,5)){
   assert.match(row.compact,/계측 없음/);assert.match(row.compactReason,/불균형 미수집/);assert.match(row.detail,/불균형 미수집/);
   assert.doesNotMatch(row.compact+row.detail,/NaN|Infinity|0%/);
   assert.doesNotMatch(row.compactTone+' '+row.detailTone,/\b[rf]\b/);
  }
  for(const [i,compact,detail,tone] of [[5,'0%','0.0% 불균형',''],[6,'-25%','-25.0% 불균형','f'],[7,'+25%','+25.0% 불균형','r']]){
   assert.equal(results[i].compact,compact);assert.equal(results[i].detail,detail);
   assert.equal(results[i].detailTone,tone);
  }
  for(const row of results)assert.doesNotMatch(row.markup,/NaN|Infinity/);
  await go('brief:today');
 });
 await check('watch mounts fixture TradingView below the live chart and forwards symbol/timeframe changes',async()=>{
  await go('watch');await p.waitForSelector('#tv-box .fixture-tv-widget');
  assert.equal(await p.locator('#tv-card').evaluate(e=>e.open),true);assert.ok(tvScriptLoads>=1);
  assert.equal(await p.locator('.watch-chart-column #bot-chart').count(),1);
  assert.equal(await p.locator('.watch-chart-column > #tv-card').count(),1);
  assert.ok(await p.locator('#tv-card').evaluate(e=>Math.abs(e.getBoundingClientRect().width-document.querySelector('.watch-chart-column').getBoundingClientRect().width)<2));
  assert.ok(await p.locator('#bot-chart').evaluate(e=>Boolean(e.compareDocumentPosition(document.getElementById('tv-card'))&Node.DOCUMENT_POSITION_FOLLOWING)));
  assert.deepEqual(await p.evaluate(()=>{const x=__tvCalls.at(-1);return {symbol:x.symbol,interval:x.interval,container:x.container_id};}),{symbol:'BINANCE:BTCUSDT',interval:'15',container:'tv-box'});
  await p.evaluate(()=>setTf('1h'));await p.waitForFunction(()=>__tvCalls.at(-1)?.interval==='60');
  await p.evaluate(()=>{curSym='ETHUSDT';loadWatch();});await p.waitForFunction(()=>__tvCalls.at(-1)?.symbol==='BINANCE:ETHUSDT');
  assert.equal(await p.locator('#tv-card').evaluate(e=>e.open),true);
  await p.evaluate(()=>{curSym='BTCUSDT';setTf('15m');});await p.waitForFunction(()=>__tvCalls.at(-1)?.symbol==='BINANCE:BTCUSDT'&&__tvCalls.at(-1)?.interval==='15');
 });
 await check('structural zones remain compact scrollable rows with all evidence accessible',async()=>{
  assert.equal(await p.locator('#lv-structural .zone-band').count(),10);
  assert.equal(await p.locator('#lv-micro .zone-band').count(),6);
  const zones=await p.locator('#lv-structural').evaluate(e=>({height:e.clientHeight,scroll:e.scrollHeight,overflow:getComputedStyle(e).overflowY,grid:getComputedStyle(e.querySelector('.zone-band')).display}));
  assert.ok(zones.height>0&&zones.height<420&&zones.scroll>zones.height,JSON.stringify(zones));assert.equal(zones.overflow,'auto');assert.equal(zones.grid,'grid');
  await p.locator('#lv-structural').evaluate(e=>e.scrollTop=e.scrollHeight);
  assert.ok(await p.locator('#lv-structural').evaluate(e=>e.scrollTop>0));
 });
 await go('trade:ops');
 await check('trade keeps the three approved operational strategy and performance views',async()=>{
  assert.deepEqual(await p.locator('#trade-views > button').evaluateAll(es=>es.map(e=>[e.dataset.v,e.textContent.trim()])),[['ops','운영'],['perf','분석'],['strat','전략']]);
 });
 await check('market and exposure stack beside bounded order books, mobile stacks, polling preserves bottom scroll',async()=>{
  const cards=p.locator('#trade-market .mv-grid > .card'),book=cards.nth(2);
  const rects=await cards.evaluateAll(es=>es.map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,bottom:r.bottom,height:r.height};}));
  assert.equal(rects.length,3);assert.equal(rects[0].x,rects[1].x);assert.ok(rects[1].y>=rects[0].bottom-1);assert.ok(rects[2].x>rects[0].x);assert.equal(rects[2].y,rects[0].y);assert.ok(rects[2].height<=280);
  assert.equal(await book.locator('.obi-row').count(),5);
  const before=await book.evaluate(e=>{e.scrollTop=e.scrollHeight;return {top:e.scrollTop,height:e.clientHeight,scroll:e.scrollHeight,overflow:getComputedStyle(e).overflowY};});
  assert.equal(before.overflow,'auto');assert.ok(before.top>0&&before.scroll>before.height,JSON.stringify(before));
  await p.evaluate(j=>renderMarketBand(j),fixtures['/api/trade']);
  assert.equal(await book.evaluate(e=>e.scrollTop),before.top);
  await p.setViewportSize({width:375,height:1100});
  const mobile=await cards.evaluateAll(es=>es.map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,bottom:r.bottom};}));
  assert.equal(new Set(mobile.map(r=>r.x)).size,1);assert.ok(mobile[1].y>=mobile[0].bottom-1&&mobile[2].y>=mobile[1].bottom-1);
  await p.setViewportSize({width:1920,height:1100});
 });
 await check('six position slots select one journal detail and preserve identity across refresh and closure',async()=>{
  await p.evaluate(()=>setTradeView('ops',true));await settle();
  assert.equal(await p.locator('.position-slot').count(),6);
  assert.equal(await p.locator('.position-slot.vacant').count(),5);
  assert.ok((await p.locator('#trade-right').innerText()).includes('fixture-position-1'));
  const base=fixtures['/api/trade'].open_positions[0];
  fixtures['/api/trade'].open_positions=[base,{...base,position_id:'fixture-position-2',unrealized_pnl_usdt:-2.4,plan:{enter1_low:710,enter1_high:712,add_plan:{kind:'single'}}}];
  await p.evaluate(()=>loadTrade());await settle();
  const second=p.locator('[data-position-select="fixture-position-2"]');await second.focus();await p.keyboard.press('Enter');await settle();
  assert.equal(await second.getAttribute('aria-pressed'),'true');assert.ok((await p.locator('#trade-right').innerText()).includes('원장 진입 이유 fixture-position-2'));
  assert.ok((await p.locator('#trade-left').innerText()).includes('단일 진입 · 2차 없음'));
  fixtures['/api/trade'].open_positions.reverse();await p.evaluate(()=>loadTrade());await settle();assert.equal(await second.getAttribute('aria-pressed'),'true');
  assert.equal(await p.evaluate(()=>document.activeElement.dataset.positionSelect),'fixture-position-2');
  fixtures['/api/trade'].open_positions=[base];await p.evaluate(()=>loadTrade());await settle();assert.equal(await p.locator('[data-position-select="fixture-position-1"]').getAttribute('aria-pressed'),'true');
  fixtures['/api/trade'].positions_available=false;await p.evaluate(()=>loadTrade());await settle();assert.ok((await p.locator('#trade-left').innerText()).includes('포지션 조회 실패'));assert.equal(await p.locator('.vacant').count(),0);
  fixtures['/api/trade'].positions_available=true;fixtures['/api/trade'].open_positions=[];await p.evaluate(()=>loadTrade());await settle();assert.equal(await p.locator('.vacant').count(),6);
  fixtures['/api/trade'].open_positions=Array.from({length:7},(_,i)=>({...base,position_id:'overflow-'+i}));await p.evaluate(()=>loadTrade());await settle();assert.equal(await p.locator('.position-slot').count(),7);assert.ok((await p.locator('#trade-left').innerText()).includes('초과'));
  fixtures['/api/trade'].open_positions=[base];await p.evaluate(()=>loadTrade());await settle();
 });
 await check('cancelled position evidence reloads when the same ID recovers from failure or empty',async()=>{
  for(const empty of [false,true]){
   const result=await p.evaluate(async({fixture,empty})=>{
    const original=window.fetch;let release,requests=0;
    const good={available:true,position:{position_id:fixture.open_positions[0].position_id},entry_reading:{summary:'복구한 한국어 근거'},original_entry:{},missing:[]};
    window.fetch=(url,init)=>String(url).includes('/api/trade/journal')?(++requests===1?new Promise(resolve=>release=()=>resolve(new Response(JSON.stringify(good),{status:200}))):Promise.resolve(new Response(JSON.stringify(good),{status:200}))):original(url,init);
    try{
     positionJournal={id:null,data:null,error:null,pending:false};tradeView='ops';renderTradePositions(fixture);
     renderTradePositions(empty?{...fixture,open_positions:[]}:{...fixture,positions_available:false});
     renderTradePositions(fixture);
     for(let i=0;i<10;i++)await new Promise(resolve=>setTimeout(resolve,0));
     release();for(let i=0;i<10;i++)await new Promise(resolve=>setTimeout(resolve,0));
     return {requests,pending:positionJournal.pending,text:document.getElementById('trade-right').textContent};
    }finally{window.fetch=original;}
   },{fixture:fixtures['/api/trade'],empty});
   assert.equal(result.requests,1,'in-flight GET remains coalesced while recovered selection owns a fresh completion');assert.equal(result.pending,false);assert.ok(result.text.includes('복구한 한국어 근거'));
  }
 });
 await check('analysis source views expose strategy samples and stable paged trade evidence',async()=>{
  fixtures['/api/roster']={available:true,count:1,rows:[{id:'S07',name:'검증 전략',n:2,win_pct:50,net_r:-1,avg_net_r:-.5,low_sample:true}]};
  await p.evaluate(()=>{setTradeView('perf',true);setAnalysisView('strategies');});await settle();
  assert.match(await p.locator('#analysis-extra').innerText(),/검증 전략/);assert.match(await p.locator('#analysis-extra').innerText(),/표본 부족/);
  await p.evaluate(()=>setAnalysisView('history'));await settle();assert.match(await p.locator('#analysis-extra').innerText(),/보호 스톱 도달/);
  await p.locator('[data-analysis-page="1"]').click();await settle();assert.match(await p.locator('#analysis-extra').innerText(),/2페이지/);assert.equal(await p.locator('[data-analysis-page="1"]').isDisabled(),true);
  assert.equal(await p.locator('[data-analysis-record="closed-1"]').getAttribute('aria-pressed'),'true');
  await p.evaluate(()=>loadAnalysisExtra());await settle();assert.equal(await p.locator('[data-analysis-record="closed-1"]').getAttribute('aria-pressed'),'true');
  fixtures['/api/rejected']={available:true,rows:[{root_id:'root-1',symbol:'SOLUSDT',side:'short',evaluated_at:iso,status:'unmeasured',reasons:['비용 대비 기대값 부족'],outcomes:[],outcomes_complete:false}]};
  await p.evaluate(()=>setAnalysisView('rejected'));await settle();assert.match(await p.locator('#analysis-extra').innerText(),/비용 대비 기대값 부족/);assert.match(await p.locator('#analysis-selected').innerText(),/조회가 불완전/);
  assert.match(await p.locator('#analysis-extra').innerText(),/실제 체결 수익이 아니며/);
 });
 await check('analysis retains existing cards with bounded scroll and sticky headings',async()=>{
  await p.evaluate(()=>{setTradeView('perf',true);setAnalysisView('decisions');});await settle();
  assert.equal(await p.locator('#trade-left').evaluate(e=>getComputedStyle(e).display),'block');
  assert.equal(await p.locator('#trade-right').evaluate(e=>getComputedStyle(e).display),'block');
  assert.equal(await p.locator('#analysis-position-pane').isVisible(),false);
  const cards=await p.locator('#analysis-trade > .card').evaluateAll(es=>es.map(e=>({x:e.getBoundingClientRect().x,y:e.getBoundingClientRect().y,height:e.getBoundingClientRect().height,heading:e.querySelector('h3')?getComputedStyle(e.querySelector('h3')).position:null})));
  assert.ok(cards.length>=8);assert.ok(new Set(cards.map(c=>Math.round(c.x))).size===2);assert.ok(cards.every(c=>c.height<=360&&(!c.heading||c.heading==='sticky')),JSON.stringify(cards));
  const journal=p.locator('#analysis-trade > .card').filter({has:p.getByRole('heading',{name:/관리 판정 저널/})});
  assert.equal(await journal.locator('tr').count(),36);
  assert.ok(await journal.evaluate(e=>e.scrollHeight>e.clientHeight));
  await journal.evaluate(e=>e.scrollTop=120);const before=await journal.evaluate(e=>e.scrollTop);assert.ok(before>0);
  fixtures['/api/trade'].decisions[0].situation+=' · 폴링 갱신';await p.evaluate(()=>loadTrade());await settle();
  assert.equal(await journal.evaluate(e=>e.scrollTop),before,'polling must preserve the visible card scroll position');
 });
 await p.evaluate(()=>setAnalysisView('results'));await settle();
 for(const width of [1920,1440,768,375]){
  await p.setViewportSize({width,height:1100});
  for(const hash of ['brief:today','brief:macro','brief:people','brief:whales','watch','trade:ops','trade:perf','trade:strat','btest','grow']){
   await go(hash);
   const row=await p.evaluate(()=>({hash:location.hash,width:innerWidth,overflow:document.documentElement.scrollWidth-innerWidth}));matrix.push(row);
   assert.equal(row.overflow,0,'page overflow '+width+' '+hash);
   if(hash==='watch'){
    const cards=await p.locator('.watch-zone-split > .card').evaluateAll(es=>es.map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,height:r.height};}));
    assert.equal(cards.length,3);assert.ok(cards.every(c=>Math.abs(c.height-(width<=800?380:420))<2),JSON.stringify(cards));
    assert.equal(new Set(cards.map(c=>Math.round(width<=800?c.x:c.y))).size,1,'zones share a desktop row or mobile column');
    assert.equal(await p.locator('.watch-zone-split #side-momentum').count(),1);
    for(const id of ['lv-structural','lv-micro','side-momentum']){
     const region=await p.locator('#'+id).evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth,overflow:getComputedStyle(e).overflowY,columns:getComputedStyle(e).gridTemplateColumns}));
     assert.equal(region.overflow,'auto');assert.ok(region.scroll<=region.width+1,JSON.stringify({id,...region}));
     if(id!=='side-momentum')assert.equal(region.columns.split(' ').length,1,'zone records stay in one vertical column');
    }
    assert.equal(await p.locator('#tv-box').evaluate(e=>e.clientHeight),width<=800?340:420);
    assert.equal(await p.locator('#bot-chart').evaluate(e=>e.clientHeight),420);
    if([1920,375].includes(width)){await p.locator('.watch-zone-split').scrollIntoViewIfNeeded();await p.screenshot({path:path.join(out,'watch-zones-'+width+'.png'),fullPage:true});}
   }
   if(hash==='brief:today'||hash==='brief:macro'){
    assert.equal(await p.locator('#brief-calendar #cal-wrap').count(),1);
    assert.equal(await p.locator('#brief-calendar #cal-wrap').evaluate(e=>Boolean(e.closest('details'))),false,'calendar is not behind disclosure');
    assert.ok(await p.locator('#brief-calendar #cal-wrap').isVisible(),'calendar remains displayed');
   }
   if(hash==='trade:ops'){
    const columns=await p.locator('.position-slots > .position-slot').evaluateAll(es=>new Set(es.map(e=>Math.round(e.getBoundingClientRect().x))).size);
    assert.equal(columns,width<=500?1:2,'position slot columns at '+width);
    assert.equal(await p.locator('.position-slot').count(),6);
    assert.ok(await p.locator('.position-slot').evaluateAll(es=>es.every(e=>!['auto','scroll','hidden'].includes(getComputedStyle(e).overflowY))));
   }
   if(hash==='trade:perf'){
    const kpi=await p.locator('#perf-strip').evaluate(e=>({count:e.querySelectorAll('.v').length,width:e.clientWidth,scroll:e.scrollWidth,bad:[...e.querySelectorAll('.v')].filter(v=>v.scrollWidth>v.clientWidth+1||v.scrollHeight>v.clientHeight+1||['hidden','clip','scroll','auto'].includes(getComputedStyle(v).overflowX)).map(v=>({text:v.textContent,width:v.clientWidth,scroll:v.scrollWidth,overflow:getComputedStyle(v).overflowX}))}));
    assert.ok(kpi.count>=9,'performance KPI fixture must render');
    assert.ok(kpi.scroll<=kpi.width+1,'performance strip horizontal clipping '+width+' '+JSON.stringify(kpi));
    assert.deepEqual(kpi.bad,[],'performance values must remain readable '+width);
   }
   if(hash.startsWith('brief:'))assert.deepEqual(await overlap(),[],'panel overlap '+width+' '+hash);
   if(hash.startsWith('brief:')&&width<=768){
    const fold=p.locator('[data-fold="brief-account-details"]'),folded=await fold.count()&&!(await fold.evaluate(e=>e.open));
    if(folded)await fold.locator('summary').click();
    const account=await p.locator('#brief-account .strip').evaluate(e=>({flow:getComputedStyle(e).gridAutoFlow,width:e.clientWidth,scroll:e.scrollWidth}));assert.ok(account.width>0&&account.scroll<=account.width+1,'account KPI hidden overflow '+width+' '+hash+' '+JSON.stringify(account));
    if(folded)await fold.locator('summary').click();
   }
   if(hash.startsWith('brief:')&&[1920,375].includes(width))await p.screenshot({path:path.join(out,hash.replace(':','-')+'-'+width+'.png'),fullPage:true});
  }
 }
 checks.push('40 page/viewport states without overflow or panel overlap');
 checks.push('performance KPI values wrap without clipping at all four widths');
 await go('trade:perf');
 await check('empty charts collapse, measured zeros restore 180px charts, and empty updates collapse again',async()=>{
  const requests=[],record=request=>requests.push(request.url());p.on('request',record);
  try{
   const date=iso.slice(0,10),zero={daily:[{date,pnl:0,cumulative:0}],mtm_curve:[{ts:iso,equity_pct:0,realized_pct:0}],growth_curve:[{date,growth_pct:0}],underwater:[{date,drawdown_pct:0}]};
   for(const [series,empty] of [[{},true],[zero,false],[{},true]]){
    await p.evaluate(s=>renderPerfCharts(s,false),series);await settle();
    const cards=await p.locator('#perf-charts .card').evaluateAll(es=>es.map(e=>({empty:e.classList.contains('chart-empty'),noteVisible:!e.querySelector('.chart-empty-note').hidden,note:e.querySelector('.chart-empty-note').textContent,wrapDisplay:getComputedStyle(e.querySelector('.chart-wrap')).display,canvasHeight:e.querySelector('canvas').getBoundingClientRect().height})));
    assert.equal(cards.length,4);
    for(const card of cards){assert.equal(card.empty,empty);assert.equal(card.noteVisible,empty);assert.match(card.note,/표시할 수치가 없습니다/);if(empty){assert.equal(card.wrapDisplay,'none');assert.equal(card.canvasHeight,0);}else{assert.notEqual(card.wrapDisplay,'none');assert.equal(card.canvasHeight,180);}}
   }
   // The shell independently polls its fixture-backed status timer during this test.
   assert.deepEqual(requests.filter(url=>url!==origin+'/api/status'),[],'chart updates must not request data or external resources');
  }finally{p.off('request',record);}
 });
 await check('equity basis uses final mark provenance, preserves uncertainty and excludes funding',async()=>{
  const results=await p.evaluate(ts=>{
   const cases=[{mtm_curve:[{ts,mark_gap:false},{ts,mark_gap:true}]},{mtm_curve:[{ts,mark_gap:true},{ts,mark_gap:false}]},{mtm_curve:[{ts}]},{mtm_curve:[]},{mtm_curve:[{ts:'<img src=x onerror="globalThis.equityInjected=true">Z',mark_gap:true}]}];
   return cases.map(s=>{const node=document.createElement('div');node.innerHTML=equityBasis(s);return {text:node.textContent,unsafe:node.querySelectorAll('img,script').length};});
  },iso);
  for(const result of results){assert.match(result.text,/펀딩 제외/);assert.equal(result.unsafe,0);assert.doesNotMatch(result.text,/<img|onerror/);}
  assert.match(results[0].text,/마크 누락 포함 · 부분 평가/);
  assert.doesNotMatch(results[1].text,/부분 평가|마크 완전성 미확인/);
  assert.match(results[2].text,/마크 완전성 미확인/);
  assert.match(results[3].text,/평가 시각 미확인/);assert.match(results[3].text,/마크 완전성 미확인/);
  assert.match(results[4].text,/계측 없음/);
  assert.equal(await p.evaluate(()=>Boolean(globalThis.equityInjected)),false);
 });
 await p.setViewportSize({width:1440,height:1000});await go('brief:flow');
 await check('retired flow route becomes today',async()=>{assert.equal(await p.evaluate(()=>location.hash),'#brief:today');assert.equal(await p.locator('#brief-lenses button').count(),4);});
 await check('square task boundaries',async()=>assert.deepEqual(await p.locator('#pg-brief .card,#pg-brief .btn,#brief-lenses button').evaluateAll(es=>es.filter(e=>getComputedStyle(e).borderTopLeftRadius!=='0px').map(e=>({class:e.className,r:getComputedStyle(e).borderTopLeftRadius}))),[]));
 await go('brief:macro');
 await check('secondary account defaults folded and preserves open state through refresh',async()=>{
  const fold=p.locator('[data-fold="brief-account-details"]');assert.equal(await fold.evaluate(e=>e.open),false);
  await fold.locator('summary').click();await p.evaluate(()=>loadBrief());await settle();
  assert.equal(await fold.evaluate(e=>e.open),true);assert.ok(await fold.locator('.strip').isVisible());
  await fold.locator('summary').click();await p.evaluate(()=>loadBrief());await settle();assert.equal(await fold.evaluate(e=>e.open),false);
 });
 await check('macro one explorer, history/forecast units and range',async()=>{
  assert.equal(await p.locator('#brief-macro').count(),1);assert.equal(await p.locator('#brief-macro .macro-indicator').count(),3);
  assert.equal(await p.locator('.macro-detail svg path[stroke-dasharray]').count(),1);
  assert.match(await p.locator('.macro-detail svg').getAttribute('aria-label'),/%/);
  const count=()=>p.locator('.macro-detail svg rect[width="4"]').count();
  await p.getByRole('button',{name:'1년',exact:true}).click();const one=await count();
  await p.getByRole('button',{name:'5년',exact:true}).click();const five=await count();assert.ok(five>one);
  assert.ok(await p.locator('.macro-detail svg path:not([stroke-dasharray])').getAttribute('d').then(d=>(d.match(/M/g)||[]).length>=2),'missing actual breaks line');
  await p.locator('[data-fold="macro-history-CPI"] summary').click();
  assert.match(await p.locator('[data-fold="macro-history-CPI"]').innerText(),/미수집/);
  await p.locator('[data-fold="macro-history-CPI"]').getByRole('button',{name:'다음 →',exact:true}).click();
  assert.match(await p.locator('[data-fold="macro-history-CPI"] .content-pagination').innerText(),/2 \/ 6/);
  await p.locator('.macro-indicator').filter({hasText:'비농업 고용'}).click();
  assert.match(await p.locator('.macro-detail svg').getAttribute('aria-label'),/천명/);assert.equal(await p.locator('.macro-detail svg path[stroke-dasharray]').count(),0);
 });
 await check('macro interpretation follows the latest observed month across history and new releases',async()=>{
  const markets=fixtures['/api/markets'],savedHistory=markets.macro_history,savedReleases=markets.macro_releases;
  const selected=await p.evaluate(()=>macroSelected);
  const analysis=text=>({what_changed:text,confirmation:'같은 기준월의 시장 반응 확인',counter_case:'다른 기준월과 혼동하지 않습니다.'});
  try{
   const series={kind:'CPI',label:'소비자물가',unit:'%',points:[{period:'2026-07',actual:2.4},{period:'2026-08',actual:2.5,analysis:analysis('POINT_HISTORY_TREND')}],latest_analysis_period:'2026-08',latest_analysis:analysis('SAME_MONTH_LATEST_ANALYSIS')};
   markets.macro_history={available:true,series:[series]};markets.macro_releases={rows:[{kind:'CPI',reference_period:'2026-07',actual:2.4,unit:'%',released_at_utc:iso,analysis:analysis('STALE_RELEASE_ANALYSIS')}]};
   await p.evaluate(()=>{macroSelected='CPI';return loadBrief();});await settle();
   let text=await p.locator('#brief-macro .macro-detail').innerText();assert.match(text,/최근 실제 · 2026-08/);assert.match(text,/SAME_MONTH_LATEST_ANALYSIS/);assert.doesNotMatch(text,/STALE_RELEASE_ANALYSIS|POINT_HISTORY_TREND/);
   series.latest_analysis_period='2026-07';markets.macro_releases={rows:[]};
   await p.evaluate(()=>loadBrief());await settle();text=await p.locator('#brief-macro .macro-detail').innerText();assert.match(text,/POINT_HISTORY_TREND/);assert.doesNotMatch(text,/SAME_MONTH_LATEST_ANALYSIS|STALE_RELEASE_ANALYSIS/);
   markets.macro_releases={rows:[{kind:'CPI',reference_period:'2026-09',actual:2.6,unit:'%',released_at_utc:iso,analysis:analysis('NEW_RELEASE_MONTH_ANALYSIS')}]};
   await p.evaluate(()=>loadBrief());await settle();text=await p.locator('#brief-macro .macro-detail').innerText();assert.match(text,/최근 실제 · 2026-09/);assert.match(text,/NEW_RELEASE_MONTH_ANALYSIS/);assert.doesNotMatch(text,/POINT_HISTORY_TREND|SAME_MONTH_LATEST_ANALYSIS/);
   assert.deepEqual(await p.evaluate(()=>macroGroups.find(g=>g.kind==='CPI').points.map(point=>point.period)),['2026-07','2026-08','2026-09']);
   const merge=await p.evaluate(()=>{
    const source={macro_history:{series:[{kind:'CPI',unit:'% YoY',points:[{period:'2026-08',actual:2.5,vintage:'historical'},{period:'2026-09',actual:null,previous:2.5,vintage:'historical'}]}]},macro_releases:{rows:[{kind:'CPI',reference_period:'2026-08',actual:9,unit:'%'},{kind:'CPI',reference_period:'2026-09',actual:2.6,unit:'%',analysis:{what_changed:'FILLED_RELEASE_MONTH'}},{kind:'CPI',reference_period:'2026-13',actual:99,unit:'%'}]}};
    const before=JSON.stringify(source.macro_history),merged=collectMacroGroups(source)[0];
    const incompatible=structuredClone(source);incompatible.macro_history.series[0].points[1]={period:'2026-09',actual:null};incompatible.macro_releases.rows[1].unit='천명';
    return {before,after:JSON.stringify(source.macro_history),points:merged.points,incompatible:collectMacroGroups(incompatible)[0].points};
   });
   assert.equal(merge.after,merge.before,'merging release data must not mutate the original historical points');
   assert.equal(merge.points.length,2,'invalid reference months must not enter the history');
   assert.equal(merge.points[0].actual,2.5,'valid historical actual must not be overwritten');
   assert.equal(merge.points[1].actual,2.6);assert.equal(merge.points[1].analysis.what_changed,'FILLED_RELEASE_MONTH');
   assert.equal(merge.points[1].historical_vintage.actual,null);assert.equal(merge.points[1].historical_vintage.vintage,'historical');
   assert.equal(merge.incompatible[1].actual,null,'incompatible release units must not fill a missing historical value');
  }finally{markets.macro_history=savedHistory;markets.macro_releases=savedReleases;await p.evaluate(value=>{macroSelected=value;return loadBrief();},selected);await settle();}
 });
 await check('next macro release chooses the nearest event without borrowing later forecasts',async()=>{
  const result=await p.evaluate(()=>{
   const near=new Date(Date.now()+86400000).toISOString(),far=new Date(Date.now()+60*86400000).toISOString();
   const source={calendar:[{kind:'CPI',at_utc:near}],macro_releases:{rows:[{kind:'CPI',actual:null,scheduled_at_utc:far,survey_consensus:9},{kind:'CPI',actual:null,scheduled_at_utc:near,survey_consensus:3.4}]}};
   const merged=collectMacroGroups(source)[0];
   source.macro_releases.rows.pop();
   const calendarOnly=collectMacroGroups(source)[0];
   return {near,at:merged.next.at_utc,forecast:macroForecast(merged).value,calendarAt:calendarOnly.next.at_utc,calendarForecast:macroForecast(calendarOnly).value};
  });
  assert.equal(result.at,result.near);assert.equal(result.forecast,3.4);
  assert.equal(result.calendarAt,result.near);assert.equal(result.calendarForecast,null);
 });
 await check('macro model forecast is separate from survey and stale model vintages are excluded',async()=>{
  const result=await p.evaluate(()=>{
   const series={kind:'CPI',unit:'% YoY',points:[{period:'2026-06',actual:3.5},{period:'2026-07',actual:3.36}],model_forecast:{available:true,value:3.4,lower:3.1,upper:3.7,interval_level:.8,target_period:'2026-08',trained_through:'2026-07',training_count:36,validation_count:12,mae:.2,naive_mae:.3}};
   const markets={macro_history:{series:[series]},macro_releases:{rows:[]}};
   const html=renderMacroExplorer(markets);series.model_forecast.trained_through='2026-06';
   return {html,stale:renderMacroExplorer(markets)};
  });
  assert.match(result.html,/forecast-band/);assert.match(result.html,/forecast-model/);assert.match(result.html,/별도 검증 12/);
  assert.doesNotMatch(result.stale,/class="forecast-model"/);
  await p.evaluate(()=>loadBrief());await settle();
 });
 await check('official nowcast matches target month and does not borrow statistical uncertainty',async()=>{
  const result=await p.evaluate(()=>{
   const series={kind:'CPI',unit:'% YoY',points:[{period:'2026-06',actual:3.5},{period:'2026-07',actual:3.36}],model_forecast:{available:true,value:3.36,lower:3.1,upper:3.7,interval_level:.8,target_period:'2026-08',trained_through:'2026-07'},official_nowcasts:[{target_period:'2026-09',value:9},{target_period:'2026-08',value:3.38,as_of_date:'09/10'}]};
   const html=renderMacroExplorer({macro_history:{series:[series]}});
   const doc=new DOMParser().parseFromString(html,'text/html');
   return {official:doc.querySelector('.official-nowcast')?.textContent,band:doc.querySelector('.macro-detail .forecast-band')!==null,chart:doc.querySelector('.macro-detail svg')?.getAttribute('aria-label')};
  });
  assert.match(result.official,/2026-08/);assert.match(result.official,/3.38/);assert.doesNotMatch(result.official,/2026-09/);assert.equal(result.band,false);assert.match(result.chart,/나우캐스트/);
  await p.evaluate(()=>loadBrief());await settle();
 });
 for(const kind of ['news','people']){
  await go(kind==='news'?'brief:today':'brief:people');const panel=p.locator('#brief-'+kind);
  await check(kind+' pagination, selection survives polling and HTML escaped',async()=>{
   assert.equal(await panel.locator('.content-item').count(),6);
   await panel.locator('.content-item').nth(3).click();await settle();
   assert.match(await panel.locator('.content-detail').innerText(),new RegExp('상세 한국어 '+kind+' 3'));
   await p.evaluate(()=>loadBrief());await settle();
   assert.match(await panel.locator('.content-item.selected').innerText(),new RegExp(kind+' 3'));
   await panel.getByRole('button',{name:'다음 →',exact:true}).click();await settle();
   assert.match(await panel.locator('.content-item.selected').innerText(),new RegExp(kind+' 6'));
   await panel.locator('.content-detail details summary').click();
   assert.match(await panel.locator('.content-detail').innerText(),/<img src=x/);
   assert.equal(await panel.locator('.content-detail img,.content-detail script').count(),0);
   assert.equal(await p.evaluate(()=>Boolean(globalThis.sourceInjected)),false);
  });
 }
 await go('brief:whales');
 await check('whale history selection, coverage and interpretation',async()=>{
  await p.getByRole('combobox',{name:'고래 자산'}).selectOption('BTC');await settle();
  assert.match(await p.locator('.whale-analysis').innerText(),/BTC 공개지갑 상세 해석/);
  assert.match(await p.locator('.whale-explorer .market-warning').innerText(),/모집단 변경/);
  assert.match(await p.locator('.whale-explorer .market-warning').innerText(),/일부 지갑 수집 실패/);
  assert.match(await p.locator('.whale-explorer svg').getAttribute('aria-label'),/USD/);
  await p.getByRole('button',{name:'1일',exact:true}).click();const small=await p.locator('.whale-explorer svg rect').count();
  await p.getByRole('button',{name:'전체',exact:true}).click();assert.ok(await p.locator('.whale-explorer svg rect').count()>small);
  await p.evaluate(()=>loadBrief());await settle();assert.equal(await p.getByRole('combobox',{name:'고래 자산'}).inputValue(),'BTC');
 });
 await go('brief:today');
 await check('optional failure remains explicit',async()=>{
  fail=['/api/markets'];await p.evaluate(()=>loadBrief());await settle();assert.match(await p.locator('#brief-markets').innerText(),/조회 실패|미수신/);assert.ok(await p.locator('#brief-positions').isVisible());
  fail=[];await p.evaluate(()=>loadBrief());await settle();
 });
 await check('older briefing response does not overwrite newer',async()=>{
  const stable=await p.evaluate(async()=>{const original=fetch;let release,held=false;try{window.fetch=(url,...a)=>{if(url==='/api/briefing'&&!held){held=true;return new Promise(r=>release=r);}return original(url,...a);};const old=loadBrief();await loadBrief();release(new Response(JSON.stringify({available:true,ai:{thesis:'STALE_RESPONSE'}}),{status:200}));await old;return !document.querySelector('#brief-ai').textContent.includes('STALE_RESPONSE');}finally{window.fetch=original;}});assert.ok(stable);
 });
 await check('late source interpretation cannot replace selected source',async()=>{
  const ok=await p.evaluate(async()=>{const state=briefCollections.news;state.page=0;state.selected=briefContentKey(state.rows[0]);briefContentDetails.clear();const original=fetch;let release;const id=state.rows[0].evidence_id;try{window.fetch=(url,...a)=>String(url).includes(id)?new Promise(r=>release=r):original(url,...a);const pending=loadBriefContentDetail('news');selectBriefContent('news',1);await loadBriefContentDetail('news');release(new Response(JSON.stringify({available:true,desk_evidence:{evidence_id:id,input_digest:'old'},desk_interpretation:{state:'ready',result:{evidence_id:id,input_digest:'old',summary:'STALE_DETAIL',findings:[]}}}),{status:200}));await pending;return !document.querySelector('#brief-news-detail').textContent.includes('STALE_DETAIL')&&state.selected===briefContentKey(state.rows[1]);}finally{window.fetch=original;}});assert.ok(ok);
 });
 await check('evidence mismatch is not presented as valid interpretation',async()=>{
  const text=await p.evaluate(()=>renderBriefInterpretation({evidence_id:'ev_expected',desk_evidence:{input_digest:'expected'},desk_interpretation:{state:'ready',result:{evidence_id:'ev_other',input_digest:'other',summary:'WRONG_EVIDENCE'}}}));assert.match(text,/일치하지/);assert.ok(!text.includes('WRONG_EVIDENCE'));
 });
 await check('sidebar keyboard and preference',async()=>{await p.evaluate(()=>setSidebar(false,true));await p.reload();await p.waitForSelector('#brief-ai');assert.ok(await p.locator('#desk-sidebar').isHidden());await p.locator('#sidebar-toggle').press('Enter');assert.ok(await p.locator('#desk-sidebar').isVisible());});
 assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
 fs.writeFileSync(path.join(out,'browser.json'),JSON.stringify({checks,matrix,errors,unexpected},null,2));console.log(JSON.stringify({checks:checks.length,states:matrix.length,errors,out}));
 }catch(error){fs.writeFileSync(path.join(out,'failure.json'),JSON.stringify({error:String(error),checks,matrix,errors,unexpected},null,2));throw error;}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
