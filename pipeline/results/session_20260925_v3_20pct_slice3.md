---
type: result
status: partial-awaiting-owner
updated: 2026-09-25
tags: [crypto, v3, 20pct, lake, holdout, bars, pit, staging, kraken, binance-vision, I21, I22]
---

# session_20260925 · v3 20% 셋째 묶음 — H1 레이크 · holdout 로더 거부 · 봉·PIT · Python 적재

## 목표
대표님 2026-09-24 "작업 이어가자"(재개 지점 = 20% 셋째 묶음, 09-24 일괄 승인 범위) · 2026-09-25 "지침 업뎃해뒀으니까 참고하고 진행해 과한 검수 태스트 금지다"(stockbot `internal_review.md` 3단 검수 — 개발 단계 = 영향 테스트 + lint + lead diff).
범위: I21 C20-01~06 · I22 C20-09~12. I20-e(C20-13)는 09-25 10:32 KST 창 뒤.

## 편성
- coding/implementation-worker(opus) 5: W3-A 레이크 store·CLI · W3-E holdout 로더·F7 · W3-C 봉·PIT · W3-B Python 적재·다운로드·리포트 · W3-F 레이크 staging 고아 회수.
- 검수: opencode muse spark 1.3 xhigh 1회(룩어헤드·holdout) · opus code-reviewer 2(저장 / 봉·PIT). Python opus 검수는 대표님 09-25 지시로 중단(lead diff 확인으로 대체).
- lead 직접: 계약 4종(`rust/crypto-domain/schemas/lake/*.v1.json`), holdout 가드 연결, 원천 결함 목록, 문서·정책 정합, 적재 실행.

## 결과
- **계약**: `bar_ohlcv.v1`(R1 `bars_1m`) · `mark_ohlc.v1`(R3 `mark_1m`) · `staging_job.v1`(Python → Rust 인계) · `manifest.v1`(`data/lake/_manifests/<venue>.json`, 파일 sha256 ≠ 논리 content_hash, UTC 일 leaf → series content_root → venue seal, `jobs[].window`·`staged_digest`). `.gitattributes` = 스키마·golden 바이트 고정.
- **crypto-store lake**: staging 검증(스키마·행 규칙·revision 0만) → StorageBudget(여유 ≥ max(10GB, 1.5×)) + Z1 10GB 구역 상한 → `.writer.lock` → 월 파티션 병합(같은 키 같은 값 = 이미 있음, 다른 값 = job 거부, 같은 봉 revision은 available_at 엄격 증가) → Parquet ZSTD 3 · row group 1,048,576 → 재검증 → 매니페스트 세대 교체 → staging 삭제. 기존 파일은 병합 전에 sha256·content_hash 재확인. reader = 가드 필수(`impl LakeReadGuard for HoldoutLedger`), PIT(available_at ≤ decision_at 최고 revision), T05 `InsufficientHistory` · 수집 안 한 구간 `NotCollected`. `crypto-runtime lake ingest|verify`.
- **holdout(C20-11)**: `crypto-store/src/holdout.rs` — Python `verify_ledger_bytes`와 같은 수락 규칙(변조 14사례 판정 동일), 실제 원장 `chain=ok final_locked=5 burned=27`, FINAL_LOCK 교차 읽기 거부(venue "*").
- **F7(10% 묶음 이월)**: 보관 매니페스트 `dst_path`·원천 경로 형태를 로드 시·삭제 직전 검증 — 수정 전 코드에서 변조 매니페스트로 보관 폴더 안 다른 파일 삭제 3경로 재현 후 차단. 실제 매니페스트 122건(x 91·y 31) 통과.
- **봉·PIT(C20-10)**: 1m → M5~W1 · MO1 = D1 재집계, 반개구간, GAP(Binance)·NO_TRADE(Kraken), 파생 revision = Σ(1 + 원천 revision)(주기·재기동 무관), `late = close < 경계`, `restore_through`, 빈 GAP 구간 보고, NO_TRADE 확정 뒤 삽입 거부, PIT revision available_at 엄격 증가, 방출 순서 §5-5.
- **레이크 staging 회수(W3-F)**: `maintain --once`가 `data/lake/_staging`의 버려진 job(최신 mtime 3일)·`_download` 파일(파일별 3일)을 레이크 lock 아래에서 회수, lock 사용 중이면 건너뛰고 보고.
- **Python(W3-B)**: `crypto_etl lake inventory|plan-download|download|stage|prune-downloads` · `coverage` · `kraken-report` · `fixture-manifest` · `catalog rebuild`(VIEW만, FINAL_LOCK 창 제외 술어, `data/lake/_catalog/gen-<n>.duckdb` + `CURRENT`).
- **C20-01 실측**: 인벤토리 `data/replay/datasets` 파일 261,141개 3,376,091,227 B(고유 95,221개 1,215,928,921 B, 하드링크·사본 165,900) · 공개 GET(data.binance.vision) 약 1,832건 225 MB 전부 `.CHECKSUM` sha256 일치 · BNB markPriceKlines 2026-06 월 파일에 06-29 누락(일 파일 07-23 재게시) → 더 늦게 게시되고 달을 다 덮는 일 파일을 우선.
- **적재(C20-02, 부분)**: release 바이너리로 시리즈당 job 1개 → ingest.

