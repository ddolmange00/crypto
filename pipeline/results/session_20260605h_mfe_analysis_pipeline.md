# 세션 결과 — 2026-06-05 (세션 h: MFE-path 분석 파이프라인 완성)

> 봇: paper 가동 중(PID 22183, screen). 실거래 차단 불가침. 회귀 0.
> 영역: read-only 분석 도구(`scripts/analyze_mfe_path.py`) — 주문/리스크/학습 무변경.
> 트리거: 주인님 "분석 파이프라인 완성" 선택 (enforce 표본 게이트의 진짜 선결).

## 1. 배경 — 데이터 게이트 진단

복귀 시점 현황: IMP-246/355/356/357(observe)/366(observe)/367/368 대거 완료, 봇 재시작 가동.
**모든 enforce(IMP-357/358/359/360/366)가 표본 데이터 게이트.** 실측:
- mfe_path.jsonl 582 관측포인트, 단 **distinct 포지션 cohort n=1~2 ≪ 목표 30~50**.
- 구 `analyze_mfe_path.py` 가 **decision_id 로 join → 전부 미스**(trade_log close-row 는 decision_id=None,
  **pair_id** 가 채워짐) → cohort 가 `?|?`(regime/zone 공란)로 무용.

## 2. 보강 (analyze_mfe_path.py 재작성)

| 수정 | 내용 |
|---|---|
| **join 키 pair_id** | mfe_path."pair_id"(=opener id) ↔ close-row.pair_id(zone) + CleanPosition.opener_id(net_r/regime). 구버전 decision_id join 미스 해소 → **join 4/4 성공**. |
| **net_r = reconstructor SSOT** | `reconstruct_positions().r_multiple_net`(fee 반영). close-row gross r_multiple 금지([[feedback_cohort_stats_use_reconstructor]]). |
| **giveback 분석** (IMP-359) | 궤적 시계열 running-peak 최대 되돌림 + fraction. |
| **age bucket 회복률** (IMP-360) | age_fraction bucket별 current_r p50. |
| **reach_rate/MFE_R** (IMP-357/358) | 0.25/0.33/0.5/1.0R 도달률 + P50/P25. |

산출 cohort key = **engine × entry_style × regime × volatility_zone** (설계서 §4 매트릭스).

## 3. Codex quant 검증 (xhigh) → accepted 6건 전부 수정

| Finding | 수정 |
|---|---|
| S2-3 giveback 음수 peak 되돌림 오집계 | running_peak>0 일 때만 drawdown 누적, global peak≤0 → (None,None) |
| S1-1 style overwrite(승격 라벨 오염) | 궤적에 style 포함 → cohort key=**entry_style**, style_changed 기록 |
| S2-2 미청산 궤적이 closed 분포 오염 | **closed(reconstructor cp)만** cohort, 미청산은 open_paths 분리 |
| S1-2 min_n=10 (설계 30~50) | **default min_n=30** + engine_n 계층 + `enforce_ready`(cohort+engine n≥min_n) 게이트 |
| S2-1 age bucket point 집계 | **position 당 1값**(bucket별 마지막 current_r)으로 집계 |
| S3 percentile round 뱅커스 | 선형보간(type-7) |

net_r/zone join 정확성은 Codex **rejected**(버그 아님 — opener id 동일 식별자 확인).

## 4. 검증
- 신규 테스트 12건(giveback 수식·percentile·age bucket·pair_id join·entry_style·open 제외·enforce_ready 게이트) + 전체 **3575 passed / 0 fail**.
- 실데이터: closed join 4/4, engine_n={Breakdown:3, Day15m:1}, **enforce_ready=false**(표본 부족 정확 게이트).

## 5. 상태 / 다음
- **분석 파이프라인 완성** = 표본이 차면(`enforce_ready=true`) IMP-357~360 enforce 임계 즉시 결정 가능.
- **현 제약 = 표본 시간 게이트**: engine별 n≥30 까지 봇 가동 누적 필요(현 Breakdown 3/Day15m 1).
- 사용: `python3 scripts/analyze_mfe_path.py --venue paper [--min-n 30]`.
- 표본 누적 중 가능한 독립 작업: IMP-358/359 observe 구조 코드(설계서) 착수.
- 롤백: 분석 도구 — 실행 중단이 곧 롤백(주문/리스크/.env 무변경).
