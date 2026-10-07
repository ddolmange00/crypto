//! One shared Z2 accounting owner: actual writes consume reserved bytes before touching disk.
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::{self, Write};
use std::sync::{Arc, Mutex};

use crate::lake::ZoneCap;
use crate::tape::TapeError;

struct State {
    active: u64,
    sealed: Option<u64>,
    archive: Option<u64>,
    archive_bound: bool,
    bound: bool,
    job: u64,
    active_credit: u64,
    tier_bytes: Option<u64>,
    tier_cap: Option<u64>,
    archive_peak: u64,
    cap: u64,
}

pub(crate) struct Space {
    zone: ZoneCap,
    state: Mutex<State>,
}

impl Space {
    pub(crate) fn new(
        zone: ZoneCap,
        active: u64,
        sealed: Option<u64>,
        archive: Option<u64>,
    ) -> Self {
        Self {
            state: Mutex::new(State {
                active,
                sealed,
                archive,
                archive_bound: archive.is_some(),
                bound: sealed.is_some(),
                job: 0,
                active_credit: 0,
                tier_bytes: None,
                tier_cap: None,
                archive_peak: 0,
                cap: zone.cap_bytes,
            }),
            zone,
        }
    }

    fn lock(&self) -> Result<std::sync::MutexGuard<'_, State>, TapeError> {
        self.state
            .lock()
            .map_err(|_| TapeError::Policy("Tape space owner poisoned".into()))
    }

    fn check(&self, state: &State, extra: u64) -> Result<(), TapeError> {
        if let Some(cap) = state.tier_cap {
            let bytes = state
                .tier_bytes
                .ok_or_else(|| TapeError::Policy("archive-tier accounting pending".into()))?;
            if bytes
                .checked_add(state.archive_peak)
                .is_none_or(|n| n > cap)
            {
                return Err(TapeError::ZoneFull {
                    zone: "archive-tier".into(),
                    cap_bytes: cap,
                    tape_bytes: bytes,
                    segment_bytes: state.archive_peak,
                });
            }
        }
        let held = state
            .active
            .checked_add(state.sealed.unwrap_or(0))
            .and_then(|n| n.checked_add(state.archive.unwrap_or(0)))
            .and_then(|n| n.checked_add(state.job))
            .and_then(|n| n.checked_add(state.active_credit));
        if held
            .and_then(|n| n.checked_add(extra))
            .is_none_or(|n| n > state.cap)
        {
            return Err(TapeError::ZoneFull {
                zone: self.zone.zone.clone(),
                cap_bytes: state.cap,
                tape_bytes: held.unwrap_or(u64::MAX),
                segment_bytes: extra,
            });
        }
        Ok(())
    }

    pub(crate) fn reserve_job(
        &self,
        bytes: u64,
        active_segment: u64,
        cap: u64,
    ) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        let candidate = State {
            active: state.active,
            sealed: state.sealed,
            archive: state.archive,
            archive_bound: state.archive_bound,
            bound: true,
            job: bytes,
            active_credit: active_segment,
            tier_bytes: state.tier_bytes,
            tier_cap: state.tier_cap,
            archive_peak: 0,
            cap,
        };
        self.check(&candidate, 0)?;
        *state = candidate;
        Ok(())
    }

    /// Cold-open checked census. The archive tier has its own declared cap, while this
    /// namespace still counts against the original shared Z2 cap.
    pub(crate) fn bind_archive_tier(&self, bytes: u64, cap: u64) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.tier_bytes = Some(bytes);
        state.tier_cap = Some(cap);
        self.check(&state, 0)
    }

    pub(crate) fn reserve_archive_job(
        &self,
        bytes: u64,
        tier_peak: u64,
        active_segment: u64,
        cap: u64,
    ) -> Result<(), TapeError> {
        self.reserve_job(bytes, active_segment, cap)?;
        let mut state = self.lock()?;
        state.archive_peak = tier_peak;
        if let Err(error) = self.check(&state, 0) {
            state.job = 0;
            state.active_credit = 0;
            state.archive_peak = 0;
            state.cap = self.zone.cap_bytes;
            return Err(error);
        }
        Ok(())
    }

    /// Worker-only refresh under the archive-root exclusive lock, before physical copying.
    pub(crate) fn refresh_archive_reservation(
        &self,
        owned: u64,
        tier: Option<u64>,
    ) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.archive = Some(owned);
        if state.tier_cap.is_some() {
            state.tier_bytes = tier;
        }
        self.check(&state, 0)
    }

    /// Replace reservations with actual post-job bytes before terminal visibility.
    /// Missing/error census remains unknown and blocks append; it is never charged as zero.
    pub(crate) fn finish_archive_job(
        &self,
        archive: Option<u64>,
        sealed: Option<u64>,
        tier: Option<u64>,
    ) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.archive_bound = true;
        state.bound = true;
        state.archive = archive;
        state.sealed = sealed;
        if state.tier_cap.is_some() {
            state.tier_bytes = tier;
        }
        state.job = 0;
        state.active_credit = 0;
        state.archive_peak = 0;
        state.cap = self.zone.cap_bytes;
        if archive.is_none()
            || sealed.is_none()
            || (state.tier_cap.is_some() && state.tier_bytes.is_none())
        {
            return Err(TapeError::Policy(
                "post-archive accounting remains unknown".into(),
            ));
        }
        self.check(&state, 0)
    }

    // Only the worker scans the sealed tree. P0 writes refuse unknown first-bind accounting;
    // composed resident writers have known accounting from their original cold open.
    pub(crate) fn bind_sealed(&self, bytes: u64) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.sealed = Some(bytes);
        self.check(&state, 0)
    }

    /// Unknown archive accounting blocks all subsequent native writes until a checked census
    /// or cold reopen succeeds. Archive-only errors never invent a healthy storage observation.
    pub(crate) fn bind_archive(&self, bytes: Option<u64>) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.archive_bound = true;
        state.archive = bytes;
        self.check(&state, 0)
    }

    pub(crate) fn invalidate_composed(&self) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        state.archive_bound = true;
        state.archive = None;
        state.bound = true;
        state.sealed = None;
        if state.tier_cap.is_some() {
            state.tier_bytes = None;
        }
        Ok(())
    }

    pub(crate) fn finish_job(&self) {
        if let Ok(mut state) = self.state.lock() {
            state.job = 0;
            state.active_credit = 0;
            state.archive_peak = 0;
            state.cap = self.zone.cap_bytes;
        }
    }

    pub(crate) fn ensure_segment(&self, bytes: u64) -> Result<(), TapeError> {
        let state = self.lock()?;
        if (state.bound && state.sealed.is_none())
            || (state.archive_bound && state.archive.is_none())
        {
            return Err(TapeError::Policy(
                "Tape sealed/archive accounting pending".into(),
            ));
        }
        self.check(&state, bytes.saturating_sub(state.active_credit))
    }

    pub(crate) fn claim_active(&self, bytes: u64) -> io::Result<u64> {
        let mut state = self.lock().map_err(io::Error::other)?;
        if (state.bound && state.sealed.is_none())
            || (state.archive_bound && state.archive.is_none())
        {
            return Err(io::Error::other("Tape sealed/archive accounting pending"));
        }
        let credit = bytes.min(state.active_credit);
        self.check(&state, bytes - credit)
            .map_err(io::Error::other)?;
        state.active = state
            .active
            .checked_add(bytes)
            .ok_or_else(|| io::Error::other("Tape active byte overflow"))?;
        state.active_credit -= credit;
        Ok(credit)
    }

    fn refund_active(&self, bytes: u64, credit: u64) {
        if let Ok(mut state) = self.state.lock() {
            state.active = state.active.saturating_sub(bytes);
            state.active_credit = state.active_credit.saturating_add(bytes.min(credit));
        }
    }

    pub(crate) fn claim_sealed(&self, bytes: u64) -> io::Result<()> {
        let mut state = self.lock().map_err(io::Error::other)?;
        if state.sealed.is_none() || bytes > state.job {
            return Err(io::Error::other(
                "sealed write exceeds its reserved Z2 peak",
            ));
        }
        let held = state
            .sealed
            .unwrap_or(0)
            .checked_add(bytes)
            .ok_or_else(|| io::Error::other("sealed Tape byte overflow"))?;
        state.sealed = Some(held);
        state.job -= bytes;
        Ok(())
    }

    pub(crate) fn remove_sealed(&self, bytes: u64) -> Result<(), TapeError> {
        let mut state = self.lock()?;
        let held = state
            .sealed
            .ok_or_else(|| TapeError::Policy("unknown sealed bytes".into()))?;
        state.sealed = Some(
            held.checked_sub(bytes)
                .ok_or_else(|| TapeError::Policy("sealed byte accounting underflow".into()))?,
        );
        Ok(())
    }
}

