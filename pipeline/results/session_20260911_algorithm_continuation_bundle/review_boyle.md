**Boyle cash 독립 검수 — 2026-09-11**

Cash 주입 4파일은 동결 상태임. 최초 검수에서 S2 두 건을 실제 임시 DB로 재현했고 작성자 Euler가 모두 채택·보완했음. Boyle이 실행한 cash 보완 검수와 주입 자체 검증은 합계 114 passed, 10.81s임. 이후 Euler는 최종 754 passed·8파일 동결을 통보했음. Heisenberg의 funding 6파일 동결·134 passed와 통합 fullengine 실행은 lead가 소유함.

후속 R1의 REST/replay book 재사용 보완도 동결 소스로 검수했음. 신규 accepted S0/S1/S2 반례나 추가 수정 요청은 없음. Boyle의 후속 직접 실행은 6파일 138 passed, 25.56s와 작성자의 임시 PARTIAL REDUCE probe 재실행 1 passed, 2.71s임. Euler의 별도 508개 회귀는 XML로 확인했으며 이 독립 실행 수에 합산하지 않음. R2의 현재 보수적 지표 정의 유지는 lead가 확정했음.

**역할·검수 범위**

- Cash 작성자: Euler. 독립 검수자: Boyle. 관점은 모든 포지션의 실행·보호 순서, 사건/가용/물리적 가시 시점, 재시작 및 CAS임.
- 읽기 전용 검수 소스: `infra/effect_store.py`, `infra/capture_receipts.py`, `app/manage_execution.py`, `learn/attribution.py`, `learn/exit_review.py` (`00_auto_trade/src/auto_trade/` 기준).
- Boyle 작성 범위: `app/bootstrap.py`, `app/ticks.py`의 요청된 주입과 기존 `tests/auto_trade/app/test_bootstrap_runtime.py`, `test_ticks_clock_seam.py`만 변경했음. Cash 구현·보완 파일은 수정하지 않았음.
- 운영 프로세스 시작·중단·재시작, 운영 DB 접근/쓰기, env 변경, 설치는 하지 않았음. 검증 DB는 OS TEMP 아래로 격리했음.

**C1 — 펀딩 원천 증거의 물리적 cutoff 누락: accepted S2, 보완 검증됨**

최초 `effect_store.read_cash_path`는 exact settlement의 `available_at`·`written_at`, mutable funding coverage의 `schedule_available_at`·`updated_at`만 검사했음. 이 값은 호출자의 tick 시작 시점으로 기록될 수 있어 실제 commit 이전의 cutoff에서도 나중에 저장된 증거를 반환했음. 반면 기존 `read_shadow_fills`는 economics revision의 물리적 `visible_at`을 검사했으므로 같은 cutoff에서 두 reader가 서로 다른 가시 상태를 반환했음.

재현은 기존 `_open_position`·`_full_reduce`·`_fill` 테스트 헬퍼와 실제 `SqliteEffectStore`를 사용했음. 펀딩이 미확정인 청산을 저장한 뒤, `reconcile_exact_funding_for_symbol(now=cut)` 호출 시 실제 `knowledge_clock`을 `cut + 10초`로 설정했음. 이후 새 read-only store로 `as_of=cut`을 조회한 결과는 다음과 같았음.

```text
REPRO 2: physical_commit=cut+10s; read_cash_path(cut) exposes settlement+complete_schedule;
read_shadow_fills(cut) correctly retains incomplete funding
```

반환된 settlement 수는 1, funding schedule의 complete는 1이었고, 같은 cutoff의 REDUCE fill은 `funding_complete=False`였음. 현재 terminal cash 검사가 미확정 펀딩을 거르므로 available 포획률의 조기 확정까지는 재현되지 않았음. 원천 증거와 그 digest의 과거 시점 일관성 결함으로 S2를 부여했으며 S0로 확대하지 않았음.

최초 근거 위치는 `infra/effect_store.py:6852`의 reader 조건과 `:10470`, `:10557`의 호출 시점 저장이었음. 최초 검수 소스 SHA256은 `506C1CF88724467795D5FAAC8CCA50D1F13BB16C38692C0A6375741B77E7DBFF`임. 행 번호는 이 최초 버전 기준임.

