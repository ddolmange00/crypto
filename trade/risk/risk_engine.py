"""Risk gate for all automatic entries."""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from config.settings import Settings
from trade.execute.base import OrderRequest, OrderSide, Position, PositionSide
from trade.risk.kill_switch import (
    KillSwitch,
    should_block_entry,
    should_block_exit,
    protective_exit_carveout_enabled,
    format_kill_status,
)
from trade.risk.liquidation_gate import (
    check_blended_addon_liquidation_buffer,
    check_sl_liquidation_buffer,
)
from trade.infra.common.time_utils import today_kst

logger = logging.getLogger(__name__)

# D8 (AB-0027): regime risk-OFF 시 한도 타이트닝(tighten-only). import 실패 → identity(정적값).
try:
    from trade.risk.regime_limits import (
        resolve_concurrent_cap as _d8_concurrent_cap,
        resolve_single_symbol_pct as _d8_single_symbol_pct,
    )
except Exception:  # noqa: BLE001
    def _d8_concurrent_cap(static, regime, **_k):  # type: ignore[misc]
        return static

    def _d8_single_symbol_pct(static, regime, **_k):  # type: ignore[misc]
        return static



@dataclass(frozen=True)
class RiskContext:
    equity: float
    open_positions: Dict[str, Position]
    mark_prices: Dict[str, float]
    daily_pnl: float = 0.0
    consecutive_losses: int = 0


def compute_used_margin(
    open_positions: Optional[Dict[str, Position]],
    mark_prices: Optional[Dict[str, float]],
) -> float:
    """전 오픈 포지션의 사용 증거금 합계 = Σ(qty_i × mark_i / leverage_i).

    총노출 증거금 예산(``max_total_margin_pct``)의 계산 SSOT(2026-07-10 — count 동시보유
    한도 폐기 대체). executor._position_size(잔여 예산만큼 축소진입)와
    RiskEngine.evaluate_order(초과 차단 안전망)가 **동일 함수**를 공유해 이원화 방지.
    mark 불명/비양수 → entry_price 폴백(진입 자본 근사). leverage 최소 1 clamp.
    """
    total = 0.0
    for _sym, _pos in (open_positions or {}).items():
        _mark = mark_prices.get(_sym) if mark_prices else None
        if _mark is None or not math.isfinite(_mark) or _mark <= 0:
            _mark = getattr(_pos, "entry_price", 0.0)
        if _mark is None or not math.isfinite(_mark) or _mark <= 0:
            continue
        try:
            _lev = max(1, int(getattr(_pos, "leverage", 1) or 1))
        except (TypeError, ValueError):
            _lev = 1
        _qty = getattr(_pos, "quantity", 0.0) or 0.0
        total += (_qty * _mark) / _lev
    return total


def pending_resting_margin(
    registry: Optional[object] = None,
    *,
    default_leverage: int = 1,
    exclude_coid: Optional[str] = None,
) -> float:
    """resting(미체결·WORKING) maker 진입 주문이 확정 커밋하는 증거금 합계 (R-2 예약 SSOT).

    거래소/paper 에 resting 중인 leg2·maker LIMIT 은 체결 시 증거금을 확정 커밋하지만
    ``compute_used_margin``(오픈 포지션만 합산)에는 계상되지 않는다 → resting 동안(TTL 최장
    120분) 타 심볼 진입이 그 헤드룸을 소진해 Σ증거금 > equity×max_total_margin_pct 가 될 수
    있다(deep-review R-2 근본원인①). 본 함수가 그 예약분을 별도로 집계해 소비처(executor
    사이징 · RiskEngine 안전망)가 ``used_margin`` 과 **가산**하게 한다 — ``compute_used_margin``
    시그니처/순수성은 보존(회귀면 최소; 소비처 2곳만 +1줄).

    데이터 원천 = maker_order_registry(디스크 영속·venue 무관)의 blocking(미종결) 레코드.
    margin_i = residual_qty_i × price_i / leverage_i,  residual = orig_qty − executed_qty.
    (체결된 부분은 오픈 포지션으로 흡수돼 ``compute_used_margin`` 이 이미 계상 → 잔여만 예약.)
    체결→흡수 사이(거래소 executed 반영 vs registry.executed_qty 폴링 갱신 지연)에는 residual 이
    실제보다 커 **과대예약**(보수 방향)이 될 수 있으나 진입을 더 *억제*할 뿐이라 허용한다.

    ``exclude_coid`` (F1, R-2 마감): 지정 시 그 client_order_id 레코드를 합산에서 제외한다. 소비처
    중 RiskEngine 안전망은 leg2/maker 주문을 registry 예약(check_and_reserve=SUBMITTING blocking)한
    **뒤** 그 주문 자신을 evaluate_order 로 통과시키므로, 여기서 그 주문의 pending 예약(1회) + 안전망의
    ``_new_margin``(1회)이 겹쳐 **자기-이중계상**(헤드룸∈[1×,2×) 구간 체계적 오거부)이 된다 →
    평가 대상 coid 를 제외해 정확히 1회(=_new_margin)만 계상. 기본 None=기존 거동(제외 없음). executor
    ``_position_size`` 는 신규 진입 사이징(자기 레코드가 아직 registry 에 없음)이라 미지정(무영향).

    leverage: 레코드에 기록된 int 를 사용(생산 경로 submit_post_only_limit_and_reserve 가 항상
    주입). 미기록(legacy/corrupt record) → ``default_leverage``(호출부가 settings.default_leverage
    주입)로 해소. ⚠️ ``compute_used_margin`` 과 **min-1 clamp 만 동일**하고 결손 lev 폴백은 다르다:
    used 는 하드코딩 1, pending 은 default_leverage(settings 기본=3). 생산 경로가 항상 int leverage 를
    주입하므로 라이브에서 결손 record 도달 확률 ≈0(clamp 규칙만 공유, 임의 상수 하드코딩 아님).
    registry unhealthy/load 실패 → 0.0(가산 예약을 못 하는 것뿐, 기존 baseline 보다 관대해지지
    않음 — 안전 불변식: 예약은 진입을 더 허용하는 방향으로 바뀌지 않는다).
    """
    try:
        if registry is None:
            from trade.execute.maker_order_registry import (
                get_maker_working_order_registry,
            )
            registry = get_maker_working_order_registry()
        if registry is None:
            return 0.0
        records = registry.load()
    except Exception as exc:  # noqa: BLE001 — registry 불가 → 예약 0(가산만 하는 보수 함수)
        logger.warning("[pending_resting_margin] registry unavailable → 0: %s", exc)
        return 0.0
    try:
        _def_lev = max(1, int(default_leverage))
    except (TypeError, ValueError):
        _def_lev = 1
    total = 0.0
    for _coid, _rec in (records or {}).items():
        if exclude_coid is not None and _coid == exclude_coid:
            continue  # F1: 평가 중인 주문 자신의 예약 레코드 제외(자기-이중계상 방지)
        if not getattr(_rec, "is_blocking", False):
            continue  # 종결(FILLED/CANCELED/EXPIRED/REJECTED) → 커밋 없음
        try:
            _orig = float(_rec.orig_qty or 0)
            _exe = float(_rec.executed_qty or 0)
            _px = float(_rec.price or 0)
        except (TypeError, ValueError):
            continue
        _residual = _orig - _exe
        if _residual <= 0 or _px <= 0 or not math.isfinite(_px):
            continue
        _lev_raw = getattr(_rec, "leverage", None)
        try:
            _lev = int(_lev_raw) if _lev_raw is not None else _def_lev
        except (TypeError, ValueError):
            _lev = _def_lev
        _lev = max(1, _lev)
        total += (_residual * _px) / _lev
    return total


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reasons: Tuple[str, ...]


