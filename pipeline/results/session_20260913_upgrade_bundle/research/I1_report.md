# I1 — 관리 레인 틱 비용 절감 (구현 보고)

> 작업 트리 `C:/pt/wt_i1` (detached @ 2432a57d), 커밋 없음. 인터프리터 `.venv-win`.
> 라이브 store 는 전부 `?mode=ro` 읽기 전용. 봇 프로세스·재기동은 건드리지 않았다(py-spy 도 돌리지 않았다 — lead 실측값을 기준으로 삼았다).
> 수치는 전부 실측이다. 추정값은 없다.

## [원인]

브리프 §1 의 leaf 를 코드와 라이브 store(읽기 전용)로 하나씩 대조해 원인을 확정했다.

| leaf (lead py-spy) | 확인한 실제 원인 |
|---|---|
| `json raw_decode` 7.5 % + `iterencode` 5.8 % | `ExposureBookSnapshot` 의 `*_json` 페이로드를 **부모마다·심볼마다 다시 디코드**. 2-부모 고정물 1회 배분에 `json.loads` 37 회. `_publish_exposure_targets` 의 심볼별 digest 맵은 5 개 페이로드(가장 큰 `book_json` 포함)를 **심볼 수만큼** 다시 디코드. `ExposureTargetsStore.publish` 는 같은 CAS 안에서 `_book(connection)` 을 2 번 호출. |
| `marks_by_tick` 3.6 % | 공분산 패널(3일·전 심볼)을 게이트 호출마다 통째로 재질의. 컷오프(`after`/`until`)가 호출마다 ms 단위로 움직여 인자 키 캐시는 절대 히트하지 못한다. |
| `source_availability.readings_for` (HF11b 잔여) | `readings_for` 는 `infra/source_availability.py` 가 아니라 **`app/source_catalog.py:585`** 에 있다. identity 마다 `store.latest()` → `sqlite3.connect` + `Path.resolve` + `BEGIN` + `close` 한 세트. 라이브 2.5 GB DB 에서 심볼당 17 identity 기준 31~65 ms. |
| `manage/evaluations._replay_encode` 2.4 % | 중첩 dataclass **인스턴스마다** `dataclasses.fields()` 재구성 + identity f-string 재생성. 둘 다 클래스 상수다. |
| `risk/joint_allocation.__post_init__` 2.4 % | `ReturnObservation` 은 공분산 추정 1회당 약 28,000 개 생성되는데 `__post_init__` 이 **무조건** `object.__setattr__` 2회 + `_finite()` 왕복을 돌려 이미 정규화된 값을 다시 쓴다. |
| `exposure_targets._assert_runtime_visible` 3.3 % | 아래 [남은 위험] 1 — 원인은 확정했으나 I1 파일 범위 밖이라 손대지 않았다. |

## [수정 내용: 파일:함수]

