---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, gpt, fast_ab, scenario_intelligence, lab-results]
---

# 05 · 주말(2026-09-19~22) GPT 작업물 실체와 LAB 측정 원문

> 조사 = research/research-lead(opus) 읽기 전용(cargo·pytest·replay 실행 0). 범위: `research/lab/`(LAB_PM_CHARTER·README_V2·_coord·BT01·target_playbooks_v1·fast_engine), `pipeline/results/session_20260916_*`(11건), `crypto-scenario-v1/`(SCENARIO_BRANCH.md·scenario_intelligence/·research/fast_ab/), `PLAN.md`·`01_flow_V3/PLAN.md`.
> 결론: 주말 산출물 = 설계 문서 3 + **관문형** scenario_intelligence + fast_ab(A_pullback parity). 월·주·일 → 4H → 1H 4시나리오 → 하위봉 발화의 **생성형 경로는 어디에도 없다**. 측정된 수익은 전부 09-16~17 LAB 산출물이고 **비용 후 음수**.

## A. 산출물 목록
| 경로 | 날짜 | 성격 | 핵심 |
|---|---|---|---|
| `gpt/SCENARIO_FIRST_MASTER_SPEC.md`(루트 → `gpt/` 이동) | §20~31 = 09-22~23 | 설계 + 구현 기록 | 사실→해석→경쟁 시나리오→전략 선택, SCOUT/CONFIRMATION/CONVICTION, A/B(심볼별 $10k / 공유 $40k), §21~31 Rust 이식 기록 |
| `gpt/CRYPTO_FINAL_DESIGN_VNEXT.md`(루트 → `gpt/` 이동) | 09-23 | 설계 | Rust 단독 소유, 전략 패키지 TOML, 캠페인 출력 7종(:876-883), 3-arm 체결(:933-937), PLATFORM-100 |
| `gpt/CLAUDE_READ_SCENARIO_FIRST.md`(루트 → `gpt/` 이동) | 09-23 | 검토 요청 | 질문 12(:37-48), 출력 P0/P1/P2/R |
| `crypto-scenario-v1/SCENARIO_BRANCH.md` | §11 = 09-21 | 설계·상태 | 시나리오→FamilyId 연결표(:65-69), 단계 비중 20/30/50(:75-80), Python 재생이 느려 장기 A/B 불가(:238-241) |
| `crypto-scenario-v1/.../scenario_intelligence/*.py` | 주말 | 구현(가동 경로 연결) | 아래 C |
| `crypto-scenario-v1/research/fast_ab/`(Rust) | 09-22~23 | 구현(부분) | 아래 C |
| (주말 전) `research/lab/backtest/target_playbooks_v1/` | 09-16~17 | 구현+측정 | 플레이북 11종, 트랜치 관리, A 롱 BTC 5년(E) |
| (주말 전) `research/lab/backtest/BT01_.../runner.py` | 미확인 | 구현만 | B0~B8 변형기, 실행 결과 미발견 |
| (주말 전) `GPTfeedback/0916_*.md`, `BT01_*_5y.md` | 09-16 | 설계 | 0916:8에 "1D 구조 → 4H 시나리오 → 1H 기회 지도 → 15m 셋업 → 5m 트리거" |
| `research/lab/_coord/` | 09-16 | 연구 작업 관리(66 tests) | 설계 판단과 무관 |
| `research/lab/backtest/fast_engine/` | 미확인 | e0.py = PB01/E0 체결 빠른 버전 | — |
| `pipeline/results/session_20260916_*` 11건 | 09-16 | 측정·인프라 수정 | 미래데이터 누수 등 수정(R6 F1/F2/F3), golden v2, 5년 측정 |

