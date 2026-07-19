---
type: research
status: active
updated: 2026-07-16
component: 08_manage
---

# 08_manage 자료조사

## 1. 핵심 판단

좋은 포지션 관리는 “21개 if문”이 아니라 **동시에 발생하는 사실을 분류하고 위험 감소 우선순위로 하나의
결정을 내리는 상태기계**다. 구조 무효·청산·보호 실패 같은 hard fact와, 추세 강도·거래량·뉴스 같은 soft
evidence를 같은 scalar에 섞으면 논지가 이미 죽은 포지션을 높은 conviction으로 유지하는 오류가 생긴다.

## 2. legacy 검증

### 재사용할 자산

- `trade/manage/lifecycle_state.py:90-152`: runner/exhaustion을 한 번 분류하는 pure core.
- `trade/manage/manage_conviction.py:79-138`: present factor만 재정규화하는 bounded conviction 합성.
- chandelier, breakeven, partial-exit, adaptive time-stop의 순수 수학 helper.
- `trade/learn/ai_native/schemas.py:90-153`: typed position/request/response의 출발점.
- `trade/learn/ai_native/action_executor.py:281-308`: entry-like fail-closed, exit-like fail-open 방향.

### 확인된 결함

1. Goal §7.2는 구조파괴까지 연속 conviction으로 낮추지만 04 Scenario invalidation 계약은 hard exit다.
2. Goal의 21상황은 이름·priority·동시발화 규칙이 없어 구현자가 다시 다중 if 경로를 만들 수 있다.
3. `secondary_signal.py`는 REVERSE 후 `proceed_to_open=True`를 반환하는 legacy 경로가 있어 신규 반대포지션이
   fresh 03-07을 우회할 위험이 있다.
4. `action_executor.py:249-275,891-906`은 LLM response를 broker/risk_submit까지 직접 연결한다. V3에서 LLM은
   proposal producer여야 하고 08은 ManageIntent만 생성해야 한다.
5. legacy no-retreat와 early tighten guard가 env OFF 가능한 여러 경로로 분산되어 correctness가 mode-dependent다.
6. lifecycle/conviction/TP/giveback/time-stop/secondary resolver가 공유 Position을 각자 갱신해 same-tick stale
   write와 action 중복 가능성이 남는다.
7. UNKNOWN order, partial fill, protected quantity debt가 lifecycle 1급 상태가 아니다.

## 3. 외부 연구 근거

### stop과 regime

Kaminski-Lo는 stop-loss의 stopping premium이 return process에 의존하며 random walk/mean reversion에서는
기대수익을 해칠 수 있고 충분한 momentum에서는 이득이 가능함을 보였다. 따라서 “모든 winner에 같은 tight
trail”은 근거가 없다. regime·momentum·비용 조건부 정책이 필요하다.

