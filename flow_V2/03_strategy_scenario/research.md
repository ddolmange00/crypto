---
type: research
status: in-progress
updated: 2026-07-11
component: 03_strategy_scenario
campaign: trade-rebuild Wave 2
tracks: [internal-terrain(opus, 완료), external-gaps+brainstorm(opus, 종합 중)]
---

# 03_strategy_scenario 리서치 — trade/strategy 재구축 (Wave 2)

> 기준서 = whitepaper/03_strategy_scenario.md(2026-07-10 스냅샷 — Wave 1 S7 미반영 주의). 이관분 = F-1(facade 예외격리)·H-7(TP2 소유권)·vwap/liq 소스 배선(flow_V2/02_levels/plan.md §5).

## Track A — 내부 지형 (opus researcher, file:line 실측 · lead 검증 = plan 단계에서 load-bearing 항목 probe)

### A-0. 오리엔테이션
- Wave 2 대상 모듈들이 이미 trade/levels를 소비 중(zone_scenario.py:23 → trade.levels.api 등) — **Wave 2는 levels 위에 얹힌다**. `trade/strategy/` 미존재(greenfield).
- **facade 스캔경로 = passthrough 실증**: `for_executor_handoff()`(entry_engine.py:24)가 min_score=0/require_trigger=False → EntryEngine/EntryPlanBuilder/ScenarioGenerator의 EV·grade·decision 계산이 **전량 폐기**되고 원 TradeSignal만 재추출(scan_helpers.py:654-658). 실 게이트는 하류 executor. → 이주 시 무의미 계산 제거(via-negativa) 후보이자 F-1 crash-fragile 표면.

### A-1. 모듈 지도 (입력→알고리즘→출력→소비처→env)
- **config/strategies.py**: resolve_signal_owner(:406) = strategies_for_engine(priority desc)→regime(:248)∧entry(:337) 필터→E-fire/catchall R-fire. validate_registry(:438, R-2에서 catchall scout_only 강제 :485-486 추가). env 없음(설계 의도 — 전략 파라미터=spec 필드, :9). 소비: engine_profile.py:1428(태깅)·pipeline.py:479(fire 재판정)·executor.py:406/428/518/663/1013(seam 다수 — load-bearing).
- **zone_scenario.py**(Wave 2 소속): build_zone_scenario(:58)·_route_scenario_type(:135)·refresh_fire_coords(:407). env: CRYPTO_SCENARIO_SL_BUFFER_ATR(0.25). 소비 6 프로덕션 + strategies.py 엔진셋 **사본**(:108-127, drift-guard test_strategy_registry.py:21-33).
- **scenario_queue.py**: enqueue(:292, dedup/replace/cooldown)·evaluate_scenario_pass(:476, 2-pass 상태기계). env 7종(approach_k 0.5·runaway 1.5·leg2창 30분·TTL 60/240/1440·fire_block 3·replace_margin 5·cooldown 15/60/240).
- **scenario_fire.py**: build_scenario_signal(:69) — TP2=tp±0.5×(tp∓mark)(:97/:101, fire-mark 앵커), 결정론 coid(:29, scenario_id 단독 앵커). 구경로 wrapper(execute/execution/scenario_fire.py) 존재 — 테스트가 구경로 import.
- **pipeline.py**: maybe_enqueue(:733)·runtime_pass(:667)·_fire(:428 — 재앵커→전략재판정→signal→precheck→execute).
- **조립·배선층**: engine_registry(active_subset :39·partition_shadow :64·**safe_evaluate :137 — free함수 라이브 재사용 가능**)·engine_roster(:61 union 55)·taxonomy(runtime 20+plugin **32**+backtest 3 = 논리 52)·engine_profile build_entry_decision(:1317 — conviction AUC0.49·evidence tilt ±5)·entry facade(pipeline→ScenarioGenerator→signal_registry:19-24→adapters:59 — **무방비 evaluate 호출**).
- **scan 경로**: scan.py:649 → scan_helpers:653 → evaluate_entry_plans → argmax(scan.py:771) → build_entry_decision(:786).

