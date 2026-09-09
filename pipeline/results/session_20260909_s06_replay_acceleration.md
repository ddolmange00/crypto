# S06 — 리플레이 프로파일·캐시·배치 가속 (V2 rebuild 슬라이스 6)

작업 루트 `C:/Users/ddolm/orca/crypto`, 브랜치 `feature/v2-rebuild`, 기준 HEAD `6990bde8`.
`P/`=`00_auto_trade/src/auto_trade/`, `T/`=`tests/auto_trade/`. 계약 = `01_flow_V3/DESIGN_V2_REBUILD.md`
§11 S06(검증 = "동일 입력·경로·결과 digest 와 시간/RAM 비교", 금지 = "틱·보호·복기 생략 가속").
**커밋하지 않았다**(지시). 동시 작업자 S12 의 쓰기 집합은 건드리지 않았다.

---

## ⓪ 측정 방법론 — 재기 전에 정정해야 했던 네 가지

**(1) `cumtime` 은 이 파이프라인에서 증거가 아니다.** 리플레이는 스캔을 `ThreadPoolExecutor` 로 돌리고
하나의 `cProfile.Profile` 이 여러 스레드의 이벤트를 함께 받는다. 그래서 cumtime 이 스레드 간 겹침으로
부풀어, 사전 프로파일(2026-09-08 `research.md`)의 `267 ms/tick`·`close_store 25s` 는 배분 증거로 쓸 수
없다. **같은 프로파일 안의 자기모순 2건이 그 증거다**: ①`build_volume_profile`(cum 271.5s) +
`build_naked_poc_facts`(cum 179.6s) 의 합이 그 유일한 호출자 `build_level_book`(cum 315.8s)을 넘는다
②`sqlite3.Connection.close` 가 cumtime 577.7s 인데 tottime 은 0.94s 다(C 리프 함수는 tot=cum 이어야 한다).
→ 이 문서의 배분은 전부 **tottime(자기 시간, 가산적 — 합이 정확히 프로파일 총계와 일치)** 이다.

**(2) 벽시계도 이 기기에서는 증거가 아니다.** 동시 작업자(S12)가 같은 기기에서 돌아 벽시계 tottime 이
경합으로 흔들렸다 — 실측 반례: "전부-끔" 82.3s < "레벨스만-끔" 94.6s(논리적 불가능). 그래서 전후 비교의
**대표값은 런 전체의 `time.process_time()`(프로세스 CPU 시간)** 을 쓴다. 같은 설정 2회의 재현성으로 잰
**노이즈 바닥 ≈ ±3%**(66.11 vs 64.11 CPU-s)이고, 이 문턱을 넘지 못한 후보는 채택하지 않았다.
(파이썬 타이머 `process_time` 을 cProfile 에 물리는 방법은 이벤트마다 파이썬 호출이 붙어 30틱 런조차
15분 안에 완주하지 못해 폐기 — 프로파일러는 기본 C 타이머, 대표값만 CPU 시간.)

**(3) `run_id` 는 소스 바이트를 먹는다 → "전후 sha 동일"의 유일한 성립 형태.**
`driver.py:250 runtime_source_content_digest()` 가 `auto_trade/**.py` 전량을 해싱해 `run_id` 와 리포트에
들어간다. 따라서 **소스를 한 바이트라도 고치면 run_id·report sha 는 정의상 달라진다.** 성립하는 비교는
하나뿐이다 — **같은 소스 트리에서 메모를 켜고/끄고 두 번 재생**(순수 함수의 `__wrapped__` 로 되돌림).
게다가 이 저장소는 S12 가 동시 편집 중이라 런마다 digest 가 변한다 → 측정은 `%TEMP%` 에 **얼린 소스
사본**(`S06_SRC`)에서 돌려 두 런의 digest 를 고정했다. 실측 반례가 그 필요를 증명한다: 얼리기 전
같은 입력 2런이 `runtime_source_digest` 만 달라져 `run_id`·sha 가 갈렸고(나머지 키는 전부 동일),
그 차이의 원인은 S12 의 동시 편집이었다. **얼린 사본과 최종 트리의 차이 = `levels/profile.py`
docstring 5줄뿐**(`diff -rq` 로 전 파일 대조 확인, 실행 의미 무변).

