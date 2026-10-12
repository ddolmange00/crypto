//! Separate I46 source fixture: five normally aggregated histories, one native account.
//! No card/order/state injection or restored owner grants a new approval here.
use super::*;
use crypto_domain::bar::SeriesOrigin;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Dur, Px};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::RegistrySnapshot;
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_map::blocking::{Mo1Status, evaluate_mo1_status};
use crypto_runtime::dump::book::MAP_TFS;
use crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION;
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryLimits,
};
use crypto_scenario::bundle::BundleCatalog;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::CampaignCommonBounds;

// Exactly F1's 1,120 complete days and F2's 6,200 live source minutes, for all five markets.
// Each additional book materializes once/day, preserving the production bounded aggregator.
const WARM_DAYS: i64 = 1120;
const EXTRA_SYMBOLS: [Symbol; 3] = [Symbol::SOL, Symbol::XRP, Symbol::BNB];

#[test]
fn five_ready_native_histories_share_capital_partial_release_and_two_symbol_fills() -> Fallible<()>
{
    let config = build_config()?;
    let (btc, eth, mut bars) = first::history(DECISION_MINUTES)?;
    let extra = build_extra_history(&config, &mut bars)?;
    let mut books = vec![(Symbol::BTC, btc), (Symbol::ETH, eth)];
    books.extend(extra);
    validate_histories(&books, &config)?;
    let last = bars.last().ok_or("CORE5 live bars")?[0].close_time()?;
    let dir = tempfile::Builder::new()
        .prefix("i46_whole_core5_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        books
            .iter()
            .map(|(symbol, book)| first::source(book, last, *symbol))
            .collect(),
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    assert!(kernel.state().campaigns.is_empty() && kernel.state().orders.is_empty());
    let (partial, gates) = execute_prefix_with(&mut kernel, &config, &bars, build_step)?;
    // Same actual reservation, QUEUE partial, pending cancellation and terminal release proofs
    // as the retained partial-market test; no manual release or synthetic grant enters Kernel.
    validate_other_symbol_approval(&kernel, &partial, &gates)?;
    validate_released_capacity_needed(&kernel, &config, &partial, &gates)?;
    validate_durable_receipts(&kernel, &path, &partial, &gates)?;
    validate_native_readiness(&kernel, &config)?;
    validate_native_capacity(&kernel, &config)?;
    execute_after_approval(&mut kernel, &config, &bars, &partial, &gates)?;
    validate_two_symbol_receipts(&kernel, &path)?;
    validate_shared_account(&kernel, &config)?;
    verify_accounting_boundary(&kernel, &path)?;
    Ok(())
}

fn build_config() -> Fallible<KernelConfig> {
    let mut config = core5_config()?;
    config.config_hash = canonical_digest(
        "crypto.test.I46WholeCore5CapitalConfig.v1",
        &(
            config.config_hash,
            CORE_SYMBOLS,
            WARM_DAYS,
            DECISION_MINUTES,
            config.policies.risk.r_fraction.0,
            "two_native_ticks_per_minute",
        ),
    )?;
    config.run_key = RunKey(canonical_digest(
        "crypto.test.I46WholeCore5CapitalRun.v1",
        &(config.config_hash, KERNEL_ENGINE_VERSION),
    )?);
    let loaded = crypto_runtime::bundle_cli::load_bundle_catalog(&repo_root().join("strategies"))?;
    let original = config.package_registry.snapshot();
    let mut active = original.active.clone();
    let mut catalog = BundleCatalog::default();
    for binding in &mut active {
        let bundle = loaded
            .fetch(&binding.key)
            .ok_or("original current-engine A/B body")?;
        assert_eq!(bundle.ir().engine_version, KERNEL_ENGINE_VERSION);
        assert_eq!(binding.content_hash, bundle.manifest().content_hash);
        assert_eq!(binding.ir_hash, bundle.manifest().ir_hash);
        binding.symbols = BTreeSet::from(CORE_SYMBOLS);
        catalog.insert(bundle.clone())?;
    }
    assert_eq!(
        active.len(),
        2,
        "exact original reference A/B package bodies"
    );
    config.package_registry = PackageRegistry::create(
        catalog,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: config.config_hash,
            symbols: BTreeSet::from(CORE_SYMBOLS),
            scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
            capabilities: CORE_SYMBOLS
                .into_iter()
                .map(|s| ((Some(s), Capability::Ohlcv1m), CapabilityState::Ready))
                .collect(),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        // Exactly first_trade_fixture's original registry bounds; no budget expansion.
        RegistryLimits {
            max_package_versions: 4,
            max_frozen_bytes: 256 * 1024,
            max_active: 4,
            max_command_receipts: 8,
            max_request_bytes: 64 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active,
        },
    )?;
    for symbol in CORE_SYMBOLS {
        for (tf, variant, id) in [
            (
                Tf::H1,
                crypto_domain::scenario::CardVariant::SbR,
                "REFERENCE_A",
            ),
            (
                Tf::H4,
                crypto_domain::scenario::CardVariant::SxA,
                "REFERENCE_B",
            ),
        ] {
            let pins = config.package_registry.select_pins(
                symbol,
                tf,
                variant,
                variant.kind(),
                &BTreeMap::new(),
            )?;
            assert!(
                pins.iter().any(|pin| pin.key.id == id),
                "{symbol:?} {tf:?} original scope"
            );
        }
    }
    assert_eq!(
        config.policies.risk.margin_mode,
        crypto_campaign::policy::MarginMode::Isolated
    );
    assert_eq!(
        config.policies.risk.max_leverage,
        crypto_campaign::policy::CampaignRiskPolicy::v3_initial().max_leverage
    );
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    assert_eq!(
        config.specs.keys().copied().collect::<BTreeSet<_>>(),
        BTreeSet::from(CORE_SYMBOLS)
    );
    Ok(config)
}

fn build_extra_history(
    config: &KernelConfig,
    live: &mut [Vec<Bar>],
) -> Fallible<Vec<(Symbol, BarBook)>> {
    let mut books = EXTRA_SYMBOLS
        .into_iter()
        .map(|symbol| Ok((symbol, BarBook::new(Venue::BinanceUm, symbol)?)))
        .collect::<Fallible<Vec<_>>>()?;
    let seed_price = first::bar(-1)?.close;
    for minute in -WARM_DAYS * 24 * 60..DECISION_MINUTES {
        let original = first::bar(minute)?;
        for (symbol, book) in &mut books {
            let mut fields = original.clone().into_fields();
            fields.series_id.symbol = *symbol;
            if minute >= 0 {
                // These three markets have ordinary upward minute observations after the
                // rich warmup, without F1's hand-designed BTC sweep or ETH support break.
                // They stay eligible markets; this fixture does not require all five to trade.
                // Two actual venue ticks/minute is explicit synthetic market input, not risk
                // tuning. Original tick/step/MMR/min-notional/approval policies remain intact.
                let tick = config.specs[symbol].tick.0;
                let base = seed_price.0 / tick * tick;
                let open = base
                    .checked_add(minute * 2 * tick)
                    .ok_or("market price overflow")?;
                let close = open.checked_add(2 * tick).ok_or("market price overflow")?;
                fields.open = Px(open);
                fields.close = Px(close);
                fields.high = Px(close + tick);
                fields.low = Px(open - tick);
            }
            let bar = Bar::try_from(fields)?;
            book.apply_minute(bar.clone())?;
            if minute >= 0 {
                live[usize::try_from(minute)?].push(bar.clone());
            }
            if (minute + 1) % 1440 == 0 {
                book.materialize_through(bar.close_time()?)?;
            }
        }
    }
    let end = Ts(SYNTH_START + DECISION_MINUTES * MINUTE);
    for (_, book) in &mut books {
        book.materialize_through(end)?;
    }
    assert_eq!(live.len(), usize::try_from(DECISION_MINUTES)?);
    for bars in live {
        assert_eq!(bars.len(), CORE_SYMBOLS.len());
    }
    Ok(books)
}

fn validate_histories(books: &[(Symbol, BarBook)], config: &KernelConfig) -> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let from = first::source(&books[0].1, seed, Symbol::BTC).history_start;
    assert_eq!(books.len(), CORE_SYMBOLS.len());
    assert_eq!(config.policies.map.min_history.d1, Some(365));
    for (symbol, book) in books {
        assert_eq!(book.source().symbol, *symbol);
        assert_eq!(book.source().venue, Venue::BinanceUm);
        assert_eq!(book.source().origin, SeriesOrigin::Native);
        assert!(book.read_unread().is_empty());
        for tf in MAP_TFS {
            let bars = book
                .read_closed(tf, from, seed)
                .ok_or("native map timeframe")?;
            assert!(!bars.is_empty(), "{symbol:?} missing {tf:?}");
            assert!(bars.iter().all(|b| b.finalized
                && b.series_id.symbol == *symbol
                && b.tf == tf
                && b.close_time().is_ok_and(|close| close <= seed)));
        }
        let d1 = book.read_closed(Tf::D1, from, seed).ok_or("D1 history")?;
        let mo1 = book.read_closed(Tf::MO1, from, seed).ok_or("MO1 history")?;
        assert!(d1.len() >= 365, "{symbol:?}: {} native closed D1", d1.len());
        assert_eq!(
            evaluate_mo1_status(
                u32::try_from(mo1.len())?,
                u32::try_from(d1.len())?,
                &config.policies.map
            )?,
            Mo1Status::Ready,
            "{symbol:?}"
        );
    }
    Ok(())
}

