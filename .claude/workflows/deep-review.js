export const meta = {
  name: 'deep-review',
  description: 'CRYPTO_PROJECT 적대적 다관점 자체 검수 하니스: 다양한 실패모델 페르소나 → 각 finding 독립 반증 → completeness critic. 현행 검수 스택의 상시 1차 검증(review_stack.md §1). STOCKBOT_V3 deep-review.js 차용·CRYPTO 적응(렌즈·S0~S3 등급·learning_loop).',
  phases: [
    { title: 'Attack', detail: '다양한 실패모드 렌즈가 각자 구체 repro 로 코드를 BREAK 시도' },
    { title: 'Refute', detail: '독립 skeptic 이 각 finding 을 반증 시도(오탐 제거)' },
    { title: 'Completeness', detail: '미검토 차원·미검증 주장·미독 파일·최고 잔여위험 표면화' },
  ],
}

// ── args ───────────────────────────────────────────────────────────────────
//   files:        string[]  검수 대상 절대경로 (REQUIRED)
//   context:      string    한 문단: 변경이 무엇을 하는가 + 지켜야 할 계약/불변식 (결론·자기평가 제외)
//   design_refs:  string[]  설계/아키텍처 SSOT 절대경로(+선택 §ref)
//   focus:        "order-path" | "learning-loop" | "signal-side" | "general"  (렌즈셋 선택, default "general")
// 저자의 self-assessment 는 의도적으로 전달하지 않는다 — reviewer 는 cold·적대적으로 읽는다(anchoring 차단).
// args 는 파싱된 객체 또는 (하니스 footgun) JSON 문자열로 올 수 있다 — 둘 다 정규화.
let A = args
if (typeof A === 'string') {
  try { A = JSON.parse(A) } catch { A = {} }
}
A = A || {}
const files = A.files || []
const context = A.context || '(no context provided)'
const designRefs = A.design_refs || []
const focus = A.focus || 'general'

if (!files.length) {
  log('deep-review: args.files 가 비어 있음 — 검수할 파일 없음')
  return { error: 'args.files is empty', confirmed: [], gaps: 'n/a' }
}

const FILES_BLOCK = files.map((f) => `  - ${f}`).join('\n')
const DESIGN_BLOCK = designRefs.length
  ? `읽고 코드를 대조할 설계/아키텍처 SSOT:\n${designRefs.map((d) => `  - ${d}`).join('\n')}`
  : '설계 SSOT 미제공 — docstring/주석에서 의도된 계약을 추론하고 그것을 의심하라.'

// CRYPTO severity = review_stack.md §3 (S0~S3). 하니스 enum 을 이 등급에 직접 정렬.
//   S0: real_money_leak(mainnet 실주문 누수, 정책1) / policy_break(kill_switch·심볼제한 우회, 정책2·3) / lookahead(학습·백테 오염)
//   S1: risk_miscalculation(사이징·레버리지·heat 오산) / stoploss_bug(SL 부호·방향·미발화)
//   S2: logic_bug / edge_case
//   S3: style / refactor
const FINDINGS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    lens: { type: 'string' },
    could_not_break: { type: 'string', description: '진짜로 깨려고 시도했으나 깨지 못한 것 + 이유(theater 아닌 실제 engagement 강제).' },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        properties: {
          id: { type: 'string', description: '짧은 안정 slug, 예 "sl-retreat-on-promote"' },
          severity: { type: 'string', enum: ['S0', 'S1', 'S2', 'S3'] },
          title: { type: 'string' },
          file_line: { type: 'string' },
          claim: { type: 'string' },
          concrete_repro: { type: 'string', description: '정확한 트리거: 입력/상태/호출시퀀스 또는 failing-test 스케치. 못 내면 "UNPROVEN" 라벨 + severity 를 S3 으로 상한.' },
          why_it_matters: { type: 'string' },
        },
        required: ['id', 'severity', 'title', 'file_line', 'claim', 'concrete_repro', 'why_it_matters'],
      },
    },
  },
  required: ['lens', 'findings', 'could_not_break'],
}

