대표님, **확정된 S0 전파 경로는 없지만, U5에는 재현된 계산·평가 결함이 있습니다.** 핫픽스 5의 covering index와 마이그레이션은 반례 검증을 통과했습니다.

검수 기준은 **`d575f4ba`**입니다. 작업 중 다른 세션이 HEAD를 이동했으므로 해당 변경은 제외했습니다. 아래 엔진 경로는 `00_auto_trade/src/auto_trade/` 기준입니다. 출력 경로가 전달되지 않았고 파일시스템이 read-only이므로 **파일은 저장하지 않았습니다.**

1. **S1 · accepted — 가격 재평가를 신규 OI 유입으로 계산합니다.**  
   [observe/liquidation_estimate.py:977](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/liquidation_estimate.py:977)  
   신규 물량을 `Δ(OI × mark)`로 만듭니다. 실제 함수에서 **OI 1000→1000, 가격 100→110**만으로 신규 추정 물량 **10,000**이 생겼습니다. OI가 **1000→990으로 감소**해도 **8,900**이 생깁니다. 수량 변화와 기존 물량의 가격 재평가를 분리해야 합니다.

2. **S1 · accepted — OI 감소와 청산에 따른 기존 물량 소진이 실제 생산 경로에 배선되지 않았습니다.**  
   [observe/liquidation_estimate.py:984](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/liquidation_estimate.py:984), [app/scan.py:2462](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2462)  
   감소분은 `reduction_notional`에 기록하고 넘어갑니다. 가격 100 고정, 동일 시각 배열에서 **OI 1000→1100→1000**과 **1000→1100→1100**의 잔존 추정량이 모두 **9985.569855219026**이었습니다. `apply_decay_and_consumption()`은 존재하지만 엔진 호출부가 없고, 관련 테스트는 helper 자체만 검증합니다.

3. **S1 · accepted — µs/ms 경계 불일치가 평가 큐를 영구 정체시킬 수 있습니다.**  
   [app/scan.py:2520](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2520), [infra/flow_observations.py:714](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/flow_observations.py:714)  
   `decision_at + 1µs`를 넘겨도 조회부가 밀리초로 내림하고 `>=`를 사용하므로 결정 시각의 print가 다시 포함됩니다. 평가기는 이를 거절합니다. 메모리 저장소와 실제 평가 메서드로 재현한 결과, 앞의 두 항목이 반복 실패하여 **두 차례 실행 모두 저장 0건, 대기 3건**이었습니다. 오래된 실패 항목이 계속 LIMIT 2를 점유합니다.

4. **S1 · accepted — 정상 입력만 있어도 평가 처리량이 유입량보다 작습니다.**  
   [app/scan.py:2503](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2503), `app/scan.py:259,2479`  
   추정치 하나마다 1h·4h·24h **평가 3개**가 생기지만 같은 호출당 처리 예산은 **2개**입니다. 유효 추정치가 계속 생성되면 누적 부채가 생깁니다. 실제 메서드로 합성 40회 스캔을 실행했을 때 오류 없이도 대기가 **24번째 1건 → 30번째 7건 → 39번째 16건**으로 증가했습니다.

5. **S1 · accepted — 평가 저장 API가 봉인 시각을 무시하여 역사 조회를 오염시킵니다. 정상 스캔의 S0 전파는 미확인입니다.**  
   [infra/liquidation_estimates.py:289](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:289), `:297,454`  
   읽어 온 `visible_at_us`를 검사하지 않고, 조회도 `evaluated_at`만 검사합니다. **12시 추정치·14시 봉인·13시 평가**를 직접 저장하면 `latest(as_of=13시)`는 없지만 `evaluations(as_of=13시)`에는 점수가 나옵니다. 정상 `due_evaluations()` 경로는 이를 막으며, 해당 점수의 decision/learn 소비자는 검색 범위에서 발견하지 못했습니다. 저장 API 자체에 봉인·실제 가용 시각 계약이 필요합니다.

6. **S1 · accepted — 데스크 조회가 쓰기용 생성자를 호출하여 DB 봉인을 수행합니다.**  
   [scripts/ops/desk_data.py:839](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:839), [infra/liquidation_estimates.py:101](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/liquidation_estimates.py:101)  
   `liquidation_estimate_read_model()`에는 서버 TTL이 없으며, 매번 생성자가 `_initialize()`와 `_seal_visibility()`를 실행합니다. 이는 `BEGIN IMMEDIATE`와 미봉인 행 UPDATE를 수행합니다. 메모리 재현에서 빈 저장소도 쓰기 트랜잭션 두 번, 미봉인 행은 봉인 시각 변경이 확인됐습니다. 생성자 호출은 로컬 `try` 밖이기도 합니다. **읽기 전용 어댑터와 서버 캐시가 필요합니다.** 실제 운영 DB의 잠금 지연은 측정하지 않았습니다.

