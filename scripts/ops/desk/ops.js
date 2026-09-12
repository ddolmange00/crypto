let selectedTradeId = null;
let tradeJournalRequest = 0;
let tradeJournalData = null;
let tradeEvidenceTab = 'decision';
let tradeListScroll = 0;
const tradePageSize = 10;
let tradePage = 0, tradeAsOf = null, tradePageRequest = 0, tradePagePending = false;
let tradePageData = null, tradePageError = '', tradeOpenPositions = [];
let tradeLoadRequest = 0, perfLoadRequest = 0, recentAnalysisRequest = 0;
const tradeHTML = new WeakMap();
const tradeEvidenceScroll = new Map();

function tradingView() {
  if (typeof activeTradingView === 'function') return activeTradingView();
  for (const view of ['performance', 'history', 'rejected']) {
    const pane = $('trade-' + view);
    if (pane && !pane.hidden && pane.style.display !== 'none') return view;
  }
  return 'performance';
}
// A poll may change values, but must not move the reader or replace keyboard focus.
function setTradeHTML(id, html) {
  const host = $(id);
  if (!host || tradeHTML.get(host) === html) return;
  const active = document.activeElement, focused = host.contains(active);
  const folds = new Map([...host.querySelectorAll('details[data-fold]')].map(d => [d.dataset.fold, d.open]));
  const scrolls = [host, ...host.querySelectorAll('[data-scroll-key], .xscroll, pre')].map((el, index) => ({
    key: el.dataset.scrollKey, index, top: el.scrollTop, left: el.scrollLeft,
  }));
  const focus = focused ? {id:active.id, position:active.dataset.positionId,
    fold:active.matches('summary') ? active.closest('details')?.dataset.fold : null,
    control:['data-journal-page','data-journal-open','data-journal-refresh','data-journal-retry','data-trade-copy','data-trade-back','data-trade-retry']
      .find(key => active.hasAttribute(key))} : null;
  const controlValue = focus?.control ? active.getAttribute(focus.control) : null;
  host.innerHTML = html;
  tradeHTML.set(host, html);
  restoreFolds(host);
  host.querySelectorAll('details[data-fold]').forEach(d => {
    if (folds.has(d.dataset.fold)) d.open = folds.get(d.dataset.fold);
  });
  const candidates = [...host.querySelectorAll('button, a, summary, [tabindex]')];
  const next = focus && candidates.find(el => focus.id ? el.id === focus.id
    : focus.position ? el.dataset.positionId === focus.position
    : focus.fold ? el.matches('summary') && el.closest('details')?.dataset.fold === focus.fold
    : focus.control ? el.getAttribute(focus.control) === controlValue : false);
  if (next && !next.disabled) next.focus({preventScroll:true});
  const updated = [host, ...host.querySelectorAll('[data-scroll-key], .xscroll, pre')];
  scrolls.forEach(saved => {
    const el = saved.key ? updated.find(x => x.dataset.scrollKey === saved.key) : updated[saved.index];
    if (el) { el.scrollTop = saved.top; el.scrollLeft = saved.left; }
  });
}

function resetTradeEvidence(positionId) {
  if (positionId === selectedTradeId) return;
  if (selectedTradeId) for (const key of foldState.keys()) {
    if (key.startsWith(selectedTradeId + ':')) foldState.delete(key);
  }
  ++tradeJournalRequest;
  selectedTradeId = positionId;
  tradeJournalData = null;
  tradeEvidenceTab = 'decision';
  tradeEvidenceScroll.clear();
  const panel = $('trade-evidence');
  if (panel) { panel.innerHTML = ''; panel.scrollTop = 0; tradeHTML.delete(panel); }
}

