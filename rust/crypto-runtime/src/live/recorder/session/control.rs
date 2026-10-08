use super::*;

impl DecisionSession<'_, '_> {
    pub(in crate::live::recorder) fn record_ledger_writer_failure(&mut self, detail: String) {
        self.kernel.record_ledger_writer_failure(detail.clone());
        self.failed.get_or_insert(detail);
    }

    pub(in crate::live::recorder) fn probe_ledger_health(
        &mut self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        let result = self.read_ledger_health();
        if let Err(error) = &result {
            self.record_ledger_writer_failure(error.to_string());
        }
        result
    }

    pub(in crate::live::recorder) fn read_ledger_health(
        &self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        self.check_failure()?;
        self.kernel
            .read_ledger_health()
            .map_err(|error| LiveError::frame(error.to_string()))
    }

    pub(in crate::live::recorder) fn try_ledger_wal_maintenance(
        &mut self,
    ) -> Result<crate::kernel::ledger::LedgerWalAttempt, LiveError> {
        self.check_failure()?;
        let result = self
            .kernel
            .try_ledger_wal_maintenance()
            .map_err(|error| LiveError::frame(error.to_string()));
        if let Err(error) = &result {
            self.failed.get_or_insert(error.to_string());
        }
        result
    }

    pub(in crate::live::recorder) fn append_control(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        body: EventPayload,
        receipt: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        if let EventPayload::RetentionAudit(fact) = &body {
            let pending = self.inputs.has_pending_retention_audit(fact);
            if let Err(error) = &pending {
                self.failed = Some(error.to_string());
                core.decision_failure = Some(error.to_string());
            }
            if pending? {
                return Ok(());
            }
        }
        let sequence = core.reserve_input_sequence(1, receipt, sink)?;
        let result = self.inputs.append_control(body, receipt, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            core.decision_failure = Some(error.to_string());
        }
        result.map(|_| ())
    }

    pub(in crate::live::recorder) fn append_package_activation(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        request: crypto_domain::strategy_activation::PackageActivation,
        receipt: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let pending = self.inputs.has_pending_activation(&request);
        if let Err(error) = &pending {
            self.failed = Some(error.to_string());
            core.decision_failure = Some(error.to_string());
        }
        if pending? {
            return Ok(());
        }
        let sequence = core.reserve_input_sequence(1, receipt, sink)?;
        let result = self
            .inputs
            .append_package_activation(request, receipt, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            core.decision_failure = Some(error.to_string());
        }
        result.map(|_| ())
    }

    pub(in crate::live::recorder) fn set_watermark(
        &mut self,
        watermark: crypto_store::ledger::Watermark,
    ) {
        self.kernel.set_storage_watermark(watermark);
    }
}
