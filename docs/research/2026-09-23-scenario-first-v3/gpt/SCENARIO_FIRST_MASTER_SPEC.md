> ⚠️ **2026-09-23 흡수 표기(lead)**: §0~§19 설계 의도는 루트 `STRATEGY.md` v3에 **생성형**으로 흡수됐고(§11 관문형 A/B는 기각, D-13), §20~§31의 Rust fast_ab·A_pullback parity 작업은 **중단**(D-20, 지도 parity만 유지). 판정 원문 = `docs/research/2026-09-23-scenario-first-v3/05_weekend_gpt_artifacts.md`. 정본 권위 없음(역사 참조). 2026-09-23 대표님 승인으로 이 폴더(`docs/research/2026-09-23-scenario-first-v3/gpt/`)로 이동.

# SCENARIO-FIRST MASTER SPEC — Claude/Codex 공통 구현 정본 후보

> 목적: “새 전략 하나”가 아니라 크립토봇의 판단 순서를 **전략-first → 시장해석/시나리오-first**로 바꾸려는 의도를 고정한다.
> 기존 ARCHITECTURE.md / STRATEGY.md / AGENTS.md의 안전·회계·PIT 계약은 폐기하지 않는다.
> 충돌 시 기존 안전/회계/PIT 계약이 우선하며, 본 문서는 새 판단 계층과 A/B 실험 설계를 제안한다.
> 1차 비교 심볼: BTC / ETH / SOL / XRP. BNB는 이후 일반화 검증 후보.
> 현재 목표는 replay + shadow 비교이며 mainnet 실발주/서명 capability를 추가하지 않는다.

## 0. Claude에게 먼저 말하고 싶은 핵심

내가 원하는 것은 “전략을 더 많이 만들자”가 아니다.

기존:
시장 데이터 → 각 전략 detector → 후보 전략 → risk → execution → position management

새 방식:
시장 데이터 → 시장 사실(Facts) → 시장 해석(Interpretation) → 복수 Living Scenarios
→ Scenario에 맞는 기존 전략/플레이북 선택 → 증거 단계별 진입 → risk/capital
→ execution → position management → 새 데이터로 Scenario 재평가

**전략이 시장을 해석하는 것이 아니라, 시장을 먼저 해석한 뒤 전략을 실행 도구로 고른다.**
## 1. 왜 필요한가

줄이고 싶은 대표 실패:
1. 상승 추세 끝에서 major resistance 바로 아래 “상승추세 + 눌림”만 보고 마지막 LONG.
2. 하락 추세 끝에서 major support 바로 위 “하락추세 + 반등”만 보고 마지막 SHORT.

방향만 맞는 것으로 부족하다. 최소 상태:
- Trend State
- Trend Location
- Trend Health
- Trend Maturity
- Transition Hazard
- Room to Structure

예: 4H/1H 상승이 사실이어도 Maturity=EXHAUSTION, 저항 0.4%, spot flow 약화,
OI/funding crowding, failed extension이면 신규 LONG 허용과는 별개다.

## 2. 네 계층을 분리한다

### Observation / Facts
price/OHLCV/trades, confirmed structure, support/resistance/ray/profile,
OI/funding/basis, liquidation, spot/perp flow, CVD/OFI, L2,
options/expiry/IV/skew/OI, macro/event, cross-asset/venue.

Provenance:
A_DIRECT / B_RECONSTRUCTED / C_MODELLED / D_ESTIMATED.
추정값을 직접 관측 사실처럼 취급하지 않는다.

### Interpretation
direction, trend_strength, trend_health, trend_maturity, transition_hazard,
long_room, short_room, supporting/conflicting evidence, data_coverage.
Interpretation 자체는 주문이 아니다.
### Living Scenario
Interpretation으로부터 복수 경쟁 경로를 동시에 유지한다.

예:
- A: support sweep → reclaim → rebound LONG
- B: support acceptance break → continuation SHORT
- C: support hold but no impulse → RANGE/WAIT

Scenario 최소 필드:
scenario_id, symbol, side, kind, status, thesis,
supporting_evidence, conflicting_evidence, evidence_score,
calibrated_probability(optional), entry_stages, invalidation, targets,
compatible strategy families, expiry/transition conditions.

### Strategy Matching
Scenario가 먼저 만들어진 뒤 기존 전략을 고른다.
현재 저장소의 FamilyId를 재사용:
- trend_resume
- breakout_acceptance
- failed_auction_reclaim
- value_reversion
- crowding_fade