### A-2. ⭐보존 불변식 18종 (이주 시 유실=회귀 — 구현·검수 체크리스트)
| # | 불변식 | 근거 | 회귀 |
|---|---|---|---|
| I-1 | born_pct(long enter1<mark / short 미러) — 전 enqueue 경로 무차별 | zone_scenario.py:238-239/:265-266 | 끝물 FOMO −18.5R |
| I-2 | fire-after-save 멱등(_save 커밋 후에만 fire, 실패=fire 안함) | scenario_queue.py:601-607 | double-fire |
| I-3 | fired_legs 멱등(재실행 중복 차단) | :574-578 | crash 중복발주 |
| I-4 | dedup 키 (symbol,side,trade_style) — engine 제외 | :295-301 | churn 다중적재 |
| I-5 | replace 시 보존필드(enqueue_ts·scenario_id·state·ttl·fired_legs…) | :338-345 | 진행 리셋·coid 충돌 |
| I-6 | zone cooldown log-space ±0.4%(RUNAWAY/INVALIDATED만) | :201-209/:594-599 | fail 재적재 루프 |
| I-7 | 진입후 SL 소유권=MANAGE 인계(abort-evict 금지, SL검사가 enter2보다 先) | :424/:454-459 | 무보호 고아 |
| I-8 | leg2 대기창 만료 우선(터치검사보다 先) | :465-468 | stale leg2 발화 |
| I-9 | fire-block 3연속: leg2→MANAGE·leg1→ABORT 구분 | :641-646 | 포지션 무보호 evict |
| I-10 | carry 관통(conviction·strategy_id·fire_mode: enqueue→record→signal→OrderRequest) | 다지점 | 성적표·영속 상실 |
| I-11 | 결정론 coid sc-sha1(scenario_id\|symbol\|side\|leg) — scenario_id 단독 앵커 | scenario_fire.py:52-56 | double-fill |
| I-12 | engine_name="ZoneScenario"+source_engine 보존(학습 격리) | :127-130 | 원엔진 net-R 오염 |
| I-13 | fail-CLOSED: thesis/zone_aux/entry_gate/news_gate 예외=차단·보류 | pipeline.py:255-307·scenario_queue.py:538-541 | 미검증 주문 누수 |
| I-14 | fail-SOFT: enqueue 예외 비차단·active_subset 예외 전량통과·refresh 예외 frozen 진행 | pipeline.py:765-767 등 | 매매 흐름 중단 |
| I-15 | 상태전이 순서: ABORT(invalidated→runaway→expired) > 전진 | scenario_queue.py:403 | 전이 붕괴 |
| I-16 | tp 앵커 = enter1 기준(재앵커도 동일) | zone_scenario.py:259-262/:478-479 | tp_room churn 재발 |
| I-17 | corrupt record per-entry 격리 evict | scenario_queue.py:509-529 | watcher 전체 크래시 |
| I-18 | fire-time 재판정 증거한정(trend_phase 미산출=demote-only) | pipeline.py:507-532 | 무증거 E 복권 |

### A-3. 역방향 import 지도(이주 규모)
zone_scenario 6프로덕션+사본1+테스트3 · pipeline 2 · scenario_queue 외부 1+백테 · scenario_fire wrapper 유지 필요 · types 4 · policy 3 · strategies는 executor가 다수 소비. **lazy import 다수(순환 회피) — top-level 전환 시 순환 재발 점검 필수.** 사본 SSOT(엔진셋) 소유권 판정 + 테스트 import 동시 갱신.

### A-4. 테스트 갭
①facade per-engine 예외 격리(F-1 fix 시 신설) ②fire-block leg2→MANAGE 분기(I-9) ③test_scenario_fire.py:18/:35 = fire-mark TP2 하드핀(H-7 시 필파손) ④I-18 전용 ⑤per-strategy max_concurrent 게이트.

### A-5. 백서 03 외 추가 발견
1. [drift] 논리엔진 51→**52**(TrendlineBounce), roster 53→**55** — 백서·roster docstring stale.
2. [백서 오분류] style/resolver 불일치는 4엔진 아닌 **3엔진**(Spring·UTAD·Elliott — NakedPOC는 :189/:114 자기정합).
3. [over-eng] facade passthrough 무의미 계산(A-0) — 제거 후보.
4. [중복] pipeline이 refresh_fire_coords 2회 호출(:441-468 + :170) — 무해하나 중복 srmap 비용, precheck 불일치 latent.
5. [latent] strategies.py 엔진셋 사본 ↔ zone_scenario 이주 시 drift-guard 테스트 2곳 동시 갱신 필수(S2).
6. [dead] manage_policy 소비 0 · S-fire 선언만(S7 미구현) — Wave 2 정점 재설계의 물질화 대상.

