"""반복실수 cross-day ledger — observe/advisory·record-only 자가발전 도구.

회고(daily_review/pack.json)가 매일 만드는 "교훈"이 *다음 날 반복됐는지*를 추적한다.
자유텍스트 파싱이 아니라 pack.json 의 **구조화 필드**(engine/regime/side/bases/context)로만
mistake_id 시그니처를 도출 → cross-day occurrence 를 append-only jsonl 로 쌓고 read-time 집계한다.

거버넌스(불변):
- **observe/advisory·record-only.** 파라미터/리스크/주문/weapon_weights write 절대 없음.
  learning_loop write 경로 미접촉(codex_optional). 로컬 data/ 만 read/write.
- **record-only·fail-soft·단일 플래그**(CRYPTO_MISTAKE_LEDGER_ENABLED). OFF → no-op.
- response_log.py 패턴 차용: env gate / atomic append(`open("a")`) / pytest-prod-write guard /
  read-time reduce(load_recent_responses 처럼 mutable-row update 없음).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.mistake_ledger")

_PATH = Path("data") / "mistake_ledger.jsonl"

_PROD_LEDGER = Path("/Users/ljm/CRYPTO_PROJECT/data/mistake_ledger.jsonl")

# summarize_ledger.recent_net_r 평균에 쓸 최근 occurrence 개수.
_RECENT_NET_R_N = 5


def _guard_pytest_prod_write(p: Path) -> None:
    """pytest 가 프로덕션 mistake_ledger 에 쓰면 loud fail (response_log 패턴 차용).

    테스트가 prod 파일을 오염시키는 것을 backstop 으로 차단. 프로덕션 런타임
    (PYTEST_CURRENT_TEST 미설정)에서는 no-op.
    """
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        same = p.expanduser().resolve(strict=False) == _PROD_LEDGER.resolve(strict=False)
    except OSError:
        same = False
    if same:
        raise RuntimeError(
            "pytest attempted to write the PRODUCTION mistake_ledger.jsonl; pass an "
            "explicit tmp_path `path=` (tests must never touch the prod ledger)."
        )


def mistake_ledger_enabled() -> bool:
    """정합성 도구 → default ON. CRYPTO_MISTAKE_LEDGER_ENABLED=0 면 no-op."""
    return os.getenv("CRYPTO_MISTAKE_LEDGER_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _rvol_bucket(rvol_15m: Optional[float]) -> str:
    if rvol_15m is None:
        return "na"
    if rvol_15m < 1.0:
        return "lo"
    if rvol_15m < 2.0:
        return "mid"
    return "hi"


def _trend_misaligned(side: str, trend_1h: Optional[str]) -> Optional[bool]:
    """진입 방향이 1h 추세와 역행하는지. trend_1h 미상이면 None."""
    if trend_1h is None:
        return None
    if side == "SHORT" and trend_1h == "bullish":
        return True
    if side == "LONG" and trend_1h == "bearish":
        return True
    return False


def compute_mistake_id(rec: dict) -> str:
    """pack.json 매매레코드에서 구조화 시그니처(mistake_id)를 도출.

    engine/regime/side/bases 는 top-level, trend_1h/rvol_15m 는 context 안. None 안전.
    """
    if not isinstance(rec, dict):
        rec = {}
    engine = rec.get("engine")
    regime = rec.get("regime")
    side = str(rec.get("side", "") or "").upper()
    n_bases = len(rec.get("bases") or [])
    ctx = rec.get("context") or {}
    if not isinstance(ctx, dict):
        ctx = {}
    trend_1h = ctx.get("trend_1h")
    rvol_15m = ctx.get("rvol_15m")
    trend_misaligned = _trend_misaligned(side, trend_1h)
    rvol_bucket = _rvol_bucket(rvol_15m)
    return (
        f"{engine}|{regime}|{side}|trendmis={trend_misaligned}|"
        f"bases{n_bases}|rvol={rvol_bucket}"
    )


def record_occurrence(
    rec: dict,
    date_kst: str,
    *,
    path: Optional[Path] = None,
    enabled: Optional[bool] = None,
    lesson_excerpt: Optional[str] = None,
) -> bool:
    """한 매매의 occurrence 를 jsonl 1줄 append (fail-soft).

    Returns: 기록했으면 True, OFF/실패면 False. 주문/관리 흐름 절대 무영향.
    """
    if enabled is None:
        enabled = mistake_ledger_enabled()
    if not enabled:
        return False
    if not isinstance(rec, dict):
        return False
    ctx = rec.get("context") or {}
    if not isinstance(ctx, dict):
        ctx = {}
    side = str(rec.get("side", "") or "").upper()
    row: dict[str, Any] = {
        "ts": iso_now_kst(),
        "date_kst": date_kst,
        "mistake_id": compute_mistake_id(rec),
        "opener_id": rec.get("opener_id"),
        "engine": rec.get("engine"),
        "regime": rec.get("regime"),
        "side": side,
        "trend_misaligned": _trend_misaligned(side, ctx.get("trend_1h")),
        "n_bases": len(rec.get("bases") or []),
        "rvol_bucket": _rvol_bucket(ctx.get("rvol_15m")),
        "net_r": rec.get("r_multiple_net"),
        "outcome": rec.get("outcome"),
    }
    if lesson_excerpt:
        row["lesson_excerpt"] = lesson_excerpt
    p = path or _PATH
    _guard_pytest_prod_write(p)  # test 오염 backstop (try 밖 = loud)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        return True
    except OSError as exc:
        logger.warning("[mistake_ledger] write fail %s: %s", row.get("mistake_id"), exc)
        return False


def _iter_rows(path: Optional[Path] = None) -> list[dict]:
    """ledger jsonl 전체 행을 dict 리스트로 read (fail-soft → [])."""
    p = path or _PATH
    try:
        if not p.exists():
            return []
        with p.open("r", encoding="utf-8") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError) as exc:  # noqa: BLE001
        logger.warning("[mistake_ledger] read fail %s: %s", p, exc)
        return []
    out: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def summarize_ledger(path: Optional[Path] = None) -> dict[str, dict]:
    """jsonl 전체를 mistake_id 로 reduce (append-only → read-time 집계, mutable update 없음).

    Returns: {mistake_id: {count, first_seen, last_seen, n_days, recent_net_r, sample}}.
    """
    rows = _iter_rows(path)
    agg: dict[str, dict] = {}
    for row in rows:
        mid = row.get("mistake_id")
        if not mid:
            continue
        date = row.get("date_kst")
        bucket = agg.get(mid)
        if bucket is None:
            bucket = {
                "count": 0,
                "first_seen": date,
                "last_seen": date,
                "_dates": set(),
                "_net_rs": [],  # (ts, net_r) — recent 평균용, 시간순
                "sample": {
                    "engine": row.get("engine"),
                    "regime": row.get("regime"),
                    "side": row.get("side"),
                    "trend_misaligned": row.get("trend_misaligned"),
                    "n_bases": row.get("n_bases"),
                    "rvol_bucket": row.get("rvol_bucket"),
                },
            }
            agg[mid] = bucket
        bucket["count"] += 1
        if date is not None:
            bucket["_dates"].add(date)
            # first/last_seen 은 date 문자열(YYYY-MM-DD) 사전순 = 날짜순.
            if bucket["first_seen"] is None or date < bucket["first_seen"]:
                bucket["first_seen"] = date
            if bucket["last_seen"] is None or date > bucket["last_seen"]:
                bucket["last_seen"] = date
        net_r = row.get("net_r")
        if isinstance(net_r, (int, float)):
            bucket["_net_rs"].append((row.get("ts") or "", float(net_r)))

    out: dict[str, dict] = {}
    for mid, bucket in agg.items():
        net_rs = [v for _, v in sorted(bucket["_net_rs"], key=lambda x: x[0])]
        recent = net_rs[-_RECENT_NET_R_N:]
        recent_net_r = round(sum(recent) / len(recent), 4) if recent else None
        # 반복실수 판정: 같은 시그니처라도 win/loss 가 섞일 수 있다(손실 반복 vs 가끔 통하는 패턴).
        # loss_rate·mean_net_r 로 '진짜 반복실수'(반복+손실)와 valid 패턴을 구분한다.
        loss_count = sum(1 for v in net_rs if v < 0)
        win_count = len(net_rs) - loss_count
        mean_net_r = round(sum(net_rs) / len(net_rs), 4) if net_rs else None
        loss_rate = round(loss_count / len(net_rs), 3) if net_rs else None
        out[mid] = {
            "count": bucket["count"],
            "first_seen": bucket["first_seen"],
            "last_seen": bucket["last_seen"],
            "n_days": len(bucket["_dates"]),
            "loss_count": loss_count,
            "win_count": win_count,
            "loss_rate": loss_rate,
            "mean_net_r": mean_net_r,
            "recent_net_r": recent_net_r,
            "sample": bucket["sample"],
        }
    return out


def recurring(path: Optional[Path] = None, min_days: int = 2) -> list[dict]:
    """여러 날 반복(n_days>=min_days)된 mistake_id 를 '손실 반복' 우선 정렬 반환.

    정렬: mean_net_r 오름차순(가장 손실 큰 시그니처 위로) → 동률 count desc. win 반복
    (mean_net_r>=0, valid 패턴)은 아래로 밀려, 상단이 '진짜 반복실수'(반복+손실)가 된다.
    Returns: [{"mistake_id", count, n_days, loss_rate, mean_net_r, recent_net_r, sample, ...}, ...].
    """
    summary = summarize_ledger(path)
    items = [
        {"mistake_id": mid, **stats}
        for mid, stats in summary.items()
        if stats["n_days"] >= min_days
    ]
    items.sort(key=lambda d: (
        d.get("mean_net_r") if d.get("mean_net_r") is not None else 0.0,
        -d["count"],
    ))
    return items


__all__ = (
    "mistake_ledger_enabled",
    "compute_mistake_id",
    "record_occurrence",
    "summarize_ledger",
    "recurring",
)
