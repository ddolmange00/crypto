# I4 — flat 관리 틱 `_record_campaign_flat` 비용 제거

작업 트리 `C:/pt/wt_i1` @ `2a2a0ee4`. 커밋 없음.

## [원인: 쿼리·행수·ms 실측]

라이브 store(`data/auto_trade_runtime/runtime.sqlite3`, 1.18 GB)를 `?mode=ro` 로 한 번 열어
필요한 21개 테이블만 임시 스냅샷(`snap_runtime.sqlite3`)으로 복사한 뒤 오프라인 재생했다.
라이브 store 에는 쓰지 않았다.

행수(실측): `trade_campaigns_v1` 6 · `inventory_layers_v1` 7 · `layer_fill_attributions_v1` 19 ·
`campaign_lifecycle_observations_v1` 7(전부 sealed) · `shadow_account_positions` 0 ·
`shadow_account_fills` 367 · `effect_transitions_v1` 14,768 · `execution_order_facts`/`effect_outbox`/
`execution_projections` 각 2,109.

즉 **행 수는 병목이 아니다.** 병목은 "이미 봉인된 역사를 매 틱 다시 관측한다"는 구조다.

1. `flat_candidates` 의 후보 조건은 "청산 체결이 있고 열린 부모가 없음"이다. **이미 관측·봉인된
   캠페인을 제외하는 조건이 없어** 물리적으로 닫힌 root 는 영원히 후보로 남는다(docstring 도
   "completed pages may be scanned again" 이라고 적고 있다).
2. keyset 커서는 페이지가 가득 찰 때만 `next_after` 를 준다(`limit=64`). 후보 6개 < 64 이므로
   **`next_after` 는 항상 None → `self._campaign_flat_cursor` 가 매 틱 처음으로 되감긴다.**
3. 그 결과 매 45 s 틱마다 6개 root 전부에 대해 `recover_flat`(쓰기) → `capture_flat`(읽기,
   `_flat_source` 전량 재구성) → `commit_flat`(쓰기) 가 재실행된다.

오프라인 계측(스냅샷, 워밍 후 8틱 중앙값):

| 항목 | 측정값 |
|---|---|
| 틱당 SQLite 커넥션 open | **19** |
| 틱당 `BEGIN IMMEDIATE` 쓰기 트랜잭션 | **12** (recover 6 + commit 6, 실제 기록은 0건) |
| 틱당 distinct SQL | 30 |
| 가장 비싼 쿼리 | `SELECT 1 FROM effect_transitions_v1 WHERE written_at>? OR visible_at>? LIMIT 1` — **53.3 ms/틱** (틱당 7회 호출 × 14,768행 풀스캔; `OR` 2컬럼이라 인덱스 불가) |
| 2위 | `_flat_source` 의 orders LEFT JOIN 4테이블 — 18.6 ms/틱 |
| 3위 | `BEGIN IMMEDIATE` 자체 — 9.6 ms/틱 |

라이브에서 관측된 `add_latch_prune=2.25s/cpu0.20` 은 이 구조(커넥션 19 + 쓰기 펜스 12)가
**봇이 계속 쓰고 있는 1.18 GB WAL DB** 에 걸린 결과다. cpu 0.20 s / wall 2.25 s 비율이
락·IO 대기 지배임을 그대로 보여준다. `_prune_add_frame_latch`(dict 정리)는 무관하며,
phase 라벨이 `_record_campaign_flat` 까지 포함하고 있을 뿐이다.

## [수정 파일:함수]

근본 원인이 "입력이 안 바뀌었는데 재조회·재기록"이므로 (a) revision 키를 택했다. TTL 없음.

