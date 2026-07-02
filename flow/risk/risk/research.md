# risk/risk — 자료조사 · 생성적 아이디어 · 감사 findings (날짜 누적)

> 미러 스윕 #9 leaf. engine 미러 = `engine/risk/risk/` (23 파일, 4,716 LOC). ★review_priority 최고위험(안전코어).
> 권위: 진행/규칙 = `flow/MIRROR_SWEEP.md` / 대표 소개·완료보고서 = `flow/risk/risk/plan.md`.
> 검색 스택(Bash 직접 구동): exa(mcporter)·gh·twitter·curl/jina·yt-dlp. 검색결과=가설→실코드 대조(0-A).

---

## 2026-06-22 — ① 자료조사 (web SOTA, 검색스택 직접 구동)

### A. Fractional Kelly — 포지션 사이징 (exa ×2: NexusFi, kxccex, Duke/Harvey)
- **Full Kelly 금지 합의**: full Kelly의 risk-of-ruin ≈ 20~43%(1/3 확률로 파산). Half Kelly(k=0.5) → ruin 1.5~12%(성장률 ~25%↓, 변동성 ~75%↓) = "sweet spot". Quarter Kelly(k=0.25) → ruin <1%. **성장률은 k에 선형, 드로다운 위험은 지수** → fractional이 압도적 유리.
- **크립토 perp = quarter Kelly가 working ceiling** (kxccex desk): ①win-rate/payoff 비정상성(trailing 60d 추정이 다음 60d와 불일치) ②leverage 증폭(같은 Kelly 분수가 레버리지로 증폭) ③tail event(2024-08-05류).
- ⭐**상관 포지션은 Kelly 독립성 위반** — long BTC + long ETH 동시 = 독립 베팅 아님 → 합산 노출 과대사이징. 수정 = (a)결합 포지션에 Kelly 계산 또는 (b)양쪽 분수 축소. → CRYPTO `correlation_guard`(ρ≥0.80 동방향 차단)와 직결, **√N_eff haircut**으로 확장 가능.
- ⭐**Kelly는 target이 아니라 ceiling으로 쓰라**: `f = (bp−q)/b`, 추정오차 보호 위해 산출값을 상한으로. → CRYPTO 현 구현(`kelly_sizing.py:292` `risk = min(scaled, cap)`)이 정확히 ceiling 패턴.
- **CRYPTO 현황 대조**: Half Kelly(×0.5, `kelly_sizing.py:291`)+5% cap(`kelly_max_pct` 0.05) — 합의(half~quarter)와 정렬. 단 5% cap > per-trade 1.5% 하드캡 → 실효 천장은 RiskEngine 1.5%(아래 감사 S2 참조).

### B. Volatility Targeting (exa ×2: Keel, StockAlpha, Duke PDF)
- **핵심 공식**: `position_scale = target_vol / realized_vol` — 변동성↑→사이즈↓(역스케일). realized vol = rolling N일 수익률 표준편차×연율화. **크립토 lookback 20일**(빠른 레짐대응), 전통자산 60일.
- **근거 = 변동성 자기상관**: 고변동 구간은 군집 → 정적 사이즈는 고변동에서 과위험·저변동에서 저위험. vol-target이 이를 상쇄(Sharpe↑·드로다운 평탄·심리적 생존성).
- **가드레일**: ①exposure floor(10~20%, 위기 시 완전이탈 방지) ②exposure cap(1.2~1.5× 마진) ③weight-clipping(리밸런스당 ±10pp 한도, whipsaw 억제) ④최소 보유기간(신호 정착) ⑤crash-gap 비상프로토콜(overnight < −5% 또는 < −3×일중vol → floor로 즉시 축소+쿨다운).
- **CRYPTO 현황 대조**: `vol_target_sizing.py` 이산버킷(panic 0.55 < normal 1.00 < calm 1.15), clamp[0.40, 1.25] — floor/cap 정렬. default `observe`(no-op). 연속 vol-target 미채택(이산 step). → backlog: vol_state 전환 hysteresis(버킷 경계 whipsaw 방지).

