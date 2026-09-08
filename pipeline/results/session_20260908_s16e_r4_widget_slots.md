# S16-e — R4 위젯 자리 확보

- 일자: 2026-09-08 KST
- 브랜치: `feature/v2-rebuild`
- 범위: Desk v2의 R4 계약 라우트 5개, 위젯 6개, S03 `risk_decisions.geometry_json` read-only census
- 비범위: R4 값 계산, S14/S15/S17 producer 구현, `00_auto_trade/replay/**`, `tests/auto_trade/**`, bot/collector/Desk 재기동, commit

## 결과

R4 값은 계산하지 않고 소비 계약과 화면 자리를 만들었다. S14/S15/S17이 아직 만들지 않는 값은 `produced=false`와 `미생산(Sxx)`로 표시한다. 이미 생산되는 S03 경제기하는 별도 실집계 블록으로 읽으며, 원장 행의 `geometry_json`이 없으면 0으로 보간하거나 소급 계산하지 않는다.

## 1. 5라우트 스키마

공통 envelope: `schema_version=desk.r4-slot.v1`, `available`, `produced`, `producer_slice`, `as_of_kst`, `units`, `reason`. 정상 skeleton 응답은 `available=true`, `produced=false`; producer 예외/무응답도 같은 전체 스키마를 유지하며 `available=false`, `produced=false`, `조회 실패` 사유를 낸다.

| 라우트 | producer | 계약 필드 |
|---|---|---|
| `/api/growth_policy` | S15 | `evaluation_horizon_kst_days=90`, `robust_log_growth_lower_bound`, `cvar_mdd_0_95`, `valid_kst_days`, `missing_kst_days` |
| `/api/portfolio` | S15 + S03 실집계 | `correlation_rho`, `joint_tail_cvar`, `correlation_shrinkage`, `allocation_version`, `distribution_digest`, `partial_fill_condition`, `optimal_margin_c_m`; S03의 `geometry_*`, `*_distribution`, `first/last_geometry_at_kst` |
| `/api/sizing_cells` | S15 | `unmeasured_cells`, `uncertain_cells`, `negative_edge_cells`, `exploration_evsi_cells`, `valid_cells`, `missing_cells` |
| `/api/risk_policy` | S17 + S03 실집계 | `continuation_value_ucb_delta`, `e_process`, `financial_kill_decision`, `financial_kill_policy_version`; S03의 `baseline_*`, `baseline_total`, `baseline_by_lane`, `baseline_would_deny_reasons` |
| `/api/trials` | S14 | `trial_count`, `holdout_used_count`, `sealed_count`, `valid_trials`, `missing_trials`, `trial_history`, `holdout_usage`, `seal_state` |

단위는 각 응답의 `units`에 함께 낸다. 성장 하한은 `log-return/KST-day`, CVaR MDD는 `fraction of equity`, 증거금·equity는 USDT, 레버리지는 x, 청산 여유는 armed stop 기준 USDT quote-price, baseline/cell/trial은 각각 risk evaluation/cell/trial 단위다.

## 2. 실제 집계 항목과 census

읽기 경로는 `sqlite3` URI `mode=ro` + `PRAGMA query_only=ON`이다. 공식 PIT 축인 `available_at <= as_of`만 포함하고 미래 이용 가능 행은 별도 제외 건수로 낸다(`available_at` 없는 legacy 스키마만 `evaluated_at` 대체). 현행 `economic-geometry-v1`만 분포와 baseline 비교에 포함하며, NULL·손상 JSON·타 버전·저장 lane↔baseline lane 불일치를 분리 계수한다.

2026-09-08 13:38:13 KST 실원장 probe:

| 항목 | 값 |
|---|---:|
| ledger available | true |
| 전체 risk evaluation | 842 |
| 현행 geometry 행 | 10 — 전부 ENTRY |
| `geometry_json` 결측 | 832 — ENTRY 693, ADD 139 |
| 손상 JSON | 0 |
| 타 policy version | 0 |
| 저장 lane↔baseline lane 불일치 | 0 |
| PIT 미래 이용 가능 제외 | 0 |
| baseline 비교 가능 | 10 — 전부 ENTRY |
| 옛 cap would-deny | 10 |
| 옛 거부→신 허용 | 0 |
| 옛 거부→신 거부 | 10 |
| 옛 비거부→신 허용 | 0 |
| 옛 비거부→신 거부 | 0 |

현행 10행의 평가자산 W는 `n=10`, p10/p50/p90 모두 `9,193.870155 USDT`다. 10행 모두 신 정책 `deny`가 sizing 전에 끝났으므로 증거금, 증거금/equity %, 레버리지, leg 청산 여유는 각각 `n=0, missing_n=10`, 분위수 `null`이며 ADD blended 청산 여유도 같다. 옛 would-deny 사유는 `reward_to_risk_below_floor` 10건, `target_reward_under_fee_floor` 10건이다. 최초 현행 geometry는 `13:30:53`, 최종은 `13:37:38 KST`다. 기존 832행 결측은 0으로 바꾸지 않았고 소급 계산하지 않았다.

