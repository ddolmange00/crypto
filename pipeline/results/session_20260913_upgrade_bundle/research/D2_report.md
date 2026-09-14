# D2 — 데스크 첫 화면 지연 (앱이 빈 화면으로 뜨는 원인)

작업 트리 `C:/pt/wt_d2` (detached `2a2a0ee4`). 라이브 데스크(:9103)·라이브 봇은 건드리지 않았다(작업 종료 시점 포트 점유자는 PID **57492** — lead 가 준 57388 은 살아 있지 않다. 내가 보낸 종료 신호는 `desk_probe_server.py`·`pytest`·`lowprio` 명령줄에만 걸렸으므로 이 전환은 내 작업 밖이다).
측정은 임시 포트 데스크(9113/9114, 이 worktree 코드, 증거 아카이브는 scratch 로 우회, 수집기·텔레그램·LLM 스레드 미기동)로만 했고 라이브 store 는 전부 `?mode=ro` 로 읽었다. 측정 종료 후 임시 데스크는 내렸다.

---

## 1. 첫 화면이 부르는 엔드포인트 (서빙 HTML 에서 추출)

`scripts/ops/desk/shell.html` `boot()`(line 2263) 순서 그대로다. 공용 페처 `deskFetch`(line 1989)의 **클라이언트 타임아웃 = 20,000 ms** (`AbortController` + `setTimeout`).

| # | 엔드포인트 | 호출 지점 | 클라이언트 타임아웃 |
|---|---|---|---|
| 1 | `GET /` | 앱 셸 | — |
| 2 | `GET /api/status` | `boot()` line 2273 (`deskFetch`) | 20,000 ms |
| 3 | `GET /api/observe?symbol=…&tf=15m` | `warmWatchAtBoot()` line 5028 (raw `fetch`, 무제한) → `loadWatch()` line 5057·5083 (`deskFetch`) | 20,000 ms |
| 4 | `GET /api/observe/ai?symbol=…` | `watchAi` line 5226 (raw `fetch`, 비동기·스켈레톤) | 무제한 |
| 5 | `GET /api/logs?name=runtime&lines=120` | ops 패널 | 20,000 ms |
| — | `GET /api/context` | **첫 화면 호출 없음** (LLM 컨텍스트 단일 표면; HTML 에 `fetch` 없음) | — |

→ ③ 이 20 s 를 넘으면 `deskFetch` 가 abort 하고 `loadWatch` 의 catch 가 `dataFail(...)` 로 떨어진다. 그게 대표님이 본 빈 화면이고, 서버 로그의 `ConnectionAbortedError` 다.

---

## 2. 전/후 실측 (임시 포트 데스크 · LOW I/O + 라이브 봇 동시 가동)

`curl -w '%{http_code} %{time_total} %{size_download}'`. **cold = 데스크 바인드 직후 첫 요청**(예열 스레드 진행 중), **warm = 예열 완료 후 연속 요청**.

| 엔드포인트 | 전 cold | 전 warm | 후 cold | 후 warm | 전 크기 | 후 크기 |
|---|---|---|---|---|---|---|
| `GET /` | 0.06 s | 0.06 s | **0.05 s** | 0.11 s | 524,436 B | 526,765 B |
| `GET /api/status` | 0.24 s | — | **0.009 s** | 0.72 s | 383 B | 352 B |
| `GET /api/observe` (첫 화면) | **142.89 s** | 4.41 / 6.67 s | **11.05 s** (`sections=core`) | **0.30 / 0.45 / 0.89 s** | **1,228,388 B** | **291,946 B** |
| `GET /api/observe?sections=deep` (신설·비동기) | — | — | 12.01 s | **0.14 s** | — | 877,623 B |
| `GET /api/observe/ai` | 48.88 s | — | 68.92 s | — | 690 B | 587 B |
| `GET /api/logs` | 0.026 s | — | **0.005 s** | — | 385 B | 361 B |

