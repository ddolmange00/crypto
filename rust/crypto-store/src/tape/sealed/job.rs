//! A writer-instance capability for one explicit worker job. No worker loop or runtime owner.
use std::path::PathBuf;
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicBool, Ordering},
};

use super::TapePartSeal;
use super::io::{IoMeter, TapeSealIo};
use super::{HourSeal, SealOrigin, SealedTapeLimits, TapeSealBudget, space::Space};
use crate::ledger::lock::LedgerLock;
use crate::tape::writer::closed_sources::ClosedSourceProof;
use crate::tape::{SegmentId, TapeError};
use crypto_domain::num::Ts;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TapeSealStage {
    InspectOrigin,
    CopyBatch,
    VerifyBatch,
    Publish,
}

/// The runtime's actual P0 pressure/W4 policy may yield inside this callback or refuse work.
/// Called on the worker, never under the TapeWriter borrow or its append/accounting mutex.
pub trait TapeSealControl: Sync {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError>;
}

pub struct UninterruptedTapeSeal;
impl TapeSealControl for UninterruptedTapeSeal {
    fn checkpoint(&self, _: TapeSealStage) -> Result<(), TapeError> {
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TapeSealPhase {
    Planned,
    Working,
    Publishing,
    Published,
    Failed,
    Consumed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapeSealStatus {
    pub hour: SegmentId,
    pub phase: TapeSealPhase,
    pub canceled: bool,
}

pub(crate) struct WriterIdentity {
    pub(crate) alive: AtomicBool,
}
impl WriterIdentity {
    pub(crate) fn new() -> Self {
        Self {
            alive: AtomicBool::new(true),
        }
    }
}

pub(crate) struct SealToken {
    pub(crate) owner: Arc<WriterIdentity>,
    pub(crate) hour: SegmentId,
    pub(crate) phase: Mutex<TapeSealPhase>,
    pub(crate) canceled: AtomicBool,
    pub(crate) space: Arc<Space>,
}

impl SealToken {
    pub(crate) fn check(
        &self,
        stage: TapeSealStage,
        control: &dyn TapeSealControl,
    ) -> Result<(), TapeError> {
        if !self.owner.alive.load(Ordering::Acquire) || self.canceled.load(Ordering::Acquire) {
            return Err(TapeError::Policy(
                "hourly Tape worker canceled or original writer retired".into(),
            ));
        }
        control.checkpoint(stage)?;
        if !self.owner.alive.load(Ordering::Acquire) || self.canceled.load(Ordering::Acquire) {
            return Err(TapeError::Policy(
                "hourly Tape worker canceled or original writer retired".into(),
            ));
        }
        Ok(())
    }

    pub(crate) fn set_phase(&self, next: TapeSealPhase) -> Result<(), TapeError> {
        *self
            .phase
            .lock()
            .map_err(|_| TapeError::Policy("seal token poisoned".into()))? = next;
        Ok(())
    }

    pub(crate) fn status(&self) -> Result<TapeSealStatus, TapeError> {
        Ok(TapeSealStatus {
            hour: self.hour,
            phase: *self
                .phase
                .lock()
                .map_err(|_| TapeError::Policy("seal token poisoned".into()))?,
            canceled: self.canceled.load(Ordering::Acquire),
        })
    }
}

/// Opaque one-shot worker input. Move this job to the caller's existing P3 worker.
pub struct TapeSealJob {
    pub(crate) active: PathBuf,
    pub(crate) sealed: PathBuf,
    pub(crate) now: Ts,
    pub(crate) limits: SealedTapeLimits,
    pub(crate) origin: SealOrigin,
    pub(crate) token: Arc<SealToken>,
    // Keep the original exclusive filesystem lease until this dispatched job terminates.
    pub(crate) writer_lock: Arc<LedgerLock>,
    pub(crate) zone: crate::lake::ZoneCap,
    pub(crate) preflight: crate::retention::Preflight,
    pub(crate) part: Option<(Vec<ClosedSourceProof>, bool)>,
    pub(crate) archive: Option<super::archive::ArchivePlan>,
    pub(crate) io: Option<Arc<IoMeter>>,
}

/// Opaque authenticated terminal outcome. It cannot be fabricated, cloned or re-used.
pub struct TapeSealCompletion {
    pub(crate) token: Arc<SealToken>,
    pub(crate) outcome: Result<HourSeal, TapeError>,
    pub(crate) part: Option<TapePartSeal>,
    pub(crate) is_part: bool,
    pub(crate) is_archive: bool,
    pub(crate) archive: Option<super::TapeArchiveReceipt>,
    pub(super) io: Option<Arc<IoMeter>>,
}

impl TapeSealCompletion {
    /// Native archive publication is consumed by the same original writer, with no new engine.
    pub fn is_archive(&self) -> bool {
        self.is_archive
    }
    pub fn archive_receipt(&self) -> Result<Option<&super::TapeArchiveReceipt>, &TapeError> {
        self.outcome.as_ref().map(|_| self.archive.as_ref())
    }
    /// The unchanged physical certificate. For a part's path use `part_certificate().path()`;
    /// `HourSeal::path` retains the legacy single-hour name.
    pub fn certificate(&self) -> Result<&HourSeal, &TapeError> {
        self.outcome.as_ref()
    }
    pub fn part_certificate(&self) -> Result<Option<&TapePartSeal>, &TapeError> {
        self.outcome.as_ref().map(|_| self.part.as_ref())
    }
    pub fn io(&self) -> Result<Option<TapeSealIo>, TapeError> {
        self.io.as_ref().map(|meter| meter.snapshot()).transpose()
    }
}

impl TapeSealJob {
    pub(crate) fn bind_archive(
        &mut self,
        plan: super::archive::ArchivePlan,
    ) -> Result<(), TapeError> {
        let bytes = plan
            .candidate
            .certificate
            .sources
            .iter()
            .try_fold(0_u64, |n, source| n.checked_add(source.bytes))
            .ok_or_else(|| TapeError::Policy("archive source bytes overflow".into()))?;
        self.io = Some(IoMeter::archive(
            bytes,
            plan.candidate.certificate.sources.len(),
            &self.limits,
        )?);
        self.archive = Some(plan);
        Ok(())
    }
    pub(crate) fn bind_part(
        &mut self,
        sources: Vec<ClosedSourceProof>,
        complete: bool,
    ) -> Result<(), TapeError> {
        let bytes = sources
            .iter()
            .try_fold(0_u64, |sum, p| sum.checked_add(p.bytes))
            .ok_or_else(|| TapeError::Policy("part source bytes overflow".into()))?;
        self.io = Some(IoMeter::new(bytes, sources.len(), &self.limits)?);
        self.part = Some((sources, complete));
        Ok(())
    }
    pub fn execute(
        self,
        budget: &TapeSealBudget<'_>,
        control: &dyn TapeSealControl,
    ) -> TapeSealCompletion {
        let mut part = None;
        let mut archive = None;
        let mut outcome = if budget.zone.zone != self.zone.zone
            || budget.zone.cap_bytes != self.zone.cap_bytes
            || budget.preflight != &self.preflight
        {
            Err(TapeError::Policy(
                "worker seal budget differs from original plan".into(),
            ))
        } else {
            self.token
                .check(TapeSealStage::InspectOrigin, control)
                .and_then(|()| self.token.set_phase(TapeSealPhase::Working))
                .and_then(|()| {
                    if let Some(plan) = &self.archive {
                        archive = Some(super::archive::publish(&self, budget, control)?);
                        Ok(plan.candidate.certificate.clone())
                    } else if self.part.is_some() {
                        let certificate = super::part::seal_part(&self, budget, control)?;
                        let hour = certificate.certificate.clone();
                        part = Some(certificate);
                        Ok(hour)
                    } else {
                        super::copy::seal_hour(&self, budget, control)
                    }
                })
        };
        // The filesystem lease is still held here, including every validation and publication.
        let _lease = &self.writer_lock;
        if self.archive.is_some()
            && let Err(error) = super::archive::finish_accounting(&self)
        {
            outcome = Err(error);
            archive = None;
        }
        let phase = if outcome.is_ok() {
            TapeSealPhase::Published
        } else {
            TapeSealPhase::Failed
        };
        // Release this reservation before terminal visibility. An owner may immediately reap
        // Failed and dispatch the next job; this old job must never release its successor.
        self.token.space.finish_job();
        if self.token.set_phase(phase).is_err() {
            return TapeSealCompletion {
                token: Arc::clone(&self.token),
                outcome: Err(TapeError::Policy(
                    "seal terminal phase could not be authenticated".into(),
                )),
                part: None,
                is_part: self.part.is_some(),
                is_archive: self.archive.is_some(),
                archive: None,
                io: self.io.clone(),
            };
        }
        TapeSealCompletion {
            token: Arc::clone(&self.token),
            outcome,
            part,
            is_part: self.part.is_some(),
            is_archive: self.archive.is_some(),
            archive,
            io: self.io.clone(),
        }
    }
}

impl Drop for TapeSealJob {
    fn drop(&mut self) {
        if self.token.status().is_ok_and(|s| {
            matches!(
                s.phase,
                TapeSealPhase::Planned | TapeSealPhase::Working | TapeSealPhase::Publishing
            )
        }) {
            self.token.canceled.store(true, Ordering::Release);
            if self.archive.is_some()
                && self.token.status().is_ok_and(|s| {
                    matches!(s.phase, TapeSealPhase::Working | TapeSealPhase::Publishing)
                })
            {
                let _ = self.token.space.invalidate_composed();
            }
            self.token.space.finish_job();
            let _ = self.token.set_phase(TapeSealPhase::Failed);
        }
    }
}