fn build_step(bars: &[Bar]) -> Fallible<TapeStep> {
    assert_eq!(bars.len(), CORE_SYMBOLS.len());
    let mut step = first::step(bars)?;
    assert_eq!(
        step.batch.barrier.present_mask,
        BTreeSet::from(CORE_SYMBOLS)
    );
    for bar in bars {
        assert_eq!(bar.tf, Tf::M1);
        assert!(bar.finalized && !bar.late && bar.bar_source_revision == 0);
        assert_eq!(bar.close_time()?, step.batch.boundary);
    }
    if step.batch.boundary == Ts(SYNTH_START + MINUTE) {
        for symbol in CORE_SYMBOLS {
            first::capability(&mut step, CapabilityState::Ready, symbol)?;
        }
    }
    Ok(step)
}

fn validate_native_readiness(kernel: &Kernel<'_>, config: &KernelConfig) -> Fallible<()> {
    let at = kernel
        .state()
        .last_decision_at
        .ok_or("completed CORE5 cut")?;
    let aux = kernel.capture_aux_snapshot(at)?;
    assert_eq!(aux.symbols.len(), CORE_SYMBOLS.len());
    for source in aux.symbols {
        assert_eq!(
            source.counts.map_errors, 0,
            "{:?} native map errors",
            source.symbol
        );
        assert_eq!(
            (
                source.counts.lsm_errors,
                source.counts.trend_errors,
                source.counts.book_errors
            ),
            (0, 0, 0),
            "{:?} native producers",
            source.symbol
        );
        assert!(source.counts.steps > 0 && source.last_data == Some(at));
        assert_eq!(
            kernel
                .state()
                .capabilities
                .get(&(Some(source.symbol), Capability::Ohlcv1m))
                .copied()
                // authority.rs::apply_capabilities uses default Ready and elides that value.
                .unwrap_or(CapabilityState::Ready),
            CapabilityState::Ready
        );
        validate_increase_readiness(kernel, source.symbol)?;
    }
    assert!(kernel.quarantined().is_empty());
    let axes = kernel.build_readmodel_axes(config.config_hash, Default::default())?;
    let views = axes
        .iter()
        .find(|axis| axis.axis == "map")
        .ok_or("native map projection")?;
    let seen = views
        .rows
        .iter()
        .filter(|row| row.get("kind").and_then(|kind| kind.as_str()) == Some("VIEW"))
        .filter_map(|row| row.get("symbol")?.as_str())
        .map(Symbol::parse)
        .collect::<Result<BTreeSet<_>, _>>()?;
    assert_eq!(
        seen,
        BTreeSet::from(CORE_SYMBOLS),
        "actual native map views for every market"
    );
    let market = axes
        .iter()
        .find(|axis| axis.axis == "assets")
        .ok_or("native market summary in assets projection")?;
    let ready = market
        .rows
        .iter()
        .filter(|row| row["kind"] == "SUMMARY")
        .map(|row| {
            assert_eq!(row["status"], "READY");
            assert_eq!(row["last_close_us"], at.0);
            Ok(Symbol::parse(
                row["symbol"].as_str().ok_or("market symbol")?,
            )?)
        })
        .collect::<Fallible<BTreeSet<_>>>()?;
    assert_eq!(ready, BTreeSet::from(CORE_SYMBOLS));
    Ok(())
}

