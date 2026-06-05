# IMP-021 — 레짐 조건부 동적 프리셋 스위칭

> Phase: 3 | 임팩트: 🟠 High | 상태: 📐 설계중

---

## 문제

현재: `active_preset = "TRIPLE_CROWN"` 고정.
시장이 횡보장이든 하락장이든 동일 엔진 조합 사용.
각 엔진의 강점이 시장 상황마다 다름에도 단일 전략으로 대응.

---

## 근거 데이터

개별 엔진 강점 구간 (5yr 데이터 기반):

| 엔진 | 강한 상황 | 약한 상황 |
|---|---|---|
| Breakdown (WR=64%) | 하락 추세, 지지선 이탈 | 횡보·반등 구간 |
| Elliott (PF=2.01) | 파동 사이클 명확한 구간 | 랜덤워크 구간 |
| MomentumBurst (PF=2.55) | 급격한 모멘텀 폭발 | 조용한 장 |
| WyckoffSpring (PF=1.41) | 횡보 → 반등 전환 | 강한 추세 구간 |

---

## 설계

### 레짐 판별 (기존 regime.py 활용)

```
TREND_BULL    : EMA 정배열 + ADX > 25 + 가격 > EMA50
TREND_BEAR    : EMA 역배열 + ADX > 25 + 가격 < EMA50
SIDEWAYS      : ADX < 20 + 가격 EMA 밴드 내 횡보
HIGH_VOL      : ATR/가격 > 임계값 (급변동 구간)
```

### 레짐별 프리셋 매핑 (안)

| 레짐 | 프리셋 | 근거 |
|---|---|---|
| TREND_BULL | TRIPLE_CROWN | 현 챔피언, 추세 구간에 강함 |
| TREND_BEAR | BREAKDOWN_FOCUS | Breakdown WR=64%, 하락장 실증 |
| SIDEWAYS | WYCKOFF_CVD | WyckoffSpring + CVD 횡보 반등 |
| HIGH_VOL | CONSERVATIVE | 레버리지 ½ + 포지션 수 ½ |

### BREAKDOWN_FOCUS 신규 프리셋 후보
- Breakdown + Elliott (기존 ELLIOTT_LORD, 5yr PF=1.58)
- Breakdown 단독 (5yr PF=2.18, WR=64%)
→ 백테스트로 비교 결정 필요

### WYCKOFF_CVD 신규 프리셋 후보
- WyckoffSpring + CVD (미탐색 조합)
→ combo matrix로 검증 필요

---

## 구현 포인트

### bot.py 변경
```python
# 현재
active_preset = settings.active_preset

# 변경 후
regime = detect_regime(snapshot)
active_preset = REGIME_PRESET_MAP.get(regime, settings.active_preset)
```

### engine_presets.py 추가
```python
REGIME_PRESET_MAP = {
    "TREND_BULL":  "TRIPLE_CROWN",
    "TREND_BEAR":  "BREAKDOWN_FOCUS",
    "SIDEWAYS":    "WYCKOFF_CVD",
    "HIGH_VOL":    "CONSERVATIVE",
}
```

### settings.py 추가
```python
regime_preset_switching: bool = False  # 기본 OFF, 검증 후 활성화
```

---

## 검증 계획

1. 레짐별 구간 분리 백테스트
   - 2022 Bear: BREAKDOWN_FOCUS vs TRIPLE_CROWN
   - 2023 Sideways: WYCKOFF_CVD vs TRIPLE_CROWN
   - 2024 Bull: TRIPLE_CROWN vs others
2. 전체 5년 동적 스위칭 시뮬레이션
3. 합격: Sharpe ≥ 고정 TRIPLE_CROWN + 0.3

---

## 선행 작업

- Phase 2 멀티심볼 검증 완료
- WyckoffSpring + CVD 조합 combo matrix 탐색
- regime.py 정확도 검증 (현재 lag 문제 있음 → IMP-024 선행 권장)

---

## 리스크

- regime 오판 → 잘못된 프리셋 선택 → 오히려 성능 저하
- 스위칭 시점의 열린 포지션 처리 로직 필요
  (전환 시 기존 포지션은 유지, 신규 진입부터 새 프리셋 적용)
