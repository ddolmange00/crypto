//! Checked DTO restoration borrows authenticated original providers; it never advances LiqMapRunner.
use super::snapshot::EvaluatedContextSnapshot;
use super::*;
use crate::dump::DumpError;
use crate::replay::context::data_axes::read_data_axes;
use crate::replay::driver::ScenarioDriver;
use crypto_map::liquidation::input_view::LiqInputView;
use crypto_map::liquidation::{LiqAccumulatorSnapshot, LiqInputs, LiqMapPolicy, LiqRunnerSnapshot};

fn require(ok: bool, rule: &'static str) -> Result<(), DumpError> {
    if ok {
        Ok(())
    } else {
        Err(DumpError::History(format!("evaluated context: {rule}")))
    }
}

impl EvaluatedContext {
    pub(in crate::replay::driver) fn validate_time(&self, at: Ts) -> Result<(), DumpError> {
        require(self.assessed_at <= at, "future assessment")?;
        let assessed = self.assessed_at;
        require(
            [
                self.macro_regime.map(|v| v.available_at),
                self.macro_surprise.map(|v| v.available_at),
                self.vol_regime.map(|v| v.available_at),
                self.gamma.map(|v| v.available_at),
                self.cross_venue.map(|v| v.available_at),
                self.data_axes.sentiment.map(|v| v.available_at),
                self.data_axes.liquidity.map(|v| v.available_at),
                self.data_axes.cot.map(|v| v.available_at),
                self.data_axes.oi_aggregate.map(|v| v.available_at),
            ]
            .into_iter()
            .flatten()
            .all(|available| available <= assessed),
            "future native reading",
        )?;
        require(
            self.text
                .as_ref()
                .is_none_or(|text| text.available_at <= assessed && assessed < text.expires_at),
            "selected text not active at assessment",
        )?;
        if let Some(liquidation) = &self.liquidation {
            validate_liquidation(liquidation, assessed)?;
        }
        Ok(())
    }
}

fn validate_liquidation(value: &LiqMapSnapshot, assessed: Ts) -> Result<(), DumpError> {
    let epoch_us = LiqMapPolicy::INITIAL.epoch.0;
    let epoch = i128::from(assessed.0).div_euclid(i128::from(epoch_us)) * i128::from(epoch_us)
        - i128::from(epoch_us);
    require(
        value.at == assessed
            && value.available_at <= assessed
            && i128::from(value.epoch.0) == epoch
            && value.available_at >= value.epoch
            && value.bucket_width.0 > 0
            && value.intervals_with_oi <= value.intervals
            && value.intervals_with_venue <= value.intervals,
        "liquidation time/grid/counters invalid",
    )?;
    let width = value.bucket_width.0;
    let mut previous = None;
    let mut mass = 0i128;
    for bucket in &value.buckets {
        require(
            bucket.lo.0 >= 0
                && bucket.lo.0.rem_euclid(width) == 0
                && bucket.lo.0.checked_add(width) == Some(bucket.hi.0)
                && previous.is_none_or(|lo| lo < bucket.lo.0)
                && bucket.long_liq.0 >= 0
                && bucket.short_liq.0 >= 0,
            "liquidation bucket order/grid/mass invalid",
        )?;
        let total = bucket.long_liq.0.checked_add(bucket.short_liq.0);
        require(
            total.is_some_and(|total| total > 0),
            "liquidation bucket mass invalid",
        )?;
        mass = mass
            .checked_add(
                total
                    .ok_or_else(|| DumpError::History("evaluated context mass overflow".into()))?,
            )
            .ok_or_else(|| DumpError::History("evaluated context mass overflow".into()))?;
        previous = Some(bucket.lo.0);
    }
    require(
        mass.checked_mul(1_000_000_000).is_some(),
        "liquidation native arithmetic overflow",
    )
}

fn validate_visible_buckets(
    snapshot: &LiqMapSnapshot,
    accumulator: &LiqAccumulatorSnapshot,
    inputs: LiqInputView<'_>,
) -> Result<(), DumpError> {
    let width = accumulator.width.unwrap_or(1);
    require(width > 0, "liquidation native width invalid")?;
    let width_wide = i128::from(width);
    let half = width_wide / 2;
    let mut long_before = i128::MAX;
    let mut short_after = i128::MIN;
    let mut available = accumulator.processed_admitted;
    // The native read view only consumes trailing minutes. Validate its remaining membership
    // through the same directional midpoint rule; no decay, exposure or runner step is repeated.
    for minute in inputs.minutes(accumulator.processed_end, Ts(i64::MAX)) {
        if minute.admitted_at > snapshot.at {
            break;
        }
        long_before = long_before
            .min((i128::from(minute.low.0) - half + width_wide - 1).div_euclid(width_wide));
        short_after = short_after.max((i128::from(minute.high.0) - half).div_euclid(width_wide));
        available = available.max(minute.admitted_at);
    }
    require(
        snapshot.available_at == available,
        "liquidation native availability differs",
    )?;
    validate_bucket_union(snapshot, accumulator, long_before, short_after)
}

