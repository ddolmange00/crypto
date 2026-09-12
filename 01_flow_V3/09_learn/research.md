---
type: research
status: active
updated: 2026-07-16
component: 09_learn
---

# 09_learn 자료조사

## 1. 핵심 판단

학습층의 가장 큰 위험은 모델 품질이 아니라 **관측 가능한 미래정보, 선택한 winner만 남긴 trial history,
비용 없는 체결, 중복 trade를 독립 표본으로 센 것**이다. 이 네 가지가 있으면 정교한 통계도 거짓 확신을
생산한다.

## 2. 기존 구현 검증

### 재사용할 자산

- `trade/learn/position_reconstructor.py`: fill/event에서 position을 재구성하는 중심 패턴.
- `trials_ledger.py`, `ci_stats.py`, `confidence_calibration.py`: trial/CI/calibration 토대.
- `trade_logger.py`, `trade_journal.py`, `data_rollup.py`, `archive_jsonl.py`: raw/rollup 분리 패턴.
- `ledger_venue.py`, attribution/hygiene tests: venue와 artifact 격리 지식.
- feature_ic, suppression_report, engine_health: factor와 차단 원인 계측.

### 확인된 결함

1. 기존 Goal은 전략×상황×등급만 핵심 귀속으로 삼아 regime, side, liquidity, event, fill quality를 놓친다.
2. DSR/PBO/FDR 이름은 있으나 fold, purge, trial count, threshold, final holdout 사용계약이 없다.
3. §7.4의 “절대 EV는 소액 라이브 확정”은 mainnet/real execution 영구 금지와 직접 충돌한다.
4. grade->공격 tier 보정 서술은 03/04/06의 grade-not-sizing 계약과 충돌한다.
5. multiple trade/fill/partial event와 correlated symbols를 raw n으로 세면 n_eff가 과대평가된다.
6. legacy self-evolution/threshold auto-apply 계열은 V3의 frozen AcceptanceSpec과 version activation 없이
   runtime 설정을 바꾸는 경로가 될 수 있어 그대로 이식할 수 없다.
7. JSONL은 append에는 적합하지만 position/event correction과 exactly-once join을 보장하는 유일 원장으로는
   부족하다. durable unique key와 reconciliation이 필요하다.

## 3. 외부 근거

### DSR

Bailey-Lopez de Prado의 Deflated Sharpe Ratio는 선택한 최고 Sharpe가 trial 수와 trial 분산 때문에 부풀고,
비정규 return의 skew/kurtosis가 표준 유의성 판단을 왜곡하는 문제를 보정한다. 선택되지 않은 trial 정보까지
필요하므로 성공 실험만 저장하면 계산 자체가 정직하지 않다.

- [The Deflated Sharpe Ratio](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)

### PBO

PBO는 in-sample 최적 설정이 OOS에서 median 이하가 되는 경향을 CSCV로 측정한다. 단일 holdout 수치보다
selection process 자체의 과최적화를 본다.

