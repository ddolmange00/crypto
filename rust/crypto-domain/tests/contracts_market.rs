//! Market-side contract invariants: T45 (core symbols only), T01 (seconds/milliseconds fixture and
//! PIT), envelope registry, bar and instrument rules, authority (ARCHITECTURE.md §2 · §5-3 · §6-3).
use crypto_domain::authority::{
    AuthorityState, AuthorityStateFields, GENESIS_REASON, INBOX_UNREADABLE_REASON, KillMode,
    OperatorCommand, OperatorCommandFields, OperatorCommandKind,
};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::capability::CapabilityState;
use crypto_domain::capital::DenialReason;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId, TapeOrderKey};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{Digest32, EventId};
use crypto_domain::instrument::{
    InstrumentHistory, InstrumentHistoryFields, InstrumentSpec, InstrumentSpecFields, QtyDenied,
};
use crypto_domain::num::{Money, Px, Qty, Rate, Ts, Vol};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue, symbol_rank};
use crypto_domain::time::{
    self, EpochUnit, MARKET_DATA_EPOCH_WINDOW, Tf, TimeError, check_bar_available_at,
};
use serde_json::json;

/// 2026-09-18T08:00:00Z.
const H1_OPEN: Ts = Ts(1_789_718_400_000_000);

fn envelope_json(symbol: &str, stream: &str) -> serde_json::Value {
    json!({
        "event_id": "00".repeat(32),
        "venue": "binance_um",
        "symbol": symbol,
        "stream": stream,
        "source_event_time": H1_OPEN.0,
        "received_at": H1_OPEN.0 + 3_600_500_000,
        "available_at": H1_OPEN.0 + 3_600_500_000,
        "venue_seq": null,
        "ingest_seq": 1,
        "schema_version": 1,
        "source_revision": 0,
        "payload_hash": "ab".repeat(32),
        "provenance": "A_DIRECT",
        "quality": "READY",
        "capability_id": "OHLCV_1M",
    })
}

#[test]
fn t45_non_core_symbol_is_not_representable() {
    assert_eq!(
        CORE_SYMBOLS.map(Symbol::code),
        ["BTC", "ETH", "SOL", "XRP", "BNB"]
    );
    assert_eq!(CORE_SYMBOLS.map(symbol_rank), [0, 1, 2, 3, 4]);
    for code in ["DOGE", "btc", "BTCUSDT", "", " BTC"] {
        let error = Symbol::parse(code).unwrap_err();
        assert!(
            error.to_string().starts_with("SYMBOL_NOT_ALLOWED"),
            "{error}"
        );
        assert_eq!(DenialReason::from(error), DenialReason::SymbolNotAllowed);
    }
    for symbol in CORE_SYMBOLS {
        assert_eq!(Symbol::parse(symbol.code()), Ok(symbol));
        assert_eq!(
            Symbol::from_binance_um_code(symbol.binance_um_code()),
            Ok(symbol)
        );
    }
    assert!(Symbol::from_binance_um_code("DOGEUSDT").is_err());
}

#[test]
fn t45_envelope_with_non_core_symbol_is_refused_at_load() {
    let ok: EventEnvelope = serde_json::from_value(envelope_json("ETH", "R1")).unwrap();
    assert_eq!(ok.symbol, Some(Symbol::ETH));
    let error = serde_json::from_value::<EventEnvelope>(envelope_json("DOGE", "R1")).unwrap_err();
    assert!(error.to_string().contains("SYMBOL_NOT_ALLOWED"), "{error}");
    let error = serde_json::from_value::<EventEnvelope>(envelope_json("BTC", "R14")).unwrap_err();
    assert!(
        error
            .to_string()
            .contains("not in the kernel input registry"),
        "{error}"
    );
    assert_eq!(
        StreamId::from_registry("R11").map(StreamId::as_str),
        Some("R11")
    );
    assert!(StreamId::from_registry("r1").is_none());
    let mut extra = envelope_json("BTC", "R1");
    extra["price"] = json!(1);
    assert!(serde_json::from_value::<EventEnvelope>(extra).is_err());
}

