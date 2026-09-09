/* ══ 백테스트 ══ */
let btSetup = null;
let btLoadSequence = 0, btRunPending = false;
const btDatesByDataset = new Map();
let btFormDataset = '';
function btView() { return typeof deskViews === 'undefined' ? 'run' : (deskViews.backtest || 'run'); }
function btActive(view) { return curPage === 'backtest' && !document.hidden && (!view || btView() === view); }
function btStopPolling() {
  if (btPollTimer) { clearInterval(btPollTimer); btPollTimer = null; }
}
function btRememberDates() {
  if (btFormDataset && $('bt-start-date') && $('bt-end-date')) {
    btDatesByDataset.set(btFormDataset, [$('bt-start-date').value, $('bt-end-date').value]);
  }
}
function btDatasetChanged() {
  btRememberDates();
  btFormDataset = $('bt-dataset')?.value || '';
  const ds = (btSetup?.datasets || []).find(d => d.id === btFormDataset);
  const dates = btDatesByDataset.get(btFormDataset) || [ds?.start || '', ds?.end || ''];
  ['bt-start-date', 'bt-end-date'].forEach((id, i) => {
    const input = $(id); if (!input) return;
    input.min = ds?.start || ''; input.max = ds?.end || '';
    input.value = dates[i]; input.disabled = !ds;
  });
  btValidateRun();
}
function btValidateRun() {
  const ds = (btSetup?.datasets || []).find(d => d.id === $('bt-dataset')?.value);
  const start = $('bt-start-date'), end = $('bt-end-date');
  const bundle = $('bt-bundle')?.value || '';
  const strategy = $('bt-strategy');
  if (strategy) strategy.disabled = !!bundle;
  let error = '';
  if (!ds) error = '사용할 데이터셋을 선택해 주세요.';
  else if (ds.missing > 0) error = '필수 파일 누락 여부를 확인해야 하는 데이터셋입니다. 실행기가 완전성을 검증합니다.';
  // Missing optional archive files are allowed by the existing runner.
  let invalid = !ds;
  if (bundle && !(btSetup?.bundles || []).some(b => b.valid && b.file === bundle)) {
    error = '선택한 번들을 사용할 수 없습니다. 다시 선택해 주세요.'; invalid = true;
  } else if (!bundle && strategy?.value && !(btSetup?.strategies || []).some(s => s.id === strategy.value)) {
    error = '선택한 전략을 사용할 수 없습니다. 다시 선택해 주세요.'; invalid = true;
  }
  if (ds && (!start?.value || !end?.value)) { error = '시작일과 종료일을 모두 입력해 주세요.'; invalid = true; }
  else if (ds && (start.value < ds.start || end.value > ds.end || start.value > end.value || !start.validity.valid || !end.validity.valid)) {
    error = `UTC ${ds.start} ~ ${ds.end} 안에서 시작일 ≤ 종료일로 선택해 주세요.`; invalid = true;
  }
  const note = $('bt-date-error'); if (note) note.textContent = error;
  const button = $('bt-run-button');
  if (button) button.disabled = invalid || btRunPending || btSetup?.run?.status === 'running';
  return !invalid;
}
async function genBundle(draftId, btn) {
  if (btn) { btn.disabled = true; btn.textContent = '생성 중…'; }
  toast('번들 생성 중 — 로컬 AI(최대 1~2분)…');
  try {
    const r = await fetch('/api/bundle_generate', { method: 'POST', headers: H, body: JSON.stringify({ draft_id: draftId }) });
    const j = await r.json();
    if (j.ok) toast(`번들 저장됨 — ${j.bundle_id} (${j.strategy_id}, 관리 ${j.steps}스텝)`);
    else toast('생성 거절 — ' + (j.error || '사유 미확인'));
  } catch (e) { toast('생성 실패 — ' + e); }
  if (btn) { btn.disabled = false; btn.textContent = '번들 생성'; }
  loadBtest();
}
function btProgressNote(st) {
  const fmtDur = (s) => s == null ? MISSING_DISPLAY : (s >= 3600 ? Math.floor(s / 3600) + '시간 ' + Math.round((s % 3600) / 60) + '분' : s >= 60 ? Math.round(s / 60) + '분' : s + '초');
  if (st.progress_pct == null || !isNum(st.total_ticks)) return st.reason || `진행 상황 ${MISSING_DISPLAY}`;
  return `${st.progress_pct}% — ${countDisplay(st.ticks_done)} / ${countDisplay(st.total_ticks)}틱 · 경과 ${fmtDur(st.elapsed_seconds)} · 예상 잔여 ${fmtDur(st.eta_seconds)}`;
}
async function loadBtest() {
  if (!btActive()) { btStopPolling(); return; }
  const view = btView(), sequence = ++btLoadSequence;
  if (view !== 'run') btStopPolling();
  try {
    const [setup, j] = await Promise.all([
      fetch('/api/replay/setup').then(r => { if (!r.ok) throw new Error('설정 조회 실패'); return r.json(); }),
      view === 'drafts' ? fetch('/api/bundle_drafts').then(r => { if (!r.ok) throw new Error('초안 조회 실패'); return r.json(); }) : Promise.resolve({drafts: []}),
    ]);
    if (!btActive(view) || sequence !== btLoadSequence) return;
    btSetup = setup;
    const drafts = j.drafts || [];
    const run = setup.run || {};
    $('btest-meta').textContent = run.status === 'running' ? '재생 중…' : 'Replay Lab';

    /* 좌측 하단(전략 세트 인식)은 nl 카드 아래 — btest-left-extra 에 */
    const strategies = setup.strategies || [];
    const validBundles = (setup.bundles || []).filter(b => b.valid).length;
    $('btest-strip').innerHTML =
      cell('상태', run.status === 'running' ? '<span class="r">재생 중</span>'
        : (run.status === 'error' ? '<span class="f">실패</span>' : (run.status === 'done' ? '완료' : '대기')), true) +
      cell('데이터셋', (setup.datasets || []).length + '개') +
      cell('전략', strategies.length + '종') +
      cell('번들', `${validBundles}개${(setup.bundles || []).length > validBundles ? ` <span class="f">(깨짐 ${(setup.bundles || []).length - validBundles})</span>` : ''}`);
    if (view === 'compare') { btRenderVariationForm(strategies); await btLoadEntries(); return; }
    if (view === 'drafts') {
      const stratOptions = ['<option value="">— 전략 세트 훑어보기 (재생 자체는 전 무기) —</option>']
        .concat(strategies.map(s => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.style)} · ${esc(s.sides)}</option>`)).join('');
      const extra = $('btest-left-extra');
      const draftSignature = JSON.stringify([strategies, drafts]);
      if (extra?.getAttribute('data-sig') === draftSignature && $('bt-strat')) return;
      const selectedStrat = $('bt-strat')?.value || '';
      if (extra) extra.innerHTML = `
        <div class="card t2"><h3>전략 세트 인식 <span class="note">무기 = 전략+시나리오+관리 한 세트 · 해설 = 실코드 논지</span></h3>
          <select id="bt-strat" class="btn" style="width:100%;text-align:left" onchange="btShowStrat()">${stratOptions}</select>
          <div id="bt-strat-detail" style="margin-top:8px"></div></div>
        <div class="card t3"><h3>자연어 초안 큐 <span class="note">초안 → 번들 생성(로컬 AI · WEAPON_FORMAT §4 검증) → 백테스트 '번들' 드롭다운</span></h3>
          ${(() => {
            const gen = new Map(drafts.filter(d => d.type === 'bundle_generated').map(d => [d.draft_id, d]));
            const rows = drafts.filter(d => d.text);
            return rows.slice(0, 4).map(d => {
              const g = gen.get(d.draft_id);
              const draftId = Number(d.draft_id);
              const canGenerate = Number.isSafeInteger(draftId) && draftId >= 0;
              return `<div class="line" style="display:flex;gap:8px;align-items:baseline">
                <b style="flex:none">#${esc(d.draft_id)}</b>
                <span style="flex:1;color:var(--secondary);font-size:12px">${esc((d.text || '').slice(0, 80))}</span>
                ${g ? `<span class="chip good" title="${esc(g.file || '')}">번들 ${esc(g.bundle_id || '')}</span>`
                    : (canGenerate ? `<button class="btn mini" type="button" onclick="genBundle(${draftId}, this)">번들 생성</button>` : '<span class="chip bad">초안 ID 오류</span>')}
              </div>`;
            }).join('') || '<div class="line" style="color:var(--secondary)">비어 있음</div>';
          })()}</div>`;
      if (extra) extra.setAttribute('data-sig', draftSignature);
      if ($('bt-strat')) { $('bt-strat').value = selectedStrat; btShowStrat(); }
      return;
    }

    /* 우측: 실행 콘솔 + 결과 */
    const ds = setup.datasets || [];
    const dsOptions = ds.map(d =>
      `<option value="${esc(d.id)}">${esc(d.symbol)} · ${esc(d.start)} ~ ${esc(d.end)} · ${esc(d.files - d.missing)}/${esc(d.files)}파일</option>`).join('');
    const progressPct = Number.isFinite(Number(run.progress_pct)) ? Math.max(0, Math.min(100, Number(run.progress_pct))) : 0;
    const runBox = run.status === 'running'
      ? `<div class="line"><span class="chip warn">재생 중</span> ${esc(run.dataset || '')}</div>
         <div id="bt-progress" style="margin-top:8px">
           <div style="height:6px;border-radius:3px;background:var(--surface-2);overflow:hidden">
              <div id="bt-bar" style="height:100%;width:${progressPct}%;border-radius:3px;background:var(--primary);transition:width .8s ease"></div>
           </div>
           <div id="bt-progress-note" style="margin-top:6px;font-size:12px;color:var(--secondary)">${esc(btProgressNote(run))}</div>
         </div>`
      : run.status === 'error'
        ? `<div class="line"><span class="chip bad">실패</span> <span style="color:var(--secondary)">${esc(run.error || '')}</span></div>`
        : '';
    const right = $('btest-right');
    const signature = JSON.stringify([ds, strategies, setup.bundles, setup.note]);
    if (right.getAttribute('data-sig') !== signature || !$('bt-run-state')) {
      btRememberDates();
      const selected = ['bt-dataset', 'bt-strategy', 'bt-bundle'].map(id => $(id)?.value);
      const focused = document.activeElement?.id;
      right.innerHTML = `
        <div class="card t1"><h3>백테스트 실행 <span class="note">봇 실코드 재생 · 격리 저장소 · 체결 등급 표기</span></h3>
          ${ds.length ? `
            <div class="kv"><label class="k" for="bt-dataset">데이터셋</label><span class="v" style="flex:1;text-align:right"><select id="bt-dataset" class="btn" style="max-width:100%" onchange="btDatasetChanged()">${dsOptions}</select></span></div>
            <div class="kv"><label class="k" for="bt-start-date">시작일 · UTC</label><input id="bt-start-date" type="date" required class="btn" aria-describedby="bt-date-help bt-date-error" oninput="btRememberDates();btValidateRun()"></div>
            <div class="kv"><label class="k" for="bt-end-date">종료일 · UTC</label><input id="bt-end-date" type="date" required class="btn" aria-describedby="bt-date-help bt-date-error" oninput="btRememberDates();btValidateRun()"></div>
            <p id="bt-date-help" class="fnote">봉 마감 날짜 기준 UTC 시작일 00:00부터 종료일 23:59:59.999까지 포함합니다. 마지막 봉은 다음 날 00:00에 판정합니다. 이전 봉은 지표 계산에만 사용하며, 저장된 관측을 추가하거나 변경하지 않습니다.</p>
            <div id="bt-date-error" class="fnote" role="status" aria-live="polite"></div>
            <div class="kv"><label class="k" for="bt-strategy">전략</label><span class="v" style="flex:1;text-align:right"><select id="bt-strategy" class="btn" style="max-width:100%" onchange="btValidateRun()">
              <option value="">전 무기 (${(setup.strategies || []).length}종 동시 — 실전 조합)</option>
              ${(setup.strategies || []).map(s => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.style)}</option>`).join('')}
            </select></span></div>
            <div class="kv"><label class="k" for="bt-bundle">번들</label><span class="v" style="flex:1;text-align:right"><select id="bt-bundle" class="btn" style="max-width:100%" onchange="btValidateRun()">
              <option value="">없음 (관리 매뉴얼 없이 — 순수 전략)</option>
              ${(setup.bundles || []).map(b => {
                const overrideLabel = b.overrides ? ` · 파라미터 변주 ${b.overrides}개` : '';
                return b.valid
                  ? `<option value="${esc(b.file)}">${esc(b.bundle_id)} — ${esc(b.strategy_id)} · 스텝 ${esc(b.steps)}${esc(overrideLabel)}</option>`
                  : `<option value="" disabled>⚠ ${esc(b.file)}: ${esc(b.error)}</option>`;
              }).join('')}
            </select></span></div>
            <div class="fnote">번들을 고르면 번들에 저장된 전략·파라미터·관리 매뉴얼로 실행합니다.</div>
            <div class="btnrow" style="margin-top:10px">
              <button id="bt-run-button" type="button" class="btn primary" onclick="btRun()">백테스트 실행</button>
              <span style="color:var(--tertiary);font-size:12px">${esc(setup.note || '')}</span>
            </div>` : '<div class="line" style="color:var(--secondary)">데이터셋이 없습니다 — 아카이브 다운로드가 먼저입니다.</div>'}
          <div id="bt-run-state" role="status" aria-live="polite"></div></div>
        <div id="bt-result"></div>`;
      right.setAttribute('data-sig', signature);
      ['bt-dataset', 'bt-strategy', 'bt-bundle'].forEach((id, i) => {
        if (selected[i] !== undefined && $(id)) {
          if (selected[i] && !Array.from($(id).options).some(o => o.value === selected[i])) {
            $(id).add(new Option('이전 선택 사용 불가 — 다시 선택해 주세요', selected[i]));
          }
          $(id).value = selected[i];
        }
      });
      btFormDataset = '';
      btDatasetChanged();
      if (focused && $(focused)) $(focused).focus({preventScroll: true});
    }
    $('bt-run-state').innerHTML = runBox;
    const resultSignature = JSON.stringify(run.report || null);
    if ($('bt-result').getAttribute('data-sig') !== resultSignature) {
      $('bt-result').innerHTML = run.report ? btRenderReport(run.report) : '';
      $('bt-result').setAttribute('data-sig', resultSignature);
    }
    btValidateRun();
    if (run.status !== 'running') btStopPolling();
    if (run.status === 'running' && !btPollTimer) {
      btPollTimer = setInterval(async () => {
        if (!btActive('run')) { btStopPolling(); return; }
        try {
          const st = await (await fetch('/api/replay/status')).json();
          if (!btActive('run')) { btStopPolling(); return; }
          if (st.status !== 'running') { btStopPolling(); loadBtest(); return; }
          const bar = document.getElementById('bt-bar');
          const note = document.getElementById('bt-progress-note');
          if (bar && st.progress_pct != null) bar.style.width = st.progress_pct + '%';
          if (note) note.textContent = btProgressNote(st);
        } catch (e) {
          // 진행 폴링 실패를 침묵하면 멈춘 진행바가 "진행 중"으로 보인다(T2 검수) — 사유 표기.
          const note = document.getElementById('bt-progress-note');
          if (note) note.textContent = `진행 조회 실패(${e && e.message ? e.message : e}) — 재시도 중`;
        }
      }, 5000);
    }
  } catch (e) {
    if (!btActive(view) || sequence !== btLoadSequence) return;
    // Keep editable fields and selections intact during a transient polling failure.
    $('btest-meta').textContent = '조회 실패 — ' + String(e);
  }
}
function btShowStrat() {
  const id = $('bt-strat').value;
  const s = ((btSetup || {}).strategies || []).find(x => x.id === id);
  const b = s && s.brief;
  $('bt-strat-detail').innerHTML = !s ? '' : b ? `
    <div class="line"><b>${esc(s.name)}</b> <span class="chip dim">${esc(s.family)}</span> <span class="chip dim">${esc(s.style)}</span> <span class="chip dim">${esc(s.sides)}</span></div>
    <div class="kv"><span class="k" style="flex:none;width:80px">만든 이유</span><span style="text-align:left;flex:1">${esc(b.why)}</span></div>
    <div class="kv"><span class="k" style="flex:none;width:80px">진입</span><span style="text-align:left;flex:1">${esc(b.entry)}</span></div>
    <div class="kv"><span class="k" style="flex:none;width:80px">포지션 관리</span><span style="text-align:left;flex:1">${esc(b.invalidation)} ${esc(b.target)}</span></div>`
    : '<div class="line" style="color:var(--secondary)">해설 없음</div>';
}
async function btRun() {
  if (!btActive('run') || btRunPending || !btValidateRun()) return;
  const dataset = $('bt-dataset') ? $('bt-dataset').value : '';
  if (!dataset) return;
  const bundle = $('bt-bundle') ? $('bt-bundle').value : '';
  const strategy = bundle ? '' : ($('bt-strategy') ? $('bt-strategy').value : '');
  const start_date = $('bt-start-date').value, end_date = $('bt-end-date').value;
  const scope = bundle ? `번들 ${bundle}` : (strategy ? `전략 ${strategy}` : '전 무기');
  if (!confirm(`UTC ${start_date} ~ ${end_date} 백테스트를 실행합니까? (${scope} — 이 컴퓨터에서 실행)`)) return;
  btRunPending = true; btValidateRun();
  try {
    const r = await fetch('/api/replay/run', { method: 'POST', headers: H, body: JSON.stringify({ dataset, strategy, bundle, start_date, end_date }) });
    const j = await r.json();
    toast(j.error ? '실패 — ' + j.error : '재생 시작');
  } catch (e) { toast('실패 — ' + e); }
  finally { btRunPending = false; btValidateRun(); }
  setTimeout(loadBtest, 800);
}
function btRenderReport(rep) {
  if (!rep) return '';
  const f = rep.funnel || {}, e = rep.economics || {}, fi = rep.fidelity || {};
  // 데이터셋 3필드는 리포트에서 ``rep.dataset`` 아래에 산다(driver.ReplayReport.as_document) —
  // 최상위로 읽던 기존 코드는 digest·창을 **항상 빈칸**으로 렌더했다(조용한 빈 화면, 선행 결함).
  const ds = rep.dataset || {};
  const utcTime = value => {
    const at = value ? new Date(value) : null;
    return at && Number.isFinite(at.getTime()) ? at.toISOString().slice(0, 19).replace('T', ' ') : MISSING_DISPLAY;
  };
  // 이 성적이 어떤 관리 권한으로 나왔는가. 키가 없는 옛 리포트(판 1)는 격자와 함께 채점된 것이므로
  // '매뉴얼 전용'으로 읽히면 안 된다 — 부재를 명시한다.
  const mode = rep.manage_mode === 'playbook_only' ? '매뉴얼 전용(격자 재량 억제)'
    : (rep.manage_mode === 'lattice' ? '격자(라이브 거울)'
      : (rep.manage_mode || '채점모드 미기재(구 성적표)'));
  // 억제 크기(report_version 4, CR-4 MAJOR-2): "격자를 껐다"만이 아니라 얼마나 껐는지를 화면이
  // 말한다. 키 부재 = 크기 미기재 구 성적표(0으로 위장하지 않는다). 범위 한계는 note(마우스 오버).
  const sup = (rep.funnel || {}).manage_suppressed_by_action;
  const supLine = (rep.manage_mode !== 'playbook_only' && !sup) ? '' : (() => {
    // 격자(lattice) 런의 빈 dict 는 "측정된 0"이 아니라 "억제 게이트 자체가 미가동"이다
    // (판 5 계약 — quant REFUTE 2026-09-03). 0건으로 표기하면 매뉴얼-only 행과 한 축으로 오독된다.
    const body = !sup ? '크기 미기재(구 성적표)'
      : (Object.keys(sup).length
        ? Object.entries(sup).map(([k, v]) => `${esc(k)} ${v}건`).join(' · ') + ' <span style="color:var(--tertiary)">(하한 — 근거는 마우스 오버)</span>'
        : (rep.manage_mode === 'lattice' ? '해당 없음(격자 실행 — 억제 게이트 미가동)' : '0건'));
    return `<div class="kv"><span class="k">격자 억제</span><span class="v" style="font-size:12px" title="${(rep.manage_mode_note || '').replace(/"/g, '&quot;')}">${body}</span></div>`;
  })();
  const winRate = isNum(e.wins) && isNum(e.losses) && (Number(e.wins) + Number(e.losses)) > 0
    ? (Number(e.wins) / (Number(e.wins) + Number(e.losses)) * 100).toFixed(1) + '%'
    : MISSING_DISPLAY;
  return `<div class="card t1"><h3>백테스트 결과 <span class="note">run ${rep.run_id || ''} · 데이터 digest ${(ds.digest || '').slice(0, 12)} · 체결 등급 ${fi.execution || ''} · 관리 ${mode}</span></h3>
    <div class="strip" style="padding:4px 0 10px">
      ${cell('재생 시각 · UTC', `${utcTime(ds.window_start)} ~ ${utcTime(ds.window_end)}`)}
      ${cell('청산 체결(부분 포함)', countDisplay(e.closes, '건'), true)}
      ${cell('승률(포지션)', winRate, true)}
      ${cell('실현손익', fmtQuote(e.realized_pnl))}
      ${cell('수익률', e.return_fraction != null ? pct(e.return_fraction * 100) : MISSING_DISPLAY)}
      ${cell('수수료', num(e.fees_paid))}
    </div>
    <div class="kv"><span class="k">깔때기</span><span class="v" style="font-size:12px">틱 ${num(f.ticks, 0)} → 관측 ${num(f.scan_cell_observations, 0)} → 시나리오 ${num(f.scenarios_materialized, 0)} → 리스크판정 ${num(f.risk_evaluations, 0)} → 청산 ${num(e.closes, 0)}</span></div>
    ${supLine}
    <div class="kv"><span class="k">신뢰 라벨</span><span class="v" style="font-size:12px;color:var(--secondary)" title="${(fi.execution_note || '').replace(/"/g, '&quot;')}">${fi.execution === 'MODELED'
      ? '체결 = 모델(호가 아카이브 부재 — 실측 대비 보수 스프레드·깊이 모델북, 파라미터 전량 리포트 인용 · 원문은 마우스 오버)'
      : (fi.execution_note || '')}</span></div></div>`
    + btRenderQuant(rep.quant, rep.quant_error);
}
function btRenderQuant(q, err) {
  if (err) return `<div class="card t3"><div class="line"><span class="chip bad">상세 지표 실패</span> <span style="color:var(--secondary)">${err}</span></div></div>`;
  if (!q) return '';
  const o = q.overall || {}, cap = q.capital || {}, d = q.distribution || {}, b = q.breakdowns || {};
  const secKR = {
    up: '상승 구간', down: '하락 구간', flat: '횡보 구간', unrecorded: '미기록',
    // 홀드아웃 코호트도 같은 셀 타입이라 같은 사전을 쓴다(라벨 SSOT = report.py 의 코호트 이름).
    full: '전체', in_sample: '학습 구간(IS)', out_of_sample: '홀드아웃(OOS)',
  };
  const bRow = (x) => `<tr><td>${secKR[x.label] || x.label}</td><td>${x.trades}건${x.small_sample ? '<span style="color:var(--tertiary)">·표본부족</span>' : ''}</td>
    <td>${x.win_rate != null ? (x.win_rate * 100).toFixed(1) + '%' : MISSING_DISPLAY}</td><td>${fmtR(x.net_r_sum)}</td>
    <td>${x.profit_factor != null ? Number(x.profit_factor).toFixed(2) : MISSING_DISPLAY}</td></tr>`;
  const bTable = (title, rows, note) => (rows && rows.length)
    ? `<div class="card t3"><h3>${title} ${note ? `<span class="note">${note}</span>` : ''}</h3>
       <table><tr><th>구간</th><th>표본</th><th>승률</th><th>합계 net-R</th><th>PF</th></tr>${rows.map(bRow).join('')}</table></div>` : '';
  const warns = (q.warnings || []).map(w => `<div class="line"><span class="chip warn">주의</span> <span style="font-size:12.5px">${w.message}</span></div>`).join('');
  // 홀드아웃 분할(A6) — 창의 마지막 20%에서도 같은 부호였나. 통과/탈락 도장이 아니라 관찰이다.
  // 일관성 문구는 리포트의 **불리언**에서 파생한다(라벨 사전을 화면에 복제하면 어휘가 이원화된다).
  const sp = q.split || {}, cons = sp.consistency || {};
  const consText = cons.both_positive === true ? '두 구간 모두 +'
    : cons.sign_agreement === true ? '두 구간 부호 일치(둘 다 −)'
    : cons.sign_agreement === false ? '두 구간 부호 불일치'
    : cons.label === 'insufficient_n' ? `표본 부족 — 부호 미판독(코호트 최소 ${cons.minimum_cohort_trades}건, net-R 기록 건수 기준)`
    : cons.label === 'learning_not_frozen' ? '학습이 얼지 않은 런 — 부호 비교는 과적합 가드가 아님'
    : (cons.label || '미측정');
  // 학습 상태는 리포트가 런 store 를 프로브한 실측이다(문서 주장 아님).
  const learnKR = sp.learning_state === 'frozen' ? '고정(캘리브레이션 미가동)'
    : sp.learning_state === 'in_run_fitted' ? '런 중 갱신됨(가드 무효)'
    : sp.learning_state === 'unverified' ? '확인 불가'
    : (sp.learning_state || '미기재');
  // 낙폭 열은 **R 공간**이다: 견적 낙폭%는 그 구간의 복리 자본 규모를 타서 IS/OOS 를 나란히
  // 비교할 수 없다(quant REFUTE F1). 금액 감각용 %는 괄호 안에 '재시작 기준'이라 적어 둔다.
  const splitRow = (x) => `<tr><td>${secKR[x.label] || x.label}</td><td>${x.trades}건${x.net_r_samples != null && x.net_r_samples !== x.trades ? `<span style="color:var(--tertiary)">(R ${x.net_r_samples})</span>` : ''}${x.small_sample ? '<span style="color:var(--tertiary)">·표본부족</span>' : ''}</td>
    <td>${x.win_rate != null ? (x.win_rate * 100).toFixed(1) + '%' : MISSING_DISPLAY}</td><td>${fmtR(x.net_r_sum)}</td>
    <td>${x.net_r_average != null ? Number(x.net_r_average).toFixed(2) + 'R' : MISSING_DISPLAY}</td>
    <td>${x.profit_factor != null ? Number(x.profit_factor).toFixed(2) : MISSING_DISPLAY}</td>
    <td>${x.max_drawdown_r != null ? '−' + Number(x.max_drawdown_r).toFixed(2) + 'R' : MISSING_DISPLAY}
      <span style="font-size:11px;color:var(--tertiary)">${x.max_drawdown_pct_seed_restarted != null ? `(${Number(x.max_drawdown_pct_seed_restarted).toFixed(2)}% 재시작기준·비교불가)` : ''}</span></td></tr>`;
  const splitCard = !q.split ? ''
    : (!sp.available
      ? `<div class="card t3"><h3>홀드아웃 분할 <span class="note">불가 — ${sp.reason || '미측정'}</span></h3>
         <div class="line" style="color:var(--secondary)">데이터셋 창을 인용하지 못해 경계를 정하지 않았습니다(지어내지 않음) — 이 성적표는 과적합 가드 없는 단일 창 성적입니다.</div></div>`
      : `<div class="card t3"><h3>홀드아웃 분할 <span class="note">마지막 ${(sp.fraction * 100).toFixed(0)}% = OOS · 경계 ${fmtDeskTime(sp.boundary_at)} · 배정 = 진입 체결 시각(경계를 걸친 포지션은 진입 쪽) · 학습 ${learnKR}</span></h3>
         <div class="line">두 구간 일관성 — <b>${consText}</b> <span style="font-size:11px;color:var(--tertiary)">· 라벨 ${cons.label}${cons.in_sample_expectancy_r != null && cons.out_of_sample_expectancy_r != null ? ` · 기대값 ${Number(cons.in_sample_expectancy_r).toFixed(2)}R / ${Number(cons.out_of_sample_expectancy_r).toFixed(2)}R` : ''} · 파라미터 독립이지 경로 독립이 아닙니다(자본·슬롯·열린 포지션이 경계를 넘습니다) · 통과 기준 미확정(관찰 전용)</span></div>
         <table><tr><th>구간</th><th>표본</th><th>승률</th><th>합계 net-R</th><th>기대값</th><th>PF</th><th>최대낙폭(R)</th></tr>
         ${[sp.full, sp.in_sample, sp.out_of_sample].filter(Boolean).map(splitRow).join('')}</table></div>`);
  // 낙폭 키는 max_drawdown_pct 다(report.py CapitalSimulation). 없는 키(_fraction)를 읽던
  // 기존 코드는 최대 낙폭을 **항상 '—'** 로 렌더했다 — 조용한 빈칸(A6 작업 중 발견·봉합).
  return `
    <div class="card t2"><h3>퀀트 성적표 <span class="note">표본 ${countDisplay(o.trades, '건')} · 완전 청산만 집계(생존편향 차단)</span></h3>
      <div class="strip" style="padding:4px 0 10px">
        ${cell('기대값', d.expectancy_r != null ? Number(d.expectancy_r).toFixed(2) + 'R' : MISSING_DISPLAY, true)}
        ${cell('Profit Factor', o.profit_factor != null ? Number(o.profit_factor).toFixed(2) : MISSING_DISPLAY, true)}
        ${cell('평균 승/패', `${d.average_win_r != null ? '+' + Number(d.average_win_r).toFixed(2) + 'R' : MISSING_DISPLAY} / ${d.average_loss_r != null ? Number(d.average_loss_r).toFixed(2) + 'R' : MISSING_DISPLAY}`)}
        ${cell('최대 낙폭(실현 청산)', cap.max_drawdown_pct != null ? pct(-cap.max_drawdown_pct) : MISSING_DISPLAY)}
        ${cell('최고/최악', `${d.best_net_r != null ? '+' + Number(d.best_net_r).toFixed(2) + 'R' : MISSING_DISPLAY} / ${d.worst_net_r != null ? Number(d.worst_net_r).toFixed(2) + 'R' : MISSING_DISPLAY}`)}
        ${cell('평균 보유', d.holding_seconds_average != null ? Math.round(d.holding_seconds_average / 60) + '분' : MISSING_DISPLAY)}
      </div>${warns}</div>
    ${splitCard}
    ${bTable('시장 방향별 — 하락장 대비', b.by_market_direction, '보유 구간의 심볼 등락 기준 · 전체 평균은 위 종합 카드')}
    ${bTable('연도별', b.by_year, '청산 시각 KST 기준 — 장기 백테스트의 시기 분해')}
    ${bTable('레짐별', b.by_regime, '진입 시점 봇 판정')}
    ${bTable('전략별', b.by_strategy)}
    ${bTable('청산 계열별', b.by_exit_family)}`;
}
/* ── 파라미터 변주 (U2) — 전략의 오버라이드 가능 다이얼 + 현재값 → 번들 저장 ─────────
   수치는 대표님이 적은 값 그대로 저장된다(로컬 LLM 왕복 없음). 검증은 서버가 조립·번들
   스키마와 **같은 함수**로 하므로, 저장된 번들은 반드시 실행 가능하다. */