### A-6. F-1 확정 (facade 예외 격리)
경로: scan.py:649→…→signal_registry.py:19-24→adapters.py:59 `engine.evaluate()` **무방비**. 엔진 1개 raise → 그 심볼 후보 전멸(fail-closed). WS-scalp 경로는 coarse 격리 존재(loops.py:379-386) — **완전 무격리는 REST facade 한정**. **fix = adapters.py:65를 `EngineRegistry.safe_evaluate(engine, snapshot, logger=…)`로 교체(시그니처 정합 확인됨)**. 제약: test_entry_system_facade.py:331-346 문자열 pin(engine_registry import는 안전) · 거동 fail-closed→fail-soft 변경(더 많은 진입 = 북극성 정합) → 신설 테스트와 함께 교체.

### A-7. H-7 확정 (TP2 소유권 = 거동 변경, byte-identical 아님)
> **⭐실측 정정(W2-S7 오프라인 검증, 2026-07-11)**: 아래 ②의 방향 예측("enqueue 앵커 이주 시 TP2 체계적으로 넓어짐")은 라이브 505 fire 실측으로 **반증** — 실제는 좁아짐 441/넓어짐 18/동일 46(long fire=touch-return이라 fire-mark≤enter1 → 구 앵커가 과확장). 신 enter1-앵커 = 보수 방향 + 구 앵커 불변식 위반 9건 제거 + sim/라이브 앵커 통일(F2 정합). §7-8④ 실증 사례. 교체 커밋 = 4ecc717.
3중 결합: ①fire-time tp 재앵커(pipeline.py:455-457) 후 TP2 계산 — enqueue 동결과 충돌(tp2도 재앵커 필요) ②앵커 mark 차이: enqueue mark > fire mark(born_pct) → enqueue 이주 시 TP2 체계적으로 넓어짐(방향성 값 변경) ③test_scenario_fire.py:18/:35 하드핀 필파손. +simulator는 mark=enter1 호출(:1178)이라 백테 TP2 앵커가 이미 라이브와 미세 상이(F2 parity 재검 대상). **처방: ZoneScenario에 tp2 필드+재앵커 확장(I-16)+테스트·parity 동반 한 슬라이스, 오프라인 백테로 값-변경 방향 확인 후 교체.**

////

## Track B — 외부 조사+수익 브레인스토밍 (opus investigate, fan-out 4트랙+적대 교차검증 6건 · 주제2는 부분조사 정직 표기)

### B-1. 다엔진 신호 결합 SOTA → **수익 레버 #2**
- **ρ̂ = EWMA 온라인 공분산(λ=0.94~0.97) → Ledoit-Wolf constant-correlation shrinkage**(δ 닫힌형 자동 — 소표본 자가적응, 하드코딩 불요) [LW 2004 peer-reviewed]. identity-타깃 OAS는 부적합(엔진들이 시장 베타 공유).
- **K-of-N 합의(S-fire) = 하드 발화게이트 금지, 연속 사이즈 배수로** — 합의는 precision↑·분산/MDD↓이나 raw 기대값 상승은 약함(meta-labeling 실측·FinRL). 하드게이트는 √N_eff(breadth)를 깎아 IR을 몰래 캡.
- **가중 = 그룹 내 등가중 + 캡 걸린 IC-tilt** — DGU(RFS): 최적화가 1/N 이기려면 표본 ~3000개월 → OOS 필패.
- 판정 1줄: **ρ̂ shrinkage가 결합층 #1 레버 — 진짜 N_eff를 알아야 공격적 사이즈업 가능, 합의는 배수로 써야 breadth 보존.**

### B-2. 공격적 자본 배분 (부분 조사) → **수익 레버 #3**
- Kelly `g(c·f*)=c(2−c)g(f*)`: 0.5→0.75 = 성장 75%→94%. 단 μ 추정오차에 극도 민감(MTZ, f>f*부터 급락) — **>0.5 상향은 표본 수백+·국면 안정·좌측꼬리 구조적 캡일 때만 0.6~0.75**(판단-미검증, "0.8 안전" 문헌 미발견).
- **vol-targeting 오버레이 = 유일한 peer-reviewed 공격성 증폭기**(Harvey et al. Man AHL 60+자산: Sharpe↑·MDD↓·좌측꼬리↓) — 꼬리를 깎아 같은 파산확률에서 기본 레버 상향. crypto 이전=가정 명기.
- 성과추격 bandit/TS 배분: crypto 실전 증거 미확보 → **고정 risk budget + 느린 tilt가 현 증거 우위**(보류가 정직).

