# Session 2026-07-07 — P2 잔여 uncertain probe 5건 전건 확정 (P2→P6 루프 1회차)

> 방법: opus researcher 5기 병렬 read-only probe + Fable lead 판정. SYSTEM_FLOW_MAP B-2 "Uncertain (a)~(e)" 전건 해소.
> 판정 기준 = `.claude/rules/review_stack.md` §3~4 (accepted/rejected/uncertain × S0~S3). **S0 = 0건 유지.**

## 판정 요약

| # | 질문 | 판정 | 등급 | 후속 배정 |
|---|---|---|---|---|
| (a) | paper resting LIMIT fill 모델 | **TOUCH_FILL** (accepted) | S2 | P4 fill 정직화 |
| (b) | EV 게이트 funding drag | **NOT_REFLECTED** (accepted) | S3 defer | 보유시간 입력 신설 선결 — 스윙/추세 비중 확대 시 재개 |
| (c) | 멀티-TF HTF 1-shift lookahead | **lookahead 없음** (rejected as risk) | — (부수 S2 2건) | P4 (백테 scalp 저TF·_TF_MAP 슬롯) |
| (d) | LLM 뉴스 시점정합 (S0 후보) | **NO_LOOKAHEAD** (rejected as S0) | — (부수 S2 latent 1건) | P4 착수 시 news point-in-time 가드 의무 |
| (e) | binance_virtual 재시작 STOP/TP 재무장 | **재발주 없음 — PERSISTS_ON_EXCHANGE** (accepted) | GAP-B **S1**·GAP-A S2 | boot reconcile verify/re-arm 슬라이스 즉시 착수 |

## 핵심 증거 (file:line)

### (a) TOUCH_FILL — ladder leg2 한정
- `engine/execute/execution/paper_broker.py:505-508` — BUY `mark <= limit` / SELL `mark >= limit` (등호 포함 = touch).
- `:526` 체결가 = limit_price 고정(관통해도), `:535` slippage 0, 전량 체결(부분체결 모델 부재).
- 가격 소스 = monitor tick(기본 5s, `config/settings.py:113`) 스냅샷 last/mark 스칼라 — 캔들 wick 아님.
- **범위 한정**: post_only resting 생성 경로 = ladder leg2(`pending_maker_submit`)만. 1차 진입 미경유(주석 `:517-518` + `tests/test_paper_resting_limit.py:78-92` 확증). → 편향 = leg2 체결률 과대 → blended 평단·승률 낙관.

### (b) NOT_REFLECTED — fee 조차 EV 식 밖
- EV SSOT `engine/observe/analysis/entry_quality_score.py:124-133` `entry_ev = p×RR − (1−p)×loss_r` — fee·funding 항 없음.
- fee 는 별개 `engine/risk/risk/fee_edge_gate.py:110-112`(왕복 fee+슬리피지 breakeven WR) — funding 항 없음.
- funding_rate 소비 = 방향판정(thesis_builder:180 momentum·alt_gate:678)·universe 필터(universe_builder)·신호엔진 3종뿐. executor/seq/kelly/win_prior 전부 grep 0건.
- **선결 결함**: trade_style별 예상 보유시간 입력이 전 경로 부재 — funding drag = rate×보유주기수라 반영하려면 보유시간 소스 신설 필요. 스캘핑 지배 현 운영에서 S3 defer 판정.

### (c) lookahead 없음 — 4중 가드
- 데이터: `market_data.py:325-336` `_closed_candles` 가 `raw[:-1]` 로 미완봉 드롭(`CRYPTO_DROP_FORMING_BAR=1` 기본 ON, `:250-269`) — 전 TF `[-1]` = 닫힌 봉.
- 백테: `simulator.py:220` primary `i+1` 미참조 · `:229-236` HTF 닫힌봉만(`open+tf_delta <= ts`) · `data_loader.py:191-206` forming tail 드롭 · 청산검사 i+1 시작(`:876`).
- **부수 S2 (P4 입력)**: ① `simulator.py` `_build_snapshot` 이 candles_1m/3m/5m 미공급 → scalp 엔진 15m fallback 평가(백테-라이브 비동형) ② `simulator.py:87-96` `_TF_MAP` — primary_tf≠15m 이면 candles_1h 슬롯에 타 TF 적재 → L1 HTF 게이트 오판정 latent(운영 15m 이면 무해).