const VERDICT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    id: { type: 'string' },
    is_real: { type: 'boolean' },
    repro_valid: { type: 'boolean', description: 'concrete_repro 가 주장된 결함을 실제로 트리거하는지 독립 확인했나?' },
    adjusted_severity: { type: 'string', enum: ['S0', 'S1', 'S2', 'S3', 'NOT_A_BUG'] },
    reason: { type: 'string', description: '진짜인 이유 또는 반증 이유 — 확인한 file:line 인용.' },
  },
  required: ['id', 'is_real', 'repro_valid', 'adjusted_severity', 'reason'],
}

const COMPLETENESS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    unexamined_dimensions: { type: 'array', items: { type: 'string' } },
    unverified_claims: { type: 'array', items: { type: 'string' } },
    unread_or_under_read: { type: 'array', items: { type: 'string' } },
    highest_residual_risk: { type: 'string' },
  },
  required: ['unexamined_dimensions', 'unverified_claims', 'unread_or_under_read', 'highest_residual_risk'],
}

// ── 렌즈 라이브러리 (각 = 별개 실패모델, 중복 "검수해줘" 아님) — CRYPTO 적응 ──
const LENSES = {
  mainnet_leak_bypass: `MAINNET-LEAK / POLICY-BREAK RED TEAM (S0). 이 코드가 (1) mainnet 실주문/실계좌 발주 경로를
누수시키나(정책1 — fapi/api.binance.com 의 /order·/account·서명 경로; 공개 GET 마켓데이터는 허용=오탐 금지),
(2) kill_switch.should_block_entry/exit 를 우회하나, (3) 승인 심볼 제한을 우회하나(정책2·3)? 각각 정확한 트리거 시퀀스.
공개 klines/funding/OI/LSR GET 은 정책상 허용 — mainnet 누수로 flag 하지 마라(CLAUDE.md §2 경계).`,
  risk_stoploss: `RISK / STOP-LOSS 감사 (S1). SL 이 보호 반대방향으로 넓혀지나(no-retreat 위반)? 포지션이 보호 SL
없이 보유되는 창이 있나? SL 부호/방향이 long/short 에 맞나? 사이징(combined_mult·kelly·heat·leverage)이 오산되나?
reduce-only 청산이 막혀 갇히나? daily-loss/연속손실/freq-kill 게이트가 재시작·stale-context 로 우회되나? 정확한 상태·시퀀스.`,
  concurrency: `CONCURRENCY / RESTART / PARTIAL-FILL skeptic (S1~S2). TOCTOU, 작업중-재시작, 부분체결, 중복발주,
out-of-order ack, reconcile race, 공유 SQLite 스토어/상태(auto_trade/storage: effect_store runtime.sqlite3·learning.sqlite3·
kill entry-authority row·scenario_store·process_lock) lost-update. 정확한 인터리빙을 제시. (예: TP1 부분익절 shadow reduce →
effect store commit 전 crash → 재시작 reconcile 시 double-partial.)`,
  lookahead_learning: `LOOKAHEAD / LEARNING-OXIDATION 감사 (S0 lookahead + learning §6). 시그널/지표/score/transition 이
미래 데이터(forming bar, 미래 캔들, same-bar 종가)를 참조하나? 학습 입력(auto_trade/research/learn: ledger·attribution·
calibration·point_in_time·acceptance·effective_n·trials + manage/conviction + infra/decision_journal)이 net-R SSOT 를
위반하나 — gross 혼입, fee 누락, fill_artifact/entry_stale/external_close 미격리, 이중카운트(partial+final),
grace-window/PIT lookahead? (V3 는 paper-shadow 단일 venue — binance_virtual 은퇴로 venue 혼합 자체는 제거됨.)
잘못된 라벨로 학습해 전 엔진 오염되는 경로? 정확한 데이터 시퀀스.`,
  observe_inert: `OBSERVE-INERT 감사. "observe-only/관측 전용/행동 불변" 주장을 증명 또는 반증: 이 코드가 게이트
결정·사이징·SL/TP·주문발주에 ZERO 영향인가? 관측 레이어에서 ranking/emission/entry 로의 write-back edge 가 있나?
공유 mutable 상태를 mutate 하나(aliasing)? "라벨"이 조용히 신호로 쓰이나? observe→enforce 경계가 정말 flag 로만 갈리나?`,
  contract_lie: `CONTRACT-LIE 감사. 모든 docstring·주석·타입힌트·이름(env 키 포함): 코드가 CLAIM 한 대로 실제로 하나?
거짓을 찾아라 — X 라 명명/문서화됐지만 edge 에서 Y 하는 함수, "idempotent/fail-soft/atomic/no-retreat/default ON"
주장이 깨지는 곳, 이름이 약속한 것보다 적게 검증하는 테스트(거짓 안심), .env 키가 소비자 없이 운영자를 오신시키는 것.`,
  coverage_critic: `COVERAGE CRITIC. 무엇이 테스트 안 됐나? 어떤 테스트가 잘못된 이유로 통과하거나 거짓 안심을 주나
(너무 적게 assert, 위험 경로를 못 거치는 fixture, 빠진 no-op 가드)? 빠진 테스트를 구체 명시.`,
  boundary: `BOUNDARY / ARCHITECTURE 감사. 프로세스/모듈 경계, import 방향(단방향?), 실패의 blast radius, 새 결합,
config/env footgun 과 misconfig 가 SAFE 로 실패하나 trade 로 실패하나(fail-closed 방향). SSOT 침식·중복 엔진.`,
  banned_indicators: `BANNED-INDICATOR 감사 (signal-side). 이 변경이 기각 근거가 확보된 금지 지표를 전략·앵커·게이트로
도입하나 — ①피보나치 되돌림/확장 SL/TP·진입 앵커 ②킬존(세션 시간대) 하드게이트 ③볼린저 스퀴즈 방향추종
④요일 방향규칙 ⑤ICT Inducement/OTE(0.705). 근거 SSOT = 01_flow_V3/03_strategy/WEAPON_FORMAT.md §7-b +
ADVANCED_INDICATORS_RESEARCH.md §0. 발견 시 S2 이상으로 flag 하고 기각 근거를 인용. 스윙/피벗 confirmed_at 부재·
미마감 봉 값 판단 입력도 여기서 잡는다(룩어헤드 S0). (라운드넘버·VPVR 좌표, 시간대 관측 피처는 허용 — 오탐 금지.)`,
}

