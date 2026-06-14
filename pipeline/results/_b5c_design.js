export const meta = {
  name: 'b5c-zone-gate-design',
  description: 'B5C zone 진입 품질게이트 배선 설계 — zone-entry 가 우회 중인 S-R+micro/adx 게이트를 과차단 없이 배선(합치기 vs 새 알고리즘). 4 전문 렌즈 독립설계 → 적대 교차비평 → 종합. 대표님 단일 알고리즘 완성.',
  phases: [
    { title: 'Design', detail: '4 전문 렌즈 독립 설계' },
    { title: 'Critique', detail: '적대 교차비평' },
    { title: 'Synthesize', detail: '단일 B5C 구현 스펙' },
  ],
}

const BRIEF = [
  '[B5C 설계 과제 — zone 진입 품질게이트 배선(단일 알고리즘 완성)]',
  '확정 결함(0-D 검증): zone-entry(단일 라이브 경로)가 scan-loop 진입 품질게이트를 통째 우회. scan 순서 = build_entry_decision(zone enqueue, bot.py:2890 상류) → persona(3270)·LLM진입파라미터(3501)·진입게이트 alt/micro/adx/S-R(2956/3002/3026) → 즉시진입 execute(3526, zone-style서 skip=dead). enqueue 가 *상류*라 그 하류 게이트가 zone 에 미적용. zone fire(execute_signal, bot.py:1103)는 kill/duplicate/fee_edge/SEQ/risk + thesis veto(D2 RR/D3 regime worst-pocket/D6 approach)만 적용. → 진입 품질게이트(저품질 *차단*)가 zone 진입에 빠짐.',
  '',
  '[대표님 지시(2026-06-15)] ① **S-R 게이트 필수** 배선(주요 HTF 지지/저항 역방향 차단 = unit트랩 thesis). ② **micro_gate/adx_gate** 배선하되 **과차단 안 되게 조절**해서 여부 결정. ③ alt_gate=나머지(과차단 주의 판단). ④ ⭐ **전문 에이전트끼리 상의 — 게이트들을 *합칠지*(통합 품질게이트) 아니면 *아예 새 알고리즘으로 업그레이드*할지 아이디어 내서 결정.**',
  '⚠️ 핵심 제약: 봇은 이미 **저빈도**(끝물 FOMO 진입 근본, memory project_low_freq_root_cause). 게이트를 legacy 그대로 포팅하면 zone 진입까지 *과차단*해 빈도 더 죽임. 품질 *차단* ↔ 빈도 *보존* 균형이 설계 핵심.',
  '',
  '[현재 게이트 실코드 — 직접 읽어라]',
  '- S-R: engine/execution/support_resistance_gate.py (evaluate_sr_entry_gate/sr_entry_gate_mode, .env CRYPTO_SR_ENTRY_GATE_MODE=enforce). key_levels(analyze_key_levels) strength>=4(PDH/PDL/PWH/PWL HTF major) 사용 — 숏-into-주요지지/롱-into-주요저항 차단. capitulation 예외 있음.',
  '- micro: engine/signal/tiered_micro_scorer.py (check_micro_hard_block) — tier 기반 micro 하드블록.',
  '- adx: scan-loop 의 adx_gate(bot.py:3026 인근, 모듈/인라인 확인). 추세강도(ADX) 미달 차단.',
  '- alt: engine/signal/alt_gate.py (evaluate_alt_gate) — alt 심볼 BTC 기준 진입조건.',
  '- 적용지점: scan-loop bot.py ~2956(alt)/3002(micro)/3026(adx) — 전부 enqueue(2890) *이후* `continue` 로 즉시진입만 차단(zone enqueue 엔 무영향). WS observe: _log_ws_aux_gate_observe(bot.py:746).',
  '',
  '[zone 경로 실코드]',
  '- enqueue: engine/signal/engine_profile.py:1085 maybe_enqueue_scenario(chosen_side, chosen_engine, trade_style, carry) — build_entry_decision 내부. build_zone_scenario → ZoneScenario(enter1/sl/tp) → enqueue.',
  '- fire: engine/execution/scenario_queue.py evaluate_scenario_pass → bot.py _fire_fn(rec, leg, mark): build_scenario_signal → R0 snapshot guard → refresh_fire_coords(B3a) → thesis veto(build_thesis) → executor.execute_signal(full-gate).',
  '- ⚠️ zone 은 이미 S/R *좌표*(sr_levels 지지/저항 zone)를 진입좌표로 씀(B1~B4). 그래서 S-R *게이트*(HTF major 역방향 차단)가 zone 에 *추가로* 필요한가/중복인가 평가 필요 — 게이트(HTF key_levels)와 좌표(sr_levels per-TF)는 다른 소스.',
  '',
  '[제약] env 방식토글 금지(개별 게이트 on/off 는 허용). codex_required(진입 차단=진입결정 영향). 과차단=빈도death 위험 → observe-먼저 가능(zone 진입 영향 계측 후 enforce). 봇 재시작 전 미발효. 0-A 임계 데이터-도출. 실거래 차단 불변.',
  '',
  '[열린 설계 결정 — 각 렌즈가 답할 것]',
  'Q1. 배선 지점: (a) enqueue-time(maybe_enqueue_scenario 전 — bad signal 큐 진입 차단) (b) fire-time(_fire_fn thesis veto 와 함께 or execute_signal full-gate) (c) both. enqueue-time 차단 vs fire-time 차단의 의미차(enqueue 차단=zone 기다림 자체 안 함 / fire 차단=기다렸다 발사 직전 막음).',
  'Q2. S-R 게이트: zone 이 이미 sr_levels S/R 좌표로 진입 → HTF-major S-R *게이트*가 추가 가치(중복? 보완?)인가. 그대로 포팅 vs sr_levels 와 통합.',
  'Q3. micro/adx: 포팅 vs 조절 vs 배선안함. zone 진입(가격이 zone 도달=이미 selective)에 micro/adx 가 과차단인가. 추세강도(adx) 게이트가 reversal/지지반등 zone 진입을 부당차단하나(역추세 진입 보존 thesis).',
  'Q4. ⭐ MERGE vs NEW(대표님 핵심): 4게이트(S-R/micro/adx/alt)를 *통합 품질게이트* 하나로 합칠지, 아니면 *새 알고리즘*(예: 통합 entry-quality score + 단일 임계, 또는 zone-aware 게이트)으로 업그레이드할지. 근거와 함께. 과차단 방지 메커니즘(soft-score vs hard-block).',
  'Q5. 과차단/빈도보존: observe-먼저(zone 진입에 게이트 would-block 계측) 후 enforce 가 안전한가. 빈도 보존 장치(soft prior·size-down vs hard-block, capitulation 류 예외).',
  'Q6. alt_gate: zone 에 배선할지(대표님 "나머지 과차단 주의"). 포함/제외 근거.',
].join('\n')

