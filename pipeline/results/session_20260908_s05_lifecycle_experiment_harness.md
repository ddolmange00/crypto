# S05 — 거래 생애·실험 검증 하니스

- 일자: 2026-09-08 KST
- 브랜치: `feature/v2-rebuild` (착수 HEAD `923bebda`; 세션 중 S07/S08 문서 커밋으로 `cb47d3e3` 로 전진 — 소스 충돌 없음)
- 범위: 리플레이 생애 하니스(진입→부분청산→완전청산→성숙 복기→excursion 값), W_d 일별 평가자산 재구성, paired block 산출기, trial·holdout 계보 배선, 승격 평가 분리, A/B 대조 실험 러너 + 짧은 창 1회 실행
- 비범위: 성과 주장, 정책 변경, `P/execute/**`·`P/infra/kill.py`·`P/risk/**`·`P/manage/**`·`scripts/ops/**`·`P/replay/{transport,clock}.py` 수정, 운영 데이터·설정·봇 재기동, commit

> **2026-09-08 검수 반영(§10) 이후**: 아래 §3~§9 중 W_d 달력일 계약 · paired block 판정 규칙 ·
> 계보 결속 키 · acceptance 생산 목록 · A/B 실행 수치는 §10 이 갱신했다. 충돌하면 **§10 이 권위**다.

## 0. 한 줄 결론

리플레이가 **거래 한 건의 생애 전체를 값으로** 밟고(복기 verdict·excursion 행이 손계산과 일치), 성적표가 그 값을 해석할 수 있는 좌표(성숙 지평·평가 용도·pending·W_d)를 싣게 됐다. 승격 판정은 만들지 못한 입력을 이름으로 돌려주는 INCONCLUSIVE 로 분리했고, A/B 러너는 두 소스 트리의 W_d 를 paired block 으로 판정한다 — 이 슬라이스의 실행 결과는 성과 근거가 아니다.

## 1. 변경·신설 파일

### 신설 (2개 — 프롬프트 허용 범위)

| 파일 | 역할 |
|---|---|
| `00_auto_trade/src/auto_trade/learn/paired_block.py` | 순환 블록 부트스트랩 단측 구간·판정 산출기 (R4 §4 비교 계약) |
| `00_auto_trade/src/auto_trade/replay/experiment.py` | A/B 대조 실험 러너 (두 소스 트리 → W_d → Δℓ_d → paired block) |

### 수정

| 파일 | 변경 |
|---|---|
| `P/replay/driver.py` | 성숙 지평 런 파라미터 2개 + `run_id` 편입 · `ReplayReview` 리포트 절 · 연구 계보 게이트(`_bind_trial_lineage`·`trial_lineage_key`) · `REPORT_VERSION` 7→8 |
| `P/replay/report.py` | census 4번째 상태 `pending` · `reconstruct_daily_equity`(W_d 순수 함수) + `daily_equity` 절 · `acceptance` 절 · `QUANT_REPORT_VERSION` 2→3 |
| `P/replay/universe.py` | `manifest_refs`(데이터셋 정체만 읽는 SSOT — 계보 게이트가 로드 전에 쓴다) |
| `P/replay/batch.py` | 인라인 manifest 읽기를 `manifest_refs` 로 통일(이원화 제거) |
| `P/app/bootstrap.py` | `markout_horizon_bars`/`markout_wait_deadline_seconds` 리플레이 전용 seam + 구조적 게이트 |
| `P/learn/acceptance.py` | 게이트 표 `ACCEPTANCE_GATES` 추출(SSOT) + `evaluate_partial_acceptance` |
| `P/learn/trials.py` | holdout **정체** 봉인(캠페인 id 변경 회피 차단) + in-memory 구현의 봉인 계약 동기화 |
| `P/learn/__init__.py` | `paired_block`·`evaluate_partial_acceptance` 재수출 |
| `T/replay/test_driver.py` | 생애 데이터셋 확장(`lifecycle=True`) · 픽스처 결정론(zip mtime 고정) · 펀딩 픽스처 월 전체 · 생애/계보 테스트 12건 |
| `T/replay/test_report.py` | W_d 손계산·결측·파산·창 부족 4건 + acceptance 분리 1건 + census 4상태 반영 |
| `T/learn/test_paired_block.py` | 신설(테스트) — 결정론·pair 규칙·파산 분리·검정력 sanity·퇴화 표본 10건 |
| `T/replay/test_experiment.py` | 신설(테스트) — A/B 러너의 전제 3거절 + W_d→Δℓ_d 변환 5건 |

## 2. 생애 하니스 oracle 대조표

창 = `build_scripted_dataset(lifecycle=True)`(BTCUSDT 합성 10일), 5m 스텝, warmup 2552, 60 좌표 (`2026-06-09T20:45Z` ~ `2026-06-10T01:40Z`), 번들 매뉴얼 = `+0.5R 에서 40% 부분청산`, 성숙 지평 = 6봉 / 600s.

| 항목 | 손계산 oracle | 실행값 | 일치 |
|---|---|---|---|
| 진입 | 0.206 @ 74,075.05996281975 (21:10) | 동일 | ✅ |
| 부분청산 수량 | 원 수량 × 선언 분수 = 0.206 × 0.4 = **0.0824** | 0.0824 (`playbook:trend_alive`, 21:45) | ✅ |
| 잔량 항등식 | Σ청산수량 = 0.0824 + 0.055476548010933935 + 0.06812345198906605 = **0.206** | 진입 수량과 동일 | ✅ |
| 완전종결 | 열린 포지션 0 · `positions_closed` 1 | 동일 (최종 청산 = `protective_stop`, 00:15) | ✅ |
| 비용(수수료) | Σfee = 7.629731176170434 + 3.0591523656042563 + 2.067781445249182 + 2.525901347100708 = **15.28256633412458** | `economics.fees_paid` 동일 | ✅ |
| 비용(펀딩) | Σallocated_funding = −0.04146896928263917 + −0.05092258691736083 = **−0.0923915562** | `economics.funding_pnl` 동일 | ✅ |
| net-R | Σnet_pnl / Σinitial_risk_cash = 30.83300567710014 / 68.69448411365127 = **0.4488425246208796** | `economics.net_r_sum` · `exit_reviews.realized_net_r` · `position_excursions.net_r` 3곳 동일 | ✅ |
| 현금 항등식 | seed + Σrealized − Σfee | `shadow_account_state.cash_balance` 동일 | ✅ |
| 펀딩 항등식 | Σ`shadow_funding_settlements.funding_amount` | `shadow_account_state.funding_pnl` 동일 | ✅ |

**excursion 값 손계산** — 결정 저널 4행(`favorable_r`, `max_favorable_r`)에서 선언 산식(`learn/excursion_stats.derive_excursion`)으로 다시 계산:

| 좌표 | favorable_r | max_favorable_r | peak = max(둘) |
|---|---|---|---|
| 21:09:59.999 | −0.0333163917074207 | 0.0 | 0.0 |
| 21:19:59.999 | −0.15845569671736764 | 0.2657224651244334 | 0.2657224651244334 |
| 21:44:59.999 | 0.56182251249285 | 0.56182251249285 | 0.56182251249285 |
| 00:04:59.999 | 1.4462242338812261 | 2.1082960230041268 | 2.1082960230041268 |

| 지표 | 손계산 | 저장값(`position_excursions`) | 일치 |
|---|---|---|---|
| `sample_count` | 4 (양쪽 읽기가 다 있는 틱) | 4 | ✅ |
| `mfe_r` | max(peak) = **2.1082960230041268** | 2.1082960230041268 | ✅ |
| `mae_r` = max(0, −min favorable) | −(−0.15845569671736764) = **0.15845569671736764** | 0.15845569671736764 | ✅ |
| `peak_giveback_r` = max(peak−favorable) | 2.1082960230041268 − 1.4462242338812261 = **0.6620717891229007** | 0.6620717891229007 | ✅ |
| `time_to_peak_seconds` | 21:10:00 → 00:04:59.999 = **10,499.999** | 10499.999 | ✅ |
| `holding_seconds` | 21:10 → 00:15 = **11,100.0** | 11100.0 | ✅ |
| 귀속 폐포 | 진입 체결의 `execution_order_facts` 셀 | `A5_htf_day_pullback / trend / long / day / crypto-majors` 동일 | ✅ |

**반복 복기 중복 0**: 복기 레인은 60 좌표 전부에서 돌고 성숙(00:25) 이후로도 계속 호출되지만 `exit_reviews` 1행 · `position_excursions` 1행. `reviewed_at`(00:25) = 첫 성숙 좌표이지 창의 마지막 좌표가 아니다.

**미래 markout 유입 금지**: 청산 후 가격이 계속 하락해 `markout_final_r = −1.5206253785307613` 인데, in-trade `mae_r` 는 0.15845569671736764 로 그 크기가 아니다. 복기가 접은 결정 record 는 전부 `observed_at ≤ closed_at`(`as_of=min(now, closed_at)`).

**두 개의 픽스처 결함을 먼저 봉합해야 값이 나왔다** (둘 다 §3-O 생산자↛소비자):
1. `_funding_csv` 가 월의 **앞 5일치(15행)** 만 실어서, `FundingSchedule.expected_between` 이 마지막 행에서 앞으로 투영하며 "이미 지난 8h 경계 13개가 전부 미정산" 으로 봤다 → 청산 체결의 `funding_complete` 가 영원히 0 → 복기 무기한 보류(excursion 0행). 그 달 전체를 싣도록 고쳤다.
2. `_zip_bytes` 가 zip 엔트리에 벽시계를 구워서 **같은 픽스처의 두 빌드가 다른 sha256** 이었다(실측: 117 파티션 전부 상이, 크기 동일) → manifest digest → universe digest → `run_id` 가 전부 갈렸다. mtime 을 1980-01-01 로 고정했다(배치의 tar 스냅샷과 같은 처방).

## 3. W_d 재구성 함수·테스트

`report.reconstruct_daily_equity(fills, settlements, marks, seed_equity, window_start, window_end)` — 순수 함수(I/O 0). 정의는 리듀서의 그 식 하나(`risk/portfolio_reducer.py:337` `equity = cash_balance + funding_pnl + unrealized_pnl`)를 오프라인에서 재구성한다:

- `cash(t) = seed + Σ(realized_pnl − fee_quote)` (체결 평면; 원장 갱신식 `effect_store.py:9540-9549` 과 동일 항등식)
- `funding(t) = Σ funding_amount` (`shadow_funding_settlements`, `settlement_at` 우선·없으면 `observed_at`) — **(§10 갱신)** 소급 청산 뒤 **인식된**(`observed_at` > 청산 체결 `observed_at`) 정산은 제외한다(라이브 역보정과 같은 규칙)
- `unrealized(t) = Σ qty × (mark − 가중평균진입가) × (롱 +1 / 숏 −1)`, 마크는 `observation_snapshots` 를 PIT(`_value_at`)로
- 자정 좌표는 `replay/universe._kst_midnight_coordinates` 재사용(재발명 0 — 런이 실제로 밟는 그 순간)

규율: 전체 KST 달력일(무거래일 포함) · 마크 결측이면 그 날은 **결측**(0 채움·마지막 값 끌기 금지, 리듀서의 `MarkUnavailable` 과 같은 fail-closed) · 결측은 ℓ_d 사슬을 끊는다 · 계좌 ≤ 0 은 **terminal `bankrupt`** 이고 유한 수익률로 바꾸지 않는다 · 완전한 KST 일이 창에 없으면 `available=False` + 사유.
**(§10 갱신)** 완전한 하루 = 시작 자정과 끝 자정이 **둘 다** 창 안 → 첫 행은 두 번째 자정으로 끝나는 날이고 기준선 `W_0` 는 첫 자정 자산이다(자정 2개 미만이면 `available=False`). 마크는 `observed_at` 과 `captured_at` 이 **둘 다** 그 자정 이하인 행만 쓴다(S0). funding 은 소급 청산 뒤 인식된 정산을 라이브 원장과 같은 규칙으로 뺀다.

테스트 4건(`T/replay/test_report.py`, 전부 손계산):

| 테스트 | 손계산 |
|---|---|
| `test_daily_equity_matches_the_hand_computed_marked_identity` | **(§10 갱신)** 기준선 W_0 = 9,999 + 0 + 10 = **10,009.0**(첫 자정, 앞 토막이라 행 아님) · 첫 행 W_1 = 10,017.8 + (−2.0) + 0 = **10,015.8**, ℓ_1 = ln(10,015.8/10,009) · 무거래일 W_2 = 10,015.8, ℓ_2 = 0 |
| `test_a_midnight_without_a_mark_for_an_open_position_is_missing_not_zero` | 마크 부재 → equity `None` + 사유, 다음 날 ℓ_d 도 `None`, `missing_days=2` |
| `test_a_bankrupt_account_is_a_terminal_row_not_a_finite_return` | seed 900, 실현 −1,000 → equity **−100.0**, terminal `bankrupt`, 이후 날도 terminal |
| `test_a_window_without_a_full_kst_day_says_so_instead_of_inventing_one` | `available=False` + "full KST calendar day" 사유 |
| **(§10 신설)** `test_a_window_with_a_single_midnight_carries_no_complete_calendar_day` | 자정 1개(1분 창) → `available=False` |
| **(§10 신설)** `test_a_mark_captured_after_the_midnight_is_not_in_that_midnights_equity` | 자정 뒤 수집 마크 150.0 배제 → W_0 = **10,010.0**(구판 10,050.0) |
| **(§10 신설)** `test_funding_recognised_after_a_backdated_close_never_reaches_the_equity_path` | 소급 청산 뒤 인식분 −5.0 배제 → funding **−1.0**(구판 −6.0) |

실런 교차 확인: 생애 런의 오프라인 현금·펀딩 합계가 `shadow_account_state` 의 `cash_balance`/`funding_pnl` 과 일치(§2 표 마지막 두 행) — W_d 가 딛는 항등식이 합성 픽스처가 아니라 실제 원장에서도 성립한다.

## 4. paired block API · 결정론/검정력 sanity

```
paired_block_bootstrap(a, b, *, days, alpha=0.0125, block_length=None,
                       resamples=10_000, seed) -> PairedBlockResult
```
반환 필드: `mean_diff`, `lcb_one_sided`, `ucb_one_sided`, `block_length`, `block_length_rule`, `resamples`, `n_days`, `bankrupt_days`, `unpaired_days`, `seed`, `alpha`, `verdict ∈ {PASS, REJECT, INCONCLUSIVE}`.

