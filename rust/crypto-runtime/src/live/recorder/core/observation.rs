//! The observation cut is monotone even when a delayed poll overwrites a latest-source cursor.
use super::*;

impl RecorderCore {
    pub(in crate::live::recorder) fn read_observed_through(&self) -> Ts {
        self.observed_through
    }

    pub(in crate::live::recorder) fn record_observation_time(&mut self, at: Ts) {
        self.observed_through = self.observed_through.max(at);
    }
}

pub(super) fn read_input_received_at(input: &IngestInput) -> Ts {
    match input {
        IngestInput::WsFrame { delivery, .. } => delivery.received_at,
        IngestInput::DepthSnapshot { frame, .. } => frame.received_at,
        IngestInput::RestPolled { frames, at, .. } | IngestInput::HlPolled { frames, at, .. } => {
            frames.iter().map(|f| f.received_at).fold(*at, Ts::max)
        }
        IngestInput::WorkerTerminated { at, .. }
        | IngestInput::WsConnecting { at, .. }
        | IngestInput::WsConnected { at, .. }
        | IngestInput::WsEnded { at, .. }
        | IngestInput::WsConnectFailed { at, .. }
        | IngestInput::DepthSnapshotFailed { at, .. }
        | IngestInput::RestFailed { at, .. }
        | IngestInput::HlFailed { at, .. } => *at,
    }
}
