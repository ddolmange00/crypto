//! Holdout ledger loader and read guard (PLAN I22 C20-11: T27′ locked-window read refusal, T123
//! tampered row = load refusal, T134 FINAL inside BURNED = load refusal). The real ledger
//! `config/v3/holdout_ledger.jsonl` is only read; every tampered or synthetic ledger is written in
//! the test's own temporary directory. Every loaded case prints
//! `parity case=<name> sha256=<ledger bytes> accepted|refused …`, so the same bytes can be checked
//! against `python/src/crypto_etl/holdout.py::verify_ledger_bytes`.
use std::error::Error;
use std::fs;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::{encode_canonical, encode_hex};
use crypto_domain::symbol::Symbol;
use crypto_store::holdout::{HoldoutError, HoldoutLedger, LEDGER_PATH, LEDGER_SCHEMA};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

/// `crypto_etl holdout verify` on the real ledger (32 seed rows 2026-09-24 + RES-V3-01 ·
/// VAL-V3-01 2026-09-29); a new row changes it.
const PYTHON_VERIFY_LINE: &str = "chain=ok final_locked=5 burned=27 research=1 validation=1";
/// Rows written by the seed (lines 1..=32 of the real ledger).
const SEED_ROWS: usize = 32;
const HOUR_US: i64 = 3_600_000_000;
const DAY_US: i64 = 86_400_000_000;
/// HF1-PERP-BNB of the real ledger (line 32): BNB [2019-09-08, 2026-03-28T16:00Z).
const BNB_LOCK_T0_US: i64 = 1_567_900_800_000_000;
const BNB_LOCK_T1_US: i64 = 1_774_713_600_000_000;
const Y2018_06_US: i64 = 1_527_811_200_000_000;
const Y2020_US: i64 = 1_577_836_800_000_000;
const Y2021_US: i64 = 1_609_459_200_000_000;
const Y2022_US: i64 = 1_640_995_200_000_000;
const Y2023_US: i64 = 1_672_531_200_000_000;
/// `created_at_us` of every synthetic row (the seed's time; any time in range works).
const CREATED_AT_US: i64 = 1_790_226_579_322_320;

fn real_ledger_path() -> Result<PathBuf, Box<dyn Error>> {
    let crate_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let repo = crate_dir
        .parent()
        .and_then(Path::parent)
        .ok_or("repository root")?;
    Ok(repo.join(LEDGER_PATH))
}

/// Lines of the real ledger without their `\n`.
fn read_real_lines() -> Result<Vec<Vec<u8>>, Box<dyn Error>> {
    let bytes = fs::read(real_ledger_path()?)?;
    let body = bytes
        .strip_suffix(b"\n")
        .ok_or("real ledger: no trailing newline")?;
    Ok(body
        .split(|&byte| byte == b'\n')
        .map(<[u8]>::to_vec)
        .collect())
}

/// The seed rows of the real ledger (the tamper cases need a stable last line).
fn read_seed_lines() -> Result<Vec<Vec<u8>>, Box<dyn Error>> {
    Ok(read_real_lines()?.into_iter().take(SEED_ROWS).collect())
}

fn join_lines(lines: &[Vec<u8>]) -> Vec<u8> {
    let mut out = Vec::new();
    for line in lines {
        out.extend_from_slice(line);
        out.push(b'\n');
    }
    out
}

fn sha256_hex(bytes: &[u8]) -> String {
    encode_hex(&Sha256::digest(bytes))
}

/// `line` with the single occurrence of `from` replaced by `to`.
fn replace_once(line: &[u8], from: &[u8], to: &[u8]) -> Result<Vec<u8>, Box<dyn Error>> {
    let found: Vec<usize> = line
        .windows(from.len())
        .enumerate()
        .filter(|(_, window)| *window == from)
        .map(|(index, _)| index)
        .collect();
    let [at] = found.as_slice() else {
        return Err(format!("{} occurrences of the pattern", found.len()).into());
    };
    Ok([&line[..*at], to, &line[*at + from.len()..]].concat())
}

