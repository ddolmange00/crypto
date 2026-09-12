# S06 Sol — 닫힌 봉 ADX 계산 캐시의 한정 측정과 제안

2026-09-11. 역할은 source-read-only 검수/제안입니다. **다음 최소 후보는 `warmed_wilder_adx`의 기존 불변 suffix에만 붙이는 유한 ADX 캐시**입니다. 36개 연속 분 좌표에서 ADX 요청은 1,764회 그대로였고 실제 계산은 49회로 줄었으며, 전체 conditions 결과와 반올림 전 지표 출력 digest가 일치했습니다. 구현 판단은 lead가 소유합니다. 엔진·테스트·계획·S11 파일을 수정하지 않았습니다.

**증거 상태는 부분 완료입니다.** 유일한 probe는 계산·프로파일·동일성 검사를 마친 뒤, 최종 `bootstrap` 모듈 미수입 assertion에서 exit 1로 끝났습니다. 이를 PASS로 바꾸거나 재실행하지 않았습니다. 아래에 실패 원인과 유효한 측정 범위를 구분합니다. 전체 S06 완료, 전체 리플레이 동일성, 안정적인 가속률은 이번 결과로 주장하지 않습니다.

`P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/auto_trade/`입니다. 아래 소스 line은 현재 worktree 기준이며 관련 8개 파일은 frozen B와 바이트로 같습니다.

## 실제 계산과 이미 존재하는 캐시

| 경로 | 확인한 현재 계약 | 제안과의 관계 |
|---|---|---|
| `P/observe/capture.py:435`, `:486` | H1을 `candle_admission_bound` 이하로 자른 뒤 conditions에 전달. H1 최소 이력은 `:111`의 495봉 | 입장 시점 검사와 capture 호출을 매번 유지 |
| `P/observe/conditions.py:700`, `:747` | 매 호출마다 future candle 검사, dials 해석, regime/overlay/evidence/시점 계산 | conditions 전체 결과를 캐시하지 않음 |
| `P/observe/conditions.py:516`, `:461` | 현재 regime용 ADX 1회 | 순수 값만 재사용 가능 |
| `P/observe/conditions.py:560`, `:599`, `:603` | 마지막 48개 prefix에서 ADX 축을 각각 다시 읽어 revision과 entered_at 계산 | 48개 시점 전부 평가. 이 부분을 축약하거나 Hurst 축 의미를 바꾸지 않음 |
| `P/observe/indicators.py:165` | period 검증/최소 10p 이력을 확인하고 `tuple(series)[-required:]`를 raw ADX에 전달. period 14는 140봉 | 이미 불변 키를 만드는 최소 연결 지점 |
| `P/observe/indicators.py:67` | high/low/previous close로 DM/TR→Wilder smoothing→DX→ADX. 인자 밖 실행 상태 없이 float 또는 None 반환 | 산술 순서와 raw `Sequence[CandleBar]` API를 보존 |
| `P/observe/conditions.py:525`, `P/observe/indicators.py:419`, `:327` | 481종가→480 log returns→lag 10..50의 Hurst. 현재 프레임당 1회 | 전체 Hurst 결과 캐시는 inspected functions에 없음. 이번 후보에서는 계산 그대로 |
| `P/observe/indicators.py:287` | `anis_lloyd_expected_rs(length)`에 기존 `lru_cache(512)` | Hurst의 길이별 귀무 기대값만 캐시. 실제 R/S 계산 캐시와 구분 |
| `P/levels/profile.py:68`, `:71`, `:354` | VPVR histogram `lru_cache(256)`와 매번 실행되는 closed-candle validation | 이미 구현된 S06 부분. 신규 제안으로 중복 계산하지 않음 |

이 workload의 조건 분류기 자체는 **49 ADX 요청/호출 = 현재 1 + 과거 48**입니다. 기존 세션의 약 50회/틱은 다른 호출자까지 있는 리플레이 측정이며, 이번 microprofile에 그대로 옮기지 않았습니다. `P/manage/evidence.py:333`에는 raw ADX 직접 호출이 있고 `:344`에는 Hurst 호출이 있습니다. 이번 후보는 그 raw ADX 경로까지 감싸지 않습니다.

기존 warmed ADX의 다른 소비자는 `P/weapons/RF1_band_fade_scalp/detectors.py:400`, `RF4_funding_fade_scalp/detectors.py:183`, `RF6_lsr_flat_funding_scalp/detectors.py:174`, 그리고 `C2_bear_continuation_swing/detectors.py:68`의 alias→`:267`입니다. `P/strategy/pattern_primitives.py:15`의 re-export 경로도 유지해야 합니다. 이 호출자들의 실제 런 성능은 이번에 측정하지 않았습니다.