**(4) 3심볼 계약 창은 cProfile 을 걸 수 없다.** 5년 데이터셋 3종은 첫 스캔 틱에서 시리즈 색인
(`transport._closed_bars` 최초 접근이 close_time 좌표 배열을 만든다 — 1m 만 심볼당 260만 행)을
치르는데, 프로파일러 아래서는 이 제너레이터가 사실상 완주하지 않는다: **CPU 844s 를 쓰고도
`observation_snapshots` 0행 · `capture_expectations` 3행**(= 아직 **첫 틱** 안)이었다. 같은 창을
S04 는 프로파일러 없이 319.1s 에 완주했다. → 3심볼 쌍은 **프로파일러를 끄고**(대표값 = 프로세스
CPU 시간·RAM·sha) 쟀다. 배분(어디에 시간이 가나)은 1심볼 프로파일이 소유한다.

---

## ① baseline 표 (S05 후, 새로 측정)

**단일 심볼** — `ETHUSDT_2026-08-02_2026-08-31_02afe139a22d`, step 5m, warmup 6048, `max_ticks=240`,
`%TEMP%` 격리. 실제 틱 **300**(계획 240 + 마감 좌표 60).
`run_id=replay-67fa9f29f2a5ebfa`, report sha256 `9e7a3532…30ab22d`.

| 항목 | 값 |
|---|---|
| 프로파일 tottime 합 | **830.3 s** → **2.77 s/tick** |
| RAM (tracemalloc peak) | **67.38 MB** |
| 런당 고정비 `close_store` | **0.002 s** (벽시계 직접 계측 — 구 "25s" 는 cumtime 오염) |
| 런당 고정비 데이터셋 파싱 | `replay/loader.py:_parse_kline_csv` tottime **9.5 s** (735 파티션) |

| 함수 (tottime 상위 10) | 호출 | tottime(s) | 비중 |
|---|---|---|---|
| `P/levels/profile.py:_range_overlap_histogram` | 5,117 | 119.8 | 14.4% |
| `<method 'append' of list>` | 25,689,591 | 79.2 | 9.5% |
| `<builtin max>` | 20,572,046 | 77.3 | 9.3% |
| `P/observe/indicators.py:wilder_adx` | 15,102 | 70.8 | 8.5% |
| `<builtin min>` | 10,415,751 | 39.7 | 4.8% |
| `P/observe/indicators.py:hurst_exponent` | 336 | 36.2 | 4.4% |
| `json/encoder.py:iterencode` | 119,229 | 28.6 | 3.4% |
| `<builtin abs>` | 8,585,126 | 20.3 | 2.4% |
| `<datetime.isoformat>` | 1,016,631 | 16.4 | 2.0% |
| `<datetime.timestamp>` | 2,332,027 | 16.0 | 1.9% |

**모듈별 tottime**: builtin 343.2(41.3%) · `levels/profile.py` 136.4(16.4%) · `observe/indicators.py`
134.0(16.1%) · stdlib 52.9 · `observe/models.py` 26.9 · `observe/sources/binance_rest.py` 24.1 ·
`levels/naked_poc.py` 13.4 · `replay/loader.py` 9.5 · `replay/transport.py` 7.6 · `observe/builder.py` 5.5.

**단일 최대 비용 = VPVR 히스토그램 배분.** builtin 상위 3종의 호출 수 비(max:min:append ≈ 2:1:1)와
위치가 `_range_overlap_histogram` 의 내부 루프와 일치한다 → 자기 시간 119.8s + builtin 자식 약 120s
= **런의 약 29%**. 2위는 `classify_market_conditions` 가 매 틱 부르는 `wilder_adx`(50회/틱) +
`hurst_exponent` ≈ 13%.

**3심볼 baseline** — BTC+ETH+SOL 5년 데이터셋 3종의 교집합 창, step 5m, warmup 6048,
`max_ticks=120` → 실제 **159 틱**(S04 ⑧-4 와 같은 좌표 수), 프로파일러 없음.
`run_id=replay-c262354f42813c3a`, sha `ba2f296d…`.