### C. Kill Switch / Circuit Breaker (exa: KlawTrade docs)
- **7개 독립 트리거**(개별 트레이드 게이트와 분리된 systemic risk 층): ①consecutive_losses(default 5) ②daily_loss(−3%) ③weekly_loss(−7%) ④max_drawdown(−15%) ⑤vix(35) ⑥max_positions(10) ⑦system_errors(3회/5분).
- **trip 시퀀스**: halt(신규 중단) → optional flatten(시장가 청산) → alert → cooldown(default 60분) → log. **자동 재개 없음 — 인간 검토 필수**(by design). 실거래는 flatten_and_halt 권장(시뮬은 halt만).
- **CRYPTO 현황 대조**: `kill_switch.py` = entry_only/all_block 2모드 + freq-kill(N회/M분) + disk 영속(재시작 생존). daily-loss/consec-loss = `risk_engine.py:271-274`. ⚠️**갭: weekly_loss·max_drawdown(peak-기준) breaker는 default 미가동**(live_drawdown_monitor.py default OFF). → backlog 1순위(아래 idea 1).

### D. Correlation / Portfolio Heat (exa: Thrive)
- **correlation-adjusted heat**: nominal heat(개별 risk 합) vs correlation-adjusted heat(실제 포트 risk) 구분. "20% 분산"이 고상관 시 실효 20% 단일위험. 클러스터 탐지·beta(BTC) 노출·max potential loss(모든 stop 동시 hit).
- **상관은 스트레스 시 급등**(정확히 분산이 필요한 순간) → 실시간 상관행렬 권장.
- **CRYPTO 현황 대조**: `correlation_guard`(side-aware ρ≥thr 차단) + portfolio heat(`risk_engine.py:365-421`, Σ(mark−SL)·qty/equity). 단 heat은 **선형합(상관 무시)** = 두 ρ≈0.85 롱을 독립 취급. → idea 2(correlation-adjusted heat). (벤더 "AI rebalancing"은 hype로 기각, 기저 correlation-adjusted heat만 채택.)

### E. Liquidation / Leverage buffer (exa: Coinbase, MetaMask)
- liquidation = 마진 < maintenance margin. 원인: 과레버리지(달러 버퍼 축소), funding 유출, vol 스파이크. 저레버리지가 가장 효과적 방어(3x ≪ 10x liq 위험). liquidation buffer 유지·SL·분산.
- **CRYPTO 현황 대조**: `risk_engine._evaluate_entry:558-561` liquidation_buffer = 1/leverage ≥ min_liquidation_buffer_pct(0.05) 검사 → 10x = 0.10 통과. leverage_policy 등급×스타일 차등(BTC 10x scalp). funding-기반 de-risk는 미구현 → idea 7.

