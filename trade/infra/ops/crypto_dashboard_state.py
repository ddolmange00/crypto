"""IMP-277 — Crypto dashboard state producer + system-health/diagnostics engine.

통합 대시보드(V3) 가 읽을 ``crypto_dashboard.v2`` JSON 1개를 export 한다.

이 모듈은 두 갈래의 데이터를 한 contract 로 합친다.

1. **status / analysis** — STOCKBOT_V2 ``web/backend/pnl_server.py`` 의 crypto 집계
   로직을 *그대로* 포팅한 것이다. (``_parse_order_log`` / ``load_crypto_data`` /
   ``_fetch_testnet_usdt_balance`` / paired trade log / entry-algorithm 통계 /
   7개 분석 endpoint 의 data builder). V2 대시보드와 **동일 수치**를 보장한다.
2. **system / diagnostics / alerts** — CRYPTO 의 관측·진단 소스(healthcheck /
   kill_switch / regime_state / trade_journal 블록이벤트 / shadow ghosted)를 종합해
   "지금 어떻게 돌아가는지, 뭘 손봐야 하는지" 를 health-alert 로 도출한다.

설계 원칙
---------
- 순수 빌더(``build_*`` / ``load_crypto_*``)는 데이터/경로만 받아 contract 조각을
  만든다(단위테스트 가능).
- 파일 reader 는 방어적(없음/손상 → 안전 기본값, 절대 raise 안 함).
- read-only — 주문/리스크/정책 변경 없음. 대시보드 export 전용.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import math
import os
import re
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# [P8 2026-06-19] 공개 마켓데이터 fetcher 는 crypto_dashboard_fetch 로 추출(read-only 가격/잔고).
from trade.infra.ops.crypto_dashboard_fetch import (
    _fetch_mainnet_last_price,
    _fetch_testnet_last_price,
    _fetch_testnet_usdt_balance,
)
# EQS 게이지 밴드 경계 = 봇이 실제 소비하는 SEQ 결정경계와 단일 소스(직관 하드코딩 금지, 0-A).
# 봇의 grade_from_rr(entry_quality_score.py)·SEQ 진입모드가 읽는 동일 constants —
# env(CRYPTO_SEQ_RR_ABS_MIN/CRYPTO_SEQ_LIVE_RR_MIN/CRYPTO_SEQ_RR_ENTER_NOW) 변경 시 함께 이동.
from trade.entry.seq_thresholds import (
    SEQ_RR_ABS_MIN,     # poor→weak 경계 (기본 1.0)
    SEQ_LIVE_RR_MIN,    # weak→fair 경계 (기본 1.3)
    SEQ_RR_ENTER_NOW,   # fair→good 경계 (기본 2.0)
)

logger = logging.getLogger("crypto.dashboard_state")

CRYPTO_DASHBOARD_SCHEMA = "crypto_dashboard.v2"

_KST = timezone(timedelta(hours=9))
KST = _KST  # V2 alias (포팅된 로직이 KST 이름 사용)


# ─── project root + 데이터 파일 경로 (V2 pnl_server 미러) ────────────────────
#   pnl_server 는 외부 서버이므로 _CRYPTO_PROJECT 하드코딩 절대경로를 썼지만, 본
#   모듈은 CRYPTO_PROJECT *안* 에서 실행되므로 패키지 루트를 기준으로 잡는다.

from config.settings import PROJECT_ROOT as _PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical
from config.settings import Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-D): settings.<X>_path 단일


@dataclass(frozen=True)
class CryptoPaths:
    """V2 가 읽는 crypto 데이터 파일 경로 묶음 (테스트시 override 용)."""

    project_root: Path
    log_paper: Path
    log_virtual: Path
    paired_log: Path
    trade_journal: Path
    ai_actions: Path
    backtest_queue: Path
    shadow_trades: Path
    trade_reviews: Path
    env_path: Path
    tier_classifier: Path
    policy_lab: Path
    engine_presets: Path

    @classmethod
    def default(cls, project_root: Optional[Path] = None) -> "CryptoPaths":
        root = Path(project_root) if project_root is not None else _PROJECT_ROOT
        return cls(
            project_root=root,
            # D-2(2026-06-28): ledger/learning 재분류. root 파라미터 유지(테스트 격리) + subdir 반영.
            log_paper=root / "data" / "ledger" / "paper_orders.jsonl",
            log_virtual=root / "data" / "ledger" / "binance_virtual_orders.jsonl",
            paired_log=root / "data" / "ledger" / "trade_log.json",
            trade_journal=root / "data" / "ledger" / "trade_journal.jsonl",
            ai_actions=root / "data" / "learning" / "ai_native_actions.jsonl",
            backtest_queue=root / "data" / "learning" / "backtest_queue.jsonl",
            shadow_trades=root / "data" / "learning" / "shadow_trades.jsonl",
            trade_reviews=root / "data" / "learning" / "trade_reviews.jsonl",
            env_path=root / ".env",
            # W5-S8(2026-07-12): tier_classifier wrapper 삭제 — 동적 로드 소스핀은 정본
            # trade/observe/market_context/tier.py(자기완결 — stdlib 만 import)로 추종.
            tier_classifier=root / "trade" / "observe" / "market_context" / "tier.py",
            # W5-S7(2026-07-12): engine/infra → trade/infra 이주 — 동적 로드 소스핀 신경로 추종.
            policy_lab=root / "trade" / "infra" / "policy" / "shadow_policy_lab.py",
            engine_presets=root / "trade" / "infra" / "backtest" / "engine_presets.py",
        )


# ─── V2 engine-label 메타 (pnl_server 와 동일) ──────────────────────────────

# IMP-351 Phase2: 엔진 분류(taxonomy) 상수·헬퍼(W2-S2 이주로 trade.strategy.registry 로 통합).
# re-export 로 기존 _CRYPTO_* / _crypto_engine_* 참조·테스트 호출 보존(monkeypatch 표면 없음).
from trade.strategy.registry import (  # noqa: F401
    _CRYPTO_ENGINE_LABELS,
    _CRYPTO_ENGINE_DESCRIPTIONS,
    _CRYPTO_RUNTIME_ENGINE_CLASSES,
    _CRYPTO_ENTRY_PLUGIN_FLAGS,
    _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS,
    _CRYPTO_CANDIDATE_ENGINE_CLASSES,
    _CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES,
    _CRYPTO_IMPLEMENTED_ENGINE_CLASSES,
    _CRYPTO_ENGINE_CLASS_BY_LABEL,
    _CRYPTO_SCOPE_LABELS,
    _crypto_engine_label,
    _crypto_engine_class_name,
    _crypto_engine_scope,
)

# tier_classifier / policy_lab 동적 로드 캐시
_CRYPTO_TIER_FN: Any = None
_CRYPTO_POLICY_LAB_MOD: Any = None

CRYPTO_DEFAULT_RUNTIME_LOG = os.environ.get("CRYPTO_RUNTIME_LOG", "/tmp/cryptobot.log")


# ─── 날짜 helper (pnl_server 와 동일) ────────────────────────────────────────

def _now_kst_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def _iso_from_epoch(epoch, *, tz=KST) -> Optional[str]:
    try:
        e = float(epoch)
        if e <= 0:
            return None
        if e > 10_000_000_000:
            e /= 1000.0
        return datetime.fromtimestamp(e, tz).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _parse_iso_or_epoch(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        epoch = float(value)
        if epoch > 10_000_000_000:
            epoch /= 1000.0
        return datetime.fromtimestamp(epoch, timezone.utc)
    try:
        s = str(value).strip()
        if not s:
            return None
        if s.replace(".", "", 1).isdigit():
            epoch = float(s)
            if epoch > 10_000_000_000:
                epoch /= 1000.0
            return datetime.fromtimestamp(epoch, timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt
    except (ValueError, TypeError, OSError):
        return None


def _to_kst_iso(value) -> str:
    dt = _parse_iso_or_epoch(value)
    if dt is None:
        return str(value or "")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).isoformat(timespec="seconds")


def _date_key_kst(value) -> str:
    dt = _parse_iso_or_epoch(value)
    if dt is None:
        return str(value or "")[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).strftime("%Y-%m-%d")


# ─── env / engine label helper (pnl_server 미러) ────────────────────────────

def _load_crypto_env(env_path: Path) -> dict:
    """CRYPTO_PROJECT/.env 파싱 (단순 KEY=VALUE 라인)."""
    from trade.infra.ops.crypto_dashboard_env import load_crypto_env

    return load_crypto_env(env_path)


def _safe_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _short_text(value, max_len: int = 160) -> str:
    text = str(value or "").strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _crypto_env_flag(env: dict, name: str, default: bool = False) -> bool:
    from trade.infra.ops.crypto_dashboard_env import crypto_env_flag

    return crypto_env_flag(env, name, default)


def _load_crypto_engine_presets(paths: CryptoPaths) -> Tuple[dict, set]:
    from trade.infra.ops.crypto_dashboard_algorithms import load_crypto_engine_presets

    return load_crypto_engine_presets(paths.engine_presets)


def _crypto_parse_preset_per_symbol(env: dict) -> Dict[str, str]:
    from trade.infra.ops.crypto_dashboard_algorithms import parse_preset_per_symbol

    return parse_preset_per_symbol(env)


def _crypto_preset_engines(preset: str, presets: dict, always_on: set) -> Tuple[set, str]:
    from trade.infra.ops.crypto_dashboard_algorithms import preset_engines

    return preset_engines(preset, presets, always_on)


# ─── order log parser (pnl_server _parse_order_log 그대로) ───────────────────

def _parse_order_log(
    path, mode_label: str, trades: list, daily: dict, daily_count: Optional[dict] = None
) -> None:
    """paper_orders.jsonl / binance_virtual_orders.jsonl 공통 파서.

    IMP-302: **모든 fill 의 net(pnl−fee) 을 일별(daily) 합산** — 진입(pnl=0,−fee)·청산
    (gross−fee) 대칭(진입 fee 롱/숏 모두 반영). 단 ``trades`` 히스토리·``daily_count`` 는
    round-trip 청산(realized_pnl≠0)만 (진입 fill 은 거래 행 아님). fill=null(rejected) 무시.
    """
    p = Path(path)
    if not p.exists():
        return
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            fill = r.get("fill")
            if not fill or not isinstance(fill, dict):
                continue  # rejected (fill=null)
            side = fill.get("side", "")
            pnl = float(fill.get("realized_pnl", 0.0))
            ts_raw = fill.get("timestamp", "")
            ts = _to_kst_iso(ts_raw)
            date = _date_key_kst(ts_raw)
            symbol = fill.get("symbol", "")
            price = float(fill.get("price", 0.0))
            qty = float(fill.get("quantity", 0.0))
            fee = float(fill.get("fee", 0.0))
            net = pnl - fee
            # IMP-302: 일별 net = **모든 fill 의 (pnl−fee)** — 진입(pnl=0,−fee)·청산(gross−fee)
            # 대칭 반영. 구버그: BUY 진입(pnl=0)은 skip 돼 **롱 진입 fee 누락**(롱 과대표시) +
            # 숏 진입(sell,pnl=0)만 fee 행으로 새어 거래 히스토리 오염. 이제 양쪽 fee 모두 합산.
            daily[date] = daily.get(date, 0.0) + net
            # 매매 횟수·거래 히스토리는 round-trip 청산(pnl!=0)만 — 진입 fill 은 거래 행 아님
            # (표시 노이즈·"진입에 수수료" 오해 차단). breakeven 청산(pnl=0)은 드물어 fee 만 일별 반영.
            if pnl == 0.0:
                continue
            if daily_count is not None:
                daily_count[date] = daily_count.get(date, 0) + 1
            trades.append(
                {
                    "ts": ts,
                    "symbol": symbol,
                    "price": price,
                    "qty": qty,
                    "pnl": round(pnl, 4),
                    "fee": round(fee, 4),
                    "net_pnl": round(net, 4),
                    "mode": mode_label,
                }
            )


# [P8 2026-06-19] _fetch_* (가격/잔고 fetcher) → engine/infra/ops/crypto_dashboard_fetch.py 로 추출.
def _load_open_position_state(project_root: Path) -> dict:
    """data/state/position_state.json (broker-synced SSOT) → {symbol: record dict}.

    봇이 broker.positions 와 sync(upsert/remove/boot-sync)하는 권위 있는 현재 보유 집합.
    """
    p = Path(project_root) / "data" / "state" / "position_state.json"
    if not p.exists():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return {}
    positions = payload.get("positions", {})
    return positions if isinstance(positions, dict) else {}


def _load_open_openers(paired_log: Path) -> dict:
    """trade_log.json 의 미청산 opener(pair_id None, 진입측) → {(symbol, direction): opener}.

    leverage/trade_style/signal(engine)/entry ts 메타 enrich 용. 같은 (심볼,방향) 복수면 최신 사용.
    방향까지 키에 포함 — 같은 심볼의 반대방향 stale opener 가 오매핑되는 것을 차단(Codex S2).
    """
    out: dict = {}
    try:
        data = json.loads(Path(paired_log).read_text(encoding="utf-8") or "[]")
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, list):
        return {}
    for t in data:
        if not isinstance(t, dict) or t.get("pair_id") is not None:
            continue
        d, s = t.get("direction"), t.get("side")
        is_opener = (d == "LONG" and s == "BUY") or (d == "SHORT" and s == "SELL")
        if is_opener and t.get("symbol"):
            out[(t["symbol"], d)] = t  # later wins → latest opener (방향별)
    return out


def build_open_positions(paths: "CryptoPaths", *, fetch_prices: bool = True) -> list:
    """현재 보유(미청산) 포지션 + 미실현 손익 (대시보드 '현재 보유 포지션' 패널용).

    출처: position_state.json(broker SSOT) 권위 → 정확한 잔여수량/진입가/SL/TP.
    leverage/trade_style/engine/execute/entry ts 는 trade_log opener 로 enrich.
    현재가(IMP-354): paper venue=mainnet ticker, binance_virtual=testnet ticker.
    ``fetch_prices=False`` 면 가격 호출 생략.
    flag: CRYPTO_DASHBOARD_OPEN_POS_ENABLED=0 이면 빈 리스트.
    """
    if os.getenv("CRYPTO_DASHBOARD_OPEN_POS_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return []
    positions = _load_open_position_state(paths.project_root)
    if not positions:
        return []
    # IMP-353: paper venue 는 mainnet ticker(PnL 메인넷 좌표), virtual 은 testnet ticker.
    _paper = _is_paper_broker(paths.env_path)
    _price_fn = _fetch_mainnet_last_price if _paper else _fetch_testnet_last_price
    openers = _load_open_openers(paths.paired_log)
    now_iso = datetime.now(KST).isoformat()
    out = []
    for sym in sorted(positions):
        rec = positions[sym]
        if not isinstance(rec, dict):
            continue
        side = str(rec.get("side") or "").lower()
        try:
            entry_f = float(rec.get("avg_entry"))
            qty_f = float(rec.get("quantity"))
        except (TypeError, ValueError):
            continue
        direction = "LONG" if side == "long" else "SHORT" if side == "short" else side.upper()
        op = openers.get((sym, direction), {})  # symbol+방향 매칭 (Codex S2)
        leverage = op.get("leverage")
        trade_style = op.get("trade_style")
        engine = op.get("signal")
        entry_ts = op.get("ts")
        mark = _price_fn(sym) if fetch_prices else None
        upnl_pct = upnl_usdt = roe_pct = None
        if mark is not None and entry_f > 0:
            if side == "long":
                upnl_pct = (mark - entry_f) / entry_f * 100.0
                upnl_usdt = (mark - entry_f) * qty_f
            elif side == "short":
                upnl_pct = (entry_f - mark) / entry_f * 100.0
                upnl_usdt = (entry_f - mark) * qty_f
            if upnl_pct is not None and leverage:
                try:
                    roe_pct = upnl_pct * float(leverage)
                except (TypeError, ValueError):
                    roe_pct = None
        # 포지션 본체 필드 우선(rec) — opener 는 leverage/ts + 도면 메타 보강
        # trade_log opener 는 tp1/tp2 키( take_profit_* 아님 )·signal·strategy_id 를 가짐.
        # PositionRecord 는 최소 필드만 → 보유 카드/집중관찰 도면은 opener 로 보완.
        _eng = rec.get("signal_engine") or engine or op.get("source_engine")
        _style = rec.get("trade_style") or rec.get("entry_trade_style") or trade_style
        _sl = rec.get("stop_loss")
        if _sl is None:
            _sl = op.get("stop_loss") or op.get("initial_stop_loss")
        _tp1 = rec.get("take_profit_1")
        if _tp1 is None:
            _tp1 = op.get("take_profit_1") if op.get("take_profit_1") is not None else op.get("tp1")
        _tp2 = rec.get("take_profit_2")
        if _tp2 is None:
            _tp2 = op.get("take_profit_2") if op.get("take_profit_2") is not None else op.get("tp2")
        out.append({
            "symbol": sym,
            "direction": direction,
            "qty": round(qty_f, 6),
            "entry_price": round(entry_f, 4),
            "mark_price": round(mark, 4) if mark is not None else None,
            "leverage": int(leverage) if leverage is not None else None,
            "trade_style": _style,
            "signal_engine": _eng,
            "stop_loss": _sl,
            "take_profit_1": _tp1,
            "take_profit_2": _tp2,
            # 집중관찰: 보유 중 도면 SSOT (scan NO PLAN 으로 덮지 않음)
            "scenario_id": rec.get("scenario_id") or op.get("scenario_id"),
            "scenario_type": rec.get("scenario_type") or op.get("scenario_type"),
            "strategy_id": rec.get("strategy_id") or op.get("strategy_id"),
            "leg_policy": rec.get("leg_policy") or op.get("leg_policy"),
            "entry_mode": rec.get("entry_mode") or op.get("entry_mode"),
            "confirm_mode": rec.get("confirm_mode") or op.get("confirm_mode"),
            "observe_family": rec.get("observe_family") or op.get("observe_family"),
            "exit_archetype": rec.get("exit_archetype") or op.get("exit_archetype"),
            "structural_invalidation": rec.get("structural_invalidation") or op.get("structural_invalidation"),
            "structural_exit_target": rec.get("structural_exit_target") or op.get("structural_exit_target"),
            "initial_stop_loss": rec.get("initial_stop_loss") or op.get("initial_stop_loss"),
            "initial_entry_price": rec.get("initial_entry_price") or op.get("initial_entry_price"),
            "sl_basis": rec.get("sl_basis") or op.get("sl_basis"),
            "source_engine": rec.get("source_engine") or op.get("source_engine") or _eng,
            # 1·2차 도면(표시) — rec/opener 에 없으면 아래에서 queue·resting 으로 보강
            "enter2": rec.get("enter2") or op.get("enter2") or op.get("leg2_price"),
            "unrealized_pnl_pct": round(upnl_pct, 4) if upnl_pct is not None else None,
            "unrealized_pnl_usdt": round(upnl_usdt, 4) if upnl_usdt is not None else None,
            "roe_pct": round(roe_pct, 2) if roe_pct is not None else None,
            "hold_min": _hold_minutes(entry_ts, now_iso) if entry_ts else None,
            "updated_at": rec.get("updated_at"),
        })
    # 2차 좌표 보강: scenario_queue enter2 (보유 중 도면 SSOT)
    try:
        qpath = Path(paths.project_root) / "data" / "state" / "scenario_queue.json"
        if qpath.exists():
            qraw = json.loads(qpath.read_text(encoding="utf-8") or "[]")
            if isinstance(qraw, list):
                q_by = {
                    str(r.get("symbol") or "").upper(): r
                    for r in qraw if isinstance(r, dict) and r.get("symbol")
                }
                for row in out:
                    if row.get("enter2") is not None:
                        continue
                    qr = q_by.get(str(row.get("symbol") or "").upper())
                    if not qr:
                        continue
                    e2 = qr.get("enter2")
                    if e2 is not None:
                        row["enter2"] = e2
                    if not row.get("leg_policy") and qr.get("leg_policy"):
                        row["leg_policy"] = qr.get("leg_policy")
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return out


def _load_paired_trade_log(paired_log: Path, *, venue: Optional[str] = None) -> dict:
    """trade_log.json (BUY-SELL paired) 파싱 → id→record dict.

    IMP-354: ``venue`` 지정 시 해당 venue(mode) 엔트리만(entry_algorithms/chart_markers 가
    paper 활성 시 과거 binance_virtual 표시 혼입 방지). venue=None=전체(백compat)."""
    try:
        with open(paired_log, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, list):
        return {}
    if venue is not None:
        from trade.learn.ledger_venue import filter_trades_by_venue
        data = filter_trades_by_venue(data, venue)
    return {r["id"]: r for r in data if isinstance(r, dict) and "id" in r}


def _is_crypto_opener(row: dict) -> bool:
    return (
        (row.get("direction") == "LONG" and row.get("side") == "BUY")
        or (row.get("direction") == "SHORT" and row.get("side") == "SELL")
    )


def _is_crypto_closer(row: dict) -> bool:
    return (
        row.get("note") in {"full_close", "partial_close", "orphan_auto_close"}
        and (
            (row.get("direction") == "LONG" and row.get("side") == "SELL")
            or (row.get("direction") == "SHORT" and row.get("side") == "BUY")
        )
    )


def _crypto_close_pnl_pct(opener: dict, closer: dict) -> Optional[float]:
    try:
        if closer.get("pnl_pct") not in (None, ""):
            return float(closer.get("pnl_pct"))
        entry = float(opener.get("price"))
        exit_price = float(closer.get("price"))
        if entry <= 0:
            return None
        sign = 1.0 if opener.get("direction") == "LONG" else -1.0
        return (exit_price - entry) / entry * sign * 100.0
    except (TypeError, ValueError):
        return None


def _crypto_entry_algorithm_inventory(env: dict, paths: CryptoPaths) -> Tuple[List[dict], dict]:
    from trade.infra.ops.crypto_dashboard_algorithms import entry_algorithm_inventory

    return entry_algorithm_inventory(env, paths.engine_presets)


def _crypto_entry_algorithm_stats(
    paired: dict,
    algorithm_inventory: List[dict],
    recon_positions: Optional[List[Any]] = None,
) -> List[dict]:
    opener_map = {
        str(row.get("id")): row
        for row in paired.values()
        if isinstance(row, dict) and _is_crypto_opener(row)
    }
    stats: Dict[str, dict] = {}

    def _bucket(engine: str, class_name: str = "") -> dict:
        resolved_class = _crypto_engine_class_name(class_name or engine)
        label = _crypto_engine_label(resolved_class or engine)
        if label not in stats:
            implemented = resolved_class in _CRYPTO_IMPLEMENTED_ENGINE_CLASSES
            scope = _crypto_engine_scope(resolved_class)
            stats[label] = {
                "engine": label,
                "class_name": resolved_class,
                "description": _CRYPTO_ENGINE_DESCRIPTIONS.get(label, ""),
                "implemented": implemented,
                "runtime_wired": False,
                "active": False,
                "configured": False,
                "configured_not_runtime": False,
                "symbols": set(),
                "observed_symbols": set(),
                "presets": set(),
                "entry_count": 0,
                "closed_trades": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": None,
                "total_pnl_pct": 0.0,
                "avg_pnl_pct": None,
                "avg_r": None,
                "avg_r_n": 0,
                "last_entry_ts": None,
                "last_close_ts": None,
                "last_ts": None,
                "source": "historical",
                "scope": scope,
                "scope_label": _CRYPTO_SCOPE_LABELS.get(scope, scope),
                "env_flag": _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS.get(resolved_class),
                "env_enabled": None,
                "status": "historical",
                "status_label": "기록만",
            }
        return stats[label]

    for item in algorithm_inventory:
        b = _bucket(item.get("engine"), str(item.get("class_name") or ""))
        b.update({
            "description": item.get("description", b["description"]),
            "implemented": bool(item.get("implemented", b["implemented"])),
            "runtime_wired": bool(item.get("runtime_wired", b["runtime_wired"])),
            "active": bool(item.get("active", False)),
            "configured": bool(item.get("configured", False)),
            "configured_not_runtime": bool(item.get("configured_not_runtime", False)),
            "symbols": set(item.get("symbols") or []),
            "observed_symbols": set(item.get("observed_symbols") or []),
            "presets": set(item.get("presets") or []),
            "source": item.get("source", "implemented"),
            "scope": item.get("scope", b["scope"]),
            "scope_label": item.get("scope_label", b["scope_label"]),
            "env_flag": item.get("env_flag", b["env_flag"]),
            "env_enabled": item.get("env_enabled", b["env_enabled"]),
        })

    r_lists: Dict[str, List[float]] = defaultdict(list)
    for opener in sorted(opener_map.values(), key=lambda x: str(x.get("ts", ""))):
        engine = opener.get("signal") or "unknown"
        b = _bucket(engine)
        b["entry_count"] += 1
        symbol = str(opener.get("symbol") or "")
        if symbol:
            b["observed_symbols"].add(symbol)
        b["last_entry_ts"] = _to_kst_iso(opener.get("ts") or "")
        b["last_ts"] = b["last_entry_ts"]

    for closer in sorted(paired.values(), key=lambda x: str(x.get("ts", ""))):
        if not isinstance(closer, dict) or not _is_crypto_closer(closer):
            continue
        opener = opener_map.get(str(closer.get("pair_id") or ""))
        if opener is None:
            continue
        engine = opener.get("signal") or closer.get("signal") or "unknown"
        pnl_pct = _crypto_close_pnl_pct(opener, closer)
        if pnl_pct is None:
            continue
        b = _bucket(engine)
        b["closed_trades"] += 1
        b["total_pnl_pct"] += pnl_pct
        if pnl_pct > 0:
            b["wins"] += 1
        else:
            b["losses"] += 1
        symbol = str(closer.get("symbol") or opener.get("symbol") or "")
        if symbol:
            b["observed_symbols"].add(symbol)
        b["last_close_ts"] = _to_kst_iso(closer.get("ts") or "")
        b["last_ts"] = b["last_close_ts"]
        try:
            if closer.get("r_multiple") not in (None, ""):
                r_lists[b["engine"]].append(float(closer.get("r_multiple")))
        except (TypeError, ValueError):
            pass

    # per-engine avg_r 도 net-R SSOT(reconstructor) 로 통일. 기존 closer hand-join gross R 은
    # 메모리 cohort 함정(+3.44 → net −0.34 로 뒤집힘) → net 가용 시 반드시 net 우선.
    # key 정합: _bucket 과 *동일* label 변환(_crypto_engine_class_name→_crypto_engine_label)을
    # 함수 내부에서 적용해야 stats key 와 어긋나지 않음(외부 변환 중복 금지).
    net_r_lists: Dict[str, List[float]] = defaultdict(list)
    if recon_positions is not None:
        for p in recon_positions:
            nr = getattr(p, "r_multiple_net", None)
            if not isinstance(nr, (int, float)):
                continue
            sig = str(getattr(p, "signal", "") or "")
            resolved = _crypto_engine_class_name(sig)
            label = _crypto_engine_label(resolved or sig)
            net_r_lists[label].append(float(nr))

    out = []
    for engine, b in stats.items():
        n = int(b["closed_trades"])
        entry_count = int(b["entry_count"])
        total_pnl = float(b["total_pnl_pct"])
        b["total_pnl_pct"] = round(total_pnl, 4)
        b["avg_pnl_pct"] = round(total_pnl / n, 4) if n else None
        b["win_rate"] = round(float(b["wins"]) / n * 100.0, 1) if n else None
        if recon_positions is not None:
            # net-only: net 표본 있으면 net 평균, 없으면 None(gross 둔갑 금지).
            nl = net_r_lists.get(engine)
            b["avg_r"] = round(sum(nl) / len(nl), 4) if nl else None
            # Phase 1 S2: avg_r 표본수(net-R) 노출 — closed_trades(raw close-row)와 기준이
            # 달라(예 net 산출불가 SL無 제외) 혼동 방지. 렌더러가 "avg_r (N건)" 표시.
            b["avg_r_n"] = len(nl) if nl else 0
            b["avg_r_basis"] = "net"
        elif r_lists.get(engine):
            # 무회귀 fallback: reconstructor 미가용(degraded) 시에만 legacy gross 유지.
            # basis 명시(#19 Codex S2) → 렌더러가 "(net 미가용·gross)" 배지로 net 둔갑 차단.
            b["avg_r"] = round(sum(r_lists[engine]) / len(r_lists[engine]), 4)
            b["avg_r_n"] = len(r_lists[engine])
            b["avg_r_basis"] = "gross_degraded"
        b["symbols"] = sorted(b["symbols"])
        b["observed_symbols"] = sorted(b["observed_symbols"])
        b["presets"] = sorted(b["presets"])
        if b["active"]:
            b["status"] = "active"
            b["status_label"] = "반영"
        elif n or entry_count:
            b["status"] = "historical"
            b["status_label"] = "기록만"
        elif b["configured_not_runtime"]:
            b["status"] = "configured_not_runtime"
            b["status_label"] = "설정만"
        elif b["scope"] == "candidate_lab":
            b["status"] = "candidate_off"
            b["status_label"] = "후보/꺼짐"
        elif b["scope"] == "backtest_only":
            b["status"] = "backtest_only"
            b["status_label"] = "백테스트"
        elif b["implemented"]:
            b["status"] = "off"
            b["status_label"] = "미반영"
        out.append(b)

    def _sort_key(item: dict) -> tuple:
        status_rank = {
            "active": 0,
            "historical": 1,
            "configured_not_runtime": 2,
            "candidate_off": 3,
            "off": 4,
            "backtest_only": 5,
        }.get(item.get("status"), 6)
        return (
            status_rank,
            -(item.get("entry_count") or 0),
            -(item.get("closed_trades") or 0),
            item.get("engine", "").lower(),
        )

    out.sort(key=_sort_key)
    return out


def _hold_minutes(open_ts: Optional[str], close_ts: Optional[str]) -> Optional[int]:
    """진입~청산 보유시간(분). 파싱 불가/누락 시 None."""
    if not open_ts or not close_ts:
        return None
    try:
        o = datetime.fromisoformat(open_ts)
        c = datetime.fromisoformat(close_ts)
    except (TypeError, ValueError):
        return None
    delta = (c - o).total_seconds()
    if delta < 0:
        return None
    return int(delta / 60)


def _rel_err(observed, ref) -> Optional[float]:
    """|observed-ref|/|ref| 상대오차. 파싱불가·비유한·ref=0 이면 None (매칭 불가 신호)."""
    try:
        o = float(observed)
        r = float(ref)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(o) or not math.isfinite(r) or r == 0.0:
        return None
    return abs(o - r) / abs(r)


def _pair_match_score(trade: dict, close: dict) -> tuple:
    """order-log fill ↔ trade_log 청산 레코드 근접도. 작을수록 좋은 매칭.

    같은 (symbol, 분) 버킷에 청산 레코드가 2건 이상일 때 1:1 best-match 용.
    동일 체결이면 price/qty/초단위 ts 가 모두 일치 → (0.0, 0.0) 반환.
    price/qty 가 파싱불가·0·비유한이면 (inf, inf) — 유효 후보를 절대 밀어내지 않고,
    NaN 을 반환하지 않아 min() 비교가 깨지지 않는다.
    """
    # 가격·수량 상대오차 (동일 체결이면 0). 청산 레코드 값을 기준으로 정규화.
    price_rel = _rel_err(trade.get("price"), close.get("price"))
    qty_rel = _rel_err(trade.get("qty"), close.get("qty"))
    if price_rel is None or qty_rel is None:
        return (float("inf"), float("inf"))
    # 동률(price/qty 동일) 시 초단위 ts 근접도로 tie-break.
    time_sec = float("inf")
    try:
        ct = datetime.fromisoformat(_to_kst_iso(close.get("ts", "")))
        tt = datetime.fromisoformat(_to_kst_iso(trade.get("ts", "")))
        time_sec = abs((ct - tt).total_seconds())
    except (TypeError, ValueError):
        time_sec = float("inf")
    return (price_rel + qty_rel, time_sec)


def _enrich_trades_with_pairs(trades: list, by_id: dict) -> list:
    """recent_trades record 에 entry_price / direction / signal / close_type 매핑.

    같은 (symbol, 분)에 청산 레코드가 2건 이상이면 단일 dict 덮어쓰기로 엉뚱한
    레코드가 붙던 한계를 보완: 분 단위 버킷을 list 로 두고, order-log fill 의
    price/qty/초단위 ts 근접도로 best-match 한 뒤 소비(consume)해 1:1 로 매칭한다.
    """
    close_records = [
        r for r in by_id.values()
        if r.get("note") in ("full_close", "partial_close", "orphan_auto_close")
    ]
    close_by_key: Dict[tuple, list] = {}
    for r in close_records:
        key = (r["symbol"], _to_kst_iso(r.get("ts", ""))[:16])
        close_by_key.setdefault(key, []).append(r)

    enriched = []
    for t in trades:
        close = None
        # 실현 청산(pnl≠0) fill 만 청산 레코드와 매칭·소비한다.
        # 숏 진입(side=sell·pnl=0)은 _parse_order_log 에서 trades 에 포함되므로,
        # 같은 분의 진짜 청산을 가로채 소비(pop)해 진짜 청산 fill 을 매칭 누락시키는
        # 회귀를 막기 위함. (breakeven 청산 pnl=0 은 기존부터 무시 — order log 주석 참조)
        if t.get("pnl"):
            key = (t["symbol"], _to_kst_iso(t.get("ts", ""))[:16])
            candidates = close_by_key.get(key)
            if candidates:
                # 후보가 1건이면 그대로, 2건+ 면 근접도 최소 후보를 골라 소비.
                best_idx = min(
                    range(len(candidates)),
                    key=lambda i: _pair_match_score(t, candidates[i]),
                )
                close = candidates.pop(best_idx)
                if not candidates:
                    del close_by_key[key]
        entry_price = None
        direction = None
        signal_engine = None
        close_type = None
        leverage = None
        trade_style = None
        r_multiple = None
        exit_reason = None
        hold_min = None
        # IMP-354 fix: 청산행 net_pnl 은 _parse_order_log 에서 (gross − 청산fee)만 — 진입 fee 는
        # 별도 진입 fill 행에 분리 기록돼 청산행 표시에 누락 → KPI(reconstruct net, 양쪽 fee 반영)와
        # 불일치(예: gross 1.53, 청산fee만 빼면 +0.53 이지만 진입fee 까지 빼면 −0.47=정직). 아래
        # opener 매칭 시 진입 fee 를 청산 비율만큼 안분 차감해 양쪽 fee 반영 net 으로 교정한다.
        net_pnl_full = t.get("net_pnl")
        fee_full = t.get("fee")
        if close:
            direction = close.get("direction")
            signal_engine = close.get("signal")
            close_type = close.get("note")
            # 청산 레코드에 저장된 레버리지·매매스타일(최종, 승격 반영) 우선.
            leverage = close.get("leverage")
            trade_style = close.get("trade_style")
            # 청산 품질/사유 — trade_logger 가 청산 레코드에 산출/보존.
            r_multiple = close.get("r_multiple")
            exit_reason = close.get("exit_reason")
            pair_id = close.get("pair_id")
            if pair_id and pair_id in by_id:
                opener = by_id[pair_id]
                entry_price = opener.get("price")
                # 청산 레코드에 없으면 opener(진입) 레코드 값으로 폴백.
                if leverage is None:
                    leverage = opener.get("leverage")
                if not trade_style:
                    trade_style = opener.get("trade_style")
                # 보유시간(분) — opener ts → close ts.
                hold_min = _hold_minutes(opener.get("ts"), close.get("ts"))
                # IMP-354 fix: 진입 수수료를 청산 비율만큼 안분 차감 → 양쪽 fee 반영 net(=reconstruct).
                # full_close 면 청산qty=진입qty → 진입 fee 전액, partial 이면 비례 안분(합산=reconstruct).
                try:
                    _gross = float(t.get("pnl", 0.0) or 0.0)
                    _cfee = float(t.get("fee", 0.0) or 0.0)
                    _ofee = float(opener.get("fee", 0.0) or 0.0)
                    _oqty = float(opener.get("qty", 0.0) or 0.0)
                    _cqty = float(t.get("qty", 0.0) or 0.0)
                    _entry_fee_share = _ofee * (_cqty / _oqty) if _oqty > 0 else _ofee
                    fee_full = round(_cfee + _entry_fee_share, 4)
                    net_pnl_full = round(_gross - _cfee - _entry_fee_share, 4)
                except (TypeError, ValueError):
                    pass  # 파싱 실패 시 기존(청산fee만) 값 유지
        enriched.append({
            **t,
            "entry_price": entry_price,
            "exit_price": t["price"],
            "direction": direction,
            "signal_engine": signal_engine,
            "close_type": close_type,
            "r_multiple": r_multiple,
            "exit_reason": exit_reason,
            "hold_min": hold_min,
            "leverage": leverage,
            "trade_style": trade_style,
            "net_pnl": net_pnl_full,  # IMP-354: 양쪽 수수료 반영 net (KPI/reconstruct 와 일치)
            "fee": fee_full,          # IMP-354: 진입+청산 총 수수료
        })
    return enriched


def _is_paper_broker(env_path: Path) -> bool:
    """IMP-353: paper(메인넷-가격 PaperBroker) venue 인가? `.env CRYPTO_BROKER=paper`
    (봇이 mode 를 명시 전달 → BOT_MODE 미설정일 수 있음) 또는 BOT_MODE=paper.
    paper → 가격=mainnet ticker, 잔고=paper SSOT(positions_paper.json cash_balance)."""
    from trade.infra.ops.crypto_dashboard_env import is_paper_broker

    return is_paper_broker(env_path)


def _fetch_paper_cash_balance(project_root: Path) -> Optional[float]:
    """IMP-353: paper SSOT(data/positions_paper.json) 의 cash_balance(실현 현금).
    없거나(거래 전) 손상 시 None → 호출부가 starting+total 추정으로 fallback."""
    p = Path(project_root) / "data" / "ledger" / "positions_paper.json"  # D-2: ledger 재분류
    if not p.exists():
        return None
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
        cash = payload.get("cash_balance")
        return float(cash) if cash is not None else None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _active_modes(env_path: Path) -> set:
    """현재 활성 봇 모드 기준 합산 대상 모드 set. (.env CRYPTO_BROKER=paper / BOT_MODE)."""
    from trade.infra.ops.crypto_dashboard_env import active_modes

    return active_modes(env_path)


def _fetch_btc_daily_closes(
    series: List[dict],
    *,
    enabled: bool,
) -> Dict[str, float]:
    """성장차트 BTC 벤치마크용 일봉 종가 {KST date: close}. 보조 지표라 fail-soft.

    enabled=False(테스트/오프라인) 또는 네트워크 실패 시 {} → 벤치마크선 생략(대시보드 무영향).
    candle.timestamp(UTC 자정)를 KST date 로 환산해 일별 시계열(KST)과 정렬(경계 근사 — 알파
    시각화용이지 정밀 귀속 아님).
    """
    if not enabled or not series:
        return {}
    try:
        from trade.observe.scanner.binance_live_client import BinanceLiveClient
        client = BinanceLiveClient()
        candles = client.get_candles("BTCUSDT", "1d", limit=min(1000, len(series) + 5))
        out: Dict[str, float] = {}
        for c in candles or []:
            d = c.timestamp.astimezone(_KST).strftime("%Y-%m-%d")
            out[d] = float(c.close)
        return out
    except Exception as exc:  # noqa: BLE001 — 벤치마크는 보조, 실패해도 대시보드 정상
        logger.warning("[growth] BTC benchmark fetch fail-soft: %s", exc)
        return {}


def _continuous_curve_enabled() -> bool:
    """IMP-355: status.daily 누적선 + growth(TWR/underwater) 를 전 venue(testnet+paper) 연속으로.

    시각화 전용 — 학습/Kelly/per-engine net-R/win_rate 는 venue 분리(paper-clean) 유지(IMP-354).
    default ON(검증된 표시 기능). OFF 면 기존 동작(paper-only 곡선) 그대로 — no-op 롤백.
    """
    return os.getenv("CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _realized_include_partials_enabled() -> bool:
    """IMP-368: 미청산 포지션의 부분익절(TP1 등) 실현분을 누적 수익실현 일별 net 에 가산.

    배경(주인님 지적 2026-06-05): reconstruct_positions 는 미청산을 제외(P&L 미확정 — 학습엔
    올바름)해, 부분익절로 이미 챙긴 실현분이 대시보드 누적 수익실현에 안 잡혀 '실시간 반영
    안 됨'으로 보였다. ON 이면 open_partials(entry_fee 안분 net)를 daily/daily_full 에 가산
    → total_usdt/today_usdt/성장곡선이 부분익절을 반영. win_rate/거래수/per-engine net-R/학습은
    closed cohort 그대로(불변). default ON(정합성 수정). OFF=기존(완전청산 only) 롤백."""
    return os.getenv("CRYPTO_DASHBOARD_REALIZED_INCLUDE_PARTIALS_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _add_open_partials_to_daily(daily: dict, open_partials) -> None:
    """IMP-368: open_partials(부분익절 leg) net 을 close_ts KST 날짜 버킷에 가산(in-place).

    count 는 건드리지 않는다 — 부분익절은 완료된 round-trip 거래가 아니므로 거래수에 미포함
    (PnL 만 반영). daily 는 net_pnl 일별 dict."""
    for op in (open_partials or []):
        d = _date_key_kst(getattr(op, "close_ts", ""))
        if d:
            daily[d] = daily.get(d, 0.0) + float(getattr(op, "net_realized", 0.0) or 0.0)


def _daily_buckets_from_positions(positions) -> tuple:
    """청산 position 리스트 → (일별 net_pnl dict, 일별 count dict, win 수). KST 날짜 버킷팅.

    close_ts 는 +00:00/+09:00 혼재 → _date_key_kst 로 KST 날짜 환산(ISO slice 는 UTC 자정
    부근 거래를 하루 밀어 일별 막대 왜곡). build_pnl_summary today 필터와 동일 SSOT.
    """
    rd: dict = {}
    rc: dict = {}
    wins = 0
    for p in positions:
        d = _date_key_kst(p.close_ts)
        if d:
            rd[d] = rd.get(d, 0.0) + p.net_pnl
            rc[d] = rc.get(d, 0) + 1
        if p.net_pnl > 0:
            wins += 1
    return rd, rc, wins


def load_crypto_data(
    paths: CryptoPaths, *, fetch_balance: bool = True, today_kst: Optional[str] = None
) -> dict:
    """V2 pnl_server.load_crypto_data 그대로 — status 블록 데이터.

    ``fetch_balance=False`` 면 testnet API 호출을 건너뛰고 seed+total 추정만 사용
    (단위테스트 / 오프라인용).

    ``today_kst`` (KST ``%Y-%m-%d``) 주입 시 today_usdt 기준일로 사용한다. 미지정이면
    ``datetime.now(KST)``. build_crypto_dashboard_state 가 build_pnl_summary 와 동일한
    today_kst 를 주입해 status.today_usdt 와 pnl.today_realized_pct 의 "오늘" 기준일이
    한 호출 안에서 일치하도록 한다(두 now() 호출이 자정을 가로지르는 불일치 차단).
    """
    trades: list = []
    daily: dict = {}
    daily_count: dict = {}

    modes = _active_modes(paths.env_path)
    if "paper" in modes:
        _parse_order_log(paths.log_paper, "paper", trades, daily, daily_count)
    if "virtual" in modes:
        _parse_order_log(paths.log_virtual, "virtual", trades, daily, daily_count)

    # 2026-06-01 fix (PnL 정합): 일별 실현손익 집계를 reconstructor SSOT(IMP-229/280)로
    # 통일. 기존 order-log per-fill 집계(_parse_order_log)는 롱 진입 수수료 누락(line 434)
    # + fill-ts 편차로 손실을 과소표시 → 텔레그램 /status(reconstructor full-net)와 괴리
    # (누적 -370 vs 실제 -481). trade_log(=paired_log) 기반 close_ts 일별 net(진입+청산
    # 수수료 전부 반영)으로 daily/daily_count 덮어씀. recent_trades(개별 fill 표시)는
    # order-log 유지. reconstructor 실패/빈 결과면 order-log daily 유지(무회귀 fallback).
    # win_rate/거래수도 동일 SSOT(round-trip) 로 통일 — order-log fill 기준이면 PnL 과
    # 정의 불일치(거래수=fill, PnL=round-trip). None 이면 아래에서 order-log fallback.
    recon_n_closed: Optional[int] = None
    recon_wins: Optional[int] = None
    recon_positions: Optional[List[Any]] = None  # per-engine net-R SSOT 용 (실패 시 None→gross fallback)
    # IMP-355: 시각화 전용 연속 곡선용 full-venue(testnet+paper) 일별 집계. None 이면 paper-only fallback.
    daily_full: Optional[dict] = None
    daily_count_full: Optional[dict] = None
    curve_transition_date: Optional[str] = None  # testnet→paper 경계(첫 paper 청산 KST 날짜) — V3 마커용
    try:
        from trade.learn.position_reconstructor import reconstruct_positions
        from trade.learn.ledger_venue import resolve_active_venue, filter_trades_by_venue
        _raw_all = (
            json.loads(paths.paired_log.read_text(encoding="utf-8"))
            if paths.paired_log.exists() else []
        )
        _active_venue = resolve_active_venue(paths.env_path)
        # IMP-354: active venue 만(paper 활성 시 closed net-R/win_rate/epoch 에 과거 binance_virtual 미혼입).
        _raw_tl = (
            filter_trades_by_venue(_raw_all, _active_venue)
            if isinstance(_raw_all, list) else _raw_all
        )
        if isinstance(_raw_tl, list) and _raw_tl:
            _recon = reconstruct_positions(_raw_tl)
            recon_positions = _recon.positions
            _rd, _rc, _wins = _daily_buckets_from_positions(_recon.positions)
            # IMP-368: 미청산 부분익절 실현분을 일별 net 에 가산(누적 수익실현 반영). closed
            # cohort(win_rate/거래수/per-engine/학습)는 불변 — _rc/_wins/recon_positions 미변경.
            if _realized_include_partials_enabled():
                _add_open_partials_to_daily(_rd, _recon.open_partials)
            if _rd:
                # paper-clean 일별 net (today_usdt/total_usdt 헤드라인 + win_rate/거래수 SSOT)
                daily = _rd
                daily_count = _rc
                recon_n_closed = len(_recon.positions)
                recon_wins = _wins
        # IMP-355: status.daily 누적선 + growth 곡선을 전 venue(필터 미적용) 로 연속화(시각화 전용).
        # 학습/per-engine net-R/win_rate 는 위 paper-clean(recon_positions/daily) 그대로 — 오염 차단(IMP-354).
        if _continuous_curve_enabled() and isinstance(_raw_all, list) and _raw_all:
            _recon_all = reconstruct_positions(_raw_all)
            _rdf, _rcf, _ = _daily_buckets_from_positions(_recon_all.positions)
            # IMP-368: 연속곡선(전 venue)에도 부분익절 실현분 가산 (헤드라인 daily 와 일관).
            if _realized_include_partials_enabled():
                _add_open_partials_to_daily(_rdf, _recon_all.open_partials)
            if _rdf:
                daily_full = _rdf
                daily_count_full = _rcf
                # 경계 = paper venue 첫 청산일(KST). testnet=binance_virtual/untagged.
                _paper_only = filter_trades_by_venue(_raw_all, "paper")
                if isinstance(_paper_only, list) and _paper_only:
                    _recon_paper = reconstruct_positions(_paper_only)
                    _pdates = sorted(
                        d for d in (_date_key_kst(p.close_ts) for p in _recon_paper.positions) if d
                    )
                    if _pdates:
                        curve_transition_date = _pdates[0]
    except Exception:  # noqa: BLE001 — 실패 시 order-log daily/win 유지(fallback, 무회귀)
        pass

    def _build_series(daily_map: dict, count_map: dict) -> list:
        cum = 0.0
        result = []
        for d in sorted(daily_map):
            cum += daily_map[d]
            result.append({
                "date": d,
                "pnl": round(daily_map[d], 4),
                "cumulative": round(cum, 4),
                "count": int(count_map.get(d, 0)),
            })
        return result

    if today_kst is None:
        today_kst = datetime.now(KST).strftime("%Y-%m-%d")
    # paper-clean series → total_usdt/today_usdt 헤드라인 + estimated balance fallback (성과 숫자).
    series = _build_series(daily, daily_count)
    total = series[-1]["cumulative"] if series else 0.0
    # IMP-355: 시각화 곡선 — full-venue 연속(없으면 paper series fallback = OFF/실패 시 기존 동작).
    series_viz = (
        _build_series(daily_full, daily_count_full or {})
        if daily_full else series
    )

    # IMP-354: entry_algorithms/recent_trades 도 active venue 만(상단 PnL/engines 와 일관).
    paired = _load_paired_trade_log(paths.paired_log, venue=resolve_active_venue(paths.env_path))
    enriched_trades = _enrich_trades_with_pairs(trades, paired)
    env = _load_crypto_env(paths.env_path)
    algorithm_inventory, algorithm_meta = _crypto_entry_algorithm_inventory(env, paths)
    entry_algorithms = _crypto_entry_algorithm_stats(paired, algorithm_inventory, recon_positions)
    algorithm_meta["observed_count"] = sum(
        1 for item in entry_algorithms
        if int(item.get("entry_count") or 0) > 0 or int(item.get("closed_trades") or 0) > 0
    )
    # 2026-06-01 fix: 거래수/승률도 reconstructor round-trip SSOT 로 통일 (PnL 과 동일 기준).
    # reconstructor 가용 시 round-trip(closed position) 기준, 아니면 order-log fill fallback.
    if recon_n_closed is not None:
        total_trade_count = recon_n_closed
        win_trade_count = recon_wins or 0
    else:
        total_trade_count = len(enriched_trades)
        win_trade_count = sum(1 for trade in enriched_trades if float(trade.get("net_pnl", 0.0) or 0.0) > 0)
    win_rate = round(win_trade_count / total_trade_count * 100.0, 1) if total_trade_count else 0.0

    try:
        starting_balance = float(env.get("STARTING_BALANCE_USDT", "10000"))
    except (TypeError, ValueError):
        starting_balance = 10000.0
    # IMP-353: paper venue 는 testnet API 대신 paper SSOT(positions_paper.json) 의 실현 현금.
    if not fetch_balance:
        current_balance = None
        balance_source = "estimated"
    elif _is_paper_broker(paths.env_path):
        current_balance = _fetch_paper_cash_balance(paths.project_root)
        balance_source = "paper_ssot"
    else:
        current_balance = _fetch_testnet_usdt_balance(paths.env_path)
        balance_source = "testnet_api"
    if current_balance is None:
        current_balance = starting_balance + total
        balance_source = "estimated"

    # Phase 3: 성장차트 시계열 (TWR/rolling net-R/underwater + BTC 벤치마크). 절대 USDT 곡선과
    # 별개로 "발전 중인가"를 본다. net-R 은 reconstructor SSOT, BTC 는 best-effort(없으면 생략).
    # IMP-355: TWR/underwater 는 series_viz(연속) 에서 파생 → 곡선 연속화 시 성장 패널도 자동 연속.
    # rolling net-R 은 recon_positions(paper-clean) 그대로 — 오염 testnet net-R 미혼입(IMP-354).
    from trade.learn.growth_metrics import build_growth
    btc_closes = _fetch_btc_daily_closes(series_viz, enabled=fetch_balance)
    growth = build_growth(series_viz, starting_balance, recon_positions or [], btc_closes_by_date=btc_closes)

    # Phase 4: epoch 성과 귀속 — in-place 변경(version_log flags) 단위로 net-R 비교 + 표본게이트.
    # 새 entry plugin 포함 플래그(분리형)는 epoch 안 끊음. 완전한 목록은 trade.strategy.registry 의
    # _CRYPTO_ENTRY_PLUGIN_FLAGS 가 SSOT다. bot.py 쪽 추가분을 여기서 다시 하드코딩하지 않는다.
    # 미인식 엔진은 epoch 절단되되 unclassified_flags 로 노출 → owner 가 재분류(안전망).
    from trade.learn.epoch_metrics import build_epochs
    from trade.learn.version_log import load_version_log
    _engine_enable_flags = tuple(flag for flag, _cls in _CRYPTO_ENTRY_PLUGIN_FLAGS)
    epochs = build_epochs(
        recon_positions or [], load_version_log(),
        engine_enable_flags=_engine_enable_flags,
    )

    return {
        "today_usdt": round(daily.get(today_kst, 0.0), 4),
        "total_usdt": total,
        "starting_balance": round(starting_balance, 4),
        "current_balance": round(current_balance, 4),
        "balance_source": balance_source,
        # IMP-355: 시각화 곡선은 full-venue 연속(series_viz). 헤드라인 숫자(today/total_usdt,
        # win_rate, 거래수)는 paper-clean(series/daily) — 오염 testnet net-R 미혼입(IMP-354).
        "daily": series_viz,
        # V3 마커용: testnet→paper 경계일(연속 곡선에 세로 가이드선) + 연속화 ON 여부.
        "daily_curve_meta": {
            "continuous": daily_full is not None,
            "transition_date": curve_transition_date,
        },
        "growth": growth,
        "epochs": epochs,
        "total_trade_count": total_trade_count,
        "win_trade_count": win_trade_count,
        "win_rate": win_rate,
        "entry_algorithms": entry_algorithms,
        "entry_algorithm_meta": algorithm_meta,
        # IMP-354: matched opener(entry_price≠None) 청산만 — orphan(진입가 없는 옛 order-log
        # 잔재)을 '진입→청산' 테이블에서 제외(혼선 차단). 단 paired trade_log 부재(order-log only)면
        # 전부 entry_price=None 이므로 그땐 전체 fallback(빈 테이블 방지).
        "recent_trades": sorted(
            ([t for t in enriched_trades if t.get("entry_price") is not None] or enriched_trades),
            key=lambda x: x["ts"], reverse=True,
        )[:30],
        "open_positions": build_open_positions(paths, fetch_prices=fetch_balance),
        "updated_at": _now_kst_iso(),
    }


# ─── analysis endpoints (pnl_server load_crypto_* 그대로) ────────────────────

def _read_crypto_jsonl_tail(path, limit: int = 500) -> Tuple[List[dict], dict]:
    """대시보드 관측용 JSONL tail reader. 파일 부재/손상 라인은 조용히 건너뛴다."""
    p = Path(path)
    meta = {
        "path": str(p),
        "exists": p.exists(),
        "total_lines": 0,
        "skipped_lines": 0,
        "mtime": None,
    }
    if not p.exists():
        return [], meta
    try:
        meta["mtime"] = _iso_from_epoch(p.stat().st_mtime)
    except OSError:
        pass
    rows: deque = deque(maxlen=max(1, limit))
    try:
        with p.open(encoding="utf-8") as fh:
            for line in fh:
                meta["total_lines"] += 1
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    meta["skipped_lines"] += 1
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError:
        meta["exists"] = False
        return [], meta
    return list(rows), meta


def _read_crypto_text_tail(path, limit: int = 1500) -> Tuple[List[str], dict]:
    p = Path(path)
    meta = {"path": str(p), "exists": p.exists(), "total_lines": 0, "mtime": None}
    if not p.exists():
        return [], meta
    try:
        meta["mtime"] = _iso_from_epoch(p.stat().st_mtime)
    except OSError:
        pass
    lines: deque = deque(maxlen=max(1, limit))
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                meta["total_lines"] += 1
                lines.append(line.rstrip("\n"))
    except OSError:
        meta["exists"] = False
        return [], meta
    return list(lines), meta


def _crypto_symbol_tier(symbol: str, paths: CryptoPaths) -> str:
    """CRYPTO_PROJECT symbol tier (tier_classifier.classify_symbol_tier)."""
    global _CRYPTO_TIER_FN
    sym = str(symbol or "").strip().upper()
    if not sym:
        return ""
    if _CRYPTO_TIER_FN is None and paths.tier_classifier.exists():
        try:
            spec = importlib.util.spec_from_file_location(
                "_crypto_project_tier_classifier", str(paths.tier_classifier),
            )
            if spec is not None and spec.loader is not None:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _CRYPTO_TIER_FN = getattr(mod, "classify_symbol_tier", None)
        except Exception:
            _CRYPTO_TIER_FN = False
    if callable(_CRYPTO_TIER_FN):
        try:
            return str(_CRYPTO_TIER_FN(sym) or "")
        except Exception:
            pass
    if sym == "BTCUSDT":
        return "btc"
    if sym in {"ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT"}:
        return "major_alt"
    return "small_alt"


def _crypto_queue_tier(row: dict, paths: CryptoPaths) -> str:
    tier = str(row.get("tier") or "").strip().lower()
    if tier in {"btc", "major_alt", "small_alt", "all"}:
        return tier
    symbol = str(row.get("symbol") or "").strip().upper()
    if symbol:
        return _crypto_symbol_tier(symbol, paths)
    text = " ".join(
        str(row.get(k) or "")
        for k in ("source", "env_var", "reasoning", "evidence")
    ).upper()
    if "SMALL_ALT" in text or "SMALLALT" in text:
        return "small_alt"
    if "MAJOR_ALT" in text or "MAJORALT" in text:
        return "major_alt"
    if "BTCUSDT" in text or re.search(r"\bBTC\b", text):
        return "btc"
    return "all"


def _crypto_runtime_log_path(env_path: Path) -> str:
    env = _load_crypto_env(env_path)
    return (
        os.environ.get("CRYPTO_LOG_FILE")
        or env.get("CRYPTO_LOG_FILE")
        or CRYPTO_DEFAULT_RUNTIME_LOG
    )


def _classify_journal_gate(event_type: str, payload: dict) -> Optional[str]:
    event_type = str(event_type or "").lower()
    reason = str(payload.get("reason", "") or "").lower()
    grade = str(payload.get("grade", "") or "").upper()
    if event_type == "signal_blocked":
        if grade == "C" or "c (block)" in reason:
            return "signal_grade_c"
        return "signal_blocked"
    if event_type == "duplicate_blocked":
        return "duplicate_blocked"
    if event_type == "seq_blocked":
        return "sequence_blocked"
    if "risk" in event_type and ("reject" in event_type or "block" in event_type):
        return "risk_gate"
    if "blocked" in event_type:
        return event_type
    return None


_SYMBOL_RE = re.compile(r"\b([A-Z0-9]{2,20}USDT)\b")
_SIDE_RE = re.compile(r"\b(long|short)\b", re.IGNORECASE)


def _extract_log_reason(line: str) -> str:
    if "—" in line:
        return line.rsplit("—", 1)[1].strip()
    if " - " in line:
        return line.rsplit(" - ", 1)[1].strip()
    return line.split(":", 1)[-1].strip()


def _classify_log_gate(line: str) -> Optional[dict]:
    lower = line.lower()
    gate = None
    reason = ""
    if "[alt_gate]" in line and (" block " in lower or " skip " in lower):
        reason = _extract_log_reason(line)
        gate = reason.split(":", 1)[0].strip() or "alt_gate"
    elif "[micro_gate]" in line and (" block " in lower or " skip " in lower):
        reason = _extract_log_reason(line)
        gate = "micro_gate"
    elif "[imp-020]" in lower and ("blocked" in lower or "skip" in lower):
        reason = _extract_log_reason(line)
        gate = "cross_engine_block"
    elif "entry blocked" in lower:
        reason = _extract_log_reason(line)
        gate = "entry_block"
    elif ("risk_engine" in lower or "risk gate" in lower) and ("blocked" in lower or "reject" in lower):
        reason = _extract_log_reason(line)
        gate = "risk_gate"
    elif "kill_switch" in lower and ("blocked" in lower or "reject" in lower):
        reason = _extract_log_reason(line)
        gate = "kill_switch"

    if not gate:
        return None
    symbol_match = _SYMBOL_RE.search(line)
    side_match = _SIDE_RE.search(line)
    ts_raw = line[:19] if len(line) >= 19 and re.match(r"\d{4}-\d{2}-\d{2}", line[:10]) else None
    ts = _to_kst_iso(ts_raw) if ts_raw else None
    return {
        "ts": ts,
        "gate": gate,
        "symbol": symbol_match.group(1) if symbol_match else "",
        "side": side_match.group(1).lower() if side_match else "",
        "score": None,
        "reason": _short_text(reason or gate, 180),
        "source": "runtime_log",
    }


def load_crypto_gates(paths: CryptoPaths, journal_limit: int = 2500, log_limit: int = 2500) -> dict:
    """Crypto 진입 차단/gate 현황 요약."""
    counts: Dict[str, int] = defaultdict(int)
    reasons: Dict[str, int] = defaultdict(int)
    symbols: Dict[str, int] = defaultdict(int)
    tiers: Dict[str, int] = defaultdict(int)
    recent: List[dict] = []

    rows, journal_meta = _read_crypto_jsonl_tail(paths.trade_journal, limit=journal_limit)
    for row in rows:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        gate = _classify_journal_gate(row.get("event_type", ""), payload)
        if not gate:
            continue
        reason = _short_text(payload.get("reason") or row.get("event_type") or gate, 180)
        symbol = str(payload.get("symbol", "") or "")
        tier = _crypto_symbol_tier(symbol, paths)
        counts[gate] += 1
        reasons[reason] += 1
        if symbol:
            symbols[symbol] += 1
        if tier:
            tiers[tier] += 1
        recent.append({
            "ts": _to_kst_iso(row.get("timestamp") or payload.get("ts") or ""),
            "gate": gate,
            "symbol": symbol,
            "tier": tier,
            "side": payload.get("side", ""),
            "score": payload.get("score"),
            "reason": reason,
            "source": "trade_journal",
        })

    log_path = _crypto_runtime_log_path(paths.env_path)
    log_lines, log_meta = _read_crypto_text_tail(log_path, limit=log_limit)
    seen_log_blocks: set = set()
    for line in log_lines:
        item = _classify_log_gate(line)
        if not item:
            continue
        key = (item.get("ts"), item.get("gate"), item.get("symbol"), item.get("side"), item.get("reason"))
        if key in seen_log_blocks:
            continue
        seen_log_blocks.add(key)
        gate = item["gate"]
        reason = item["reason"]
        symbol = item.get("symbol", "")
        tier = _crypto_symbol_tier(symbol, paths)
        counts[gate] += 1
        reasons[reason] += 1
        if symbol:
            symbols[symbol] += 1
        if tier:
            tiers[tier] += 1
        item["tier"] = tier
        recent.append(item)

    total = sum(counts.values())
    counts_list = [
        {
            "gate": gate,
            "count": count,
            "share_pct": round((count / total * 100.0), 1) if total else 0.0,
        }
        for gate, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    top_reasons = [
        {"reason": reason, "count": count}
        for reason, count in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
    ]
    top_symbols = [
        {"symbol": symbol, "tier": _crypto_symbol_tier(symbol, paths), "count": count}
        for symbol, count in sorted(symbols.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
    ]
    by_tier = [
        {
            "tier": tier,
            "count": count,
            "share_pct": round((count / total * 100.0), 1) if total else 0.0,
        }
        for tier, count in sorted(tiers.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    recent = list(reversed(recent[-40:]))

    return {
        "updated_at": _now_kst_iso(),
        "total_blocks": total,
        "counts": counts_list,
        "by_tier": by_tier,
        "top_reasons": top_reasons,
        "top_symbols": top_symbols,
        "recent": recent,
        "sources": {
            "trade_journal": journal_meta,
            "runtime_log": log_meta,
        },
    }


def load_crypto_ai_actions(paths: CryptoPaths, limit: int = 500) -> dict:
    rows, meta = _read_crypto_jsonl_tail(paths.ai_actions, limit=limit)
    by_action: Dict[str, dict] = defaultdict(lambda: {
        "count": 0, "confidence_sum": 0.0, "confidence_n": 0, "success": 0, "fallback": 0,
    })
    by_symbol: Dict[str, int] = defaultdict(int)
    by_tier: Dict[str, int] = defaultdict(int)
    dry_run_counts = {"true": 0, "false": 0}
    success_counts = {"true": 0, "false": 0}
    fallback_counts = {"true": 0, "false": 0}

    for row in rows:
        action = str(row.get("action") or "UNKNOWN")
        symbol = str(row.get("symbol") or "")
        tier = _crypto_symbol_tier(symbol, paths)
        confidence = row.get("confidence")
        success = bool(row.get("success"))
        fallback = bool(row.get("fallback"))
        dry_run = bool(row.get("dry_run"))

        by_action[action]["count"] += 1
        if confidence is not None:
            by_action[action]["confidence_sum"] += _safe_float(confidence)
            by_action[action]["confidence_n"] += 1
        if success:
            by_action[action]["success"] += 1
        if fallback:
            by_action[action]["fallback"] += 1
        if symbol:
            by_symbol[symbol] += 1
        if tier:
            by_tier[tier] += 1
        dry_run_counts[str(dry_run).lower()] += 1
        success_counts[str(success).lower()] += 1
        fallback_counts[str(fallback).lower()] += 1

    by_action_rows = []
    for action, agg in by_action.items():
        count = agg["count"]
        conf_n = agg["confidence_n"]
        by_action_rows.append({
            "action": action,
            "count": count,
            "avg_confidence": round(agg["confidence_sum"] / conf_n, 3) if conf_n else None,
            "success_rate": round(agg["success"] / count * 100.0, 1) if count else 0.0,
            "fallback_rate": round(agg["fallback"] / count * 100.0, 1) if count else 0.0,
        })
    by_action_rows.sort(key=lambda r: (-r["count"], r["action"]))

    recent = []
    for row in reversed(rows[-30:]):
        symbol = row.get("symbol") or ""
        recent.append({
            "ts": _to_kst_iso(row.get("ts") or ""),
            "symbol": symbol,
            "tier": _crypto_symbol_tier(symbol, paths),
            "action": row.get("action") or "",
            "executed": bool(row.get("executed")),
            "dry_run": bool(row.get("dry_run")),
            "success": bool(row.get("success")),
            "fallback": bool(row.get("fallback")),
            "confidence": row.get("confidence"),
            "reason": _short_text(row.get("reasoning") or row.get("reason") or "", 180),
            "risk_flags": row.get("risk_flags") if isinstance(row.get("risk_flags"), list) else [],
            "params": row.get("params") if isinstance(row.get("params"), dict) else {},
        })

    return {
        "updated_at": _now_kst_iso(),
        "total": len(rows),
        "by_action": by_action_rows,
        "by_tier": [
            {"tier": tier, "count": count}
            for tier, count in sorted(by_tier.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "by_symbol": [
            {"symbol": symbol, "tier": _crypto_symbol_tier(symbol, paths), "count": count}
            for symbol, count in sorted(by_symbol.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
        ],
        "dry_run": dry_run_counts,
        "success": success_counts,
        "fallback": fallback_counts,
        "recent": recent,
        "source": meta,
    }


def load_crypto_backtest_queue(paths: CryptoPaths, limit: int = 80) -> dict:
    rows, meta = _read_crypto_jsonl_tail(paths.backtest_queue, limit=max(limit, 300))
    status_counts: Dict[str, int] = defaultdict(int)
    tier_counts: Dict[str, int] = defaultdict(int)
    pending_ages: List[float] = []
    now = datetime.now(timezone.utc)

    for row in rows:
        status = str(row.get("status") or "unknown")
        status_counts[status] += 1
        tier_counts[_crypto_queue_tier(row, paths)] += 1
        if status == "pending":
            dt = _parse_iso_or_epoch(row.get("ts"))
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                pending_ages.append(max(0.0, (now - dt.astimezone(timezone.utc)).total_seconds() / 60.0))

    recent = []
    for row in reversed(rows[-limit:]):
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        tier = _crypto_queue_tier(row, paths)
        recent.append({
            "id": row.get("id") or "",
            "ts": _to_kst_iso(row.get("ts") or ""),
            "source": row.get("source") or "",
            "env_var": row.get("env_var") or "",
            "tier": tier,
            "current_value": row.get("current_value"),
            "suggested_value": row.get("suggested_value"),
            "confidence": row.get("confidence"),
            "status": row.get("status") or "unknown",
            "finished_at": _to_kst_iso(row.get("finished_at")) if row.get("finished_at") else None,
            "result": {
                "pf": result.get("pf"),
                "wr": result.get("wr"),
                "pnl": result.get("pnl"),
                "mdd": result.get("mdd"),
                "sharpe": result.get("sharpe"),
            } if result else None,
            "reasoning": _short_text(row.get("reasoning") or row.get("evidence") or "", 180),
        })

    return {
        "updated_at": _now_kst_iso(),
        "total": len(rows),
        "status_counts": [
            {"status": status, "count": count}
            for status, count in sorted(status_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "by_tier": [
            {"tier": tier, "count": count}
            for tier, count in sorted(tier_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "pending_count": status_counts.get("pending", 0),
        "oldest_pending_min": round(max(pending_ages), 1) if pending_ages else None,
        "recent": recent,
        "source": meta,
    }


def load_crypto_shadow_opportunities(paths: CryptoPaths, limit: int = 80) -> dict:
    rows, meta = _read_crypto_jsonl_tail(paths.shadow_trades, limit=max(limit, 1000))
    opportunities = [
        row for row in rows
        if row.get("shadow_kind") == "blocked_opportunity"
        or str(row.get("preset_name", "")).startswith("blocked_")
    ]
    by_source: Dict[str, int] = defaultdict(int)
    by_tier: Dict[str, int] = defaultdict(int)
    by_symbol: Dict[str, int] = defaultdict(int)
    closed = 0
    wins = 0
    total_pnl_pct = 0.0
    pnl_n = 0

    for row in opportunities:
        source = str(row.get("source") or "unknown")
        tier = str(row.get("tier") or _crypto_symbol_tier(row.get("symbol", ""), paths))
        symbol = str(row.get("symbol") or "")
        by_source[source] += 1
        by_tier[tier] += 1
        if symbol:
            by_symbol[symbol] += 1
        if row.get("status") == "closed":
            closed += 1
            pnl = _safe_float(row.get("would_pnl_pct"), 0.0)
            total_pnl_pct += pnl
            pnl_n += 1
            if pnl > 0:
                wins += 1

    recent = []
    for row in reversed(opportunities[-limit:]):
        symbol = str(row.get("symbol") or "")
        recent.append({
            "id": row.get("id") or "",
            "ts": _to_kst_iso(row.get("ts") or ""),
            "closed_at": _to_kst_iso(row.get("closed_at")) if row.get("closed_at") else None,
            "status": row.get("status") or "open",
            "source": row.get("source") or "",
            "block_reason": _short_text(row.get("block_reason") or "", 140),
            "symbol": symbol,
            "tier": row.get("tier") or _crypto_symbol_tier(symbol, paths),
            "side": row.get("side") or "",
            "score": row.get("score"),
            "entry": row.get("would_entry_price"),
            "exit": row.get("would_exit_price"),
            "pnl_pct": row.get("would_pnl_pct"),
            "close_reason": row.get("close_reason"),
        })

    return {
        "updated_at": _now_kst_iso(),
        "total": len(opportunities),
        "open": sum(1 for row in opportunities if row.get("status") == "open"),
        "closed": closed,
        "wins": wins,
        "win_rate": round(wins / closed * 100.0, 1) if closed else 0.0,
        "avg_pnl_pct": round(total_pnl_pct / pnl_n, 3) if pnl_n else 0.0,
        "by_source": [
            {"source": source, "count": count}
            for source, count in sorted(by_source.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "by_tier": [
            {"tier": tier, "count": count}
            for tier, count in sorted(by_tier.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "by_symbol": [
            {"symbol": symbol, "tier": _crypto_symbol_tier(symbol, paths), "count": count}
            for symbol, count in sorted(by_symbol.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
        ],
        "recent": recent,
        "source": meta,
    }


def _load_crypto_policy_lab_module(paths: CryptoPaths):
    global _CRYPTO_POLICY_LAB_MOD
    if _CRYPTO_POLICY_LAB_MOD is not None:
        return _CRYPTO_POLICY_LAB_MOD
    if not paths.policy_lab.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "_crypto_shadow_policy_lab", str(paths.policy_lab),
        )
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CRYPTO_POLICY_LAB_MOD = mod
        return mod
    except Exception:
        return None


def load_crypto_policy_lab(paths: CryptoPaths, limit: int = 5000) -> dict:
    rows, meta = _read_crypto_jsonl_tail(paths.shadow_trades, limit=limit)
    mod = _load_crypto_policy_lab_module(paths)
    if mod is None:
        return {
            "updated_at": _now_kst_iso(),
            "authority": "read_only_no_execution_change",
            "total": 0,
            "open": 0,
            "closed": 0,
            "wins": 0,
            "win_rate": 0.0,
            "avg_pnl_pct": 0.0,
            "criteria": {},
            "candidates": [],
            "keep_blocks": [],
            "observe": [],
            "by_symbol": [],
            "by_source": [],
            "next_actions": ["policy lab module unavailable"],
            "source": meta,
        }
    data = mod.analyze_blocked_opportunities(rows)
    data["source"] = meta
    data["module"] = str(paths.policy_lab)
    return data


def load_crypto_reviews(paths: CryptoPaths, limit: int = 30) -> dict:
    """IMP-094: trade_reviews.jsonl → 대시보드 매매 복기 패널."""
    reviews_path = paths.trade_reviews
    reviews: list = []
    if reviews_path.exists():
        try:
            with reviews_path.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        reviews.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            pass

    reviews = reviews[-limit:]
    for r in reviews:
        if isinstance(r, dict) and r.get("reviewed_at"):
            r["reviewed_at"] = _to_kst_iso(r.get("reviewed_at"))

    sig_agg: dict = defaultdict(lambda: {"n": 0, "pnl_sum": 0.0, "sq_sum": 0, "et_sum": 0})
    for r in reviews:
        sig = r.get("signal", "unknown")
        rv = r.get("review", {}) or {}
        sig_agg[sig]["n"] += 1
        sig_agg[sig]["pnl_sum"] += float(r.get("pnl", 0) or 0)
        try:
            sig_agg[sig]["sq_sum"] += int(rv.get("signal_quality_score", 0))
            sig_agg[sig]["et_sum"] += int(rv.get("exit_timing_score", 0))
        except (TypeError, ValueError):
            pass

    aggregate = []
    for sig, agg in sig_agg.items():
        n = agg["n"]
        aggregate.append({
            "signal": sig,
            "n": n,
            "total_pnl": round(agg["pnl_sum"], 4),
            "avg_signal_quality": round(agg["sq_sum"] / n, 1) if n else 0,
            "avg_exit_timing": round(agg["et_sum"] / n, 1) if n else 0,
        })
    aggregate.sort(key=lambda x: -x["n"])

    return {
        "reviews": reviews,
        "signal_aggregate": aggregate,
        "n_total": len(reviews),
        "updated_at": _now_kst_iso(),
    }


def build_crypto_analysis(paths: CryptoPaths) -> Dict[str, Any]:
    """7개 분석 endpoint data builder 묶음 → analysis 블록."""
    return {
        "gates": load_crypto_gates(paths),
        "ai": load_crypto_ai_actions(paths),
        "queue": load_crypto_backtest_queue(paths),
        "shadow": load_crypto_shadow_opportunities(paths),
        "policy_lab": load_crypto_policy_lab(paths),
        "reviews": load_crypto_reviews(paths),
    }


# ════════════════════════════════════════════════════════════════════════════
# 기존 system / diagnostics / alerts 로직 (유지 — 변경 없음)
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CryptoSystemStatus:
    loop_running: bool
    pid: Optional[int]
    cpu_pct: Optional[float]
    etime: Optional[str]
    state_age_min: Optional[float]     # 상태 파일 staleness (분)
    kill_switch_active: bool
    kill_switch_reason: Optional[str]
    kill_switch_mode: Optional[str]
    trading_mode: str
    active_preset: str
    updated_at_utc: Optional[str]


@dataclass(frozen=True)
class CryptoPnLSummary:
    balance_usdt: Optional[float]
    seed_usdt: Optional[float]
    cum_yield_pct: Optional[float]
    today_realized_pct: float
    total_realized_pct: float
    total_closed: int
    win_rate_pct: Optional[float]
    avg_r: Optional[float]
    open_positions: int


@dataclass(frozen=True)
class EngineStat:
    engine: str
    closed: int
    win_rate_pct: Optional[float]
    avg_pnl_pct: Optional[float]


@dataclass(frozen=True)
class CryptoDiagnostics:
    block_counts: Dict[str, int]            # event_type → count (journal, recent window)
    top_block_reasons: Tuple[Tuple[str, int], ...]
    shadow_block_by_source: Dict[str, int]  # alt_gate 등 source → count
    ghosted_pnl_pct: Optional[float]        # closed shadow would_net PnL 합 (놓친 EV)
    ghosted_count: int
    rs_leaders: Tuple[Dict[str, Any], ...]  # [{symbol,rank,percentile,vs_btc_pct}]
    mtf_skip_reasons: Dict[str, int]        # htf_misalign/low_rvol/... (log best-effort)
    regime_by_symbol: Dict[str, str]
    window_desc: str
    # IMP-278: geometry-무관 충실 edge (horizon 모드 closed shadow). None=표본 없음.
    mean_mfe_pct: Optional[float] = None        # 평균 최대 유리변동 (방향 edge 상한)
    mean_mae_pct: Optional[float] = None        # 평균 최대 불리변동
    mean_horizon_return_pct: Optional[float] = None  # 평균 horizon 종료 수익률
    horizon_sample_n: int = 0


@dataclass(frozen=True)
class HealthAlert:
    severity: str    # "critical" | "warning" | "info"
    code: str
    message: str


@dataclass(frozen=True)
class ReviewTrigger:
    """IMP-372: 데이터-게이트 검토 트리거. 누적 트레이드가 임계 도달 시 '검토 타이밍'."""
    code: str
    topic: str          # 사람이 읽는 검토 주제
    metric: str         # "total_closed" | "engine_max_closed" | "exit_reason_closed"
    threshold: int
    hint: str           # 검토 시 무엇을 할지 (스크립트/IMP)
    exit_reasons: Tuple[str, ...] = ()  # metric=="exit_reason_closed" 시 합산할 청산 사유


# IMP-372: 검토 트리거 레지스트리. 새 검토 주제는 여기 한 줄 추가하면 대시보드 '검토 대기열'
# 박스에 진행률 바 + ready 배지로 자동 표시된다. (데이터 N건 누적 → 어느 주제 검토 타이밍 알림)
REVIEW_TRIGGERS: Tuple[ReviewTrigger, ...] = (
    ReviewTrigger(
        "seq_rr_dynamic_phase2",
        "SEQ R:R 동적 문턱 (IMP-369 Phase 2)",
        "total_closed", 50,
        "regime_trend/volatility_zone별 실승률로 동적 문턱 검토 (scripts/analyze_mfe_path.py)",
    ),
    ReviewTrigger(
        "mfe_enforce_ready",
        "MFE giveback/조기청산 enforce (IMP-356~360)",
        "engine_max_closed", 30,
        "엔진별 표본 충분 — observe→enforce 임계 데이터 결정 (analyze_mfe_path.py / analyze_early_exit.py)",
    ),
    ReviewTrigger(
        "seq_floor_revisit",
        "SEQ 1.3 문턱 사후 검증 (IMP-369)",
        "total_closed", 40,
        "1.3 하향 후 모드분포/승률 변화 관측 — 추가 하향 또는 환원 판단",
    ),
    ReviewTrigger(
        "postexit_drift_enforce",
        "시간제한 연장(RUNNER) enforce — post-exit drift 표본 (IMP-356~360)",
        "exit_reason_closed", 30,
        "TIME_STOP post-exit favorable drift n≥30 → 연장이 이익(net) 늘리는지 결정 "
        "(scripts/analyze_early_exit.py --with-postexit)",
        exit_reasons=("TIME_STOP",),
    ),
)


def _exit_reason_counts(paired_log: Path) -> Dict[str, int]:
    """trade_log close 행의 exit_reason별 카운트 (전 venue, 네트워크 불필요).

    post-exit drift enforce 표본 누적 추적용 — analyze_early_exit 의 close 기준
    (exit_reason 존재 행)과 동일 의미. 대시보드 hot path 라 raw 카운트만(드리프트 fetch X).
    파일 부재/파싱 실패는 빈 dict (검토 대기열은 current=0 으로 안전 degrade).
    """
    try:
        raw = json.loads(Path(paired_log).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    rows = raw if isinstance(raw, list) else raw.get("trades", [])
    counts: Dict[str, int] = defaultdict(int)
    for t in rows:
        if isinstance(t, dict) and t.get("exit_reason"):
            counts[str(t["exit_reason"])] += 1
    return dict(counts)


def build_review_queue(
    *, total_closed: int, engine_closed: Optional[Dict[str, int]] = None,
    exit_reason_closed: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """IMP-372: 검토 트리거별 현재 진행률 + ready 여부. 대시보드 '검토 대기열' 박스용.

    metric:
      total_closed       → 총 청산 수 기준
      engine_max_closed  → 엔진별 최대 청산 수 기준 (한 엔진이라도 임계 도달 시 ready)
      exit_reason_closed → 트리거 exit_reasons 의 청산 사유별 카운트 합 기준
                           (post-exit drift enforce 표본 누적 추적)
    """
    em = engine_closed or {}
    erc = exit_reason_closed or {}
    max_engine, max_engine_n = max(em.items(), key=lambda kv: kv[1], default=(None, 0))
    out: List[Dict[str, Any]] = []
    for t in REVIEW_TRIGGERS:
        if t.metric == "engine_max_closed":
            current = int(max_engine_n)
            detail = f"최다 엔진 {max_engine}" if max_engine else "표본 없음"
        elif t.metric == "exit_reason_closed":
            current = int(sum(int(erc.get(r, 0)) for r in t.exit_reasons))
            detail = "+".join(t.exit_reasons) if t.exit_reasons else ""
        else:
            current = int(total_closed)
            detail = ""
        thr = max(1, int(t.threshold))
        out.append({
            "code": t.code,
            "topic": t.topic,
            "current": current,
            "threshold": int(t.threshold),
            "progress_pct": min(100.0, round(current / thr * 100.0, 1)),
            "ready": current >= t.threshold,
            "remaining": max(0, t.threshold - current),
            "detail": detail,
            "hint": t.hint,
        })
    return out


def newly_ready_review_items(
    review_queue: Iterable[Dict[str, Any]],
    already_alerted: Iterable[str],
) -> List[Dict[str, Any]]:
    """검토 대기열 중 ready=True 이고 아직 알림 안 보낸 항목만 반환 (code 기준).

    검토 타이밍 push 알림 fire-once 판정용 순수 함수 (I/O 없음 → 단위테스트 대상).
    ``already_alerted`` 에 든 code 는 제외 → 같은 트리거 반복 알림 방지.
    code 없는/ready 아닌 항목은 무시 (방어적 — 손상된 review_queue 도 안전 degrade).
    """
    seen = {str(c) for c in already_alerted}
    out: List[Dict[str, Any]] = []
    for it in review_queue:
        if not isinstance(it, dict):
            continue
        code = it.get("code")
        if it.get("ready") and code and str(code) not in seen:
            out.append(it)
    return out


# ─── pure builders (단위테스트 대상) ──────────────────────────────────────

def _closed_trades(trade_log: List[dict]) -> List[dict]:
    """pnl_pct/outcome 가 있는 청산 레코드만."""
    out = []
    for t in trade_log or []:
        if not isinstance(t, dict):
            continue
        if t.get("pnl_pct") is not None and t.get("outcome"):
            out.append(t)
    return out


def build_pnl_summary(
    trade_log: List[dict],
    *,
    seed_usdt: Optional[float],
    balance_usdt: Optional[float],
    open_positions: int,
    today_kst: Optional[str] = None,
) -> CryptoPnLSummary:
    # 승률·청산수·실현%는 position_reconstructor(repaired SSOT) 기준으로 산출한다.
    # 원본 trade_log 는 partial+final 청산을 *각각 독립 거래*로 기록해 승/패·표본을
    # 왜곡한다 → reconstructor 가 같은 포지션의 partial+final 을 1포지션으로 병합한다.
    # 이로써 매매현황 KPI(status.win_rate, 동일 reconstructor) 및 Telegram /status
    # full-net 과 승률이 일치한다. (과거: _closed_trades 기준이라 핵심진단 alert 승률이
    # 매매현황 KPI 와 불일치 — partial 중복집계로 부풀려짐.)
    # reconstructor 가 빈 결과면(합성 레코드/실패) legacy _closed_trades fallback (무회귀).
    positions = None
    try:
        from trade.learn.position_reconstructor import reconstruct_positions
        positions = reconstruct_positions(trade_log or []).positions
    except Exception:  # noqa: BLE001
        positions = None

    today = today_kst
    today_sum = 0.0
    total_sum = 0.0
    wins = 0
    r_vals: List[float] = []
    if positions:
        for p in positions:
            pnl = float(getattr(p, "pnl_pct", 0.0) or 0.0)
            total_sum += pnl
            # close_ts 를 KST 날짜로 환산 후 비교 (ISO 앞 10자 slice 는 +00:00 타임스탬프를
            # 하루 밀어 today_realized_pct 왜곡 → status.today_usdt 와 괴리). daily 집계와
            # 동일 _date_key_kst SSOT 라 두 지표 날짜 기준 일치.
            if today and _date_key_kst(getattr(p, "close_ts", "")) == today:
                today_sum += pnl
            # 승 정의 = net_pnl>0 (status.win_rate 와 정확히 동일 기준).
            if float(getattr(p, "net_pnl", 0.0) or 0.0) > 0:
                wins += 1
            # avg_r 은 net-R SSOT(r_multiple_net, fee 반영) 만 사용. gross r_multiple 은
            # 수수료 착시(예: +0.1% 익절 반복이 본전~마이너스인데 +로 보임) → 금지.
            # 학습신호(self_evolution/attribution)와 동일 기준. net 산출불가(SL無)면 표본 제외.
            r = getattr(p, "r_multiple_net", None)
            if isinstance(r, (int, float)):
                r_vals.append(float(r))
        n = len(positions)
    else:
        closed = _closed_trades(trade_log)
        for t in closed:
            pnl = float(t.get("pnl_pct") or 0.0)
            total_sum += pnl
            # primary(reconstructor) 경로와 동일 _date_key_kst SSOT — naive ts 를 KST 로
            # 일관 환산(과거 _parse_ts_kst_date 는 naive 를 UTC 로 가정해 primary 와 불일치).
            if today and _date_key_kst(t.get("ts")) == today:
                today_sum += pnl
            if str(t.get("outcome")) == "win":
                wins += 1
            # net-R SSOT 통일 (위 primary 경로와 동일). order-log close row 는 보통 net-R
            # 미보유 → avg_r=None(정직). gross r_multiple 을 net 으로 둔갑시키지 않음.
            r = t.get("r_multiple_net")
            if isinstance(r, (int, float)):
                r_vals.append(float(r))
        n = len(closed)
    win_rate = round(wins / n * 100.0, 1) if n else None
    avg_r = round(sum(r_vals) / len(r_vals), 3) if r_vals else None
    cum_yield = None
    if balance_usdt is not None and seed_usdt:
        cum_yield = round((balance_usdt / seed_usdt - 1.0) * 100.0, 2)
    return CryptoPnLSummary(
        balance_usdt=balance_usdt,
        seed_usdt=seed_usdt,
        cum_yield_pct=cum_yield,
        today_realized_pct=round(today_sum, 4),
        total_realized_pct=round(total_sum, 4),
        total_closed=n,
        win_rate_pct=win_rate,
        avg_r=avg_r,
        open_positions=open_positions,
    )


def build_engine_stats(trade_log: List[dict]) -> Tuple[EngineStat, ...]:
    # 엔진별 통계도 position_reconstructor(repaired SSOT)로 통일한다. 원본 trade_log 는
    # partial+final 청산을 *각각 독립 거래*로 기록해 엔진별 승률·평균PnL 을 왜곡한다
    # (build_pnl_summary 통합 승률이 reconstructor 로 통일된 것과 동일 근거). reconstructor
    # 가 같은 포지션의 partial+final 을 1포지션(CleanPosition.signal=엔진명)으로 병합 →
    # 엔진별 집계도 round-trip 단위. 미완결(opener.pair_id=None)·격리 포지션은 reconstructor
    # 가 제외(CLOSED 만 반환)하므로 자연히 빠진다.
    # reconstructor 가 빈 결과면(합성 레코드/실패) legacy _closed_trades fallback (무회귀).
    agg: Dict[str, Dict[str, Any]] = {}
    positions = None
    try:
        from trade.learn.position_reconstructor import reconstruct_positions
        positions = reconstruct_positions(trade_log or []).positions
    except Exception:  # noqa: BLE001
        positions = None

    if positions:
        for p in positions:
            eng = str(getattr(p, "signal", "") or "?")
            a = agg.setdefault(eng, {"n": 0, "wins": 0, "pnl": 0.0})
            a["n"] += 1
            a["pnl"] += float(getattr(p, "pnl_pct", 0.0) or 0.0)
            # 승 정의 = net_pnl>0 (build_pnl_summary / status.win_rate 와 정확히 동일 기준).
            if float(getattr(p, "net_pnl", 0.0) or 0.0) > 0:
                a["wins"] += 1
    else:
        for t in _closed_trades(trade_log):
            eng = str(t.get("signal") or "?")
            a = agg.setdefault(eng, {"n": 0, "wins": 0, "pnl": 0.0})
            a["n"] += 1
            a["pnl"] += float(t.get("pnl_pct") or 0.0)
            if str(t.get("outcome")) == "win":
                a["wins"] += 1
    out = []
    for eng, a in sorted(agg.items(), key=lambda kv: kv[1]["n"], reverse=True):
        out.append(EngineStat(
            engine=eng,
            closed=a["n"],
            win_rate_pct=round(a["wins"] / a["n"] * 100.0, 1) if a["n"] else None,
            avg_pnl_pct=round(a["pnl"] / a["n"], 4) if a["n"] else None,
        ))
    return tuple(out)


def build_diagnostics(
    *,
    journal_events: List[dict],
    shadow_records: List[dict],
    regime_by_symbol: Dict[str, str],
    rs_leaders: Tuple[Dict[str, Any], ...] = (),
    mtf_skip_reasons: Optional[Dict[str, int]] = None,
    window_desc: str = "recent",
) -> CryptoDiagnostics:
    block_counts: Dict[str, int] = {}
    reason_counts: Dict[str, int] = {}
    for ev in journal_events or []:
        et = ev.get("event_type") or ev.get("event")
        if not et or not str(et).endswith("blocked"):
            continue
        block_counts[et] = block_counts.get(et, 0) + 1
        reason = (ev.get("payload") or {}).get("reason")
        if reason:
            # 수치 제거해 사유 그룹화 (앞부분만)
            key = re.sub(r"[0-9.+\-]+", "#", str(reason))[:60]
            reason_counts[key] = reason_counts.get(key, 0) + 1

    shadow_by_source: Dict[str, int] = {}
    ghosted_sum = 0.0
    ghosted_n = 0
    mfe_vals: List[float] = []
    mae_vals: List[float] = []
    hr_vals: List[float] = []
    for s in shadow_records or []:
        src = str(s.get("source") or "?")
        shadow_by_source[src] = shadow_by_source.get(src, 0) + 1
        if s.get("status") == "closed":
            net = s.get("would_net_pnl_pct")
            if net is None:
                net = s.get("would_pnl_pct")
            if isinstance(net, (int, float)):
                ghosted_sum += float(net)
                ghosted_n += 1
            # IMP-278: horizon 모드 충실 edge (geometry 무관). horizon_return 있는 것만.
            hr = s.get("horizon_return_pct")
            if isinstance(hr, (int, float)):
                hr_vals.append(float(hr))
                if isinstance(s.get("mfe_pct"), (int, float)):
                    mfe_vals.append(float(s["mfe_pct"]))
                if isinstance(s.get("mae_pct"), (int, float)):
                    mae_vals.append(float(s["mae_pct"]))

    def _mean(xs: List[float]) -> Optional[float]:
        return round(sum(xs) / len(xs), 4) if xs else None

    top_reasons = tuple(sorted(reason_counts.items(), key=lambda kv: kv[1], reverse=True)[:8])
    return CryptoDiagnostics(
        block_counts=block_counts,
        top_block_reasons=top_reasons,
        shadow_block_by_source=shadow_by_source,
        ghosted_pnl_pct=round(ghosted_sum, 4) if ghosted_n else None,
        ghosted_count=ghosted_n,
        rs_leaders=tuple(rs_leaders),
        mtf_skip_reasons=dict(mtf_skip_reasons or {}),
        regime_by_symbol=dict(regime_by_symbol or {}),
        window_desc=window_desc,
        mean_mfe_pct=_mean(mfe_vals),
        mean_mae_pct=_mean(mae_vals),
        mean_horizon_return_pct=_mean(hr_vals),
        horizon_sample_n=len(hr_vals),
    )


def derive_health_alerts(
    system: CryptoSystemStatus,
    pnl: CryptoPnLSummary,
    diagnostics: CryptoDiagnostics,
    *,
    stale_min_threshold: float = 10.0,
    fill_divergence_measured: Optional[int] = None,
    fill_divergence_recalib_target: Optional[int] = None,
) -> Tuple[HealthAlert, ...]:
    """"뭘 손봐야 하는지" 도출 — 데이터 기반 규칙. (severity, code, message).

    IMP-337: fill_divergence_measured/recalib_target 전달 시, measured(괴리 기록 close 행 수)가
    재보정 임계 도달하면 "관측 조건 달성" info 알림 추가."""
    alerts: List[HealthAlert] = []

    if not system.loop_running:
        alerts.append(HealthAlert("critical", "loop_down", "봇 루프 미가동 — 프로세스 확인 필요"))
    if system.kill_switch_active:
        alerts.append(HealthAlert(
            "critical", "kill_switch",
            f"킬스위치 활성({system.kill_switch_mode}): {system.kill_switch_reason}",
        ))
    if system.state_age_min is not None and system.state_age_min > stale_min_threshold:
        alerts.append(HealthAlert(
            "warning", "stale_state",
            f"스캔 heartbeat {system.state_age_min:.1f}분 미갱신 (>{stale_min_threshold:.0f}분) — 스캔 정지 의심",
        ))

    # C-EXP: 대시보드 JSON export age (UI STALE>15m 와 동일 축) — scan heartbeat 와 별개.
    try:
        _export_age = getattr(system, "export_age_min", None)
        if _export_age is None:
            _export_age = getattr(system, "dashboard_age_min", None)
        if _export_age is not None and float(_export_age) > 15.0:
            alerts.append(HealthAlert(
                "warning", "export_stale",
                f"대시보드 export {float(_export_age):.1f}분 미갱신 (>15분) — export 루프/봇 가동 확인",
            ))
    except (TypeError, ValueError):
        pass

    # 매매 0건 + 차단 우세 → 진입이 게이트에 막히는 중
    fee_blk = diagnostics.block_counts.get("fee_edge_blocked", 0)
    seq_blk = diagnostics.block_counts.get("seq_blocked", 0)
    if pnl.today_realized_pct == 0.0 and pnl.open_positions == 0 and (fee_blk + seq_blk) > 0:
        alerts.append(HealthAlert(
            "warning", "entries_gated",
            f"금일 체결 0 — 진입이 게이트 차단 중 (fee_edge {fee_blk} / seq {seq_blk}). "
            f"TP 대비 수수료 또는 R:R 임계 점검",
        ))

    # 놓친 EV 가 양수면 게이트가 과하게 막는 신호
    if diagnostics.ghosted_pnl_pct is not None and diagnostics.ghosted_pnl_pct > 0.5:
        alerts.append(HealthAlert(
            "info", "ghosted_positive",
            f"차단된 기회 net EV +{diagnostics.ghosted_pnl_pct:.2f}% ({diagnostics.ghosted_count}건) — 게이트 과보수 검토",
        ))

    # 승률/표본
    if pnl.total_closed >= 20 and pnl.win_rate_pct is not None and pnl.win_rate_pct < 40.0:
        alerts.append(HealthAlert(
            "warning", "low_winrate",
            f"승률 {pnl.win_rate_pct:.0f}% (표본 {pnl.total_closed}) — 엔진/임계 점검",
        ))

    # IMP-337: fill↔trigger 괴리 임계(50bps) 재보정 표본 도달 = "관측 조건 달성" 알림.
    # measured(괴리 기록 close 행) 가 재보정 임계(기본 100) 이상이면 임계 재검토 권장.
    if (fill_divergence_measured is not None and fill_divergence_recalib_target
            and fill_divergence_measured >= fill_divergence_recalib_target):
        alerts.append(HealthAlert(
            "info", "fill_divergence_recalib_ready",
            f"fill↔trigger 괴리 재보정 표본 도달 (measured {fill_divergence_measured}건 "
            f"≥ {fill_divergence_recalib_target}) — 50bps 임계 재검토 권장 "
            f"(scripts/fill_divergence_report.py)",
        ))

    if not alerts:
        alerts.append(HealthAlert("info", "ok", "임계 알람 없음 — 정상 관측 중"))
    return tuple(alerts)


# ─── file readers (방어적) ────────────────────────────────────────────────

def _safe_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.debug("read json fail %s: %s", path, exc)
        return default


def _tail_jsonl(path: Path, limit: int) -> List[dict]:
    try:
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        out = []
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out
    except OSError as exc:
        logger.debug("read jsonl fail %s: %s", path, exc)
        return []


def _read_healthcheck(path: Path) -> Tuple[Optional[int], Optional[float], Optional[str], Optional[float]]:
    """healthcheck.log 마지막 블록 → (pid, cpu_pct, etime, state_age_min)."""
    try:
        if not path.exists():
            return None, None, None, None
        text = path.read_text(encoding="utf-8")[-2000:]
    except OSError:
        return None, None, None, None
    pid = cpu = etime = age = None
    m = re.search(r"PID\s+(\d+)\s*/\s*CPU\s+([\d.]+)%\s*/\s*etime\s+(\S+)", text)
    if m:
        pid = int(m.group(1))
        cpu = float(m.group(2))
        etime = m.group(3)
    m2 = re.search(r"상태 파일 갱신:\s*([\d.]+)분", text)
    if m2:
        age = float(m2.group(1))
    return pid, cpu, etime, age


def _dash_loop_stale_min() -> float:
    """IMP-354: loop_running 판정 임계(분). 봇 scan heartbeat 가 이보다 오래되면 '루프 정지'로 본다.
    봇 scan interval(기본 ~5분)의 약 2배 — 1회 jitter 는 정상, 2회 미스는 정지 의심. env 조정 가능."""
    try:
        v = float(os.getenv("CRYPTO_DASH_LOOP_STALE_MIN", "12"))
        return v if v > 0 else 12.0
    except (TypeError, ValueError):
        return 12.0


def _scan_age_min(scan_heartbeat) -> Optional[float]:
    """IMP-354 근본수정: 봇 자신의 scan heartbeat(_state.last_scan_at, ISO 문자열 또는 datetime)
    → 현재까지 경과(분). 외부 healthcheck.log 대신 이 신호로 loop_running 을 판정해, healthcheck
    프로세스 미가동 시 봇이 정상인데 '미가동' 오탐 나던 근본 원인을 제거한다. 파싱 실패/없음 → None."""
    if not scan_heartbeat:
        return None
    try:
        ts = scan_heartbeat
        if hasattr(ts, "isoformat") and not isinstance(ts, str):
            pass  # already datetime
        else:
            ts = datetime.fromisoformat(str(ts))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - ts).total_seconds() / 60.0)
    except (TypeError, ValueError):
        return None


def _read_regimes(regime_dir: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        if not regime_dir.is_dir():
            return out
        for f in regime_dir.glob("*.json"):
            d = _safe_json(f, {})
            name = (d.get("regime") or {}).get("name")
            if name:
                out[f.stem.upper()] = str(name)
    except OSError:
        pass
    return out


def _parse_rs_leaders_from_log(log_path: Optional[str]) -> Tuple[Tuple[Dict[str, Any], ...], Dict[str, int]]:
    """best-effort: 로그에서 최신 [IMP-276 RS] 리더 + [MTF-Swing-observe] skip 사유 집계."""
    leaders: Tuple[Dict[str, Any], ...] = ()
    skips: Dict[str, int] = {}
    if not log_path:
        return leaders, skips
    p = Path(log_path)
    if not p.exists():
        return leaders, skips
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")[-200000:]
    except OSError:
        return leaders, skips
    rs_lines = re.findall(r"\[IMP-276 RS\] leaders: ([^|]+)\|", text)
    if rs_lines:
        last = rs_lines[-1]
        parsed = []
        for m in re.finditer(r"([A-Z0-9]+USDT)\s+#(\d+)\(([\d.]+)p,vsBTC([+\-][\d.]+)%\)", last):
            parsed.append({
                "symbol": m.group(1), "rank": int(m.group(2)),
                "percentile": float(m.group(3)), "vs_btc_pct": float(m.group(4)),
            })
        leaders = tuple(parsed)
    for m in re.finditer(r"\[MTF-Swing-observe\] \S+ skip — (\w+)", text):
        k = m.group(1)
        skips[k] = skips.get(k, 0) + 1
    return leaders, skips


# ─── top-level producer ───────────────────────────────────────────────────

def _build_system_diagnostics(
    *,
    data_dir: str,
    reports_dir: str,
    journal_tail: int,
    shadow_tail: int,
    generated: str,
    today_kst: str,
    log_path: Optional[str],
    scan_heartbeat_iso: Optional[str] = None,
    runtime_pid: Optional[int] = None,
) -> Tuple[CryptoSystemStatus, CryptoPnLSummary, Tuple[EngineStat, ...], CryptoDiagnostics, Tuple[HealthAlert, ...]]:
    """기존 system/pnl/engines/diagnostics/alerts 블록 (trade_log/journal/shadow 기반)."""
    dd = Path(data_dir)
    rd = Path(reports_dir)

    # D-2(2026-06-28): ledger/learning/state/logs 재분류. dd=data_dir(=PROJECT_ROOT/data) 기준 subdir.
    trade_log = _safe_json(dd / "ledger" / "trade_log.json", [])
    if not isinstance(trade_log, list):
        trade_log = []
    # IMP-354: active venue 만(paper 활성 시 pnl/engine-stats/closed net-R 에 과거 binance_virtual 미혼입).
    from trade.learn.ledger_venue import resolve_active_venue, filter_trades_by_venue
    trade_log = filter_trades_by_venue(trade_log, resolve_active_venue(dd.parent / ".env"))
    journal = _tail_jsonl(dd / "ledger" / "trade_journal.jsonl", journal_tail)
    shadow = _tail_jsonl(dd / "learning" / "shadow_trades.jsonl", shadow_tail)
    kill = _safe_json(dd / "state" / "kill_switch.json", {}) or {}
    pos_state = _safe_json(dd / "state" / "position_state.json", {}) or {}
    regimes = _read_regimes(dd / "regime_state")
    hc_pid, cpu, etime, hc_state_age = _read_healthcheck(dd / "healthcheck.log")  # data/ 유지(외부 crontab writer)
    # IMP-354 근본수정: loop_running 을 봇 자신의 scan heartbeat 로 판정. 봇 export 가
    # _state.last_scan_at + pid 를 주입(runtime). 미주입(standalone/test) 시 healthcheck.log fallback.
    _scan_age = _scan_age_min(scan_heartbeat_iso)
    if _scan_age is not None:
        state_age = _scan_age
    else:
        state_age = hc_state_age
    pid = runtime_pid or hc_pid  # 봇 주입 실제 pid 우선(healthcheck.log stale pid 회피)
    rs_leaders, mtf_skips = _parse_rs_leaders_from_log(log_path or os.getenv("CRYPTO_LOG_FILE"))

    open_positions = len((pos_state.get("positions") or {})) if isinstance(pos_state, dict) else 0

    try:
        seed = float(os.getenv("STARTING_BALANCE_USDT", "5000"))
    except (TypeError, ValueError):
        seed = None

    system = CryptoSystemStatus(
        loop_running=(state_age is not None and state_age < _dash_loop_stale_min()),
        pid=pid, cpu_pct=cpu, etime=etime, state_age_min=state_age,
        kill_switch_active=bool(kill.get("active")),
        kill_switch_reason=kill.get("reason"),
        kill_switch_mode=kill.get("mode"),
        trading_mode=os.getenv("CRYPTO_TRADING_MODE", "unset"),
        active_preset=os.getenv("CRYPTO_ACTIVE_PRESET", "TRIPLE_CROWN"),
        updated_at_utc=generated,
    )
    pnl = build_pnl_summary(
        trade_log, seed_usdt=seed, balance_usdt=None,
        open_positions=open_positions, today_kst=today_kst,
    )
    engines = build_engine_stats(trade_log)
    diagnostics = build_diagnostics(
        journal_events=journal, shadow_records=shadow, regime_by_symbol=regimes,
        rs_leaders=rs_leaders, mtf_skip_reasons=mtf_skips,
        window_desc=f"journal tail {journal_tail} / shadow tail {shadow_tail}",
    )
    # IMP-337: fill↔trigger 괴리 임계 재보정 표본 도달 알림용 (measured close 행 수 vs 재보정 임계).
    from trade.learn.position_reconstructor import (
        count_measured_fill_divergence_rows,
        fill_divergence_recalib_min_samples,
    )
    alerts = derive_health_alerts(
        system, pnl, diagnostics,
        # IMP-354: stale 경고 임계를 loop_running 임계와 통일(10~12분 회색지대 — loop True 인데
        # stale 경고 뜨던 불일치 제거).
        stale_min_threshold=_dash_loop_stale_min(),
        fill_divergence_measured=count_measured_fill_divergence_rows(trade_log),
        fill_divergence_recalib_target=fill_divergence_recalib_min_samples(),
    )
    return system, pnl, engines, diagnostics, alerts


def build_chart_markers(paths: CryptoPaths, *, per_symbol_cap: int = 250) -> Dict[str, list]:
    """심볼별 진입/청산 마커 (캔들차트 오버레이용). trade_log.json paired 기반.

    {SYMBOL: [{ts, role(entry/exit), direction(LONG/SHORT), price, signal, note}]}.
    IMP-354: active venue 마커만(paper 활성 시 과거 binance_virtual 마커 제외).
    """
    from trade.learn.ledger_venue import resolve_active_venue
    paired = _load_paired_trade_log(paths.paired_log, venue=resolve_active_venue(paths.env_path))
    out: Dict[str, list] = {}
    for rec in paired.values():
        if not isinstance(rec, dict):
            continue
        sym = str(rec.get("symbol") or "").upper()
        if not sym:
            continue
        if _is_crypto_opener(rec):
            role = "entry"
        elif _is_crypto_closer(rec):
            role = "exit"
        else:
            continue
        try:
            price = float(rec.get("price") or 0.0)
        except (TypeError, ValueError):
            price = 0.0
        out.setdefault(sym, []).append({
            "ts": rec.get("ts"),
            "role": role,
            "direction": rec.get("direction"),
            "price": price,
            "signal": rec.get("signal"),
            "note": rec.get("note"),
        })
    for sym in list(out.keys()):
        out[sym] = sorted(out[sym], key=lambda m: m.get("ts") or "")[-per_symbol_cap:]
    return out


def build_changelog(paths: CryptoPaths, *, recent: int = 50) -> Dict[str, Any]:
    """변경일지(version_log) + build_id 별 매매 분포 → 대시보드 changelog 블록.

    renderer 가 성장차트 하단 ▲ 마커(배포 시점) + 변경일지 표 + build_id 별 진입수 표시.
    Phase 2 (project-pnl-attribution-overhaul). epoch 구간 비교는 Phase 4 별도.
    """
    from trade.learn.version_log import current_build_id, load_version_log

    entries = load_version_log()
    # build_id 별 진입(opener) 수 — open+close 양쪽이 stamp 되므로 opener 만 세어 중복 차단.
    counts: Dict[str, int] = {}
    try:
        raw = (
            json.loads(paths.paired_log.read_text(encoding="utf-8"))
            if paths.paired_log.exists() else []
        )
        if isinstance(raw, list):
            for row in raw:
                if isinstance(row, dict) and _is_crypto_opener(row):
                    bid = str(row.get("build_id") or "")
                    counts[bid] = counts.get(bid, 0) + 1
    except (OSError, json.JSONDecodeError):
        pass

    return {
        "current_build_id": current_build_id(),
        "entries": [
            {
                "build_id": e.get("build_id"),
                "date": e.get("date"),
                "ts": e.get("ts"),
                "note": e.get("note"),
                "flags_changed": e.get("flags_changed") or [],
                "trade_count": counts.get(str(e.get("build_id") or ""), 0),
            }
            for e in entries[-recent:]
        ],
        # version_log 도입 이전/미stamp 매매 (귀속 불가) — 정직 표시.
        "unstamped_trade_count": counts.get("", 0) + counts.get("v-unset", 0),
    }


def build_gate_ab(paths: CryptoPaths, *, limit: int = 5000) -> Dict[str, Any]:
    """게이트 기회비용 A/B (Phase 5a) — blocked_opportunity 로 게이트 과/올바른차단 판정.

    shadow_trades 의 blocked_opportunity 차단 신호가 "진입했다면" net 손익을 게이트별로 집계.
    """
    from trade.infra.policy.gate_opportunity_cost import analyze_gate_opportunity_cost
    try:
        rows, _meta = _read_crypto_jsonl_tail(paths.shadow_trades, limit=limit)
    except Exception as exc:  # noqa: BLE001 — 보조 분석, 실패해도 대시보드 정상
        logger.warning("[gate_ab] shadow read fail-soft: %s", exc)
        rows = []
    return analyze_gate_opportunity_cost(rows)


def build_paired_ab(paths: CryptoPaths, *, limit: int = 8000) -> Dict[str, Any]:
    """Paired challenger A/B (Phase 5b) — 같은 캔들 challenger vs champion delta.

    challenger 미설정 시 0 페어(forward-looking). bot.py 라이브 훅이 paired_champion 을,
    shadow_preset_runtime 이 ab_preset 을 로깅하면 페어가 쌓인다.
    """
    from trade.infra.policy.paired_challenger import analyze_paired_challenger
    try:
        rows, _meta = _read_crypto_jsonl_tail(paths.shadow_trades, limit=limit)
    except Exception as exc:  # noqa: BLE001 — 보조 분석, 실패해도 대시보드 정상
        logger.warning("[paired_ab] shadow read fail-soft: %s", exc)
        rows = []
    return analyze_paired_challenger(rows)


def build_edge_observe(data_dir: str = "data") -> Dict[str, Any]:
    """IMP-377 신규 차별화 엣지(CrowdFade/SpotPerpCVD/MaxPainPin) baseline 누적 + 구조편향.

    동적 z-score 엔진은 심볼별 rolling 분포 대비 z 로만 발화 → 이 섹션이 (a) baseline 누적 깊이
    (n/288 = '데이터 쌓이는 중' 진행률) (b) 심볼별 구조편향(median = 그 심볼 리테일 만성 쏠림 —
    예: SOL +0.74 과롱, NEAR −0.34 과숏) (c) 발화준비(n≥20)를 보여준다. 페이퍼 데이터 누적 모니터.
    파일(divergence_baseline.json·cvd_divergence_baseline.json) 부재/손상 시 빈 섹션(graceful).
    """
    import statistics as _st
    _READY_N, _MAXLEN = 20, 288
    out: Dict[str, Any] = {"baselines": {}, "engines": {}}
    # 경로 SSOT(DATA_LAYER §5-D): writer(divergence_baseline.py)와 동일 해석 —
    # env override(conftest 테스트 격리) → settings.<X>_path. data_dir 는 baseline 위치 결정에
    # 더 쓰지 않음(D-2 폴더이동 시 settings 가 reader·writer 양쪽을 자동 추종 = split-brain 차단).
    for label, env_key, settings_path in (
        ("positioning", "CRYPTO_DIVERGENCE_BASELINE_PATH", Settings.divergence_baseline_path),
        ("cvd", "CRYPTO_CVD_BASELINE_PATH", Settings.cvd_divergence_baseline_path)):
        syms: Dict[str, Any] = {}
        try:
            with open(os.getenv(env_key, str(settings_path)), encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError):
            raw = {}
        if isinstance(raw, dict):
            for s, h in raw.items():
                vals = [float(v) for v in h if isinstance(v, (int, float))] if isinstance(h, list) else []
                if vals:
                    syms[s] = {
                        "n": len(vals),
                        "fill_pct": round(len(vals) / _MAXLEN * 100, 1),
                        "median": round(_st.median(vals), 4),
                        "ready": len(vals) >= _READY_N,
                    }
        out["baselines"][label] = syms

    def _on(flag: str, default: str = "1") -> bool:
        return os.environ.get(flag, default).strip().lower() not in ("0", "false", "no", "off", "")
    out["engines"] = {
        "CrowdFade": {"enabled": _on("CRYPTO_CROWD_FADE_ENABLED"), "group": "positioning",
                      "thesis": "군중↔스마트머니 LSR 괴리 동적 z fade"},
        "SpotPerpCVD": {"enabled": _on("CRYPTO_SPOT_PERP_CVD_ENABLED"), "group": "flow",
                        "thesis": "spot 흡수 vs perp 청산 CVD 괴리 동적 z fade"},
        "MaxPainPin": {"enabled": _on("CRYPTO_MAX_PAIN_PIN_ENABLED"), "group": "options",
                       "thesis": "Deribit max-pain 핀 자석 회귀 fade (BTC/ETH)"},
    }

    # would-action 카운트(reports/edge_observe.jsonl 전이 저널) — 엔진이 "몇 번 발화했을지"(today/total).
    # 엔진은 dormant(미enforce)지만 would-fire 빈도 = 엣지 활동성 신호(데이터 쌓이는 중 모니터).
    jpath = os.environ.get("CRYPTO_EDGE_OBSERVE_JOURNAL", str(Settings.edge_observe_path))  # 경로 SSOT (DATA_LAYER §5-D)
    today = (datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    would: Dict[str, Dict[str, int]] = {}
    confl: Dict[str, Dict[str, int]] = {}   # grade → {today,total}
    try:
        with open(jpath, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                is_today = str(r.get("ts", ""))[:10] == today
                rtype = str(r.get("type") or "would")   # 레거시(type 없음)=would
                if rtype == "confluence":
                    g = str(r.get("grade") or "?")
                    slot = confl.setdefault(g, {"today": 0, "total": 0})
                    slot["total"] += 1
                    if is_today:
                        slot["today"] += 1
                else:
                    eng = str(r.get("engine") or "?")
                    slot = would.setdefault(eng, {"today": 0, "total": 0,
                                                  "fade_long": 0, "fade_short": 0})
                    slot["total"] += 1
                    if is_today:
                        slot["today"] += 1
                    w = str(r.get("would") or "")
                    if w in ("fade_long", "fade_short"):
                        slot[w] += 1
    except (OSError, ValueError):
        pass
    out["would_actions"] = would
    out["confluence"] = confl
    return out


def _eqs_gauge(rr: Any) -> Optional[int]:
    """RR → 0~100 게이지(표시 전용). 밴드 경계 = 봇이 소비하는 SEQ 결정경계 단일 소스
    (SEQ_RR_ABS_MIN/SEQ_LIVE_RR_MIN/SEQ_RR_ENTER_NOW = grade_from_rr 밴드와 정합).
    env override 시 봇과 함께 이동 — 하드코딩 1.0/1.3/2.0 제거(0-A).
    """
    if rr is None:
        return None
    try:
        rr = float(rr)
    except (TypeError, ValueError):
        return None
    lo = SEQ_RR_ABS_MIN       # poor→weak (기본 1.0) · seq_thresholds 보장 >0
    mid = SEQ_LIVE_RR_MIN     # weak→fair (기본 1.3)
    hi = SEQ_RR_ENTER_NOW     # fair→good (기본 2.0) · seq_thresholds 보장 >0
    w_weak = mid - lo         # 밴드 폭(기본 0.3) — env 뒤집힘 시 div0/음수 방지
    w_fair = hi - mid         # 밴드 폭(기본 0.7)
    if rr < lo:
        return max(0, round(rr / lo * 40))                          # poor 0-40
    if rr < mid:
        return round(40 + (rr - lo) / w_weak * 15) if w_weak > 0 else 55   # weak 40-55
    if rr < hi:
        return round(55 + (rr - mid) / w_fair * 25) if w_fair > 0 else 80  # fair 55-80
    return min(100, round(80 + (rr - hi) / hi * 20))                # good 80-100


def _panel_action(scenario: Any, grade: Any, status: Any = None,
                  in_position: bool = False, *, has_plan: bool = False) -> str:
    """시나리오 × 자리품질 × 진입상태 → 표시용 추천 액션 (observe 합성, 매매 게이트 아님).

    2026-06-13 정합성: action 이 status(WAIT ENTRY/IN ZONE)·보유여부를 반영(그동안 시나리오×자리만
    봐서 zone 밖[WAIT ENTRY]인데 'ENTER (zone)' 모순 표시 + 보유 심볼도 신규 'ENTER' 표시되던 갭).
    - 보유중(in_position): 'HOLD (보유중)' — 중복가드로 신규진입 불가, 관리 대상.
    - enter-후보(A_hold+good/fair)는 status 로 분기: IN ZONE→'ENTER NOW' / WAIT ENTRY→'ARM (zone 대기)'
    - 2026-07-14: zone 도면(enter1) 없으면 ENTER 계열 금지 → 'NO PLAN'(거짓 안심 차단).
    """
    if in_position:
        return "HOLD (보유중)"
    if scenario == "C_break":
        return "AVOID"
    if scenario == "B_sweep":
        return "WAIT SWEEP"
    if scenario == "A_hold":
        if grade not in ("good", "fair"):
            return "WAIT RETEST"
        if not has_plan:
            return "NO PLAN"       # 도면 좌표 없음 — ENTER 위장 금지
        if status == "IN ZONE":
            return "ENTER NOW"
        if status == "WAIT ENTRY":
            return "ARM (zone 대기)"
        return "ARM (도면있음)"    # 좌표는 있으나 status 파생 실패 시 보수 표기
    return "WATCH"


def _btc_bias(conf: Any) -> Optional[Dict[str, Any]]:
    """btc_trend_confidence[-1,+1] → {dir, pct} (표시용 BTC 강세/약세 압축)."""
    if conf is None:
        return None
    try:
        c = float(conf)
    except (TypeError, ValueError):
        return None
    pct = round(abs(c) * 100)
    if c > 0.05:
        return {"dir": "bull", "pct": pct}
    if c < -0.05:
        return {"dir": "bear", "pct": pct}
    return {"dir": "neutral", "pct": pct}


def _zone_progress(current: Any, enter1: Any, enter2: Any) -> Optional[int]:
    """현재가가 진입 zone[enter1,enter2] 의 어디인가(0~100%). zone 밖이면 0 또는 100 clamp."""
    try:
        c, e1, e2 = float(current), float(enter1), float(enter2)
    except (TypeError, ValueError):
        return None
    lo, hi = min(e1, e2), max(e1, e2)
    if hi <= lo:
        return None
    return max(0, min(100, round((c - lo) / (hi - lo) * 100)))


def _entry_status(current: Any, enter1: Any, enter2: Any) -> str:
    """진입 zone 도달 여부 → WAIT ENTRY(아직) / IN ZONE(도달, 진입 후보)."""
    try:
        c, e1, e2 = float(current), float(enter1), float(enter2)
    except (TypeError, ValueError):
        return "—"
    lo, hi = min(e1, e2), max(e1, e2)
    return "IN ZONE" if lo <= c <= hi else "WAIT ENTRY"


def _hold_label(approaching: Any) -> str:
    """approach 방향 → A 시나리오의 의미('HOLD' 모호 해소)."""
    a = str(approaching or "").lower()
    if a == "support":
        return "지지 유지"
    if a == "resistance":
        return "저항 거부"
    return "구조 유지"


def _is_btc_symbol(symbol: Any) -> bool:
    return str(symbol or "").strip().upper() in ("BTCUSDT", "BTCUSD", "BTC")


# 관리 21결정 카탈로그 (POSITION_MGMT_REDESIGN §8) — 대시보드 사고 브리핑용 라벨.
# 상태: live=라이브 소비 · hard=안전불변 · defer=후속 · decline=설계상 미채택.
# ⚠️ 이것은 **수동 정적 표**이므로 코드 실상과 드리프트할 위험이 있다(도리 "대시보드=봇 사고의 거울").
#    → "verified": True 항목은 실배선 단위테스트(test_manage_catalog_representative_wiring_locked)로
#      status↔실코드 정합을 잠근다. 그 외 항목은 아래 SYNC_DATE 기준 수동 동기화이며, 렌더에
#      "수동 동기화(기준일)" 라벨을 노출해 주기적 실코드 대조 필요를 명시한다.
_MANAGE_CATALOG_SYNC_DATE = "2026-07-19"
_MANAGE_21_CATALOG: Tuple[Dict[str, Any], ...] = (
    # 2026-07-19 실배선 재검증(감사): id2 조기컷 defer→live(early_loss_cut default ON,
    #   position_monitor.py:1083 import+call), id12 계획 ladder defer→live(ladder/paper-resting/
    #   pending-maker 게이트 전부 default ON). id6·id19 는 position_monitor **밖**(scan.py·loops.py)
    #   에서 라이브 — "배선 위치 다름"이지 미배선 아님. defer를 live로 위장 금지·live를 defer로 방치 금지.
    {"id": "1", "name": "하드 SL / MAX_LOSS", "status": "hard"},
    {"id": "2", "name": "조기손절 early cut", "status": "live", "verified": True},
    {"id": "3", "name": "부분익절/조기익절", "status": "live"},
    {"id": "4", "name": "시간 청산 time-stop", "status": "live"},
    {"id": "5", "name": "thesis 무효화 청산", "status": "live"},
    {"id": "6", "name": "역신호 청산(2차신호)", "status": "live", "verified": True},
    {"id": "7", "name": "트레일 손절", "status": "live", "verified": True},
    {"id": "8", "name": "트레일 조임/보류", "status": "live"},
    {"id": "9", "name": "BE 이동 타이밍", "status": "live", "verified": True},
    {"id": "10", "name": "no-retreat(넓힘거부)", "status": "hard"},
    {"id": "11", "name": "불타기 pyramid", "status": "live", "verified": True},
    {"id": "12", "name": "2차진입(계획 ladder)", "status": "live", "verified": True},
    {"id": "13", "name": "부분 디레버(역conviction)", "status": "defer"},
    {"id": "14", "name": "heat/상관 캡", "status": "live"},
    {"id": "15", "name": "청산가 근접 디레버", "status": "decline"},
    {"id": "16", "name": "동적 TP 재설정", "status": "live", "verified": True},
    {"id": "17", "name": "부분청산 사다리 규모", "status": "live"},
    {"id": "18", "name": "펀딩 hold-cost", "status": "defer"},
    {"id": "19", "name": "이벤트 리스크 디레버", "status": "live"},
    {"id": "20", "name": "스타일 승격 scalp→swing", "status": "live"},
    {"id": "21", "name": "재진입(stop 후)", "status": "defer"},
)


def _safe_float_or_none(v: Any) -> Optional[float]:
    """좌표/옵셔널 수치 — 무효면 None (기본 _safe_float 과 구분, 이중정의 충돌 방지)."""
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _apply_open_position_as_plan(card: Dict[str, Any], pos: Dict[str, Any]) -> None:
    """보유 포지션 → 카드 도면 SSOT (in-place).

    대표님 2026-07-16: 보유 중이면 진입 전략·SL/TP 시나리오가 반드시 보여야 함.
    최신 스캔 entry_decision 이 zone 실패(NO PLAN)여도 **포지션 본체 좌표**로 덮어씀.
    """
    entry = _safe_float_or_none(pos.get("entry_price") or pos.get("avg_entry"))
    sl = _safe_float_or_none(pos.get("stop_loss"))
    tp1 = _safe_float_or_none(pos.get("take_profit_1"))
    tp2 = _safe_float_or_none(pos.get("take_profit_2"))
    # structural fallbacks on position record
    if sl is None:
        sl = _safe_float_or_none(pos.get("structural_invalidation") or pos.get("initial_stop_loss"))
    if tp1 is None:
        tp1 = _safe_float_or_none(pos.get("structural_exit_target"))
    if entry is not None:
        # 1차 = 보유 진입가. 큐에 이미 enter2 있으면 유지(2차 도면 소실 방지).
        card["enter1"] = entry
        card["pos_entry"] = entry
        card["entry_ref"] = entry
    # 포지션/원장에 2차 좌표가 있으면 부착(resting leg2·시나리오 메타)
    e2 = _safe_float_or_none(pos.get("enter2") or pos.get("leg2_price"))
    if e2 is not None:
        card["enter2"] = e2
    if sl is not None:
        card["sl"] = sl
    if tp1 is not None:
        card["tp1"] = tp1
    if tp2 is not None:
        card["tp2"] = tp2
    if pos.get("leg_policy"):
        card["leg_policy"] = pos.get("leg_policy")
    mark = _safe_float_or_none(pos.get("mark_price"))
    if mark is not None:
        card["current"] = mark
        card["pos_mark"] = mark
    side = str(pos.get("direction") or pos.get("side") or "").lower()
    if side in ("long", "short"):
        card["side"] = side
    elif side == "LONG":
        card["side"] = "long"
    elif side == "SHORT":
        card["side"] = "short"
    eng = pos.get("signal_engine") or pos.get("engine")
    if eng:
        card["engine"] = eng
        card["source_engine"] = eng
        card["pos_engine"] = eng
    style = pos.get("trade_style") or pos.get("entry_trade_style")
    if style:
        card["trade_style"] = style
    for k_src, k_dst in (
        ("scenario_id", "scenario_id"),
        ("scenario_type", "scenario_type"),
        ("scenario_type", "route_type"),
        ("strategy_id", "strategy_id"),
        ("leg_policy", "leg_policy"),
        ("entry_mode", "entry_mode"),
        ("confirm_mode", "confirm_mode"),
        ("observe_family", "observe_family"),
        ("exit_archetype", "exit_archetype"),
    ):
        v = pos.get(k_src)
        if v is not None and v != "":
            card[k_dst] = v
    card["plan_source"] = "open_position"
    card["empty_slot"] = False
    card["zs_ok"] = True
    card["zs_block_reason"] = None
    # stale scan NO PLAN 문구 잔재 제거용 플래그
    card["from_open_position"] = True


def _build_scenario_plan(row: Dict[str, Any]) -> Dict[str, Any]:
    """진입 전 시나리오 도면 브리핑 구조체 (1차/2차·평단·TP/SL·leg).

    좌표 없으면 has_plan=False. 매매 게이트 아님 — 표시 전용.
    """
    e1 = _safe_float_or_none(row.get("enter1"))
    e2 = _safe_float_or_none(row.get("enter2"))
    sl = _safe_float_or_none(row.get("sl"))
    tp1 = _safe_float_or_none(row.get("tp1"))
    tp2 = _safe_float_or_none(row.get("tp2"))
    side = str(row.get("side") or "").lower()
    leg = str(row.get("leg_policy") or "").lower()
    if not leg:
        leg = "scale_in" if e2 is not None else ("single" if e1 is not None else "")

    avg = None
    w1 = w2 = None
    if e1 is not None and e2 is not None and leg == "scale_in":
        try:
            from trade.execute.blended_avg_rr_gate import (
                blended_avg_entry,
                STATIC_BLENDED_LEG_WEIGHTS,
            )
            w1, w2 = STATIC_BLENDED_LEG_WEIGHTS
            avg = blended_avg_entry([(w1, e1), (w2, e2)])
        except Exception:
            w1, w2 = 0.5, 0.5
            avg = (e1 + e2) / 2.0
    elif e1 is not None:
        avg = e1
        w1, w2 = 1.0, 0.0

    risk_r = None
    if avg is not None and sl is not None and avg != sl:
        risk_r = abs(avg - sl)

    rr = None
    if avg is not None and sl is not None and tp1 is not None and risk_r and risk_r > 0:
        if side == "short":
            rr = round((avg - tp1) / risk_r, 3)
        else:
            rr = round((tp1 - avg) / risk_r, 3)

    # A-C3: 큐 상태 의미 (confirm.QUEUE_STATE_MEANING) — 표시 전용, 발주 무관
    q_state = str(row.get("queue_state") or row.get("state") or "").strip() or None
    q_meaning_ko = None
    q_role = None
    q_confirm_wait = None
    if q_state:
        try:
            from trade.strategy.scenario.confirm import state_meaning
            _sm = state_meaning(q_state)
            q_meaning_ko = _sm.get("ko")
            q_role = _sm.get("role")
            q_confirm_wait = _sm.get("confirm_wait")
        except Exception:
            q_meaning_ko = q_state

    cmode = str(row.get("confirm_mode") or "").strip() or None
    clevel = _safe_float_or_none(row.get("confirm_level"))

    return {
        "has_plan": e1 is not None and sl is not None,
        "side": side or None,
        "engine": row.get("engine"),
        "strategy_hint": row.get("engine"),
        "trade_style": row.get("trade_style"),
        "route_type": row.get("route_type") or row.get("scenario_type"),
        "observe_family": row.get("observe_family"),
        "exit_archetype": row.get("exit_archetype"),
        "entry_mode": row.get("entry_mode") or None,
        "leg_policy": leg or None,
        "queue_state": q_state,
        "queue_state_ko": q_meaning_ko,
        "queue_role": q_role,
        "confirm_wait": q_confirm_wait,
        "confirm_mode": cmode,
        "confirm_level": clevel,
        "enter1": e1,
        "enter2": e2,
        "avg_entry": avg,
        "leg1_weight": w1,
        "leg2_weight": w2,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "target_lo": _safe_float_or_none(row.get("target_lo")),
        "target_hi": _safe_float_or_none(row.get("target_hi")),
        "risk_per_unit": risk_r,
        "plan_rr": rr if rr is not None else _safe_float_or_none(row.get("eqs_rr")),
        "room_fav_r": _safe_float_or_none(row.get("room_fav_r")),
        "current": _safe_float_or_none(row.get("current")),
        "conditions": _plan_conditions(row),
        # OWNER E1: 밴드·무효·시나리오 귀속
        "entry_band1": row.get("entry_band1") if isinstance(row.get("entry_band1"), dict) else None,
        "entry_band2": row.get("entry_band2") if isinstance(row.get("entry_band2"), dict) else None,
        "force_at_edge": bool(row.get("force_at_edge", True)) if row.get("entry_band1") is not None else row.get("force_at_edge"),
        "invalidation": row.get("invalidation") if isinstance(row.get("invalidation"), dict) else None,
        "scenario_id": row.get("scenario_id") or None,
        "strategy_id": row.get("strategy_id") or None,
        "source_engine": row.get("source_engine") or row.get("engine"),
        "manage_tp_profile": row.get("manage_tp_profile") or None,
        "manage_trail_profile": row.get("manage_trail_profile") or None,
        "plan_rr_worst": _safe_float_or_none(row.get("plan_rr_at_full_fill_worst") or row.get("plan_rr_worst")),
    }


def _plan_conditions(row: Dict[str, Any]) -> List[str]:
    """진입 전 '이런 조건이면 들어간다' 서술 리스트 (관측 근거만)."""
    out: List[str] = []
    side = str(row.get("side") or "").upper()
    eng = row.get("engine") or "—"
    style = (row.get("trade_style") or "—").upper()
    out.append(f"전략/엔진 {eng} · 스타일 {style} · 방향 {side or '—'}")
    route = row.get("route_type") or row.get("scenario_type")
    if route:
        out.append(f"경로 타입 {route}" + (
            f" · family {row['observe_family']}" if row.get("observe_family") else ""
        ))
    qs = row.get("queue_state") or row.get("state")
    if qs:
        try:
            from trade.strategy.scenario.confirm import state_meaning
            _ko = state_meaning(str(qs)).get("ko") or qs
        except Exception:
            _ko = qs
        out.append(f"큐 {qs} ({_ko})")
    if row.get("confirm_mode"):
        out.append(f"확증모드 {row.get('confirm_mode')}" + (
            f" @ {row.get('confirm_level')}" if row.get("confirm_level") is not None else ""
        ))
    appr = row.get("approaching")
    char = row.get("appr_character")
    if appr:
        out.append(
            f"가격이 {appr} 근처"
            + (f" · 접근={char}" if char else "")
            + (f" · 예측={row.get('appr_predicts')}" if row.get("appr_predicts") else "")
        )
    e1, e2 = row.get("enter1"), row.get("enter2")
    leg = row.get("leg_policy") or ("scale_in" if e2 is not None else "single")
    if e1 is not None:
        if row.get("from_open_position") or row.get("plan_source") == "open_position":
            out.append(f"보유 진입가 @ {e1} (포지션 도면 SSOT)")
        elif leg == "scale_in" and e2 is not None:
            out.append(f"1차 진입 @ {e1} (leg1) → 2차 평단 @ {e2} (leg2, leg_policy=scale_in)")
        else:
            out.append(f"단일 진입 @ {e1} (leg_policy={leg or 'single'})")
    else:
        out.append("도면 좌표 없음 — 스캔 시나리오 미산출")
    if row.get("sl") is not None:
        _sl_lab = "포지션 SL" if (row.get("from_open_position") or row.get("plan_source") == "open_position") else "구조 SL"
        out.append(f"{_sl_lab} @ {row.get('sl')}" + (
            f" · TP1 @ {row.get('tp1')}" if row.get("tp1") is not None else ""
        ) + (f" · TP2 @ {row.get('tp2')}" if row.get("tp2") is not None else ""))
    dom = row.get("scenario_dominant")
    if dom:
        ph, pb = row.get("scenario_p_hold"), row.get("scenario_p_break")
        out.append(
            f"zone 확률 {dom}"
            + (f" (A={ph}, C={pb})" if ph is not None else "")
            + (" · sweep가능" if row.get("scenario_sweep") else "")
        )
    if row.get("eqs_grade"):
        out.append(f"자리품질 EQS {row.get('eqs_grade')} / score={row.get('eqs_score')}")
    return out


def _format_plan_brief(row: Dict[str, Any]) -> str:
    """한 블록 텍스트 브리핑 (UI pre 용)."""
    plan = row.get("plan") if isinstance(row.get("plan"), dict) else _build_scenario_plan(row)
    lines = [
        f"[시나리오 브리핑] {row.get('symbol')} · {plan.get('side') or '—'} · {plan.get('engine') or '—'}",
    ]
    if not plan.get("has_plan"):
        if row.get("in_position") or row.get("from_open_position"):
            lines.append("· 보유 중이나 포지션 SL/진입가 결측 — 원장 확인 필요.")
        else:
            lines.append("· 도면 없음 (enter1/SL 미산출) — 진입 시나리오 미완. 관측만.")
        _zbr = row.get("zs_block_reason")
        if _zbr and not row.get("from_open_position"):
            lines.append(f"· zone 실패 사유: {_zbr}")
        _ps = row.get("plan_source")
        if _ps:
            lines.append(f"· plan_source={_ps}" + (
                " (활성 큐 없음)" if _ps == "none" else ""
            ))
        for c in (plan.get("conditions") or [])[:4]:
            lines.append(f"· {c}")
        return "\n".join(lines)
    if row.get("from_open_position") or row.get("plan_source") == "open_position":
        lines.insert(1, "· 출처: 보유 포지션 도면 (스캔 NO PLAN 무시)")
    leg = plan.get("leg_policy") or "single"
    lines.append(f"· 경로: {plan.get('route_type') or '—'} · mode={plan.get('entry_mode') or '—'} · leg={leg}")
    # A-C3: 큐 상태 의미 + 확증 모드 (WATCH=도면만 · APPROACH=확증대기 · ENTER=무장)
    if plan.get("queue_state"):
        _qko = plan.get("queue_state_ko") or plan.get("queue_state")
        _cw = " · 확증 대기중" if plan.get("confirm_wait") else ""
        lines.append(f"· 큐 상태: {plan.get('queue_state')} ({_qko}){_cw}")
    if plan.get("confirm_mode"):
        _cl = plan.get("confirm_level")
        lines.append(
            f"· 확증: {plan.get('confirm_mode')}"
            + (f" @ { _cl }" if _cl is not None else "")
            + (" · 봉 retest-reclaim 후 무장" if plan.get("confirm_mode") == "retest_reclaim" else "")
        )
    _b1 = plan.get("entry_band1") if isinstance(plan.get("entry_band1"), dict) else None
    _b2 = plan.get("entry_band2") if isinstance(plan.get("entry_band2"), dict) else None
    _band1_s = (
        f" band[{_b1.get('best')}~{_b1.get('worst')}]" if _b1 and _b1.get("best") is not None else ""
    )
    _band2_s = (
        f" band[{_b2.get('best')}~{_b2.get('worst')}]" if _b2 and _b2.get("best") is not None else ""
    )
    lines.append(f"· 1차 진입 enter1 = {plan.get('enter1')}{_band1_s}")
    if plan.get("enter2") is not None and leg == "scale_in":
        lines.append(
            f"· 2차 진입 enter2 = {plan.get('enter2')}{_band2_s} "
            f"(가중 leg1={plan.get('leg1_weight')}, leg2={plan.get('leg2_weight')})"
        )
        lines.append(f"· 두 레그 체결 시 평단 ≈ {plan.get('avg_entry')}")
    else:
        lines.append("· 2차 진입 없음 (scale_in 대기/미합성)")
    _inv = plan.get("invalidation") if isinstance(plan.get("invalidation"), dict) else None
    _inv_s = f" ({_inv.get('kind')})" if _inv and _inv.get("kind") else ""
    lines.append(
        f"· SL/무효 = {plan.get('sl')}{_inv_s} · TP1 = {plan.get('tp1')}"
        + (f" · TP2 = {plan.get('tp2')}" if plan.get("tp2") is not None else "")
    )
    if plan.get("scenario_id") or plan.get("strategy_id"):
        lines.append(
            f"· sid={plan.get('strategy_id') or '—'} · scn={plan.get('scenario_id') or '—'} · eng={plan.get('source_engine') or plan.get('engine') or '—'}"
        )
    if plan.get("plan_rr") is not None:
        lines.append(f"· 계획 RR ≈ {plan.get('plan_rr')} (평단 기준)" + (
            f" · worst {plan.get('plan_rr_worst')}" if plan.get("plan_rr_worst") is not None else ""
        ) + (
            f" · room {plan.get('room_fav_r')}R" if plan.get("room_fav_r") is not None else ""
        ))
    if plan.get("force_at_edge"):
        lines.append("· FORCE_AT_EDGE=on (마지노선 강제진입)")
    if plan.get("manage_tp_profile") or plan.get("manage_trail_profile"):
        lines.append(
            f"· manage plan tp={plan.get('manage_tp_profile') or '—'} trail={plan.get('manage_trail_profile') or '—'}"
        )
    if plan.get("current") is not None and plan.get("enter1") is not None:
        lines.append(f"· 현재가 {plan.get('current')} → 1차까지 대기/도달 판정")
    lines.append("· 조건:")
    for c in (plan.get("conditions") or []):
        lines.append(f"  - {c}")
    return "\n".join(lines)


def _load_latest_would_manage(data_dir: str = "data") -> Dict[str, dict]:
    """would_manage_route.jsonl tail → symbol 최신 1건 (포지션 관리 사고 오버레이)."""
    path = Path(data_dir) / "observe" / "would_manage_route.jsonl"
    if not path.exists():
        # settings path fallback
        try:
            path = Path(Settings.would_manage_route_path)
        except Exception:
            return {}
    if not path.exists():
        return {}
    out: Dict[str, dict] = {}
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 1_500_000))
            chunk = fh.read().decode("utf-8", errors="replace")
        for ln in chunk.splitlines()[-2500:]:
            try:
                o = json.loads(ln)
            except json.JSONDecodeError:
                continue
            sym = str(o.get("symbol") or "").upper()
            if sym:
                out[sym] = o
    except OSError:
        return {}
    return out


def _build_manage_brief(
    row: Dict[str, Any],
    would: Optional[dict],
) -> Dict[str, Any]:
    """진입 후 관리 21 사고 브리핑 (보유 중일 때).

    would_manage_route 최신 레코드 + 카탈로그 합성. 매매 명령 아님.
    """
    items = []
    w = would or {}
    # map would_* hints to catalog ids (best-effort)
    active_hints = []
    if w.get("would_trail_sl") is not None or w.get("would_trail_mult"):
        active_hints.append(("7", "트레일 후보", w.get("would_trail_sl") or w.get("would_trail_mult")))
    if w.get("would_be_sl") is not None:
        active_hints.append(("9", "BE 후보", w.get("would_be_sl")))
    if w.get("would_time_cap_min") is not None:
        active_hints.append(("4", "시간캡", w.get("would_time_cap_min")))
    if w.get("would_time_extended"):
        active_hints.append(("4", "시간 연장 would", True))
    fav = w.get("fav_r")
    hold_m = w.get("hold_minutes")
    arch = w.get("archetype") or row.get("exit_archetype") or "—"

    for cat in _MANAGE_21_CATALOG:
        cid = cat["id"]
        hit = next((h for h in active_hints if h[0] == cid), None)
        items.append({
            "id": cid,
            "name": cat["name"],
            "status": cat["status"],
            # verified=True → status 가 실배선 단위테스트로 잠김. False/부재 → 수동 동기화(주기 대조 필요).
            "verified": bool(cat.get("verified")),
            "thinking": (
                f"would 활성: {hit[1]}={hit[2]}" if hit
                else (
                    "안전 하드 게이트(항상 우선)" if cat["status"] == "hard"
                    else (
                        "defer — 팔레트/인프라 대기" if cat["status"] == "defer"
                        else "모니터 중 (미발화 would)"
                    )
                )
            ),
            "active": bool(hit),
        })

    narrative = [
        f"보유 관리 모드 · archetype={arch}",
        f"fav_r={fav} · hold_min={hold_m} · mark={w.get('mark') or row.get('pos_mark') or row.get('current')}",
        f"진입가={w.get('entry_price') or row.get('pos_entry')} · side={w.get('side') or row.get('pos_side') or row.get('side')}",
    ]
    if w.get("would_trail_mult") is not None:
        narrative.append(
            f"트레일 mult would={w.get('would_trail_mult')} vs gen={w.get('gen_trail_mult')}"
        )
    if w.get("would_be_proof_r") is not None:
        narrative.append(
            f"BE proof_r would={w.get('would_be_proof_r')} → SL후보 {w.get('would_be_sl')}"
        )
    narrative.append(
        "lifecycle SEED→PROOF→TREND_ALIVE→EXHAUSTION (classify_state SSOT) 위에서 21결정 구동"
    )

    return {
        "in_position": True,
        "archetype": arch,
        "fav_r": fav,
        "hold_minutes": hold_m,
        "narrative": narrative,
        "decisions": items,
        "would_ts": w.get("ts"),
        "source": "would_manage_route" if w else "catalog_only",
        # 카탈로그 status 표는 수동 정적 표 — verified 항목만 실배선 테스트 잠금, 그 외는 기준일 수동 동기화.
        "catalog_sync": {
            "date": _MANAGE_CATALOG_SYNC_DATE,
            "note": "수동 동기화 정적 표 — ✓ 항목만 실배선 테스트 잠금, 그 외 주기 대조 필요",
        },
    }


def _thesis(row: Dict[str, Any], btc_bias: Optional[Dict[str, Any]]) -> list:
    """관측 신호 → 서술형 진입 논거(실제 수치). '왜/어디서/언제' 를 사람 언어로."""
    out = []
    appr = str(row.get("approaching") or "").lower()
    char = str(row.get("appr_character") or "")
    if appr in ("support", "resistance"):
        where = "지지" if appr == "support" else "저항"
        chk = {"orderly": "질서접근", "panic": "패닉접근"}.get(char, "")
        out.append(f"{where} 근처{(' ('+chk+')') if chk else ''}")
    if btc_bias:
        # BTC 본체: "BTC 약세" 라벨은 자기참조 오해 → 멀티TF 앵커 상태로 표기.
        # 알트: 기존대로 BTC 앵커 방향(베타 정렬 맥락).
        dir_ko = "약세" if btc_bias["dir"] == "bear" else (
            "강세" if btc_bias["dir"] == "bull" else "중립"
        )
        if _is_btc_symbol(row.get("symbol")):
            out.append(f"멀티TF {dir_ko} {btc_bias['pct']}% (앵커 자체)")
        else:
            out.append(f"BTC {dir_ko} {btc_bias['pct']}%")
    if row.get("liq_trap_in_path") is not None:
        out.append("청산자석 경로상(sweep 위험)" if row["liq_trap_in_path"] else "청산자석 경로밖")
    if row.get("mss_aligned"):
        out.append("구조전환(MSS) 정렬")
    rr = row.get("eqs_rr")
    if rr is not None:
        out.append(f"RR {rr}")
    return out


def _panel_reason(row: Dict[str, Any]) -> list:
    """관측 신호 → ✓/✗ 체크리스트('왜' 이 판단인가). 각 항목은 실제 기록된 boolean 근거.

    btc_thesis_aligned 의미(engine_profile):
      - 알트: 진입 side 가 BTC 멀티TF 앵커(confidence)와 같은 방향인가?
      - BTC 본체: 같은 공식이지만 *자기 멀티TF vs side* 라 'BTC 정렬' 라벨은 오해(자기=자기).
        → BTC 카드에는 이 항목을 빼고, 필요 시 '멀티TF 방향 정렬'로만 표시.
    """
    out = []
    if row.get("mss_aligned") is not None:
        out.append({"label": "MSS 정렬", "ok": bool(row["mss_aligned"])})
    if row.get("scenario_dominant"):
        out.append({"label": "지지/거부 우세", "ok": row["scenario_dominant"] == "A_hold"})
    if row.get("liq_trap_in_path") is not None:
        out.append({"label": "청산자석 경로밖", "ok": not row["liq_trap_in_path"]})
    if row.get("eqs_grade"):
        out.append({"label": "자리품질 양호", "ok": row["eqs_grade"] in ("good", "fair")})
    if row.get("btc_thesis_aligned") is not None:
        if _is_btc_symbol(row.get("symbol")):
            # 앵커 자신: 'BTC 정렬 ✗' 는 제품 오해. 카운터-멀티TF 진입 여부는 별 라벨.
            out.append({
                "label": "멀티TF 방향 정렬",
                "ok": bool(row["btc_thesis_aligned"]),
                "hint": "BTC 본체= side vs 자기 멀티TF conf (알트-BTC 베타 정렬 아님)",
            })
        else:
            out.append({"label": "BTC 정렬", "ok": bool(row["btc_thesis_aligned"])})
    return out


def _resolve_focus_symbols(focus_symbols: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """집중 관찰 심볼 슬롯 — A-F1 SSOT = observe_schema.resolve_focus_symbols."""
    from trade.strategy.scenario.observe_schema import resolve_focus_symbols as _rfs
    return _rfs(focus_symbols)


def _empty_focus_slot(sym: str, pos_by_sym: Dict[str, dict]) -> Dict[str, Any]:
    """집중 관찰 슬롯 placeholder — 최근 entry_decision 없어도 칸 유지(사고 대기 표시)."""
    from trade.strategy.scenario.observe_schema import empty_decision_schema
    card: Dict[str, Any] = {
        "symbol": sym,
        "side": None,
        "engine": None,
        "trade_style": None,
        "grade": None,
        "current": None,
        "enter1": None,
        "enter2": None,
        "sl": None,
        "tp1": None,
        "tp2": None,
        "scenario_dominant": None,
        "scenario_p_hold": None,
        "scenario_p_break": None,
        "scenario_sweep": None,
        "eqs_grade": None,
        "eqs_rr": None,
        "eqs_score": None,
        "zone_progress": None,
        "status": "스캔 대기",
        "action": "WATCH",
        "action_synthetic": True,   # 표시 합성 라벨(매매 미사용) — 계약 표식 일관성
        "empty_slot": True,
        "in_position": False,
        "thesis": ["집중 관찰 슬롯 — 최근 스캔 결정 없음(봇 스캔 후 채워짐)"],
        "reason": [],
        "hold_label": None,
        "btc_bias": None,
        # A-F1 decision 스키마 키 (빈 슬롯도 키 유지)
        "decision": empty_decision_schema(),
    }
    _pos = pos_by_sym.get(str(sym).upper())
    if _pos is not None:
        card["in_position"] = True
        card["pos_side"] = _pos.get("direction")
        card["pos_engine"] = _pos.get("signal_engine")
        card["pos_entry"] = _pos.get("entry_price")
        card["pos_mark"] = _pos.get("mark_price")
        card["pos_roe_pct"] = _pos.get("roe_pct")
        if card.get("pos_side"):
            card["side"] = str(card["pos_side"]).lower()
        if card.get("pos_engine"):
            card["engine"] = card["pos_engine"]
        card["status"] = "보유중"
        card["action"] = "HOLD (보유중)"
        card["empty_slot"] = False
        card["thesis"] = ["보유 포지션 교차참조 — 진입 도면=포지션 SSOT"]
        # 대표님 2026-07-16: 보유 중이면 스캔 없어도 enter1/SL/TP 시나리오 필수 표시
        _apply_open_position_as_plan(card, _pos)
        card["plan"] = _build_scenario_plan(card)
        card["plan_brief"] = _format_plan_brief(card)
        if card.get("plan") and card["plan"].get("has_plan"):
            card["plan"]["plan_source"] = "open_position"
    return card


def build_observe_panel(data_dir: str = "data", tail: int = 800,
                        open_positions: Optional[list] = None,
                        focus_symbols: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """진입 '생각 과정' 패널 (Phase E, 2026-06-13) — 최근 entry_decisions 의 observe 신호 집계.

    open_positions(status.open_positions): 보유 포지션 교차참조용(2026-06-13 정합성). 전달 시 이미
    보유 중인 심볼을 표식(in_position+pos_*) → observe 카드가 '보유중'을 알리고 action 을 HOLD 로 합성
    (중복가드로 신규진입 불가인 심볼을 새 ENTER 후보처럼 보이던 disconnect 해소). None=기존 동작.

    focus_symbols (2026-07-14): Settings.symbols(기본 6) 고정 슬롯 순서. 데이터 없어도 칸 유지 —
    대시보드 '종목 관찰' 페이지가 실시간 사고 과정을 심볼별 고정 보드로 본다.

    blueprint §0 대시보드: A/B/C 시나리오·EQS·Liquidity Trap·MSS·BTC 멀티-TF 추세를 한 패널로 surface
    (대표님 "왜 들고/진입하는지 보이게"). 순수 read-only(파일 없으면 빈 패널, fail-soft). 행동 무관 —
    dashboard.app 가 렌더. 모든 신호는 observe(소비자 0) → 표시는 측정 가시화지 매매 결정 아님.
    """
    focus = _resolve_focus_symbols(focus_symbols)
    # 보유 포지션 맵은 empty-slot / 본경로 공용(심볼 칸 유지 위해 조기 구성 가능).
    pos_by_sym_early: Dict[str, dict] = {}
    for p in (open_positions or []):
        try:
            psym = str((p or {}).get("symbol") or "").upper()
        except (AttributeError, TypeError):
            continue
        if psym:
            pos_by_sym_early[psym] = p

    def _empty_panel(note: str = "데이터 누적 대기") -> Dict[str, Any]:
        return {
            "n": 0, "scenario": {}, "scenario_pct": {}, "eqs_grade": {}, "eqs_good_count": 0,
            "liq_trap_in_path_rate": None, "mss_aligned_rate": None,
            "focus_symbols": list(focus),
            "by_symbol": [_empty_focus_slot(s, pos_by_sym_early) for s in focus],
            "by_symbol_extra": [],
            "note": note,
        }

    path = Path(data_dir) / "learning" / "entry_decisions.jsonl"  # D-2: learning 재분류
    if not path.exists():
        return _empty_panel("entry_decisions 없음 — 집중 슬롯만 표시")
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-tail:]
    except OSError:
        return _empty_panel("entry_decisions 읽기 실패")
    from trade.learn.entry_decision_codec import decode_record  # E: 슬림 context 복원
    rows = []
    for ln in lines:
        try:
            rows.append(decode_record(json.loads(ln)))  # v2 coded → full-key context (v1 passthrough)
        except (json.JSONDecodeError, ValueError):
            continue
    if not rows:
        return _empty_panel("entry_decisions 비어 있음 — 집중 슬롯만 표시")

    from collections import Counter, defaultdict
    scen = Counter()
    grade = Counter()
    trap_in = trap_tot = 0
    mss_al = mss_tot = 0
    # §7 매물대(VPVR v2) 사이드카 — 심볼별 HVN/LVN/POC 노드(대시보드 가격 사다리 오버레이). stale-safe.
    _vpvr_nodes: Dict[str, dict] = {}
    try:
        _vp_path = Path(Settings.vpvr_nodes_path)
        if _vp_path.exists():
            _vpvr_nodes = json.loads(_vp_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        _vpvr_nodes = {}
    per_sym: Dict[str, dict] = {}
    for r in rows:
        ctx = r.get("context") or {}
        sym = str(r.get("symbol") or "?")
        if ctx.get("scenario_dominant") is not None:
            scen[str(ctx["scenario_dominant"])] += 1
        if ctx.get("eqs_grade") is not None:
            grade[str(ctx["eqs_grade"])] += 1
        if ctx.get("liq_trap_in_path") is not None:
            trap_tot += 1
            trap_in += 1 if ctx.get("liq_trap_in_path") else 0
        if ctx.get("mss_aligned") is not None:
            mss_tot += 1
            mss_al += 1 if ctx.get("mss_aligned") else 0
        # latest-per-symbol 관찰칸(가장 최근 결정 = 리스트 끝) — Trade Thesis 8단계 데이터
        per_sym[sym] = {
            "symbol": sym,
            "side": r.get("side"),
            "engine": r.get("chosen_engine"),            # 엔진 공개(왜 들어가나)
            "trade_style": r.get("trade_style"),          # Style(어느 TF/스타일)
            "grade": r.get("grade"),
            "current": r.get("entry_price"),              # 최근 평가 시점가
            "enter1": ctx.get("zs_enter1"),               # 1차 진입 좌표
            "enter2": ctx.get("zs_enter2"),               # 2차(평단) 진입 좌표
            "sl": ctx.get("zs_structural_sl") if ctx.get("zs_structural_sl") is not None else r.get("stop_loss"),
            "tp1": ctx.get("zs_tp") if ctx.get("zs_tp") is not None else r.get("take_profit_1"),
            "tp2": ctx.get("zs_tp2") if ctx.get("zs_tp2") is not None else r.get("take_profit_2"),
            "leg_policy": ctx.get("zs_leg_policy") or None,
            "entry_mode": ctx.get("zs_entry_mode") or None,
            "scenario_type": ctx.get("zs_scenario_type") or ctx.get("scn_pa_route_type") or None,
            "observe_family": ctx.get("zs_observe_family") or None,
            "exit_archetype": ctx.get("zs_exit_archetype") or None,
            # C-ZS1: zone 도면 성공/실패 사유 (성공률 진단 · NO PLAN 원인)
            "zs_ok": ctx.get("zs_ok"),
            "zs_block_reason": ctx.get("zs_block_reason"),
            "plan_source": "journal_observe",  # C-Q: 큐 병합 전 기본; queue 덮으면 "queue"
            "target_lo": ctx.get("zs_target_lo"),
            "target_hi": ctx.get("zs_target_hi"),
            "scenario_dominant": ctx.get("scenario_dominant"),
            "scenario_p_hold": ctx.get("scenario_p_hold"),
            "scenario_p_break": ctx.get("scenario_p_break"),
            "scenario_sweep": ctx.get("scenario_sweep"),
            # PA route type (zone 시나리오 공장 경로 라벨) — A/B/C 확률과 별축.
            # 예: sweep_reclaim_long / breakout_retest_long / support_breakdown_short …
            "route_type": ctx.get("scn_pa_route_type") or ctx.get("zs_scenario_type") or None,
            "route_agrees": ctx.get("scn_pa_route_agrees"),
            "approaching": ctx.get("appr_approaching"),    # support/resistance → A 라벨
            "appr_character": ctx.get("appr_character"),
            "appr_predicts": ctx.get("appr_predicts"),
            "eqs_grade": ctx.get("eqs_grade"),
            "eqs_rr": ctx.get("eqs_rr"),
            "liq_trap_in_path": ctx.get("liq_trap_in_path"),
            "mss_aligned": ctx.get("mss_aligned"),
            "short_term_trend_align": ctx.get("short_term_trend_align_score"),
            "htf_trend_align": ctx.get("htf_trend_align_score"),
            # #dashboard(2026-06-14) price-ladder viz: S/R 절대가격 + 심볼 자체 추세 + 위치.
            "near_support": ctx.get("zone_support_price"),       # 단기 지지가
            "near_resistance": ctx.get("zone_resist_price"),     # 단기 저항가
            "vpvr": _vpvr_nodes.get(sym.upper()),                # §7 매물대: HVN/LVN/POC/VA 노드(가격 사다리 오버레이)
            "major_support": ctx.get("zone_major_support"),      # 큰 지지가(outer)
            "major_resistance": ctx.get("zone_major_resistance"),  # 큰 저항가(outer)
            "zone_position_in_range": ctx.get("zone_position_in_range"),  # 현재가 지지↔저항 사이 위치(0~1)
            # #dashboard v2: TF별 S/R(스윙) — 15m=band·1h=line·4h=chip/line 사다리.
            "sr_15m_sup": ctx.get("sr_15m_sup"), "sr_15m_res": ctx.get("sr_15m_res"),
            "sr_1h_sup": ctx.get("sr_1h_sup"), "sr_1h_res": ctx.get("sr_1h_res"),
            "sr_4h_sup": ctx.get("sr_4h_sup"), "sr_4h_res": ctx.get("sr_4h_res"),
            # #dashboard(2026-06-15): 15m S/R 실 zone 폭(lo/hi) — 렌더러 band 가 ±0.12% 고정 대신 실폭 색칠.
            "sr_15m_sup_lo": ctx.get("sr_15m_sup_lo"), "sr_15m_sup_hi": ctx.get("sr_15m_sup_hi"),
            "sr_15m_res_lo": ctx.get("sr_15m_res_lo"), "sr_15m_res_hi": ctx.get("sr_15m_res_hi"),
            # #dashboard(2026-06-15): TF별 prominence 상위 *구조* 레벨(nearest 미세스윙과 별개) — HTF 뭉침 해소.
            "sr_15m_sig_sup": ctx.get("sr_15m_sig_sup"), "sr_15m_sig_res": ctx.get("sr_15m_sig_res"),
            "sr_1h_sig_sup": ctx.get("sr_1h_sig_sup"), "sr_1h_sig_res": ctx.get("sr_1h_sig_res"),
            "sr_4h_sig_sup": ctx.get("sr_4h_sig_sup"), "sr_4h_sig_res": ctx.get("sr_4h_sig_res"),
            "trend_4h": ctx.get("trend_4h"),                     # 심볼 4h 추세(큰TF 배지)
            "trend_1h": ctx.get("trend_1h"),                     # 심볼 1h 추세(중간 다리 배지)
            "trend_15m": ctx.get("trend_15m"),                   # 심볼 15m 추세(진짜 단기 배지) — 4h·1h·15m 캐스케이드
            "room_fav_r": ctx.get("eqr_room_fav_r"),             # 다음 반대 zone 까지 room(R) — entry plan
            "btc_trend_1h": ctx.get("btc_trend_1h"),
            "btc_trend_4h": ctx.get("btc_trend_4h"),
            "btc_trend_1d": ctx.get("btc_trend_1d"),
            "btc_thesis_aligned": ctx.get("btc_thesis_aligned"),
            "btc_trend_confidence": ctx.get("btc_trend_confidence"),
        }
    # focus 슬롯 백필(2026-07-16): 최근 tail 창에 BNB 등 focus 심볼 결정이 없으면
    # 칸이 empty_slot(스캔 대기)로 떨어져 "관찰 안 함"처럼 보임. SOL 등 고빈도 심볼이
    # tail 을 잠식하는 구조 결함. focus 누락분만 더 깊은 창에서 최신 1건 복구(집계 scen/grade 불변).
    _focus_need = {
        str(s).upper() for s in focus
        if str(s).upper() not in {str(k).upper() for k in per_sym}
    }
    if _focus_need:
        _backfill_n = max(int(tail) * 20, 12_000)  # ~ tail×20, 하한 12k
        try:
            _more = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-_backfill_n:]
        except OSError:
            _more = []
        for _ln in reversed(_more):  # 최신 우선
            if not _focus_need:
                break
            try:
                _r = decode_record(json.loads(_ln))
            except (json.JSONDecodeError, ValueError, TypeError):
                continue
            _sym = str(_r.get("symbol") or "").upper()
            if _sym not in _focus_need:
                continue
            _ctx = _r.get("context") or {}
            per_sym[_sym] = {
                "symbol": _sym,
                "side": _r.get("side"),
                "engine": _r.get("chosen_engine"),
                "trade_style": _r.get("trade_style"),
                "grade": _r.get("grade"),
                "current": _r.get("entry_price"),
                "enter1": _ctx.get("zs_enter1"),
                "enter2": _ctx.get("zs_enter2"),
                "sl": (
                    _ctx.get("zs_structural_sl")
                    if _ctx.get("zs_structural_sl") is not None
                    else _r.get("stop_loss")
                ),
                "tp1": (
                    _ctx.get("zs_tp")
                    if _ctx.get("zs_tp") is not None
                    else _r.get("take_profit_1")
                ),
                "tp2": (
                    _ctx.get("zs_tp2")
                    if _ctx.get("zs_tp2") is not None
                    else _r.get("take_profit_2")
                ),
                "leg_policy": _ctx.get("zs_leg_policy") or None,
                "entry_mode": _ctx.get("zs_entry_mode") or None,
                "scenario_type": _ctx.get("zs_scenario_type") or _ctx.get("scn_pa_route_type") or None,
                "observe_family": _ctx.get("zs_observe_family") or None,
                "exit_archetype": _ctx.get("zs_exit_archetype") or None,
                "zs_ok": _ctx.get("zs_ok"),
                "zs_block_reason": _ctx.get("zs_block_reason"),
                "plan_source": "journal_observe_backfill",
                "target_lo": _ctx.get("zs_target_lo"),
                "target_hi": _ctx.get("zs_target_hi"),
                "scenario_dominant": _ctx.get("scenario_dominant"),
                "scenario_p_hold": _ctx.get("scenario_p_hold"),
                "scenario_p_break": _ctx.get("scenario_p_break"),
                "scenario_sweep": _ctx.get("scenario_sweep"),
                "route_type": _ctx.get("scn_pa_route_type") or _ctx.get("zs_scenario_type") or None,
                "route_agrees": _ctx.get("scn_pa_route_agrees"),
                "approaching": _ctx.get("appr_approaching"),
                "appr_character": _ctx.get("appr_character"),
                "appr_predicts": _ctx.get("appr_predicts"),
                "eqs_grade": _ctx.get("eqs_grade"),
                "eqs_rr": _ctx.get("eqs_rr"),
                "liq_trap_in_path": _ctx.get("liq_trap_in_path"),
                "mss_aligned": _ctx.get("mss_aligned"),
                "short_term_trend_align": _ctx.get("short_term_trend_align_score"),
                "htf_trend_align": _ctx.get("htf_trend_align_score"),
                "near_support": _ctx.get("zone_support_price"),
                "near_resistance": _ctx.get("zone_resist_price"),
                "vpvr": _vpvr_nodes.get(_sym),
                "major_support": _ctx.get("zone_major_support"),
                "major_resistance": _ctx.get("zone_major_resistance"),
                "zone_position_in_range": _ctx.get("zone_position_in_range"),
                "sr_15m_sup": _ctx.get("sr_15m_sup"), "sr_15m_res": _ctx.get("sr_15m_res"),
                "sr_1h_sup": _ctx.get("sr_1h_sup"), "sr_1h_res": _ctx.get("sr_1h_res"),
                "sr_4h_sup": _ctx.get("sr_4h_sup"), "sr_4h_res": _ctx.get("sr_4h_res"),
                "sr_15m_sup_lo": _ctx.get("sr_15m_sup_lo"), "sr_15m_sup_hi": _ctx.get("sr_15m_sup_hi"),
                "sr_15m_res_lo": _ctx.get("sr_15m_res_lo"), "sr_15m_res_hi": _ctx.get("sr_15m_res_hi"),
                "sr_15m_sig_sup": _ctx.get("sr_15m_sig_sup"), "sr_15m_sig_res": _ctx.get("sr_15m_sig_res"),
                "sr_1h_sig_sup": _ctx.get("sr_1h_sig_sup"), "sr_1h_sig_res": _ctx.get("sr_1h_sig_res"),
                "sr_4h_sig_sup": _ctx.get("sr_4h_sig_sup"), "sr_4h_sig_res": _ctx.get("sr_4h_sig_res"),
                "trend_4h": _ctx.get("trend_4h"),
                "trend_1h": _ctx.get("trend_1h"),
                "trend_15m": _ctx.get("trend_15m"),
                "room_fav_r": _ctx.get("eqr_room_fav_r"),
                "btc_trend_1h": _ctx.get("btc_trend_1h"),
                "btc_trend_4h": _ctx.get("btc_trend_4h"),
                "btc_trend_1d": _ctx.get("btc_trend_1d"),
                "btc_thesis_aligned": _ctx.get("btc_thesis_aligned"),
                "btc_trend_confidence": _ctx.get("btc_trend_confidence"),
                "stale_backfill": True,  # UI: 최근 tail 밖 복구분 표식
            }
            _focus_need.discard(_sym)
    # 보유 포지션 맵(symbol→pos) — ③ 교차참조용(전달 시).
    pos_by_sym: Dict[str, dict] = {}
    for p in (open_positions or []):
        try:
            psym = str((p or {}).get("symbol") or "").upper()
        except (AttributeError, TypeError):
            continue
        if psym:
            pos_by_sym[psym] = p
    # 관리 사고(would_manage_route) 최신 — 보유 심볼 브리핑용
    would_by_sym = _load_latest_would_manage(data_dir)
    # C-Q (2026-07-14): 활성 scenario_queue = 활성 도면 SSOT.
    # - 큐에 있는 심볼 → queue 좌표로 덮어쓰기 (from_queue / plan_source=queue)
    # - 큐에 없는 심볼 → journal zs 좌표 클리어 (빈 도면 정직; 관측 추정으로 ENTER 위장 금지)
    # - 큐만 있고 entry_decisions 없는 focus 심볼 → 슬롯 시드 후 병합
    _queue_syms: set = set()
    _queue_file_present = False
    try:
        _qpath = Path(data_dir) / "state" / "scenario_queue.json"
        if not _qpath.exists():
            _qpath = Path(Settings.scenario_queue_path) if hasattr(Settings, "scenario_queue_path") else _qpath
        _qraw = []
        if _qpath.exists():
            _queue_file_present = True
            _qraw = json.loads(_qpath.read_text(encoding="utf-8") or "[]")
        if not isinstance(_qraw, list):
            _qraw = []
        for _rec in _qraw:
            if not isinstance(_rec, dict):
                continue
            _qs = str(_rec.get("symbol") or "").upper()
            if not _qs:
                continue
            _queue_syms.add(_qs)
            _tgt = None
            for _k, _v in per_sym.items():
                if str(_k).upper() == _qs:
                    _tgt = _v
                    break
            if _tgt is None:
                # focus 안이면 빈 슬롯 시드(큐-only 활성 도면 표시)
                if _qs in {str(s).upper() for s in focus}:
                    _tgt = _empty_focus_slot(_qs, pos_by_sym)
                    per_sym[_qs] = _tgt
                else:
                    continue
            # queue 좌표 우선(실발주 도면)
            if _rec.get("enter1") is not None:
                _tgt["enter1"] = _rec.get("enter1")
            if _rec.get("enter2") is not None:
                _tgt["enter2"] = _rec.get("enter2")
            if _rec.get("structural_sl") is not None:
                _tgt["sl"] = _rec.get("structural_sl")
            if _rec.get("tp") is not None:
                _tgt["tp1"] = _rec.get("tp")
            if _rec.get("tp2") is not None:
                _tgt["tp2"] = _rec.get("tp2")
            if _rec.get("leg_policy"):
                _tgt["leg_policy"] = _rec.get("leg_policy")
            if _rec.get("entry_mode"):
                _tgt["entry_mode"] = _rec.get("entry_mode")
            if _rec.get("scenario_type"):
                _tgt["scenario_type"] = _rec.get("scenario_type")
                _tgt["route_type"] = _rec.get("scenario_type")
            if _rec.get("observe_family"):
                _tgt["observe_family"] = _rec.get("observe_family")
            if _rec.get("state"):
                _tgt["queue_state"] = _rec.get("state")
            if _rec.get("confirm_mode"):
                _tgt["confirm_mode"] = _rec.get("confirm_mode")
            if _rec.get("confirm_level") is not None:
                _tgt["confirm_level"] = _rec.get("confirm_level")
            # OWNER E1: queue → dashboard band/invalidation/ids
            if isinstance(_rec.get("entry_band1"), dict):
                _tgt["entry_band1"] = _rec.get("entry_band1")
            if isinstance(_rec.get("entry_band2"), dict):
                _tgt["entry_band2"] = _rec.get("entry_band2")
            if _rec.get("force_at_edge") is not None:
                _tgt["force_at_edge"] = _rec.get("force_at_edge")
            if isinstance(_rec.get("invalidation"), dict):
                _tgt["invalidation"] = _rec.get("invalidation")
            if _rec.get("scenario_id"):
                _tgt["scenario_id"] = _rec.get("scenario_id")
            if _rec.get("strategy_id"):
                _tgt["strategy_id"] = _rec.get("strategy_id")
            if _rec.get("engine"):
                _tgt["source_engine"] = _rec.get("engine")
            if _rec.get("manage_tp_profile"):
                _tgt["manage_tp_profile"] = _rec.get("manage_tp_profile")
            if _rec.get("manage_trail_profile"):
                _tgt["manage_trail_profile"] = _rec.get("manage_trail_profile")
            if _rec.get("plan_rr_at_full_fill_worst") is not None:
                _tgt["plan_rr_at_full_fill_worst"] = _rec.get("plan_rr_at_full_fill_worst")
            _tgt["from_queue"] = True
            _tgt["plan_source"] = "queue"
        # 큐 파일이 존재할 때만 “큐 없음 = 빈 도면” 정직화.
        # 파일 자체 없음 = 큐 미배선 환경 → journal_observe zs 유지(단위테스트·오프라인).
        if _queue_file_present:
            for _k, _v in list(per_sym.items()):
                if str(_k).upper() in _queue_syms:
                    continue
                _held = str(_k).upper() in pos_by_sym
                _v["enter1"] = None
                _v["enter2"] = None
                if not _held:
                    _v["sl"] = None
                    _v["tp1"] = None
                    _v["tp2"] = None
                _v["from_queue"] = False
                _v["plan_source"] = "none"
    except Exception:
        pass
    # 표시용 파생값 enrich(의사결정 순서: 시나리오→자리→진입상태→보유→액션→이유). 전부 grounded.
    for d in per_sym.values():
        d["eqs_score"] = _eqs_gauge(d.get("eqs_rr"))
        bb = _btc_bias(d.get("btc_trend_confidence"))
        d["btc_bias"] = bb
        # Trade Thesis 파생: zone 진행률·진입상태·A 라벨·서술 논거
        d["zone_progress"] = _zone_progress(d.get("current"), d.get("enter1"), d.get("enter2"))
        d["status"] = _entry_status(d.get("current"), d.get("enter1"), d.get("enter2"))
        # ③ 보유 포지션 교차참조 — 이미 보유 중이면 신규진입 불가(중복가드) → 표식 + 라이브 pos 정보.
        _pos = pos_by_sym.get(str(d.get("symbol") or "").upper())
        d["in_position"] = _pos is not None
        if _pos is not None:
            d["pos_side"] = _pos.get("direction")
            d["pos_engine"] = _pos.get("signal_engine")
            d["pos_entry"] = _pos.get("entry_price")
            d["pos_mark"] = _pos.get("mark_price")        # 라이브 mark(포지션 패널과 동일 소스)
            d["pos_roe_pct"] = _pos.get("roe_pct")
            # 근본 정합(2026-06-13): 보유 심볼의 status 는 *현실(보유중)* 을 반영한다. 그동안 status 가
            # 새 eval 의 현재가↔zone(WAIT ENTRY)을 보여줘 "보유중인데 WAIT ENTRY" 모순이었음 — eval 은
            # 중복가드로 발화 불가이므로 status=보유중 이 충실.
            d["status"] = "보유중"
            # 2026-07-16: 보유 중 도면 = 포지션 SSOT (scan NO PLAN/zone 실패로 덮지 않음)
            _apply_open_position_as_plan(d, _pos)
            if d.get("pos_side"):
                _ps = str(d["pos_side"]).lower()
                d["side"] = "long" if _ps in ("long", "buy") else (
                    "short" if _ps in ("short", "sell") else _ps
                )
            if d.get("pos_engine"):
                d["engine"] = d["pos_engine"]
            if d.get("pos_entry") is not None:
                d["entry_ref"] = d["pos_entry"]
        # ② action 이 status·보유여부·도면유무 반영.
        _has_plan = d.get("enter1") is not None and d.get("sl") is not None
        d["action"] = _panel_action(
            d.get("scenario_dominant"), d.get("eqs_grade"),
            status=d.get("status"), in_position=d["in_position"], has_plan=_has_plan,
        )
        # 명시 격리(도리 "대시보드=봇 사고의 거울"): action 라벨은 대시보드 측 표시 합성이지
        # 봇 매매 게이트가 아니다. 계약에 합성 표식을 실어 렌더가 "매매 미사용"을 노출하게 한다.
        d["action_synthetic"] = True
        d["reason"] = _panel_reason(d)
        d["hold_label"] = _hold_label(d.get("approaching"))
        d["thesis"] = _thesis(d, bb)
        d["plan"] = _build_scenario_plan(d)
        d["plan_brief"] = _format_plan_brief(d)
        # 보유 중 브리핑에 포지션 도면 출처 명시
        if d.get("from_open_position") and d.get("plan") and d["plan"].get("has_plan"):
            d["plan"]["plan_source"] = "open_position"
            _pb = d.get("plan_brief") or ""
            if "open_position" not in _pb and "보유 포지션 도면" not in _pb:
                d["plan_brief"] = (
                    "[보유 포지션 도면 SSOT]\n"
                    + _pb.replace("도면 없음 (enter1/SL 미산출) — 진입 시나리오 미완. 관측만.\n", "")
                    .replace("도면 좌표 없음 — zone_scenario 미산출(관측만, 발주 도면 미완)\n", "")
                )
        # A-F1: decision 스키마 부착 (archetype/style/sl_basis/planned_rr/confirm_*)
        try:
            from trade.strategy.scenario.observe_schema import build_decision_schema_fields
            d["decision"] = build_decision_schema_fields(d)
        except Exception:
            d["decision"] = None
        if d.get("in_position"):
            _sym_u = str(d.get("symbol") or "").upper()
            d["manage_brief"] = _build_manage_brief(d, would_by_sym.get(_sym_u))
        else:
            d["manage_brief"] = None
    scen_total = sum(scen.values())
    scenario_pct = ({k: round(v / scen_total * 100) for k, v in scen.items()}
                    if scen_total else {})
    # 집중 관찰 슬롯 핀(2026-07-14): Settings.symbols 순서로 고정 칸.
    # BTC 앵커: focus 에 포함되면 후보 없을 때 btc_observe.json 으로 합성.
    focus_set = {s.upper() for s in focus}
    if "BTCUSDT" in focus_set and "BTCUSDT" not in {str(k).upper() for k in per_sym}:
        _btc = _build_btc_anchor_card(data_dir, pos_by_sym)
        if _btc is not None:
            # 앵커 카드도 plan/manage 파생 동일 경로
            _bb = _btc_bias(_btc.get("btc_trend_confidence"))
            _btc["btc_bias"] = _bb
            _btc["plan"] = _build_scenario_plan(_btc)
            _btc["plan_brief"] = _format_plan_brief(_btc)
            if _btc.get("in_position"):
                _btc["manage_brief"] = _build_manage_brief(
                    _btc, would_by_sym.get("BTCUSDT"),
                )
            per_sym["BTCUSDT"] = _btc
    # 2026-07-16: 베이스(HTF) 캐시 부착 — 카드 본체. 유력 전략=기존 engine/plan 오버레이.
    try:
        from trade.observe.analysis.symbol_base_context import load_all_bases
        _bases = load_all_bases(list(focus), data_dir)
    except Exception:  # noqa: BLE001
        _bases = {}
    _ordered: list = []
    for sym in focus:
        key = next((k for k in per_sym if str(k).upper() == sym), None)
        if key is not None:
            card = per_sym[key]
        else:
            card = _empty_focus_slot(sym, pos_by_sym)
            # empty 슬롯도 보유 시 _apply 가 좌표를 채운 뒤 plan 파생
            card["plan"] = _build_scenario_plan(card)
            card["plan_brief"] = _format_plan_brief(card)
            if card.get("from_open_position") and card.get("plan") and card["plan"].get("has_plan"):
                card["plan"]["plan_source"] = "open_position"
            if card.get("in_position"):
                card["manage_brief"] = _build_manage_brief(
                    card, would_by_sym.get(sym),
                )
        # attach base + strategy overlay fields
        _b = _bases.get(str(sym).upper())
        if _b:
            card["base"] = _b
            card["empty_slot"] = False  # 베이스 있으면 관찰 중
            if card.get("current") is None and _b.get("mark_price"):
                card["current"] = _b.get("mark_price")
            if card.get("major_support") is None:
                card["major_support"] = _b.get("strong_support")
            if card.get("major_resistance") is None:
                card["major_resistance"] = _b.get("strong_resistance")
            if not card.get("vpvr") and _b.get("vpvr"):
                card["vpvr"] = _b.get("vpvr")
        else:
            card["base"] = None
        # 유력 전략 오버레이 (보유 중=포지션 도면 포함)
        _has_plan_ov = card.get("enter1") is not None and card.get("sl") is not None
        card["strategy_overlay"] = {
            "engine": card.get("engine") or card.get("source_engine"),
            "side": card.get("side"),
            "trade_style": card.get("trade_style"),
            "status": card.get("status"),
            "action": card.get("action"),
            "route_type": card.get("route_type") or card.get("scenario_type"),
            "enter1": card.get("enter1"),
            "sl": card.get("sl"),
            "tp1": card.get("tp1"),
            "tp2": card.get("tp2"),
            "plan_brief": card.get("plan_brief"),
            "plan_source": card.get("plan_source") or (
                "open_position" if card.get("from_open_position") else None
            ),
            "has_signal": bool(
                card.get("engine") or card.get("enter1") or card.get("from_open_position")
                or card.get("in_position")
            ),
            "has_plan": bool(_has_plan_ov),
            "from_open_position": bool(card.get("from_open_position")),
        }
        _ordered.append(card)
    # focus 밖 최근 결정은 extra(UI 기본 숨김 — 집중 보드 오염 방지)
    _extra = sorted(
        (d for sym, d in per_sym.items() if str(sym).upper() not in focus_set),
        key=lambda d: str(d.get("symbol") or ""),
    )
    from trade.strategy.scenario.observe_schema import OBSERVE_DECISION_SCHEMA_VERSION
    return {
        "n": len(rows),
        "decision_schema_version": OBSERVE_DECISION_SCHEMA_VERSION,  # A-F1
        "scenario": dict(scen),
        "scenario_pct": scenario_pct,            # 시장 레벨 시나리오 분포(%)
        "eqs_grade": dict(grade),
        "eqs_good_count": int(grade.get("good", 0)),
        "liq_trap_in_path_rate": round(trap_in / trap_tot, 3) if trap_tot else None,
        "mss_aligned_rate": round(mss_al / mss_tot, 3) if mss_tot else None,
        "focus_symbols": list(focus),
        "by_symbol": _ordered,
        "by_symbol_extra": _extra,
        "note": (
            "집중관찰=HTF 베이스(느리게)+유력전략 오버레이 · "
            "매매 결정 아님 · focus=Settings.symbols · A-F1"
        ),
    }


def _build_btc_anchor_card(data_dir: str, pos_by_sym: Dict[str, dict]) -> Optional[Dict[str, Any]]:
    """BTC 앵커 카드(항상 고정 표시) — data/btc_observe.json(봇 btc_multitf_state write) read.
    진입후보가 아니어도 '모든 코인의 기준'으로 BTC 추세·구조·가격을 상시 관찰 표시(observe-only, 매매 결정 무관).
    파일 없음/손상 → None(핀 생략, fail-soft). 보유 중이면 pos_* 표식."""
    try:
        # 경로 SSOT(DATA_LAYER §5-D): writer(bot_app/scan.py)와 동일 해석 —
        # env override(테스트 격리) → settings.btc_observe_path. data_dir 는 위치 결정에 더
        # 쓰지 않음(D-2 폴더이동 시 settings 가 reader·writer 양쪽 자동 추종 = split-brain 차단).
        p = Path(os.getenv("CRYPTO_BTC_OBSERVE_PATH", str(Settings.btc_observe_path)))
        if not p.exists():
            return None
        obs = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(obs, dict):
        return None
    tf = obs.get("per_tf_trend") if isinstance(obs.get("per_tf_trend"), dict) else {}
    conf = obs.get("trend_confidence")
    bb = _btc_bias(conf)
    card: Dict[str, Any] = {
        "symbol": "BTCUSDT", "side": None, "engine": "ANCHOR", "trade_style": "기준", "grade": None,
        "current": obs.get("mark_price"),
        "enter1": None, "enter2": None, "sl": None, "tp1": None, "tp2": None,
        "near_support": obs.get("nearest_support"), "near_resistance": obs.get("nearest_resistance"),
        "major_support": None, "major_resistance": None, "zone_position_in_range": None,
        "trend_15m": tf.get("15m"), "trend_1h": tf.get("1h"), "trend_4h": tf.get("4h"),
        "btc_trend_1h": tf.get("1h"), "btc_trend_4h": tf.get("4h"), "btc_trend_1d": tf.get("1d"),
        "btc_trend_confidence": conf, "btc_bias": bb,
        "eqs_rr": None, "eqs_grade": None, "eqs_score": None,
        "scenario_dominant": None, "scenario_p_hold": None, "scenario_p_break": None,
        "zone_progress": None, "in_position": False, "anchor": True,
    }
    _pos = pos_by_sym.get("BTCUSDT")
    if _pos is not None:
        card["in_position"] = True
        card["pos_side"] = _pos.get("direction")
        card["pos_engine"] = _pos.get("signal_engine")
        card["pos_entry"] = _pos.get("entry_price")
        card["pos_mark"] = _pos.get("mark_price")
        card["pos_roe_pct"] = _pos.get("roe_pct")
        if card["pos_side"]:
            card["side"] = str(card["pos_side"]).lower()
        card["status"] = "보유중"
        card["action"] = "HOLD (보유중)"
        _apply_open_position_as_plan(card, _pos)
    else:
        card["status"] = "기준(관찰)"
        card["action"] = "기준 관찰"
    card["action_synthetic"] = True   # 표시 합성 라벨(매매 미사용) — 계약 표식 일관성
    _dir = (bb or {}).get("dir")
    _bias_kr = "약세" if _dir == "bear" else ("강세" if _dir == "bull" else "중립")
    card["reason"] = ["모든 코인의 기준 — BTC 추세·구조 상시 관찰"]
    card["hold_label"] = None
    card["thesis"] = [f"BTC {_bias_kr} {(bb or {}).get('pct', '')}%", "앵커(기준) 고정 표시"]
    return card


_QSTATE_ORDER = {   # 상태 진행 정렬(진입 임박 우선): ENTER > RECLAIMED > APPROACH > BROKEN/RETEST > WATCH
    "enter_2": 0, "enter_1": 1, "reclaimed": 2, "approach_confirm": 3,
    "broken": 4, "retesting": 5, "watch": 6,
}
# 라이브 큐 이벤트 스토리(도면 생애) — producer=queue.py _journal(event 값 SSOT).
_LIVE_QUEUE_EVENTS = (
    "enqueue", "enqueue_replaced", "enqueue_suppressed", "enqueue_cooldown_skip", "transition",
)


def build_live_queue_panel(data_dir: str = "data", *, event_limit: int = 14) -> Dict[str, Any]:
    """라이브 시나리오 큐(지금 대기중) + 도면 생애 이벤트 + 조기 손실컷 저널 — 실시간 상세 패널.

    ① waiting: scenario_queue.json(활성 도면) 각 레코드 — 심볼·방향·스타일·아키타입·상태·좌표·score·TTL남음.
    ② events: scenario_transitions.jsonl tail 의 생애 이벤트(enqueue·transition·cooldown_skip·replaced·suppressed).
    ③ early_loss_cut: early_loss_cut.jsonl tail(관리층 L1 조기 손실컷 발동) — 관리 청산 사고 표면화.
    record-only(주문/상태 무영향)·fail-soft(파일 부재→빈 리스트)."""
    now = datetime.now(timezone.utc)
    waiting: List[dict] = []
    try:
        qpath = Path(data_dir) / "state" / "scenario_queue.json"
        if not qpath.exists() and hasattr(Settings, "scenario_queue_path"):
            qpath = Path(Settings.scenario_queue_path)
        recs = json.loads(qpath.read_text(encoding="utf-8") or "[]") if qpath.exists() else []
        if not isinstance(recs, list):
            recs = []
        for r in recs:
            if not isinstance(r, dict):
                continue
            _ttl = _safe_float(r.get("ttl_min"), 0.0)
            _enq = _parse_iso_or_epoch(r.get("enqueue_ts"))
            _elapsed = ((now - _enq).total_seconds() / 60.0) if _enq is not None else None
            _rem = round(_ttl - _elapsed, 1) if (_elapsed is not None and _ttl > 0) else None
            waiting.append({
                "symbol": r.get("symbol"), "side": r.get("side"),
                "trade_style": r.get("trade_style"), "scenario_type": r.get("scenario_type"),
                "state": r.get("state"), "score": r.get("analysis_score"),
                "engine": r.get("engine"),
                "enter1": r.get("enter1"), "enter2": r.get("enter2"),
                "sl": r.get("structural_sl"), "tp": r.get("tp"),
                "ttl_min": _ttl, "ttl_remaining_min": _rem,
                "elapsed_min": round(_elapsed, 1) if _elapsed is not None else None,
                # OWNER E1: band·무효·sid·FORCE 한눈에 (lifecycle 계약 관측)
                "scenario_id": r.get("scenario_id"),
                "leg_policy": r.get("leg_policy"),
                "band_action": r.get("band_action"),
                "entry_band1": r.get("entry_band1"),
                "entry_band2": r.get("entry_band2"),
                "invalidation": r.get("invalidation"),
                "plan_rr_at_full_fill_worst": r.get("plan_rr_at_full_fill_worst"),
                "force_at_edge": r.get("force_at_edge", True),
                "confirm_mode": r.get("confirm_mode"),
                "armed_limit_price": r.get("armed_limit_price"),
                "strategy_id": r.get("strategy_id"),
            })
        waiting.sort(key=lambda w: (_QSTATE_ORDER.get(str(w.get("state") or "").lower(), 9),
                                    -_safe_float(w.get("score"), 0.0)))
    except (OSError, ValueError):
        waiting = []
    events: List[dict] = []
    try:
        lines, _ = _read_crypto_text_tail(Settings.scenario_transitions_path, limit=600)
        for ln in reversed(lines):
            try:
                ev = json.loads(ln)
            except (json.JSONDecodeError, ValueError):
                continue
            # 도면 생애 스토리 전체: 적재(enqueue)·상태전이(transition)·쿨다운 스킵(enqueue_cooldown_skip)
            # + 경쟁/억제(enqueue_replaced/suppressed). producer=queue.py(_journal). record-only.
            if ev.get("event") in _LIVE_QUEUE_EVENTS:
                events.append({
                    "event": ev.get("event"), "symbol": ev.get("symbol"),
                    "side": ev.get("side"), "trade_style": ev.get("trade_style"),
                    "engine": ev.get("engine"), "scenario_type": ev.get("scenario_type"),
                    "score": ev.get("analysis_score"),
                    "prev_engine": ev.get("prev_engine"), "prev_scenario_type": ev.get("prev_scenario_type"),
                    "prev_score": ev.get("prev_score"), "ts": ev.get("ts"),
                    # transition 생애 필드(enqueue/cooldown_skip 에는 부재 → None, 무해)
                    "state": ev.get("state"), "from": ev.get("from"), "to": ev.get("to"),
                    "reason": ev.get("reason"), "elapsed_min": ev.get("elapsed_min"),
                    "fired": ev.get("fired"),
                })
                if len(events) >= event_limit:
                    break
    except (OSError, ValueError):
        events = []
    # L1 조기 손실컷(early_loss_cut) 발동 저널 tail — 생산 position_monitor.py(_journal_early_loss_cut),
    # 경로 SSOT = would_manage_route_path.parent(=data/observe). 소비 0 였던 관리 청산 사고를 표면화.
    early_loss_cut: List[dict] = []
    try:
        _elc_path = Settings.would_manage_route_path.parent / "early_loss_cut.jsonl"
        elc_lines, _ = _read_crypto_text_tail(_elc_path, limit=600)
        for ln in reversed(elc_lines):
            try:
                ev = json.loads(ln)
            except (json.JSONDecodeError, ValueError):
                continue
            early_loss_cut.append({
                "ts": ev.get("ts"), "symbol": ev.get("symbol"), "side": ev.get("side"),
                "hold_min": ev.get("hold_min"), "peak_r": ev.get("peak_r"),
                "current_r": ev.get("current_r"),
            })
            if len(early_loss_cut) >= event_limit:
                break
    except (OSError, ValueError):
        early_loss_cut = []
    return {
        "waiting": waiting, "events": events,
        "early_loss_cut": early_loss_cut, "generated_at_utc": now.isoformat(),
    }


def build_session_panel(now_utc: Optional[datetime] = None) -> Dict[str, Any]:
    """현재 세션 리스크 스케줄(진입 허가·유동성·주의 사유) — 운영 상황판 커맨드 스트립용.

    정적 스케줄 + 오프라인 이벤트 감지(FOMC/CPI 하드코딩 캘린더)만 사용 — **네트워크 0**.
    (동적 regime×RVOL 레이어는 macro_regime_provider 가 cache-miss 시 US지수/FRED fetch 를
    탈 수 있어, 10s export 루프·standalone export 양쪽에서 안전하도록 정적 base 만 노출한다.)
    실패 → honest-blank(error 기록, 절대 raise 안 함).
    """
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        from trade.observe.analysis.session_risk_schedule import (
            _compute_static_context,
            resolve_event_flags,
        )
        has_fomc, has_econ = resolve_event_flags(now)
        ctx = _compute_static_context(now, has_fomc, has_econ)
        return {
            "session": ctx.session,
            "entry_permission": ctx.entry_permission,
            "liquidity_score": ctx.liquidity_score,
            "reason": ctx.reason,
            "kst_hour": ctx.kst_hour,
            "size_multiplier": ctx.size_multiplier,
            "has_fomc_today": bool(has_fomc),
            "has_econ_release": bool(has_econ),
            "blank_reason": None,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("session panel build failed: %s", exc)
        return {
            "session": None, "entry_permission": None, "liquidity_score": None,
            "reason": None, "kst_hour": None, "size_multiplier": None,
            "has_fomc_today": None, "has_econ_release": None,
            "blank_reason": None, "error": f"session build failed: {exc}",
        }


def build_market_brief(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """시장 브리핑 — 미장 요약·매크로/실적/소셜 이벤트(모닝 루프 영속) + 다가오는 일정(오프라인).

    두 소스를 합친다(부분 실패 독립 — 한쪽이 죽어도 다른 쪽은 산다):
      · **upcoming** — event_calendar_client 하드코딩 캘린더(_ALL_FOMC/_ALL_CPI/_ALL_NFP,
        2026-12까지)에서 오늘(UTC) 이후 첫 FOMC/CPI/NFP 를 D-n 으로 계산. **네트워크 0**,
        영속 파일과 무관하게 매 export 마다 항상 신선. 캘린더 소진(2027~)=빈 리스트(연간 갱신 필요).
      · **파일부** — 모닝 bias 루프(_persist_market_brief)가 하루 1회 영속한
        data/state/market_brief.json (us_indices·macro_events·earnings_events·social_events).
        소비처는 generated_at_utc 로 stale 판정(1일 1회 데이터임을 정직 표시).
    read-only·fail-soft honest-blank.
    """
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    out: Dict[str, Any] = {
        "us_indices": None, "macro_events": [], "earnings_events": [], "social_events": [],
        "upcoming": [], "generated_at_utc": None, "blank_reason": None, "error": None,
    }
    # ① 다가오는 일정(오프라인·항상 계산)
    try:
        from trade.observe.scanner.event_calendar_client import _ALL_CPI, _ALL_FOMC, _ALL_NFP
        today = datetime.now(timezone.utc).date()
        upcoming: List[Dict[str, Any]] = []
        for kind, dates in (("FOMC", _ALL_FOMC), ("CPI", _ALL_CPI), ("NFP", _ALL_NFP)):
            future = sorted(d for d in dates if d >= today.isoformat())
            if not future:
                continue  # 캘린더 소진(연간 수동 갱신 대상)
            nxt = future[0]
            try:
                dd = (datetime.strptime(nxt, "%Y-%m-%d").date() - today).days
            except ValueError:
                continue
            upcoming.append({"kind": kind, "date": nxt, "d_days": dd})
        upcoming.sort(key=lambda x: x["date"])
        out["upcoming"] = upcoming
    except Exception as exc:  # noqa: BLE001 — 일정 실패해도 파일부는 산다
        logger.debug("market brief upcoming calc failed: %s", exc)
    # ② 파일부(모닝 루프 영속)
    path = root / "data" / "state" / "market_brief.json"
    try:
        if not path.exists():
            out["blank_reason"] = "브리핑 미수집(봇 브리핑 루프 대기 — 미장 5분·실적/소셜 15분 주기)"
            return out
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(raw, dict):
            raise ValueError("market_brief payload not a dict")
        us = raw.get("us_indices")
        out["us_indices"] = us if isinstance(us, dict) else None
        for k in ("macro_events", "earnings_events", "social_events"):
            v = raw.get(k)
            out[k] = [e for e in v if isinstance(e, dict)] if isinstance(v, list) else []
        out["generated_at_utc"] = raw.get("generated_at_utc")
        return out
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("market brief panel build failed: %s", exc)
        out["error"] = f"market_brief build failed: {exc}"
        return out


def build_ev_panel(data_dir: str = "data", *, limit: int = 30) -> Dict[str, Any]:
    """진입 발주 EV/p_win/Kelly 사이징 패널 (2026-07-19).

    data/state/entry_sizing.jsonl(executor._compute_size_mult fire-time trace) tail N →
    최근 진입별 rr·p_hat·kelly_pct·size_mult·ev(최신 우선) + 경량 집계(평균 ev/p_hat/kelly). 순수
    read-only(파일 없으면 빈 패널, fail-soft). 표시는 사이징 결정 가시화지 매매 결정 아님.
    """
    # ⚠️ 라벨 정직성(quant-reviewer S2, §3-J): ev = entry_ev(rr,p_hat) = fee **제외** Kelly-basis
    # (cost_r=0). SEQ 게이트의 −EV 판정은 fee 포함(cost_r>0)이라 축이 다르다. 또한 f<0 → size 0 →
    # 미체결이라 **표출되는 fill 은 구조적으로 ev≥0** — "전부 +EV"로 오독 금지(fee 반영 시 marginal 가능).
    _basis = "ev = entry_ev(rr, p_hat), fee 제외·Kelly-basis (cost_r=0); 표출 fill 은 구조상 ev≥0"
    empty: Dict[str, Any] = {
        "n": 0, "recent": [], "avg_ev": None, "avg_p_hat": None,
        "avg_kelly_pct": None, "basis": _basis, "note": "entry_sizing 없음 — 진입 누적 대기",
    }
    path = Path(data_dir) / "state" / "entry_sizing.jsonl"
    if not path.exists():
        return empty
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
    except OSError:
        return {**empty, "note": "entry_sizing 읽기 실패"}
    rows: List[dict] = []
    for ln in lines:
        try:
            r = json.loads(ln)
            if isinstance(r, dict):
                rows.append(r)
        except (json.JSONDecodeError, ValueError):
            continue
    if not rows:
        return empty

    def _avg(key: str) -> Optional[float]:
        vals = [float(r[key]) for r in rows
                if isinstance(r.get(key), (int, float)) and not isinstance(r.get(key), bool)]
        return round(sum(vals) / len(vals), 6) if vals else None

    recent = [{
        "ts": r.get("ts"), "decision_id": r.get("decision_id"),
        "symbol": r.get("symbol"), "side": r.get("side"), "engine": r.get("engine"),
        "rr": r.get("rr"), "p_hat": r.get("p_hat"), "kelly_pct": r.get("kelly_pct"),
        "size_mult": r.get("size_mult"), "ev": r.get("ev"),
    } for r in reversed(rows)]   # 최신 우선
    return {
        "n": len(rows), "recent": recent,
        "avg_ev": _avg("ev"), "avg_p_hat": _avg("p_hat"),
        "avg_kelly_pct": _avg("kelly_pct"), "basis": _basis, "note": None,
    }


def build_desk_brief_panel(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """데스크 해석(로컬 LLM 생성·desk_brief.py 영속) — read-only·honest-blank.

    표시 정직성: model·generated_at_utc 동봉("AI 해석" 라벨용). 생산자 검증(_validate)이
    환각 차단을 이미 수행 — 여기선 필드 통과만.
    """
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    _blank = {
        "market_thesis": None, "us_impact_on_crypto": None, "event_watch": None,
        "news_notes": [], "caveats": None, "model": None, "generated_at_utc": None,
    }
    path = root / "data" / "state" / "desk_brief.json"
    try:
        if not path.exists():
            return {**_blank, "blank_reason": "데스크 해석 미생성(봇 LLM 대기)", "error": None}
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(raw, dict):
            raise ValueError("desk_brief payload not a dict")
        notes = raw.get("news_notes")
        return {
            "market_thesis": raw.get("market_thesis"),
            "us_impact_on_crypto": raw.get("us_impact_on_crypto"),
            "event_watch": raw.get("event_watch"),
            "news_notes": [n for n in notes if isinstance(n, dict)] if isinstance(notes, list) else [],
            "caveats": raw.get("caveats"),
            "model": raw.get("model"),
            "generated_at_utc": raw.get("generated_at_utc"),
            "blank_reason": None, "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("desk_brief panel build failed: %s", exc)
        return {**_blank, "blank_reason": None, "error": f"desk_brief build failed: {exc}"}


def build_freq_kill_state(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """freq-kill 빈도 깊이 — 최근 window 분 내 kill 카운트 / 임계(디스크 deque 재구성).

    kill on/off 자체는 system 블록이 이미 노출. 이건 '얼마나 임계에 근접했나'(recent/threshold).
    read-only·fail-soft honest-blank. SSOT = kill_switch 의 freq deque 파일·env 임계.
    """
    try:
        _fp = Path(str(Settings.freq_kill_path))
        try:
            win_min = max(1, int(os.getenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")))
        except (TypeError, ValueError):
            win_min = 10
        try:
            thr = max(1, int(os.getenv("CRYPTO_FREQ_KILL_COUNT", "5")))
        except (TypeError, ValueError):
            thr = 5
        recent = 0
        if _fp.exists():
            entries = json.loads(_fp.read_text(encoding="utf-8") or "[]")
            if isinstance(entries, list):
                now = datetime.now(timezone.utc)
                cutoff = now - timedelta(minutes=win_min)
                for e in entries:
                    if not isinstance(e, dict):
                        continue
                    try:
                        ts = datetime.fromisoformat(e["ts"])
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if ts >= cutoff:
                        recent += 1
        return {"recent": recent, "threshold": thr, "window_min": win_min,
                "blank_reason": None, "error": None}
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("freq_kill state build failed: %s", exc)
        return {"recent": None, "threshold": None, "window_min": None,
                "blank_reason": None, "error": f"freq_kill build failed: {exc}"}


def build_news_panel(project_root: Optional[Path] = None, limit: int = 8) -> Dict[str, Any]:
    """주요 뉴스 피드 — 봇 스캔이 뉴스 pool fetch 시 영속(data/state/news_feed.json).

    read-only·fail-soft honest-blank. 헤드라인은 생산 단계(news_feed.sanitize)에서 제어문자 제거된
    UNTRUSTED 텍스트 — 소비처(템플릿)는 esc() 로 렌더한다. 링크는 표시 전용(자동이동 없음).
    """
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    try:
        _lim = int(os.getenv("CRYPTO_NEWS_FEED_LIMIT", str(limit)) or limit)
    except (TypeError, ValueError):
        _lim = limit
    path = root / "data" / "state" / "news_feed.json"
    try:
        if not path.exists():
            return {"items": [], "generated_at_utc": None,
                    "blank_reason": "뉴스 피드 미수집(봇 스캔 대기)", "error": None}
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            raise ValueError("news items not a list")
        out: List[Dict[str, Any]] = []
        for it in items[:_lim]:
            if not isinstance(it, dict):
                continue
            out.append({
                "ts": it.get("ts"),
                "source": it.get("source"),
                "provider": it.get("provider"),
                "headline": it.get("headline"),
                "url": it.get("url"),
                "symbols": list(it.get("symbols") or []),
            })
        return {"items": out, "generated_at_utc": raw.get("generated_at_utc"),
                "blank_reason": None, "error": None}
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("news panel build failed: %s", exc)
        return {"items": [], "generated_at_utc": None,
                "blank_reason": None, "error": f"news build failed: {exc}"}


def build_daily_bias_panel(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """일일 방향성 바이어스(봇이 하루 1회 + 부팅 시 생성·영속 → data/state/daily_bias.json).

    파일 read-only·fail-soft honest-blank. 파일 없음 = 아직 미생성(blank_reason), 손상 = error.
    생산자(_persist_daily_bias)와 스키마 단일: DailyBiasReport dataclass 필드.
    """
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    _blank = {
        "verdict": None, "confidence": None, "score": None, "reasons": [],
        "caution_windows": [], "generated_at": None, "components": {},
    }
    path = root / "data" / "state" / "daily_bias.json"
    try:
        if not path.exists():
            return {**_blank, "blank_reason": "일일 바이어스 미생성(장 시작 전/부팅 대기)", "error": None}
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(raw, dict):
            raise ValueError("daily_bias payload not a dict")
        return {
            "verdict": raw.get("verdict"),
            "confidence": raw.get("confidence"),
            "score": raw.get("score"),
            "reasons": list(raw.get("reasons") or [])[:6],
            "caution_windows": list(raw.get("caution_windows") or []),
            "generated_at": raw.get("generated_at"),
            "components": raw.get("components") or {},
            "blank_reason": None, "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("daily_bias panel build failed: %s", exc)
        return {**_blank, "blank_reason": None, "error": f"daily_bias build failed: {exc}"}


def build_guards_state(
    open_positions: Optional[List[Dict[str, Any]]],
    equity_usdt: Optional[float],
) -> Dict[str, Any]:
    """포트폴리오 리스크 가드의 현재 상태 — 신규 진입이 지금 어디서 막히나(운영 상황판).

    파일-백업 재구성(근사): 오픈 포지션(position_state.json 유래) + 정적/동적 ρ + env 임계.
      · duplicate    — 현재 오픈 심볼 = 동일 심볼 신규진입 차단 대상.
      · correlation  — 동방향 오픈쌍 중 ρ≥임계(get_correlation: 봇 프로세스면 동적 ρ, 아니면 정적).
      · concurrent   — 오픈 수 / CRYPTO_MAX_CONCURRENT_POSITIONS.
      · margin       — Σ증거금(compute_used_margin SSOT 재사용) / (equity × CRYPTO_MAX_TOTAL_MARGIN_PCT).
    approx=True: 정확한 live mark·동적 ρ 는 인메모리라 파일 기준 근사(라벨 명시). read-only —
    어떤 진입도 실제로 막지 않는다(표시 전용). 실패 → honest-blank.
    """
    try:
        from types import SimpleNamespace
        from trade.risk.correlation_guard import (
            get_block_threshold, get_correlation, is_correlation_guard_enabled,
        )
        from trade.risk.duplicate_position_guard import is_duplicate_guard_enabled
        from trade.risk.risk_engine import compute_used_margin

        pos = [p for p in (open_positions or []) if isinstance(p, dict) and p.get("symbol")]
        open_syms = sorted({str(p["symbol"]).upper() for p in pos})

        try:
            max_conc = int(os.getenv("CRYPTO_MAX_CONCURRENT_POSITIONS", "5"))
        except (TypeError, ValueError):
            max_conc = 5

        corr_enabled = is_correlation_guard_enabled()
        thr = get_block_threshold()
        corr_pairs: List[Dict[str, Any]] = []
        if corr_enabled:
            for i in range(len(pos)):
                for j in range(i + 1, len(pos)):
                    a, b = pos[i], pos[j]
                    if str(a.get("direction")) != str(b.get("direction")):
                        continue
                    rho = get_correlation(str(a["symbol"]), str(b["symbol"]))
                    if rho is not None and rho >= thr:
                        corr_pairs.append({
                            "a": str(a["symbol"]).upper(),
                            "b": str(b["symbol"]).upper(),
                            "direction": str(a.get("direction")),
                            "rho": round(float(rho), 3),
                        })

        pos_map: Dict[str, Any] = {}
        marks: Dict[str, float] = {}
        for p in pos:
            sym = str(p["symbol"]).upper()
            try:
                q = float(p.get("qty") or 0.0)
                e = float(p.get("entry_price") or 0.0)
            except (TypeError, ValueError):
                q, e = 0.0, 0.0
            pos_map[sym] = SimpleNamespace(quantity=q, entry_price=e, leverage=(p.get("leverage") or 1))
            mk = p.get("mark_price")
            if mk is not None:
                try:  # 비수치 mark 방어(compute_used_margin.math.isfinite TypeError 차단, §3-J)
                    marks[sym] = float(mk)
                except (TypeError, ValueError):
                    pass
        used_margin = compute_used_margin(pos_map, marks)
        try:
            budget_pct = float(os.getenv("CRYPTO_MAX_TOTAL_MARGIN_PCT", "1.0"))
        except (TypeError, ValueError):
            budget_pct = 1.0
        eq = float(equity_usdt) if equity_usdt not in (None, "") else None
        budget = (eq * budget_pct) if (eq is not None and eq > 0) else None
        used_pct = (used_margin / budget * 100.0) if (budget and budget > 0) else None

        return {
            "duplicate": {"enabled": is_duplicate_guard_enabled(), "blocked_symbols": open_syms},
            "correlation": {"enabled": corr_enabled, "threshold": round(thr, 3), "blocked_pairs": corr_pairs},
            "concurrent": {"open": len(pos), "cap": max_conc},
            "margin": {
                "used_usdt": round(used_margin, 2),
                "budget_usdt": round(budget, 2) if budget is not None else None,
                "budget_pct": budget_pct,
                "used_pct": round(used_pct, 1) if used_pct is not None else None,
            },
            "approx": True,
            "blank_reason": None,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — export 는 절대 raise 안 함(fail-soft)
        logger.debug("guards_state build failed: %s", exc)
        return {"duplicate": None, "correlation": None, "concurrent": None,
                "margin": None, "approx": True, "blank_reason": None,
                "error": f"guards_state build failed: {exc}"}


def build_crypto_dashboard_state(
    *,
    data_dir: str = "data",
    reports_dir: str = "reports",
    journal_tail: int = 3000,
    shadow_tail: int = 3000,
    now_utc: Optional[datetime] = None,
    log_path: Optional[str] = None,
    project_root: Optional[str] = None,
    paths: Optional[CryptoPaths] = None,
    fetch_balance: bool = True,
    scan_heartbeat_iso: Optional[str] = None,   # IMP-354: 봇 _state.last_scan_at (loop_running 판정)
    runtime_pid: Optional[int] = None,           # IMP-354: 봇 실제 pid
) -> Dict[str, Any]:
    """실제 파일을 읽어 ``crypto_dashboard.v2`` dict 를 생성한다.

    status / analysis = V2 pnl_server 포팅 로직(테스트넷 잔고 라이브 fetch 포함).
    system / diagnostics / alerts = 기존 health-alert 엔진.
    """
    generated = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    today_kst = (now_utc or datetime.now(timezone.utc)).astimezone(_KST).strftime("%Y-%m-%d")

    if paths is None:
        paths = CryptoPaths.default(Path(project_root) if project_root else None)

    # V2-ported status + analysis
    status = load_crypto_data(paths, fetch_balance=fetch_balance, today_kst=today_kst)
    analysis = build_crypto_analysis(paths)

    # 기존 system/diagnostics/alerts
    system, pnl, engines, diagnostics, alerts = _build_system_diagnostics(
        data_dir=data_dir, reports_dir=reports_dir,
        journal_tail=journal_tail, shadow_tail=shadow_tail,
        generated=generated, today_kst=today_kst, log_path=log_path,
        scan_heartbeat_iso=scan_heartbeat_iso, runtime_pid=runtime_pid,
    )

    system_d = asdict(system)
    # 집중 관찰 심볼(대시보드 고정 슬롯 SSOT) — dataclass 확장 없이 system dict 에만 부착.
    system_d["focus_symbols"] = list(_resolve_focus_symbols())

    return {
        "schema_version": CRYPTO_DASHBOARD_SCHEMA,
        "generated_at_utc": generated,
        "status": status,
        "system": system_d,
        "pnl": asdict(pnl),
        "engines": [asdict(e) for e in engines],
        "diagnostics": {
            **asdict(diagnostics),
            "top_block_reasons": [list(t) for t in diagnostics.top_block_reasons],
            "rs_leaders": [dict(d) for d in diagnostics.rs_leaders],
        },
        "alerts": [asdict(a) for a in alerts],
        # IMP-372: 데이터-게이트 검토 대기열 (N건 누적 → 검토 타이밍 알림, 진행률 바).
        "review_queue": build_review_queue(
            total_closed=pnl.total_closed,
            engine_closed={e.engine: e.closed for e in engines},
            exit_reason_closed=_exit_reason_counts(paths.paired_log),
        ),
        "analysis": analysis,
        # 종목 관찰 실시간 상세: 라이브 시나리오 큐(대기중) + 경쟁/교체 이벤트.
        "live_queue": build_live_queue_panel(data_dir),
        "chart_markers": build_chart_markers(paths),
        "changelog": build_changelog(paths),
        "gate_ab": build_gate_ab(paths),
        "paired_ab": build_paired_ab(paths),
        # IMP-377: 신규 차별화 엣지 baseline 누적 + 구조편향 모니터(데이터 쌓이는 중 관측).
        "edge_observe": build_edge_observe(data_dir),
        # Phase E (2026-06-13): 진입 '생각 과정' 패널(A/B/C 시나리오·EQS·Trap·MSS·BTC추세 가시화).
        # status.open_positions 전달 → 보유 심볼 교차참조(in_position 표식·HOLD action, 정합성 수정).
        # focus_symbols 고정 슬롯(Settings.symbols) — 종목 관찰 페이지 6칸 보드.
        "observe_panel": build_observe_panel(
            data_dir,
            open_positions=(status or {}).get("open_positions"),
            focus_symbols=_resolve_focus_symbols(),
        ),
        # P0 운영 상황판 배선 — 세션 스케줄(순수/오프라인) + 리스크 가드 현재 상태(파일 근사)
        # + 일일 방향성 바이어스(봇 영속 파일 read-only).
        "session": build_session_panel(now_utc),
        "daily_bias": build_daily_bias_panel(paths.project_root),
        "news": build_news_panel(paths.project_root),
        "freq_kill": build_freq_kill_state(paths.project_root),
        "market_brief": build_market_brief(paths.project_root),
        "desk_brief": build_desk_brief_panel(paths.project_root),
        # 진입 발주 EV/p_win/Kelly 사이징 패널 — fire-time trace(entry_sizing.jsonl) tail.
        "ev": build_ev_panel(data_dir),
        "guards_state": build_guards_state(
            (status or {}).get("open_positions"),
            getattr(pnl, "balance_usdt", None),
        ),
    }


def export_crypto_dashboard(out_path: str, **kwargs: Any) -> str:
    """상태를 빌드해 out_path 에 atomic 기록. 기록 경로 반환."""
    state = build_crypto_dashboard_state(**kwargs)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out)
    return str(out)


__all__ = (
    "CRYPTO_DASHBOARD_SCHEMA",
    "CryptoPaths",
    "CryptoSystemStatus", "CryptoPnLSummary", "EngineStat",
    "CryptoDiagnostics", "HealthAlert", "ReviewTrigger",
    "build_pnl_summary", "build_engine_stats", "build_diagnostics",
    "derive_health_alerts", "build_review_queue", "newly_ready_review_items",
    "REVIEW_TRIGGERS",
    "build_session_panel", "build_guards_state", "build_daily_bias_panel",
    "build_news_panel", "build_freq_kill_state", "build_market_brief", "build_desk_brief_panel",
    "build_ev_panel",
    "load_crypto_data", "build_crypto_analysis",
    "load_crypto_gates", "load_crypto_ai_actions", "load_crypto_backtest_queue",
    "load_crypto_shadow_opportunities", "load_crypto_policy_lab", "load_crypto_reviews",
    "build_crypto_dashboard_state", "export_crypto_dashboard",
)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Export crypto_dashboard.v2 JSON")
    ap.add_argument("--out", default=str(Settings.crypto_dashboard_path))  # 경로 SSOT (DATA_LAYER §5-D)
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--reports-dir", default="reports")
    ap.add_argument("--no-balance-fetch", action="store_true",
                    help="testnet 잔고 라이브 fetch 생략 (오프라인)")
    args = ap.parse_args()
    path = export_crypto_dashboard(
        args.out, data_dir=args.data_dir, reports_dir=args.reports_dir,
        fetch_balance=not args.no_balance_fetch,
    )
    print(f"wrote {path}")
