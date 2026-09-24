//! Neumaier-compensated float summation — the one summation the map kernel uses for statistics
//! (ATR seed, volume-profile means). It is exactly CPython 3.12+ `sum()` over floats with the
//! default int `0` start (`Python/bltinmodule.c` `builtin_sum_impl`): the first item is taken as
//! is, the rest is Neumaier-compensated and the compensation is added once at the end when it is
//! non-zero and finite. Arm A computes these statistics with Python `sum()`, so the two sides agree
//! bit for bit on the same inputs (C30-05). Only ARCHITECTURE.md §5-4 operations.

/// Compensated sum of `values`; `0.0` for no items.
pub fn compute_neumaier_sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let mut items = values.into_iter();
    let Some(first) = items.next() else {
        return 0.0;
    };
    let mut total = first;
    let mut compensation = 0.0_f64;
    for value in items {
        let next = total + value;
        if total.abs() >= value.abs() {
            compensation += (total - next) + value;
        } else {
            compensation += (value - next) + total;
        }
        total = next;
    }
    if compensation.is_finite() && compensation.abs() > 0.0 {
        total += compensation;
    }
    total
}
