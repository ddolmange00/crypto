---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 데이터 수명주기·용량 설계 원문 보존(D-6).

# 데이터 수명주기·용량 설계 (DuckDB·Arrow·Parquet로 저장소 무한 증가 막기)

## 0. 결론

**[긴급 · S0급 운영 위험] 12:09:30 KST 실측 결과 C:와 G: 두 드라이브가 동시에 꽉 찼습니다.**

| 시각(KST) | C: 여유 | G: 여유 | 명령 |
|---|---|---|---|
| 10:18 | 20G | — | df(데이터 렌즈) |
| 11:37 | 15.4GB | — | Get-PSDrive(검증자) |
| 11:44:37 | 15G | — | `df -h /c` |
| 11:58:05 | 11G | — | `df -h /c` |
| 12:02:51 | 8.7G | — | `df -h /c` |
| ~11:48 | 14G | 13G | `df -h` |
| 12:08:21 | **77M** | **73M** | `df -h /c /g` |
| 12:09:30 | **7.5M** | **7.0M** | `df -h /c /g` |

- 저장소 안에서는 원인을 찾지 못했습니다.
  - `find . -path ./data/replay/datasets -prune -o -type f -mmin -30 -size +20M`의 결과는 0건입니다.
  - data/auto_trade_runtime 52G와 rust/target 5.8G는 11:58에 쟀을 때 변동이 없었습니다.
  - runtime WAL mtime은 10:09:42로 멈춰 있습니다.
  - C:/pt의 최신 디렉터리는 _pt_fin 125K, _pt_dar 2.1M, _pt_da 2.1M입니다.
- 가설: 저장소 밖에 있는 프로세스 하나가 C:와 G:에 동시에 쓰고 있습니다(대략 11:44~12:02 사이 약 21GB/h). 확인은 하지 못했습니다. 프로젝트 밖 조사는 규칙상 할 수 없고, 대표님이 대상을 지정해야 합니다(PRINCIPLES §5).
- 영향
  - 가동 중인 Arm A 봇(PID 31784, lead 실측)의 SQLite 쓰기가 SQLITE_FULL로 실패할 수 있습니다. kill 래치가 켜져 있고 포지션이 0이라 매매 위험은 없습니다.
  - Windows와 다른 세션이 불안정해질 수 있습니다.
  - VACUUM INTO나 export 같은 회수 작업은 지금 공간이 없어 불가능합니다.
  - 이 작업(v3 설계)의 착수 전제(DATA-07)가 성립하지 않습니다.
- lead 권고: 이 결과를 즉시 대표님께 보고하십시오. §9의 "저장소 밖 소비원 규명 명령"은 대표님 승인 후 실행해야 합니다. 지금 저장소 안에서 파일을 지워도 2GB/6분 속도라면 수십 분 만에 다시 소진됩니다. 원인 차단이 먼저입니다.

**설계 결론**

v3에는 "데이터가 무한히 커지는 것을 막는" 수치 계약이 없습니다. 보존에 관한 문장은 ARCHITECTURE.md:81 한 줄뿐입니다. 아래 설계는 이 공백을 7개 장치로 메웁니다. 채택한 finding은 DATA-01~15이며, 모든 수치는 `# unverified initial`(가정)입니다.

1. 모든 스트림은 **보존 클래스·일 예산·소비자**를 선언해야 핸들을 만들 수 있습니다(컴파일 타임 강제).
2. **다시 받을 수 있는 원천은 로컬에 원본을 남기지 않습니다.** 받아서 롤업하고 원본은 버리며, 매니페스트에 URL·sha256만 적습니다.
3. 다시 받을 수 없는 원천(L2 diff·bookTicker·자체 수신 시각)은 **롤링 원시 + 사건 슬라이스 + 사전 선언 평가 창**으로만 둡니다.
4. 원장은 **순수 append + 월 세그먼트 회전**으로 운영합니다. 행 삭제는 0이고, 활성 파일 크기는 상한을 둡니다.
5. 레이크 Parquet writer는 **Rust `crypto-store` 하나**입니다. DuckDB·Polars는 읽기 전용입니다.
6. **워터마크 5단계**와 ballast로 디스크가 차기 전에 기록을 단계적으로 줄입니다. 보호·청산 이벤트 commit은 끝까지 지킵니다.
7. 레거시 약 100GB는 **봉인 → COLD → 삭제 후보** 순서로 정리합니다. 삭제는 대표님 승인 사항입니다.

---

## §1 실측 인벤토리

### 1-1 측정 명령과 결과 (모두 읽기 전용)

| 대상 | 명령 | 결과 | 측정 시각 |
|---|---|---|---|
| C:/G: 여유 | `df -h /c /g` | 위 §0 표 | 10:18~12:09 |
| data/auto_trade_runtime | `du -sh` | 52G, 파일 58개 | 11:58 |
| data/replay/runs | `du -sh data/replay/runs/*` | 22G. 이 중 **`replay-cd259c4ab1da71d9` 하나가 22G**(learning 11G, capture_completeness 7.9G, runtime 3.0G, 09-03~09-04 mtime). 나머지 9개 런은 27~119M | 11:50 |
| data/replay_archive | du(렌즈) · ls | 8.0G, 12,618파일, session_20260911 번들 5개 | 렌즈 |
| data/replay/datasets | ls | 데이터셋 14개(각 `daily/klines`·`markPriceKlines` 등 zip), 파일 261,141개, 표본 평균 13.6KB | 렌즈·11:52 |
| research/lab/Kraken_OHLCVT.zip | ls | 7,885,068,519B(09-16) | 11:50 |
| rust/target | du | 5.8G | 11:58 |
| data/backups | ls | `learning_pre_compaction_20260903_135617.sqlite3` 327M | 11:52 |
| direction_feed | ls | 109,088,768B, journal=delete(-journal 파일) | 11:52 |
| logs · pipeline | du(렌즈) | 327M · 464M | 렌즈 |
| .venv-win | 렌즈 | duckdb·polars·pyarrow 없음 | 렌즈 |

### 1-2 대형 SQLite (`sqlite3.connect('file:...?mode=ro')`, PRAGMA만 조회, 11:45)