## 3. 미생산 항목과 생산자 슬라이스

| 위젯 계약 | 현재 미생산 값 | 생산자 |
|---|---|---|
| 강건 성장 정책 | 로그 성장 하한 G̲, CVaR₀.₉₅ MDD | S15 |
| 공동 포트폴리오 배분 | 상관 ρ̂, 공동 꼬리 CVaR, 축소율, 배분 버전·digest·partial-fill 조건 | S15 |
| 셀별 사이징 | 미측정·불확실·음의 엣지·탐색 EVSI 4구분 | S15 |
| 증거금 최적점 | `optimal_margin_c_m` | S15 |
| 재무 kill | 운용가치 UCB Δ, e-process, kill 판정·정책 버전 | S17 |
| Trial | trial 이력, holdout 사용, 봉인 상태와 건수 | S14 |

S03의 경제기하 producer와 census reader는 생산됨으로 유지하고, 원장에 현행 행이 없는 경우 UI는 `계측 없음(S03 생산자)`로 표시한다. `미생산`은 위 표의 S14/S15/S17 값에만 사용한다.

## 4. 위젯 위치

| 화면 | 영역 | 위젯 |
|---|---|---|
| 포트폴리오 | 상단 strip 아래, 기존 시장·원천 카드 앞 | 증거금·청산 여유(S03 실집계 + S15 c_M), 5심볼 공동 배분(S15), 셀별 사이징 4구분(S15) |
| 학습·관제 | 로스터 strip 아래, 기존 로스터 본문 앞 | 90 KST일 성장 정책(S15), 리스크 정책(S03 baseline census + S17 재무 kill) |
| 연구 | replay 진행 strip 아래, 기존 자연어 초안/성적표 앞 | Trial·holdout·봉인 상태(S14) |

## 5. 테스트·검수

추가/확장한 계약 검증:

- 5라우트 공통 envelope·producer slice·단위·값 결측 계약
- 실제 JS renderer 소스에서 읽는 키를 추출해 route payload와 대조
- 각 loader의 정확한 fetch URL과 renderer 호출
- route별 키 제거 mutation이 계약 실패로 전파됨
- producer failure에도 전체 스키마 유지, UI의 `undefined`/`NaN` 방지
- legacy no-column, NULL, malformed/non-object, 타 policy version, ENTRY/ADD, lane mismatch 격리
- `available_at <= as_of` PIT 필터와 미래 이용 가능 행 제외
- 증거금·레버리지·청산 여유 분위수와 baseline 2×2 census
- 생산된 S03 실집계와 S14/S15/S17 `미생산`의 렌더 구분
- 위젯 host/card 위치와 전체 카드 수 100

독립 read-only 검수는 researcher와 test-auditor 관점을 사용했다. 채택한 지적은 producer failure 전체 스키마, missing/unproduced 3분기, loader 실제 배선, route mutation, 타 버전 격리, lane mismatch 격리, legacy 결측 테스트다. 요청 밖 R4 값 계산과 S04 파일 변경은 기각했다.

## 6. 검증 결과

실행 명령:

```powershell
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/test_crypto_desk.py tests/test_desk_route_contract.py tests/test_desk_jobs.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py
node --check scripts/ops/desk/portfolio.js
node --check scripts/ops/desk/research.js
node --check scripts/ops/desk/learning.js
```

pytest 요약행: `213 passed in 28.28s`

추가 확인: Python 모듈 import는 pytest에서 통과했고, 변경한 JavaScript 3개는 각각 `node --check` 통과, 대상 파일 `git diff --check` 통과. 실원장 read-only probe 전후 durable DB와 WAL의 크기·mtime은 변하지 않았다. 첫 SQLite read가 기존 `-shm` 조정 파일의 mtime을 갱신했으나 DB/WAL 행 데이터 변경은 없었다.

## 7. 미해결

- 실행 중인 Desk `:9103`은 사용자 금지에 따라 재기동하지 않았다. Python route 등록은 다음 허용된 Desk 재기동 뒤 live HTTP에 반영된다.
- 현행 10행은 전부 sizing 전 거부라 증거금·레버리지·청산 여유의 non-null 분위수는 아직 없다. 향후 해당 값이 있는 risk evaluation이 기록되면 같은 route/UI가 소비하며, 소급 계산은 하지 않는다.
- S16-c 정기 오케스트레이터 발화 실증은 기존 별도 잔여이며 S16-e 범위 밖이다.
- commit은 수행하지 않았다.

END_OF_S16E
