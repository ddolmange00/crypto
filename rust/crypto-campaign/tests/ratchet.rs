//! Protection two lines, structural ratchet and no-retreat CAS (PLAN I30 C70-03; STRATEGY §6 MGMT-05
//! · MGMT-02; §9 EXEC-00 3 · 4; T31 T32 T103 T130 + the no-retreat property). Prices in cents.
use crypto_campaign::ratchet::close_stop::{
    CancelScope, CloseStopVerdict, ExitStep, build_exit_steps, evaluate_close_stop,
};
use crypto_campaign::ratchet::{
    PendingRealtimeStop, ProtectionLine, RatchetGeometry, RatchetOutcome, RatchetSource,
    RealtimeApply, apply_realtime_stop, ratchet_close_stop,
};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{Dur, Px, Qty, Rate, Ts};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, StopLine,
};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;

/// Cents → e8 price.
fn c(cents: i64) -> Px {
    Px(cents * 1_000_000)
}

/// 2026-09-26 00:00 UTC, a 1H (and 1m) boundary.
const T0: Ts = Ts(1_790_380_800_000_000);

fn at_minutes(minutes: i64) -> Ts {
    Ts(T0.0 + minutes * Dur::MINUTE.0)
}

/// ε 0.25, A_pin 2.0 → E_rt buffer 0.5·A_pin = 1.00, tick 0.01.
fn geometry(side: Side) -> RatchetGeometry {
    RatchetGeometry {
        side,
        eps: c(25),
        a_pin: 2.0,
        emergency_m: Rate(50_000_000),
        trail_emergency_m: Rate(50_000_000),
        average_entry: None,
        tick: c(1),
    }
}

/// Fresh protection: `E_rt` at `e_rt` (version 0), no `S_close`.
fn protection(side: Side, e_rt: Px) -> Result<ProtectionState, String> {
    ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CampaignId(7),
        side,
        close_stop: None,
        realtime_stop: StopLine {
            px: e_rt,
            version: 0,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::MarkOfficial,
    })
    .map_err(|e| e.to_string())
}

type Tightened = (ProtectionState, StopLine, Option<PendingRealtimeStop>);

fn tightened(outcome: RatchetOutcome) -> Result<Tightened, String> {
    match outcome {
        RatchetOutcome::Tightened {
            state,
            close_stop,
            realtime,
        } => Ok((state, close_stop, realtime)),
        other => Err(format!("expected Tightened, got {other:?}")),
    }
}

/// T103: long from 100.00 with E 95.00, price +0.7R; a new k_trail HL at 101.00 ratchets
/// `S_close` to 100.75 (HL − ε) with no R threshold anywhere; the E_rt candidate 99.75 waits for the
/// next 1m boundary.
#[test]
fn t103_new_hl_at_plus_0_7r_ratchets_without_proof_r() {
    let state = protection(Side::Long, c(9500)).unwrap();
    let decided_at = at_minutes(60);
    let outcome = ratchet_close_stop(
        &state,
        &[RatchetSource::TrailSwing { swing: c(10100) }],
        &geometry(Side::Long),
        0,
        decided_at,
    )
    .unwrap();
    let (next, close_stop, realtime) = tightened(outcome).unwrap();
    assert_eq!(
        close_stop,
        StopLine {
            px: c(10075),
            version: 1
        }
    );
    assert_eq!(next.close_stop, Some(close_stop));
    assert_eq!(
        next.realtime_stop, state.realtime_stop,
        "E_rt not applied at the decision"
    );
    assert_eq!(
        realtime,
        Some(PendingRealtimeStop {
            px: c(9975),
            expected_version: 0,
            effective_from: at_minutes(61),
        })
    );
}

/// MGMT-02 한 봉 다중 관통: T and T+1 accepted in one bar → `S` = the higher `T.lo − ε`, one bump;
/// short mirror uses `T.hi + ε` and the lower line wins.
#[test]
fn multi_zone_accept_takes_the_most_protective_edge_on_both_sides() {
    let long = ratchet_close_stop(
        &protection(Side::Long, c(9500)).unwrap(),
        &[
            RatchetSource::TAccept {
                zone: ZoneBand {
                    lo: c(10400),
                    hi: c(10500),
                },
            },
            RatchetSource::TAccept {
                zone: ZoneBand {
                    lo: c(10800),
                    hi: c(10900),
                },
            },
        ],
        &geometry(Side::Long),
        0,
        at_minutes(60),
    )
    .unwrap();
    assert_eq!(
        tightened(long).unwrap().1,
        StopLine {
            px: c(10775),
            version: 1
        }
    );

    let short = ratchet_close_stop(
        &protection(Side::Short, c(10500)).unwrap(),
        &[
            RatchetSource::TAccept {
                zone: ZoneBand {
                    lo: c(9500),
                    hi: c(9600),
                },
            },
            RatchetSource::Promote {
                zone: ZoneBand {
                    lo: c(9100),
                    hi: c(9200),
                },
            },
        ],
        &geometry(Side::Short),
        0,
        at_minutes(60),
    )
    .unwrap();
    let (_, close_stop, realtime) = tightened(short).unwrap();
    assert_eq!(
        close_stop,
        StopLine {
            px: c(9225),
            version: 1
        }
    );
    assert_eq!(realtime.map(|pending| pending.px), Some(c(9325)));
}

