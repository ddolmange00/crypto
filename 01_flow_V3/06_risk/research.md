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

---

## 2026-09-08 — PM-B(Codex gpt-6-astra) R4: 성장 최적 리스크 정책의 수학 (원문 전문 · V2 rebuild §15.4 근거)

> 요청 = 대표님 09-08 판정(수치 위험 계약 해제, 실거래 차단만 절대) 후 리스크 정책 수학 재설계. 판정 accepted-with-edits. 요지 = `DESIGN_V2_REBUILD.md` §15.4. 아래는 원문 그대로(경로 링크는 작성 시점 로컬 경로).

대표님, **PM-B 판정은 `accepted-with-edits`입니다.** 기존 수치 위험 계약의 구속 해제와 성장 중심 재설계에 동의합니다. 다만 §15의 **“청산=계좌 −100%”**, **“양의 엣지=다음 거래에서 회복”**이라는 설명은 수정해야 합니다.

제안하는 정책은 **불확실성을 반영한 포트폴리오 로그 성장 최적화**입니다. 위험 비율·증거금·레버리지·기회 선별을 함께 계산하고, 탐색도 미래 수익 개선 가치로 평가합니다. 아래 운영점은 **PM-B 제안**이며, 아직 PM-A와 공동 합의되었다고 표시하지 않습니다.

`P/`는 `00_auto_trade/src/auto_trade/`, `T/`는 `tests/auto_trade/`입니다. 저장소는 읽기만 했습니다.

**1. PM-A의 §15.2·15.3 해석 판정**

| 항목 | 판정 | 근거와 필요한 수정 |
|---|---|---|
| 실거래 발주·서명·계정 기능 차단 | **accepted** | 대표님이 명시적으로 남긴 절대 경계입니다. [계획서:335](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:335) |
| 일손실 5%, heat 6/4%, 증거금 50%, 레버리지 10, 고정 위험·RR·drift·노출 예산·3심볼 선별 해제 | **accepted** | 기존 값은 비교 실험의 기준 정책으로 사용할 수 있지만, 새 정책을 구속하지 않습니다. [계획서:336](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:336) |
| mutation 단일경로·원자적 reservation·kill epoch·PIT 유지 | **accepted** | 중복 자본 사용·취소된 승인 재사용·미래 정보 유입은 수익 계산 자체를 거짓으로 만듭니다. 실제 승인·체결 경계가 존재하므로 재사용합니다. [effect_store.py:4032](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:4032), [effect_store.py:8687](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8687), [calibration.py:1959](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1959) |
| 청산 시뮬레이션 유지 | **accepted** | 청산·강제 축소·수수료·체결 실패를 누락하면 레버리지의 비용을 누락합니다. |
| “청산 회피는 수익 조건이므로 유지” | **수정** | 청산 비용을 목적함수에 반드시 포함하고, 회피 수준은 최적화합니다. **청산 확률 0을 새로운 절대 제약으로 만들지는 않습니다.** |
| “섀도우 계좌 청산은 실제 −100%” | **rejected** | 개별 isolated 포지션 청산과 전체 계좌 파산은 다릅니다. 현재 코드도 isolated 모델을 사용합니다. [liquidation.py:20](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:20), [models.py:674](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:674) |
| 수동 kill 존치 | **accepted** | 대표님의 중단 도구로 유지합니다. 현재 수동 축과 자동 축이 분리되어 있습니다. [kill.py:1497](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/kill.py:1497), [kill.py:1554](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/kill.py:1554) |
| 재무 자동 kill 임계를 두 PM이 설정 | **accepted-with-edits** | 고정 손실률을 다시 정하기보다, **계속 운용의 가치·분포 변화·청산 노출**에서 결정합니다. 단순 손실 발생과 모델 실패를 구분해야 합니다. |
| 로그 성장 최대화 | **accepted-with-edits** | 셀별 독립 계산에서 끝내지 않고 전체 평가자산·동시 포지션·시간·비용·학습까지 포함해야 합니다. [계획서:338](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:338) |
| 일 10%를 주요 성과, 20%를 확장 목표로 해석 | **accepted** | 대표님 판정과 부합합니다. 다만 평균·복리·목표 달성일 비율을 구분합니다. [계획서:342](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:342) |
| “매매를 잘하면 다음 거래에서 회복”이 양의 엣지의 정의 | **rejected** | 양의 엣지는 반복 시행의 기대값입니다. 다음 거래의 승리나 손실 회복을 보장하지 않습니다. |

