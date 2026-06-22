# STEP4 — 6 Named Scenarios + 7-State Machine 설계 (진입 공급 breadth)

> 2026-06-16 자율 루프 설계. 전문 패널(코인트레이더/퀀트 + 시스템아키텍트) 2-에이전트 file:line 근거.
> ✅ **상태 종결(2026-06-22 R2 재평가): STEP4 6-named-scenario 전부 구현+배선+테스트 완료. 7-상태머신 불요
> 확정(전 type).** `_TIGHT_SCENARIO_TYPES`(zone_scenario.py:35) = breakout_retest_long·sweep_reclaim_long·
> sweep_reclaim_short·support_breakdown_short 4종 전부 활성 → `_route_scenario_type`(engine+side 라우팅,
> 미등록·AlBrooks/MaxPain carve-out → MR 폴백) → `_build_meanreversion(sl_mode="tight")` 통일 기하. 테스트
> = `test_route_scenario_type`(전 라우팅+carve-out)·`test_breakout_retest_long_tight_sl`·`test_breakdown_short_tight_sl`
> + sweep 커버, 전부 PASS.
> **7-상태머신(BROKEN/RETESTING/RECLAIMED) 불요 근거(R2, 0-A)**: ① breakout/breakdown = MR 'return to level'
> (mark→enter1→ENTER)이 곧 retest 진입(§60-71). ② **sweep-reclaim 도 불요** — 스윕/리클레임 *이벤트 검출은
> 엔진이 firing 조건으로 이미 수행*(WyckoffUTAD docstring:7 "next bar reclaims"·reclaim_candle 검증, WyckoffSpring
> 대칭, LiqRecover=liquidation_usdt 트리거) → 엔진이 reclaim 확정 *후* 발화 → 시나리오 층 close-based 재검출은
> 중복. 시나리오는 tight-SL retest 기하만 공급. → `_next_state` 전 type→MR 폴백 유지가 정답(재배선 불요).
> **유일 잔여 = 정확 reclaim/sweep 좌표공식 정밀화(§82-84) = Stage 2 데이터**(봇 ON, 직관 하드코딩 금지).
> 선행: 진입 코어 churn 4종(dedup+cooldown+squeeze+tp앵커) 완료·라이브(2026-06-16).

## 목표
대표님 비전 = 6 named 진입 시나리오 + 7-상태기계. 현 시스템은 **mean-reversion(MR) 단일 기하**만 생성
(`build_zone_scenario` born_pct 불변 `enter1<mark`(long)이 풀백 강제) → momentum 엔진(Breakdown 등)의
"이탈 시 진입" thesis 가 "풀백 시 진입"으로 왜곡(geometry mismatch). step4 = 시나리오별 *올바른 기하* 공급.

## 6 시나리오 (기하 + 7상태 경로 + 엔진원)
| # | 시나리오 | 신규? | 기하(enter1/SL/tp) | born_pct | 7-상태 경로 | 엔진원 |
|---|---|---|---|---|---|---|
| 1 | Support Bounce Long | 현존 | enter1=sup.hi, SL=floor.lo−buf, tp=overhead | enter1<mark | APPROACHING→TOUCHED→REACTING→enter | SupportDip/TrendPullback |
| 3 | Resistance Rejection Short | 현존 | enter1=res.lo, SL=ceil.hi+buf, tp=underfoot | enter1>mark | APPROACHING→TOUCHED→REACTING→enter | CrowdFade/MaxPain/TrendPullback |
| 4 | **Resistance Breakout Retest Long** | 신규 | enter1≈res.hi(retest=신지지), SL=res.lo−buf(거짓돌파), tp=다음 상위 저항 | enter1<mark ✅호환 | APPROACHING→TOUCHED→BROKEN(종가>res.hi)→RETESTING→enter | Donchian/SessionRange/VWAPReclaim |
| 5 | **Support Sweep Reclaim Long** | 신규 | enter1=reclaim종가(≈sup.hi), SL=sweep_low−buf, tp=overhead | enter1<mark ✅ | APPROACHING→TOUCHED→BROKEN(wick<sup.lo)→RECLAIMED(종가복귀)→enter | WyckoffSpring/LiqRecover-long/Tier1LiqReentry |
| 6 | **Resistance Sweep Reclaim Short** | 신규 | enter1=reject종가(≈res.lo), SL=sweep_high+buf, tp=underfoot | enter1>mark ✅ | APPROACHING→TOUCHED→BROKEN(wick>res.hi)→RECLAIMED(종가복귀)→enter | HTFSwingFailure/LiqRecover-short/WyckoffUTAD |
| 2 | Support Breakdown Short | 신규 | enter1=sup.lo이탈후 retest, SL=sup.hi+buf, tp=다음 하위 지지 | **enter1<mark = 현 short 불변 위반** | APPROACHING→TOUCHED→BROKEN(종가<sup.lo)→(RETESTING)→enter | BreakdownSignalEngine |