fn validate_increase_readiness(kernel: &Kernel<'_>, symbol: Symbol) -> Fallible<()> {
    let registry = &kernel.state().package_registry;
    let mut ready = false;
    for (tf, variant) in [
        (Tf::H1, crypto_domain::scenario::CardVariant::SbR),
        (Tf::H4, crypto_domain::scenario::CardVariant::SxA),
    ] {
        for pin in registry.select_pins(
            symbol,
            tf,
            variant,
            variant.kind(),
            &kernel.state().capabilities,
        )? {
            assert!(
                registry
                    .assess_increase_inputs(&pin, symbol, tf, &kernel.state().capabilities)
                    .passed()
            );
            assert!(registry.can_increase(&pin, symbol, tf, &kernel.state().capabilities));
            ready = true;
        }
    }
    assert!(ready, "{symbol:?} current native increase consumer Ready");
    Ok(())
}

fn execute_after_approval(
    kernel: &mut Kernel<'_>,
    config: &KernelConfig,
    bars: &[Vec<Bar>],
    partial: &PartialOwner,
    gates: &GateEvidence,
) -> Fallible<()> {
    let approved = gates.approved_at.ok_or("actual ETH approval")?;
    let completed = usize::try_from((approved.0 - SYNTH_START) / MINUTE)?;
    let mut stop = None;
    for (index, bars) in bars.iter().enumerate().skip(completed) {
        let mut step = build_step(bars)?;
        append_market(&mut step, kernel.state(), config, bars, index, false)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        market::validate_protected(kernel.state(), &partial.campaign, &mut stop)?;
        validate_one_way_and_grants(kernel.state(), config)?;
        if rows.iter().any(|row| row.kind == K::CapitalReserved) {
            validate_native_capacity(kernel, config)?;
        }
        if rows.iter().any(|row| {
            row.kind == K::FillObserved
                && row.payload["symbol"] == "ETH"
                && row.payload["reduce"] == false
        }) {
            return Ok(());
        }
    }
    Err(format!(
        "no actual native ETH entry fill in the original {DECISION_MINUTES} minutes; summary={:?}",
        kernel.state().build_summary()
    )
    .into())
}

