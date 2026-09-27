//! Ledger writer policy values. Canon-fixed values (16 KiB row limit, §6-2 PRAGMAs) are constants
//! in [`super::schema`]; the values below are `# unverified initial` with their source on the
//! field (I34 measurement locks them, ARCHITECTURE.md §5-10: "근거 없는 지연 숫자를 정본에 박지
//! 않는다"). The runtime may override them; [`LedgerPolicy::validate`] refuses nonsense.
use std::time::Duration;

use super::error::LedgerError;
use super::schema::ROW_PAYLOAD_LIMIT_BYTES;

const MIB: u64 = 1 << 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LedgerPolicy {
    /// Rows per commit (one append batch). `# unverified initial` 256 — source
    /// `docs/research/2026-09-23-scenario-first-v3/08_data_lifecycle.md` §3-3 "1 commit ≤ 256행
    /// 또는 1MB(가정)". Bounds how long a non-P0 commit holds the write lock ahead of a P0 (T117).
    pub max_rows_per_commit: usize,
    /// Payload bytes per commit. `# unverified initial` 1 MiB — same source as above.
    pub max_bytes_per_commit: u64,
    /// Chained transitions between two partial-chain marks (body-less `Checkpoint` rows carrying
    /// `(seq, h)`, §5-7 "부분 체인"). `# unverified initial` 1024 — no external source: the canon
    /// only says "체크포인트마다"; 1024 bounds a divergence bisection bracket to about 1024
    /// transitions (plus at most one batch, see module docs of [`super`] decision 4).
    pub partial_chain_interval: u64,
    /// SQLite busy timeout of the writer connection (F12 "SQLite busy"). `# unverified initial`
    /// 5 s — source: Python `sqlite3.connect(timeout=5.0)` default
    /// (https://docs.python.org/3/library/sqlite3.html#sqlite3.connect). With the lockfile no
    /// second writer exists; the wait only covers WAL recovery by another connection.
    pub writer_busy_timeout: Duration,
    /// Rows per page of a streaming read. `# unverified initial` 512 — no external source:
    /// 512 × 16 KiB = 8 MiB peak page, the checkpoint size cap of ARCHITECTURE.md §3-2 row b.
    pub reader_page_rows: usize,
    /// Largest externalized (digest path) payload. `# unverified initial` 8 MiB — no canon value
    /// for payload files; mirrors the checkpoint cap "≤ 8MB/개" of ARCHITECTURE.md §3-2 row b.
    pub max_external_payload_bytes: u64,
    /// WAL size alarm: ARCHITECTURE.md §4-2 "WAL > 64MiB = 경보" (sqlite.org/wal.html: normal WAL
    /// ≈ 4 MB at wal_autocheckpoint 1000 pages).
    pub wal_alarm_bytes: u64,
    /// WAL size of `STORAGE=DEGRADED`: ARCHITECTURE.md §4-2 "WAL > 256MB".
    pub wal_degraded_bytes: u64,
}

impl Default for LedgerPolicy {
    fn default() -> Self {
        LedgerPolicy {
            max_rows_per_commit: 256,
            max_bytes_per_commit: MIB,
            partial_chain_interval: 1024,
            writer_busy_timeout: Duration::from_secs(5),
            reader_page_rows: 512,
            max_external_payload_bytes: 8 * MIB,
            wal_alarm_bytes: 64 * MIB,
            wal_degraded_bytes: 256 * MIB,
        }
    }
}

impl LedgerPolicy {
    /// Zero bounds, a commit bound below one full row, an external cap not above the row limit
    /// or an alarm not below the degraded threshold = refused.
    pub fn validate(&self) -> Result<(), LedgerError> {
        let row_limit = ROW_PAYLOAD_LIMIT_BYTES as u64;
        let defects = [
            (self.max_rows_per_commit == 0, "max_rows_per_commit is 0"),
            (
                self.max_bytes_per_commit < row_limit,
                "max_bytes_per_commit is below one full row",
            ),
            (
                self.partial_chain_interval == 0,
                "partial_chain_interval is 0",
            ),
            (self.reader_page_rows == 0, "reader_page_rows is 0"),
            (
                self.max_external_payload_bytes <= row_limit,
                "max_external_payload_bytes does not exceed the row limit",
            ),
            (
                self.wal_alarm_bytes >= self.wal_degraded_bytes,
                "wal_alarm_bytes is not below wal_degraded_bytes",
            ),
        ];
        match defects.iter().find(|(defect, _)| *defect) {
            Some((_, reason)) => Err(LedgerError::Policy((*reason).to_string())),
            None => Ok(()),
        }
    }
}