**핵심**: #4/#5/#6 은 현 born_pct 불변과 **호환**(여전히 풀백/회복 진입). #2 만 born_pct 역방향 +
short-edge-unproven 주의([[feedback_short_edge_unproven]]) → **최고위험·최후순위**.

## 아키텍처 (양 패널 합의 — MR 보존 최우선)
1. **`ZoneScenario.scenario_type: str=""` additive 필드**(기본 ""=legacy MR → 기존 경로 byte-identical).
2. **`thesis_type.py` ENGINE_THESIS(이미 존재·미배선)를 라우팅 SSOT 로 배선** — `resolve_thesis_type(engine)`
   → scenario_type. UNKNOWN/미상 → **MR 폴백**(검증 경로). 추측 매핑 0(0-A). ⚠️ AlBrooks/MaxPain 은
   sweep 라우팅 부적합(자석fade·방향불문) → reversal carve-out 분리 정신 유지(MR 폴백).
3. **`_next_state` 디스패치**: `_next_state_meanreversion`(현 본체 rename, byte-identical) +
   `_next_state_momentum`(breakdown/breakout-retest) + `_next_state_sweep`(sweep-reclaim). 7상태 enum 신규
   상수, **fire 트리거는 기존 ENTER_1 에 수렴**(fire-after-save/cooldown/dedup/entry_gate 인프라 재사용).
4. **`build_zone_scenario` 디스패치**: `_build_meanreversion`(현 본체 rename) + `_build_momentum` + `_build_sweep`.
   ATR/SL버퍼/room(compute_expected_net_r)/RR(compute_rr)/유한성검증 재사용; **born_pct·불변식 부호만 타입별**.
   ⚠️ enqueue tp 앵커 ↔ refresh_fire_coords tp 정의를 **타입별 동일**하게(현 churn 근본이 이 불일치였음, 475bdc7).

## 증분 롤아웃 (additive-first, 단계별 검증·롤백)
- **S0 스캐폴딩(byte-identical)**: scenario_type 필드 + 7상태 enum + `_next_state`/`build_zone_scenario`
  rename+디스패치 래퍼(type ""→MR) + 라우터 신설하되 **미배선**(전부 MR 반환). 회귀 전체 PASS 확인. `/codex-review`.
- **S1 = #4 Resistance Breakout Retest Long**(트레이더 권고: born_pct 호환·최additive·돌파엔진 존재).
  `_build_momentum`(long retest 기하) + `_next_state_momentum` + 라우터 BREAKOUT+long 활성. 신규 단위테스트
  (전이표·불변식·고아 차단) + fire 정합. `/codex-safety`(고아 불변식·SL부호)+`/codex-quant`(기하).
- **S2 = #5/#6 Sweep Reclaim**(Wyckoff/LiqRecover 엔진 존재; AlBrooks/MaxPain 제외 검증).
- **S3 = #2 Support Breakdown Short**(born_pct 역방향 = 최고위험; short-edge-unproven 게이트 후).
- **S4 = 7상태 enum journal/대시보드 가시화**(행동무변경, codex_optional).
각 단계: 신규 type 만 추가, 기존 type 불변 → A/B 격리. 실패 시 라우터 type→MR 폴백 한 줄 롤백.