작성자는 nullable physical `visible_at`과 additive migration을 추가하고, 기존 postcommit sealer를 funding settlement·coverage로 확장했음. 두 coverage upsert에서 이전 seal을 NULL로 되돌리며 exact-accrual writer도 commit 후 봉인하도록 보완했음. Cash reader는 물리적 cutoff를 요구하고 seal이 없는 legacy 증거는 unavailable로 처리함. 이 보완 경로를 직접 읽었고 delayed/unsealed funding 검사를 포함한 후속 114개 표적 검증이 통과했음. 현재 reader 진입점은 `infra/effect_store.py:6855`이며 관련 회귀는 `tests/auto_trade/infra/test_cash_path_store.py`에 보존되어 있음.

**C2 — 새 revision이 생기면 이전 ledger 전달 실패를 회복하지 못함: accepted S2, 보완 검증됨**

최초 `exit_review._record_cash_supplement`는 source row를 commit·seal한 뒤 현재 revision만 ledger에 append했음. Revision A의 ledger append가 실패하고 다음 tick에서 증거가 바뀌어 B가 생성되면 이후 tick은 B만 재시도했음. A의 source payload는 보존되지만 공유 ledger index에서는 A가 계속 누락되어, 다음 tick에서 실패한 revision을 재전달한다는 계약이 성립하지 않았음.

재현은 실제 `SqliteExitReviewStore`·`SqliteEventLedger`와 기존 cash fixture를 사용했음. 첫 ledger append에 `OSError`를 주입한 뒤 source를 변경하고 review store를 재생성했음. 이후 review를 두 번 실행해도 결과는 다음과 같았음.

```text
REPRO 1: durable_supplements=2 ledger_events=1 failed_old_revision_not_retried=True
```

Source 2행 중 최초 revision의 ID가 ledger event 집합에 없음을 단언했음. 오류 주입은 source commit 이후에 도달했으며, 재시작 후 정상 ledger를 사용했음. 원본 payload 유실·수정이나 실행 상태 CAS 손상은 관찰하지 않았고, durable 전달 회복 결함으로 S2를 부여했음.

최초 근거 위치는 `learn/exit_review.py:1259` 및 `:1303`임. 최초 검수 소스 SHA256은 `1F6CEF4F3DC36DFDC68E61F8D059994AB7432F2D5F7689FE627834E41BAE07B5`임.

작성자는 source와 별도인 delivery acknowledgement table을 추가했음. `reconcile_cash_capture_ledger(position_id=None)`가 review batch 시작 시 현재 fill/source와 무관하게 미전달 revision을 순회하고, 새 source 저장 뒤에도 해당 포지션의 미전달 revision을 전달함. Ledger append 후 ack 전 장애는 동일 envelope의 idempotent append로 회복하며 pre-seal 장애는 회복 시점으로 봉인함. 해당 경로를 직접 읽었고 changed/absent source 및 append 전후 장애 회귀를 포함한 후속 표적 검증이 통과했음. 보완 진입점은 `learn/exit_review.py:1293`, 회귀는 `tests/auto_trade/learn/test_cash_capture.py::test_cash_supplement_index_retries_all_revisions_after_restart`임.

**반증 검증에서 유지된 계약**

- 실제 `ManageExecutionPipeline.run_once` outer loop에 포지션 3개와 중간 포지션의 예외를 주입했음. 실행 순서는 `manage p0 → manage p1(실패) → manage p2 → cash 1회`였으며, 다른 포지션 처리 이전으로 cash 관측이 이동하지 않았음. 이 검사는 outer loop를 실행하되 포지션별 처리는 stub으로 격리했음.
- 별도의 실제 manage HOLD → flatten → source store → exit review 테스트가 통과했음. 최초 버전의 관측은 `local_book_census`를 사용했으며 cache 부재 시 관측용 REST를 추가하지 않는 회귀도 통과했음. 후속 R1에서는 아래 공통 accessor로 보완했음.
- 실제 cash observation source commit 후 seal 직전에 예외를 주입했음. 새 read-only store는 미봉인 행을 반환하지 않았고, 재시작 후 동일 attempt를 기록하면 원래 영수증(`written=1`, `duplicate=0`)을 복원했음. 과거 cutoff에 가시성을 소급하지 않았으며 같은 ID의 변경된 book은 `ApprovalConflict`로 거절했음.
- 수량·수수료·펀딩의 cash 계산, ADD/부분 감축/short 대칭, terminal을 포함하는 표본 최대값, 부재 증거에서 ratio를 확정하지 않는 계약은 관련 표적 테스트로 확인했음.
- 검수한 범위에서 별도 accepted S0/S1은 발견하지 않았음. 이는 전 경로의 결함 부재 증명이 아님.

