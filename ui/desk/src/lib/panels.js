
// 관찰 오른쪽 도구 패널 — 추세(지평별) · 청산 · 펀딩 히트맵 · 경제 일정. 2026-10-21 TERDIEN 스타일 이식.
// 원칙: 화면 값은 전부 엔진 readmodel·데스크 피드에서 온다. 없는 값은 지어내지 않고 '미수집'·'계약 공백'으로 둔다.
// 추세 판단 = 엔진 추세 사실(readmodel 지도 축 TREND 행)만. 다른 신호는 근거로 보이기만 하고 합산하지 않는다
// (10-12 예측력 조사 pipeline/results/session_20261012_signal_predictiveness.md §7, 정민님 2026-10-21 "너가 권하는 대로").

export function makePanels(c) {
  const { $, D, S, esc, fp, pct, cls, kst, last, change, readSignals, motion, hasFacts, freshest, roomsText, TST_KO, DIR_KO, HEALTH_KO, MAT_KO, HAZ_KO, BIAS_KO, srcText } = c;

  // ── 추세: 장기(1D·1W) · 중기(4H) · 단기(1H). 펼침 상태는 심볼을 바꿔도 유지.
  let hzOpen = 'mid';
  const KIND = { eng: '엔진 사실', pos: '포지셔닝', ctx: '맥락', ref: '참고' };
  const engJ = t => !t || !hasFacts(t) ? 0 : t.direction === 'Up' ? (t.health === 'Healthy' ? 2 : 1) : t.direction === 'Down' ? (t.health === 'Healthy' ? -2 : -1) : 0;
  const engRow = (t, label) => !t
    ? { n: label, val: '행 없음', mean: D.liveError ? '엔진 조회 실패' : '이 레인 추세 행 미수신', j: 0, k: 'eng' }
    : !hasFacts(t)
      ? { n: label, val: TST_KO[t.status] || t.status, mean: '판단 보류', j: 0, k: 'eng' }
      : { n: label, val: `${DIR_KO[t.direction] || t.direction} · ${HEALTH_KO[t.health] || '—'}`, mean: `성숙 ${MAT_KO[t.maturity] || '—'} · 전환 위험 ${HAZ_KO[t.hazard] || '—'}${t.at ? ` · ${kst(t.at / 1e6)} 마감` : ''}${t.status === 'STALE' ? ' · 지연' : ''}`, j: engJ(t), k: 'eng' };
  const roomRow = (t, label) => {
    if (!t || !hasFacts(t)) return null;
    const ahead = t.direction === 'Up' ? t.roomUp : t.direction === 'Down' ? t.roomDown : null, tight = ahead != null && ahead < 1;
    return { n: label, val: roomsText(t), mean: ahead == null ? '진행 방향 없음' : tight ? '진행 방향 앞 주요 구역이 1 ATR 안 — 여유 작음' : '진행 방향 앞 여유 있음', j: tight ? (t.direction === 'Up' ? -1 : 1) : 0, k: 'eng' };
  };
  // 맥락·포지셔닝 신호의 판정 막대(설명용). 롱숏비만 엔진 밖 포지셔닝 판정(tone)이 있고, 나머지는 상태 문구를 부호로 옮긴다.
  const SIGN = {
    '일봉 추세(EMA 50·200)': m => ({ '장기 하락 정렬': -2, '200일선 아래': -1, '혼조': 0, '200일선 위': 1, '장기 상승 정렬': 2 })[m] ?? 0,
    '4시간 추세(EMA 20·50)': m => ({ '하락 정렬': -2, '50선 아래': -1, '혼조': 0, '50선 위': 1, '상승 정렬': 2 })[m] ?? 0,
    '스테이블코인 공급(30일)': m => m === '늘어남' ? 1 : m === '줄어듦' ? -1 : 0,
    '달러·금리·VIX': m => m === '위험 선호' ? 1 : m === '위험 회피' ? -1 : 0,
    'BTC 대비 상대강도(30일)': m => m === 'BTC보다 강함' ? 1 : m === 'BTC보다 약함' ? -1 : 0,
    '청산 군집(±3%)': m => m === '위쪽 숏 청산이 많음' ? 1 : m === '아래쪽 롱 청산이 많음' ? -1 : 0,
    '옵션 25델타 스큐·풋/콜': m => m === '콜 쏠림' ? 1 : m === '하방 보험 수요 큼' ? -1 : 0,
  };
  const sigRow = (sig, name, k, label) => { const x = sig.find(v => v.name === name); if (!x) return null;
    return { n: label || name, val: x.val, mean: x.mean, j: x.tone != null ? x.tone : SIGN[name] ? SIGN[name](x.mean) : 0, k }; };
  const verdictOf = (t, rows) => {
    if (!t) return { v: '미확인', c: 'var(--ink3)', b: 'var(--s2)' };
    const dir = t.direction ?? t, base = dir === 'Up' ? '롱 우호' : dir === 'Down' ? '숏 우호' : dir === 'Range' || dir === 'Neutral' ? '박스' : dir === 'Transition' ? '전환 중' : '미확인';
    const side = dir === 'Up' ? 1 : dir === 'Down' ? -1 : 0, rest = rows.filter(r => r.k !== 'eng');
    const agree = rest.filter(r => r.j * side > 0).length, against = rest.filter(r => r.j * side < 0).length;
    const mixed = side !== 0 && against > 0 && against >= agree;
    return { v: base + (mixed ? ' · 근거 엇갈림' : ''), c: side > 0 ? 'var(--up)' : side < 0 ? 'var(--down)' : 'var(--ink2)', b: side > 0 ? 'var(--up-soft)' : side < 0 ? 'var(--down-soft)' : 'var(--s2)' };
  };
  // 추세 화살표(정민님 2026-10-21): 횡보 → , 상승 ↗ , 상승 둔화 = 오르다 평평, 전환 = 꺾이고 평평, 박스에서 한쪽 전환 기미 = 평평하다 살짝 꺾임
  const GLYPH = { up: 'M3 15L21 3', down: 'M3 3L21 15', flat: 'M2 9H21', upFlat: 'M2 15L10 6H21', downFlat: 'M2 3L10 12H21', flatUp: 'M2 11H11L21 4', flatDown: 'M2 7H11L21 14', bent: 'M2 13L9 6L14 10H21' };
  const GLYPH_KO = { up: '상승', down: '하락', flat: '횡보', upFlat: '상승 둔화', downFlat: '하락 둔화', flatUp: '횡보 → 상승 쪽 꺾임', flatDown: '횡보 → 하락 쪽 꺾임', bent: '전환 중' };
  const glyphOf = (t, bias) => {
    if (!t) return null;
    if (typeof t === 'string') return t === 'Up' ? 'up' : t === 'Down' ? 'down' : 'flat';
    if (!hasFacts(t)) return null;
    const hz = ['Rising', 'High', 'Confirmed'].includes(t.hazard), weak = t.health && t.health !== 'Healthy';
    if (t.direction === 'Up') return hz || weak ? 'upFlat' : 'up';
    if (t.direction === 'Down') return hz || weak ? 'downFlat' : 'down';
    // 전환·박스의 기울기는 다른 지평(장기 지도 편향)에서 빌리지 않는다 — 그 지평 예측이 붙기 전까지 방향 없음(정민님 10-21 지적)
    if (t.direction === 'Transition') return 'bent';
    return 'flat';
  };
  const arrowSvg = g => { if (!g) return '<span class="tarw faint" title="판단 보류">·</span>';
    const col = ['up', 'flatUp'].includes(g) ? 'var(--up)' : ['down', 'flatDown'].includes(g) ? 'var(--down)' : 'var(--ink2)';
    return `<svg class="tarw" width="26" height="18" viewBox="0 0 24 18" role="img" aria-label="${GLYPH_KO[g]}"><title>${GLYPH_KO[g]}</title><defs><marker id="ah-${g}" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${col}"/></marker></defs><path d="${GLYPH[g]}" fill="none" stroke="${col}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" marker-end="url(#ah-${g})"/></svg>`; };
  function trend(s) {
    const T = S[s].trend || [], th = tf => T.find(t => t.tf === tf), src = freshest(T), sig = readSignals(s), L0 = S[s].live;
    const bias = src ? { n: '지도 편향 D1→W1', val: BIAS_KO[src.mapBias] || '—', mean: srcText(src), j: src.mapBias === 'Up' ? 2 : src.mapBias === 'Down' ? -2 : 0, k: 'eng' } : { n: '지도 편향 D1→W1', val: '—', mean: '추세 행 미수신', j: 0, k: 'eng' };
    const tk = L0.trades.slice(-15), tb = tk.reduce((a, r) => a + r[1], 0), ts = tk.reduce((a, r) => a + r[2], 0), tShare = tb + ts > 0 ? tb / (tb + ts) * 100 : null;
    const bk = c.getBook(), sb = bk ? bk.bids.slice(0, 20).reduce((a, r) => a + r[1], 0) : 0, sa = bk ? bk.asks.slice(0, 20).reduce((a, r) => a + r[1], 0) : 0, imb = sb + sa > 0 ? sb / (sb + sa) * 100 : null;
    const HZ = [
      { key: 'long', n: '장기', tf: '7일', fact: src ? `지도 편향 ${BIAS_KO[src.mapBias] || '—'}` : '추세 행 미수신', basis: src ? src.mapBias : null,
        rows: [bias, sigRow(sig, '일봉 추세(EMA 50·200)', 'ctx'), sigRow(sig, '옵션 25델타 스큐·풋/콜', 'ctx'), sigRow(sig, '스테이블코인 공급(30일)', 'ctx'), sigRow(sig, '달러·금리·VIX', 'ctx'), sigRow(sig, '공포·탐욕', 'ctx'), sigRow(sig, 'BTC 대비 상대강도(30일)', 'ctx')] },
      { key: 'mid', n: '중기', tf: '1일', fact: hasFacts(th('H4') || {}) ? `4H ${DIR_KO[th('H4').direction] || '—'} · ${HEALTH_KO[th('H4').health] || '—'}` : '4H 판단 보류', basis: th('H4') && hasFacts(th('H4')) ? th('H4') : null,
        rows: [engRow(th('H4'), '4H 엔진 추세'), roomRow(th('H4'), '4H 주요 구역 여유'), sigRow(sig, '4시간 추세(EMA 20·50)', 'ctx'), sigRow(sig, '롱숏비(개인 계정) 역발상', 'pos', '롱숏비 역발상'), sigRow(sig, '펀딩', 'pos'), sigRow(sig, '청산 군집(±3%)', 'ctx')] },
      { key: 'short', n: '단기', tf: '4시간', fact: hasFacts(th('H1') || {}) ? `1H ${DIR_KO[th('H1').direction] || '—'} · ${HEALTH_KO[th('H1').health] || '—'}` : '1H 판단 보류', basis: th('H1') && hasFacts(th('H1')) ? th('H1') : null,
        rows: [engRow(th('H1'), '1H 엔진 추세'), roomRow(th('H1'), '1H 주요 구역 여유'), sigRow(sig, '4시간 변화', 'ctx'),
          tShare == null ? null : { n: '테이커 매수 15분', val: tShare.toFixed(0) + '%', mean: '체결 공격 방향 — 예측력 낮아 참고만', j: tShare >= 55 ? 1 : tShare <= 45 ? -1 : 0, k: 'ref' },
          imb == null ? null : { n: '호가 잔량 불균형 20단', val: `매수 ${imb.toFixed(0)}%`, mean: '허수 주문 위험 — 참고만', j: imb >= 60 ? 1 : imb <= 40 ? -1 : 0, k: 'ref' }],
        note: `최근 4시간: ${motion(s)}` },
    ];
    const draw = fc => {
      const fh = k => fc && fc.horizons ? fc.horizons[k] : null, pct1 = v => (v * 100).toFixed(0) + '%';
      $('#trendBox').innerHTML = HZ.map(h => {
        const rows = h.rows.filter(Boolean), vd = verdictOf(h.basis, rows), open = hzOpen === h.key, f = fh(h.key);
        const glyph = f ? f.arrow : (h.key === 'long' && src && src.mapBiasSource === 'Transition' && src.mapBias === 'Neutral' ? 'bent' : glyphOf(h.basis, src ? src.mapBias : null));
        const sc = f && f.scorecard, ex = f && f.expand, vol = f && f.vol;
        const line2 = f ? `오를 확률 <b class="num ${f.p_up > 0.505 ? 'up' : f.p_up < 0.495 ? 'down' : ''}">${pct1(f.p_up)}</b>${vol ? ` · ±<b class="num">${vol.sigma_pct.toFixed(vol.sigma_pct < 1 ? 2 : 1)}%</b>` : ''}${ex && ex.dir ? ` · 확대 쪽 <b class="${ex.dir === 'up' ? 'up' : 'down'}">${ex.dir === 'up' ? '위' : '아래'}</b>` : ''}` : esc(h.fact);
        const scTxt = !sc ? '' : sc.n < sc.need ? `검증 전 ${sc.n}/${sc.need}` : `적중 ${pct1(sc.hit)} · ${sc.n}건`;
        const used = f ? f.rows.filter(r => r.w) : [], off = f ? f.rows.filter(r => !r.w) : [];
        const zbar = r => { const z = r.z == null ? 0 : r.z, w = z === 0 ? 2 : Math.abs(z) * 25, l = z >= 0 ? 50 : 50 - Math.abs(z) * 25, col = r.contrib > 0 ? 'var(--up)' : r.contrib < 0 ? 'var(--down)' : 'var(--ink3)';
          return `<span class="jbar" role="img" aria-label="${esc(r.name)} 상태 ${z}"><i style="left:${l}%;width:${w}%;background:${col}"></i></span>`; };
        const body = !f ? `<p class="faint" style="font-size:12.5px">예측 파일 없음 — 데스크 피드가 15분마다 만듭니다.</p>` : `
          <p class="faint" style="font-size:12px;margin:2px 0 4px">예측 근거 · 막대 = 신호 상태(−2~+2), 색 = 이 지평 기여 방향 · 가중치 = 문헌 사전값</p>
          ${used.map(r => `<div class="ev2" title="${esc(r.src)}"><span class="n">${esc(r.name)} <span class="num muted">${esc(r.val ?? '—')}</span></span>${zbar(r)}
            <span class="m">${esc(r.note || '')}</span><span class="k num">${r.w > 0 ? '+' : ''}${r.w} · ${r.contrib >= 0 ? '+' : ''}${r.contrib.toFixed(2)}</span></div>`).join('')}
          ${vol ? `<p style="font-size:12.5px;margin-top:10px;line-height:1.55"><b>변동성</b> ${f.hours}시간 1σ ±${vol.sigma_pct}% · 평소 ±${vol.base_pct}% → <b class="${vol.regime === '확대' ? 'warnc' : ''}">${vol.regime}</b><br><span class="faint">${vol.why.map(esc).join(' · ')}</span>${ex && ex.dir ? `<br>확대 쪽 <b class="${ex.dir === 'up' ? 'up' : 'down'}">${ex.dir === 'up' ? '위' : '아래'}</b> <span class="faint">(추정 · ${pct1(ex.p)} · 펀딩 꼬리·스큐·테이커 흐름)</span>` : ''}</p>` : ''}
          <details class="why" style="margin-top:8px"><summary>근거 없음 · 표시만 ${off.length}개</summary>${off.map(r => `<div class="ev2" title="${esc(r.src)}"><span class="n">${esc(r.name)} <span class="num muted">${esc(r.val ?? '입력 없음')}</span></span>${zbar(r)}<span class="m">${esc(r.src)}</span><span class="k">${esc(r.group)}</span></div>`).join('')}</details>
          <p class="faint" style="font-size:12px;margin-top:6px">적중 기록 ${scTxt}${sc && sc.n >= sc.need ? ` · Brier ${sc.brier} · 1σ 안 ${pct1(sc.band)}` : ' — 지평별 30건이 쌓이면 적중률·Brier·1σ 범위 적중을 보여 줍니다'}</p>
          ${h.note ? `<p class="faint" style="font-size:12px;margin-top:4px;line-height:1.5">${h.note}</p>` : ''}`;
        return `<div class="acc"><button class="acch" type="button" aria-expanded="${open}" data-hz="${h.key}">
          <span class="nm">${arrowSvg(glyph)}${h.n} <span class="num faint" style="font-size:12px;font-weight:400">${h.tf}</span></span>
          <span class="tag2" style="color:${vd.c};background:${vd.b}" title="엔진 추세 사실(지금 상태)">${vd.v}</span>
          <span class="sub2">${line2}</span>
          <span class="sub2 num" style="text-align:right">${scTxt}</span></button>
          ${open ? `<div class="accd" style="gap:0">${body}</div>` : ''}</div>`;
      }).join('');
    };
    draw(null);
    feed(`forecast/${s}.json`, 60000).then(fc => { if (!c.obsSym || c.obsSym() === s) draw(fc); });
  }
  document.addEventListener('click', e => { const b = e.target.closest('[data-hz]'); if (!b) return; hzOpen = hzOpen === b.dataset.hz ? null : b.dataset.hz; trend(c.obsSym ? c.obsSym() : 'BTC'); });

  // ── 청산: 엔진 청산 추정 지도(readmodel derivs LIQ_BUCKET). 가격대별 막대 + 현재가에서 바깥으로 누적.
  function liq(s) {
    const p = last(s), rows = (S[s].liq || []).filter(q => q[1] > p * 0.9 && q[0] < p * 1.1).sort((a, b) => b[0] - a[0]);
    $('#liqMeta').textContent = rows.length ? '엔진 추정 · ±10%' : '';
    if (!rows.length) { $('#liqBox').innerHTML = `<p class="faint" style="font-size:13px">${D.liveError ? '엔진 조회 실패' : '이 심볼의 엔진 청산 추정 행이 없습니다'}</p><div id="liqExtra"></div>`; liqExtra(s); return; }
    const RH = Math.max(4, Math.min(9, Math.floor(420 / rows.length))), W = 300, Hh = rows.length * RH + 4, mx = Math.max(1e-9, ...rows.map(q => q[2] + q[3]));
    let cl = 0, cs = 0; const cum = new Map();
    rows.filter(q => q[1] <= p).forEach(q => { cl += q[2]; cum.set(q, cl); });
    rows.filter(q => q[0] > p).slice().reverse().forEach(q => { cs += q[3]; cum.set(q, cs); });
    const cmax = Math.max(cl, cs, 1e-9), yOf = i => 2 + i * RH;
    let svg = `<svg viewBox="0 0 ${W} ${Hh}" class="svgbox" role="img" aria-label="${s} 가격대별 청산 추정">`, pl = '', ps = '';
    rows.forEach((q, i) => { const y = yOf(i), wl = q[2] / mx * 210, ws = q[3] / mx * 210;
      svg += `<rect x="0" y="${y}" width="${wl}" height="${RH - 1}" fill="var(--down)" opacity="0.6"/><rect x="${wl}" y="${y}" width="${ws}" height="${RH - 1}" fill="var(--up)" opacity="0.6"/>`;
      if (cum.has(q)) { const x = (cum.get(q) / cmax * 200).toFixed(1), seg = `${x},${(y + RH / 2).toFixed(1)}`; if (q[1] <= p) pl += (pl ? 'L' : 'M') + seg; else ps = 'M' + seg + (ps ? 'L' + ps.slice(1) : ''); }
      if (i % Math.max(1, Math.round(28 / RH)) === 0) svg += `<text x="299" y="${Math.max(12, y + RH)}" font-size="12" text-anchor="end" fill="var(--ink3)" font-family="JetBrains Mono" paint-order="stroke" stroke="var(--bg)" stroke-width="3">${fp(s, q[0])}</text>`; });
    const iP = rows.findIndex(q => q[0] <= p), yP = iP < 0 ? Hh - 2 : yOf(iP);
    svg += `<path d="${pl}" fill="none" stroke="var(--down)" stroke-width="1.5"/><path d="${ps}" fill="none" stroke="var(--up)" stroke-width="1.5"/><line x1="0" x2="${W}" y1="${yP}" y2="${yP}" stroke="var(--accent)" stroke-width="2"/></svg>`;
    const near3 = side => rows.filter(q => side > 0 ? q[0] > p && q[0] < p * 1.03 : q[1] <= p && q[1] > p * 0.97).reduce((a, q) => a + (side > 0 ? q[3] : q[2]), 0);
    const top = side => rows.filter(q => side > 0 ? q[0] > p : q[1] <= p).sort((a, b) => (side > 0 ? b[3] - a[3] : b[2] - a[2]))[0];
    const tu = top(1), td = top(-1), L0 = S[s].live, u = v => v >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'B' : v >= 1e6 ? '$' + (v / 1e6).toFixed(1) + 'M' : '$' + Math.round(v).toLocaleString('en-US');
    $('#liqBox').innerHTML = svg + `<p class="faint" style="font-size:12px;margin:4px 0 10px">파랑 = 롱 청산(아래) · 빨강 = 숏 청산(위) · 선 = 현재가에서 바깥으로 누적 · <span style="color:var(--accent)">— 현재가</span></p>
      <dl class="kv num" style="font-size:13px"><dt>위 최대 군집</dt><dd>${tu ? `${fp(s, (tu[0] + tu[1]) / 2)} <span class="up">${pct(((tu[0] + tu[1]) / 2 / p - 1) * 100, 1)}</span>` : '—'}</dd>
        <dt>아래 최대 군집</dt><dd>${td ? `${fp(s, (td[0] + td[1]) / 2)} <span class="down">${pct(((td[0] + td[1]) / 2 / p - 1) * 100, 1)}</span>` : '—'}</dd>
        <dt>±3% 안 숏 · 롱</dt><dd>${u(near3(1))} · ${u(near3(-1))}</dd>
        <dt>하이퍼리퀴드 OI</dt><dd>${L0.hl_oi == null ? '—' : L0.hl_oi.toLocaleString('en-US', { maximumFractionDigits: 0 })}</dd></dl>
      <div id="liqExtra"></div>`;
    liqExtra(s);
  }

  // ── 펀딩 히트맵: 5종 최근 7일(8시간 정산 21칸), 데스크 피드 funding 이력
  function fundHeat() {
    const now = Date.now() / 1000, t0 = now - 7 * 86400, cells = 21;
    const series = c.SYMS.map(s => { const f = (S[s].funding || []).filter(r => r[0] >= t0); const bins = Array.from({ length: cells }, () => null);
      f.forEach(r => { const k = Math.min(cells - 1, Math.floor((r[0] - t0) / (7 * 86400 / cells))); bins[k] = r[1]; }); return { s, bins }; });
    const all = series.flatMap(x => x.bins).filter(v => v != null);
    if (!all.length) { $('#fundHeat').innerHTML = '<p class="faint" style="font-size:13px;margin-top:12px">펀딩 이력 없음</p>'; return; }
    const toPct = Math.max(...all.map(Math.abs)) < 0.01 ? 100 : 1, sc = 0.02;  // 피드 단위가 비율이면 %로
    const cell = v => v == null ? '<i style="background:var(--s2);opacity:.4" title="없음"></i>' : `<i style="background:color-mix(in srgb,${v >= 0 ? 'var(--up)' : 'var(--down)'} ${Math.round(Math.min(1, Math.abs(v * toPct) / sc) * 70)}%,var(--s2))" title="${(v * toPct >= 0 ? '+' : '−') + Math.abs(v * toPct).toFixed(4)}%"></i>`;
    $('#fundHeat').innerHTML = `<div class="ph2" style="margin:16px 0 6px"><h3 style="font-size:13.5px">펀딩 히트맵 · 7일</h3><span class="meta">8시간 정산</span></div>
      <div class="fheat">${series.map(x => `<span style="font-weight:600">${x.s}</span>${x.bins.map(cell).join('')}`).join('')}</div>
      <div class="num" style="display:flex;justify-content:space-between;font-size:12px;color:var(--ink3);margin-top:4px"><span>7일 전</span><span>−0.02% <i style="display:inline-block;width:60px;height:5px;border-radius:2px;vertical-align:2px;background:linear-gradient(90deg,var(--down),var(--s2),var(--up))"></i> +0.02%</span><span>지금</span></div>`;
  }

  // ── 경제 일정: 레이크 매크로 달력(다가오는 발표 + 예상 + 예측시장 + 과거 BTC 반응). 누르면 펼침, '자세히' = 기존 팝업.
  let evOpen = null, evCore = false;
  const CORE = ['CPI', 'FOMC', 'NFP'];
  function events() {
    const M = D.macro;
    if (!M || !M.up || !M.up.length) { $('#evBox').innerHTML = '<p class="faint" style="font-size:13px">다가오는 일정 없음(매크로 달력 미수신)</p>'; return; }
    const ups = M.up.filter(u => !evCore || CORE.includes(u.kind)).slice(0, 10), now = Date.now() / 1000;
    if (evOpen == null && ups[0]) evOpen = `${ups[0].kind}:${ups[0].t}`;
    const left = t => { const d = Math.max(0, t - now); const dd = Math.floor(d / 86400), hh = Math.floor(d % 86400 / 3600); return dd ? `${dd}일 ${hh}시간 뒤` : `${hh}시간 ${Math.floor(d % 3600 / 60)}분 뒤`; };
    $('#evBox').innerHTML = ups.map(u => { const id = `${u.kind}:${u.t}`, open = evOpen === id, st = M.stats && M.stats[u.kind];
      const probs = u.kind === 'FOMC' && Array.isArray(u.kalshi) ? u.kalshi.filter(x => x[1] >= 0.01).sort((a, b) => b[1] - a[1]).slice(0, 5) : null;
      const exp = u.ff && u.ff.forecast ? u.ff.forecast : u.kind === 'CPI' && u.kalshi && u.kalshi.mean != null ? u.kalshi.mean.toFixed(2) + '%' : probs && probs[0] ? probs[0][0] : '—';
      return `<div class="acc"><button class="acch" type="button" aria-expanded="${open}" data-evo="${id}">
          <span class="nm">${CORE.includes(u.kind) ? '<span class="tag2" style="color:var(--accent);background:var(--accent-soft)">핵심</span>' : ''}${esc(c.KN[u.kind] || u.kind)}</span><span class="num" style="font-size:12.5px;font-weight:600">${left(u.t)}</span>
          <span class="sub2 num">${kst(u.t)} 발표</span><span class="sub2" style="text-align:right">예상 <b class="num" style="color:var(--accent);font-weight:600">${esc(exp)}</b></span></button>
        ${open ? `<div class="accd"><span>${c.consText(u)}</span>
          ${probs ? `<span class="faint" style="font-size:12.5px">시장이 보는 가능성 · 칼시</span>${probs.map(x => `<div class="pbar"><span>${esc(x[0])}</span><span><i style="width:${(x[1] * 100).toFixed(0)}%;background:${x === probs[0] ? 'var(--accent)' : 'var(--ink3)'}"></i></span><span class="num" style="text-align:right;font-weight:600">${(x[1] * 100).toFixed(0)}%</span></div>`).join('')}` : ''}
          ${st ? `<span class="faint" style="font-size:12.5px">이 결과면 과거 BTC 24시간</span>
            <table class="t" style="font-size:12.5px"><thead><tr><th>결과</th><th>횟수</th><th>평균</th></tr></thead><tbody>
            <tr><td>예상보다 ${u.kind === 'NFP' ? '강함' : u.kind === 'FOMC' ? '매파' : '높음'}</td><td class="num">${st.hot_n ?? '—'}</td><td class="num ${cls(st.hot_avg24 || 0)}">${pct(st.hot_avg24, 2)}</td></tr>
            <tr><td>예상보다 ${u.kind === 'NFP' ? '약함' : u.kind === 'FOMC' ? '비둘기' : '낮음'}</td><td class="num">${st.cool_n ?? '—'}</td><td class="num ${cls(st.cool_avg24 || 0)}">${pct(st.cool_avg24, 2)}</td></tr></tbody></table>
            <span class="faint" style="font-size:12px">발표 뒤 24시간 평균 절대 변동 ${st.abs_avg24 ?? '—'}% · 앞뒤 30분 신규 진입 멈춤</span>` : '<span class="faint" style="font-size:12.5px">과거 반응 통계 없음</span>'}
          <button class="btn" type="button" data-ev="${id}" style="justify-self:start">자세히 · 지난 발표</button></div>` : ''}</div>`; }).join('')
      + '<p class="faint" style="font-size:12px;margin-top:8px">시각 KST · 예상 = ForexFactory 주간 · 가능성 = 칼시 · 반응 = 레이크 macro_surprise</p>';
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-evo]'); if (b) { evOpen = evOpen === b.dataset.evo ? '' : b.dataset.evo; events(); }
    const f = e.target.closest('[data-evf]'); if (f) { evCore = f.dataset.evf === '1'; document.querySelectorAll('#evSeg [data-evf]').forEach(x => x.setAttribute('aria-pressed', String(x === f))); evOpen = null; events(); }
  });


  // ── 데스크 곁가지 피드(2026-10-21 "수집도 연결해놔"): /api/v1/feed/{liq_prints/<SYM>, liq/<SYM>, hl_whales, news}.json
  //    엔진 밖 수집이라 출처·시각을 같이 적는다. 파일이 없거나 오래되면 그대로 밝힌다(지어내지 않음).
  const fcache = {};
  async function feed(name, maxAgeMs = 60000) {
    const c0 = fcache[name], now = Date.now();
    if (c0 && now - c0.t < maxAgeMs) return c0.v;
    try { const r = await fetch(`/api/v1/feed/${name}`, { cache: 'no-store' }); const v = r.ok ? await r.json() : null; fcache[name] = { t: now, v }; return v; }
    catch (e) { fcache[name] = { t: now, v: null }; return null; }
  }
  const usdK = v => v == null ? '—' : v >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'B' : v >= 1e6 ? '$' + (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? '$' + (v / 1e3).toFixed(0) + 'K' : '$' + Math.round(v);
  const ago = sec => { const d = Math.max(0, Date.now() / 1000 - sec); return d < 120 ? Math.round(d) + '초 전' : d < 5400 ? Math.round(d / 60) + '분 전' : d < 172800 ? Math.round(d / 3600) + '시간 전' : Math.round(d / 86400) + '일 전'; };
  const kday = sec => kst(sec, { hour: undefined, minute: undefined });

  async function liqExtra(s) {
    const [pr, hm, wh] = await Promise.all([feed(`liq_prints/${s}.json`, 15000), feed(`liq/${s}.json`, 300000), feed('hl_whales.json', 120000)]);
    if (c.obsSym && c.obsSym() !== s) return;
    const box = $('#liqExtra'); if (!box) return;
    let h = '';
    // 1) 실제 체결 청산(OKX)
    h += `<div class="ph2" style="margin:16px 0 6px"><h3 style="font-size:13.5px">실제 체결 청산</h3><span class="meta">${pr ? `OKX · ${ago(pr.at)}` : '수신 없음'}</span></div>`;
    if (pr && pr.sums) {
      h += `<table class="t" style="font-size:12.5px"><thead><tr><th>기간</th><th>롱 청산</th><th>숏 청산</th><th>건수</th></tr></thead><tbody>${[['1시간', 'h1'], ['4시간', 'h4'], ['24시간', 'h24']].map(([k, key]) => { const x = pr.sums[key] || {}; return `<tr><td>${k}</td><td class="num down">${usdK(x.long)}</td><td class="num up">${usdK(x.short)}</td><td class="num muted">${x.n ?? 0}</td></tr>`; }).join('')}</tbody></table>`;
      const big = (pr.big || []).slice(-5).reverse();
      if (big.length) h += `<p class="faint" style="font-size:12px;margin-top:6px">큰 청산(10만 달러↑) ${big.map(b => `<span class="num ${b.side === 'long' ? 'down' : 'up'}">${b.side === 'long' ? '롱' : '숏'} ${usdK(b.usd)} @${fp(s, b.px)}</span>`).join(' · ')}</p>`;
      h += `<p class="faint" style="font-size:12px;margin-top:4px">바이낸스 청산 스트림이 이 호스트에 안 들어와 OKX USDT 무기한 체결로 봅니다 — 시장 전체 규모가 아니라 방향·쏠림 참고용.</p>`;
    } else h += '<p class="faint" style="font-size:12.5px">청산 중계(crypto_liq_relay)가 아직 파일을 쓰지 않았습니다.</p>';
    // 2) 시간대별 청산 히트맵(엔진 청산지도 덤프 · 레이크 기준)
    h += `<div class="ph2" style="margin:18px 0 6px"><h3 style="font-size:13.5px">청산 히트맵 · 14일</h3><span class="meta">${hm ? `레이크 끝 ${kday(hm.lake_end)}` : '없음'}</span></div>`;
    if (hm && hm.times && hm.times.length) {
      const oiEnd = hm.inputs_end && hm.inputs_end.open_interest_hist_1m;
      h += `<canvas id="liqHeat" width="560" height="440" style="width:100%;height:auto;display:block;border-radius:4px" role="img" aria-label="${s} 청산 추정 가격×시간 히트맵"></canvas>
        <div class="num" style="display:flex;justify-content:space-between;font-size:12px;color:var(--ink3);margin-top:4px"><span>${kday(hm.times[0])}</span><span>${kday(hm.times[hm.times.length - 1])}</span></div>
        <p class="faint" style="font-size:12px;margin-top:4px;line-height:1.5">파랑 = 롱 청산 추정 · 빨강 = 숏 청산 추정 · 선 = 가격. 공개 아카이브라 하루 늦게 채워집니다(${kday(hm.lake_end)}까지). ${Date.now() / 1000 - hm.lake_end > 2.5 * 86400 ? `<span class="warnc">레이크 갱신이 멈춰 그 뒤는 비어 있습니다. ${oiEnd ? `미결제약정은 ${kday(oiEnd)}까지.` : ''}</span>` : ''}${hm.inputs_end && hm.inputs_end.positioning_1m && Date.now() / 1000 - hm.inputs_end.positioning_1m > 2.5 * 86400 ? ` 롱숏 비율은 ${kday(hm.inputs_end.positioning_1m)}까지라 롱·숏 나눔은 그 뒤 추정이 거칠어집니다.` : ''}</p>`;
    } else h += '<p class="faint" style="font-size:12.5px">히트맵 파일 없음 — 데스크 피드가 1시간마다 만듭니다.</p>';
    // 3) 하이퍼리퀴드 고래(상위 지갑 포지션)
    const ps = wh && wh.per_symbol && wh.per_symbol[s];
    h += `<div class="ph2" style="margin:18px 0 6px"><h3 style="font-size:13.5px">하이퍼리퀴드 고래</h3><span class="meta">${wh ? `상위 ${wh.n_wallets}지갑 · ${ago(wh.at)}` : '수신 없음'}</span></div>`;
    if (ps) {
      const tot = ps.long_usd + ps.short_usd, lp = tot ? ps.long_usd / tot * 100 : 0;
      h += `<div style="display:flex;justify-content:space-between;font-size:12.5px"><span class="up">롱 ${usdK(ps.long_usd)} · ${ps.n_long}개</span><span class="down">숏 ${usdK(ps.short_usd)} · ${ps.n_short}개</span></div>
        <div style="display:flex;height:6px;border-radius:3px;overflow:hidden;margin:4px 0 6px"><i style="width:${lp}%;background:var(--up)"></i><i style="width:${100 - lp}%;background:var(--down)"></i></div>
        <dl class="kv num" style="font-size:12.5px"><dt>평균 진입 롱 · 숏</dt><dd>${ps.avg_entry_long ? fp(s, ps.avg_entry_long) : '—'} · ${ps.avg_entry_short ? fp(s, ps.avg_entry_short) : '—'}</dd><dt>최대 지갑 비중</dt><dd class="${ps.top1_share >= 0.3 ? 'warnc' : ''}">${(ps.top1_share * 100).toFixed(0)}%</dd></dl>
        ${ps.top1_share >= 0.3 ? '<p class="faint" style="font-size:12px;margin-top:4px">한두 지갑이 대부분이라 고래 전체의 합의로 읽지 않습니다.</p>' : ''}`;
      const top = (wh.top || []).filter(t => t.coin === s).slice(0, 5);
      if (top.length) h += `<table class="t" style="font-size:12px;margin-top:6px"><thead><tr><th>지갑</th><th>방향·크기</th><th>진입 · 청산가</th></tr></thead><tbody>${top.map(t => `<tr><td class="num faint">${esc(t.addr_short)}</td><td class="num ${t.side === 'long' ? 'up' : 'down'}">${t.side === 'long' ? '롱' : '숏'} ${usdK(t.size_usd)}<div class="faint" style="font-size:11.5px">${t.lev}배 · 평가 ${usdK(Math.abs(t.upnl_usd))}${t.upnl_usd < 0 ? ' 손실' : ' 이익'}</div></td><td class="num">${fp(s, t.entry)}<div class="faint" style="font-size:11.5px">${t.liq_px ? fp(s, t.liq_px) : '—'}</div></td></tr>`).join('')}</tbody></table>`;
    } else h += '<p class="faint" style="font-size:12.5px">이 심볼 고래 포지션 없음</p>';
    box.innerHTML = h;
    const cv = $('#liqHeat'); if (cv && hm) drawHeat(cv, hm);
  }
  function drawHeat(cv, hm) {
    const g = cv.getContext('2d'), W = cv.width, Hh = cv.height, nt = hm.times.length, np = hm.prices.length, cw = W / nt, ch = Hh / np, mx = Math.max(1, hm.max || 1);
    const cs = getComputedStyle(document.documentElement), col = v => cs.getPropertyValue(v).trim();
    g.fillStyle = col('--s1'); g.fillRect(0, 0, W, Hh);
    const rgb = hex => { const m = hex.replace('#', ''); return [0, 2, 4].map(i => parseInt(m.slice(i, i + 2), 16)); };
    const L = rgb(col('--down') || '#4a8dff'), S2 = rgb(col('--up') || '#ff5468');
    for (let t = 0; t < nt; t++) for (let p = 0; p < np; p++) {
      const lv = Math.sqrt((hm.long[t][p] || 0) / mx), sv = Math.sqrt((hm.short[t][p] || 0) / mx); if (lv < 0.03 && sv < 0.03) continue;
      const y = Hh - (p + 1) * ch;
      if (lv >= 0.03) { g.fillStyle = `rgba(${L[0]},${L[1]},${L[2]},${Math.min(0.95, lv)})`; g.fillRect(t * cw, y, Math.ceil(cw), Math.ceil(ch)); }
      if (sv >= 0.03) { g.fillStyle = `rgba(${S2[0]},${S2[1]},${S2[2]},${Math.min(0.95, sv)})`; g.fillRect(t * cw, y, Math.ceil(cw), Math.ceil(ch)); }
    }
    const pLo = hm.prices[0] - hm.bin_px / 2, pHi = hm.prices[np - 1] + hm.bin_px / 2, yp = v => Hh - (v - pLo) / (pHi - pLo) * Hh;
    g.strokeStyle = col('--ink'); g.lineWidth = 2; g.beginPath(); hm.ref_px.forEach((v, t) => { if (v == null) return; const x = t * cw + cw / 2, y = yp(v); t ? g.lineTo(x, y) : g.moveTo(x, y); }); g.stroke();
    g.fillStyle = col('--ink3'); g.font = '20px JetBrains Mono'; g.textAlign = 'right';
    [0.15, 0.5, 0.85].forEach(f => { const v = pLo + (pHi - pLo) * f; g.fillText(Math.round(v).toLocaleString('en-US'), W - 6, yp(v) - 4); });
  }

  // ── 뉴스(데스크 피드 news.json): 분류 전에는 제목·출처·심볼만, 분류되면 방향·위험 표시
  let newsF = 0;
  const DIR = { long: ['롱 우호', 'var(--up)'], short: ['숏 우호', 'var(--down)'], neutral: ['중립', 'var(--ink3)'] };
  const newsRow = (n, compact) => { const d = n.direction ? DIR[n.direction] : null;
    return `<div style="padding:${compact ? 7 : 9}px 0;border-bottom:1px solid var(--line)"><a href="${esc(n.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--ink);text-decoration:none;font-size:${compact ? 13 : 13.5}px;line-height:1.45;display:block">${esc(n.title_ko || n.title)}</a>
      <div style="display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline;margin-top:3px;font-size:12px;color:var(--ink3)">${d ? `<span class="tag2" style="color:${d[1]}">${d[0]}</span>` : '<span class="tag2">미분류</span>'}${(n.symbols || []).map(x => `<b class="num" style="font-weight:500;color:var(--ink2)">${esc(x)}</b>`).join('')}<span>${esc(n.source)}</span><span class="num" style="margin-left:auto">${ago(n.at)}</span></div></div>`; };
  async function news(s) {
    const nf = await feed('news.json', 60000), box = $('#newsBox'); if (!box) return;
    if (!nf || !nf.items) { box.innerHTML = '<p class="faint" style="font-size:13px">뉴스 피드 없음 — 데스크 피드가 15분마다 모읍니다.</p>'; return; }
    const items = nf.items.filter(n => !newsF || (n.symbols || []).includes(s)).slice(0, 30), nc = nf.items.filter(n => n.direction).length;
    box.innerHTML = (items.length ? items.map(n => newsRow(n, false)).join('') : '<p class="faint" style="font-size:13px">이 심볼 관련 뉴스 없음</p>')
      + `<p class="faint" style="font-size:12px;margin-top:8px;line-height:1.5">RSS(CoinDesk·Cointelegraph·Decrypt·Fed·SEC·Finnhub) · ${ago(nf.at)} 수집 · 분류 ${nc}/${nf.items.length}건${nc ? '' : ' — 분류 모델(Ollaya)이 꺼져 있어 미분류로 표시'}</p>`;
  }
  async function briefNews() {
    const nf = await feed('news.json', 60000), box = $('#briefNews'); if (!box) return;
    box.innerHTML = nf && nf.items && nf.items.length ? nf.items.filter(n => (n.symbols || []).length).slice(0, 6).map(n => newsRow(n, true)).join('') || nf.items.slice(0, 6).map(n => newsRow(n, true)).join('') : '<p class="faint" style="font-size:13px">뉴스 피드 없음</p>';
  }
  document.addEventListener('click', e => { const b = e.target.closest('[data-newsf]'); if (!b) return; newsF = +b.dataset.newsf; document.querySelectorAll('#newsSeg [data-newsf]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); news(c.obsSym ? c.obsSym() : 'BTC'); });

  // ── 검증 신호(데스크 피드 signals/<SYM>.json · signals/catalog.json, scripts/ops/crypto_signal_marks.py, 2026-10-21 정민님
  //    "건수 적어도 근거 있는 신호는 차트에 표시, 승률과 함께"). 포함 = 세 구간(앞·뒤·2026) 모두 평균 R > 0, 구간당 5건 이상.
  //    강한 신호 = 세 구간 모두 평균 +0.2R 이상. 봇은 이 신호를 쓰지 않는다.
  // 고르기 상태(브라우저 기억): 어떤 신호를 차트에 띄울지 · 판정 모양 · 진입·손절·목표선. 처음엔 강한 신호만.
  const SIG_KEY = 'desk.sig.v1';
  const sigPref = (() => { try { return JSON.parse(localStorage.getItem(SIG_KEY) || 'null'); } catch (e) { return null; } })() || { sel: null, geo: true, lines: true, on: false };
  const saveSig = () => { try { localStorage.setItem(SIG_KEY, JSON.stringify(sigPref)); } catch (e) { /* 저장 불가(사생활 모드 등) — 이번 화면에서만 유지 */ } };
  const WIN = ['앞', '뒤', '2026'];
  const SIG_SHORT = { '권총차트(지속)': ['권총', '권총'], '쌍바닥쌍봉': ['쌍바닥', '쌍봉'], '골든데드크로스': ['골든', '데드'], '깃발': ['깃발', '깃발'], '일봉 20일 돌파': ['20일 돌파', '20일 이탈'],
    '상승하락삼각형': ['상승삼각', '하락삼각'], '90일신고가': ['90일 신고가', '90일 신저가'], '인사이드바': ['인사이드', '인사이드'], 'A안 20봉 채널 돌파': ['20봉 돌파', '20봉 이탈'], 'OI동반돌파': ['OI 돌파', 'OI 이탈'] };
  const sigLabel = (g, short) => { const nm = SIG_SHORT[g.name], txt = nm ? nm[g.dir === '롱' ? 0 : 1] : g.name; return short ? txt + (g.tf === '1D' ? '·일' : '') : `${txt} · ${g.tf === '1D' ? '일봉' : '4시간'}`; };
  const isStrong = g => g.included && WIN.every(k => g.stats[k] && g.stats[k].r != null && g.stats[k].r >= 0.2);
  const pooled = g => { const n = WIN.reduce((a, k) => a + (g.stats[k].n || 0), 0); return n ? { n, win: WIN.reduce((a, k) => a + (g.stats[k].win || 0) * g.stats[k].n, 0) / n, r: WIN.reduce((a, k) => a + (g.stats[k].r || 0) * g.stats[k].n, 0) / n } : { n: 0, win: 0, r: 0 }; };
  const rTxt = r => r == null ? '—' : `${r >= 0 ? '+' : '−'}${Math.abs(r).toFixed(2)}R`;
  const STATE_CLS = { '목표 도달': 'okc', '추적 익절': 'okc', '본절': 'faint', '손절': 'warnc', '진행 중': '' };
  const GROUPS = [['패턴', '패턴형 — 모양이 완성되고 돌파'], ['돌파', '돌파형 — 신고가·채널·전 고점'], ['교차', '교차형 — 이평선 교차']];
  let sigCat = null;
  const selSet = () => new Set(sigPref.sel || (sigCat ? sigCat.signals.filter(isStrong).map(g => g.id) : []));
  function pick(mode) {
    if (!sigCat) return;
    const all = sigCat.signals;
    sigPref.sel = mode === 'strong' ? all.filter(isStrong).map(g => g.id) : mode === 'inc' ? all.filter(g => g.included).map(g => g.id) : mode === 'all' ? all.map(g => g.id) : [];
    saveSig();
  }
  async function signals(s) {
    const [cat, mk] = await Promise.all([feed('signals/catalog.json', 600000), feed(`signals/${s}.json`, 60000)]);
    if (c.obsSym && c.obsSym() !== s) return null;
    const box = $('#sigBox'), meta = $('#sigMeta'); if (!box) return null;
    if (!cat || !mk || !cat.signals) { box.innerHTML = '<p class="faint" style="font-size:13px">신호 피드 없음 — 데스크 피드가 15분마다 만듭니다(crypto_signal_marks).</p>'; meta.textContent = ''; return { marks: [], geo: false, lines: false }; }
    sigCat = cat;
    const byId = Object.fromEntries(cat.signals.map(g => [g.id, g])), sel = selSet();
    const marks = mk.marks.filter(m => byId[m.id] && sel.has(m.id)).map(m => ({ ...m, g: byId[m.id] }));
    meta.innerHTML = `연구 검증 신호 · 봇 미사용 · ${ago(mk.at)} 계산${mk.researched ? '' : ' · <span class="warnc">연구에 없던 심볼 — 같은 규칙만 적용</span>'}`;
    const counts = {}; mk.marks.forEach(m => { counts[m.id] = (counts[m.id] || 0) + 1; });
    if (sigPref.on === false) marks.length = 0;
    sigDlgData = { cat, counts, byId };
    let h = `<div id="sigTer"></div>`
      + `<div class="irow"><span class="nm">검증 신호 목록<small>TERDIEN 밖 신호까지 · ${sel.size}종 고름</small></span><button class="iconbtn eye" type="button" data-sigeye="1" aria-pressed="${sigPref.on !== false}" aria-label="검증 신호 보이기" title="보이기">${c.EYE}</button><button class="iconbtn" type="button" data-sigcfg="1" aria-label="검증 신호 설정" title="신호 고르기">${c.GEAR}</button></div>`
      + `<div id="sigPat"></div>`;
    const live = marks.filter(m => m.state === '진행 중').sort((a, b) => b.t - a.t);
    h += `<div class="ph2" style="margin:18px 0 6px"><h3 style="font-size:13.5px">지금 살아 있는 신호</h3><span class="meta">${live.length}개</span></div>`;
    if (live.length) h += live.map(m => { const p = pooled(m.g), up = m.dir === '롱';
      return `<div style="padding:8px 0;border-bottom:1px solid var(--line)"><div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline"><b class="${up ? 'up' : 'down'}" style="font-weight:600">${up ? '▲' : '▼'} ${esc(sigLabel(m.g))} ${esc(m.dir)}</b><span class="num faint" style="font-size:12px">${kst(m.t)}</span></div>
        ${m.clear || m.stack ? `<div style="margin-top:2px">${m.clear ? '<span class="tag2">목표까지 저항 없음</span> ' : ''}${m.stack ? `<span class="tag2">겹친 신호 ${m.stack}</span>` : ''}</div>` : ''}
        <div class="num" style="font-size:12.5px;color:var(--ink2);margin-top:2px">기준 ${fp(s, m.entry)} · 손절 ${fp(s, m.stop)}${m.target != null ? ` · 목표 ${fp(s, m.target)}` : ''}</div>
        <div style="font-size:12px;color:var(--ink3);margin-top:2px">과거 ${p.n}건 승률 ${(p.win * 100).toFixed(0)}% · 평균 <span class="num ${cls(p.r)}">${rTxt(p.r)}</span> · 2026 <span class="num ${cls(m.g.stats['2026'].r)}">${rTxt(m.g.stats['2026'].r)}</span> (${m.g.stats['2026'].n}건)</div></div>`; }).join('');
    else h += `<p class="faint" style="font-size:12.5px">${sel.size ? '고른 신호 중 지금 진행 중인 것 없음' : '고른 신호 없음 — 위에서 체크하세요'}</p>`;
    const done = marks.filter(m => m.state !== '진행 중').slice(-8).reverse();
    h += `<div class="ph2" style="margin:18px 0 6px"><h3 style="font-size:13.5px">최근 결과 · 이 심볼</h3><span class="meta">4시간 180일 · 일봉 540일</span></div>`;
    h += done.length ? `<table class="t" style="font-size:12.5px"><thead><tr><th>신호</th><th>발생</th><th>결과</th><th>R</th></tr></thead><tbody>${done.map(m => `<tr><td class="${m.dir === '롱' ? 'up' : 'down'}">${esc(sigLabel(m.g, true))} ${esc(m.dir)}</td><td class="num muted">${kday(m.t)}</td><td class="${STATE_CLS[m.state] || ''}">${esc(m.state)}</td><td class="num ${cls(m.r || 0)}">${rTxt(m.r)}</td></tr>`).join('')}</tbody></table>`
      : '<p class="faint" style="font-size:12.5px">이 기간 끝난 신호 없음</p>';
    h += `<p class="cap">${esc(cat.rule)}. 구간 = 앞 ${esc(cat.windows['앞'])} · 뒤 ${esc(cat.windows['뒤'])} · 2026 ${esc(cat.windows['2026'])}. 강 = 세 구간 모두 +0.2R 이상 · 보류 = 한 구간 이상 손실이거나 표본 부족. 판정은 섀도우 적중으로.</p>`;
    box.innerHTML = h;
    if (c.fillSigToggles) c.fillSigToggles();
    return { marks, geo: sigPref.geo, lines: sigPref.lines };
  }
  let sigDlgData = null;
  function sigDialog() {
    if (!sigDlgData || !c.openDlg) return;
    const { cat, counts } = sigDlgData, sel = selSet();
    let h = `<div class="pn-h"><h2>검증 신호 고르기</h2><button class="btn" data-close="1">닫기</button></div>
      <div class="seg" role="group" aria-label="신호 묶음" style="margin-bottom:10px"><button data-sigpick="strong">강한 신호</button><button data-sigpick="inc">포함 전체</button><button data-sigpick="all">보류까지</button><button data-sigpick="none">모두 끄기</button></div>
      <label class="sigrow"><input type="checkbox" data-sigopt2="geo" ${sigPref.geo ? 'checked' : ''}><span class="nm">판정 모양 그리기</span><span class="sst">박스·추세선·넥라인·채널</span></label>
      <label class="sigrow"><input type="checkbox" data-sigopt2="lines" ${sigPref.lines ? 'checked' : ''}><span class="nm">진입·손절·목표선</span><span class="sst">진행 중인 신호만 · 신호마다 최신 1개</span></label>`;
    GROUPS.forEach(([gk, gname]) => { const gs = cat.signals.filter(g => g.group === gk).sort((a, b) => (b.included - a.included) || (pooled(b).r - pooled(a).r)); if (!gs.length) return;
      h += `<p class="ovgrp">${gname}</p>` + gs.map(g => { const p = pooled(g), up = g.dir === '롱';
        return `<label class="sigrow"><input type="checkbox" data-sigid="${esc(g.id)}" ${sel.has(g.id) ? 'checked' : ''}><span class="nm"><span class="${up ? 'up' : 'down'}">${up ? '▲' : '▼'} ${esc(sigLabel(g))}</span>${g.included ? (isStrong(g) ? ' <span class="tag2">강</span>' : '') : ' <span class="tag2 faint">보류</span>'}</span><span class="sst num">${p.n}건 · 승률 ${(p.win * 100).toFixed(0)}% · 평균 <b class="${cls(p.r)}" style="font-weight:500">${rTxt(p.r)}</b> · 이 심볼 ${counts[g.id] || 0}회</span></label>`; }).join(''); });
    h += `<p class="cap">${esc(cat.rule)}. 강 = 세 구간 모두 +0.2R 이상 · 보류 = 한 구간 이상 손실이거나 표본 부족.</p>`;
    c.openDlg(h);
  }
  document.addEventListener('click', e => {
    if (e.target.closest('[data-sigcfg]')) { sigDialog(); return; }
    const se = e.target.closest('[data-sigeye]'); if (se) { sigPref.on = sigPref.on === false; saveSig(); if (c.onSigScope) c.onSigScope(); return; }
    const p = e.target.closest('[data-sigpick]'); if (p) { pick(p.dataset.sigpick); if (c.onSigScope) c.onSigScope(); sigDialog(); return; }
    const o = e.target.closest('[data-sigopt]'); if (o) { const k = o.dataset.sigopt; sigPref[k] = !sigPref[k]; saveSig(); if (c.onSigScope) c.onSigScope(); }
  });
  document.addEventListener('change', e => { const o2 = e.target.closest('[data-sigopt2]'); if (o2) { sigPref[o2.dataset.sigopt2] = o2.checked; saveSig(); if (c.onSigScope) c.onSigScope(); return; } });
  document.addEventListener('change', e => { const b = e.target.closest('[data-sigid]'); if (!b) return; const sel = selSet(); b.checked ? sel.add(b.dataset.sigid) : sel.delete(b.dataset.sigid); sigPref.sel = [...sel]; saveSig(); if (c.onSigScope) c.onSigScope(); });

  // 섀도우 차트 표식 = 세 엔진 표식을 합친 것(돌파 breakout_v3 · 지지 눌림 zone3_sp · 20일 신저가 숏 turtle_short(BTC만) /<SYM>.json), 성적 = BTC 묶음 계좌 shadow_mix/model.json.
  async function terdien(s) {
    const [b, z, t, model] = await Promise.all([feed(`breakout_v3/${s}.json`, 300000), feed(`zone3_sp/${s}.json`, 300000),
      s === 'BTC' ? feed(`turtle_short/${s}.json`, 300000) : Promise.resolve(null), feed('shadow_mix/model.json', 300000)]);
    if (!b && !z && !t) return { doc: null, model };
    const docs = [b, z, t].filter(Boolean);
    return { doc: { at: Math.max(...docs.map(d => d.at || 0)), data_end: Math.min(...docs.map(d => d.data_end || Infinity)), line: [], sources: {},
      marks: docs.flatMap(d => d.marks || []).sort((x, y) => x.t - y.t) }, model };
  }

  return { trend, liq, fundHeat, events, news, briefNews, signals, sigLabel, terdien };
}
