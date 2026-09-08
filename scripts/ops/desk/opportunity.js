/* 경제지표 월 달력 (브리핑 우측) */
let calOffset = 0, lastMarkets = null, briefLens = 'today';
function setBriefLens(lens) {
  const allowed = new Set(['today','macro','people','whales','flow']);
  briefLens = allowed.has(lens) ? lens : 'today';
  const targetHash = `#opportunity:${briefLens}`;
  if (location.hash !== targetHash) { location.hash = targetHash; return; }
  loadBrief();
}
function renderBriefLenses() {
  const tabs = [['today','오늘'],['macro','지표 해석'],['people','인물 레이더'],['whales','고래'],['flow','흐름']];
  return tabs.map(([id,label]) => `<button type="button" role="tab" aria-selected="${briefLens === id}" class="${briefLens === id ? 'on' : ''}" onclick="setBriefLens('${id}')">${label}</button>`).join('');
}
function calNav(delta) {
  calOffset = delta === 0 ? 0 : calOffset + delta;
  const wrap = $('cal-wrap');
  if (wrap && lastMarkets) wrap.innerHTML = renderMacroCalendar(lastMarkets.calendar || [], lastMarkets.calendar_guide || {});
}
function renderMacroCalendar(events, guide) {
  guide = guide || {};
  const list = events || [];
  const now = new Date();
  const todayKst = fmtDeskTime(now, {dateOnly:true}).slice(0, 10);
  const [todayY, todayM, todayD] = todayKst.split('-').map(Number);
  const base = new Date(Date.UTC(todayY, todayM - 1 + calOffset, 1));
  const y = base.getUTCFullYear(), mo = base.getUTCMonth();
  const first = new Date(Date.UTC(y, mo, 1));
  const startPad = first.getUTCDay(); // 0=일
  const daysIn = new Date(Date.UTC(y, mo + 1, 0)).getUTCDate();
  const prevDays = new Date(Date.UTC(y, mo, 0)).getUTCDate();
  const byDay = {};
  for (const e of list) {
    const dateText = e.time_axis && e.time_axis.kst_iso ? e.time_axis.kst_iso.slice(0, 10) : '';
    const [eventY, eventM, day] = dateText.split('-').map(Number);
    if (eventY !== y || eventM !== mo + 1 || !day) continue;
    (byDay[day] = byDay[day] || []).push(e);
  }
  const monthLabel = `${y}년 ${mo + 1}월 KST`;
  const dow = ['일','월','화','수','목','금','토'].map(d => `<div class="dow">${d}</div>`).join('');
  let cells = '';
  const total = Math.ceil((startPad + daysIn) / 7) * 7;
  for (let i = 0; i < total; i++) {
    let dayNum, out = false;
    if (i < startPad) { dayNum = prevDays - startPad + i + 1; out = true; }
    else if (i >= startPad + daysIn) { dayNum = i - (startPad + daysIn) + 1; out = true; }
    else dayNum = i - startPad + 1;
    const isToday = !out && dayNum === todayD && mo === todayM - 1 && y === todayY;
    const evs = (!out && byDay[dayNum]) ? byDay[dayNum] : [];
    const evHtml = evs.slice(0, 2).map(e => {
      const soon = (e.d_days != null && e.d_days <= 2);
      const short = (e.label || '').replace('미국 ', '').slice(0, 10);
      return `<span class="ev${soon ? ' soon' : ''}" title="${esc(e.label || '')}">${esc(short)}</span>`;
    }).join('');
    cells += `<div class="day${out ? ' out' : ''}${isToday ? ' today' : ''}"><div class="n">${dayNum}</div>${evHtml}</div>`;
  }
  // 표시 월의 이벤트 목록 — 각 행을 펼치면 지표 해설(뭔지·호재/악재 조건·읽는 법)이 나온다.
  const monthEvents = list.filter(e => {
    const dateText = e.time_axis && e.time_axis.kst_iso ? e.time_axis.kst_iso.slice(0, 10) : '';
    return dateText.startsWith(`${y}-${String(mo + 1).padStart(2, '0')}-`);
  }).sort((a, b) => String(a.time_axis.kst_iso).localeCompare(String(b.time_axis.kst_iso)));
  const evList = monthEvents.map(c => {
    const d = c.d_days != null ? Math.floor(c.d_days) : null;
    const past = d != null && c.d_days < 0;
    const chip = past ? '<span class="chip dim">지남</span>'
      : (d != null && d <= 2 ? `<span class="chip warn">D-${d}</span>`
        : (d != null ? `<span class="chip dim">D-${d}</span>` : `<span class="chip missing">${MISSING_DISPLAY}</span>`));
    const g = guide[c.kind] || null;
    const observed = (c.actual != null || c.survey_consensus != null || c.model_nowcast != null)
      ? `<div class="line"><span style="color:var(--tertiary)">관측</span> — 실제 ${esc(c.actual ?? MISSING_DISPLAY)} · 시장예상 ${esc(c.survey_consensus ?? MISSING_DISPLAY)} · 모델예상 ${esc(c.model_nowcast ?? MISSING_DISPLAY)} ${esc(c.unit || '')}</div>`
      : '';
    const mismatch = c.schedule_status === 'SCHEDULE_MISMATCH'
      ? `<div class="line" style="color:var(--warn)">SCHEDULE_MISMATCH — 공식 ${timeAxisText(c.official_time_axis)} · 로컬 hazard 일정 유지</div>`
      : '';
    const detail = g ? `
      <div class="line"><span style="color:var(--tertiary)">무엇</span> — ${esc(g.what)}</div>
      <div class="line"><span style="color:var(--good)">호재</span> — ${esc(g.good)}</div>
      <div class="line"><span style="color:var(--rise)">악재</span> — ${esc(g.bad)}</div>
      <div class="line" style="color:var(--tertiary);font-size:11.5px">${esc(g.note)}</div>${observed}${mismatch}`
      : '<div class="line" style="color:var(--secondary)">해설 없음</div>';
    return `<details class="fold"><summary style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;cursor:pointer">
        <span>${esc(c.label)} <span style="color:var(--tertiary);font-size:11px">▸ 설명</span></span>
        <span>${chip} <span style="color:var(--secondary)">${timeAxisText(c.time_axis)}</span></span></summary>${detail}` +
        `${timeAuditFold(c.time_axis, c.label || c.kind)}</details>`;
  }).join('');
  return `<div class="card t1"><h3>경제지표 달력 <span class="note">KST 운영일 · 미국 발표는 ET/DST 병기</span></h3>
    <div class="cal-head">
      <button class="btn mini" onclick="calNav(-1)" aria-label="이전 달">◀</button>
      <span class="title">${monthLabel}${calOffset !== 0 ? ` <button class="btn mini" onclick="calNav(0)" style="margin-left:6px">오늘</button>` : ''}</span>
      <button class="btn mini" onclick="calNav(1)" aria-label="다음 달">▶</button>
    </div>
    <div class="cal-grid">${dow}${cells}</div>
    <div class="cal-list">${evList || '<div class="line" style="color:var(--secondary)">이 달에 등록된 지표 일정이 없습니다.</div>'}</div>
  </div>`;
}

/* ══ 브리핑 ══ */
async function refreshLlm(btn) {
  if (btn) { btn.disabled = true; btn.textContent = '갱신 시작…'; }
  try {
    const r = await fetch('/api/llm/refresh', { method: 'POST', headers: H, body: '{}' });
    const j = await r.json();
    toast(j.started ? '로컬 AI 브리핑·복기 갱신을 시작했습니다.' : '로컬 AI 갱신이 이미 실행 중입니다.');
    setTimeout(loadBrief, 2500);
  } catch (e) {
    toast('로컬 AI 갱신 요청 실패 — ' + e);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '지금 갱신'; }
  }
}

