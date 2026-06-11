# 세션 결과 — R5 학습 폐회로 확장 ② Loop B production runner (2026-06-11)

> 주인님 지시: "R5로 넘어가는 방향으로 진행." 봇 PID 57968(paper). 회귀 4519 PASS.

## 1. 스코핑 워크플로 (whb38w73e, 6 에이전트) — 무엇이 data-unblocked인가
R5는 대부분 cohort-gated(per-engine n≥50)라 구현 전 actionable 여부부터 검증:
- **①weapon weights = data_gated**: 9셀 중 n≥50 **0개**(2026-06-11 nightly: cells=9 n_total=74 eligible=0, ~8/engine). 루프는 end-to-end 가동(nightly)·정상, 순수 데이터 기아. + 잠재 플래그 `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=0`(현 no-op, weapon_weights.json 비어있음).
- **③LLM p4 게이트 = data_gated + 미배선**: scored n≈8 + auto-gate(p4→confidence floor) wiring 부재 + TIGHTEN_SL floor=0.0 mismatch.
- **⑤conviction 재측정 = data_gated**: paired n=21, AUC≈0.49(<0.55). circuit doubly dormant(consumer 없음+flag OFF).
- **④funding net-R = data_unblocked correctness이나 영향 ~0**: funding 진짜 net-R 부재 확인(reconstructor net=gross−fee, funding 항 없음)이나 현 scalp 편중 population은 funding 경계 ~0 교차 → 스윙만 small bias. ②다음 단계.
- **✅② engine_params Loop B = 유일한 data-unblocked 폐회로 *확장***: optimizer(param_optimizer.py)+consumer(threshold_resolver.py) code-complete인데 **production runner 부재** → engine_params.json 영영 비어 Loop B 미가동(R5 "폐회로=Kelly 1개" 직접 원인). 백테 캐시(오프라인)로 돌아 저빈도 무관.

## 2. 구현 — scripts/run_param_optimizer.py (커밋 00443f8, e583229)
backtest grid → walk-forward holdout(PF≥1.2·n≥50) → 통과 시 persist_accepted 영속. 안전 4중:
①swing/고TF 전용(스캘프 거부) ②report-first(default 무영속) ③소비 OFF(ENABLED=0 → 라이브 무영향)
④policy-clean(공개 klines). 과적합 가드=optimizer 내장. **Codex review(high) S0/S1=0**, S2(persist 시
holdout floor 강제)·S3(swing allowlist=simulator._TF_MAP 일치)교정. 신규 12테스트.

## 3. 첫 실측 — documented null (R5 약점에 대한 정직한 답)
report-only 스윕(BTCUSDT 4h, years=2):
- **atr_sl_mult [1.0,1.3,1.6,2.0]**: 전부 REJECT(holdout PF 0.48~0.64<1.2, expectancy 전부 음수 −0.22~−0.29).
- **grade_min [55,62,68,75]**: 전부 REJECT(PF 0.50~0.73)이나 **selectivity↑에 holdout PF·expectancy 단조개선**
  (PF 0.50→0.56→0.57→0.73, exp_r −0.275→−0.215→−0.194→−0.114). **주인님 selectivity 도리를 백테로 확증**.

**함의**: Loop B 머신은 이제 가동(파일 비어있던 게 "안 돌려서"였음을 측정으로 확정). 단 BTC 4h 스윙
엣지가 음수 expectancy라 atr_sl_mult/grade_min **파라미터 튜닝만으로 holdout PF≥1.2 도달 불가**. 즉
"파라미터 학습 폐회로"는 가동되나, 현 엣지엔 영속할 양성 재료가 없다 = grade_min 단조개선이 보여주듯
**레버는 파라미터가 아니라 진입 selection 품질**([[project_low_freq_root_cause]] 정합). gate가 음수엣지
config 거부 = feature(과적합 채택 차단).

## 4. 다음
- Loop B 가동 = 이제 다른 symbol/TF/key/combo 스윕을 누구나 실행 가능(`scripts/run_param_optimizer.py`).
  양성 holdout 나오면 --persist + Codex 후 ENABLED=1 활성. 현재는 null = 영속 0.
- R5 잔여 ①③⑤ = cohort 대기(봇 가동 누적). ④funding = 스윙 volume 늘면 차기.
- 더 근본: 파라미터 튜닝이 막힌 게 아니라 **진입 selection 품질**이 레버 — selectivity 트랙(LSR percentile·
  over_extension·grade) cohort 누적이 R5 폐회로보다 상위 레버.
