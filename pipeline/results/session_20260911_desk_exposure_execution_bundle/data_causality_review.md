# Data-causality QA REFUTE — 2026-09-11

대표님 요청 범위의 독립 검수를 종료합니다. **최종 분류(리드 반론 반영): accepted S0 1원인(2반례), S2 4원인(5반례); uncertain S2 1원인(R6, 1반례). 기존 지정 테스트 59 passed, 독립 기대 assertion 8 failed / 대조군 5 passed.** R6의 assertion 실패만으로 새 물리 setup 사건이 증명되지는 않습니다. S0는 검수 스냅샷의 새 두 timeline에서 과거 가시성 계약 위반이며, 실제 실행·학습 오염까지 입증한 것은 아닙니다. 리드의 후속 visibility helper 보완은 이 최초 검수 결과와 별도로 검증합니다. 본 reviewer는 해당 소스를 수정하지 않았습니다.

역할: 본 reviewer=data-causality QA REFUTE, Kepler=safety REFUTE(최대 1개 순차, 결과 회수 후 종료). 저장소 소스·기존 테스트는 read-only, 반례 코드와 DB는 `.tmp/`만 사용했습니다. 운영 DB/API·수집기·다른 프로젝트 접근 없음. 본인이 작성한 `infra/source_availability.py`는 독립 검수에서 제외했습니다. 사용 가능한 목록에 이 로컬 백엔드 검수에 직접 적용할 skill은 없어 rg/원문/pytest를 사용했습니다.

대상은 `observe/models.py`의 SourceMetricIdentity/SourceAvailability/MarketEvidenceState, `observe/market_view.py`, `scenario/models.py`의 기존 ScenarioHypothesis, `scenario/materializer.py`, `infra/observation_snapshots.py`, `infra/scenario_store.py`, `app/scan.py`입니다. 리드의 후속 TradeCampaignSpec/InventoryLayerRef 및 DX04 effect_store/trade_campaign_ledger 변경은 이 검수 스냅샷에 포함하지 않습니다.

아래 코드 경로는 `00_auto_trade/src/auto_trade/` 상대경로, 테스트 경로는 `tests/auto_trade/` 상대경로입니다. 소유 계획의 DX01→DX02→DX03 계약과 실제 producer→schema→scan→durable reader 및 기존 assertion을 대조했습니다. 부재 주장은 아래 명시한 경로의 관찰 범위에 한정합니다.

