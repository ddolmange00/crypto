//! Mid-period history origin: pending H1 bars can open before the seed's retention origin.
//! The component restores at the same kernel cut and must preserve the next real H4 closes.
mod kernel_fixture;

use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::producers::StreamLimits;
use crypto_runtime::kernel::{Kernel, OwnedSymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};

fn candle(minute: i64) -> Fallible<Bar> {
    let open = 10_000.0 + (minute % 23) as f64;
    kernel_fixture::minute_bar(
        SYNTH_START + minute * MINUTE,
        open,
        open + 2.0,
        open - 2.0,
        open + 1.0,
    )
}

#[test]
fn mid_period_pending_history_roundtrip_and_reordered_import_refusal() -> Fallible<()> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.stfs = vec![Tf::H4];
    config.genesis_at = Ts(SYNTH_START + 30 * MINUTE);
    let seed_bars = (0..30).map(candle).collect::<Fallible<Vec<_>>>()?;
    let create = || -> Fallible<Kernel<'_>> {
        Ok(Kernel::create_owned(
            &config,
            vec![OwnedSymbolSource {
                symbol: Symbol::BTC,
                book: kernel_fixture::synthetic_book(&seed_bars)?,
                history_start: Ts(SYNTH_START + 15 * MINUTE),
                last_close: config.genesis_at,
                context: &EMPTY_CONTEXT,
                limits: StreamLimits {
                    max_bars_per_tf: 32,
                    max_zones: 128,
                    max_revisions: 1024,
                    max_live_members: 128,
                },
            }],
            None,
        )?)
    };
    let mut uninterrupted = create()?;
    let mut restored = create()?;
    for minute in 30..131 {
        let step = kernel_fixture::bar_step(&candle(minute)?)?;
        assert_eq!(
            uninterrupted.step(&step.batch, &step.payloads)?,
            restored.step(&step.batch, &step.payloads)?
        );
    }
    let at = Ts(SYNTH_START + 131 * MINUTE);
    let limits = SnapshotLimits {
        max_entries: 20_000,
        max_string_bytes: 10_000,
    };
    let saved = restored.capture_owned_history_snapshot(at)?;
    let pending = &saved.symbols.first().ok_or("missing BTC history")?.pending;
    let h1_opens: Vec<_> = pending
        .iter()
        .filter(|bar| bar.tf == Tf::H1)
        .map(|bar| bar.open_time)
        .collect();
    assert_eq!(
        h1_opens,
        vec![Ts(SYNTH_START), Ts(SYNTH_START + 60 * MINUTE)]
    );
    let wire = serde_json::to_vec(&saved)?;
    restored.restore_owned_history_snapshot_checked(serde_json::from_slice(&wire)?, at, limits)?;
    assert_eq!(
        wire,
        serde_json::to_vec(&restored.capture_owned_history_snapshot(at)?)?
    );

    let mut reordered = saved;
    let pending = &mut reordered
        .symbols
        .first_mut()
        .ok_or("missing BTC history")?
        .pending;
    let indices: Vec<_> = pending
        .iter()
        .enumerate()
        .filter(|(_, bar)| bar.tf == Tf::H1)
        .map(|(index, _)| index)
        .collect();
    let first = *indices.first().ok_or("first pending H1")?;
    let second = *indices.get(1).ok_or("second pending H1")?;
    pending.swap(first, second);
    assert!(
        restored
            .restore_owned_history_snapshot_checked(reordered, at, limits)
            .is_err()
    );
    assert_eq!(
        wire,
        serde_json::to_vec(&restored.capture_owned_history_snapshot(at)?)?,
        "refused import must leave every existing history owner unchanged"
    );

    for minute in 131..481 {
        let step = kernel_fixture::bar_step(&candle(minute)?)?;
        assert_eq!(
            uninterrupted.step(&step.batch, &step.payloads)?,
            restored.step(&step.batch, &step.payloads)?,
            "continuation at {:?}",
            step.batch.decision_at
        );
        assert_eq!(uninterrupted.chain(), restored.chain());
    }
    assert_eq!(
        uninterrupted.state().build_summary(),
        restored.state().build_summary()
    );
    Ok(())
}
