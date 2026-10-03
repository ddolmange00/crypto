# 진입 적중률 진단 (2026-09-30, 연구 정보 — 판정·파라미터 변경 아님)

## 목표
대표님 질문("무효화 구조에 손절을 걸어도 조기 손절이 나나, 분할진입해도 그런가, 본절이 너무 빠른가") → "진입 자리 적중률을 올리자"에 앞서, 손실이 어디서 생기는지 캠페인 단위로 실측한다. RESEARCH `RES-V3-01`(2021-08-01~2025-09-11), 기준 = R07-a #1, engine v8.

## 변경 파일 (미커밋)
- `rust/crypto-runtime/src/replay/kernel_stage/{account,lines}.rs`: 캠페인 줄에 진단 필드 `stages_filled` · `card`(진입 카드) · `trail`(주문·체결·보호·관리 전이) 추가. 판단 경로 변경 0. 4심볼 decision_hash가 커밋된 c90_02 실행과 동일(BTC 2ce06a2c… · ETH ec58aec4… · SOL af32ac4d… · XRP 25ef163a…).
- `scripts/research/entry_diag.py`: 캠페인 줄 + lake 1m → 캠페인별 진입 평단·E0·1R·T1_near 거리·보유 중 MFE/MAE·손절 경로·청산 뒤 경로, 시나리오 결과와 조인.
- `pipeline/results/session_20260930_entry_diag/scenario_manifest.json`: 같은 창의 시나리오 단계 재생(카드별 T1/E 선도달) 등록.
- 산출: `data/research_v3/studies/i33_ladder/diag_entry/`(`diag.parquet` 221행 · `diag_cards.parquet` 2,020행 · run_*.jsonl). 시나리오 원 출력 135MB는 결과표 추출 후 삭제.

## 결과 (R = 체결 수량 기준 |평단 − E0|)
1. **체결 선택 편향이 가장 크다.** TRIGGERED 뒤 결과가 난 카드 674장 중
   - 커널이 체결한 184장: T1 선도달 **30 %**, E 선도달 62 %
   - 체결되지 않은 490장: T1 선도달 **55 %**, E 선도달 31 %
   - SECONDARY: 체결 27 % vs 미체결 56 %. PRIMARY: 43 % vs 50 %.
   - 레벨·방향 판단 자체(전체 T1 선도달 48 %)보다, 확인 진입 지정가가 되돌림 때만 체결(TRADE_THROUGH)돼 **잘 가는 자리는 놓치고 되밀리는 자리만 잡는** 것이 적중률 30 %대의 주원인이다.
   - 주의: 미체결 카드 결과는 트리거 시점 가격 기준이다. 시장가 진입 시 평단이 E에서 멀어져 R 배수가 줄어든다.
2. **원래 구조 손절은 사냥당하지 않았다.** E0에서 손절된 98건: 손절 뒤 카드 지평 안 T1 도달 31 % vs 같은 거리 반대 방향 도달 27 %(대조) — 차이 없음. 72 %는 진입가를 다시 봤다. 진입 후 MFE 중앙값 0.37R.
3. **이익 반납이 크다.** 이긴 83건 평균 MFE 2.01R → 청산 0.83R. MFE ≥ 2R 34건(15 %), ≥ 3R 18건인데 이들의 청산 평균 1.12R. 손절선이 올라간 뒤 EMERGENCY 35건: MFE 평균 2.14R → 청산 0.46R.
4. **본절 조기 이동은 원인이 아니다.** 손절선은 구조 사건으로만 이동(`crypto-campaign/src/ratchet/mod.rs`), 시간·R·MFE 이동 없음.
5. 손익: 승 38 %, 평균 이익 +0.83R, 평균 손실 −0.80R → 기대값 약 −0.18R(수수료 전).
6. 특징별(작은 n, 다중비교 미보정 — 가설 재료만): 증거 2개 이상 카드(n 19~26) 승률 0.62; F 변형(RF-F 0.17, SB-F 0.27)·AGAINST·D1 source가 약함; SX-A·RANGE가 상대적으로 양호.

## 실행한 검증
- 4심볼 `replay --stage kernel --grid 1` 재실행: decision_hash 커밋본과 동일.
- `cargo test --release -p crypto-runtime --test kernel_stage`: 3 통과 · 1 실패 `same_manifest_twice_gives_identical_bytes_and_one_line_per_kst_midnight` — de83efba가 summary 뒤에 funnel 줄을 추가해 "마지막 줄 = summary" 단정이 깨진 기존 결함(이번 변경과 무관, 미수정).

