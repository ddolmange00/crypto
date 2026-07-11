---
type: whitepaper
status: active
updated: 2026-07-10
component: levels
tags: [crypto, whitepaper, levels, sr, fibonacci, stop, tp, zone, ssot]
---

# 02 가격 레벨·시장구조 계산 (레벨 SSOT)

> 답하는 질문: **"이 가격 좌표(지지·저항·손절·익절·되돌림·전고저·존)는 얼마인가?"** — 순수 계산만. 방향 판단·진입 결정은 하지 않는다(그것은 03 전략·시나리오, 04 진입). 시스템의 모든 컴포넌트가 가격 좌표를 **여기서만** 가져간다. flow 대응 = `flow/03_levels`.

> **정오표 (Wave 1, 2026-07-11 — 본문 스냅샷 보존, 아래 반증만 추가):**
> - **H-1** §1.7 "position_monitor(라이브 관리)의 tp_policy 소비" 서술 **반증** — `resolve_tp_policy` 라이브 소비자 0(grade×style TP1 차등·Donchian 트레일은 백테 `simulator.py` 전용). position_monitor 는 `settings.scalp/swing_tp1_qty_pct` 를 직접 사용.
> - **H-9** P-2 "zone_score observe-only" **부분 반증** — `zstr_sup_strength`/`zstr_res_strength` 2필드는 `apply_evidence_tilt`(entry_evidence.py, 기본 ON)가 소비해 `analysis_score` ±5 tilt = **order-path load-bearing**. 나머지 42필드(zf_* 전부 + 비-strength zstr_*)는 진짜 record-only.
> - 상세 = `flow_V2/02_levels/research.md §0`.

---

## Part 1 — 기존 매매 시스템

레벨 계산 계층은 11개 모듈로 구성된다(아래 표 11행). 물리적 거주 위치는 세 폴더로 갈려 있으나(관측 `engine/observe/analysis/`, 리스크 `engine/risk/risk/`, 실행 `engine/execute/execution/`, 신호 `engine/decide/signal/`) 역할은 하나 — **가격 좌표의 단일 생산자**다.

| 모듈 | 파일 | 역할 |
|---|---|---|
| SR 빌더 SSOT | `engine/observe/analysis/sr_levels.py` | TF별 강도-등급 S/R 존 생산 + 스타일 selector |
| swing/key 레벨 | `engine/observe/analysis/key_levels.py` | PDH/PDL·PWH/PWL·1h 스윙·라운드 넘버 |
| 피보나치 | `engine/observe/analysis/fibonacci.py` | 되돌림·확장·골든 포켓 |
| swing primitive | `engine/observe/analysis/indicators.py` | `find_swing_highs/lows` — 프랙탈 감지 최하위 SSOT |
| 존 점수 | `engine/observe/analysis/zone_score.py` | S/R 존 raw feature 정규화 + 강도 합성(observe-only) |
| 청산 깊이 | `engine/observe/analysis/exit_depth.py` | 엔진 TP vs 구조 room 적합도(observe-only) |
| 손절 바닥 | `engine/risk/risk/stop_floor.py` | 최소 스탑 거리 플로어 |
| 익절 정책 | `engine/risk/risk/tp_policy.py` | grade × style TP/트레일 정책 |
| 구조 손절 | `engine/execute/execution/structural_stop.py` | 스윙 구조 너머 SL 확장 + 구조 트레일 |
| SL 기준 레지스트리 | `engine/decide/signal/sl_basis_registry.py` | 엔진별 SL 근거 라벨(학습 귀속) |
| 시나리오 좌표 | `engine/observe/analysis/zone_scenario.py` | SR 존 → 진입/SL/TP 절대좌표(레벨의 최대 소비자) |

레벨 좌표는 두 경로로 소비된다:

- **경로 A — 즉발 신호 엔진(legacy)**: 개별 신호 엔진이 진입·SL·TP를 자체 산출(고정 RR geometry 또는 ATR/스윙 기반)한 뒤, `executor`가 후처리(`structural_stop` → `stop_floor`)로 SL을 구조·노이즈 플로어에 맞춘다.
- **경로 B — 존 시나리오(Phase 6, 현행 주력)**: `zone_scenario`가 SR 존 경계에서 진입/SL/TP 절대좌표를 enqueue 시점에 산출 → `scenario_fire`가 가격 도달 시점에 TradeSignal로 발주. 이 경로는 SL이 이미 구조좌표로 확정돼 있어 `structural_stop`·`stop_floor` 후처리를 **우회**한다.

**현행 주력 = 경로 B(코드 확정, 운영 판단 근거).** `scenario_queue.py` 헤더(B5, 대표님 "단일 알고리즘" 지시)가 명시: **즉발 진입 경로와 `CRYPTO_TRADING_STYLE`/`CRYPTO_SCENARIO_ENTRY_ENABLED`/`CRYPTO_SCENARIO_EXECUTE_ENABLED` 토글 env를 전부 삭제하고 zone-entry를 유일 진입 알고리즘으로 하드와이어**했다(`is_scenario_entry_enabled()`/`is_scenario_execute_enabled()`는 호출부 계약 유지용 함수명만 남기고 **항상 True** 반환 — 켜고 끄는 토글 아님). 따라서 경로 A의 엔진 native SL/TP는 이제 (i) enqueue 전 seed 좌표와 (ii) `zone_scenario` None(zone 부재/무효) 시 fallback으로만 존속한다. `executor.execute_signal`도 진입 시 `build_zone_scenario`를 재호출해 zone 구조좌표를 우선 채택하나, 이는 **관측 메타(structural_exit_target 등, 주문/SL/사이징 무관)** 배선이다(`executor.py:994-1013`, `scenario_coord_observe_enabled`). 결과적으로 라이브 fire는 경로 B가 지배하고, 경로 A 후처리(§1.10 structural_stop→stop_floor)는 zone carve-out으로 우회돼 **비-zone `sl_basis` 신호에만 잔존**한다.

### 1.1 S/R 존 생산 — `sr_levels.py` (계산 SSOT의 심장)

`sr_levels`는 두 개의 구식 S/R 생산자(per-TF 마이크로 피벗 `_nearest_sr`, 전 TF 단일 병합 `build_zone_map`)를 대체하는 **단일 생산자**다(`sr_levels.py:1-22`). 설계 불가침 원칙(`:8-20`): ① 레벨 수식 재작성 금지 — 기존 생산자(swing·volume_profile·fibonacci·key_levels) 출력만 ingest. ② 강도는 raw feature로만 emit(가중치 하드코딩 금지). ③ TF별 tol = k×해당 TF의 ATR + chain-merge 차단. ④ center 단일 라우팅(한 존은 지지·저항 중 한쪽만).

**데이터 구조**(`:90-133`):
- `GradedZone`(frozen) — 한 TF의 S/R 밴드 + 강도 raw feature 7종: `tf, center, lo, hi, role("support"|"resistance"|"straddle"), prominence_atr, touch_count, volume_at_level, family_density, age_bars, width_atr, families, n_levels`. `density` property(`:107`)는 `family_density`의 duck-type 별칭(소비자 호환).
- `TFLevels` — 한 TF의 `atr` + `supports`/`resistances` 튜플.
- `SRLevelMap` — `current_price` + `by_tf` 딕셔너리.
- `StyleSR` — 스타일 참조 TF에서 고른 `nearest_support`/`nearest_resistance`(진입좌표 SSOT).