fn validate_one_way_and_grants(state: &DecisionState, config: &KernelConfig) -> Fallible<()> {
    for order in state.orders.values() {
        validate_approved_order_grid(state, config, order)?;
    }
    for symbol in CORE_SYMBOLS {
        let owns = |side| {
            state
                .campaigns
                .values()
                .any(|c| c.symbol == symbol && c.inventory().0 > 0 && c.side == side)
        };
        assert!(
            !(owns(Side::Long) && owns(Side::Short)),
            "one-way {symbol:?}"
        );
    }
    for campaign in state.campaigns.values() {
        campaign.ledger.validate_against_budget(&campaign.budget)?;
        if let Some(original) = &campaign.margin_sources {
            for source in original.sources.values() {
                let spec = &config.specs[&campaign.symbol];
                assert!(
                    source.leverage > 0 && source.leverage <= config.policies.risk.max_leverage
                );
                assert_eq!(
                    source.target_qty.0 % spec.step.0,
                    0,
                    "{:?} original grant {:?}",
                    campaign.symbol,
                    source
                );
                assert!(source.target_qty >= spec.min_qty);
                assert_eq!(
                    source.limit_px.0 % spec.tick.0,
                    0,
                    "{:?} original grant {:?}; venue tick {:?}, geometry tick {:?}",
                    campaign.symbol,
                    source,
                    spec.tick,
                    config.tick
                );
                assert!(Money::notional(source.limit_px, source.target_qty) >= spec.min_notional);
            }
        }
        if campaign.inventory().0 > 0 {
            assert!(
                campaign
                    .protection
                    .ok_or("held native protection")?
                    .reduce_only
            );
            assert!(state.debt.debt(campaign.campaign_id)?.is_none());
        }
    }
    Ok(())
}

