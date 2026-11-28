//! Borrow materialized native owners; no strategy, signal or economic calculation lives in Desk.
use super::*;
use crypto_domain::bar::Bar;
use crypto_domain::readmodel::{AXES, AxisProjection, ReadModelState};
use crypto_scenario::trigger::TriggerBar;
use crypto_store::readmodel::ReadModelError;
use serde_json::{Map, Value, json};

mod breakout;
mod briefing;
mod campaigns;
mod cards;
mod context;
mod derivatives;
mod orders;
mod performance;
mod retained_entry;
mod scenario_candidates;
mod trend;

#[derive(Default)]
struct RowBuffer {
    rows: Vec<Map<String, Value>>,
    text_bytes: usize,
}
type Rows = BTreeMap<&'static str, RowBuffer>;
// Existing readmodel writer defaults; refuse while appending, before holding an over-budget axis.
const MAX_AXIS_ROWS: usize = 50_000;
const MAX_AXIS_TEXT_BYTES: usize = 8 << 20;
fn refuse(error: impl std::fmt::Display) -> ReadModelError {
    ReadModelError(error.to_string())
}
fn append(rows: &mut Rows, axis: &'static str, row: Value) -> Result<(), ReadModelError> {
    let Value::Object(row) = row else {
        return Err(refuse("projection row is not an object"));
    };
    let buffer = rows
        .get_mut(axis)
        .ok_or_else(|| refuse("projection axis missing"))?;
    let row_bytes = row
        .iter()
        .try_fold(0usize, |size, (name, value)| {
            size.checked_add(name.len() + value.as_str().map_or(0, str::len))
        })
        .ok_or_else(|| refuse("projection text size overflow"))?;
    let text_bytes = buffer
        .text_bytes
        .checked_add(row_bytes)
        .ok_or_else(|| refuse("projection text size overflow"))?;
    if buffer.rows.len() >= MAX_AXIS_ROWS || text_bytes > MAX_AXIS_TEXT_BYTES - 8192 {
        return Err(refuse("native projection axis row/text budget exhausted"));
    }
    buffer.text_bytes = text_bytes;
    buffer.rows.push(row);
    Ok(())
}
fn object(row: Value) -> Result<Map<String, Value>, ReadModelError> {
    match row {
        Value::Object(row) => Ok(row),
        _ => Err(refuse("projection row is not an object")),
    }
}
fn package_columns(
    row: &mut Map<String, Value>,
    pin: Option<&crypto_domain::strategy_activation::PackagePin>,
) {
    if let Some(pin) = pin {
        row.insert("package_id".into(), json!(pin.key.id));
        row.insert("package_version".into(), json!(pin.key.version));
        row.insert("content_hash".into(), json!(pin.content_hash.to_hex()));
        row.insert("ir_hash".into(), json!(pin.ir_hash.to_hex()));
        row.insert("registry_generation".into(), json!(pin.registry_generation));
    }
}

/// The trigger owner retains the admitted 1m/5m/15m bars; BarBook retains only map TFs.
fn read_trigger_bars<'a>(lane: &'a SymbolLane<'_>, tf: Tf, at: Ts) -> Option<&'a [TriggerBar]> {
    let series = match tf {
        Tf::M1 => &lane.feed.m1,
        Tf::M5 => &lane.feed.m5,
        Tf::M15 => &lane.feed.m15,
        _ => return None,
    };
    let from = lane
        .history_start()
        .max(Ts(at.0.saturating_sub(feed::TriggerSeries::RETENTION.0)));
    let bars = series.read_from(from);
    let end = bars.partition_point(|bar| {
        bar.available_at <= at && bar.bar.close_time().is_ok_and(|close| close <= at)
    });
    Some(&bars[..end])
}