**단일 TF 존 빌드 — `build_tf_levels()` (`:271-322`)**. 알고리즘 순서:
1. 가드: 캔들 ≥ 15개 ∧ `mark > 0` ∧ `wilder_atr(candles, 14) > 0` 아니면 `None`(`:274-278`).
2. **raw 레벨 수집** = `_raw_swing_levels` + `_raw_aux_levels`(`:282`).
   - `_raw_swing_levels()` (`:151-173`): multi-scale 프랙탈. `_SWING_SCALES=(2,3,5)`(`:41`) 각 스케일마다 `find_swing_highs/lows(highs, scale, scale)` 호출. prominence = `(highs[i] − base)/atr`, base = 좌우 `_PROM_WINDOW=10`봉(`:55`) 내 반대 극값. family="swing".
   - `_raw_aux_levels()` (`:176-220`): (a) volume profile POC/VAH/VAL(`compute_volume_profile(candles, buckets=20)`, family="vpvr"), (b) 피보 골든 포켓(`detect_fib_levels`의 `golden_pocket_low/high` **property**, family="fib" — ⚠️ 구판이 이를 함수 호출(`golden_pocket_low()`)해 TypeError를 `except:pass`로 삼켜 fib 계열이 SR aux에 영영 미기여하던 silent 결함을 2026-07-05 "1-e"로 봉합, `:196-202`), (c) 1d/1w 한정 key_levels(PDH/PDL·PWH/PWL·round, family="key"/"round"). aux 레벨은 prominence=0.0(강도는 touch/density가 보완). key/round는 `_AUX_DIST_CAP_PCT=0.15`(`:53`) 초과 시 drop(저가코인 비상식 major 차단).
3. **클러스터링 — `_cluster()` (`:244-268`)**: 가격 정렬 후 인접 레벨을 병합하되 **① 직전 hi와의 gap ≤ merge_tol 그리고 ② 누적 밴드폭(price−lo) ≤ max_width** 둘 다 만족할 때만(`:259`). 이 이중 조건이 chain-merge(single-linkage) 무한 사슬병합 = 고-ATR TF에서 가격의 60~120% 광폭 megaband를 만들던 핵심 결함을 차단한다. `merge_tol = min(0.5×ATR, 0.004×mark)`(`_TOL_ATR_MULT=0.5` `:43`, `_TOL_PCT=0.004` `:47`) — HTF에서는 %캡이 지배. `max_width = 1.0×ATR`(`_MAX_BAND_WIDTH_ATR=1.0` `:50`).
4. **밴드별 feature 측정**: center=(lo+hi)/2. `_measure_touch()` (`:223-241`) — 밴드를 `_TOUCH_TOL_ATR_MULT=0.25`×ATR(`:57`)만큼 확장해 각 봉 range와 교차 검사 → `touch_count`, `volume_at_level`, `age_bars`(마지막 touch 이후 경과 봉). role 라벨(`:298-303`): hi<mark→support, lo>mark→resistance, 그 외→straddle.
5. **center 단일 라우팅**(`:315-318`): `center < mark` → supports, else resistances. 구 straddle 이중계상(한 밴드를 지지·저항 양쪽에 삽입 → selector가 SUP==RES로 퇴화)을 폐기(P0b, 2026-06-15).
6. 정렬: supports는 hi 내림차순(가까운 지지 우선), resistances는 lo 오름차순.

**전체 맵 — `build_sr_map()` (`:325-336`)**: snapshot → 전(또는 지정) TF `SRLevelMap`. TF별 graceful skip. `_TF_ATTR`(`:34`)는 1m~1mo 10개 TF를 `candles_*` 속성에 매핑.

**Selector 3종** — 용도에 따라 분리:

| Selector | 용도 | 방향 기준 | 특이사항 |
|---|---|---|---|
| `select_style_sr()` (`:339-378`) | **진입좌표(주력)** | 경계 기준: support `hi<mark`, resistance `lo>mark`(비교차) | squeeze-reject 내장 |
| `select_directional_sr()` (`:381-402`) | 표시·room | center 기준(지지=center<mark 최고, 저항=center>mark 최저) | id-dedup |
| `select_significant_sr()` (`:445-476`) | 표시 전용 | center 방향 분리 | prominence 상위 top_n, reach=8×ATR(`:442`) 내 |

`select_style_sr`의 **squeeze-reject**(`:372-377`): nearest_support.hi와 nearest_resistance.lo의 gap(=진입~TP gross reward)이 `_squeeze_tol(mark)` 이하면 **무공간** → 양방향 후보 박탈(둘 다 None). `_squeeze_tol()` (`:73-87`) = `CRYPTO_SR_SQUEEZE_FEE_K`(기본 2.0) × 2×taker_fee × mark = **0.16%×mark**(기본). 이는 `entry_quality.room_sufficient` floor(4×fee_rate×entry)와 동일 fee-EV 의미축이다. 구 임계(0.4%×mark 고정, TF-blind)는 scalp(gap<0.4%)를 100% 사멸시켰다(진단: `diagnose_zone_supply` no_sr 50%).

**cross-TF 합류 승수 — `mtf_confluence_mult()` (`:413-436`)**: target 존과 다른 TF의 동방향·동가격(|center 차| ≤ `_MTF_TOL_ATR=0.5`×target ATR `:408`) 존 합류 수 → 강도 승수 = `min(1.6, 1.0 + 0.15×n_conf)`(`_MTF_MULT_PER_TF=0.15` `:409`, cap 1.6 `:410`). observe-only(좌표 불변).

**환경변수·상수 요약(sr_levels)**:
| 이름 | 기본값 | 위치 | 의미 |
|---|---|---|---|
| `CRYPTO_SR_SQUEEZE_FEE_K` | 2.0 | `:87` | squeeze fee_floor 배수 |
| `_SWING_SCALES` | (2,3,5) | `:41` | 프랙탈 스케일 |
| `_TOL_ATR_MULT` | 0.5 | `:43` | merge_tol ATR 계수 |
| `_TOL_PCT` | 0.004 | `:47` | merge_tol %-캡(HTF 지배) |
| `_MAX_BAND_WIDTH_ATR` | 1.0 | `:50` | 밴드 폭 상한(megaband 차단) |
| `_AUX_DIST_CAP_PCT` | 0.15 | `:53` | key/round 거리캡 |
| `_PROM_WINDOW` | 10 | `:55` | prominence 측정 윈도 |
| `_TOUCH_TOL_ATR_MULT` | 0.25 | `:57` | touch 판정 tol |
| `_ATR_PERIOD` | 14 | `:58` | Wilder ATR 주기 |
| `_SIG_REACH_ATR_MULT` | 8.0 | `:442` | significant reach |

### 1.2 swing 프랙탈 최하위 SSOT — `indicators.find_swing_highs/lows`

