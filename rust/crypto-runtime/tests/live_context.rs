//! Feature `live`, PLAN I38-b C90-16: the positioning / funding endpoints and the read-only
//! Hyperliquid info request, their decoding and the context rows the recorder emits.
//!
//! No test opens a network connection: bodies are synthetic JSON in the documented shapes.
//! Contracts: (1) every new URL is a public GET on the Binance USDⓈ-M host with the fixed key set;
//! (2) Hyperliquid can only be reached at `/info` with a fixed parameterless body, and no source file
//! of the live module names another Hyperliquid path or posts anywhere else (the tripwire next to
//! `crypto-shadow/tests/no_private_capability.rs`); (3) the two ratio halves of one snapshot join
//! into one `positioning_1m` row whose `available_at` is the later receipt and never before the
//! minute's close; (4) a settlement row is labelled like the archive and carries its interval;
//! (5) a Hyperliquid minute keeps its last sample.
#![cfg(feature = "live")]

use std::error::Error;
use std::path::{Path, PathBuf};

use crypto_domain::envelope::EventClass;
use crypto_domain::num::{Rate, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::live::census::CensusSource;
use crypto_runtime::live::endpoint::{PUBLIC_REST_BASE, PublicRestRequest, RestEndpoint};
use crypto_runtime::live::error::LiveError;
use crypto_runtime::live::hyperliquid::{HL_INFO_URL, HlInfoType, decode_asset_ctxs};
use crypto_runtime::live::ingest::IngestInput;
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::normalize::{IngestSequencer, MarketPayload};
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::RecorderPolicy;
use crypto_runtime::live::recorder::context::ContextRow;
use crypto_runtime::live::recorder::core::{RecorderCore, RollupSink};
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
use crypto_store::tape::TapeRecord;

type TestResult = Result<(), Box<dyn Error>>;

/// 2026-09-25T00:00:00Z in ms (a 5m boundary).
const T0_MS: i64 = 1_790_380_800_000;

fn at_ms(offset_ms: i64) -> Ts {
    Ts((T0_MS + offset_ms) * 1000)
}

#[test]
fn positioning_and_funding_urls_are_public_gets_with_the_fixed_keys() -> TestResult {
    let requests = [
        PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 3)?,
        PublicRestRequest::futures_data_5m(
            RestEndpoint::GlobalLongShortAccountRatio5m,
            Symbol::ETH,
            3,
        )?,
        PublicRestRequest::futures_data_5m(
            RestEndpoint::TopLongShortPositionRatio5m,
            Symbol::SOL,
            500,
        )?,
        PublicRestRequest::funding_rate(Symbol::XRP, 3)?,
    ];
    let allowed = ["symbol", "period", "limit"];
    for request in &requests {
        let (path, query) = request.url().split_once('?').ok_or("no query")?;
        let rel = path.strip_prefix(PUBLIC_REST_BASE).ok_or("host")?;
        assert!(
            rel.starts_with("/futures/data/") || rel == "/fapi/v1/fundingRate",
            "{rel}"
        );
        for pair in query.split('&') {
            let (key, _) = pair.split_once('=').ok_or("pair")?;
            assert!(allowed.contains(&key), "{key} in {}", request.url());
        }
    }
    assert!(requests[0].url().contains("period=5m"));
    assert!(
        PublicRestRequest::futures_data_5m(RestEndpoint::Klines1m, Symbol::BTC, 3).is_err(),
        "only the 5m statistics endpoints take period=5m"
    );
    assert!(
        PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 501)
            .is_err()
    );
    Ok(())
}

#[test]
fn hyperliquid_is_read_only_info_with_a_fixed_body() -> TestResult {
    assert_eq!(HL_INFO_URL, "https://api.hyperliquid.xyz/info");
    for kind in HlInfoType::ALL {
        let body: serde_json::Value = serde_json::from_str(kind.body())?;
        let object = body.as_object().ok_or("object")?;
        assert_eq!(object.len(), 1, "no parameter beside `type`: {body}");
        assert_eq!(
            object.get("type").and_then(|v| v.as_str()),
            Some("metaAndAssetCtxs")
        );
    }
    Ok(())
}

