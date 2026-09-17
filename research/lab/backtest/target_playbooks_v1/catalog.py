"""Target templates, not the historical eight ACTIVE weapons."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    id: str
    name: str
    family: str
    sequence: tuple[str, ...]
    required: tuple[tuple[str, str], ...] = ()
    target_style: str = 'runner'
    allow_add: bool = True
    side: int = 0


SPECS = (
    Spec('PB01', '추세 눌림·재개', 'PB01', ('TREND', 'PULLBACK', 'LOW_CONFIRMED', 'RESUME')),
    Spec('PB02', '수축 돌파·수용·리테스트', 'PB02', ('COMPRESSION', 'BREAK', 'ACCEPT', 'RETEST')),
    Spec('PB03', '스윕·회복', 'PB03', ('SWEEP', 'RECLAIM', 'LOCAL_CONFIRM'), target_style='structure_exit'),
    Spec('PB04', '균형구간 회귀', 'PB04', ('BALANCE', 'EDGE_TOUCH', 'RECLAIM'), target_style='range_exit', allow_add=False),
    Spec('PB05', '기존 추세 무효화·전환', 'PB05', ('OLD_BREAK', 'OPPOSITE_ACCEPT', 'RETEST')),
    Spec('PB06', '이벤트 후 가격 수용', 'PB06', ('EVENT', 'POST_EVENT_BAR', 'DIRECTION_ACCEPT'),
         (('event_strength', 'ordinal'), ('lookup_valid', 'boolean'), ('blackout_clear', 'boolean')),
         allow_add=False),
    Spec('A', '압축 돌파 첫 눌림', 'PB02', ('COMPRESSION', 'BREAK', 'ACCEPT', 'FIRST_RETEST'),
         (('first_retest', 'boolean'),)),
    Spec('B', '돌파 실패·복귀 후 재탈환 실패', 'PB03', ('OUTSIDE_BREAK', 'BREAK_FAILED', 'RECLAIM', 'FAILED_RETEST'),
         target_style='structure_exit'),
    Spec('C', '역풍을 버틴 상대강도', 'RS', ('MARKET_PULLBACK', 'RS_HOLD', 'MARKET_RECOVERY', 'OWN_BREAK'),
         (('residual_z', 'zscore'), ('beta_pit', 'boolean'), ('market_recovered', 'boolean')), side=1),
    Spec('D', '현물 견조·선물 비관 해소', 'POSITIONING', ('SPOT_HOLD', 'PERP_PESSIMISM', 'SPOT_BREAK', 'PERP_ACCEPT'),
         (('funding_z', 'zscore'), ('basis_bps', 'bps'), ('spot_hold', 'boolean'), ('spot_break', 'boolean')), side=1),
    Spec('E', '과열 붕괴 첫 반등 실패', 'PB05', ('OVERHEAT', 'OLD_BREAK', 'FIRST_BOUNCE', 'BOUNCE_FAILED'), side=-1),
)
REGISTRY = {s.id: s for s in SPECS}


@dataclass(frozen=True)
class Policy:
    """Unverified research seeds, NEVER operational recommendations."""
    ttl_seconds: int = 86400
    intent_ttl_seconds: int = 900
    entry_band_bps: float = 20.0
    fee_bps: float = 5.0
    slippage_bps: float = 2.0
    role_weights: tuple[tuple[str, float], ...] = (('CORE', .40), ('TACTICAL', .35), ('EXPANSION', .25))
    max_adds: int = 2
    add_fraction: float = .25
    max_reentries: int = 1
    event_strength_min: float = 2.0
    rs_min_z: float = 1.0
    funding_max_z: float = -1.0
    min_forward_net: float = 0.0

    def __post_init__(self):
        if abs(sum(w for _, w in self.role_weights) - 1) > 1e-12:
            raise ValueError('ROLE_WEIGHTS_MUST_SUM_TO_ONE')
        if set(r for r, _ in self.role_weights) != {'CORE', 'TACTICAL', 'EXPANSION'}:
            raise ValueError('INVALID_ROLES')
        if any(w <= 0 for _, w in self.role_weights) or self.ttl_seconds <= 0:
            raise ValueError('INVALID_POLICY')
