//! Positive publication proof resolves individual held slots without inferring missing minutes.
use super::*;

impl MarkRowSelector {
    /// Imports only authenticated originals corresponding to this owner's pending rows.
    /// Unmatched pending rows and the native emission cursor retain their exact state.
    pub(crate) fn reconcile_published_rows(
        &mut self,
        originals: &BTreeMap<Ts, MarkRow>,
        at: Ts,
        max_entries: usize,
    ) -> Result<(), LiveError> {
        let mut resolved = Vec::new();
        let mut published = self.reconciled_published.clone();
        for (&open, held) in &self.pending {
            let Some(original) = originals.get(&open) else {
                continue;
            };
            self.validate_published_row(open, held, original, at)?;
            resolved.push(open);
            if self.last_emitted.is_none_or(|last| open > last) {
                published.insert(open);
            }
        }
        let entries = (self.pending.len() - resolved.len())
            .checked_add(published.len())
            .ok_or_else(|| LiveError::frame("mark publication reconciliation budget overflow"))?;
        if entries > max_entries {
            return Err(LiveError::frame(
                "mark publication reconciliation budget exceeded",
            ));
        }
        for open in resolved {
            self.pending.remove(&open);
        }
        self.reconciled_published = published;
        Ok(())
    }

    fn validate_published_row(
        &self,
        open: Ts,
        held: &MarkRow,
        original: &MarkRow,
        at: Ts,
    ) -> Result<(), LiveError> {
        let close = minute_close(open)?;
        let received = Ts(original.available_at_us);
        if original.open_time_us != open.0
            || !Tf::M1.is_bar_open(open)?
            || original.revision != 0
            || received < close
            || received > at
            || !matches!(
                original.mark_source,
                MarkSource::MarkWs | MarkSource::MarkSampled | MarkSource::MarkOfficial
            )
        {
            return Err(LiveError::frame("invalid original mark publication"));
        }
        check_row(original.clone())?;
        let compatible = if held.mark_source == original.mark_source {
            held == original
        } else {
            match (held.mark_source, original.mark_source) {
                (MarkSource::MarkSampled, MarkSource::MarkWs) => true,
                (MarkSource::MarkSampled | MarkSource::MarkWs, MarkSource::MarkOfficial) => {
                    received <= close.checked_add(self.official_window)?
                }
                _ => false,
            }
        };
        if !compatible {
            return Err(LiveError::frame(
                "original mark publication differs from native selection",
            ));
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::snapshot::SnapshotLimits;

    fn ts(seconds: i64) -> Ts {
        Ts(seconds * Dur::SECOND.0)
    }

    fn limits(entries: usize) -> SnapshotLimits {
        SnapshotLimits {
            max_entries: entries,
            max_string_bytes: 128,
        }
    }

    fn native_pending(source: MarkSource) -> (MarkRowSelector, Vec<MarkRow>) {
        native_pending_with_delay(source, 0)
    }

    fn native_pending_with_delay(
        source: MarkSource,
        receipt_delay: i64,
    ) -> (MarkRowSelector, Vec<MarkRow>) {
        let mut builder = MarkMinuteBuilder::new(source);
        let mut selector = MarkRowSelector::new(Dur::MINUTE);
        let mut rows = Vec::new();
        for seconds in [0, 60, 120, 180] {
            if let Some(row) = builder
                .record_sample(ts(seconds), Px(100), ts(seconds + receipt_delay))
                .unwrap()
            {
                selector.record_sampled(row.clone());
                rows.push(row);
            }
        }
        assert_eq!(
            rows.iter()
                .map(|row| Ts(row.open_time_us))
                .collect::<Vec<_>>(),
            vec![ts(60), ts(120)]
        );
        (selector, rows)
    }

    fn bytes(selector: &MarkRowSelector) -> Vec<u8> {
        serde_json::to_vec(&selector.capture_snapshot()).unwrap()
    }

    fn restore(
        dto: MarkRowSelectorSnapshot,
        at: Ts,
        entries: usize,
    ) -> Result<MarkRowSelector, LiveError> {
        MarkRowSelector::restore_snapshot_checked(dto, at, Dur::MINUTE, limits(entries))
    }

    #[test]
    fn sparse_proof_preserves_hole_and_native_timer_continuation_after_json_restore() {
        let (mut selector, rows) = native_pending(MarkSource::MarkWs);
        let original_pending = selector.capture_snapshot().pending;
        let original = BTreeMap::from([(ts(120), rows[1].clone())]);
        selector
            .reconcile_published_rows(&original, ts(240), 2)
            .unwrap();
        let dto = selector.capture_snapshot();
        assert_eq!(dto.schema, "crypto.v3.MarkRowSelector.v2");
        assert_eq!(dto.pending, vec![original_pending[0].clone()]);
        assert_eq!(dto.last_emitted, None);
        assert_eq!(dto.reconciled_published, vec![ts(120)]);
        assert_eq!(dto.budget_usage().unwrap().max_entries, 2);
        let mut restored = restore(
            serde_json::from_slice(&bytes(&selector)).unwrap(),
            ts(240),
            2,
        )
        .unwrap();
        let mut next_builder = MarkMinuteBuilder::new(MarkSource::MarkWs);
        for seconds in [120, 180] {
            assert!(
                next_builder
                    .record_sample(ts(seconds), Px(100), ts(seconds))
                    .unwrap()
                    .is_none()
            );
        }
        let fresh = next_builder
            .record_sample(ts(240), Px(100), ts(240))
            .unwrap()
            .unwrap();
        for owner in [&mut selector, &mut restored] {
            owner.record_sampled(rows[1].clone());
            let official = MarkKline {
                open_time: ts(120),
                open: Px(100),
                high: Px(100),
                low: Px(100),
                close: Px(100),
            };
            assert!(
                owner
                    .record_official(&official, ts(180))
                    .unwrap()
                    .is_empty()
            );
            assert_eq!(owner.release_due(ts(240)).unwrap(), vec![rows[0].clone()]);
            assert_eq!(owner.capture_snapshot().last_emitted, Some(ts(60)));
            assert_eq!(owner.capture_snapshot().reconciled_published, vec![ts(120)]);
            owner.record_sampled(fresh.clone());
            assert_eq!(owner.release_due(ts(300)).unwrap(), vec![fresh.clone()]);
            assert!(owner.capture_snapshot().reconciled_published.is_empty());
            owner.record_sampled(rows[1].clone());
            assert!(owner.release_due(ts(360)).unwrap().is_empty());
        }
        assert_eq!(bytes(&selector), bytes(&restored));
    }

    #[test]
    fn authentic_source_preferences_preserve_original_receipt_rules() {
        for held_source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
            let (mut selector, rows) = native_pending_with_delay(held_source, 10);
            let mut official = rows[1].clone();
            official.mark_source = MarkSource::MarkOfficial;
            official.high_e8 = 110;
            // A different source may have an earlier receipt than the held sampled row.
            official.available_at_us = ts(180).0 - 1;
            assert!(
                selector
                    .reconcile_published_rows(
                        &BTreeMap::from([(ts(120), official.clone())]),
                        ts(240),
                        2
                    )
                    .is_err()
            );
            official.available_at_us = ts(180).0;
            selector
                .reconcile_published_rows(&BTreeMap::from([(ts(120), official)]), ts(240), 2)
                .unwrap();
            assert_eq!(
                selector.release_due(ts(240)).unwrap(),
                vec![rows[0].clone()]
            );
        }
        let (mut selector, rows) = native_pending_with_delay(MarkSource::MarkSampled, 10);
        let mut ws = rows[1].clone();
        ws.mark_source = MarkSource::MarkWs;
        ws.high_e8 = 120;
        ws.available_at_us = ts(185).0;
        selector
            .reconcile_published_rows(&BTreeMap::from([(ts(120), ws)]), ts(240), 2)
            .unwrap();
        assert_eq!(
            selector.capture_snapshot().reconciled_published,
            vec![ts(120)]
        );
    }

    #[test]
    fn invalid_identity_timing_source_and_budget_leave_owner_bytes_unchanged() {
        let (selector, rows) = native_pending(MarkSource::MarkWs);
        let mut cases = Vec::new();
        let mut changed = rows[1].clone();
        changed.high_e8 += 1;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.available_at_us += 1;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.mark_source = MarkSource::MarkSampled;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.mark_source = MarkSource::Last1m;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.revision = 1;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.open_time_us = ts(60).0;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.high_e8 = 99;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.available_at_us = ts(180).0 - 1;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.available_at_us = ts(300).0 + 1;
        cases.push(changed);
        let mut changed = rows[1].clone();
        changed.mark_source = MarkSource::MarkOfficial;
        changed.available_at_us = ts(240).0 + 1;
        cases.push(changed);
        for changed in cases {
            let mut owner = selector.clone();
            let before = bytes(&owner);
            let originals = BTreeMap::from([(ts(60), rows[0].clone()), (ts(120), changed)]);
            assert!(
                owner
                    .reconcile_published_rows(&originals, ts(300), 2)
                    .is_err()
            );
            assert_eq!(bytes(&owner), before);
        }
        let mut owner = selector;
        let before = bytes(&owner);
        assert!(
            owner
                .reconcile_published_rows(&BTreeMap::from([(ts(120), rows[1].clone())]), ts(300), 1)
                .is_err()
        );
        assert_eq!(bytes(&owner), before);
    }

    #[test]
    fn snapshot_accepts_legacy_and_rejects_malformed_sparse_proof() {
        let (mut selector, rows) = native_pending(MarkSource::MarkWs);
        let mut legacy = serde_json::to_value(selector.capture_snapshot()).unwrap();
        legacy["schema"] = serde_json::json!("crypto.v3.MarkRowSelector.v1");
        assert!(legacy.get("reconciled_published").is_none());
        assert!(restore(serde_json::from_value(legacy).unwrap(), ts(300), 2).is_ok());
        selector
            .reconcile_published_rows(&BTreeMap::from([(ts(120), rows[1].clone())]), ts(300), 2)
            .unwrap();
        let valid = selector.capture_snapshot();
        let mut cases = Vec::new();
        let mut bad = valid.clone();
        bad.schema = "crypto.v3.MarkRowSelector.v1".into();
        cases.push(bad);
        let mut bad = valid.clone();
        bad.reconciled_published = vec![ts(120), ts(120)];
        cases.push(bad);
        let mut bad = valid.clone();
        bad.reconciled_published = vec![ts(180), ts(120)];
        cases.push(bad);
        let mut bad = valid.clone();
        bad.reconciled_published = vec![ts(60)];
        cases.push(bad);
        let mut bad = valid.clone();
        bad.reconciled_published = vec![ts(300)];
        cases.push(bad);
        let mut bad = valid.clone();
        bad.reconciled_published = vec![ts(121)];
        cases.push(bad);
        let mut bad = valid.clone();
        bad.pending.clear();
        bad.last_emitted = Some(ts(120));
        cases.push(bad);
        for bad in cases {
            assert!(restore(bad, ts(300), 10).is_err());
        }
        assert!(restore(valid.clone(), ts(300), 1).is_err());
        assert!(
            MarkRowSelector::restore_snapshot_checked(
                valid,
                ts(300),
                Dur::MINUTE,
                SnapshotLimits {
                    max_entries: 2,
                    max_string_bytes: 1
                }
            )
            .is_err()
        );
    }
}
