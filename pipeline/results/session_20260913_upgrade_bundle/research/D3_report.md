# D3 — 데스크 단일 리프레셔 · 요청 경로 무계산 + 빈 판 3개 배선 + 고래 응답 41 MB 절단

베이스 `56357209` · 작업 트리 `C:/pt/wt_d2` · 커밋 없음 · pytest 미실행(봇 가동 중 금지)

## [설계]

대표님 지시 그대로다: **조립은 백그라운드가 미리 하고, 화면은 데이터를 불러오기만 한다.**
그리고 "고래 변동은 브리핑에 있는데 왜 없다고 하냐" — 관찰 화면이 **다른 원장**을 보고 있었다.

1. **단일 리프레셔 스레드 1개**(`desk-refresher`, 병렬 0). 한 바퀴 = 상태 → 심볼 순차
   (BTC→ETH→SOL→XRP→BNB, 각 core → deep → ai, 심볼 사이 2 s 양보) → `/api/context` →
   자동매매 read model 8종 → 수요 등록분(TF 전환 등). 한 바퀴 뒤 30 s 휴식(새 수요가 오면 즉시 깨움).
   D2 의 부팅 예열(`_boot_warmup`/`start_boot_warmup`)은 이 리프레셔의 **첫 바퀴**로 흡수했다 —
   예열이 "한 번"이라 TTL 만료 뒤 다시 콜드로 떨어지던 구멍도 상시 바퀴가 덮는다.
2. **요청 핸들러는 계산하지 않는다.** publish 된 payload 조회 + `cache_age_s` 부착만.
   없으면 즉시 `200 {"available":false,"warming":true,"cache_age_s":null,"reason":…}`.
   `?sections=all` 은 캐시된 core·deep **두 판의 합치기만** 한다(재계산 0).
3. **증거 아카이브도 요청 경로 밖으로**. 리프레셔가 조립할 때 기록하되 **직전 바퀴 이후 화면이
   실제로 받아간 판만**(5심볼 매 바퀴 기록하면 관찰 1행 ≈ 1 MB 라 쓰기 5배). 서빙은
   `_json(..., captured=True)` 로 재기록하지 않고, warming 응답은 이 화면의 증거가 아니므로 아예
   기록하지 않는다. 기록을 건너뛴 판은 직전 head 의 ready 해석을 그대로 싣는다(`56357209` 계약을
   `_capture_desk_response(skip_reason=…)` 한 곳에서 재사용 — scope 계산 SSOT 를 복제하지 않는다).
4. **LLM 판독**(`/api/observe/ai`)은 요청 경로에서 모델을 부르지 않는다. `direction_ai` 는 입력
   digest 로 durable store 를 먼저 뒤지므로 증거가 같으면 재호출 0이고, 증거가 바뀐 경우의
   생성(최대 90 s)만 리프레셔 스레드에서 일어난다. 판당 재생성 하한 300 s.
5. **고래 판의 원장을 바로잡았다.** 관찰 화면은 `source_availability` 의 `whale_entity_count`·
   `exchange_whale_ratio` 를 찾고 있었는데 그 두 메트릭은 저장소에 **시리즈 0개**다(수집기가 없다).
   대표님이 브리핑에서 보시는 고래 수치는 **Hyperliquid 공개 지갑 코호트**에서 온다 — 그 원장을
   `observe_deep_sections` 의 새 `whales` 섹션이 직접 인용한다(브리핑 '고래' 탭과 같은 리더 함수).
6. **고래 응답 41.4 MB 절단.** `/api/hyperliquid/cohort` 가 이력 조인 전량(capture 924회 ×
   자산 155종 = 85,445행)을 실었다. `?asset=` 은 **SQL 로** 좁히고 `?history_limit=` 은 최근 N점만
   남긴다(0 = 조인 자체를 돌리지 않고 rows 만). 프론트는 선택 자산만 요청한다.
7. **폴백 1갈래**: 리프레셔 스레드가 **없는** 프로세스(`serve()` 없이 핸들러만 세우는 라우트 계약
   하네스)에서만 직접 조립한다. 데스크 런타임에는 이 갈래가 없다.

## [변경 파일:함수]

