# Heisenberg independent order-path / QA REFUTE

- 검수 시각: 2026-09-11 05:27 KST. 기준 HEAD: `d9e526811d777756a341beed7fa86285ba56a8fa`와 당시 dirty diff.
- 최신 판정(05:33 KST 재검수): **H1 accepted S2 → 수정 확인·해결**, 미해결 accepted finding 0건. 최초 검수에서 재현된 S0/S1은 없습니다. 전체 S12 완료 또는 실자료 A/B 승인 판정은 아닙니다.
- 독립 검수 대상: lead의 `observe/models.py`, `observe/sources/binance_rest.py`, `execute/{queue_model,passive_measurement}.py`, `infra/{passive_measurement_store,effect_store}.py`, `replay/driver.py`. 추가로 daily/capture audit/dashboard의 cash 소비 hunk와 `learn/exit_review.py` 읽기 경로를 대조했습니다.
- 본인이 작성한 `replay/{dataset,loader,transport}.py` 및 대응 테스트는 인터페이스 배경입니다. 해당 파일에 대한 독립 검수라고 주장하지 않습니다.
- 소스·테스트 직접 변경 0. 이 문서만 작성했습니다. 검증은 순수 함수 또는 pytest 임시 저장소에서 실행했으며, 운영 runtime/collector 기동·운영 DB 쓰기·설치·네트워크 요청은 하지 않았습니다.
- 방법: `investigate` 코드베이스 모드의 producer→consumer 추적, dirty diff 대조, 실행 가능한 반례. 계획 근거: `01_flow_V3/07_execute/plan.md:279` 및 `:301`, 기존 조사 근거: `01_flow_V3/07_execute/research.md:307`, `:353`. 외부 사실을 이번 검수에서 새로 조회하지 않았습니다.

## H1 — accepted / S2 → 해결: v2 측정의 보존 상한이 q를 사용하여 nq로 뒷받침되지 않는 체결을 유효 표본으로 인정

최초 검수 당시 위치와 코드(수정 전 증거):

- `00_auto_trade/src/auto_trade/execute/passive_measurement.py:400` — `available = max(0.0, batch[0].quantity - tape.effective_queue_remaining)`.
- `00_auto_trade/src/auto_trade/execute/queue_model.py:284` — 실제 큐 차감은 `aggregate.queue_quantity`.
- 같은 파일 `:293` — 주문량의 `1e-9` 이내 잔량은 전체 체결로 올립니다.

최소 반례: 초기 큐 1, 주문 2, 전체 q=4, non-RPI nq=2.999999999. 큐 모델이 지원 수량 1.999999999를 전체 2로 올린 뒤, 측정 보존 검사는 q=4를 사용하므로 초과량을 놓칩니다. 반면 같은 유효 수량을 q=2.999999999/nq 미제공으로 전달하면 기존 검사는 `passive_quantity_unmeasured`로 제외합니다. 결함은 수량 보존의 미세 경계이며 실거래 누수나 큰 체결량 오차로 확대 해석하지 않습니다.

PowerShell, 저장소 루트에서 실행한 순수 반례:

```powershell
@'
import sys, runpy, json
from pathlib import Path
sys.path.insert(0, str(Path('00_auto_trade/src').resolve()))
n = runpy.run_path('tests/auto_trade/execute/test_passive_measurement.py')
for label, q, nq in [('q_control', 2.999999999, None),
                     ('v2_nq', 4.0, 2.999999999)]:
    spec = n['_spec']()
    result = n['advance_passive_measurement'](
        n['start_passive_measurement'](spec),
        (n['_trade'](1, quantity=q, normal_quantity=nq),),
        as_of=n['DEADLINE'])
    print(json.dumps(dict(
        case=label, model_version=spec.model_version, q=q, nq=nq,
        filled=result.tape_state.filled_quantity,
        closed_reason=result.closed_reason,
        unevaluable_reason=result.unevaluable_reason,
        sample_exists=n['passive_measurement_sample'](result) is not None)))
'@ | .venv-win/Scripts/python.exe -B -
```

수정 전 실행 결과(최초 문서 작성 직전 재현 포함):

