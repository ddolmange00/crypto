/* 포트폴리오 노출·호가 표시 */
/* ── 시장관 밴드 (2026-09-05 캠페인 3차 표면화 · S07 개정) ─────────────────────────────
   생산자(observe/market_view READINGS · 방향 노출 관측 · OBI 로컬 호가북 · WS 평면)의 첫 화면
   소비자. 값과 이름만 그린다 — 해석·주장은 봇 판정(게이트 사유)이 말한다. 빈 값은 사유와 함께.
   S07(R4 §2-c): 고정 2R/2R/3R 예산이 폐기되면서 ``budgetBar`` 게이지도 함께 제거됐다 — 상한이
   없는데 게이지를 남기면 존재하지 않는 게이트를 그리게 된다. */
function obiRow(ob) {
  const sym = esc((ob && ob.short) || '');
  if (!ob || !ob.available || !isNum(ob.bid_share_pct)) {
    return `<div class="obi-row"><span class="sym">${sym}</span><span class="why missing" style="grid-column:2 / -1;text-align:left">${MISSING_DISPLAY} · ${esc((ob && (ob.reason_kr || ob.reason)) || '호가북 미확인')}</span></div>`;
  }
  const bid = Number(ob.bid_share_pct), ask = 100 - bid;
  const imb = Number(ob.imbalance) * 100;
  const tone = imb > 10 ? 'r' : (imb < -10 ? 'f' : '');
  const age = isNum(ob.age_s) ? Math.round(ob.age_s) + '초' : MISSING_DISPLAY;
  return `<div class="obi-row" title="±${esc(String(ob.window_bps))}bp 명목 · 매수 ${bid.toFixed(0)}% / 매도 ${ask.toFixed(0)}% · ${esc(ob.source || '')}">` +
    `<span class="sym">${sym}</span>` +
    `<div class="obi-bar" role="img" aria-label="${sym} 매수 ${bid.toFixed(0)}% 매도 ${ask.toFixed(0)}%"><i class="bid" style="width:${bid.toFixed(1)}%"></i><i class="ask" style="width:${ask.toFixed(1)}%"></i></div>` +
    `<span class="v ${tone}">${imb > 0 ? '+' : ''}${imb.toFixed(0)}%</span>` +
    `<span class="sub">${isNum(ob.spread_bps) ? Number(ob.spread_bps).toFixed(1) + 'bp' : MISSING_DISPLAY} · ${age}</span></div>`;
}

function r4DistValue(distribution, key, digits, suffix) {
  return distribution && isNum(distribution[key])
    ? `${Number(distribution[key]).toFixed(digits)}${suffix}`
    : MISSING_DISPLAY;
}