const DESIGN_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['lens', 'decisions', 'wiring_spec', 'overblock_mitigation', 'risks', 'recommendation'],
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
    wiring_spec: { type: 'string', description: '게이트를 zone 에 배선하는 정확 절차(지점·merge vs new·observe/enforce)' },
    overblock_mitigation: { type: 'string', description: '과차단/빈도death 방지 메커니즘' },
    risks: { type: 'array', items: { type: 'string' } },
    recommendation: { type: 'string' },
  },
}

const LENSES = [
  { key: 'quant', label: '퀀트', p: '퀀트 전문가. Q3 micro/adx 임계가 zone 진입에 과차단인지(빈도 영향 정량)·Q4 merge(통합 score 수식) vs new·Q5 soft-score vs hard-block 의 빈도 trade-off. 임계는 데이터-도출(0-A).' },
  { key: 'market-structure', label: '시장구조', p: '시장미시구조 전문가. Q2 S-R 게이트가 zone S/R 좌표와 중복/보완인지(HTF major vs per-TF sr_levels)·Q3 adx 추세강도 게이트가 지지반등/reversal zone 진입을 부당차단하나(역추세 보존 thesis)·Q6 alt 의 시장의미. 시장행동 근거.' },
  { key: 'code-arch', label: '코드아키텍처', p: '코드아키텍처 전문가. Q1 배선지점(enqueue-time vs fire-time vs execute_signal full-gate)·Q4 통합게이트 모듈 설계 vs 개별 포팅·blast radius·thesis_builder/scenario_fire 와의 정합·observe-first 인프라. minimal-diff vs 새 모듈.' },
  { key: 'safety', label: '안전', agentType: 'safety-reviewer', p: '매매안전 검수자. 게이트 bypass·fail-open(게이트 버그가 전 진입 정지 금지)·과차단=빈도death(저빈도 봇에 치명)·실거래 영향·enforce 전 observe 게이트. 각 결정 안전 함의 + 과차단 fail-safe 방향.' },
]