/// Writes `bytes` as ledger `<case>.jsonl` in `dir`, loads it and prints the parity line.
fn load_case(
    dir: &TempDir,
    case: &str,
    bytes: &[u8],
) -> Result<Result<HoldoutLedger, HoldoutError>, Box<dyn Error>> {
    let path = dir.path().join(format!("{case}.jsonl"));
    fs::write(&path, bytes)?;
    let result = HoldoutLedger::load(&path);
    let outcome = match &result {
        Ok(ledger) => format!("accepted {}", ledger.summary().status_line()),
        Err(error) => format!("refused {error}"),
    };
    println!("parity case={case} sha256={} {outcome}", sha256_hex(bytes));
    Ok(result)
}

/// The case is refused as an invalid ledger whose reason contains every needle.
fn assert_refused(dir: &TempDir, case: &str, bytes: &[u8], needles: &[&str]) -> TestResult {
    match load_case(dir, case, bytes)? {
        Err(HoldoutError::LedgerInvalid { reason, .. })
            if needles.iter().all(|needle| reason.contains(needle)) =>
        {
            Ok(())
        }
        Err(other) => Err(format!("{case}: {other}").into()),
        Ok(ledger) => Err(format!("{case}: loaded {:?}", ledger.summary()).into()),
    }
}

fn assert_accepted(dir: &TempDir, case: &str, bytes: &[u8], status: &str) -> TestResult {
    let ledger = load_case(dir, case, bytes)??;
    assert_eq!(ledger.summary().status_line(), status, "{case}");
    Ok(())
}

/// One synthetic row (`Entry` of the Python module: identity null, source = this file).
struct Spec {
    kind: &'static str,
    id: &'static str,
    symbols: &'static [&'static str],
    t0_us: i64,
    t1_us: i64,
    end_open: bool,
    unit: Option<&'static str>,
    venue: &'static str,
    reason: &'static str,
}

impl Spec {
    fn burned(id: &'static str, symbols: &'static [&'static str], t0_us: i64, t1_us: i64) -> Self {
        Self {
            kind: "BURNED",
            id,
            symbols,
            t0_us,
            t1_us,
            end_open: false,
            unit: None,
            venue: "*",
            reason: "test",
        }
    }

    fn final_lock(
        id: &'static str,
        symbols: &'static [&'static str],
        t0_us: i64,
        t1_us: i64,
    ) -> Self {
        Self {
            kind: "FINAL_LOCK",
            unit: Some("HF9"),
            ..Self::burned(id, symbols, t0_us, t1_us)
        }
    }
}

/// Canonical, chained ledger bytes of `specs` (Python `encode_ledger`).
fn build_ledger(specs: &[Spec]) -> Result<Vec<u8>, Box<dyn Error>> {
    let mut prev_sha256 = "0".repeat(64);
    let mut out = Vec::new();
    for (index, spec) in specs.iter().enumerate() {
        let row = json!({
            "created_at_us": CREATED_AT_US,
            "id": spec.id,
            "identity": null,
            "kind": spec.kind,
            "prev_sha256": prev_sha256,
            "reason": spec.reason,
            "schema": LEDGER_SCHEMA,
            "seq": index + 1,
            "source": "rust/crypto-store/tests/holdout.rs",
            "symbols": spec.symbols,
            "unit": spec.unit,
            "venue": spec.venue,
            "window": {"end_open": spec.end_open, "t0_us": spec.t0_us, "t1_us": spec.t1_us},
        });
        let line = encode_canonical(&row)?;
        prev_sha256 = sha256_hex(&line);
        out.extend_from_slice(&line);
        out.push(b'\n');
    }
    Ok(out)
}

fn assert_final_locked(result: Result<(), HoldoutError>, expected_lock: &str) -> TestResult {
    match result {
        Err(HoldoutError::FinalLocked { lock_id, .. }) if lock_id == expected_lock => Ok(()),
        other => Err(format!("expected FINAL_LOCK {expected_lock}: {other:?}").into()),
    }
}

// ---------------------------------------------------------------- real ledger (read only)

#[test]
fn real_ledger_loads_with_the_crypto_etl_verify_summary() -> TestResult {
    let path = real_ledger_path()?;
    let before = fs::read(&path)?;
    let ledger = HoldoutLedger::load(&path)?;
    let summary = ledger.summary();
    println!(
        "real ledger {} {}",
        summary.status_line(),
        summary.last_sha256
    );
    assert_eq!(summary.status_line(), PYTHON_VERIFY_LINE);
    assert_eq!(summary.rows, SEED_ROWS + 2);
    let lines = read_real_lines()?;
    let last = lines.last().ok_or("empty ledger")?;
    assert_eq!(summary.last_sha256, sha256_hex(last));
    assert_eq!(fs::read(&path)?, before, "the real ledger changed");
    Ok(())
}

