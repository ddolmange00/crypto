# Entry 독립 검수

**Euler · 2026-09-11 · read-only REFUTE**

검수한 Boyle Entry/Scenario 변경에서 새 accepted 결함은 발견하지 못했음. 아래 네 가지 위험 가설은 코드와 임시 DB 테스트로 반증했음. 새로운 실패 반례는 없으며, 그 사실을 전 경로의 안전 증명으로 확대하지 않음.

Entry/Scenario·L2·관련 passive 복구 검증 332개와 실제 entry 무효화·재시작·claim/fill CAS 5개를 직접 실행했음. 별도 bootstrap/ticks·nq·measurement codec 293개를 합하면 630개이며 모두 실패·오류·skip 0임. 이 630개를 순수 Entry 테스트 수나 전체 엔진 통과 수로 표기하지 않음.

## 범위와 동결

- 구현자 Boyle과 별도 맥락에서 Euler가 검수했음. 모델 계열의 독립성을 주장하지 않음.
- 주 검수: `00_auto_trade/src/auto_trade/entry/{invalidation,models,watcher}.py`, `infra/scenario_store.py`, `app/watch.py`, `weapons/L2_naked_poc_magnet_scalp/evaluators.py`.
- 연결 추적: `app/bootstrap.py`, `app/ticks.py`, `observe/sources/binance_rest.py::klines_range`, `app/entry_execution.py`, `entry/lifecycle.py`.
- 검수 중 소스·테스트를 수정하지 않았음. 이번 후속 지시로 이 보고서만 신규 저장했음. 운영 DB·프로세스·env·설치에는 접근하지 않았으며 pytest 데이터는 OS TEMP에 격리했음.
- 주 검수 6파일의 SHA256은 검증 전후 및 이 보고서 작성 직전 모두 동일했음. 따라서 같은 검증을 다시 실행하지 않았음.
- 630개 검증은 cash C1/C2 보완 전의 통합 소스에서 실행했음. 이후 effect_store/exit_review가 보완되었으므로 현재 전체 소스의 검증은 별도임. 작성자 소유 cash 최종 754개 검증과 lead의 실행 중 fullengine을 이 독립검수 결과에 섞지 않음.

## 위험 가설별 판정

**E1 · S0 의심 · rejected: 생성 전/미래 봉을 포함하거나, 복구 뒤 이전 breach를 놓치고 커서를 진행한다는 가설**

`entry/invalidation.py:123`의 birth·watermark grid를 기준으로 시작하며, `:139`에서 watermark/availability를 넘는 봉을 거부함. `:140`은 birth 이하 및 이미 증명된 close를 제외함. `:154`에서 첫 구멍을 기록하고 `:168`에서는 구멍이 없을 때만 연속 커서를 진행함. 보이는 terminal occurrence는 앞쪽 coverage가 빠졌어도 인정하되 최초 발생 시각이라고 주장하지 않음.

실제 테스트는 LONG/SHORT × evicted/interior/empty history × WAITING/WORKING/PARTIALLY_FILLED 조합에서 놓친 breach를 복구하고 INVALIDATED를 저장했음. 2봉 단위 복구 후 store를 재생성해 다음 미증명 구간부터 이어갔으며, 입력이 일부 구간을 생략하면 마지막 연속 지점에 머물렀음. predicate digest 변경 시 기존 proof를 재사용하지 않고 birth부터 재검사했음.

근거 테스트: `tests/auto_trade/app/test_watch.py:633`, `:657`, `:683`, `:700`; `tests/auto_trade/entry/test_watcher.py:1060`, `:1088`.

**E2 · S0 의심 · rejected: klines_range I/O 이전 시계나 복구 봉이 섞인 trigger frame으로 새 intent를 발행한다는 가설**

`app/watch.py:72`는 부족한 한 구간을 SQLite 밖에서 요청함. `:94`의 source 호출 뒤 `:98`에서 시계를 읽고, 범위 밖 응답은 거부함. `:252`는 모든 후보의 blocking 복구를 트리거 평가보다 먼저 끝내며 `:258`의 시계 검증과 최종 갱신이 wall/monotonic 역행·실패를 처리함. 복구 봉은 invalidation 전용이고 trigger에는 기존 snapshot 객체를 그대로 전달함.

연결은 `bootstrap.py::_RestProtectiveBackfill.closed_candles` → `BinancePublicRestSource.klines_range`임. `klines_range`는 범위 내 닫힌 봉만 반환하며 누락 판정은 호출자가 소유함. `ticks.py`는 동일 exchange clock의 `now_with_monotonic`을 주입함.

1초/10초 지연 테스트에서 짧은 지연은 갱신된 시각으로 intent를 만들고, 10초 지연은 mark_stale로 발행을 막았음. 다른 심볼의 늦은 응답과 malformed 응답도 앞서 준비된 후보의 mark를 옛 시계로 통과시키지 않았음. 최종 시계 실패 시 새 trigger를 막되 이미 알려진 terminal 사실은 유지했음.