function btRenderVariationForm(strategies) {
  const host = $('btest-variation'); if (!host) return;
  // 15초 페이지 폴링이 이 카드를 다시 그리면 **대표님이 입력하던 값이 사라진다**(로스터 해설
  // 접힘과 같은 계열의 실지적). 전략 목록이 그대로면 손대지 않는다.
  const signature = (strategies || []).map(s => s.id).join(',');
  if (host.getAttribute('data-sig') === signature && $('bt-var-strategy')) return;
  host.setAttribute('data-sig', signature);
  const previousStrategy = $('bt-var-strategy')?.value;
  const previousDials = $('bt-var-dials');
  const opts = ['<option value="">— 전략 선택 —</option>']
    .concat((strategies || []).map(s => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.style)}</option>`)).join('');
  host.innerHTML = `
    <div class="card t1"><h3>파라미터 변주 <span class="note">다이얼만 바꾼 번들 — 같은 전략의 다른 판</span></h3>
      <select id="bt-var-strategy" aria-label="변주 전략" class="btn" style="width:100%;text-align:left" onchange="btLoadDials()">${opts}</select>
      <div id="bt-var-dials" style="margin-top:8px"><div class="line" style="color:var(--secondary)">전략을 고르면 그 전략이 실제로 읽는 다이얼과 현재값이 여기 나옵니다.</div></div>
    </div>`;
  if (previousDials && (strategies || []).some(s => s.id === previousStrategy)) {
    $('bt-var-strategy').value = previousStrategy;
    $('bt-var-dials').replaceWith(previousDials);
  }
}
async function btLoadDials() {
  if (!btActive('compare')) return;
  const sel = $('bt-var-strategy'), host = $('bt-var-dials');
  if (!sel || !host) return;
  const sid = sel.value;
  if (!sid) { host.innerHTML = '<div class="line" style="color:var(--secondary)">전략을 고르면 그 전략이 실제로 읽는 다이얼과 현재값이 여기 나옵니다.</div>'; return; }
  host.innerHTML = '<div class="line" style="color:var(--secondary)">다이얼 조회 중…</div>';
  try {
    const j = await (await fetch('/api/replay/dials?strategy=' + encodeURIComponent(sid))).json();
    if (!btActive('compare') || $('bt-var-strategy')?.value !== sid) return;
    if (!j.available) { host.innerHTML = `<div class="line" style="color:var(--secondary)">${esc(j.reason || '조회 실패')}</div>`; return; }
    const rows = (j.dials || []).map(d => `
      <div class="kv"><span class="k" style="font-family:var(--mono);font-size:11px">${esc(d.key)}</span>
        <span class="v"><input data-dial="${esc(d.key)}" data-base="${esc(d.value)}" value="${esc(d.value)}"
          style="width:110px;background:var(--bg);border:1px solid var(--sep);border-radius:7px;color:var(--label);padding:3px 7px;font:inherit;text-align:right"></span></div>`).join('');
    host.innerHTML = `
      <div style="font-size:11.5px;color:var(--tertiary);margin-bottom:6px">${esc(j.label || '')} · ${esc(j.style || '')} · ${esc(j.sides || '')}</div>
      ${rows || '<div class="line" style="color:var(--secondary)">이 전략은 런타임에 읽는 다이얼이 없습니다.</div>'}
      ${(j.construction_bound || []).length ? `<div class="line" style="color:var(--tertiary);font-size:11px">도면 재조립 다이얼: ${j.construction_bound.map(esc).join(', ')}</div>` : ''}
      <div class="btnrow" style="margin-top:10px">
        <button class="btn primary" onclick="btSaveVariation(this)">변주 번들 저장</button>
        <span id="bt-var-note" style="color:var(--secondary);font-size:12.5px"></span>
      </div>
      <div class="line" style="color:var(--tertiary);font-size:11px">${esc(j.note || '')}</div>`;
  } catch (e) { host.innerHTML = `<div class="line" style="color:var(--secondary)">다이얼 조회 실패 — ${esc(String(e))}</div>`; }
}
async function btSaveVariation(btn) {
  const sid = $('bt-var-strategy') ? $('bt-var-strategy').value : '';
  const note = $('bt-var-note');
  if (!sid) return;
  const overrides = {};
  document.querySelectorAll('#bt-var-dials input[data-dial]').forEach(inp => {
    // 바꾼 값만 오버라이드로 보낸다 — 안 건드린 다이얼까지 실으면 "무엇을 바꿨나"가 사라진다.
    if (String(inp.value).trim() !== String(inp.getAttribute('data-base')).trim()) {
      overrides[inp.getAttribute('data-dial')] = inp.value.trim();
    }
  });
  if (!Object.keys(overrides).length) { if (note) note.textContent = '바뀐 다이얼이 없습니다.'; return; }
  if (btn) { btn.disabled = true; btn.textContent = '저장 중…'; }
  try {
    const r = await fetch('/api/replay/variation', {
      method: 'POST', headers: H,
      body: JSON.stringify({ strategy: sid, overrides }),
    });
    const j = await r.json();
    if (note) note.textContent = j.ok ? `저장됨 — ${j.bundle_id} (${j.changed})` : `거절 — ${j.error || '사유 미확인'}`;
    if (j.ok) { toast(`변주 번들 저장 — ${j.bundle_id}`); loadBtest(); }
  } catch (e) { if (note) note.textContent = '저장 실패 — ' + e; }
  if (btn) { btn.disabled = false; btn.textContent = '변주 번들 저장'; }
}

/* ── 성적표 비교 (U2) — 완료된 두 성적(격리 런 / 배치 행)을 나란히 + 차이 열 ────────── */
let btEntries = [], btEntriesSequence = 0;
function btEntriesError(reason) {
  if (!btActive('compare')) return;
  const host = $('btest-compare'); if (!host) return;
  host.removeAttribute('data-sig');
  if ($('bt-entries-note')) $('bt-entries-note').textContent = '조회 실패 — ' + reason;
  else host.innerHTML = `<div class="card t1"><h3>성적표 비교</h3><div class="line">조회 실패 — ${esc(reason)}</div></div>`;
}
async function btLoadEntries() {
  if (!btActive('compare')) return;
  const sequence = ++btEntriesSequence;
  const host = $('btest-compare'); if (!host) return;
  try {
    const j = await (await fetch('/api/replay/entries')).json();
    if (!btActive('compare') || sequence !== btEntriesSequence) return;
    if (!j.available) {
      // 실패 카드를 그린 뒤에는 서명을 지운다 — 안 그러면 다음 성공 응답이 같은 목록일 때
      // 조기 반환에 걸려 실패 화면이 영구히 남는다(조용한 거짓 상태).
      btEntriesError(j.reason || '조회 실패');
      return;
    }
    btEntries = j.entries || [];
    // 폴링 재렌더가 **화면에 띄워둔 비교표**를 지우지 않게 — 성적 목록이 그대로면 손대지 않는다.
    const signature = btEntries.map(e => e.id).join(',');
    if (host.getAttribute('data-sig') === signature && $('bt-cmp-body')) return;
    host.setAttribute('data-sig', signature);
    const previousA = $('bt-cmp-a')?.value, previousB = $('bt-cmp-b')?.value;
    const previousBody = $('bt-cmp-body');
    const opts = (sel) => btEntries.map((e, i) =>
      `<option value="${esc(e.id)}" ${i === sel ? 'selected' : ''}>${esc(e.source_kr)} · ${esc(e.label)}</option>`).join('');
    host.innerHTML = `
      <div class="card t1"><h3>성적표 비교 <span class="note">완료 ${btEntries.length}건 · 차이 = B − A</span></h3>
        ${btEntries.length < 2
          ? `<div class="line" style="color:var(--secondary)">비교하려면 완료된 성적이 2건 이상 필요합니다(현재 ${btEntries.length}건). 백테스트를 한 번 더 돌리면 여기서 나란히 볼 수 있습니다.</div>`
          : `<div class="kv"><span class="k">A</span><span class="v" style="flex:1;text-align:right"><select id="bt-cmp-a" class="btn" style="max-width:340px">${opts(1)}</select></span></div>
             <div class="kv"><span class="k">B</span><span class="v" style="flex:1;text-align:right"><select id="bt-cmp-b" class="btn" style="max-width:340px">${opts(0)}</select></span></div>
             <div class="btnrow" style="margin-top:10px"><button class="btn primary" onclick="btCompare()">비교</button></div>`}
        <div id="bt-entries-note" class="fnote" role="status"></div>
        <div id="bt-cmp-body" style="margin-top:10px"></div></div>`;
    const has = id => btEntries.some(e => e.id === id);
    if (has(previousA) && $('bt-cmp-a')) $('bt-cmp-a').value = previousA;
    if (has(previousB) && $('bt-cmp-b')) $('bt-cmp-b').value = previousB;
    if (has(previousA) && has(previousB) && previousBody) $('bt-cmp-body').replaceWith(previousBody);
  } catch (e) {
    if (sequence === btEntriesSequence) btEntriesError(String(e));
  }
}
async function btCompare() {
  if (!btActive('compare')) return;
  const a = $('bt-cmp-a') ? $('bt-cmp-a').value : '', b = $('bt-cmp-b') ? $('bt-cmp-b').value : '';
  const body = $('bt-cmp-body'); if (!body) return;
  if (!a || !b || a === b) { body.innerHTML = '<div class="line" style="color:var(--secondary)">서로 다른 두 성적을 고르세요.</div>'; return; }
  body.innerHTML = '<div class="line" style="color:var(--secondary)">비교 중…</div>';
  try {
    const j = await (await fetch(`/api/replay/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`)).json();
    if (!btActive('compare') || $('bt-cmp-a')?.value !== a || $('bt-cmp-b')?.value !== b || $('bt-cmp-body') !== body) return;
    if (!j.available) { body.innerHTML = `<div class="line" style="color:var(--secondary)">${esc(j.reason || '비교 실패')}</div>`; return; }
    const fmt = (v, digits, unit) => v == null ? `<span class="missing">${MISSING_DISPLAY}</span>`
      : Number(v).toFixed(digits) + (unit ? ' ' + esc(unit) : '');
    const fmtDelta = (v, digits, unit) => {
      if (v == null) return `<span style="color:var(--tertiary)">${MISSING_DISPLAY}</span>`;
      const cls = v > 0 ? 'r' : (v < 0 ? 'f' : '');
      return `<span class="${cls}">${v > 0 ? '+' : ''}${Number(v).toFixed(digits)}${unit ? ' ' + esc(unit) : ''}</span>`;
    };
    let group = null, rows = '';
    (j.rows || []).forEach(r => {
      if (r.group !== group) {
        group = r.group;
        rows += `<tr><td colspan="4" style="color:var(--tertiary);font-size:11px;padding-top:8px">${esc(group)}</td></tr>`;
      }
      rows += `<tr><td>${esc(r.label)}</td><td style="text-align:right">${fmt(r.a, r.digits, r.unit)}</td>` +
        `<td style="text-align:right">${fmt(r.b, r.digits, r.unit)}</td>` +
        `<td style="text-align:right">${fmtDelta(r.delta, r.digits, r.unit)}` +
        `${r.note ? `<div style="color:var(--tertiary);font-size:10.5px">${esc(r.note)}</div>` : ''}</td></tr>`;
    });
    const meta = (x, tag) => `<div class="line"><b>${tag}</b> ${esc(x.label)}
      <div style="color:var(--tertiary);font-size:11px">${esc(x.source_kr)} · 관리 ${esc(x.manage_mode || '미기재')} ·
      홀드아웃 ${x.holdout_kr ? esc(x.holdout_kr) : '미측정'}${x.missing_note ? ' — ' + esc(x.missing_note) : ''}</div></div>`;
    body.innerHTML = `
      ${meta(j.a, 'A')}${meta(j.b, 'B')}
      ${(j.warnings || []).map(w => `<div class="line"><span class="chip warn">주의</span> <span style="font-size:12.5px">${esc(w)}</span></div>`).join('')}
      <table class="zb" style="margin-top:6px"><tr><th>축</th><th style="text-align:right">A</th><th style="text-align:right">B</th><th style="text-align:right">차이</th></tr>${rows}</table>
      <div class="line" style="color:var(--tertiary);font-size:11px">${esc(j.note || '')}</div>`;
  } catch (e) { body.innerHTML = `<div class="line" style="color:var(--secondary)">비교 실패 — ${esc(String(e))}</div>`; }
}

async function nlSubmit() {
  const text = $('nl-strategy').value.trim();
  if (!text) { $('nl-note').textContent = '전략을 먼저 적어주세요.'; return; }
  try {
    const r = await fetch('/api/bundle_draft', { method: 'POST', headers: H, body: JSON.stringify({ text }) });
    const j = await r.json();
    // 문구 SSOT = 서버의 engine_note(/api/bundle_drafts) — 생성기는 2026-08-04 연결됐고
    // "엔진 미연결"은 그때 stale 이 된 카피였다(화면이 능력을 실제보다 낮게 말함).
    $('nl-note').textContent = j.error ? '실패 — ' + j.error
      : `저장됨 #${j.draft_id} — 초안 큐의 '번들 생성'을 누르면 실행 가능한 번들이 됩니다.`;
    if (!j.error) { $('nl-strategy').value = ''; loadBtest(); }
  } catch (e) { $('nl-note').textContent = '실패 — ' + e; }
}