## 한 번 실행한 고정 측정

방법론은 `pipeline/results/session_20260909_s06_replay_acceleration.md` 전체(측정 정정 4건 및 인수 검수 포함)와 `01_flow_V3/11_replay/plan.md`의 기존 S06 잔여를 확인했습니다. 기존 VPVR 이득·다중 스레드 cumtime·과거 호스트 노이즈 바닥을 이번 성능 수치로 재사용하지 않았습니다.

입력은 보존된 `s12_ab/inputs/ETHUSDT_2026-08-02_2026-09-09_MODEL_DEPTH`의 H1 zip 21개, 총 **33,371 bytes**입니다. 각 zip의 SHA-256/크기를 manifest와 대조한 뒤 기존 `_parse_kline_csv`(`P/replay/loader.py:1097`)와 순수 `klines_to_candles`(`P/observe/sources/binance_rest.py:369`)를 재사용했습니다. 다운로드·대형 시리즈 색인·운영 DB 조회는 없습니다.

창은 tail과 같은 시작인 **2026-09-09 19:47 UTC부터 20:22 UTC까지 36개 연속 1분 좌표**입니다. 각 좌표마다 실제로 닫힌 495봉을 전부 전달합니다. 20:00 경계 양쪽에서 2개 서로 다른 H1 창이 나왔고, 매 창의 cadence/닫힘을 검증했습니다. 이는 **36개의 5초 MODEL driver tick을 재생한 것이 아니라** conditions의 한정 입력 창입니다. 모든 비교 pass는 같은 36좌표·같은 candles·같은 인자를 사용했습니다. funding/event/cascade는 미주입이며 전략·체결·보호·학습 레인은 이 probe의 호출 대상이 아닙니다.

실행은 아래 명령 **한 번**입니다. 표준 출력/실패 원문은 [sol_run.log](sol_run.log), 사전 고정 범위는 [sol_started.json](sol_started.json)에 있습니다.

```powershell
& .venv-win/Scripts/python.exe -B -X utf8 pipeline/results/session_20260911_algorithm_continuation_bundle/s06_profile/sol_microprofile.py
```

단일 프로세스에서 ①unprofiled 원본 36회 ②unprofiled ADX 캐시 후보 36회 ③원본 cProfile 36회를 실행했습니다. 합계 **108 classifier 호출**, 다른 후보 탐색·재실행은 없습니다. 캐시는 process-local 임시 wrapper이며 소스 수정이 아닙니다. 후보가 실제 연결되는 warmed 호출마다 140봉 튜플/int period임을 단언했습니다. 두 unprofiled arm 모두 원래 Anis-Lloyd 캐시는 비운 상태로 시작하고, 동일한 지표 기록 wrapper를 사용했습니다.

| 항목 | 원본 | ADX 캐시 후보 |
|---|---:|---:|
| classifier 호출 | 36 | 36 |
| ADX 요청 / 서로 다른 내용 키 | 1,764 / 49 | 1,764 / 49 |
| 실제 raw ADX 계산 | 1,764 | 49 |
| 새 ADX 캐시 hit / miss / currsize / 상한 | 미사용 | 1,715 / 49 / 49 / 512 |
| 실제 Hurst 계산 / 서로 다른 입력 | 36 / 2 | 36 / 2 |
| 기존 Anis-Lloyd 캐시 hit / miss | 1,435 / 41 | 1,435 / 41 |
| 프로세스 CPU, 프로파일러 없음 | 0.250000 s | 0.203125 s |
| 벽시계, 동시 B 실행 환경 | 0.251003 s | 0.200411 s |

호출 제거는 **1,715/1,764 = 97.22%**입니다. CPU 차이는 **0.046875 s**, 점 추정으로 18.75%지만, 단일 짧은 측정이고 CPU 값의 양자화도 보여 확정 가속률로 채택할 근거는 부족합니다. 같은 프로세스의 동일 순서 arm 비교라 순서/CPU cache 효과도 분리하지 않았습니다. 전체 B 런 CPU의 18.75% 절감이나 cohort 확보 시간 단축을 뜻하지 않습니다.

별도 동일 창 cProfile은 thread_count=1, process CPU **0.953125 s**, 벽시계 **0.941939 s**, 자기 시간 총합 **0.935584 s**입니다. 기본 C timer를 사용했고 Python `process_time`을 프로파일 이벤트 타이머로 연결하지 않았습니다. 아래는 가산 가능한 **tottime만**이며 부모/자식 cumtime 비중은 없습니다. instrumentation 때문에 원본 unprofiled CPU보다 크게 늘어난 점도 그대로 남깁니다.

