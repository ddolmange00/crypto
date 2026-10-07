//! Exact consumed input identities, compressed into disjoint inclusive intervals.
use std::collections::{BTreeMap, BTreeSet};

use crate::live::error::LiveError;

pub(super) struct SequenceConsumption {
    ranges: BTreeMap<u64, u64>,
    max_ranges: usize,
}

pub(super) struct PreparedSequenceConsumption {
    removals: Vec<u64>,
    additions: Vec<(u64, u64)>,
}

impl SequenceConsumption {
    pub(super) fn range_count_after(&self, prepared: &PreparedSequenceConsumption) -> usize {
        self.ranges.len() - prepared.removals.len() + prepared.additions.len()
    }

    pub(super) fn new(max_ranges: usize) -> Self {
        Self {
            ranges: BTreeMap::new(),
            max_ranges,
        }
    }

    pub(super) fn prepare(
        &self,
        seqs: &BTreeSet<u64>,
    ) -> Result<PreparedSequenceConsumption, LiveError> {
        let refuse = |reason| LiveError::frame(format!("input sequence consumption: {reason}"));
        // Compress this cut first. Neither allocation scales with retained history.
        let mut incoming: Vec<(u64, u64)> = Vec::new();
        for &seq in seqs {
            if self
                .ranges
                .range(..=seq)
                .next_back()
                .is_some_and(|(_, &end)| seq <= end)
            {
                return Err(refuse("sequence already consumed"));
            }
            if let Some((_, end)) = incoming.last_mut()
                && end.checked_add(1) == Some(seq)
            {
                *end = seq;
            } else {
                incoming.push((seq, seq));
            }
        }
        let mut removals = BTreeSet::new();
        let mut additions: Vec<(u64, u64)> = Vec::new();
        for (mut start, mut end) in incoming {
            if let Some((&old_start, &old_end)) = self.ranges.range(..=start).next_back()
                && old_end.checked_add(1) == Some(start)
            {
                start = old_start;
                removals.insert(old_start);
            }
            if let Some(next) = end.checked_add(1)
                && let Some(&old_end) = self.ranges.get(&next)
            {
                removals.insert(next);
                end = old_end;
            }
            // Two incoming pieces may bridge the same retained interval. Merge their staged
            // replacements without scanning or copying untouched retained intervals.
            if let Some((_, previous_end)) = additions.last_mut()
                && (start <= *previous_end || previous_end.checked_add(1) == Some(start))
            {
                *previous_end = (*previous_end).max(end);
            } else {
                additions.push((start, end));
            }
        }
        let final_count = self
            .ranges
            .len()
            .checked_sub(removals.len())
            .and_then(|count| count.checked_add(additions.len()))
            .ok_or_else(|| refuse("range count overflow"))?;
        if final_count > self.max_ranges {
            return Err(refuse("range budget exceeded"));
        }
        Ok(PreparedSequenceConsumption {
            removals: removals.into_iter().collect(),
            additions,
        })
    }

    /// The exclusive owner commits its prepared transition before preparing another one.
    pub(super) fn commit(&mut self, prepared: PreparedSequenceConsumption) {
        for start in prepared.removals {
            self.ranges.remove(&start);
        }
        for (start, end) in prepared.additions {
            self.ranges.insert(start, end);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    type TestResult = Result<(), LiveError>;

    fn consume(owner: &mut SequenceConsumption, values: &[u64]) -> TestResult {
        let prepared = owner.prepare(&values.iter().copied().collect())?;
        owner.commit(prepared);
        Ok(())
    }

    #[test]
    fn reused_sequence_refuses_while_older_unused_gap_is_admitted() -> TestResult {
        let mut owner = SequenceConsumption::new(4);
        consume(&mut owner, &[10, 11, 20])?;
        assert!(owner.prepare(&BTreeSet::from([11, 15])).is_err());
        consume(&mut owner, &[2, 15])?;
        assert_eq!(
            owner.ranges,
            BTreeMap::from([(2, 2), (10, 11), (15, 15), (20, 20)])
        );
        Ok(())
    }

    #[test]
    fn bridging_retained_ranges_frees_capacity_without_history_copy() -> TestResult {
        let mut owner = SequenceConsumption::new(3);
        consume(&mut owner, &[1, 3, 5])?;
        consume(&mut owner, &[2, 4, 100])?;
        assert_eq!(owner.ranges, BTreeMap::from([(1, 5), (100, 100)]));
        Ok(())
    }

    #[test]
    fn budget_refusal_preserves_state_and_allows_later_merge() -> TestResult {
        let mut owner = SequenceConsumption::new(1);
        consume(&mut owner, &[10])?;
        assert!(owner.prepare(&BTreeSet::from([12])).is_err());
        assert_eq!(owner.ranges, BTreeMap::from([(10, 10)]));
        consume(&mut owner, &[11, 12])?;
        assert_eq!(owner.ranges, BTreeMap::from([(10, 12)]));
        Ok(())
    }

    #[test]
    fn endpoints_do_not_wrap_and_zero_budget_accepts_empty_cut() -> TestResult {
        let mut zero = SequenceConsumption::new(0);
        consume(&mut zero, &[])?;
        assert!(zero.prepare(&BTreeSet::from([0])).is_err());
        let mut owner = SequenceConsumption::new(2);
        consume(&mut owner, &[0, u64::MAX])?;
        consume(&mut owner, &[1, u64::MAX - 1])?;
        assert_eq!(
            owner.ranges,
            BTreeMap::from([(0, 1), (u64::MAX - 1, u64::MAX)])
        );
        assert!(owner.prepare(&BTreeSet::from([u64::MAX])).is_err());
        Ok(())
    }
}
