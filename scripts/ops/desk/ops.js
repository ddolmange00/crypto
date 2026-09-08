async function loadTrade() {
  try {
    // 비용 축(수수료·펀딩)은 /api/trade 가 아니라 계정 원장 표면(/api/overview)이 소유한다 —
    // 같은 producer(_costs_block)라 이원화가 아니다. 실패는 비치명(카드가 사유를 말한다).
    const [r, ro] = await Promise.all([fetch('/api/trade'), fetch('/api/overview').catch(() => null)]);
    const j = await r.json();
    if (!j.available) { dataFail('trade-left', '자동매매', 'loadTrade'); return; }
    let tradeOverview = {};
    let tradeCosts = { reason: '계정 원장(/api/overview) 조회 실패 — 비용 누계를 읽지 못했습니다.' };
    if (ro) {
      try {
        const ov = await ro.json();
        tradeOverview = ov;
        tradeCosts = ov.costs || { reason: ov.reason || '계정 원장에 비용 블록이 없습니다.' };
      } catch (_) { /* 위 기본 사유 유지 */ }
    }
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
    const todayZero = ['gate_decisions', 'fills', 'manage_decisions'].every(k => today[k] === 0);
    const perf = j.performance || {};
    const account = tradeOverview.account || {};
    $('trade-strip').innerHTML =
      cell('평가 자산', account.balance != null ? num(account.balance) : whyText(account.balance_reason, '계정 평가액 미확인'), true) +
      cell('시드 대비', account.return_pct != null ? pct(account.return_pct) : whyText(account.return_pct_reason, '시드 대비 수익률 미산출')) +
      cell('오늘 실현', fmtQuoteWithPct(perf.today_realized, perf.seed)) +
      cell('봇', bot.verdict ? `<b>${esc(bot.verdict)}</b>` : MISSING_DISPLAY) +
      cell('게이트(오늘)', countDisplay(today.gate_decisions, '건')) +
      cell('체결(오늘)', countDisplay(today.fills, '건')) +
      cell('관리(오늘)', countDisplay(today.manage_decisions, '건')) +
      `<div class="cell"><span class="k">KILL</span><span class="v sm">${killLine}</span></div>` +
      (kill.kill_entries && lastStatus && lastStatus.bot_alive
        ? `<div class="cell"><span class="k">모드</span><span class="v sm"><span class="chip warn">관측 모드 — 진입 차단 · 관측/시나리오 가동</span> <span style="color:var(--tertiary);font-size:11px">매매 시작 = 매매 ON</span></span></div>` : '') +
      (todayZero ? `<div class="cell"><span class="k">경보</span><span class="v sm"><span class="chip bad">오늘 산출 0</span></span></div>` : '');

    const positions = j.open_positions || [];
    const posRows = positions.map(p => {
      const dir = p.direction === 'LONG' || p.direction === 'long' ? '롱'
        : (p.direction === 'SHORT' || p.direction === 'short' ? '숏' : (p.direction || ''));
      const hold = p.hold_min != null ? Math.round(p.hold_min) + '분' : MISSING_DISPLAY;
      // 합성 PnL 출처(마크·미실현 basis)는 계획 문구 유무와 무관하게 항상 표기한다 —
      // 조건부였을 땐 계획 없는 포지션의 합성값이 원장 원문처럼 보였다(codex T2 S2).
      const provenance = `${p.mark_source ? ' · 마크: ' + p.mark_source : ''}${p.unrealized_basis ? ' · 미실현=표시합성' : ''}` +
        `${p.current_r_at ? ' · 진행 R 기준 ' + fmtDeskTime(p.current_r_at) : ''}${p.mae_r_basis ? ' · MAE 기준: ' + p.mae_r_basis : ''}`;
      const brief0 = (p.plan_brief || p.add_plan_note || provenance)
        ? `<tr><td colspan="16" style="color:var(--tertiary);font-size:11px;padding-top:0">${esc(p.plan_brief || '')}${p.add_plan_note ? ' · ' + esc(p.add_plan_note) : ''}${esc(provenance)}</td></tr>` : '';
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
      : emptyState('열린 포지션 없음', posEmptyMsg, '<button class="btn mini" type="button" onclick="go(\'opportunity\')">기회 화면 보기</button>');

    setIfChanged('trade-left', `<div class="card t1"><h3>열린 포지션·보호선 <span class="note">${positions.length}건</span></h3>${posPanel}</div>`);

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
    restoreFolds($('view-ops'));
  } catch (e) { dataFail('trade-left', '자동매매', 'loadTrade'); }
}

/* ══ 성과 ══ */
function verdictChip(x) {
  if (!x.verdict) return '';
  const cls = x.verdict === 'good' ? 'good' : (x.verdict === 'regret' ? 'warn' : 'dim');
  const tip = x.regret_kind_kr ? ` title="${esc(x.regret_kind_kr)}"` : '';
  return `<span class="chip ${cls}"${tip}>${esc(x.verdict_kr)}</span>`;
}
async function loadPerf() {
  loadPerfCharts();
  try {
    const [r, rb] = await Promise.all([fetch('/api/overview'), fetch('/api/briefing').catch(() => null)]);
    const j = await r.json(); let brief = {};
    if (rb) {
      try { brief = await rb.json(); } catch (_) { /* 성과 본체는 유지 */ }
    }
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
      <div class="card"><h3>최근 청산 <span class="note">실 ${s.real_closed ?? MISSING_DISPLAY} · 먼지 ${s.dust_closed ?? MISSING_DISPLAY} · 열림 ${j.open_count ?? MISSING_DISPLAY} · 복기=봇 판정</span></h3>
        ${fills ? `<table><tr><th>심볼</th><th>방향</th><th>net-R</th><th>복기</th><th>사유</th><th>시각</th></tr>${fills}</table>`
                : emptyState('청산 기록 없음', '표본이 쌓이면 여기에 복기와 함께 표시됩니다.', '')}</div>`);
    const costs = j.costs || {};
    const recent = brief.recent_days || [];
    const recentBasis = (brief.recent_days_denominator || {}).basis || 'KST 달력일(무거래일 포함)';
    const recentCard = recent.length ? `<div class="card t2"><h3>최근 7 KST 달력일 <span class="note">${esc(recentBasis)}</span></h3><table>` +
      `<tr><th>날짜</th><th>청산</th><th>합계 net-R</th></tr>` +
      recent.map(d => `<tr><td>${esc(d.date || MISSING_DISPLAY)} KST</td>` +
        `<td>${calendarMetricDisplay(d, 'count', value => num(value, 0) + '건')}</td>` +
        `<td>${calendarMetricDisplay(d, 'net_r_sum', fmtR)}</td></tr>`).join('') + `</table></div>` : '';
    setIfChanged('perf-right',
      (regrets ? `<div class="card"><h3>오늘 아쉬운 청산</h3>${regrets}</div>`
               : `<div class="card t3"><h3>오늘 아쉬운 청산</h3><div class="line" style="color:var(--secondary)">오늘 아쉬움 판정 없음</div></div>`)
      + recentCard + costsCard(costs, 't2'));
    // strip filled also by charts KPI — base here. 비용 축 4셀은 운영 탭 카드와 **같은 값**
    // (같은 _costs_block producer)이며, 근거 문장(basis)은 우측 비용 축 카드가 들고 있다.
    window._perfBaseStrip =
      cell('누적 수익률', a.return_pct != null ? pct(a.return_pct) : MISSING_DISPLAY, true) +
      cell('잔고', a.balance != null ? num(a.balance) : MISSING_DISPLAY) +
      cell('누적 실현', fmtQuoteWithPct(a.total_realized_net, a.seed)) +
      cell('오늘 실현', fmtQuoteWithPct(a.today_realized, a.seed)) +
      cell('승률 · 평균 R', `${s.win_rate_real != null ? Number(s.win_rate_real).toFixed(1) + '%' : MISSING_DISPLAY}${s.avg_r_real != null ? ' · ' + Number(s.avg_r_real).toFixed(2) + 'R' : ''}`) +
      `<div class="cell"><span class="k">누적 수수료</span><span class="v${isNum(costs.fees_paid) ? '' : ' sm'}">${isNum(costs.fees_paid) ? num(costs.fees_paid, 2) : whyText(costs.fees_reason || costs.reason, '수수료 누계 미확인')}</span></div>` +
      `<div class="cell"><span class="k">펀딩</span><span class="v${isNum(costs.funding_pnl) ? '' : ' sm'}">${isNum(costs.funding_pnl) ? fmtQuote(costs.funding_pnl) : whyText(costs.funding_reason || costs.reason, '펀딩 누계 미확인')}</span></div>` +
      `<div class="cell"><span class="k">수수료/실현손실</span><span class="v${isNum(costs.fee_share_of_realized_loss) ? '' : ' sm'}">${isNum(costs.fee_share_of_realized_loss) ? Number(costs.fee_share_of_realized_loss).toFixed(1) + '%' : whyText(costs.fee_share_reason || costs.reason, '비율 정의 불가')}</span></div>` +
      `<div class="cell"><span class="k">비용 차감 net</span><span class="v${isNum(costs.net_after_costs) ? '' : ' sm'}">${isNum(costs.net_after_costs) ? fmtQuote(costs.net_after_costs) : whyText(costs.reason, '순손익 미산출')}</span></div>`;
    paintPerfStrip();
  } catch (e) { dataFail('perf-left', '성과', 'loadPerf'); }
}
function paintPerfStrip() {
  const extra = window._perfExtraStrip || '';
  $('perf-strip').innerHTML = (window._perfBaseStrip || '') + extra;
}
document.getElementById('perf-period').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-p]');
  if (!b) return;
  perfPeriod = b.getAttribute('data-p');
  document.querySelectorAll('#perf-period button').forEach(x => x.classList.toggle('on', x === b));
  // 기간이 바뀌면 창을 새 데이터에 맞춰야 한다 — 호스트를 다시 만들어 fitContent 를 태운다.
  if (lastPerfSeries) renderPerfCharts(lastPerfSeries, true);
});


function loadOps() { loadTrade(); loadPerf(); }