| 시리즈 | 행 | 파일 | 일수 | 세대 |
|---|---|---|---|---|
| BTC bars_1m | 2,707,200 | 62 | 1,880 | 1 |
| BTC mark_1m | 2,707,198 | 62 | 1,880 | 2 |
| ETH bars_1m | 2,707,200 | 62 | 1,880 | 3 |
| ETH mark_1m | 2,708,627 | 63 | 1,881 | 4 |

  `data/lake/_manifests/binance_um.json` 4세대 seal `25021cc40a1de79740b06d85cbe71afcd43bde09a8532e01484e665389475ff5`. BTC bars staging = 원천 1,850개 · 145,192,568 B, 창 2021-08-01 ~ 2026-09-24T00:00Z. **09-25 00:31 KST SOL bars staging 중 Claude Code가 시스템 메모리 부족(여유 1.4/31.3 GB, 다른 프로젝트 python 프로세스 다수)으로 적재 루프를 중단** — 레이크 쓰기 중이 아니었고 4세대는 일관 상태. 남은 것: SOL·XRP·BNB 6 시리즈 · Kraken 4 시리즈 적재 → `lake verify` 2회 → prune → coverage → fixture → catalog.

## 결정(대표님 09-24 일괄 승인 범위, 근거)
- publish_lag: bars_1m 250,000 µs(Binance kline 스트림 250 ms 갱신) · mark_1m 1,000,000 µs(mark price 스트림 1 s) · Kraken 0(근거 없음 명시). 자체 로그 측정은 `max_bar_confirm_lag=n/a`라 불가.
- Kraken `volume`은 원천이 float64 합을 최단 표기로 쓴 값(2025 표본 전부 `repr(float(x)) == x`, 8자리 반올림 상대 잔차 ≈ 1e-16; Kraken AssetPairs lot_decimals = 8, 2026-09-24 조회) → 최단 표기 ∧ 상대 잔차 ≤ 2^-40(2^13 항 합산 오차 한계)일 때만 half-even 8자리. 사전 점검(허용치 2^-44 때) 양자화 BTC 24,701 · SOL 26,197 · XRP 50,569 · ETH 26,011, 거부 ETH 1행(잠금 창 안, 상대 잔차 ≈ 1e-13) — 2^-40으로 넓힌 뒤 ETH 재점검은 미실행(적재 때 확인).
- Kraken BNBUSD 제외(원천 시간 역행 2026-01-24T03:39Z → 2025-04-22T14:01Z, Kraken FINAL 셀 아님, BNB H1 = Binance).
- 원천 결함 목록 `config/v3/lake_source_defects.toml`: XRP 2023-11-30T12:35Z `volume` 91,695.7이 거래대금/가격 ≈ 331,840과 불일치 → 그 행만 제외(GAP). 목록 밖 위반은 job 거부 유지.
- 봉 규칙: GAP 1분 이상 파생봉 = 미확정(D1·W1·MO1은 `# unverified initial`, Binance 결측 실측 뒤 결정) · 상장 첫 봉 미확정(30% T41에서) · NO_TRADE 확정 시점 = 호출자(80% barrier 조건).
- 레이크 파티션 = UTC 월(연 파일 없음) — ARCH §3-2 f행·§10-5 문구를 계약에 맞춤. 카탈로그 경로 = 세대 파일 + `CURRENT`(Windows는 열린 DuckDB 위 rename 불가) — ARCH r행·정책 갱신.