7. **S2 · accepted — 관측값이 series identity에 들어가 매 틱 새로운 시계열이 만들어집니다.**  
   [app/scan.py:2367](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2367), `app/scan.py:2336`, `app/venue_bracket.py:444`  
   전체 `assumptions`를 정의 digest로 해시합니다. 여기에는 표본 수·ATR·bin width와 매 호출의 bracket `as_of`가 포함됩니다. 표본 수만 2→3으로 바꿔도 identity가 달라졌습니다. 데스크는 `desk_data.py:740`에서 모든 identity를 열거하므로 60초 TTL 이후의 작업량이 계속 증가합니다. 정책 정의와 관측별 메타데이터를 분리해야 합니다.

8. **S2 · accepted — 배선된 평가에서 ATR 정규화 가격 오차가 항상 비어 있습니다.**  
   [app/scan.py:2530](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2530), `:2535`  
   재구성 과정에서 저장된 ATR을 버리고 evaluator의 `atr_1h` 인자도 전달하지 않습니다. ATR=1인 동일 표본에서 직접 evaluator는 약 **0.01**을 반환하지만 배선된 경로의 `price_err_atr_median`은 **None**입니다.

9. **S2 · accepted — 마지막 포지션이 닫혀도 오른쪽 상세 화면과 진행 중 journal 요청이 남습니다.**  
   `scripts/ops/desk/shell.html:3475`  
   빈 포지션 목록에서 조기 반환하여 뒤의 상세 정리·요청 세대 갱신을 건너뜁니다. 실제 JS 함수를 Node VM에서 실행한 결과, **포지션 P → 빈 목록** 후 선택값만 null이 되고 오른쪽 P 상세, journal 상태, 요청 세대 번호는 그대로였습니다. 빈 목록 분기에서도 정리해야 합니다.

10. **S2 · accepted — grid의 최신 값이 실패/불명으로 None이면 무거운 과거 grid 읽기가 재발합니다.**  
    [scripts/ops/desk_data.py:757](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:757)  
    grid 여부를 최신 값의 `dict/list` 타입으로 판정합니다. 동일 시계열에서 최신 dict는 history 호출 0회지만 최신 None은 `history(limit=361)`을 호출하여 과거 grid를 읽고 숫자가 아니라는 이유로 버립니다. 60초 TTL은 있으나 실패 경로의 읽기 비용은 남습니다.

11. **S2 · accepted, 기존 결함 — 일부 source 조회 실패가 정상적인 부분 화면으로 표시됩니다.**  
    [scripts/ops/desk_data.py:781](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:781), `scripts/ops/desk/shell.html:5280`  
    첫 series 성공 후 다음 조회를 실패시키면 부분 `series`와 `available=False`가 반환됩니다. renderer는 행이 존재하면 정상 테이블을 표시하고 전체 실패 사유를 드러내지 않습니다. **U8 이전부터 존재하며 이번 화면에도 남아 있습니다.**

12. **S2 · accepted, 검증 공백 — S06의 cache hit assertion은 새 관측층 Hurst 분기 도달을 증명하지 못합니다.**  
    [tests/auto_trade/replay/test_driver.py:3407](/C:/Users/ddolm/orca/crypto/tests/auto_trade/replay/test_driver.py:3407), `:1430`  
    fixture는 10일, H1 최대 240봉인데 새 관측층 Hurst는 513봉부터 실행합니다. 공유 캐시는 `manage/evidence.py:358`에서도 사용하므로 `cache_info().hits > 0`은 다른 소비자만으로 통과할 수 있습니다. 관측층의 513봉 입력과 512개 수익률 계산에 대한 도달성 검증이 필요합니다.

13. **S2 · accepted, 테스트 안티패턴 — 은퇴 키 테스트가 검사 대상인 생산 목록 자체를 순회합니다.**  
    [tests/auto_trade/app/test_manage_config_tuning.py:465](/C:/Users/ddolm/orca/crypto/tests/auto_trade/app/test_manage_config_tuning.py:465)  
    `RETIRED_NUMERIC_TUNING_KEYS`에서 항목을 삭제하면 그 키의 테스트도 사라집니다. 오류문도 `180`, `seconds`만 검사하여 두 안내 대상의 교환을 검출하지 못합니다. 구 키 두 개와 정확한 신규 키를 독립적인 고정 기대값으로 검사해야 합니다. **현재 구현의 거절 동작은 정상입니다.**

