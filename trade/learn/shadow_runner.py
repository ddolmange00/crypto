"""IMP-098 — A/B Shadow Mode 인프라.

신규 preset 을 실거래 X 그림자 운영 → 기존 대비 expectancy 우위 검증 → 자동 승급.

1단계 (이번 라운드): 그림자 신호 기록 + 비교 도구 인프라.
2단계 (다음 라운드): bot.py 신호 처리 hook + 자동 승급 정책.

스키마 (jsonl, `data/shadow_trades.jsonl`):
    {ts, preset_name, symbol, side, score, grade, would_entry_price,
     would_exit_price?, would_pnl?, status: 'open'|'closed', closed_at?}
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from trade.observe.market_context.tier import classify_symbol_tier
from trade.infra.common.time_utils import KST
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.review.shadow_runner")


_SHADOW_PATH = Settings.shadow_trades_path  # 경로 SSOT (byte-id)
# 가드 기준(monkeypatch 불변) — 테스트가 _SHADOW_PATH 를 tmp 로 안 바꾸고 쓰면 prod 오염 적발.
_PROD_SHADOW_PATH = Settings.shadow_trades_path
# 데이터 sanity: 같은 심볼 entry↔mark 비율 상한(초과=심볼/데이터 미스매치 = horizon 불가능 배수).
_MAX_PRICE_RATIO = 5.0


def _guard_pytest_prod_write() -> None:
    """pytest 가 PROD shadow_trades.jsonl 에 쓰면 loud fail (mistake_ledger._guard_pytest_prod_write 패턴).

    근본: shadow 테스트가 _SHADOW_PATH 를 tmp 로 monkeypatch 안 하면 prod shadow 에 테스트 픽스처
    (entry=100/sl=95/tp=105 BTC blocked_opportunity)가 섞여 gate_ab 기회비용 cohort 를 폭파시켰다
    (would_net=(63747−100)/100×100≈63,747% outlier). 본 가드가 그 누수를 backstop 으로 차단한다.
    프로덕션 런타임(PYTEST_CURRENT_TEST 미설정)에선 no-op.
    """
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        same = _SHADOW_PATH.expanduser().resolve(strict=False) == _PROD_SHADOW_PATH.resolve(strict=False)
    except OSError:
        same = False
    if same:
        raise RuntimeError(
            "pytest attempted to write the PRODUCTION shadow_trades.jsonl; monkeypatch "
            "shadow_runner._SHADOW_PATH to tmp_path (tests must never touch the prod shadow ledger)."
        )


def _round_trip_cost_pct() -> float:
    """IMP-271: shadow net PnL 차감용 왕복 비용(%) = taker fee×2 + slippage 추정.

    근거(퀀트 검수 2026-05-31): shadow would_pnl_pct 는 gross 라 낙관 편향. 모든 cohort
    분석이 net 기준이어야 정확. 잡알트 taker 0.04%×2=0.08% + 얇은 호가 슬리피지 ~0.05%.
    env CRYPTO_SHADOW_ROUNDTRIP_COST_PCT 로 조정(default 0.13).
    """
    import os as _os
    raw = _os.getenv("CRYPTO_SHADOW_ROUNDTRIP_COST_PCT")
    if raw is None or raw.strip() == "":
        return 0.13
    try:
        v = float(raw)
        return v if v >= 0 else 0.13
    except (TypeError, ValueError):
        return 0.13


def _shadow_horizon_mode() -> bool:
    """IMP-278: shadow outcome 측정을 raw sl/tp 조기청산 대신 horizon 기반으로.

    근거(2026-05-31 토론): persona/stop_floor 는 실 체결 경로에만 적용되는데
    shadow 는 raw 신호 geometry(예 SL 0.084%)로 조기청산해 would_pnl 이 허구였다.
    ON(default): raw sl/tp 로 닫지 않고 horizon 까지 관찰하며 MFE/MAE + horizon 수익률
    (geometry 무관)을 기록 → 신호의 *방향성 edge* 를 충실히 측정. raw sl/tp 는
    touched_sl/touched_tp 플래그로만 참고.
    OFF (CRYPTO_SHADOW_HORIZON_MODE=0): 레거시 raw sl/tp 조기청산.
    """
    import os as _os
    return _os.getenv("CRYPTO_SHADOW_HORIZON_MODE", "1").strip().lower() not in ("0", "false", "no", "off")


def _now_iso() -> str:
    return iso_now_kst()


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt
    except (TypeError, ValueError):
        return None


def _read_all() -> list[dict]:
    if not _SHADOW_PATH.exists():
        return []
    out: list[dict] = []
    try:
        with _SHADOW_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[shadow_runner] read fail: %s", exc)
    return out


def _write_all(items: list[dict]) -> bool:
    # 원자적 쓰기(tmp + replace) — 전체 rewrite 중 실패해도 원본 ledger 보존(손상 차단, Codex S0).
    _guard_pytest_prod_write()   # 테스트가 prod shadow 오염 시 loud fail (root: gate_ab 폭파 차단)
    try:
        _SHADOW_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _SHADOW_PATH.with_suffix(_SHADOW_PATH.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for it in items:
                fh.write(json.dumps(it, ensure_ascii=False, default=str) + "\n")
        tmp.replace(_SHADOW_PATH)   # POSIX atomic — 실패 시 원본 그대로
        return True
    except OSError as exc:
        logger.warning("[shadow_runner] write fail: %s", exc)
        return False


def log_shadow_signal(
    preset_name: str,
    symbol: str,
    side: str,
    score: int,
    *,
    would_entry_price: float,
    grade: Optional[str] = None,
    source: str = "manual",
    shadow_kind: str = "preset_shadow",
    stop_loss: Optional[float] = None,
    take_profit_1: Optional[float] = None,
    take_profit_2: Optional[float] = None,
    horizon_min: int = 90,
    dedup_min: int = 0,
    entry_reason: str = "",
    gate_scope: str = "",
    engine_name: str = "",
    context_meta: Optional[dict[str, Any]] = None,
) -> str:
    """그림자 진입 신호 기록 (실제 발주 X)."""
    symbol_u = str(symbol or "").upper()
    side_l = str(side or "").lower()
    now = _parse_ts(_now_iso()) or datetime.now(KST)
    items = _read_all()

    if dedup_min > 0:
        for it in reversed(items):
            if it.get("status") != "open":
                continue
            if str(it.get("shadow_kind", "")) != str(shadow_kind):
                continue
            if str(it.get("preset_name", "")) != str(preset_name):
                continue
            if str(it.get("symbol", "")).upper() != symbol_u:
                continue
            if str(it.get("side", "")).lower() != side_l:
                continue
            if str(it.get("source", "")) != str(source):
                continue
            ts = _parse_ts(it.get("ts"))
            if ts is not None and (now - ts.astimezone(KST)).total_seconds() <= dedup_min * 60:
                return str(it.get("id"))

    item = {
        "id": uuid.uuid4().hex[:12],
        "ts": _now_iso(),
        "shadow_kind": shadow_kind,
        "preset_name": preset_name,
        "source": str(source or "manual"),
        "symbol": symbol_u,
        "side": side_l,
        "score": int(score),
        "grade": grade,
        "engine_name": str(engine_name or ""),
        "would_entry_price": float(would_entry_price),
        "stop_loss": float(stop_loss) if stop_loss is not None else None,
        "take_profit_1": float(take_profit_1) if take_profit_1 is not None else None,
        "take_profit_2": float(take_profit_2) if take_profit_2 is not None else None,
        "horizon_min": int(horizon_min),
        "entry_reason": str(entry_reason or ""),
        "gate_scope": str(gate_scope or ""),
        "context_meta": dict(context_meta or {}),
        "would_exit_price": None,
        "would_pnl": None,
        "would_pnl_pct": None,
        "status": "open",
        "closed_at": None,
        "close_reason": None,
    }
    items.append(item)
    _write_all(items)
    return item["id"]


def log_blocked_opportunity(
    *,
    symbol: str,
    side: str,
    score: int,
    would_entry_price: float,
    block_reason: str,
    source: str,
    grade: Optional[str] = None,
    tier: Optional[str] = None,
    preset_name: Optional[str] = None,
    stop_loss: Optional[float] = None,
    take_profit_1: Optional[float] = None,
    take_profit_2: Optional[float] = None,
    horizon_min: int = 90,
    dedup_min: int = 30,
    regime: Optional[str] = None,
) -> str:
    """Record a blocked signal as a shadow opportunity.

    The record never triggers an order. It is later closed by
    ``refresh_open_shadow_signals`` when TP/SL/horizon is reached.

    ``regime`` (IMP-270): regime_cell 라벨(up_trend/down_trend/up_chop/...)을 기록해
    차후 short_rvol_floor × regime 교차 EV 분석을 가능케 한다. None=미산출.
    """
    symbol_u = str(symbol or "").upper()
    side_l = str(side or "").lower()
    entry = float(would_entry_price)
    tier_val = tier or classify_symbol_tier(symbol_u)
    now = _parse_ts(_now_iso()) or datetime.now(KST)
    items = _read_all()

    for it in reversed(items):
        if it.get("status") != "open":
            continue
        if it.get("shadow_kind") != "blocked_opportunity":
            continue
        if str(it.get("symbol", "")).upper() != symbol_u:
            continue
        if str(it.get("side", "")).lower() != side_l:
            continue
        if str(it.get("source", "")) != str(source):
            continue
        ts = _parse_ts(it.get("ts"))
        if ts is not None and (now - ts.astimezone(KST)).total_seconds() <= dedup_min * 60:
            return str(it.get("id"))

    item = {
        "id": uuid.uuid4().hex[:12],
        "ts": _now_iso(),
        "shadow_kind": "blocked_opportunity",
        "preset_name": preset_name or f"blocked_{tier_val}",
        "source": str(source or "unknown"),
        "block_reason": str(block_reason or ""),
        "tier": tier_val,
        "symbol": symbol_u,
        "side": side_l,
        "score": int(score),
        "grade": grade,
        "would_entry_price": entry,
        "stop_loss": float(stop_loss) if stop_loss is not None else None,
        "take_profit_1": float(take_profit_1) if take_profit_1 is not None else None,
        "take_profit_2": float(take_profit_2) if take_profit_2 is not None else None,
        "horizon_min": int(horizon_min),
        "regime": regime,  # IMP-270: regime_cell 라벨 (None=미산출)
        "would_exit_price": None,
        "would_pnl": None,
        "would_pnl_pct": None,
        # IMP-278: geometry-무관 충실 측정 (raw sl/tp 와 독립)
        "mfe_pct": 0.0,             # 관찰창 내 최대 유리 변동 (방향 보정)
        "mae_pct": 0.0,             # 관찰창 내 최대 불리 변동 (음수)
        "horizon_return_pct": None,  # horizon 종료 시점 수익률
        "touched_sl": False,         # raw SL 에 닿았었나 (참고용, 청산 아님)
        "touched_tp": False,         # raw TP 에 닿았었나 (참고용)
        "status": "open",
        "closed_at": None,
        "close_reason": None,
    }
    items.append(item)
    _write_all(items)
    return item["id"]


def close_shadow_signal(
    shadow_id: str,
    *,
    exit_price: float,
    pnl: Optional[float] = None,
) -> bool:
    """그림자 청산 마킹. pnl 미지정 시 (exit - entry) × side 부호 계산."""
    items = _read_all()
    found = False
    for it in items:
        if it.get("id") == shadow_id and it.get("status") == "open":
            entry = float(it.get("would_entry_price", 0) or 0)
            sign = 1 if str(it.get("side", "")).lower() == "long" else -1
            computed_pnl = (float(exit_price) - entry) * sign
            it["would_exit_price"] = float(exit_price)
            it["would_pnl"] = float(pnl) if pnl is not None else computed_pnl
            # 데이터 sanity(root, refresh close 와 동일): entry↔exit 5x 괴리=심볼/데이터 미스매치 →
            # data_error + None (cohort 폭파 차단). 정상 비율은 기존과 byte-identical.
            _ratio = (float(exit_price) / entry) if entry > 0 else 0.0
            if entry <= 0 or _ratio > _MAX_PRICE_RATIO or _ratio < (1.0 / _MAX_PRICE_RATIO):
                it["data_error"] = "entry_mark_ratio_implausible"
                it["would_pnl_pct"] = None
                it["would_net_pnl_pct"] = None
            else:
                _pct = (float(exit_price) - entry) * sign / entry * 100.0
                it["would_pnl_pct"] = _pct
                # IMP-271: net = gross − 왕복비용(수수료+슬리피지). cohort EV 정확도.
                it["would_net_pnl_pct"] = round(_pct - _round_trip_cost_pct(), 4)
            it["status"] = "closed"
            it["closed_at"] = _now_iso()
            it["close_reason"] = it.get("close_reason") or "manual"
            found = True
            break
    if found:
        _write_all(items)
    return found


def refresh_open_shadow_signals(mark_prices: dict[str, float]) -> list[dict]:
    """Close open blocked-opportunity shadows by TP/SL/horizon.

    Returns a list of closed records. This is intentionally ledger-only and
    never touches broker execution.
    """
    if not mark_prices:
        return []
    items = _read_all()
    if not items:
        return []

    now = _parse_ts(_now_iso()) or datetime.now(KST)
    normalized_marks = {str(k).upper(): float(v) for k, v in mark_prices.items() if v is not None}
    closed: list[dict] = []
    horizon_mode = _shadow_horizon_mode()   # IMP-278
    cost = _round_trip_cost_pct()
    dirty = False

    for it in items:
        if it.get("status") != "open":
            continue
        symbol = str(it.get("symbol", "")).upper()
        mark = normalized_marks.get(symbol)
        if mark is None or mark <= 0:
            continue

        entry = float(it.get("would_entry_price", 0.0) or 0.0)
        if entry <= 0:
            continue
        side = str(it.get("side", "")).lower()
        sign = 1 if side == "long" else -1
        cur_pct = (mark - entry) * sign / entry * 100.0

        # IMP-278: geometry-무관 MFE/MAE 갱신 (매 refresh — raw sl/tp 와 독립)
        new_mfe = round(max(float(it.get("mfe_pct", 0.0) or 0.0), cur_pct), 4)
        new_mae = round(min(float(it.get("mae_pct", 0.0) or 0.0), cur_pct), 4)
        if new_mfe != it.get("mfe_pct") or new_mae != it.get("mae_pct"):
            it["mfe_pct"] = new_mfe
            it["mae_pct"] = new_mae
            dirty = True

        sl = it.get("stop_loss")
        tp1 = it.get("take_profit_1")
        if side == "long":
            sl_hit = sl is not None and mark <= float(sl)
            tp_hit = tp1 is not None and mark >= float(tp1)
        else:
            sl_hit = sl is not None and mark >= float(sl)
            tp_hit = tp1 is not None and mark <= float(tp1)
        # IMP-278: raw SL/TP 터치는 플래그로만 기록 (청산 결정과 분리 — horizon 모드)
        if sl_hit and not it.get("touched_sl"):
            it["touched_sl"] = True; dirty = True
        if tp_hit and not it.get("touched_tp"):
            it["touched_tp"] = True; dirty = True

        ts = _parse_ts(it.get("ts"))
        horizon_min = int(it.get("horizon_min", 90) or 90)
        age_min = (now - ts.astimezone(KST)).total_seconds() / 60.0 if ts is not None else 0.0

        close_reason = None
        if horizon_mode:
            # raw sl/tp 로 조기청산하지 않음 — horizon 까지 관찰해 충실히 측정
            if ts is not None and age_min >= horizon_min:
                close_reason = "horizon"
        else:
            # 레거시: raw sl/tp 조기청산 → horizon
            if sl_hit:
                close_reason = "would_sl"
            elif tp_hit:
                close_reason = "would_tp1"
            elif ts is not None and age_min >= horizon_min:
                close_reason = "horizon"

        if close_reason is None:
            continue

        it["would_exit_price"] = mark
        it["would_pnl"] = (mark - entry) * sign
        # 데이터 sanity(root): 같은 심볼 entry↔mark 가 5x 이상 벌어지면 심볼/데이터 미스매치
        # (예: BTC entry=100 vs mark=62000 = 620x — 테스트 픽스처 누수). horizon 수익률은 한 horizon
        # 안에서 그런 배수가 불가 → data_error 표식 + would_net 제외(None)해 cohort(gate_ab 등) 폭파 차단.
        _ratio = (mark / entry) if entry > 0 else 0.0
        if _ratio > _MAX_PRICE_RATIO or _ratio < (1.0 / _MAX_PRICE_RATIO):
            it["data_error"] = "entry_mark_ratio_implausible"
            it["would_pnl_pct"] = None
            it["horizon_return_pct"] = None
            it["would_net_pnl_pct"] = None   # isinstance 필터로 cohort 제외
        else:
            it["would_pnl_pct"] = round(cur_pct, 4)
            it["horizon_return_pct"] = round(cur_pct, 4)
            # IMP-271: net = gross − 왕복비용. horizon 모드에선 would_pnl_pct = horizon 수익률(충실).
            it["would_net_pnl_pct"] = round(cur_pct - cost, 4)
        it["status"] = "closed"
        it["closed_at"] = _now_iso()
        it["close_reason"] = close_reason
        closed.append(dict(it))
        dirty = True

    if dirty:
        _write_all(items)
    return closed


def compute_summary(
    *,
    preset_name: Optional[str] = None,
    shadow_kind: Optional[str] = None,
) -> dict[str, Any]:
    """preset별 expectancy 집계. preset_name 지정 시 그 preset 만."""
    items = _read_all()
    if preset_name:
        items = [it for it in items if it.get("preset_name") == preset_name]
    if shadow_kind:
        items = [it for it in items if it.get("shadow_kind") == shadow_kind]

    by_preset: dict[str, dict] = defaultdict(lambda: {
        "n_total": 0, "n_closed": 0, "n_open": 0,
        "pnl_sum": 0.0, "pnl_pos": 0, "pnl_neg": 0,
    })
    for it in items:
        p = it.get("preset_name", "?")
        d = by_preset[p]
        d["n_total"] += 1
        if it.get("status") == "closed":
            d["n_closed"] += 1
            pnl = float(it.get("would_pnl", 0) or 0)
            d["pnl_sum"] += pnl
            if pnl > 0:
                d["pnl_pos"] += 1
            elif pnl < 0:
                d["pnl_neg"] += 1
        else:
            d["n_open"] += 1

    out = []
    for p, d in by_preset.items():
        wr = (d["pnl_pos"] / d["n_closed"] * 100) if d["n_closed"] else 0
        avg = (d["pnl_sum"] / d["n_closed"]) if d["n_closed"] else 0
        out.append({
            "preset_name": p,
            "n_total": d["n_total"],
            "n_closed": d["n_closed"],
            "n_open": d["n_open"],
            "win_rate": round(wr, 1),
            "avg_pnl": round(avg, 4),
            "total_pnl": round(d["pnl_sum"], 4),
        })
    out.sort(key=lambda x: -x["total_pnl"])
    return {"presets": out, "n_total": len(items)}


def format_summary_for_telegram(summary: dict[str, Any]) -> str:
    presets = summary.get("presets", [])
    if not presets:
        return "📭 shadow trades 없음"
    out = [f"👻 <b>Shadow Mode 요약</b> (총 {summary['n_total']}건)\n"]
    for p in presets:
        out.append(
            f"• <code>{p['preset_name']}</code>: "
            f"n={p['n_total']} (closed {p['n_closed']} / open {p['n_open']})  "
            f"WR={p['win_rate']}%  ΣP&L={p['total_pnl']:+.4f}"
        )
    return "\n".join(out)
