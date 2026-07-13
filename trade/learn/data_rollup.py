"""IMP-279 — 일일 데이터 롤업 + raw prune (경험·학습 데이터 라이프사이클).

배경(2026-05-31 토론): entry_decisions ~7,300/일, trade_journal 25K줄/6.5MB 등 raw가
한 파일에 무한 누적 → export 성능 저하 + 후처리 골치. 매 KST 일경계에 그날 raw를
*집계*로 압축(영구 보존)하고, raw 는 N일 후 gzip 아카이브 후 prune.

설계 원칙:
- **멱등 전체 재계산**: 매번 그날 raw 에서 집계를 재계산해 덮어쓴다(증분 아님 → 중복 불가).
- **파일별 tz**: entry_decisions/shadow=KST `ts`, journal=KST `timestamp`, trade_log=KST `ts`
  (writer `trade_logger.iso_now_kst` — 적대적 검증으로 정정, 모두 offset-aware).
  → 각 파일 자기 tz 로 파싱해 KST 일자로 버킷팅.
- **안전 prune**: gzip 아카이브 후 atomic `.tmp`+os.replace 필터 재작성. entry_decisions/shadow/
  **journal** prune(consumer write/recent-only + critical_backup/gzip 아카이브 보존). **trade_log 만
  prune 금지**(자가발전 paired-trade 진실원).
- 순수 집계 함수(`aggregate_*`)는 이미 로드된 rows 만 받음(단위테스트 가능).

플래그: CRYPTO_DATA_ROLLUP_ENABLED(default 1) / CRYPTO_ROLLUP_RETAIN_DAYS(14) / CRYPTO_ROLLUP_HOUR(0).
"""

from __future__ import annotations

import gzip
import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from trade.infra.common.time_utils import KST, now_kst
from config.settings import PROJECT_ROOT, Settings

# 경로 SSOT (DATA_LAYER_AUDIT_REDESIGN §5-B): cwd 의존 상대경로 제거 → PROJECT_ROOT 절대.
_DEFAULT_DATA_DIR = str(PROJECT_ROOT / "data")
_DEFAULT_REPORTS_DIR = str(PROJECT_ROOT / "reports")

# DATA_LAYER §5-D-2: D-2 폴더 mv 후 롤업 소스가 learning/ledger/observe/state 로 흩어짐
# → flat data_dir/filename 모델 폐기, 파일별 settings SSOT 로 수렴. 단 테스트는 explicit
# data_dir/reports_dir(tmp flat)를 넘기므로(격리) data_dir=None(프로덕션)=settings, explicit=flat.
# 매핑: 파일명 → (Settings 필드, 테스트 flat-override base: 'data'|'reports').
_ROLLUP_SRC: Dict[str, Tuple[str, str]] = {
    "entry_decisions.jsonl": ("entry_decisions_path", "data"),
    "shadow_trades.jsonl": ("shadow_trades_path", "data"),
    "trade_journal.jsonl": ("journal_path", "reports"),
    "trade_log.json": ("trade_log_path", "data"),
    "response_log.jsonl": ("response_log_path", "data"),
    "ai_native_entry_params.jsonl": ("ai_native_entry_params_path", "data"),
    "ai_native_actions.jsonl": ("ai_native_actions_path", "data"),
    "macro_metrics.jsonl": ("macro_metrics_path", "data"),
    "universe_history.jsonl": ("universe_history_path", "data"),
    "pending_actions.jsonl": ("pending_actions_path", "data"),
    "would_manage_route.jsonl": ("would_manage_route_path", "reports"),
    "scenario_transitions.jsonl": ("scenario_transitions_path", "reports"),
    "mfe_path.jsonl": ("mfe_path_log_path", "reports"),
    "would_thesis_exit.jsonl": ("would_thesis_exit_path", "reports"),
    "edge_observe.jsonl": ("edge_observe_path", "reports"),
    "data_rollup_state.json": ("data_rollup_state_path", "data"),
}


def _src(filename: str, data_dir: Optional[str], reports_dir: Optional[str]) -> Path:
    """롤업 소스 경로. 프로덕션(data_dir=None)=settings SSOT, 테스트(explicit)=flat override."""
    field, base = _ROLLUP_SRC[filename]
    if data_dir is None:
        return getattr(Settings, field)
    return Path(reports_dir if base == "reports" else data_dir) / filename


def _rollups_dir(data_dir: Optional[str]) -> Path:
    return Settings.rollups_dir if data_dir is None else Path(data_dir) / "rollups"


