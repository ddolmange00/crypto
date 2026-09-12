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

## 2026-07-26 — TP/SL 좌표를 전략별 판단 개시 구역으로 쓰는 계약

### 조사 질문

고정 가격 도달을 곧바로 청산으로 번역하지 않고, 기존 전략 논제·구조·모멘텀과 함께 보유·부분익절·
추가진입을 판단하게 만들되 하드 안전선을 훼손하지 않는 일반 계약은 무엇인가.

### 외부 근거와 채택 판정

1. **Gârleanu & Pedersen, Dynamic Trading with Predictable Returns and Transaction Costs (JF 2013)** —
   거래비용 아래 최적 포지션은 매 순간 목표 포지션으로 전량 점프하지 않고, 예측 신호의 지속성과 비용을
   반영해 움직이는 aim portfolio 쪽으로 부분 조정한다. **채택:** 좌표 도달은 독립 청산명령이 아니라
   상태 사실이며, 기존 신호 health·구조 증거가 실제 축소/보유를 결정한다.
   <https://doi.org/10.1111/jofi.12080>
2. **Leung & Zhang, Optimal Trading with a Trailing Stop (2017)** — trailing stop은 재량적 최적청산과
   별개의 확률적 hard constraint이며, 최적청산이 stop보다 먼저 일어날 수 있다. **채택:** 판단 구역과
   resting SL을 분리한다. 구역 사실은 P4지만 실제 invalidation·청산버퍼·kill은 P0/P1로 계속 우선한다.
   <https://arxiv.org/abs/1701.03960>
3. **NautilusTrader execution architecture** — 전략 명령도 risk/execution 계층을 거치는 분리 구조를
   둔다. **채택:** weapon 또는 zone classifier가 broker를 부르지 않고, 모든 mutation은 기존
   `08 -> (06) -> 07` 경로만 사용한다. <https://nautilustrader.io/docs/latest/concepts/execution/>
4. **QuantConnect LEAN RiskManagementModel** — 포트폴리오 목표와 위험 조정 모델을 분리한다.
   **보조 채택:** 판단 사실과 실행 mutation을 분리하는 구조적 참고로만 사용하며, LEAN의 구체 임계는
   이 프로젝트 권위가 아니다.
   <https://www.quantconnect.com/docs/v2/writing-algorithms/algorithm-framework/risk-management/key-concepts>

### 로컬 실코드 대조

- 18개 활성 weapon은 이미 `ExitPolicy.thesis_kind`를 선언한다(MR 7 / CONT 8 / MOM 3).
- `structural_ceiling`은 현재 MR signal-health만 소비하고 CONT/MOM에서는 inert다.
- P3 `SIGNAL_DECAY`·`PROFIT_BARRIER_REJECTION`, P4 trail/HOLD, P5 ADD와 augmentation lane이 이미
  존재한다. 따라서 새 전략별 action 플러그인은 중복 주문경로가 된다.
- `InvalidationSpec`은 hard `boundary`와 전략이 산출한 `noise_buffer`를 함께 보유한다. 이 둘로
  loss-side 판단 좌표를 만들 수 있어 새 임의 퍼센트/ATR 다이얼이 필요 없다.

### 채택 계약

- `TARGET_ZONE_REACHED`: `ExitPolicy.structural_ceiling`의 진입측 경계에 닿으면 P4 HOLD 사실을 낸다.
- `INVALIDATION_ZONE_APPROACHED`: `boundary`에서 `noise_buffer`만큼 진입 쪽인 좌표에 닿으면 P4 HOLD
  사실을 낸다. buffer=0이면 경계와 같고, 기존 닫힌봉·결정성·reclaim 확인 동안 판단 사실만 남는다.
- P3 신호소진/구조거절은 부분익절, P4 건강한 추세는 trail/HOLD, 검증된 P5 add는 기존 augmentation으로
  함께 조립된다. P0/P1 hard 사실은 항상 이 사실들을 제압한다.
- 구형 `exit_policy=None` 시나리오는 기존 `TP1_REACHED -> PARTIAL_EXIT` 거동을 유지한다.

### 기각

- weapon이 `HOLD|PARTIAL|ADD` 실행 액션을 직접 선언하는 `ZoneJudgmentPolicy`: 전략=의견 생산자 경계를
  깨고 현재 resolver/augmentation을 복제하므로 기각.
- SL 자체를 없애거나 zone 판정으로 resting SL·liquidation·kill을 늦추기: 안전 불변식 위반으로 기각.
- 목표/손절 근접 임계를 새 고정 퍼센트 또는 env 토글로 추가: 기존 구조 band/noise 계약을 두 갈래로
  만들므로 기각.

## 2026-09-11 관리 경제단위·극값 측정 감사
[통합 연구](../../pipeline/results/session_20260911_algorithm_research.md) §4.1·4.6~4.9. exit_review의 BlendedR/EntryR 포획률 불일치 재현, Desk ADD 미산출 방어는 이미 존재. 결정 표본 MAE, 펀딩 제외 손익분기, conviction 상대 감쇠를 구분했다. 관리 기존215테스트 및 순수 반례 확인. 정책과 소스는 미변경; S13/S14/S15 후속 설계 입력.


### 2026-09-11 연구 보강 반영

기존 `pipeline/results/session_20260911_algorithm_research.md` 보강: 계좌 대사·경제 단위, intent 이후 의미 계약, 기존 취소/재시작/OCO 및 maker MODEL 구현 대조, 데이터별 coverage·공식 문헌 정정, 발견별 증거 단계와 재현 bundle. 기존 방어 부재·maker 영구 무표본 주장은 기각. 운영/측정/연구 우선순위를 분리했으며 알고리즘 구현 상태는 변경하지 않음. root 기존 계약 테스트 276 passed.
