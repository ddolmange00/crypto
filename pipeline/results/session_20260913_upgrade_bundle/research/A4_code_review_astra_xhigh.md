대표님, **U9-a와 F4 모두 `fix-then-apply`입니다.** 닫힘 경계의 1ms 선행 사용, F4의 과거 조회 손실과 저장 호환성 문제가 확인됐습니다.

검수 기준은 `93e15fe2`입니다. 실제 HEAD는 검수 중 문서 커밋이 추가됐지만 대상 코드는 동일했습니다. 파일은 변경하지 않았습니다. 순수 Python 테스트 **56개 통과**, 기존 차트 하니스 **61/61 통과**입니다. 메모리에서 라벨 검증을 추가한 하니스는 **61/62로 실패**했습니다.

**Findings — S0부터**

1. **S0 · accepted — 마지막 1ms에 아직 닫히지 않은 봉이 회귀에 들어갑니다.**  
   [desk_data.py:3622](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:3622), [desk_data.py:3643](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:3643)  
   파서는 `close_ms <= fetched_ms`를 닫힘으로 판단하지만, `CandleBar.close_time`은 `close_ms + 1ms`입니다.
   ```text
   fetched_ms       = 1788227999999
   inclusive_close  = 1788227999999
   is_closed        = True
   CandleBar.close  = 1788228000000
   생성된 S 도면 confirmed_at = 1788228000000
   ```
   취득 시각보다 **1ms 미래에 닫히는 봉**으로 도면을 생성했습니다. 기존 파서 결함이 U9 회귀에도 전파됩니다. 닫힘 판정도 exclusive boundary와 일치시켜야 합니다.

2. **S0 · accepted, 정상 생산자 도달성은 미확인 — 미래 원장 항목을 저장하고 과거 결정에서 소비할 수 있습니다.**  
   [scenario_store.py:1592](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1592), [weights.py:369](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:369), [models.py:138](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/models.py:138)  
   작성 경계는 `created_at`만 검사하며, reducer도 원장의 `entry.at <= now`를 검사하지 않습니다. `decayed()`는 미래 항목의 기여도를 그대로 반환합니다.
   ```text
   행의 as_of/written/visible = T, entry.at = T+1h
   record=True → read(T) → reducer(T).log_score=1.0
   실제 expiry sweep + 가짜 저장소: log_score=1, status=expired 기록 시도
   ```
   **손으로 만든 유효 모델/저장 행에 대한 확정 반례**입니다. 정상 scan 생산자가 이런 행을 만드는 경로는 확인되지 않았습니다. 작성 검증 누락은 기존 문제이고, F4 reducer가 소비 경로를 추가합니다.

3. **S1 · accepted — reaper가 보존 기간 안의 과거 조회에 필요한 기준 행도 삭제합니다.**  
   [scenario_store.py:2958](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:2958)  
   메모리 저장소 재현:
   ```text
   day0=A, day40=B
   day40에 retention=30일로 reap
   day20 조회: A → 빈 집합
   현재 조회: B 유지, 다음 CAS 성공
   ```
   day20은 보존 기간 안입니다. 변경 기록에는 기간 시작 이전의 마지막 상태도 필요합니다. `MAX(seq)`와 기간 내부 행만 보존하는 규칙으로는 부족합니다.  
   정상 최신 CAS 파괴 주장은 **rejected**입니다. 다만 최신 행이 미봉인 상태이면 이전 visible 행까지 삭제되어 seal 전 조회가 비는 반례도 있습니다.

4. **S1 · accepted — pre-F4 reader → F4 row는 호환되지 않습니다.**  
   [models.py:307](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/models.py:307), [scenario_store.py:1585](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/scenario_store.py:1585)  
   빈 `evidence_gate`도 payload에 추가됩니다. 실제 pre-F4 모델로 읽으면:
   ```text
   TypeError: ScenarioHypothesis.__init__() got an unexpected keyword argument 'evidence_gate'
   ```
   hot-fix 4b의 예외 변환은 CAS fallback에만 있고 일반 read에는 없습니다. **digest 동일성은 양방향 decoder 호환성을 보장하지 않습니다.**