// ---------------------------------------------------------------- T123 · fail closed

#[test]
fn a_changed_byte_removed_row_or_swapped_rows_refuse_the_ledger() -> TestResult {
    let dir = TempDir::new()?;
    let lines = read_seed_lines()?;

    // One byte of line 5 (its own schema stays valid): line 6 no longer chains to it.
    let mut changed = lines.clone();
    changed[4] = replace_once(&changed[4], b"\"reason\":\"Arm A", b"\"reason\":\"Arm B")?;
    assert_eq!(
        join_lines(&changed).len(),
        join_lines(&lines).len(),
        "exactly one byte changes"
    );
    assert_refused(
        &dir,
        "t123_byte",
        &join_lines(&changed),
        &["line 6:", "prev_sha256"],
    )?;

    let mut removed = lines.clone();
    removed.remove(9);
    assert_refused(
        &dir,
        "t123_removed",
        &join_lines(&removed),
        &["line 10:", "seq 11 "],
    )?;

    let mut swapped = lines.clone();
    swapped.swap(2, 3);
    assert_refused(
        &dir,
        "t123_swapped",
        &join_lines(&swapped),
        &["line 3:", "seq 4 "],
    )?;

    // A torn last line and a CRLF checkout.
    let full = join_lines(&lines);
    let torn = full.strip_suffix(b"\n").ok_or("no trailing newline")?;
    assert_refused(&dir, "torn", torn, &["line 32:", "torn write"])?;
    let crlf: Vec<u8> = lines
        .iter()
        .flat_map(|line| [line.as_slice(), b"\r\n"].concat())
        .collect();
    assert_refused(&dir, "crlf", &crlf, &["CR bytes"])?;
    Ok(())
}

#[test]
fn an_unknown_kind_refuses_the_whole_ledger_even_when_chained() -> TestResult {
    let dir = TempDir::new()?;
    let mut lines = read_seed_lines()?;
    let last = lines.last().ok_or("empty ledger")?;
    // An open event of a newer writer, appended with a correct chain: never read as absent.
    let mut row: Value = serde_json::from_slice(last)?;
    row["kind"] = json!("OPEN");
    row["id"] = json!("HF1-OPEN");
    row["seq"] = json!(33);
    row["prev_sha256"] = json!(sha256_hex(last));
    lines.push(encode_canonical(&row)?);
    assert_refused(
        &dir,
        "unknown_kind",
        &join_lines(&lines),
        &["line 33:", "kind \"OPEN\""],
    )
}

#[test]
fn blank_reason_follows_python_strip() -> TestResult {
    let dir = TempDir::new()?;
    // U+001C is whitespace to Python `str.strip()` but not to Rust `char::is_whitespace`.
    let blank = Spec {
        reason: "\u{1c}",
        ..Spec::burned("B1", &["BTC"], Y2021_US, Y2022_US)
    };
    assert_refused(
        &dir,
        "reason_u001c",
        &build_ledger(&[blank])?,
        &["line 1:", "reason"],
    )?;
    // U+200B is whitespace to neither.
    let zero_width = Spec {
        reason: "\u{200b}",
        ..Spec::burned("B1", &["BTC"], Y2021_US, Y2022_US)
    };
    assert_accepted(
        &dir,
        "reason_u200b",
        &build_ledger(&[zero_width])?,
        "chain=ok final_locked=0 burned=1",
    )
}

// ---------------------------------------------------------------- T134