| 항목 | 값 |
|---|---|
| 프로세스 CPU | **2,054.4 s** (벽시계 2,208.2 s) → 런 전체 기준 12.9 s/tick |
| RAM (tracemalloc peak) | **1,647.8 MB** — 1심볼(67.4MB)의 24배. 5년 × 3심볼 시리즈 색인의 크기다 |
| 런당 고정비 `close_store` | **0.015 s** |
| 지배적 고정비 | **첫 틱의 심볼별 시리즈 색인** — ⑦-4 (경합 하 수십 분, 이 창에서 CPU 의 큰 몫) |

---

## ② 후보별 전/후 표 (같은 얼린 소스, 메모 on/off)

짧은 창(같은 데이터셋, `max_ticks=30`)의 **후보 격리** 측정. 대표값 = 프로세스 CPU 시간.

| 런 | 끈 것 | CPU(s) | 벽시계(s) | RAM peak(MB) | report sha256 |
|---|---|---|---|---|---|
| c_alloff | levels+builder+kline | 79.81 | 90.6 | 26.94 | `e9bd687664a9…` |
| c_levels | levels | 82.50 | 97.0 | 36.97 | `e9bd687664a9…` |
| c_builder | builder | 66.48 | 80.2 | 29.98 | `e9bd687664a9…` |
| c_kline | kline | 66.81 | 76.9 | 37.46 | `e9bd687664a9…` |
| c_none | — (전부 켬) | 66.11 | 77.7 | 37.59 | `e9bd687664a9…` |
| c_none2 | — (재현성 확인) | 64.11 | 73.4 | 37.57 | `e9bd687664a9…` |

**6런 전부 run_id 1개·report sha256 1개.** 즉 어떤 조합에서도 결정·경제·리포트가 바이트로 같다.

**정직하게 남기는 노이즈**: `c_levels`(82.50) 가 `c_alloff`(79.81) 보다 크다 — 일을 더 하는 쪽이
더 빨랐다는 뜻이니 논리적으로 불가능하고, 그 차(3.4%)가 곧 이 기기의 노이즈 바닥이다(같은 설정
재현 2런 66.11 vs 64.11 = 3.1%). **그래서 3% 미만의 이득은 채택 근거로 쓰지 않았다.** 이 격리 세트는
세 후보가 모두 존재하던 트리에서 쟀고, **최종 트리(레벨스 메모 하나)의 전후는 아래 계약 창 표가
소유한다.**

| 후보 | 결정적 증거(호출 수·자기 시간) | CPU 한계효과 | RAM 비용 | 판정 |
|---|---|---|---|---|
| ⓑ 확정봉 히스토그램 메모 (`levels/profile.py`) | `_range_overlap_histogram` **480→85 호출**(−82%), tottime 10.9→2.4 · `max` 1.96M→0.92M | **−18.4%**(30틱 격리) → **−23.8%**(계약 창, 아래) | **+8.5 MB**(계약 창, 캐시 포화) | **채택** |
| ⓐ 확정봉 프레임 메모 (`observe/builder.py`) | `isoformat` 89,549→54,321(−39%) · trend/flow/rangeVol 180→116 호출 | **+0.25 s ≈ 0.4%** (총계 차 1.4s 는 ±3% 노이즈 안) | **+7.6 MB** | **기각** |
| ⓑ′ klines 응답 몸통 캐시 (`replay/driver.py`) | `_klines_payload` 180→105 호출, tottime 0.34→0.10 · `json.dumps` cum 2.36→2.06 | **≈ 0.5 s ≈ 0.8%** (노이즈 이하) | +0.1 MB | **기각** |
| ⓒ `close_store` 고정비 | 벽시계 직접 계측 **0.002 s** (구 "25s" = cumtime 오염) | 없음(문제 자체가 부재) | — | **기각** |
| ⓓ 배치 프로세스 병렬 | 아래 ③ | 미측정 | — | **미착수(다음 슬라이스)** |

**계약 창 전/후** (얼린 소스, 같은 하니스. 1심볼 = cProfile 有, 3심볼 = cProfile 無 — ⓪(4)):

