# 그레이드-차등 진입 + 테제-바운드 포지션 생애주기 설계 (2026-06-28)

> 대표님 비전(2026-06-28): "점수를 등급화해 등급별 진입 비중/배율 차등. 진입 타이밍이 별로여도
> 포지션 관리(물타기·헷징·능동관리)로 수익전환 — 내가 24h 수동으로 입증한 방식. 봇은 안 피곤하니 24/7."
> 봇 정체성: **고수익 · 미친 정확도 · 저손실 · 포지션 관리의 神.**
> SSOT 보조: ENTRY_GATE_ARCHITECTURE_REDESIGN(0-fill 진단) · POSITION_MANAGE_REDESIGN(⑤).

---

## 0. 왜 이 설계인가 — 0-fill 실증 진단과 직결

봇 ON 후 funnel 계측(2872 평가) 실데이터:
- 전 유니버스 `analysis_score`: min 6 / **max 34** / mean 19 (0~35 스케일).
- `entry_score_min`(cutoff): **64** 균일 (0~100 스케일 가정 — A+80/A70/B~64).
- **최대 점수(34) < cutoff(64) → 수학적으로 100% 차단 = 0 fill.** risk_gate 도달 0건(곱붕괴/AND 아님).

→ 이진 게이트(score≥64)가 *좌표상 좋은 셋업(enqueue 18 pass)까지 전멸*시킨다. 대표님 비전 = 이 이진
게이트를 **연속 등급-차등 진입**으로 바꾸는 것이고, 이는 0-fill 의 정확한 구조적 해법이다.

---

## 1. ⭐ 핵심 재구성 — "물타기"를 파산모드 아닌 *규율 scale-in* 으로 (지능 증명 지점)

SOTA 만장일치(문헌 §출처): **순진한 물타기(지는 포지션에 평단)=마틴게일=파산.** 유효 손절폭을
무한 확대, 무한유동성 가정 → 계좌 파괴. "보장수익 물타기"=명백한 scam.

**그런데 대표님은 수동으로 성공했다.** 모순이 아니다 — 대표님의 물타기는 *규율있는 물타기*였다:
- 테제(지지선/구조)가 **살아있을 때만** 추가 (일시 역행 ≠ 테제 무효).
- 구조가 **깨지면(무효화) 즉시 컷** — 더 안 물탐.
- 24h 차트를 보며 그 판단을 *사람이* 했다(피곤).

**봇의 일 = 그 판단을 코드 불변식으로 박제**(사람 판단 → 결정적 규율). 이미 SSOT 존재:
`invalidated_by_scenario`(MSS flip·구조 종가이탈) = "테제 살아있나" 판정기. 이게 물타기 허용 ↔ 컷의
스위치다. SOTA "exits>entries" 실증(랜덤진입+규율출구=수익)도 이 방향을 지지 — 단 메커니즘은
**비대칭RR + 트레일 + 규율 사이징**이지 손실평단이 아니다.

> **불변식 (이 설계의 헌법):** *추가(scale-in)는 테제가 살아있고(구조 미돌파) 총위험이 초기 테제 리스크
> 예산을 넘지 않을 때만. 테제 무효화 시 추가 영구 중단 + 컷.* = anti-martingale 의 코드화.

---

## 2. 목표 아키텍처 — Graded Conviction Entry → Thesis-Bounded Lifecycle

```
신호 → [score→grade 연속 차등]                          ← 이진 게이트 폐기(0-fill 해소)
        ├─ 고등급(A+/A): full half-Kelly 사이즈, 즉시 진입
        ├─ 중등급(B):    축소 사이즈
        └─ 저등급(C/D):  scout 사이즈(소액) — 차단 아님(단 -EV 하드플로어는 유지)
                              │
                              ▼
       [포지션 생애주기 = 알파엔진 "포지션 관리의 神"]
        ├─ 순행(테제 확증)      → 불타기(anti-martingale pyramid, 이긴 포지션에 추가) + 트레일
        ├─ 일시역행(테제 살아있음) → 구조 scale-in(enter2 평단, Σrisk 고정) — *규율 물타기*
        ├─ 테제 무효화          → 즉시 컷(S4 live) — *물타기 중단·손절* (마틴게일 차단점)
        └─ 이벤트 변동성         → 좁은 헷지(HEDGE_SMALL, 코어 테제 유지)
                              │
                              ▼
       [파산방지 바운드 — 항상 ON]
        총위험 ≤ 초기 테제 예산 · projected-total heat ≤ cap · max adds · 상관/dup 가드 · RoR<1%
```

**정체성 매핑:**
- 고수익 = 많은 등급-차등 진입(volume) + 이긴 포지션 피라미딩.
- 저손실 = 테제 무효화 즉시 컷 + Σrisk 캡(추가가 위험 안 키움).
- 미친 정확도 = 관리가 평범한 진입을 수익전환(scout→키우기 or 컷).
- 포지션 관리의 神 = 생애주기 자체가 알파(24/7 무피로).

---

## 3. 기존 자산 재사용 vs 신규 (자료조사 2-에이전트 매핑)