- [Kaminski and Lo, When Do Stop-Loss Rules Stop Losses?](https://doi.org/10.1016/j.finmar.2013.07.001)
- [Dai et al., Risk reduction using trailing stop-loss rules](https://doi.org/10.1111/irfi.12328)

후자는 trailing stop이 downside risk를 줄이지만 mean return은 benchmark보다 낮을 수 있고, tight threshold는
transaction cost에 더 취약하다고 보고한다. 관리 목표를 평균수익 증가로 단정하지 말고 payoff tail, drawdown,
turnover, stop-out markout을 함께 측정해야 한다.

### mean reversion과 stop

mean-reverting spread의 optimal stopping 연구는 transaction cost와 stop level이 entry/exit region을 함께
바꾼다는 점을 보인다. 전략 family별 scenario와 management profile의 1:1 연결이 필요한 근거다.

- [Leung and Li, Optimal Mean Reversion Trading with Transaction Costs and Stop-Loss Exit](https://arxiv.org/abs/1411.5062)

### LLM 관리

최근 position-aware LLM 연구는 방향 판단과 risk-aware position adjustment를 분리하고 multi-timescale feedback을
사용하지만, 이는 안전성과 수익성을 증명하지 않는다. 로컬 시스템에서는 typed proposal, deterministic clamp,
append-only replay가 필수다.

- [FinPos: A Position-Aware Trading Agent System](https://arxiv.org/abs/2510.27251)

## 4. 관리 수학

### R 좌표

```text
initial_r_cash = initial_qty * abs(initial_entry - initial_stop)
current_open_r = signed(mark - blended_entry) * current_qty / initial_r_cash
MFE_R = max favorable marked PnL / initial_r_cash
MAE_R = max adverse marked PnL / initial_r_cash
giveback_R = max(0, MFE_R - current_open_r)
```

전략 성과 R과 blended execution R을 구분해 둘 다 기록한다. add 후 분모를 몰래 바꾸면 payoff attribution이
깨진다.

### no-retreat

stop mutation은 `expected_position_version` CAS와 side monotonic 조건을 동시에 만족해야 한다. 읽기와 쓰기 사이
다른 manager가 더 안전한 stop을 설정했으면 stale update는 거부하고 최신 state로 재결정한다.

## 5. 우선순위·idempotency

- classifier output: facts 전체와 source/freshness.
- resolver output: 가장 높은 priority 한 개와 suppressed candidates.
- same frame 재실행은 같은 decision id/result.
- 새 frame이라도 action pending/UNKNOWN이면 새 effect를 만들지 않는다.
- hard event는 hysteresis 없이 즉시; soft regime/lifecycle은 entry/exit threshold를 분리한다.

## 6. add와 reverse

- ladder add는 원래 scenario의 미소비 leg 실행이다.
- pyramid add는 winner에서만 가능한 anti-martingale 후보지만 06 aggregate risk 승인을 새로 받는다.
- 둘 다 price move 자체가 아니라 planned event + thesis intact + protection complete가 필요하다.
- reverse는 두 독립 transaction이다: current EXIT_ONLY terminal proof, then new opposite pipeline. 동시에 처리하면
  unknown partial exit과 반대 entry가 겹쳐 unintended hedge/oversize가 된다.

## 7. 창의적 보완 아이디어

### 채택

1. **Suppression journal**: 선택 action뿐 아니라 우선순위에 밀린 후보와 이유를 기록해 과잉 hard gate를 찾는다.
2. **Protection debt R**: `(open_qty-protected_qty)*stop_distance / equity`를 별도 계측해 manager와 supervisor의
   최우선 debt로 취급한다.
3. **Decision half-life**: soft evidence마다 유효 반감기를 두어 stale news/orderflow가 conviction을 오래 지배하지
   못하게 한다.
4. **Runner survival curve**: MFE 도달 후 여러 trail 정책의 잔존확률과 추가 R을 counterfactual로 기록한다.
5. **Exit regret decomposition**: exit 뒤 markout을 `correct invalidation | premature stop | execution cost |
   missed runner`로 분해한다.
6. **Action friction budget**: 관리 turnover와 fee/funding/impact를 R로 환산해 미세한 잦은 조정을 억제한다.

### 기각

- 구조 무효를 높은 conviction으로 무시.
- 손실이면 자동 add 또는 자동 early cut.
- REVERSE 한 호출로 exit+entry.
- LLM confidence만으로 stop/TP/size 실행.
- 모든 전략에 같은 trail multiplier.
- env OFF로 old manager 복귀.

## 8. 기존 파일 처분

| 자산 | 판정 | 처리 |
|---|---|---|
| lifecycle_state pure core | EXTRACT/EXTEND | V3 lifecycle + UNKNOWN/EXIT_PENDING |
| manage_conviction math | EXTRACT/REWRITE | hard facts 제거, freshness/orthogonal groups 추가 |
| chandelier/BE/R helpers | EXTRACT | typed pure policy로 이동 |
| position_monitor/playbook | REWRITE | classifier/resolver/intent service로 분할 |
| secondary_signal/reverse_exit | REWRITE | EXIT_ONLY + fresh opposite pipeline |
| ActionExecutor broker calls | DELETE-AT-CUTOVER | typed proposal producer와 06/07 path로 교체 |
| env behavior toggles | DELETE/CONSOLIDATE | numeric tuning config만 유지 |
| scattered Position writes | DELETE-AT-CUTOVER | versioned state store/CAS로 통합 |

## 9. AcceptanceSpec

1. invalidation+positive conviction+LLM HOLD 동시 발생도 FULL_EXIT.
2. liquidation/protection debt가 add/TP/hold보다 항상 우선.
3. 같은 tick replay/concurrent resolver가 effect 1개.
4. long/short stop retreat와 stale version write 모두 거부.
5. planned add라도 protection debt/UNKNOWN/negative thesis면 차단.
6. reverse는 exit terminal 전 opposite intent 0.
7. malformed/stale/wrong-position LLM proposal은 deterministic parity.
8. partial exit fill 뒤 residual protection 일치 전 다음 risk increase 0.
9. 모든 effect intent가 06 approval과 07 ledger를 통과.
10. strategy-specific manager/broker/mainnet order path 0.


## 42i-h detector 임계 — 외부 문헌 조사 착지 (2026-07-19, 다출처 교차)

> 결론: ADVERSE/REVERSAL의 **절대 임계 공표 학술 합의 = 부재.** 합의된 것은 구조 원칙 4가지 —
> 구현은 전부 rolling 분포 기반 forward-tuning 다이얼 + paper 실측 캘리브레이션 선행(§7-8②).

1. **OI unwind**: 방향 분해(price×OI 4상한)가 방법론 합의 — long 보유엔 price↓+OI↓만 불리.
   절대 % 금지, 1h ΔOI(코인 단위 — binance_rest가 이미 코인 단위) z≤−2.5~−3 AND 가격 역행.
   15m 창은 근거 全無(노이즈). [BIS WP1087: carry 과밀→그 방향 청산 +22% 실증]
2. **taker flip**: 1.0 교차 트리거 금지(base rate ~절반). 보유 반대 연속 ≥3봉(@5m) AND rolling
   z≤−1.5~−2, **합류 인자 전용**(VPIN 계열은 학계 contested·AUC 0.55 실증 — 단독 사용 반증).
   고변동 국면 게이트 채택 권장(RIBAF 2026 정합).
3. **funding**: **sign-flip 트리거 채택 금지** — 음전 flip은 역사적으로 local bottom과 겹침
   (winner를 바닥에서 죽임). 대신 crowding: 보유 방향 funding ≥30d 95pct(예 0.05%/8h) AND
   가격 역행 시작 → ADVERSE 가중 인자.
4. **REVERSAL confluence**: 캔들 패턴 단독=예측력 없음(crypto 학술 합의 근접). **이질 카테고리
   ≥3 합류 필수**(①상위 TF 반전 패턴+볼륨 확장 ②모멘텀 붕괴 ③flow 인자 1+) → EXIT_ONLY.
   2카테고리면 ADVERSE(PARTIAL)로 강등 — priority.py 2단 구조와 정합.
5. **base rate 통제**: percentile/z 기반이 유일한 문헌-정합 방법(95pct→5%, z−2.5→~0.6%).
   1h ΔOI·taker 연속봉의 실분포는 frame 수집 데이터로 자체 실측 후 확정(미실측=미확정 명시).

출처(대표): BIS WP1087 · Easley/López de Prado/O'Hara VPIN(SSRN 1695596) + Andersen&Bondarenko
반박 · RIBAF 2026 BTC jumps · FRL 2025 multi-source reversal · Glassnode LPOC · Amberdata
$31B deleveraging(단일출처 주의) · CryptoQuant taker 가이드 · Binance funding 공식.
상세·전체 URL = 세션 조사 원문(2026-07-19 researcher 산출).