| 함수 | 실제 호출 | 자기 시간 |
|---|---:|---:|
| `indicators.wilder_adx:67` | 1,764 | 0.257968 s |
| `indicators.hurst_exponent:327` | 36 | 0.127007 s |
| `conditions._vol_shock_timeline:408` | 36 | 0.032065 s |
| `indicators.warmed_wilder_adx:165` | 1,764 | 0.004655 s |
| `conditions._entered_at_and_revision:560` | 36 | 0.003941 s |
| `indicators.anis_lloyd_expected_rs:287` | 41 misses | 0.000059 s |

전체 함수별 자기 시간/호출 수는 [sol_profile.json](sol_profile.json), 원본 cProfile 자료는 [sol_baseline.prof](sol_baseline.prof)입니다. 양쪽의 36개 실제 결과는 [sol_baseline.json](sol_baseline.json), [sol_candidate.json](sol_candidate.json)에 보존했습니다.

## 동일성과 실패를 구분한 증거

전체 결과는 regime뿐 아니라 overlays/evidence/entered_at/revision을 포함합니다. 반올림한 evidence 문자열만 같아 보이는 것을 피하도록 각 raw ADX·Hurst 반환 float는 `float.hex()`로 별도 digest를 비교했습니다.

| 대상 | 양쪽 동일 SHA-256 |
|---|---|
| 36개 conditions 결과 | `fa6eb08ec41583f550f2387e6e4754e2093aba42f962fd55e05f372daa787bca` |
| raw ADX 출력열 | `a0d3269a0e3d07d2c52c7337923019432987eae13754595f414fcdb5efd5fe87` |
| raw Hurst 출력열 | `81c535c70bb0c16ed59f7e836d2a2c1e2c489cc0ddd700963350125f69216f03` |

입력 manifest SHA-256은 `dd1644a327f356430316bba3a219c7a92a392deaa6e81be60d7c765c2200647e`, 입력 창 schedule SHA-256은 `f12afb84016cb9b1a0c634aaf07a6f713c038600d838cba20c2c78d4861bebaf`입니다. 실제 archive별/창별 hash와 시각은 [sol_inputs.json](sol_inputs.json)에 있습니다.

실패 위치는 [sol_microprofile.py](sol_microprofile.py)의 line 271입니다. line 225~230의 두 arm 동일성, line 260의 profile 결과 동일성, line 264~270의 소스·입력 불변과 단일 스레드·frozen import 위치 검사는 그 전에 통과했습니다. 그 뒤의 `auto_trade.app.bootstrap not in loaded` 조건은 성립하지 않았습니다. 정적 경로는 `P/replay/__init__.py:16`의 transport import → `P/replay/transport.py:129`의 `app.venue_bracket` import → `P/app/__init__.py:9`의 bootstrap re-export입니다. loader를 재사용하며 따라온 기존 패키지 import 경로를 probe가 과도하게 금지한 것입니다.

**이 실패를 삭제하지 않았습니다.** `sol_verification.json`은 작성 지점에 도달하지 못해 없습니다. socket/DB 연결·subprocess·thread start는 import 전부터 차단했고 모든 쓰기는 s06_profile 하위로 제한했습니다. probe는 `build_runtime`이나 `run_replay`를 호출하지 않았습니다. 실패 후에는 계산 재실행 없이 파일 hash만 다시 읽었습니다. frozen B **329파일**, 관련 현재 소스 **8파일**, 소비 zip **21개**가 모두 불변/일치한 결과와 산출물 hash는 [sol_integrity.json](sol_integrity.json)에 남겼습니다. 이 상태를 전체 probe PASS로 보고하지 않습니다.

## lead가 판단할 최소 구현 계약

권고 disposition은 **한정 구현 후보로 전달, 아직 미적용**입니다. 필요한 생산 코드 범위는 `P/observe/indicators.py` 한 파일입니다.

