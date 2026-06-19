# 자가발전 모델 아키텍처 (Self-Evolution v1 설계)

> 작성 2026-05-30. 목표: **엉터리 수치로 엔진을 만들어도 며칠~몇 주 뒤 정확·정교해지는** 자동매매
> 자가발전 시스템. 분석적·코드 검증 기반 설계. 구현 SSOT 는 [SELF_EVOLUTION_DATAFLOW.md] 와 연동.
> 서브에이전트 2인(설계 자문 + 적대 검수) 결과 반영. testnet 전용·실거래 차단 정책 준수.

---

## 0. 설계 철학 — 왜 "딥러닝"이 아니라 "3-loop 적응"인가

주인님 표현 "딥러닝 자가발전"을 **분석적으로** 재해석한다. 트레이딩 데이터는 (a) 저표본
(엔진당 하루 수 건), (b) **비정상성**(regime 변화), (c) **수수료 지배**(net 이 gross 를 뒤집음),
(d) fat-tail. 이 환경에서 진짜 신경망 DL 은 **과적합 + lookahead** 로 거의 확실히 실패한다.
대신 검증된 길은 **3개의 적응 루프**(선택·파라미터·소견)를 속도/위험/자동화 수준별로 분리하고,
각 루프에 견고성 스택(표본 게이트·shrinkage·bounded step·walk-forward·human gate)을 거는 것.

> **핵심 통찰(서브에이전트 검증):** weapon_weight 학습(엔진 *선택*)만으로는 "수치 정교화"가
> **원리상 불가능**하다. 선택은 "나쁜 엔진 회피"일 뿐, 엔진 내부 SL/EMA/RSI 수치를 못 바꾼다.
> "엉터리→정교"의 본체는 **파라미터-레벨 튜닝(Loop B)**이고, 그걸 **LLM 소견(Loop C)**이
> 설명·권고하며, **선택(Loop A)**이 그 동안 출혈을 막는다. 셋이 함께여야 비로소 자가발전이다.

---

## 1. 3-Loop 개요

| Loop | 무엇을 바꾸나 | 속도 | 자동화 | 위험 | 수렴 동력 | 상태 |
|---|---|---|---|---|---|---|
| **A. 선택** (weapon_weight) | 어느 엔진을 더/덜 고를지 (자본 배분) | 일일 | 완전 자동 (bounded) | 낮음 (선택만) | 상대 expectancy | ✅ IMP-228~235 |
| **B. 파라미터** (engine_params) | 엔진 내부 수치 (SL mult, EMA%, RSI 임계…) | 주간/트리거 | 반자동 (backtest 검증 후) | 중간 | backtest grid + walk-forward | ⏳ 미구현 (본체) |
| **C. 소견** (LLM advisory) | 정성 평가·권고 → 주간 문서 → 사람 승인 | 일일 수집 / 주간 문서 | 자문(human gate) | 0 (제안만) | LLM 추론 + 누적 통계 | 🟡 조각 존재 |

세 루프의 합류: **C(소견)** 가 "왜 나쁜지 + 무엇을 바꿔야 하는지"를 문서화 → 사람(주인님)이
주간 검토로 승인 → 승인된 것이 **B(파라미터 변경)** 또는 **A(엔진 은퇴/부활)** 또는 신규 엔진
아이디어로 흐른다. **자동(A·B 안전범위)** 과 **사람 게이트(고위험 변경)** 의 분업.

```
                          ┌─────────────────────────────────────────────┐
   체결 → trade_log ──────┤ 정화(reconstructor) → engine×regime net R 셀  │
                          └───────────────┬──────────────┬──────────────┘
                                          │              │
                    ┌─────────────────────▼──┐   ┌───────▼───────────────────┐
                    │ Loop A: 선택 weight     │   │ Loop B: 파라미터 grid       │
                    │ (일일, 자동, bounded)   │   │ (backtest + walk-forward)  │
                    │ → weapon_weights.json  │   │ → engine_params.json       │
                    └─────────┬──────────────┘   └───────┬───────────────────┘
                              │                          │ (holdout PF≥1.2 게이트)
                    ┌─────────▼──────────────────────────▼───────────┐
                    │ 봇 적용: 후보 선택 boost + 엔진 파라미터 오버레이  │
                    └─────────────────────────────────────────────────┘
                              ▲
                    ┌─────────┴───────────────────────────────────────┐
                    │ Loop C: LLM 소견 (일일 복기 → 주간 문서 → 사람 승인)│
                    │ trade_reviews + daily_review + 통계 → 권고 문서    │
                    └──────────────────────────────────────────────────┘
```

