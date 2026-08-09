# 2026-08-09 recursive indicator warm-up

## 결과

종전 M3 31행은 L4의 최소 26 closed bars와 forming/watermark 절단 여유 5행일 뿐,
RSI14·ATR14 안정화 이력이 아니었다. 같은 결함 클래스를 활성 19 weapon과 cascade까지 전수해
패턴 분석창과 재귀지표 warm-up을 분리했다.

## 구현 계약

- 공통 depth: Wilder RSI/ATR/ADX `10×period`; Supertrend `10×period`.
- 기본 14기간: trigger 포함 140 closed bars, trigger 제외 141.
- BM3 M5: detector는 Supertrend10 100 + prior ATR10 때문에 101 closed bars지만,
  공통 scenario birth ATR14가 140봉을 요구하므로 최종 minimum은 140.
- 활성 로스터 raw fetch(+5 truncation margin):
  `1m 8 / 3m 146 / 5m 145 / 15m 146 / 1h 269 / 4h 155`.
- detector는 기존 geometry suffix를 유지하고 warmed indicator prefix만 넓힌다.
- 부족한 이력은 짧은 seed로 계산하지 않고 fail closed한다.
- 각 TF requirement가 자신이 소비하는 RSI/ATR/ADX/Supertrend period parameter와
  trigger 포함/제외 offset을 선언한다. `effective_candle_bars()`를 fetch와 execution gate가
  함께 사용하므로 기간 변경이 수집량과 실행 하한에 동시에 반영된다.
- 원시 indicator 수식은 parity를 위해 유지하고 signal consumer만 warmed wrapper를 쓴다.
- replay run identity에 `wilder10p-supertrend10p-v1`을 포함한다.
- manage M3는 weapon 밖 140봉 floor와 고정 suffix를 갖고, 정상 응답이어도 140봉 미만이면
  빈 evidence로 fail closed한다. LevelBook은 별도의
  `1m 8 / 3m 31 / 5m 45 / 15m 105 / 1h 269 / 4h 155` 구조 suffix를 사용해
  indicator-only prefix가 VPVR·SWING·round-grid geometry를 움직이지 않는다.
- scenario birth ATR과 entry invalidation ATR도 warmed wrapper를 사용한다.

## 수치 근거

구현 중 synthetic 장기-prefix 탐색은 140봉 정책 선택의 참고로만 사용했다. 당시 generator를
repo에 보존하지 않았으므로 exact P95/max 수치는 완료 증거에서 제외했다. 재현 가능한 증거는
fixed suffix가 임의의 오래된 prefix에 독립임을 보이는 unit regression, 부족 이력 기권,
trigger 포함/제외 경계, 로스터별 fetch floor다. 10×period는 시장 성과나 무한 이력 대비 보편적
출력오차 보장이 아니다.

## 영향 범위

- Observe의 순수 indicator helper와 cascade ATR window.
- RSI/ATR/ADX/Supertrend를 소비하는 weapon manifest·detector·L1 blueprint.
- scenario birth ATR, entry invalidation ATR, manage M3 입력 suffix, LevelBook 구조창.
- arsenal-derived kline fetch limits와 replay run identity.
- 주문·broker·risk 산식과 실거래 capability, endpoint allowlist는 변경하지 않았다.

## 검증

- `pytest tests/auto_trade/strategy tests/auto_trade/observe/test_indicators.py tests/auto_trade/observe/test_cascade.py tests/auto_trade/app/test_scan.py tests/auto_trade/replay/test_driver.py -q` — PASS.
- `PYTHONUTF8=1 pytest tests/auto_trade -q` — **5,459 passed, 1 skipped**
  (5,460 collected, exit 0).
- raw indicator golden/parity 테스트를 유지했고, warm suffix의 오래된 prefix 독립성,
  trigger-excluded 경계, manifest minimum, TF별 fetch map, LevelBook geometry 독립성,
  narrowed-roster manage floor, replay 계약 버전 분리를 추가 검증했다.
- `py_compile` PASS; `safety_invariant_check.py` PASS; `ast_safety_check.py` Critical 0/Warning 0;
  `git diff --check` 오류 0(CRLF 안내만).
- 독립 QA/quant 재검수: mutable recursive period 29개/15 weapon/19 weapon-TF 전수 배선,
  trigger offset 15/15 일치, accepted S0~S2 잔존 0.
- live bot/service/collector 및 DB write probe는 실행하지 않았다.

## 역할

- lead: 공통 계약 설계·통합·자기검증.
- researcher: 19 weapon requirement/consumer 전수 및 seed 잔존 정량 감사(read-only).
- UI/path researcher: geometry/indicator 분리, replay/lookahead 영향 감사(read-only).
- QA: 최종 적대 회귀 검수(read-only; 결과는 이 문서에 후속 반영).
- 사용 workflow: `investigate`, `data-analytics:analyze-data-quality`.
- local indie-review: 기본 `deepseek-r1:7b` 미설치로 실행 불가. 대체 `qwen2.5:14b` 응답은
  입력 diff를 검수하지 않고 일반 테스트를 요약해 검수 증거로 기각했다.
