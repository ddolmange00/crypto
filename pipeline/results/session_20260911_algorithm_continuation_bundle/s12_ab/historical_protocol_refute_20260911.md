# S12 historical protocol — independent quant/PIT REFUTE

대표님, **획득 범위는 타당하지만, 현재 frozen report에는 정확한 자정 시작에서 첫 평가일 손익을 제외하는 S1이 있습니다.** 기존 driver/experiment 인자로 요청한 UTC 시간축은 표현할 수 있습니다. 다만 현재 보고서는 그 정확한 7일창을 6일로 산출하므로, 이 상태를 완결 KST 7일 경제 비교로 승인할 수 없습니다.

본 검토는 inherited Astra sidecar의 독립 읽기 검토입니다. 생산 source/test/plan 수정, DB 열람·연결, 네트워크, archive payload/운영 runtime/collector/다른 agent 실행은 하지 않았습니다. `safe-probe`의 순수 계산 경계를 적용했고 Python audit hook으로 DB·socket·subprocess와 허용 prefix 밖 쓰기를 거부했습니다. 결과물은 이 파일과 `historical_protocol_refute_20260911*`뿐입니다. 전체 엔진·소비자 회귀는 lead 소유이며 여기서 다시 실행하지 않았습니다.

## 1. 새로 재현한 S1 — 시작 자정 소실, 첫날 P&L이 기준선으로 이동

**Disposition: independent accepted / lead correction required.** 기존 all-history 미측정 cohort 한계와 다른 보고서 시각 변환 결함입니다. S0 주문/PIT 소비 경로의 미래 입력 사용은 이번 probe에서 입증하지 않았습니다.

- `replay/report.py:1343–1357`의 `_kst_midnights(start,end)`는 순간 timestamp(ms)를 그대로 `replay/universe.py:308–320`에 전달합니다. 그 함수가 비교하는 값은 **자정 순간 − 1ms 좌표**입니다. 시작이 정확한 자정이면 해당 좌표가 lower bound보다 1ms 작아 탈락합니다.
- `report.py:1402–1408,1509–1513`은 반환된 첫 자정을 기준선으로 사용합니다. 따라서 첫날 전체 손익이 baseline으로 흡수됩니다. `experiment.py:342–385,725–733`은 그 곡선에서 나온 날짜만 통계로 전달합니다. 양팔 모두 잘못된 같은 창이면 기존 양팔 window/count equality 검사를 통과할 수 있습니다.
- 현재/frozen `report.py` SHA256 = `b1a3543b190eafb0512afebc090508312fed84b98be19a4df3399106f878844b`.

| 실제 입력 window | 실제 출력 | 올바른 계약 |
|---|---|---|
| UTC Sep02 15:00 → Sep09 15:00 | baseline Sep03 15:00 UTC; KST Sep04~09 **6일** | baseline Sep02 15:00 UTC; KST Sep03~09 **7일** |
| UTC Sep03 15:00 → Sep10 15:00 | KST Sep05~10 **6일** | KST Sep04~10 **7일** |
| 종료 E−1ms | E 자정을 포함, 평가창 밖 순간 포함 | E 자정 제외 |
| 첫날에만 −100 손실, seed 10,000 | baseline 9,900; 6일 로그수익 합 0 | 첫날 손실을 포함한 7일 곡선 |

증거:

- [±1ms / 두 후보 10개 실제 출력](historical_protocol_refute_20260911_midnight_probe.json), SHA256 `39e46132169bdb732e148076c74720951fca289c9e9f9a010416066b869edd4f`.
- [첫날 손실의 실제 소실](historical_protocol_refute_20260911_firstday_probe.json), SHA256 `136bafb6c13deed45f41db454e76cdb1cee353e1755956aa7176b14faa08e9ba`.
- 둘 다 **synthetic pure function 재현**입니다. 역사 수익률·실제 maker 성과 자료가 아닙니다.

