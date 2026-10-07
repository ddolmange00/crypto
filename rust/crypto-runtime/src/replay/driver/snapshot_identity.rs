//! Trusted immutable inputs are bound once by the enclosing fresh kernel, before stepping.
use super::*;
use crypto_domain::ids::canonical_digest;

impl ScenarioDriver<'_> {
    pub(crate) fn immutable_snapshot_binding(&self) -> Result<Digest32, DumpError> {
        Ok(canonical_digest(
            "crypto.v3.DriverImmutableInputs.v1",
            &(
                self.settings.venue,
                self.settings.symbol,
                self.settings.tick,
                self.settings.stfs,
                self.settings.history_start,
                self.settings.trend_bars,
                self.settings.config_hash,
                self.immutable_history_binding()?,
                self.settings.context.capture_snapshot_identity()?,
                self.btc_in,
            ),
        )?)
    }
}
