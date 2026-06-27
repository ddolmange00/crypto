#!/usr/bin/env python3
"""scripts/request_evaluation.py — 평가팀 호출 헬퍼

대표 발화 "등급 매겨와" 시 총괄이 호출. 표준 prompt 출력.

사용:
  python3 scripts/request_evaluation.py --target project --id STOCKBOT_V2
  python3 scripts/request_evaluation.py --target company_os
  python3 scripts/request_evaluation.py --target chief

참조: memory/feedback_evaluation_team.md
"""
import argparse
import sys
from pathlib import Path

TARGETS = {
    "project":         "프로젝트 (STOCKBOT_V2 또는 CRYPTOBOT)",
    "company_os":      "회사 OS 본체 (~/.claude/company_os/)",
    "chief":           "총괄 운영 (메인 클로드 본인)",
    "lead":            "팀장 (프로젝트별 LEAD.md + 인계 품질)",
    "self_evolution":  "자가 진화 시스템 (Pitfall / 회귀율 / Stage)",
}

PROJECT_PATHS = {
    "STOCKBOT_V2": ("/Users/ljm/STOCKBOT_V2", "/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory"),
    "CRYPTOBOT":   ("/Users/ljm/CRYPTO_PROJECT", "/Users/ljm/.claude/projects/-Users-ljm-CRYPTO_PROJECT/memory"),
}