| ID / 판정 | 실제 반례와 영향 범위 | 근거 file:line / 기존 테스트의 빈틈 | 해야 할 최소 작업 |
|---|---|---|---|
| R1 **S0 accepted** | seal clock을 T+10초로 저장한 후 T+6초 조회는 비어 있음. clock을 T+5초로 역행시키고 같은 source as-of=T의 합법 revision을 저장하면 **동일한 T+6초 조회에 새 데이터가 등장**합니다. market/hypothesis 양쪽에서 재현. 최초 as-of를 미래로 주거나 DB를 직접 조작한 반례가 아닙니다. | `infra/observation_snapshots.py:478`의 MAX(seal,written,as_of), `:494` writer, `:269` cutoff reader; `infra/scenario_store.py:1309`, `:1316`, `:1110`도 같은 구조. revision conflict 검사는 통과하지만 이전 durable 가시성보다 뒤라는 조건은 없습니다. `observe/sources/exchange_clock.py:255`의 now는 wall-clock+offset이며 별도 monotonic duration이 이를 보장하지 않습니다. 기존 `observe/test_market_evidence.py:88`, `scenario/test_hypothesis_set.py:74`는 정상 방향 clock/CAS만 검사합니다. | 두 writer/recovery seal에 영속 clock 역행 거부 또는 가시성 단조성 계약을 적용하고 close/reopen에서도 유지. receipt/as-of를 재작성해 해결하지 말 것. scan의 ancestry/CAS가 일부 경로를 막을 수 있으므로 **운영 주문 오염까지 확대 주장하지 않음**. |
| R2 **S2 accepted** | 동일 closed bars/facts/flow를 1초 뒤 재수신하고 receipt clock만 바꾸면 evidence refs/raw digests는 같지만 state digest가 `ab04aa4d…`→`309aa9fd…`로 바뀝니다. 재수신만으로 market revision이 생길 수 있습니다. | `observe/market_view.py:114` receipt→availability, `:136` item; `observe/models.py:249` payload 기반 digest는 item.available_at을 포함. `infra/observation_snapshots.py:508`은 state digest로 dedup. 기존 `observe/test_market_evidence.py:53`는 frame/decision만 바꾸고 receipt는 유지합니다. | 의미상 source identity와 delivery clock을 분리해 동일 payload 재수신을 새 근거/confirmation으로 세지 않기. 최초 가시성·만료는 보존. |
| R3 **S2 accepted** | 모든 item이 만료된 market state를 T+5시간의 새 유효 detection과 결합하면 active 가설과 weight가 산출됩니다. | `scenario/materializer.py:70`는 state.as_of만 확인, `:87` context 및 `:98` trend 소비 시 item expiry 미확인, `:132` active. `:94`의 만료 검사는 detection에만 적용. 기존 `scenario/test_hypothesis_set.py:55`는 hypothesis 자체 TTL을 검사합니다. | decision_at에서 필요한 근거의 가시성/expiry를 재평가하고 만료 근거로 active/weight를 만들지 않기. 현재 scan은 보통 fresh state를 rebuild하므로 **stale history 직접 소비 경계의 결함**으로 한정. |
| R4 **S2 accepted** | H4 EMA 99<101에 slope +0.3을 주면 기존 구조 함수와 H4 item.structural_direction은 None입니다. 그런데 trend_strength=tanh(0.3)의 부호로 active continuation/countertrend가 만들어집니다. | `observe/market_view.py:128`, `:138`, `:156`; 기존 구조 규칙 `:294`; `scenario/materializer.py:98`→`:108`은 H4 표시 strength를 종류 결정에 사용합니다. H1은 `:87`의 structural_direction을 소비. 기존 `scenario/test_hypothesis_set.py:41`은 H1 opposite slope 반례만 있습니다. | H4 구조 방향과 연속 표시 strength를 분리해 구조 미확정 상태는 미확정으로 유지. H1 context/M15 pressure로 H4 구조를 대체하지 않기. |
| R5 **S2 accepted — 부분 배선** | snapshot의 유효 SourceAvailability만 r1→r2(raw/receipt/supersedes 포함)로 바꾸거나 population_version만 변경해도 MarketEvidenceState digest가 완전히 같습니다. source 모델 자체의 identity 구분은 정상입니다. | `observe/market_view.py:152`는 부적격 source만 unavailable에 넣고 적격 source provenance는 소비하지 않습니다. snapshot 필드 `observe/models.py:1716`, future guard `:1728`; scan의 state 생산 `app/scan.py:1198`. `observe/test_source_availability_models.py:86`는 series identity 구분을 통과하지만 state까지의 전달은 검사하지 않습니다. | 실제 연결 대상 source의 series/observation/revision/raw/coverage provenance를 state에 결속. 값 없는 근거를 임의 score로 승격하지 않기. **검사한 scan 경로에서는 DX01 source_availability 입력 배선도 아직 확인되지 않아 현행 live 신호 오염으로 단정하지 않음**. provider/value 소비 연결은 lead 통합 의존. |
| R6 **S2 uncertain — 실제 새 setup 사건 증거 필요** | T+6분에 새 opinion_id/observed_at/유효 TTL과 fresh market items를 주면 이력 없이 3 active, 기존 이력을 주면 과거 3 expired만 남는 실행 차이는 재현했습니다. 그러나 리드 지적대로 **새 opinion ID·시각만으로 새 물리 declaration을 증명하지 못합니다**. 이를 확정된 episode 영구잠금 결함으로 판정했던 최초 분류를 정정합니다. | `scenario/materializer.py:78` terminal 보존, `:110` 정적인 key, `:115` terminal key skip. `scenario/test_hypothesis_set.py:55`는 동일 episode 비부활 계약. 물리 저장소의 두 terminal-sibling 테스트 통과는 별도 lifecycle 근거이며, 이번 순수 함수 반례가 그 새 episode 사건에 연결됐다는 증거는 아닙니다. | source/실제 setup 사건과 physical declaration identity를 결속한 반례로 확정할 것. 원래 TTL/terminal 보존, 단순 poll/opinion ID 변경으로 TTL 연장 금지. 이 검수에서 실행 gate 전파는 확인하지 못했습니다. |

