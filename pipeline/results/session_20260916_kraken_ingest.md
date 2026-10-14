# Session 2026-09-16 — Kraken historical OHLCVT ingest (infra + validation only)

> 대표님 지시: LAB Kraken archive를 정식 RAW source로 ingest. 전략 탐색·튜닝·성과 비교 금지.
> 7단계 중 브리핑·승인→실행→해당 테스트까지 수행. 커밋 없음(대표님 OK 대기).

## 1. 목표·완료조건

- "어떤 데이터가 실제로 존재하며 어디까지 신뢰할 수 있는지 재현 가능하게 증명"
- integrity gate 전부 PASS 전에는 alpha evidence로 사용 금지 (본 세션에서 gate 구축·통과, 실데이터 검증까지 완료)

## 2. 변경 파일 (신규만, 기존 LAB 무수정)

- `research/lab/strategy_campaign_bt/data/kraken_archive.py` — read-only 핸들, SHA256, provenance 상수
- `research/lab/strategy_campaign_bt/data/kraken_inventory.py` — 스트리밍 inventory·품질검사
- `research/lab/strategy_campaign_bt/data/kraken_resample.py` — UTC 결정적 resample (o=first,h=max,l=min,c=last,v=sum)
- `research/lab/strategy_campaign_bt/data/kraken_mtf.py` — MTF lookahead fence (close-gated read)
- `research/lab/strategy_campaign_bt/data/kraken_eras.py` — ANCIENT/MODERN_SPOT·PERP 분리 + capability fence
- `research/lab/strategy_campaign_bt/data/kraken_dataset.py` — dataset identity
- `research/lab/strategy_campaign_bt/data/kraken_compare.py` — 비교( stitching 거부 포함)
- `research/lab/strategy_campaign_bt/data/kraken/{manifest,inventory,comparison}.json` — 생성물
- `research/lab/strategy_campaign_bt/tests/test_kraken_integrity.py` — 9 gate, 14 tests
- `scripts/research/kraken_build_manifest.py` — manifest 빌드 스크립트 (read-only 입력)

보호 확인: `git status` 기준 tracked 파일 수정 0. C-E1·Alpha Zoo·oracle·validation gate·simulator·HOLDOUT·frozen 미접촉.

## 3. 실행한 테스트와 결과

- `pytest research/lab/strategy_campaign_bt/tests/test_kraken_integrity.py` — **14 passed** (해당 테스트 1회 + 재확인 1회)
- 실아카이브 검증: archive SHA256 `e6ab4a3d…b758d`, member 12027개, archive stat 실행 전후 동일(untouched=True)
- 외부 검수(§11 해당 시) 미수행 — 커밋 전 단계에서 별도 요청 필요

## 4. Dataset Coverage Matrix (archive 실측만, 추측 없음)

Native TF = 1/5/15/30/60/240/720/1440분. 3m/2h/6h native 없음 → 1m에서 resample(프로토콜 고정).

### BTC — XBTUSD (spot, kraken)

| TF | 최초 | 최종 | bars | missing | 비고 |
|---|---|---|---|---|---|
| 1m | 2013-10-06 | 2025-12-31 | 4,636,234 | 1,799,272 (28.0%) | 초기 연도 희박(2014 fill 2.3%)·2021~2025 fill 98.8~99.6% |
| 5m | — | 2025-12-31 | 1,029,953 | 257,149 (20.0%) | 동상 |
| 15m | 2013-10-06 | 2025-12-31 | 361,583 | 67,451 (15.7%) | — |
| 30m | — | 2025-12-31 | 30,632 | 40 (0.1%) | 사실상 완결 |
| 1h | — | 2025-12-31 | 96,381 | 10,878 (10.1%) | — |
| 4h | — | 2025-12-31 | 4,383 | 3 (0.1%) | 결측 2024-03-31 20:00, 2024-04-14 04:00, 2025-11-01 16:00 |
| 12h | — | 2025-12-31 | 8,844 | 95 (1.1%) | — |
| 1D | 2013-10-06 | 2025-12-31 | 4,457 | 13 (0.3%) | 결측 13일 중 12일 2013~2014, 1일 2024-03-31 |

### ETH — ETHUSD (spot, kraken)

