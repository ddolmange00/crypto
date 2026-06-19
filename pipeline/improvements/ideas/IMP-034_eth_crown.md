# IMP-034 — 코인별 전용 챔피언 조합 탐색

> Phase: 2 | 임팩트: 🟠 High | 상태: 🟢 ETH 챔피언 정의 완료 (3-엔진 탐색 진행 중)

---

## 동기

IMP-015에서 TRIPLE_CROWN이 BTC 전용임을 확인:
- BTC PF=2.00 / ETH PF=1.29 / SOL PF=0.71 / XRP PF=1.08
- ETH는 임계값 1.30 직전 미달, SOL은 명백한 손해 전략

각 코인의 변동성/유동성 특성에 맞춘 전용 챔피언 발굴 필요.

---

## ETH combo matrix 결과 (2026-05-17)

**조건:** ETHUSDT 1h 5yr, 거래≥50, MDD≤20.0%, 120 조합 전수 탐색  
**결과:** 81/120 통과, 소요 시간 3시간 30분

### 상위 10 조합

| 순위 | 조합 | 거래 | WR | PF | MDD | Sharpe | PnL% |
|---|---|---|---|---|---|---|---|
| 1~5 | Elliott + (죽은엔진들) | 116 | 54.3% | 1.42 | 6.4% | 1.953 | +9.79% |
| 6 | Elliott + HTFSwingFailure | 122 | 54.1% | 1.39 | 6.7% | 1.839 | +9.55% |
| **7** | **Elliott + WyckoffSpring** ⭐ | **316** | 50.9% | 1.36 | **3.8%** | 1.659 | **+24.02%** |
| 8 | MomentumBurst + Elliott | 123 | 52.8% | 1.36 | 7.4% | 1.648 | +8.85% |
| 9 | Elliott + VWAPReclaim | 134 | 53.0% | 1.36 | 6.8% | 1.568 | +9.66% |
| 10 | Breakdown + Elliott | 142 | 52.8% | 1.33 | 6.8% | 1.597 | +10.16% |

### 핵심 발견

1. **Elliott이 ETH에서도 핵심 엔진** — 상위 10개 전부 포함
2. **상위 1~5위는 실질 Elliott 단독** — Liquidation/Funding/LongShort/FearGreed는 ETH에서도 거래 0건
3. **7위 Elliott + WyckoffSpring이 진짜 챔피언**:
   - 거래 316건 (다른 조합 2.7배 — 진입 기회 풍부)
   - MDD 3.8% (최저)
   - PnL +24% (5년 최고)
   - PF 1.36은 1.42보다 낮지만 절대 수익 2.5배

---

## ETH_CROWN 정의

```python
"ETH_CROWN": {
    ENGINE_ELLIOTT,
    ENGINE_WYCKOFF_SPRING,
},
```

위치: `engine/infra/backtest/engine_presets.py`

---

## 활성화 방법

```python
# config/settings.py
active_preset: Optional[str] = "ETH_CROWN"  # ETH 단독 운영 시
```

⚠️ **현재 active_preset은 단일값** — BTC와 ETH 동시 운영하면서 각각 다른 프리셋 쓰려면 별도 IMP 필요  
→ [신규 IMP-036] 심볼별 프리셋 매핑 구조 (다음 단계)

---

## ETH 3-엔진 탐색 완료 (2026-05-18)

27 조합 탐색 결과, **2엔진 ETH_CROWN이 모든 3엔진 조합보다 우월**:

| 조합 | 거래 | PF | MDD | Sharpe |
|---|---|---|---|---|
| **ETH_CROWN (Elliott+Wyckoff) — 2엔진** | 316 | **1.36** | **3.8%** | **1.659** |
| Elliott+Momentum+Wyckoff — 3엔진 | 321 | 1.34 | 4.6% | 1.598 |
| Elliott+Breakdown+Wyckoff — 3엔진 | 342 | 1.33 | 5.5% | 1.577 |

**핵심 발견:** BTC는 3엔진(TRIPLE_CROWN)이 최적, ETH는 2엔진이 최적.
코인마다 sweet spot 다름. 3엔진 탐색의 가치 = "더 좋은 게 없음을 확인".

→ **ETH_CROWN 변경 없이 유지.**

---

## SOL/XRP 미수행

- 우선순위: ETH 확정 후 결정
- SOL은 단순 TRIPLE_CROWN으로 PF=0.71 (손실) → 별도 챔피언 필수
- XRP PF=1.08은 미달이지만 비교적 가까움

---

## 롤백 방법

`engine/infra/backtest/engine_presets.py`에서 ETH_CROWN 블록 제거.
다른 코드 변경 없음 (프리셋만 추가, 사용은 active_preset 변경 시).
