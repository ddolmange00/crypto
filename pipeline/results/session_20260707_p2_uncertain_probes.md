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
