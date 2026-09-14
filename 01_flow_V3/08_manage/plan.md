---
type: implementation-plan
status: active
updated: 2026-07-26
component: 08_manage
code_target: 00_auto_trade/src/auto_trade/position/
---

# 08_manage 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/position/
  __init__.py
  models.py          21 situations, lifecycle, action, proposal, decision
  classifier.py      hard/soft concurrent fact extraction
  priority.py        one-action lattice and suppression journal
  lifecycle.py       pure replayable state reducer
  conviction.py      freshness-aware orthogonal soft evidence
  stops.py           no-retreat/CAS, BE, volatility trail candidates
  payoff.py          partial/runner/time-stop candidates
  adds.py            planned ladder/pyramid eligibility, quantity-free intent
  secondary.py       support/reversal resolver, EXIT_ONLY reverse
  llm.py             proposal validation and deterministic clamps
  intent.py          ManageDecision -> 06-compatible intent
  journal.py         append-only decision/effect attribution
  service.py         one tick orchestration, no broker imports
  ports.py           position/scenario/frame/journal protocols
```

## 2. TDD 순서

### M1 models/21 enum

- exactly 21 unique Situation values.
- action and priority enums, immutable Position/ManageFrame/Decision.
- finite/timezone/identity/version validation.

### M2 priority resolver

- exhaustive pairwise priority matrix.
- invalidation cannot be offset by conviction/LLM.
- same priority risk-reduction tie-break.
- deterministic suppressed-candidate evidence.

### M3 idempotency/lifecycle

- same position/frame/version same decision id.
- same-tick concurrent calls one effect claim.
- hysteresis for soft state; hard events immediate.
- EXIT_PENDING/UNKNOWN blocks second mutation.

### M4 stop/payoff

- long/short no-retreat and position-version CAS.
- bar-0/low-MFE tighten policy, BE, partial, runner trail.
- transaction-cost and action-friction floor.
- missing stop/protection debt path.

### M5 add

- unplanned/martingale/consumed leg reject.
- ladder event and pyramid winner proof.
- quantity-free ManageIntent, fresh 06 aggregate approval required.
- partial/unknown/protection debt blocks add.

### M6 secondary/reverse

- one resolver for same/opposite/correlated signal.
- reversal emits EXIT_ONLY.
- only terminal exit event enables fresh 03-07 opposite pipeline.
- cancel/fill race never produces unintended hedge.

### M7 LLM proposal

- strict schema/identity/frame/version/TTL/confidence.
- no P0/P1 relaxation, no stop retreat, no direct size.
- malformed/timeout parity with deterministic result.
- prompt/raw/parsed/clamp/final replay journal.

### M8 06/07 integration

- add/reduce/exit/protection intent action matrix.
- risk-reducing carve-out but identity/qty checks remain.
- 07 UNKNOWN/protection debt feedback into lifecycle.
- no raw broker/executor import architecture test.

### M9 attribution/replay

- chosen and suppressed candidates, R coordinates, costs, markouts.
- deterministic full journal replay.
- counterfactual runner/exit-regret records without parallel execution path.

### M10 property/stress

- all situation combinations and long/short symmetry.
- stale/missing/NaN frame matrix.
- concurrent position version updates.
- restart from every pending state.

## 3. 기존 파일 수정·삭제

> **역사 이관 기준(비활성):** 아래 `trade/` 경로는 V3 설계 당시 migration source다. V2 코드는
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/position/`
> 및 app/risk/effect의 명시된 소비 경계다.

1. `trade/manage/lifecycle_state.py`: pure classification을 V3 lifecycle로 이식 후 env fallback 제거.
2. `trade/manage/manage_conviction.py`: hard invalidation 제거, freshness/group calibration 추가.
3. `trade/manage/position_monitor.py`, `manage_playbook.py`: one-tick service로 교체.
4. `trade/manage/secondary_signal.py`, `reverse_exit.py`: REVERSE direct-open 제거, EXIT_ONLY로 교체.
5. chandelier/BE/partial/time-stop 모듈: candidate calculators로 축소하고 Position 직접 mutation 제거.
6. `trade/learn/ai_native/action_executor.py`: broker/risk_submit 호출 삭제; typed proposal adapter만 유지.
7. `trade/execute/event_reduce_executor.py`: 06/07 risk-reducing intent 경로로 흡수 후 삭제.
8. `config/settings.py`: 관리 방식 ON/OFF와 중복 env 제거, 숫자 calibration schema 한 곳으로 통합.

위 역사 조건은 cutover·purge로 종료됐다. 현행 잔여는 §4의 Phase 2 이월 계약과 검증만 소유한다.

## 4. 상태

- [x] legacy 관리/LLM 주문 경로 1차 감사
- [x] stop/regime/LLM position-management 조사
- [x] 21 situation과 priority 계약
- [x] M1 models/21 enum
- [x] M2 priority resolver
- [x] M3 idempotency/lifecycle — 잔여로 적힌 두 축 모두 착지 완료(EXIT_PENDING 2차 mutation 차단
  `service.py:1472`·히스테리시스 `disqualifiers.py` + `test_service_lifecycle_pending.py:219,248`, 실물감사 2026-08-01)
- [~] classifier hard subset (42b): `classifier.py` `ManageFrame`→`tuple[SituationFact,...]` 순수
  함수 — hard fact 7종(LIQUIDATION_IMMINENT·KILL_EXIT_REQUIRED·STRUCTURAL_INVALIDATION·
  PROTECTION_DEBT·SCENARIO_EXPIRED·TP1_REACHED·TIME_BUDGET_EXHAUSTED) side-symmetric·None-abstain +
  guard-None→EXCHANGE_DEGRADED_WITH_POSITION(P0)·NO_MATERIAL_CHANGE 폴백 + resolver 통합 테스트
  완료. **soft 계열도 전부 착지 완료**(`soft_facts.py:313-393`·flow/zone/barrier/signal_exit/disqualifiers —
  유일 무생산자=EVENT_WINDOW_APPROACHING, 01_observe P2-O6 소유. 실물감사 2026-08-01 → 사실상 [x])