/// T31: a 15m close below the zone and below `S_close` with the sTF close inside is no breach;
/// only an sTF close beyond `S_close` is (strictly beyond).
#[test]
fn t31_only_an_stf_close_beyond_s_close_breaches() {
    let line = Some(StopLine {
        px: c(10075),
        version: 1,
    });
    let inventory = Qty(100_000_000);
    let verdict = |tf, close| evaluate_close_stop(Side::Long, line, tf, Tf::H1, close, inventory);
    assert_eq!(verdict(Tf::M15, c(9990)), CloseStopVerdict::NotStfBar);
    assert_eq!(verdict(Tf::H1, c(10120)), CloseStopVerdict::Held);
    assert_eq!(verdict(Tf::H1, c(10075)), CloseStopVerdict::Held);
    assert_eq!(verdict(Tf::H1, c(10074)), CloseStopVerdict::Breached);
    assert_eq!(
        evaluate_close_stop(Side::Long, None, Tf::H1, Tf::H1, c(9000), inventory),
        CloseStopVerdict::NoLine
    );
}

/// T32: a thesis exit cancels the increase orders first, then exits reduce-only; nothing to re-arm
/// after a full exit. KILL_FLATTEN cancels every order; a REDUCE re-arms protection for the rest.
#[test]
fn t32_exit_cancels_increase_orders_before_the_reduce_only_exit() {
    assert_eq!(
        build_exit_steps(CancelScope::IncreaseOnly, Qty(0)),
        vec![
            ExitStep::Cancel(CancelScope::IncreaseOnly),
            ExitStep::ReduceOnlyExit
        ]
    );
    assert_eq!(
        build_exit_steps(CancelScope::All, Qty(0)),
        vec![ExitStep::Cancel(CancelScope::All), ExitStep::ReduceOnlyExit]
    );
    assert_eq!(
        build_exit_steps(CancelScope::IncreaseOnly, Qty(40_000_000)).last(),
        Some(&ExitStep::RearmProtection)
    );
}

/// T130: at one 1m boundary the E_rt breach fills first (kernel ③) and the sTF close beyond
/// `S_close` then meets no inventory (no-op). The E_rt raised by the ratchet decided at that
/// boundary applies only from the next minute, and a stale pending update never lands.
#[test]
fn t130_protection_first_then_r6_no_op_and_e_rt_from_next_minute() {
    let boundary = at_minutes(120);
    let line = Some(StopLine {
        px: c(10075),
        version: 1,
    });
    assert_eq!(
        evaluate_close_stop(Side::Long, line, Tf::H1, Tf::H1, c(10000), Qty(0)),
        CloseStopVerdict::NoInventory
    );

    let state = protection(Side::Long, c(9500)).unwrap();
    let outcome = ratchet_close_stop(
        &state,
        &[RatchetSource::TrailSwing { swing: c(10100) }],
        &geometry(Side::Long),
        0,
        boundary,
    )
    .unwrap();
    let (next, _, realtime) = tightened(outcome).unwrap();
    let pending = realtime.unwrap();
    assert_eq!(
        apply_realtime_stop(&next, &pending, boundary).unwrap(),
        RealtimeApply::NotYetEffective {
            effective_from: at_minutes(121)
        }
    );
    let applied = match apply_realtime_stop(&next, &pending, at_minutes(121)).unwrap() {
        RealtimeApply::Applied(applied) => applied,
        other => panic!("{other:?}"),
    };
    assert_eq!(
        applied.realtime_stop,
        StopLine {
            px: c(9975),
            version: 1
        }
    );
    assert_eq!(
        apply_realtime_stop(&applied, &pending, at_minutes(122)).unwrap(),
        RealtimeApply::Stale {
            expected: 0,
            current: 1
        }
    );
}

/// Deterministic xorshift64* (no dependency).
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, n: u64) -> i64 {
        (self.next() % n) as i64
    }
}

fn random_source(rng: &mut Rng) -> RatchetSource {
    let hi = |lo: Px| Px(lo.0 + c(50).0);
    let level = c(9000 + rng.below(2000));
    match rng.below(4) {
        0 => RatchetSource::TrailSwing { swing: level },
        1 => RatchetSource::TAccept {
            zone: ZoneBand {
                lo: level,
                hi: hi(level),
            },
        },
        2 => RatchetSource::Promote {
            zone: ZoneBand {
                lo: level,
                hi: hi(level),
            },
        },
        _ => RatchetSource::RuleC { candidate: level },
    }
}

fn is_looser(side: Side, new: Px, old: Px) -> bool {
    match side {
        Side::Long => new < old,
        Side::Short => new > old,
    }
}

