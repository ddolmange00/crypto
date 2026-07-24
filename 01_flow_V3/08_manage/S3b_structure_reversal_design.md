---
type: design
slice: S3b — structure-aware profit-barrier take-profit / reversal exit
date: 2026-07-25
status: barrier producer implemented; REGIME_TRANSITION thesis-alive hold deferred
owner_directive: 대표님 goal — "추세 바뀌어도 파악 못하고 홀딩하다 손절나니, 근처 매물대/지지저항 보고
  뚫을지 못뚫을지 판단하며 홀딩·익절. 위/아래 다 발라먹는 봇."
---

# S3b — 구조가 익절/반전을 판정한다 (opposing profit barrier)

## 0. 문제 (S3 위에 남은 알파)

S3 = "thesis 살아있으면 무효화선까지 홀드". 그러나 **무효화선까지 blindly 홀드하면** 4h 하락추세에 숏
홀딩 중 추세가 반전(지지에서 반등)해도 못 잡고 무효화선까지 끌려가 손절난다. 청산은 **price가 향하는
구조(매물대/지지저항)를 읽어야** 한다 — 뚫으면 계속(hold), 못 뚫고 거부되면 stall/reversal → 익절.

## 1. 원리 — opposing profit barrier

thesis 의 **PROFIT 방향에서 가장 가까운 MAJOR VPVR 레벨**(움직임이 stall 하는 구조):
- SHORT(하락 익절): mark 아래 가장 가까운 강한 **지지**(nearest_support, HVN/POC).
- LONG(상승 익절): mark 위 가장 가까운 강한 **저항**(nearest_resistance).

price 가 이 배리어로 향하고 *뚫는* 동안엔 thesis 진행 = 홀드(S1/S2/S3 소관). **닫힌봉이 배리어를 테스트
했으나 거부**되면(숏: 지지 저점 관통했다가 종가 위로 복귀 = 지지 유지; 롱: 저항 고점 관통 후 종가 아래
복귀 = 저항 유지) → 움직임이 구조에서 stall = **4h 반전의 시작** → 그 자리에서 **익절**(무효화선까지 끌려
가기 전). 대칭 long/short.

## 2. 구현 — `PROFIT_BARRIER_REJECTION` (P3 PARTIAL_EXIT)

- 신규 producer `manage/barrier_facts.py:classify_profit_barrier_situation`: 위 거부 판정. **ATR 불필요**
  (닫힌봉 wick-through-but-close-back 자체가 거부 증거). 승자만 익절(`favorable_r >= min_favorable_r 0.3`
  — 배리어 터치가 손실이면 익절 아님, 무효화/스톱 소관). MAJOR = VPVR_HVN/POC(runner_trail 앵커와 동일
  구조 SSOT).
- 신규 `Situation.PROFIT_BARRIER_REJECTION`, priority `P3_PROFIT_PROTECT / PARTIAL_EXIT` — TP1/SIGNAL_DECAY
  와 동일 밴드라 P4 TREND_ALIVE 트레일·P3 REGIME_TRANSITION 위. 부분청산 fraction 은 tp1_scaleout 재사용
  (러너 유지 — 나중에 뚫으면 남은 수량으로).
- run_manage_tick 팩트 조립에 배선. closed candle 계약(watermark 슬라이스)은 runner_trail_stop 과 동일.

## 3. 검증 / 안전

- 단위테스트 8: 숏 지지거부→발화·돌파→미발화·미도달→미발화·롱 저항거부→발화·돌파→미발화·비승자→미발화·
  무배리어/unusable/무캔들→미발화. 전체 스위트 EXIT=0.
- 안전: PARTIAL_EXIT(위험 축소)이라 무보호 없음. death fact·resting SL·−1R 바운드(S1/S2/S3) 불변.
  reversal 을 조기에 partial-bank 하므로 give-back 감소(대표님 핵심 우려 해결).
- 2-lens(safety+quant) 대상(review_priority = stop/exit).

## 4. 이월 (deferred)

**REGIME_TRANSITION thesis-alive 홀드**는 이번에 **되돌렸다** — resolver 의 x_or_y softening 게이트를
conviction 에서 thesis_alive 로 옮기면 conflict-matrix·x_or_y seam contract 테스트가 대량 깨져, 극도로 긴
세션 tail 에서 최고민감(exit resolver) 코드를 서두르는 위험을 피했다. barrier producer 가 이미 regime 의
*반전* 케이스(구조 거부→익절)를 커버하므로 대표님 핵심 우려(추세반전 후 손절)는 해결. 남은 것 = benign
regime 의 nibble-churn 억제(4건, 100% 재진입) — resolver softening 을 `_TIME_AXIS_HOLD_SITUATIONS` 처럼
REGIME_TRANSITION 도 thesis_alive 로 게이트(x_or_y seam 테스트를 gate-kind 파라미터로 리팩터)하는 focused
follow-up 으로.

## 5. 페이퍼 관측

REGIME_TRANSITION/추세반전 후 손절 케이스가 barrier 거부-익절로 전환되는지, net-EV(조기 partial-bank vs
남긴 러너의 후속 돌파 이익) 를 재기동 후 learning DB 로.
