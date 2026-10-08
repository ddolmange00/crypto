//! Counts of authenticated current facts and source bars, without saving their contents.
//! These are retained entries/JSON sizes, not heap/RSS or a measured long-run plateau.
use std::collections::BTreeMap;

use crypto_domain::time::Tf;
use crypto_map::{member::MemberSource, producers::MapStream};
use serde::Serialize;
use serde_json::{Value, json};

#[derive(Default, Serialize)]
struct ZoneCounts {
    live: usize,
    dissolved: usize,
    live_touches: usize,
    dissolved_touches: usize,
    live_reactions: usize,
    dissolved_reactions: usize,
}

pub(super) fn measure(stream: &MapStream<'_>) -> Result<Value, Box<dyn std::error::Error>> {
    let facts = stream
        .read_restored_facts()?
        .ok_or("missing current facts")?;
    let mut zones = BTreeMap::<String, ZoneCounts>::new();
    for lineage in facts.zones() {
        let current = lineage
            .revision_at(facts.decision_at())
            .ok_or("authenticated lineage has no current revision")?;
        let counts = zones
            .entry(format!("{:?}", lineage.producer()))
            .or_default();
        if current.dissolved {
            counts.dissolved += 1;
            counts.dissolved_touches += current.zone.touches.len();
            counts.dissolved_reactions += current.zone.reactions.len();
        } else {
            counts.live += 1;
            counts.live_touches += current.zone.touches.len();
            counts.live_reactions += current.zone.reactions.len();
        }
    }
    let naked = facts
        .members()
        .iter()
        .filter(|m| m.source == MemberSource::NakedPoc);
    let naked_count = naked.clone().count();
    let oldest_naked = naked.map(|m| m.available_at.0).min();
    Ok(json!({
        "source_series": measure_series(stream)?, "current_zones_by_producer": zones,
        "naked_poc_members": naked_count, "oldest_naked_available_at_us": oldest_naked,
        "snapshot_watch_member_bijection_validated": true,
        "scope": "CURRENT_FACT_ENTRIES_AND_SOURCE_BAR_JSON_ONLY",
    }))
}

fn measure_series(stream: &MapStream<'_>) -> Result<Vec<Value>, Box<dyn std::error::Error>> {
    [Tf::MO1, Tf::W1, Tf::D1, Tf::H4, Tf::H1]
        .into_iter()
        .map(|tf| {
            let bars = stream.read_retained_bars(tf)?;
            Ok(json!({
                "tf": tf, "bars": bars.len(), "bar_json_bytes": super::json_measure(&bars)?.0,
                "first_open_us": bars.first().map(|b| b.open_time.0),
                "last_close_us": bars.last().map(|b| b.close_time()).transpose()?.map(|t| t.0),
            }))
        })
        .collect()
}