- [x] MF1 resolver/LLM 봉합 (42c): X_OR_Y 액션 degree = `_PolicyEntry(conviction_action)` seam
  전수(#7/#13/#16/#17/#20 — #20 base HOLD 교정), 완화 하한=동순위 suppressed 최강 risk-rank,
  P0/P1 conviction_action 금지 불변식(import-시 fail-fast), ACTION_RISK_ORDER SSOT=models.py 단일화,
  CANCEL_RESTING orphan 42j 예정 명시
- [x] MF2 conviction (42d): `conviction.py` 6 직교 그룹(momentum/structure/volume_flow/derivatives/
  liquidity/event) 순수 종합기 — delta∈[-1,+1]·missingness 재정규화·half-life 감쇠(age=0=fresh)·
  odd 대칭·오염 drop. 가중 prior=V2 검증값(liquidity 0.3=forward-reweight prior 명시). 소비 배선=42e~42h
  (+42e: `Conviction.__post_init__` fail-closed 검증 — NaN/범위밖 delta 생성 거부, grok F1 봉합)
- [x] M4 stop/payoff (42e: `stops.py` `apply_stop_update` version CAS — stale_version 거부·
  no_improvement no-op·bool version 거부·finiteness 선검증 + `payoff.py` 신설: `runner_trail_stop`
  (latest-swing×VPVR-major kinds-filtered 앵커, 구조 0개=None(ATR 단독 금지), conviction-scaled
  buffer, no-retreat 전 경로)·`breakeven_stop`(bar-0 억제·0수량 가드)·`tp1_scaleout_fraction`
  (delta 단조 감소). organ: `observe/indicators.py` wilder_atr(pattern_primitives 정본 채택 후
  re-export 단일화)+confirmed swing pivots(무lookahead k봉 확정). 2렌즈(grok+quant opus) S0/S1=0,
  S2 5·S3 4 전부 봉합. ⚠️42f 배선 계약 2건: candles=closed-bar 슬라이스 필수(미완봉=repaint/lookahead)
  · 모든 stop 후보 = `apply_stop_update` CAS 깔때기 경유)
- [x] MF5 계약 절반 (42f): ManageDecision +6필드 + intent.py 2레인 조립기(REARM/TIGHTEN/flatten/
  PROTECT_OR_EXIT + ADD ManageIntent) — 상세 §MF5. 42h 배선 계약 3항(supersede residual 실fill
  재계산·claim-time residual 바운드·CANCEL_RESTING 42j) = intent.py docstring 명시
- [x] M5 add (42i-f/g 완료 — adds.py P5 생산자·이중 ADD 잠금·06 R4'' 관문·07 실행·다중-parent
  보호. 잔여=PYRAMID 선출 승격(의도된 fail-safe 억제)·L4 LEG2 lock(05 producer 대기)뿐)
- [x] M6 secondary — SAME/OPPOSITE/CORRELATED 분류와 SAME 전용 live producer·ADD geometry는 완료
  (`secondary.py` + `test_secondary.py`·`test_secondary_fires_end_to_end.py`). 자동 reverse는
  2026-07-29 대표님 판정으로 전면 철거했으며 새 전략·시나리오의 03→06→07 재판단만 허용한다.
- [~] M7 LLM proposal (typed identity/version/TTL/confidence와 clamp 단위코어만 구현. production caller·
  provider/outbox·prompt/raw/parsed/clamp/final journal·final ManagePlan 재주입·06/07 attribution은 없음)
- [x] M8 06/07 integration (42g: 06 `evaluate_management_intent` R4'' 완료 — blended 5불변식·
  entry bit-불변 추출, 상세 06_risk/plan §R4''. **42h: 하드 fact 닫힌 루프 배선 완료** —
  `manage/service.py`(순수 one-tick 스파인: closed-bar 검증·double-resolve·ADD typed defer) +
  `app/manage_execution.py`(frame 조립: 06 projected_liquidation_price guard 생산·실잔량 read model) +
  manage tick(exit와 동일 reducer guard/lease 합류) + claim-time REDUCE residual 바운드(07).
  2렌즈 S1 4건 봉합: ①closePosition 체결=현재 잔량(keystone — TP1 후 잔량 STOP 체결불가 역전)
  ②reduce-first 재배열(crash-window 무방비 고아 제거 — 중단점별 상태표 무방비 0)
  ③thin-book partial 정직화(old bracket 유지·성공 집계 금지) ④kill_exit typed port 승격.
  후속 42i a~h도 아래 증거대로 모두 완료.)
- [x] 42i (a~h 분해 = session_20260719_slice42i_design_pass): **a+b 완료** — R/MFE 원장 keystone:
  shadow_account_positions 3컬럼(position_version 단조·peak_favorable_price·tp1_consumed_at)+ALTER
  마이그레이션·initial_risk_cash/initial_qty/first_fill_at reader join·**favorable_r=가격기반
  R-multiple**((mark−평단)/초기 stop거리 — partial 불변, 수량 오염 제거)·lifecycle 실입력·
  PositionMarker generic 원자 마커(TP1 crash창 이중 partial 봉합)·peak position_id 스코프·
  time_budget=최초 체결 관측. 2렌즈 S0=0·봉합 4건. **c 완료** — `manage/evidence.py` 4그룹 생산자
  (momentum/structure/volume_flow/derivatives — anchor 전 수치 출처 명시: ADX25=Wilder·funding
  0.003=V2 검증값 등)·실 LevelBook 배선(scan 동일 config fingerprint)·**ratio 로그 대칭**
  (`tanh(log r/log 2)` — r↔1/r 홀함수, 양 렌즈 교차 적발한 곱셈 비대칭 봉합·1/r 미러 테스트)·
  candle 실 age 감쇠(7200s)·quality 중립 prior·편측 VPVR 거리 감쇠. conviction이 중립 상수→실측
  soft-band로(42e trail buffer·scale-out·42c EXIT_OR_REDUCE 완화 실작동). forward-tuning 다이얼
  (log_scale·half_life·quality_floor·contrarian 부호)=09 IC 튜닝 대상 명기. d ✅(soft fact 5종 +
  REGIME_TRANSITION 라이브 점화 — birth_regime=entry_facts.regime JOIN·3채널 검수 봉합 8건,
  `13b4798`, [결과](../../pipeline/results/session_20260719_slice42id_soft_facts.md)). e ✅
  (THESIS_DISQUALIFIER P1 registry — 평가 5라벨(regime2+positioning3, 임계=무기 진입게이트 여집합)
  + unevaluable 26 정직 이관(cost 4종=TP1 razor-밴드 winner 선점 실증으로 이관, 후속 전제=
  terminal/no-runner 신호 재수화) + 만료 시나리오 manage join 갭 봉합(include_scenario_ids,
  reap SSOT 재사용) + grok S1 3건 봉합(birth 기권 대칭·TRANSITION 기권·히스테리시스+dwell),
  `a30e00f`, [결과](../../pipeline/results/session_20260719_slice42ie_disqualifiers.md)).
  **e 후속(M9/후속 슬라이스 배정)**: ①paper-tiger 가시성 — unevaluable-only 무기의 skip 흔적
  저널화 ②구조/기하 라벨 앵커 재수화(unevaluable 26 해소 전제) ③positioning 임계↔manifest
  드리프트-락(§3-J). f ✅(ADD 전제 조립 — adds.py P5 생산자 2종(LADDER 눌림-재개·PYRAMID 1R
  proof)·이중 ADD 잠금(가용상태 SSOT+rung-stable digest)·원-R 분모 확정·≤P2 생산 억제·grok 8건
  봉합, `c55d8bd`, [결과](../../pipeline/results/session_20260719_slice42if_add_assembly.md)).
  **f 후속(42i-g 이관)**: ①PYRAMID 격자 미도달 판정(P3/P4 co-fire 억압 — 선출 없이 firing
  P5+무금지 조립 허용 등 옵션) ②clean-cancel rung 재시도(durable per-rung fill 체크)
  ③06 build_open_position_context 실배선·07 reservation dedup 실거동 ④L4 LEG2 blended
  재검 우회 검토(→전부 g에서 해소/판정). g ✅(ADD 실행 닫힌 경로 + ENTRY/ADD 다중-parent 보호
  완결 — 증강 레인(P5 발화∧선출∈{HOLD,TIGHTEN}∧≤P2 부재)·keystone e2e(post-ADD 전량 close·
  net-R blended·no-retreat)·크래시 회귀 3종(REARM orphan 회복·durable rung 소비·tighten-above-
  fill)·grok probe S1 2건 봉합, `a172f09`,
  [결과](../../pipeline/results/session_20260719_slice42ig_add_execution.md)).
  **g 후속**: F3-stale tighten+add 동일틱 정밀 순서=42j · L4 LEG2=05 producer 배선 시 lock(휴면).
  h ✅(detector/seam)(당시 dormant 판정의 역사. 07-26 현재 flow store→PIT reader→manage는 실배선되고
  `manual:` kill flatten도 실제 활성; `drawdown:`은 would-flatten, `daily_loss:`는 dormant. forbidden 7종 하드거부 +
  flow_facts.py: REVERSAL 이질 3-합류(H1 반전+볼륨·momentum 붕괴·flow)·ADVERSE flow 2-합류
  (sign-flip 배제 — 문헌 반증)·결측=abstain, `8564cf9`,
  [결과](../../pipeline/results/session_20260719_slice42ih_killexit_flow.md)).
  **h 후속 현행 정정**: ①flow producer는 완료 — 잔여는 장기 derived factor/non-fire evidence journal과
  composed E2E ②`manual:`·`daily_loss:` 처분과 비용정직 counterfactual consumer는 완료.
  `drawdown:` 신규 trip은 2026-08-04 영구잠금 제거 지시로 은퇴 ③42i-g batch-3는 완료 이력)