#[test]
fn t01_seconds_read_as_milliseconds_is_refused() {
    let raw = 1_726_963_200;
    // Read as milliseconds this is 1970-01-20T23:42:43.200Z.
    let misread_us = raw * 1_000;
    assert_eq!(
        time::civil_from_days(misread_us / 86_400_000_000),
        Ok((1970, 1, 20))
    );
    assert_eq!(
        time::parse_epoch(raw, EpochUnit::Millis, MARKET_DATA_EPOCH_WINDOW),
        Err(TimeError::Implausible {
            raw,
            unit: EpochUnit::Millis
        })
    );
    // 2024-09-22T00:00:00Z when read as the seconds it is.
    let ts = time::parse_epoch(raw, EpochUnit::Seconds, MARKET_DATA_EPOCH_WINDOW).unwrap();
    assert_eq!(ts, Ts(1_726_963_200_000_000));
    assert_eq!(
        time::civil_from_days(ts.0 / 86_400_000_000),
        Ok((2024, 9, 22))
    );
    assert!(time::parse_epoch(raw * 1_000, EpochUnit::Seconds, MARKET_DATA_EPOCH_WINDOW).is_err());
}

#[test]
fn t01_binance_close_time_is_never_available_at() {
    let close = Tf::H1.bar_close(H1_OPEN).unwrap();
    let binance_close_time = Ts(close.0 - 1_000);
    assert_eq!(
        check_bar_available_at(H1_OPEN, Tf::H1, binance_close_time),
        Err(TimeError::AvailableBeforeClose {
            available_at: binance_close_time,
            close
        })
    );
    assert_eq!(check_bar_available_at(H1_OPEN, Tf::H1, close), Ok(()));
}

#[test]
fn t01_step_batch_refuses_an_event_available_after_decision() {
    let decision_at = Ts(H1_OPEN.0 + 3_600_000_000 + 2_000_000);
    let barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary: Ts(H1_OPEN.0 + 3_600_000_000),
        present_mask: CORE_SYMBOLS.into_iter().collect(),
        closed_at: decision_at,
    })
    .unwrap();
    let early: EventEnvelope = serde_json::from_value(envelope_json("BTC", "R1")).unwrap();
    let mut late = early.clone();
    late.available_at = Ts(decision_at.0 + 1);
    let batch = |events| {
        StepBatch::try_from(StepBatchFields {
            decision_at,
            boundary: barrier.boundary,
            events,
            barrier: barrier.clone(),
        })
    };
    assert!(batch(vec![early.clone()]).is_ok());
    assert!(matches!(
        batch(vec![early, late]),
        Err(ContractError::Invariant {
            object: "StepBatch",
            ..
        })
    ));
    assert!(
        BarrierClosed::try_from(BarrierClosedFields {
            boundary: Ts(H1_OPEN.0 + 1),
            present_mask: Default::default(),
            closed_at: decision_at,
        })
        .is_err()
    );
}

#[test]
fn tape_order_key_follows_section_5_5() {
    let at = H1_OPEN;
    let bar = |tf, symbol| {
        TapeOrderKey::new(
            at,
            EventClass::Bar,
            Some(tf),
            Some(symbol),
            Some(Venue::BinanceUm),
            None,
            Some(1),
        )
    };
    let authority = TapeOrderKey::new(
        at,
        EventClass::AuthorityChanged,
        None,
        None,
        None,
        None,
        Some(9),
    );
    let mark = TapeOrderKey::new(
        at,
        EventClass::Mark,
        None,
        Some(Symbol::BTC),
        None,
        None,
        Some(0),
    );
    let clock = TapeOrderKey::new(at, EventClass::ClockTick, None, None, None, None, None);
    let mut keys = [
        clock,
        mark,
        bar(Tf::M1, Symbol::BTC),
        bar(Tf::MO1, Symbol::BNB),
        bar(Tf::H1, Symbol::ETH),
        bar(Tf::H1, Symbol::BTC),
        authority,
    ];
    keys.sort();
    assert_eq!(
        keys,
        [
            authority,
            bar(Tf::MO1, Symbol::BNB),
            bar(Tf::H1, Symbol::BTC),
            bar(Tf::H1, Symbol::ETH),
            bar(Tf::M1, Symbol::BTC),
            mark,
            clock
        ]
    );
    let later = TapeOrderKey::new(
        Ts(at.0 + 1),
        EventClass::AuthorityChanged,
        None,
        None,
        None,
        None,
        None,
    );
    assert!(clock < later);
}