| 창 | 끈 것 | 틱 | CPU(s) | ms/tick | RAM peak(MB) | run_id | report sha256 |
|---|---|---|---|---|---|---|---|
| 1심볼 `max_ticks=240` | levels(off) | 300 | 763.3 | 2544 | 67.36 | `replay-a5df05184998327a` | `3ad7b2005fcf…` |
| 1심볼 `max_ticks=240` | — (on) | 300 | 581.8 | 1939 | 75.90 | `replay-a5df05184998327a` | `3ad7b2005fcf…` |
| 3심볼 `max_ticks=120` | levels(off) | 159 | 2054.4 | 12921 | 1647.78 | `replay-c262354f42813c3a` | `ba2f296d09dc…` |
| 3심볼 `max_ticks=120` | — (on) | 159 | 1826.9 | 11490 | 1654.98 | `replay-c262354f42813c3a` | `ba2f296d09dc…` |

**두 창 모두 `run_id` 동일 · `report.json` sha256 동일 = byte-identical.** 시간은 1심볼
**−23.8%**(763.3→581.8 CPU-s), 3심볼 **−11.1%**(2054.4→1826.9 CPU-s, 절대 −227.5s). RAM 은 각각
+8.5MB / +7.2MB(캐시 상한 포화, `currsize=256`). 메모 적중률 88.4%(1심볼 4,523/5,117) ·
88.6%(3심볼 7,063/7,971).

**3심볼의 −11.1% 이 1심볼보다 작은 이유(정직)**: 3심볼 5년 창의 CPU 는 **메모가 손대지 않는 런당
고정비**(심볼별 시리즈 색인 — ⑦-4)가 크게 차지한다. 그래서 같은 틱 비용을 줄여도 *전체 대비* 비율이
희석된다. **드라이브 구간만의 비율은 이번에 분리 측정하지 않았다** — 위 −11.1% 는 "런 전체"의 값이고,
그 이상으로 해석하면 안 된다.

---

## ③ 채택 / 기각

**채택 1건 — 확정봉 VPVR 히스토그램 메모(`P/levels/profile.py`).**
`_range_overlap_histogram(candles, bins)` 은 인자 밖의 상태를 읽지 않고 불변값만 돌려주는 **순수
함수**다. 키는 봉 튜플 **자체**(내용 동등성)이므로 "경계가 같으면 내용도 같다"는 가정이 없다 —
한 필드라도 다르면 다른 키다. 그래서 라이브 경로의 결과도 정의상 byte-identical 이고, 바뀌는 것은
재계산 여부뿐이다. 5m 스텝에서 H1(269봉)·H4(155봉) 구조 창과 naked POC 의 완결 UTC 세션이 대부분의
틱에서 그대로이므로 적중률 **88.4%**(계약 창 300틱: 4,523 적중 / 5,117 호출 · 30틱 격리에서는 82%).
`lru_cache(maxsize=256)` 로 상한을 두었다 — 라이브는 며칠을 돌고 창이 미끄러질 때마다 죽은 창이
생기므로 무한 캐시는 누수다. 계약 창에서 캐시는 상한에 **포화**했고(`currsize=256`) 그때의 RAM
비용이 **+8.5MB**(peak 67.36→75.90MB)다 — 즉 표에 적힌 것은 추정이 아니라 포화 상태의 실측값이다.

**생략 가속이 아니다**: 유일한 호출자 `build_volume_profile` 이 `validate_closed_candles` 를 이 호출
**앞에서** 매번 돌린다(`levels/profile.py:348` → `:350`). 적중해도 미확정 봉 거절·최소 봉 수 게이트는
그대로 돈다 — 메모가 줄이는 것은 산술뿐이고, 틱·보호주문·복기·마감축 좌표는 하나도 건너뛰지 않는다.

**계약이 제안한 배치와 다른 점(명시)**: 계약 ⓑ는 "캐시는 호출자(리플레이) 쪽 메모이제이션 우선,
라이브 경로 무변경"을 권했다. 그 배치는 **이 슬라이스에서 구조적으로 불가능**하다 —
`build_level_book` 의 호출자는 `app/scan.py:1253` 과 `app/manage_execution.py:4632` 이고 `P/app/**` 는
같은 지시의 무수정 경계다. 그래서 **순수 함수 자체**에 내용-키 메모를 걸었다. 그 대신 라이브
동일성을 세 겹으로 증명한다: ①함수가 인자 밖 상태를 읽지 않음(코드) ②메모 = `__wrapped__` 동일값 +
한 필드 변경 = 다른 키(단위 테스트) ③체결이 있는 생애 창에서 on/off run_id·리포트 바이트·체결 원장
동일(통합 테스트) + 계약 창 2종의 전후 sha(아래 표).

