# Session Result — AB-0006 net-R 측정 위생 (venue 필터 정합 + 오염 보정 재집계)

## Priority Snapshot
- **✅ 완료:** net-R 집계 5개 호출부의 venue 미필터(testnet 가짜 SL 혼합) 오염을 paper-only 필터로 정합화. 오염 규모 실증.
- **⚠️ 리스크:** learning-loop 인접(attribution/threshold/weekly = advisory). **Codex review+quant 게이트** 통과 필요(아래 §5).
- **➡️ 다음:** mistake ledger(반복실수 cross-day) 신규 구현(트랙2, 별도 세션).

## 1. Work goal
AB-0006(net-R 성능결론 오염 보정). 선행 AB-0003/0004(메인넷-가격 전환) done 이후, **net-R 집계 SSOT(`position_reconstructor`)는 순수함수(venue 파라미터)지만 일부 소비자가 `venue=None`(전체 혼합)으로 호출** → testnet 가짜 SL(가격 스파이크 강제청산) 트레이드가 paper 와 섞여 성능 결론을 오염. 표준 패턴(`self_evolution.py:621/658` = `venue=resolve_active_venue()`)을 미준수한 호출부를 정합.

## 2. Changed files (6)
| 파일 | 경로 성격 | 변경 |
|---|---|---|
| `engine/learn/review/ledger_venue.py` | venue boundary | `PROJECT_ENV_PATH` 상수 추가(동작 0) — entrypoint 무관 일관 venue 해석(Codex S1) |
| `engine/learn/review/daily_self_review.py` | 회고/일일리뷰 | venue 필터 + opened/closed 정합(S2) + helper 메타맵 정합(S3) |
| `engine/learn/review/attribution.py:217` | Loop D advisory (weekly 소비) | `reconstruct_positions(trades, venue=resolve_active_venue(PROJECT_ENV_PATH))` |
| `engine/learn/review/weekly_review.py:114` | 주간 리뷰 advisory | 동일 |
| `engine/learn/ai_native/threshold_advisor.py:54` | 임계 advisory | 동일 |
| `engine/learn/review/data_rollup.py:274` | 데몬 집계 (display) | 동일 |

- **S1(Codex round1, 차단) 교정:** 무인자 `resolve_active_venue()`는 `.env` 미로드 CLI에서 `os.environ` 부재 → `binance_virtual` 오판(목적과 반대). `PROJECT_ENV_PATH`(=`parents[2]/.env`) 명시 전달 → os.environ 우선·없으면 .env fallback = **데몬 byte-identical / CLI paper 정합**. 실측: CLI `resolve_active_venue(PROJECT_ENV_PATH)`=paper(무인자=binance_virtual).
- **S2 교정:** `collect_day_metrics` opened/closed 를 동일 venue 기준(이전 opened=전체·closed=paper 불일치). CLI n_opened 19/n_closed 17(회고 17건 정합).
- **S3 교정:** `_pair_closed_trades_for_date` 초입에서 venue 1회 필터 → reconstructor + 표시용 메타맵(entry/exit_reason·symbol_tier)을 같은 venue 기준으로(타 venue opener 메타 오염 차단).
- **guard(`apply_fill_artifact_guard`)는 미적용** — 학습 SSOT(self_evolution/Kelly/calibration)에만 적용하는 B+ 설계 일관(이 5곳은 advisory/display, weapon_weights write 미도달, Codex rejected 확인).
- 사이징/주문/리스크 경로 무변경. 봇 라이브 동작 불변(전부 리뷰/표시 net-R 집계).

## 3. 오염 규모 실증 (`cohort_performance_report.py --by engine`)
| 엔진 | PAPER (clean, 보정 후) | ALL (혼합, 오염) | 진단 |
|---|---|---|---|
| clean closed | **57** (quarantined 0) | 223 (quarantined 10) | testnet 166건 혼입 |
| Scalp1m | +0.001 (n2) | **−0.911 (n18, sumR −16.4)** | testnet 가짜 SL이 Scalp1m 을 큰 손실 엔진으로 오인시킴 |
| Scalp3m | (paper 미발생) | **−0.353 (n35, sumR −12.4)** | 전량 testnet — paper 결론에 부존재 |
| Day15m | −0.020 (n4) | −0.040 (n41) | testnet TRAILING/HARD_SL 37건 추가 |
| Breakdown | −0.125 (n18) | −0.165 (n45) | testnet HARD_SL 혼입 |

- ALL 의 exit_reason 분포는 HARD_SL_HIT/TRAILING_SL_HIT 가 지배(testnet 가격 스파이크=가짜 SL), PAPER 는 TIME_STOP 위주.
- **결론:** venue 미필터 advisory(회고·weekly·threshold)가 ALL 을 보면 "Scalp −16R 손실 엔진" 같은 **가짜 결론으로 튜닝/사이징 권고를 오염**. paper-only 57건으로 정화 = AB-0006 핵심.

## 4. Tests run and result
- `py_compile` 5파일 OK.
- 관련 테스트(attribution/daily_self_review/weekly_review/threshold_advisor/data_rollup) 80 PASS.
- **전체 회귀 pytest exit 0 (회귀 0).**
- 봇 라이브(PID 63658) 무영향(advisory/리뷰 경로, 주문/사이징 불변).

## 5. Codex 검수 (xhigh, learning-loop = review+quant, 2라운드)
**Round 1** — S1 accepted(차단): 무인자 venue 가 CLI 에서 binance_virtual 오판 / S2 accepted: opened/closed 기준 불일치. rejected(오탐): import 순환 없음·guard 미적용 정당·weapon write 미도달·data_rollup 학습 미소비. → ship 보류.
**Round 2 (수정 후)** — **S1 해소 accepted**(parents[2]=.env 정확, os.environ 우선/CLI fallback 확인) · **S2 해소 accepted**(idempotent 4→2→2 재현) · **새 S3 accepted**(helper 메타맵 venue 미정합 — 현 경로 미발현이나 root fix 권장) → **즉시 패치 완료**. 기타 확인: .env 부재 OSError 안전, 데몬 동작 불변, conftest 가 테스트 venue filter OFF(기존 테스트 무영향).
**최종: S0/S1 잔존 0. Ship 가능.** (S3 까지 clean 패치 완료)

## 6. Phase impact
Phase 3 운영 중 측정 위생(7-Q Observability + learning advisory 정합). PHASE_STATUS 변경 없음. AB-0006 status deferred→(Codex 통과 시) 진척.

## 7. Ideas found / deferred
- per_engine_edge(default paper) 와 cohort(--venue paper) 가 이미 청결 기준 — CLI default 통일(cohort/analyze_mfe `--venue` default None→paper)은 별도 소소 정합(defer).
- 공식 "오염 보정 후 net-R 결론" 표면화(대시보드/주간) — 본 세션 §3 이 1차 기록.

## 8. Rollback
각 호출부의 `venue=resolve_active_venue()` 인자 + import 제거 → legacy(혼합) 복귀. read-only 집계라 주문/리스크/파라미터 무변경.
