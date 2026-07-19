"""Position lifecycle monitor — SL/TP 자동 집행 + 스타일 기반 추매/승격."""
from __future__ import annotations

import json
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

from trade.execute.base import (
    OrderFill,
    OrderRequest,
    OrderSide,
    PositionSide,
    TradeStyle,
    order_has_fill,
    order_is_pending_without_fill,
    sl_mutation_lock_enabled,
)
from trade.execute.external_close_accounting import (
    compute_external_close_pnl,
    conservative_risk_pnl,
    estimate_external_exit_price,
    is_ghost_drop_accounting_enabled,
)
from trade.execute.risk_submit import submit_order_with_risk_gate
from trade.entry.trade_style_policy import coerce_to_valid_style  # S4-b: enum→'day'/'swing' (str(enum) scalp 변질 차단)
from trade.manage.lifecycle_state import (  # M-B: 4-상태 단일 SSOT(RUNNER/EXHAUSTION 5곳 중복 제거)
    TREND_ALIVE,
    classify_state,
    runner_state_of,
)
from trade.infra.policy.tier_policy_resolver import resolve_tier_policy
from trade.learn.mfe_path_observer import (  # IMP-356: MFE-path 관측(순수 기록)
    mfe_path_observer_enabled,
    record_mfe_path_point,
)
from trade.risk.kill_switch import should_block_exit, protective_exit_carveout_enabled
from trade.infra.common.time_utils import KST
from config.settings import PROJECT_ROOT, Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D-2)

logger = logging.getLogger(__name__)


_WOULD_THESIS_EXIT_JOURNAL = Settings.would_thesis_exit_path  # 경로 SSOT (DATA_LAYER §5-D-2)


