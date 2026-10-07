//! Native facts to bounded store generations; projection failure cannot change trading decisions.
use crate::kernel::Kernel;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::readmodel::AxisProjection;
use crypto_store::readmodel::{ReadModelError, ReadModelWriter};
pub mod activation;
pub mod command_receipts;
pub(crate) mod observation;
pub mod operator;
use observation::ResidentHealthObservation;

#[derive(Debug, Clone, Copy)]
pub struct ProjectionPolicy {
    /// # unverified initial: bounded recent native bars per symbol/timeframe for Desk charts.
    pub chart_bars_per_tf: usize,
    /// # unverified initial resource cadence, matching the surface heartbeat interval.
    pub heartbeat_every: Dur,
}
impl Default for ProjectionPolicy {
    fn default() -> Self {
        Self {
            chart_bars_per_tf: 200,
            heartbeat_every: Dur(15 * Dur::SECOND.0),
        }
    }
}

pub struct ProjectionPublisher {
    writer: ReadModelWriter,
    fingerprint: Digest32,
    policy: ProjectionPolicy,
    last_published_cut: Option<Ts>,
    last_error: Option<String>,
    last_observed_at: Option<Ts>,
    last_heartbeat: Option<Ts>,
    health: Option<AxisProjection>,
}

impl ProjectionPublisher {
    pub fn new(
        writer: ReadModelWriter,
        fingerprint: Digest32,
        policy: ProjectionPolicy,
    ) -> Result<Self, ReadModelError> {
        if policy.chart_bars_per_tf == 0 || policy.heartbeat_every.0 <= 0 {
            return Err(ReadModelError("zero chart/heartbeat budget".into()));
        }
        Ok(Self {
            writer,
            fingerprint,
            policy,
            last_published_cut: None,
            last_error: None,
            last_observed_at: None,
            last_heartbeat: None,
            health: None,
        })
    }
    pub fn last_error(&self) -> Option<&str> {
        self.last_error.as_deref()
    }
    pub fn last_published_cut(&self) -> Option<Ts> {
        self.last_published_cut
    }
    pub fn set_watermark(&mut self, watermark: crypto_store::ledger::Watermark) {
        self.writer.set_watermark(watermark);
    }

    pub fn publish(&mut self, kernel: &Kernel<'_>) -> Result<(), ReadModelError> {
        let observed = kernel
            .state()
            .last_decision_at
            .ok_or_else(|| ReadModelError("no completed cut".into()))?;
        self.publish_at(kernel, observed)
    }
    /// Economic cut provenance stays unchanged when only a real supervisor observation advances.
    pub fn publish_at(&mut self, kernel: &Kernel<'_>, observed: Ts) -> Result<(), ReadModelError> {
        let result = self.publish_native(kernel, observed, None);
        self.last_error = result.as_ref().err().map(ToString::to_string);
        result
    }
    #[cfg(feature = "live")]
    pub(crate) fn publish_observed(
        &mut self,
        kernel: &Kernel<'_>,
        observation: &ResidentHealthObservation<'_>,
    ) -> Result<(), ReadModelError> {
        let result = self.publish_native(kernel, observation.observed_at, Some(observation));
        self.last_error = result.as_ref().err().map(ToString::to_string);
        result
    }
    fn publish_native(
        &mut self,
        kernel: &Kernel<'_>,
        observed: Ts,
        observation: Option<&ResidentHealthObservation<'_>>,
    ) -> Result<(), ReadModelError> {
        let at = kernel
            .state()
            .last_decision_at
            .ok_or_else(|| ReadModelError("kernel has no completed cut".into()))?;
        let confirmation = kernel.confirmation();
        if observed < at
            || self.last_observed_at.is_some_and(|last| observed < last)
            || confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
        {
            return Err(ReadModelError(
                "projection requires monotone observation and confirmed native cut".into(),
            ));
        }
        self.last_observed_at = Some(observed);
        if self.last_published_cut == Some(at) {
            if self.last_heartbeat.is_some_and(|last| {
                observed.0.saturating_sub(last.0) < self.policy.heartbeat_every.0
            }) {
                return Ok(());
            }
            let mut health = self
                .health
                .clone()
                .ok_or_else(|| ReadModelError("published health owner missing".into()))?;
            stamp_heartbeat(&mut health, observed);
            if let Some(observation) = observation {
                observation::overlay(
                    &mut health,
                    observation,
                    self.last_error.as_deref(),
                    self.last_published_cut,
                )?;
            }
            self.writer.publish(&health)?;
            self.health = Some(health);
            self.last_heartbeat = Some(observed);
            return Ok(());
        }
        let mut projections = kernel.build_readmodel_axes(self.fingerprint, self.policy)?;
        let mut health = None;
        // Validate the observation before publishing any axis of this cut.
        for projection in &mut projections {
            if projection.axis == "health" {
                stamp_heartbeat(projection, observed);
                if let Some(observation) = observation {
                    observation::overlay(
                        projection,
                        observation,
                        self.last_error.as_deref(),
                        self.last_published_cut,
                    )?;
                }
                health = Some(projection.clone());
            }
        }
        for projection in projections {
            self.writer.publish(&projection)?;
        }
        self.health = health;
        self.last_published_cut = Some(at);
        self.last_heartbeat = Some(observed);
        Ok(())
    }
}

fn stamp_heartbeat(health: &mut AxisProjection, observed: Ts) {
    for row in &mut health.rows {
        if row.get("key").and_then(serde_json::Value::as_str) == Some("runtime") {
            row.insert("heartbeat_us".into(), serde_json::json!(observed.0));
        }
    }
}
