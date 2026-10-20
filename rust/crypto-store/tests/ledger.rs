//! Decision ledger tests (PLAN I32 C80-05; STRATEGY.md T116 · T117; ARCHITECTURE.md §5-7 chain,
//! §6-2 writer, §6-4 recovery, §3-7 watermarks). Every test works in its own temporary directory;
//! no repository data store is opened.
use std::error::Error;
use std::fs;
use std::io;
use std::path::Path;

use crypto_domain::canonical::encode_canonical;
use crypto_domain::fingerprint::{DecisionChain, RunKey, transition_digest};
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_store::ledger::{
    CheckpointFile, LedgerError, LedgerOptions, LedgerPolicy, LedgerReader, LedgerRow,
    LedgerWriter, LockOwner, ROW_PAYLOAD_LIMIT_BYTES, TransitionRecord, Watermark,
};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight, RetentionError};
use rusqlite::{Connection, OpenFlags};
use serde_json::{Value, json};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

const GIB: u64 = 1 << 30;
const T0: i64 = 1_790_000_000_000_000;

struct FakeFree(u64);

impl FreeSpaceProbe for FakeFree {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

fn run_key(byte: u8) -> RunKey {
    RunKey(Digest32([byte; 32]))
}

fn options_with(policy: LedgerPolicy, free: u64, genesis: RunKey) -> LedgerOptions {
    LedgerOptions {
        genesis,
        owner: LockOwner::current("boot-test"),
        policy,
        preflight: Preflight {
            min_free: ByteSize(10 * GIB),
            write_multiplier: DecimalMilli(1500),
        },
        free_space: Box::new(FakeFree(free)),
    }
}

fn open_writer(path: &Path) -> Result<LedgerWriter, LedgerError> {
    LedgerWriter::open(
        path,
        options_with(LedgerPolicy::default(), 100 * GIB, run_key(7)),
    )
}

fn record(kind: K, offset: i64, payload: Value) -> TransitionRecord {
    TransitionRecord {
        kind,
        available_at: Ts(T0 + offset),
        payload,
    }
}

fn read_all(path: &Path) -> Result<Vec<LedgerRow>, LedgerError> {
    LedgerReader::open(path, &LedgerPolicy::default())?
        .rows_after(0)
        .collect()
}

fn checkpoint_file() -> CheckpointFile {
    let sha256 = Digest32([9; 32]);
    CheckpointFile {
        path: format!("data/runtime_v3/checkpoints/{}.arrow.zst", sha256.to_hex()),
        sha256,
        bytes: 1234,
    }
}

/// §5-7 recomputed from the domain API, independent of the store code: `seq_n` = ordinal of
/// the non-checkpoint rows. Returns the head after each row.
fn recompute_chain(rows: &[LedgerRow], genesis: &RunKey) -> Result<Vec<Digest32>, Box<dyn Error>> {
    let mut chain = DecisionChain::genesis(genesis);
    let mut ordinal = 0;
    let mut heads = Vec::new();
    for row in rows {
        if row.kind != K::Checkpoint {
            ordinal += 1;
            let transition = json!({
                "available_at": row.available_at.0,
                "kind": serde_json::to_value(row.kind)?,
                "payload": row.payload_value()?,
            });
            chain.push(ordinal, transition_digest(&transition)?)?;
        }
        assert_eq!(row.chain_seq, ordinal, "chain_seq of row {}", row.seq);
        heads.push(chain.head);
    }
    Ok(heads)
}

#[test]
fn appended_rows_stream_in_seq_order_with_the_section_5_7_chain() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    let level = json!({"track": 3, "note": "zone ☆"});
    writer.append(
        &[
            record(K::LevelEvent, 0, level.clone()),
            record(K::OrderIntent, 0, json!({"qty_e8": 5})),
        ],
        Watermark::W0,
    )?;
    writer.append(
        &[record(K::ProtectionMoved, 60, json!({"stop_e8": 9}))],
        Watermark::W0,
    )?;
    let receipt = writer.append_checkpoint(checkpoint_file(), Ts(T0 + 60), Watermark::W0)?;
    writer.append(
        &[record(K::FillObserved, 120, json!({"px_e8": 1}))],
        Watermark::W0,
    )?;

