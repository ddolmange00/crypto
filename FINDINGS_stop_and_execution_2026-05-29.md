# 진단 리포트 — 스탑로스 & 주문 실행 (2026-05-29)

> 작성: 외부 점검(가벼운 데이터 기반 진단). 코드 수정은 안 했고 **발견만** 기록.
> 데이터 출처: `reports/binance_virtual_orders.jsonl` (6,801 주문 레코드)
> 동기: "진입 자리는 좋은데 손절이 너무 빨라서 수익을 못 먹는다"는 가설 검증.

---

## TL;DR — 두 개의 치명적 문제

1. **🔴 주문의 97.5%가 거래소에서 거부됨** (6,630 / 6,801). 전략이 실행 자체가 안 되고 있음.
2. **🔴 체결된 진입의 손절이 현미경 수준** (median 0.28%, 전부 1% 미만). 크립토 노이즈에 즉사 → 출혈.

가설("손절 빠름")은 **데이터로 확정**됐고, 추가로 숨은 실행 붕괴까지 드러남.

---

## 발견 1 — 주문 거부 폭주 (97.5%)

| status | 건수 |
|---|---|
| rejected | **6,630** |
| filled | 171 |

### 거부 사유 분해
| 건수 | 사유 | 해석 |
|---|---|---|
| **4,944** | `ReduceOnly Order is rejected` | 청산/보호 주문이 **포지션 없이** 발사됨 → 포지션-상태 추적 desync 버그 |
| 1,307 | `Leverage exceeds configured cap` | 사이징이 레버리지 한도 초과 |
| 272 | `Margin is insufficient` | 마진 부족 |
| 64 | `Precision is over the maximum` | 수량 소수점 자리 초과 (LOT_SIZE/stepSize 미적용) |
| 10 | `MIN_NOTIONAL` | 최소 명목금액 미달 |
| 8 | `LOT_SIZE` quantity 0 | 수량 0 주문 |

### 진입/청산 비대칭
- 거부: 진입(reduce_only=F) **374** / 청산(reduce_only=T) **6,256**
- 체결: 진입 **80** / 청산 **91**
- → **청산/보호 주문 경로가 대부분 작동 안 함.** 진입이 어쩌다 체결돼도 보호 주문이 안 걸릴 위험(미관리 포지션 → 큰 손실).

**핵심 의심:** `ReduceOnly Order is rejected` 4,944건 = exit 주문이 매칭되는 라이브 포지션 없이 반복 발사. 포지션 라이프사이클/상태 추적을 점검해야 함.

---

## 발견 2 — 손절이 현미경 수준 (가설 확정)

체결된 진입 80건 전부의 손절 거리(`|entry − stop_loss| / entry`):

- **min 0.01% · median 0.28% · max 0.75%**
- **80/80 전부 1% 미만.**

크립토에서 0.4% 미만 스탑은 **몇 초 노이즈에 무조건 체결**됨. 수수료 왕복(~0.08%)까지 더하면 사실상 **진입 즉시 기대값 음수**.

### 근본 원인 사슬 (코드 추적 완료)
1. **tier1 시그널이 고정 % 스탑(변동성 무시)을 사용** — 이것이 출혈의 핵심:

   | 시그널 | 기본 SL | 파일 |
   |---|---|---|
   | `tier1_funding_cliff` | **0.4%** (`CRYPTO_FUNDING_CLIFF_SL_PCT=0.004`) | `engine/decide/signal/tier1_funding_cliff.py:58, 135, 139` |
   | `tier1_obi_extreme` | **0.4%** (`CRYPTO_OBI_SL_PCT=0.004`) | `engine/decide/signal/tier1_obi_extreme.py:63, 151, 155` |
   | `tier1_liquidation_reentry` | **1.0%** (`CRYPTO_LIQUIDATION_SL_PCT=0.01`) | `engine/decide/signal/tier1_liquidation_reentry.py:78` |

   → 산식: `stop = entry × (1 − sl_pct)` — **ATR(변동성) 완전 무시.**

2. **변동성 multiplier가 추가 압축**: `engine/observe/analysis/volatility.py:50-68`
   - quiet(<25 pct) → **0.85배**, normal → 1.0, elevated → 1.25, extreme → 1.6, crisis → 2.0
   - `apply_sltp_multiplier`(`volatility.py:86`)가 SL 거리에 곱함: `entry − distance × multiplier`
   - 0.4% × 0.85 ≈ **0.34%** → 측정 median 0.28%와 일치.