- [x] M9 attribution/replay — M9-a durable 결정 저널(suppressed 포함) → M9-b 09 point-in-time
  이벤트 원장 durable+bootstrap → M9-c attribution/replay 코어 완결(`87d3df6`, 2026-07-20).
  능동 조기컷 arming(09 IC)·runner survival/regret의 후속 튜닝은 별도 이월 계약이다.
- [x] M10 manage-core property/stress — lifecycle/pending durable read+journal, restart 동일복원,
  5쌍 실 CAS, restart property·NaN/inf·대칭·statement-boundary crash injection까지 아래 P2-M10 증거로 완료.
  **P2-M10 상위 umbrella가 열려 있는 이유는 manage core가 아니라 10_infra I10a의 evidence-plane 전 장애
  복구/완전성 증명 잔여다.**
- [x] **라이브 결정 프레임 (2026-09-05, 대표님 "진입중에 필요데이터 계속 호출하면서 포지션관리에 참고")** —
  manage 틱이 45s 스캔 스냅샷의 mark 를 9번 재판정하던 구조를 끊었다. `observe/live_frame.overlay_live_quote` 가
  스트림 호가 mid(`quote_mid` 라벨)를 `mark` 로 덧씌운 **파생 코히런트 스냅샷**을 만들고 `captured_at`/`coherent_watermark`
  를 호가 시각으로 **전진**시켜(`frame_id~live:<ms>`) 09 저널 `available_at`=`observed_at` 계약이 lookahead 없이 유지된다
  (`_live_price` 가 명시한 "manage 틱이 자기 PIT 프레임 발행" 해제 경로). `app/manage_execution._live_snapshot` 은
  **frame-age 게이트(REST 스냅샷 기준) 뒤**에 적용 — 호가가 죽은 REST 피드를 살릴 수 없다. `ManageFrame.mark_basis`
  + 저널 sparse `mark_basis`(quote_mid 일 때만, CONTENT). ADD 권한 latch·stop-no-effect memo 는 **scan frame 단위**
  (`base_frame_id`) 유지 — 관측 창당 1권한/1census 불변. REST-only/리플레이 조립 = byte-identical. 증거 =
  [세션 결과](../../pipeline/results/session_20260905_2000_live_decision_frame.md).
- [x] **HTF 구조 반전 disqualifier 평가 가능화 (2026-09-05)** — 42i-e 가 "bias boolean 부재"로 미평가로 둔
  `htf_trend_bias_flipped`(A5, 1h)·`trend_alignment_ended`(BM1, 1h)·`downtrend_bias_flipped`/`uptrend_bias_flipped`(A6, 4h)
  를 `observe/market_view.held_structure_direction`(EMA20/50 순서 ∧ 기울기 부호 일치 ∧ **prior 확정봉에서도 같은 순서** —
  `invalidation_held` 도리, 불일치/미확인=None)으로 **포지션 자기 심볼의 H1/H4 trend_facts** 에서 평가 — side 의 반대 ∧
  `min_dwell_bars` → P1 FULL_EXIT. A5 라벨은 반전 분리 `|EMA20−EMA50|/ATR14(1h)` ≥ `htf_flip_min_separation_atr`(=A5 진입
  다이얼 1.0) 추가 요구(2렌즈 검수 S1 반영). 진입 게이트의 정확한 역(새 상수 0) · 드리프트락 = 무기 EMA 다이얼 20/50 잠금.
  `producer_version` v3(`EXPECTED_PRODUCER_VERSIONS` 동기) · `run_manage_tick(h1_structure, h4_structure)` 리플레이 payload
  편입. 드리프트락 구멍: A6 조건식 선언 `uptrend_bias_flipped`·`pullback_lost_ema20` 이 라이브에서 `unknown_disqualifier`
  로 돌던 것 → 테스트 AST 수집기 확장 + `pullback_lost_ema20` `_UNEVALUABLE` 등재. **잔여(unevaluable 24)** 는 진입 앵커
  재수화 슬라이스 소유(변동 없음).

### Phase 2 이월 계약 실행 슬라이스 (2026-07-26)

#### P2-M10 — lifecycle/pending 영속화와 stress foundation