| 비전 요소 | 기존 상태 | 작업 |
|---|---|---|
| grade→size 배율 | ✅ `grade_sizing.py`(A+1.2/A1.0/B0.75/C0.0, default ON) | **확장**: C=0(차단)→scout size, 연속/세분화 |
| score→grade cutoff | ✅ `classify_grade`/`grade.py`(cutoff 64) | **완화**: 이진 cutoff → 등급 분류(진입은 -EV 하드플로어만 차단) |
| Half Kelly + 5% cap | ✅ `kelly_sizing.py` | 재사용(등급 edge 입력) |
| 구조 2-leg scale-in | ✅ `ladder_plan`+`leg_risk_budget`(Σrisk 고정, 실발주 dormant) | **활성화**: 계획 scale-in 실발주 |
| anti-martingale 피라미딩 | ✅ `pyramiding_engine.py`(R-trigger·SL상향·2x캡, `CRYPTO_ADDON_ENABLED=0`) | **활성화** + 규율 물타기로 일반화 |
| 테제 무효화 컷 | ✅ S4 live(`position_monitor`+`invalidated_by_scenario`) | 재사용(물타기 컷 스위치) |
| 헷지 | ✅ `HEDGE_SMALL`(BTC tier, LLM) | 좁게 재사용 |
| 파산 바운드 | ✅ heat/correlation/dup/daily_loss/RoR | **보강**: projected-total(add 완료) 기준 + 총위험≤초기 캡 |
| blended-avg RR 게이트 | 🔶 설계만(`9c22af3`) | **구현**(평단 RR) |
| 연속 score→size | ❌ 3-tier 이산만 | **신규**(단조 매핑, AUC 검증=Stage-2) |
| shrinkage Kelly(소표본) | ❌ hard cutoff만 | 신규(Stage-2) |

**결론: 비전의 ~80%가 이미 dormant 로 존재한다.** 신규 개발이 아니라 *배선·활성·규율 일반화*가 핵심
(중복 재구현 함정 회피). "갈아엎기"는 이진→연속 게이트 한 곳 + 물타기 규율 레이어.

---

## 4. 단계 계획 (의존성 순서 — 0-fill 먼저, 위험순 보수)

- **P1 — 등급-차등 진입 (0-fill 즉효 해소).** classify_grade 이진 cutoff 폐기 → score→grade 연속 차등 +
  grade_sizing C=scout size. 진입 하드차단은 -EV 4종만 유지(RR<1·coord·min_sl·risk/kill). 결과: 좌표-좋은
  셋업이 *작게라도* 진입 → fill 발생 + 등급별 비중. **funnel 데이터로 cutoff/매핑 정합**(맹목 임계 금지).
  order-path/risk → `/codex-safety`+`/codex-quant`(또는 deep-review) 검수.
- **P2 — 테제-바운드 scale-in 활성화.** ladder_plan 실발주 ON(Σrisk 고정 구조 평단) + pyramiding 활성
  (불타기). 불변식: 추가 = 테제 살아있음 ∧ 총위험≤초기예산. blended-avg RR 게이트 구현.
- **P3 — 규율 물타기 일반화.** "일시역행+테제생존" 손실영역 계획 scale-in(enter2) — `invalidated_by_scenario`
  게이트 하류. max adds·평단이동한도·projected heat 캡. 마틴게일 차단 테스트 필수.
- **P4 — 헷지 정밀화 + LLM 능동관리.** 이벤트 변동성 좁은 헷지, ADD_PARTIAL 안전캡(LLM 임의 물타기 차단).
- **P5 — 데이터 정합(Stage-2).** funnel + cohort 로 grade→size 곡선·cutoff·shrinkage Kelly·projected heat
  를 실데이터 보정. (미완성 데이터로 사전 결정 금지 — design-first-data-last.)

> 안전 게이트: 각 P 는 order-path/risk/사이징 변경 → 슬라이스마다 독립검수(2-lens REFUTE + 가용시 Codex).
> S0(실거래/kill/lookahead)만 즉시차단, 마틴게일-안전캡 누락은 S1(즉시보완).

## 5. 파산방지 불변식 (절대 — 마틴게일 차단)
1. 추가 후 **총위험 ≤ 초기 테제 리스크 예산**(추가가 위험 안 키움 — leg_risk_budget Σ고정 일반화).
2. heat/RoR = **projected-total(전 add 완료 기준)** 산정(숨은 레버리지 차단).
3. **테제 무효화 → 추가 영구중단 + 컷**(S4). 가격만으론 추매 금지(신호 재발화+R 기준).
4. max adds: trend 2~3 / scalp ≤1 / counter·reversal=0. 총 qty ≤ 2× 초기.
5. 상관·dup·동시포지션·일손실·청산버퍼·kill_switch 전부 유지.

## 6. 미해결/대표님 결정 포인트
- P1 cutoff 완화 폭: scout 최소사이즈·하드플로어 경계(어디까지 "나쁜 자리도 작게 진입" 허용?).
- 물타기 공격성: max adds·평단이동 한도(대표님 수동 경험의 수치 prior 반영 가능).
- 봇 가동 데이터 수집 기간(P5 정합 전 funnel 축적).
