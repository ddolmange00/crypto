# 세션 결과 — SYSTEM_AUDIT·CODEX PROBLEM 전수 3분류 (R0-2, 2026-08-01)

> 11_replay 캠페인 R0 산출물. 조사 = researcher(opus, read-only) · lead 채택. 아래 표가 R3(코덱스 문제 해소)의 SSOT.
> 핵심 집계: 결함 17 · 미배선 15 · 설계선택 6 · 실측진단 11 · 반증/해소 8 | RL 흡수 13 · RL-선행 16 · 독립 21.
> ⚠️ 03-3(점수 임계 부재)은 PLAN 구조확정 5("점수로 진입 차단 금지")와 정면 충돌 — 대표님 판정 대상.

## 스코프·방법

**읽은 SSOT:** `/Users/ljm/CRYPTO_PROJECT/01_flow_V3/SYSTEM_AUDIT.md`(2,001줄 전문) · `/Users/ljm/CRYPTO_PROJECT/01_flow_V3/CODEX_SYSTEM_DESIGN.md` §3.1~3.2(FACT-00-01~05 · PROBLEM-00-01~05) · `/Users/ljm/CRYPTO_PROJECT/01_flow_V3/REPLAY_LAB_DESIGN.md` · `/Users/ljm/CRYPTO_PROJECT/01_flow_V3/PLAN.md`(§4 08-01 방향 전환) · `/Users/ljm/CRYPTO_PROJECT/01_flow_V3/11_replay/plan.md` · 08-01 세션결과 2건.

**중요 컨텍스트:** `01_flow_V3/PLAN.md:55-60`이 본 작업의 소유처를 명시합니다 — 구 P2 큐는 동결, 현행 큐 = `11_replay/plan.md`, 본 인벤토리는 그 **R0 3번째 항목**(`11_replay/plan.md:17`)이고 처분은 **R3**(`:30-31`)가 소유합니다.

**분류축 정의**
- `결함` 지금 틀림 / `미배선` 만들어졌는데 프로덕션 소비자 0 / `설계선택` 의도 → 기각 후보 / `실측진단` 코드 결함이 아니라 성적·거동 사실
- ReplayLab: `흡수` RL 구축이 곧 해소 · `RL-선행` RL이 근거를 만들어야 결정 가능(이후 독립 슬라이스 필요) · `독립` RL 무관
- 우선순위: **P1** 수익 직결 · **P2** 무결성 · **P3** 위생 · **—** RL 흡수/설계선택

---

## 먼저: 감사 원문 중 실코드로 **반증된 5건** (인벤토리에서 재분류)

| 감사 원문 | 실코드 | 정정 |
|---|---|---|
| 09-③ "record-only를 푸는 스위치가 코드에 없다"(`SYSTEM_AUDIT.md:581`) | 졸업 상태기계는 **이미 배선**(`learn/calibration.py:1027` `_record_transition_if_eligible`, 호출 `:813`·`:894`, 통과 시 `lookup`이 `graduated=True` `:1406`). 잠금의 실체 = **`record_monotonicity_verification`(`calibration.py:828`)의 프로덕션 호출자 0**(호출 = tests 17건 + 주석 `app/ticks.py:529,605`뿐) | "스위치 부재"가 아니라 **생산자 1개 부재** → 비용이 훨씬 작다 |
| 04-③ `ArbitrationAction.SELECT_ONE/SELECT_SET` "src 1=정의 자리"(`:274`) | 두 멤버 모두 **사용됨**(`scenario/arbiter.py:186`) | 진짜 갭은 멤버가 아니라 **`OpportunityArbiter` 클래스 전체의 프로덕션 호출자 0**(`app/` 전수 grep 0건 · `scenario/__init__.py:6` export + `tests/auto_trade/scenario/test_edge_arbiter.py`뿐) |
| 10-③ `RecoveryAction.ALLOW_NEW`·`RecoveryState` 4종·`RuntimePhase` 3종·`WorkerState` 4종 "Enum 멤버 미사용"(`:648`, 감사가 스스로 `미확정` 표기) | 전부 사용 중 — `infra/recovery.py:69,89` · `app/runtime.py:76,81,161` · `app/supervisor.py:79,153,166,181,191,199,205` | **기각**(부재 아님) |
| 05-③ `runtime.intents` 0행 = "진입 의도가 한 줄도 기록되지 않는다"(`:313`) | `intents`는 **append-only 원장이 아니라 durable outbox**다 — `scenario_store.py:626` 스키마 + `:906` INSERT + `:992 reap_intents`("delete outbox intents that are done or stale, capping the intents table") | 0행 = **정상 배수 상태**. "복기 재료 부재"의 진짜 근거는 intents가 아니라 아래 05-③b(post-intent FSM 생산자 0) |
| 03-④ "소진(exhaustion) 판정 … strategy 0 / risk 0"(`:242`) | grep 범위가 `strategy/`에 한정됨. `weapons/RF1_band_fade_scalp/detectors.py`·`weapons/BM2_vol_contraction_scalp/detectors.py`에 `exhaust*` 존재, `risk/`에도 3파일 | 부분 반증 — "시장 소진 판정" 의미로는 여전히 얇으나 **0건 단정은 성립 안 함** |