**주입 내용과 동결 증거**

`bootstrap.py`는 manage worker와 같은 `APP_MANAGE_INTERVAL_KEY`·`DEFAULT_MANAGE_INTERVAL_SECONDS`로 cash 표본 주기를 정하고 `exchange_clock.now`를 관측 시계로 전달함. Exit review에는 기존 `event_ledger`를 전달함. `ticks.py`의 review 호출은 기존 `now`를 그대로 유지하며 동일 `self._effect_store`를 cash reader로 전달함. 신규 tick/job/REST 경로를 추가하지 않았음.

기본 주기와 7초 override가 실제 worker 주기와 일치하는지, clock callback·ledger 객체가 같은지, tick이 exact effect store와 동일한 `now` 객체를 전달하는지 검사했음. 아래 4파일의 SHA256은 이 artifact 작성 직전에 다시 확인했으며 주입 동결 시점과 동일했음.

| 파일 | SHA256 |
| --- | --- |
| `00_auto_trade/src/auto_trade/app/bootstrap.py` | `EF2F33E451E7696370FAA8E6211D75B8E2DD75310B2C25A8ACD11F6C214E2F21` |
| `00_auto_trade/src/auto_trade/app/ticks.py` | `C1A18BD873097958A636593AAE6711B51D1F874B60B8A9939C2F85B84BEEDEFB` |
| `tests/auto_trade/app/test_bootstrap_runtime.py` | `F2AE0A49DAD931AC75BA13524AA5106BC3CD6A5CC0DE0204705E6C42C503D90C` |
| `tests/auto_trade/app/test_ticks_clock_seam.py` | `B1AA7F9A06743C6DD8F4E04A4CD2B6647B16A19BB96FECCF1B7D66CED1C4D897` |

**실행한 검증과 증거 수준**

Boyle은 아래 명령을 OS TEMP에 격리해 실행했음. 최초 주입 직후에는 108 passed in 9.28s, C1/C2 보완 반영 후에는 114 passed in 10.81s였으며 두 실행 모두 실패 0건임. 전체 엔진 회귀와 중복 실행하지 않도록 최종 funding 동결 이후 이 명령을 다시 실행하지 않았음.

```powershell
$taskTemp = Join-Path $env:TEMP ('cash-refute-followup-' + [guid]::NewGuid().ToString('N'))
python -B -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp $taskTemp tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_ticks_clock_seam.py tests/auto_trade/app/test_manage_cash_path.py tests/auto_trade/infra/test_cash_path_store.py tests/auto_trade/learn/test_cash_capture.py
```

최초 두 결함의 actual-store probe는 종료 코드 0으로 재현했음. 별도 commit/seal 재시작·CAS probe와 3포지션 보호 순서 probe도 종료 코드 0으로 통과했음. 첫 재현 시도는 assertion 이후 Windows 임시 DB handle 정리에서 `PermissionError`가 발생했으나, 자동 삭제를 제외한 격리 probe로 재실행해 종료 코드 0을 확인했음. 이 임시 정리 오류를 제품 테스트 실패나 제품 결함으로 분류하지 않았음.

Euler는 최초 focused red 결과 4 failed / 3 passed와 보완 후 focused 7 passed를 보고했음. Boyle의 직접 실행 결과와 구분해 작성자 보고로 기록함. Lead가 전달한 Heisenberg funding 134 passed, 소비자 174개 및 dashboard visibility 3개 통과, driver 표적·poll 동일성 결과도 이 artifact의 독립 실행 결과에는 합산하지 않았음.