fn live_sources(dir: &Path, out: &mut Vec<PathBuf>) -> std::io::Result<()> {
    for entry in std::fs::read_dir(dir)? {
        let path = entry?.path();
        if path.is_dir() {
            live_sources(&path, out)?;
        } else if path.extension().is_some_and(|e| e == "rs") {
            out.push(path);
        }
    }
    Ok(())
}

/// Source tripwire: the live module posts only in `hyperliquid.rs`, only to `HL_INFO_URL`, and no
/// file names another Hyperliquid URL, the order path or a signing field.
#[test]
fn no_live_source_reaches_the_hyperliquid_exchange_path() -> TestResult {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("src")
        .join("live");
    let mut files = Vec::new();
    live_sources(&root, &mut files)?;
    assert!(files.len() > 10, "live sources found: {}", files.len());
    for file in files {
        let text = std::fs::read_to_string(&file)?;
        let name = file.file_name().and_then(|n| n.to_str()).unwrap_or("");
        for line in text.lines() {
            let code = if line.trim_start().starts_with("//") {
                ""
            } else {
                line
            };
            if code.contains(".post(") {
                assert_eq!(name, "hyperliquid.rs", "{}: {line}", file.display());
                assert!(code.contains("HL_INFO_URL"), "{line}");
            }
            if code.contains("hyperliquid.xyz") {
                assert!(
                    code.contains("\"https://api.hyperliquid.xyz/info\""),
                    "{line}"
                );
            }
            for banned in [
                "/exchange",
                "nonce",
                "signature",
                "vaultAddress",
                "\"user\"",
            ] {
                assert!(!code.contains(banned), "{}: {line}", file.display());
            }
        }
    }
    Ok(())
}

#[test]
fn statistics_bodies_decode_with_number_or_string_timestamps() -> TestResult {
    let t = T0_MS;
    let request =
        PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 3)?;
    let body = format!(
        r#"[{{"symbol":"BTCUSDT","sumOpenInterest":"112026.10900000","sumOpenInterestValue":"1","timestamp":{t}}}]"#
    );
    let frames = decode_rest_body(&request, body.as_bytes(), at_ms(30_000))?;
    assert_eq!(frames.len(), 1);
    assert_eq!(frames[0].stream.as_str(), "R12");
    assert_eq!(frames[0].class, EventClass::Deriv);
    assert_eq!(
        frames[0].payload,
        MarketPayload::OpenInterestHist {
            at: at_ms(0),
            open_interest: Vol(11_202_610_900_000),
        }
    );
    let request = PublicRestRequest::futures_data_5m(
        RestEndpoint::GlobalLongShortAccountRatio5m,
        Symbol::BTC,
        3,
    )?;
    let body = format!(
        r#"[{{"symbol":"BTCUSDT","longShortRatio":"2.0751","longAccount":"0.6748","shortAccount":"0.3252","timestamp":"{t}"}},{{"symbol":"BTCUSDT","longShortRatio":"2.1","longAccount":"0.6","shortAccount":"0.4","timestamp":"{}"}}]"#,
        t + 300_000
    );
    let frames = decode_rest_body(&request, body.as_bytes(), at_ms(30_000))?;
    assert_eq!(
        frames.len(),
        1,
        "a snapshot later than the receipt is dropped"
    );
    assert_eq!(
        frames[0].payload,
        MarketPayload::LongShortRatio {
            at: at_ms(0),
            ratio: Rate(207_510_000),
        }
    );
    let wrong = body.replace("BTCUSDT", "ETHUSDT");
    assert!(decode_rest_body(&request, wrong.as_bytes(), at_ms(30_000)).is_err());
    Ok(())
}

#[derive(Default)]
struct ContextSink {
    rows: Vec<ContextRow>,
}

// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for ContextSink {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for ContextSink {
    fn write_ahead(&mut self, _record: &TapeRecord) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_bar(&mut self, _symbol: Symbol, _row: BarRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_mark(&mut self, _symbol: Symbol, _row: MarkRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_trade_minute(
        &mut self,
        _symbol: Symbol,
        _minute: crypto_runtime::live::rollup::TradeMinute,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_open_interest(
        &mut self,
        _symbol: Symbol,
        _row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_premium(&mut self, _symbol: Symbol, _row: PremiumRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_context(&mut self, row: ContextRow) -> Result<(), LiveError> {
        self.rows.push(row);
        Ok(())
    }
    fn release_due(&mut self, _now: Ts) -> Result<(), LiveError> {
        Ok(())
    }
}

fn polled(request: &PublicRestRequest, body: &str, at: Ts) -> Result<IngestInput, LiveError> {
    Ok(IngestInput::RestPolled {
        endpoint: request.endpoint(),
        symbol: request.symbol(),
        frames: decode_rest_body(request, body.as_bytes(), at)?,
        trade_poll: None,
        at,
    })
}

fn ratio_body(ratio: &str, t: i64) -> String {
    format!(r#"[{{"symbol":"BTCUSDT","longShortRatio":"{ratio}","timestamp":"{t}"}}]"#)
}

#[test]
fn ratio_halves_join_into_one_positioning_row_never_before_the_close() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = ContextSink::default();
    let global = PublicRestRequest::futures_data_5m(
        RestEndpoint::GlobalLongShortAccountRatio5m,
        Symbol::BTC,
        3,
    )?;
    let top = PublicRestRequest::futures_data_5m(
        RestEndpoint::TopLongShortPositionRatio5m,
        Symbol::BTC,
        3,
    )?;
    core.apply_input(
        polled(&global, &ratio_body("2.0751", T0_MS), at_ms(20_000))?,
        &mut sink,
    )?;
    assert!(sink.rows.is_empty(), "half a snapshot is not a row");
    core.apply_input(
        polled(&top, &ratio_body("1.4803", T0_MS), at_ms(25_000))?,
        &mut sink,
    )?;
    // The next poll re-serves the same snapshot: nothing new.
    core.apply_input(
        polled(&global, &ratio_body("2.0751", T0_MS), at_ms(320_000))?,
        &mut sink,
    )?;
    core.apply_input(
        polled(&top, &ratio_body("1.4803", T0_MS), at_ms(325_000))?,
        &mut sink,
    )?;
    let [ContextRow::Positioning(symbol, row)] = sink.rows.as_slice() else {
        return Err(format!("rows {:?}", sink.rows).into());
    };
    assert_eq!(*symbol, Symbol::BTC);
    assert_eq!(
        (
            row.global_long_short_ratio_e8,
            row.top_position_long_short_ratio_e8
        ),
        (207_510_000, 148_030_000)
    );
    assert_eq!(row.open_time_us, at_ms(0).0);
    assert_eq!(
        row.available_at_us,
        at_ms(60_000).0,
        "received at +25 s, usable at the close"
    );
    Ok(())
}

#[test]
fn settlements_are_labelled_like_the_archive_with_their_interval() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = ContextSink::default();
    let request = PublicRestRequest::funding_rate(Symbol::BTC, 3)?;
    let rows: Vec<String> = [-8, -4, 0]
        .iter()
        .map(|h| {
            format!(
                r#"{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"-0.00001670","markPrice":"1"}}"#,
                T0_MS + h * 3_600_000 + 4
            )
        })
        .collect();
    let body = format!("[{}]", rows.join(","));
    core.apply_input(polled(&request, &body, at_ms(30_000))?, &mut sink)?;
    let funding: Vec<_> = sink
        .rows
        .iter()
        .filter_map(|row| match row {
            ContextRow::Funding(_, row) => Some(row.clone()),
            _ => None,
        })
        .collect();
    assert_eq!(funding.len(), 2, "the oldest row has no interval");
    let last = funding.last().ok_or("row")?;
    assert_eq!(last.funding_interval_hours, 4);
    assert_eq!(last.funding_rate_e8, -1_670);
    assert_eq!(last.funding_time_us, at_ms(4).0);
    assert_eq!(
        last.open_time_us,
        at_ms(0).0,
        "the 1m bar closing at or after 00:00:00.004"
    );
    assert_eq!(last.available_at_us, at_ms(60_000).0);
    Ok(())
}

#[test]
fn hyperliquid_float_artefacts_round_half_even_and_funding_jitter_keeps_the_interval() -> TestResult
{
    use crypto_runtime::live::hyperliquid::parse_decimal_e8_half_even;
    assert_eq!(
        parse_decimal_e8_half_even("5632671.3799999962")?,
        563_267_138_000_000
    );
    assert_eq!(
        parse_decimal_e8_half_even("38381.40538")?,
        3_838_140_538_000
    );
    assert_eq!(
        parse_decimal_e8_half_even("1.000000005")?,
        100_000_000,
        "half to even"
    );
    assert_eq!(
        parse_decimal_e8_half_even("1.000000015")?,
        100_000_002,
        "half to even"
    );
    assert_eq!(
        parse_decimal_e8_half_even("198507000.0")?,
        19_850_700_000_000_000
    );
    for bad in ["", "-1", "1e5", "0x10", "1.2.3"] {
        assert!(parse_decimal_e8_half_even(bad).is_err(), "{bad}");
    }
    // Measured shape 2026-09-27: fundingTime 1790438400001 then 1790467200000 then 1790496000001.
    let request = PublicRestRequest::funding_rate(Symbol::BTC, 3)?;
    let body = r#"[{"symbol":"BTCUSDT","fundingTime":1790438400001,"fundingRate":"-0.00000545"},{"symbol":"BTCUSDT","fundingTime":1790467200000,"fundingRate":"0.00004703"},{"symbol":"BTCUSDT","fundingTime":1790496000001,"fundingRate":"0.00001449"}]"#;
    let frames = decode_rest_body(&request, body.as_bytes(), Ts(1_790_496_030_000_000))?;
    let hours: Vec<Option<i32>> = frames
        .iter()
        .map(|f| match f.payload {
            MarketPayload::FundingSettlement { interval_hours, .. } => interval_hours,
            _ => None,
        })
        .collect();
    assert_eq!(hours, vec![None, Some(8), Some(8)]);
    Ok(())
}

fn hl_body(open_interest: &str) -> String {
    format!(
        r#"[{{"universe":[{{"name":"BTC","szDecimals":5,"maxLeverage":40}},{{"name":"XRP","szDecimals":0,"maxLeverage":20,"isDelisted":true}}]}},[{{"openInterest":"{open_interest}","funding":"0.0000125"}},{{"openInterest":"5"}}]]"#
    )
}

#[test]
fn hyperliquid_minutes_keep_the_last_sample_under_their_own_venue() -> TestResult {
    let frames = decode_asset_ctxs(hl_body("25000.5").as_bytes(), at_ms(1_000))?;
    assert_eq!(frames.len(), 1, "a delisted coin is not read");
    assert_eq!(
        frames[0].source,
        CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs)
    );
    assert_eq!(frames[0].stream.as_str(), "R13");
    let sequenced = IngestSequencer::new().assign(
        frames[0].clone(),
        crypto_domain::capability::CapabilityState::Ready,
    );
    assert_eq!(sequenced.event.envelope.venue, Venue::Hyperliquid);
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = ContextSink::default();
    for (ms, oi) in [(1_000, "25000.5"), (31_000, "25010.0"), (61_000, "25020.0")] {
        let frames = decode_asset_ctxs(hl_body(oi).as_bytes(), at_ms(ms))?;
        let input = IngestInput::HlPolled {
            kind: HlInfoType::MetaAndAssetCtxs,
            frames,
            at: at_ms(ms),
        };
        core.apply_input(input, &mut sink)?;
    }
    let [ContextRow::HlAssetCtx(Symbol::BTC, row)] = sink.rows.as_slice() else {
        return Err(format!("rows {:?}", sink.rows).into());
    };
    assert_eq!(row.open_time_us, at_ms(0).0);
    assert_eq!(
        row.open_interest_e8, 2_501_000_000_000,
        "the last sample of minute 0"
    );
    assert_eq!(row.max_leverage, 40);
    assert_eq!(row.available_at_us, at_ms(61_000).0);
    Ok(())
}