| 파일 | 함수·지점 | 내용 |
|---|---|---|
| `scripts/ops/crypto_desk.py` | `_capture_desk_response` | `skip_reason=` — scope SSOT 를 재사용해 `capture_skipped` 로 반환 |
| | `_cache_peek` (신규) | producer 를 돌리지도 락을 잡지도 않는 캐시 조회 |
| | `_PRERENDER`/`_PRERENDER_SERVED`/`_REFRESH_EXTRA` + `_prerender_publish`/`_prerender_get`/`_prerender_demand`/`_prerender_capture`/`_warming`/`_prerender_or_build` (신규) | 응답 캐시·수요 등록·warming 즉답 |
| | `_build_observe_core`/`_build_observe_deep`/`_build_observe_ai`/`_build_context`/`_build_status` (신규) | 구 핸들러 본문을 그대로 옮긴 조립 함수(계측 phases 유지) |
| | `_refresh_observe_ai`/`_refresh_extras`/`_refresh_cycle`/`_refresher_loop`/`start_refresher` (신규) | 단일 리프레셔 |
| | `_boot_warmup`/`start_boot_warmup`/`_warm_observe`/`_observe_warming`/`_WARMUP_OBSERVE_STARTED` (삭제) | 리프레셔 첫 바퀴로 흡수 |
| | `DeskHandler._json` | `captured=True` 면 아카이브 재기록 생략 |
| | `_serve_get` — `/api/observe`·`/api/observe/ai`·`/api/context`·`/api/status` | 캐시 조회만 |
| | `_serve_get` — `/api/hyperliquid/cohort` | `startswith` + `?asset=`·`?history_limit=` 파싱, 이력 캐시 키 분리 |
| | `serve()` | `start_boot_warmup()` → `start_refresher()` |
| `dashboard/crypto_reader.py` | `_read_hyperliquid_history` | `asset`(SQL 필터)·`limit`(최근 N점) · `limit=0` 이면 조인 생략(COUNT 만) · `history_total`/`history_truncated` 표기 |
| | `CryptoReader.hyperliquid_history` | `asset`/`limit` 전달(인자 없이 부르면 종전 전량 — 기존 소비자 계약 불변) |
| `scripts/ops/desk_data.py` | `whale_cohort_read_model` (신규) | 심볼 자산의 코호트 행 + 24 h 이력(≤120점) + 관측시각·수집률 |
| | `_observe_deep_sections_uncached` · `observe_deep_sections` 실패 폴백 | `whales` 섹션 추가(같은 cutoff) |
| | `CHART_TFS` (신규 공개 상수) | TF 정규화 SSOT — 데스크 캐시 key 가 같은 집합을 쓴다 |
| | `_liquidation_estimate_read_model_uncached` | payload 에 `provider`·`unit`·`policy_version` 추가(봇 상수 인용) |
| `scripts/ops/desk/shell.html` | `renderSourceEvidence` | 자체 추정 격자 행을 `liquidation_estimate.heatmap` 으로 세움 · `group()` 에 "원천 미수집" 분기 · 판 분리(고래 = 코호트 / 계정 = LSR) |
| | `whaleCohortSection` (신규) · `lastWatchWhales` · `mergeWatchDeep` | 고래 판 렌더 + core 폴링이 덮지 않게 병합 |
| | `loadWhaleHistory` (신규) · `renderWhaleExplorer` · 브리핑 sources | 이력은 선택 자산만 요청 |
| | `setSourceHeatmap` · `fillWatch`(chart-note) · `renderWatchAi` | 자체 추정 id 선택 허용 · `cache_age_s` 표시 · warming `reason` 표시 |
| `scripts/ops/desk/opportunity.js` | `loadBrief` | 코호트는 `?history_limit=0`(rows 만) |

## [측정 표 전/후]

### 1) 임시 포트 데스크(9113, 리프레셔+핸들러만 · 수집기·알림·LLM 스케줄러 미기동)
라이브 store 는 **읽기 전용 2경로만** 연결했다(`hyperliquid_observations` = `mode=ro` 직독,
`liquidation_estimates` = `read_only=True` 스토어). 쓰기 경로 없음. 라이브 데스크(:9103)·봇 무접촉
— 종료 후 `9103: 200` 확인.

(a) 기동 직후 첫 화면 — 전부 `200`, 전부 `warming`(상태는 peek 즉답)

| 엔드포인트 | HTTP | 첫 요청 | 바디 |
|---|---|---|---|
| `/api/status` | 200 | 47 ms | 448 B |
| `/api/context` | 200 | 15 ms | 209 B |
| `/api/observe …core` | 200 | 0 ms | 258 B |
| `/api/observe …deep` | 200 | 110 ms | 254 B |
| `/api/observe/ai` | 200 | 218 ms | 234 B |

