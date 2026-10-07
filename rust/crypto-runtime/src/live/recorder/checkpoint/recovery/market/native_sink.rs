//! Only the authenticated recovery owner lends this adapter to its original native Core.
//! Thus a held mark source upgrade is a native selector result, never a caller-supplied grant.
use super::{LiveError, StoreRollupSink};
use crate::live::recorder::context::{ContextRow, NativeContextBoundary};
use crate::live::recorder::core::{NativeMarkBoundary, RollupSink};
use crate::live::recorder::decision_sink::IngestSequenceSink;
use crate::live::rollup::TradeMinute;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::Symbol;
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
use crypto_store::tape::TapeRecord;

pub(super) struct NativeRecoverySink<'a> {
    sink: &'a mut StoreRollupSink,
    official_window: Dur,
    bar_floor: Option<(Symbol, Ts)>,
    context_boundary: Option<NativeContextBoundary>,
    mark_boundary: Option<NativeMarkBoundary>,
}

impl<'a> NativeRecoverySink<'a> {
    pub(super) fn new(
        sink: &'a mut StoreRollupSink,
        official_window: Dur,
        bar_floor: Option<(Symbol, Ts)>,
        context_boundary: Option<NativeContextBoundary>,
        mark_boundary: Option<NativeMarkBoundary>,
    ) -> Self {
        Self {
            sink,
            official_window,
            bar_floor,
            context_boundary,
            mark_boundary,
        }
    }
}

impl IngestSequenceSink for NativeRecoverySink<'_> {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        self.sink.allocate_ingest_sequence(minimum, at)
    }
}

impl RollupSink for NativeRecoverySink<'_> {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        self.sink.write_ahead(record)
    }
    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError> {
        self.sink
            .record_native_recovery_bar(symbol, row, self.bar_floor)
    }
    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError> {
        self.sink.record_native_recovery_mark(
            symbol,
            row,
            self.official_window,
            self.mark_boundary.as_ref(),
        )
    }
    fn record_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: TradeMinute,
    ) -> Result<(), LiveError> {
        self.sink.record_trade_minute(symbol, minute)
    }
    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        self.sink.record_open_interest(symbol, row)
    }
    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError> {
        self.sink.record_premium(symbol, row)
    }
    fn record_context(&mut self, row: ContextRow) -> Result<(), LiveError> {
        self.sink
            .record_native_recovery_context(row, self.context_boundary.as_ref())
    }
    fn release_due(&mut self, now: Ts) -> Result<(), LiveError> {
        self.sink.release_due(now)
    }
}