fn validate_native_capacity(kernel: &Kernel<'_>, config: &KernelConfig) -> Fallible<()> {
    let axes = kernel.build_readmodel_axes(config.config_hash, Default::default())?;
    let equity = axes
        .iter()
        .find(|axis| axis.axis == "capital")
        .and_then(|axis| axis.rows.iter().find(|row| row["key"] == "common-equity"))
        .and_then(|row| row["equity_e16"].as_str())
        .ok_or("native approval equity")?;
    let committed = read_committed_owners(kernel.state())?
        .iter()
        .flat_map(|owner| owner.claims.iter())
        .try_fold(Money(0), |sum, claim| sum.checked_add(claim.total()?))?;
    assert!(
        committed <= Money(equity.parse()?),
        "single account committed margin+fees"
    );
    Ok(())
}

fn validate_two_symbol_receipts(kernel: &Kernel<'_>, path: &std::path::Path) -> Fallible<()> {
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(tail.chain.last_seq, kernel.confirmation().chain_seq);
    // P0 OrderIntent precedes P1 CapitalReserved in physical ledger order. Match the
    // original same-cut grant at ShadowOrderCreated, whose P1 producer follows reserve.
    let mut reserved: Vec<NativeEntryReceipt> = Vec::new();
    let mut pending = BTreeMap::new();
    let mut posted: BTreeMap<Digest32, JoinedEntryReceipt> = BTreeMap::new();
    let mut filled = BTreeSet::new();
    let mut filled_cuts = BTreeSet::new();
    let mut maps = BTreeSet::new();
    let mut ranked_out = false;
    for row in reader.rows_after(0) {
        let row = row?;
        let payload = if let Some(reference) = row.external_payload() {
            serde_json::from_slice::<Value>(&reader.read_external_payload(&reference)?)?
        } else {
            row.payload_value()?
        };
        if row.kind == K::PackageEvaluated {
            ranked_out |= payload["schema"] == "crypto.v3.package_readiness.v1"
                && payload["readiness"]["inputs"]["status"] == "PASSED"
                && payload["readiness"]["approval"]["reason"]
                    .as_str()
                    .is_some_and(|reason| reason.starts_with("ALLOCATION:CapacityRankedOut"));
        }
        if row.kind == K::AccountingBoundary {
            assert!(
                pending.is_empty(),
                "unposted P0 intents at cut {:?}",
                row.available_at
            );
            let cut_has_fill = filled_cuts.remove(&row.available_at);
            if posted
                .values()
                .any(|entry| entry.order.at == row.available_at)
                || cut_has_fill
            {
                let (boundary, confirmed) =
                    crypto_runtime::kernel::boundary::AccountingBoundary::read_at(
                        &reader,
                        row.seq,
                        reader.meta().genesis,
                    )?;
                assert_eq!(boundary.decision_at, row.available_at);
                assert!(confirmed.chain_seq <= kernel.confirmation().chain_seq);
                for entry in posted
                    .values_mut()
                    .filter(|entry| entry.order.at == row.available_at)
                {
                    entry.cut_confirmed = true;
                }
            }
            // A later cut must never satisfy a missing reservation in an earlier one.
            reserved.clear();
            continue;
        }
        if row.kind == K::ShadowOrderSourceArchived {
            let source: crypto_runtime::kernel::terminal_source::TerminalOrderSource =
                serde_json::from_value(payload)?;
            assert_eq!(source.body().run_key, reader.meta().genesis);
            assert_eq!(source.body().archived_at, row.available_at);
            let body = source.body();
            let native = body.native.fields();
            let entry = posted
                .get_mut(&native.intent.intent_hash)
                .ok_or("terminal source without original posted increase")?;
            validate_original_entry_source(
                entry,
                body.stage
                    .margin_source
                    .ok_or("terminal original margin source")?,
                &native.intent,
                body.stage.approval_intent_hash,
                (body.reservation.intent_hash, body.reservation.target_qty),
                body.stage.reservation_id,
            )?;
            continue;
        }
        let Some(symbol) = payload["symbol"].as_str().map(Symbol::parse).transpose()? else {
            continue;
        };
        match row.kind {
            K::MapRevision => {
                maps.insert(symbol);
            }
            K::CapitalReserved => {
                reserved.push(NativeEntryReceipt {
                    seq: row.seq,
                    at: row.available_at,
                    payload,
                });
            }
            K::OrderIntent if payload["reduce_only"] == false => {
                let intent = Digest32::from_hex(
                    payload["intent_hash"]
                        .as_str()
                        .ok_or("native intent hash")?,
                )?;
                assert!(
                    pending
                        .insert(
                            intent,
                            NativeEntryReceipt {
                                seq: row.seq,
                                at: row.available_at,
                                payload
                            }
                        )
                        .is_none(),
                    "duplicate original P0 intent {intent:?} at seq {} cut {:?}",
                    row.seq,
                    row.available_at
                );
            }
            K::ShadowOrderCreated if payload["reduce_only"] == false => {
                let intent = Digest32::from_hex(
                    payload["intent_hash"]
                        .as_str()
                        .ok_or("created intent hash")?,
                )?;
                let order = pending
                    .remove(&intent)
                    .ok_or("created increase without original P0 intent")?;
                assert_eq!(
                    order.at,
                    row.available_at,
                    "P0/post cut: {}",
                    order.describe()
                );
                assert_eq!(
                    order.payload,
                    payload,
                    "P0/post original body: {}",
                    order.describe()
                );
                let matches: Vec<_> = reserved
                    .iter()
                    .enumerate()
                    .filter(|(_, grant)| {
                        grant.at == order.at
                            && grant.payload["symbol"] == payload["symbol"]
                            && grant.payload["campaign_id"] == payload["campaign_id"]
                            && grant.payload["kind"] == payload["layer_kind"]
                            && grant.payload["qty_e8"] == payload["qty_e8"]
                    })
                    .map(|(index, _)| index)
                    .collect();
                assert_eq!(
                    matches.len(),
                    1,
                    "actual same-cut grant before native post: {}; matching grant seqs={:?}",
                    order.describe(),
                    matches.iter().map(|i| reserved[*i].seq).collect::<Vec<_>>()
                );
                let grant = reserved.remove(matches[0]);
                assert!(
                    order.seq < grant.seq && grant.seq < row.seq,
                    "original P0 then P1 reserve/post: {}; grant={}",
                    order.describe(),
                    grant.describe()
                );
                assert_eq!(grant.payload["reason"], "RESERVED");
                assert!(
                    posted
                        .insert(
                            intent,
                            JoinedEntryReceipt {
                                order,
                                grant,
                                source_proved: false,
                                cut_confirmed: false
                            }
                        )
                        .is_none(),
                    "duplicate native post {intent:?}"
                );
            }
            K::FillObserved if payload["reduce"] == false => {
                let intent =
                    Digest32::from_hex(payload["intent_hash"].as_str().ok_or("fill intent hash")?)?;
                let entry = posted
                    .get(&intent)
                    .ok_or("fill without original approved native post")?;
                assert!(
                    entry.order.at <= row.available_at && entry.order.seq < row.seq,
                    "new fills require original common approval: {}; fill seq {} cut {:?}",
                    entry.order.describe(),
                    row.seq,
                    row.available_at
                );
                assert_eq!(entry.order.payload["symbol"], payload["symbol"]);
                assert_eq!(entry.order.payload["campaign_id"], payload["campaign_id"]);
                assert_eq!(entry.order.payload["layer_kind"], payload["layer_kind"]);
                assert!(payload["qty_e8"].as_i64().is_some_and(|qty| qty > 0));
                assert!(
                    !payload["accounting"].is_null(),
                    "native fill accounting source"
                );
                assert_eq!(
                    payload["accounting"]["fill"]["intent_hash"],
                    payload["intent_hash"]
                );
                assert_eq!(
                    payload["accounting"]["pin"]["package"],
                    entry.order.payload["package"]
                );
                filled_cuts.insert(row.available_at);
                filled.insert(symbol);
            }
            _ => {}
        }
    }
    for (intent, order) in &kernel.state().orders {
        if let Some(entry) = posted.get_mut(intent) {
            let campaign = kernel
                .state()
                .campaigns
                .get(&order.campaign_id)
                .ok_or("active original campaign")?;
            validate_original_entry_source(
                entry,
                order.margin_source.ok_or("active original margin source")?,
                order.order.intent(),
                order.approval_intent_hash,
                campaign
                    .budget
                    .reservation_source(order.reservation_id)
                    .ok_or("active original grant witness")?,
                order.reservation_id,
            )?;
        }
    }
    assert!(pending.is_empty(), "original P0 intent lacks native post");
    assert!(
        filled_cuts.is_empty(),
        "every native fill needs its confirmed cut"
    );
    let unproven = posted
        .values()
        .find(|entry| !entry.source_proved || !entry.cut_confirmed);
    assert!(
        unproven.is_none(),
        "every native post needs its original owner and confirmed cut: {}",
        unproven.map_or(Value::Null, |entry| entry.order.describe())
    );
    assert_eq!(maps, BTreeSet::from(CORE_SYMBOLS));
    assert!(
        filled.contains(&Symbol::BTC) && filled.contains(&Symbol::ETH),
        "two actual new fill markets: {filled:?}"
    );
    assert!(
        ranked_out,
        "eligible candidate must be refused by real shared-capital allocation"
    );
    assert_eq!(kernel.confirmation().queued_rows, 0);
    assert_eq!(kernel.confirmation().pending_boundaries, 0);
    Ok(())
}

