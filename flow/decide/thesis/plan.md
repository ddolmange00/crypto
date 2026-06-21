# flow/decide/thesis — ThesisBuilder(생각→주문 veto/RR) 엔진 계획

> 코드 = `engine/decide/thesis/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 계층: decide · 전역 phase: [[PHASE_STATUS]] · 미러 스윕 #7 · ⚠️ order-path review_priority(thesis veto=방향게이트 재도입 위험).

## 1. 목적
②③④ 신호+좌표를 **주문 직전 결정론 집계**(Thesis)로 모아 fire/no-fire 판정. disqualifiers 비어야만 발주(is_valid).
veto 는 **품질·안전·좌표무결성**이지 *방향* 차단이 아니다(도리#1 — 방향=setup 주도, regime/MTF=소프트).

## 2. 구조 (3파일)
| 모듈 | 역할 | 소비 |
|---|---|---|
| `thesis_builder.py` | `build_thesis` D1~D7 차원 veto/RR + fire-시점 fresh recompute → `Thesis(is_valid)` | `pipeline.py:187` evaluate_scenario_fire_prechecks(order-path) |
| `thesis_type.py` | engine_name→ThesisType enum (observe 품질 라우팅, UNKNOWN sentinel) | `signal_quality.py:293`만(observe) |
> `decide/signal/thesis_builder·thesis_type` = thin legacy re-export wrapper(동일 객체, 중복 아님).

## 3. 감사 결과 (2026-06-22 — researcher, 상세 [research.md](research.md))
**S0/S1 code defect 0.** ⭐**D1~D8 방향 hard-veto = ZERO**(도리#1 완전 준수): active veto={D1 좌표·D2 RR·D6 panic} 전부 방향무관, D3 regime=journal-only(veto 삭제), D4/D5 off, D7 dormant, D8 부재. lookahead clean·부호 정확·fail-CLOSED·kill_switch 우회불가.

## 4. 보완 + backlog
**✅ 적용(2026-06-22, observe-safe)**: stale docstring 정정(`thesis_builder.py:27-28` "배선=bot.py" → 실제 `pipeline.py:187`, 2026-06-16 이전). 감사 정확성 보호, doc only.
**backlog(order-path/데이터 게이트)**: D3 rvol 드리프트-트랩(helper 추출 or parity test, Codex 게이트)·D4/D5/D7 enforce 승격(대표님+Codex+cohort, silent flip 금지)·THESIS_DEFAULT_STYLE wire-or-remove(P5)·D2 RR→expected-net-R/meta-label 강화(decide/scenario 공유 backlog).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 미러 스윕 #7 감사(3파일) + SOTA(중복회피) + flow 문서 | 06-22 | S0/S1 code defect 0·D1~D8 방향-veto ZERO | (이 커밋) |
| stale docstring 정정(배선위치 bot.py→pipeline.py) | 06-22 | 46 thesis 테스트 PASS, 자급검증(Codex 다운) | (이 커밋) |

## 6. 완료보고서 (2026-06-22)
**목적**: thesis veto/RR 게이트 감사 — 최우선=thesis veto 가 방향 hard-veto 재도입 아닌지(도리#1).
**결과**: ⭐**D1~D8 방향 hard-veto ZERO 확인**(active veto 전부 방향무관 안전/품질, D3 regime veto 폐기 confirmed, 5 전용테스트 핀). S0 lookahead clean·부호 정확·중복엔진 아님(wrapper). 코드 결함 0.
**보완**: stale docstring 1건 정정(doc only). order-path 코드 변경 0(결함 없음 + Codex 다운 = 게이트).
**검증**: 46 thesis 테스트 PASS. ⚠️자급검증(Codex 사망) — order-path veto 라 복구 시 /codex-safety 교차 권장(현재 S0위험 0).
