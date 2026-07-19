"""심볼 집중관찰 베이스 컨텍스트 (HTF 추세·근거·강 S/R·매물대).

대표님 2026-07-16: 집중관찰 카드 본체 = 잘 안 바뀌는 베이스.
  - 월/주/일/4h/1h 추세 + 판단 근거
  - 강한 지지/저항 (HTF S/R · VPVR)
  - **TF별 갱신**: 봉 마감 또는 레이어 TTL (1h/4h/1d/1w/1mo 각각)
  - 유력 전략은 카드 오버레이(entry_decision) — 본 모듈 범위 밖

순수 산출 + 디스크 캐시. 주문 경로 무관. fail-soft.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("crypto.trade.observe.symbol_base")

# TF 스펙: (key, snapshot_attr, ema_fast, ema_slow, horizon_label_ko, weight)
# btc_multitf_state 와 동일 엔진(EMA 정배열) — 월봉은 history 짧아 8/21.
_TF_SPECS: Tuple[Tuple[str, str, int, int, str, float], ...] = (
    ("1mo", "candles_1mo", 8, 21, "장기(월)", 2.0),
    ("1w", "candles_1w", 20, 50, "장기(주)", 2.5),
    ("1d", "candles_1d", 20, 50, "중장기(일)", 2.0),
    ("4h", "candles_4h", 20, 50, "중기(4h)", 1.5),
    ("1h", "candles_1h", 20, 50, "중단기(1h)", 1.0),
)

_HTF_SR_TFS = ("4h", "1d", "1w")
_KO = {"bullish": "상승", "bearish": "하락"}

# 레이어별 최대 나이(초). 봉 마감 키가 바뀌면 TTL 전이라도 갱신.
# env 오버라이드: CRYPTO_SYMBOL_BASE_TTL_1H / _4H / _1D / _1W / _1MO / _STRUCTURE (초, 수치 튜닝)
_LAYER_TTL_DEFAULT: Dict[str, int] = {
    "1h": 60 * 60,            # ~1시간 (1h 봉)
    "4h": 4 * 60 * 60,        # ~4시간
    "1d": 24 * 60 * 60,       # ~1일
    "1w": 7 * 24 * 60 * 60,   # ~1주
    "1mo": 28 * 24 * 60 * 60, # ~1달
    "structure": 4 * 60 * 60, # 강 S/R·VPVR ≈ 4h 리듬
}


def _layer_ttl(layer: str) -> int:
    env_key = {
        "1h": "CRYPTO_SYMBOL_BASE_TTL_1H",
        "4h": "CRYPTO_SYMBOL_BASE_TTL_4H",
        "1d": "CRYPTO_SYMBOL_BASE_TTL_1D",
        "1w": "CRYPTO_SYMBOL_BASE_TTL_1W",
        "1mo": "CRYPTO_SYMBOL_BASE_TTL_1MO",
        "structure": "CRYPTO_SYMBOL_BASE_TTL_STRUCTURE",
    }.get(layer)
    default = _LAYER_TTL_DEFAULT.get(layer, 3600)
    if not env_key:
        return default
    try:
        v = int(os.getenv(env_key, str(default)))
        return v if v >= 60 else default
    except (TypeError, ValueError):
        return default


def _ttl_sec() -> int:
    """전체 강제 재계산 상한 — 가장 짧은 레이어(1h) 기준. 레거시 호환."""
    try:
        v = int(os.getenv("CRYPTO_SYMBOL_BASE_TTL_SEC", str(_layer_ttl("1h"))))
        return v if v >= 60 else _layer_ttl("1h")
    except (TypeError, ValueError):
        return _layer_ttl("1h")


def _bar_close_id(candles: Sequence[Any]) -> Optional[str]:
    """마지막 닫힌 봉 식별자 — 봉이 바뀌면 레이어 갱신."""
    if not candles:
        return None
    c = candles[-1]
    ts = getattr(c, "timestamp", None)
    if ts is None:
        ts = getattr(c, "open_time", None)
    if ts is None:
        try:
            return f"c:{float(getattr(c, 'close', 0) or 0):.8g}"
        except (TypeError, ValueError):
            return None
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.isoformat()
    try:
        # ms or sec epoch
        t = float(ts)
        if t > 1e12:
            t = t / 1000.0
        return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return str(ts)


def base_dir(data_dir: str | Path = "data") -> Path:
    """캐시 루트 = <data_dir>/observe/symbol_base/.

    data_dir 인자를 항상 존중(테스트 격리·export 경로). Settings 절대경로로 덮지 않음.
    """
    return Path(data_dir) / "observe" / "symbol_base"


def base_path(symbol: str, data_dir: str | Path = "data") -> Path:
    return base_dir(data_dir) / f"{str(symbol).upper()}.json"


def load_symbol_base(symbol: str, data_dir: str | Path = "data") -> Optional[Dict[str, Any]]:
    p = base_path(symbol, data_dir)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _layer_age_stale(layer: Optional[Dict[str, Any]], layer_key: str) -> bool:
    if not layer:
        return True
    ttl = _layer_ttl(layer_key)
    try:
        ts = float(layer.get("updated_ts") or 0)
    except (TypeError, ValueError):
        return True
    if ts <= 0:
        return True
    return (time.time() - ts) > ttl


def is_layer_stale(
    base: Optional[Dict[str, Any]],
    layer_key: str,
    *,
    new_bar_id: Optional[str] = None,
) -> bool:
    """레이어 stale = 데이터 없음 · 봉 마감 변경 · 레이어 TTL 초과."""
    if not base:
        return True
    layers = base.get("layers") if isinstance(base.get("layers"), dict) else {}
    layer = layers.get(layer_key) if isinstance(layers, dict) else None
    if not layer:
        # v1 캐시: 전체 updated_ts + 전역 TTL 폴백
        if base.get("schema") == "symbol_base.v1" or not layers:
            try:
                ts = float(base.get("updated_ts") or 0)
            except (TypeError, ValueError):
                return True
            return ts <= 0 or (time.time() - ts) > _layer_ttl(layer_key)
        return True
    if new_bar_id is not None and layer.get("bar_id") and new_bar_id != layer.get("bar_id"):
        return True
    return _layer_age_stale(layer, layer_key)


def is_base_stale(
    base: Optional[Dict[str, Any]],
    *,
    ttl_sec: Optional[int] = None,
    snapshot: Any = None,
) -> bool:
    """하나라도 갱신 필요하면 True. ttl_sec 지정 시 레거시 전역 TTL만 사용."""
    if not base:
        return True
    if ttl_sec is not None:
        try:
            ts = float(base.get("updated_ts") or 0)
        except (TypeError, ValueError):
            return True
        return ts <= 0 or (time.time() - ts) > max(60, int(ttl_sec))
    # 레이어 단위
    if snapshot is not None:
        for key, attr, _f, _s, _lab, _w in _TF_SPECS:
            cs = tuple(getattr(snapshot, attr, ()) or ())
            bid = _bar_close_id(cs)
            if is_layer_stale(base, key, new_bar_id=bid):
                return True
        if is_layer_stale(base, "structure"):
            return True
        return False
    # snapshot 없으면 최단 레이어(1h) 기준
    return is_layer_stale(base, "1h") or is_layer_stale(base, "structure")


def save_symbol_base(base: Dict[str, Any], data_dir: str | Path = "data") -> Optional[Path]:
    sym = str(base.get("symbol") or "").upper()
    if not sym:
        return None
    p = base_path(sym, data_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
        return p
    except OSError as exc:
        logger.warning("[symbol_base] save failed %s: %s", sym, exc)
        return None


def _trend_label(candles: Sequence[Any], fast: int, slow: int) -> Optional[str]:
    try:
        from trade.observe.analysis.technical import trend_direction_from_candles
        return trend_direction_from_candles(candles, fast=fast, slow=slow)
    except Exception:  # noqa: BLE001
        return None


def _horizon_summary(per_tf: Dict[str, Optional[str]]) -> Dict[str, str]:
    """장기/중장기/중기/중단기 한 줄 요약 (표시용)."""
    def _pick(*keys: str) -> str:
        for k in keys:
            v = per_tf.get(k)
            if v in ("bullish", "bearish"):
                return _KO[v]
        return "미상"

    return {
        "long_term": _pick("1mo", "1w"),
        "mid_long": _pick("1d"),
        "mid": _pick("4h"),
        "short_mid": _pick("1h"),
    }


def _build_reasons(per_tf: Dict[str, Optional[str]]) -> List[str]:
    reasons: List[str] = []
    for key, _attr, fast, slow, label_ko, _w in _TF_SPECS:
        t = per_tf.get(key)
        if t == "bullish":
            reasons.append(f"{label_ko}: EMA{fast}>{slow} 정배열(상승)")
        elif t == "bearish":
            reasons.append(f"{label_ko}: EMA{fast}<{slow} 역배열(하락)")
        else:
            reasons.append(f"{label_ko}: 데이터 부족 또는 중립")
    # 정렬 점수
    score = 0
    n = 0
    for k in ("1w", "1d", "4h", "1h"):
        t = per_tf.get(k)
        if t == "bullish":
            score += 1
            n += 1
        elif t == "bearish":
            score -= 1
            n += 1
    if n:
        if score >= 2:
            reasons.insert(0, f"상위TF 정렬: 상승 우위({score:+d}/{n})")
        elif score <= -2:
            reasons.insert(0, f"상위TF 정렬: 하락 우위({score:+d}/{n})")
        else:
            reasons.insert(0, f"상위TF 정렬: 혼조({score:+d}/{n})")
    return reasons


def _strong_levels(snapshot: Any, mark: float) -> Tuple[
    Optional[float], Optional[float], List[Dict[str, Any]], List[Dict[str, Any]]
]:
    """HTF S/R 강 레벨. nearest strong + top lists."""
    supports: List[Dict[str, Any]] = []
    resistances: List[Dict[str, Any]] = []
    try:
        from trade.levels.api import build_sr_map, select_directional_sr
        srmap = build_sr_map(snapshot, tfs=_HTF_SR_TFS)
        if srmap is None or not srmap.by_tf or mark <= 0:
            return None, None, supports, resistances
        d = select_directional_sr(srmap, _HTF_SR_TFS, float(mark))
        ss = float(d.nearest_support.center) if d.nearest_support is not None else None
        rr = float(d.nearest_resistance.center) if d.nearest_resistance is not None else None
        # collect graded zones for display (cap 3 each)
        for tf in _HTF_SR_TFS:
            tl = srmap.by_tf.get(tf)
            if tl is None:
                continue
            for z in list(getattr(tl, "supports", ()) or [])[:4]:
                try:
                    c = float(getattr(z, "center", 0) or 0)
                    if c > 0:
                        supports.append({
                            "price": c, "tf": tf,
                            "lo": float(getattr(z, "lo", c) or c),
                            "hi": float(getattr(z, "hi", c) or c),
                        })
                except (TypeError, ValueError):
                    continue
            for z in list(getattr(tl, "resistances", ()) or [])[:4]:
                try:
                    c = float(getattr(z, "center", 0) or 0)
                    if c > 0:
                        resistances.append({
                            "price": c, "tf": tf,
                            "lo": float(getattr(z, "lo", c) or c),
                            "hi": float(getattr(z, "hi", c) or c),
                        })
                except (TypeError, ValueError):
                    continue
        # de-dup by price proximity ~0.3%
        def _dedup(rows: List[Dict[str, Any]], prefer_near: Optional[float]) -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for r in sorted(rows, key=lambda x: abs((x["price"] - (prefer_near or x["price"])))):
                if any(abs(r["price"] - o["price"]) / max(r["price"], 1e-9) < 0.003 for o in out):
                    continue
                out.append(r)
                if len(out) >= 3:
                    break
            return out

        supports = _dedup(supports, ss)
        resistances = _dedup(resistances, rr)
        return ss, rr, supports, resistances
    except Exception as exc:  # noqa: BLE001
        logger.debug("[symbol_base] sr failed: %r", exc)
        return None, None, supports, resistances


def _load_vpvr(symbol: str) -> Optional[Dict[str, Any]]:
    try:
        from config.settings import Settings
        p = Path(Settings.vpvr_nodes_path)
        if not p.exists():
            return None
        all_n = json.loads(p.read_text(encoding="utf-8")) or {}
        node = all_n.get(str(symbol).upper())
        return node if isinstance(node, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _confidence(per_tf: Dict[str, Optional[str]]) -> float:
    num = den = 0.0
    for key, _a, _f, _s, _lab, weight in _TF_SPECS:
        lab = per_tf.get(key)
        if lab == "bullish":
            num += weight
            den += weight
        elif lab == "bearish":
            num -= weight
            den += weight
    return round((num / den), 4) if den > 0 else 0.0


def _structure_block(snapshot: Any, mark: float, sym: str) -> Dict[str, Any]:
    ss, rr, sup_list, res_list = _strong_levels(snapshot, mark)
    vpvr = _load_vpvr(sym)
    if ss is None and isinstance(vpvr, dict):
        try:
            v = float(vpvr.get("val") or 0)
            if v > 0:
                ss = v
        except (TypeError, ValueError):
            pass
    if rr is None and isinstance(vpvr, dict):
        try:
            v = float(vpvr.get("vah") or 0)
            if v > 0:
                rr = v
        except (TypeError, ValueError):
            pass
    now = time.time()
    # structure bar id = 4h last close (S/R cadence)
    cs4 = tuple(getattr(snapshot, "candles_4h", ()) or ())
    return {
        "updated_ts": now,
        "bar_id": _bar_close_id(cs4),
        "strong_support": ss,
        "strong_resistance": rr,
        "supports": sup_list,
        "resistances": res_list,
        "vpvr": (
            {"poc": vpvr.get("poc"), "vah": vpvr.get("vah"), "val": vpvr.get("val")}
            if isinstance(vpvr, dict)
            else None
        ),
        "ttl_sec": _layer_ttl("structure"),
    }


def _assemble_display(sym: str, mark: Optional[float], layers: Dict[str, Any], structure: Dict[str, Any]) -> Dict[str, Any]:
    per_tf: Dict[str, Optional[str]] = {}
    for key, _a, _f, _s, _lab, _w in _TF_SPECS:
        layer = layers.get(key) or {}
        t = layer.get("trend")
        per_tf[key] = t if t in ("bullish", "bearish") else None
    now = time.time()
    return {
        "symbol": sym,
        "mark_price": mark if mark and mark > 0 else None,
        "updated_ts": now,
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "ttl_sec": _ttl_sec(),
        "layer_ttls": {k: _layer_ttl(k) for k in list(_LAYER_TTL_DEFAULT.keys())},
        "layers": layers,
        "per_tf_trend": per_tf,
        "horizon": _horizon_summary(per_tf),
        "trend_confidence": _confidence(per_tf),
        "reasons": _build_reasons(per_tf),
        "strong_support": structure.get("strong_support"),
        "strong_resistance": structure.get("strong_resistance"),
        "supports": structure.get("supports") or [],
        "resistances": structure.get("resistances") or [],
        "vpvr": structure.get("vpvr"),
        "schema": "symbol_base.v2",
    }


def compute_symbol_base(snapshot: Any) -> Optional[Dict[str, Any]]:
    """MarketSnapshot → 베이스 dict (전 레이어 풀 재계산)."""
    if snapshot is None:
        return None
    sym = str(getattr(snapshot, "symbol", "") or "").upper()
    if not sym:
        return None
    try:
        mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    except (TypeError, ValueError):
        mark = 0.0

    now = time.time()
    layers: Dict[str, Any] = {}
    for key, attr, fast, slow, _label, _weight in _TF_SPECS:
        cs = tuple(getattr(snapshot, attr, ()) or ())
        lab = _trend_label(cs, fast, slow) if len(cs) >= slow else None
        layers[key] = {
            "trend": lab,
            "updated_ts": now,
            "bar_id": _bar_close_id(cs),
            "ttl_sec": _layer_ttl(key),
            "ema": f"{fast}/{slow}",
        }
    structure = _structure_block(snapshot, mark, sym)
    layers["structure"] = {
        "updated_ts": structure["updated_ts"],
        "bar_id": structure.get("bar_id"),
        "ttl_sec": _layer_ttl("structure"),
    }
    return _assemble_display(sym, mark, layers, structure)


def refresh_symbol_base_if_stale(
    snapshot: Any,
    data_dir: str | Path = "data",
    *,
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """레이어 단위 갱신: stale TF·structure만 재계산. force=전량."""
    sym = str(getattr(snapshot, "symbol", "") or "").upper()
    if not sym:
        return None
    existing = load_symbol_base(sym, data_dir)
    if force or not existing:
        base = compute_symbol_base(snapshot)
        if base is None:
            return existing
        save_symbol_base(base, data_dir)
        return base

    if not is_base_stale(existing, snapshot=snapshot):
        # mark 만 최신화(싸게) — 표시용
        try:
            mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
            if mark > 0 and existing.get("mark_price") != mark:
                existing = dict(existing)
                existing["mark_price"] = mark
                save_symbol_base(existing, data_dir)
        except (TypeError, ValueError):
            pass
        return existing

    try:
        mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    except (TypeError, ValueError):
        mark = 0.0

    layers = dict(existing.get("layers") or {}) if isinstance(existing.get("layers"), dict) else {}
    # v1 → 빈 layers 시 풀 재계산
    if not layers or existing.get("schema") != "symbol_base.v2":
        base = compute_symbol_base(snapshot)
        if base:
            save_symbol_base(base, data_dir)
        return base or existing

    now = time.time()
    changed = False
    for key, attr, fast, slow, _label, _weight in _TF_SPECS:
        cs = tuple(getattr(snapshot, attr, ()) or ())
        bid = _bar_close_id(cs)
        if is_layer_stale(existing, key, new_bar_id=bid):
            lab = _trend_label(cs, fast, slow) if len(cs) >= slow else None
            layers[key] = {
                "trend": lab,
                "updated_ts": now,
                "bar_id": bid,
                "ttl_sec": _layer_ttl(key),
                "ema": f"{fast}/{slow}",
            }
            changed = True

    # structure from existing display fields if layer not stale
    if is_layer_stale(existing, "structure"):
        structure = _structure_block(snapshot, mark, sym)
        layers["structure"] = {
            "updated_ts": structure["updated_ts"],
            "bar_id": structure.get("bar_id"),
            "ttl_sec": _layer_ttl("structure"),
        }
        changed = True
    else:
        structure = {
            "strong_support": existing.get("strong_support"),
            "strong_resistance": existing.get("strong_resistance"),
            "supports": existing.get("supports") or [],
            "resistances": existing.get("resistances") or [],
            "vpvr": existing.get("vpvr"),
        }

    if not changed:
        return existing

    base = _assemble_display(sym, mark, layers, structure)
    save_symbol_base(base, data_dir)
    return base


def load_all_bases(
    symbols: Sequence[str],
    data_dir: str | Path = "data",
) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for s in symbols:
        b = load_symbol_base(s, data_dir)
        if b:
            out[str(s).upper()] = b
    return out


__all__ = [
    "base_dir",
    "base_path",
    "compute_symbol_base",
    "is_base_stale",
    "is_layer_stale",
    "load_all_bases",
    "load_symbol_base",
    "refresh_symbol_base_if_stale",
    "save_symbol_base",
]