| 파일 | 크기 | freelist | auto_vacuum | journal | 테이블 수 | 최종 mtime | 보존 코드(실측) |
|---|---|---|---|---|---|---|---|
| runtime.sqlite3 | 23.227GB | **16.425GB (70.7%)** | 0 | wal(WAL 269,538,672B) | 54 | 08:45 / WAL 10:09 | hypothesis_sets 2일(`scenario_store.py:196`) |
| source_availability | 12.465GB | 0 | 0 | wal | 7 | 08:47 | source_raw 7일(`source_availability.py:37`). revisions·receipts는 무기한 |
| ollama_desk_brief | 8.317GB | 0 | 0 | delete | 10 | **09-16 13:23**(생산자 사멸) | 없음 |
| liquidation_estimates | 3.441GB | 0 | 0 | wal | 5 | 09-22 00:35 | `prune` 정의는 있으나(`:790`) **호출자 0**(grep 결과 0건) |
| capture_completeness | 2.804GB | 0 | 0 | wal | 4 | 10:06 | **없음**(`research/learn/capture_completeness.py`에서 prune·retention·DELETE 0건) |
| observation_snapshots | 1.93GB | 1.33GB(렌즈) | — | wal | — | 07:53 | 3일(`observation_snapshots.py:100`). 11:45에 쓰기 잠금으로 조회 실패 |
| scan_dispositions | 0.767GB | 0 | 0 | wal(+50MB) | 3 | 07:53 | 없음 |
| learning | 0.577GB | 0 | 0 | wal | 14 | 09-20 | — |
| hyperliquid_observations | 0.549GB | 0 | 0 | wal | 6 | 10:36(증가 중) | — |
| calibration | 0.544GB | 0 | 0 | wal | 10 | 10:06 | — |
| candle_history | 0.028GB | 0.4% | 0 | wal | 3 | 07:27 | 1m 2일·3m 5일·5m 10일·15m 30일·1h 90일·4h 365일·1d 3년(`horizons.py:228-236`) |

- 저장 코드에서 쓰는 PRAGMA는 `journal_mode=WAL`과 `busy_timeout`뿐입니다. `auto_vacuum`·`journal_size_limit`·`wal_checkpoint` 설정은 0건입니다(grep).
- 결과적으로 행 삭제형 retention만 있고 파일 공간을 돌려받는 경로가 없습니다(runtime의 freelist 70.7%가 그 증거).

### 1-3 무엇이 공간을 먹는가 (저장소 내부)

| 순위 | 항목 | GB | 성격 | 증가율 |
|---|---|---|---|---|
| 1 | runtime.sqlite3 | 23.2 (실데이터 약 6.8) | Arm A 원장 + 가설 페이로드 | freelist가 커서 측정 무의미. 과거 6.2GB/일 사고(`scenario_store.py:190-194`) |
| 2 | replay run cd259c4ab | 22 | 재생 산출(파생) | 정지(09-04) |
| 3 | source_availability | 12.5 | 원시 응답·리비전 | 11.9(09-21 기록)→12.46: 약 0.28GB/일(가정, 선형) |
| 4 | ollama_desk_brief | 8.3 | LLM 브리프, 생산자 사멸 | 0 |
| 5 | replay_archive | 8.0 | 연구 번들 | 0 |
| 6 | Kraken zip | 7.9 | 재취득 가능 원천 | 0 |
| 7 | rust/target | 5.8 | 빌드 산출물 | 빌드할 때마다 증가 |
| 8 | liquidation_estimates | 3.4 | 파생 추정 | 약 355MB/일(렌즈) |
| 9 | capture_completeness | 2.8 | 학습 계측 | 45일 평균 약 62MB/일(가정, 선형) |

- Arm A의 교훈: "보존"이라는 정성 문구만 있고 **예산·강제 주체·도달성 시험**이 없어서 5주 만에 저장소 내부 약 100GB가 쌓였습니다.

---

## §2 원칙

| # | 원칙 | 규칙 | 근거 |
|---|---|---|---|
| P1 | 기록 시스템(SoR)과 파생·캐시를 구분 | 데이터마다 보존 클래스를 하나 부여합니다(아래 표). 파생·캐시는 언제 지워도 재계산으로 복원돼야 하고 백업 대상이 아닙니다 | ARCH:107 "read model은 캐시이고 authoritative history는 원장" |
| P2 | 거래 증거는 행 삭제 0 | 원장은 **월 세그먼트 회전**으로 활성 크기만 줄입니다. 봉인된 세그먼트는 read-only + sha256 + COLD | AGENTS §1 "never edit or delete rows of append-only ledgers" |
| P3 | 재취득 가능 원천은 로컬 원본을 보관하지 않음 | 공개 아카이브(klines·aggTrades·Kraken)는 받아서 롤업·적재하고 원본은 버립니다. 매니페스트에 URL·sha256·크기·source_revision을 남깁니다. 아카이브가 다시 제공되는지는 **미확인**(네트워크 금지로 검증 못 함) | Arm A datasets 261,141파일 |
| P4 | 재취득 불가 원천만 로컬 SoR | L2 diff·bookTicker·자체 `available_at`(수신 시각) = 롤링 원시 + 사건 슬라이스 + EVALUATION_WINDOW | DATA-09·10 |
| P5 | 단일 writer | 레이크 Parquet = `crypto-store`, 원장 = `crypto-runtime` 원장 태스크, 카탈로그 = 재생성 one-shot. DuckDB `COPY`로 레이크에 쓰는 것은 금지 | DATA-11·14 |
| P6 | 예산 먼저 | 첫 바이트를 쓰기 전에 `RetentionPolicy{class, raw_ttl, rollup, budget_bytes_per_day, consumers}`를 선언합니다. 소비자가 0이면 저장하지 않습니다 | DATA-02·05 |
| P7 | 해시는 논리 해시 | 파일 바이트가 아니라, 정렬 키로 정규화한 행 스트림의 sha256을 씁니다. 재압축·병합을 해도 해시가 불변이어야 합니다 | DATA-09 |
| P8 | 불변 파일 + revision | 덮어쓰기를 금지합니다. PIT 접근은 `available_at ≤ decision_at`인 최대 revision만 봅니다 | DATA-11 |
| P9 | 삭제 승인 | 사전 승인된 보존표 안의 자동 TTL은 정책 실행으로 봅니다. 이것도 `RetentionApplied` 사건으로 기록합니다. 표 밖의 삭제(레거시·아카이브)는 건별로 대표님 승인을 받고, 매니페스트를 먼저 기록한 뒤 별도 호출로 실행합니다 | PRINCIPLES §5 |

**보존 클래스 (crypto-domain enum 제안)**

| 클래스 | 뜻 | 삭제 | 백업 |
|---|---|---|---|
| `SOR_PERMANENT` | 원장 이벤트·체결·보호·holdout·매니페스트 | 금지 | 필수 |
| `ROLLUP_PERMANENT` | 1m 요약·일/월 퍼널 집계 | 금지 | 필수 |
| `RAW_ROLLING(n)` | 재취득 불가 원시 | TTL, 롤업 검증 뒤에만 | 선택 |
| `EVENT_SLICE` | 사건 전후 원시 | 체결 슬라이스는 영구, 그 외 90일 | 영구분만 |
| `EVALUATION_WINDOW` | 사전 선언한 forward 창의 원시 전량 | M 판정 + 90일까지 금지, 이후 강등하고 사건으로 기록 | 필수 |
| `DERIVED_REBUILDABLE` | 파생 TF 봉·체크포인트(세그먼트 경계분 제외)·Parquet 사본 | 언제든 가능 | 불필요 |
| `EPHEMERAL` | read model·로그·스테이징 | TTL(시간~일) | 불필요 |
| `BUILD_ARTIFACT` | rust/target·pytest basetemp | 관측만 | 불필요 |

