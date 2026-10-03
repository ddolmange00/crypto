# I47 B3 — OI 기준 통일·합산·가중 펀딩 구현 보고

작업 트리: `C:/pt/wt_i47c`. 변경은 `python/`에만 반영했다. 커밋·브랜치 조작·Rust 수정·운영 레이크 쓰기·봇 기동·대량 다운로드는 수행하지 않았다.

## 원천 기준 확인

| 거래소 | 코인 수량 원문 | 기준 및 근거 | 합산 처리 |
|---|---|---|---|
| Bybit | linear `openInterest` | `BOTH_SIDES`. [공식 이력 문서](https://bybit-exchange.github.io/docs/v5/market/open-interest)는 양쪽 합계라고 명시한다. [tickers 문서](https://bybit-exchange.github.io/docs/v5/market/tickers)도 양쪽/한쪽 필드를 구별한다. | 원문 e8 보존, 2로 나누어 한쪽 수량 계산 |
| Binance | 레이크 `open_interest_hist_1m.sum_open_interest_e8` | `SINGLE_SIDE`. [공식 API](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics)의 `sumOpenInterest` 설명은 "total open interest"이다. [공식 교육 문서](https://www.binance.com/en/academy/articles/what-is-open-interest)의 매수 10·매도 10 → OI 10 예시에 따라 한쪽 기준으로 해석한다. API 필드 설명 자체에는 side 명칭이 없다. | 그대로 합산 |
| OKX | `oiCcy` | `UNVERIFIED`. [공식 API](https://app.okx.com/docs-v5/en/#public-data-rest-api-get-open-interest)는 코인 단위만 명시한다. [공식 교육 문서](https://www.okx.com/en-eu/learn/what-is-open-interest)는 롱·숏 합산을 설명하지만 해당 계산과 API `oiCcy`의 관계는 확인하지 못했다. | 한쪽 수량 `null`, 합산·OI 가중치에서 제외 |

Bybit 소량 공개 GET 실측: `GET https://api.bybit.com/v5/market/tickers?category=linear&symbol=BTCUSDT`. 성공 응답 `retCode=0`, 서버 시각 `1791010461571` ms, 측정 시각 `2026-10-03T06:54:21.7364361Z`. `openInterest=56044.008 BTC`, `singleOpenInterest=28022.004 BTC`, 비율 **2.0**. 이 수치는 현재값 한 표본이며 모든 과거 시점의 비율을 실측한 것은 아니다. Bybit의 변환 규칙은 공식 이력 문서에도 근거한다.

현행 코드에서 Binance `positioning_1m`은 비율만 저장한다. OI는 별도 `open_interest_hist_1m`에 저장되어 있어 그 열을 읽었다. 새 네트워크 원천 모듈은 만들지 않았고 기존 Bybit·OKX allowlist 클라이언트를 재사용했다.

## 파일

수정: `src/crypto_etl/cross_venue.py`, `src/crypto_etl/cross_venue_fetch.py`, `src/crypto_etl/cross_venue_cli.py`, `src/crypto_etl/lake_read.py`, `tests/test_cross_venue.py`.

추가: `src/crypto_etl/oi_aggregate.py`, `tests/test_oi_aggregate.py`, 이 보고서.

`lake_read.list_manifest_files`에 선택적 `lake_root` 인자를 추가했다. 기존 기본 경로·파일 크기 검사·manifest 검증 계약은 유지하며, CLI가 임의의 `--lake-root`를 읽을 수 있게 한다.

## 스키마와 PIT

`cross_venue/oi_funding_<symbol>.v2.json`: `crypto.v3.cross_venue_oi_funding.v2`.

- 공통: `venue`, `symbol`, `kind`, `at_us`, `available_at_us`. 시각은 UTC 마이크로초.
- OI: `raw_open_interest_e8`(원천 코인 수량 × 1e8), `side_convention`(`BOTH_SIDES`/`SINGLE_SIDE`/`UNVERIFIED`), `open_interest_single_base_e8`(한쪽 코인 수량 × 1e8 또는 `null`), `open_interest_usd_e8`(원천 USD 값 × 1e8 또는 `null`; 합산에는 사용하지 않음).
- 펀딩: `funding_rate_e8`(실제 정산 요율 × 1e8, 퍼센트가 아닌 비율). OKX는 공식 문서상 예상값인 `fundingRate` 대신 실제값인 `realizedRate`를 사용하며, 실제값이 없으면 행을 만들지 않는다.
- Bybit·OKX 발표 지연은 미확인이다. `available_at_us=max(at_us, 해당 응답 수신 시각)`으로 늦게 잡았다. 과거 백필도 실제 수신 시각 전에는 이용 불가하다. 추정 지연 상수는 추가하지 않았다.
- 정준 JSON·임시 파일 교체는 기존 `options.write_canonical_json`을 사용한다. 기존 행 키 `(venue,symbol,kind,at_us)`는 보존하고 원천 값 변경 건수만 `changed_rows`로 보고한다. 수신 시각만 달라진 재수집은 값 변경으로 세지 않는다. 기존 v1 파일을 읽거나 수정하지 않는다.

`cross_venue/oi_aggregate_<symbol>.v1.json`: `crypto.v3.cross_venue_oi_aggregate.v1`. 문서 공통 필드는 `schema`, `symbol`, `rows`.

- 행: `at_us`(UTC 정시 1시간 격자), `venues`(거래소별 한쪽 코인 e8 또는 `null`), `venues_present`, `venues_expected`, `aggregate_single_base_e8`, `complete`, `available_at_us`.
- `venues_expected`는 `binance/bybit/okx`이다. 존재하는 수량만 합하며, 전부 누락이면 합계도 `null`이다. 미확인 OKX가 포함된 기본 기대 집합에서는 `complete=false`가 유지된다.
- 격자 T에서 `(T-1h,T]`의 마지막 OI를 읽는다. 미래 관측을 이전 격자로 옮기지 않고, 한 시간 이상 된 OI를 이월하지 않는다. 시간 중간 관측은 다음 정시에서 사용할 수 있다.
- 펀딩: `funding_per_hour_e8`(거래소별 비율/시간 × 1e8 또는 `null`), `weighted_funding_per_hour_e8`, `weighted_funding_venues`.
- 정산 간격은 같은 거래소의 이전·현재 정산 시각 차이만 사용한다. 첫 행은 간격 미확인이므로 제외한다. 다음 정산 시각이나 고정 8h 추정을 사용하지 않는다. 최근 정산 요율은 관측된 직전 간격보다 짧은 기간만 유지한다.
- 가중 평균에는 확인된 양의 한쪽 OI와 시간당 요율이 모두 있는 거래소만 쓴다. 비율 나눗셈·평균은 정수 연산 및 half-even으로 e8에 양자화한다.
- `available_at_us=max(격자 시각, 사용한 OI와 펀딩 구성 행의 가용 시각)`이다. 펀딩 간격 계산에 사용한 이전 정산 행의 가용 시각도 포함한다. 정시 OI의 가용 시각이 정시 이후라면 구성 최댓값과 동일하다. 행의 값은 `available_at_us` 이후에만 소비해야 한다.
- Binance manifest에 등재된 대상 열만 읽고, OI는 열 기반 정렬·시간 격자 선택 후 Python 행으로 만든다. 레이크 `available_at`을 그대로 보존하고 earliest revision을 사용한다. FINAL_LOCK은 기존 검증된 원장·마스크로 제외한다.
- 합산 키 `at_us`의 최초 저장 행을 보존한다. 뒤늦게 원천/거래소가 추가되어도 기존 부분 합계를 덮어쓰지 않고 `changed_rows`로 보고한다.

## CLI 등록

기존 `cross_venue_cli.register(subparsers)`에 `oi-aggregate`를 추가하고 `oi-funding` 출력을 v2로 바꿨다.

```text
python -m crypto_etl cross-venue oi-funding --lake-root <dir> --symbol BTC
python -m crypto_etl cross-venue oi-aggregate --lake-root <dir> --symbol BTC
```

`__main__.py`는 이미 `cross_venue_cli`를 import하고 `_SUBCOMMAND_MODULES`에 등록한다. **추가할 줄 없음**. 해당 파일은 수정하지 않았다.

## 실행 검증

PowerShell, 작업 디렉터리 `C:/pt/wt_i47c/python`:

```powershell
$env:PYTHONPATH='C:/pt/wt_i47c/python/src'
$env:PYTHONDONTWRITEBYTECODE='1'
New-Item -ItemType Directory -Path 'C:/pt/wt_i47c/python/.scratch' -Force | Out-Null
& C:/Users/ddolm/orca/crypto/python/.venv/Scripts/python.exe -m pytest -o addopts= -q tests/test_cross_venue.py tests/test_oi_aggregate.py tests/test_bybit_guard.py tests/test_okx_guard.py tests/test_fixture_manifest.py tests/test_lake_catalog.py --basetemp=C:/pt/wt_i47c/python/.scratch/i47c
```

외부 파일 생성 금지 지시를 지키기 위해 basetemp를 worktree 안으로 옮겼다. 실행 기록: 처음 `48 passed, 15 errors in 1.43s`(임시 경로 부모 폴더 누락), 다음 `3 failed, 60 passed in 1.72s`(새 fixture의 원장 ID를 소문자로 작성), 원인 수정 후 최종 **`63 passed in 1.73s`**. 동일 원인 재실패는 없었다. 운영 데이터는 사용하지 않았다.

저장소 루트에서 안전 검사:

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths python/src/crypto_etl/cross_venue.py python/src/crypto_etl/cross_venue_cli.py python/src/crypto_etl/cross_venue_fetch.py python/src/crypto_etl/lake_read.py python/src/crypto_etl/oi_aggregate.py python/tests/test_cross_venue.py python/tests/test_oi_aggregate.py
```

결과: **`safety invariant check: PASS`**. `git diff --check`도 통과했다. 외부 검수·전체 저장소 회귀·Rust 시험은 수행하지 않았다(리드 통합 단계).

## 남은 확인 범위

- OKX API의 한쪽/양쪽 기준은 미확인이다. fail-closed 처리했다.
- Binance의 기준은 공식 정의·예시에 근거한 해석이며, API 응답 필드 설명 자체가 side를 명시하지는 않는다.
- Bybit·OKX 과거 발표 지연은 미확인이다. 따라서 수신 시각을 사용한 v2 백필은 과거 PIT 시점의 매매 검증에 즉시 사용할 수 없다. 근거 있는 과거 가용 시각 정책이 필요하면 별도 승인된 버전으로 다뤄야 한다.
- 빠진 중간 정산과 실제 긴 정산 간격은 두 정산 시각만으로 구별하지 못한다. 현재는 요청한 시각 차이 규칙을 적용한다.
- 운영 레이크에서의 전체 자료 범위·성능·소비자 배선은 미확인이다. 기존 v1 소비자를 수정하지 않았다.
- append-only 때문에 최초 `complete=false` 행은 뒤늦게 채워지지 않는다. 리드는 실제 원천 준비 후 합산 발행 순서를 정해야 한다.
- 시험 임시물 `python/.scratch`, `python/.pytest_cache`는 이번 작업에서만 생성되었고, 실제 경로가 worktree 내부이며 reparse point가 아닌 것을 확인했다. 정리 대상 측정값은 합계 **3,126,490 bytes**(파일 논리 크기)이다. 경로 확인을 포함한 정리 명령과 고정 절대 경로 `Remove-Item -LiteralPath ... -Recurse -Force` 모두 자동 승인 검토에서 **`blocked by policy`**로 거절됐다. 추가 사유는 반환되지 않았다. 삭제하지 못했으므로 두 폴더를 리드에게 인계하며, 확보 용량은 **0 bytes**이다. 정리 완료로 기록하지 않았다.