class RiskRejected(RuntimeError):
    """Raised when an order fails the risk gate."""


class RiskEngine:
    def __init__(self, settings: Settings, kill_switch: Optional[KillSwitch] = None) -> None:
        self._settings = settings
        self._kill_switch = kill_switch or KillSwitch()
        self._daily_pnl: float = 0.0
        self._consecutive_losses: int = 0
        self._daily_reset_date: Optional[str] = None  # "YYYY-MM-DD" 형식
        # IMP-365 [S1]: daily_pnl/연속손실 디스크 영속 (opt-in via enable_persistence).
        # 기본은 None → 디스크 I/O 없음 (테스트/단순 사용은 기존 동작 그대로).
        # bot.py / main.py 부팅 시 enable_persistence() 로 활성화.
        self._persist_path: Optional[str] = None
        self._persist_mode: str = ""
        # IMP-365 [S1] (Codex F3): counter RMW + 디스크 영속 직렬화 (동시 close/reverse-exit
        # 의 lost-update·tmp 파일 race 차단). RLock=재진입 안전.
        self._state_lock = threading.RLock()
        # IMP-365 [S1] (Codex G1): persistence ON 인데 저장파일이 손상/비dict 이면 복원 실패
        # → 당일 손실상태 불명. fail-OPEN(0으로 시작) 대신 신규 진입 fail-CLOSED (청산은 허용).
        # 정상 file-missing(첫 실행)은 손상 아님. 복구: 다음 record_trade_result 가 valid 재기록.
        self._risk_state_corrupt: bool = False

    def enable_persistence(self, path: str, mode: str = "") -> None:
        """IMP-365 [S1]: daily_pnl/연속손실 디스크 영속 활성화 + 기존 상태 복원.

        재시작마다 RiskEngine 이 0으로 초기화되어 당일 손실/연속손실 한도가 우회되던 문제 수정.
        ``mode`` (venue: paper / binance_virtual) 가 저장값과 다르면 무시(venue 분리).
        Rollback: settings.risk_state_persist_enabled=False (호출 안 함) → 기존 메모리 전용 동작.
        """
        self._persist_path = path
        self._persist_mode = str(mode or "")
        self._load_persisted_state()

    def _load_persisted_state(self) -> None:
        if not self._persist_path:
            return
        import json
        import os
        if not os.path.exists(self._persist_path):
            return
        try:
            with open(self._persist_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                # Codex G1: 파일은 있으나 비-dict = 손상 → fail-closed 표시.
                self._risk_state_corrupt = True
                logger.error(
                    "[IMP-365] risk state 손상(non-dict): %s — 진입 fail-closed", self._persist_path
                )
                return
            # venue 불일치 시 타 venue 상태 carry 방지 (mode 미지정이면 검사 생략).
            if self._persist_mode and str(data.get("mode", "")) != self._persist_mode:
                return
            stored_date = str(data.get("date", "")) or None
            # Codex F2: KST 거래일 기준 (host TZ 무관). record_trade_result 와 동일 기준.
            today = today_kst()
            if stored_date != today:
                # 날짜 바뀜 → 당일 카운터 리셋 (저장값 무시). 연속손실은 일 경계로 리셋되는
                # 기존 record_trade_result 의미와 일치.
                return
            self._daily_pnl = float(data.get("daily_pnl", 0.0) or 0.0)
            self._consecutive_losses = int(data.get("consecutive_losses", 0) or 0)
            self._daily_reset_date = stored_date
            logger.info(
                "[IMP-365] risk state 복원 — daily_pnl=%.4f consec_losses=%d (date=%s)",
                self._daily_pnl, self._consecutive_losses, stored_date,
            )
        except Exception as exc:  # noqa: BLE001
            # Codex G1: JSON 파싱 실패 등 손상 → 당일 손실상태 불명 → 진입 fail-closed.
            self._risk_state_corrupt = True
            logger.error(
                "[IMP-365] risk state load 실패(손상 추정) %s: %s — 진입 fail-closed",
                self._persist_path, exc,
            )

    def _save_persisted_state(self) -> bool:
        """Returns True iff state was atomically written to disk (또는 영속 비활성)."""
        if not self._persist_path:
            return True  # 영속 비활성 — no-op 성공
        import json
        import os
        try:
            payload = {
                "date": self._daily_reset_date or "",
                "daily_pnl": self._daily_pnl,
                "consecutive_losses": self._consecutive_losses,
                "mode": self._persist_mode,
            }
            os.makedirs(os.path.dirname(self._persist_path), exist_ok=True)
            # Codex F3: process-unique tmp → 동시 writer 가 같은 tmp 를 덮어쓰는 손상 차단.
            tmp = f"{self._persist_path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, self._persist_path)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IMP-365] risk state persist failed (ignored): %s", exc)
            return False

    def _maybe_rollover_locked(self) -> bool:
        """_state_lock 보유 가정. KST 거래일 경계를 넘었으면 일손실/연속손실 카운터를 리셋.

        일손실·연속손실 한도는 '당일' 진입 브레이크다 — 날이 바뀌면 풀려야 한다. 기존엔 이 리셋이
        record_trade_result(체결 시)에서만 일어나, 자정 이후 무체결(flat) 상태면 전일 한도가 신규
        진입을 계속 차단(close 없음 → record_trade_result 미호출 → 영영 리셋 안 됨 = 재시작 전까지
        데드락)했다. 그래서 *읽기 경로*(get_risk_context_update / evaluate_order)에서도 lazy 리셋한다.

        리셋 발생 시 True, 같은 날이면 no-op False. 영속은 호출부 책임(record 는 항상 persist;
        읽기 경로는 in-memory 만 — 디스크는 다음 record_trade_result 또는 재시작 load 가 정합화).
        """
        today = today_kst()  # Codex F2: KST 거래일 (host TZ 무관)
        if self._daily_reset_date != today:
            self._daily_pnl = 0.0
            self._consecutive_losses = 0
            self._daily_reset_date = today
            return True
        return False

    def record_trade_result(self, realized_pnl: float) -> None:
        """체결 후 손익 기록. Executor에서 호출."""
        # deep-review 2차 (S2): NaN 1건이 daily_pnl 누산기를 영구 NaN 화(일손실·연속손실 브레이크
        # 비교가 전부 False = 침묵 무력화, 디스크 영속으로 고정 + nan<0 False 라 연속손실도 오리셋)
        # — 무시(+경고)가 유일하게 브레이크 무결성을 보존하는 방향.
        if not math.isfinite(realized_pnl):
            logger.warning("record_trade_result: non-finite pnl ignored: %r", realized_pnl)
            return
        # Codex F3: counter RMW + 영속을 락으로 직렬화 (동시 close 의 lost-update 차단).
        with self._state_lock:
            self._maybe_rollover_locked()  # 일 경계 리셋(같은 날이면 no-op)
            self._daily_pnl += realized_pnl
            if realized_pnl < 0:
                self._consecutive_losses += 1
            else:
                self._consecutive_losses = 0
            # IMP-365: 갱신 즉시 디스크 영속 (활성화된 경우만).
            _saved = self._save_persisted_state()
            # Codex G1/H1: valid 상태를 **디스크에 실제로 재기록 성공한 경우에만** 손상 플래그
            # 해제. 저장 실패(disk full/권한)면 손상 파일이 그대로이므로 fail-closed 유지.
            if self._persist_path:
                if _saved:
                    self._risk_state_corrupt = False
                else:
                    # Codex(2026-06-08) S1: persist 활성인데 save 실패 → 방금 기록한 당일 손실이
                    # 메모리에만 존재(디스크 미반영). 이 상태로 재시작하면 load 가 stale/old disk
                    # state 를 읽어 당일 손실을 잃고 손실한도가 우회된다. fail-closed 표시 → 신규
                    # 진입 차단(청산은 reduce_only 면제로 계속 가능 → 그 close 의 record 가 save 를
                    # 재시도 → 디스크 회복 시 위 분기에서 corrupt 해제 = self-healing).
                    self._risk_state_corrupt = True

    def get_risk_context_update(self) -> dict:
        """현재 누적 손익/연속손실 반환. KST 일 경계가 지났으면 먼저 lazy 리셋(rollover gap 수정)."""
        with self._state_lock:
            self._maybe_rollover_locked()  # 자정 이후 무체결 상태에서도 전일 한도 자동 해제
            return {
                "daily_pnl": self._daily_pnl,
                "consecutive_losses": self._consecutive_losses,
            }

    @property
    def kill_switch(self) -> KillSwitch:
        return self._kill_switch

    def evaluate_order(self, request: OrderRequest, context: RiskContext) -> RiskDecision:
        reasons: List[str] = []

        # in-memory kill switch = entry-block 계약(fail-CLOSED on entry / fail-OPEN on exit).
        # reduce_only 청산은 면제 — disk entry-block(:아래 `should_block_entry() and not
        # reduce_only`)·ALL_BLOCK(protective_sl 면제)와 동일하게 보호 SL/청산이 갇히지 않게 한다.
        # (W5 마감 deep-review #1: 구 무조건 차단은 두 disk 경로와 비대칭 latent_coupling §3-J —
        #  현 dormant(생산 .trip() 0)이나 미래 배선 시 보호 SL 청산 trapping. 착수 시점 계약 통일.)
        if self._kill_switch.tripped and not request.reduce_only:
            reasons.append(f"Kill switch active: {self._kill_switch.reason}")
        # Also check disk-persisted kill switch (survives restarts)
        if should_block_entry() and not request.reduce_only:
            label = format_kill_status(short=False) or "disk kill switch active"
            reasons.append(f"Disk kill switch: {label}")
        # F3 (G18 생존갭): ALL_BLOCK 이어도 *정적 보호 SL*(protective_sl_exit 표식 reduce_only)만 통과
        # = risk 축소·파산선 사수. event_reducer/reverse-exit/LLM 등 *다른* reduce_only 는 ALL_BLOCK 차단
        # 유지(Codex S1: carve-out 을 SL 전용으로 좁힘 — reduce_only 전체 개방 금지). carve-out OFF→전부 차단.
        _protective_sl_exempt = (
            request.reduce_only
            and getattr(request, "protective_sl_exit", False)
            and protective_exit_carveout_enabled()
        )
        if should_block_exit() and request.reduce_only and not _protective_sl_exempt:
            reasons.append("Disk kill switch: 매매 전면 차단 (ALL_BLOCK)")
        # IMP-363 [S1]: universe(symbols) 밖이라도 reduce_only 청산은 면제.
        # (CRYPTO_UNIVERSE_TIER 동적 축소/복원 포지션이 현재 symbols 밖이면 청산이
        #  막혀 포지션 갇힘 — 신규 진입 universe 와 기존 포지션 청산 universe 분리.
        #  청산 자체의 정합성은 _evaluate_long/short_exit 의 포지션 존재·수량 검증으로 보장.)
        _symbol_exit_exempt = request.reduce_only and getattr(
            self._settings, "reduce_only_symbol_exempt_enabled", True
        )
        if request.symbol not in self._settings.symbols and not _symbol_exit_exempt:
            reasons.append("Symbol is outside approved universe")
        # leverage cap — 진입 주문에만 적용. reduce_only(청산/부분청산)는 기존
        # 포지션 leverage 그대로 전송해야 하므로 cap 체크 skip (모드 변경으로
        # cap 낮아져도 보유 포지션 청산은 차단되면 안 됨).
        if not request.reduce_only and request.leverage > self._settings.max_leverage:
            reasons.append("Leverage exceeds configured cap")
        # IMP-362 [S1]: equity<=0(전액소진/동기화오류)에서도 reduce_only 청산은 면제.
        # equity 양수 검사는 신규/증액 진입에만 적용 — 그렇지 않으면 SL/TP/TIME_STOP
        # 청산(reduce_only)이 거부되어 포지션이 갇힌다. 청산 정합성은 exit 검증으로 보장.
        _equity_exit_exempt = request.reduce_only and getattr(
            self._settings, "reduce_only_equity_exempt_enabled", True
        )
        if context.equity <= 0 and not _equity_exit_exempt:
            reasons.append("Equity must be positive")
        # deep-review 2차 (S1): NaN equity/quantity 는 모든 캡 비교(notional·risk·heat)가 False 로
        # 관통되어 무제한 통과 → 명시 차단 (reasons 누적 — early-return 아님).
        # 3차 교정: equity finite 는 IMP-362 equity<=0 면제와 동일 패턴(_equity_exit_exempt)으로
        # reduce_only 청산 면제 — 보호 SL 청산 차단은 위험 방향(포지션 무방비 잔류,
        # ALL_BLOCK protective-SL carve-out 과 동일 도리). quantity finite 는 무조건 유지
        # (계좌상태 아닌 주문 자체 무결성 — NaN qty 는 청산도 실행 불능·회계 오염).
        if not math.isfinite(context.equity) and not _equity_exit_exempt:
            reasons.append("Equity must be a finite number")
        if not math.isfinite(request.quantity):
            reasons.append("Quantity must be a finite number")
        # Loss-limit gates are entry brakes. Reduce-only exits and partial exits
        # must remain available so the bot can lower risk after the limit trips.
        if not request.reduce_only:
            # IMP-365 [S1] (Codex G1): persistence 손상으로 당일 손실상태 불명이면 신규 진입
            # fail-closed (청산은 위에서 면제됨). 복구: record_trade_result 가 valid 재기록.
            if self._risk_state_corrupt:
                reasons.append("risk_state corrupt — entry fail-closed (reset/close to recover)")
            # IMP-365 [S1] (Codex F1): caller context 가 손실상태를 누락(예: WS 진입 경로)
            # 하거나 stale(같은 cycle 내 reverse-exit 손실 미반영) 하게 넘겨도 loss gate 가
            # 우회되지 않도록, 내부 SSOT(self._daily_pnl/_consecutive_losses)와 worst-case 병합.
            # Codex G2: 내부 카운터는 _state_lock 하에 원자 snapshot 으로 읽어 record 와 정합.
            # rollover gap 수정: 읽기 직전 lazy 일경계 리셋 → 자정 이후 무체결(flat) 상태에서도
            # 전일 한도가 신규 진입을 영구 차단(데드락)하지 않게 한다(같은 날이면 no-op).
            with self._state_lock:
                self._maybe_rollover_locked()
                _int_daily = self._daily_pnl
                _int_consec = self._consecutive_losses
            _eff_daily = min(context.daily_pnl, _int_daily)
            _eff_consec = max(context.consecutive_losses, _int_consec)
            if _eff_daily <= -(context.equity * self._settings.max_daily_loss_pct):
                reasons.append("Daily loss limit reached")
            if _eff_consec >= self._settings.max_consecutive_losses:
                reasons.append("Consecutive loss limit reached")

        # Correlation risk: 신규 진입 시 같은 방향 동시 포지션 제한
        if not request.reduce_only:
            new_is_long = request.side == OrderSide.BUY
            same_dir_count = sum(
                1 for sym, pos in context.open_positions.items()
                if sym != request.symbol
                if (pos.side == PositionSide.LONG) == new_is_long
            )
            max_same_dir = self._settings.max_same_direction_positions
            if self._settings.enforce_position_count_caps and same_dir_count >= max_same_dir:
                direction_label = "long" if new_is_long else "short"
                reasons.append(
                    f"correlation risk: {same_dir_count} {direction_label} position(s) "
                    f"already open (max={max_same_dir})"
                )

            # Phase D — max_concurrent_positions (multi-symbol 동시 진입 cap)
            max_concurrent = getattr(self._settings, "max_concurrent_positions", 0) or 0
            # D8: regime risk-OFF 시 cap 타이트닝(tighten-only). off/observe → static(무변경).
            max_concurrent = _d8_concurrent_cap(
                max_concurrent, getattr(request, "regime", "neutral") or "neutral",
                open_count=len(context.open_positions), symbol=request.symbol,
            )
            if self._settings.enforce_position_count_caps and max_concurrent > 0:
                # 신규 symbol 추가 시에만 cap 적용 (기존 symbol 증액은 통과)
                if request.symbol not in context.open_positions:
                    if len(context.open_positions) >= max_concurrent:
                        reasons.append(
                            f"max_concurrent_positions cap reached "
                            f"({len(context.open_positions)}/{max_concurrent})"
                        )

            # IMP-075 (10차 검수 — 결함 2): tier 별 max_open_per_tier 적용.
            # YAML cell 의 max_open_per_tier (BTC=2, small_alt off=1) 활용 —
            # 같은 tier 내 동시 보유 cap. 신규 symbol 진입 시에만 체크.
            try:
                from trade.entry.threshold_resolver import resolve as _resolve_th
                from trade.observe.market_context.tier import classify_symbol_tier
                if (self._settings.enforce_position_count_caps
                        and request.symbol not in context.open_positions):
                    _new_tier = classify_symbol_tier(request.symbol)
                    _th_t = _resolve_th(
                        request.symbol,
                        getattr(request, "trade_style", "scalp") or "scalp",
                        getattr(request, "regime", "neutral") or "neutral",
                    )
                    _tier_cap = int(_th_t.get("max_open_per_tier", 0) or 0)
                    if _tier_cap > 0:
                        _same_tier_count = sum(
                            1 for sym in context.open_positions
                            if classify_symbol_tier(sym) == _new_tier
                        )
                        if _same_tier_count >= _tier_cap:
                            reasons.append(
                                f"max_open_per_tier cap reached "
                                f"({_same_tier_count}/{_tier_cap} {_new_tier})"
                            )
            except Exception as _exc:  # noqa: BLE001
                reasons.append(f"tier_cap_internal_error:{_exc}")

            # Phase D — Correlation guard (고상관 동시 방향 진입 차단)
            # IMP-075 (10차 검수 — 결함 3): tier-aware correlation threshold.
            # YAML cell 의 correlation_block_rho (BTC 0.85~0.90 / small_alt 0.65~0.70)
            # 사용 — 정적 0.80 단일 임계 대신 신규 진입 심볼의 tier 기준.
            try:
                from trade.risk.correlation_guard import is_correlated_entry_blocked
                from trade.entry.threshold_resolver import resolve as _rt
                _th_corr = _rt(
                    request.symbol,
                    getattr(request, "trade_style", "scalp") or "scalp",
                    getattr(request, "regime", "neutral") or "neutral",
                )
                thr = float(_th_corr.get(
                    "correlation_block_rho",
                    getattr(self._settings, "correlation_block_threshold", 0.80),
                ))
                blocked, why = is_correlated_entry_blocked(
                    new_symbol=request.symbol,
                    new_side="long" if new_is_long else "short",
                    open_positions=context.open_positions,
                    threshold=thr,
                )
                if blocked:
                    reasons.append(why)
            except Exception as _exc:  # noqa: BLE001
                # 가드 자체 실패는 진입 차단 사유로 격상하지 않음 (CLAUDE.md §0-C 회피 X
                # — 진단용 reasons 미추가, logger 만 남기는 패턴은 silent fail.
                # 따라서 예외를 reasons 에 명시 기록).
                reasons.append(f"correlation_guard_internal_error:{_exc}")

            # IMP-050: 포트폴리오 열관리 (Portfolio Heat Limit)
            # total_heat = Σ(실제손실위험_i / equity). 0.0 이면 비활성.
            _max_heat = getattr(self._settings, "max_portfolio_heat_pct", 0.0) or 0.0
            if _max_heat > 0 and context.equity > 0:
                # IMP-364 [S1]: 생산자(bot.py 진입 컨텍스트)가 모든 오픈 포지션 mark 를
                # 채우는 것이 1차 (heat 정확 계산). heat 가격 결정:
                #   - ON: 공급 mark 와 추적 extreme 을 side-aware 보수 결합 →
                #     long = max(mark, recent_high), short = min(mark, recent_low).
                #     (Codex G3: 공급 mark 가 stale(저평가) 여도 recent_high 와 max 취해 과대평가측=안전.
                #      Codex F4: entry_price 는 상승 포지션 과소계산→cap 우회라 제외.)
                #     둘 다 없으면(pre-TP1·신규·스냅샷 부재) fail-closed = 신규 진입 차단.
                #   - OFF: 기존 동작 (공급 mark 만, 없으면 skip → 과소계산, 롤백용).
                _heat_failclosed = getattr(
                    self._settings, "portfolio_heat_failclosed_enabled", True
                )
                _current_heat = 0.0
                for _sym, _pos in context.open_positions.items():
                    _supplied = context.mark_prices.get(_sym)
                    _supplied = _supplied if (_supplied is not None and _supplied > 0) else None
                    if _heat_failclosed:
                        if _pos.side == PositionSide.LONG:
                            _ext = _pos.recent_high if (_pos.recent_high and _pos.recent_high > 0) else None
                            _cands = [v for v in (_supplied, _ext) if v is not None]
                            _mp = max(_cands) if _cands else None
                        else:
                            _ext = _pos.recent_low if (_pos.recent_low and _pos.recent_low > 0) else None
                            _cands = [v for v in (_supplied, _ext) if v is not None]
                            _mp = min(_cands) if _cands else None
                    else:
                        _mp = _supplied  # OFF: 공급 mark 만 (기존 동작)
                    if _mp is None or _mp <= 0:
                        # 가격 불명 — 기존(OFF): skip(과소계산). fail-closed(ON): 신규 진입 차단.
                        if _heat_failclosed:
                            reasons.append(
                                f"portfolio_heat_unknown_mark: {_sym} mark 불명 → fail-closed"
                            )
                        continue
                    if _pos.stop_loss is None:
                        # stop 미정 = 정의된 손실위험 없음 → heat 기여 0 (기존 동작 유지).
                        continue
                    if _pos.side == PositionSide.LONG:
                        _heat_i = max(0.0, (_mp - _pos.stop_loss) * _pos.quantity)
                    else:
                        _heat_i = max(0.0, (_pos.stop_loss - _mp) * _pos.quantity)
                    _current_heat += _heat_i / context.equity
                # 신규 주문의 예상 heat
                _new_mark = context.mark_prices.get(request.symbol) or request.price
                if _new_mark and _new_mark > 0 and request.stop_loss is not None:
                    if new_is_long:
                        _new_heat = max(0.0, (_new_mark - request.stop_loss) * request.quantity) / context.equity
                    else:
                        _new_heat = max(0.0, (request.stop_loss - _new_mark) * request.quantity) / context.equity
                    if _current_heat + _new_heat > _max_heat:
                        reasons.append(
                            f"portfolio_heat_cap: current={_current_heat:.4f}"
                            f" + new={_new_heat:.4f} > max={_max_heat:.4f}"
                        )

            # 총노출 증거금 예산 (2026-07-10 — count 동시보유 한도 폐기 대체): 사용증거금 합 +
            # 신규주문증거금 ≤ equity × max_total_margin_pct. 정상 진입은 executor._position_size
            # 가 잔여만큼 축소(size-down)해 통과하므로, 여기 차단은 축소를 거치지 않은 경로
            # (add-on/leg2/LLM)의 예산 초과에 대한 최종 안전망. 계산 = compute_used_margin(SSOT).
            _max_total_margin = getattr(self._settings, "max_total_margin_pct", 0.0) or 0.0
            if _max_total_margin > 0 and context.equity > 0:
                _used_margin = compute_used_margin(
                    context.open_positions, context.mark_prices
                )
                # R-2 ①: resting(미체결 leg2/maker) 확정 커밋 증거금도 예산에서 예약(가산 보수).
                # F1: 이 주문 자신이 이미 registry 에 예약(SUBMITTING)된 leg2/maker 면 그 coid 를
                # 제외해 pending(자기 예약)+_new_margin 자기-이중계상 방지(제외 후에도 _new_margin 으로 1회 계상).
                _pending_margin = pending_resting_margin(
                    default_leverage=getattr(self._settings, "default_leverage", 1),
                    exclude_coid=getattr(request, "client_order_id", None),
                )
                _new_mark = context.mark_prices.get(request.symbol) or request.price
                if _new_mark and math.isfinite(_new_mark) and _new_mark > 0:
                    _new_margin = (request.quantity * _new_mark) / max(1, request.leverage)
                    _budget = context.equity * _max_total_margin
                    if _used_margin + _pending_margin + _new_margin > _budget + 1e-8:
                        reasons.append(
                            f"total_margin_budget_cap: used={_used_margin:.2f}"
                            f" + pending={_pending_margin:.2f}"
                            f" + new={_new_margin:.2f} > "
                            f"equity*{_max_total_margin:.2f}={_budget:.2f}"
                        )

        if request.side == OrderSide.BUY:
            if request.reduce_only:
                # Closing a short — validate there is an open short position
                self._evaluate_short_exit(request, context, reasons)
            else:
                # one-way mode: 같은 심볼에 SHORT 포지션이 있으면 LONG 진입 차단
                existing = context.open_positions.get(request.symbol)
                if existing is not None and existing.side == PositionSide.SHORT:
                    reasons.append(
                        f"one_way_mode_opposite_position: cannot open LONG while SHORT "
                        f"position exists for {request.symbol}"
                    )
                self._evaluate_entry(request, context, reasons)
        elif request.side == OrderSide.SELL:
            if request.reduce_only:
                # Closing a long
                self._evaluate_long_exit(request, context, reasons)
            else:
                # one-way mode: 같은 심볼에 LONG 포지션이 있으면 SHORT 진입 차단
                existing = context.open_positions.get(request.symbol)
                if existing is not None and existing.side == PositionSide.LONG:
                    reasons.append(
                        f"one_way_mode_opposite_position: cannot open SHORT while LONG "
                        f"position exists for {request.symbol}"
                    )
                # New short entry
                self._evaluate_short_entry(request, context, reasons)

        decision = RiskDecision(allowed=not reasons, reasons=tuple(reasons))
        # #3 계측(2026-06-28, ENTRY_GATE 진단): risk gate 귀속 — reasons 는 early-return 이 아니라
        # *전 차단사유 누적* → first-block-wins 아닌 전수 기록("어느 risk 게이트가 실제 최다 fill-block").
        # 진입(비-reduce_only)만 = fill funnel 정합. fail-soft 텔레메트리(주문 결정 무영향·거동 무변).
        if not getattr(request, "reduce_only", False):
            try:
                from trade.entry.score_funnel import record_funnel
                _sym = getattr(request, "symbol", None)
                _side_obj = getattr(request, "side", None)
                _side = getattr(_side_obj, "value", None) or (str(_side_obj) if _side_obj is not None else None)
                if reasons:
                    for _r in reasons:
                        _gate = (str(_r).split(":", 1)[0].strip()[:48]) or "risk_unknown"
                        record_funnel(_gate, "block", path="risk_gate", symbol=_sym, side=_side, reason=str(_r)[:120])
                else:
                    record_funnel("risk_gate", "pass", path="risk_gate", symbol=_sym, side=_side)
            except Exception:  # noqa: BLE001 — 텔레메트리 실패는 주문경로 절대 무영향
                pass
        return decision

    def assert_allowed(self, request: OrderRequest, context: RiskContext) -> None:
        decision = self.evaluate_order(request, context)
        if not decision.allowed:
            raise RiskRejected("; ".join(decision.reasons))

    def _check_abs_notional_cap(
        self,
        request: OrderRequest,
        context: RiskContext,
        mark_price: float,
        reasons: List[str],
    ) -> None:
        """IMP-308 S1-2: leverage-독립 절대 notional 캡(equity×max_abs_notional_pct).

        기존 leverage-비례 cap(0.25×lev → 10x=250%)·margin 기준 single-symbol cap 은 고레버리지
        add-on 에서 느슨 → executor 신규진입은 _position_size 에서 abs cap 적용하나 **add-on/
        pyramiding·직접 submit 경로는 RiskEngine 만 거쳐 우회**했다. 모든 진입 경로의 단일 chokepoint
        인 evaluate_order 에 절대 캡을 둔다. add-on 은 **기존 동방향 포지션 + 신규 = 총 symbol notional**
        기준. reduce-only/exit 은 _evaluate_entry 진입 전 차단되므로 본 helper 는 entry 경로만 탄다.
        롤백: max_abs_notional_pct=0.
        """
        abs_pct = getattr(self._settings, "max_abs_notional_pct", 0.0) or 0.0
        if abs_pct <= 0 or mark_price <= 0:
            return
        new_notional = request.quantity * mark_price
        total_notional = new_notional
        existing = context.open_positions.get(request.symbol)
        # 동방향 add-on 이면 기존+신규 총합. (반대방향 non-reduce 는 one-way reason 이 별도 차단)
        # ⚠️ OrderRequest.side(OrderSide BUY/SELL) ↔ Position.side(PositionSide LONG/SHORT)
        #    다른 enum → 직접 == 비교 금지. long/short 방향으로 매핑해 비교(기존 코드 패턴 동일).
        if existing is not None:
            req_is_long = request.side == OrderSide.BUY
            pos_is_long = getattr(existing, "side", None) == PositionSide.LONG
            if req_is_long == pos_is_long:
                existing_qty = abs(float(getattr(existing, "quantity", 0.0) or 0.0))
                total_notional = existing_qty * mark_price + new_notional
        cap = context.equity * abs_pct
        if total_notional > cap + 1e-8:
            reasons.append(
                f"abs_notional_cap: total_notional={total_notional:.2f} > "
                f"equity*{abs_pct:.2f}={cap:.2f}"
            )

    def _check_blended_addon_liq(
        self,
        request: OrderRequest,
        context: RiskContext,
        mark_price: float,
        side: str,
        reasons: List[str],
    ) -> None:
        """F9-a: 동방향 add-on 이면 blended 평단 기준 청산버퍼도 검증(단독 판정에 순수 가산).

        단독-at-mark 청산버퍼(check_sl_liquidation_buffer)는 신규 leg 만 보므로 평단 이동으로
        청산가가 SL 안쪽으로 당겨지는 add-on 을 놓친다. 기존 동방향 포지션이 있으면
        (기존 leg + 신규 leg@mark) blended 평단으로 재검증하고, 위반 시 사유를 append 한다
        (단독·blended 중 하나라도 차단이면 차단 = 보수 min-판정). 신규/반대방향 진입은
        existing 부재·side 불일치로 no-op(회귀 0). SL 은 청산가에 더 가까운(위험한) 쪽을
        helper 내부에서 보수 선택. leverage 는 add-on 실효(max(신규,기존)).
        """
        existing = context.open_positions.get(request.symbol)
        if existing is None:
            return
        pos_is_long = getattr(existing, "side", None) == PositionSide.LONG
        if (side == "long") != pos_is_long:
            return  # 반대방향(one-way reason 이 별도 차단) → blended 미적용.
        blended_reason = check_blended_addon_liquidation_buffer(
            getattr(existing, "quantity", None),
            getattr(existing, "entry_price", None),
            getattr(existing, "stop_loss", None),
            request.quantity,
            mark_price,
            request.stop_loss,
            max(request.leverage, int(getattr(existing, "leverage", 1) or 1)),
            side,
            mmr=self._settings.liq_gate_mmr_by_symbol.get(
                request.symbol.upper(), self._settings.liq_gate_mmr
            ),
            buffer_mult=self._settings.liq_gate_buffer_mult,
        )
        if blended_reason:
            reasons.append(blended_reason)

    def _evaluate_entry(
        self,
        request: OrderRequest,
        context: RiskContext,
        reasons: List[str],
    ) -> None:
        if request.reduce_only:
            reasons.append("Entry order cannot be reduce-only")

        position_count = len(context.open_positions)
        if (self._settings.enforce_position_count_caps
                and request.symbol not in context.open_positions):
            if position_count >= self._settings.max_open_positions:
                reasons.append("Max open positions reached")

        mark_price = context.mark_prices.get(request.symbol) or request.price
        # deep-review 2차 (S1): NaN mark 는 모든 비교가 False 라 캡·부호검증·게이트를 관통 → 명시 차단.
        if mark_price is None or not math.isfinite(mark_price) or mark_price <= 0:
            reasons.append("Missing positive mark price")
            return

        notional = request.quantity * mark_price
        # 등급 차등 레버리지: notional cap을 leverage 비례로 확장
        # max_order_notional_pct=0.25 × leverage(1~10x) → 25%~250% notional 허용
        notional_cap_pct = self._settings.max_order_notional_pct * max(1, request.leverage)
        max_notional = context.equity * notional_cap_pct
        if notional > max_notional + 1e-8:
            reasons.append("Order notional exceeds per-order risk cap")

        # IMP-308 S1-2: leverage-독립 절대 notional 캡(add-on 총합 기준).
        self._check_abs_notional_cap(request, context, mark_price, reasons)

        # Phase D — 단일 symbol 최대 비중 (margin 기준 — leverage 보정)
        # futures는 margin(notional/leverage)으로 실제 자본 투입량 비교
        max_single_pct = getattr(self._settings, "max_single_symbol_pct", 0.0) or 0.0
        max_single_pct = _d8_single_symbol_pct(  # D8: regime risk-OFF 타이트닝(tighten-only)
            max_single_pct, getattr(request, "regime", "neutral") or "neutral",
            symbol=request.symbol,
        )
        if max_single_pct > 0:
            single_cap = context.equity * max_single_pct
            margin_used = notional / max(1, request.leverage)
            if margin_used > single_cap + 1e-8:
                reasons.append(
                    f"single_symbol_concentration_cap: margin={margin_used:.2f} > "
                    f"equity*{max_single_pct:.2f}={single_cap:.2f}"
                )

        if request.stop_loss is None:
            reasons.append("Entry requires a stop loss")
        elif not math.isfinite(request.stop_loss):
            # REFUTE S2: NaN 은 모든 비교가 False 라 부호검증·risk cap 을 관통 → 명시 차단.
            reasons.append("Stop loss must be a finite number")
        elif request.stop_loss <= 0 or request.stop_loss >= mark_price:
            reasons.append("Long stop loss must be below mark price")
        else:
            risk_amount = (mark_price - request.stop_loss) * request.quantity
            # IMP-039: 심볼별 risk multiplier 적용 (포지션 cap 단계 상향용)
            sym_mult = 1.0
            if self._settings.symbol_risk_multiplier:
                sym_mult = float(self._settings.symbol_risk_multiplier.get(
                    request.symbol.upper(), 1.0
                ))
            max_risk = context.equity * self._settings.effective_max_risk_per_trade_pct * sym_mult
            if risk_amount > max_risk + 1e-8:
                reasons.append("Order risk exceeds per-trade risk cap")

        if request.leverage > 1:
            liquidation_buffer = 1 / request.leverage
            if liquidation_buffer < self._settings.min_liquidation_buffer_pct:
                reasons.append("Approximate liquidation buffer is too small")

        # P1: SL 이 강제청산가 대비 안전배수 안쪽이면 차단(SL 발화 전 청산 방지).
        # P2: mmr = 심볼별 실측 tier-1(leverageBracket), 미지 심볼은 보수 폴백(liq_gate_mmr).
        liq_reason = check_sl_liquidation_buffer(
            mark_price,
            request.stop_loss,
            request.leverage,
            "long",
            mmr=self._settings.liq_gate_mmr_by_symbol.get(
                request.symbol.upper(), self._settings.liq_gate_mmr
            ),
            buffer_mult=self._settings.liq_gate_buffer_mult,
        )
        if liq_reason:
            reasons.append(liq_reason)

        # F9-a: add-on 은 blended 평단 기준 청산버퍼도 검증(단독 판정에 순수 가산).
        self._check_blended_addon_liq(request, context, mark_price, "long", reasons)

    def _evaluate_short_entry(
        self,
        request: OrderRequest,
        context: RiskContext,
        reasons: List[str],
    ) -> None:
        if request.reduce_only:
            reasons.append("Short entry order cannot be reduce-only")

        position_count = len(context.open_positions)
        if (self._settings.enforce_position_count_caps
                and request.symbol not in context.open_positions):
            if position_count >= self._settings.max_open_positions:
                reasons.append("Max open positions reached")

        mark_price = context.mark_prices.get(request.symbol) or request.price
        # deep-review 2차 (S1): NaN mark 는 모든 비교가 False 라 캡·부호검증·게이트를 관통 → 명시 차단.
        if mark_price is None or not math.isfinite(mark_price) or mark_price <= 0:
            reasons.append("Missing positive mark price")
            return

        notional = request.quantity * mark_price
        # 등급 차등 레버리지: notional cap을 leverage 비례로 확장
        # max_order_notional_pct=0.25 × leverage(1~10x) → 25%~250% notional 허용
        notional_cap_pct = self._settings.max_order_notional_pct * max(1, request.leverage)
        max_notional = context.equity * notional_cap_pct
        if notional > max_notional + 1e-8:
            reasons.append("Order notional exceeds per-order risk cap")

        # IMP-308 S1-2: leverage-독립 절대 notional 캡(add-on 총합 기준).
        self._check_abs_notional_cap(request, context, mark_price, reasons)

        # Phase D — 단일 symbol 최대 비중 (short, margin 기준)
        max_single_pct = getattr(self._settings, "max_single_symbol_pct", 0.0) or 0.0
        max_single_pct = _d8_single_symbol_pct(  # D8: regime risk-OFF 타이트닝(tighten-only)
            max_single_pct, getattr(request, "regime", "neutral") or "neutral",
            symbol=request.symbol,
        )
        if max_single_pct > 0:
            single_cap = context.equity * max_single_pct
            margin_used = notional / max(1, request.leverage)
            if margin_used > single_cap + 1e-8:
                reasons.append(
                    f"single_symbol_concentration_cap: margin={margin_used:.2f} > "
                    f"equity*{max_single_pct:.2f}={single_cap:.2f}"
                )

        if request.stop_loss is None:
            reasons.append("Short entry requires a stop loss")
        elif not math.isfinite(request.stop_loss):
            # REFUTE S2: NaN 은 모든 비교가 False 라 부호검증·risk cap 을 관통 → 명시 차단.
            reasons.append("Stop loss must be a finite number")
        elif request.stop_loss <= 0 or request.stop_loss <= mark_price:
            reasons.append("Short stop loss must be above mark price")
        else:
            risk_amount = (request.stop_loss - mark_price) * request.quantity
            # IMP-039: 심볼별 risk multiplier 적용 (short entry도 동일)
            sym_mult = 1.0
            if self._settings.symbol_risk_multiplier:
                sym_mult = float(self._settings.symbol_risk_multiplier.get(
                    request.symbol.upper(), 1.0
                ))
            max_risk = context.equity * self._settings.effective_max_risk_per_trade_pct * sym_mult
            if risk_amount > max_risk + 1e-8:
                reasons.append("Order risk exceeds per-trade risk cap")

        if request.leverage > 1:
            liquidation_buffer = 1 / request.leverage
            if liquidation_buffer < self._settings.min_liquidation_buffer_pct:
                reasons.append("Approximate liquidation buffer is too small")

        # P1: SL 이 강제청산가 대비 안전배수 안쪽이면 차단(SL 발화 전 청산 방지).
        # P2: mmr = 심볼별 실측 tier-1(leverageBracket), 미지 심볼은 보수 폴백(liq_gate_mmr).
        liq_reason = check_sl_liquidation_buffer(
            mark_price,
            request.stop_loss,
            request.leverage,
            "short",
            mmr=self._settings.liq_gate_mmr_by_symbol.get(
                request.symbol.upper(), self._settings.liq_gate_mmr
            ),
            buffer_mult=self._settings.liq_gate_buffer_mult,
        )
        if liq_reason:
            reasons.append(liq_reason)

        # F9-a: add-on 은 blended 평단 기준 청산버퍼도 검증(단독 판정에 순수 가산).
        self._check_blended_addon_liq(request, context, mark_price, "short", reasons)

    def _evaluate_short_exit(
        self,
        request: OrderRequest,
        context: RiskContext,
        reasons: List[str],
    ) -> None:
        position = context.open_positions.get(request.symbol)
        if position is None:
            reasons.append("No open position to close with reduce-only buy")
            return
        if position.side != PositionSide.SHORT:
            reasons.append("Reduce-only buy requires an open short position")
            return
        if request.quantity > position.quantity:
            reasons.append("Short close quantity exceeds position size")

    def _evaluate_long_exit(
        self,
        request: OrderRequest,
        context: RiskContext,
        reasons: List[str],
    ) -> None:
        position = context.open_positions.get(request.symbol)
        if position is None:
            reasons.append("No open position to close with reduce-only sell")
            return
        if position.side != PositionSide.LONG:
            reasons.append("Reduce-only sell requires an open long position")
            return
        if request.quantity > position.quantity:
            reasons.append("Long close quantity exceeds position size")