---

## 전수 인벤토리 표

### 횡단 · 00 수익 주장

| 계층 | # | 항목(원문 요지) | 분류 | 이미해소 | ReplayLab | 우선 | 근거 file:line |
|---|---|---|---|---|---|---|---|
| 횡단 | X1 | Enum 251중 70개(28%) `Enum.MEMBER` 사용 0 | 실측진단(과대) | 아니오 | 독립 | P3 | `SYSTEM_AUDIT.md:46-58` — 위 반증 3·4로 최소 9멤버가 오탐. 재계수 필요 |
| 횡단 | X2 | 스키마만 있고 0행 6테이블 | 혼재 | 아니오 | 부분흡수 | — | `:61-68`. intents=정상(반증5) · reverse 2종=제거확정 · graduation/calibration 3종=X4 |
| 횡단 | X3 | 선언 목적(미국지수·매크로)이 무기층 미배선 | 미배선 | 아니오 | RL-선행 | P1 | `weapons/` 96파일 `macro|us_index|spx|nasdaq|vix|dxy` 대소문자무시 **0건**(실측) · `strategy/models.py:44` 정의만 · 관리층은 소비(`macro_favorable_hold` 1,047건) |
| 00 | X4 | 수익 주장 부재 → 확정("진입 1건이 왕복 0.10R 초과 순익") | 해소(문서) | 예 | — | — | `SYSTEM_AUDIT.md:110-115` 대표님 07-29 확정 |
| 00 | X5 | 기대값 −0.122R · 수수료가 총손실의 71% · 포획률 39% | 실측진단 | 아니오 | **흡수** | — | `:94-108`. RL의 economics 리포트(REPLAY_LAB §7.2)가 이 측정을 상시화 |

### 01 관측

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 01-1 | `Timeframe.M30/D1/W1/MO1` 생산 0 — 일·주·월봉 부재 | 미배선 | 아니오 | RL-선행 | **P1** | `observe/capture.py`는 M1/M15/H1만(`:244,263,270`) · `observe/models.py:48-52` 초수 맵만 · `levels/query.py:98` MO1 분기 |
| 01-2 | 판단 실사용 최장 지평 2일(H1 50봉) | 결함(귀결) | 아니오 | RL-선행 | **P1** | `SYSTEM_AUDIT.md:144` · 01-1과 같은 뿌리 |
| 01-3 | 크립토 세션(아시아/런던/뉴욕) 개념 없음 | 없음 | 아니오 | 독립 | P3 | `:145` — `us_session.py`는 미국 증시용 |
| 01-4 | 심볼 간 관계(BTC 주도·상대강도) 없음 | 없음→설계확정 | 아니오 | RL-선행 | **P1** | `relative_strength|rs_role|rs_score|cross_symbol` src **0건**(실측). 설계는 `:1574-1588` 01.5 RS 계층으로 확정 |
| 01-5 | 매 tick 전 구조 재계산(TF별 갱신주기 없음) | 결함(성능) | 아니오 | 독립 | P2 | `app/scan.py:785` `build_level_book` · 처방 `:154-158` |
| 01-6 | 관측이 해석 소유 — `MarketRegime`에 **방향 축 없음**(ADX+Hurst) | 결함 | 아니오 | RL-선행 | **P1** | `:151-152` · 03-⑤b와 동일 뿌리(07-28 BNB 숏 사고) |