## B. target_playbooks_v1 / BT01 규칙과 측정
- 플레이북(`catalog.py:17-35`): PB01 TREND→PULLBACK→LOW_CONFIRMED→RESUME · PB02 COMPRESSION→BREAK→ACCEPT→RETEST · PB03 SWEEP→RECLAIM→LOCAL_CONFIRM(구조 청산) · PB04 BALANCE→EDGE_TOUCH→RECLAIM(박스, 추가 금지) · PB05 OLD_BREAK→OPPOSITE_ACCEPT→RETEST · PB06 EVENT→POST_EVENT_BAR→DIRECTION_ACCEPT · A COMPRESSION→BREAK→ACCEPT→FIRST_RETEST(=저항 돌파) · B OUTSIDE_BREAK→BREAK_FAILED→RECLAIM→FAILED_RETEST(=돌파 실패) · C/D DATA_UNAVAILABLE · E OVERHEAT→OLD_BREAK→FIRST_BOUNCE→BOUNCE_FAILED(숏).
- 트랜치(`catalog.py:39-54` "Unverified research seeds"): 수량 = 위험 100 ÷ |진입−손절|, CORE/TACTICAL/EXPANSION 40/35/25(`simulator.py:75-89`); 불타기 = 최초 × 0.25, 최대 2(`catalog.py:48-49`), 조건 4개 전부(`management.py:82-99`: RESUME/RETEST_HOLD 또는 반대 전략 실패 순서·이익 중·보호선 유리·후퇴 없음, TIGHTEN과 ADD 동시); 재진입 최대 1; 목표 도달 시 TACTICAL 감축 + 조건부 TIGHTEN+EXTEND(`management.py:66-78`), PB03·PB04·B는 전량.
- 발화(`activation.py:51-57`, `timeframes.py:15-16`): 15m 셋업 → 30분 안 5m 트리거. 1H/4H는 준비 여부·목표 저항 위치에만 사용(direction 소비 없음 `activation.py:58-79`). 목표 거리 ≤ 왕복 비용이면 거절(`:69-72`).
- BT01 runner: Kraken XBTUSD 15m 2020~2024, 수수료 5bps + 슬리피지 2bps(:7-9). **B1 = B0, B4 = B3, B7 = B8 코드 동일**(:84,:103,:152), 무효화 고정 ±3%(:89), 목표 = ±2×(2 ATR)(:96). 실행 결과 미발견(범위 `pipeline/results/bt01*`, `research/lab/results`).

## C. scenario_intelligence (crypto-scenario-v1) — 관문형
- `gate_opinion`(`engine.py:544-580`)은 기존 후보를 ABSTAIN으로만 바꾼다. 호출 = `scan_loop.py:1858-1862`, 각 무기가 판단을 낸 **뒤**.
- `entry_stages`(20/30/50, `engine.py:58-103`)를 읽는 곳 없음(범위 `auto_trade/` 전체, 검색어 `entry_stages|allocation_fraction|best_for(`).
- `bootstrap.py:1465-1481` 보정표 없으면 OBSERVE_ONLY(게이트 무효, `engine.py:555-556`). EVIDENCE_GATE_EXPERIMENTAL은 테스트만(`tests/.../test_engine.py:33`). 보정표 파일 미발견.
- 모델(`models.py`): 종류 CONTINUATION/REVERSAL/BREAKOUT/BREAKDOWN/RANGE(:42-47), 상태 WATCH/QUALIFIED/ARMED/INVALID(:50-54), `ScenarioFacts`(:75-89), `MarketInterpretation`(:110-122 방향·성숙도 EARLY/MID/LATE/EXHAUSTION·강도·건강도·전환 위험·여유·근거), `LivingScenario`(:151-167).
- 임계값(`config.py:22-33`, 전부 unverified): trend_deadband 0.015 · near_structure_pct 0.012 · full_room_pct 0.05 · minimum_gate_score 0.55 · reversal_qualify_hazard 0.52 · exhaustion_hazard 0.72 · 보정 최소 표본 50 / 지평 14,400s(`calibration.py:96-99`).
- TF: 해석 최대 **4H**(macro 4H 0.58/1H 0.32/15m 0.10, local 1H/15m/5m, flow 15m/5m, `adapter.py:17-19`). 1d·1w는 enum에만, 월봉 없음. 무효화·목표 = 최근접 지지·저항 중간값(`engine.py:509-522`, `adapter.py:110-134`).
- Rust fast_ab: `scenario.rs`(해석, 동일 임계 :37) · `sim.rs:4-9`(A/B 카운터) · `roster.rs`(19무기) · `pullback.rs`(A_pullback 술어) · `materializer.rs`(앵커·목표·구조 손절). A_pullback 탐지 parity 100%(비추세 158/158, 추세 22/22, SPEC :531-536,:560-564). 전체 생애주기·회계 미이식. "divergence count는 경제 A/B 결과로 사용 금지"(:391-392).