- [x] `manage/service.py`가 lifecycle/pending을 durable에서 읽고 journal에 기록 — `lifecycle.py:100 LifecyclePendingFacts`·`service.py:1174-1182`(상수 대체 명기)·`journal.py:636` + 테스트 3종 (실물감사 2026-08-01)
- [x] journal 7필드 + restart 동일 복원 증명 — `journal.py:151-158` 전수 + `test_manage_pending_restart.py:322` (실물감사 2026-08-01)
- [x] 5쌍 실 CAS 경합 잠금 — `test_manage_pending_restart.py:682,733,779,808,831,900` winner≤1·protection parity (실물감사 2026-08-01)
- [x] restart property·NaN/inf·대칭·statement-boundary crash injection — `test_manage_pending_restart.py:322,956,974`·`test_lifecycle_pending.py:193,324`·`test_service_lifecycle_pending.py:331,356` (실물감사 2026-08-01)

#### P2-M6 — secondary 완료 / 자동 reverse 철거

- [x] SAME/OPPOSITE/CORRELATED producer + digest·freshness·dedup — `secondary.py:130,244,155,288`(미매핑=CORRELATED 승격 금지) + `test_secondary.py` (실물감사 2026-08-01)
- [x] SAME만 SECONDARY_SIGNAL_SUPPORTS + 전용 add geometry·leg ownership — `secondary.py:350,370,406,280,440,480` + 종단 테스트 (실물감사 2026-08-01)
- [-] 자동 reverse 계열은 끝물 반대 전환 위험 때문에 2026-07-29 전면 철거했다. OPPOSITE는 관측
  증거이며 자동 재진입 권한이 없다. 손절 이후 새 전략·시나리오가 방향을 처음부터 다시 판단한다.

#### P2-KX — kill counterfactual

- [x] `kill_exit.would_flatten` 확장 — book identity·depth·fee/impact/slippage·net_r와 policy_version,
  09 outcome join까지 착지. `drawdown:` 신규 episode producer는 2026-08-04 은퇴했으므로 승격 표본을
  만들거나 flatten으로 복구하지 않는다.
- [x] 09 outcome consumer 동일 kill epoch 조인 — `exit_review.py:320,357,372,261-279`(markout final/peak/trough·net-R) + `test_exit_review.py:624` PIT-bounded (실물감사 2026-08-01)
- [x] `manual:`·`daily_loss:` flatten 유지. `drawdown:`은 과거 ghost latch 해제와 호환 관측만 보존한다.

#### P2-M7 — LLM proposal runtime

- [ ] `manage/llm.py` schema에 TP/review_after/evidence refs/disqualifiers와 model/prompt/schema/policy version을
  추가하고 strict parser·extra-field reject·`ClampedManagementProposal` invariant를 완결한다.
- [ ] `(position_id, frame_id, position_version, model, prompt_version, schema_version)` 키의 append-only
  proposal outbox를 만들고 prompt/input digest→bounded redacted raw→parsed→clamp→deterministic baseline→
  final→route/outcome을 저장한다. `INSERT OR REPLACE`와 NULL observed_at은 금지한다.
- [ ] 관리 tick은 LLM을 기다리지 않으며 정확히 일치하는 fresh proposal만 소비한다. timeout/malformed/stale는
  deterministic baseline과 byte-identical 결과다.
- [ ] P0/P1·hard SL 완화, 수량·레버리지·broker 직접 제안, 신규 add band 생성은 금지한다. LLM 단독
  P4 HOLD→FULL_EXIT는 deterministic evidence corroboration 또는 동일 priority band가 없으면 허용하지 않는다.
- [ ] final plan은 기존 lane에만 재주입한다. ADD는 06→07, reduce/protect는 기존 protective lane이며
  proposal 전용 주문경로를 만들지 않는다. 외부 LLM 제품 결정은 2026-07-26 승인됐지만 provider
  credential·`.env`·runtime 활성은 별도 명시 승인 대상이다.