새 엔진은 기존 detector/materializer/risk/execution/position 의미론을 최대한 재사용한다.

## 3. 1차/2차/3차 진입

가격 물타기가 아니라 증거 단계:
SCOUT → CONFIRMATION → CONVICTION.

예: 하락 끝물 LONG reversal:
1차 support sweep+reclaim.
2차 15m higher-low + spot/CVD recovery + OI stabilization.
3차 1H structure break + retest hold.

증거가 증가할 때 자본을 늘린다. 가격이 불리해졌다는 이유만으로 추가하지 않는다.
allocation 숫자는 실험/정책 파라미터이며 최적값으로 가정하지 않는다.
## 4. 확률 원칙

초기 구현에서 임의의 “LONG 72%”를 출력하지 않는다.
먼저 evidence_score를 저장한다.
Historical replay / untouched OOS / shadow에서 score bucket별 실제 결과를 측정하고
calibration을 통과한 경우에만 calibrated_probability로 승격한다.
score 0.8은 80% 확률이 아니다.

Forecast 후보:
Direction / Continuation / Transition Hazard / Path / Volatility /
Breakout-Failure / Tail-Liquidation Cascade / Execution Quality.
Forecast는 Scenario context이며 risk/execution을 우회할 수 없다.

## 5. 구조 분석 원칙

구조 판단에서 다음 shortcut 금지:
major_support=min(last_60_bars), macro_ray=pivots(last_60_bars),
market_structure=last_12_bars.

RSI14/ATR14처럼 지표 정의 자체가 N-period인 것은 별개다.
구조는 elapsed time + adaptive pivot + volatility + reaction magnitude
+ temporal span + cross-TF context로 본다.

Context Pyramid 기본 탐색범위:
1m: 1~6h / 24h / 3d / 1~2w
5m: 6~24h / 3d / 2w / 1~3mo
15m: 1~3d / 1~2w / 1~3mo / ~6mo
30m: 3~7d / ~1mo / ~3mo / 6~12mo
1h: 3~7d / ~1mo / 3~6mo / ~1y
4h: 2~4w / ~3mo / ~1y / 2~3y
1d: ~3mo / ~1y / ~3y / full.

Ray는 meaningful pivot pair, 지지저항은 Zone+strength+age+reaction lineage,
Fibonacci는 confirmed structural swing pair에서만 생성한다.
## 6. 데이터별 시간 의미

모든 데이터에 최근 1시간 변화율 하나를 적용하지 않는다.

Price: 1m/5m/15m/30m/1h/4h/12h/24h/3d/7d/30d.
OI: 5m/15m/1h/4h/24h + 7d/30d percentile.
Funding: latest/previous/8h cumulative/24h/3d percentile/30d z.
Liquidation: 1m/5m/15m/1h + 24h/7d baseline percentile.
CVD/OFI: 1m/5m/15m/1h/4h + slope/acceleration/divergence.
Options: 15m/1h/4h/1d + expiry/strike/term structure.

## 7. 무료 데이터 중심

코어 런타임은 유료 API 없이도 동작해야 한다.
공개 후보: Binance, Kraken, Deribit, Binance Options,
BLS/Fed/BEA, Congress.gov, SEC/CFTC.

유료 청산맵은 필수가 아니다.
공개 forced-liquidation + OI + funding/basis + perp/spot flow +
structure + volume profile + orderbook liquidity로
LiquidationPressureMap을 만들되 D_ESTIMATED로 표시한다.

## 8. Clock-driven + Event-driven

continuous: trades/L2/liquidation.
1m~5m: micro/execution.
15m: setup.
30m: tactical path.
1h: direction/transition.
4h: regime/strategic bias.
1d: macro structure.

vol shock, OI shock, liquidation spike, structure break, failed breakout,
liquidity vacuum, venue divergence, macro release는 즉시 dirty re-evaluation한다.
## 9. Runtime / Data Architecture

Public WS/REST → Rust ingest → EventEnvelope → Delta → Dirty Feature DAG
→ Asset Digital Twin → Interpretation → Living Scenarios → Strategy Match
→ Risk/Capital → Execution.

역할:
- Rust: canonical live/replay decision semantics
- Rust SoA/ring buffer: hot state
- Arrow: columnar interchange
- DataFusion: Rust feature/query
- Parquet+ZSTD: warm historical storage
- DuckDB: research/audit
- SQLite WAL: mutable state/checkpoints/traces
- Python/Polars/PyArrow: research/model development