### (d) NO_LOOKAHEAD — forward-only 폐회로
- publish-ts 보존: `news_feed.py:60,106-121`(ISO-UTC 정규화, 수집시각 덮지 않음). social 경로는 미래-ts 차단도 있음(`social_monitor_client.py:137`).
- forward-only: 진입기록 `engine_profile.py:1208-1217` · 관리 LLM `orchestrator.py:724,999-1056`(N1 재사용, 추가 fetch 0) · 회고 `daily_retro_pack.py:260-263` "never backfilled" · 학습 재수집 grep 전체 0건.
- **부수 S2 latent (§3-J lock)**: `news_feed` 에 point-in-time(as_of) 가드 없음 + 항상 live fetch — 뉴스-aware 백테/replay 를 만들며 `snapshot.news` 를 live fetch 로 채우는 순간 S0 lookahead 승격. **P4/뉴스-aware replay 착수 시 as_of 필터 또는 코드 가드 선제 도입 의무.**

### (e) HYBRID + 재발주 없음
- 집행 = HYBRID: 진입 시 1회 거래소 algo STOP_MARKET/TP(`binance_virtual.py:1763-1798`, 기본 ON) + 소프트 폴링(`engine/manage/manage/position_monitor.py:362-369`).
- 재시작: `_reconcile_with_exchange`(`:1014-1110`)는 positionRisk+디스크 메타로 포지션·SL 좌표만 복구 — `place_protective_orders`/`list_open_algo_orders` 호출 전무(유일 소비자 = orphan 취소 `:2382`). 거래소 algo 주문은 서버측 잔존에 의존.
- **GAP-A (S2)**: native STOP = 진입시점 SL 고정 — ratchet/BE tighten 미반영. 재시작 창 동안 [ratcheted, original] 밴드 노출(bounded).
- **GAP-B (S1, 데모 한정)**: 진입 시 algo 발주 2회 재시도 실패 포지션(`:1810` ERROR)은 거래소측 STOP 자체가 없어 재시작 창 완전 무방비.
- 평시 verify/re-arm 도 부재(외부 취소/만료 감지 없음). **봉합 슬라이스**: boot reconcile 에 openAlgoOrders verify → 부재 시 디스크 SL(ratcheted 포함)로 재발주 — GAP-A/B 동시 해소. review_priority=broker_adapter → 구현 후 2-lens REFUTE.
- 미확정(실측 필요): demo-fapi algo 주문의 서버측 세션/시간 만료 여부.

## 남은 위험 요소
- Stage-2 실측(추세 WR 재측정→EV 문헌값 복귀)은 봇 paper 가동 표본 축적 대기 — 봇 가동 확인(2026-07-07 05:42 log).
- (b) funding drag 는 defer — 스윙/추세 비중 확대 또는 보유시간 입력 신설 시 재개 트리거 명시.

## 후속 구현 (동일 세션 — 루프 2~3회차)

### 슬라이스 1: boot STOP/TP verify/re-arm (probe-e GAP-A/B 봉합, opus coder)
- `binance_virtual.py` `_rearm_protective_orders_on_boot`/`_rearm_symbol_protection` 신설(additive) + `_reconcile_with_exchange` 말미 1줄. env=`CRYPTO_BOOT_PROTECTION_REARM_ENABLED`(기본 ON). 다중 STOP 엣지(검수 S2)는 전수 수집→최타이트 기준→전부 취소로 강화. 테스트 14건 신설.
### 슬라이스 2·3: P3-1 OrderRequest seam 태그 관통 (opus coder)
- `executor.py` 생성자에 `strategy_id`/`fire_mode` 주입(getattr 폴백 "") + `pending_maker_submit.py` leg2 carry. 거동보존(record-only) — 유일 거동 변화 = `strategy_max_concurrent` 캡 DORMANT→ACTIVE(현재 R_research cap=1 단독, 차단 방향=보수, lead 의도 승인). 테스트 4건+assertion 병기.
- defer 명시: MakerOrderRecord strategy_id 미영속(orphan adoption 경로) → S5 슬라이스에서 배선.

### 검수 (3채널)
- safety REFUTE(opus): S0=0. 라우팅 대칭·부팅 멱등 기각, 다중 STOP S2 accepted→강화 완료. latent: 향후 A/B/S/Z 에 max_concurrent 설정 시 즉시 실전 활성화됨(재검수 지점).
- quant REFUTE(opus): 6/6 반증 기각(부호·ε·정규화·파싱·순수성·테스트 실효 전부 수기 재계산 정합). S3 노트 2(trigger 파싱불가 시 missed-tighten fail-safe · fire_mode enum 미강제).
- indie(deepseek-r1, 모델독립): 전 findings rejected(분할 artifact·일반론·reduce_only=False 역제안 강기각).

### 완료 게이트
- `python3 -m pytest tests/ -q` → EXIT=0, 실패 마크 0 (6,029+ 전건 통과, coder 인용 "6029 passed in 71.93s").

