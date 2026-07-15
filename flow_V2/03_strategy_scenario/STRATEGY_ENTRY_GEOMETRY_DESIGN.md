# 전략별 진입 기하 (Strategy Entry Geometry) — 설계문서 v1

> **트리거(대표님 2026-07-15):** "전략 32개인데 왜 다 똑같이 진입하나? 지지 아래 진입·1차 도달해도 진입 안 함·15m/1h 한 가지로 박으면 안 된다 — **전략마다 진입 기하가 달라야지, 그게 애초에 전략 설계에서 고려할 사항 아니냐. 간격 크면 손실 큰 경우도 걸러야 한다.**"
> **§3-K:** 예시("15m 1차/1h 2차")는 포인터. 문제 클래스 = **"진입 기하(진입 TF·분할·간격/리스크·확증 방식)가 전략에 종속돼 다양하게 설계·필터돼야 한다."** 이중트랙 조사(내부 a0e0ccc·외부 a39ad55) 근거.

---

## 0. 근본 (funnel + 라이브 실증 + 조사)

세 증상, 하나의 근본:
| 증상(라이브) | 코드 근본 (내부 조사) |
|---|---|
| 스윙인데 15m 지지 무시 (차트-진입 disconnect) | enter1/enter2가 style TF 풀(sr_tfs) **안에서만** 순환 (`zone_scenario.py:521`), SWING=4h/1d/1w |
| 1차 지정가 도달했는데 진입 안 함 (SOL enter1 77.208) | confirm_mode가 scenario_type에 획일 종속, continuation=retest_reclaim 강제 (`zone_scenario.py:1092`) |
| mode=limit인데 확증 대기 (라벨-거동 모순) | limit+retest_reclaim 조합 획일 생성 — **라이브 미진입 실증** (S2) |
| 32전략 늘려도 진입 기하 안 갈림 | **아키타입 선택이 engine 이름 화이트리스트에 하드코딩** (`_route_scenario_type` `zone_scenario.py:224`) |

## 1. 진단 — 진입 기하 3축이 전부 전략 밖에서 결정된다 (내부 조사 확증)

**진입 기하 = 3개 독립 축, 전략은 어느 것도 직접 정의 못 함:**

| 축 | 현 결정자 | 전략 영향 | 확장점 |
|---|---|---|---|
| **TF 계층/풀** | `trade_style` → `STYLE_SPECS.sr_tfs`(3버킷) | 간접(style만) | style 세분 or EntryGeometryCond |
| **아키타입/leg** (MR·breakout·sweep·continuation, single/scale_in) | **engine 이름 화이트리스트** (`_route_scenario_type`) | veto만(`scenario_types`) | **EntryCond.entry_archetype 신설** |
| **확증 방식** (zone_touch vs retest_reclaim) | `scenario_type + observe_family + entry_mode` (`confirm.py`) | **없음** | **EntryCond.confirm_mode 신설** (seam 존재) |

- StrategySpec 진입 관련 필드(`strategies.py:52-59` EntryCond) = `seq_modes / min_rr / scenario_types` — **전부 필터·veto, 선택기 아님.** 공장 소유권 주석이 "전략별 compute_sl/tp 금지"로 명시 차단(`zone_scenario.py:8`).
- **결과**: 같은 style + 화이트리스트 밖 엔진 전략들 = **byte-identical 좌표**. 예: `A_pullback_swing`·`A2_cvd_divergence_swing`·`A3_elliott_wave3_swing`·`A4_mtf_confluence_swing` 전부 동일 MR-deep swing 좌표.
- **seam(이미 존재):** `resolve_confirm_mode` 우선순위 ①이 rec의 명시 `confirm_mode` 필드(`confirm.py:173`). rec에 실리기만 하면 런타임 자동 존중 → 하류 재배선 최소.

## 2. 외부 이론 — 진입 기하는 셋업에 종속돼야 (강한 합의)

**핵심 판별 원리 (다양성 설계의 축):**
> **"2차(더 깊은) 레벨에 가격이 도달하는 것이 이 셋업의 논지를 *확인*하나 *반박*하나?"**
> · **확인** → 멀티-TF 깊은 래더 **적합** (평균회귀·깊은 눌림). 대표님 "15m 1차/1h 2차"는 **여기서만** 정당.
> · **반박** → **독(마틴게일 함정)** (모멘텀 돌파·급락 역추세·스윕). 2차 도달=논지 무효 → 물타기 파산.

**add_direction 이 셋업을 가른다** [연구합의: anti-martingale > martingale, Van Tharp = 엣지 무관 파산]:
- **추세형** = 유리방향 add (anti-martingale, 검증됨) — 더 깊이 아니라 재개 확인 방향.
- **평균회귀형** = 불리방향 한정 래더 (사전계획 유한, 하드캡).
- **모멘텀/돌파/스윕** = 단발.