정상 운용은 FULL recompute가 아니라 delta/dirty propagation.

## 10. 실행 안전선

Scenario가 LONG이라고 바로 주문하지 않는다.

Scenario → StrategyOpinion → ScenarioCandidate → EntryIntent →
RiskApproval → OrderIntent → ShadowExecution → PositionState.

향후 maker-first/order-book-aware execution:
spread, microprice, L2 depth, imbalance, queue estimate,
fill probability, adverse selection, alpha decay, partial fill, cancel/replace.

현재 저장소에는 mainnet submit/signing을 추가하지 않는다.

## 11. A/B 비교 목적

기존 Claude 시스템을 폐기하는 것이 아니다.
같은 데이터에 두 전체 파이프라인을 태워 실제로 어느 쪽이 나은지 반증한다.

Arm A = Claude baseline V3 full pipeline.
Arm B = 동일 V3 + Scenario Intelligence admission layer.

Arm B에서 Scenario 외 의미론을 몰래 바꾸면 비교 무효다.
### 11.1 실험 심볼과 자본

1차: BTCUSDT / ETHUSDT / SOLUSDT / XRPUSDT.
BNB는 이후 일반화 검증.

Experiment A — symbol-isolated:
각 심볼, 각 Arm $10,000.
자본 경쟁을 제거하고 순수 판단/전략 선택 차이를 측정.

Experiment B — pooled:
4심볼 공유 $40,000.
동시 후보, shared capital, portfolio heat, 포지션 경쟁까지 측정.

두 Arm에 동일해야 하는 것:
historical stream, evaluation window, warmup, seed equity,
fee, fill/slippage model, risk policy, strategy roster/version,
position management, random seed, replay harness.

## 12. 평가 지표

terminal equity/return, CAGR, MDD, PF, expectancy, payoff,
tail loss, exposure, turnover, fees/slippage, trades,
holding time, capital efficiency.

Scenario-first 특화:
last-long avoidance, bottom-short avoidance,
good-trade false rejection, transition lead/lag,
evidence-score calibration, scenario survival/invalidation,
stage-1/2/3 marginal contribution, strategy-family attribution.

## 13. 거래 단위 복기

한 거래를 열면:
4심볼 당시 state → Facts → Interpretation → competing scenarios →
candidate strategies → selected/rejected+reason → stage1/2/3 →
adds/reductions → risk → fills → exit → PnL.

Arm A/B divergence를 자동 추출한다.
Arm B가 좋은 거래를 괜히 막은 경우도 동일하게 추출한다.
## 14. 현재 구현 상태

Scenario branch:
feature/scenario-intelligence-v1

Worktree:
C:\Users\ddolm\orca\crypto-scenario-v1

Baseline measurement worktree:
C:\Users\ddolm\orca\crypto-baseline-ab

신규 핵심:
00_auto_trade/src/auto_trade/scenario_intelligence/
- models.py
- config.py
- adapter.py
- engine.py

현재 vertical slice:
SymbolSnapshot+LevelBook → ScenarioFacts,
macro/local trend, flow, support/resistance room,
reversal pressure, funding/crowding,
TrendDirection/Maturity/Health/TransitionHazard,
LivingScenario, FamilyId gate, scenario trace.

초기 threshold는 검증 완료값이 아니다.
확률은 아직 출력하지 않고 evidence_score만 출력한다.

## 15. A/B 하니스에서 이미 확인/수정한 것

- replay seed equity 명시 seam.
- 단일심볼 기본 $10k, pooled $40k.
- replay source digest가 research 폴더만 해시하던 버그를 수정:
  auto_trade 전체를 해시해야 Arm A/B 코드 차이가 run identity에 반영된다.
- historical openInterestHist를 기존 metrics.sum_open_interest 5m archive에서
  B_RECONSTRUCTED로 재구성.
- A/B transport 변경은 양쪽 동일 적용.
- 현재 전략 요구량 최대치: 1H 1,440봉 / 4H 360봉 ≈ 60일.
  따라서 공식 A/B 기본 warmup은 60일.
- warmup은 입력 history이며 성과 평가창에 포함하지 않는다.
- Scenario trace는 실제 replay smoke에서 4심볼×2좌표 저장 확인.
## 16. 현재 미해결 병목 — Claude가 반드시 같이 봐야 함