/// Property: any sequence of ratchet requests (random sources, versions sometimes stale, pending
/// E_rt applied at random minutes) never loosens either line, versions only grow, and a stale
/// version is always refused with the state unchanged.
#[test]
fn no_retreat_property_any_request_sequence_never_loosens_either_line() {
    let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
    for run in 0..400 {
        let side = if run % 2 == 0 {
            Side::Long
        } else {
            Side::Short
        };
        let start = if side == Side::Long {
            c(8500)
        } else {
            c(11500)
        };
        let mut state = protection(side, start).unwrap();
        let mut pending: Vec<PendingRealtimeStop> = Vec::new();
        for step in 0..60 {
            let now = at_minutes(step * 7 + rng.below(7));
            let before = state;
            let current = state.close_stop.map_or(0, |line| line.version);
            let stale = rng.below(4) == 0;
            let expected = if stale {
                current + 1 + rng.below(3) as u64
            } else {
                current
            };
            let sources: Vec<RatchetSource> =
                (0..rng.below(3)).map(|_| random_source(&mut rng)).collect();
            let outcome =
                ratchet_close_stop(&state, &sources, &geometry(side), expected, now).unwrap();
            match outcome {
                RatchetOutcome::Tightened {
                    state: next,
                    realtime,
                    ..
                } => {
                    assert!(!stale, "a stale version never tightens");
                    state = next;
                    pending.extend(realtime);
                }
                RatchetOutcome::Stale { line, .. } => {
                    assert!(stale && !sources.is_empty());
                    assert_eq!(line, ProtectionLine::Close);
                }
                RatchetOutcome::NoCandidate => assert!(sources.is_empty()),
                RatchetOutcome::NoImprovement { .. } => assert!(!stale),
            }
            if !pending.is_empty() && rng.below(2) == 0 {
                let index = rng.below(pending.len() as u64) as usize;
                let update = pending.remove(index);
                let apply_at = at_minutes(step * 7 + rng.below(9));
                match apply_realtime_stop(&state, &update, apply_at).unwrap() {
                    RealtimeApply::Applied(next) => {
                        assert!(apply_at >= update.effective_from);
                        assert_eq!(update.expected_version, state.realtime_stop.version);
                        state = next;
                    }
                    RealtimeApply::Stale { expected, current } => assert_ne!(expected, current),
                    RealtimeApply::NotYetEffective { .. } | RealtimeApply::NoImprovement => {}
                }
            }
            if let (Some(old), Some(new)) = (before.close_stop, state.close_stop) {
                assert!(!is_looser(side, new.px, old.px), "S_close loosened");
                assert!(new.version >= old.version);
            }
            assert!(before.close_stop.is_none() || state.close_stop.is_some());
            assert!(
                !is_looser(side, state.realtime_stop.px, before.realtime_stop.px),
                "E_rt loosened"
            );
            assert!(state.realtime_stop.version >= before.realtime_stop.version);
        }
    }
}

/// D-62 ②: long from 100.00 (E_rt 95.00), A_pin 2.00, emergency_m 0.1, trail_emergency_m 0.25.
/// A new HL at 99.00 keeps `S_close` 98.75 below the average entry: buffer 0.1·A = 0.20 → E_rt
/// 98.55. A later HL at 102.00 lifts `S_close` to 101.75, beyond the average entry: buffer
/// 0.25·A = 0.50 → E_rt 101.25. With S_close beyond the entry but a wider buffer that would lower
/// E_rt (S_close 98.80 in profit of an entry 98.70, E_rt already 98.50), no E_rt update is pending.
#[test]
fn d62_trailing_buffer_widens_only_on_the_profit_side_and_never_retreats() {
    let trail_geometry = |average: Option<Px>| RatchetGeometry {
        emergency_m: Rate(10_000_000),
        trail_emergency_m: Rate(25_000_000),
        average_entry: average,
        ..geometry(Side::Long)
    };
    let state = protection(Side::Long, c(9500)).unwrap();
    let below = ratchet_close_stop(
        &state,
        &[RatchetSource::TrailSwing { swing: c(9900) }],
        &trail_geometry(Some(c(10000))),
        0,
        at_minutes(60),
    )
    .unwrap();
    let (next, close_stop, realtime) = tightened(below).unwrap();
    assert_eq!(close_stop.px, c(9875));
    assert_eq!(realtime.map(|r| r.px), Some(c(9855)), "loss side: 0.1·A");
    let above = ratchet_close_stop(
        &next,
        &[RatchetSource::TrailSwing { swing: c(10200) }],
        &trail_geometry(Some(c(10000))),
        close_stop.version,
        at_minutes(120),
    )
    .unwrap();
    let (_, close_stop, realtime) = tightened(above).unwrap();
    assert_eq!(close_stop.px, c(10175));
    assert_eq!(realtime.map(|r| r.px), Some(c(10125)), "profit side: 0.25·A");

    let tight = protection(Side::Long, c(9850)).unwrap();
    let wider = ratchet_close_stop(
        &tight,
        &[RatchetSource::RuleC { candidate: c(9880) }],
        &trail_geometry(Some(c(9870))),
        0,
        at_minutes(60),
    )
    .unwrap();
    let (_, close_stop, realtime) = tightened(wider).unwrap();
    assert_eq!(close_stop.px, c(9880));
    assert_eq!(realtime, None, "98.80 − 0.50 = 98.30 < E_rt 98.50: the old E_rt stays");
}
