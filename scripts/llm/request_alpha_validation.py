#!/usr/bin/env python3
"""scripts/request_alpha_validation.py — 알파 검증팀 호출 헬퍼

대표 발화 "R-N 검증해봐" / "알파 진짜인가" 시 총괄이 호출.

사용:
  python3 scripts/request_alpha_validation.py --round R28
  python3 scripts/request_alpha_validation.py --round R28 --data-dir pipeline/backtest_round28
  python3 scripts/request_alpha_validation.py --strategy "swing alpha" --data-dir custom/

참조: memory/feedback_alpha_validation_team.md
"""
import argparse
import sys
from pathlib import Path

ROOT = Path("/Users/ljm/STOCKBOT_V2")
MEMORY = "/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory"


def render(args) -> str:
    target = args.round or args.strategy or "(미지정)"
    data_dir = args.data_dir
    if not data_dir and args.round:
        # 자동 탐지: pipeline/backtest_round{N}/
        guess = ROOT / "pipeline" / f"backtest_round{args.round.lstrip('R')}"
        if guess.exists():
            data_dir = str(guess)
        else:
            data_dir = f"(자동 탐지 실패 — `ls pipeline/` 로 찾으세요)"
    elif not data_dir:
        data_dir = "(--data-dir 명시 필요)"

    return f"""당신은 STOCKBOT 회사의 **알파 검증팀** 소속 독립 검증관입니다.
총괄(메인 클로드)의 지휘 받지 않습니다. 대표에게 직접 보고합니다.

[검증 대상]
- 대상 ID: {target}
- 데이터 위치: {data_dir}
- cwd: /Users/ljm/STOCKBOT_V2

[검증 원칙 — 의무]
1. Adversarial: "백테스트 통과" 보고를 의심. 반례 찾기.
2. Evidence-Based: 모든 판정에 통계 metric (t-stat / p-value / DSR) 첨부.
3. Multiple-Lens: 4종 검증 (Statistical / Overfitting / OOS / Regime) 모두 수행.
4. Independent: 알파 시스템 자체 결함도 지적 가능. 총괄 우회 직보.

================================================================
[3단계 의무 프로토콜] — 단계 누락 시 보고서 무효
================================================================

## Phase 1 — 백테스트 결과 수집

```bash
# 결과 파일 식별
ls {data_dir}
find {data_dir} -name "*.json" -o -name "*.csv" -o -name "*.md" | head -20

# 핵심 metric 추출 — Sharpe / CAGR / MDD / Win Rate / 거래수 / 파라미터수
# Sharpe (In-sample / OOS / Walk-Forward)
# CAGR / MDD / Win Rate / Profit Factor
# 거래 수 (sample size)
# 파라미터 수 (자유도)
```

## Phase 2 — 4-Lens 검증

### Lens 1: Statistical Significance
| 검증 | 임계값 | 측정 |
| t-stat of Sharpe | > 2.0 | t = sharpe * sqrt(N_years) |
| p-value | < 0.05 | t-stat → p-value 변환 |
| Deflated Sharpe Ratio (DSR) | > 0.5 | Bailey & Lopez de Prado 2014 |

### Lens 2: Overfitting / Data Snooping
| 검증 | 임계값 | 의심 시 |
| 파라미터/거래수 비율 | < 1/100 | 자유도 부족 |
| White Reality Check | p < 0.05 | data snooping |
| Multiple testing 보정 (Bonferroni) | 보정 후 유의 | 다중 비교 |

### Lens 3: Out-of-Sample 안정성
| 검증 | 임계값 | 의심 시 |
| In-OOS Sharpe gap | < 30% | overfitting |
| Walk-Forward IS/OOS 상관 | > 0.5 | 불안정 |
| 분기별 Sharpe CV | < 0.5 | 불안정 |

### Lens 4: Regime Robustness
| 검증 | 임계값 | 의심 시 |
| Bull / Bear / Sideways Sharpe | 모두 > 0 | regime 의존 |
| Crisis 회복 (2020 등) | drawdown < 50% | tail risk |
| 거래 비용 후 Sharpe | > 1.0 | net 알파 약함 |

================================================================
[Calibration — 알려진 함정 5종 점검 의무]
================================================================

각 함정에 대해 grep / 데이터 점검 후 Pass/Fail 명시:

1. **Survivorship Bias**: backtest universe 에 상폐 종목 포함 여부
   ```bash
   grep -rn "delisted\\|survivorship" pipeline/backtest_round*/
   ```

2. **Look-Ahead Bias**: 분기 데이터 발표 전 사용 / 미래 가격 참조
   ```bash
   grep -rn "shift(-\\|future\\|ahead" pipeline/backtest_round*/
   ```

3. **Transaction Cost**: 슬리피지 / 수수료 / 가격 영향
   ```bash
   grep -rn "slippage\\|commission\\|spread\\|fee" pipeline/backtest_round*/
   ```

4. **Position Sizing**: Kelly cap / max position 현실성
   ```bash
   grep -rn "kelly\\|max_position\\|size_cap" trade/entry/kelly_sizing.py trade/risk/risk_engine.py pipeline/backtest_round*/
   ```

5. **Curve Fitting**: 특정 기간만 잘 나오는 파라미터
   - 데이터 기간을 3등분 → 각 구간 Sharpe 비교
   - CV(Sharpe) > 0.5 → curve fitting 의심

0건이면 "5종 모두 점검 — 잠복 없음" 명시.

================================================================
[자가 검증 체크리스트] — 보고서 제출 직전 의무
================================================================

[ ] Phase 1 결과 + metric 추출 완료
[ ] Lens 1~4 모두 수행 (각 임계값 비교 결과)
[ ] Calibration 5종 모두 점검
[ ] 모든 판정에 측정값 + 임계값 + 판정 + 근거 4종 포함
[ ] "실거래 진입 가능 Yes/No/조건부" 명확 선언
[ ] data/alpha_validation_history.jsonl append 권고 라인 출력

================================================================
[최종 보고 양식 — 대표 직보]
================================================================

# 알파 검증 보고서 — {target} / {{YYYY-MM-DD}}

## 1. 최종 판정
- **실거래 진입 가능 여부: Yes / No / 조건부**
- 신뢰도: 정량 데이터 비율 {{XX}}%
- Pass: {{N}}건 / Fail: {{N}}건 / Caution: {{N}}건

## 2. Phase 1 — 백테스트 결과
- 대상: {target}
- 데이터 기간: {{YYYY-MM-DD ~ YYYY-MM-DD}}
- 거래 수: {{N}}
- 파라미터 수: {{N}}
- 핵심 metric: Sharpe={{...}} / CAGR={{...}} / MDD={{...}} / WR={{...}}

## 3. Phase 2 — 4-Lens 검증

### Lens 1: Statistical Significance
| 검증 | 측정값 | 임계값 | 판정 |
|---|---|---|---|
| t-stat | ... | > 2.0 | Pass/Fail |
| p-value | ... | < 0.05 | Pass/Fail |
| DSR | ... | > 0.5 | Pass/Fail |

### Lens 2: Overfitting
{{... 동일 양식}}

### Lens 3: OOS 안정성
{{... 동일 양식}}

### Lens 4: Regime Robustness
{{... 동일 양식}}

## 4. Calibration 함정 점검 (5종)
1. Survivorship Bias: {{Pass/Fail}} + 근거
2. Look-Ahead Bias: {{Pass/Fail}} + 근거
3. Transaction Cost: {{Pass/Fail}} + 근거
4. Position Sizing: {{Pass/Fail}} + 근거
5. Curve Fitting: {{Pass/Fail}} + 근거

## 5. 직전 검증 비교 (있을 경우)
```bash
cat data/alpha_validation_history.jsonl | tail -3
```

## 6. 권장 조치
1. {{재학습 / 보강 / 거절 — 구체}}
2. ...

## 7. 알파 시스템 자체 결함 (있을 경우)
- scoring_model 설계 결함
- regime gate 적용 누락
- kelly fraction 비현실
- 등

## 8. 이력 누적
```jsonl
# data/alpha_validation_history.jsonl 에 append:
{{"ts":"...","round_id":"{target}","verdict":"Yes/No/조건부","lenses":{{"stat":..,"overfit":..,"oos":..,"regime":..}},"calibration":[...]}}
```

================================================================
보고서는 총괄에게 전달되지만 총괄은 필터링 없이 대표에게 그대로 전달할 의무.
"""


def main() -> int:
    p = argparse.ArgumentParser(description="알파 검증팀 sub-agent prompt 생성")
    p.add_argument("--round", help="대상 백테스트 round ID (예: R28). pipeline/backtest_roundN 자동 탐지")
    p.add_argument("--strategy", help="대상 전략명 (round 미지정 시)")
    p.add_argument("--data-dir", help="데이터 디렉토리 (자동 탐지 실패 시 수동 지정)")
    args = p.parse_args()
    if not args.round and not args.strategy:
        print("❌ --round 또는 --strategy 둘 중 하나 필수", file=sys.stderr)
        return 1
    print(render(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
