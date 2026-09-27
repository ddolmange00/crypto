//! Golden Decision Tape (PLAN I32 C80-06; ARCHITECTURE §5-7 "bump 강제" · §7-1; T38 T92): each
//! entry under `tests/v3/golden/decision_tape/<name>/` commits `(RunKey, expected DecisionHash,
//! fingerprint)`; the test replays the entry twice in parallel threads (each run single-threaded)
//! and compares both to the committed values. The same file is checked by the debug and the release
//! profile (`cargo test --release --test golden_decision_tape`), so one committed hash asserts
//! debug = release. A changed output under the same fingerprint fails (T38); a changed fingerprint
//! fails until the entry is re-frozen with `CRYPTO_GOLDEN_UPDATE=1` (the bump is explicit) and a
//! reason in `CRYPTO_GOLDEN_REASON`, appended to the entry's `refreeze` history with the engine
//! version and `CRYPTO_GOLDEN_DATE` (a re-freeze without a reason is refused).
//!
//! Entry `btc_2026_08`: BTC binance_um 2026-08-01 ~ 2026-09-01, 1H + 4H, the §12 policies, the
//! operator `KILL_CLEAR` fixture row at the start — the month holds a full campaign life (stage
//! orders, a fill, protection, a T1 REJECT runner exit) besides the scenario stages.
//! Entry `fx0918b`: the T101 FX-0918-B contract vector (injected map, WITH, 1H) on 2026-09-18.
mod kernel_fixture;

use std::path::PathBuf;

use crypto_runtime::replay::kernel_run::{KernelRunOutcome, KernelRunSpec, execute_kernel_run};
use kernel_fixture::*;
use serde::{Deserialize, Serialize};

/// The committed `expected.json` of an entry.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Expected {
    name: String,
    window: (i64, i64),
    symbols: Vec<String>,
    run_key: String,
    fingerprint_digest: String,
    tape_hash: String,
    decision_hash: String,
    transition_count: u64,
    checkpoint_hashes: Vec<(u64, String)>,
    /// Re-freeze history `(date, engine version, reason)`, oldest first (not compared).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    refreeze: Vec<(String, String, String)>,
}

/// Why a replay does not match its entry.
#[derive(Debug, PartialEq, Eq)]
enum GoldenBreak {
    /// Output changed while the fingerprint did not (T38).
    OutputWithoutBump,
    /// The fingerprint changed: re-freeze explicitly.
    FingerprintBumped,
    /// Same fingerprint and output, another Tape (a lake change).
    TapeChanged,
}

fn evaluate_golden(expected: &Expected, actual: &Expected) -> Result<(), GoldenBreak> {
    if expected.fingerprint_digest != actual.fingerprint_digest {
        return Err(GoldenBreak::FingerprintBumped);
    }
    if expected.tape_hash != actual.tape_hash {
        return Err(GoldenBreak::TapeChanged);
    }
    if expected.run_key != actual.run_key
        || expected.decision_hash != actual.decision_hash
        || expected.transition_count != actual.transition_count
        || expected.checkpoint_hashes != actual.checkpoint_hashes
    {
        return Err(GoldenBreak::OutputWithoutBump);
    }
    Ok(())
}

fn to_expected(spec: &KernelRunSpec, outcome: &KernelRunOutcome) -> Expected {
    Expected {
        name: spec.name.clone(),
        window: (spec.from_us, spec.to_us),
        symbols: spec.symbols.iter().map(|s| s.code().to_string()).collect(),
        run_key: outcome.run_key.clone(),
        fingerprint_digest: outcome.fingerprint_digest.clone(),
        tape_hash: outcome.tape_hash.clone(),
        decision_hash: outcome.decision_hash.clone(),
        transition_count: outcome.transitions,
        checkpoint_hashes: outcome.checkpoint_hashes.clone(),
        refreeze: Vec::new(),
    }
}

fn entry_dir(name: &str) -> PathBuf {
    repo_root().join("tests/v3/golden/decision_tape").join(name)
}

