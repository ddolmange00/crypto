# session_20260728 — R_gex_reversal_scalp 등록 (전략 캠페인 4차 · 커밋 `d6348c54`)

- 지시: "미친 수익률 전략 — 백테스트/검증 후 등록" 캠페인의 4차. H1~H3 klines-시그니처 전수
  기각(`253e63f9`) 후, cycle1 적대검증 유일 CONFIRMED 알파(Deribit GEX)를 V3에 등록.
- 검증 방식: 옵션체인 공개 히스토리 부재로 백테스트 불가 축 → **페이퍼가 심판**
  (feedback_run_on_paper). 모든 다이얼은 "측정 전 prior" 라벨.

## [무엇이 등록됐나]

- **무기**: 만기 gamma-pin 반전 fade — 만기 ≤24h(여유 ≥3600s 유도상수) + max_pain 변위 ≥0.5%
  + 반전봉 + non-panic → 핀 좌표로 MEAN_REVERSION fade. BTC/ETH 전용. 로스터 18→19.
- **부호 격리(INN-1b 선결)를 타입으로 강제**: GammaPinFact에 부호 필드가 없음 + record-only
  잠금을 AST 식별자 스캔으로 확장(재수출 우회 봉쇄). 부호는 taker-flow 측정(INN-1b) 후에만.
- **만기시계 집행**(3채널 수렴 급소): ExitPolicy.external_deadline_at + manage TIME_BUDGET
  절대시각 — 만기 후 첫 tick에 발화. 연화 여부는 공용 lattice 소관(정직 표기 — full-exit
  강제는 전 무기 영향이라 별도 판정 사안).

## [검수 — 3채널, S0=0 전 채널]

- grok(모델독립): "fix first" → S1 만기시계 미집행 + S2 만기직전 발화·경계 테스트 공백 —
  **전건 채택·봉합**.
- safety(opus): S2 6건(쿼리 O(N)·통화 격리·잠금 우회로·style 26h·키 게이팅·사망조건) —
  4건 봉합, 2건 이월(아래).
- quant(opus): 경계 대수 재계산으로 coder 주장 확증(손익분기 SHORT 0.50456%/LONG 0.50151%)
  + 측정 카운터 분열 적발(04 defer + X6 abandon **합산**으로 재야 함 — manifest에 명시) +
  프레임 베이시스(Deribit USD 지수 vs Binance USDT 퍼프) 잠복축 — spot 운반으로 측정 준비.

## [이월 (원장 기록 — 이 슬라이스 스코프 밖)]

1. **quant S1-1 사이징 분모 ≠ 실현 스톱거리** (A5/A6/C1/C2 가족 선재): reclaim 트리거 체결가가
   reference보다 불리한 만큼 실현 R > 예산 R — 이 무기(좁은 스톱 fade)가 노출 확대. 수술
   장소 = entry_execution 체결시점 리스크 재계산. 백로그 승격 후보.
2. **quant S2-7 noise_buffer 가족 선재**: `|boundary−stop.mid|` 정의로 08 조기판정 가격이
   구조적 영구 None (RF1/RF3/RF4/RF6/L4/A5 공통). 별도 슬라이스.
3. **safety S2-1 생산자 키 게이팅**: 감마 레인(무키)이 FINNHUB/FRED 게이트 뒤 — .env 키
   실재로 현 배포 무영향, 무키 배포에선 무기 영구 no_feed(정직 라벨로 표면화됨).
4. 만기 후 lattice 연화 실보유시간 · 04 defer+X6 abandon 합산 분포 · pin↔spot 베이시스 —
   **페이퍼 측정 항목**(재기동 후).

## [검증 결과]

lead 실측: `pytest -q tests/auto_trade` **EXIT=0 · 5131 tests · 0 failures**. 실거래/kill/
lookahead 3불변 무변경(전 채널 S0=0). 봇 OFF 유지 — 재기동은 대표님 승인 시(`./ctl bot
restart` + kill-clear, 갭체결 배포 게이트 2건은 기해소).