- **pair 규칙**: 양쪽에 유한값이 있는 날만 pair. 한쪽이라도 `-inf`(파산 terminal)면 `bankrupt_days` 로 분리(유한 평균에 섞지 않는다). 결측·키 부재는 `unpaired_days`.
- **블록 규칙 선언**: circular, `b = max(1, round(n^(1/3)))`. 자동 추정 금지(데이터로 b 를 고르면 그 선택 자체가 자유도) — 결과가 `block_length` 와 `block_length_rule`("circular:b=…" 또는 "explicit")을 인용한다. b 가 표본보다 길면 표본 길이로 자른다(재표본이 원 표본 사본으로 굳어 분산 0 이 되는 것 방지).
- **난수**: `random.Random(seed)` 하나. 전역 상태 미사용.
- **판정**: `lcb > 0 → PASS` · `ucb < 0 → REJECT` · 그 밖 `INCONCLUSIVE`(0 을 품거나 pair 0).
  **(§10 갱신)** 파산 팔이 판정을 지배한다(B 파산=`REJECT` · A 파산·B 생존=`PASS_BY_SURVIVAL` · 둘 다=`INCONCLUSIVE`) · pair 가 `ceil(log2(1/α))`(α=0.0125 → 7일) 미만이면 `INCONCLUSIVE` · 판정은 `alternative` 가 선언한 **한쪽 경계만** 읽는다(총 오류예산 = α). 사유는 `verdict_reason` 이 싣는다.

테스트 8건 (`T/learn/test_paired_block.py`):

| 성질 | 확인 |
|---|---|
| 결정론 | 같은 (a,b,days,seed) → `as_document()` 동일. 전역 `random.seed(999)` 로 흔들어도 동일. 다른 seed 는 구간이 달라지되 `mean_diff` 는 불변 |
| 블록 규칙 | n=27 → `block_length=3` (= round(27^(1/3))), 명시 지정 시 `block_length_rule="explicit"` |
| pair 규칙 | 6일 중 pair 3 / unpaired 3, `mean_diff=0.01` |
| 파산 분리 | 4일 중 bankrupt 2 / pair 2, 평균은 유한 |
| pair 0 | `INCONCLUSIVE` + `mean_diff/lcb/ucb` 전부 `None`(0 으로 지어내지 않는다) |
| 검정력 sanity | 60일 결정론 표본, 효과 +0.02 → `lcb > 0` **PASS** / 효과 −0.02 → `ucb < 0` **REJECT** |
| 거짓 승격 방지 | 동일 두 계열(차이 0) → `INCONCLUSIVE` (PASS 아님) |
| 계약 위반 | alpha·resamples·block_length·seed 타입·날짜 중복 전부 `PairedBlockRefused` |

## 5. holdout 배선 · 회피 불가 테스트

배선: `run_replay(..., trial_ledger=, campaign_id=, holdout_reason=)`. 게이트는 **`load_universe` 앞**에 있다 — `manifest_refs` 로 manifest 만 읽어 유니버스 digest 를 얻고, 시리즈 바이트는 게이트 통과 전에 열리지 않는다. 연구 런은 `append_trial`(정체 기록)만 하고, 홀드아웃 런은 `open_final_holdout`(계보 행 + 1회 열람·봉인을 **한 트랜잭션**) 하나로 간다 — **(§10 갱신 R4)**. 봉인은 기존 `learn/trials` 것을 그대로 쓴다(신설 0).

**결속 키** = `trial_lineage_key(refs, config_digest, runtime_source_digest)` → (universe digest, config digest, runtime source digest). trial_id 는 이 셋 + campaign 의 내용 해시다.

**(§10 갱신)** 데이터 축은 `universe_digest` 가 아니라 **이름을 뺀 내용 정체**(`universe_data_identity` = `DatasetManifest.content_digest` 집합)다 — `universe_digest` 는 `dataset_id` 를 먹어서 manifest 이름만 바꾼 사본이 새 구간으로 보였다. trial_id 에는 **번들**도 들어간다(스윕 19런 = 19 trial). 그리고 trial 기록(다중)과 최종 holdout 열람(데이터 정체당 1회, `final_holdout=True` 인 런만)이 분리됐다 — 원장을 준 연구 재생은 봉인을 쓰지 않는다.

| 회피 경로 | 차단 근거 | 테스트 |
|---|---|---|
| 재실행 | 캠페인 봉인(`campaign is sealed`) — **데이터 로드 0회** 를 로더 감시로 확인 | `test_the_holdout_gate_runs_before_a_single_dataset_byte_is_read` |
| 재시작 | 새 `SqliteTrialLedger` 핸들로도 봉인 유지(사실은 파일에 있다) | `test_a_restart_does_not_return_a_spent_holdout_to_unused` |
| 캠페인 id 변경 | **holdout 정체 봉인 신규** — 같은 `final_holdout_id` 를 다른 캠페인이 다시 열 수 없다 | `test_a_new_campaign_id_cannot_reopen_the_same_holdout` |
| 데이터 별칭 변경 | 결속 키가 경로·id 가 아니라 **내용 digest** — 같은 바이트를 다른 폴더로 복사해도 같은 구간 | `test_a_dataset_alias_cannot_disguise_the_same_window_as_new_data` |
| 모드 라벨만 쓰기 **(§10 갱신 R4)** | `append_trial` 은 연구 행만 받는다 — `final_holdout` 행은 열람과 한 트랜잭션(`open_final_holdout`)에서만 생긴다 | `test_a_final_holdout_row_cannot_be_written_without_opening_the_holdout` |

부수 발견(봉합함): 기존 `learn/trials` 의 봉인 키가 `campaign_id` 하나뿐이라 **새 캠페인 id 로 등록하면 이미 열어 본 구간을 다시 열 수 있었다**(`holdout_access` 에 `holdout_id` 유일성 없음). 같은 트랜잭션 안에서 `holdout_id` 대조를 추가해 닫았다. 또한 `InMemoryTrialLedger.append_trial` 에는 봉인 검사 자체가 없어 두 구현의 계약이 갈라져 있었다(S2 latent_coupling) — 동기화했다.

## 6. acceptance 생산/INCONCLUSIVE 목록

`evaluate_partial_acceptance(spec, produced, unproduced=…)` 를 신설하되 **게이트 표는 하나**다(`ACCEPTANCE_GATES` 추출 → `evaluate_acceptance` 와 공유, 비교식·순서·사유 어휘 불변 — 기존 10건 테스트 그대로 통과).

| 생산 | 출처 |
|---|---|
| `n_eff` | `learn/effective_n.effective_sample_size` (종결 트레이드) — **(§10 갱신) 군집 축 = 라이브 조립의 상관 클러스터 맵**(`app/bootstrap.correlation_clusters_for`). 심볼 축은 동시 보유를 독립 표본으로 세어 유효표본을 부풀렸다 |
| `calendar_days` | W_d 경로의 달력일 수 |
| `max_drawdown_fraction` | W_d 경로의 최대 낙폭(미실현 포함 — 실현 곡선 낙폭이 아니다) |
| `max_drawdown_duration_days` | W_d 경로의 최장 낙폭 지속 일수 |
| ~~`expected_shortfall_r`~~ | **(§10 갱신) 미생산으로 강등** — 임계 단위가 R 인데 잰 것은 일 로그수익이다. 잰 값은 `acceptance.observed.expected_shortfall_daily_log`(정렬한 일 로그수익 하위 5% 평균, 부호 그대로) |

W_d 가 없는 창(완전한 KST 일 0)에서는 위 넷도 **미생산으로 강등**된다.

| 미생산 (임의 통과값 금지) | 왜 만들 수 없나 |
|---|---|
| `dsr_probability` · `pbo` · `bh_q` | 다중 시험 보정은 **시도 전량의 계보**를 요구 — 이 리포트는 런 하나만 본다 |
| `worst_core_cell_net_r_lcb` | 셀별 하한은 졸업 평면(`learn/calibration`)의 산출 |
| `base_cost_passed` · `stressed_cost_passed` | 비용 스트레스는 다른 비용 가정으로 창을 **다시 돌려야** 나온다 |
| `outer_fold_direction_consistent` · `holdout_direction_consistent` | 캠페인 축(폴드 간 부호 일관)이지 런 축이 아니다. 같은 이름의 `split` 은 이 창을 둘로 자른 것이라 외부 폴드가 아니다 |
| `reported_capacity_notional` · `reported_fill_rate` | 이 런의 체결은 **모델 북** 위에 선다(`fidelity.execution == MODELED`) — 모델 체결률을 실측으로 보고하면 그 자체가 거짓 증거 |
| `net_r_lcb` · `profit_factor_lcb` | 리포트가 내는 것은 **점추정**이고 기준이 요구하는 것은 **하한** — 점추정을 하한 칸에 넣는 것은 불확실성을 0 으로 선언하는 것 |
| `regime_coverage` | 선언된 레짐 모집단이 있어야 분모가 선다 — 런은 자기가 만난 레짐만 안다 |

판정 = 항상 `inconclusive`, 사유에 `metric_not_produced:<field>` 가 미생산 축마다 하나씩. **모드 라벨**은 두 자리에 실린다: 드라이버 리포트 `review.evaluation_mode`(연구 재생 / 승격 평가 — 계보 원장을 열었는가), quant 리포트 `acceptance.mode`.

## 7. A/B 러너 1회 실행 결과

### 구현 A 고정 방식 (정직한 한계 먼저)

`a8687d18` 을 통째로 체크아웃하면 그 트리엔 S04/S05 하니스가 없다. 그래서 **S03 축만 되돌린
하이브리드**를 만들었다: 현재 트리를 복사한 뒤 `a8687d18` 의 결정 파일만 덮어썼다 —
`app/{entry_execution,entry_service,opportunity_gate,manage_execution}.py` ·
`entry/{execution_policy,models}.py` · `risk/{engine,management,models,sizing,edge_policy}.py` ·
`scenario/{arbiter,feasibility,feasibility_builder,geometry,materializer}.py` ·
`scenario/geometry_primitives/{ladder,structural_target}.py` · `risk/economic_geometry.py` 제거 ·
`app/bootstrap.py` 는 `a8687d18` 판 + S05 성숙 seam 이식(그 파일의 `a8687d18`→HEAD diff 는 9 hunk
전부 S03 배선이라 이 이식이 곧 "S03 만 되돌림"이다).

**따라서 이 실행이 재는 것은 "pre-S03 전체" 가 아니라 S03 축 하나다.** S01·S02·S04·S08 은 두
팔에서 동일하고, 두 팔의 하니스(`replay/**`·`learn/**`)도 동일하다. 이것은 R1 §6 이 원한 축
(pre-S03 A vs S03 B)과 같지만, "옛 커밋 전체 재현" 은 아니다 — 그렇게 읽으면 안 된다.

### 실행 조건

BTCUSDT(2021-08-01~2026-07-30) + ETHUSDT(2021-12-01~2026-07-30) 교집합, 5m 스텝, warmup 6048,
`max_ticks=300`, 출력 `%TEMP%` 격리. 계획 좌표 300(봉 297 + 펀딩 3 + KST 자정 1) + 마감 좌표,
창 = `2021-12-22T00:05Z` ~ `2021-12-23T00:45Z`. 두 팔의 `runtime_source_digest` 가 실제로 달랐고
(러너가 같으면 거절한다), `universe_digest`·`config_digest` 는 같았다.

### 결과 (수치 그대로 — 성과 주장 아님)

| | 구현 A (pre-S03 결정) | 구현 B (현재 트리) |
|---|---|---|
| entry fills / closing fills | 6 / 7 | 7 / 7 |
| positions_closed / open_at_end | 6 / 0 | 7 / 0 |
| risk allowed / denied | 6 / 29 | 7 / 13 |
| `economics.net_r_sum` | −2.6325079300182255 | −6.124651213193397 |
| `economics.return_fraction` | −0.01814204135220989 | −0.03970979743194548 |
| W_d (2021-12-22 KST) | 9,903.2297599506 | 9,709.5138545806 |
| ℓ_d | −0.0097241507 | −0.0294788784 |
| excursion count / pending | 6 / 0 | 6 / 1 |

**판정 = `INCONCLUSIVE`** (`n_days=1`). 산출물(`%TEMP%/s05/abrun2/experiment.json`)의 통계 블록
그대로:

```json
{"alpha": 0.0125, "bankrupt_days": 0, "block_length": 1,
 "block_length_rule": "circular:b=max(1, round(n**(1/3)))",
 "lcb_one_sided": -0.0197547277, "mean_diff": -0.0197547277,
 "n_days": 1, "resamples": 10000, "seed": 20260908,
 "ucb_one_sided": -0.0197547277, "unpaired_days": 0, "verdict": "INCONCLUSIVE"}
```

두 팔의 정체: A `replay-7efa76599db0ffd6`(source `19ddb695922e…`) · B `replay-7dbebb77cc3c37f7`
(source `5929c5f3310f…`) · 같은 `universe_digest d5dc80d5a8ff…` · 같은 `config_digest 3521735c58cd…`
· 둘 다 `evaluation_mode = research_replay`(계보 원장 미접촉).

창이 25시간이라 완전한 KST 달력일이 하루뿐이고, 하루짜리 표본으로는 어떤 판정도 살 수 없다.
**이것이 정상이며, 이 실행은 S03 의 성과 근거가 아니다** — 두 팔의 net-R 차이(−2.63 vs −6.12)와
Δℓ = −0.0198 은 한 창의 관측일 뿐 정책 우열의 증거가 아니다.

### 이 실행이 잡은 실질 결함 1건 (산출기 자체)

첫 실행은 같은 `n_days=1` 에서 **`REJECT`** 를 냈다(`lcb = ucb = mean_diff = −0.0197547277`).
원인: pair 가 1일이면 순환 재표본이 그 하루를 반복해 뽑아 재표본 평균 분포가 **점 하나**가 되고,
그 점이 음수라는 이유로 상한 조건 `ucb < 0` 이 성립했다. 즉 **하루짜리 표본으로 정책 열등을
선언**한 것 — 이 산출기가 막아야 할 바로 그 거짓 판정이다. 구간이 점이면(`ucb <= lcb`) 어떤
부호도 근거가 아니므로 `INCONCLUSIVE` 로 잠갔고, 테스트 2건(`pair 1일` · `모든 Δ 동일`)을 얹었다.
검수 채널이 아니라 **실행이 잡은 결함**이다(§3-O⑥ — 정적 검수가 못 잡는 계열).

## 8. 검증

지정 스위트 (프롬프트 명령 그대로):

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/replay tests/auto_trade/learn
```

전체 + 안전 불변식:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/safety_invariant_check.py
```

| 대상 | 요약행 |
|---|---|
| 지정(replay + learn) | `638 passed in 220.65s (0:03:40)` |
| 전체 `tests/auto_trade` | `6686 passed, 1 skipped in 500.54s (0:08:20)` |
| `safety_invariant_check.py` | `safety invariant check: PASS` |
| `prompt_drift_audit.py` | `prompt drift audit: PASS` |

PIT/lookahead(S0 영역) 상태: `T/learn/test_acceptance_trials_pit.py` 10건 green ·
`test_post_exit_markout_never_reaches_the_in_trade_excursion` green(실런에서 markout −1.52 vs
in-trade MAE 0.158) · `as_of=min(now, closed_at)` 경로 무수정. **미해소 S0 없음.**

