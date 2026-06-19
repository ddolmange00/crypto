# 청산 게이트 정교화 — 데이터 진단 (2026-06-08, 진행중)

> 주인님 지시: "청산 게이트 정교화 진행하자." 1m selectivity 사망 후 PF 최대 레버=청산 비대칭으로 리포커스.
> 0-A: 추측 박기 금지 — 실데이터 + 실제 게이트 로직(순수 함수) 정독 기반.

## 1. 시스템 현황 (정독 결과)
- 청산 게이트 8종 전부 **순수 함수**(Position+mark+atr 입력, 부작용 0 — position_monitor 가 state 주입):
  adaptive_time_stop·breakeven_r·pre_tp_profit_trail·pre_tp_giveback·chandelier_stop·dynamic_tp_reanchor·partial_exit·reverse_exit.
- **adaptive_time_stop 은 이미 정교+enforce**(엔진별 연장 cap, RUNNER=추세정렬∧favorable_r≥proof∧giveback작음, Codex S2 반영). XRP 60분컷 문제 대응됨.
- position_monitor tick 순서: ats→tp_downward→breakeven_r→pre_tp_profit_trail→pre_tp_giveback(→chandelier)→dynamic_tp_reanchor→partial_exit→be_ratchet→chandelier_trail. H2 divergent-tick freeze 가드(testnet 튐 SL ratchet 차단).
- 백테 `simulator.py` 는 청산 단순화(sl/tp1/tp2/eod+Donchian trail만) — **라이브 8게이트 미재현 → 정책비교에 부적합**(백테↔라이브 괴리 함정).

## 2. ★ 데이터 진단 — 청산사유별 capture (trade_log 210 closes 풀링, reconstructor)
| 청산사유 | n | capture(pnl/mfe) | 버린이익 |
|---|---|---|---|
| **TIME_STOP** | **76 (36%, 최다)** | **−28%** | 0.38%p |
| HARD_SL_HIT | 61 | −329% | 1.09%p |
| **TRAILING_SL_HIT** | 43 | **−17%** | 0.65%p |
| TP1_HIT | 16 | **+74%** | 0.19%p |
| TP2_HIT | 6 | **+81%** | 0.17%p |

**해석:** 의도익절(TP1/TP2) capture 74~81% 우수. 비자발적 청산(TIME_STOP·TRAILING) **capture 음수** =
포지션이 green 찍었다가 본전~소폭손실로 청산. 메모리 "TP1 69% vs TIME_STOP −12%"를 더 큰 n 으로 재확인.
TIME_STOP 이 최다(76건)이므로 임팩트 1순위.

## 3. ★ 핵심 판별자 — 청산 후 favorable drift (209 join, 메인넷 공개 klines)
| 청산사유 | n | 15min | 30min | 60min | 120min |
|---|---|---|---|---|---|
| **TIME_STOP** | 75 | +0.28% | +0.36% | +0.54% | **+0.76%** |
| **TRAILING_SL_HIT** | 43 | +0.32% | +0.36% | +0.53% | **+0.89%** |
| HARD_SL_HIT | 61 | +0.14% | +0.18% | +0.26% | +0.40% |
| TP1_HIT | 16 | +0.31% | +0.46% | +0.53% | +0.53% |
| TP2_HIT | 6 | +0.18% | +0.20% | +0.32% | +0.39% |

**판정 = ⓐ winner 조기절단 확정.** TIME_STOP·TRAILING 청산 후 가격이 *유리 방향*으로 계속 이동 +
폭이 horizon 따라 **단조 증가**(죽은 트레이드면 0 근처여야 함). 추세가 남았는데 잘랐다 = 주인님 thesis
데이터 입증. **TRAILING_SL 이 가장 심함**(+0.89%@120m, 너무 타이트). TP1 은 partial(runner 유지)이라
TP1 후 +0.53% 는 일부 정상.
⚠️ 정직: drift = favorable **극값**(gross·fee미차감) = 기회 *상한*이지 실현손익 아님. **방향은 확정,
크기는 상한**으로 해석(실제 capture 엔 path 위험·역드로다운 미반영).