1. `infra/exposure_targets.py:ExposureBookSnapshot.document` (신규) — 스냅샷의 불변 `*_json` 을 **1회만** 디코드해 메모. `demand_source_for` 는 부모별 `_decode_demand_source` 결과(내부에 encode+decode 왕복이 있다)까지 메모. `source_state_for` / `release_request_for` / `campaign_identity_for` 가 같은 문서를 공유. 메모는 dataclass 필드가 아니라서 eq/hash/asdict 불변.
2. `infra/exposure_targets.py:ExposureTargetsStore.publish` — 디코드된 문서 재사용, `_book(connection)` 2회 → **1회**(같은 IMMEDIATE 트랜잭션 안이라 두 값은 구성상 동일).
3. `app/opportunity_gate.py:_allocate_management_intents` / `_capture_exposure_basis` / `_publish_exposure_targets` — `json.loads(basis.*)` 7 개 지점을 `basis.document(...)` 로 교체. 심볼별 digest 루프는 5 개 페이로드를 루프 밖에서 **1회씩** 디코드.
4. `infra/observation_snapshots.py:_panel_revision`(신규) + `marks_by_tick` — **revision 키 재사용**(TTL 아님). revision = `(COUNT(*), MAX(seq), MIN(seq), 미봉인 행 수)`. 이 표가 바뀌는 경로는 INSERT(`seq` 는 AUTOINCREMENT 라 단조 증가·재사용 불가), DELETE(`prune`, count 감소·MIN(seq) 상승), SEAL(`_seal_visibility` 만이 `visible_at` 을 쓰고 NULL→값 단방향이라 미봉인 수 단조 감소) 셋뿐이므로 revision 동일 = **같은 행·같은 시계** 증명. 컷오프가 움직여도 재사용하려면 두 조건을 추가로 증명한다 — ① 표의 최신 시계 ≤ 이미 서빙한 `until` 이면 컷오프를 넓혀도 새 행이 들어올 수 없다 ② 서빙한 첫 행의 `tick_as_of` > 새 `after` 이면, 랭킹 파티션이 `(symbol, tick_as_of)` 이므로 `after` 상승은 통째 파티션(=서빙된 그 행)만 떨어뜨린다. 하나라도 어긋나면 재질의. 캐시는 최대 2 키(`_PANEL_CACHE_MAX_KEYS`), 락으로 보호.
5. `infra/source_availability.py:SourceAvailabilityStore.latest_many`(신규) — 한 시리즈 집합을 **연결 1개**로 읽는다. 선택 로직(`_latest`)·컷오프 불변.
6. `app/source_catalog.py:BinanceSourceCatalog.readings_for` — 위 배치 API 호출로 교체(4줄). PIT 로도 더 엄격해진다: 심볼의 21~23 readings 가 21개 스냅샷이 아니라 **하나의 `BEGIN`** 위에서 해결된다.
7. `manage/evaluations.py:_replay_dataclass_shape`(신규, `lru_cache`) + `_replay_encode` — `(identity, field names)` 를 **클래스당 1회** 계산. 출력 바이트 동일함을 A/B 로 확인.
8. `risk/joint_allocation.py:ReturnObservation.__post_init__` — 정규화가 **실제로 값을 바꿀 때만** 쓴다. 검증 자체는 그대로.

관리 판정 로직(`manage/service.py`·`payoff.py`·`stops.py`·`adds.py`·`priority.py`)·`execute/**`·config·`.env` 무변경. 새 백그라운드 루프 없음. 새 파일 = 이 보고서 1개.

## [전/후 수치 — 실측]

라이브 store 읽기 전용 A/B(`C:/Users/ddolm/orca/crypto/data/auto_trade_runtime/*.sqlite3`, `?mode=ro`), 7회 반복 중 min 과 전체 표본:

| 대상 | 전 | 후 | 비고 |
|---|---|---|---|
| `readings_for` 상당(BTCUSDT 17 identity, source_availability 2.5 GB) | min **31.33 ms** [47.3, 39.3, 31.3, 64.5, 40.7, 45.3, 42.1] | min **5.86 ms** [6.8, 8.3, 5.9, 6.3, 6.4, 5.9, 7.1] | **5.3x**, `identical readings: True`. 497 identity 전체로는 1,665 ms → 155 ms |
| `marks_by_tick`(28,000행 패널, 합성 store) | min **92.94 ms** [92.9, 101.0, 110.5, 93.0, 105.0, 108.0, 137.2] | min **5.59 ms** [5.9, 6.2, 6.7, 5.6, 6.0, 5.6, 5.7] | **16.6x**, `identical result: True` |
| ↳ revision 프로브 자체 | — | **2.31~3.41 ms**(라이브 27,976행) | 패널 재질의 63~97 ms 대비 |
| `_replay_encode`(ManageDecision × 4000) | min **85.60 ms** | min **67.59 ms** | −21 %, 출력 JSON 완전 동일 |
| `ReturnObservation` × 28,000 | min **28.52 ms** | min **19.88 ms** | −30 %, 검증 동치 확인 |
| 1회 관리 배분(2-부모 고정물)의 `json.loads` | **37 회** | **14 회** | −62 %. 심볼 수가 5 인 라이브에서는 심볼별 digest 루프 몫이 더 크다 |
| 1회 관리 배분의 `_book` 프로젝션 | **3 회** | **2 회** | 라이브 `_book` 1회 min 0.5 ms |
| `allocate_management_intents` 총시간(2-부모 고정물, tmp store) | 11.9~14.7 ms | 10.1~15.4 ms | **작은 store 에서는 차이가 노이즈에 묻힌다** — 이 경로의 이득은 위 라이브 leaf 수치로만 정직하게 말할 수 있다 |

