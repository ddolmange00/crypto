"""Explicit original seed/aux, catalog and certified Tape/archive file closure."""
from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path, PurePosixPath
import re

from .receipt_inventory import (
    Bounds, CATALOG_BYTES, CATALOG_ENTRIES, CERTIFICATE_ROWS, CERTIFICATE_SOURCES,
    CONFIG_BYTES, PARQUET_BYTES, RESOURCE_KEYS, SEGMENT_BYTES, STREAM_KEYS,
    APPROVED_DURATION_US, JOB_DIGEST_KEYS, Closure,
    digest, integer, normal_relative, origin_path,
    origin_relative, read_canonical_physical, read_json, read_native_relative,
    read_toml, require, tagged_digest, validate_physical, byte_size,
)
from .checkpoint_closure import add_checkpoint

def read_tape_closure(closure: Closure, pins: dict) -> dict:
    active = origin_relative(closure.origin, pins["active_tape_origin"])
    sealed = origin_relative(closure.origin, pins["sealed_tape_origin"])
    archive = origin_relative(closure.origin, pins["archive_origin"])
    # Native audit cursors refer to this source even when Tape has no archive binding yet.
    # The publisher holds this existing archive writer lease throughout inventory and copy.
    if (closure.root / archive / "retention_log.jsonl").exists():
        closure.add(archive + "/.writer.lock", "s", maximum=CONFIG_BYTES)
        closure.add(archive + "/retention_log.jsonl", "s")
    catalog_relative = sealed + "/_catalog.json"
    catalog_path = closure.add(catalog_relative, "i", maximum=CATALOG_BYTES)
    catalog = read_json(catalog_path, CATALOG_BYTES, closure.files[catalog_relative].sha256)
    require(catalog["active_root"] == pins["active_tape_origin"]
            and catalog["sealed_root"] == pins["sealed_tape_origin"], "immutable catalog owner differs")
    binding = catalog.get("archive")
    require(catalog["format"] in (1, 2, 3) and ((catalog["format"] == 3) == (binding is not None)),
            "native catalog format/binding differs")
    entries = [(row, True, False) for row in catalog["hours"]]
    entries += [(row["certificate"], row["hour_complete"], True) for row in catalog.get("parts", [])]
    require(len(entries) <= CATALOG_ENTRIES, "native Tape catalog entry bound")
    archive_references = binding["certificates"] if binding is not None else []
    require(len(archive_references) <= CATALOG_ENTRIES, "native archive reference bound")
    archived = {reference["first_seq"] for reference in archive_references}
    require(len(archived) == len(archive_references), "duplicate native archive reference")
    certificates, certified_sources = {}, {}
    for certificate, complete, part in entries:
        validate_certificate(certificate)
        day = date(1970, 1, 1) + timedelta(days=certificate["day"])
        suffix = f"-part={certificate['sources'][0]['segment']:04}" if part else ""
        relative = f"{sealed}/date={day.isoformat()}/hour={certificate['hour']:02}{suffix}.parquet"
        # The original native reader replaces an authenticated archived range even after
        # its sealed original is absent. No missing unbound range is silently accepted.
        if (closure.root / relative).exists() or certificate["first_seq"] not in archived:
            closure.add(relative, "i", expected={"sha256": certificate["parquet_sha256"],
                                                 "bytes": certificate["parquet_bytes"]}, maximum=PARQUET_BYTES)
        require(certificate["first_seq"] not in certificates, "duplicate native certificate")
        certificates[certificate["first_seq"]] = (certificate, complete)
        for source in certificate["sources"]:
            relative = f"{active}/{day:%Y%m%d}/{certificate['hour']:02}-{source['segment']:04}.arrows"
            require(relative not in certified_sources, "overlapping certified native source")
            certified_sources[relative] = source
    active_files = read_active_segments(closure, active, certified_sources)
    require(active_files > 0 or bool(certificates), "original Tape closure is empty")
    if active_files == 0:
        # Copy the existing leased metadata, never invent an empty active namespace.
        # Its receipted path lets the same checked reader locate the original owner.
        closure.add(active + "/.writer.lock", "h")
    if binding is not None:
        read_archive_closure(closure, binding, archive, active, certificates)
    return {"catalog": catalog_relative, "certificates": len(entries), "active_files": active_files,
            "archive_binding": binding is not None}


