export const meta = {
  name: 'b3a-fire-fresh-design',
  description: 'B3a fire-시점 fresh S/R 재유도 설계 — 진입이 최대 4h stale 좌표로 실발주(SEG5-F1) 교정. 4렌즈 독립설계 → 적대 교차비평 → 종합. 라이브 fire-time SL/TP 변경=blow-out 위험.',
  phases: [
    { title: 'Design', detail: '4 전문 렌즈 독립 설계' },
    { title: 'Critique', detail: '적대 교차비평' },
    { title: 'Synthesize', detail: '단일 B3a 구현 스펙' },
  ],
}

const BRIEF = [
  '[B3a 설계 과제 — fire-시점 fresh S/R 재유도]',
  '문제(SEG5-F1, 설계패널 P0): zone scenario 진입 SL/TP 가 enqueue 시점에 동결. 가격이 zone 으로 돌아오기까지 최대 TTL 4h(scenario_queue _ttl_min default 240분). 그 사이 새 캔들로 구조(S/R)가 이동/무효화돼도 fire 는 4h 전 좌표로 실발주·thesis 검증 → 잘못된 위치 SL(즉시손절)·무의미 TP(지나간 저항). D3 regime·D6 approach 는 fire-시점 fresh recompute 하나 가격 좌표 자체는 동결.',
  '',
  '[fire 경로 실코드 (bot.py _fire_fn ~1009-1098)]',
  '_sig = build_scenario_signal(rec, leg, mark)  // scenario_fire.py — SL=rec[structural_sl], TP1=rec[tp] (동결값). fire-time min_sl_pct 가드 있음(scenario_fire.py:62 abs(mark-sl)<_min_sl_pct()*mark→None).',
  '_snap = snaps.get(symbol)  // ★ fresh snapshot 이미 가용',
  'build_thesis(rec, leg, mark, snapshot=_snap)  // D2 RR = rec.structural_sl/tp(동결)+fire mark; D3/D6 = fresh _snap. is_valid=False면 blocked(revert+retry).',
  'execute_signal(_sig, ...)  // full-gate(kill/dup/fee/SEQ/risk)',
  'fire 트리거: scenario_queue._touched — long mark<=enter1 / short mark>=enter1 (가격이 zone 좌표로 돌아옴). 즉 fire 시점 mark≈enter1(zone 도달), enqueue(mark>enter1 위에서 접근)와 맥락 다름.',
  'rec = ZoneScenario dict: side/source_engine/engine/trade_style/enter1/enter2/structural_sl/tp/target_lo/target_hi/atr/decision_id/carry.',
  '',
  '[B2 로 바뀐 build_zone_scenario (engine/analysis/zone_scenario.py — 재유도 재사용 후보)]',
  'build_zone_scenario(snapshot, side, engine, decision_id=, trade_style=, carry=) → ZoneScenario | None. 내부=get_style_spec(trade_style).sr_tfs → build_sr_map(snapshot, sr_tfs) → select_style_sr → target/opposite.',
  '가드: D1 straddle(target.role==straddle or target is opposite→None), born_pct(long enter1=target.hi<mark / short enter1=target.lo>mark 아니면 None), cross-TF deeper, TF-correct ATR(floor zone TF), min_sl_pct/buffer parity, compute_expected_net_r room.',
  '핵심 난점: born_pct 불변은 enter1 이 현재가보다 진입유리쪽일 것을 요구. fire 시점 mark≈enter1(이미 도달)이라 fresh build_zone_scenario 를 그대로 호출하면 nearest_support 가 더 아래 zone 으로 바뀌거나 born_pct reject 가능 → 단순 재실행 부적합.',
  'sr_levels API: build_sr_map/select_style_sr/GradedZone(center/lo/hi/role/prominence_atr/touch_count/family_density/age_bars).',
  '',
  '[제약] env 방식토글 금지(구조 단일 알고리즘). codex_required(stop_loss/sizing 인접)·blow-out 위험. 기존 가드 SSOT 재사용·parity. 봇 재시작 전 미발효(코드 랜딩 안전). 이번 세션=진입까지. 0-A: 임계 데이터-도출/기존 SSOT, 직관·lookahead 금지.',
  '',
  '[열린 설계 결정 — 각 렌즈가 답할 것]',
  'Q1. fire-시점에 무엇을 재유도? (a)build_zone_scenario 전체 재실행(born_pct/straddle 충돌) (b)SL/TP 만 현재 sr_levels nearest zone 으로 갱신(enter=mark, 구조 존재 검증) (c)구조 존재/이동 검증만 하고 frozen 유지(드리프트 초과 시 skip).',
  'Q2. drift 판정: frozen structural_sl/tp 대비 fresh |Δ| 가 임계(k×ATR?) 초과 시 (a)skip 재시도 (b)fresh 갱신 발주 (c)보수적 선택. 임계 source(기존 SSOT?).',
  'Q3. fire 시점 born_pct/straddle: enqueue 용 가드를 fire 에 그대로? fire 는 가격이 zone 도달이 이미 트리거라 born_pct 무의미할 수 있음 — fire 전용 정합 검사는?',
  'Q4. 주입지점: _fire_fn 에서 rec dict 갱신(build_scenario_signal/build_thesis 둘 다 fresh) vs build_scenario_signal(snapshot 인자) vs 신규 순수 helper(zone_scenario.refresh_fire_coords). 테스트·parity.',
  'Q5. thesis_builder 정합: build_thesis D2 RR=rec.structural_sl/tp → 갱신 시 fresh RR 검증. 일관?',
  'Q6. 위험: 재유도가 SL 불리 이동(blow-out)·매 fire 재계산 churn·구조소실 시 영구 미발화. 완화.',
  'Q7. 비용편익: TTL 240분이면 staleness 유의미? recompute vs drift-skip vs keep-frozen 중 진입정확성↑ & 위험최소 는?',
].join('\n')