### 02 지도(levels)

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 02-1 | `LevelKind.SESSION/ROUND/AVWAP/PROJECTED_LIQUIDATION` 생산 0 | 미배선 | 아니오 | RL-선행 | P1 | `00_auto_trade` 전수(src+tests) **0건**(실측) |
| 02-2 | `Level`에 state(active/broken/invalidated) 없음 | 없음 | 아니오 | 독립 | P2 | `levels/models.py:101-113` 필드 전수 — state 없음 |
| 02-3 | 레벨 **결과 이력**(도달 시 반응/관통/R) 없음 | 없음 | 아니오 | **흡수** | P1 | `:193` · 재료 실재(스냅샷 28,277행 + 1분봉 5년) → RL coverage 모드가 산출 |
| 02-4 | 겹침 레벨 병합 없음 | 없음→대표님 확정(느슨 병합) | 아니오 | 독립 | P2 | `:194` |
| 02-5 | `_level_id`에 **가격 포함** → 전적 대상이 매 tick 바뀜 | **결함** | 아니오 | 독립 | **P1** | `levels/book.py:36-39` `payload = f"{symbol}|{timeframe}|{kind.value}|{price:.12g}"` — 실코드 확인 |
| 02-6 | 레벨 가중치를 유지율이 아니라 **반응×유지**로 | 결함(정책) | 아니오 | RL-선행 | **P1** | `:1604-1614` 실측 4,148건 |

### 03 전략(무기)

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 03-1 | `AnchorKind` 5종(BOOK_GAP·WAVE·SESSION_RANGE·CHANNEL·EVENT_REFERENCE) 소비 0 | 미배선 | 아니오 | RL-선행 | P2 | `00_auto_trade` 전수 **0건**(실측). 02-1과 쌍 |
| 03-2 | `EvidenceGroup.CROSS_ASSET_MACRO` 소비 0 (=X3) | 미배선 | 아니오 | RL-선행 | **P1** | `strategy/models.py:44` 정의뿐 |
| 03-3 | **점수 임계(req) 판정 없음** — 계산·기록만 하고 버림 | **결함**(단, 아래 유의) | 아니오 | RL-선행 | **P1** | `strategy/confluence.py:135-155` — `scores` 계산 후 `missing = spec.required_evidence - frozenset(scores)`(존재여부만), `disposition = ABSTAIN if disqualifiers else CANDIDATE`. **유의: `PLAN.md:36` 구조확정5가 "연속 점수로 진입 차단 금지"를 명시** → 결함이 아니라 **설계선택일 가능성** — R3에서 대표님 판정 필요 |
| 03-4 | 상위 TF 정렬 게이트 0건 | 없음 | 아니오 | RL-선행 | **P1** | `weapons/L1_fvg_reclaim_day/` `ema|htf|align` **0건**(실측) |
| 03-5 | C1·C2 무기 캔들 요구 선언 자체 없음 | 결함 | 아니오 | 독립 | P2 | `:242` (미재검증 — inspected scope: 감사 원문) |
| 03-6 | 증거그룹 6종 중 2~3종만 가동 · **3그룹 합류 0건** | 실측진단 | 아니오 | **흡수** | — | `:246-253` |
| 03-7 | 방향 없는 레짐 + 양방향 + HTF 미정렬 → 상승추세에 "추세지속 숏" 무저항 발화 | **결함** | 아니오 | RL-선행 | **P1** | `weapons/L1_fvg_reclaim_day/manifest.py:22` `allowed_regimes={TREND, TRANSITION}` + 03-4 |
| 03-8 | 2차 진입이 전수 범용 `ladder_add_rung`("닿으면 추가", 판단 없음) | **결함** | 아니오 | RL-선행 | **P1** | `:1409-1416` 전수 실측 910건 · 성적 `:1418-1430` |

