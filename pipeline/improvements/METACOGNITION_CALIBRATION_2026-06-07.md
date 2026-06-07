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