근거 테스트: `tests/auto_trade/app/test_watch.py:717`, `:750`, `:817`, `:876`; `tests/auto_trade/app/test_ticks_clock_seam.py:82`.

**E3 · S1 의심 · rejected: NOOP 커서가 생명주기 revision을 바꾸거나 terminal/intent와 부분 저장된다는 가설**

`infra/scenario_store.py:637`의 비교는 revision과 decoded cursor를 함께 검사함. `:1585`의 NOOP/DEFER 커서 기록과 `:1619`의 event 기록 모두 BEGIN IMMEDIATE 아래에서 비교·저장함. event 경로 `:1676`은 커서·runtime·intent·증거 저장을 같은 트랜잭션에 묶음. 동일 contract/timeframe의 평가 시각과 validation cursor.available_at은 후퇴할 수 없음. 이는 시스템 전체 availability의 단조성을 주장하는 것이 아님. corrupt/NULL 커서는 unknown으로 읽고 이력을 다시 증명함.

테스트는 오래된 revision/커서의 CAS 거절, runtime·outbox 불변, JSON 표현 차이를 넘어선 값 비교, intent/증거 archive 쓰기 실패 시 rollback을 확인했음. actual entry claim 직전 및 fill 트랜잭션 직전의 terminal CAS, CLAIMED 상태에서 재시작 후 durable invalidation도 fill 0으로 처리했음.

근거 테스트: `tests/auto_trade/infra/test_scenario_store.py:2128`, `:2186`, `:2218`; `tests/auto_trade/app/test_entry_execution.py:1787`, `:1806`, `:1838`.

**E4 · S1 의심 · rejected: semantic revision/rescan이 READY·진행·부분체결을 덮어쓰거나 재시작 후 중복 실행한다는 가설**

`infra/scenario_store.py:511`의 semantic digest는 선언된 조건·disqualifier 집합과 blueprint·실패/배분 정책을 비교함. `:1238`은 같은 ID의 semantic 충돌을 명시적으로 거부함. `:1289`는 READY intent가 참조하는 sibling을 보존하고, `:1393`의 NOOP는 pristine sibling의 geometry와 semantics가 모두 같을 때만 성립함. 진행/부분체결 상태는 별도 보호함.

재시작 테스트는 semantic 변경 시 pristine 교체와 progressed/partial/READY 보존을 각각 확인했음. 단순 프레임 증거·문구·clock refresh는 원래 대기창을 유지했음. 터미널 뒤 READY payload 보존도 확인했음. watcher의 triggerable 상태 제한은 유지되어 WORKING/PARTIALLY_FILLED에서 새 intent를 발행하지 않음.

제한: semantic_digest는 typed dedup key이며 pending/partial intent·approval 전체에 관통하는 semantic revision token은 아님. 해당 개정 토큰의 후속 계약은 현 검수 범위에서 구현되지 않았음(`infra/scenario_store.py:511`, `entry/invalidation.py:81`).

근거 테스트: `tests/auto_trade/infra/test_scenario_store.py:1350`, `:1396`, `:1434`, `:1448`; `tests/auto_trade/app/test_watch.py:791`.

## 별도 nq·주입 확인

nq=0을 전체 q로 대체하거나, 기존 v1 pending measurement를 v2 계산으로 바꾼다는 S1 의심은 rejected임. `execute/queue_model.py:284`는 `queue_quantity`를 사용하며, `execute/passive_measurement.py:392`는 v1에서 명시적으로 기존 q 계산을 유지함. `infra/passive_measurement_store.py:76`, `:109`는 기본 optional 필드를 생략하고 구 스키마를 읽음. parser의 제공된 malformed nq 거부와 archive reception_basis 보존을 관련 회귀에서 확인했음.

bootstrap/ticks의 cash 주기·clock·ledger·reader 주입도 최종 diff에서 읽었음. 이 주입의 작성자는 Boyle임. Euler가 작성한 effect_store proof codec은 자기 작성분이므로 이 보고서의 독립 판정에서 제외함. cache/REST book 재사용 및 slot 실패 정책 분류는 후속 lead 지시에 따라 Boyle 소관으로 남김.

## 실행 증거

아래 명령은 프로젝트 루트에서 실행했으며 각 JUnit XML의 tests/failures/errors/skipped/time 속성을 직접 확인했음. 모두 `python -B -m pytest -q -p no:cacheprovider`를 사용했음.

| 묶음 | 결과 | 초 | OS TEMP JUnit XML |
| --- | --- | ---: | --- |
| Entry/Scenario/L2/passive 복구 | 332 passed | 10.391 | `crypto-quant-entry-refute-20260911.xml` |
| bootstrap/ticks/nq/codec | 293 passed | 16.857 | `crypto-quant-nq-wiring-refute-20260911.xml` |
| durable 무효화·재시작 | 3 passed | 1.229 | `crypto-quant-entry-cancel-refute-20260911.xml` |
| claim/fill terminal CAS | 2 passed | 1.222 | `crypto-quant-entry-cas-refute-20260911.xml` |