60일 warmup + 5m direct full-runtime smoke는 정상 종료했다.
그러나 첫 평가 좌표들에서 scan-disposition/observation snapshot이 0건이었고,
capture completeness 원장은 BTC/ETH/SOL/XRP 모두 frame_unavailable로 기록했다.

확인된 것:
- SQLite write lock 문제가 아님.
- capture expectation은 심볼당 38 cells로 정상 생성.
- OI history endpoint 결손은 복원 완료.
- 60일 warmup 자체는 정상 적용.
- 실패 위치는 SymbolSnapshot/프레임 생성 또는 그 직전 required-field,
  watermark/freshness/source-availability gate로 좁혀짐.

따라서 장기 full replay를 억지로 시작하면 안 된다.

다음 디버깅 순서:
1. _scan_symbol_sync가 frame 생성 전/중 어떤 예외를 내는지 직접 노출.
2. required source별 raw payload / available_at / freshness 검사.
3. SymbolSnapshotBuilder.capture() fail reason을 심볼별 저장.
4. historical transport에서 live-only 필드를 필수로 요구하는지 확인.
5. frame 생성 후 scan_disposition 38 cells/symbol/tick가 채워지는지 확인.
6. Arm B scenario trace와 Arm A denominator가 동일 tick grid인지 확인.
7. 그 뒤에만 장기 A/B 실행.
## 17. Claude에게 원하는 검토

이 설계를 그대로 수용하라는 뜻이 아니다.
Claude가 기존 V3 전체 구조를 더 잘 알고 있으므로 비판적으로 검토해 달라.

- Scenario-first 책임 경계가 기존 HypothesisSet/ScenarioCandidate와 중복되는가?
- 새 패키지가 필요한가, 기존 state/hypothesis 계층을 승격하는 편이 나은가?
- 기존 19개 전략 FamilyId 매칭이 경제적 의미상 맞는가?
- Interpretation이 detector보다 앞에 있어야 하는 부분과 뒤에 있어야 하는 부분은?
- 기존 risk/position semantics를 보존하며 증거단계 진입을 어떻게 넣을 것인가?
- replay frame_unavailable의 실제 원인은 무엇인가?
- Python vertical slice 중 Rust canonical runtime으로 옮길 경계는 어디인가?
- 과도한 gate로 거래를 죽이지 않도록 어떤 ablation을 해야 하는가?

## 18. 구현 완료 조건

1. 동일 historical inputs에서 Arm A/B 모두 frame completeness 정상.
2. Arm A/B source/config/data/run identity가 명시적으로 다/같음을 검증.
3. Scenario trace + scan denominator + fills + positions + attribution replay 가능.
4. Symbol-isolated와 pooled 실험 모두 수행 가능.
5. fixed-N 구조 shortcut 없음.
6. uncalibrated score를 probability라고 부르지 않음.
7. observed/derived/modelled/estimated provenance 분리.
8. C-E1/기존 전략 의미론을 Scenario 실험 때문에 몰래 수정하지 않음.
9. paid source 없이 핵심 pipeline 재현 가능.
10. full replay 후 ablation/OOS/shadow까지 살아남기 전 production 승격 금지.

## 19. 관련 문서

- CRYPTO_FINAL_DESIGN_VNEXT.md
- ARCHITECTURE.md
- STRATEGY.md
- PLAN.md
- AGENTS.md
- scenario branch의 SCENARIO_BRANCH.md

Claude는 이 문서와 위 정본을 함께 읽고, 중복·충돌·더 나은 통합안을 먼저 제시한 뒤 구현을 이어가라.
## 20. 2026-09-22 구현 증거 업데이트

Scenario-first 설계를 말로만 주장하지 않기 위해 실제 replay vertical slice를 검증했다.

- Scenario/replay/OI-history 관련 targeted tests: 24 PASS.
- 60일 warmup + 5m step + 4심볼 historical replay에서 프레임 생성 확인.
- 진단 1좌표 결과: observation snapshots 4건 = BTC/ETH/SOL/XRP 각 1건.
- scan disposition 152건 = 4심볼 × 19 active weapons × LONG/SHORT 2 sides.
- capture terminal errors 0건.
- 따라서 이전 frame_unavailable 현상은 Scenario 설계 결함이 아니라 smoke 설정/입력 배선 진단 과정에서 발생한 상태였고, 현재 동일 조건의 진단 replay에서는 denominator가 완전하게 생성된다.
- snapshot warning으로 index_price missing_key 및 crowd divergence baseline 부족은 남아 있으나, 현재는 optional/degraded fact로 기록되고 coherent frame 자체를 막지 않는다.
- Arm B scenario trace는 앞선 2좌표 smoke에서 4심볼 × 2 = 8건 저장을 확인했다.