질문별 확인 결과는 다음과 같습니다.

**(1) 핫픽스 5는 실제 covering index입니다.** `marks_by_tick`의 projection·partition/order·범위 조건·visibility 조건에 필요한 열은 모두 8개 index key에 있습니다. 실제 발행 SQL을 추적하여 `EXPLAIN QUERY PLAN`에서 다음을 확인했습니다.

```text
SEARCH observation_snapshots
USING COVERING INDEX idx_observation_snapshots_symbol_tick_marks
(symbol=? AND tick_as_of>? AND tick_as_of<?)
```

테이블 `OpenRead` 없이 index만 열었습니다. 정렬용 임시 B-tree는 남지만 JSON 테이블 행을 읽는 문제와는 별개입니다.

- `latest_observation_rows()`는 **seq만 window에 넣고** 선택된 행을 나중에 JOIN합니다.
- `iter_recent()`의 `SELECT *`는 window/aggregate가 아니며 확인한 소비자는 시작 시 복구입니다.
- `kinetics_samples()`의 `obi_json`은 실제 소비에 필요한 열입니다. `index_price`·`obi_json` 열을 제거한 메모리 DB에서도 `NULL AS …`와 외부 SELECT는 정상 동작했습니다.
- 데스크·dashboard에는 기존 최신 snapshot의 전체 **seq ranking** 비용이 남습니다. 불필요한 대형 JSON을 window로 통과시키는 경로는 확인하지 못했습니다.
- `_migrate_identity()`가 먼저 실행되고 새 index가 뒤에 만들어집니다. 실제 legacy fixture로 auxiliary index/trigger·기존 열·audit·sequence 보존을 확인했으며, 다음 seq는 **101**이었습니다. 기존 DB에 index를 다시 추가하는 경로도 통과했습니다.

**(2) covariance 캐시의 최소 정직한 early-return은 변경 토큰과 시간 만료를 함께 검사하는 방식입니다.**  
`app/bootstrap.py:717,726`은 캐시 적중에도 전체 패널을 읽습니다. 실제 메모리 재현에서도 동일 호출의 패널 쿼리는 1회였습니다.

제안은 전용 지속 읽기 연결의 **`PRAGMA data_version` + 캐시 유효 시간 구간**입니다. 재계산 때 패널과 함께 다음 변화 시각을 보관합니다: 3일 패널 만료, 6시간 stress 만료, 이미 저장됐지만 미래 시각 때문에 아직 보이지 않는 행의 최초 적격 시각. 후자는 visibility의 모든 시각과 NULL 규칙을 그대로 적용하고, NULL mark에 의한 supersession도 포함해야 합니다. 연결 세대·version이 같고 시간이 역행하지 않았으며 다음 경계 전이면 반환할 수 있습니다.

**version만으로는 부족합니다.** 미래 봉인이 이미 저장된 행은 새 쓰기 없이도 시간이 지나면 보입니다. 실제 probe에서 `data_version`은 **1→1**이었는데 늦은 seal 경계를 지나 covariance가 바뀌었습니다. 반대로 같은 좌표 revision이나 뒤늦은 seal UPDATE는 다른 연결의 commit version 변화로 잡습니다. 패널과 토큰은 일관된 read snapshot에서 묶고, writer 자신의 연결은 자체 commit에 `data_version`이 증가하지 않으므로 사용하지 않아야 합니다. 구현은 하지 않았습니다.

**(3) 무기 값 불변성은 표본에서 유지됩니다.** 정렬한 19개 manifest에서 seed `20260913`으로 5개를 추출했습니다. 부모 대비 102개 parameter의 키·값 변경은 0건입니다.

| 무기 | 선언 TF 전체 | 이전 봉 수 → 시간 선언의 환산 |
|---|---|---|
| `BM1_momentum_burst_scalp` | M15, H1 | M15 lookback `100→90000/900=100`, volume `20→18000/900=20`, origin `3→2700/900=3`; H1 EMA warm-up 150 유지 |
| `B_breakout_day` | M15 | retest `6→5400/900=6`, volume `20→18000/900=20`, shape `3→2700/900=3`; 최소 29 유지 |
| `C1_topping_reversal_swing` | M15 | formation/apex `45→40500/900=45`, prior `12→10800/900=12`; offset 15 유지 |
| `L3_trendline_bounce_day` | M15 | lookback `40→36000/900=40`, volume `20→18000/900=20`; offset 1 유지 |
| `R_gex_reversal_scalp` | M15 | lookback `30→27000/900=30`, TTL `2→1800/900=2`, retest `3→2700/900=3` |

