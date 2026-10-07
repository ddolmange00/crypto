//! Bounded original-row claims. A DTO can never mint publication authority without file proof.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.PublicationHistory.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PublicationHistorySnapshot {
    schema: String,
    root: PathBuf,
    window: StagingWindow,
    cutoff: i64,
    bars: Vec<(Symbol, BarRow)>,
    marks: Vec<(Symbol, MarkRow)>,
    trades: Vec<(Symbol, TradeRow)>,
    open_interest: Vec<(Symbol, OpenInterestRow)>,
    premium: Vec<(Symbol, PremiumRow)>,
    oi_hist: Vec<(Symbol, OpenInterestHistRow)>,
    positioning: Vec<(Symbol, PositioningRow)>,
    funding: Vec<(Symbol, FundingRow)>,
    hl_asset_ctx: Vec<(Symbol, HlAssetCtxRow)>,
}

impl PublicationHistory {
    pub fn capture_snapshot_checked(
        &self,
        limits: SnapshotLimits,
    ) -> Result<PublicationHistorySnapshot, LakeError> {
        let count = [
            self.bars.len(),
            self.marks.len(),
            self.trades.len(),
            self.open_interest.len(),
            self.premium.len(),
            self.oi_hist.len(),
            self.positioning.len(),
            self.funding.len(),
            self.hl_asset_ctx.len(),
        ]
        .into_iter()
        .try_fold(1usize, |count, n| count.checked_add(n))
        .ok_or_else(|| refuse(&self.root, "publication count overflow"))?;
        let usage = SnapshotLimits {
            max_entries: count,
            max_string_bytes: SCHEMA
                .len()
                .checked_add(self.root.to_string_lossy().len())
                .ok_or_else(|| refuse(&self.root, "publication text budget overflow"))?,
        };
        validate_budget(&self.root, usage, limits)?;
        let snapshot = PublicationHistorySnapshot {
            schema: SCHEMA.into(),
            root: self.root.clone(),
            window: self.window,
            cutoff: self.cutoff,
            bars: capture_rows(&self.bars),
            marks: capture_rows(&self.marks),
            trades: capture_rows(&self.trades),
            open_interest: capture_rows(&self.open_interest),
            premium: capture_rows(&self.premium),
            oi_hist: capture_rows(&self.oi_hist),
            positioning: capture_rows(&self.positioning),
            funding: capture_rows(&self.funding),
            hl_asset_ctx: capture_rows(&self.hl_asset_ctx),
        };
        snapshot.validate_checked(self.cutoff, limits)?;
        Ok(snapshot)
    }

    /// Original claims must still be present with their original receipt in freshly authenticated
    /// files. Current proof may extend the horizon but never replace or erase old evidence.
    pub fn validate_checkpoint_history(
        &self,
        saved: &PublicationHistorySnapshot,
    ) -> Result<(), LakeError> {
        if self.root != saved.root
            || self.window.t0_us > saved.window.t0_us
            || self.window.t1_us < saved.window.t1_us
            || self.cutoff < saved.cutoff
        {
            return Err(refuse(
                &self.root,
                "checkpoint publication root/window/cutoff differs",
            ));
        }
        macro_rules! validate {
            ($field:ident) => {
                for (symbol, row) in &saved.$field {
                    if self.$field.get(&(*symbol, row.open_time_us())) != Some(row) {
                        return Err(refuse(
                            &self.root,
                            "checkpoint original publication missing or changed",
                        ));
                    }
                }
            };
        }
        validate!(bars);
        validate!(marks);
        validate!(trades);
        validate!(open_interest);
        validate!(premium);
        validate!(oi_hist);
        validate!(positioning);
        validate!(funding);
        validate!(hl_asset_ctx);
        Ok(())
    }
}

