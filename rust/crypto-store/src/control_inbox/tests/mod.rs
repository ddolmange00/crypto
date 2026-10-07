use super::*;

fn limits() -> InboxReadLimits {
    InboxReadLimits {
        max_file_bytes: 1 << 20,
        max_rows: 2,
        max_text_bytes: 1024,
        max_single_text_bytes: 256,
        busy_timeout: Duration::from_millis(50),
    }
}

fn inbox(path: &Path) -> Connection {
    let db = Connection::open(path).unwrap();
    db.execute_batch("CREATE TABLE operator_command (seq INTEGER PRIMARY KEY AUTOINCREMENT,
        nonce TEXT UNIQUE, command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')),
        reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER);").unwrap();
    db
}

fn row(db: &Connection, nonce: &str, time: i64) {
    db.execute(
        "INSERT INTO operator_command(nonce,command,reason,requested_by,requested_at_us)
        VALUES (?1,'KILL_ENTRIES','original reason','test',?2)",
        (nonce, time),
    )
    .unwrap();
}

#[test]
fn readonly_bounded_prefix_preserves_originals_and_durable_cursor() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("inbox.sqlite3");
    let db = inbox(&path);
    row(&db, "old", 5);
    row(&db, "first", 10);
    row(&db, "second", 11);
    row(&db, "third", 12);
    drop(db);
    let before = std::fs::read(&path).unwrap();
    let read = read_inbox_rows(&path, 0, 10, limits()).unwrap();
    assert!(read.more_pending);
    assert_eq!(
        read.rows
            .iter()
            .map(|r| (r.seq, r.nonce.as_str(), r.requested_at_us))
            .collect::<Vec<_>>(),
        vec![(2, "first", 10), (3, "second", 11)]
    );
    assert_eq!(read.rows[0].reason, "original reason");
    assert_eq!(
        read_inbox_rows(&path, 3, 10, limits()).unwrap().rows[0].seq,
        4
    );
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert_eq!(
        read_inbox_rows(&path, 9, 10, limits()),
        Err(InboxReadError::Cursor)
    );
}

#[test]
fn missing_wrong_types_and_budget_fail_without_creating_or_mutating_source() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("missing.sqlite3");
    assert_eq!(
        read_inbox_rows(&path, 0, 0, limits()),
        Err(InboxReadError::Missing)
    );
    assert!(!path.exists());
    let db = inbox(&path);
    db.execute(
        "INSERT INTO operator_command(nonce,command,reason,requested_by,requested_at_us)
        VALUES ('typed','KILL_CLEAR','reason','test','not-an-integer')",
        [],
    )
    .unwrap();
    drop(db);
    assert_eq!(
        read_inbox_rows(&path, 0, 0, limits()),
        Err(InboxReadError::Malformed)
    );
    let tiny = InboxReadLimits {
        max_file_bytes: 1,
        ..limits()
    };
    assert_eq!(
        read_inbox_rows(&path, 0, 0, tiny),
        Err(InboxReadError::Budget)
    );
    let db = Connection::open(&path).unwrap();
    db.execute(
        "UPDATE operator_command SET requested_at_us=10, reason=?1",
        ["x".repeat(257)],
    )
    .unwrap();
    drop(db);
    assert_eq!(
        read_inbox_rows(&path, 0, 0, limits()),
        Err(InboxReadError::Budget)
    );
}

#[test]
fn native_rust_ledger_lock_is_visible_to_ctl_readonly_probe() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("native.lock");
    let file = std::fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&path)
        .unwrap();
    file.try_lock().unwrap();
    let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap();
    let output=std::process::Command::new(repo.join(".venv-win/Scripts/python.exe"))
        .args(["-c","import sys; from pathlib import Path; from scripts.ops.crypto_ctl import native_lock_is_held; print(native_lock_is_held(Path(sys.argv[1])))"])
        .arg(&path).env("PYTHONPATH",repo).output().unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert_eq!(String::from_utf8_lossy(&output.stdout).trim(), "True");
    drop(file);
}