def _archive_dir(data_dir: Optional[str]) -> Path:
    # archive 는 D-2 에서 이동 안 함(data/archive 유지). Settings.data_dir(불변 base) 기준.
    return Settings.data_dir / "archive" if data_dir is None else Path(data_dir) / "archive"

logger = logging.getLogger("crypto.data_rollup")


# ─── env ───────────────────────────────────────────────────────────────────

def rollup_enabled() -> bool:
    return os.getenv("CRYPTO_DATA_ROLLUP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def retain_days() -> int:
    try:
        v = int(float(os.getenv("CRYPTO_ROLLUP_RETAIN_DAYS", "14")))
        return v if v >= 1 else 14
    except (TypeError, ValueError):
        return 14


def archive_retain_days() -> int:
    """gz 아카이브(raw 원본 압축본) 보존 일수 — 이보다 오래된 ``pruned_*.jsonl.gz`` 삭제.

    일자별 요약(``rollups/*.json`` — 엔진×레짐×스타일 count·mean_conviction 등 '쓸만한 내용')은
    영구 보존이라 raw 원본 gz 는 그 후 안전 삭제(무한증가 봉합). 하한 7 = 어떤 값이든 한 주 내
    gz 는 보존."""
    try:
        v = int(float(os.getenv("CRYPTO_ARCHIVE_RETAIN_DAYS", "56")))
        return v if v >= 7 else 7
    except (TypeError, ValueError):
        return 56


def rollup_hour() -> int:
    try:
        v = int(float(os.getenv("CRYPTO_ROLLUP_HOUR", "0")))
        return v if 0 <= v <= 23 else 0
    except (TypeError, ValueError):
        return 0


# ─── paths ─────────────────────────────────────────────────────────────────

def _round_trip_cost() -> float:
    try:
        from trade.learn.shadow_runner import _round_trip_cost_pct
        return _round_trip_cost_pct()
    except Exception:  # noqa: BLE001
        return 0.13


def _kst_day(ts: Any, *, assume_utc: bool = False) -> Optional[str]:
    """ts(iso) → KST 'YYYY-MM-DD'. naive 면 assume_utc 로 tz 부여."""
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        from datetime import timezone as _tz
        dt = dt.replace(tzinfo=(_tz.utc if assume_utc else KST))
    return dt.astimezone(KST).strftime("%Y-%m-%d")


def _pct_buckets(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"n": 0, "p50": None, "p90": None, "mean": None}
    s = sorted(values)
    p90 = s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))]
    return {
        "n": len(s),
        "p50": round(median(s), 4),
        "p90": round(p90, 4),
        "mean": round(sum(s) / len(s), 4),
    }


# ─── pure aggregators (rows already filtered to the target KST day) ──────────

def aggregate_entry_decisions(rows: List[dict]) -> Dict[str, Any]:
    by: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "conviction_sum": 0.0, "n_bases_sum": 0})
    for r in rows:
        key = f"{r.get('chosen_engine','?')}|{r.get('regime','?')}|{r.get('trade_style','?')}|{r.get('side','?')}"
        b = by[key]
        b["count"] += 1
        try:
            b["conviction_sum"] += float(r.get("conviction") or 0.0)
            b["n_bases_sum"] += int(r.get("n_bases") or 0)
        except (TypeError, ValueError):
            pass
    out = {}
    for k, b in by.items():
        n = b["count"]
        out[k] = {
            "count": n,
            "mean_conviction": round(b["conviction_sum"] / n, 4) if n else None,
            "mean_n_bases": round(b["n_bases_sum"] / n, 2) if n else None,
        }
    return {"total": len(rows), "by_engine_regime_style_side": out}


def _block_reason_prefix(reason: Any) -> str:
    s = str(reason or "")
    return s.split(":", 1)[0].strip()[:48] if s else "?"


