#!/usr/bin/env python3
"""scripts/dispatch_to_lead.py — 총괄 → 팀장 sub-agent 호출 헬퍼

목적: 총괄(메인 클로드)이 sub-agent 호출 직전 6종 필수 명시 + cwd 검증 + 메모 로드 강제.

사용:
  python3 scripts/dispatch_to_lead.py --validate \\
    --project STOCKBOT_V2 \\
    --role 검수자 \\
    --task "스캔 도메인 최종 점검"

검증 통과 시 → 표준 prompt 템플릿 출력 (총괄이 그대로 sub-agent 에 전달).
검증 실패 시 → exit 1 + 누락 항목 보고.

참조: memory/feedback_chief_operating_charter.md 의무 2/자가 체크리스트
"""
import argparse
import sys
from pathlib import Path

PROJECTS = {
    "STOCKBOT_V2": {
        "cwd": "/Users/ljm/STOCKBOT_V2",
        "memory": "/Users/ljm/.claude/projects/-Users-ljm-STOCKBOT-V2/memory",
        "env_keys": ["REACTIVE_MODE", "AUTO_SELL_ENABLED", "STOCKBOT_AGGRESSIVE_MODE", "STOCKBOT_FULL_AUTO"],
    },
    "CRYPTOBOT": {
        "cwd": "/Users/ljm/CRYPTO_PROJECT",
        "memory": "/Users/ljm/.claude/projects/-Users-ljm-CRYPTO_PROJECT/memory",
        "env_keys": [],  # CRYPTOBOT 자체 env 정책 (현재 미정)
    },
}

ROLES = {"팀장", "코더", "검수자", "분석자", "통합"}


def validate(args) -> tuple[bool, list[str]]:
    errors = []
    if args.project not in PROJECTS:
        errors.append(f"--project 는 {list(PROJECTS.keys())} 중 하나여야 함 (받음: {args.project})")
    else:
        meta = PROJECTS[args.project]
        if not Path(meta["cwd"]).exists():
            errors.append(f"cwd 경로 없음: {meta['cwd']}")
        if not Path(meta["memory"]).exists():
            errors.append(f"memory 경로 없음: {meta['memory']}")
    if args.role not in ROLES:
        errors.append(f"--role 는 {ROLES} 중 하나여야 함 (받음: {args.role})")
    if not args.task or len(args.task.strip()) < 5:
        errors.append("--task 는 5자 이상 구체 명시 필요")
    return (len(errors) == 0, errors)


def render_template(args) -> str:
    meta = PROJECTS[args.project]
    env_hint = ", ".join(meta["env_keys"]) if meta["env_keys"] else "(프로젝트별 env 정책 별도 참조)"
    return f"""[프로젝트 컨텍스트] (의무 명시)
- 프로젝트: {args.project}
- cwd: {meta['cwd']}
- 역할: {args.role}
- 운영 모드: .env 핵심값 ({env_hint})
- Autonomy: L1 (현재 정확도 확인 필요)
- 회사 OS: v1.1.1

[메모 로드 의무]
- 프로젝트 메모: {meta['memory']}
- 우선 참조:
  - feedback_inspection_runtime_safety.md (Pitfall 1~10)
  - feedback_chief_operating_charter.md (다중 프로젝트 의무)
  - feedback_inspect_domain_standard.md (검수 시)
- 학습된 Pitfall 주의:
  - 6 (함수 내부 import shadowing)
  - 7 (자율 정정 회귀)
  - 8 (async race window: _running.add() before await)
  - 9 (데이터 계약 누락: scan 결과 price 필드)
  - 10 (as_completed timeout 부재)

[재지적 금지]
- 1~8차 + 스캔 최종 + 분석 최종 점검 종료 항목 (project_pending_review_items_*.md 참조)
- {args.skip_items or '(추가 항목 없음)'}

[L 범위]
- L1/L2 자동 적용 (코드 fix / 메모 갱신 / 위치 정정 / 회귀 검증 포함)
- L3 사용자 결정 필수 (정책 변경 / 큰 리팩터 / 회사 OS 표준 영향)
- L4 절대 금지 (실거래 / kill 해제 / .env 운영 변경)

[작업 내용]
{args.task}

[보고 양식]
- 변경 파일 + 라인 (BEFORE/AFTER 짧게)
- 회귀 검증 결과 (verify_all --strict 또는 관련 pytest)
- 의도적 skip 항목 + 이유
- L 범위 판단 자가 평가
"""


def main() -> int:
    p = argparse.ArgumentParser(description="총괄 → 팀장 sub-agent 호출 표준 prompt 생성")
    p.add_argument("--project", required=True, help="STOCKBOT_V2 / CRYPTOBOT")
    p.add_argument("--role", required=True, help="팀장 / 코더 / 검수자 / 분석자 / 통합")
    p.add_argument("--task", required=True, help="작업 내용 (5자 이상)")
    p.add_argument("--skip-items", help="재지적 금지 추가 항목 (옵션)")
    p.add_argument("--validate", action="store_true", help="검증만 수행 (prompt 출력 안 함)")
    args = p.parse_args()

    ok, errors = validate(args)
    if not ok:
        print("❌ 검증 실패:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        print("\n총괄 의무 위반: feedback_chief_operating_charter.md §의무 2 참조", file=sys.stderr)
        return 1

    if args.validate:
        print(f"✅ 검증 통과: {args.project} / {args.role} / task={args.task[:40]}...")
        return 0

    print(render_template(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