1. `00_auto_trade/src/auto_trade/storage/trade_campaign_ledger.py`
   - 신규 `CampaignManagementJournal.flat_observation_key(*, as_of) -> str | None`
     읽기 전용 커넥션 1개 · BEGIN 1회로, 후보 스캔과 `_flat_source` 가 읽는 **모든** 관계의
     집계를 모아 digest 한다. append-only 원장은 (행수, sealed 수, MAX(written_at/visible_at/
     available_at)), 제자리 변경되는 current 투영은 실제로 읽는 상태 컬럼(effect state,
     execution status/체결/last_source_sequence, passive working/version, 재고 수량)을 집계.
   - `None` 반환 = **미정착**(unsealed 행이 있거나 cutoff 이후로 찍힌 행이 있음). 이 경우
     캐시 금지 → 패스는 반드시 실행된다. 상수 `_FLAT_KEY_SEALED_RELATIONS` /
     `_FLAT_KEY_CURRENT_SQL` / `_FLAT_KEY_RELATIONS` 추가.
2. `00_auto_trade/src/auto_trade/app/manage_execution.py`
   - `ManageExecutionPipeline.__init__`: `self._campaign_flat_key = None` 추가.
   - `_record_campaign_flat`: 패스 앞에서 키를 읽어 직전 래치와 같으면 **즉시 return**.
     래치는 ① 이번 패스가 오류 0건이고 ② 페이지를 끝까지 비웠을 때(`next_after is None`)
     ③ 쓰기 **이후** 다시 읽은 키가 정착일 때만 걸린다. 오류·미배수 페이지·미정착 →
     `None` 으로 해제하여 다음 틱이 다시 돈다.

**불변으로 유지한 것**: flat 관측의 의미·순서·PIT·중복 방지 계약. `flat_candidates` /
`capture_flat` / `commit_flat` / `recover_flat` / `_flat_source` 의 SQL·판정은 한 줄도
바꾸지 않았다. 원장 행 삭제·수정 없음. 스키마 마이그레이션 없음. 새 루프·스레드·파일 없음.
관리 판정 로직 · `position/` · `execution/` · `risk/` 무변경.

## [전/후 오프라인 ms]

같은 프로세스·같은 스냅샷에서 워밍 후 각 8틱:

```
BEFORE (every tick re-observes sealed history): median  582.18 ms  min  225.46  max 4043.68  connections/tick 19
AFTER  (settled-input latch holds):             median   24.79 ms  min   23.69  max   27.49  connections/tick 1
lifecycle observations: (7, 8, 7)      # count, SUM(revision), sealed — 전후 동일
```

- 중앙값 582 ms → **25 ms (−96%)**, 커넥션 19 → **1**, `BEGIN IMMEDIATE` 쓰기 트랜잭션 12 → **0**.
- 6틱 연속 재생에서 tick0 만 RUN, tick1~5 는 모두 SKIP(커넥션 1, 후보 0, 기록 0).
- 봉인된 관측 행은 전후 완전히 동일(7행, revision 합 8, 전부 sealed).
- 라이브의 2.25 s 는 이 구조가 경합 중인 WAL DB 에 걸린 값이므로 감소폭은 오프라인보다 클
  것으로 본다 — **가설**, 재기동 후 `slow manage tick` 로그로만 확정 가능(재기동은 승인 사항).

## [테스트 명령 + 요약 줄 원문]

신규 테스트 1개:
`tests/auto_trade/app/test_manage_campaign_execution.py::test_settled_physical_lifecycle_pass_is_latched_until_durable_inputs_change`
— ① 물리적 청산이 키를 실제로 바꾼다(`after_close != before_close`, not None)
② 청산 직후 첫 틱은 `flat_candidates`/`recover_flat`/`capture_flat`/`commit_flat` **각 1회**,
봉인 관측 1행 생성 ③ 같은 파이프라인·같은 입력·**진행된 시계**로 재틱하면 네 메서드 호출
**0회**, 관측 행 바이트 동일(= TTL 이 아님을 증명).

```
.venv-win/Scripts/python.exe C:/pt/lowprio.py -- .venv-win/Scripts/python.exe -m pytest -o addopts= -q \
  tests/auto_trade/app/test_manage_campaign_execution.py --basetemp=C:/pt/wt_i1/.pt7
17 failed, 56 passed in 966.59s (0:16:06)
```

