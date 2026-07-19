"""Execution interfaces and shared order models."""

from __future__ import annotations

import math
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional, Protocol


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class PositionSide(str, Enum):
    LONG = "long"
    SHORT = "short"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(str, Enum):
    NEW = "new"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    REJECTED = "rejected"


class TradeStyle(str, Enum):
    # 3-tier (TF_STYLE_SR_REDESIGN, 2026-06-14): scalp(초~분) / day(분~시간) / swing(멀티데이).
    # style 은 신호엔진이 소유(signal-owns, execution/trade_style_policy.resolve_trade_style) — 구식
    # grade collapse 폐기. day 엔진(Day5m/Day15m)이 'day' 를 실유입 → DAY leverage(8/6/4)·타임스톱
    # (240min)·swing-측 트레일 적용. broker→Position enum 변환 enum-safe(TradeStyle("day")=DAY).
    SCALP = "scalp"
    DAY = "day"
    SWING = "swing"


# NOTE(2026-06-14, TF_STYLE_SR_REDESIGN): position_style_from_signal_enabled() 토글 폐기.
# broker 는 항상 신호-owns resolved style(executor) 을 Position.trade_style 로 받는다(SCALP
# 하드코딩 OFF 분기 삭제 — 매매방식 env 토글 금지). 'day' 도 enum-safe(TradeStyle.DAY, P1).


def scenario_coord_observe_enabled() -> bool:
    """Overhaul P3 (2026-06-12) — 진입 시 zone 시나리오 구조좌표(structural_exit_target/
    structural_invalidation/exit_target_density/scenario_basis)를 OrderRequest→Position 에
    *기록*할지(observe-only).

    배경: 신호엔진 SL/TP 는 ATR 배수 고정(고정 RR geometry). zone 시나리오(B2 ConfluenceZoneMap)는
    구조(다음 반대 zone)에서 청산좌표를 산출하나 현재 진입에 *전달*되지 않는다. ON 이면 executor 가
    build_zone_scenario 로 구조좌표를 산출해 Position 에 동반 기록(persist) — **실 SL/TP/주문/사이징은
    불변**(순수 관측: 회고 cohort 가 "구조 SL/TP 였다면" 을 채점). P6 enforce(ATR고정→구조 청산)의
    선결 측정. default ON(행동 무관 record-only)이며, =0/false/no/off 시에만 산출·기록을 끈다.
    """
    return os.getenv("CRYPTO_SCENARIO_COORD_OBSERVE", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    )


