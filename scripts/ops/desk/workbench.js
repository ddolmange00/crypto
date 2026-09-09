/* Task-oriented pages. All facts are quoted from existing public Desk readers. */
let briefingRequest = 0, catalogueRequest = 0, rejectedRequest = 0, symbolView = 'chart';
async function deskRead(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`조회 실패 (${r.status})`);
  return r.json();
}
function deskPanel(title, body, link = '') {
  return `<section class="desk-panel"><header><h2>${esc(title)}</h2>${link}</header><div class="desk-panel-body" data-scroll-key="${esc(title)}">${body}</div></section>`;
}
function deskLines(lines, empty = '아직 기록이 없습니다.') {
  return Array.isArray(lines) && lines.length ? lines.map(line => `<p>${esc(line)}</p>`).join('') : `<p class="missing">${esc(empty)}</p>`;
}
async function loadBriefingDesk() {
  const request=++briefingRequest;
  const results=await Promise.allSettled(['/api/trade','/api/markets','/api/briefing','/api/overview'].map(deskRead));
  if(request!==briefingRequest) return;
  const [trade,markets,brief,overview]=results.map(r=>r.status==='fulfilled'?r.value:null);
  const errors=results.map((r,i)=>r.status==='rejected'?['매매 원장','시장','브리핑','성과'][i]+': '+r.reason.message:null).filter(Boolean);
  const perf=trade?.performance || {}, account=overview?.account || {}, positions=trade?.open_positions || [];
  const positionsAvailable=trade?.positions_available===true;
  const today=trade?.today || {}, marketView=trade?.market_view || {}, dv=brief?.desk_view || {};
  setIfChanged('briefing-summary',cell('오늘 실현 손익',fmtQuoteWithPct(perf.today_realized,perf.seed),true)+
    cell('현금잔고',num(account.balance))+cell('보유 포지션',positionsAvailable?positions.length+'건':MISSING_DISPLAY)+
    cell('오늘 체결',countDisplay(today.fills,'건')));
  const marketRows=(markets?.crypto || []).map(c=>`<tr><td><a href="#observe:symbol" data-observe-symbol="${esc(c.symbol.endsWith('USDT')?c.symbol:c.symbol+'USDT')}">${esc(c.symbol)}</a></td><td>${num(c.last,Number(c.last)>=100?2:4)}</td><td>${pct(c.change_pct)}</td></tr>`).join('');
  const marketBody=`<div class="brief-market-verdict"><span class="eyebrow">현재 시장</span><h3>${esc(marketView.bias_kr || '시장 방향 미확인')}</h3>${deskLines(dv.crypto)}</div>`+
    (marketRows?`<table><thead><tr><th>심볼</th><th>가격</th><th>24시간</th></tr></thead><tbody>${marketRows}</tbody></table>`:'<p class="missing">시장 시세를 읽지 못했습니다.</p>');
  const events=(markets?.calendar || []).filter(e=>isNum(e.d_days)&&e.d_days>=0).sort((a,b)=>Date.parse(a.at_utc)-Date.parse(b.at_utc));
  const eventBody=events.length?events.map(e=>`<div class="agenda-row"><time>${timeAxisText(e.time_axis)}</time><b>${esc(e.label)}</b><span class="chip ${e.d_days<=1?'warn':'dim'}">${e.d_days<=1?'오늘·내일':'D-'+Math.floor(e.d_days)}</span></div>`).join(''):'<p class="missing">예정된 등록 일정이 없습니다.</p>';
  const positionBody=!positionsAvailable?`<p class="missing">보유 포지션 미확인 · ${esc(trade?.positions_reason || '원장을 읽지 못했습니다.')}</p>`:positions.length?positions.map(p=>`<a class="position-summary" href="#trading:history" data-open-position="${esc(p.position_id)}"><div><b>${esc(p.symbol)} <span class="sub">${esc(p.direction)}</span></b><span>${fmtQuote(p.unrealized_pnl_usdt)}</span></div><p>${esc(p.plan_brief || p.last_manage_reason || '최근 판단 상세는 거래내역에서 확인합니다.')}</p><small>진입 ${num(p.entry_price,4)} · 현재 ${num(p.mark_price,4)} · 스톱 ${num(p.stop_loss,4)}</small></a>`).join(''):'<div class="calm-empty"><h3>현재 보유 포지션이 없습니다</h3><p>다음 진입이 체결되면 수량과 보호선, 최근 판단을 표시합니다.</p><a href="#observe:scenarios">대기 중인 시나리오 보기 →</a></div>';
  const ai=brief?.ai;
  const aiBody=ai?.thesis?`<div class="ai-interpretation"><span class="chip ${ai.stale?'warn':'dim'}">${ai.stale?'이전 해석':'LLM 해석'}</span><h3>${esc(ai.thesis)}</h3>${deskLines([ai.crypto_state,ai.tactical_plan,ai.risk_watch].filter(Boolean))}<p class="note">근거 ${esc(fmtDeskTime(ai.evidence_as_of))} · 생성 ${esc(fmtDeskTime(ai.generated_at))} · ${esc(ai.model || '')}</p></div>`:deskLines(dv.market,'시장 해석이 아직 생성되지 않았습니다.')+deskLines(dv.btc,'BTC 구조 해석 미기록');
  setTradeHTML('briefing-board',(errors.length?`<p class="evidence-missing briefing-errors">${errors.map(esc).join(' · ')}</p>`:'')+
    deskPanel('시장 상황',marketBody,'<a href="#observe:symbol">심볼 관측 →</a>')+
    deskPanel('주요 이벤트',eventBody,'<a href="#observe:context:macro">발표·경제지표 →</a>')+
    deskPanel('보유 포지션',positionBody,'<a href="#trading:history">거래내역 →</a>')+
    deskPanel('시장 해석·방향 시나리오',aiBody,'<a href="#observe:context:today">근거 자세히 →</a>'));
  $('briefing-asof').textContent='오늘 '+(brief?.kst_day || fmtDeskTime(new Date(),{dateOnly:true}))+' · KST';
}