def validate_certificate(certificate: dict) -> None:
    require(0 <= integer(certificate["hour"], "hour") < 24
            and 0 < integer(certificate["rows"], "cert rows") <= CERTIFICATE_ROWS
            and 0 < len(certificate["sources"]) <= CERTIFICATE_SOURCES
            and integer(certificate["last_seq"], "cert last", 1)
            - integer(certificate["first_seq"], "cert first", 1) + 1 == certificate["rows"],
            "native certificate bounds/physical range differ")
    require(sum(integer(source["bytes"], "source bytes", 1) for source in certificate["sources"])
            <= SEGMENT_BYTES and integer(certificate["parquet_bytes"], "parquet bytes", 1) <= PARQUET_BYTES,
            "native certificate bytes exceed original bounds")
    for key in ("parquet_sha256", "logical_hash"):
        digest(certificate[key])
    for source in certificate["sources"]:
        require(0 <= integer(source["segment"], "segment") <= 9999, "native segment index")
        digest(source["sha256"])


def read_active_segments(closure: Closure, active: str, certified: dict) -> int:
    root = validate_physical(closure.root / active, closure.root, file=False)
    count = 0
    for directory in sorted(root.iterdir()):
        if directory.name == ".writer.lock":
            continue
        require(re.fullmatch(r"[0-9]{8}", directory.name) is not None and directory.is_dir(),
                "unexpected native Tape root entry")
        date.fromisoformat(f"{directory.name[:4]}-{directory.name[4:6]}-{directory.name[6:]}")
        validate_physical(directory, closure.root, file=False)
        for path in sorted(directory.iterdir()):
            match = re.fullmatch(r"([0-9]{2})-([0-9]{4})\.arrows", path.name)
            require(match is not None and int(match[1]) < 24, "unexpected native Tape day entry")
            relative = path.relative_to(closure.root).as_posix()
            closure.add(relative, "h", expected=certified.get(relative), maximum=SEGMENT_BYTES)
            with path.open("rb") as reader:
                require(path.stat().st_size >= 8, "native Tape segment too short")
                reader.seek(-8, os.SEEK_END)
                require(reader.read(8) == b"\xff\xff\xff\xff\0\0\0\0", "native Tape is not normally terminated")
            count += 1
    return count


