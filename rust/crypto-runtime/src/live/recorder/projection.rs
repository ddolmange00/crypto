//! A post-commit observer of the existing native loop, never a second trading executor.
use super::core::{RecorderCore, RecorderTick, RollupSink};
use super::decision_sink::DecisionCutSink;
use super::inputs::FrameObserver;
use super::session::{DecisionSession, RecorderConsumer};
use crate::live::error::LiveError;
use crate::live::normalize::SequencedFrame;
use crate::projection::ProjectionPublisher;
use crypto_domain::num::Ts;

pub struct ProjectedSession<'p, 'k, 'a> {
    pub session: &'p mut DecisionSession<'k, 'a>,
    pub publisher: &'p mut ProjectionPublisher,
}
impl FrameObserver for ProjectedSession<'_, '_, '_> {
    fn observe_trade_minute(&mut self, symbol: crypto_domain::symbol::Symbol, minute: &crate::live::rollup::TradeMinute, sequence: u64) -> Result<(), LiveError> {
        self.session.observe_trade_minute(symbol, minute, sequence)
    }
    fn observe_liquidation_fact(&mut self,symbol:crypto_domain::symbol::Symbol,fact:crate::kernel::event::LiquidationFact,sequence:u64)->Result<(),LiveError>{self.session.observe_liquidation_fact(symbol,fact,sequence)}
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> { self.session.observe_frame(frame) }
    fn observe_context_row(&mut self, row: &super::context::ContextRow, receipt: Ts, sequence: u64) -> Result<(), LiveError> {
        self.session.observe_context_row(row, receipt, sequence)
    }
}
impl<S: RollupSink + DecisionCutSink> RecorderConsumer<S> for ProjectedSession<'_, '_, '_> {
    fn prepare_restart(&mut self, core: &mut RecorderCore, at: Ts) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        self.session.prepare_transport_restart(core, at)
    }
    fn advance(&mut self, core: &mut RecorderCore, sink: &mut S, now: Ts) -> Result<(), LiveError> {
        if self.session.execute_ready(core, sink, now)? {
            // Failure stays inspectable in publisher.last_error; trading/evidence owners are untouched.
            let _ = self.publisher.publish(self.session.kernel());
        }
        Ok(())
    }
}

pub(in crate::live::recorder) struct ProjectedRecovery<'p, 'a> {
    pub recovery: &'p mut super::checkpoint::recovery::RecoveryDecisionRun<'a>,
    pub publisher: &'p mut ProjectionPublisher,
}
impl super::run::driver::RecorderLoopDriver for ProjectedRecovery<'_, '_> {
    fn read_core(&self) -> Result<&RecorderCore, LiveError> { self.recovery.core() }
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> { super::run::driver::RecorderLoopDriver::read_core_mut(self.recovery) }
    fn prepare_transport(&mut self, at: Ts) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        super::run::driver::RecorderLoopDriver::prepare_transport(self.recovery, at)
    }
    fn apply_input(&mut self, input: crate::live::ingest::IngestInput) -> Result<(), LiveError> { self.recovery.apply_input(input) }
    fn evaluate(&mut self, at: Ts) -> Result<RecorderTick, LiveError> { self.recovery.evaluate(at) }
    fn advance(&mut self, at: Ts) -> Result<(), LiveError> {
        self.recovery.advance(at)?;
        if self.recovery.phase() == super::checkpoint::recovery::RecoveryRunPhase::Decision {
            let _ = self.publisher.publish(self.recovery.kernel()?);
        }
        Ok(())
    }
}