def sl_mutation_lock_enabled() -> bool:
    """IMP-SLLOCK (codex-safety 2026-06-04 잔여 S2) — 공유 mutable Position.stop_loss 의
    no-retreat read-modify-write 를 ``Position.set_stop_loss()`` (per-position RLock + 단일
    no-retreat SSOT)로 직렬화할지.

    배경: position_monitor(별도 daemon thread)·action_executor·broker(binance_virtual)가
    공유 Position 의 stop_loss 를 *각자 락 없이* RMW → 각 사이트 no-retreat 가드(IMP-330/
    IMP-ADDON-SLWB/IMP-PWBG)는 read↔write 사이 다른 스레드 끼어듦을 못 막아 진짜 원자성이
    없다. ON(기본)이면 모든 SL write 가 set_stop_loss 단일 경로(락 하 재검)를 경유해 "SL 은
    보호방향으로만 이동"을 구조적으로 보장한다.

    default ON (정합성/안전 불변식 수정 → testnet 검증 환경에서 켜고 관측). =0/false/no/off
    시 각 사이트 기존 직접 write 로 롤백. IMP-ADDON-SLWB / IMP-PWBG / IMP-330 플래그와
    **독립**(효과 분리 — 단일 IMP = 단일 옵션 플래그).
    """
    return os.getenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: OrderSide
    quantity: float
    order_type: OrderType = OrderType.MARKET
    price: Optional[float] = None
    leverage: int = 1
    reduce_only: bool = False
    # F3 (G18 생존갭): ALL_BLOCK 킬스위치 중에도 발화 허용되는 *정적 보호 SL* 청산 표식.
    # position_monitor 의 ALL_BLOCK 보호 SL 경로만 True 로 세팅 → risk_engine 이 ALL_BLOCK 에서
    # *이 표식이 있는 reduce_only 만* 면제(event_reducer/reverse-exit/LLM 등 다른 reduce_only 는 계속 차단).
    protective_sl_exit: bool = False
    # IMP-284 MVP③-C①: maker-only(post-only) LIMIT. True → Binance Futures TIF "GTX"
    # (Good-Till-Crossing: 즉시 체결되면 거부 = taker 방지). 기본 False(=GTC, 기존 동작).
    post_only: bool = False
    client_order_id: Optional[str] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    take_profit_2: Optional[float] = None
    # IMP-064a (2026-05-23): Signal Attribution — entry 시 signal engine 명
    # 전달하여 broker → Position.signal_engine 으로 저장 (exit 시 추적용).
    signal_engine: str = ""
    # IMP-075 (11차 검수 — H-신규-1): risk_engine 의 threshold_resolver 호출에
    # 정확한 style/regime cell 사용을 위해 OrderRequest 에 메타 전달.
    trade_style: str = "scalp"      # "scalp" / "swing"
    # ⚠️ 2026-05-30 확인: 이 `regime` 은 정책 셀 {on/neutral/off}(daily-bias verdict 파생,
    # executor `_grade_regime`)이며 **현재 읽는 소비처가 없다**(vestigial). threshold cell
    # 해상도는 executor 가 `resolve_tier_policy(_grade_regime)` 로 *직접* 전달해 처리하므로
    # 이 필드 경유가 아니다. **자가발전 학습 regime 과 혼동 금지** — 학습 regime 은
    # {trend(1h)×vol(ADX)} 이며 engine/observe/analysis/regime_cell.py 가 trade_log opener 행에
    # 별도 기록한다(이 필드 아님). 필드 제거는 별도 cleanup 트랙.
    regime: str = "neutral"         # "on" / "neutral" / "off" (vestigial; 위 주석 참조)
    # IMP-367 (2026-06-05): TP1 부분익절 lifecycle 마커. monitor 의 TP1 부분청산
    # 주문에만 True. broker 가 reduce 처리하는 lock 안에서 이 마커를 보고
    # position.tp1_hit/partial_tp1_done 를 디스크 save 前에 세팅 → '줄어든 qty + flag'
    # 원자 영속(broker 선저장↔monitor 후세팅 crash window = double-partial S1 제거).
    partial_tp1: bool = False
    # IMP-367 (Codex S1-A): TP1 부분익절과 함께 영속할 SL→BE 타깃. partial_tp1=True 일 때만
    # monitor 가 partial 前에 ratchet_breakeven_stop 으로 계산해 전달(qty-독립). broker 가
    # 체결 성공 시 lock 안에서 set_stop_loss(no-retreat)로 적용 → qty/flag/SL 을 같은 save 에
    # 원자 영속. 없으면(None) 적용 안 함. 이게 없으면 crash 후 'tp1_hit=True + old SL' 로
    # 복원돼 TP1 블록 skip → BE 영구 미적용(Codex S1-A).
    be_stop_loss: Optional[float] = None
    # Overhaul P3 (2026-06-12): zone 시나리오 구조좌표 운반(observe-only, default 미설정).
    # executor 가 scenario_coord_observe_enabled() 일 때 build_zone_scenario 로 채워 broker 가
    # Position 으로 복사·persist. **어떤 SL/TP/주문/리스크 경로도 이 필드를 읽지 않는다**(순수 기록).
    structural_exit_target: Optional[float] = None    # = ZoneScenario.tp (다음 반대 zone = 구조 익절)
    structural_invalidation: Optional[float] = None   # = ZoneScenario.structural_sl (구조 SL, 반대 zone 너머)
    exit_target_density: int = 0                       # = ZoneScenario.density (B2 target zone 다양성)
    scenario_basis: str = ""                           # 출처 태그 e.g. "zone_scenario:<engine>"
    scenario_type: str = ""                            # = ZoneScenario.scenario_type (출구 라우팅/cohort 귀속 라벨, record-only)
    # A-E1: 도면·전략 manage 힌트 상속 (broker→Position 복사, 관리층 소비)
    exit_archetype: str = ""
    observe_family: str = ""
    leg_policy: str = ""
    entry_mode: str = ""
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""
    confirm_mode: str = ""
    # S4 (전략층, STRATEGY_LAYER_DESIGN §5.6-8): 발화 소유 태그 — broker 가 Position 으로 복사.
    # signal_engine carry 선례와 동일 패턴. S5 rollup by_strategy 귀속 + 전략 max_concurrent 집계 토대.
    strategy_id: str = ""                              # 소유 전략 (예: "A_pullback_swing", ""=미태깅)
    fire_mode: str = ""                                # "E"|"R"(발화 모드, §1.5), ""=미태깅
    # OWNER E2: 시나리오 단위 학습 귀속 (queue scenario_id → Position)
    scenario_id: str = ""
    # E(승격 타점 게이트, 2026-07-09): 진입 시점 analysis_score(방향-편향 confluence 점수). broker 가
    # Position.entry_score 로 복사(strategy_id carry 선례). 승격 "타점 좋으면"(check_promotion) 게이트에
    # 소비 — 저품질 진입은 스윙 승격 제외. add-on/leg2 는 leg1 태그 보존(미터치). 0=미태깅.
    entry_score: int = 0

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("Order quantity must be positive")
        if self.leverage < 1:
            raise ValueError("Leverage must be at least 1x")
        if self.order_type == OrderType.LIMIT and self.price is None:
            raise ValueError("Limit orders require a price")