첫 묶음 완료 = 기동 후 **0.39 s**. **전(HEAD): 콜드 `/api/observe` 14~90 s → 클라이언트 20 s
타임아웃 → 빈 화면.** 이번 프로브에서는 그 경로가 한 번도 재현되지 않았다.

(b) 첫 바퀴 완료 후 엔드포인트별 20회 연속

| 엔드포인트 | p50 | p99 | max | 바디 |
|---|---|---|---|---|
| `/api/status` | 0.0 ms | 16 ms | 16 ms | 379 B |
| `/api/context` | 0.0 ms | 31 ms | 31 ms | 6,107 B |
| `/api/observe …core` | 0.0 ms | 31 ms | 31 ms | 81,333 B |
| `/api/observe …deep` | 0.0 ms | 16 ms | 16 ms | 124,871 B |
| `/api/observe/ai` | 0.0 ms | 16 ms | 16 ms | 715 B |

(0/16/31 ms 는 Windows 시계 해상도(15.6 ms) 격자다 — "한 틱 이하"로 읽는다.)

(c) 리프레셔 한 바퀴: **pass 1 = 52.4 s**, 이후 바퀴 **11~19 s**(휴식 30 s 제외).
한 바퀴 단계별(부팅 로그 인용, 정상 바퀴): `status=0.17s · observe:BTC=1.81s · deep:BTC=0.06s ·
observe:ETH=2.06s · observe:SOL=2.7s · observe:XRP=2.41s · observe:BNB=1.27s · context=0.02s`
+ 심볼 간 양보 2 s × 4. pass 1 의 큰 항목은 `direction_panel`(BTC 2.78 s)·`ai:*`(심볼당 3.4~4.1 s,
증거 digest 가 같아지면 이후 바퀴는 0.0 s).

(d) `/api/hyperliquid/cohort` — 응답 크기·시간 (HTTP 실측)

| 호출 | 이력 행 | 크기 | 시간 |
|---|---|---|---|
| **전(HEAD) 전량** (reader 직측정) | 85,445 | **41.405 MB** | 읽기 1.9~2.3 s |
| 후 · 상한 20,000 | 20,000 | 9.804 MB | 3.39 s |
| 후 · 기본 2,000 | 2,000 | 1.095 MB | 2.50 s |
| **후 · `?asset=BTC&history_limit=2000`** (탐색기 경로) | 925 | **0.607 MB** | **0.16~0.50 s** |
| **후 · `?history_limit=0`** (브리핑 첫 페인트) | 0 | **0.134 MB** | **0.07 s** |

첫 페인트 −99.7 %, 자산 선택 −98.5 %. 목표 500 KB 는 자산 경로에서 **0.607 MB 로 14 % 초과**한다
(BTC 저장 capture 925회 전체를 싣기 때문 — 탐색기의 '전체' 버튼이 그 범위다). 더 줄이려면 구간
버튼별 limit 을 보내면 되는데, 구간 전환마다 재요청이 되므로 이번엔 넣지 않았다(남은 위험 3).

### 2) 판 3개(+1) — 라이브 payload 로 렌더 전/후
payload 출처: 워크트리 코드 + 라이브 `source_availability`·`liquidation_estimates`·
`hyperliquid_observations` 를 `mode=ro`(+`immutable=1`) 로만 읽어 추출. 렌더는 node vm 하니스
(shell.html 의 `renderSourceEvidence`/`drawSourceHeatmap` 원본 실행) + 임시 데스크 브라우저 확인.

실측 근거 — 라이브 시리즈 수: `liquidation_estimate_v1` 2,269개(**전부 투영 제외**) ·
`liquidation_heatmap_model1` 0 · `top_account_long_short_ratio` 0 · `top_position_long_short_ratio` 5 ·
`global_account_long_short_ratio` 5 · `whale_entity_count`·`exchange_whale_ratio`·`exchange_netflow`·
`exchange_reserve`·`circulating_supply`·`total_supply`·`new_supply` 각 **0**.