def read_archive_closure(closure: Closure, binding: dict, archive: str, active: str,
                         certificates: dict) -> None:
    require(binding["root"] == str(origin_path(closure.origin) / archive)
            and binding["store"] == "h" and 0 < len(binding["certificates"]) <= CATALOG_ENTRIES,
            "native archive immutable root/store/bounds differ")
    relative = archive + "/_manifest/h.json"
    manifest_path = closure.add(relative, "s", maximum=CATALOG_BYTES)
    manifest = read_json(manifest_path, CATALOG_BYTES, closure.files[relative].sha256)
    require(manifest["format"] == "crypto.v3.archive.manifest.v1" and manifest["store"] == "h"
            and manifest["generation"] >= binding["manifest_generation"]
            and len(manifest["jobs"]) <= CATALOG_ENTRIES, "native archive manifest identity/bounds")
    jobs = {job["job_id"]: job for job in manifest["jobs"]}
    require(len(jobs) == len(manifest["jobs"]), "duplicate archive job")
    for reference in binding["certificates"]:
        certificate, complete = certificates[reference["first_seq"]]
        require(tagged_digest("crypto.v3.tape.archive.certificate.v1",
                              {"certificate": certificate, "hour_complete": complete})
                == digest(reference["certificate_digest"]), "original archive certificate digest differs")
        job = jobs[reference["job_id"]]
        require(job["state"] in ("verified", "source_removed") and job["class"] == "RAW_ROLLING"
                and job["source_role"] == "original"
                and job["row_count"] == certificate["rows"] and job["logical_hash"] == certificate["logical_hash"]
                and tagged_digest("crypto.v3.tape.archive.job.v1", {key: job[key] for key in JOB_DIGEST_KEYS})
                == digest(reference["job_digest"]), "original archive job binding differs")
        expected_sources = []
        day = date(1970, 1, 1) + timedelta(days=certificate["day"])
        for source in certificate["sources"]:
            relative = f"{day:%Y%m%d}/{certificate['hour']:02}-{source['segment']:04}.arrows"
            expected_sources.append({"path": str(origin_path(closure.origin) / active / relative),
                                     "bytes": source["bytes"], "sha256": source["sha256"]})
        require(job["sources"] == expected_sources, "original archive source recurrence differs")
    for job in jobs.values():
        require(job["state"] in ("staged", "failed", "verified", "source_removed"),
                "unknown original archive job state")
        if job["state"] in ("staged", "failed"):
            # Preserve this metadata verbatim; unpublished files are not native reader inputs.
            continue
        expected = f"{job['class']}/h/{normal_relative(job['partition'])}/part-{integer(job['part_gen'], 'part gen', 1)}.parquet"
        require(job["dst_path"] == expected and job["class"] == "RAW_ROLLING"
                and job["source_role"] == "original", "original archive part owner differs")
        require(tagged_digest("crypto.v3.archive.job.v1", {"kind": "archive", "store": "h",
                    "partition": job["partition"], "input_gen": job["input_gen"]})[:32] == job["job_id"],
                "original archive job ID differs")
        closure.add(archive + "/" + expected, "h", expected={"sha256": job["dst_sha256"],
                    "bytes": job["dst_bytes"]}, maximum=PARQUET_BYTES)
    held = sum(entry.bytes for entry in closure.files.values() if entry.relative.startswith(archive + "/"))
    require(held <= byte_size(closure.bounds.stores["s"]["cap"]["bytes"]),
            "selected archive tier exceeds original cap")


def validate_native_pins(pins: dict, args, config_sha: str) -> None:
    require(pins["schema"] == "crypto.v3.native_tape_pins.v1"
            and pins["status"] == "ORIGINAL_CLOSED_TAPE_VERIFIED"
            and pins["repository_origin"] == args.repository_origin
            and pins["config_origin"] == args.config_origin
            and pins["config_sha256"] == config_sha and pins["tape_first"] == 1
            and integer(pins["tape_last"], "original Tape last", 1) >= 1
            and integer(pins["physical_segments"], "original native segments", 1) >= 1
            and pins["all_segments_terminated"] is True
            and pins["ledger_snapshot_verified"] is False
            and pins["resident_recovery_verified"] is False
            and pins["replica_receipt_consumed"] is False,
            "independent original native Tape pins differ")
    digest(pins["tape_prefix_digest"])


def validate_closed_report(report: dict, run_key: str) -> None:
    require(report["schema"] == "crypto.v3.resident_run.v1" and report["run_key"] == run_key
            and report["runtime_error"] is None and report["phase"] in ("CLOSED", "Closed")
            and report["confirmed_phase"] in ("DECISION", "Decision")
            and integer(report["committed_cuts"], "resident committed cuts", 1) > 0
            and integer(report["checkpoint_writes"], "resident checkpoint writes", 1) > 0
            and report["stop_reason"] == "DurationElapsed"
            and integer(report["ended_at_us"], "resident end")
            - integer(report["started_at_us"], "resident start") >= APPROVED_DURATION_US,
            "approved 2h normally closed resident report required")
    tape = report["tape_maintenance"]
    require(tape["observed"] is True and tape["in_flight"] is False
            and tape["completion_ready"] is False and tape["error"] is None,
            "resident Tape maintenance has outstanding/error state")