기존 path에 맞는 보완 OPTION은 report의 instant→coordinate 계약을 바로잡는 것입니다. 일반적인 inclusive `[start,end]`라면 정수 ms 좌표 lower는 `ceil(start_ms)−1`, upper는 `floor(end_ms)−1`이며, 반환된 순간도 `start <= at <= end`여야 합니다. 실제 구현은 lead가 소유합니다. 필수 검증 벡터는 정확한 양 끝 자정, 시작+1µs, 종료−1µs/−1ms, UTC/KST 동등 순간, 무거래 7일, 첫날 fee/P&L·파산 보존입니다.

시작을 임의로 더 앞당겨 보고서 행 수만 7로 만드는 것은 이 프로토콜의 해결책이 아닙니다. runtime이 평가창 이전에 상태·주문·측정을 생산하고 그 손익을 baseline에서 제외할 수 있기 때문입니다. report 공통 수정 시 frozen 양팔의 해당 source를 동일하게 재동결하고 새 SHA/회귀 증거를 남겨야 합니다. 329 파일 동결 자체가 변경 전 결함을 정당화하지는 않습니다.

기존 `test_report.py:1735,1848,1893,1907`은 자정 사이의 시작·결측·파산을 검증하지만 이 exact-start 변환 반례를 막지 못했습니다. 기존 경제 REFUTE 산출과 `07_execute/plan.md`에서 이 특정 좌표 결함은 찾지 못했습니다. 최초 geometry probe의 “7일” assertion 실패로 발견했고, 원 소스의 실제 6일 출력을 별도 JSON에 확정한 뒤 전체 순수 probe를 완료했습니다.

## 2. 최근 공통 발행일에서 파생하는 일반 공식

Lead의 CHECKSUM metadata 결과에 따라 **D=2026-09-09**를 고정합니다. Sep10 미발행을 이유로 한 이동이며 P&L/가격 성과를 보고 선택한 창이 아닙니다. metadata GET은 lead가 수행했고 이 sidecar는 독립 네트워크 확인을 하지 않았습니다.

`D`를 마지막 완결 KST 평가일과 그 종료를 포함하는 마지막 UTC archive 날짜로 두면:

```text
E = D 15:00:00 UTC = (D+1) 00:00:00 KST
S = E - 7 days
OHLC minimum = S - 40 days
O = UTC midnight of date(OHLC minimum)
raw daily days = date(O) .. D inclusive = 48 days
prior 1m mark seed = date(O) - 1 day
tape UTC days = date(S) .. D inclusive = 8 days
KST economic labels = D-6 .. D inclusive
```

| 최종일 D | 평가 UTC S → E | KST 7일 | 40일 OHLC 하한 | 일별 OHLC 시작 | 1m mark seed | tape |
|---|---|---|---|---|---|---|
| Sep10, superseded metadata candidate | Sep03 15:00 → Sep10 15:00 | Sep04~10 | Jul25 15:00 | Jul25 00:00 | Jul24 | Sep03~10 |
| **Sep09, selected** | **Sep02 15:00 → Sep09 15:00** | **Sep03~09** | **Jul24 15:00** | **Jul24 00:00** | **Jul23** | **Sep02~09** |

현재 획득 범위 Jul24~Sep09와 Jul23 1m mark는 이 계약과 맞습니다. raw Jul24 00:00부터 S까지 가용 OHLC 길이는 **40일 15시간**입니다. archive publish lag 상수 `dataset.py:99,355–356`은 최근일 기본 계산일 뿐, 명시한 `end_date=D`를 강제로 이틀 지연시키지 않습니다. 날짜 선택의 증거는 lead CHECKSUM 결과와 최종 선언입니다.

## 3. CLI, warmup, max_ticks — 실행 가능한 정확한 시간축

`driver.run_replay`는 start/end **UTC candle-close 날짜**를 받습니다(`driver.py:607–643,646–672,807–825`). 시각 인자가 아닙니다. `experiment.run_experiment`와 CLI는 날짜 인자를 받지 않고 `step/warmup_ticks/max_ticks`만 각 arm에 전달합니다(`experiment.py:206–213,490–509,745–775`).