## 실행한 검증
- ⑤ 해당 테스트(작업자별 1회): crypto-data `8 + 5 + 3 passed` · crypto-store `--test lake` `51 passed` · `--test holdout` `7 passed` · `--test retention` `42 passed` · crypto-runtime `--test lake_cli` `2 passed` · `--test maintain_plan` `19 passed` · Python 영향 `47 passed` · arrow_compat `4 passed` · Kraken 허용치 변경 `2 passed`.
- ⑦ 회귀 1회(09-25 00:1x KST): `cargo fmt --check` exit 0 · `cargo clippy --locked --all-targets -D warnings` exit 0 · `cargo test --locked` 27개 묶음 합계 `222 passed, 0 failed` · `pytest python/tests` `107 passed in 11.78s`. Arm A 회귀는 Arm A 코드 변경 0이라 실행 안 함.
- `crypto-runtime maintain --plan` → `unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0 overrides=4 exempt=4 unattributed_bytes=61094135445`.
- 안전 트립와이어 `no_private_capability` `7 passed`(W3-B 근거 문자열의 주문 라이브러리 이름 제거 뒤) · `arch_deps` `18 passed` · `arch_kernel_purity` `15 passed`.

## 검수 판정(1회)
- 외부 muse(룩어헤드·holdout): F1 S0 채택(정정본이 원본과 같은 available_at → 과거 재생 덮어씀) → staging revision 0만 + revision별 available_at 엄격 증가(ingest·verify) · F2 S0 채택(PIT 같은 available_at 허용) → 엄격 증가 · F3 S3 문서(coverage 메타데이터). holdout 로더 대응·경계·해시 결정성 이상 없음.
- code-reviewer(봉·PIT): S0 0 · S2 F1·F2·F3·F5 반영, F4 보류(결측 실측 뒤) · S3 F10·F11·F12 반영, 나머지 기록.
- code-reviewer(저장): S0 0 · L-01(= muse F1)·L-02·L-03·L-04·L-16·L-06 일부 반영 · L-05(reader 5년 1회 읽기 약 2 GB 피크, 첫 소비자 I23 전 필수) · L-07~L-15·L-17(ARCH 문구로 해소)·L-18·L-20 기록 · L-19 기각(0행 job도 원천 계보 기록).

## 남은 위험
- **적재 미완**: 6 + 4 시리즈 남음(메모리 부족 중단, 재개 대기). `_download` 캐시 파일은 2026-09-27 12:4x UTC 이후 정비가 회수 → 그 전에 적재하거나 다시 받음. `.partial-…SOL…` staging 1개와 W3-B 표본 job 2개가 staging에 남음(재실행 때 덮어씀 / 3일 뒤 회수).
- reader 메모리(L-05) · `BarAggregator` 무한 보관(F8) — 런타임·지도 소비 전 상한 필요.
- holdout T123 "부팅 실패"는 아직 부팅 경로 없음(I32/I34에서 연결). open 사건 kind 없음 → FINAL 읽기는 전부 거부.
- ETH/SOL/XRP 2019-09~2021-06 perp(HF1 FINAL 셀)·BTC perp 2021-08 이전은 로컬·승인 다운로드 범위 밖 — coverage에 미수집으로 표시될 것.
- rust/target Z11: 증분 캐시 3.79 GB 삭제로 8.53 → 약 4.7 GB. dev 프로필 `incremental = false`는 의존 재빌드 여부 미확인이라 보류(이번 세션 빌드는 `CARGO_INCREMENTAL=0`).
- C: 여유 09-24 오후 230.7 GB → 09-25 00:24 206 GB, 크립토 폴더 증가 아님(원인 미확인).
- 이 호스트 여유 메모리 1.4~1.8 GB — 긴 적재·빌드는 하네스가 중단시킬 수 있음.
