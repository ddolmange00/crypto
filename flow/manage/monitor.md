# flow/manage/monitor — ⑤ 포지션관리(Position Management) 엔진 계획

> 코드 = `engine/manage/manage·monitor`(position_monitor 등). 계획 = 본 파일. 인덱스 [flow/README](../README.md).
> 컴포넌트: ⑤포지션관리(🔵 설계착수 2026-06-20, 5컴포넌트 마지막) · 계층: Manage · 전역 phase: [[PHASE_STATUS]](Phase 3=활성)
> 설계 SSOT: [[POSITION_MANAGE_REDESIGN]](pipeline/improvements/). ⚠️ **liquidation/SL/청산 액션 = codex_required — 구현은 대표님 승인+Codex 게이트.**

## 1. 목적
진입된 포지션을 **보유~청산** 동적 관리(SL/TP/트레일/타임스톱/무효화). 대표님 비전 = "진입 순간 시나리오
생성 → 그 시나리오 베이스로 동적 관리". 방향=setup 불변.

## 2. 구조 (모듈 맵 — 7계층)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `engine.manage.manage.position_monitor` | check_and_act 메인 루프(우선순위 출구 디스패치) | 🟢 DONE(~85-90%) |
| chandelier_stop·breakeven_r·pre_tp_profit_trail·pre_tp_giveback | SL 트레일/BE/giveback | 🟢 / 🟡 일부 observe |
| triple_barrier·adaptive_time_stop·vol_state max-hold | 타임스톱(Lopez de Prado·RUNNER extend) | 🟢 |
| tp_downward·dynamic_tp_reanchor·partial_exit | TP 동적/하향/부분청산 | 🟢 / 🟡 tp_downward observe |
| style_manager·pyramiding_engine | SCALP→SWING 승격·불타기 | 🟢 |
| position_thesis(would_thesis_exit) | 구조 무효화 출구 | 🟡 observe·generic 4H-MSS |
| (learn/ai_native) LLM 동적매니저 | LLM 청산 추론 | 🟡 시나리오 미인지 |

## 3. A→A' 계획 (상세 = [[POSITION_MANAGE_REDESIGN]])
**진짜 갭(대표님 비전 직격)**: 진입 ZoneScenario가 Position에 populate·persist되나 **관리서 ZERO 소비**
(grep: structural_*/scenario_type → engine/manage No matches). 관리=generic 고정규칙. LLM도 시나리오 못 봄.
A' = 출구 primitive를 `Position.scenario_type/structural_*`로 *라우팅*(④ thesis_type 동형, 신규 출구수학 0).

**빌드(S-slice)**: ⑤-S0(divergence observer) → ⑤-S1(scenario_type별 무효화) → ⑤-S2(LLM에 시나리오 주입) =
observe-safe 자율 / ⑤-S3(TP enforce)→S4(무효화 enforce)→S5(SL enforce, no-retreat) = codex_req+데이터게이트.

## 4. 목표
- 시나리오 기반 동적관리 배선(대표님 비전 실현) — observe(S0-S2) 먼저, enforce(S3-S5)는 봇ON 데이터+Codex.
- SL no-retreat·disaster-stop/MAX_LOSS_R·kill-switch·reduce-only 절대 보존. 방향=setup 불변. observe-first.

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| (착수) 심층조사 → A' 설계 SSOT(⑤ ~85-90% 빌드, 갭=시나리오 dead-on-arrival) | 06-20 | 박사 진단(file:line, grep 부재확인) | (이번) |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### 2026-06-20 (⑤ 착수 — 설계 SSOT [[POSITION_MANAGE_REDESIGN]])
- 심층조사: ⑤ 출구 머신 ~85-90% 빌드(SL/TP/트레일/타임스톱/BE/chandelier/triple-barrier/MFE/불타기 전부 live).
  ①②③④ 동형 "무엇 청산은 완성, 어떻게 결합/라우팅하나가 갭".
- **대표님 비전 갭 확정(grep)**: ZoneScenario 진입 시 populate·persist되나 engine/manage서 structural_*/scenario_type
  소비 0 = 시나리오가 Position에 도착해 죽음. LLM PositionSnapshot도 scenario 필드 없음(macro scenario와 다름).
- A' = 소비/라우팅 층(④ thesis_type 평행): 출구 target/SL/무효화/타임스톱을 scenario_type·structural_*로 라우팅.
- 관찰 고착 출구(tp_downward·giveback·trail_defer·would_thesis_exit)=cohort 데이터 대기(enforce는 R2 n≥30 후).
- 안전: SL retreat S1(no-retreat lock 경유만)·disaster-stop/MAX_LOSS_R 위 유지·kill-switch/reduce-only 보존.
- ⚠️대표님 정정: 데이터검증 제일 마지막. 구현=codex_required(출구액션)=대표님+Codex.
