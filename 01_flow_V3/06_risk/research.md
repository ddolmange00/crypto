---
type: research
status: active
updated: 2026-07-16
component: 06_risk
---

# 06_risk 자료조사

## 1. 핵심 판단

공격적인 봇에서 risk 층은 작은 주문을 만드는 장치가 아니다. **양의 순비용 edge가 확인된 기회에 대해
실행 가능한 최대량을 계산하되, 불확실한 입력을 0 위험으로 오인하지 않는 계좌 생존 불변식**이다.

기존 V3의 `grade→risk/leverage tier`는 제거한다. grade는 신호 설명력이지 경제적 기대값·capacity·tail
risk가 아니다. 사이즈는 `EdgeEstimate.net_r_lcb`, `ExecutionFeasibility`, portfolio state, venue bracket의
함수다.

## 2. 기존 코드 검증

### 확인된 강점

- `trade/risk/risk_engine.py:326-405`는 in-memory/disk kill, symbol, equity finite, daily loss,
  consecutive loss를 한 evaluate 경로에 모은다.
- `:554-566`은 open margin뿐 아니라 pending resting margin 예약을 합산하려는 계약이 있다.
- risk state 저장 실패를 `:300-311`에서 신규진입 fail-closed로 승격한다.
- reduce-only 보호 경로를 entry 제한과 분리하려는 `:329-370`의 방향은 재사용 가치가 있다.

### 확인된 결함

1. `risk_engine.py:533-535`: open position의 stop_loss가 없으면 heat 기여 0으로 skip한다. 실제로는
   최대손실이 정의되지 않은 `UNKNOWN`이므로 risk increase를 차단해야 한다.
2. `correlation_guard.py`는 unknown pair를 통과시키고 pairwise threshold만 사용한다. rho 0.70~0.79
   여러 포지션과 cold start crowding을 aggregate하지 못한다.
   2-a. **[추가 확인 2026-07-19] 등록된 KNOWN 쌍 11개도 fail-open** — `_DEFAULT_CORRELATION`
        리터럴 키 11개가 정렬 안 된 순서(a>b)로 저장돼 있고, 조회 `get_correlation`은
        `_key(a,b)`(알파벳 정렬 튜플)로 `.get()` 하므로 이 11쌍은 항상 `None`(=미등록=무차단)
        으로 샌다. 즉 결함은 "unknown pair 통과"에 그치지 않고 **등록된 고상관 쌍까지 통과**한다:
        BTC·BNB(0.75)/BTC·ADA(0.72)/BTC·AVAX(0.80)/BTC·ATOM(0.74)/ETH·AVAX(0.85)/ETH·DOT(0.80)/
        ETH·ATOM(0.78)/ETH·ADA(0.74)/SOL·AVAX(0.83)/SOL·NEAR(0.81)/SOL·DOT(0.78) (29쌍 중 11쌍).
        라이브에서는 동적 rolling ρ(default ON, 첫 스캔 후 warm)가 정적 fallback보다 우선해 대체로
        가려지나(→ inert), 콜드캐시(재시작 직후)·동적 OFF·히스토리<31 심볼·대시보드 export 프로세스
        (별도 프로세스 빈 캐시)에서는 정적 fallback이 물려 실제로 fail-open 한다. S0 아님(fail-open,
        하류 margin/concurrent/tier 캡이 추가 게이팅). **R4 PSD cluster model(심볼별 cluster 라벨 기반)
        은 순서 의존 pairwise 조회 자체를 없애 이 버그 클래스를 구조적으로 제거**하므로, 재작성은
        "미등록 pass-through"뿐 아니라 이 "등록 쌍 ordering fail-open"까지 함께 덮어야 한다.
        (근거: `trade/risk/correlation_guard.py` 리터럴 33-67 vs `_key` 74-76·조회 116/126.)
3. `liquidation_gate.py:170-185`는 blended add의 SL/entry/side/qty가 없을 때 fail-open한다.
4. `config/settings.py:341-347,376-383`의 base risk와 scale, margin cap이 각각 검증되고 effective product
   상한이 없다. 감사에서 base 5%×scale 10과 margin 200% config가 validate를 통과했다.
5. `settings.py:455-456`은 `max_total_margin_pct >= 0`만 검사해 1 초과를 허용한다.
6. `risk_engine.py:406-494`는 position count, tier cap, pairwise correlation이 병렬로 겹치며 하나의
   portfolio risk model로 닫히지 않는다.