---

## §3 저장 계층 (ARCH §3 보강안)

### 3-1 HOT: 메모리 링 버퍼 (`crypto-data`/`crypto-runtime`)

| 버퍼 | 심볼당 용량(가정) | 근거·비고 |
|---|---|---|
| 1m 봉 | 10,080(7일) | Arm A 1m은 2일(`horizons.py:229`). v3는 15m/5m 발화 창을 넉넉히 잡음 |
| 3m / 5m / 15m / 30m | 8,640 / 8,640 / 8,640 / 4,320 | 각각 18일·30일·90일·90일 |
| 1h / 4h | 8,760(1년) / 4,380(2년) | 지도 스윙 클러스터 |
| 1d / 1w / MO1 | 3,650 / 전량(~520) / 전량(~120) | 지도 |
| 호가(L2) | 측면당 1,000레벨 | resync 스냅샷 크기 |
| aggTrades | 최근 1시간 | CVD·흡수·큐 모델 |
| bookTicker | 최근 10분 | 호가 타이밍(SCOUT) |
| **총 상한** | 5심볼 합 **≤ 256MB RSS**(가정) | 초과하면 `RESOURCE_DEGRADED`. 링은 체크포인트에 넣지 않고, cold boot 때 레이크와 tape 꼬리로 재구성 |

### 3-2 LAKE: Parquet + ZSTD (`crypto-store` 단일 writer)

| 항목 | 규칙(가정) |
|---|---|
| 경로 | `data/lake/<venue>/<symbol>/<stream>/year=YYYY[/month=MM[/day=DD]]/part-<gen>-<seq>.parquet`. 입도는 스트림마다 다름(§4). 작은 스트림은 `year=`까지만 |
| 라이브 tape 경로 | `data/lake/_live/<stream>/<symbol>/<date>/<HH>.arrows`(Arrow IPC stream, append, N초마다 fsync). 시간 마감 때 봉인하고 Parquet 시간 세그먼트로 변환한 뒤 `_live`에서 제거 |
| 스키마 | `crypto-domain`의 레이크 스키마 파일 1개가 소유. timestamp = **UTC µs 고정**. 모든 행에 `(available_at, venue_seq, ingest_seq, source_revision)` |
| 무손실 정규화 | venue 필드(예: depth diff의 U/u/pu)를 모두 열로 보존하고 원시 바이트는 저장하지 않음. 시험으로 "재직렬화 = 정준 JSON 필드 동일"을 확인 |
| 압축·레이아웃 | 라이브 봉인은 ZSTD 3, compaction 때 ZSTD 9로 재압축. row group ≤ 128MB(비압축) 또는 1M행. data page 1MB. symbol·side는 dictionary. 시간 열은 page 통계, sorting_columns 메타 선언 |
| 파일 메타(KV) | `schema_version`, `logical_hash`, `source_revision`, `release_bundle_id`, `retention_class` |
| 목표 파일 크기 | 64~512MB. **8MB 미만이면서 봉인 창이 지난 파티션 = compaction 대상.** 연 총량이 64MB 미만인 스트림(봉·펀딩·OI)은 심볼×연 1파일이 예외적으로 허용됨 |
| compaction | union → 정렬 → 논리 해시(시간별 Merkle root) 불변 검증 → `_staging/<job_id>/`에 쓰기 → 원자적 rename → 매니페스트 세대 교체 → 구 파일은 **유예 24h(가정)** 뒤 삭제하고 `RetentionApplied`로 기록 |
| 매니페스트 | `<stream>/<symbol>/manifest.json`(세대 번호, 파일 목록, 논리 해시, gap, capability 시작/종료)을 temp+rename으로 원자적 교체. 교체 이력은 `_manifest_log.jsonl`(append)에 |
| PIT | 같은 `(series_id, open_time)`에 여러 revision이 공존할 수 있음. 라이브 기간의 재생 입력은 **그 기간의 Tape만** 씀. 공식 백필은 별도 source_revision으로 두고 `available_at` = 실제 적재 시각(DATA-11 ⑦) |

### 3-3 LEDGER: SQLite WAL (`crypto-runtime` 원장 태스크, `crypto-store` IO)

| 항목 | 규칙 |
|---|---|
| 파일 | `data/runtime_v3/ledger/ledger-YYYYMM.sqlite3`(활성 1개) + 봉인 세그먼트 |
| 내용 | ARCH:107의 durable 전이만 담음(순수 append). **활성 카드·캠페인·예약은 update-in-place 테이블을 두지 않고**, 이벤트와 체크포인트로 재구성하는 메모리 projection으로 둠. 그러면 freelist가 사실상 0 |
| 제외 | 체크포인트 본문(별도 파일) · holdout(git JSONL) · 퍼널/trace(레이크) · 원시 능력 진동(Tape에서 재계산) |
| 행 크기 | 페이로드 **≤ 16KB**(가정). 초과하면 content-addressed 파일에 쓰고 원장에는 digest만 기록 |
| writer | 단일 태스크 + 우선순위 레인. **P0** = Protection·Exit·OrderIntent, **P1** = Fill·Order, **P2** = Card·Level·Scenario revision, **P3** = checkpoint 포인터·능력 사건·RetentionApplied. 1 commit ≤ 256행 또는 1MB(가정). P0는 대기열 맨 앞에 넣음 |
| PRAGMA(생성 시) | `journal_mode=WAL`, `synchronous=FULL`(INTENT_DURABLE), `auto_vacuum=INCREMENTAL`, `wal_autocheckpoint=1000`, `journal_size_limit=67108864` |
| 정비 | 1H 마감 직후 `wal_checkpoint(RESTART)` 실행. WAL > 256MB이거나 체크포인트 연속 실패가 10분을 넘으면 `STORAGE=DEGRADED`. 파일 재작성은 `VACUUM INTO`만 사용 |
| 월 회전 | UTC 월 경계에서 ① Checkpoint ② 새 세그먼트에 `SegmentOpened{prev_sha256, carry_checkpoint_digest}` 기록 ③ 구 세그먼트에 `SegmentSealed` 기록 → `wal_checkpoint(TRUNCATE)` → journal=DELETE → read-only 속성 → sha256을 `ledger/_segments.json`(해시 체인)에 기록 ④ Parquet 사본(`data/lake/ledger/year=/month=/`, `DERIVED_REBUILDABLE`, DuckDB 분석용) ⑤ COLD 복사 |
| 활성 크기 상한 | 세그먼트 1GB이면 경보(가정). 예상 규모는 월 수십~수백 MB(§4) |
| 리더 | runtime(writer)과 오프라인 감사 도구(ro)만. **surface는 원장을 열지 않고** runtime이 내보내는 read model만 읽음(DATA-04) |
| 보호 평가 | commit 지연 동안에는 **기존 stop이 유효**. write-ahead가 지연되면 `ProtectionState=degraded`로 표시(DATA-01 ③) |