### 생성적 아이디어 (ranked, hype 판정 + 코드 hook)
| # | 아이디어 | 출처/SOTA | hype | hook(file:line) | 게이트 |
|---|---|---|---|---|---|
| 1 | **weekly-loss + max-drawdown(peak) breaker** (daily 너머) | KlawTrade 7-trigger | LOW(prop-desk 표준) | risk_engine 영속 payload `:137-148` + 게이트 `:271-274` | learning_loop 무관·안전강화 → 구현가치 高 |
| 2 | **correlation-adjusted portfolio heat** (√N_eff shrink) | Thrive | MEDIUM | `_current_heat` scale `risk_engine.py:409`, reuse `rolling_correlation`+`effective_breadth.py` | 설계완성 → 바로 live 배선(paper=안전판). 임계는 근거기반(0-A), 수치 재조정=Stage 2 |
| 3 | **correlated Kelly haircut** 1/√N_eff (BTC+ETH 독립성 위반) | kxccex desk | MEDIUM(SOTA portfolio Kelly) | `_compute_combined_mult` executor `:1872` | order-path→Codex/대표님 |
| 4 | Kelly cap을 RiskEngine ceiling과 정렬(kelly_factor≤1.0 clamp) | Kelly=ceiling-not-target | LOW(housekeeping) | executor `:1883` | order-path→Codex/대표님(아래 S2) |
| 5 | SEQ momentum/drift 축 live 게이트 배선(derive_from_candles+observe-diff) | — | LOW hype·高 value | executor `:1682` | order-path→observe-diff 선행 |
| 6 | live_drawdown_monitor peak 디스크 영속(enable 시) | equity-curve trading | LOW | live_drawdown_monitor `:129-170` | default OFF→enable 선결 |
| 7 | funding-spike 선제 de-risk(event_reducer 확장) | MetaMask(funding 유출) | LOW/legit | reduce_only 경로 재사용 | liquidation→Codex/quant |
| 8 | maker-aware / half-spread fee_edge cost | 실행비용 모델 | LOW-MED | fee_edge_gate `:110` | order-path |
| 9 | kill state `cooldown_until`(조기 수동 재arm 차단) | KlawTrade cooldown | LOW-MED | set_kill payload `:286-291` | 안전강화 |
| 10 | regime gate → 연속 size-taper(이산 class suppression 대체) | — | LOW/legit | RegimeFitDecision(enforce 승격 시) | 중복권위 정리 선행 |

---

## 2026-06-22 — ③④⑥ 정밀 감사 (자급 5렌즈 + 자가검증 + Codex MCP 독립검수)

> **검수 방식**: ① 자급 `/deep-review` 패턴 **수동 5-렌즈 하니스**(2× safety-reviewer[사이징 / 킬스위치·포트가드] + 2× researcher[진입게이트 / 이벤트·뉴스·레짐게이트] + 1× completeness-critic, 각 REFUTE·실코드 file:line 대조) + ② 리드 직접 read(risk_engine·kill_switch·executor 사이징·carve-out 생산자) + ③ **Codex MCP 독립 2차모델 confirmatory**(`mcp__codex__codex` xhigh, read-only).
> ⚠️**2026-06-22 대표님 교정**: Codex 는 **살아있음** — `codex exec` CLI 경로만 죽었고 `mcp__codex__codex` MCP 도구는 정상. "Codex 다운"을 소극성 핑계로 쓰지 말 것. 본 leaf 부터 MCP 적극 구동(아래 결과). **독립성 실증**: Codex 가 self-stack(맹점 공유)이 놓친 event_reduce None-branch 게이트우회를 적발 = 독립 2차모델의 가치.

### 결론: **S0 = 0 · S1 = 0** (모든 후보 실코드 근거로 기각). 코드변경 0(audit-only) — completeness-critic "DEFENSIBLE", Codex MCP confirmatory "code-change-0 safe(leaf #9 한정)".