    let rows = read_all(&path)?;
    let seqs: Vec<u64> = rows.iter().map(|row| row.seq).collect();
    assert_eq!(seqs, vec![1, 2, 3, 4, 5]);
    assert_eq!(
        rows[0].payload.as_bytes(),
        encode_canonical(&level)?.as_slice()
    );
    let heads = recompute_chain(&rows, &run_key(7))?;
    let stored: Vec<Digest32> = rows.iter().map(|row| row.chain_head).collect();
    assert_eq!(stored, heads);
    let checkpoint = rows[3].checkpoint().ok_or("checkpoint row")?;
    assert_eq!((checkpoint.chain.seq, checkpoint.chain.head), (3, heads[2]));
    assert_eq!(checkpoint.state, Some(checkpoint_file()));
    assert_eq!(receipt.mark.map(|mark| mark.seq), Some(3));
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?, writer.tail());
    // Ledger seq 5, chained ordinal 4: the checkpoint row does not advance the chain.
    assert_eq!(
        (writer.tail().last_seq, writer.tail().chain.last_seq),
        (5, 4)
    );
    Ok(())
}

#[test]
fn checkpoint_position_does_not_change_the_chain() -> TestResult {
    let dir = TempDir::new()?;
    let transitions = [
        record(K::LevelEvent, 0, json!({"n": 1})),
        record(K::OrderIntent, 0, json!({"n": 2})),
        record(K::FillObserved, 60, json!({"n": 3})),
        record(K::ProtectionMoved, 120, json!({"n": 4})),
    ];
    // Checkpoint after transition `at` (None = no checkpoint).
    let mut results = Vec::new();
    for (index, at) in [None, Some(1), Some(3)].into_iter().enumerate() {
        let path = dir.path().join(format!("l{index}/ledger.sqlite3"));
        let mut writer = open_writer(&path)?;
        for (n, transition) in transitions.iter().enumerate() {
            writer.append(std::slice::from_ref(transition), Watermark::W0)?;
            if at == Some(n + 1) {
                writer.append_checkpoint(checkpoint_file(), Ts(T0), Watermark::W0)?;
            }
        }
        let chained: Vec<(u64, Digest32)> = read_all(&path)?
            .into_iter()
            .filter(LedgerRow::is_chained)
            .map(|row| (row.chain_seq, row.chain_head))
            .collect();
        results.push((writer.tail().chain, chained));
    }
    assert_eq!(results[0].0.last_seq, 4);
    assert!(
        results.iter().all(|result| *result == results[0]),
        "{results:?}"
    );
    Ok(())
}

#[test]
fn t116_payload_above_16_kib_is_refused_and_the_digest_path_carries_it() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    let big = record(K::MapRevision, 0, json!({"zones": "z".repeat(17 * 1024)}));
    match writer.append(std::slice::from_ref(&big), Watermark::W0) {
        Err(LedgerError::PayloadTooLarge { bytes, limit, .. }) => {
            assert!(bytes > limit && limit == ROW_PAYLOAD_LIMIT_BYTES);
        }
        other => return Err(format!("expected PayloadTooLarge, got {other:?}").into()),
    }
    assert_eq!(writer.tail().last_seq, 0);
    assert!(read_all(&path)?.is_empty());

    let digest_record = writer.externalize(&big, Watermark::W0)?;
    writer.append(&[digest_record], Watermark::W0)?;
    let rows = read_all(&path)?;
    let reference = rows[0].external_payload().ok_or("digest row")?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let content = reader.read_external_payload(&reference)?;
    assert_eq!(content, encode_canonical(&big.payload)?);

    // A digest row whose content file is absent is never committed ahead of its content.
    let mut dangling = rows[0].payload_value()?;
    dangling["external_payload"]["sha256"] = json!(Digest32([1; 32]).to_hex());
    let refused = writer.append(&[record(K::MapRevision, 1, dangling)], Watermark::W0);
    assert!(
        matches!(refused, Err(LedgerError::Io { .. })),
        "{refused:?}"
    );
    assert_eq!(writer.tail().last_seq, 1);
    Ok(())
}