```powershell
python -B -m pytest -q -p no:cacheprovider --basetemp "$env:TEMP/crypto-quant-entry-refute-20260911" --junitxml="$env:TEMP/crypto-quant-entry-refute-20260911.xml" tests/auto_trade/entry/test_watcher.py tests/auto_trade/infra/test_scenario_store.py tests/auto_trade/app/test_watch.py tests/auto_trade/weapons/test_l2_naked_poc_evaluators.py tests/auto_trade/app/test_passive_conflict_resolution.py

python -B -m pytest -q -p no:cacheprovider --basetemp "$env:TEMP/crypto-quant-nq-wiring-refute-20260911" --junitxml="$env:TEMP/crypto-quant-nq-wiring-refute-20260911.xml" tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_ticks_clock_seam.py tests/auto_trade/execute/test_passive_fill.py tests/auto_trade/execute/test_passive_measurement.py tests/auto_trade/infra/test_passive_measurement_store.py tests/auto_trade/observe/test_binance_rest.py

python -B -m pytest -q -p no:cacheprovider --basetemp "$env:TEMP/crypto-quant-entry-cancel-refute-20260911" --junitxml="$env:TEMP/crypto-quant-entry-cancel-refute-20260911.xml" tests/auto_trade/app/test_entry_execution.py -k 'intrabar_boundary or durable_watcher or claimed_entry_and_durable'

python -B -m pytest -q -p no:cacheprovider --basetemp "$env:TEMP/crypto-quant-entry-cas-refute-20260911" --junitxml="$env:TEMP/crypto-quant-entry-cas-refute-20260911.xml" tests/auto_trade/app/test_entry_execution.py -k terminal_cas_after
```

주 검수 6파일의 SHA256은 아래와 같음. 파일 경로는 `00_auto_trade/src/auto_trade/` 기준임.

| 파일 | SHA256 |
| --- | --- |
| `entry/invalidation.py` | `15A6D9CF8543E64CB6535BF45C670DEC5E308199BBA196B7FB42E29060C91FBC` |
| `entry/models.py` | `1D8DDEF1896BB5CBDE5432F19398DE813612D78DD6BC5E6BEFE0C052AA01DDE7` |
| `entry/watcher.py` | `24FFA57A261A6EDB6D3D8E8C04286FCD29FC941833A052A37D143F866796042D` |
| `infra/scenario_store.py` | `316B8EE0B39832243C573A3E0E0A33434B69AD668092D999948E74B3AEFC7388` |
| `app/watch.py` | `61010DF5751EF622CA0A65AF497014D44620E35CF535E572F1FECE39DCB78E96` |
| `weapons/L2_naked_poc_magnet_scalp/evaluators.py` | `78256BB3EBCBF2B7499DADC2EB4CECA34356B3B2B8DC6CC4BFAE40729BE0B70C` |

## 남은 검증 한계와 처분

- accepted 신규 결함 0건, 위 네 가지 Entry 위험 가설 rejected, 미결 재현 결함 없음. 아래 제한은 S0/S1 결함이 확인됐다는 뜻이 아님.
- L2 POC touch는 닫힌 봉의 범위로 판단함. birth가 봉 중간이면 그 봉 안의 touch가 birth 전/후 어느 쪽인지 분리하지 못함. strict close-after-birth 계약을 intrabar 사건 순서 증명으로 표현하지 않음.
- generic unwrapped callback은 현재 snapshot 계약을 유지함. 임의 predicate에 durable closed-history completeness를 부여하지 않음. 현재 production registry는 boundary primitive 또는 명시적으로 candle-local opt-in한 L2로 연결됨을 검색 확인했음.
- 복구로 알게 된 봉은 현재 receipt 시각의 증거임. 과거 의사결정 시점에 이미 알았다고 재구성하지 않음. durable cursor는 연속 판정 진행 증거이며 모든 원시 backfill 응답 바이트의 보존 원장을 대신하지 않음.
- 실제 REST 응답 → watch gap 복구 → 부분체결 취소까지 묶은 종단 간 동시성 테스트는 이번에 추가 실행하지 않았음. watcher terminal·저장 CAS·실행 거절·부분체결 보호는 각 경계 테스트로 확인했음.
- 운영 지연·대규모 history 복구 부하·실행 중 DB 상태는 미측정임. 이 보고서는 lead의 현재 fullengine 결과를 대체하지 않음.
- 추가 소스 수정 제안은 없음. 새 반례가 나오면 frozen source를 직접 수정하지 않고 lead에게 먼저 통보하는 처분임.

사용 절차: 기존 root-cause-trace의 생산자→소비자/실재현 원칙, 이번 보고서에는 write 스킬의 근거 우선·판정/제한 분리 기준을 적용했음.
