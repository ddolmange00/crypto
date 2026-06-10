# 세션 결과 — LSR 과발화 기전 확정 + self-relative percentile observe (2026-06-11)

> 주인님 지시: "LSR이 왜 8,032건 과발화하는지(임계 로직)를 보면 정확한 코드 fix가 나옵니다.
> 매 스캔 터지는 건 거의 확실히 임계가 너무 느슨한 거라, 그걸 조이는 게 #1 레버일 가능성이 큽니다.
> LSR 발화 메커니즘으로 한 단계 더 파보자."

## 1. 기전 확정 (Binance 공개 LSR 실분포 + entry_decisions 전수)

`LongShortRatioExtreme` 의 절대 임계 `_LSR_LONG_EXTREME=2.5`/`_LSR_SHORT_EXTREME=0.4`
(long_short_ratio_signal.py:36-37)가 **심볼·레짐 blind**. 군중 globalLongShortAccountRatio baseline
은 심볼마다 전혀 다른데 동일 상수로 '극단' 판정:

| 심볼 | p10 | p50 | p90 | `>=2.5` 발화율(1h, 최근 500h) |
|---|---|---|---|---|
| BTC | 1.15 | 1.73 | 2.14 | **0.0%** (구조적 사멸 — max 2.31<2.5) |
| ETH | 2.20 | 2.61 | 3.14 | **63.6%** (2.5=자기 p50~p70) |
| SOL | 2.87 | 3.41 | 3.75 | **100.0%** (매스캔) |
| XRP | 2.59 | 2.78 | 3.07 | 93.4% |
| BNB | 1.78 | 2.63 | 2.81 | 73.2% |
| DOGE | 2.11 | 2.35 | 2.60 | 16.8% |

→ 2.5 는 '극단'이 아니라 **'이 심볼이 알트인가'**를 잰다. cooldown/episode dedup 도 없음.

**전 모집단 실측(data/entry_decisions.jsonl, 156,484건):**
- LSR-endorsed(lsr>=2.5 & short) 진입 = **55,481건 = 전체 진입결정의 35.4%**.
- lsr 값분포: min=2.50, **p50=2.80**(임계 바로 위=baseline), max=4.05.
- **side 100% short**(0건 long) → 0.4 롱쪽 임계는 **완전 사멸**(군중이 절대 net-short 안 됨).
- engine 분포: LongShortRatioExtreme 33,668 + Breakdown 14,758 + Day15m 3,017 … = 절대극단 조건이
  여러 엔진의 숏을 동시 endorse 하는 **만연한 방향편향**(단일 엔진 문제 아님).

**⚠️ 절대상수 bump(2.5→3.5)는 fix 아님** — 여전히 symbol-blind(ETH 사멸·SOL 여전 perma-fire).

## 2. 정확한 fix = self-relative percentile (symbol-adaptive)

자기 24h(288×5m) 분포 percentile: short=자기 p90+, long=자기 p10−. + episode dedup(excursion당 1회).
→ BTC 도 발화가능(자기극단 시)·SOL perma-fire 정지·레짐드리프트 자동흡수·구조적 ~top-decile selectivity.
하이브리드 후보: `lsr >= max(절대floor, self_p90)`(진짜 crowding AND 자기극단).

## 3. 구현 (observe, 행동 무변경 — signal engine·절대임계 미변경)

- `binance_live_client.get_long_short_ratio_percentile(symbol, current)`: 자기 24h 분포 percentile(캐시).
- `MarketSnapshot.long_short_ratio_pct` 적재(`CRYPTO_LSR_PERCENTILE_ENABLED` default ON, rollback=0).
- `engine_profile._build_decision_context`: ctx 에 long_short_ratio_pct 추가 →
  **entry_decisions.jsonl(attribution SSOT, alt_gate 상류)**에 decision_id 동반 적재.
  (초기엔 executor 에 observe 했으나 라이브 검증서 alt_gate 하류라 alt 숏 드롭→cohort 0 → 레이어 이전.)
- `scripts/analyze_lsr_threshold.py`: entry_decisions 판독 — would_fire_relative(False=baseline) cohort
  net-R<0 & n>=30 → percentile enforce +EV 판정. historical lsr 값 버킷도 동작.
- `enforce_readiness_monitor` lsr_threshold 트랙 추가. 신규 테스트 19개(client 6 + analyzer 8 + ...).

**라이브 검증(PID 32376)**: `BTCUSDT short lsr=2.11 lsr_pct=85.1` — BTC 2.11 은 절대<2.5(미발화)인데
자기 pct=85.1 → percentile 이 symbol-adaptive 로 BTC 상대극단을 정확히 포착(절대임계 불가능).

## 4. 게이트 / 다음

- 회귀 **4482 passed**. codex_required(signal quant) — Codex reset(~09:26 KST) 후 `/codex-quant` confirmatory.
- enforce(절대→percentile 치환 + episode dedup)는 **pct cohort 누적(n>=30 baseline) + /codex-quant 후**.
  즉흥 enforce 금지(feedback_trading_algo_vetting). pct cohort 는 LSR 숏 fill 율이 낮아 느리게 누적
  (저빈도가 율속, [[project_low_freq_root_cause]]).
- 예비(n=42 historical join, 노이즈): lsr 값 2.5-2.6 버킷 mean net-R −0.39(최악, 임계 proximal),
  2.6-2.8 +0.15 — 약하게 'baseline-proximal=worse' 시사하나 n≪30 결론 아님.
- 커밋: 86ba146(percentile helper+snapshot) → 400a9d3 → b5db8ae(engine_profile 레이어 이전).
- 메모리: `project_low_freq_root_cause`(LSR 섹션 갱신).
