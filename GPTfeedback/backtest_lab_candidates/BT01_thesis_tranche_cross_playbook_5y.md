# BT01 — Thesis-Tranche × Cross-Playbook Position Management (5Y)

> 상태: BACKTEST CANDIDATE / RESEARCH ONLY
> 목적: 다른 세션/Claude/Codex가 이 문서 하나를 읽고 기존 LAB/replay 위에 실험을 구현·실행할 수 있게 한다.
> 금지: 현 paper-shadow 정책 변경, STRATEGY.md/PLAN.md 정본 변경, 기존 champion 덮어쓰기.

## 0. 실험 질문

동일한 진입 기회와 시장 데이터에서 포지션을 하나의 덩어리로 관리하는 대신 `CORE / TACTICAL / EXPANSION` 목적 tranche로 관리하고, 다른 플레이북의 supporting/opposing event 및 opposing-thesis failure를 캠페인 관리에 사용하면 **비용 후 계좌 성장과 profit capture가 개선되는가?**

특히 다음 가설을 분리 검증한다.

1. tranche별 무효화/부분감축이 전량 단일 stop보다 정상 추세의 몸통을 더 보존하는가.
2. `opposing setup → opposing invalidation → reclaim/acceptance/retest`가 continuation/pyramid의 추가 정보를 제공하는가.
3. tactical exit 후 thesis를 유지하고 새 사건에서 re-entry하는 것이 조기익절의 opportunity loss를 회수하는가.
4. fixed target 대신 TARGET_REACHED에서 HOLD/PARTIAL/TRAIL/TARGET_EXTEND를 비교하는 것이 giveback 대비 추가 수익을 만드는가.
5. 이 개선이 turnover, slippage, funding, capital-time 증가를 넘는가.

## 1. 가장 중요한 원칙

`NOT SHORT != LONG`. 반대 전략 실패는 자동 방향전환이나 자동 불타기가 아니다. SHORT tranche가 invalidated되면 그 SHORT는 종료하고, LONG은 별도 새 event·새 intent·새 risk approval이 있어야 한다.

`signal != order`. 플레이북은 MarketEvent를 생산하고 현재 inventory/campaign interpreter가 행동 후보를 만든다.

## 2. 데이터/기간 계약

우선 목표는 **최근 연속 5년**이다. 실행 세션은 저장소에서 실제 이용 가능한 PIT 데이터의 시작/끝을 먼저 감사하고 정확한 `start/end`를 결과 manifest에 기록한다. 5년 미만이면 임의 보간하지 말고 DATA_UNAVAILABLE 범위를 보고한다.

1차 실험은 LLM/뉴스 없이 deterministic data만 사용한다. OHLCV, 기존 구조/VPVR/ATR/volume/시장상태 및 저장소가 PIT로 보유한 자료만 허용한다. OI/funding/orderbook 등 역사 coverage가 부족하면 해당 feature를 제외하고 제외 사실을 기록한다.

미래 확정 pivot, 사후 최고/최저, 수정된 과거값, 결과를 본 뒤 만든 threshold를 과거 결정에 넣지 않는다. 한 봉 내부 사건 순서가 확인되지 않으면 기존 replay의 보수 규칙 또는 `ORDER_AMBIGUOUS`를 사용한다.

## 3. 실험군 — 한꺼번에 최적화하지 말 것

| ID | 정책 | 목적 |
|---|---|---|
| B0 | 현 LAB/현행 champion | 기준선 |
| B1 | + Multi-TF/Distance-Aware opportunity context만 | context 자체 효과 |
| B2 | + CORE/TACTICAL/EXPANSION tranche | tranche 구조 효과 |
| B3 | + tranche별 invalidation/reduce | 부분 위험 제거 효과 |
| B4 | + cross-playbook supporting/opposing events | 사건 활용 효과 |
| B5 | + failed-opposition pyramid candidate | 불타기 한계가치 |
| B6 | + tactical exit → re-entry arm | 조기익절 회수 효과 |
| B7 | + target extension + structural profit floor | runner/giveback 효과 |
| B8 | B1~B7 결합 | 전체 challenger |

가능하면 각 단계는 직전 단계와 **한 component만 다르게** 한다. 구현상 불가능한 경우 changed_components를 manifest에 명시한다.

## 4. Tranche v0 연구 규격

첫 실험에서 비율을 최적화하지 않는다. 기존 총 승인 위험/명목을 유지한 채 설명 가능한 **고정 연구 seed** 하나를 사용하고, 비율 민감도는 별도 실험으로 돌린다. 예시 seed는 `CORE 40% / TACTICAL 35% / EXPANSION 25%`이며 이것은 운영 권장값이 아니다.