## 루프 4~5회차 — P3-2(S5)·P4 Slice-1 + deep-review 라운드 (2026-07-07)

### 구현
- **P3-2 S5 by_strategy rollup**: strategy_id/fire_mode 를 trade_logger(모듈/인스턴스 양쪽)→reconstructor(CleanPosition/OpenPartialRealized)→data_rollup `by_strategy` 축(키 strategy|signal|direction)으로 관통. untagged("") 격리 버킷. TrendInitiation taxonomy 로스터+ENGINE_THESIS=BREAKOUT 등재(전략 소속은 성적표 데이터 선행 defer — R catchall 유지 lock 테스트).
- **P4 Slice-1 백테 패리티**: simulator 에 EV 게이트(`is_negative_ev`+`setup_win_prior` 결정론 — engine_health 디스크 미접촉, prior 검증=라이브 cohort 계약 준수) + `risk_engine.evaluate_order`(fresh, RiskContext=balance/open/mark/daily_pnl(KST)/consec). kill/funnel 모듈 전역 tmp 치환 양방향 격리.

### 검수 (3채널 — learning_loop 최중검수 규정)
- **deep-review(42 agents)**: confirmed 30 → 중복 정리 8뿌리, S0=0. 핵심 적중: ①by_strategy fill-artifact 미격리+docstring 허위 ②TrendInitiation BREAKOUT 등재가 HTF-veto 대상화(침묵 거동변화 — taxonomy 소비처만 검사하고 thesis 소비처 누락) ③백테 게이트-사이징 config 발산(CLI 노브 무력화·abs-notional 비대칭·심볼 대소문자 0-trade) ④격리 비재진입 latent ⑤사유 first-only 집계.
- **indie(deepseek-r1)**: 전 findings rejected(일반론·분할 artifact·defaultdict 오독 — 실코드 반증).
- **보완 전건 적용**: by_strategy=guarded 코호트(by_signal_direction 은 byte-identical 유지)·HTF 면제 `_HTF_VETO_EXCLUDE_ENGINES+=TrendInitiation`(Day5m 동일 원리, lead ground-truth)·게이트-사이징 동일 기준화+live abs-clamp 미러·심볼 upper 단일점·비재진입 락(fail-loud)·사유 전수 집계+CLI/JSON 노출·untagged sentinel 레지스트리 가드·테스트 보강(guard 혼재/e2e venue/HTF 면제/노브 실효/소문자/daily 브레이크/funnel write 격리/env pin).

### 완료 게이트
- learn 측 단일 런: EXIT=0, 6050 tests 실패 마커 0. P4 측 확정 런(scratchpad/p4_full_suite.log 09:24): 100% 완주 실패 마커 0.

### Backlog (pre-existing S3 — 이번 슬라이스 무관, 기록)
- rollup 자정-교차 shadow 청산/다운타임 일자 영구 누락(재계산 경로 없음) · signal.side 비정규값('LONG')시 사이징-주문방향 분열(현재 risk_engine SL 부호검증이 차단) · Kelly R-history blanket except 무로그 → base-size 강등 가능. + completeness: engine_name "" → revert prior silent 적용(백테 EV) · weapon_weights 라이브 store 백테 로드 seam(P4 Slice-3 검토) · 현행 un-gate env(0.505)에서 백테 EV 게이트 실효 낮음(의도된 임시상태와 정합).

## 루프 6회차 — P3-3(F9)·P5-1(F3) + 검수 라운드 (2026-07-07)

### 구현
- **F9 재검증 루프**: F9-a = liquidation_gate 신규 순수 helper `check_blended_addon_liquidation_buffer`(blended_avg_entry 재사용·보수 SL(long min/short max)·lev=max·min(단독,blended) append-only) 를 양 진입 evaluator 에 배선. F9-b = paper `simulate_resting_fills` fill 직전 + binance_virtual pending-maker lifecycle(45s) 주기 재검증 → 위반 시 취소(fail-open). env `CRYPTO_LEG2_REARM_REVALIDATION_ENABLED`(F9-b 만, 기본 ON).
- **P5-1 스레드 슈퍼바이저**: 워치독 60s(scan/monitor/reconcile/safety 4데몬), 사망 → ERROR+텔레그램+팩토리 재기동, crash-loop 가드(10분 3회→포기 경보 1회), shutdown 재확인(헛재기동 억제). env `CRYPTO_THREAD_SUPERVISOR_ENABLED`(기본 ON). 백스톱 채널 = 1h heartbeat.