### 3-4 CHECKPOINT (원장 밖)

| 항목 | 규칙(가정) |
|---|---|
| 위치 | `data/runtime_v3/checkpoints/<sha256>.arrow.zst`. 원장 트랜잭션 밖에서 쓰고 fsync. 원장에는 `(seq, digest, path, bytes)` 포인터 1행 |
| 내용 | 도메인 상태만(LevelBook·ScenarioBook·캠페인·예약·보호·능력 상태·스트림별 watermark/venue_seq). 시장 링 버퍼는 제외 |
| 주기 | 1H 마감 · 캠페인 수명 전이 · 정상 종료 |
| 크기 상한 | ≤ 8MB. 초과하면 경보(Arm A 가설 행 3MB 비대화의 재발 탐지) |
| 보존 | 최근 48개 + 일 1개 × 30일 + **세그먼트 경계분은 영구** |

### 3-5 CATALOG: DuckDB

| 항목 | 규칙 |
|---|---|
| 역할 | 매니페스트 위의 **VIEW만** 둠. 물질화 테이블 금지. 판단 코드(Rust)는 읽지 않음 |
| 파일 | `data/lake/_catalog.duckdb`는 `crypto_etl catalog rebuild` one-shot이 temp 파일에 만들고 원자적 rename. 리더는 `read_only=True`로 열고 짧게 씀. 기본 경로는 세션별 in-memory VIEW(매니페스트에서 생성)로 잠금 충돌 0 |
| 산출 | 연구 산출물은 `pipeline/results/session_*`에 둠. 레이크 경로에 쓰기 금지 |

### 3-6 ARCHIVE (COLD)

| 대상 | 주기(가정) | 보존 개수 |
|---|---|---|
| 봉인 원장 세그먼트 | 봉인 즉시 | 전량 |
| 활성 원장 | 매일 `VACUUM INTO` 뒤 복사 | 7개 |
| 레이크 SOR·ROLLUP·EVAL·영구 슬라이스 | 주 1회 증분(매니페스트 기준) | 전량 |
| holdout JSONL | git push | git 이력 |

- **COLD 매체는 미정입니다.** G:는 400G 중 12:09에 7.0M 여유라 사용할 수 없습니다. 외장 드라이브나 NAS 확보는 대표님 결정 사항입니다(OWN-G 제안).

---

## §4 스트림별 보존·예산 표 (초기값 모두 가정, I22-b 기록기를 24h 가동한 실측으로 교체)

| 스트림 | 원천/파생 | 형식·파티션 | 활성 보존 | 다운샘플·요약 | 장기 보존 | 일 용량(5심볼, 가정) | 소유 | 소비자 |
|---|---|---|---|---|---|---|---|---|
| 1m 봉(Binance·Kraken) | 원천(재취득 가능) | Parquet, 심볼×연 | 영구 | — | ROLLUP_PERMANENT급 | <1MB | crypto-data→store | map·scenario·재생 |
| 파생 TF 봉 3m~MO1 | 파생 | Parquet, series_id별 심볼×연 | 재생성 가능 | — | DERIVED_REBUILDABLE | <1MB | crypto-data | map |
| aggTrades(과거 아카이브) | 원천(재취득 가능, 미확인) | 받아서 롤업하고 원본 버림 | 원본 0 | 1m: taker buy/sell·count·최대 print·CVD | 롤업 영구 + 층화 표본일(월 2일 + 사건일, 총 ≤ 3GB) | 롤업 <1MB | crypto_etl(다운로드) → store(롤업) | R05·H2 연구 |
| aggTrades(라이브 REST, 수신 시각 포함) | 원천(재취득 불가: available_at) | Parquet, 심볼×일 | RAW_ROLLING 30일 | 1m 롤업 | 영구 롤업 + 사건 ±30분 | 50~400MB | crypto-data | 큐 모델·CVD·SCOUT |
| L2 depth@100ms diff | 원천(재취득 불가) | Arrow IPC 시간 → Parquet 시간 세그먼트 → 일 compaction | RAW_ROLLING 7일 | 1초 top-20 스냅샷 30일, 1m OFI·스프레드·깊이 불균형 롤업 영구 | 사건 ±15분 | **0.5~4GB(지배항, 미측정)** | crypto-data | 3-arm 큐 모델·미세구조 |
| L2 REST 스냅샷(resync) | 원천 | Parquet, 심볼×일 | 30일 | — | 사건 슬라이스에 포함 | <50MB | crypto-data | resync 검증 |
| bookTicker | 원천(재취득 불가) | Parquet, 심볼×일 | 원시 7일 → 1초 다운샘플 30일 | 1초 | 사건 슬라이스 | 원시 100~500MB, 1초 약 15MB | crypto-data | 호가 타이밍 |
| markPrice·index(REST, WS 프레임 0) | 원천 | Parquet, 심볼×연 | 1초 원시 30일 | 1m | 1m 영구 | <30MB | crypto-data | 보호 평가·청산 k |
| OI · 펀딩 · basis | 원천 | Parquet, 심볼×연 | 영구 | — | 영구 | <5MB | crypto-data | 파생 상태 |
| 청산 프린트(forceOrder) | 원천(이 호스트 WS 배달 여부 미확인) | Parquet, 심볼×월 | 영구 | 1m 집계 | 영구 | <20MB | crypto-data | 파생 증거 |
| 옵션(Deribit BTC/ETH) | 원천 | Parquet, 통화×일 | 원시 7일 | 5분 GEX·핵심 행사가 요약 | 요약 영구 | 원시 20~100MB | crypto-data | R_gex(R06) |
| 거시·이벤트 달력 | 원천 | Parquet, 연 | 영구(revision) | — | 영구 | <1MB | crypto-data | EVENT_WINDOW |
| MapRevision·LevelEvent·TrendRevision | 결정 사건 | 원장 세그먼트 | 영구 | — | SOR | 1~5MB | crypto-map | scenario·재생 |
| ScenarioCreated~Replaced·TriggerObserved | 결정 사건 | 원장 | 영구 | — | SOR | 1~5MB | crypto-scenario | campaign |
| 캠페인·예약·보호·ManageIntent | 결정 사건 | 원장(P0/P1 레인) | 영구 | — | SOR | <1MB | crypto-campaign | shadow |
| 섀도우 주문·체결 | 결정 사건 | 원장 | 영구 | — | SOR | <1MB | crypto-shadow | 회계·I36 |
| CapabilityDegraded/Recovered | 결정 사건 | 원장(평활 상태 전이만) | 영구 | 히스테리시스(READY 복귀 = 연속 정상 60초). WS 불통 스트림은 'REST SSOT'로 고정 선언 | SOR | <0.1MB | crypto-data | 카드 NOT_READY |
| Checkpoint | 파생 | Arrow IPC.zst, content-addressed | 48 + 일 1 × 30일 | — | 세그먼트 경계분 영구 | 24 × ≤8MB = ≤200MB 생성, 정상 상태 총량 ≤ 약 600MB | crypto-runtime | cold boot |
| 퍼널·why-not trace | 파생(run-length) | `data/lake/trace/date=/`, 일 1파일 | 90일 | 일·월 롤업 | 롤업 영구 | 1~10MB | crypto-runtime | I35 why-not·P4 분모 |
| 사건 슬라이스 | 원천 부분집합 | `data/lake/slices/<event_id>/` | 체결 = 영구, 레벨·급변 = 90일 | — | 연 상한 10GB, 초과분은 COLD 전용 | ≤30MB(체결 ≤5건/일 가정) | crypto-runtime | 복기·검수 |
| EVALUATION_WINDOW 원시 | 원천 | 위 L2·bookTicker·aggTrades를 강등 없이 | M 판정 + 90일 | — | 강등을 사건으로 기록 | 0.6~4.5GB(창 기간 동안) | crypto-store | I33 M1·T38 |
| read model | 캐시 | `data/runtime_v3/readmodel/<axis>.arrow`(원자적 덮어쓰기) | 최신 1개 | — | 없음 | 총량 ≤50MB | crypto-runtime→surface | 데스크 |
| LLM outbox(§19) | 결정 보조 기록 | 원장 밖 JSONL, 월 단위 | 영구 | — | SOR(감사) | <1MB | crypto_semantic | T25 |
| 로그 | EPHEMERAL | 파일 회전 | 7일 × 100MB 상한 | — | 없음 | ≤100MB | 전 프로세스 | 운영 |
| holdout 원장 | SOR | git 추적 JSONL + prev_sha256 체인(위치는 PROJECT_LAYOUT 확인 필요, 예: `config/v3/holdout_ledger.jsonl`) | 영구 | — | git | 수 KB | crypto_etl(P0)·runtime(검증만) | T27·I33 |
| 빌드 산출물 | BUILD_ARTIFACT | rust/target(CARGO_TARGET_DIR) | 관측 | — | — | 빌드당 수 GB | — | — |