캐시 정합 검증(합성 store, 전부 통과):

- `moving-cutoff parity: True` — `after`/`until` 을 0 / 1 / 50 / 5000 ms 씩 움직여도 캐시 결과 = 무캐시 결과
- `append invalidates: True` — record 1건 추가 → 28,001행, 새 행이 결과에 포함
- `prune invalidates: True` — 28,001 → 27,951
- 봉인 전이 — 미봉인 행은 감춰진 채 캐시되고, `_seal_visibility` 직후 읽기에서 즉시 드러난다(`200.0` 등장)

`ReturnObservation` 검증 동치(신·구 동시 실행): 빈 심볼 · naive datetime · NaN · inf · bool · None · str 전부 신·구 모두 `ValueError`, `int 1 → 1.0`, `' btc ' → 'BTC'`.

## [테스트 명령 + 요약 줄 원문]

```
cd C:/pt/wt_i1
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider \
  tests/auto_trade/infra/test_exposure_targets.py tests/auto_trade/infra/test_observation_snapshots.py \
  tests/auto_trade/infra/test_observation_snapshot_lock_retry.py tests/auto_trade/infra/test_source_availability.py \
  tests/auto_trade/infra/test_source_availability_equivalence.py tests/auto_trade/infra/test_source_availability_queries.py \
  tests/auto_trade/app/test_management_allocation_batch.py tests/auto_trade/app/test_opportunity_gate.py \
  tests/auto_trade/app/test_opportunity_gate_exposure.py tests/auto_trade/app/test_source_catalog.py \
  tests/auto_trade/app/test_source_catalog_bootstrap.py tests/auto_trade/app/test_source_catalog_open_interest_history.py \
  tests/auto_trade/manage/test_classifier_evaluations.py tests/auto_trade/risk/test_joint_allocation.py \
  --basetemp=C:/pt/i1t
```

요약 줄 원문: `456 passed in 36.21s`

replay digest 소비자 확인(추가 1회):

```
... -q -p no:cacheprovider tests/auto_trade/learn/test_semantic_replay.py \
    tests/auto_trade/manage/test_decision_context_snapshot.py --basetemp=C:/pt/i1t2
```

요약 줄 원문: `2 failed, 41 passed in 1.86s`

→ 두 실패는 **내 변경 이전부터 빨갛다**. 변경 7파일을 `git stash` 로 걷어내고 같은 파일을 돌린 결과 원문: `2 failed, 16 passed in 1.65s`
(`test_measured_absence_is_not_mislabeled_unavailable`, `test_semantic_replay_v3_reproduces_a_manual_only_suppression` — `manage.add` 의 `second_entry_not_permitted` vs `no_add_candidate` 사유 불일치로, 인코딩·digest 와 무관하다). `git stash pop` 후 작업 트리 복구를 `git status` 로 확인했다.

전체 회귀는 돌리지 않았다(브리프 = 변경 모듈 1회).

## [safety 출력]

```
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/app/opportunity_gate.py 00_auto_trade/src/auto_trade/app/source_catalog.py \
  00_auto_trade/src/auto_trade/infra/exposure_targets.py 00_auto_trade/src/auto_trade/infra/observation_snapshots.py \
  00_auto_trade/src/auto_trade/infra/source_availability.py 00_auto_trade/src/auto_trade/manage/evaluations.py \
  00_auto_trade/src/auto_trade/risk/joint_allocation.py

safety invariant check: PASS
```

## [남은 위험]