### 04 시나리오

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 04-1 | `EdgeEstimate` "진입 경로 소비 0" | **감사 자체 정정** — 06이 소비 | — | — | — | `:359` 정정. 실제 잠금 = 09-1 |
| 04-2 | `OpportunityArbiter`(200줄) 프로덕션 호출자 0 | **미배선** | 아니오 | 독립 | P2 | `scenario/arbiter.py:75` · `app/` 전수 grep 0 · `risk/edge_policy.py:9`는 타입만 import |
| 04-3 | `FeasibilityQuality.DEGRADED` 미사용(UNUSABLE은 사용) | 미배선 | 아니오 | 독립 | P3 | `scenario/feasibility_builder.py:108`은 UNUSABLE만 |
| 04-4 | bijection(무기1=시나리오1) → 돌파/리테스트/가짜돌파 분기 표현 불가 | 설계선택(재검토 대상) | 아니오 | RL-선행 | P1 | `:277` · 07-28 BNB 569구간 숏 74건·돌파 0건 |
| 04-5 | **진입가~무효화선 거리 하한 없음**(앵커 폭만 검사) | **결함** | 아니오 | 독립 | **P1** | `:278` — `fvg_anchor_width_below_noise`는 검사 대상이 다름. §15 발견2(R폭 0.4% 미만이 손실의 75%)가 같은 병 |
| 04-6 | 동일 셋업이 매 tick 새 시나리오(active 122건) | **결함** | 아니오 | 독립 | **P1** | `infra/scenario_store.py:646-652` 코드 자백: *"scenario_id embeds frame_id … accumulates a distinct row"* |
| 04-7 | 최대 기각 사유가 자기 데이터 신선도 요구(RF3 4,166건 = 자기 평가의 49.3%) | **결함** | 아니오 | 독립 | **P1** | `weapons/RF3_crowd_fade_scalp/manifest.py:39` `max_event_age_seconds=600.0` vs taker 갱신 295.7초 |

### 05 진입

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 05-1 | `intents` 0행 = "의도 원장 부재" | **반증**(outbox 정상) | — | — | — | `scenario_store.py:626,906,992` |
| 05-2 | **post-intent FSM 생산자 0** — `approved`/`working`/`filled`/`risk_denied` 등 11상태 0건인데 체결은 남 | **미배선** | 아니오 | 독립 | **P2** | 전이표 `entry/lifecycle.py:100-115` 실재 · `EntryEventType.` 생산자 전수 = `entry/watcher.py:132,189,240,248,279`(EXPIRED/INVALIDATED/APPROACHED/ARMED/INTENT_EMITTED) + `app/manage_execution.py:3840`(INVALIDATED)뿐 → **RISK_APPROVED~FILLED 생산자 0** |
| 05-3 | 무장~체결 사이 재확인 없음 | 없음 | 아니오 | 독립 | **P1** | 05-4와 동일 뿌리 |
| 05-4 | `mark_inside_band_evaluator` = 부등식 1줄, **방향조차 안 봄** | **결함** | 아니오 | 독립 | **P1** | `entry/trigger.py:93-107` — `:96 del side`, `:105 inside = leg.band.low <= mark <= leg.band.high` |
| 05-5 | 재진입 쿨다운 미구현 | **설계선택(기각)** | — | — | — | 코드 자백 `infra/kill.py:358-363` · **대표님 07-29 "만들지 않는다"** `SYSTEM_AUDIT.md:1508` |
| 05-6 | `expired` 37% (max_wait 15분 만료) | 실측진단 | 아니오 | **흡수** | — | `:331` |
| 05-7 | `LegState.PROTECTIVE_RECONCILE_REQUIRED` 미사용 | 미배선 | 아니오 | 독립 | P3 | `:315` |