def _journal_would_thesis_exit(event: dict) -> None:
    """#3b observe — Layer B 무효화(would_thesis_exit) 이벤트 append(fail-soft). cohort(청산후보 net-R·
    조기컷 여부)용 — enforce(실청산) 전 'would-exit 가 실제로 +였나' 검증 데이터. 실청산 절대 안 함."""
    try:
        _WOULD_THESIS_EXIT_JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        with _WOULD_THESIS_EXIT_JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _timestop_profit_partial_enabled() -> bool:
    """W2(2026-07-07 승자 조기컷 S1): TIME_STOP due 시 이익 중(favorable_r>0)·TP1 미도달 포지션은
    전량 시간컷 대신 부분익절 + 트레일 전환(러너 기회비용 회수). default ON. =0(env
    CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED=0) → 전량 시간컷 구거동으로 rollback. 손실 중
    (favorable_r<=0) 은 이 플래그와 무관하게 항상 전량 시간컷(거동 불변)."""
    raw = os.getenv("CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _structural_sl_buffer_atr() -> float:
    """⑤-S5 구조 SL = structural_invalidation ∓ (buffer×ATR). buffer=wick-hunt 면역용(자료조사 §2: obvious
    레벨 너머 buffer 필수). 0-A 초기값 0.5(GPT 검수 승인) — Stage2 cohort 0.5/0.75/1.0 비교(코인 wick 깊음).
    env CRYPTO_STRUCTURAL_SL_BUFFER_ATR. 비유한/음수 → 0.5."""
    import os as _os
    try:
        v = float(_os.getenv("CRYPTO_STRUCTURAL_SL_BUFFER_ATR", "0.5"))
        return v if (math.isfinite(v) and v > 0) else 0.5   # Codex S2: 0 금지(buffer 너머=wick-hunt 면역 필수)
    except (TypeError, ValueError):
        return 0.5


_WOULD_MANAGE_ROUTE_JOURNAL = Settings.would_manage_route_path  # 경로 SSOT (DATA_LAYER §5-D-2)


def _journal_would_manage_route(event: dict) -> None:
    """⑤-P4 observe — archetype 출구 라우팅(would_manage_route) 이벤트 append(fail-soft). cohort(archetype별
    trail/time-stop/BE 가 outcome 변별하나)용 — S4/S5 enforce 전 토대. 실 출구액션 절대 안 함."""
    try:
        _WOULD_MANAGE_ROUTE_JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        with _WOULD_MANAGE_ROUTE_JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


# L1(2026-07-08) early_loss_cut 발동 관측 journal. obs_reports_dir 재사용(신규 settings 경로 불필요).
_EARLY_LOSS_CUT_JOURNAL = Settings.would_manage_route_path.parent / "early_loss_cut.jsonl"

# W5-S6b #2 (ghost-close-accounting-crash-window): ghost-drop 탐지~회계 완료 사이 크래시 시
# 손실 카운팅(record_trade_result)·학습 기록(_log_exit)이 영구 유실되던 창의 봉합 journal.
# 탐지 시점 pending append → 회계 완료 시 resolved append → 재기동 후 첫 check_and_act 가
# 미해소 pending 을 재회계(replay). 경로 SSOT = Settings(pending_actions.jsonl 관례 동일).
_GHOST_ACCT_PENDING_JOURNAL = Settings.ghost_acct_pending_path


def _serialize_ghost_position(position) -> Optional[dict]:
    """ghost pending 영속용 position 스냅샷 직렬화 — _account_external_close/_log_exit 소비
    필드만(side/entry/qty/SL/opened_at/attribution). 직렬화 불가(entry/qty 무효)는 None."""
    def _f(name):
        v = getattr(position, name, None)
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    entry = _f("entry_price")
    qty = _f("quantity")
    if entry is None or qty is None or entry <= 0 or qty <= 0:
        return None
    opened_at = getattr(position, "opened_at", None)
    try:
        opened_iso = opened_at.isoformat() if opened_at is not None else None
    except (AttributeError, TypeError, ValueError):
        opened_iso = None
    return {
        "side": "LONG" if getattr(position, "side", None) == PositionSide.LONG else "SHORT",
        "entry_price": entry,
        "quantity": qty,
        "stop_loss": _f("stop_loss"),
        "opened_at": opened_iso,
        "signal_engine": getattr(position, "signal_engine", "") or "",
        "trade_style": getattr(getattr(position, "trade_style", None), "value", None),
        "entry_trade_style": getattr(getattr(position, "entry_trade_style", None), "value", None),
        "entry_score": getattr(position, "entry_score", None),
        "leverage": getattr(position, "leverage", None),
    }


def _rehydrate_ghost_position(data) -> Optional[SimpleNamespace]:
    """pending 레코드 → _account_external_close 가 소비 가능한 position 유사 객체 복원."""
    if not isinstance(data, dict):
        return None
    try:
        entry = float(data.get("entry_price") or 0.0)
        qty = float(data.get("quantity") or 0.0)
    except (TypeError, ValueError):
        return None
    if entry <= 0 or qty <= 0:
        return None
    opened_at = None
    raw_oa = data.get("opened_at")
    if raw_oa:
        try:
            opened_at = datetime.fromisoformat(str(raw_oa))
        except (TypeError, ValueError):
            opened_at = None

    def _style(v):
        try:
            return TradeStyle(v) if v else None
        except ValueError:
            return None

    return SimpleNamespace(
        side=(PositionSide.LONG if data.get("side") == "LONG" else PositionSide.SHORT),
        entry_price=entry,
        quantity=qty,
        stop_loss=data.get("stop_loss"),
        opened_at=opened_at,
        signal_engine=data.get("signal_engine") or "",
        trade_style=_style(data.get("trade_style")),
        entry_trade_style=_style(data.get("entry_trade_style")),
        entry_score=data.get("entry_score"),
        leverage=data.get("leverage"),
    )


def _journal_early_loss_cut(event: dict) -> None:
    """L1 조기 손실컷(early_loss_cut) 발동 이벤트 append(fail-soft). 이후 실측 EV 대조용
    (컷 트리거 순EV 가 캘리브레이션 +0.243R/트리거와 일치하나 검증). 실 청산은 _close_full 이 수행."""
    try:
        _EARLY_LOSS_CUT_JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        with _EARLY_LOSS_CUT_JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _max_loss_r_cap():
    """Phase 6 MAX_LOSS_R 백스톱 cap(절대 R). default 2.5R; explicit env can override."""
    raw = os.getenv("CRYPTO_MAX_LOSS_R_CAP", "2.5").strip()
    if not raw:
        return None
    try:
        v = float(raw)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _position_style(position) -> str:
    style = getattr(position, "trade_style", "scalp") or "scalp"
    return str(getattr(style, "value", style) or "scalp")


def _llm_exit_requery_interval_sec() -> float:
    """포지션당 exit-sanity LLM 재질의 최소 간격(초). default 300(진단 주기 재사용).

    관리 진단 롤업과 동일 주기(CRYPTO_AINC_DIAG_INTERVAL_SEC)를 재사용한다(신규 env 없음).
    0/음수 → 쿨다운 비활성(구동작). 파싱 실패 → 300.
    """
    try:
        return float(os.environ.get("CRYPTO_AINC_DIAG_INTERVAL_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0


def _llm_exit_should_defer(
    symbol: str,
    exit_reason: str,
    position,
    mark: float,
    unrealized_pnl_pct: float,
    hold_minutes: int,
) -> bool:
    """LLM exit sanity 게이트 — REJECT(non-fallback) 1회 한정 청산을 1 cycle 지연.

    동작:
        - ``CRYPTO_LLM_EXIT_SANITY_ENABLED=0`` 시 즉시 False (지연 없음).
        - position._llm_exit_deferred_at 이 이미 set 되어 있으면 두 번째 trigger
          → 즉시 False (defer 1회 만 허용, 무한 보류 방지).
        - **재질의 쿨다운(W4 hot-loop 유계화, 2026-07-12)**: 직전 질의로부터
          _llm_exit_requery_interval_sec() 미경과면 blocking LLM 을 호출하지 않고 즉시 False.
        - LLM verdict REJECT + non-fallback + confidence >= 0.6 시:
          position._llm_exit_deferred_at = time.time() 기록 후 True 반환 (1 cycle defer).
        - 그 외 모두 False.

    예외는 전부 흡수 — 청산 path graceful.
    """
    if os.environ.get("CRYPTO_LLM_EXIT_SANITY_ENABLED", "1") in ("0", "false", "False", ""):
        return False
    # 이미 1회 deferred → 두 번째는 정상 청산.
    if getattr(position, "_llm_exit_deferred_at", None) is not None:
        return False
    # W4 hot-loop 유계화(deep-review ts-partial-fail-llm-hotloop / llm-exit-sanity-hotloop-residual):
    # 채택 REJECT 만 _llm_exit_deferred_at 을 세워 재질의를 끊고 approve/fallback/저신뢰는 무상태라,
    # 청산이 반복 실패(브로커 거부·min-lot·전량컷 미도달)하는 포지션에서 매 틱 blocking LLM(≤30s)이
    # 재호출된다(순차 관리 루프 → 타 포지션 SL/TP 평가 지연). 질의 *시도 자체*에 포지션당 쿨다운을 걸어
    # 호출 빈도만 유계화한다 — 판정 로직 불변(쿨다운 중엔 defer 없이 정상 청산 진행 = 손실보호 안전측).
    now = time.time()
    interval = _llm_exit_requery_interval_sec()
    if interval > 0:
        last_q = getattr(position, "_llm_exit_last_query_ts", None)
        if last_q is not None:
            try:
                if (now - float(last_q)) < interval:
                    return False
            except (TypeError, ValueError):
                pass
    try:
        from utils.llm_async_check import ask_exit_sanity_blocking
        try:
            setattr(position, "_llm_exit_last_query_ts", now)
        except Exception:  # noqa: BLE001
            pass
        entry = float(position.entry_price) if position.entry_price else 0.0
        position_meta = {
            "side": "long" if position.side == PositionSide.LONG else "short",
            "entry_price": entry,
            "avg_cost": entry,
            "current_price": mark,
            "pnl_pct": (unrealized_pnl_pct / 100.0) if unrealized_pnl_pct else 0.0,
            "stop_loss": position.stop_loss,
            "take_profit_1": position.take_profit_1,
            "take_profit_2": position.take_profit_2,
            "hold_minutes": hold_minutes,
            "trade_style": str(position.trade_style).split(".")[-1].lower(),
            "leverage": position.leverage,
        }
        verdict = ask_exit_sanity_blocking(
            symbol, exit_reason, position_meta, market_meta=None,
        )
        if verdict is None:
            return False
        if verdict.approve:
            return False
        if verdict.fallback:
            return False
        if verdict.confidence < 0.6:
            return False
        # REJECT 채택 → 1 cycle defer.
        try:
            setattr(position, "_llm_exit_deferred_at", time.time())
        except Exception:  # noqa: BLE001
            return False
        logger.info(
            "[llm_advisor] exit DEFERRED 1 cycle: %s reason=%s "
            "llm_reason=%s conf=%.2f",
            symbol, exit_reason, verdict.reason[:80], verdict.confidence,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_advisor] exit gate fail: %s", exc)
        return False


@dataclass
class PositionUpdate:
    symbol: str
    side: str                      # "LONG" 또는 "SHORT"
    update_type: str               # tp1_hit / trailing_sl / style_promoted / pyramid_add / sl_adjusted / closed
    old_sl: Optional[float]
    new_sl: Optional[float]
    old_tp1: Optional[float]
    new_tp1: Optional[float]
    old_tp2: Optional[float]
    new_tp2: Optional[float]
    entry_price: float
    current_price: float
    unrealized_pnl_pct: float
    hold_minutes: int
    reason_title: str
    reason_details: List[str]
    # QA(2026-06-07 Codex S3): 외부/native(disaster_stop) 청산은 실제 fill 이 아니라 추정 청산가
    # (mark→SL→entry 폴백) 기반이라 실현손익도 추정치다. True 면 렌더가 '실현(추정)' 으로 정직
    # 표기(0-D). _close_full(실 fill) 등 기존 경로는 default False → 헤드라인 byte-identical 유지.
    pnl_is_estimate: bool = False
    # S5(2026-07-19): closed 알림 R-multiple·관리 사실 풍부화 (표시 전용 페이로드 — 판정 무접촉).
    # r_multiple = 청산 시점 execution_r(compute_r_multiple, 초기 SL 기준 gross) 재사용, 신규 계산 아님.
    # peak_r = position.max_favorable_r(관리층이 이미 추적하는 MFE peak, 동일 execution_r 좌표) 재사용.
    # 둘 다 None(산출불가/legacy 미추적)이면 렌더가 해당 줄을 생략(display fail-safe). 기존 update_type
    # (tp1_hit 등)은 미전달 → default None → byte-identical.
    r_multiple: Optional[float] = None
    peak_r: Optional[float] = None


class PositionMonitor:
    """Open positions에 대해 SL/TP 집행, 스타일 승격, 추매(불타기)를 관리한다."""

    def __init__(
        self,
        broker,
        settings,
        risk_engine=None,
        on_sl_hit: Optional[Callable[[str, str], None]] = None,
        notifier=None,
        trade_logger=None,  # IMP-064a: log_trade(exit) 후크용
    ) -> None:
        self._broker = broker
        self._settings = settings
        self._risk_engine = risk_engine
        self._on_sl_hit = on_sl_hit
        self._notifier = notifier
        self._trade_logger = trade_logger
        # QA(2026-06-07 Codex S1/S2): ghost-drop(외부/native 청산) 회계 in-process dedup.
        # 같은 청산을 한 프로세스 run 내에서 두 번 record_trade_result/_log_exit 하지 않게 마킹
        # (예: 드롭→재adopt→재드롭 race). 키: 검증(userTrades) 경로는 `symbol|ut|terminal_trade_id`
        # (심볼당 전역 유일 — 동일 entry/qty 별개 청산 충돌 방지), 추정/ id 미상 폴백은
        # `symbol|est|opened_at|entry|qty`. cap(2000) 초과 시 clear(_account_external_close).
        # 교차-재시작 중복(S2 stale disk restore)은 별도 — 본 set 은 미커버(잔여, 회계 범위 밖
        # 알림은 미변경).
        self._externally_closed_seen: set[str] = set()
        # W5-S6b #2: 재기동 후 미해소 ghost pending 재회계는 프로세스당 1회(첫 check_and_act).
        # _ghost_pending_own_ids = 이 프로세스가 방금 영속한 pending — replay 대상 아님(같은 틱
        # 수집분을 replay 가 이중 소비하는 것 차단; 그 건들은 루프 끝 일괄 회계가 소유).
        self._ghost_pending_replayed = False
        self._ghost_pending_own_ids: set[str] = set()
        # #3b: would_thesis_exit dedup — MSS flip 지속 시 매 tick 재기록(cohort 과대계산·hot-loop I/O)
        # 방지. 키=symbol|side|entry|mss → invalidation episode 당 1회만 기록(Codex S2/S3). cap clear.
        self._wte_seen: set[str] = set()
        self._wmr_seen: set[str] = set()   # ⑤-P4 would_manage_route dedup(archetype·hold-bucket당 1회)
        # PRE_TP_TRAIL_DEFER 상태변화 dedup(포지션당 last defer bool) — 매 틱 무조건 append 하던
        # no-op(executed=False) 홍수 차단. defer 시작/해제(값 변화) 시에만 response_log 기록(관리 판정 불변).
        self._ptd_last_defer: dict[str, bool] = {}

    @staticmethod
    def _sl_exit_reason(position) -> str:
        """Classify which kind of stop line was hit for audit/logging."""
        try:
            entry = float(position.entry_price)
            sl = float(position.stop_loss)
        except (TypeError, ValueError):
            return "HARD_SL_HIT"
        if entry <= 0 or sl <= 0:
            return "HARD_SL_HIT"

        eps = max(abs(entry), abs(sl), 1.0) * 1e-9
        is_long = position.side == PositionSide.LONG
        if abs(sl - entry) <= eps:
            return "BREAKEVEN_SL_HIT"
        if (is_long and sl > entry) or ((not is_long) and sl < entry):
            return "TRAILING_SL_HIT"
        return "HARD_SL_HIT"

    def check_and_act(
        self,
        mark_prices: Dict[str, float],
        atr_by_symbol: Optional[Dict[str, float]] = None,
        trend_by_symbol: Optional[Dict[str, str]] = None,
        divergence_state_by_symbol: Optional[Dict[str, object]] = None,
        vol_state_by_symbol: Optional[Dict[str, str]] = None,
        mss_4h_by_symbol: Optional[Dict[str, str]] = None,
        closed_close_by_symbol: Optional[Dict[str, float]] = None,
        candles_by_symbol: Optional[Dict[str, Any]] = None,
        palette_by_symbol: Optional[Dict[str, Any]] = None,
        news_verdict: Optional[str] = None,
    ) -> List[str]:
        """Open positions를 mark_prices와 비교해 SL/TP 집행 + 스타일 관리.

        Args:
            mark_prices: {symbol: mark_price}
            atr_by_symbol: {symbol: atr} — Chandelier 트레일링 SL 산출용. 없으면 chandelier skip.
            candles_by_symbol: {symbol: candles(기본 15m)} — pre-TP 구조 스윙 트레일 산출용.
                없으면 구조 트레일 skip(대표님 2026-07-08 방식 교체 — mark-추종 fallback 없음).
            trend_by_symbol: {symbol: "bullish"/"bearish"} — Gap1 추세전환 승격 게이트용.
                None 이면 승격 추세-게이트(옵션 ON 시)는 trend 미확인으로 간주.

        Returns: 집행된 액션 설명 리스트 (Telegram 알림용).

        ⭐ 2026-05-23 cranky-wilbur Phase A: Triple Barrier time stop + Chandelier
        ratchet 통합. env CRYPTO_TRIPLE_BARRIER_ENABLED / CRYPTO_CHANDELIER_ENABLED
        로 ON/OFF.

        ⭐ IMP-203 (2026-05-24, Sprint 4-C stub): AI Native ActionExecutor 통합
        hook 자리는 본 메서드의 정적 룰 루프 *뒤*에 위치하나, 현재는 컨텍스트
        빌더(multi_tf/micro/triggers) 가 bot.py 측에서만 가용. 본격 통합은
        IMP-208 또는 Phase 5 (bot.py orchestrator) 에서 진행 — 본 stub 은
        `CRYPTO_AI_NATIVE_ENABLED=1` && `CRYPTO_AINC_POSITION_MGR_HOOK=1` 인
        경우에만 ActionExecutor 인스턴스 attach 표시만 함. 실제 호출 X.
        """
        from trade.manage.style_manager import StyleManager
        from trade.manage import chandelier_stop as _chand
        from trade.manage import triple_barrier as _tb
        style_mgr = StyleManager(self._settings)

        actions: List[str] = []
        # QA(2026-06-07 Codex S2): ghost-drop 회계는 userTrades REST 를 부르므로 SL/TP 관리
        # 루프 '이후'로 미룬다(5xx 5s sleep/timeout 이 다른 포지션 SL/TP 평가를 지연시키지 않게).
        # 여기엔 (symbol, ghost-drop 직전 스냅샷 position, 탐지시각, pending_id) 만 모아두고
        # 루프 끝에서 일괄 회계 (pending_id = W5-S6b #2 디스크 영속 레코드 키).
        _ghost_accounting: List[Tuple[str, object, Optional[int], Optional[str]]] = []

        # IMP-203 Sprint 4-C stub — AI Native hook is part of the default system.
        if os.environ.get("CRYPTO_AI_NATIVE_ENABLED", "1") not in ("0", "", "false") \
                and os.environ.get("CRYPTO_AINC_POSITION_MGR_HOOK", "1") not in ("0", "", "false"):
            logger.debug(
                "[IMP-203] AI Native position_mgr hook flag ON — context build is in bot.py orchestrator"
            )

        # 런타임 포지션 정합: 거래소에서 이미 청산된 유령 포지션을 제거하여
        # reduce-only 청산 재발사 무한루프(거래소 'ReduceOnly Order is rejected'
        # 폭주)를 차단한다. PaperBroker 등 미지원 브로커는 메서드 없어 skip.
        _reconcile = getattr(self._broker, "reconcile_runtime", None)
        if callable(_reconcile):
            # S1-4: background reconciler(CRYPTO_BG_RECONCILE_ENABLED) ON 이면 monitor 는
            # 내부 cache 만 사용(allow_fetch=False) → SL/TP hot path 가 reconcile REST(429
            # 60s sleep)에 막히지 않음. OFF 면 기존 직접 fetch(하위호환).
            _bg_reconcile = os.getenv("CRYPTO_BG_RECONCILE_ENABLED", "1").strip().lower() \
                not in ("0", "", "false", "no", "off")
            # QA(2026-06-07): 거래소 native(disaster_stop)·외부·수동 청산은 _close_full 을 안
            # 거쳐 그동안 사용자에 침묵(Codex S2 갭). ghost-drop 직전 포지션을 스냅샷해 두고(아래
            # 알림에서 entry/side/추정 청산가 산출), 드롭된 symbol 마다 'closed' 알림을 1회 보낸다.
            # _close_full 경로와 비중첩: reconcile 가 per-symbol 루프(아래)보다 먼저 실행되어
            # 드롭 symbol 을 broker.positions 에서 제거하므로 같은 틱에 _close_full 이 안 닿는다.
            _pre_drop = dict(self._broker.positions)
            try:
                _ghosts = _reconcile(allow_fetch=False) if _bg_reconcile else _reconcile()
                # lookahead 바운드(Codex S1): 탐지시각 — 회계 userTrades 매칭은 이 시각 이전
                # 체결만 인정(탐지 후 발생 체결 배제). + grace 는 회계 시 적용.
                _detected_ms = int(time.time() * 1000)
                for _ghost in _ghosts:
                    actions.append(f"🧹 유령 포지션 제거(거래소 청산 확인): {_ghost}")
                    self._notify_external_close(
                        _ghost, _pre_drop.get(_ghost), mark_prices,
                    )
                    # QA(2026-06-07 Codex S1): 알림과 별개로 회계도 반영(record_trade_result +
                    # trade_logger). 알림은 추정치지만 회계는 userTrades(SSOT)로 실현손익 산출.
                    # 회계 자체는 REST(userTrades)를 부르므로 SL/TP 루프 이후로 미룬다(S2) —
                    # 여기선 스냅샷 + 탐지시각만 수집. W5-S6b #2: 수집~회계 사이 크래시로 회계가
                    # 영구 유실되지 않게 탐지 즉시 pending 을 디스크 영속(fail-soft).
                    _pending_id = self._persist_ghost_pending(
                        _ghost, _pre_drop.get(_ghost), _detected_ms,
                    )
                    _ghost_accounting.append(
                        (_ghost, _pre_drop.get(_ghost), _detected_ms, _pending_id)
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime reconcile failed: %s", exc)

        for symbol, position in list(self._broker.positions.items()):
            try:
                mark = mark_prices.get(symbol)

                # ── Phase 6 (2026-06-13 재설계): MAX_LOSS_R 백스톱 (최우선) ──────────
                # SL 가격과 *독립*한 절대 R-cap. _fav_r ≤ -cap 이면 강제 protective 청산(파산선 사수).
                # ⚠️ should_block_exit() *위*에 둬서 ALL_BLOCK 에서도 동작(protective_sl=True →
                # F3 carve-out 으로 risk gate 면제). Codex S1: 기존엔 should_block_exit continue 아래라
                # ALL_BLOCK+SL미hit 시 미발화였음. default 2.5R ON(_max_loss_r_cap 미설정=2.5R 활성;
                # 빈 문자열 CRYPTO_MAX_LOSS_R_CAP="" 만 OFF). testnet 튐 고려 cap 보수적.
                # W5-S6b #4 (slless-position-skips-maxloss): 구 코드는 no-SL continue 가 이 백스톱보다
                # 선행 → SL-less 포지션은 전 백스톱 스킵(대폭락 무방어 방치). 백스톱을 no-SL continue
                # *앞*으로 이동 + SL-less(R 산출 불가)는 %-기반 보수 백스톱으로 커버.
                if mark is not None and mark > 0:
                    _ml_cap = _max_loss_r_cap()
                    if _ml_cap is not None:
                        try:
                            from trade.manage.breakeven_r import compute_r_multiple as _mlr_crm
                            _ml_fav = _mlr_crm(position, mark)
                        except Exception:  # noqa: BLE001
                            _ml_fav = None
                        if _ml_fav is not None and _ml_fav <= -_ml_cap:
                            if self._close_full(symbol, position, mark,
                                                exit_reason="max_loss_r_backstop", protective_sl=True):
                                logger.warning("[max_loss_r] %s 강제청산 fav_r=%.2f ≤ -%.2f",
                                               symbol, _ml_fav, _ml_cap)
                                continue
                        elif _ml_fav is None and position.stop_loss is None:
                            # SL-less 는 R(initial SL 의존) 산출 불가 → %-기반 보수 백스톱.
                            # 임계 유도(신규 env 0): adoption 이 부여 가능한 최대 SL 거리
                            # CRYPTO_ADOPT_MAX_SL_PCT(기본 5% — position_adopter hard-cap SSOT)
                            # × MAX_LOSS_R cap = "허용 최악 SL 이었어도 -cap R" 인 역행 지점
                            # (등가 주장 정직화 — 2-lens REFUTE 2026-07-12: "R 백스톱 등가"는
                            # SL 거리=ADOPT_MAX_SL_PCT(5%) 가정에서만 성립. tight-SL 스타일
                            # 기준으론 훨씬 느슨한 **절대 바닥**이다 — 단 SL-less 는 R 산출
                            # 자체가 불가한 최후 방어선이므로 방향은 안전(무방어→방어).
                            # exit_reason 은 동일 taxonomy 재사용(학습 join 무파편).
                            # adopter 가 통상 1사이클 내 SL 부여 — 본 백스톱은 비유니버스 심볼·
                            # candle 부족 defer 잔여 케이스만 잡는 최후 방어선.
                            from trade.infra.common.env import env_float as _ml_env_float
                            try:
                                _ml_entry = float(getattr(position, "entry_price", 0.0) or 0.0)
                            except (TypeError, ValueError):
                                _ml_entry = 0.0
                            _max_sl_pct = _ml_env_float("CRYPTO_ADOPT_MAX_SL_PCT", 0.05)
                            if not (math.isfinite(_max_sl_pct) and _max_sl_pct > 0):
                                _max_sl_pct = 0.05
                            if _ml_entry > 0:
                                _adverse = (
                                    (_ml_entry - mark) if position.side == PositionSide.LONG
                                    else (mark - _ml_entry)
                                ) / _ml_entry
                                _pct_cap = _ml_cap * _max_sl_pct
                                if _adverse >= _pct_cap:
                                    if self._close_full(
                                            symbol, position, mark,
                                            exit_reason="max_loss_r_backstop", protective_sl=True):
                                        logger.warning(
                                            "[max_loss_r] %s SL-less %%백스톱 강제청산 "
                                            "adverse=%.2f%% ≥ %.2f%% (cap %.1fR × ADOPT_MAX_SL_PCT %.1f%%)",
                                            symbol, _adverse * 100.0, _pct_cap * 100.0,
                                            _ml_cap, _max_sl_pct * 100.0,
                                        )
                                        continue

                if position.stop_loss is None:
                    logger.warning(
                        "Unmanaged position %s has no stop_loss; automatic position "
                        "management skipped until manual reconciliation.",
                        symbol,
                    )
                    continue

                if mark is None or mark <= 0:
                    continue

                # ALL_BLOCK 모드에서는 자동 청산도 차단 (entry_only는 청산 허용)
                if should_block_exit():
                    # F3 (G18 생존갭): ALL_BLOCK 이어도 *보호 SL* 만은 발화시킨다(포지션을 SL 없이
                    # 가두지 않음 = 파산선 사수). 관리(ratchet/trail/TP연장/ATS/LLM)·TP익절·신규진입은
                    # 계속 차단. carve-out OFF 면 기존 blanket continue(byte-identical).
                    if protective_exit_carveout_enabled() and position.stop_loss is not None:
                        _ab_sl_hit = (
                            (position.side == PositionSide.LONG and mark <= position.stop_loss)
                            or (position.side == PositionSide.SHORT and mark >= position.stop_loss)
                        )
                        if _ab_sl_hit:
                            _ab_reason = self._sl_exit_reason(position)
                            if self._close_full(symbol, position, mark, exit_reason=_ab_reason,
                                                protective_sl=True):
                                actions.append(
                                    f"🛡️ ALL_BLOCK 보호SL 발화(생존): {symbol} {_ab_reason} @ {mark:.4f}")
                            else:
                                logger.warning(
                                    "ALL_BLOCK 보호SL %s 발화 시도 실패(차단/미체결) — 수동 개입 필요", symbol)
                            continue
                    logger.warning(
                        "ALL_BLOCK 킬스위치 활성 — %s SL/TP 자동 청산 차단됨 (수동 개입 필요)",
                        symbol,
                    )
                    continue

                is_long = (position.side == PositionSide.LONG)
                side_str = "LONG" if is_long else "SHORT"

                # AB-0027 D6: 청산시점 vol_state — close 레코드 exit_vol_state 로 기록(관측 전용).
                # D6 청산게이트(chandelier/partial/maxhold)가 보는 vol_state_by_symbol.get(symbol) 와
                # 동일 소스 → enforce 방향 검증 가능. 사이징/리스크/실행엔 무영향(순수 관측 패스스루).
                _exit_vol_state = (
                    vol_state_by_symbol.get(symbol)
                    if vol_state_by_symbol is not None else None
                )

                # ── H2 하이브리드: testnet↔mainnet divergent tick 판정 ──────────────
                # divergent(testnet 이 mainnet 과 종목별 임계 초과)면 mark 기반 mutation 보류(freeze)
                # + TP 거짓익절 skip. SL 발화는 H2 그대로(H3 에서 bounded defer). mark=testnet 좌표.
                # divergence_state 는 authority=hybrid 일 때만 전달됨(bot.py) → 그 외엔 _freeze=False.
                _div = (divergence_state_by_symbol or {}).get(symbol)
                _freeze = bool(
                    _div is not None
                    and (getattr(_div, "is_divergent", False) or not getattr(_div, "valid", True))
                )  # codex: invalid(mainnet 비교불가)도 fail-closed(보수적 freeze/TP skip)
                _mn_px = getattr(_div, "mainnet_price", None) if _div is not None else None
                from trade.execute.price_divergence import sl_confirm_ticks as _sl_confirm_fn
                _sl_confirm = _sl_confirm_fn()  # H3 SL bounded defer 확인 틱(1~2)

                # 공통: 보유시간 계산
                if position.opened_at is not None:
                    hold_minutes = int((time.time() - position.opened_at.timestamp()) / 60)
                else:
                    hold_minutes = 0

                # 공통: 미실현 손익률 계산
                if position.entry_price > 0:
                    if is_long:
                        unrealized_pnl_pct = (mark - position.entry_price) / position.entry_price * 100
                    else:
                        unrealized_pnl_pct = (position.entry_price - mark) / position.entry_price * 100
                else:
                    unrealized_pnl_pct = 0.0

                # H2(codex S1-2): divergent tick 의 testnet mark 로 MFE/MAE 갱신 시 학습/cohort 오염
                # → divergent 면 skip(부정확 가격 미반영). 정상 tick 만 MFE/MAE update.
                if self._trade_logger is not None and not _freeze:
                    try:
                        self._trade_logger.update_position_price(
                            symbol,
                            mark,
                            "long" if is_long else "short",
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("trade_logger mark update failed %s: %s", symbol, exc)

                # IMP-280 3c: 관리액션 join 키(pair_id/decision_id) — 청산이 opener.pair_id
                # 채우기 *전*에 1회 캡처(서브에이전트 ordering 경고). fail-soft.
                _resp_keys: dict = {}
                if self._trade_logger is not None:
                    try:
                        _resp_keys = self._trade_logger.active_opener_keys(symbol, side_str)
                    except Exception:  # noqa: BLE001
                        _resp_keys = {}

                # ── #3b Position Thesis(Layer B) 무효화 observe (실청산 X) ──────────────────
                # 보유 논리(구조)가 깨졌나 — 4H MSS 가 포지션 *반대*로 flip(대표님 Layer B = "왜 들고 있나").
                # ⚠️ **observe-only: would_thesis_exit 기록만, 어떤 청산도 안 함.** 조기컷 위험
                # ([[feedback_early_exit_opportunity_cost]]) 때문에 enforce(실청산)는 cohort(would-exit
                # net-R·조기컷 여부)+codex 검증 후 #3c. 순수 additive·fail-soft(청산/관리 흐름 무영향).
                _wte_raw = False           # observe(journal) 용 — mark 폴백 허용(현행)
                _wte_enforce = False       # ⑤-S4 enforce 용 — 종가확인 필수(wick 과발화 청산 방지, Codex S1)
                _wte_reasons: tuple = ()
                _wte_enforce_reasons: tuple = ()   # 결정5 defer 분류용 — enforce(종가확인 strict) 사유 SSOT
                try:
                    _mss = mss_4h_by_symbol.get(symbol) if mss_4h_by_symbol else None
                    # ⑤-S1/P1/P2: scenario_type별 구조 무효화 observe(Position.scenario_type 소비, S0a carry).
                    # MSS 구조전환 + scenario별 structural_boundary 이탈(P2: 15m 종가확인 우선·mark 폴백 → wick
                    # 과발화 제거) + archetype 라벨(P1). **여전히 기록만.**
                    _scn_type = str(getattr(position, "scenario_type", "") or "")
                    _struct_inval = getattr(position, "structural_invalidation", None)
                    _cc = closed_close_by_symbol.get(symbol) if closed_close_by_symbol else None
                    from trade.observe.analysis.position_thesis import invalidated_by_scenario as _inval_scn
                    _wte_raw, _wte_reasons = _inval_scn(
                        "long" if is_long else "short", _scn_type, mark, _struct_inval, _mss,
                        closed_close=_cc)
                    _wte = _wte_raw   # journal 은 dedup(_wte); enforce(아래)는 종가확인 strict(_wte_enforce)
                    # ⑤-S4 enforce strict: 종가확인(closed_close) 필수 — mark 폴백 차단(wick 과발화 실청산 방지).
                    # closed_close 없는 tick 의 breach 는 enforce 안 함(MSS flip 무효화는 가격독립이라 계속).
                    _wte_enforce, _wte_enforce_reasons = _inval_scn(
                        "long" if is_long else "short", _scn_type, mark, _struct_inval, _mss,
                        closed_close=_cc, require_closed_close=True)
                    if _wte:
                        # dedup(Codex S2/S3): **사유 시그니처당 1회** — 매 tick 재기록 방지. (active/cleared
                        # episode-state 추적은 ⑤-S4 enforce 단계에서; observe 단계는 시그니처 dedup 으로 충분.)
                        _wte_key = f"{symbol}|{side_str}|{position.entry_price}|{'|'.join(_wte_reasons)}"
                        if _wte_key in self._wte_seen:
                            _wte = False
                        else:
                            if len(self._wte_seen) > 2000:
                                self._wte_seen.clear()
                            self._wte_seen.add(_wte_key)
                    if _wte:
                        logger.info("[would_thesis_exit] %s %s scn=%s mss=%s pnl=%.2f%% %s",
                                    symbol, side_str, _scn_type or "-", _mss, unrealized_pnl_pct,
                                    ",".join(_wte_reasons))
                        try:  # legacy/corrupt struct_inval 이 MSS-only 무효화의 journal 을 막지 않게(S3)
                            _si_journal = float(_struct_inval) if _struct_inval is not None else None
                        except (TypeError, ValueError):
                            _si_journal = None
                        _journal_would_thesis_exit({
                            "ts": datetime.now(timezone.utc).isoformat(),
                            "symbol": symbol, "side": side_str, "mark": float(mark),
                            "scenario_type": _scn_type,
                            "structural_invalidation": _si_journal,
                            "closed_close": (float(_cc) if _cc is not None else None),
                            "mss_4h": _mss, "reasons": list(_wte_reasons),
                            "unrealized_pnl_pct": round(unrealized_pnl_pct, 4),
                            "decision_id": _resp_keys.get("decision_id", ""),
                            "entry_price": float(position.entry_price or 0.0),
                        })
                except Exception as _wte_exc:  # noqa: BLE001 — observe, 청산/관리 무영향
                    logger.debug("would_thesis_exit observe skip %s: %s", symbol, _wte_exc)

                # ── ⑤-S4 (2026-06-23): thesis 무효화 실청산 (검증설계=live, observe 토글 제거 — 대표님 도리:
                # "검증된 방식은 다 쓴다, observe 없음"). _wte_enforce(종가확인 strict — dedup 무관, 실패 시 다음
                # tick 재시도)에 reduce_only 전량청산. 보수성: 4H MSS flip 반대 OR **종가확인(closed_close)
                # structural_invalidation 이탈**만 청산(mark 폴백 차단=wick 과발화 청산 방지, 조기컷
                # [[feedback_early_exit_opportunity_cost]] 최소화). observe try 밖(청산 실패가 debug 로 안 묻힘) —
                # 실패 시 경고+다음 tick 재시도. _close_full=reduce_only+risk gate(kill_switch/심볼/notional) 경유.
                if _wte_enforce:
                    # ── §8 결정5(2026-07-14): conviction-defer of 4H-MSS-flip thesis 컷(winner-timing,
                    #   ⑤-S5 구조 SL bound). MSS flip(가격독립·4H 저빈도=whipsaw-prone)만이 사유이고 구조
                    #   boundary 실침범(retest_failed/reclaim_failed/support_lost/resistance_lost=가격이 이미
                    #   구조 너머)이 아니며, 15m conviction 이 강하게 살아있고(delta≥θ), structural_invalidation
                    #   이 있어(아래 ⑤-S5 가 SL 을 구조선에 세팅=bound) 이번 tick 즉시 시장가 컷을 유예한다.
                    #   defer 시 continue 안 함 → ⑤-S5 로 낙하(구조 SL 세팅) + 정상 관리 계속. **매 tick 재평가**
                    #   (MSS 사유 fresh-recompute) — conviction<θ 나 구조 실침범 발생 시 그 tick 즉시 컷(SL-bounded,
                    #   무기한 억제 아님). slice2b conviction-CUT(net-neg 삭제)와 정반대 방향(컷 추가 아닌 whipsaw
                    #   컷 유예 = would-be-winner 보호). 구식 즉시컷 복원 토글 없음(θ=env 튜닝만). 분류=enforce(strict).
                    _thesis_defer = False
                    try:
                        from trade.manage.manage_conviction import (
                            manage_thesis_mss_defer_theta,
                            conviction_from_candles as _cfc_th,
                        )
                        from trade.observe.analysis.position_thesis import is_mss_only_invalidation
                        _inval_present = getattr(position, "structural_invalidation", None) is not None
                        # 분류는 **enforce(_wte_enforce_reasons, 종가확인 strict)** 사유로 — 실제 컷을 유발한 사유와
                        # 동일 SSOT(2-lens S3: raw/mark-폴백 _wte_reasons 와의 asymmetry 원천 제거).
                        # conviction defer 는 단일 경로로 항상 적용(env 토글 없음) — 아래 조건은 데이터-기반 자연분기.
                        if (_inval_present and is_mss_only_invalidation(_wte_enforce_reasons)):
                            _th_cds = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                            _th_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                            _th_cv = _cfc_th(candles=_th_cds, atr=_th_atr, is_long=is_long)
                            if _th_cv.n_factors > 0 and _th_cv.delta >= manage_thesis_mss_defer_theta():
                                _thesis_defer = True
                                logger.info(
                                    "[결정5] MSS-flip thesis 컷 defer %s %s (conviction=%.2f≥θ, ⑤-S5 SL bound): %s",
                                    symbol, side_str, _th_cv.delta, ",".join(_wte_enforce_reasons))
                    except Exception as _th_exc:  # noqa: BLE001 — defer 산출 실패=기존 즉시 컷(보수·안전방향)
                        _thesis_defer = False
                    if not _thesis_defer:
                        if self._close_full(symbol, position, mark, exit_reason="THESIS_INVALIDATED"):
                            actions.append(
                                f"🧭 thesis 무효화 청산: {symbol} {side_str} "
                                f"{','.join(_wte_reasons)} @ {mark:.4f}")
                        else:
                            logger.warning(
                                "[⑤-S4] thesis 무효화 청산 시도 실패(차단/미체결) %s — 다음 tick 재시도", symbol)
                        continue
                    # defer: continue 생략 → 아래 ⑤-S5 구조 SL backstop 으로 낙하(즉시 컷 대신 구조 SL 위임)

                # ── ⑤-S5 (2026-06-23, 대표님 GPT sign-off 조건부승인): 구조 SL backstop ──────────
                # structural_invalidation ∓ buffer×ATR 를 SL 로 set_stop_loss(no-retreat=tighten-only) 경유.
                # 위치=S4(종가확인 thesis exit) 직후·SL-hit 前(GPT ordering). S5 = intrabar catastrophe backstop
                # (buffer 너머=wick-hunt 면역, 자료조사 §2). no-retreat 라 ratcheted SL 보다 느슨하면 자동 거부
                # (이미 trailing 조인 포지션엔 no-op=의도). SL *좌표만* 이동(주문 발주 아님) → 실청산은 아래 SL-hit
                # 단일경로(reduce_only+risk gate). 검증설계=live(observe 토글 제거 — 대표님 도리, 검증된 방식 다 씀).
                try:
                    _ssl_inval = getattr(position, "structural_invalidation", None)
                    _ssl_atr = atr_by_symbol.get(symbol) if atr_by_symbol else None
                    if _ssl_inval is not None and _ssl_atr is not None:
                        _ssl_inval = float(_ssl_inval)
                        _ssl_atr = float(_ssl_atr)
                        _cur_sl = position.stop_loss
                        if (math.isfinite(_ssl_inval) and _ssl_inval > 0
                                and math.isfinite(_ssl_atr) and _ssl_atr > 0):
                            _ssl_buf = _structural_sl_buffer_atr() * _ssl_atr
                            _ssl_target = (_ssl_inval - _ssl_buf) if is_long else (_ssl_inval + _ssl_buf)
                            if math.isfinite(_ssl_target) and _ssl_target > 0:
                                # set_stop_loss = no-retreat SSOT(tighten-only): ratcheted SL 보다 느슨하면
                                # 자동 거부(no-op). cur 비정상(None/NaN/≤0)은 recovery 최초세팅 허용. True=실변경.
                                if position.set_stop_loss(_ssl_target):
                                    actions.append(
                                        f"🧱 구조 SL backstop: {symbol} {side_str} "
                                        f"SL→{position.stop_loss:.4f} (inval {_ssl_inval:.4f} ∓{_ssl_buf:.4f})")
                except Exception as _ssl_exc:  # noqa: BLE001 — backstop 산출 실패는 기존 SL/관리 흐름 무영향
                    logger.debug("structural_sl backstop skip %s: %s", symbol, _ssl_exc)

                # ── 상태기계(백서 06 §2-3) 전제 A: favorable_r + MFE peak (triple_barrier 게이트 밖) ─────
                # peak-feed 커플링 해소(plan 판정4·§3-J): favorable_r/peak 산출을 _tb.is_enabled() 밖으로 —
                # _tb OFF 여도 손실측 관리(early_loss_cut·giveback·W2)가 살아있게 한다(기본 ON이라 패리티 무영향).
                _fav_r = None  # IMP-356: observer hook 이 _tb disabled 시에도 참조 → 초기화
                if position.opened_at is not None:
                    try:
                        from trade.manage.breakeven_r import compute_r_multiple
                        _fav_r = compute_r_multiple(position, mark)
                    except Exception:  # noqa: BLE001 — R 실패 시 tp1_hit/promoted_at 만으로 판정
                        _fav_r = None
                # IMP-359: MFE peak(max_favorable_r) 갱신 — giveback 판정·재시작 보존·상태분류 전제.
                # _tb 게이트 밖·ats 前으로 이동(구조 SSOT). _fav_r None/비유한이면 skip(이전 peak 유지).
                if _fav_r is not None and math.isfinite(_fav_r):
                    _prev_peak = getattr(position, "max_favorable_r", None)
                    # 신규 또는 오염된(nan/inf) prev 는 _fav_r 로 정화(Codex 참고 위생).
                    if _prev_peak is None or not math.isfinite(_prev_peak):
                        position.max_favorable_r = _fav_r
                    else:
                        position.max_favorable_r = max(_prev_peak, _fav_r)

                # ── 전제 B: classify_state = RUNNER/EXHAUSTION 단일 SSOT (5곳 중복 삭제·same-tick 모순 봉합) ──
                # 매 틱 1회 산출(fresh-recompute, stale 저장 안 함). RUNNER/EXHAUSTION 에 민감한 소비자
                # (ats 연장·tp_downward 하향·pre_tp_trail_defer 보류)에 _state_runner 주입 → 독립 재계산 제거.
                _sym_trend_state = (trend_by_symbol or {}).get(symbol)
                _state_aligned = None
                if _sym_trend_state in ("bullish", "bearish"):
                    _state_aligned = (_sym_trend_state == "bullish") if is_long else (_sym_trend_state == "bearish")
                _state = classify_state(
                    favorable_r=_fav_r,
                    max_favorable_r=getattr(position, "max_favorable_r", None),
                    trend_aligned=_state_aligned,
                    within_grace=_tb.within_fill_grace(hold_minutes),
                    tp1_hit=bool(getattr(position, "tp1_hit", False)),
                )
                _state_runner = (_state == TREND_ALIVE)

                # ── 0. Triple Barrier Time stop (Lopez de Prado 2018) — due 판정(집행은 SL/TP2 後·TP1 前) ──
                # IMP-306: **due 판정만 여기서**. 가격청산(SL/TP2 전량) 우선(정확 attribution). due 면 TP1
                # 부분청산보다 먼저 전량 TIME_STOP. max_hold 는 ratchet/SL 前 1회 계산(resolve_max_hold =
                # tp1_hit/promoted_at proof 의존). ⭐ cranky-wilbur Phase A / IMP-A3 엔진별 분봉.
                time_stop_due = False
                time_stop_max_hold = None
                _ats_native = None    # 적응형 override 前 native max_hold(관측)
                _ats_runner = None    # RUNNER(추세 살아있음) — 관측(mfe_path)
                _ats_reason = ""      # 결정 사유(관측)
                if _tb.is_enabled() and position.opened_at is not None:
                    # IMP-289 (Option C): favorable_r 전달 → SWING 입증 시 native→swing 확장.
                    time_stop_max_hold = _tb.resolve_max_hold(position, favorable_r=_fav_r)
                    _native_hold_d6 = time_stop_max_hold  # D6 lengthen 캡 산출용(ATS override 前)
                    # 적응형 시간제한: RUNNER(TREND_ALIVE=추세 살아있는 winner)면 native→엔진별 cap 연장
                    # (XRP 60분 컷 방지). RUNNER 판정 = classify_state 단일 SSOT 주입(독립 재계산 제거).
                    # R9: enabled(default ON)=live 연장 / off=native 컷(observe 제거).
                    try:
                        from trade.manage.adaptive_time_stop import (
                            adaptive_time_stop_enabled, evaluate_time_stop_extension,
                        )
                        if adaptive_time_stop_enabled():   # R9: observe 제거 → enabled=live 연장 / off=native
                            _ats_native = time_stop_max_hold  # override 前 native 보존(관측)
                            # slice1 결정4(2026-07-14): 다인자 conviction 우선 주입(조야한 trend_aligned/runner
                            # 상위 — 모멘텀·구조 연속). candles(15m)+ATR 부족(n_factors=0) → None → runner 폴백.
                            _ats_conv = None
                            try:
                                from trade.manage.manage_conviction import conviction_from_candles as _cfc_ats
                                _ats_cds = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                                _ats_c_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                                _ats_cv = _cfc_ats(candles=_ats_cds, atr=_ats_c_atr, is_long=is_long)
                                if _ats_cv.n_factors > 0:
                                    _ats_conv = _ats_cv.delta
                            except Exception:  # noqa: BLE001 — conviction 실패=None(runner 폴백)
                                _ats_conv = None
                            _ats = evaluate_time_stop_extension(
                                engine_name=getattr(position, "signal_engine", "") or "",
                                native_max_hold=time_stop_max_hold,
                                favorable_r=_fav_r,
                                max_favorable_r=getattr(position, "max_favorable_r", None),
                                trend_aligned=_state_aligned,
                                hold_minutes=hold_minutes,
                                trade_style=getattr(position, "trade_style", None),  # S4-b: style cap bound
                                runner=_state_runner,        # conviction None 시 classify_state SSOT 폴백
                                conviction=_ats_conv,        # 우선: 다인자 conviction(설계 §8.1)
                            )
                            _ats_runner = bool(_ats.runner)
                            _ats_reason = _ats.reason
                            if _ats.extended:
                                logger.info(
                                    "[adaptive_time_stop] %s %s EXTEND (fav_r=%s)",
                                    symbol, _ats.reason, _fav_r)
                                time_stop_max_hold = _ats.effective_max_hold   # live 연장(observe 제거)
                    except Exception as _ats_exc:  # noqa: BLE001 — 적응형 실패는 기존 native(보수)
                        logger.debug("adaptive_time_stop skip %s: %s", symbol, _ats_exc)
                    # D6 slice3 (AB-0027): vol_state 시간제한 적응 — ats 합성(RUNNER 확장) 後 최종 hold 에
                    # 적용. **downside-only 기본**: panic/elevated 단축(RUNNER 확장도 cut 가능 — 고변동
                    # 노출↓이 우선), calm 연장은 서브플래그 OFF(기본)면 무시(치명방향 차단). off(default, R9)=무변경.
                    try:
                        _mhvs = (vol_state_by_symbol.get(symbol)
                                 if vol_state_by_symbol is not None else None)
                        # Codex S2 합성: calm 연장 상한 = native + ATS 엔진캡 (미상 시 연장 안 함)
                        try:
                            from trade.manage.adaptive_time_stop import _extend_cap_for_engine
                            _lengthen_cap_d6 = int(_native_hold_d6) + max(
                                0, int(_extend_cap_for_engine(getattr(position, "signal_engine", "") or "")))
                        except Exception:  # noqa: BLE001 — 캡 산출 실패=연장 금지(보수)
                            _lengthen_cap_d6 = None
                        time_stop_max_hold = _tb.apply_vol_state_to_max_hold(
                            time_stop_max_hold, _mhvs, lengthen_cap=_lengthen_cap_d6)
                    except Exception:  # noqa: BLE001 — 실패 시 기존 값(보수)
                        pass
                    # IMP-290: fill grace — 체결 후 grace 분 미만이면 TIME_STOP 유예.
                    time_stop_due = (
                        time_stop_max_hold > 0
                        and hold_minutes >= time_stop_max_hold
                        and not _tb.within_fill_grace(hold_minutes)
                    )

                # ── ⑤-P4: archetype 출구 라우팅 관측(would_manage_route) — record-only ───────────
                # scenario_type→archetype 분류 후 archetype별 trail/time-stop/BE 가 '무엇일지'를 현 generic
                # (signal_engine) 실값과 나란히 기록. **실 출구액션 무변경(byte-identical)** — S4/S5 enforce 의
                # archetype별 출구 cohort 토대. 자체 try/except fail-soft(이후 TIME_STOP/BE/chandelier 절대 미차단).
                # 입력(_fav_r·time_stop_max_hold·_ats_native·max_favorable_r)은 위 TIME_STOP 블록서 이미 산출됨.
                try:
                    from trade.manage.exit_route_prior import would_manage_route as _wmr_fn
                    _wmr_native = _ats_native if _ats_native is not None else time_stop_max_hold
                    _wmr_trend = (trend_by_symbol or {}).get(symbol)
                    _wmr_aligned = None
                    if _wmr_trend in ("bullish", "bearish"):
                        _wmr_aligned = (_wmr_trend == "bullish") if is_long else (_wmr_trend == "bearish")
                    _wmr_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                    # ⑤-P3: manage-time spot-perp CVD flow 컨텍스트 — ①-갭2 provider 캐시(재fetch 0) 재사용.
                    # observe_positioning 이 스캔당 산출한 (div,z) → would_manage_route 에 flow 축 annotation
                    # (CVD 단독 무효화 금지; 미관측/키불일치 → None 폴백).
                    _wmr_cvd_div = _wmr_cvd_z = None
                    try:
                        from trade.observe.analysis.divergence_baseline import get_cvd_provider
                        _cvd_pair = get_cvd_provider().last_signed(symbol)
                        if _cvd_pair is not None:
                            _wmr_cvd_div, _wmr_cvd_z = _cvd_pair
                    except Exception:  # noqa: BLE001 — observe, CVD 미가용 시 None
                        _wmr_cvd_div = _wmr_cvd_z = None
                    _wmr = _wmr_fn(
                        position=position, atr=_wmr_atr, trend_aligned=_wmr_aligned,
                        fav_r=_fav_r, max_fav_r=getattr(position, "max_favorable_r", None),
                        hold_minutes=hold_minutes, native_max_hold=_wmr_native, freeze=_freeze,
                        cvd_div=_wmr_cvd_div, cvd_z=_wmr_cvd_z)
                    # dedup: archetype 불변 episode 의 30분 hold-bucket 당 1회(매 tick 재기록 방지, 버킷 넘어가면
                    # 재기록 허용 = trajectory 관측). _wte_seen 과 독립 set(would_thesis_exit dedup byte-identical).
                    _wmr_key = f"{symbol}|{side_str}|{position.entry_price}|{_wmr['archetype']}|{hold_minutes // 30}"
                    if _wmr_key not in self._wmr_seen:
                        if len(self._wmr_seen) > 2000:
                            self._wmr_seen.clear()
                        self._wmr_seen.add(_wmr_key)
                        logger.info(
                            "[would_manage_route] %s %s arch=%s trail %.2f->%.2f be %.2f->%.2f cap %s->%s",
                            symbol, side_str, _wmr["archetype"],
                            _wmr["gen_trail_mult"], _wmr["would_trail_mult"],
                            (_wmr["gen_be_proof_r"] or 0.0), (_wmr["would_be_proof_r"] or 0.0),
                            _wmr["gen_time_cap_min"], _wmr["would_time_cap_min"])
                        _journal_would_manage_route({
                            "ts": datetime.now(timezone.utc).isoformat(),
                            "symbol": symbol, "side": side_str, "mark": float(mark),
                            **_wmr,
                            "fav_r": (round(float(_fav_r), 4) if _fav_r is not None else None),
                            "hold_minutes": int(hold_minutes),
                            "unrealized_pnl_pct": round(unrealized_pnl_pct, 4),
                            "decision_id": _resp_keys.get("decision_id", ""),
                            "entry_price": float(position.entry_price or 0.0),
                            "dedup_key": _wmr_key,
                        })
                except Exception as _wmr_exc:  # noqa: BLE001 — observe, 청산/관리 무영향
                    logger.debug("would_manage_route observe skip %s: %s", symbol, _wmr_exc)

                # TP 하향(조기익절): EXHAUSTION(추세 죽음+이익확보)에서만 TP 를 mark 쪽으로 당겨 확보.
                # RUNNER 중엔 금지(승자컷 방지). R9(2026-06-23): observe 제거 → enabled=live 적용 / off=rollback.
                # _freeze 면 skip(부정확 좌표).
                if not _freeze:
                    try:
                        from trade.manage.tp_downward import (
                            evaluate_tp_downward, tp_downward_enabled,
                        )
                        if tp_downward_enabled():
                            _td_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                            _td_trend = (trend_by_symbol or {}).get(symbol)
                            _td_aligned = None
                            if _td_trend in ("bullish", "bearish"):
                                _td_aligned = (_td_trend == "bullish") if is_long else (_td_trend == "bearish")
                            # §8 결정16(2026-07-14): 다인자 conviction 주입(conviction≥θ=추세살아있음→하향 금지
                            #   =러너 더 먹기). None → runner(classify_state SSOT) 폴백. conviction_from_candles SSOT.
                            _td_conv = None
                            try:
                                from trade.manage.manage_conviction import conviction_from_candles as _cfc_td
                                _td_cds = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                                _td_cv = _cfc_td(candles=_td_cds, atr=_td_atr, is_long=is_long)
                                if _td_cv.n_factors > 0:
                                    _td_conv = _td_cv.delta
                            except Exception:  # noqa: BLE001 — conviction 실패=None(runner 폴백)
                                _td_conv = None
                            _td = evaluate_tp_downward(
                                side="long" if is_long else "short", mark=mark, atr=_td_atr,
                                favorable_r=_fav_r, max_favorable_r=getattr(position, "max_favorable_r", None),
                                trend_aligned=_td_aligned,
                                take_profit_1=position.take_profit_1, take_profit_2=position.take_profit_2,
                                stop_loss=position.stop_loss,  # S2 가드: ratchet-SL 너머 손실측 TP 차단(미러스윕 #12)
                                runner=_state_runner,  # M-B: classify_state SSOT 주입(EXHAUSTION 독립 재계산 제거)
                                conviction=_td_conv,   # §8 결정16: 우선(다인자) — None 시 runner 폴백
                            )
                            if _td.should_lower:
                                logger.info(
                                    "[tp_downward] %s %s new_tp1=%s new_tp2=%s",
                                    symbol, _td.reason, _td.new_tp1, _td.new_tp2)
                                # TP 하향은 양방향이라 no-retreat 무관 — 현재가 안쪽 금지(candidate>mark long)
                                # + ratchet-SL 너머 손실측 금지(candidate>stop_loss long)를 evaluate 가 보장. 직접 적용.
                                if _td.new_tp1 is not None:
                                    position.take_profit_1 = _td.new_tp1
                                if _td.new_tp2 is not None:
                                    position.take_profit_2 = _td.new_tp2
                    except Exception as _td_exc:  # noqa: BLE001 — TP 하향 실패는 무영향(보수)
                        logger.debug("tp_downward skip %s: %s", symbol, _td_exc)

                # SL hit 선계산(아래 SL 블록과 공유 — 정합·divergence 방지). stop_loss None 이면 False.
                _sl_hit_now = position.stop_loss is not None and (
                    (is_long and mark <= position.stop_loss)
                    or (not is_long and mark >= position.stop_loss)
                )

                # IMP-356: MFE-path 관측(순수 기록·throttle·fail-soft). 차단/청산/사이징 무영향.
                # _freeze(divergent testnet mark)면 부정확 좌표라 skip(위 MFE/MAE update 와 동일 정책).
                # LLM defer continue(아래) 前에 기록해 매 틱 궤적 보존.
                if not _freeze and mfe_path_observer_enabled():
                    # precedence SSOT observe (2026-06-12): 통합 RUNNER/EXHAUSTION/NEUTRAL 판정을 매 틱 기록.
                    # M-B(2026-07-12): 통합 SSOT = classify_state(위 _state). enforce 소비자(ats/tp_downward/
                    # trail_defer)가 _state_runner 를 이미 주입받아 drift 원천 봉합 — 관측 라벨도 동일 SSOT 파생.
                    _runner_state = runner_state_of(_state)
                    try:
                        record_mfe_path_point(
                            symbol=symbol,
                            signal_engine=getattr(position, "signal_engine", "") or "",
                            trade_style=str(getattr(position, "trade_style", "")).split(".")[-1].lower(),
                            side="long" if is_long else "short",
                            hold_minutes=hold_minutes,
                            max_hold=time_stop_max_hold,
                            current_r=_fav_r,
                            current_pnl_pct=unrealized_pnl_pct,
                            tp1_hit=bool(getattr(position, "tp1_hit", False)),
                            time_stop_due=time_stop_due,
                            decision_id=str(_resp_keys.get("decision_id", "") or ""),
                            pair_id=str(_resp_keys.get("pair_id", "") or ""),
                            mode=str(getattr(self._settings, "mode", "") or ""),
                            native_max_hold=_ats_native,
                            ats_runner=_ats_runner,
                            ats_reason=_ats_reason,
                            runner_state=_runner_state,
                        )
                    except Exception:  # noqa: BLE001 — 관측 실패는 매매 무영향
                        pass

                # IMP-306(Codex S1, 2R): due 시 LLM exit defer 판정을 **여기서 1회**(ratchet 前·"TIME_STOP"
                # reason = 구동작과 동일 metadata/timing). defer 면 그대로 continue(구동작). 미defer면
                # 아래 SL/TP2/TIME_STOP 블록이 due 일 때 defer 재호출 안 함 → strict PnL-neutral.
                # codex S1(H3): due + 동시 SL hit 이면 이 TIME_STOP LLM defer 를 skip — SL 손실보호 우선
                # (아래 H3 "time_stop_due 면 즉시 발화" 의도 보존). SL hit 시 SL 블록이 due 라 LLM 재호출
                # 없이 발화 → bounded. SL hit 없으면 기존 TIME_STOP LLM defer 그대로(회귀 없음).
                # W-L-H(2026-07-12, deep-review sl-hotloop-blocking-llm S2 봉합): W2 이익러너 partial 후엔
                # time_stop_due 가 잔여수명 내내 True 로 유지되는데(hold≥max_hold 재계산, :676) TIME_STOP
                # 전량컷은 아래 :1257 continue 로 다시 안 오므로 여기서 defer 판정할 대상이 없다. approve/
                # fallback/저신뢰 판정은 _llm_exit_deferred_at 을 세팅 안 해(:175-179) 매 틱 동기 ask_exit_
                # sanity_blocking(≤30s) 재호출 = SL/TP 집행 hot-loop. → partial 완료(멱등 영속 플래그
                # time_stop_partial_done) 후엔 TIME_STOP LLM defer 를 skip 해 bounded 복원(잔량은 SL/트레일
                # 블록이 소유, defer 없어도 손실보호 무결). partial 前 tick 은 종전과 동일(회귀 없음).
                if (
                    time_stop_due and not _sl_hit_now
                    and not getattr(position, "time_stop_partial_done", False)
                    and _llm_exit_should_defer(
                        symbol, "TIME_STOP", position, mark, unrealized_pnl_pct, hold_minutes,
                    )
                ):
                    continue

                # ── L1(2026-07-08): EARLY_LOSS_CUT — 조기 손실컷 (BE-R *직전* 평가) ──────
                # 데이터(mfe_path 73포지션, reconstructor SSOT): hold≥N분·peak favorable_r<X·TP1 미체결
                # 루저를 −1.05R 전 ~−0.24R 서 salvage → 순EV +0.243R/트리거(n=24). 삽입점 정당화:
                #   • 위(347) MAX_LOSS_R 백스톱 · (367) should_block_exit(kill_switch) continue 뒤 →
                #     최상단 안전가드(파산선 백스톱·킬스위치)를 존중(그 continue 에 안 닿는 정상 tick 만 도달).
                #   • 아래 SL(964)·TIME_STOP(1090) 블록 *前* → SL/시간컷보다 먼저 조기 salvage(설계 목표).
                #   • BE-R/trail/TP 블록 前 → 컷 대상은 아직 BE arm 도 안 된(peak<0.1R) 루저라 순서 무해.
                # 두 가드(설계 정합):
                #   • not _sl_hit_now — 이미 SL 가격 도달 시엔 SL 블록이 SL 라벨·정확 손익으로 소유(salvage
                #     기회는 이미 지남). early_loss_cut 이 실제 SL hit 를 EARLY_LOSS_CUT 로 재라벨→attribution
                #     오염 방지. early_loss_cut 은 'SL 前 표류 소손실' 전용(설계 목표 = -1.05R 전 조기 salvage).
                #   • not _freeze — divergent(testnet 튐) 부정확 좌표로 재량 청산 금지(tp_downward/pre_tp_trail/
                #     mfe observer 와 동일 정책). SL 발화만 _freeze 에서 H3 bounded, 재량 컷은 정상 tick 한정.
                # 입력(hold_minutes·max_favorable_r·_fav_r·tp1_hit)은 위 TIME_STOP/MFE-peak 블록서 이미 산출.
                # 전량청산(_close_full)이라 포지션당 1회 자연 보장. fail-soft(이후 BE-R/SL/TIME_STOP 무영향).
                try:
                    from trade.manage.early_loss_cut import (
                        early_loss_cut_enabled, should_early_loss_cut,
                    )
                    if not _sl_hit_now and not _freeze and early_loss_cut_enabled() and should_early_loss_cut(
                        hold_minutes=hold_minutes,
                        peak_favorable_r=getattr(position, "max_favorable_r", None),
                        current_favorable_r=_fav_r,
                        tp1_hit=bool(getattr(position, "tp1_hit", False)),
                        # OWNER A1: swing 논지 분단위 salvage 금지 — style-aware min_hold/면제
                        trade_style=str(
                            getattr(position, "trade_style", None)
                            or getattr(position, "entry_trade_style", None)
                            or ""
                        ).split(".")[-1].lower(),
                        # OWNER A1+: scenario scale_in → day 바닥 (10분 ELC 논지 파괴 차단)
                        scenario_id=str(getattr(position, "scenario_id", "") or ""),
                        leg_policy=str(getattr(position, "leg_policy", "") or ""),
                    ):
                        _elc_peak = getattr(position, "max_favorable_r", None)
                        if self._close_full(symbol, position, mark, exit_reason="EARLY_LOSS_CUT"):
                            direction = "롱" if is_long else "숏"
                            actions.append(
                                f"✂️ EARLY_LOSS_CUT: {symbol} {direction} @ {mark:.4f}"
                                f" (보유 {hold_minutes}min·peak_r={_elc_peak})")
                            self._record_response(
                                symbol, position, action="EARLY_LOSS_CUT",
                                trigger=f"조기 손실컷 {hold_minutes}min peak_r={_elc_peak}",
                                mark=mark, keys=_resp_keys)
                            _journal_early_loss_cut({
                                "ts": datetime.now(timezone.utc).isoformat(),
                                "symbol": symbol, "side": side_str,
                                "hold_min": int(hold_minutes),
                                "peak_r": (round(float(_elc_peak), 4) if _elc_peak is not None else None),
                                "current_r": (round(float(_fav_r), 4) if _fav_r is not None else None),
                                "mark": float(mark),
                                "decision_id": _resp_keys.get("decision_id", ""),
                            })
                            continue
                except Exception as exc:  # noqa: BLE001 — 조기컷 실패는 기존 BE-R/SL/TIME_STOP 흐름 무영향
                    logger.warning("early_loss_cut evaluation failed %s: %s", symbol, exc)

                # ── OWNER D1–D2: 레벨 이벤트 관리 playbook (제안 저널 — 기존 게이트 소유권 불변) ──
                # 액션 실행은 BE/trail/TP/SL 기존 블록이 담당. 여기선 계획 객체 관측 + ADD_PYRAMID arm 힌트.
                try:
                    from trade.manage.manage_playbook import (
                        build_manage_context_from_position, decide_on_level_touch,
                        ADD_PYRAMID, FULL_EXIT, TIGHTEN_SL, TRAIL, EXTEND_TARGET,
                        PARTIAL_TP,
                    )
                    if not _freeze and mark is not None:
                        _atr_pb = None
                        try:
                            _atr_pb = (atr_by_symbol or {}).get(symbol)
                        except Exception:  # noqa: BLE001
                            _atr_pb = None
                        _levels_pb = []
                        for _attr in ("take_profit", "take_profit_1", "take_profit_2", "stop_loss"):
                            _lv = getattr(position, _attr, None)
                            if _lv is not None:
                                try:
                                    _levels_pb.append(float(_lv))
                                except (TypeError, ValueError):
                                    pass
                        _tp_state = None
                        try:
                            _snap_pb = (getattr(self, "_last_snapshots", None) or {}).get(symbol)
                            _tp_state = getattr(_snap_pb, "trend_phase", None) if _snap_pb else None
                        except Exception:  # noqa: BLE001
                            _tp_state = None
                        _trend_s = 0.0
                        _exh = False
                        if _tp_state is not None:
                            try:
                                _adx = float(getattr(_tp_state, "adx", 0) or 0)
                                _trend_s = max(0.0, min(1.0, _adx / 50.0)) if _adx else 0.0
                            except (TypeError, ValueError):
                                _trend_s = 0.0
                            _exh = bool(getattr(_tp_state, "is_exhaustion", False))
                        _snap_pb2 = None
                        try:
                            _snap_pb2 = (getattr(self, "_last_snapshots", None) or {}).get(symbol)
                        except Exception:  # noqa: BLE001
                            _snap_pb2 = None
                        _mctx = build_manage_context_from_position(
                            position, float(mark),
                            atr=float(_atr_pb or 0) or 0.0,
                            level_prices=_levels_pb,
                            trend_strength=_trend_s,
                            is_exhaustion=_exh,
                            favorable_r=_fav_r,
                            peak_r=getattr(position, "max_favorable_r", None),
                            hold_min=float(hold_minutes or 0),
                            snapshot=_snap_pb2,
                        )
                        _mdec = decide_on_level_touch(_mctx)
                        if _mdec.action != "HOLD":
                            _journal_would_manage_route({
                                "ts": datetime.now(timezone.utc).isoformat(),
                                "event": "manage_playbook",
                                "symbol": symbol,
                                "side": side_str,
                                "action": _mdec.action,
                                "reason": _mdec.reason,
                                "confidence": _mdec.confidence,
                                "meta": _mdec.meta,
                                "strategy_id": getattr(position, "strategy_id", None),
                                "scenario_id": getattr(position, "scenario_id", None),
                                "trade_style": str(getattr(position, "trade_style", "") or ""),
                            })
                        # D2–D3: playbook → 기존 게이트 힌트(강제 우회 없음 · risk/no-retreat 유지)
                        try:
                            if _mdec.action == ADD_PYRAMID and not _exh:
                                setattr(position, "_playbook_pyramid_arm", True)
                                setattr(position, "_playbook_pyramid_meta", dict(_mdec.meta or {}))
                            elif _mdec.action == TIGHTEN_SL:
                                setattr(position, "_playbook_tighten_req", True)
                            elif _mdec.action == TRAIL:
                                setattr(position, "_playbook_trail_req", True)
                                # trail-alive 러너 보류 해제 힌트(이익 잠금 우선)
                                if float(_mdec.confidence or 0) >= 0.55:
                                    setattr(position, "_playbook_force_trail", True)
                            elif _mdec.action == EXTEND_TARGET:
                                setattr(position, "_playbook_extend_target", True)
                            elif _mdec.action == PARTIAL_TP:
                                setattr(position, "_playbook_partial_tp", True)
                            elif _mdec.action == FULL_EXIT and float(_mdec.confidence or 0) >= 0.85:
                                setattr(position, "_playbook_full_exit_req", True)
                        except Exception:  # noqa: BLE001
                            pass
                        # 무효화 터치 고신뢰: SL 을 무효선 쪽으로 no-retreat 조임(전량 청산은 SL/TP 경로)
                        if (
                            getattr(position, "_playbook_full_exit_req", False)
                            and not _freeze
                            and mark is not None
                            and _mdec.reason == "plan_invalidation_touch"
                        ):
                            try:
                                _inv_m = (_mdec.meta or {}).get("invalidation")
                                if _inv_m is not None:
                                    _inv_f = float(_inv_m)
                                    if hasattr(position, "set_stop_loss"):
                                        position.set_stop_loss(_inv_f, allow_retreat=False)
                                    else:
                                        _cur_sl = float(getattr(position, "stop_loss", 0) or 0)
                                        if is_long and _inv_f > _cur_sl:
                                            position.stop_loss = _inv_f
                                        elif (not is_long) and (_cur_sl <= 0 or _inv_f < _cur_sl):
                                            position.stop_loss = _inv_f
                            except Exception:  # noqa: BLE001 — fail-soft
                                pass
                        # TIGHTEN 요청: 이익 중이면 entry 쪽으로 10% ratchet (no-retreat)
                        if (
                            getattr(position, "_playbook_tighten_req", False)
                            and not _freeze
                            and _fav_r is not None
                            and float(_fav_r) >= 0.3
                            and mark is not None
                        ):
                            try:
                                _ent = float(getattr(position, "entry_price", 0) or 0)
                                _cur_sl = float(getattr(position, "stop_loss", 0) or 0)
                                if _ent > 0 and _cur_sl > 0:
                                    if is_long:
                                        _cand = _cur_sl + 0.10 * max(0.0, _ent - _cur_sl)
                                        if _cand > _cur_sl and _cand < float(mark):
                                            if hasattr(position, "set_stop_loss"):
                                                position.set_stop_loss(_cand, allow_retreat=False)
                                            else:
                                                position.stop_loss = _cand
                                    else:
                                        _cand = _cur_sl - 0.10 * max(0.0, _cur_sl - _ent)
                                        if _cand < _cur_sl and _cand > float(mark):
                                            if hasattr(position, "set_stop_loss"):
                                                position.set_stop_loss(_cand, allow_retreat=False)
                                            else:
                                                position.stop_loss = _cand
                            except Exception:  # noqa: BLE001
                                pass
                        # EXTEND_TARGET: 강한 추세 시 TP1/TP2 바깥으로 soft ratchet (안쪽 이동 금지)
                        if (
                            getattr(position, "_playbook_extend_target", False)
                            and not _freeze
                            and not _exh
                            and _fav_r is not None
                            and float(_fav_r) >= 0.8
                            and mark is not None
                        ):
                            try:
                                _atr_x = float(_atr_pb or 0) or (float(mark) * 0.005)
                                _tp1 = getattr(position, "take_profit_1", None)
                                _tp2 = getattr(position, "take_profit_2", None)
                                if is_long:
                                    if _tp1 is not None and float(_tp1) > 0:
                                        _nt = max(float(_tp1), float(mark) + 0.35 * _atr_x)
                                        if _nt > float(_tp1):
                                            position.take_profit_1 = _nt
                                    if _tp2 is not None and float(_tp2) > 0:
                                        _nt2 = max(float(_tp2), float(position.take_profit_1 or _tp2) + 0.25 * _atr_x)
                                        if _nt2 > float(_tp2):
                                            position.take_profit_2 = _nt2
                                else:
                                    if _tp1 is not None and float(_tp1) > 0:
                                        _nt = min(float(_tp1), float(mark) - 0.35 * _atr_x)
                                        if _nt < float(_tp1):
                                            position.take_profit_1 = _nt
                                    if _tp2 is not None and float(_tp2) > 0:
                                        _nt2 = min(float(_tp2), float(position.take_profit_1 or _tp2) - 0.25 * _atr_x)
                                        if _nt2 < float(_tp2):
                                            position.take_profit_2 = _nt2
                            except Exception:  # noqa: BLE001
                                pass
                except Exception as _pb_exc:  # noqa: BLE001 — playbook 실패 무영향
                    logger.debug("manage_playbook skip %s: %s", symbol, _pb_exc)

                # [삭제됨] slice2b CONVICTION_CUT — 재검증서 net-negative(배포 predicate 기준, would-be-winner
                # over-cut). early_loss_cut.py 상단 주석 참조. 트레일-defer(slice2a, 위 0c 블록)만 conviction 소비.

                # ── 0. BE-R 트리거 (IMP-061 + B-BE conviction) — SL 체크 *전* 갱신.
                # +R multiple 도달 시 SL을 entry로 옮겨 손익 역전 방어.
                # B-BE: 다인자 conviction≥θ 이면 extra_R 요구(premature BE defer, winner-timing).
                # default ON (CRYPTO_BREAKEVEN_R_ENABLED). idempotent (be_moved_by_r flag).
                try:
                    from trade.manage.breakeven_r import apply_breakeven_r
                    _be_conv = None
                    if not _freeze:
                        try:
                            from trade.manage.manage_conviction import conviction_from_candles as _cfc_be
                            _c15 = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                            _atr_be = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                            _mc = _cfc_be(candles=_c15, atr=_atr_be, is_long=is_long)
                            if _mc is not None and getattr(_mc, "n_factors", 0) > 0:
                                _be_conv = float(_mc.delta)
                        except Exception:  # noqa: BLE001 — conviction 실패=정적 BE
                            _be_conv = None
                    if not _freeze and apply_breakeven_r(position, mark, conviction=_be_conv):  # H2 freeze
                        direction = "롱" if is_long else "숏"
                        actions.append(
                            f"🛡️ BE-R 발동: {symbol} {direction} @ {mark:.4f}"
                            f" → SL={position.stop_loss:.4f} (entry)"
                        )
                        self._record_response(
                            symbol, position, action="BE_R", trigger="BE-R (+R 도달)",
                            mark=mark, keys=_resp_keys,
                            old_sl=position.initial_stop_loss, new_sl=position.stop_loss)
                        if self._notifier is not None:
                            try:
                                self._notifier.send_position_update(PositionUpdate(
                                    symbol=symbol,
                                    side=side_str,
                                    update_type="sl_adjusted",
                                    old_sl=position.initial_stop_loss,
                                    new_sl=position.stop_loss,
                                    old_tp1=position.take_profit_1,
                                    new_tp1=position.take_profit_1,
                                    old_tp2=position.take_profit_2,
                                    new_tp2=position.take_profit_2,
                                    entry_price=position.entry_price,
                                    current_price=mark,
                                    unrealized_pnl_pct=unrealized_pnl_pct,
                                    hold_minutes=hold_minutes,
                                    reason_title="BE-R 발동 — SL을 손익분기점으로 이동",
                                    reason_details=[
                                        "수익 +R 도달 → 손실 역전 방어",
                                        f"SL {position.initial_stop_loss:.4f} → {position.stop_loss:.4f}",
                                    ],
                                ))
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("send_position_update(be_r) failed: %s", exc)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("breakeven_r evaluation failed %s: %s", symbol, exc)

                # ── 0b. Phase 2C-B BTC fast SL / regime response.
                # BTC 전용이며 기존 SL을 더 타이트하게 ratchet 할 뿐, 주문 실행은 하지 않는다.
                try:
                    from trade.execute.btc_fast_sl import apply_btc_fast_sl
                    _atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                    # H2: divergent tick freeze — testnet 튐 가격으로 SL ratchet 금지
                    _fast_sl = apply_btc_fast_sl(position, mark, _atr) if not _freeze else None
                    if _fast_sl is not None and _fast_sl.applied and _fast_sl.new_sl is not None:
                        direction = "롱" if is_long else "숏"
                        actions.append(
                            f"⚡ BTC fast SL: {symbol} {direction} @ {mark:.4f}"
                            f" SL {_fast_sl.old_sl:.4f} → {_fast_sl.new_sl:.4f}"
                            f" ({_fast_sl.reason})"
                        )
                        self._record_response(
                            symbol, position, action="BTC_FAST_SL", trigger=str(_fast_sl.reason),
                            mark=mark, keys=_resp_keys, old_sl=_fast_sl.old_sl, new_sl=_fast_sl.new_sl)
                        if self._notifier is not None:
                            try:
                                self._notifier.send_position_update(PositionUpdate(
                                    symbol=symbol,
                                    side=side_str,
                                    update_type="sl_adjusted",
                                    old_sl=_fast_sl.old_sl,
                                    new_sl=_fast_sl.new_sl,
                                    old_tp1=position.take_profit_1,
                                    new_tp1=position.take_profit_1,
                                    old_tp2=position.take_profit_2,
                                    new_tp2=position.take_profit_2,
                                    entry_price=position.entry_price,
                                    current_price=mark,
                                    unrealized_pnl_pct=unrealized_pnl_pct,
                                    hold_minutes=hold_minutes,
                                    reason_title="BTC fast SL — fast profit-lock(이익구간 SL 조임)",
                                    reason_details=[
                                        f"SL {_fast_sl.old_sl:.4f} → {_fast_sl.new_sl:.4f}",
                                        f"reason={_fast_sl.reason}",
                                    ],
                                ))
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("send_position_update(btc_fast_sl) failed: %s", exc)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("btc_fast_sl evaluation failed %s: %s", symbol, exc)

                # ── 0c. IMP(2026-06-01, 방식교체 2026-07-08): pre-TP 결정론 이익 트레일 (LLM 무관·매틱·전심볼).
                # TP1 전 + favorable_r≥trigger 면 **최근 스윙로우(구조 지지선) ∓ ATR버퍼**로 ratchet 트레일
                # → 중간이익 잠금(구 mark-추종 "팍 쪼임" 삭제). candles_by_symbol(15m) 공급. early-guard 일관·단방향.
                try:
                    from trade.manage.pre_tp_profit_trail import apply_pre_tp_profit_trail
                    _ptt_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                    _ptt_candles = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                    _old_ptt_sl = position.stop_loss
                    # R9(2026-06-23): 'trend-alive 보류'를 트레일 tighten *前*에 판정해 live 적용.
                    # RUNNER(추세alive+이익입증+giveback작음) 면 이번 cycle 트레일 tighten skip(러너 room).
                    # AB(session_2230): Day15m swing TRAILING_SL 14/18 이 본 트레일 = winner 컷(MFE 1.40%
                    # →실현 +0.33% 반납, 청산후 +0.89% 추세지속). defer=보호 tighten 생략(SL 후퇴 아님=no-retreat
                    # 무관). EXHAUSTION(giveback>cap)엔 defer 안 함=트레일 정상 이익잠금. codex_required(SL 경로).
                    _ptd_defer = False
                    try:
                        from trade.manage import pre_tp_trail_defer as _ptd
                        if _ptd.is_enabled() and not _freeze:
                            from trade.manage.breakeven_r import compute_r_multiple as _ptd_crm
                            try:
                                _ptd_fav = _ptd_crm(position, mark)
                            except Exception:  # noqa: BLE001 — R 실패는 None(보수=defer 안 함)
                                _ptd_fav = None
                            _ptd_trend = (trend_by_symbol or {}).get(symbol)
                            _ptd_aligned = None
                            if _ptd_trend in ("bullish", "bearish"):
                                _ptd_aligned = ((_ptd_trend == "bullish") if is_long
                                                else (_ptd_trend == "bearish"))
                            # slice2(2026-07-13): 조야한 1h EMA trend → 다인자 conviction 으로 defer 판정.
                            # candles(15m)+ATR 로 모멘텀·구조 종합. 데이터 부족(n_factors=0) → None → runner 폴백(보수).
                            _ptd_conv = None
                            try:
                                from trade.manage.manage_conviction import conviction_from_candles as _cfc
                                _cv = _cfc(candles=_ptt_candles, atr=_ptt_atr, is_long=is_long)
                                if _cv.n_factors > 0:
                                    _ptd_conv = _cv.delta
                            except Exception:  # noqa: BLE001 — conviction 실패=None(runner 폴백)
                                _ptd_conv = None
                            # slice3: 소프트prior 팔레트 정규화(record-only 저널 — forward IC 측정, 결정 미소비)
                            _ptd_palette: dict = {}
                            try:
                                from trade.manage.manage_conviction import palette_factors as _pf
                                _ptd_palette = _pf(
                                    palette_by_symbol.get(symbol) if palette_by_symbol else None)
                            except Exception:  # noqa: BLE001 — 팔레트 저널 실패는 defer 판정 무영향
                                _ptd_palette = {}
                            _ptd_dec = _ptd.evaluate_trail_defer(
                                trend_aligned=_ptd_aligned, favorable_r=_ptd_fav,
                                max_favorable_r=getattr(position, "max_favorable_r", None),
                                runner=_state_runner,        # conviction None 시 classify_state SSOT 폴백
                                conviction=_ptd_conv)        # 우선: 다인자 conviction(설계 §2-C)
                            _ptd_defer = _ptd_dec.would_defer
                            # 상태변화(defer 시작/해제)만 기록 — 매 틱 무조건 append 하던 no-op 홍수 차단
                            # (_wte/_wmr dedup 패턴 동일). 판정(_ptd_defer)은 아래 트레일 skip 에 그대로 소비.
                            _ptd_key = f"{symbol}|{side_str}|{position.entry_price}"
                            if self._ptd_last_defer.get(_ptd_key) != _ptd_defer:
                                if len(self._ptd_last_defer) > 2000:
                                    self._ptd_last_defer.clear()
                                self._ptd_last_defer[_ptd_key] = _ptd_defer
                                self._record_response(
                                    symbol, position, action="PRE_TP_TRAIL_DEFER",
                                    trigger=_ptd_dec.reason, mark=mark, keys=_resp_keys,
                                    old_sl=_old_ptt_sl, new_sl=position.stop_loss, executed=_ptd_defer,
                                    details={"would_defer": _ptd_dec.would_defer,
                                             "giveback_r": _ptd_dec.giveback_r,
                                             "favorable_r": _ptd_dec.favorable_r,
                                             "trend_aligned": _ptd_aligned,
                                             "conviction": _ptd_conv,
                                             "palette": _ptd_palette})
                    except Exception as _ptd_exc:  # noqa: BLE001 — defer 판정 실패=보수(defer 안 함=트레일 정상)
                        logger.debug("pre_tp_trail_defer skip %s: %s", symbol, _ptd_exc)
                    # 트레일 적용 — defer(RUNNER) 면 skip(러너 room). _freeze 면 skip(divergent tick).
                    # playbook TRAIL 강제 힌트(_playbook_force_trail) 시 defer 무시 → 이익 잠금 우선
                    if getattr(position, "_playbook_force_trail", False):
                        _ptd_defer = False
                    if not _ptd_defer and not _freeze and apply_pre_tp_profit_trail(position, mark, _ptt_atr, _ptt_candles):
                        _direction = "롱" if is_long else "숏"
                        actions.append(
                            f"📈 이익트레일(pre-TP): {symbol} {_direction} @ {mark:.4f}"
                            f" SL {(_old_ptt_sl or 0.0):.4f} → {position.stop_loss:.4f}"
                        )
                        self._record_response(
                            symbol, position, action="PRE_TP_TRAIL", trigger="favorable_r trail",
                            mark=mark, keys=_resp_keys, old_sl=_old_ptt_sl, new_sl=position.stop_loss)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("pre_tp_profit_trail failed %s: %s", symbol, exc)

                # ── 0d. IMP-359: Pre-TP MFE Giveback Capture (R9: observe 제거 → live) ──────
                # peak(max_favorable_r) 도달 후 되돌림 시 SL 을 locked-profit 으로 ratchet → 익절 확보.
                # pre_tp_trail(구조 스윙)이 저변동에서 못 챙기는 갭 보완(peak 대비 되돌린 비율 기준).
                # enabled(default ON)=no-retreat ratchet 실적용 / off=판정 NONE(rollback).
                # _freeze(divergent testnet mark)면 부정확 좌표라 skip(IMP-356/pre_tp 와 동일 정책).
                # ⚠️ R9(Codex S1) trail_defer 와 의도된 *계층* 보호(상호배타 아님): giveback 0.3~0.5R
                # 구간에서 trail_defer 는 ATR-트레일을 skip(러너 노이즈컷 방지)하지만 본 giveback 은
                # 이익 floor 를 lock(되돌림 0.3R=의미있음). 둘 다 no-retreat 보호방향(SL↑)이라 안전증가
                # (위험 아님) — ATR-노이즈컷은 피하되 profit floor 는 확보. Stage-2 cohort 로 결합효과 검증.
                if not _freeze:
                    try:
                        from trade.manage.pre_tp_giveback import evaluate_giveback
                        _gb_dec = evaluate_giveback(
                            position, mark, getattr(position, "max_favorable_r", None), _fav_r
                        )
                        if _gb_dec.action == "RATCHET":
                            from trade.manage.chandelier_stop import (
                                update_position_sl_ratchet,
                            )
                            _old_gb_sl = position.stop_loss
                            if update_position_sl_ratchet(position, _gb_dec.would_sl):
                                _direction = "롱" if is_long else "숏"
                                actions.append(
                                    f"🔒 Giveback 익절잠금: {symbol} {_direction} @ {mark:.4f}"
                                    f" SL {(_old_gb_sl or 0.0):.4f} → {position.stop_loss:.4f}"
                                )
                                self._record_response(
                                    symbol, position, action="PRE_TP_GIVEBACK",
                                    trigger=_gb_dec.reason, mark=mark, keys=_resp_keys,
                                    old_sl=_old_gb_sl, new_sl=position.stop_loss)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("pre_tp_giveback failed %s: %s", symbol, exc)

                # ── 1. SL 체크 (최우선) ──────────────────────────────────────────
                if position.stop_loss is not None:
                    sl_hit = _sl_hit_now  # 위(TIME_STOP 판정부)서 계산한 값 재사용(정합 — divergence 방지)
                    # H3 SL bounded defer(hybrid): divergent + testnet 만 SL hit(mainnet 미hit) + 단발
                    # → testnet 튐 의심으로 그 틱 보류. mainnet 도 hit(진짜)·consecutive≥confirm(지속)
                    # ·invalid(mainnet 비교불가)·time_stop_due 면 발화(손실 보호 우선). codex S1-1/S1-2.
                    _mn_sl = _mn_px is not None and (
                        (is_long and _mn_px <= position.stop_loss)
                        or (not is_long and _mn_px >= position.stop_loss)
                    )
                    _div_div = _div is not None and getattr(_div, "is_divergent", False)
                    _div_cons = getattr(_div, "consecutive", 0) if _div is not None else 0
                    if sl_hit and not time_stop_due and _div_div and not _mn_sl and _div_cons < _sl_confirm:
                        # codex S1-1: H3 defer 경험 표시 → 이후 발화 시 LLM exit defer 중첩 금지(bounded 보존)
                        position._h3_sl_deferred = True
                        logger.info(
                            "[hybrid] SL bounded defer %s (testnet hit, mainnet 미hit, cons=%d<%d)",
                            symbol, _div_cons, _sl_confirm,
                        )
                        continue
                    if sl_hit:
                        exit_reason = self._sl_exit_reason(position)
                        # H3 LLM exit defer 중첩 금지(codex S1-1/S1-2) — 다음 중 하나면 LLM defer skip:
                        #  ① bounded fire(divergent+confirm 도달) ② H3 defer 경험(_h3_sl_deferred flag,
                        #  이후 정상/invalid tick 전환 발화) ③ invalid(mainnet 비교불가)+testnet SL hit
                        #  →셋 다 "이미 H3 맥락 지연했거나 손실보호 즉시 발화"라 LLM 추가 defer 금지.
                        # 그 외(순수 정상 SL / mainnet 동시 hit)는 기존 LLM exit defer 유지.
                        _h3_bounded_fire = _div_div and not _mn_sl and _div_cons >= _sl_confirm
                        _h3_invalid_sl = (
                            _div is not None and not getattr(_div, "valid", True) and not _mn_sl
                        )
                        _skip_llm_defer = (
                            _h3_bounded_fire or _h3_invalid_sl
                            or getattr(position, "_h3_sl_deferred", False)
                        )
                        # IMP-306(Codex S1 2R): due 면 defer 는 상단(ratchet 前·"TIME_STOP")서 이미 판정 →
                        # 여기서 재호출 안 함(구동작 timing/metadata 동일). 청산 label 만 SL(정확 attribution).
                        if (not time_stop_due and not _skip_llm_defer and _llm_exit_should_defer(
                            symbol, exit_reason, position, mark,
                            unrealized_pnl_pct, hold_minutes,
                        )):
                            continue
                        if self._close_full(symbol, position, mark, exit_reason=exit_reason,
                                            exit_vol_state=_exit_vol_state):
                            direction = "롱" if is_long else "숏"
                            style_tag = f"[{position.trade_style.upper()}]"
                            actions.append(
                                f"🔴 SL 집행 {style_tag}: {symbol} {direction} @ {mark:.4f}"
                                f" (SL={position.stop_loss:.4f})"
                            )
                            self._record_response(
                                symbol, position, action="SL_HIT", trigger=str(exit_reason),
                                mark=mark, keys=_resp_keys)
                            if self._on_sl_hit is not None:
                                try:
                                    self._on_sl_hit(symbol, "long" if is_long else "short")
                                except Exception as exc:  # noqa: BLE001
                                    logger.warning("on_sl_hit callback failed %s: %s", symbol, exc)
                        continue

                # ── 1.5 동적 TP2 재앵커링 (IMP-301/B1) — SL 체크 後, TP2 체크 前 ──────
                # 강추세 지속 시 정적 TP2 cap 을 바깥으로 ratchet(winner 달리게). ratchet-only.
                # 실제 보호는 뒤의 Chandelier SL trail. flag OFF 면 no-op.
                # IMP-306: TIME_STOP due 면 재앵커 skip — 곧 전량청산할 포지션의 TP2 를 밀어
                # old-TP2 hit attribution 을 숨기지 않도록(due 면 TP2 hit 이 정확한 청산).
                if not time_stop_due and not _freeze:  # H2: divergent tick freeze(TP2 reanchor)
                    try:
                        from trade.manage.dynamic_tp_reanchor import apply_dynamic_tp2_reanchor
                        _re_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                        _re_trend = (trend_by_symbol or {}).get(symbol)
                        _re = apply_dynamic_tp2_reanchor(
                            position, mark, _re_atr,
                            trend=_re_trend, mode=getattr(self._settings, "mode", ""),
                        )
                        if _re.applied:
                            direction = "롱" if is_long else "숏"
                            actions.append(
                                f"🎯 TP2 재앵커 {symbol} {direction}: {_re.old_tp2:.4f} → {_re.new_tp2:.4f}"
                                f" ({_re.reason})"
                            )
                            self._record_response(
                                symbol, position, action="TP2_REANCHOR", trigger="strong trend",
                                mark=mark, keys=_resp_keys,
                                old_tp2=_re.old_tp2, new_tp2=_re.new_tp2,
                                details={"reason": _re.reason, "trend": _re_trend, "atr": _re_atr})
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("dynamic_tp2_reanchor failed %s: %s", symbol, exc)

                # ── 2. TP2 체크 (TP1 이미 도달한 경우) ──────────────────────────
                if position.tp1_hit and position.take_profit_2 is not None:
                    tp2_hit = (is_long and mark >= position.take_profit_2) or \
                              (not is_long and mark <= position.take_profit_2)
                    # H2: mainnet 도 TP2 도달했나(거짓익절 판정)
                    _mn_tp2 = _mn_px is not None and (
                        (is_long and _mn_px >= position.take_profit_2)
                        or (not is_long and _mn_px <= position.take_profit_2)
                    )
                    if tp2_hit and _freeze and not _mn_tp2:
                        # H2 거짓익절 차단: testnet TP2 도달이나 divergent + mainnet 미도달 → skip.
                        # codex S1-1: continue 금지(아래 TIME_STOP fallthrough). 다음 틱 재평가.
                        logger.info(
                            "[hybrid] TP2 skip %s divergent(testnet hit, mainnet 미도달) abs_bps=%.1f",
                            symbol, getattr(_div, "abs_bps", 0.0) or 0.0,
                        )
                    elif tp2_hit:
                        # IMP-306(Codex S1 2R): due 면 defer 는 상단서 이미 판정 → 재호출 안 함(PnL-neutral).
                        if not time_stop_due and _llm_exit_should_defer(
                            symbol, "TP2_HIT", position, mark,
                            unrealized_pnl_pct, hold_minutes,
                        ):
                            continue
                        if self._close_full(symbol, position, mark, exit_reason="TP2_HIT",
                                            exit_vol_state=_exit_vol_state):
                            direction = "롱" if is_long else "숏"
                            style_tag = f"[{position.trade_style.upper()}]"
                            actions.append(
                                f"✅ TP2 집행 {style_tag}: {symbol} {direction} @ {mark:.4f}"
                                f" (TP2={position.take_profit_2:.4f})"
                            )
                            self._record_response(
                                symbol, position, action="TP2_HIT", trigger="TP2",
                                mark=mark, keys=_resp_keys)
                        continue

                # ── 1.7 TIME_STOP 집행 (IMP-306) — SL·TP2(전량청산) 後, TP1(부분청산) 前 ──
                # 가격청산 미발화 + 보유초과 → 전량 TIME_STOP. TP1 부분청산보다 우선(전량종료 보존).
                # SL/TP2 가 실제 발화했으면 위에서 continue 되어 여기 안 옴(정확 attribution).
                # defer 판정은 상단(ratchet 前)서 이미 1회 완료 → 여기선 재호출 안 함(PnL-neutral).
                if time_stop_due:
                    # W2(2026-07-07 승자 조기컷 S1): 이익 중(favorable_r>0)·TP1 미도달 러너는 전량 시간컷이
                    # 러너 기회비용을 버린다(실측 TIME_STOP 126건 meanR +0.002=본전컷). → 전량청산 대신
                    # 부분익절(TP1 partial SSOT 비율 재사용) + SL→BE 후 기존 트레일(pre_tp_profit_trail·
                    # giveback·SL 블록)에 remainder 관리 이양(트레일 전환). 손실 중(favorable_r<=0)·플래그
                    # OFF 는 기존대로 전량 시간컷(거동 불변 — 손실측 방치 금지). 부분익절은 포지션당 1회
                    # (time_stop_partial_done — F1 로 broker save/load 영속, 재시작에도 1회 보장).
                    # F2(2-lens 수렴 2026-07-08, quant S2-1 보완): 게이트 하한 = **BE offset 의 R 환산**
                    # (= max(fee_offset, r_offset)/risk_dist). fav_r 이 이 값 미만이면 BE ratchet SL 이 현재가
                    # 너머 → 다음 틱 즉시 스톱아웃 = 2단계 전량컷인데 잔량이 SL 라벨로 오염 기록. r_offset(0.2R)만
                    # 쓰면 fee_offset 지배(타이트 스톱<0.5%) 구간을 못 막아 오염 잔존 → be_offset_r 로 완결.
                    # 그 구간은 기존 전량 TIME_STOP(정직 라벨) 유지 — 부분전환 편익은 fav_r > BE도달R 에서만.
                    try:
                        from trade.manage.breakeven_r import be_offset_r as _be_offset_r
                        _ts_partial_floor = _be_offset_r(position)
                        if not math.isfinite(_ts_partial_floor) or _ts_partial_floor <= 0:
                            # risk_dist 미상 등 → be_buffer_r(r_offset) 로 폴백(최소 0.2R 보장, 구 거동 하한).
                            from trade.manage.breakeven_r import be_buffer_r as _be_buffer_r
                            _ts_partial_floor = _be_buffer_r()
                    except Exception:  # noqa: BLE001 — 접근자 실패 시 보수(구 전량컷 측)
                        _ts_partial_floor = float("inf")
                    _ts_profit_runner = (
                        _timestop_profit_partial_enabled()
                        and _fav_r is not None and math.isfinite(_fav_r)
                        and _fav_r > _ts_partial_floor
                        and not position.tp1_hit
                    )
                    if _ts_profit_runner:
                        if not getattr(position, "time_stop_partial_done", False):  # F1: 정식 필드(영속)
                            # 부분 비율 = TP1 partial SSOT(scalp/swing_tp1_qty_pct) 재사용(settings 검증 0<pct<1).
                            _ts_ratio = (
                                self._settings.swing_tp1_qty_pct
                                if position.trade_style == TradeStyle.SWING
                                else self._settings.scalp_tp1_qty_pct
                            )
                            _ts_close_qty = position.quantity * _ts_ratio
                            _ts_old_sl = position.stop_loss
                            # SL→BE ratchet(재사용) — remainder 를 최소 본전에 lock(sub-trigger 이익이
                            # 원 SL 로 되돌아 손실 전환하는 것 차단). ratchet_breakeven_stop = 보호방향 only.
                            try:
                                from trade.manage.breakeven_r import ratchet_breakeven_stop
                                _ts_be_sl = ratchet_breakeven_stop(position)
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("time_stop partial breakeven precompute failed %s: %s", symbol, exc)
                                _ts_be_sl = position.entry_price
                            # be_stop_loss=None: mark_partial_tp1=False 라 broker 원자 BE 경로 미사용
                            # (tp1_hit 세팅 안 함 → pre_tp_profit_trail 이 remainder 를 계속 트레일).
                            # SL→BE 는 아래에서 monitor 가 직접 적용(TP1 OFF-path 미러).
                            if self._close_partial(
                                symbol, position, mark, _ts_close_qty,
                                exit_reason="TIME_STOP_PARTIAL",
                                exit_vol_state=_exit_vol_state,
                            ):
                                position.time_stop_partial_done = True  # F1: 영속 필드(broker save/load)
                                if _ts_be_sl is not None:
                                    if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
                                        position.set_stop_loss(_ts_be_sl)
                                    else:
                                        position.stop_loss = _ts_be_sl
                                # F1: fill-time persist 는 위 _close_partial *중*에 일어나 flag=False 로
                                # 스냅됨 → mutation(flag·BE SL) 직후 best-effort 재영속(다음 fill 전
                                # 재시작 시 유실→재-partial churn 차단). 실패는 fail-soft(매매 우선).
                                try:
                                    _ts_save = getattr(self._broker, "_save_positions_to_disk", None)
                                    if callable(_ts_save):
                                        _ts_save()
                                except Exception:  # noqa: BLE001
                                    pass
                                direction = "롱" if is_long else "숏"
                                style_tag = f"[{position.trade_style.upper()}]"
                                actions.append(
                                    f"⏰ TIME_STOP 부분익절+트레일 {style_tag}: {symbol} {direction} @ {mark:.4f}"
                                    f" ({int(_ts_ratio * 100)}% 익절, fav_r={_fav_r:.2f}R, 잔량 트레일)"
                                )
                                self._record_response(
                                    symbol, position, action="TIME_STOP_PARTIAL",
                                    trigger=f"이익 러너 시간초과 {hold_minutes}min ≥ {time_stop_max_hold}min",
                                    mark=mark, keys=_resp_keys,
                                    old_sl=_ts_old_sl, new_sl=position.stop_loss)
                        # 이익 러너(신규 부분익절이든 이미 완료든) → 전량 시간컷 안 함(트레일 관리).
                        continue
                    # 손실 중(favorable_r<=0) or 플래그 OFF → 기존 전량 시간컷(거동 불변).
                    if self._close_full(symbol, position, mark, exit_reason="TIME_STOP",
                                        exit_vol_state=_exit_vol_state):
                        direction = "롱" if is_long else "숏"
                        style_tag = f"[{position.trade_style.upper()}]"
                        actions.append(
                            f"⏰ TIME_STOP 집행 {style_tag}: {symbol} {direction} @ {mark:.4f}"
                            f" (보유 {hold_minutes}min ≥ {time_stop_max_hold}min)"
                        )
                        self._record_response(
                            symbol, position, action="TIME_STOP",
                            trigger=f"보유 {hold_minutes}min ≥ {time_stop_max_hold}min",
                            mark=mark, keys=_resp_keys)
                    continue

                # ── 3. TP1 체크 (스타일별 부분 청산 비율 적용) ──────────────────
                if not position.tp1_hit and position.take_profit_1 is not None:
                    tp1_hit = (is_long and mark >= position.take_profit_1) or \
                              (not is_long and mark <= position.take_profit_1)
                    _mn_tp1 = _mn_px is not None and (
                        (is_long and _mn_px >= position.take_profit_1)
                        or (not is_long and _mn_px <= position.take_profit_1)
                    )
                    if tp1_hit and _freeze and not _mn_tp1:
                        # H2 거짓익절 차단: testnet TP1 도달이나 divergent + mainnet 미도달 → skip(다음 틱 재평가).
                        # TP1 skip 이면 내부 부분청산·SL→BE 도 함께 안 함(codex: TP1 성공 후에만 BE ratchet).
                        logger.info(
                            "[hybrid] TP1 skip %s divergent(testnet hit, mainnet 미도달) abs_bps=%.1f",
                            symbol, getattr(_div, "abs_bps", 0.0) or 0.0,
                        )
                    elif tp1_hit:
                        if _llm_exit_should_defer(
                            symbol, "TP1_HIT", position, mark,
                            unrealized_pnl_pct, hold_minutes,
                        ):
                            continue
                        # TF_STYLE_SR_REDESIGN(2026-06-14): DAY 는 scalp 측 partial(lock-half 0.50)을
                        # 의도적으로 사용 — day 관리=TP1 절반확보 후 나머지는 swing-측 *넓은 트레일*로
                        # 추격(tp_policy/pre_tp_profit_trail 에서 day→swing trail). partial 과 trail 의
                        # 비대칭이 day 매매논리(빠른 절반확보 + 추세 러너 보존). swing 만 0.33 partial.
                        tp1_ratio = (
                            self._settings.swing_tp1_qty_pct
                            if position.trade_style == TradeStyle.SWING
                            else self._settings.scalp_tp1_qty_pct
                        )
                        # OWNER D2: playbook PARTIAL_TP — 레벨 모멘텀 fade 시 조기 부분익절 비율 상향
                        if getattr(position, "_playbook_partial_tp", False):
                            try:
                                tp1_ratio = min(0.55, max(float(tp1_ratio), 0.35))
                            except (TypeError, ValueError):
                                tp1_ratio = 0.35
                        # D6 slice2 (AB-0027): vol_state 로 partial pct 적응(panic 더 잠금/calm 덜).
                        # off/observe → 무변경. 라이브 partial 경로(여기)에만 적용 — standalone
                        # apply_partial_tp1 은 미사용(double-scale 방지). 현재 vol_state.
                        try:
                            from trade.manage.partial_exit import apply_vol_state_to_partial_pct
                            _pvs = (vol_state_by_symbol.get(symbol)
                                    if vol_state_by_symbol is not None else None)
                            tp1_ratio = apply_vol_state_to_partial_pct(tp1_ratio, _pvs)
                        except Exception:  # noqa: BLE001 — 실패 시 무변경
                            pass
                        # winner-timing 결정3/17(2026-07-14): conviction 으로 partial pct 적응(러너=덜 익절
                        # /약화=더 익절). 단일 경로·항상 적용(env 토글 없음, conviction None=데이터부재 분기만).
                        # 다인자 conviction SSOT(conviction_from_candles) 재사용 — time-stop 블록 동형 입력.
                        try:
                            from trade.manage.partial_exit import apply_conviction_to_partial_pct
                            from trade.manage.manage_conviction import conviction_from_candles as _cfc_p
                            _p_cds = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                            _p_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                            _p_cv = _cfc_p(candles=_p_cds, atr=_p_atr, is_long=is_long)
                            if _p_cv.n_factors > 0:
                                tp1_ratio = apply_conviction_to_partial_pct(tp1_ratio, _p_cv.delta)
                        except Exception:  # noqa: BLE001 — 실패 시 무변경(vol_state 값 유지)
                            pass
                        # Codex S1(D6): 라이브 partial pct 안전 가드 — settings(scalp/swing_tp1_qty_pct)
                        # 가 미검증이라 오설정(NaN/≤0/≥1.0) 시 NaN qty·전량청산 가능. **partial 은 본질상
                        # runner 를 남겨야** 하므로 ≥1.0 → 0.99(TP2 runner 보존 불변식). 정상 0.50/0.33 무영향.
                        if not (math.isfinite(tp1_ratio) and tp1_ratio > 0):
                            tp1_ratio = 0.30   # NaN/≤0 → 기본값
                        elif tp1_ratio >= 1.0:
                            tp1_ratio = 0.99   # 전량청산 masquerade 차단 — 최소 1% runner 보존
                        close_qty = position.quantity * tp1_ratio
                        old_sl = position.stop_loss
                        tp1_val = position.take_profit_1
                        tp2_val = position.take_profit_2
                        # IMP-367 (Codex S1-A): SL→BE 타깃을 partial 前에 계산해 broker 에 전달한다.
                        # ratchet_breakeven_stop 은 quantity-독립 + 이 시점 position.stop_loss(미변경)
                        # 기준 → partial 前후 동일 값. **값만** 계산하고 여기선 적용하지 않는다(체결
                        # 실패 시 SL 조기 타이트닝 방지). broker 가 체결 성공 시 lock 안에서 qty/flag
                        # 와 함께 원자 적용·영속 → crash 후 'tp1_hit=True + old SL' 유실 차단.
                        try:
                            from trade.manage.breakeven_r import ratchet_breakeven_stop
                            _be_sl = ratchet_breakeven_stop(position)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("tp1 breakeven ratchet precompute failed %s: %s", symbol, exc)
                            _be_sl = position.entry_price
                        if self._close_partial(
                            symbol, position, mark, close_qty,
                            exit_reason="TP1_HIT", mark_partial_tp1=True,  # IMP-367 원자 영속
                            be_stop_loss=_be_sl,
                            exit_vol_state=_exit_vol_state,
                        ):
                            position.tp1_hit = True
                            position.partial_tp1_done = True  # SSOT flag (cranky-wilbur Phase A)
                            if _be_sl is not None:
                                # IMP-367 ON: broker 가 이미 원자 적용 → 여기선 idempotent 재적용.
                                # OFF: broker 미적용 → 여기서 적용(legacy 경로 primary).
                                # IMP-SLLOCK: ratchet_breakeven_stop 의 max/min 은 stale read 기준 →
                                # 늦은 write 를 락 하 재검(set_stop_loss). OFF 시 기존 직접 write.
                                if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
                                    position.set_stop_loss(_be_sl)
                                else:
                                    position.stop_loss = _be_sl  # fee-aware BE + no-retreat ratchet
                            direction = "롱" if is_long else "숏"
                            style_tag = f"[{position.trade_style.upper()}]"
                            pct_str = f"{int(tp1_ratio * 100)}%"
                            actions.append(
                                f"✅ TP1 집행 {style_tag} ({pct_str} + SL→BE): "
                                f"{symbol} {direction} @ {mark:.4f}"
                                f" (TP1={tp1_val:.4f})"
                            )
                            self._record_response(
                                symbol, position, action="TP1_HIT", trigger="TP1 → SL BE",
                                mark=mark, keys=_resp_keys, old_sl=old_sl, new_sl=position.stop_loss)
                            if self._notifier is not None:
                                try:
                                    _old_sl_text = (
                                        f"{old_sl:.4f}" if old_sl is not None else "None"
                                    )
                                    _new_sl_text = (
                                        f"{position.stop_loss:.4f}"
                                        if position.stop_loss is not None else "None"
                                    )
                                    update = PositionUpdate(
                                        symbol=symbol,
                                        side=side_str,
                                        update_type="tp1_hit",
                                        old_sl=old_sl,
                                        new_sl=position.stop_loss,
                                        old_tp1=tp1_val,
                                        new_tp1=tp1_val,
                                        old_tp2=tp2_val,
                                        new_tp2=tp2_val,
                                        entry_price=position.entry_price,
                                        current_price=mark,
                                        unrealized_pnl_pct=unrealized_pnl_pct,
                                        hold_minutes=hold_minutes,
                                        reason_title="TP1 도달 → SL 손익분기점 이동",
                                        reason_details=[
                                            f"TP1({tp1_val:.2f}) 터치 — {pct_str} 부분 익절 완료",
                                            f"SL {_old_sl_text} → {_new_sl_text}",
                                            f"잔여 {100 - int(tp1_ratio * 100)}%로 TP2 추격 중",
                                        ],
                                    )
                                    self._notifier.send_position_update(update)
                                except Exception as exc:  # noqa: BLE001
                                    logger.warning("send_position_update(tp1_hit) failed: %s", exc)
                        continue

                # ── 4. 단타→스윙 승격 체크 (SL/TP 미도달 구간에서만) ────────────
                _sym_trend = (trend_by_symbol or {}).get(symbol)
                # §8 결정20(2026-07-14): 다인자 conviction 추가 게이트(약추세 호라이즌 확장 차단, winner-timing).
                #   conviction_from_candles SSOT(pyramiding/tp_downward 동형). 부족→None→기존 게이트만(하위호환).
                _promo_conv = None
                if not _freeze:
                    try:
                        from trade.manage.manage_conviction import conviction_from_candles as _cfc_pr
                        _pr_cds = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                        _pr_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                        _pr_cv = _cfc_pr(candles=_pr_cds, atr=_pr_atr, is_long=is_long)
                        if _pr_cv.n_factors > 0:
                            _promo_conv = _pr_cv.delta
                    except Exception:  # noqa: BLE001 — conviction 실패=None(기존 게이트 폴백)
                        _promo_conv = None
                if not _freeze and style_mgr.check_promotion(position, mark, trend=_sym_trend, conviction=_promo_conv):  # H2: divergent tick freeze(promotion)
                    old_tp1 = position.take_profit_1
                    old_tp2 = position.take_profit_2
                    old_sl = position.stop_loss
                    # Codex S2: promote_to_swing 이 보류(invalid mark/loss-side basis 부재)하면
                    # False → 승격 알림/로그/저널을 남기지 않는다(action↔state 정합). 성공 시에만 기록.
                    # S4-b: 출발 style 을 promote 前에 캡처(DAY 도 승격 대상 — 로그 SCALP 고정 오기 방지).
                    _from_style = coerce_to_valid_style(getattr(position, "trade_style", None)).upper()
                    if style_mgr.promote_to_swing(position, mark):
                        direction = "롱" if is_long else "숏"
                        actions.append(
                            f"⬆️ {_from_style}→SWING 승격: {symbol} {direction} @ {mark:.4f}"
                            f" | 새 SL={position.stop_loss:.4f}"
                            f" TP1={position.take_profit_1:.4f}"
                            f" TP2={position.take_profit_2:.4f}"
                        )
                        self._record_response(
                            symbol, position, action="STYLE_PROMOTED", trigger=f"{_from_style}→SWING",
                            mark=mark, keys=_resp_keys, old_sl=old_sl, new_sl=position.stop_loss)
                        if self._notifier is not None:
                            try:
                                update = PositionUpdate(
                                    symbol=symbol,
                                    side=side_str,
                                    update_type="style_promoted",
                                    old_sl=old_sl,
                                    new_sl=position.stop_loss,
                                    old_tp1=old_tp1,
                                    new_tp1=position.take_profit_1,
                                    old_tp2=old_tp2,
                                    new_tp2=position.take_profit_2,
                                    entry_price=position.entry_price,
                                    current_price=mark,
                                    unrealized_pnl_pct=unrealized_pnl_pct,
                                    hold_minutes=hold_minutes,
                                    reason_title=f"{_from_style} → 스윙 승격",
                                    reason_details=[
                                        f"수익 목표 확장: TP1 {old_tp1:.2f} → {position.take_profit_1:.2f}",
                                        f"TP2 {old_tp2:.2f} → {position.take_profit_2:.2f}",
                                    ],
                                )
                                self._notifier.send_position_update(update)
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("send_position_update(style_promoted) failed: %s", exc)
                        # 승격 직후 추매는 다음 check_and_act에서 판단 (동일 루프에서 금지)
                        continue

                # ── 5. 불타기(pyramiding) — 대표님 4조건(수익중+추세건강+뉴스악재차단+살짝꺾였다반등) ──
                # SSOT=evaluate_addon(구 %-profit 트리거 폐기=이원화 제거). rebound=주 트리거,
                # trend/news=게이트. evaluate_addon 이 R·persona·SL-raise·total cap 결정.
                try:
                    from trade.manage.pyramiding_engine import (
                        is_addon_enabled, evaluate_addon, is_rebound_confirmed,
                    )
                    addon_enabled = is_addon_enabled()
                except Exception:  # noqa: BLE001
                    addon_enabled = False
                _addon = None
                if addon_enabled and not _freeze:  # H2: divergent tick freeze(pyramid)
                    _pyr_candles = candles_by_symbol.get(symbol) if candles_by_symbol is not None else None
                    _pyr_trend = (trend_by_symbol or {}).get(symbol)  # "bullish"/"bearish"/None
                    _trend_aligned = None
                    if _pyr_trend in ("bullish", "bearish"):
                        _trend_aligned = (_pyr_trend == "bullish") if is_long else (_pyr_trend == "bearish")
                    # 뉴스=악재면 차단만(대표님 2026-07-08): daily_bias 역방향/STAND_DOWN → adverse veto.
                    _news_adverse = False
                    if news_verdict:
                        _nv = str(news_verdict).upper()
                        _news_adverse = (_nv == "STAND_DOWN"
                                         or (is_long and _nv == "SHORT_FAVORED")
                                         or ((not is_long) and _nv == "LONG_FAVORED"))
                    # slice3: 불타기도 다인자 conviction 게이트(진짜 추세에만 add — 위험 감소). 부족→None→skip.
                    _pyr_conv = None
                    try:
                        from trade.manage.manage_conviction import conviction_from_candles as _cfc3
                        _pyr_atr = atr_by_symbol.get(symbol) if atr_by_symbol is not None else None
                        _pcv = _cfc3(candles=_pyr_candles, atr=_pyr_atr, is_long=is_long)
                        if _pcv.n_factors > 0:
                            _pyr_conv = _pcv.delta
                    except Exception:  # noqa: BLE001 — conviction 실패=None(조야한 trend_aligned 폴백)
                        _pyr_conv = None
                    _rebound_ok = is_rebound_confirmed(position, mark, _pyr_candles)
                    # OWNER D3: playbook 조건부 불타기 arm(전방 장애물+추세+비소진)
                    # → rebound 미확인이면 skip(면제)으로 완화. R·persona·news·risk 게이트는 유지.
                    if bool(getattr(position, "_playbook_pyramid_arm", False)):
                        if _trend_aligned is None:
                            _trend_aligned = True
                        if _rebound_ok is False:
                            _rebound_ok = None
                    _addon = evaluate_addon(
                        position, mark, signal_side=side_str.lower(), enabled=True,
                        trend_aligned=_trend_aligned, news_adverse=_news_adverse,
                        rebound_confirmed=_rebound_ok,
                        conviction=_pyr_conv,
                    )
                should_pyramid = bool(_addon and _addon.should_add)
                pyramid_qty = _addon.qty if should_pyramid else 0.0
                if should_pyramid:
                    allowed, pyramid_qty, reason = self._pyramid_policy_qty(symbol, position, pyramid_qty)
                    if not allowed:
                        logger.info("pyramid_add policy blocked %s: %s", symbol, reason)
                        continue
                    added = self._pyramid_add(symbol, position, mark, pyramid_qty)
                    if added:
                        position.pyramid_legs += 1
                        # SL-raise(evaluate_addon: 직전 평단으로 상향, no-retreat 락) — 구 %-profit 트리거엔
                        # 없던 안전(researcher latent_coupling 봉합). 추매 후 평단 이동분 반영.
                        if _addon is not None and _addon.new_stop_loss is not None:
                            from trade.manage.chandelier_stop import update_position_sl_ratchet
                            update_position_sl_ratchet(position, _addon.new_stop_loss)
                        # ⭐ Grok 모델-독립 검수 S1(2026-07-09): pyramid_legs 증가·SL-raise 를 재영속
                        # (scan IMP-353 대칭). 누락 시 재시작 전 disk=legs undercount+SL unraised → 재기동 후
                        # 과다 추매 허용·profit-lock 유실. Claude 2-lens 가 놓친 지점(교차검증 성과).
                        _pyr_save = getattr(self._broker, "_save_positions_to_disk", None)
                        if callable(_pyr_save):
                            try:
                                _pyr_save()
                            except Exception as _pyr_save_exc:  # noqa: BLE001 — persist 실패는 경고(추매 자체는 성립)
                                logger.warning("PYRAMID_ADD SSOT persist failed %s: %s", symbol, _pyr_save_exc)
                        direction = "롱" if is_long else "숏"
                        actions.append(
                            f"🔺 추매(불타기) {position.pyramid_legs}차: "
                            f"{symbol} {direction} @ {mark:.4f}"
                            f" qty={pyramid_qty:.6f}"
                        )
                        self._record_response(
                            symbol, position, action="PYRAMID_ADD",
                            trigger=f"{position.pyramid_legs}차 추매", mark=mark, keys=_resp_keys)
                        if self._notifier is not None:
                            try:
                                update = PositionUpdate(
                                    symbol=symbol,
                                    side=side_str,
                                    update_type="pyramid_add",
                                    old_sl=position.stop_loss,
                                    new_sl=position.stop_loss,
                                    old_tp1=position.take_profit_1,
                                    new_tp1=position.take_profit_1,
                                    old_tp2=position.take_profit_2,
                                    new_tp2=position.take_profit_2,
                                    entry_price=position.entry_price,
                                    current_price=mark,
                                    unrealized_pnl_pct=unrealized_pnl_pct,
                                    hold_minutes=hold_minutes,
                                    reason_title=f"피라미드 {position.pyramid_legs}차 추가 진입",
                                    reason_details=[
                                        f"추가 수량: {pyramid_qty:.6f}",
                                        f"현재가: {mark:.2f}",
                                    ],
                                )
                                self._notifier.send_position_update(update)
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("send_position_update(pyramid_add) failed: %s", exc)

                # ── 6. Chandelier 트레일링 SL ratchet (Le Beau 1990) ─────────────
                # tp1_hit 후에만 활성 — TP1 도달 전에는 entry SL 그대로 유지.
                # ATR 데이터 없으면 no-op (테스트/단순 paper 환경 안전).
                # ⭐ 2026-05-23 cranky-wilbur Phase A
                if _chand.is_enabled() and position.tp1_hit and atr_by_symbol is not None and not _freeze:  # H2: divergent tick freeze(Chandelier)
                    _atr = atr_by_symbol.get(symbol)
                    if _atr is not None and _atr > 0:
                        _old_sl = position.stop_loss
                        _vs = (vol_state_by_symbol.get(symbol)
                               if vol_state_by_symbol is not None else None)  # D6: 현재 vol_state
                        _chand_candles = (candles_by_symbol.get(symbol)
                                          if candles_by_symbol is not None else None)  # A→A' ER 동적 mult
                        _ratcheted = _chand.apply_chandelier_trailing(
                            position, mark, _atr, vol_state=_vs, candles=_chand_candles,
                        )
                        if _ratcheted and position.stop_loss is not None:
                            direction = "롱" if is_long else "숏"
                            actions.append(
                                f"🔧 Chandelier ratchet: {symbol} {direction} "
                                f"SL {_old_sl:.4f} → {position.stop_loss:.4f} "
                                f"(ER-동적 trail)"  # A→A': mult 는 ER 추세강도 동적 — 정적 배수 표기 제거(2026-07-08)
                            )
                            self._record_response(
                                symbol, position, action="CHANDELIER", trigger="ATR trail",
                                mark=mark, keys=_resp_keys, old_sl=_old_sl, new_sl=position.stop_loss,
                                details={"vol_state": _vs} if _vs else None)  # D6: cohort 연결
            except Exception as exc:  # noqa: BLE001 — per-position 격리(S1): 한 포지션 관리
                # 결함(코드버그·계약 드리프트 등)이 같은 틱의 다른 포지션 SL/TP/TIME_STOP/trail
                # 집행을 막지 않게 그 포지션만 skip. exit fail-direction 안전: 예외 시 그 틱만
                # 건너뛰고(다음 틱 재시도) 포지션을 가두지 않는다(should_block_exit 도 read 실패
                # 시 False=anti-trapping). 코드버그 표면화 위해 critical+exc_info.
                logger.critical(
                    "position management failed %s — isolating(skip this tick): %s",
                    symbol, exc, exc_info=True,
                )
                continue

        # W5-S6b #2: 재기동 후 미해소 pending(이전 프로세스가 수집~회계 사이 크래시) 재회계.
        # 이번 틱 신규 수집분(아래)보다 먼저 — 시간순 보존 + dedup(seen-set)이 신규분과 교차 검증.
        self._replay_pending_ghost_accounting(mark_prices)

        # QA(2026-06-07 Codex S1/S2): ghost-drop 회계 — SL/TP 관리 루프 이후 일괄 실행(위 수집).
        # userTrades REST 가 다른 포지션 SL/TP 평가를 지연시키지 않게 루프 밖. 각 회계는 내부에서
        # try/except 로 격리 — 한 건 실패가 나머지/리턴을 막지 않는다.
        # W5-S6b #2: 회계 완료(True) 시 pending 해소 마킹 — 실패(False)는 미해소로 남겨 재기동 재회계.
        for _ghost, _ghost_pos, _detected_ms, _pending_id in _ghost_accounting:
            _acct_ok = self._account_external_close(_ghost, _ghost_pos, mark_prices, _detected_ms)
            if _acct_ok and _pending_id is not None:
                self._mark_ghost_pending_resolved(_pending_id)

        return actions

    def _record_response(
        self, symbol, position, *, action: str, trigger: str = "", mark=None,
        keys=None, old_sl=None, new_sl=None, old_tp2=None, new_tp2=None,
        executed: bool = True, details=None,
    ) -> None:
        """IMP-280 3c: 관리 액션(대응) 1건 → response_log (record-only·fail-soft·주문 무영향).

        IMP-301: old_tp2/new_tp2 전달 추가(TP2 재앵커링 기록용)."""
        try:
            from trade.learn.response_log import record_response
            is_long = (position.side == PositionSide.LONG)
            entry = float(getattr(position, "entry_price", 0.0) or 0.0)
            upnl = None
            if entry > 0 and mark:
                upnl = round(((mark - entry) if is_long else (entry - mark)) / entry * 100.0, 4)
            hold = None
            if getattr(position, "opened_at", None) is not None:
                hold = int((time.time() - position.opened_at.timestamp()) / 60)
            k = keys or {}
            record_response(
                source="static", symbol=symbol, side="LONG" if is_long else "SHORT",
                signal_engine=getattr(position, "signal_engine", "") or "",
                action=action, trigger=trigger,
                pair_id=k.get("pair_id"), decision_id=k.get("decision_id"),
                old_sl=old_sl, new_sl=new_sl, old_tp2=old_tp2, new_tp2=new_tp2,
                price=mark, entry_price=entry or None,
                upnl_pct=upnl, hold_min=hold, executed=executed, details=details,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[response_log] record failed %s: %s", action, exc)

    # ── 주문 실행 헬퍼 ───────────────────────────────────────────────────────

    def _close_full(
        self,
        symbol: str,
        position,
        mark: float,
        exit_reason: str = "FULL_CLOSE",
        exit_vol_state: str | None = None,  # AB-0027 D6: 청산시점 vol_state(관측 패스스루)
        protective_sl: bool = False,        # F3: ALL_BLOCK 보호 SL 경로만 True → risk_engine 면제 표식
    ) -> bool:
        try:
            close_side = OrderSide.SELL if position.side == PositionSide.LONG else OrderSide.BUY
            req = OrderRequest(
                symbol=symbol,
                side=close_side,
                quantity=position.quantity,
                leverage=position.leverage,
                reduce_only=True,
                protective_sl_exit=bool(protective_sl),
                # IMP-222: exit 주문에도 attribution 전파 → 주문 로그 per-engine 분해 가능.
                signal_engine=getattr(position, "signal_engine", "") or "",
                trade_style=coerce_to_valid_style(getattr(position, "trade_style", None)),
            )
            result = submit_order_with_risk_gate(
                self._broker,
                self._risk_engine,
                req,
                mark,
            )
            ok = order_has_fill(result)
            if not ok:
                logger.warning("close_full blocked/rejected %s: %s", symbol, result.reason)
            if ok and self._risk_engine is not None and result.fill is not None and result.fill.realized_pnl != 0.0:
                self._risk_engine.record_trade_result(result.fill.realized_pnl)
            # IMP-064a: trade_logger exit 후크 (full close).
            if ok and self._trade_logger is not None and result.fill is not None:
                self._log_exit(symbol, position, result.fill, trigger_price=mark, exit_reason=exit_reason,
                               exit_vol_state=exit_vol_state)
            # QA(2026-06-07): 완전 청산 텔레그램 알림 — _close_full 은 그동안 notify 누락이라 SL/TP2/
            # TIME_STOP 청산이 사용자에 침묵(TP1·BE-R·승격은 통보하는데 정작 '닫힘'만 침묵 = S1).
            # 실현손익·사유 통보. send 실패가 청산 회계/리턴을 막지 않게 try/except(기존 패턴 동일).
            if ok and self._notifier is not None and result.fill is not None:
                try:
                    _entry = float(getattr(position, "entry_price", 0.0) or 0.0)
                    _fill_px = float(getattr(result.fill, "price", mark) or mark)
                    _is_long = position.side == PositionSide.LONG
                    _pnl_pct = (((_fill_px - _entry) if _is_long else (_entry - _fill_px)) / _entry * 100.0
                                if _entry > 0 else 0.0)
                    _hold = (int((time.time() - position.opened_at.timestamp()) / 60)
                             if getattr(position, "opened_at", None) is not None else 0)
                    # S5: 청산 시점 R-multiple(execution_r) + MFE peak 관리사실 첨부(표시 전용).
                    # compute_r_multiple = execution_r(초기 SL 기준 gross) — max_favorable_r 와 동일
                    # 좌표라 되돌림(giveback) 산술이 정합. 실 fill 가(_fill_px) 기준. 산출불가=None(렌더 생략).
                    from trade.manage.breakeven_r import compute_r_multiple as _s5_crm
                    _r_mult = _s5_crm(position, _fill_px)
                    _peak_r = getattr(position, "max_favorable_r", None)
                    self._notifier.send_position_update(PositionUpdate(
                        symbol=symbol, side="LONG" if _is_long else "SHORT", update_type="closed",
                        old_sl=position.stop_loss, new_sl=position.stop_loss,
                        old_tp1=position.take_profit_1, new_tp1=position.take_profit_1,
                        old_tp2=position.take_profit_2, new_tp2=position.take_profit_2,
                        entry_price=_entry, current_price=_fill_px,
                        unrealized_pnl_pct=_pnl_pct, hold_minutes=_hold,
                        reason_title=f"청산 ({exit_reason})", reason_details=[],
                        r_multiple=_r_mult, peak_r=_peak_r,
                    ))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("send_position_update(closed) failed: %s", exc)
            return ok
        except Exception as exc:  # noqa: BLE001
            logger.error("close_full failed %s: %s", symbol, exc)
            return False

    def _notify_external_close(self, symbol: str, position, mark_prices) -> None:
        """거래소 native(disaster_stop)·외부·수동 청산으로 ghost-drop 된 포지션을 사용자에게
        1회 통보한다 (QA 2026-06-07, Codex S2 갭 보강).

        disaster_stop 등 거래소에 걸린 native STOP 이 발동하면 봇의 _close_full 경로를
        거치지 않고 reconcile_runtime 의 ghost-drop 으로만 감지된다 → 그동안 '닫힘' 알림이
        누락됐다. 본 메서드는 *순수 알림*(실거래 무접촉)이며, 청산가/실현손익은 추정치
        (마지막 mark → native STOP(=SL) → entry 순 폴백)임을 메시지에 명시한다.

        notify 실패가 reconcile 회계/후속 청산 집행을 막지 않도록 전체 try/except 로 감싼다.
        position 이 None(스냅샷에 없음)이거나 notifier 미주입이면 조용히 skip.
        """
        if self._notifier is None or position is None:
            return
        try:
            is_long = getattr(position, "side", None) == PositionSide.LONG
            entry = float(getattr(position, "entry_price", 0.0) or 0.0)
            sl = getattr(position, "stop_loss", None)
            # 추정 청산가: 마지막 관측 mark > native STOP(=SL) > entry 순 폴백(공유 SSOT 헬퍼).
            # basis: 실제 사용한 기준을 메시지에 정직하게 표기(0-D 팩트 검수 — 폴백 시 'mark
            # 기준'으로 단언하지 않음). 회계(_account_external_close)와 동일 추정 청산가를 쓰도록
            # 공유한다(알림 문구·라벨은 byte-identical — 동작 보존 refactor).
            exit_px, basis = estimate_external_exit_price(symbol, position, mark_prices)
            pnl_pct = (
                ((exit_px - entry) if is_long else (entry - exit_px)) / entry * 100.0
                if entry > 0 else 0.0
            )
            opened_at = getattr(position, "opened_at", None)
            hold = (
                int((time.time() - opened_at.timestamp()) / 60)
                if opened_at is not None else 0
            )
            # S5: 추정 청산가(exit_px) 기준 R-multiple + MFE peak 첨부(표시 전용, 추정치 라벨 유지).
            from trade.manage.breakeven_r import compute_r_multiple as _s5_crm
            _r_mult = _s5_crm(position, exit_px)
            _peak_r = getattr(position, "max_favorable_r", None)
            self._notifier.send_position_update(PositionUpdate(
                symbol=symbol, side="LONG" if is_long else "SHORT", update_type="closed",
                old_sl=sl, new_sl=sl,
                old_tp1=getattr(position, "take_profit_1", None),
                new_tp1=getattr(position, "take_profit_1", None),
                old_tp2=getattr(position, "take_profit_2", None),
                new_tp2=getattr(position, "take_profit_2", None),
                entry_price=entry, current_price=exit_px,
                unrealized_pnl_pct=pnl_pct, hold_minutes=hold,
                r_multiple=_r_mult, peak_r=_peak_r,
                reason_title="청산 (거래소 직접청산)",
                reason_details=[
                    "봇 청산경로(_close_full) 미경유 — 거래소 native STOP(disaster_stop)/"
                    "외부·수동 청산을 reconcile 이 감지",
                    f"청산가·실현손익은 추정치({basis} 기준)",
                ],
                pnl_is_estimate=True,
            ))
        except Exception as exc:  # noqa: BLE001
            logger.warning("send_position_update(external_close) failed %s: %s", symbol, exc)

    @staticmethod
    def _external_close_start_ms(opened_at) -> Optional[int]:
        """userTrades startTime(ms) — 포지션 진입 직전부터 조회(잔량 청산-측 체결 포함).

        opened_at 미상(adopted orphan 등)이면 None → 거래소가 최근 체결(limit)을 반환. 진입가
        직전 1s 마진으로 시각 라운딩/클럭드리프트에 의한 첫 체결 누락을 방지한다.
        """
        if opened_at is None:
            return None
        try:
            return max(0, int(opened_at.timestamp() * 1000) - 1000)
        except (AttributeError, TypeError, ValueError):
            return None

    # ── W5-S6b #2: ghost-drop 회계 crash-window 봉합 (pending 디스크 영속 + 재기동 재회계) ──

    def _persist_ghost_pending(self, symbol: str, position, detected_ms: Optional[int]) -> Optional[str]:
        """ghost 탐지 시점 pending 회계 레코드 append(fail-soft). 반환 = pending_id(실패 None).

        영속 실패해도 인메모리 회계(기존 거동)는 그대로 진행 — 봉합은 순수 가산(안전 방향:
        영속 실패 = 구 거동으로 degrade, 회계 자체는 불변)."""
        if position is None:
            return None
        try:
            snap = _serialize_ghost_position(position)
            if snap is None:
                return None  # entry/qty 무효 — 회계도 skip 하는 케이스(영속 무의미)
            pid = f"{symbol}|{detected_ms}|{uuid.uuid4().hex[:8]}"
            rec = {
                "kind": "pending", "id": pid, "symbol": symbol,
                "detected_ms": detected_ms, "position": snap,
            }
            path = _GHOST_ACCT_PENDING_JOURNAL
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._ghost_pending_own_ids.add(pid)  # replay 이중 소비 차단(이 프로세스 소유분)
            return pid
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ghost_drop_acct] pending persist failed %s: %s", symbol, exc)
            return None

    @staticmethod
    def _append_ghost_accounted(dedup_key: str) -> None:
        """dedup 키 디스크 영속(fail-soft) — 2-lens S2 봉합(2026-07-12): in-memory seen-set 은
        재기동에 비영속이라 '회계 커밋→resolved 마커' 사이 크래시에서 replay 이중 카운팅.
        **부호 인지 순서**로 양방향 보수 보장: verified WIN(risk_realized>0)은 record **전**
        기록(at-most-once — 크래시 시 win 미반영 = daily_pnl 미완화), loss/추정(≤0)은 record
        **후** 기록(at-least-once — 크래시 시 loss 이중 = 킬 조기, 보수). 재기동 replay 는
        이 키들을 seen-set 에 시딩해 dedup."""
        try:
            path = _GHOST_ACCT_PENDING_JOURNAL
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"kind": "accounted", "key": dedup_key}) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ghost_drop_acct] accounted persist failed(%s): %s", dedup_key, exc)

    @staticmethod
    def _mark_ghost_pending_resolved(pending_id: str) -> None:
        """회계 완료 해소 마킹 append(fail-soft). 마킹 실패 = 재기동 시 재회계 시도로 남는데,
        재회계는 dedup(terminal_id/identity — accounted 키 디스크 시딩 포함)이 이중 카운팅을
        차단한다."""
        try:
            path = _GHOST_ACCT_PENDING_JOURNAL
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"kind": "resolved", "id": pending_id}) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ghost_drop_acct] pending resolve mark failed %s: %s", pending_id, exc)

    def _replay_pending_ghost_accounting(self, mark_prices) -> None:
        """재기동 후 미해소 pending 재회계 (프로세스당 1회 — 첫 check_and_act).

        이전 프로세스가 수집(pending append)~회계 완료(resolved append) 사이에 죽었으면 그
        회계(손실 카운팅 + 학습 기록)가 영구 유실되던 창을 봉합한다. 잔여 마이크로 창 =
        record_trade_result 성공 직후~resolved append 사이 크래시 → 재회계 이중 카운팅.
        방향 정직화(2-lens REFUTE 2026-07-12): **손실 케이스는 보수**(킬을 이르게 당김)지만
        **verified WIN(native TP 체결) 케이스는 daily_pnl 이중 가산 = 완화 방향**이 될 수 있다
        (in-memory dedup 이 재기동에 비영속). 창이 마이크로(µs급)·희귀 ghost 한정이라 수용 잔여
        — 완전 봉인 = terminal_id dedup 디스크 영속(risk_engine 멱등 키, 후속 판정).
        replay 시 mark 미가용 심볼은 추정 폴백이 SL→entry 로 내려가며 risk 반영은 어차피
        conservative_risk_pnl(≤0) — 안전 방향 유지. 파일은 replay 시 미해소만 남겨 원자 재작성
        (compaction — 무한 성장 방지)."""
        if self._ghost_pending_replayed:
            return
        self._ghost_pending_replayed = True
        try:
            path = _GHOST_ACCT_PENDING_JOURNAL
            if not path.exists():
                return
            pendings: Dict[str, dict] = {}
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    pid = rec.get("id")
                    if not pid:
                        continue
                    if rec.get("kind") == "pending":
                        pendings[pid] = rec
                    elif rec.get("kind") == "resolved":
                        pendings.pop(pid, None)
            # accounted 키 시딩(2-lens S2 봉합): kind 필터를 pid 요구 앞에 두지 않도록 별도 패스 —
            # accounted 레코드는 id 없이 key 만 갖는다. seen-set 시딩으로 replay 재회계가 dedup skip.
            accounted_keys: list[str] = []
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get("kind") == "accounted" and rec.get("key"):
                        accounted_keys.append(str(rec["key"]))
            self._externally_closed_seen.update(accounted_keys)
            # compaction: 미해소 pending + (pending 잔존 시) accounted 키만 남겨 원자 재작성 —
            # resolved 쌍 무한 누적 방지. pending 0 이면 accounted 도 소거(replay 불가 = 키 불요).
            tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
            with tmp.open("w", encoding="utf-8") as fh:
                for rec in pendings.values():
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                if pendings:
                    for key in accounted_keys[-500:]:
                        fh.write(json.dumps({"kind": "accounted", "key": key}) + "\n")
            os.replace(tmp, path)
            # 이 프로세스가 같은 틱에 방금 영속한 pending 은 replay 대상 아님(루프 끝 일괄
            # 회계가 소유 — replay 가 소비하면 같은 청산을 두 번 fetch/회계). 파일에는 유지.
            replayable = {
                pid: rec for pid, rec in pendings.items()
                if pid not in self._ghost_pending_own_ids
            }
            if not replayable:
                return
            logger.warning(
                "[ghost_drop_acct] 미해소 pending %d건 재회계 시도(crash-window replay)",
                len(replayable),
            )
            for pid, rec in replayable.items():
                pos = _rehydrate_ghost_position(rec.get("position"))
                symbol = rec.get("symbol")
                if pos is None or not symbol:
                    self._mark_ghost_pending_resolved(pid)  # 복원 불가 — 무한 재시도 방지 종결
                    continue
                if self._account_external_close(symbol, pos, mark_prices, rec.get("detected_ms")):
                    self._mark_ghost_pending_resolved(pid)
        except Exception as exc:  # noqa: BLE001 — replay 실패가 관리 루프를 막지 않는다
            logger.warning("[ghost_drop_acct] pending replay failed: %s", exc)

    def _account_external_close(
        self, symbol: str, position, mark_prices, detected_ms: Optional[int] = None,
    ) -> bool:
        """ghost-drop(외부/native 청산) 회계 반영 — risk_engine + trade_logger (QA 2026-06-07).

        반환(W5-S6b #2): True = 회계 종결(성공/정당 no-op: flag OFF·소비자 부재·entry/qty 무효·
        dedup skip — pending 해소 대상). False = 내부 예외(조회/기록 실패) — pending 미해소로
        남겨 재기동 시 재회계.

        거래소 native STOP(disaster_stop)·외부·수동 청산은 ``_close_full`` 을 안 거치고
        reconcile_runtime 의 ghost-drop 으로만 감지된다 → 그동안 (1) ``record_trade_result``
        미호출로 일손실/연속손실 킬스위치가 그 손실을 **누락 카운팅**(게이트 우회), (2)
        ``trade_logger`` exit 미기록으로 학습 귀속이 그 거래를 놓쳤다(Codex xhigh 안전감사 S1).

        실현손익 SSOT = userTrades(positionRisk 는 청산 후 stale 가능 —
        [[feedback_exchange_position_ssot]]). ``_notify_external_close`` 의 추정치(mark→SL→
        entry)를 risk_engine 에 박으면 손실한도가 부정확하므로, **잔량(qty)만큼 거래소 청산-측
        체결을 최근순으로** 채워 실제 실현손익을 산출한다(과거 TP1 부분익절은 _close_partial 이
        이미 record → 미접촉 = 이중카운트 회피). 조회 실패/모호 시에만 추정 폴백(보수적·명시 경고).

        detected_ms: ghost-drop 탐지시각(ms). userTrades 매칭 lookahead 바운드 — 이 시각(+skew
        grace) 이후 체결은 매칭에서 제외(탐지 후 발생한 무관 체결이 손익/streak 오염 차단, Codex
        S1). None 이면 미적용.

        비중첩: reconcile 가 per-symbol 루프보다 먼저 드롭 symbol 을 broker.positions 에서
        제거하므로 같은 틱에 _close_full 이 안 닿는다(check_and_act). flag OFF / 회계 소비자
        부재 시 no-op. 회계 실패가 청산 흐름을 막지 않게 전체 try/except.
        """
        if not is_ghost_drop_accounting_enabled() or position is None:
            return True
        if self._risk_engine is None and self._trade_logger is None:
            return True  # 회계 소비자 없음 → no-op
        try:
            is_long = getattr(position, "side", None) == PositionSide.LONG
            entry = float(getattr(position, "entry_price", 0.0) or 0.0)
            qty = float(getattr(position, "quantity", 0.0) or 0.0)
            if entry <= 0 or qty <= 0:
                logger.warning(
                    "[ghost_drop_acct] %s skip: entry/qty invalid (entry=%s qty=%s)",
                    symbol, entry, qty,
                )
                return True

            opened_at = getattr(position, "opened_at", None)
            sl = getattr(position, "stop_loss", None)
            mark = mark_prices.get(symbol) if mark_prices else None
            realized: Optional[float] = None
            commission = 0.0
            exit_px: Optional[float] = None
            matched_qty = qty
            trade_count = 0
            terminal_id = 0
            source = "estimate"
            fetch = getattr(self._broker, "fetch_user_trades", None)
            if callable(fetch):
                # C-S1 (Codex 안전감사 2026-06-07): end_ms = detected_ms + skew-grace 상한(최신순 매칭).
                # 최신순이 과거 TP1 보다 실 외부청산(최신)을 우선하므로 skew+TP1 케이스는 정상(strict
                # 우선 2단은 skew 시 과거 TP1 을 false-match → 폐기). grace 는 거래소 fill 타임스탬프가
                # 로컬 탐지시각보다 약간 뒤일 수 있는 clock-skew 만 흡수(기본 **2s** — 과거 10s 는
                # post-detection 무관 체결 오염창이 과대). grace 초과 skew → cover shortfall → 추정폴백(보수).
                # 잔존(S2, 봇 도달불가): detection 후 2s 내 同심볼 close-side 무관 realized 체결은 봇이
                # ghost-drop 후 flat 이라 새 round-trip(entry+close) 2s 내 생성 불가 → 수동거래 한정(testnet
                # 자동봇 범위 밖). 완전봉인은 userTrades 포지션경계(open-side gap) 재구성 = 후속.
                end_ms = None
                if detected_ms is not None:
                    try:
                        _grace = int(os.getenv("CRYPTO_GHOST_DROP_USERTRADES_GRACE_MS", "2000"))
                    except ValueError:
                        _grace = 2000
                    # Codex S2: max-clamp 10s — 운영자가 env 로 재확대해도 post-detection 오염창 상한 고정.
                    end_ms = detected_ms + min(max(0, _grace), 10000)
                trades = fetch(symbol, start_ms=self._external_close_start_ms(opened_at))
                if trades is not None:
                    acct = compute_external_close_pnl(
                        trades, is_long=is_long, target_qty=qty, end_ms=end_ms,
                    )
                    if acct is not None:
                        realized = acct.realized_pnl
                        commission = acct.commission
                        exit_px = acct.exit_price
                        matched_qty = acct.matched_qty
                        trade_count = acct.trade_count
                        terminal_id = acct.terminal_trade_id
                        source = "userTrades"

            verified = source == "userTrades"
            if realized is None:
                # 추정 폴백 — userTrades 미가용(브로커 미지원/조회 실패/커버 부족/모호) 한정.
                # trade_logger 표시용 청산가/실현손익은 mark→SL→entry 추정(EXTERNAL_CLOSE_ESTIMATE
                # 로 학습이 식별). risk_engine 반영값은 별도로 보수적(≤0, worst-of mark/SL/entry)
                # 으로 산출 — stale-favorable mark 가 실손실을 0/이익으로 은폐하는 게이트 우회 차단.
                exit_px, est_basis = estimate_external_exit_price(symbol, position, mark_prices)
                realized = ((exit_px - entry) if is_long else (entry - exit_px)) * qty
                logger.warning(
                    "[ghost_drop_acct] %s userTrades 미가용 → ESTIMATE exit=%.4f realized=%.4f "
                    "(basis=%s); risk 는 보수적(≤0) 반영", symbol, exit_px, realized, est_basis,
                )
            else:
                logger.info(
                    "[ghost_drop_acct] %s userTrades realized=%.4f exit=%.4f commission=%.6f "
                    "qty=%.8f trades=%d", symbol, realized, exit_px, commission,
                    matched_qty, trade_count,
                )

            # dedup — 같은 청산 identity 재회계 차단(드롭→재adopt→재드롭 race). userTrades 검증
            # 시 terminal trade id(심볼당 전역 유일)를 키로 써 동일 entry/qty 별개 청산이 섞이는
            # 충돌을 방지(Codex S2). 추정 폴백/ id 미상은 identity 키(잔여 충돌 위험 — opened_at
            # 미상 adopted 포지션 한정; 추정 폴백 자체가 희귀).
            if verified and terminal_id > 0:
                dedup_key = f"{symbol}|ut|{terminal_id}"
            else:
                opened_key = opened_at.isoformat() if opened_at is not None else "?"
                dedup_key = f"{symbol}|est|{opened_key}|{round(entry, 6)}|{round(qty, 8)}"
            if dedup_key in self._externally_closed_seen:
                logger.info(
                    "[ghost_drop_acct] %s dedup skip (already accounted: %s)", symbol, dedup_key,
                )
                return True

            # (1) risk_engine SSOT — 일손실/연속손실 카운팅(킬스위치 게이트). _close_full 규약과
            # 동일: realized==0(브레이크이븐)은 skip(연속손실 카운터 오염 방지). ⚠️ Codex 안전감사
            # S1: 검증 안 된 추정치는 risk 게이트에 **이익으로 반영 금지** + stale-favorable mark
            # 가 실손실을 은폐하지 못하게 worst-of(mark/SL/entry) 보수적 ≤0 으로 반영(손실게이트
            # 안전 방향). 검증(userTrades) 경로는 실현손익 그대로(이익도 정직 반영, streak reset OK).
            risk_realized = (
                realized if verified
                else conservative_risk_pnl(
                    is_long=is_long, entry=entry, stop_loss=sl, mark=mark, qty=qty,
                )
            )
            # 부호 인지 accounted 마커(2-lens S2 봉합): verified WIN(>0)은 side-effect **전**
            # 영속(at-most-once — 크래시 시 win 미반영 = daily_pnl 완화 방향 차단). loss/추정
            # (≤0)은 side-effect 후(아래) — 크래시 시 이중 loss = 킬 조기(보수). 양방향 안전측.
            if risk_realized > 0:
                self._append_ghost_accounted(dedup_key)
            _record_ok = True
            if self._risk_engine is not None and risk_realized != 0.0:
                try:
                    self._risk_engine.record_trade_result(risk_realized)
                except Exception as exc:  # noqa: BLE001
                    _record_ok = False
                    logger.warning(
                        "[ghost_drop_acct] record_trade_result failed %s: %s", symbol, exc,
                    )
            # W5 마감 deep-review #6: LOSS(≤0) record 실패 시 side-effect 미완료 상태로 bail →
            # accounted/resolved 미기록·False 반환으로 재기동 replay 가 (risk 회계 + trade_logger)
            # 전체를 재수행(at-least-once 보존 — 손실 영구 미카운팅=비보수 방향 차단). _log_exit 前
            # 반환이라 학습 close 이중기록도 없음. WIN 은 마커가 이미 side-effect 前이라 무관(at-most-once).
            if risk_realized <= 0 and not _record_ok:
                logger.warning(
                    "[ghost_drop_acct] %s LOSS record 실패 → 미해소 유지·replay 재시도(at-least-once)",
                    symbol,
                )
                return False

            # (2) trade_logger — 학습 귀속 + net-R 재구성 close 레코드. 합성 OrderFill 로
            # _close_full/_close_partial 과 동일 _log_exit 경로 재사용(DRY). fill.realized_pnl 은
            # _log_exit 가 읽지 않으나(규약: qty/price/fee 만) 정합성 위해 채워둔다.
            if self._trade_logger is not None and exit_px is not None:
                exit_reason = "EXTERNAL_CLOSE" if verified else "EXTERNAL_CLOSE_ESTIMATE"
                close_side = OrderSide.SELL if is_long else OrderSide.BUY
                fill = OrderFill(
                    symbol=symbol, side=close_side, quantity=matched_qty, price=exit_px,
                    fee=commission, slippage_bps=0.0,
                    timestamp=datetime.now(timezone.utc), realized_pnl=realized,
                )
                # C1 (ghost-close-lifo-mispair): 이 회계는 per-symbol 루프 이후로 지연되고
                # 심볼은 reconcile 시점에 이미 broker.positions 에서 빠져 있어, 그 사이 scan
                # 스레드가 같은 symbol·direction 신규 opener(O2)를 기록할 수 있다 → 무필터
                # LIFO 가 죽은 O1 대신 산 O2 에 오페어링. 청산된 포지션 opened_at(+120s slack:
                # opener 원장 ts=iso_now_kst() 가 position 생성보다 수초 늦게 찍히는 순서 흡수)
                # 를 KST ISO(ledger ts 동일 포맷)로 넘겨 페어링 후보를 O1 쪽으로 한정한다.
                # opened_at 미상(adopted orphan)/이상 타입이면 hint 미전달=기존 LIFO.
                pair_hint: Optional[str] = None
                if opened_at is not None:
                    try:
                        _oa = (
                            opened_at if opened_at.tzinfo is not None
                            else opened_at.replace(tzinfo=KST)  # naive=KST 간주(브로커 now_kst 관례)
                        )
                        pair_hint = (
                            _oa.astimezone(KST) + timedelta(seconds=120)
                        ).isoformat(timespec="seconds")
                    except (AttributeError, TypeError, ValueError):
                        pair_hint = None
                self._log_exit(
                    symbol, position, fill, trigger_price=exit_px, exit_reason=exit_reason,
                    pair_open_ts_max=pair_hint,
                )

            # loss/추정(≤0) accounted 마커 — record+_log_exit 완료 **후** 영속(at-least-once).
            if risk_realized <= 0:
                self._append_ghost_accounted(dedup_key)
            # bound (Codex S2): ghost-drop 은 희귀하나 장기 run 무한증가 방지 — cap 초과 시 clear
            # (best-effort dedup; history 소실은 희귀 재-account 위험뿐, 안전 불변식엔 무영향).
            if len(self._externally_closed_seen) >= 2000:
                self._externally_closed_seen.clear()
            self._externally_closed_seen.add(dedup_key)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ghost_drop_acct] external close accounting failed %s: %s", symbol, exc)
            return False  # W5-S6b #2: pending 미해소 유지 → 재기동 시 재회계

    def _close_partial(
        self,
        symbol: str,
        position,
        mark: float,
        qty: float,
        exit_reason: str = "PARTIAL_CLOSE",
        mark_partial_tp1: bool = False,
        be_stop_loss: float | None = None,
        exit_vol_state: str | None = None,  # AB-0027 D6: 청산시점 vol_state(관측 패스스루)
    ) -> bool:
        try:
            close_side = OrderSide.SELL if position.side == PositionSide.LONG else OrderSide.BUY
            req = OrderRequest(
                symbol=symbol,
                side=close_side,
                quantity=qty,
                leverage=position.leverage,
                reduce_only=True,
                # IMP-222: exit 주문에도 attribution 전파 → 주문 로그 per-engine 분해 가능.
                signal_engine=getattr(position, "signal_engine", "") or "",
                trade_style=coerce_to_valid_style(getattr(position, "trade_style", None)),
                # IMP-367: TP1 부분익절만 True → broker 가 lock 안에서 tp1_hit/partial_tp1_done
                # 를 디스크 save 前 세팅(원자 영속). 일반 PARTIAL_CLOSE 는 False(영향 없음).
                partial_tp1=mark_partial_tp1,
                # IMP-367 (S1-A): TP1 일 때만 SL→BE 타깃 동봉 → broker 가 qty/flag 와 함께
                # 원자 영속(crash 후 BE 유실 방지). 일반 partial 은 None.
                be_stop_loss=be_stop_loss,
            )
            result = submit_order_with_risk_gate(
                self._broker,
                self._risk_engine,
                req,
                mark,
            )
            ok = order_has_fill(result)
            if not ok:
                logger.warning("close_partial blocked/rejected %s: %s", symbol, result.reason)
            if ok and self._risk_engine is not None and result.fill is not None and result.fill.realized_pnl != 0.0:
                self._risk_engine.record_trade_result(result.fill.realized_pnl)
            # IMP-064a: trade_logger exit 후크 (partial close).
            if ok and self._trade_logger is not None and result.fill is not None:
                self._log_exit(
                    symbol,
                    position,
                    result.fill,
                    partial=True,
                    trigger_price=mark,
                    exit_reason=exit_reason,
                    exit_vol_state=exit_vol_state,
                )
            return ok
        except Exception as exc:  # noqa: BLE001
            logger.error("close_partial failed %s: %s", symbol, exc)
            return False

    def _log_exit(
        self,
        symbol,
        position,
        fill,
        partial: bool = False,
        trigger_price: float | None = None,
        exit_reason: str = "",
        exit_vol_state: str | None = None,
        pair_open_ts_max: str | None = None,
    ) -> None:
        """IMP-064a: exit 측 trade_logger 기록.

        pair_open_ts_max (C1): ghost 회계 경로 전용 — 청산된 포지션의 opened_at 기반
        페어링 상한(KST ISO). trade_logger 가 이 시각 이전 opener 로 LIFO 를 한정해
        지연 회계 사이 열린 신규 opener 오페어링을 차단. None=기존 거동.

        AB-0027 D6: exit_vol_state(청산시점 vol_state) 를 close 레코드에 전달 — D6 청산게이트
        enforce 방향 검증용 cohort 키(opener 의 entry-time vol_state 와 분리). 순수 관측 패스스루.

        signal=position.signal_engine 으로 저장하여 entry와 페어 매칭 시 동일
        engine_name 으로 집계 가능. 실패해도 거래 흐름 차단 X (warning만).
        """
        try:
            direction = "LONG" if position.side == PositionSide.LONG else "SHORT"
            # exit 측면: LONG 청산=SELL / SHORT 청산=BUY (trade_logger 규약)
            side_str = "SELL" if direction == "LONG" else "BUY"
            # 대시보드 청산내역 표시용 — live position 의 레버리지·최종 매매스타일
            # (scalp→swing 승격이 반영된 최종 값) 을 청산 레코드에 보존.
            _lev = getattr(position, "leverage", None)
            _style = getattr(getattr(position, "trade_style", None), "value", None)
            # M-E (2026-07-12): 진입 시점 스타일(승격 반영 안 됨) — close 레코드에 별도 스탬프해
            # 진입 SCALP≠보유 SWING 재귀속 데이터 축적(소비=Wave4 learn).
            _entry_style = getattr(getattr(position, "entry_trade_style", None), "value", None)
            # E5-잔여 (2026-07-12): 진입 시점 analysis_score — close 레코드에 스탬프해 calibrate 재측정
            # 데이터 축적(소비=Wave4). Position.entry_score 는 int(기본 0), 미보유 극단만 None.
            _entry_score = getattr(position, "entry_score", None)
            # IMP-326(#9): inline 중복 제거 → price_metrics SSOT(동일 산식·값 보존).
            from trade.execute.price_metrics import fill_vs_trigger_bps as _fvt_bps
            fill_vs_trigger_bps = _fvt_bps(getattr(fill, "price", None), trigger_price)
            self._trade_logger.log_trade(
                symbol=symbol,
                side=side_str,
                direction=direction,
                qty=fill.quantity,
                price=fill.price,
                trigger_price=trigger_price,
                fill_vs_trigger_bps=fill_vs_trigger_bps,
                signal=getattr(position, "signal_engine", "") or "unknown",
                mode=getattr(self._settings, "mode", "paper"),
                note="partial_close" if partial else "full_close",
                fee=getattr(fill, "fee", None),
                slippage_bps=getattr(fill, "slippage_bps", None),
                exit_reason=exit_reason or ("PARTIAL_CLOSE" if partial else "FULL_CLOSE"),
                exit_vol_state=exit_vol_state,  # AB-0027 D6: 청산시점 vol_state(close 레코드 전용)
                pair_open_ts_max=pair_open_ts_max,  # C1: ghost 경로만 non-None(오페어링 차단)
                leverage=_lev,
                trade_style=_style,
                entry_trade_style=_entry_style,  # M-E: 진입 태그(재귀속용)
                entry_score=_entry_score,  # E5-잔여: 진입 시점 score(calibrate 재측정용)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("trade_logger exit hook failed %s: %s", symbol, exc)

    def _pyramid_add(
        self, symbol: str, position, mark: float, qty: float
    ) -> bool:
        """추매: 같은 방향으로 reduce_only=False 신규 주문."""
        # IMP-284 ③-C Slice6: pending leg2(working maker 주문)가 있으면 추매 금지(fail-closed).
        # add-on 이 같은 symbol qty 를 늘리면 leg2 finalizer 가 over_expected FAIL_CLOSED 에 빠져
        # 영구 미귀속(Codex S1-2). lifecycle ON 일 때만 체크(OFF/empty registry → no-op).
        try:
            from trade.execute.pending_maker_lifecycle import (
                is_pending_maker_lifecycle_enabled,
            )
            if is_pending_maker_lifecycle_enabled():
                from trade.execute.maker_order_registry import (
                    get_maker_working_order_registry,
                )
                _reg = get_maker_working_order_registry()
                if _reg is not None and _reg.has_blocking_entry(symbol, fail_closed=True):
                    logger.info(
                        "pyramid_add blocked %s: pending maker/leg2 working order (fail-closed)",
                        symbol)
                    return False
        except Exception as _exc:  # noqa: BLE001 — registry 오류 → fail-closed(추매 skip)
            logger.warning("pyramid_add maker-guard error %s: %s (skip add-on)", symbol, _exc)
            return False

        allowed, qty, reason = self._pyramid_policy_qty(symbol, position, qty)
        if not allowed:
            logger.info("pyramid_add policy blocked %s: %s", symbol, reason)
            return False

        add_side = OrderSide.BUY if position.side == PositionSide.LONG else OrderSide.SELL
        req = OrderRequest(
            symbol=symbol,
            side=add_side,
            quantity=qty,
            leverage=position.leverage,
            reduce_only=False,
            stop_loss=position.stop_loss,
            take_profit=position.take_profit_1,
            take_profit_2=position.take_profit_2,
            # IMP-075 (12차 검수 L1): pyramid 도 동일 style/regime cell 사용
            signal_engine=getattr(position, "signal_engine", "") or "",
            trade_style=coerce_to_valid_style(getattr(position, "trade_style", None)),  # S4-b
            regime="neutral",  # position 에 regime 없음 — 추매 시점 default
        )
        try:
            result = submit_order_with_risk_gate(
                self._broker,
                self._risk_engine,
                req,
                mark,
            )
            if not order_has_fill(result):
                if order_is_pending_without_fill(result):
                    logger.info("pyramid_add pending without fill %s order_id=%s", symbol, result.order_id)
                    return False
                logger.warning("pyramid_add blocked/rejected %s: %s", symbol, result.reason)
                return False
            # IMP-120 (2026-05-26): pyramiding add-on fill 도 trade_logger 에
            # merge_addon_entry 로 기록 — scan add-on(bot.py:1979) 과 동일한
            # weighted avg + cumulative/addon fee accounting 보장. 결함 누적
            # 방지 (audit P1-5 해소).
            if (
                self._trade_logger is not None
	                and result.fill is not None
	            ):
                try:
                    direction = "LONG" if position.side == PositionSide.LONG else "SHORT"
                    self._trade_logger.merge_addon_entry(
                        symbol=symbol,
                        direction=direction,
                        added_qty=float(getattr(result.fill, "quantity", qty) or qty),
                        added_price=float(getattr(result.fill, "price", mark) or mark),
                        stop_loss=getattr(position, "stop_loss", None),
                        tp1=getattr(position, "take_profit_1", None),
                        tp2=getattr(position, "take_profit_2", None),
                        fee=getattr(result.fill, "fee", None),
                        slippage_bps=getattr(result.fill, "slippage_bps", None),
                    )
                except Exception as merge_exc:  # noqa: BLE001
                    logger.warning(
                        "[IMP-120] pyramid_add trade_logger merge failed %s: %s",
                        symbol, merge_exc,
                    )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("pyramid_add failed %s: %s", symbol, exc)
            return False

    def _pyramid_policy_qty(self, symbol: str, position, qty: float) -> Tuple[bool, float, str]:
        policy = resolve_tier_policy(symbol, _position_style(position), "neutral")
        if not policy.allows_action("ADD_PARTIAL"):
            return False, 0.0, policy.block_reason_for_action("ADD_PARTIAL")
        current_legs = int(getattr(position, "pyramid_legs", 0) or 0)
        if current_legs >= policy.max_pyramid_legs:
            return False, 0.0, f"tier_policy:{policy.tier}:max_pyramid_legs"

        base_qty = float(getattr(position, "initial_quantity", 0.0) or 0.0)
        if base_qty <= 0:
            base_qty = float(getattr(position, "quantity", 0.0) or 0.0)
        max_qty = base_qty * policy.max_addon_qty_ratio
        adjusted_qty = min(float(qty), max_qty)
        if adjusted_qty <= 0:
            return False, 0.0, f"tier_policy:{policy.tier}:addon_qty_nonpositive"
        if adjusted_qty < float(qty):
            logger.info(
                "pyramid_add qty capped %s tier=%s qty=%.8f->%.8f",
                symbol,
                policy.tier,
                float(qty),
                adjusted_qty,
            )
        return True, adjusted_qty, ""
