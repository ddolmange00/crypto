/* Task-oriented pages. All facts are quoted from existing public Desk readers. */
let briefingRequest = 0, catalogueRequest = 0, rejectedRequest = 0;
let rejectedData = null, selectedRejectedId = null;
async function deskRead(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`조회 실패 (${r.status})`);
  return r.json();
}
function deskPanel(title, body, link = '', className = '') {
  return `<section class="desk-panel ${className}"><header><h2>${esc(title)}</h2>${link}</header><div class="desk-panel-body" data-scroll-key="${esc(title)}">${body}</div></section>`;
}
function deskLines(lines, empty = '아직 기록이 없습니다.') {
  return Array.isArray(lines) && lines.length ? lines.map(line => `<p>${esc(line)}</p>`).join('') : `<p class="missing">${esc(empty)}</p>`;
}
function evidenceSourceButton(id, label='저장 근거') {
  return typeof id==='string' && /^ev_[a-f0-9]{64}$/.test(id)?`<button type="button" class="source-link" data-evidence-source="${esc(id)}">${esc(label)}</button>`:'';
}
function renderSavedInterpretation(payload, title='저장 근거 해석') {
  const evidence=payload?.desk_evidence, interpretation=payload?.desk_interpretation;
  if(!evidence || !interpretation)return '<p class="note">저장 근거 해석 · 아직 연결된 기록이 없습니다.</p>';
  const labels={pending:'해석 대기',ready:'해석 완료',old:'이전 저장본',error:'해석 실패',persistence_error:'근거 저장 실패',unavailable:'기록 조회 불가'};
  const mismatch=interpretation.evidence_id!==evidence.evidence_id || (interpretation.result && (interpretation.result.evidence_id!==evidence.evidence_id || interpretation.result.input_digest!==evidence.input_digest));
  if(mismatch)return '<p class="evidence-missing">해석과 저장 근거의 식별자가 일치하지 않습니다.</p>';
  const result=interpretation.result || interpretation.previous, previous=!interpretation.result && !!result;
  const resultId=result?.evidence_id || evidence.evidence_id;
  const resultClock=result?.source_cutoff || result?.captured_at || (!previous?evidence.source_cutoff || evidence.captured_at:null);
  const retrospective=(result?.analysis || (!previous?evidence.analysis:null))==='retrospective';
  const findings=Array.isArray(result?.findings)?result.findings:[];
  const text=result?`<p class="interpretation-conclusion">${esc(result.summary || '')}</p><ul class="interpretation-findings">${findings.slice(0,2).map(f=>`<li>${esc(f.text || '')}</li>`).join('')}</ul>${result.caveats?`<p class="interpretation-caveat">유의 · ${esc(result.caveats)}</p>`:''}<p class="interpretation-meta">근거 ${esc(fmtDeskTime(resultClock))} · 생성 ${esc(fmtDeskTime(result.generated_at))}</p>`:'<p class="note">조회한 데이터를 보존했습니다. 이 저장본의 해석을 기다리고 있습니다.</p>';
  return `<section class="interpretation-panel"><header><h3>${esc(title)}</h3><span class="chip ${previous || interpretation.state!=='ready'?'warn':'dim'}">${esc(labels[interpretation.state] || interpretation.state)}</span></header>${previous?'<p class="evidence-missing">아래는 이전 저장본의 해석입니다. 현재 화면 수치에 대한 해석이 아닙니다.</p>':''}${retrospective?'<p class="note">사후 분석 · 당시 의사결정 근거와 구분</p>':''}${interpretation.error || evidence.error?`<p class="evidence-missing">${esc(interpretation.error || evidence.error)}</p>`:''}${text}<details class="reading-continuation" data-fold="interpretation:${esc(resultId || '')}"><summary>해석 전문·근거·모델</summary>${findings.map(f=>`<p>${esc(f.text || '')}</p><p class="note">${(f.refs || []).map(esc).join(' · ')}</p>`).join('')}<p class="note">${esc(result?.model || '모델 기록 대기')} · ${esc(result?.input_digest || evidence.input_digest || '')}</p>${evidenceSourceButton(resultId,'해석에 사용한 저장 원본 열기')}${previous?evidenceSourceButton(evidence.evidence_id,'현재 저장본 열기'):''}</details></section>`;
}
let evidenceDialogRequest=0, evidenceDialogTrigger=null;
async function openEvidenceSource(id, trigger) {
  if(!/^ev_[a-f0-9]{64}$/.test(id))return;
  let dialog=$('desk-source-dialog');
  if(!dialog){dialog=document.createElement('dialog');dialog.id='desk-source-dialog';dialog.setAttribute('aria-labelledby','desk-source-title');dialog.innerHTML='<header><h2 id="desk-source-title">저장된 해석 근거</h2><button type="button" class="btn" data-close-source>닫기</button></header><div id="desk-source-content" tabindex="0"></div>';document.body.appendChild(dialog);dialog.addEventListener('close',()=>{++evidenceDialogRequest;if(evidenceDialogTrigger?.isConnected)evidenceDialogTrigger.focus({preventScroll:true});});}
  const request=++evidenceDialogRequest;evidenceDialogTrigger=trigger;
  $('desk-source-content').textContent='저장 원본을 읽고 있습니다…';if(!dialog.open)dialog.showModal();
  try{const saved=await deskRead('/api/interpretation?evidence_id='+encodeURIComponent(id));if(request!==evidenceDialogRequest)return;
    if(!saved.available || saved.desk_evidence?.evidence_id!==id)throw new Error(saved.desk_evidence?.error || '저장 원본의 식별자를 확인하지 못했습니다.');
    $('desk-source-content').innerHTML=`<p class="note">저장 ${esc(fmtDeskTime(saved.desk_evidence.captured_at))} · ${esc(saved.desk_evidence.source_ref || '')}</p>${renderSavedInterpretation(saved)}<h3>보존된 입력 원본</h3><pre class="log">${esc(JSON.stringify(saved.raw_snapshot,null,2))}</pre>`;
  }catch(error){if(request===evidenceDialogRequest)$('desk-source-content').textContent='원본 조회 실패 · '+error.message;}
}
function positionRowsWidget(positions, available, reason = '') {
  if (!available) return `<p class="missing">보유 포지션 미확인 · ${esc(reason || '원장을 읽지 못했습니다.')}</p>`;
  if (!positions.length) return '<p class="empty-row">보유 포지션 없음 <a href="#observe:scenarios">진입 대기 시나리오 →</a></p>';
  return `<div class="position-table-wrap" tabindex="0" aria-label="보유 포지션"><table class="position-table"><thead><tr><th>심볼 · 방향</th><th>진입가</th><th>현재가</th><th>스톱</th><th>미실현 손익</th><th>보유</th><th>최근 판단</th></tr></thead><tbody>${positions.map(p=>`<tr><td><a href="#trading:history" data-open-position="${esc(p.position_id)}"><b>${esc(p.symbol)}</b> <span class="sub">${esc(p.direction)}</span></a></td><td>${num(p.entry_price,4)}</td><td>${num(p.mark_price,4)}</td><td>${num(p.stop_loss,4)}</td><td>${fmtQuote(p.unrealized_pnl_usdt)}</td><td>${isNum(p.hold_min)?Math.round(p.hold_min)+'분':MISSING_DISPLAY}</td><td><details class="row-reason"><summary>${esc(p.last_manage_reason || p.plan_brief || '판단 미기록')}</summary><p>${esc(p.last_manage_reason || p.plan_brief || '판단 미기록')}</p><a href="#trading:history" data-open-position="${esc(p.position_id)}">당시 근거·체결 보기 →</a></details></td></tr>`).join('')}</tbody></table></div>`;
}
function briefingReading(brief) {
  const ai=brief?.ai;
  if (!ai?.thesis) return `<p class="missing">${esc(ai?.blank_reason || '시장 해석이 아직 생성되지 않았습니다.')}</p>`;
  return `<div class="ai-interpretation"><p class="interpretation-conclusion"><span class="chip ${ai.stale?'warn':'dim'}">${ai.stale?'이전 해석':'LLM 해석'}</span> ${esc(ai.thesis)}</p><dl class="reading-lines">${[["시장",ai.crypto_state],["대응",ai.tactical_plan],["위험",ai.risk_watch]].filter(([,v])=>v).map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl><details data-fold="briefing-reading-source"><summary>해석 원문·근거 시각</summary>${deskLines([ai.structure_read,ai.catalyst_watch].filter(Boolean))}<p class="note">근거 ${esc(fmtDeskTime(ai.evidence_as_of))} · 생성 ${esc(fmtDeskTime(ai.generated_at))} · ${esc(ai.model || '')}</p><p class="note">${esc(ai.input_digest || '')}</p><pre class="log">${esc(JSON.stringify(ai.evidence_ids || [],null,2))}</pre></details></div>`;
}
async function loadBriefingDesk() {
  const request=++briefingRequest;
  const results=await Promise.allSettled(['/api/trade','/api/markets','/api/briefing','/api/overview'].map(deskRead));
  if(request!==briefingRequest || curPage!=='briefing') return;
  const [trade,markets,brief,overview]=results.map(r=>r.status==='fulfilled'?r.value:null);
  const errors=results.map((r,i)=>r.status==='rejected'?['매매 원장','시장','브리핑','성과'][i]+': '+r.reason.message:null).filter(Boolean);
  const perf=trade?.performance || {}, account=overview?.account || {}, positions=trade?.open_positions || [];
  const positionsAvailable=trade?.positions_available===true;
  const today=trade?.today || {}, marketView=trade?.market_view || {}, dv=brief?.desk_view || {};
  setIfChanged('briefing-summary',cell('오늘 실현 손익',fmtQuoteWithPct(perf.today_realized,perf.seed),true)+
    cell('현금잔고',num(account.balance))+cell('보유 포지션',positionsAvailable?positions.length+'건':MISSING_DISPLAY)+
    cell('오늘 체결',countDisplay(today.fills,'건')));
  const marketRows=(markets?.crypto || []).map(c=>`<tr><td><a href="#observe:symbol" data-observe-symbol="${esc(c.symbol.endsWith('USDT')?c.symbol:c.symbol+'USDT')}">${esc(c.symbol)}</a></td><td>${num(c.last,Number(c.last)>=100?2:4)}</td><td>${pct(c.change_pct)}</td></tr>`).join('');
  const marketBody=`<div class="brief-market-verdict"><b>${esc(marketView.bias_kr || '시장 방향 미확인')}</b></div>`+
    (marketRows?`<table><thead><tr><th>심볼</th><th>가격</th><th>24시간</th></tr></thead><tbody>${marketRows}</tbody></table>`:'<p class="missing">시장 시세를 읽지 못했습니다.</p>');
  const events=(markets?.calendar || []).filter(e=>isNum(e.d_days)&&e.d_days>=0).sort((a,b)=>Date.parse(a.at_utc)-Date.parse(b.at_utc));
  const eventBody=events.length?`<div class="agenda-list">${events.map(e=>`<div class="agenda-row"><time>${timeAxisText(e.time_axis)}</time><b>${esc(e.label)}</b><span class="chip ${e.d_days<=1?'warn':'dim'}">${e.d_days<=1?'오늘·내일':'D-'+Math.floor(e.d_days)}</span></div>`).join('')}</div>`:'<p class="missing">예정된 등록 일정이 없습니다.</p>';
  const positionBody=positionRowsWidget(positions,positionsAvailable,trade?.positions_reason);
  setTradeHTML('briefing-board',(errors.length?`<p class="evidence-missing briefing-errors">${errors.map(esc).join(' · ')}</p>`:'')+
    deskPanel('시장 시세',marketBody,'<a href="#observe:symbol">종합 관측 →</a>','brief-market')+
    deskPanel('시장 해석',brief?.desk_evidence?renderSavedInterpretation(brief,'보존한 시장 데이터 해석'):briefingReading(brief),'<a href="#observe:context:today">시장 맥락 →</a>','brief-reading')+
    deskPanel('가까운 일정',eventBody,'<a href="#observe:context:macro">전체 일정 →</a>','brief-events')+
    deskPanel('보유 포지션',positionBody,'<a href="#trading:performance">운용·성과 →</a>','brief-positions'));
  $('briefing-asof').textContent='오늘 '+(brief?.kst_day || fmtDeskTime(new Date(),{dateOnly:true}))+' · KST';
}