### 06 리스크

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 06-1 | 기대값 게이트가 `edge.graduated` 조건부라 **구조적 발동 불가** | 미배선(생산자 1개) | 아니오 | **흡수**(RL이 5년 셀 채움) | **P2** | `:366-372` + 09-1의 실제 뿌리 |
| 06-2 | 자리 품질 항목 없음(03이 임계를 안 두므로 시스템 전체에 품질 게이트 0) | 귀결 | 아니오 | RL-선행 | P1 | `:374-375` · 03-3과 같은 뿌리 |
| 06-3 | 승인율 1.8% · 거부의 87%가 용량 포화 | 실측진단 | 아니오 | **흡수** | — | `:379-389` |
| 06-4 | `liquidation_buffer_unavailable` 명명이 원인을 오도(실제=증거금 소진) | **결함(위생)** | 아니오 | 독립 | P3 | `risk/sizing.py:352,419,422` · `risk/management.py:438` |
| 06-5 | "적게·크게 vs 많이·작게" 정책 미결 | 해소(대표님 확정) | 예 | — | — | `:1204-1237` 3슬롯 50/25/25 · 1차40:2차60 |
| 06-6 | 2차 진입이 **R 예산 소진**으로 99.1% 거부(증거금 아님) | **결함** | 아니오 | RL-선행 | **P1** | `:1139-1168` 라이브 9,623건 전수 · `risk/sizing.py:250` · `risk/management.py:17-20` |
| 06-7 | `target_reward_under_fee_floor` 검사 대상이 *목표 보상*이지 *진입~무효화 거리* 아님 | 결함 | 아니오 | 독립 | P1 | `risk/engine.py:223` · `risk/management.py:307` — 게이트 실재 확인. 04-5와 동일 클래스 |

### 07 실행

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 07-1 | **`simulate_passive_fill`(399줄) 프로덕션 호출 0** — maker 경로 미배선 | **미배선** | 아니오 | RL-선행(미체결률 측정) | **P1** | `execute/queue_model.py:282` 정의 · 소비 = `execute/__init__.py:32,57` export + `tests/auto_trade/execute/test_passive_fill.py`뿐(전수 grep) |
| 07-2 | 전량 taker(maker 0건) — 왕복 0.10R→0.04R 산술 개선 여지 | 실측진단 | 아니오 | **흡수** | — | `:452-462` |
| 07-3 | 보호주문 체결 70건 `liquidity_role` 미기록 → 수수료 귀속 불완전 | **결함** | 아니오 | 독립 | **P2** | `execute/shadow.py:336,368`(Optional) vs `:555`·`app/entry_execution.py:969`·`manage_execution.py:4177,5732`는 `"taker"` 명시 → 보호경로만 누락 |
| 07-4 | 밴드 밖 체결 방지 재확인 없음 | 결함 | 아니오 | 독립 | **P1** | 05-4와 동일 뿌리 |
| 07-5 | `ProtectionEventKind._TERMINAL` 미사용 | 미배선 | 아니오 | 독립 | P3 | src 전수 0건(실측) |