@dataclass(frozen=True)
class OrderFill:
    symbol: str
    side: OrderSide
    quantity: float
    price: float
    fee: float
    slippage_bps: float
    timestamp: datetime
    realized_pnl: float = 0.0

    @property
    def notional(self) -> float:
        return self.quantity * self.price


@dataclass(frozen=True)
class OrderResult:
    order_id: str
    status: OrderStatus
    request: OrderRequest
    fill: Optional[OrderFill] = None
    reason: Optional[str] = None


@dataclass
class Position:
    symbol: str
    quantity: float
    entry_price: float
    leverage: int
    side: "PositionSide" = None  # type: ignore[assignment]
    stop_loss: Optional[float] = None
    take_profit_1: Optional[float] = None
    take_profit_2: Optional[float] = None
    tp1_hit: bool = False
    trade_style: TradeStyle = TradeStyle.SCALP  # scalp 또는 swing
    pyramid_legs: int = 0             # 추매 횟수 (0 = 최초 진입만)
    initial_quantity: float = 0.0     # 최초 진입 수량 (추매 계산 기준)
    opened_at: Optional[datetime] = None  # 진입 시각 (보유시간 계산용)
    # ⭐ 2026-05-23 cranky-wilbur Phase A: STOCKBOT 청산 알고리즘 3종 포팅
    # partial_tp1_done: TP1 부분익절 완료 flag (Van Tharp position sizing) — 중복 청산 차단
    partial_tp1_done: bool = False
    # recent_high / recent_low: Chandelier trailing SL ratchet 추적 (Chuck Le Beau 1990)
    # 매 cycle 현재가 갱신 → long=max(recent_high, mark) / short=min(recent_low, mark)
    recent_high: Optional[float] = None
    recent_low: Optional[float] = None
    # IMP-061 (2026-05-23): R-기반 BreakEven SL 자동화.
    # initial_stop_loss = 진입 시점 SL (R 계산 기준선). __post_init__에서 stop_loss 복사.
    # be_moved_by_r = R-trigger로 SL→BE 이동 완료 플래그 (중복 발화 차단).
    initial_stop_loss: Optional[float] = None
    be_moved_by_r: bool = False
    # IMP-064a (2026-05-23): Signal Attribution — exit 시점에 어떤 엔진이
    # 진입을 발화시켰는지 추적. broker가 OrderRequest.signal_engine 복사.
    signal_engine: str = ""
    # IMP-121: AI Native TRAIL action dynamic ATR multiplier.
    trail_atr_mult: Optional[float] = None
    # Track A (2026-06-01): SCALP→SWING 승격 시각 (UTC). 승격 이력 표시 + 재시작 보존용.
    promoted_at: Optional[datetime] = None
    # IMP-297 (2026-06-01): dual-R 좌표계 — 최초 진입가 보존(불변).
    # add-on(2차진입) 시 entry_price 는 가중평균(avg_entry)으로 바뀌지만 initial_entry_price 는
    # 첫 진입가 그대로 유지. strategy_r(학습/P4/P8)=initial_entry, execution_r(BE/TP)=entry_price(avg).
    # __post_init__ 에서 entry_price 복사. engine/execute/execution/r_multiples.py 참조.
    initial_entry_price: Optional[float] = None
    # IMP-366 (2026-06-05): Scalp Promotion Profit Guard — 승격 직전 스캘핑 TP1 보존.
    # SCALP→SWING 승격이 가까운 스캘핑 TP1 을 먼 SWING TP1 로 덮어쓰면(+ BE-R 이 SL 을 본절로 당김),
    # 반등 시 스캘핑이었다면 확실히 먹었을 익절을 놓친다(주인님 지적, XRPUSDT 실증). enforce 모드는
    # 승격 시 take_profit_1 을 이 보존값으로 유지(TP2 만 swing 확장) → 기존 TP1 부분익절 블록이
    # 스캘핑 TP1 에서 일부 실현 후 잔량을 swing 으로. observe 모드는 기록만(행동 무변경).
    # promote_to_swing 에서 항상 세팅(영속/관측). [[feedback_promote_preserve_scalp_profit]]
    pre_promotion_tp1: Optional[float] = None
    # IMP-359 (2026-06-05): Pre-TP MFE Giveback Capture — 보유 중 최대 우호 R(peak favorable_r).
    # monitor 가 매 틱 max(prev, current_fav_r) 로 갱신. giveback(peak−현재 R) 판정 + 재시작
    # 보존(peak 소실 시 giveback 미발화 → 익절잠금 누락 방지)에 필요. [[feedback_promote_preserve_scalp_profit]]
    max_favorable_r: Optional[float] = None
    # W2 F1 (2-lens 수렴 2026-07-08): TIME_STOP 이익-러너 부분익절의 포지션당 1회 가드. 비영속
    # setattr 였을 때 재시작 시 유실 → 잔량 재-partial(0.5^n churn+수수료+중복 레코드) 가능이라
    # 정식 필드 승격 + broker save/load 영속(max_favorable_r 선례 미러).
    time_stop_partial_done: bool = False
    # Overhaul P3 (2026-06-12): zone 시나리오 구조좌표(observe-only, persist). broker 가 진입 시
    # OrderRequest 에서 복사(첫 진입만 — add-on/pyramid 는 current 만 변경하므로 leg1 좌표 보존).
    # **청산/SL/TP/사이징 로직은 이 필드를 읽지 않는다**(순수 기록 — 회고 cohort 채점용, P6 선결).
    structural_exit_target: Optional[float] = None    # = ZoneScenario.tp
    structural_invalidation: Optional[float] = None   # = ZoneScenario.structural_sl
    exit_target_density: int = 0                       # = ZoneScenario.density
    scenario_basis: str = ""                           # 출처 태그 e.g. "zone_scenario:<engine>"
    scenario_type: str = ""                            # = ZoneScenario.scenario_type (출구 라우팅/cohort 귀속 라벨, record-only)
    # A-E1: 관리 상속 메타 (OrderRequest 복사 · 첫 진입만 · add-on clobber 금지)
    exit_archetype: str = ""
    observe_family: str = ""
    leg_policy: str = ""
    entry_mode: str = ""
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""
    confirm_mode: str = ""
    # S4 (전략층): 발화 소유 태그 — OrderRequest 에서 복사(첫 진입만, add-on/leg2 는 leg1 태그 보존).
    # S5 rollup by_strategy 귀속 + 전략 max_concurrent 집계용. 구버전 디스크 복원 = ""(미태깅, 하위호환).
    strategy_id: str = ""
    fire_mode: str = ""
    # OWNER E2: 시나리오 단위 학습 귀속
    scenario_id: str = ""
    # E(승격 타점 게이트, 2026-07-09): 진입 시점 analysis_score(OrderRequest.entry_score 복사, 첫 진입만).
    # check_promotion 이 소비("타점 좋으면" 스윙 승격). 재시작/reconcile 후에도 보존돼야 승격 정합 →
    # serialize/deserialize·save/reconcile 전 지점 배선. 구버전 디스크 복원=0(미태깅, 하위호환).
    entry_score: int = 0
    # M-E (Wave3, 2026-07-12): 진입 시점 trade_style 보존(§3-J latent 봉합). promote_to_swing 이
    # trade_style 을 SWING 으로 in-place 덮어쓰면 진입 태그(SCALP) 소실 → 10_learn by_style cohort·
    # reconstructor 귀속이 "SWING 진입"으로 오귀속(실제 SCALP→승격). entry_trade_style 은 __post_init__
    # 에서 trade_style 로 초기화(진입 시점 캡처)되고 승격 후에도 불변 → 진입 SCALP ≠ 보유 SWING 을
    # 분리 귀속. 생산·영속 전용 — 읽기 소비(재귀속)는 Wave4 learn. 구버전 디스크 복원=None→trade_style 폴백.
    entry_trade_style: Optional[TradeStyle] = None

    def __post_init__(self) -> None:
        # IMP-SLLOCK: SL mutation 직렬화용 per-position RLock. dataclass field 가 아닌
        # 인스턴스 속성으로 둔다 — eq/repr/field-order/copy 에 영향 없음(Position 은 어디서도
        # deepcopy/pickle 되지 않음, grep 확인). RLock = re-entrant(같은 스레드 중첩 acquire 안전:
        # broker _position_guard 보유 중 set_stop_loss 호출 경로 대비).
        self.__dict__["_sl_lock"] = threading.RLock()
        if self.side is None:
            self.side = PositionSide.LONG
        if self.initial_quantity == 0.0:
            self.initial_quantity = self.quantity
        if isinstance(self.trade_style, str):
            self.trade_style = TradeStyle(self.trade_style)
        # M-E (2026-07-12): entry_trade_style = 진입 시점 스타일. str→enum 정규화(디스크 복원) 후,
        # None(신규 진입 or 구버전 디스크 = 키 없음)이면 현재 trade_style 로 초기화 = 진입 시점 캡처
        # (신규) / trade_style 폴백(구 포지션, 하위호환). 이후 promote 는 이 값을 덮지 않는다.
        if isinstance(self.entry_trade_style, str):
            self.entry_trade_style = TradeStyle(self.entry_trade_style)
        if self.entry_trade_style is None:
            self.entry_trade_style = self.trade_style
        # IMP-061: initial_stop_loss 첫 진입 시 stop_loss 복사 (R 계산 기준 고정).
        if self.initial_stop_loss is None and self.stop_loss is not None:
            self.initial_stop_loss = self.stop_loss
        # IMP-297: initial_entry_price 첫 진입가 고정 (add-on 가중평균 전 값 보존).
        if self.initial_entry_price is None and self.entry_price and self.entry_price > 0:
            self.initial_entry_price = self.entry_price

    @property
    def notional(self) -> float:
        return self.quantity * self.entry_price

    def unrealized_pnl(self, mark_price: float) -> float:
        if self.side == PositionSide.SHORT:
            return (self.entry_price - mark_price) * self.quantity
        return (mark_price - self.entry_price) * self.quantity

    def _get_sl_lock(self) -> threading.RLock:
        """IMP-SLLOCK: _sl_lock 접근(없으면 지연 생성 — __post_init__ 우회 생성 경로 방어).

        __post_init__ 에서 항상 생성되지만, 혹시 다른 생성 경로(예: dataclasses.replace
        없이 __new__ 직접 호출 등)로 누락된 객체를 대비한 fail-safe. RLock 생성은 GIL 하
        거의 원자적이고, 누락은 정상 흐름에서 발생하지 않으므로 단발 race 위험은 무시 가능.
        """
        lock = self.__dict__.get("_sl_lock")
        if lock is None:
            lock = threading.RLock()
            self.__dict__["_sl_lock"] = lock
        return lock

    def set_stop_loss(self, new_sl, *, allow_retreat: bool = False) -> bool:
        """IMP-SLLOCK — SL mutation 단일 진입점(no-retreat SSOT, per-position RLock).

        공유 mutable Position 의 stop_loss read-modify-write 를 한 락 아래 원자화해, monitor/
        action_executor/broker 의 동시 write 사이에서도 "SL 은 보호방향으로만 이동(LONG=상향만,
        SHORT=하향만)" 안전 불변식을 구조적으로 보장한다. 의미는 기존 동형 3 헬퍼와 동일(0-A
        부호 대조 완료):
          - chandelier_stop.update_position_sl_ratchet (RMW)
          - action_executor._addon_sl_write_allowed (판정)
          - binance_virtual._protective_sl_write_allowed (판정)

        Args:
            new_sl: 제안 SL. None / NaN / <=0 → 거부(False).
            allow_retreat: True 면 no-retreat 우회(후퇴 허용). 현재 호출자 없음 —
                promote_to_swing 의 SL 넓힘은 프로젝트 정책상 no-retreat 위반(P0)이라 미부여.

        Returns:
            stop_loss 가 실제로 바뀌면 True, 아니면(거부/후퇴차단/동일값) False.
        """
        if new_sl is None:
            return False
        try:
            ns = float(new_sl)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(ns) or ns <= 0:  # NaN / ±inf / <=0 거부
            return False
        with self._get_sl_lock():
            cur = self.stop_loss
            # current 없음/비정상(<=0/NaN) → 최초 세팅처럼 허용.
            if cur is None:
                self.stop_loss = ns
                return True
            try:
                cf = float(cur)
            except (TypeError, ValueError):
                self.stop_loss = ns
                return True
            if not math.isfinite(cf) or cf <= 0:  # NaN / ±inf / <=0 → 비정상 current, 재설정 허용
                self.stop_loss = ns
                return True
            if allow_retreat:
                if ns != cf:
                    self.stop_loss = ns
                    return True
                return False
            # side str/enum 모두 robust(action_executor IMP-330 패턴 재사용).
            _s = self.side
            is_long = str(getattr(_s, "value", _s)).upper() in ("LONG", "BUY")
            if is_long:
                if ns > cf:  # 상향(=보호방향)만
                    self.stop_loss = ns
                    return True
            else:
                if ns < cf:  # 하향(=보호방향)만
                    self.stop_loss = ns
                    return True
            return False


