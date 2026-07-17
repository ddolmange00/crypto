---
type: session-result
status: active
updated: 2026-07-17
component: 06_risk, 09_learn
tags: [crypto, flow_v3, stage2, slice10, R4, sizing, tier, bootstrap]
---

# 세션 결과 — Stage 2 슬라이스 10: R4 사이징 티어 + EdgeEstimate 부트스트랩

> 설계 SSOT = `01_flow_V3/06_risk/plan.md` §R4(a~e)+§R4′+**§R4 구현 판정 4건**(codex STOP → lead 승인: ①미졸업도 typed EdgeEstimate(n_eff=0)·경제 게이트는 graduated만 ②style 최소 바인딩(full CellKey=E5c) ③tier_mult[style][band] — scalp 0.5%×{0.6,1.0,1.3}·day/swing 1.0%×{0.7,1.0,1.4}, research 하단 다이얼·C-skip 금지 ④HeatBudget 06 소유·미등록 cluster fail-closed)

## [원인] edge_risk_slope=0.01이 LCB 과민 → 좋은 전략도 $1 사이징(공격형 철학 정면충돌, R4) + 부트스트랩 게이트 부재 = 설계된 매매0 순환(구조확정 3 미구현).

## [수정 내용]
- EdgeEstimate: style·graduated·calibration_band 계약 + selectable 분리(fresh_and_matched/economically_selectable). learn/calibration.py resolver 경계(미졸업=zero-payload typed 반환).
- edge_policy 전면 교체: bootstrap→base_R×1.0·LCB bypass·arming_state / graduated→base_R×tier_mult[band]·LCB ON. max_trade 하드천장 불변.
- engine: 경제 LCB deny·edge_capacity min-combine 후보 = graduated-only. 구조 요건 상시. approval에 arming_state.
- R4-d 단조성 load assert(A≥B≥C, 동률 허용=의도) · R4-e style×band×청산 property test.
- R4′: units 경유 통일·HeatBudget(portfolio+cluster 잔여) 주입·symbol_notional 정정·dead check 해소.
- EntryIntent.style + 06 동등성 검증(최소 계약).

## [검수] 2렌즈(quant 손계산 재계산 + grok) — **S0=0 · 부트스트랩 방향 정상 · 하드천장 관통 없음(전 조합 재계산) · 청산 buffer 양방향 손계산 일치 · 수치 근거 = research 하단(Van Tharp 1-2%·fractional Kelly)**
| 판정 | 내용 | 조치 |
|---|---|---|
| accepted-S3 즉시 | style_base_r>max 설정 load 미거부·tier_mult 키 비정규화·arming_state 집합 불일치 주석 | 3건 보완 적용(load reject·strip·링크 주석) |
| accepted-defer | style 자기선언(위조=base_R 2배, 상한이 blast radius 제한) | **E5c CellKey 권위**에서 봉합(기계획) |
| uncertain-defer | arbiter가 graduated를 bootstrap보다 우선 랭킹 → 학습 셀 soft-censoring 가능성 | lead 판정: 코어6 저경합에서 실해 없음 — **Stage 4 전 페이퍼 실측으로 부트스트랩 진입 빈도 관측, 기아 확인 시 exploration 예산**(09/arbiter 배선 계약 기록) |
| defer | arbiter 입력(provisional/HeatBudget) 위조 가능(grok S2) · 04 문서 문구 drift | Stage 3 composition 계약 · 04 doc pass |
| ★owed | **09 CalibrationStore(graduation 생산자)가 티어 신뢰의 S0 표면** — 이 diff는 소비만 | E5c/09 슬라이스에서 learning-loop 최중검수 필수 |

## [검증] tests/auto_trade **550 passed** EXIT=0(슬라이스 전 522) · compileall OK · safety PASS.

## [남은 위험/이관] E5c(CellKey 권위+CalibrationStore — learning-loop 최중검수) · Stage3 composition(arbiter 입력 계약·registry 실소비·provenance) · Stage4 전 부트스트랩 기아 실측 · 04 문서 문구 정정.