### 08 관리

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 08-1 | 미발화 4종(`tp1_reached`·`breakeven_earned`·`target_zone_reached`·`pyramid_proof_ready`) 0건 | **실측진단(미배선 아님)** | 아니오 | **흡수** | — | 생산자 전부 실재: `manage/classifier.py:157` · `manage/soft_facts.py:313` · `manage/zone_facts.py:40` · `manage/adds.py:1002`. §15 발견1이 원인 확정("목표까지 안 간다") |
| 08-2 | `reversal_evidence` 0건 + `reverse.py`(1,174)+`reverse_store.py`(611) 죽은 1,785줄 | **설계선택(대표님 기각) → 제거 대상** | 아니오(파일 실재) | 독립 | **P3** | `manage/reverse.py`·`infra/reverse_store.py` 실존 · 발화 조건 문서화 `manage/flow_facts.py:48` · 기각 `SYSTEM_AUDIT.md:1490-1515` · 결합 2파일(`app/entry_execution.py`·`app/bootstrap.py`) |
| 08-3 | `manage/llm.py` 제안 **생산자 없음**(clamp 코어만) | **미배선** | 아니오(08-01 세션도 이월) | 독립 | P2 | `clamp_management_proposal` 소비자 = `manage/__init__.py`+`manage/llm.py`뿐(전수) · 08-01 세션 §남은큐5가 P2 큐로 명시 이관 |
| 08-4 | 미발화 상황 8종·ManageAction 4종 | 혼재 | 아니오 | **흡수** | P3 | `:499-503` — 안전계열 4종은 **안 나는 게 정상**(제거 금지) |
| 08-5 | **스타일 승격(단타→스윙) 기구 없음** — 진입 전 확정 후 불변 | 없음 | 아니오 | RL-선행 | P2 | `scenario/models.py:152 determine_exit_style` · manage 전수에 promote 기구 0(실측) |
| 08-6 | 관리 복잡성이 1년 백테스트에서 예외 없이 손해(−40.6%/−66.8%) | 실측진단 | 아니오 | **흡수** | — | `:523-533`. 단 §15 발견1이 "조기컷이 주범 아님"으로 부분 반증 |

### 09 학습

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 09-1 | 졸업 이중잠금(record-only + 표본부족) → 06 기대값 게이트 영구 잠금 | **미배선(생산자 1개)** — 원문 "스위치 부재"는 반증 | 아니오 | **흡수** | **P2** | `learn/calibration.py:828 record_monotonicity_verification` 프로덕션 호출자 0(tests 17건뿐) · 상태기계는 배선됨 `:1027,:813,:894` · `:1406 graduated=True` 경로 실재 |
| 09-2 | `graduation_proposals`·`calibration_transitions`·`calibration_monotonicity` 0행 | 09-1의 귀결 | 아니오 | **흡수** | — | 동상 |
| 09-3 | `AcceptanceDisposition` 소비자 0(정의 자리) | 미배선 | **부분**(내부 3결함은 08-01 봉합, 소비자 배선은 이월) | 독립 | P2 | `session_20260801_gap_fixes_and_desktop_app.md:11-13,57` |
| 09-4 | 승인 CLI(졸업 후보 human-in-the-loop) 부재 | 없음 | 아니오 | 독립 | P2 | `:876-878` B-3 채택 · 대표님 확정 `:1680` |
| 09-5 | **기준(criterion) 채점 없음** — 매매 결과는 채점하나 "그린 기준"은 채점 안 함 | 없음 | 아니오 | **흡수** | **P1** | `:596-599` — 재료 실재(스냅샷 28,277 + 1분봉 5년) |
| 09-6 | 셀 4차원(전략×regime×side×style) → 표본 최대 27/100 | 실측진단 | 아니오 | **흡수** | — | `:583-591` · regime 축 제거 후보 `:882-891`(단 조기컷 오염) |
| 09-7 | holdout 원장 InMemory 단독 | **해소** | **예** | — | — | `SqliteTrialLedger`(`learn/trials.py`) + 재시작 테스트, `session_20260801…:14` |

### 10 인프라 · app

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| 10-1 | `reverse_store.py` 611줄·0행 | 설계선택(제거 확정) | 아니오 | 독립 | P3 | 08-2와 동일 |
| 10-2 | `RecoveryAction`/`RecoveryState`/`RuntimePhase`/`WorkerState` 미사용 | **반증(기각)** | — | — | — | `infra/recovery.py:69,89` · `app/runtime.py:76,81,161` · `app/supervisor.py:79-205` |
| 10-3 | 거부 사유 명명 규율 비일관 | 결함(위생) | 아니오 | 독립 | P3 | 06-4와 동일 |
| app-1 | scan 30s가 시나리오 중복 속도 결정(원인은 주기 아닌 `frame_id`) | 실측진단 | 아니오 | 독립 | — | `:704` · 04-6이 근본 |
| app-2 | `venue_bracket` exchangeInfo 실패 시 보수 폴백 | 설계선택 | — | — | — | `:706` |

### CODEX PROBLEM-00-01~05