async function loadBrief() {
  let brief = null, markets = null, llmState = null, cohort = null;
  // 시장관·호가판만 /api/trade에서 인용한다. 자산·포지션·성과는 운영 화면 단독 소유다.
  let tradeNow = null, tradeFail = null;
  try {
    const [rb, rm, rl, rh, rt] = await Promise.all([
      fetch('/api/briefing'), fetch('/api/markets'), fetch('/api/llm/status'),
      fetch('/api/hyperliquid/cohort'),
      fetch('/api/trade').catch(() => null)
    ]);
    brief = await rb.json(); markets = await rm.json(); llmState = await rl.json();
    cohort = await rh.json();
    try { tradeNow = rt ? await rt.json() : null; } catch (_) { tradeNow = null; }
  } catch (e) { dataFail('brief-left', '브리핑', 'loadBrief'); return; }
  if (!brief || !brief.available) { dataFail('brief-left', '브리핑', 'loadBrief'); return; }
  if (!tradeNow || tradeNow.available === false) {
    tradeFail = (tradeNow && tradeNow.reason) || '매매 표면(/api/trade)을 읽지 못했습니다.';
    tradeNow = null;
  }

  const btc = ((markets || {}).crypto || []).find(c => c.symbol === 'BTC');
  const mAgeMin = minsSince(markets && markets.as_of);
  const freshCell = mAgeMin == null ? whyText(null, '시세 갱신 시각 미확인')
    : `<span class="${mAgeMin > 15 ? 'f' : ''}">${mAgeMin}분 전</span>`;
  // 기회 화면의 맥락 스트립은 시장 근거만 소유한다. 자산·포지션·KILL은 운영 첫 영역에 있다.
  $('brief-strip').innerHTML =
    cell('BTC 24h', btc ? `${num(btc.last, 0)} <span style="font-size:.8rem">${pct(btc.change_pct)}</span>` : MISSING_DISPLAY, true) +
    cell('서버 유니버스', SYMS.length ? `${SYMS.length}종` : whyText(null, '서버 유니버스 미수신')) +
    cell('시장 데이터 나이', freshCell);
  $('brief-lenses').innerHTML = renderBriefLenses();
  lastMarkets = markets;   // 캘린더 월 네비(calNav)가 재렌더에 쓴다
  const mAsOf = markets && markets.as_of_kst ? fmtDeskTime(markets.as_of_kst) : '';
  $('brief-meta').textContent = [brief.kst_day ? brief.kst_day + ' KST' : '', mAsOf ? '시세 ' + mAsOf : '']
    .filter(Boolean).join(' · ');

  const m = markets || {};
  const secFail = m.section_failures || {};  // 섹션별 실패 사유(서버 _cached 사유 보존, T2)
  const us = m.us_indices || [];
  const anyOpen = us.some(r0 => r0.is_equity && r0.market_open === true);   // 배너 = 주식장 기준(DXY 24h 세션 오판 방지)
  const sessionDay = (us.find(r0 => r0.session_day) || {}).session_day;
  const usNote = anyOpen ? '<span class="chip good">장중</span>'
    : `<span class="chip dim">장마감${sessionDay ? ' — ' + sessionDay.slice(5).replace('-', '/') + ' 세션 기준' : ''}</span> <span class="note">작은 줄 = 지수 선물(장외 방향)</span>`;
  const caps = m.macro_capabilities || {};
  const capLabel = {configured:'설정됨', missing_credential:'키 없음', keyless_available:'무키 사용 가능'};
  const capLine = ['finnhub','fred','yahoo','deribit'].map(k =>
    `<span class="chip ${caps[k] === 'missing_credential' ? 'dim' : 'good'}">${k.toUpperCase()} ${capLabel[caps[k]] || MISSING_DISPLAY}</span>`
  ).join(' ');
  const idx = us.map(r0 =>
    `<div class="c"><div class="k">${r0.name}</div><div class="v">${num(r0.price)}<span class="d">${pct(r0.change_pct)}</span></div>` +
    (r0.futures ? `<div style="font-size:10.5px;color:var(--tertiary);margin-top:2px">선물 ${num(r0.futures.price)} ${pct(r0.futures.change_pct)}</div>` : '') +
    `</div>`).join('');
  const usSourceAudits = us.map(r0 =>
    `<div class="note">${esc(r0.name || '미국 시장 행')} 원천 ${timeAxisText(r0.source_time)}` +
    `${timeAuditFold(r0.source_time, r0.name || '미국 시장 행')}</div>`).join('');
  const cr = (m.crypto || []).map(r0 =>
    `<tr><td>${r0.symbol}</td><td>${num(r0.last, 4)}</td><td>${pct(r0.change_pct)}</td><td style="color:var(--secondary)">${isNum(r0.volume_quote) ? num(r0.volume_quote / 1e6, 0) + 'M' : MISSING_DISPLAY}</td></tr>`).join('');
  const g = m.global;
  const hRows = ((cohort || {}).rows || []).filter(row =>
    !String(row.asset || '').toLowerCase().startsWith('xyz:')).slice().sort((a,b) =>
    (isNum(b.long_notional) && isNum(b.short_notional) ? Number(b.long_notional) + Number(b.short_notional) : Number.NEGATIVE_INFINITY) -
    (isNum(a.long_notional) && isNum(a.short_notional) ? Number(a.long_notional) + Number(a.short_notional) : Number.NEGATIVE_INFINITY)).slice(0, 8);
  const hBody = hRows.map(r0 => {
    const ratio = r0.notional_long_ratio == null ? MISSING_DISPLAY : `${Math.round(r0.notional_long_ratio * 100)}%`;
    const netNotional = isNum(r0.long_notional) && isNum(r0.short_notional)
      ? Number(r0.long_notional) - Number(r0.short_notional) : null;
    return `<tr><td>${esc(r0.asset)}</td><td>${countDisplay(r0.wallet_count)}</td>` +
      `<td>${ratio}</td><td>${num(netNotional, 0)}</td></tr>`;
  }).join('');
  const cohortCard = `<div class="card t2"><h3>공개 지갑 모집단 ` +
    `<span class="note">고래 ${countDisplay((cohort?.cohort_counts || {}).whale)} · 지속성과 ${countDisplay((cohort?.cohort_counts || {}).proven_trader)} · 관측 전용</span></h3>` +
    (hBody ? `<table><tr><th>자산</th><th>지갑</th><th>롱 비중</th><th>순명목 USD</th></tr>${hBody}</table>` :
      `<div class="line" style="color:var(--secondary)">${esc((cohort || {}).reason || '첫 공개 지갑 수집 대기')}</div>`) +
    `<div class="note" style="margin-top:7px">리더보드 닉네임은 실명으로 쓰지 않으며 이 집계는 매매 신호가 아닙니다. ` +
      `수집 ${countDisplay((cohort || {}).successful_wallets)}/${countDisplay((cohort || {}).attempted_wallets)}</div></div>`;
  // 데스크 브리핑 서사 = 페이지의 메인(대표님: "시장 분위기·크립토 분위기·BTC 유력 시나리오가
  // 메인으로 나와야지 — 헤지펀드급"). 성과·봇 기록은 우측으로.
  const dv = brief.desk_view || {};
  const sect = (label, lines) => (lines && lines.length)
    ? `<div class="sect"><div class="sl">${esc(label)}</div><div>${lines.map(t => `<div class="line">${esc(t)}</div>`).join('')}</div></div>` : '';
  const deskCard = `<div class="card t1 lead"><h3>데스크 브리핑 <span class="note">공개 시세·봇 원장 인용${mAsOf ? ' · ' + mAsOf : ''}</span></h3>
    ${sect('시장', dv.market) + sect('크립토', dv.crypto) + sect('BTC 도면', dv.btc)
      || '<div class="line" style="color:var(--secondary)">서사를 조립할 시세가 아직 없습니다.</div>'}</div>`;

  const ai = brief.ai;
  const lc = (llmState || brief.llm || {}).connection || {};
  const llmLabel = lc.ready ? '로컬 AI 연결됨' : `로컬 AI 연결 안 됨 · ${lc.reason || '상태 확인 중'}`;
  const aiModel = ai && ai.model ? ai.model : (lc.model || '모델 미확인');
  const aiFreshness = ai && ai.stale === true ? '<span class="chip warn">STALE</span>'
    : ai && ai.stale === false ? '<span class="chip good">CURRENT</span>' : `<span class="chip dim">시각 ${MISSING_DISPLAY}</span>`;
  const aiSections = ai ? [
    ['크립토 현재', ai.crypto_state],
    ['구조 · 레벨', ai.structure_read],
    ['전술 판정', ai.tactical_plan],
    ['뉴스 · 촉매', ai.catalyst_watch || ai.event_watch],
    ['위험 · FOMO', ai.risk_watch],
    ['미장 연결', ai.us_impact],
  ].filter(([, value]) => value).map(([label, value]) =>
    `<div class="sect"><div class="sl">${esc(label)}</div><div class="line">${esc(value)}</div></div>`
  ).join('') : '';
  const aiEvidence = ai && (ai.evidence_ids || []).length
    ? `<div class="note">근거 ${ai.evidence_ids.map(id => `<span class="chip dim">${esc(id)}</span>`).join(' ')}</div>` : '';
  const aiLastError = ai && ai.last_error
    ? `<div class="line" style="color:var(--warn)">최근 갱신 실패 ${esc(ai.last_error.code || '')} — ${esc(ai.last_error.detail || '')}</div>` : '';
  const aiCard = ai ? `<div class="card t2"><h3>AI 데스크 해석 <span class="note">관측 전용 · 매매 미사용 · ${esc(llmLabel)}</span>` +
    `<button class="btn mini grow" onclick="refreshLlm(this)">지금 갱신</button></h3>` +
    (ai.thesis
      ? `<div class="dx-verdict"><b>${esc(ai.thesis)}</b></div>` + aiSections + aiEvidence + aiLastError +
        `<div class="note" style="margin-top:8px">${aiFreshness} · ${esc(aiModel)} · 근거 ${esc(fmtDeskTime(ai.evidence_as_of))} · 생성 ${esc(fmtDeskTime(ai.generated_at))}</div>` +
        (ai.caveats ? `<div class="line" style="color:var(--tertiary);font-size:12px">주의: ${esc(ai.caveats)}</div>` : '')
      : `<div class="line" style="color:var(--secondary)">${esc(ai.blank_reason || '미생성')}</div>`) + `</div>` : '';

  // ── 좌열 = crypto-first (대표님 2026-09-03 재배치) ──────────────────────────
  // ①코어 테이프 ②BTC 도면 ③크립토 시장 ④오늘의 촉매 ⑤미국 시장 ⑥AI ⑦공개 지갑.
  const btcCard = `<div class="card t1 lead"><h3>BTC 도면 <span class="note">공개 확정봉 구조 인용${mAsOf ? ' · ' + mAsOf : ''}</span></h3>` +
    ((dv.btc && dv.btc.length) ? dv.btc.map(t => `<div class="line">${esc(t)}</div>`).join('')
      : '<div class="line" style="color:var(--secondary)">BTC 도면 서사를 조립할 구조 데이터가 아직 없습니다.</div>') + `</div>`;
  const cryptoCard = `<div class="card"><h3>크립토 시장 ${g ? `<span class="note">BTC 도미 ${g.btc_dominance}% · 시총 24h ${pct(g.total_mcap_change_24h)}</span>` : ''}</h3>
      ${cr ? `<table><tr><th>심볼</th><th>가격</th><th>24h</th><th>대금</th></tr>${cr}</table>` : '<div class="line" style="color:var(--secondary)">시세를 불러오지 못했습니다.' + (secFail.crypto ? ' — ' + esc(secFail.crypto) : '') + '</div>'}
      ${(dv.crypto && dv.crypto.length) ? dv.crypto.map(t => `<div class="line" style="color:var(--secondary)">${esc(t)}</div>`).join('') : ''}</div>`;
  // ④ 오늘의 촉매 — D-0/D-1 만 승격한다(먼 일정은 우측 달력 접기로 내려간다).
  const soonEvents = (m.calendar || []).filter(e => e.d_days != null && e.d_days >= 0 && e.d_days <= 1)
    .sort((a, b) => Date.parse(a.at_utc) - Date.parse(b.at_utc));
  const catalystCard = `<div class="card t2"><h3>오늘의 촉매 <span class="note">D-0 · D-1 만</span></h3>` +
    (soonEvents.length
      ? soonEvents.map(e => `<div class="line"><span class="chip ${Math.floor(e.d_days) <= 0 ? 'bad' : 'warn'}">D-${Math.floor(e.d_days)}</span> ${esc(e.label || '')} <span class="sub">${timeAxisText(e.time_axis)}</span></div>`).join('') +
        timeAuditFold(soonEvents[0].time_axis, '오늘의 촉매')
      : '<div class="line" style="color:var(--secondary)">오늘·내일 예정된 등록 일정이 없습니다 — 전체 일정은 우측 경제지표 달력에 있습니다.</div>') + `</div>`;
  const usCard = `<div class="card t3"><h3>미국 시장 <span class="note">${usNote} · 조회 시각 ${timeAxisText(m.us_market_time)}</span></h3>
    <div class="cellgrid">${idx || '<div class="line" style="color:var(--secondary)">미장 시세를 불러오지 못했습니다.' + (secFail.us_indices ? ' — ' + esc(secFail.us_indices) : '') + '</div>'}</div>
    ${usSourceAudits}
    ${(dv.market && dv.market.length) ? dv.market.map(t => `<div class="line" style="color:var(--secondary)">${esc(t)}</div>`).join('') : ''}
    <div class="fnote">수집 capability ${capLine}</div></div>`;
  // ①-b 코어 5 테이프 (2026-09-05, 참고: 거래소 터미널 상단 tape + 관제 데스크 tape) — 가격·24h 는
  // 시세 표면, 호가 압력·시장관은 매매 표면(/api/trade)을 **인용**한다(재계산 0, 이원화 0).
  const mvB = (tradeNow && tradeNow.market_view) || {};
  const booksB = (((tradeNow || {}).order_books || {}).symbols) || [];
  const cryptoRows = m.crypto || [];
  const tapeRows = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB'].map(s => {
    const c = cryptoRows.find(x => x.symbol === s) || {};
    const ob = booksB.find(b => b.short === s);
    const mvs = ((mvB.symbols || []).find(x => x.short === s)) || {};
    const chg = Number(c.change_pct);
    const obCell = (ob && ob.available && isNum(ob.bid_share_pct))
      ? `<div class="obi-bar" role="img" aria-label="${s} 매수 ${Number(ob.bid_share_pct).toFixed(0)}%"><i class="bid" style="width:${Number(ob.bid_share_pct).toFixed(1)}%"></i><i class="ask" style="width:${(100 - Number(ob.bid_share_pct)).toFixed(1)}%"></i></div>`
      : `<span class="sub">${MISSING_DISPLAY} · ${esc((ob && (ob.reason_kr || ob.reason)) || (tradeFail ? '매매 표면 미확인' : '호가 미확인'))}</span>`;
    const uni = (mvs.anchor ? '<span class="sub">앵커</span>' : '') +
      (mvs.long ? '<span class="chip r">롱</span>' : '') + (mvs.short_side ? '<span class="chip f">숏</span>' : '') +
      (isNum(mvs.rank) ? `<span class="sub">RS ${mvs.rank}</span>` : (mvB.available && !mvs.anchor ? '<span class="sub">선별 밖</span>' : ''));
    return `<div class="tape-row"><span class="sym">${s}</span>` +
      `<span class="px">${isNum(c.last) ? num(c.last, Number(c.last) >= 100 ? 1 : 4) : MISSING_DISPLAY} <span class="${chg > 0 ? 'r' : (chg < 0 ? 'f' : 'sub')}">${isNum(chg) ? pct(chg) : ''}</span></span>` +
      `<div class="tape-ob">${obCell}</div><span class="uni">${uni || `<span class="sub">${MISSING_DISPLAY}</span>`}</span></div>`;
  }).join('');
  const tapeCard = `<div class="card t2"><h3>코어 5 테이프 <span class="note">가격·24h · 호가 압력 ±10bp · 시장관 ${mvB.available ? esc(mvB.bias_kr) : MISSING_DISPLAY}</span>` +
    `<a class="chip grow" href="#opportunity" style="margin-left:auto">시장관 →</a></h3>${tapeRows}` +
    `<div class="fnote">바 = 매수 vs 매도 명목(±10bp) · RS = BTC 대비 상대강도 순위 · 롱/숏 = 이 틱의 진입 유니버스</div></div>`;
  const todayLeft = tapeCard + btcCard + cryptoCard + catalystCard + usCard + aiCard + cohortCard;

  const news = ((m.news) || []).slice(0, 5).map(n0 =>
    `<div class="line">${n0.link ? safeLink(n0.link, n0.title) : esc(n0.title)} <span style="color:var(--tertiary);font-size:11px">· ${esc(n0.source || '')}${n0.published_time_axis ? ' · ' + esc(fmtDeskTime(n0.published_time_axis.kst_iso)) : ''}</span></div>`).join('');
  // 우열 = 해당 결정의 뉴스·일정 근거. 운영·성과·학습 카드는 소유 화면으로 이동했다.
  const calFold = `<details class="fold card t3" data-fold="brief-cal"><summary>경제지표 달력 <span class="fx">월 그리드 · 지표 해설</span></summary>` +
    `<div id="cal-wrap">${renderMacroCalendar(m.calendar || [], m.calendar_guide || {})}</div></details>`;
  const todayRight =
    `<div class="card t2"><h3>최근 뉴스</h3>${news || '<div class="line" style="color:var(--secondary)">뉴스 없음</div>'}</div>` +
    calFold;
  const releaseSection = m.macro_releases || {};
  const releaseRows = (releaseSection.rows || []).slice(0, 12);
  const obsValue = (value, unit) => {
    if (value == null) return MISSING_DISPLAY;
    const shown = typeof value === 'number'
      ? value.toLocaleString('ko-KR', {maximumFractionDigits: 4})
      : String(value);
    return `${esc(shown)}${unit ? ' ' + esc(unit) : ''}`;
  };
  const reactionValue = value => {
    if (value == null) return `<span class="missing">${MISSING_DISPLAY}</span>`;
    if (typeof value === 'number') return `${value > 0 ? '+' : ''}${esc(value.toLocaleString('ko-KR', {maximumFractionDigits:4}))}%`;
    if (typeof value === 'object') {
      const t30 = value.t30m ?? value.T30M ?? value.return_30m_pct;
      if (t30 != null) return `T+30m ${reactionValue(t30)}`;
      return esc(JSON.stringify(value));
    }
    return esc(String(value));
  };
  const componentLine = components => {
    if (Array.isArray(components) && components.length) {
      return components.map(value => esc(typeof value === 'object' ? JSON.stringify(value) : value)).join(' · ');
    }
    if (components && typeof components === 'object' && Object.keys(components).length) {
      return Object.entries(components).map(([key,value]) => `${esc(key)} ${esc(value)}`).join(' · ');
    }
    return `<span class="missing">${MISSING_DISPLAY} · 세부지표 미수집</span>`;
  };
  const releaseCards = releaseRows.map(row => {
    const unit = row.unit || '';
    const timeAxis = row.time_axis;
    const source = row.source_url ? safeLink(row.source_url, row.actual_source || '원문') : esc(row.actual_source || '출처 미확인');
    const analysis = row.analysis || {};
    const reactions = analysis.reactions || {};
    const missingLabels = {
      actual:'실제', survey_consensus:'시장 예상', model_nowcast:'모델 예상',
      previous_initial:'이전 초기', previous_revised:'이전 수정', components:'세부지표',
      'reaction.BTC':'BTC 반응', 'reaction.ETH':'ETH 반응',
      'reaction.NQ':'NQ 반응', 'reaction.DXY':'DXY 반응'
    };
    const missing = (analysis.missing_fields || []).map(key => missingLabels[key] || key);
    return `<div class="card t1"><h3>${esc(row.kind || row.event_id)} <span class="note">${timeAxisText(timeAxis)} · ${source}</span></h3>` +
      `<div class="cellgrid"><div class="c"><div class="k">실제</div><div class="v">${obsValue(row.actual, unit)}</div></div>` +
      `<div class="c"><div class="k"><span class="chip">설문</span> 예상</div><div class="v">${obsValue(row.survey_consensus, unit)}</div></div>` +
      `<div class="c"><div class="k"><span class="chip dim">모델</span> 예상</div><div class="v">${obsValue(row.model_nowcast, unit)}</div></div>` +
      `<div class="c"><div class="k">이전 초기</div><div class="v">${obsValue(row.previous_initial, unit)}</div></div>` +
      `<div class="c"><div class="k">이전 수정</div><div class="v">${obsValue(row.previous_revised, unit)}</div></div>` +
      `<div class="c"><div class="k">서프라이즈</div><div class="v">${obsValue(row.surprise, unit)}</div></div>` +
      `<div class="c"><div class="k">수정폭</div><div class="v">${obsValue(row.revision, unit)}</div></div></div>` +
      `<div class="sect"><div class="sl">관측 해석</div><div class="line">${analysis.what_changed ? esc(analysis.what_changed) : MISSING_DISPLAY + ' · 실제값 기반 해석 미생성'}</div>` +
      `<div class="line"><span style="color:var(--tertiary)">세부지표</span> — ${componentLine(analysis.components)}</div></div>` +
      `<div class="sect"><div class="sl">발표 후 반응</div><div class="cellgrid">` +
      ['BTC','ETH','NQ','DXY'].map(asset => `<div class="c"><div class="k">${asset}</div><div class="v">${reactionValue(reactions[asset])}</div></div>`).join('') +
      `</div><div class="line"><span style="color:var(--tertiary)">확인 방향</span> — ${analysis.confirmation ? esc(analysis.confirmation) : MISSING_DISPLAY}</div></div>` +
      `<div class="line"><span style="color:var(--warn)">반대 시나리오</span> — ${analysis.counter_case ? esc(analysis.counter_case) : MISSING_DISPLAY}</div>` +
      `<div class="line"><span style="color:var(--tertiary)">무효화/보류선</span> — ${analysis.invalidates_at ? esc(analysis.invalidates_at) : MISSING_DISPLAY}</div>` +
      (missing.length ? `<div class="line" style="color:var(--warn)">데이터 결측 — ${esc(missing.join(' · '))}</div>` : '') +
      (row.schedule_status === 'SCHEDULE_MISMATCH'
        ? `<div class="line" style="color:var(--warn)">SCHEDULE_MISMATCH · 공식 ${timeAxisText(row.official_time_axis)} · 로컬 hazard 일정은 변경하지 않음</div>` : '') +
      `<div class="note" style="margin-top:8px">${row.quality ? esc(row.quality) : MISSING_DISPLAY} · ${analysis.reaction_quality ? esc(analysis.reaction_quality) : MISSING_DISPLAY} · 수신 ${timeAxisText(row.received_time_axis)} · 관측 전용</div>` +
      `${timeAuditFold(timeAxis, row.event_id || row.kind)}</div>`;
  }).join('');
  const guideRows = Object.entries(m.calendar_guide || {}).map(([kind,g0]) => {
    const next = (m.calendar || []).filter(e => e.kind === kind && Date.parse(e.at_utc) >= Date.now())
      .sort((a,b) => Date.parse(a.at_utc) - Date.parse(b.at_utc))[0];
    return `<div class="card t1"><h3>${esc(g0.name || kind)} <span class="note">${next ? timeAxisText(next.time_axis) : '다음 일정 미등록'}</span></h3>` +
      `<div class="line"><span style="color:var(--tertiary)">무엇</span> — ${esc(g0.what || '')}</div>` +
      `<div class="line"><span style="color:var(--good)">우호 조건</span> — ${esc(g0.good || '')}</div>` +
      `<div class="line"><span style="color:var(--rise)">부담 조건</span> — ${esc(g0.bad || '')}</div>` +
      `<div class="line"><span style="color:var(--tertiary)">영향 자산</span> — ${esc(g0.assets || '')}</div>` +
      `<div class="line"><span style="color:var(--tertiary)">확인 순서</span> — ${esc(g0.confirm || '')}</div>` +
      `<div class="line" style="color:var(--warn)">해석 함정 — ${esc(g0.trap || '')}</div>` +
      `<div class="line" style="color:var(--tertiary);font-size:11.5px">운영 메모 — ${esc(g0.note || '')}</div></div>`;
  }).join('');
  const publicSection = m.public_figures || {};
  const publicRows = (publicSection.rows || []).slice(0, 20);
  const peopleCards = publicRows.map(row => `<div class="card t1"><h3>${esc(row.display_name || row.person_id)} ` +
    `<span class="note">${esc(row.platform || '')} · ${fmtDeskTime(row.published_at_utc)} · 검증 ${esc(row.verification || '')}</span></h3>` +
    `<div class="line">${esc(row.title || row.claim || '')}</div>` +
    (row.excerpt ? `<div class="line" style="color:var(--secondary)">${esc(row.excerpt)}</div>` : '') +
    `<div class="note" style="margin-top:7px">${safeLink(row.url, '원문 열기')} · 자산 ${esc((row.mapped_assets || []).join(' · '))} · 수집 ${fmtDeskTime(row.collected_at_utc)}</div></div>`).join('');
  const peopleEmpty = `<div class="card t1"><h3>인물 레이더 <span class="note">읽기 전용 · 유명도는 매매점수 미반영</span></h3>` +
    `<div class="empty"><h3>검증된 공개 게시물 대기</h3><p>${esc(publicSection.blank_reason || '공식기관 RSS와 검증 계정 수집 결과가 아직 없습니다.')}</p></div></div>`;
  const sourceHealth = (m.briefing_source_health || []);
  const sourceHealthCard = `<div class="card t2"><h3>원천 상태 <span class="note">키·토큰 비노출</span></h3>` +
    (sourceHealth.length ? `<table><tr><th>원천</th><th>상태</th><th>행</th><th>마지막 성공</th></tr>` +
      sourceHealth.map(row => `<tr><td>${esc(row.source)}</td><td><span class="chip ${row.status === 'OK' && !row.stale ? 'good' : 'dim'}">${esc(row.stale ? 'STALE' : row.status)}</span></td><td>${countDisplay(row.row_count)}</td><td>${fmtDeskTime(row.last_success_at)}</td></tr>`).join('') + `</table>` :
      `<div class="line" style="color:var(--secondary)">수집기 상태 영수증이 아직 없습니다.</div>`) + `</div>`;
  const flowLeft = `<div class="card"><h3>크로스마켓 흐름</h3><div class="cellgrid">${idx || '<div class="line">미장 시세 없음</div>'}</div></div>` +
    `<div class="card"><h3>크립토 24시간</h3>${cr ? `<table><tr><th>심볼</th><th>가격</th><th>24h</th><th>대금</th></tr>${cr}</table>` : '<div class="line">시세 없음</div>'}</div>` + deskCard;
  // 렌즈 전환은 **이미 받은 이 응답으로** 그린다 — 재fetch 없이 조성만 갈아끼운다.
  // 대입은 전부 setIfChanged: 15초 폴링이 같은 내용을 다시 파싱·레이아웃하지 않게 한다.
  if (briefLens === 'macro') {
    setIfChanged('brief-left', releaseCards || `<div class="card t1"><div class="line">${esc(releaseSection.blank_reason || '발표 수치 관측 대기')}</div></div>`);
    setIfChanged('brief-right', `<div id="cal-wrap">${renderMacroCalendar(m.calendar || [], m.calendar_guide || {})}</div>${sourceHealthCard}${guideRows}`);
  } else if (briefLens === 'people') {
    setIfChanged('brief-left', peopleCards || peopleEmpty);
    setIfChanged('brief-right', sourceHealthCard + `<div class="card t2"><h3>표시 원칙</h3><div class="line">검증된 계정만 · HTTPS 원문 링크 필수 · 크립토 자산 매핑 · 감성점수로 주문하지 않음</div></div>`);
  } else if (briefLens === 'whales') {
    setIfChanged('brief-left', cohortCard);
    setIfChanged('brief-right', `<div class="card t2"><h3>모집단 읽는 법</h3><div class="line">잔고·성과·활동성으로 코호트를 나누고, 닉네임은 실명으로 간주하지 않습니다.</div><div class="line">롱/숏 순명목 변화는 관측 근거이며 복사매매 신호가 아닙니다.</div></div>`);
  } else if (briefLens === 'flow') {
    setIfChanged('brief-left', flowLeft);
    setIfChanged('brief-right', `<div class="card t2"><h3>확인 순서</h3><div class="line">달러·미국 지수 → BTC 도미넌스 → 코어 6 등락 → 고래 순명목 변화 → 봇 도면</div></div>`);
  } else {
    setIfChanged('brief-left', todayLeft);
    setIfChanged('brief-right', todayRight);
  }
  restoreFolds($('pg-opportunity'));
}