현재 경로를 유지하는 OPTION:

1. 두 arm에 같은 정확한 5개 manifest, 같은 기본 bundle/config, 같은 warmup/N을 전달합니다.
2. 완전한 공통 bar-close 정렬축을 `B`라 하면 `cS=S_epoch_ms−1`, `cE=E_epoch_ms−1`가 모두 B에 존재해야 합니다. `warmup_ticks = index(B,cS)`입니다. 단순 일수 곱 대신 실제 교집합 index를 대조합니다.
3. `N = | (bars ∪ 실제 funding 좌표 ∪ KST 자정 좌표 ∪ passive grid) ∩ [cS,cE] |`. 이것을 `max_ticks`로 사용합니다. 날짜/정산 timestamp로 결정하고 성과로 조정하지 않습니다.
4. 최종 보고서의 실제 `window_start==S`, `window_end==E`, `planned_total==N`와 수정된 daily calendar `Sep03..Sep09`를 모두 대조합니다.

완전하고 정규적인 48일 공통 봉이라는 **가정**에서 두 날짜 후보에 공통인 값:

| step | 전체 48일 bar axis | warmup_ticks | 평가창 bar 좌표, 양 끝 포함 | tape 존재 시 5초 grid |
|---|---:|---:|---:|---:|
| 1m | 69,120 | **58,499** | 10,081 | 120,961 |
| 5m, experiment default | 13,824 | **11,699** | 2,017 | 120,961 |
| 15m, driver default | 4,608 | **3,899** | 673 | 120,961 |

`40d15h / step − 1`인 이유는 첫 candle close가 O+step−1ms이고, runtime 시각은 close+1ms이기 때문입니다(`driver.py:1915–1928`). warmup을 1 크게 주면 시작 자정을 지나갑니다. 4h step처럼 S 자체가 bar 경계가 아닌 경우에는 이 index 계약을 만족하지 않으므로 해당 step으로 대체하지 않습니다.

**N=120961을 확정값으로 쓰면 안 됩니다.** 기본 cadence는 `min(entry 5s, passive poll 10s)=5s`입니다(`app/types.py:51,71`, `driver.py:842–861`). 실제 fundingTime이 +13ms인 좌표 하나만 추가해도:

- `max_ticks=120961` → E−5초에 종료.
- `max_ticks=120962` → 정확히 E에 종료.
- 같은 실제 정산 시각의 심볼 중복은 set union에서 하나가 됩니다. 8시간 정산을 가정해 개수를 만들지 않습니다.
- dynamic deadline은 예정 축 이후 `_drive`가 추가하며 `max_ticks`에 포함되지 않습니다(`driver.py:1111–1145`). A/B별 실제 tick 수가 달라도 정책 결과에 따른 차이일 수 있습니다. 공통 외생 예정축과 window를 동일하게 유지합니다.

반대로 cap 생략은 E 이후 **9시간**을 더 실행합니다. 정규 축에서는 127,441 planned ticks가 됩니다. 현재 버그 상태의 daily curve는 정확한 창과 똑같이 6일이며, 자정 변환 수정 후에도 둘 다 7일이 될 수 있습니다. **daily 행 수만으로 초과 실행을 감지할 수 없습니다.** 앞선 중간 설명의 “현재 7일 출력”은 본 실제 probe에 따라 6일로 정정합니다.

검토용 CLI 핵심 인자는 `--step 5m --warmup-ticks 11699 --max-ticks <actual timestamp-union N>`입니다. 기존 launcher에서 `--datasets`에 manifest 5개를 모두 전달하고, arm source는 `enrollment_arms/arms/{A,B}/00_auto_trade/src`입니다. `--trial-ledger`, `--campaign`, `--runs-root`, `--out`은 기존 experiment 필수 인자입니다. **명령은 실행하지 않았고, N과 보고서 수정 검증 전 실행 준비 완료라고 주장하지 않습니다.** `--seed`는 bootstrap PRNG seed이며 계좌 seed가 아닙니다.