def validate_closed_ledger(report: dict, metadata: dict) -> None:
    """Bind the successful run to this stopped source, before creating any replica files.

    SQL metadata remains pending native authentication; this is not DecisionHash recomputation.
    A same-RunKey report from an earlier run cannot certify a different final CP or chain.
    """
    validate_closed_report(report, metadata["genesis_run_key"])
    observation, economics = report.get("checkpoint_observation"), report.get("economics")
    require(isinstance(observation, dict) and isinstance(economics, dict),
            "closed report lacks checkpoint/economic final-state binding")
    checkpoint, tail = metadata["checkpoint"], metadata["tail"]
    head = digest(report["decision_hash"])
    require(observation.get("file") == checkpoint["file"]
            and integer(observation.get("writes"), "observed checkpoint writes", 1)
            == report["checkpoint_writes"],
            "closed report checkpoint differs from current original ledger")
    require(checkpoint["chain_head"] == tail["chain_head"] == head
            and economics.get("chain_head") == head
            and integer(economics.get("chain_seq"), "closed economic chain ordinal")
            == checkpoint["chain_ordinal"] == tail["chain_ordinal"],
            "closed report chain differs from current original ledger")
    started = integer(report["started_at_us"], "resident start")
    ended = integer(report["ended_at_us"], "resident end")
    decision = integer(report.get("decision_at_us"), "closed decision time")
    observed = integer(observation.get("observed_at_us"), "observed checkpoint time")
    checkpoint_at = integer(checkpoint["available_at_us"], "original checkpoint time")
    tail_at = integer(tail["available_at_us"], "original ledger tail time")
    require(started <= decision <= checkpoint_at <= observed <= ended
            and started <= tail_at <= ended,
            "closed report does not cover original final checkpoint/ledger time")
    require(integer(economics.get("as_of_us"), "closed economic time") == decision
            and economics.get("prefix_confirmed") is True
            and "writer_failure" in economics and economics["writer_failure"] is None
            and integer(economics.get("queued_rows"), "closed queued rows") == 0
            and integer(economics.get("pending_boundaries"), "closed pending boundaries") == 0,
            "closed report native prefix is not completely confirmed")


def read_closure(args, resources: dict, policy: dict, bounds: Bounds):
    root = read_canonical_physical(Path(args.source_root))
    require(root.is_dir(), "accessible original source root required")
    origin_path(args.repository_origin)
    require(read_canonical_physical(Path(args.repository_origin)) == root,
            "physical original source differs from independently pinned namespace")
    config_relative = normal_relative(args.config_origin)
    closure = Closure(root, args.repository_origin, bounds)
    config_path = closure.add(config_relative, "metadata", maximum=CONFIG_BYTES)
    config = read_toml(config_path, CONFIG_BYTES, closure.files[config_relative].sha256)
    closure.config = config
    require(config["schema"] == "crypto.v3.resident.v1", "resident config schema differs")
    for key in RESOURCE_KEYS:
        require(integer(config[key], key, 1) <= integer(resources[key], "caller " + key, 1),
                "original resource exceeds independent caller ceiling")
    for key in STREAM_KEYS:
        require(integer(config["stream"][key], key, 1) <= integer(resources["stream"][key], key, 1),
                "original stream exceeds independent caller ceiling")
    pins_path, report_path = Path(args.native_tape_pins), Path(args.closed_report)
    pins = read_json(pins_path, bounds.text, args.native_tape_pins_sha256)
    report = read_json(report_path, bounds.text, args.closed_report_sha256)
    validate_native_pins(pins, args, closure.files[config_relative].sha256)
    validate_closed_report(report, digest(args.expected_run_key))
    closure.pins = pins
    paths = {key: origin_relative(args.repository_origin, config[key], root_allowed=key == "checkpoint_root")
             for key in ("genesis_path", "origin_path", "holdout_ledger", "checkpoint_root",
                         "ledger_path", "storage_policy", "architecture", "control_inbox")}
    validate_original_namespace(closure, paths, pins)
    return closure, paths, pins, report


