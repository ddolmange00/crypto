//! Same-bar order of fill, stop and take-profit (PB-CORE note "`ORDER_AMBIGUOUS`는 같은 1m 봉 안의
//! 체결·stop 순서에만 쓰며 stop이 먼저다 … 유리한 경로를 가정하지 않는다"; T10). The fill model
//! (crypto-shadow) decides what a bar reached; this function decides what that means.
use crypto_domain::time::Tf;
use crypto_domain::trigger::Ambiguity;

/// What one bar reached for one order and its protection (each flag from the fill model).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SameBarReach {
    /// The resting entry limit was reached.
    pub fill: bool,
    /// The stop / emergency line was reached.
    pub stop: bool,
    /// The take-profit was reached.
    pub take_profit: bool,
}

/// Outcome of the bar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SameBarOrder {
    pub filled: bool,
    pub stopped: bool,
    pub take_profit: bool,
    pub ambiguity: Option<Ambiguity>,
}

/// T10 on one bar of `tf` for a position `holding` before the bar:
/// - only a 1m bar can fill; a coarser range bar has no fill (event time = bar close, PB-CORE);
/// - the stop applies to whatever is held during the bar, a fill in the bar included, and beats a
///   take-profit reached in the same bar;
/// - `take_profit` applies to the quantity held before the bar only: a quantity filled in the bar
///   is never credited a take-profit in the same bar (no low entry → high exit);
/// - `ORDER_AMBIGUOUS` is recorded whenever a 1m bar reached two of the three, or a coarser bar
///   reached both stop and take-profit of a held position.
pub fn evaluate_same_bar_order(tf: Tf, reach: SameBarReach, holding: bool) -> SameBarOrder {
    let filled = tf == Tf::M1 && reach.fill;
    let exposed = holding || filled;
    let stopped = exposed && reach.stop;
    let take_profit = holding && reach.take_profit && !stopped;
    let reached = [filled, reach.stop && exposed, reach.take_profit && exposed];
    let ambiguous = reached.iter().filter(|flag| **flag).count() >= 2;
    SameBarOrder {
        filled,
        stopped,
        take_profit,
        ambiguity: ambiguous.then_some(Ambiguity::OrderAmbiguous),
    }
}