### B-3. 레인지/chop 국면 전략 → **수익 레버 #4**
- 게이트: `ARM = ADX<20 ∧ Hurst<0.45 ∧ ER<0.30` / `KILL = ADX>25 ∨ Hurst>0.55 ∨ 밴드밖>1.5-2ATR → 즉시 플랫`(서킷브레이커). 국면 오판 = edge 상실이 아니라 **부호 반전**(BB-MR PF +1.62→−0.74).
- **그리드 기각**(peer-reviewed: 대칭가격 E=0, 수익은 전부 드리프트 — 위장된 short-vol 꼬리폭탄).
- **8 fade 엔진 = 복합 z-알파 1포지션 + 단일 예산**(독립 레그 금지 — 앙상블 MDD 55.7→8.2% 선례). **펀딩 수취 틸트가 지배항**(net Sharpe ~1.8 peer-reviewed 2건 — vendor 3~6은 미검증 강등, 기회 95%가 강제청산 종료).

### B-4. 진입 빈도×선별 (실측 leak 처방) → **수익 레버 #1 ⭐백서 §2-3-2 반증**
- 3계열 수렴 증거가 전부 "되돌림 대기" 반대: ①되돌림 없이 간 브레이크아웃 +40% vs 되돌림 +29%(Bulkowski 10,305 — 되돌림 fill은 약한 코호트 역선택) ②fill 9.3% = breadth 10.7배 손실 = **IR ~3.3배 헤어컷**(Grinold) — 우리는 과매매가 아니라 기아 ③도망가는 시장의 resting limit = 역선택(Avellaneda-Stoikov).
- 처방 라우팅: `E=(price−anchor)/ATR` — `E>E_cap → SKIP`(끝물 방지선) / `p̂(얕은 δ)≥p_min → 즉시(aggressive limit)` / `p̂(zone δ)≥p_min → resting` / else **명시적 SKIP**(침묵 사망 금지). A-S fill 모델 A·κ는 자기 fill 로그 회귀(외부 수치 수입 금지).
- **백서와의 관계: 백서는 ⓐreachability filter 쪽 — 본 조사는 ⓑ즉시좌표+확장캡 우위 판정 → 백서 개정 대상. 단 born_pct 개정은 S0-인접 — 교체 전 오프라인 백테(reach_rate·E_cap별 net-R 분포) 필수 유지.**
- 외적 타당성 경고: Bulkowski=주식·A-S=선물 — 배수 전부 자기 데이터 재측정 전 동결 금지.

### B-5. 수익 극대화 상위 5 (결합 논리: #2 전제→#1 최대 leak→#5 비용 방어→#3 증폭→#4 국면 공백)
| 순위 | 아이디어 | 기대효과 | 난이도 | 소속 |
|---|---|---|---|---|
| 1 | momentum 즉시진입 라우팅+vol-scaled 확장캡(born_pct 계약 개정) | 전환 ~10배 = IR 이론 ~3배 상한 | 중(S0-인접, 오프라인 백테 선행) | Wave 2 |
| 2 | ρ̂-shrinkage 결합기+합의=사이즈 배수 | 이중카운트 해소·공격 사이즈업 전제 | 중하(side_corr 인프라 기존) | Wave 2 |
| 3 | vol-targeting 오버레이+DD-반응 스로틀 | 꼬리 축소→기본 레버 상향 여지 | 하중(risk 1층) | 05_risk 등록 |
| 4 | R_range 번들+펀딩 수취 틸트 | 죽은 레인지 국면 신규 수익원 | 중 | Wave 2 |
| 5 | maker-우선 실행 라우팅(aggressive limit→taker 폴백) | #1의 fee drag 상쇄(maker +0.026R 실측) | 하 | 04_entry 등록 |

잔여 미검증(전부 자기 데이터 캘리브레이션 대상): E_cap·p_min·K-of-N 임계·Kelly 0.6~0.75 조건·vol-target 수준·펀딩 2σ.

