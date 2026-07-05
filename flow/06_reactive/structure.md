---
type: design
status: active
updated: 2026-07-04
component: reactive
tags: [crypto, reactive, ws, tier1, scalp, low-latency, restructure]
---

# 06_reactive — 구조도

> WS 틱/오더북 다근거 트리거 → **급변 즉시 진입**(반응형 단타, 저지연·시나리오 우회). 10-컴포넌트 재편(마스터맵 = `pipeline/board/FLOW_RESTRUCTURE_MAP.md`)의 06번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거).
> ⚠️ **structure 신규 작성 비중 큼**: 기존 flow 대응(decide/thesis)이 얇아 이 컴포넌트는 흡수 소스가 빈약하다(마스터맵 명시). 아래 계약·결정기준은 실코드(engine 13파일) 직접 read 기반 신규 서술이다.

## 1. 역할 (답하는 유일 질문)
"지금 이 순간 급변(청산 캐스케이드·오더북 극단·펀딩 절벽)이 터졌는가 — 터졌으면 시나리오 큐를 우회해 즉시 진입하는가?" — **저지연 반응형 진입 트리거.** 05_scenario(계획형: 언제·어디서 미리 좌표 잡고 대기)와 대비되는 **이벤트 구동 즉시 진입** 경로. 방향·좌표는 신호가 소유하고, EV·게이트·발주는 07_entry에 위임한다(자체 주문 발주 금지 — Executor.execute_signal 단일 경로).

## 2. 입출력 계약
- 입력:
  - WS 실시간 스트림 — `forceOrder`(청산), 오더북 깊이(OBI), 펀딩(funding cliff), 분봉 캔들(scalp 1m/3m, day 5m/15m). 상류 = 02_observe_symbol(`binance_ws_client`·`fast_path_runner`).
  - 다근거 동시 트리거 상태(볼밴 스퀴즈 + 청산맵 + 뉴스가 *함께* 정렬).
- 출력: `TradeSignal`(symbol/side/entry/stop/tp + reason) → `Executor.execute_signal`(07_entry). 시나리오 큐 미경유.
- 생산자→소비자:
  - Tier1 이벤트 3종(`Tier1LiquidationReentrySignal`·`Tier1ObiExtreme`·`Tier1FundingCliff`) → `tier1_dispatcher.py`(우선순위+쿨다운) → `Executor.execute_signal`.
  - multi_tf scalp/day 엔진(`scalp_1m_signal.evaluate` 등) → executor handoff(scenario 경유 or 직접, style=엔진 소유).

## 3. 결정 기준 (이 컴포넌트 고유 규율)
- **다근거 동시 트리거만** — 단일근거 금지. WS 다근거(볼밴 스퀴즈 + 청산맵 + 뉴스)가 *함께* 정렬할 때만 발화. 단발 신호로 FOMO 재진입 금지.
- **빡센 손절** — Tier1 청산 재진입 = TP +2%(`CRYPTO_LIQUIDATION_TP_PCT`) / SL −1%(`CRYPTO_LIQUIDATION_SL_PCT`) R:R 2.0, hold 5~15분. scalp/day도 타이트.
- **빈도 제한(FOMO 재발 방지)** — `tier1_dispatcher` per-symbol 쿨다운 `CRYPTO_TIER1_COOLDOWN_SEC`(default 300s=5분). 3 Tier1 신호가 심볼당 쿨다운 공유. 우선순위: `liquidation > obi_extreme > funding_cliff`(동시 발화 시).
- **저지연** — Executor는 동기 클래스라 dispatcher가 `asyncio.to_thread`로 offload → WS 루프 미차단.

## 4. 하위 모듈 (최종 형태)
- Tier1 이벤트 신호 — tier1_liquidation_reentry · tier1_obi_extreme · tier1_funding_cliff
- Tier1 라우터 — tier1_dispatcher (우선순위 + 쿨다운 + 비동기 offload)
- 분봉 반응 신호 — scalp_1m · scalp_1m_alma · scalp_3m (초~분 단위 즉시)
- day 반응/스윙 브릿지 — day_5m · day_15m · mtf_confluence_swing