| TF | 최초 | 최종 | bars | missing | 비고 |
|---|---|---|---|---|---|
| 1m | 2015-08-07 | 2025-12-31 | 4,130,951 | 1,340,206 (24.5%) | 2015~2016 희박·2021/2024/2025 fill 93~97% |
| 15m | 2015-08-07 | 2025-12-31 | 339,125 | 25,619 (7.0%) | — |
| 4h | — | 2025-12-31 | 4,383 | 3 (0.1%) | 결측 2024-01-20 16:00, 2024-04-14 04:00, 2025-11-01 16:00 |
| 1D | 2015-08-07 | 2025-12-31 | 3,794 | 6 (0.2%) | 5일 2015년, 1일 2018-01-12 |

### XRP — XRPUSD (spot, kraken)

| TF | 최초 | 최종 | bars | missing | 비고 |
|---|---|---|---|---|---|
| 1m | 2017-05-18 | 2025-12-31 | 2,956,113 | 1,578,941 (34.8%) | 2025 fill 98.7%, 이전 연도 38~80% |
| 15m | 2017-05-18 | 2025-12-31 | 300,002 | 2,335 (0.8%) | — |
| 4h | — | 2025-12-31 | 4,383 | 3 (0.1%) | ETH와 동일 3개 공용 결측 |
| 1D | 2017-05-18 | 2025-12-31 | 3,147 | 3 (0.1%) | 2018-01-12, 2022-05-11, 2022-05-12 |

### SOL — SOLUSD (spot, kraken)

| TF | 최초 | 최종 | bars | missing | 비고 |
|---|---|---|---|---|---|
| 1m | 2021-06-17 | 2025-12-31 | 1,969,957 | 418,071 (17.5%) | 2024 93.0%·2025 97.5% |
| 15m | 2021-06-17 | 2025-12-31 | 158,539 | 663 (0.4%) | — |
| 4h | — | 2025-12-31 | 4,383 | 3 (0.1%) | 동일 공용 결측 3개 |
| 1D | 2021-06-17 | 2025-12-31 | 1,659 | 0 (0.0%) | 완결 |

USDT quote (XBT/ETH/XRP/SOLUSDT)도 8 native TF 전부 존재하나 1m fill이 낮음(24~75% missing, 거래 희박 minute 생략 패턴).
전체 64개 inventory: duplicate 0, malformed 0, zero/negative 0, OHLC 위반 0, out-of-order 0.

### 확보 최대 연수 (실측)

- BTC 12.24년 (2013-10-06~2025-12-31) · ETH 10.40년 · XRP 8.62년 · SOL 4.53년
- "2015~2026" 표기 사용 안 함. archive 최종일은 2025-12-31이며 2026 데이터 없음.

## 5. 기존 데이터와 비교 (provenance 분리, stitching 없음)

- 15m: overlap 없음 (kraken 종료 2025-12-31 < store 15m 시작 2026-07-27) → divergence 비교 불가, coverage만 기록
- 4h: overlap 2025-07-18~2025-12-31, 1000 bar 일치. kraken-only 0 / store-only 1550(store가 2026까지 연장)
- 4h 종가 상대차이: median 5~6 bps, p90 11~12 bps, max 66~155 bps — USD-vs-USDT quote + 거래소 차이 범위, 강제 일치 안 함
- `assert_no_stitch`가 kraken/spot↔store/mixed 병합을 거부함을 테스트·실행 양쪽에서 확인

## 6. 데이터 품질 문제 (관측만, 원인 단정 없음)

1. 저TF(1m/5m) 초기 연도 대량 부재 — 무거래 minute 생략 패턴으로 판단되나 Kraken 문서 대조 미완 (후속: 빈 버킷 정책 확인)
2. 전 심볼 공용 4h 결측 2~3개 (2024-04-14 04:00, 2025-11-01 16:00 등) — venue-level halt/점검 추정, 원인 unverified
3. XRP 일봉 2022-05-11/12 부재 — 관측만 기록
4. 2026년 데이터 없음 — 기존 store(2026-07~09)와 시간 공백 존재, stitching 금지이므로 별개 구간으로 유지
5. archive에 perp/funding/OI 부재 — capability fence가 해당 feature를 전 구간 차단

## 7. 남은 위험·후속

- resample TF(3m/2h/6h) 출력 해시는 materialize 시 확정 (builder·버전 고정됨)
- 빈 버킷 정책의 Kraken 공식 문서 대조 1건 남음
- 외부 검수(§11)는 커밋 단계에서 infra 경로(opus code-reviewer) 요청 필요
- 전체 회귀(⑦)는 대표님 OK 후 단계에서 1회 수행 (본 단계는 해당 테스트만)
