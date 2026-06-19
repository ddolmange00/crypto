# IMP-035 — 시간대 기반 진입 차단 (UTC 18~21)

> Phase: 2 | 임팩트: 🟠 High | 상태: 🟢 적용 (default OFF) | 적용일: 2026-05-17

---

## 동기

IMP-014(이벤트 기반 강제 청산) 기각 과정에서 발견:
- 미국 세션 SL 손익: **-$869** (75건)
- 아시아 세션 SL 손익: **+$959** (47건)
- 같은 SL 규칙인데 시간대에 따라 정반대 → **진입 차단 방향이 옳음**

---

## 백테스트 검증 (5yr BTCUSDT 1h, TRIPLE_CROWN)

### Grid Search (1차)

| 차단 구간 | PF | MDD | Sharpe | 총 P&L |
|---|---|---|---|---|
| 없음 (기준) | 2.00 | 3.0% | 3.167 | $+3,978 |
| UTC 13~21 (광범위) | 1.17 | 3.9% | 0.903 | $+402 ❌ |
| UTC 17~21 | 2.02 | 2.5% | 3.328 | $+3,894 |
| UTC 14~17 | 1.74 | 4.0% | 2.423 | $+2,339 |

### Fine-Tuning (2차)

| 차단 구간 | PF | MDD | Sharpe | 총 P&L | vs 기준 |
|---|---|---|---|---|---|
| **🏆 UTC 18~21 (KST 03~06시)** | **2.04** | **2.5%** | **3.388** | **$+4,086** | **+$108** |
| UTC 17~20 | 2.03 | 2.5% | 3.351 | $+3,949 | -$30 |
| UTC 17~22 | 2.03 | 2.5% | 3.285 | $+3,817 | -$162 |
| UTC 16~21 | 1.80 | 3.0% | 2.838 | $+3,011 | -$967 |

**결론:** UTC 18~21시 차단이 모든 지표(PF/MDD/Sharpe/P&L) 동시 개선.

---

## 차단 시간대 해석

- UTC 18~21시 = **미국 동부 13:00~16:00 ET**
- **FOMC 발표 시각 (14:00 ET) 정확히 포함**
- 미국 점심 직후 ~ 종가 전 변동성 폭발 구간
- 알고리즘 + 기관 매매 활성화 = 노이즈 ↑

---

## 적용 위치

### 코드 변경
- `config/settings.py`: `entry_block_utc_hour_start/end: Optional[int] = None`
- `config/settings.py` `validate()`: 범위·페어 체크
- `config/settings.py` `load_settings()`: `ENTRY_BLOCK_UTC_HOUR_START/END` 환경변수 지원
- `bot.py` 진입 평가 직전: `_entry_blocked` 체크 → skip
- `engine/infra/backtest/simulator.py`: `BacktestConfig.block_entry_utc_hours` 옵션 (Tuple)

### 테스트
- `tests/test_settings.py`: 5건 신규 (default / valid / partial / range / order)
- 회귀: 410 PASS (이전 405 + 신규 5)

---

## 활성화 방법

```python
# config/settings.py 직접 수정
entry_block_utc_hour_start: Optional[int] = 18
entry_block_utc_hour_end: Optional[int] = 21
```

또는 환경변수:
```bash
export ENTRY_BLOCK_UTC_HOUR_START=18
export ENTRY_BLOCK_UTC_HOUR_END=21
```

---

## 롤백 방법

```python
# config/settings.py
entry_block_utc_hour_start: Optional[int] = None
entry_block_utc_hour_end: Optional[int] = None
```

또는 환경변수 제거. 옵션이 None이면 bot.py 진입 로직에서 차단 분기 자체가 비활성.

---

## Paper Trading 모니터링 단계

1. paper / binance_virtual 환경에서 활성화
2. 최소 2주간 신호 발생/차단 로그 관찰
3. 백테스트 기대 효과(MDD 개선, Sharpe 개선)와 실제 paper 결과 비교
4. 효과 확인 시 default ON 변경 결정