const DESIGN_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['lens', 'decisions', 'recompute_spec', 'risks', 'recommendation'],
  properties: {
    lens: { type: 'string' },
    decisions: {
      type: 'array',
      items: {
        type: 'object', additionalProperties: false,
        required: ['id', 'choice', 'rationale'],
        properties: { id: { type: 'string' }, choice: { type: 'string' }, rationale: { type: 'string' } },
      },
    },
    recompute_spec: { type: 'string', description: 'fire-시점 재유도 정확 절차(어디서·무엇·drift·skip vs 갱신·가드)' },
    risks: { type: 'array', items: { type: 'string' } },
    recommendation: { type: 'string' },
  },
}

const LENSES = [
  { key: 'quant', label: '퀀트', p: '퀀트 전문가. Q1 재유도 대상·Q2 drift 임계 수학(ATR 단위·기존 SSOT)·Q5 fresh RR 정합·Q7 비용편익(staleness vs churn). 드리프트 측정식·임계 정확히.' },
  { key: 'market-structure', label: '시장구조', p: '시장미시구조 전문가. Q3 fire 맥락(가격이 zone 도달=born_pct 무의미?)·Q7 구조이동 시 진입 타당성(support 깨졌으면 진입 말것)·재테스트 성공/실패 판별. 시장행동 근거.' },
  { key: 'code-arch', label: '코드아키텍처', p: '코드아키텍처 전문가. Q4 주입지점(순수 helper vs rec 갱신 vs scenario_fire 인자)·테스트성·parity·blast radius·ZoneScenario 계약·build_zone_scenario 재사용(born_pct 충돌 회피). minimal-diff.' },
  { key: 'safety', label: '안전', agentType: 'safety-reviewer', p: '매매안전 검수자. Q6 blow-out(재유도 SL 불리이동)·churn·영구미발화·no-retreat·fire min_sl_pct parity·drift-skip 무한 retry·실거래누수. 각 결정 안전 함의 + fail-safe(skip=무손실).' },
]