---

## 2. Loop A — 선택 (weapon_weight) : 안전 가드 추가

이미 구축(IMP-228~235). 단 서브에이전트 적대 검수가 **현 국면에서 해롭게 작동**함을 실증:
현 실데이터 전 엔진 net_r 음수 → 학습기 첫 행동이 **전 엔진 무차별 하향 → floor 고착 →
진입↓ → 표본↓ → 회복 데이터 마름**. 즉 "전 엔진 서서히 끄기". 가드 필수:

| 가드 | 문제 | 설계 | 플래그 |
|---|---|---|---|
| **A1. 상대 중심화** (C1) | 시스템 적자 시 절대 net_r 로 전 엔진 동반 하향(범주 오류 — 적자는 사이징/킬스위치 영역) | 델타를 `engine_net_r − pool_median_net_r` 로 산출 → 상위 엔진 ↑/하위 ↓ (적자여도 상대 선택 유지). + "전 엔진 평균<0 & 표본부족이면 학습 skip" | `CRYPTO_EVOLVE_RELATIVE=1` |
| **A2. 시간창** (H3) | `load_clean_engine_cells` 가 trade_log 전량 무기한 소비 → 오염기간·옛 적자 영구 가중 | min_ts cutoff(오염기간 제외) + 최근 N일 롤링 윈도우 (또는 시간 감쇠) | `CRYPTO_EVOLVE_LOOKBACK_DAYS`, `CRYPTO_EVOLVE_MIN_TS` |
| **A3. ε-exploration** (H4 굶주림) | floor 0.3 은 weight 死만 막고 **표본 死**(안 뽑혀 학습정지)는 못 막음 | scan 선택 시 ε(예 0.1) 확률로 weight 무시 raw score 선택 → 죽은 엔진 강제 거래 기회. testnet 무위험 | `CRYPTO_EVOLVE_EXPLORE_EPSILON=0.1` |
| **A4. 표본 분산 강화** (H2) | N=30·k=20 은 fat-tail R 에 부족, 막 30 넘긴 셀 outlier 가 영구 박힘 | N_min 30→50 + 분산 기반 shrinkage(SE 클수록 더 수축) | `CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES=50` |

---

## 3. Loop B — 파라미터 정교화 : "엉터리→정교"의 본체

선택이 아니라 **엔진 내부 수치**를 고친다. 핵심 원칙: **live 가 아니라 backtest 에서 튜닝**
(live per-engine 튜닝은 저표본·lookahead 로 수렴 불가). 기존 자산 재사용:
`engine/infra/backtest/simulator.py`, `engine/infra/backtest/metrics.py`(PF/MDD/Sharpe), `scripts/nightly_backtest.py`,
`scripts/backtest_matrix.py`. 비어있는 고리: 파라미터 오버레이 hook(`CRYPTO_SL_MULT_OVERRIDE` 는
skeleton — 어떤 엔진도 미소비, 검증됨).

설계:
1. **B0 (선결) 파라미터 오버레이 hook**: `threshold_resolver.resolve()`/엔진 default 읽기 1군데에
   `CRYPTO_PARAM_OVERRIDE_<ENGINE>_<KEY>` 오버레이. 이게 있어야 grid 가 실동작.
2. **B1 grid**: 엔진별 1~2 핵심 파라미터(SL mult, pullback%) 좁은 grid(파라미터당 ≤5점) → backtest
   반복 → metrics 4지표.
3. **B2 walk-forward holdout (과적합/lookahead 차단, 필수)**: train 에서 best 선정 → **out-of-sample
   holdout 에서 PF≥1.2 & 거래≥50 & 양수 P&L 유지될 때만** 채택([feedback_perfection_standard] 기준).
4. **B3 채택**: best param → `data/engine_params.json`(weapon_weights.json 동형, atomic, 1회 변경 cap,
   파라미터 floor/ceil) → 봇이 다음날 오버레이 사용.
5. **B4 트리거**: nightly backtest 큐 위에 주간 1회 (또는 엔진 코드 변경 시).

> 이것이 "엉터리 SL×0.8 → holdout 에서 ×1.5 우월 확인 → 다음날 엔진이 ×1.5 사용"의 유일한 실현
> 경로. backtest 는 수천 거래라 며칠이 아니라 **1 cycle 로 정교화**된다.