| 판 | 전(HEAD) | 후(D3) |
|---|---|---|
| 추정 청산 분포 | 캔버스 자체가 없음 · "이 기간의 저장 표본이 없습니다" · `fillRect` **0회** | 캔버스 렌더 · `fillRect` **216회**(배경 1 + 칸 215) · 라벨 "자체 추정 · auto_trade · BTCUSDT · scan_tick · liquidation_estimate_v2 · quote_notional_usdt" · 범례 0~3,797,440 |
| 거래소·공급 변화 | "이 기간의 저장 표본이 없습니다"(거짓 — 기간 문제가 아니다) | "거래소 순유입 · 거래소 보유량 · 유통 공급량 · 총 공급량 · 신규 공급량 — **원천 미수집(수집기 없음) — R1 연구 항목**" |
| 고래·계정 변화 | 섹션 자체가 비어 있음(존재하지 않는 메트릭 3개를 찾고 있었음) | **공개 지갑 코호트**: 엔티티 18 · 롱 엔티티 67% · 롱 명목 33% · 순명목 −121,721,111 USD · 롱/숏 116.7 M / 238.4 M · 상위1 42% · 순명목 24시간 스파크라인 89점 · 출처/관측시각/수집률 100% |
| (신설) 계정 포지션 편향 | — | `global_account_long_short_ratio` + `top_position_long_short_ratio` 스파크라인 2개(저장소 실명으로 정정) |

### 3) 정적 검증
- `py_compile` — `crypto_desk.py` · `desk_data.py` · `crypto_reader.py` 통과.
- `node --check` — `opportunity.js` · shell.html 의 `<script>` 본문(367 KB) 통과.
- shell.html 계약 문자열 보존 확인: `heatmapMetrics` 배열 · `heatOrigin` · `heatLabel` ·
  `liquidation_estimate_v1:'자체 추정 청산 분포'` · `liquidationEstimateNote` ·
  `renderSourceEvidence(j.source_evidence,j.symbol,j.liquidation_estimate)`(고래 payload 는 인자를
  늘리지 않고 모듈 변수로 넘겨 이 계약을 지켰다).

## [남은 위험]

1. **회귀 미실행(S1 후보)** — 봇 가동 중 pytest 금지라 `tests/test_desk_route_contract.py`·
   `test_desk_status_liveness.py`·`test_crypto_desk.py` 를 돌리지 못했다. 계약을 코드로 대조해
   맞췄지만(폴백 갈래·`universe`·`data_reason`·UI 문자열·`hyperliquid_cohort` 라우트),
   **봇 정지 창에서 전체 회귀 1회 필요**.
2. **라이브 한 바퀴 길이** — 이 프로브의 `source_evidence` 는 워크트리에 store 가 없어 비었다.
   라이브에서는 deep 이 심볼당 ~3.7 s 이므로 한 바퀴가 1분 전후로 늘 수 있다. 화면이 비지는
   않지만 관찰 신선도는 12 s 폴링이 아니라 **바퀴 주기**로 떨어진다. 더 자주가 필요하면
   `_REFRESH_IDLE_SECONDS`(30 s)·심볼 간 양보(2 s)가 다이얼이다. 지금은 봇 디스크 레인 보호 우선.
3. **고래 이력 0.607 MB** — 목표 500 KB 초과(위 (d)). 구간 버튼별 limit 을 보내면 7일 기준
   ~0.2 MB 로 내려가는데, 구간 전환마다 재요청이 생겨 이번 범위에 넣지 않았다.
4. **TF 전환 첫 요청 1회 warming** — 첫 화면 TF(15m) 밖은 수요 등록 후 다음 바퀴에 채워진다
   (요청 즉시 리프레셔를 깨우므로 대기 = 진행 중 단계의 잔여 시간).
5. **`/api/hyperliquid/history` 라우트는 그대로** — 여전히 전량(41 MB)을 낼 수 있다. UI 소비자가
   없어 이번 범위에 넣지 않았다(기존 계약 유지). 필요하면 같은 두 인자를 붙이면 된다.
6. **S3(기록만)** — ① 자체 추정 격자는 x축이 1열(결정 순간 1개)이라 칸이 판 전체 너비로 늘어난다.
   축 라벨 양끝이 같은 시각이라 오독 위험은 낮지만, 열이 늘면 자연히 해소된다. ② '계정 포지션
   편향' 판의 "최근 360개 관측으로 제한" 문구는 서버 상한이 120(`_SOURCE_HISTORY_ROWS`)으로
   내려간 뒤 갱신되지 않은 stale 라벨이다. 둘 다 이번 지시 범위 밖이라 손대지 않았다.