```json
{"case":"q_control","model_version":"paper_queue_model_v2","q":2.999999999,"nq":null,"filled":2.0,"closed_reason":"unevaluable","unevaluable_reason":"passive_quantity_unmeasured","sample_exists":false}
{"case":"v2_nq","model_version":"paper_queue_model_v2","q":4.0,"nq":2.999999999,"filled":2.0,"closed_reason":"horizon_complete","unevaluable_reason":null,"sample_exists":true}
```

수정 제안: v1의 `normal_quantity=None` 변환 이후 보존 검사도 `batch[0].queue_quantity`를 사용하십시오. v1/q-only 동작은 유지하고, long/short 및 분할 입력에서 nq 경계 반례를 추가하는 것이 적절합니다. 검수자는 수정하지 않았으며 발견 즉시 lead에 전달했습니다. 최초 문서의 미수정 상태는 아래 재검수 결과로 대체합니다.

### H1 최종 재검수 — 2026-09-11 05:33 KST

**accepted S2 / resolved.** lead 변경 `execute/passive_measurement.py:400`은 보존 상한에 `batch[0].queue_quantity`를 사용합니다. `:392`의 v1 변환 뒤에 계산하므로 과거 q-only 의미는 유지됩니다.

독립 재검수 범위는 이 상한 hunk와 `tests/auto_trade/execute/test_passive_measurement.py:78`의 신규 테스트 4가지뿐입니다. LONG/SHORT × 일괄/분할 입력을 확인했고, 분할 경로는 중간 상태를 직렬화·복원합니다. 각 경우 v2의 미지원 dust를 표본에서 제외하며 동일 입력의 v1 표본은 유지한다는 assertion까지 통과했습니다.

```powershell
.venv-win/Scripts/python.exe -B -m pytest tests/auto_trade/execute/test_passive_measurement.py::test_normal_volume_conservation_rejects_unsupported_dust_after_restart -q -p no:cacheprovider -o addopts=
# 4 passed in 0.49s
```

위 H1 단일행 반례도 재실행했으며, 대조군과 nq 입력 모두 다음과 같이 제외됐습니다.

```json
{"case":"q_control","filled":2.0,"closed_reason":"unevaluable","unevaluable_reason":"passive_quantity_unmeasured","sample_exists":false}
{"case":"v2_nq","filled":2.0,"closed_reason":"unevaluable","unevaluable_reason":"passive_quantity_unmeasured","sample_exists":false}
```

신규 finding은 없습니다. 아래 196개는 최초 검수 실행 이력이며, 이번 재검수는 위 4개와 기존 H1 순수 반례만 실행했습니다. lead의 `nq_conservation_fix.xml` 관련 137개 통과는 독립 실행 수에 합산하지 않았습니다. Euler 소유 `binance_rest.py` 및 다른 범위는 재검수하거나 수정하지 않았습니다.

## 범위별 반증 결과

아래 severity는 검토한 결함 가설의 등급입니다. rejected 행은 해당 결함을 발견했다는 의미가 아닙니다.

