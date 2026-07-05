# CRYPTO_PROJECT — Phase Status Board (Skeleton-First)

> **목표(북극성): "이론적으로 최고의 정보로 만든, 세계 최고 수익률의 코인 선물 자동매매 시스템."**
> 안전은 *목표가 아니라 제약*이다. 실거래 계좌 잔액 0 + testnet/paper 전용 = 실거래 불가능한 테스트 단계.
> 따라서 "안전을 위해 관찰모드로 먼저 측정한 뒤 적용한다" 식 도리는 폐기됐다. 코드 가드(mainnet 실주문
> 차단·kill_switch·심볼 제한·주문 단일경로)만 불변이고, 그 외 작업을 지연시키는 관찰우선·cohort·게이트
> 문구는 이 보드에 없다.
> Role: active Phase 권위 SSOT. Last rewrite: 2026-06-20 (skeleton-first 재정렬 — `/goal`).
> **Spine 승계: 2026-07-05** — 컴포넌트 축을 flow/ **10컴포넌트로 단일화**(전면 감사 P0-3, 이원 넘버링 폐기). 횡단 로드맵(P0~P6)·감사 findings SSOT = `flow/SYSTEM_FLOW_MAP.md` Part B~D.
> 구 보드(Phase 0~7 / Roadmap v4 R0~R7 / Activation Board / Backlog-by-Phase)는 **git 이력 + `REGISTRY.md`(동결)
> + `phase/DONE.md`** 에 보존. 그 옛 phase 번호·observe/enforce 게이트는 active 실행 순서가 아니다.

---

## 작업 방식 (대표님 /goal 2026-06-20 — 모든 세션 불변)

**2단계 — 이론적 완성이 먼저, 실데이터는 그 후.** ⚠️ 뼈대만 잡는다고 데이터가 좋아지지 않는다(대표님 2026-06-21):
뼈대 봉합 ≠ 시스템 완성. 살붙이기로 이론적으로 끝까지 완성한 *다음*에야 데이터.

- **Stage 1 — 이론적 완성(뼈대 + 살붙이기).** ① 5컴포넌트(①시장분석 ②차트패턴/방향 ③지지저항 ④진입발주
  ⑤포지션관리)를 주문 단일경로 `Observe→Scenario→Thesis→RiskGate→Execution→Manage→Learn` 로 설계+구현,
  끊긴 배선 잇기(뼈대). ② 그 위에 **살붙이기** — 구현 엔진을 점검·보완·보수하고 필요 기능을 추가해 "이론"적으로
  완성한다. **관찰모드 없이** 실경로에 갈아끼움. **데이터 없이 이론·연구·설계로 완성**(성능 데이터로 미완성 방향 틀지 않음).
- **Stage 2 — 실데이터 세부 튜닝(이론 완성 *후에만*).** 봇 데이터로 세부 수치(임계)만 사후 조정 — 차단신호 분석해
  "임계를 이만큼 낮추면/올리면 좋겠다"를 사후 결정.
- **봇 가동 = "연결/작동 간단 체크" 용 단발만 → 체크 후 즉시 종료.** 장기 데이터 수집 ON 은 Stage 2. 실거래 차단 불변.

**각 슬라이스 절차:** `자료조사 → 구현계획 → 구현(갈아엎기) → 검수 → 보완 → 검수`.
1. **자료조사** — 가능한 모든 방법 *최대* 동원. **설치된 검색 CLI 스택 적극 활용**: Exa
   `mcporter call 'exa.web_search_exa(...)'` → 전문 fetch(Exa/Jina) → blocked면 insane-search → 다출처 종합은
   deep-research 스킬; 트위터/유튜브/GitHub/RSS = agent-reach(**read-only**); 상세·호출법 = AGENTS §Work Method
   + §Skill Capability Map. 검색결과 = 가설 → 실코드/공식문서 대조(0-A). 결과는 `flow/<layer>/<pkg>.md`
   `## 자료조사·아이디어` 에 날짜 누적(새 파일 남발 금지). 생성적 아이디어 렌즈 매 슬라이스 기본.