impl PublicationHistorySnapshot {
    pub fn lake_root(&self) -> &Path {
        &self.root
    }
    pub fn window(&self) -> StagingWindow {
        self.window
    }
    pub fn availability_cutoff_us(&self) -> i64 {
        self.cutoff
    }
    pub fn read_trade(&self, symbol: Symbol, open: i64) -> Option<&TradeRow> {
        self.trades
            .binary_search_by_key(&(symbol, open), |(s, row)| (*s, row.open_time_us))
            .ok()
            .map(|index| &self.trades[index].1)
    }

    pub fn budget_usage(&self) -> Result<SnapshotLimits, LakeError> {
        let mut count = 1usize;
        for n in [
            self.bars.len(),
            self.marks.len(),
            self.trades.len(),
            self.open_interest.len(),
            self.premium.len(),
            self.oi_hist.len(),
            self.positioning.len(),
            self.funding.len(),
            self.hl_asset_ctx.len(),
        ] {
            count = count
                .checked_add(n)
                .ok_or_else(|| refuse(&self.root, "publication budget overflow"))?;
        }
        Ok(SnapshotLimits {
            max_entries: count,
            max_string_bytes: self
                .schema
                .len()
                .checked_add(self.root.to_string_lossy().len())
                .ok_or_else(|| refuse(&self.root, "publication text budget overflow"))?,
        })
    }

    pub fn validate_checked(&self, at: i64, limits: SnapshotLimits) -> Result<(), LakeError> {
        validate_budget(&self.root, self.budget_usage()?, limits)?;
        if self.schema != SCHEMA
            || !self.root.is_absolute()
            || self.root.to_str().is_none()
            || self.window.t0_us > self.window.t1_us
            || self.window.t0_us.rem_euclid(Dur::MINUTE.0) != 0
            || self.window.t1_us.rem_euclid(Dur::MINUTE.0) != 0
            || self.window.t1_us > self.cutoff
            || self.cutoff > at
        {
            return Err(refuse(
                &self.root,
                "invalid publication checkpoint identity",
            ));
        }
        validate_rows(self, &self.bars)?;
        validate_rows(self, &self.marks)?;
        validate_rows(self, &self.trades)?;
        validate_rows(self, &self.open_interest)?;
        validate_rows(self, &self.premium)?;
        validate_rows(self, &self.oi_hist)?;
        validate_rows(self, &self.positioning)?;
        validate_rows(self, &self.funding)?;
        validate_rows(self, &self.hl_asset_ctx)
    }
}

fn capture_rows<R: Clone>(rows: &OriginalRows<R>) -> Vec<(Symbol, R)> {
    rows.iter()
        .map(|(&(symbol, _), row)| (symbol, row.clone()))
        .collect()
}

fn validate_rows<R: LakeRow>(
    saved: &PublicationHistorySnapshot,
    rows: &[(Symbol, R)],
) -> Result<(), LakeError> {
    let mut previous = None;
    for (symbol, row) in rows {
        let key = (*symbol, row.open_time_us());
        if !CORE_SYMBOLS.contains(symbol)
            || row.revision() != 0
            || key.1.rem_euclid(Dur::MINUTE.0) != 0
            || key.1 < saved.window.t0_us
            || key.1 >= saved.window.t1_us
            || key
                .1
                .checked_add(Dur::MINUTE.0)
                .is_none_or(|close| close > row.available_at_us())
            || row.available_at_us() > saved.cutoff
            || row.validate_values().is_err()
            || previous.is_some_and(|old| old >= key)
        {
            return Err(refuse(
                &saved.root,
                "invalid original publication checkpoint row",
            ));
        }
        previous = Some(key);
    }
    Ok(())
}

fn validate_budget(
    root: &Path,
    usage: SnapshotLimits,
    limits: SnapshotLimits,
) -> Result<(), LakeError> {
    if usage.max_entries > limits.max_entries || usage.max_string_bytes > limits.max_string_bytes {
        return Err(refuse(root, "publication checkpoint budget exceeded"));
    }
    Ok(())
}
