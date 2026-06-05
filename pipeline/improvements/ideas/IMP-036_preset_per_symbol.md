# IMP-036 — 심볼별 프리셋 매핑 (멀티 챔피언 동시 운영)

> Phase: 2 | 임팩트: 🟠 High | 상태: 🟢 적용 (default OFF) | 적용일: 2026-05-18

---

## 동기

IMP-034 결과 BTC와 ETH의 챔피언 조합이 다름:
- BTC: TRIPLE_CROWN (3엔진) — PF 2.00, MDD 3.0%
- ETH: ETH_CROWN (2엔진) — PF 1.36, MDD 3.8%

현재 `settings.active_preset`은 단일값이므로 한 봇 인스턴스에서 두 코인에 다른 프리셋 적용 불가.

---

## 설계

`settings.preset_per_symbol: Optional[dict]` 추가
- None 또는 빈 dict → active_preset 단일값 사용 (기존 동작)
- 채워져 있으면 매핑된 심볼은 해당 프리셋, 매핑 없는 심볼은 active_preset fallback

---

## 적용 위치

### 코드 변경
- `config/settings.py`: `preset_per_symbol: Optional[dict] = None`
- `config/settings.py` `validate()`: dict 타입 + PRESETS 키 검증
- `config/settings.py` `_env_preset_per_symbol()`: JSON 환경변수 파싱
- `bot.py`: `_engines_per_symbol` 캐싱 + 신호 평가 루프 분기
- `bot.py`: AlBrooks 메타 엔진은 모든 활성 inner 엔진의 union으로 attach

### 테스트
- `tests/test_settings.py`: 5건 신규 (default / valid / unknown / type / value-type)
- 회귀: 415 PASS (410 + 신규 5)

---

## 활성화 방법

### 방법 1: settings.py 직접 수정
```python
preset_per_symbol: Optional[dict] = {
    "BTCUSDT": "TRIPLE_CROWN",
    "ETHUSDT": "ETH_CROWN",
}
```

### 방법 2: 환경변수 (JSON)
```bash
export PRESET_PER_SYMBOL='{"BTCUSDT":"TRIPLE_CROWN","ETHUSDT":"ETH_CROWN"}'
export SYMBOLS=BTCUSDT,ETHUSDT
```

봇 시작 시 로그:
```
[IMP-036] Symbol 'BTCUSDT' → preset 'TRIPLE_CROWN' (4 engines)
[IMP-036] Symbol 'ETHUSDT' → preset 'ETH_CROWN' (3 engines)
```

---

## 롤백 방법

```python
preset_per_symbol: Optional[dict] = None
```

또는 환경변수 제거. None이면 bot.py 분기 자체가 비활성 → 기존 동작.

---

## Paper Trading 모니터링 단계

1. binance_virtual + SYMBOLS=BTCUSDT,ETHUSDT + PRESET_PER_SYMBOL 설정
2. 최소 2주 관찰 — 각 심볼에서 맞는 엔진만 발화하는지 확인
3. BTC PF 유지 + ETH 진입 빈도 추가 (5년 백테스트 기댓값 합산: BTC 204 + ETH 316 = 520거래/5yr)
4. 기댓값 부합 시 default ON 결정

---

## 관련 IMP

- IMP-034: ETH_CROWN 발굴 (선행 작업)
- 향후: SOL_CROWN, XRP_CROWN 발굴 → preset_per_symbol에 추가 가능
- IMP-021 (레짐 스위칭)과 결합 시: 심볼 × 레짐 2차원 매핑 가능