청산은 mark price와 유지증거금 조건으로 발생하며, isolated에서는 해당 포지션에 배정한 자본이 계산에 들어갑니다. 실제 청산 가격·비용도 단순 경계가격과 다를 수 있습니다. 따라서 **포지션 청산 손실, 계좌 전체 손실, 계좌 파산을 각각 기록**해야 합니다. [Binance 청산 설명](https://www.binance.com/en/support/faq/detail/360033525271), [USDⓈ-M 청산가격 계산](https://www.binance.com/en/support/faq/detail/b3c689c1f50a44cabb3a84e663b81d93)

회복 산술은 다음과 같습니다.

\[
\text{낙폭 }D\text{ 이후 필요한 수익률}=\frac{D}{1-D}
\]

20% 손실은 25%, 50% 손실은 100% 수익이 필요합니다. 다음 거래에서 현재 자산의 \(r\)를 위험에 노출한다면, 한 번에 회복하려면

\[
R_{\text{next}}\ge \frac{D}{r(1-D)}
\]

가 필요합니다. **직전 손실액을 다음 거래의 사이징 입력으로 직접 사용하지 않습니다.** 손실이 새 정보라면 분포 추정에 반영하고, 단순 회복 욕구라면 반영하지 않습니다.

시간 해석도 보완합니다. **모든 운영·일별 성과 기준은 KST**, 미국 발표·세션 비교는 `America/New_York` 등 원출처 시간대와 DST를 사용합니다. UTC는 같은 순간을 저장·정렬하는 내부 표현입니다. `UST=UTC`로 해석하지 않습니다. 현재 일 경계는 이미 KST이므로 보존합니다. [계획서:332](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:332), [portfolio_reducer.py:341](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:341)

또한 §15 이전의 “안전 한도 보존”, “1.2·1.8 먼저 완화 금지”, “일손실 상향 위임 불가”는 새 판정과 충돌합니다. 실행자가 다시 옛 제약을 적용하지 않도록 해당 본문·착수 프롬프트를 함께 고쳐야 합니다. [계획서:152](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:152), [계획서:228](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:228), [계획서:245](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:245), [계획서:270](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:270)

**2. 성장 최적 리스크 정책의 수학**

**2-a. 목적함수와 계좌 단위**

시점 \(t\)의 평가자산을 \(W_t\), 정책을 \(\pi\), 지금까지 실제로 가용했던 정보를 \(\mathcal F_t\)라고 정의합니다. 평가자산에는 현금·미실현손익·수수료·실현 펀딩·청산 비용이 일관되게 들어갑니다.

기본 목적은 거래당 R 평균이 아니라 **달력시간당 전체 자산 로그 성장**입니다.

\[
G_H(\pi)=
\frac1H
\mathbb E\left[
\log\frac{W_{t+H}^{\pi}}{W_t}
\;\middle|\;\mathcal F_t
\right]
\]

\(H\)는 KST 달력일 단위입니다. 보유시간이 다른 scalp·day·swing을 거래당 기대값만으로 비교하지 않습니다.

추정된 분포를 정답으로 취급하지 않기 위해, 현재 증거와 양립하는 **공동 경로 분포 집합** \(\mathcal U_t\)를 사용합니다.

\[
\underline G_H(\pi)=
\inf_{Q\in\mathcal U_t}
\frac1H\mathbb E_Q\left[
\log\frac{W_{t+H}^{\pi}}{W_t}
\right]
\]

\(\mathcal U_t\)에는 다음 불확실성이 들어갑니다.

- 셀의 평균·승률·payoff 추정 오차.
- 시간 의존성과 동시 손실.
- 현재 체결비용·크기별 시장충격·펀딩.
- 손절 관통·청산·미체결 경로.
- 현재 정책과 과거 정책 사이의 차이.

낙폭은 별도로 정의합니다.

\[
D_H(\pi)=
\max_{t\le u\le t+H}
\left(
1-\frac{W_u^\pi}{\max_{t\le v\le u}W_v^\pi}
\right)
\]

\[
\overline D_H(\pi)=
\sup_{Q\in\mathcal U_t}
\operatorname{CVaR}_{0.95,Q}[D_H(\pi)]
\]

여기서

\[
\operatorname{CVaR}_{q}(Z)
=
\min_z
\left[
z+\frac{1}{1-q}\mathbb E(Z-z)_+
\right]
\]

입니다. 정책 탐색에는 다음 형태를 사용할 수 있습니다.

\[
\max_{\pi}
\left\{
\underline G_H(\pi)-\eta\,\overline D_H(\pi)
\right\}
\]

**\(\eta\)는 시장에서 저절로 발견되는 상수가 아닙니다.** 성장과 낙폭 사이에서 어디를 선택할지 나타내는 PM의 선호입니다. 실제 선택 규칙은 2-f에 명시합니다.

계좌 전체가 0이 되는 사건에는 \(\log 0=-\infty\)가 적용됩니다. 따라서 전체 파산을 허용하면서 순수 기대 로그 목적을 유지할 수는 없습니다. 파산을 유한한 페널티로 바꾸려면 목적함수 자체를 바꾼 것으로 기록해야 합니다. 시뮬레이터가 파산 직전에 예외로 종료되어 성적표에서 빠지는 것은 허용하지 않습니다.

**2-b. 셀별 사이징과 fractional Kelly의 유도**

셀 \(c\), 진입가 \(e\), 구조·관리 정책이 정한 스톱 \(s\), 수량 \(q\)에 대해

\[
\Delta=|e-s|,
\qquad
r=\frac{q\Delta}{W_t}
\]

로 정의합니다. \(r\)는 **계획된 가격위험 비율**입니다. 실제 최대손실 비율이라는 뜻은 아닙니다.

비용 후 R은

\[
X_c(q)=
\frac{
\text{가격손익}
+\text{펀딩 수취}
-\text{수수료}
-\text{집행비용}
-\text{청산비용}
}{q\Delta}
\]

입니다. 손절 관통과 청산으로 \(X_c<-1\)이 될 수 있습니다. 크기가 커지면 비용이 달라지므로 일반적으로 \(X_c\)는 \(q\)에도 의존합니다.

먼저 분포가 고정된 단일 거래의 경우,

\[
g_c(r)=\mathbb E[\log(1+rX_c)]
\]

이며 내부 최적점은

\[
\mathbb E\left[\frac{X_c}{1+rX_c}\right]=0
\]

을 만족합니다. 또한

\[
g_c''(r)=
-\mathbb E\left[\frac{X_c^2}{(1+rX_c)^2}\right]\le0
\]

이므로, 허용 구간에서 일차원 해를 안정적으로 찾을 수 있습니다. 비용·체결확률이 크기에 따라 변하면 그 변화까지 목적함수에서 다시 계산합니다.

승리 \(+b\), 패배 \(-a\), 승률 \(p\)인 두 점 모델에서는

\[
g(r)=p\log(1+br)+(1-p)\log(1-ar)
\]

\[
r_K=
\left[\frac{pb-(1-p)a}{ab}\right]_+
\]

입니다. 이는 손실이 항상 \(-1R\)인 경우에만 흔히 쓰는 \(p-(1-p)/b\)로 단순화됩니다.

예를 들어 \(p=0.45,b=1.5,a=1\)이면

\[
r_K=0.083333\ldots
\]

입니다. 이번 검산에서 직접 수치 탐색 결과도 \(0.08333\)으로 일치했습니다. **이 숫자는 가정 모델의 해이며 현 봇 권장 비율이 아닙니다.**

불확실성이 있을 때의 운영 해는 다음입니다.

\[
r_c^{\rm robust}
=
\arg\max_{r\in\mathcal A_c}
\inf_{Q\in\mathcal U_c}
\mathbb E_Q[\log(1+rX_c)]
\]

소규모 위험의 이차 근사는

\[
g(r)\approx r\mu-\frac12r^2m_2,
\qquad m_2=\mathbb E[X^2]
\]

입니다. 분산만 쓰는 근사가 아니라 **이차 모멘트**를 사용합니다.

평균 하한 \(\mu_L\), 이차 모멘트 상한 \(m_{2,U}\)가 있으면

\[
r_{\rm quad}
=
\frac{[\mu_L]_+}{m_{2,U}}
\]

를 초기 해로 사용할 수 있습니다. 단순 대입 해 \(\hat r=\hat\mu/\hat m_2\)와 비교하면

\[
f_{\rm uncertainty}
=
\frac{r_{\rm quad}}{\hat r}
=
\frac{[\mu_L]_+}{\hat\mu}
\frac{\hat m_2}{m_{2,U}}
\]

입니다. 이것이 **평균의 불확실성과 손실 분포의 불확실성에서 유도되는 fractional Kelly**입니다. 고정 ½ Kelly를 관례로 사용하지 않습니다.

다만 이차 근사는 꼬리에서 부정확합니다. 최종 승인에는 전체 분포의 로그 목적함수를 사용하고, 근사는 초기값·진단값으로 남깁니다.

`n_eff`의 역할도 명확히 합니다. 평균 추정치의 표준오차가 \(SE(\hat\mu)\)라면

\[
n_{\rm eff}\approx
\frac{s_X^2}{SE(\hat\mu)^2}
\]

로 정보량을 요약할 수 있습니다. 실제 \(SE\)는 같은 시장충격·보유 중첩·시간 의존성을 반영한 블록 또는 HAC 추정에서 얻습니다. **독립 표본 수를 줄였다는 이유만으로 모든 통계 검정이 정확해지는 것은 아닙니다.**

현재 구현은 1시차 자기상관 조정과 같은 클러스터의 비중첩 포지션 수 중 작은 값을 사용합니다. 출발점으로 재사용하되 일반적인 의존구조 전체를 보장하는 추정량으로 설명하지 않습니다. [effective_n.py:43](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/effective_n.py:43), [effective_n.py:84](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/effective_n.py:84)

수축의 유도 예시는 다음과 같습니다.

\[
\hat\mu\mid\mu\sim N(\mu,v),\quad
\mu\sim N(\mu_0,\tau^2),\quad
v\approx\frac{s^2}{n_{\rm eff}}
\]

\[
a_n=\frac{\tau^2}{\tau^2+v}
=\frac{n_{\rm eff}}{n_{\rm eff}+s^2/\tau^2}
\]

\[
m=\mu_0+a_n(\hat\mu-\mu_0),
\qquad
v_{\rm post}=a_nv
\]

따라서 \(k=s^2/\tau^2\)이면 기존 \(n/(n+k)\) 형태가 나옵니다. \(\tau^2\)는 비교 가능한 패밀리·정책의 과거 자료로 추정하고, 현재 평가 구간을 사용하지 않습니다.

\[
m-z_{1-\alpha}\sqrt{v_{\rm post}}
\]

는 위 가정하의 **사후 신용하한**입니다. 빈도주의 LCB와 이름·보장을 혼용하지 않습니다.

특히 **“베이지안이면 불확실성만큼 자동으로 Kelly가 줄어든다”도 일반적으로 틀립니다.** 고정 payoff의 이항 문제에서 기대효용은 \(p\)에 선형이므로 사후 평균만 들어갑니다. 추가 축소는 사전분포, 강건 목적, 추정 오차에 대한 별도 기준에서 나와야 합니다. [Baker·McHale 원문](https://www.researchgate.net/profile/Rose-Baker-6/publication/262425087_Optimal_Betting_Under_Parameter_Uncertainty_Improving_the_Kelly_Criterion/links/54abd3ea0cf2ce2df669133d/Optimal-Betting-Under-Parameter-Uncertainty-Improving-the-Kelly-Criterion.pdf)

운영에서는 **수축·LCB·꼬리 불확실성이 이미 포함된 해에 같은 이유의 배수를 다시 곱하지 않습니다.**

또한 다음 정보는 구분합니다.

- **미측정:** 정보 부족입니다.
- **측정됐지만 불확실:** 가능한 양·음의 엣지가 공존합니다.
- **측정된 음의 엣지:** 현재 근거로 수익 목적 배분을 하지 않습니다.
- **탐색 가치가 있는 셀:** 즉시 손익과 미래 정보 가치를 함께 계산합니다.

현재 `lookup()`은 졸업 조건을 만족하지 못하면 `resolve_edge_estimate(None)`으로 돌아가며, 그 결과는 `n_eff=0`입니다. `edge_sizing()`은 이를 다시 기본 위험으로 사이징합니다. **새 정책에서는 측정된 나쁜 증거가 “미측정”으로 지워져서는 안 됩니다.** [calibration.py:2086](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2086), [calibration.py:2199](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2199), [edge_policy.py:53](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/edge_policy.py:53)

**2-c. 동시 포지션·5심볼·공유 자본 배분**

동시 포지션은 개별 Kelly의 합으로 처리하지 않습니다. 같은 시간 구간의 단위 위험 손익 벡터를 \(\mathbf X\), 위험 배분을 \(\mathbf r\)라고 하면

\[
\max_{\mathbf r\in\mathcal A_t}
\inf_{Q\in\mathcal U_t}
\mathbb E_Q[\log(1+\mathbf r^\top\mathbf X)]
\]

를 풉니다.

\(\mathcal A_t\)는 기존 포지션·미체결 주문·예약 자본·거래소 수량 단위·체결 가능 깊이·증거금·청산 경로를 반영합니다. 여러 보유기간을 하나의 종결 R 벡터에 억지로 합치지 않고 **공통 시계의 평가손익 경로**를 사용합니다.

고정 분포의 이차 근사에서는

\[
g(\mathbf r)\approx
\boldsymbol\mu^\top\mathbf r
-\frac12\mathbf r^\top M\mathbf r,
\qquad
M=\mathbb E[\mathbf X\mathbf X^\top]
\]

\[
\mathbf r_K\approx M^{-1}\boldsymbol\mu
\]

입니다. 작은 평균에서는 \(M\approx\Sigma\)이므로 공분산 역행렬 형태가 나옵니다. 실제로는 비음수 배분·기존 포지션·체결 제약이 있어 제약 최적화를 풉니다.

상관의 효과를 보여주는 근사 예로, 다섯 기회의 평균·분산이 같고 동일 상관이 \(\rho\)이면 각 배분은 독립 가정 대비 대략

\[
\frac1{1+4\rho}
\]

가 됩니다. \(\rho=0.8\)이면 약 \(0.2381\)입니다. 다섯 심볼을 거래한다고 다섯 배의 독립 기회가 생기지 않습니다.

실제 배분에는 다음을 적용합니다.

1. 공분산은 동기화된 손익에서 추정하고 PSD를 유지하도록 수축합니다.
2. 평시 상관과 급변 시 공동 꼬리를 따로 평가합니다.
3. 롱·숏 부호와 펀딩·basis 위험을 반영합니다.
4. 동일 셋업·ADD·부분체결을 새로운 독립 표본으로 세지 않습니다.
5. BTC bias·RS는 조건부 수익분포의 입력으로 사용하며 3심볼 사전 배제 규칙을 대체합니다.

현재는 `MarketView`의 선별이 후보 조립 전에 작동하고, 이후 arbiter가 LCB 순서로 heat를 차감합니다. 이 두 단계 모두 변경 대상입니다. [opportunity_gate.py:367](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/opportunity_gate.py:367), [market_view.py:567](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/observe/market_view.py:567), [arbiter.py:77](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/arbiter.py:77), [arbiter.py:156](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/arbiter.py:156)

중요한 구현 조건이 있습니다. **상관을 반영한 배분에서는 한쪽 수량만 줄이는 것이 항상 위험 감소가 아닙니다.** 헤지의 한쪽만 체결되거나 취소되면 공동 위험이 커질 수 있습니다.

따라서 승인에는 다음을 결속합니다.

\[
(\text{portfolio version},
\text{allocation version},
\text{distribution digest},
\text{quantity vector},
\text{partial-fill conditions})
\]

최종 전량 체결 상태뿐 아니라 가능한 부분체결·취소·fallback 상태를 검증합니다. 외부적으로 독립 체결되는 두 주문을 동시에 체결된 것처럼 가정하지 않습니다.

**2-d. 엣지 미측정 셀의 탐색 예산**

탐색 예산을 “작게 걸어도 되므로 0.5%”로 정하지 않습니다.

상태 \(s\), 증거 \(D\), 남은 운용기간 \(h\)에서 학습을 포함한 가치는

\[
V_h(s,D)
=
\max_a
\mathbb E\left[
\log\frac{W'}W+
V_{h-1}(s',D\cup Y_a)
\right]
\]

입니다. \(a\)에는 거래·대기·추가 관측이 모두 들어갑니다.

탐색 행동의 추가 정보 가치는, 같은 미래 의사결정 문제를 기준으로

\[
\operatorname{EVSI}(a)
=
\mathbb E_{Y_a}
\left[
\max_\pi \mathbb E[V^\pi\mid D,Y_a]
\right]
-
\max_\pi\mathbb E[V^\pi\mid D]
\]

로 정의합니다. 실행 여부는 대안 행동 \(a_0\)와 비교해

\[
\mathbb E[\ell(a)-\ell(a_0)]
+\operatorname{EVSI}(a)
-\text{추가 자본점유·계산 비용}>0
\]

인지로 판단합니다. 모든 항을 동일한 미래 로그 자산 가치로 환산합니다.

정보량과 후회를 함께 사용하는 방법의 근거는 information-directed sampling입니다. 다만 정보량 자체가 돈은 아니므로, 본 설계는 최종적으로 미래 운용가치에 연결합니다. [Russo·Van Roy](https://arxiv.org/abs/1403.5556)

섀도우에서는 특히 다음 조건이 중요합니다.

- 공개 가격만으로 평가 가능한 의견의 방향·목표 도달은 거래 없이도 관측할 수 있습니다.
- 같은 결과를 무노출 관측으로 얻는다면, 큰 포지션을 열어도 정보가 증가하지 않습니다.
- 크기에 따라 달라지는 충격·부분체결·관리 동작을 학습할 때만 크기별 실험 가치가 생깁니다.
- 동일 시장경로에 정책을 100개 재생해도 시장 표본 100개가 되지 않습니다.
- 가상 체결 모델이 만든 결과는 그 모델의 특성에 관한 정보이며 실제 체결에 대한 독립 증거가 아닙니다.

따라서

\[
\frac{\partial\,\operatorname{EVSI}(q)}{\partial q}=0
\]

이고 같은 정보를 더 작은 비용으로 얻을 수 있으면, 탐색 수량은 **0 또는 동일 정보를 얻는 최소 유효 수량**으로 갑니다. 거래량을 늘려야만 학습되는 것으로 설계하지 않습니다.

최종 탐색 예산은

\[
B_{\rm explore,t}
=
\sum_{a\in\text{선택된 탐색}}q_a\Delta_a
\]

로 **선택 결과에서 산출**합니다. 미측정 셀 전체에 일괄 지급하지 않습니다. 미래 활용 가능성이 사라졌거나 정보 가치가 비용보다 작아지면 해당 탐색을 종료합니다.

**2-e. 레버리지·증거금·청산 거리**

스톱 거리 비율 \(d=\Delta/e\)이면

\[
N=qe=\frac{rW}{d},
\qquad
M=\frac NL
\]

입니다. \(N\)은 명목가, \(M\)은 배정 증거금입니다.

**레버리지 \(L\)을 높여도 같은 \(N\)의 가격손익은 늘지 않습니다.** 줄어든 증거금을 다른 기회에 사용해 발생하는 가치와, 가까워진 청산 경계의 비용을 비교해야 합니다.

현재 isolated 근사에 유지증거금 공제액 \(A\), 이미 차감된 순비용 \(F\)를 포함하면, 한 bracket 안에서

\[
P_{\rm liq,long}
=
\frac{qe-M+F-A}{q(1-m)}
\]

\[
P_{\rm liq,short}
=
\frac{qe+M-F+A}{q(1+m)}
\]

입니다. \(m\)은 유지증거금률입니다. bracket이 달라지면 해당 구간으로 다시 계산합니다. 가격에 비례하는 청산 수수료·펀딩 변동은 실제 계약대로 추가합니다.

현재 `projected_liquidation_price()`는 `maintenance_amount`를 의도적으로 생략한 보수적 경계입니다. 이를 정확한 청산 시뮬레이터라고 취급하면 안 됩니다. [liquidation.py:24](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:24)

청산 확률은 종가가 경계를 넘는 확률이 아니라

\[
p_i^{\rm liq}(q,M)
=
P\left(
\tau_{\rm liquidation}
<
\tau_{\rm exit\ completed}
\mid\mathcal F_t
\right)
\]

입니다. mark 경로, 스톱 트리거, 지연, 유동성, 부분체결까지 포함합니다.

증거금의 한계 기회비용을 \(c_M\), 청산 한 건의 조건부 로그 자산 손실을 \(\nu\)라고 하는 단순 국소 근사에서는

\[
\min_M
\left\{
c_MM+\nu p^{\rm liq}(M)
\right\}
\]

이고 내부 해는

\[
c_M=-\nu\frac{\partial p^{\rm liq}}{\partial M}
\]

을 만족합니다. 증거금을 더 붙여 줄어드는 청산 손실 가치와, 그 자본을 다른 기회에 사용하지 못하는 비용이 같아지는 점입니다.

**청산 확률 상한 \(\epsilon\)도 이 선택에서 정합니다.**

1. 후보 \(\epsilon\)별로 공동 배분·증거금을 최적화합니다.
2. 각 해의 로그 성장·낙폭·청산 손실·자본 회전을 평가합니다.
3. 2-f의 운영점 선택 규칙을 적용합니다.
4. 선택된 \(\epsilon\)과 기간·계좌/포지션 분모를 정책 버전에 봉인합니다.
5. 별도 평가 자료에서 청산 확률의 상한이 그 기준을 만족하는지 검증합니다.

정확한 숫자를 현재 자료 없이 제시하면 수학으로 유도한 척하는 것입니다. 특히 청산 0건은 확률 0의 증거가 아닙니다. 독립된 동일 조건 시행 \(n\)번에서 청산 0건이면 단측 95% 상한은

\[
p_U=1-0.05^{1/n}
\]

입니다.

| 증명하려는 상한 | 청산 0건일 때 필요한 독립 시행 수 |
|---|---:|
| \(p<0.001\) | 2,995 |
| \(p<0.0001\) | 29,956 |

시뮬레이션을 반복하여 이 숫자를 채워도 실제 시장 모형의 오류까지 검증한 것은 아닙니다.

**2-f. 성장–낙폭 곡선에서 선택할 운영점**

PM-B 제안은 다음입니다.

- 기본 계획기간: **90 KST 달력일**.
- 보조 민감도: 30일 및 더 긴 보유·회복 구간.
- 후보 중 최대 강건 로그 성장의 **95% 이상**을 확보합니다.
- 그 안에서 **최악 5% 경로의 평균 최대낙폭이 가장 작은 정책**을 선택합니다.
- 통계적으로 구분되지 않으면 회전비용과 구현 복잡도가 작은 정책을 선택합니다.

수식으로는

\[
G_{\max}=\max_{\pi\in\Pi}\underline G_{90}(\pi)
\]

\[
\pi^*
=
\arg\min_{\pi\in\Pi}\overline D_{90}(\pi)
\quad\text{s.t.}\quad
\underline G_{90}(\pi)\ge0.95G_{\max}>0
\]

입니다. \(G_{\max}\le0\)이면 수익 목적 배분은 0이며, 탐색은 2-d의 정보 가치로 따로 판단합니다.

**95%는 새 손실 한도가 아닙니다.** 최대 성장의 마지막 5%를 얻기 위해 얼마나 많은 낙폭을 추가로 감수하는지 비교하는 PM의 초기 선택입니다. 수학이 인간의 선호를 하나로 결정해 주지는 않습니다.

이 선택의 산술적 근거는 이차 근사에서 볼 수 있습니다. 참 Kelly 해에 비례해 \(\alpha\)만큼 배분하면

\[
\frac{g(\alpha r_K)}{g(r_K)}
\approx2\alpha-\alpha^2,
\qquad
\frac{\operatorname{Var}(\alpha r_KX)}
{\operatorname{Var}(r_KX)}
=\alpha^2
\]

입니다.

| 참 Kelly 대비 비중 | 최대 성장 대비 | 손익 분산 대비 |
|---:|---:|---:|
| 25% | 43.75% | 6.25% |
| 50% | 75.00% | 25.00% |
| 75% | 93.75% | 56.25% |
| **77.64%** | **95.00%** | **60.28%** |
| 100% | 100.00% | 100.00% |

이 표는 **분산의 관계이며 실제 최대낙폭 보장은 아닙니다.** 또한 운영에서 무조건 `0.7764×Kelly`를 쓰자는 뜻도 아닙니다. 불확실성·비용·비대칭 꼬리가 들어가면 최적 곡선이 달라집니다.

분포가 맞는 이상화된 문제에서는

\[
\mathbb E[Y_t^{-\lambda}\mid\mathcal F_{t-1}]\le1
\]

이 초기 자산 대비 하락확률을 제한하는 분석 도구가 됩니다.

\[
P\left(\inf_tW_t/W_0<a\right)\le a^\lambda
\]

이는 **초기 자산 기준**입니다. 고점 기준 MDD 보장으로 바꾸어 설명하지 않습니다. 실제 정책의 최대낙폭은 전체 경로로 계산합니다. [Busseti·Ryu·Boyd](https://web.stanford.edu/~boyd/papers/pdf/kelly.pdf)

**2-g. 재무 자동 kill의 정의**

**고정 일손실률 자동 kill은 새 정책의 기본값으로 채택하지 않습니다.** 정상적인 양의 엣지에서도 연패는 발생하기 때문입니다.

대신 다음을 구분합니다.

| 상태 | 동작 |
|---|---|
| 한 셀의 수익 가치가 음수 | 해당 셀 배분 축소·제외 |
| 현재 유효한 기회의 가치가 전부 비양수 | 신규 배분 0, 관측·재계산 계속 |
| 분포·집행모델이 통계적으로 반증됨 | 해당 모델에 의존한 위험 증가 중단, 재추정 |
| 계속 보유·운용보다 축소·청산·재추정의 가치가 큼 | 비용을 포함한 최적 축소·청산 |
| 대표님 수동 kill | 수동 중단 계약 수행 |

재무적 전환의 기준은

\[
\Delta_t=
V_H^{\rm continue}(s_t,D_t)
-
V_H^{\rm flatten/pause/relearn}(s_t,D_t)
\]

입니다. 비교에는 청산 수수료, 놓치는 기회, 학습으로 얻는 가치가 포함됩니다.

\[
\operatorname{UCB}(\Delta_t)<0
\]

이면 계속 운용하는 쪽의 우위가 반증된 것이므로, 해당 범위의 운용 중단·축소를 선택합니다. LCB가 0 이하라는 이유만으로 모든 기존 포지션을 강제 청산하지 않습니다.

모델 실패 검출에는 누적 검정을 사용합니다. 예측한 꼬리 초과확률이 \(p_0\), 실제 초과 여부가 \(I_t\), 악화 대안이 \(p_1>p_0\)이면

\[
E_T=
\prod_{t=1}^{T}
\left(\frac{p_1}{p_0}\right)^{I_t}
\left(\frac{1-p_1}{1-p_0}\right)^{1-I_t}
\]

을 사용합니다. 귀무가설

\[
P(I_t=1\mid\mathcal F_{t-1})\le p_0
\]

하에서는 비음수 초마팅게일이므로

\[
E_T\ge1/\alpha
\]

를 모델 반증 신호로 삼을 수 있습니다. 기준 \(p_0,p_1\)은 관측 전에 정하며, 단순한 무조건부 빈도에 이 보장을 붙이지 않습니다.

PM-B의 초기 모델 경보 오류예산은 전체 1%로 제안합니다. 여러 검출기·재추정 회차에 분배하고 누적 사용량을 기록합니다. 이는 손실률 한도와 다릅니다. 반복 확인에 대한 보장은 confidence sequence·e-process의 조건을 따라야 합니다. [Howard 외](https://arxiv.org/abs/1810.08240)

중단 이후 재개는 **손실을 회복해야 한다**는 조건으로 만들지 않습니다. 해당 증거 오류를 교정한 정책 버전, 새 가용 자료, 재평가된 운용가치로 결정합니다. 수동 kill은 자동으로 해제하지 않으며, 기존 승인도 새 epoch에서 재사용하지 않습니다.

현재 일손실 조건은 ENTRY·ADD·kill producer 세 곳에 있으므로 함께 바꿔야 합니다. [engine.py:193](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:193), [management.py:241](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:241), [kill.py:510](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/kill.py:510)

**3. 현 코드 위에 얹는 방법과 슬라이스 계약**

가장 먼저 해결할 결합은 **위험 비율이 스톱을 결정하는 구조**입니다.

현재는

\[
\text{policy stop fraction}
=
\frac{\text{policy risk fraction}}
{\text{target notional fraction}}
\]

을 계산합니다. 여기에 Kelly 위험 비율만 넣으면 Kelly가 커질수록 스톱과 수익분포까지 바뀝니다. 고정된 분포를 가정해 계산한 Kelly의 전제가 무너집니다. [engine.py:205](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:205)

따라서 **구조·노이즈·관리 정책별 스톱 후보를 먼저 정의하고, 각 후보에 조건부인 수익분포와 수량을 공동 평가**해야 합니다.

| 파일·현재 함수 | 확인된 현재 동작 | 갱신할 계약 |
|---|---|---|
| [P/risk/models.py:39](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:39) `RiskLimits` | 고정 trade·heat·margin·leverage·style 값 보유 | 옛 수치는 정책 비교용으로 보존합니다. 활성 입력은 성장 목적·분포 불확실성·운영점·증거 버전으로 교체합니다. `None`·유한성·허용 범위 검증도 함께 개정합니다. |
| [P/risk/models.py:462](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:462) `RiskReservation`, [:724](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:724) `RiskApproval` | 스칼라 cap과 승인 수량·가격·버전 결속 | 공동 배분 버전·모형 digest·증거 cutoff·부분체결 조건을 결속합니다. 승인 수량을 변경하려면 재승인합니다. |
| [P/risk/edge_policy.py:21](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/edge_policy.py:21) `edge_sizing` | 미졸업은 base R, 졸업은 band 배수 | 전체 분포·정보 가치·공동 배분 결과를 소비합니다. 미측정과 측정된 음의 엣지를 구분합니다. |
| [P/risk/edge_policy.py:69](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/edge_policy.py:69) `provisional_risk_cash`, `build_risk_budgeted_candidate` | 후보별 임시 heat claim | 후보는 크기별 효용·비용·정보가치 곡선을 제공하고, 공동 최적화 결과로 claim을 확정합니다. |
| [P/risk/sizing.py:124](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:124) `resolve_leg_sizing` | 고정 한도의 min-combine 후 레버리지·양자화 | 공동 배분 수량을 거래소·집행 계약으로 실현합니다. 양자화·부분체결 후 포트폴리오 적합성을 다시 확인합니다. |
| [P/risk/sizing.py:298](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:298), [:453](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:453) | per-leg margin 기준으로 최저 필요 레버리지 선택 | 증거금 기회비용과 청산 경로를 함께 최적화한 \(q,M,L\)을 사용합니다. |
| [P/risk/engine.py:66](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:66) `evaluate_entry_intent` | RR·fee·drift·스톱·사이징이 분리 | 최종 체결 좌표의 공통 경제기하와 분포를 한 번 결속합니다. 고정 RR·비용비율을 수익성의 대리 게이트로 사용하지 않습니다. |
| [P/risk/heat.py:62](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/heat.py:62) `project_heat` | open+reservation의 stop-risk·margin 합산 | 합산 계측은 유지합니다. 승인 가능량은 공동 경로 위험으로 결정하며 기존 6/4%를 숨은 cap으로 남기지 않습니다. |
| [P/risk/portfolio_reducer.py:221](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:221) `current_reduction`, [:276](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:276) `_reduce_account` | 일관된 계좌·kill facts·고점·KST 손익 생산 | 공동 배분용 계좌 상태·배정 증거금·자본 흐름·고점·파산 terminal 상태를 제공합니다. 연구 평가가 운영 checkpoint를 미래 정보처럼 사용하지 않도록 분리합니다. |
| [P/risk/liquidation.py:12](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:12) `projected_liquidation_price`, [:58](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:58) `isolated_stop_leverage_cap` | 단일 bracket과 고정 buffer | bracket·공제액·비용·실제 배정 margin의 공통 청산 계산으로 통일하고, 경로 확률·증거금 최적화가 이를 사용합니다. |
| [P/learn/calibration.py:1521](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1521) `_statistics` | 평균·정규근사 LCB·고정 k 수축 | 정책·비용 버전별 분포, 표준오차, payoff·손실 꼬리·크기별 비용·불확실성 산출물을 제공합니다. |
| [P/learn/calibration.py:197](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:197) `derive_shrinkage_k` | raw count로 분산 성분 계산 | 셀 평균의 추정분산·의존구조를 입력받습니다. 단순 raw count 기반 k를 자동 소비하지 않습니다. |
| [P/learn/calibration.py:2056](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2056) `lookup`, [:2166](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2166) `resolve_edge_estimate` | 미졸업이면 영표본 반환 | 관측 정보는 항상 보존하고 배분 자격·불확실성 상태를 따로 반환합니다. 자동 졸업은 성과 인증과 구분합니다. |

추가로 세 가지를 함께 닫아야 합니다.

첫째, 현재 `PositionRisk.initial_margin`은 `quantity×mark/leverage`이며 reducer가 이를 가용자본에서 차감합니다. 새로운 isolated 최적화에는 **실제 배정·증감된 증거금**이 필요합니다. 현재의 마크 기준 계산을 그대로 실증거금으로 사용하지 않습니다. [models.py:380](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:380), [portfolio_reducer.py:402](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:402)

둘째, 계좌가 0 이하이면 현재 reducer는 예외를 발생시킵니다. 활성 사이징 입력의 양수 조건은 유지하되, **파산 결과는 별도 terminal 결과로 원장·리포트에 반드시 남겨야 합니다.** [portfolio_reducer.py:337](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:337)

셋째, `risk/`만 바꾸면 충분하지 않습니다. `EffectStore.prepare()`는 기존 reservation에 저장된 cap의 최솟값을 다시 적용합니다. 새 배분을 만들고도 이 계약을 방치하면 과거 cap이 계속 묶거나, 공동 배분 위험을 제대로 검사하지 못합니다. 원자적 예약 검사를 새 배분 계약과 함께 개정해야 합니다. [effect_store.py:4138](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:4138)

공통 연결은 다음과 같습니다.

\[
\text{가용시각을 가진 관측·종결결과}
\rightarrow
\text{정책별 분포 추정}
\rightarrow
\text{후보별 경제기하}
\rightarrow
\text{공동 배분}
\rightarrow
\text{06 재평가·예약}
\rightarrow
\text{07 체결}
\rightarrow
\text{09 실제 결과·모형 검증}
\]

펀딩은 한 번만 반영합니다. 현재 calibration의 `net_r`에는 실현 펀딩이 이미 포함되므로, 새 forward funding을 추가할 때 기존 분포에서 해당 성분을 분리해야 합니다. [calibration.py:2128](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2128)

슬라이스에는 다음 문장을 반영할 것을 제안합니다.

| 슬라이스 | 계약 갱신 문장 |
|---|---|
| **S03** | “진입가·구조 무효화·스톱 후보·목표·수량·전체 비용·R 분모·분포 조건을 공통 경제기하로 결속한다. RR 1.2·비용 0.33·drift 1.8·목표 명목가에서 역산한 스톱을 구속 조건으로 사용하지 않는다. ENTRY·ADD·maker·fallback은 최종 좌표의 로그 효용과 배분 적합성을 다시 평가한다.” |
| **S07** | “현 5심볼의 유효 후보와 기존 포지션·reservation을 공동 평가한다. BTC/RS 사전 3심볼 배제와 고정 2R/2R/3R 예산을 상관·공동 꼬리·비용·자본점유를 반영한 배분으로 교체한다. 부분체결·취소·체결 순서와 후보 열거 순서의 영향을 검증한다.” |
| **S15** | “불확실성·추정분포·공통 배분 계약 구현을 앞당긴다. 미측정·불확실·음의 엣지·탐색 가치를 같은 계산 경로에서 처리한다. S14는 추정기·선택 규칙의 성과 증거를 제공하며, S15에서 변경한 정책은 이전 holdout을 최종 평가에 재사용하지 않는다.” |
| **S17** | “수동 kill과 단일 authority epoch를 유지한다. 고정 일손실 임계를 운용가치·분포 반증·청산 노출에 따른 정책으로 교체하고 ENTRY·ADD·kill producer·flatten·release·복구를 함께 갱신한다. 재개는 자산 회복이 아니라 교정된 증거와 새 정책 버전으로 판정한다.” |

이는 기존 S03·S07·S15·S17의 범위에 반영하며 별도 주문 경로·아키텍처 토글을 만들지 않습니다. [계획서:243](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:243), [계획서:262](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:262), [계획서:270](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:270)

**4. 측정 사다리와 표본·검정**

**측정 단위부터 고정합니다.**

외부 입출금이 없는 경우 KST 일 수익률과 로그 수익률은

\[
R_d=\frac{W_{d+1,00:00}}{W_{d,00:00}}-1,
\qquad
\ell_d=\log(1+R_d)
\]

입니다. 입출금이 있으면 해당 시점에서 평가 구간을 나눠 시간가중수익률을 계산합니다. 모든 달력일·무거래일·손실일·파산을 포함합니다. 자정 평가값이 미확인이면 0으로 채우지 않습니다.

\[
\widehat g_{\rm daily}
=
\exp\left(\frac1n\sum_d\ell_d\right)-1
\]

을 일 기하평균으로 사용합니다. 계좌 자본 규모 \(W\)도 성과 조건에 포함합니다. 작은 시드에서의 수익률을 크기가 커진 계좌의 수익률로 외삽하지 않습니다.

| 단계 | 갱신된 통과 기준 | 표본·검정 |
|---|---|---|
| **M0 측정 신뢰** | 평가자산·종결·비용·펀딩·파산·PIT·정책 계보 일치 | 통계 표본 수가 아니라 수작업 정답이 있는 생애·회계·시간 경계 검증을 통과해야 합니다. |
| **M1 양의 성장** | 미사용 평가에서 비용 후 셀 엣지와 전체 계좌 로그 성장의 하한이 양수 | 고유 종결 기회와 공동 시장 블록으로 검정합니다. 고정 \(n=100\)을 보편적 통과선으로 사용하지 않습니다. |
| **M2 월 +50%** | 실제 KST 월 성과를 제시하고, 반복 월 로그수익의 평균 하한이 \(\log1.5\) 이상 | 겹치지 않는 달력월을 사용합니다. 한 달 달성은 “해당 월 실현”이며 지속수익 통과와 구분합니다. |
| **M3 일 +10%** | 전체 KST 일 기하평균 하한이 10% 이상 | +3%·+5%는 중간 이정표로 표시합니다. 목표 달성일 비율·하위 분위·MDD·회복기간·용량을 함께 제시합니다. |
| **M4 일 +20%의 높은 반복성** | 기하평균 하한 20% 이상과 함께 \(P(R_d\ge20\%)\)의 하한 95% 이상 | 95%는 PM-B가 제안하는 반복성의 운영 정의입니다. 문자 그대로 “매일”을 증명한 것으로 표현하지 않습니다. |

기존 사다리가 요구한 전체 달력일 분모와 미사용 holdout은 보존합니다. [계획서:76](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:76), [계획서:161](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:161)

복리 산술은 다음과 같습니다.

| 일 기하수익률 | 30일 자산 배수 |
|---:|---:|
| 3% | 2.4273배 |
| 5% | 4.3219배 |
| **10%** | **17.4494배** |
| 20% | 237.3763배 |

월 50%의 30일 환산은 일 약 1.3607%입니다. 이 표는 고정 수익률의 산술이며 예측이 아닙니다. 일 10%도 장기 유지에는 매우 큰 엣지와 용량이 필요합니다.

**평균 성장 검정**

검정 대상 시계열을 \(Y_b\), 독립에 가깝게 구성한 시장 블록 수를 \(B\), 목표 평균을 \(\theta_0\)라고 하면

\[
T=
\frac{\bar Y-\theta_0}{s_Y/\sqrt B}
\]

\[
LCB=
\bar Y-t_{B-1,1-\alpha}\frac{s_Y}{\sqrt B}
\]

로 정의합니다.

독립·정규 블록이면 t 검정이 정확하며, 그렇지 않으면 의존성을 보존한 studentized block bootstrap 등을 사용합니다. **무제한 꼬리·임의 의존성 아래에서 동일한 유한 표본 보장을 주장하지 않습니다.** 꼬리·의존성 가정이 뒷받침되지 않으면 판정은 `INCONCLUSIVE`입니다.

고정 평가 1회에서 M1~M4의 오류예산을 각각

\[
\alpha_j=0.05/4=0.0125
\]

로 둡니다. 반복 확인이 필요하면 예를 들어

\[
\alpha_{j,k}=\frac{0.0125}{k(k+1)}
\]

로 회차별 예산을 배분합니다. 합은 단계당 0.0125입니다. 매일 같은 95% 검정을 새 검정처럼 반복하지 않습니다.

M1에서 여러 셀을 개별 승격한다면 그 안에서도 사전 가중치·Holm 등의 다중검정 조정을 적용합니다. 후보 탐색용 FDR이나 DSR 점수를 전체 자산 수익률의 직접 증명으로 대신하지 않습니다.

**필요 표본 수**

검정력 \(1-\beta\), 실제 평균과 목표의 차이 \(\Delta\), 표준편차 \(\sigma\)에 대한 계획식은

\[
n_{\rm eff}
\approx
\left[
\frac{(z_{1-\alpha}+z_{1-\beta})\sigma}{\Delta}
\right]^2
\]

입니다. 정확한 통과 표본 수가 아니라 **실험 규모를 잡는 근사식**입니다. 경계값과 실제 평균이 같으면 표본이 많아져도 높은 확률로 통과할 수 없습니다.

아래는 \(\alpha=0.0125\), 검정력 80%의 **가정 예시**이며 이번에 계산했습니다.

| 대상 | 계획 가정 | 필요한 유효 표본 |
|---|---|---:|
| M1 셀 엣지 \(>0\) | 실제 평균 \(+0.2R\), 표준편차 \(1.2R\) | **343개 고유 기회** |
| M2 월 +50% | 실제 월 기하평균 +80%, 월 로그수익 표준편차 0.30 | **26개월** |
| 중간 일 +3% | 실제 +4%, 일 로그수익 표준편차 0.08 | **652일** |
| 중간 일 +5% | 실제 +6%, 일 로그수익 표준편차 0.08 | **678일** |
| M3 일 +10% | 실제 +12%, 일 로그수익 표준편차 0.10 | **293일** |
| M4 평균 부분: 일 +20% | 실제 +23%, 일 로그수익 표준편차 0.15 | **351일** |

일 +3·5%를 별도의 공식 달성 주장으로 검정하면 추가 오류예산 배분이 필요합니다. 표본 수는 실제 분산·효과 크기·의존성으로 갱신합니다. 293회의 거래를 293일로 바꾸어 세지 않습니다.

**목표 달성일 비율·하위 5% 분위**

\(I_d=\mathbf1(R_d\ge h)\), 성공일 \(k\), 전체 일수 \(n\)에 대해 독립·동일분포 Bernoulli 조건의 정확한 단측 하한은

\[
p_L=
\operatorname{Beta}^{-1}
(\alpha;k,n-k+1)
\]

입니다. 전부 성공한 경우에는

\[
p_L=\alpha^{1/n}
\]

입니다.

| 목표 달성확률 하한 | 단측 95%, 전부 성공 | 단계 오류예산 1.25%, 전부 성공 |
|---|---:|---:|
| 95% | 59일 | **86일** |
| 99% | 299일 | **437일** |

이는 독립·동일분포 조건입니다. 일수익에 의존성이 있으면 실제 \(n\)을 임의의 `n_eff`로 바꿔 넣고 “정확한 이항검정”이라고 부르지 않습니다.

M4의 \(P(R_d\ge20\%)\ge95\%\)는 하위 5% 분위가 목표 부근 이상인지 평가하는 직접 조건이기도 합니다. MDD와 회복기간은 별도로 전체 경로에서 계산합니다. 미회복 구간은 회복기간 평균에서 제외하지 않고 우측 검열로 보고합니다.

**실험 비교 계약**

같은 시장경로·공유자본·실행모델에서 다음을 비교합니다.

- 기존 고정 위험 정책.
- 추정치를 그대로 넣은 Kelly.
- 불확실성을 반영한 셀별 해.
- 상관·동시 체결을 반영한 공동 해.
- 정보 가치까지 반영한 정책.

비교 통계량은

\[
\Delta\ell_d
=
\log\frac{W_{d+1}^{A}}{W_d^{A}}
-
\log\frac{W_{d+1}^{B}}{W_d^{B}}
\]

의 paired block 하한과, 낙폭·회복·비용·자본점유·청산 노출입니다. 승자 선택에 쓴 구간은 최종 holdout에서 제외합니다. 비용 모델이 재현하지 못하는 차이는 해당 리플레이로 판정하지 않습니다.

**5. 실패 경로 세 가지와 반증 조건**

| 실패 경로 | 어떻게 실패하는가 | 반증 조건과 처분 |
|---|---|---|
| **① 추정 오류를 Kelly가 확대** | 다수 셀·정책 중 운 좋은 승자를 선택하고, 중첩 거래를 독립 표본으로 세며, 잘못 추정한 양의 평균에 큰 비중을 줍니다. | 미사용 paired 평가에서 공동 정책의 \(\Delta\ell\) 상한이 0 이하이면 성장 개선 가설을 기각합니다. 구간이 0을 포함하면 미확정입니다. 예측구간의 실제 coverage가 누적 검정에서 반증되면 모형을 재추정하고 배분을 줄입니다. 현재 고정 z·k 및 raw-count k 경계가 관련됩니다. [calibration.py:231](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:231), [calibration.py:1561](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:1561) |
| **② 체결·청산·자본을 낙관적으로 모사** | 큰 수량도 작은 수량과 같은 가격으로 체결되고, 손절은 항상 −1R이며, 헤지 두 다리가 동시에 체결되는 것으로 계산합니다. | 수수료·깊이·지연·부분체결·청산 bracket·배정 margin을 반영한 적격 스트레스에서 성장 하한이 비양수가 되면 해당 크기의 수익 가설은 지지되지 않습니다. 실제 가용 데이터의 tail 초과가 예측 상한을 반증하면 모델을 중단·수정합니다. [sizing.py:341](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:341), [liquidation.py:83](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:83) |
| **③ 학습·중단·재개가 나쁜 피드백을 형성** | 음의 엣지 셀이 미졸업으로 돌아가 기본 위험을 다시 받고, 거래량 증가를 정보 증가로 오인하거나, 낙폭 kill이 재개를 영구 차단합니다. | 음의 관측 추가 후 근거 없이 기본 위험이 복원되면 계약 실패입니다. 무노출 관측과 같은 정보를 얻는데 비용만 증가하면 탐색 가설을 기각합니다. 재개에 계좌 회복이 필요한 구조, 재시작으로 검정·epoch가 초기화되는 구조도 실패입니다. [calibration.py:2086](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/calibration.py:2086), [edge_policy.py:53](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/edge_policy.py:53), [kill.py:512](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/kill.py:512) |

구현 검증에는 최소한 다음 반례가 필요합니다.

- 두 점 분포의 분석 Kelly 해와 수치 해 일치.
- 같은 평균에서 불확실성·불리한 꼬리가 커질 때 수익 목적 배분이 증가하지 않는 대응 사례.
- 미측정·음의 엣지·정보 가치 양수의 구분.
- ENTRY·ADD·maker·fallback의 같은 경제 좌표와 비용 1회 반영.
- 5심볼 공동 충격·부분체결·동시 reservation·취소 뒤 자본 중복 사용 0.
- 청산 bracket 변경·실배정 margin·파산 terminal 결과 보존.
- KST 자정·미국 DST·가용시각·정책 변경 이후 과거 결정 불변.
- kill→해제 후 옛 승인 재사용 0, 중단 중 보호·축소 경로 유지.

구현자가 실행할 기존 테스트 범위는 다음과 같습니다. **이번 읽기 전용 검수에서는 실행하지 않았습니다.**

```powershell
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider `
  tests/auto_trade/risk `
  tests/auto_trade/learn/test_calibration_store.py `
  tests/auto_trade/learn/test_calibration_edge.py `
  tests/auto_trade/learn/test_effective_n.py `
  tests/auto_trade/app/test_opportunity_gate.py `
  tests/auto_trade/app/test_manage_add_execution.py `
  tests/auto_trade/infra/test_authority_kill.py
```

이번에 실제 수행한 검증은 요청된 Python 파일 **8개의 AST 구문 분석**, Kelly 분석해와 수치 탐색의 일치, 복리·검정력 표본 수·이항 하한·청산 0건 상한의 산술 계산입니다. 코드·원장·다이얼·런타임 변경은 0입니다. 실제 성과 실험은 수행하지 않았으므로 **최적 위험 비율·청산확률·M 단계 통과·일 10% 달성은 미확인**입니다.

END_OF_PMB_R4

---

## 2026-09-08 — S03 사전 지도: 경제기하 코드 경로 (opus researcher, 읽기 전용 · `P/`=`00_auto_trade/src/auto_trade/`, `T/`=`tests/auto_trade/`)

R 분모 3종: **R_thesis** = |밴드 reference − 무효화 경계| · **R_armed** = |entry_reference − protective_stop| = stop_fraction × entry_reference · **R_pos** = |worst_fill − position.current_stop|.

| # | 사이트 | 함수/입력 | R 분모 | 소비자 |
|---|---|---|---|---|
| 1 | `P/scenario/feasibility_builder.py:165,182` | `build_execution_feasibility(risk_per_unit=…)` → spread_r·expected_impact_r·impact_tail_r | 호출자 공급 | `ExecutionFeasibility.conservative_cost_tail_r`(`P/scenario/feasibility.py:95-101`) |
| 2 | `P/app/entry_execution.py:914 → :1025-1036` | 진입 레인 feasibility | **R_thesis** | 06 `evaluate_entry_intent`(`P/app/entry_service.py:223-268` 경유) |
| 3 | `P/app/opportunity_gate.py:743 → :761-772` | 04 후보 feasibility | **R_thesis** | arbiter `edge.net_lcb_after_execution_cost`(`P/scenario/edge.py:163-169`) |
| 4 | `P/app/manage_execution.py:6509 → :6519-6526` | ADD 레인 feasibility | **R_pos** | `P/risk/management.py:289,332` |
| 5 | `P/risk/engine.py:214-216` | `edge_sizing().risk_fraction` = min(max_trade_risk, style_base_r×tier_mult)(`P/risk/edge_policy.py:50-66`) | — | 스톱 정책(#6) |
| 6 | `P/risk/engine.py:221,231-241` | `policy_stop_fraction = risk_fraction/target_notional_fraction`; `stop_fraction = max(policy, invalidation_fraction)`; `protective_stop` | **R_armed 정의** | RR 게이트·geometry·`RiskApproval.stop_price:505` |
| 7 | `P/risk/engine.py:265-278` | `execution_tail_price = conservative_cost_tail_r × R_armed`; `adverse_entry = max(band.high, ref+tail)` | R_thesis 로 생산된 tail 을 **R_armed 로 소비** | fee floor `:283-289`, RR `:309-320` |
| 8 | `P/risk/engine.py:279-289` | `StructuralTargetPolicy` target fee floor | adverse_entry 비율 | deny `target_reward_under_fee_floor` |
| 9 | `P/risk/engine.py:309-320` | RR = (target_near − adverse_entry)/(adverse_entry − protective_stop) vs `min_reward_to_risk` | adverse 앵커 R_armed | deny `reward_to_risk_below_floor` |
| 10 | `P/risk/engine.py:344-379` | `sizing_entry = max(band_sizing_edge, sizing_reference)` — **#9 뒤 57줄** | 새 앵커 | `risk_geometry:380-384`, `approved_entry_price:504` |
| 11 | `P/risk/engine.py:389-400` | passive `fill_risk_drift` vs `max_fill_risk_drift` | sizing 앵커 | deny `passive_limit_risk_drift_exceeded` |
| 12 | `P/risk/engine.py:416-419` | `entry_cost_r = round_trip_fee/stop_fraction`(reference 앵커 의도 `:409-415`) | R_armed/reference | deny `entry_cost_over_fee_floor` |
| 13 | `P/risk/units.py:47-73` | `risk_geometry`·`quantity_from_risk`: qty = risk_cash/stop_distance | sizing 앵커 | `resolve_leg_sizing` |
| 14 | `P/risk/management.py:287-325` | ADD adverse_entry = worst_fill ± tail×R_pos, fee floor·RR vs `current_stop` | R_pos(자기일관) | deny 동일 |
| 15 | `P/risk/management.py:330-353,367-372` | 사다리 rung 재가격·`risk_geometry(worst_fill,current_stop)` | R_pos | `add_rung_reward_under_fee_floor` |
| 16 | `P/entry/execution_policy.py:169-214` | `entry_region_verdict` reclaim far edge = stop ± max_fill_risk_drift×risk_per_unit | R_thesis(호출자 `entry_execution.py:914,978`·`opportunity_gate.py:655,669`) | BAND_DRIFTED hold·심볼 점유 |
| 17 | `P/entry/execution_policy.py:91-156` | `resolve_entry_execution` post-only join 을 entry_band 안으로 클램프 | — | 06 `execution_plan`·TTL `:453-458` |
| 18 | `P/scenario/geometry.py:99-103` | 물질화 범용 게이트: worst 밴드 edge 대비 **fee floor 만** | 밴드 edge 비율 | `BlueprintCannotMaterialize("target_inside_cost_floor", defer)` |
| 19 | `P/app/bootstrap.py:381-403 → :997-1005` | `stop_fraction_by_style = style_base_r/target_notional_fraction` → `StructuralTargetPolicy` + `min_reward_to_risk` | 04 의 R_armed 대리(티어 없음) | 무기 blueprint `nearest_target_clearing_cost`(`structural_target.py:254-291`) |
| 20 | `P/app/entry_execution.py:1256-1257,1300-1330` | 체결 시 재검사: target fee floor + `fill_risk_drift`(durable 승인, `effect_store.py:9110`) | durable 승인 기하 | 체결 포기 |

**확정 불일치 (a)** — `sizing_reference` 가 앵커를 옮긴 뒤 RR 재평가 없음. 재현: 밴드 [99,101]·ref 100·무효화 97 → protective_stop 97, tail 0.09 → adverse 101, target 106 → RR 1.25 승인 → `sizing_reference` 103 → approved_entry 103, 진짜 RR (106−103)/(103−97) = **0.50**. fee 게이트 `:417` 도 reference stop_fraction 0.03 을 읽음(geometry 0.0583 아님). `T/risk/test_engine.py:1572` 가 이 비대칭을 의도로 잠금.
**확정 불일치 (b)** — feasibility 생산자(`entry_execution.py:914`) 는 R_thesis 로 정규화, 소비자(`engine.py:265-266`) 는 R_armed 로 역정규화. `stop_fraction = max(policy, invalidation)` 이라 R_armed ≥ R_thesis → tail 이 항상 **부풀려짐**. 수치: ref 100·무효화 99.8(R_thesis 0.20), day base_r 0.01/target_notional 1.0 → R_armed 1.00(5×). tail_r 0.30 → 진짜 비용 0.060, 엔진 0.300 → adverse 100.30(정직 100.06) → target 101.5·stop 99.0 에서 정직 RR 1.358(통과) vs 계산 0.923(**거부**). 같은 부풀린 tail 이 `engine.py:126-133`(졸업 셀)·04 arbiter(`opportunity_gate.py:761-783`, 미보정) 에도 흐름 → 04 는 R_thesis 단위로 랭킹, 06 은 R_armed 단위로 판정. ADD 레인(#4/#14) 은 자기일관.

**latent_coupling(S2)**: `structural_target.py:186` 은 티어 없는 `style_base_r/target_notional` 을 04 스톱 대리로 쓰나 06 실제 risk fraction 은 tier_mult 0.6~1.4(`edge_policy.py:62`) → 04 floor ±40% 오차 · `geometry.py:102` 범용 게이트(fee only) vs 무기 blueprint 스타일 floor → 한 축에 floor 2개 · `engine.py:409-415` fee 게이트는 reference 앵커, 사이징은 adverse 앵커 — 통합 시 두 앵커를 이름으로 분리 유지 필요 · `execution_policy.py:995-1000` DOC-LOCK: passive resolver 밴드 클램프가 mid-in-band 가정(reclaim 인텐트에선 거짓, 현재 전 무기 AGGRESSIVE_REQUIRED 라 미도달) — S12 maker 전환 전 S03 이 닫아야 · `max_fill_risk_drift` 가 위험 상한(`engine.py:398`,`entry_execution.py:1323`)과 reclaim 진입영역 스팬(`execution_policy.py:201`) 두 역할 — 기준값 강등 시 진입영역이 조용히 바뀜.

**다이얼 인벤토리**: `risk.min_reward_to_risk`(config `:243`, (0,10], 기본 1.2 `models.py:115` "prior") · `risk.target_notional_fraction`(`:207`, (0,5], 1.0) · `risk.style_base_r_*`(`:220-222`, (0,0.5], .005/.01/.01) · `risk.max_fill_risk_drift`(`:237`, (1,2], 1.8 UNMEASURED) · `execution.taker_fee_rate`(`:269`, 0.0005) · `execution.latency_adverse_move_bps`(`:271`, 1.0) · `risk.min_size_fraction_of_intent`(`:230`, .25) · `risk.min_add_fraction_of_open`(`:226`, .25) · **`max_entry_cost_r` 0.33 = 미등록 하드코딩**(`models.py:95`; 소비 `engine.py:281,416-419`·`management.py:298,341`·`structural_target.py:103,174`·`bootstrap.py:999,1031`·`ladder.py:117`) → 기준값 강등엔 소스 수정 필요.

**테스트 분류** — 계약(유지): `T/risk/test_engine.py:411`(targetless 비게이트)·`:1659`(sizing_reference 불가 fail-closed)·`:1542`(사이징이 스톱 안 옮김)·`:1523` · `test_entry_execution.py:920/950/973`(승인 스톱 관통 체결 포기) · `test_manage_add_execution.py:691,753` · `test_bootstrap_runtime.py:143,208`(fee SSOT) · `test_structural_target.py:96,104,247,254,268,283,297,307,317,321,328` · `test_management_intent.py:415-416` · `test_execution_policy.py:61,68,83,103` · `test_opportunity_gate.py:360,378` · `test_passive_entry_lifecycle.py:110,278,308,423` · `test_entry_execution.py:586,742,762`. 기준값(재표현): `test_engine.py:324,340,354,374,401`(RR floor, `:337,370,407` 단일 reason 등식)·`:190,456,1675`(cost floor)·`:215,243`·`:432`·`:1483,1504,1554,1572,1603,1622,1641`(E-1/E-4 사이징 앵커)·`:1220`(drift 1.8)·`:1156,1188` · `test_structural_target.py:61,134,143,157,199,220,231` · `test_management_intent.py:459`(`_FEE_FLOOR_ONLY`)·`:490~` · `test_entry_execution.py:1986,2003,2022`(reclaim drift) · `test_opportunity_gate.py:460` · `test_entry_event_axis.py:120`.

**제안 계약** `EconomicGeometry`(frozen): side · entry_ref · adverse_entry · sizing_entry · invalidation_price · armed_stop · targets · r_thesis_quote · r_armed_quote · quantity · notional_quote · risk_cash_quote · fee/funding/slippage_quote · cost_r(분모 = r_armed 단일) · gross_rr/net_rr(양 다리 adverse 앵커) · policy_version · verdict{feasible,wait,invalid} · reasons. **복제 금지**: `RiskGeometry`(`P/risk/units.py:16-58`) 를 감싸거나 대체 · `ExecutionFeasibility` 에 `r_denominator_quote` 명시 필드 추가(불일치 b 의 뿌리) · `StructuralTargetPolicy` 를 티어 반영 stop fraction 으로 확장 · `RiskApproval` 이 `EconomicGeometry` digest 를 싣고 체결 시 게이트·ADD 레인이 재유도 대신 그 레코드를 읽음.

미확인: (a)(b) 의 라이브 빈도·손익 영향 · `test_anchor_contract.py` 전량 · `resolve_leg_sizing` 내부 · blueprint 가 `validate_scenario_geometry` 우회하는지.

---

## 2026-09-08 — S03 3렌즈 검수 원문 (safety-auditor opus · quant-reviewer opus · Codex gpt-6-astra dissent) — 교정 배치 입력

### Codex PM-B (모델-독립, dissent)

대표님, **현재 S03 diff에는 `dissent`입니다.** 스톱과 위험 비율의 결합은 제거됐지만, 비용의 필요조건·승인 R 분모·baseline 비교에 확인된 오류가 있습니다. 기준은 `feature/v2-rebuild`, HEAD `79e68e88`의 미커밋 S03 변경이며 S16-a는 제외했습니다. 아래 `P/`는 `00_auto_trade/src/auto_trade/`입니다.

**1. R4 계약 정합 — 스톱 선행은 충족, 조건부 분포·수량 공동 평가는 미충족입니다.**

`planning_stop_distance()`는 정확히 `abs(entry_reference−invalidation_price)`입니다. 노이즈 완충을 직접 계산하지 않고, 생산자가 완충을 반영한 `InvalidationSpec.boundary`를 전달한다고 전제합니다. A5는 구조 극값과 완충 경계를 구분하며, 그 차이를 `noise_buffer`로 기록합니다. 따라서 소비자가 완충을 다시 더하면 중복입니다. 다만 `InvalidationSpec`는 완충과 경계의 관계를 검증하지 않으며, 완충 0도 허용합니다. “모든 후보가 구조 무효화∧노이즈 완충을 충족한다”까지 증명된 것은 아닙니다. [economic_geometry.py:290](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:290), [A5/blueprint.py:104](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/weapons/A5_htf_day_pullback/blueprint.py:104), [scenario/models.py:117](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/models.py:117)

실제 스톱은 `invalidation_price`, ADD는 `current_stop`입니다. 위험 비율은 더 이상 스톱을 움직이지 않습니다. 수량은 `risk_cash/stop_distance`로 유도하지만, 위험 비율 자체는 아직 미졸업 셀의 `style_base_r`, 졸업 셀의 `base_r×tier_mult`입니다. 조건부 분포와 로그 효용을 최적화하는 공동 해는 아닙니다. [economic_geometry.py:389](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:389), [units.py:61](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/units.py:61), [edge_policy.py:50](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/edge_policy.py:50)

네 다이얼 강등 후에도 수량을 묶는 것은 다음과 같습니다.

| 제약 | 실제 경로 |
|---|---|
| 위험·명목·용량 | trade/group risk, portfolio/cluster heat, 심볼 명목, execution/edge capacity, venue 잔여 명목의 최솟값. [sizing.py:346](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:346) |
| 증거금·레버리지·청산 | 잔여 증거금과 leg footprint를 계산하고, 거래소/정책 leverage 범위에서 `스톱 시 자산 ≥ 유지증거금−공제액+buffer`를 만족하는 해를 찾습니다. [sizing.py:281](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:281), [liquidation.py:81](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:81) |
| 최종 수량·ADD | lot 단위 내림과 venue 최소량 검사. ADD는 기존 위험 차감·레버리지 고정·합산 포지션 청산 버퍼 재검사를 수행합니다. [sizing.py:426](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:426), [management.py:373](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:373), [management.py:423](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:423) |

**[S1·확정] 공통 계약 안에 R 분모 불일치가 남았습니다.** ENTRY의 LCB는 `|adverse_entry−stop|`로 비용을 나누지만, 수량과 승인 위험액은 `|sizing_entry−stop|`로 계산합니다. ADD 사이징은 후자를 사용하므로 레인 간 계약도 다릅니다. [engine.py:155](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:155), [engine.py:277](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:277), [management.py:377](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:377)

실행 반례는 진입 100, 스톱 99, tail 금액 0.5입니다. 판정 앵커는 100.5이므로 비용이 `0.3333R`, 수량 분모에서는 `0.5R`입니다. `gross_lcb=0.4R`일 때 코드가 읽는 LCB는 **+0.0667R**, 수량 분모로 계산하면 **−0.1R**인데 승인됩니다. 승인 수량 90·위험액 90에 대해 **판정 좌표의 위험액은 135**입니다. S15 전에 기준 R과 분포·비용·수량의 환산 계약부터 일치시켜야 합니다.

**2. 두 손익분기의 수학 — 하나는 잘못된 필요조건이고, 다른 하나도 적용 범위가 제한됩니다.**

실제 진입가 \(e\), 스톱 \(S\), 수량 \(q\), 방향 \(s\in\{+1,-1\}\), 계획 거리 \(\Delta=s(e-S)>0\)라 하면,

\[
r=\frac{q\Delta}{W},\qquad
X_c=\frac{q\,s(P_{\rm exit}-e)-C_{\rm fees}-C_{\rm funding}-C_{\rm liquidation}}{q\Delta}.
\]

슬리피지는 실제 진입·청산 가격에 포함하거나 별도 비용으로 계산하되 한 번만 반영해야 합니다. R4의 목적은 생존 영역에서 \(E[\log(1+rX_c)]\)이며, 스톱 거리 대비 비용만으로 부호를 결정할 수 없습니다.

- **[S1·확정] `cost_r >= 1`은 음의 성장의 필요충분조건도, 양의 성장 배제 조건도 아닙니다.** 고정 비용 0.10, 스톱 거리 0.05, 목표 거리 1.00이면 `cost_r=2`지만 순이익은 \(+18R\), 순손실은 \(-3R\)입니다. 승률 50%, \(r=0.01\)에서 기대 로그 성장은  
  \[
  0.5\log(1.18)+0.5\log(0.97)=0.0675276>0.
  \]
  LONG/SHORT 모두 실제 함수가 이 거래를 거부했습니다. “어떤 승률로도 못 이긴다”는 주석과 해당 게이트는 수정해야 합니다. [economic_geometry.py:441](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:441)

- **`net_reward <= 0`은 단일 목표에서 전량 청산하고, 비용이 정확하며, 다른 양의 현금흐름이 없는 모델에서는 유효한 배제 조건입니다.** 그러나 현재 코드는 TP1 가까운 끝만 읽으며 청산 비중·후속 목표·runner 분포를 읽지 않습니다. 일반적인 부분청산 거래 전체에 대한 R4 필요조건으로 확대할 수 없습니다. 반대로 `net_reward>0`도 승률·꼬리·수량을 모르면 양의 로그 성장을 보장하지 않습니다. [entry/models.py:132](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/entry/models.py:132)

LONG/SHORT 대칭은 진입·청산 수수료율 \(f_i,f_o\), 나머지 단위당 비용 \(c\), 목표 \(T\)에 대해 다음과 같습니다.

\[
\text{LONG: }(1-f_o)T-(1+f_i)e-c>0,
\qquad
\text{SHORT: }(1-f_i)e-(1+f_o)T-c>0.
\]

현재 `fee_cost_quote=왕복요율×adverse_entry`는 양쪽 체결 명목가를 같다고 보는 근사입니다. 공통 기하에는 forward funding·청산 비용·부분체결 상태가 없습니다. 펀딩은 별도 엣지 LCB에는 존재하므로 “전체 시스템에 펀딩 없음”은 아닙니다. 또한 fill 재검은 tail 전체를 0으로 만드는데, 이미 실현된 진입 슬리피지와 아직 발생하지 않은 청산·gap 비용을 분리하지 않습니다. [economic_geometry.py:383](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:383), [edge.py:163](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/edge.py:163), [entry_execution.py:1290](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1290)

**[S1·확정] 최신 호가의 추가 impact가 목표 산술에서 사라질 수도 있습니다.** builder는 현재 touch→VWAP 비용을 생산하지만, 소비자는 `max(sizing_entry, 옛 reference+tail)`을 사용합니다. [feasibility_builder.py:184](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/feasibility_builder.py:184), [economic_geometry.py:375](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:375)

반례 가정: reference 100, 스톱 95, 현재 ask 103, 추가 impact 1, 목표 103.5입니다. 함수는 adverse 103·순보상 **+0.397**로 통과하지만, impact를 현재 ask에 적용한 104에서는 순보상이 **−0.604**입니다. 시장 이동과 현재 호가에서의 추가 체결비용을 분리해야 합니다.

**3. 작성자 미해결 ①②③ — 임의 하한 복원보다 아래 조치가 먼저입니다.**

| 항목 | 판정과 S15 이전 필요 조치 |
|---|---|
| ① 스톱 폭 하한 소멸 | **제거 방향은 R4와 일치합니다.** 스타일별 고정 하한을 복원하지 않습니다. 후보마다 구조선·완충·스톱 거리, 요청/승인 수량, 명목/W, 위험/W, binding cap, 증거금, leverage, 청산 여유를 기록하고 무기·스타일·변동성별 전후 분포를 비교해야 합니다. 위 R 분모 오류는 측정 전에 수정해야 합니다. |
| ② `0.33<cost_r<1` 신규 통과 | **구간 자체는 결함이 아닙니다.** 수익성 근거도 아직 아닙니다. `≤0.33`, `(0.33,1)`, `≥1`을 포함해 연속 비용값과 전체 후보 분모를 보존하고, 신규 통과·신규 거부·공통 통과별 비용 후 현금손익·계좌 로그 기여를 비교해야 합니다. 잘못된 `≥1` 배제도 함께 검토해야 합니다. |
| ③ fill drift 상한 소멸 | **현 상태 그대로 S15까지 이월하는 데 반대합니다.** 목표가 비용을 갚는다는 사실은 최종 수량의 배분·증거금·청산 적합성을 증명하지 않습니다. 예상 fill 및 미체결 잔량을 실제 가격·최신 자본·bracket·합산 포지션으로 재평가해야 합니다. 이미 확정된 체결은 보존하고 잔량만 조정해야 합니다. 승인/실현 위험액·증거금·청산 여유·부분체결 경로를 함께 기록하십시오. |

③의 근거는 fill 재검에 수량·portfolio·bracket 입력이 없다는 점입니다. fallback은 taker 부분 가격을 검사한 뒤 maker와 합산하며, Store의 잔여 예약은 최초 승인 금액에 미체결 비율을 곱합니다. **수량 불증가는 금액 위험 불증가가 아닙니다.** [entry_execution.py:1294](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1294), [entry_execution.py:2021](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:2021), [effect_store.py:8433](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8433)

**4. baseline 비교 — 현재 `would_deny`로 A/B census를 만들면 잘못됩니다.**

동일 입력을 HEAD의 ADD 경제분기와 신규 코드에 전달해 양방향 오분류를 확인했습니다.

| 입력: LONG, tail 0, 왕복요율 0.001 | HEAD 결과 | 신규 `would_deny` |
|---|---|---|
| ADD `[99.9,100]`, stop 99.8, target 101 | 통과 | `entry_cost_over_fee_floor` |
| LADDER `[99.7,99.8]`, stop 99, target 101.8, 부모/사다리 기준 100 | `add_rung_reward_under_fee_floor` 거부 | 빈 목록 |

첫 사례는 **ENTRY에만 있던 비용/스톱 게이트를 ADD에도 적용**한 것입니다. 두 번째는 baseline에 부모 가격·사다리 기준 입력이 없어 옛 rung 게이트를 재현하지 못합니다. HEAD 근거는 `79e68e88:P/risk/management.py:300`, `:348`이며, 신규 비교는 [economic_geometry.py:536](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:536)입니다. `max_fill_risk_drift`도 선언만 있고 이 비교 함수에서 평가하지 않습니다.

또한 **[S1·확정] 0.33은 여전히 실제 진입 제약입니다.** `bootstrap → StructuralTargetPolicy → validate_scenario_geometry → materializer`가 `목표수익률 < fee/0.33`인 후보를 DEFER합니다. 단순 목표 선택용이라는 작성자 설명은 범용 거부 경로를 놓쳤습니다. 진입 100·목표 100.2·왕복비용 0.1의 probe에서 06은 순보상 +0.1로 통과했지만 04는 `target_inside_cost_floor`로 거부했습니다. [bootstrap.py:973](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/bootstrap.py:973), [structural_target.py:173](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_target.py:173), [geometry.py:102](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry.py:102), [materializer.py:423](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/materializer.py:423)

비교기는 **실제 옛 구현 재현**과 **교정된 동일 좌표에 옛 임계만 적용한 정책 비교**를 구별해야 합니다. 레인·단계·스톱·가격 앵커·비용 분모·게이트 집합을 명시하십시오. 현재 durable `RiskDecisionRecord`에는 geometry/baseline이 전달되지 않으므로 데스크 라벨만 추가해서는 census가 생기지 않습니다. [entry_service.py:185](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_service.py:185), [risk_decisions.py:229](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/risk_decisions.py:229)

**5. S0 후보 — inspected scope에서 미발견입니다.**

검사 범위는 S03 변경 소스와 연결된 ENTRY·ADD·maker/fallback·Store 체결 경로입니다. 신규 lookahead·kill 우회·외부 주문/서명 코드 후보는 미발견입니다. 체결 트랜잭션 내부의 kill 상태·epoch 재검사와 누적 체결량≤승인 수량 검사는 유지됩니다. 다만 이것이 위 경제·자원 계약 오류를 해소하지는 않습니다. [effect_store.py:8259](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8259), [effect_store.py:8687](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8687), [lifecycle.py:421](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/execute/lifecycle.py:421)

**6. S04 대조 실험 설계**

S04 착륙 후 고정한 pre-S03 구현 A와 위 오류를 교정한 S03 구현 B를 동일 PIT 데이터·초기자본·공유자본 다중 심볼·후보 처리순서·체결모델·난수 스트림으로 각각 실행합니다. 각 정책이 만든 예약·자본점유 차이는 자체 계좌 상태로 전파하고, 동일 거래만 골라 비교하지 않습니다. 주 통계량은 모든 KST 달력일의 \(\Delta\ell_d=\log(W^B_{d+1}/W^B_d)-\log(W^A_{d+1}/W^A_d)\)이며, 공동 시장 의존성을 보존한 paired block bootstrap으로 평균 차이의 단측 하한·상한을 산출합니다. 사전 고정 평가 1회는 R4의 \(\alpha=0.0125\), 반복 판정은 \(\alpha_k=0.0125/[k(k+1)]\)를 사용합니다. **비교 통과**는 회계·PIT·자본 중복·비용 1회 계약 통과에 더해 \(\Delta\ell\) 하한>0 및 B의 비용 스트레스 로그 성장 하한>0입니다. **기각**은 계약 실패 또는 \(\Delta\ell\) 상한≤0이며, 그 외는 `INCONCLUSIVE`입니다. MDD·최악 5% 경로 평균 MDD·회복기간·비용 성분·자본점유·청산/파산·고유 후보 대비 체결률을 함께 제출하고, 파산은 −∞ terminal로 보존합니다. 결과를 보고 수정한 정책은 같은 구간을 최종 holdout으로 재사용하지 않습니다. [DESIGN_V2_REBUILD.md:345](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:345), [DESIGN_V2_REBUILD.md:354](C:/Users/ddolm/orca/crypto/01_flow_V3/DESIGN_V2_REBUILD.md:354)

검증은 `python -B -X utf8 -m pytest -o addopts="" -q -s -p no:cacheprovider`로 `risk/test_engine.py`, `risk/test_management_intent.py`, `risk/test_units_models.py`, `entry/test_execution_policy.py`를 실행해 **154 passed**였습니다. 변경 Python 24개 AST 검사와 위 산술·분모·04 거부·baseline 반례를 실행했습니다. HEAD ADD 비교는 새 필수 digest 필드만 메모리에서 호환했습니다. 파일 변경·봇 가동·운영 원장 쓰기는 0이며, 수익 성과와 라이브 빈도는 미확인입니다.

**PM-B S03: dissent — 비용 필요조건, 승인 R 분모, 최신 호가 비용 반영, 잔존 04 게이트와 baseline 동등성 교정 후 재검수가 필요합니다.**

END_OF_PMB_S03
### quant-reviewer (opus) 요지

S0 없음. LONG/SHORT 부호 결함 없음. R 분모 항등식(`cost_tail_r_for`) 성립. `planning_stop_distance` = |ref−invalidation|, 스톱은 무효화 너머로 확대되지 않음(✓). 수량→∞ 경로 없음(min-combine 캡). lookahead 없음.

- **S1-1** 손익분기가 수수료만(0.0010) 반영 — 섀도우 체결은 양 다리 지연 λ(2×1bp)도 청구(`app/fees.py:26-34,90-107`), 04 tail 은 진입다리만(`feasibility_builder.py:168-187`). ref 100 에서 진짜 왕복 ≥0.12 vs 모델 0.10 → 진짜 cost_r∈[0.83,1.0) 가 통과. 08 은 이미 `round_trip_cost_fraction`(`bootstrap.py:406-431`, `payoff.py:237-244`) 사용.
- **S1-2** 스톱 폭 하한 소멸의 유도 임계: day base_r 0.01·심볼 명목 2.0 → 의도 명목 0.01·E/s, cap 2E → s<0.5% 에서 cap 바인딩, 실현/의도 위험 = 200·s; `min_size_fraction_of_intent` 0.25 → s<0.125% 거부. 즉 유효 하한 ≈0.125%(먼지), 0.125~0.5% 구간은 예산 R 의 25% 만 싣고 2×equity 명목 수수료. noise_buffer 0.0 무기(L2/BM2/BM3)가 이 구간. "미측정" 이 아니라 유도 가능.
- **S2-1** `_baseline_comparison`(`:562-574`) 가 새 adverse(정직 tail+sizing_reference)+옛 스톱 하이브리드. 사전 지도 (b) 재현: 옛 RR 0.923 거부인데 baseline_rr 1.3585 → `would_deny=()` = 반대 부호. `_degenerate` 는 `would_deny=()` 하드코딩.
- **S2-2** `entry_service.py:270-274` `arming_state` 가 생산자 R 의 tail 로 계산, 06 은 `cost_tail_r_for(r_armed)` — 거기 주석이 금지한 "거짓 감사 기록" 상태. 09 학습 루프 입력.
- **S2-3** 스톱 확대를 서술하는 4곳(`economic_geometry.py:197-198`, `engine.py:271,276`, `entry_execution.py:912-915,1326`, `test_engine.py:399-401`) vs 구현(비확대 `:386-393`, `:32-37`). `entry_execution.py:1319-1333` fence 논거가 존재하지 않는 확대에 의존.
- **S2-4** 분모 3개: arbiter `|ref−inval|`(3.0) / 06 판정 `|adverse−stop|`(≈4.09) / 06 사이징 `|sizing−stop|`(4.0). ENTRY LCB 비용은 큰 거리로, 실현 1R 은 작은 거리로 → 비용 과소.
- **S2-5** 세션 문서 §2 의 테스트 ID 3개가 트리에 없음(실존 = `test_the_execution_tail_price_follows_the_denominator_it_was_produced_with` `test_engine.py:396`).
- **S2-6** 새 테스트가 사전 지도 수치(RR 1.25→0.50, tail 0.300→0.060, RR 0.923→5.539)를 단언하지 않음.
- **S3-1** 수수료 `2·rate·adverse` vs 진짜 `rate·(entry+exit)` — LONG 과소·SHORT 과대. **S3-2** targetless ADD 는 실현 cost 재검 없음(`manage_execution.py:6705`). **S3-3** `entry_region_verdict` risk_per_unit 3종(`entry_execution.py:917`·`engine.py:295`·`:1339`). **S3-4** `armed_stop` 을 `sizing_entry` 에만 대조(`:409-412`) — reference 위 무효화가 밴드 안이면 정상 사이징.
- 권고: ①비용 = fees+2λ ②would_deny 옛 앵커 재현 또는 `baseline_hybrid_*` 개명 ③주석 4곳 정정 ④분모 1개(`stop_distance_quote`).

### safety-auditor (opus) 요지

S0 없음. S1 후보 2건 기각(ADD 스톱 완화 불가 `management.py:300-317,357-361,502` · 체결 게이트 유지 `entry_execution.py:1270-1289`). kill epoch(`engine.py:248,387`, `management.py:242-243,491`)·청산 버퍼/레버리지 캡(`sizing.py:30,378-384,464-467`, `management.py:442-448`)·수량 불증가·위험 감소 경로 무접촉. 새 사유 토큰은 free-form 튜플이라 원장 리더 무영향.

- **S2** ADD 체결 시 재해석이 `intent.target_near_edge is not None` 조건부(`manage_execution.py:6705`) → targetless ADD 는 손익분기 검사 0(옛 1.8 상한은 로그만 `:6797-6811`).
- **S2** `solve_economic_geometry` 비-total: `__post_init__:226-237` `_positive(r_thesis_quote)`·`:353-354` band_low>band_high 가 ValueError. ADD 에서 `current_stop == worst_fill` 이면 `management.py:286-289` 가 사유 누적 후 `:300` 호출에서 raise(사유 소비는 `:348`). manage 틱 폭발 반경 미확인(`manage_execution.py:6589` try/except 없음).
- **S2** `geometry_digest` 소비자 0(`engine.py:409`, `management.py:513` 생산 → `ApprovedOrder` 매핑에서 탈락, `RiskDecisionRecord` 부재). `risk/models.py:775-778` 주장 거짓.
- **S2** `baseline.would_deny` durable sink 없음 → census 생산 불가.
- **S2** ADD digest 는 `with_sizing` 전(수량 None) vs ENTRY 는 후 — 한 필드 두 의미.
- **S2(uncertain)** `cost_r` 분모 = `r_armed`(adverse 기준, 큰 쪽) vs 실제 포지션 단위 위험 = sizing 거리 → cost 과소.
- **S2(uncertain)** `region_span_mult` 가 모듈 상수(4곳)라 `risk.max_fill_risk_drift` 다이얼과 분리 — 지금은 byte-identical, 튜닝 시 이탈.
- **S3** `management.py:513` `geometry_digest=""` 폴백은 `_text` 가 빈 문자열 거부 → raise. **S3** `GeometryVerdict.WAIT`/`price_outside_entry_region` 도달 불가. 기각: 고아 bootstrap 소비자 없음, 퇴화 밴드 fail-closed(`:396-412`, `feasibility.py:126-127`, `engine.py:155-159`).
- 권고: targetless ADD 래퍼 제거 · 비-total 경로 INVALID 반환.

### Codex PM-B S03 R2 (교정 1차 후, dissent)

대표님, **R2도 `dissent`입니다. 기존 근거 5개 중 3개는 해소, 2개는 부분 해소입니다.** 비용 중복·체결 자원 재검·마이그레이션 멱등성에서 추가 결함을 확인했습니다.

기준은 `feature/v2-rebuild`, HEAD `2111936b`의 미커밋 S03 변경입니다. 기존 dissent와 교정 지시 원문을 대조했으며, `scripts/**`·`tests/test_*.py`는 제외했습니다.

**1. 기존 dissent 5개 재판정**

| 근거 | 판정 | 확인 내용 |
|---|---|---|
| `cost_r ≥ 1` 오류 | **해소** | `cost_r`은 기록값이며 거부 분기에서 제거됐습니다. 목표 순보상 검사는 남습니다. [economic_geometry.py:694](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:694) |
| 승인 R 분모 | **해소** | `abs(sizing_entry−armed_stop)`을 LCB 비용 환산과 사이징에 사용합니다. 원반례는 −0.1R로 거부됩니다. [engine.py:175](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:175), [engine.py:299](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:299) |
| 최신 호가 impact | **해소** | 현재 호가에 touch→fill 비용을 더한 앵커와 reference 기반 앵커를 비교합니다. SHORT도 반대 방향입니다. [economic_geometry.py:615](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:615) |
| 04 잔존 0.33 | **부분** | 범용 validator에서는 제거됐지만, 목표 선택→blueprint 거부 경로에 남았습니다. 아래 실증 참조입니다. [geometry.py:107](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry.py:107) |
| baseline 동등성 | **부분** | 옛 스톱·앵커와 ENTRY/ADD 게이트 구분은 복원됐습니다. 다만 passive drift 재현에는 승인 호가가 빠져 오분류합니다. [economic_geometry.py:859](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:859), [:912](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:912) |

**2. 요청 반례 재계산 — 실제 실행 결과**

| 입력 | 새 코드 결과 |
|---|---|
| 고정 비용 **0.10**, 스톱 거리 **0.05**, 목표 거리 **1.00** | LONG/SHORT 모두 `cost_r=2`, 순보상 **0.90=18R**, 기하 **FEASIBLE**입니다. 전체 자원 승인까지 의미하지는 않습니다. |
| 진입 **100**, 스톱 **99**, tail **0.5**, gross LCB **0.4R** | 승인 R **1**, 비용 **0.5R**, LCB **−0.1R** → `edge_not_selectable_after_current_cost`입니다. |
| ref **100**, 스톱 **95**, ask **103**, impact **1**, 목표 **103.5** | sizing **103**, adverse **104**, R **8**, 왕복 비용 **0.1245**, 순보상 **−0.6245** → `target_cannot_pay_round_trip`입니다. |
| 04 probe: 진입 **100**, 목표 **100.2**, 고정 왕복 비용 **0.10** | 06 순보상 **+0.10**, 04 validator 통과입니다. 현 기본 요율로는 비용 **0.12012**, 순보상 **+0.07988**입니다. |

고정 금액 비용은 새 요율 API에 `round_trip_cost_fraction=2C/(e+T)`, tail=0으로 대응했습니다. 첫 반례의 기존 **고정비 모델**에서 기대 로그 성장도 **+0.0675276**으로 재계산됐습니다. 새 기본 요율을 적용한 첫 반례의 순보상은 LONG **17.588R**, SHORT **17.612R**이며 역시 기하상 통과합니다. 계산 근거는 [economic_geometry.py:666](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:666)입니다.

**3. 남은 오류·오귀속**

**[S1] 0.33은 여전히 실제 진입을 차단합니다.**  
`min_target_reward_fraction=fee/0.33` → `nearest_target_clearing_cost()`가 `None` 반환 → A blueprint가 `pullback_geometry_incomplete`로 DEFER합니다. 목표 100.2 하나를 제공한 실제 `materialize()` probe에서도 재현됐습니다. 같은 입력에서 비교용으로 배수를 1로 바꾸면 정상 materialize됩니다. 따라서 “목표 선택용이므로 진입 제약이 아니다”라는 설명은 성립하지 않습니다. **선택 경로에서도 임의 배수를 제거하고 공통 순보상 계약을 사용해야 합니다.** [structural_target.py:191](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_target.py:191), [:313](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_target.py:313), [A/blueprint.py:140](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/weapons/A_pullback_swing/blueprint.py:140)

**[S1] `fees+2λ` 합산은 맞지만, 체결 후 진입 λ를 다시 청구합니다.**  
기본값 `0.001+2×0.0001=0.0012`는 맞습니다. 그러나 shadow 진입가는 이미 λ를 포함하는데, ENTRY와 ADD 재검은 다시 양쪽 λ가 포함된 요율을 적용합니다. [risk/models.py:261](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/models.py:261), [shadow.py:242](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/execute/shadow.py:242), [entry_execution.py:1484](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1484), [manage_execution.py:6733](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6733)

실행 반례는 다음과 같습니다.

- LONG 실현 진입 **100.01**, 목표 **100.125**: 현재 계산 **−0.005081**, 남은 청산 λ와 실제 양쪽 수수료를 적용한 현금손익 **+0.004925006**입니다. 실제 `_fill_time_gate_reason()`은 거부했습니다.
- SHORT 실현 진입 **99.99**, 목표 **99.875**: 현재 **−0.004919**, 현금손익 **+0.005075006**입니다.

실현 진입가를 \(e_f\)라 하면 LONG은 `(1−f_o)(1−λ_o)T−(1+f_i)e_f`, SHORT는 `(1−f_i)e_f−(1+f_o)(1+λ_o)T`로 구분해야 합니다. 현재 방향 부호는 맞지만, `φ=f+λ`를 합산하는 식은 shadow의 수수료×지연 곱항까지 포함한 정확식도 아닙니다.

**[S2] 04는 LONG 하한을 SHORT에도 적용합니다.**  
현 유효 다리 요율 φ에서 LONG 하한은 `2φ/(1−φ)`, SHORT는 `2φ/(1+φ)`입니다. 코드에는 LONG 식만 있습니다. SHORT 진입 **100**, 목표 **99.88**은 06 순보상 **+0.000072**인데 04는 `target_inside_cost_floor`로 거부했습니다. **방향을 받거나 공통 순보상 함수를 직접 호출해야 합니다.** [structural_target.py:201](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_target.py:201)

**[S1] `_fill_allocation_reason`의 이중계상 회피 판단은 불완전합니다.**  
필요 증거금 `blended_notional/approved_leverage`를 그대로 **가용 증거금**으로 전달합니다. 실제 `available_balance`는 열린 포지션 증거금만 차감하고 예약은 별도로 관리하므로, 예약 중복을 피한다는 이유로 자본 검사를 생략할 수 없습니다. 실행 probe에서 **가용 100·필요 100.5**인 체결이 통과했습니다. **자기 예약을 실제 체결분과 유지할 잔량으로 치환하고, 타 예약까지 포함해 재계산해야 합니다.** [entry_execution.py:1334](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1334), [portfolio_reducer.py:402](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/portfolio_reducer.py:402)

또한 bracket 조회 실패는 `None`으로 통과합니다. 같은 체결이 정상 bracket에서는 `entry_fill_allocation_unfit`, 조회 예외에서는 통과하는 결과를 실행했습니다. 확정 체결 보존은 아직 기록하지 않은 잔량을 통과시킬 근거가 아닙니다. [entry_execution.py:1305](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1305)

ADD에는 대응하는 실현 자원 재검이 연결되지 않았습니다. 부모 `1@100`, ADD `1@130`, 스톱99·10배라면 합산 증거금23·스톱손실32입니다. 기존 solver 재계산은 허용 레버리지 **6배**인데, targetless ADD 경로는 drift를 기록하고 체결 기록으로 진행합니다. 이 항목은 **정적 경로 확인과 solver 실행까지**이며 전체 ADD 체결 probe는 미실행입니다. [manage_execution.py:6831](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6831)

**[S2] `BaselineInputs`는 passive 재현 입력이 부족합니다.**  
ref100·밴드[99,101]·stop97·호가103.1·passive103·drift cap1.2에서 옛 분모는 `103.1−97`이므로 drift **0.983607**입니다. 신규 baseline은 `101−97`로 나눠 **1.5**, 거부를 기록했습니다. **옛 사이징 호가를 별도 입력으로 보존하고 passive drift에만 반영해야 합니다.** 옛 RR 앵커가 호가를 무시했던 동작과 구별해야 합니다. [economic_geometry.py:246](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:246), [:912](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:912)

**[S1] `geometry_json`은 DDL상 additive지만 재기록 멱등성은 깨집니다.**  
`ADD COLUMN`과 기존 행 NULL 보존은 맞습니다. 그러나 새 digest는 `geometry_json:null` 키를 포함하고 옛 digest에는 그 키가 없습니다. **실제 HEAD writer → 메모리 SQLite migration → 동일 행 재기록** 결과는 다음과 같습니다.

```text
기존 저장 digest 보존: True
읽은 객체의 digest 동일: False
동일 행 재기록: True
행 수: 1 → 2
```

현재 migration 테스트는 **새 writer로 작성한 뒤 컬럼만 삭제**하므로 옛 해시 형식을 검증하지 않습니다. **NULL geometry는 옛 digest payload를 유지하고, 실제 pre-S03 writer로 만든 행의 재기록을 검증해야 합니다.** [risk_decisions.py:377](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/risk_decisions.py:377), [:479](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/risk_decisions.py:479), [test_risk_decision_contract.py:412](C:/Users/ddolm/orca/crypto/tests/auto_trade/learn/test_risk_decision_contract.py:412)

**[S2] census 완결성도 부분입니다.**  
검사한 payload·ENTRY/ADD writer에는 W·청산 여유가 없으며, 따라서 요구한 정규화 지표를 해당 행만으로 재현하지 못합니다. ADD의 `unit_risk` 로그에는 동일 거리를 나눈 **항상 1인 값**이 전달됩니다. 별도의 올바른 drift 로그가 뒤에 있으므로 “ADD drift 전체 소실”은 아닙니다. [economic_geometry.py:392](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:392), [manage_execution.py:6736](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6736)

**4. S0 후보와 검증 범위**

검사한 S03 diff와 연결된 ENTRY·ADD·maker/fallback·Store 경로에서 **신규 S0 후보는 미발견**입니다. kill/epoch의 체결 트랜잭션 내부 재검사와 승인 수량 상한은 유지됩니다. 위 자원·회계 결함은 S1으로 분류합니다. [effect_store.py:8746](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8746), [lifecycle.py:421](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/execute/lifecycle.py:421)

직접 검증은 관련 6개 모듈 **187 passed**, 변경 Python **33개 AST 통과**, `git diff --check` 통과 및 위 메모리 probe입니다. 전체 회귀는 이번 읽기 전용 검수에서 재실행하지 않았습니다. 파일 변경·봇 가동·운영 DB 접근은 없었습니다.

**PM-B S03 R2: dissent — 잔존 0.33 차단, 실현 비용 중복, 체결 자원 재검과 baseline·원장 멱등성을 교정한 뒤 재검수가 필요합니다.**

END_OF_PMB_S03_R2
### Codex PM-B S03 R3 (교정 2차 후, dissent — 차단 최소 집합 3: 자기 예약 잔량·증거금 귀속 범위·LADDER 0.33)

대표님, **R3도 `dissent`입니다. S03 커밋 차단 최소 집합은 예약 잔량 산술, 포지션별 증거금 귀속, LADDER의 잔존 0.33 필터 등 3건입니다.** 원래 R2 반례들은 교정됐지만, 자본 재검의 새 산술에서 오거부·오승인이 재현됐습니다.

검수 기준은 `feature/v2-rebuild`의 미커밋 S03 변경입니다. S16 지정 범위는 제외했으며 파일 변경·운영 DB 접근·봇 가동은 없었습니다.

**1. R2 근거 7개 재판정**

| R2 근거 | 판정 | 새 코드 재실행·재계산 결과 |
|---|---|---|
| ① 0.33 목표 선택 경로 | **부분** | 원반례인 진입 100·목표 100.2는 A blueprint에서 **MATERIALIZED**입니다. `max_cost_to_reward`를 0.33·1·0.01로 바꿔도 목표는 100.2입니다. 다만 LADDER ADD 생성에는 차단이 남습니다. [structural_target.py:225](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/structural_target.py:225), [ladder.py:239](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:239) |
| ② 체결 후 λ 이중 청구 | **해소** | LONG `100.01→100.125`: **+0.00492500625**. SHORT `99.99→99.875`: **+0.00507500625**. ENTRY 실제 게이트도 자본 검사를 격리한 호출에서 양쪽 모두 `None`입니다. ADD도 같은 실현 요율을 소비합니다. [entry_execution.py:1528](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1528), [manage_execution.py:6861](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6861) |
| ③ 04 SHORT 하한 | **해소** | LONG 하한 **0.001200720372**, SHORT **0.001199280372**입니다. SHORT `100→99.88`의 순보상은 **+0.000072006**으로, 방향별 하한을 통과합니다. [geometry.py:108](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry.py:108) |
| ④ 체결 자본·bracket·ADD | **부분** | 가용100·필요100.5는 `entry_fill_allocation_unfit`. 조회 예외·만료 bracket은 ENTRY/ADD 모두 `allocation_unreadable`. 부모 `1@100`·ADD `1@130`·stop99·10배는 허용 **6배**, `add_fill_allocation_unfit`입니다. 그러나 아래 새 자본 오류 2건이 남습니다. [entry_execution.py:1397](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1397), [manage_execution.py:6567](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6567) |
| ⑤ digest 멱등성 | **해소** | 실제 HEAD의 pre-S03 writer→메모리 SQLite migration→재기록 결과: 저장 hash 보존 **True**, 읽은 객체 hash 일치 **True**, `record()` **False**, 행 수 **1→1**입니다. [risk_decisions.py:345](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/learn/risk_decisions.py:345) |
| ⑥ passive `approval_quote` | **해소** | `103.1−97=6.1`, drift=`6/6.1`=**0.9836065574**. `would_deny=()`입니다. 승인 호가가 실제 writer에서 baseline 입력으로 전달됩니다. [engine.py:174](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:174) |
| ⑦ census W·청산 여유 | **부분** | 승인 ENTRY 표본은 `W=10000, N=1515, risk=90, L=1, M=1515, liq=0, headroom=95`. ADD 표본에도 필드가 들어갑니다. `unit_risk_quote`도 실제 거리로 교정됐습니다. 다만 거부 행 W와 ADD 합산 청산 여유는 아래 잔존입니다. [engine.py:364](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:364), [management.py:519](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:519), [manage_execution.py:6875](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6875) |

**2. S03 커밋을 막는 최소 집합**

**[S1-A] 자기 예약의 잔량을 실제 체결금액으로 빼면 수명주기와 불일치합니다.**

현재 식은 `own_retained=max(0, own_reserved−filled_notional/leverage)`입니다. [sizing.py:163](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:163)

| 승인·실현 입력 | 현재 실제 함수 결과 | 필요한 계산 |
|---|---|---|
| 승인 `10@100, L10`, 예약100 → 전량 `10@99`, 가용99.5 | 잔량1을 남겨 가용 **98.5**·필요 **99** → 거부 | 전량체결의 잔량은 **0**. `99≤99.5` |
| 같은 승인 → X6 단발 `5@100`, 가용60 | 잔량50을 남겨 가용 **10**·필요 **50** → 거부 | X6 잔여 주문은 종결됩니다. `50≤60` |

원장도 X6 부분체결은 `CONSUMED`, 유지되는 passive 잔량은 **승인금액×미체결 수량 비율**로 처리합니다. 새 helper가 이 계약을 따르지 않습니다. [effect_store.py:8403](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8403), [effect_store.py:8430](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8430)

**최소 교정:** 체결 후 실제로 유지할 주문 수량·수명주기로 예약 잔량을 계산하십시오. 전량체결·단발 종결은 0, 유지되는 passive 잔량은 원장의 수량 비율 계약과 일치시켜야 합니다.

**[S1-B] 증거금 되더하기가 실제 포지션 식별자와 일치하지 않습니다.**

| 실행 반례 | 현재 결과 | 실제 필요한 자본 |
|---|---|---|
| 기존 LEG1 `1@100,L1` + 신규 LEG2 `1@100,L10`; W105·가용5 | 기존분까지 L10으로 계산해 필요 **20**, 되더한 가용 **105** → `None` | 기존100+신규10=**110>105** |
| 부모·형제 각각 `1@100,L10`; 부모에 ADD `2@100,L10`; W30·가용10 | 부모 합산 필요 **30**, 형제까지 되더한 가용 **30** → `None` | 부모 합산30+형제10=**40>30** |

ENTRY는 기존 포지션을 새 레버리지로 재계산하고, ADD는 필요 증거금에 포함하지 않은 형제 증거금까지 가용에 더합니다. [entry_execution.py:1337](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1337), [sizing.py:164](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:164), [manage_execution.py:6517](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6517)

실제 원장 식별자는 `scenario:leg:symbol:side`입니다. 심볼·방향만 같은 포지션은 같은 증거금 주머니가 아닙니다. [effect_store.py:9820](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:9820)

**최소 교정:** 필요 증거금과 되더하는 증거금의 포지션 범위를 같은 식별자로 맞추십시오. 별도 LEG의 기존 레버리지·증거금을 재배정했다고 가정하면 안 됩니다.

**[S1-C] LADDER의 0.33은 ADD 공급을 실제 차단합니다.**

실제 A materializer에 LONG 진입밴드 `[100,100.1]`·무효화99.6·목표101을 넣었습니다.

- `max_cost_to_reward=0.33`: **LEG1만 생성**합니다.
- 비교값 `1`: **ADD `[99.752,99.848]` 생성**입니다.
- ADD 불리한 끝99.848→목표101의 공용 계약 순보상은 **+1.0314912576**입니다.

차단식은 개선폭 **0.20% < 0.10%÷0.33=0.30303%**입니다. 실패하면 ADD leg를 제거하고, 이후 관리자는 해당 LADDER band를 받을 수 없습니다. [ladder.py:151](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:151), [ladder.py:239](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:239), [ladder.py:314](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:314), [manage_execution.py:4251](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:4251)

**최소 교정:** `_rung_clears_fee`의 임의 배수 거부를 제거하고 구조적으로 유효한 rung을 공통 ADD 경제·자원 판정에 전달하십시오. `1`이라는 새 고정 배수로 바꾸는 지시는 아닙니다. 이 파일은 `P/manage/**` 경계 밖이므로 S03에서 교정 가능합니다. **S15 이월 불가**입니다.

**3. 나머지 판정과 이월 범위**

- **공용 비용 곱항식:** 방향·수수료×지연 곱항은 맞습니다. LONG/SHORT·요율·실현 여부 36조합에서 직접 현금손익 계산과 최대 오차 **3.29×10⁻¹⁴**였습니다. [execution_costs.py:189](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/execution_costs.py:189)
- **타 예약 차감:** 활성 예약 차감 자체는 맞습니다. 예컨대 가용100−타예약30−자기 유지분10+해당 기존 증거금10=**70**입니다. 문제는 자기 유지분 산출과 되더할 포지션 범위입니다.
- **청산가≤0:** LONG 1배의 투영 청산가 **0**을 census에서 허용하는 판단은 타당합니다. SHORT 1배는 같은 입력에서 **199.203187251**이므로 “1배면 청산 없음”으로 일반화하면 안 됩니다. [liquidation.py:28](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/liquidation.py:28), [economic_geometry.py:427](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:427)
- **ADD 시계:** 자원 조회·bracket 검사는 tick `now`, 체결 기록은 `accepted_at`을 사용합니다. 이 선택 자체를 신규 lookahead로 판정하지 않습니다. 실제 체결시각까지의 자원 변화에 대한 통합 회귀는 이번 검수에서 미실행입니다. [manage_execution.py:6494](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6494), [manage_execution.py:6980](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6980)

| 잔존 | 처분 |
|---|---|
| **census 거부 행 W 누락** | ENTRY/ADD `kill_entries` 거부에서 실제 `equity_quote=None`입니다. W는 이미 입력에 있으므로 보존해야 합니다. **S15 이월 가능**, 완결성 주장 정정 필요입니다. [engine.py:289](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:289) |
| **ADD 청산 여유가 레그 단독 값** | 부모 `2@100`+ADD `6@90`, stop80·L4에서 기록 여유 **12.228916**, 합산 여유 **10.346386**입니다. 필드 의미 명시 또는 합산 값 추가를 **S15로 이월 가능**합니다. [management.py:526](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:526) |
| **08 스톱 노이즈 바닥의 0.33** | mark100·왕복비용0.0012이면 바닥 **0.363636**으로 스톱 전진을 제한합니다. 직접 ENTRY/ADD 비용 거부 경로는 inspected scope에서 미발견이며, 스톱을 통한 간접 영향은 남습니다. **S13/S15 이월 가능**입니다. [payoff.py:616](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/payoff.py:616), [payoff.py:710](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/payoff.py:710) |
| **미반영 체결 수수료의 자본 경계** | 가용=필요100은 통과하지만 fee0.05 차감 후 자본 차액은 −0.05입니다. 전체 fill→원장→reducer 회귀는 미실행이므로 **S15 검증 후보**, 추가 차단 건수에는 넣지 않습니다. [effect_store.py:9543](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:9543) |

**4. S0·검증 범위**

검사한 S03 비용·기하·ENTRY/ADD·예약·원장 연결 범위에서 **신규 S0 후보는 미발견**입니다. 체결 트랜잭션 내부 kill/epoch 재검은 유지됩니다. 위 자본 결함은 S1입니다. [effect_store.py:8707](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8707)

직접 검증은 관련 순수 테스트 7개 모듈 **121+127=248 passed**, 변경 Python **49개 AST 통과**, `git diff --check` 통과 및 위 메모리 재현입니다. 전체 트랜잭션 회귀는 재실행하지 않았으며, 작성자 보고의 `6598 passed`를 제 실행 결과로 인용하지 않습니다.

**PM-B S03 R3: dissent — 자기 예약 잔량·포지션별 증거금 귀속·LADDER 0.33 차단의 3건을 교정한 뒤 S03 커밋을 재판정합니다.**

END_OF_PMB_S03_R3
### Codex PM-B S03 R4 (교정 3차 후, dissent → 차단 1: bracket 집계 범위 회귀)

대표님, 최종 판정은 **`dissent`**입니다. **A·B·C의 원반례는 해소됐지만, B 수정으로 bracket 상한의 집계 범위가 축소되는 신규 S1이 생겼습니다. 차단 최소 집합은 이 1건입니다.**

**A·B·C 재판정과 다섯 반례 재계산**

| 항목 | 판정 | 새 코드 실제 호출·재계산값 |
|---|---|---|
| A-1 | **해소** | 예약100, 전량 `10@99·L10`: 자기 유지분 **0**, 가용 **99.5**, 필요 **99** → `None`(통과). 가용98.5 대조군은 거부합니다. |
| A-2 | **해소** | X6 단발 `5@100·L10`: 자기 유지분 **0**, 가용 **60**, 필요 **50** → `None`입니다. |
| B-1 | **해소** | 기존 별도 LEG `1@100·L1`, 신규 `1@100·L10`: 되더하기 **0**, 가용 **5**, 필요 **10** → `entry_fill_allocation_unfit`. 전체 필요 **110 > W105**와 일치합니다. |
| B-2 | **해소** | 부모·형제 각각 `1@100·L10`, 부모에 ADD `2@100`: 부모만 되더해 가용 **10+10=20**, 필요 **30** → `add_fill_allocation_unfit`. 전체 필요 **40 > W30**입니다. |
| C | **해소** | 실제 A materializer가 **LEG1+ADD `[99.752,99.848]`**, 기준가 **99.8**을 생성합니다. 불리한 끝→목표101의 순보상은 **+1.031491257600024**입니다. `max_cost_to_reward=0.33·1·0.01` 모두 같습니다. |

A·B 산술 근거는 [sizing.py:168](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:168), ENTRY 귀속은 [entry_execution.py:1350](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1350), ADD 귀속은 [manage_execution.py:6536](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6536)입니다. C의 구조 계산은 [ladder.py:226](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:226)입니다.

**A의 원장 계약: 현재 세 레인은 일치하지만, 반복 잔량까지 일반화한 계약은 미완입니다.**

X6 단발·passive 잔여 taker fallback·ADD 단발은 모두 유지 비율 **0.0**을 사용합니다. X6 전량·단발 부분체결은 원장에서 `CONSUMED`가 됩니다. fallback 부분체결은 일시적으로 잔량이 기록된 뒤 `settle_passive_residual()`로 종결됩니다. 따라서 **종결 후 잔량 0이라는 계산은 맞습니다.** [effect_store.py:8403](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8403), [entry_execution.py:2386](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:2386)

다만 **비영 비율의 운영 경로는 dead입니다.** 런타임 호출점은 ENTRY·ADD 두 곳뿐이고 모두 상수 0.0입니다. X7 반복 maker 체결은 `_record_passive_delta()`에서 직접 기록하며 이 helper를 호출하지 않습니다. 비영 값은 단위 테스트에서만 주입됩니다. [entry_execution.py:2047](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:2047), [test_engine.py:2196](C:/Users/ddolm/orca/crypto/tests/auto_trade/risk/test_engine.py:2196)

또한 조회 포트의 `initial_margin`은 이미 **현재 잔량**입니다. 승인100에서 누적 체결이 5/10→7/10이면 원장은 잔량을 **50→30**으로 기록합니다. 그런데 조회된50에 원승인 기준 비율0.3을 넘기면 helper는 **15**만 유지하여, 가용500 기준 **485**를 반환합니다. 정답은 **470**입니다. 현재 잔량 기준 비율0.6이어야 맞습니다. 메모리 원장 전이와 실제 행 변환 함수로 확인했습니다. **현재 비영 생산자가 없으므로 S2 이월**이며, “원장 비율과 그대로 일치한다”는 일반화는 정정해야 합니다. [effect_store.py:7903](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:7903), [sizing.py:175](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:175)

**신규 차단 S1 — 포지션별 증거금 집계를 심볼 bracket 검사에도 재사용합니다.**

B 수정은 `same_position`을 포지션 ID로 좁혔습니다. 그런데 그 집계로 만든 `blended_notional`을 bracket 상한 검사에도 그대로 사용합니다. 반면 06의 bracket 예산은 **같은 심볼 전체 노출**을 차감합니다. [entry_execution.py:1353](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1353), [entry_execution.py:1432](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1432), [sizing.py:394](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:394)

재현 입력은 기존 다른 LEG `5@100`, 신규 LEG2 승인 `5@100`→실현 `5@101`, bracket 상한1000, W10000·가용9950·L10·stop99입니다.

- 실제 합계 명목: **500+505=1005 > 1000**.
- 새 검사가 보는 명목: 신규 포지션의 **505**뿐입니다.
- 실제 `_fill_time_gate_reason()` 반환: **`None`**.
- 메모리에서 합산 조건만 교정 전 심볼·방향 조건으로 복원하면 **`entry_fill_allocation_unfit`**입니다.

따라서 이번 교정이 만든 회귀로 채택합니다. **최소 교정은 증거금·청산 블렌드는 포지션 ID별로 유지하면서, bracket 노출은 06과 같은 심볼 범위로 별도 집계하는 것**입니다. 위 상한 초과 반례를 회귀로 잠가야 합니다.

**D~F 및 비차단 이월**

- **D 해소:** ENTRY·ADD의 `kill_entries` 거부 표본 모두 **W10000**을 보존합니다. [engine.py:179](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/engine.py:179), [management.py:341](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:341)
- **E 해소:** 레그 단독 여유 **12.228915663**, 합산 여유 **10.346385542**를 별도 필드에 기록합니다. [management.py:531](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/management.py:531)
- **F 해소:** 동일 입력 L1 청산가는 LONG **0**, SHORT **199.203187251**이며 주석도 방향을 구분합니다. [economic_geometry.py:468](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/economic_geometry.py:468)
- **S2 이월:** 위 X7 비율 분모 계약과 반복 부분체결 회귀.
- **기존 이월 유지:** 08 스톱 바닥의 0.33은 S13/S15, 미반영 체결 수수료의 자본 경계는 S15 통합 검증 후보입니다. 이번 신규 차단에 추가하지 않습니다. [payoff.py:616](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/manage/payoff.py:616), [effect_store.py:9543](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:9543)

**S0 후보는 inspected scope에서 미발견**입니다. S03 변경 런타임·신규 비용/기하 모듈·ENTRY/ADD·예약 원장 연결에서 실주문·서명 추가, kill/허용심볼 우회, 신규 lookahead를 확인하지 못했습니다. 체결 트랜잭션의 kill/epoch 재검도 유지됩니다. [effect_store.py:8707](C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/infra/effect_store.py:8707)

직접 검증은 읽기 전용 순수 회귀 **256 passed**, 변경 Python **55개 AST 통과**, S03 `git diff --check` 통과 및 위 메모리 재현입니다. 전체 트랜잭션 회귀는 재실행하지 않았으며, 작성자 보고의 `6612 passed`는 제 실행 결과가 아닙니다. 파일 변경·운영 DB 접근·봇 가동은 없었습니다.

**PM-B S03 R4: dissent — 차단 최소 집합은 신규 S1 「포지션별 증거금 집계가 심볼 bracket 상한 검사까지 축소된 회귀」 1건입니다.**

END_OF_PMB_S03_R4
### Codex PM-B S03 R5 (교정 4차 후, dissent → 차단 2: 원가 바닥·타 예약)

대표님, **추가 확인된 S1 차단 최소 집합은 2건**입니다.

- **R4 원반례 해소:** `500+505=1005>1000`으로 거부, 상한 1010에서는 통과했습니다. 열린 포지션 집계는 06과 같은 SSOT입니다. [sizing.py:427](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:427)
- **S2 분모 계약 적합:** 조회 잔량 50에 `(10−7)/(10−5)=0.6`을 적용하여 유지분 30·가용 470입니다. 0.3 적용 시 485가 되는 회귀 단언도 실행했습니다. 현 호출은 모두 0이며 비영 계약은 단위검증 범위입니다. [sizing.py:161](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:161)

차단 최소 집합:

1. **S1 — `max(blended, …)` 오거부.** 부모 SHORT `5@102`, mark 100, ADD `5@100`, stop 101, 상한 1000: **06 전체 평가가 수량 5를 승인**하지만 체결 재검은 현재 노출 1000 대신 원가 1010으로 거부합니다. ENTRY에도 같은 현상이 있습니다. bracket 축에서 원가 바닥을 제거하고 mark 집계를 일치시켜야 합니다. [manage_execution.py:6548](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6548), [entry_execution.py:1379](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1379)

2. **S1 — 타 활성 예약 누락.** 같은 그룹 예약 500이 있는 상태에서 06 승인 `4.95`가 `@102`로 체결되면 **504.9+예약 500=1004.9>1000**인데 재검은 통과합니다. 후속 maker는 allocation 재검 없이 기록되므로 사전 06 검사만으로 이 비대칭을 정당화할 수 없습니다. 종료되는 자기 예약만 제외하고 타 활성 잔량은 유지해야 합니다. [entry_execution.py:1381](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1381), [entry_execution.py:2066](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:2066)

읽기 전용 계산 probe로 확인했습니다. 전체 pytest는 재실행하지 않았습니다.

PM-B S03 R5: dissent — bracket 원가 혼입과 타 활성 예약 누락, S1 2건 보완 필요.
END_OF_PMB_S03_R5
### Codex PM-B S03 R6 (교정 5차 후) — **sign**

대표님, **R5 차단 2건은 해소됐습니다.**

- **원가 바닥:** 부모 SHORT `5@102`, mark 100 + ADD `5@100` → `500+500=1000`, 상한 1000에서 통과합니다. 원가 합계 1010은 bracket 바닥으로 쓰지 않습니다. [manage_execution.py:6556](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/manage_execution.py:6556)
- **타 예약:** `500+4.95×102=1004.9>1000` → `entry_fill_allocation_unfit`으로 거부합니다. [entry_execution.py:1388](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/entry_execution.py:1388)
- **자기 예약 차이:** 06은 살아 있는 자기 예약까지 차감하므로 재평가가 더 엄격해지는 방향이며 **누수가 아닙니다**. 재검은 종결될 자기 예약을 체결 명목으로 치환하고 타 예약은 유지합니다. [sizing.py:465](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:465), [sizing.py:179](/C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/risk/sizing.py:179)
- **신규 S1 이상:** 이번 교정·관련 배선 범위에서 미발견입니다. 실제 함수 본문 메모리 검증 **21개 통과**했습니다. 전체 pytest는 재실행하지 않았습니다.

PM-B S03 R6: sign — R5 차단 2건 해소, 자기 예약 비대칭은 누수 방향이 아닙니다.
END_OF_PMB_S03_R6

---

## 2026-09-08 — S07 사전 지도: 상관 인지 공동 배분 (opus researcher, 읽기 전용 · HEAD `2b177f52` 기준, R4 인용 좌표 드리프트 정정 포함)

# S07 (상관 인지 공동 배분) 사전 지형도 — read-only 조사

**권위 확인:** `PHASE.md:21`(V2 rebuild 실행 중) → `01_flow_V3/PLAN.md:25-29`(S01·S02·S03·S04 완료 ✅, **S05 미착수**). S07 선행 = S03·S04·S05 이므로 **지금은 착수 전 사전 지형도만 유효**(`DESIGN_V2_REBUILD.md:266`).
**계약 원문:** §7 기회 배분 = `01_flow_V3/DESIGN_V2_REBUILD.md:158` · §11 S07 행 = `:266` · R4 §2-c 전문 = `01_flow_V3/06_risk/research.md:533-593`.
**참조선 드리프트(중요):** R4 가 인용한 좌표 중 `market_view.py:567`(`build_market_view`)만 현재도 정확하다. `opportunity_gate.py:367` 은 지금 outbox 점유 `continue` 줄이고 **유니버스 멤버십 판정은 `:380-390`**, 예산 판정은 `:410-429` 다. `arbiter.py:77` 은 빈 줄, 실제 랭킹은 `:88-104`, heat 차감 루프는 `:176-201` 이다(S03 편집으로 밀림). 다른 작업자가 `P/replay/**`·`P/learn/**`·`P/app/bootstrap.py` 를 편집 중이라 해당 3경로의 행번호는 유동으로 취급한다.

---

## 1. 현 체인: 관찰 유니버스(5) → 실행 배분

| # | 단계 | file:line | 소비 입력 | 산출 |
|---|---|---|---|---|
| 1 | 심볼 5 선언 | `P/infra/config.py:14-21` (`CORE_SYMBOLS` BTC/ETH/SOL/XRP/BNB, DOGE 제외) | — | `config.symbols` |
| 2 | 심볼별 스냅샷 추출 | `P/app/scan.py:1205-1211` `build_market_view_input(snapshot)` | closed-bar H1 수익률(1·4봉)·GK 변동성·H1/H4 EMA 구조·taker delta ratio (`P/observe/market_view.py:148-193`) | `MarketViewInput` |
| 3 | BTC 편향 + RS 순위 | `P/observe/market_view.py:486-532` (`relative_strength`: `(own_ret−anchor_ret)/gk_vol`, 두 지평 평균 프랙셔널 랭크, **전 지평 참여 심볼만** `:513-524`) · `resolve_bias`(H1∧H4 EMA20/50 순서+기울기, regime·taker 부호 교차확인, 모듈 주석 `:15-19`) | 2 의 결과 | `MarketView(btc_bias, rs_rank, long_symbols, short_symbols, selection_active, rs_inputs)` |
| 4 | **3심볼 선별 규칙** | `P/observe/market_view.py:598-610` — up=앵커+최강, down=앵커+최약, neutral=양쪽(표 `:576-591`) | 3 | 멤버십 집합 |
| 5 | 발행 seam | `P/app/scan.py:1012-1022` (`holder.next_revision()`→`publish`) · 홀더 `P/observe/market_view.py:735-776` · 조립 `P/app/bootstrap.py:1124,1130,1410` | — | 프로세스 1개 최신 view |
| 6 | 관측 원장 기록 | `P/app/scan.py:1938-1939` → `observation_snapshots.market_view_json` (`P/infra/observation_snapshots.py:197-219,258`) | — | durable(틱마다 전 심볼 행) |
| 7 | 게이트 진입 | `P/app/opportunity_gate.py:258-355`: portfolio 조회→`project_heat`(`P/risk/heat.py:62-113`)→READY outbox 점유/heat 차감(`:306-329`, `_deduct_outstanding_heat:703-746`)→`_resolve_market_view`(`:512-552`, **fail-open**: 미발행·stale·inactive 면 규칙 해제)→`_base_side_exposure`(`:611-643`) | 열린 포지션 risk_cash + 활성 예약 risk_cash(`_ACTIVE_RESERVATIONS:91-98`), equity | 배치 1회 해석된 view + `SideExposure` |
| 8 | **V-3 멤버십 배제** | `P/app/opportunity_gate.py:380-390` (`view.allows`) — 조립 **전**에 `continue` | 4, 후보 심볼·side | `market_view:not_selected` defer |
| 9 | 후보 조립 | `P/app/opportunity_gate.py:748-861`: `book_ticker`+`depth`→`build_execution_feasibility`→`calibration.lookup`(edge)→`build_risk_budgeted_candidate`, cluster=`portfolio.correlation_clusters` | 호가·깊이(capacity)·edge·hazard limits·allocation_frac | `OpportunityCandidate`(+`risk_per_unit_quote`) |
| 10 | **V-4 고정 2R/2R/3R** | `P/app/opportunity_gate.py:410-429` → `exposure_budget_breach`(`P/observe/market_view.py:685-729`), 단위 = `side_exposure`(`:644-682`), unit = `max(style_base_r)`(`opportunity_gate.py:221-227`, bootstrap `:1416`) | 7 의 SideExposure + 후보 provisional_risk_cash | `market_view:exposure_budget` defer |
| 11 | 중재(LCB 순 heat 차감) | `P/scenario/arbiter.py:88-104`(랭킹 = `−net_lcb_after_execution_cost`, `−net_r_mean`, `−capacity`, id) · `:176-201`(같은 thesis·side_conflict·cluster/portfolio 현금·pool claim 순차 차감) | heat_budget, 후보들 | `selected_scenario_ids` |
| 12 | 06 승인 | `P/risk/engine.py:145-…`(`solve_economic_geometry`), 동일심볼 중복 `:262,275` `symbol_position_exists` | 최신 portfolio·bracket·kill | `ApprovedOrder`/`RiskApproval` |
| 13 | 예약 원자 검사 | `P/infra/effect_store.py:4105-4169` (`prepare`: group cap · **기존 예약 cap 최솟값 재적용** `:4126-4131,:4152-4168`) | 예약 원장 | reservation |
| 14 | 체결 시 재검(S03) | `P/app/entry_execution.py:1351-1426` — `active_symbol_exposure`(`P/risk/sizing.py:147-182`), `available_margin_at_fill`(`:185-…`), 블렌드 청산가·안전 레버리지 | portfolio·bracket·체결가·수량 | 통과/`entry_fill_allocation_*` |
| 15 | ADD 레인 | `P/app/manage_execution.py:6554-6565`(같은 `active_symbol_exposure`) — **market_view 선택·노출예산 미적용**(임포트는 `:247-251` 구조방향 3개뿐) | — | 08→06→07 |

**비대칭 사실 2건(S07 설계 입력):** ①4·10 의 규칙은 **ENTRY watch 레인에만** 걸리고 ADD(08)는 통과한다(15). ②상관 인지의 유일한 현존 기관은 `correlation_cluster` 인데 **전 심볼 단일 상수** `"crypto-majors"`(`P/app/bootstrap.py:178,323-324` — 주석 `:174-175` "measured per-symbol correlation map in a follow-up slice") → 클러스터 heat 는 사실상 포트 전체 캡이다.

---

## 2. R4 §2-c 항목 5 가 교체하라는 두 규칙 + 소비자 전수

| 교체 대상 | 정의 위치 | 배선 | 소비자(깨지는 지점) |
|---|---|---|---|
| **BTC/RS 사전 3심볼 배제** | `P/observe/market_view.py:598-610`(+`allows`) | 생산 `P/app/scan.py:1012-1022`, 소비 `P/app/opportunity_gate.py:380-390` | ① 게이트 로그·래치 `:457-474,554-577` ② 관측 원장 컬럼 `P/infra/observation_snapshots.py:258` ③ Desk `scripts/ops/desk_data.py:6861-6940`(`market_view_payload`/`market_view_for_symbol`), `scripts/ops/crypto_desk.py:1728-1730,1910` ④ 일일 리포트 절 `scripts/analysis/daily_self_review.py:958-1011,2128-2151`(임계 `MARKET_VIEW_ACTIVE_FLOOR=0.5` `:120,130`) ⑤ watch 처분 census(defer code 저장) ⑥ 테스트 = §6 |
| **고정 2R/2R/3R 예산** | 상수 `P/observe/market_view.py:115-132`, 판정 `:685-729`, 단위 `:644-682` | 다이얼 등록 `P/infra/config.py:298-302,518-519`, 주입 `P/app/bootstrap.py:1416-1420`, 판정 `P/app/opportunity_gate.py:410-429` | ① Desk 재구현 사본 `scripts/ops/desk_data.py:7037-7069`(`exposure_from_claims`)·`:7072-7155`(`exposure_budget_payload`, 다이얼 재조회 `:7145-7146`) ② Desk 라우트 계약 `tests/test_desk_route_contract.py:83,649` ③ 일일 리포트 defer census `daily_self_review.py:879-880` ④ 테스트 = §6 |

> 두 규칙 모두 **사이즈를 줄이지 않는 멤버십 판정**이다(`market_view.py:699-700`, `opportunity_gate.py:197-201`). R4 가 요구하는 조건부 분포 입력형 배분은 "멤버십 → 연속 배분"으로 **판정의 종류 자체를 바꾸므로**, 위 소비자들이 읽는 `defer code 2종`·`long_symbols/short_symbols`·`max_side_r/max_gross_r` 계약이 전부 재배선 대상이다(§3-O① 생산자만 바꾸면 미완).

---

## 3. 공분산 추정에 쓸 동기 손익 데이터

| 자산 | 위치 | 판정 | 근거 |
|---|---|---|---|
| 심볼별 mark 시계열(틱 동기) | `observation_snapshots(symbol, observed_at, captured_at, mark_price, tick_as_of)` `P/infra/observation_snapshots.py:197-219,244-258`; PIT 조회 `:390-414`(`captured_at ≤ until`) | **DONE(원자재)** | 5심볼 × 스캔 틱(~30~45s)마다 1행, `tick_as_of` 로 같은 틱 묶임 |
| 심볼별 정규화 수익·변동성(이미 계산됨) | `MarketView.rs_inputs` = `_rs_inputs_payload` `P/observe/market_view.py:535-564`(심볼별 `returns{1,4}`·`gk_vol`·`h1_close_time`, 제외 심볼도 기록) → `market_view_json` 에 durable | **DONE** — 정렬된 H1 close_time 좌표까지 실려 있어 공분산 입력으로 바로 쓸 수 있다 |
| 보존기간 | 스캔 레인 retention prune `P/app/scan.py:1850,1945`(주석 "3-day retention" `:345,392`) | **제약** | 3일 창 → 장기 공분산은 리플레이 아카이브로 추정해야 함 |
| 체결·수수료·펀딩 | 리포트 `TradeRecord`(`P/replay/report.py:348-372` net_pnl·net_r·fees·funding), 펀딩 정산 시계열 `_read_funding_settlements:1247-1261`, 계좌 `shadow_account_state`(`P/risk/portfolio_reducer.py:286,406`) | **PARTIAL** | 계좌는 **singleton 덮어쓰기**라 자기자본 시계열이 없다; 리포트가 실현 곡선을 재구성(`CapitalSimulation.curve` `:506-524`) |
| 포지션 내 편차 | `P/learn/excursion_stats.py:1-40`(mfe_r·mae_r·peak_giveback_r·time_to_peak, 셀 단위 수축) | **MISSING(교차심볼용)** | 포지션당 스칼라이고 **공통 시계 벡터가 아니다**(모듈 자체가 "보유 중 관측"만 저장) |
| 상관·공분산 추정기 | grep `covarian\|ledoit\|shrinkage\|pearson\|corr_matrix` 전수 | **MISSING(공분산)** / **PARTIAL(부품)** | 존재하는 것 = 2변량 Pearson+베타+lag `P/observe/macro_relation.py:130-195`(매크로↔심볼 전용) · Bühlmann 신뢰도 수축 `P/learn/calibration.py:197-284`(스칼라 k=EPV/VHM) · `P/learn/effective_n.py`. **행렬·PSD 투영·Ledoit-Wolf 는 0건** |
| 상관 클러스터 | `P/app/bootstrap.py:323-324` 상수 1개 | **MISSING(측정치)** | 위 §1 비대칭 ② |

---

## 4. 승인 결속: R4 가 요구한 5요소 대비 현황

| R4 요소 | 현 상태 | file:line |
|---|---|---|
| portfolio version | **있음** | `P/execute/models.py:78,275,460`; 생산 `P/risk/engine.py:416,437`·`P/risk/management.py:497,556`; 스냅샷 일치 검사 `P/risk/models.py:676` |
| distribution digest | **부분 대체물만** — 기하 지문 `geometry.digest()`(`P/risk/economic_geometry.py:537-563`) → `RiskApproval.geometry_digest`(`P/risk/models.py:841`), edge/feasibility digest(`P/execute/models.py:273-274`). **분포(μ,Σ,수축 k)의 digest 는 없음** | — |
| allocation version | **없음** — grep `allocation_version` 0건 | — |
| quantity vector(복수 다리 동시) | **없음** — 승인은 레그 1개 수량 스칼라(`EconomicGeometry.quantity` `:353`), 배치 동시 승인 개념 없음 | — |
| partial-fill conditions | **부분** — 예약 잔량 전이(`residual_*`, `PARTIALLY_CONSUMED`) `P/infra/effect_store.py:4114,4141-4146`, 체결 재검 `P/app/entry_execution.py:1388-1400`. **"헤지 한쪽만 체결" 같은 짝 조건은 없음**(짝 개념 자체가 부재) | — |
| 예약 cap 재적용(R4 개정 대상) | 있음 — `prepare` 가 기존 예약 cap 최솟값을 다시 적용 | `P/infra/effect_store.py:4126-4131,4152-4168` |

---

## 5. 리플레이 훅(S04 위) — 공유 자본 A/B 가능성

| 항목 | 현황 | file:line |
|---|---|---|
| 다심볼 1시계·1자본·1 reservation·1 kill | **완비** | `P/replay/driver.py:606-617`(계약 문장), `load_universe`/교집합 축 `P/replay/universe.py:116-233,235-257`, `_refuse_uncovered_symbols` `driver.py:1218-1243` |
| 심볼 열거 순서 불변성 | 정렬 정규화 + digest | `driver.py:669-678,1206-1215`; PLAN 실측 "3심볼 정/역 byte-identical" `PLAN.md:28` |
| 정책 파라미터 seam | **부분** — `run_replay(config=…)` 로 `numeric_tuning` 주입 가능하고 `config.digest` 가 run identity 에 들어감 → `market_view.max_side_r/max_gross_r` A/B 는 **지금도 가능**. 그러나 **3심볼 선별 규칙엔 다이얼이 없다**(off 스위치는 `market_view_reader=None` 뿐, bootstrap 은 항상 홀더 주입 `P/app/bootstrap.py:1124,1410`) → 정책 A/B 는 코드 seam 신설 필요 | — |
| 배치 비교기 | **전략별**만 비교(정책축 없음) | `P/replay/batch.py:299-358` |
| 리포트 필드(현재) | 심볼별 성과 `by_symbol` `P/replay/report.py:1462,1670`, 자본곡선·MDD `:492-524`, 깔때기 `:550-562`, 거래행 `:348-372` | — |
| **추가 필요 필드(제안)** | ① 틱별 방향/총 노출 R 시계열 + 최대 동시 포지션 ② defer 사유 census(`market_view:not_selected`/`exposure_budget`/`arbiter_deferred`) — 현재 리포트에 grep 0건 ③ 배제된 후보의 반사실 성적(선별이 죽인 기회) ④ 공동 배분 판정 근거(사용된 Σ̂·수축량·정책/allocation 버전) ⑤ 부분체결·취소로 끝난 짝 상태 | — |

---

## 6. 현 거동을 잠그는 테스트(교체 시 깨질 것)

| 파일 | 3심볼 선별 잠금 | 고정 예산 잠금 |
|---|---|---|
| `T/observe/test_market_view.py` | `:275 neutral…anchor_plus_extreme` · `:290 up_bias_admits_longs_only` · `:300 down_bias…weakest` · `:311,:322 selection inactive` · `:330 allows_rejects_unknown_side` · `:336 digest/payload` · `:572,:601 rs_inputs 기록` | `:441 side_exposure_counts_unit_trades` · `:457 three_unit_trades…two_r_ceiling` · `:467,:472 거부` · `:478 budget_admits/blocks` · `:492 gross_overflow` · `:504 unreadable=breach` · `:513 short_offsets_long_book` |
| `T/scenario/test_arbiter_universe.py`(게이트 통합 — 계획서가 지목한 `T/app/test_opportunity_gate.py` 아님) | `:211 deferred_before_priced` · `:239 wrong_side` · `:254 neutral_pair` · `:279,:286,:300,:314,:326,:337 fail-open 5종` · `:347 never_overrides_arbiter` · `:551,:580 로그 래치` | `:413 fits_admitted` · `:427 side_ceiling` · `:445 opposite_side` · `:464 active_reservations_charged` · `:496 no-stop skip` · `:509 unreadable→release` · `:518 selection_first_then_budget` |
| `T/app/test_opportunity_gate.py` | 선별 assertion 없음 | 공유 heat 축만: `:202 two_symbols_contend_for_one_shared_heat_budget` · `:263 shared_cluster_budget` · `:363 allocation_frac` · `:421 outstanding_heat_deducted` · `:568 drifted_intent_claims_heat`(다수 stub arbiter 가 `heat_budget` 폐기 `:61-62`) |
| `T/scenario/test_edge_arbiter.py` | — | `:196 cluster_heat_cap` · `:232 select_set` · `:312 one_arbiter_unit` · `:343,:358 unknown heat` |
| `T/risk/test_r4_tier_sizing.py` | — | `:166 heat_budget_is_cash_based` · `:185 unregistered_cluster_fail_closed` |
| `T/risk/test_portfolio_reducer.py` | 23 테스트, 선별·예산 assertion **0건**(grep) | — |
| 외곽 소비자 | `tests/test_daily_self_review.py:551,563-569,588-602,934-947` (defer 코드·`selection_active_rate` 임계) · `tests/test_crypto_desk.py:2928-2998,3038-3059` · `tests/test_desk_route_contract.py:82-83,107,649` | 동일 |
| 미확인 | `T/risk/test_heat*.py` 는 **파일 없음**(glob 0건) — heat 테스트는 `test_r4_tier_sizing.py`·`test_engine.py` 에 산재 | — |

---

## 7. 권장 최소 쓰기 집합 · 경계 · A+ 기준

**쓰기 집합(제안, 6+2):**

| 파일 | 변경 성격 |
|---|---|
| `P/risk/` 신규 1파일(예: `joint_allocation.py`) | 순수 함수 — Σ̂ 추정(수축·PSD)·제약 하 배분 벡터·배분 버전/분포 digest 생산. 06 소유(01 은 06 을 import 못 함, `T/observe/test_architecture.py`) |
| `P/observe/market_view.py` | 3심볼 선별을 **조건부 분포 입력**(bias·RS 를 μ 조정항으로)으로 강등, `long_symbols/short_symbols` 는 소비자 호환 위해 유지 여부 판정 |
| `P/app/opportunity_gate.py` | `:380-390` 멤버십 배제 → 배분 입력화, `:410-429` 고정 R 상한 → 공동 배분 판정 |
| `P/scenario/arbiter.py` | `:176-201` 순차 heat 차감에 상관 항 결합(랭킹 SSOT 유지) |
| `P/app/bootstrap.py` | 배분 정책·Σ̂ 소스 주입(**다른 작업자와 직렬** — `DESIGN:234` 계약) |
| `P/replay/report.py`(+`driver.py`) | §5 추가 필드 |
| `scripts/ops/desk_data.py`·`scripts/analysis/daily_self_review.py` | 소비자 재배선(생산자만 바꾸면 미완, §3-O①) |

**손대지 않는 경계:** `P/execute/**`(섀도우 집행·보호주문) · `P/infra/kill.py` · transport/clock(`P/observe/sources/**`, `P/replay/clock.py`, `P/replay/transport.py`) · 신규 주문 경로 0 · 심볼 5 고정(`P/infra/config.py:14`) · mutation 단일경로(`(05|08)→06→07`, 위험감소 `08→07`) · 승인 수량 불증가 · PIT(`available_at`) 규약.

**A+ 기준(검증 가능):**
1. 동일 유니버스·동일 시드에서 **정책 A(현행 3심볼+2R/2R/3R) vs 정책 B(공동 배분)** 를 같은 공유 자본으로 재생해 두 리포트가 산출되고, 심볼 **열거 순서를 뒤집어도 각 정책의 경제 결과가 byte-identical**(S04 가 확립한 불변식 `PLAN.md:28` 를 정책축에서 재현).
2. Σ̂ 추정이 **PSD 이고 수축량·n_eff·데이터 창이 리포트/원장에 기록**되며, 동일 상관 ρ 인 5기회 합성 입력에서 배분이 이론값 `1/(1+4ρ)`(R4 `research.md:563-569`) 오차 이내로 수렴하는 단위 테스트 통과.
3. 승인에 **allocation_version + distribution digest** 가 실려 `ApprovedOrder` digest 검증(`P/execute/models.py:429-475`)을 통과하고, **부분체결·취소·짝 한쪽만 체결** 시나리오에서 공동 위험이 재평가돼 남은 다리가 자동 승인되지 않음을 실증하는 테스트 ≥3건.
4. 배제/축소된 후보가 **사유와 함께 durable 기록**되고 Desk·일일 리포트가 옛 코드(`market_view:not_selected` 등) 대신 새 사유를 읽는다 — 죽은 소스 참조 grep 0.
5. 회귀 전량(`tests/auto_trade` + `test_crypto_desk.py` + `test_daily_self_review.py`) green + `scripts/diagnostics/safety_invariant_check.py` PASS, 그리고 **ADD 레인(§1-15)의 공동 배분 적용 여부가 명시적으로 판정·기록**된다(현재 비대칭을 침묵으로 넘기지 않음).

**남은 미확인:** ①S05 미완이라 S07 선행조건 미충족(착수 시점 판단은 lead 몫) ②`P/learn/watch_disposition.py` 의 defer 코드 저장 경로는 테스트·리포트 측 증거로만 확인했고 소스 직접 확인 미실시 ③리플레이 아카이브(5년 4심볼)로 Σ̂ 를 추정할 때의 커버리지·BNB 부재 영향 미확인.

END_OF_S07_PREMAP

> **[2026-09-08 구현 후 판정]** 위 3건 처리 = `pipeline/results/session_20260908_s07_joint_allocation.md` §①.
> ①해소(S05 = `8a510ab6`) ②해소 — `code` 는 임의 문자열이라 census 배관은 **코드 무관**이고, 하드결합은
> 표시 라벨과 리포트 리터럴 비교 2곳뿐이었다(둘 다 재배선) ③부분 해소 — 리플레이는 **자기 run store 의
> 관측 평면**에서 Σ̂ 를 추정하므로(같은 `_ObservationCovarianceSource` 를 `build_runtime` 이 주입) 아카이브
> 커버리지 문제는 발생하지 않는다. **BNB 부재는 실재**(데이터셋 없음) → 5심볼 공동 Σ̂ 의 리플레이 재현
> 불가, 라이브는 영향 없음.

## 2026-09-13 — 진입 게이트 스케일러 판정표 (포인터)

06 리스크 레인의 진입 차단 게이트(`risk/engine.py`·`risk/sizing.py`·`risk/management.py`·`infra/kill.py`)
행은 **진입 레인 전 구간과 한 표로** 유지한다(층별 분산 시 같은 임계의 3소비자 비대칭을 못 본다):
[`01_flow_V3/05_entry/research.md` §2026-09-13 진입 게이트 인벤토리 → 스케일러 판정표 (G1)](../05_entry/research.md).
요지 = 06 의 hard-block 은 대부분 **안전 불변식(kill·리스크 캡·증거금·청산거리·거래소 제약)이라 제외**
이고, 전환 판정 대상은 `size_below_economic_floor`(`risk/sizing.py:644-650`)·`hazard_shrunk_to_dust`
(`:608`)·`entry_region_verdict` 3소비자뿐이다. hazard 다이얼(`risk/hazard_sizing_policy.py`)은 이미 연속이며
PRINCIPLES §3-O④ 의 잔재는 다이얼이 아니라 **다이얼의 착지점(경제 바닥)**에 있다.