/// Two parallel runs, one value, compared to (or frozen into) the entry.
fn check_entry(spec: KernelRunSpec) -> Fallible<()> {
    let handles: Vec<_> = (0..2)
        .map(|_| {
            let spec = spec.clone();
            std::thread::spawn(move || execute_kernel_run(&spec, None).map_err(|e| e.to_string()))
        })
        .collect();
    let outcomes = handles
        .into_iter()
        .map(|h| h.join().map_err(|_| "run thread panicked")?)
        .collect::<Result<Vec<_>, _>>()?;
    let actual = to_expected(&spec, &outcomes[0]);
    assert_eq!(
        actual,
        to_expected(&spec, &outcomes[1]),
        "parallel runs differ (T92)"
    );
    let dir = entry_dir(&spec.name);
    if std::env::var("CRYPTO_GOLDEN_UPDATE").as_deref() == Ok("1") {
        let reason = std::env::var("CRYPTO_GOLDEN_REASON")
            .map_err(|_| "a re-freeze needs CRYPTO_GOLDEN_REASON")?;
        let mut frozen = actual.clone();
        if let Ok(text) = std::fs::read_to_string(dir.join("expected.json")) {
            let previous: Expected = serde_json::from_str(&text)?;
            frozen.refreeze = previous.refreeze;
        }
        let date = std::env::var("CRYPTO_GOLDEN_DATE").unwrap_or_default();
        let engine = outcomes[0]
            .fingerprint
            .as_ref()
            .map(|f| f.engine_version.clone())
            .unwrap_or_default();
        frozen.refreeze.push((date, engine, reason));
        std::fs::create_dir_all(&dir)?;
        std::fs::write(
            dir.join("expected.json"),
            serde_json::to_string_pretty(&frozen)? + "\n",
        )?;
        std::fs::write(
            dir.join("runkey.json"),
            serde_json::to_string_pretty(&serde_json::json!({
                "run_key": actual.run_key,
                "tape_hash": actual.tape_hash,
                "package_set_hash": outcomes[0].package_set_hash,
            }))? + "\n",
        )?;
        std::fs::write(
            dir.join("fingerprint.json"),
            serde_json::to_string_pretty(&outcomes[0].fingerprint)? + "\n",
        )?;
        return Ok(());
    }
    let expected: Expected =
        serde_json::from_str(&std::fs::read_to_string(dir.join("expected.json"))?)?;
    if let Err(broken) = evaluate_golden(&expected, &actual) {
        return Err(format!(
            "golden {} broken: {broken:?}\nexpected {expected:#?}\nactual {actual:#?}",
            spec.name
        )
        .into());
    }
    Ok(())
}

#[test]
fn golden_btc_2026_08_replays_to_its_committed_decision_hash() -> Fallible<()> {
    let from = AUG_2026;
    let mut spec = lake_spec("btc_2026_08", from, 31, true);
    spec.to_us = 1_788_220_800_000_000;
    check_entry(spec)
}

/// Entry `fx0918b`: the T101 contract vector (`kernel_fixture::fx0918b_spec`).
#[test]
fn golden_fx0918b_replays_to_its_committed_decision_hash() -> Fallible<()> {
    check_entry(fx0918b_spec())
}

#[test]
fn t38_a_changed_output_under_the_same_fingerprint_is_refused() {
    let committed = Expected {
        name: "entry".to_string(),
        window: (0, 1),
        symbols: vec!["BTC".to_string()],
        run_key: "a".repeat(64),
        fingerprint_digest: "f".repeat(64),
        tape_hash: "t".repeat(64),
        decision_hash: "d".repeat(64),
        transition_count: 10,
        checkpoint_hashes: Vec::new(),
        refreeze: Vec::new(),
    };
    assert_eq!(evaluate_golden(&committed, &committed.clone()), Ok(()));
    let changed = Expected {
        decision_hash: "e".repeat(64),
        ..committed.clone()
    };
    assert_eq!(
        evaluate_golden(&committed, &changed),
        Err(GoldenBreak::OutputWithoutBump)
    );
    let bumped = Expected {
        fingerprint_digest: "g".repeat(64),
        ..changed
    };
    assert_eq!(
        evaluate_golden(&committed, &bumped),
        Err(GoldenBreak::FingerprintBumped)
    );
}