베이스라인 부팅 예열 `observe:BTCUSDT=150.12s` → 수정 후 `observe:BTCUSDT=22.77s`.

**목표 판정**

| 목표 | 결과 |
|---|---|
| 첫 화면 observe warm ≤ 2 s | **달성** — 0.30~0.89 s (전 4.4~6.7 s) |
| 첫 화면 observe 응답 ≤ 300 KB | **달성** — 291,946 B (전 1,228,388 B, −76 %) |
| 첫 화면 observe cold ≤ 10 s | **미달 (11.05 s)** — 단 20 s 클라이언트 타임아웃 아래로 내려와 빈 화면은 사라진다. 잔여 원인은 §3-⑤(인덱스 미생성) 하나이며, 봇 재기동으로 인덱스가 생기면 격리 벤치 기준 9.89 s → ~1 s |
| `/api/observe/ai` | 목표 밖(비동기·스켈레톤). 68.9 s 의 지배항은 로컬 Ollama 생성이다 |

주: **후 warm·후 deep 수치는 phase 계측/인덱스 마이그레이션 직전 빌드**에서 잰 값이다(두 변경은 각각 계측 오버헤드 무시 수준 · `?mode=ro` 데스크에서는 실행되지 않음). **후 cold 11.05 s 와 §3 의 phase 분해는 최종 빌드 값**이다. 재측정은 봇 레인 보호(lead 지시)로 하지 않았다.

---

## 3. 원인 (file:line) — 서버측 phase 계측으로 확정

계측은 `_warm(label, producer)` 과 같은 표기를 쓰는 `desk_data.observe_phase`(desk_data.py:5985)를 `observe_extras` 각 단계에 걸고, 총 시간이 `_OBSERVE_SLOW_LOG_SECONDS`(crypto_desk.py:402, 2.0 s)를 넘을 때 부팅 로그에 **한 줄**로 남긴다(crypto_desk.py:1995).

실제로 찍힌 줄(최종 빌드, cold):

```
slow observe BTCUSDT/15m sections=core total=10.8s — observe_payload=0.02s klines=0.0s
display_window=0.0s daily_window=0.0s live_structure=0.05s direction_panel=0.59s
kinetics=0.02s structure_conflict=9.89s depth_ladder=0.16s
```

| # | 원인 | file:line | 실측 |
|---|---|---|---|
| ① | **예열 메모가 한 번도 안 걸렸다.** `observe_extras` 가 요청마다 새 cutoff 를 만들어 `source_evidence_read_model(symbol, as_of=…)` / `liquidation_estimate_read_model(symbol, as_of=…)` 에 넘겼다. 두 read model 의 60 s TTL 은 **`as_of=None` 일 때만** 타는 계약(명시 cutoff = point-in-time 질의)이라 캐시가 0 회 적중했고, 예열이 채운 값도 다음 요청의 cutoff 와 달라 버려졌다 — 로그가 `observe:BTCUSDT=35.88s(ok)` 인데 직후 첫 요청이 44.7 s 였던 이유. `market_decision_read_model` 은 아예 캐시가 없었다 | 구 `desk_data.py` `observe_extras` 말미 (`extras["decision"]` / `extras["source_evidence"]` / `extras["liquidation_estimate"]`) · 계약은 `source_evidence_read_model` docstring (desk_data.py:721~) | 3개 합계 3.7 s / 요청, 응답 646 KB |
| ② | **첫 화면이 안 그리는 분석 판을 기다렸다.** 위 3개가 응답 939 KB(extras) 중 646 KB | 같은 자리 | 646 KB |
| ③ | **`/api/observe/ai` 가 쓰지도 않는 분석 판을 조립했다.** `direction_ai` 가 extras 에서 읽는 키는 `direction`·`plan` 둘뿐(desk_data.py:8161·8175)인데 핸들러는 full `observe_extras` 를 만들었다 | 구 `crypto_desk.py` `/api/observe/ai` 핸들러 | 3.7 s + 646 KB 낭비 |
| ④ | **원천 정의 질의가 가시행 전량을 훑었다.** `SELECT DISTINCT … JOIN source_visibility USING(series_digest) WHERE available_at<=? AND json_extract(…)=?` 플랜이 `SEARCH v USING INDEX source_visibility_clock (available_at<?)` — 정의 497개를 얻자고 177,682행 전량 + 테이블 되읽기 + `json_extract` | `desk_data.py:797` (`_source_evidence_read_model_uncached`) | 라이브 저장소 콜드 **2.11 s** |
| ⑤ | **일일 funnel 이 커버링 인덱스 없이 전량 인덱스 스캔.** `GROUP BY symbol, strategy_id, side` 에 `idx_scan_dispositions_cell` 은 순서만 주고 `disposition·reason·last_event_time·first_event_time` 4열을 90,493행마다 테이블에서 다시 읽는다 | `dashboard/crypto_reader.py:6046` (`_daily_funnel_from_store`) ← `desk_data.py:5947` (`_structure_conflict_for_symbol_uncached` → `_cached("ins_review", 30.0, reader.daily_review)`) | 격리 **0.297 s**, LOW I/O 데스크 요청에서 **9.89 s** |
| ⑥ | **예열이 도달하지 않은 심볼의 요청이 예열 뒤에 줄을 섰다.** 예열은 5 심볼 직렬(`_boot_warmup`)이고 그 사이 요청은 같은 저장소를 두고 경합 | `crypto_desk.py` `_boot_warmup` | 전 cold 142.89 s |
| ⑦ | JSON 구분자 공백. 짧은 키·숫자 위주라 공백 두 칸이 바디의 10 %였다 | `crypto_desk.py:1766` (`_json`) | 326,147 B → 292,071 B (−10.4 %) |