function loadObservationDesk() {
  $('sym-tabs').hidden=!['symbol','sources'].includes(deskViews.observe);
  if(deskViews.observe==='symbol') loadWatch(true);
  else if(deskViews.observe==='context') loadBrief();
  else if(deskViews.observe==='scenarios') loadOpportunityDecision();
  else { symTabs(); loadObservationCatalogue(); loadPortfolio(); }
}
function configureWatchPanels() {
  const host=$('watch-main'); if(!host || $('symbol-lenses')) return;
  const groups={chart:[],levels:[],indicators:[],analysis:[]};
  const top=host.querySelector('.watch-command'), chart=host.querySelector('.watch-chart-grid');
  if(top) { groups.chart.push($('side-direction')); groups.levels.push($('side-levelmap')); }
  if(chart) groups.chart.push(chart);
  groups.indicators.push($('side-dirpanel'));
  host.querySelectorAll(':scope > .watch-zone-split').forEach(node=>groups.levels.push(node));
  host.querySelectorAll(':scope > details').forEach(node=>groups.analysis.push(node));
  groups.analysis.forEach(node=>{if(node.querySelector('#side-ai')) node.open=true;});
  const fragment=document.createDocumentFragment();
  for(const [key,nodes] of Object.entries(groups)) {
    const pane=document.createElement('section');pane.id='symbol-'+key;pane.className='symbol-pane';
    nodes.filter(Boolean).forEach(node=>pane.appendChild(node));fragment.appendChild(pane);
  }
  host.replaceChildren(fragment);
  const nav=document.createElement('nav');nav.id='symbol-lenses';nav.className='symbol-lenses';nav.setAttribute('aria-label','심볼 분석 보기');
  nav.innerHTML=[['chart','가격·수급'],['levels','지지·저항'],['indicators','지표·방향'],['analysis','LLM·판단 원본']].map(([key,label])=>`<button class="btn mini" type="button" data-symbol-view="${key}" aria-pressed="false">${label}</button>`).join('');
  host.prepend(nav);paintSymbolView();
}
function paintSymbolView() {
  document.querySelectorAll('.symbol-pane').forEach(p=>p.hidden=p.id!=='symbol-'+symbolView);
  document.querySelectorAll('[data-symbol-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.symbolView===symbolView)));
  if(symbolView==='chart'&&lastWatch) requestAnimationFrame(()=>refreshVisibleWatchFromChart());
}
const DATA_LABELS={symbol:'심볼',as_of:'기준 시각',direction:'방향',structure:'가격 구조',momentum:'모멘텀',order_book:'호가',orderbook:'호가',derivatives:'파생상품',levels:'지지·저항',candles:'가격 봉',indicators:'지표',flow:'자금 흐름',plan:'봇 계획',data_health:'수집 상태',evidence:'판단 근거',liquidations:'청산',funding:'펀딩',open_interest:'미결제약정',price:'가격',chart:'차트',facts:'관측 사실',macro:'거시',live_bar_flow:'진행봉 수급',direction_inputs:'방향 입력'};
function catalogueBranch(key,value,path) {
  const title=DATA_LABELS[key] || key;
  if(value===null||typeof value!=='object') return `<div class="catalogue-value"><span>${esc(title)}</span><b>${value===null?'<span class="missing">미기록</span>':esc(String(value))}</b></div>`;
  const entries=Object.entries(value),count=entries.length;
  return `<details class="catalogue-branch" data-fold="catalogue:${esc(path)}"><summary>${esc(title)} <span class="note">${Array.isArray(value)?count+'행':count+'필드'}</span></summary><div>${entries.map(([k,v])=>catalogueBranch(k,v,path+'.'+k)).join('') || '<p class="missing">빈 데이터</p>'}</div></details>`;
}
async function loadObservationCatalogue() {
  const request=++catalogueRequest,symbol=curSym,tf=curTf;
  const current=()=>request===catalogueRequest&&symbol===curSym&&tf===curTf&&curPage==='observe'&&deskViews.observe==='sources';
  if(!symbol){setIfChanged('observe-inventory','<p class="missing">심볼을 선택할 수 있는 서버 유니버스가 없습니다.</p>');return;}
  try {
    const j=await deskRead(`/api/observe?symbol=${encodeURIComponent(symbol)}&tf=${encodeURIComponent(tf)}`);
    if(!current())return;
    const previous=$('catalogue-scroll')?.scrollTop ?? 0;
    setIfChanged('observe-inventory',`<section class="desk-panel"><header><h2>${esc(symbol)} 수집 데이터</h2><span class="note">현재 응답의 전체 필드 · 원천 시각은 각 항목에서 확인</span></header><div id="catalogue-scroll" class="catalogue-scroll" tabindex="0" aria-label="수집 데이터 탐색">${Object.entries(j).map(([k,v])=>catalogueBranch(k,v,k)).join('')}</div></section>`);
    restoreFolds($('observe-inventory'));$('catalogue-scroll').scrollTop=previous;
  } catch(error) {if(current())dataFail('observe-inventory','수집 데이터','loadObservationCatalogue',error.message);}
}
async function loadRejectedTrades() {
  const request=++rejectedRequest;
  try {
    const review=await deskRead('/api/rejected');
    if(request!==rejectedRequest)return;
    const labels={evaluable:'사후 측정 있음',unevaluable:'분석 불가',unmeasured:'미측정',invalid:'근거 불일치'};
    const rows=(review.rows || []).map(row=>{
      const outcomes=(row.outcomes || []).map(o=>`<section class="rejected-outcome"><div class="kv"><b>${o.horizon_kind==='immediate_root_book'?'거절 시점 체결 비용':'거절 이후 '+esc(o.horizon_seconds)+'초 모델 결과'}</b><span class="chip dim">${esc(labels[o.status] || o.status)}</span></div>
        ${o.status==='evaluable'?`<div class="cellgrid">${cell('비용 차감 손익',fmtQuote(o.net_pnl_quote))}${cell('위험 대비 손익',num(o.net_r,3)+' R')}${cell('수수료',num(o.fee_quote))}${cell('펀딩 손익',fmtQuote(o.funding_quote))}</div>`:`<p class="missing">${esc(o.reason)}</p>`}
        <p class="note">${o.economics_basis==='full_trade'?'전체 가상 거래 기준':'거절 시점 이후 증분 기준'} · 모델 ${esc(o.model_version)} · 측정 ${esc(fmtDeskTime(o.evaluated_at))}</p>
        <details data-fold="rejected-source:${esc(o.counterfactual_id)}"><summary>비용·출처 원본</summary><pre class="log">${esc(JSON.stringify(o,null,2))}</pre></details></section>`).join('');
      return `<details class="rejected-root" data-fold="rejected:${esc(row.root_id)}"><summary><span><b>${esc(row.symbol)} · ${esc(row.side==='long'?'롱':'숏')}</b><small>${esc(fmtDeskTime(row.evaluated_at))} · ${esc(row.strategy_id)}</small></span><span class="chip ${row.status==='evaluable'?'dim':'warn'}">${esc(labels[row.status] || row.status)}</span></summary><p>${(row.reasons || []).map(esc).join(' · ')}</p><div class="rejected-results">${outcomes || `<p class="missing">${row.outcomes_complete?'연결된 사후 결과가 아직 없습니다.':'사후 결과 조회가 불완전합니다.'} ${esc(row.reason || '')}</p>`}${!row.outcomes_complete&&outcomes?'<p class="missing">일부 결과만 조회됐습니다. 전체 결과로 해석하지 않습니다.</p>':''}</div></details>`;
    }).join('');
    setTradeHTML('rejected-board',`<div class="section-heading"><h2>거절한 기회는 이후 어떻게 되었나</h2><p>실제 거절 판정과 저장된 모델 결과를 연결합니다. 비용만 측정한 결과는 수익 예측으로 해석하지 않습니다.</p></div><div class="rejected-grid">`+
      deskPanel('최근 거절 '+countDisplay(review.count,'건'),rows || `<p class="missing">${review.available?'조회 범위에 확인된 거절 기록이 없습니다.':'거절 원장을 읽지 못했습니다.'} ${esc(review.reason || '')}</p>`)+
      deskPanel('결과를 읽는 기준',`<p>실제로 체결된 거래의 손익이 아닌, 당시 자료로 계산해 저장한 가상 결과입니다.</p><p>전체 거래와 거절 이후 증분, 즉시 체결 비용과 기간 추적 결과는 각각의 기준을 표시합니다.</p><p class="note">조회 ${esc(fmtDeskTime(review.as_of))} · 최근 ${countDisplay(review.limit,'건')} 범위</p>${review.truncated?'<p class="evidence-missing">조회 범위가 제한됐습니다. 표시된 기록으로 전체 거절 성과를 단정할 수 없습니다.</p>':''}${(review.errors || []).length?'<p class="missing">일부 원장의 근거를 검증하지 못했습니다.</p>':''}`,'<a href="#observe:scenarios">진입 시나리오 →</a>')+'</div>');
  } catch(error) {if(request===rejectedRequest)dataFail('rejected-board','거절 기회','loadRejectedTrades',error.message);}
}
function loadDevelopmentDesk() {
  const view=deskViews.development;
  if(view==='diagnosis') loadGrow();
  else if(view==='strategies') {loadRoster();loadLearningTradeEvidence();}
  else if(view==='policy') {loadR4Policy();loadR4Portfolio();loadGraduation();}
  else {loadTrade();loadLogs();}
}
document.addEventListener('click',event=>{
  const part=event.target.closest('[data-symbol-view]');if(part){symbolView=part.dataset.symbolView;paintSymbolView();}
  const symbol=event.target.closest('[data-observe-symbol]');if(symbol&&SYMS.includes(symbol.dataset.observeSymbol)){curSym=symbol.dataset.observeSymbol;}
  const position=event.target.closest('[data-open-position]');if(position){
    event.preventDefault();openTradeFromPage(position.dataset.openPosition);
  }
});