def declared_prefix(location: str) -> str:
    prefix = []
    for part in location.strip().split("/"):
        if any(char in part for char in "<>*{}="):
            break
        prefix.append(part)
    return normal_relative("/".join(prefix))


def validate_original_namespace(closure: Closure, paths: dict, pins: dict) -> None:
    stores = closure.bounds.stores
    for key, role in (("ledger_path", "a"), ("control_inbox", "e"), ("holdout_ledger", "d")):
        require(paths[key] == normal_relative(stores[role]["path"].split(" · ")[0]),
                "original source file differs from declared storage owner")
    cp = "/".join(part for part in (paths["checkpoint_root"],
                  normal_relative(closure.config["checkpoint_directory"])) if part)
    require(cp == declared_prefix(stores["b"]["path"]), "original checkpoint directory differs from owner")
    require(all(PurePosixPath(paths[key]).is_relative_to(PurePosixPath(cp))
                for key in ("genesis_path", "origin_path")), "original descriptors outside CP owner")
    for key, role in (("active_tape_origin", "h"), ("sealed_tape_origin", "i"), ("archive_origin", "s")):
        require(origin_relative(closure.origin, pins[key])
                == declared_prefix(stores[role]["path"].split(" · ")[0]),
                "native pin Tape root differs from original storage owner")
    require(origin_relative(closure.origin, closure.config["lake_root"])
            == declared_prefix(stores["f"]["path"].split(" · ")[0]), "original lake root differs from owner")


def add_original_inputs(closure: Closure, paths: dict, args) -> None:
    genesis_path = closure.add(paths["genesis_path"], "b", maximum=CONFIG_BYTES)
    genesis = read_json(genesis_path, CONFIG_BYTES, closure.files[paths["genesis_path"]].sha256)
    original_path = closure.add(paths["origin_path"], "b", maximum=256 << 10)
    original = read_json(original_path, 256 << 10, closure.files[paths["origin_path"]].sha256)
    require(genesis["schema"] == "crypto.v3.ResidentGenesis.v1"
            and genesis["run_key"] == args.expected_run_key
            and original["schema"] == "crypto.v3.ResidentOriginalInputs.v1"
            and original["genesis"] == genesis, "original seed/aux/genesis identity differs")
    for key in ("seed", "auxiliary"):
        add_checkpoint(closure, paths["checkpoint_root"], original[key])
    closure.add(paths["holdout_ledger"], "d", maximum=byte_size(closure.bounds.stores["d"]["cap"]["bytes"]))
    closure.add(paths["storage_policy"], "metadata", expected={"sha256": args.policy_sha256,
                "bytes": (Path(args.policy_root) / args.policy).stat().st_size}, maximum=closure.bounds.text)
    closure.add(paths["architecture"], "metadata", expected={"sha256": args.arch_sha256,
                "bytes": (Path(args.policy_root) / args.arch).stat().st_size}, maximum=closure.bounds.text)


def validate_pinned_source_files(closure: Closure, pins: dict) -> None:
    rows = pins["source_files"]
    require(0 < len(rows) <= closure.bounds.entries, "native pin inventory bound")
    seen = set()
    for row in rows:
        require(set(row) == {"path", "sha256", "bytes"}, "native pin file fields differ")
        relative = read_native_relative(row["path"])
        require(relative not in seen and relative in closure.files, "unknown/duplicate native pin source")
        seen.add(relative)
        entry = closure.files[relative]
        require((entry.sha256, entry.bytes) == (digest(row["sha256"]), integer(row["bytes"], "native source bytes")),
                "native measured source SHA/bytes changed")
    mandatory = {args_path for args_path in (closure.pins["config_origin"],
                 origin_relative(closure.origin, closure.config["genesis_path"]),
                 origin_relative(closure.origin, closure.config["origin_path"]),
                 origin_relative(closure.origin, pins["sealed_tape_origin"]) + "/_catalog.json")}
    require(mandatory <= seen, "native pin omitted original config/descriptors/catalog")
