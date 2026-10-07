use super::*;
use crypto_shadow::arms::QueueStatus;

#[test]
fn lost_capability_cannot_reinvent_queue_at_same_price_and_requote_uses_visible_depth() -> TestResult
{
    let arms = all_arms();
    let clear = authority(2, KillMode::Clear)?;
    let depth = book(&[(10_000, 5)], &[(10_001, 4)]);
    let mut order = posted(Some(&depth), &arms)?;
    order.invalidate_queue();
    let kept = order.evaluate_tick(
        &tick(at(1), QuoteBasis::Book(&depth), &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(kept.action, LimitAction::Keep);
    assert_eq!(
        kept.order
            .capture_source(at(1))?
            .fields()
            .arms
            .queue
            .ok_or("queue")?
            .status,
        QueueStatus::Broken
    );
    let changed = book(&[(10_002, 7)], &[(10_003, 4)]);
    let step = kept.order.evaluate_tick(
        &tick(at(2), QuoteBasis::Book(&changed), &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    let source = step.order.capture_source(at(2))?;
    let queue = source.fields().arms.queue.ok_or("new visible queue")?;
    assert_eq!(queue.status, QueueStatus::Active);
    assert_eq!(queue.ahead, qty(7));
    assert_eq!(source.fields().resting_since, at(2));
    Ok(())
}