---

## §5 전체 디스크 예산

### 5-1 프로젝트 데이터 예산 (초기값, 가정)

| 구역 | 상한 | 산식 |
|---|---|---|
| LAKE H1·H2 롤업·거시·옵션 요약 | 10GB | 5년 치 봉·롤업 < 5GB에 표본일 3GB와 여유를 더함 |
| LAKE H3 롤링 원시 | 30GB | L2 7일 × 최대 4GB + bookTicker·aggTrades 롤링 |
| EVALUATION_WINDOW | 25GB | 30일 창 × 0.6~0.8GB/일(중간 가정). 상한을 넘으면 창 길이를 줄임(창 선언 전에 판정) |
| 사건 슬라이스 | 10GB(연 증가 상한) | 1년이 지난 비체결 슬라이스는 COLD 전용 |
| LEDGER(활성 + 로컬 봉인분) + 체크포인트 | 3GB | 활성 세그먼트 ≤ 1GB, 체크포인트 ≤ 0.6GB |
| read model·로그·trace | 2GB | — |
| 정비 스테이징 헤드룸 | 8GB | 최대 compaction 입력 × 1.2 |
| ballast | 2GB | `data/runtime_v3/.reserve` |
| **합계(프로젝트 v3 데이터)** | **90GB** | |
| 별도 관측: rust/target | 15GB 경보 | 대표님 승인 창에서만 정리 |
| 별도 관측: C:/pt | 관측만 | 저장소 밖(PRINCIPLES §5) |
| 레거시 Arm A(처분 전) | 현재 약 100GB | §8 순서로 0을 향해 감축 |

- 착수 조건(I21-b·I22-b): **C: 여유 ≥ 1.5 × 90 = 135GB 그리고 runway ≥ 30일.**
- 12:09 실측 7.5M이므로 **조건 미충족**입니다. COLD 매체를 확보하고 저장소 밖 소비원을 차단하는 것이 선행 조건입니다.
- 절대값 예산보다 `runway = 여유 ÷ 실측 일 증가량`을 1차 지표로 씁니다(DATA-02 ④).

### 5-2 5년 누적 예측 (가정: 롤링분은 정상 상태로 고정, 영구분만 누적)

| 항목 | 저 | 중 | 고 |
|---|---|---|---|
| H1·H2 롤업·봉·펀딩·OI | 1GB | 2GB | 4GB |
| 원장 세그먼트(Parquet 사본 제외) | 1GB | 3GB | 10GB |
| 체결 사건 슬라이스 | 5GB | 20GB | 50GB(연 상한 10GB에 도달) |
| trace 롤업·LLM outbox | 0.2GB | 0.5GB | 1GB |
| **영구 누적(5년)** | **약 7GB** | **약 26GB** | **약 65GB** |
| 롤링·평가 창(정상 상태) | 20GB | 45GB | 55GB |
| **로컬 총량(5년 차)** | **약 27GB** | **약 71GB** | **약 120GB**. 이 경우 1년 초과 슬라이스를 COLD 전용으로 넘겨 90GB 안으로 둠 |

- 비교: Arm A는 5주 만에 저장소 내부 약 100GB였습니다. v3는 **plateau(평탄)**를 목표로 하고, 증가분은 영구 SOR뿐입니다.

---

## §6 강제 장치

### 6-1 디스크 워터마크 (두 축 중 더 심한 쪽 적용)

- 대표님이 제시한 80/85/90/95% 방식은 **프로젝트 예산 사용률 축**에 적용합니다.
- 공유 디스크라서 드라이브 %는 쓸모가 없습니다(지금 99~100%). 그래서 **절대 여유·runway 축**을 따로 둡니다.