| ID | 가설 / 판정 | 코드 근거 | 반례 시도 및 실행 결과 |
| --- | --- | --- | --- |
| R1 | nq=0 소실 또는 잘못된 nq의 큐 유입 — **S2 / rejected** | `observe/models.py:740`, `:759`; `observe/sources/binance_rest.py:542`; `execute/queue_model.py:284` | 미제공/0/양수 분리, 명시적 null·bool·음수·NaN·Infinity·nq>q 거절을 parser 테스트로 확인. ID는 0 nq에서도 남고 큐 소진량만 0입니다. H1의 측정 상한 문제는 별도입니다. |
| R2 | 200 `[]`를 실패로 처리하거나 빈본문/HTTP 실패까지 정상 tail로 수용 — **S2 / rejected** | `observe/sources/binance_rest.py:1292`, `:1483`, `:1508` | aggTrades만 `allow_empty=True`. 기존 kline 기본 계약은 유지됩니다. parser 20개 및 실제 zip→REST parser→collector→entry 임시 하니스가 통과했습니다. 부분 0.4→전체 체결, 중간 blank tail, 매 tick 체결량=보호량을 확인했습니다. |
| R3 | nq/basis 추가가 과거 proof digest 또는 v1 표본을 변경 — **S1 / rejected** | `infra/effect_store.py:165`, `:3017`, `:3179`; `infra/passive_measurement_store.py:66`, `:109`, `:557`; `execute/passive_measurement.py:392` | 기본 optional 필드 생략, codec 왕복 및 실제 recovery proof 저장/재독 통과. HEAD의 과거 순수 digest 함수를 AST로 추출해 현재와 직접 대조한 결과 동일했습니다. nq=0/양수/archive basis는 각각 다른 digest입니다. v1은 q-only를 유지하고 현재 cohort SQL은 v2만 선택합니다. |
| R4 | 새 만료 좌표가 passive tick에 도달하지 않거나 만료 전에 관측 — **S0 / rejected** | `replay/driver.py:1046`, `:1154`, `:1921`; `app/ticks.py:916` | passive lane은 entry 바로 전이고 내부 cadence 재차단이 없습니다. 순수 좌표 probe에서 주문 7.000345초→7.001/7.002초, 측정 13.000678초→13.001/13.002초를 생성했습니다. 서브밀리초는 올림입니다. 초기 probe의 바닥 반올림 가정은 원문과 출력으로 기각했습니다. zip 통합 테스트에서 tape→entry 및 같은 tick 보호 순서를 확인했습니다. |
| R5 | funding attachment가 모든 required missing을 무조건 통과 — **S1 / rejected** | `replay/driver.py:1382` | driver 경계 순수 probe: `captured_funding_covers_missing(entry)=False`면 `ReplayRefused`, True면 수용, 동일 missing entry를 판정 함수에 전달했습니다. 이 probe는 driver 배선 검증이며, 본인 작성 loader의 coverage 증명 자체에 대한 독립 검수는 아닙니다. |
| R6 | 캡처 projection을 wire EXACT 또는 event clock으로 표시 — **S2 / rejected** | `replay/driver.py:1663`, `:1688` | 실제 함수와 임시 manifest를 쓰는 테스트에서 `order_book_depth=CAPTURED_BOOK_LEVELS`, event_time=None이면 `top_of_book=ABSENT`, `execution=MODELED`, event count=0, continuous coverage=False를 확인했습니다. nq 미제공과 archive availability 가정도 execution note에 명시됩니다. |
| R7 | cash 소비자가 미래/불명 visibility나 legacy R 비율을 main cash로 복원 — **S0 / rejected** | `learn/exit_review.py:153`, `:168`, `:179`; `scripts/analysis/daily_self_review.py:680`; `dashboard/crypto_reader.py:2225`, `:2314`, `:2327` | 단일 read transaction에서 visible/recorded cutoff를 적용합니다. missing/future visible_at은 main ratio=None. visible v2만 overlay, legacy R 비율은 별도 필드입니다. 테스트에서 base/legacy R 값과 DB 파일 바이트가 유지됐습니다. 이 판정은 cash overlay의 PIT이며 daily의 다른 집계 전체에 대한 historical-PIT 보증은 아닙니다. |
| R8 | unavailable/실패/무효 R 행이 cash 통계에서 탈락하거나 v1 non-null을 수용 — **S2 / rejected** | `scripts/analysis/capture_audit.py:103`, `:130`, `:287`; `scripts/analysis/daily_self_review.py:753`, `:771`; `learn/exit_review.py:189` | 후속 unavailable supplement가 이전 available 비율을 대체하고 null/사유를 남겼습니다. R 없는 행도 전체 coverage 분모에 포함됩니다. bool/NaN/Infinity/string non-null v1 비율은 거절되며 읽기 오류는 명시적으로 노출됩니다. 관련 cash 소비자 검증 38개 통과. |
| R9 | 계좌 현금에 funding 이중합산 또는 소급 종결 뒤 보존된 raw funding 재합산 — **S1 / rejected** | `infra/effect_store.py:9919`, `:9929`, `:10068`; `scripts/analysis/daily_self_review.py:179`, `:269` | 원천은 cash=seed+gross realized−fees, funding은 별도 계좌 축입니다. 대사는 수량상 flat인 position의 close observed_at 이후 raw funding을 제외하며 제외 금액/건수를 남깁니다. ±7 반례에서 정상 state 통과, 잘못된 raw 합을 state에 추가하면 실패. ADD/부분청산·수수료 rebate·단일 조회 transaction 회귀도 통과했습니다. |

