# I2 — 캔들 창 누적 캐시 (`CandleHistoryStore.window`)

> 작업 트리 `C:/pt/wt_i1` (detached @ af139dad) · 커밋하지 않음 · 봇 재기동 없음.
> 브리프 원본(`research/I2_brief.md`)은 메인 레포에 **없었다**(미확인 — 지시문에 실린 요약과
> 코디네이터 보강 지시를 정본으로 삼아 구현했다).

## [원인]

`observe/capture.py:295` 는 스캔 틱마다 (심볼, TF) 마다 `sync()` 직후 `window()` 를 부르고,
`window()` 는 **매 호출 PIT 필터 SELECT 로 창 전량을 다시 읽었다**:

```
WHERE symbol=? AND tf=? AND available_at_us<=? ORDER BY open_time_ms DESC LIMIT ?
```

실측(라이브 로그 `logs/v3_runtime.log`, "slow candle history" 4,749줄): 틱당 요청 창은
심볼당 1m 2,885 · 3m 2,405 · 5m 2,021 · 15m 2,021 · 1h 1,445 · 4h 365 = **11,142봉**,
5심볼이면 **틱당 55,710행**을 디스크에서 다시 읽고 같은 수의 `CandleBar` 를 다시 만들었다.
한 호출 elapsed p50 0.73s · p90 2.97s · max 14.44s (합계 6,549초).
과거 종결봉은 변하지 않는데도 매 틱 전량을 재구성한 것이 병목이다.

## [수정 파일:함수]

`00_auto_trade/src/auto_trade/infra/candle_history.py` 한 파일(+ 테스트):

- **읽기 경로 분해** — `read_candle_window()` 를 `_read_visible_tail()`(PIT 필터 SQL) +
  `_read_sync_received_us()` + `_compose_window()` 로 나눴다. `_compose_window()` 가
  digest·`received_at` 규칙·`insufficient_history` 사유의 **유일한 소유자**라서 데스크가 쓰는
  필터 SQL 경로와 store 의 캐시 경로가 같은 줄 집합에 대해 같은 창을 낸다. 시그니처·반환
  계약 불변(데스크 `scripts/ops/desk_data.py:4024` 무변경).
- **`_StoredBar`**(frozen·slots) — 봉 값 + 그 줄의 PIT 좌표(`available_at_us`, `revision`).
- **`_WindowCacheEntry`** — (symbol, tf) 당 누적 봉 리스트(open 오름차순, **PIT 필터 전** 원본),
  `capacity` · `complete` · `last_received_us` · `pending_tail`. `.served()` 가 메모리에서
  PIT 를 걸고 뒤 N개를 슬라이스한다.
- **`SqliteCandleHistoryStore.window()`** — 캐시 조회 → (새 봉 있으면) `_merge_cache_tail()`
  꼬리 읽기 → `_compose_window()`. 첫 호출·무효화 뒤에만 `_window_uncached()` 전량 읽기.
- **`_store_bars(cache_events=...)`** — 실제로 쓴 줄만 `("insert"|"revise", open_ms)` 로 적는다
  (값이 같아 아무 것도 안 쓴 revision 재조회는 사건 0건 = 캐시 유지).
- **`sync()` / `backfill()`** — **커밋 뒤·연결 반납 뒤** `_apply_cache_events()`.
  `prune()` — 삭제가 있으면 `_drop_cache()` 전량 폐기.

호출부 계약 불변: `observe/capture.py` 미수정, `CandleHistoryPort` 미수정, `window_seconds`
`stored_bars` `sync_state` `gaps` 미수정.

## [키 정의 · 무효화 경로]

- **키 = (정규화 symbol, tf value)** 뿐이다. `bars`·`as_of` 는 키가 아니다 —
  `bars` 는 `capacity`(= 요청 + 여유 8)로 흡수하고(더 긴 창을 요구받으면 항목 폐기 후 재구성),
  `as_of` 는 **서빙 시점에 메모리에서** `available_at_us <= as_of` 로 건다. 그래서 같은 항목이
  서로 다른 `as_of`(과거 재생 포함)에도 정직하게 다른 창을 낸다 = **PIT 보존**.
- **TTL 없음.** 시간은 무효화 근거가 아니다 — 쓰기가 근거다.
- **항목 유지(+꼬리 읽기)**: 캐시 꼬리보다 **뒤의** INSERT = 새로 닫힌 봉.
  `pending_tail` 만 세우고 다음 읽기가 `open_time_ms > last_open_ms` 로 꼬리만 SELECT 해 이어붙인다.
- **항목 폐기**: ① 정정(`revise`, revision+1) ② 캐시 꼬리보다 **앞의** INSERT(백필)
  ③ 프루닝(어느 TF 과거가 잘렸는지 DELETE 가 말해 주지 않으므로 전량) ④ 더 긴 창 요청
  ⑤ PIT 로 아직 안 보이는 최신 줄이 여유분보다 많아 캐시만으로 확정 불가할 때.
- **상한 64 항목**(LRU). 실사용 = 5심볼 × 6TF = 30.
- 락 순서는 언제나 cache → sqlite 한 방향(쓰기 경로는 커밋·연결 반납 **뒤에만** 캐시를 만진다).

## [전/후 벤치 숫자]