부수 확인(승인 범위 밖 — 손대지 않음): `/api/status` 가 `_fetch_v3_admin(wait=False)` 로 LIVENESS 계약은 지키고 있다(crypto_desk.py:2060). 그런데도 임시 데스크에서 17.5 s, **작업 종료 직후 라이브 :9103 에서 16.99 s** 가 나왔다(lead 의 12:48 실측은 17 ms — 즉 캐시가 비었을 때만 느리다). 원인은 공용 캐시 TTL `_CACHE_TTL_SECONDS = 5.0`(crypto_desk.py:380)이 **9.5 s 걸리는 `v3_admin` producer** 보다 짧아, 배경 notifier 가 `_INFLIGHT_REQUESTS` 때문에 비켜선 순간마다 `/api/status` 자신이 producer 가 되는 것이다. §6-8 참조.

---

## 3-b. 미계측 구간의 정체 (D2 2차, lead 14:44Z 실측 후속)

### 무엇이 안 재지고 있었나

1차 계측은 `observe_extras` 안쪽 몇 개만 쟀고, **핸들러가 하는 나머지 일 전부**가 이름 없이 남아 있었다.

| 안 재진 구간 | 왜 빠졌나 |
|---|---|
| `_reader()` | phase 밖 |
| `order_book` · `market_view` (`_section` 5 s TTL) | phase 밖 |
| `cache_age_s` | phase 밖 |
| `observe_extras` 안의 `live_market`(공개 REST 3회)·`markers`·`v3_status`·`store_plans`·`snapshot`·`momentum`·`drawings`·`data_catalog`·`wire_candles`·`direction_read` | sub-phase 미부착 |
| **`_capture_desk_response` + `json.dumps` + 소켓 쓰기** | `self._json(...)` 을 **부르기 전에** `elapsed` 를 끊었다 — 응답 만들기 이후 구간은 `total` 에 아예 안 들어갔다 |

→ 수정: `observe_phase` 가 `(label, seconds)` 튜플을 쌓고(desk_data.py `observe_phase`), `observe_phase_line(phases, total)` 이 줄 끝에 **`residual = total − Σphase`** 를 강제로 붙인다. 핸들러는 `reader → observe_payload → extras → cache_age → order_book → market_view → depth_ladder → archive_capture → json_dumps → http_write` 로 경로를 겹치지 않게 전부 덮고, `extras` 안쪽은 이중 계상을 피해 `extras:` 접두의 **별도 층**으로 같은 줄에 싣는다. `sections=deep` 경로도 같은 계측을 받는다.

