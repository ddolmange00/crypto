"""Paper broker implementation.

This module is deliberately exchange-independent. It simulates market fills,
fees, slippage, and 양방향(롱·숏) 포지션 회계를 처리하며, 실거래 주문 endpoint를
호출하지 않는다.

IMP-A2 (2026-05-25):
    LIMIT 주문 시뮬 + protective order 시뮬 추가. 옵션 (CRYPTO_LIMIT_ORDER_ENABLED)
    ON 시 LIMIT 분기 허용 — IOC 시뮬 (price cross 시 즉시 체결, 아니면 REJECTED).
    place_protective_orders() 는 paper 에서 no-op (PositionMonitor 가 이미
    SL/TP 발화 책임) — 인터페이스 일관성을 위해 메서드만 제공.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import nullcontext
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional
from uuid import uuid4

from config.settings import PAPER_MODE, Settings
from engine.execute.execution.base import (
    Broker,
    OrderFill,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    PositionSide,
    TradeStyle,
    sl_mutation_lock_enabled,
)
from trade.entry.trade_style_policy import coerce_to_valid_style
from engine.risk.risk.liquidation_gate import (
    check_blended_addon_liquidation_buffer,
    leg2_rearm_revalidation_enabled,
)
from engine.time_utils import now_kst


logger = logging.getLogger("crypto.engine.execute.execution.paper_broker")

Clock = Callable[[], datetime]

# IMP-353: nullcontext() 는 stateless·재진입 안전 → 모듈 singleton 공유 OK
# (binance_virtual._NULL_POSITION_GUARD 와 동형).
_PAPER_NULL_POSITION_GUARD = nullcontext()

# R-1 (2026-07-11): resting 주문 디스크 복원 시 OrderRequest 스키마 drift 를 흡수하는 유효
# 필드 집합. deserialize 가 이 집합에 있는 키만 통과시켜, 구버전(키 부재→default)·신버전
# (신규 키→무시) 양방향 호환을 보장한다(생성자 TypeError 방지).
_ORDER_REQUEST_FIELDS = frozenset(f.name for f in fields(OrderRequest))


def _paper_positions_lock_enabled() -> bool:
    """IMP-353: live multi-thread 안전 토글. scan(entry submit_order) ↔ monitor(reduce_only
    exit submit_order) 가 별도 스레드에서 _positions dict/Position 필드를 동시 RMW 하는
    write-write race 를 RLock 으로 직렬화한다(binance_virtual `_positions_lock_enabled` 와 동형).
    default ON(정합성 수정). =0/false/no/off 시 `_position_guard()` = no-op → 기존 동작(롤백)."""
    return os.getenv("CRYPTO_PAPER_POSITIONS_LOCK_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _paper_persist_enabled() -> bool:
    """IMP-353: paper 포지션/잔고 디스크 영속 토글. paper 는 거래소 reconcile 부재 → 디스크가
    유일한 SSOT. 재시작 시 open position/cash 복원으로 net-R pair 연속성·DD 연속성·duplicate
    guard 를 보존한다(영속 없으면 재시작 시 broker.positions={} → 미청산 pair·orphan metadata).
    default ON. =0/false/no/off 시 in-memory only(재시작 시 상태 소실 — 롤백/테스트용).

    ⚠️ 프로세스 마커 결속(2026-07-12 유령 포지션 실사고): 영속 write 는 정식 런타임
    (bot.py/main.py — 기동 시 CRYPTO_BOT_PROCESS=1 스탬프)에서만 허용. 검수 probe/애드혹
    스크립트가 기본 Settings 경로로 PaperBroker 를 만들면 라이브 원장(positions_paper.json)에
    합성 포지션이 주입되던 격리 구멍 봉합(safe-probe L-0001 재발분). 마커 없이 flag ON 이면
    warning 1줄 + in-memory only(읽기/복원은 비파괴라 게이트 없음). 테스트는 conftest 가
    마커를 세우고 경로를 tmp 로 격리하므로 기존 영속 테스트 거동 불변."""
    flag_on = os.getenv("CRYPTO_PAPER_PERSIST_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")
    if not flag_on:
        return False
    if os.getenv("CRYPTO_BOT_PROCESS", "").strip() != "1":
        logger.warning(
            "paper persist 요청됐으나 CRYPTO_BOT_PROCESS 마커 부재 — 비런타임 프로세스로 판단, "
            "라이브 원장 write 차단(in-memory only). 정식 런타임은 bot.py/main.py 가 마커 스탬프."
        )
        return False
    return True


def is_limit_order_enabled() -> bool:
    """IMP-A2: LIMIT 주문 허용 여부. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback)."""
    raw = os.getenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}




def is_exchange_native_protection_enabled() -> bool:
    """IMP-A2: 진입 직후 STOP-MARKET/TAKE-PROFIT-MARKET 자동 발주 여부. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback)."""
    raw = os.getenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def is_paper_resting_sim_enabled() -> bool:
    """S4 (2026-06-29): paper resting LIMIT 시뮬 토글. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback).

    ON 시 **post-only LIMIT** 의 no-cross 를 REJECTED 대신 *resting* 적재(`OrderStatus.NEW`)하고,
    monitor tick(`simulate_resting_fills`)이 메인넷-가격 mark 로 cross 를 평가해 체결한다. 목적:
    testnet 없이 paper 섀도우(메인넷 REST 가격)에서 ladder leg2/maker 진입 resting 생애주기 검증.
    OFF(env=0)면 기존 IOC 동작(post_only 무시).
    설계 SSOT = flow/07_entry/structure.md.
    """
    raw = os.getenv("CRYPTO_PAPER_RESTING_SIM_ENABLED", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _paper_resting_conservative_fill_enabled() -> bool:
    """P4 Slice-3a (2026-07-07): resting LIMIT cross 판정을 등호포함 touch(구 낙관) →
    **penetration**(지정가 관통 요구)으로 보수화. 페이퍼 leg2 체결 과대평가(touch=낙관, probe-a
    확정) 축소. 체결가는 limit 유지(maker 정합) — penetration 은 cross '판정'에만 적용.
    default ON. =0/false/no/off → 기존 touch(롤백)."""
    raw = os.getenv("CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _paper_resting_penetration() -> float:
    """P4 Slice-3a: resting cross penetration delta(fraction). default 1bp(0.0001) — 보수 최소값
    (Stage-2 튜닝 대상). BUY 는 mark < limit×(1−pen), SELL 은 mark > limit×(1+pen) 일 때만 체결."""
    raw = os.getenv("CRYPTO_PAPER_RESTING_PENETRATION_BPS", "1")
    try:
        return max(0.0, float(raw)) / 10_000.0
    except (TypeError, ValueError):
        return 0.0001


def _paper_resting_ttl_minutes() -> int:
    """paper resting(post-only leg2) 만료 TTL(분). pending_maker/registry 가 ttl_deadline_ms 를
    산정하는 **동일 SSOT**(env `CRYPTO_LADDER_LEG2_TTL_MIN`, default 120 — executor
    ._execute_ladder_leg2 의 ttl_ms 와 같은 키·기본값)를 재사용한다(임의 상수 신설 금지).
    현재 post-only resting 생성 경로 = ladder leg2 only(simulate_resting_fills orphan-gate 주석
    참조)라 이 키가 정합. 파싱 실패 → 120(env 계약과 동일 fallback)."""
    try:
        return max(1, int(os.getenv("CRYPTO_LADDER_LEG2_TTL_MIN", "120") or "120"))
    except (TypeError, ValueError):
        return 120


@dataclass
class _RestingOrder:
    """미체결 post-only LIMIT (paper resting). monitor tick 이 mark cross 로 체결/취소."""
    order_id: str
    request: OrderRequest
    limit_price: float
    created_at: datetime
    # F2 (R-2 마감): 만료 시각(submit 시점 = created_at + TTL). None=구 레코드(부팅 복원 하위호환)
    # → simulate_resting_fills 가 TTL 검사 skip(fail-open, 기존 거동). 다운타임 중 만료된 stale
    # resting 이 첫 cancel pass(~45s) 전 첫 monitor tick(~30s)에 체결되던 창을 봉합.
    expires_at: Optional[datetime] = None


class PaperBroker(Broker):
    """양방향(롱·숏) 페이퍼 브로커 — JSONL 주문 로그 기록."""

    def __init__(
        self,
        settings: Settings,
        log_path: Optional[Path] = None,
        clock: Optional[Clock] = None,
    ) -> None:
        if settings.mode != PAPER_MODE:
            raise RuntimeError("PaperBroker can only run in paper mode")
        self._settings = settings
        self._cash_balance = settings.starting_balance_usdt
        self._positions: Dict[str, Position] = {}
        # S4 (2026-06-29): paper resting LIMIT(post-only) 보관 — _position_guard 로 _positions 와 동일 직렬화.
        # R-1 (2026-07-11): _positions 와 동일 등급으로 디스크 영속(_save_positions_to_disk 의
        # resting_orders/filled_resting 필드 + 부팅 복원). 구 in-memory 전용 시 재시작 중 leg2 체결이
        # query_resting_order 에서 CANCELED 로 오분류돼 ladder 귀속(merge_ladder_leg_entry) 미호출 →
        # trade_log opener qty ≠ 포지션 qty = 학습 ledger 오염되던 것을 봉합.
        self._resting_orders: Dict[str, _RestingOrder] = {}
        # S4c: 체결된 resting 의 fill 기록 — lifecycle query 어댑터(query_resting_order)가 FILLED 판정·귀속에 사용.
        self._filled_resting: Dict[str, OrderFill] = {}
        self._orders: List[OrderResult] = []
        self._log_path = log_path or settings.paper_order_log
        self._clock = clock or now_kst
        # IMP-353: scan(entry) ↔ monitor(exit) 의 _positions write-write race 직렬화용 RLock
        # (binance_virtual 와 동형). RLock = re-entrant — 같은 스레드 중첩 acquire 안전
        # (submit_order 가 _position_guard 보유 중 내부 _open/_reduce 호출 경로 대비).
        self._positions_lock = threading.RLock()
        self._positions_lock_enabled = _paper_positions_lock_enabled()
        # IMP-353 (codex S1): save 직렬화 전용 락. snapshot+tmp.replace 전체를 감싸 stale
        # snapshot 이 최신 SSOT 를 덮어쓰는 race 차단(save A 가 old snapshot 으로 늦게 replace).
        # _positions_lock 과 분리 — 디스크 I/O 가 monitor SL/TP 집행을 블로킹하지 않게.
        self._save_lock = threading.Lock()
        # IMP-353: paper 전체 SSOT 디스크 영속(거래소 reconcile 부재 → 디스크=유일 SSOT).
        # binance_virtual 와 별도 파일(data/positions_paper.json) — venue 혼선 차단.
        self._persist_enabled = _paper_persist_enabled()
        self._positions_path: Path = getattr(
            settings, "paper_positions_path",
            Path("data/positions_paper.json"),  # 구 Settings 호환 fallback
        )
        if self._persist_enabled:
            self._load_state_from_disk()

    @property
    def cash_balance(self) -> float:
        return self._cash_balance

    @property
    def positions(self) -> Dict[str, Position]:
        # IMP-353 (codex S2): snapshot 생성을 _position_guard 로 직렬화 — 동시 _fill_locked 의
        # dict insert/delete 와 겹쳐 'dictionary changed size during iteration' 나는 것 차단
        # (binance_virtual positions getter 와 동형). 반환된 dict 의 Position 객체는 여전히 공유.
        with self._position_guard():
            return dict(self._positions)

    @property
    def orders(self) -> List[OrderResult]:
        return list(self._orders)

    def _position_guard(self):
        """_positions 임계구역 컨텍스트매니저 (IMP-353, binance_virtual `_position_guard` 동형). = 락 계층 L2.

        ⭐ 락 계층 SSOT = executor.py `_ENTRY_LOCKS` 정의부(L1~L5 표·순서 불변식·L1·L2 통합금지 근거).

        flag ON → RLock(scan↔monitor write-write 직렬화), OFF → no-op(기존 동작/롤백).
        ⚠️ 범위 한정: '_positions dict 구조 + Position 필드 직접 조작'만 감싼다. 디스크 I/O 는
        이 안에 두지 않는다(락 보유시간 최소화). positions getter 가 mutable Position 객체를
        공유 반환하므로(position_monitor 가 lock 밖에서 직접 mutate), 이 락은 'dict 구조 +
        내부 RMW write-write' 직렬화까지만 보장한다(외부 호출부 격리는 별건 — binance_virtual 동일)."""
        if getattr(self, "_positions_lock_enabled", False):
            return self._positions_lock
        return _PAPER_NULL_POSITION_GUARD

    def submit_order(self, request: OrderRequest, market_price: float) -> OrderResult:
        order_id = request.client_order_id or f"paper-{uuid4().hex[:12]}"
        # IMP-353: preflight + 포지션/현금 RMW 를 _position_guard 로 직렬화(scan↔monitor
        # write-write race). 디스크 I/O(_record_order / _save_positions_to_disk)는 락 밖에서
        # — 락 보유시간을 in-memory mutate 로만 한정(monitor SL/TP 집행 블로킹 최소화).
        with self._position_guard():
            rejection = self._preflight_rejection(request, market_price)
            if rejection is not None:
                result = OrderResult(
                    order_id=order_id,
                    status=OrderStatus.REJECTED,
                    request=request,
                    reason=rejection,
                )
            else:
                result = self._fill_locked(order_id, request, market_price)
        self._record_order(result)
        # IMP-353/R-1: 체결(포지션·현금 변동) 또는 resting 적재(NEW — resting store 변동) 시 SSOT
        # 영속(REJECTED 는 무변동 → skip). NEW = _fill_locked 의 post-only resting 생성 유일 경로. I/O 는 락 밖.
        if self._persist_enabled and result.status in (OrderStatus.FILLED, OrderStatus.NEW):
            self._save_positions_to_disk()
        return result

    def _fill_locked(
        self, order_id: str, request: OrderRequest, market_price: float,
    ) -> OrderResult:
        """체결 가격 산출 + 포지션/현금 RMW + OrderResult 생성.

        ⚠️ 반드시 ``_position_guard()`` 보유 상태에서만 호출 — ``self._positions`` /
        ``self._cash_balance`` 를 mutate 한다(IMP-353). 디스크 I/O 는 호출자(submit_order)가
        락 밖에서 수행한다. LIMIT IOC no-cross 는 REJECTED 결과를 반환(포지션 무변동)."""
        # IMP-A2: LIMIT 분기 — IOC 시뮬 (price cross 시 즉시 fill, 아니면 REJECTED).
        if request.order_type == OrderType.LIMIT and request.price is not None:
            cross_ok = False
            if request.side == OrderSide.BUY:
                # LIMIT BUY: 주문가가 mark 이상이면 즉시 체결 가능 (서버는 mark 까지 채워주지만
                # paper 시뮬은 더 보수적으로 LIMIT 가격에 체결 — 슬리피지 0 효과).
                cross_ok = request.price >= market_price
            else:
                # LIMIT SELL
                cross_ok = request.price <= market_price
            # ⭐ S4 (2026-06-29, 검수보완): post-only resting 시뮬. **무조건 resting 적재**(NEW).
            # submit 시 market_price 인자는 risk-context 가격(leg2.entry_price, executor.py:1282)이라 현재
            # mark 와 달라 여기서 cross 를 판정하면 항상 price==market → 오거부(검수 ③). 실제 cross 체결은
            # monitor tick(simulate_resting_fills)이 *현재 mark* 로 판정한다. leg2(enter2)는 구조상 현재가보다
            # 깊은 지정가(zone_scenario enter1>enter2 불변식)라 즉시 cross 안 함; 설령 즉시 체결가능 가격이라도
            # 다음 tick simulate 가 체결(paper 슬리피지 0 → maker/taker 무차별). resting-sim OFF/non-post_only
            # 는 아래 IOC 분기(행동보존).
            if request.post_only and is_paper_resting_sim_enabled():
                _created = self._clock()
                self._resting_orders[order_id] = _RestingOrder(
                    order_id=order_id, request=request,
                    limit_price=float(request.price), created_at=_created,
                    # F2: TTL SSOT(pending_maker/registry ttl_deadline_ms 동일 원천)에서 만료 주입.
                    expires_at=_created + timedelta(minutes=_paper_resting_ttl_minutes()),
                )
                return OrderResult(
                    order_id=order_id, status=OrderStatus.NEW, request=request,
                    reason="post_only LIMIT resting (paper sim — awaiting mark cross)",
                )
            if not cross_ok:
                return OrderResult(
                    order_id=order_id,
                    status=OrderStatus.REJECTED,
                    request=request,
                    reason=f"LIMIT IOC: price {request.price:.6f} did not cross mark {market_price:.6f}",
                )
            fill_price = request.price  # LIMIT 가격에 체결, 슬리피지 0
        else:
            fill_price = self._apply_slippage(market_price, request.side, request.symbol)
        fee = request.quantity * fill_price * self._settings.fee_rate
        realized_pnl = 0.0

        if request.side == OrderSide.BUY:
            existing = self._positions.get(request.symbol)
            if existing is not None and existing.side == PositionSide.SHORT and request.reduce_only:
                # Closing a short position
                realized_pnl = self._close_short(request, fill_price)
                self._cash_balance += realized_pnl - fee
            else:
                self._open_or_add_long(request, fill_price)
                self._cash_balance -= fee
        else:
            existing = self._positions.get(request.symbol)
            if existing is not None and existing.side == PositionSide.LONG and request.reduce_only:
                # Closing a long position
                realized_pnl = self._reduce_long(request, fill_price)
                self._cash_balance += realized_pnl - fee
            elif not request.reduce_only:
                # Opening a short position
                self._open_or_add_short(request, fill_price)
                self._cash_balance -= fee
            else:
                realized_pnl = self._reduce_long(request, fill_price)
                self._cash_balance += realized_pnl - fee

        # IMP-367 [S1]: TP1 부분익절 멱등 영속. reduce 가 qty 를 줄인 직후(여전히 lock
        # 보유·submit_order 의 _save_positions_to_disk 前)에 tp1_hit/partial_tp1_done 를
        # 함께 세팅한다. 그래야 디스크 save 가 '줄어든 qty + flag' 를 원자적으로 영속 →
        # broker 선저장(flag=False)↔monitor 후세팅(line 630) 사이 crash window 에서
        # 재시작 시 같은 TP1 재발화(double partial) 가 불가능해진다(Codex S1 2026-06-05).
        # 완전청산(qty<=1e-12 → _reduce_*가 del)된 경우엔 포지션이 없어 no-op.
        if getattr(request, "partial_tp1", False) and getattr(
            self._settings, "tp1_atomic_persist_enabled", True
        ):
            _pos = self._positions.get(request.symbol)
            if _pos is not None:
                _pos.tp1_hit = True
                _pos.partial_tp1_done = True
                # IMP-367 (S1-A): SL→BE 도 같은 lock·save 에 원자 적용(no-retreat). 그래야
                # crash 후 'tp1_hit=True + old SL' 로 복원돼 TP1 블록 skip → BE 영구 미적용
                # 되는 일이 없다. set_stop_loss 는 보호방향 only(LONG↑/SHORT↓) → 안전.
                _be = getattr(request, "be_stop_loss", None)
                if _be is not None and hasattr(_pos, "set_stop_loss"):
                    _pos.set_stop_loss(_be)

        fill = OrderFill(
            symbol=request.symbol,
            side=request.side,
            quantity=request.quantity,
            price=fill_price,
            fee=fee,
            slippage_bps=self._settings.slippage_bps,
            timestamp=self._clock(),
            realized_pnl=realized_pnl,
        )
        return OrderResult(
            order_id=order_id,
            status=OrderStatus.FILLED,
            request=request,
            fill=fill,
        )

    def _preflight_rejection(self, request: OrderRequest, market_price: float) -> Optional[str]:
        # IMP-363 [S1]: universe 밖이라도 reduce_only 청산은 면제 (포지션 갇힘 방지).
        # Codex F5: 플래그는 settings(SSOT) 에서 — risk_engine 과 동일 소스로 정합.
        if request.symbol not in self._settings.symbols and not (
            request.reduce_only
            and getattr(self._settings, "reduce_only_symbol_exempt_enabled", True)
        ):
            return f"{request.symbol} is outside the approved universe"
        # leverage cap — 진입만 검사. reduce_only 청산은 기존 leverage 그대로 통과.
        if not request.reduce_only and request.leverage > self._settings.max_leverage:
            return "Leverage exceeds configured cap"
        # IMP-A2: LIMIT 주문 옵션 ON 시 허용. OFF (default) 시 기존 동작.
        if request.order_type == OrderType.LIMIT:
            if not is_limit_order_enabled():
                return "Paper broker supports market orders only (CRYPTO_LIMIT_ORDER_ENABLED=0)"
            if request.price is None or request.price <= 0:
                return "LIMIT order requires positive price"
        elif request.order_type != OrderType.MARKET:
            return f"Unsupported order_type: {request.order_type.value}"
        if market_price <= 0:
            return "Market price must be positive"

        notional = request.quantity * market_price
        required_margin = notional / request.leverage

        position = self._positions.get(request.symbol)

        if request.side == OrderSide.BUY:
            if request.reduce_only:
                # Closing a short
                if position is None or position.side != PositionSide.SHORT:
                    return "No open short position to close"
                if request.quantity > position.quantity:
                    return "Buy quantity exceeds open short position"
            else:
                # Opening a long — one-way mode: SHORT 포지션이 이미 있으면 차단
                if position is not None and position.side == PositionSide.SHORT:
                    return (
                        f"one-way mode: cannot open LONG while SHORT position exists "
                        f"for {request.symbol}"
                    )
                if required_margin + self._estimated_fee(notional) > self._cash_balance:
                    return "Insufficient paper balance"

        elif request.side == OrderSide.SELL:
            if request.reduce_only:
                # Closing a long
                if position is None or position.side != PositionSide.LONG:
                    return "No open long position to close"
                if request.quantity > position.quantity:
                    return "Sell quantity exceeds open long position"
            else:
                # Opening a short — one-way mode: LONG 포지션이 이미 있으면 차단
                if position is not None and position.side == PositionSide.LONG:
                    return (
                        f"one-way mode: cannot open SHORT while LONG position exists "
                        f"for {request.symbol}"
                    )
                if required_margin + self._estimated_fee(notional) > self._cash_balance:
                    return "Insufficient paper balance for short margin"

        return None

    def _estimated_fee(self, notional: float) -> float:
        return notional * self._settings.fee_rate

    def _apply_slippage(
        self, market_price: float, side: OrderSide, symbol: str = "",
    ) -> float:
        # IMP-032 (2026-05-23): tier × session 가변 슬리피지.
        # CRYPTO_DYNAMIC_SLIPPAGE_ENABLED=0 (default) → base slippage_bps 그대로
        # 사용해 기존 백테스트 baseline 와 비교 가능.
        from engine.execute.execution.slippage_model import compute_slippage_bps
        bps = compute_slippage_bps(self._settings.slippage_bps, symbol)
        multiplier = bps / 10_000
        if side == OrderSide.BUY:
            return market_price * (1 + multiplier)
        return market_price * (1 - multiplier)

    def _open_or_add_long(self, request: OrderRequest, fill_price: float) -> None:
        current = self._positions.get(request.symbol)
        if current is None:
            self._positions[request.symbol] = Position(
                symbol=request.symbol,
                quantity=request.quantity,
                entry_price=fill_price,
                leverage=request.leverage,
                side=PositionSide.LONG,
                stop_loss=request.stop_loss,
                take_profit_1=request.take_profit,
                take_profit_2=request.take_profit_2,
                # TF_STYLE_SR_REDESIGN(2026-06-14): 신호-owns resolved style 고정(토글 폐기).
                # coerce_to_valid_style = broker 경계 방어(executor 우회 호출의 invalid → scalp+WARN).
                trade_style=coerce_to_valid_style(request.trade_style),
                opened_at=self._clock(),
                signal_engine=getattr(request, "signal_engine", "") or "",
                # Overhaul P3 (observe-only): zone 시나리오 구조좌표 복사(첫 진입만 — 아래 pyramid 는 current 만 변경).
                structural_exit_target=getattr(request, "structural_exit_target", None),
                structural_invalidation=getattr(request, "structural_invalidation", None),
                exit_target_density=int(getattr(request, "exit_target_density", 0) or 0),
                scenario_basis=getattr(request, "scenario_basis", "") or "",
                scenario_type=getattr(request, "scenario_type", "") or "",
                # S4 (전략층): 발화 소유 태그 복사(첫 진입만 — pyramid/leg2 는 leg1 태그 보존).
                strategy_id=getattr(request, "strategy_id", "") or "",
                entry_score=int(getattr(request, "entry_score", 0) or 0),  # E 승격 타점 게이트
                fire_mode=getattr(request, "fire_mode", "") or "",
            )
            return

        total_quantity = current.quantity + request.quantity
        weighted_entry = (
            current.entry_price * current.quantity + fill_price * request.quantity
        ) / total_quantity
        current.quantity = total_quantity
        current.entry_price = weighted_entry
        current.leverage = max(current.leverage, request.leverage)

    def _reduce_long(self, request: OrderRequest, fill_price: float) -> float:
        position = self._positions[request.symbol]
        # 선물 quantity는 이미 base asset 수량 — leverage 곱셈 금지.
        realized_pnl = (fill_price - position.entry_price) * request.quantity
        position.quantity -= request.quantity
        if position.quantity <= 1e-12:
            del self._positions[request.symbol]
        return realized_pnl

    def _open_or_add_short(self, request: OrderRequest, fill_price: float) -> None:
        current = self._positions.get(request.symbol)
        if current is None:
            self._positions[request.symbol] = Position(
                symbol=request.symbol,
                quantity=request.quantity,
                entry_price=fill_price,
                leverage=request.leverage,
                side=PositionSide.SHORT,
                stop_loss=request.stop_loss,
                take_profit_1=request.take_profit,
                take_profit_2=request.take_profit_2,
                # TF_STYLE_SR_REDESIGN(2026-06-14): 신호-owns resolved style 고정(토글 폐기).
                # coerce_to_valid_style = broker 경계 방어(executor 우회 호출의 invalid → scalp+WARN).
                trade_style=coerce_to_valid_style(request.trade_style),
                opened_at=self._clock(),
                signal_engine=getattr(request, "signal_engine", "") or "",
                # Overhaul P3 (observe-only): zone 시나리오 구조좌표 복사(첫 진입만 — 아래 pyramid 는 current 만 변경).
                structural_exit_target=getattr(request, "structural_exit_target", None),
                structural_invalidation=getattr(request, "structural_invalidation", None),
                exit_target_density=int(getattr(request, "exit_target_density", 0) or 0),
                scenario_basis=getattr(request, "scenario_basis", "") or "",
                scenario_type=getattr(request, "scenario_type", "") or "",
                # S4 (전략층): 발화 소유 태그 복사(첫 진입만 — pyramid/leg2 는 leg1 태그 보존).
                strategy_id=getattr(request, "strategy_id", "") or "",
                entry_score=int(getattr(request, "entry_score", 0) or 0),  # E 승격 타점 게이트
                fire_mode=getattr(request, "fire_mode", "") or "",
            )
            return

        total_quantity = current.quantity + request.quantity
        weighted_entry = (
            current.entry_price * current.quantity + fill_price * request.quantity
        ) / total_quantity
        current.quantity = total_quantity
        current.entry_price = weighted_entry
        current.leverage = max(current.leverage, request.leverage)

    def _close_short(self, request: OrderRequest, fill_price: float) -> float:
        position = self._positions[request.symbol]
        # 선물 quantity는 이미 base asset 수량 — leverage 곱셈 금지.
        realized_pnl = (position.entry_price - fill_price) * request.quantity
        position.quantity -= request.quantity
        if position.quantity <= 1e-12:
            del self._positions[request.symbol]
        return realized_pnl

    # ─────────────────────────────────────────────────────────────────────────
    # S4 (2026-06-29): paper resting LIMIT 시뮬 — monitor tick 이 메인넷 mark 로 cross 평가·체결.
    # 설계 SSOT = flow/07_entry/structure.md.
    # ─────────────────────────────────────────────────────────────────────────
    def simulate_resting_fills(self, mark_prices: Dict[str, float]) -> List[OrderResult]:
        """resting post-only LIMIT 을 *현재 tick mark* 로 cross 평가 → 체결(positions 병합).

        ⚠️ lookahead 금지: 판정은 호출자가 넘긴 현재가(mark_prices) 만 사용(미래 캔들/종가 X).
        cross(P4 Slice-3a, default penetration): BUY → mark < limit×(1−pen) / SELL → mark > limit×(1+pen)
        — 지정가를 pen(기본 1bp)만큼 관통해야 체결. env CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL=0 → 구
        touch(BUY mark ≤ limit / SELL mark ≥ limit, 등호 포함) 복원. 체결가=limit(슬리피지 0,
        기존 LIMIT fill 과 동형). reduce_only resting 은 없음(진입 전용) → _open_or_add_* 만. 반환=체결 결과 목록.
        """
        if not self._resting_orders:
            return []
        # 검수보완 ⑦: kill_switch 진입차단 중이면 resting 체결 보류(submit 후 kill 트립 → 신규진입 방지,
        # 정책3 — risk gate evaluate_order 와 동일 조건). 체결만 보류, resting 은 유지(해제 후 재평가).
        try:
            from engine.risk.risk.kill_switch import should_block_entry
            if should_block_entry():
                return []
        except Exception:  # noqa: BLE001 — kill 조회 실패는 보수적으로 체결 진행 안 함
            return []
        filled: List[OrderResult] = []
        # P4 Slice-3a: cross 판정 보수화 플래그(tick 1회 read — resting 루프 밖). ON 이면 등호포함
        # touch 대신 penetration 요구(체결 과대평가 축소). OFF(=0) 시 구 touch 등호 포함.
        _conservative = _paper_resting_conservative_fill_enabled()
        _pen = _paper_resting_penetration() if _conservative else 0.0
        # R-1: resting store 가 이 tick 에서 변경됐는지(체결 외에 고아/청산버퍼 취소 포함) 추적 —
        # 변경 시 SSOT 영속(취소만 있고 체결 0 인 tick 도 디스크 반영, 재시작 시 유령 resting 방지).
        _store_changed = False
        _now = self._clock()
        with self._position_guard():
            for coid, ro in list(self._resting_orders.items()):
                req = ro.request
                # F2 (R-2 마감): 만료된 resting 은 cross 여부·mark 유무와 무관하게 체결 보류 + 취소.
                # 부팅 복원 시 다운타임 중 TTL 경과한 stale 주문이 첫 cancel pass 전 체결되는 창 봉합.
                # expires_at=None(구 레코드) → 검사 skip(fail-open, 기존 거동 — 하위호환).
                if ro.expires_at is not None and _now >= ro.expires_at:
                    del self._resting_orders[coid]
                    _store_changed = True
                    logger.info(
                        "[paper_resting] TTL-expired %s → 체결보류+취소(expires_at=%s)",
                        coid, ro.expires_at)
                    continue
                mark = mark_prices.get(req.symbol)
                if mark is None or mark <= 0:
                    continue
                if _conservative:
                    # penetration: 지정가를 delta 만큼 관통해야 체결(touch 낙관 제거).
                    if req.side == OrderSide.BUY:
                        cross = mark < ro.limit_price * (1.0 - _pen)
                    else:
                        cross = mark > ro.limit_price * (1.0 + _pen)
                else:
                    # 구 touch(등호 포함) — env=0 rollback.
                    if req.side == OrderSide.BUY:
                        cross = mark <= ro.limit_price
                    else:
                        cross = mark >= ro.limit_price
                if not cross:
                    continue
                # ⭐ 검수보완 ②: 고아 차단. paper resting = ladder leg2(add-only) → parent 포지션이
                # 같은 방향으로 살아있어야 add. parent flat(SL/TP/수동/AI 청산) 또는 반대방향이면 leg2 체결은
                # thesis 없는 고아 신규진입 → 체결 거부 + resting 취소(영구 잔존 방지). on_sl_hit 즉시취소가
                # 못 잡는 비-SL 청산 경로까지 커버(simulate-after-check_and_act 순서와 함께 same-tick 도 안전).
                # ⚠️ 트랩 예방(검수 S2-latent): 현재 post_only resting 생성 경로 = **ladder leg2 only**
                # (pending_maker_submit). IMP-223B maker_entry(신규오픈, parent 없어야 정상) resting 이
                # 배선되면 이 add-only 검사가 정당 신규를 고아오판 → 그때 _RestingOrder 에 intent 추가해
                # intent-gate 필요(evaluate_cancel 처럼 leg2 vs maker_entry 분기).
                _parent = self._positions.get(req.symbol)
                _exp_side = PositionSide.LONG if req.side == OrderSide.BUY else PositionSide.SHORT
                if _parent is None or _parent.side != _exp_side:
                    del self._resting_orders[coid]
                    _store_changed = True
                    logger.info(
                        "[paper_resting] orphan-blocked %s: parent 부재/반대방향 → leg2 체결거부+취소", coid)
                    continue
                # F9-b: resting leg2 체결 前 blended 평단 청산버퍼 재검증(위반 → 체결거부+취소).
                # 평단 이동으로 청산가가 SL 안쪽으로 당겨지는지 fill 직전 확인. 데이터 부족/판정불가는
                # helper 가 None(fail-open) → 정상 체결(오취소=기회 상실 방지). env=0 rollback.
                if leg2_rearm_revalidation_enabled():
                    _reval_side = "long" if _parent.side == PositionSide.LONG else "short"
                    _reval_reason = check_blended_addon_liquidation_buffer(
                        getattr(_parent, "quantity", None),
                        getattr(_parent, "entry_price", None),
                        getattr(_parent, "stop_loss", None),
                        req.quantity,
                        ro.limit_price,
                        req.stop_loss,
                        max(req.leverage, int(getattr(_parent, "leverage", 1) or 1)),
                        _reval_side,
                        mmr=self._settings.liq_gate_mmr_by_symbol.get(
                            req.symbol.upper(), self._settings.liq_gate_mmr),
                        buffer_mult=self._settings.liq_gate_buffer_mult,
                    )
                    if _reval_reason:
                        del self._resting_orders[coid]
                        _store_changed = True
                        logger.warning(
                            "[paper_resting] leg2 blended 청산버퍼 위반 → 체결거부+취소 %s: %s",
                            coid, _reval_reason)
                        continue
                fill_price = ro.limit_price  # 지정가 체결(슬리피지 0)
                fee = req.quantity * fill_price * self._settings.fee_rate
                if req.side == OrderSide.BUY:
                    self._open_or_add_long(req, fill_price)
                else:
                    self._open_or_add_short(req, fill_price)
                self._cash_balance -= fee
                fill = OrderFill(
                    symbol=req.symbol, side=req.side, quantity=req.quantity,
                    price=fill_price, fee=fee, slippage_bps=0.0,
                    timestamp=self._clock(), realized_pnl=0.0,
                )
                filled.append(OrderResult(
                    order_id=coid, status=OrderStatus.FILLED, request=req, fill=fill))
                self._filled_resting[coid] = fill   # S4c: lifecycle query 어댑터용 체결기록
                # 검수보완 S3: 체결기록 무한증가 방지(캡 1000, 삽입순 오래된 것 제거). lifecycle finalize 후
                # registry terminal skip 으로 재조회 없으나 보수적 캡(R-1 이후 디스크 영속 대상 → 캡이 영속 크기도 제한).
                if len(self._filled_resting) > 1000:
                    for _old in list(self._filled_resting.keys())[:-1000]:
                        del self._filled_resting[_old]
                del self._resting_orders[coid]
                _store_changed = True
        # 디스크 I/O·기록은 락 밖(submit_order 패턴 동형).
        for res in filled:
            self._record_order(res)
        # R-1: 체결 또는 취소(고아/청산버퍼)로 resting/filled store 가 바뀌었으면 SSOT 영속.
        if _store_changed and self._persist_enabled:
            self._save_positions_to_disk()
        return filled

    def cancel_resting(self, client_order_id: str) -> bool:
        """resting post-only LIMIT 1건 취소(거래소 cancel 등가, paper 는 store 제거). 있으면 True."""
        with self._position_guard():
            removed = self._resting_orders.pop(client_order_id, None) is not None
        # R-1: 취소(lifecycle TTL/parent_flat evict 포함)도 SSOT 반영 — 재시작 시 취소된 resting 이
        # 유령으로 되살아나 오귀속되는 것 방지. I/O 는 락 밖(submit_order 패턴 동형).
        if removed and self._persist_enabled:
            self._save_positions_to_disk()
        return removed

    def cancel_symbol_resting(self, symbol: str) -> int:
        """특정 symbol 의 모든 resting LIMIT 즉시 취소(SL-hit 훅 — 고아 leg2 차단). 반환=취소 개수."""
        with self._position_guard():
            coids = [c for c, ro in self._resting_orders.items() if ro.request.symbol == symbol]
            for c in coids:
                del self._resting_orders[c]
        # R-1: 취소도 SSOT 반영. I/O 는 락 밖.
        if coids and self._persist_enabled:
            self._save_positions_to_disk()
        return len(coids)

    def resting_orders(self) -> Dict[str, _RestingOrder]:
        """resting LIMIT 스냅샷(조회 — lifecycle query 어댑터용). _position_guard 직렬화."""
        with self._position_guard():
            return dict(self._resting_orders)

    def query_resting_order(
        self, client_order_id: str, *, fallback_symbol: str = "", fallback_qty: float = 0.0,
    ) -> dict:
        """resting/filled/취소 상태를 Binance GET /order 형식 dict 로(lifecycle order_query 어댑터).

        resting 보관중 → NEW(working) · _filled_resting → FILLED · 둘 다 없음 → CANCELED(취소/만료).
        `normalize_order_response` 가 이 dict 를 OrderQueryResult 로 변환한다. side 는 거래소 대문자 관례.
        """
        with self._position_guard():
            ro = self._resting_orders.get(client_order_id)
            if ro is not None:
                return {
                    "symbol": ro.request.symbol, "clientOrderId": client_order_id,
                    "status": "NEW", "origQty": ro.request.quantity, "executedQty": 0,
                    "price": ro.limit_price, "avgPrice": 0,
                    "side": ro.request.side.value.upper(), "type": "LIMIT", "timeInForce": "GTX",
                }
            fill = self._filled_resting.get(client_order_id)
            if fill is not None:
                return {
                    "symbol": fill.symbol, "clientOrderId": client_order_id,
                    "status": "FILLED", "origQty": fill.quantity, "executedQty": fill.quantity,
                    "price": fill.price, "avgPrice": fill.price,
                    "side": fill.side.value.upper(), "type": "LIMIT", "timeInForce": "GTX",
                }
            # resting/filled 어디에도 없음 = 취소/만료(고아 방지 cancel 후 등).
            return {
                "symbol": fallback_symbol, "clientOrderId": client_order_id,
                "status": "CANCELED", "origQty": fallback_qty, "executedQty": 0,
                "price": 0, "avgPrice": 0, "side": None, "type": "LIMIT", "timeInForce": "GTX",
            }

    def place_protective_orders(
        self,
        symbol: str,
        stop_price: Optional[float] = None,
        take_profit_price: Optional[float] = None,
    ) -> Dict[str, Optional[str]]:
        """IMP-A2 (paper 시뮬): protective order 발주 시뮬.

        Paper 환경에서는 PositionMonitor 가 mark cross 시 SL/TP 자동 발화하므로
        실제 server-side 주문 등록은 필요 없음. 본 메서드는 인터페이스 일관성을
        위해 제공하며, position.stop_loss / take_profit_1 을 갱신만 한다.

        Returns:
            {"stop_order_id": <str|None>, "tp_order_id": <str|None>} —
            paper 환경에서는 "paper-stop-<symbol>" / "paper-tp-<symbol>" 같은
            가상 ID 반환.
        """
        # IMP-353: _positions 조회 + Position 필드 mutate 를 guard 로 직렬화(submit_order 와 동일 임계구역).
        with self._position_guard():
            position = self._positions.get(symbol)
            if position is None:
                return {"stop_order_id": None, "tp_order_id": None}
            result: Dict[str, Optional[str]] = {
                "stop_order_id": None,
                "tp_order_id": None,
            }
            if stop_price is not None and stop_price > 0:
                # IMP-SLLOCK: 보호주문 write-back 도 락 하 no-retreat(binance_virtual 와 정합). OFF → legacy.
                if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
                    position.set_stop_loss(stop_price)
                else:
                    position.stop_loss = stop_price
                result["stop_order_id"] = f"paper-stop-{symbol}"
            if take_profit_price is not None and take_profit_price > 0:
                position.take_profit_1 = take_profit_price
                result["tp_order_id"] = f"paper-tp-{symbol}"
        return result

    def _save_positions_to_disk(self) -> None:
        """IMP-353: paper 전체 SSOT(포지션 + 현금) 디스크 저장. 재시작 시 복원용.

        paper 는 거래소 reconcile 이 없으므로 디스크가 유일한 SSOT — quantity/entry/side/SL/TP
        +현금까지 전부 영속한다(binance_virtual 은 metadata-only; 거래소가 qty SSOT).

        codex S1 (2026-06-04): 전체 save(snapshot+tmp.replace)를 `_save_lock` 으로 직렬화한다.
        그렇지 않으면 save A 가 old snapshot 을 뜬 뒤, save B 가 최신 상태로 replace, A 가 늦게
        old 로 replace → 최신 paper SSOT 가 stale 로 되돌아가는 race(재시작 시 상태 왜곡, paper 는
        디스크=SSOT 라 binance_virtual 보다 치명적). `_save_lock` 은 save 전용 — `_positions_lock`
        과 분리되어 monitor SL/TP 집행을 I/O 로 블로킹하지 않는다. snapshot 순회만 `_position_guard`
        로 'dict changed size during iteration' 도 차단. bot.py 의 hasattr-gate 호출도 이 경로."""
        if not getattr(self, "_persist_enabled", False):
            return
        with self._save_lock:
            with self._position_guard():
                payload = {
                    "saved_at": self._clock().isoformat(),
                    "cash_balance": self._cash_balance,
                    "positions": {
                        sym: {
                            "symbol": p.symbol,
                            "quantity": p.quantity,
                            "entry_price": p.entry_price,
                            "leverage": p.leverage,
                            "side": p.side.value if hasattr(p.side, "value") else str(p.side),
                            "stop_loss": p.stop_loss,
                            "take_profit_1": p.take_profit_1,
                            "take_profit_2": p.take_profit_2,
                            "initial_stop_loss": p.initial_stop_loss,
                            "initial_entry_price": getattr(p, "initial_entry_price", None),
                            "pre_promotion_tp1": getattr(p, "pre_promotion_tp1", None),  # IMP-366
                            "max_favorable_r": getattr(p, "max_favorable_r", None),  # IMP-359
                            "time_stop_partial_done": bool(getattr(p, "time_stop_partial_done", False)),  # W2 F1
                            "be_moved_by_r": p.be_moved_by_r,
                            "tp1_hit": p.tp1_hit,
                            "partial_tp1_done": p.partial_tp1_done,
                            "pyramid_legs": p.pyramid_legs,
                            "initial_quantity": p.initial_quantity,
                            "signal_engine": p.signal_engine,
                            "trade_style": p.trade_style.value if hasattr(p.trade_style, "value") else str(p.trade_style),
                            # M-E (2026-07-12): 진입 태그 영속(승격 후 SCALP≠SWING 재귀속용). enum→.value.
                            "entry_trade_style": (
                                p.entry_trade_style.value
                                if hasattr(getattr(p, "entry_trade_style", None), "value")
                                else getattr(p, "entry_trade_style", None)
                            ),
                            "promoted_at": p.promoted_at.isoformat() if getattr(p, "promoted_at", None) else None,
                            "trail_atr_mult": getattr(p, "trail_atr_mult", None),
                            "recent_high": getattr(p, "recent_high", None),
                            "recent_low": getattr(p, "recent_low", None),
                            "opened_at": p.opened_at.isoformat() if p.opened_at else None,
                            # Overhaul P3 (observe-only): zone 구조좌표 persist(재시작 보존).
                            "structural_exit_target": getattr(p, "structural_exit_target", None),
                            "structural_invalidation": getattr(p, "structural_invalidation", None),
                            "exit_target_density": getattr(p, "exit_target_density", 0),
                            "scenario_basis": getattr(p, "scenario_basis", "") or "",
                            "scenario_type": getattr(p, "scenario_type", "") or "",
                            # S4 (전략층): 소유 태그 persist(재시작 보존 — max_concurrent 집계/귀속).
                            "strategy_id": getattr(p, "strategy_id", "") or "",
                            "entry_score": int(getattr(p, "entry_score", 0) or 0),  # E 승격 타점(영속)
                            "fire_mode": getattr(p, "fire_mode", "") or "",
                        }
                        for sym, p in self._positions.items()
                    },
                    # R-1: resting/filled resting 을 positions 와 동일 등급으로 영속(재시작 시 leg2
                    # 체결이 CANCELED 오분류돼 학습 ledger 오염되던 것 봉합). _position_guard 하 스냅샷.
                    "resting_orders": {
                        coid: self._serialize_resting_order(ro)
                        for coid, ro in self._resting_orders.items()
                    },
                    "filled_resting": {
                        coid: self._serialize_fill(fill)
                        for coid, fill in self._filled_resting.items()
                    },
                }
            try:
                self._positions_path.parent.mkdir(parents=True, exist_ok=True)
                # _save_lock 이 전체 save 를 직렬화하므로 tmp 충돌 없음. 그래도 atomic replace 유지.
                tmp = self._positions_path.with_suffix(
                    self._positions_path.suffix + f".{uuid4().hex[:8]}.tmp"
                )
                try:
                    with tmp.open("w", encoding="utf-8") as fh:
                        json.dump(payload, fh, sort_keys=True)
                    tmp.replace(self._positions_path)
                # R-2 latent: json.dump 직렬화 실패((TypeError/ValueError) — 미래 비-primitive
                # 필드가 payload 에 섞이면 발생)를 in-memory 체결 후 상류로 전파하면 desync 를
                # 만든다 → OSError 와 동형으로 tmp 정리 후 warning+계속(저장 실패=상태 미영속뿐).
                except (OSError, TypeError, ValueError):
                    tmp.unlink(missing_ok=True)
                    raise
            except (OSError, TypeError, ValueError) as exc:
                logger.warning("IMP-353 — paper state save failed: %s", exc)

    def _load_state_from_disk(self) -> None:
        """IMP-353: 부팅 시 디스크 SSOT(포지션 + 현금) 복원. 없거나 손상 시 fresh start(starting_balance)."""
        try:
            if not self._positions_path.exists():
                return
            with self._positions_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("IMP-353 — paper state load failed (%s), starting fresh", exc)
            return
        if not isinstance(data, dict):
            return
        cash = data.get("cash_balance")
        if cash is not None:
            try:
                self._cash_balance = float(cash)
            except (TypeError, ValueError):
                logger.warning("IMP-353 — paper cash_balance load skip (bad value: %r)", cash)
        restored = 0
        for sym, d in (data.get("positions", {}) or {}).items():
            try:
                self._positions[sym] = self._deserialize_position(d)
                restored += 1
            except (KeyError, ValueError, TypeError) as exc:
                logger.warning("IMP-353 — paper position load skip %s: %s", sym, exc)
        # R-1: resting/filled resting 복원(구 스키마 = 키 부재 → 빈 dict fail-soft, 기동 무영향).
        # 개별 항목 손상은 skip(부팅 죽이지 않음) — 최악의 경우 그 한 건만 유실.
        r_restored = 0
        for coid, rd in (data.get("resting_orders", {}) or {}).items():
            try:
                self._resting_orders[coid] = self._deserialize_resting_order(rd)
                r_restored += 1
            except (KeyError, ValueError, TypeError) as exc:
                logger.warning("R-1 — paper resting order load skip %s: %s", coid, exc)
        f_restored = 0
        for coid, fd in (data.get("filled_resting", {}) or {}).items():
            try:
                self._filled_resting[coid] = self._deserialize_fill(fd)
                f_restored += 1
            except (KeyError, ValueError, TypeError) as exc:
                logger.warning("R-1 — paper filled-resting load skip %s: %s", coid, exc)
        if restored or r_restored or f_restored:
            logger.info(
                "IMP-353/R-1 — paper state restored: %d position(s), %d resting, "
                "%d filled-resting, cash=%.2f",
                restored, r_restored, f_restored, self._cash_balance,
            )

    @staticmethod
    def _deserialize_position(d: dict) -> Position:
        """IMP-353: 디스크 dict → Position 복원. side/trade_style enum + datetime 파싱."""
        opened = d.get("opened_at")
        promoted = d.get("promoted_at")
        return Position(
            symbol=d["symbol"],
            quantity=float(d["quantity"]),
            entry_price=float(d["entry_price"]),
            leverage=int(d.get("leverage", 1) or 1),
            side=PositionSide(d.get("side", "long")),
            stop_loss=d.get("stop_loss"),
            take_profit_1=d.get("take_profit_1"),
            take_profit_2=d.get("take_profit_2"),
            tp1_hit=bool(d.get("tp1_hit", False)),
            trade_style=TradeStyle(d.get("trade_style", "scalp")),
            # M-E: 진입 태그 복원(구버전 키없음→None→__post_init__ 가 trade_style 로 폴백, 하위호환).
            entry_trade_style=d.get("entry_trade_style") or None,
            pyramid_legs=int(d.get("pyramid_legs", 0) or 0),
            initial_quantity=float(d.get("initial_quantity", 0.0) or 0.0),
            opened_at=datetime.fromisoformat(opened) if opened else None,
            partial_tp1_done=bool(d.get("partial_tp1_done", False)),
            recent_high=d.get("recent_high"),
            recent_low=d.get("recent_low"),
            initial_stop_loss=d.get("initial_stop_loss"),
            be_moved_by_r=bool(d.get("be_moved_by_r", False)),
            signal_engine=d.get("signal_engine", "") or "",
            trail_atr_mult=d.get("trail_atr_mult"),
            promoted_at=datetime.fromisoformat(promoted) if promoted else None,
            initial_entry_price=d.get("initial_entry_price"),
            pre_promotion_tp1=d.get("pre_promotion_tp1"),  # IMP-366
            max_favorable_r=d.get("max_favorable_r"),  # IMP-359
            time_stop_partial_done=bool(d.get("time_stop_partial_done", False)),  # W2 F1(구버전 키없음→False)
            # Overhaul P3 (observe-only): zone 구조좌표 복원(구버전 디스크 → 키 없으면 default = 하위호환).
            structural_exit_target=d.get("structural_exit_target"),
            structural_invalidation=d.get("structural_invalidation"),
            exit_target_density=int(d.get("exit_target_density", 0) or 0),
            scenario_basis=d.get("scenario_basis", "") or "",
            scenario_type=d.get("scenario_type", "") or "",
            # S4 (전략층): 구버전 디스크 = 키 없음 → ""(미태깅, 하위호환 — 캡 집계서 미집계).
            strategy_id=d.get("strategy_id", "") or "",
            entry_score=int(d.get("entry_score", 0) or 0),  # E 승격 타점(구버전 키없음→0 하위호환)
            fire_mode=d.get("fire_mode", "") or "",
        )

    # ─────────────────────────────────────────────────────────────────────────
    # R-1 (2026-07-11): resting/filled resting 직렬화 헬퍼 — positions 영속과 동일 등급.
    # OrderRequest/OrderFill 은 frozen dataclass → enum(.value)·datetime(isoformat)만 변환하고
    # 나머지 필드는 asdict 그대로(JSON-safe primitive). 복원은 유효 필드 필터로 스키마 drift 흡수.
    # 체결 시뮬 수식·포지션 병합 회계는 무접촉(순수 상태 영속).
    # ─────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _serialize_order_request(req: OrderRequest) -> dict:
        """OrderRequest(frozen) → JSON-safe dict. side/order_type enum → .value(내부 소문자)."""
        d = asdict(req)
        d["side"] = req.side.value
        d["order_type"] = req.order_type.value
        return d

    @staticmethod
    def _deserialize_order_request(d: dict) -> OrderRequest:
        """dict → OrderRequest. 유효 필드만 통과(구/신 스키마 호환) + side/order_type enum 복원."""
        kwargs = {k: v for k, v in d.items() if k in _ORDER_REQUEST_FIELDS}
        kwargs["side"] = OrderSide(kwargs["side"])
        kwargs["order_type"] = OrderType(kwargs.get("order_type", OrderType.LIMIT.value))
        return OrderRequest(**kwargs)

    @classmethod
    def _serialize_resting_order(cls, ro: _RestingOrder) -> dict:
        """_RestingOrder → JSON-safe dict(요청·지정가·생성시각)."""
        return {
            "order_id": ro.order_id,
            "request": cls._serialize_order_request(ro.request),
            "limit_price": ro.limit_price,
            "created_at": ro.created_at.isoformat() if ro.created_at else None,
            "expires_at": ro.expires_at.isoformat() if ro.expires_at else None,  # F2
        }

    @classmethod
    def _deserialize_resting_order(cls, d: dict) -> _RestingOrder:
        """dict → _RestingOrder(재시작 복원). created_at 부재 시 now_kst() fail-soft.
        F2: expires_at 부재(구 레코드) → None(TTL 검사 skip=fail-open, 기존 거동 유지)."""
        created = d.get("created_at")
        expires = d.get("expires_at")
        return _RestingOrder(
            order_id=d["order_id"],
            request=cls._deserialize_order_request(d["request"]),
            limit_price=float(d["limit_price"]),
            created_at=datetime.fromisoformat(created) if created else now_kst(),
            expires_at=datetime.fromisoformat(expires) if expires else None,
        )

    @staticmethod
    def _serialize_fill(fill: OrderFill) -> dict:
        """OrderFill(frozen) → JSON-safe dict. side enum → .value + timestamp isoformat."""
        d = asdict(fill)
        d["side"] = fill.side.value
        d["timestamp"] = fill.timestamp.isoformat() if fill.timestamp else None
        return d

    @staticmethod
    def _deserialize_fill(d: dict) -> OrderFill:
        """dict → OrderFill(재시작 복원). timestamp 부재 시 now_kst() fail-soft."""
        ts = d.get("timestamp")
        return OrderFill(
            symbol=d["symbol"],
            side=OrderSide(d["side"]),
            quantity=float(d["quantity"]),
            price=float(d["price"]),
            fee=float(d["fee"]),
            slippage_bps=float(d.get("slippage_bps", 0.0) or 0.0),
            timestamp=datetime.fromisoformat(ts) if ts else now_kst(),
            realized_pnl=float(d.get("realized_pnl", 0.0) or 0.0),
        )

    def _record_order(self, result: OrderResult) -> None:
        self._orders.append(result)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        with self._log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(self._serialize_result(result), sort_keys=True) + "\n")

    def _serialize_result(self, result: OrderResult) -> dict:
        payload = asdict(result)
        payload["status"] = result.status.value
        payload["request"]["side"] = result.request.side.value
        payload["request"]["order_type"] = result.request.order_type.value
        if result.fill is not None:
            payload["fill"]["side"] = result.fill.side.value
            payload["fill"]["timestamp"] = result.fill.timestamp.isoformat()
        return payload