#[test]
fn t116_checked_cold_ledger_keeps_absent_origin_blob_membership_hash_bytes_and_policy_fence()
-> TestResult {
    use crypto_domain::canonical::encode_hex;
    use crypto_store::lake::ZoneCap;
    use crypto_store::retention::{
        COLD_REPLICA_FILE, COLD_REPLICA_FORMAT, CheckedColdReplica, ColdReplicaBudget,
        ColdReplicaFile, ColdReplicaReceipt, ColdReplicaRoot,
    };
    use sha2::{Digest, Sha256};
    use std::sync::Arc;

    let dir = TempDir::new()?;
    let origin = dir.path().join("original");
    fs::create_dir_all(&origin)?;
    let origin = fs::canonicalize(origin)?;
    let path = origin.join("ledger.sqlite3");
    let big = record(K::MapRevision, 0, json!({"zones":"z".repeat(17 * 1024)}));
    let mut writer = open_writer(&path)?;
    let digest_record = writer.externalize(&big, Watermark::W0)?;
    writer.append(&[digest_record], Watermark::W0)?;
    let expected_tail = writer.tail();
    let reference = read_all(&path)?[0]
        .external_payload()
        .ok_or("original digest reference")?;
    drop(writer);
    // The fixture closes every SQL connection before copying its small coherent database.
    // This is not a runtime backup publisher or authority to copy an active WAL database.
    assert!(!origin.join("ledger.sqlite3-wal").exists());
    assert!(!origin.join("ledger.sqlite3-shm").exists());
    let blob =
        crypto_store::ledger::blob_path(&crypto_store::ledger::blob_dir_of(&path), &reference);
    let cold = dir.path().join("cold 한글 space %#");
    fs::create_dir_all(cold.join("ledger"))?;
    let mut receipt = ColdReplicaReceipt {
        format: COLD_REPLICA_FORMAT.into(),
        roots: vec![ColdReplicaRoot {
            origin_root: origin.clone(),
            replica_path: "ledger".into(),
        }],
        files: vec![],
    };
    for source in [&path, &blob] {
        let relative = source.strip_prefix(&origin)?;
        let target = cold.join("ledger").join(relative);
        fs::create_dir_all(target.parent().ok_or("replica parent")?)?;
        fs::copy(source, &target)?;
        let bytes = fs::read(&target)?;
        receipt.files.push(ColdReplicaFile {
            root: 0,
            path: relative
                .to_str()
                .ok_or("UTF-8 fixture path")?
                .replace('\\', "/"),
            bytes: bytes.len() as u64,
            sha256: encode_hex(&Sha256::digest(bytes)),
        });
    }
    let policy = LedgerPolicy::default();
    let zone = ZoneCap {
        zone: "Z1".into(),
        cap_bytes: GIB,
    };
    let preflight = Preflight {
        min_free: ByteSize(10 * GIB),
        write_multiplier: DecimalMilli(1500),
    };
    let read_checked =
        |receipt: &ColdReplicaReceipt| -> Result<Arc<CheckedColdReplica>, Box<dyn Error>> {
            let bytes = encode_canonical(&serde_json::to_value(receipt)?)?;
            fs::write(cold.join(COLD_REPLICA_FILE), &bytes)?;
            Ok(Arc::new(CheckedColdReplica::read(
                &cold,
                std::slice::from_ref(&origin),
                &encode_hex(&Sha256::digest(bytes)),
                &ColdReplicaBudget {
                    max_receipt_bytes: policy.max_bytes_per_commit,
                    max_files: policy.max_rows_per_commit,
                    max_file_bytes: policy.max_external_payload_bytes,
                    max_text_bytes: policy.max_bytes_per_commit as usize,
                    zone: &zone,
                    preflight: &preflight,
                    free_space: &FakeFree(100 * GIB),
                },
            )?))
        };
    let checked = read_checked(&receipt)?;
    assert!(origin.starts_with(fs::canonicalize(dir.path())?));
    fs::rename(&origin, dir.path().join("retained-original"))?;
    assert!(!origin.exists());
    assert!(LedgerReader::open(&path, &policy).is_err());
    let native_payload = encode_canonical(&big.payload)?;
    let sidecar_names = || -> Result<Vec<&'static str>, Box<dyn Error>> {
        let mut found = Vec::new();
        for name in ["ledger.sqlite3-wal", "ledger.sqlite3-shm"] {
            if cold.join("ledger").join(name).try_exists()? {
                found.push(name);
            }
        }
        Ok(found)
    };
    assert!(
        sidecar_names()?.is_empty(),
        "fixture has no pre-open SQLite sidecars"
    );
    let reader = LedgerReader::open_with_cold_replica(&path, &policy, Arc::clone(&checked))?;
    assert!(
        sidecar_names()?.is_empty(),
        "native checked cold SQL open created sidecars: {:?}",
        sidecar_names()?
    );
    let physical_db = checked.read_file(&path)?;
    let mut header = [0_u8; 20];
    io::Read::read_exact(&mut fs::File::open(&physical_db)?, &mut header)?;
    assert_eq!(&header[..16], b"SQLite format 3\0");
    assert_eq!(
        &header[18..20],
        &[2, 2],
        "the native file retains WAL read/write versions"
    );
    // Observe the actual SQLite immutable connection mode without exposing another runtime API.
    // The independently built URI is fixture-only; the native reader above supplies schema,
    // membership, blob and chain validation through the single production cold path.
    let physical_text = physical_db.to_str().ok_or("UTF-8 cold SQL path")?;
    let physical_text = physical_text
        .strip_prefix("\\\\?\\")
        .unwrap_or(physical_text)
        .replace('\\', "/");
    let mut filename = String::new();
    for byte in physical_text.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'/' | b':' | b'-' | b'_' | b'.' | b'~') {
            filename.push(char::from(byte));
        } else {
            use std::fmt::Write;
            write!(&mut filename, "%{byte:02X}")?;
        }
    }
    let separator = if filename.starts_with('/') { "" } else { "/" };
    let connection = Connection::open_with_flags(
        format!("file://{separator}{filename}?mode=ro&immutable=1"),
        OpenFlags::SQLITE_OPEN_READ_ONLY
            | OpenFlags::SQLITE_OPEN_NO_MUTEX
            | OpenFlags::SQLITE_OPEN_URI,
    )?;
    let mode: String = connection.pragma_query_value(None, "journal_mode", |row| row.get(0))?;
    let auto_vacuum: i64 = connection.pragma_query_value(None, "auto_vacuum", |row| row.get(0))?;
    assert!(
        mode.eq_ignore_ascii_case("delete") || mode.eq_ignore_ascii_case("wal"),
        "{mode}"
    );
    assert_eq!(auto_vacuum, 0);
    eprintln!(
        "native cold SQL: header_versions={:?}, connection_journal_mode={mode}, auto_vacuum={auto_vacuum}",
        &header[18..20]
    );
    drop(connection);
    assert!(sidecar_names()?.is_empty());
    assert_eq!(reader.read_external_payload(&reference)?, native_payload);
    assert_eq!(reader.verify()?, expected_tail);
    let mut unreceipted = reference;
    unreceipted.sha256 = Digest32([1; 32]);
    assert!(
        matches!(
            reader.read_external_payload(&unreceipted),
            Err(LedgerError::Budget(_))
        ),
        "a blob absent from the pinned membership cannot use a sibling/hot fallback"
    );
    let mut small = policy;
    small.max_external_payload_bytes = reference.bytes - 1;
    let bounded = LedgerReader::open_with_cold_replica(&path, &small, Arc::clone(&checked))?;
    let refusal = bounded.read_external_payload(&reference);
    assert!(
        matches!(refusal, Err(LedgerError::ExternalPayload { ref reason, .. })
        if reason == "declared payload exceeds reader policy"),
        "{refusal:?}"
    );
    assert!(bounded.verify().is_err());
    assert!(
        matches!(bounded.read_external_payload(&unreceipted),
        Err(LedgerError::ExternalPayload { ref reason, .. })
        if reason == "declared payload exceeds reader policy"),
        "the allocation bound is checked before any unreceipted path lookup"
    );
    drop(bounded);
    let physical_blob = checked.read_file(&blob)?;
    let retained = dir.path().join("retained-blob");
    fs::rename(&physical_blob, &retained)?;
    assert!(reader.read_external_payload(&reference).is_err());
    assert!(reader.verify().is_err());
    fs::rename(&retained, &physical_blob)?;
    let mut changed = native_payload.clone();
    changed[0] ^= 1;
    fs::write(&physical_blob, &changed)?;
    assert!(
        reader.read_external_payload(&reference).is_err(),
        "original receipt SHA mismatch"
    );
    drop(reader);
    assert!(
        sidecar_names()?.is_empty(),
        "native checked cold SQL readers dropped but sidecars remain: {:?}",
        sidecar_names()?
    );
    // Even a newly pinned replica receipt cannot rewrite the native ledger's blob identity.
    receipt.files[1].sha256 = encode_hex(&Sha256::digest(&changed));
    let changed_receipt = read_checked(&receipt)?;
    let changed_reader = LedgerReader::open_with_cold_replica(&path, &policy, changed_receipt)?;
    assert!(
        matches!(
            changed_reader.read_external_payload(&reference),
            Err(LedgerError::ExternalPayload { .. })
        ),
        "native blob SHA mismatch"
    );
    assert!(changed_reader.verify().is_err());
    drop(changed_reader);
    changed.pop();
    fs::write(&physical_blob, &changed)?;
    receipt.files[1].bytes = changed.len() as u64;
    receipt.files[1].sha256 = encode_hex(&Sha256::digest(&changed));
    let shorter_receipt = read_checked(&receipt)?;
    let shorter_reader = LedgerReader::open_with_cold_replica(&path, &policy, shorter_receipt)?;
    assert!(
        matches!(
            shorter_reader.read_external_payload(&reference),
            Err(LedgerError::ExternalPayload { .. })
        ),
        "native declared byte mismatch"
    );
    assert!(shorter_reader.verify().is_err());
    drop(shorter_reader);
    assert!(sidecar_names()?.is_empty());
    // Physical WAL/SHM presence is a hard refusal, even when the receipted main DB still
    // matches. Retain each fixture sidecar outside the replica instead of deleting it.
    for suffix in ["-wal", "-shm"] {
        let sidecar = cold.join("ledger").join(format!("ledger.sqlite3{suffix}"));
        fs::write(&sidecar, b"unapplied fixture sidecar")?;
        let refused = LedgerReader::open_with_cold_replica(&path, &policy, Arc::clone(&checked));
        assert!(
            matches!(refused,
            Err(LedgerError::NotALedger { ref reason, .. })
            if reason.contains("standalone database without WAL/SHM sidecars")),
            "{suffix} must not be silently ignored"
        );
        assert!(sidecar.try_exists()?);
        assert!(sidecar.starts_with(&cold));
        fs::rename(
            sidecar,
            dir.path().join(format!("retained-sidecar{suffix}")),
        )?;
    }
    assert!(sidecar_names()?.is_empty());
    Ok(())
}

