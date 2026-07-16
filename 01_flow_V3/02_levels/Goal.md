---
type: design
status: active
updated: 2026-07-16
component: 02_levels
tags: [crypto, flow_v3, goal, levels, vpvr, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/levels/
reference_live: trade/levels/** · VPVR 소스
---

# 02_levels — Goal (최종 구현 형태)

> **상위 계약:** [PLAN.md §설계 철학](../PLAN.md). 02는 **SL/TP·진입 앵커의 좌표 정밀도 SSOT** — 04의 SL/TP 산출(payoff 설계)이 여기 레벨에 붙는다. 좌표가 정밀할수록 "좋은 자리 크게"가 산다.

---

## 0. 한 줄

**큰 지지·큰 저항 좌표의 단일 진실 공급원(SSOT).**
기본 축 = **VPVR 매물대**. 전 전략·시나리오가 같은 뼈대를 본다.
SL(무효 구조)·TP(다음 구조 레벨)·1·2차 앵커가 모두 이 book에서 실현된다.

---

## 1. 왜 이 층이 있는가

| 문제 | 해법 |
|---|---|
| 엔진마다 제각각 S/R | 공통 LevelBook |
| 잔가지 수십 개 → 노이즈 | **major only** 정책 |
| 시나리오 1·2차·SL 앵커 부재 | 구조 좌표 제공 |

시나리오(04)의 LegSpec.anchor·stop 구조는 **여기서 실현 가능한 레벨**에 붙는다.

---

## 2. 최종 구현 형태

### 2.1 Level 모델

```text
Level:
  id, symbol, side_role: support|resistance|node,
  kind: vpvr_hvn | vpvr_poc | vpvr_lvn | swing | session | …
  lo, hi,           # 존 (점 아닌 밴드)
  mid,              # 대표가
  strength,         # 밀도·터치 횟수 등
  tf_context,       # 어느 프로파일/TF에서 왔는지
  as_of, source
```

```text
LevelBook(symbol):
  majors_support: Level[]   # 소수
  majors_resistance: Level[]
  nodes: Level[]            # POC/HVN/LVN
  meta: profile_shape, quality
```

### 2.2 산정 철학

1. **VPVR 1순위** — HVN 지지/저항, POC 자석, LVN 통과 구간.  
2. 스윙·세션·라운드 = **보조 confluence** (major 승격 조건).  
3. 잡레벨 남발 금지 — “차트에 그릴 major N개” 감각 (N은 계획에서 확정).  
4. TF: 스타일(scalp/day/swing)이 소비할 **프로파일 계층** 제공. 전략이 사설로 재계산해 SSOT를 깨지 않음.

### 2.3 API (목표)

| 함수 감각 | 용도 |
|---|---|
| `build_level_book(snapshot) -> LevelBook` | 스캔 시 |
| `nearest_support/resistance(book, price, …)` | 시나리오 앵커 |
| `levels_between(price_a, price_b)` | 1·2차 래더 |
| `invalidate_candidates(book, side)` | SL 구조 후보 |

### 2.4 라벨

별도 `labels` 폴더 신설 **안 함** (미확정 시).  
구조 태그는 Level.kind / meta에 흡수. 전략 셋업 이름은 03.

---

## 3. 입·출력 · 경계

| in | out | 금지 |
|---|---|---|
| 01 SymbolSnapshot (볼륨 캔들 등) | LevelBook | long/short 결정 |
| | | 시나리오 생성 |
| | | 주문 |

**비범위:** 관측 수집(01), 진입 타이밍(03), 도면(04), “이 레벨에서 사라” 결정.

---

## 4. 불변

1. 소비처가 로컬에서 major S/R을 **재발명해 SSOT를 깨면 안 됨** (전략 own micro-level은 힌트, major 대체 아님).  
2. lookahead 금지 (미래 프로파일).  
3. 빈 book = 하위 fail-soft (가짜 레벨 금지).

---

## 5. 완성 조건

- [ ] Level/LevelBook 스키마  
- [ ] VPVR 기반 major 추출 + 회귀 테스트  
- [ ] 04 시나리오 템플릿이 book API로 앵커 실현  
- [ ] 코어 6 book 스모크  
- [ ] 대시보드가 동일 book 표시 가능  

---

## 6. 참고

`trade/levels/*`, VPVR 소스, zone_scenario의 S/R 소비 — **좌표 품질 참고**. 최종 SSOT는 본 층 API.

---

## 7. flow_V2 하베스트 반영 (2026-07-16)

> Level을 "어디"에서 "어디 + 얼마나 버틸까"로 확장 — 단, 판정은 03(02는 증거만).

### 7.1 per-Level 돌파/유지 증거 (스칼라 strength 넘어)
- `Level.evidence`에 판별자를 타입으로 부착: `touch_count`/`age_bars`/`volume_share` · 접근 성격 · 동거 청산클러스터 · HVN/LVN kind. → 03이 book만으로 돌파/유지 판단. **증거 필드일 뿐 verdict 아님**이며, 검증 전 연구 수치는 생산 코드 기본값으로 쓰지 않는다.
- **터치횟수 = 역U자 피로도**(peak ~3, **선형 아님** — 6번째 터치는 3번째보다 약함). `_norm_retest` 재사용.

### 7.2 VPVR 형상이 돌파/유지 지도
- **LVN = 관통 통로**(가격 가속) → `node` role 강제(support/resistance 라벨 금지, 오라벨=신호 반전). HVN/POC=자석(유지).
- **profile_shape** = D자(POC 중심, 균형=range/유지) vs bimodal·p/b(불균형=trend/돌파). `LevelBook.meta.profile_shape` 근거화. bimodal은 단일-POC 지지 로직서 **제외**(가짜 자석 방지).
- **approach-conditioned view** — 같은 레벨도 접근 성격에 따라 해석이 달라질 수 있다. 02는 base strength를 변경하지 않고 원시 접근 증거만 보존하며, 03이 전략별로 해석한다.

### 7.3 청산 클러스터 동거 = 돌파 가속제
- 레벨 바로 너머 청산클러스터 밀도를 `Level.meta`에 → 클러스터 너머=stop-run/cascade 연료(돌파 격렬). 라운드넘버 동거=최방어. ⚠️ forceOrder WS 1000ms throttle 언더카운트 → **score-only, 단독 앵커 금지**.

### 7.4 가져오지 말 것
- zone_score 44필드/grade_zones 재도입(offline-validator 전용) · DeepSupp/ML 클러스터링(반증) · trendline(빗각)을 수평 SR/Level로 편입(latent coupling §3-J, 동적 오버레이 feature로만) · tp_policy(grade×style TP·Donchian 트레일=백테 전용, observe/levels 소관 아님).