다음 증거 단계:
1. Arm A/B 동일 4심볼 1좌표에서 각각 152 denominator cells 확인.
2. 짧은 multi-tick replay에서 Scenario gate divergence 발생 확인.
3. divergence trade trace 생성.
4. symbol-isolated $10k 비교.
5. pooled $40k 비교.
6. 장기 replay는 Python 속도 병목을 측정한 뒤 Rust/증분 가속 경로와 병행.

## 21. Fast Research Plane 구현 착수 — 2026-09-22

느린 Python production-semantic replay를 대량 연구 엔진으로 사용하지 않는다.
역할을 다음처럼 분리한다.

Fast Research Plane:
Raw/Golden observations → one-time Fact Compiler → immutable FactSchema
→ Rust hot loop → Arm A/B decision → shared lifecycle/accounting → event trace.

Golden Validation Plane:
기존 Python production-semantic replay → PIT/fill/risk/accounting/parity 검증.
Fast Plane 결과는 Golden parity를 통과하기 전 production 근거가 아니다.

현재 구현 위치:
C:\Users\ddolm\orca\crypto-scenario-v1\research\fast_ab

구현 완료:
- Cargo crate 생성 및 release build PASS.
- FactSchema v1 정의.
- Golden scenario_intelligence SQLite → immutable TSV bootstrap compiler.
- Rust Scenario Interpretation vertical slice.
- TrendDirection/Maturity/Health/TransitionHazard/Room 계산.
- last-long / bottom-short 차단 unit tests 3 PASS.
- A/B admission seam + divergence counter.
- 네트워크/SQLite/live-order capability가 Rust hot loop에 없음.
- 실제 Golden trace 7,958 rows compile 및 Rust 처리 성공.
- 7,958-row bootstrap 처리 wall-clock 약 70ms(파일 parse 포함, 현 PC 단일 측정).
  이 수치는 최종 full-lifecycle 성능이 아니라 Fact hot-loop 방향의 feasibility evidence다.

중요:
현재 Rust Arm A는 아직 Claude V3 전체 의미론이 아니라 admission-seam placeholder다.
따라서 현재 divergence count는 경제적 A/B 결과로 사용 금지.
다음 구현은 Arm A semantics port + Python/Rust parity fixture + shared lifecycle 순서다.

## 22. Fast Arm-A Golden parity groundwork — 2026-09-22

Fast Plane이 Claude baseline을 가짜로 단순화하지 않도록 production scan denominator를
직접 Golden fixture로 추출하는 경로를 추가했다.

구현:
- compile_roster.py: production assembly에서 19-weapon metadata artifact 생성.
- Rust roster.rs: 19 observed weapons / 8 ACTIVE materializers 계약 잠금.
- compile_golden_decisions.py: scan_dispositions.sqlite3에서 point-in-time Golden decision cells export.
- Rust golden.rs: Golden decision fixture reader/summary.
- Rust tests 6 PASS.
- 현재 Golden fixture 실측: 9,005 decision cells, candidate 564, opinion_fired 2,312.
- 해당 fixture에서 candidate는 A_pullback_swing LONG/SHORT가 존재하며 detector semantics 포팅의 첫 parity target으로 사용한다.

중요:
Rust Arm-A는 Golden cell을 읽을 수 있게 되었지만 아직 detector 계산으로 동일 cell을 재생성하지 않는다.
다음 단계는 A_pullback_swing부터 Golden candidate/abstain parity를 맞추고,
그 후 weapon-by-weapon으로 19개를 확장한다. Golden과 불일치한 Rust detector는 경제 A/B에 참여시키지 않는다.

## 23. A_pullback_swing 첫 Golden contract parity — 2026-09-22

Arm-A detector semantics 포팅을 시작하면서 첫 실제 weapon을 A_pullback_swing으로 잠갔다.

추가 구현:
- A_pullback 전용 Golden fixture exporter.
- decision 시각보다 미래 snapshot을 읽지 않는 PIT join(latest snapshot <= decision time).
- candidate의 required-evidence AND contract 검증.
- TREND regime에서는 production detector와 동일한 H1 EMA20/EMA50 + close 위치 방향 검증.
- TRANSITION/RANGE에서는 U12b near-level path가 H1 EMA 대신 level-own-TF bounce confirmation을 쓰므로
  H1 side assertion을 적용하지 않는 regime-aware parity contract.