---

## 4. Loop C — LLM 소견 (주인님 아이디어) : 정성 자문 → 주간 문서 → 사람 승인

> "LLM 이 수치를 직접 못 바꿔도 **소견**은 줄 수 있다 → 주 1회 문서화" (주인님). 이게 자동(A·B)과
> 사람 전략판단을 잇는 다리다. LLM 은 통계가 못 하는 **"왜"**(인과 가설)와 **"무엇을 바꿔라"**(구체
> 권고)를 낸다 — 단 직접 적용 X, **문서화 후 사람 승인**.

기존 조각 (대부분 존재 — 통합만 필요):
- `engine/learn/review/llm_trade_reviewer.py` → 종료 trade LLM 복기 → `data/trade_reviews.jsonl`.
- `engine/learn/review/daily_self_review.py` → 일일 이상치 진단(이미 SSOT 통계 소비, IMP-230).
- `engine/learn/review/improvement_proposer.py` → 진단 → 구조화 제안(근거/방향/기대효과/Phase).
- `engine/learn/ai_native/threshold_advisor.py` → LLM 임계 자문(ModelRole.SCENARIO).
- `scripts/weekly_evolution_summary.py` → **이미 주간 문서 생성**(`pipeline/weekly_summaries/YYYY-Www.md`).

설계 (신규는 "소견 종합기" 1개):
1. **C1 일일 소견 수집**: 매일 `daily_self_review` + `llm_trade_reviewer`(그날 종료분) + Loop A/B
   변경분(weapon_weights/engine_params diff) 을 모은다.
2. **C2 LLM 종합 소견**: 누적 통계(engine×regime net R, fee 분해, regime 분포) + 일일 복기 →
   LLM(qwen2.5:7b/gemini)이 **구조화 소견** 생성: 엔진별 `{진단, 인과가설, 권고(파라미터/은퇴/유지),
   신뢰도, 근거수치}`. §0-A 준수(프롬프트에 임의 임계 박지 X, LLM 이 데이터 기반 산출).
3. **C3 주간 문서화**: `weekly_evolution_summary` 확장 → `pipeline/weekly_summaries/YYYY-Www.md` 에
   (a) 정량 요약(Loop A/B 변경 이력·성과) (b) **LLM 소견 종합** (c) **사람 승인 대기 권고 목록**
   (체크박스). 주인님이 주 1회 검토 → 승인분이 Loop B param / Loop A retire / 신규 엔진으로 흐름.
4. **C4 human gate**: 고위험(파라미터 변경·엔진 은퇴·신규 진입)은 **반드시 문서 경유 사람 승인**.
   저위험(weapon_weight bounded step)만 자동.

---

## 5. "엉터리 → 정교화" 가 실제로 일어나는 경로 (조건 명세)

주인님 질문의 정답을 **조건으로** 명세한다. 엉터리 수치 엔진 E 가 정교해지려면:

1. **E 가 거래를 내야 한다** (표본). → Loop A3 ε-exploration 이 floor 고착에도 강제 표본 확보.
2. **E 의 성과가 정직하게 측정돼야** (fee 반영 net R, 초기기준, 이중집계 0). → reconstructor(IMP-229)
   + net R(IMP-234) 이미 보장.
3. **E 가 다른 엔진 대비 상대 평가돼야** (적자국면 무차별하향 방지). → Loop A1 상대 중심화.
4. **E 의 나쁜 수치가 backtest 로 더 나은 수치로 교체돼야** (정교화의 본체). → Loop B grid +
   walk-forward holdout. **이게 없으면 영원히 정교화 안 됨 — 단지 덜 선택될 뿐.**
5. **변경이 holdout 으로 검증돼야** (과적합 차단). → Loop B2.
6. **사람이 큰 변경을 승인** (폭주 방지). → Loop C 주간 문서 + human gate.
7. **옛 오염 데이터가 빠져야** (개선이 빨리 반영). → Loop A2 시간창.

수렴 시간(분석): 선택(A)은 bounded step 으로 2~3주. 파라미터(B)는 backtest 라 **1 cycle(수 분)**
이면 정교화되나 holdout 검증·사람 승인 주기로 **주 1회** 반영. 소견(C)은 주 1회. → 현실적으로
**1~3주 내 의미있는 정교화**, 핵심은 Loop B(backtest)가 며칠 아니라 즉시 최적값을 찾고 주간
반영된다는 점.

---