## 실행 검증

총 **196 passed**, 실패한 pytest 없음. 각 명령은 `-B`, `-p no:cacheprovider`, `-o addopts=`로 실행했습니다. 기존 테스트의 합격은 H1을 검출했다는 의미가 아닙니다.

```powershell
.venv-win/Scripts/python.exe -B -m pytest tests/auto_trade/execute/test_passive_fill.py tests/auto_trade/execute/test_passive_measurement.py tests/auto_trade/infra/test_passive_measurement_store.py -q -p no:cacheprovider -o addopts=
# 133 passed in 6.17s

.venv-win/Scripts/python.exe -B -m pytest tests/auto_trade/observe/test_binance_rest.py -k 'aggregate or agg_trades' -q -p no:cacheprovider -o addopts=
# 20 passed, 99 deselected in 1.11s

.venv-win/Scripts/python.exe -B -m pytest tests/test_daily_self_review.py tests/test_capture_audit_cell_decomposition.py tests/test_crypto_dashboard_app.py -k 'account_reconciliation or cash or exit_review_quotes_bot or exit_review_add_suppresses or null_capture or unversioned_recorded_ratio or legacy_report' -q -p no:cacheprovider -o addopts=
# 38 passed, 139 deselected in 4.57s

.venv-win/Scripts/python.exe -B -m pytest tests/auto_trade/replay/test_driver.py -k 'archive_tape_driver_projects or captured_levels_without_event_clock or boundary_defer_is_not_lost or settlement_instant_decision' tests/auto_trade/app/test_passive_conflict_resolution.py -k 'archive_tape_driver_projects or captured_levels_without_event_clock or boundary_defer_is_not_lost or settlement_instant_decision or normal_quantity' -q -p no:cacheprovider -o addopts=
# 4 passed, 119 deselected in 3.29s; recovery test was not selected by this expression.

.venv-win/Scripts/python.exe -B -m pytest tests/auto_trade/app/test_passive_conflict_resolution.py::test_recovery_proof_roundtrip_binds_non_rpi_volume -q -p no:cacheprovider -o addopts=
# 1 passed in 1.21s
```

추가 pure probe 결과:

```json
{"legacy_digest_unchanged":true,"none_zero_positive_archive_basis_digests_distinct":true,"digest":"345c64ef882f289fa539657fb988410bee8469cafcf636596f07685deee91c53"}
{"dynamic_deadline_coordinates":["2026-09-09T00:00:07.001000+00:00","2026-09-09T00:00:07.002000+00:00","2026-09-09T00:00:13.001000+00:00","2026-09-09T00:00:13.002000+00:00"],"submillisecond_deadlines_ceil_not_early":true,"coverage_false_refused":true,"coverage_true_admitted":true}
```

## 미확인 경계

- 실제 ETH 1,089,588행 + 두 captured book의 1poll/24poll 비교와 maker/taker A/B 전체 결과는 **uncertain / 검증 미수행**입니다. lead의 실행 결과를 이 검수자의 독립 실행으로 합산하지 않았습니다.
- fidelity의 capture snapshot count/receipt 범위는 loaded attachment의 자료 목록입니다. 실제 replay window에서 소비된 snapshot 수 또는 연속 book coverage를 증명하지 않습니다.
- captured funding coverage는 driver가 manifest 범위 기본 API로 판정합니다. 더 좁은 선택 실행 창만 covered인 경우까지 허용하는 정책이나 본인 작성 loader의 증명 정확성을 이번 독립 판정에 포함하지 않습니다.
- 전체 회귀는 lead 소유입니다. 본 문서는 위 focused tests와 순수 반례 시점의 결과입니다.