Artifact 작성 중 Euler는 추가 3개 경계 검사도 통과했다고 보고했음. 실제 exact accrual의 `written=cut / seal=cut+10초`, 과거 funding 테이블 migration 시 NULL seal 유지, 현재 fills가 없는 pre-seal supplement 장애 회복 검사임. 이후 최종 funding/learn/account/wiring 회귀는 754 passed, 0 failed/error/skipped, 72.085s로 종료했다고 통보했음. 범위는 전체 learn과 cash path store, funding accrual, shadow account ledger, manage cash path, bootstrap runtime, ticks clock seam임. 원본 XML 위치는 `%TEMP%/crypto-cash-c1c2-frozen-20260911.xml`임.

Euler는 최종 실행 전후 소유 8파일 SHA가 동일함을 보고했음. 전달된 소스 SHA256은 effect store `BBA69578FFA409084A9A15F58389CF279EF785BED7522178C296967013AF36FF`, exit review `B4D5B0F8CB6DF8A5DE6A52569685C3C72EE1CB895E348F9F67742AE6A9B50CF5`임. 이 해시 전체가 Boyle의 앞선 114개 실행과 동일한 스냅샷이었다고 주장하지 않음.

Boyle은 위 최종 XML을 읽기 전용으로 열어 `tests=754`, `errors=0`, `failures=0`, `skipped=0`, `time=72.085`를 직접 확인했음. XML SHA256은 `cbf4d6e5b47db53f64af477a517e49930f6d23629459655a07994f33c95a1568`임. XML 확인은 테스트를 독립 재실행한 것과 구분함.

**Lead 후속 관찰 R1 — replay/REST book을 cash 관측에서 재사용하지 못함: accepted S2, 보완 검증됨**

다음 원인·재현은 R1 보완 전 버전 기준이며, 현재 동결 소스의 보완 판정은 이어지는 검증 절에 기록함.

`app/bootstrap.py:898`은 replay도 `StreamBackedPublicSource`로 조립하지만 stream cache는 비어 있음. 따라서 replay 객체에 census 메서드 자체가 없다는 설명은 정정함. Plain `BinancePublicRestSource`에는 census 메서드가 없고, replay의 stream-backed 객체에는 메서드가 있지만 정상 depth GET 이후에도 census는 `None`임.

`app/manage_execution.py:1582`는 census만 읽음. 기존 manage의 kill valuation(`:4086`), REDUCE(`:4894`), ADD 입력/체결(`:6736`, `:6888`)이 실제 depth를 읽어도 해당 book을 관측용으로 보존하지 않음. 실제 source 클래스와 fake transport만 생성한 순수 probe에서 정상 bid/ask 반환 직후 census가 여전히 `None`임을 확인했음. 운영 runtime·DB·네트워크는 사용하지 않았음.

```text
source parity probe: inherited REST depth is usable; stream census still None after depth read;
plain REST has no census method
```

Cash writer가 실행되어도 이 조건에서는 book이 unavailable로 기록됨. 숫자를 조작하거나 보호 실행을 막지는 않지만, 기존 실행 가능 book 증거가 있어도 replay/REST 경로에서 cash path를 생산하지 못하는 생산자 범위 제한임. 정상 depth가 존재하는 경로까지 cash 검증이 완성되었다고 주장할 수 없어 S2 후속으로 분류함.

후속 방향은 이미 읽은 book을 원래 receipt/event 시점·depth provenance와 함께 공통 관측 seam으로 전달하는 것임. 추가 REST를 요구하지 않음. 다만 체결 이전 book을 체결 이후 수량에 무조건 대입해서는 안 되며, 기존 economic-vintage 검사와 모든 포지션 보호 후 기록 순서를 유지해야 함. HOLD 등 기존 book 읽기 자체가 없는 구간은 이를 재사용하는 것만으로 채워지지 않음. Fullengine 실행 중 소스는 수정하지 않았음.

**R1 동결 소스 독립 재검수**

`observe/sources/binance_rest.py:1247`은 정상 파싱을 완료한 depth 반환값만 심볼별로 보존함. Lock 안에서 receipt가 역행하지 않을 때만 갱신하고, 각 실행 호출은 자기 응답을 그대로 반환함. `:1256`의 `observed_depth`는 원래 receipt·levels를 가진 불변 객체를 읽기만 함. 실행용 `depth()`의 기존 GET은 유지하며 관측 GET은 추가하지 않음.

