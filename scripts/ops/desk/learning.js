/* 보유 전략 — 무기 매니페스트 SSOT + 실체결 성적 + 시나리오 큐 */
async function loadRoster() {
  try {
    const r = await fetch('/api/roster'); const j = await r.json();
    if (!j.available) { dataFail('roster-body', '보유 전략', 'loadRoster'); return; }
    const rows = j.rows || [];
    const withPerf = rows.filter(x => x.net_r != null);
    const best = withPerf[0];
    $('roster-strip').innerHTML =
      cell('보유 무기', j.count + '종', true) +
      cell('가동 중', rows.filter(x => x.active).length + '종') +
      cell('성적 표본 보유', withPerf.length + '종') +
      (best ? cell('기여 1위', `<span style="font-size:14px">${esc(best.name)}</span> ${fmtR(best.net_r)}`) : '') +
      cell('대기 도면', (() => {
        const measured = rows.filter(x => isNum(x.queued));
        return measured.length === rows.length
          ? measured.reduce((sum, x) => sum + Number(x.queued), 0) + '건'
          : `${MISSING_DISPLAY} (${measured.length}/${rows.length}건 유효)`;
      })());
    const btCells = (bts) => {
      if (!bts || !bts.length) return '<span style="color:var(--tertiary)">배치 성적 없음 — Replay Lab에서 전략 배치를 돌리면 여기에 붙습니다.</span>';
      // 어떤 관리로 채점된 성적인가 — 매뉴얼 id(+스텝 수)와 채점 권한. 매뉴얼은 있는데 모드가 없는
      // 행(batch_version 3)은 **격자와 함께 채점된 옛 성적표**이므로 '매뉴얼 전용'으로 읽히면 안 된다:
      // 그 부재를 명시적으로 라벨한다(없는 라벨을 지어내지도, 침묵하지도 않는다).
      const manualLabel = (t) => {
        if (!t.playbook) return '';
        const steps = t.playbook_steps ? `·${esc(t.playbook_steps)}스텝` : '·스텝없음';
        const mode = t.manage_mode === 'playbook_only'
          ? ' <span style="color:var(--tertiary)">매뉴얼 전용</span>'
          : (t.manage_mode ? ` <span style="color:var(--tertiary)">${esc(t.manage_mode)}</span>`
                           : ' <span style="color:var(--tertiary)">채점모드 미기재(구 성적표)</span>');
        return ` <span style="font-size:11px;color:var(--tertiary)">· 매뉴얼 ${esc(t.playbook)}${steps}</span>${mode}`;
      };
      // 과적합 가드(A6) — 창의 마지막 20%(홀드아웃)에서도 같은 부호였나. 라벨이 없는 행
      // (batch_version<=4)은 **측정 자체가 없었던** 성적표이므로 침묵하면 통과처럼 읽힌다:
      // 부재를 적는다. 두 구간 기대값도 함께 실어 라벨을 눈으로 검산할 수 있게 한다.
      const holdoutLabel = (t) => {
        if (!t.holdout) return ' <span style="font-size:11px;color:var(--tertiary)">· 홀드아웃 미측정(구 성적표)</span>';
        const both = t.holdout === 'is+oos+';
        const rs = (t.holdout_is_r != null && t.holdout_oos_r != null)
          ? ` (학습 ${Number(t.holdout_is_r).toFixed(2)}R / 홀드아웃 ${Number(t.holdout_oos_r).toFixed(2)}R)` : '';
        return ` <span style="font-size:11px;color:${both ? 'var(--secondary)' : 'var(--tertiary)'}">· 홀드아웃 ${esc(t.holdout_kr || t.holdout)}${rs}</span>`;
      };
      return bts.map(t => {
        if (t.verdict === 'measured') {
          const warn = (t.warnings || []).includes('small_sample') ? ' <span style="color:var(--tertiary)">·표본부족</span>' : '';
          return `<div class="line"><span style="font-family:var(--mono);font-size:11px;color:var(--tertiary)">${esc(t.dataset)}</span> — ${esc(t.closes)}청산 · 승률 ${t.win_rate_pct != null ? esc(t.win_rate_pct) + '%' : MISSING_DISPLAY} · ${fmtR(t.net_r)} · PF ${t.profit_factor != null ? Number(t.profit_factor).toFixed(2) : MISSING_DISPLAY}${t.max_dd_pct != null ? ' · MDD ' + esc(t.max_dd_pct) + '%' : ''}${warn}${manualLabel(t)}${holdoutLabel(t)}</div>`;
        }
        if (t.verdict === 'no_entry')
          return `<div class="line"><span style="font-family:var(--mono);font-size:11px;color:var(--tertiary)">${esc(t.dataset)}</span> — <span style="color:var(--secondary)">조건 발생 ${esc(t.candidates)}건, 진입 0 (트리거·게이트 미통과)</span></div>`;
        return `<div class="line"><span style="font-family:var(--mono);font-size:11px;color:var(--tertiary)">${esc(t.dataset)}</span> — <span style="color:var(--tertiary)">조건 발생 0 · 판정불가(이 심볼·구간에선 조건 미발생 — 전략 결함 아님)</span></div>`;
      }).join('');
    };
    const histCells = (hs) => {
      if (!hs || !hs.length) return '<span style="color:var(--tertiary)">기록 없음 — 백테스트가 돌 때마다 그 시점 소스 스냅샷과 성적이 누적됩니다.</span>';
      return hs.map(h => {
        const perf = h.closes ? `${h.closes}청산 · ${h.win_rate_pct != null ? '승률 ' + h.win_rate_pct + '% · ' : ''}${fmtR(h.net_r)}` : '<span style="color:var(--tertiary)">체결 없음</span>';
        // 같은 코드·같은 창이 매뉴얼/채점 권한만 달리 두 줄로 쌓인다 — 그 축을 화면에 적지 않으면
        // 두 측정이 같은 것처럼 보인다(원장 중복 판정 키와 같은 축).
        const scoring = [
          h.playbook ? `매뉴얼 ${h.playbook}` : null,
          h.manage_mode === 'playbook_only' ? '매뉴얼 전용'
            : (h.manage_mode || '채점모드 미기재(구 기록)'),
        ].filter(Boolean).join(' · ');
        return `<div class="line"><span style="font-family:var(--mono);font-size:11px;color:var(--tertiary)">${esc(fmtDeskTime(h.at))} · 코드 ${esc(h.source_sha)}</span> — ${esc(h.dataset)}${h.step ? ' · ' + esc(h.step) + '틱' : ''} — ${perf} <span style="font-size:11px;color:var(--tertiary)">· ${esc(scoring)}</span></div>`;
      }).join('');
    };
    const briefRow = (x) => {
      const b = x.brief;
      const body = b ? `
        <div class="kv"><span class="k" style="flex:none;width:88px">만든 이유</span><span style="text-align:left;flex:1">${esc(b.why || '')}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">진입</span><span style="text-align:left;flex:1">${esc(b.entry || '')}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">무효화·손절</span><span style="text-align:left;flex:1">${esc(b.invalidation || '')}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">타깃</span><span style="text-align:left;flex:1">${esc(b.target || '')}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">핵심 파라미터</span><span style="text-align:left;flex:1;color:var(--secondary)">${esc(b.params || '')}</span></div>`
        : '<div class="line" style="color:var(--secondary)">해설 준비 중 — 실코드 논지에서 추출 작업이 돌고 있습니다.</div>';
      // 분포 지표 = "크게 먹고 작게 잃나"의 재료. 못 만든 칸은 0 이 아니라 사유를 그대로 낸다.
      const dist = [
        `평균 승 ${isNum(x.avg_win_r) ? fmtR(x.avg_win_r) : whyText(x.avg_win_r_reason, '이긴 청산 표본 0건')}`,
        `평균 패 ${isNum(x.avg_loss_r) ? fmtR(x.avg_loss_r) : whyText(x.avg_loss_r_reason, '진 청산 표본 0건')}`,
        `손익비 ${isNum(x.payoff) ? Number(x.payoff).toFixed(2) : whyText(x.payoff_reason || x.perf_reason, '손익비 정의 불가')}`,
        `기대값 ${isNum(x.expectancy_r) ? fmtR(x.expectancy_r) : whyText(x.perf_reason, '표본 0건')}`,
      ].join(' · ') + (x.expectancy_note ? ` <span class="why">${esc(x.expectancy_note)}</span>` : '');
      return `<tr class="strat-detail" data-for="${esc(x.id)}" style="display:none"><td colspan="14" style="background:var(--surface-2);padding:12px 16px">
        ${body}
        <div class="kv"><span class="k" style="flex:none;width:88px">실체결 성적</span><span style="text-align:left;flex:1">${x.n ? `${x.n}건 · 승률 ${x.win_pct}% · 합계 ${x.net_r > 0 ? '+' : ''}${x.net_r}R${x.low_sample ? ' (표본 부족 — 단정 금지)' : ''}` : whyText(x.perf_reason, '표본 없음')}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">분포</span><span style="text-align:left;flex:1">${dist}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">백테스트</span><span style="text-align:left;flex:1">${btCells(x.backtests)}</span></div>
        <div class="kv"><span class="k" style="flex:none;width:88px">변천사</span><span style="text-align:left;flex:1">${histCells(x.history)}</span></div>
      </td></tr>`;
    };
    const tr = rows.map(x => `
      <tr class="strat-row" data-id="${esc(x.id)}" style="cursor:pointer" title="누르면 전략 해설">
      <td><div style="font-weight:600">${esc(x.name)} <span style="color:var(--tertiary);font-size:11px">▸</span></div><div style="font-family:var(--mono);font-size:10.5px;color:var(--tertiary)">${esc(x.id)}</div></td>
      <td>${esc(x.family)}</td><td>${esc(x.style)}</td><td style="white-space:nowrap">${esc(x.sides)}</td>
      <td style="color:var(--secondary)">${esc(x.regimes)}</td>
      <td>${countDisplay(x.n, '건')}${x.n > 0 && x.low_sample ? '<span style="color:var(--tertiary)"> ·표본부족</span>' : ''}</td>
      <td>${x.win_pct != null ? x.win_pct + '%' : MISSING_DISPLAY}</td>
      <td>${x.n ? `<span class="r">${num(x.wins, 0)}</span><span class="sub">·</span><span class="f">${num(x.losses, 0)}</span>`
              + (x.flat ? `<span class="sub" title="본전 청산(net-R 0) — 승도 패도 아니라 평균 승/패에서 제외">·본전 ${num(x.flat, 0)}</span>` : '')
            : `<span class="sub">${MISSING_DISPLAY}</span>`}</td>
      <td>${x.net_r != null ? fmtR(x.net_r) : MISSING_DISPLAY}</td>
      <td>${isNum(x.avg_net_r) ? fmtR(x.avg_net_r) : whyText(x.perf_reason, '표본 0건')}</td>
      <td>${isNum(x.payoff) ? Number(x.payoff).toFixed(2)
              : (x.payoff_reason ? whyText(x.payoff_reason)
                 : `<span class="why" title="${esc(x.perf_reason || '표본 0건')}">동일 사유</span>`)}</td>
      <td${x.expectancy_note ? ` title="${esc(x.expectancy_note)}"` : ''}>${isNum(x.expectancy_r) ? fmtR(x.expectancy_r)
              : `<span class="why" title="${esc(x.perf_reason || '표본 0건')}">동일 사유</span>`}</td>
      <td>${countDisplay(x.queued, '건')}</td>
      <td>${x.active ? '<span class="chip good">가동</span>'
          : x.observe_only ? '<span class="chip" title="PASSIVE_OBSERVE — 탐지·원장 기록은 계속, 진입만 하지 않음(2026-09-05 로스터)">관측 전용</span>'
          : `<span class="chip dim" title="${esc(x.disabled_reason || '')}">비활성</span>`}</td></tr>` + briefRow(x)).join('');
    // 자동 새로고침(페이지 폴링) 재렌더에도 열어둔 해설 유지(2026-08-01 대표님 실지적)
    const openIds = new Set([...$('roster-body').querySelectorAll('tr.strat-detail')]
      .filter(d => d.style.display !== 'none').map(d => d.getAttribute('data-for')));
    $('roster-body').innerHTML = `<div class="card"><h3>보유 전략 ${esc(j.count)}종 <span class="note">${esc(j.note || '')} · 행을 누르면 전략 해설</span></h3>
      <div class="xscroll"><table><tr><th>전략</th><th>계열</th><th>스타일</th><th>방향</th><th>허용 레짐</th><th>표본</th><th>승률</th><th>승·패·본전</th><th>합계 net-R</th><th>평균 net-R</th><th>손익비</th><th>기대값</th><th>대기 도면</th><th>상태</th></tr>${tr}</table></div>
      ${j.perf_note ? `<div class="fnote">${esc(j.perf_note)}</div>` : ''}</div>`;
    openIds.forEach(id => {
      const d = $('roster-body').querySelector(`tr.strat-detail[data-for="${id}"]`);
      if (d) d.style.display = 'table-row';
    });
    $('roster-body').querySelectorAll('tr.strat-row').forEach(row => {
      row.addEventListener('click', () => {
        const d = $('roster-body').querySelector(`tr.strat-detail[data-for="${row.getAttribute('data-id')}"]`);
        if (d) d.style.display = d.style.display === 'none' ? 'table-row' : 'none';
      });
    });
  } catch (e) { dataFail('roster-body', '보유 전략', 'loadRoster'); }
}
/* 학습 셀 졸업 승인 큐 — 봇 proof lane 제안을 quoted 로 표시, 승인 버튼만 사람 소관
   (강등·armed 유지는 봇 기계가 자동 처리 — 여기 버튼은 승격 전용). */
