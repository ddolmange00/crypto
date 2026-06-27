# R8+ 아이디어 파이프라인

작성일: 2026-05-17
상태: 대기 중

---

## 즉시 실행 대기 (R8 결과 후 결정)

### 1. 멀티 심볼 검증 (ETHUSDT)
- 동기: BTC에서 검증된 Elliott+Breakdown이 ETH에서도 유효한가?
- 실행: `BacktestConfig(symbol='ETHUSDT', ...)` 동일 파라미터
- 합격 기준: PF≥1.3 (ETH 변동성 감안 기준 완화)
- 의의: 실제 운영 시 BTC+ETH 동시 운용 근거 확보

### 2. 멀티 타임프레임 검증 (4h)
- 동기: Elliott 파동은 본질적으로 멀티TF. 4h에서 더 강한가?
- 실행: `BacktestConfig(primary_tf='4h', years=5)`
- 기대: 4h Elliott WR 상승, 거래 수 감소 — Sharpe 어떻게 변하나?

### 3. 레짐 조건부 엔진 선택 (동적 프리셋) ⭐ 우선 탐색
- 동기: 현재 TRIPLE_CROWN 하나로만 모든 시장 상황에 진입 중.
  그러나 엔진별 5년 단독 성과를 보면 강한 상황이 다름:
  - Breakdown (PF=2.18, WR=64%) → 하락 추세·지지 이탈 구간에 강함
  - Elliott (PF=2.01)            → 파동 사이클 명확한 추세 구간
  - WyckoffSpring (PF=1.41)      → 횡보 → 반등 전환 구간
  - CVD (PF=1.59)                → 거래량 다이버전스 발생 구간
- 설계 방향 A (레짐 스위칭):
    regime.py → 시장 상태 판단 → 상황별 프리셋 자동 선택
    TREND_BULL      → TRIPLE_CROWN (현 챔피언)
    TREND_BEAR      → Breakdown 강화 프리셋
    SIDEWAYS        → WyckoffSpring + CVD 조합
    HIGH_VOLATILITY → 진입 차단 또는 축소 프리셋
- 설계 방향 B (멀티 프리셋 병렬 운영):
    여러 프리셋을 동시에 켜고, 각 프리셋이 독립 신호 생성
    리스크 엔진이 max_open_positions 기준으로 최종 필터링
    → 현 아키텍처 수정 필요 (active_preset 단일 구조 → 복수 지원)
- 현재 상태: active_preset 단일값만 지원, 레짐 연동 미구현
- 의의: 단일 프리셋 고정 대비 샤프 향상 + 시장 상황별 적응력 확보
- 우선순위: Phase 3 (Phase 1 코드 검수, Phase 2 멀티심볼 검증 이후)

### 4. analysis_score 재설계 — 엔진 간 경쟁 공정화
- 동기: winner-takes-all에서 TrendPullback이 Elliott를 억압 (score 차이)
- 방향 A: 엔진별 독립 score 정규화 (각 엔진 내 max=100)
- 방향 B: 동점 시 랜덤 선택 (diversity 확보)
- 방향 C: 엔진 per-bar 동시 발화 허용 (multi-signal mode)
- 의의: 현재 숨겨진 edge를 가진 엔진들 재평가 기회

### 5. 연간 성과 분해 (Yearly Breakdown)
- 동기: PF=1.58은 5년 평균 — 특정 연도에만 좋을 수도 있음
- 실행: 각 연도별 단독 백테스트 (2020, 2021, 2022, 2023, 2024)
- 합격 기준: 5년 중 4년 이상 PF≥1.2 (일관성 검증)
- 의의: 오버피팅/lucky period 배제

### 6. 스탑로스 최적화 탐색
- 동기: Elliott 엔진의 현재 SL이 최적값인지 미검증
- 방향: SL_multiplier를 1.0~2.5 범위 grid search
- 기대: WR↑ vs RR↓ 트레이드오프 최적점 발견

---

## 중기 아이디어 (R9~R10)

### 7. Order Book Imbalance 실시간 필터
- Binance REST `/depth` 엔드포인트 활용
- 진입 직전 bid/ask 비율 확인 → 50:50 근접 시만 진입 허용
- 효과: 유동성 부족 구간 진입 차단

### 8. Funding Rate 연계 Elliott 강화
- Elliott 파동 진입 시 Funding이 같은 방향이면 레버리지 +1배 증가
- Funding이 역방향이면 진입 차단 또는 TP 단축

### 9. Walk-Forward 검증
- 현재: in-sample 백테스트만 존재
- 목표: 2020-2023 학습, 2024 OOS 검증
- 합격 기준: OOS PF ≥ in-sample PF × 0.7

---

## 우선순위 결정 기준

| 항목 | 우선 기준 |
|---|---|
| 즉시 실행 | R8 3-엔진 결과에 따라 결정 |
| 멀티심볼/TF | 실제 운영 확장 전 필수 (안전) |
| 레짐 조건부 | 구현 복잡도 높음, R9+ |
| score 재설계 | 시스템 근본 변경 → 충분한 검토 후 |
| Walk-Forward | 가장 강력한 robustness 검증, R10 |
