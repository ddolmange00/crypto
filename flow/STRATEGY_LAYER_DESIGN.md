# STRATEGY_LAYER_DESIGN — 전략 번들층 설계 (SSOT)

> 대표님 지시(2026-07-02, 정정 반영): "전략A, 전략B… 각 전략 = 쓰이는 엔진 + 시장 상황 데이터 + 조건을
> 종합한 번들. **플러그인(주입) 단위 = 전략**(부품 env 플래그 난립 금지). 전략을 추가하면 매매에 자연스럽게
> 녹아들어야 한다." **전략은 default ON** — OFF는 성과가 안 좋을 때/업그레이드 정비 중 *일시* 상태고 끝나면
> 다시 ON(정비용 on/off, engine_lifecycle 철학과 동일). '검증 후 켜기' 게이트 금지(2026-06-23 도리).
> 근거 감사 = `pipeline/results/session_20260702_2117_trading_system_cold_audit.md` (렌즈 D).
> 채택안 = **C안: StrategySpec 선언 레지스트리 + 기존 메커니즘 주입** (A안 preset 승격=번들 미완 / B안
> StrategyOpinion 전면 물질화=학습키 전면 이동 위험 — 기각 사유는 감사 §D-④).

## 0. 진단 (왜 필요한가 — 실측)

- CRYPTO_* 플래그 **435개 중 전략성 3개** (`CRYPTO_TRADING_MODE` / `active_preset`+`CRYPTO_AB_SHADOW_PRESETS` /
  `CRYPTO_REGIME_SWITCHING_ENABLED`). 나머지 ~430개 = 부품 단위 토글.
- "전략 하나 추가"가 현재 불가능한 이유: 번들 축이 엔진셋(PRESETS) 하나뿐 — 조건·게이트 파라미터·사이징·
  관리 정책이 전역 env로 수평 분해되어 전략별 선언 불가.
- 성과 귀속에 strategy 키 부재 → 전략 단위 성적표(정비 on/off 근거) 불가. 단 (engine, regime, style) 키는 존재
  (`data_rollup.py:162`)라 선언적 조합이면 사후 재구성 가능.

## 1. 계약 — StrategySpec (신설 1파일: `config/strategies.py`)

```python
@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str            # 귀속 키 (예: "A_pullback_swing")
    label: str                  # 사람용 이름 (예: "전략A — 순국면 눌림목 스윙")
    # ── 번들 축 ──
    engines: frozenset[str]     # 사용 엔진 논리명 셋 (engine_presets PRESETS 재사용/참조)
    regime_condition: RegimeCond  # 적용 시장상황: trend_phase(초입/성숙/소진) × macro(on/neutral/off)
                                  #   × vol_state(calm~panic) — 전부 기존 관측기 소비, 신규 관측기 금지
    trade_style: str            # scalp | day | swing (StyleSpec 참조 — TF/S-R/타임스톱 자동 상속)
    entry_condition: EntryCond  # 진입 조건 delta: seq_mode 허용셋(예: QUEUE_PULLBACK만), min_rr,
                                #   scenario_type 허용셋(예: breakout-retest만)
    gate_overrides: dict        # threshold_resolver 키 override (grade_min, adx_min, funding_extreme…)
                                #   — resolver 3계층(YAML→env→학습)에 strategy 계층으로 삽입
    sizing_policy: SizingCond   # grade→size 곡선 선택 + kelly fraction override + max_concurrent(전략내)
    manage_policy: ManageCond   # tp_policy 프로파일 + trail/타임스톱 프로파일 선택 (style 기본값 delta만)
    # ── lifecycle (정비용 — engine_lifecycle 미러) ──
    state: str = "ACTIVE"       # ⭐ default ACTIVE. DISABLED_MAINTENANCE = 성과부진/업그레이드 중 *일시*
                                #   OFF → 정비 끝나면 재-ON. '검증 후 켜기' 승격 게이트 아님.
    priority: int = 50          # 심볼 충돌 tie-break (현행 max-score 유지, 동점시만 사용)
```

**불변 규약:**
1. **env 플래그 신설 금지** — 전략 파라미터는 전부 spec 필드. 기존 부품 플래그는 spec이 default를 공급하고
   explicit env가 이기는 `trading_modes.py`의 override rule 재사용 (실존 선례 config/trading_modes.py:1-30).
   신규 전략 추가 = **즉시 ACTIVE로 라이브 합류**(paper/testnet 환경 자체가 안전판 — 실거래 차단 코드가드 불변).