모든 스윙 감지의 계산 원천(`indicators.py:418-452`). `find_swing_highs(values, left=2, right=2, strict=True)`: 인덱스 i가 좌 `left`봉·우 `right`봉보다 높으면(strict=`>`, non-strict=`>=`, 평평한 고점 tie 포함) 스윙. `sr_levels._raw_swing_levels`(scale 2/3/5), `key_levels._detect_swings`(2,2,strict=False), `fibonacci.detect_fib_levels`(3,3)가 전부 이 함수를 재사용 — 스윙 계산 이원화 방지(개편 1-a/1-b 수렴).

### 1.3 key_levels — 구조 레벨 + 라운드 넘버 (`key_levels.py`)

`analyze_key_levels(current_price, candles_1d, candles_1h, proximity_pct=0.005)` (`:57-131`):
- **PDH/PDL**(전일 고저, strength 4) — 일봉 ≥ 2개 필요(`:74-81`).
- **PWH/PWL**(전주 고저, strength 5) — 일봉 ≥ 7개(`:84-93`, 어제 종료 7봉 max/min).
- **1h 스윙**(strength 2) — `_detect_swings`(lookback 20, 5-bar 프랙탈 strict=False)(`:138-157`).
- **라운드 넘버**(strength 2) — `_find_round_numbers`(`:160-175`): step = 가격 자릿수 기반(BTC~95000→step 1000), 현재가 ±10% 내 ±3 offset.
- 현재가 ±10% 초과 레벨 필터, 가격순 정렬(`:104-109`).
- `KeyLevelsReport`: `nearest_support/resistance`, `at_support/at_resistance`(±0.5% 근접), `near_round_number`, `confluence_bonus` property(`:44-54`, 지지 +8/저항 −8/라운드 +3).

소비: `sr_levels._raw_aux_levels`가 1d/1w에서만 호출(`sr_levels.py:206-219`). `strength`(타입별 하드코딩 1-5)는 sr_levels에서 무시된다(raw feature가 대체).

### 1.4 피보나치 (`fibonacci.py`)

상수: `RETRACEMENT_LEVELS=(0.236, 0.382, 0.5, 0.618, 0.786)`(`:26`), `EXTENSION_LEVELS=(1.272, 1.382, 1.5, 1.618, 2.618)`(`:27`), `GOLDEN_POCKET=(0.5, 0.618)`(`:30`).

`detect_fib_levels(candles, lookback=60, swing_left=3, swing_right=3, tolerance_pct=0.5)` (`:77-152`):
- 최근 60봉 내 `find_swing_highs/lows`(3,3)로 스윙 추출(`:100-101`).
- **direction 결정**: 가장 최근 스윙이 high면 uptrend(HH 후 되돌림), low면 downtrend(`:109-128`).
- `_build_levels`(`:55-63`): uptrend = `HH − (HH−LL)×r`, downtrend = `LL + (HH−LL)×r`.
- `_build_extensions`(`:66-74`): TP 후보 확장 레벨.
- `golden_pocket_low/high`는 **property**(`:47-52`) — uptrend는 0.618/0.5, downtrend는 0.5/0.618.
- `in_golden_pocket`: 현재가가 0.5~0.618 ± tolerance 안인지.

소비: `FibonacciPullback` 신호 엔진(`fibonacci_pullback_signal.py:63`, SL basis="combined:fib+atr"), `sr_levels._raw_aux_levels`(골든 포켓만). ⚠️ Elliott 엔진의 0.382/0.618은 파동이론 상수라 별개(통합 대상 아님, `structure.md`).

### 1.5 zone_score — 존 강도 정규화·합성 (observe-only, `zone_score.py`)

박사패널(미시구조/통계/퀀트/행동재무) 연구 기반의 강도 점수 엔진. **핵심 상태: 라이브 진입·방향·사이징에 미연결(observe-only)** — production 소비자 0이 의도된 설계다(AUC>0.55 게이트 통과 전까지, `:9-10, :50-51`).

- **S1 raw feature 정규화 — `compute_zone_features()` (`:283-319`)**: `GradedZone`의 6 raw feature를 [0,1]로 정규화. `pivot_prominence`(임계앵커 1×ATR=0.5, 2×ATR=1.0 `:132-138`), `retest`(역U 곡선 peak=3 `:56, :141-146`), `family_diversity`(/5 `:149-152`), `recency`(지수감쇠 exp(−age/τ_TF) `:65-70, :155-162`), `width_precision`(좁을수록 1 `:165-174`), `volume_at_level`(log-ratio, vol_ref 필요). ctx 주입 시 VP/VWAP/EMA/liq/hvn proximity도 산출(`:222-280`).
- **S3 강도 합성 — `compute_zone_strength()` (`:402-472`)**: `strength = q_base × (1+s_conf) × mtf_zone_mult × (1+approach_mod)`. `q_base`는 base prior 가중(`_BASE_PRIOR_WEIGHTS`: s_vol 0.35/retest 0.25/prominence 0.20/recency 0.20 `:336-341`)의 honest-cap 가중평균. `s_conf`는 family 별(struct/value/dyn/deriv/vnode) confluence. `s_vol`은 touch-vol ⊕ VP proximity의 noisy-OR(이중카운트 차단 `:368-377`).
- **`grade_zones()` (`:475-511`)**: population 분위 + 절대 floor 하이브리드 등급(S/A/B/C). ⚠️ **offline validator 전용**(라이브 미연결) — 명시 주석(`:479-480`).
- 정직 표기(`:18-22`): 정규화 *방법*(임계앵커·역U·지수감쇠)은 established, 구체 *계수*는 weak_shadow_tune(연구 prior 출발점, 섀도우로 보정).

관측 기록: `engine_profile.py:674-716`가 진입 target 존(select_style_sr)에 대해 zf_*/zstr_* feature를 `entry_decisions`에 record-only emit(IC 측정 토대, 진입 무관 — `compute_zone_features`/`compute_zone_strength` import `:683-685`, zf_ emit `:690-697`, zstr_ emit `:704-716`).

### 1.6 손절 계산

**손절 바닥 — `stop_floor.apply_stop_floor()` (`stop_floor.py:82-166`)**. `stop_dist = max(원래 stop_dist, floor_pct × width_mult × entry [, atr_mult × atr])`. widen-only(절대 조이지 않음). 배경(`:5-11`): 저TF scalp의 작은 ATR×작은 배수가 스탑을 노이즈 플로어 아래(0.059%, 왕복수수료 0.08%의 1/6)로 떨어뜨려 '노이즈 사망'하던 것을 교정.
- **zone_scenario carve-out**(`:104-105`): `sl_basis=="zone_scenario"`면 no-op(구조가 SL을 정하므로 노이즈 floor가 덮어쓰면 안 됨).
- style-aware(`:120-123`): `get_style_sl_geometry(signal.trade_style).width_mult` 적용(scalp ×1.0=byte-identical, day ×1.5, swing ×2.0).
- SL 확장 시 TP 동일 배율 확장(RR 보존, `CRYPTO_STOP_FLOOR_SCALE_TP` 기본 ON). RR 보존 후 `fee_edge_gate`가 최종 EV 심판.
- 적용 후 `sl_basis`를 "floor"로 재스탬프(last writer, `:150-159`).
- 환경변수: `CRYPTO_STOP_FLOOR_ENABLED`(1), `CRYPTO_STOP_FLOOR_PCT`(0.0035=0.35%), `CRYPTO_STOP_FLOOR_ATR_MULT`(0.0=ATR항 비활성), `CRYPTO_STOP_FLOOR_SCALE_TP`(1).

