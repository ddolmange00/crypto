//! Retained original selections are checked owner data, never release authority.
use crypto_domain::fingerprint::RunKey;
use crypto_domain::funding::{FundingBasis, FundingMark, FundingSource, FundingSourceFields};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Px, Rate, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::{
    FundingHistory, FundingHistorySnapshot, FundingSymbolHistorySnapshot,
};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn selection(
    run_key: RunKey,
    symbol: Symbol,
    at: i64,
) -> Result<FundingSourceFields, crypto_domain::error::ContractError> {
    Ok(FundingSource::seal(FundingSourceFields {
        source_id: Digest32([0; 32]),
        run_key,
        symbol,
        settlement_at: Ts(at),
        decided_at: Ts(at + 10),
        rate: Rate(-10_000),
        basis: FundingBasis::Observed,
        rate_available_at: Some(Ts(at + 5)),
        rate_interval: Dur::HOUR,
        mark: Some(FundingMark {
            minute_open: Ts(at - Dur::MINUTE.0),
            source: MarkSource::MarkOfficial,
            open: Px(100),
            high: Px(110),
            low: Px(90),
            px: Px(101),
            official_received_at: Some(Ts(at + 5)),
        }),
    })?
    .into_fields())
}

fn snapshot(
    run_key: RunKey,
) -> Result<FundingHistorySnapshot, crypto_domain::error::ContractError> {
    let mut value = FundingHistory::default().capture_snapshot();
    value.symbols = vec![FundingSymbolHistorySnapshot {
        symbol: Symbol::BTC,
        floor: Ts(0),
        through: Ts(200),
        sources: vec![
            selection(run_key, Symbol::BTC, 100)?,
            selection(run_key, Symbol::BTC, 200)?,
        ],
    }];
    Ok(value)
}

#[test]
fn full_provenance_and_empty_history_roundtrip_exactly() -> TestResult {
    let key = RunKey(Digest32([1; 32]));
    let empty = FundingHistory::default().capture_snapshot();
    assert_eq!(
        FundingHistory::restore_snapshot_checked(empty.clone(), &key, Ts(0), 0)?.capture_snapshot(),
        empty
    );
    let valid = snapshot(key)?;
    let decoded: FundingHistorySnapshot = serde_json::from_slice(&serde_json::to_vec(&valid)?)?;
    let restored = FundingHistory::restore_snapshot_checked(decoded, &key, Ts(210), 2)?;
    assert_eq!(restored.capture_snapshot(), valid);
    Ok(())
}

#[test]
fn identity_time_coverage_and_order_corruption_are_refused() -> TestResult {
    let key = RunKey(Digest32([1; 32]));
    let valid = snapshot(key)?;
    let mut cases = Vec::new();
    let mut bad = valid.clone();
    bad.schema.push('x');
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols.push(bad.symbols[0].clone());
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources.swap(0, 1);
    cases.push(bad);
    let mut bad = valid.clone();
    let duplicate = bad.symbols[0].sources[1].clone();
    bad.symbols[0].sources.push(duplicate);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].floor = Ts(201);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].floor = Ts(100);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].through = Ts(199);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].through = Ts(201);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources.clear();
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources[0].source_id = Digest32([0; 32]);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources[0] = selection(key, Symbol::ETH, 100)?;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources[0] = selection(RunKey(Digest32([2; 32])), Symbol::BTC, 100)?;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.symbols[0].sources[1] = selection(key, Symbol::BTC, 201)?;
    cases.push(bad);
    for (index, bad) in cases.into_iter().enumerate() {
        assert!(
            FundingHistory::restore_snapshot_checked(bad, &key, Ts(210), 2).is_err(),
            "case {index}"
        );
    }
    assert!(FundingHistory::restore_snapshot_checked(valid.clone(), &key, Ts(210), 1).is_err());
    assert!(FundingHistory::restore_snapshot_checked(valid, &key, Ts(209), 2).is_err());
    Ok(())
}

#[test]
fn caller_budget_is_global_and_symbol_order_is_strict() -> TestResult {
    let key = RunKey(Digest32([1; 32]));
    let mut valid = snapshot(key)?;
    valid.symbols.push(FundingSymbolHistorySnapshot {
        symbol: Symbol::ETH,
        floor: Ts(0),
        through: Ts(200),
        sources: vec![selection(key, Symbol::ETH, 200)?],
    });
    assert_eq!(
        FundingHistory::restore_snapshot_checked(valid.clone(), &key, Ts(210), 3)?
            .capture_snapshot(),
        valid
    );
    assert!(FundingHistory::restore_snapshot_checked(valid.clone(), &key, Ts(210), 2).is_err());
    valid.symbols.reverse();
    assert!(FundingHistory::restore_snapshot_checked(valid, &key, Ts(210), 3).is_err());
    Ok(())
}
