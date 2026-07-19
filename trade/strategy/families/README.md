# trade/strategy/families/ — 전략 패밀리 로스터

전략 번들(`StrategySpec`)을 패밀리 폴더로 분리한 위치.  
**엔진 시그널 구현**은 계속 `trade/strategy/engines/` (경로 유지).

| 폴더 | 내용 |
|---|---|
| `A_trend/` | A* 추세 눌림·지속 |
| `B_breakout/` | B 돌파 retest |
| `S_sweep/` | S 스윕 반전 |
| `C_chart/` | C 차트패턴 |
| `L_level/` | L 레벨·MR |
| `BM_momentum/` | BM 모멘텀 |
| `RF_fade/` | RF fade |
| `R_research/` | R 레인지·탐사·GEX |
| `Z_extreme/` | Z counter-extreme (정비 OFF 가능) |
| `SW_second_entry/` | SW 2차 진입 |

런타임 병합: `strategies.STRATEGIES` ← `families.all_family_strategies()`.