let gradPayloads = {}, gradNames = {};
async function loadGraduation() {
  const body = $('grad-body'); if (!body) return;
  try {
    const r = await fetch('/api/graduation'); const j = await r.json();
    if (!j.available) {
      body.innerHTML = `<div class="line" style="color:var(--secondary)">${esc(j.reason || '조회 실패')}</div>`;
      return;
    }
    const rows = j.proposals || [];
    if (!rows.length) {
      body.innerHTML = '<div class="line" style="color:var(--secondary)">대기 중인 졸업 제안 없음 — 섀도우 표본이 게이트(n_eff·LCB·단조성)를 넘으면 여기 제안이 뜹니다.</div>';
      return;
    }
    gradPayloads = {}; gradNames = {};
    body.innerHTML = rows.map((p, i) => {
      const c = p.cell;
      const name = `${c.strategy_id} · ${c.regime} · ${c.side} · ${c.style}`;
      const stats = `n_eff ${p.n_eff} · net-R ${p.shrunk_net_r} (LCB ${p.shrunk_lcb})` + (p.band ? ` · ${p.band}밴드` : '');
      if (p.already_applied)
        return `<div class="line"><span style="color:var(--tertiary)">✅ 반영됨</span> ${esc(name)} <span class="note">${esc(p.live_state)}</span></div>`;
      if (p.proposed_state === 'armed_tiered' && p.eligible) {
        gradPayloads[i] = p.apply_payload;
        gradNames[i] = name;
        return `<div class="line">🎓 <b>${esc(name)}</b> — ${esc(stats)}
          <button class="btn mini" style="margin-left:8px" onclick="gradApply(${i})">졸업 승인</button></div>`;
      }
      // DEMOTE 예고·비적격 제안 = 정보 전용(기계 소관)
      return `<div class="line" style="color:var(--secondary)">${p.proposed_state === 'demoted' ? '⬇ 강등 예정(자동)' : '⏳ 비적격'} ${esc(name)} — ${esc(stats)}${p.gate_failures.length ? ` · 미달: ${esc(p.gate_failures.join(', '))}` : ''}</div>`;
    }).join('');
  } catch (e) {
    body.innerHTML = '<div class="line" style="color:var(--secondary)">졸업 큐 조회 실패</div>';
  }
}
async function gradApply(i) {
  const payload = gradPayloads[i];
  if (!payload) return;
  const name = gradNames[i] || '미확인 셀';
  if (!confirm(`셀 [${name}] 졸업을 승인합니까?\n승인 즉시 이 셀의 진입 사이징이 tiered(실측 엣지 기반)로 전환됩니다.`)) return;
  try {
    const r = await fetch('/api/graduation_apply', { method: 'POST', headers: H, body: JSON.stringify(payload) });
    const j = await r.json();
    alert(j.ok ? j.note : `승인 실패: ${j.error || '알 수 없음'}`);
  } catch (e) { alert('승인 요청 실패: ' + e); }
  loadGraduation();
}
let selectedLogLevel = '', logRequest = 0;
async function loadLogs(level = selectedLogLevel) {
  selectedLogLevel = level;
  const request = ++logRequest;
  const el = $('log-view'); if (!el) return;
  if (!el.dataset.loaded) el.textContent = '불러오는 중…';
  document.querySelectorAll('[data-log-level]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.logLevel===level)));
  try {
    const r = await fetch('/api/logs?name=runtime&lines=120' + (level ? '&level=' + level : ''));
    const j = await r.json();
    if (request !== logRequest) return;
    el.textContent = (j.lines || []).join('\n') || '로그가 없습니다.';
    el.dataset.loaded = 'true';
  } catch (e) { if(request === logRequest) el.textContent = '로그 조회 실패 — ' + e; }
}


/* ══ 자가발전 ══ */
async function loadGrow() {
  try {
    const r = await fetch('/api/insights'); const j = await r.json();
    if (!j.available) { dataFail('grow-left', '자가발전 진단', 'loadGrow'); return; }
    const ins = j.insights || [];
    const nWarn = ins.filter(x => x.severity === '주의').length;
    const nSug = ins.filter(x => x.severity === '제안').length;
    $('grow-strip').innerHTML =
      cell('주의', `<span class="${nWarn ? 'r' : ''}">${nWarn}건</span>`, true) +
      cell('제안', `${nSug}건`, true) +
      cell('정보', ins.filter(x => x.severity === '정보').length + '건') +
      `<div class="cell"><span class="k">성격</span><span class="v sm">${esc(j.note || '')}</span></div>`;
    const sevChip = (s) => s === '주의' ? '<span class="chip bad">주의</span>'
      : (s === '제안' ? '<span class="chip warn">제안</span>' : '<span class="chip dim">정보</span>');
    $('grow-left').innerHTML = ins.length ? ins.map(x => `
      <div class="card">
        <h3>${sevChip(x.severity)} <span style="color:var(--label);font-size:13px">${esc(x.title)}</span></h3>
        <div class="line"><span style="color:var(--tertiary)">근거</span> — ${esc(x.evidence)}</div>
        <div class="line"><span style="color:var(--tertiary)">제안</span> — ${esc(x.action)}</div>
        ${(x.dials || []).length ? `<div class="line" style="border-top:1px solid var(--sep)">
          <span style="color:var(--tertiary)">다이얼</span> — ${x.dials.map(d => `<span class="chip" style="font-family:var(--mono);font-size:11px">${esc(d)}</span>`).join(' ')}</div>` : ''}
      </div>`).join('')
      : emptyState('진단 없음', '봇이 돌며 표본이 쌓이면 규칙 기반 제안이 여기에 나타납니다.', '');
    const st = (j.strategies || []).map(s0 =>
      `<tr><td style="font-family:var(--mono);font-size:11px">${esc(s0.engine)}</td><td>${esc(s0.n)}건${s0.low_sample ? '<span style="color:var(--tertiary)">·부족</span>' : ''}</td>` +
      `<td>${esc(s0.win_pct)}%</td><td>${fmtR(s0.net_r)}</td></tr>`).join('');
    const ov = j.dial_overrides;
    const ovRows = ov && typeof ov === 'object'
      ? Object.entries(ov).map(([k, v]) => `<div class="kv"><span class="k" style="font-family:var(--mono);font-size:11px">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('')
      : '';
    $('grow-right').innerHTML = `
      <div class="card t2"><h3>전략별 성적 <span class="note">실체결 · 먼지 제외</span></h3>
        ${st ? `<table><tr><th>전략</th><th>표본</th><th>승률</th><th>합계</th></tr>${st}</table>`
             : '<div class="line" style="color:var(--secondary)">표본 3건 이상 전략 없음</div>'}</div>
      <div class="card t3"><h3>다이얼 오버라이드</h3>
        ${ovRows || '<div class="line" style="color:var(--secondary)">runtime_tuning.json 없음 — 코드 기본값</div>'}
        <div class="line" style="color:var(--tertiary);font-size:11.5px">${esc(j.dial_note || '')}</div></div>
      <div id="llm-review-body"><div class="card t3"><h3>LLM 복기</h3>
        <div class="line" style="color:var(--secondary)">불러오는 중…</div></div></div>`;
    loadLlmReviews();
  } catch (e) { dataFail('grow-left', '자가발전 진단', 'loadGrow'); }
}

/* LLM 복기 — 구 :9102 전용이던 두 면(청산 채점 집계 · 관리 섀도우 비교)의 이관처.
   로컬 LLM 사후 관측이며 봇 매매·재판정에 쓰이지 않는다(라벨을 카드가 항상 들고 다닌다). */
async function loadLlmReviews() {
  const body = $('llm-review-body'); if (!body) return;
  try {
    const r = await fetch('/api/llm/reviews'); const j = await r.json();
    if (!j.available) {
      body.innerHTML = `<div class="card t3"><h3>LLM 복기</h3>
        <div class="line" style="color:var(--secondary)">${esc(j.reason || '조회 실패')}</div></div>`;
      return;
    }
    const rv = j.reviews || {}, ms = j.manage_shadow || {};
    const aggRows = (rv.by_strategy || []).map(a =>
      `<tr><td style="font-family:var(--mono);font-size:11px">${esc(a.signal || '')}</td><td>${num(a.n, 0)}건</td>` +
      `<td>${a.avg_signal_quality != null ? a.avg_signal_quality : MISSING_DISPLAY}</td>` +
      `<td>${a.avg_exit_timing != null ? a.avg_exit_timing : MISSING_DISPLAY}</td>` +
      `<td>${fmtR(a.total_pnl)}</td></tr>`).join('');
    const recentRows = (rv.recent || []).map(x => {
      const rev = x.review || {};
      return `<div class="line"><b>${esc(x.symbol || '')}</b> ${esc(x.direction || '')} · ${fmtR(x.pnl)}
        <span class="chip dim">신호 ${rev.signal_quality_score != null ? rev.signal_quality_score : MISSING_DISPLAY}</span>
        <span class="chip dim">청산타이밍 ${rev.exit_timing_score != null ? rev.exit_timing_score : MISSING_DISPLAY}</span>
        ${rev.lesson ? `<div style="color:var(--secondary);font-size:12px;margin-top:3px">${esc(rev.lesson)}</div>` : ''}</div>`;
    }).join('');
    const actRows = (ms.by_action || []).map(a =>
      `<tr><td>${esc(a.action || '')}</td><td>${num(a.count, 0)}건</td>` +
      `<td>${a.avg_confidence != null ? Number(a.avg_confidence).toFixed(2) : MISSING_DISPLAY}</td>` +
      `<td>${a.success_rate != null ? a.success_rate + '%' : MISSING_DISPLAY}</td></tr>`).join('');
    const msRecent = (ms.recent || []).slice(0, 6).map(x =>
      `<div class="line"><span class="chip ${x.success ? 'good' : 'warn'}">${x.success ? '봇 동의' : '봇 불일치'}</span>
        <b>${esc(x.symbol || '')}</b> → ${esc(x.action || '')}
        <span style="color:var(--tertiary);font-size:11px">${esc(String(x.tier || ''))}</span>
        <div style="color:var(--secondary);font-size:12px;margin-top:3px">${esc(x.reason || '')}</div></div>`).join('');
    body.innerHTML = `
      <div class="card t2"><h3>LLM 청산 복기 <span class="note">${countDisplay(rv.count, '건')} 채점 · 표시 전용(봇 매매 미사용)</span></h3>
        ${aggRows ? `<table class="zb"><tr><th>전략</th><th>표본</th><th>신호</th><th>청산타이밍</th><th>합계 net-R</th></tr>${aggRows}</table>`
                  : `<div class="line" style="color:var(--secondary)">${esc(rv.blank_reason || '')}</div>`}
        ${recentRows ? `<div style="margin-top:8px">${recentRows}</div>` : ''}
        <div class="line" style="color:var(--tertiary);font-size:11px">생산자 ${esc(rv.producer || '')}</div></div>
      <div class="card t2"><h3>AI 관리 섀도우 <span class="note">${countDisplay(ms.total, '건')} · 봇 판정과 비교(제안 실행 0)</span></h3>
        ${ms.total ? `
          <div class="kv"><span class="k">봇과 일치</span><span class="v">${ms.agree_pct != null ? ms.agree_pct + '%' : MISSING_DISPLAY}</span></div>
          <div class="kv"><span class="k">안전 clamp 가 막은 제안</span><span class="v">${num(ms.clamp_blocked, 0)}건</span></div>
          ${actRows ? `<table class="zb" style="margin-top:6px"><tr><th>LLM 액션</th><th>건수</th><th>평균확신</th><th>봇 동의율</th></tr>${actRows}</table>` : ''}
          ${msRecent}
          <div class="line" style="color:var(--tertiary);font-size:11px">불일치가 봇 오류를 뜻하지 않습니다 — 봇은 안전선을 포함한 판정이고 LLM 은 권한 없는 관측자입니다.</div>`
        : `<div class="line" style="color:var(--secondary)">${esc(ms.blank_reason || '')}</div>`}
        <div class="line" style="color:var(--tertiary);font-size:11px">생산자 ${esc(ms.producer || '')}</div></div>
      ${j.read_errors ? `<div class="card t3"><div class="line"><span class="chip bad">읽기 실패</span>
        <span style="color:var(--secondary);font-size:12px">${esc(JSON.stringify(j.read_errors))}</span></div></div>` : ''}`;
  } catch (e) {
    body.innerHTML = `<div class="card t3"><h3>LLM 복기</h3>
      <div class="line" style="color:var(--secondary)">조회 실패 — ${esc(String(e))}</div></div>`;
  }
}

async function loadLearningTradeEvidence() {
  const host = $('learning-trade'); if (!host) return;
  try {
    const [rt, rb] = await Promise.all([fetch('/api/trade'), fetch('/api/briefing').catch(() => null)]);
    const j = await rt.json(); let brief = {};
    if (rb) {
      try { brief = await rb.json(); } catch (_) { /* excursion 본체는 유지 */ }
    }
    const xc = j.excursion_census || {};
    const journalCards = (brief.sections || []).map(section => `<div class="card t2"><h3>${esc(section.title || '')}</h3>` +
      (section.lines || []).map(line => `<div class="line">${esc(line)}</div>`).join('') + `</div>`).join('');
    if (!xc.available) { host.innerHTML = `<div class="card t2" data-card="excursion-learning" data-area="detail" data-tier="G"><h3>MFE·MAE·포착률 근거</h3><div class="line missing">${MISSING_DISPLAY} · ${esc(xc.reason || 'excursion 원장 미확인')}</div></div>${journalCards}`; return; }
    const rows = (xc.coefficient_rows || []).map(x => `<tr><td>${esc(x.strategy || '')}</td><td>${esc(x.regime || '')}</td><td>${esc(x.side || '')}</td><td>${num(x.sample_count, 0)}</td><td>${isNum(x.n_eff) ? Number(x.n_eff).toFixed(1) : MISSING_DISPLAY}</td><td>${isNum(x.peak_giveback_q75_r) ? Number(x.peak_giveback_q75_r).toFixed(2) : MISSING_DISPLAY}</td></tr>`).join('');
    host.innerHTML = `<div class="card t2" data-card="excursion-learning" data-area="detail" data-tier="G"><h3>MFE·MAE·포착률 근거 <span class="note">청산 excursion ${num(xc.excursions, 0)}건</span></h3>${rows ? `<div class="xscroll"><table><tr><th>전략</th><th>레짐</th><th>방향</th><th>n</th><th>n_eff</th><th>반납 q75(R)</th></tr>${rows}</table></div>` : '<div class="line">측정 행 없음</div>'}<div class="fnote">${esc(xc.note || '')}</div></div>${journalCards}`;
  } catch (e) { dataFail('learning-trade', '학습 원장', 'loadLearningTradeEvidence'); }
}

function renderR4Policy(growth, risk) {
  const host = $('learning-r4'); if (!host) return;
  const growthBody = !growth.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(growth.reason || '성장 정책 조회 실패')}</div>`
    : growth.produced
    ? `<div class="kv"><span class="k">강건 로그 성장 하한</span><span class="v">${num(growth.robust_log_growth_lower_bound, 6)} / KST일</span></div>` +
      `<div class="kv"><span class="k">CVaR₀.₉₅ MDD</span><span class="v">${isNum(growth.cvar_mdd_0_95) ? (Number(growth.cvar_mdd_0_95) * 100).toFixed(2) + '%' : MISSING_DISPLAY}</span></div>` +
      `<div class="fnote">유효 ${countDisplay(growth.valid_kst_days, '일')} · 결측 ${countDisplay(growth.missing_kst_days, '일')}</div>`
    : `<div class="line missing"><span class="chip dim">미생산(${esc(growth.producer_slice)})</span> ${esc(growth.reason || '')}</div>`;
  const lanes = risk.baseline_by_lane || [];
  const missingLanes = risk.baseline_missing_by_lane || [];
  const malformedLanes = risk.baseline_malformed_by_lane || [];
  const laneCounts = rows => rows.map(row => `${esc(row.lane || '')} ${countDisplay(row.count, '건')}`).join(' · ');
  const laneRows = lanes.map(row => `<tr><td>${esc(row.lane || '')}</td><td>${countDisplay(row.evaluated_n, '건')}</td>` +
    `<td>${countDisplay(row.old_would_deny_n, '건')}</td><td>${countDisplay(row.old_deny_new_allowed_n, '건')}</td>` +
    `<td>${countDisplay(row.old_deny_new_deny_n, '건')}</td><td>${countDisplay(row.old_no_deny_new_allowed_n, '건')}</td>` +
    `<td>${countDisplay(row.old_no_deny_new_deny_n, '건')}</td></tr>`).join('');
  const total = risk.baseline_total || {};
  const censusBody = !risk.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(risk.reason || '리스크 정책 조회 실패')}</div>`
    : risk.baseline_census_produced && risk.baseline_ledger_available
    ? `${laneRows ? `<div class="xscroll"><table><tr><th>레인</th><th>계측</th><th>옛 정책 거부</th><th>옛 거부→신 정책 허용</th><th>양쪽 거부</th><th>옛 비거부→신 허용</th><th>옛 비거부→신 거부</th></tr>${laneRows}</table></div>` : `<div class="line missing">${MISSING_DISPLAY} · ${esc(risk.baseline_reason || 'geometry_json 계측 행 없음')}</div>`}` +
      `<div class="fnote">전체 계측 ${countDisplay(total.evaluated_n, '건')} · 옛 거부 ${countDisplay(total.old_would_deny_n, '건')} · 신 정책 허용 ${countDisplay(total.new_allowed_n, '건')} · baseline 평가불가 ${countDisplay(total.baseline_not_evaluable_n, '건')} · no-input ${countDisplay(total.new_no_inputs_n, '건')} · 결측 ${countDisplay(risk.baseline_missing_geometry_rows, '건')} (${laneCounts(missingLanes) || '없음'}) · 손상 ${countDisplay(risk.baseline_malformed_geometry_rows, '건')} (${laneCounts(malformedLanes) || '없음'}) · 타 버전 ${countDisplay(risk.baseline_unsupported_version_rows, '건')} · 레인 불일치 ${countDisplay(risk.baseline_lane_mismatch_rows, '건')} · PIT 제외 ${countDisplay(risk.baseline_future_unavailable_rows, '건')}</div>`
    : `<div class="line missing">${MISSING_DISPLAY} · S03 baseline census 생산자 미확인</div>`;
  const killBody = !risk.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(risk.reason || '재무 kill 조회 실패')}</div>`
    : risk.produced
    ? `<div class="kv"><span class="k">운용가치 UCB Δ</span><span class="v">${num(risk.continuation_value_ucb_delta, 6)}</span></div>` +
      `<div class="kv"><span class="k">e-process E_T</span><span class="v">${num(risk.e_process, 6)}</span></div>` +
      `<div class="kv"><span class="k">재무 kill 판정</span><span class="v">${esc(risk.financial_kill_decision || MISSING_DISPLAY)}</span></div>`
    : `<div class="line missing"><span class="chip dim">미생산(${esc(risk.producer_slice)})</span> ${esc(risk.reason || '')}</div>`;
  host.innerHTML = `<div class="cols half" style="margin-bottom:10px">` +
    `<div class="col"><div class="card t1" data-card="growth-policy-r4" data-area="priority" data-tier="D"><h3>${isNum(growth.evaluation_horizon_kst_days) ? Number(growth.evaluation_horizon_kst_days) : MISSING_DISPLAY} KST일 성장 정책 <span class="note">G̲ · CVaR₀.₉₅ MDD</span></h3>${growthBody}</div></div>` +
    `<div class="col"><div class="card t1" data-card="risk-policy-r4" data-area="priority" data-tier="D"><h3>리스크 정책 <span class="note">옛 기준 비교 ${risk.baseline_ledger_available ? '실집계(S03)' : '계측 없음(S03 생산자)'} · 재무 kill</span></h3>${censusBody}<div class="line" style="margin-top:6px"><b>재무 kill</b></div>${killBody}</div></div></div>`;
}

async function loadR4Policy() {
  const host = $('learning-r4'); if (!host) return;
  try {
    const [growthResponse, riskResponse] = await Promise.all([
      fetch('/api/growth_policy'), fetch('/api/risk_policy'),
    ]);
    renderR4Policy(await growthResponse.json(), await riskResponse.json());
  } catch (e) { dataFail('learning-r4', 'R4 성장·리스크 정책', 'loadR4Policy'); }
}

function loadLearning() {
  loadRoster(); loadR4Policy(); loadGrow(); loadGraduation(); loadLogs(''); loadLearningTradeEvidence();
}