const LENS_SETS = {
  // order-path = auto_trade/execution + auto_trade/risk + app/{entry,exit}_execution (order_execution·risk_engine·position_sizing·broker_adapter)
  'order-path': ['mainnet_leak_bypass', 'risk_stoploss', 'concurrency', 'contract_lie', 'coverage_critic', 'boundary'],
  // learning-loop = review_stack §5 최고위험 (auto_trade/research/learn/**·position/conviction·storage/decision_journal·경험체인)
  'learning-loop': ['lookahead_learning', 'observe_inert', 'contract_lie', 'concurrency', 'coverage_critic', 'boundary'],
  // signal-side = auto_trade/strategies(<family>/<weapon>)·setup·market_data (lookahead·수식·과적합·금지 지표 재발명)
  'signal-side': ['lookahead_learning', 'observe_inert', 'contract_lie', 'coverage_critic', 'boundary', 'banned_indicators'],
  general: ['contract_lie', 'concurrency', 'lookahead_learning', 'coverage_critic', 'boundary'],
}
const selected = LENS_SETS[focus] || LENS_SETS.general

// ── sub-agent model: EXPLICIT, never inherited (aibrain PRINCIPLES §7-0, 2026-07-26 개정) ──
// `model` 생략 = 세션 모델 상속. 최상위(fable) 세션에서 렌즈 전량 + refuter + critic 이 fable 로 돌아
// 토큰이 폭증했다(실측 사고). 최상위는 lead 전용 지휘관(프레이밍·통합·최종판단·최종검수 1회)이고,
// 서브에이전트 검수는 opus 로 돈다. fable 요청은 구조적으로 거부한다.
const _reqSubModel = (typeof A === 'object' && A && A.sub_model) || 'opus'
const SUB_MODEL = _reqSubModel === 'fable' ? 'opus' : _reqSubModel
if (_reqSubModel === 'fable') log('deep-review: sub_model=fable 금지(lead 전용 티어) → opus 강제')