7. `trade/entry/executor.py`가 risk 이전에 quantity/leverage/notional을 계산하고 leg2에서 다시 cap한다.
   06의 sole authority가 아니다.
8. `risk_engine.py:156-160`, `entry/executor.py:1011-1029`, `execute/risk_submit.py:94-101`은 boolean
   check 뒤 broker call을 분리한다. 그 사이 kill/portfolio 상태가 변하는 check-then-submit 경합은 S0이며,
   monotonic kill epoch와 one-use approval consume으로 닫아야 한다.

## 3. 외부 근거

### Binance 공식·준공식 자료

- USD-M 유지증거금은 notional bracket별 MMR과 maintenance amount로 계산되며, notional이 커지면 허용
  leverage와 MMR이 달라진다. 정적 `BTC=0.004` 하나로 운영 청산가를 확정할 수 없다.
- liquidation은 mark price와 margin mode에 의존한다. cross와 isolated 공식을 구분해야 한다.
- 거래소는 leverage/margin tier를 변경할 수 있으므로 public market/account metadata snapshot의
  `as_of/version`을 approval에 묶어야 한다.

참고:
- [Binance Leverage and Margin of USD-M Futures](https://www.binance.info/en/support/faq/detail/360033162192)
- [Binance USD-M Notional and Leverage Brackets API](https://developers.binance.com/docs/derivatives/usds-margined-futures/account/rest-api/Notional-and-Leverage-Brackets)
- [Binance USD-M Contract Specifications](https://www.binance.com/en/support/faq/usd-margined-usd-m-perpetual-futures-contract-specifications-360033161972)

### 성장률과 파산위험

- Kelly는 추정 확률이 정확하고 반복 가능한 양의 edge라는 강한 전제를 가진다. 추정오차가 있으면
  과대배팅이 된다.
- fractional Kelly는 growth와 security trade-off를 만들지만, 그것도 하드 risk cap을 대체하지 않는다.
- 따라서 본 시스템은 Kelly를 필수 master로 쓰지 않고, locked validation 뒤 추가되는 선택적 upper
  bound로만 둔다. `net_r_lcb > 0`은 Kelly on/off보다 앞선 독립 게이트다.

참고:
- [MacLean, Ziemba, Blazenko - Growth Versus Security](https://ideas.repec.org/a/inm/ormnsc/v38y1992i11p1562-1585.html)
- [Risk averse fractional trading using current drawdown](https://arxiv.org/abs/1612.02985)

## 4. 수학적 계약

### 4.1 위험량

```text
stop_distance_quote = abs(entry - stop)
stop_frac = stop_distance_quote / entry
risk_cash = equity * risk_fraction
notional = risk_cash / stop_frac
qty = risk_cash / stop_distance_quote
```

예: entry 100, stop 98, equity 10,000, risk_fraction 1%면 stop_frac 2%, risk_cash 100,
notional 5,000, qty 50이다. leverage는 이 위험량을 바꾸지 않고 initial margin만 바꾼다.

### 4.2 gap·비용 tail

SL은 보장가격이 아니다. `actual_risk_cash`의 stress 버전은 stop distance에 gap-through, impact tail,
fee, funding을 더한 값으로 계산한다. normal risk와 stressed risk 모두 cap을 통과해야 한다.

### 4.3 leverage

운영 계산은 venue bracket adapter가 소유한다. Stage 1 pure core는 adapter가 제공한
`max_leverage, mmr, maintenance_amount, liquidation_price`를 검증하고 자체 상수로 덮지 않는다.

## 5. portfolio heat와 correlation

- raw heat: open + pending + residual order의 stop-based risk cash 합 / equity.
- missing stop/mark/qty는 0이 아니라 unknown.
- correlation matrix는 충분한 표본, timestamp, PSD 여부를 가져야 한다.
- cold start는 같은 방향 cluster에서 보수적 rho를 사용하거나 risk increase를 거부한다.
- 단일 pair threshold는 최후 deny line이고, 기본은 cluster별 marginal contribution과 aggregate cap이다.

## 6. reservation 원장

```text
PROPOSED -> RESERVED -> PARTIALLY_CONSUMED -> CONSUMED
                    \-> RELEASE_PENDING -> RELEASED
                    \-> UNKNOWN_RECONCILE
```

- immutable reservation id + intent digest + portfolio version.
- leg1이 전체 ladder risk share를 예약하되, 실제 금액은 06이 산출한다.
- fill delta마다 reservation을 monotonic하게 consumed로 옮긴다.
- ACK 유실/상태 불명은 release하지 않고 UNKNOWN_RECONCILE로 잠근다.

## 7. 창의적 보완 아이디어

### 채택

1. **Binding constraint telemetry**: 실제 크기를 제한한 min 항을 기록해 edge 부족, depth 부족, margin
   부족을 구분한다.
2. **Shadow ruin envelope**: 주문마다 현재 risk와 stress risk에서 연속 N회 손실 후 equity 경로를 함께
   기록한다. runtime 승인 규칙이 아니라 Stage 2 ceiling 검토 자료다.
3. **Capacity decay on adverse selection**: 동일 strategy/liquidity cell에서 fill 후 단기 adverse move가
   누적되면 04 feasibility capacity의 calibration 입력으로 돌린다.
4. **Approval staleness budget**: 가격뿐 아니라 portfolio version, bracket version, health revision 중 하나가
   변하면 approval을 재사용하지 않는다.
5. **Tail-coincidence overlay**: liquidation cascade/contagion에서는 평시 correlation 대신 conservative
   cluster stress matrix를 사용한다.

### 기각

- grade S이므로 max leverage.
- SL이 타이트하므로 자동으로 큰 qty.
- unknown stop/correlation을 0 risk로 간주.
- minNotional을 위해 qty 올리기.
- leg2를 최초 approval로 재사용.
- fixed 5 bps slippage 하나로 모든 size/state 검증.

## 8. 기존 파일 처분

| 기존 자산 | 판정 | 처리 |
|---|---|---|
| kill/daily-loss persistence | EXTRACT | typed PortfolioRiskSnapshot/Policy로 이동 |
| finite/order geometry guards | EXTRACT | pure validators로 이동 |
| pending_resting_margin | EXTRACT | reservation ledger projection으로 통합 |
| compute_used_margin | REWRITE | margin mode/bracket/version aware |
| portfolio heat loop | REWRITE | unknown fail-closed + reservations 포함 |
| correlation_guard | REWRITE | PSD cluster model |
| liquidation_gate | REWRITE | all inputs required for risk increase |
| executor `_position_size`/leg2 caps | DELETE-AT-CUTOVER | 06 sole sizing으로 대체 |
| Settings 다중 sizing env | DELETE/CONSOLIDATE | tuning config object 한 경로로 축소 |

## 9. AcceptanceSpec

1. 모든 수치 NaN/inf/음수 property tests.
2. `base=.05 × scale=10`, margin cap 2.0 validation 실패.
3. stop 없음/side 반대 stop/unknown correlation/MMR은 신규·add DENY, reduce-only 가능.
4. `net_r_lcb <= 0`은 Kelly off에서도 DENY.
5. open+pending+partial+new risk가 aggregate cap 이하.
6. leg2 blended geometry가 청산버퍼를 깨면 DENY/cancel reservation.
7. 같은 intent concurrent approval은 reservation 1개.
8. approval payload digest/portfolio/bracket version 변경 시 07 제출 거부.
9. after-all-multipliers effective risk가 hard ceiling 이하.
10. forbidden mainnet order endpoint와 risk bypass 0.
11. approval 뒤 kill epoch가 증가하면 concurrent consumer 포함 submit 0.

## 10. 2026-07-16 공식 청산·공동예산 보강 조사

- Binance 공식 USD-M 문서는 maintenance margin을
  `stop_notional * maintenance_margin_rate - maintenance_amount`로 정의한다.
- 공식 liquidation FAQ는 isolated margin에서 다른 계약의 TMM/UPNL을 0으로 두고, position quantity,
  MMR, maintenance amount를 해당 tier와 함께 대입하라고 명시한다.
- tier가 달라지는 notional이면 다른 tier의 MMR/maintenance amount로 재계산해야 하므로, 단일 bracket
  계산을 전체 venue liquidation engine으로 과장하면 안 된다.
- 채택 구현: 현재 bracket 안에서 후보 leverage를 높은 값부터 순회해
  `isolated_margin - stop_loss >= maintenance_margin_at_stop + liquidation_buffer`를 만족하는 최대 leverage만
  허용한다. maintenance amount를 실제 후보 notional에서 소비한다.
- 공동 ladder는 `group_risk_cap_cash = equity * edge_risk_fraction`을 공유하고 각 leg는
  `group_cap * allocation_frac`만 요청한다. 동일 group 기존 active reservation을 차감하며 durable prepare가
  원자적으로 group 합계를 재검한다.

공식 근거:

- https://www.binance.com/en-IN/support/faq/detail/b3c689c1f50a44cabb3a84e663b81d93
- https://www.binance.com/en/support/faq/detail/360033162192

---

## R4 사이징 설계 — 외부 이론 조사 (Stage 0 A2, 2026-07-16 · Grok 다출처)

> 근거 검증(§7-2): peer-reviewed(Baker&McHale 2013 Decision Analysis · Bühlmann credibility · Thorp fractional Kelly) 기반, 방법론=문헌 합의(높음). **구체 수치(k·p0)는 Grok 자체가 "문서용 후보, 하드코딩 금지, Stage 2 실측 재추정"으로 표시** — load-bearing 미채택, 후보 범위로만. 전문 = grok A2 out.

### 핵심 진단 (현 `edge_risk_slope` 구조 = 문헌상 안티패턴)
- `risk_fraction = min(cap, net_r_lcb × slope)`는 **이중 페널티**: LCB는 이미 보수적 추정(mean − z·se), 소표본 se↑ → LCB↓. 여기에 선형 스케일을 곱해 보수성이 중첩 → 좋은 전략도 persistently 과소.
- **LCB의 올바른 자리 = "이 edge를 믿을 수 있나"(eligibility 게이트)**이지 "얼마 걸까"(size scale)가 아니다. Bayesian Kelly 문헌은 LCB를 사이즈 계수로 쓰지 않는다.

### 대체 설계 방향 (문헌 정합)
```
size_risk_% = style_base_R[style] × grade_mult[grade] × (fractional Kelly 천장 = 참조만)
            → min( edge_budget, depth_capacity, margin_cap, trade_risk_cap, liquidation_cap )
edge 추정: ê = shrink(raw; prior, k, n),  Z = n/(n+k)   # 티어 캘리브·게이트용
LCB(ê) → eligibility only (스킵/강등),  NOT size multiplier
```
- **Master 변수 = equity 대비 risk-to-SL(%R).** notional·leverage = 결과값(= risk$/SL%), 목표값 아님. (실제 리스크 = notional × SL거리, §철학 정합.)
- **Kelly = 천장 참조만**(fractional 0.25–0.5 of full on **shrunk** edge), master 아님.
- **Grade 배율은 shrunk-EV 순위 A≥B≥C(단조) 검증 후에만 고정** — 비단조면 자본배분 역전(anti-edge). 티어 동결·재라벨.
- **스타일 분리**: 스캘프(다회·소R·funding 단기) vs 스윙(소회·대R·funding 차감 후 net). 동일 grade라도 %R 절대값 비교 금지.

### 티어 후보 범위 (문헌 밴드 — 백테 숫자 아님, Stage 2 실측 대상)
| 스타일 | Base %R | Grade 배율(단조 전제) | 근거 |
|---|---|---|---|
| 스캘프 | 0.5–1.0% | C 0.6× · B 1.0× · A 1.3–1.5× | fixed fractional 하단 |
| 데이/스윙 | 1.0–2.0% | C 0.7× · B 1.0× · A 1.4–1.8× | Van Tharp 1–2% 밴드 |
| 포지션/이벤트 | 1.5–2.5%(희소) | A만 상위·C 스킵 | 공격형 "큰 진입" 구간 |
- 포트폴리오 heat: Σ%R ≤ 총 R 상한(6–10% 후보, 단일 문헌값 없음 — 계좌 생존 정책).

### Shrinkage 초기 후보 (근거 범위만 — 직관 하드코딩 금지, Stage 2 K=EPV/VHM 재추정)
- 승률 prior p0 = 0.45–0.52 (중앙 0.48; 스타일·엔진패밀리 base-rate 우선, empirical Bayes).
- net-R prior μ0 = 0 (비용 후).
- k = 50–200 (중앙 100; 민감도 {50,100,200}). 보수 150–300, 공격 40–80. **eligibility는 보수 k, 티어 상승만 반응형** 분리 가능.

### 미검증(Stage 2 실측 필요)
암호선물 전용 grade→%R 테이블 수치 · p0 구체값 · LCB 게이트 임계(0 vs 소양+) · 코어6 상관 티어 합산.

### 기각 유지 (anti-idea §8)
11인자 곱연쇄 · 비단조 고정 배수 · full/raw-Kelly master · LCB×slope master.
