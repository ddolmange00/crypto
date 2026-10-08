//! Consumer-owned aggregation scope. Both scopes use the original folds, revisions and gap rules.
use crypto_domain::time::Tf;

use crate::bars::DERIVED_TFS;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum AggregationScope {
    Full,
    Intraday,
}

impl AggregationScope {
    pub(super) fn derived(self) -> &'static [Tf] {
        match self {
            Self::Full => &DERIVED_TFS,
            Self::Intraday => &[Tf::M15, Tf::M5],
        }
    }

    pub(super) fn sealing(self) -> &'static [Tf] {
        match self {
            Self::Full => &[Tf::D1, Tf::W1, Tf::MO1],
            Self::Intraday => &[Tf::M15],
        }
    }

    pub(super) fn seal_unit(self) -> Tf {
        match self {
            Self::Full => Tf::D1,
            Self::Intraday => Tf::M15,
        }
    }

    pub(super) fn snapshot_version(self) -> u32 {
        match self {
            Self::Full => 1,
            Self::Intraday => 2,
        }
    }
}