1. **`_assert_runtime_visible` 는 손대지 못했다(3.3 %).** 원인 확정: 7 ms 중 6.4~7.9 ms 가 `SELECT 1 FROM effect_transitions_v1 WHERE written_at>? OR visible_at>?` 한 줄이다. EXPLAIN 원문 `SCAN effect_transitions_v1` — OR 양변이 색인 선두가 아니라 14,623행 **행 스캔**. 측정한 대안은 전부 이득이 없었다: 단일 스캔 집계 6.4~10.0 ms, `MAX()` 2개 7.2~8.0 ms, OR 분리 시 `written_at` 은 0.31~0.78 ms(`COVERING INDEX idx_effect_transitions_cut`)로 떨어지지만 `visible_at` 이 여전히 6.3~7.8 ms 스캔이다. 근본 해법 = `infra/effect_store.py` 에 `effect_transitions_v1(visible_at)` 추가 색인 1줄(기존 `idx_observation_snapshots_symbol_tick_marks` 와 같은 additive 패턴). **I1 허용 파일 밖이라 손대지 않았다.**
2. **`_fresh_position` 재질의(범위 밖).** `app/manage_execution.py` 의 6개 지점이 매번 `read_open_protective_positions()` — 열린 보호 포지션 **전체 프로젝션**을 다시 읽는다. 캠페인 계획 루프(1836)와 디스패치 루프(2055)에서 계획/결정 건수만큼 반복된다. 라이브 조인만 min **10.0 ms**. revision 키 캐시를 붙이려면 `infra/effect_store.py` 에 durable revision 프로브가 필요해(허용 파일 밖) 착수하지 않았다. 루프 밖으로 1회 hoist 하는 방식은 "모든 계획을 한 책으로 검증"이라 의미가 바뀌므로 성능 작업에서 하지 않았다.
3. **브리프 파일 범위와 실제 코드 위치가 1군데 다르다.** 브리프는 `readings_for` 를 `infra/source_availability.py` 로 적었지만 실제 위치는 `app/source_catalog.py:585` 다. 저장소 쪽 배치 API(`latest_many`)는 허용 파일에 넣었고 호출부만 `app/source_catalog.py` 에서 4줄 바꿨다 — **명시 허용 목록 밖의 유일한 파일**이다. 되돌리려면 그 4줄만 원복하면 된다(`latest_many` 는 무해하게 남는다).
4. **`kinetics_samples` 는 일부러 캐시하지 않았다.** 라이브 실측 warm 0.1~0.4 ms/심볼(cold 2.5~27.3 ms)인데 revision 프로브가 2.3~3.4 ms 라 캐시를 붙이면 **더 느려진다**. py-spy 의 4.8 % 는 질의 자체가 아니라 cold/경합 몫으로 보인다(가설 — 봇 프로세스를 건드리지 않아 확인하지 못했다).
5. **공분산 재추정 본체는 범위 밖이다.** `app/bootstrap.py:_ObservationCovarianceSource._estimate` 는 스캔 틱마다 약 28,000 `ReturnObservation` + `synchronized_samples` + `estimate_covariance` ≈ **100 ms/추정**(측정: 39.7 / 16.3 / 34.5 ms)을 다시 돈다. 이번엔 그중 객체 생성만 −30 % 줄였다. 패널 읽기가 이미 revision 키로 재사용되므로, 같은 revision 이면 추정 자체를 건너뛰는 캐시가 다음 후보다(허용 파일 밖).
6. **라이브 전/후(`slow manage tick` 빈도·py-spy)는 없다.** 재기동이 lead 소관이라 오프라인 벤치와 라이브 store 읽기 전용 A/B 로만 냈다. 위 라이브 leaf 이득이 틱 총시간으로 얼마나 옮겨 붙는지는 재기동 후 확인해야 한다.
7. **캐시가 공유 문서를 돌려준다.** `ExposureBookSnapshot.document()` 가 돌려주는 dict/list 는 이제 호출자 간 공유다. 현재 소비자는 전부 읽기 전용이고(`_merge_desired_sources`·`_select_releases` 는 `_json` 왕복으로 깊은 복사부터 한다) docstring 에 "never mutate" 를 못박았지만, 앞으로 그 문서를 제자리 수정하는 코드가 들어오면 조용히 오염된다. `marks_by_tick` 은 매번 새 list 를 돌려주므로 해당 없음.