| # | 항목 | 분류 | 이미해소 | ReplayLab | 우선 | 근거 |
|---|---|---|---|---|---|---|
| P00-1 | "비즈니스 로직 0" 문구가 횡단 책임을 숨김 | 설계선택(문서 계약 오류) | **부분**(DECIDED-00-01·02가 재정의) | 독립 | P3 | `CODEX_SYSTEM_DESIGN.md:416-423` → 처방 `:457-475` |
| P00-2 | 거대 실행 파일이 계약 경계를 지움(`manage_execution.py` ~5,859줄) | 결함(구조·latent) | 아니오 | 독립 | P2 | `:425-437` · 규모 `SYSTEM_AUDIT.md:670` |
| P00-3 | runtime health와 trading authority 미합성(단일 reducer 부재) | 미배선 | **부분**(08-01 `AppHealth.loops` 추가) | 독립 | **P2** | `:439-442` · 현행 `app/types.py:115-121` = phase/mode/stop_reason/loops만(kill_state·data_state 없음) |
| P00-4 | 런타임 증거에 **code identity 없음**(git SHA·digest) | 미배선 | 아니오 | 독립 | **P2** | `:444-447` · `infra/health.py`에 `git_sha\|code_digest\|dirty\|build_id` **0건**(실측). FACT-00-03(구코드 PID 사고)이 실피해 |
| P00-5 | shutdown ↔ SQLite writer 경합이 운영 계약으로 안 닫힘 | 결함 | **부분**(scenario_store DB-lock 근본수정·reaper 2026-07-25) | 독립 | P2 | `:449-453` · sink 분리 설계 `SYSTEM_AUDIT.md:636` |

---

## 집계

| | 결함 | 미배선 | 설계선택 | 실측진단 | 반증/해소 |
|---|---|---|---|---|---|
| 건수 | 17 | 15 | 6 | 11 | 8 |

**이미 해소 = 4건**(09-7 holdout durable · 06-5 정책확정 · X4 수익주장확정 · loops escalation) + **부분 3건**(09-3 · P00-3 · P00-5). 08-01 두 세션의 수정 13+7건은 **체크박스 감사(§3 A~E)** 출처이고 SYSTEM_AUDIT과는 대부분 disjoint합니다 — 감사 목록은 사실상 미해소 상태입니다.

**ReplayLab 흡수 = 13건**(RL 구축만으로 해소) · **RL-선행 = 16건**(RL이 근거를 만든 뒤 독립 슬라이스 필요) · **독립 = 21건**.

---

## 독립 수정 필요분 우선순위 (수익 직결 > 무결성 > 위생)

**P1 — 수익 직결 (RL 없이도 지금 고칠 수 있는 것)**
1. **05-4/07-4 밴드 밖 체결 재확인 부재** — `entry/trigger.py:96 del side` + `:105` 부등식 1줄. 07-28 실체결이 자기 밴드 상단을 초과했고 아무도 안 막았음. 단일 파일·최소 수술.
2. **04-5/06-7 진입가~무효화선 거리 하한 부재** — §15 실측상 **손실의 75%가 R폭 0.4% 미만 구간**. 게이트는 있으나(`risk/engine.py:223`) 검사 대상이 다름. 임계값 자체는 RL-선행이지만 *게이트 축 신설*은 독립.
3. **04-6 `scenario_id` frame_id 임베드 → 중복 122건** — `infra/scenario_store.py:646-652`. `symbol_position_exists` 3,524건(거부 38%)의 뿌리.
4. **04-7 RF3 신선도 요구 미스매치** — `weapons/RF3_crowd_fade_scalp/manifest.py:39` 600s vs 실제 295.7s 갱신. 한 무기가 자기 평가의 49.3%를 자폭.
5. **02-5 `_level_id`에 가격 포함** — `levels/book.py:36-39`. 레벨 전적(02-3)을 붙일 대상이 매 tick 바뀌므로 **02-3 RL 측정의 선행조건**.
6. **07-1 maker 경로 배선** — 399줄 완성품 호출 0. 미체결률만 RL-선행, 배선 자체는 독립.

**P2 — 무결성**