**구조 손절 — `structural_stop.py`**. 스탑을 구조 무효화 지점(최근 스윙 저/고점) 너머로 넓혀 노이즈 밖에 둔다(HARD_SL 0%WR 근본 대응, `:3-6`).
- `apply_structural_stop(signal, candles, atr)` (`:82-157`): widen-only. `_swing_extreme`(최근 n봉 min low/max high `:64-79`) ∓ ATR 버퍼. `struct_sl = swing ∓ atr×_ATR_BUFFER×width_mult`. 거리 cap(`_MAX_PCT`)으로 광폭 방지. 적용 시 `sl_basis="structural"`.
- style geometry(`:104-107, :112, :124`): `lookback_mult`(swing window 깊이)·`width_mult`(버퍼·cap) 배수. scalp ×1.0=byte-identical.
- `compute_structural_trail_candidate(position, candles, atr)` (`:160-189`): 보유 중 구조 트레일 — 새 스윙(지지선) 형성 시 그 위로 버퍼 두고 SL 상향(대표님 2026-07-08 "밑에서 횡보하다 새 지지선 생기면 그 위로 끌어올림"). ratchet은 호출자 몫. 진입 시점과 동일 스윙 SSOT(`_swing_extreme`) 재사용.
- 환경변수: `CRYPTO_STRUCTURAL_STOP_ENABLED`(1), `_LOOKBACK`(10), `_ATR_BUFFER`(0.25), `_MAX_PCT`(0.03), `_SCALE_TP`(1).

**SL 기준 레지스트리 — `sl_basis_registry.py`**. 각 신호의 SL이 실제 무엇에 근거하는지 정직 라벨링(학습 귀속용). 통제 어휘(`:10-22`): `atr`/`pct`/`liq`/`swing`/`combined:DOMINANT+secondary`/`inherited`/`structural`/`persona_atr`/`llm_atr`/`floor`/`zone_scenario`. `SL_BASIS_BY_ENGINE`(`:36-94`)는 40+ 엔진의 실제 SL 산출 수식을 파일:라인 근거로 매핑(2026-06-01 서브에이전트 4기 감사). `resolve_sl_basis`(엔진 native `:103`), `executed_sl_basis`(persona override 반영 `:113`), `override_basis`(다운스트림 last-writer 라벨 `:127`).

### 1.7 익절 계산

**TP 정책 — `tp_policy.resolve_tp_policy(grade, trade_style)` (`tp_policy.py:121-131`)**. grade × style 테이블 조회:
- `_SCALP_POLICY`(`:52-77`): A+ = TP1 50%+Donchian 5봉 트레일+BE, A = TP1 50%+BE(트레일 없음), B = TP1 100% 즉시종료.
- `_SWING_POLICY`(`:83-108`): A+ = TP1 30%+Donchian 20봉 트레일, A = TP1 50%+Donchian 10봉, B = 100% 종료. day 스타일은 swing 테이블 사용(`:130`, day 조기절단 방지).
- `TPPolicy`: `tp1_qty_pct, close_at_tp1, move_to_be_at_tp1, trail_mode(none/donchian/atr), trail_lookback, trail_atr_mult`.
- `compute_donchian_trail_long/short`(`:134-161`): 최근 N봉 low/high 추종(SL ratchet). long = `max(current_sl, min(recent_lows[-lookback:]))`.
- 소비: `simulator.py:1099`(백테), `position_monitor`(라이브 관리). 승격 시 익절분 방어선 남기고 구조 손절로 확장(본절 당김 금지, IMP-359).

**청산 깊이 — `exit_depth.compute_tp_structure_fit()` (`exit_depth.py:25-80`)**. 진입 시점 엔진 TP1 깊이(R)와 구조 room(다음 반대 zone까지, R)을 비교(observe). 분류: `beyond_structure`(TP가 구조 너머 → MR이면 도달난망, 시간컷 위험), `at_structure`(구조 맞춤, MR sweet spot), `short_of_structure`(구조 못 미침, 추세형이면 room 남김). enforce(TP를 구조로 당김)는 cohort n≥30 검증 후에만 — **uncalibrated로 TP 변경 금지**(`:16-17`).

### 1.8 최대 소비자 — `zone_scenario.build_zone_scenario` (경로 B)

레벨 좌표의 최대 실소비처. 엔진이 방향(side)만 주면 SR 존 경계에서 진입 시나리오 좌표를 산출한다(ATR 배수 아님 — 구조가 좌표를 정한다, `zone_scenario.py:1-16`).

- **스타일 참조 TF**: `StyleSpec.sr_tfs`(`trade_style_policy.py:50-57`) — scalp=(1m,5m,15m), day=(15m,1h), swing=(4h,1d,1w). scalp 진입이 1d/주월봉 좌표를 받던 TF 미스매치(조기청산 뿌리)를 치료. `srmap = build_sr_map(snapshot, tfs=sr_tfs)`(`:217`) → `ssr = select_style_sr(srmap, sr_tfs, mark)`(`:220`).
- **geometry(long; short 미러) (`:236-284`)**:
  - `target` = nearest_support, `opposite` = nearest_resistance. 둘 중 하나 None → `no_target_zone` 차단.
  - `enter1 = target.hi`(하락하며 첫 접촉). born_pct 불변: `enter1 < mark`(되돌아옴 진입, 끝물 FOMO 차단 `:238-239`).
  - `enter2` = cross-TF 더 깊은 지지 밴드.hi(평단, `sl_mode="tight"`면 단일 leg `:240-247`).
  - `structural_sl = floor_zone.lo − _sl_buffer_atr()×atr`(`:252`, `CRYPTO_SCENARIO_SL_BUFFER_ATR` 기본 0.25). enter2 산출 전 고정(no-retreat).
  - `tp` = enter1 위 최근접 구조(overhead, `:259-262`) — 구 tp=opposite.lo(mark 기준)가 중간 저항을 건너뛰어 과대설정 → fire tp_room_blocked(진입 0 근본)를 치료한 enter1-기준 통일.
- **불변식 검증**: long은 `structural_sl < enter1 < tp`(∧ enter2면 `structural_sl < enter2 < enter1`), 위반 시 None(큐 오염 차단 `:288-301`).
- **하드 플로어 게이트(순서대로)**:
  1. straddle 가드(`:227-228`): target이 현재가 관통 밴드거나 target is opposite → None.
  2. min_sl_distance(`:308-312`): `|enter1 − structural_sl| < scenario_min_sl_pct()×enter1`면 reject. 임계는 stop_floor 노이즈 플로어 재사용(직관 신규임계 금지).
  3. room 게이트(`:339-340`): room 산출됐는데 `room_fav_r ≤ 2×fee_r`면 `room_insufficient`.
  4. -EV 게이트(`:353-370`): `is_negative_ev(entry_rr, p_win)` = EV = p_win×RR − (1−p_win)×1R < 0이면 `rr_poor`. p_win = 셋업별 shrunk 승률(`resolve_entry_p_win`, 백테는 결정론 값 주입). 2-leg는 blended 평단 RR로 평가.