100-tick Golden fixture 결과:
- A_pullback cells: 277
- candidates: 15
- candidate 15/15가 STRUCTURE + TREND_MOMENTUM 두 evidence group을 모두 보유.
- regime-aware trend-side contract: 15/15 PASS, violations 0.
- Rust crate tests: 6 PASS.

이 단계는 아직 full detector parity가 아니다.
남은 핵심은 LevelBook SWING geometry / near-level rejection lineage / own-TF reclaim 및 bounce
primitive를 Fast FactSchema에 추가하여 structure detector 자체를 Rust에서 재계산하는 것이다.
그 전에는 Golden candidate label을 입력으로 사용해 경제 A/B를 돌리지 않는다.

## 24. A_pullback structure lineage 포팅 진전 — 2026-09-22

Golden 100-tick run의 observation snapshot LevelBook을 PIT로 결합해 A_pullback structure lineage를 검사했다.

실측 candidate 15건:
- 올바른 side의 eligible near SWING(rejection_count>=2): 15/15.
- multi-touch lineage(touch_count>=2): 15/15.
- Golden structure score >= minimum_structure_quality 0.60: 15/15.

Rust pullback.rs 추가:
- NearSwing / Role 계약.
- side-aware multi-retest eligibility.
- production structure-quality convex weights 0.55/0.45.
- Rust 전체 tests 8 PASS.

아직 남은 parity:
- held_direction / held_intact를 snapshot export에 포함.
- level own-TF previous/latest closed bars를 compiler가 직접 결합.
- touched/reclaimed predicate와 setup extreme 계산.
- TREND path의 supports/resistances + near-level union.
- 위를 재계산하여 Golden 15 candidate뿐 아니라 abstain cell까지 confusion matrix 100%를 목표로 한다.

## 25. Hidden lineage audit gap 수정 — 2026-09-22

A_pullback full detector parity 중 중요한 observation-plane 결손을 발견했다.
Production U12b detector는 near SWING의 held_direction / held_intact를 실제 entry gate로 사용하지만,
기존 near_level_summary는 이 두 사실을 snapshot에 직렬화하지 않았다.
따라서 과거 원장만으로 동일 detector를 독립 재계산할 수 없었다.

수정:
- near_level_summary에 held_direction / held_intact additive audit fields 추가.
- decision semantics는 변경하지 않고 관측/감사 가능성만 확장.
- structure + scan regression: 182 PASS.

Fast Rust parity가 필요한 사실을 새로 추정해 지어내지 않는다.
실제 production decision이 사용한 lineage를 Golden observation plane에 보존한다.
새 replay fixture부터 두 필드가 존재하므로 U12b near path 독립 재계산이 가능하다.
기존 fixture는 lineage_not_recorded로 명시하여 full parity 표본에서 제외하거나 raw swing facts로 재생성한다.

## 26. U12b own-TF predicate Rust port — 2026-09-22

A_pullback near path의 핵심 술어를 Rust로 옮겼다.

Rust pullback.rs:
- touched_reclaimed(): production tolerance 0.003 의미론의 LONG/SHORT touch + reclaim.
- bounce_confirmation(): own-TF latest close가 prior range를 넘고 body/range >= 0.50인지 판정.
- 기존 side-aware multi-retest eligibility 및 0.55/0.45 structure quality와 결합 가능.

검증:
- Python production synthetic U12b end-to-end test: 4 PASS.
- Rust crate: 10 PASS.
- owner-style 99.49~99.51 support → reclaim/bounce LONG fixture PASS.
- 반대 방향 봉은 reclaim 거부 PASS.

추가로 production observation summary에 held_direction/held_intact를 보존하도록 수정했으며
structure+scan regression 182 PASS를 유지한다.

다음:
새 Golden replay를 짧게 생성하여 held lineage가 실제 snapshot에 기록되는지 확인하고,
그 fixture에서 Rust near-path candidate/abstain confusion matrix를 계산한다.

## 27. 새 lineage-aware Golden replay 확인 — 2026-09-22

held_direction / held_intact audit fields 추가 후 새 4심볼 Golden replay를 생성했다.
Python Golden 30-tick run은 production-semantic 경로라 약 424초가 걸렸으며,
이는 Fast Rust Plane 분리가 필요한 성능 근거이기도 하다.