| 단계 | 예산 사용률 | 또는 C: 여유 / runway | 자동 동작 | 매매 판단 영향 |
|---|---|---|---|---|
| W0 정상 | < 80% | ≥ 50GB, runway ≥ 30일 | — | 없음 |
| W1 경고 | ≥ 80% | < 50GB 또는 runway < 14일 | 알림. compaction·롤업을 우선하고 정비 창을 당김. 새 EVALUATION_WINDOW 선언 금지 | 없음 |
| W2 P3 차단 | ≥ 85% | runway < 7일 | P3 기록 중지(trace 상세·옵션 원시·bookTicker 원시 → 1초만·디버그). 해당 시간을 `TAPE_INCOMPLETE`로 태그 | 없음(해당 시간 M 판정은 INCONCLUSIVE) |
| W3 P2 차단 | ≥ 90% | < 20GB | L2 diff 원시 중지(1초 top-20만), aggTrades 원시 → 롤업만. 카드에 `STORAGE_DEGRADED`, **SCOUT 금지**(큐 모델 원천 결손) | SCOUT만 금지 |
| W4 보호 전용 | ≥ 95% | < 10GB | 원장 P0/P1 레인과 보호만. **신규 위험 0** | 신규 진입 0, 보호·청산 유지 |
| W5 ENOSPC | — | 쓰기 실패 | ballast 2GB를 삭제해 P0 commit 공간 확보 → 보호 전용 모드 → 경보 | 위와 같음 |

- 부팅 preflight: W3 이상이면 24/7 모드를 거부합니다. 재생 모드는 허용합니다.
- 복귀: 한 단계 아래 조건이 **연속 10분** 유지돼야 복귀합니다(히스테리시스, 가정).

### 6-2 정비 주체

| 작업 | 주체 | 주기·창 | 멱등성 |
|---|---|---|---|
| 라이브 tape 봉인(Arrow → Parquet 시간 세그먼트) | `crypto-runtime` maintenance 태스크(P3 레인) | 매시 마감 + 2분 | job_id = (kind, stream, symbol, hour, input_manifest_gen). 이미 적용된 job은 no-op |
| 일 compaction·롤업·TTL 강등 | 같은 태스크 | 1H 마감 뒤 창, 하루 1회 | staging → 논리 해시 검증 → rename → 매니페스트 세대 교체 → 유예 뒤 삭제. 어느 단계에서 크래시해도 재실행하면 수렴(매니페스트가 진실) |
| 원장 WAL 체크포인트·월 회전 | 원장 writer 태스크 | 1H 마감 / UTC 월 경계 | `SegmentSealed` 존재 여부로 판정 |
| 과거 레이크 적재·compaction | `crypto-store` CLI one-shot(Python이 다운로드·검증 후 호출) | 수동, 승인 | 라이브 시작 watermark 이전 파티션만 씀. 잠금 파일 `data/lake/.writer.lock`(pid + role) |
| 카탈로그 재생성 | `crypto_etl catalog rebuild` | 매니페스트 세대가 바뀔 때 | temp + rename |
| 레지스트리 강제 | `crypto-store` 핸들 생성자 | 컴파일 타임 + 부팅 대조 | 정책 없는 핸들은 생성 불가. 스키마-레지스트리 불일치면 부팅 실패 |

- 원장 writer와 정비는 같은 우선순위 큐를 씁니다. **정비가 P0 쓰기를 막으면 안 됩니다.**

### 6-3 지표·알림 (surface 런타임 건강 축)

- store·stream별 bytes/day와 예산 대비 비율
- 파티션별 파일 수와 8MB 미만 비율
- compaction 지연(가장 오래된 미정비 파티션 나이)
- WAL 크기와 체크포인트 연속 실패 시간
- 원장 P0 commit p50/p99(P4에서 실측해 잠금)
- 체크포인트 크기와 경과 시간
- C: 여유와 runway 일수, 워터마크 단계
- 마지막 정비 시각, `retention_debt`(TTL이 지났는데 아직 안 지운 바이트)
- 텔레그램 경보: W1 이상 진입, 정비 실패 2회 연속, 체크포인트 > 8MB, 원장 행 16KB 초과 거부

---

## §7 DuckDB·Arrow·Parquet·DataFusion 역할 분담

| 도구 | 쓰는 쪽 | 읽는 쪽 | 금지 |
|---|---|---|---|
| **Parquet(Apache)** | `crypto-store`만(라이브 봉인·compaction·과거 적재 CLI) | DataFusion(runtime·재생), DuckDB·Polars·PyArrow(Python 연구) | Python·DuckDB가 레이크에 쓰기 |
| **Arrow IPC** | `crypto-store`(라이브 `_live` tape, 체크포인트, read model 파일) | runtime(복구), surface(read model), `crypto-py`(zero-copy로 Polars에 전달) | 장기 보관 형식으로 쓰기(봉인 뒤에는 Parquet) |
| **DataFusion 55.1**(Cargo 등록 실측) | — | runtime in-process: 재생 조인, 배치 모드, cold boot tape 꼬리 로드 | 판단 경로에서 무한 스캔(파티션 pruning 필수) |
| **DuckDB** | 카탈로그 재생성 one-shot만(VIEW) | Python 연구·보고서·검수, 데스크 로컬 분석(DuckDB-WASM, ARCH:74) | 물질화 테이블, `COPY TO` 레이크, 판단 코드 사용, 긴 read-write 세션 |
| **Polars·PyArrow** | — | Python 통계·보정(R05)·리포트 | 레이크 쓰기 |
| **SQLite** | 원장 writer 태스크 하나 | 오프라인 감사(ro) | surface 직접 접근, 새 SQLite 파일 추가(ARCH 행과 RetentionPolicy 없이) |

**동시성 규칙**

1. 파티션마다 writer는 하나입니다. 라이브 writer와 과거 CLI는 watermark로 시간을 나눕니다.
2. 리더는 **매니페스트 세대 스냅샷**에 나온 파일만 읽습니다. 구 파일은 24h 유예 뒤 삭제하므로 장시간 리더가 깨지지 않습니다.
3. DuckDB 파일은 temp에 만들고 rename합니다. 리더는 `read_only=True`로 엽니다.

**Python 환경**
- `.venv-win`(Arm A)과 분리합니다(예: `python/.venv` + `uv.lock`).
- duckdb·polars·pyarrow 설치는 **대표님 승인 항목(OWN-F 제안)**입니다. 실측상 현재 미설치입니다.

---

## §8 레거시 처분 계획

**공통 순서**
1. 정지를 실측합니다.
2. 매니페스트를 씁니다(경로, 크기, mtime, sha256, 테이블별 PK 최소·최대 시각과 행 수).
3. 기준선 창을 봉인합니다.
4. COLD로 복사하고, 복사본의 sha256이 일치하는지 대조합니다.
5. 삭제 후보는 **대표님 승인 후 별도 호출**로 처리합니다.

기준선 봉인은 의존성 0으로 합니다. Python sqlite3 `ATTACH`로 창 행만 `arm_a_baseline_<store>.sqlite3`에 복사하고, Parquet 변환은 crypto-store가 준비된 뒤에 합니다.

