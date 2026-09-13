대표님, **지정 범위에서 확정된 S0는 없습니다. Hot-fix 4는 apply-now, U4와 F2는 fix-then-apply로 판정합니다.** `git log`·지정 diff·주변 코드를 직접 확인했습니다. 아래 좌표는 모두 `52b48ce7` 기준입니다.

**Findings — 심각도순**

1. **S1 · accepted — 미체결 주문이 남은 캠페인을 종결 표본으로 셉니다.**  
   [shadow_analytics.py:1490](/C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1490), [귀속 reducer:1217](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/attribution.py:1217). 체결된 부모의 복기만 확인하고 `pending_order_ids`와 reducer의 `sample_count`를 종결 판정에 반영하지 않습니다.  
   **실행 재현:** 종결된 p1＋미체결 진입 주문이 남은 p2 → reducer는 `sample_count=0, reasons=('orders_pending',)`인데 대시보드는 **종결 1건·미종결 0건·승률 100%**입니다. 잔여 주문을 종결 판정에 포함해야 합니다.

2. **S1 · accepted — 선언한 정규화 시간이 부족해도 z 값을 발행합니다.**  
   [kinetics.py:306](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:306). `z_window` 부족 사유를 추가할 뿐 `level_z`·`velocity_z`를 무효화하지 않습니다. `KineticsFacts.member()`도 그대로 반환합니다.  
   **실행 재현:** 60초 간격 41점, `z_window_seconds=2592000` → 실제 span **2400초**, 부족 사유 `('z_window',)`이면서 **level_z=2.427, velocity_z[300]=1.349**입니다. 7일 조회 cap 때문에 H4의 30일 tick 기준선에서는 상시 발생할 수 있습니다.

3. **S1 · accepted — CVD 결측 뒤 오래된 변화율을 최신 값으로 반환합니다.**  
   [kinetics.py:134](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:134), [최신 anchor 선택:299](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:299). CVD는 결측 이후 전부 `None`인데 `_clean_points()`가 이를 제거하면서 anchor를 과거로 이동시킵니다.  
   **실행 재현:** M15 200봉 중 101번째 봉의 taker 값을 제거 → **100봉 이전 CVD velocity=0.2·acceleration=0**, `insufficient_history=()`입니다. 최신 시각을 보존하고 해당 시각의 값이 없으면 abstain해야 합니다.

4. **S1 · accepted — 서로 다른 청산 원천 메시지가 영구 병합됩니다.**  
   [flow_observations.py:158](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/flow_observations.py:158). UNIQUE가 `(symbol,T,side,price,quantity)`여서 본문 digest·상태 차이를 버립니다.  
   **실행 재현:** 같은 다섯 좌표에 서로 다른 digest, `PARTIALLY_FILLED`→`FILLED`를 입력하면 **2건 중 1건만 저장**됩니다. 서로 다른 메시지라는 사실은 입증되지만, 서로 다른 경제적 체결인지는 이 정보만으로 확정할 수 없습니다. 원천 메시지 보존과 경제적 중복 판정을 분리해야 합니다.

5. **S1 · accepted — 청산 저장 실패 후 재전달로도 복구되지 않습니다.**  
   [scan.py:2077](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/scan.py:2077), [binance_ws.py:463](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/sources/binance_ws.py:463). 저장 전에 큐를 비우고, 실패하면 경고만 남깁니다. 동일 본문 재전달은 기존 duplicate 판정에 걸립니다.  
   **실행 재현:** `OperationalError` 주입→동일 본문 재전달 → **pending=0, dropped=0**입니다. 스캔 측에서 성공 확인까지 배치를 보유해야 합니다. 별도로 overflow 계수 getter의 운영 소비자는 없고 테스트에서만 호출됩니다.

6. **S2 · accepted — 봉의 실제 시간 공백이 사라집니다.**  
   [kinetics.py:392](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:392). 봉 시각 대신 순번으로 미분하여 누락 봉을 연속 봉처럼 취급합니다.  
   **실행 재현:** M1의 0·1·50·51번째 봉 → 실제 span **3060초**인데 **span=180초, max_gap=60초**, 180초 velocity도 발행됩니다. 시간 좌표를 사용하거나 cadence 위반 시 해당 계산을 거부해야 합니다.

7. **S2 · accepted — 간격 표본의 MAD 왜곡을 표본 개수로 감사할 수 없습니다.**  
   [kinetics.py:199](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:199), [표본 계수:380](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/kinetics.py:380). 고정 stride가 주기적 입력의 같은 위상만 선택할 수 있습니다.  
   **실행 재현:** 1152점의 4주기 입력에서 전체 기준선 z는 **2.363**, 288점 stride 기준선은 **3371.779**입니다. 또한 `z_baseline_samples=60`이어도 지평선별 유효 velocity 기준선은 **30개·0개**일 수 있습니다. 이 계수는 지평선별 유효 표본 수가 아니며, Desk 읽기 모델에서는 아예 누락됩니다.

