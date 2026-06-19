# IMP-012 — 신호 강도별 포지션 사이징 차등화

> Phase: 2 | 임팩트: 🟠 High | 상태: 📐 설계중

---

## 문제

현재 모든 진입 → 고정 위험 1.5% (`max_risk_per_trade_pct`).
A+ 등급 Elliott 신호와 B 등급 신호가 동일 크기로 진입.
확신이 높을 때 더 크게, 낮을 때 더 작게 베팅하면 기댓값이 올라감.

---

## 데이터 근거

개별 엔진 5년 성과 (2026-05-17 기준):

| 엔진 | WR | PF | 등급 주로 |
|---|---|---|---|
| Breakdown | 64.3% | 2.18 | A+ |
| Elliott | 57.8% | 2.01 | A+ / A |
| MomentumBurst | 58.3% | 2.55 | A+ |
| WyckoffSpring | 51.7% | 1.41 | A |

A+ 신호의 WR이 A 대비 평균 5~10%p 높음 → 차등 베팅 정당성 있음.

---

## 설계 방향

### Kelly Criterion 기반

```
f* = (WR × RR - (1 - WR)) / RR
```
- 등급별 역사적 WR, 평균 RR을 입력값으로 사용
- Full Kelly 위험하므로 Half Kelly 적용 (f = f* × 0.5)

### 차등 위험 테이블 (안)

| 등급 | 현재 위험 | 개선 위험 | 비고 |
|---|---|---|---|
| A+ | 1.5% | 2.0% | Kelly 상한 |
| A  | 1.5% | 1.5% | 현행 유지 |
| B  | 1.5% | 0.8% | 손실 제한 |

---

## 구현 포인트

- `engine/risk/risk/leverage_policy.py` 또는 `risk_engine.py`
- `grade_decision.grade` → `risk_pct` 매핑 테이블 추가
- `settings.py`에 `grade_risk_a_plus`, `grade_risk_a`, `grade_risk_b` 필드 추가
  (환경변수 오버라이드 가능하게)

---

## 검증 계획

1. 현재 고정 1.5% 기준선 백테스트 (BTCUSDT 5yr)
2. 차등 테이블 적용 백테스트
3. 비교: 총 P&L, MDD, Sharpe, WR 변화
4. 합격: Sharpe ≥ 기준선 × 1.1 + MDD ≤ 기준선 + 1%

---

## 선행 작업

- IMP-006 RSI 임계값 수정 완료 (Phase 1)
- 등급별 역사적 성과 데이터 충분히 확보 후 적용