#[test]
fn second_writer_is_refused_and_a_reopen_continues_seq_and_chain() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut first = open_writer(&path)?;
    first.append(&[record(K::OrderIntent, 0, json!({"a": 1}))], Watermark::W0)?;
    let tail = first.tail();
    assert!(matches!(
        open_writer(&path),
        Err(LedgerError::WriterBusy { .. })
    ));
    drop(first);

    let mut reopened = open_writer(&path)?;
    assert_eq!(reopened.tail(), tail);
    let receipt = reopened.append(&[record(K::OrderIntent, 1, json!({"a": 2}))], Watermark::W0)?;
    assert_eq!(receipt.seqs, Some((2, 2)));
    let rows = read_all(&path)?;
    assert_eq!(
        rows.last().map(|row| row.chain_head),
        recompute_chain(&rows, &run_key(7))?.last().copied()
    );
    Ok(())
}

#[test]
fn reopen_with_another_genesis_run_key_is_refused() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    drop(open_writer(&path)?);
    let other = LedgerWriter::open(
        &path,
        options_with(LedgerPolicy::default(), 100 * GIB, run_key(8)),
    );
    assert!(
        matches!(other, Err(LedgerError::GenesisMismatch { .. })),
        "{:?}",
        other.err()
    );
    Ok(())
}