- [ ] 테스트 파일=`tests/auto_trade/position/test_llm_clamp.py`, `test_llm_proposal_outbox.py`,
  `tests/auto_trade/app/test_manage_llm_routing.py`; parser/fallback/restart/idempotency/06 deny/P0-P1 불변을 포함한다.
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/position
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/position tests/auto_trade/risk tests/auto_trade/execution
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n 'submit_order|Broker|REVERSE|risk_submit' 00_auto_trade/src/auto_trade/position
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/position 00_auto_trade/src/auto_trade/execution
```

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+payoff 보완, lead 실코드 재검증)

> 핵심 판정: 정적 lattice 골격(P0~P5·21상황·no-retreat clamp·P0/P1 hard)=**유지·정합**. 하드 AND 재발 **없음**(anti-idea 안전). 결함은 반대편 — **payoff를 움직일 실체가 0**: conviction 층·payoff 계산기·06/07 라우팅·서비스 등 plan §1의 10파일 통째 미구현, `ManageDecision`은 **소비자 0인 섬**(lead grep 확인). HOLD_RUNNER가 no-op HOLD로 붕괴 = "winner 크게"의 미구현 지점.

### MF1 — 기존구현 봉합 (findings 실증)
- [ ] S2-3: `ClampedManagementProposal.__post_init__` 신설 — TIGHTEN_STOP+stop_price=None 거부(`llm.py:83-91`·`_fallback:106-118`이 action 무관 None 고정).
- [ ] **S3-1(payoff 급소)**: LLM escalate(위험↓) 무조건 통과(`llm.py:161-168`) → P4 HOLD runner를 LLM 단일 환각 호출로 FULL_EXIT 가능. → escalation 게이트(evidence 코러보레이션 or 동일 priority 밴드 제한). "winner 크게"에 정면 역행하는 지점.
- [x] SSOT 통일: 중복 소멸 — 둘 다 `from auto_trade.position.models import ACTION_RISK_ORDER`(priority.py:10·llm.py:12), 로컬 사본 0건 (42c 해소, 실물감사 2026-08-01)
- [x] CANCEL_RESTING orphan: `SCALE_IN_INVALIDATED` 생산 → companion intent → planned-rung durable 은퇴를 42j-b에서 배선·회귀 잠금.
- [x] Goal §3 "OR" 액션 붕괴 — `_PolicyEntry.conviction_action` seam이 X_OR_Y 5종 전부 표현(enum 신설 0) + `test_conflict_matrix.py` (실물감사 2026-08-01)
- [x] SCENARIO_EXPIRED→무조건 FULL_EXIT — 해소: base FULL_EXIT+conviction_action=TIGHTEN_STOP+이익 게이트(`priority.py:73-77,354`). ※완화 대체가 PARTIAL_EXIT 아닌 TIGHTEN_STOP인 것은 라이브 nibble 사고 후 의도 변경(실물감사 2026-08-01)

### MF2 — conviction 층 신설 (단일 soft-band)
- [x] `conviction.py`: 6 직교 그룹 정규화+freshness+missingness+half-life — §4:MF2 [x]와 동일 건(이 줄만 stale였음, 실물감사 2026-08-01)
- [x] `conviction_delta∈[-1,+1]` → P3~P5 연속 조절 + 1회 계산 주입 — `manage_execution.py:1370` 1회 계산·`payoff.py:407,506` trail·tp1 fraction·`priority.py:157` + 테스트 (실물감사 2026-08-01)

### MF3 — payoff 계산기 (winner 크게 / loser 빨리)
- [x] `payoff.py` HOLD_RUNNER 실구현 (42e): **02 VPVR major + swing HL/LH 구조 트레일**(k×ATR 고립 금지 — 구조 앵커 0개면 ATR 유효해도 None, 테스트 lock), bar-0 BE 억제(V2 MFE 버림 병력), conviction-scaled 거리, no-retreat 방향으로만. 앵커 규칙 = latest-swing(시간최신·보호측)×VPVR(가격최근접 major) 중 타이트한 쪽 — 깨진 구조 대응은 classifier 소관(docstring 명문화).
- [x] `stops.py` CAS (42e): `expected_position_version` 파라미터(stale manager 덮어쓰기 거부 — Goal §4.2). 42f 계약: 모든 payoff 후보는 이 깔때기 경유(우회 금지).
- [ ] 능동 조기컷 (→M9 이관, 42e 판정): scenario.disqualifiers **사전정의**+after-cost일 때만, 미실현손실 단독 컷 금지(Goal §6). **arming = 셀별 09 IC 성숙**(env 토글 아님 — 원장 상태가 결정, 구조확정 3 정합) — 09 원장 소비 배선 선행 필요라 42e에서 못 닫음. 구조 SL은 항상 ON.
- [ ] Runner survival curve + Exit regret decomposition(correct_invalidation|premature_stop|execution_cost|missed_runner) → 09 counterfactual 훅(병렬 실행경로 없이) (→M9 이관, 42e 판정 — 동일 사유).

### MF4 — 2차진입 조건부 분할 (마틴게일 아님 — feedback 코드화)
- [x] `adds.py`: LADDER(계획된 미소비 leg)/PYRAMID(winner proof) 트리거 구현 — **price move 단독 발화 금지**.
- [x] **★실행 품질 트리거 (대표님 2026-07-17)**: LADDER dip-hold-resume 확인봉과 PYRAMID proof/continuation-break 확인을 구현·LONG/SHORT 회귀 잠금(터치≠확정).
- [x] **셋업 재판정 게이트**: add 시점 invalidation·disqualifier·debt·UNKNOWN·position/version·current STOP을 06과 실제 fill 직전에 재검증한다. 무효는 fail-closed, `initial_r_cash` 분모 불변.

### MF6 — 실행 디테일 상황 매트릭스 (대표님 2026-07-17 "20년차 트레이더" — 예시→클래스 승격)
> 대표님 예시(①불타기=눌림에서, ②불타기×1차익절 겹침)가 대표하는 클래스 = **"관리 액션이 실전에서 부딪히는 모든 디테일 상황"**. 21상황 lattice는 **하한** — 이 슬라이스가 전수 발굴·확장한다.
- [x] **액션×액션 충돌 매트릭스**: 231쌍 전수 property-lock(feasible 169), 리스크-감소 우선·TP1∩BE graft·LADDER 우선·CANCEL_RESTING companion과 충돌 후 재판정을 42j-a~d에서 완결.
- [~] **상황 전수 발굴 워크스루**: 프로세스 실가동 확인(22→27 situation: SIGNAL_DECAY·PROFIT_BARRIER_REJECTION·MACRO_FAVORABLE_HOLD·TARGET_ZONE_REACHED·INVALIDATION_ZONE_APPROACHED, 실물감사 2026-08-01). 상시 캠페인 항목. **미이행 = Goal §3 표 갱신**(여전히 22행).
- [ ] 매 상황 추가 시: 조사(문헌·실전 트레이더 사례) → 대처 설계 → conviction/payoff와 배선 → 테스트. 구조확정 5 준수(대처=binary 조건 기반, 점수 차단 금지).

> **42j 분해 확정 (2026-07-19 지형 조사 — 의존 순, 각각 2렌즈 REFUTE):**
> 이미 정의·잠금된 쌍 9(BE∩EXH more-protective·REGIME∩TP1 마커 뱅킹·STRUCTURAL∩DISQ suppressed·
> TIGHTEN+ADD 증강 레인·ADVERSE∩REVERSAL rank·EXH∩TP1·ADD≤P2 생산 억제·NMC 드롭·완화 하한) vs
> 미정의 12(조사 보고 ②-B 표). resolver 재작성 금지 — 현 체계(priority→risk-rank→알파벳+carve-out)가
> 매트릭스의 90%.
> - **42j-a**: feasible co-fire 쌍 전수표 property-test 잠금(불가능 쌍=제외 근거 명기) + load-bearing
>   알파벳 tie 2쌍(TP1∩BE 잔량 re-arm·LADDER∩PYRAMID 밴드 소유)만 carve-out 확장.
> - **42j-b**: CANCEL_RESTING 축 — 생산 Situation 1(planned rung 존재∧무효 fact co-fire) +
>   intent.py 3번째 assembler + 착지=planned-leg 은퇴 durable mutation(물리 주문 취소 아님 —
>   08 레인에 resting 물리 주문 부재 확인). recovery.py CANCEL_RISK_INCREASING_RESTING 레인과 관계 명시.
> - **42j-c ✅**: ①F3-stale — `service._tighten_invades_add_band`(06 F3 `add_band_crosses_stop`와 strict
>   경계 byte-동일, probe 0 mismatch)로 augmentation TIGHTEN stop이 add band 침범 시 add_intent 조립
>   억제(1차 방어)+가시 저널 `add_suppressed_by_tighten_geometry`; 06 deny=crash-창 backstop(2차) 유지.
>   ②add-후-EXHAUSTION(#8) — 코드무변경 정합 실증: favorable_r/max_favorable_r가 blend 후 동일 평단·원-R
>   분모(42i-f lock)라 giveback=(peak−mark)/원stop거리 평단-불변 → soft_facts docstring lock + invariance
>   테스트. ③partial∩invalidation(#7) — Goal §4.4 정밀화(P2 이하 관리효과에 한함·P0/P1 즉시 flatten 예외,
>   flatten=실잔량 close라 회계 자기수렴)+lattice 락(P0/P1 flatten이 partial 상위).
> - **42j-d ✅(설계·락, 활성=처분표 승인 후)**: #3 DEBT∩(P1 FULL_EXIT) — `resolve_manage_action`
>   `p1_full_exit_overrides_protection_debt`(default-off opt-in, base _POLICY 불변) 서비스 상시 주입 →
>   P1 flatten(KILL·STRUCTURAL·THESIS)이 debt 동반소거(REARM churn+1틱 dead-thesis 노출 제거). **batch-2
>   (grok MAJOR)**: batch-1의 KILL 한정이 STRUCTURAL/THESIS를 DEBT 하에서 거짓 REARM-first로 남겨 §4.4
>   위반 → carve-out을 P1 FULL_EXIT 전체(`_P1_FULL_EXIT_SITUATIONS`, _POLICY 유도)로 확장. LIQUIDATION(P0
>   rank1) 자연우선 무변경. #4 DEGRADED∩KILL — carve-out이 DEBT 선출 한정이라 DEGRADED(PROTECT_OR_EXIT)
>   유지(코드무변경)·3중 co-fire서도 DEGRADED 승. DEBT×전 FULL_EXIT 표(on/off)+매트릭스 base-vs-service
>   dual-nature 주석+SHORT invade e2e로 락. 검증: `pytest tests/auto_trade` 2217 passed(2182+35), 2렌즈
>   셀프 REFUTE S0=0.
> - EVENT_WINDOW·SECONDARY = 생산자 부재로 범위 밖(정책-only 행 + 후속 포인터). Goal 라벨 괴리
>   2건(#12 PROTECT_PROFIT·#14 HOLD_RUNNER)은 매트릭스 문서화 시 정합화.

### MF5 — 06/07 라우팅 신설 (구조확정 2 착지 — 현재 섬)
- [x] `ManageDecision` 확장 (42f): required_downstream_route(ACTION_ROUTE 전수표+import fail-fast)·proposed_geometry(typed)·idempotency_key(**geometry digest 편입** — fraction 변경이 같은 approval id로 삼켜지는 07 ledger 결함 봉합)·policy_version·lifecycle before/after.
- [x] `intent.py` 2레인 조립기 (42f): ADD→수량-free ManageIntent(cell_key 필수, 06 edge 교차검증용)→06(42g) / REDUCE→ManagementApproval 보호레인(X5b/X5c, kill 불차단). **레인 4종**: REARM 전용(same-stop 재배치 진행 — no_improvement 삼킴 봉합, no_stop_source=P0 escalation)·TIGHTEN(CAS 깔때기)·**즉시 flatten**(execute 매트릭스에 REDUCE+close_position=True 전량 신설 — 42 설계패스 판정이 X5b "full close=PROTECT" override, FULL_EXIT/EXIT_ONLY가 resting 대기주문으로 치환되던 결함 봉합)·PROTECT_OR_EXIT(stop 소스 유무 결정 분기). BracketSupersede scope(STOP_LEG_ONLY/ALL_PROTECTIVE_LEGS)로 TP 유실·이중 브래킷 타입 봉쇄. DirectiveOutcome(reason 상수)로 silent None 제거. 2렌즈(grok+quant) S1 4·S2 다수 전부 봉합, S0=0.
- [x] `service.py` one-tick 오케스트레이션 + broker/executor import 0 architecture test.
- [x] 의존 해소: 06 R4''(42g)·07 X5b/X5c(슬라이스 4~5) 완비 — 42h는 배선만 남음.

### 미확인
conviction factor 목록·정규화식·half-life 수치 = Stage 2 실측(계약 shape만 확정). 조기컷 임계·트레일 계수 = prior+shrinkage 대상.

## MF7 — TP/SL 판단 개시 구역 (대표님 2026-07-26, 완료)

**상위 문제:** 구조 좌표가 가격 도달 즉시 청산하는 단발 트리거로 축소되면, 같은 좌표에서도 전략 논제가
살아 있는 추세·평균회귀·모멘텀을 구분하지 못한다. 좌표는 판단을 시작시키고, 실제 액션은 기존 증거와
우선순위가 고른다.

**일반 계약:**

1. 04의 `ExitPolicy.structural_ceiling` 근접면 → `TARGET_ZONE_REACHED`; 04의
   `InvalidationSpec(boundary, noise_buffer)`가 만든 진입측 loss coordinate →
   `INVALIDATION_ZONE_APPROACHED`.
2. 두 사실의 기본은 P4 `HOLD`다. 좌표 단독으로 주문 mutation을 만들지 않는다.
3. P3 `SIGNAL_DECAY|PROFIT_BARRIER_REJECTION`이 동시 발화하면 기존 부분익절이 우선하고, 건강한
   P4 추세/눌림은 기존 trail/HOLD를 유지하며, 검증된 P5 ladder/pyramid는 augmentation lane에서 함께 간다.
4. P0/P1 `LIQUIDATION|PROTECTION_DEBT|KILL|STRUCTURAL_INVALIDATION|DISQUALIFIER`와 resting SL은
   변경하지 않는다. 구역 판단은 hard line을 완화하거나 우회할 권한이 없다.
5. `exit_policy=None` legacy scenario는 기존 fixed `TP1_REACHED` 거동을 보존한다.

**producer -> consumer:** `04 candidate/ExitPolicy -> app._assemble_frame -> PositionSnapshot ->
manage.zone_facts -> service facts -> priority resolver -> 기존 08 directive/add assembler -> 06/07`.

**검증:** LONG/SHORT 대칭·결측 abstain·target-only HOLD·target+decay partial·invalidation-zone HOLD·
hard invalidation 우선·zone+confirmed add 공존·legacy TP 회귀·전체 conflict matrix와 전 회귀.

**구현·검수 결과:**

- [x] `TARGET_ZONE_REACHED` / `INVALIDATION_ZONE_APPROACHED`를 P4 HOLD로 등록하고 기존 P0/P1/P3/P5
  우선순위와 augmentation 경로를 그대로 사용했다.
- [x] `exit_policy=None`의 `TP1_REACHED -> PARTIAL_EXIT` 회귀를 보존했다.
- [x] 구조 목표 비용 하한을 runtime fee SSOT에 결합하고 ENTRY·ADD의 06 및 실제 체결 직전까지 재검증했다.
- [x] crash-resume ADD의 reservation 만료·kill·부모 version·protection debt·현재 stop·실체결가를
  precommit에서 다시 확인하고, 거부된 물리 attempt와 논리 rung 소비 identity를 분리했다.
- [x] 독립 safety/quant REFUTE 결과 accepted S0~S2 없음. 상세 증거:
  [`session_20260726_tp_sl_judgment_zone_and_cost_floor.md`](../../pipeline/results/session_20260726_tp_sl_judgment_zone_and_cost_floor.md).


<a id="dx06"></a>
## 2026-09-11 DX06 캠페인·노출 제어와 재진입·헤지

> 구현 진행. 순수 캠페인 reducer와 DX04/DX05 승인·목표 연결을 검증하고 실제 관리 실행을 조립 중이다.
> 2026-09-12 루트/진입/ADD/목표 통합 249 passed의 원문은
> `pipeline/results/session_20260911_desk_exposure_execution_bundle/verification/root_app_final_integration.txt`다.
> 현재 source에서 `ManageDecision→DownstreamRoute`가 증가/감소를 나누고, ADD는
> `app/manage_execution.py:6413`의 기존 승인 경로를 통과한다. 대체 execution 경로는 없다.

**Files:** `00_auto_trade/src/auto_trade/position/models.py:89/113/258`, `manage/lifecycle.py:42`,
`manage/outlook.py`, `manage/adds.py`, `manage/journal.py:492`, `app/manage_execution.py:3218`,
`risk/management.py`, `scenario/arbiter.py:190`, `infra/effect_store.py`.
저장/가시성·보호·cash를 바꾸는 부분은 DX04/DX05 오너와 lead가 순차 통합한다.

### 상태와 제어 계약

신규 `TradeCampaignView`는 `manage/models.py`에 두며, `trade_campaign_id`, as_of,
state, layer/position 관계, 실제 remaining qty/cash, 현재/목표 long·short notional,
active/pending risk, initial/remaining budget, margin 상태, invalidation,
last_evidence_digest, last_target_digest, revision을 가진 읽기 전용 투영이다.
`TradeCampaignState`는 FLAT/SCOUT/BUILDING/FULL/HARVESTING/REDUCING/HEDGED/INVALIDATED/EMERGENCY_EXIT다.
기존 position lifecycle의 SEED/PROOF/TREND_ALIVE 등의 상태는 각 포지션의 상태로 계속 보존한다.

`propose_campaign_actions(view: TradeCampaignView, target: CampaignExposureTarget) -> tuple[ManageDecision, ...]`
를 기존 ManageDecision을 생산하는 신규 순수 reducer로 `manage/lifecycle.py`에 구현한다.
실행·wall clock·store 접근은 하지 않는다. 호출은 기존 run_manage_tick 조립에서 한다.
심볼 목표를 각 캠페인에 그대로 전달하지 않는다. DX05가 배분한 부모별 target 벡터만 소비하고,
position별 관리 loop 밖에서 캠페인/decision revision당 한 번 호출한다. view의 pending은 증가 I와
축소 R 및 각 cancel_pending 상태를 모두 포함한다. 목표와 충돌하는 취소 경합은 먼저 정리하고,
신규 일반 축소는 `max(0,Q-T-R)`, 증가는 경합 정리 후 DX05 headroom을 사용한다.
긴급 보호의 즉시 축소와 late fill 재보호는 이 일반 대기 규칙보다 우선한다.

2026-09-12 실행 조립: 기존 per-position 판단과 긴급·보호 directive를 먼저 처리하고,
일반 계획의 사실/ADD 후보를 수집한다. 보호 적용 뒤 실제 부모·pending·portfolio를 다시 읽어
기존 공동 allocator가 전체 관리 후보를 한 번에 풀고, 그 정확한 target revision을 캠페인별
순수 reducer가 한 번 소비한다. ADD 입력 구성과 06 평가는 기존 함수를 확장해 공유하며,
집행 직전 실제 상태 재검증·동일 binding·prepare/claim을 유지한다. 새 source 없이 확인 횟수를
늘리거나 심볼 aggregate를 각 부모에 복제하지 않는다. 검증은 다중 부모 합계/취소 잔량,
보호 우선순위, fill 뒤 stale target, 재시작/동일 근거 반복 및 기존 ADD 통합 회귀로 증명한다.

| 상태/사건 | 계획할 행동 | 검증할 경계 |
|---|---|---|
| FLAT | 새 setup과 승인 가능한 첫 leg가 있을 때 SCOUT 제안 | 반복 target만으로 진입하지 않음 |
| SCOUT/BUILDING | 새 증거·새 planned leg·잔여 budget이면 ADD | 가격이 불리해졌다는 이유만의 ADD 금지 |
| FULL | 목표 범위 유지·축소·보호; 추가 증거는 기록 | 같은 budget으로 무한 증액 금지 |
| HARVESTING | 실제 TP/부분청산·trailing; 새 근거의 re-add | 이미 소비된 rung/종결 포지션 부활 금지 |
| REDUCING | 충돌 pending 취소 후 기존 reduce 잔량을 차감한 실제 필요량 요청 | 중복 reduce·stale version·초과 청산 금지 |
| HEDGED | 관계가 있는 양 방향을 각각 보호·비용/증거금 집계 | net0을 무위험으로 해석하지 않음 |
| INVALIDATED | pending increase 취소·신규 ADD 불허·risk-reduce 탈출 | cancel_pending 중 잔량/예약/뒤늦은 fill 보호 |
| EMERGENCY_EXIT | 기존 보호/close 경로 | 새로운 hedge는 gross 증가이므로 긴급 risk-reduce로 위장 금지 |

### 리밸런싱과 hedge의 설계 결정

- 기본 목표 이동은 해당 side 축소→반대 방향 setup/06 승인 순서다. target 변화만으로 무조건 반대 주문을 생성하지 않는다.
- 문서의 양방향 inventory 요구도 구현 범위에 포함한다. 다만 현재 일반 04 arbiter와 06 LEG1은
  같은 심볼 반대 포지션을 거부한다(`tests/auto_trade/risk/test_engine.py:1403`). 저장 key가 side를 포함한다고
  hedge를 이미 지원하는 것은 아니다. **DX06은 이 전제의 명시적 확장 task**다.
- 별도 account mode/외부 주문 어댑터 없이 paper 장부의 명시 hedge relation으로 표현한다.
  hedge proposal에는 상대 campaign/position ID, 유지 목적·만료·source digest·추가 gross/fee/funding/margin을 묶는다.
  04/06은 유효한 동일 policy-version의 hedge 관계에만 후보 공존을 허용하며, 일반 반대 진입 거부는 유지한다.
  전체 budget·kill·보호·bracket·symbol 가드를 모두 통과해야 하며 포지션 상계로 위험을 차감하지 않는다.
- hedge 선택은 동일 잔여 horizon에서 축소/반전/hedge의 예상 순비용·gross 위험 비교로 설명한다.
  추정 불가능하면 기존 축소 경로를 선택하고 `hedge_economics_unavailable`을 기록한다.
  근거 없는 '헤지가 더 안전' 판단이나 ECV 연구점수 hard gate는 금지한다.
- 양쪽 신규 진입으로 구성된 hedge는 두 주문을 원자 체결했다고 가정하지 않는다.
  한쪽만 fill·다른 쪽 reject/timeout·disconnect일 때 remaining risk를 즉시 계산하고 보호/축소한다.
- reduction·실제 stop·partial fill은 기존 07 경로가 소유한다. add와 hedge 증가는 06을 통과하며,
  kill 상황에서도 risk-reduce는 열려 있다. INVALIDATED 이후 자동 신규 hedge로 위험을 늘리지 않는다.

### 실행 단계·반례

09-13 재개 계약 채택(U1): 새 근거의 ADD 허락 소비와 미실행 원 intent의 재개를 구분한다.
실제 journal commit→effect 전 중단 및 CLAIMED zero-fill 반례·기존 retry primitive는
[조사/실행 증거](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/floor_resume_design.md)에 있다.
사용자 GOAL의 재시작/zero-fill retry 계약에 따라 유효 원본을 보존해 재개하는 방향을 채택한다.
`last_evidence_digest` 삭제, 원 TTL 연장, 원 budget 재충전, old target 덮어쓰기는 하지 않는다.

- 구현된 `CampaignAddOriginRef(campaign_id, revision, decision_id, quantity_cap, expires_at)`는 기존 journal PK의
  full ManageIntent·원 quantity cap·원 source/TTL을 참조한다. 최신 journal에 미완료 참조를 carry하고
  `pending_add_origins(..., as_of)`가 exact sealed PK 조회와 현재 actual fill/rung 상태를 대조한다.
- 실제 보호 뒤 joint batch 입력에 원 intent를 복원한다. fresh permission과 exact origin resume를 구분하며
  기존 current 06/target/budget/cost/parent/version·rung·원 TTL을 모두 재검증한다. 최초 cap 이상으로 키우지 않는다.
- effect가 없는 경우 현재 공동 승인 후 최초 prepare, old target을 가진 CLAIMED zero-fill은 기존 atomic
  deny+release 후 다음 bounded tick에 원 intent로 다음 attempt를 판단한다. unknown/missing expiry는 release하지 않는다.
  positive partial/full은 원 rung을 소비하며 추가 top-up 대신 기존 보호 복구만 수행한다.
- prepare/claim/fill에서 현재 선택과 원본을 연결하는 metadata는 07의 기존 transaction에 결속한다.
  원 normal source_decision_id를 캠페인 ID로 덮어쓰지 않는다. 미실행 원본 없음/만료/same-E 새 허락 금지와
  유효 원본 exactly-once 재개는 서로 다른 테스트다.
- 09-13 U1 앱·순수 관리·공동 배분 통합 **2104 passed / 250.60s**.
  유효 CLAIMED는 새 publication/승인 전에 같은 attempt로 재개하고, READY 만료는 기존 resolver의
  예약 해제 후 다음 attempt를 사용한다(READY 이력을 DENIED로 바꾸는 계약 아님).
  final RiskGate 거절은 원 선택의 같은 DB disposition으로 보존하며 seal 실패는 원 written_at을 유지해 복구한다.
  별도 맥락 검수 **25 tests + TTL 경합 probe 1** 통과. 모델 독립 검수·전체 DX06 완료 판정은 아니다.
  [통합 출력](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/verification/campaign_origin_lead_combined.txt) ·
  [검수](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_desired_refute.md).

- [x] 1. `tests/auto_trade/position/test_campaign_controller.py`의 상태×사건·동일 입력·Q/I/R·취소·unknown·P0/P1·P2/P3·좌표 반례155건과 기존 관리 전체 **1939 passed in 5.62s**. [실행/역할 검수](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_results.md).
- [~] 2. DX04 ledger에서 view를 만들고 DX05 캠페인/부모 target과 I/R·취소 상태를 소비한다.
  실행 생애는 실제 주문/체결 결과, 근거 무효화·TTL 전이는 저장된 시점 사건으로 각각 전이시킨다.
- [~] 3. deadband·hysteresis의 이전 상태·채택 원인·policy version을 기존 decision journal에 보존한다.
  source digest가 같으면 확인 횟수/ADD 기회가 늘지 않는다. 재시작한 reducer가 같은 행동 ID를 산출한다.
  09-13: 기존 runtime DB의 `CampaignManagementJournal.capture→commit→recover`를 연결했다.
  복수 root는 실제 효과 전에 모두 선택 기록을 commit하고, exact request binding으로 기존 06/07을 사용한다.
  raw market/닫힌봉/flow/매크로 값 digest는 polling receipt·frame·자체 수량 변경과 구분한다.
  기존 관리161·조립31 및 journal/루트85회귀는 통과했다. 후속 정상 축소 source는 원 선출/capped directive의 D를
  target payload와 함께 저장하고 source/decision을 controller에 복원한다. 일반 runner floor는 기존 체결 marker,
  SIGNAL_DECAY는 기존 절대 ratchet을 유지한다. 06 source/gate/store215·controller164,
  실제 정상 축소/강화/중단 후 HOLD 재개3·run_once 선행할당1·빈 포지션 FLAT1을 검증했다.
  마지막 청산은 주문 권한 없는 기존 journal의 별도 lifecycle observation으로 기록하고 funding 완료/root 승계와 구분한다.
  lot/비용 floor·미실행 ADD 재개·새 ADD의 명시적 source 해제 및 전체 통합 검증은 진행 중이다.
- [ ] 4. hedge relation 검증과 일반 opposite-entry 가드를 구분해 04→06→07 실제 호출 테스트를 작성·구현한다.
  부모/side/campaign 불일치·한쪽 체결·margin 증가·gross cap·kill·protection debt를 반증한다.
- [ ] 5. S13 각 패밀리의 thesis 재평가·지속 FVG·TP ladder·trailing·giveback·partial/re-add를 같은 view에 연결한다.
  기존 현금 포획률·peak/MFE 원장을 정책 개선의 실측 입력과 사후 평가로 분리한다.
- [ ] 6. 임시 store close/reopen, fill→journal 중단, target update race를 재현해 이중 action/예산 재활용이 없는지 검증한다.
  동일 논리 leg의 0-fill retry는 예산 소모가 아니며, 새 re-add도 같은 thesis-root B/L을 상속한다.
  두 캠페인 Q40+40/T100에서 합계20만 증가하고 이미 축소60 대기인 Q100/T40에서는 추가 축소0이어야 한다.

```python
# 새 reducer 테스트에서 고정 fixture view/target은 immutable이고 I/O가 없다.
first = propose_campaign_actions(view, target)
again = propose_campaign_actions(view, target)
assert first == again
# 실제 적용 이후에는 updated_view의 pending/filled 수량으로 추가 요청이 없어야 한다.
assert propose_campaign_actions(updated_view_at_target, target) == ()
```

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/position tests/auto_trade/risk/test_management_intent.py tests/auto_trade/risk/test_engine.py tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/storage/test_manage_pending_restart.py tests/auto_trade/app/test_boot_reconcile_i5.py tests/auto_trade/app/test_manage_cash_path.py
```
Expected: 동일 입력/재시작 결정 동일, 반대 포지션 예외는 검증된 hedge relation에만 한정,
계좌 cash/qty·gross/margin·보호 수량 대사. 수익 개선은 DX08에서 별도 검증한다.