function tradeText(value, missing = '미기록') {
  if (value == null || value === '') return `<span class="evidence-missing">${esc(missing)}</span>`;
  if (Array.isArray(value)) return value.length ? value.map(x => tradeText(x)).join(' · ') : `<span class="evidence-missing">${esc(missing)}</span>`;
  if (typeof value === 'object') return esc(JSON.stringify(value));
  return esc(typeof value === 'boolean' ? (value ? '예' : '아니오') : String(value));
}
function tradeButton(p) {
  const side = {long:'롱',short:'숏',LONG:'롱',SHORT:'숏'}[p.side] || '방향 미기록';
  const shortId = String(p.position_id).replace(/^scenario-/, '').slice(0,12);
  return `<button type="button" data-position-id="${esc(p.position_id)}" aria-controls="trade-evidence" aria-pressed="${p.position_id === selectedTradeId}" title="진입 ${esc(fmtDeskTime(p.opened_at))} · ${esc(p.position_id)}">${esc(p.symbol || '심볼 미기록')} <span class="sub">${esc(side)}</span> <small class="trade-row-id">#${esc(shortId.slice(0,8))}</small></button>`;
}
function syncTradeSelection() {
  document.querySelectorAll('#pg-trading button[data-position-id]').forEach(button => {
    const active = button.dataset.positionId === selectedTradeId;
    button.setAttribute('aria-pressed', String(active));
    button.closest('tr')?.classList.toggle('trade-selected', active);
  });
}
function updateTradeJournal() {
  const journal = tradePageData, rows = journal?.closed_positions || [];
  const incomplete = journal && (journal.has_next == null || !journal.scan_complete || !journal.page_complete);
  const total = Number.isInteger(journal?.total_closed) ? ` · 전체 ${journal.total_closed}건` : '';
  const range = rows.length ? `${tradePage * tradePageSize + 1}–${tradePage * tradePageSize + rows.length}건` : '0건';
  setTradeHTML('trade-journal-list', `<div class="card"><h3>종결 거래 <span class="note">${range}${total} · 페이지당 10건</span></h3>` +
    (tradePageError ? `<p class="evidence-missing" role="status">${esc(tradePageError)}${rows.length ? ' · 마지막 조회 기록을 유지합니다.' : ''}</p>` : '') +
    (rows.length
      ? `<div class="xscroll"><table class="journal-table"><tr><th>거래</th><th>청산 이유</th><th>실현 손익</th><th>종결 시각</th></tr>` + rows.map(p =>
        `<tr class="${p.position_id === selectedTradeId ? 'trade-selected' : ''}"><td>${tradeButton(p)}</td><td><span class="table-reason" title="${esc(p.exit_reason_label || p.exit_reason || '청산 이유 미기록')}">${tradeText(p.exit_reason_label || p.exit_reason, '청산 이유 미기록')}</span></td><td>${isNum(p.realized_net_pnl) ? fmtQuote(p.realized_net_pnl) : tradeText(null, '손익 미기록')}</td><td><time class="trade-row-time">${esc(fmtDeskTime(p.closed_at))}</time></td></tr>`).join('') + `</table></div>`
      : `<p class="evidence-empty">${tradePagePending ? '거래 목록을 읽고 있습니다…' : incomplete ? '조회가 끝나지 않아 이 페이지의 거래를 아직 확정하지 못했습니다.' : tradePageError ? '다시 읽기로 조회를 재시도합니다.' : '이 조회 시점에 종결 거래가 없습니다.'}</p>`) +
    (incomplete ? `<p class="evidence-missing" role="status">조회 미완료 · 마지막 페이지 여부 미확인${journal.reason ? ' · ' + esc(journal.reason) : ''}</p>` : '') +
    `<nav class="journal-pagination" aria-label="종결 거래 페이지"><button type="button" class="btn" data-journal-page="previous" ${tradePage === 0 || tradePagePending ? 'disabled' : ''} aria-label="이전 거래 페이지">← 이전</button>` +
    `<span role="status" aria-live="polite">${tradePage + 1}페이지${tradePagePending ? ' · 읽는 중' : ''}</span>` +
    `<button type="button" class="btn" data-journal-page="next" ${tradePagePending || journal?.has_next !== true || !tradeAsOf ? 'disabled' : ''} aria-label="다음 거래 페이지">다음 →</button></nav>` +
    `<div class="journal-actions"><button type="button" class="btn mini" data-journal-refresh>최신 목록 새로고침</button>` +
    (incomplete || tradePageError ? '<button type="button" class="btn mini" data-journal-retry>같은 시점 다시 읽기</button>' : '') + `</div>` +
    (tradeAsOf ? `<p class="evidence-meta">조회 기준 ${esc(fmtDeskTime(tradeAsOf))} · 새로고침 전까지 유지</p>` : '') + `</div>`);
  syncTradeSelection();
}
async function loadTradePage({page = tradePage, refresh = false, user = false} = {}) {
  if (tradePagePending && !user && !refresh) return;
  if (!Number.isInteger(page) || page < 0 || (page > 0 && !tradeAsOf)) return;
  const changed = refresh || page !== tradePage;
  const arrowFocus = user ? document.activeElement?.dataset.journalPage : null;
  if (refresh) { page = 0; tradeAsOf = null; }
  if (changed) tradePageData = null;
  tradePage = page;
  const request = ++tradePageRequest, asOf = tradeAsOf;
  tradePagePending = true;
  tradePageError = '';
  // An ordinary poll retains the DOM, including a focused arrow or open row fold.
  if (changed || !tradePageData) updateTradeJournal();
  try {
    const response = await fetch(`/api/trade/journal?page=${page}&page_size=${tradePageSize}${asOf ? '&as_of=' + encodeURIComponent(asOf) : ''}`);
    if (!response.ok) throw new Error('거래 목록 조회 실패');
    const j = await response.json();
    if (request !== tradePageRequest) return;
    if (!j.available) throw new Error(j.reason || '거래 목록을 읽지 못했습니다.');
    if (j.page !== page || j.page_size !== tradePageSize || !j.as_of || !Number.isFinite(Date.parse(j.as_of)) ||
        (asOf && Date.parse(j.as_of) !== Date.parse(asOf)) || !Array.isArray(j.closed_positions) || j.closed_positions.length > tradePageSize) {
      throw new Error('거래 페이지 응답의 시점·범위를 확인하지 못했습니다.');
    }
    tradeAsOf = asOf || j.as_of;
    tradePageData = j;
    if (!selectedTradeId) resetTradeEvidence(tradeOpenPositions.find(p => p.position_id)?.position_id || j.closed_positions[0]?.position_id || null);
  } catch (error) {
    if (request !== tradePageRequest) return;
    tradePageError = error.message;
  } finally {
    if (request === tradePageRequest) {
      tradePagePending = false; updateTradeJournal();
      if (arrowFocus && (document.activeElement === document.body || $('trade-journal-list')?.contains(document.activeElement))) {
        const arrows = [...document.querySelectorAll('[data-journal-page]')];
        (arrows.find(b => b.dataset.journalPage === arrowFocus && !b.disabled) || arrows.find(b => !b.disabled))?.focus({preventScroll:true});
      }
    }
  }
  if (request !== tradePageRequest) return;
  if (selectedTradeId) await loadTradeEvidence();
  else setTradeHTML('trade-evidence', '<div class="evidence-empty"><h3>거래의 판단 흐름</h3><p>보유 포지션이나 종결 거래를 선택하면 최초 계획과 이후 판단을 함께 볼 수 있습니다.</p></div>');
}
async function selectTrade(positionId) {
  if (!positionId) return;
  if ($('pg-trading')) tradeListScroll = $('pg-trading').scrollTop;
  resetTradeEvidence(positionId);
  document.body.classList.add('trade-detail-open');
  syncTradeSelection();
  if (window.matchMedia('(max-width: 760px)').matches) $('trade-evidence')?.scrollIntoView({block:'start'});
  await loadTradeEvidence({focus:true});
}
function openTradeFromPage(positionId) {
  resetTradeEvidence(positionId);
  deskViews.trading='history';
  if(location.hash!=='#trading:history')history.pushState(null,'','#trading:history');
  go('trading',true);
  return selectTrade(positionId);
}
async function loadTradeEvidence({focus = false} = {}) {
  const id = selectedTradeId, request = ++tradeJournalRequest;
  if (!id) return;
  if (!tradeJournalData) setTradeHTML('trade-evidence', '<button type="button" class="evidence-back btn" data-trade-back>거래 목록으로</button><p role="status" class="evidence-empty">거래 근거를 읽고 있습니다…</p>');
  try {
    const response = await fetch('/api/trade/journal?position_id=' + encodeURIComponent(id));
    if (!response.ok) throw new Error('거래 근거 조회 실패');
    const payload = await response.json();
    if (request !== tradeJournalRequest || id !== selectedTradeId) return;
    if (!payload.available) throw new Error(payload.reason || '거래 근거를 읽지 못했습니다.');
    if (payload.position?.position_id !== id) throw new Error('선택한 거래와 응답 식별자가 다릅니다.');
    tradeJournalData = payload;
    paintTradeEvidence();
    if (focus && document.body.classList.contains('trade-detail-open')) $('trade-evidence-heading')?.focus({preventScroll:true});
  } catch (error) {
    if (request !== tradeJournalRequest || id !== selectedTradeId) return;
    tradeJournalData = null;
    setTradeHTML('trade-evidence', `<button type="button" class="evidence-back btn" data-trade-back>거래 목록으로</button><div class="evidence-empty" role="status"><h3>근거를 불러오지 못했습니다</h3><p>${esc(error.message)}</p><button type="button" class="btn" data-trade-retry>다시 읽기</button></div>`);
  }
}
function evidenceRows(rows) {
  return `<dl class="evidence-grid">${rows.map(([label,value]) => `<dt>${esc(label)}</dt><dd>${value}</dd>`).join('')}</dl>`;
}
function evidenceRaw(value, key, label = '기록 원문·출처 펼치기') {
  return `<details class="evidence-raw" data-fold="${esc(selectedTradeId)}:${esc(key)}"><summary>${esc(label)}</summary><pre>${esc(JSON.stringify(value, null, 2))}</pre></details>`;
}
function evidenceEvent(event, index) {
  const kind = {entry:'진입 체결',add:'추가 진입 체결',manage:'관리 판단',exit:'청산 체결'}[event.kind] || '거래 기록';
  const title = event.kind === 'manage' ? event.action_label || event.action || kind : kind;
  const reason = [event.situation_label || event.situation, event.reason_label || event.reason].filter(Boolean);
  const params = [isNum(event.price) ? '체결가 ' + num(event.price,4) : '', isNum(event.quantity) ? '수량 ' + num(event.quantity,6) : '',
    isNum(event.stop_price) ? '스톱 ' + num(event.stop_price,4) : '', event.full_close === true ? '전량' : event.full_close === false ? '일부 수량' : ''].filter(Boolean);
  return `<li class="evidence-event"><div class="evidence-meta">${esc(fmtDeskTime(event.at))}</div><b>${esc(title)}</b>` +
    `<p>${reason.length ? esc([...new Set(reason)].join(' · ')) : tradeText(null, '판단 이유 미기록')}</p>` +
    (params.length ? `<p class="evidence-meta">${params.join(' · ')}</p>` : '') +
    (event.kind === 'manage' && event.context_status !== 'complete' && event.context_status !== 'available' ? `<p class="evidence-missing">당시 상세 입력 ${esc(event.context_status || '미기록')}</p>` : '') +
    (event.kind === 'exit' && event.reason === 'protective_stop' && event.context_status !== 'available'
      ? '<p class="evidence-meta">보호 주문 기준 체결 · 직전 관리 판단과 인과 연결 미확인</p>' : '') +
    evidenceRaw(event, 'event-' + (event.event_id || index), '판단 기록·입력·출처') + `</li>`;
}
function evidenceTimeline(events, offset = 0) {
  const pieces = [];
  for (let i = 0; i < events.length;) {
    const event = events[i];
    let end = i + 1;
    if (event.kind === 'manage' && event.action === 'hold') {
      while (end < events.length && events[end].kind === 'manage' && events[end].action === 'hold' &&
        events[end].reason === event.reason && events[end].situation === event.situation) end++;
    }
    if (end - i > 1) {
      pieces.push(`<li class="evidence-event"><details data-fold="${esc(selectedTradeId)}:hold-${esc(event.event_id || offset+i)}"><summary>보유 판단 ${end-i}회 · ${esc(fmtDeskTime(event.at,{timeOnly:true}))}–${esc(fmtDeskTime(events[end-1].at,{timeOnly:true}))}</summary><p class="evidence-meta">같은 액션·상황·사유로 묶었습니다. 각 시점의 입력은 개별 기록에서 확인합니다.</p><ol class="evidence-timeline">${events.slice(i,end).map((e,n) => evidenceEvent(e,offset+i+n)).join('')}</ol></details></li>`);
    } else pieces.push(evidenceEvent(event,offset+i));
    i = end;
  }
  return `<ol class="evidence-timeline">${pieces.join('')}</ol>`;
}
function paintTradeEvidence() {
  const j = tradeJournalData;
  if (!j) return;
  const p = j.position, entry = j.original_entry || {}, thesis = entry.thesis || {}, trigger = entry.trigger || {};
  const invalidation = entry.invalidation || {}, risk = entry.risk || {}, current = j.current_geometry || {};
  const side = {long:'롱',short:'숏',LONG:'롱',SHORT:'숏'}[p.side] || '방향 미기록';
  const state = {open:'보유 중',closed:'종결',unknown:'상태 미확인'}[p.state] || '상태 미확인';
  const band = value => value ? `${num(value.low,4)} – ${num(value.high,4)}` : tradeText(null);
  const targets = (entry.targets || []).map(t => `${band(t.band)}${isNum(t.exit_frac) ? ' · ' + num(t.exit_frac * 100,0) + '%' : ''}${t.anchor_id ? ' · ' + esc(t.anchor_id) : ''}`).join('<br>') || tradeText(null, '원래 목표 미기록');
  const summary = p.state === 'closed' ? p.exit_reason_label || p.exit_reason || '청산 이유 미기록'
    : p.latest_manage_reason_label || p.latest_manage_reason || '최근 관리 이유 미기록';
  const lastManage = (j.events || []).filter(e => e.kind === 'manage').at(-1);
  const facts = trigger.facts || {};
  const triggerLabels = {trigger_event:'진입 사건',trigger_confirmation:'확인 규칙',trigger_timeframe:'기준 시간봉'};
  const factRows = Object.entries(facts).map(([key,value]) => [triggerLabels[key] || key,tradeText(value)]);
  const details = evidenceRows([
    ['원래 진입 구간',band(entry.entry_band)],
    ['무효화 경계',num(invalidation.boundary,4)],
    ['무효화 확인 규칙',tradeText(invalidation.observation_rule)],
    ['최초 승인 스톱',num(risk.armed_stop,4)],
    ['원래 목표',targets],
    ['현재 스톱 / 목표1',`${num(current.stop_loss,4)} / ${num(current.take_profit_1,4)}`],
    ['진입 확인 시각',esc(fmtDeskTime(trigger.observed_at))],
  ]);
  const issues = [...(j.missing || []), ...(j.errors || [])];
  const missing = issues.map(x => `<li>${esc(x.reason || x.code || '기록 미확인')}</li>`).join('');
  const events = j.events || [], older = events.length > 12 ? events.slice(0,-12) : [];
  const history = (older.length ? `<details class="evidence-raw" data-fold="${esc(selectedTradeId)}:older-events"><summary>이전 진입·판단·체결 ${older.length}건</summary>${evidenceTimeline(older)}</details>` : '') +
    evidenceTimeline(older.length ? events.slice(-12) : events, older.length);
  const decision = `<section><h4>왜 진입했는가</h4><p class="evidence-summary">${tradeText(thesis.claim || p.entry_reason, '원래 진입 논지가 남아 있지 않습니다.')}</p>` +
    (entry.clock_quality === 'sealed' ? '<p class="evidence-meta">진입 시점에 보존한 원본 · 변경 불가</p>' : '') +
    (entry.clock_quality === 'legacy_unverified' ? '<p class="evidence-missing">기존 원본을 조회했습니다. 당시 저장 시각은 검증되지 않았습니다.</p>' : '') +
    (entry.reason ? `<p class="evidence-missing">${esc(entry.reason)}</p>` : '') + details +
    `<h4>당시 진입 확인</h4>${factRows.length ? evidenceRows(factRows) : '<p class="evidence-missing">트리거 상세 미기록</p>'}` +
    `<details data-fold="${esc(selectedTradeId)}:thesis"><summary>성립 조건·반대 근거·예상 경로</summary>${evidenceRows([
      ['성립 조건',tradeText(thesis.eligibility_conditions)],['결격 조건',tradeText(thesis.disqualifiers)],
      ['예상 경로',tradeText(thesis.expected_path)],['근거 참조',tradeText(thesis.evidence_refs)],
    ])}</details></section>`;
  const timeline = `<section><h4>진입 이후의 판단과 체결</h4>` +
    `<p class="evidence-meta">판단은 체결과 구분합니다. 보호주문 청산을 직전 관리 판단의 결과로 추정하지 않습니다.</p>` +
    (events.length ? history : '<p class="evidence-missing">시간순 기록 미기록</p>') + `</section>`;
  const review = j.retrospective || {};
  const retrospective = `<section><h4>사후 복기</h4><p class="evidence-meta">청산 이후의 평가입니다. 진입·청산 당시 판단의 근거가 아닙니다.</p>` +
    (review.available ? evidenceRows([['복기 시각',esc(fmtDeskTime(review.reviewed_at))],['판정',tradeText(review.verdict)],['분류',tradeText(review.regret_kind)]]) + evidenceRaw(review,'review','복기 기록 펼치기')
      : `<p class="evidence-missing">${esc(review.reason || '아직 평가되지 않았습니다.')}</p>`) + `</section>`;
  const tabs = [['decision','당시 결정'],['timeline','판단·체결'],['review','사후 복기']];
  setTradeHTML('trade-evidence', `<button type="button" class="evidence-back btn" data-trade-back>거래 목록으로</button>` +
    `<div class="evidence-heading"><div><span class="evidence-meta">${esc(state)} · ${esc(side)}</span><h3 id="trade-evidence-heading" tabindex="-1">${esc(p.symbol || '거래')} · 판단 근거</h3></div></div>` +
    `<p class="evidence-summary">${p.state === 'closed' ? '청산 이유' : '최근 관리 이유'} · ${esc(summary)}</p>` +
    (lastManage ? `<p class="evidence-meta">최근 판단 ${esc(lastManage.action_label || lastManage.action)} · ${esc(fmtDeskTime(lastManage.at))}</p>` : '') +
    `<p class="evidence-meta">${esc(fmtDeskTime(p.opened_at))} 진입${p.closed_at ? ' → ' + esc(fmtDeskTime(p.closed_at)) + ' 종결' : ''}</p>` +
    `<p class="evidence-source">거래 ID ${esc(p.position_id)}${p.strategy_id ? ' · ' + esc(p.strategy_id) : ''} <button type="button" class="btn mini" data-trade-copy>전체 ID 복사</button></p>` +
    (j.truncated ? '<p class="evidence-missing">조회 상한에 도달해 일부 기록만 표시합니다.</p>' : '') +
    `<div class="evidence-tabs" role="tablist" aria-label="거래 근거 구분">${tabs.map(([key,label]) => `<button type="button" role="tab" id="trade-tab-${key}" aria-controls="trade-evidence-content" data-evidence-tab="${key}" aria-selected="${tradeEvidenceTab === key}" tabindex="${tradeEvidenceTab === key ? 0 : -1}">${label}</button>`).join('')}</div>` +
    `<div id="trade-evidence-content" class="evidence-scroll" data-scroll-key="evidence-${tradeEvidenceTab}" role="tabpanel" tabindex="0" aria-labelledby="trade-tab-${tradeEvidenceTab}">${tradeEvidenceTab === 'decision' ? decision : tradeEvidenceTab === 'timeline' ? timeline : retrospective}` +
    (missing ? `<details class="evidence-raw" data-fold="${esc(selectedTradeId)}:missing"><summary>확인하지 못한 기록 ${issues.length}건</summary><ul>${missing}</ul></details>` : '') +
    evidenceRaw({as_of:j.as_of,original_entry:entry,sources:j.sources},'sources') + '</div>');
}
function changeEvidenceTab(next) {
  if (!['decision','timeline','review'].includes(next)) return;
  const content = $('trade-evidence-content');
  if (content) tradeEvidenceScroll.set(tradeEvidenceTab, content.scrollTop);
  tradeEvidenceTab = next;
  paintTradeEvidence();
  if ($('trade-evidence-content')) $('trade-evidence-content').scrollTop = tradeEvidenceScroll.get(next) ?? 0;
  $('trade-tab-' + next)?.focus({preventScroll:true});
}
document.getElementById('pg-trading')?.addEventListener('click', event => {
  const open = event.target.closest('[data-journal-open]');
  if (open && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    event.preventDefault();
    openTradeFromPage(open.dataset.journalOpen);
    return;
  }
  const select = event.target.closest('button[data-position-id]');
  if (select) { selectTrade(select.dataset.positionId); return; }
  if (event.target.closest('[data-trade-back]')) {
    document.body.classList.remove('trade-detail-open');
    if ($('pg-trading')) $('pg-trading').scrollTop = tradeListScroll;
    [...document.querySelectorAll('#pg-trading button[data-position-id]')].find(b => b.dataset.positionId === selectedTradeId)?.focus({preventScroll:true});
  }
  if (event.target.closest('[data-trade-retry]')) loadTradeEvidence({focus:true});
  const arrow = event.target.closest('[data-journal-page]');
  if (arrow && !arrow.disabled) loadTradePage({page:tradePage + (arrow.dataset.journalPage === 'next' ? 1 : -1),user:true});
  if (event.target.closest('[data-journal-refresh]')) loadTradePage({refresh:true,user:true});
  if (event.target.closest('[data-journal-retry]')) loadTradePage({user:true});
  if (event.target.closest('[data-trade-copy]')) Promise.resolve().then(()=>navigator.clipboard.writeText(selectedTradeId)).then(()=>toast('거래 ID 복사됨')).catch(()=>toast('복사 실패 · 표시된 거래 ID를 선택해 복사하세요.'));
  const tab = event.target.closest('[data-evidence-tab]');
  if (tab) changeEvidenceTab(tab.dataset.evidenceTab);
});
document.getElementById('pg-trading')?.addEventListener('keydown', event => {
  if (!event.target.matches('[data-evidence-tab]') || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
  event.preventDefault();
  const tabs = ['decision','timeline','review'], index = tabs.indexOf(tradeEvidenceTab);
  changeEvidenceTab(event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs[2] : tabs[(index + (event.key === 'ArrowRight' ? 1 : 2)) % 3]);
});

function tradePositionsFail() {
  tradeOpenPositions = [];
  const host = $('trade-left');
  if (host) tradeHTML.delete(host);
  dataFail('trade-left', '자동매매', 'loadTrade');
}
async function loadTrade() {
  const request = ++tradeLoadRequest;
  try {
    // 비용 축(수수료·펀딩)은 /api/trade 가 아니라 계정 원장 표면(/api/overview)이 소유한다 —
    // 같은 producer(_costs_block)라 이원화가 아니다. 실패는 비치명(카드가 사유를 말한다).
    const [r, ro] = await Promise.all([fetch('/api/trade'), fetch('/api/overview').catch(() => null)]);
    const j = await r.json();
    if (request !== tradeLoadRequest) return;
    if (!j.available) { tradePositionsFail(); return; }
    let tradeCosts = { reason: '계정 원장(/api/overview) 조회 실패 — 비용 누계를 읽지 못했습니다.' };
    if (ro) {
      try {
        const ov = await ro.json();
        tradeCosts = ov.costs || { reason: ov.reason || '계정 원장에 비용 블록이 없습니다.' };
      } catch (_) { /* 위 기본 사유 유지 */ }
    }
    if (request !== tradeLoadRequest) return;
    const kill = j.kill || {};
    // 래치 사유별 해제 경로(실코드 SSOT = infra/kill.py): manual:만 '매매 ON' 버튼으로 풀린다.
    // 재무 축(drawdown/daily_loss)·빈도 축은 자체 규칙(회복·새 KST 날·창 배수)으로만 — 버튼이
    // 안 듣는데 켜져 보이면 거짓 UI다(2026-08-01 정직화).
    const reason = String(kill.kill_reason || '');
    const releaseHint = !kill.kill_entries ? ''
      : reason.startsWith('manual:') ? ' · 해제 = 매매 ON 버튼'
      : reason.startsWith('drawdown:') ? ' · 은퇴 축 유령 라벨(2026-08-04) — 다음 kill 평가에서 자동 배수'
      : reason.startsWith('daily_loss:') ? ' · 해제 = 새 KST 날 자동'
      : (reason.startsWith('entry_rate:') || reason.startsWith('add_rate:')) ? ' · 해제 = 창 배수 시 자동'
      : ' · 해제 = 운영 축(kill-clear --metric)';
    const killLine = kill.available === false
      ? `<span class="chip dim">KILL ${MISSING_DISPLAY}</span>`
      : (kill.kill_entries
          ? `<span class="chip bad">KILL — ${esc(kill.kill_reason || '활성')}</span> <span style="color:var(--tertiary);font-size:11.5px">${esc(fmtDeskTime(kill.kill_tripped_at))}${releaseHint}</span>`
          : '<span class="chip">KILL 해제 — 진입 허용</span>');
    const bot = (j.processes || {}).bot || {};
    const today = j.today || {};
    setTradeHTML('trade-strip',
      cell('오늘 체결', countDisplay(today.fills, '건')) +
      cell('보유 포지션', countDisplay(j.positions_available===true?j.open_positions?.length:null, '건')) +
      cell('봇', bot.verdict ? `<b>${esc(bot.verdict)}</b>` : MISSING_DISPLAY) +
      `<div class="cell"><span class="k">진입 상태</span><span class="v sm">${killLine}</span></div>`);

    const positions = j.positions_available===true?(j.open_positions || []):[];
    if ($('performance-positions')) setTradeHTML('performance-positions',deskPanel('현재 운용',positionRowsWidget(positions,j.positions_available===true,j.positions_reason),'<a href="#trading:history">판단·체결 내역 →</a>'));
    const posRows = positions.map(p => {
      const dir = p.direction === 'LONG' || p.direction === 'long' ? '롱'
        : (p.direction === 'SHORT' || p.direction === 'short' ? '숏' : (p.direction || ''));
      const hold = p.hold_min != null ? Math.round(p.hold_min) + '분' : MISSING_DISPLAY;
      // 합성 PnL 출처(마크·미실현 basis)는 계획 문구 유무와 무관하게 항상 표기한다 —
      // 조건부였을 땐 계획 없는 포지션의 합성값이 원장 원문처럼 보였다(codex T2 S2).
      const provenance = `${p.mark_source ? ' · 마크: ' + p.mark_source : ''}${p.unrealized_basis ? ' · 미실현=표시합성' : ''}` +
        `${p.current_r_at ? ' · 진행 R 기준 ' + fmtDeskTime(p.current_r_at) : ''}${p.mae_r_basis ? ' · MAE 기준: ' + p.mae_r_basis : ''}`;
      const brief0 = (p.plan_brief || p.add_plan_note || provenance)
        ? `<tr><td colspan="16" style="color:var(--tertiary);font-size:11px;padding-top:0"><div class="table-prose">${esc(p.plan_brief || '')}${p.add_plan_note ? ' · ' + esc(p.add_plan_note) : ''}${esc(provenance)}</div></td></tr>` : '';
      const lev = p.leverage != null ? num(p.leverage, 1) + 'x' : MISSING_DISPLAY;
      // MFE/MAE 는 한 칸에 최고/최악을 같이 — 둘 중 하나만 없어도 그쪽 사유만 그 자리에 남는다.
      const excursion = `${rCell(p.mfe_r, p.mfe_r_reason, '최고 도달 R 미확인', p.per_unit_risk)}` +
        ` <span class="sub">/</span> ${rCell(p.mae_r, p.mae_r_reason, '최악 역행 R 미확인', p.per_unit_risk)}` +
        (isNum(p.conformance_trough) ? ` <span class="sub" title="도면 정합도 최저점 [-1,1] — MAE 와 별개 축">정합 ${Number(p.conformance_trough).toFixed(2)}</span>` : '');
      return `<tr><td><b>${esc(p.symbol || '')}</b></td><td>${esc(dir)}</td>` +
        `<td>${lev}</td>` +
        `<td>${num(p.entry_price, 4)}</td><td>${num(p.mark_price, 4)}</td>` +
        `<td>${p.unrealized_pnl_usdt != null ? fmtQuote(p.unrealized_pnl_usdt) : MISSING_DISPLAY}</td><td>${p.roe_pct != null ? pct(p.roe_pct) : MISSING_DISPLAY}</td>` +
        `<td>${rCell(p.current_r, p.current_r_reason, '진행 R 미확인', p.per_unit_risk)}</td>` +
        `<td class="stack">${excursion}</td>` +
        `<td>${num(p.stop_loss, 4)}</td>` +
        `<td class="stack">${distCell(p.sl_distance_pct, p.sl_distance_r, p.sl_distance_reason)}</td>` +
        `<td>${num(p.take_profit_1, 4)}</td>` +
        `<td class="stack">${distCell(p.tp1_distance_pct, p.tp1_distance_r, p.tp1_distance_reason)}</td>` +
        `<td>${p.manage_decision_count != null ? num(p.manage_decision_count, 0) + '회' : '<span class="sub">기록 없음</span>'}</td>` +
        `<td style="color:var(--secondary)">${esc(hold)}</td><td style="color:var(--secondary)">${esc(p.trade_style || '')}</td></tr>` + brief0;
    }).join('');

    const posEmptyMsg = lastStatus && lastStatus.kill_active
      ? 'KILL이 켜져 있어 신규 진입이 막혀 있습니다.'
      : (lastStatus && lastStatus.bot_alive === false
        ? '봇이 정지 상태입니다. 시작은 상단 버튼을 쓰세요.'
        : '대기 중 — 기회 화면에서 봇이 노리는 자리를 보세요.');
    const posPanel = positions.length
      ? `<div class="xscroll"><table><tr><th>심볼</th><th>방향</th><th>배율</th><th>진입</th><th>마크</th><th>미실현</th><th>ROE</th>` +
        `<th>현재 R</th><th>MFE / MAE</th><th>손절</th><th>SL까지</th><th>익절1</th><th>TP1까지</th><th>판정</th><th>보유</th><th>스타일</th></tr>${posRows}</table></div>` +
        `<div class="fnote">거리 부호 = 양수면 아직 그 방향으로 남았다 · R 환산 분모 = per_unit_risk(봇이 favorable_r 에 쓰는 그 분모) · 판정 = 이 포지션에 내려진 관리 판정 수</div>`
      : j.positions_available!==true?emptyState('보유 포지션 미확인',j.positions_reason || '계좌 원장을 읽지 못했습니다.','')
      : emptyState('열린 포지션 없음', posEmptyMsg, '<a class="btn mini" href="#observe:scenarios">진입 시나리오 보기</a>');

    const compactPositions = positions.map(p => {
      const side = {LONG:'롱',SHORT:'숏',long:'롱',short:'숏'}[p.direction] || '방향 미기록';
      const name = p.position_id
        ? `<button type="button" data-position-id="${esc(p.position_id)}" aria-controls="trade-evidence" aria-pressed="${p.position_id === selectedTradeId}">${esc(p.symbol)} <span class="sub">${esc(side)}</span></button>`
        : `${esc(p.symbol)} <span class="sub">거래 식별자 미기록</span>`;
      return `<tr class="${p.position_id === selectedTradeId ? 'trade-selected' : ''}"><td>${name}</td>` +
        `<td>${rCell(p.current_r, p.current_r_reason, '진행 R 미확인', p.per_unit_risk)}</td>` +
        `<td>${num(p.stop_loss, 4)}</td><td>${num(p.take_profit_1, 4)}</td>` +
        `<td>${p.hold_min == null ? MISSING_DISPLAY : Math.round(p.hold_min) + '분'}</td></tr>`;
    }).join('');
    setTradeHTML('trade-left', `<div class="card t1"><h3>보유 포지션 <span class="note">${j.positions_available===true?positions.length+'건':'원장 미확인'} · 거래를 선택해 근거 확인</span></h3>` +
      (positions.length ? `<div class="xscroll"><table class="journal-table"><tr><th>거래</th><th>현재 R</th><th>현재 스톱</th><th>현재 목표1</th><th>보유</th></tr>${compactPositions}</table></div>` +
        `<details data-fold="position-metrics"><summary>가격·손익·보호선 거리 상세</summary>${posPanel}</details>` : posPanel) + `</div>`);
    tradeOpenPositions = positions;
    if (!selectedTradeId && positions.some(p => p.position_id)) {
      resetTradeEvidence(positions.find(p => p.position_id).position_id);
      syncTradeSelection();
      if (tradingView() === 'history') loadTradeEvidence();
    }

    const decRows = (j.decisions || []).map(d0 =>
      `<tr><td style="color:var(--tertiary)">${esc(fmtDeskTime(d0.ts))}</td><td>${esc(d0.symbol || '')}</td><td>${esc(d0.situation || '')}</td><td>${esc(d0.action || '')}</td><td style="color:var(--secondary)">${esc(d0.verdict || '')}</td></tr>`).join('');
    const signals = ((j.liveness || {}).signals || []);
    const sigRows = signals.map(sg => {
      const age = sg.age_min == null ? (sg.error ? '오류' : '기록 없음') : sg.age_min + '분 전';
      const absolute = sg.last ? ` · ${fmtDeskTime(sg.last)}` : '';
      return `<div class="kv"><span class="k">${esc(sg.label)} <span style="color:var(--tertiary)">· ${esc(sg.lane)}</span></span><span class="v">${esc(age)}${absolute}</span></div>`;
    }).join('');
    const rec = j.recurrence || {};
    const checks = (rec.checks || []).map(c => {
      const bad = c.verdict && c.verdict !== '정상';
      const held = c.held_min != null ? `<div style="color:var(--tertiary);font-size:11px">유지 ${esc(fmtHeld(Math.round(c.held_min)))}${c.kill_reason ? ' · ' + esc(c.kill_reason) : ''}</div>` : '';
      return `<div class="line">${bad ? '<span class="chip bad">' + esc(c.verdict || '') + '</span> ' : '<span class="chip good">정상</span> '}
        <b>${esc(c.label || c.key || '')}</b>
        <div style="color:var(--secondary);font-size:12px;margin-top:3px">${esc(c.detail || c.criterion || '')}</div>
        ${held}
      </div>`;
    }).join('');
    // 06 리스크 판정(사이징 인과) — 오늘(KST) 슬라이스만 두면 오늘 0건인 날 06 이 통째로
    // 사라진다. 두 창(오늘·전기간)을 토글로 나란히 두고, 라벨 없는 사유는 원문 code 를 그대로 낸다.
    const rk = j.risk || {};
    const rkWin = riskWindow === 'all' ? (rk.all_time || {}) : (rk.today || {});
    const rkDenyList = riskWindow === 'all' ? (rk.deny_top_all_time || []) : (rk.deny_top || []);
    const rkKv = [['진입 승인', rkWin.entry_allowed], ['진입 거절', rkWin.entry_deny],
                  ['추매 승인', rkWin.add_allowed], ['추매 거절', rkWin.add_deny]]
      .filter(([, v]) => v != null)
      .map(([k, v]) => `<div class="kv"><span class="k">${k}</span><span class="v">${num(v, 0)}건</span></div>`).join('');
    // 라벨이 없는(사전 미등록) 사유는 숨기지 않는다 — 원문 code 만 mono 로 낸다.
    const rkDeny = rkDenyList.map(t =>
      `<div class="kv"><span class="k">${t.labeled ? esc(t.label) + ' <span class="sub">' + esc(t.code) + '</span>'
        : '<span class="sub">' + esc(t.code) + '</span> <span class="why">라벨 미등록 — 원문 코드</span>'}</span>` +
      `<span class="v">${num(t.count, 0)}건</span></div>`).join('');
    // 승인 행의 사이징 인과 — 얼마로 들어갔고(수량·명목·배율) 무엇이 그 크기를 묶었나(bindings).
    const rkSizing = (r) => {
      const bits = [];
      if (r.sizing_outcome) bits.push(esc(r.sizing_outcome_kr || r.sizing_outcome));
      if (isNum(r.notional)) bits.push('명목 ' + num(r.notional, 0));
      if (isNum(r.quantity)) bits.push('수량 ' + num(r.quantity, 6));
      if (isNum(r.risk_cash)) bits.push('리스크 ' + num(r.risk_cash, 2));
      if (isNum(r.leverage)) bits.push(num(r.leverage, 1) + 'x');
      const bind = (r.bindings_kr && r.bindings_kr.length) ? r.bindings_kr : (r.bindings || []);
      if (bind.length) bits.push('묶은 예산: ' + bind.map(esc).join(' · '));
      return bits.length ? bits.join(' · ') : '<span class="sub">사이징 기록 없음</span>';
    };
    const rkRows = (rk.recent || []).map(r =>
      `<tr><td style="color:var(--tertiary)">${esc(fmtDeskTime(r.ts))}</td><td>${esc(r.lane)}</td>` +
      `<td>${r.deny ? '<span class="f">거절</span>' : '<span class="r">승인</span>'}</td>` +
      `<td>${esc(r.symbol)}</td><td style="color:var(--secondary)">${esc(r.reasons || '')}</td>` +
      `<td style="color:var(--secondary)">${rkSizing(r)}</td></tr>`).join('');
    const rkSpan = [rk.first_decision_at ? '최초 ' + esc(fmtDeskTime(rk.first_decision_at)) : '',
                    rk.last_decision_at ? '최근 ' + esc(fmtDeskTime(rk.last_decision_at)) : ''].filter(Boolean).join(' · ');
    const rkPanel = rk.available
      ? `<div class="tabs" id="risk-window">
           <button type="button" class="${riskWindow === 'today' ? 'on' : ''}" data-rw="today">오늘(KST)</button>
           <button type="button" class="${riskWindow === 'all' ? 'on' : ''}" data-rw="all">전기간</button>
         </div>
         ${rkKv || `<div class="line" style="color:var(--secondary)">${riskWindow === 'all' ? '원장에 06 판정이 없습니다.' : '오늘(KST) 판정 없음 — 전기간 창으로 원장 누계를 보십시오.'}</div>`}
         ${rkDeny ? `<div style="font-size:11px;color:var(--tertiary);margin:6px 0 2px">${riskWindow === 'all' ? '전기간' : '오늘'} 거절 사유</div>${rkDeny}` : ''}
         ${rkRows ? `<div class="xscroll" style="margin-top:6px"><table class="zb"><tr><th>시각</th><th>레인</th><th>판정</th><th>심볼</th><th>사유</th><th>사이징 결과</th></tr>${rkRows}</table></div>` : ''}
         ${rkSpan ? `<div class="fnote">${rkSpan}</div>` : ''}`
      : `<div class="line" style="color:var(--secondary)">${esc(rk.reason || '기록 없음')}</div>`;
    setIfChanged('trade-right', `
      ${costsCard(tradeCosts, 't2')}
      <div class="card"><h3>재발 감사 <span class="note">${esc(rec.verdict || '')}</span></h3>
        ${checks || `<div class="line">${rec.verdict ? esc(rec.verdict) : MISSING_DISPLAY}</div>`}
        ${rec.note ? `<div class="line" style="color:var(--tertiary);font-size:11.5px">${esc(rec.note)}</div>` : ''}</div>
      <div class="card t2"><h3>리스크 판정 <span class="note">06 사이징 인과 — 기준일 ${esc(rk.kst_day || '')} KST</span></h3>${rkPanel}</div>
      <div class="card t2"><h3>관리 판정 저널 <span class="note">최근 10</span></h3>
        ${decRows ? `<table><tr><th>시각</th><th>심볼</th><th>상황</th><th>액션</th><th>처리</th></tr>${decRows}</table>`
                  : '<div class="line" style="color:var(--secondary)">기록 없음</div>'}</div>
      <div class="card t3"><h3>레인 심장박동</h3>${sigRows || '<div class="line">기록 없음</div>'}</div>`);
    const rwBar = $('risk-window');
    if (rwBar) {
      rwBar.onclick = (e) => {
        const b = e.target.closest('button[data-rw]');
        if (b) { riskWindow = b.getAttribute('data-rw'); loadTrade(); }
      };
    }
    restoreFolds($('trade-history'));
  } catch (e) { if (request === tradeLoadRequest) tradePositionsFail(); }
}

/* ══ 성과 ══ */
function verdictChip(x) {
  if (!x.verdict) return '';
  const cls = x.verdict === 'good' ? 'good' : (x.verdict === 'regret' ? 'warn' : 'dim');
  const tip = x.regret_kind_kr ? ` title="${esc(x.regret_kind_kr)}"` : '';
  return `<span class="chip ${cls}"${tip}>${esc(x.verdict_kr)}</span>`;
}
async function loadPerf() {
  const request = ++perfLoadRequest;
  loadPerfCharts();
  loadRecentTradeAnalysis();
  try {
    const [r, rb] = await Promise.all([fetch('/api/overview'), fetch('/api/briefing').catch(() => null)]);
    const j = await r.json(); let brief = {};
    if (rb) {
      try { brief = await rb.json(); } catch (_) { /* 성과 본체는 유지 */ }
    }
    if (request !== perfLoadRequest) return;
    if (!j.available) { dataFail('perf-left', '성과', 'loadPerf'); return; }
    const a = j.account || {}, s = j.summary || {};
    const fills = (j.recent_exits || []).map(x =>
      `<tr><td>${esc(x.symbol || '')}</td><td>${esc(x.side || '')}</td><td>${fmtR(x.net_r)}</td>` +
      `<td>${verdictChip(x)}</td>` +
      `<td style="color:var(--secondary)">${esc(x.reason || '')}${x.is_dust ? ' <span style="color:var(--tertiary)">(먼지)</span>' : ''}</td>` +
      `<td style="color:var(--tertiary)">${esc(fmtDeskTime(x.closed_at))}</td></tr>`).join('');
    const regrets = (j.regret_items || []).map(g =>
      `<div class="line">${esc(g.symbol || '')} — <b>${esc(g.regret_label || '')}</b> · 실현 ${fmtR(g.realized_net_r)}` +
      `${g.markout_final_r != null ? ' · 청산 후 ' + fmtR(g.markout_final_r) : ''}` +
      ` <span style="color:var(--tertiary)">${esc(fmtDeskTime(g.closed_at, {timeOnly:true}))}</span></div>`).join('');
    setIfChanged('perf-left', `
      <details class="card" data-fold="performance-exit-reviews"><summary>종결 거래의 봇 복기 <span class="note">실 ${s.real_closed ?? MISSING_DISPLAY} · 먼지 ${s.dust_closed ?? MISSING_DISPLAY} · 열림 ${j.open_count ?? MISSING_DISPLAY}</span></summary>
        ${fills ? `<table><tr><th>심볼</th><th>방향</th><th>net-R</th><th>복기</th><th>사유</th><th>시각</th></tr>${fills}</table>`
                : '<p class="missing">청산 기록 없음</p>'}</details>`);
    const costs = j.costs || {};
    const recent = brief.recent_days || [];
    const recentBasis = (brief.recent_days_denominator || {}).basis || 'KST 달력일(무거래일 포함)';
    const recentCard = recent.length ? `<details class="card t2" data-fold="performance-daily-table"><summary>최근 7일 수치 <span class="note">${esc(recentBasis)}</span></summary><table>` +
      `<tr><th>날짜</th><th>청산</th><th>합계 net-R</th></tr>` +
      recent.map(d => `<tr><td>${esc(d.date || MISSING_DISPLAY)} KST</td>` +
        `<td>${calendarMetricDisplay(d, 'count', value => num(value, 0) + '건')}</td>` +
        `<td>${calendarMetricDisplay(d, 'net_r_sum', fmtR)}</td></tr>`).join('') + `</table></details>` : '';
    setIfChanged('perf-right',
      (regrets ? `<details class="card" data-fold="performance-regrets"><summary>오늘 아쉬운 청산</summary>${regrets}</details>`
               : `<p class="note">오늘 아쉬움 판정 없음</p>`)
      + recentCard + ($('performance-costs') ? '' : costsCard(costs, 't2')));
    setTradeHTML('performance-costs', costsCard(costs, 't2'));
    // strip filled also by charts KPI — base here. 비용 축 4셀은 운영 탭 카드와 **같은 값**
    // (같은 _costs_block producer)이며, 근거 문장(basis)은 우측 비용 축 카드가 들고 있다.
    window._perfBaseStrip =
      cell('누적 수익률', a.return_pct != null ? pct(a.return_pct) : MISSING_DISPLAY, true) +
      cell('잔고', a.balance != null ? num(a.balance) : MISSING_DISPLAY) +
      cell('누적 실현', fmtQuoteWithPct(a.total_realized_net, a.seed)) +
      cell('오늘 실현', fmtQuoteWithPct(a.today_realized, a.seed));
    window._perfSecondaryStrip =
      cell('승률 · 평균 R', `${s.win_rate_real != null ? Number(s.win_rate_real).toFixed(1) + '%' : MISSING_DISPLAY}${s.avg_r_real != null ? ' · ' + Number(s.avg_r_real).toFixed(2) + 'R' : ''}`) +
      `<div class="cell"><span class="k">누적 수수료</span><span class="v${isNum(costs.fees_paid) ? '' : ' sm'}">${isNum(costs.fees_paid) ? num(costs.fees_paid, 2) : whyText(costs.fees_reason || costs.reason, '수수료 누계 미확인')}</span></div>` +
      `<div class="cell"><span class="k">펀딩</span><span class="v${isNum(costs.funding_pnl) ? '' : ' sm'}">${isNum(costs.funding_pnl) ? fmtQuote(costs.funding_pnl) : whyText(costs.funding_reason || costs.reason, '펀딩 누계 미확인')}</span></div>` +
      `<div class="cell"><span class="k">수수료/실현손실</span><span class="v${isNum(costs.fee_share_of_realized_loss) ? '' : ' sm'}">${isNum(costs.fee_share_of_realized_loss) ? Number(costs.fee_share_of_realized_loss).toFixed(1) + '%' : whyText(costs.fee_share_reason || costs.reason, '비율 정의 불가')}</span></div>` +
      `<div class="cell"><span class="k">비용 차감 net</span><span class="v${isNum(costs.net_after_costs) ? '' : ' sm'}">${isNum(costs.net_after_costs) ? fmtQuote(costs.net_after_costs) : whyText(costs.reason, '순손익 미산출')}</span></div>`;
    paintPerfStrip();
  } catch (e) { if (request === perfLoadRequest) dataFail('perf-left', '성과', 'loadPerf'); }
}

async function loadRecentTradeAnalysis() {
  if (!$('trade-recent-analysis')) return;
  const request = ++recentAnalysisRequest;
  try {
    const response = await fetch('/api/trade/journal?page=0&page_size=10');
    if (!response.ok) throw new Error('최근 종결 거래 조회 실패');
    const j = await response.json();
    if (request !== recentAnalysisRequest) return;
    if (!j.available) throw new Error(j.reason || '최근 종결 거래를 읽지 못했습니다.');
    const rows = (j.closed_positions || []).filter(p => p.position_id).slice(0,3);
    setTradeHTML('trade-recent-analysis', `<div class="card"><h3>최근 종결 거래 분석 <a class="note" href="#trading:history">전체 거래내역 →</a></h3>` +
      (rows.length ? `<div class="xscroll"><table class="recent-analysis-table"><thead><tr><th>거래</th><th>실현 손익</th><th>청산 이유</th><th>종결 시각</th></tr></thead><tbody>${rows.map(p => `<tr><td><a href="#trading:history" data-journal-open="${esc(p.position_id)}" aria-label="${esc(p.symbol || '거래')} ${esc(p.position_id)} 판단 근거 열기"><b>${esc(p.symbol || '심볼 미기록')}</b> <span class="sub">${esc({long:'롱',short:'숏',LONG:'롱',SHORT:'숏'}[p.side] || '방향 미기록')}</span> →</a></td><td>${isNum(p.realized_net_pnl) ? fmtQuote(p.realized_net_pnl) : tradeText(null, '손익 미기록')}</td><td>${tradeText(p.exit_reason_label || p.exit_reason, '청산 이유 미기록')}</td><td>${esc(fmtDeskTime(p.closed_at))}</td></tr>`).join('')}</tbody></table></div>`
        : `<p class="evidence-empty">${j.page_complete === false ? '최근 거래 조회 미완료' : '종결 거래가 쌓이면 실제 기록을 연결합니다.'}</p>`) +
      (j.page_complete === false || j.scan_complete === false ? '<p class="evidence-missing">조회 미완료 · 확인된 기록만 표시합니다.</p>' : '')+'</div>');
  } catch (error) {
    if (request === recentAnalysisRequest) setTradeHTML('trade-recent-analysis', `<h3>최근 종결 거래 분석</h3><p class="evidence-missing" role="status">${esc(error.message)}</p>`);
  }
}
document.getElementById('perf-period').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-p]');
  if (!b) return;
  perfPeriod = b.getAttribute('data-p');
  document.querySelectorAll('#perf-period button').forEach(x => x.classList.toggle('on', x === b));
  // 기간이 바뀌면 창을 새 데이터에 맞춰야 한다 — 호스트를 다시 만들어 fitContent 를 태운다.
  if (lastPerfSeries) renderPerfCharts(lastPerfSeries, true);
});


function loadOps() {
  const view = tradingView();
  if (view === 'performance') return Promise.all([loadTrade(), loadPerf()]);
  if (view === 'history') return Promise.all([loadTrade(), loadTradePage()]);
}
