# 1m 스캘프 selectivity 검증 — 선별 필터가 1m을 OOS +EV로 뒤집는가 (2026-06-08)

> 메이커 연구 결론("make-or-break=selectivity, raw 1m=−EV, 실거래 게이트=선별 subset +EV 입증")의
> 논리적 후속. 능동 파트너 모드로 직진([[feedback_proactive_partner]]). 배터리 2회 정전 → 크래시-내성
> 배치로 전환(피처 1회 캐시 + 즉시 persist + resume). Codex xhigh 검증 S0/S1=0.

## 결론 (결정-등급): 1m drop-pop 이벤트는 OHLCV-selectivity 로 +EV 불가
**140 필터 조합(35 spec × 2 mode × 2 holdout) 전부 OOS −EV. survivor 0 / robust 0.**
- 시험 패밀리: RSI극단·RVOL플러시·기하과확장(stretch)·HTF정렬·변동성레짐·연속소진·캔들확신·세션·다팩터스택.
- **test_net>0 인 필터 0/140. holdout_net>0 0/140.** 가장 약한 음수 −0.0091%(=거의 본전이나 음수).
- baseline(무필터) test −0.064~−0.097% — 독립 maker 연구(−0.057~−0.076%)와 정합(하니스 정상).

## 유일한 미세 생명신호 (enforce 불가)
`cum_abs>0.02, momentum`(큰 플러시 ≥2% 추종) + **maker** = test maker_port **+0.0487%** (단 1 슬라이스).
그러나 **n_test=23(과소) + taker 는 −0.0091% + held-out SOL 전체(n=152) taker −0.113%/maker −0.102% 실패.**
→ 주인님 thesis("추세 강하면 따라간다")의 *방향*은 맞으나(meanrev 보다 momentum-follow 가 덜 나쁨),
   OHLCV 만으로는 robust +EV 아님. live-observe 호기심거리지 enforce 대상 아님.

## Codex xhigh 적대검증 — suppression bug 없음(음성결론 신뢰)
- feature lookahead 0(전부 index≤i). HTF 15m bisect=완료봉만(보수). holdout 선택 제외 확정. split OOS-clean(boundary-crossing forward window 0건).
- `evaluate()` ≡ 검증된 `maker_fill_simulator.simulate()` baseline byte-match(taker/maker/advsel diff 0.0). fee 중복·손익 suppression 없음.
- S2(immaterial): BTC/ETH 15m 캐시가 1m보다 ~23일 일찍 끝나 HTF tail stale(BTC 36/1153·ETH 89/3260·SOL 0). 결론 무영향.
- **판정: "0/140 OOS survivor" 신뢰 가능.** (현 그리드 한정 — 모든 OHLCV 필터 수학적 증명은 아님.)

## 결정 / 함의
1. **#22 (mean-rev 1m 엔진, price-feature 기반) 빌드 보류/기각** — OOS +EV 없음. 빌드=헛수고 확정.
2. **1m 실거래 자금: OFF 유지** — 역사 데이터에 1m +EV 증거 없음.
3. **1m 엣지의 유일한 미검증 레버 = live order-flow(CVD/OI/TFI/taker imbalance)** — kline 에 없음 → 역사 백테 불가, **live observe(over_extension flow-confirm 층)로만 검증 가능.** 즉 1m 은 "충분조건=flow"가 있어야 하고 그건 라이브에서만 본다.
4. **리포커스: 상위TF + 청산 게이트(PF~0.4 최대 레버) + live-flow 층.** 1m price-geometry 추격 중단.

## 산출물
- `scripts/scalp_selectivity_study.py`(피처엔진+필터+train/test+holdout, 검증 maker-sim 재사용).
- `scripts/run_selectivity_batch.py`(크래시-내성 배치: 피처 1회 캐시+즉시 persist+resume). 결과 `pipeline/results/selectivity_batch_results.jsonl`(140행).
- 인프라 자산: 향후 어떤 진입 트리거/필터든 이 하니스로 OOS 검증 가능(재사용).
