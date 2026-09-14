#!/usr/bin/env python3
"""Static safety invariant checks for execution-sensitive CRYPTO_PROJECT changes."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._console import configure_utf8_console

# V3 live tree (2026-07-20): the V2 `trade/`/`engine/` trees were purged (commit 5dbc104).
# Live execution-sensitive code now lives ONLY under 00_auto_trade/src/auto_trade/**.
V3_TREE = "00_auto_trade/src/auto_trade"
# Prefixes whose files are execution-sensitive (order/qty/price/risk math). A mainnet
# *base* host in these paths is an error (only the public-data endpoints.py declaration is
# allowlisted via _is_allowed_public_market_data_declaration).
# R1 (2026-09-14) renamed execute/->execution/ and manage/->position/. Both spellings stay
# listed: the old directories keep a re-export shim for one release, and a branch or patch
# that still carries the old path must not slip past the execution-sensitive scan.
V3_EXECUTION_PREFIXES = (
    "00_auto_trade/src/auto_trade/execution/",
    "00_auto_trade/src/auto_trade/execute/",
    "00_auto_trade/src/auto_trade/risk/",
)
# Paths where generic round() on an order value is worth a warning (execution + risk + the
# LLM management proposal that clamps stops/tps).
V3_ORDER_VALUE_PREFIXES = V3_EXECUTION_PREFIXES + (
    "00_auto_trade/src/auto_trade/position/",
    "00_auto_trade/src/auto_trade/manage/",
)
# LLM proposal surface — verify actions parse through an explicit enum/schema.
V3_LLM_PREFIXES = (
    "00_auto_trade/src/auto_trade/position/",
    "00_auto_trade/src/auto_trade/manage/",
)

DEFAULT_TARGETS = [
    # config/settings.py is a V2-era config still imported by the V3 app (app/types.py);
    # kept in scope so the mainnet-leak scan never loses that surface.
    "config/settings.py",
    # Whole V3 live tree: real-money leak scan (mainnet order endpoint / --live flag / bare
    # mainnet host in strict execution paths). The public market-data base URL in
    # infra/endpoints.py is the only allowlisted mainnet host.
    V3_TREE,
]

# R0-④ (2026-06-10): orphan env-key lint. Catches the "기록=완료 / 코드=부재" failure
# mode — a CRYPTO_* key present in .env that no code path reads (feature claimed done
# but consumer never landed/merged). Reported as a WARNING (env keys may be staged
# ahead of code or rollback-only), not an error.
ENV_FILE_DEFAULT = ".env"
# Directories whose .py files count as "consumers". Excludes tests/project_brain/pipeline
# (fixtures/docs, not runtime consumers) and build/vcs dirs.
ENV_CONSUMER_EXCLUDE = ("/tests/", "/project_brain/", "/pipeline/", "/__pycache__/", "/.git/", "/.codex/")
_ENV_KEY_LINE_RE = re.compile(r"^(CRYPTO_[A-Z0-9_]+)=")
_ENV_LITERAL_USE_RE = re.compile(r"""["'](CRYPTO_[A-Z0-9_]+)["']""")
# Dynamic key construction, e.g. f"CRYPTO_ATS_CAP_{engine}" -> prefix "CRYPTO_ATS_CAP_".
_ENV_DYN_PREFIX_RE = re.compile(r"""f["'](CRYPTO_[A-Z0-9_]*?)\{""")


@dataclass(frozen=True)
class Issue:
    file: str
    line: int
    severity: str
    rule_id: str
    message: str
    excerpt: str

    def as_dict(self) -> Dict[str, object]:
        return {
            "file": self.file,
            "line": self.line,
            "severity": self.severity,
            "rule_id": self.rule_id,
            "message": self.message,
            "excerpt": self.excerpt,
        }


FORBIDDEN_EXECUTION_HOSTS = (
    "https://fapi.binance.com",
    "https://api.binance.com",
    "fapi.binance.com/fapi/v1/order",
    "api.binance.com/api/v3/order",
)
LIVE_FLAG_RE = re.compile(
    r"--live(?!-data)\b|LIVE_TRADING|REAL_TRADING|PROD_EXECUTION|MAINNET_EXECUTION|"
    r"mode\s*=\s*[\"'](live|real|prod|mainnet)[\"']",
    re.IGNORECASE,
)
ROUND_ORDER_RE = re.compile(
    r"round\(\s*(qty|quantity|price|stop|stop_loss|take_profit|tp|sl)\b",
    re.IGNORECASE,
)
LLM_FREEFORM_ACTION_RE = re.compile(
    r"response\s*\[\s*[\"']action[\"']\s*\]|response\.get\(\s*[\"']action[\"']",
    re.IGNORECASE,
)
PUBLIC_DATA_DECLARATION_RE = re.compile(
    r'^\s*BINANCE_PUBLIC_USDM_REST_URL\s*=\s*["\']https://fapi\.binance\.com["\']\s*$'
)


def iter_python_files(paths: Iterable[str], root: Path = ROOT) -> List[Path]:
    files: List[Path] = []
    for raw in paths:
        path = Path(raw)
        full = path if path.is_absolute() else root / path
        if full.is_dir():
            files.extend(sorted(p for p in full.rglob("*.py") if "__pycache__" not in str(p)))
        elif full.is_file():
            files.append(full)
        else:
            files.append(full)
    return files


def _rel(path: Path, root: Path = ROOT) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _is_strict_execution_path(rel_path: str) -> bool:
    # V3 (2026-07-20): strict = the V3 execute/risk trees + the still-imported V2-era config.
    # A bare mainnet base host in these paths is an error (endpoints.py public-data URL is
    # separately allowlisted).
    return rel_path == "config/settings.py" or rel_path.startswith(V3_EXECUTION_PREFIXES)


def _is_allowed_public_market_data_declaration(rel_path: str, line: str) -> bool:
    return (
        rel_path in (
            "00_auto_trade/src/auto_trade/storage/endpoints.py",
            "00_auto_trade/src/auto_trade/infra/endpoints.py",  # R1 이전 경로
        )
        and PUBLIC_DATA_DECLARATION_RE.fullmatch(line) is not None
    )


def scan_file(path: Path, root: Path = ROOT) -> List[Issue]:
    rel_path = _rel(path, root)
    if rel_path == "scripts/diagnostics/safety_invariant_check.py":
        return []
    if not path.exists():
        return [
            Issue(
                rel_path,
                0,
                "error",
                "missing_target",
                "Safety check target does not exist.",
                "",
            )
        ]
    text = path.read_text(encoding="utf-8")
    issues: List[Issue] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if any(host in line for host in FORBIDDEN_EXECUTION_HOSTS) and not (
            _is_allowed_public_market_data_declaration(rel_path, line)
        ):
            severity = "error" if _is_strict_execution_path(rel_path) else "warning"
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    severity,
                    "forbidden_execution_endpoint",
                    "Mainnet/order endpoint string appears in execution-sensitive code.",
                    stripped,
                )
            )
        if LIVE_FLAG_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "error",
                    "live_execution_flag",
                    "Live/mainnet/prod execution flags are forbidden.",
                    stripped,
                )
            )
        if rel_path.startswith(V3_ORDER_VALUE_PREFIXES) and ROUND_ORDER_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "warning",
                    "generic_round_order_value",
                    "Avoid generic round() for order quantity/price/TP/SL unless an exchange precision utility requires it.",
                    stripped,
                )
            )
        if rel_path.startswith(V3_LLM_PREFIXES) and LLM_FREEFORM_ACTION_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "warning",
                    "llm_freeform_action_hint",
                    "Verify LLM actions are parsed through an explicit enum/schema.",
                    stripped,
                )
            )
    return issues