**17건은 전부 base 커밋 `2a2a0ee4` 의 기존 실패다 — 내 변경과 무관.** 증명: 변경분을
`git stash` 로 완전히 치운 순정 트리에서 같은 17건을 두 번에 나눠 재실행했고 전부 동일하게 실패했다.

```
# 순정 baseline, 변경분 stash 상태
... -k "legacy_parents_ordinary_reduction or unreadable_campaign_probe or journal_crash_is_carried_on_hold"
3 failed, 69 deselected in 87.49s (0:01:27)

... -k "original_normal_reduction_drives or stronger_signal_goal_retains or runtime_defers_normal_reduction or
        original_source_pending_reduce_is_resized or campaign_cancel_cannot_take_ownership or
        original_reduction_authority_is_rechecked or committed_unsealed_target_recovers or
        legacy_parent_reduction_actually_runs or transient_probe_failure_never_writes"
14 failed, 3 passed, 55 deselected in 382.84s (0:06:22)
```

3 + 14 = 17, 변경분 적용본의 실패 목록과 정확히 일치. 공통 근본 원인은 픽스처의
`KeyError: '/fapi/v1/exchangeInfo'`(`tests/auto_trade/scan_fixtures.py:213`) → venue quantity
filter 폴백. 내 작업 범위 밖이라 손대지 않았다.

신규 테스트는 실패 목록에 없다 = **통과**.

두 번째 파일: `tests/auto_trade/app/test_manage_add_execution.py` 는 `-k flat` 이 0건을
선택하므로(`52 deselected in 8.72s`) 전체로 1회 실행했다.

```
.venv-win/Scripts/python.exe C:/pt/lowprio.py -- .venv-win/Scripts/python.exe -m pytest -o addopts= -q \
  tests/auto_trade/app/test_manage_add_execution.py --basetemp=C:/pt/wt_i1/.ptd
<SECOND_FILE_SUMMARY>
```

## [safety 출력]

```
python scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/app/manage_execution.py \
  00_auto_trade/src/auto_trade/storage/trade_campaign_ledger.py
safety invariant check: PASS
```

## [남은 위험]

1. **키의 커버리지가 정확해야 한다.** `flat_observation_key` 가 못 보는 관계가 바뀌면 새 flat
   관측이 지연될 수 있다. 완화: 모든 물리 증거는 `effect_transitions_v1`(append-only)에
   전이 행을 남기고, 키는 그 행수·sealed 수·최대 스탬프를 본다. current 투영은 `_flat_source`
   가 실제로 읽는 상태 컬럼만 집계한다. `campaign_cash_events_v1`·`campaign_management_decisions_v1`
   는 의도적으로 제외 — `physical_digest` 에 들어가지 않고, digest 가 같으면 `capture_flat` 이
   저장된 관측을 그대로 돌려주므로 새 revision 을 만들지 않는다(코드 대조 확인).
2. **정착하지 않으면 최적화가 꺼진다.** unsealed 행이 상시 존재하는 store 에서는 키가 늘
   `None` → 매 틱 기존대로 동작(느리지만 정확). 현재 라이브 스냅샷은 전 관계가 sealed 라
   실제로 걸린다(실측).
3. **키 비용은 `effect_transitions_v1` 행수에 선형이다.** 현재 14,768행에서 스킵 틱당 약
   7–25 ms. 수십만 행으로 커지면 `(visible_at, written_at, available_at)` covering index 가
   필요해질 수 있다 — 이번 슬라이스 범위 밖(스키마 변경).
4. **라이브 효과는 미검증.** 재기동 승인 전까지 실제 `slow manage tick` 감소는 확인할 수 없다.
5. 범위 밖 발견 1줄: `tests/auto_trade/app/test_manage_campaign_execution.py` 의 17건 기존 실패
   (`/fapi/v1/exchangeInfo` 픽스처 누락)는 별도 수선이 필요하다.