2. **구현계획** — 같은 `flow/<layer>/<pkg>.md` 에 설계(공식·수치근거·실코드 매핑·계약).
3. **구현** — 실코드에 바로 갈아끼움(0-A 추정 금지: 수정 전 함수전문·반환·import·호출부 read).
4. **검수** — 버그 사냥 + **개선 아이디어 발굴**을 꼼꼼·다관점으로. *완료 차단 게이트가 아니라* 더 좋게
   만드는 입력이다. review_priority 변경 = `/deep-review`(focus: order-path/learning-loop/signal-side/
   general) + `/indie-review`(로컬 deepseek-r1, 모델-독립) **둘 다**(가산) + 역할 에이전트 ≥2 적대렌즈
   (REFUTE). (상세 = AGENTS §Work Method / `.claude/rules/review_stack.md`.) **S0(실거래 누수 /
   kill_switch·심볼제한 우회 / lookahead)만 발견 즉시 차단**, 나머지는 5번에서 흡수해 더 강하게 만든다.
5. **보완** — 검수 발견을 반영해 재구현.
6. **검수** — 보완분 재확인.

**성능검증(AUC / IC / PF / net-R 비교)은 전 컴포넌트 완성 + 봇 ON 후 "제일 마지막".** 미완성 설계의
성능 데이터로 설계 방향을 틀지 말 것(validator 는 만들어 두되 최종검증용 보관).

---

## 시스템 목표 (LLM-assisted 동적 포지션 매니저)

정적 신호봇이 아니라, LLM 보조 동적 선물 포지션 매니저가 목표다.
- **진입 전**: 심볼 tier·레짐·멀티TF 차트상태·유동성·스프레드/슬리피지·OI·펀딩·오더북·청산위험·신호품질로
  적격성과 초기 TP/SL 결정.
- **진입 후**: 라이브 시장맥락으로 보유 포지션을 계속 재평가. LLM 이 구체 TP/SL 과 관리액션
  (`TIGHTEN_SL`·`TRAIL_LOOSE`·`TRAIL_TIGHT`·`EXTEND_HORIZON`·`DOWNGRADE_HORIZON`·`PARTIAL_EXIT`·
  `FULL_EXIT`·`ADD_PARTIAL`)을 제안. 정적 규칙은 안전 헬퍼·초기 기본값·결정적 클램프·폴백이며
  LLM 목적을 대체하지 않되, 안전 제약 충돌 시 항상 LLM 출력을 덮는다.
- LLM 은 제안만; 결정적 정책·리스크게이트·거래소제약·중복가드·kill_switch 가 paper/testnet 발주 여부를 결정.

---

## 불변 제약 (코드 가드 — 이것만 안전이다)

- **mainnet 실주문 영구 차단.** mainnet 도메인(`fapi.binance.com`/`api.binance.com`)·실주문 엔드포인트
  감지 시 서명·전송 전 `RuntimeError`. testnet→mainnet 폴백·`LIVE/REAL/PROD/MAINNET` 실행 플래그 금지.
  (mainnet 공개 GET 마켓데이터(klines/funding/OI/LSR)는 허용 — 읽기 전용, 주문 경로 아님.)
- **kill_switch** `should_block_entry()/should_block_exit()` 우회 금지.
- **심볼 제한**(`config/settings.py` symbols, 기본 BTCUSDT/ETHUSDT).
- **주문 단일경로** `Observe→Scenario→Thesis→RiskGate→Execution→Manage`. 전략은 *의견 생산자*
  (`StrategyOpinion`)지 주문엔진이 아니다 — broker/executor/risk 직접 호출·Thesis 우회·병렬 주문경로 금지.

> 이 4가지 코드 가드 외에는 "안전을 위해 관찰/지연/OFF" 하지 않는다. 검증된 설계는 바로 실경로에 올린다.

---

## 컴포넌트 인덱스 = 뼈대 spine (SSOT — 2026-07-05 10컴포넌트 승계)

뼈대 추적의 단일 권위는 아래 **flow/ 10컴포넌트 표**다(구 5컴포넌트 표는 본 절에서 승계·폐기 — 매핑은 표 아래, 이력 유실 0). 컴포넌트별 상세 = `flow/<NN_component>/{structure,plan,research}.md` · 횡단 로드맵(P0~P6) = `flow/SYSTEM_FLOW_MAP.md` Part D.