**wide-gap 필터** [실무 앵커, 신뢰도 중강]: **블렌디드진입~SL 거리 > k×ATR(앵커 2×) → 스킵.** 총 리스크 = 전 tranche 합산 = **단일 예산**(tranche당 아님). ← 대표님 "간격 크면 손실 필터"의 정량 구현.

**적대 반증(중요):** 큰 주문 쪼개기 학술근거(Almgren-Chriss=시장충격)는 **리테일 크립토 사이징에 미적용**(우리 사이즈는 호가 충격 0). 다진입 정당 근거는 오직 (a)진입레벨 불확실성 (b)확인 기반 피라미딩 (c)평균회귀 래더 — 이 셋뿐. "분할=항상 좋다" 아님, **셋업 정합 시에만.**

## 3. 셋업 × 진입 기하 정합 매트릭스 (외부 조사)

| 셋업 클래스 | TF 계층 | tranche | 간격/방향 | add_direction | 무효화 | 확증 |
|---|---|---|---|---|---|---|
| 추세지속 눌림(continuation) | HTF방향+LTF진입 | 1~2 | ½ATR, **재개 확인 시** | **pro**(위로) | 추세깨짐 | 지정가 or 재개확인 |
| 추세 피라미딩(Turtle형) | 단일 | 1+최대4 | ½N, 유리방향 | pro | 반대 브레이크 | 유리방향 도달 |
| 평균회귀/레인지 페이드 | LTF+HTF 지지 | 2~3 **깊이** | 0.5~1ATR | **counter(한정)** | 레인지 브레이크 | zone_touch |
| 돌파 모멘텀(리테스트無) | 단일 | 1(or 50/50) | 없음 | 없음 | 리테스트 실패 | 즉시 or 하이브리드 |
| 돌파-리테스트 | 2단계 | 2 | 확인 기반 | pro(확인) | 리테스트 실패 | **retest_reclaim** |
| 지지/저항 반등 | 단일~2얕게 | 1~2 | 얕게 | 확인 add | 레벨 밖 | 확인 |
| 스윙실패/스윕(SFP) | 단일(LTF확인) | 1 | — | 없음 | 스윕 초과 | MSS 확인 |
| 스퀴즈/변동성확장 | 단일 | 1 | — | 없음 | 반대 브레이크 | 확장 트리거 |

## 4. 설계 — 진입 기하를 전략 클래스 속성으로 승격

**EntryCond 확장 (또는 신설 EntryGeometryCond):**
```
entry_archetype   : Optional[FrozenSet[str]]  # 전략이 선택하는 아키타입(veto 아닌 선택). None=engine 라우팅(현행)
confirm_mode      : Optional[str]             # zone_touch | retest_reclaim. None=현행 scenario_type 종속
leg_policy_hint   : Optional[str]             # single | scale_in. None=sl_mode 유도(현행)
add_direction     : Optional[str]             # pro | counter. None=아키타입 기본
max_adds          : Optional[int]             # tranche 하드캡(마틴게일 방지). None=2(현행 enter1/enter2)
# tf_layers 는 §7 결합 위험으로 v1 defer — style 유지(3대 미스매치)
```

**배선 (seam 재사용, 최소 변경):**
1. `resolve_strategy_opinion`(`policy.py:457`) 반환 dict에 `entry_archetype`·`confirm_mode`·`add_direction`·`max_adds` 키 추가.
2. `build_zone_scenario` 디스패처가 `_route_scenario_type(engine,side)` **전에** `carry.strategy_id` opinion의 `entry_archetype` 우선 소비(있으면 그 빌더로, 없으면 현행 engine 라우팅 — 하위호환).
3. 빌더가 `scn.confirm_mode`를 하드 세팅하기 전 opinion.confirm_mode 우선(`resolve_confirm_mode` 명시필드 우선 seam이 런타임 자동 존중, `confirm.py:173`).
4. `_assemble_scenario`가 opinion.max_adds·add_direction으로 leg2 생성/방향 게이트.

## 5. 게이트 (대표님 2026-07-15 정정 — 마틴게일 이분법 폐기)

> ⚠️ **초안 오류(폐기):** "counter-direction 2차 = 무조건 마틴게일 독 → 차단". 이건 **틀림.** 2차 진입(평단 낮추기)은 정상이고 필요한 전략이다 — **1차 지점이 완벽하다는 보장이 없으니** 시드를 나눠 2차로 진입해 평단↓·진입 널널·기대수익↑. 마틴게일(무지성 손실회복 사이즈업)과 **"계획된 분할 + 셋업 유효성 조건부"는 완전히 다르다.** 핵심은 2차를 *막는* 게 아니라 **2차 시점에 셋업이 살아있나 죽었나 판별**하는 것.