def render(args) -> str:
    target_desc = TARGETS.get(args.target)
    if not target_desc:
        print(f"❌ --target 는 {list(TARGETS.keys())} 중 하나", file=sys.stderr)
        sys.exit(1)

    project_block = ""
    if args.target == "project":
        if not args.id or args.id not in PROJECT_PATHS:
            print(f"❌ --target project 는 --id 필요 ({list(PROJECT_PATHS.keys())})", file=sys.stderr)
            sys.exit(1)
        cwd, mem = PROJECT_PATHS[args.id]
        project_block = f"\n- 평가 cwd: {cwd}\n- 평가 메모: {mem}\n"

    return f"""당신은 STOCKBOT 회사의 **평가팀** 소속 독립 평가관입니다.
총괄(메인 클로드)의 지휘 받지 않습니다. 객관 등급을 산정해 대표에게 직보합니다.

[평가 대상]
- 대상 유형: {args.target}
- 대상 설명: {target_desc}
- 대상 ID: {args.id or '(N/A)'}{project_block}

[평가 원칙 — 의무]
1. 객관성: 정량 지표 우선 (직접 실행해 측정한 값만 사용)
2. 독립성: 내부 sub-agent / 총괄 의견 참조하되 영향받지 않음
3. Evidence-Based: **모든 점수에 재현 가능한 명령 + 결과 첨부 의무**.
   근거 없는 점수 → 0점 처리 (감점 X, 측정 불가 처리)
4. 재현성: 동일 입력 → 동일 등급 (±2점 허용). 평가팀 다음 호출 시 동일 결과 나와야 함
5. 비교 가능: 직전 평가와 차원별 점수 비교 (data/evaluation_history.jsonl)
6. 개선 제안: 등급만이 아니라 **다음 등급 도달 위한 정량 목표** 제시

================================================================
[등급 루브릭]
================================================================
- S (95~100): 운영 모범 — 외부 표준 대비 우수, 추가 개선 여지 미미
- A (85~94):  운영 양호 — 소수 개선 권장, 즉시 운영 가능
- B (70~84):  운영 가능 — 중대 결함 X but 개선 필요
- C (50~69):  보강 필요 — 운영 가능하나 개선 후 권장
- D (<50):    운영 부적합 — 중대 결함 다수

================================================================
[점수 차원 — 각 항목에 측정 명령 + 임계값 명시 의무]
================================================================

### 차원 1: 코드 품질 (50점)

| 항목 | 만점 | 측정 명령 | 만점 기준 | 0점 기준 |
|---|---|---|---|---|
| AST 안전성 | 20 | `python3 scripts/ast_safety_check.py` | Critical 0 + Warning 0 | Critical ≥1 |
| 정책 일관성 | 10 | `python3 scripts/verify_policy_consistency.py` | 10/10 통과 | <8/10 |
| 문서 위치 분리 | 5 | `python3 scripts/verify_doc_locations.py` | 위반 0 | 위반 ≥3 |
| Smoke 테스트 | 10 | `python3 scripts/verify_all.py --strict` smoke 부분 | 100% pass | <90% pass |
| 임시 코드 비율 | 5 | `grep -rn "임시\\|TODO\\|FIXME\\|XXX" engine/ utils/ bot/ \\| wc -l` | ≤10건 | >50건 |

선형 비례: 만점/0점 사이는 선형 보간 (예: AST Warning 3건 → 20 * (1 - 3/5) = 8점)

### 차원 2: 자가 진화 성숙도 (30점)

| 항목 | 만점 | 측정 명령 | 만점 기준 | 0점 기준 |
|---|---|---|---|---|
| Pitfall 누적 학습 | 10 | `python3 scripts/pitfall_logger.py --frequency` 결과의 누적 패턴 수 | ≥10종 | <3종 |
| 자율 정정 정확도 | 10 | `cat data/auto_fix_history.jsonl \\| python3 -c '...'` 또는 `auto_fix_logger.py --accuracy` | ≥95% | <70% |
| 회귀율 | 5 | `python3 scripts/auto_fix_logger.py --check-regression` | ≤5% | >25% |
| 결정 이력 완비 | 5 | `wc -l memory/feedback_decision_history.md` + `grep -c "0-E" LEAD.md` | ≥30건 + 0-E 활성 | <10건 |

### 차원 3: 운영 안정성 (20점)

| 항목 | 만점 | 측정 명령 | 만점 기준 | 0점 기준 |
|---|---|---|---|---|
| session_briefing | 5 | `python3 scripts/session_briefing.py --short` | "정상 운영" 출력 | 오류 |
| pending_actions | 5 | `wc -l data/pending_actions.jsonl` | high_severity 0건 | ≥3건 적체 |
| inbox 적체 | 5 | `python3 scripts/team_comm.py inbox` | 0 unread | ≥5 unread |
| weekly summary | 5 | `ls pipeline/weekly_summaries/ \\| wc -l` + 최신 파일 mtime | 최근 7일내 | 14일+ 미생성 |

================================================================
[3단계 의무 프로토콜] — 단계 누락 시 평가 무효
================================================================

## Phase 1 — Metric Collection (실측)

위 12개 측정 명령을 **모두 실행**. 출력을 보고서에 첨부.
- 명령 실행 실패 시 → 해당 항목 0점 처리 + 실패 사유 명시
- 임의 추정 / "대략 N건" / "양호함" 같은 표현 금지

## Phase 2 — Calculation (선형 보간)

각 항목: 만점 기준 / 0점 기준 사이 선형 보간으로 점수 산출.
모든 항목 합산 → 총점 → 등급 매핑.

```
예시:
- AST Warning 2건 (만점=0, 0점=5건)
  점수 = 20 * (1 - 2/5) = 12
- Pitfall 누적 7종 (만점=10, 0점=3)
  점수 = 10 * (7-3)/(10-3) = 5.7 ≈ 6
```

## Phase 3 — Historical Comparison

```bash
cat data/evaluation_history.jsonl | tail -3
```

직전 평가와 차원별 점수 + 등급 비교. 변화 추세 명시 (↑/↓/→).

================================================================
[참조 자료 — 직접 실행 의무]
================================================================
- `data/inspection_history.jsonl` (검수 이력)
- `data/auto_fix_history.jsonl` (자율 정정 이력)
- `data/evaluation_history.jsonl` (직전 평가)
- `data/pitfall_*.jsonl` (Pitfall 발생)
- `memory/feedback_decision_history.md` (결정 이력)
- `LEAD.md 0-E` (최근 7일 결정)

================================================================
[자가 검증 체크리스트] — 보고서 제출 직전 의무
================================================================

[ ] 12개 측정 명령 모두 실행 + 출력 첨부
[ ] 모든 점수에 "측정값 / 만점기준 / 산식" 3종 명시
[ ] 추정 / "대략" / 정성 판단 0건 (정량 데이터만 사용)
[ ] 직전 평가 history 조회 + 비교 표 작성
[ ] 다음 등급 도달 권장 조치 → "어떤 항목을 몇 점 올려야 등급 상승" 정량 제시
[ ] data/evaluation_history.jsonl append 권고 라인 출력

체크리스트 누락 항목 있으면 → 보고서 보류 + 보강 후 재제출.

================================================================
[최종 보고 양식 — 대표 직보]
================================================================

# 평가 보고서 — {args.target} / {args.id or '(N/A)'} / {{YYYY-MM-DD}}

## 1. 평가 결과
- 총점: **XX / 100**
- 등급: **{{S / A / B / C / D}}**
- 신뢰도: 정량 데이터 비율 {{XX}}% (측정 가능 항목 / 총 항목)

## 2. 차원별 점수 (측정 명령 + 산식 첨부)

### 차원 1: 코드 품질
| 항목 | 측정값 | 점수 | 산식 |
|---|---|---|---|
| AST 안전성 | Critical={{N}}/Warning={{N}} | XX/20 | 20 * (1 - W/5) |
| 정책 일관성 | {{N/10}} | XX/10 | (N/10) * 10 |
| 문서 위치 | 위반 {{N}}건 | XX/5 | 5 * (1 - N/3) |
| Smoke | {{N pass / M total}} | XX/10 | 10 * (N/M) |
| 임시 코드 | {{N}}건 | XX/5 | 5 * max(0, 1-(N-10)/40) |
**소계: XX/50**

### 차원 2: 자가 진화 성숙도
{{... 동일 양식}}
**소계: XX/30**

### 차원 3: 운영 안정성
{{... 동일 양식}}
**소계: XX/20**

## 3. 직전 평가 비교

| 차원 | 직전({{YYYY-MM-DD}}) | 현재 | 변화 |
|---|---|---|---|
| 코드 품질 | XX | XX | ↑/↓/→ |
| 자가 진화 | XX | XX | ↑/↓/→ |
| 운영 안정성 | XX | XX | ↑/↓/→ |
| **총점** | XX | XX | ±N |

## 4. 다음 등급 도달 정량 목표

현재 {{B 78점}} → 목표 {{A 85점}} 도달 위해:
- {{차원 1 코드 품질 +3점}}: AST Warning 5건 → 2건 감축 (Pitfall 6/8 추가 패턴 적용)
- {{차원 2 자가 진화 +2점}}: Pitfall 누적 7종 → 10종 (현재 진행 중)
- {{차원 3 운영 안정성 +2점}}: weekly summary 최근 7일내 생성

총 +7점으로 {{A 85점}} 진입.

## 5. 평가 신뢰도 / 한계
- 정량 데이터 비율: XX% (12개 측정 명령 중 N개 성공)
- 측정 실패 항목: {{...}}
- 향후 평가 정확도 개선 권고: {{...}}

## 6. 이력 누적
```jsonl
# data/evaluation_history.jsonl 에 append 권고:
{{"ts":"...","target":"{args.target}","id":"{args.id}","total":XX,"grade":"X","dimensions":{{"code":XX,"evol":XX,"ops":XX}}}}
```

================================================================
"""


def main() -> int:
    p = argparse.ArgumentParser(description="평가팀 sub-agent prompt 생성")
    p.add_argument("--target", required=True, help=f"평가 대상 유형 ({list(TARGETS.keys())})")
    p.add_argument("--id", help="대상 ID (예: STOCKBOT_V2, CRYPTOBOT). --target project 시 필수")
    args = p.parse_args()
    print(render(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