**현재 실패 테스트 — 전부 실제 실행, 예측 실패 아님.** 재현 파일은 `.tmp/data-causality-refute/test_refute.py`이며 기존 fixture를 import합니다. 표의 line은 마지막 실행본 assertion 위치입니다.

| ID | 실패 node (공통 파일 생략) | line / 실제 결과 |
|---|---|---|
| R1 | test_market_store_clock_regression_does_not_rewrite_past | 41 / 과거 cutoff에 MarketEvidenceState 반환 |
| R1 | test_hypothesis_store_clock_regression_does_not_rewrite_past | 60 / 과거 cutoff에 3 hypotheses 반환 |
| R2 | test_same_closed_source_repoll_does_not_add_a_market_revision | 24 / refs와 raw는 같고 digest만 다름 |
| R3 | test_expired_evidence_does_not_activate_new_hypotheses | 72 / 만료된 모든 item으로 active |
| R4 | test_conflicting_h4_ema_and_slope_is_not_confirmed_structure | 83 / H4 structural_direction=None인데 active |
| R5 | test_available_source_revision_changes_market_provenance | 92 / revision 변경에도 같은 digest |
| R5 | test_source_population_revision_changes_market_provenance | 100 / population 변경에도 같은 digest |
| R6 | test_new_setup_episode_after_terminal_can_be_active | 124 / 새 시점 active episode 없음 |

**기각·미확인 결과.**

| 등급 / 판정 | 의심과 실제 검증 결과 | 근거 / 한계 |
|---|---|---|
| S0 rejected (검사한 입력) | 미래 snapshot capture 및 미래 source receipt를 현재 결정에 투입: ValueError. source publication/measurement의 미래와 expiry exact 경계도 기존 테스트 통과. | 독립 `test_future_receipt_and_snapshot_are_rejected`; `observe/test_source_availability_models.py:33`, `:42`, `:58`. 모든 임의 생성 입력에 대한 전수 증명은 아님. |
| S0 rejected (clock 예외/재개) | 최초 tx commit 후 **실제 clock callback 예외**를 주면 두 timeline 모두 unsealed row를 조회하지 못함. T+2초 reopen 후 T에는 여전히 미노출, T+2초에만 노출. | 독립 `test_real_clock_exception_after_commit_is_invisible_and_recovers[market/hypothesis]` 2 passed 및 `test_hypothesis_seal_failure_remains_invisible_then_reopens` passed. market writer는 warning 후 True, hypothesis writer는 예외를 반환하지만 reader 인과성은 유지. R1의 역행 clock은 별개. |
| S2 rejected (중복/serializer) | 같은 evidence group/detection/opinion 반복으로 weight 변화 없음. JSON payload 왕복 및 opinion 입력 순서 역전으로 같은 결정 결과. 실제 모델 경로에서 unsupported attribute 예외 재현 안 됨. | `scenario/test_hypothesis_set.py:47`, `:95`; 독립 `test_payload_roundtrip_and_same_decision_are_identical` passed. 외부 임의 serializer 전체를 보증하지 않음. |
| S1 rejected (기존 execution 의미) | safety probe: 근거 3종×execution TTL 2종에서 scenario/input/geometry/semantic/intent/client_order identity 동일. 가설 만료가 원 candidate/READY intent를 변경하지 않음. 실제 declaration 철회는 근거 갱신 뒤에도 intent_semantic_stale 유지. | `scenario/materializer.py:533` 및 `:547`의 identity 확정 후 evidence enrichment, `infra/scenario_store.py:512` digest 계약, `entry/idempotency.py:110`. source digest 불변은 **기존 execution input_digest**에 대한 결론이며 R2/R5의 신규 market state digest와 다릅니다. |
| S0 rejected (kill) | safety lens의 claim→fill 중 kill, kill→clear 재현 모두 fill 0·예약 해제. epoch fencing 유지. | 검수 시점 `infra/effect_store.py:9442`; 아래 execution node 실행. 이후 DX04 effect_store 변경에는 이 결과를 재사용해 통과 판정하지 말 것. |
| S1 uncertain (운영 전파) | R1/R3/R4가 실제 주문·학습을 오염시켰다는 증거는 확보하지 못했습니다. | `app/scan.py:1198` state build/persist/registry, `:1392` hypothesis read/build/record; 해당 해석 경로에서 직접 TTL·kill·declaration을 바꾸는 소비자는 검사한 `entry/`, `execute/`, `scenario/`, `infra/`, `app/`의 rg/호출 대조에서 확인되지 않았습니다. 운영 실행을 하지 않았습니다. |