1. **⭐ 2차 진입 판별 게이트 (핵심 — 무조건 2차도, 2차 금지도 아님):** 2차 진입가 도달 *시점*에 셋업 유효성을 **실시간 재판정**한다:
   - **셋업 유효**(지지/구조 유지 · 추세 살아있음 · 정상 눌림 범위) → **2차 진입** (평단↓ · 기대수익↑). 계획대로.
   - **진입 판단 틀림 확정**(지지 붕괴 · 추세 반전 · 논지 깨짐 · 청산버퍼 위반) → **2차 취소 + 포지션 청산**. 물타기 안 함.
   - "무조건 2차 진입 계획 세웠다고 2차 하는 게 아니라, 판단 틀린 게 확정나면 청산"(대표님). 정적 방향차단이 아니라 **동적 재판정**.
   - **부분 구현 존재**: `CRYPTO_LEG2_REARM_REVALIDATION_ENABLED`(F9-b, resting leg2 체결 전 blended 청산버퍼 재검증→위반 취소) = 이 게이트의 씨앗. **셋업 유효성 전반(추세·지지·논지)으로 확장**이 본 설계.
2. **wide-gap 리스크 필터** — 1차↔2차 간격이 과대해 `|blended_entry − structural_sl|`가 리스크 예산 초과 예상 시 2차 축소 또는 경고(env `CRYPTO_ENTRY_WIDE_GAP_ATR_MULT` prior 2.0). "간격 커서 삐끗하면 손실 너무 큰 경우 걸러라"(대표님). **무조건 배제 아니라 예산 내 관리.**
3. **총 리스크 불변식** — 전 tranche 합산 = **단일 트레이드 예산**(tranche당 아님). 마틴게일 하드 금지 = "손실 회복 목적 사이즈업"만 차단(계획된 분할은 허용). `max_adds` 캡.

## 6. continuation 정정 (진짜 결함 = 2차 재판정 로직 부재)

⚠️ 초안은 "continuation enter2=더 깊은 EMA = counter 물타기 = 독"이라 규정했으나 **틀림**(§5). 진짜 결함:
- **enter2(더 깊은 지지로 평단 낮추기)는 정상이고 추세추종의 정수** — "1차로 들어가서 눌릴 때 손절나는 걸 막으려 애초에 2차까지 계획하고 들어가는 게 진짜 추세추종"(대표님). enter2 유지·강화.
- **결함 = 2차 진입 시점 셋업 재판정이 없음.** 지금은 큐가 enter2 도달하면 무조건 leg2 fire(청산버퍼만 F9-b 재검). **추세 살아있음·지지 유지 재판정 → 유효면 2차(평단↓)·무효면 청산**(§5-1)을 continuation leg2에 배선해야.
- confirm_mode retest_reclaim 하드강제(`zone_scenario.py:1092`) → **전략 선택**(§4). mode=limit 라벨-거동 정합(즉시 지정가 진입 옵션).
- §3-K: continuation은 "전략별 진입기하 + 2차 재판정" 클래스의 검증 사례 1개.

## 7. trade_style 진입↔관리 결합 분리 (latent coupling S2)

`trade_style` 하나가 **진입 TF 풀 + SL geometry + max_hold + 관리 배수**를 동시 소유(`STYLE_SPECS` + `STYLE_SL_GEOMETRY`). 진입 기하만 세분하려 해도 관리·time-stop 연쇄 → 착수 시 **진입 owner와 관리 owner 사전 분리**(§3-J). v1은 tf_layers를 style 유지로 defer해 이 결합을 안 건드림(3대 미스매치=ATR·관리horizon·max_hold 회피).

## 8. 슬라이스 계획 (검증 교체 전 완료)

- **S1** EntryCond 필드 신설(entry_archetype·confirm_mode·add_direction·max_adds) + validate_registry 정합. 기존 33전략 전부 None(현행 동작 byte-identical).
- **S2** `resolve_strategy_opinion` 키 추가 + 디스패처/`_assemble_scenario`/confirm 배선(opinion 우선, None=현행).
- **S3** ⭐**2차 진입 판별 게이트**(2차 도달 시점 셋업 유효성 재판정 → 유효면 진입·무효면 청산) — F9-b(청산버퍼 재검증)를 추세·지지·논지 전반으로 확장. + wide-gap 리스크 필터 + 총리스크 단일예산.
- **S4** continuation leg2에 2차 재판정 배선(enter2 평단↓ 유지) + confirm_mode 선택화.
- **S5** 셋업별 진입기하 프로파일을 전략 로스터에 실제 배정(매트릭스 §3 기반) — 소수 전략부터.
- **S6** 오프라인 검증(pytest·불변식·2-lens REFUTE) + 페이퍼 ON.

## 9. 미검증 lock (shrinkage 대상)
(a) wide-gap k×ATR 앵커 2.0 = [실무 휴리스틱], 셋업별 조정 — env·실측. (b) 셋업별 진입기하 배정의 실 net-R = 페이퍼. (c) "분할이 단일 대비 expectancy 개선"의 직접 통계 = 문헌 미확보(셋업 의존) → 분할은 셋업 정합 시에만, 페이퍼로 검증. (d) 대시보드 표시-진입 정합(차트가 진입 TF·아키타입·확증 반영)은 별 슬라이스(report_ui).