표본 밖의 낮은 TF도 추가 확인했습니다. **L4 M3: `4680/180=26`**, **BM3 M5: `12000/300=40`, TTL `1200/300=4`**, 보유 시간 `3600/300=12`로 그대로입니다. `observe/horizons.py:126`의 `bars_in()`은 정수 내림이며 이 선언들은 정확히 나누어집니다.

| 실제 관리 키 | 기본값 | 등록 범위 | 기존 상한과 대응 |
|---|---:|---:|---:|
| `manage.add_confirm_window_seconds` | 540초 = 3봉 | `(0,3600]` | 20봉 |
| `manage.min_seconds_before_breakeven` | 540초 = 3봉 | `(0,18000]` | 100봉 |

소비자는 180초로 내림하며 1봉 미만을 거절합니다. 실제 객체 생성에서 179.9초 거절, 180·539.9·540초 허용, 각 상한 초과 거절을 확인했습니다. 기존 `N봉→N×180초` 이전은 동일합니다.

검수 시작 시 존재한 `config/runtime_tuning.json`에는 두 구 키가 없었습니다. 구 키를 직접 넣은 `RuntimeConfig` 생성은 **정확한 새 키와 `N*180`을 안내하는 ValueError**를 발생시켰습니다. 프롬프트의 `manage.min_bars_before_breakeven_seconds`는 실제 키가 아니며 일반 미등록 키 오류로 거절됩니다. 봇 부팅은 실행하지 않았습니다.

**(4) Hurst 창 변경만으로 `condition_revision`이나 frame_id가 바뀌지는 않습니다.**  
`observe/builder.py:210`의 값은 문자열 알고리즘 버전이 아니라 정수 revision입니다. `conditions.py:607`은 기존 ADX/vol 전환 횟수 계약을 유지합니다. 동일 500봉을 부모와 새 코드로 계산한 실제 probe에서 Hurst 증거는 **`0.519`→`abstain`**으로 바뀌었지만 revision **7**, frame_id는 동일했습니다.

512 수익률에 필요한 종가는 513개이며, sigma **0.044806**과 `z=1.645`가 일관되게 적용되어 밴드는 **0.42629413 / 0.57370587**입니다. 측정 문서·스크립트·생산 상수는 일치합니다. Monte Carlo 재실행은 하지 않았습니다.

`test_driver.py`와 `test_s06_acceleration.py`는 부모 대비 변경이 없어 **조용한 oracle 재생성은 없었습니다.** 다만 이것이 새 Hurst 분기 검증을 뜻하지는 않습니다. 위 12번 공백이 남습니다. “라이브는 항상 500봉이라 기권한다”는 `conditions.py:343` 주석도 store 경로에는 맞지 않습니다.

**(5) 정상 직렬 replay에서는 `_monotonic_now`의 합성 +1µs 조건이 제거된 구조입니다.**  
`replay/driver.py:1149,1160`은 passive를 포함하여 각 lane 뒤 실제 VirtualClock을 전진시킵니다. 현재 1µs 값은 `timedelta` 반올림으로 소실되지 않습니다. 다음 계획·동적 좌표는 밀리초 단위로 더 뒤에 있으므로 정상 driver 경로에서 이전 lane 시각과 겹치지 않습니다. `app/ticks.py:1524`의 fallback 자체는 남아 frozen/역행 clock을 주입하면 도달합니다. 전체 replay의 passive/deadline 종단 실행은 미검증입니다.

남은 허용오차 사용 지점은 **직접·helper 경유 합계 17곳**입니다.

| 파일 | 사용 행 | strict 판정 |
|---|---|---|
| `app/opportunity_gate.py` | 853, 956 | raw clock 비교. replay에서는 strict 가능하나 live까지 제거할 근거는 별도 필요 |
| `infra/scenario_store.py` | 2485, 2559 | event/recorded 시각과 raw clock 비교. 동일 |
| `infra/exposure_targets.py` | 246, 346, 1116, 1169, 1265, 1465 | 혼합된 **`as_of`·source cutoff 부분은 strict 후보** |
| `infra/exposure_targets.py` | 584, 1032 | runtime/publication clock fence. 일괄 제거 근거 없음 |
| `infra/trade_campaign_ledger.py` | 1176 | physical timestamp에만 tolerance; 증거 시각은 1174에서 이미 strict |
| `infra/trade_campaign_ledger.py` | 2424, 2455, 2577, 2628 | write/seal/recovery clock 비교. 2577의 혼합 floor는 증거/physical 분리 검토 후보 |