**실행 명령과 출력.** 저장소 root에서 실행했습니다. 안전 렌즈 집계는 기존 suite와 일부 중복되므로 합산한 고유 테스트 수로 표현하지 않습니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/observe/test_source_availability_models.py tests/auto_trade/observe/test_market_evidence.py tests/auto_trade/scenario/test_hypothesis_set.py tests/auto_trade/app/test_scan_observation_snapshot.py --basetemp .tmp/data-causality-review-baseline
# 59 passed in 2.20s; exit 0

.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider .tmp/data-causality-refute/test_refute.py --basetemp .tmp/data-causality-refute-fixtures-complete --tb=line
# 8 failed, 5 passed in 1.11s; exit 1
```

Safety 렌즈는 PowerShell here-string을 Python `-B -` stdin으로 실행했습니다. 실제 materializer 근거를 테스트 fixture의 thesis에 **메모리에서만** 넣은 뒤 아래 선택 목록으로 `pytest.main(["-q", "-p", "no:cacheprovider", "--basetemp", ".tmp/safety-refute-bmnwuhdd/pytest"] + selected)`를 실행했습니다. 원 stdin script는 파일로 보존하지 않았으므로 **메모리 fixture 주입까지 완전히 재현 가능한 명령 파일은 미보존**입니다. 본 reviewer의 13개 반례/대조군 파일은 위 경로에 보존했습니다.

```text
selected:
tests/auto_trade/scenario/test_hypothesis_set.py
tests/auto_trade/entry/test_models_idempotency.py
tests/auto_trade/infra/test_scenario_store.py::test_same_geometry_terminal_sibling_is_replaced_not_replayed
tests/auto_trade/infra/test_scenario_store.py::test_same_geometry_past_deadline_waiting_sibling_is_replaced_immediately
tests/auto_trade/app/test_entry_execution.py::
  test_ready_intent_flows_to_filled_protected_and_consumed
  test_kill_tripped_between_claim_and_fill_recovers_in_the_same_tick
  test_kill_tripped_then_cleared_between_claim_and_fill_recovers_on_epoch
  test_entry_declaration_withdrawal_fences_each_new_exposure_boundary
  test_entry_declaration_withdrawal_survives_claimed_restart
  test_informational_declaration_refresh_keeps_original_entry_permission
  test_execution_book_after_reservation_expiry_is_atomically_abandoned
  test_filled_but_unprotected_intent_survives_ttl_and_protects_on_late_resume