function renderOrderBookCard(j) {
  const host = $('side-orderbook');
  if (!host) return;
  const ob = j.order_book || {};
  const mv = j.market_view || {};
  const mvLine = mv.available
    ? `<div class="kv"><span class="k">시장관</span><span class="v sm">${esc(mv.bias_kr || '')}${mv.anchor ? ' · 앵커(BTC)' : (isNum(mv.rank) ? ` · 상대강도 ${mv.rank}/${mv.rank_of}` : '')}` +
      `${mv.long ? ' · <span class="r">롱 유니버스</span>' : ''}${mv.short_side ? ' · <span class="f">숏 유니버스</span>' : ''}${(!mv.long && !mv.short_side && !mv.anchor) ? ' · 선별 밖' : ''}</span></div>`
    : `<div class="kv"><span class="k">시장관</span><span class="v sub">${MISSING_DISPLAY} · ${esc(mv.reason || '미확인')}</span></div>`;
  if (!ob.available || !isNum(ob.bid_share_pct)) {
    setIfChanged('side-orderbook', `<div class="card t2"><h3>호가북 ±10bp <span class="note">불균형 census</span></h3>
      <div class="line missing">${MISSING_DISPLAY} · ${esc(ob.reason_kr || ob.reason || '호가북 미확인')}</div>${mvLine}</div>`);
    return;
  }
  const bid = Number(ob.bid_share_pct), ask = 100 - bid, imb = Number(ob.imbalance) * 100;
  setIfChanged('side-orderbook', `<div class="card t2"><h3>호가북 ±10bp <span class="note">${esc(ob.source_kind === 'local_book' ? '로컬 호가북(WS 전량)' : '출처 미구분')} · ${isNum(ob.age_s) ? Math.round(ob.age_s) + '초 전' : MISSING_DISPLAY}</span></h3>
    <div class="obi-bar big" role="img" aria-label="매수 ${bid.toFixed(0)}% 매도 ${ask.toFixed(0)}%"><i class="bid" style="width:${bid.toFixed(1)}%"></i><i class="ask" style="width:${ask.toFixed(1)}%"></i></div>
    <div class="obi-legend"><span><b class="r">매수 ${bid.toFixed(0)}%</b> ${num(ob.bid_notional, 0)}</span><span class="${imb > 10 ? 'r' : (imb < -10 ? 'f' : '')}"><b>${imb > 0 ? '+' : ''}${imb.toFixed(1)}%</b> 불균형</span><span>${num(ob.ask_notional, 0)} <b class="f">매도 ${ask.toFixed(0)}%</b></span></div>
    <div class="kv"><span class="k">스프레드</span><span class="v">${isNum(ob.spread_bps) ? Number(ob.spread_bps).toFixed(2) + ' bp' : MISSING_DISPLAY}</span></div>
    <div class="kv"><span class="k">밴드 내 레벨</span><span class="v">매수 ${num(ob.bid_levels, 0)} · 매도 ${num(ob.ask_levels, 0)}${(ob.bid_band_covered && ob.ask_band_covered) ? '' : ' <span class="chip warn">밴드 미충족</span>'}</span></div>
    ${mvLine}
    ${ladderHtml(j.depth_ladder || {})}
    <div class="fnote">명목 = 가격×수량 합(USDT) · ${esc(ob.source || '')}</div></div>`);
}
/* 호가 사다리 — 데스크가 직접 본 공개 depth(봇 원장과 별개 출처). 위 = 매도(먼→가까운), 가운데 mid,
   아래 = 매수(가까운→먼). 행 배경 바 = 양측 공통 최대 누적 명목 대비 누적 비율, ◆ = 벽. */
