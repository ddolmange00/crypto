# 메타인지 organ — conviction 캘리브레이션 진단 (2026-06-07)

> 뇌 비전 메타인지 갭("확신 캘리브레이션=0")을 채우는 **첫 측정 도구**.
> conflict-free 신규파일(런타임 매매로직 무변경). Codex(gpt-5.5 xhigh) 2라운드 적대검증 통과.

## 무엇
`engine/review/confidence_calibration.py` + `scripts/analyze_confidence_calibration.py`
+ `tests/test_confidence_calibration.py`(23). 진입 확신 점수(`conviction`)가 실제 성과
(net-R)를 **변별/예측하는지** 기존 로그만으로 측정한다(OFFLINE observe — analyze_early_exit 류).

- **조인(IMP-280 3a 경험체인 키 활용)**: EXACT `decision_id`(CleanPosition.opener_id →
  trade_log opener.decision_id → entry_decision.conviction)가 주, 레거시 no-id opener 만
  인과창(decision.ts ≤ open_ts+skew) 퍼지 fallback. 실데이터 exact=113 / fuzzy=4.
- **outcome SSOT**: `build_learning_positions`(net-R + fill-artifact/stale 격리) — 학습이 쓰는 코호트.
- **지표(가정-최소)**: AUC(변별), Spearman(conviction,net_R), reliability bins. conviction 은
  확률 아님(max 2.44) → Brier 매핑 임의생성 금지(0-A). breakeven(net_r==0) win/loss 제외.

## 측정 결과 (2026-06-07, n=117 matched / 189 closed, testnet)
| cohort | n(decided) | AUC | Spearman(conv,net_R) | monotonic |
|---|---|---|---|---|
| all venue | 117 | **0.486** | +0.057 | False |
| binance_virtual | 90 | **0.512** | +0.084 | False |

**해석(정직·한정):** 현재 데이터에서 **conviction 은 승패를 거의 변별하지 못한다**(AUC≈0.5,
Spearman≈0). reliability bin 의 win-rate 가 확신 따라 단조 증가하지 않음. = "고확신=더 나음"
이라는 가정이 **데이터로 뒷받침되지 않음.** ⚠️ anti-predictive(역상관)는 **아님** — 최초 퍼지조인
단독 결과(AUC0.48·top-bin worst)는 ~12% 오배정 **조인 아티팩트**였음(Codex S1/S2 교차로 정정).

## 후속 실험 — 원인 분리: 집계 vs 증거 (`scripts/experiment_conviction_estimators.py`)
conviction 변별=0 의 원인이 (A) **집계 공식**인지 (B) **증거 자체**인지 가르려고, 매칭된 113건의
동일 `bases` 로 9개 대안 추정량(n_agree·sum/max/mean strength·distinct_tf·verified-sum·score_sum
·distinct_tf_max)을 재계산해 AUC 비교.

**결과: 9개 전부 AUC 0.46~0.50 — 어느 집계도 동전던지기를 못 넘음.**
→ **(B) 증거 자체가 결과와 거의 무관.** 베이지안 등 집계 재설계로는 안 고쳐진다(GIGO).

원인 분리(추가 진단):
- **profile_verified = 41%** — 동의 bases 의 59% 가 DEFAULT-generic strength(검증 프로필 부재)
  = 절반 이상이 "가짜 증거". **상류 fixable**(엔진 프로필 커버리지 확대).
- net_r 분포: min −1.29 / med −0.09 / max +2.78, −1R 군집 8%뿐 → **순수 가짜SL 노이즈는 아님**
  (실변동 존재; outcome-noise 는 부분 교란일 뿐 지배 아님).
- **큰 변동 부분집합(|net_r|≥0.5, n=36): AUC 0.552** — 결정적 움직임엔 conviction 이 **희미한**
  신호. 전체 코호트에선 소액·노이즈에 묻힘.

**로드맵 함의(정정):** "가치평가 organ = 집계(베이지안) 재설계"는 **시기상조**. 진짜 레버리지는
상류 — ① **증거 품질**(profile_verified 59%→↑: 검증 프로필 확대로 generic-strength 제거)
② **깨끗한 outcome 측정**(메인넷-가격 paper, IMP-352)으로 희미한 large-move 신호 확증. 측정 없이
집계 튜닝은 노이즈 적합. (★ "측정 못 하면 개선 못 한다" — 메타인지 우선순위 재확인.)

## 함의 (가치평가 회로 — owner 검토 후보, 자율 변경 아님)
- conviction 이 노이즈에 가깝다면 **conviction→size 회로**(kelly/seq 가 확신을 사이즈로 환산)가
  변별력 없는 신호로 비중을 키울 수 있다. → conviction **재설계**(직교증거 베이지안 합의) 또는
  **사이즈 연결 약화**가 다음 후보. **단, testnet net-R 오염(가짜SL)·n=117 한계** → 메인넷-가격
  paper 코호트 누적 후 재측정 필요(결론 확정 전 보류).
- 데이터 spine: entry_decisions `grade` 가 전건 ''(미기록) — grade 계측 누락(후속 작은 fix 후보).

## 검증
- pytest tests/test_confidence_calibration.py = 23 PASS. 신규파일 only(기존 모듈 무수정 → 회귀 0).
- Codex round1: S1(lookahead 미래결정 매칭)·S2(기존 decision_id 키 미활용·12% 오배정) 적발 → 수정.
- Codex round2: 잔존 S0/S1 **없음**. S2(권위키 보유 opener 는 fuzzy 금지) 적용. 정정 헤드라인 합의.
