#!/usr/bin/env python3
"""scripts/crypto_ledger_audit.py — CRYPTO trade/position ledger 정합성 audit.

Phase C (2026-05-23): STOCKBOT 의 `shadow_ledger_audit.py` 패턴을 CRYPTO 환경에
어댑테이션 — broker (binance_virtual) / PositionStateStore / trade_log.json 의
3원 정합성 검증.

## 검출 항목 (Phase C 명세)

1. **orphan_position**: PositionStateStore 에 기록된 심볼이 broker.positions 미존재
   또는 broker 발주 성공인데 local state store 미연동 (양방향)
2. **stale_position**: trade_log 미청산 opener 가 N시간 초과
   - DAY 단타 4h+ / SWING 24h+ (코인 24/7 → 시간 기반)
3. **duplicate_active_position**: 같은 symbol+direction 미청산 opener 가
   threshold(>1) 초과 동시 발주
4. **mode_mismatch**: opener mode 와 매칭 closer mode 다름
   (예: binance_virtual opener → paper closer)
5. **size_mismatch**: broker reported quantity vs PositionStateStore avg_entry/qty
   불일치 (>1% 차이) — broker/state 가 서로 갈리는 실행 정합 우려 (S1급)
6. **ledger_only_stale** (2026-06-01): broker == state (실행 truth 일치) 인데
   trade_log opener 만 stale (기록 누락/지연, 예: log_trade 후크 silent fail).
   거래·리스크·SL/TP 는 broker.quantity 사용 → 실행 안전. 학습·분석·audit 만
   오염되는 S2 데이터전용 케이스로 size_mismatch 와 분리 보고.

## 사용

```bash
# 진단만 (dry-run)
python3 scripts/crypto_ledger_audit.py

# 자동 수정 (orphan reset + 백업 자동 생성)
python3 scripts/crypto_ledger_audit.py --apply

# JSON 출력
python3 scripts/crypto_ledger_audit.py --json
```

## 영구 차단

봇 startup 시 `engine.learn.review.boot_audit_hook.run_boot_audit()` 가 본 모듈의
`run_audit()` 를 호출하여 이상 감지 시 Telegram alert 발송 + 옵션부 자동 수정.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional


_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
# 경로 SSOT (DATA_LAYER §5-D-2): settings 수렴 → D-2 폴더 mv 자동 추종(boot_audit_hook 이 값-import).
from config.settings import Settings  # noqa: E402
_DEFAULT_LOG_PATH = Settings.trade_log_path
# ⭐ 2026-05-24 — 봇의 PositionStateStore 실제 저장 경로와 일치 (data/state/position_state.json).
# position_state 는 settings 필드 없음 + D-2 미이동(제자리) → Settings.data_dir(불변 base)/state.
_DEFAULT_POSITION_STATE_PATH = Settings.data_dir / "state" / "position_state.json"
_DEFAULT_BROKER_POSITIONS_PATH = Settings.binance_virtual_positions_path
_DEFAULT_PAPER_POSITIONS_PATH = Settings.paper_positions_path


def _default_broker_positions_path() -> Path:
    """IMP-353: venue-aware broker positions 기본 경로. CRYPTO_BROKER=paper(shell env 또는
    .env) 면 positions_paper.json, 아니면 positions_binance_virtual.json.
    --broker-positions 로 명시 override 가능."""
    broker = os.environ.get("CRYPTO_BROKER", "").strip().lower()
    if not broker:
        # 데몬/수동 실행 모두 대응 — shell env 미설정 시 .env 파일도 확인.
        # `CRYPTO_BROKER = paper`(공백)·인라인 주석·따옴표 모두 견고하게 파싱.
        try:
            for line in (_PROJECT_ROOT / ".env").read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("#") or "=" not in s:
                    continue
                key, _, val = s.partition("=")
                if key.strip() != "CRYPTO_BROKER":
                    continue
                broker = val.split("#", 1)[0].strip().strip('"').strip("'").lower()
                break
        except OSError:
            pass
    return _DEFAULT_PAPER_POSITIONS_PATH if broker == "paper" else _DEFAULT_BROKER_POSITIONS_PATH


# stale 기준 (시간) — 코인 24/7 라 본장 가드 없이 순수 시간 기반
_STALE_HOURS_BY_STYLE: Dict[str, float] = {
    "DAY": 4.0,
    "SCALP": 4.0,
    "SWING": 24.0,
    "LONG": 168.0,  # 7d
}
_STALE_DEFAULT_HOURS = 24.0
_DUP_THRESHOLD_DEFAULT = 1  # 같은 symbol+direction opener >1 = 의심
_SIZE_TOLERANCE = 0.01  # 1% 이내 허용


def _load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _load_trades(log_path: Path) -> List[Dict[str, Any]]:
    raw = _load_json(log_path)
    return raw if isinstance(raw, list) else []


def _load_position_state(path: Path) -> Dict[str, Dict[str, Any]]:
    raw = _load_json(path)
    if not isinstance(raw, dict):
        return {}
    positions = raw.get("positions", {})
    return positions if isinstance(positions, dict) else {}


def _load_broker_positions(path: Path) -> Dict[str, Any]:
    raw = _load_json(path)
    if not isinstance(raw, dict):
        return {}
    positions = raw.get("positions", {})
    return positions if isinstance(positions, dict) else {}


def _position_quantity(pos: Any) -> float:
    if isinstance(pos, dict):
        value = pos.get("quantity", 0.0)
    else:
        value = getattr(pos, "quantity", 0.0)
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _open_trades(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """미청산 opener 추출 — pair_id is None + opener side+direction 조합."""
    rows: List[Dict[str, Any]] = []
    for t in trades:
        if t.get("pair_id") is not None:
            continue
        side = str(t.get("side", "")).upper()
        direction = str(t.get("direction", "")).upper()
        is_long_open = direction == "LONG" and side == "BUY"
        is_short_open = direction == "SHORT" and side == "SELL"
        if is_long_open or is_short_open:
            rows.append(t)
    return rows


def _parse_iso(ts: str) -> Optional[_dt.datetime]:
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = _dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return d
    except (ValueError, TypeError):
        return None


def _now_utc() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


# ── 검출 함수들 ──────────────────────────────────────────────────────────────


def detect_orphan_position(
    open_trades: List[Dict[str, Any]],
    position_state: Dict[str, Dict[str, Any]],
    broker_positions: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """양방향 검출:
       (A) trade_log opener 가 PositionStateStore 미등록
       (B) PositionStateStore 등록 심볼이 trade_log opener 미존재
       (C) broker_positions 제공 시 broker - state 양방향 미연동

    ⭐ 2026-05-24 정책: **broker = 거래소 SSOT**. broker 에 있는 symbol 의
    trade_log/state 누락은 보조 데이터 결손 → orphan 으로 잡지 않음 (false positive 차단).
    broker 에 없는 symbol 만 진짜 orphan.
    """
    orphans: List[Dict[str, Any]] = []
    open_syms = {str(t.get("symbol", "")).upper() for t in open_trades}
    state_syms = {str(s).upper() for s in position_state.keys()}
    broker_syms = (
        {str(s).upper() for s in broker_positions.keys()}
        if broker_positions is not None else set()
    )

    # (A) trade opener but no state record
    for t in open_trades:
        sym = str(t.get("symbol", "")).upper()
        if sym and sym not in state_syms:
            # broker 에 있으면 정상 (PositionStateStore sync 누락 — 봇 부팅 후 sync 됨)
            if sym in broker_syms:
                continue
            orphans.append({
                "type": "trade_without_state",
                "symbol": sym,
                "ts": t.get("ts"),
                "trade_id": t.get("id"),
                "direction": t.get("direction"),
            })

    # (B) state record but no trade opener
    for sym, rec in position_state.items():
        sym_u = str(sym).upper()
        if sym_u not in open_syms:
            # broker 에 있으면 정상 (거래소 SSOT 우선 — trade_log close 매칭 누락이 더 흔함)
            if sym_u in broker_syms:
                continue
            orphans.append({
                "type": "state_without_trade",
                "symbol": sym_u,
                "stored_side": rec.get("side"),
                "stored_qty": rec.get("quantity"),
                "stored_avg_entry": rec.get("avg_entry"),
                "updated_at": rec.get("updated_at"),
            })

    # (C) broker positions cross-check (옵션)
    if broker_positions is not None:
        broker_by_symbol = {
            str(symbol).upper(): pos
            for symbol, pos in broker_positions.items()
        }
        broker_syms = set(broker_by_symbol.keys())
        for sym in broker_syms - open_syms:
            pos = broker_by_symbol.get(sym)
            qty = _position_quantity(pos)
            if qty > 0:
                orphans.append({
                    "type": "broker_without_trade",
                    "symbol": sym,
                    "broker_qty": qty,
                })
        for sym in broker_syms - state_syms:
            orphans.append({
                "type": "broker_without_state",
                "symbol": sym,
            })
        for sym in state_syms - broker_syms:
            orphans.append({
                "type": "state_without_broker",
                "symbol": sym,
            })

    return orphans


def detect_stale_position(
    open_trades: List[Dict[str, Any]],
    hours_threshold: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """미청산 opener 가 style 별 max_hold 시간 초과."""
    now = _now_utc()
    stale: List[Dict[str, Any]] = []
    for t in open_trades:
        d = _parse_iso(str(t.get("ts", "")))
        if d is None:
            continue
        age_h = (now - d).total_seconds() / 3600.0
        # style detection — signal 명칭이나 hold_style 필드에서 추정 (없으면 default)
        style = str(t.get("style") or t.get("hold_style") or "").upper()
        if hours_threshold is not None:
            threshold = hours_threshold
        else:
            threshold = _STALE_HOURS_BY_STYLE.get(style, _STALE_DEFAULT_HOURS)
        if age_h >= threshold:
            stale.append({
                **t,
                "_age_hours": round(age_h, 2),
                "_threshold_hours": threshold,
                "_resolved_style": style or "DEFAULT",
            })
    return stale


def detect_duplicate_active_position(
    open_trades: List[Dict[str, Any]],
    threshold: int = _DUP_THRESHOLD_DEFAULT,
) -> Dict[str, int]:
    """같은 symbol+direction 미청산 opener 가 threshold 초과 — 중복 발주 의심."""
    key_counter: Counter = Counter()
    for t in open_trades:
        sym = str(t.get("symbol", "")).upper()
        direction = str(t.get("direction", "")).upper()
        if sym and direction:
            key_counter[f"{sym}:{direction}"] += 1
    return {k: n for k, n in key_counter.items() if n > threshold}


def detect_mode_mismatch(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """closer mode 와 매칭 opener mode 다름."""
    by_id = {t.get("id"): t for t in trades if t.get("id")}
    mismatches: List[Dict[str, Any]] = []
    for t in trades:
        # closer 식별 — LONG SELL / SHORT BUY
        side = str(t.get("side", "")).upper()
        direction = str(t.get("direction", "")).upper()
        is_long_close = direction == "LONG" and side == "SELL"
        is_short_close = direction == "SHORT" and side == "BUY"
        if not (is_long_close or is_short_close):
            continue
        pid = t.get("pair_id")
        if not pid:
            continue
        opener = by_id.get(pid)
        if not opener:
            continue
        if str(opener.get("mode", "")) != str(t.get("mode", "")):
            mismatches.append({
                "symbol": t.get("symbol"),
                "direction": direction,
                "opener_mode": opener.get("mode"),
                "closer_mode": t.get("mode"),
                "opener_ts": opener.get("ts"),
                "closer_ts": t.get("ts"),
                "pair_id": pid,
            })
    return mismatches


def detect_size_mismatch(
    open_trades: List[Dict[str, Any]],
    position_state: Dict[str, Dict[str, Any]],
    broker_positions: Optional[Dict[str, Any]] = None,
    tolerance: float = _SIZE_TOLERANCE,
) -> List[Dict[str, Any]]:
    """opener qty vs PositionStateStore quantity vs broker quantity 불일치 검출."""
    mismatches: List[Dict[str, Any]] = []
    # opener qty 합산 (symbol+direction 별)
    opener_qty: Dict[str, float] = {}
    for t in open_trades:
        sym = str(t.get("symbol", "")).upper()
        try:
            q = float(t.get("qty") or 0.0)
        except (TypeError, ValueError):
            q = 0.0
        opener_qty[sym] = opener_qty.get(sym, 0.0) + q

    state_qty: Dict[str, float] = {}
    for sym, rec in position_state.items():
        try:
            q = float(rec.get("quantity") or 0.0)
        except (TypeError, ValueError):
            q = 0.0
        state_qty[str(sym).upper()] = q

    # ⭐ 2026-06-01 (Codex S1) — broker/state side 도 추출.
    # ledger_only_stale(S2) 분류 전 broker↔state side 일치 확인용 — 같은 qty 라도
    # side 가 갈리면 실행 정합 우려이므로 S2 로 다운그레이드하지 않는다(fail toward S1).
    def _norm_side(v: Any) -> str:
        s = str(v or "").strip().lower()
        if s in {"buy"}:
            return "long"
        if s in {"sell"}:
            return "short"
        return s

    state_side: Dict[str, str] = {
        str(sym).upper(): _norm_side(rec.get("side"))
        for sym, rec in position_state.items()
    }

    broker_qty: Dict[str, float] = {}
    broker_side: Dict[str, str] = {}
    if broker_positions is not None:
        for sym, pos in broker_positions.items():
            try:
                # ⭐ 2026-05-24 — dict / dataclass 모두 지원 (이전 getattr-only 버그 수정).
                if isinstance(pos, dict):
                    q = float(pos.get("quantity", 0.0) or 0.0)
                    sd = pos.get("side")
                else:
                    q = float(getattr(pos, "quantity", 0.0) or 0.0)
                    sd = getattr(pos, "side", None)
            except (TypeError, ValueError):
                q = 0.0
                sd = None
            sym_u = str(sym).upper()
            broker_qty[sym_u] = q
            broker_side[sym_u] = _norm_side(
                getattr(sd, "value", None) if sd is not None and not isinstance(sd, str) else sd
            )

    all_syms = set(opener_qty) | set(state_qty) | set(broker_qty)
    for sym in all_syms:
        oq = opener_qty.get(sym, 0.0)
        sq = state_qty.get(sym, 0.0)
        bq = broker_qty.get(sym) if broker_positions is not None else None

        # PositionStateStore / trade_log opener / broker 모두 qty=0.0 케이스는
        # cross-check 제외. 양수 값이 2개 이상일 때만 mismatch 평가.
        # ⭐ 2026-05-24: opener_qty=0 (trade_log 측 미청산 opener 0건) 케이스도 제외
        # — 이전에는 opener=0 인데 state=0.161, broker=0.161 같이 정합한데도
        # rel_diff=1.0 으로 false positive mismatch 잡았음. 영구 수정.
        candidates: List[float] = []
        if oq > 0:
            candidates.append(oq)
        if sq > 0:
            candidates.append(sq)
        if bq is not None and bq > 0:
            candidates.append(bq)
        if len(candidates) < 2:
            continue

        max_v = max(candidates)
        min_v = min(candidates)
        if max_v <= 0:
            continue
        rel_diff = (max_v - min_v) / max_v
        if rel_diff > tolerance:
            # ⭐ 2026-06-01 — category 분류 (ledger_only_stale vs size_mismatch).
            # broker == state (실행 truth 두 소스 일치) 인데 opener(trade_log) 만
            # 어긋난 경우 = trade_log 기록 누락/지연(예: log_trade 후크 silent fail).
            # 거래·리스크·SL/TP 는 broker.quantity 사용 → 실행 안전(S2 데이터전용).
            # broker/state 자체가 갈리면 실행 정합 우려 → 기존 size_mismatch(S1급) 유지.
            category = "size_mismatch"
            if bq is not None and bq > 0 and sq > 0:
                broker_state_diff = abs(bq - sq) / max(bq, sq)
                opener_diff = (
                    abs(oq - bq) / max(oq, bq) if oq > 0 else 1.0
                )
                # Codex S1: side 가 둘 다 알려져 있고 다르면 ledger_only_stale 금지
                # (qty 만 같고 방향이 갈린 실행 정합 우려 → S1 size_mismatch 유지).
                b_side = broker_side.get(sym, "")
                s_side = state_side.get(sym, "")
                sides_conflict = bool(b_side) and bool(s_side) and b_side != s_side
                if (
                    broker_state_diff <= tolerance
                    and oq > 0
                    and opener_diff > tolerance
                    and not sides_conflict
                ):
                    category = "ledger_only_stale"
            mismatches.append({
                "symbol": sym,
                "opener_qty": round(oq, 6),
                "state_qty": round(sq, 6),
                "broker_qty": round(bq, 6) if bq is not None else None,
                "rel_diff": round(rel_diff, 4),
                "tolerance": tolerance,
                "category": category,
            })
    return mismatches


# ── 자동 수정 ────────────────────────────────────────────────────────────────


def auto_fix_orphan_state(
    position_state: Dict[str, Dict[str, Any]],
    orphans: List[Dict[str, Any]],
) -> int:
    """state_without_trade orphan 만 제거 (broker/trade 검증된 stale state).

    `trade_without_state` 는 user 의 매수 기록 자체를 지우면 PnL 왜곡되므로
    수정 안 함 — 운영자 수동 확인 권장.
    """
    fixed = 0
    targets = {
        o.get("symbol") for o in orphans
        if o.get("type") == "state_without_trade"
    }
    for sym in list(position_state.keys()):
        if str(sym).upper() in targets:
            position_state.pop(sym, None)
            fixed += 1
    return fixed


# ── 메인 ────────────────────────────────────────────────────────────────────


def run_audit(
    log_path: Path = _DEFAULT_LOG_PATH,
    position_state_path: Path = _DEFAULT_POSITION_STATE_PATH,
    broker_positions: Optional[Dict[str, Any]] = None,
    apply_fix: bool = False,
    stale_hours_override: Optional[float] = None,
    dup_threshold: int = _DUP_THRESHOLD_DEFAULT,
) -> Dict[str, Any]:
    """전체 audit 실행. STOCKBOT shadow_ledger_audit.run_audit 와 동일 인터페이스."""
    trades = _load_trades(log_path)
    # IMP-354: active venue 의 trade 만 cross-check — paper 활성 시 과거 binance_virtual
    # 미청산 opener 가 paper broker 포지션과 안 맞아 false orphan 으로 잡히는 것 차단.
    try:
        from engine.learn.review.ledger_venue import resolve_active_venue, filter_trades_by_venue
        _env_path = Path(log_path).resolve().parent.parent.parent / ".env"
        trades = filter_trades_by_venue(trades, resolve_active_venue(_env_path))
    except Exception:  # noqa: BLE001 — 필터 실패는 audit 자체를 막지 않음(전체 trade 로 진행)
        pass
    position_state = _load_position_state(position_state_path)

    # broker_positions 만 있어도 cross-check 진행 — early return 은 모든 입력이
    # 비어있을 때만 (audit 실행 자체 의미 없음).
    if not trades and not position_state and not broker_positions:
        return {
            "error": (
                f"trade_log + position_state + broker 모두 비어있음 또는 missing: "
                f"{log_path} / {position_state_path}"
            ),
            "total_trades": 0,
            "open_positions": 0,
            "position_state_records": 0,
            "broker_position_records": 0,
            "issues": {
                "orphan_position": 0,
                "stale_position": 0,
                "duplicate_active_position": 0,
                "mode_mismatch": 0,
                "size_mismatch": 0,
                "ledger_only_stale": 0,
            },
            "details": {
                "orphan_samples": [],
                "stale_samples": [],
                "duplicate_active_position_top5": {},
                "mode_mismatch_samples": [],
                "size_mismatch_samples": [],
                "ledger_only_stale_samples": [],
            },
            "applied": False,
        }

    open_t = _open_trades(trades)
    orphans = detect_orphan_position(open_t, position_state, broker_positions)
    stale = detect_stale_position(open_t, hours_threshold=stale_hours_override)
    dups = detect_duplicate_active_position(open_t, threshold=dup_threshold)
    mode_mm = detect_mode_mismatch(trades)
    size_mm_all = detect_size_mismatch(open_t, position_state, broker_positions)
    # ⭐ 2026-06-01 — broker==state 인데 trade_log 만 stale 케이스 분리 (S2 데이터전용).
    ledger_stale = [m for m in size_mm_all if m.get("category") == "ledger_only_stale"]
    size_mm = [m for m in size_mm_all if m.get("category") != "ledger_only_stale"]

    summary: Dict[str, Any] = {
        "total_trades": len(trades),
        "open_positions": len(open_t),
        "position_state_records": len(position_state),
        "broker_position_records": len(broker_positions or {}),
        "issues": {
            "orphan_position": len(orphans),
            "stale_position": len(stale),
            "duplicate_active_position": len(dups),
            "mode_mismatch": len(mode_mm),
            "size_mismatch": len(size_mm),
            "ledger_only_stale": len(ledger_stale),
        },
        "details": {
            "orphan_samples": orphans[:10],
            "stale_samples": [
                {
                    "symbol": s.get("symbol"),
                    "direction": s.get("direction"),
                    "ts": s.get("ts"),
                    "age_hours": s.get("_age_hours"),
                    "threshold_hours": s.get("_threshold_hours"),
                    "style": s.get("_resolved_style"),
                }
                for s in stale[:10]
            ],
            "duplicate_active_position_top5": dict(
                sorted(dups.items(), key=lambda x: -x[1])[:5]
            ),
            "mode_mismatch_samples": mode_mm[:5],
            "size_mismatch_samples": size_mm[:10],
            "ledger_only_stale_samples": ledger_stale[:10],
        },
        "applied": False,
    }

    # 자동 수정 — state_without_trade orphan 만 (안전 범위)
    safe_orphans_to_fix = [
        o for o in orphans if o.get("type") == "state_without_trade"
    ]
    if apply_fix and safe_orphans_to_fix:
        ts_tag = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if position_state_path.exists():
            bak = position_state_path.with_suffix(f".bak_audit_{ts_tag}.json")
            shutil.copy2(position_state_path, bak)
            summary["backup_position_state"] = str(bak)
        fixed_n = auto_fix_orphan_state(position_state, safe_orphans_to_fix)
        position_state_path.parent.mkdir(parents=True, exist_ok=True)
        position_state_path.write_text(
            json.dumps({"positions": position_state}, sort_keys=True, indent=2)
            + "\n",
            encoding="utf-8",
        )
        summary["applied"] = True
        summary["fixed"] = {"state_without_trade_removed": fixed_n}

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CRYPTO trade/position ledger 정합성 audit"
    )
    parser.add_argument(
        "--log",
        default=str(_DEFAULT_LOG_PATH),
        help="trade_log.json 경로",
    )
    parser.add_argument(
        "--state",
        default=str(_DEFAULT_POSITION_STATE_PATH),
        help="position_state.json 경로",
    )
    parser.add_argument(
        "--broker-positions",
        default=str(_default_broker_positions_path()),
        help="broker positions JSON 경로 (IMP-353: CRYPTO_BROKER=paper 시 positions_paper.json 자동)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="state_without_trade orphan 자동 제거 (백업 후)",
    )
    parser.add_argument(
        "--stale-hours",
        type=float,
        default=None,
        help="stale 임계값 시간 override (style 기본값 무시)",
    )
    parser.add_argument(
        "--dup-threshold",
        type=int,
        default=_DUP_THRESHOLD_DEFAULT,
        help="duplicate_active_position 임계 (default 1 → 2+개 잡음)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="JSON 출력 (CI / Telegram 통합용)",
    )
    args = parser.parse_args()

    summary = run_audit(
        log_path=Path(args.log),
        position_state_path=Path(args.state),
        broker_positions=_load_broker_positions(Path(args.broker_positions)),
        apply_fix=args.apply,
        stale_hours_override=args.stale_hours,
        dup_threshold=args.dup_threshold,
    )

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    # human-readable
    print("=== CRYPTO Ledger Audit ===")
    if "error" in summary and summary.get("total_trades", 0) == 0:
        print(f"⚠️ {summary['error']}")
        return 0

    print(f"총 trade: {summary.get('total_trades')}")
    print(f"미청산 opener: {summary.get('open_positions')}")
    print(f"PositionState 기록: {summary.get('position_state_records')}")
    print(f"Broker position 기록: {summary.get('broker_position_records')}")
    issues = summary.get("issues", {})
    print()
    print("발견 항목:")
    for k, n in issues.items():
        marker = "🚨" if n > 0 else "✅"
        print(f"  {marker} {k}: {n}")

    details = summary.get("details", {})
    if issues.get("orphan_position", 0) > 0:
        print()
        print("Orphan position 샘플:")
        for o in details["orphan_samples"]:
            print(
                f"  type={o.get('type'):24s} sym={o.get('symbol')}  "
                f"info={ {k: v for k, v in o.items() if k not in ('type','symbol')} }"
            )

    if issues.get("stale_position", 0) > 0:
        print()
        print("Stale position 샘플:")
        for s in details["stale_samples"]:
            print(
                f"  {s['symbol']:10s} {s['direction']:6s} "
                f"age={s['age_hours']}h / thr={s['threshold_hours']}h "
                f"style={s['style']}"
            )

    if issues.get("duplicate_active_position", 0) > 0:
        print()
        print("Duplicate active position top 5:")
        for k, n in details["duplicate_active_position_top5"].items():
            print(f"  {k}: {n}건")

    if issues.get("mode_mismatch", 0) > 0:
        print()
        print("Mode mismatch 샘플:")
        for m in details["mode_mismatch_samples"]:
            print(
                f"  {m['symbol']:10s} {m['direction']:6s} "
                f"opener={m['opener_mode']} / closer={m['closer_mode']}"
            )

    if issues.get("size_mismatch", 0) > 0:
        print()
        print("Size mismatch 샘플 (broker/state 불일치 — 실행 정합 우려):")
        for s in details["size_mismatch_samples"]:
            print(
                f"  {s['symbol']:10s} opener={s['opener_qty']} "
                f"state={s['state_qty']} broker={s['broker_qty']} "
                f"diff={s['rel_diff']:.2%}"
            )

    if issues.get("ledger_only_stale", 0) > 0:
        print()
        print("Ledger-only stale 샘플 (broker==state, trade_log 만 지연 — S2 데이터전용):")
        for s in details["ledger_only_stale_samples"]:
            print(
                f"  {s['symbol']:10s} opener={s['opener_qty']} "
                f"state={s['state_qty']} broker={s['broker_qty']} "
                f"diff={s['rel_diff']:.2%}"
            )

    if args.apply and summary.get("applied"):
        print()
        print(f"✅ 자동 수정 적용 — {summary.get('fixed', {})}")
        if "backup_position_state" in summary:
            print(f"   백업: {summary['backup_position_state']}")
    elif any(v > 0 for v in issues.values()):
        print()
        print(f"💡 자동 수정하려면: python3 {sys.argv[0]} --apply")
        print("   (state_without_trade orphan 만 안전 자동 수정; 그 외는 수동 검토 권장)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