#[test]
fn open_refuses_a_ledger_whose_stored_row_no_longer_matches_the_chain() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    writer.append(
        &[
            record(K::OrderIntent, 0, json!({"qty_e8": 1})),
            record(K::OrderIntent, 0, json!({"qty_e8": 2})),
            record(K::OrderIntent, 0, json!({"qty_e8": 3})),
        ],
        Watermark::W0,
    )?;
    drop(writer);
    // Tamper outside the writer: remove the guard trigger, alter row 2 (canonical, valid JSON),
    // then restore the trigger so only the chain can tell.
    let raw = Connection::open(&path)?;
    raw.execute_batch(
        "DROP TRIGGER ledger_append_only_update; \
         UPDATE ledger SET payload = '{\"qty_e8\":20}' WHERE seq = 2; \
         CREATE TRIGGER ledger_append_only_update BEFORE UPDATE ON ledger \
             BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;",
    )?;
    drop(raw);
    match open_writer(&path) {
        Err(LedgerError::Corrupt { seq, .. }) => assert_eq!(seq, 2),
        other => return Err(format!("expected Corrupt at seq 2, got {:?}", other.err()).into()),
    }
    Ok(())
}

/// SQL statement shapes that change or remove rows, as uppercase token sequences (`*` = any one).
const FORBIDDEN_SQL: &[&[&str]] = &[
    &["UPDATE", "*", "SET"],
    &["DELETE", "FROM"],
    &["INSERT", "OR"],
    &["REPLACE", "INTO"],
    &["ON", "CONFLICT"],
    &["DROP", "TABLE"],
    &["DROP", "TRIGGER"],
    &["ALTER", "TABLE"],
    &["VACUUM"],
];