class Broker(Protocol):
    @property
    def cash_balance(self) -> float:
        ...

    @property
    def positions(self) -> Dict[str, Position]:
        ...

    def submit_order(self, request: OrderRequest, market_price: float) -> OrderResult:
        ...


def order_status_value(result: OrderResult) -> str:
    """Return a normalized status string for broker results."""
    status = getattr(result, "status", "")
    return str(getattr(status, "value", status) or "").lower()


def order_has_fill(result: OrderResult) -> bool:
    """True when the broker reports an actual executed fill quantity.

    ``NEW`` is intentionally false: a pending order must not mutate local
    position state, trade_log links, or pyramiding leg counters until a fill is
    observed. ``PARTIALLY_FILLED`` is true when a fill object exists because the
    broker has already updated local position state for the executed quantity.
    """
    return order_status_value(result) in {"filled", "partially_filled"} and (
        getattr(result, "fill", None) is not None
    )


def order_is_partial_fill(result: OrderResult) -> bool:
    return order_status_value(result) == "partially_filled" and order_has_fill(result)


def order_is_pending_without_fill(result: OrderResult) -> bool:
    return order_status_value(result) == "new" and getattr(result, "fill", None) is None


@dataclass(frozen=True)
class ParentPositionSnapshot:
    """L2(`_position_guard`) 락 하에서 복사한 parent position 필드 스냅샷(불변).

    필드 *값*을 복사해 담는다(Position 참조가 아니라 값) — 락 해제 뒤 parent 가
    mutate 되어도 스냅샷은 재조회 시점 값을 보존한다(원자성). 좌표계는 raw(coerce 없음):
    소비처가 기존과 동일하게 `float(...)`/`int(...)`로 강제한다(거동보존).
    """

    symbol: str
    side: Any
    quantity: Any
    entry_price: Any
    stop_loss: Any
    leverage: Any