fn validate_bucket_union(
    snapshot: &LiqMapSnapshot,
    accumulator: &LiqAccumulatorSnapshot,
    long_before: i128,
    short_after: i128,
) -> Result<(), DumpError> {
    let width = snapshot.bucket_width.0;
    let mut long = accumulator
        .long
        .iter()
        .filter(|row| i128::from(row.0) < long_before)
        .peekable();
    let mut short = accumulator
        .short
        .iter()
        .filter(|row| i128::from(row.0) > short_after)
        .peekable();
    let mut saved = snapshot.buckets.iter();
    while let Some(key) = long
        .peek()
        .map(|row| row.0)
        .into_iter()
        .chain(short.peek().map(|row| row.0))
        .min()
    {
        let long_mass = if long.peek().is_some_and(|row| row.0 == key) {
            long.next().map_or(0, |row| row.1.0)
        } else {
            0
        };
        let short_mass = if short.peek().is_some_and(|row| row.0 == key) {
            short.next().map_or(0, |row| row.1.0)
        } else {
            0
        };
        require(
            saved.next().is_some_and(|bucket| {
                bucket.lo.0 / width == key
                    && bucket.long_liq.0 == long_mass
                    && bucket.short_liq.0 == short_mass
            }),
            "liquidation native bucket membership/mass differs",
        )?;
    }
    require(saved.next().is_none(), "extra liquidation native bucket")
}

fn validate_runner(
    value: &EvaluatedContext,
    runner: Option<&LiqRunnerSnapshot>,
    inputs: LiqInputView<'_>,
) -> Result<(), DumpError> {
    if let Some(runner) = runner {
        require(
            runner
                .last_read
                .is_some_and(|read| value.assessed_at <= read),
            "native liquidation cursor precedes assessment",
        )?;
        if runner.last_read == Some(value.assessed_at) {
            let epoch_us = LiqMapPolicy::INITIAL.epoch.0;
            let epoch = i128::from(value.assessed_at.0).div_euclid(i128::from(epoch_us))
                * i128::from(epoch_us)
                - i128::from(epoch_us);
            let accumulator = runner
                .accumulators
                .iter()
                .find(|a| i128::from(a.epoch.0) == epoch);
            require(
                value.liquidation.is_some() == accumulator.is_some(),
                "liquidation covered epoch differs",
            )?;
            if let (Some(snapshot), Some(accumulator)) = (&value.liquidation, accumulator) {
                require(
                    snapshot.bucket_width.0 == accumulator.width.unwrap_or(1)
                        && snapshot.intervals == accumulator.intervals
                        && snapshot.intervals_with_oi == accumulator.intervals_with_oi
                        && snapshot.intervals_with_venue == accumulator.intervals_with_venue,
                    "liquidation native accumulator differs",
                )?;
                validate_visible_buckets(snapshot, accumulator, inputs)?;
            }
        }
    } else {
        require(
            value.liquidation.is_none(),
            "liquidation result without native owner",
        )?;
    }
    Ok(())
}