function renderTrials(trials) {
  const host = $('research-trials'); if (!host) return;
  const body = !trials.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(trials.reason || 'trial 조회 실패')}</div>`
    : trials.produced
    ? `<div class="kv"><span class="k">trial 이력</span><span class="v">${countDisplay(trials.trial_count, '건')}</span></div>` +
      `<div class="kv"><span class="k">holdout 사용</span><span class="v">${countDisplay(trials.holdout_used_count, '건')}</span></div>` +
      `<div class="kv"><span class="k">봉인</span><span class="v">${countDisplay(trials.sealed_count, '건')}</span></div>` +
      `<div class="fnote">유효 ${countDisplay(trials.valid_trials, '건')} · 결측 ${countDisplay(trials.missing_trials, '건')}</div>`
    : `<div class="line missing"><span class="chip dim">미생산(${esc(trials.producer_slice)})</span> ${esc(trials.reason || '')}</div>`;
  host.innerHTML = `<div class="card t1" data-card="trial-history-r4" data-area="priority" data-tier="D" style="margin-bottom:10px"><h3>Trial·holdout·봉인 상태 <span class="note">정책 비교 증거</span></h3>${body}</div>`;
}

async function loadTrials() {
  if (!btActive('compare')) return;
  const host = $('research-trials'); if (!host) return;
  try {
    const trials = await (await fetch('/api/trials')).json();
    if (!btActive('compare')) return;
    renderTrials(trials);
  } catch (e) { dataFail('research-trials', 'trial 이력', 'loadTrials'); }
}

function loadBacktest() {
  if (!btActive()) { btStopPolling(); return; }
  return Promise.all([loadBtest(), btView() === 'compare' ? loadTrials() : Promise.resolve()]);
}
function loadResearch() { return loadBacktest(); }