날짜 CLI를 추가하는 OPTION은 공통 orchestration 보완으로 가능하지만, start/end의 UTC 날짜 의미만 전달하면 시간 경계 문제는 그대로입니다. 현재 slice에서는 기존 인자와 실제 정렬축으로 표현 가능하므로 새 실행 경로나 env는 필요하지 않습니다.

## 4. 40일 OHLC와 측정 cold start는 다른 축

`driver.py:807–825`는 runtime 생성 전에 bar axis를 잘라냅니다. 그 후 `:899–905`에서 S의 새 clock, `:933–969`에서 새 runtime/store를 만듭니다. 따라서 warmup 구간에는 거래·cohort 생산 tick이 없습니다. 과거 OHLC는 transport의 인과적인 history suffix로만 접근합니다.

현 조립의 **순수 fetch-limit 계산** 결과는 `1m:8, 3m:146, 5m:145, 15m:146, 1h:500, 4h:155`입니다. 40일 이상 raw OHLC는 이 요구량을 충분히 덮습니다. 단 실제 파일 내부의 봉 누락·불완전 close는 다운로드 후 검증해야 합니다. 이 결과는 detector가 historical 경제 성과를 냈다는 뜻이 아닙니다.

측정 등록/root는 두 arm 모두 평가창 안에서 자연 발생해야 합니다. 첫 7개 **성숙·가용·동일 context 고유 root** 이후의 비용 소비와 adaptive 선택을 추적합니다. 7개는 전 시장·전 context를 합친 성공 횟수나 29 revision 수가 아닙니다. OHLC warmup을 측정 warmup으로 부르거나, 7개 root 이후부터만 P&L을 계산하면 안 됩니다. cold-start 기간의 거래·수수료·funding·대기 위험도 7일 경제 분모에 남깁니다.

Tape collector의 첫 조회는 해당 주문 accepted_at에서 시작합니다(`app/passive_tape.py:508–514`). 새 runtime에서 모든 acceptance가 S 이상이면 **Sep02~09의 검증된 연속 8개 UTC 일별 tape**로 조회 범위를 덮을 수 있습니다. 40일 tape는 이 이유로 필수이지 않습니다. 마지막 E는 Sep09 UTC 파일 안에 있으므로 Sep10 tape를 요구하지 않습니다. 창 마지막 미성숙 등록/root는 deadline/PIT 계약대로 남기며 그 성공 결과를 채우기 위해 평가 종료를 늘리지 않습니다.

## 5. 필요한 입력 coverage와 universe/shared-capital binding

| 입력 | 최소/현재 계획 | 실제 소비·거절 근거 |
|---|---|---|
| klines | core5 × Jul24~Sep09 × 1m,3m,5m,15m,1h,4h | `dataset.py:241–248`; `scan.py:518–564`; 공통 bar 교집합 `universe.py:234–261` |
| markPriceKlines | 같은 6TF·48일, 1m만 Jul23 seed 추가 | `dataset.py:428–435`; mark 기본 1m `driver.py:143`; 과거 funding charge mark `transport.py:941–965` |
| metrics | 5심볼 × 48일 | required `driver.py:134–139`; 내부 timestamp/필드 검증 별도 |
| funding | Jul/Aug 월 archive + Sep 실제 history와 coverage proof | 월 파일 미발행은 0 funding을 의미하지 않음 |
| aggTrades | 5심볼 × Sep02~09, 일별 checksum·연속 IDs | `loader.py:397–460`, `transport.py:650–703` |
| bookTicker / L2 | 이 프로토콜에는 실제 L2 없음, MODEL book | bookTicker는 optional/unloaded; 없다면 MODEL이라고 명시 |