**기각 3건(전부 실측 근거).**
- **ⓐ 프레임 메모**: 구현·측정까지 끝냈고 sha 는 동일했지만 **CPU 이득 0.4%(노이즈 이하)에 RAM +7.6MB**
  였다. 라이브 캡처 경로를 건드려 얻는 값이 아니다 → 되돌렸다(`observe/builder.py` diff 0).
- **ⓑ′ klines 몸통 캐시**: 이득 0.8%(노이즈 이하). 게다가 조회마다 `_guard`·`_closed_bars` 를 한 번 더
  부른다(421→767, 269→473) → 되돌렸다(`replay/driver.py` diff 0).
- **ⓒ `close_store`**: 계약이 지목한 "런당 고정비 25s" 는 **존재하지 않는다**. 직접 계측 0.002s.
  고칠 것이 없다.

**ⓓ 배치 프로세스 병렬 — 미착수(다음 슬라이스), 이유는 "측정 없이 채택 금지" 규칙 자체다.**
안전 조건은 이미 갖춰져 있음을 확인했다: ①전략별 런은 서로 독립이고 `run_id` 가 번들 digest 를 먹어
**런 store 디렉터리가 갈린다**(충돌 시 `ReplayStoreExists` 가 이미 처리) ②공유 상태인 trial 원장은
이미 **WAL + `BEGIN IMMEDIATE` + connect timeout**(`learn/trials.py:362-371,441-467`)이라 다중 프로세스
기록을 전제로 설계돼 있다 ③스윕은 홀드아웃을 열지 않는다(`final_holdout=False`, `batch.py:392-404`)
④이 기기는 16 코어이고 한 런은 사실상 1 코어다. **막는 것은 채택 규칙**이다 — byte-identity 를
*실측*하려면 19전략 스윕을 순차/병렬로 2회 완주해야 하고, 이번 실측 단가(30일 창 1런 ≈ 수십 분)로
6~12시간이 든다. 그 자체가 한 슬라이스다. 한편 이번 채택분이 **그 스윕의 모든 런을 −23.8% 시킨다**
(계약 창 실측). 그리고 ⑦-4 의 런당 고정비(심볼별 시리즈 색인)는 스윕이 그것을 19번 낸다는 뜻이므로,
병렬화보다 먼저 볼 값일 수 있다 — 둘 다 다음 슬라이스의 판정 대상이다.

---

## ④ 동일성 테스트

| 테스트 | 파일 | 무엇을 잠그나 |
|---|---|---|
| `test_the_s06_histogram_memo_cannot_change_a_traded_run` | `T/replay/test_driver.py` | 생애 창(진입·부분청산·완전청산·성숙 복기 포함)에서 메모 on/off → **run_id·`report.json` 바이트·`shadow_account_fills` 전 행 동일**. + 메모 적중 > 0 과 `entry_fills>0 / closing_fills>0` 를 함께 단언(적중 0·체결 0 이면 이 테스트는 아무것도 시험하지 않는다 = 가드 도달성) |
| `test_three_datasets_replay_byte_identically_in_either_order` | `T/replay/test_driver.py` | ≥3심볼(BTC+ETH+SOL) 유니버스를 정/역순으로 나열 → run_id·리포트 byte-동일 (S04 축 유지, 메모가 심볼별 창을 한 사전에 섞어 담으므로 필수) |
| `test_the_histogram_memo_returns_what_a_fresh_computation_returns` | `T/levels/test_profile.py` | 메모 = `__wrapped__` 원함수와 동일값 · 두 번째 호출이 실제 적중(hits=1) · **한 필드만 바꾼 창은 다른 키** |
| `test_the_histogram_memo_is_bounded` | `T/levels/test_profile.py` | `maxsize` 가 선언 상수와 일치하고 유한(라이브 누수 방지) |