def scan_paths(paths: Iterable[str], root: Path = ROOT) -> List[Dict[str, object]]:
    issues: List[Issue] = []
    for path in iter_python_files(paths, root):
        issues.extend(scan_file(path, root))
    return [issue.as_dict() for issue in issues]


def collect_env_key_usage(root: Path = ROOT) -> tuple[set, set]:
    """Return (literal_keys, dynamic_prefixes) read by runtime .py code."""
    literal: set = set()
    dyn_prefixes: set = set()
    for path in root.rglob("*.py"):
        posix = "/" + path.as_posix().split(root.as_posix() + "/", 1)[-1]
        if any(x in posix for x in ENV_CONSUMER_EXCLUDE):
            continue
        if path.resolve() == Path(__file__).resolve():
            continue  # this checker's own regexes are not consumers
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        literal.update(_ENV_LITERAL_USE_RE.findall(text))
        dyn_prefixes.update(p for p in _ENV_DYN_PREFIX_RE.findall(text) if p)
    return literal, dyn_prefixes


def scan_orphan_env_keys(env_file: str = ENV_FILE_DEFAULT, root: Path = ROOT) -> List[Issue]:
    """Flag CRYPTO_* keys declared in env_file that no runtime code path reads.

    Missing env file is not an error (CI/clean checkouts have no .env) -> returns [].
    """
    env_path = Path(env_file)
    if not env_path.is_absolute():
        env_path = root / env_path
    if not env_path.exists():
        return []
    literal, dyn_prefixes = collect_env_key_usage(root)
    issues: List[Issue] = []
    seen: set = set()
    for line_no, line in enumerate(env_path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
        m = _ENV_KEY_LINE_RE.match(line)
        if not m:
            continue
        key = m.group(1)
        if key in seen:
            continue
        seen.add(key)
        if key in literal:
            continue
        if any(key.startswith(pref) for pref in dyn_prefixes):
            continue
        issues.append(
            Issue(
                env_path.name,
                line_no,
                "warning",
                "orphan_env_key",
                f"{key} is set in .env but no runtime code path reads it "
                "(feature flag without a consumer — verify the code landed, "
                "or remove the stale key).",
                line.strip(),
            )
        )
    return issues


def format_text(issues: Sequence[Dict[str, object]]) -> str:
    errors = [issue for issue in issues if issue["severity"] == "error"]
    warnings = [issue for issue in issues if issue["severity"] == "warning"]
    if not issues:
        return "safety invariant check: PASS"
    header = f"safety invariant check: {'FAIL' if errors else 'WARNING'} ({len(errors)} errors, {len(warnings)} warnings)"
    lines = [header]
    for issue in issues:
        lines.append(
            "{file}:{line} [{severity}] {rule_id} - {message}\n  {excerpt}".format(
                **issue
            )
        )
    return "\n".join(lines)


# 정책3 기계화 (2026-07-02 · V3 재배선 2026-07-20): kill 게이트가 진입/청산 경로에서 구조적으로
# 배선 해제되면 error. V3는 durable authority 모델 — KillPolicy/KillProducer가 진입 권한(kill_entries)을
# 소유하고, run_kill_producers 가 매 tick 적용, 진입은 risk 엔진 + effect_store claim/fill CAS 두 지점에서
# kill_entries 를 읽어 차단, 청산 axis 는 manual FULL-EXIT(MANUAL_KILL_REASON_PREFIX)로 배선된다.
# 의미적 약화(예: 무조건 False 반환)는 정적으로 못 잡는다 — review_stack 검수 도메인.
KILL_SWITCH_GATE_ANCHORS = (
    # Durable kill policy + producer (owns entry authority) — infra/kill.py.
    ("00_auto_trade/src/auto_trade/storage/kill.py", "class KillPolicy"),
    ("00_auto_trade/src/auto_trade/storage/kill.py", "def run_kill_producers"),
    ("00_auto_trade/src/auto_trade/storage/kill.py", "def trip_manual"),
    # Producers applied every kill tick.
    ("00_auto_trade/src/auto_trade/app/ticks.py", "run_kill_producers"),
    # Entry gate: risk engine + durable claim/fill CAS both read kill_entries.
    ("00_auto_trade/src/auto_trade/risk/engine.py", "kill_entries"),
    ("00_auto_trade/src/auto_trade/storage/effect_store.py", "authority.kill_entries"),
    # Exit-demand kill axis (which reasons FULL-EXIT) — the policy SSOT and its consumer. The
    # allowlist moved into infra/kill.py on 2026-07-27 so that "어느 사유가 청산하나" sits beside
    # "그 사유가 어떻게 풀리나" (release_prefix / OPERATOR_CLEARABLE_METRIC_PREFIXES / clear_manual);
    # both anchors are checked so neither the SSOT nor its manage-lane wiring can vanish silently.
    ("00_auto_trade/src/auto_trade/storage/kill.py", "DEFAULT_EXIT_FLATTEN_PREFIXES"),
    ("00_auto_trade/src/auto_trade/app/manage_execution.py", "DEFAULT_EXIT_FLATTEN_PREFIXES"),
)


def scan_kill_switch_wiring(root: Path = ROOT) -> List[Issue]:
    """Fail if the kill-switch gate is structurally unwired from the order/exit path."""
    issues: List[Issue] = []
    for rel, anchor in KILL_SWITCH_GATE_ANCHORS:
        path = root / rel
        if not path.exists():
            issues.append(
                Issue(rel, 0, "error", "kill_switch_gate_unwired",
                      f"{rel} is missing — kill-switch gate file removed (policy 3: bypass forbidden).", "")
            )
            continue
        if anchor not in path.read_text(encoding="utf-8", errors="ignore"):
            issues.append(
                Issue(rel, 0, "error", "kill_switch_gate_unwired",
                      f"anchor '{anchor}' missing from {rel} — kill-switch gate unwired "
                      "(policy 3: bypass forbidden).", "")
            )
    return issues


def run_self_test() -> int:
    bad_path = Path("00_auto_trade/src/auto_trade/execution/adapter.py")
    bad = (
        'BASE = "https://fapi.binance.com"\n'
        'parser.add_argument("--live")\n'
        'quantity = round(quantity, 3)\n'
    )
    issues = []
    for line_no, line in enumerate(bad.splitlines(), start=1):
        for issue in scan_text_line(bad_path, line_no, line):
            issues.append(issue)
    rule_ids = {issue.rule_id for issue in issues}
    expected = {"forbidden_execution_endpoint", "live_execution_flag", "generic_round_order_value"}
    if not expected.issubset(rule_ids):
        print("safety invariant check self-test: FAIL")
        print("missing:", ", ".join(sorted(expected - rule_ids)))
        return 1
    print("safety invariant check self-test: PASS")
    return 0


def scan_text_line(path: Path, line_no: int, line: str) -> List[Issue]:
    rel_path = path.as_posix()
    stripped = line.strip()
    issues: List[Issue] = []
    if any(host in line for host in FORBIDDEN_EXECUTION_HOSTS) and not (
        _is_allowed_public_market_data_declaration(rel_path, line)
    ):
        severity = "error" if _is_strict_execution_path(rel_path) else "warning"
        issues.append(
            Issue(
                rel_path,
                line_no,
                severity,
                "forbidden_execution_endpoint",
                "Mainnet/order endpoint string appears in execution-sensitive code.",
                stripped,
            )
        )
    if LIVE_FLAG_RE.search(line):
        issues.append(
            Issue(
                rel_path,
                line_no,
                "error",
                "live_execution_flag",
                "Live/mainnet/prod execution flags are forbidden.",
                stripped,
            )
        )
    if rel_path.startswith(V3_ORDER_VALUE_PREFIXES) and ROUND_ORDER_RE.search(line):
        issues.append(
            Issue(
                rel_path,
                line_no,
                "warning",
                "generic_round_order_value",
                "Avoid generic round() for order quantity/price/TP/SL unless an exchange precision utility requires it.",
                stripped,
            )
        )
    return issues


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check execution-sensitive safety invariants")
    parser.add_argument("--paths", nargs="*", help="Files or directories to scan")
    parser.add_argument("--json", action="store_true", help="Emit JSON issue list")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-test")
    parser.add_argument("--strict-warnings", action="store_true", help="Exit nonzero on warnings too")
    parser.add_argument("--env-file", default=ENV_FILE_DEFAULT, help="Path to .env for orphan env-key lint (default .env)")
    parser.add_argument("--skip-env-keys", action="store_true", help="Skip the orphan env-key lint")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    if args.self_test:
        return run_self_test()
    paths = args.paths if args.paths else DEFAULT_TARGETS
    issues = scan_paths(paths)
    if not args.skip_env_keys:
        issues.extend(issue.as_dict() for issue in scan_orphan_env_keys(args.env_file))
    issues.extend(issue.as_dict() for issue in scan_kill_switch_wiring())
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    else:
        print(format_text(issues))
    has_error = any(issue["severity"] == "error" for issue in issues)
    has_warning = any(issue["severity"] == "warning" for issue in issues)
    return 1 if has_error or (args.strict_warnings and has_warning) else 0


if __name__ == "__main__":
    raise SystemExit(main())
