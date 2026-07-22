# 최종 알고리즘 감사 — 봇이 "위아래 싹싹 발라먹기" 못 하는 이유 (2026-07-23)

> 3축 서브에이전트 부검(불타기·익절 machinery / 전략·시나리오 타당성 / 익절·손절 수식 적대검수)
> + lead 실데이터 대조 + 실코드 검증. 코드 변경 0(진단만). S0(누수/kill우회/lookahead)=0(전 채널).

## 판정 한 줄
**전략·시나리오는 탄탄하다. 부서진 건 청산/관리 알고리즘이다.** 봇은 "먹을 때 작게, 잃을 때 크게"
— 승자를 못 키우고(불타기 死) 첫 신호 dip에 조기 뱅크(down-only 라쳇)하며, 손실은 full −1R로 방치.

## 실데이터 (empirical — 대표님 직관 전부 사실)
- payoff **0.74** (평균 승 +0.25R < 평균 패 −0.34R), EV −0.14R/trade, 승률 33%.
- MFE 포착률 **평균 −67%·중앙값 −3%** — 유리 excursion을 체계 반납 (DOGE숏 +1.59R→+0.06R, XRP롱 +0.45R→−0.69R 역전).
- 본절권(±0.15R) **30%** (16/54).
- 불타기(add_partial) **1/7148**. 롱 46%승 −1.77R / 숏 19%승 −5.84R.
- ⚠️ **caveat**: 이 표본은 2026-07-22 signal-exit 재설계 전후 **혼재** — 새 시스템 순 payoff는 `reconstruct_positions`로 재측정 필요(0.74는 구 TP-exit 오염 가능).

## A. 멀쩡한 것 (놀랍게도 많음 — 갈아엎을 필요 없음)
- **18 전략 대부분 진짜 edge**(구조·통계 근거, 임의 매직넘버 아님). RF6는 "LSR fade 전체 −EV, 유일 +EV
  포켓=LSR극단×funding_flat"을 경험적으로 깎아 추출(매직넘버 정반대). RF4 극단펀딩 fade, S 유동성 sweep,
  B 돌파+retest(fakeout 방지) 등 검증된 crypto edge.
- **롱/숏 대칭 실재**: 양방 15개가 leg/stop band·LevelRole 정밀 미러(부호만 뒤집은 얕은 경로 아님).
  "숏이 얕다"는 의심은 **틀림** — 오히려 숏이 더 정교(C1/C2 차트패턴 기하).
- **시나리오 구조 앵커**(순진한 ATR 아님): 무효화=더 깊은 구조 레벨, target=VPVR node, C1/C2=measured-move.
  RR=경험 캘리브(edge.py 실현 net_r+LCB+cost+funding) = **고정 TP first-hit 아님 = 승자 안 죽임**.
- **thesis_kind 배정 대부분 적절**(MOMENTUM/CONTINUATION/MEAN_REVERSION ↔ 전략 성격 정합).

## B. 부서진 것 — "먹을 때 크게" 3중 봉쇄 (코드 확정)
1. **불타기 死 (1/7148)**: ①11/18 weapon은 ladder 미배선=ADD 무장 불가 ②배선된 7개도 수수료 게이트
   (진입-무효화 gap ≥ 가격의 **0.485%**)로 tight-stop 계통 탈락(A6 gap 0.310%→차단) ③PYRAMID(P5)와
   BREAKEVEN_EARNED(P3)가 **정확히 같은 1.0R 트리거**인데 보호(P3)가 불타기(P5)를 항상 election.
   → 승자를 위로 키우는 **라이브 경로 0**. (`ladder.py:200-307` · `adds.py:106,438` · `priority.py` P3>P5)
