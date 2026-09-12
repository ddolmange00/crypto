# S18 evidence evaluator — 2026-09-11 bounded implementation

**09-12 최신 인수: 기존 M2/M3/M4 평가에 공유 SQLite ledger의 global-look CAS·KST 물리창 선소비 계약을 추가하고 302개 검증 통과.** 신규 등록 API에서는 다른 digest의 창 중첩과 이름/정책 변경에 의한 look 초기화를 거절한다. 실제 경제 증거를 평가한 결과는 없으므로 S18 경제 달성은 계속 INCONCLUSIVE이다. 기존 S12 arm/runner/운영 DB를 읽거나 실행·수정하지 않았다. 아래 09-11 표는 이전 인수 기준이며 최신 계약은 다음 절이 우선한다.

## 09-12 global trial/look·물리 평가창 원장 인수

이번 수정 소유는 `P/learn/trials.py`, `P/replay/report.py`, 신규 `T/learn/test_growth_trial_registry.py`와 본 산출이다. 기존 `learn/acceptance.py`의 통계·loader guard는 변경하지 않고 adapter로 소비한다. source/alias/clock guard·risk/app/infra는 수정하지 않았다.

```python
from auto_trade.learn.trials import SqliteTrialLedger, TrialWindow
from auto_trade.learn.acceptance import evaluate_growth_holdout
from auto_trade.replay.report import growth_evaluation_document

ledger = SqliteTrialLedger(shared_trial_db, clock=actual_aware_clock)
k = ledger.next_growth_look_index()  # advisory; 이후 frozen spec에 결속. 실제 승인 때 CAS.
# 기존 GrowthEvaluationSpec/Campaign/TrialRecord를 동일 k·digest·계보로 구성한다.
result = evaluate_growth_holdout(
    spec, campaign=campaign, trial=trial, ledger=ledger.for_growth(spec),
    load_evidence=lazy_actual_evidence_loader, requested_at=actual_aware_clock(),
)
document = growth_evaluation_document(
    result, registration=ledger.read_growth_look(spec.trial_id),
)

# 연구 자료 접근도 새 trial을 읽기 전에 실제 접근 날짜로 기록한다.
ledger.append_trial(research_trial, window=TrialWindow(start_date, end_date))
```

`Campaign` 등록·digest 및 `TrialRecord` 구성 규칙은 기존 API와 같다. `append_trial(window=...)`는 research-only이며 campaign을 먼저 등록한다. window는 실제 읽을 기간이어야 하며 연구 자료의 접근 범위를 점수 계산 구간보다 좁게 적지 않는다. `load_evidence`를 호출하기 전에 frozen trial, 기존 holdout, 물리창, look receipt가 하나의 `BEGIN IMMEDIATE` transaction으로 commit된다. write 실패는 전부 rollback하고, loader 실패/표본 부족/경제 기각은 이미 소비한 look/window를 반환하지 않는다.

| 계약 | 구현 근거 | 검증·제한 |
|---|---|---|
| 전역 look | `P/learn/trials.py:506/826` | 같은 공유 ledger의 **모든 final holdout 접근 수+1**을 k로 요구. candidate/policy/code/data/campaign 변경으로 재시작 불가. 순번 조회는 제안값이며 concurrent k=1 두 요청 중 하나만 loader 도달. 기존 α=.0125/[k(k+1)] 유지 |
| 물리창 | `P/learn/trials.py:191/814` | KST 날짜 `[start,end)`. digest와 독립적으로 모든 이미 접근한 연구/최종 창과 overlap 검사. 부분 겹침·포함·완전 포괄 거절, 인접 창 허용. 심볼별 독립성 가정 없이 전체 계좌 평가창을 공통으로 소모 |
| 과거 미기록 | `P/learn/trials.py:821` | 과거 trial/access 중 window 없는 행이 있으면 새 registered final은 `physical trial history is unattested`. 과거 행을 삭제/변경하거나 기간을 사후 붙여 미사용으로 만들지 않음. 기존 API 호출 동작은 보존하나 그 행은 새 영속 검증의 근거가 아님 |
| 물리 clock | `P/learn/trials.py:235/876` | 완료된 창·trial/access≤실제 주입 clock, 마지막 window write clock보다 역행하면 거절. receipt에 최초 requested/written 보존. source·holdout·look이 같은 commit이며 loader보다 먼저 완료 |
| receipt/재개 | `P/learn/trials.py:218/498/889` | trial/campaign/candidate/spec/k/window/code/policy/data/requested/written 보존. retry는 기존 동일 receipt만 반환하며 변경·기존 미등록 holdout의 사후 승격은 거절 |
| 보고 소비 | `P/replay/report.py:1394` | `growth_evaluation_document`가 평가 결과와 receipt 모든 좌표를 대조하고 3개 registry unresolved를 해소한다. 각 stage 판정은 그대로 사용. 하나라도 표본 미충족이면 inconclusive, 충족된 stage 중 reject가 있으면 reject, 모두 accept이면 통계 계약 accept. 실제 거래 가능성/집행 fidelity까지 입증하지 않음 |
| 메모리 경계 | `P/learn/trials.py:279`, report 위 API | InMemory는 같은 오류/소비 계약을 테스트하지만 receipt.durable=False. 보고서에 `trial_registry_not_durable`을 남기고 최종 inconclusive 유지 |