2. **주문 단일경로 불변** — 전략층 개입 지점은 신호 조립·태깅 단계(scan)와 파라미터 resolve 시점뿐.
   `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 경로·안전가드(kill_switch/심볼제한/mainnet차단) 무접촉.
3. **A/B 비교는 선택 도구** — paired_challenger(같은 캔들 페어링)는 전략 개선판 vs 현행판 *비교*가 필요할
   때만 쓰는 선택 도구지, 신규 전략의 필수 관문이 아니다. 신규 섀도우 인프라 금지.

## 1.5 발화 권위 설계 — 엔진-발화 vs 전략-발화 (대표님 질문 2026-07-02)

**원칙: 모든 발화는 전략에 소속된다. 단 방아쇠(트리거)는 3가지 모드로 구분한다.**
(현행 = 엔진이 사실상 단독 발화 권위 — 국면 무관 발화의 뿌리. 전략층 도입 후 발화는 아래 3모드뿐.)

| 모드 | 방아쇠 | 전략의 역할 | 현행 대비 |
|---|---|---|---|
| **E-fire** (엔진트리거·전략소유) | 전략 소속 엔진 **1개**의 신호 | 컨텍스트 게이트: 국면조건·entry_condition·파라미터 공급 + 소유(귀속) | 현행 경로 골격 그대로 — "전략이 소유권·조건만 얹음" |
| **S-fire** (전략합성) | 전략 자신 — 자기 엔진셋에서 **K-of-N 합의**(같은 심볼·같은 side, 동시성 윈도우 내) 충족 시 | 방아쇠 그 자체. 대표(최고점수) 엔진 신호를 좌표 기반으로 쓰되 합성 근거로 등급/사이즈 상향 | multi_tf_confluence(4-TF 동시발화 등급)의 일반화 — 이미 있는 패턴을 전략 단위로 확장 |
| **R-fire** (탐사) | 어느 전략에도 소속되지 않은 엔진 신호 | 자동으로 "전략R(탐사)"에 흡수 — **scout 사이즈(0.25×) 고정**, 데이터 수집용 | 무소속 신호를 버리지 않음(시그널 다양성 도리) + 위험은 사이즈로 캡 |

**구분 규칙 (정교화):**
1. **소속 판정**: 신호 엔진이 활성 전략들의 engines에 포함되고 그 전략의 regime_condition이 현재 참이면
   해당 전략의 E-fire 후보. 복수 전략에 동시 소속 시 → priority 높은 전략이 소유(파라미터·귀속 모두).
2. **S-fire 우선**: 같은 심볼·side에서 S-fire 후보와 E-fire 후보가 공존하면 **S-fire가 이긴다**
   (K-of-N 합의 = 더 강한 증거). 동모드 경합은 현행 max-score 유지. 큐 dedup(symbol,side,style)은 불변.
3. **R-fire 격리**: 전략R은 grade 강제 C(scout), style별 동시 1개 캡, 귀속은 trigger_engine 단위 —
   여기서 성적이 쌓인 엔진 조합이 새 전략 후보로 승격되는 **전략 발굴 파이프**가 된다.
4. **귀속 계약**: 모든 발화 레코드에 `strategy_id · fire_mode(E/S/R) · trigger_engine ·
   contributing_engines[]`(S-fire의 합의 참여 엔진) 기록 → rollup by_strategy + by_fire_mode.
5. **lifecycle 상호작용**: 엔진 정비 OFF = 모든 전략에서 그 엔진 제외(엔진은 부품). 전략 정비 OFF =
   그 전략의 발화만 중단 — 같은 엔진이 다른 활성 전략 소속이면 거기서는 계속 발화.
6. **S-fire 동시성 윈도우**: 합의 판정은 같은 스캔 사이클 내 신호(기본) + 직전 N사이클 lookback(spec 필드,
   기본 0 = 동일 사이클만). lookahead 없음 — 과거 신호만 참조.

**구현 매핑**: E-fire·R-fire = S2 슬라이스(scan resolve에서 소속 판정+태깅+무소속 라우팅).
S-fire = S7 슬라이스(신규 — multi_tf_confluence 합의 로직 일반화, K/N/윈도우는 spec 필드).

## 2. 실코드 매핑 (재사용 — 전부 라이브 실존 확인, 감사 렌즈 D)

| spec 필드 | 재사용 블록 | file:line |
|---|---|---|
| engines | PRESETS dict + `_engines_for_preset` | engine_presets.py:55, scan.py:178,226-247 |
| regime_condition | regime_preset_selector(일반화) + trend_phase + vol_state | regime_preset_selector.py:1-60, trend_phase.py, threshold_resolver |
| trade_style | StyleSpec 3-tier | trade_style_policy.py |
| entry_condition | SEQ 4-mode + scenario_type 라우터 | seq_quality.py, zone_scenario.py:127 |
| gate_overrides | threshold_resolver 3계층에 strategy 계층 추가 | threshold_resolver.py |
| sizing_policy | grade_sizing + kelly_sizing + trading_modes 주입 패턴 | grade_sizing.py, kelly_sizing.py, trading_modes.py |
| manage_policy | tp_policy(style,grade) + style_manager | tp_policy.py, style_manager.py |
| A/B 비교(선택 도구) + 정비 on/off | paired_challenger + engine_lifecycle 미러 | paired_challenger.py:1-20, engine_lifecycle.py |
| 귀속 | signal.strategy_id 태깅 → scenario carry → trade_journal → rollup 키 추가 | scenario_fire.py:124, data_rollup.py:162 |

## 3. 첫 전략 2 + 격리 1 (데이터가 정한 초기 로스터 — 냉정진단 §C)

- **전략A "순국면 눌림목 스윙"**: engines=CORE 눌림목 계열, regime=trend_phase 순방향(역국면 dip 금지 —
  HARD_SL −49.5R 직격 반영), style=swing, entry=QUEUE_PULLBACK만(cohort 최선 −0.115R), min_rr=1.3.
- **전략B "추세초입 breakout"**: engines=_BREAKOUT_RETEST_ENGINES, regime=trend_phase 초입(High ADX+High Hurst)만,
  style=day, entry=breakout-retest scenario_type만.
- **전략Z "counter-extreme fade" (정비중 번들)**: engines={FearGreedExtreme, LongShortRatioExtreme, MaxPainPin},
  state=DISABLED_MAINTENANCE — 성과 부진(paper −12R 재현)으로 **일시 OFF하고 업그레이드 중**인 상태의 예시.
  개선(예: 국면조건 결합) 후 재-ON. 2026-07-02 lifecycle EXPERIMENTAL 격리 집행분을 전략 단위로 승계.

## 4. 학습 폐루프 연결 (P3)

strategy_id 귀속 → rollup `by_strategy` 집계 → **전략별 성적표**가 정비 on/off의 근거가 된다(성과 부진 →
일시 OFF+업그레이드 → 재-ON). WFA 게이트(기존 _walk_forward_gate)는 파라미터 자동조정용으로만 재사용.
전략 셀은 (engine×regime×style)보다 굵어서 weapon_weights의 만성 표본 미달(cell N<50)이 전략 단위에선 해소 가능.

## 5. 구현 슬라이스 (skeleton-first)

- S1: `config/strategies.py` StrategySpec + 레지스트리 + 전략A/B/Z 선언 (코드만, 소비자 0 — 무해)
- S2: scan 단계 전략 resolve — 활성 전략의 engines 합집합으로 엔진 필터 + signal.strategy_id 태깅
  + **E-fire 소속 판정·R-fire 무소속 라우팅(§1.5)** (기존 preset 필터 자리, scan.py:226-247 일반화.
  preset은 전략의 engines 필드로 흡수)
- S3: regime_condition 소비 — 전략별 적용 조건 판정(regime_preset_selector 일반화)
- S4: gate_overrides/sizing/manage 주입 — threshold_resolver strategy 계층 + trading_modes 패턴
- S5: 귀속 배선 — carry→journal→rollup by_strategy
- S6: 정비 lifecycle — 전략 단위 ACTIVE/DISABLED_MAINTENANCE 전환 + 전략별 성적표 + /positions 표기
- S7: **S-fire 합성 발화(§1.5)** — 전략 엔진셋 K-of-N 합의 평가기(multi_tf_confluence 일반화, K/N/윈도우=spec)
- 각 슬라이스 = 자료조사→계획→구현→검수(/deep-review order-path + /indie-review + 2-lens)→보완→검수.
  S2·S4가 review_priority(집행 경로) — 최중 검수.

## 6. 안전 게이트

- S0 불변: mainnet 차단·kill_switch·심볼제한·주문 단일경로 — 전략층은 이들 **상류**에만 개입.
  (안전선은 코드가드다 — default-OFF 게이트가 아니라. 실거래 전환만 정책급 승인 사항.)
- 롤백 안전판: 전략 레지스트리 자체를 비우면 현행 preset 경로와 byte-identical — parity 테스트로 강제.