pub(crate) struct ActiveFile {
    pub(crate) file: File,
    pub(crate) space: Arc<Space>,
    pub(crate) hash: Sha256,
    pub(crate) remaining: u64,
}

impl ActiveFile {
    pub(crate) fn sha256(&self) -> String {
        crypto_domain::canonical::encode_hex(&self.hash.clone().finalize())
    }
    pub(crate) fn metadata(&self) -> io::Result<std::fs::Metadata> {
        self.file.metadata()
    }
    pub(crate) fn sync_data(&self) -> io::Result<()> {
        self.file.sync_data()
    }
}

impl Write for ActiveFile {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if bytes.len() as u64 > self.remaining {
            return Err(io::Error::other(
                "Tape IPC segment exceeds its hard byte bound",
            ));
        }
        let credit = self.space.claim_active(bytes.len() as u64)?;
        match self.file.write(bytes) {
            Ok(n) => {
                self.hash.update(&bytes[..n]);
                self.remaining -= n as u64;
                self.space.refund_active((bytes.len() - n) as u64, credit);
                Ok(n)
            }
            Err(error) => {
                self.space.refund_active(bytes.len() as u64, credit);
                Err(error)
            }
        }
    }
    fn flush(&mut self) -> io::Result<()> {
        self.file.flush()
    }
}