function renderR4Portfolio(portfolio, sizing) {
  const host = $('portfolio-r4'); if (!host) return;
  const margin = portfolio.margin_distribution || {};
  const marginPct = portfolio.margin_equity_pct_distribution || {};
  const equity = portfolio.equity_distribution || {};
  const leverage = portfolio.leverage_distribution || {};
  const headroom = portfolio.liquidation_headroom_distribution || {};
  const blended = portfolio.blended_liquidation_headroom_distribution || {};
  const missingByLane = portfolio.geometry_missing_by_lane || [];
  const malformedByLane = portfolio.geometry_malformed_by_lane || [];
  const policyVersions = portfolio.geometry_policy_versions || [];
  const laneCounts = rows => rows.map(row => `${esc(row.lane || '')} ${countDisplay(row.count, '건')}`).join(' · ');
  const versionCounts = policyVersions.map(row => `${esc(row.version || '')} ${countDisplay(row.count, '건')}`).join(' · ');
  const geometryBody = !portfolio.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(portfolio.reason || 'R4 포트폴리오 조회 실패')}</div>`
    : portfolio.geometry_produced && portfolio.geometry_ledger_available
    ? `<div class="kv"><span class="k">계측 행</span><span class="v">${countDisplay(portfolio.geometry_rows, '건')} <span class="sub">/ 전체 ${countDisplay(portfolio.geometry_total_rows, '건')}</span></span></div>` +
      `<div class="kv"><span class="k">평가자산 W p50</span><span class="v">${r4DistValue(equity, 'p50', 2, ' USDT')} <span class="sub">n=${countDisplay(equity.n)}</span></span></div>` +
      `<div class="kv"><span class="k">증거금 p50</span><span class="v">${r4DistValue(margin, 'p50', 2, ' USDT')} <span class="sub">n=${countDisplay(margin.n)}</span></span></div>` +
      `<div class="kv"><span class="k">자산 대비 증거금 p50</span><span class="v">${r4DistValue(marginPct, 'p50', 2, '%')} <span class="sub">n=${countDisplay(marginPct.n)} · 결측 ${countDisplay(marginPct.missing_n)}</span></span></div>` +
      `<div class="kv"><span class="k">레버리지 p50</span><span class="v">${r4DistValue(leverage, 'p50', 2, 'x')} <span class="sub">n=${countDisplay(leverage.n)} · 결측 ${countDisplay(leverage.missing_n)}</span></span></div>` +
      `<div class="kv"><span class="k">청산 여유 p10 / p50</span><span class="v">${r4DistValue(headroom, 'p10', 2, '')} / ${r4DistValue(headroom, 'p50', 2, '')} USDT 가격 <span class="sub">n=${countDisplay(headroom.n)} · 결측 ${countDisplay(headroom.missing_n)}</span></span></div>` +
      `<div class="kv"><span class="k">ADD 합산 청산 여유 p50</span><span class="v">${r4DistValue(blended, 'p50', 2, ' USDT 가격')} <span class="sub">n=${countDisplay(blended.n)} · 결측 ${countDisplay(blended.missing_n)}</span></span></div>` +
      `<div class="fnote">결측 ${countDisplay(portfolio.geometry_missing_rows, '건')} (${laneCounts(missingByLane) || '없음'}) · 손상 ${countDisplay(portfolio.geometry_malformed_rows, '건')} (${laneCounts(malformedByLane) || '없음'}) · 타 버전 ${countDisplay(portfolio.geometry_unsupported_version_rows, '건')} · PIT 제외 ${countDisplay(portfolio.geometry_future_unavailable_rows, '건')} · 버전 ${versionCounts || '없음'} · ${esc(portfolio.geometry_reason || 'geometry_json 실측')} · ${esc(portfolio.last_geometry_at_kst || portfolio.first_geometry_at_kst || '')}</div>`
    : `<div class="line missing">${MISSING_DISPLAY} · ${esc(portfolio.geometry_reason || 'S03 경제기하 원장 미확인')}</div>`;
  const allocationBody = !portfolio.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(portfolio.reason || 'R4 포트폴리오 조회 실패')}</div>`
    : portfolio.produced
    ? `<div class="kv"><span class="k">상관 ρ̂</span><span class="v">${num(portfolio.correlation_rho, 3)}</span></div>` +
      `<div class="kv"><span class="k">공동 꼬리</span><span class="v">${num(portfolio.joint_tail_cvar, 3)}R</span></div>` +
      `<div class="kv"><span class="k">상관 축소율</span><span class="v">${num(portfolio.correlation_shrinkage, 3)}</span></div>`
    : `<div class="line missing"><span class="chip dim">미생산(${esc(portfolio.producer_slice)})</span> ${esc(portfolio.reason || '')}</div>`;
  const sizingBody = !sizing.available
    ? `<div class="line missing">${MISSING_DISPLAY} · ${esc(sizing.reason || '셀별 사이징 조회 실패')}</div>`
    : sizing.produced
    ? `<div class="kv"><span class="k">미측정</span><span class="v">${countDisplay(sizing.unmeasured_cells, '셀')}</span></div>` +
      `<div class="kv"><span class="k">불확실</span><span class="v">${countDisplay(sizing.uncertain_cells, '셀')}</span></div>` +
      `<div class="kv"><span class="k">음의 엣지</span><span class="v">${countDisplay(sizing.negative_edge_cells, '셀')}</span></div>` +
      `<div class="kv"><span class="k">탐색 EVSI</span><span class="v">${countDisplay(sizing.exploration_evsi_cells, '셀')}</span></div>`
    : `<div class="line missing"><span class="chip dim">미생산(${esc(sizing.producer_slice)})</span> ${esc(sizing.reason || '')}</div>`;
  host.innerHTML = `<div class="cols thirds" style="margin-bottom:10px">` +
    `<div class="col"><div class="card t1" data-card="margin-liquidation-r4" data-area="priority" data-tier="D"><h3>증거금·청산 여유 <span class="note">${portfolio.geometry_ledger_available ? '실집계(S03)' : '계측 없음(S03 생산자)'} · 최적점 c_M ${portfolio.produced ? num(portfolio.optimal_margin_c_m, 2) + ' USDT' : `미생산(${esc(portfolio.producer_slice || 'S15')})`}</span></h3>${geometryBody}</div></div>` +
    `<div class="col"><div class="card t1" data-card="joint-allocation-r4" data-area="priority" data-tier="D"><h3>5심볼 공동 배분 <span class="note">상관·공동 꼬리·부분체결</span></h3>${allocationBody}</div></div>` +
    `<div class="col"><div class="card t1" data-card="sizing-cells-r4" data-area="priority" data-tier="D"><h3>셀별 사이징 4구분 <span class="note">미측정 / 불확실 / 음의 엣지 / 탐색 EVSI</span></h3>${sizingBody}</div></div></div>`;
}

async function loadR4Portfolio() {
  const host = $('portfolio-r4'); if (!host) return;
  try {
    const [portfolioResponse, sizingResponse] = await Promise.all([
      fetch('/api/portfolio'), fetch('/api/sizing_cells'),
    ]);
    renderR4Portfolio(await portfolioResponse.json(), await sizingResponse.json());
  } catch (e) { dataFail('portfolio-r4', 'R4 포트폴리오 정책', 'loadR4Portfolio'); }
}