impl ScenarioDriver<'_> {
    pub(in crate::replay::driver) fn restore_evaluated_context(
        &self,
        saved: EvaluatedContextSnapshot,
        at: Ts,
        runner: Option<&LiqRunnerSnapshot>,
        native: &LiqInputs,
    ) -> Result<EvaluatedContext, DumpError> {
        let value: EvaluatedContext = saved.into();
        value.validate_time(at)?;
        require(
            value.evidence_fed == self.settings.switches.is_feed_on(),
            "evidence switch differs",
        )?;
        require(
            value
                .liquidation
                .as_ref()
                .is_none_or(|v| v.symbol == self.settings.symbol),
            "foreign liquidation symbol",
        )?;
        let empty_seed = LiqInputs::default();
        let seed = self
            .settings
            .context
            .liquidation
            .as_ref()
            .map_or(&empty_seed, |series| &series.inputs);
        validate_runner(
            &value,
            runner,
            LiqInputView::with_native(seed, native, value.assessed_at),
        )?;
        let assessed = value.assessed_at;
        // Immutable source authentication is the enclosing KernelStateBinding contract. These
        // pure checks reject altered decoded outcomes; no projection or Liq owner is re-run.
        require(
            value.macro_regime == self.settings.macro_ctx.read_regime(assessed)
                && value.macro_surprise == self.settings.macro_ctx.read_surprise(assessed)
                && value.vol_regime
                    == self
                        .settings
                        .options_ctx
                        .read_vol_regime(self.settings.symbol, assessed)
                && value.gamma
                    == self
                        .settings
                        .options_ctx
                        .read_gamma(self.settings.symbol, assessed)
                && value.cross_venue
                    == self
                        .settings
                        .cross_venue_ctx
                        .read(self.settings.symbol, assessed)
                && value.data_axes
                    == read_data_axes(
                        &self.settings.macro_ctx.data_axes,
                        self.settings.cross_venue_ctx.oi_aggregate.as_ref(),
                        self.settings.switches,
                        self.settings.symbol,
                        assessed,
                    ),
            "native immutable reading differs",
        )?;
        let selected = self
            .settings
            .text_ctx
            .read_active_selection(self.settings.symbol, assessed)
            .map(EvaluatedText::capture);
        require(
            value.text == selected,
            "original selected text row/hash/availability differs",
        )?;
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::num::{Money, Px, Vol};
    use crypto_domain::symbol::Symbol;
    use crypto_map::liquidation::{LiqMapRunner, LiqMinute, LiqOiPoint};

    #[test]
    fn native_trailing_consumption_requires_complete_reencoded_bucket_membership()
    -> Result<(), Box<dyn std::error::Error>> {
        let minute_us = 60_000_000;
        let week = LiqMapPolicy::INITIAL.epoch.0;
        let price = 100_000 * 100_000_000;
        let bar = |open, low| LiqMinute {
            open_time: Ts(open),
            admitted_at: Ts(open + minute_us),
            high: Px(price + 5 * 100_000_000),
            low: Px(low),
            volume: Vol(100_000_000),
            quote_volume: Vol(i128::from(price)),
            taker_buy_quote: Vol(i128::from(price) * 7 / 10),
        };
        let seed = LiqInputs {
            minutes: vec![bar(week - 5 * minute_us, price - 5 * 100_000_000)],
            oi: [(0, 1_000), (week - 5 * minute_us, 1_000), (week, 1_010)]
                .into_iter()
                .map(|(at, coins)| LiqOiPoint {
                    at: Ts(at),
                    admitted_at: Ts(at),
                    open_interest: Vol(i128::from(coins) * 100_000_000),
                })
                .collect(),
            ..LiqInputs::default()
        };
        let native = LiqInputs {
            minutes: vec![bar(week, 95_000 * 100_000_000)],
            ..LiqInputs::default()
        };
        let assessed = Ts(week + minute_us);
        let mut owner = LiqMapRunner::new(Symbol::BTC, LiqMapPolicy::INITIAL, seed.clone(), Ts(0))?;
        let result = owner
            .read_snapshot_with_inputs(assessed, &native)?
            .ok_or("actual native covered epoch")?;
        let saved = owner.capture_snapshot_checked(assessed)?;
        let accumulator = saved.accumulators.first().ok_or("actual accumulator")?;
        assert!(result.buckets.len() > 1);
        assert!(
            accumulator.long.iter().any(|(key, mass)| {
                result.buckets.iter().all(|bucket| {
                    bucket.lo.0 / result.bucket_width.0 != *key || bucket.long_liq != *mass
                })
            }),
            "actual trailing minute consumes sealed long-side mass"
        );
        let value = EvaluatedContext {
            assessed_at: assessed,
            evidence_fed: true,
            liquidation: Some(result),
            macro_regime: None,
            macro_surprise: None,
            vol_regime: None,
            gamma: None,
            cross_venue: None,
            data_axes: DataAxisReadings::default(),
            text: None,
        };
        let inputs = LiqInputView::with_native(&seed, &native, assessed);
        value.validate_time(assessed)?;
        validate_runner(&value, Some(&saved), inputs)?;
        // Valid typed re-encoding cannot turn the complete native union into a legal subset.
        let mut omitted = EvaluatedContextSnapshot::from(&value);
        omitted
            .liquidation
            .as_mut()
            .ok_or("saved map")?
            .buckets
            .remove(0);
        let omitted: EvaluatedContext = omitted.into();
        omitted.validate_time(assessed)?;
        assert!(validate_runner(&omitted, Some(&saved), inputs).is_err());
        let mut changed = value.clone();
        let map = changed.liquidation.as_mut().ok_or("native map")?;
        map.buckets[0].long_liq = Money(map.buckets[0].long_liq.0 + 1);
        assert!(validate_runner(&changed, Some(&saved), inputs).is_err());
        let mut changed = value;
        changed
            .liquidation
            .as_mut()
            .ok_or("native map")?
            .available_at = Ts(week);
        assert!(validate_runner(&changed, Some(&saved), inputs).is_err());
        Ok(())
    }
}