## 5. 현재 구현 파일 매핑 (engine 13, 실코드 read 근거)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/decide/signal/tier1_liquidation_reentry.py` | 청산 캐스케이드 역방향 재진입(delay 60s, 1~3분 mean reversion) | [latent_coupling 04_strategy — §7] |
| `engine/decide/signal/tier1_obi_extreme.py` | 오더북 불균형(OBI) 극단 반응 | |
| `engine/decide/signal/tier1_funding_cliff.py` | 펀딩 절벽 반응 | |
| `engine/execute/execution/tier1_dispatcher.py` | WS 이벤트 → Tier1 3신호 평가 → 우선순위·쿨다운 → `Executor.execute_signal`(asyncio.to_thread) | [걸침 07_entry] execute_signal 호출 |
| `engine/decide/signal/multi_tf/scalp_1m_signal.py` | 1m scalp — EMA(9/21) cross + Stoch %K + 거래량 | |
| `engine/decide/signal/multi_tf/scalp_1m_alma_signal.py` | 1m scalp — ALMA 변형 | |
| `engine/decide/signal/multi_tf/scalp_3m_signal.py` | 3m scalp — BB(20,2σ) 역추세 + RSI 35/65 극단 | |
| `engine/decide/signal/multi_tf/day_5m_signal.py` | 5m day — Supertrend(10,3) flip + 거래량 | [걸침 05_scenario] |
| `engine/decide/signal/multi_tf/day_15m_signal.py` | 15m day — 1h HTF 정렬 + 15m EMA20 풀백 + breakout | [걸침 05_scenario] |
| `engine/decide/signal/multi_tf/mtf_confluence_swing.py` | 다-TF 동시발화 confluence(스윙 브릿지) | [걸침 05_scenario] |

> 상류 WS 인프라(`binance_ws_client`·`fast_path_runner`·`event_dispatcher`)는 02_observe_symbol / infra 소속 — 여기는 소비만. dispatcher가 그 하류.

## 6. 개편 방향
- **신규 경로(현재 뼈대 미표현).** reactive는 계획형 시나리오(05)와 별도 경로로 아직 flow 문서에 정식화되지 않았다 — 이 structure가 첫 정식 서술.
- **신호 좌표 존중 · born_pct 되돌림 강제 해제.** 반응형은 급변 순간 진입이라 "97% born_pct 되돌림 대기"(스윙 계획형 규율, 05_scenario 소유)를 강제하면 이벤트를 놓친다. reactive는 신호가 준 좌표로 즉시 진입, born_pct 되돌림 강제는 05에만 남긴다.
- **다근거 게이트 명문화** — 단일근거 발화 방지 규율을 dispatcher/신호 계약에 고정(현재는 개별 신호 임계로 흩어짐).
- 수렴 flow: **흡수 소스 빈약**(마스터맵 명시) — 기존 flow의 STYLE_SEPARATION_DESIGN/TF_STYLE_SR_REDESIGN(아카이브 git `e67614a^:flow/decide/signal/{STYLE_SEPARATION_DESIGN,TF_STYLE_SR_REDESIGN}.md`)에서 "스캘핑=초~분, style=엔진 소유" 원칙만 distill(→ plan.md). 대부분 신규 서술.

## 7. 연결
- 상류: 02_observe_symbol (WS 틱·오더북·청산맵·펀딩·분봉)
- 하류: 07_entry (`Executor.execute_signal` — EV·게이트·사이징·발주). reactive는 발주 안 함.
- 되먹임: 10_learn (반응형 진입 성적표 — 빈도제한·타이트 SL 효과 측정)
- **latent_coupling 주의(PRINCIPLES §3-J):** `Tier1LiquidationReentry`는 04_strategy의 `S_sweep_reversal_scalp` 전략 소속(config/strategies.py:124 `_SWEEP_SCALP_ENGINE_NAMES` 멤버, strategies.py:168)이나 **실행 경로는 여기 06_reactive**(`tier1_dispatcher`→`execute_signal`). style은 엔진이 소유(`trade_style="scalp"`, strategies.py:171)하므로 소속-실행 분리는 정합하나, **"소속(전략 라이브러리) ≠ 실행경로(reactive 저지연)"** 경계를 문서로 명확히 한다. 전략은 국면별 엔진셋 재료 공급, reactive는 그 엔진의 WS 즉시 발화 경로.