const COMMON = `너는 적대적 reviewer 다. 코드를 칭찬이 아니라 BREAK 하는 게 임무다. 모든 파일을 전문 읽고 ACTUAL
코드에서 추론하라; 모든 주장에 file:line 인용. 저자가 이미 버그를 합리화해 치웠다고 가정하라 — 저자의 self-assessment 는
의도적으로 주지 않았으니 어떤 "이건 안전함" 주석도 액면 신뢰하지 마라.

이 프로젝트는 실거래 완전 차단(paper 섀도우 @ mainnet 공개데이터 단일 — binance_virtual/testnet 은퇴)이다. 따라서 S0 "real_money_leak"=mainnet 실주문
*누수 경로* 발견(코드가 실거래로 갈 수 있는가)이지 현재 실거래가 아니다. 공개 GET 마켓데이터(klines/funding/OI/LSR)는
정책상 허용 — mainnet 누수로 flag 금지(CLAUDE.md §2).

검수 대상 파일:
${FILES_BLOCK}

변경 의도 + 지켜야 할 계약:
${context}

${DESIGN_BLOCK}

규칙 (불가침):
  - 모든 finding 은 CONCRETE repro 필수: 트리거하는 정확한 입력/상태/호출시퀀스 또는 failing-test 스케치. 못 내면
    "UNPROVEN" 라벨 + severity 를 S3 으로 상한. vibes 레벨 finding 금지.
  - severity 는 실제 영향 반영(§4: S0=mainnet누수/정책위반/lookahead, S1=리스크오산/stoploss, S2=logic/edge, S3=style).
    확신 없으면 DOWNGRADE 기본. nit 을 S1 으로 부풀리지 마라.
  - could_not_break 에 진짜로 깨려다 못 깬 것 + 이유를 반드시 보고(필수).
  - 모든 주장을 실제로 읽은 라인에 grounding. STRICT 구조화 출력 반환.`

// BLIND 렌즈(claude-code-review-council 패턴): reviewer 1개는 intent 브리핑 없이 raw 코드만 받는다 — context·design
// ref·"defer/out-of-scope" 노트 없음. intent 노트는 reviewer 를 정작 그 경로에서 멀어지게(by design/out of scope)
// anchoring 시켜 하드닝 갭을 숨긴다. blind reviewer 는 diff 를 cold 로 읽고 최악의 진짜 결함을 사냥한다.
const BLIND_COMMON = `너는 코드를 COLD 로 읽는 적대적 reviewer 다. intent·설계노트·"out of scope" 목록을 의도적으로
주지 않았다 — 그런 노트가 버그 숨은 경로에서 reviewer 를 멀어지게 anchoring 하기 때문이다. 모든 파일을 전문 읽고
코드만으로 무엇을 하는지 추론한 뒤 단 하나의 최악 진짜 결함을 사냥하라: 미처리 입력/edge/상태, mainnet 누수/무보호
포지션 경로, 조용한 데이터 손실, lookahead 누설, 깨진 불변식. 모든 주장에 file:line 인용. (실거래 차단 프로젝트 — 공개
GET 마켓데이터는 허용, mainnet 누수=실주문 경로 누수.)

검수 대상 파일:
${FILES_BLOCK}

규칙 (불가침):
  - 모든 finding 은 CONCRETE repro 필수(정확한 입력/상태/시퀀스 또는 failing-test 스케치); repro 없으면 "UNPROVEN"
    + severity S3 상한. severity 는 실제 영향(S0~S3), 확신 없으면 DOWNGRADE.
  - could_not_break 에 시도했으나 못 깬 것 보고. 모든 주장을 읽은 라인에 grounding. STRICT 구조화 출력 반환.`

// ── Phase 1: Attack (다양 렌즈 + BLIND 렌즈 1개, 병렬) ────────────────────────
phase('Attack')
const attackThunks = selected.map((key) => () =>
  agent(`${COMMON}\n\nYOUR LENS:\n${LENSES[key]}`, { label: `attack:${key}`, phase: 'Attack', schema: FINDINGS_SCHEMA, model: SUB_MODEL })
)
attackThunks.push(() =>
  agent(`${BLIND_COMMON}\n\nYOUR LENS: BLIND HARDENING HUNTER — intent 없이 최악의 진짜 결함을 찾아라.`,
    { label: 'attack:blind', phase: 'Attack', schema: FINDINGS_SCHEMA, model: SUB_MODEL })
)
const lensReports = (await parallel(attackThunks)).filter(Boolean)