중요한 현행 funding 경계: `driver.py:1382–1397`는 missing required partition을 검사할 때 **evaluation S/E를 전달하지 않습니다**. `loader.py:598–618`의 기존 captured-funding 대체 proof는 missing 월과 **전체 manifest**의 교집합을 덮어야 합니다. 이 manifest의 September는 **Sep01 00:00 ~ Sep09 23:59:59.999999 UTC**입니다. S~E만 덮는 capture는 부족합니다. 호출 체인에 이미 있는 정책이며 새 gap 제안이나 acquisition helper 변경 요청이 아닙니다.

`DatasetSpec.plan()`은 추가 aggTrades에도 전체 48일을 계획합니다(`dataset.py:417–446`). 따라서 lead의 48일 OHLC+8일 tape 구성은 각 파일의 실제 기간·원문 hash를 보존한 manifest로 표현해야 하며, 48일 전체 tape coverage라고 라벨링하면 안 됩니다. loader의 tape coverage는 실제 일별 PRESENT 파일에서 나오므로 평가 전의 tape 공백을 성공 자료로 채울 필요가 없습니다. metadata의 first/end 확인만으로 내부 모든 날짜·행 연속성을 증명할 수는 없습니다.

`infra/config.py:14–20`의 CORE_SYMBOLS는 BTC/ETH/SOL/XRP/BNB이며 DOGE는 제외됐습니다. 그러나 driver와 experiment는 **manifest에 실린 심볼로 기본 config를 재생성**합니다(`driver.py:778–785`; `experiment.py:557–568`). 1~4심볼 입력도 해당 subset config와 일치할 수 있으므로 “default core5”라는 설명만으로는 부족합니다. 정확히 5개, 중복 없는 심볼 집합 equality를 입력 선언에서 확인해야 합니다. 동일 심볼 2개 dataset은 `universe.py:156–168`에서 거절합니다.

단일 `build_runtime` → `build_fee_injected_stores` → `SqliteEffectStore` 조립이며 `shadow_seed_equity` 기본값은 **10,000 quote**입니다(`app/bootstrap.py:960–970`, `app/fees.py:146–150`, `infra/effect_store.py:941`). arm마다 하나의 계좌를 5심볼이 공유합니다. 심볼별 10,000을 합산한 50,000이 아닙니다. experiment는 각 arm의 실제 report seed를 quant report로 전달합니다(`experiment.py:215–219`).

`build_quant_report`는 비양수/비유한 seed를 거절하지만(`report.py:1982–1984`), ledger와 다른 양수 seed는 일반 API에서 warning입니다(`:2607–2613,3027–3033`). 이 프로토콜은 양팔 seed=10,000, shared ledger 일치, 개시 baseline/개시 fill 대사를 명시적으로 확인해야 합니다. 특히 정확한 S에 수수료가 이미 반영된 fill이 있으면 일반 report는 그 자정의 실제 equity를 baseline으로 쓰므로, 최초 seed→S bridge를 함께 대사해야 합니다. 이번 source binding에서는 A/B 차이가 최종 route 한 곳뿐이므로 다른 seed 설정이 발견된 것은 아닙니다.

모델북 기본은 spread 1bp, 10 levels, level step 1bp, level notional 50,000 quote입니다(`replay/book_model.py:63–98`). 코드의 등급 문자열은 **MODELED**입니다. `driver.py:1669–1707,1729–1739`의 tape source는 **ARCHIVE_EVENT_TIME_ASSUMED**이며 captured funding이 있으면 해당 가정축도 표시합니다. 실제 과거 receipt/L2/queue 우위를 입증한 것으로 승격하지 않습니다. 모델이 모든 심볼·날짜에서 보수적이라는 경제 보장도 이 값만으로는 성립하지 않습니다.

## 6. 수집·replay 없이 계산한 규모