3. **ATR 기반 시그널은 정상** (범인 아님):
   - 예: `funding_flow`는 `wilder_atr(candles_15m, 14) × 1.5` (`engine/decide/signal/funding_flow.py:98, 117`) ≈ 1%+ 스탑.
   - 즉 문제는 **고정-% tier1 스캘프 시그널**에 국한됨(고빈도라 fill을 지배).

### 기각된 용의자
- `btc_fast_sl`, `reverse_exit` → **기본 OFF**(env 게이트). 직접 켜지 않았다면 무관.
- 숏 side 붕괴 버그 → 확인한 주요 caller들(`funding_flow`/`session_range_breakout`/`liquidation_recover`/`breakdown`/`keltner_rsi`)은 `side="short"`를 제대로 전달. (단, 모든 시그널을 다 확인하진 않음 — 신규 시그널 추가 시 `side` 인자 전달 여부 점검 권장.)

---

## 왜 돈을 잃는가 (종합)
1. 진입이 어쩌다 체결되면 → **0.28% 스탑이 노이즈에 즉사** + 수수료 → 천 번의 칼질.
2. 동시에 **청산/보호 주문 대부분 거부**(ReduceOnly 4,944) → 보호 안 걸린 포지션이 방치될 위험.
3. 결과: 전략이 **실행 자체가 안 됨** — 스탑은 현미경, 청산 경로는 붕괴.

---

## 권고 (우선순위)

1. **🔴 [1순위] 고정-% tier1 스탑 → ATR 스케일 전환.**
   `tier1_funding_cliff` / `tier1_obi_extreme` / `tier1_liquidation_reentry`의 `entry × (1−sl_pct)`를 **`entry − k×ATR`** (변동성 비례)로 교체. 스탑이 넓어지면 **사이징이 자동 흡수**(risk_engine이 `(mark−stop)×qty ≤ equity×max_risk_per_trade_pct`로 캡). 넓은 스탑 ≠ 더 큰 리스크.
   - 임시 완화책: 환경변수로 `CRYPTO_*_SL_PCT`를 크게(예: 0.004→0.015~0.03) 올려 즉시 출혈 둔화. 단 변동성 무시는 그대로라 ATR 전환이 정답.

2. **🔴 [1순위] ReduceOnly 거부 폭주(4,944) 추적.**
   exit/보호 주문이 라이브 포지션 없이 발사되는 원인 점검(포지션 상태 추적/idempotency/exit 트리거 조건). 보호 주문이 안 걸리면 1순위 스탑 수정도 무의미.

3. **🟡 레버리지/마진 거부(1,307+272).** 사이징이 레버리지 한도/가용 마진을 초과 — 사이징↔레버리지 정합 점검.

4. **🟡 스탑 로직 중앙화.** 스탑이 ~16개 시그널 파일에 분산(일부 ATR, 일부 고정-%, 일부 하드코딩 1.2×atr). 단일 스탑 정책 모듈로 모으면 튜닝·검증·일관성 확보.

---

## 검증 한계 (정직)
- 이 분석은 **`binance_virtual` (페이퍼) 주문 로그** 기반. 실계좌 거래와 다를 수 있음.
- **진짜 MAE(최대 역행폭) 분석은 불가** — 이 로그엔 체결 후 가격 경로가 없음. "넓은 스탑이었으면 순(純)양수였나"를 정량 확정하려면 **트레이드별 가격 경로(bar 데이터) 조인**이 필요. 단, 0.28% median + 고정-% 산식만으로도 스탑 과소(過小)는 코드 레벨에서 명백.
- 로그엔 **시그널/엔진 attribution 필드가 없어** per-signal 분해는 코드 추적으로 보완(주문 로그 자체로는 심볼별까지만 가능). → 향후 주문 로그에 `signal`/`engine` 필드 추가 권장(추적성).

---

## 다음에 정량 확정하려면
- 주문 로그에 `signal`/`engine` + 진입 시점 + 청산 시점/사유 필드 추가.
- 트레이드별로 진입~청산 사이 **MAE(역행 최대폭)**를 bar 데이터에서 계산 → 스탑이 "이겼을 거래"를 흔들어 나갔는지 per-signal로 측정.
- 그 데이터로 스탑 배수를 **추측이 아니라 백테스트로** 캘리브레이션.