## 6. 안전 가드 (cross-cutting) — 적대 검수 반영

| ID | 위험 | 가드 | 적용 Loop |
|---|---|---|---|
| C1 | 적자국면 무차별 하향 | 상대 중심화 + 적자 skip | A |
| C2 | 스케줄러 멱등 깨짐(재시작·시계점프·분누락) | 디스크 영속 KST 날짜 + 부등식 게이트 + fail-soft | A·B·C 스케줄 |
| C3 | 무성 자동 매매변경 | 변경 diff 로깅 + Telegram 알림 + 고위험 human gate | A·B 적용 |
| H2 | 소표본 분산 | N→50 + 분산 shrinkage | A·B |
| H3 | 옛 데이터 영구 가중 | 시간창/감쇠 + 오염 cutoff | A·B |
| H4 | 굶주림(표본 死) | ε-exploration | A |
| M1 | ADOPTED_/합성 engine_name 누수 | 학습 전 정규화/제외 + 적용키 일치 테스트 | A |
| M2 | regime 전환 오귀속 | 전환 ±윈도우 `_TRANSITION_` 격리 (regime 조건부 학습 활성 시) | A |
| — | 과적합/lookahead | walk-forward holdout + 좁은 grid + 거래≥50 게이트 | B |

---

## 7. 구현 로드맵 (단일 IMP=단일 플래그, 한 번에 하나씩)

| 순서 | 작업 | Loop | 우선순위 | 비고 |
|---|---|---|---|---|
| 1 | **A1 상대 중심화 + A2 시간창** (학습기 교정) | A | P0 | 스케줄러 가동 전 필수(무차별하향 차단) |
| 2 | **A3 ε-exploration** | A | P0 | 별도 IMP. 굶주림 차단 |
| 3 | **Step 4 견고 스케줄러** (C2 멱등 + C3 알림) | A | P1 | 가드 후 안전 가동 |
| 4 | **Loop C 소견 종합기 + 주간 문서 통합** | C | P1 | 주인님 아이디어. 기존 조각 통합 |
| 5 | **B0 파라미터 오버레이 hook** | B | P1 | grid 선결 |
| 6 | **B1~B3 backtest grid + walk-forward + engine_params.json** | B | P2 | "정교화" 본체 |
| 7 | A4 분산 강화 · M1 키정규화 · B4 트리거 · M2 전환격리 | A·B | P2 | 증분 |

> 각 단계는 독립 플래그·테스트·REGISTRY 기록. default 활성화는 testnet 관측 후([Activation Board]).

---

## 8. 적대 검수 반영 — 정정 (2026-05-30, 코드 재검증 완료)

본 문서 초안은 **잔여 구현량을 체계적으로 과소평가**했다. 서브에이전트 적대 검수 + 직접 코드 재검증으로 다음을 정정한다. (위 §1~7 의 낙관 주장보다 본 §8 을 우선한다.)

### 정정된 사실 (grep/실행 검증)
- **CF-3 (P0, 최선결) backtest≠live parity gap**: `simulator.py:816` 은 raw `analysis_score` 로 후보 정렬 — **weapon_weight 미적용**(live `bot.py:1666` 은 적용). 또 backtest snapshot 은 `regime=config.regime`(정적, 기본 neutral) — live 는 macro_bias 동적 주입. **→ parity 를 먼저 닫지 않으면 Loop A·B 의 어떤 backtest 수치도 live 를 예측 못 한다. 최우선.**
- **CF-1 (B0 정정) 파라미터 hook 이미 존재**: 엔진은 per-engine 이 아니라 `threshold_resolver.resolve(symbol, style, regime)` 로 tier×style×regime YAML 셀에서 읽고, resolver 는 **`CRYPTO_TH__<KEY>` env 오버라이드를 이미 지원**(`_override_from_env`, line 151·207). → 신규 per-engine hook 불필요. grid runner 가 `CRYPTO_TH__ATR_SL_MULT` 등을 주입하면 됨. **단 granularity = tier/style/regime (엔진별 아님 — 여러 엔진이 셀 공유)** → "엔진 E 의 SL만 고친다"는 서사는 부정확.
- **CF-2 (P0) walk-forward holdout 전무**: production 코드에 walk-forward/holdout 0건. `nightly_backtest.py:274` 는 단일기간 in-sample `max` → 곧장 과적합 채택. holdout 은 **greenfield**.
- **CF-5 (Loop C 정정) `weekly_evolution_summary` 재사용 불가**: 이 스크립트는 "회귀/정확도/Autonomy L1~L3" = **Claude 에이전트 자가정정 KPI** 파싱(트레이딩 무관). → Loop C 는 "종합기 1개 통합"이 아니라 **트레이딩용 주간 문서 생성기 신규 작성** 필요.
- **CF-4 (cold-start) 현 데이터 eligible 0**: 실데이터 71 포지션 최대 엔진 n=28 < 30. N→50 상향(A4)은 cold-start 를 악화. testnet 거래량으론 셀 채우는 데 수 주~수개월. → "1~3주 수렴"은 표본 전제부터 비현실. cold-start 용 N_warm(예 10) 임시 가중 또는 backtest 우선 필요.