**중요한 소비 경계:** 기존 `GrowthEvaluation.as_document()`의 보수적 최종 INCONCLUSIVE와 기존 unresolved는 그대로다. 원장까지 검증된 최종 문서는 `growth_evaluation_document(..., registration=...)`로 얻는다. 해당 API는 읽기/직렬화만 하며 registry를 새로 쓰지 않는다. 이번 inspection에서 `for_growth` 생산/소비는 trials/report와 신규 테스트에 연결돼 있고 기존 `replay/experiment.py:605`는 아직 `append_trial`에 structured window를 공급하지 않는다. **새 실행 runner가 위 API·실제 run metadata·동일 공유 ledger를 사용하도록 배선하는 작업은 후속**이다. 이미 돌고 있는 S12의 기록 형상은 바꾸지 않는다. 새 빈 DB/분리 ledger로 과거 열람 이력을 초기화해도 된다는 계약이 아니다.

이번 검수는 작성자 REFUTE이며 신규 agent/독립 모델/ollama는 실행하지 않았다(cap·기존 실행 보존). 현재 반례 분류:

| 판정 | 실행 근거 |
|---|---|
| accepted/fixed | `test_growth_trial_registry.py:41/58/66`: 이름·정책·content 변경 k reset 및 연구/최종 창 overlap 거부 |
| accepted/fixed | `:80/93`: legacy 기간 미기록 및 holdout 사후 receipt 부착 차단 |
| accepted/fixed | `:104/117`: clock 역행·미래 접근은 loader0; loader crash 뒤 reopen해도 k/window 소비·receipt/JSON 동일 |
| accepted/fixed | `:141/156`: SQLite 삽입 실패 주입 시 4원장 모두0, concurrent k1은 성공1·거절1 |
| accepted/fixed | `:176/194`: 다른 receipt로 통과 세탁 불가, insufficient는 inconclusive, 합성 accept/reject 산술은 기존 stage 결과로만 결정, 메모리 결과는 영속 승격 불가 |
| rejected | 첫 crash fixture의 최종 결과를 reject로 기대한 테스트 assertion: 실제 월/hit support 부족으로 inconclusive가 맞아 expectation 수정 |
| uncertain / 외부 증거 | 실제 run metadata의 진실성·fill/cost/funding·원천 가시성·용량·충분한 독립 달력월/일은 이번 fixture로 입증하지 않음. 임의 의존 과정에 대한 exact finite-sample 보장도 아님 |

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/learn/test_growth_trial_registry.py tests/auto_trade/learn/test_growth_evidence.py tests/auto_trade/learn/test_acceptance_trials_pit.py tests/auto_trade/learn/test_paired_block.py tests/auto_trade/learn/test_cross_symbol_predictive.py tests/auto_trade/replay/test_report.py --basetemp .tmp/s18_registry_final --tb=short
# 302 passed in 20.93s; 신규 registry 27개 포함
.venv/Scripts/python.exe -B scripts/diagnostics/ast_safety_check.py --paths 00_auto_trade/src/auto_trade/learn/trials.py 00_auto_trade/src/auto_trade/replay/report.py --json
# scanned_files=2, critical_count=0, warning_count=0
```

`git diff --check` exit0(CRLF 안내만). 현재 위 검증집합 실패0. 이전 275개/300개 결과는 이 실행으로 확장했다. S12 원본 PID 계속 실행 중이라는 lead의 정정 인수를 따르며 해당 프로세스·출력·DB는 본 작업에서 조사/변경하지 않았다.

## 09-11 이전 평가기 인수 근거

읽은 권위: `01_flow_V3/DESIGN_V2_REBUILD.md:357`, `01_flow_V3/11_replay/plan.md:245`, 같은 bundle `carryover_inventory.md:34`.

경로 약칭: `P=00_auto_trade/src/auto_trade`, `T=tests/auto_trade`.

| 소유/계약 | 구현·근거 | 판정과 경계 |
|---|---|---|
| 통계 owner | `P/learn/acceptance.py:360`, `:548` | 기존 PF/net-R acceptance와 별도 typed 계약. `replay/experiment.py` 실행기는 변경하지 않음 |
| 기존 통계 재사용 | `P/learn/cross_symbol_predictive.py:198` → `circular_block_ci`; 기존 paired block 길이·해상도와 effective_n 사용 | 절대 로그수익을 직접 입력. 가상 zero arm이나 재표본을 독립 관측으로 추가하지 않음 |
| M2 | `P/learn/acceptance.py:577` | 전체 KST 달력일을 검증한 뒤 완전한 비중첩 달력월별 합의 평균 하한 ≥ `log(1.5)`. 부분 경계월은 INCONCLUSIVE; 30일 환산·부분월 삭제 없음 |
| M3 | `P/learn/acceptance.py:554`, `:590` | 일 로그수익 평균 하한 ≥ `log(1.10)`. +3/+5%를 목표 통과로 사용하지 않음 |
| M4 | `P/learn/acceptance.py:477`, `:584` | 일 로그 하한 ≥ `log(1.20)` AND hit 하한 ≥ .95. 정확한 Beta 역함수와 동등한 binomial tail 역산값을 `iid_hit_rate_lower_bound`로 별도 표시; indicator block 하한도 함께 요구. IID 식만으로 시간 의존성을 입증하지 않음. 전부 성공/실패로 유효 표본·bootstrap이 퇴화하면 INCONCLUSIVE |
| alpha/재현 | `P/learn/acceptance.py:360` | α=.0125/[k(k+1)], k 양의 정수(bool 거부). candidate/policy/code/data/campaign/trial/KST창/k/seed/resamples/일·월 block을 spec digest에 고정. 꼬리당 재표본 <1이면 계산 전에 INCONCLUSIVE |
| 모집단·결측·파산 | `P/learn/acceptance.py:548`, `P/replay/report.py:1345` | 하루 누락·중복·역순·창 밖 날짜·NaN/+∞/bool/None·계보 불일치는 INCONCLUSIVE. 확인된 bankruptcy는 −∞ terminal로 보존하며 유한 손실 대입하지 않음. 결측과 파산이 함께 있으면 결측 사유와 terminal을 모두 보존 |
| 입력/직렬화 owner | `P/replay/report.py:1275`, `:1331`, `:1345` | `DailyEquityCurve`→`GrowthEvidence` 읽기 전용 변환. KST 종료 자정·실측 equity/log 일치 검사. 일 equity·baseline·기존 log의 float 정밀도를 보존해 JSON 재개 시 작은 양수를 0으로 바꾸지 않음 |
| 미사용 평가창 | `P/learn/acceptance.py:601` → 기존 `P/learn/trials.py:525` | campaign 등록/검증 → 원자 final trial+holdout seal → 저장 시계 검증 → loader. research에서 사용한 동일 content·이름만 바꾼 재소비·변경된 retry 거부. loader 실패 후 seal 유지; 동일 trial 재개는 최초 receipt 유지 |
| 최종 승격 | `P/learn/acceptance.py:459` | `stages[].disposition`은 조건부 통계 결과. `as_document().final_disposition`은 현재 항상 `inconclusive`; 이 값을 승격 결과로 소비해야 함 |

통합 API:

```python
GrowthEvaluationSpec(
    candidate_id, policy_digest, code_digest, data_identity,
    campaign_id, trial_id, window_start, window_end, look_index, seed,
    resamples=10_000, daily_block_length=None, monthly_block_length=None,
)
growth_evidence_from_daily_equity(
    curve, *, candidate_id, policy_digest, code_digest, data_identity,
) -> GrowthEvidence
evaluate_growth_evidence(spec, evidence) -> GrowthEvaluation  # pure, holdout未結束
evaluate_growth_holdout(
    spec, *, campaign, trial, ledger, load_evidence, requested_at,
) -> GrowthEvaluation
```

`window_start/end`는 `date`, KST `[start,end)`이다. `data_identity`는 이름 없는 `replay/universe.py:105 universe_data_identity(refs)`의 content identity를 전달한다. `Campaign.acceptance_spec_digest=spec.digest`, `TrialRecord.hypothesis="s18:"+spec.digest`, trial의 code/data/config는 spec의 code/data/policy digest와 일치하고 mode는 `final_holdout`이어야 한다. 최초 `registered_at`/`created_at`을 재개 시 보존한다. **load_evidence 내부에서만** 실제 curve를 열고, adapter의 metadata는 실제 run에서 가져온다. spec에 맞추려고 run metadata를 재명명하면 안 된다. wrapper의 계보·seal·시계 거부는 예외로 반환하며 loader를 실행하지 않는다. 입력 관측 부족은 결과의 INCONCLUSIVE로 반환한다.

독립 REFUTE: Descartes 1개, source read-only, 임시 fixture만 사용하고 종료/닫음. 모델 독립 검수로 주장하지 않는다. 재현 스크립트/초기 출력은 `.tmp/s18_refute_probe.py`, `.tmp/s18_refute_probe.out`에 있다. 재현을 영구 회귀 테스트로 흡수했다.

| 분류 | 재현/판정 | 보완·검증 |
|---|---|---|
| S1 accepted, fixed | 기존 ledger에 종료 전 최초 접근 또는 미래 등록시각이 저장돼 있어도 caller 시각만 통과하면 loader 호출됨 | `acceptance.py:621` 실제 반환 registration/access를 loader 전에 비교. `T/learn/test_growth_evidence.py:259`, `:275` 저장 시계 및 최초 seal보다 이른 retry 차단 |
| S2 accepted, fixed | 최초 접근 KST 표기, reopen은 UTC 표기로 동시각 receipt의 JSON이 달라짐 | UTC canonical serializer. `T/learn/test_growth_evidence.py:198` 최초/재개 문서 동일 |
| S2 accepted, fixed | 정확히 +20%의 `log(1.2)`가 `log1p(.2)`보다 작아 hit 탈락 | 생산자와 같은 `log(1.20)` 사용. `T/learn/test_growth_evidence.py:142` exact 통과, 바로 아래 nextafter는 탈락; epsilon 허용 없음 |
| S2 accepted, fixed | 일 equity/baseline 표시 반올림으로 작은 양수가 0이 되어 reopened curve가 파산으로 변함 | 통계 입력 equity/baseline 정밀도 보존. `T/learn/test_growth_evidence.py:321` JSON 왕복 후 입력·판정 동일 |
| rejected | stage ACCEPT가 최종 승격 ACCEPT를 만든다는 주장 | probe 최종 결과 모두 INCONCLUSIVE. 최종 계약과 단계 통계는 명시적으로 분리 |
| uncertain / 잔여 | 전역 look 순번의 정당성, 다른 content digest의 기간 중첩·선택창 재사용, 실제 fill/cost/funding 계보의 진실성 | 이번 두 owner 밖의 durable runner/ledger 및 실제 자료로 확인 필요. arbitrary dependent 과정에 대한 exact finite-sample 보장도 주장하지 않음 |

최종 실행:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/learn/test_growth_evidence.py tests/auto_trade/learn/test_acceptance_trials_pit.py tests/auto_trade/learn/test_paired_block.py tests/auto_trade/learn/test_cross_symbol_predictive.py tests/auto_trade/replay/test_report.py --basetemp .tmp/s18_evidence_verified
# 275 passed in 11.04s (신규 40개 포함)
.venv/Scripts/python.exe -B scripts/diagnostics/ast_safety_check.py --paths 00_auto_trade/src/auto_trade/learn/acceptance.py 00_auto_trade/src/auto_trade/replay/report.py --json
# scanned_files=2, critical_count=0, warning_count=0
git diff --check -- 00_auto_trade/src/auto_trade/learn/acceptance.py 00_auto_trade/src/auto_trade/replay/report.py tests/auto_trade/learn/test_growth_evidence.py
# exit 0; Windows CRLF 안내만
```

실행 이력: 최초 신규 34pass/2fail(사유 assertion·UTC serializer), 이후 271pass. 독립 반례 흡수 중 serializer 신규 테스트 1fail/274pass → 정확한 DailyEquityPoint serializer에 수정 적용 → 위 최종275pass. 존재하지 않는 분리 test_acceptance/test_trials 경로로 시도한 명령은 collection 0건이었고 실제 결합 파일 `test_acceptance_trials_pit.py`로 재실행했다. **현재 위 검증집합 실패 0개.**

**09-11 인수 당시 미완료 → 09-12 보완:** durable global-look과 물리 평가창 원장의 제한 범위 구현·검증은 위 최신 절에서 인수한다. 실제 신규 runner의 structured window/등록 adapter/보고 API 배선과 충분한 경제 자료 평가는 남아 있다. 이전 09-11 작업도 fixture 산술만 실행했으며 무거운 replay/ollama/운영 DB·실행/타 프로젝트 읽기0, risk/infra/app/UI 수정0이었다. 당시 역할은 구현·자체검증+독립 REFUTE였으며 이번 09-12 확장과 구분한다.
