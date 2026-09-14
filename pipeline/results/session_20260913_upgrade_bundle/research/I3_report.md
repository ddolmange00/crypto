# I3 백테스트 데이터셋 → 캔들 저장소 적재 보고

## 스크립트 사용법

기본은 쓰기 없는 dry-run이다. `--store`를 생략하면
`data/auto_trade_runtime/*.sqlite3` 중 `candle_history_v1` 스키마를 가진 유일한 DB를
SQLite `mode=ro`로 식별한다. 없거나 둘 이상이면 중단하며 경로를 추정하지 않는다.

```powershell
# 기본 dry-run
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/ops/seed_candle_history_from_datasets.py

# 심볼·시작 시각·저장소 명시 dry-run
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/ops/seed_candle_history_from_datasets.py --dry-run --symbols BTCUSDT ETHUSDT --since 2026-07-01T00:00:00Z --store <path>

# 실제 적재(lead가 봇을 세운 뒤 실행)
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/ops/seed_candle_history_from_datasets.py --apply --symbols BTCUSDT ETHUSDT SOLUSDT XRPUSDT --store <path>
```

manifest digest·파일 크기·SHA-256을 검증하고 `series=klines`, 요청 TF, 요청 기간의
종결봉만 처리한다. 동일 payload는 skip, 다른 payload는 `revision+1`로 갱신한다.
`last_closed_open_ms`와 `last_received_at_us`는 보존하고, 적재 하한만
`backfill_floor_open_ms`에 반영한다.

현재 HEAD에는 브리프의
`00_auto_trade/src/auto_trade/research/replay/dataset.py`가 없고 대응 파일은
`00_auto_trade/src/auto_trade/replay/dataset.py`다. 이 파일에는 manifest 리더와 kline
필드 스키마는 있으나 zip 봉 파서는 미발견이라, 스크립트의 최소 어댑터가 Binance kline
12열을 `CandleBar`로 변환한다. 저장소도 브리프의 `storage`가 아니라 현재 HEAD의
`infra/candle_history.py`이며 수정하지 않았다. 공개 seed API가 없어 기존
`candle_history_v1` upsert/state/gap SQL 계약을 스크립트에서 재사용했다.

## 보관 한도 계산값(since)

실측 시각: `2026-09-14T03:18:20.378760+00:00`.
`candle_history.py`의 `prune`와 동일하게
`max(retention_seconds + prune_horizon_seconds, backfill_target_seconds)`를 사용하고 TF
경계로 내림 정렬했다.

| TF | 보관 초 | since (UTC) |
|---|---:|---|
| 1m | 345,600 | 2026-09-10T03:18:00+00:00 |
| 3m | 864,000 | 2026-09-04T03:18:00+00:00 |
| 5m | 1,468,800 | 2026-08-28T03:15:00+00:00 |
| 15m | 4,406,400 | 2026-07-25T03:15:00+00:00 |
| 1h | 12,960,000 | 2026-04-17T03:00:00+00:00 |
| 4h | 36,720,000 | 2025-07-16T00:00:00+00:00 |

## 라이브 dry-run 표(읽기 전용)

미실행. worktree에서 `data/auto_trade_runtime/runtime.sqlite3`와
`data/replay/datasets`가 모두 존재하지 않음을 확인했다. `mode=ro`로 열 수 있는 live DB가
없으므로 라이브 경로를 추정하거나 외부 프로젝트 경로를 읽지 않았다. 라이브 저장소 쓰기 0.

| symbol | TF | stored | skipped | revised | gaps | stored_bars |
|---|---|---:|---:|---:|---:|---|
| 미실행 | - | - | - | - | - | - |

## 테스트 명령 + 요약 줄 원문

브리프의 `tests/auto_trade/storage/test_candle_history*.py`는 현재 HEAD에 없고 실제 대응
테스트는 `tests/auto_trade/infra/test_candle_history.py`다. PowerShell은 pytest 인자의
와일드카드를 확장하지 않아 첫 명령은 수집 전 `no tests ran`으로 끝났고, 정확한 현재 경로로
실행했다.

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_candle_history.py --basetemp=C:/pt/wt_s3/.pt6
```

```text
25 passed in 4.89s
```

## 남은 위험

- BNBUSDT 데이터셋이 없어 seed 대상에서 `datasets missing`으로 보고되며 REST 백필이 필요하다.
- 데이터셋 종료일 2026-07-30 이후 현재까지의 갭은 이 스크립트가 채우지 않는다. seed가
  `last_closed_open_ms`를 앞으로 당기지 않으므로 기존 REST 증분 백필 경로가 이어서 채워야 한다.
- 기존 open time의 payload가 다르면 `revised`로 보고하고 apply에서 `revision+1`과 새
  `received_at_us`/`available_at_us`를 기록한다. 라이브 apply 전에 revised 행을 dry-run 표로
  검토해야 한다.
- 현재 HEAD의 dataset 모듈에 재사용 가능한 zip 봉 파서가 없어 브리프의 “파싱 새로 쓰지 마라”를
  그대로 충족하지 못했다. 현재 HEAD에 정식 파서가 합쳐지면 최소 어댑터를 그 API로 교체해야 한다.