fn append_chart_bars<'a>(
    rows: &mut Rows,
    symbol: &str,
    bars: impl ExactSizeIterator<Item = &'a Bar>,
    limit: usize,
) -> Result<(), ReadModelError> {
    let skip = bars.len().saturating_sub(limit);
    for bar in bars.skip(skip) {
        let close = bar.close_time().map_err(refuse)?;
        append(
            rows,
            "assets",
            json!({"key":format!("{symbol}:{:?}:{}",bar.tf,bar.open_time.0),"symbol":symbol,"kind":"BAR","tf":format!("{:?}",bar.tf),"open_time_us":bar.open_time.0,"last_close_us":close.0,"open_e8":bar.open.0.to_string(),"high_e8":bar.high.0.to_string(),"low_e8":bar.low.0.to_string(),"close_e8":bar.close.0.to_string(),"volume_e8":bar.volume.0.to_string(),"status":if bar.finalized {"FINALIZED"} else {"WORKING"}}),
        )?;
    }
    Ok(())
}

impl Kernel<'_> {
    pub fn build_readmodel_axes(
        &self,
        fingerprint: Digest32,
        policy: crate::projection::ProjectionPolicy,
    ) -> Result<Vec<AxisProjection>, ReadModelError> {
        let at = self
            .state
            .last_decision_at
            .ok_or_else(|| refuse("no completed native cut"))?;
        let confirmation = self.confirmation();
        let ledger_ref = format!(
            "{}:{}:{}",
            self.config.run_key.0.to_hex(),
            confirmation.chain_seq,
            confirmation.chain_head.to_hex()
        );
        let mut rows: Rows = AXES
            .into_iter()
            .map(|axis| (axis, RowBuffer::default()))
            .collect();
        self.append_market_projection(&mut rows, at, policy)?;
        self.append_card_projection(&mut rows)?;
        self.append_derivatives_projection(&mut rows, at)?;
        self.append_context_projection(&mut rows, at)?;
        self.append_briefing_projection(&mut rows, at)?;
        self.append_campaign_projection(&mut rows, &ledger_ref)?;
        self.append_performance_projection(&mut rows, &ledger_ref)?;
        self.append_order_projection(&mut rows, &ledger_ref)?;
        self.append_breakout_projection(&mut rows)?;
        self.append_runtime_projection(&mut rows, at)?;
        AXES.into_iter()
            .map(|axis| {
                let rows = rows
                    .remove(axis)
                    .ok_or_else(|| refuse("missing native projection axis"))?
                    .rows;
                let (state, reason_codes) = if axis == "replay" {
                    (
                        ReadModelState::Unsupported,
                        vec!["NO_REPLAY_RESULT_PUBLISHED".into()],
                    )
                } else if axis == "interpretation"
                    && rows.iter().all(|row| {
                        matches!(
                            row.get("status").and_then(Value::as_str),
                            Some("MISSING" | "UNSUPPORTED")
                        )
                    })
                {
                    (
                        ReadModelState::Unsupported,
                        vec!["NO_MATERIALIZED_INTERPRETATION_AVAILABLE_AT_CUT".into()],
                    )
                } else if rows.is_empty() {
                    (ReadModelState::Empty, Vec::new())
                } else {
                    (ReadModelState::Ready, Vec::new())
                };
                Ok(AxisProjection {
                    axis: axis.into(),
                    as_of_us: at.0,
                    state,
                    reason_codes,
                    policy_fingerprint: fingerprint.to_hex(),
                    ledger_ref: ledger_ref.clone(),
                    rows,
                })
            })
            .collect()
    }

    fn append_market_projection(
        &self,
        rows: &mut Rows,
        at: Ts,
        policy: crate::projection::ProjectionPolicy,
    ) -> Result<(), ReadModelError> {
        for lane in &self.lanes {
            let symbol = format!("{:?}", lane.symbol());
            let latest = read_trigger_bars(lane, Tf::M1, at)
                .and_then(|bars| bars.last())
                .map(|bar| &bar.bar);
            let close = latest
                .map(|bar| bar.close_time())
                .transpose()
                .map_err(refuse)?;
            let reading = lane
                .driver
                .market
                .read(at, &self.config.policies.market_input);
            let evidence = lane
                .driver
                .market
                .evidence(at, &self.config.policies.market_input);
            let trade = evidence.trades.last().and_then(|event| match event.fact {
                crate::replay::market_input::MarketFact::Trade(fact)
                    if reading.trade_state == crypto_domain::capability::CapabilityState::Ready =>
                {
                    Some(fact)
                }
                _ => None,
            });
            append(
                rows,
                "assets",
                json!({"key":symbol,"kind":"SUMMARY","symbol":symbol,"price_e8":trade.map(|fact|fact.price.0.to_string()).or_else(||latest.map(|bar|bar.close.0.to_string())),"price_basis":if trade.is_some(){Some("TRADE_PRINT")}else if latest.is_some(){Some("LAST_1M_CLOSE")}else{None},"price_as_of_us":trade.map(|fact|fact.trade_time.0).or_else(||close.map(|v|v.0)),"last_close_us":close.map(|close| close.0),"open_cards":lane.open_card_count() as u64,"status":if self.quarantined().contains(&lane.symbol()) {"QUARANTINED"} else if latest.is_some() || trade.is_some() {"READY"} else {"MISSING"}}),
            )?;
            self.append_chart_projection(rows, lane, &symbol, at, policy)?;
            let lanes = lane.lanes();
            for view_lane in &lanes {
                if let Some(views) = view_lane.views {
                    // D-70: overlay views follow the structure views as `OVERLAY_<LINE>` rows
                    // (the desk draws `VIEW` rows as structure zones).
                    for entry in views.views.iter().chain(views.overlays.iter()) {
                        let view = &entry.view;
                        let kind = match entry.line {
                            Some(line) => format!(
                                "OVERLAY_{}",
                                serde_json::to_value(line)
                                    .map_err(refuse)?
                                    .as_str()
                                    .unwrap_or_default()
                            ),
                            None => "VIEW".to_string(),
                        };
                        let phase = view_lane
                            .lsm
                            .read_track(view.view_id)
                            .map(|track| format!("{:?}", track.state.phase));
                        // Member composition only: the lane keeps no first-layer zones, so the
                        // touch / reaction counts of `ViewStrength` stay out of the row.
                        let strength = entry.compute_strength(|_| None);
                        append(
                            rows,
                            "map",
                            json!({"key":format!("{symbol}:{:?}:{}",view_lane.stf,serde_json::to_string(&view.view_id).map_err(refuse)?),"symbol":symbol,"tf":format!("{:?}",view_lane.stf),"view_id":serde_json::to_string(&view.view_id).map_err(refuse)?,"phase":phase,"lo_e8":view.lo.0.to_string(),"hi_e8":view.hi.0.to_string(),"source_ref":format!("map:{}",lane.map_revision()),"grade":format!("{:?}",view.grade),"blocking":view.blocking,"relative_position":format!("{:?}",view.relative_position),"kind":kind,"top_tf":strength.top_tf.map(|tf|format!("{tf:?}")),"members_mo1":u64::from(strength.mo1),"members_w1":u64::from(strength.w1),"members_d1":u64::from(strength.d1),"members_h4":u64::from(strength.h4),"members_h1":u64::from(strength.h1),"swing_pivots":u64::from(strength.swing_pivots),"period_levels":u64::from(strength.period_levels),"volume_nodes":u64::from(strength.volume_nodes),"members_m15":u64::from(strength.m15)}),
                        )?;
                    }
                }
            }
            // Every lane, with or without a view set: a symbol with no map still says why.
            trend::append_trend_rows(rows, &symbol, &lanes, at)?;
            if let Some(book) = reading.book {
                for (side, levels) in [("BID", &book.bids), ("ASK", &book.asks)] {
                    for (index, level) in levels.iter().enumerate() {
                        append(
                            rows,
                            "derivs",
                            json!({"key":format!("{symbol}:BOOK:{side}:{index}"),"symbol":symbol,"kind":format!("BOOK_{side}"),"ordinal":index as u64,"price_e8":level.px.0.to_string(),"qty_e8":level.qty.0.to_string(),"status":format!("{:?}",reading.book_state),"available_at_us":evidence.book.as_ref().map(|event|event.envelope.available_at.0),"source_at_us":evidence.book.as_ref().and_then(|event|event.envelope.source_event_time).map(|v|v.0),"received_at_us":evidence.book.as_ref().map(|event|event.envelope.received_at.0),"source_ref":evidence.book.as_ref().map(|event|event.envelope.event_id.0.to_hex()),"provenance":evidence.book.as_ref().map(|event|format!("{}:{:?}",event.envelope.event_id.0.to_hex(),event.envelope.provenance))}),
                        )?;
                    }
                }
            } else {
                append(
                    rows,
                    "derivs",
                    json!({"key":format!("{symbol}:BOOK_UNAVAILABLE"),"symbol":symbol,"kind":"BOOK_UNAVAILABLE","status":format!("{:?}",reading.book_state),"reason":"NO_READY_PIT_BOOK_AT_COMPLETED_CUT"}),
                )?;
            }
        }
        Ok(())
    }

    fn append_chart_projection(
        &self,
        rows: &mut Rows,
        lane: &SymbolLane<'_>,
        symbol: &str,
        at: Ts,
        policy: crate::projection::ProjectionPolicy,
    ) -> Result<(), ReadModelError> {
        for tf in [Tf::M1, Tf::M5, Tf::M15, Tf::H1, Tf::H4, Tf::D1] {
            if let Some(bars) = read_trigger_bars(lane, tf, at) {
                append_chart_bars(
                    rows,
                    symbol,
                    bars.iter().map(|bar| &bar.bar),
                    policy.chart_bars_per_tf,
                )?;
            } else if let Some(bars) =
                lane.bar_book()
                    .read_closed(tf, lane.driver.history_start(), at)
            {
                append_chart_bars(rows, symbol, bars.iter(), policy.chart_bars_per_tf)?;
            }
        }
        Ok(())
    }

    fn append_runtime_projection(&self, rows: &mut Rows, at: Ts) -> Result<(), ReadModelError> {
        let report = self.ledger_report();
        append(
            rows,
            "health",
            json!({"key":"runtime","kind":"RUNTIME","state":if report.queue_degraded {"DEGRADED"} else {"READY"},"as_of_us":at.0,"kill_epoch":self.state.authority.kill_epoch,"authority_mode":format!("{:?}",self.state.authority.mode),"run_key":self.config.run_key.0.to_hex(),"decision_hash":self.chain().head().to_hex(),"registry_generation":self.state.package_registry.snapshot().generation,"reason":self.state.authority.reason}),
        )?;
        append(
            rows,
            "health",
            json!({"key":"ledger-queue","kind":"LEDGER_QUEUE","state":if report.protection_degraded {"DEGRADED"} else {"READY"},"value":report.queued.to_string(),"as_of_us":at.0}),
        )?;
        for ((symbol, capability), state) in &self.state.capabilities {
            append(
                rows,
                "capability",
                json!({"key":format!("{symbol:?}:{capability:?}"),"symbol":symbol.map(|s|format!("{s:?}")),"capability":format!("{capability:?}"),"state":format!("{state:?}"),"as_of_us":at.0}),
            )?;
        }
        for active in &self.state.package_registry.snapshot().active {
            append(
                rows,
                "health",
                json!({"key":format!("package:{}:{}",active.key.id,active.key.version),"kind":"ACTIVE_PACKAGE","state":"ACTIVE","value":format!("{} {}",active.key.id,active.key.version),"registry_generation":self.state.package_registry.snapshot().generation,"as_of_us":at.0}),
            )?;
        }
        Ok(())
    }
}