#[test]
fn ledger_source_has_no_row_changing_statement_and_triggers_abort_them() -> TestResult {
    let module = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/ledger");
    let mut scanned = 0;
    for entry in fs::read_dir(&module)? {
        let path = entry?.path();
        let text = fs::read_to_string(&path)?.to_uppercase();
        let tokens: Vec<&str> = text
            .split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
            .filter(|token| !token.is_empty())
            .collect();
        for pattern in FORBIDDEN_SQL {
            let hit = tokens.windows(pattern.len()).any(|window| {
                window
                    .iter()
                    .zip(pattern.iter())
                    .all(|(token, want)| *want == "*" || token == want)
            });
            assert!(!hit, "{} contains {:?}", path.display(), pattern);
        }
        scanned += 1;
    }
    assert!(scanned >= 5, "scanned {scanned} files");

    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    writer.append(&[record(K::OrderIntent, 0, json!({"a": 1}))], Watermark::W0)?;
    let raw = Connection::open(&path)?;
    for statement in [
        "DELETE FROM ledger WHERE seq = 1",
        "UPDATE ledger SET available_at_us = 0",
        "DELETE FROM ledger_meta",
    ] {
        let error = raw.execute(statement, []).err().ok_or(statement)?;
        assert!(
            error.to_string().contains("append-only"),
            "{statement}: {error}"
        );
    }
    Ok(())
}

#[test]
fn partial_chain_marks_fall_every_interval_with_the_running_chain() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let policy = LedgerPolicy {
        partial_chain_interval: 3,
        ..LedgerPolicy::default()
    };
    let mut writer = LedgerWriter::open(&path, options_with(policy, 100 * GIB, run_key(7)))?;
    let p = |n: i64| record(K::LevelEvent, n, json!({ "n": n }));
    let first = writer.append(&[p(1), p(2)], Watermark::W0)?;
    let second = writer.append(&[p(3), p(4)], Watermark::W0)?;
    let third = writer.append(&[p(5), p(6), p(7)], Watermark::W0)?;
    assert_eq!(first.mark, None);
    assert_eq!(second.seqs, Some((3, 5)));
    assert_eq!(third.seqs, Some((6, 9)));

    let rows = read_all(&path)?;
    let heads = recompute_chain(&rows, &run_key(7))?;
    let reader = LedgerReader::open(&path, &policy)?;
    let marks: Vec<(u64, u64, Digest32, bool)> = reader
        .checkpoints()?
        .into_iter()
        .map(|(seq, record)| {
            (
                seq,
                record.chain.seq,
                record.chain.head,
                record.state.is_none(),
            )
        })
        .collect();
    assert_eq!(marks, vec![(5, 4, heads[3], true), (9, 7, heads[7], true)]);
    assert_eq!(
        second.mark.map(|mark| (mark.seq, mark.head)),
        Some((4, heads[3]))
    );
    Ok(())
}