fn bar_fields() -> BarFields {
    BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::H1,
        open_time: H1_OPEN,
        open: Px(7_779_368_000_000),
        high: Px(7_791_000_000_000),
        low: Px(7_760_050_000_000),
        close: Px(7_781_210_000_000),
        volume: Vol(123_456_789),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    }
}

#[test]
fn bar_is_half_open_on_its_grid_with_consistent_ohlc() {
    let bar = Bar::try_from(bar_fields()).unwrap();
    assert_eq!(bar.close_time().unwrap(), Ts(H1_OPEN.0 + 3_600_000_000));
    assert_eq!(bar.bar_ref().unwrap().close_time, bar.close_time().unwrap());
    let mut misaligned = bar_fields();
    misaligned.open_time = Ts(H1_OPEN.0 + 60_000_000);
    assert!(Bar::try_from(misaligned).is_err());
    let mut inverted = bar_fields();
    inverted.high = Px(7_700_000_000_000);
    assert!(Bar::try_from(inverted).is_err());
    let mut negative_volume = bar_fields();
    negative_volume.volume = Vol(-1);
    assert!(Bar::try_from(negative_volume).is_err());
    let mut json = serde_json::to_value(Bar::try_from(bar_fields()).unwrap()).unwrap();
    assert_eq!(json["volume"], json!({ "i128": "123456789" }));
    json["close"] = json!(9_000_000_000_000_i64);
    assert!(
        serde_json::from_value::<Bar>(json).is_err(),
        "deserialize runs the invariants"
    );
}

fn spec(effective_from: i64, step: i64) -> Result<InstrumentSpec, ContractError> {
    InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        effective_from: Ts(effective_from),
        tick: Px(10_000_000),
        step: Qty(step),
        min_qty: Qty(100_000),
        min_notional: Money(50 * 10_000_000_000_000_000),
        mmr: Rate(400_000),
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })
}

#[test]
fn floor_qty_never_rounds_up_and_denies_below_minimums() {
    let btc = spec(0, 100_000).unwrap();
    let price = Px(8_215_000_000_000);
    assert_eq!(btc.floor_qty(Qty(4_607_770), price), Ok(Qty(4_600_000)));
    assert!(matches!(
        btc.floor_qty(Qty(99_999), price),
        Err(QtyDenied::BelowMinQty { .. })
    ));
    // 0.001 BTC at 1,000 USDT = 1 USDT < 50 USDT.
    assert!(matches!(
        btc.floor_qty(Qty(100_000), Px(100_000_000_000)),
        Err(QtyDenied::BelowMinNotional { .. })
    ));
    assert_eq!(
        btc.stop_outward(Px(8_268_012_345_678), crypto_domain::symbol::Side::Short),
        Ok(Px(8_268_020_000_000))
    );
    let mut bad = serde_json::to_value(spec(0, 100_000).unwrap()).unwrap();
    bad["mmr"] = json!(100_000_000);
    assert!(
        serde_json::from_value::<InstrumentSpec>(bad).is_err(),
        "mmr < 1"
    );
}

#[test]
fn spec_at_picks_the_latest_spec_in_force() {
    let history = InstrumentHistory::try_from(InstrumentHistoryFields {
        specs: vec![spec(0, 100_000).unwrap(), spec(1_000, 1_000_000).unwrap()],
    })
    .unwrap();
    assert_eq!(
        history
            .spec_at(Venue::BinanceUm, Symbol::BTC, Ts(999))
            .unwrap()
            .step,
        Qty(100_000)
    );
    assert_eq!(
        history
            .spec_at(Venue::BinanceUm, Symbol::BTC, Ts(1_000))
            .unwrap()
            .step,
        Qty(1_000_000)
    );
    assert!(
        history
            .spec_at(Venue::BinanceUm, Symbol::ETH, Ts(5))
            .is_err()
    );
    assert!(
        history
            .spec_at(Venue::BinanceUm, Symbol::BTC, Ts(-1))
            .is_err()
    );
    assert!(
        InstrumentHistory::try_from(InstrumentHistoryFields {
            specs: vec![spec(1_000, 1).unwrap(), spec(0, 1).unwrap()],
        })
        .is_err()
    );
}