PROBE identity/serializer: 3 evidence variants x 2 execution TTL contracts PASS; scenario/input/geometry/semantic/intent/client_order identities stable
DURABLE_PROBE PASS: hypothesis expiry leaves execution/source rows unchanged; declaration withdrawal survives 3 evidence refreshes
EPISODE_COUNTEREXAMPLE: new observed_at/opinion_id/frame at +6min => with history 3 expired, without history 3 active; identical episode_key
............................. [100%]
PYTEST_EXIT 0
REVIEW_SOURCE_HASH_CHANGES []
```

Safety 첫 script는 identity 검증 후 테스트 fixture의 `StoredLeg.candidate` 오접근으로 exit 1이었습니다. `active_scenarios(...)[0].candidate`로 probe만 교정한 두 번째 실행에서 durable/episode/29 tests exit 0. 제품의 unsupported attr 결함으로 채택하지 않았습니다. 임시 DB는 `.tmp/safety-refute-bmnwuhdd/fixed.sqlite3`; 실패한 첫 fixture는 `.tmp/safety-refute-z2xf7pku`에 잔존할 수 있습니다.

**검수 스냅샷.** baseline 전후 및 최초 12-case 실행 종료 시 아래 11파일 SHA-256 동일을 확인했습니다. 마지막 13-case 실행은 R6 반례만 추가한 것이며 소스 수정은 없습니다. 리드의 후속 Campaign 정의 추가는 이 스냅샷과 별도로 취급합니다.

```text
observe/models.py                 f1e6d66b23302310e7a1c7cdbbbeb8914993e89e69059b4723fc2d4e874d8950
observe/market_view.py            8934b748df4db3b4359439994a3be7f8d57a47003d6698db074eeee486fd17f2
scenario/models.py               317c17ca0760e4f7378d1ff35bce9d4caa441e99d5249e6b847e16c60b20ca23
scenario/materializer.py         f735b19439f52a6f4484100481310918406e805bf785509771e706ea2a3f0493
infra/observation_snapshots.py    dd76916ac01a507431377b900a8ab0c89eddd0e1dde076f3abfef13eb47242e5
infra/scenario_store.py           272b710564a7427c949d478607acd37f751791f4b4237e7fc3e4c4956ab143db
app/scan.py                      12581e97818b8c113884c212ce6a37effe741541eaf9f673eafa3543f7d0caad
test_source_availability_models  1f8c5026c59af08d579ef822d8bfa62a529ab05be98586167c8c3a3f828106b1
test_market_evidence             926342737db0dcfc12adb2878504ed439b154c734c6a28accaf04283734a02dc
test_hypothesis_set              b2ed433f6b591773de307bf2fc7a12993fde1cb261ed451bbec54346126334cc
test_scan_observation_snapshot   0c1ebf93ff3c9c1550bbc21fc143839f3b17c0859ac6551bc0b428d2e565a06d
```

인계 경계: Desk의 **writer 생성 없이 latest/catalog/history 조회** 및 stale admission `value=None`을 유지한 **별도 recorded_value 노출**은 사용자 후속 요청으로 인수했으나 별도 저장소 소유 작업이며 이번 자기 코드 제외 검수 finding이 아닙니다. 이 독립 검수의 산출 영속 쓰기는 이 보고서만입니다.

**즉시 인수 상태 — 사용자 재확인 요청 반영:** 독립 리뷰 완료, 위 6원인/8실패 반례/5통과 대조군 확정, safety 하위 에이전트 종료. 후속 DX05는 정식 배타 위임을 인수해 plan06 DX05 전문·자체 S15 inventory·기존 allocation/ADD 생산·소비 경로까지 읽었으며 아직 제품 소스 변경 전입니다. `risk/models.py`·`joint_allocation.py`·`management.py` 및 지정 두 테스트를 계속 구현합니다. 현 `PositionRisk`에 부모 version이 없다는 연결 지점을 리드에 공유했으며, 범위 밖 `portfolio_reducer.py`의 version 공급은 통합 의존성입니다. Campaign 신규 정의와 이후 effect_store 변경은 위 리뷰 통과 범위가 아닙니다.