#[test]
fn watermark_w4_sheds_p2_p3_and_keeps_p0_p1_and_capability_rows() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer =
        LedgerWriter::open(&path, options_with(LedgerPolicy::default(), 0, run_key(7)))?;
    let shed = writer.append(&[record(K::LevelEvent, 0, json!({"a": 1}))], Watermark::W4);
    assert!(
        matches!(
            shed,
            Err(LedgerError::LaneShed {
                kind: K::LevelEvent,
                ..
            })
        ),
        "{shed:?}"
    );
    let checkpoint = writer.append_checkpoint(checkpoint_file(), Ts(T0), Watermark::W5);
    assert!(
        matches!(checkpoint, Err(LedgerError::LaneShed { .. })),
        "{checkpoint:?}"
    );
    // Zero free bytes: P0/P1 are never gated by free space, capability rows record the step.
    writer.append(
        &[
            record(K::ProtectionMoved, 0, json!({"stop_e8": 1})),
            record(K::FillObserved, 0, json!({"px_e8": 2})),
            record(
                K::CapabilityDegraded,
                0,
                json!({"subject": "STORAGE", "step": "W4"}),
            ),
        ],
        Watermark::W4,
    )?;
    // Below W4 a P2 row passes the StorageBudget preflight first.
    let budget = writer.append(
        &[record(K::ScenarioCreated, 0, json!({"b": 1}))],
        Watermark::W0,
    );
    assert!(
        matches!(
            budget,
            Err(LedgerError::Budget(
                RetentionError::InsufficientSpace { .. }
            ))
        ),
        "{budget:?}"
    );
    assert_eq!(writer.tail().last_seq, 3);
    Ok(())
}

#[test]
fn t117_p0_commit_proceeds_beside_bulk_writes_open_readers_and_wal_truncate() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    let bound = LedgerPolicy::default().max_rows_per_commit;
    let bulk: Vec<TransitionRecord> = (0..bound as i64)
        .map(|n| {
            record(
                K::ScenarioRevised,
                n,
                json!({ "card": n, "pad": "x".repeat(3000) }),
            )
        })
        .collect();
    writer.append(&bulk, Watermark::W0)?;
    let mut over = bulk.clone();
    over.push(record(K::ScenarioRevised, 0, json!({"card": -1})));
    let refused = writer.append(&over, Watermark::W0);
    assert!(
        matches!(refused, Err(LedgerError::BatchTooLarge { .. })),
        "{:?}",
        refused.err()
    );
    writer.append_checkpoint(checkpoint_file(), Ts(T0), Watermark::W0)?;

    // An audit reader holds a read snapshot: the WAL truncate reports busy without waiting.
    let snapshot = Connection::open_with_flags(&path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    snapshot.execute_batch("BEGIN")?;
    let before: i64 = snapshot.query_row("SELECT max(seq) FROM ledger", [], |row| row.get(0))?;
    assert!(writer.try_truncate_wal()?.busy);

    let receipt = writer.append(
        &[record(K::ProtectionMoved, 0, json!({"stop_e8": 7}))],
        Watermark::W0,
    )?;
    let p0_seq = receipt.seqs.ok_or("seq")?.0;
    assert_eq!(p0_seq, before as u64 + 1);
    let visible = LedgerReader::open(&path, &LedgerPolicy::default())?
        .rows_after(before as u64)
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        visible.iter().map(|row| row.kind).collect::<Vec<_>>(),
        vec![K::ProtectionMoved]
    );
    snapshot.execute_batch("COMMIT")?;
    drop(snapshot);
    assert!(!writer.try_truncate_wal()?.busy);
    Ok(())
}

fn write_crash_image(
    root: &Path,
    name: &str,
    database: &[u8],
    wal: &[u8],
) -> Result<std::path::PathBuf, Box<dyn Error>> {
    let path = root.join(name).join("ledger.sqlite3");
    fs::create_dir_all(root.join(name))?;
    fs::write(&path, database)?;
    fs::write(root.join(name).join("ledger.sqlite3-wal"), wal)?;
    Ok(path)
}