phase('Design')
const designs = (await parallel(LENSES.map(function (L) {
  return function () {
    return agent(
      BRIEF + '\n\n[너의 렌즈] ' + L.p + '\n\n실코드(engine/execution/support_resistance_gate.py, engine/signal/tiered_micro_scorer.py, engine/signal/alt_gate.py, bot.py scan-loop ~2880-3030, engine/signal/engine_profile.py:1085 maybe_enqueue, engine/execution/scenario_fire.py, engine/signal/thesis_builder.py)를 직접 읽고 답하라. 반환=DESIGN_SCHEMA.',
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
    conflicts: { type: 'array', items: { type: 'object', additionalProperties: false, required: ['decision', 'issue', 'resolution'], properties: { decision: { type: 'string' }, issue: { type: 'string' }, resolution: { type: 'string' } } } },
    gaps: { type: 'array', items: { type: 'string' } },
  },
}
const summary = designs.map(function (d) {
  const dec = d.decisions.map(function (x) { return x.id + '=' + x.choice }).join(' | ')
  return '### ' + d._lens + '\n결정: ' + dec + '\n배선: ' + d.wiring_spec + '\n과차단완화: ' + d.overblock_mitigation
}).join('\n\n')
const critiques = (await parallel(designs.map(function (d) {
  return function () {
    return agent(
      BRIEF + '\n\n[4렌즈 설계]\n' + summary + "\n\n'" + d._lens + "' 설계를 적대 비평(타 렌즈 관점). 충돌(결정 상충+해소)·빠진 것. 특히 Q1 배선지점·Q4 merge vs new·Q5 과차단의 렌즈간 불일치. 반환=CRIT_SCHEMA(target_lens=" + d._lens + ').',
      { label: 'crit:' + d._lens, phase: 'Critique', schema: CRIT_SCHEMA }
    )
  }
}))).filter(Boolean)

phase('Synthesize')
const SYNTH_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['final_decisions', 'approach', 'wiring_point', 'gates_included', 'overblock_mitigation', 'wiring_spec', 'risks_residual', 'test_plan', 'verdict'],
  properties: {
    final_decisions: { type: 'array', items: { type: 'object', additionalProperties: false, required: ['id', 'decision', 'why'], properties: { id: { type: 'string' }, decision: { type: 'string' }, why: { type: 'string' } } } },
    approach: { type: 'string', enum: ['merge_unified', 'new_algorithm', 'port_individual', 'hybrid'], description: 'merge vs new vs port' },
    wiring_point: { type: 'string', enum: ['enqueue_time', 'fire_time', 'both'] },
    gates_included: { type: 'array', items: { type: 'string' }, description: 'zone 에 배선할 게이트(S-R/micro/adx/alt 중)' },
    overblock_mitigation: { type: 'string' },
    wiring_spec: { type: 'string', description: '정확 구현 절차' },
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
  BRIEF + '\n\n[4렌즈]\n' + summary + '\n\n[교차비평]\n' + critSummary + '\n\n단일 B5C 구현 스펙으로 종합. 충돌은 안전·빈도보존·진입품질 우선 해소. approach(merge/new/port)+배선지점+포함게이트+과차단완화+정확절차+잔여위험+테스트+verdict. 과차단 위험 크면 observe-first 권고. 반환=SYNTH_SCHEMA.',
  { label: 'synthesis', phase: 'Synthesize', schema: SYNTH_SCHEMA }
)

return { designs: designs, critiques: critiques, synthesis: synthesis }
