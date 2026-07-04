# Session 2026-07-03 06:00 — 전략층 S4: gate/sizing/manage 주입 + EntryCond 소비 (+ deep-review 보완)

> 목표(PHASE_STATUS §1-C): S4 gate_overrides/sizing_policy/entry_condition 을 실경로에 주입 +
> S3 defer 정식화(전략R scout_only·leverage C행) + S5 귀속 토대(태그 영속). review_priority 최중검수.
> 설계 SSOT = `flow/STRATEGY_LAYER_DESIGN.md` §5.6 (자료조사·구현계획·검수보완 누적).
> 선행 = 커밋 `9c51893`(S3). 본 세션 = working tree(미커밋).

## [원인]
- S1~S3 로 StrategySpec 선언·태깅·regime_condition 소비까지 배선됐으나, spec 의 선언 필드
  (gate_overrides·sizing_policy·entry_condition)가 실경로에서 **소비되지 않아** 선언 무효 상태.
- S3 잔여 defer: 전략R scout 강제가 `fire_mode=="R"` 하드코딩(spec 미소비), leverage C행 부재
  (unknown 1x 폴백), 전략B scenario_types 가 구 라벨("breakout-retest" — 매치 불가 선언 무효 버그).

## [수정 내용] (신규 파일 0)
1. `config/strategies.py` — 전략B scenario_types 실어휘 교정(`breakout_retest_long`/`support_
   breakdown_short`) + `EntryCtx`/`entry_condition_met` 순수 판정기 + `resolve_signal_owner(entry_ctx)`
   필터 + `_VALID_SCENARIO_TYPES`/`_VALID_SEQ_MODES`/`_GATE_OVERRIDE_KEY_KINDS` 사본 + validate 확장.
2. `engine/decide/grade/threshold_resolver.py` — `strategy_overrides` 계층(우선순위 **env > strategy
   > 학습 > YAML/baseline**, coerce 실패=그 층 무시 fall-through). `resolve/resolve_by_tier` 시그니처 확장.
3. `engine/infra/policy/tier_policy_resolver.py` — `strategy_gate_overrides` 경유 전달.
4. `engine/execute/execution/executor.py` — ①tier_policy 호출부 spec.gate_overrides 주입 ②scout 강제
   일반화(`fire_mode=="R"` → `spec.sizing_policy.grade_curve=="scout_only"`) ③전략 max_concurrent 캡
   (같은 strategy_id+trade_style, 미태깅 "" 미집계 fail-open) ④kelly fraction_override 전달 ⑤OrderRequest
   strategy_id/fire_mode 태그.
5. `engine/execute/execution/base.py` — OrderRequest/Position `strategy_id`/`fire_mode`(default "").
6. `paper_broker.py`+`binance_virtual.py` — 태그 복사/영속/복원 round-trip(구디스크 하위호환 "").
7. `engine/risk/risk/kelly_sizing.py` — `compute_kelly_size(fraction_override)`.
8. `engine/risk/risk/leverage_policy.py` — C(scout)행 scalp4/day3/swing2 + stale docstring 교정.
9. `engine/decide/scenario/pipeline.py` — fire-time 재판정에 entry_ctx(scenario_type + leg1 구조 RR
   side-signed) 합류. phase 증거 有=full re-resolve, 無=birth owner entry/state 검사→R 강등(demote-only).

### deep-review 보완 (5건 채택, working tree 반영)
1. **inf/OverflowError 체인(S2+S3)**: validate_registry `math.isfinite`(inf 통과 차단) + `_try_coerce`
   `OverflowError` 캐치(`int(float('1e999'))` → 층 무시 fall-through, env·선언 양경로 봉합).
2. **gate_overrides 음수/비유한 가드(S3)**: num kind 음수 차단(atr_sl_mult=-1.0 등 SL 부호 방어).
3. **kelly explicit env 우선(S2)**: `CRYPTO_KELLY_FRACTION` 명시 설정 시 전략 override 무시
   (불변규약 1 — threshold 계층 env>strategy 와 일관).
4. **demote 큐 write-back(S2, demote-lost-on-revert)**: fire-time 강등을 원본 큐 rec 에 write-back →
   block-revert 재시도·재시작 후 birth E 로 무증거 복권되던 경로 봉합(역국면 dip 차단 의도 보존).
   + demote-only 경로에 birth spec **state 검사**(정비 OFF 전략 → R 강등, §1.5 규칙 5).
5. **문서/어휘(S3)**: catchall_strategy docstring 'drop' → 실동작 반영, seq_modes 주석 4모드,
   macro/vol validate 어휘(`_VALID_MACRO_STATES`/`_VALID_VOL_STATES`).