### 1.9 경로 B 발주 — `scenario_fire.build_scenario_signal` (`scenario_fire.py:69-154`)

ZoneScenario record + leg + 현재 mark → MARKET 진입 TradeSignal. `SL = structural_sl`, `TP1 = tp`, `TP2 = tp + _TP2_EXTENSION×(tp − mark)`(`:97`). 좌표 무결성 재검(long `sl<mark<tp`, `:94-96`) + fire-시점 min SL 거리 가드(`:108-112`, enqueue 후 mark가 overshoot한 경우 노이즈 즉시손절 차단). `engine_name="ZoneScenario"`로 학습 분리(원엔진은 `source_engine` 보존), `sl_basis="zone_scenario"`(structural/floor 후처리 우회 신호).

### 1.10 executor 후처리 순서 (경로 A)

즉발 신호는 `executor.execute_signal`에서 순차 후처리(`executor.py`):
1. 재anchoring(re-anchor SL/TP를 mark 기준으로) `:669` 이전.
2. **structural_stop stage** `_apply_structural_stop_stage`(`:744` 호출, `:1920-1956` 정의) — zone_scenario 진입이면 skip(`:1930-1931`).
3. **stop_floor stage** `_apply_stop_floor_stage`(`:793` 호출, `:1888-1917` 정의) — zone_scenario 진입이면 내부 carve-out으로 no-op.
4. 이후 SEQ/sizing/risk_gate/submit이 확정된 SL 기준으로 qty 재계산(risk% 자동 보존).

핵심: structural_stop이 먼저(구조 너머로 넓힘) → stop_floor가 보조(구조 SL이 이미 넓으면 no-op, 노이즈 플로어로만 잔존).

### 1.11 기타 소비처

- `engine_profile.py:640-673` — 대시보드 표시(select_directional_sr/select_significant_sr, 15m 존 폭 렌더링). record-only.
- `engine_profile.py:927` — `compute_tp_structure_fit`(exit_depth) observe 기록.
- `btc_multitf_state.py:175-180` — BTC anchor용 select_directional_sr.
- `simulator.py:1099` — 백테 TP 정책(resolve_tp_policy 라이브 함수 공유).

### 1.12 불변식 (현행 준수)

- 실거래 절대 차단(mainnet 주문 raise), kill_switch fail-CLOSED, 주문 단일경로(발주 seam 1개).
- regime/macro = 소프트 prior(방향 hard-veto 금지) — 레벨은 방향을 만들지 않는다(지지=롱 후보/저항=숏 후보는 setup, 방향 veto 없음).
- lookahead 금지(closed-candle only) — `CRYPTO_DROP_FORMING_BAR=1` 미완봉 드롭, ATR/스윙 전부 확정봉만.
- 좌표 계산은 SSOT 참조 강제 — 소비처 로컬 재계산 금지(structure.md §2).

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

현행 레벨 계층은 "SSOT 수렴"이라는 개편 1단계 목표를 상당 부분 달성했다(1-e 좌표 일원화 커밋, 감사 신규 결함 0). 그러나 이 백서의 관점(레벨을 처음부터 다시 설계)에서 보면 다음 문제·부족·중복·과잉이 남는다. **자기 구조 비판을 포함한다.**

**P-1. 라벨↔실체 불일치 (구조도 vs 실코드)**. `flow/03_levels/structure.md`는 "SR 계산 = sr_levels·key_levels·**confluence**·zone_score"로 confluence.py를 SR 겹침 모듈로 열거하나, 실제 `confluence.py`는 SR과 무관한 **분석 confluence 게이트**(`analyze_snapshot` — chart/vol/event/book → score 0-100 + block 플래그)다. SR 겹침·family confluence는 실제로는 `zone_score.py`(s_conf)·`sr_levels.mtf_confluence_mult`에 있다. 문서-코드 드리프트로, 레벨 SSOT 지도가 틀린 파일을 가리킨다.

**P-2. zone_score 전체가 dead weight (관측-only의 과잉)**. `zone_score.py`(517줄)는 S1 정규화 + S3 합성 + grade_zones까지 완비돼 있으나 **라이브 소비자 0**이다(진입·방향·사이징 미연결, 명시 의도). `engine_profile`이 zf_*/zstr_* 44필드를 매 진입결정마다 record-only로 emit하지만, 이 IC 측정 루프는 "AUC>0.55 게이트" 통과를 전제로 하는데 그 측정(Stage-2 cohort)은 아직 돌지 않았다. 즉 **강도 점수 인프라 전체가 "언젠가 쓸지도" 상태**로 매 스캔 CPU를 소모한다. via-negativa 관점에서 이는 결과물 복잡도 부채다.

**P-3. 두 SL/TP 경로의 이원성 (경로 A vs B)**. 즉발 신호(경로 A)는 엔진 native SL(ATR/스윙/pct) → structural_stop → stop_floor 후처리를 거치고, 존 시나리오(경로 B)는 enqueue 시점 구조좌표로 이를 우회한다. 두 경로가 **다른 SL 산출 로직**을 쓴다. sl_basis_registry가 40+ 엔진의 제각각 SL 수식(1.0/1.2/1.5/1.8×ATR, 고정 0.4%/1%, swing±0.3×atr…)을 정직 라벨링하는 것 자체가 이 파편화의 증거다 — **SL geometry가 40곳에 하드코딩**돼 있고 레벨 SSOT는 그중 경로 B만 통제한다.

**P-4. 파라미터가 대부분 미검증 prior (0-A 유예)**. squeeze fee_K(2.0), merge_tol(0.5×ATR/0.4%), max_width(1.0×ATR), touch 역U peak(3), recency τ(TF별 12~72봉), style geometry 배수(day 1.5/2.0, swing 2.0/4.0), stop_floor 0.35% — 거의 전부 "weak_shadow_tune / TBD-data"로 명시된 연구 prior다. 정직하나, **forward 검증 루프(cohort net-R)가 아직 이들을 확정하지 못했다**. 특히 style geometry(day/swing width_mult)는 조기청산의 핵심 레버인데 순수 추정값이다.

**P-5. touch/prominence의 lookahead-free하나 survivorship 편향**. touch_count는 전체 캔들 히스토리를 스캔하는데, "많이 테스트된 레벨"은 아직 안 깨진 레벨만 살아남은 것(survivorship)이라 역U 곡선(peak=3)의 정당성이 표본 편향에 노출된다. prominence도 고정 ±10봉 윈도라 TF·변동성 레짐에 불변(스케일 의존).

**P-6. squeeze 무공간 판정의 좌표 틀 한계 (진단 근거)**. research.md가 이미 지적: squeeze는 "gap을 최근접 zone으로만 측정하는 틀" 때문에 저변동장 scalp를 전멸시켰다. fee_floor로 임계는 교정했으나, **nearest-only 측정**(다음 반대 구조 하나만 봄) 자체는 남아 있다 — 중간 구조·부분 room·계단식 TP를 고려하지 않는다.