끄는 손잡이를 **프로덕션에 만들지 않았다**(env 토글·test-only 메서드 금지). on/off 는 순수 함수의
`__wrapped__` 로 되돌려 재는 것이 유일한 방법이고, 그래야 두 런의 `runtime_source_digest` 가 같아
run_id·sha 를 바이트로 비교할 수 있다.

---

## ⑤ 변경 파일

| 파일 | 변경 |
|---|---|
| `00_auto_trade/src/auto_trade/levels/profile.py` | **+27/−1** — `_range_overlap_histogram` 에 `lru_cache(256)` + 상한 상수 + 근거 docstring(실측 수치 인용). 시그니처의 `Sequence`→`Tuple` 은 호출부(`build_volume_profile:350`, 유일 호출자)가 이미 튜플을 넘기던 사실의 명시화 — 리스트를 넘기는 새 호출자는 `TypeError` 로 **크게 실패**한다(조용한 통과 없음) |
| `tests/auto_trade/levels/test_profile.py` | +49 — 메모 동일성·키 정밀도·상한 테스트 3건 |
| `tests/auto_trade/replay/test_driver.py` | +75 — 생애 창 on/off 동일성 · ≥3심볼 정/역순 byte-identity |
| `01_flow_V3/11_replay/research.md` | +63 — "S06 baseline(S05 후)" 절(1심볼 배분표 + 3심볼) · 구 프로파일의 cumtime 오염 정정 주석 · 채택 결과와 다음 1순위 |

**새 파일 0.** 계약이 허용한 `P/replay/cache.py` 는 만들지 않았다(측정이 그 후보를 지지하지 않았다).
`P/observe/builder.py`·`P/replay/driver.py` 는 구현·측정 후 **되돌려 diff 0** 이다.

---

## ⑥ 검증

지정 스위트:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider \
    tests/auto_trade/replay tests/auto_trade/levels tests/auto_trade/observe tests/auto_trade/learn