- 48일 × 6TF × 2 candle series × 5심볼 = **2,880** daily candle slots.
- metrics 240 + prior 1m mark 5 + funding 월 15 = **3,140** 기본 file slots.
- 8일 tape × 5 = **40** 추가 slots → 총 **3,180**. 이 숫자는 존재/다운로드 성공 파일 수가 아닙니다. Sep funding 5개 미발행은 별도 proof 입력으로 해결해야 합니다.
- native DatasetSpec에 aggTrades를 전체 추가하면 **3,380** slots로, 필요하지 않은 40 warmup tape 일 ×5=200 slots가 늘어납니다. lead의 분리 범위가 이를 피합니다.
- 완전한 정규 candle 행 수는 48일 × 5 × 2 × (1440+480+288+96+24+6) + 5×1440 = **1,127,520**. metrics는 **69,120**개의 5분 행이라는 정규격자 가정입니다. 실제 parsed 행 수는 미확인입니다.
- 평가 한 arm의 기본 planned floor는 **120,961**; 두 arm 합 **241,922** + 실제 funding의 격자 밖 좌표 + dynamic deadlines입니다. step을 1m→15m로 바꿔도 tape의 5초 grid가 지배하므로 이 floor는 줄지 않습니다.
- driver는 예정/동적 좌표마다 7개 lane과 passive tape lane을 호출합니다(`driver.py:156–164,1121–1135`). 기본 8 ×120,961 = **967,688 lane invocations/arm**, 두 arm **1,935,376**입니다. 실제 내부 작업량은 cache·상태·pagination에 따라 달라집니다.
- 실제 wall time은 측정하지 않았습니다. 단순 환산으로 **10/25/100/250ms per planned tick**이면 각각 **20.2/50.4/201.6/504.0분 per arm**이며, 초기 indexing·report·추가 deadline 시간은 별도입니다. 기본 `timeout_seconds=3600`은 이 모든 일을 포함해 평균 약 **29.76ms/planned tick 이하**여야 합니다. timeout은 결과를 보기 전에 고정하고 시간초과를 부분 성과로 채점하지 않아야 합니다.
- tape loader는 O(partitions) index와 **시리즈당 최대 2개 일별 parsed partition cache**입니다(`loader.py:397–455`). 5심볼이면 arm당 최대 10개 일별 tape cache에 해당하며 전량 무상주를 뜻하지 않습니다. 인덱스 구성에서 모든 tape 행을 읽어 ID/time 연속성을 확인하고, 실제 파일의 ZIP·압축해제 transient 메모리도 존재합니다. compressed bytes·prints/day를 읽지 않았으므로 GB/RAM 상한이나 완료 시간을 제시할 근거는 없습니다.

## 7. 경제 비교 인수 조건과 실행 증거

기존 `DESIGN_V2_REBUILD.md:349–357`, `07_execute/plan.md:318–330`의 계약을 유지합니다. **7 cost roots ≠ 7 economic days ≠ confidence 충분성**입니다. 다음은 신규 전략 게이트가 아니라 무엇을 측정했는지 판정할 계약입니다.

- 전체 KST 7일을 무거래·cold-start·손실·파산과 함께 보존하고, 자정 mark/현금/funding 결측은 0으로 채우지 않습니다.
- A/B의 데이터·외생 예정축·최초 공유자본·공통 모델/수수료·bundle·기본 config를 묶고, source sole delta는 최종 passive→taker 선택입니다.
- 생산 승인→공통 enrollment→birth/root/clock→성숙 consumer→candidate/comparison→실제 route→fill/protection/Manage를 대조합니다. maker route/대기 수량×시간/부분 maker fill/잔량 fallback과 총 capital/risk exposure를 보존해야 합니다. **B의 final passive 처리가 실제로 한 번도 발화하지 않으면 이 경로의 maker 경제 효과를 식별하지 못한 것**입니다. byte-different arms와 7일 데이터만으로 treatment exposure를 보장하지 않습니다.
- 기존 `experiment`는 same-source/bundle, universe/config, 실제 window, planned_total, scan errors를 검사합니다(`:665–724`). 요청한 특정 달력 7개, treatment 발화, exposure/계좌 대사는 별도 소비 assertion이 필요합니다. 이는 기존 plan의 이미 기록된 비교 계약이며 “새 미구현 maker 엔진” 제안이 아닙니다.
- 파산 처리 기존 구현은 보존됐습니다: report는 terminal 행을 유지하고 experiment는 −∞로 전달합니다. paired statistic은 B 파산 REJECT, A만 파산은 충분한 B 생존일에서 PASS_BY_SURVIVAL, 양팔 파산 INCONCLUSIVE입니다(`learn/paired_block.py:357–380`). 유한 pair의 평균만 보고 파산을 지우면 안 됩니다.
- 동일한 7개 무거래일의 순수 통계는 **INCONCLUSIVE**였습니다. 이는 실제 시장 결과가 아닙니다. 새 성공 sample 이식, root 복제, 결과를 본 날짜 이동, 7개 성공 root 이전 손익 제외는 모두 이 비교의 분모를 바꿉니다.