### 계측이 닫혔다는 증거

임시 포트 9113(이 worktree 코드, 봇 #19 콜드 재기동과 같은 디스크 위에서) 실측 — **네 줄 모두 `residual=0.0s`, `extras:residual=0.0s`**:

```
slow observe BTCUSDT/15m sections=core total=55.94s — reader=0.0s observe_payload=30.89s extras=24.64s
  cache_age=0.0s order_book=0.02s market_view=0.0s depth_ladder=0.11s archive_capture=0.27s
  json_dumps=0.02s http_write=0.0s residual=0.0s
  | extras: klines=0.22s display_window=1.97s momentum=0.0s live_regime=0.02s live_market=0.53s
    daily_window=1.95s live_structure=14.11s markers=0.0s drawings=0.92s v3_status=2.27s
    store_plans=0.02s snapshot=0.11s direction_read=0.0s wire_candles=0.17s direction_panel=2.33s
    data_catalog=0.0s kinetics=0.0s structure_conflict=0.03s extras:residual=0.0s

slow observe BTCUSDT/15m sections=all  total=154.7s — reader=0.0s observe_payload=89.97s extras=64.5s
  … archive_capture=0.09s json_dumps=0.02s http_write=0.0s residual=0.0s
  | extras: display_window=53.52s v3_status=3.48s direction_panel=3.48s deep=2.89s … extras:residual=0.0s

slow observe BTCUSDT sections=deep total=6.14s  — deep=5.98s  archive_capture=0.14s json_dumps=0.02s http_write=0.0s residual=0.0s
slow observe BTCUSDT sections=deep total=29.38s — deep=29.33s archive_capture=0.03s json_dumps=0.02s http_write=0.0s residual=0.0s
```

### 정체 — 후보별 판정

| 후보(lead) | 판정 | 근거 |
|---|---|---|
| 분석 판 묶음 대기/락이 core 를 붙잡는다 | **기각** | `deep` phase 는 `sections=all` 줄에만 나오고(`deep=2.89s`) **`sections=core` 줄에는 아예 없다**. core 는 deep 을 기다리지 않는다 |
| `_json` 직렬화·전송 | **기각** | `json_dumps=0.01~0.02s`, `http_write=0.0s`. 1.13 MB 응답에서도 같다 |
| D1 in-flight 카운터 직렬화 | **기각** | `reader=0.0s`, 핸들러 전 구간 residual 0 — 카운터 밖에 남는 시간이 없다 |
| warming 판정 자체의 읽기 | **기각** | `_observe_warming` 은 set 조회 하나다(측정된 total 밖 구간이 0) |
| 아카이브 기록 | **부분 인정 — 임시 포트에서는 0.03~0.27 s**, 다만 그 DB 는 scratch 신규 파일이다. 라이브 파일은 아래 §3-c 대로 8.29 GB 이고 그 절대값은 착륙한 데스크의 자기 로그(`archive_capture=`)로만 확정된다 |
| **실제 지배항 = 캐시 미스 시 리더 본체 + 예열과의 single-flight 대기** | **확정** | `observe_payload=30.89s / 89.97s` (10 s TTL `live:{symbol}` 키 락에서 예열 producer 뒤에 대기 + 공개 REST 3회), `extras:live_structure=14.11s`, `extras:display_window=53.52s`(12 s TTL `_LIVE_KLINE_TTL_S` 미스), `direction_panel=2.3~3.5s`, `v3_status=1.4~3.5s` |

### (3) `sections=core` 가 291 KB인데 왜 31 s 였나

**deep 을 기다려서가 아니다.** 크기와 시간은 서로 무관하다 — 바이트는 `candles`(compact 162 KB)가, 초는 **TTL 미스 + 예열과의 키 락 경합**이 만든다. 같은 요청이 캐시가 살아 있을 때는 **0.109 s** 다(아래 warm 2회 연속). 즉 `sections=core` 의 31~56 s 는 "core 가 무거워서"가 아니라 "그 순간 `live:`(10 s)·kline(12 s)·`v3_status`(10 s) TTL 이 모두 만료됐고 부팅 예열이 같은 키를 잡고 있었다"는 뜻이다.

### warm 2회 연속 (요청대로)

| 경로 | 1회차 | 2회차 | 크기 |
|---|---|---|---|
| `sections=core` | 6.011 s | **0.109 s** | 291,613 B → **272,944 B** |
| `sections=deep` | 29.372 s | **0.008 s** | 836,680 B → **591,326 B** |
| (직전 라운드 core 3연속) | 56.354 s | **0.654 s / 0.389 s** | 291,700 B → 273,322 B / 273,253 B |

2회차가 1회차보다 작은 이유는 §3-c 의 아카이브 간격 제한이다 — 기록을 건너뛴 응답에는 `desk_evidence` 에코(실측 19,256 B)와 `desk_interpretation` 이 실리지 않는다.

---

## 3-c. 증거 아카이브 — 8.29 GB, 관찰 패널이 5.76 GB

라이브 `data/auto_trade_runtime/ollama_desk_brief.sqlite3` **8,287,145,984 B** 를 `?mode=ro` 로 조사한 결과:

| 패널 | 행 수 | payload 합계 |
|---|---|---|
| **observe** | **5,509** | **5,757,627,941 B** (행당 평균 1.05 MB) |
| trade_journal | 693 | 342,978,810 B |
| trade | 1,285 | 265,116,212 B |
| 나머지 | 3,720 | 약 41 MB |

`journal_mode=delete`(WAL 아님), `page_count` 2,023,229, `freelist` 0. 사전 조회 SELECT 자체는 0.000 s 라 **읽기가 아니라 쓰기**가 비용이다.

원인은 `save_evidence`(dashboard/desk_interpretation.py:144)의 재사용 조건이다 — `evidence_id` 가 **payload digest** 를 포함하므로 바이트가 1비트라도 다르면 새 행이다. 관찰 payload 에는 호가·`observed_at`·`received_age_s`·`age_min` 이 들어 있어 **매 요청 반드시 다르다.** 즉 12초 폴링이 심볼마다 약 1 MB 를 8 GB 짜리 rollback-journal sqlite 에 계속 INSERT 하고 곧바로 되읽었다. D2 1차에서 내가 넣은 `sections` scope 분리는 이 쓰기를 core·deep 두 벌로 **늘렸다**.

**수정**: `crypto_desk._CAPTURE_MIN_INTERVAL_S = {"observe": 60.0}` — scope 별 최소 기록 간격. 간격 안의 응답은 기록하지 않고, 직전 스냅샷의 `evidence_id` 를 **빌려 쓰지 않는다**(그건 다른 payload 의 digest 를 이 화면의 증거라고 말하는 것이다). 대신 실패와 같은 모양의 `state="capture_throttled"` + 사유로 그 사실을 말한다(`dashboard/desk_interpretation.capture_skipped`). 증거 흐름은 분당 1 스냅샷으로 유지되고 쓰기는 1/5 로 준다. 화면 쪽 소비자는 briefing content 경로뿐이라(shell.html:3138·3204) 관찰 탭 렌더러에는 영향이 없다.


---

## 4. 수정 (파일:함수)

| 파일 | 함수/지점 | 내용 |
|---|---|---|
| `scripts/ops/desk_data.py` | `_source_evidence_read_model_uncached` (:797) | 정의 질의를 `EXISTS` 형태로 재작성 → **기존** covering index `source_visible_coordinate` 사용. 결과 동일성 검증(497행, `sorted` 비교 True). **2.11 s → 0.00 s**. 새 인덱스·마이그레이션 없음 |
| `scripts/ops/desk_data.py` | `observe_deep_sections` / `_observe_deep_sections_uncached` (:6135·:6164), `_OBSERVE_DEEP_TTL_S=45.0` (:6132) | 분석 판 3개를 **한 cutoff 를 공유하는 묶음 하나**로 모으고 심볼별 45 s 서버 TTL 을 건다. 세 판의 cutoff 정렬은 그대로 유지(격자 시각 이원화 없음). 데스크는 판정 코드가 아니므로 서버 TTL 허용(`feedback-desk-polling-load` 규약) |
| `scripts/ops/desk_data.py` | `cache_age_s` (:519) | 캐시 값의 나이(초)를 응답에 싣기 위한 조회기 — 신선도를 숨기지 않는다 |
| `scripts/ops/desk_data.py` | `observe_extras` (:6000) | `deep: bool` 파라미터 추가(기본 True = 구 계약 유지). `deep=False` 면 분석 판 3개를 빼고 조립 |
| `scripts/ops/desk_data.py` | `observe_phase` (:5985) + `observe_extras` 각 단계 | `_warm` 과 같은 표기의 상시 phase 계측(예외 삼키지 않음, `phases=None` 이면 무비용) |
| `scripts/ops/crypto_desk.py` | `/api/observe` 핸들러 (:1948~2003) | `?sections=core\|deep\|all`(기본 all). `deep` 은 분석 판만 + `cache_age_s`. 총 시간이 2 s 를 넘으면 phase 한 줄 로그 |
| `scripts/ops/crypto_desk.py` | `_observe_warming` / `_WARMUP_OBSERVE_STARTED` (:2457~2467), `_warm_observe`(:2475), `start_boot_warmup`(:2544) | 예열이 아직 **착수하지 않은** 심볼의 요청은 줄서기 대신 `200 + available:false + warming:true + 사유` 로 즉시 반환(D1 `_CACHE_REASONS` 계약과 같은 정신). 첫 심볼(BTCUSDT)은 바인드 시점에 미리 등록해 실제 조립을 받는다. 예열은 **core 를 먼저** 데우고 분석 판을 뒤에 데운다 |
| `scripts/ops/crypto_desk.py` | `/api/observe/ai` 핸들러 | `observe_extras(..., deep=False)` — 쓰지 않는 646 KB/3.7 s 제거 |
| `scripts/ops/crypto_desk.py` | `_capture_desk_response` (:139·:155) | 증거 아카이브 좌표에 `sections` 추가 — core 응답과 deep 응답이 같은 scope 를 덮어쓰던 문제 차단(`deep` 은 TF 축 제외) |
| `scripts/ops/crypto_desk.py` | `_json` (:1766) | `separators=(",", ":")` — 같은 JSON, 10.4 % 작은 바디 |
| `scripts/ops/desk/shell.html` | `warmWatchAtBoot`(:5028), `loadWatch`(:5057·:5083), 신설 `mergeWatchDeep`/`loadWatchDeep` | 첫 페인트는 `&sections=core`, 분석 판은 렌더 후 `?sections=deep` 으로 이어 받아 `renderMarketDecision`/`renderSourceEvidence` 만 다시 그린다. 심볼이 같으면 직전 deep 묶음을 얹어 "미수신" 깜빡임 방지. 재조회 최소 간격 30 s |
| `scripts/ops/desk_data.py` | `observe_phase` / `observe_phase_line` | phase 를 `(label, seconds)` 로 쌓고 줄 끝에 `residual = total − Σphase` 를 강제 — 미계측 구간이 조용히 사라지지 않는다 |
| `scripts/ops/desk_data.py` | `observe_extras` 안 10개 지점 | `live_market`·`markers`·`v3_status`·`store_plans`·`snapshot`·`momentum`·`live_regime`·`drawings`·`direction_read`·`wire_candles`·`data_catalog` 에 sub-phase 부착 |
| `scripts/ops/crypto_desk.py` | `_json`(`phases=` 인자) · `/api/observe` 핸들러 · deep 경로 | `archive_capture`·`json_dumps`·`http_write` 를 계측 안으로. `total` 을 `self._json` **뒤에** 끊는다 |
| `scripts/ops/crypto_desk.py` | `_capture_desk_response` · `_CAPTURE_MIN_INTERVAL_S` | 관찰 패널 아카이브 최소 간격 60 s (§3-c) |
| `dashboard/desk_interpretation.py` | `capture_skipped` | 기록 건너뜀을 `state="capture_throttled"` + 사유로 — id 를 빌려 쓰지 않는다 |
| `00_auto_trade/src/auto_trade/research/learn/scan_disposition.py` (:924) | 스키마 마이그레이션 | 멱등 `CREATE INDEX IF NOT EXISTS idx_scan_dispositions_cell_cover ON scan_dispositions(symbol, strategy_id, side, seq, last_event_time, first_event_time, disposition, reason)`. 라이브 사본 벤치: `SCAN … USING INDEX` 0.297 s → `SCAN … USING COVERING INDEX` **0.031 s**, 결과 동일, 인덱스 빌드 0.58 s, 파일 +8 MB. 행·키·쓰기 계약 불변 |

---

## 5. 검증

**pytest 미실행 (lead 지시).** 05:05Z·05:10Z·05:15Z 봇 레인 타임아웃 폭주와 05:16Z worker death 가 같은 호스트의 pytest 디스크 포화와 겹쳐, lead 가 단위 테스트 실행을 봇 정지 창으로 미뤘다. 실행한 것은 아래 셋뿐이다.

```bash
# (a) 컴파일
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m py_compile \
  scripts/ops/crypto_desk.py scripts/ops/desk_data.py \
  00_auto_trade/src/auto_trade/research/learn/scan_disposition.py
# → COMPILE_OK

# (b) 수집(임포트·수집 스모크, 픽스처·DB 미실행)
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q \
  -p no:cacheprovider --collect-only \
  tests/test_crypto_desk.py tests/test_desk_route_contract.py tests/test_desk_market_decision.py \
  tests/test_desk_read_model_bounds.py tests/test_desk_direction_axes.py \
  tests/auto_trade/research/learn/test_scan_disposition_contract.py
# → 275 tests collected in 1.68s  (에러 0)

# (c) 임시 포트 데스크 curl 실측 → §2 표
```

lead 가 돌려야 할 명령(봇 정지 창):
```bash
.venv-win/Scripts/python.exe C:/pt/lowprio.py -- .venv-win/Scripts/python.exe -m pytest -o addopts= -q \
  -p no:cacheprovider tests/test_crypto_desk.py tests/test_desk_route_contract.py \
  tests/test_desk_market_decision.py tests/test_desk_read_model_bounds.py \
  tests/test_desk_direction_axes.py tests/test_desk_status_liveness.py \
  tests/test_desk_interpretation.py tests/auto_trade/research/learn/test_scan_disposition_contract.py \
  --basetemp=C:/pt/d2
```

정리: 임시 데스크 종료 확인(9113/9114 LISTENING 없음), 측정용 `data` 정션 제거(라이브 `data/auto_trade_runtime` 파일 25개 전후 동일), `.probe_*`·`.pt` 삭제.

---

## 6. 남은 위험

1. **cold 11.05 s — 목표 10 s 미달.** 지배항은 `structure_conflict=9.89s` 하나이며, 커버링 인덱스는 코드에만 올라갔고 **라이브 store 에는 아직 없다**(데스크는 `?mode=ro`, 인덱스는 writer=봇이 다음 기동에서 만든다). 봇 재기동(대표님 승인 사항) 전까지는 이 9.89 s 가 그대로 남는다. 인덱스 생성 시 파일 +8 MB, 빌드 0.58 s.
2. **분석 판 최대 45 s 지연.** `decision`·`source_evidence`·`liquidation_estimate` 는 TTL 안의 값일 수 있다. 응답의 `cache_age_s` 와 각 payload 의 `as_of`/`queried_at` 이 그 사실을 말한다 — 숨기지 않았다. 첫 화면 차트·구조·방향(core)은 종전 신선도 그대로다.
3. **warming 응답의 화면 표기.** 예열 미착수 심볼은 `available:false + warming:true + 사유` 로 즉시 돌아오고 `loadWatch` 의 catch 가 그 사유를 카드로 그린다. 첫 심볼(BTCUSDT)은 바인드 시점 등록이라 해당 없지만, 대표님이 예열 중 다른 심볼 탭을 누르면 "데스크 예열 중 …" 카드를 보고 12 s 폴링에서 실제 표로 바뀐다. 문구가 불만이면 조정 필요.
4. **프론트 deep 머지 경로.** `lastWatchDeep` 은 심볼 1개분만 들고 있다 — 심볼을 빠르게 왕복하면 한 폴링 주기 동안 직전 심볼의 판이 남지 않고 "미수신"이 보일 수 있다(값이 섞이지는 않는다: `d.symbol !== symbol` 가드).
5. **`/api/observe/ai` 68.9 s.** 이번 변경으로 조립 낭비는 걷어냈지만 지배항은 로컬 Ollama 생성이다. 별도 과제.
6. **단위 테스트 미실행.** §5 명령을 돌리기 전까지 계약 회귀는 미확인이다. 특히 `tests/test_desk_route_contract.py`(`observe_extras` 를 `lambda *_args` 로 몽키패치 — 새 인자를 전부 위치 인자로 넘겨 호환은 확인했으나 실행 검증은 안 했다)와 `tests/test_desk_interpretation.py`(아카이브 scope 에 `sections` 추가) 두 건.
7. 후 warm/deep 수치는 최종 빌드 직전 리비전 값이다(§2 주). 최종 빌드의 warm 재측정은 봇 레인 보호로 생략했다.
8. **아카이브 절대 비용은 라이브에서만 확정된다.** 임시 포트 측정의 `archive_capture=0.03~0.27s` 는 scratch 신규 sqlite 기준이라 **하한**이다. 라이브 8.29 GB 파일에서의 실제 값은 착륙 후 데스크 자기 로그의 `archive_capture=` 로 읽어야 한다. 기존 5.76 GB 는 이번 변경으로 줄지 않는다(가지치기·`VACUUM` 은 별도 승인 사항, `journal_mode=WAL` 전환도 마찬가지).
9. **아직 남은 콜드 지배항**(전부 이름이 붙었다): `observe_payload`(10 s TTL `live:` 미스 + 공개 REST 3회 + 예열과 키 락 경합), `extras:display_window`(12 s TTL kline 미스, 최악 53.5 s), `extras:live_structure`(14.1 s), `direction_panel`(3.2~3.5 s, 외부 13개 수집기·120 s TTL), `v3_status`(1.4~3.5 s), `deep` 묶음 재계산(29.3 s). 이 TTL 들을 올릴지는 신선도 계약 문제라 승인 사항으로 남긴다.
10. **라이브 데스크 `/api/status` 가 지금 17.0 s 다** (작업 종료 직후 실측: `200 16.986385s 383B`, :9103 PID 57492). lead 의 12:48 실측은 17 ms 였다 — 즉 항상 느린 것이 아니라 `v3_admin` 캐시가 비었을 때만 그렇다. 원인은 데스크 공용 캐시 TTL `_CACHE_TTL_SECONDS = 5.0`(crypto_desk.py:380)이 **9.5 s 걸리는 producer** 보다 짧아서, 배경 notifier 가 `_INFLIGHT_REQUESTS` 때문에 비켜선 순간마다 `/api/status` 자신이 producer 가 되는 것이다. 이번 승인 범위 밖이라 **손대지 않았다**(키별 TTL 분리가 최소 수정안). 봇 레인 사고 직후라 추가 벤치도 돌리지 않았다.