- CORE: 상위 구조/원 캠페인 논지에 귀속. 가장 긴 horizon.
- TACTICAL: 현재 setup/가까운 구조 이동에 귀속.
- EXPANSION: breakout/resume 등 최근 확장 사건에 귀속. 가장 짧은 invalidation.

각 tranche는 `tranche_id, campaign_id, direction, role, birth_playbook, birth_event, horizon, quantity, entry_effect_refs, invalidation_contract, protection_contract, state, closed_reason`을 갖는다고 가정한다.

**role/direction migration 금지.** 손실 난 TACTICAL을 CORE로 바꾸지 않는다. SHORT를 LONG으로 바꾸지 않는다. 새 논지는 새 tranche다.

## 5. Cross-Playbook 사건 규격

최소 사건:

- `SUPPORTING_PLAYBOOK_EVENT`
- `OPPOSING_PLAYBOOK_EVENT`
- `OPPOSING_THESIS_FAILED`
- `TARGET_REACHED`
- `BREAKOUT_ACCEPTED`
- `RETEST_HOLD`
- `PULLBACK_RESUME`
- `TACTICAL_EXIT`
- `REENTRY_ARMED`

핵심 연구 sequence는 `resistance touch → bearish event → bearish invalidation → reclaim → acceptance → retest_hold/resume`다. sequence가 완성되지 않은 `OPPOSING_THESIS_FAILED` 단독으로 B5 LONG ADD를 발행하지 않는다.

## 6. B5 불타기 승인 조건

Failed-opposition은 evidence일 뿐이다. 최소한 `opposing thesis invalidated + old resistance reclaimed/accepted + causal retest/resume`를 요구하고, 실제 ADD는 기존 risk management 승인 경로가 총재고·평균가·현재 반납 위험·부분체결·보호·비용·마진을 다시 평가한 뒤에만 허용한다.

비교군은 반드시 `no-add`, 기존/현행 add, `pullback-resume add`, `failed-opposition sequence add`를 분리한다. B5가 전체 수익을 올려도 ADD tranche 자체의 incremental PnL이 음수면 성공으로 판정하지 않는다.

## 7. B6 Tactical Exit / Re-entry

`POSITION_FLAT != THESIS_DEAD`. tactical realization 뒤 상위 scenario가 살아 있으면 `WATCH_CONTINUATION`을 유지할 수 있다. 재진입은 단순 가격 상승/FOMO가 아니라 새로운 `acceptance`, `retest_hold`, `pullback_resume`, 완성된 failed-opposition sequence 중 사전 선언된 사건을 요구한다.

재진입은 새 intent/approval/effect/tranche로 기록하고 과거 좋은 entry price를 신규 경제성 판단에 사용하지 않는다.

## 8. B7 Target Extension / Structural Profit Floor

최초 target은 자동 전량 청산점이 아니라 `TARGET_REACHED` 사건으로 취급하는 challenger를 만든다. 후보는 EXIT/PARTIAL/HOLD/TRAIL/TARGET_EXTEND.

연장은 당시 관측 가능한 structure advance, acceptance, volume/flow persistence, next resistance/support distance, execution cost, incremental payoff로만 결정한다. 사후 MFE를 target으로 사용하지 않는다.

`STRUCTURAL_PROFIT_FLOOR`는 확정 pullback HL/LH와 noise buffer를 사용하고 기존 보호보다 후퇴하지 않는다. target을 연장했다는 이유로 stop을 넓히지 않는다.

## 9. 필수 출력 지표

계좌: net return, CAGR/annualized log growth, max drawdown, recovery time, terminal equity, bankruptcy/liquidation, exposure/gross notional, margin minimum.

거래/캠페인: count, expectancy, profit factor, win/loss distribution, holding time, MFE/MAE, realized giveback, fees, slippage/spread assumption, funding, turnover, capital-time.

관리 귀인: `CORE / TACTICAL / EXPANSION` 각각의 realized+unrealized contribution, ADD incremental PnL, failed-opposition ADD contribution, tactical-exit saved loss, tactical-exit missed upside, re-entry recovered upside, re-entry loss, target-extension incremental PnL, structural-floor exits.

진단용 `Profit Capture Efficiency = realized campaign profit / positive MFE-equivalent` 계열은 정의를 명시해 보고하되 **최적화 목표/승격 게이트로 직접 사용하지 않는다**. hindsight diagnostic이다.

## 10. Regret Matrix — 반드시 생산

최소 다음 여섯 항목을 counterfactual로 집계한다.