function ladderHtml(lad) {
  if (!lad || !lad.available) {
    return `<div class="line missing" style="font-size:12px">${MISSING_DISPLAY} · 호가 사다리 · ${esc((lad && lad.reason) || '조회 전')}</div>`;
  }
  const digits = Number(lad.mid) >= 1000 ? 1 : (Number(lad.mid) >= 10 ? 3 : 4);
  const fmtN = (v) => (v >= 1e6 ? (v / 1e6).toFixed(2) + 'M' : (v >= 1e3 ? (v / 1e3).toFixed(0) + 'k' : v.toFixed(0)));
  const row = (side, r) => `<div class="lrow ${side}${r.wall ? ' wall' : ''}" role="row"><i style="width:${(Number(r.share) * 100).toFixed(1)}%"></i>` +
    `<span class="px" role="cell">${num(r.price, digits)}</span><span role="cell">${num(r.qty, 4)}</span><span class="n" role="cell">${fmtN(Number(r.cum))}</span></div>`;
  const asks = (lad.asks || []).slice().reverse().map(r => row('ask', r)).join('');
  const bids = (lad.bids || []).map(r => row('bid', r)).join('');
  return `<div class="ladder" role="table" aria-label="호가 사다리 상위 ${lad.levels} 레벨">
    <div class="lhead" role="row"><span>가격</span><span>수량</span><span>누적 명목</span></div>
    ${asks}
    <div class="lmid"><b>${num(lad.mid, digits)}</b><span class="sub">mid · 스프레드 ${isNum(lad.spread_bps) ? Number(lad.spread_bps).toFixed(2) + 'bp' : MISSING_DISPLAY} · ${isNum(lad.age_s) ? Math.round(lad.age_s) + '초 전' : MISSING_DISPLAY}</span></div>
    ${bids}
    <div class="fnote">${esc(lad.source || '')} · 바 = 누적 명목 비율 · ◆ = 그 쪽 중앙값 ${lad.wall_mult}배 초과 주문(사실 표기, 방향 해석 아님)</div></div>`;
}

/* ══ 관찰 ══ */
function symTabs() {
  $('sym-tabs').innerHTML = SYMS.map(s =>
    `<button class="btn mini ${s === curSym ? 'onx' : ''}" onclick="curSym='${s}';loadWatch()">${s.replace('USDT', '')}</button>`).join('');
}
function setTf(tf) { curTf = tf; loadWatch(); }
let watchWarmPromise = null;
let watchWarmStartedAt = 0;
function warmWatchAtBoot() {
  if (!watchWarmPromise) {
    watchWarmStartedAt = Date.now();
    watchWarmPromise = fetch('/api/observe?symbol=' + encodeURIComponent(curSym) + '&tf=15m')
      .then(r => r.ok ? r.json() : null)
      .catch(() => null);
  }
  return watchWarmPromise;
}
function loadWatch(keepSkeleton) {
  // 렌더 실패가 아래 폴링 세팅(watchTimer)과 호출부 go() 의 setupPagePoll 까지 죽이지 않도록 격리한다.
  try {
    symTabs();
    if (!keepSkeleton || !$('bot-chart')) buildWatchSkeleton();
    // 예열 재사용 조건과 Promise 를 한 식에 섞지 않는다 — 섞으면 warmed 가 boolean 이 되어
    // 아래 warmed.then 이 동기 TypeError 로 터진다(2026-09-03 실결함).
    const warmFresh = curSym === 'BTCUSDT' && curTf === '15m'
      && Date.now() - watchWarmStartedAt <= 15000;
    const warmed = warmFresh ? watchWarmPromise : null;
    if (!warmed) watchWarmPromise = null;
    const fetchCurrent = () => fetch(`/api/observe?symbol=${curSym}&tf=${curTf}`).then(r => r.json());
    const request = warmed
      ? warmed.then(j => { watchWarmPromise = null; return j || fetchCurrent(); })
      : fetchCurrent();
    request.then(j => {
      lastWatch = j; fillWatch(j, false);
      if ($('tv-card') && $('tv-card').open) mountTv(j.tradingview);
    }).catch((err) => {
      // 렌더 예외를 네트워크 실패처럼 조용히 덮지 않는다 — 콘솔에 사유를 남기고 표기한다.
      console.error('관찰 화면 조립 실패', err);
      dataFail('watch-main', '관찰', 'loadWatch');
    });
  } catch (err) {
    console.error('관찰 화면 초기화 실패', err);
    dataFail('watch-main', '관찰', 'loadWatch');
  }
  if (!watchTimer) {
    watchTimer = setInterval(() => {
      if (curPage !== 'opportunity' || document.hidden) return;
      fetch(`/api/observe?symbol=${curSym}&tf=${curTf}`).then(r => r.json()).then(j => {
        lastWatch = j; watchStaleSince = null; fillWatch(j, true); setWatchStale(null);
      }).catch(() => {
        // 폴링 실패를 침묵하면 마지막 성공 화면이 "현재"처럼 보인다(T2 검수) — STALE 배지.
        if (!watchStaleSince) watchStaleSince = Date.now();
        setWatchStale(watchStaleSince);
      });
    }, 15000);
  }
}
let watchStaleSince = null;
function setWatchStale(since) {
  let el = $('watch-stale');
  if (!since) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement('div');
    el.id = 'watch-stale';
    el.style.cssText = 'position:sticky;top:0;z-index:5;padding:6px 12px;background:var(--warn-bg,#5c3b00);color:var(--warn,#ffb340);border-radius:8px;margin-bottom:8px;font-size:12px;';
    const host = $('watch-main');
    if (host && host.firstChild) host.insertBefore(el, host.firstChild); else if (host) host.appendChild(el);
  }
  const mins = Math.max(1, Math.round((Date.now() - since) / 60000));
  el.textContent = `갱신 실패 — 화면은 약 ${mins}분 전 마지막 성공 스냅샷입니다 (서버/네트워크 확인)`;
}
function buildWatchSkeleton() {
  tvKey = '';
  showTv = false;
  // 2026-08-04 존 아키텍처(가독성 개편): ①판독 밴드(방향+AI 나란히) ②방향 데이터 = 풀폭 축 타일
  // 그리드(구 사이드 15행 적층 폐지) ③봇 시야 차트 풀폭 ④TV ⑤하단 2단(자리·레벨 | 수급·근거)
  $('watch-main').innerHTML = `
    <div class="watch-command">
      <div id="side-direction"></div>
      <div id="side-levelmap"></div>
    </div>
    <div id="side-dirpanel"></div>
    <div class="watch-chart-grid">
      <div class="card t1" style="border-bottom:0">
        <h3>실시간 관찰 차트 <span class="note" id="chart-note"></span>
          <span class="grow btnrow">
            ${Object.keys(TF_KR).map(tf => `<button class="btn mini ${tf === curTf ? 'onx' : ''}" onclick="setTf('${tf}')">${TF_KR[tf]}</button>`).join('')}
          </span></h3>
        <div class="chart-wrap">
          <div class="chart-lwc" id="bot-chart-lwc" style="width:100%;height:260px;display:none"></div>
          <canvas id="bot-chart" style="width:100%;height:260px"></canvas>
        </div>
        ${TV_ATTRIB}
        <div style="font-size:11px;color:var(--tertiary);margin-top:6px" id="chart-legend"></div>
        <div style="font-size:11px;color:var(--warn);margin-top:4px" id="chart-fallback"></div>
      </div>
      <aside class="watch-live-stack">
        <div id="side-livepulse"></div>
        <div id="side-orderbook"></div>
        <div class="card t2"><h3>모멘텀 RSI(14) <span class="note">진행봉 preview · 확정봉 병기</span></h3><div id="side-momentum"></div></div>
        <div id="side-deriv"></div>
      </aside>
    </div>
    <div class="watch-zone-split">
      <div class="card t2"><h3>구조 구간 <span class="note">1h+ 확정봉 · 밴드/합류/근거시각</span></h3><div id="lv-structural"></div></div>
      <div class="card t3"><h3>단기·참조 구간 <span class="note">15m 이하 + 24h/라운드 · 구조 승격 아님</span></h3><div id="lv-micro"></div></div>
    </div>
    <details class="watch-fold" id="tv-card"><summary>TradingView 사람 도구 <span class="fold-note">외부 검산 차트 · Desk 레벨 데이터 원천 아님</span></summary><div id="tv-box" style="height:480px"></div></details>
    <details class="watch-fold"><summary>AI 근거 설명 <span class="fold-note">결정론적 관찰의 로컬 설명 · 매매와 무관</span></summary><div id="side-ai"></div></details>
    <details class="watch-fold"><summary>원천·시각·결측 감사 <span class="fold-note">현재값/진행봉/수신시각 분리</span></summary><div id="side-datahealth"></div></details>
    <details class="watch-fold"><summary>봇 마지막 저장본 <span class="fold-note">자동매매 정지 시 과거 감사 문맥 · 현재 레벨로 사용하지 않음</span></summary>
      <div id="side-plan"></div>
      <div class="card t3"><h3>현재 공개봉 수급 <span class="note">진행봉 preview + 직전 확정봉</span></h3><div id="side-flow"></div></div>
      <div id="side-archive-flow"></div>
      <div id="side-facts"></div>
      <div class="card t3"><h3>봇 판정 근거 <span class="note">마지막 저장 관측</span></h3><div id="side-evidence"></div></div>
    </details>`;
  const tvCard = $('tv-card');
  if (tvCard) tvCard.addEventListener('toggle', () => {
    showTv = tvCard.open;
    if (showTv && lastWatch) mountTv(lastWatch.tradingview);
  });
}
const watchAiState = new Map();      // symbol -> { payload, fetchedAt, lastChecked }; DOM 복원용
const watchAiRequests = new Map();   // symbol -> Promise; 동일 심볼 중복 생성 방지
const WATCH_AI_RECHECK_MS = 10000;   // backend evidence-digest cache를 주기적으로 확인
function renderWatchAi(j) {
  const host = $('side-ai');
  if (!host) return;
  if (j && j.available) {
    host.innerHTML = `<div class="card t1" style="height:100%"><h3>AI 근거 설명 <span class="note">${esc(j.model || '로컬 AI')} · 읽기 전용</span>
      <button class="btn mini grow" onclick="loadWatchAi(true)">다시 확인</button></h3>
      <div style="font-size:13px;line-height:1.65;padding:2px 0">${esc(j.text || '').replace(/\n/g, '<br>')}</div>
      <div style="font-size:11px;color:var(--tertiary);margin-top:6px">${esc(j.caveat || '')}</div></div>`;
    return;
  }
  host.innerHTML = `<div class="card t3" style="height:100%"><h3>AI 근거 설명
    <button class="btn mini grow" onclick="loadWatchAi(true)">재시도</button></h3>
    <div class="line" style="color:var(--secondary)">${esc((j && j.blank_reason) || '생성 실패')}</div></div>`;
}
function renderWatchAiLoading() {
  const host = $('side-ai');
  if (host) host.innerHTML = `<div class="card t1" style="height:100%"><h3>AI 근거 설명 <span class="note">로컬 AI · 읽기 전용</span></h3>
    <div class="line" style="color:var(--secondary)">결정론적 증거를 읽고 설명을 쓰는 중… (최대 1~2분)</div></div>`;
}
async function loadWatchAi(force = false) {
  const symbol = curSym;  // 늦은 응답이 다른 심볼 DOM을 덮지 않도록 요청 시점 캡처
  if (!$('side-ai')) return;
  const cached = watchAiState.get(symbol);
  if (cached) {
    renderWatchAi(cached.payload);  // skeleton이 새 DOM을 만들어도 실제 payload로 즉시 복원
    if (!force && Date.now() - cached.lastChecked < WATCH_AI_RECHECK_MS) return;
    cached.lastChecked = Date.now();
  }
  if (!cached) renderWatchAiLoading();
  let request = watchAiRequests.get(symbol);
  if (!request) {
    request = fetch('/api/observe/ai?symbol=' + encodeURIComponent(symbol)).then(async r => {
      const payload = await r.json();
      if (!r.ok) throw new Error(payload.blank_reason || `HTTP ${r.status}`);
      return payload;
    });
    watchAiRequests.set(symbol, request);
  }
  try {
    const payload = await request;
    if (payload.available) watchAiState.set(symbol, {
      payload, fetchedAt: Date.now(), lastChecked: Date.now()
    });
    if (curSym === symbol) renderWatchAi(payload);
  } catch (e) {
    if (curSym === symbol) renderWatchAi({available: false, blank_reason: '요청 실패 — ' + e});
  } finally {
    if (watchAiRequests.get(symbol) === request) watchAiRequests.delete(symbol);
  }
}
function toggleTv() {
  const card = $('tv-card');
  showTv = !showTv;
  if (card) card.open = showTv;
  const btn = $('tv-toggle');
  if (btn) { btn.textContent = showTv ? 'TV 숨기기' : 'TV 도구'; btn.classList.toggle('onx', showTv); }
  if (showTv && lastWatch) mountTv(lastWatch.tradingview);
}
function flashSet(id, html) {
  const el = $(id); if (!el) return;
  if (el.innerHTML === html) return;
  el.innerHTML = html;
  // 애니메이션 재시작에 void el.offsetWidth(강제 동기 레이아웃)를 쓰지 않는다 — 폴링마다 레이아웃을
  // flush 시킨다. 진행 중 애니메이션을 취소하고 다음 프레임에 클래스를 다시 걸어 같은 효과를 낸다.
  el.classList.remove('flash');
  if (typeof el.getAnimations === 'function') el.getAnimations().forEach(a => a.cancel());
  requestAnimationFrame(() => requestAnimationFrame(() => { el.classList.add('flash'); }));
}
/* 애니메이션 없는 diff 대입 — 내용이 같으면 파싱·스타일·레이아웃을 아예 만들지 않는다.
   관찰 서브트리는 12초마다 통째로 다시 조립되므로 대입 지점 전부가 이 게이트를 통과한다. */
