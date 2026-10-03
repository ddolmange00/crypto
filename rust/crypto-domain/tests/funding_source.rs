use crypto_domain::fingerprint::RunKey;
use crypto_domain::funding::{FundingBasis, FundingMark, FundingSource, FundingSourceFields};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Px, Rate, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Symbol;

fn fields() -> FundingSourceFields {
    FundingSourceFields {
        source_id: Digest32([0; 32]),
        run_key: RunKey(Digest32([1; 32])),
        symbol: Symbol::BTC,
        settlement_at: Ts(8 * 3_600_000_000),
        decided_at: Ts(8 * 3_600_000_000 + Dur::MINUTE.0),
        rate: Rate(10_000),
        basis: FundingBasis::Observed,
        rate_available_at: Some(Ts(8 * 3_600_000_000 + Dur::MINUTE.0)),
        rate_interval: Dur(8 * 3_600_000_000),
        mark: Some(FundingMark {
            minute_open: Ts(8 * 3_600_000_000 - Dur::MINUTE.0),
            source: MarkSource::MarkOfficial,
            open: Px(100),
            high: Px(110),
            low: Px(90),
            px: Px(101),
            official_received_at: Some(Ts(8 * 3_600_000_000 + Dur::MINUTE.0)),
        }),
    }
}

#[test]
fn selected_facts_survive_roundtrip_and_cannot_be_edited_under_the_original_identity()
-> Result<(), Box<dyn std::error::Error>> {
    let source = FundingSource::seal(fields())?;
    let value = serde_json::to_value(&source)?;
    assert_eq!(
        serde_json::from_value::<FundingSource>(value.clone())?,
        source
    );
    for field in ["rate", "settlement_at", "decided_at", "rate_interval"] {
        let mut altered = value.clone();
        let before = altered[field].as_i64().ok_or("integer")?;
        altered[field] = (before + 1).into();
        assert!(
            serde_json::from_value::<FundingSource>(altered).is_err(),
            "{field}"
        );
    }
    let mut altered = value;
    altered["mark"]["px"] = 102.into();
    assert!(serde_json::from_value::<FundingSource>(altered).is_err());
    Ok(())
}

#[test]
fn future_rates_quotes_and_unavailable_official_sources_are_refused()
-> Result<(), Box<dyn std::error::Error>> {
    let mut source = fields();
    source.rate_available_at = Some(Ts(source.decided_at.0 + 1));
    assert!(FundingSource::seal(source).is_err());
    let mut source = fields();
    source.mark.as_mut().ok_or("mark")?.minute_open = source.settlement_at;
    assert!(FundingSource::seal(source).is_err());
    let mut source = fields();
    source.mark.as_mut().ok_or("mark")?.official_received_at = Some(Ts(source.decided_at.0 + 1));
    assert!(FundingSource::seal(source).is_err());
    let mut source = fields();
    source.mark.as_mut().ok_or("mark")?.low = Px(102);
    assert!(FundingSource::seal(source).is_err());
    Ok(())
}

#[test]
fn missing_mark_and_assumed_rate_remain_explicit_without_invented_arrival()
-> Result<(), Box<dyn std::error::Error>> {
    let mut assumed = fields();
    assumed.mark = None;
    assumed.basis = FundingBasis::FallbackAssumed;
    assumed.rate_available_at = None;
    let source = FundingSource::seal(assumed.clone())?;
    assert!(source.mark.is_none());
    assert!(source.rate_available_at.is_none());
    assumed.rate = Rate(0);
    assert!(FundingSource::seal(assumed).is_err());
    let mut last = fields();
    last.mark.as_mut().ok_or("mark")?.source = MarkSource::Last1m;
    assert!(FundingSource::seal(last.clone()).is_err());
    last.mark.as_mut().ok_or("mark")?.official_received_at = None;
    assert!(FundingSource::seal(last).is_ok());
    Ok(())
}