def aggregate_shadow(rows: List[dict]) -> Dict[str, Any]:
    cost = _round_trip_cost()
    by: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "wins": 0, "net": [], "horizon": [], "mfe": [], "mae": [],
                 "touched_sl": 0, "touched_tp": 0}
    )
    reasons: Dict[str, int] = defaultdict(int)
    for r in rows:
        if r.get("status") != "closed":
            continue
        key = f"{r.get('preset_name','?')}|{r.get('tier','?')}|{r.get('side','?')}|{_block_reason_prefix(r.get('block_reason'))}"
        b = by[key]
        b["count"] += 1
        reasons[_block_reason_prefix(r.get("block_reason"))] += 1
        wp = r.get("would_pnl_pct")
        if isinstance(wp, (int, float)):
            # #14 (Codex thread 019eec66): win 은 *net*(비용차감) 기준. gross wp>0 는 비용 후 음수
            # small-win 을 win 으로 세 win-rate 를 낙관오염(horizon-mode 서 would_tp1 dead → 사실상
            # gross). would_net_pnl_pct 우선, 없으면 wp-cost. geometry-mode would_tp1=실 TP1 hit 유지.
            wn = r.get("would_net_pnl_pct")
            if not isinstance(wn, (int, float)):
                wn = float(wp) - cost
            if wn > 0 or r.get("close_reason") == "would_tp1":
                b["wins"] += 1
            # W4 배치C (shadow-win-vs-net-metric-skew): net 분포도 win 판정과 **동일 값**(wn =
            # would_net_pnl_pct 우선, 없으면 wp−cost)으로 축적 — 구 코드는 win 은 wn 으로 판정하면서
            # 분포는 항상 wp−cost 라 두 지표의 코호트 정의가 갈라져(부분청산 회계 등) 교차 해석이
            # 어긋났다. would_net 부재 레코드는 wn=wp−cost 라 기존과 byte-identical.
            b["net"].append(round(float(wn), 4))
        for fld, key2 in (("horizon_return_pct", "horizon"), ("mfe_pct", "mfe"), ("mae_pct", "mae")):
            v = r.get(fld)
            if isinstance(v, (int, float)):
                b[key2].append(float(v))
        if r.get("touched_sl"):
            b["touched_sl"] += 1
        if r.get("touched_tp"):
            b["touched_tp"] += 1
    out = {}
    for k, b in by.items():
        n = b["count"]
        out[k] = {
            "count": n,
            "win_rate_pct": round(b["wins"] / n * 100.0, 1) if n else None,
            "net_pnl_pct": _pct_buckets(b["net"]),
            "horizon_return_pct": _pct_buckets(b["horizon"]),
            "mfe_pct": _pct_buckets(b["mfe"]),
            "mae_pct": _pct_buckets(b["mae"]),
            "touched_sl_rate": round(b["touched_sl"] / n, 3) if n else None,
            "touched_tp_rate": round(b["touched_tp"] / n, 3) if n else None,
        }
    closed = sum(1 for r in rows if r.get("status") == "closed")
    return {"total": len(rows), "closed": closed,
            "by_preset_tier_side_reason": out, "block_reason_dist": dict(reasons)}


def aggregate_journal(rows: List[dict]) -> Dict[str, Any]:
    by_event: Dict[str, int] = defaultdict(int)
    block_reasons: Dict[str, int] = defaultdict(int)
    for r in rows:
        et = r.get("event_type") or r.get("event") or "?"
        by_event[et] += 1
        if str(et).endswith("blocked"):
            reason = (r.get("payload") or {}).get("reason")
            if reason:
                import re as _re
                block_reasons[_re.sub(r"[0-9.+\-]+", "#", str(reason))[:60]] += 1
    top = dict(sorted(block_reasons.items(), key=lambda kv: kv[1], reverse=True)[:15])
    return {"total": len(rows), "by_event_type": dict(by_event), "top_block_reasons": top}