phase('Design')
const designs = (await parallel(LENSES.map(function (L) {
  return function () {
    return agent(
      BRIEF + '\n\n[너의 렌즈] ' + L.p + '\n\n실코드(bot.py _fire_fn ~1009-1098, engine/execution/scenario_fire.py, engine/analysis/zone_scenario.py, engine/signal/thesis_builder.py, engine/execution/scenario_queue.py)를 직접 읽고 답하라. 반환=DESIGN_SCHEMA.',
      { label: L.label, phase: 'Design', schema: DESIGN_SCHEMA, agentType: L.agentType }
    ).then(function (d) { return d ? Object.assign({}, d, { _lens: L.key }) : null })
  }
}))).filter(Boolean)

phase('Critique')
const CRIT_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['target_lens', 'conflicts', 'gaps'],
  properties: {
    target_lens: { type: 'string' },
    conflicts: {
      type: 'array',
      items: {
        type: 'object', additionalProperties: false,
        required: ['decision', 'issue', 'resolution'],
        properties: { decision: { type: 'string' }, issue: { type: 'string' }, resolution: { type: 'string' } },
      },
    },
    gaps: { type: 'array', items: { type: 'string' } },
  },
}
const summary = designs.map(function (d) {
  const dec = d.decisions.map(function (x) { return x.id + '=' + x.choice }).join(' | ')
  return '### ' + d._lens + '\n결정: ' + dec + '\n절차: ' + d.recompute_spec + '\n위험: ' + (d.risks || []).join('; ')
}).join('\n\n')
const critiques = (await parallel(designs.map(function (d) {
  return function () {
    return agent(
      BRIEF + '\n\n[4렌즈 설계]\n' + summary + "\n\n'" + d._lens + "' 설계를 적대 비평(타 렌즈 관점). 충돌(결정 상충+해소)·빠진 것. 특히 Q1 재유도방식·Q2 drift·Q3 fire born_pct·Q7 비용편익의 렌즈간 불일치. 반환=CRIT_SCHEMA(target_lens=" + d._lens + ').',
      { label: 'crit:' + d._lens, phase: 'Critique', schema: CRIT_SCHEMA }
    )
  }
}))).filter(Boolean)

phase('Synthesize')
const SYNTH_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['final_decisions', 'recompute_spec', 'injection_point', 'drift_policy', 'guards', 'risks_residual', 'test_plan', 'verdict'],
  properties: {
    final_decisions: {
      type: 'array',
      items: {
        type: 'object', additionalProperties: false,
        required: ['id', 'decision', 'why'],
        properties: { id: { type: 'string' }, decision: { type: 'string' }, why: { type: 'string' } },
      },
    },
    recompute_spec: { type: 'string' },
    injection_point: { type: 'string' },
    drift_policy: { type: 'string' },
    guards: { type: 'string' },
    risks_residual: { type: 'array', items: { type: 'string' } },
    test_plan: { type: 'array', items: { type: 'string' } },
    verdict: { type: 'string', enum: ['implement', 'implement_with_caveats', 'redesign', 'defer'] },
  },
}
const critSummary = critiques.map(function (c) {
  const conf = (c.conflicts || []).map(function (x) { return x.decision + '→' + x.resolution }).join('; ')
  return c.target_lens + ': ' + conf + ' | gaps: ' + (c.gaps || []).join('; ')
}).join('\n')
const synthesis = await agent(
  BRIEF + '\n\n[4렌즈]\n' + summary + '\n\n[교차비평]\n' + critSummary + '\n\n단일 B3a 구현 스펙으로 종합. 충돌은 안전·진입정확성·parity 우선 해소. fire-시점 재유도 정확절차+주입지점+drift정책+가드+잔여위험+테스트+구현권고(verdict). staleness 위험 < churn/blow-out 위험이면 verdict=defer 도 정직히. 반환=SYNTH_SCHEMA.',
  { label: 'synthesis', phase: 'Synthesize', schema: SYNTH_SCHEMA }
)

return { designs: designs, critiques: critiques, synthesis: synthesis }