1. early exit 때문에 놓친 후속 상승/하락.
2. 과도한 hold 때문에 반납한 이익.
3. 잘못된 pyramid 때문에 잃은 금액.
4. 합법적 pyramid를 하지 않아 놓친 금액.
5. 잘못된 re-entry 손실.
6. re-entry하지 않아 놓친 후속 이동.

counterfactual은 당시 가능한 정책 후보와 동일 데이터/동일 execution assumption으로 계산하고 사후 최적 매매를 “가능했던 행동”으로 가장하지 않는다.

## 11. Failed Opposition 전용 리포트

A=`opposing setup 없음`, B=`opposing setup 발생 후 성공`, C=`opposing setup 발생 후 자기 invalidation + reclaim/acceptance` cohort를 만든다. 각 cohort의 이후 15m/1h/4h forward return, MFE/MAE, continuation rate, giveback, 비용 후 pyramid contribution을 비교한다.

## 12. 필수 반례/실패 조건

- short invalidation 직후 long probe/entry도 fake breakout으로 손실: 양방향 따귀 비용을 숨기지 않는다.
- opposing failure 뒤 더 큰 HTF resistance에서 즉시 실패: failed opposition을 만능 continuation으로 승격 금지.
- 같은 봉에서 rejection/failure/reclaim 순서 불명: 최선 순서 금지.
- tranche별 stop 때문에 주문 수가 늘어 비용이 성과를 먹음.
- CORE라는 이름으로 손실 포지션을 장기보유로 세탁.
- tactical exit/re-entry 반복으로 churn 발생.
- LONG reduce와 simultaneous SHORT hedge가 net은 비슷하지만 gross/margin/cost가 다름: 둘을 별도 정책으로 비교.
- target extension이 수익을 늘렸지만 tail giveback/회복시간을 크게 악화.
- 데이터 coverage가 특정 최근 구간에만 있어 5년 결과가 사실상 최근 데이터 전략이 됨.

## 13. 결과 저장 규격

권장 결과 디렉터리:

```text
pipeline/results/bt01_thesis_tranche_cross_playbook/<run_id>/
  manifest.json
  summary.json
  variants.csv
  campaigns.parquet|csv
  tranches.parquet|csv
  event_sequences.parquet|csv
  regret_matrix.json
  failed_opposition_report.json
  data_coverage.json
  README.md
```

manifest에는 `code commit, dirty state, data hashes/coverage, exact 5Y dates, symbols, timeframe profile, policy versions, costs, seeds, changed_components`를 기록한다.

## 14. 다른 세션에 그대로 줄 실행 지시

> `GPTfeedback/backtest_lab_candidates/BT01_thesis_tranche_cross_playbook_5y.md`를 읽고 현재 저장소의 AGENTS.md/PLAN.md/STRATEGY.md 및 기존 LAB/replay 구현을 먼저 조사하라. 현 paper-shadow/정본을 수정하지 말고 격리된 research branch/runner에서 B0~B8 5년 counterfactual을 구현하라. 기존 기능을 최대한 재사용하고, 각 variant의 changed component를 분리하라. 이용 가능한 PIT 데이터 coverage를 먼저 감사하고 부족한 자료는 DATA_UNAVAILABLE로 명시하라. LLM/뉴스는 이번 BT01에서 제외한다. 비용·부분체결·잔여재고·공유자본을 가능한 기존 모델로 포함한다. 결과는 문서 §13 규격으로 저장하고, B0 대비 B1~B8의 성과와 attribution/regret/failed-opposition cohort를 보고하라. 테스트/백테스트 때문에 현재 가동 중인 봇이나 paper DB를 건드리지 마라.`

## 15. 성공 판정은 미리 숫자로 꾸미지 않는다

BT01은 “B8이 B0보다 수익률이 높으면 성공”으로 끝내지 않는다. 최소한 개선이 어떤 component/tranche에서 왔는지 설명 가능해야 하고, 비용·turnover·drawdown·capital-time과 함께 봐야 한다. 한 variant가 특정 짧은 regime 하나에서만 폭발한 경우 전체 알파로 일반화하지 않는다.

첫 5년 실행은 **아이디어 탐색/구조 검증** 성격이다. 이 결과를 본 뒤 규칙을 수정하면 그 5년은 개발 데이터가 된다. 최종 승격 판단은 이후 동결 정책으로 별도 untouched/forward shadow에서 한다.

## 16. 관련 설계 문서

상세 철학과 구현 아이디어는 `GPTfeedback/0916_position_management_cross_playbook.md`를 함께 읽는다. 전체 프로젝트 목표 피드백은 `GPTfeedback/0916goalfeedback.md` 참고. 충돌 시 정본 `STRATEGY.md / PLAN.md / AGENTS.md`가 우선이며, 이 파일은 연구 제안이다.