## 3.5 style/engine 귀속 (타깃 날카롭게)
| exit_reason | style | n | MFE% | 실현pnl% | capture |
|---|---|---|---|---|---|
| TRAILING_SL | **swing** | 16 | **1.40** | +0.33 | 0.11 (1.07%p 반납) |
| TRAILING_SL | scalp | 12 | 0.35 | −0.02 | −0.05 |
| TIME_STOP | **scalp** | **50** | 0.48 | +0.004 | −0.42 |
| TIME_STOP | swing | 9 | 0.45 | −0.38 | −0.31 |
| HARD_SL | scalp | 23 | 0.19 | −0.79 | (정상 SL) |

engine: TRAILING_SL = **Day15m 18(최다)**·Breakdown6. TIME_STOP = Breakdown19·LSR18·Day15m11·Scalp1m10.

**해석:**
- **TRAILING_SL@swing(Day15m) = 진짜 PF 레버** — MFE 1.40% 찍고 +0.33% 청산(이기지만 1%+ 반납).
  단 IMP-331 이 이미 swing trail 완화(trigger 1.0R·atr_mult 3.0)함 → **추가 완화 전 어느 trail 게이트가
  자르는지 귀속 필요**(pre_tp_profit_trail vs chandelier(post-TP1) vs Donchian). 추측 금지(0-A).
- **TIME_STOP@scalp(50건) = "더 들고"가 답 아님** — scalp 60분컷 설계+style-drift 가드와 충돌
  ([[project_open_path_trade_style_scalp]]). MFE 0.48% 를 못 잡음 = **scalp TP1 이 너무 먼** 문제 가능성
  (time-stop 연장이 아니라 TP1 근접화 각도). 별도 검증.

## 4. 데이터-확정 타깃 + 다음
1. **TRAILING_SL (pre_tp_profit_trail/chandelier) 1순위** — 추세 살아있는데 minor 풀백에 컷(+0.89% 미실현).
   후보: adaptive_time_stop 의 RUNNER/giveback 로직(추세정렬∧giveback작으면 hold)을 **트레일 청산에도** 적용 = "trend-alive 면 trail-exit 보류". ⚠️ 먼저 pre_tp_profit_trail 실로직 정독 후 설계(0-A).
2. **TIME_STOP 2순위** — adaptive_time_stop 이미 RUNNER 연장하나 75건이 안 걸림. proof_r(0.5)/giveback_cap(0.5)
   문턱 또는 연장 allowlist 가 너무 엄격한지 점검(75 TIME_STOP 중 연장-eligible 였는데 왜 컷됐나 분해).
3. observe-first(would-hold 기록) → cohort → Codex(/codex-safety+/codex-quant, 청산=codex_required) → enforce.
4. (선택) 순수 게이트 재사용 스윙 청산 하니스로 완화안 2yr 백테 검증.

## 5. ★ 구현 (observe-first, 2026-06-09) — /goal 실행
**귀속 확정**: Day15m swing TRAILING_SL_HIT 18건 중 **14건이 TP1 전 = `pre_tp_profit_trail`**(실현 +0.33% = SL 이익구간 ratchet = breakeven_r 아님). 나머지 4건 = TP1 후 chandelier.

**신규 `engine/execute/execution/pre_tp_trail_defer.py`** (순수, observe default):
- adaptive_time_stop RUNNER 판정 이식: `would_defer = trend_aligned ∧ favorable_r≥proof(0.5) ∧ giveback(peak−fav)≤cap(0.5)`. 추세 살아있으면 트레일 tighten '보류' 권고. exhaustion(giveback 큼)/미정렬/미입증/peak미상/NaN → 보류 안 함(트레일 정상).
- `position_monitor` pre_tp_profit_trail 호출부에 observe 배선: 트레일 ratchet 직후 `PRE_TP_TRAIL_DEFER_OBSERVE`(executed=False, details={would_defer,giveback_r,favorable_r,trend_aligned}) 기록. **행동 무변경**(트레일 이미 실행). enforce(미배선)=cohort+Codex 후.