7. **P00-4 code identity** — `infra/health.py`에 git SHA·config digest 부재. FACT-00-03(구코드 PID로 낸 DB 성과)이 이미 실피해를 냈고, **RL 리포트의 `code_digest` 재현성 계약(REPLAY_LAB §1.2)이 이걸 요구**하므로 R1 선행에 가깝습니다.
8. **09-1 `record_monotonicity_verification` 호출자 배선** — 06의 핵심 안전장치가 꺼진 채 운행 중. 위 반증대로 **생산자 1개**면 켜집니다(+09-4 승인 CLI).
9. **05-2 post-intent FSM 생산자** — `RISK_APPROVED~FILLED` 생산자 0. 복기 재료 및 RL funnel 리포트(§7.1 "risk allowed/denied → fill/partial/miss")의 라이브 대응물.
10. **07-3 보호주문 `liquidity_role` 미기록** — 수수료 귀속이 71% 손실 분석의 입력인데 70건이 공란.
11. **P00-3 단일 health reducer** · **06-6 R 예산 40/60 분할** · **08-5 스타일 승격** · **04-2 `OpportunityArbiter` 배선/처분**.

**P3 — 위생**

12. **08-2/10-1 reverse 1,785줄 제거**(대표님 기각 확정, 결합 2파일, 원장 0행 → 데이터 손실 0) · **06-4/10-3 거부 사유 명명 교정** · **07-5/05-7/04-3 미사용 enum 처분** · **P00-1 문구 정정** · **X1 Enum 미사용 재계수**(현 28%는 오탐 포함).

---

## 부재 주장 검증 (2각도 이상 + 탐색 범위)

| 주장 | 각도 1 | 각도 2 | 범위 |
|---|---|---|---|
| RS 계층 부재 | `relative_strength\|rs_role\|rs_score\|cross_symbol` = 0 | 설계 문서만 존재(`SYSTEM_AUDIT.md:1574`) | `00_auto_trade/src` 전체 |
| 무기층 매크로 소비 0 | `macro\|us_index\|spx\|nasdaq\|vix\|dxy` 대소문자무시 0 | `EvidenceGroup.CROSS_ASSET_MACRO` = 정의 1줄 | `weapons/` 96파일 + `00_auto_trade` 전체 |
| `simulate_passive_fill` 호출 0 | 심볼 전수 grep(레포 전체) | 소비처 = `__init__` export 2 + 테스트 2 + 문서 | 레포 전체 |
| `OpportunityArbiter` 호출 0 | 클래스명 레포 전수 | `app/` 폴더 `arbiter\|arbitrate` 0 | 레포 전체 + `app/` |
| post-intent FSM 생산자 0 | `EntryEventType\.` (lifecycle.py 제외) | 전이표 정의는 실재(`entry/lifecycle.py:100-115`) | `00_auto_trade/src` |
| `record_monotonicity_verification` 프로덕션 호출자 0 | 레포 전수 grep | 호출 = tests 17 + 주석 2 + 정의 1 | 레포 전체 |
| D1/W1 캔들 생산 0 | `Timeframe.(D1\|W1\|MO1\|M30)` = 4건(초수맵·MO1 분기) | `observe/capture.py`는 M1/M15/H1만 | `00_auto_trade` |

**미검증(inspected scope 밖):** DB 실행수(0행 주장 전부 — read-only라 sqlite 미조회, 감사 원문 수치 인용) · 03-5(C1/C2 캔들 요구) · 실가동 프로세스 상태 · `pipeline/results/session_*` 전수(08-01 2건만 대조).

**분류 신뢰도 유의:** 저는 breadth 매핑이며 S0/S1 적대 검수가 아닙니다. 특히 **03-3(점수 임계)** 는 `PLAN.md:36` 구조확정 5("연속 점수로 진입 차단 금지 — 검열 방지")와 정면 충돌하므로, 감사의 "결함" 라벨을 그대로 채택하면 확정된 설계 원칙을 뒤집게 됩니다 — R3에서 대표님 판정 대상으로 올리시길 권합니다.