#[test]
fn a_final_lock_overlapping_a_burned_window_of_a_shared_symbol_is_refused() -> TestResult {
    let dir = TempDir::new()?;
    let inside = [
        Spec::burned("B1", &["ETH"], Y2021_US, Y2022_US),
        Spec::final_lock(
            "F1",
            &["ETH"],
            Y2021_US + 60 * DAY_US,
            Y2021_US + 90 * DAY_US,
        ),
    ];
    assert_refused(
        &dir,
        "t134_final_inside_burned",
        &build_ledger(&inside)?,
        &[
            "line 2:",
            "FINAL_LOCK F1 overlaps BURNED B1 (line 1)",
            "ETH",
            "T134",
        ],
    )?;
    // An end_open BURNED window reads as [t0_us, +∞).
    let open_end = [
        Spec {
            end_open: true,
            ..Spec::burned("B1", &["BNB"], Y2021_US, Y2021_US + 30 * DAY_US)
        },
        Spec::final_lock("F1", &["BNB"], Y2022_US, Y2023_US),
    ];
    assert_refused(
        &dir,
        "t134_open_burned",
        &build_ledger(&open_end)?,
        &["F1", "B1", "T134"],
    )?;
    // Venues do not separate a lock from a burn; the FINAL row is named even when it comes first.
    let venues = [
        Spec {
            venue: "binance_um",
            ..Spec::final_lock("F1", &["BTC", "ETH"], Y2021_US + DAY_US, Y2022_US + DAY_US)
        },
        Spec {
            venue: "kraken",
            ..Spec::burned("B1", &["ETH", "SOL"], Y2021_US, Y2022_US)
        },
    ];
    assert_refused(
        &dir,
        "t134_other_venue",
        &build_ledger(&venues)?,
        &[
            "line 1:",
            "FINAL_LOCK F1 overlaps BURNED B1 (line 2)",
            "T134",
        ],
    )?;
    // Accepted: windows that only touch ([t0, t1) is half-open), and a shared window of other symbols.
    let touching = [
        Spec::burned("B1", &["ETH"], Y2021_US, Y2022_US),
        Spec::final_lock("F1", &["ETH"], Y2022_US, Y2023_US),
        Spec::final_lock("F2", &["ETH"], Y2020_US, Y2021_US),
        Spec::final_lock("F3", &["SOL"], Y2021_US, Y2022_US),
    ];
    assert_accepted(
        &dir,
        "t134_touching",
        &build_ledger(&touching)?,
        "chain=ok final_locked=3 burned=1",
    )
}

// ---------------------------------------------------------------- read guard (C20-11 · T27′)

#[test]
fn reads_of_real_final_windows_are_refused_and_burned_windows_are_readable() -> TestResult {
    let ledger = HoldoutLedger::load(&real_ledger_path()?)?;
    // Half-open boundaries of HF1-PERP-BNB.
    ledger.validate_read(Symbol::BNB, BNB_LOCK_T1_US, BNB_LOCK_T1_US + HOUR_US)?;
    ledger.validate_read(Symbol::BNB, BNB_LOCK_T0_US - HOUR_US, BNB_LOCK_T0_US)?;
    assert_final_locked(
        ledger.validate_read(Symbol::BNB, BNB_LOCK_T1_US - 1, BNB_LOCK_T1_US + HOUR_US),
        "HF1-PERP-BNB",
    )?;
    assert_final_locked(
        ledger.validate_read(Symbol::BNB, BNB_LOCK_T0_US - HOUR_US, BNB_LOCK_T0_US + 1),
        "HF1-PERP-BNB",
    )?;
    // HF1-KRAKEN locks BTC·ETH·XRP 2018~2019 on every venue; SOL is not in it.
    let june = (Y2018_06_US, Y2018_06_US + 30 * DAY_US);
    for symbol in [Symbol::BTC, Symbol::ETH, Symbol::XRP] {
        assert_final_locked(ledger.validate_read(symbol, june.0, june.1), "HF1-KRAKEN")?;
    }
    ledger.validate_read(Symbol::SOL, june.0, june.1)?;
    // BURNED windows (B03-*, B01, TR-01) are readable.
    ledger.validate_read(Symbol::ETH, Y2023_US, Y2023_US + DAY_US)?;
    ledger.validate_read(Symbol::BTC, Y2020_US, Y2023_US)?;
    // The error names the lock.
    let error = ledger
        .validate_read(Symbol::SOL, Y2020_US, Y2021_US)
        .err()
        .ok_or("SOL 2020 was readable")?;
    assert!(error.to_string().contains("HF1-PERP-SOL"), "{error}");
    for (t0_us, t1_us) in [(Y2023_US, Y2023_US), (Y2023_US, Y2023_US - 1)] {
        let result = ledger.validate_read(Symbol::BTC, t0_us, t1_us);
        assert!(
            matches!(result, Err(HoldoutError::ReadWindowInvalid { .. })),
            "[{t0_us}, {t1_us}): {result:?}"
        );
    }
    Ok(())
}

