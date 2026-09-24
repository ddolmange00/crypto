#!/usr/bin/env python3
"""C10-01 Arm A baseline seal (PLAN I20 C10-01; ARCHITECTURE.md §3-2 row x · §3-6 · §3-9 LG0).

Window [2026-09-18T08:07:00Z, 2026-09-22T22:40:29Z). For each of the five Arm A stores and every table
(windowed tables and full copies are declared in BASELINE; an undeclared or missing table stops the run):
  1. crypto_etl.legacy_export.create_legacy_export → data/archive/_legacy_staging/evidence/<job_id>/part-*.arrows
  2. crypto-runtime archive seal --store x --partition arm_a_baseline_20260918T0807Z/<store>/<table> --src <parts> --schema-version <export schema_version>
  3. seal logical_hash = export logical_hash, seal rows = export rows (otherwise stop)
  4. crypto-runtime archive verify --store x --job <job_id> → rows_equal=true logical_hash_equal=true sha256_equal=true
Rows and key min/max of every export are compared with a read-only plan taken before the run. Both
select rows with the same window predicate (legacy_export._build_where), so the comparison proves
snapshot stability and scan completeness (other query paths: COUNT and ORDER BY … LIMIT 1 against
the ordered export scan), not the predicate itself. Sources are only read (immutable=1, or a mode=ro
read snapshot when the WAL has content); writes go to data/archive (staging, SOR_PERMANENT copies,
_manifest, retention_log) and to the report. Staging .arrows are left for `crypto-runtime maintain --once`.

  uv run --project python python scripts/ops/arm_a_baseline_seal.py --dry-run       # plan + preflight, writes nothing
  uv run --project python python scripts/ops/arm_a_baseline_seal.py                 # export · seal · verify · report
  uv run --project python python scripts/ops/arm_a_baseline_seal.py --report-only   # report from the existing export
                                                                                    # manifests + archive manifest + archive verify
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crypto_etl import legacy_export as le

logger = logging.getLogger("arm_a_baseline_seal")

ROOT = Path(__file__).resolve().parents[2]
STORE_DIR = ROOT / "data" / "auto_trade_runtime"
ARCHIVE_ROOT = ROOT / "data" / "archive"
STAGING_DIR = ARCHIVE_ROOT / "_legacy_staging" / "evidence"
POLICY = ROOT / "config" / "v3" / "storage_policy.toml"
REPORT = ROOT / "pipeline" / "results" / "session_20260924_arm_a_baseline_seal.md"
RUNTIME = ROOT / "rust" / "target" / "release" / "crypto-runtime.exe"
STORE_ID = "x"
T0, T1 = "2026-09-18T08:07:00Z", "2026-09-22T22:40:29Z"
PARTITION_ROOT = "arm_a_baseline_20260918T0807Z"
VERIFY_OK = "rows_equal=true logical_hash_equal=true sha256_equal=true"
RUNTIME_TIMEOUT_S = 7_200  # unverified initial: one seal of the largest table stays far below this

NO_TIME = le.FULL_TABLE_REASON
STATE_TIME = "state table: its time columns are state fields, not write times"
APPEND_NO_TIME = "append table without time column"
SQLITE_COUNTERS = "SQLite AUTOINCREMENT counters"
S, US, ISO = "s", "us", "iso"
# Time kind of a window column (what "in the window" means for that table):
RECORD = "기록 시각"  # the row's write/commit/creation time
EVENT = "사건 시각"  # time of the observed event; may lie before the write (gap back-fill stamps fills hours back)
AVAILABLE = "가용 시각"  # when the fact became known (fold time)

# table → (window column, unit, time kind) or the reason of a full copy. Evidence for the kinds:
# calibration_observations.observed_at = event time back-filled by the shadow gap back-fill
# (00_auto_trade/src/auto_trade/research/learn/calibration.py:747-753); calibration_monotonicity.observed_at =
# "when it was recorded" (calibration.py:1015-1016); binding_telemetry / shadow_account_fills / manage_decisions
# observed_at = the observation time handed in by the caller, written beside a separate available_at
# (storage/effect_store.py:9130-9139, :10518-10545; storage/decision_journal.py:773-782).
# effect_outbox.claimed_at and shadow_funding_coverage_v1.updated_at are update-in-place state fields → full copies.
BASELINE: dict[str, dict[str, tuple[str, str, str] | str]] = {
    "runtime": {
        "authority_versions": STATE_TIME,
        "binding_telemetry": ("observed_at", ISO, EVENT),
        "binding_telemetry_effects": NO_TIME,
        "campaign_add_dispositions_v1": ("written_at", S, RECORD),
        "campaign_cash_events_v1": ("written_at", S, RECORD),
        "campaign_episode_archives_v1": ("written_at", S, RECORD),
        "campaign_lifecycle_observations_v1": ("written_at", S, RECORD),
        "campaign_management_decisions_v1": ("written_at", S, RECORD),
        "campaign_order_bindings_v1": ("written_at", S, RECORD),
        "campaign_order_costs_v1": ("written_at", S, RECORD),
        "campaign_root_successions_v1": ("written_at", S, RECORD),
        "campaign_scenario_aliases_v1": ("written_at", S, RECORD),
        "capture_receipts": ("committed_at", S, RECORD),
        "effect_approvals": NO_TIME,
        "effect_outbox": STATE_TIME,
        "effect_transitions_v1": ("written_at", S, RECORD),
        "entry_declaration_withdrawals": ("recorded_at_us", US, RECORD),
        "entry_evidence": ("recorded_at_us", US, RECORD),
        "execution_events": APPEND_NO_TIME,
        "execution_order_facts": STATE_TIME,
        "execution_projections": STATE_TIME,
        "exposure_book_versions_v1": NO_TIME,
        "exposure_legacy_parents_v1": ("observed_at", S, EVENT),
        "exposure_order_bindings_v1": NO_TIME,
        "exposure_targets_v1": ("written_at", S, RECORD),
        "hypothesis_sets": ("written_at_us", US, RECORD),
        "intents": ("created_at", ISO, RECORD),
        "inventory_layers_v1": ("written_at", S, RECORD),
        "layer_close_selections_v1": ("written_at", S, RECORD),
        "layer_fill_attributions_v1": ("written_at", S, RECORD),
        "ownership_leases": STATE_TIME,
        "passive_conflict_resolution_outcomes": ("applied_at", ISO, RECORD),
        "passive_conflict_resolution_requests": ("requested_at", ISO, RECORD),
        "passive_measurement_enrollments_v1": ("written_at", S, RECORD),
        "passive_order_projections": STATE_TIME,
        "position_cash_observations_v1": ("written_at", S, RECORD),
        "position_signal_arrivals": ("observed_at", S, EVENT),
        "post_risk_dispositions": ("available_at", ISO, AVAILABLE),
        "protective_eval_watermarks": STATE_TIME,
        "risk_reservations": STATE_TIME,
        "scenario_candidate_receipts_v1": ("written_at", S, RECORD),
        "scenario_leg_runtime_receipts_v1": ("written_at_us", US, RECORD),
        "scenario_legs": NO_TIME,
        "scenarios": ("created_at", ISO, RECORD),
        "shadow_account_fills": ("observed_at", ISO, EVENT),
        "shadow_account_positions": STATE_TIME,
        "shadow_account_state": STATE_TIME,
        "shadow_fill_economics_revisions_v1": ("written_at", ISO, RECORD),
        "shadow_funding_accrual": STATE_TIME,
        "shadow_funding_coverage_v1": STATE_TIME,
        "shadow_funding_settlements": ("written_at", ISO, RECORD),
        "sqlite_sequence": SQLITE_COUNTERS,
        "trade_campaigns_v1": ("written_at", S, RECORD),
        "visibility_clocks_v1": STATE_TIME,
    },
    "scan_dispositions": {
        "capture_receipts": ("committed_at", S, RECORD),
        "scan_dispositions": ("first_observed_at", S, EVENT),
        "sqlite_sequence": SQLITE_COUNTERS,
    },
    "watch_dispositions": {
        "watch_dispositions": ("bucket_start", S, EVENT),
    },
    "calibration": {
        "calibration_admissions_v1": ("written_at", ISO, RECORD),
        "calibration_code_migrations_v1": ("migrated_at", ISO, RECORD),
        "calibration_metadata": NO_TIME,
        "calibration_monotonicity": ("observed_at", ISO, RECORD),
        "calibration_observation_supplements_v1": ("written_at", ISO, RECORD),
        "calibration_observations": ("observed_at", ISO, EVENT),
        "calibration_outcome_revisions_v2": ("written_at", ISO, RECORD),
        "calibration_transitions": ("observed_at", ISO, RECORD),
        "capture_receipts": ("committed_at", S, RECORD),
        "sqlite_sequence": SQLITE_COUNTERS,
    },
    "learning": {
        "capture_receipts": ("committed_at", S, RECORD),
        "cash_capture_ledger_deliveries_v2": NO_TIME,
        "cash_capture_supplements_v2": ("recorded_at", S, RECORD),
        "counterfactual_outcomes_v1": ("written_at", ISO, RECORD),
        "decision_context_blobs": APPEND_NO_TIME,
        "decision_contexts": ("available_at", ISO, AVAILABLE),
        "evidence_events": APPEND_NO_TIME,
        "exit_reviews": ("reviewed_at", ISO, RECORD),
        "graduation_proposals": ("recorded_at", ISO, RECORD),
        "manage_decisions": ("observed_at", ISO, EVENT),
        "manage_decisions_seq": APPEND_NO_TIME,
        "management_coefficients": ("available_at", ISO, AVAILABLE),
        "position_excursions": ("available_at", ISO, AVAILABLE),
        "sqlite_sequence": SQLITE_COUNTERS,
    },
}


class BaselineSealError(Exception):
    """A check of the baseline seal failed; the run stops and the report records it."""


def build_windows(store: str) -> dict[str, le.TimeWindow | None]:
    return {table: le.build_time_window(spec[0], spec[1], T0, T1) if isinstance(spec, tuple) else None for table, spec in BASELINE[store].items()}


def describe_selection(spec: tuple[str, str, str] | str) -> str:
    return f"{spec[0]} ({spec[1]}, {spec[2]})" if isinstance(spec, tuple) else f"full copy: {spec}"


def read_store_plan(store: str) -> dict[str, Any]:
    """Read-only plan of every declared table (one read snapshot); stops on undeclared/missing tables,
    plan errors, inconsistent tables or a source that changed during the plan."""
    windows = build_windows(store)
    plan = le.estimate_legacy_export(STORE_DIR / f"{store}.sqlite3", list(windows), table_windows=windows)
    in_source = set(plan["source"]["tables_in_source"])
    if in_source != set(windows):
        raise BaselineSealError(f"{store}: undeclared tables {sorted(in_source - set(windows))}, missing tables {sorted(set(windows) - in_source)}")
    failed = [entry.get("table") for entry in plan["tables"] if "error" in entry or not entry["consistency"]["ok"]]
    if failed or not plan["source"]["unchanged"]:
        raise BaselineSealError(f"{store}: plan failed for {failed} (source unchanged during the plan: {plan['source']['unchanged']})")
    return plan


def summarize_plan_entry(entry: dict[str, Any]) -> dict[str, Any]:
    windowed = entry["window"] is not None
    return {
        "rows": entry["window_row_count"] if windowed else entry["row_count"],
        "table_rows": entry["row_count"],
        "unplaced": entry.get("unplaced_rows"),
        "key_min": entry["key_min"],
        "key_max": entry["key_max"],
        "estimated_bytes": entry["estimated_bytes"],
    }


def execute_runtime(*args: str) -> tuple[int, str, str]:
    proc = subprocess.run([str(RUNTIME), *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=RUNTIME_TIMEOUT_S)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def parse_fields(line: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", line))


def read_archive_jobs() -> list[dict[str, Any]]:
    return json.loads((ARCHIVE_ROOT / "_manifest" / f"{STORE_ID}.json").read_text(encoding="utf-8"))["jobs"]


def build_table_record(store: str, table: str, manifest: dict[str, Any], job: dict[str, Any] | None, verify_line: str | None, note: str = "") -> dict[str, Any]:
    """One report row from the export manifest and the archive job (the same values for a sealing run and --report-only)."""
    window = manifest["window"]
    return {
        "store": store, "table": table, "selection": describe_selection(BASELINE[store][table]),
        "rows": manifest["row_count"], "table_rows": manifest["consistency"]["table_rows"],
        "unplaced": None if window is None else window["unplaced_rows"], "window_reason": manifest["window_reason"],
        "key_min": manifest["key_min"], "key_max": manifest["key_max"], "export_job": manifest["job_id"],
        "export_logical_hash": manifest["logical_hash"], "sqlite_rows_hash": manifest["logical_hash_sources"]["sqlite_rows"],
        "export_bytes": manifest["written_bytes"], "mixed_columns": manifest["mixed_columns"], "source": manifest["source"],
        "preflight": manifest["preflight"], "created_at": manifest["created_at"],
        "seal_job_id": None if job is None else job["job_id"], "dst": None if job is None else job["dst_path"],
        "dst_sha256": None if job is None else job["dst_sha256"], "dst_bytes": None if job is None else job["dst_bytes"],
        "verified_at_ms": None if job is None else job["verified_at_ms"], "verify": verify_line, "note": note,
    }


def seal_table(store: str, table: str, window: le.TimeWindow | None, expected: dict[str, Any], identity: le.SourceIdentity, preflight: le.Preflight) -> dict[str, Any]:
    spec = BASELINE[store][table]
    export = le.create_legacy_export(
        identity.path, table, STAGING_DIR, preflight=preflight, window=window,
        full_table_reason=spec if isinstance(spec, str) else le.FULL_TABLE_REASON, source_identity=identity,
    )
    manifest = export.manifest
    got = (manifest["row_count"], manifest["key_min"], manifest["key_max"])
    if got != (expected["rows"], expected["key_min"], expected["key_max"]):
        raise BaselineSealError(f"{store}.{table}: export rows/key {got} != read-only plan {(expected['rows'], expected['key_min'], expected['key_max'])}")
    parts = [str(export.job_dir / part["file"]) for part in manifest["parts"]]
    partition = f"{PARTITION_ROOT}/{store}/{table}"
    code, out, err = execute_runtime("archive", "seal", "--store", STORE_ID, "--partition", partition, "--schema-version", manifest["schema_version"], "--src", *parts)
    if code != 0:
        if manifest["row_count"] == 0:
            logger.warning("%s.%s: seal of the empty export refused (exit %d): %s", store, table, code, err or out)
            return build_table_record(store, table, manifest, None, None, f"empty export: seal refused (exit {code}): {err or out}")
        raise BaselineSealError(f"{store}.{table}: archive seal exit {code}: {out} {err}")
    sealed = parse_fields(out)
    if sealed.get("logical_hash") != manifest["logical_hash"] or sealed.get("rows") != str(manifest["row_count"]):
        raise BaselineSealError(f"{store}.{table}: seal {sealed.get('rows')} rows / {sealed.get('logical_hash')} != export {manifest['row_count']} rows / {manifest['logical_hash']}")
    code, verify_line, err = execute_runtime("archive", "verify", "--store", STORE_ID, "--job", sealed["job_id"])
    if code != 0 or verify_line != VERIFY_OK:
        raise BaselineSealError(f"{store}.{table}: archive verify exit {code}: {verify_line} {err}")
    job = next((j for j in read_archive_jobs() if j["job_id"] == sealed["job_id"]), None)
    if job is None:
        raise BaselineSealError(f"job {sealed['job_id']} is not in data/archive/_manifest/{STORE_ID}.json")
    return build_table_record(store, table, manifest, job, verify_line)


def compute_preflight(plans: dict[str, dict[str, Any]], preflight: le.Preflight) -> dict[str, Any]:
    estimated = sum(entry["estimated_bytes"] for plan in plans.values() for entry in plan["tables"])
    planned = 2 * estimated  # staging export + archive copy (the ZSTD copy is not larger than its source)
    required = le.compute_required_free_bytes(preflight, planned)
    available = le.read_available_bytes(ARCHIVE_ROOT)
    return {"estimated_export_bytes": estimated, "planned_write_bytes": planned, "required_free_bytes": required, "available_bytes": available, "ok": available >= required}


def write_dry_run(plans: dict[str, dict[str, Any]], budget: dict[str, Any]) -> None:
    lines = []
    for store, plan in plans.items():
        source = plan["source"]
        lines.append(f"{store}: read_mode={source['read_mode']} tables={len(plan['tables'])} page_count={source['page_count']} unchanged={source['unchanged']}")
        for entry in plan["tables"]:
            summary = summarize_plan_entry(entry)
            lines.append(
                f"  {entry['table']:<40} {describe_selection(BASELINE[store][entry['table']]):<62} rows={summary['rows']:<7} "
                f"of={summary['table_rows']:<7} unplaced={summary['unplaced']} est_bytes={summary['estimated_bytes']} consistency={entry['consistency']['ok']}"
            )
    tables = sum(len(plan["tables"]) for plan in plans.values())
    rows = sum(summarize_plan_entry(entry)["rows"] for plan in plans.values() for entry in plan["tables"])
    lines.append(f"TOTAL tables={tables} rows={rows} estimated_export_bytes={budget['estimated_export_bytes']}")
    lines.append(
        f"PREFLIGHT free={budget['available_bytes']} required={budget['required_free_bytes']} "
        f"(max(min_free, 1.5 x planned {budget['planned_write_bytes']})) -> {'PASS' if budget['ok'] else 'FAIL'}"
    )
    sys.stdout.write("\n".join(lines) + "\n")


def execute_seal_run(preflight: le.Preflight, plans: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Seals every declared table; ``plans`` (taken before the run) are the read-only reference values,
    valid only while the source stat still equals the stat after the plan."""
    run: dict[str, Any] = {"mode": "seal", "stores": {}, "records": [], "error": None}
    try:
        for store in BASELINE:
            identity = le.read_source_identity(STORE_DIR / f"{store}.sqlite3")
            if plans[store]["source"]["stat_after"] != identity.stat:
                raise BaselineSealError(f"{store}: db/wal changed between the plan and the seal run")
            windows = build_windows(store)
            expected = {entry["table"]: summarize_plan_entry(entry) for entry in plans[store]["tables"]}
            for table in sorted(windows):
                logger.info("%s.%s: export + seal (%s)", store, table, describe_selection(BASELINE[store][table]))
                run["records"].append(seal_table(store, table, windows[table], expected[table], identity, preflight))
            stat_after = le.read_source_stat(identity.path)
            unchanged = stat_after == identity.stat
            run["stores"][store] = {"stat_before": identity.stat, "stat_after": stat_after, "unchanged": "예" if unchanged else "아니오"}
            if not unchanged:
                raise BaselineSealError(f"{store}: db/wal size or mtime changed during the run")
        code, out, err = execute_runtime("maintain", "--plan")
        run["maintain_plan"] = {"exit": code, "summary": out.splitlines()[-1] if out else err}
    except (BaselineSealError, le.LegacyExportError, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        run["error"] = f"{type(error).__name__}: {error}"
        logger.error("baseline seal stopped: %s", run["error"])
    return run


def build_report_only_run() -> dict[str, Any]:
    """Rebuilds every table row from data/archive/_manifest/x.json and each job's staging export_manifest.json
    (located through the job's source paths), with a fresh read-only `archive verify`. No export, no seal, no
    access to the Arm A stores."""
    run: dict[str, Any] = {"mode": "report-only", "stores": {}, "records": [], "error": None}
    try:
        published = [job for job in read_archive_jobs() if job["state"] in ("verified", "source_removed")]
        for store in BASELINE:
            store_records = []
            for table in sorted(BASELINE[store]):
                partition = f"{PARTITION_ROOT}/{store}/{table}"
                jobs = [job for job in published if job["partition"].lower() == partition.lower()]
                if len(jobs) != 1:
                    raise BaselineSealError(f"{partition}: {len(jobs)} published archive jobs")
                job = jobs[0]
                export_dir = Path(job["sources"][0]["path"]).parent
                manifest = json.loads((export_dir / le.EXPORT_MANIFEST_FILE).read_text(encoding="utf-8"))
                parts = [(export_dir / part["file"], part["sha256"]) for part in manifest["parts"]]
                sealed = [(Path(source["path"]), source["sha256"]) for source in job["sources"]]
                if (manifest["job_id"], manifest["logical_hash"], manifest["row_count"], parts) != (export_dir.name, job["logical_hash"], job["row_count"], sealed):
                    raise BaselineSealError(f"{partition}: export manifest {export_dir} does not match archive job {job['job_id']}")
                code, verify_line, err = execute_runtime("archive", "verify", "--store", STORE_ID, "--job", job["job_id"])
                if code != 0 or verify_line != VERIFY_OK:
                    raise BaselineSealError(f"{partition}: archive verify exit {code}: {verify_line} {err}")
                store_records.append(build_table_record(store, table, manifest, job, verify_line))
            identities = {json.dumps([r["source"]["db"], r["source"]["wal"]], sort_keys=True) for r in store_records}
            if len(identities) != 1:
                raise BaselineSealError(f"{store}: exports were taken from {len(identities)} different db/wal states")
            run["stores"][store] = {"stat_before": None, "stat_after": None, "unchanged": "예(export마다 전후 stat 대조 통과 · 모든 export가 같은 db·wal 정체성)"}
            run["records"] += store_records
    except (BaselineSealError, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        run["error"] = f"{type(error).__name__}: {error}"
        logger.error("report-only stopped: %s", run["error"])
    return run


def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("|", "\\|")


def _file_cell(entry: dict[str, Any] | None) -> str:
    if entry is None:
        return "없음"
    return f"{entry['bytes']} B · mtime {entry['mtime']} · sha256 `{entry['sha256']}`"


def _format_ms(ms: int | None) -> str:
    return "-" if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def _render_rules() -> list[str]:
    return [
        "## 판정 규칙",
        f"- 창 = 선언한 열 값이 [{T0}, {T1}) 안인 행. 단위 s·us = INTEGER/REAL epoch(경계는 그 단위의 정수), iso = TEXT `YYYY-MM-DDTHH:MM:SS[.ffffff]+00:00`(문자열 비교 = 시간 순서).",
        "- **unplaced** = 창 열이 NULL이거나 단위의 저장 클래스·형식이 아니라 어느 창에도 들지 못한 행. 사본에 없고 export 매니페스트 `window.unplaced_rows`로 센다. "
        "unplaced > 0인 테이블은 비고에 `unplaced>0`과 행 수를 적는다(0이면 비고 없음).",
        "- **테이블 전체 행** = 봉인 시점 스냅샷의 테이블 행 수(테이블 b-tree `count(*)`, export 매니페스트 `consistency.table_rows`). 창 밖 행 = 테이블 전체 행 − 행 − unplaced. 전체 사본은 행 = 테이블 전체 행, unplaced = —.",
        f"- 창 열의 시각 종류: **{RECORD}** = 행을 쓴·커밋한 시각(written_at·recorded_at·committed_at·created_at 등) → 창 안에서 기록된 행. "
        f"**{EVENT}** = 관측·사건 시각(observed_at·first_observed_at·bucket_start) → 사건 시각이 창 안인 행이며 기록 시각과 다를 수 있다 — 예: `calibration_observations.observed_at`은 섀도우 gap back-fill이 몇 시간 전 봉 시각으로 소급 스탬프한다(`00_auto_trade/src/auto_trade/research/learn/calibration.py:747-753`). "
        f"그래서 창 안에 기록됐지만 사건 시각이 t0 이전인 행은 빠지고, 스냅샷 전에 기록된 행 중 사건 시각이 창 안인 행은 들어간다. **{AVAILABLE}** = 사실이 알려진(fold) 시각(available_at). "
        "같은 이름도 테이블마다 뜻이 다르다: `calibration_monotonicity.observed_at`은 기록 시각(calibration.py:1015-1016). 테이블별 종류는 드라이버 BASELINE에 선언돼 있다.",
        "- 시간 열이 없거나 시간 열이 상태 필드인 테이블은 봉인 시점 전체 사본이다(사유 열).",
        "- 읽기 전용 plan 대조: 실행 전 plan(`estimate_legacy_export`)의 행 수·키 최소/최대와 export 값을 비교했다. plan과 export는 같은 창 술어(`legacy_export._build_where`)를 쓰므로 "
        "이 대조는 스냅샷 안정성과 스캔 완전성(COUNT·ORDER BY … LIMIT 1 대 정렬 전체 스캔)을 증명할 뿐 창 술어 자체의 오류는 잡지 못한다. 술어는 `python/tests/test_legacy_export.py`의 창 경계 시험이 검증한다.",
        "",
    ]


def render_report(run: dict[str, Any]) -> str:
    records, ok = run["records"], run["error"] is None
    started = min((r["created_at"] for r in records), default="-")
    finished = _format_ms(max((r["verified_at_ms"] for r in records if r["verified_at_ms"] is not None), default=None))
    verified = sum(1 for r in records if r["verify"] == VERIFY_OK)
    unplaced_total = sum(r["unplaced"] or 0 for r in records)
    available = min((r["preflight"]["available_bytes"] for r in records), default=0)
    required = max((r["preflight"]["required_free_bytes"] for r in records), default=0)
    lines = [
        "---",
        "type: result",
        f"status: {'awaiting-owner-ok' if ok else 'failed'}",
        f"updated: {datetime.now(timezone.utc).date().isoformat()}",
        "tags: [crypto, v3, 10pct, I20, C10-01, arm-a, baseline-seal, legacy-export, archive]",
        "---",
        "",
        "# session_20260924 · C10-01 Arm A 기준선 봉인",
        "",
        "## 목표",
        f"PLAN I20 C10-01: runtime·scan_dispositions·watch_dispositions·calibration·learning의 창 [{T0}, {T1}) 행을 읽기 전용으로 사본화하고 "
        "sha256·행 수·PK 최소/최대를 기록한다. 창 열이 있는 테이블은 창 행, 시간 열이 없거나 상태 필드뿐인 테이블은 봉인 시점 전체 사본(사유 기록). "
        "사본 = Python `legacy-export`(staging Arrow IPC, 행 x) → Rust `crypto-runtime archive seal`(SOR_PERMANENT Parquet+ZSTD) → `archive verify`.",
        "",
        "## 변경 파일",
        "- `scripts/ops/arm_a_baseline_seal.py` (재현 드라이버 · 테이블별 창 열·시각 종류/전체 사본 선언 BASELINE · `--report-only`)",
        "- `python/src/crypto_etl/legacy_export.py` (read_source_identity 재사용 · table_windows · schema_version · 행 단위 읽기)",
        "- 이 문서",
        "",
        "## 실행 명령",
        "```",
        "uv run --project python python scripts/ops/arm_a_baseline_seal.py --dry-run",
        "uv run --project python python scripts/ops/arm_a_baseline_seal.py",
        "uv run --project python python scripts/ops/arm_a_baseline_seal.py --report-only",
        "```",
        f"이 문서 생성 모드 = `{run['mode']}`" + (" (봉인하지 않음: export 매니페스트 + `data/archive/_manifest/x.json` + 새 `archive verify`로 재구성, Arm A 저장소 접근 없음)" if run["mode"] == "report-only" else "")
        + f" · crypto-runtime = `{RUNTIME.relative_to(ROOT).as_posix()}` · 봉인 실행 창 {started} (첫 export) ~ {finished} (마지막 verify)",
        "",
        "## 결과 요약",
        f"- 결과: {'완료' if ok else '중단: ' + run['error']}",
        f"- 테이블 {len(records)}개 · 행 {sum(r['rows'] for r in records)} · 테이블 전체 행 {sum(r['table_rows'] for r in records)} · unplaced 합계 {unplaced_total} · "
        f"export {sum(r['export_bytes'] for r in records)} B · 보관 사본 {sum(r['dst_bytes'] or 0 for r in records)} B · verify 3중 일치 {verified}/{len(records)}",
        f"- StorageBudget preflight(export마다): 최소 여유 {available} B ≥ 최대 요구 {required} B",
    ]
    if "maintain_plan" in run:
        lines.append(f"- `crypto-runtime maintain --plan`: {run['maintain_plan']['summary']} (exit {run['maintain_plan']['exit']})")
    lines += ["", "| 저장소 | 읽기 모드 | 테이블 | 행 | 테이블 전체 행 | unplaced | export B | 보관 사본 B | db·wal 전후 동일 |", "|---|---|---|---|---|---|---|---|---|"]
    for store, store_run in run["stores"].items():
        rs = [r for r in records if r["store"] == store]
        lines.append(
            f"| {store} | {rs[0]['source']['read_mode']} | {len(rs)} | {sum(r['rows'] for r in rs)} | {sum(r['table_rows'] for r in rs)} | {sum(r['unplaced'] or 0 for r in rs)} | "
            f"{sum(r['export_bytes'] for r in rs)} | {sum(r['dst_bytes'] or 0 for r in rs)} | {store_run['unchanged']} |"
        )
    lines += ["", *_render_rules(), "## 원천 정체성 · 원본 불변 (-shm 제외, -shm은 크기만 기록)", ""]
    for store, store_run in run["stores"].items():
        source = next(r["source"] for r in records if r["store"] == store)
        lines += [
            f"### {store}",
            f"- 경로: `{source['path']}` · 읽기 모드 {source['read_mode']} ({source['wal_state']['reason']})",
            f"- db: {_file_cell(source['db'])}",
            f"- wal: {_file_cell(source['wal'])}",
            f"- shm: {source['shm']}",
            f"- 전후 동일: {store_run['unchanged']}" + (f" · 전 {json.dumps(store_run['stat_before'])} · 후 {json.dumps(store_run['stat_after'])}" if store_run["stat_before"] else ""),
            "",
        ]
    lines += [
        "## 테이블별 봉인",
        "",
        "창 열(단위, 시각 종류) 또는 전체 사본 사유 · 행 · 테이블 전체 행 · unplaced · 키 최소/최대(정렬 키 순서, 보관 행 인코딩) · export job(= staging 디렉터리 이름) · "
        "논리 해시(`crypto.v3.archive.rows.v2`: SQLite 원본 행 = Arrow 사본 = seal) · 보관 사본 경로(`data/archive/` 기준)·sha256 · verify 줄(이 문서 생성 때 다시 실행).",
        "",
        "| 저장소 | 테이블 | 창 / 전체 사본 사유 | 행 | 테이블 전체 행 | unplaced | 키 최소 | 키 최대 | export job | 논리 해시 | seal job_id | 보관 사본 | 보관 사본 sha256 | verify | 비고 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in records:
        notes = [r["note"]] if r["note"] else []
        if r["unplaced"]:
            notes.append(f"unplaced>0: 창 열 NULL·형식 불일치 {r['unplaced']}행은 사본에 없음")
        if r["mixed_columns"]:
            notes.append(f"mixed_columns={r['mixed_columns']}")
        if r["sqlite_rows_hash"] != r["export_logical_hash"]:
            notes.append("SQLite 행 해시 ≠ Arrow 해시")
        lines.append(
            f"| {r['store']} | {r['table']} | {_cell(r['selection'])} | {r['rows']} | {r['table_rows']} | {'—' if r['unplaced'] is None else r['unplaced']} | "
            f"{_cell(r['key_min'])} | {_cell(r['key_max'])} | `{r['export_job']}` | `{r['export_logical_hash']}` | `{r['seal_job_id']}` | `{r['dst']}` | `{r['dst_sha256']}` | "
            f"{r['verify'] or '-'} | {_cell('; '.join(notes))} |"
        )
    lines += [
        "",
        "## 사후 근거",
        "- 이 문서: 위 표가 테이블마다 창·행·테이블 전체 행·unplaced·키 범위·논리 해시·job_id·보관 사본 sha256을 모두 담는다(다른 파일 없이 대사 가능).",
        "- `data/archive/_manifest/x.json`: job마다 partition·sources(경로·sha256)·row_count·logical_hash·dst_path·dst_sha256·verify.",
        "- staging `data/archive/_legacy_staging/evidence/<export job>/export_manifest.json`: 원천 db·wal sha256·stat, 창, unplaced, consistency, 스키마·저장 클래스, 논리 해시 두 출처. "
        "24h 유예 뒤 `crypto-runtime maintain --once`는 job의 sources(`.arrows`)만 지우고(`rust/crypto-store/src/retention/removal.rs:154-157`, execute_source_removal) 고아 정리는 `data/archive/_staging/`만 본다(removal.rs:168-215, :172) — "
        "현행 코드에서 이 JSON은 남는다. 이 문서는 그 JSON이 없어도 필요한 값을 담는다.",
        "",
        "## 남은 위험",
        "- staging `.arrows`는 원천 역할 staging_export 규칙에 따라 24h 유예 뒤 `crypto-runtime maintain --once`가 지운다(이 실행은 지우지 않음).",
        "- 보관 사본은 SOR_PERMANENT로 로컬 영구 보관된다. 이 실행은 COLD 사본을 만들지 않았다.",
        f"- 창은 테이블마다 선언한 열의 시각 종류를 따른다({RECORD}·{EVENT}·{AVAILABLE}). {EVENT} 창 테이블(binding_telemetry·exposure_legacy_parents_v1·position_signal_arrivals·shadow_account_fills·"
        "scan_dispositions·watch_dispositions·calibration_observations·manage_decisions)은 기록 시각 기준 창과 행 집합이 다를 수 있다. 창 밖에서 생성된 뒤 창 안에서 갱신된 행(scan_dispositions 합산 행)도 창 사본에 없다.",
        "- effect_outbox·shadow_funding_coverage_v1은 시간 열이 상태 필드(claimed_at·updated_at)라 창 대신 전체 사본으로 봉인했다.",
        "- 원본 Arm A 저장소는 읽기만 했다(WAL 내용이 있으면 mode=ro 읽기 스냅샷, -shm은 SQLite 읽기 잠금 파일로 사용됨).",
    ]
    lines += [f"- 빈 export 봉인 거부: {r['store']}.{r['table']} — {r['note']}" for r in records if r["note"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="read-only plan and preflight; writes nothing")
    mode.add_argument("--report-only", action="store_true", help="rewrite the report from the existing export manifests, archive manifest and archive verify")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not RUNTIME.is_file():
        raise SystemExit(f"{RUNTIME} not found")
    if args.report_only:
        run = build_report_only_run()
    else:
        preflight = le.load_preflight(POLICY)
        plans = {store: read_store_plan(store) for store in BASELINE}
        budget = compute_preflight(plans, preflight)
        if args.dry_run or not budget["ok"]:
            write_dry_run(plans, budget)
            return 0 if budget["ok"] else 1
        run = execute_seal_run(preflight, plans)
    REPORT.write_text(render_report(run), encoding="utf-8", newline="\n")
    sys.stdout.write(f"report: {REPORT} ({run['mode']}, error: {run['error']})\n")
    return 0 if run["error"] is None else 1


if __name__ == "__main__":
    sys.exit(main())