5. **S1 · accepted, 상한이 작거나 원장이 초과된 경우 — gate만 증가하면 저장이 생략되어 복원 후 결과가 달라집니다.**  
   [weights.py:574](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/weights.py:574), [models.py:338](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/models.py:338)  
   허용된 `max_ledger_entries=1`에서, 곧 만료될 오래된 15m 항목을 보존한 상태로 새 5m 항목을 넣었습니다. 새 항목은 즉시 cap에서 탈락하고 gate만 추가됩니다.
   ```text
   ledger_equal=True, digest_equal=True, gate 길이 1→2
   200초 뒤 연속 실행 점수:  0.012183
   저장 상태 복원 후 점수: -0.25
   ```
   재전달 시 `at=now`가 새로 찍혀 탈락했던 항목의 retention deadline이 늘어나고, 이번에는 원장에 남습니다.  
   기본 생산자는 경계 포함 **113개 < 128개**이므로 이 반례가 기본 설정에서 발생한다고 주장하지 않습니다. 그래도 “gate 추가는 반드시 durable revision을 만든다”는 주석·테스트의 일반 보장은 틀립니다.

6. **S2 · accepted — 3m M을 위한 480개 요청은 진행봉 때문에 1개 부족합니다.**  
   [desk_data.py:3472](/C:/Users/ddolm/orca/crypto/scripts/ops/desk_data.py:3472)  
   연속 480행 중 마지막을 진행봉으로 넣은 probe:
   ```text
   S: 80봉 도면 생성
   M: insufficient_history:3m:M:480/479
   ```
   M 확보를 위해 올린 요청량인데 통상적인 진행봉 포함 응답에서는 목표를 달성하지 못합니다. 요청량을 필요한 **확정봉 수 + 진행봉 여유**로 산정해야 합니다.

7. **S2 · accepted, 비정수 TF 지평 — `window_bars`와 `bars_in`의 개수 계약이 다릅니다.**  
   [regression.py:111](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/regression.py:111)  
   1m 연속 봉에서:
   ```text
   horizon=7199초 → bars_in=119, window_bars 길이=120
   ```
   종결 시각들은 모두 열린 왼쪽 경계 안에 있지만, 첫 봉의 전체 구간은 경계를 넘습니다. 현재 정책 표는 모두 TF의 정수배여서 직접 영향은 없습니다. 공개 함수의 “봉 수는 floor” 계약에는 불일치가 있습니다.

8. **S2 · accepted, 기존 제한 지속 — 캔버스 fallback에는 회귀 라벨이 표시되지 않습니다.**  
   [shell.html:5416](/C:/Users/ddolm/orca/crypto/scripts/ops/desk/shell.html:5416)  
   선은 그리지만 `seg.title`을 출력하지 않습니다. 기존 하니스에 S/M/L 라벨의 `fillText` 검사를 메모리에서 추가하자 **61/62 실패**했습니다. U9가 안내하는 시간·봉수·ATR/봉·t 라벨을 fallback에서는 볼 수 없습니다. 실제 LWC 라벨 가시성은 **미확인**입니다.

**질문별 판정**