8. **S2 · accepted — OI 이력의 원시 소비 경로가 카탈로그의 심볼 검증을 따르지 않습니다.**  
   [binance_rest.py:1085](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/sources/binance_rest.py:1085), [source_catalog.py:461](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/source_catalog.py:461).  
   **실행 재현:** BTCUSDT 요청에 `symbol=ETHUSDT, sumOpenInterest=12345` 응답 → 원시 producer는 **12345를 반환**하지만 카탈로그는 거부합니다. 따라서 “동일한 fail-closed grading”은 성립하지 않습니다. 주문 심볼 제한 우회는 입증되지 않아 S0가 아닙니다.

9. **S2 · accepted — 캠페인 보유시간이 마지막 부모의 시간으로 축소됩니다.**  
   [shadow_analytics.py:1510](/C:/Users/ddolm/orca/crypto/dashboard/shadow_analytics.py:1510). 마지막 복기를 representative로 선택한 뒤 그 부모의 `opened_at`·`holding_seconds`를 사용합니다.  
   **실행 재현:** p1=00:00→04:00, p2=03:00→04:00 → 캠페인은 **03:00 시작·60분 보유**로 표시됩니다. 캠페인 전체 범위는 **00:00 시작·240분**입니다.

10. **S2 · accepted — 청산 reader의 엄격한 수신시각 경계가 빠져 있습니다.**  
    [flow_observations.py:598](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/flow_observations.py:598), [reader:658](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/flow_observations.py:658). writer는 허용 skew 안의 `received_at > available_at`을 받아들이고 reader는 `available_at`만 검사합니다.  
    **실행 재현:** `available_at=T, received_at=T+1초`를 저장한 뒤 cutoff=T에서 반환됩니다. 별도의 commit visibility seal도 없습니다. **운영 결정 경로의 실제 미래정보 소비는 미확인**이므로 S0로 올리지 않았습니다.

11. **S2 · accepted — kinetics가 달라도 동일 frame identity로 저장 충돌합니다.**  
    [models.py:2137](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/models.py:2137), [observation_snapshots.py:637](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/observation_snapshots.py:637). PIT 이력은 frame hash의 입력이 아니므로 “추가 구분력이 없다”는 설명은 틀립니다.  
    **재현:** 기존 테스트 자체가 이력 유무에 따라 kinetics 값이 달라지면서 frame_id는 같음을 확인합니다. 같은 `(symbol, observed_at, frame_id)`로 저장하면 두 번째 결과는 무시됩니다. frame_id를 유지하려면 별도 파생 결과·이력 digest가 필요합니다.

**질문별 반증·제한**