새 원장 실측:
- observation snapshots: 232
- serialized near levels: 1,482
- held_direction + held_intact key 보존: 1,482 / 1,482
- A_pullback decision cells: 268
- candidates: 14
- candidate side에 맞는 eligible near level: 14/14
- multi-touch: 14/14
- held_direction side 일치 + held_intact=true: 14/14
- structure score >= 0.60: 14/14

즉 hidden-lineage audit gap은 새 replay에서 닫혔다.
다음은 이 fixture에 level-own-TF previous/latest bars를 결합해 Rust touched/reclaimed +
bounce_confirmation을 candidate/abstain 전 셀에 적용하고 confusion matrix를 계산한다.

## 28. A_pullback non-TREND detector parity 100% — 2026-09-22

새 lineage-aware Golden fixture에서 parity 기준을 바로잡았다.
scan disposition의 candidate는 detector 발화 자체가 아니라 이후 materializer/structure-location/
geometry gate까지 통과한 결과다. detector semantics 비교의 정답 label은 opinion_fired다.

또 PIT fixture compiler의 두 가지 look-ahead 위험을 수정했다.
- snapshot join: observed watermark가 아니라 captured_at <= decision time으로 선택.
- candle cutoff: scan tick이 아니라 coherent snapshot watermark(observed_at)까지만 허용.
  tick 정각에 닫히는 봉을 같은 tick의 frame에 잘못 포함시키던 위험을 제거했다.

그 결과 A_pullback의 RANGE/TRANSITION(U12b) 158 decision cells에서:
- TP 31
- FP 0
- TN 127
- FN 0
- detector opinion parity = 158/158 = 100%

Rust:
- nontrend detector arbitration(STRUCTURE global-best + TREND_MOMENTUM LONG-first/SHORT-second)
  의미론을 pullback.rs에 추가.
- Rust tests 11 PASS.

추가 audit gap도 발견/수정:
- TREND path는 supports/resistances의 정확한 lo/mid/hi band를 touch/reclaim에 사용하지만
  기존 observation _level_summary는 midpoint(price)만 저장했다.
- 기존 price 키는 유지하면서 id/lo/mid/hi를 additive fields로 저장하도록 수정.
- near summary에는 kind도 추가하여 SWING kind filter를 사후 재현 가능하게 했다.
- 관련 observation + A_pullback regression 188 PASS / 별도 band 변경 후 37 PASS.

다음 목표:
TREND path의 M15 structure + H1 EMA20/EMA50 momentum을 새 audit-complete Golden fixture로 재생성하고
A_pullback 전체 regime detector parity를 100%로 닫는다. 그 다음 materializer defer/candidate 사유
(structure_conflict:no_room, pullback_geometry_incomplete, structural_stop 등)를 Rust shared lifecycle로 옮긴다.

## 29. A_pullback TREND detector parity 100% — 2026-09-22

audit-complete 5-tick Golden replay를 새로 생성했다. 이 replay는 support/resistance summary에
id/lo/mid/hi/kind를 포함하고 near level에는 held lineage + kind를 포함한다.

TREND 표본:
- decision cells: 22
- Golden fired LONG: 6
- Rust/Python-independent recomputation confusion matrix: TP 6 / FP 0 / TN 16 / FN 0
- TREND detector opinion parity = 22/22 = 100%

재계산 내용:
- M15 previous/latest closed bar.
- SWING support/resistance + near SWING union.
- tolerance 0.003 touch/reclaim.
- structure quality 0.55*base + 0.45*reclaim, minimum 0.60.
- H1 fixed suffix warmed EMA20/EMA50 (3x period, SMA seed).
- close/EMA ordering side alignment.

이미 닫힌 non-TREND U12b 표본:
- 158/158 detector opinion parity = 100%.

따라서 현재 Golden 표본에서 A_pullback detector layer는 TREND와 RANGE/TRANSITION 모두
독립 재계산 100% parity를 달성했다. 이는 materializer parity와는 구분한다.

Rust pullback.rs에도:
- warmed_ema fixed-suffix semantics.
- H1 trend_momentum_side.
- trend StructuralBand touch/reclaim quality.
를 추가했고 Rust tests 13 PASS.