**Codex xhigh 2-pass (codex_required 청산/SL)**: 잔존 S0/S1=0. 수정한 S1 2건:
- S1#1: observe row(executed=False)가 `load_recent_responses`→LLM history 로 누설(zero-behavior-change 위반) → `load_recent_responses` 가 executed=False 제외(orchestrator history 유일 소비처 확인; **기존 PRE_TP_GIVEBACK_OBSERVE 누설도 동시 수정**).
- S1#2: evaluate_trail_defer NaN/inf → would_defer=True 오판 → math.isfinite 가드.
- 잔존 S2(peak timing: 내 read 는 peak update 後라 오히려 정확; restart 첫 tick 만 enforce 가드 필요)·S3(env 분리) = enforce-phase 항목, observe ship 무관(Codex 확인).

**회귀**: 4325 passed (신규 test_pre_tp_trail_defer 12 + test_response_log observe-filter). 봇 재시작(PID 36551) = observe 수집 시작.

## 6. ★ enforce 선검증 (backtest) — 결론: enforce 정당화 안 됨 (2026-06-09)
cohort 대기 없이 `scripts/trail_defer_backtest.py`(실 evaluate_trail_defer 구동, 2yr Day15m swing)로 enforce 가치 선검증.
- **1차(sloppy)**: would_defer=True Δ+0.773R 처럼 보임 → Codex S1 2건 적발: ⓐ same-bar ratchet-then-hit 편향 ⓑ DEFER 가 기존 stop 유지 안 하고 initial-SL 로 떨어져 과대평가.
- **수정 후(충실)**: CUT(항상 트레일) vs DEFER(추세alive tighten만 skip·기존stop 유지) 이중정책. **분기 진입 n=16239: CUT +1.241R vs DEFER +1.253R, Δ=+0.012R, 동률 71%, defer우세 7%(차이시 CUT 3:1 우세).**
- **판정(Codex 재검증 S0/S1=0)**: Δ+0.012R = fee/slippage/봉내순서 노이즈 수준 = **enforce 정당화 불충분.** 느슨한 stop 의 되돌림 손실이 드문 추세지속 이득과 거의 상쇄.
- **함의**: post-exit drift(+0.89%)는 favorable **극값(상한)**일 뿐, 실현 경로(역드로다운 포함)에선 trend-aware 보류가 net ~0. "winner 더 들기"의 직관이 *실제 트레이드오프*(같이 들고가는 되돌림)를 넣으면 안 살아남음.
- **= observe-first+Codex 규율이 막은 함정**: 1차 sloppy 백테면 가짜 +0.77R 로 enforce 했을 것.

**전수 스윕(enforce 가부 종결, `--sweep`)**: proof_r(0.3/0.5/0.8/1.0) × giveback_cap(0.3/0.5/1.0) **12 설정 전부 Δ≤+0.013R(노이즈)**, 최선 +0.0128R ≪ 0.05R. (proof_r 영향 0 = 트레일이 fav≥1.0R 발화라 proof 비결속; giveback 만 미미 변동.) → **trend-alive defer family 전체 enforce 불가 *입증*(보류 아닌 기각).**

**트레일 거리 스윕(`--trail-sweep`)**: pre-TP1 트레일 거리 {off,×2,×3현행,×4,×5,×6} 전 진입 net R 전부 ±0.007R(노이즈). off(+0.0345R) 도 ×3(+0.0302R) 대비 +0.004R ≪ 0.05R. ×2(타이트)=최악(+0.0278R, 조기절단↑). → **어떤 트레일 거리도, 트레일 제거조차도 enforce-able 개선 없음.** giveback 은 noise/reversal 트레이드오프 내재 = 트레일 튜닝으로 회수 불가. (트레일 mean-R 중립이나 tail-risk 보호 가치 있어 ×3 유지 합리적.)

