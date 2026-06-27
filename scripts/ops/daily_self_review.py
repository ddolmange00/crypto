#!/usr/bin/env python3
"""scripts/daily_self_review.py — 일일 자가검토 CLI.

⭐ 2026-05-27 신규.

## 사용법
    # 어제 (KST) 기준 콘솔 출력
    python3 scripts/daily_self_review.py

    # 특정 날짜
    python3 scripts/daily_self_review.py --date 2026-05-27

    # JSON
    python3 scripts/daily_self_review.py --date 2026-05-27 --json

    # Markdown (콘솔)
    python3 scripts/daily_self_review.py --markdown

    # reports/daily_review/YYYY-MM-DD.{json,md} 저장
    python3 scripts/daily_self_review.py --save-report

    # 개선 제안만 stdout 으로
    python3 scripts/daily_self_review.py --propose

    # LLM pairwise 복기 추가 (engine.learn.review.llm_trade_reviewer)
    python3 scripts/daily_self_review.py --llm

## 원칙
- read-only — 데이터 소스 절대 수정 X
- 자동 REGISTRY 쓰기 X — 출력만 (주인님 수동 검토 후 등재)
- LLM 호출은 --llm 명시 시에만
- Telegram 발송은 --telegram 명시 시에만 (default OFF)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

# CRYPTO_PROJECT 루트를 sys.path 에 추가 (스크립트 단독 실행 호환)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from engine.learn.review.daily_self_review import DailyReport, generate_daily_report
from engine.learn.review.improvement_proposer import (
    format_for_markdown,
    format_for_registry,
    format_for_telegram,
    propose_improvements,
)
from engine.time_utils import now_kst

_REPORTS_DIR = _PROJECT_ROOT / "reports" / "daily_review"


def _yesterday_kst() -> str:
    return (now_kst().date() - timedelta(days=1)).isoformat()


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="일일 자가검토 (CRYPTO_PROJECT)")
    p.add_argument("--date", default=None, help="YYYY-MM-DD KST. 미지정 시 어제.")
    p.add_argument("--json", action="store_true", help="JSON 출력")
    p.add_argument("--markdown", action="store_true", help="Markdown 출력")
    p.add_argument("--propose", action="store_true", help="개선 제안만 출력")
    p.add_argument("--registry-format", action="store_true", help="REGISTRY 등재용 포맷 출력")
    p.add_argument(
        "--save-report",
        action="store_true",
        help="reports/daily_review/YYYY-MM-DD.{json,md} 저장",
    )
    p.add_argument(
        "--llm",
        action="store_true",
        help="LLM pairwise 복기 (engine.learn.review.llm_trade_reviewer.review_batch). 기본 OFF",
    )
    p.add_argument(
        "--llm-limit",
        type=int,
        default=20,
        help="--llm 시 복기 대상 pair 수 (default 20)",
    )
    p.add_argument(
        "--telegram",
        action="store_true",
        help="Telegram 발송 (env TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 필요). 기본 OFF",
    )
    return p.parse_args()


def _run_llm_review(limit: int) -> dict:
    """선택: LLM pairwise 복기."""
    try:
        from engine.learn.review.llm_trade_reviewer import review_batch
        return review_batch(limit=limit, skip_existing=True)
    except Exception as exc:  # pragma: no cover — LLM 의존성 없을 때 가용
        return {"error": f"llm_trade_reviewer 호출 실패: {exc}"}


def _send_telegram(message: str) -> dict:
    """선택: Telegram 발송. 실패해도 silent."""
    import os
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return {"sent": False, "reason": "no token/chat_id"}
    try:
        import urllib.request
        import urllib.parse
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        data = urllib.parse.urlencode(
            {"chat_id": chat_id, "text": message[:4000]}
        ).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"sent": True, "status": resp.status}
    except Exception as exc:  # pragma: no cover
        return {"sent": False, "reason": str(exc)}


def _save_report(report: DailyReport, improvements: list, target: str) -> dict:
    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = _REPORTS_DIR / f"{target}.json"
    md_path = _REPORTS_DIR / f"{target}.md"
    payload = {
        "report": report.to_dict(),
        "improvements": [
            {
                "category": i.category,
                "title": i.title,
                "rationale": i.rationale,
                "direction": i.direction,
                "expected_effect": i.expected_effect,
                "phase": i.phase,
                "priority": i.priority,
                "evidence": i.evidence,
            }
            for i in improvements
        ],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_for_markdown(report, improvements), encoding="utf-8")
    return {"json": str(json_path), "md": str(md_path)}


def main() -> int:
    args = _parse_args()
    target = args.date or _yesterday_kst()

    report = generate_daily_report(target_date=target)
    improvements = propose_improvements(report)

    llm_result = None
    if args.llm:
        llm_result = _run_llm_review(args.llm_limit)

    saved = None
    if args.save_report:
        saved = _save_report(report, improvements, target)

    if args.json:
        out = {
            "report": report.to_dict(),
            "improvements": [
                {
                    "category": i.category,
                    "title": i.title,
                    "phase": i.phase,
                    "priority": i.priority,
                    "rationale": i.rationale,
                    "direction": i.direction,
                    "expected_effect": i.expected_effect,
                    "evidence": i.evidence,
                }
                for i in improvements
            ],
        }
        if llm_result is not None:
            out["llm_review"] = llm_result
        if saved is not None:
            out["saved"] = saved
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    elif args.markdown:
        print(format_for_markdown(report, improvements))
    elif args.propose:
        if not improvements:
            print(f"# {target} 자가검토 — 신규 제안 없음")
        else:
            print(format_for_registry(improvements, target))
    elif args.registry_format:
        print(format_for_registry(improvements, target))
    else:
        # default: 콘솔 요약 (Telegram 포맷)
        print(format_for_telegram(report, improvements))

    if args.telegram:
        msg = format_for_telegram(report, improvements)
        send_result = _send_telegram(msg)
        print(f"\n[telegram] {send_result}", file=sys.stderr)

    if saved:
        print(f"\n[saved] {saved}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