`observe/sources/binance_streams.py:1407`은 이미 보존한 REST 응답과 동기화된 local census 중 receipt가 나중인 것을 선택하고, 같은 시각이면 local census를 선택함. Stream gap에서는 기존 REST 응답을 반환할 수 있지만 D6를 동기화 상태로 승격시키거나 cache에 REST 응답을 심지 않음. `MarketStreamCache.local_book_census`와 `StreamBackedPublicSource.local_book_census`의 AST가 HEAD와 동일하고 새 accessor가 `StreamBackedPublicSource`에만 속함을 직접 확인했음.

`app/manage_execution.py:1568`의 모든 포지션 처리 후 관측 순서와 `:1604`의 실제 관측 시계는 유지됨. `:1582`는 공통 accessor를 사용하고, 해당 메서드가 없는 legacy source에만 census fallback을 적용함. Accessor가 None을 반환하거나 실패할 때 다른 경로로 정상 증거를 만들지 않음. 저장은 실제 store의 최신 경제 상태를 읽으므로 오래된 book을 ADD 후 증가 수량이나 REDUCE 후 잔여 수량에 적용할 수 없음. 이 검수는 기존 경제 시점 비교 계약을 확인한 것으로, 동일 시각 내부 사건 순서나 호가 소비·시장 충격 모델까지 증명하지 않음.

REFUTE 가설은 다음과 같이 판정했음.

- **기각:** 관측 accessor가 GET을 추가하거나 receipt를 현재 시각으로 세탁함. 실제 REST/stream source × fake REST/HistoricalTransport 네 조합 HOLD 테스트에서 최초 GET 1회와 원래 receipt·digest·frame을 단언함. 심볼 분리, 느린 과거 응답의 후착, malformed response 이후 보존도 검사함.
- **기각:** REST fallback이 D6 gap을 정상 census로 바꾸거나 빈 cache에서 depth를 새로 요청함. 기존 census AST 비교와 gap/empty/accessor 직접 호출 테스트가 이를 배제함. Null receipt 가설은 실제 `TransportResponse`의 aware datetime 생성 계약에 맞지 않아 채택하지 않음.
- **기각:** 보존 book을 stale/future/pre-entry/thin 상태에서도 유효 표본으로 확정함. 원본 기록과 최종 지표 가용성을 구분해 확인했음. Old-slot/thin 관측은 raw row가 recorded여도 최종 ratio는 unavailable이며 정상 가용성 증거로 승격되지 않음.
- **기각:** 체결 후 바뀐 수량에 오래된 book을 대입함. 저장소의 ADD 테스트는 실제 `_run_add` 체결 후 증가 수량과 `book_cross_vintage`를 검사함. 별도 PARTIAL REDUCE probe는 실제 `run_once`에서 reduce+rearm을 수행하고 잔여 수량이 감소했음을 확인한 뒤, 원래 receipt가 있는 source로 교체해 recorder를 호출함. `book_cross_vintage`, 잔여 수량, 원래 receipt, 최초 transport GET 1회를 모두 단언함. 체결용 `_FutureDepth`와 관측용 source를 분리해 시점을 통제한 검사이며, 운영 네트워크에서 동일 객체를 사용한 경합 재현이라고 주장하지 않음.

Boyle이 실행한 명령은 다음과 같으며 **138 passed in 25.56s**, 실패 0건임. DB와 pytest 임시 파일은 OS TEMP에 격리했고 bytecode·pytest cache 기록을 끔.

```powershell
$taskTemp = Join-Path $env:TEMP ('r1-independent-' + [guid]::NewGuid().ToString('N'))
python -B -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp $taskTemp tests/auto_trade/observe/test_observed_depth.py tests/auto_trade/app/test_manage_cash_path.py tests/auto_trade/infra/test_cash_path_store.py tests/auto_trade/learn/test_cash_capture.py tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_ticks_clock_seam.py
```