라이브 store 를 `mode=ro` 연결 + sqlite backup API 로 스냅샷(`C:/pt/i2_bench`, 18.4 MB,
91,435행)해 오프라인 실측. 창 요청은 위의 실측 limit(심볼당 11,142봉 × 5심볼).

| 틱 | SELECT 행 수 | SELECT 호출 | 벽시계 ms | 서빙 봉 |
|---|---|---|---|---|
| BEFORE 정상 틱 (기존 경로) | **55,710** | 30 | 518.7 ~ 606.0 | 55,710 |
| AFTER 콜드 틱 (1회) | 55,950 | 30 | 530.7 | 55,710 |
| AFTER 정상 틱 (새 봉 없음) | **0** | 0 | **18.0 / 22.6** | 55,710 |
| AFTER 틱 (1m 봉 5개 신규 close: sync+window) | **5** | 5 | 38.4 | 55,710 |

- 정상 틱 디스크 읽기 **55,710행 → 0행**, 새 봉이 닫힌 틱은 **새 봉 수만큼**(5봉 → 5행).
- 벽시계 **582ms → 18ms** (약 32×). 남은 18ms 는 메모리 PIT 필터 + digest(순수 CPU).
- **계약 동일성 30/30 통과**: 전 (심볼, TF)에서 `store.window(...) == read_candle_window(...)`
  (bars·received_at·revision_digest·reason 전부 동일, `parity_mismatch: 0 of 30`).
- 캐시 상주 메모리 실측: 30항목 / 55,950줄 = **34.8 MB**(`_StoredBar` slots 적용 전 36.6 MB).

## [테스트 명령 + 요약 줄 원문]

```
.venv-win/Scripts/python.exe -m pytest -o addopts= -q \
  tests/auto_trade/infra/test_candle_history.py \
  tests/auto_trade/observe/test_capture_candle_history.py --basetemp=C:/pt/i2h
→ 33 passed in 5.11s
```

신규 테스트 5건(`tests/auto_trade/infra/test_candle_history.py` "창 캐시(I2)" 절):
`_DiskProbe` 가 체크아웃 수와 **읽은 행 수**를 센다.

1. `test_window_reread_reads_no_rows_when_no_bar_closed` — 재호출·as_of 전진 모두 `(connects, rows) == (0, 0)`.
2. `test_window_reads_only_the_newly_closed_bar_as_a_tail` — 새 봉 1개 → `rows == 1`.
3. `test_window_cache_is_dropped_when_a_stored_bar_is_revised` — 정정 후 전량 재읽기 + 정정값 서빙.
4. `test_window_cache_is_dropped_by_backfill_and_prune` — 백필 과거 삽입·프루닝 후 창이 실물을 따라간다.
5. `test_cached_window_keeps_the_pit_cutoff_and_matches_the_uncached_read` — 캐시에서 PIT 차단(SQL 0회) + 필터 SQL 경로와 창 동일.

가드 도달성(변이 검증, 원복 완료):
- 무효화 no-op → `5 failed, 24 passed` (신규 3건 + 기존 `test_revision_refetch...`,
  `test_closed_boundary...` 가 잡는다).
- 캐시 PIT 필터 제거 → `2 failed, 27 passed` (신규 1건 + 기존 `test_window_never_serves_a_bar_available_after_the_as_of`).

부가 검증: `scripts/diagnostics/safety_invariant_check.py --paths ...candle_history.py` → `PASS`.
데스크 소비자 `pytest tests/test_crypto_desk.py -k "candle or store_display or chart"` → `11 passed, 126 deselected`.

## [남은 위험]

1. **단일 쓰기 인스턴스 계약** — 캐시는 *이 인스턴스의* 쓰기만 본다. 같은 파일에 다른 **쓰는**
   store 인스턴스가 붙으면 그 쓰기는 보이지 않는다. 현 배선은 지킨다(봇은 `app/bootstrap`
   에서 store 를 하나만 만들어 스캔·백필 러너가 공유, 데스크는 별 프로세스 `mode=ro` +
   캐시 없는 `read_candle_window`). docstring 에 명시했다. 향후 두 번째 쓰기 인스턴스를
   만들면 이 전제가 깨진다.
2. **백필 lane 이 도는 (심볼, TF)** — 백필이 봉을 저장한 틱마다 그 키의 항목이 폐기돼 다음
   틱이 전량 재읽기가 된다(보관 목표를 다 채우면 사라진다). 라이브 저장량(1m 4,258 · 15m 3,112
   등)은 이미 요청 창보다 크므로 영향은 제한적 — **미측정**.
3. **프루닝 직후 한 틱** — `prune()` 이 전량 폐기하므로 그 틱은 콜드(실측 531ms).
   TF 별 폐기로 좁힐 수 있으나 `DELETE` 가 대상 (심볼, TF)를 돌려주지 않아 이번엔 하지 않았다.
4. **메모리 +34.8 MB 상주** — 기존 경로도 틱마다 같은 수의 객체를 새로 할당했으므로 피크는
   비슷하지만 상주분은 순증이다. 봇 프로세스 RSS 영향은 재기동 전까지 **미측정**.
5. **재기동 필요** — 이 변경은 worktree 에만 있다. 적용은 메인 반영 + 봇 재기동(승인 사항)
   후에야 라이브 `deadline_skipped`·데스크 응답에 반영된다.