#[test]
fn genesis_authority_takes_no_new_risk() {
    let genesis = AuthorityState::genesis(H1_OPEN);
    assert_eq!(genesis.kill_epoch, 1);
    assert_eq!(genesis.mode, KillMode::Entries);
    assert_eq!(genesis.reason, GENESIS_REASON);
    assert_eq!(
        (GENESIS_REASON, INBOX_UNREADABLE_REASON),
        ("genesis", "inbox_unreadable"),
        "ARCHITECTURE.md §6-3 rules 1 and 4"
    );
    assert!(!genesis.mode.allows_new_risk());
    assert!(!KillMode::Flatten.allows_new_risk());
    assert!(KillMode::Clear.allows_new_risk());
    assert_eq!(
        OperatorCommandKind::KillFlatten.target_mode(),
        KillMode::Flatten
    );
    assert_eq!(
        OperatorCommandKind::KillClear.target_mode(),
        KillMode::Clear
    );
    for (epoch, reason) in [(0, "x"), (1, " ")] {
        assert!(
            AuthorityState::try_from(AuthorityStateFields {
                kill_epoch: epoch,
                mode: KillMode::Clear,
                reason: reason.to_string(),
                tripped_at: H1_OPEN,
                available_at: H1_OPEN,
            })
            .is_err()
        );
    }
}

fn command_fields() -> OperatorCommandFields {
    OperatorCommandFields {
        seq: 3,
        nonce: "5f0c8c1d".to_string(),
        command: OperatorCommandKind::KillClear,
        reason: "대표님 kill-clear".to_string(),
        requested_by: "arm_a:storage.kill.clear_manual".to_string(),
        requested_at_us: Ts(H1_OPEN.0 + 10),
    }
}

#[test]
fn operator_command_matches_the_inbox_schema() {
    let command = OperatorCommand::try_from(command_fields()).unwrap();
    assert!(command.applies_after_genesis(H1_OPEN));
    assert!(
        !command.applies_after_genesis(Ts(H1_OPEN.0 + 11)),
        "rows before genesis never apply"
    );
    let json = serde_json::to_value(&command).unwrap();
    assert_eq!(json["command"], "KILL_CLEAR");
    let mutations: [fn(&mut OperatorCommandFields); 5] = [
        |f| f.seq = 0,
        |f| f.nonce = "  ".to_string(),
        |f| f.reason = String::new(),
        |f| f.requested_by = "\t".to_string(),
        |f| f.requested_at_us = Ts(-1),
    ];
    for mutate in mutations {
        let mut fields = command_fields();
        mutate(&mut fields);
        assert!(OperatorCommand::try_from(fields).is_err());
    }
    let mut unknown = json.clone();
    unknown["command"] = json!("KILL_ALL");
    assert!(serde_json::from_value::<OperatorCommand>(unknown).is_err());
    let mut missing = json;
    missing.as_object_mut().unwrap().remove("requested_by");
    assert!(serde_json::from_value::<OperatorCommand>(missing).is_err());
}

#[test]
fn enum_wire_names_follow_the_canon() {
    assert_eq!(
        serde_json::to_value(Provenance::ADirect).unwrap(),
        "A_DIRECT"
    );
    assert_eq!(
        serde_json::to_value(Provenance::DEstimated).unwrap(),
        "D_ESTIMATED"
    );
    assert_eq!(
        serde_json::to_value(CapabilityState::OutOfOrder).unwrap(),
        "OUT_OF_ORDER"
    );
    assert_eq!(
        serde_json::to_value(crypto_domain::capability::Capability::Ohlcv1m).unwrap(),
        "OHLCV_1M"
    );
    assert_eq!(
        serde_json::to_value(KillMode::Entries).unwrap(),
        "KILL_ENTRIES"
    );
    assert_eq!(
        serde_json::to_value(Venue::BinanceUm).unwrap(),
        "binance_um"
    );
    assert_eq!(serde_json::to_value(Tf::MO1).unwrap(), "MO1");
    assert_eq!(
        serde_json::to_value(EventId(Digest32([1; 32]))).unwrap(),
        "01".repeat(32)
    );
    assert!(
        Digest32::from_hex(&"AB".repeat(32)).is_err(),
        "uppercase hex is not canonical"
    );
    assert!(serde_json::from_value::<Money>(json!({ "i128": "+5" })).is_err());
    assert!(serde_json::from_value::<Money>(json!({ "i128": "05" })).is_err());
    assert!(serde_json::from_value::<Money>(json!({ "i128": "5", "x": 1 })).is_err());
    assert_eq!(
        serde_json::from_value::<Money>(json!({ "i128": "-5" })).unwrap(),
        Money(-5)
    );
}