| # | 컴포넌트 | 현 상태 (구현 증거 기준) | 다음 ⬜ |
|---|---|---|---|
| 01 | [observe_market](../../flow/01_observe_market/) | ✅ A→A′ 설계+구현 · regime=soft prior 도리 재확인(감사) | regime SSOT 단일화·BTC앵커·소진축(4슬라이스) |
| 02 | [observe_symbol](../../flow/02_observe_symbol/) | ✅ 수집·지표·미시구조 라이브(스윕 #2·#3 S0=0) | provenance T1~T5 · **rate governor(P5-②, 심볼확장 선결)** |
| 03 | [levels](../../flow/03_levels/) | ✅ 좌표 계산 SSOT(1-a~1-e, 커밋 7c06ac8) | style별 squeeze/min_sl 분기(07 연동) |
| 04 | [strategy](../../flow/04_strategy/) | 🔶 S1~S4 ✅(레지스트리·E/R-fire 태깅·국면조건·gate/sizing/manage 주입) | **S5 rollup by_strategy ← ACTIVE 다음** · S6 lifecycle · S7 S-fire |
| 05 | [scenario](../../flow/05_scenario/) | ✅ ZONE 오버홀 + STEP4 + score-ensemble Stage-1(구 ④ 갈아엎기 승계, S0/S1=0) | 신호엔진 7군 재배치 · 좌표정밀화(Stage-2) |
| 06 | [reactive](../../flow/06_reactive/) | 🔶 WS 경로 라이브(W1 봉합) — 문서 정식화 미완 | 정식화 4슬라이스 + 경로 확정 probe |
| 07 | [entry](../../flow/07_entry/) | 🔶 EV Stage-1+S2 ✅(RR하드컷→EV 축, 656d091·0aa8f3d) | **EV Stage-2 ← ACTIVE** · probe 5건(P2) |
| 08 | [risk](../../flow/08_risk/) | ✅ 감사 clean(스윕 #9) · Kelly scout 바닥(死나선 차단) | **F1 청산버퍼-SL-MMR 게이트(P1 — 레버리지 상향 선결)** · 재검증 루프(P3-③) |
| 09 | [manage](../../flow/09_manage/) | ✅ ⑤ A→A′ 전부 완료(enforce live 고정, 구 ⑤ 승계) | 불타기 되돌림 트리거 · dup carve-out · 승격 성적표 |
| 10 | [learn](../../flow/10_learn/) | ✅ 감사 clean(#14·#15) + WFA 게이트 구현 | 봉합 선행(roster 드리프트) · S5 rollup(04 공동) · WFA sign-off |

> **구 5컴포넌트 → 10컴포넌트 매핑(승계 기록)**: ①시장분석→01+02 분리 · ②차트패턴/방향→신호엔진=05 하위·전략 번들=04(구 표의 ②→flow/04 링크는 라벨-실체 불일치였음 — 해소) · ③지지저항→03 · ④진입발주→05(시나리오)+06(반응)+07(발주)+08(리스크) 4분할 · ⑤포지션관리→09 · 학습(구 표에 없음)→10. 구 표의 상세 이력 서술(④ score-ensemble·⑤ S0a~S5/R9 등)은 flow/05·09 plan.md 완료 이력에 이미 distill 되어 있음.
> **라벨 규율**: "Stage-1/Stage-2"는 시스템 층위(이론완성/데이터튜닝) 전용 — 컴포넌트 내부 단계는 "슬라이스 N"으로 표기한다(단 "EV Stage-1/2"는 07 문서의 고유명사로 예외 유지).

---

## Stage 1 — 이론적 완성: 뼈대 + 살붙이기 (ACTIVE)

### 1-A. 단일경로 배선 봉합 (다이어그램대로 "모아주기")

라이브 봇(`bot.py`) 메인 경로(REST scan→Scenario→Thesis→RiskGate+Execution→Manage→Learn)는 이미
producer→consumer 로 이어진다. 아래가 끊긴/엉킨/유령 배선 = Stage 1 봉합 대상.

| # | 끊긴 곳 | 현 상태 | 봉합 방향 |
|---|---|---|---|
| W1 | **WS-scalp fast-path** ([bot_app/loops.py](../../bot_app/loops.py)) | 🟢 **봉합**(2026-06-21) — dead-end `continue` → REST scan 과 동일 `build_entry_decision`(maybe_enqueue_scenario) 배선 → scalp 이 단일경로(scenario watcher fire) 합류. ws_snap mark 최신 1m close 갱신(Codex S2 보완). Codex S0/S1=0 | (선택) scalp-via-zone 발화율 = 봇 ON 후 관측 |
| W2 | **⑤ scenario→관리 dead-on-arrival** | 🟢 **봉합** — S0a carry + S1 무효화 observe(#3b) + S2 LLM 주입 wired(Codex S0=0). 시나리오가 진입→관리(observe+LLM) 로 흐름 | 남음=S3~S5 enforce(실청산, 대표님+Codex 게이트) |
| W3 | ✅ **종결(2026-06-23, 대표님 게이트): RETIRE** — entry 좌표 SSOT = zone-scenario 구조좌표. LLM entry-override 부활 안 함(B5 FOMO-치료 재유입·fire-coord S0·오귀속 회피). LLM=진입후 관리 전담. bot_app/scan.py:1338 명문화, dead 호출 무해·telemetry 잔존 | (LLM 진입조정 필요 시 = 신규 기능 설계, vestige 부활 아님) |
| W4 | **학습 폐회로 = Kelly 1개** | weapon weights·engine_params 가 no-op → 사실상 Kelly sizing 만 작동 | Stage 2(봇 ON 데이터) 의존 — Stage 1 에선 배선 경로만 확보 |
| W5 | ✅ **명료화(R6)** — `manage/monitor`=전략건강 STOP 권고모니터(preset_safety, 테스트 10·flow 문서화)=유령아닌 별개 관심사. `__init__` docstring 에 manage/manage(포지션 생애주기) 경계 명시 | (통합=봇 monitor_loop 일일호출=관측-안전 후속, 봇 ON 시) |
| W6 | 🔵 **executor 정리 완료(R7)** — `_execute_signal_locked` 668→505(gate 트리오 extract, Codex 행동보존) → **2026-07-05 실측 ≈605 재증가(drift)**. `_run_scan_once_impl`(실측 ≈1227)·`check_and_act`(실측 ≈1123) = doctrine-defer(opportunistic, 해당 함수 터치 시 동반 — 로드맵 P6-②) | 단계 경계로 분할(위생). 핵심경로 비차단 |

### 1-B. 컴포넌트 잔여 (이론 완성)

- **⑤ 포지션관리 (최우선)**: 설계(POSITION_MANAGE_REDESIGN.md)는 명료하나 코드 0줄. ⑤-S0a(Position.scenario_type)
  → 시나리오 기반 동적관리 배선 → 출구 primitive 라우팅. W2 와 동일 작업.
- **④ 진입발주**: STEP4 6-named-scenario 상태머신이 "MR retest 와 동일=불필요"인지 미종결 → 재평가해
  필요시 빌드, 불필요 확정 시 문서에 근거 명기. WS scalp fast-path(W1) 합류.
- **③ 지지저항**: zone-strength family 정교화(직교 family 추가). 가중치 IC 보정·등급 AUC 는 Stage 2(봇 ON).

### 1-C. ⭐ 전략 번들층 (대표님 2026-07-02 — 현재 ACTIVE 트랙)

> SSOT = `flow/04_strategy/structure.md` (§1 계약·§1.5 발화 3모드 E/S/R-fire·§3 로스터). 근거 =
> 냉정진단 `session_20260702_2117`(HARD_SL −49.5R = 역국면 진입 단일 실패모드, 플래그 435 중 전략성 3).
> 전략 = default ON, OFF는 정비용 일시(도리). default-OFF 잔재 청산 완료(지침 24건 + 플래그 16종 ON,
> ENV_FLAGS_HISTORY 1·2차 원장).

- ✅ S1 선언 레지스트리 (`config/strategies.py` — 전략A/B/Z/R + validate, 테스트 10종) — session_20260702_2330
- ✅ S2 E/R-fire 소속 태깅 (resolve_signal_owner→carry→ZoneScenario strategy_id/fire_mode 영속, 행동불변)
- ✅ **S3 regime_condition 소비**(2026-07-03, session_20260703_0315) — 전략A alignment=국면 **라벨** 기반
  counter 셋(quant 검수로 conf-스케일 bias 안 교체) → 역국면 dip = enqueue+fire-time 양시점 R-fire 강등
  → executor grade 강제 C(scout 0.25×, allow_entry 불변). ⭐부수 근본봉합: trend_phase 주입을 watcher-pass
  앞으로 호이스트(fire 경로 phase-blind 해소 — S2-a trend_phase_size 도 이 경로 실작동 시작). 검수 4채널
  S0/S1 잔존 0(2-lens Fable + deep-review order-path + indie-review). pytest 전건 PASS.
  ⚠️행동규모: A/B 소속 14엔진 외 전 엔진 발화 = R-fire scout — 대표님 판단으로 로스터 확장 조정 가능.
- ✅ **S4 gate/sizing/manage 주입**(2026-07-03, session_20260703_0600) — gate_overrides→threshold_resolver
  strategy 계층(env>strategy>학습>YAML) · scout_only grade 강제 일반화(spec 소비, 구 fire_mode=="R"
  하드코딩 대체) · 전략 max_concurrent 캡(style별) · kelly fraction_override(explicit env 우선) ·
  leverage C행(scalp4/day3/swing2) · EntryCond 소비(전략B scenario_types 실어휘 교정+fire-time entry_ctx
  필터) · OrderRequest/Position 태그 영속(S5 토대). ⭐**deep-review order-path 보완 5건**: inf/OverflowError
  체인 봉합 · gate_overrides 음수가드 · kelly explicit env 우선 · **demote 큐 write-back**(block-revert 후
  birth 무증거 복권 봉합=역국면 dip 차단 의도 보존) · 문서/어휘. 검수 4채널 S0/S1 잔존 0(2-lens Fable +
  deep-review could_not_break S0 전축 반증실패 + indie-review). pytest 5,892 PASS.
  ⚠️defer(비차단): style-mutation 캡탈출 · gate_overrides 13키 미소비 · manage/seq 소비 보류(§defer 계약).
- ⬜ **S5 rollup by_strategy 성적표 ← 다음 세션 시작점**(⚠️발화 태그 SSOT=journal strategy_reresolve
  (old_* 보존)+signal carry — 큐 birth 태그만 읽으면 강등분 오귀속. demote write-back 으로 현재 유효 태그는
  rec 보유하나 birth 복원은 journal. + leg2 OrderRequest 태그 관통도 이때. session_20260703_0600 §defer 준수)
- ⬜ S6 전략 정비 lifecycle 영속 ⬜ S7 S-fire K-of-N 합성(multi_tf_confluence 일반화)

---

## Stage 2 — 실데이터 세부 튜닝 (이론 완성 후)

> 봇 ON 후에만 의미 있는 작업. **Stage 1 미완 상태에서 여기로 내려가지 않는다**(미완성 설계의 데이터=쓰레기).

- 컴포넌트 임계값 사후 조정: 차단 신호 분석(왜 차단? 임계 ±?) → 데이터 기반 튜닝.
- 성능검증: 컴포넌트별 IC/AUC, 등급 단조성, net-R cohort, PF. (validator 보관분으로 최종 1회.)
- 학습 폐회로 확장(W4): weapon weights·engine_params·conviction sizing 을 실데이터로 활성.
- 동적 TP1/TP2·funding 비용 net-R 반영·maker 진입 등 정밀화.
- 구 Roadmap v4(R0~R7)의 observe→enforce 대기 항목은 전부 이 단계로 흡수됨(git/REGISTRY 참조).

---

## 깨진 참조 정리 (2026-06-20 진단)

| 항목 | 처리 |
|---|---|
| `ENTRY_CORE_REBUILD.md` — 삭제된 `confluence_zone_map.py` 지목 | ✅ `superseded/` 이동 (sr_levels.py 가 SSOT) |
| `SR_OBSERVE_REDESIGN.md §1 G1` — "ZoneStrength UNWIRED" | STALE (R-1 로 해소) → 정정 |
| `SR_ALGORITHM_REDESIGN.md §5` — "select_style_sr 제거" | 미실행(보존 결정) → 정정 |
| `MARKET_ANALYSIS_OBSERVE_REDESIGN.md §8` — `signal_normalize.py` | 부재(market_state_score.py 대체) → 정정 |

---

## Phase 갱신 규칙

- 본 보드는 구현 증거가 있을 때만 갱신한다(코드 변경파일 + 테스트 결과 + 관련 session result).
- 의도만으로 완료 표기 금지. 일부만 됐으면 부분 표기 + 잔여 명시.
- 서브에이전트는 본 보드를 직접 수정하지 않는다(lead 가 구현 증거 후 갱신).
- 컴포넌트 슬라이스 완료 = flow/ 엔진계획 DONE 반영 → 본 spine 표 상태 갱신.