| 파일 | GB | Arm A 증거 가치 | 봉인 범위 | 처분(승인 필요) | 비고 |
|---|---|---|---|---|---|
| runtime.sqlite3 | 23.2(실데이터 약 6.8) | 핵심(효과·시나리오) | 전 테이블 매니페스트 + 기준선 창 | `VACUUM INTO`로 약 6.8GB 사본(대상 공간 필요) → 교체 여부는 대표님 결정 → 원본은 삭제 후보 | 16.4GB 회수 가능. 지금은 여유 0이라 불가 |
| observation_snapshots | 1.93 | 관측(3일 retention으로 계속 소실 중) | 창 전량(현재 최소 2026-09-19T22:53Z) | 봉인 뒤 COLD | **09-18 08:07Z~09-19 22:53Z는 소실, 재구성 불가** |
| hypothesis_sets(runtime 안) | — | 가설 | 창 전량 | 위와 같음 | **09-21 01:05Z 이전은 소실** |
| source_availability | 12.5 | PIT 원천 증거 | 기준선 창의 revisions·receipts + 남은 raw(7일) | COLD → I37 이후 삭제 후보 | 09-18 raw는 09-25 전후 제거 대상(스캔 레인이 도는 경우, 가정) |
| ollama_desk_brief | 8.3 | 낮음(LLM 브리프) | 매니페스트만 | **소유 확인**(데스크 = orca 제어면일 수 있음) → COLD 또는 삭제 | 09-16 이후 생산자 사멸 |
| liquidation_estimates | 3.4 | 낮음(파생 추정) | 창 요약 | 삭제 후보 | prune 호출자 0 |
| capture_completeness | 2.8 | 중(EVID-1, T26) | 창 | COLD → 삭제 후보 | retention 코드 없음 |
| scan_dispositions | 0.77 | **높음(I36 dual-run)** | 전량 | 유지 → COLD | — |
| learning · calibration | 0.58 · 0.54 | 중(R05 입력) | 전량 | 유지 → COLD | research/learn은 S0 구역 |
| hyperliquid_observations | 0.55 | 낮음 | 창 | 삭제 후보 | 증가 중 |
| candle_history | 0.03 | 낮음 | 불필요(가격 원천 = I21 공개 kline) | 유지 | 1m 2일 retention |
| replay run cd259c4ab | 22 | 파생(재생 산출) | 매니페스트 | **삭제 후보 1순위** | 09-04 이후 정지 |
| 기타 replay runs 9개 | 약 0.6 | 파생 | 매니페스트 | 삭제 후보 | — |
| replay_archive | 8.0 | 연구 번들(pipeline/results에서 참조 가능) | 매니페스트 | COLD | 참조 grep 먼저 |
| replay/datasets(261,141파일) | 약 3.5(가정: 표본 평균 13.6KB × 전체 파일 수) | 재취득 가능 원천 | URL·sha256 매니페스트 | crypto-store가 심볼×연 Parquet로 적재 → zip은 COLD 또는 삭제 | small-file 문제 해소 |
| Kraken_OHLCVT.zip | 7.9 | 재취득 가능(미확인) | sha256 | H1 레이크 적재·검증 뒤 COLD | R2 `2144d129` |
| data/backups(09-03) | 0.33 | 대체됨 | 매니페스트 | 삭제 후보 | — |
| direction_feed | 0.11 | 데스크 | — | 소유 확인 | retention 0 |

- 끝 경계: 07:49 재기동부터 10:09(WAL 최종 쓰기)까지는 **'기준선 밖'** 태그를 붙입니다(DATA-08).

---

## §9 현재 디스크 즉시 위험과 권고 조치 (모두 대표님 승인 필요)

**상태(12:09:30):** C: 7.5M, G: 7.0M 여유. 저장소 안에서는 원인이 미발견입니다. 범위: 저장소 파일 중 최근 30분 수정분 >20MB와 주요 디렉터리 du, C:/pt 최신 3개 디렉터리.

**즉시 권고 순서**

1. **저장소 밖 소비원 차단이 최우선입니다.** 대표님이 대상을 지정하면 아래 읽기 전용 명령으로 규명합니다(PowerShell).
   - `Get-Process | Sort-Object WriteTransferCount -Descending | Select -First 15 Name,Id,WriteTransferCount,Path`
     - 가장 빠른 방법입니다. 쓰는 프로세스를 바로 특정합니다.
     - 속성명은 미확인입니다. 대안: `Get-CimInstance Win32_Process | Sort WriteTransferCount -Desc | Select -First 15 Name,ProcessId,WriteTransferCount,CommandLine`
   - `Get-ChildItem C:\,G:\ -Recurse -File -Force -ErrorAction SilentlyContinue | ? { $_.LastWriteTime -gt (Get-Date).AddMinutes(-60) -and $_.Length -gt 500MB } | Select FullName,Length,LastWriteTime`
   - 후보(가설, 미확인): C:와 G:에 동시에 쓰는 복사·백업·동기화 작업, 다른 세션의 cargo target·pytest basetemp, WSL/Docker vhdx 확장, Ollama 모델 pull, 페이지 파일.
2. **Arm A 봇 정지 승인 요청.** `./ctl bot stop` 뒤 `./ctl bot status`로 실측합니다.
   - 이유 ①: PLAN I20 '✅ 정지' 표기와 실제 상태가 다릅니다.
   - 이유 ②: retention이 기준선을 계속 지우고 있습니다(DATA-08).
   - 이유 ③: ENOSPC 상태에서 쓰기 실패가 누적됩니다.
   - 봇은 소비원이 아닙니다(약 1.2GB/일 수준).
3. 공간이 회복되면 삭제 후보 1순위부터 처리합니다. replay run cd259c4ab 22GB, ollama_desk_brief 8.3GB(소유 확인 후), data/backups 0.33GB. 각각 매니페스트를 먼저 쓰고 별도 호출로 삭제합니다.
4. 기준선 창을 봉인합니다(§8, 여유 ≥ 5GB 필요, 가정).
5. runtime `VACUUM INTO`를 실행합니다(대상 여유 ≥ 8GB, 약 16.4GB 회수).
6. PLAN I20을 🟡로 되돌리고 **I20-b 저장 전제 게이트**를 추가합니다.
   - I21-b·I22-b 착수 조건: 여유 ≥ 135GB, runway ≥ 30일, COLD 매체 확보.

- 지금 저장소 안에서 지워도 원인이 멈추지 않으면 수십 분 안에 다시 소진됩니다(2GB/6분 실측 추세). 그래서 1이 3보다 먼저입니다.

---

## §10 검증 시험 (STRATEGY §13에 T43~ 신규 번호로 제안, 번호 미확정)