def aggregate_trade_log_positions(positions: List[Any]) -> Dict[str, Any]:
    """signal×direction 집계 — **SSOT `CleanPosition` 입력**(IMP-318 / 검수 #3).

    구 `aggregate_trade_log(arr)`(row-level)는 ①partial close 를 closer row 마다 이중카운트
    ②gross row pnl_pct ③날짜컷이 한 포지션을 close-day 별로 분할 → cross-day/partial 불일치.
    → `position_reconstructor`(opener당 1포지션 병합·net-R·fee반영) 결과만 받아 집계한다.
    포지션의 final-close 가 그 날에 속하는지(날짜 배정)는 호출자가 필터한다.
    pnl_pct = CleanPosition.pnl_pct(=net/notional·fee반영), net-R = r_multiple_net.

    P3-2 (S5): additive `by_strategy` 축(키 = strategy_id|src_or_signal|direction, 미태깅="untagged"
    격리) — 값 구조는 `by_signal_direction` 동형. 엔진 귀속 SSOT(2026-07-07): 키의 signal 차원은
    `source_engine or signal` — scenario 단일경로 이후 signal="ZoneScenario" 로 붕괴한 발원 엔진을
    복원하고(source_engine 있으면 원엔진), 미보존 레코드는 기존 signal 로 폴백(하위호환). `by_signal_direction`
    은 무변경(source_engine 미적용 — byte-identical, 기존 소비자 무영향). 코호트 위생(deep-review A 교정 2026-07-07):
      · venue 필터 = 호출자 상속(rollup_day → reconstruct_positions(venue=resolve_learning_venue)).
      · fill-artifact 격리(entry_stale_fake_win/fill_artifact/external_close_estimate) =
        **by_strategy 축 자체 적용**(apply_fill_artifact_guard — 전략 성과 되먹임용 clean cohort).
      · by_signal_direction 은 역사적 미격리 코호트 그대로(byte-identical — 기존 소비자 무영향).
    """
    def _new_bucket() -> Dict[str, Any]:
        return {"count": 0, "wins": 0, "pnl_sum": 0.0, "fee_sum": 0.0, "net_r": []}

    def _accumulate(b: Dict[str, Any], p: Any) -> None:
        b["count"] += 1
        if str(getattr(p, "outcome", "")) == "win":
            b["wins"] += 1
        try:
            b["pnl_sum"] += float(getattr(p, "pnl_pct", 0.0) or 0.0)
            b["fee_sum"] += float(getattr(p, "total_fee", 0.0) or 0.0)
        except (TypeError, ValueError):
            pass
        nr = getattr(p, "r_multiple_net", None)
        if nr is not None:
            b["net_r"].append(float(nr))

    def _finalize(by_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, b in by_map.items():
            n = b["count"]
            nr = b["net_r"]
            out[k] = {
                "count": n,
                "win_rate_pct": round(b["wins"] / n * 100.0, 1) if n else None,
                "sum_pnl_pct": round(b["pnl_sum"], 4),
                "sum_fee": round(b["fee_sum"], 4),
                # IMP-318(#3): fee 반영 net-R(학습 신호) — gross 대비 신뢰.
                "sum_net_r": round(sum(nr), 4) if nr else 0.0,
                "mean_net_r": round(sum(nr) / len(nr), 4) if nr else None,
                "n_net_r": len(nr),
            }
        return out

    by: Dict[str, Dict[str, Any]] = defaultdict(_new_bucket)
    # P3-2 (S5): 전략×신호×방향 additive 축. 기존 by_signal_direction 은 무변경(소비자 무영향).
    by_strat: Dict[str, Dict[str, Any]] = defaultdict(_new_bucket)
    for p in positions:
        signal = getattr(p, "signal", None) or "?"
        direction = getattr(p, "direction", None) or "?"
        _accumulate(by[f"{signal}|{direction}"], p)
    # deep-review A (2026-07-07): by_strategy = guarded cohort — 가짜 win artifact(entry_stale
    # fake-win / fill_vs_trigger 괴리 / 미검증 추정 외부청산)가 전략 성과 귀속을 오염하지 않게
    # 학습위생 가드 SSOT(apply_fill_artifact_guard) 재사용. by_signal_direction 은 위 루프의
    # 역사적 미격리 코호트 유지(byte-identical).
    from trade.learn.position_reconstructor import apply_fill_artifact_guard
    for p in apply_fill_artifact_guard(list(positions)):
        signal = getattr(p, "signal", None) or "?"
        direction = getattr(p, "direction", None) or "?"
        # 미태깅(strategy_id="") = "untagged" 버킷으로 격리 — 실전략 키와 병합 금지
        # (pre-tagging 레거시/무소속 R-fire 정직화). 태깅 신호만 실 strategy_id 키로 귀속.
        strategy = str(getattr(p, "strategy_id", "") or "") or "untagged"
        # 엔진 귀속 SSOT: signal 차원 = source_engine(발원 엔진) 우선, 없으면 기존 signal 폴백
        # (하위호환 — scenario "ZoneScenario" 붕괴 복원). by_signal_direction 은 위 루프 무변경.
        src_or_signal = str(getattr(p, "source_engine", "") or "") or signal
        _accumulate(by_strat[f"{strategy}|{src_or_signal}|{direction}"], p)
    return {
        "closed": len(positions),
        "by_signal_direction": _finalize(by),
        "by_strategy": _finalize(by_strat),
    }


# ─── file IO ─────────────────────────────────────────────────────────────────

def _parse_jsonl(text: str) -> List[dict]:
    """JSONL 텍스트 → dict 목록(빈 줄·비정상 줄 skip). C2: prune 이 스냅샷 바이트에서 파싱할 수
    있게 _read_jsonl 의 파싱부를 분리(기존 외부 소비자 시그니처 _read_jsonl(path) 불변)."""
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _read_jsonl(path: Path) -> List[dict]:
    try:
        return _parse_jsonl(path.read_text(encoding="utf-8"))
    except OSError:
        return []


def _filter_day_jsonl(rows: List[dict], day_kst: str, ts_field: str, *, assume_utc: bool = False) -> List[dict]:
    return [r for r in rows if _kst_day(r.get(ts_field), assume_utc=assume_utc) == day_kst]


def _atomic_write_json(path: Path, data: Any) -> None:
    # R1-4: atomic write SSOT 위임(내부 인터페이스 유지, 출력 byte-identical: indent=2·ensure_ascii=False).
    from trade.infra.common.atomic_io import atomic_write_json
    atomic_write_json(path, data, indent=2)


# ─── rollup ──────────────────────────────────────────────────────────────────

def rollup_day(day_kst: str, *, data_dir: Optional[str] = None, reports_dir: Optional[str] = None) -> Dict[str, Any]:
    """그날(KST) raw 를 읽어 집계 dict 생성 (멱등·재계산). data_dir=None=settings SSOT(프로덕션)."""
    # entry_decisions 는 codec 경계 계약(entry_decision_codec.py:18) 경유 — raw json.loads 우회 금지
    # (2026-07-12 deep-review codec-consumer-contract-bypass). load_entry_decisions 가 v2 인코딩 context 를
    # full-key 복원(top-level 'ts' 등은 byte-identical → _filter_day_jsonl 무영향). shadow/journal 은
    # codec 대상 아님(별도 스키마) → _read_jsonl 유지.
    from trade.learn.entry_decision_codec import load_entry_decisions
    ed = _filter_day_jsonl(load_entry_decisions(_src("entry_decisions.jsonl", data_dir, reports_dir)), day_kst, "ts")
    sh = _filter_day_jsonl(_read_jsonl(_src("shadow_trades.jsonl", data_dir, reports_dir)), day_kst, "ts")
    jr = _filter_day_jsonl(_read_jsonl(_src("trade_journal.jsonl", data_dir, reports_dir)), day_kst, "timestamp")
    # trade_log: IMP-318(#3) — full 집합을 SSOT 재구성(opener당 1포지션·net-R) 후 **final-close
    # KST day** 로 배정. 구 방식(row 단위 ts 날짜컷 + closer row 집계)은 partial 이중카운트 +
    # cross-day 포지션 분할이라 폐기. 전체를 한 번 재구성해야 경계 걸친 opener/closer 가 안 끊긴다.
    tl_positions: List[Any] = []
    try:
        raw = json.loads(_src("trade_log.json", data_dir, reports_dir).read_text(encoding="utf-8"))
        if isinstance(raw, list):
            from trade.learn.position_reconstructor import reconstruct_positions
            from trade.learn.ledger_venue import resolve_learning_venue, PROJECT_ENV_PATH
            all_positions = reconstruct_positions(raw, venue=resolve_learning_venue(PROJECT_ENV_PATH)).positions
            # close_ts 는 KST(iso_now_kst, offset-aware) — 최종 청산일 기준 배정.
            tl_positions = [p for p in all_positions
                            if _kst_day(getattr(p, "close_ts", None)) == day_kst]
    except (OSError, ValueError):
        tl_positions = []
    return {
        "schema": "rollup.v1",
        "day_kst": day_kst,
        "generated_at": now_kst().isoformat(),
        "entry_decisions": aggregate_entry_decisions(ed),
        "shadow": aggregate_shadow(sh),
        "journal": aggregate_journal(jr),
        "trade_log": aggregate_trade_log_positions(tl_positions),
    }


def write_rollup(day_kst: str, agg: Dict[str, Any], *, data_dir: Optional[str] = None) -> str:
    out = _rollups_dir(data_dir) / f"{day_kst}.json"
    _atomic_write_json(out, agg)
    return str(out)


# ─── prune (entry_decisions / shadow only — atomic + gzip archive) ───────────

def prune_raw_jsonl(
    path: Path, *, ts_field: str, retain: int, now: datetime, archive_dir: Path, assume_utc: bool = False,
) -> Tuple[int, int]:
    """retain 일보다 오래된 레코드를 gzip 아카이브 후 atomic 재작성. (removed, kept) 반환.

    C2(rollup-prune-lost-appends): read~replace 창(gzip 아카이브 포함 수초·파일 크기 비례) 동안
    락 없는 per-append writer(scan/monitor 스레드, open("a"))가 덧붙인 레코드가 kept 에도
    archive 에도 없어 영구 소실되던 버그 → 스냅샷 바이트(size0) 기준 파싱 + replace 직전
    tail-capture 로 봉합(writer 무접촉 최소안). kept 카운트는 스냅샷 기준(창 중 append 분은
    카운트 밖·파일에는 verbatim 생존).
    """
    if not path.exists():
        return (0, 0)
    # 스냅샷 1회 read: 이 바이트에서만 파싱하고, 이후 append 분은 tail-capture 로 보존.
    try:
        data = path.read_bytes()
    except OSError:
        return (0, 0)
    size0 = len(data)
    rows = _parse_jsonl(data.decode("utf-8"))
    if not rows:
        return (0, 0)
    cutoff = (now.astimezone(KST) - timedelta(days=retain)).strftime("%Y-%m-%d")
    kept, removed = [], []
    for r in rows:
        day = _kst_day(r.get(ts_field), assume_utc=assume_utc)
        (removed if (day is not None and day < cutoff) else kept).append(r)
    if not removed:
        return (0, len(kept))
    # Data-loss guard: archive removed rows before rewriting the active file.
    # If archive writing fails, raise and leave the active JSONL untouched.
    archive_dir.mkdir(parents=True, exist_ok=True)
    arc = archive_dir / f"{path.stem}.pruned_{now.astimezone(KST).strftime('%Y%m%d')}.jsonl.gz"
    with gzip.open(arc, "at", encoding="utf-8") as gz:
        for r in removed:
            gz.write(json.dumps(r, ensure_ascii=False) + "\n")
    # Item6(race 완화): archive success → tmp write→os.replace.
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    # C2 tail-capture: 스냅샷(size0) 이후 라이브 writer 가 원본에 append 한 바이트를 replace
    # 직전 verbatim 으로 tmp 에 이어붙인다 — 파싱/재직렬화 금지(반쪽 라인도 그대로 보존해
    # writer 완성분 클로버 방지). 파일이 그 사이 또 자랐으면 추가분만 재캡처(최대 3회).
    # 잔여위험: 마지막 캡처~replace 사이 창은 단일 seek/read/write(µs 급)로, 구 "전체 read→
    # gzip 아카이브→재작성"(수초·수만 라인 비례) 창 대비 수십만 배 축소 — 수용 잔여.
    captured = size0
    with tmp.open("ab") as out:
        for _ in range(3):
            with path.open("rb") as src:
                src.seek(captured)
                tail = src.read()
            if not tail:
                break
            out.write(tail)
            captured += len(tail)
    tmp.replace(path)
    logger.info("prune %s: removed=%d kept=%d (archived → %s)", path.name, len(removed), len(kept), arc.name)
    return (len(removed), len(kept))


def prune_old_archives(archive_dir: Path, *, retain: int, now: datetime) -> Tuple[int, List[str]]:
    """retain 일보다 오래된 ``pruned_*.jsonl.gz`` 삭제. (deleted_count, deleted_names) 반환.

    raw 원본의 gz 압축본만 지운다 — 일자별 요약(``rollups/*.json``, 평균·집계 = '쓸만한 내용')은
    별도 디렉터리라 무접촉이므로 학습 신호 손실 0. 파일 일자는 이름의 ``.pruned_YYYYMMDD`` 에서
    파싱하며, 파싱 불가(나이 미상) 파일은 **보존**(안전 우선 — 절대 임의 삭제 안 함).

    주의: stamp = **프루닝 실행일**(archive 생성일)이지 내부 레코드 일자가 아니다. 아카이빙
    시점에 레코드는 이미 retain_days(14일) 이상 과거이므로, 삭제되는 gz 의 *레코드* 나이는
    ≈ retain(=archive_retain_days) + rollup retain_days(~70일 기본). 런타임 학습(active 파일·
    trade_log 소비)은 gz 미사용이라 무영향 — 영향은 archive-aware 오프라인 리뷰뿐(archive_jsonl 참조).
    """
    if not archive_dir.exists():
        return (0, [])
    cutoff = (now.astimezone(KST) - timedelta(days=retain)).strftime("%Y%m%d")
    deleted: List[str] = []
    for path in sorted(archive_dir.glob("*.pruned_*.jsonl.gz")):
        stamp = path.name.split(".pruned_")[-1][:8]
        if not (len(stamp) == 8 and stamp.isdigit()):
            continue  # 나이 미상 → 보존
        if stamp < cutoff:  # YYYYMMDD 제로패딩이라 문자열 비교 = 날짜 비교
            try:
                path.unlink()
                deleted.append(path.name)
            except OSError as exc:
                logger.warning("archive prune: unlink failed %s: %s", path.name, exc)
    if deleted:
        logger.info("archive prune: deleted %d gz older than %dd (cutoff=%s): %s",
                    len(deleted), retain, cutoff, deleted)
    return (len(deleted), deleted)


# ─── scheduler gate (idempotent, dedicated state) ───────────────────────────

def _state_path(data_dir: Optional[str]) -> Path:
    return _src("data_rollup_state.json", data_dir, None)


def _load_state(data_dir: Optional[str]) -> Dict[str, Any]:
    try:
        return json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(data_dir: Optional[str], state: Dict[str, Any]) -> None:
    _atomic_write_json(_state_path(data_dir), state)


def should_run_daily(now: datetime, state: Dict[str, Any]) -> Optional[List[str]]:
    """롤업할 KST 일자 목록(오래된→어제) 반환, 실행 불필요면 None.

    게이트: last_rollup_date != today AND hour >= rollup_hour (기존 불변).
    C3(rollup-missed-days-permanent-gap): 봇 다운으로 건너뛴 날 백필 — 직전 실행일
    last_rollup_date 는 그 *전날*(last_rolled_day)까지만 집계했으므로 미집계 범위 =
    **last_rollup_date 당일부터 어제까지**(라이브 실사고: rollups/ 2026-06-23·24 영구 부재).
    상한 = retain_days(): raw 가 이미 prune 된 날은 rollup 해도 빈 집계라 skip+warning.
    state 부재/파스불가(첫 실행) = 어제 하나만(과거 범위 미상 — 기존 거동).
    """
    now_dt = now.astimezone(KST)
    today = now_dt.strftime("%Y-%m-%d")
    if state.get("last_rollup_date") == today:
        return None
    if now_dt.hour < rollup_hour():
        return None
    yesterday_dt = now_dt - timedelta(days=1)
    yesterday = yesterday_dt.strftime("%Y-%m-%d")
    start_dt: Optional[datetime] = None
    last = state.get("last_rollup_date")
    if isinstance(last, str) and last:
        try:
            start_dt = datetime.strptime(last, "%Y-%m-%d").replace(tzinfo=KST)
        except ValueError:
            start_dt = None
    if start_dt is None or start_dt.date() > yesterday_dt.date():
        return [yesterday]
    cutoff = (now_dt - timedelta(days=retain_days())).strftime("%Y-%m-%d")
    days: List[str] = []
    skipped: List[str] = []
    n_days = (yesterday_dt.date() - start_dt.date()).days  # start..yesterday inclusive
    for i in range(n_days + 1):
        ds = (start_dt + timedelta(days=i)).strftime("%Y-%m-%d")
        (days if ds >= cutoff else skipped).append(ds)
    if skipped:
        logger.warning(
            "rollup backfill: %d missed day(s) older than retain window(cutoff=%s) skipped — "
            "raw already pruned(빈 집계 무의미), gz archive 백필은 별도 결정: %s",
            len(skipped), cutoff, skipped)
    # yesterday 는 항상 cutoff 이후(retain>=1)라 days 는 비지 않는다.
    return days


def run_daily_rollup(now: Optional[datetime] = None, *, data_dir: Optional[str] = None, reports_dir: Optional[str] = None) -> Optional[dict]:
    """일일 gate: 놓친 날 포함 롤업(멱등) → 오래된 raw prune 1회 → state 갱신. 미실행 시 None.

    C3: should_run_daily 가 목록을 주면 전부 순회(중간 실패 시 state 미갱신 → 다음 tick 재시도,
    rollup 은 멱등 재계산이라 부분 성공분 덮어써도 안전). data_dir=None(프로덕션)=settings SSOT
    per-file. 테스트는 explicit data_dir/reports_dir(tmp flat).
    """
    if not rollup_enabled():
        return None
    now = now or now_kst()
    state = _load_state(data_dir)
    days = should_run_daily(now, state)
    if not days:
        return None
    try:
        rollup_paths: List[str] = []
        for day in days:
            agg = rollup_day(day, data_dir=data_dir, reports_dir=reports_dir)
            rollup_paths.append(write_rollup(day, agg, data_dir=data_dir))
        path = rollup_paths[-1]
        # prune: entry_decisions(KST append) + shadow(KST). trade_log/journal 보존.
        archive = _archive_dir(data_dir)
        pruned = {}
        rd_days = retain_days()
        pruned["entry_decisions"] = prune_raw_jsonl(
            _src("entry_decisions.jsonl", data_dir, reports_dir), ts_field="ts", retain=rd_days, now=now, archive_dir=archive)
        pruned["shadow"] = prune_raw_jsonl(
            _src("shadow_trades.jsonl", data_dir, reports_dir), ts_field="ts", retain=rd_days, now=now, archive_dir=archive)
        # journal: 최대 무한증가 파일. consumer 는 write/recent-tail 만(>14일 과거 미사용) +
        # critical_backup 아카이브 존재 → prune 안전(ts_field=timestamp). trade_log 은 자가발전
        # 진실원이라 계속 보존(아카이브만).
        pruned["journal"] = prune_raw_jsonl(
            _src("trade_journal.jsonl", data_dir, reports_dir), ts_field="timestamp", retain=rd_days, now=now, archive_dir=archive)
        # AB-0017: review consumers now read data/archive/*.jsonl.gz transparently
        # before these learning-adjacent logs are bounded.
        pruned["response_log"] = prune_raw_jsonl(
            _src("response_log.jsonl", data_dir, reports_dir), ts_field="ts", retain=rd_days, now=now, archive_dir=archive)
        pruned["ai_native_entry_params"] = prune_raw_jsonl(
            _src("ai_native_entry_params.jsonl", data_dir, reports_dir), ts_field="ts", retain=rd_days, now=now, archive_dir=archive)
        # DATA_LAYER_AUDIT §5-C: 무한 append 저널 prune 확장(gz 아카이브 = 데이터 손실 0, ts_field="ts").
        # ai_native_actions=학습입력이나 self_evolution.load_recent_actions 24h 윈도 ≪ 14d → 안전.
        # observe 저널군(would_*/scenario_transitions/mfe_path/edge_observe)=offline analyze cohort(14d live + gz 보존).
        # macro_metrics/universe_history=reader 0(순수 비대). pending_actions=ops 경보 14d aging.
        _extra_prune = [
            "ai_native_actions.jsonl",
            "macro_metrics.jsonl",
            "universe_history.jsonl",
            "pending_actions.jsonl",
            "would_manage_route.jsonl",
            "scenario_transitions.jsonl",
            "mfe_path.jsonl",
            "would_thesis_exit.jsonl",
            "edge_observe.jsonl",
        ]
        for _fn in _extra_prune:
            pruned[_fn[:-6]] = prune_raw_jsonl(
                _src(_fn, data_dir, reports_dir), ts_field="ts", retain=rd_days, now=now, archive_dir=archive)
        # gz 아카이브 수명(2026-07-13): 요약(rollups/*.json = 평균·집계 '쓸만한 내용')이 영구
        # 보존되므로 raw 원본 gz 는 archive_retain_days 후 삭제 → 무한증가 봉합(디스크 상한).
        _arch_deleted, _arch_names = prune_old_archives(archive, retain=archive_retain_days(), now=now)
        pruned["_archives_deleted"] = _arch_deleted
        state["last_rollup_date"] = now.astimezone(KST).strftime("%Y-%m-%d")
        state["last_rolled_day"] = days[-1]
        _save_state(data_dir, state)
        logger.info("daily rollup done days=%s → %s, pruned=%s", days, path, pruned)
        # "day"/"rollup_path"(최신=어제) = 기존 소비자 호환 키, "days"/"rollup_paths" = C3 백필 추가.
        return {"day": days[-1], "days": days, "rollup_path": path,
                "rollup_paths": rollup_paths, "pruned": pruned}
    except Exception as exc:  # noqa: BLE001
        logger.warning("daily rollup failed (days=%s): %s", days, exc)
        return None


__all__ = (
    "rollup_enabled", "retain_days", "rollup_hour",
    "aggregate_entry_decisions", "aggregate_shadow", "aggregate_journal", "aggregate_trade_log_positions",
    "rollup_day", "write_rollup", "prune_raw_jsonl",
    "should_run_daily", "run_daily_rollup",
)
