use super::*;
use crypto_domain::strategy_activation::PackageActivation;
use std::time::Duration;

fn golden() -> Vec<u8> {
    format!(r#"{{"active":[{{"content_hash":"{}","ir_hash":"{}","key":{{"id":"REFERENCE","version":"1.0.0"}},"priority":-2,"scenario_tfs":["H1","H4"],"symbols":["BTC","ETH","SOL","XRP","BNB"]}}],"command_id":"original-command","expected_generation":9007199254740993,"expected_kill_epoch":7,"nonce":"original-nonce","requested_at":1234567890123456,"schema":"crypto.v3.package_activation.v1"}}"#,
        "ab".repeat(32), "cd".repeat(32)).into_bytes()
}
const GOLDEN_HASH: &str = "4671070c99ebc29db543043647c5baf9c3d79e4e15d6d929ccd22afd609493d4";
fn limits() -> ActivationReadLimits {
    ActivationReadLimits {
        inbox: InboxReadLimits {
            max_file_bytes: 50 << 20,
            max_rows: 256,
            max_text_bytes: 256 << 10,
            max_single_text_bytes: 8192,
            busy_timeout: Duration::from_millis(50),
        },
        max_request_bytes: 64 << 10,
        max_command_receipts: 4096,
    }
}
fn inbox(path: &Path) -> Connection {
    let db = Connection::open(path).unwrap();
    db.execute_batch("CREATE TABLE operator_command(seq INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')), reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER);").unwrap();
    db.execute_batch(TABLE).unwrap();
    db
}
fn append(db: &Connection, request: &PackageActivation) {
    let body = encode_canonical(&serde_json::to_value(request).unwrap()).unwrap();
    let hash = canonical_digest("crypto.v3.PackageActivation.v1", request)
        .unwrap()
        .to_hex();
    db.execute("INSERT INTO package_activation(command_id,nonce,request_hash,request_body,requested_by,submitted_at_us) VALUES(?1,?2,?3,?4,?5,?6)",
        (&request.command_id, &request.nonce, hash, body, ACTIVATION_CALLER, 2_345_678_901_234_567i64)).unwrap();
}

#[test]
fn python_original_canonical_body_hash_matches_native_serde_and_exact_integer() {
    let body = golden();
    assert_eq!(body.len(), 494);
    let request = decode_original_request(&body, GOLDEN_HASH, 64 << 10).unwrap();
    assert_eq!(request.expected_generation, 9_007_199_254_740_993);
    assert_eq!(request.requested_at, Ts(1_234_567_890_123_456));
    let mut unsorted: serde_json::Value = serde_json::from_slice(&body).unwrap();
    unsorted["active"][0]["symbols"] = serde_json::json!(["BNB", "XRP", "ETH", "SOL", "BTC"]);
    unsorted["active"][0]["scenario_tfs"] = serde_json::json!(["H4", "H1"]);
    let native: PackageActivation = serde_json::from_value(unsorted).unwrap();
    assert_eq!(native, request);
    assert_eq!(
        canonical_digest("crypto.v3.PackageActivation.v1", &native)
            .unwrap()
            .to_hex(),
        GOLDEN_HASH
    );
    assert_eq!(
        encode_canonical(&serde_json::to_value(&native).unwrap()).unwrap(),
        body
    );
}

#[test]
fn typed_prefix_and_byte_budget_preserve_original_kill_and_activation_bytes() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("inbox.sqlite3");
    let db = inbox(&path);
    let first: PackageActivation = serde_json::from_slice(&golden()).unwrap();
    append(&db, &first);
    let mut next = first.clone();
    next.command_id = "next-command".into();
    next.nonce = "next-nonce".into();
    append(&db, &next);
    drop(db);
    let original = std::fs::read(&path).unwrap();
    let mut bounded = limits();
    bounded.inbox.max_rows = 1;
    let rows = read_activation_rows(&path, 0, bounded).unwrap();
    assert!(rows.more_pending);
    assert_eq!(rows.rows[0].request, first);
    assert_eq!(rows.rows[0].transport_seq, 1);
    assert_eq!(
        read_activation_rows(&path, 1, bounded).unwrap().rows[0].request,
        next
    );
    assert!(
        super::super::read_inbox_rows(&path, 0, 0, limits().inbox)
            .unwrap()
            .rows
            .is_empty()
    );
    assert_eq!(std::fs::read(&path).unwrap(), original);
    let mut bytes = limits();
    bytes.inbox.max_text_bytes = 1024;
    bytes.max_request_bytes = 1024;
    let read = read_activation_rows(&path, 0, bytes).unwrap();
    assert_eq!(read.rows.len(), 1);
    assert!(read.more_pending);
}

#[test]
fn transport_identity_caller_tamper_and_full_physical_budget_fail_closed() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("inbox.sqlite3");
    let db = inbox(&path);
    append(&db, &serde_json::from_slice(&golden()).unwrap());
    db.execute(
        "UPDATE package_activation SET requested_by='unallowlisted'",
        [],
    )
    .unwrap();
    assert_eq!(
        read_activation_rows(&path, 0, limits()),
        Err(InboxReadError::Malformed)
    );
    db.execute(
        "UPDATE package_activation SET requested_by=?1,request_hash=?2",
        (ACTIVATION_CALLER, "00".repeat(32)),
    )
    .unwrap();
    assert_eq!(
        read_activation_rows(&path, 0, limits()),
        Err(InboxReadError::Malformed)
    );
    drop(db);
    std::fs::write(format!("{}-journal", path.display()), vec![0; 4096]).unwrap();
    let mut bounded = limits();
    bounded.inbox.max_file_bytes = std::fs::metadata(&path).unwrap().len();
    assert_eq!(
        read_activation_rows(&path, 0, bounded),
        Err(InboxReadError::Budget)
    );
}
