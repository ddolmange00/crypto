use super::*;
use std::process::Command;
use std::time::Duration;

fn limits() -> ControlReadLimits {
    ControlReadLimits {
        max_file_bytes: 1 << 20,
        max_rows: 8,
        max_text_bytes: 4096,
        max_single_text_bytes: 1024,
        busy_timeout: Duration::from_millis(50),
    }
}

// Use the authorized writer itself: no Rust write API or parallel inbox owner is created.
fn fixture(root: &Path, malformed: bool) -> PathBuf {
    let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap();
    let python = repo.join(".venv-win/Scripts/python.exe");
    let script = r#"
import sys
from pathlib import Path
import crypto_contracts.operator_inbox as writer
root=Path(sys.argv[1])
for nonce,mode,at in [('old','KILL_CLEAR',5),('clear','KILL_CLEAR',10),
                       ('future','KILL_FLATTEN',30),('later','KILL_ENTRIES',20)]:
    writer.time.time_ns=lambda at=at: at*1000
    writer.operator_command(mode,'original '+nonce,'native-control-test',data_root=root,nonce=nonce)
if sys.argv[2]=='bad':
    import sqlite3
    with sqlite3.connect(writer.inbox_path(root)) as db:
        db.execute("UPDATE operator_command SET requested_by=NULL WHERE seq=2")
"#;
    let output = Command::new(python)
        .args(["-c", script])
        .arg(root)
        .arg(if malformed { "bad" } else { "ok" })
        .env("PYTHONPATH", repo.join("python/src"))
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    root.join("runtime_v3/control_inbox.sqlite3")
}

#[test]
fn original_typed_prefix_is_replayed_until_native_cursor_is_durable() {
    let dir = tempfile::tempdir().unwrap();
    let path = fixture(dir.path(), false);
    let before = std::fs::read(&path).unwrap();
    let reader = ControlReader::new(path.clone(), limits());
    let read = reader.read_after(None, Ts(10), Ts(20));
    assert_eq!(read.status, ControlStatus::Readable);
    assert_eq!(read.commands.len(), 1);
    assert_eq!(
        (
            read.commands[0].seq,
            read.commands[0].nonce.as_str(),
            read.commands[0].reason.as_str()
        ),
        (2, "clear", "original clear")
    );
    assert_eq!(read.deferred_sequence, Some(3));
    assert_eq!(reader.read_after(None, Ts(10), Ts(20)), read);
    let later = reader.read_after(Some(2), Ts(10), Ts(30));
    assert_eq!(
        later
            .commands
            .iter()
            .map(|c| (c.seq, c.command))
            .collect::<Vec<_>>(),
        vec![
            (3, OperatorCommandKind::KillFlatten),
            (4, OperatorCommandKind::KillEntries)
        ]
    );
    assert_eq!(std::fs::read(path).unwrap(), before);
    assert!(matches!(
        reader.read_after(Some(9), Ts(10), Ts(30)).status,
        ControlStatus::Unreadable { .. }
    ));
}

#[test]
fn bounded_backlog_and_unreadable_never_invent_a_release_or_cursor() {
    let dir = tempfile::tempdir().unwrap();
    let path = fixture(dir.path(), false);
    let reader = ControlReader::new(
        path,
        ControlReadLimits {
            max_rows: 1,
            ..limits()
        },
    );
    let read = reader.read_after(None, Ts(10), Ts(30));
    assert_eq!(read.commands.len(), 1);
    assert!(read.more_pending);
    let missing = dir.path().join("missing.sqlite3");
    let absent = ControlReader::new(missing.clone(), limits()).read_after(None, Ts(10), Ts(30));
    assert_eq!(
        absent.status,
        ControlStatus::Unreadable {
            reason: "inbox_missing".into()
        }
    );
    assert!(absent.commands.is_empty());
    assert!(!missing.exists());
    let bad_dir = tempfile::tempdir().unwrap();
    let bad = ControlReader::new(fixture(bad_dir.path(), true), limits()).read_after(
        None,
        Ts(10),
        Ts(30),
    );
    assert_eq!(
        bad.status,
        ControlStatus::Unreadable {
            reason: "inbox_column_type".into()
        }
    );
    assert!(bad.commands.is_empty());
}