## 남은 위험
- 결과를 본 뒤의 진입 규칙 변경은 EVID-00상 새 가설 등록 + VALIDATION 1회가 필요하다. 이 문서로 파라미터·격자를 바꾸지 않았다.
- TRADE_THROUGH 체결 arm은 보수적이다(터치 체결 제외). 실제 선택 편향 크기는 arm에 따라 다를 수 있다.
- 캠페인 18건은 시나리오 단계 카드와 card_id가 맞지 않았다(커널 쪽 카드 revision 차이 추정, 미확인).

---

# 2부 — 거래 빈도 · 커널 결함 수정 · 가설 101~103 (2026-09-30 오후, 대표님 "제안용 다음단계 진행해보자")

## 거래 빈도 (RESEARCH, 기준, 심볼당 약 4.1년)
- 보유 점유율 1.9 %(BTC 2.2 · ETH 1.8 · SOL 1.9 · XRP 0.8 %) — 오래 들고 있어서가 아니다.
- 퍼널(심볼당): 레벨 관측 약 7만 → NOT_ACTIVE 4.7만 · ROOM_FAIL 1.5만 · COST_FAIL 0.7만 → 카드 약 500 → TRIGGERED 약 170 → 체결 약 55(월 1.1건).
- R07-a 행 2(room_min_r 완화 0.6/0.8/1.0): 캠페인 221 → 349인데 손실 확대(Σ plan R −18.5 → −30.4). 같은 논리로 빈도만 늘리면 손실이 늘어난다.

## R07-a 격자 38행 (결과 열람, 선택 규칙 미적용 — 선택은 C90-03 절차)
- 38행 전부 Σ plan R < 0, 4심볼 합 자산 변화 < 0. 최소 손실 행 20(peg_cap 0.5, 153건, −545 USDT). 숫자 조정으로 부호가 바뀌는 행은 없다.

## 커널 결함 수정 — T 사건 방향 (S1급: 잘못된 방향 사건으로 보호선이 시장가 너머로 이동)
- 증상: 2022-09-06 BTC 롱, 가격 18,947(평단 18,995 아래, T1 19,508 미도달)에서 `T(Accept)` → `S_close` 19,458 · `E_rt` 19,386(시장가 위) → 다음 분 비상 청산.
- 원인: `LevelEvent`에 교차 방향이 없다. 진입 전부터 시작된 에피소드에서 T 구역이 **아래로** ACCEPT된 사건을 관리가 T1 ACCEPT로 읽었다(`kernel/campaign/manage/input.rs::read_t_event`).
- 규모(기준 221건): T(Accept) 36회 중 15회가 보호선 후보 ≥ 시장가(롱) → 15건 즉시 EMERGENCY.
- 수정: `crypto_campaign::manage::orient_t_event` — CLOSE_BREAK · ACCEPT는 sTF 종가가 T 너머(롱 > hi), RETEST_HOLD는 T 근단 너머(롱 > lo)일 때만 T 사건, 아니면 `None`. 시험 `break_type_t_event_needs_a_close_beyond_t_in_the_campaign_direction`(manage_grammar 14 통과).
- 영향: 기준 재실행(`diag_fix1`) 218건, 4심볼 합 −1,136 USDT(수정 전 −1,077). 버그의 즉시 청산이 우연히 이익을 확정한 경우가 있어 수정 후가 더 나은 것은 아니다. **R07-a 38행은 수정 전 커널로 돈 결과다** — 선택 전에 수정 커널로 재실행이 필요하다.

## 가설 사전 등록 (`config/v3/hypotheses.v1.json`, 2026-09-30, 결과 열람 전)
- 101 H-ENTRY-1 `exec.entry_price = TRIGGER_CLOSE`: SCOUT·CONFIRMATION을 구역 경계 대신 결정 시점 1m 종가(≤ p*)에 post-only로 건다(D-31 taker 0 유지).
- 102 H-RUN-1 `mgmt.runner_trail_tf = M15`: T 도달 뒤 15m k_trail 스윙도 R13 ratchet에 넣는다.
- 103 = 101 + 102.
- 새 키 두 개는 기본값이면 해시에서 빠진다 — R07-a 동결 파일 불변(`r07a_grid` 시험 3 통과, 파일 바이트 비교 동일). 기존 38행 해시 불변.
- 3번째 제안(확신도별 크기)은 **실행하지 않았다**: 불변식 I14 "evidence_score는 EVID-04 보정 통과 전 사이징·확률에 쓰지 않는다". 보정(EVID-04) 경로로만 가능.