const allFindings = []
const couldNotBreak = []
for (const r of lensReports) {
  couldNotBreak.push({ lens: r.lens, note: r.could_not_break })
  for (const f of r.findings || []) allFindings.push({ ...f, lens: r.lens })
}
log(`Attack: ${selected.length}+1(blind) 렌즈 → raw finding ${allFindings.length}개`)

// ── Phase 2: Refute (finding 당 독립 skeptic, 병렬) ──────────────────────────
phase('Refute')
const verdicts = allFindings.length
  ? (await parallel(
      allFindings.map((f) => () =>
        agent(
          `너는 보고된 결함을 REFUTE(반증) 하려는 SKEPTIC 이다. 실제 코드(file:line 인용)와 repro 를 읽고 독립적으로
그것이 성립하는지 테스트하라. repro 가 모호하거나, 트리거가 실제로 발생 불가(상류 가드·실운영 도달불가)하거나,
severity 가 부풀려졌으면 REFUTED 기본. 진짜면 정직하게 인정.

파일: ${files.join(', ')}

보고된 finding [${f.id}] (lens: ${f.lens}, 주장 ${f.severity}):
  title: ${f.title}
  where: ${f.file_line}
  claim: ${f.claim}
  concrete_repro: ${f.concrete_repro}
  why: ${f.why_it_matters}`,
          { label: `refute:${f.id}`, phase: 'Refute', schema: VERDICT_SCHEMA, model: SUB_MODEL }
        ).then((v) => ({ finding: f, verdict: v }))
      )
    )).filter(Boolean)
  : []

const confirmed = verdicts
  .filter((v) => v.verdict && v.verdict.is_real && v.verdict.adjusted_severity !== 'NOT_A_BUG')
  .map((v) => ({ ...v.finding, severity: v.verdict.adjusted_severity, repro_valid: v.verdict.repro_valid, refuter_reason: v.verdict.reason }))
const refuted = verdicts
  .filter((v) => v.verdict && (!v.verdict.is_real || v.verdict.adjusted_severity === 'NOT_A_BUG'))
  .map((v) => ({ id: v.finding.id, title: v.finding.title, why_refuted: v.verdict.reason }))
log(`Refute: ${allFindings.length}개 중 confirmed ${confirmed.length} / refuted ${refuted.length}`)

// ── Phase 3: Completeness critic (단일, confirmed 전부 필요) ─────────────────
phase('Completeness')
const confirmedBrief = confirmed.length
  ? confirmed.map((f) => `  - [${f.severity}] ${f.title} (${f.file_line})`).join('\n')
  : '  (confirmed 없음)'
const completeness = await agent(
  `${COMMON}\n\nYOUR LENS: COMPLETENESS CRITIC. Attack 단계가 돌린 렌즈: ${selected.join(', ')}. confirmed:
${confirmedBrief}

리뷰가 다루지 않은 것을 명시하라: 검토 안 한 차원, assert 했지만 검증 안 한 주장, 얕게/안 읽은 파일·함수, 그리고
미래 실패가 가장 나올 법한 단 하나의 최고 잔여위험.`,
  { label: 'completeness', phase: 'Completeness', schema: COMPLETENESS_SCHEMA, model: SUB_MODEL }
)

// confirmed 를 severity 순 정렬해 caller 에 반환.
const order = { S0: 0, S1: 1, S2: 2, S3: 3 }
confirmed.sort((a, b) => (order[a.severity] ?? 9) - (order[b.severity] ?? 9))

return {
  focus,
  lenses_run: selected,
  confirmed,
  refuted,
  could_not_break: couldNotBreak,
  completeness,
  note: 'confirmed finding 은 전부 메인이 실코드 grep/Read 로 ground-truth 후에만 채택(맹신 금지, 0-A/0-D). '
    + 'Claude 자체검수 = 맥락-독립이지 모델-독립 아님(같은 계열 맹점 공유). review_priority(order-path/risk/'
    + 'learning_loop, review_stack.md §2·§5)의 최고위험 confirmed S0/S1 은 /indie-review(모델-독립) 교차 권장; '
    + '불가 시 verdict 에 "deep-review-verified, no cross-model" 명시 + 채택 S0 잔존 시 "완료" 금지.',
}
