# 신호 기반 동적 청산 재설계 — TP 제거, 시나리오를 읽고 관리 (2026-07-22)

> 대표님 확정 방향: "시나리오에서 TP 자체를 없애고 익절 신호를 주게 하라. 단타/스윙, 같은 전략이여도
> 다르다. 시나리오를 읽고 매매에 참고하면서 포지션 관리하게 하라."
> skeleton-first. 이 문서 = 골격. 구현은 아래 슬라이스 순서로.

## 0. 목적 (owner 발화 그대로)

- "시나리오에서 자체를 tp를 없애고 그냥 익절 신호를 주게 하면되는거잖아"
- "단타로 들어갈때, 스윙으로 들어갈때 그리고 같은 전략이여도 다르지 않아?"
- "시나리오를 읽고 매매에 참고하면서 포지션관리 할 수 있도록"

내 해석(분리 표기): 청산을 **가격 목표(TP/RR)**가 아니라 **신호 상태의 함수**로 만든다.
전략은 시나리오에 "이 셋업의 청산 신호가 무엇인가"를 선언하고(TP 가격 아님), **단일 관리 경로**가
그 선언 + 매 tick 측정된 신호 강도 + 스타일을 읽어 동적으로 스케일아웃한다.

## 1. 진단 (실측 근거 — 왜 지금 안 되나)