struct NativeEntryReceipt {
    seq: u64,
    at: Ts,
    payload: Value,
}

impl NativeEntryReceipt {
    fn describe(&self) -> Value {
        serde_json::json!({
            "seq": self.seq, "cut": self.at, "symbol": self.payload["symbol"],
            "campaign_id": self.payload["campaign_id"], "intent_hash": self.payload["intent_hash"],
            "package": self.payload["package"], "reservation_id": self.payload["reservation_id"],
        })
    }
}

struct JoinedEntryReceipt {
    order: NativeEntryReceipt,
    grant: NativeEntryReceipt,
    source_proved: bool,
    cut_confirmed: bool,
}

fn validate_original_entry_source(
    entry: &mut JoinedEntryReceipt,
    source: crypto_runtime::kernel::commitment::GrantedMarginSource,
    intent: &crypto_domain::shadow::OrderIntent,
    approval_intent: Digest32,
    original_grant: (Digest32, Qty),
    reservation_id: crypto_domain::ids::ReservationId,
) -> Fallible<()> {
    let body = &intent.body;
    assert_eq!(
        intent.intent_hash.to_hex(),
        entry.order.payload["intent_hash"]
            .as_str()
            .ok_or("original sealed intent")?,
        "{}",
        entry.order.describe()
    );
    assert_eq!(body.created_at, entry.order.at);
    assert_eq!(
        serde_json::to_value(body.symbol)?,
        entry.order.payload["symbol"]
    );
    assert_eq!(
        serde_json::to_value(body.campaign_id)?,
        entry.order.payload["campaign_id"]
    );
    assert_eq!(
        serde_json::to_value(&body.package)?,
        entry.order.payload["package"]
    );
    assert_eq!(
        serde_json::to_value(&body.recipe)?,
        entry.order.payload["recipe"]
    );
    assert_eq!(
        serde_json::to_value(body.side)?,
        entry.order.payload["side"]
    );
    assert!(!body.reduce_only && body.approval_id.is_some());
    assert_eq!(body.layer_id, source.layer_id);
    assert_eq!(reservation_id, source.reservation_id);
    assert_eq!(source.approval_intent_hash, approval_intent);
    assert_eq!(original_grant, (approval_intent, source.target_qty));
    assert_eq!(source.target_qty, body.qty);
    assert_eq!(
        source.target_qty.0,
        entry.grant.payload["qty_e8"]
            .as_i64()
            .ok_or("original grant quantity")?
    );
    assert_eq!(
        serde_json::to_value(source.reservation_id)?,
        entry.grant.payload["reservation_id"]
    );
    assert_eq!(
        serde_json::to_value(source.kind)?,
        entry.order.payload["layer_kind"]
    );
    assert_eq!(
        source.u_px.0,
        entry.grant.payload["u_e8"]
            .as_i64()
            .ok_or("original grant unit risk")?
    );
    assert_eq!(
        source.emergency_px.0,
        entry.order.payload["emergency_e8"]
            .as_i64()
            .ok_or("original order emergency")?
    );
    assert!(source.margin.0 >= 0 && source.expected_fees.0 >= 0 && source.claim().total()?.0 > 0);
    entry.source_proved = true;
    Ok(())
}