**P-7. 유동성/시장구조 레벨 부재**. 현행 family는 swing/vpvr/fib/key/round 5종. **liquidation 클러스터(청산 히트맵)·order block·FVG(imbalance)·anchored VWAP** 같은 crypto perp 특유의 시장구조 레벨은 zone_score ctx에 liq_proximity/hvn_score 훅만 있고(대부분 결측), sr_levels family에는 없다. plan.md의 folklore 이중검증에서 접근각도·VWMA100은 기각됐으나 `prior_touch_count`·`dist_session_vwap`는 observe-only 후보로 남아 미배선.

### 2-2 자료조사

> flow research.md(SR 2단 클러스터·chain-merge 버그 수정·fee-relative squeeze·구조 SL) 흡수 + WebSearch 신규 보강. 출처는 peer-reviewed / practitioner / vendor로 등급 구분한다. 적대적: 근거가 약하거나 folklore인 지점을 명기한다. **cross-cutting 경고**를 먼저 둔다.

**Cross-cutting (가장 load-bearing).** Park & Irwin (2007), "What Do We Know About the Profitability of Technical Analysis?", *Journal of Economic Surveys* — 현대 92개 연구 메타서베이(58 positive/24 negative/10 mixed). 그러나 positive 결과의 대부분이 **data-snooping·ex-post 규칙선택·비현실적 비용/리스크 추정**으로 오염. *peer-reviewed.* (https://onlinelibrary.wiley.com/doi/abs/10.1111/j.1467-6419.2007.00519.x) → **모든 레벨-기반 edge 주장은 (a) 거래·펀딩 비용 (b) OOS/walk-forward (c) 랜덤-레벨 대조 baseline 셋을 통과해야 한다.** 이것을 재설계의 승격 게이트("Park-Irwin gate")로 편입한다.

**주제 1 — S/R 탐지 방법론.**
- **Osler (2000), "Support for Resistance," FRBNY Economic Policy Review** — 실무 S/R 레벨이 intraday 추세중단을 예측함을 실증. 메커니즘 = **라운드넘버 주문 클러스터링**: 익절 주문은 라운드넘버 *에* 몰려(반전/저항), 손절 주문은 라운드넘버 *바로 너머에* 몰림(돌파 시 모멘텀). S/R이 "왜 작동하나"에 대한 가장 인과적인 peer-reviewed 근거. (https://www.newyorkfed.org/research/epr/00v06n2/0007osle.html)
- 미시구조 보강: Euronext limit-order 클러스터링·Bhattacharya et al.(2012, NYSE) left-digit/threshold 효과 — 라운드 가격에 depth 누적 → de-facto 배리어. *peer-reviewed.* 암호화폐 복제: "Buy-Sell Imbalances On and Around Round Numbers in Cryptocurrencies" (*ScienceDirect*, https://www.sciencedirect.com/science/article/abs/pii/S106297692600058X).
- **SOTA 알고리즘 = 밀도 클러스터링**(단순 피벗 아님): 프랙탈 피벗으로 후보 스윙 → DBSCAN(터치 밀도 기반, 클러스터 수 사전지정 불요) 또는 K-means로 **존** 합성. 우리 "존" 프레이밍과 정합. *practitioner/vendor.*
- **적대적**: DBSCAN eps/MinPts는 수동 튜닝이 전부(auto-parameterization은 미해결). 터치-카운트 "검증"은 문헌 표준 임계 부재 — **"3터치=유효"는 folklore**(측정값 아님). → 강도는 이진이 아니라 연속 점수(터치밀도×볼륨×recency)로 표현하라.

**주제 2 — Volume Profile / VPVR / Anchored VWAP.**
- Steidlmayer Market Profile(CBOT, 1985) 계보 — 경매이론(가격발견 vs 가치수용). POC/VAH/VAL·70% Value Area가 정의된 산출. HVN=가격 감속/흡수 존, LVN=관통 존, POC=평균회귀 자석. *practitioner*(경매이론 자체는 non-peer-reviewed).
- **Anchored VWAP** = 감사가능한 기관 실행 벤치마크(펀드가 이에 대해 측정됨) → 유의 스윙/이벤트에 anchor하면 그 시점 이후 보유자 평단 = **Fib보다 강한 first-principles 근거**.
- **적대적**: VPVR 레벨이 OOS 예측력을 갖는다는 **peer-reviewed 연구 부재**(전부 vendor/practitioner). 프로파일 shape는 lookback/anchor(주관 입력)에 민감. → POC/VA는 "메커니즘 있는 구조 참조 레벨"이지 검증된 예측기가 아니다.

**주제 3 — 유동성 기반 레벨(crypto perp).**
- **청산 히트맵**(CoinGlass de-facto 표준): 레버리지 포지션 집계로 강제청산 클러스터 추정 → 자석/스톱헌트 타깃/돌파연료. 청산 캐스케이드는 *기계적* 강제주문이라 서사형 레벨과 다름. *vendor.* 유동성 풀 = 청산+resting SL/TP/limit 겹침. 오더북 wall = 대형 resting limit.
- **적대적(중요)**: 히트맵은 **추정/모델**(거래소가 실제 청산가 미공개, vendor마다 불일치). 오더북 wall은 **spoofable**(접근 시 소멸). 예측력 peak-reviewed 검증 0, 이론이 reflexive. → **컨텍스트 오버레이로만, 단독 레벨 금지.** Osler 라운드넘버 메커니즘이 이를 부분 재유도(손절이 라운드넘버 너머 몰림).

**주제 4 — ICT Order Blocks & FVG.**
- **알고리즘 정의(코드화 가능)**: OB = 강한 displacement 직전의 마지막 반대색 캔들(상승 전 마지막 하락종가=bullish OB). FVG/imbalance = 3캔들 패턴(캔들1 고가와 캔들3 저가 미겹침=비효율 갭). 완전 rule-codable.
- **적대적(선두 서술)**: "기관 주문이 블록에 대기"라는 서사는 practitioner 내부에서도 **마케팅 내러티브**로 반박(더 검소하게는 기존 supply/demand·Wyckoff 축적 로직). **peer-reviewed 백테스트 0**, 기존 "백테스트"는 소표본·방법론 미공개·survivorship. ICT 자체가 discretionary("high-probability OB"를 사후선택=반증불가). → **6주제 중 folklore 최다.** 쓰려면 기계적 정의 + 비용 포함 독립 백테 필수.

**주제 5 — 피보나치 효능.**
- **부정 증거가 헤드라인**: Merrill(*Filtered Waves*, 1977) — 38/50/62% 되돌림이 다른 값보다 더 자주 발생하지 **않음**("no reliably standard retracement"). Malkiel(*Random Walk*) — Fib 패턴은 통상 변동성의 산물. Wikipedia 요약: 데이터로 유의성 확인 불가. *Merrill=practitioner-rigorous, Malkiel=peer-reviewed.* (https://en.wikipedia.org/wiki/Fibonacci_retracement)
- best-case = **self-fulfilling**(모두가 0.618/골든포켓에 반응), φ 고유 성질 아님. pro-Fib 소스는 랜덤-레벨 대조 없는 vendor 블로그.
- → Fib에 독립 예측력 부여 금지. 유지 시 0.5/0.618을 "인기 조정 좌표"로만 정당화하고 **항상 메커니즘 레벨(라운드넘버·VWAP·POC·전스윙)과 co-locate**, 단독 SL/TP anchor 금지.

**주제 6 — SL/TP 배치.**
- **변동성(ATR) 기반이 고정% 우세**: 고정 스탑은 고변동에서 노이즈에 clip·저변동에서 과대. ATR 스탑은 auto-scale(≈2.0×ATR 견고 보고). *practitioner backtest(단일 vendor, 미검증).*
- **구조 스탑** = setup 무효선 너머 + **ATR 버퍼**(구조±k×ATR)로 노이즈 밴드·스톱헌트 밖에 배치(Osler §1과 연결: 스톱은 라운드넘버 너머에 몰림).
- **트레일 적대적 주의**: Chandelier Exit(HH−3×ATR)는 추세 컨텍스트서 최고 기대값이나, 다른 테스트에선 ATR 트레일이 고정 ATR 레벨에 **열위**(12개 중 4개만 +기대값, 평균 PF 0.89) — 트레일은 regime-dependent. Donchian(N봉 high/low)=구조형 대안.
- **TP/R-multiple**: reward:risk(TP=entry±R×stop거리, 2:1~3:1)가 표준, 스탑과 *동일 변동성 단위*로 exit 정의(Van Tharp R-multiple/expectancy 정본).

**증거 등급(강→약, 재설계 인코딩용)**:
1. **메커니즘 기반(1차 anchor)**: 라운드넘버/주문클러스터(Osler), Anchored VWAP(실 벤치마크), ATR-버퍼 구조 스탑. 인과 미시구조 근거.
2. **구조+개연 메커니즘(2차, gate 아닌 score)**: VP POC/VAH/VAL/HVN(실거래량이나 OOS 미검증), 청산 클러스터(기계적이나 추정·reflexive).
3. **조정/folklore(co-locate만, 단독 금지)**: Fib 0.5–0.618, ICT OB/FVG(코드화 가능하나 rigorous OOS 부재, best-case self-fulfilling).

**연구 caveat**: 주제 2–4·6은 vendor/practitioner에 크게 의존(peer-reviewed 희소). 주제 1·5·cross-cutting만 탄탄한 학술 근거. vendor 수치(PF·ATR 배수)는 **미검증 단일출처** — 자체 복제 전 load-bearing 금지.

### 2-3 정점 재설계

재설계의 북극성: 레벨 계층은 **"메커니즘 있는 좌표를 연속 강도로 산출하고, 그 강도가 실전 게이트가 되려면 Park-Irwin gate를 통과해야 하는" 단일 confluence SSOT**다. 방향은 만들지 않는다(soft prior 불변). 아래 6개 결정.

**결정 1 — 증거-등급 family 분류법(3-tier)으로 재편**. 현행 flat 5-family(swing/vpvr/fib/key/round)를 자료조사 증거 등급에 정렬:

| Tier | family | 게이트 권한 | 근거 |
|---|---|---|---|
| **T1 메커니즘** | round-number(order-cluster), anchored-VWAP, swing(구조 무효선) | hard 좌표 anchor 허용 | Osler·VWAP 벤치마크·구조 무효선 |
| **T2 구조-개연** | VP POC/VAH/VAL, HVN, liquidation-cluster | **score만**(강도 가산, 단독 anchor 금지) | 실거래량·기계적이나 OOS 미검증·reflexive |
| **T3 조정/folklore** | fib 0.5–0.618, order-block, FVG | **co-locate만**(T1/T2와 겹칠 때만 강도 보너스, 단독 레벨 생성 금지) | self-fulfilling·rigorous 근거 부재 |

입출력 계약: `GradedZone`에 `tier: int` + `families: Tuple[str,...]` 유지. `select_style_sr`의 진입 anchor 후보 = **T1 family를 최소 1개 포함하거나 T2 confluence≥2인 존만**. T3-only 존(fib 단독)은 anchor 자격 박탈(강도 보너스로만 기여). 이는 P-7(유동성/시장구조 부재)과 P-6(nearest-only)을 동시에 겨냥한다.

**결정 2 — confluence-score-first 강도 SSOT(연속·이진 폐기)**. 현재 `zone_score.compute_zone_strength`가 이미 `strength = q_base × (1+s_conf) × mtf_mult × (1+approach_mod)` 승법 confluence를 계산하나 observe-only다. 재설계: **이 연속 강도를 레벨 강도의 정본으로 승격**하되, `grade_zones`의 이진 S/A/B/C(터치-카운트 임계=folklore)는 **폐기**한다(자료조사 주제1 적대). 강도 = 독립 방법 합의도(터치밀도×볼륨×recency×family 다양성)의 연속값. 의사코드:
```
level_strength(zone) =
    q_base(prominence, retest, recency, s_vol)          # 가법 base [0,1]
    × (1 + confluence(family_tiers, mtf_agreement))     # 독립증거 합의 승수
    × recency_decay(age, tf)
# 게이트 사용은 결정 4의 Park-Irwin gate 통과 후에만.
```

**결정 3 — 두 SL/TP 경로 통합(SL geometry SSOT 단일화)**. P-3의 근본 = SL geometry가 40+ 엔진에 하드코딩되고 레벨 SSOT는 경로 B만 통제. 재설계: **`structural_sl = anchor_level ∓ k×ATR`(구조±ATR버퍼)를 두 경로 공통 SL 산출 함수로** 물질화한다. 즉 `structural_stop.apply_structural_stop`을 유일 SL geometry 생산자로 만들고, 즉발 엔진의 native SL(ATR/pct)은 **초기값(seed)일 뿐** 최종 SL은 항상 `구조 anchor ∓ ATR버퍼`로 통일(widen-only 유지). sl_basis_registry는 "40개 수식 카탈로그"에서 "seed 근거 라벨"로 축소. 입출력 계약: `resolve_structural_sl(side, anchor_zone, atr, style_geometry) → sl_price`. anchor_zone = 결정 1의 T1 우선 존.

**⚠️ 통합 시 필수 lock — 경로 B zone carve-out 보존(구현 게이트).** 현행 경로 B는 SL을 `zone_scenario`가 이미 구조좌표로 확정하고, 세 지점의 carve-out으로 후처리를 우회한다: ① `executor._apply_structural_stop_stage`가 `sl_basis=="zone_scenario"`면 structural_stop skip(`executor.py:1930-1931`), ② `stop_floor.apply_stop_floor`가 동일 조건 no-op(`stop_floor.py:104-105`, `return signal, None`), ③ fire 신호가 `sl_basis="zone_scenario"`로 스탬프(`scenario_fire.py:137`). "structural_sl을 두 경로 공통 생산자로" 통일할 때 이 carve-out을 그대로 유지해야 한다 — 통일 함수가 zone 진입에도 `n-bar swing SL ∓ ATR`을 재적용하면 **이미 구조좌표로 정해진 zone SL(예: ADA 0.17319)이 노이즈/스윙 SL로 덮여** carve-out이 애초 막던 구조좌표 상실이 재발한다. 즉 통일의 대상은 경로 A(즉발 native SL)뿐이고, 경로 B는 이미 "구조 anchor ∓ ATR버퍼"의 정본이므로 통일 함수의 zone 분기는 현행 좌표를 **passthrough**해야 한다(widen-only 불변식과 정합).

**결정 4 — Park-Irwin 승격 게이트(파라미터 load-bearing화 조건)**. P-4의 근본 = weak_shadow_tune prior가 forward 검증 없이 방치. 재설계: **어떤 레벨 파라미터도(squeeze K, merge_tol, touch 역U peak, style geometry width_mult, stop_floor %) live 게이트/사이징에 load-bearing이 되려면 세 관문 통과**를 코드-강제:
1. 비용 포함(왕복 taker + funding drag).
2. OOS/walk-forward(백테 패리티 스파인 C — "one path, two clocks").
3. **랜덤-레벨 대조 baseline**(같은 거리에 임의 레벨을 놓고 net-R 비교 — 레벨이 랜덤보다 나은가).
세 관문은 전부 **오프라인 검증**(비용 산입·walk-forward·랜덤-레벨 대조 백테)이다 — 통과 전에는 라이브 게이트/사이징에 load-bearing 금지(파라미터 미배선), 오프라인 3관문을 통과하면 즉시 전면 배선/교체(라이브 관측 대기 아님). 이 게이트가 "0-A prior → 오프라인 백테 confirm → 교체" 루프를 비공식 관행에서 코드 계약으로 승격한다.

**결정 5 — squeeze/room을 nearest-only에서 계단식(laddered) room으로**. P-6 근본. 현행 squeeze = nearest 반대구조 하나까지 gap. 재설계: room = **enter1 위/아래 모든 구조까지의 계단식 부분 room 합**(각 구조를 부분 TP 후보로, 결정 1의 T1/T2 강도 가중). fee_floor 임계(0.16%)는 유지(산수적 정당)하되 측정 틀을 "다음 하나"에서 "구조 사다리"로 확장 → 저변동장에서도 중간 구조로 부분 익절 room 인정. anchored-VWAP·POC를 계단 노드로 포함(주제2 근거).

**결정 6 — zone_score dead weight 처분(via-negativa)**. P-2. 두 갈래 중 택1: (a) 결정 2·4의 **오프라인 Park-Irwin 게이트를 통과하면 연속강도를 전면 배선**(구 grade_zones 삭제 교체) 또는 (b) 게이트 harness가 아직이면 zf_*/zstr_* 44필드 emit·`grade_zones`를 **프룬**(매 스캔 CPU 부채 제거, 필요 시 git에서 복원). 권장 = **(b) 프룬 후 결정 4 게이트를 통과할 최소 feature만 재도입** — "언젠가 쓸지도" 인프라 전체를 상시 emit하는 것은 결과물 복잡도 부채(via-negativa 기본값=빼기). 단, 청산-cluster·anchored-VWAP(T1/T2 신규 신호)는 결정 1에서 first-class로 신설하므로 순증이 아니라 교체다.

**불변식(재설계 준수)**: 실거래 절대 차단 · kill_switch fail-CLOSED · 주문 단일경로 · **레벨은 방향 veto 금지**(confluence 강도는 soft 품질점수, side는 setup이 결정) · lookahead 금지(closed-candle only, anchored-VWAP anchor도 확정봉·명시 실험). T2/T3(청산·OB/FVG/fib)는 단독 게이트 절대 금지(reflexive/folklore) — 강도 가산·co-locate만.

### 2-4 이행 경로

기존→정점 갭을 **전면 교체 슬라이스**로 밟는다 — 각 슬라이스는 검증(과거 데이터 오프라인 백테·랜덤-레벨 대조·회귀 pytest·2-lens REFUTE)을 **교체 전 오프라인에서 완료**한 뒤 기존 로직을 수정/삭제 교체하고 이행용 플래그를 남기지 않는다. 정책급/민감(진입·SL) 변경도 라이브 섀도우 병행이 아니라 오프라인 백테+REFUTE로 선검증한다.

| # | 슬라이스 | 성격 | 선행/게이트 |
|---|---|---|---|
| M0 | **문서 정합(P-1)**: structure.md의 "confluence.py=SR" 오기를 zone_score/mtf_confluence_mult로 정정 | 문서-only, 거동 무변경 | 즉시 |
| M1 | **family에 `tier` 필드 부착(결정 1)**: 기존 5-family를 T1/T2/T3로 분류만(강도·anchor 자격 로직 미변경) | byte-identical(라벨 부착) | M0 |
| M2 | **anchored-VWAP·round-number·liquidation-cluster를 T1/T2 family로 신설**: sr_levels aux producer 교체(결정 6-b 프룬과 동시 — 순증 아닌 교체), 좌표 불변 | 과거 캔들 오프라인 백테로 신설 family 기여·회귀 0 검증 | M1 |
| M3 | **Park-Irwin gate 프레임 신설(결정 4)**: 랜덤-레벨 baseline harness + 비용/OOS 관문을 스파인 C(백테 패리티)에 연결 | 신규 검증 인프라 | flow F2(백테 패리티) 선행 |
| M4 | **confluence 연속강도로 grade_zones 이진등급 교체(결정 2·6)**: zone_score 연속강도를 강도 SSOT로 전면 교체, 이진 S/A/B/C 삭제 | grade_zones 폐기 회귀 pytest + 오프라인 IC 검증(load-bearing은 M3 Park-Irwin 통과 후) | M3 |
| M5 | **anchor 자격 규칙 배선(결정 1)**: T3-only 존 anchor 박탈·T1우선 = 진입좌표 전면 교체 | M4 + Park-Irwin 오프라인 PASS + 2-lens REFUTE(교체 전) | M4 |
| M6 | **계단식 room(결정 5)**: squeeze/room을 nearest→laddered로 전면 교체 | M5 + 과거 데이터 오프라인 백테로 no_sr/진입건수·net-R 검증(교체 전) | M5 |
| M7 | **SL geometry 통합(결정 3)**: structural_sl을 두 경로 공통 SL 생산자로, 40-엔진 native SL을 seed로 축소. **최대 위험(전 엔진 SL 이동)** | 거동 변경(고위험) | M5 + 전 엔진 회귀 + 청산버퍼 게이트(flow F1) 정합 |

**핵심 순서 원칙**: M0–M1은 라벨·문서 교체라 즉시, M2는 좌표 불변 producer 교체(오프라인 백테 후). M3(오프라인 검증 게이트)가 M5–M7(진입·SL 거동 변경)의 **전제** — Park-Irwin gate 없이 파라미터를 live화하면 Park-Irwin이 경고한 data-snooping 재방이다. M7(SL 통합)은 전 엔진 SL을 움직이므로 flow 스파인 B(청산버퍼 F1) 완결 후 최후에. style geometry width_mult(day/swing) 같은 미검증 배수는 M3 게이트 통과 전까지 scalp=1.0 byte-identical 유지(현행 lock).