1. `warmed_wilder_adx`의 period 검증과 최소 이력 검사를 그대로 두고, 기존 `tuple(series)[-required:]`를 private cached helper로 전달합니다. 제안 시그니처는 `_cached_wilder_adx(series: Tuple[CandleBar, ...], period: int) -> Optional[float]`, wrapper는 `lru_cache(maxsize=512)`, 몸체는 현재 raw `wilder_adx(series, period)` 호출뿐입니다. 512는 이번 probe의 유한 후보 상한이며 다심볼 포화 RAM 실측으로 확정한 값은 아닙니다.
2. raw `wilder_adx`의 산술/호출 계약과 `Sequence` 입력 지원은 그대로 유지합니다. raw 함수를 직접 decorator로 감싸면 list 호출이 깨지고, 캐시 키의 `14 == 14.0` 동등성 때문에 검증 전에 잘못된 타입이 적중할 여지도 있어 이 제안과 다릅니다. validated warmed suffix 다음의 private helper가 경계입니다.
3. 키는 기간과 **전체 frozen CandleBar 튜플의 값**입니다. `P/observe/models.py:172`의 frozen dataclass는 시각/OHLCV/선택적 거래량 필드를 담고, `:194`에서 유한성·양수·순서를 검증합니다. 같은 마지막 시각만으로 키를 만들지 않아 과거 봉 수정, 다른 period, 다른 창 내용은 새 계산이 됩니다. 반환값은 float/None라 caller가 캐시 결과를 변경할 수 없습니다.
4. 동일 prefix의 ADX seed/smoothing 순서를 유지합니다. 하나의 장기 누적 ADX로 48개 별도 140봉 초기화를 대체하면 부동소수점/seed 의미가 달라질 수 있으므로 이번 최소안에 포함하지 않습니다. 모든 tick·보호·학습·48개 시점 평가는 유지하고 cache hit에서 산술만 재사용합니다. 새 policy dial/ON-OFF env가 필요하지 않습니다.

리스크는 캐시 키 해싱/값 비교 비용, 다심볼 LRU 퇴출, CandleBar 강한 참조의 RAM, 동시 첫 miss의 중복 계산입니다. 이 microprobe는 두 arm에서 같은 CandleBar 객체를 재사용했으므로, capture가 매번 새 동등 객체를 만드는 경우의 hash/equality 비용까지 대표하지 않습니다. 49개 키만 사용해 512개 상한 포화/RSS도 **미측정**입니다. 이들은 값 정확성 및 실환경 성능 검증 대상으로 남깁니다.

Hurst는 36번 중 입력 2개라는 재사용 기회가 있지만, 이번에는 memo 전후 측정을 하지 않았습니다. 기존 length-only 캐시는 이미 적중 중입니다. Hurst 전체 캐시를 넣으려면 list 입력을 유지하는 tuple adapter와 min/max lag를 포함한 별도 계약이 필요하므로 이번 최소 후보와 묶어 채택하지 않습니다. 초기 색인·배치 병렬은 중앙 계획에 남은 기존 의존성이며 이 작업에서 새로 수행하지 않았습니다.

## 구현 시 필요한 검증 — 이번에는 미실행

- **단위 계약:** 유효한 list/tuple, 139/140봉 경계, period 2/14/다른 유효값, bool/float/잘못된 period, 평탄·degenerate None, 새 동등 CandleBar 객체의 실제 hit, 같은 시각의 OHLC/이전 close 수정 miss, period 변경 miss, 513개 이상 서로 다른 창 퇴출 후 원본과 float bit 동일성. 모든 CandleBar 내용 필드로 키가 분리되는지와 유한 상한을 검증합니다. 기존 `T/observe/test_indicators.py:117`, `:123`의 warm-up/prefix 계약을 유지합니다.
- **시간과 분류기:** warm hit 후 future candle 전달도 계속 거절(`T/observe/test_conditions.py:542`), 정각 양쪽·short/empty·동일 watermark 내용 수정·회전한 창에서 전체 conditions equality. `:552`의 48봉 revision, `:577`의 ADX-only timeline, `:602`의 Hurst 1회 계약을 유지합니다. 모든 48 prefix가 계속 평가되는 assertion이 필요합니다.
- **소비자:** RF1/RF4/RF6/C2 및 raw ADX를 쓰는 manage evidence의 기존 assertions와 re-export identity(`T/observe/test_conditions.py:370`)를 확인합니다. shared cache를 초기화/재적재해도 실제 값이 바뀌지 않아야 합니다.
- **종단 동일성:** lead가 구현한 동일 frozen 소스에서 private helper의 cached/uncached 경로만 대조합니다. 소스 바이트가 다른 트리의 run_id/report hash를 직접 비교하지 않습니다. 기존 `T/replay/test_driver.py:3334`의 생애 하니스를 활용해 report/fills뿐 아니라 `:3356`의 manage_decisions/exit_reviews/position_excursions 전 행을 비교하고 각각 실제 행이 있음을 요구합니다. 다심볼 정·역순(`:3368`), 전체 시간 좌표·보호·학습 평가가 보존돼야 합니다.
- **성능 채택:** 나중에 새 동등 봉 인스턴스·다심볼 캐시 포화·메모리까지 포함하는 고정 창에서 프로파일러 없는 process CPU를 비교합니다. 이번 단일 subsecond pair와 원래 S06의 ±3% 노이즈 수치를 섞지 않습니다. 보호/학습 생략이나 step 확대를 성능 후보로 사용하지 않습니다.

실행된 것은 위 한 번의 순수 계산 probe와 파일 무결성 읽기뿐이며, pytest·전체 리플레이·운영/경제 실험은 실행하지 않았습니다.