- **OLS/HAC:** [regression.py:139](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/regression.py:139)의 실제 종결 timestamp와 log-close OLS는 맞습니다. gap을 봉 순번으로 압축하지 않습니다. HAC는 다음 공식입니다.
  ```text
  L = min(n−1, floor(4(n/100)^(2/9)))
  qᵢ = (xᵢ−x̄)eᵢ
  Var(β) = [n/(n−2)] ×
           [Σqᵢ² + 2Σₗ(1−l/(L+1))Σᵢqᵢqᵢ₋ₗ] / Sxx²
  t = β / sqrt(Var(β))
  ```
  Bartlett kernel과 소표본 보정은 공식 구현과 일치합니다. 독립 NumPy 행렬 계산에서도 `t=1.8023449533835`로 일치했습니다. 다만 **HAC lag는 관측 순번 기준**입니다. gap에 대한 시간 간격 보정까지 구현한 것은 아닙니다. 공식 구현도 등간격 시계열을 전제로 합니다. [statsmodels 공식 소스](https://www.statsmodels.org/stable/_modules/statsmodels/stats/sandwich_covariance.html)

- **ATR/각도:** `slope_atr_per_bar = β_log_per_second × TF_seconds × geometric_mean_price / ATR`입니다. 가격 OLS 기울기가 아니라 **로그 적합곡선의 중심 접선 기울기**입니다. ATR/봉 단위로 일관되지만 TF 간 동일 시간 척도는 아닙니다. 비교에는 `beta_log_per_hour/day`가 적절합니다. `degrees_ui=degrees(atan(K×slope))`, `K=1`은 slope에 단조 증가하며 수학적으로 −90°와 +90° 사이입니다.

- **창/표본 하한:** 정수 TF 지평에서는 `(end−H,end]`로 정확한 봉 수를 선택합니다. `resolve()`의 `required >= min_bars` 방향은 맞고, 부족한 조합은 통과하지 않습니다. 반면 **`trend_angle(s)` 자체는 30봉 하한만 강제**합니다. 1m 30봉으로 S/M/L 모두 값이 나오는 것은 재현됐습니다. 현재 Desk는 정상 parser 출력에 대해 별도 `resolve()`로 짧은 표시 창을 거부합니다.

- **Desk fit/피벗:** 끝점과 라벨은 같은 `TrendAngle`의 앵커·기울기를 사용합니다. 다만 끝점은 지수 적합곡선 자체가 아닌 **선형 가격축 접선**입니다. 라벨은 측정값이며 수익성·예측력 주장은 없습니다. 피벗 탐색은 `range(k,n−k)`이고 `confirmed_at`은 `index_b+k` 봉의 종료 시각이므로 오른쪽 k봉 지연을 지킵니다. 단, finding 1의 닫힘 경계가 공통으로 적용됩니다.

- **정책 표:** TREND/STRUCTURE/CVD에는 `required < min_bars`인 조합이 없습니다. D1 trend S는 **45 ≥ 30**입니다. STRUCTURE와 CVD는 각각 `50/100/200`, `20/50/100`으로 `min=preferred=count`가 일치합니다. RV는 아래 조합이 의도한 하한에 못 미쳐 **refused**됩니다.

  | TF | 거부되는 RV 역할: 필요봉/하한 |
  |---|---|
  | 1h | S: 24/30 |
  | 4h | S: 6/30, M: 42/100, L: 180/250 |
  | 1d | S: 1/30, M: 7/100, L: 30/250 |

- **Retention:** 요청하신 “L 이전 warm-up”을 적용하면 최대 PER_BAR warm-up은 **150봉**입니다. Hurst 1024 returns에는 1025 closes가 필요합니다.

  | TF | 보관 봉 | L+150봉 | Hurst 포함 병렬 필요량 `max(L+150,1025)` | 여유 |
  |---|---:|---:|---:|---:|
  | 1m | 2880 | 3030 | 3030 | **−150** |
  | 3m | 2400 | 2550 | 2550 | **−150** |
  | 5m | 2880 | 2166 | 2166 | +714 |
  | 15m | 2880 | 2166 | 2166 | +714 |
  | 1h | 2160 | 1590 | 1590 | +570 |
  | 4h | 2190 | 510 | 1025 | +1165 |
  | 1d | 1095 | 690 | 1025 | +70 |

  Hurst를 L 앞에 **추가로 이어 붙이는** 계약이라면 H1은 `60일+42.71일 > 90일`로 부족합니다. 그 해석에서는 4h만 충족합니다. 현재 raw-close 회귀와 마지막 ATR 계산이 그 추가 이력을 요구하는 것은 아니므로, 이를 현재 회귀 실패와 동일시하지 않습니다. 표의 보관 계약은 명확히 해야 합니다.

- **`policy_digest`:** 선언된 표의 출력 관련 값은 포함하고 정렬 직렬화도 안정적입니다. 그러나 **모든 파생 출력의 해시는 아닙니다.** `K_UI`, 회귀 하한·HAC 구현은 빠져 있습니다. `K_UI 1→2`로 각도가 바뀌어도 digest는 동일했습니다. F4도 cap/half-life를 변경하면서 `WEIGHT_POLICY_VERSION`은 v1을 유지했습니다.

- **F4 cap/dedup/carry:** 실제 5개 window를 모두 strength=1로 넣어도 가설별 signed 합은 **±0.75**로 제한됐습니다. 이는 신규 기여의 **순합** 제한이며 절댓값 합이나 decay·eviction을 포함한 전체 점수 변화 제한은 아닙니다. 저장된 항목에 대한 deadline 정렬은 결정론적입니다. 실제 생산자는 TF+종결 시각으로 window ID를 바꾸므로 새 닫힌 봉이 영구 차단된다는 주장은 **rejected**입니다. 11-field carry도 정상 재구축 테스트를 통과했습니다.

- **Reducer 예외/쓰기 생략:** 정상 모델과 기본 설정에서는 명시적인 예외가 naive `now`, `created_at > now`의 `ValueError`입니다. 손상된 객체는 접근·`replace()` 재검증에서도 실패할 수 있고, 잘못된 payload의 `TypeError/KeyError/ValueError`는 대개 read 단계에서 발생합니다. 기존 필드가 없는 정상 legacy 행은 기본값으로 처리됩니다. 예외는 WARNING으로 기록되지만 해당 심볼의 durable closure는 생략됩니다. 따라서 완료로 간주할 수 없습니다. 이미 `status=expired`인데 `closed_at=None/share=.4`인 모델은 예외 없이 그대로 남는 반례도 있습니다.

- **CAS 양방향:** **새 reader/옛 row는 정상**입니다. 동일 내용은 no-op, 변경은 저장, stale previous는 거부됐고 pre-U6 재해시 fallback도 성공했습니다. **옛 reader/새 row는 finding 4처럼 실패**합니다. reaper는 정상 최신 CAS를 보존하지만 역사 cutoff에는 안전하지 않습니다. 현재 replay driver는 새 저장소를 쓰므로 거래 결과 오염까지 확인된 것은 아닙니다.

- **교차 항목/성능:** 변경분에 새 `except: pass`는 없었습니다. F4 유지보수 실패는 WARNING입니다. 새 dict가 `None`을 식별자로 사용하는 문제도 확인되지 않았습니다. 2,000–3,000봉 × 6TF × 5심볼의 `trend_angles` 합성 측정은 **약 0.10초**였습니다. 현재 호출자는 Desk이며 **선택 심볼/TF의 도면 생성당 한 번** 계산합니다. 45초 scan이나 weapon별 호출은 없습니다. 엔진의 기존 14봉 소비자 교체는 명시된 U9-b 후속 범위입니다.

**Verify first — 10개**

1. `close_ms == fetched_ms`와 ±1ms에서 회귀·피벗 입력의 `close_time <= decision` 검증.
2. 미래 ledger/gate/update clock의 저장·과거 조회·expiry reducer 소비 거부 검증.
3. pre-U6/pre-F4/F4 payload 양방향 read·CAS·stale-CAS 검증.
4. retention 경계 이전 기준 행, 기간 내부 cutoff, 미봉인 최신 행 보존 검증.
5. cap=1 및 초과 원장에서 gate-only 증가 → 저장 생략 → 복원 동등성 검증.
6. 실제 5-window producer의 ±0.75 cap, 113개 경계, 다음 종결봉 dedup 해제 검증.
7. 전 TF/role의 resolve 하한과 정수·비정수 지평의 window 개수 계약 검증.
8. OLS/HAC 독립 행렬 대조와 gap에서의 lag 의미·축약 이력 계약 검증.
9. TF별 retention/warm-up 산식 및 3m 480행 중 진행봉 포함 시 M 확보 검증.
10. CDN 실패 캔버스의 S/M/L 실제 라벨 출력과 k번째 오른쪽 봉 전후 피벗 확인 검증.

| 변경 | Verdict |
|---|---|
| **U9-a `143bafd1`** | **fix-then-apply** — 닫힘 경계 S0, 3m 확보량, 창 계약·라벨 보완 |
| **F4 `93e15fe2`** | **fix-then-apply** — 미래 원장 경계, reaper 기준 행, decoder·gate 내구성 보완 |