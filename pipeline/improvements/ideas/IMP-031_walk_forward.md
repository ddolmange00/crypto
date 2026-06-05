# IMP-031 — Walk-Forward OOS 검증

> Phase: 5 | 임팩트: 🟠 High | 상태: 💡 대기

---

## 목적

현재 백테스트는 전부 In-Sample (IS). 같은 데이터로 최적화 + 검증.
이 경우 오버피팅 탐지 불가. Walk-Forward로 실제 미래 예측력 검증 필요.

---

## 설계

### 방법: Expanding Window Walk-Forward

```
[2021-01-01 ~ 2023-12-31] → IS 최적화 → 파라미터 고정
[2024-01-01 ~ 2024-12-31] → OOS 검증

[2021-01-01 ~ 2024-06-30] → IS 재최적화
[2024-07-01 ~ 2024-12-31] → OOS 검증 2차
```

### 합격 기준
```
OOS PF ≥ IS PF × 0.7    (성능 유지율 70%)
OOS WR ≥ IS WR - 5%p    (승률 하락 5%p 이내)
OOS MDD ≤ IS MDD × 1.3  (드로다운 30% 이상 증가 X)
```

### 실패 시 해석
- OOS PF < IS PF × 0.5 → 오버피팅 가능성 높음 → 파라미터 재검토
- OOS PF < 1.0 → 해당 전략 실전 불가 판정

---

## 구현 포인트

```python
# scripts/walk_forward.py (신규)
def run_walk_forward(
    symbol: str,
    is_end: str,       # "2023-12-31"
    oos_start: str,    # "2024-01-01"
    oos_end: str,      # "2024-12-31"
    preset: str,       # "TRIPLE_CROWN"
) -> dict:
    ...
```

---

## 선행 작업

- Phase 1~4 전체 완료 후 실행 (파라미터가 안정화된 이후)
- 멀티심볼 검증 완료 (Phase 2)