작성자의 `%TEMP%/crypto-r1-reduce-refute-byh0qwb0/test_retained_reduce.py`도 내용을 읽고 별도 TEMP에서 재실행해 **1 passed in 2.71s**였음. 최초 절대경로 pytest 호출은 저장소 conftest 경로 밖에서 `auto_trade`를 import하지 못해 collection error 1건이었음. Python 프로세스의 `sys.path`에 저장소 루트와 `00_auto_trade/src`를 지정한 뒤 같은 pytest 옵션으로 통과했으며 env·소스·테스트를 변경하지 않았음. 이 해소된 harness 경로 오류는 제품 결함으로 분류하지 않음.

Euler의 최종 `%TEMP%/crypto-r1-frozen-20260911.xml`을 직접 읽어 `tests=508`, `errors=0`, `failures=0`, `skipped=0`, `time=150.754`를 확인했음. XML SHA256은 `ec118289028acc784dddff8fd360dc62cfb61d0e65924ab9c8e6378e210283c6`임. 작성자의 별도 PARTIAL REDUCE XML은 1 passed, 3.071s였음. 이 작성자 회귀는 Boyle의 독립 재실행과 구분함.

아래 6파일은 Boyle의 검증 후 직접 계산한 해시가 작성자 동결 해시와 모두 일치했음. R1 검수에서 소스·테스트는 편집하지 않았음. R1 관점의 추가 수정 대기는 없으며, 전체 엔진 회귀와 통합 완료 판정은 lead 소유임.

| 파일 | SHA256 |
| --- | --- |
| `00_auto_trade/src/auto_trade/observe/sources/binance_rest.py` | `6EA42CA73196CCAA799AE6C0B5530E315E8C3FCE966E09990EA7F0CA3D2F7B85` |
| `00_auto_trade/src/auto_trade/observe/sources/binance_streams.py` | `B97652240CCFC1FCDF783EF0AAE39506589E1B8B60FE255DC50F627DA3FF8CC4` |
| `00_auto_trade/src/auto_trade/app/manage_execution.py` | `DC51BB20CE67A7D0FC3F2C2FCA04F4277A019375208F62B623C428D926AEEE99` |
| `00_auto_trade/src/auto_trade/learn/attribution.py` | `2AC9A67478845E06DB36FDF5E6C99B029BF1E29B2B8FBF7EE0556FC88060E460` |
| `tests/auto_trade/observe/test_observed_depth.py` | `907BE804EF0BACF8DA542DBF383C7DE77765181591DFC2B347D53F8D7B9008B8` |
| `tests/auto_trade/app/test_manage_cash_path.py` | `7365862126D48FD13BC5FC1522ABCCE6139AF83F116D15D957BB959538C29450` |

보완은 이미 읽은 depth의 재사용 계약임. 기존 depth 읽기가 없는 HOLD 구간, process 재시작으로 사라진 메모리 book, 이후 slot까지의 새 표본 부재를 채우는 collector나 durable archive는 추가하지 않았음. 따라서 replay/REST가 언제나 available cash ratio를 만든다는 뜻은 아님. 원래 응답 receipt의 보존을 확인했지만 transport의 captured/modelled provenance 전부를 cash schema에 새로 보존했다는 주장도 하지 않음.

**Lead 후속 관찰 R2 — 정상 표본이 같은 slot의 실패를 지우지 않음: 현재 보수적 지표 정의 유지 확정**

`learn/attribution.py:274`는 모든 UTC slot의 book을 요구하지만 `:290`, `:367`은 전체 관측 중 하나의 실패도 유지함. 따라서 실제 available 계약은 slot 충족과 모든 저장된 시도의 유효성 두 조건의 결합임. 정상 표본이 2개로 기대 slot 2개를 모두 채워도 첫 slot의 추가 실패 관측이 있으면 ratio는 unavailable임. 동일 입력을 정방향·역방향 순서로 넣은 순수 probe에서 다음을 확인했음.

```text
missing_then_good valid_samples=2 expected_slots=2 peak=50 ratio=None reason=book_unavailable
good_then_missing valid_samples=2 expected_slots=2 peak=50 ratio=None reason=book_unavailable
```

실패 시점의 cash 값을 나중 표본으로 증명할 수 없으므로 모든 시도의 정합성을 요구하는 구현은 보수적이며 산술 오류로 분류하지 않음. 기존 모든 저장 book을 peak에 포함하는 테스트와도 양립함. 다만 단순히 slot당 정상 표본 하나만 요구한다는 설명보다 강한 조건이므로 두 의미를 동일시하면 안 됨.