## [영향 범위]
- gate_overrides: 현 로스터 전부 빈 dict → 라이브 행동 delta 0(배선만 확보, dormant). grade_min 만
  실소비 경로 존재(나머지 13키는 소비 미배선 — 아래 defer #3).
- scout 강제: R_research(scout_only)는 구 하드코딩과 byte-identical + scout_only 전략 일반화.
- max_concurrent: 전략R cap=1(style별 1) — R-fire 스카웃 난사 방지 신규 차단 게이트.
- leverage C행: risk-at-SL 불변(0.375%E, quant §7), notional 은 IMP-225 절대캡이 최대 2×로 절단.
- 무접촉: kill_switch·심볼제한·mainnet 차단·주문 단일경로·SL/TP 산출. env 플래그 신설 0. 롤백=레지스트리 비우기.

## [검증 결과]
- `python3 -m pytest tests/ -q` → **5,892 passed, exit 0**(S4 신규+보완 ~50종 포함).
- import + `validate_registry()==[]` 검증 OK.
- **검수 4채널**: ① safety-reviewer(REFUTE, Fable) — accepted S0/S1=0, S2 2건→보완. ② quant-reviewer
  (REFUTE, Fable) — accepted S0/S1=0, 최중요질문(C행=scout반전?) **반증 기각**(risk-at-SL 불변), S2 4건→보완.
  ③ **/deep-review order-path**(6렌즈 Attack→Refute, Fable 한도로 일부 refute/completeness 미완) —
  **could_not_break: S0 3축(mainnet/kill_switch/심볼제한)+lookahead 전부 반증 실패**. confirmed S2 3건
  (inf체인·kelly env·demote-lost)+S3 다수 → 실코드 ground-truth 후 5건 채택 보완, defer 2건. refuted 1.
  ④ /indie-review(deepseek-r1, 6슬라이스) — 전부 rejected(환각, S0 주장 실증 0).

## [남은 위험 요소 / defer] (세션결과 기록, 진행 비차단)
- **style-mutation 캡 탈출(S3, deep-review sl-style-mutation-escapes-cap-bucket)**: max_concurrent 캡이
  라이브 Position.trade_style 로 집계 → promote_to_swing/EXTEND 가 포지션을 캡 버킷에서 이동시켜 슬롯
  재개방(cap=1 이 style 이동 경유로 실질 2). **defer 사유**: 교정=진입시점 원-style 스탬프(Position 필드
  추가) 필요, scout 0.25×·전역 동시캡·중복가드가 피해 바닥. Stage-2 또는 후속 슬라이스.
- **leg2 무태깅(S3, leg2-untagged-orderrequest)**: ladder leg2 OrderRequest 에 strategy_id/fire_mode
  미전달 → 주문로그/고아 fill 귀속 공백. **deep-review 가 에스컬레이션(무태그 신규 포지션) 반증**
  (orphan-adopt 는 거래소 상태 기반, request 태그 미참조 — fix=no-op). 순수 위생 → **S5 귀속 배선 때 처리**
  (pending_maker_submit 태그 2필드 관통).
- **gate_overrides 13키 미소비(S3)**: allowlist 14키 중 grade_min 만 라이브 소비(rsi_*/atr_*/vol_mult/
  funding_extreme 등은 신호엔진이 소유권 판정 전 resolve() 호출 → 구조적 미도달). 현 로스터 미선언이라
  행동 0. **후속**: 소비 배선(신호엔진에 strategy_overrides 관통) 또는 allowlist 를 소비키로 축소.
- **manage_policy(tp/trail profile) 소비 보류**: resolve_tp_policy 소비처 0(dead), position_monitor 산개.
  Position.strategy_id carry(토대)만 완료, 프로파일 해석 배선은 후속(position_monitor 정책 지점 조사 선행).
- **seq_modes 라이브 소비 보류**: executor seq 게이트가 fire-time QUEUE_PULLBACK 을 차단 모드로 취급 →
  전략A allowlist 소비 시 E-fire 전멸. 판정기 계약은 완결(라이브 입력 None), 소비 지점 재정의 = 대표님 확인.

## 다음
- **S5 귀속 배선**: carry→journal→rollup `by_strategy`. ⚠️발화 태그 SSOT = journal `strategy_reresolve`
  (old_* 보존) + TradeSignal carry — 큐 birth 태그만 읽으면 강등분 오귀속(demote write-back 으로 현재
  유효 태그는 rec 이 보유하나, birth 복원은 journal). leg2 태그 관통도 이때.
- 이후 S6 lifecycle(전략별 성적표·/positions 표기) → S7 S-fire K-of-N 합성.