function loadObservationDesk() {
  $('sym-tabs').hidden=!['symbol','sources'].includes(deskViews.observe);
  if(deskViews.observe==='symbol') loadWatch(true);
  else if(deskViews.observe==='context') loadBrief();
  else if(deskViews.observe==='scenarios') loadOpportunityDecision();
  else { symTabs(); loadObservationCatalogue(); }
}
function configureWatchPanels() {
  const host=$('watch-main'); if(!host || host.querySelector('.observation-terminal'))return;
  const chart=host.querySelector('.watch-chart-main'), live=host.querySelector('.watch-live-stack');
  const levels=[...host.querySelectorAll(':scope > .watch-zone-split')];
  const archives=[...host.querySelectorAll(':scope > details')];
  const terminal=document.createElement('div');terminal.className='observation-terminal';
  const main=document.createElement('section');main.className='observation-chart';main.setAttribute('aria-label','가격·수급 관측');
  if(chart)main.appendChild(chart);
  const rail=document.createElement('aside');rail.className='observation-evidence';rail.setAttribute('aria-label','관련 가격대와 해석');
  [$('side-direction'),$('side-levelmap')].filter(Boolean).forEach(node=>rail.appendChild(node));
  const interpretation=document.createElement('div');interpretation.id='observe-interpretation';rail.appendChild(interpretation);
  const ai=$('side-ai')?.closest('details');
  if(ai){ai.open=false;ai.querySelector('summary').textContent='별도 방향 설명 · 다른 입력 시점';rail.appendChild(ai);}
  terminal.append(main,rail);
  const indicators=document.createElement('section');indicators.className='observation-indicators';
  if($('side-dirpanel'))indicators.appendChild($('side-dirpanel'));
  const marketDepth=document.createElement('details');marketDepth.className='watch-fold';marketDepth.dataset.fold='observe-depth';
  marketDepth.innerHTML='<summary>호가·현재봉 수급 상세</summary>';if(live)marketDepth.appendChild(live);
  const levelDetails=document.createElement('details');levelDetails.className='watch-fold';levelDetails.dataset.fold='observe-level-details';
  levelDetails.innerHTML='<summary>구조·단기 구간 전체 근거</summary>';levels.forEach(node=>levelDetails.appendChild(node));
  const fragment=document.createDocumentFragment();fragment.append(terminal,indicators,marketDepth,levelDetails);
  archives.filter(node=>node!==ai).forEach(node=>fragment.appendChild(node));
  host.replaceChildren(fragment);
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
function paintRejectedTrades() {
    const review=rejectedData; if(!review)return;
    const labels={evaluable:'사후 측정 있음',unevaluable:'분석 불가',unmeasured:'미측정',invalid:'근거 불일치'};
    const rows=(review.rows || []).map(row=>`<tr class="${selectedRejectedId===row.root_id?'trade-selected':''}"><td><button class="row-select" type="button" data-rejected-id="${esc(row.root_id)}" aria-pressed="${selectedRejectedId===row.root_id}" aria-controls="rejected-detail"><b>${esc(row.symbol)}</b> ${esc(row.side==='long'?'롱':row.side==='short'?'숏':row.side)}</button></td><td>${esc(fmtDeskTime(row.evaluated_at))}</td><td><span class="table-reason" title="${esc((row.reasons || []).join(' · '))}">${(row.reasons || []).map(esc).join(' · ')}</span></td><td>${esc(labels[row.status] || row.status)}</td></tr>`).join('');
    const selected=(review.rows || []).find(row=>row.root_id===selectedRejectedId);
    const detail=selected?(()=>{ const row=selected;
      const outcomes=(row.outcomes || []).map(o=>`<section class="rejected-outcome"><div class="kv"><b>${o.horizon_kind==='immediate_root_book'?'거절 시점 체결 비용':'거절 이후 '+esc(o.horizon_seconds)+'초 모델 결과'}</b><span class="chip dim">${esc(labels[o.status] || o.status)}</span></div>
        ${o.status==='evaluable'?`<div class="cellgrid">${cell('비용 차감 손익',fmtQuote(o.net_pnl_quote))}${cell('위험 대비 손익',num(o.net_r,3)+' R')}${cell('수수료',num(o.fee_quote))}${cell('펀딩 손익',fmtQuote(o.funding_quote))}</div>`:`<p class="missing">${esc(o.reason)}</p>`}
        <p class="note">${o.economics_basis==='full_trade'?'전체 가상 거래 기준':'거절 시점 이후 증분 기준'} · 모델 ${esc(o.model_version)} · 측정 ${esc(fmtDeskTime(o.evaluated_at))}</p>
        <details data-fold="rejected-source:${esc(o.counterfactual_id)}"><summary>비용·출처 원본</summary><pre class="log">${esc(JSON.stringify(o,null,2))}</pre></details></section>`).join('');
      return `<div class="rejected-root"><h3>${esc(row.symbol)} · ${esc(row.side)} <span class="note">${esc(fmtDeskTime(row.evaluated_at))}</span></h3><p class="note">${esc(row.strategy_id)} · ${esc(row.root_id)}</p><h4>당시 거절 이유</h4><p>${(row.reasons || []).map(esc).join(' · ')}</p><div class="rejected-results">${outcomes || `<p class="missing">${row.outcomes_complete?'연결된 사후 결과가 아직 없습니다.':'사후 결과 조회가 불완전합니다.'} ${esc(row.reason || '')}</p>`}${!row.outcomes_complete&&outcomes?'<p class="missing">일부 결과만 조회됐습니다. 전체 결과로 해석하지 않습니다.</p>':''}</div></div>`;
    })():'<p class="missing">왼쪽 거절 기록을 선택하면 당시 이유와 저장된 사후 결과를 확인할 수 있습니다.</p>';
    setTradeHTML('rejected-board',`<div class="section-heading inline-heading"><h2>거절 판단의 사후 검증</h2><span class="note">실제 체결 아님 · 저장된 모델 결과</span></div><div class="rejected-grid">`+
      deskPanel('거절 기록 '+countDisplay(review.count,'건'),rows?`<div class="rejected-list-scroll" tabindex="0" aria-label="거절 기록 목록" data-scroll-key="rejected-list"><table><thead><tr><th>심볼·방향</th><th>판정 시각</th><th>거절 이유</th><th>측정</th></tr></thead><tbody>${rows}</tbody></table></div>`:`<p class="missing">${review.available?'조회 범위에 확인된 거절 기록이 없습니다.':'거절 원장을 읽지 못했습니다.'} ${esc(review.reason || '')}</p>`)+
      `<section id="rejected-detail" class="desk-panel" aria-label="선택한 거절 근거"><header><h2>거절 근거 → 사후 결과</h2><a href="#observe:scenarios">진입 시나리오 →</a></header><div class="desk-panel-body" data-scroll-key="rejected-detail:${esc(selectedRejectedId || '')}">${detail}</div></section></div><details class="rejected-method" data-fold="rejected-method"><summary>측정 기준·조회 범위</summary><p>전체 가상 거래와 거절 이후 증분, 즉시 체결 비용과 기간 추적 결과를 구분합니다. 비용 측정값을 수익 예측으로 해석하지 않습니다.</p><p class="note">조회 ${esc(fmtDeskTime(review.as_of))} · 최근 ${countDisplay(review.limit,'건')} 범위</p></details>${review.truncated?'<p class="evidence-missing">조회 범위가 제한됐습니다. 전체 거절 성과가 아닙니다.</p>':''}${(review.errors || []).length?'<p class="missing">일부 원장의 근거를 검증하지 못했습니다.</p>':''}`);
}
async function loadRejectedTrades() {
  const request=++rejectedRequest;
  try {
    const review=await deskRead('/api/rejected');
    if(request!==rejectedRequest || curPage!=='trading' || deskViews.trading!=='rejected')return;
    rejectedData=review;
    if(!selectedRejectedId && review.rows?.length)selectedRejectedId=review.rows[0].root_id;
    paintRejectedTrades();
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
  const source=event.target.closest('[data-evidence-source]');if(source)openEvidenceSource(source.dataset.evidenceSource,source);
  if(event.target.closest('[data-close-source]'))$('desk-source-dialog')?.close();
  const rejection=event.target.closest('[data-rejected-id]');if(rejection){selectedRejectedId=rejection.dataset.rejectedId;paintRejectedTrades();document.querySelector(`[data-rejected-id="${CSS.escape(selectedRejectedId)}"]`)?.focus({preventScroll:true});}
  const symbol=event.target.closest('[data-observe-symbol]');if(symbol&&SYMS.includes(symbol.dataset.observeSymbol)){curSym=symbol.dataset.observeSymbol;}
  const position=event.target.closest('[data-open-position]');if(position){
    event.preventDefault();openTradeFromPage(position.dataset.openPosition);
  }
});