#[test]
fn a_final_lock_refuses_reads_whatever_its_venue_and_a_burned_window_never_unlocks_it() -> TestResult
{
    let dir = TempDir::new()?;
    let specs = [
        Spec::burned("B1", &["BTC"], Y2021_US, Y2022_US),
        Spec {
            venue: "kraken",
            ..Spec::final_lock("F1", &["ETH"], Y2021_US, Y2022_US)
        },
    ];
    let ledger = load_case(&dir, "read_guard", &build_ledger(&specs)?)??;
    let day = (Y2021_US + DAY_US, Y2021_US + 2 * DAY_US);
    // The day lies inside F1 (ETH, a kraken row, read without a venue) and inside BURNED B1 (BTC):
    // the burn never unlocks the lock. The same symbol in both is refused at load (T134 above).
    assert_final_locked(ledger.validate_read(Symbol::ETH, day.0, day.1), "F1")?;
    assert_final_locked(ledger.validate_read(Symbol::ETH, Y2020_US, Y2023_US), "F1")?;
    ledger.validate_read(Symbol::BTC, day.0, day.1)?;
    ledger.validate_read(Symbol::SOL, day.0, day.1)?;
    ledger.validate_read(Symbol::ETH, Y2022_US, Y2022_US + HOUR_US)?;
    ledger.validate_read(Symbol::ETH, Y2020_US, Y2021_US)?;
    Ok(())
}

/// EVID-00 (PLAN I33, decision 2026-09-29): a RESEARCH and a VALIDATION row appended through the
/// single writer load; VALIDATION refuses an evaluation window but not a history read; a RESEARCH
/// window overlapping the VALIDATION window is refused before anything is written.
#[test]
fn declared_validation_locks_evaluation_not_reads() -> TestResult {
    use crypto_store::holdout::{Declaration, DeclaredKind, append_declaration};
    let dir = TempDir::new()?;
    let path = dir.path().join("ledger.jsonl");
    fs::write(&path, join_lines(&read_seed_lines()?))?;
    let declare = |kind, id: &str, unit: Option<&str>, t0_us, t1_us| Declaration {
        kind,
        id: id.to_string(),
        unit: unit.map(str::to_string),
        symbols: vec![Symbol::BTC, Symbol::ETH],
        t0_us,
        t1_us,
        reason: "test".to_string(),
        source: "rust/crypto-store/tests/holdout.rs".to_string(),
        now_us: CREATED_AT_US,
    };
    append_declaration(
        &path,
        &declare(DeclaredKind::Research, "RES-T", None, Y2022_US, Y2023_US),
    )?;
    let summary = append_declaration(
        &path,
        &declare(
            DeclaredKind::Validation,
            "VAL-T",
            Some("VALT"),
            Y2023_US,
            Y2023_US + 90 * DAY_US,
        ),
    )?;
    assert_eq!(
        summary.status_line(),
        "chain=ok final_locked=5 burned=27 research=1 validation=1"
    );
    let before = fs::read(&path)?;
    let overlap = append_declaration(
        &path,
        &declare(
            DeclaredKind::Research,
            "RES-X",
            None,
            Y2023_US - DAY_US,
            Y2023_US + DAY_US,
        ),
    );
    assert!(
        matches!(overlap, Err(HoldoutError::DeclarationRefused { .. })),
        "{overlap:?}"
    );
    assert_eq!(
        fs::read(&path)?,
        before,
        "a refused declaration writes nothing"
    );
    let ledger = HoldoutLedger::load(&path)?;
    let inside = (Y2023_US + DAY_US, Y2023_US + 2 * DAY_US);
    ledger.validate_read(Symbol::BTC, inside.0, inside.1)?;
    assert!(matches!(
        ledger.validate_evaluation(Symbol::BTC, inside.0, inside.1),
        Err(HoldoutError::ValidationLocked { .. })
    ));
    ledger.validate_evaluation(Symbol::BTC, Y2022_US, Y2022_US + DAY_US)?;
    ledger.validate_evaluation(Symbol::SOL, inside.0, inside.1)?;
    assert_eq!(
        ledger.research_windows(Symbol::ETH),
        vec![("RES-T".to_string(), Y2022_US, Y2023_US)]
    );
    Ok(())
}