실행한 검증:

```text
.venv/Scripts/python.exe -B <s12_ab>/historical_protocol_refute_20260911_midnight_probe.py
.venv/Scripts/python.exe -B <s12_ab>/historical_protocol_refute_20260911_probe.py
.venv/Scripts/python.exe -B <s12_ab>/historical_protocol_refute_20260911_firstday_probe.py
```

최종 세 명령 exit 0. 각 script는 기존 JSON이 있으면 overwrite 없이 거절합니다. geometry probe는 driver의 실제 AST `807–866`만 추출해 정수 시간축·가짜 metadata 위에서 실행했으며 loader/run_replay/run_experiment를 호출하지 않았습니다. 2창×7 geometry vectors, 10 boundary vectors, strict date 7거절+1정상, 4 통계 terminal/equality vectors, 실제 pure fetch-limit 계산, first-day loss 사례를 보존했습니다. 숫자를 합쳐 독립 historical sample 수나 전체 회귀 건수로 표시하지 않습니다.

- [전체 순수 출력·329 source SHA 목록](historical_protocol_refute_20260911_probe.json), SHA256 **`50537192277a3627d6974a889ded483a1094de3145cf0814235372dd642f7a72`**.
- 현재 source 329개의 실행 전후 hash 동일. frozen B와 현재 source 차이 **0**, A/B 차이 **`entry/execution_policy.py` 1파일**.
- driver SHA `79f271ae950fce16b4ce8f109d56f42608b2f29b0cae2b99ee7a9e0fc81464b5`; experiment SHA `22ab3a0f025b6ebcf00d6857aac65c274df18482ae214aaf7824c4fd11ffde26`.
- lead의 7865/1skip+347 seal은 본 probe와 다른 실행 증거입니다. 이번 S1을 수정한 source에는 새 hash·해당 회귀 확인이 필요합니다.

**인계 상태:** raw calendar/core5/MODEL 입력 계획 및 warmup 계산은 확인했습니다. 실제 N은 입력 timestamp 축으로 확정해야 합니다. frozen report의 S1은 실증됐고 source 수정은 하지 않았습니다. 역사 maker 경제 효과는 아직 미측정이며 목표를 완료로 표시하지 않습니다.

**Lead disposition 갱신:** 대표님이 원문 함수와 실제 probe를 독립 확인해 exact-start 손익 소실 / end−1ms 창 밖 자정 포함을 S1으로 채택했습니다. Sartre가 `report.py::_kst_midnights`와 `test_report.py`의 제한된 수정을 소유합니다. 요구 계약은 universe 자정 SSOT 재사용, aware instant의 inclusive 범위 재대조, sub-ms/timezone 경계, 기존 첫 부분일 제외 보존입니다. 입력과 구 loader hash는 유효하게 유지하며, 수정 검증·새 양팔 동결 전 역사 trial은 시작하지 않습니다. 본 7개 증거 파일의 작성은 종료합니다. 수정본이 도착하면 원 반례를 보존하고 별도 허용 prefix 산출로 독립 REFUTE할 예정이며, 아직 수정 통과를 주장하지 않습니다.

## 8. 후속 승인 범위 — 실제 입력의 1m geometry 확정