## 결과 (RESEARCH, 수정 커널, 4심볼 standalone, R = 체결 수량 기준)
| 행 | 캠페인 | 승률 | 평균 이익 | 평균 손실 | 건당 R | 이익 포착(청산/MFE) | 4심볼 합 USDT | 균등 geo/day | LB(α 0.0125) |
|---|---|---|---|---|---|---|---|---|---|
| 기준(수정) | 218 | 0.38 | +0.88 | −0.85 | −0.19 | 0.41 | −1,136 | −0.0020 % | −3.3e-5 |
| 101 | 327 | 0.37 | +0.79 | −0.75 | −0.19 | 0.36 | −1,548 | −0.0026 % | −4.1e-5 |
| 102 | 220 | 0.37 | +0.89 | −0.82 | −0.19 | 0.43 | −1,165 | −0.0020 % | −3.3e-5 |
| 103 | 327 | 0.36 | +0.80 | −0.73 | −0.18 | 0.39 | −1,504 | −0.0026 % | −4.0e-5 |

- 101: 체결 +50 %, 질은 그대로. 101에서 체결된 카드도 T1 선도달 33 %(147 E · 95 T1 · 42 TIMEOUT) — 종가에 건 지정가도 되밀릴 때만 체결된다.
- 102: 발화 확인(R13 34 → 82회, STRUCTURE_STOP 4 → 13) — 손익 변화 없음.
- 관리는 방향이 맞으면 제 역할을 한다: 카드 결과 T1 선도달인 캠페인은 승률 0.84 · +0.90R(기준).

## 상한 점검 — 트리거 시점 시장가 진입 (카드 결과만, 관리 없음, taker 0.05 % + maker 0.02 % + slip 3bp)
- TRIGGERED 674장 중 606장(68장은 트리거 때 이미 T1/E 너머): T1 선도달 42 %, 남은 목표 거리 중앙값 0.94R, 비용 0.04R → **건당 −0.17R, 95 % CI [−0.24, −0.09]**.
- 정렬·rank·심볼 어느 칸도 양수 아님(WITH −0.11 · AGAINST −0.13 · NEUTRAL −0.19; BTC −0.12 · ETH −0.08 · SOL −0.33 · XRP −0.07).
- 결론(연구 정보): **진입 방식(수동/공격)·러너 관리로는 부호가 바뀌지 않는다.** 확인(HELD) 시점엔 이미 목표까지 1R 미만이고, 구역 경계 대기는 선택 편향을 받는다. 남은 축은 **어떤 레벨·방향을 고르느냐(카드 생성 자체)**다.

## 2부 변경 파일 (미커밋)
- 결함 수정: `rust/crypto-campaign/src/manage/{matrix,mod}.rs`(`orient_t_event`) · `rust/crypto-runtime/src/kernel/campaign/manage/input.rs`(`read_t_event`) · 시험 `rust/crypto-campaign/tests/manage_grammar.rs`.
- 가설 스위치(기본값 = 정본, 해시 제외): `rust/crypto-scenario/src/cards/policy.rs`(`EntryPriceRule`) · `rust/crypto-scenario/src/intent.rs`(`IntentRequest::reference_px`) · `rust/crypto-campaign/src/manage/policy.rs`(`RunnerTrailTf`) · `rust/crypto-runtime/src/kernel/campaign/{entry/trigger.rs,manage/input.rs}` · `rust/crypto-runtime/src/config/ablation/{mod,apply,hash,grid,hypothesis}.rs` · `config/v3/hypotheses.v1.json` · 시험 `rust/crypto-runtime/tests/r07a_grid.rs`, `rust/crypto-scenario/tests/entry_intent.rs`(+ 픽스처 `reference_px: None`).
- 비교 도구: `scripts/research/hyp_compare.sh`. 산출: `data/research_v3/studies/i33_ladder/{diag_fix1,hyp_101,hyp_102,hyp_103}/`(각 약 5MB).

## 2부 실행한 검증
- `cargo test --release -p crypto-campaign -p crypto-scenario`: 253 통과 · 0 실패.
- `cargo test --release -p crypto-runtime --no-fail-fast`: 143 통과 · 1 실패(`kernel_stage::same_manifest_twice…` — 1부에 적은 기존 결함, de83efba).
- `cargo clippy --release -p crypto-campaign -p crypto-scenario -p crypto-runtime --all-targets -- -D warnings`: 경고 0.
- `r07a_grid`: 38행 해시·동결 파일 불변(바이트 비교), 가설 101~103 해시 서로·기준·38행과 다름.
- `safety_invariant_check.py`(분석 스크립트): PASS.

## 2부 남은 위험 · 다음
- R07-a 38행은 수정 전 커널 결과 — C90-03 선택 전에 수정 커널로 재실행 필요(약 6~7시간, 7병렬).
- 가설 101~103은 RESEARCH에서 기준보다 나아지지 않아 VALIDATION으로 올리지 않는다(EVID-00: 선택 대상 없음).
- 다음 축 제안: 카드 생성(레벨·방향 선택) 자체의 PIT 대표본 연구 — 레벨 사건 단위(심볼당 LevelEvent 약 8만)로 HELD/BROKEN 확률·이후 수익을 특징별로 측정한 뒤 새 가설로 등록.