## 리스크 (codex_required)
1. **born_pct 부호 타입별 재정의 = S0 회귀위험**(잘못 짜면 끝물추격 부활 — 전체재설계가 친 근본). enqueue↔fire tp 정합 필수.
2. **무보호 고아 불변식**(scenario_queue:418-421,452-456) 신규 `_next_state_*` 에 이식 필수(S1): BROKEN=진입前(ABORT 허용), ENTER_1 후=MANAGE 인계만.
3. **SL in broken zone**(#2/#4): no-retreat(set_stop_loss SSOT) + scenario_fire 좌표무결성(sl<m<tp) 정합. S1.
4. **학습귀속**(§6 무조건 Codex+Quant): 신규 type 도 engine_name="ZoneScenario" fire — decision_id/source_engine per-type cohort join 이중카운트 0 확인.
5. **dedup 키**: scenario_type 추가는 churn 재증가 위험(SOL×3 회귀) → 보류, side+라우터 결정론(같은 symbol,side 에 1 type)으로 분리.
6. **fire 게이트 정합**: thesis_builder D2 RR·reversal_entry_gate·SR gate 가 MR 좌표 가정 — 신규 기하 통과 검증.

## WhaleWatch(고래) 연계
LiqRecover 가 이미 liquidation_usdt(whale-flow)를 sweep 트리거로 사용(배선됨). taker_flow/CVD divergence 를
BROKEN→RECLAIMED observe-confluence 로 먼저 기록(evaluate_scenario_pass snapshot_fn 훅 재사용), cohort 후 gate.

## ⭐ 검증 정정 (2026-06-16 S1 착수 전 verify-before-build) — 설계 대폭 단순화
합성 테스트로 확인(돌파후 mark>former resistance, long): **MR 경로는 build→None 반환** — 근본=RR<1.
MR 이 SL 을 *deeper structural support*(94.5)에 두는데 breakout-retest 는 *broken zone 바로 아래 tight
SL*(99.5)이 맞음 → MR SL 로는 RR=(108-103)/(103-94.5)=0.59<1 reject. tight SL 이면 RR=5/3.5=1.43 통과.
**정정된 핵심**:
1. 진짜 mismatch = **SL placement**(deep vs tight) 이지 entry level 아님 — MR 이 broken resistance 를
   nearest_support 로 이미 정확히 집음(center-routing). enter1=retest level 정확.
2. **breakout-retest 는 상태기계 변경 불요**: MR "return to level"(mark 가 enter1 로 되돌아옴 → ENTER)이
   곧 retest 진입. RUNAWAY=retest 없이 달아남, INVALIDATED=거짓돌파 — 둘 다 기존 처리. 신규 상태
   (BROKEN/RETESTING/RECLAIMED)는 **sweep-reclaim(close-based reclaim 이벤트, S2)에만** 필요, S1 불요.
→ **S1(#4) 축소**: 라우팅(thesis_type BREAKOUT+long) + `_build_momentum` = MR 기하 + **tight SL
  (target.lo−buf, single-leg)** + tp overhead. _next_state 무변경. (breakdown short S3·sweep S2 는 별도.)
**S1 구현 계획**: build_zone_scenario 디스패처가 `_route_scenario_type(engine,side)` 내부호출(BREAKOUT+long
→ ST_BREAKOUT_RETEST_LONG → `_build_momentum`; 그 외 MR 폴백). _build_momentum 은 _build_meanreversion
재사용하되 floor_zone=target(deeper 무시)·enter2=None·scenario_type 세팅. room/RR/invariant/tp앵커 재사용.
codex_required(/codex-safety SL부호·고아불변식 무관(상태기계 불변)·/codex-quant tight SL RR·born_pct).
⚠️ tight SL 이 _min_sl_pct floor·scenario_fire 좌표무결성 통과 확인. 임계(buf)=기존 _sl_buffer_atr 재사용.

## 미해결(추가 퀀트설계 필요 — 차트/경제 박사 패널)
신규 momentum/sweep 의 정확한 retest/reclaim level 좌표공식(이탈 zone.lo vs ATR 되돌림 등) — sr_levels zone
경계만으로 충분한지. 임계(retest 깊이·breakdown 확인 buffer·sweep wick 깊이)는 **데이터 결정**(0-A, 직관 하드코딩 금지).