function setIfChanged(id, html) {
  const el = $(id); if (!el) return;
  if (el.innerHTML !== html) el.innerHTML = html;
}
function fillWatch(j, silent) {
  const live = j.live || {};
  const livePrice = Number(live.last);
  const livePriceOk = Number.isFinite(livePrice) && livePrice > 0;
  const liveMark = Number(live.mark);
  const planReferencePrice = Number.isFinite(liveMark) && liveMark > 0
    ? liveMark : (livePriceOk ? livePrice : null);
  const tickerOk = livePriceOk
    && Number.isFinite(Number(live.high))
    && Number.isFinite(Number(live.low))
    && Number.isFinite(Number(live.volume_quote));
  const fundingOk = live.funding_rate != null && Number.isFinite(Number(live.funding_rate));
  const oiOk = live.open_interest != null && Number.isFinite(Number(live.open_interest));
  const o = j.observed || {};
  const liveStructure = j.live_structure || {};
  const historyStructure = liveStructure.history || {};
  const lv = liveStructure.levels || {};
  const structureRead = liveStructure.read || {};
  const liveEye = liveStructure.available
    ? `<b>${esc(structureRead.label || '현재 구조 계산됨')}</b> · ${esc(liveStructure.quality === 'current' ? '공개 확정봉 현재' : '부분 결측')}`
    : `<span class="chip warn">구조 ${MISSING_DISPLAY} · ${esc(liveStructure.reason || '공개봉 없음')}</span>`;
  const botEye = o.available
    ? `${isNum(o.age_min) ? esc(o.age_min) + '분 전' : MISSING_DISPLAY} · 레짐 <b>${o.regime ? esc(o.regime) : MISSING_DISPLAY}</b>${o.level_quality ? ' · 레벨 ' + esc(o.level_quality) : ''}`
    : '<span class="chip dim">봇 눈 감김' + (lastStatus && lastStatus.bot_alive === false ? ' · 프로세스 정지' : '') + '</span>';
  const stripHtml =
    cell(j.name || curSym, `<span id="w-price">${livePriceOk ? num(livePrice, 4) : MISSING_DISPLAY}</span> <span style="font-size:14px">${livePriceOk ? pct(live.change_pct) : ''}</span>`, true) +
    cell('24h 고/저', tickerOk ? `${num(live.high, 4)} / ${num(live.low, 4)}` : MISSING_DISPLAY) +
    cell('거래대금', tickerOk && isNum(live.volume_quote) ? num(live.volume_quote / 1e6, 0) + 'M' : MISSING_DISPLAY) +
    cell('펀딩(8h)', fundingOk ? pct(live.funding_rate * 100, 4) : MISSING_DISPLAY) +
    cell('OI', oiOk ? num(live.open_interest, 0) : MISSING_DISPLAY) +
    `<div class="cell"><span class="k">실시간 구조</span><span class="v sm">${liveEye}</span></div>`;
  if (silent) flashSet('watch-strip', stripHtml); else setIfChanged('watch-strip', stripHtml);
  // 심볼 설명 전문 — 심볼(스트립) 바로 아래(대표님 2026-08-01: "뭐하는 코인인지 설명 누락 복구")
  $('watch-desc').textContent = j.description || '';
  $('watch-meta').textContent = '';

  // 근거 기반 방향 해석 — 미검증 다수결 대신 독립 그룹·신선도·모순·무효화를 그대로 표시.
  const d = j.direction;
  if (d) {
    const vCls = d.decision === 'LONG_BIAS' ? 'r' : (d.decision === 'SHORT_BIAS' ? 'f' : '');
    const vChip = d.decision === 'ABSTAIN'
      ? `<span class="chip dim" style="font-size:15px;padding:4px 12px">${esc(d.verdict || '판독 보류')}</span>`
      : `<span class="${vCls}" style="font-size:22px;font-weight:700">${esc(d.verdict)}</span>`;
    const reasonRows = d.groups || d.reasons || [];
    const rl = reasonRows.slice(0, 1).map(x =>
      `<div class="line watch-primary-reason" style="display:flex;gap:8px;align-items:baseline">
        <span class="chip ${x.side === '롱' ? 'good' : (x.side === '숏' ? 'bad' : 'dim')}" style="flex:none">${esc(x.side)}</span>
        <span style="font-size:12.5px"><b>${esc(x.label || '')}</b>${x.label ? ' · ' : ''}${esc(x.text || '')}</span></div>`).join('');
    const detailRows = (label, rows) => (rows || []).length
      ? `<div style="font-size:11px;color:var(--tertiary);margin-top:6px"><b>${label}</b> · ${(rows || []).map(esc).join(' · ')}</div>` : '';
    const cal = d.calibration || {};
    const balance = isNum(d.evidence_balance) ? Number(d.evidence_balance) : null;
    const balanceLabel = balance === null ? MISSING_DISPLAY : `${balance > 0 ? '+' : ''}${balance.toFixed(2)}`;
    setIfChanged('side-direction', `<div class="card t1" style="height:100%"><h3>근거 기반 방향 해석 <span class="note">${esc(d.target_horizon || '')} · 읽기 전용</span></h3>
      <div style="display:flex;align-items:baseline;gap:12px;padding:4px 0 8px">${vChip}
        <span style="font-size:12px;color:var(--tertiary)">근거 균형 ${balanceLabel} · 독립 기여 ${countDisplay(d.decisive_group_count, '그룹')}</span></div>
      ${rl || '<div class="line" style="color:var(--secondary)">현재 공개 관측 근거가 아직 없습니다.</div>'}
      <details style="margin-top:4px"><summary style="cursor:pointer;color:var(--tertiary);font-size:11px">근거·모순·무효화 전문</summary>
        <div style="font-size:11px;color:var(--secondary);margin:6px 0">${esc(cal.note || '검증 신뢰도 미산출')}</div>
        ${reasonRows.slice(1).map(x => `<div class="line"><b>${esc(x.label || '')}</b> · ${esc(x.text || '')}</div>`).join('')}
        ${detailRows('왜 보류인가', d.abstain_reasons)}
        ${detailRows('모순', d.contradictions)}
        ${detailRows('데이터 상태', d.missing_or_stale)}
        ${detailRows('무효화', d.invalidation)}
        ${d.plan_context ? `<div style="font-size:11px;color:var(--tertiary);margin-top:6px"><b>봇 의견(점수 제외)</b> · ${esc(d.plan_context)}</div>` : ''}
        ${d.note ? `<div style="font-size:11px;color:var(--tertiary);margin-top:6px">${esc(d.note)}</div>` : ''}
      </details></div>`);
  } else setIfChanged('side-direction', '');

  // Current-price structure map. Structural bands, micro bands, and arithmetic/session
  // references stay visibly distinct so a round number never masquerades as traded structure.
  if ($('side-levelmap')) {
    const zones = liveStructure.zones || {};
    const refs = liveStructure.references || [];
    const pick = (role) => (zones[role === 'support' ? 'micro_supports' : 'micro_resistances'] || [])[0]
      || (zones[role === 'support' ? 'supports' : 'resistances'] || [])[0]
      || refs.find(x => x.role === role);
    const sup = pick('support'), res = pick('resistance');
    const zPrice = (z) => z ? Number(z.mid ?? z.price) : null;
    const zBand = (z) => !z ? MISSING_DISPLAY : (z.low != null && z.high != null
      ? `${num(z.low, 2)}–${num(z.high, 2)}` : num(z.price, 2));
    const zoneCell = (z, role, label) => `<div class="zone"><div class="role">${label}</div>
      <div class="price ${role === 'support' ? 'f' : 'r'}">${zBand(z)}</div>
      <div class="why">${z ? `${isNum(z.distance_pct) ? Number(z.distance_pct).toFixed(2) + '%' : MISSING_DISPLAY} · ${z.historical ? '상장 이력 ' : ''}${esc((z.timeframes || []).join('+') || z.label || '참조')} ${isNum(z.touch_count) ? `· ${countDisplay(z.touch_count, '회 확인')}` : (isNum(z.confluence) ? `· ${countDisplay(z.confluence, '중 합류')}` : '')}` : '확정 근거 없음'}</div></div>`;
    const sourceAge = isNum(liveStructure.as_of) ? Math.max(0, (Date.now() / 1000 - Number(liveStructure.as_of))).toFixed(0) : null;
    const historyMeta = historyStructure.available
      ? `상장 이후 일봉 ${countDisplay(historyStructure.bar_count, '개')} · ${fmtDeskTime(historyStructure.first_open_at, {dateOnly:true})}~${fmtDeskTime(historyStructure.last_closed_at, {dateOnly:true})}${historyStructure.price_discovery ? ' · Binance 선물 가격 발견' : ''}`
      : `상장 이력 ${MISSING_DISPLAY}${historyStructure.reason ? ' · ' + esc(historyStructure.reason) : ''}`;
    setIfChanged('side-levelmap', `<div class="watch-zone-map"><div class="watch-zone-head"><h3>현재 구간 지도</h3>
        <span class="state">${esc(structureRead.label || '판독 보류')}</span></div>
      <div class="watch-zone-verdict">${esc(structureRead.evidence || liveStructure.reason || '확정 구조를 계산하지 못했습니다.')}</div>
      ${structureRead.next_check ? `<div class="watch-zone-checks"><b>다음</b> ${esc(structureRead.next_check)}${structureRead.invalidation ? `<br><b>무효</b> ${esc(structureRead.invalidation)}` : ''}</div>` : ''}
      <div class="watch-range"><span class="edge lo">하단 ${sup ? Number(sup.distance_pct).toFixed(2) + '%' : MISSING_DISPLAY}</span>
        <span class="mark">${planReferencePrice != null ? num(planReferencePrice, 2) : '현재가 —'}</span>
        <span class="edge hi">상단 ${res ? '+' + Math.abs(Number(res.distance_pct)).toFixed(2) + '%' : MISSING_DISPLAY}</span></div>
      <div class="watch-zone-list">${zoneCell(sup, 'support', '가까운 하단')}${zoneCell(res, 'resistance', '가까운 상단')}</div>
      <div class="watch-live-meta">${esc(liveStructure.source || '공개 원천 미확인')} · ${sourceAge == null ? `수신시각 ${MISSING_DISPLAY}` : sourceAge + '초 전 · ' + fmtDeskTime(liveStructure.as_of)} · 표시 전용 / 주문 capability 0<br>${historyMeta}<br>봇 저장본: ${botEye}</div></div>`);
  }

  // 방향 데이터 패널 — 풀폭 축 타일 그리드(2026-08-04 가독성 개편). 한 타일 = 한 축의 전부:
  // 라벨·lean·값·미터(표시 전용 정규화 — 판정 아님)·판독문(2줄 클램프, 마우스오버 전문).
  const dp = j.direction_panel;
  if (dp && dp.available && $('side-dirpanel')) {
    const axes = dp.axes || [];
    // 표시 전용 정규화 범위 — 축 라벨은 원장 조인 키라 불변(desk_data.py 소유). center=null 이면
    // 좌→우 수준 미터, 있으면 중심 눈금 대비 편차 미터. 미등록 라벨 = 미터 생략(정직 폴백).
    const AXVIZ = {
      '현물-선물 괴리(basis)': { min: -30, max: 30, center: 0 },
      '펀딩비': { min: -0.002, max: 0.002, center: 0 },
      '개미 롱/숏 비율(LSR)': { min: 0.5, max: 1.5, center: 1 },
      '상위 트레이더 비율(top)': { min: 0.5, max: 1.5, center: 1 },
      'DVOL(옵션 기대변동성)': { min: 20, max: 120, center: null },
      '풋-콜 IV 스프레드(10% OTM)': { min: -12, max: 12, center: 0 },
      '김치프리미엄': { min: -5, max: 5, center: 0 },
      '공포탐욕지수': { min: 0, max: 100, center: 50 },
      '일목 구도(1d)': { min: -0.08, max: 0.08, center: 0 },
      '돈치안 20일 위치(1d)': { min: -0.2, max: 1.2, center: 0.5 },
      '현물 CVD(1h)': { min: -0.4, max: 0.4, center: 0 },
      '현물-선물 CVD 괴리(1h)': { min: -0.4, max: 0.4, center: 0 },
      '시간대 변동성(30d)': { min: 0, max: 100, center: 50 },
      // raw = 1시간 ΔOI%(4상한 축) — 표시 정규화 ±3% (grok T2: 미등록으로 미터 영구 공백이던 축)
      '미결제약정×가격 4상한': { min: -3, max: 3, center: 0 },
      // '청산 캐스케이드 감시'는 상태 문자열 축(raw 없음)이라 미터 대상이 아님 — 아래 meterHtml
      // 이 raw 없는 축은 미터 줄 자체를 그리지 않는다(빈 미터가 정상처럼 보이는 착시 제거).
    };
    const GROUPS = [
      ['파생 포지셔닝', ['현물-선물 괴리(basis)', '펀딩비', '개미 롱/숏 비율(LSR)', '상위 트레이더 비율(top)', '미결제약정×가격 4상한', '청산 캐스케이드 감시']],
      ['옵션 · 심리', ['DVOL(옵션 기대변동성)', '풋-콜 IV 스프레드(10% OTM)', '김치프리미엄', '공포탐욕지수']],
      ['구조 · 추세 (1d)', ['일목 구도(1d)', '돈치안 20일 위치(1d)']],
      ['현물 수급 (1h)', ['현물 CVD(1h)', '현물-선물 CVD 괴리(1h)']],
      ['변동성', ['시간대 변동성(30d)']],
    ];
    const meterHtml = (a) => {
      const vz = AXVIZ[a.label];
      if (!vz || a.raw == null || !isFinite(a.raw)) return '';
      const span = vz.max - vz.min;
      const posOf = (x) => Math.max(0, Math.min(100, (x - vz.min) / span * 100));
      const cls = a.lean === 'long' ? 'pos' : (a.lean === 'short' ? 'neg' : 'flat');
      if (vz.center == null) {
        return `<div class="meter ${cls}"><span class="fill" style="left:0;width:${posOf(a.raw)}%"></span></div>`;
      }
      const c = posOf(vz.center), p = posOf(a.raw);
      const left = Math.min(c, p), width = Math.max(0.8, Math.abs(p - c));
      return `<div class="meter ${cls}"><span class="fill" style="left:${left}%;width:${width}%"></span><span class="tick" style="left:${c}%"></span></div>`;
    };
    const sideTx = (lean) => lean === 'long' ? '<span class="side r">롱</span>'
      : (lean === 'short' ? '<span class="side f">숏</span>' : '');
    const axisQ = { current: '현재', received_only: '수신시각만', stale: '오래됨', unusable: '사용 불가' };
    const tile = (a) => {
      const lean = a.lean === 'long' || a.lean === 'short' ? a.lean : 'neutral';
      return `<div class="glance-axis" title="${esc((a.read || '') + ' · ' + (a.source || '원천 미표기'))}">
      <div class="hd"><span class="dot ${lean}"></span><span class="lb">${esc(a.label || '')}</span></div>
      <div class="vl">${esc(a.value == null ? MISSING_DISPLAY : a.value)}${sideTx(lean)}</div>
      ${meterHtml(a)}
      <div class="rd">${esc(a.read || '')}</div>
      <div style="font-size:9px;color:var(--tertiary);margin-top:3px">${esc(axisQ[a.quality] || a.quality || '품질 미표기')}</div></div>`;
    };
    const ordered = [];
    const byLabel = new Map(axes.map(a => [a.label, a]));
    const used = new Set();
    for (const [, labels] of GROUPS) for (const label of labels) {
      if (byLabel.has(label)) { ordered.push(byLabel.get(label)); used.add(label); }
    }
    ordered.push(...axes.filter(a => !used.has(a.label)));
    const volatilityAxis = byLabel.get('시간대 변동성(30d)');
    const primaryAxes = ordered.filter(a => a.label !== '시간대 변동성(30d)');
    const grid = primaryAxes.map(tile).join('');
    const volatilityContext = volatilityAxis
      ? `변동성 맥락 ${esc(volatilityAxis.value == null ? MISSING_DISPLAY : volatilityAxis.value)} · ${esc(axisQ[volatilityAxis.quality] || volatilityAxis.quality || '품질 미표기')}`
      : `변동성 맥락 ${MISSING_DISPLAY} · 미수집`;
    const t = dp.tally || { long: 0, short: 0, neutral: 0 };
    const tot = Math.max(1, t.long + t.short + t.neutral);
    const fails = (dp.failures || []).length
      ? `<div style="font-size:11px;color:var(--warn);margin-top:8px">수집 실패 축: ${esc(dp.failures.join(', '))}</div>` : '';
    flashSet('side-dirpanel', `<div class="card t2"><h3>핵심 방향 ${primaryAxes.length}/14축
        <span class="note">현재값·품질 우선 · 호버 시 판독/원천 전문 · ${volatilityContext}</span>
        <span class="grow" style="display:flex;align-items:center;gap:10px;font-weight:400;font-size:12px">
          <span>라벨 수(미보정) <b style="font-size:13px">${dp.tilt}</b></span>
          <span class="tiltbar" style="width:120px">
            <i class="L" style="width:${t.long / tot * 100}%"></i><i class="N" style="width:${t.neutral / tot * 100}%"></i><i class="S" style="width:${t.short / tot * 100}%"></i></span>
          <span style="color:var(--tertiary)">롱 ${t.long} · 중립 ${t.neutral} · 숏 ${t.short}</span>
        </span></h3>
      <div class="axes watch-glance">${grid}</div>${fails}
      <div class="watch-axis-foot" style="font-size:11px;color:var(--tertiary);margin-top:8px">${dp.note || ''}${dp.feed && dp.feed.available ? ` · <b>영구 기록 중</b> — 누적 ${countDisplay(dp.feed.rows, '행')}(6심볼 × 5분)` : ` · ${esc((dp.feed && dp.feed.reason) || `영구 기록 ${MISSING_DISPLAY}`)}`}</div></div>`);
  } else if ($('side-dirpanel')) {
    // 전 축 실패여도 서버는 failures[] 로 사유를 준다 — 패널을 지워 실패를 숨기지 않는다(T2 검수).
    const fails = (dp && dp.failures && dp.failures.length)
      ? `<div style="font-size:11px;color:var(--warn);margin-top:8px">수집 실패 축: ${esc(dp.failures.join(', '))}</div>` : '';
    setIfChanged('side-dirpanel', `<div class="card t2"><h3>방향 데이터</h3>
      <div class="empty">방향 축을 수집하지 못했습니다${dp && dp.reason ? ' — ' + esc(dp.reason) : ''}</div>${fails}</div>`);
  }

  // 원천별 사실 검증표 — 값보다 source/event/received/window/quality를 먼저 보여준다.
  const catalog = j.data_catalog;
  if (catalog && $('side-datahealth')) {
    const items = catalog.items || [];
    const groups = [...new Set(items.map(x => x.group || '기타'))];
    const qkr = { current: '현재', provisional: '진행 중', received_only: '수신시각만',
      stale: '오래됨', unusable: '사용 불가', missing: '누락' };
    const age = (v) => {
      if (v == null || !isFinite(v)) return '시각 없음';
      const n = Number(v);
      if (n < 0) return `미래 ${Math.abs(n).toFixed(0)}초`;
      return n < 90 ? `${n.toFixed(0)}초 전`
        : n < 86400 ? `${(n / 60).toFixed(1)}분 전`
        : `${(n / 86400).toFixed(1)}일 전`;
    };
    const at = (v) => isNum(v) ? fmtDeskTime(Number(v)) : MISSING_DISPLAY;
    const clock = (x) => {
      const window = x.window_start != null || x.window_end != null
        ? ` · 창 ${at(x.window_start)}~${at(x.window_end)}` : '';
      return `event ${age(x.event_age_s)} · 수신 ${age(x.received_age_s)}${window}`;
    };
    const state = (x) => x.status === 'forming'
      ? (isNum(x.progress_pct) ? `형성 ${Number(x.progress_pct).toFixed(0)}%` : `형성 ${MISSING_DISPLAY}`)
      : ({ closed: '확정', point: '현재값', published: '발표값', rolling_24h: '24h 이동창',
          closed_facts: '확정 사실' }[x.status] || x.status || '상태 없음');
    const block = (g, idx) => {
      const rows = items.filter(x => (x.group || '기타') === g).map(x => `<tr>
        <td><b>${esc(x.label || '')}</b><div style="font-size:10px;color:var(--tertiary)">${esc(x.role || '')}</div></td>
        <td>${esc(x.source || '')}<div style="font-size:10px;color:var(--tertiary)">${esc(x.endpoint || '')}</div></td>
        <td>${esc(state(x))}<div style="font-size:10px;color:var(--tertiary)">${esc(clock(x))}</div></td>
        <td><span class="chip ${x.quality === 'current' ? 'good' : (x.quality === 'provisional' || x.quality === 'received_only' ? 'dim' : 'warn')}">${x.quality ? esc(qkr[x.quality] || x.quality) : MISSING_DISPLAY}</span>
          ${x.quality_reason ? `<div style="font-size:10px;color:var(--tertiary)">${esc(x.quality_reason)}</div>` : ''}</td></tr>`).join('');
      return `<details ${idx === 0 ? 'open' : ''}><summary style="cursor:pointer;padding:7px 0;color:var(--secondary)">${esc(g)} · ${items.filter(x => (x.group || '기타') === g).length}개</summary>
        <table class="zb"><tr><th>항목·용도</th><th>원천</th><th>창·시계</th><th>품질</th></tr>${rows}</table></details>`;
    };
    const c = catalog.counts || {};
    const problemCounts = [c.stale, c.unusable, c.missing];
    const problemTotal = problemCounts.every(isNum)
      ? problemCounts.reduce((sum, value) => sum + Number(value), 0) : null;
    setIfChanged('side-datahealth', `<div class="card t2"><h3>관측 데이터 검증표
      <span class="note">원천·사건시각·수신시각·봉 상태를 분리</span>
      <span class="grow" style="font-size:11px;color:var(--tertiary)">현재 ${countDisplay(c.current)} · 진행 ${countDisplay(c.provisional)} · 시각제한 ${countDisplay(c.received_only)} · 문제 ${countDisplay(problemTotal)}</span></h3>
      ${groups.map(block).join('')}<div style="font-size:10.5px;color:var(--tertiary);margin-top:7px">${esc(catalog.note || '')}</div></div>`);
  }
  loadWatchAi();

  const markers = j.markers || [];
  const inWin = (() => {
    const candles = j.candles || [];
    if (!candles.length) return 0;
    const t0 = candles[0].t, t1 = candles[candles.length - 1].t + TF_MS[curTf];
    return markers.filter(m => { const ts = Date.parse(m.ts); return ts >= t0 && ts <= t1; }).length;
  })();
  const structureClock = liveStructure.available && isNum(liveStructure.as_of)
    ? ` · 구조 ${Math.max(0, Math.round(Date.now() / 1000 - Number(liveStructure.as_of)))}초 전 · ${fmtDeskTime(liveStructure.as_of)}`
    : ` · 구조 미확인${liveStructure.reason ? ' (' + liveStructure.reason + ')' : ''}`;
  $('chart-note').textContent = `${TF_KR[curTf]} · 공개봉 실시간 · 마커 창안 ${inWin}/${markers.length}${structureClock}`;
  setIfChanged('chart-legend',
    `<span style="color:rgba(255,69,58,.85)">▭ 저항 구간</span> · <span style="color:rgba(10,132,255,.9)">▭ 지지 구간</span> ` +
    `<span style="color:var(--tertiary)" title="띠 = 구간의 위아래 범위 · 가운데 파선 = 중심 좌표 · 굵은 선 = 합류 2 이상이거나 확인 3회 이상">(띠 = 범위 · 굵은 선 = 근거 많음)</span>` +
    `${curTf === '15m' ? ' · <span style="color:rgba(235,235,245,.5)">┄ 15분 단기 구간</span>' : ''}` +
    ` · <span style="color:rgba(235,235,245,.45)">┄ 매물대(1시간 이상)</span>` +
    `${j.plan ? ' · <span style="color:#FF453A">┄ 대기손절</span> · <span style="color:#30D158">┄ 대기익절</span> (트리거 전 도면)' : ''}`);
  requestAnimationFrame(() => requestAnimationFrame(() =>
    paintWatchChart(j.candles || [], markers, liveStructure, j.plan, TF_MS[curTf], curTf === '15m')));

  const allRows = [...(lv.resistances || []), ...(lv.supports || []), ...(lv.nodes || [])];
  const liveZones = liveStructure.zones || {};
  const roleKr = { resistance: '저항', support: '지지', node: '노드' };
  const roleCls = { resistance: 'r', support: 'f', node: '' };
  const lvRow = (x) =>
    `<tr><td style="white-space:nowrap"><span class="${roleCls[x.role] || ''}">${roleKr[x.role] || ''}</span></td><td>${num(x.price, 4)}</td>` +
    `<td><span class="chip dim">${esc((x.timeframes || []).join('+') || x.timeframe || '?')}</span>` +
    `${(x.confluence || 1) >= 2 ? `<span class="sub"> ${Number(x.confluence)}중</span>` : ''}</td>` +
    `<td style="color:var(--secondary)">${esc(x.kind || '')}</td>` +
    `<td>${x.distance_pct == null ? MISSING_DISPLAY : pct(x.distance_pct, 2)}</td><td>${x.strength != null ? (x.strength * 100).toFixed(0) + '%' : MISSING_DISPLAY}</td></tr>`;
  const mkTable = (rows) => rows.length
    ? `<table class="zb"><tr><th>역할</th><th>가격</th><th>TF</th><th>종류</th><th>거리</th><th>강도</th></tr>${rows.sort((a, b) => (isNum(b.price) ? Number(b.price) : Number.NEGATIVE_INFINITY) - (isNum(a.price) ? Number(a.price) : Number.NEGATIVE_INFINITY)).map(lvRow).join('')}</table>`
    : '<div class="line" style="color:var(--secondary)">기록 없음</div>';
  const zoneBand = (z) => {
    const role = z.role === 'support' ? 'support' : 'resistance';
    const band = z.low != null && z.high != null ? `${num(z.low, 2)}–${num(z.high, 2)}` : num(z.mid, 2);
    const evidenceAt = z.historical ? z.historical_confirmed_at : z.source_close_at;
    const at = isNum(evidenceAt) ? fmtDeskTime(Number(evidenceAt)) : MISSING_DISPLAY;
    const strengthWidth = isNum(z.strength)
      ? Math.max(4, Math.min(100, Number(z.strength) * 100)) : null;
    return `<div class="zone-band ${role}"><div class="top"><span class="chip ${role === 'support' ? 'dim' : 'warn'}">${roleKr[role]}</span>
      <b>${band}</b><span class="dist ${role === 'support' ? 'f' : 'r'}">${Number(z.distance_pct).toFixed(2)}%</span></div>
      ${strengthWidth === null ? `<div class="missing">강도 ${MISSING_DISPLAY}</div>` : `<div class="bar"><i style="width:${strengthWidth}%"></i></div>`}
      <div class="meta">${z.historical ? '상장 이후 일봉 전체 · ' : ''}${esc((z.timeframes || []).join('+') || 'TF 미확인')} · ${esc((z.kinds || []).join(' + ') || '종류 미확인')} · ${isNum(z.touch_count) ? countDisplay(z.touch_count, '회 확인') : (isNum(z.confluence) ? countDisplay(z.confluence, '중 합류') : MISSING_DISPLAY)} · ${esc(at)}</div></div>`;
  };
  const structuralBands = [...(liveZones.resistances || []), ...(liveZones.supports || [])]
    .sort((a, b) => Math.abs(Number(a.distance_pct)) - Math.abs(Number(b.distance_pct)));
  const microBands = [...(liveZones.micro_resistances || []), ...(liveZones.micro_supports || [])]
    .sort((a, b) => Math.abs(Number(a.distance_pct)) - Math.abs(Number(b.distance_pct)));
  const refBands = (liveStructure.references || []).map(x => `<div class="zone-band ${x.role}"><div class="top">
      <span class="chip dim">참조</span><b>${num(x.price, 2)}</b><span class="dist">${Number(x.distance_pct).toFixed(2)}%</span></div>
      <div class="meta">${esc(x.label || x.kind || '참조 좌표')} · 구조 레벨 아님</div></div>`).join('');
  // 조립은 문자열에서 끝내고 DOM 대입은 1회 — innerHTML += 는 서브트리를 통째로 다시 파싱한다.
  setIfChanged('lv-structural',
    (structuralBands.map(zoneBand).join('') || `<div class="line" style="color:var(--secondary)">${historyStructure.price_discovery ? 'Binance USD-M 상장 이후 확정 일봉 고점 위 가격 발견 구간 — 과거에 거래되지 않은 상단이라 저항을 만들지 않습니다.' : '확인한 실시간 창과 상장 이력에서 반복 구조 구간 미관측 — 확정 근거가 없다는 뜻입니다.'}</div>`) +
    ((lv.abstained || []).length ? `<div style="font-size:11px;color:var(--tertiary);margin-top:6px">구조 판정 보류 TF: ${esc(lv.abstained.join(', '))} — 윈도가 좁아 그 지평은 판정 자체를 안 했습니다(레벨 없음 ≠ 판정 보류).</div>` : '') +
    `<details style="margin-top:7px"><summary style="cursor:pointer;color:var(--tertiary);font-size:11px">원시 구조 앵커 ${allRows.filter(x => x.structural).length}개</summary>${mkTable(allRows.filter(x => x.structural))}</details>`);
  setIfChanged('lv-micro', microBands.slice(0, 6).map(zoneBand).join('') + refBands
    + `<details style="margin-top:7px"><summary style="cursor:pointer;color:var(--tertiary);font-size:11px">원시 단기 앵커 ${allRows.filter(x => !x.structural).length}개</summary>${mkTable(allRows.filter(x => !x.structural))}</details>`);

  const mom = j.momentum || {};
  const momMeta = j.momentum_meta || {};
  setIfChanged('side-momentum', Object.keys(TF_KR).map(tf => {
    const v = mom[tf];
    const m = momMeta[tf] || {};
    const w = v == null ? 0 : Math.max(2, Math.min(100, v));
    const col = v == null ? 'var(--tertiary)' : (v >= 70 ? 'var(--rise)' : (v <= 30 ? 'var(--fall)' : 'var(--secondary)'));
    const tag = v == null ? '' : (v >= 70 ? ' 과매수권' : (v <= 30 ? ' 과매도권' : ''));
    const clockBase = m.state === 'forming'
      ? (isNum(m.elapsed_min) && isNum(m.target_min) && isNum(m.progress_pct)
          ? ` · 측정 진행 ${Number(m.elapsed_min).toFixed(0)}/${Number(m.target_min).toFixed(0)}분 (${Number(m.progress_pct).toFixed(0)}%)`
          : ` · 측정 진행 ${MISSING_DISPLAY}`)
      : (m.state === 'closed' ? ' · 확정봉' : '');
    const clock = clockBase + (isNum(m.age_s) ? ` · 관측 ${Number(m.age_s).toFixed(0)}초 전` : '');
    return `<div class="kv"><span class="k" style="white-space:nowrap">${TF_KR[tf]}</span>
      <span class="v" style="display:flex;align-items:center;gap:8px;min-width:170px;justify-content:flex-end">
        <span style="flex:0 0 90px;height:3px;border-radius:2px;background:var(--surface-2);position:relative;overflow:hidden">
          <span style="position:absolute;left:0;top:0;bottom:0;width:${w}%;background:${col}"></span></span>
        <span style="color:${col}">${v == null ? MISSING_DISPLAY : v}${tag}</span></span></div>
        <div style="font-size:10.5px;color:var(--tertiary);text-align:right;margin-top:-4px">${clock || `관측 시각 ${MISSING_DISPLAY}`}</div>`;
  }).join('') + `<div style="font-size:10.5px;color:var(--tertiary);margin-top:7px">RSI는 단독 롱·숏 표가 아닙니다. 평균회귀 반전, 재진입 확인, 과열 추격 차단처럼 전략별 동반조건과 함께 해석합니다.</div>`);

  const liveFlows = j.live_bar_flow || [];
  const liveFlowCard = (f) => `<div class="pulse"><div class="k">${esc(f.tf)} 체결/가격 · ${esc(f.state === 'forming' ? (isNum(f.progress_pct) ? `진행 ${Number(f.progress_pct).toFixed(0)}%` : `진행 ${MISSING_DISPLAY}`) : '확정')}</div>
    <div class="v">${f.delta_ratio == null ? `체결 ${MISSING_DISPLAY}` : `체결 ${pct(Number(f.delta_ratio) * 100, 1)}`} · ${f.price_return == null ? `가격 ${MISSING_DISPLAY}` : `가격 ${pct(Number(f.price_return) * 100, 2)}`}</div></div>`;
  setIfChanged('side-livepulse', `<div class="watch-pulse"><h3>지금 시장 펄스 <span class="note">공개봉 · ${j.direction?.regime ? esc(j.direction.regime) : MISSING_DISPLAY}</span></h3>
    <div class="watch-pulse-grid">${liveFlows.map(liveFlowCard).join('') || `<div class="pulse"><div class="k">수급</div><div class="v">${MISSING_DISPLAY}</div></div>`}
      <div class="pulse"><div class="k">구조 반응</div><div class="v">${structureRead.label ? esc(structureRead.label) : MISSING_DISPLAY}</div></div>
      <div class="pulse"><div class="k">데이터 품질</div><div class="v">${liveStructure.quality ? esc(liveStructure.quality) : MISSING_DISPLAY}</div></div></div></div>`);
  renderOrderBookCard(j);

  const flowRows = liveFlows.map(f =>
    `<tr><td>${esc(f.tf)}</td><td>${esc(f.state === 'forming' ? (isNum(f.progress_pct) ? `진행 ${Number(f.progress_pct).toFixed(0)}%` : `진행 ${MISSING_DISPLAY}`) : '확정')}</td>` +
    `<td>${f.delta_ratio != null ? pct(f.delta_ratio * 100, 1) : MISSING_DISPLAY}</td>` +
    `<td>${f.price_return != null ? pct(f.price_return * 100, 2) : MISSING_DISPLAY}</td>` +
    `<td>${f.last_closed?.delta_ratio != null ? pct(f.last_closed.delta_ratio * 100, 1) : MISSING_DISPLAY}</td>` +
    `<td>${f.age_s != null ? Number(f.age_s).toFixed(0) + '초' : MISSING_DISPLAY}</td></tr>`).join('');
  setIfChanged('side-flow', flowRows
    ? `<table class="zb"><tr><th>TF</th><th>상태</th><th>체결 델타</th><th>가격 반응</th><th>직전 확정 델타</th><th>수신</th></tr>${flowRows}</table>
       <div style="font-size:10.5px;color:var(--tertiary);margin-top:6px">진행봉은 preview이며 방향 점수에 확정 근거처럼 합산하지 않습니다.</div>`
    : '<div class="line" style="color:var(--secondary)">현재 공개봉 수급을 확인하지 못했습니다.</div>');
  const archivedFlowRows = (o.bar_flow || []).map(f =>
    `<tr><td>${esc(f.tf)}</td><td>${f.delta_ratio != null ? pct(f.delta_ratio * 100, 1) : MISSING_DISPLAY}</td>` +
    `<td>${f.delta_z != null ? Number(f.delta_z).toFixed(2) : MISSING_DISPLAY}</td><td>${f.cvd_slope != null ? Number(f.cvd_slope).toFixed(3) : MISSING_DISPLAY}</td>` +
    `<td>${f.divergence != null ? Number(f.divergence).toFixed(3) : MISSING_DISPLAY}</td></tr>`).join('');
  setIfChanged('side-archive-flow', archivedFlowRows ? `<div class="card t3"><h3>저장 수급 감사본 <span class="note">${isNum(o.age_min) ? esc(o.age_min) + '분 전' : MISSING_DISPLAY} · 현재 판단 미사용</span></h3>
    <table class="zb"><tr><th>TF</th><th>순매수</th><th>z</th><th>CVD 기울기</th><th>괴리</th></tr>${archivedFlowRows}</table></div>` : '');

  const volRows = (o.range_vol || []).map(x => `<tr><td>${esc(x.tf)}</td>
    <td>${x.gk_vol == null ? MISSING_DISPLAY : Number(x.gk_vol).toFixed(5)}</td>
    <td>${x.rs_vol == null ? MISSING_DISPLAY : Number(x.rs_vol).toFixed(5)}</td>
    <td>${x.gk_pct == null ? MISSING_DISPLAY : Number(x.gk_pct).toFixed(1)}</td>
    <td>${countDisplay(x.samples)}/${countDisplay(x.baseline_bars)}/${countDisplay(x.window_bars)}</td></tr>`).join('');
  const trendRows = (o.trend || []).map(x => {
    const emas = Object.entries(x.ema || {}).map(([p, v]) => `E${esc(p)} ${v == null ? MISSING_DISPLAY : num(v, 4)}`).join(' · ');
    return `<tr><td>${esc(x.tf)}</td><td>${emas || MISSING_DISPLAY}</td>
      <td>${x.slope_atr_per_bar == null ? MISSING_DISPLAY : Number(x.slope_atr_per_bar).toFixed(4)}</td>
      <td>${countDisplay(x.slope_lookback)}/${countDisplay(x.window_bars)}</td></tr>`;
  }).join('');
  setIfChanged('side-facts', (volRows || trendRows) ? `<div class="card t3"><h3>저장 파생 팩트
      <span class="note">봇 coherent 확정봉 계산 · 스냅샷 ${o.age_min != null ? esc(o.age_min) + '분 전' : MISSING_DISPLAY}</span></h3>
    ${volRows ? `<div style="font-size:11px;color:var(--secondary);margin:4px 0">범위 변동성</div><table class="zb"><tr><th>TF</th><th>GK</th><th>RS</th><th>GK 백분위</th><th>표본/기준/창</th></tr>${volRows}</table>` : ''}
    ${trendRows ? `<div style="font-size:11px;color:var(--secondary);margin:9px 0 4px">추세 팩트</div><table class="zb"><tr><th>TF</th><th>EMA</th><th>기울기(ATR/봉)</th><th>기울기창/전체창</th></tr>${trendRows}</table>` : ''}
    <div style="font-size:10.5px;color:var(--tertiary);margin-top:6px">현재 전략 판정이 아니라 저장된 관측 사실입니다. null은 0이 아니라 해당 계산의 기권입니다.</div></div>` : '');

  const planDist = (j.plan && planReferencePrice != null && j.plan.entry_low != null)
    ? ((j.plan.entry_low + (j.plan.entry_high ?? j.plan.entry_low)) / 2 / planReferencePrice - 1) * 100 : null;
  const pendingLegRows = (j.plan?.pending_legs || []).slice(1).map(x =>
    `<div class="kv"><span class="k">추가 진입 (${esc(x.role || x.leg_id)})</span>` +
    `<span class="v">${num(x.entry_low, 4)} ~ ${num(x.entry_high, 4)} · ${fmtTtl(x.ttl_min)}</span></div>`
  ).join('');
  setIfChanged('side-plan', j.plan ? `<div class="card"><h3>노리는 자리 <span class="note">대기 도면 — 트리거 전(포지션 아님)${lastStatus && lastStatus.bot_alive === false ? ' · 봇 정지 중 잔존 가능' : ''}</span></h3>
    <div class="line"><b>${esc(j.plan.strategy || '')}</b> · ${esc(j.plan.side)}
      ${planDist != null ? ` <span class="chip dim">진입까지 ${planDist > 0 ? '+' : ''}${planDist.toFixed(2)}%</span>` : ''}</div>
    <div class="kv"><span class="k">진입</span><span class="v">${num(j.plan.entry_low, 4)} ~ ${num(j.plan.entry_high, 4)}</span></div>
    ${pendingLegRows}
    <div class="kv"><span class="k">손절 (도면)</span><span class="v" style="color:var(--rise)">${num(j.plan.stop, 4)}</span></div>
    <div class="kv"><span class="k">익절1 (도면)</span><span class="v" style="color:var(--good)">${num(j.plan.tp1, 4)}${j.plan.tp1_zone ? ` <span style="color:var(--tertiary);font-size:11px">존 ${num(j.plan.tp1_zone.low, 0)}~${num(j.plan.tp1_zone.high, 0)}</span>` : ''}</span></div>
    ${j.plan.ttl_min != null ? `<div class="kv"><span class="k">TTL</span><span class="v">${fmtTtl(j.plan.ttl_min)}</span></div>` : ''}</div>` : '');

  const liveSourceAge = (live.sources || []).map(x => x.received_age_s).filter(x => x != null && isFinite(x));
  setIfChanged('side-deriv', `<div class="card t3"><h3>현재 파생 <span class="note">공개 GET · ${liveSourceAge.length ? Math.max(...liveSourceAge).toFixed(0) + '초 전' : MISSING_DISPLAY}</span></h3>
    <div class="kv"><span class="k">OI</span><span class="v">${oiOk ? num(live.open_interest, 0) : MISSING_DISPLAY}</span></div>
    <div class="kv"><span class="k">펀딩</span><span class="v">${fundingOk ? pct(live.funding_rate * 100, 4) : MISSING_DISPLAY}</span></div>
    <div class="kv"><span class="k">마크/지수 괴리</span><span class="v">${live.mark != null && live.index != null && Number(live.index) !== 0 ? pct((Number(live.mark) / Number(live.index) - 1) * 100, 3) : MISSING_DISPLAY}</span></div></div>`);

  setIfChanged('side-evidence', (o.evidence || []).map(t => `<div class="line">${esc(t)}</div>`).join('')
    || '<div class="line" style="color:var(--secondary)">기록 없음</div>');
}
function drawCandles(canvas, candles, markers, st, plan, tfMs, showMicro) {
  if (!canvas || !candles.length) return;
  const ctx = canvas.getContext('2d');
  const { W, Hh } = fitCanvasDpr(canvas, ctx);
  const PADR = 150, volH = Math.round(Hh * 0.12), priceH = Hh - volH - 8;
  // 구간 선별·역할 재분류·세로 창은 lightweight-charts 경로와 같은 판정을 쓴다(이원화 방지).
  const kept = watchChartLevels(st || {}, candles[candles.length - 1].c, showMicro);
  const { lo, hi } = watchChartRange(candles, kept, plan);
  const X = (i) => (i / (candles.length - 1)) * (W - PADR - 16) + 8;
  const Y = (v) => priceH - ((v - lo) / (hi - lo)) * (priceH - 20) - 10;
  const measuredVolumes = candles.filter(c => isNum(c.v)).map(c => Number(c.v));
  const vmax = Math.max(...measuredVolumes, 1);
  const bw = Math.max(2, (W - PADR - 24) / candles.length * 0.62);
  candles.forEach((c, i) => {
    if (!isNum(c.v)) return;
    const h = (Number(c.v) / vmax) * (volH - 4);
    ctx.fillStyle = c.c >= c.o ? 'rgba(255,69,58,0.28)' : 'rgba(10,132,255,0.28)';
    ctx.fillRect(X(i) - bw / 2, Hh - h - 2, bw, h);
  });
  const inRange = kept.filter(x => x.price >= lo && x.price <= hi);
  for (const x of inRange.filter(x0 => x0.layer === 'zone' && x0.high > x0.low)) {
    const top = Y(Math.min(hi, x.high)), bottom = Y(Math.max(lo, x.low));
    ctx.fillStyle = lvColor(x.role, 0.09);
    ctx.fillRect(0, top, W - PADR, Math.max(2, bottom - top));
  }
  for (const x of inRange.filter(x0 => x0.layer !== 'zone')) {
    // 단기 구간 = 얇은 파선 · 매물대 = 더 옅은 점선(구조 구간과 한눈에 구분).
    ctx.strokeStyle = lvColor(x.role, x.layer === 'micro' ? 0.3 : 0.22); ctx.lineWidth = 1;
    ctx.setLineDash(x.layer === 'micro' ? [4, 4] : [2, 6]);
    ctx.beginPath(); ctx.moveTo(0, Y(x.price)); ctx.lineTo(W - PADR, Y(x.price)); ctx.stroke();
  }
  const labeled = [];
  for (const x of inRange.filter(x0 => x0.layer === 'zone').sort((a, b) => Y(a.price) - Y(b.price))) {
    ctx.strokeStyle = lvColor(x.role, 0.8); ctx.lineWidth = x.weight; ctx.setLineDash([7, 5]);
    ctx.beginPath(); ctx.moveTo(0, Y(x.price)); ctx.lineTo(W - PADR + 4, Y(x.price)); ctx.stroke();
    // 우측 여백(150px)에는 좌표 한 줄이 한계라 근거(TF·합류·확인)는 아래 작은 줄로 내린다 —
    // 같은 사실을 lightweight-charts 는 축 라벨 제목(x.label)에 통째로 싣는다.
    labeled.push({ y: Y(x.price), color: lvColor(x.role, 0.95),
                   text: `${x.head} ${num(x.price, 1)}`, sub: x.sub });
  }
  if (plan) {
    // 이 도면은 항상 '대기'(트리거 전 시나리오 — 활성 포지션 SL/TP 아님, 2026-08-01 대표님
    // 실지적: 굵은 실선이 활성 손절처럼 읽혔다) — 얇은 점선 + '대기' 라벨로 완화.
    if (plan.stop != null && plan.stop >= lo && plan.stop <= hi) {
      ctx.strokeStyle = 'rgba(255,69,58,0.7)'; ctx.lineWidth = 1.4; ctx.setLineDash([4, 5]);
      ctx.beginPath(); ctx.moveTo(0, Y(plan.stop)); ctx.lineTo(W - PADR + 4, Y(plan.stop)); ctx.stroke();
      labeled.push({ y: Y(plan.stop), color: 'rgba(255,69,58,0.85)', text: '대기손절 ' + num(plan.stop, 1) });
    }
    if (plan.tp1 != null && plan.tp1 >= lo && plan.tp1 <= hi) {
      ctx.strokeStyle = 'rgba(48,209,88,0.7)'; ctx.lineWidth = 1.4; ctx.setLineDash([4, 5]);
      ctx.beginPath(); ctx.moveTo(0, Y(plan.tp1)); ctx.lineTo(W - PADR + 4, Y(plan.tp1)); ctx.stroke();
      labeled.push({ y: Y(plan.tp1), color: 'rgba(48,209,88,0.85)', text: '대기익절 ' + num(plan.tp1, 1) });
    }
    for (const band of watchEntryBands(plan)) {
      ctx.fillStyle = 'rgba(255,214,10,0.07)';
      ctx.fillRect(0, Math.min(Y(band.low), Y(band.high)), W - PADR,
        Math.abs(Y(band.high) - Y(band.low)) || 2);
    }
  }
  ctx.setLineDash([]);
  candles.forEach((c, i) => {
    const up = c.c >= c.o;
    ctx.strokeStyle = ctx.fillStyle = up ? '#FF453A' : '#0A84FF';
    ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.moveTo(X(i), Y(c.h)); ctx.lineTo(X(i), Y(c.l)); ctx.stroke();
    ctx.fillRect(X(i) - bw / 2, Math.min(Y(c.o), Y(c.c)), bw, Math.max(2, Math.abs(Y(c.c) - Y(c.o))));
  });
  const last = candles[candles.length - 1].c;
  ctx.strokeStyle = 'rgba(245,245,247,0.55)'; ctx.lineWidth = 1.2; ctx.setLineDash([3, 4]);
  ctx.beginPath(); ctx.moveTo(0, Y(last)); ctx.lineTo(W - PADR + 4, Y(last)); ctx.stroke(); ctx.setLineDash([]);
  labeled.push({ y: Y(last), color: '#F5F5F7', text: '현재 ' + num(last, 1), bold: true });
  labeled.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labeled.length; i++) {
    if (labeled[i].y - labeled[i - 1].y < 28) labeled[i].y = labeled[i - 1].y + 28;
  }
  for (const L of labeled) {
    const y = Math.min(Hh - 6, Math.max(16, L.y + 6));
    ctx.fillStyle = L.color; ctx.font = (L.bold ? '600 ' : '') + '17px -apple-system';
    ctx.fillText(L.text, W - PADR + 10, y);
    if (L.sub) {
      ctx.fillStyle = 'rgba(226,230,242,0.55)'; ctx.font = '11px -apple-system';
      ctx.fillText(L.sub, W - PADR + 10, Math.min(Hh - 1, y + 12));
    }
  }
  const t0 = candles[0].t, t1 = candles[candles.length - 1].t + tfMs;
  (markers || []).forEach(m => {
    const ts = Date.parse(m.ts); if (!(ts >= t0 && ts <= t1)) return;
    const i = Math.min(candles.length - 1, Math.max(0, Math.round((ts - t0) / tfMs)));
    ctx.fillStyle = '#FFD60A'; ctx.font = '22px -apple-system';
    ctx.fillText(m.entry ? '▲' : '▼', X(i) - 8, Y(m.price) + (m.entry ? 26 : -12));
  });
}
function mountTv(tvSymbol) {
  if (!tvSymbol) return;
  const key = tvSymbol + ':' + curTf;
  if (tvKey === key && window.TradingView) return;
  const make = () => {
    tvKey = key;
    const box = $('tv-box'); if (!box) return;
    box.innerHTML = '';
    new TradingView.widget({
      container_id: 'tv-box', symbol: tvSymbol, interval: TV_INTERVAL[curTf] || '15',
      theme: 'dark', style: '1', locale: 'kr', autosize: true,
      hide_side_toolbar: false, allow_symbol_change: false, save_image: false,
    });
  };
  if (window.TradingView) { make(); return; }
  if (!tvLoaded) {
    tvLoaded = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = 'https://s3.tradingview.com/tv.js';
      s.onload = resolve; s.onerror = reject;
      document.head.appendChild(s);
    });
  }
  tvLoaded.then(make).catch(() => {
    const box = $('tv-box');
    if (box) box.innerHTML = emptyState('차트 로드 실패', '네트워크 연결 후 TV 도구를 다시 켜세요.', '');
  });
}


