# Session 2026-09-16 — LAB infra-erratum fix (R6 blockers F1/F2/F3 only)

> 승인 범위: R6 adversarial audit blocking infra defects만 수정. 전략/파라미터/acceptance
> outcome 변경 없음. production / C-E1(HOLDOUT/final OOS 포함) 무접촉.
> 브랜치: `feature/lab-r6-validation`. 커밋 없음(대표님 OK 대기).

## 1. 목표

- F1: same-bar entry→exit lookahead 제거 + execution chronology 명시 강제.
- F2: cross-asset pooled PnL의 qty=1 raw-notional 오염 제거 (equal-notional normalized
  기준, raw-dollar pooling은 evidence gate에서 금지).
- F3: sparse correlation gate에 minimum joint observations/effective sample gate 추가.
  표본 부족은 independent PASS가 아니라 INCONCLUSIVE.
- 기존 Phase-1 verdict 소급 수정 금지 → `INVALIDATED_BY_INFRA_ERRATUM`으로 보존.
- golden parity 영향 명시 + 전체 LAB regression + R6 최소 재현 7건 중 관련 blocker 재검증.

## 2. 변경 파일 (infra only, 전략/파라미터/threshold 불변)

| 파일 | 변경 |
|---|---|
| `research/lab/strategy_campaign_bt/execution/fills.py` | `earliest_executable_pos(p)=p+1` + chronology 계약 docstring |
| `research/lab/strategy_campaign_bt/experiments/baseline.py` | 신호봉 close 확정 → 다음 봉 open 체결(`bars[e].open`+slip), ATR·무효화는 신호봉(`p`) 기준, `entry_time=e`, `i<entry_time` tripwire. pyramid/build는 loop 순서상 이미 다음 봉부터 해소되므로 유지 |
| `research/lab/strategy_campaign_bt/experiments/portfolio.py` | 동일 chronology (`i-1` 신호 → `i` open 체결, ATR(`i-1`), `bar.idx<entry_idx` tripwire) + raw-pool ban 주석 |
| `research/lab/strategy_campaign_bt/alpha/validate.py` | F2: `INFRA_ERRATUM`, `normalizing_scale`/`normalized_ev`/`pooled_evidence_normalized`/`require_no_raw_pool_evidence`. F3: `RHO_MIN_OBS_EACH=10`/`RHO_MIN_UNION=20`(# unverified initial, infra guard), `correlation_gate`→PASS/FAIL/INCONCLUSIVE, `combine`에 `rho_decision`/`rho_gate` 추가(기존 키 유지) |
| `research/lab/strategy_campaign_bt/alpha/pipeline.py` | `_pool_reports`=RAW screening-only 명시(보존), `_pool_reports_normalized` 추가, ledger에 `_pooled_map_normalized`+`_pooling_note` 추가(기존 `_pooled_map` 유지), 후보행에 `rho_decision`/`rho_gate`/`standalone_ev_normalized` 추가 |
| `research/lab/strategy_campaign_bt/alpha/zoo/runner.py` | pooled/cost/rho에 normalized+gate 병기(구 키 유지), verdict cost gate→`cost_tv_normalized[2.0]`, rho gate→전 자산 `PASS` 필요(INCONCLUSIVE≠PASS), combos에 sample-gate 부적격 제외 + `pair_rho_decision_tv` 추가 |
| `research/lab/strategy_campaign_bt/tests/test_infra_erratum.py` | 신규. 아래 §4의 7건 |

무접촉: `adapters/c_e1.py`, `playbooks/pb01.py`, `config.py::CE1FrozenParams`,
`validation/holdout_lock.py`, `run_final.py`, `data/c1_golden.json`(재생성 안 함),
`alpha/ledger.json`, `alpha/zoo/ledger_zoo.json`, HOLDOUT manifest/lock(부재 유지).

## 3. 실행한 테스트와 결과

- 신규 `tests/test_infra_erratum.py` — **7 passed** (`--basetemp=C:/pt/err1`):
  F1 baseline same-bar 해소 / F1 portfolio same-bar 해소 / F1 next-open fill+신호봉 ATR /
  F1 최종봉 신호 무체결 / F2 raw-ban+정규화 균등 / F3 sparse INCONCLUSIVE / F3 denom-0 INCONCLUSIVE.
- 전체 LAB `research/lab/strategy_campaign_bt/tests` — **53 passed, 1 failed**
  (`--basetemp=C:/pt/r6a2`). 유일한 실패는 `test_c1_golden_parity_holds`(예상된 파급, §5).
  `test_portfolio_matches_baseline_single_slot`은 통과(양 엔진 일치 유지).
- `research/lab/r4_portfolio/tests` — **9 passed** (`--basetemp=C:/pt/r6b2`).
  `research/lab/r3_execution/tests`는 현 트리에 테스트 파일이 없어 0건(수집 0, 실패 0).
- R6 최소 재현 7건 중 관련 blocker 재검증: 위 신규 7건이 F1(4건)·F2(1건)·F3(2건)을
  직접 재검증하며 전부 통과. F1 probe 구 재현(`entry==exit==70 STOP`)은 더 이상 재현되지 않음
  (entry=71, signal-bar low 90 미사용). F2 BTC 98% raw 독식은 정규화 후 균등(합성 1% 무브:
  raw BTC share>99% → normalized 0.01≈0.01). F3 sparse rho≈+0.0018은 INCONCLUSIVE.
- `safety_invariant_check.py` (변경 5파일 대상): 120s 타임아웃으로 미완료. 에디트 시
  hook denial 없음. LAB 백테스트 변경이라 실주문 경로 없음.

## 4. R6 최소 재현 7건 매핑 (신규 테스트 ID)

1. `test_f1_baseline_no_same_bar_entry_exit`
2. `test_f1_portfolio_no_same_bar_entry_exit`
3. `test_f1_entry_fill_uses_next_open_with_signal_bar_atr`
4. `test_f1_last_bar_signal_has_no_executable`
5. `test_f2_raw_pool_banned_and_normalized_balanced`
6. `test_f3_sparse_series_is_inconclusive_not_pass`
7. `test_f3_zero_variance_is_inconclusive_not_pass`

## 5. golden parity 영향 (재생성 없이 실측만)

- `parity.verify` → **4 problems** (수정 전 0): `trade structure differs at entry 65`,
  `fees differs: live=0.243002 golden=0.243014`,
  `ev differs: live=2.382163 golden=2.405145`,
  `equity differs: live=10002.382163 golden=10002.405145`.
- fixture 2 trades 유지, entry index +1 이동(64→65, 132→133). 구 2번째 trade는
  same-bar entry→exit(132→132 STOP)였고, 수정 후 133→134 STOP으로 해소 — F1 제거의
  직접 증거. `c1_golden.json`은 미재생성(C-E1 freeze 절차·별도 승인 필요, R6 §6 인계와 동일).

## 6. Phase-1 verdict 보존

- `alpha/ledger.json`(후보 verdict 행 없음 상태 그대로), `alpha/zoo/ledger_zoo.json`
  (Z1 WEAK 등 기존 verdict 바이트 동일) 모두 **무수정**. 신규 필드 없이 코드만 변경했으므로
  재실행 없이는 구 verdict가 그대로 남는다.
- 구 Phase-1 verdict 전체를 **`INVALIDATED_BY_INFRA_ERRATUM`**으로 선언한다:
  F1 lookahead 엔진 + raw pooled ranking + vacuous rho PASS 위에서 산출된 모든 TV/pooled
  근거는 증거로 인용 금지(특히 A3/BTC +3610 n=4류 tiny-n, pooled oracle map BTC 98%).
- 다음 LAB이 frozen-REAL 기준으로 post-fix 수치를 산출하기 전까지 어떤 후보도 인용 금지
  (R6 §6 인계 유지).

## 7. 남은 위험·인계

1. golden 재생성은 C-E1 freeze 절차 + 대표님 승인 후 별도 수행. 그 전까지 `require_parity`
   진입점(`run.py`/`run_alpha.py`/`run_final.py`)은 parity FAIL로 결과 생성을 거부한다(정상).
2. `RHO_MIN_OBS_EACH=10`/`RHO_MIN_UNION=20`, equal-notional scale(세그먼트 첫 close)은
   `# unverified initial` infra guard다. 튜닝이 필요하면 별도 승인·증거 하에.
3. pyramid/build 진입가(당일 close)는 유지했다. loop 순서상 해소는 다음 봉부터라
   same-bar lookahead는 없으나, 엄밀한 next-open 통일을 원하면 후속 승인 필요.
4. 외부 검수(§11: 전략·시나리오·포지션관리 변경 시 codex/grok)는 미수행. 커밋 전
   대표님이 검수 채널을 지정하면 브리핑 후 반영한다.
5. 커밋 없음. 대표님 OK 시 ⑥ 커밋 + ⑦ 전체 회귀 1회(저우선순위) 수행.