fn validate_shared_account(kernel: &Kernel<'_>, config: &KernelConfig) -> Fallible<()> {
    validate_native_readiness(kernel, config)?;
    validate_one_way_and_grants(kernel.state(), config)?;
    let report = kernel.read_economic_report()?;
    assert_eq!(
        report
            .marks
            .iter()
            .map(|mark| mark.symbol)
            .collect::<BTreeSet<_>>(),
        BTreeSet::from(CORE_SYMBOLS)
    );
    assert!(
        report
            .marks
            .iter()
            .all(|mark| mark.price_e8.is_some() && mark.available_at_us == report.as_of_us)
    );
    let wallet = config.policies.risk.shadow_equity_init.0 + report.realized_e16.parse::<i128>()?
        - report.fees_e16.parse::<i128>()?
        - report.funding_e16.parse::<i128>()?;
    assert_eq!(report.wallet_e16, wallet.to_string());
    let equity = wallet
        + report
            .unrealized_e16
            .as_ref()
            .ok_or("CORE5 unrealized")?
            .parse::<i128>()?;
    assert_eq!(report.equity_e16, Some(equity.to_string()));
    assert_eq!(
        report.net_e16,
        Some((equity - config.policies.risk.shadow_equity_init.0).to_string())
    );
    assert!(report.prefix_confirmed && report.writer_failure.is_none());
    assert_eq!(report.chain_head, kernel.chain().head().to_hex());
    // Borrowed source books contain the whole bounded replay range. Actual admitted per-cut
    // closes are the native feed marks and auxiliary last_data above, not source-book EOF.
    assert!(
        report
            .as_of_us
            .is_some_and(|at| at > SYNTH_START + Dur::DAY.0)
    );
    Ok(())
}