function opportunityMarketContext(mv) {
  if (!mv || mv.available === false) return `<div class="line missing">${MISSING_DISPLAY} · ${esc((mv && mv.reason) || '시장관 미확인')}</div>`;
  const ranks = (mv.ranks || []).map(r => `<span class="chip">${esc(r.short)} ${esc(r.rank)}</span>`).join(' ');
  const longNames = (mv.long_short_names || []).map(x => `<span class="chip r">${esc(x)}</span>`).join(' ');
  const shortNames = (mv.short_short_names || []).map(x => `<span class="chip f">${esc(x)}</span>`).join(' ');
  return `<div class="line"><b>${esc(mv.bias_kr || '')}</b> <span class="sub">BTC 편향 · rev ${mv.revision ?? MISSING_DISPLAY}</span></div>` +
    `<div class="line"><span class="sub">롱 유니버스</span> ${longNames || '비어 있음'}</div>` +
    `<div class="line"><span class="sub">숏 유니버스</span> ${shortNames || '비어 있음'}</div>` +
    `<div class="line"><span class="sub">상대강도</span> ${ranks || MISSING_DISPLAY}</div>`;
}
async function loadOpportunityDecision() {
  const host = $('opportunity-decision'); if (!host) return;
  try {
    const [rf, rt] = await Promise.all([fetch('/api/funnel'), fetch('/api/trade')]);
    const fn = await rf.json(); const j = await rt.json();
    const sq = j.scenario_queue || {}; const rows = (sq.rows || []).filter(x => !x.expired && x.state !== 'expired');
    const scn = rows.slice(0, 12).map(x => `<tr><td>${esc(x.symbol)}</td><td>${esc(x.side)}</td><td>${esc(x.strategy || '')}</td><td>${num(x.entry_low, 4)}~${num(x.entry_high, 4)}</td><td>${num(x.stop, 4)}</td><td>${num(x.tp1, 4)}</td><td>${esc(x.state_kr || '')}</td><td>${fmtTtl(x.ttl_min)}</td></tr>`).join('');
    const gate = j.gate || {};
    const gateRows = (gate.recent || []).map(x => `<tr><td>${esc(fmtDeskTime(x.ts))}</td><td>${x.deny ? '<span class="f">거절</span>' : '<span class="r">승인</span>'}</td><td>${esc(x.strategy || '')}</td><td>${esc(x.regime || '')}</td><td>${esc(x.reasons || '')}</td></tr>`).join('');
    const reasons = (gate.top_reasons || []).map(x => `<div class="kv"><span class="k">${esc(x.label)}</span><span class="v">${num(x.count, 0)}건</span></div>`).join('');
    host.innerHTML = `<div data-card="decision-funnel" data-area="priority" data-tier="D">${funnelCard(fn, {tier:'t1'})}</div>` +
      `<div class="cols" style="margin-top:10px"><div class="col">` +
      `<div class="card t1" data-card="active-scenarios" data-area="priority" data-tier="D"><h3>활성 시나리오 <span class="note">대기·활성 ${rows.length}건</span></h3>${scn ? `<div class="xscroll"><table><tr><th>심볼</th><th>방향</th><th>전략</th><th>진입 밴드</th><th>손절</th><th>익절1</th><th>상태</th><th>TTL</th></tr>${scn}</table></div>` : emptyState('활성 시나리오 없음', '현재 원장에 대기·활성 진입 도면이 없습니다.', '')}</div>` +
      `</div><div class="col"><div class="card t1" data-card="gate-margins" data-area="priority" data-tier="D"><h3>게이트 사유·여유 <span class="note">최근 판정 + 원장 누적</span></h3>${gateRows ? `<div class="xscroll"><table><tr><th>시각</th><th>판정</th><th>전략</th><th>레짐</th><th>사유</th></tr>${gateRows}</table></div>` : '<div class="line">판정 기록 없음</div>'}${reasons}</div>` +
      `<div class="card t2" data-card="market-context" data-area="evidence" data-tier="C"><h3>결정 근거의 시장관 <span class="note">시장관은 주문 실행기가 아닙니다</span></h3>${opportunityMarketContext(j.market_view)}</div></div></div>`;
  } catch (e) { dataFail('opportunity-decision', '기회 판정', 'loadOpportunityDecision'); }
}
function loadOpportunity() {
  loadOpportunityDecision(); loadWatch(); loadBrief();
}