- **CAS의 변경된 최신 행 덮어쓰기 — rejected.** [scenario_store.py:1575](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1575)의 `BEGIN IMMEDIATE` 안에서 최신 행을 검사합니다. A가 R1을 읽고 B가 내용이 다른 R2를 봉인한 뒤 A가 쓰는 재현은 **`ValueError: hypothesis set revision conflict`**로 거부됐습니다.
- **동일 내용·다른 저장 digest — 통과합니다.** 실행으로 확인했습니다. 이는 **내용 기반 CAS이며 행 revision CAS는 아닙니다**. 동일 내용만으로 의미 있는 상태 손실이 발생한다는 주장은 rejected입니다. 문서의 “최신 행을 읽었는가” 표현은 과장입니다.
- **NEWER schema — S2 · accepted, 호환성 한계.** [scenario_store.py:1206](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1206)에서 unknown key를 넣으면 **TypeError**가 납니다. 정상 conflict로 변환되지 않습니다. 쓰기는 실패하며 우회되지는 않습니다.
- **seal·+1µs TOCTOU — 우회 주장은 rejected.** cutoff가 seal보다 이르면 과거 행을 읽고 다음 쓰기가 충돌합니다. 재현에서도 동일했습니다. 더구나 scan의 hypothesis cutoff는 `snapshot.captured_at`이며 reducer용 `_monotonic_now()`를 직접 사용하지 않습니다.
- **같은 프레임 값 추가의 lookahead — inspected live path에서는 rejected.** GET들이 끝난 뒤 capture clock을 읽고, 이후 durable history를 그 cutoff로 읽습니다. 자기 프레임 값을 추가하는 것 자체는 미래정보가 아닙니다. 다만 순수 kinetics 함수의 `(timestamp,value)` 계약만으로 availability를 자체 검증할 수는 없습니다.
- **ATR recurrence 변경 — rejected.** 이전 함수와 **404개 prefix를 정확 비교**했습니다. 첫 봉 자체의 TR은 제외하고, 첫 n개 TR의 SMA가 **0-based index n**에서 처음 유효하며 이후 recurrence도 동일합니다.
- **OI 공개 allowlist·예산 — allowlist는 통과합니다.** 공식 문서는 **weight 0, IP 1000회/5분**입니다. 가정: 5심볼·기본 45초 cadence이면 추가량은 약 **34회/5분**입니다. 공유 IP 전체 사용량은 미확인입니다. [Binance 공식 문서](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data#open-interest-statistics)
- **캠페인 0행의 grain 변경 — rejected.** 변경 전후 모두 `position_id`당 한 episode입니다. 새 PIT 필터와 미측정 경제값 제외로 측정 분모가 달라지는 것은 별개이며 표시됩니다.
- **ADD 위험·현금 이중계상 — rejected.** fallback 위험 합산은 EXIT에만 적용합니다. ENTRY 10＋ADD 20, 청산 위험 15＋15의 재현은 위험 **30**입니다. 캠페인 reducer도 funded/allocated risk를 대사합니다.
- **최신 economics revision의 과거 유출 — rejected.** [effect_store.py:8972](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8972)는 available·written·visible cutoff를 **먼저 적용한 뒤** revision을 선택합니다. capture 철회의 NULL supplement도 cutoff-visible 값으로 병합됩니다.
- **지표 간 σ 공유 — rejected.** 유효 관측 6개인 net-R은 `sigma=None, z=None, insufficient_sample`; 다른 지표는 독립적으로 판정했습니다. funding 수취·fee rebate 부호도 올바릅니다.
- **graduation GET의 migration/journal_mode 쓰기 — rejected.** 변경 경로는 `mode=ro`; writable store 생성·migration·journal_mode 설정을 호출하지 않습니다. WAL sidecar까지 byte-identical하다는 주장은 이번 검증 범위 밖입니다.
- **교차 검사:** 새 bare `except: pass`는 찾지 못했습니다. 대신 findings의 유실·무효값 제거·fallback이 문제입니다. 변경된 주요 매핑에서 `None`을 공통 키로 합치는 경로는 찾지 못했습니다. 새 literal 14봉 미분 지평선도 없지만 finding 6은 실제 시간 정책을 위반합니다. `observed_until`은 테스트 외 소비자에 미배선입니다.

**Verify first — 우선 테스트 10개**

1. CAS: R1→변경된 R2→stale A 거부, 동일 내용·다른 digest 허용을 별도로 고정합니다.
2. CAS: unknown schema key·seal 전 cutoff·+1µs 경계에서 충돌과 예외 계약을 검증합니다.
3. Kinetics: 늦은 available_at 제외와 capture 전 자기 프레임 값 포함을 함께 검증합니다.
4. Kinetics: 30일 z 창에 40분/7일 이력을 주어 부족한 z가 발행되지 않는지 검증합니다.
5. Kinetics: 중간·마지막 CVD 결측과 실제 봉 시간 공백에서 최신값 위장이 없는지 검증합니다.
6. Robust-z: 주기적 입력의 stride 위상별 오차와 지평선별 유효 기준선 수를 검증합니다.
7. 청산: 다른 본문·같은 가격/수량, overflow, 저장 실패→재시도, 늦은 receipt를 검증합니다.
8. OI/ATR: 잘못된 심볼·429/418·금지 파라미터와 이전 ATR의 모든 prefix 동일성을 검증합니다.
9. Analytics: 캠페인 0행·ADD·미체결 주문·다중 부모 보유시간·cutoff-visible revision을 검증합니다.
10. Analytics: capture 철회·NULL 청산·지표별 20개 미만·부호·graduation SQL 쓰기 금지를 검증합니다.

| 변경 | 판정 | 이유 |
|---|---|---|
| Hot-fix 4 `b47fd203` | **apply-now** | 기존 schema drift를 해소하며 변경된 최신 내용에 대한 CAS 거부를 유지합니다. Forward-schema 예외 처리는 보완 대상입니다. |
| U4 `27eb52f3` | **fix-then-apply** | 부족한 창의 z, 오래된 CVD, 청산 증거 유실과 파서 불일치를 수정해야 합니다. |
| F2 `52b48ce7` | **fix-then-apply** | pending 캠페인의 종결 집계와 캠페인 시간 필드를 수정해야 합니다. |

**검증:** 쓰기 없는 집중 pytest **82개 통과**, 추가 반례는 `python -B`·SQLite `:memory:`로 실행했습니다. 파일 기반 DB 통합 테스트와 운영 probe는 실행하지 않았으며, 저장소 파일 변경은 없습니다.