def snapshot_parent_position(broker, symbol) -> Optional["ParentPositionSnapshot"]:
    """leg2-orphan 방어 체인의 **공통 원자** — L2(`_position_guard`) 스냅샷으로 parent(symbol) 재조회.

    ladder leg2(2차 눌림 지정가)는 parent(leg1) 이 아직 살아있을 때만 유효하다. parent 가
    이미 flat/축소됐는데 leg2 가 체결되면 = 죽은 테제 고아 신규진입(마틴게일). 이를 막는
    방어 체인이 여러 지점에 흩어져 있고, 그 중 **'L2 락 하에서 parent 를 원자 재조회'** 원자만
    여기로 단일화한다(F8 재판정 (c), 2026-07-07). parent 부재면 ``None`` — 각 소비처의
    후속 판정(fallback/skip/None 위임)은 소비처에 그대로 남긴다(거동 무변경).

    leg2-orphan 방어 체인 전수 목록(6개소):
      #1/6 executor.py `_submit_ladder_leg2` — leg2 submit 직전 parent 스냅샷 재조회→qty 검증 (본 helper 사용)
      #2/6 bot_app/loops.py `_blended_liq_reject` — F9-b re-arm parent 재조회(blended 청산버퍼 재평가) (본 helper 사용)
      #3/6 bot_app/loops.py `_flat_after_check` — check_and_act 후 flat 된 symbol 의 leg2 eager cancel(parent_flat)
      #4/6 bot_app/loops.py `simulate_resting_fills` 호출 순서 — paper resting cross-check 를 check_and_act *이후*(same-tick SL 우선→고아 leg2 거부)
      #5/6 bot_app/loops.py cancel pass → finalize pass 순서 — 취소(parent_flat 등) 먼저, 체결확정 나중
      #6/6 engine/execute/execution/pending_maker_lifecycle.py — ladder ledger opener 귀속 후에만 registry 원자 종결(exactly-once)

    ⚠️ 락 계층 SSOT = executor.py `_ENTRY_LOCKS` 정의부. L2 는 broker 의 `_position_guard`
    (paper_broker/binance_virtual). REST/디스크 I/O 는 이 안에 두지 않는다(락 밖 — SL 집행 블로킹 방지).
    """
    guard = getattr(broker, "_position_guard", None)
    if guard is not None:
        with guard():
            pos = broker.positions.get(symbol)
            if pos is None:
                return None
            return ParentPositionSnapshot(
                symbol=symbol,
                side=pos.side,
                quantity=pos.quantity,
                entry_price=pos.entry_price,
                stop_loss=pos.stop_loss,
                leverage=pos.leverage,
            )
    pos = broker.positions.get(symbol)
    if pos is None:
        return None
    return ParentPositionSnapshot(
        symbol=symbol,
        side=pos.side,
        quantity=pos.quantity,
        entry_price=pos.entry_price,
        stop_loss=pos.stop_loss,
        leverage=pos.leverage,
    )