## 9. 미해결 · 남은 위험

| # | 항목 | 등급 | 상태 |
|---|---|---|---|
| 1 | A/B 1회 실행의 `n_days=1` — 판정에 필요한 표본이 아니다. 판정 가능한 창(수십 KST 일)은 런 시간이 팔당 수 시간이라 이 슬라이스 밖 | — | 설계대로(프롬프트 `max_ticks ≤ 300`) |
| 2 | 구현 A 트리 구성 | S2 | **규칙화(§10-3 #6)** — 결정 계층을 한 커밋에서 통째로 되돌리는 규칙을 `experiment.py` docstring 에 계약으로 두고, 조립 스모크(19무기)와 실행 후 `scan_errors=0` 검사를 러너가 강제한다. 여전히 "pre-S03 결정 계층 + 현재 하니스"이지 옛 커밋 전체 재생은 아니다 |
| 3 | ~~`n_eff` 군집 축이 심볼~~ | S2 | **해소(§10-3 #9)** — 축을 라이브 조립의 상관 클러스터 맵으로 옮겼다. 심볼 축은 유효표본을 **부풀렸다**(동시 3종목 → 3.0, 군집 축 1.0) — 당시 "부풀리진 않는다"는 서술은 틀렸다 |
| 4 | ~~`expected_shortfall_r` 단위 불일치~~ | S2 | **해소(§10-3 #8)** — R 칸은 미생산으로 강등하고 잰 값은 `expected_shortfall_daily_log` 로 분리했다(상시 통과 게이트 제거) |
| 5 | 생애 하니스가 쓰는 성숙 지평(6봉/600s)은 **라이브와 다른 질문**을 채점한다. 그 사실은 `run_id`·리포트 `review` 가 싣지만, 짧은 지평 런의 verdict 를 라이브 학습 원장과 같은 잣대로 비교하면 안 된다 | S2 | 계약으로 잠금(라이브 조립은 구조적 게이트로 거부) |
| 6 | `paired_block` 의 블록 길이 규칙 `n^(1/3)` 은 **선언**이지 이 데이터로 검증된 값이 아니다 | S3 | 결과가 규칙·값을 인용하므로 다른 b 는 다른 시험으로 기록된다 |
| 7 | 데스크(`scripts/ops/desk_data.py`)는 quant 리포트의 `daily_equity`·`acceptance` 를 아직 소비하지 않는다(원장 `position_excursions` 를 직접 읽는 경로는 무영향) | S3 | S16 축 — 이 슬라이스 경계 밖(`scripts/ops/**` 무수정) |

**커밋하지 않았다**(프롬프트 지시). 운영 데이터·설정·봇·`./ctl` 무접촉, 리플레이 출력은 전부
`%TEMP%` 격리. 다른 작업자(S08)의 경로는 세션 중 커밋되어(`cb47d3e3`) 충돌 없이 분리됐다.

---

## 10. 검수 반영 (2렌즈 합본 — Codex gpt-6-astra dissent · opus quant-reviewer)

두 원문을 **그대로** 싣고(요약 아님), 항목마다 ①실코드 재현 ②수정 ③재현을 고정한 테스트를
적는다. 재현되지 않은 항목은 기각 사유를 적는다. 모든 수정은 커밋하지 않았다.

### 10-1. 원문 ① — Codex gpt-6-astra dissent (`pmb_s05.md`)

> S0 accepted — W_d 조회가 `captured_at`을 버립니다. 자정 10초 뒤 수집값으로 과거 자산 1,000→1,050 재현: [report.py:1818](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1818).
> S1 accepted — holdout 우회: 원장 없는 배치·실험은 미기록이며, 같은 데이터도 캠페인·holdout 이름 변경으로 두 번 열립니다. dataset_id 변경도 결속 키를 바꿉니다: [driver.py:1076](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1076), [universe.py:90](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:90).
> S1 accepted — 파산일 제외가 생존편향을 만듭니다. B의 마지막 날 −∞에도 `bankrupt_days=1, verdict=PASS` 재현: [paired_block.py:167](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/paired_block.py:167).
> S1 accepted — 보존된 A에 S03 RF1 호출이 남았습니다. 인자 2개 호출과 구형 1개 계약이 충돌하여 TypeError를 재현했습니다: [A 호출:223](/C:/Users/ddolm/AppData/Local/Temp/s05/ab/arm-a/auto_trade/weapons/RF1_band_fade_scalp/blueprint.py:223), [A 계약:176](/C:/Users/ddolm/AppData/Local/Temp/s05/ab/arm-a/auto_trade/scenario/geometry_primitives/structural_target.py:176).
> S1 accepted — 자정 직전 1분짜리 창도 완전한 달력일 1개로 계산합니다. 첫 수익률은 전일 자정 대신 seed 대비입니다: [report.py:1081](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1081).
> S2 accepted — 생산 지표도 왜곡됩니다. 첫날 −10%에 MDD=0, 동시 동일군집 3종목에 n_eff=3(군집 적용=1) 재현; ES도 R 대신 로그수익 단위입니다: [report.py:1382](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1382), [1398](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1398).
> S0 rejected(검토 경로 한정) — 보유 중 excursion은 `as_of=min(now,closed_at)`으로 제한됩니다. dict 순서 독립성·config.digest 동일성도 확인했습니다: [exit_review.py:1256](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/exit_review.py:1256), [experiment.py:297](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:297).
> uncertain — 생애 통합 재검증은 임시경로 쓰기 제한으로 미확인: 지정 스위트 **289 passed, 349 errors**. 픽스처 두 변경에서 기대값 은폐 근거는 발견하지 못했습니다. 파일 수정 0.
> PM-B S05: dissent — 차단 최소 집합: W_d의 captured_at ≤ 자정 PIT 복구
> END_OF_PMB_S05

### 10-2. 원문 ② — opus quant-reviewer (`opus_s05_review.md`)

> ## S05 슬라이스 적대 검수 (quant 렌즈 — REFUTE)
>
> **① Role/goal** — 수식·회계·통계·PIT 관점의 적대 재계산. 편집 0(Read/Grep/Glob only). 아래는 확정 판정이 아니라 **리뷰 스택(`/deep-review learning-loop`+`/indie-review`+모델-독립 채널)에서 확인할 후보 지적**입니다.
>
> **② Inspected scope** — `P/learn/paired_block.py`(전문) · `P/replay/experiment.py`(전문) · `P/replay/report.py:963-1260,1290-1440,1516-1700,2030-2100` · `P/replay/driver.py:590-900,1030-1130,1255-1315` · `P/learn/acceptance.py`(전문) · `P/learn/trials.py`(전문) · `P/replay/universe.py:60-100,270-362` · `P/replay/batch.py:337-395` · `P/app/bootstrap.py:606-700,952-971` · `P/learn/exit_review.py`(grep: as_of/available_at/horizon) · `P/infra/effect_store.py:9320-9440,9540-9550` · `P/risk/portfolio_reducer.py:290-345` · `T/learn/test_paired_block.py` · `T/replay/test_experiment.py` · `T/replay/test_report.py:1495-1690` · `T/replay/test_driver.py:204-345` · `01_flow_V3/DESIGN_V2_REBUILD.md §8·§11(S05)·§15.4` · 저자 보고서.
>
> **③ Facts checked (직접 확인만)** — 계보 게이트는 `load_universe` **앞**(driver.py:684-692)이고 `manifest_refs`는 manifest만 읽음(universe.py:314-341). 성숙 다이얼은 transport+clock 동시 주입 요구로 라이브 조립에서 raise(bootstrap.py:683-692), `review_config_digest`에 포함(exit_review.py:911-915). 복기 record는 `available_at=now`(1468·1596), 결정 record는 `as_of=min(now, closed_at)`(1256). W_d 마크는 `bisect_right` 로 자정 **이하**만(report.py:2047-2055). 현금 항등식은 원장 갱신식(effect_store.py:9543-9548)과 동일하고 funding은 분리 버킷이라 이중계상 없음. `run_experiment`는 source digest 상이·universe/config digest 동일을 **실제로 assert**(experiment.py:285-301). 산술 재계산: n=2·Δ={0.01,0.03}에서 재표본 평균 원자 {0.01,0.02,0.03}, P(0.01)=0.25 > α=0.0125 → `lcb=0.01>0` → **PASS**.
>
> **④ Files changed** — none (read-only).
>
> **⑤ Findings**
>
> | # | Sev | 분류 | 근거 1줄 (file:line) |
> |---|---|---|---|
> | 1 | S1 | accepted | **최소 pair 일수 하한 없음** — 퇴화 가드는 `ucb<=lcb`만 잡아 n=1만 막고, n=2 전부 양수 Δ면 `lcb>0`→PASS (`paired_block.py:199-233`); 그 상태를 만드는 픽스처가 이미 존재(`T/replay/test_experiment.py:131-146` → n_days=2, Δ={0.01,0.03}) |
> | 2 | S1 | accepted | **파산 팔도 PASS 가능** — `bankrupt_days`는 세기만 하고 판정식에 없음(`paired_block.py:167-169,230-233`), DESIGN_V2_REBUILD.md:357 "전체 달력일·**파산 포함**"과 불일치. 위 픽스처가 정확히 "B 파산 + mean_diff +0.02" |
> | 3 | S1 | accepted | **단위 불일치가 임계 비교에 실제 진입** — 일 로그수익 ES(`report.py:1419-1421`)가 R 단위 임계 2.0과 비교(`acceptance.py:225-231`) → 사실상 상시 통과 게이트("임의 통과값 금지" 계약 §11 S05과 충돌). 현 disposition이 INCONCLUSIVE라 피해는 아직 잠복 |
> | 4 | S2 | accepted | **ES 산식** — `len(losses) < tail`이면 분모가 `tail`이라 꼬리를 과소평가(`report.py:1414-1421`); 정의는 "최악 5% 일 수익의 평균"이지 "손실만 골라 tail로 나눔"이 아님 |
> | 5 | S2 | accepted | **선행 부분일이 완전 달력일로 계상** — docstring "앞뒤 토막은 행이 되지 않는다"(`report.py:1074-1077`)와 달리 첫 자정 앞 토막이 1행+ℓ_d(vs seed)로 실림; 테스트가 그 거동을 고정(`T/replay/test_report.py:1556` = 09:00 KST 시작인데 첫 행이 완전일) → `calendar_days` 인플레 |
> | 6 | S2 | accepted | **계보 결속이 캠페인당 런 1회로 봉인** — `append_trial`+`access_final_holdout`를 1콜로 묶음(`driver.py:1109-1122`)+seal(`trials.py:262-269`) → ①DSR 분모가 될 다중 시험 축적 불가 ②**승격 모드 A/B 불가**(B 팔이 봉인에 걸림 = 모든 실험이 research_replay) |
> | 7 | S2 | accepted | **스윕 경로 계보 0** — `batch.py:372`가 `trial_ledger` 없이 `run_replay` 호출 → 19무기 스윕 전량이 계보 미기록, DESIGN:306 "전체 trial 보존" 미충족 |
> | 8 | S2 | accepted | **창 동일성 미검증** — 러너가 3 digest만 대조(`experiment.py:285-302`), `window_start/end`·좌표 수는 `ArmResult`에 실리지도 않음 → 창이 어긋나면 refuse가 아니라 `unpaired_days`로 조용히 흡수 |
> | 9 | S2 | uncertain | 오프라인 funding이 라이브의 backdated-close 역보정(`effect_store.py:9398-9406`)과 `settlement_at`↔`observed_at` 축 차이를 재현하지 않음 → 그 경로에서 W_d ≠ 리듀서 equity(리플레이에서 재현 여부 미실측) |
> | 10 | S2 | uncertain | A 팔이 `%TEMP%` 하이브리드 트리라 저장소 산출물에서 재생성 불가(source `19ddb695922e…`) → 실행 §7의 계보가 재현 불가(저자도 S2로 자인) |
> | 11 | S3 | accepted | `evaluate_partial_acceptance`는 `AcceptanceMetrics.__post_init__`의 범위·유한·타입 검증을 우회(`acceptance.py:311-359`) → 미래 생산자가 NaN을 주면 비교가 전부 False = 조용한 통과(latent_coupling) |
> | 12 | S3 | accepted | PASS/REJECT를 한 산출에서 동시 판정 → 총 오류예산 2α=0.025(`paired_block.py:230-233`), §15.4는 단계당 α=0.0125 단측 |
> | 13 | S3 | uncertain | `manifest_refs`가 manifest의 **자기보고** digest를 재계산 없이 사용(`universe.py:333`, 재계산 검증은 `dataset.py:717-720`에만) → 계보 키 변조 가능(봉인 자체는 우회 못 함) |
> | 14 | S0 | rejected | 미래 유입 경로 미발견 — `available_at=now`(exit_review.py:1468,1596) · `as_of=min(now,closed_at)`(1256) · W_d 마크 ≤ 자정(report.py:2047-2055) · 성숙 다이얼 라이브 차단(bootstrap.py:683-692) |
> | 15 | — | rejected | 회계 이중계상·0채움·파산 처리 정상: cash 항등식 = 원장식(effect_store.py:9543-9548), 결측=결측(report.py:1128-1143), 파산 이후 전부 terminal(1104-1118) |
> | 16 | — | rejected | 픽스처 수정이 기대값을 고쳐 거동 변화를 숨겼는가 → `tests/auto_trade/replay`에 하드코딩 digest **0건**(정규식 `[0-9a-f]{16,}` 무매치), 두 수정 모두 입력 결정론 복구 |
>
> 검수 채널 사용 내역: 자체 정독·재계산만(quant 렌즈 1개). 모델-독립 검수 미수행 → `self-reviewed, no cross-model`.
>
> **⑥ S0 미해소 잔존** — 없음(§③ 추적 근거). 단 이 렌즈는 Claude 맹점을 공유하므로 S0 부재 선언의 권위는 아니며, `/deep-review learning-loop`+`/indie-review`+codex/grok 교차가 필요합니다.
>
> **⑦ Recommendation** — **defer(비차단) + 승격 사용 전 필수 보완 3건**: #1·#2(판정 하한·파산 처리 — PASS를 사는 조건이 현재 2일이면 충분하다는 것이 실질 위험), #3(ES 단위 — 이름을 고치든 게이트를 미생산으로 강등하든 둘 중 하나). #6·#7은 S14가 DSR/PBO를 만들기 전에 결정해야 하는 계보 설계 판정이라 지금 올려두는 편이 쌉니다. 나머지는 보완 입력.
>
> END_OF_S05_REVIEW

### 10-3. 항목별 판정 (1~13)

재현은 **수정 전 코드**로 돌렸다: 소스 스냅샷(`%TEMP%/s05fix/baseline/src`)에 직접 import 하거나
(계보 3경로), 구판 산식을 그대로 옮긴 프로브로(리포트 5경로) 같은 픽스처를 다시 계산했다.

| # | 지적 | 판정 | 수정 전 실측(재현) | 수정 | 재현 고정 테스트 |
|---|---|---|---|---|---|
| 1 | **S0 — W_d 마크가 `captured_at` 무시** | ✅반영 | 같은 픽스처에서 구판 `W_0 = 10,050.0` / 신판 `10,010.0`(자정 10초 뒤 수집된 마크 150.0 이 자정 자산에 들어감) | `_read_observations` 가 `captured_at` 열을 함께 읽고, `_value_at` 이 **두 시계 모두 ≤ at** 인 행만 후보로 뒤로 훑는다(관측 원장 `observation_snapshots.py:406-408` 과 같은 조건). 레짐 시계열도 같은 규칙 | `test_a_mark_captured_after_the_midnight_is_not_in_that_midnights_equity` |
| 2 | 파산 팔 판정 (Codex+opus#2) | ✅반영 | 구판: B 마지막 날 −∞ · 30일 표본에서 `verdict=PASS`, `lcb=0.02`, `bankrupt_days=1` | 파산은 통계량이 아니라 **terminal 결과**로 부호 판정보다 앞선다. B 파산=`REJECT`(`bankrupt_arm:b`) · A 파산·B 생존=**`PASS_BY_SURVIVAL`**(통계 PASS 와 섞지 않는 별도 값) · 둘 다=`INCONCLUSIVE`. `bankrupt_days_a/b` 를 팔별로 센다 | `test_a_bankrupt_b_arm_cannot_buy_a_pass_from_the_surviving_days` · `test_a_bankrupt_a_arm_is_survival_not_a_statistical_pass` · `test_both_arms_bankrupt_is_inconclusive_not_a_winner` |
| 3 | 최소 pair 일수 (opus#1) | ✅반영 | 구판: n=2·Δ={0.01,0.03} → `verdict=PASS`, `lcb=0.01` | `minimum_sign_resolution_days(α) = ceil(log2(1/α))`(α=0.0125 → **7**)로 **유도**. 미만이면 `INCONCLUSIVE` + `n_days_below_sign_resolution:<n>/<min>`. 하드코딩 0 | `test_the_minimum_pair_days_come_from_the_sign_test_resolution` · `test_two_all_positive_days_cannot_buy_a_pass` |
| 4 | holdout 우회 3경로 + 배치 미기록 (Codex) | ✅반영 | baseline 트리 실측: ①②캠페인+holdout 이름 둘 다 새로 등록 → 같은 데이터 **재열람 성공** ③`dataset_id` 만 바꾼 사본 → 결속 키 데이터 축 `036654348254…` → `d7dce4340136…`(다른 구간으로 인식) ④배치는 `trial_ledger` 인자 자체가 없었다 | 봉인 키 = **데이터 정체**(`universe_data_identity` = 이름 뺀 manifest 내용 digest 집합, 새 `DatasetManifest.content_digest`). 이름 셋(campaign·holdout·dataset_id)은 기록 필드일 뿐. `manifest_refs` 는 문서를 `from_document` 로 **재계산·대조**한다(자기보고 digest 불신 = #13 흡수). 배치·실험 러너는 `trial_ledger`/`campaign_id` **필수**(없으면 refuse), 스윕은 전략마다 trial 1행 | `test_a_new_campaign_and_a_new_holdout_name_cannot_reopen_the_same_data` · `test_a_renamed_dataset_id_is_the_same_window_to_the_seal` · `test_a_dataset_alias_cannot_disguise_the_same_window_as_new_data` · `test_a_sweep_records_one_trial_per_strategy_and_refuses_to_run_unrecorded` · `test_an_experiment_without_a_ledger_is_refused` · `test_a_tampered_manifest_digest_cannot_move_the_seal_key` |
| 5 | 계보 결속이 캠페인당 1런 봉인 (opus#6) | ✅반영 | baseline 트리 실측: 첫 런의 `access_final_holdout` 뒤 두 번째 `append_trial` → `campaign is sealed` | trial 기록(다중 허용)과 최종 holdout 열람(데이터 정체당 1회)을 **분리**. `run_replay(..., final_holdout=False)` 가 기본이고 원장을 준 연구 재생은 홀드아웃을 열지 않는다(`evaluation_mode` 도 그 사실대로). trial_id 에 **번들**을 넣어 스윕 19런이 한 행으로 합쳐지지 않게 했고, 원장 멱등 비교에서 벽시계를 뺐다(같은 시험의 재기록 허용, 가설 변경은 여전히 conflict) | `test_a_campaign_records_every_run_and_seals_only_when_the_holdout_opens` · `test_recording_the_same_trial_again_is_idempotent_across_wall_clocks` |
| 6 | A 팔 RF1 계약 충돌 (Codex) | ✅반영 | 구 A 트리 실측: `weapons/RF1_…/blueprint.py:223` 2-인자 호출 ↔ `scenario/geometry_primitives/structural_target.py:176` 1-인자 정의(그 트리 안에 그대로 존재) | A 팔 구성 규칙을 `experiment.py` 모듈 docstring 에 계약으로 명시(결정 계층 = `risk/**`·`scenario/**`·`weapons/**`·`entry/**`·`strategy/**`·`app/{entry_execution,entry_service,manage_execution,opportunity_gate,bootstrap}.py`·`execution_costs.py` 전량을 한 커밋에서 · 하니스는 현재 트리). 러너가 **조립 스모크**(`assert_arm_assembles` — 그 트리에서 19무기 fail-closed 조립)를 실행 전에 통과시키고, 실행 후 `funnel.scan_errors > 0` 인 팔은 결과를 거절한다 | `test_an_arm_whose_detectors_died_is_refused_not_scored` (+ 재조립 실측: A 트리 19무기 조립 통과) |
| 7 | 불완전 달력일 (Codex+opus#5) | ✅반영 | 구판: 자정 1개짜리 1분 창이 완전일 **1행**, 첫 ℓ_d 는 seed 대비 | 한 행이 되려면 **시작 자정과 끝 자정이 둘 다** 창 안에 있어야 한다(첫 행 = 두 번째 자정으로 끝나는 날). 기준선 `W_0` = 첫 자정 자산(곡선이 `baseline_equity` 로 싣는다). 자정 2개 미만이면 `available=False` | `test_a_window_with_a_single_midnight_carries_no_complete_calendar_day` (+ 손계산 대조 테스트 기대값 갱신) |
| 8 | ES 단위가 R 임계와 비교 (opus#3·#4) | ✅반영 | 구판: `expected_shortfall_r = 0.0513`(일 로그수익) vs R 임계 2.0 → **상시 통과**. 산식도 손실일이 tail 보다 적으면 과소평가(예: tail=2·손실 1일 → 구판 0.100 / 신판 −0.095) | R 칸은 **미생산**(`metric_not_produced:expected_shortfall_r`)으로 되돌리고, 실제로 잰 값은 단위를 이름에 박아 `acceptance.observed.expected_shortfall_daily_log` 로 낸다. 산식 = **정렬한 일 로그수익 하위 5% 의 평균**(부호 그대로) | `test_the_daily_tail_is_reported_in_its_own_unit_not_as_an_r_threshold_input` |
| 9 | MDD 시작 고점 · n_eff 군집 축 (Codex S2) | ✅반영 | 구판: 기준선 10,000 → 첫날 9,000 인데 `MDD=0.0`; 동시 보유 3종목 `n_eff=3.0` | 낙폭의 시작 고점 = 경로의 **기준선**(첫 자정 자산). 군집 축 = 라이브 조립의 상관 클러스터 맵(`app/bootstrap.correlation_clusters_for` — 오프라인 소비자용 진입점 신설, 맵 내용은 그대로 그 모듈 소유) → 현재 전 심볼 `crypto-majors` 하나라 동시 보유 3종목의 정직한 값은 **1.0** | `test_a_first_day_loss_is_a_drawdown_not_a_new_peak` · `test_concurrent_positions_in_one_correlation_cluster_are_not_three_samples` |
| 10 | 러너 창 동일성 (opus#8) | ✅반영 | `ArmResult` 에 창·좌표 수 필드 부재(구판 정의 확인) | `ArmResult` 가 `window_start`/`window_end`/`planned_total`/`scan_errors` 를 싣고, 러너가 창·좌표 불일치를 **거절**한다(`unpaired_days` 로 흡수하지 않는다) | `test_two_arms_that_ran_different_windows_are_refused` · `test_two_arms_that_stepped_a_different_grid_are_refused` · `test_the_verdict_is_one_sided_and_the_arms_carry_their_window` · (그 변경이 만든 2차 결함까지) `test_the_experiment_runner_reads_only_keys_this_report_actually_produces` |
| 11 | 단측 가설 명시 (opus#12) | ✅반영 | 구판은 한 산출에서 `lcb>0 → PASS` 와 `ucb<0 → REJECT` 를 동시에 판정(예산 2α) | `alternative ∈ {greater, less}` 를 **선언**받고 그 한쪽 경계만 판정한다(반대쪽은 정보 필드). 총 오류예산 = α. 미지 값은 `PairedBlockRefused` | `test_the_judgement_uses_one_side_only_and_the_other_is_information` |
| 12 | `evaluate_partial_acceptance` 값 검증 우회 (opus#11) | ✅반영 | 구판: `n_eff=NaN` 을 넣으면 `n_eff` 사유가 **아예 나오지 않는다**(비교가 False → 표본 충분으로 읽힘) | 값 검증을 `metric_value_problem()` 하나로 뽑아 생성자와 부분 평가가 **같은 규칙**을 쓰게 하고, 무효 값은 `metric_invalid:<field>` 사유의 INCONCLUSIVE 로(게이트는 건너뛴다) | `test_partial_acceptance_refuses_an_unusable_value_instead_of_reading_it_as_a_pass` · `test_partial_acceptance_still_judges_a_valid_value` |
| 13-a | opus#9 — 오프라인 funding 이 라이브 backdated-close 역보정 미재현 | ✅반영(흡수 아님) | 6번·4번으로 **흡수되지 않는다**고 판정했다: 서로 다른 평면이다. 실코드 확인 = 라이브는 소급 청산 시 청산 체결 `observed_at` 뒤에 인식된 정산을 `funding_pnl` 에서 빼내지만(`effect_store.py:9337-9406`) `shadow_funding_settlements` 행은 감사 증거로 **남는다** → 구판 오프라인은 그 행을 그대로 더했다 | `FundingSettlement`(position_id·settlement_at·observed_at·amount)를 도입해 리더가 두 시각과 포지션을 함께 싣고, W_d 의 funding 이 **라이브와 같은 규칙**으로 소급 청산 뒤 인식분을 뺀다 | `test_funding_recognised_after_a_backdated_close_never_reaches_the_equity_path` |
| 13-b | opus#10 — A 팔 재현 불가 | ✅반영(6번으로 흡수) | 구 A 트리는 "일부 파일만 되돌린" 임시 산물이라 규칙이 없었다 | 6번의 구성 규칙이 곧 재현 절차다(기준 커밋 + 파일 집합 규칙 + 조립 스모크). 규칙은 `experiment.py` 모듈 docstring 이 SSOT 로 보관하고, 산출물은 두 팔의 `runtime_source_digest`·`source_root` 를 그대로 싣는다 | (규칙 문서 + `assert_arm_assembles` 실측) |
| 13-c | opus#13 — manifest 자기보고 digest | ✅반영(4번으로 흡수) | 구판 `manifest_refs` 는 문서의 `digest` 문자열을 그대로 인용 | `DatasetManifest.from_document` 로 세워 **재계산 대조**(불일치 시 `DatasetIntegrityError`)하고, 봉인 키는 재계산된 `content_digest` 집합만 쓴다 | `test_a_tampered_manifest_digest_cannot_move_the_seal_key` |

**기각·확인 항목**: Codex 의 S0 rejected(보유 중 excursion `as_of=min(now, closed_at)`)와 opus #14~#16 은
이 라운드에서 실코드로 다시 확인했고 변경하지 않았다. Codex 가 "지정 스위트 289 passed / 349 errors"
로 본 것은 **임시경로 쓰기 제한**(그 세션의 샌드박스)에서 온 수집 오류이고, 같은 명령을 이 환경에서
돌리면 아래 §10-5 요약행대로 전량 통과한다 — 코드 결함 근거로 채택하지 않았다.

### 10-4. 변경 파일 (이 라운드)

| 파일 | 변경 |
|---|---|
| `P/replay/report.py` | `captured_at` PIT(S0) · 완전 달력일 계약 + `baseline_equity` · MDD 시작 고점 · ES 이름/산식 분리(`acceptance.observed`) · n_eff 군집 축 · `FundingSettlement` 와 backdated-close 역보정 |
| `P/learn/paired_block.py` | 파산 terminal 판정 3분기(+`PASS_BY_SURVIVAL`) · 부호검정 해상도 하한 · 단측 가설 선언 · `verdict_reason`/`minimum_days`/`bankrupt_days_a·b` |
| `P/learn/acceptance.py` | 값 검증 SSOT `metric_value_problem` 추출 + 부분 평가의 `metric_invalid:<field>` |
| `P/learn/trials.py` | 홀드아웃 **데이터 정체** 봉인(+컬럼 마이그레이션) · 멱등 비교에서 벽시계 제외 |
| `P/replay/driver.py` | 결속 키 데이터 축 = 내용 정체 · trial 기록과 holdout 열람 분리(`final_holdout`) · trial_id 에 번들 · `evaluation_mode` = 열람 여부 |
| `P/replay/universe.py` | `universe_data_identity` 신설 · `DatasetRef.content_digest` · `manifest_refs` 재계산 대조 |
| `P/replay/dataset.py` | `DatasetManifest.content_digest`(이름 뺀 내용 digest) — `digest` 는 byte-동일 유지 |
| `P/replay/batch.py` | `trial_ledger`/`campaign_id` 필수 + 전 런 trial 기록 · CLI `--trial-ledger/--campaign/--hypothesis` |
| `P/replay/experiment.py` | A 팔 구성 규칙 문서 · 조립 스모크 · 창/좌표/스캔오류 거절 · 계보 필수(두 팔 trial, config 축은 계산 후 사후 대조) · 단측 가설 인자 · 리포트 키 경로 계약(`ARM_REPORT_KEY_PATHS`)·팔 시간초과 거절 |
| `P/app/bootstrap.py` | `correlation_clusters_for`(오프라인 소비자용 클러스터 축 진입점) |
| `scripts/replay/run_batch_pipeline.ps1` · `scripts/replay/kaggle/kernel_batch_template.py` | 배치 계보 인자 배선(생산자→소비자 전수) |
| `T/replay/test_report.py` · `T/learn/test_paired_block.py` · `T/learn/test_acceptance_trials_pit.py` · `T/replay/test_driver.py` · `T/replay/test_experiment.py` · `T/replay/test_batch.py` | 위 재현 테스트 + 계약 변경 반영 |

### 10-5. 검증 (이 라운드에서 직접 실행한 출력 요약행 그대로)

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/replay tests/auto_trade/learn
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/safety_invariant_check.py
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/prompt_drift_audit.py
```

| 대상 | 요약행 |
|---|---|
| 지정(replay + learn) | `670 passed in 187.21s (0:03:07)` |
| 전체 `tests/auto_trade` | `6718 passed, 1 skipped in 400.27s (0:06:40)` |
| `safety_invariant_check.py` | `safety invariant check: PASS` |
| `prompt_drift_audit.py` | `prompt drift audit: PASS` |

두 pytest 실행은 **이 라운드의 코드 변경 전량이 트리에 있는 상태**에서 돌았다(그 뒤 변경은 이 문서뿐).
PIT(S0) 테스트는 전부 green 이고, 미해소 S0 은 없다.

경계 준수: `P/execute/**`·`P/infra/kill.py`·`P/risk/**`·`P/manage/**`·`scripts/ops/**`·
`P/replay/{transport,clock}.py`·`data/**`·`config/**`·`.env` **무수정**(`git status` 로 확인 — 변경 목록은
§10-4 가 전부다). A 팔 트리·리플레이 출력·계보 원장은 전부 `%TEMP%` 격리이고, 운영 데이터·봇·`./ctl` 은
건드리지 않았다. **커밋하지 않았다.**

### 10-6. A/B 재실행 (A 팔 재조립 후 1회 — 수치 그대로, 성과 주장 아님)

**A 팔 재조립**: §10-3 #6 의 규칙대로 `a8687d18` 의 결정 계층 62 파일을 통째로 되돌리고
(신설 2 파일 `execution_costs.py`·`risk/economic_geometry.py` 삭제), 하니스 6 파일
(`infra/config.py`·`infra/effect_store.py`·`learn/risk_decisions.py`·`replay/{batch,driver,universe}.py`)
과 `replay/**`·`learn/**` 는 현재 트리를 썼다. `app/bootstrap.py` 는 그 커밋 판 + S05 성숙 seam +
`correlation_clusters_for` 이식. 실행 전 조립 스모크 통과: **A 19무기 · B 19무기**.

**실행 조건**: BTCUSDT(2021-08-01~2026-07-30) + ETHUSDT(2021-12-01~2026-07-30) 교집합, 5m 스텝,
warmup 6048, `max_ticks=480`, 계보 원장·출력 전부 `%TEMP%` 격리.
창 = `2021-12-22T00:05Z ~ 2021-12-23T15:45Z`(두 팔 동일) · 계획 좌표 480(두 팔 동일).

| | 구현 A (pre-S03 결정 계층) | 구현 B (현재 트리) |
|---|---|---|
| `runtime_source_digest` | `948dfa92713c…` | `54fb5048fa67…` |
| run_id | `replay-e230df330e3ce6b4` | `replay-1fd1c5d10b80853f` |
| **`scan_errors`** | **0** | **0** |
| scan candidates | 267 | 260 |
| risk allowed / denied | 9 / 37 | 11 / 19 |
| entry / closing fills | 8 / 10 | 10 / 12 |
| positions closed / open | 8 / 0 | 10 / 0 |
| `economics.net_r_sum` | −2.764828724042701 | −7.9498762428787995 |
| `economics.return_fraction` | −0.019143413850064097 | −0.05378225648257867 |
| 기준선 W_0 (2021-12-22T15:00Z 자정) | 9,903.2297599506 | 9,709.5138545806 |
| W_d (완전일 2021-12-23) | 9,808.5658614994 | 9,462.1774351742 |
| ℓ_d | −0.0096048709 | −0.0258036852 |
| `max_drawdown_fraction`(W_d 경로) | 0.0095588915 | 0.0254736152 |
| `n_eff`(상관 클러스터 축) | 6.0 | 9.0 |
| `acceptance.observed.expected_shortfall_daily_log` | −0.0096048709 | −0.0258036852 |
| `evaluation_mode` | `research_replay` | `research_replay` |

**판정 = `INCONCLUSIVE`**, 사유 `n_days_below_sign_resolution:1/7`. 산출물의 통계 블록 그대로:

```json
{"alpha": 0.0125, "alternative": "greater", "bankrupt_days": 0, "bankrupt_days_a": 0,
 "bankrupt_days_b": 0, "block_length": 1,
 "block_length_rule": "circular:b=max(1, round(n**(1/3)))",
 "lcb_one_sided": -0.0161988143, "mean_diff": -0.0161988143, "minimum_days": 7,
 "n_days": 1, "resamples": 10000, "seed": 20260908, "ucb_one_sided": -0.0161988143,
 "unpaired_days": 0, "verdict": "INCONCLUSIVE",
 "verdict_reason": "n_days_below_sign_resolution:1/7"}
```

읽는 법(§3-N — 크게 말하지 않는다): **이 실행은 어느 쪽의 성과 근거도 아니다.** 창이 40 시간이라
완전한 KST 달력일이 **하루**뿐이고, 하루는 부호검정 해상도(7일) 미만이라 어떤 부호도 판정이
아니다 — 산출기가 그 사실을 사유로 말한다. 두 팔의 net-R 차이(−2.76 vs −7.95)와 Δℓ = −0.0162 는
한 창의 관측일 뿐이다.

**직전 실행 대비 달라진 것**(구 §7): A 팔의 `scan_errors` 가 0 이다 — 되돌리다 만 트리에서 RF1 이
매 스캔 죽던 상태가 사라졌고, 그래서 A 의 진입이 6 → 8 건이 됐다. 그리고 계보가 기록됐다:
`trial_records` 2행(팔당 1행, 같은 데이터 정체 `0c93a3df310f…`·같은 config `3521735c58cd…`·다른
code digest) · `holdout_access` **0행**(연구 재생은 홀드아웃을 열지 않는다).

**이 실행이 잡은 결함 1건**(§3-O⑥ — 정적 검수가 못 잡는 계열): 첫 재실행은 팔 A 가 다 돈 뒤
`KeyError: 'window_start'` 로 죽었다. §10-3 #10 으로 러너가 새로 읽기 시작한 창 좌표가 리포트
문서의 최상위가 아니라 `dataset` 안에 있었기 때문이다 — 조립에서도, 팔을 stub 하는 러너
단위테스트에서도 걸리지 않는 자리다. 키 경로를 계약(`ARM_REPORT_KEY_PATHS`)으로 노출하고
**실제 리포트로 대조하는 테스트**를 얹어 잠갔다(`test_the_experiment_runner_reads_only_keys_this_report_actually_produces`).
같은 실행에서 팔 시간 초과가 러너 어휘 밖 예외로 새는 것도 함께 막았다(`ExperimentRefused`).

### 10-7. R2 반영 (Codex gpt-6-astra dissent 2회차 — `pmb_s05_r2.md`)

1회차 교정을 얹은 트리를 같은 렌즈가 다시 봤다. 원문을 **그대로** 싣는다(요약 아님).

> 대표님, 기존 마크 PIT 교정은 확인했으나 신규 결함이 남았습니다. W_d·레짐·보유수익률의 지연 수집 반례는 통과했습니다([report.py:2200](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:2200)).
> **S0:** funding은 `available_at/written_at`을 버립니다. UTC 17시에 알려진 +500이 15시 자산에 반영되어 **10,000→10,500**으로 재현됐습니다([report.py:1339](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1339), [report.py:1170](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1170)).
> **S1:** A 파산·B 전부 결측에도 `n_days=0`, `PASS_BY_SURVIVAL`입니다([paired_block.py:232](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/paired_block.py:232)).
> **S1:** 연구에 사용한 데이터를 final holdout으로 승인하며, 동일 파일도 출처 URL의 `/` 변경으로 봉인 정체성이 바뀝니다. 모두 재현했습니다([trials.py:420](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:420), [dataset.py:626](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/dataset.py:626)).
> **S1:** `max_ticks=300→600` 실험을 반복해도 trial은 2행뿐입니다. 평가창이 기록 키에서 빠집니다([experiment.py:462](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:462)).
> 검증: 207 passed·264 fixture 오류(임시경로도 권한 거부). 달력일·MDD·n_eff·ES·소급청산 funding 반례 통과; A 62파일 대조·19무기 조립 및 저장된 480좌표·scan_errors=0 확인했습니다.
> PM-B S05 R2: dissent — 차단 최소 집합: funding PIT 복구·결측 생존승 차단·holdout 열람/정체성 결속·평가창별 trial 기록
> END_OF_PMB_S05_R2

#### 항목별 재현 → 반영 (4/4 accepted — 기각 0)

**① S0 — funding PIT (`report.py`)**

* **재현**: 정산 시각 06-11 08:00Z(자정 이전) · 원장 가용 시각 06-11 17:00Z(자정 이후) · +500 을
  넣고 W_d 를 다시 세우니 **06-11 15:00Z(KST 자정) 자산 = 10,500** 이었다(seed 10,000). Codex 가
  말한 그 수 그대로다. 실행 출력: `[('2026-06-11', 10500.0, 500.0), ('2026-06-12', 10500.0, 500.0)]`.
* **원인**: `reconstruct_daily_equity` 의 funding 합산이 `settlement_at <= at` **하나만** 봤다.
  라이브 정산 게이트는 두 시계를 다 본다(`infra/effect_store.py:6503` —
  `settlement_at <= now AND available_at <= now`).
* **반영**: `FundingSettlement` 에 `available_at`(= 행의 `available_at`·`written_at` 중 **늦은 쪽**)을
  싣고, 합산 조건을 `settlement_at <= at AND available_at <= at` 으로 바꿨다. 스키마는 **건드리지
  않았다** — 두 컬럼은 이미 `shadow_funding_settlements` 에 있고(`effect_store.py:1320-1321`,
  migration `:1781`) 라이브 쓰기가 채운다(`:6604`). 두 컬럼이 다 빈 옛 행은 그 행이 들고 있는 가장
  늦은 시계(`settlement_at`·`observed_at`)로 내려간다(없는 시각을 지어내지 않는다). 읽기 쿼리는
  `SELECT *` + `_row_value` 로 두어, 컬럼 없는 세대의 DB 에서 쿼리가 죽고 `except` 가 그것을
  "정산 0 건"으로 삼키는 조용한 폴백을 막았다.
* **동류 전수(§3-K)**: 같은 "가용 시각 무시" 소비자가 **체결 행에도 있었다** — `shadow_account_fills`
  는 `available_at`(`:1261`)·`visible_at`(`:1282`)을 싣는데 `_read_fills` 가 둘 다 버렸다. 같은 계약을
  적용해(`_fill_available_at` = 관측시각 하한의 max) 자정 뒤에 원장이 알게 된 청산의 실현손익이 그
  자정 현금에 들어가지 않게 했다. **경계**: 창 분할(IS/OOS)·거래 단위 집계는 여전히 `observed_at`
  축이다 — "그 거래가 언제 일어났나"는 시장 사건 시각이 답하는 다른 질문이다.
* **테스트**: `test_a_funding_settlement_known_only_after_midnight_stays_out_of_that_equity` ·
  `test_a_fill_the_ledger_learned_after_midnight_stays_out_of_that_cash`
  (`tests/auto_trade/replay/test_report.py`).

**② S1 — 결측 생존승 (`learn/paired_block.py`)**

* **재현**: A 가 1 일차 파산(−∞)·나머지 결측, B 는 **전부 결측** → `n_days=0` 인데
  `verdict=PASS_BY_SURVIVAL` 이었다(테스트 첫 어서션에서 그대로 관측).
* **반영**: 생존승은 **관측된 사실**이어야 하므로, B 의 유한 관측일이 `min_days`
  (=`ceil(log2(1/α))`, α=0.0125 → 7) 미만이면 `INCONCLUSIVE(survival_without_sample:<n>/<min>)`.
  `min_days` 는 1회차와 같은 유도식을 그대로 쓴다(새 상수 0). B 의 유한 관측일은 pair 여부와
  무관하게 센다 — A 가 죽어 pair 가 없어도 B 가 살아 있던 날은 관측된 사실이다.
* **테스트**: `test_a_survival_pass_needs_the_surviving_arm_to_have_been_observed`
  (`tests/auto_trade/learn/test_paired_block.py`) — 0/7·3/7 은 거절, 7/7 은 생존승 유지(대조군).

**③ S1 — holdout 열람/정체성 결속 (`learn/trials.py` · `replay/dataset.py`)**

* **③-a 재현**: 연구 trial 이 이미 읽은 데이터 정체성을 그대로 `access_final_holdout` 에 넣으니
  통과했다(`DID NOT RAISE`). 열람 원장(`holdout_access`)은 "홀드아웃으로 열린 것"만 알고
  **연구가 읽은 것**은 모른다.
* **③-a 반영**: 두 구현(in-memory·sqlite) 모두 같은 트랜잭션 안에서 `trial_records` 를 대조해,
  그 정체성이 다른 trial 행에 나타나면 거절한다(`holdout_already_used_in_research`). 단
  **그 런이 방금 쓴 자기 계보 행은 제외**한다(`own_trial_id`) — 드라이버는 홀드아웃을 열기 전에
  자기 런의 trial 행을 먼저 쓰므로(봉인 뒤에는 append 가 거부되어 순서를 바꿀 수 없다), 그 행을
  세면 정상적인 홀드아웃 런이 **자기 자신 때문에** 거절된다.
* **③-b 재현**: 같은 파일·같은 sha256 인데 `source_base_url` 끝에 `/` 하나를 붙이자
  `content_digest` 가 `2dc6a24fe78b…` → `ed4788378c44…` 로 바뀌었다(이미 열어 본 창이 미사용으로
  복귀).
* **③-b 반영**: 정체성 문서에서 `source_base_url` 을 뺐다(1회차에 뺀 `dataset_id` 와 같은 이유).
  출처 주소·이름은 **기록 필드**로 `digest`(run identity 축)와 `as_document` 에 그대로 남는다 —
  두 축은 다른 질문이다. 파일 바이트가 바뀌면 정체성은 반드시 바뀐다(테스트가 그 대조군을 잡는다).
* **테스트**: `test_data_already_read_by_a_research_trial_cannot_become_the_final_holdout`
  (`tests/auto_trade/learn/test_acceptance_trials_pit.py`, 두 구현 모두) ·
  `test_content_identity_is_the_bytes_and_ignores_the_name_and_the_source_url`
  (`tests/auto_trade/replay/test_dataset.py`).
* **파급**: 드라이버 계보 테스트
  `test_a_campaign_records_every_run_and_seals_only_when_the_holdout_opens` 는 **연구와 홀드아웃을
  같은 데이터셋으로** 돌고 있었다 — 새 계약에서는 그것이 정확히 금지 대상이라, 같은 창으로 여는
  시도가 거절되는 것을 어서션으로 잡고 홀드아웃 런만 다른 창(`lifecycle=True` 데이터셋)으로 옮겼다.

**④ S1 — 평가창별 trial 기록 (`replay/experiment.py`)**

* **재현**: `max_ticks=300` → `600` 으로 두 번 돌려도 두 실행의 trial_id 집합이 **완전히 같았다**
  (`{'trial-886a6401…', 'trial-b7034ae5…'}` 두 번). 멱등 dedupe 가 반복 시험을 숨겨 DSR 분모가
  훼손된다.
* **반영**: 기록 키 = (캠페인 · 데이터 정체성 · code digest · **config digest** · **평가창** · 팔).
  평가창 축은 선언값(`step`·`warmup_ticks`·`max_ticks`)이다 — 데이터 정체성이 고정되면 이 셋이
  실제로 걷는 구간·좌표 수를 결정론적으로 정하고, 두 팔이 정말 같은 구간·같은 좌표 수를 걸었는지는
  팔이 돌아온 뒤 **실측값으로 다시 대조**한다(기존 window/planned_total 거절). 행이 스스로 어떤
  창인지 말하도록 가설 문장에도 인용한다(`… arm A [step=5m warmup=0 max_ticks=300]`).
* **테스트**: `test_a_different_evaluation_window_is_a_different_trial_row`
  (`tests/auto_trade/replay/test_experiment.py`) — 같은 창 반복은 멱등, `max_ticks`·`warmup` 이
  다르면 새 행.

#### R2 변경 파일 (이 라운드에서 내가 손댄 것 전부)

| 파일 | 변경 |
|---|---|
| `P/replay/report.py` | `FundingSettlement.available_at` 신설 · funding 합산 두 시계 게이트 · 체결 가용시각(`_fill_available_at`) 신설과 자정 현금 게이트 · 정산 읽기 `SELECT *`+`_row_value` |
| `P/learn/paired_block.py` | `finite_b` 계수 · `_bankrupt_verdict(finite_days_b, minimum_days)` — 생존승 표본 하한 |
| `P/learn/trials.py` | 두 구현에 연구 열람 봉인(`_researched_message`·`own_trial_id`) |
| `P/replay/dataset.py` | 내용 정체성에서 `source_base_url` 제외(이름·주소는 기록 필드) |
| `P/replay/driver.py` | 홀드아웃 열람에 `own_trial_id` 전달 + 계약 주석 |
| `P/replay/experiment.py` | `_evaluation_window` 신설 · trial 기록 키에 config·평가창 추가 · 가설에 창 인용 |
| `T/replay/test_report.py` | 반례 2건 + `_fill`/`FundingSettlement` 픽스처에 가용시각 |
| `T/learn/test_paired_block.py` | 반례 1건(0/7·3/7 거절, 7/7 유지) |
| `T/learn/test_acceptance_trials_pit.py` | 반례 1건(두 구현) |
| `T/replay/test_dataset.py` | 반례 1건(이름·URL 무관, 바이트 변화는 반영) |
| `T/replay/test_experiment.py` | 반례 1건 + 가설 문장 기대값 갱신 |
| `T/replay/test_driver.py` | 계보 테스트를 새 계약(연구 창 ≠ 홀드아웃 창)으로 갱신 |

**스키마 변경 0**(`effect_store` 무수정) · **신규 파일 0** · **커밋 0**.

#### R2 검증 (직접 실행한 출력 요약행 그대로)

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/replay tests/auto_trade/learn
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/safety_invariant_check.py
```

| 대상 | 요약행 |
|---|---|
| 지정(replay + learn) | `676 passed in 187.72s (0:03:07)` |
| 전체 `tests/auto_trade` | `6724 passed, 1 skipped in 422.12s (0:07:02)` |
| `safety_invariant_check.py` | `safety invariant check: PASS` |

R2 이전 같은 지정 스위트는 `670 passed` 였다 — 늘어난 **6 건이 이 라운드의 반례 테스트**(①2 · ②1 ·
③2 · ④1)이고, 전체는 `6718 → 6724` 로 같은 폭만큼 늘었다(기존 테스트 삭제·완화 0). 네 항목 전부
**수정 전에 실패**하는 것을 먼저 확인한 뒤 고쳤다(①은 10,500 재현 출력, ②는
`assert 'PASS_BY_SURVIVAL' == 'INCONCLUSIVE'`, ③-a 는 `DID NOT RAISE`, ③-b 는 digest 불일치,
④는 두 실행의 trial_id 집합 동일).

경계 준수: `P/execute/**`·`P/infra/**`(`effect_store` 포함)·`P/risk/**`·`P/manage/**`·`scripts/ops/**`·
`P/replay/{transport,clock}.py`·`data/**`·`config/**`·`.env` **무수정**(`git status` 로 확인).
**커밋하지 않았다.**

#### R2 잔여 위험 (숨기지 않고 적는다)

* **funding 가용시각의 실데이터 분포는 미측정**: 라이브·리플레이 스토어의 실제 `available_at`/
  `written_at` 이 `settlement_at` 과 얼마나 벌어지는지는 이 라운드에서 재지 않았다. 코드 경로상
  두 시계는 같은 tick 에서 찍히므로(정산 처리 트랜잭션) 기존 W_d 수치가 바뀔 이유는 없고 전체
  스위트도 그렇게 말하지만, **"실측으로 확인했다"고 말할 수 없다** — 다음 실런의 W_d 대조에서
  확인할 항목이다.
* **체결 `visible_at` 은 커밋 직후 봉인**이라 정상 경로에서는 관측시각과 같은 tick 이지만,
  크래시로 봉인이 밀린 행은 **더 늦은 시계로 봉인**된다. 그 경우 그 체결은 이전 자정들에서
  빠지는데, 그것이 PIT 상 옳은 답이다(그 시점의 프로세스는 그 행을 못 봤다) — 다만 그런 행이
  생기면 W_d 와 계좌 원장 합계가 그 자정에서 갈린다는 사실은 기록해 둔다.
* **평가창 축은 선언값**(step·warmup·max_ticks)이다. 데이터 정체성이 고정되면 실제 구간을
  결정론적으로 정하지만, 실측 `window_start/end`·좌표 수를 **행에 적지는 않는다**(계보 행은
  데이터를 열기 전에 쓰이므로 그 값이 아직 없다). 두 팔의 실측 창 일치는 런 뒤 거절 규칙이 계속
  지킨다.

### 10-8. R3 반영 (Codex gpt-6-astra dissent 3회차 — `pmb_s05_r3.md`)

2회차 교정을 얹은 트리를 같은 렌즈가 다시 봤다. 원문을 **그대로** 싣는다(요약 아님).

> S0 재현: 가용시각을 무시한 `_position_close_times`가 미래 소급청산으로 과거 펀딩 손실을 제거하여 자정 자산 **9,500→10,000**을 만듭니다([report.py:1136](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1136), [1263](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1263)).
> S1 재현: 동일 연구 행 재사용→`own_trial_id` 제외→holdout 승인; 메모리·SQLite 양쪽에서 확인했습니다([driver.py:1154](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1154), [trials.py:466](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:466)).
> 기존 funding·체결·결측 생존승·URL·평가창 회귀는 통과했습니다. 선언값 기반 창 키 자체의 추가 dedupe 결함은 확인하지 못했습니다([experiment.py:473](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:473)).
> 지정 테스트: **225 passed·284 errors**—임시경로 권한 거부로 전체 검증 미완료; 파일 수정 0입니다.
> PM-B S05 R3: dissent — 차단 최소 집합: 소급청산의 funding 역보정 PIT 복구·own_trial_id 연구 행 제외 우회 차단
> END_OF_PMB_S05_R3

#### 항목별 재현 → 반영 (2/2 accepted — 기각 0)

**① S0 — 소급청산 funding 역보정의 PIT (`P/replay/report.py`)**

* **재현**: seed 10,000 · 06-10 06:00Z 진입(마크 100.0 고정이라 미실현 0) · 펀딩 −500 은
  06-11 08:00Z 에 정산·인식·가용(= 그 자정에 이미 원장의 사실) · 청산 체결은 06-11 07:00Z 로
  **소급**됐고 원장 가용 시각은 06-11 17:00Z. → 06-11 15:00Z(KST 자정) funding 이 `0.0` 으로
  나와 자산이 **9,500 이 아니라 10,000** 이었다(실행 출력: `assert 0.0 == -500.0 ± 5.0e-04`).
  Codex 가 말한 그 수 그대로다.
* **원인**: R2 가 현금(`available_at`)과 정산(`available_at`) 두 평면은 PIT 로 막았는데, 그
  **사이의 파생값** 하나가 남아 있었다 — `_position_close_times(ordered)` 가 자정과 무관하게
  **전체** 체결로 완전청산 시각을 만들고, `_funding_accrued` 가 그것으로 정산을 제거했다.
  그래서 자정 뒤에 원장이 알게 될 소급 청산이 자정 전 펀딩 손실을 미리 지웠다.
* **반영**: `_position_close_times` 에 `at` 을 받아 **현금·장부를 세우는 그 필터와 같은 두 시계
  계약**(`observed_at <= at` 그리고 `available_at <= at`)으로 체결을 거른 뒤 청산 시각을 만들고,
  자정마다 다시 계산해 `_funding_accrued` 에 넘긴다. 역보정 규칙 자체(라이브
  `infra/effect_store.py:9337-9406` 대응)는 그대로다 — 바뀐 것은 그 판정의 **입력이 어느 시점의
  원장인가** 하나다. 다음 자정에서 청산이 원장에 실리면 역보정이 그때 반영된다.
* **동류 전수(§3-K)**: `reconstruct_daily_equity` 안에서 자정 루프 밖에 있던 파생값은 이 하나뿐
  이었다(`ordered`·`settled` 정렬과 `traded_days` 는 시점 판정이 아니라 정렬·달력 집합이라 PIT
  대상이 아니다). `_position_close_times`·`_funding_accrued` 는 이 함수 밖에 소비자가 없다
  (`grep` 전수: 각각 1 개 호출부).
* **테스트**:
  `test_a_backdated_close_the_ledger_learns_after_midnight_cannot_erase_that_days_funding`
  (`tests/auto_trade/replay/test_report.py`) — days[0] = funding −500·자산 9,500,
  days[1] = funding 0·자산 10,000(역보정이 원장 가용 시각 뒤에 반영되는 것까지 잡는다).

**② S1 — `own_trial_id` 우회 (`P/learn/trials.py` · `P/replay/driver.py`)**

* **재현**: 계보 다섯 축(캠페인·데이터·config·code·번들)이 **연구 런과 완전히 같은** 홀드아웃
  런을 돌렸다 — 같은 `trial_id` 가 나오고 `append_trial` 이 연구 행을 멱등으로 돌려주므로, 그
  행이 "이 런이 방금 쓴 자기 행"으로 제외돼 홀드아웃이 승인됐다(`DID NOT RAISE RuntimeError`).
  R2 의 자기 행 제외가 봉인을 통째로 여는 열쇠였다.
* **반영**: 자기 행 제외 기준을 **id 가 아니라 행의 모드**로 바꿨다.
  * `TrialRecord.mode` 신설(`TRIAL_MODE_RESEARCH='research_replay'` /
    `TRIAL_MODE_FINAL_HOLDOUT='final_holdout'`, 기본값 = 연구) — `_same_trial` 의 정체 축에도
    들어간다(모드가 다르면 다른 시험).
  * 연구 봉인 쿼리 = `data_digest = ? AND mode = 'research_replay'`(두 구현 공통, `trial_id`
    제외 없음). `own_trial_id` 인자는 두 구현·호출부에서 **제거**했다(죽은 인자 0).
  * SQLite `trial_records` 에 `mode TEXT NOT NULL DEFAULT 'research_replay'` 컬럼 + 옛 파일용
    `ALTER TABLE … ADD COLUMN` 마이그레이션(기존 `holdout_access.data_identity` 와 같은 방식).
    **옛 행은 연구로 간주** — 보수적으로 봉인이 닫히는 쪽으로 틀린다. INSERT 는 컬럼명을 적어
    마이그레이션 파일과 신규 파일의 열 순서 가정을 없앴다.
  * 드라이버의 `trial_id` 해시에 `mode` 를 넣어 홀드아웃 런이 연구 행과 **다른 행**이 되게 했다
    (그래야 자기 행을 쓰는 것과 연구 행을 세는 것이 분리된다).
* **경계**: `P/replay/experiment.py` 의 A/B 두 팔은 연구 재생이므로 기본값(연구)을 그대로 쓴다 —
  변경 0.
* **테스트**:
  `test_a_holdout_run_cannot_reuse_the_research_rows_identity_to_open_the_window`
  (`tests/auto_trade/replay/test_driver.py` — 러너 끝단 재현: 연구 런 → 같은 축의 홀드아웃 런 →
  `holdout_already_used_in_research`) ·
  `test_the_research_seal_excludes_the_runs_own_row_by_mode_not_by_id`
  (`tests/auto_trade/learn/test_acceptance_trials_pit.py` — **메모리·SQLite 양쪽**, 홀드아웃 모드
  행만 있는 창은 막히지 않는 대조군 포함) ·
  `test_a_trial_row_written_before_the_mode_column_counts_as_research`
  (같은 파일 — 모드 컬럼 이전 스키마의 행이 연구로 세어지는 마이그레이션 반례).

#### R3 변경 파일 (이 라운드에서 내가 손댄 것 전부)

| 파일 | 변경 |
|---|---|
| `P/replay/report.py` | `_position_close_times(ordered, *, at)` PIT 필터 + 자정별 재계산 |
| `P/learn/trials.py` | `TRIAL_MODE_*` 상수 · `TrialRecord.mode`(검증·`_same_trial`) · 연구 봉인 = 모드 쿼리 · `own_trial_id` 제거 · sqlite `mode` 컬럼·마이그레이션·명시 INSERT |
| `P/replay/driver.py` | 계보 키·행에 `mode` · 홀드아웃 열람에서 `own_trial_id` 제거 · 계약 주석 갱신 |
| `T/replay/test_report.py` | 반례 1건(①) |
| `T/replay/test_driver.py` | 반례 1건(② 끝단) |
| `T/learn/test_acceptance_trials_pit.py` | 반례 2건(② 두 구현 · 마이그레이션) |

**신규 파일 0** · **커밋 0** · 경계(`P/execute/**`·`P/infra/**`·`P/risk/**`·`P/manage/**`·
`scripts/ops/**`·`P/replay/{transport,clock}.py`·`data/**`·`config/**`·`.env`) **무수정**.
10-7 ③-a 의 `own_trial_id` 서술은 **이 절이 대체**한다(그 방식이 R3 의 S1 이었다).

#### R3 검증 (직접 실행한 출력 요약행 그대로)

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/replay tests/auto_trade/learn
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
& .\.venv-win\Scripts\python.exe -B -X utf8 scripts/diagnostics/safety_invariant_check.py
```

| 대상 | 요약행 |
|---|---|
| 지정(replay + learn) | `680 passed in 179.95s (0:02:59)` |
| 전체 `tests/auto_trade` | `6728 passed, 1 skipped in 463.29s (0:07:43)` |
| `safety_invariant_check.py` | `safety invariant check: PASS` |

R2 는 지정 `676` · 전체 `6724` 였다 — 늘어난 **4 건이 이 라운드의 반례 테스트**(①1 · ②3)이고 둘 다
같은 폭만큼 늘었다(기존 테스트 삭제·완화 0).

수정 **전** 두 반례가 실제로 실패하는 것을 먼저 확인했다(출력 그대로):

* ① `assert 0.0 == -500.0 ± 5.0e-04` — funding 이 지워져 자정 자산이 10,000 이었다.
* ② `Failed: DID NOT RAISE RuntimeError` — 연구 창을 그대로 홀드아웃으로 열었다.

#### R3 잔여 위험 (숨기지 않고 적는다)

* **`_position_close_times` 는 이제 자정마다 다시 돈다** — 비용은 (체결 수 × 자정 수)다. 30 일
  창·수천 체결까지는 무시 가능하고 이 라운드 전체 스위트 시간도 R2 와 같은 대역(7분대)이지만,
  체결 수가 크게 늘면 자정 루프 안에서 **현금 루프와 같은 순회를 두 번** 하는 구조가 먼저
  걸린다(두 순회를 한 번으로 접는 것이 다음 최적화 지점 — 지금 하지 않은 이유는 최소 변경).
* **모드 컬럼의 옛 파일 마이그레이션은 이 세션의 합성 DB 로만 검증**했다(반례 테스트 1건).
  실제 캠페인 원장 파일에 대고 연 적은 없다 — 다음 배치 실행에서 확인할 항목이다.
* **`experiment.py` A/B 팔은 계보 키에 모드가 들어가지 않는다**(그 러너는 홀드아웃을 열지 않고
  두 팔 모두 연구다). 나중에 그 러너가 홀드아웃을 열게 되면 드라이버와 같은 축을 넣어야 한다 —
  지금 넣으면 쓰지 않는 축이 trial_id 를 바꿔 기존 행과 갈린다.

### 10-9. R4 반영 (Codex gpt-6-astra dissent 4회차 — `pmb_s05_r4.md`)

3회차 교정을 얹은 트리를 같은 렌즈가 다시 봤다. 원문을 **그대로** 싣는다(요약 아님).

> R3 교정 확인: 소급청산 자산 **9,500→10,000** 테스트 통과, 동일 연구 행 재사용은 두 구현에서 거절됩니다([report.py:1180](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1180), [trials.py:56](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:56)).
> 검토한 소비 경로에서 추가 S0는 미발견입니다. `traded_days`·`by_symbol`은 집계용이며 실험 판정은 일별 수익률을 소비합니다([experiment.py:296](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:296)).
> **신규 S1 재현:** 원장 API에 `mode=final_holdout` 시험 2건을 기록하면 실제 열람 0건인데도 이후 같은 데이터의 holdout이 승인됩니다. 메모리·SQLite 메모리 DB 양쪽 확인: 모드와 실제 접근이 결속되지 않았습니다([trials.py:172](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:172), [trials.py:501](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:501)).
> 지정 테스트: **211 passed, 254 errors**(`.tmp_codex` 권한 거부); 별도 PIT 테스트 **3 passed**. 파일 수정 없음.
> PM-B S05 R4: dissent — 차단 최소 집합: final_holdout 모드와 실제 holdout 접근 결속
> END_OF_PMB_S05_R4

#### 항목별 재현 → 반영 (1/1 accepted — 기각 0)

**① S1 — `final_holdout` 모드가 실제 holdout 접근과 결속되지 않음 (`P/learn/trials.py` · `P/replay/driver.py`)**

* **재현**(수정 전 트리, in-memory 원장 직접 probe):
  `append_trial(mode=final_holdout)` 2 건 → `final_holdout trial rows: 2` · `holdout_access rows: 0`
  → 같은 정체성으로 `access_final_holdout` → `APPROVED anyway: W`. Codex 가 말한 그대로다.
  봉인 쿼리가 세는 것은 **연구 모드 행**이므로(R3 에서 자기 행 제외를 모드로 옮긴 결과), 모드
  라벨만 `final_holdout` 으로 적은 행은 아무것도 막지 않았다 — "이 창을 홀드아웃으로 채점했다"는
  계보를 남기면서 **열람을 소모하지 않는** 런이 가능했다.
* **원인**: 모드는 행에 적히는 **라벨**인데 열람은 별도 테이블의 **사실**이고, 둘을 잇는 계약이
  없었다. 드라이버가 두 콜(`append_trial` → `access_final_holdout`)로 나눠 부르는 한, 원장 API
  자체로는 첫 콜만 하는 호출자를 막을 방법이 없다.
* **반영(설계 고정)**:
  1. `append_trial` 은 **연구 행만** 받는다 — `mode=final_holdout` 행은 두 구현 모두 거절
     (`append_trial records research runs only: … written by open_final_holdout`).
  2. 새 원자 메서드 `open_final_holdout(trial, *, requested_at, reason, data_identity)` 하나가
     **한 트랜잭션**에서 ①캠페인 존재 ②이 캠페인 봉인 여부(단 **열람이 이 행에 결속된** 같은
     런의 재실행만 멱등 반환) ③`holdout_id` 중복 ④데이터 정체성 중복 ⑤같은 정체성의 기존
     trial 행(연구 행 → `holdout_already_used_in_research`, 결속 없는 홀드아웃 행 → `orphan …`)
     ⑥trial_id 충돌을 검사한 뒤 **열람 행과 계보 행을 함께** 삽입한다. 요청 검증은 두 구현
     공용 헬퍼(`_holdout_request`)가 하고, 행이 적은 창(`data_digest`)과 열람이 소모하는 창
     (`data_identity`)이 **다르면 거절**한다(라벨과 소모가 갈리는 틈 제거).
  3. `holdout_access` 에 `trial_id` 컬럼 + `ALTER TABLE` 마이그레이션(옛 행 NULL 허용). 불변식 =
     **`final_holdout` 행 존재 ⇔ 같은 `trial_id` 의 `holdout_access` 행 존재**.
  4. 단독 `access_final_holdout` 은 **제거**했다(위임 아님). 남겨두면 계보 행 없는 열람 행을
     만들 수 있어 불변식의 반대 방향이 뚫린다 — 호출자는 드라이버 1 곳과 테스트뿐이라 전부
     새 메서드로 재배선했다(죽은 코드 0).
  5. 드라이버 `_bind_trial_lineage` 는 연구 런 = `append_trial`, 홀드아웃 런 = `open_final_holdout`
     한 콜. `experiment.py` 의 A/B 두 팔은 연구 전용이라 `append_trial` 그대로다(배치 러너도
     `final_holdout=False` 고정).
* **엄격도 상향(프롬프트 설계 ①)**: 봉인 검사는 **모드 무관**으로 같은 정체성의 기존 trial 행
  전부를 본다 — 결속된 홀드아웃 행은 데이터 봉인이 먼저 잡고, 남는 것은 옛 파일의 **고아**
  홀드아웃 행뿐이라 그것도 fail-closed 로 거절한다(그 행이야말로 "채점했는데 아무것도 소모하지
  않은" 런의 흔적이다).
* **테스트**(`tests/auto_trade/learn/test_acceptance_trials_pit.py`, 두 구현 모두):
  * `test_a_final_holdout_row_cannot_be_written_without_opening_the_holdout` — (a) 라벨 행 거절
    (b) Codex 반례 2 건 뒤에도 열람이 **처음 여는 것**이고 그것이 캠페인을 봉인.
  * `test_opening_the_final_holdout_writes_the_access_and_the_row_together` — 두 행이 함께
    커밋되고(`holdout_access.trial_id` 대조) 같은 런의 재실행은 멱등, 라벨/창 불일치·연구 모드
    행·고아 홀드아웃 행은 거절.
  * 기존 R2·R3 반례는 그대로 유지하되 호출을 새 API 로 옮겼다.
    `test_the_research_seal_excludes_the_runs_own_row_by_mode_not_by_id` 는 이제 **더 강한**
    반례를 든다 — 홀드아웃 런이 연구 행과 **같은 trial_id** 를 들고 와도 열리지 않는다.

#### R4 변경 파일 (이 라운드에서 내가 손댄 것 전부)

| 파일 | 변경 |
|---|---|
| `P/learn/trials.py` | `append_trial` 이 `final_holdout` 행 거절(두 구현) · `access_final_holdout` → **원자 `open_final_holdout(trial, …)`** 로 교체(단독 API 제거) · `HoldoutAccess.trial_id` + sqlite `holdout_access.trial_id` 컬럼·`ALTER TABLE` 마이그레이션 · 봉인 검사 모드-무관 확대(고아 홀드아웃 행 거절) · 공용 헬퍼 `_holdout_request`·`_append_only_research_message`·`_orphan_holdout_message`·`_insert_trial`·`_access_from_row` |
| `P/replay/driver.py` | `_bind_trial_lineage` 재배선 — 연구 런 `append_trial` / 홀드아웃 런 `open_final_holdout` 한 콜 · 계약 주석 갱신 |
| `T/learn/test_acceptance_trials_pit.py` | 신규 반례 2건 + 기존 홀드아웃 테스트 9건을 새 API 로 재배선(R2·R3 반례 포함, 삭제·완화 0) |
| `T/replay/test_experiment.py` | 스텁 원장 docstring 의 옛 API 이름 1줄 |
| `01_flow_V3/REPLAY_LAB_DESIGN.md` · 본 세션 파일 §5 | 죽은 API 이름(`TrialLedger.access_final_holdout`) 소비 표면 갱신(§3-O) |

**신규 파일 0** · **커밋 0** · 경계(`P/execute/**`·`P/infra/**`·`P/risk/**`·`P/manage/**`·
`scripts/ops/**`·`P/replay/{transport,clock}.py`·`data/**`·`config/**`·`.env`) **무수정**.
10-7 ③-a·10-8 ①의 `access_final_holdout` 서술은 **이 절이 대체**한다(그 API 는 이제 없다).

#### R4 검증 (직접 실행한 출력 요약행 그대로)

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade/replay tests/auto_trade/learn
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
& .\.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py
```

| 대상 | 요약행 |
|---|---|
| 지정(replay + learn) | `682 passed in 186.27s (0:03:06)` |
| 전체 `tests/auto_trade` | `6730 passed, 1 skipped in 390.40s (0:06:30)` |
| `safety_invariant_check.py` | `safety invariant check: PASS` |

R3 은 지정 `680` · 전체 `6728` 이었다 — 늘어난 **2 건이 이 라운드의 반례 테스트**이고 두 대상이
같은 폭만큼 늘었다(기존 테스트 삭제·완화 0 — 9 건은 호출만 새 API 로 옮겼다).

수정 **전** 반례가 실제로 실패하는 것을 먼저 확인했다(출력 그대로):

* 신규 테스트 2 건 → `2 failed, 19 deselected`
  (`AttributeError: 'SqliteTrialLedger' object has no attribute 'open_final_holdout'`).
* 원장 직접 probe(수정 전 트리, in-memory):
  `final_holdout trial rows: 2` · `holdout_access rows: 0` · `APPROVED anyway: W`.

#### R4 잔여 위험 (숨기지 않고 적는다)

* **옛 원장 파일의 고아 홀드아웃 행은 이 세션의 합성 DB 로만 검증**했다(반례 테스트 1건).
  실제 캠페인 원장 파일에 대고 연 적은 없다 — `holdout_access.trial_id` 마이그레이션도 같다
  (다음 배치 실행에서 확인할 항목).
* **불변식의 강제는 원장 API 계층까지다.** sqlite 파일을 직접 여는 코드는 여전히 `trial_records`
  에 `final_holdout` 행을 넣을 수 있다(테이블 제약이 아니라 메서드 계약으로 막았다). 파일 직접
  쓰기까지 막으려면 트리거·체크 제약이 필요한데, 이번 라운드 범위 밖이라 하지 않았다.
* **멱등 재실행의 판정 근거는 `holdout_access.trial_id` 결속**이다. 결속 축이 없는 옛 열람 행
  (NULL)은 그 판정에 쓰이지 않아 재실행이 `campaign is sealed` 로 거절된다 — 보수적으로 닫히는
  쪽이지만, 옛 파일에서 홀드아웃 런을 재실행하면 통과가 아니라 거절이 나온다는 뜻이다.
* **`experiment.py` A/B 팔은 여전히 `append_trial`(연구 전용)** — 그 러너가 나중에 홀드아웃을
  열게 되면 드라이버처럼 `open_final_holdout` 로 가야 한다(지금 넣으면 쓰지 않는 축이 trial_id
  를 바꿔 기존 행과 갈린다 — R3 잔여 위험과 같은 이유).

---

## §11 lead 통합 — 검수 원문(Codex astra R1~R5 · opus quant-reviewer) 과 최종 판정

검수 격리: 작성자 외 2렌즈(Codex gpt-6-astra 모델-독립 REFUTE + opus quant-reviewer) → 교정 4회차(§10-6~10-9) → Codex R5 **sign**. 학습 루프 S0 최중검수 기준: R1 S0(마크 PIT `captured_at`), R2 S0(펀딩 정산 `available_at`/`written_at`), R3 S0(소급청산 역보정 입력의 PIT) 3건 전부 반례 테스트로 고정 후 해소. S0 잔존 0.

### Codex R1
> S0 accepted — W_d 조회가 `captured_at`을 버립니다. 자정 10초 뒤 수집값으로 과거 자산 1,000→1,050 재현: [report.py:1818](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1818).
> S1 accepted — holdout 우회: 원장 없는 배치·실험은 미기록이며, 같은 데이터도 캠페인·holdout 이름 변경으로 두 번 열립니다. dataset_id 변경도 결속 키를 바꿉니다: [driver.py:1076](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1076), [universe.py:90](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/universe.py:90).
> S1 accepted — 파산일 제외가 생존편향을 만듭니다. B의 마지막 날 −∞에도 `bankrupt_days=1, verdict=PASS` 재현: [paired_block.py:167](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/paired_block.py:167).
> S1 accepted — 보존된 A에 S03 RF1 호출이 남았습니다. 인자 2개 호출과 구형 1개 계약이 충돌하여 TypeError를 재현했습니다: [A 호출:223](/C:/Users/ddolm/AppData/Local/Temp/s05/ab/arm-a/auto_trade/weapons/RF1_band_fade_scalp/blueprint.py:223), [A 계약:176](/C:/Users/ddolm/AppData/Local/Temp/s05/ab/arm-a/auto_trade/scenario/geometry_primitives/structural_target.py:176).
> S1 accepted — 자정 직전 1분짜리 창도 완전한 달력일 1개로 계산합니다. 첫 수익률은 전일 자정 대신 seed 대비입니다: [report.py:1081](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1081).
> S2 accepted — 생산 지표도 왜곡됩니다. 첫날 −10%에 MDD=0, 동시 동일군집 3종목에 n_eff=3(군집 적용=1) 재현; ES도 R 대신 로그수익 단위입니다: [report.py:1382](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1382), [1398](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1398).
> S0 rejected(검토 경로 한정) — 보유 중 excursion은 `as_of=min(now,closed_at)`으로 제한됩니다. dict 순서 독립성·config.digest 동일성도 확인했습니다: [exit_review.py:1256](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/exit_review.py:1256), [experiment.py:297](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:297).
> uncertain — 생애 통합 재검증은 임시경로 쓰기 제한으로 미확인: 지정 스위트 **289 passed, 349 errors**. 픽스처 두 변경에서 기대값 은폐 근거는 발견하지 못했습니다. 파일 수정 0.
> PM-B S05: dissent — 차단 최소 집합: W_d의 captured_at ≤ 자정 PIT 복구
> END_OF_PMB_S05

### opus quant-reviewer
> ## S05 슬라이스 적대 검수 (quant 렌즈 — REFUTE)
> 
> **① Role/goal** — 수식·회계·통계·PIT 관점의 적대 재계산. 편집 0(Read/Grep/Glob only). 아래는 확정 판정이 아니라 **리뷰 스택(`/deep-review learning-loop`+`/indie-review`+모델-독립 채널)에서 확인할 후보 지적**입니다.
> 
> **② Inspected scope** — `P/learn/paired_block.py`(전문) · `P/replay/experiment.py`(전문) · `P/replay/report.py:963-1260,1290-1440,1516-1700,2030-2100` · `P/replay/driver.py:590-900,1030-1130,1255-1315` · `P/learn/acceptance.py`(전문) · `P/learn/trials.py`(전문) · `P/replay/universe.py:60-100,270-362` · `P/replay/batch.py:337-395` · `P/app/bootstrap.py:606-700,952-971` · `P/learn/exit_review.py`(grep: as_of/available_at/horizon) · `P/infra/effect_store.py:9320-9440,9540-9550` · `P/risk/portfolio_reducer.py:290-345` · `T/learn/test_paired_block.py` · `T/replay/test_experiment.py` · `T/replay/test_report.py:1495-1690` · `T/replay/test_driver.py:204-345` · `01_flow_V3/DESIGN_V2_REBUILD.md §8·§11(S05)·§15.4` · 저자 보고서.
> 
> **③ Facts checked (직접 확인만)** — 계보 게이트는 `load_universe` **앞**(driver.py:684-692)이고 `manifest_refs`는 manifest만 읽음(universe.py:314-341). 성숙 다이얼은 transport+clock 동시 주입 요구로 라이브 조립에서 raise(bootstrap.py:683-692), `review_config_digest`에 포함(exit_review.py:911-915). 복기 record는 `available_at=now`(1468·1596), 결정 record는 `as_of=min(now, closed_at)`(1256). W_d 마크는 `bisect_right` 로 자정 **이하**만(report.py:2047-2055). 현금 항등식은 원장 갱신식(effect_store.py:9543-9548)과 동일하고 funding은 분리 버킷이라 이중계상 없음. `run_experiment`는 source digest 상이·universe/config digest 동일을 **실제로 assert**(experiment.py:285-301). 산술 재계산: n=2·Δ={0.01,0.03}에서 재표본 평균 원자 {0.01,0.02,0.03}, P(0.01)=0.25 > α=0.0125 → `lcb=0.01>0` → **PASS**.
> 
> **④ Files changed** — none (read-only).
> 
> **⑤ Findings**
> 
> | # | Sev | 분류 | 근거 1줄 (file:line) |
> |---|---|---|---|
> | 1 | S1 | accepted | **최소 pair 일수 하한 없음** — 퇴화 가드는 `ucb<=lcb`만 잡아 n=1만 막고, n=2 전부 양수 Δ면 `lcb>0`→PASS (`paired_block.py:199-233`); 그 상태를 만드는 픽스처가 이미 존재(`T/replay/test_experiment.py:131-146` → n_days=2, Δ={0.01,0.03}) |
> | 2 | S1 | accepted | **파산 팔도 PASS 가능** — `bankrupt_days`는 세기만 하고 판정식에 없음(`paired_block.py:167-169,230-233`), DESIGN_V2_REBUILD.md:357 "전체 달력일·**파산 포함**"과 불일치. 위 픽스처가 정확히 "B 파산 + mean_diff +0.02" |
> | 3 | S1 | accepted | **단위 불일치가 임계 비교에 실제 진입** — 일 로그수익 ES(`report.py:1419-1421`)가 R 단위 임계 2.0과 비교(`acceptance.py:225-231`) → 사실상 상시 통과 게이트("임의 통과값 금지" 계약 §11 S05과 충돌). 현 disposition이 INCONCLUSIVE라 피해는 아직 잠복 |
> | 4 | S2 | accepted | **ES 산식** — `len(losses) < tail`이면 분모가 `tail`이라 꼬리를 과소평가(`report.py:1414-1421`); 정의는 "최악 5% 일 수익의 평균"이지 "손실만 골라 tail로 나눔"이 아님 |
> | 5 | S2 | accepted | **선행 부분일이 완전 달력일로 계상** — docstring "앞뒤 토막은 행이 되지 않는다"(`report.py:1074-1077`)와 달리 첫 자정 앞 토막이 1행+ℓ_d(vs seed)로 실림; 테스트가 그 거동을 고정(`T/replay/test_report.py:1556` = 09:00 KST 시작인데 첫 행이 완전일) → `calendar_days` 인플레 |
> | 6 | S2 | accepted | **계보 결속이 캠페인당 런 1회로 봉인** — `append_trial`+`access_final_holdout`를 1콜로 묶음(`driver.py:1109-1122`)+seal(`trials.py:262-269`) → ①DSR 분모가 될 다중 시험 축적 불가 ②**승격 모드 A/B 불가**(B 팔이 봉인에 걸림 = 모든 실험이 research_replay) |
> | 7 | S2 | accepted | **스윕 경로 계보 0** — `batch.py:372`가 `trial_ledger` 없이 `run_replay` 호출 → 19무기 스윕 전량이 계보 미기록, DESIGN:306 "전체 trial 보존" 미충족 |
> | 8 | S2 | accepted | **창 동일성 미검증** — 러너가 3 digest만 대조(`experiment.py:285-302`), `window_start/end`·좌표 수는 `ArmResult`에 실리지도 않음 → 창이 어긋나면 refuse가 아니라 `unpaired_days`로 조용히 흡수 |
> | 9 | S2 | uncertain | 오프라인 funding이 라이브의 backdated-close 역보정(`effect_store.py:9398-9406`)과 `settlement_at`↔`observed_at` 축 차이를 재현하지 않음 → 그 경로에서 W_d ≠ 리듀서 equity(리플레이에서 재현 여부 미실측) |
> | 10 | S2 | uncertain | A 팔이 `%TEMP%` 하이브리드 트리라 저장소 산출물에서 재생성 불가(source `19ddb695922e…`) → 실행 §7의 계보가 재현 불가(저자도 S2로 자인) |
> | 11 | S3 | accepted | `evaluate_partial_acceptance`는 `AcceptanceMetrics.__post_init__`의 범위·유한·타입 검증을 우회(`acceptance.py:311-359`) → 미래 생산자가 NaN을 주면 비교가 전부 False = 조용한 통과(latent_coupling) |
> | 12 | S3 | accepted | PASS/REJECT를 한 산출에서 동시 판정 → 총 오류예산 2α=0.025(`paired_block.py:230-233`), §15.4는 단계당 α=0.0125 단측 |
> | 13 | S3 | uncertain | `manifest_refs`가 manifest의 **자기보고** digest를 재계산 없이 사용(`universe.py:333`, 재계산 검증은 `dataset.py:717-720`에만) → 계보 키 변조 가능(봉인 자체는 우회 못 함) |
> | 14 | S0 | rejected | 미래 유입 경로 미발견 — `available_at=now`(exit_review.py:1468,1596) · `as_of=min(now,closed_at)`(1256) · W_d 마크 ≤ 자정(report.py:2047-2055) · 성숙 다이얼 라이브 차단(bootstrap.py:683-692) |
> | 15 | — | rejected | 회계 이중계상·0채움·파산 처리 정상: cash 항등식 = 원장식(effect_store.py:9543-9548), 결측=결측(report.py:1128-1143), 파산 이후 전부 terminal(1104-1118) |
> | 16 | — | rejected | 픽스처 수정이 기대값을 고쳐 거동 변화를 숨겼는가 → `tests/auto_trade/replay`에 하드코딩 digest **0건**(정규식 `[0-9a-f]{16,}` 무매치), 두 수정 모두 입력 결정론 복구 |
> 
> 검수 채널 사용 내역: 자체 정독·재계산만(quant 렌즈 1개). 모델-독립 검수 미수행 → `self-reviewed, no cross-model`.
> 
> **⑥ S0 미해소 잔존** — 없음(§③ 추적 근거). 단 이 렌즈는 Claude 맹점을 공유하므로 S0 부재 선언의 권위는 아니며, `/deep-review learning-loop`+`/indie-review`+codex/grok 교차가 필요합니다.
> 
> **⑦ Recommendation** — **defer(비차단) + 승격 사용 전 필수 보완 3건**: #1·#2(판정 하한·파산 처리 — PASS를 사는 조건이 현재 2일이면 충분하다는 것이 실질 위험), #3(ES 단위 — 이름을 고치든 게이트를 미생산으로 강등하든 둘 중 하나). #6·#7은 S14가 DSR/PBO를 만들기 전에 결정해야 하는 계보 설계 판정이라 지금 올려두는 편이 쌉니다. 나머지는 보완 입력.
> 
> END_OF_S05_REVIEW

### Codex R2
> 대표님, 기존 마크 PIT 교정은 확인했으나 신규 결함이 남았습니다. W_d·레짐·보유수익률의 지연 수집 반례는 통과했습니다([report.py:2200](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:2200)).
> **S0:** funding은 `available_at/written_at`을 버립니다. UTC 17시에 알려진 +500이 15시 자산에 반영되어 **10,000→10,500**으로 재현됐습니다([report.py:1339](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1339), [report.py:1170](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1170)).
> **S1:** A 파산·B 전부 결측에도 `n_days=0`, `PASS_BY_SURVIVAL`입니다([paired_block.py:232](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/paired_block.py:232)).
> **S1:** 연구에 사용한 데이터를 final holdout으로 승인하며, 동일 파일도 출처 URL의 `/` 변경으로 봉인 정체성이 바뀝니다. 모두 재현했습니다([trials.py:420](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:420), [dataset.py:626](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/dataset.py:626)).
> **S1:** `max_ticks=300→600` 실험을 반복해도 trial은 2행뿐입니다. 평가창이 기록 키에서 빠집니다([experiment.py:462](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:462)).
> 검증: 207 passed·264 fixture 오류(임시경로도 권한 거부). 달력일·MDD·n_eff·ES·소급청산 funding 반례 통과; A 62파일 대조·19무기 조립 및 저장된 480좌표·scan_errors=0 확인했습니다.
> PM-B S05 R2: dissent — 차단 최소 집합: funding PIT 복구·결측 생존승 차단·holdout 열람/정체성 결속·평가창별 trial 기록
> END_OF_PMB_S05_R2

### Codex R3
> S0 재현: 가용시각을 무시한 `_position_close_times`가 미래 소급청산으로 과거 펀딩 손실을 제거하여 자정 자산 **9,500→10,000**을 만듭니다([report.py:1136](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1136), [1263](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1263)).
> S1 재현: 동일 연구 행 재사용→`own_trial_id` 제외→holdout 승인; 메모리·SQLite 양쪽에서 확인했습니다([driver.py:1154](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1154), [trials.py:466](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:466)).
> 기존 funding·체결·결측 생존승·URL·평가창 회귀는 통과했습니다. 선언값 기반 창 키 자체의 추가 dedupe 결함은 확인하지 못했습니다([experiment.py:473](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:473)).
> 지정 테스트: **225 passed·284 errors**—임시경로 권한 거부로 전체 검증 미완료; 파일 수정 0입니다.
> PM-B S05 R3: dissent — 차단 최소 집합: 소급청산의 funding 역보정 PIT 복구·own_trial_id 연구 행 제외 우회 차단
> END_OF_PMB_S05_R3

### Codex R4
> R3 교정 확인: 소급청산 자산 **9,500→10,000** 테스트 통과, 동일 연구 행 재사용은 두 구현에서 거절됩니다([report.py:1180](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/report.py:1180), [trials.py:56](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:56)).
> 검토한 소비 경로에서 추가 S0는 미발견입니다. `traded_days`·`by_symbol`은 집계용이며 실험 판정은 일별 수익률을 소비합니다([experiment.py:296](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:296)).
> **신규 S1 재현:** 원장 API에 `mode=final_holdout` 시험 2건을 기록하면 실제 열람 0건인데도 이후 같은 데이터의 holdout이 승인됩니다. 메모리·SQLite 메모리 DB 양쪽 확인: 모드와 실제 접근이 결속되지 않았습니다([trials.py:172](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:172), [trials.py:501](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:501)).
> 지정 테스트: **211 passed, 254 errors**(`.tmp_codex` 권한 거부); 별도 PIT 테스트 **3 passed**. 파일 수정 없음.
> PM-B S05 R4: dissent — 차단 최소 집합: final_holdout 모드와 실제 holdout 접근 결속
> END_OF_PMB_S05_R4

### Codex R5 — sign
> R4 반례 차단 확인: 단독 쓰기 경로 미발견, 다른 런의 멱등 재사용 거절·원자 롤백 통과입니다([trials.py:209](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:209), [trials.py:560](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/trials.py:560)).
> 불일치 거절은 홀드아웃 전용이며, 연구 런은 실제 정체성을 직접 기록합니다([driver.py:1151](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/driver.py:1151), [experiment.py:496](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/replay/experiment.py:496)).
> 지정 테스트 195 passed·216 errors(`.tmp_codex` 권한 거부); 메모리 DB 대체 핵심 6테스트·추가 반례 통과, 신규 S1 이상 미발견입니다.
> PM-B S05 R5: sign
> END_OF_PMB_S05_R5

lead 주: Codex 세션의 "N errors" 는 전부 그쪽 샌드박스 임시경로 쓰기 제한(수집 오류)이며 코드 결함 근거로 채택하지 않음 — lead 환경 전체 회귀는 아래 §12.

## §12 lead 전체 회귀 (교정 4회차 트리, `tests/auto_trade` + `tests/test_crypto_desk.py`)
`6840 passed, 1 skipped in 429.80s (0:07:09)` · `safety invariant check: PASS` · `prompt drift audit: PASS`