## D. 4시나리오 구상과의 관계
재사용: `ScenarioEngine`(`scenarios.py:27-81` 사건 순서 검사·미래 사건 거절·만료) · `TargetManager`/`management_feed.py:77-139` · 5m→15m/1h/4h/1d 재합성기(mismatch 0)와 확정 피벗 보호선(`timeframes.py:137-148`) · 끝물 롱/바닥 숏 차단 로직·보정표 틀(`calibration.py`) · 0916 GPT의 1D→4H→1H→15m→5m 구조.
충돌·공백: 생성형 경로 없음 · 월·주·일 지도 없음 · 1m 발화·호가 지정가 없음(LAB은 다음 봉 시가 + 슬리피지, README :38-39) · A 압축 조건 "32봉 고저폭 ≤ 10 ATR"(`price_events.py:17,67`)로 거의 항상 참(5년 사건 13,613·셋업 646) · 단계 비중 3종 공존(20/30/50 vs 40/35/25 vs PB01 BUILD/PYRAMID).

## E. 측정 원문
1. **target A 롱, BTCUSDT 현물 2020-01-01~2025-01-01**(`research/lab/results/compact_A_BTC_5Y_final/summary.json`): `"closed_campaigns": 194`, `"campaign_profit_factor": 0.5476545625792144`, `"profit_factor_tranche_diagnostic": 0.603105902712922`, `"terminal_equity": 8586.539762687158`(초기 10000), `"max_drawdown_close_to_close": 0.1656839881207709`, `"fees": 729.4211186855467`; 퍼널 `"setups": 646, "activated": 207, "target_distance_below_cost": 117, "expired_or_invalid": 322`; `management_TARGET_REACHED 196, RESUME 190, RETEST_HOLD 4`; effects ADD 113(FAILED_OPPOSITION_SEQUENCE 2)·EXTEND 18·REENTER 0. 펀딩·증거금·청산 미반영. 2023-01~02 구간: 캠페인 8, PF 0.9411931927846359, 자산 9988.862629609328.
2. **PB01/E0 롱, Kraken BTC 15m 2020~2024**(`session_20260916T154512Z_lab_5y_actual.md:7-10`): "종료 거래 1362건", "비용 차감 승률: 30.9838%; 순손익 PF: 0.638584", "고정 1 BTC 모형 합산 순손익: -116438.299449 USD". 매년 음수.
3. **CORE_BO50 4H 롱 V5.1**(`CORE_BO50_.../REPORT.md:16`): "71거래, 최종 2.0928배, CAGR 16.25%, MDD 38.97%", "마지막 TEST 0.9463배" — 진입 수수료·슬리피지·펀딩 없음, 재검증 없음.
4. **A_pullback 탈락 사유**(SPEC :596-601): 30틱 63건 중 scenario_materialized 14 / structure_conflict:no_room 29 / opinion_anchor_ambiguous 12 / pullback_geometry_incomplete 6 / structural_stop:stop_beyond_reach 2.
5. **A5 하루 재생**(a5_strategy_test :3,:12): NO_TRADES, regime_not_allowed 360, missing_required_evidence 218.
6. 알파 zoo 1단계: `INVALIDATED_BY_INFRA_ERRATUM` — 인용 금지(`lab_infra_erratum_fix.md:75-79`).

## F. 미확인
BT01 B0~B8 결과 · scenario A/B 장기 결과·보정표 · A 5년 트랜치별·ADD 증분 손익 · `FastPriceEvents` vs `PriceEvents` 의미 동일성(`shared_parity_clean_20260917.txt` "SHARED_PARITY True"만) · B 전략 숏 가능 여부·E 결과·PB01~05 5년 손익 · 미커밋 `integration/timeframes.py`·`storage/scenario_store.py` 내용 · 루트·01_flow_V3 PLAN에 scenario-first·target_playbooks·fast_ab ID 없음(가장 가까운 기존 ID = I03~I07, 전부 ⬜ — v3에서 이관).
