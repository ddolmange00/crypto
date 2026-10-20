use super::*;
use crate::kernel::event::{
    EnvelopeFacts, EventPayload, TradeMinuteFact, TradeMinuteIds, TradeMinuteStatsFact,
    build_envelope,
};
use crate::replay::context::{
    ContextSwitches, PositioningPoint, live_funding::FundingView,
    live_positioning::PositioningView, step::read_context_views,
};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Vol};
use crypto_domain::symbol::{Side, Venue};
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};
use crypto_scenario::micro::MicroFeature;
const MIN: i64 = Dur::MINUTE.0;

fn event(
    open: i64,
    publication: Ts,
    seq: u64,
    stats: Option<TradeMinuteStatsFact>,
) -> TradeMinuteEvent {
    let fact = TradeMinuteFact {
        open_time: Ts(open),
        available_at: publication,
        stats,
    };
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(fact.open_time),
            available_at: publication,
            ingest_seq: Some(seq),
            provenance: Provenance::ADirect,
        },
        &EventPayload::TradeMinute(fact),
    )
    .unwrap();
    TradeMinuteEvent { envelope, fact }
}
fn stats(id: u64, buy: i128, sell: i128) -> TradeMinuteStatsFact {
    TradeMinuteStatsFact {
        taker_buy: Vol(buy),
        taker_sell: Vol(sell),
        agg_ids: Some(TradeMinuteIds {
            first: id,
            last: id,
        }),
    }
}

#[test]
fn actual_native_minutes_drive_existing_rf3_and_taker_share_only_at_first_consuming_cut() {
    let cut = Ts(50 * 15 * MIN);
    let seed = ContextSeries {
        positioning_coverage: vec![(Ts(0), Ts(cut.0 + Dur::DAY.0))],
        positioning: (0..21)
        .map(|i| PositioningPoint {
            snapshot_at: Ts(cut.0 - (21 - i) * 5 * MIN),
            admitted_at: Ts(cut.0 - (21 - i) * 5 * MIN + MIN),
            crowd: Rate(if i == 20 {
                400_000_000
            } else {
                100_000_000 + i * 1_000_000
            }),
            top: Rate(100_000_000),
        })
        .collect(),
        ..ContextSeries::default()
    };
    let events: Vec<_> = (0..750)
        .map(|i| {
            let (buy, sell) = if i >= 735 {
                (0, 100_000)
            } else {
                (1000 * (1 + (i / 15) % 7), 0)
            };
            event(
                i * MIN,
                Ts((i + 1) * MIN),
                i as u64 + 1,
                Some(stats(i as u64 + 1, i128::from(buy), i128::from(sell))),
            )
        })
        .collect();
    let tail = TradeTail::default()
        .prepare(&events, &seed, Symbol::BTC, cut)
        .unwrap()
        .unwrap();
    let read = |tail: &TradeTail, at| {
        read_context_views(
            &seed,
            FundingView::seed(&seed),
            PositioningView::seed(&seed),
            tail.view(&seed),
            ContextSwitches::V3_INITIAL,
            at,
            Dur(8 * Dur::HOUR.0),
        )
        .unwrap()
    };
    let before = read(&tail, Ts(cut.0 - 1));
    assert_eq!(before.trade, Some(CapabilityState::Missing));
    assert!(before.micro.is_none());
    let current = read(&tail, cut);
    assert_eq!(current.trade, Some(CapabilityState::Ready));
    assert!(
        seed.trade_coverage.is_empty(),
        "one native row must not add query coverage"
    );
    for (side, expected) in [
        (Side::Short, EvidenceVerdict::Supporting),
        (Side::Long, EvidenceVerdict::Conflicting),
    ] {
        assert_eq!(
            current
                .providers
                .iter()
                .find(|r| r.provider == EvidenceProvider::Rf3 && r.card_side == side)
                .unwrap()
                .verdict,
            expected
        );
    }
    let (micro, publication) = current.micro.as_ref().unwrap();
    assert_eq!(*publication, cut);
    assert!(
        micro
            .supporting
            .iter()
            .any(|e| e.feature == MicroFeature::TakerShare && e.card_side == Side::Short)
    );
    let saved = tail.capture_snapshot(cut).unwrap();
    let cold = TradeTail::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved).unwrap()).unwrap(),
        &seed,
        Symbol::BTC,
        cut,
        saved.budget_usage().unwrap(),
    )
    .unwrap();
    assert_eq!(read(&cold, cut), current);
    let mut broken = events;
    broken[740] = event(740 * MIN, Ts(741 * MIN), 741, None);
    let gap = TradeTail::default()
        .prepare(&broken, &seed, Symbol::BTC, cut)
        .unwrap()
        .unwrap();
    let gapped = read(&gap, cut);
    assert!(
        gapped
            .providers
            .iter()
            .filter(|r| r.provider == EvidenceProvider::Rf3)
            .all(|r| r.verdict == EvidenceVerdict::Unknown)
    );
    assert!(
        gapped
            .micro
            .unwrap()
            .0
            .unknown
            .iter()
            .any(|e| e.feature == MicroFeature::TakerShare)
    );
    assert_eq!(
        tail.view(&seed).state(Ts(cut.0 + MIN)),
        CapabilityState::Stale
    );
}

#[test]
fn original_publication_full_id_bits_zero_and_gap_survive_bounded_cold_restore() {
    let seed = ContextSeries::default();
    let at = Ts(3 * MIN);
    let rows = vec![
        event(0, Ts(MIN), 1, Some(stats(u64::MAX, 1i128 << 80, 17))),
        event(
            MIN,
            Ts(2 * MIN),
            2,
            Some(TradeMinuteStatsFact {
                taker_buy: Vol(0),
                taker_sell: Vol(0),
                agg_ids: None,
            }),
        ),
        event(2 * MIN, at, 3, None),
    ];
    let tail = TradeTail::default()
        .prepare(&rows, &seed, Symbol::BTC, at)
        .unwrap()
        .unwrap();
    let saved = tail.capture_snapshot(at).unwrap();
    let limits = saved.budget_usage().unwrap();
    let cold = TradeTail::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved).unwrap()).unwrap(),
        &seed,
        Symbol::BTC,
        at,
        limits,
    )
    .unwrap();
    assert_eq!(cold.capture_snapshot(at).unwrap(), saved);
    assert_eq!(cold.view(&seed).state(at), CapabilityState::Gapped);
    assert_ne!(
        cold.view(&seed).points(at, 3)[1].tape,
        cold.view(&seed).points(at, 3)[2].tape
    );
    let repeat = event(0, Ts(at.0 + 1), 4, rows[0].fact.stats);
    let repeated = cold
        .prepare(&[repeat], &seed, Symbol::BTC, Ts(at.0 + 1))
        .unwrap()
        .unwrap();
    assert_eq!(repeated.capture_snapshot(at).unwrap(), saved);
    let correction = event(0, at, 4, Some(stats(u64::MAX, 1, 17)));
    assert!(cold.prepare(&[correction], &seed, Symbol::BTC, at).is_err());
    assert!(
        TradeTail::restore_snapshot_checked(
            saved.clone(),
            &seed,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_entries: 2,
                ..limits
            }
        )
        .is_err()
    );
    let mut invalid = saved;
    invalid.rows[0].admitted_cut = Ts(MIN - 1);
    assert!(TradeTail::restore_snapshot_checked(invalid, &seed, Symbol::BTC, at, limits).is_err());
}