다음 경계:
detector opinion 이후 candidate/defer를 가르는 materializer/blueprint/risk geometry를 포팅한다.
Golden에서 이미 관측된 defer 사유는 structure_conflict:no_room,
pullback_geometry_incomplete, structural_stop:stop_beyond_reach 등이다.
이 경계를 통과한 뒤에야 A_pullback을 Arm-A full lifecycle parity 완료로 표시한다.

## 30. Materializer parity 경계 착수 + anchor audit gap 수정 — 2026-09-22

A_pullback detector 100% parity 다음으로 opinion-to-candidate/defer/reject 경계를 분해했다.

Golden 30-tick에서 opinion_fired=63의 실제 materializer 결과:
- scenario_materialized: 14
- structure_conflict:no_room: 29
- opinion_anchor_ambiguous: 12
- pullback_geometry_incomplete: 6
- structural_stop:stop_beyond_reach: 2

중요 audit gap:
기존 scan disposition은 opinion_id와 detection_count/group_scores는 보존하지만,
blueprint가 실제로 소비한 opinion.anchor_hints를 저장하지 않았다.
따라서 opinion_anchor_ambiguous 12건을 사후 원장만으로 정확히 재계산할 수 없었다.

수정:
- scan disposition first_detail_json에 opinion anchor_hints를 additive 저장.
- detection별 anchor hints도 detector_anchors JSON으로 additive 저장.
- decision semantics/identity는 변경하지 않음.
- 관련 scan/disposition/A_pullback tests 105 PASS.

Rust materializer.rs 착수:
- exact anchor resolution contract 포팅.
- 0 match = opinion_anchor_missing.
- 1 match = proceed.
- 1 초과 match = opinion_anchor_ambiguous.
- Rust tests 14 PASS.

다음:
새 짧은 Golden replay로 anchor_hints audit 필드를 검증하고,
opinion_anchor 계열 parity를 먼저 100% 닫는다.
그 후 blueprint geometry(target/invalidation), structural_stop,
structure_location:no_room 순으로 포팅한다.

## 31. A_pullback geometry + structural-stop Rust vertical slice — 2026-09-23

Materializer 포팅을 anchor resolution 다음 단계까지 확장했다.
Rust materializer.rs에 Python SSOT와 같은 순수 기하 계약을 추가:
- 방향별 왕복비용 손익분기 target floor.
- target near-edge 기준 reward fraction.
- 비용 하한을 넘는 가장 가까운 target 선택 + id tie-break.
- entry 뒤 가장 가까운 deeper invalidation structure 선택.
- uncertainty 포함 invalidation boundary.
- structural stop: 0.25 ATR structure buffer, 0.50 ATR noise floor를 받을 수 있는 일반식.
- no_atr / no_structure / stop_beyond_reach typed verdict.
- reach = abs(entry_reference-final_boundary)/ATR, 기본 live limit 3 ATR과 동일하게 사용 가능.

Rust 회귀: 18 PASS.
Python audit 보강 회귀는 직전 105 PASS 유지.

중요: 아직 LevelBook structure_ahead / confirmed swing pivot 탐색 자체는 Rust에 포팅하지 않았다.
현재 structural_stop 함수는 이미 해석된 backing anchor edge + ATR을 입력받는 순수 판정 vertical slice다.
다음은 그 두 producer를 포팅한 뒤 Golden disposition과 직접 대조한다.

<!-- 2026-10-15: §32는 이 파일을 gpt/로 옮긴 뒤 GPT 세션이 저장소 루트에 새로 만든 SCENARIO_FIRST_MASTER_SPEC.md에 덧붙였던 것을 여기로 합쳤다. -->
## 32. structure_ahead + confirmed pivot producer Rust port — 2026-09-23

Python structural_stop이 소비하던 두 핵심 producer를 Rust vertical slice로 추가했다.
- structure_ahead: side 방향 필터, distance=0 held polarity, near-level TF 예외, min-TF, excluded anchor id, distance/id 결정론 tie-break.
- confirmed_swing_lows/highs: 좌우 k strict pivot, equal-high/low abstain, right-k closed confirmation(no-lookahead).
- 이 producer 출력은 앞서 포팅한 structural_stop verdict에 바로 연결 가능하다.
- Rust 회귀: 20 PASS.

Golden 원장에서 structure_conflict:no_room 실표본도 재확인했다.
다음 단계는 Golden TSV/SQLite의 실제 level/anchor/candle fixture를 Rust 구조체로 직접 읽혀 disposition parity를 batch 집계하는 것이다.
