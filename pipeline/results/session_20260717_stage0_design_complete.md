---
type: result
status: active
updated: 2026-07-17
component: 01_flow_V3
tags: [crypto, flow_v3, stage0, design-complete, approval-package]
---

# Stage 0 완료 — 전 11층 설계·조사 (2026-07-17, 단일 승인 패키지)

> 마스터 로드맵(PLAN.md §2) Stage 0 done-when 충족: 00~10 전 층 3-part(기존구현 방향-정합 검토 → 보완 발굴 → 설계 완성) + R1~R8 봉합 설계 + 횡단 설계(엔진분배·R4 사이징·SL/TP) 확정. **구현 0줄**(설계만, 봇 off·V2 무손상). 커밋 체인 = `8b586f7`(구조확정)…`6bab1f3`(Stage 0 완결).

## 팀 실행 기록
- lead = Fable(지휘·재검증·아키텍처 판정, 직접 검수). 서브 = opus 3-part 리뷰어 11기(층별) + researcher(A1) + Grok(A2·A3 외부이론 + S0 검수) + codex(4채널 검수, R6/R7 발견).
- **lead 재검증에서 서브 오탐 2건 기각**(02 "테스트 전무" — tests/auto_trade/levels 25개 실재 · R4 "$1" 과장 — codex 반박 수용 정직화), **자기교정 1건**(04 S2-2 처방 — target-분리 확산이 아니라 gross-RR 바닥 승격).

## 구조확정 3건 (PLAN §최종목표 — 전 층이 따름)
1. **organ × weapon 2축**: 전략 = `weapons/<id>/` 1폴더(WeaponManifest), app discovery→**boot 불변식 8**(⑤trigger + ⑧invalidation 대칭 — 05 발견) fail-closed. R1(5/8 死)의 구조적 근본 봉쇄.
2. **mutation 단일경로**: 증가=(05|08)→06 필수 / 감소=08→07 보호레인(kill 불차단, X5c). 보호주문 = 07 원자배치(closePosition, debt exact 0)→08 tighten-only→06 증가만.
3. **edge 부트스트랩**: 페이퍼=base_R 고정+기록 → 셀(strategy×regime×side×style) n_eff 졸업 시 arm. 졸업(arm)≠캠페인(promote — one-use holdout·DSR/PBO) 분리 = 과적합 방어.

## 층별 설계 산출 (각 `<NN>/plan.md §3-part`)
| 층 | 핵심 |
|---|---|
| 01 | Task2.5 R6 lookahead 봉인(field watermark gate) · O7 split-9 수용+field registry |
| 02 | L6a SL쿼리 중앙화+LVN회피 · L6b uncertainty 정밀화 · L6c major selection |
| 03 | S9 weapons 콜로케이션(declared_trigger_keys·불변식8) · S10 하베스트 H1~H4 · confluence dead 삭제 |
| 04 | G1~G10: geometry fail-closed·gross-RR 바닥(처방교정)·sl_tp.py·사다리 LVN-skip·fee 2분할·G8=A안 |
| 05 | E3b 레지스트리 boot fail-closed · E4b watcher 재배치(R8) · E5b dedup=intent_id · E5c CellKey resolve |
| 06 | R4-a~e 티어(calibration_band 채택)·부트스트랩 분기·R4' 이원화 해소·R4'' 관리경로 |
| 07 | X5b 보호경로·X5c kill 불차단 레인·X2b venue 양자화·X4b stop/TP 시뮬(부트스트랩 순환 차단) |
| 08 | MF1~5: conviction soft-band·구조트레일(payoff 실체화)·조건부 2차·06/07 라우팅 |
| 09 | L4b 셀원장·졸업 3상태·CalibrationStore(CellKey — scenario_id 매칭불가 근본해소)·acceptance 봉합 |
| 10 | I3b outbox/reaper·I3c AuthorityVersionStore(4축)·I3d typed 예외·I5b weapon boot gate |
| 00 | Task4.6~10: discovery(00)↔완전성게이트(infra) 경계·RecoveryDecision·escalation·PortfolioSnapshotPort |

## R1~R8 → 봉합 설계 매핑 (전부 layer plan에 슬라이스로 존재)
R1→03 S9+05 E3b(boot fail-closed) · R2+R7→10 I3c(4축 AuthorityVersionStore) · R3→07 X5b · R4→06 R4-a~e · R5→각 층(units/heat=R4'·holdout=09·fee=G6·geometry=G1·RR=G2) · R6→01 Task2.5 · R8→10 I3b+00 Task4.8+07 동시성+09 ES.

## Stage 2 구현 순서 (승인 후 — PLAN §2)
①기초 봉합(R6→I3c→X5b→S9/E3b weapons 재배치) ②사이징·edge(R4·CalibrationStore) ③분배 실행+로스터 H1~H4 ④잔여 R5/R8 → Stage 3 통합 → Stage 4 수익게이트 → Stage 5 cutover.

## 미확정(Stage 2 실측 lock — 하드코딩 금지 유지)
티어 수치(base_R·tier_mult·k·졸업 임계) · calibration_band 단조 실측 · canonical ATR 필드(G4 probe) · blended 2-leg 관례 · EntryIntent CellKey 필드 위치. *(구 'demo-fapi closePosition 스펙'은 구조확정 4 — venue=paper 섀도우 @ mainnet 단일·testnet 삭제 — 로 무관해짐.)*
