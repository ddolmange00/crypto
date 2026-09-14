# I3 — 백테스트 데이터셋으로 라이브 캔들 저장소 1회 적재 (sol 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 구현. 커밋 금지. worktree `C:/pt/wt_s3`(lead 가 HEAD 로 맞춰 둠). Answer in Korean. Read ONLY the files listed. 라이브 저장소(`data/auto_trade_runtime/*.sqlite3`)는 **절대 쓰지 마라** — 실제 적재 실행은 lead 가 봇을 세운 뒤 한다. 너는 스크립트 + 테스트만.

## 대표님 말
"백테스팅할 때 봉 수집 2021년부터 다 했잖아 그걸 그냥 넣어놓으면 안 되나 — 기존 누적봉 + 이후 수집봉 더해서 최신화."

## 사실 (lead 실측)
- 데이터셋: `data/replay/datasets/<SYMBOL>_<start>_<end>_<digest>/` — BTCUSDT 2021-08-01, ETHUSDT·SOLUSDT·XRPUSDT 2021-12-01 → 2026-07-30. `manifest.json`(`files[]`: series/interval/partition/relative_path/sha256, `intervals=['1m','3m','5m','15m','1h','4h']`), `daily/klines/<SYMBOL>/<tf>/<SYMBOL>-<tf>-<date>.zip`(Binance Vision 일별 CSV zip). BNBUSDT 없음(REST 백필 그대로).
- 리더: `00_auto_trade/src/auto_trade/research/replay/dataset.py`(데이터셋 열기·zip 파싱·봉 스키마) — **재사용**, 파싱 새로 쓰지 마라.
- 라이브 저장소: `00_auto_trade/src/auto_trade/storage/candle_history.py` `CandleHistoryStore` — 테이블 `candle_history_v1(symbol, tf, open_ms, …)` + `sync_state`(`last_closed_open_ms`, `backfill_floor_open_ms`, `backfill_complete`, `last_received_at_us`) + gaps. 쓰기 API(`store`/backfill 경로의 upsert 함수)와 보관 정책(`prune`: 보관 목표 + 지평 여유)을 읽어 그대로 쓴다. **I2(opus, 진행 중)가 같은 파일에 읽기 캐시를 넣고 있다 — 이 파일은 읽기만, 수정 금지.** 필요한 쓰기 메서드가 없으면 보고에 적고 스크립트는 기존 upsert SQL 을 그대로 재사용.

## 할 것
1. `scripts/ops/seed_candle_history_from_datasets.py` 1개(멱등, `--dry-run` 기본 · `--apply` 로 실제 쓰기 · `--symbols` · `--since <ISO>` 기본 = 지금 − (보관 목표 + 지평 여유) — 보관 정책 값을 코드에서 읽어 계산, 하드코딩 금지 · `--store <path>` 기본 = 라이브 경로): 데이터셋 manifest → 요청 구간의 `klines/<tf>` zip 만 열어 닫힌 봉을 `candle_history_v1` 에 upsert(이미 있는 open_ms 는 동일하면 skip, 다르면 `revised` 카운트 + 보고), 각 (symbol, tf) 의 `sync_state.backfill_floor_open_ms` 를 적재 하한으로 내리고 `backfill_complete` 판정은 기존 규칙대로. 라이브 봇의 REST 백필이 2026-07-30 → 현재 갭을 채우는 것을 방해하지 않도록 `last_closed_open_ms` 는 **절대 앞으로 당기지 않는다**(기존 값 유지).
2. 출력: 심볼×TF 별 `stored/skipped/revised/gaps` 표 + 실행 전후 `stored_bars`. `--dry-run` 은 쓰기 0 으로 같은 표.
3. 테스트 1개(`tests/auto_trade/storage/test_candle_history*.py` 에 추가): 임시 store + 임시 데이터셋 폴더(zip 2일치 합성)로 dry-run 이 쓰기 0, apply 가 봉 적재 + 재실행 멱등 + `last_closed_open_ms` 불변 + 미래 봉(as_of 이후) 미적재.
4. 실행 1회: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/storage/test_candle_history*.py --basetemp=C:/pt/wt_s3/.pt6` (cwd = worktree). 라이브 store 로 `--dry-run` 1회는 **`?mode=ro` 로 열 수 있을 때만**(읽기 전용), 결과 표를 보고에.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/I3_report.md`: `[스크립트 사용법] [보관 한도 계산값(since)] [라이브 dry-run 표(읽기 전용)] [테스트 명령 + 요약 줄 원문] [남은 위험: BNB 부재·07-30 이후 갭·revised 처리]`.

## 금지
라이브 저장소 쓰기 · `storage/candle_history.py` 수정 · 새 파일(스크립트 1 + 보고서 1 예외) · 봇 조작 · 전체 스위트 · 테스트 양산.