function renderPortfolioBoard(j) {
  const host = $('portfolio-market'); if (!host) return;
  const ex = j.exposure || {}, sp = j.stream_plane || {}, books = ((j.order_books || {}).symbols) || [];
  const unitRisk = isNum(ex.unit_r_fraction)
    ? `${(Number(ex.unit_r_fraction) * 100).toFixed(1)}%`
    : whyText(ex.unit_r_fraction_reason, '1R 비율 미산출');
  // S07 (R4 §2-c): 고정 2R/2R/3R 상한이 폐기돼 그릴 "예산 바"가 없다. 상한 없는 게이지를 남기면
  // 대표님이 존재하지 않는 게이트를 보게 되므로, 카드는 **현재 노출 자체**를 값으로 읽는다.
  // 노출을 실제로 제약하는 것은 06 의 공동 배분 + heat 이고, 그 판정은 기회 화면이 싣는다.
  const exBody = ex.available
    ? `<div class="kv"><span class="k">롱</span><span class="v">${isNum(ex.long_r) ? Number(ex.long_r).toFixed(2) + 'R' : MISSING_DISPLAY}</span></div>` +
      `<div class="kv"><span class="k">숏</span><span class="v">${isNum(ex.short_r) ? Number(ex.short_r).toFixed(2) + 'R' : MISSING_DISPLAY}</span></div>` +
      `<div class="kv"><span class="k">합계(gross)</span><span class="v">${isNum(ex.gross_r) ? Number(ex.gross_r).toFixed(2) + 'R' : MISSING_DISPLAY}</span></div>` +
      ([ex.long_r, ex.short_r, ex.gross_r].some(value => !isNum(value))
        ? `<div class="line missing">${whyText(ex.reason, '노출 미산출')}</div>` : '') +
      `<div class="fnote">1R = 자본 ${unitRisk} = ${num(ex.unit_cash, 0)} USDT · 자본 ${num(ex.equity, 0)} · 청구 ${(ex.claims || []).length}건(${esc(ex.basis_kr || '')})</div>` +
      `<div class="fnote">고정 R 상한 없음 — 노출은 06 공동 배분(상관·자본·깊이)과 heat 가 정한다.</div>`
    : `<div class="line missing">${MISSING_DISPLAY} · ${esc(ex.reason || '노출 미확인')}</div>`;
  const stream = sp.available
    ? `<div class="kv"><span class="k">로컬 호가북 동기</span><span class="v">${(sp.synced || []).length}/${sp.symbols_total ?? MISSING_DISPLAY}</span></div><div class="kv"><span class="k">침묵 스트림</span><span class="v sub">${(sp.silent || []).length ? sp.silent.map(esc).join(', ') + ' → REST' : '없음'}</span></div><div class="fnote">${esc(sp.host_note || '')}</div>`
    : `<div class="line missing">${MISSING_DISPLAY} · ${esc(sp.reason || 'WS 평면 미확인')}</div>`;
  host.innerHTML = `<div class="card t1" data-card="exposure-budget" data-area="priority" data-tier="D"><h3>방향 노출 <span class="note">포지션 + 활성 예약 · R 기준</span></h3>${exBody}</div>` +
    `<div class="cols" style="margin-top:10px"><div class="col"><div class="card t2" data-card="orderbook-pressure" data-area="detail" data-tier="G"><h3>호가 압력 ±10bp <span class="note">매수·매도 명목 · 코어 ${books.length}</span></h3>${books.map(obiRow).join('') || `<div class="line missing">${MISSING_DISPLAY} · 호가북 미확인</div>`}</div></div>` +
    `<div class="col"><div class="card t2" data-card="stream-plane" data-area="detail" data-tier="G"><h3>호가 원천 건강도 <span class="note">WS 동기·REST 폴백</span></h3>${stream}</div></div></div>`;
}
async function loadPortfolio() {
  const host = $('portfolio-market'); if (!host) return;
  loadR4Portfolio();
  try {
    const j = await (await fetch('/api/trade')).json();
    if (!j.available) { dataFail('portfolio-market', '포트폴리오', 'loadPortfolio'); return; }
    const ex = j.exposure || {}, positions = j.open_positions || [];
    $('portfolio-strip').innerHTML = cell('열린 포지션', countDisplay(positions.length, '건'), true) +
      cell('롱 노출', isNum(ex.long_r) ? Number(ex.long_r).toFixed(2) + 'R' : whyText('아래 방향 노출에서 사유 확인')) +
      cell('숏 노출', isNum(ex.short_r) ? Number(ex.short_r).toFixed(2) + 'R' : whyText('아래 방향 노출에서 사유 확인')) +
      cell('총 노출', isNum(ex.gross_r) ? Number(ex.gross_r).toFixed(2) + 'R' : whyText('아래 방향 노출에서 사유 확인'));
    renderPortfolioBoard(j);
  } catch (e) { dataFail('portfolio-market', '포트폴리오', 'loadPortfolio'); }
}