| 병 | 근거 (file) |
|---|---|
| 시나리오가 TP 를 **강제** | `scenario/models.py` `PayoffPlan.__post_init__`: `if not targets: raise "payoff plan requires a target"` |
| `style` 이 관리에서 **죽음** | manage/*.py 전수: `style` 은 `intent.py:294` 저널에만. 로직 미사용 |
| 신호 약화가 **스톱만** 조임 | `priority.py`: EXHAUSTION_GIVEBACK/HEALTHY_PULLBACK → TIGHTEN_STOP. PARTIAL_EXIT 은 TP1_REACHED(미리 정한 가격 도달)에서만 |
| 관리가 시나리오를 **안 읽음** | `manage_execution.py:1563~` : candidate 에서 invalidation/TP1/expiry/time_budget **스칼라 4개만** 추출. thesis_plan·style·청산신호 미소비 |

있는 것(재사용): 매 tick `momentum_value`·`structure_value`·`favorable_r`·`max_favorable_r` 측정됨
(`manage_execution.py:1024`). 부분익절(`tp1_scaleout_fraction`)·트레일(`runner_trail_stop`) 존재.
관리는 **단일 경로**(strategy_id 분기 없음). candidate 전체가 프레임 빌드 시점에 이미 가용.

## 2. 핵심 설계 — `ExitPolicy` (TP 대체)

시나리오가 TP 가격 대신 **청산 정책**을 선언한다:

```
ExitPolicy:
  thesis_kind: MOMENTUM | MEAN_REVERSION | CONTINUATION
      # "신호 소진"의 정의가 셋업마다 다르다:
      #   MOMENTUM(돌파/임펄스)      소진 = 모멘텀 정체. 첫 정체에 크게 확정.
      #   MEAN_REVERSION(페이드)     소진 = 평균 도달 / 모멘텀 반전. 공정가 접근하며 확정.
      #   CONTINUATION(추세눌림)     소진 = 구조 이탈 / 큰 상승 후 exhaustion.
  style: SCALP | SWING
      # 청산 성격(민감도·되돌림 관용):
      #   SCALP  첫 약화에 크게·빨리. 되돌림 관용 0(단타엔 되돌림=신호 죽음). 시간예산 짧음.
      #   SWING  되돌림 관용(HEALTHY_PULLBACK=홀드). 구조 깨짐/실증 소진에서만. 인내.
  structural_ceiling: Optional[band]
      # 주문이 아니라 맥락. 러너(마지막 물량)가 닿으면 참고. TP 아님.
  runner_fraction: float   # 신호 살아있는 동안 끝까지 들고 갈 비율
```

`style` 은 전략 고정이 아니라 **진입 시 맥락으로 결정**(HTF 정렬·변동성·TF). A5 가 HTF 정렬이면 SWING,
정렬 없이 버스트만 타면 SCALP. → 같은 전략이 상황따라 단타도 스윙도.

## 3. 단일 관리 경로가 읽는 법 (시나리오를 읽고 관리)

매 tick:
1. 시나리오의 `ExitPolicy` 를 프레임에 실어 관리로 전달(지금 스칼라 4개 → 정책 객체 추가).
2. `thesis_kind` 별로 **신호 건강도** `signal_health ∈ [0,1]` 계산 (측정된 momentum/structure/favorable_r 로):
     MOMENTUM     health = 모멘텀이 진입 대비 유지되는 정도
     MEAN_REVERSION health = 공정가까지 남은 거리(가까울수록 낮음)
     CONTINUATION  health = 구조 유지 × 추세 정렬
3. `signal_health` 하락 + 수익 중 → **PARTIAL_EXIT**(익절폭 = 하락폭 × 수익 × style 배수).
   가격이 TP 에 닿아서가 아니라 **신호가 죽어서** 익절.
4. `style` 이 민감도 결정: SCALP 은 작은 하락에도 크게, SWING 은 큰 하락에만.
5. 러너는 `signal_health > 0` 인 동안 홀드, structural_ceiling 은 참고만.

핵심: 전략별로 관리를 안 박는다. 전략은 `ExitPolicy` 를 **선언**하고, 관리 로직은 **단일**이되
그 선언으로 **파라미터화**된다. = "시나리오를 읽고 참고하며 관리".

## 4. 슬라이스 (skeleton-first, 거동 보존하며 갈아엎기)

- **S1 스키마**: `PayoffPlan.targets` 선택적 허용 + `ExitPolicy` dataclass 신설(scenario/models).
  검증: 기존 시나리오 전부 통과, TP-less 시나리오 생성 가능. 거동 불변(소비자 미배선).
- **S2 관리 전달** ✅ (2026-07-22): `_assemble_frame` 가 `candidate.payoff.exit_policy` 를 읽어
  `PositionSnapshot.exit_policy` 로 실음(원-시나리오 기하 옆, 매 tick 1회 읽기). 미선언=None →
  거동 byte-identical. 검증: 신규 delivery 테스트(`test_frame_carries_scenario_exit_policy`) +
  전 스위트 3004 passed. 소비는 S3/S4.
- **S3 신호 건강도** ✅ (2026-07-22): `manage/signal_health.py` — pure `signal_health(policy, ...) →
  [0,1]|None`. MOMENTUM=max(0,momentum)(첫 정체=0) · CONTINUATION=structure_floor×trend_ramp(되돌림
  관용) · MEAN_REVERSION=진입→structural_ceiling 남은거리(공정가 도달=0, 없으면 momentum proxy).
  결측=None(abstain). 89 테스트 + 전 스위트 3093 passed. **2-lens REFUTE(quant+safety) 진행중**
  → findings S4 배선 전 반영. 소비는 S4.
- **S4 신호 청산 배선** ✅ (2026-07-22): `manage/signal_exit.py` 신설 + `SIGNAL_DECAY` situation(P3
  PARTIAL_EXIT). **stateless 건강도-비례 ratchet**(peak-health 내구상태 불필요 — open_quantity가 메모리):
  `desired = runner + (1−runner)·health`, 수익 중일 때만 open을 target까지 감축, 자연 latching(되사기
  없음). 6계약 전부 잠금: ①favorable_r>0(승자만) ②exit_policy None시 signal_health 미호출 ⑤F2 resolver
  우선(SIGNAL_DECAY P3 > TREND_ALIVE P4) + ADD 포지션(open>initial) abstain + partial_ceiling(runner 보존)
  + dust floor. service.py: health 1회 계산→facts 합류→geometry 분기. manage_execution: exit_policy 있으면
  take_profit_1 억제(단일 경로) + 빈 targets guard(S1 IndexError 봉합). SIGNAL_DECAY∩TP1_REACHED 상호배타
  문서화. **S6 전까지 inert**(exit_policy 생산자 0 → 전 시나리오 byte-identical). 49 테스트 + 전 스위트
  3149 passed. **2-lens(liquidation_logic) + 독립스택(grok/deep-review) 진행 예정** → S6 전 반영.
- **S5 스타일 캘리브레이션** ✅ (2026-07-22): 두 파트.
  - **A 민감도 곡선**: ratchet target = `runner + (1−runner)·health**γ`. γ=style별 지수 — SCALP γ=2.0
    (첫 약화에 steep=크게), SWING γ=0.6(early flat=되돌림 관용), **둘 다 h=0서 runner 도달**. 중립 γ=1.0=
    S4 선형(하위호환). `style_gamma(exit_policy.style, config)`가 **ExitStyle enum 바인딩(계약 3 준수 —
    legacy candidate.style 절대 미사용, grep 검증)**. classify+geometry 동일 γ(무drift). SignalExitConfig
    scalp_gamma>swing_gamma>0 검증. 부호 원칙(>1 공격·<1 관용), 크기는 09 IC forward prior.
  - **B 스타일 결정**: `scenario/models.determine_exit_style(htf_trend_aligned, volatility_shock)→ExitStyle`
    순수 함수(scenario 계층 — manage 아님, cycle 방지). HTF 추세 정렬+저변동=SWING, 그 외(버스트·chop·
    vol_shock)=SCALP. 대표님 §2 "같은 전략이 상황따라 단타도 스윙도" 물질화. **S6 materializer가 birth
    frame 맥락으로 호출**해 ExitPolicy.style 스탬프.
  - 14 테스트(γ 단조·SCALP>SWING·runner 도달·관용·2×2 truth table) + 전 스위트 3165 passed.
  - **검수**: S5는 검증된 S4 ratchet의 bounded 확장(γ 지수·순수 결정)이라 자체 2-lens 생략, **S6 pre-go-live
    통합 2-lens + 독립스택(grok/deep-review)에 포함**(S4 렌즈 권고 — 완성 시스템 일괄 검수). 계약 3 self-verify 완료.
- **S6 전략별 ExitPolicy 선언** ✅ 구현 완료 (2026-07-22, 🔒 go-live 2-lens 검수 중):
  **18 weapon 전부 선언** — thesis_kind 매핑(researcher detector 검증): MOMENTUM=3(B/BM1/BM2, runner 0.2) ·
  CONTINUATION=8(A/A5/A6/BM3/C1/C2/L1/L3, 0.35) · MEAN_REVERSION=7(L2/L4/RF1/RF3/RF4/RF6/S, 0.15).
  각 blueprint에 `thesis_kind`+`runner_fraction` ClassVar(colocated, 3 병렬 에이전트). materializer가
  `_build_exit_policy`로 조립·stamp: **style=determine_exit_style(htf_trend_aligned=(CONTINUATION∧regime
  TREND), volatility_shock=VOL_SHOCK)** — regime 무방향성으로 reversal 오분류하는 naive 'regime TREND'
  회피(reversal=MEAN_REVERSION이라 절대 SWING 안 됨). structural_ceiling=targets[0].band(MEAN_REVERSION
  공정가). **targets 유지**(sizing/edge/geometry 보존), entry_execution이 exit_policy시 **실제 TP 주문 스킵**
  (진짜 TP 제거 — S4는 manage partial만 억제했음). 미선언 weapon=None(graceful, byte-identical).
  end-to-end 검증: RF1 materialize→exit_policy(MEAN_REVERSION·0.15·range-mean ceiling). _build_exit_policy
  9 테스트 + 전 스위트 3174 passed. **go-live라 통합 2-lens(safety+quant, S4 재확인 계약 P3 tiebreak·
  partial_ceiling 포함) + 독립스택(grok/deep-review) 필수 → S7 재기동 전.**

  **S6 go-live 검수 결과:**
  - **safety-auditor (완료 2026-07-22):** S0 잔존=0, 미차단. red line 전부 코드 확인 — 스톱은 TP와 독립·먼저
    arm(포지션 무보호 불가), SIGNAL_DECAY(P3) hard fact 못 이김, TP1 억제는 소프트만(invalidation/guard/stop
    불가촉), style은 손실 포지션에 무효과(winners-only). forward 3건:
    ① **C1 (S2):** CONTINUATION 선언이 materializer docstring 근거("reversal은 MEAN_REVERSION이라 SWING 불가")를
       거짓으로 만듦 — C1은 reversal-이름 CONTINUATION(breakdown 지속). 안전은 winners-only+hard-lines가 bound →
       **docstring 근거를 실제 불변식으로 교정**. C1=CONTINUATION은 semantics 맞음(target=하위 구조선, mean 아님).
    ② **geometry.py:15 (S2):** targets[0] 무조건 read — S6가 targets 유지라 inert, TP-less 미도달(향후 guard).
    ③ **stale docstring (S3):** entry/exit lane "TP leg" 주석 — signal-exit single-leg 반영.
  - **quant-reviewer (완료 2026-07-22):** S0 잔존=0. **하지만 critical S1(go-live gate) 발견 → 즉시 수정**
    (safety 렌즈+내 S4 "benign" 예측이 놓친 것):
    - **S1 fix-now — REGIME_TRANSITION이 신호 ratchet 영구 무력화 + runner SL 재동결:** 내 재확인 계약⑦
      "SIGNAL_DECAY∩REGIME co-fire benign, 자기교정" = **거짓**. REGIME_TRANSITION은 **level-triggered**
      (current≠birth regime인 동안 매 tick 발화). MEAN_REVERSION 페이드의 정상 청산(range→trend)이 바로
      regime transition → 알파벳순("regime"<"signal")으로 매 tick REGIME 당선 → tp1_scaleout 1회 capped
      partial → `_cap_partial_reduce` exhausted→HOLD → **신호 ratchet 영영 안 돌고 runner SL 동결(c527 결함
      재현)**. 7 MEAN_REVERSION weapon에 최악. **고침 = resolver 정렬키에 SIGNAL_DECAY 우선 tier**(P3
      PARTIAL 동률서 SIGNAL_DECAY 먼저; P2 forced-reduce는 여전히 priority로 이김). 안전(cap 우회·self-latch
      후 REGIME trail 재개). 회귀 lock + end-to-end 테스트 2개. **전 스위트 3176 passed.**
    - **S2 defer(calibration/learning-loop, feedback_run_on_paper):** ①C1 SWING 불변식 구멍(regime 무방향
      →counter-trend CONTINUATION이 SWING 될 수 있음, winners-only+hard-lines가 bound — **materializer
      docstring 근거 실제 불변식으로 교정 완료**, side-aware regime 게이트는 follow-up) ②target-reward
      over-sizing(sizing은 targets[0] 보상 쓰나 실청산은 signal-driven, SCALP γ=2 조기 shed→실R<target R→
      과대사이징 — 학습루프가 signal-exit-aware 보상으로 귀인) ③uniform runner 0.15가 full-close 페이드
      (RF1/3/4/6)서 공정가 15% 초과 홀드(per-weapon runner override follow-up) ④B thesis_kind MOMENTUM vs
      CONTINUATION 재검(페이퍼 데이터). ⑤MOMENTUM/MR는 절대 SWING 안 됨=의도.
    - **S3 note:** stale "TP leg" docstring(entry/exit lane, cosmetic — 코드는 정확) follow-up.
    - **rejected(검증 안전):** MEAN_REVERSION 거리 degenerate·short 부호·crash·TP1 double·lookahead·kill-bypass.
  - **→ 2-lens(safety+quant) 완료·S0=0·critical S1 수정 반영.**
  - **grok 독립 교차검수 (모델-독립, 완료 2026-07-22):** **S0=0, go-live blocker 없음.** 5개 load-bearing
    주장 전부 CONFIRM(스톱 독립·lattice P3 아래·SIGNAL_DECAY tiebreak[REGIME뿐 아니라 EVENT_WINDOW도
    올바르게 이김]·winners-only·lookahead/leak/kill-bypass 0). 2건 advisory 즉시 수정:
    - **runner_fraction=0 Zeno 지뢰(latent) 수정:** cap 우회 + runner 0 → desired 0 → 잔량 geometric
      dust nibble(cap이 막던 바로 그것). 현행 무해(전 weapon ≥0.15)이나 미래 함정 → **signal_exit_fraction이
      runner>0 요구(0이면 abstain)**. 테스트 추가.
    - **structural_ceiling 의미 docstring 교정:** S/RF3/RF4/RF6는 targets[0]가 통계적 mean 아니라 nearest
      구조 target(반전 목적지). 거동은 정확(각 weapon 자기 목적지서 bank)하나 "공정가/fair-value" 표현이
      부정확(Claude 두 렌즈가 prose 신뢰한 shared-blind) → signal_health docstring "반전 목적지(weapon별
      POC/mean 또는 구조선)"로 정직화.
    - style directionality·C1/BM2 thesis_kind는 grok도 defensible 판정(18/18 coverage 확인).
  - **전 스위트 3177 passed. 3채널 검수(safety+quant+grok) 전부 S0=0.** deep-review는 미실행(3채널로 충분 판단).
  --- 원 설계 노트 ---
  **18 weapon**(15 아님 — A5/A6/A/BM1~3/B/C1/C2/L1~4/RF1/3/4/6/S). 설계 = **materializer-stamp**:
  - **weapon 선언**: 각 blueprint에 `thesis_kind`(ClassVar) + `runner_fraction`(ClassVar) 추가(2줄/weapon).
    thesis_kind 매핑은 researcher가 detector 의미로 판정(burst/breakout=MOMENTUM · fade/mr/reversal/magnet=
    MEAN_REVERSION · pullback/continuation/bounce/reclaim=CONTINUATION, 이름 아닌 detector 검증).
  - **materializer가 조립**(materialize_scenario, market_overlays stamp과 같은 `replace` 지점 line 162,
    input_digest 후라 idempotency 불변): ExitPolicy(thesis_kind=blueprint 선언, **style=determine_exit_style(
    htf_trend_aligned=primary_regime is TREND, volatility_shock=VOL_SHOCK in overlays)**, runner_fraction=
    blueprint 선언, structural_ceiling=MEAN_REVERSION이면 targets[0].band). 스타일은 진입 맥락(regime)으로 결정.
  - **⚠️ TP 제거 = 신호경로가 청산 소유 (targets는 유지)**: 실측 발견 — `entry_execution.py:755-774`가
    체결 시 targets[0]에 **실제 TP 주문**(full-close OCO) 배치 = S4가 안 막은 가격-목표 청산. `geometry.py:15`은
    targets[0] 무조건 검증. → **targets 드롭 안 함**(geometry·sizing·edge·structural_ceiling 소비자 보존),
    대신 **entry_execution이 exit_policy 있으면 TP 주문 스킵**(신호경로가 청산 소유). manage TP1은 S4서 이미 억제.
    결과: target = sizing/edge 기하(청산 트리거 아님), exit_policy = 청산 트리거(정합 분리).
  - **검수**: go-live 슬라이스라 **통합 2-lens + 독립스택(grok/deep-review)** 필수 + S4 재확인 계약
    (P3 tiebreak REGIME co-fire·partial_ceiling). thesis_kind 오분류 = MEAN_REVERSION 좌표 오류 → S1 위험.
- **S7 라이브 검증** 🟡 진행 (2026-07-22 17:34, 대표님 조건부 승인 — 노이즈/급락 우려 실코드 검증 후):
  - **대표님 3대 우려 실코드 답변:** ①"1초만에 본절" 불가 — manage tick=5초·momentum/structure는 **마감봉만**
    (`_validate_closed_bars`)·SIGNAL_DECAY=PARTIAL(전량 아님·partial_ceiling runner 보존)·winners-only
    ·본절 스톱은 별개 favorable_r≥1.0R. ②TP 기준 구간=MEAN_REVERSION structural_ceiling 세팅됨(각 무기 목적지).
    ③노이즈 완충 있음(마감봉·부분·수익중·dust floor·tanh)이나 **N봉 확인 게이트는 없음(단일봉 반응=의도적
    "첫 정체에 크게")** → 오프라인 추측 아닌 **페이퍼 관측으로 판정**(feedback_run_on_paper).
  - **재기동 실행:** 구 런타임(PID 37246, 구 코드) SIGTERM 정상종료 확인 → S6 코드로 신규 기동(PID 65742).
    boot-reconcile OK(reconciling→running)·scan 6심볼 healthy·materialized=2·기존 4포지션 old-path 복귀.
  - **✅ S6 stamp 라이브 검증(read-only store probe):** 신규 시나리오가 exit_policy 정확 탑재 —
    MEAN_REVERSION(runner 0.15·scalp·structural_ceiling) · CONTINUATION(0.35·scalp·ceiling). 기존 포지션은
    old-path grandfathered(exit_policy 부재→신호청산 미적용, TP/구 관리로 마감).
  - **⏳ 실발화 관측:** Monitor(b4gq3e00m) — logs/v3_runtime.log에서 `situation=signal_decay` + crash 시그니처
    감시. 신규 포지션이 수익 중 신호 소진 시 발화 예정. 노이즈 과반응 여부도 여기서 실측 → 있으면 확인 게이트 추가.

각 슬라이스: 자료조사→구현→pytest→2-lens(위험 영역)→라이브. TP 제거는 리스크-감소 방향이나
청산 방식 근본 변경이라 review_priority(liquidation_logic) 2-lens 필수.

### 4-A. S3 검수 결과 + S4/S5 계약 (강제 반영 대상)

**S3 signal_health 2-lens REFUTE:**
- **safety-auditor (완료 2026-07-22):** S0 잔존=0. 모듈 자체 clean — 순수·결측 abstain(0.0 조작 아님)·
  방향 정확·하드라인 불가촉. div0/PriceBand 기형/bool 입력 전부 guard 확인. → S3 계산기 그대로 유지.
- **quant-reviewer (완료 2026-07-22):** S0 잔존=0. 단조·SHORT 부호·div0·NaN·underwater clamp·경계
  전부 REJECT(정확). **F1 accepted 1건 → S3에서 즉시 수정 완료:** MEAN_REVERSION이 momentum/structure는
  `_finite`로 검증하나 mark/entry는 raw로 통과 → 손상된(non-finite) mark가 proxy로 fall-through해
  "alive" health(1.0 스파이크) 조작(= S4 decay 계열에 스퓨리어스 스케일아웃 주입, 유일 비단조 균열).
  고침 = 선언된 ceiling이 있으면 mark/entry도 `_finite` 게이트, 손상 시 abstain(proxy는 진짜 무-좌표만).
  테스트 3+1건 추가. **F3(fail-closed 안전, note) → 닫힌-enum 커버리지 테스트 추가**(미래 4번째 kind가
  None 반환 시 스위트 실패). → S3 계산기 검수 통과.

### 4-B. S4 검수 결과 + S6 재확인 계약

**S4 signal-exit 2-lens REFUTE (liquidation_logic):**
- **safety-auditor (완료 2026-07-22):** S0 잔존=0. 4대 red line 전부 보존 — SIGNAL_DECAY(P3)은 모든
  hard fact(P0~P2) 아래, flatten 불가(partial_ceiling·no FULL_EXIT), 손실 청산 불가(favorable_r>0),
  라이브 tick raise 불가(전 경로 abstain·geometry recompute arg-identical). take_profit_1 억제는 소프트
  TP1만 무력화(guard·invalidation·current_stop 불가촉). 빈/wrong-side targets guard 확인. → 진행 승인
  (단 breadth pre-pass, sign-off 아님 — 독립스택 필요).
- **quant-reviewer (완료 2026-07-22):** S0 잔존=0. ratchet 경계·SHORT 부호·NaN·winners-only·dualization
  crash 전부 REJECT(정확). **하지만 load-bearing 결함 A/B 발견 → 즉시 수정 완료** (safety 렌즈가 놓친 것):
  - **A/B (S1 accepted):** 내 stateless ratchet 가정이 기존 `_cap_partial_reduce`(fraction-of-residual
    Zeno 가드 — 첫 발화에 floor 못박고 "1 에피소드/포지션")와 충돌. SIGNAL_DECAY 이 progressive 못 하고
    (B), capped-no-op 상태로 P3 선출 계속 이겨 runner 트레일(EXHAUSTION/TREND/BREAKEVEN) 영구 억제 →
    **frozen SL**(A). **고침 = SIGNAL_DECAY 은 `_cap_partial_reduce` 우회**: 절대-타깃 ratchet 이 스스로
    bound(desired≥runner=runner floor)·self-latch(open≤desired시 미발화→트레일 재개). Zeno 없음(절대타깃,
    geometric-to-dust 아님). open_quantity 가 메모리.
  - **C (S2 accepted):** `open>initial` ADD 게이트가 partial-then-ADD(open≤initial) 놓침 → ratchet 이
    ADD leg shed. **고침 = 내구 `has_filled_add`(filled_add_rung_ids) 게이트**(exit_policy 있을 때만 read →
    S6 전 비용 0). ADD 포지션은 트레일/하드라인 소관.
  - **D (S3 note):** classify(`initial<=0`) vs geometry(truthiness) 가드 폼 상이 → 통일(desync 잠재 봉합).
  테스트: A/B 통합(spy로 `_cap_partial_reduce` 미호출 + 실감축 확인)·Fix-C 순수 — 전 스위트 3151 passed.
  → S4 계산기+배선 검수 통과(2-lens S0=0, A/B/C/D 반영). 독립스택(grok/deep-review)은 S6 전 교차.

**S6 재확인 계약 (safety forward findings — 라이브 되기 전 잠금):**
7. **P3 tiebreak fraction-source (benign·inert):** SIGNAL_DECAY가 REGIME_TRANSITION(둘 다 P3
   PARTIAL_EXIT)과 co-fire 시 `situation.value` 알파벳순("regime"<"signal")으로 REGIME이 tiebreak을
   이겨 fraction이 `signal_exit_fraction`이 아닌 `tp1_scaleout_fraction`이 됨. 무해(둘 다 runner 남김·
   다음 tick 자기교정·same_priority_floor로 TIGHTEN 강등 방지)하나 신호 ratchet이 그 co-fire서 fraction을
   구동 못 함. S6서 라이브 될 때 재확인 — 신호가 fraction을 구동해야 하면 SIGNAL_DECAY에 P3 tiebreak
   우선 부여(또는 firing facts에 SIGNAL_DECAY 있으면 신호 fraction 사용). EVENT_WINDOW는 NO_PRODUCER라
   실 co-fire 불가(REGIME만 라이브).
8. **partial_ceiling >0.9999 config edge (uncertain):** 기본 0.90서 unreachable·env 미노출(S6-inert).
   S5/S6가 partial_ceiling을 튜닝 노출하면 그때 하드닝(residual<DUST → build_reduce_directive raise).

**추가 S4 계약 (S3 quant forward findings):**
5. **F2 — resolver 우선순위:** MOMENTUM health(정체 시 0)이 soft_facts TREND_ALIVE(momentum≥0=hold)와
   같은 tick에 상충. S4 resolver는 MOMENTUM-kind 포지션에서 signal_health를 TREND_ALIVE보다 우선시키거나
   soft_facts를 thesis_kind로 게이트해야 함(정체 돌파가 "hold"와 "scale out" 동시 지시되는 것 방지).
6. **MEAN_REVERSION 상관 주의:** S4 `health-drop × profit`에서 MR은 health-decay와 profit이 둘 다
   distance-to-fair를 추적 → 상관(공정가 근처서 banking 가속). 의도된 feature일 개연 크나 S4 캘리브레이션서 인지.

**S4/S5 배선이 반드시 강제할 계약 (safety 렌즈 forward findings — 테스트로 잠근다):**
1. **S4 PARTIAL_EXIT 은 `favorable_r > 0` 게이트 필수** (A+ 기준 5 "승자만 스케일아웃"). signal_health 는
   손실 포지션에서도 0.0 을 낼 수 있다(MOMENTUM 정체+수중 · MEAN_REVERSION momentum-proxy 경로).
   "수익 중" 불변식은 계산기가 아니라 **S4 게이트**가 소유 → 미게이트 시 손실 포지션이 나쁜 가격에 청산.
2. **S4 는 `exit_policy is None` 일 때 `signal_health` 호출 금지** (비-ExitPolicy 에 ValueError). 호출 전
   `policy is not None` guard — 미선언(TP-less 아닌 legacy) 포지션마다 manage tick 이 raise 하는 것 방지.
3. **S5 는 `exit_policy.style`(ExitStyle enum) 을 읽는다. 절대 legacy `candidate.style`(str) 아님.**
   두 필드가 같은 "scalp"/"swing" 토큰을 담을 수 있어 오배선이 "그럴듯하게 작동"하나 의미가 틀림
   (S2 latent_coupling). S5 는 enum 을 바인딩.
4. S4 wiring 슬라이스는 독립 스택(`/deep-review` liquidation + grok/indie)으로 추가 교차(Claude breadth
   pass 는 sign-off 아님).

## 5. 경계·불변식 (건드리지 않음)

실거래 차단·kill_switch·무효화(STRUCTURAL_INVALIDATION=하드 청산)·청산버퍼·no-retreat 는 교체 대상
아니라 교체의 제약. 신호 청산은 이것들 **위에** 얹힌다(하드 안전선이 항상 우선).

## 6. A+ 기준 (완료 시 참일 것)

1. TP-less 시나리오가 스키마상 가능하고, 최소 1 전략이 TP 없이 매매됨.
2. 관리가 시나리오 ExitPolicy 를 실제로 읽어 로그/저널에 인용.
3. 신호 약화(momentum 하락)가 라이브에서 PARTIAL_EXIT 을 발화(TP 도달 아님).
4. SCALP 과 SWING 이 같은 신호 하락에 다른 익절폭을 냄(실측 대조).
5. 하드 안전선(무효화·kill·청산버퍼)이 신호 청산보다 항상 우선(테스트 잠금).

---

## 7. 라이브 실사고 진단 정정 (2026-07-22 저녁 — 실 저널 데이터 대조)

> **⚠️ 밴드에이드 회피 사고 기록.** "봇 재가동 후 divergence 홍수 + 3분만에 축소" 실사고를 처음에 **signal_decay 문제로 오진**하고 per-bar 게이트를 만들었으나, **실 저널(learning.sqlite3) 5362 결정 대조로 오진 확정 → 게이트 revert.** 3채널 검수(grok+safety-auditor+quant-reviewer) 전부 "게이트 안전(S0/S1 없음)"이라 했으나, quant-reviewer가 독립적으로 `frame_id`가 닫힌봉 해시가 아니라 **30s scan-capture 해시(live mark 포함)** 임을 밝혀 게이트의 "closed-bar" 근거가 거짓임을 확인(내 실측과 일치).

**실 저널 3대 사실 (실측):**
1. **signal_decay 정상.** 6 발화 전부 capture(30s)당 1회, open_quantity 단조 감소로 latch. **signal_decay divergence = 0건.** → per-bar 게이트는 no-op. **Revert.**
2. **divergence 54건 전부 `tighten_stop`** (trend_alive 21·scenario_expired 18·time_budget 8·healthy_pullback 7). 트레일의 crash-replay 재드라이브 아티팩트(fail-soft — 더 보호적인 스톱 항상 보존). 07-21 49건·07-22 5건 = 산발(홍수 아님), **내 반복 재시작이 증폭.** signal-exit과 무관·매매안전 무관.
3. **over-scaling "3분만에 축소" = MEAN_REVERSION fade.** DOGEUSDT short가 fav_r 0.099/0.111/0.117/0.282(전부 <0.5R proof floor)에서 90초에 85% 뱅크(runner 15%까지). MR이 proof gate **면제**(내 이전 수정 — close-target fade의 max R가 작음)라, 목적지가 ~0.14R로 가까운 fade가 70% 이동 시점에 대부분 뱅크. **진짜 over-scaling 뿌리.**

**확정 조치:**
- ✅ per-bar signal_decay 게이트 revert (no-op·거짓 근거).
- ✅ **churn 수정 유지·검증됨** — 시계 청산(scenario_expired 7 + time_budget 12 = 19 full_exit)이 "청산하고 다시 매수" 뿌리. exit_policy 시나리오는 시계 억제(하드선은 유지). 3채널 S0/S1=0.
- 🔲 **MR over-scaling** — proof gate 전면 면제 → 부분 floor로 완화 결정 대기(대표님 판정).
- 🔲 divergence(tighten_stop) — 별도 scoped 조사(benign·선순위 아님).