**최종 결정(이중 전수 기각)**: trend-alive defer(12 config) + 트레일 거리(6종) **양쪽 모두 enforce-able 엣지 없음 입증** → **Day15m swing pre-TP1 트레일은 enforce-able 개선 부재 확정.** observe 유지(라이브 재확인).

## 7. scalp TP1 거리(주인님 "다른 레버로 enforce 추구", `--scalp-tp`) — 역시 enforce 불가
scalp 60분 time-cap 하 TP1 거리(R) 스윕(Day15m proxy, 전 진입 net R): 0.3R −0.0107R → **2.0R(현행) +0.0053R(최선)**.
TP1 당김 = 승률↑(67%)지만 winner 절단 → net R↓ = "closer TP=higher win, lower expectancy". **현행 2.0R 이 최선, 당김 개선 없음.** (LSR mean-reversion 특화 TP 는 미격리 — 좁은 후속 가능하나 광범 신호는 명확.)

## 8. ★ 종합 — 청산 파라미터 튜닝은 PF 레버가 아니다
**3 exit 레버 전수 검증 모두 deployable 엣지 없음**: trail 메커니즘(12) + trail 거리(6) + scalp TP1 거리(6). 진단(capture 69%, post-exit drift +0.89%, MFE giveback)이 보여준 "조기청산 opportunity cost"는 **exit 파라미터로 회수 불가** — favorable 극값(상한)일 뿐, 실현 경로엔 adverse 되돌림이 같이 들어와 net~0.
→ **PF 문제는 exit 가 아니라 entry/selectivity 다.** 1m selectivity 연구(140필터 OOS 0생존)와 정합 = **시스템 엣지의 레버는 진입 품질**(over_extension flow-confirm·regime·엔진 selectivity), exit 메커닉/1m 이 아님. 청산 게이트 튜닝 추격 중단 권고.

## 9. news-exit 레버 평가 (주인님 "다른 레버" 후속) — 지금 data-viable 아님
0-A: news_sentiment_gate 분석 — ① `NewsEvent` 에 **방향/sentiment 필드 없음**(impact 크기만, 악재 hack/SEC/delist 와 호재 approve/ETF 가 같은 impact = "긍정도 변동성↑") → "포지션 불리 뉴스" 판정 불가. ② **게이트 default OFF**(CRYPTO_NEWS_GATE_ENABLED=0) → `_ingest_news_gate_events_from_snapshots` 가 is_enabled 가드라 현재 뉴스 이벤트 ingest 0 = observe 데이터원 비활성. ③ paper+얇은뉴스 → 보유 중 high-impact 동시발생 cohort 사실상 빈값. **→ 지금 빌드 = 데이터 없는 추측 배포(규율 위반). deployable enforce 후보 아님.**

## 10. ★★ 최종 종합 — 청산-측 enforce 전수 소진, 레버는 entry-side
exit-side 의 모든 enforce 후보를 데이터로 평가 완료:
- exit 파라미터(trail 메커니즘/거리, scalp TP1) = **3 family 전수 엣지 0**.
- news-exit(신규 입력) = **방향정보 X + 게이트 OFF + 얇은뉴스 = data-viable 아님**.
→ **청산-측에 데이터로 정당화되는 enforce 가 존재하지 않음**(추측 아닌 전수/구조 입증). 노이즈/무데이터 배포는 [[feedback_trading_algo_vetting]] 위반이라 불가.
→ **유일한 data-rich·enforce-able 레버 = entry selectivity**(매 신호 데이터 풍부, over_extension flow observe 가동중, PF 임팩트 최대). trail-defer /goal 의 enforce 단계는 *대상에 엣지 없음*으로 종결 — 진짜 enforce 는 entry 트랙(별도 fresh 세션 권장).
**잔존 가치 트랙(별도)**: ① TP1 거리(scalp TIME_STOP 50건 MFE0.48→본전 — 진짜 fee-drag 후보) ② post-TP1 chandelier(트레일 4/18) ③ ATR×3 트레일 자체 재설계(trend-aware skip 말고 다른 거리/방식). 이건 별도 검증 대상.
