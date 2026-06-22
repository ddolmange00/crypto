# infra/backtest — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #22 leaf (**마지막**). engine 미러 = `engine/infra/backtest/` (2956 LOC, 11 파일). 백테 인프라 — event-loop 시뮬레이터 + 데이터로더 + metrics + param_optimizer. **shadow_preset_runtime·small_alt_promotion(학습루프)에 피드 → lookahead=S0(§6).**
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/backtest/plan.md`.
> 검수 = backtester 1렌즈(data/metrics/optimizer, REFUTE) + 리드 read(simulator) + **Codex xhigh /codex-quant(simulator 단일파일 2번째 렌즈)** + 자급검증(5627 pytest + forming-tail 회귀).

---

## 2026-06-22 — ① 자료조사 (backtest lookahead/overfit/walk-forward SOTA, exa)
- ⭐**Nexural "Backtest Without Fooling Yourself"**(2026-05): ① **Lookahead = silent killer**(15m close 로 trigger→open 체결 = 4.2 Sharpe→live 0.3). ② **Overfitting**: >5 free params=curve-fitting. **Deflated Sharpe**(trial count 보정, ≥1.0) — "50 combos best 1.8 → deflated 0.7 = noise". ③ **Walk-Forward Efficiency(WFE)** = IS→OOS 전이율, ≥50% genuine edge·≥70% strong·<30% overfit.
- **CRYPTO 대조**: simulator=닫힌-바 필터·at_or_before(lookahead 방어 다수). param_optimizer=70/30 walk-forward holdout 有. **갭**=deflated-Sharpe/WFE 미적용(multiple-testing 보정 0)·forming-bar drop 누락(라이브 IMP-250 대비)·Sharpe √252 고정.

---

## 2026-06-22 — ③④⑤ 정밀 감사 (backtester 1렌즈 + 리드 read + Codex /codex-quant)

### 결론: **lookahead 코어 안전**(닫힌-바·at_or_before·US 21:00 게이트 검증). ⭐**S0-class 1건(forming-bar, 양 렌즈 합의)→수정** + S1 다수(intrabar/Sharpe/multiple-testing)→문서화/backlog.

### 렌즈 A — backtester (data_loader/enriched/us_indices/metrics/param_optimizer/report/fomc)
- **데이터 lookahead = NO**: us_indices at_or_before(US 종가 21:00 UTC 게이트 정확, us_indices_loader:31-33)·enriched at_or_before(future row 배제, enriched:66-81)·data_loader(Binance 완성봉). 5627 pytest PASS.
- **metrics net-R = YES**: `pnl_usdt = raw - entry_fee - exit_fee`(simulator:390) → PF/WR. R = pnl/initial_risk.
- **optimizer OOS = YES**: `_split_by_time` 70/30 시간순 walk-forward holdout(param_optimizer:60-66).
- 적발: ⭐S0-A forming-bar(data_loader end_ms=now, close_time 미검증)·S1-A Sharpe √252 고정(거래빈도 무관, TF 비교 부정확)·S1-B multiple-testing(grid 가 고정 holdout 반복평가, deflated-Sharpe 무)·S1-C break-even loss 분류·S2 fee 0.04% vs 실 0.05%·slippage 0.

### 렌즈 B — 리드 read + Codex xhigh /codex-quant (simulator.py 코어)
- ⭐**per-bar lookahead = CONFIRM 안전**(Codex): HTF 닫힌-바 필터 `b.ts+tf_delta<=current_ts`(`_closed_higher_slice`:281-304, bisect_right 경계 test-locked test_imp237:87). primary 바 i 는 `[:i+1]`+자신 close 만(미래 미참조). enriched at_or_before(future 배제).
- **fee/R = CONFIRM net**(simulator:390-394).
- ⭐**forming-bar = REFUTE→S0**(Codex+backtester 합의): data_loader 가 end_ms=now 로 받아 open_time 만 저장(close_time 미검증)→마지막 forming 봉 소비. **라이브 scanner 는 forming drop(IMP-250 market_data:244,319), 백테 로더는 누락 = parity 위반** + 학습루프 피드.
- ⭐**intrabar SL/TP = REFUTE→S1**(낙관): bullish-long/bearish-short 가 TP 우선(`_long_tp_priority`:457-464) — 보수적 SL-first 아님. gap-through 도 SL/TP 지정가 exact fill(:470,483).
- **진입 체결 = REFUTE→S1**: 신호가 exact fill, 슬리피지/미체결/next-open 모델 없음.

### ⭐ 보완 적용 (2건 + 회귀테스트)
1. **forming-bar drop(S0-class 수정)**: `data_loader._drop_forming_tail(candles, interval)` 신설 — `last_open + interval > now → drop`(라이브 IMP-250 parity). cache-hit·download 양 경로 적용(저장 前 drop=캐시 비확정봉 0). 회귀테스트(forming drop·closed 보존·빈입력). 1-bar magnitude·last-only 이나 lookahead class+parity 위반이라 수정.
2. **simulator docstring 정직 caveat**: lookahead 안전성(검증) + *낙관 모델링 가정*(intrabar TP-first·exact fill·fee 0.04%·slippage 0·Sharpe √252·multiple-testing) 명시 → 백테 수치를 ground-truth 오인 방지(SOTA "4.2→0.3 live" 죄악 차단). 핵심 가정을 silent 변경하지 않고 *공개*(스윙 상대비교 전용 caveat 강화).

### 기타 (S1/S2 — backlog, 핵심가정 silent 변경 금지)
| sev | finding | 처리 |
|---|---|---|
| S1 | param_optimizer multiple-testing(deflated-Sharpe/WFE 무) → 학습루프 과적합 위험 | backlog(§6 = Codex sign-off 필요한 신규 게이트 로직, 별도 slice) |
| S1 | Sharpe √252 고정 annualization(TF 무관) | backlog(metrics 정의 변경=과거 비교 영향, 신중) |
| S1 | intrabar TP-first 낙관(보수 SL-first 아님) | 문서화(핵심 모델 가정, 변경=전 결과 변동) |
| S2 | fee 0.04% vs 실 0.05%·slippage 0·funding 미반영 | 문서화 + backlog(fee VIP 파라미터화) |
| FP | safety hook: data_loader:26 `fapi.binance.com/klines` warning | **false-positive** — 공개 klines GET=§2 명시 허용(무인증·무서명, 주문/계좌 아님) |

### 생성 아이디어
1. ⭐**forming-bar drop**(=보완) — 라이브 parity·lookahead 차단. ⭐**정직 caveat 문서화**(=보완).
2. **deflated-Sharpe / WFE 게이트**(param_optimizer): trial count 보정 deflated-Sharpe(≥1.0) + WFE(IS/OOS≥0.5) 채택 게이트 → 과적합 파라미터의 live 오염 차단(SOTA). §6 = Codex sign-off.
3. **체결 현실화 옵션**: `CRYPTO_BACKTEST_CONSERVATIVE_FILL`(SL-first 강제 + slippage bps) 토글 → 낙관/보수 밴드로 net-R 구간 추정.

### 백로그
- deflated-Sharpe/WFE 게이트(§6 Codex) · Sharpe TF-aware annualization · fee VIP 파라미터+slippage 모델 · intrabar 보수 SL-first 옵션 · break-even 분류 문서화.
