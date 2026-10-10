//! Recovery keeps the original native R1/R3 selection when REST repeats completed minutes.
use super::*;

#[derive(Default)]
pub(super) struct SelectedMinutes {
    bar: Option<(Symbol, Ts)>,
    mark: Option<(Symbol, Ts)>,
}

impl SelectedMinutes {
    pub(super) fn contains(&self, frame: &SequencedFrame) -> Result<bool, LiveError> {
        let (open, selected) = match (&frame.payload, frame.source) {
            (MarketPayload::Kline(bar), CensusSource::Rest(RestEndpoint::Klines1m)) => {
                (bar.open_time, self.bar)
            }
            (
                MarketPayload::MarkKline(bar),
                CensusSource::Rest(RestEndpoint::MarkPriceKlines1m),
            ) => (bar.open_time, self.mark),
            _ => return Ok(false),
        };
        let Some((symbol, through)) = selected else {
            return Ok(false);
        };
        Ok(
            frame.event.envelope.symbol == Some(symbol)
                && open.checked_add(Dur::MINUTE)? <= through,
        )
    }
}

impl DecisionInputs {
    /// Set before this dequeue using the native recorder's authenticated source owners.
    /// It is ephemeral and grants no permission to change selected source or pending rows.
    pub(in crate::live::recorder) fn bind_selected_minutes(
        &mut self,
        bar: Option<(Symbol, Ts)>,
        mark: Option<(Symbol, Ts)>,
    ) {
        self.selected_minutes = SelectedMinutes { bar, mark };
    }
}