### 검수 (F9 = Fable 상향 REFUTE + opus safety breadth + indie / P5-1 = safety breadth)
- **Fable quant REFUTE**: 반증 7종 전부 실패 — 청산가 닫힌형 재도출·보수성 증명(min SL·max lev 양방향 보수)·append-only·fail-open/closed 경계 전수. S0=0.
- **safety breadth(opus)**: S2 1건 accepted(shutdown race → 보완 완료) · S2 uncertain 1건(binance cancel 실패 시 leg2 체결 잔존 — 거래소 물리 한계, 문서화 accept) · S3(F9-a 롤백 플래그 부재) = P1 게이트 선례 정합으로 rejected.
- **indie**: accepted 0(mmr 심볼 정규화 힌트 → 실코드 3곳 전부 `.upper()` 확인 기각).
- **잔존 기록(S3)**: binance leg2 fill-race(사전취소 best-effort — 체결 개입 불가) · TOCTOU 1-tick(다음 tick parent_side_flip 커버) · 보수 SL over-block-only(안전 방향) · mmr tier-1 고정표의 add-on tier 진입 과소추정(pre-existing, buffer 1.5 흡수).

### 완료 게이트
- lead 최종 전체 pytest: **EXIT=0, F/E 마커 0**.

## 루프 7~8회차 — P5 완주 + P3-⑤ + P4-3a (2026-07-07)

- **P5-② rate governor**(`330edf7`) · **P3-⑤ DD peak 영속+taper**(`2f675b7` — Fable REFUTE 단위/경계/min 증명) · **P4-3a fill 정직화**(`203265c` — next-open·penetration 4방향 보수 검산) · **P5-④ funnel 상류 6지점**(`fc343fd`) · **P5-⑤ kill 과민 완화**(`6bac51a` — entry_only 공집합 의미론 lead 승인).
- **P5 캠페인 완주** — F3·F6·F7·F10 + 계약 명문화 전건 해소. 전 라운드 S0=0, 최종 전건 pytest PASS(6127), 봇 재기동 반영.
- 잔여 로드맵: P3-④(by_strategy 성적표 데이터 축적 대기)·P3-⑥ F4(다심볼 확장 트리거 defer) · P4 Slice-2(scenario 경유 — Fable 설계 필요)·Slice-3b(저TF 슬롯·_TF_MAP) · P6(F5 Protocol·F8 락 통합·F11 거대함수 — opportunistic).

## 루프 9회차 — P4 Slice-3b (2026-07-07)
- TF 필드 시맨틱 정합(candles_*=실 TF — L1 게이트 오판정 latent 뿌리 제거) + 저TF 네이티브 슬롯(기본 OFF byte-identical) + LTF 경계=bar close 승격(결정시점 패리티, lookahead 아님 — REFUTE 수기 재구성 검증) + 3m interval.
- 검수: lookahead REFUTE 전 벡터 기각·indie 클린. 기록(S3): byte-identical 테스트는 대수 동치로 성립(순환 지적 수용) · _FIELD_BARS 4h/1d 개수 라이브와 스왑(pre-existing) · candles tuple→list(무해).
- P4 잔여 = Slice-2(scenario 좌표 경유) 단독.

## 루프 10~11회차 — P4 완주 + P6 F8 재판정 (2026-07-07 종결)

- **P4 Slice-2**(`a07d13c`): scenario 좌표 경유 — `_next_state` 가 이미 순수함수라 리팩터 0으로 3핵심 SSOT 공유(옵션 b). 캔들 클록 계약·abort-first 투영 어댑터·fire 시 EV→alt→grade→risk 패리티. REFUTE accepted 2건(engine_health 디스크 read 시간누설 → p_win 주입 seam / alt_gate 누락) 즉시 봉합. S3 기록: zone-cooldown 미미러(관대)·1봉 granularity(보수)·직진입 byte-identical 은 대수 정합+테스트로 성립(git diff 최종대조는 순환성 지적 수용).
- **P6-3 F8**(`4a2358e`): 원 finding(락 통합) **재판정 기각** — 조사로 L1/L2 분리가 SL 무차단 의도설계(IMP-353/367)임을 확정, 통합=S1 재도입. 대체 해소 = 락 계층 SSOT 문서화 + leg2-orphan 방어 6개소 단일 helper 구조화(거동보존 증명). F5/F11 = 트리거-게이트 defer.
- **캠페인 최종 상태**: P0✅ P1✅ P2🔶(probe 완료·Stage-2 실측=표본 대기) P3🔶(①②③⑤✅·④데이터 대기·⑥defer) P4✅ P5✅ P6🔶(F8✅·F5/F11 트리거 대기). **전 검수 라운드 S0=0 유지. 최종 pytest 6164 전건 PASS(EXIT=0).**
