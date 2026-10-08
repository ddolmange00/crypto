"""Native ctl lifecycle uses owned resident commands and preserves independent authority."""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from scripts.ops import crypto_ctl as ctl


@pytest.fixture
def native(monkeypatch, tmp_path):
    monkeypatch.setattr(ctl, "ROOT", tmp_path)
    monkeypatch.setattr(ctl, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(ctl, "process_enumeration_check", lambda: None)
    monkeypatch.setattr(ctl, "_ps_lines", lambda: [])
    path = tmp_path / "config/v3/resident.toml"
    path.parent.mkdir(parents=True)
    strings = {"schema": "crypto.v3.resident.v1", "name": "native fixture",
               "checkpoint_directory": "checkpoints/resident"}
    for name in ("lake_root", "holdout_ledger", "mmr_table", "strategies_root",
                 "registry_manifest", "storage_policy", "architecture", "genesis_path", "origin_path",
                 "checkpoint_root", "readmodel_root", "control_inbox"):
        strings[name] = "data/runtime_v3/" + name
    strings["ledger_path"] = "data/runtime_v3/ledger.sqlite3"
    text = "\n".join(f"{key} = {json.dumps(value)}" for key, value in strings.items())
    for key in ("seed_at_us", "checkpoint_every_us", "max_checkpoint_file_bytes", "max_checkpoint_tokens",
                "max_snapshot_entries", "max_snapshot_text_bytes", "max_pending_events",
                "max_pending_bytes", "retained_minutes", "trend_bars", "tick_e8"):
        text += f"\n{key} = 10"
    path.write_text(text, encoding="utf-8")
    binary = ctl._native_binary()
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fixture: never execute")
    return ctl.read_native_config(str(path))


def args(**overrides):
    values = dict(backend="native", config=ctl.DEFAULT_NATIVE_CONFIG, dry_run=False,
                  grace=1.0, log_lines=2, native_for="1h", native_report=None,
                  reason=None, nonce=None, entries_only=False)
    return argparse.Namespace(**(values | overrides))


@pytest.fixture
def native_operator(native, monkeypatch):
    raw = native.path.read_text(encoding="utf-8")
    native.path.write_text(raw.replace('control_inbox = "data/runtime_v3/control_inbox"',
                                      'control_inbox = "data/runtime_v3/control_inbox.sqlite3"')
                          .replace('storage_policy = "data/runtime_v3/storage_policy"',
                                   'storage_policy = "config/v3/storage_policy.toml"'),
                           encoding="utf-8")
    policy = Path(ctl.__file__).resolve().parents[2] / "config/v3/storage_policy.toml"
    (native.path.parent / "storage_policy.toml").write_bytes(policy.read_bytes())
    (ctl.ROOT / "data").mkdir()
    monkeypatch.syspath_prepend(str(ctl._V3_CONTRACTS_SRC))
    monkeypatch.setattr(ctl, "load_env_file", lambda *_: pytest.fail("operator read secret file"))
    monkeypatch.setattr(ctl, "kill_state", lambda: pytest.fail("operator consulted Arm A authority"))
    monkeypatch.setattr(ctl, "_spawn", lambda *_: pytest.fail("operator started a runtime"))
    return ctl.read_native_config(str(native.path))


def queued_record(output):
    lines = [line for line in output.splitlines() if line.startswith("  native operator {")]
    assert len(lines) == 1
    return json.loads(lines[0].removeprefix("  native operator "))


def test_native_explicit_empty_inbox_has_no_command_authority_or_lifecycle_effects(
        native_operator, monkeypatch, capsys):
    monkeypatch.setattr(ctl, "native_authority", lambda *_: pytest.fail("preparation read authority"))
    assert ctl.main(["bot", "prepare-inbox", "--backend", "native", "--dry-run"]) == 0
    assert not native_operator.control_inbox.exists()
    assert ctl.main(["bot", "prepare-inbox", "--backend", "native"]) == 0
    assert "PREPARED_EMPTY" in capsys.readouterr().out
    assert inbox_rows(native_operator) == []
    with sqlite3.connect(native_operator.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT count(*) FROM package_activation").fetchone() == (0,)
    original = native_operator.control_inbox.read_bytes()
    assert ctl.main(["bot", "prepare-inbox", "--backend", "native"]) == 2
    assert native_operator.control_inbox.read_bytes() == original
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def inbox_rows(native):
    with sqlite3.connect(native.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        return db.execute("SELECT seq,nonce,command,reason,requested_by,requested_at_us "
                          "FROM operator_command ORDER BY seq").fetchall()


@pytest.mark.parametrize("action,entries_only,mode", [
    ("kill-manual", False, "KILL_FLATTEN"),
    ("kill-manual", True, "KILL_ENTRIES"),
    ("kill-clear", False, "KILL_CLEAR"),
])
def test_native_operator_queues_original_record_without_authority_or_lifecycle_effects(
        native_operator, monkeypatch, capsys, action, entries_only, mode):
    from crypto_contracts import operator_inbox

    requested_at_us = 1_797_000_000_123_456
    monkeypatch.setattr(operator_inbox.time, "time_ns", lambda: requested_at_us * 1_000)
    argv = ["bot", action, "--backend", "native", "--reason", " original operator note ",
            "--nonce", " original-nonce "]
    if entries_only:
        argv.append("--entries-only")
    assert ctl.main(argv) == 0
    output = capsys.readouterr().out
    receipt = queued_record(output)
    assert receipt == {
        "status": "QUEUED", "seq": 1, "nonce": "original-nonce", "command": mode,
        "reason": "original operator note", "requested_by": ctl._NATIVE_OPERATOR_SOURCE,
        "requested_at_us": requested_at_us,
    }
    assert inbox_rows(native_operator) == [(1, "original-nonce", mode, "original operator note",
                                           ctl._NATIVE_OPERATOR_SOURCE, requested_at_us)]
    assert "Kernel.last_inbox_seq" in output and "no-op" in output
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def test_native_operator_retry_preserves_original_seq_time_and_rejects_nonce_content_conflict(
        native_operator, monkeypatch, capsys):
    from crypto_contracts import operator_inbox

    monkeypatch.setattr(operator_inbox.time, "time_ns", lambda: 123_456_000)
    request = args(reason="original", nonce="same-nonce", entries_only=True)
    assert ctl.dispatch("bot", "kill-manual", request) == 0
    original = queued_record(capsys.readouterr().out)
    before = inbox_rows(native_operator)
    monkeypatch.setattr(operator_inbox.time, "time_ns", lambda: 987_654_000)
    assert ctl.dispatch("bot", "kill-manual", request) == 0
    assert queued_record(capsys.readouterr().out) == original
    assert original["requested_at_us"] == 123_456
    assert inbox_rows(native_operator) == before
    assert ctl.dispatch("bot", "kill-clear", args(reason="original", nonce="same-nonce")) == 2
    rejected = capsys.readouterr().out
    assert "different command" in rejected and "QUEUED" not in rejected
    assert inbox_rows(native_operator) == before
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def test_native_operator_requires_same_canonical_writer_path_before_creating_inbox(native, capsys):
    (ctl.ROOT / "data").mkdir()
    assert ctl.dispatch("bot", "kill-manual", args(reason="owned path")) == 2
    output = capsys.readouterr().out
    assert "single writer canonical path" in output and "QUEUED" not in output
    assert not (ctl.ROOT / "data/runtime_v3").exists()


def test_native_operator_missing_data_root_is_rejected_without_creating_it(native, capsys):
    assert ctl.dispatch("bot", "kill-manual", args(reason="missing root")) == 2
    output = capsys.readouterr().out
    assert "data root must already exist" in output and "QUEUED" not in output
    assert not (ctl.ROOT / "data").exists()


@pytest.mark.parametrize("bad_path", ["../outside.sqlite3", "{outside_absolute}"])
def test_native_operator_rejects_config_inbox_escape_before_write(native_operator, capsys, bad_path):
    outside = ctl.ROOT.parent / (ctl.ROOT.name + "-outside.sqlite3")
    value = str(outside) if bad_path == "{outside_absolute}" else bad_path
    raw = native_operator.path.read_text(encoding="utf-8")
    native_operator.path.write_text(
        raw.replace('"data/runtime_v3/control_inbox.sqlite3"', json.dumps(value)), encoding="utf-8")
    assert ctl.dispatch("bot", "kill-clear", args(reason="owned path")) == 2
    output = capsys.readouterr().out
    assert ("parent path" in output or "escapes repository" in output) and "QUEUED" not in output
    assert not native_operator.control_inbox.exists() and not outside.exists()


def test_native_operator_io_failure_preserves_original_file_and_never_reports_queued(
        native_operator, capsys):
    parent = native_operator.control_inbox.parent
    parent.write_bytes(b"original blocking file")
    assert ctl.dispatch("bot", "kill-manual", args(reason="failure")) == 2
    assert "QUEUED" not in capsys.readouterr().out
    assert parent.read_bytes() == b"original blocking file"
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def test_native_operator_sqlite_failure_is_reported_without_mutating_existing_rows(
        native_operator, capsys):
    native_operator.control_inbox.parent.mkdir()
    with sqlite3.connect(native_operator.control_inbox) as db:
        db.execute("CREATE TABLE operator_command(original TEXT)")
        db.execute("INSERT INTO operator_command VALUES('original incompatible schema')")
    assert ctl.dispatch("bot", "kill-manual", args(reason="failure")) == 2
    output = capsys.readouterr().out
    assert "original table schema" in output and "QUEUED" not in output
    with sqlite3.connect(native_operator.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT original FROM operator_command").fetchall() == [
            ("original incompatible schema",)]
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def test_native_operator_dry_run_is_readonly_and_does_not_initialize_the_inbox(native_operator, capsys):
    assert ctl.dispatch("bot", "kill-manual", args(reason="observe", dry_run=True)) == 0
    output = capsys.readouterr().out
    assert "기록하지 않음" in output and "QUEUED" not in output
    assert not native_operator.control_inbox.parent.exists()


@pytest.mark.parametrize("action,command_args", [
    ("kill-manual", args(reason="not native", backend="arm-a")),
    ("kill-manual", args(reason=" ")),
    ("kill-manual", args(reason="original", nonce=" ")),
    ("kill-clear", args(reason="original", entries_only=True)),
])
def test_native_operator_rejects_invalid_ingress_without_any_write(
        native_operator, capsys, action, command_args):
    assert ctl.dispatch("bot", action, command_args) == 2
    assert "QUEUED" not in capsys.readouterr().out
    assert not native_operator.control_inbox.parent.exists()


def activation_request(native_operator, **changes):
    value = {
        "schema": "crypto.v3.package_activation.v1", "command_id": "activation-original",
        "nonce": "activation-nonce", "requested_at": 1234567890123456,
        "expected_generation": 0, "expected_kill_epoch": 0, "active": [],
    } | changes
    path = native_operator.path.parent / "activation-request.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_native_activation_queues_original_body_without_kill_or_registry_mutation(
        native_operator, monkeypatch, capsys):
    from crypto_contracts import operator_inbox
    path = activation_request(native_operator)
    monkeypatch.setattr(operator_inbox.time, "time_ns", lambda: 2345678901234567_000)
    request = args(activation_request=str(path))
    assert ctl.dispatch("bot", "activate", request) == 0
    output = capsys.readouterr().out
    record = json.loads(next(line.removeprefix("  native activation ")
                             for line in output.splitlines() if line.startswith("  native activation {")))
    assert record["status"] == "QUEUED" and record["transport_seq"] == 1
    assert record["nonce"] == "activation-nonce" and record["requested_at"] == 1234567890123456
    assert record["submitted_at_us"] == 2345678901234567
    assert record["requested_by"] == ctl._NATIVE_ACTIVATION_SOURCE
    assert "kill cursor" in output and "확정 PackageActivation" in output
    assert inbox_rows(native_operator) == []
    with sqlite3.connect(native_operator.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute("SELECT seq,request_hash,request_body,submitted_at_us FROM package_activation").fetchone()
        assert row[0] == 1 and row[1] == record["request_hash"] and row[3] == record["submitted_at_us"]
        assert json.loads(row[2]) == json.loads(path.read_bytes())
    assert not native_operator.ledger.exists() and not native_operator.lifecycle.exists()


def test_native_activation_dry_run_and_caller_path_guard_never_create_inbox(native_operator, capsys):
    path = activation_request(native_operator)
    assert ctl.main(["bot", "activate", "--backend", "native", "--activation-request", str(path), "--dry-run"]) == 0
    assert "[dry-run] native activation" in capsys.readouterr().out
    assert not native_operator.control_inbox.parent.exists()
    assert ctl.dispatch("bot", "activate", args(backend="arm-a", activation_request=str(path))) == 2
    assert ctl.dispatch("bot", "activate", args(activation_request=str(path), nonce="override-original")) == 2
    assert "QUEUED" not in capsys.readouterr().out
    raw = native_operator.path.read_text(encoding="utf-8")
    native_operator.path.write_text(raw.replace('control_inbox.sqlite3"', 'different.sqlite3"'), encoding="utf-8")
    assert ctl.dispatch("bot", "activate", args(activation_request=str(path))) == 2
    assert "single writer canonical path" in capsys.readouterr().out
    assert not native_operator.control_inbox.parent.exists()


def test_native_activation_conflict_and_io_failure_cannot_report_queued(native_operator, capsys):
    path = activation_request(native_operator)
    request = args(activation_request=str(path))
    assert ctl.dispatch("bot", "activate", request) == 0
    capsys.readouterr()
    path = activation_request(native_operator, expected_kill_epoch=1)
    assert ctl.dispatch("bot", "activate", request) == 2
    assert "different original request" in capsys.readouterr().out
    assert inbox_rows(native_operator) == []
    path = activation_request(native_operator, command_id="independent", nonce="independent")
    with sqlite3.connect(native_operator.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        original = db.execute("SELECT * FROM package_activation").fetchall()
    path.unlink()
    assert ctl.dispatch("bot", "activate", request) == 2
    assert "QUEUED" not in capsys.readouterr().out
    with sqlite3.connect(native_operator.control_inbox.as_uri() + "?mode=ro", uri=True) as db:
        assert db.execute("SELECT * FROM package_activation").fetchall() == original


def command(native, report=None):
    report = report or native.lifecycle / "resident-test.json"
    return subprocess.list2cmdline([str(ctl._native_binary()), "resident", "--config", str(native.path),
                                  "--run", "--for", "1h", "--report", str(report)])


def authority(native, *, mode="KILL_ENTRIES", epoch=3, malformed=False):
    native.ledger.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(native.ledger) as db:
        db.execute("CREATE TABLE ledger_meta(id INTEGER,format TEXT,genesis_run_key TEXT)")
        db.execute("INSERT INTO ledger_meta VALUES(1,'crypto.v3.ledger.v1',?)", ("ab" * 32,))
        db.execute("CREATE TABLE ledger(seq INTEGER,kind TEXT,available_at_us INTEGER,payload TEXT)")
        body = json.dumps({"inbox_seq": 6, "state": {"kill_epoch": epoch, "mode": mode,
                          "reason": "operator original", "tripped_at": 10, "available_at": 20}})
        if malformed:
            body = body.replace('"kill_epoch": 3', '"kill_epoch": 3, "kill_epoch": 2')
        db.execute("INSERT INTO ledger VALUES(4,'AuthorityChanged',20,?)", (body,))


def test_missing_config_status_never_creates_runtime_or_reads_env(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ctl, "ROOT", tmp_path)
    monkeypatch.setattr(ctl, "process_enumeration_check", lambda: None)
    monkeypatch.setattr(ctl, "load_env_file", lambda *_: pytest.fail("status read secret file"))
    assert ctl.main(["bot", "status", "--backend", "native"]) == 2
    assert "판정 보류" in capsys.readouterr().out
    assert not (tmp_path / "data").exists()


def test_original_descriptor_path_cannot_alias_economic_ledger(native):
    raw = native.path.read_text(encoding="utf-8")
    native.path.write_text(raw.replace("data/runtime_v3/origin_path", "data/runtime_v3/ledger.sqlite3"))
    with pytest.raises(ValueError, match="paths alias"):
        ctl.read_native_config(str(native.path))
    assert not native.ledger.exists()


def test_checkpoint_base_can_be_repository_root_but_writer_paths_cannot(native):
    raw = native.path.read_text(encoding="utf-8")
    native.path.write_text(raw.replace('checkpoint_root = "data/runtime_v3/checkpoint_root"',
                                      'checkpoint_root = "."'), encoding="utf-8")
    assert ctl.read_native_config(str(native.path)).ledger == native.ledger
    native.path.write_text(raw.replace('ledger_path = "data/runtime_v3/ledger.sqlite3"',
                                      'ledger_path = "."'), encoding="utf-8")
    with pytest.raises(ValueError, match="escapes repository"):
        ctl.read_native_config(str(native.path))
    assert not native.ledger.exists()


def test_config_type_parent_escape_and_link_escape_are_rejected(native, tmp_path):
    raw = native.path.read_text(encoding="utf-8")
    native.path.write_text(raw.replace("max_pending_events = 10", "max_pending_events = true"))
    with pytest.raises(ValueError, match="invalid max_pending_events"):
        ctl.read_native_config(str(native.path))
    native.path.write_text(raw.replace("data/runtime_v3/ledger.sqlite3", "../other.sqlite3"))
    with pytest.raises(ValueError, match="parent"):
        ctl.read_native_config(str(native.path))
    assert not (tmp_path / "data").exists()


def test_only_exact_native_resident_and_owned_cwd_match(native, monkeypatch, tmp_path):
    good = command(native)
    monkeypatch.setattr(ctl, "_ps_lines", lambda: [(111,"1m",good),(222,"1m",good),
        (333,"1m",good.replace("--run", "--dry-run")),
        (444,"1m",command(native,tmp_path / "outside.json"))])
    monkeypatch.setattr(ctl, "proc_cwd", lambda pid: str(tmp_path if pid != 222 else tmp_path / "other"))
    assert [p.pid for p in ctl.find_native_processes(native)] == [111]
    assert ctl._native_report(good + " --run", native) is None
    monkeypatch.setattr(ctl, "proc_cwd", lambda _: None)
    with pytest.raises(ctl.ProcessEnumerationUnavailable, match="소유 미확인"):
        ctl.find_native_processes(native)


def test_native_lease_probe_preserves_stale_json_and_observes_actual_lock(native):
    native.lock.parent.mkdir(parents=True)
    text = json.dumps({"pid": 88888,"boot_id":"resident-" + "ab" * 32})
    native.lock.write_text(text)
    assert ctl.native_lock_is_held(native.lock) is False
    with ctl._native_lifecycle_lease(native, False):
        assert ctl.native_lock_is_held(native.lifecycle / "ctl.lock") is True
    assert native.lock.read_text() == text
    assert ctl.native_lock_is_held(native.lifecycle / "ctl.lock") is False


def test_native_dry_run_is_readonly_and_start_preserves_arma_desire(native, monkeypatch):
    armflag = ctl.ROOT / "data/auto_trade_runtime/autotrade_enabled"
    armflag.parent.mkdir(parents=True)
    armflag.write_text("arm original")
    monkeypatch.setattr(ctl, "load_env_file", lambda *_: pytest.fail("native read secret file"))
    assert ctl.dispatch("bot", "start", args(dry_run=True)) == 0
    assert not native.lifecycle.exists()
    seen = []
    monkeypatch.setattr(ctl, "_spawn", lambda cmd, log, env, dry: seen.append(cmd) or 991)
    assert ctl.dispatch("bot", "start", args()) == 0
    assert native.desired.read_text().strip() == str(native.path)
    assert armflag.read_text() == "arm original"
    report = Path(seen[0][-1])
    assert report.parent == native.lifecycle and report.suffix == ".json"
    assert "--run" in seen[0] and seen[0][seen[0].index("--for") + 1] == "1h"


def test_native_start_held_unknown_and_existing_evidence_block_spawn(native, monkeypatch):
    seen = []
    monkeypatch.setattr(ctl, "_spawn", lambda *_: seen.append(1))
    for held in (True,None):
        monkeypatch.setattr(ctl, "native_lock_is_held", lambda _, value=held: value)
        assert ctl.dispatch("bot", "start", args()) == 2
    monkeypatch.setattr(ctl, "native_lock_is_held", lambda _: False)
    report = native.lifecycle / "resident-existing.json"
    report.write_text("original evidence")
    assert ctl.dispatch("bot", "start", args(native_report=str(report))) == 2
    assert report.read_text() == "original evidence"
    assert not native.desired.exists() and seen == []


def test_native_keepalive_and_restart_preserve_durable_desire_and_failed_stop(native, monkeypatch):
    seen=[]
    monkeypatch.setattr(ctl, "_spawn", lambda *_: seen.append(1) or 1)
    assert ctl.dispatch("bot", "keepalive", args()) == 0
    assert seen == []
    native.desired.write_text(str(native.path) + "\n")
    assert ctl.dispatch("bot", "keepalive", args()) == 0
    assert len(seen) == 1
    original = native.desired.read_bytes()
    monkeypatch.setattr(ctl, "stop_native", lambda *_args, **_kwargs: 1)
    assert ctl.dispatch("bot", "restart", args()) == 1
    assert len(seen) == 1 and native.desired.read_bytes() == original


def test_native_stop_uses_original_report_stopfile_and_never_clears_existing_file(native, monkeypatch):
    native.lifecycle.mkdir(parents=True)
    report = native.lifecycle / "resident-original.json"
    report.write_text("original report")
    proc = ctl.ProcessMatch(444,"1m",command(native,report),str(ctl.ROOT),["cwd"])
    monkeypatch.setattr(ctl, "find_native_processes", lambda _: [proc])
    monkeypatch.setattr(ctl, "pid_alive", lambda _: False)
    monkeypatch.setattr(ctl, "_terminate_pid", lambda *_args, **_kwargs: pytest.fail("unexpected kill"))
    assert ctl.dispatch("bot", "stop", args()) == 0
    stopfile = Path(str(report) + ".stop")
    before = stopfile.read_bytes()
    assert before and report.read_text() == "original report"
    assert ctl.dispatch("bot", "restart", args()) == 2
    assert stopfile.read_bytes() == before


def test_status_reports_independent_arma_native_and_unknown_without_writes(native, monkeypatch, capsys):
    authority(native)
    arm={"kill_entries":False,"kill_epoch":9,"manual_reason":"","kill_reason":""}
    monkeypatch.setattr(ctl,"kill_state",lambda:arm)
    before=native.ledger.read_bytes()
    assert ctl.dispatch("bot","status",args()) == 0
    output=capsys.readouterr().out
    assert "Arm A authority: mode=CLEAR, epoch=9" in output
    assert "mode=KILL_ENTRIES, epoch=3" in output and "불일치" in output
    assert not native.lifecycle.exists() and native.ledger.read_bytes() == before


def test_malformed_native_authority_is_unknown(native, monkeypatch, capsys):
    authority(native,malformed=True)
    monkeypatch.setattr(ctl,"kill_state",lambda:None)
    assert ctl.dispatch("bot","status",args()) == 2
    assert "native v3 durable authority: 미확인" in capsys.readouterr().out
    assert not native.lifecycle.exists()


def test_native_psutil_failure_precedes_all_lifecycle_changes(native, monkeypatch):
    monkeypatch.setattr(ctl,"_IS_WINDOWS",True)
    def unavailable():
        raise ctl.ProcessEnumerationUnavailable("test unavailable")
    monkeypatch.setattr(ctl,"process_enumeration_check",unavailable)
    monkeypatch.setattr(ctl,"_spawn",lambda *_:pytest.fail("spawn on unavailable process enumeration"))
    for action in ("start","stop","restart","status","keepalive"):
        assert ctl.dispatch("bot",action,args()) == 2
    assert not native.lifecycle.exists()


def test_zero_log_lines_never_opens_the_log(tmp_path, monkeypatch):
    path = tmp_path / "log.txt"
    path.write_text("old\ncurrent\n", encoding="utf-8")
    def forbidden_open(*_args, **_kwargs):
        pytest.fail("disabled log tail read the file")
    monkeypatch.setattr(Path, "open", forbidden_open)
    assert ctl.log_tail(path, 0) == []
    assert ctl.log_tail(path, -1) == []


def test_large_log_tail_preserves_utf8_and_reads_only_its_bounded_end(tmp_path, monkeypatch):
    path = tmp_path / "large.log"
    expected = ["최근 원문 가나다", "last incomplete line"]
    with path.open("wb") as stream:
        stream.seek(24 << 20)
        stream.write(("old\n" + "\r\n".join(expected)).encode("utf-8"))
    real_open = Path.open
    observed_bytes = 0
    class BoundedLog:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def seek(self, *args):
            return self.stream.seek(*args)
        def read(self, size=-1):
            nonlocal observed_bytes
            assert size >= 0, "unbounded logfile read"
            chunk = self.stream.read(size)
            observed_bytes += len(chunk)
            assert observed_bytes <= ctl.LOG_TAIL_MAX_BYTES
            return chunk
    def open_log(target, *args, **kwargs):
        stream = real_open(target, *args, **kwargs)
        return BoundedLog(stream) if target == path else stream
    monkeypatch.setattr(Path, "open", open_log)
    assert ctl.log_tail(path, 2) == expected
    assert observed_bytes < path.stat().st_size


def test_log_tail_reports_an_overlong_fragment_instead_of_a_partial_line(tmp_path):
    path = tmp_path / "fragment.log"
    with path.open("wb") as stream:
        stream.seek(2 * ctl.LOG_TAIL_MAX_BYTES)
        stream.write(b"fragment-without-line-boundary")
    result = ctl.log_tail(path, 1)
    assert len(result) == 1
    assert "tail 범위 제한" in result[0]
    assert "fragment-without-line-boundary" not in result[0]
