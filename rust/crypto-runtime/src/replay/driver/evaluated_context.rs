//! The existing book step's evaluated native inputs. No producer or economic work runs on read.
pub mod snapshot;
#[cfg(test)]
mod tests;
mod validation;

use crate::replay::context::text_ctx::SelectedTextEnvelope;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Ts};
use crypto_map::liquidation::LiqMapSnapshot;
use crypto_scenario::cross_venue_ctx::CrossVenueReading;
use crypto_scenario::data_axes::DataAxisReadings;
use crypto_scenario::macro_ctx::{MacroRegime, MacroSurprise};
use crypto_scenario::options_ctx::{DvolRegime, GammaSnapshot};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvaluatedText {
    pub row_index: usize,
    pub input_hash: Digest32,
    pub available_at: Ts,
    pub expires_at: Ts,
}

impl EvaluatedText {
    pub(super) fn capture(selected: SelectedTextEnvelope<'_>) -> Self {
        Self {
            row_index: selected.row_index,
            input_hash: selected.envelope.input_hash,
            available_at: selected.envelope.available_at,
            expires_at: selected.envelope.expires_at,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EvaluatedContext {
    pub assessed_at: Ts,
    /// Whether the same native reading was supplied as SymbolEvidence to the successful step.
    pub evidence_fed: bool,
    pub liquidation: Option<LiqMapSnapshot>,
    pub macro_regime: Option<MacroRegime>,
    pub macro_surprise: Option<MacroSurprise>,
    pub vol_regime: Option<DvolRegime>,
    pub gamma: Option<GammaSnapshot>,
    pub cross_venue: Option<CrossVenueReading>,
    pub data_axes: DataAxisReadings,
    pub text: Option<EvaluatedText>,
}

impl EvaluatedContext {
    /// A stale retained result keeps its original assessment time; a future view has no age.
    pub fn age_at(&self, at: Ts) -> Option<Dur> {
        at.0.checked_sub(self.assessed_at.0)
            .filter(|age| *age >= 0)
            .map(Dur)
    }
}
