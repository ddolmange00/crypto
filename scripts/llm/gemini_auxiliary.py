#!/usr/bin/env python3
"""Run Gemini as a sanitized auxiliary researcher/blog helper.

This script is intentionally disconnected from broker, risk, order, and
ActionExecutor paths. It never creates Phase 3 action evidence.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.learn.ai_native.llm_client import (  # noqa: E402
    LLMProvider,
    ModelRole,
    generate_json_with_provider,
    is_gemini_configured,
)


ROLE_CONFIG = {
    "research": {
        "model_role": ModelRole.RESEARCH,
        "required_keys": ("summary", "ideas", "safety_checks", "deferred_items"),
        "instruction": """You are a CRYPTO_PROJECT auxiliary Researcher.
Return strict JSON with:
- summary: concise source-grounded summary
- ideas: array of concrete ideas with evidence and suggested phase
- safety_checks: array of secret/trading/mainnet/privacy risks checked
- deferred_items: array of out-of-scope follow-ups
Do not include API keys, account identifiers, private tokens, or raw secrets.""",
    },
    "blog": {
        "model_role": ModelRole.BLOG,
        "required_keys": ("draft_markdown", "safety_checks", "media_ideas"),
        "instruction": """You are a CRYPTO_PROJECT auxiliary Blog Writer.
Return strict JSON with:
- draft_markdown: publication-ready Korean Markdown draft
- safety_checks: array confirming no investment advice, no live/mainnet claims, no secrets
- media_ideas: array of diagrams/screenshots/charts that support verified content
Do not include API keys, account identifiers, private tokens, or raw secrets.""",
    },
}


def _read_prompt(path: Optional[str]) -> str:
    if path:
        return Path(path).read_text(encoding="utf-8")
    if sys.stdin.isatty():
        return ""
    return sys.stdin.read()


def build_aux_prompt(role: str, source_text: str) -> str:
    cfg = ROLE_CONFIG[role]
    return (
        cfg["instruction"]
        + "\n\nSOURCE MATERIAL OR TASK:\n"
        + source_text.strip()
        + "\n\nReturn only one JSON object. If the input contains secrets or API keys, "
        + "redact them and mention that redaction in safety_checks."
    )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Gemini auxiliary research/blog helper. External API call requires --allow-external."
    )
    parser.add_argument("--role", choices=sorted(ROLE_CONFIG), required=True)
    parser.add_argument("--prompt-file", help="Input prompt/source file. Defaults to stdin.")
    parser.add_argument("--out", help="Optional JSON output path")
    parser.add_argument("--timeout-sec", type=float, default=60.0)
    parser.add_argument("--num-predict", type=int, default=2048)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument(
        "--allow-external",
        action="store_true",
        help="Required acknowledgement that sanitized content may be sent to Gemini.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if not args.allow_external:
        print(
            "Refusing to call Gemini without --allow-external. "
            "Sanitize secrets, keys, account identifiers, and private logs first.",
            file=sys.stderr,
        )
        return 2
    if not is_gemini_configured():
        print("GEMINI_API_KEY or GOOGLE_API_KEY is not configured.", file=sys.stderr)
        return 2

    source_text = _read_prompt(args.prompt_file)
    if not source_text.strip():
        print("No prompt/source text provided.", file=sys.stderr)
        return 2

    cfg = ROLE_CONFIG[args.role]
    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI,
        cfg["model_role"],
        build_aux_prompt(args.role, source_text),
        timeout_s=args.timeout_sec,
        num_predict=args.num_predict,
        temperature=args.temperature,
        required_keys=cfg["required_keys"],
    )
    output = {
        "ok": parsed is not None,
        "role": args.role,
        "meta": meta,
        "result": parsed,
    }
    text = json.dumps(output, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0 if parsed is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