```
```
1916 passed in 309.77s (0:05:09)
```

전체 회귀:

```
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/auto_trade
6894 passed, 1 skipped in 740.05s (0:12:20)
```

안전 불변식:

```
& .\.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS
```

---

## ⑦ 미해결 · 남은 위험

1. **다음 1순위는 측정돼 있고, 이 슬라이스의 쓰기 집합 밖이다 — `observe/indicators.py`.**
   `wilder_adx` 70.8s(8.5%) + `hurst_exponent` 36.2s(4.4%) = **런의 약 13%**. `wilder_adx(series, period)`
   는 확정봉 창 + 정수 주기의 순수 함수이고(`indicators.py:67`), 호출부 `warmed_wilder_adx`
   (`:165-171`)가 이미 **튜플 접미**를 만들어 넘긴다 — 즉 이번과 **똑같은 내용-키 메모가 그 자리에
   그대로 들어간다**. 계약이 ⓐ로 지목한 "확정봉 프레임 캐시"의 실제 알맹이가 여기 있다:
   `observe/builder.py` 안에 남아 있던 몫은 실측 0.4%뿐이었고, 프레임 조립 비용의 본체는
   `classify_market_conditions`(→ ADX 50회/틱 · Hurst)다. **`P/observe/**` 를 소유하는 슬라이스 1개면
   이번과 같은 방식으로 회수된다.**
2. **캐시 상한의 라이브 실측 부재.** `maxsize=256` 의 RAM 비용은 리플레이 1심볼에서 실측했다
   (아래 ② 표). 라이브 6심볼·수일 연속은 **미측정**이다(상한 추정치는 코드 주석에 근거와 함께 적어
   두었다). 라이브 기동 시 RSS 를 한 번 대조해야 한다.
3. **적중률의 스텝 의존성 미측정.** 82%는 5m 스텝 실측값이다. 1m 스텝이면 오르고 4h 스텝이면
   내려가지만 재지 않았다 — 다른 스텝의 성적표에 이 수치를 옮겨 쓰면 안 된다.
4. **런당 고정비의 실체가 바뀌었다(새 발견, 미해결).** `close_store` 는 0.002s 로 문제가 아니었고,
   대신 **심볼별 시리즈 색인**이 5년 창의 지배적 고정비다: 첫 스캔 틱에서 `transport._closed_bars`
   가 각 (심볼, interval) 의 close_time 좌표 배열을 처음 만든다(1m 만 심볼당 260만 행). 실측 —
   3심볼 5년 창의 **첫 틱 하나가 런의 대부분을 먹는다**(프로파일러 없이도 첫 틱 안에서 심볼 1개만
   스캔을 끝낸 상태로 수십 분 경과; cProfile 을 걸면 CPU 844s 를 쓰고도 첫 틱을 못 넘겼다).
   *경합 하 측정이라 절대값은 상한으로만 읽는다.* 좌표 배열의 생산자는 `replay/loader.py`
   (이 슬라이스의 쓰기 집합)라 **디스크 캐시화가 가능**하지만, 이번 측정 예산으로는 구현+증명을
   넣을 수 없었다. **배치 스윕(19런)이 이 비용을 19번 낸다** — ⓓ 병렬화보다 먼저 볼 값일 수 있다.
5. **ⓓ 배치 프로세스 병렬 미착수** — 안전 조건은 확인했고(③), 채택엔 19전략 스윕 2회(6~12h)가 든다.
6. **프로파일 하니스의 구조적 한계.** 스캔이 스레드풀이라 단일 `cProfile` 의 cumtime 은 오염된다.
   레인별 배분이 필요하면 스레드별 프로파일러(`threading.setprofile`)를 붙여야 한다 — 이번엔
   tottime 으로 우회했고, 그 대가로 "이 함수가 저 함수의 몇 %" 같은 트리 질문에는 답하지 못한다.
7. **모델-독립 검수 없음** — `self-reviewed, no cross-model`. codex/grok 교차 REFUTE 미수행.
8. **커밋하지 않았다**(지시). 동시 작업자 S12 의 파일은 읽지도 고치지도 않았고, `git stash/checkout/
   revert` 를 쓰지 않았다. 되돌린 두 후보는 **손으로 원문 복원**했고 `git diff` 로 diff 0 을 확인했다.


## ⑧ Codex 인수 검수 (2026-09-09, Fable 한도 이후)

원 구현을 덮어쓰지 않고 이어받았다. Popper(researcher)가 dirty 소유·실행 연결을 확인했고,
Boole(test-auditor)가 캐시 키·시점 가드·기존 테스트 assertion을 읽었다. 가속 산술의 추가 결함은
확인되지 않았으나 보고서/체결만의 동일성 검증은 관리·복기 평면을 직접 비교하지 않았다.

**Applied now:** `test_the_s06_histogram_memo_cannot_change_a_traded_run`에 같은 생애 창의
`manage_decisions`, `exit_reviews`, `position_excursions` 전 행 비교와 각 평면 비어 있지 않음을
추가했다. 테스트는 원 캐시를 실제 적중시킨 뒤 `__wrapped__` 경로와 비교한다.

**이번 세션 실검증:** Windows `.venv-win/Scripts/python.exe -B -X utf8 -m pytest -o addopts='' -q
-p no:cacheprovider --basetemp %TEMP%/crypto-v2-s06-parity-20260909 tests/auto_trade/replay/test_driver.py
-k 's06_histogram or three_datasets_replay'` → **2 passed, 87 deselected in 28.72s**.
초기 교차 스위트(levels/entry/app/infra/learn)는 **110 passed in 9.93s**.

기존 CPU −23.8%/−11.1%와 RAM +8.5/+7.2MB는 위 ②의 이전 실측이다. 이번 인수에서는 그 대형
측정을 반복하지 않았으므로 새 호스트 성능 측정으로 인용하지 않는다. ADX/Hurst·초기 색인·배치
병렬화가 남아 S06 전체는 진행 중이다. 실제 재생은 임시 경로만 사용했다.

**최종 통합 회귀:** S06·S10·S12를 함께 검증한 `tests/auto_trade` + Desk + 일일 복기 전체는
**7194 passed, 1 skipped in 629.60s**. 실행 전후 소스·테스트 645파일 변경 0.
명령·공통 증거는 [S12 세션 (12)](session_20260909_s12_total_cost_execution.md)에 기록했다.
