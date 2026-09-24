//! `maintain --plan --json`: the storage plan as one JSON document (desk SCR-06). Field names are
//! English snake_case, byte counts are integers (no float anywhere), object keys come out sorted
//! (serde_json without `preserve_order`), arrays keep the plan order. Exit code and content are
//! those of the text report.
use serde_json::{Value, json};

use super::{ArchivePlan, Plan, RowPlan, ZonePlan, build_usage_status};

pub fn build_plan_json(plan: &Plan) -> Value {
    let summary = plan.summary();
    let budget = plan.budget_usage();
    json!({
        "policy_id": plan.policy_id,
        "clean": plan.is_clean(),
        "summary": {
            "unbounded": summary.unbounded,
            "unowned": summary.unowned,
            "no_consumer": summary.no_consumer,
            "arch_mismatch": summary.arch_mismatch,
            "overrides": summary.overrides,
            "exempt": summary.exempt,
            "unattributed_bytes": summary.unattributed_bytes,
            "other_defects": plan.other_defects().count(),
        },
        "budget": {
            "cap_bytes": plan.budget_total,
            "used_bytes": budget.used,
            "partial": budget.partial,
            "status": build_usage_status(budget.used, plan.budget_total, budget.partial),
        },
        "rows": plan.rows.iter().map(|row| build_row_json(plan, row)).collect::<Vec<_>>(),
        "zones": plan.zones.iter().map(build_zone_json).collect::<Vec<_>>(),
        "archives": plan.archives.iter().map(build_archive_json).collect::<Vec<_>>(),
        "unattributed": {
            "bytes": plan.unattributed.bytes,
            "entries": plan
                .unattributed
                .entries
                .iter()
                .map(|(path, bytes)| json!({"path": path, "bytes": bytes}))
                .collect::<Vec<_>>(),
            "links": plan.unattributed.links,
        },
        "defects": plan
            .defects
            .iter()
            .map(|defect| {
                json!({
                    "subject": defect.subject,
                    "code": defect.kind.code(),
                    "detail": defect.to_string(),
                })
            })
            .collect::<Vec<_>>(),
        "arch_mismatches": plan
            .arch_mismatches
            .iter()
            .map(|mismatch| json!({"store_id": mismatch.store_id(), "detail": mismatch.to_string()}))
            .collect::<Vec<_>>(),
        "arch_overrides": plan
            .arch_overrides
            .iter()
            .map(|arch_override| {
                json!({
                    "store_id": arch_override.id,
                    "arch_class": arch_override.arch,
                    "policy_class": arch_override.policy,
                    "reason": arch_override.reason,
                })
            })
            .collect::<Vec<_>>(),
    })
}

fn build_row_json(plan: &Plan, row: &RowPlan) -> Value {
    json!({
        "id": row.id,
        "name": row.name,
        "class": row.class.as_str(),
        "zone": row.zone,
        "bytes": row.usage.bytes,
        "cap_bytes": row.cap.bytes.map(|bytes| bytes.0),
        "alarm_bytes": row.cap.alarm.map(|bytes| bytes.0),
        "status": row.status.as_str(),
        "consumer_exempt": plan.consumer_exempt.contains(&row.id),
        "unmeasured": row
            .usage
            .unmeasured
            .iter()
            .map(|(location, reason)| json!({"location": location, "reason": reason.as_str()}))
            .collect::<Vec<_>>(),
        "shared": row
            .usage
            .shared
            .iter()
            .map(|(location, owner)| json!({"location": location, "counted_in": owner}))
            .collect::<Vec<_>>(),
    })
}

/// One zone of §3-7 (also the census zone list of `maintain --once --json`).
pub(crate) fn build_zone_json(zone: &ZonePlan) -> Value {
    json!({
        "id": zone.id,
        "name": zone.name,
        "cap_bytes": zone.cap,
        "used_bytes": zone.used,
        "archive_bytes": zone.archive_bytes,
        "partial": zone.partial,
        "status": build_usage_status(zone.used, zone.cap, zone.partial),
        "stores": zone.stores,
    })
}

fn build_archive_json(archive: &ArchivePlan) -> Value {
    json!({
        "store_id": archive.store_id,
        "prefix": archive.prefix,
        "shares": archive
            .shares
            .iter()
            .map(|share| {
                json!({
                    "origin": share.origin,
                    "zone": share.zone,
                    "bytes": share.bytes,
                    "partial": share.partial,
                })
            })
            .collect::<Vec<_>>(),
        "legacy_bytes": archive
            .legacy
            .iter()
            .fold(0u64, |sum, (_, bytes)| sum.saturating_add(*bytes)),
    })
}