`_available_at()`의 간접 소비자는 같은 ledger의 1495, 1900, 2005, 2652, 2792입니다. exposure의 cutoff보다 2µs 늦은 증거가 public claim까지 통과하는지는 **uncertain·미실행**이며 신규 U9-c 결함으로 채택하지 않았습니다.

**(6) “REST에 한 번도 500개 초과를 요청하지 않는다”는 주장은 rejected입니다.**  
store의 `sync()`는 500개로 분할하지 않습니다. `infra/candle_history.py:795`에서 최대 1500개를 요청하고 REST 어댑터가 그대로 전달합니다.

| TF | store 사용 시 요구량 | cold sync 한 요청 |
|---|---:|---:|
| M1 | 2885 | 1500 |
| M3 | 2405 | 1500 |
| M5 | 2021 | 1500 |
| M15 | 2021 | 1500 |
| H1 | 1445 | 1445 |
| H4 | 365 | 365 |

이는 실제 Binance 최대치 위반은 아닙니다. 공식 `/fapi/v1/klines` 최대 limit은 **1500**입니다. 정확히 **500의 weight도 2가 아닌 5**이므로 프로젝트의 관련 비용 주석은 틀립니다. [Binance 공식 Kline 문서](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)

cold store에서 M1/M3/M5/M15의 장기 창은 충분해지지 않지만, 실제 메모리 probe에서 **`insufficient_history`와 값 None**이 나왔습니다. 0봉이면 capture가 거절합니다. 조사한 경로에서는 짧은 정책 창을 정상으로 위장하는 사례를 찾지 못했습니다. no-store의 500 cap도 임의로 큰 선언 floor까지 보장하는 절대 상한은 아닙니다.

**(7) estimate의 현재 결정 사용 차단은 유지됩니다.**  
`observe/models.py:197`은 `evidence_kind="estimate"`를 admissibility와 무관하게 거절하고, `infra/source_availability.py:382`는 표시용 recorded value를 보존하면서 decision value를 None으로 만듭니다. `scenario/**`, `manage/**`, `risk/**`의 참조를 추적했으며 차단을 우회하는 estimate 소비자는 발견하지 못했습니다.

정상 평가 배선은 추정치의 seal 및 `decision+horizon <= now`를 검사하고, forceOrder 조회도 **event 범위·received_at·available_at**을 검사합니다. horizon 끝과 정확히 같은 시각은 허용됩니다. 미래 수신/봉인 print를 정상 조회에서 가져오는 반례는 없었습니다. 다만 **5번의 저장 API 계약 결함**과 **3·4번의 평가 실행 결함**은 별개로 남습니다.

**(8) desk 캐시와 오류 표시는 부분적으로만 해결됐습니다.**  
source evidence에는 60초 TTL이 있습니다. 추가된 liquidation read model은 TTL 없이 쓰기 생성자를 호출합니다. 기존 observe 경로의 최신 snapshot seq-ranking과 kinetics 조회에도 별도 TTL은 없습니다. 후자는 최신 1행으로 제한되지만 전자는 누적 행 수에 따라 작업량이 증가합니다.

`source-evidence:v1:{symbol}`은 `as_of`를 키에 넣지 않습니다. 실제 wrapper에서 12시 호출 후 11시 호출이 같은 12시 payload를 반환했습니다. 현재 docstring이 캐시된 cutoff 반환을 명시하므로 **일반 표시 캐시 결함으로는 채택하지 않았습니다**. 다만 엄격한 역사 조회 API로 사용할 수는 없습니다.

범위 내 새 `except: pass`, None 키 충돌, 주문·계정·서명 capability 생성은 확인하지 못했습니다. U5 예외는 경고를 남깁니다. 확인된 실패 은폐는 위 11번의 부분 응답 렌더링입니다.

검증은 `python -B`의 실제 순수 함수·`:memory:` SQLite 저장소·발행 SQL/쿼리 계획·부모/대상 비교와 Node VM의 실제 renderer 실행으로 수행했습니다. 봇, `data/**`, `.env`, 프로세스에는 접근하지 않았습니다. 전체 pytest·전체 replay·Monte Carlo 재측정은 실행하지 않았습니다.

**최종 판정:** 핫픽스 5는 검토 범위에서 타당하며, U9-c의 표본 값 이전과 관리 키 마이그레이션도 유지됩니다. U9-b2는 500개 상한이라는 설명을 수정해야 하지만 실제 거래소 최대치와 부족 이력 표시는 지킵니다. 반면 U5의 물량 계산·소진 배선·평가 큐·저장소 PIT 계약, 데스크의 쓰기성 조회는 보완이 필요하므로 **이 묶음 전체를 결함 없음으로 승인할 수 없습니다.**