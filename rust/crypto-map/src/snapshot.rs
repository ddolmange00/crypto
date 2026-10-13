//! Exact view-set state. Normal stat-e8 output contracts are deliberately unchanged.
use crate::blocking::{ExcludedMember, Mo1Status};
use crate::member::MapMember;
use crate::views::{ViewEntry, ViewError, ViewScales, ViewSet, member_order_key};
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::level::is_scenario_tf;
use crypto_domain::level::{AnchorLine, Grade, RelativePosition, ZoneView, ZoneViewFields};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ViewEntrySnapshot {
    pub view_id: ViewId,
    pub stf: Tf,
    pub lo: Px,
    pub hi: Px,
    pub mid: Px,
    #[serde(with = "crypto_domain::snapshot::float_bits")]
    pub a_bits: u64,
    pub grade: Grade,
    pub blocking: bool,
    pub relative_position: RelativePosition,
    pub members: Vec<MapMember>,
    pub anchor_member: MapMember,
    pub role_uncertain: bool,
    /// D-70 overlay line; absent for structure views (earlier snapshots keep their bytes).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line: Option<AnchorLine>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ViewSetSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub symbol: Symbol,
    pub stf: Tf,
    pub decision_at: Ts,
    #[serde(with = "crypto_domain::snapshot::float_bits")]
    pub a_bits: u64,
    pub scales: ViewScales,
    pub mo1: Mo1Status,
    pub views: Vec<ViewEntrySnapshot>,
    pub excluded: Vec<ExcludedMember>,
    /// D-70 overlay views; absent when there are none (earlier snapshots keep their bytes).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub overlays: Vec<ViewEntrySnapshot>,
}

impl ViewEntrySnapshot {
    fn capture(e: &ViewEntry) -> Self {
        let v = &e.view;
        Self {
            view_id: v.view_id,
            stf: v.stf,
            lo: v.lo,
            hi: v.hi,
            mid: v.mid,
            a_bits: v.a_s_f64.to_bits(),
            grade: v.grade,
            blocking: v.blocking,
            relative_position: v.relative_position,
            members: e.members.clone(),
            anchor_member: e.anchor_member,
            role_uncertain: e.role_uncertain,
            line: e.line,
        }
    }
    fn restore(self) -> Result<ViewEntry, ContractError> {
        let view = ZoneView::try_from(ZoneViewFields {
            view_id: self.view_id,
            stf: self.stf,
            lo: self.lo,
            hi: self.hi,
            mid: self.mid,
            a_s_f64: f64::from_bits(self.a_bits),
            grade: self.grade,
            blocking: self.blocking,
            relative_position: self.relative_position,
        })?;
        Ok(ViewEntry {
            view,
            members: self.members,
            anchor_member: self.anchor_member,
            role_uncertain: self.role_uncertain,
            line: self.line,
        })
    }
}

impl ViewSet {
    pub fn capture_snapshot(&self, at: Ts) -> ViewSetSnapshot {
        ViewSetSnapshot {
            schema: "crypto.v3.ViewSetSnapshot.v1".into(),
            captured_at: at,
            symbol: self.symbol,
            stf: self.stf,
            decision_at: self.decision_at,
            a_bits: self.a_s.to_bits(),
            scales: self.scales,
            mo1: self.mo1,
            views: self.views.iter().map(ViewEntrySnapshot::capture).collect(),
            excluded: self.excluded.clone(),
            overlays: self
                .overlays
                .iter()
                .map(ViewEntrySnapshot::capture)
                .collect(),
        }
    }
    pub fn restore_snapshot_checked(
        s: ViewSetSnapshot,
        at: Ts,
        max_entries: usize,
    ) -> Result<Self, ViewError> {
        let fail = |rule| ViewError::Invariant { rule };
        let count = [s.views.len(), s.excluded.len(), s.overlays.len()]
            .into_iter()
            .chain(s.views.iter().map(|e| e.members.len()))
            .chain(s.overlays.iter().map(|e| e.members.len()))
            .try_fold(0usize, |n, k| n.checked_add(k));
        let a = f64::from_bits(s.a_bits);
        if s.schema != "crypto.v3.ViewSetSnapshot.v1"
            || s.captured_at != at
            || s.decision_at > at
            || !is_scenario_tf(s.stf)
            || !a.is_finite()
            || a <= 0.0
            || !count.is_some_and(|n| n <= max_entries)
        {
            return Err(fail("view snapshot schema/cut/TF/statistic/budget differs"));
        }
        let p = s.scales;
        if p.member_w.0 <= 0
            || p.center_half_w.0 <= 0
            || p.min_width.0 <= 0
            || p.link.0 < 0
            || p.core_cap.0 < 0
            || p.max_width.0 < 0
            || (p.width_capped && p.max_width <= p.min_width)
        {
            return Err(fail("invalid view scales"));
        }
        let mut ids = BTreeSet::new();
        let mut views = Vec::with_capacity(s.views.len());
        let mut overlays = Vec::with_capacity(s.overlays.len());
        let structure_count = s.views.len();
        for (index, snapshot) in s.views.into_iter().chain(s.overlays).enumerate() {
            if snapshot.stf != s.stf
                || snapshot.a_bits != s.a_bits
                || !ids.insert(snapshot.view_id)
                || snapshot.members.is_empty()
                || !snapshot.members.contains(&snapshot.anchor_member)
                || snapshot.anchor_member.parent != snapshot.view_id.level_id
                || !snapshot
                    .members
                    .windows(2)
                    .all(|w| member_order_key(&w[0]) <= member_order_key(&w[1]))
                || snapshot
                    .members
                    .iter()
                    .any(|m| m.symbol != s.symbol || !m.is_well_formed())
            {
                return Err(fail("view member/anchor/identity order differs"));
            }
            if index < structure_count {
                views.push(snapshot.restore()?);
            } else {
                overlays.push(snapshot.restore()?);
            }
        }
        if !s
            .excluded
            .windows(2)
            .all(|w| member_order_key(&w[0].member) <= member_order_key(&w[1].member))
            || s.excluded.iter().any(|e| {
                e.member.symbol != s.symbol
                    || !e.member.is_well_formed()
                    || !e.member.is_visible_at(s.decision_at)
            })
        {
            return Err(fail("excluded member identity/PIT/order differs"));
        }
        let set = Self {
            symbol: s.symbol,
            stf: s.stf,
            decision_at: s.decision_at,
            a_s: a,
            scales: s.scales,
            mo1: s.mo1,
            views,
            excluded: s.excluded,
            overlays,
        };
        set.validate_invariants()?;
        Ok(set)
    }
}