2. **down-only 라쳇**: `desired=runner+(1−runner)·health^γ`, health LOW 추적·재매수 없음. 첫 post-0.5R
   신호 dip에 **65~85% 조기 뱅크**(가격 피크 아님). runner=0.15(MR)/0.20(MOM)/0.35(CONT)=한 단위의
   15~35%만 라이딩. CONTINUATION health=structure×momentum(곱)이라 **momentum 한 봉만 죽어도 structure
   멀쩡한데 65% 뱅크**(되돌림 관용 무력화). (`signal_exit.py:179-236` · `signal_health.py:141`)
3. **runner_trail=스톱 lock만**: 이익 고정일 뿐 목표·포지션 확대 0. (`payoff.py:166-250`)

## C. 자를 때 (손절)
- **조기 리스크프리 부재**: BE(본절보호)가 **1.0R부터** → [0,1R) 피크 후 역전하면 full −1R 반납(프로는
  훨씬 일찍 BE 이동/첫 부분익절). (`soft_facts.py:95` be_earn_r=1.0)
- **A6 숏 진입게이트 부실**(−4.19R 출혈 구조): ①하락확인=`1h close≤EMA20` 단일+TRANSITION 허용=chop
  페이크 취약 ②4h 중립/약상승 통과 ③**funding 게이트 역방향**(`funding>0.0005→return`, 코드가 스스로
  "doctrine-reversed" 명시) = crowded-long(숏 최적 연료)일 때 오히려 숏 차단 → **약한 셋업 발화·강한
  셋업 stand-down**. (`A6/detectors.py:141-156,185`)
- **structural_invalidation 닫힌봉 수정(162403f) 효과 의심(uncertain)**: resting 보호 SL이 무효화
  경계에 있으면 SL이 intra-bar wick에 먼저 발화 → 수정 무력화 가능. `execute/protection.py` SL 배치 vs
  무효화 경계 대조 필요.

## D. 롱/숏 비대칭 (설계 갭)
- 차트패턴 인식 무기(double_top·H&S·rising_wedge·bear_flag·descending_triangle)가 **숏 전용**, 롱 쌍둥이
  (double_bottom·inverse-H&S·bull_flag·ascending_triangle·falling_wedge) grep **0건**. 롱 진입은 단순
  무기(level-reclaim·EMA-pullback·breakout·FVG·trendline)만 의존 → 롱 정교도가 구조적으로 낮음.

## 처방 우선순위 (하드코딩 금지 — 측정·독립검수·대표님 판정 후)
0. **먼저 측정**: `reconstruct_positions`로 새 signal-exit 순 payoff 측정(0.74 오염 가능 — 믿기 전에).
1. **[먹을 때 크게] 불타기 부활**: ADD leg 배선 확대 + 수수료게이트 완화 + lattice 재정렬(PYRAMID이
   PROTECT와 공존). **정책급 = 독립검수+대표님 승인**(silent 변경 금지).
2. **[먹을 때 크게] 라쳇 개편**: 신호-dip이 아닌 **가격-피크 트레일** 기반 + runner 상향 검토. CONTINUATION
   health 곱→가법/floor(structure 멀쩡하면 momentum 한 봉에 안 죽게).
3. **[자를 때] 조기 BE**(0.5R쯤 부분보호) + A6 진입게이트 수리(하락확인 강화·funding 정방향 A/B).
4. **[대칭] 롱측 차트패턴 무기 신설**(C1/C2 대칭).
5. **[검증] edge 캘리브 staleness**: 구 TP-exit net_r로 캘리브됐을 수 있음 → 재설정/decay 확인.

## 잔여 S0/S1
없음(전 채널 S0=0). 발견 최고 severity = S1(A6 약한 edge 게이트)~S2(설계/EV). 안전 불변식 클린.

## 검수 채널
3축 서브에이전트(Claude 2 researcher + 1 quant-reviewer 적대 REFUTE) + lead 실코드/실데이터 대조.
**미실행**: grok(모델-독립)·deep-review — 처방 구현 착수 시 S2 uncertain(캘리브 staleness·닫힌봉 SL 효과)
검증에 권장. 모든 finding은 file:line 실코드 근거.