#[test]
fn torn_wal_tail_reopens_at_the_last_complete_batch() -> TestResult {
    let dir = TempDir::new()?;
    let live = dir.path().join("live/ledger.sqlite3");
    let mut writer = open_writer(&live)?;
    writer.append(
        &[
            record(K::OrderIntent, 0, json!({"a": 1})),
            record(K::FillObserved, 0, json!({"b": 2})),
        ],
        Watermark::W0,
    )?;
    let after_first = writer.tail();
    writer.append(
        &[record(K::ProtectionMoved, 1, json!({"c": 3}))],
        Watermark::W0,
    )?;

    // Crash images while the writer is still open: database + WAL, intact (control) and with
    // the last WAL frame torn.
    let database = fs::read(&live)?;
    let wal = fs::read(dir.path().join("live/ledger.sqlite3-wal"))?;
    let intact = write_crash_image(dir.path(), "intact", &database, &wal)?;
    let torn = write_crash_image(dir.path(), "torn", &database, &wal[..wal.len() - 10])?;
    drop(writer);

    assert_eq!(open_writer(&intact)?.tail().last_seq, 3);
    let mut recovered = open_writer(&torn)?;
    assert_eq!(recovered.tail(), after_first);
    let receipt = recovered.append(
        &[record(K::ProtectionMoved, 2, json!({"c": 4}))],
        Watermark::W0,
    )?;
    assert_eq!(receipt.seqs, Some((3, 3)));
    Ok(())
}

#[test]
fn records_outside_the_canonical_contract_are_refused_without_a_write() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    for bad in [
        record(K::OrderIntent, 0, json!({"qty": 1.5})),
        record(K::OrderIntent, 0, json!([1, 2])),
        record(K::Checkpoint, 0, json!({"chain": null})),
        record(K::SegmentOpened, 0, json!({})),
    ] {
        let kind = bad.kind;
        let result = writer.append(&[record(K::FillObserved, 0, json!({})), bad], Watermark::W0);
        assert!(
            matches!(result, Err(LedgerError::InvalidRecord { .. })),
            "{kind:?}: {result:?}"
        );
    }
    assert_eq!(writer.tail().last_seq, 0);
    let missing = dir.path().join("absent.sqlite3");
    assert!(LedgerReader::open(&missing, &LedgerPolicy::default()).is_err());
    assert!(!missing.exists(), "the reader created a file");
    Ok(())
}

#[test]
fn open_refuses_a_digest_row_whose_content_file_is_gone() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut writer = open_writer(&path)?;
    let big = record(K::MapRevision, 0, json!({"zones": "z".repeat(17 * 1024)}));
    let digest_record = writer.externalize(&big, Watermark::W0)?;
    writer.append(&[digest_record], Watermark::W0)?;
    drop(writer);
    let reference = read_all(&path)?[0].external_payload().ok_or("digest row")?;
    fs::remove_file(crypto_store::ledger::blob_path(
        &crypto_store::ledger::blob_dir_of(&path),
        &reference,
    ))?;
    match open_writer(&path) {
        Err(LedgerError::Corrupt { seq, .. }) => assert_eq!(seq, 1),
        other => return Err(format!("expected Corrupt at seq 1, got {:?}", other.err()).into()),
    }
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert!(matches!(reader.verify(), Err(LedgerError::Corrupt { .. })));
    Ok(())
}

#[test]
fn a_partial_chain_mark_that_does_not_fit_moves_to_the_next_commit() -> TestResult {
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let policy = LedgerPolicy {
        max_rows_per_commit: 3,
        partial_chain_interval: 3,
        ..LedgerPolicy::default()
    };
    let mut writer = LedgerWriter::open(&path, options_with(policy, 100 * GIB, run_key(7)))?;
    let p = |n: i64| record(K::LevelEvent, n, json!({ "n": n }));
    let full = writer.append(&[p(1), p(2), p(3)], Watermark::W0)?;
    assert_eq!((full.seqs, full.mark), (Some((1, 3)), None));
    let next = writer.append(&[p(4)], Watermark::W0)?;
    assert_eq!(next.seqs, Some((4, 5)));
    let rows = read_all(&path)?;
    let kinds: Vec<K> = rows.iter().map(|row| row.kind).collect();
    assert_eq!(
        kinds,
        vec![
            K::LevelEvent,
            K::LevelEvent,
            K::LevelEvent,
            K::Checkpoint,
            K::LevelEvent
        ]
    );
    let mark = rows[3].checkpoint().ok_or("mark")?;
    assert_eq!((mark.chain.seq, mark.chain.head), (3, rows[2].chain_head));
    assert_eq!(next.mark.map(|m| m.seq), Some(3));
    Ok(())
}