작성자는 실패 증거를 숨기지 않기 위한 보수적 구현이었다고 설명했으며, one-valid-sample-per-slot과 별도로 대표님이 승인한 all-attempt 정책은 확립되지 않았다고 확인했음. 따라서 이를 필수 매매·안전 정책이라고 서술하지 않음. 현재 frozen v2 동작과 지표 계약의 명세 차이로 남기며, availability 기준을 변경하려면 raw 실패 관측·영수증을 보존한 상태에서 지표 정의와 해당 회귀를 명시해야 함. 실패 기록 삭제나 같은 slot의 정상 표본으로 조용히 덮어쓰는 변경은 하지 않았음.

후속 lead는 R2의 현재 보수적 가용성 정의를 유지하고 문서에서 명확히 하기로 확정했음. Euler는 `learn/attribution.py:228`의 docstring에 slot 충족과 모든 저장 시도의 정합성을 함께 요구하는 지표 정의이며 매매 gate가 아님을 명시했음. Availability 로직 변경이나 별도 승인 요청은 없었음. R1 보완 검수는 위 동결 검증 절에 기록했음.

**Captured funding 지정 범위 추가 검수 — 신규 accepted 결함 없음**

R1 작성자 동결 대기 중 lead가 지정한 `replay/loader.py::_load_captured_funding`, `_merge_funding_rows`, `LoadedDataset.captured_funding_covers_missing`을 읽기 전용 검수했음. 원본 GET의 URL·status·receipt·decoded UTF-8 body hash·저장 facts 교차 검증, 별도 `eventtime_assumed` 표시, archive 중복 정산의 경제 값·정산 집합 충돌 거절, 첫/마지막 반환 정산 밖으로 coverage를 확장하지 않는 계약을 확인했음.

`tests/auto_trade/replay/test_loader.py`, `test_dataset.py`, `test_transport.py`에 `python -B -m pytest -o addopts= -q --tb=short -p no:cacheprovider --basetemp <OS TEMP> ... -k funding`을 실행해 33 passed, 101 deselected, 1.69s를 확인했음. 검수 전후 loader·dataset·transport·test_loader 4파일 SHA가 동일했음. loader SHA는 `ABB9615473F0BEC76D37E11D69D18DD9E688FA22C84BAF22DD9EE40BFB86C1C0`임.

통합 범위 제약 하나는 별도로 확인했음. Helper는 `start/end`를 받지만 `replay/driver.py:792`, `:1387`의 현재 호출은 이를 전달하지 않아 manifest 전체 기간을 요구함. 임시 dataset에서 명시한 실행 구간 coverage는 True인데 더 긴 manifest 꼬리는 미증명인 경우 driver guard가 거절함을 실제 확인했음. 이는 미증명 coverage를 허용하는 결함이 아니라 선택 구간 밖 누락 때문에 실행을 거절하는 현재 범위 제약이며, driver는 lead 소유이므로 수정하지 않았음. 원본 receipt 전에 historical fact를 노출하는 replay 가정은 이름·manifest와 함께 보존되며 실제 과거 GET 수신 증거로 주장하지 않음.

**남는 검증 범위**

표본 cash peak는 저장된 실행 가능 book 표본과 terminal cash의 최대값이며 연속 시장 전체의 극값이 아님. 운영 지연·저장 비용은 측정하지 않았음. 기존 funding projection의 역사 전체를 영속 revision으로 복원하는 계약까지 검증했다고 주장하지 않음. 최종 Heisenberg funding 소스와 소비자·driver 변경까지 결합한 전체 엔진 회귀의 결과는 lead가 별도 보존할 예정임.

사용한 작업 지침은 `executing-plans`, `safe-probe`, `root-cause-trace` 및 artifact 정리의 `write`임. 맥락 독립 문서 검수자 Ampere의 진단에 따라 통합 실행 판단을 lead 소유로 명시하고, cash 독립 검수와 본인이 작성한 주입의 자체 검증을 구분했음. 이 파일은 lead의 명시 요청으로 생성했으며 PHASE·PLAN·체크리스트는 편집하지 않았음.