Lead 요청에 따라 **step=1m**을 최종 선택으로 확인했습니다. 이는 앞의 5m 예시 인자를 대체하며, 이전 S12 tail과 같은 step입니다. 기본 tape 5초 cadence와 정책은 바뀌지 않습니다.

`historical_inputs_20260911/merge_validation.json`의 `INPUTS_VERIFIED_NO_HISTORICAL_TRIAL`, core5 전체·errors 0을 확인한 뒤 실제 manifest SHA를 각 QC record와 대조했습니다. QC 완료 시각은 `2026-09-11T04:57:52.223466+00:00`입니다. 5개 경로는 선언대로 `historical_inputs_20260911/model/<SYMBOL>_2026-07-24_2026-09-09_model`입니다.

**실제 timestamp로 확정한 runner 인자:**

```text
--step 1m --warmup-ticks 58499 --max-ticks 120972
```

| 항목 | 실제 검증값 |
|---|---:|
| 전체 core5 공통 1m close axis | 69,120, 60초 간격 gap 0 |
| warmup index | 58,499 |
| 평가창 1m bar 좌표, 양 끝 포함 | 10,081 |
| passive 5초 grid | 120,961 |
| 실제 funding unique 좌표 | 21 |
| 그중 passive grid 밖 좌표 | **11** |
| 예정 합집합 N | **120,972** |
| KST 자정 좌표 | 8 = 7개의 완결 일 구간 |

Frozen `ReplayUniverse.bar_close_times/event_boundaries`와 canonical loader의 1m builder·captured/archived funding merge를 사용했습니다. 원 manifest와 planned tape 존재를 유지한 채, geometry에 필요한 1m/funding만 materialize했습니다. `load_dataset` 전체 checksum/header pass는 이미 검증한 tape를 다시 읽으므로 호출하지 않았으며, **tape 파일 open 자체를 audit hook으로 금지**했습니다. 기존 driver AST `807–866`의 실제 실행 결과가 계산한 예정 축 전체와 같음을 대조했습니다.

- 실제 driver AST 시작/종료는 **UTC Sep02 15:00 → Sep09 15:00**과 일치합니다.
- `N−1=120971` 반례의 실제 종료는 **Sep09 14:59:55 UTC**입니다.
- 올바른 universe 자정 좌표로 확인한 요청 KST 일자는 **Sep03~Sep09**입니다. 고장 난 구 report는 호출하지 않았습니다. 이 확인은 fixed report의 7일 출력 승인과 별개입니다.
- config digest: `30897b3399c8b11d9b142b25bcaae3cf3a03c20f799916933e29bdec586e71dd`.
- universe digest: `f84c759fbcbd4f9de4876ec46b6249b822bb2bdbdb4871709fa623b955c6f0c9`.
- 실제 funding 시각·해당 심볼·5초 격자 포함 여부, 예정 축 hash, QC hash, 각 manifest digest, frozen 329 source SHA, 읽은 입력 파일 목록을 JSON에 보존했습니다. raw funding의 event-time availability 가정은 그대로이며 미래 capture receipt를 역사 실수신으로 표현하지 않습니다.

실행: `.venv/Scripts/python.exe -B <s12_ab>/historical_protocol_refute_20260911_actual_geometry.py` → **exit 0**. 입력 manifest/QC SHA 및 읽은 입력의 size/mtime, frozen source hash는 실행 전후 동일합니다. tape open **0**, DB/network/runtime/strategy/trial **0**이며 경제 성과를 생산하지 않았습니다. 기존 sealed synthetic JSON은 수정하지 않았습니다.

증거: [실제 geometry JSON](historical_protocol_refute_20260911_actual_geometry.json), SHA256 **`99d0a007e42ad89f8b9e59d9c1657227c60614e864d71efba12b9d3f4475a885`**. 실제 N의 미확정 상태는 이 결과로 해소했습니다. **남은 경계는 Sartre의 report 수정 독립 REFUTE와 새 양팔 봉인**입니다.