| 시험 | 내용 | 통과 기준 |
|---|---|---|
| 용량 plateau | 가상 시계로 3일 재생, 모든 스트림 가동 | store별 바이트가 예산 안에서 평탄. `retention_debt`가 1일 이내 |
| 레지스트리 도달성 | 정책 없는 테이블·스트림 추가 | 컴파일 실패. 스키마 불일치면 부팅 실패 |
| 정비 멱등성 | compaction·봉인을 2회 실행 | 매니페스트·논리 해시가 동일하고 2회차는 no-op |
| 크래시 수렴 | staging 쓰기, rename, 매니페스트 교체, 삭제의 각 지점에 kill 주입 | 재실행하면 같은 최종 상태. 고아 staging은 GC |
| 논리 해시 불변 | 시간 세그먼트 → 일 compaction → ZSTD 재압축 | Merkle root 동일, decision hash 동일(T38) |
| PIT revision | 라이브 봉(WS 결손) 뒤에 공식 백필을 별도 revision으로 적재 | 재생은 `available_at ≤ decision_at` revision만 보고, 라이브 decision hash와 일치 |
| 원장 행 상한 | 17KB 페이로드 | 거부되고 digest 경로로 우회 |
| P0 격리 | 체크포인트·대량 revision 쓰기 도중 ADJUST_PROTECTION | P0 commit p99가 예산 안. 지연 중에는 기존 stop 유효·degraded 표시 |
| 능력 진동 | markPrice 재연결 100회 | durable 사건 ≤ 평활 전이 수(히스테리시스) |
| 워터마크 가드 | 가짜 여유 공간 제공자로 W0→W5 | 단계별 차단 순서가 표와 일치. W4에서 신규 위험 0 |
| ENOSPC 주입 | 쓰기 실패 주입 | ballast 해제 → P0 commit 성공 → 보호 전용 모드(T26을 I34로 귀속, DATA-15) |
| 월 회전 | 열린 캠페인을 둔 채 월 경계 통과 | 새 세그먼트에 이월. 해시 체인 연속. 행 삭제 0 |
| 백업 복원 | COLD 세그먼트와 체크포인트 복원 | 해시 체인 검증 → 캠페인·섀도우 주문·예약·보호 대사 일치 |
| holdout 무결 | JSONL 행 변조 | prev_sha256 불일치 탐지 → 부팅 실패 |
| DuckDB 읽기 전용 | 카탈로그를 rw로 열려는 시도, 재생성 중 읽기 | rw 거부. 리더는 구 세대 또는 신 세대 중 하나만 봄 |
| small-file | 8MB 미만 파일이 봉인 창을 지남 | 다음 정비에서 병합 |

### 데이터 플레인 진행률 (대표님 0~100 요청을 이 레인에 적용한 제안)

| % | 도달 조건(증거) | PLAN 단계 |
|---|---|---|
| 0 | 이 설계를 대표님이 승인하고 ARCH §3-1~3-3·§4·§5·§6 문구 반영 | P0 D08 |
| 10 | I20-b 저장 전제 통과(여유·runway·COLD) + 기준선 봉인 매니페스트 + holdout JSONL | P0 |
| 20 | crypto-domain 레이크 스키마(µs UTC) + RetentionPolicy enum·레지스트리 | P1 I22-a |
| 30 | crypto-store Parquet writer + 매니페스트 + 논리 해시 시험 green | P1 |
| 40 | H1 적재(Kraken·Binance klines) + datasets zip 이관 + DuckDB VIEW 읽기 | P1 I21-b |
| 50 | 원장 core 계약(append·16KB·P0 레인·월 회전) + 체크포인트 저장소 시험 green | P1~P3 |
| 60 | capture-only 기록기(depth·bookTicker·aggTrades REST) + EVALUATION_WINDOW 선언 | P1 I22-b(기동은 승인 필요) |
| 70 | 정비 태스크(봉인·compaction·롤업·TTL) + 워터마크 + ballast | P4~P6 I34 |
| 80 | §10 시험 전량 green(plateau·멱등·ENOSPC·복원) | P6 |
| 90 | 기록기 24h 실측으로 §4 가정값 교체·잠금 | P6 |
| 100 | 5일 soak 동안 plateau + 백업·복원 훈련 + 레거시 처분 실행(승인) | P7 I37 |

---

## §11 반영한 finding

| id | 반영 위치 | 채택안 |
|---|---|---|
| DATA-01 S1 | §3-3·§3-4·§10 | 검증자 better_fix(순수 append + projection + 체크포인트를 원장 밖으로 + 우선순위 레인). 3파일 분할은 기각 |
| DATA-02 | §4·§5 | 소비자 열 필수, 평가 창 예외, L2 24h 실측 교체, runway 지표 |
| DATA-03 | §3-3 월 회전·§4 능력 히스테리시스 | 삭제형 봉인 대신 세그먼트 회전 |
| DATA-04 | §3-3 PRAGMA·surface 비접근 | synchronous=FULL |
| DATA-05 | §6-2 | 컴파일 타임 레지스트리 + maintenance 태스크 단일 주체 |
| DATA-06 | §6-1 | 예산 %축과 여유·runway축 병행 + ballast |
| DATA-07 | §0·§9 | 12:09에 여유 0으로 악화된 것을 반영하고 저장소 밖 원인 차단을 선행 |
| DATA-08 | §8 | ATTACH 창 봉인, 소실 구간 명시, 기준선 밖 태그 |
| DATA-09 | §3-2·§4 EVALUATION_WINDOW | Merkle root, 사후 창 선언 금지 |
| DATA-10 | 진행률 60%·§4 | I22-b 기록기(기동 승인), 재취득 불가 스트림 우선 |
| DATA-11 | §3-2 | 불변 파일·revision·입도 표·라이브 기간 재생 = Tape |
| DATA-12 | §4 trace | run-length + 90일 + 롤업 영구 |
| DATA-13 | §3-6·§4 holdout | git JSONL 해시 체인, COLD 매체는 대표님 결정 |
| DATA-14 | §7 | Rust 단일 writer, Python 읽기 전용, OWN-F |
| DATA-15 S3 | §10 ENOSPC | T26·T03의 '→ I01'을 '→ I34'로, PERF-1에 출처 주석 |

**미실행:** pytest·cargo·봇 조작·네트워크·파일 수정은 모두 0건입니다. 대형 DB에 대한 COUNT·스캔도 0건입니다.

**미확인:** 저장소 밖 소비원, 공개 아카이브 재취득 가능 여부, L2·aggTrades 실제 일 용량, forceOrder WS 배달 여부, COLD 매체.

**관련 파일:**
- C:/Users/ddolm/orca/crypto/ARCHITECTURE.md (71-77, 81, 89, 103, 107, 111)
- C:/Users/ddolm/orca/crypto/plan/scenario_first_v3.md (25-36, 103-105, 133)
- C:/Users/ddolm/orca/crypto/PLAN.md (53-54, 68)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/scenario_store.py (190-196)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/source_availability.py (31-37)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/storage/liquidation_estimates.py (790)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/market_data/horizons.py (228-236)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/market_data/sources/binance_streams.py (41-55)
- C:/Users/ddolm/orca/crypto/rust/crypto-store/Cargo.toml