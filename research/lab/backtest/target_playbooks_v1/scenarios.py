"""Sequence compiler: never fills missing steps or converts signal to an order."""
from dataclasses import dataclass, field
from hashlib import sha256
from .catalog import Policy, Spec
from .models import Event, Scenario


@dataclass
class Track:
    first: Event
    last: Event
    events: list[Event] = field(default_factory=list)


class ScenarioEngine:
    def __init__(self, spec: Spec, policy: Policy = Policy()):
        self.spec, self.policy = spec, policy
        self.tracks: dict[tuple, Track] = {}
        self.seen: set[str] = set()
        self.consumed: set[tuple] = set()
        self.rejections: list[tuple[str, str]] = []

    def reject(self, event: Event, reason: str):
        self.rejections.append((event.event_id, reason))
        return None

    def on_event(self, e: Event, as_of: int) -> Scenario | None:
        if e.available_at > as_of:
            return self.reject(e, 'FUTURE_EVENT')
        if e.ambiguous:
            return self.reject(e, 'ORDER_AMBIGUOUS')
        if e.event_id in self.seen:
            return None
        self.seen.add(e.event_id)
        if self.spec.side and e.side != self.spec.side:
            return self.reject(e, 'UNSUPPORTED_SIDE')
        key = (e.symbol, e.side, e.opportunity_id, e.level_id)
        if e.kind == 'INVALIDATE':
            self.tracks.pop(key, None)
            self.consumed.add(key)
            return None
        if key in self.consumed:
            return self.reject(e, 'OPPORTUNITY_CONSUMED')
        track = self.tracks.get(key)
        if track and as_of - track.first.available_at > self.policy.ttl_seconds:
            self.tracks.pop(key)
            self.consumed.add(key)
            return self.reject(e, 'EXPIRED')
        cursor = len(track.events) if track else 0
        if e.kind != self.spec.sequence[cursor]:
            return None
        if track and e.observed_at <= track.last.observed_at:
            return self.reject(e, 'SEQUENCE_NOT_STRICTLY_LATER')
        if track and (e.invalidation != track.first.invalidation or e.anchor != track.first.anchor):
            return self.reject(e, 'ANCHOR_MIGRATION')
        if track is None:
            track = Track(e, e)
            self.tracks[key] = track
        track.events.append(e)
        track.last = e
        if len(track.events) < len(self.spec.sequence):
            return None
        self.tracks.pop(key)
        self.consumed.add(key)
        missing = [k for k, u in self.spec.required if k not in e.facts or not e.facts[k].usable(as_of, u)]
        if missing:
            return self.reject(e, 'DATA_UNAVAILABLE:' + ','.join(missing))
        if not self.context_ok(e):
            return self.reject(e, 'CONTEXT_NOT_QUALIFIED')
        reference = e.entry_price if e.entry_price is not None else e.anchor
        if e.side * (reference - e.invalidation) <= 0:
            return self.reject(e, 'INVALID_STOP_SIDE')
        if e.target is not None and e.side * (e.target - reference) <= 0:
            return self.reject(e, 'TARGET_ALREADY_PASSED')
        ids = tuple(x.event_id for x in track.events)
        sid = sha256((self.spec.id + '|' + '|'.join(ids)).encode()).hexdigest()[:24]
        width = reference * self.policy.entry_band_bps / 10000
        return Scenario(sid, self.spec.id, e.opportunity_id, e.symbol, e.side,
                        as_of, as_of + self.policy.ttl_seconds, reference - width,
                        reference + width, e.invalidation, e.invalidation,
                        e.target, ids, e.level_id)

    def context_ok(self, e: Event) -> bool:
        v = {k: x.value for k, x in e.facts.items()}
        if self.spec.id == 'A':
            return v['first_retest'] == 1
        if self.spec.id == 'PB06':
            return (v['event_strength'] >= self.policy.event_strength_min
                    and v['lookup_valid'] == v['blackout_clear'] == 1)
        if self.spec.id == 'C':
            return v['residual_z'] >= self.policy.rs_min_z and v['beta_pit'] == v['market_recovered'] == 1
        if self.spec.id == 'D':
            return (v['funding_z'] <= self.policy.funding_max_z and v['basis_bps'] <= 0
                    and v['spot_hold'] == v['spot_break'] == 1)
        return True