### 과장 정정
- ~~"Loop B 1 cycle 정교화"~~ → B0~B3·holdout·parity 전부 미구현이라 현재 **0 cycle**. 인프라 완성 후에야 유효.
- ~~"1~3주 내 정교화"~~ → 정직한 추정: **인프라(parity·B0~B3·holdout·스케줄러) 완성 + 표본 누적 후 시작.** Loop A 는 표본게이트로 수 주 no-op, B 는 미구현, C 는 사람 주1회.
- ~~"기존 조각 통합만"~~ → Loop C 는 신규 모듈 다수.

### 빠진 필수요소 (반영)
1. **엔진 코드 버전 태깅** — 엔진 로직 변경 시 과거 net_r 은 다른 엔진 데이터. `weapon_weights.json`/`engine_params.json` 에 엔진 코드 해시 태깅 → 변경 시 학습 리셋. (A2 시간창은 "오래됨"만, "엔진 바뀜"은 못 막음.)
2. **regime 비정상성** — `by_regime=False` 풀링은 bull/bear 혼합. holdout 도 regime 분리 평가 필요.
3. **A↔B 효과 분리** — A·B 동시 같은 엔진 변경 시 net_r 변화 귀속 불가. 변경일 로깅 + 한쪽 freeze 절차.
4. **저표본 통계** — n=9~28 에서 PF/net_r 분산 극대, 단일 outlier(Scalp1m 청산 1건 −1.8R)가 지배. CI/bootstrap/t-stat 또는 거래수 가중 병행.
5. **합성 engine_name 누수** — 실데이터에 `ADOPTED`/`ADOPTED_SCALP_BURST` 존재. `derive_weapon_deltas_from_cells` 에 필터 없음(`if not engine` 뿐). 적용단 engine_name 과 매칭 안 돼 학습해도 no-op + 유령 키.
6. **분산 shrinkage SE 미사용** — 현 shrinkage `(n·r)/(n+k)` 는 n 만 반영, SE 무시(설계 텍스트 A4 와 코드 불일치).
7. **LLM 소견 §0-A 게이트** — LLM 인과("X 때문") 가 상관에 불과할 위험. 종합기에 "LLM 권고는 backtest(B) 통과 전 채택 금지" 명시 게이트 필요.

### 정정 로드맵 (B 를 앞당김 — backtest 는 표본 무관)
| 순서 | 작업 | 비고 |
|---|---|---|
| **P0-0** | **backtest-live parity** (CF-3): simulator 에 weapon_weight 적용 + snapshot regime 주입 옵션 | 모든 검증의 선결 |
| **P0-1** | ✅ **완료(IMP-236)** Loop A 학습기 가드: A1 상대중심화 + A2 시간창 + M1 합성키 제외 | self_evolution.py 자족·저위험. 실데이터 검증 least-bad↑/worst↓. 2330 PASS |
| **P0-2** | **B0+B1**: 기존 `CRYPTO_TH__<KEY>` hook 재사용 grid runner + best선정 | 표본 무관, 즉시 가치 |
| **P1** | **B2 walk-forward holdout(regime 분할) + engine_params.json** | 과적합 차단 게이트 |
| **P1** | **A3 ε-exploration + cold-start N_warm** | 표본 굶주림 + eligible 0 완화 |
| **P2** | **견고 스케줄러(C2 멱등·C3 알림) + Loop C 소견 종합기(신규) + 엔진 버전 태깅** | 검증 가능해진 뒤 자동화 |

> 견고한 부분(검수 확인): §0 진단(선택≠정교화), net R 신호, A1 상대중심화 필요성, weapon_weights_store 품질(atomic·tier중립·no-op 안전), C4 human gate. 이들은 유지.