- [The Probability of Backtest Overfitting](https://davidhbailey.com/dhbpapers/backtest-prob.pdf)

### multiple testing

Harvey-Liu-Zhu는 factor zoo에서 전통적 t=2가 충분하지 않으며 multiple testing을 반영한 더 높은 hurdle이
필요함을 보였다. BH-FDR은 많은 factor/cell hypothesis의 false discovery 비율을 제어하는 보완 수단이다.

- [Harvey, Liu and Zhu, ... and the Cross-Section of Expected Returns](https://doi.org/10.1093/rfs/hhu056)
- [Benjamini and Hochberg, Controlling the False Discovery Rate](https://doi.org/10.1111/j.2517-6161.1995.tb02031.x)

### bootstrap

IID trade bootstrap은 momentum, volatility clustering, overlapping holding과 cross-asset correlation을 깨뜨린다.
stationary/moving block bootstrap을 사용하되 block length sensitivity를 보고해야 한다. bootstrap은 기존
정보의 불확실성을 추정할 뿐 n을 늘리지 않는다.

## 4. point-in-time 데이터 모델

예: funding rate가 12:00에 적용됐지만 12:00:02에 수신됐다면 12:00:01 decision feature로 사용할 수 없다.
각 source는 event_time뿐 아니라 observed/ingested/available time을 보존한다. backfill이 나중에 완전한 bar를
채워도 원 decision의 feature view에는 들어가지 않는다.

## 5. n_eff

표본 단위는 fill row 수가 아니다. 같은 position의 partial fills, 같은 BTC shock에 동시 진입한 alt positions,
overlapping holding period는 의존한다. n_eff는 다음을 함께 보고한다.

- unique decision/position count
- temporal autocorrelation-adjusted effective observations
- correlation cluster와 concurrent exposure-adjusted count
- regime/side cell count
- block-bootstrap effective blocks

정확한 estimator와 block length는 campaign AcceptanceSpec에 고정한다.

## 6. cost와 capacity

성과는 07 execution proof bundle을 사용한다.

- realized fee/funding/spread/slippage/impact
- passive missed fill과 cleanup cost
- partial/late fill, cancel risk, protection debt
- assumed/realized participation와 depth capacity
- size multiplier별 counterfactual impact stress

작은 shadow size에서 양의 edge가 보여도 capacity curve가 음전환하는 notional까지 확대하지 않는다.

## 7. 창의적 보완 아이디어

### 채택

1. **Decision-time time capsule**: 각 decision이 실제로 볼 수 있던 feature ids만 묶은 immutable manifest.
2. **Trial ancestry graph**: 어떤 실패/아이디어가 다음 parameter 후보를 만들었는지 연결해 암묵 trial을 센다.
3. **Shadow twin attribution**: 실행 decision은 하나로 유지하면서 동일 market stream에 counterfactual manage/
   execution policy를 replay해 opportunity cost를 분해한다.
4. **Capacity-adjusted edge surface**: cell별 point edge가 아니라 notional×liquidity state에 따른 net_R LCB 곡선.
5. **Negative evidence budget**: missing regime/side cell과 failed holdout을 삭제하지 않고 deployment 제한으로 변환.
6. **Data lineage checksum**: raw segment/feature view/fold/report가 동일 digest chain을 가져 재생산성을 검증.
7. **Parameter expiry**: accepted prior도 regime drift와 충분한 새 evidence 뒤 재검토 날짜를 가진다.

### 기각

- 소액 live/mainnet으로 절대 EV 확정.
- 실패 trial 삭제 후 DSR.
- random k-fold로 overlapping labels 분할.
- gross R/PF로 tier 확대.
- full MLE로 극소표본 cell 확정.
- LLM이 acceptance나 parameter activation 결정.
- shadow winner를 수익 보장으로 표현.

## 8. 기존 파일 처분

| 자산 | 판정 | 처리 |
|---|---|---|
| position_reconstructor | EXTRACT/REWRITE | V3 event schema, exactly-once fill, dual R |
| trade_logger/journal | EXTRACT | canonical event envelope adapter |
| JSONL rollup/archive | KEEP AS EXPORT | authoritative ledger projection으로 강등 |
| trials_ledger/ci_stats | EXTEND | frozen spec, all trials, holdout access, n_eff |
| feature_ic | REWRITE | point-in-time/purge/FDR/cell provenance |
| self_evolution/auto_apply | DELETE-AT-CUTOVER | proposal + explicit version activation으로 교체 |
| LLM reviewers | EXTRACT | bounded hypothesis/summary producer |
| grade tier feedback | DELETE | edge/capacity LCB numeric prior feedback로 교체 |

## 9. AcceptanceSpec tests

1. future available_at feature 주입 시 hard fail.
2. corrected event가 원 row를 mutation하지 않음.
3. duplicate/out-of-order partial fill replay accounting parity.
4. fee/funding/cost 누락 report가 acceptance 불가.
5. purge/embargo가 overlapping horizon을 제거.
6. unlogged trial/second holdout access가 campaign invalidation.
7. block vs IID bootstrap sensitivity와 deterministic seed.
8. sparse/unknown deployment cell은 ACCEPT가 아닌 INCONCLUSIVE/RESTRICT.
9. DSR/PBO/FDR threshold 하나라도 실패하면 numeric prior 미승격.
10. learning code에서 broker/mainnet/hard-cap mutation import 0.

## 2026-09-11 연구 보강판 구현 대조

[보강 연구](../../pipeline/results/session_20260911_algorithm_research.md) §4.1/4.6의 반례를 기존
`attribution → exit_review → daily_self_review/capture_audit/Desk`에 대조했다. 종결 수량·비용 배분과
펀딩 완전성이 확인되면 종결 현금은 산출할 수 있지만, 결정 표본의 EntryR 극값에는 수량 변화·실행 가능한
book·당시 비용 경로가 없다. 따라서 `cash_capture.v1`은 terminal-only이고 비율은 미측정이며, 역사
BlendedR/EntryR 진단은 별도로 보존한다. 이는 수익 효과의 증거가 아니다.

계좌 대사에서는 `effect_store`의 소급청산이 이후 관측된 funding을 계좌에서 역보정하면서 원문 행을
보존한다는 계약을 확인했다. raw SUM만으로 대사하면 오탐·미탐이 생겨 observed_at/종결 수량을 결속했다.
실행·검수·남은 현금 경로 계약은 [1차 구현 결과](../../pipeline/results/session_20260911_algorithm_improvements.md)가 소유한다.