### Codex MCP 독립검수 결과 (thread 019eeb93, xhigh, REFUTE 5 invariant)
- **invariant 2(D8 tighten-only)·4(loss-gate worst-case merge)·5(Kelly oversize)** = Codex 도 **HOLDS** 확인(독립 2차모델). Kelly oversize: pyramiding/add-on/ladder 전부 risk gate 경유 확인(position_monitor:1768·action_executor:861·executor:1344) → per-trade 1.5% cap이 binding 천장.
- **invariant 3 정밀화**: 손상(corrupt) kill → 진입 fail-CLOSED 정확. **미존재(missing) kill 파일 → 진입 fail-OPEN = 정상**(kill 미설정 = 평시 무차단, 의도된 동작·테스트 고정 test_imp361_365:55-59). 본 deliverable은 "손상" 한정 표기 = 이미 정확(missing≠corrupt). Codex 가 프롬프트의 "corrupt/missing" 합성표현을 교정.
- ⭐**invariant 1 정밀화 — event_reduce None-branch 게이트우회 (S2, 다른 leaf #11)**: `event_reduce_executor.py:62-68` — `risk_engine is None` 이면 `broker.submit_order` 직접 호출 → RiskEngine ALL_BLOCK 게이트(`risk_engine.py:223-229`) **우회**. 단 ①**reduce_only**(de-risk, 증액불가) ②**production 은 risk_engine 주입**(`bot_app/loops.py:1304 risk_engine=risk_engine`) → live 미도달 ③실거래 broker 없음(testnet). → **S0 아님**(real-money/신규진입 우회 아님; 게이트우회 효과 = de-risk 가 ALL_BLOCK 통과인데, 이는 carve-out 철학[보호SL 발화]과 동방향). self-stack(Group D)이 "게이트 항상 경유" 가정으로 놓친 nuance를 Codex 독립적발. **처리: leaf #11(execute/execution) 백로그 — None-branch 도 should_block_exit 일관 적용 또는 risk_engine 필수화**(order-path → 그때 Codex+대표님).

### 검증된 안전 invariant (코드 증명)
1. **kill-switch 우위 (Policy 3)** — `should_block_entry`(kill active OR 손상 fail-CLOSED, `:230-239`)·`should_block_exit`(ALL_BLOCK만, `:242-244`). 손상 디스크 → 진입 fail-CLOSED·청산 fail-OPEN(포지션 갇힘 방지) 비대칭 정확.
2. ⭐**carve-out SL-배타성** — `protective_sl_exit` 기본 False(base.py:98), **유일 truthy 생산지 = position_monitor.py:1345**, `protective_sl=True`는 단 2곳(`:342` max_loss_r_backstop·`:360` ALL_BLOCK SL-breach)만 공급. event_reducer/LLM/reverse-exit/TP의 reduce_only는 전부 False → ALL_BLOCK 차단 유지. (리드 grep 자가검증 + completeness-critic 독립확인.)
3. **D8 regime_limits tighten-only** — `resolve_concurrent_cap`/`resolve_single_symbol_pct` 모든 경로 `min(static, tighter)`(`:99-100,130-131`), `_allow_loosen` default False, factor>1.0→1.0 clamp, garbage regime→neutral(identity), observe→static. **어떤 regime/flag 조합도 static보다 느슨해질 수 없음**(4-gate `CRYPTO_D8_ALLOW_LOOSEN=1` 명시 전).
4. **방향 hard-veto ZERO (도리#1)** — `direction_block.py`는 safety-only(`block_long=block_short=hard_block`, confluence.py:394-395), 방향성 veto 아님. news_sentiment_gate = disaster-only({hack,delist,halt}, direction-agnostic). regime_engine_gate = OBSERVE default·engine-class suppression(side 무관). 전부 도리 준수.
5. **lookahead 없음** — Kelly history=종료포지션 net-R만(trade_logger:638), damper=실현 연속손실 카운터, event_reducer=`minutes_to_release`(결정시점 상대), SEQ live=forming-bar drop. 학습/게이트로 미래누설 0.
6. **사이징 부호·div0** — Kelly `min(scaled,cap)`+음수edge→0, vol-target 역스케일(고vol→축소), damper 단조축소[1,1,0.75,0.50,0.25], leverage `max(1,min(raw,cap))` 단조, stop_floor widen-only-correct-side, 전 경로 div0 가드.

### 감사 findings (accepted, 전부 S2/S3 — conservative-safe / dormant / wrong-leaf / by-design)
| sev | finding | 판정 | 처리 |
|---|---|---|---|
| S2 | **Kelly cap 비대칭**: kelly_max_pct 0.05 > per-trade 0.015 → kelly_factor 최대 3.33× → 강edge 신호가 RiskEngine 1.5% cap 초과로 **기각**(드롭). 과대사이징 아님(보수). | accepted·**previously-adjudicated**(memory "kelly cap no-op 재flag 금지") — RiskEngine 1.5%가 의도된 진짜 천장. Codex MCP 도 oversize 불가 HOLDS 확인 | **코드변경 X**(order-path→Codex/대표님). idea 4로 backlog |
| S2 | **event_reduce None-branch 게이트우회**(Codex MCP 적발): `event_reduce_executor.py:62-68` risk_engine=None→broker 직접. reduce_only·production 주입됨·testnet → S0 아님 | accepted, **다른 leaf #11(execute/execution)** | leaf #11 백로그(should_block_exit 일관화/risk_engine 필수화) |
| S2 | shared(비-pid) tmp `engine/infra/common/atomic_io.py:32` (risk_engine은 pid-unique). in-proc 락 안전·외부 writer 없음·os.replace로 content 무관 | accepted, **다른 leaf(#16 infra/common)** | infra/common leaf로 이관 기록 |
| S2 | live_drawdown_monitor peak 디스크 미영속 → 재시작 시 peak 리셋 | accepted, **default OFF** | idea 6(enable 선결) |
| S2 | SEQ momentum/drift 축 live 게이트 dormant(MarketSnapshot에 rsi/ema/rvol 부재) → 광고된 "Broken→SKIP" inert. 보수(SKIP 적음) | accepted | idea 5(observe-diff 선행) |
| S2 | fee_edge cost=2×taker_fee → maker 진입에 과대계상 → marginal maker 진입 과차단(보수) | accepted | idea 8 |
| S3 | tp_policy live-dormant(consumer=backtest simulator만) | accepted | ledger note(live 게이트로 오인 금지) |
| S3 | SEQ `side=="short"` exact-match vs 타 함수 `.lower()` → "SELL" 시 보수 ENTER_LIMIT. live 신호 lowercase 검증 → latent only | accepted | 해당파일 편집 시 정규화 |
| S3 | portfolio-heat cap default OFF(`max_portfolio_heat_pct` 0.0) — opt-in by design, 과대사이징 아님(타 3캡 활성) | accepted(informational) | no action |
| — | regime D8가 abs_notional cap은 tighten 안 함(slice 1 = concurrent+single_symbol scope) | 설계상 의도(gap 아님) | 미래 slice 후보(Codex) |

### rejected (오탐 — 실코드 근거로 기각, 재flag 금지)
- "ALL_BLOCK carve-out이 non-SL reduce_only 통과" → 기각(triple-gate, 생산지 SL 전용).
- "손상 kill 파일 진입 fail-OPEN" → 기각(`should_block_entry:233-238` fail-CLOSED default ON).
- "correlation guard 무조건 base-rate 차단" → 기각(`pdir!=new_dir: continue` side-aware).
- "stop_floor가 SL을 mark 반대편으로 확대" → 기각(widen-only-correct-side `:125-127`).
- "fee_edge fee 이중계상" → 기각(단일 round-trip cost = EV=0 유도식 일치).
- "direction_block = live 방향 veto" → 기각(safety-only, 도리 준수).
- "event_reducer가 증액주문/lookahead" → 기각(reduce_only-only·decision-time ts).
- "health auto-recover가 freq/DD/loss kill 해제" → 기각(prefix `binance_*` 한정).

### 백로그 (S2/S3 + 생성 아이디어 → 후속 슬라이스, 전 컴포넌트 완성+봇ON 후 데이터검증)
- **안전강화(order-path 무관, 우선)**: idea 1 weekly/max-DD breaker · idea 9 kill cooldown_until.
- **order-path(Codex/대표님 sign-off 필요)**: idea 3 Kelly haircut · idea 4 Kelly cap 정렬 · idea 8 maker fee_edge.
- **구현→즉시 live(독립검수 병행)**: idea 2 corr-adjusted heat · idea 5 SEQ 축 배선 · idea 7 funding de-risk · idea 10 regime size-taper. 임계수치만 Stage-2 튜닝.
- **타 leaf**: atomic_io pid-tmp(#16 infra/common) · live_dd peak 영속(enable 시).
