"""U7 — 섀도우 매매 분석 read model + 자가발전 진단(드리프트·실험 registry·할 일 보드).

**표본 단위 = EPISODE(캠페인/포지션), 체결(fill)이 아니다.** 승리 캠페인을 100 조각으로
쪼개도 통계가 변하지 않아야 한다(A1 검수 S0 #1 — 체결 행을 표본으로 세면 같은 결과를
분할 수만큼 재가중하게 된다). 따라서 현금·수수료·펀딩·슬리피지는 **에피소드로 먼저 합산**한
뒤에야 평균·PF·분산에 들어간다. 에피소드 키 = ``position_id``(캠페인 원장이 비어 있는 현재
런타임에서는 포지션 1개 = 에피소드 1개; ``inventory_layers_v1`` 이 차면 ``entry_role`` 이
레이어 축을 채운다).

포획률(capture ratio)은 **기존 현금경로 계약을 그대로 인용**한다 — 재계산하지 않는다.
``learn/attribution.py`` 의 ``derive_cash_capture``/``derive_cash_path_capture`` 가 쓴
``capture_*`` 페이로드를 읽고 ``metric_version == "cash_capture.v2"`` 만 집계한다(v1·무버전은
`legacy` 로 분리). 값이 없으면 0 이 아니라 **null + 사유**다.

MAE/MFE 는 **basis 를 달고 다니며 절대 섞지 않는다**(A1 #12):

* ``decision_samples_entry_r`` — 관리 결정 저널 표본(EntryR). ``mae_r``(양의 크기) ·
  ``peak_favorable_r``(MFE).
* ``mark_path_entry_r`` — 보유 구간 mark 시계열(EntryR). ``mark_path_mae_r`` /
  ``mark_path_mfe_r``.

두 basis 는 부호 규약도 표본 밀도도 다르다. 한 칸에 합치면 그 순간 근거가 사라진다.
``markout_*``(청산 *이후* BlendedR 마크아웃)은 또 다른 질문이라 여기 MAE/MFE 에 넣지 않는다.

**이 read model 은 아무것도 자동으로 바꾸지 않는다.** ``AUTO_CHANGE_FORBIDDEN`` 은 화면에
고정 표로 박히고, 승격은 기존 ``learn/acceptance.py`` 봉인과 기존 ``/api/graduation`` +
``graduation_apply`` 승인 경로에만 있다. 여기서 나오는 것은 전부 **제안**이다.
"""
from __future__ import annotations

import json
import math
import random
import re
import sqlite3
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from auto_trade.learn.excursion_stats import (
    DECISION_SAMPLED_BASIS,
    MARK_PATH_BASIS,
    quantile,
)
from auto_trade.learn.paired_block import default_block_length
from auto_trade.observe.us_session import KST, kst_calendar_day

SCHEMA_VERSION = "desk.self-improvement.v1"

#: 표본 1건 = 에피소드 1건. 체결 행이 아니다(분할 불변).
EPISODE_GRAIN = "campaign_episode"

#: 포획률은 이 metric_version 만 집계한다 — v1·무버전은 정의가 달라 같은 칸에 못 넣는다.
CAPTURE_METRIC_VERSION = "cash_capture.v2"

#: 라벨을 못 읽은 값이 **버려지지 않도록** 모으는 버킷. 그룹 합계 = 전체 합계 불변식의 전제다.
UNLABELLED = "(미기재)"

#: 분해 축. 값 SSOT = 각 원장(아래 ``_episode_from_review``)이며 여기서 만들지 않는다.
GROUPING_KEYS = (
    "family",
    "strategy_id",
    "symbol",
    "side",
    "regime",
    "style",
    "scenario_kind",
    "layer_role",
    "session_bucket",
    "policy_version",
)

#: 집계 창. ``all`` 은 cutoff 까지 알려진 전부.
WINDOW_DAYS = {"7d": 7, "30d": 30, "all": None}

MAE_MFE_QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)

#: 청산이 "무효화"로 끝난 것으로 세는 사유(원장 실값 — ``shadow_account_fills.close_reason``).
INVALIDATION_CLOSE_REASONS = frozenset(
    {"manage:structural_invalidation", "manage:thesis_disqualifier_fired"}
)

#: 청산 계열 체결 action(원장 실값 census 2026-09-13: entry/add/reduce/protect).
EXIT_ACTIONS = frozenset({"reduce", "protect"})

# ── 드리프트 임계 ────────────────────────────────────────────────────────────────────
#: 최근 창이 baseline 분포에서 이만큼 벗어나면 후보. R2 §7 초기값 — `# unverified initial`.
DRIFT_SIGMA = 2.0  # unverified initial
#: 연속 몇 개 창이 같은 방향으로 벗어나야 발화하는가. R2 §7 초기값 — `# unverified initial`.
DRIFT_CONSECUTIVE_WINDOWS = 2  # unverified initial
#: 창 하나의 최소 에피소드 수. 미달이면 판정하지 않고 ``insufficient_sample``.
DRIFT_MIN_EPISODES = 20  # unverified initial
#: σ 추정 재표본 횟수(순환 블록 — 블록 길이 규칙은 ``paired_block.default_block_length`` SSOT).
DRIFT_RESAMPLES = 400  # unverified initial
#: 재현 가능한 부트스트랩을 위한 고정 시드(같은 원장 → 같은 판정).
DRIFT_SEED = 20260913
#: payload 에 싣는 근거 id 표본 상한. 전체 개수는 ``evidence_id_count`` 로 따로 낸다(자름을
#: 숨기지 않는다).
_EVIDENCE_ID_CAP = 20

#: **평가모형 자동 변경 금지 목록(고정)** — A1 검수 S0 #3.
#: 자가발전이 평가모형까지 바꾸면 자기 성과를 스스로 올릴 수 있다. 이 표는 화면에 박히고
#: 코드가 이 목록을 자동으로 건드리는 경로는 없다(여기는 read model 이고 쓰기가 없다).
AUTO_CHANGE_FORBIDDEN = (
    {"item": "체결·비용 모형", "detail": "maker/taker fill 모형 파라미터·수수료·슬리피지 산식"},
    {"item": "PIT·coverage 정의", "detail": "가시 시각·표본 밀도·결측 판정 기준"},
    {"item": "라벨·지평·R 분모", "detail": "승패 라벨, markout 지평, EntryR/BlendedR 분모 선택"},
    {"item": "holdout·trial 기록", "detail": "봉인된 holdout 재사용·trial 원장 소급 수정"},
    {"item": "kill·리스크 경계", "detail": "kill authority, 리스크 게이트, 하드 안전선"},
    {"item": "중복 방지·endpoint", "detail": "멱등 가드, 공개 endpoint allowlist, 서명 경계"},
)

#: 사전 위임된 누적 범위 안에서만 **제안**할 수 있는 다이얼. 승격 전까지는 전부 제안이다.
AUTO_CHANGE_ALLOWED_WITH_BUDGET = (
    {"item": "근거 가중치", "budget": "±10%", "state": "승격 전까지 제안"},
    {"item": "히스테리시스 임계", "budget": "±10%", "state": "승격 전까지 제안"},
    {"item": "TTL", "budget": "±20%", "state": "승격 전까지 제안"},
    {"item": "세션 버킷 haircut", "budget": "사전 등록 범위", "state": "승격 전까지 제안"},
)


# ── 순수 헬퍼 ────────────────────────────────────────────────────────────────────────


def _finite(value: Any) -> float | None:
    """유한 실수만 통과 — ``bool``·NaN·inf·문자열은 None(미측정)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _numbers(values: Iterable[Any]) -> list[float]:
    return [number for number in (_finite(value) for value in values) if number is not None]


def _mean(values: Sequence[float]) -> float | None:
    return round(statistics.fmean(values), 6) if values else None


def _median(values: Sequence[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _ratio(numerator: float, denominator: float) -> float | None:
    """div0 안전 — 분모 0 은 0.0 이 아니라 None(미정의)이다."""
    return round(numerator / denominator, 6) if denominator else None


def _parse_time(value: Any) -> datetime | None:
    """ISO 문자열·epoch 초 → tz-aware UTC. 읽지 못하면 None(추정 금지)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return None
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace(" ", "T")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def session_bucket(moment: datetime | None) -> str:
    """UTC 6시간 버킷 라벨. 시각을 못 읽으면 라벨을 지어내지 않는다."""
    if moment is None:
        return UNLABELLED
    start = (moment.astimezone(timezone.utc).hour // 6) * 6
    return f"UTC {start:02d}-{start + 6:02d}"


def _label(value: Any) -> str:
    """그룹 라벨 정규화 — 빈 값은 버리지 않고 ``UNLABELLED`` 버킷으로 보낸다."""
    if value is None:
        return UNLABELLED
    text = str(value).strip()
    return text or UNLABELLED


def _quantiles(values: Sequence[float]) -> dict:
    """p10/p25/p50/p75/p90 — 표본 0 이면 전부 None(0 으로 위장하지 않는다)."""
    if not values:
        return {f"p{int(q * 100)}": None for q in MAE_MFE_QUANTILES}
    return {f"p{int(q * 100)}": round(quantile(values, q), 6) for q in MAE_MFE_QUANTILES}


# ── 에피소드 조립 ────────────────────────────────────────────────────────────────────


def _fill_rollup(fills: Sequence[Mapping[str, Any]]) -> dict:
    """한 에피소드의 체결들을 **먼저 합산**한다 — 분할 불변의 실행 지점.

    슬리피지는 명목가 가중 평균이다(체결을 쪼개도 같은 값). 단순 평균을 쓰면 작은 조각이
    큰 조각과 같은 무게를 갖게 되어 분할이 숫자를 움직인다.

    ``risk_cash`` = **청산 체결의 ``initial_risk_cash`` 합** — ``learn/attribution.py`` 의
    ``realized_net_r = Σ(exit net_pnl) / Σ(exit initial_risk_cash)`` 와 같은 분모다(분모를
    여기서 새로 정의하면 화면의 R 과 원장의 R 이 갈라진다).
    """
    net_cash = math.fsum(_finite(row.get("net_pnl")) or 0.0 for row in fills)
    fee_cash = math.fsum(_finite(row.get("fee_quote")) or 0.0 for row in fills)
    funding_cash = math.fsum(_finite(row.get("allocated_funding_quote")) or 0.0 for row in fills)
    exit_risk = _numbers(
        row.get("initial_risk_cash") for row in fills if row.get("action") in EXIT_ACTIONS
    )
    weighted = 0.0
    weight = 0.0
    for row in fills:
        slippage = _finite(row.get("slippage_bps"))
        quantity = _finite(row.get("quantity"))
        price = _finite(row.get("price"))
        if slippage is None or quantity is None or price is None:
            continue
        notional = abs(quantity * price)
        if notional <= 0.0:
            continue
        weighted += slippage * notional
        weight += notional
    terminal = None
    terminal_at = None
    for row in fills:
        reason = row.get("close_reason")
        observed = _parse_time(row.get("observed_at"))
        if not reason or observed is None:
            continue
        if terminal_at is None or observed >= terminal_at:
            terminal_at, terminal = observed, str(reason)
    return {
        "fill_count": len(fills),
        "net_cash": round(net_cash, 8) if fills else None,
        "fee_cash": round(fee_cash, 8) if fills else None,
        "funding_cash": round(funding_cash, 8) if fills else None,
        "risk_cash": round(math.fsum(exit_risk), 8) if exit_risk else None,
        "slippage_bps": round(weighted / weight, 6) if weight > 0.0 else None,
        "exit_reason": terminal,
    }


def _excursion_block(payload: Mapping[str, Any]) -> dict:
    """두 basis 의 MAE/MFE 를 **각자의 라벨과 함께** 꺼낸다 — 섞지 않는다.

    basis 라벨이 없는 행은 값이 있어도 어느 기준인지 모른다. 그런 행은 basis 에 귀속시키지
    않고 ``basis_undeclared`` 로 따로 센다(구 스키마로 쓰인 행이 새 basis 통계에 몰래 섞이면
    분포가 오염된다 — 실측 2026-09-13: 107 건 중 basis 선언은 23 건).
    """
    out: dict[str, Any] = {}
    declared = payload.get("excursion_basis")
    out[DECISION_SAMPLED_BASIS] = {
        "mae_r": _finite(payload.get("mae_r")) if declared == DECISION_SAMPLED_BASIS else None,
        "mfe_r": (
            _finite(payload.get("peak_favorable_r")) if declared == DECISION_SAMPLED_BASIS else None
        ),
        "sample_count": payload.get("excursion_sample_count"),
        "coverage": payload.get("excursion_coverage"),
        "max_gap_seconds": _finite(payload.get("excursion_max_gap_seconds")),
    }
    mark_declared = payload.get("mark_path_basis")
    out[MARK_PATH_BASIS] = {
        "mae_r": _finite(payload.get("mark_path_mae_r")) if mark_declared == MARK_PATH_BASIS else None,
        "mfe_r": _finite(payload.get("mark_path_mfe_r")) if mark_declared == MARK_PATH_BASIS else None,
        "sample_count": payload.get("mark_path_sample_count"),
        "coverage": payload.get("mark_path_coverage"),
        "max_gap_seconds": _finite(payload.get("mark_path_max_gap_seconds")),
    }
    out["basis_undeclared"] = bool(
        declared is None and _finite(payload.get("mae_r")) is not None
    )
    return out


def _capture_block(payload: Mapping[str, Any]) -> dict:
    """포획률 — 기존 현금경로 계약 인용. v2 가 아니면 값을 쓰지 않고 사유를 남긴다."""
    version = payload.get("capture_metric_version")
    ratio = _finite(payload.get("capture_ratio"))
    if version != CAPTURE_METRIC_VERSION:
        return {
            "ratio": None,
            "metric_version": version,
            "status": payload.get("capture_status"),
            "reason": (
                f"metric_version={version or '미기재'} — {CAPTURE_METRIC_VERSION} 아님(정의 불일치)"
            ),
            "coverage": payload.get("capture_coverage"),
            "legacy_ratio": ratio,
        }
    return {
        "ratio": ratio,
        "metric_version": version,
        "status": payload.get("capture_status"),
        "reason": payload.get("capture_reason"),
        "coverage": payload.get("capture_coverage"),
        "legacy_ratio": None,
    }


def build_episode(
    payload: Mapping[str, Any],
    *,
    position_id: str,
    fills: Sequence[Mapping[str, Any]] = (),
    family: str | None = None,
    policy_version: str | None = None,
    layer_role: str | None = None,
    scenario_kind: str | None = None,
    knowledge_at: Any = None,
) -> dict:
    """청산 복기 payload 한 건 + 그 포지션의 체결들 → 에피소드 1건(순수)."""
    opened_at = _parse_time(payload.get("opened_at"))
    closed_at = _parse_time(payload.get("closed_at"))
    rollup = _fill_rollup(fills)
    holding = _finite(payload.get("holding_seconds"))
    return {
        "position_id": position_id,
        "symbol": _label(payload.get("symbol")),
        "side": _label(payload.get("cell_side") or payload.get("side")),
        "strategy_id": _label(payload.get("cell_strategy_id")),
        "family": _label(family),
        "regime": _label(payload.get("cell_regime")),
        "style": _label(payload.get("cell_style")),
        "scenario_kind": _label(scenario_kind),
        "layer_role": _label(layer_role),
        "session_bucket": session_bucket(opened_at),
        "policy_version": _label(policy_version),
        "opened_at": opened_at.isoformat() if opened_at else None,
        "closed_at": closed_at.isoformat() if closed_at else None,
        # ISO 문자열로 통일한다 — datetime 을 payload dict 에 남기면 이 칸을 나중에 직렬화하는
        # 소비자가 생기는 순간 터진다(지금 무해 ≠ 정합).
        "knowledge_at": next(
            (moment.isoformat() for moment in (_parse_time(knowledge_at), closed_at, opened_at)
             if moment is not None),
            None,
        ),
        "kst_day": kst_calendar_day(closed_at).isoformat() if closed_at else None,
        "hold_minutes": round(holding / 60.0, 4) if holding is not None else None,
        "net_r": _finite(payload.get("realized_net_r")),
        "cost_r": _finite(payload.get("cost_r")),
        "verdict": payload.get("verdict"),
        "regret_kind": payload.get("regret_kind"),
        "exit_channel": payload.get("exit_channel"),
        "capture": _capture_block(payload),
        "excursion": _excursion_block(payload),
        **rollup,
    }


# ── 집계 ─────────────────────────────────────────────────────────────────────────────


def _basis_stats(episodes: Sequence[Mapping[str, Any]], basis: str) -> dict:
    """한 basis 의 MAE/MFE 분위수 + coverage. 표본 0 이면 사유를 남긴다."""
    blocks = [episode["excursion"][basis] for episode in episodes]
    mae = _numbers(block.get("mae_r") for block in blocks)
    mfe = _numbers(block.get("mfe_r") for block in blocks)
    samples = _numbers(
        block.get("sample_count") for block in blocks if block.get("mae_r") is not None
    )
    coverages: dict[str, int] = {}
    for block in blocks:
        if block.get("mae_r") is None and block.get("mfe_r") is None:
            continue
        label = _label(block.get("coverage"))
        coverages[label] = coverages.get(label, 0) + 1
    n_measured = max(len(mae), len(mfe))
    return {
        "basis": basis,
        "n_measured": n_measured,
        "n_total": len(episodes),
        "mae_r": _quantiles(mae),
        "mfe_r": _quantiles(mfe),
        "sample_count_median": _median(samples),
        "coverage": [
            {"code": code, "count": count}
            for code, count in sorted(coverages.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "reason": None if n_measured else f"{basis} 표본 0 — 생산자가 이 basis 를 기록하지 않음",
    }


def episode_metrics(episodes: Sequence[Mapping[str, Any]]) -> dict:
    """에피소드 묶음 하나의 지표. **가법 합계는 그룹→전체로 정확히 더해진다**(대사 불변식)."""
    net_cash = _numbers(episode.get("net_cash") for episode in episodes)
    net_r = _numbers(episode.get("net_r") for episode in episodes)
    fee = _numbers(episode.get("fee_cash") for episode in episodes)
    funding = _numbers(episode.get("funding_cash") for episode in episodes)
    slippage = _numbers(episode.get("slippage_bps") for episode in episodes)
    holds = _numbers(episode.get("hold_minutes") for episode in episodes)
    wins = [value for value in net_cash if value > 0.0]
    losses = [value for value in net_cash if value < 0.0]

    captures = _numbers(
        episode["capture"].get("ratio")
        for episode in episodes
        if episode["capture"].get("metric_version") == CAPTURE_METRIC_VERSION
    )
    capture_versioned = sum(
        1
        for episode in episodes
        if episode["capture"].get("metric_version") == CAPTURE_METRIC_VERSION
    )
    exit_counts: dict[str, int] = {}
    for episode in episodes:
        code = _label(episode.get("exit_reason"))
        exit_counts[code] = exit_counts.get(code, 0) + 1
    invalidations = sum(
        1 for episode in episodes if episode.get("exit_reason") in INVALIDATION_CLOSE_REASONS
    )
    loss_total = math.fsum(losses)
    return {
        "episodes": len(episodes),
        "episode_grain": EPISODE_GRAIN,
        "net_cash_total": round(math.fsum(net_cash), 8) if net_cash else None,
        "net_cash_measured": len(net_cash),
        "expectancy_cash": _mean(net_cash),
        "avg_net_r": _mean(net_r),
        "avg_net_r_measured": len(net_r),
        "profit_factor": round(math.fsum(wins) / abs(loss_total), 6) if loss_total else None,
        "profit_factor_reason": None if loss_total else "손실 에피소드 0 — 손익비 정의 불가",
        "win_rate": _ratio(len(wins), len(net_cash)),
        "wins": len(wins),
        "losses": len(losses),
        "flat": len(net_cash) - len(wins) - len(losses),
        "fee_cash": round(math.fsum(fee), 8) if fee else None,
        "funding_cash": round(math.fsum(funding), 8) if funding else None,
        "slippage_bps_mean": _mean(slippage),
        "slippage_measured": len(slippage),
        "avg_hold_minutes": _mean(holds),
        "capture_ratio_median": _median(captures),
        "n_with_capture": len(captures),
        "capture_metric_version": CAPTURE_METRIC_VERSION,
        "capture_versioned_episodes": capture_versioned,
        "capture_reason": (
            None
            if captures
            else f"{CAPTURE_METRIC_VERSION} 포획률 표본 0 (버전 일치 {capture_versioned}건)"
        ),
        "invalidation_rate": _ratio(invalidations, len(episodes)),
        "exit_reasons": [
            {"code": code, "count": count}
            for code, count in sorted(exit_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "excursion": {
            DECISION_SAMPLED_BASIS: _basis_stats(episodes, DECISION_SAMPLED_BASIS),
            MARK_PATH_BASIS: _basis_stats(episodes, MARK_PATH_BASIS),
            "basis_undeclared": sum(
                1 for episode in episodes if episode["excursion"].get("basis_undeclared")
            ),
        },
    }


def group_analytics(episodes: Sequence[Mapping[str, Any]], key: str) -> list[dict]:
    """한 축으로 쪼갠 지표. 모든 에피소드가 **정확히 한 그룹**에 들어간다(대사 전제)."""
    if key not in GROUPING_KEYS:
        raise ValueError(f"unknown grouping key: {key}")
    buckets: dict[str, list] = {}
    for episode in episodes:
        buckets.setdefault(_label(episode.get(key)), []).append(episode)
    rows = [{"key": key, "value": value, **episode_metrics(rows)} for value, rows in buckets.items()]
    rows.sort(key=lambda row: (-row["episodes"], row["value"]))
    return rows


def _window_slice(
    episodes: Sequence[Mapping[str, Any]], *, cutoff: datetime, days: int | None
) -> list[dict]:
    if days is None:
        return list(episodes)
    floor = cutoff - timedelta(days=days)
    out = []
    for episode in episodes:
        closed = _parse_time(episode.get("closed_at"))
        if closed is not None and closed >= floor:
            out.append(episode)
    return out


def analytics_view(
    episodes: Sequence[Mapping[str, Any]],
    *,
    cutoff: datetime,
    open_episodes: Sequence[Mapping[str, Any]] = (),
) -> dict:
    """창(7d/30d/all) × 축별 분해 + KST 일별 롤업.

    ``open_episodes``(미종결·우측 절단)는 **닫힌 통계에 섞지 않는다** — 별도 칸이다.
    """
    windows: dict[str, Any] = {}
    for name, days in WINDOW_DAYS.items():
        scoped = _window_slice(episodes, cutoff=cutoff, days=days)
        windows[name] = {
            "window": name,
            "days": days,
            "overall": episode_metrics(scoped),
            "groups": {key: group_analytics(scoped, key) for key in GROUPING_KEYS},
        }
    daily_buckets: dict[str, list] = {}
    for episode in episodes:
        day = episode.get("kst_day")
        if day:
            daily_buckets.setdefault(day, []).append(episode)
    daily = [
        {"kst_day": day, **episode_metrics(rows)}
        for day, rows in sorted(daily_buckets.items())
    ]
    return {
        "episode_grain": EPISODE_GRAIN,
        "cutoff": cutoff.isoformat(),
        "grouping_keys": list(GROUPING_KEYS),
        "bases": [DECISION_SAMPLED_BASIS, MARK_PATH_BASIS],
        "windows": windows,
        "daily": daily,
        "daily_basis": "KST 달력일 · 종결 시각 기준",
        "open_episodes": {
            "count": len(open_episodes),
            "rows": [
                {
                    "position_id": episode.get("position_id"),
                    "symbol": episode.get("symbol"),
                    "side": episode.get("side"),
                    "opened_at": episode.get("opened_at"),
                    "fill_count": episode.get("fill_count"),
                }
                for episode in open_episodes
            ],
            "note": "우측 절단(미종결) — 종결 통계에 섞지 않습니다.",
        },
    }


# ── 드리프트 ─────────────────────────────────────────────────────────────────────────


def _metric_expectancy(rows: Sequence[Mapping[str, Any]]) -> float | None:
    return _mean(_numbers(row.get("net_cash") for row in rows))


def _metric_avg_net_r(rows: Sequence[Mapping[str, Any]]) -> float | None:
    return _mean(_numbers(row.get("net_r") for row in rows))


def _metric_win_rate(rows: Sequence[Mapping[str, Any]]) -> float | None:
    cash = _numbers(row.get("net_cash") for row in rows)
    return _ratio(sum(1 for value in cash if value > 0.0), len(cash))


def _cost_share(rows: Sequence[Mapping[str, Any]], field: str) -> float | None:
    """비용 / 승인위험 — 기존 프로젝트 단위(``cost_r``)와 같은 축이다."""
    cost = math.fsum(abs(_finite(row.get(field)) or 0.0) for row in rows)
    risk = math.fsum(abs(_finite(row.get("risk_cash")) or 0.0) for row in rows)
    return _ratio(cost, risk)


def _metric_funding_share(rows: Sequence[Mapping[str, Any]]) -> float | None:
    return _cost_share(rows, "funding_cash")


def _metric_fee_share(rows: Sequence[Mapping[str, Any]]) -> float | None:
    return _cost_share(rows, "fee_cash")


def _metric_invalidation(rows: Sequence[Mapping[str, Any]]) -> float | None:
    if not rows:
        return None
    hits = sum(1 for row in rows if row.get("exit_reason") in INVALIDATION_CLOSE_REASONS)
    return _ratio(hits, len(rows))


#: 지표 → (계산기, 극성). 극성 ``+1`` = 클수록 좋음, ``-1`` = 클수록 나쁨(비용·무효화).
#: 극성을 선언하지 않으면 수수료가 오른 것을 "개선"이라 부르게 된다 — 방향 라벨은 부호만으로
#: 결정되지 않는다.
DRIFT_METRICS: dict[str, tuple[Callable[[Sequence[Mapping[str, Any]]], float | None], int]] = {
    "expectancy_cash": (_metric_expectancy, +1),
    "avg_net_r": (_metric_avg_net_r, +1),
    "win_rate": (_metric_win_rate, +1),
    "funding_cost_share": (_metric_funding_share, -1),
    "invalidation_rate": (_metric_invalidation, -1),
    "fee_share": (_metric_fee_share, -1),
}


def _bootstrap_sigma(
    rows: Sequence[Mapping[str, Any]],
    metric: Callable[[Sequence[Mapping[str, Any]]], float | None],
    *,
    size: int,
    resamples: int,
    seed: int,
) -> float | None:
    """통계량의 재표본 표준편차. 블록 길이 규칙은 SSOT(``default_block_length``)를 부른다.

    에피소드는 시간축에서 자기상관이 있다(같은 레짐이 이어진다). 독립 재표본은 σ 를 과소
    추정하므로 순환 블록으로 뽑는다. 시드 고정 = 같은 원장이면 같은 판정(재현 가능).
    """
    if len(rows) < 2 or size <= 0:
        return None
    block = default_block_length(len(rows))
    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(resamples):
        sample: list[Mapping[str, Any]] = []
        while len(sample) < size:
            start = rng.randrange(len(rows))
            for offset in range(block):
                sample.append(rows[(start + offset) % len(rows)])
                if len(sample) >= size:
                    break
        value = metric(sample)
        if value is not None:
            draws.append(value)
    if len(draws) < 2:
        return None
    sigma = statistics.pstdev(draws)
    return round(sigma, 8) if math.isfinite(sigma) else None


def _chronological(rows: Sequence[Mapping[str, Any]]) -> list[dict]:
    return sorted(
        rows,
        key=lambda row: (_parse_time(row.get("closed_at")) or datetime.max.replace(
            tzinfo=timezone.utc
        ), str(row.get("position_id") or "")),
    )


def detect_drift(
    episodes: Sequence[Mapping[str, Any]],
    *,
    group: str = "overall",
    window_episodes: int = DRIFT_MIN_EPISODES,
    sigma_threshold: float = DRIFT_SIGMA,
    consecutive: int = DRIFT_CONSECUTIVE_WINDOWS,
    resamples: int = DRIFT_RESAMPLES,
    seed: int = DRIFT_SEED,
) -> list[dict]:
    """최근 창이 baseline 분포에서 ``sigma_threshold`` σ 밖으로 ``consecutive`` 창 연속 벗어나면 후보.

    반환 = ``{metric, group, baseline, recent, z, verdict, evidence_ids}`` 목록.
    ``verdict`` ∈ ``drift`` | ``stable`` | ``insufficient_sample`` | ``sigma_undefined``.
    **후보이지 판정이 아니다** — 어떤 다이얼도 여기서 바뀌지 않는다.
    """
    ordered = _chronological(episodes)
    verdicts: list[dict] = []
    need = window_episodes * consecutive
    for name, (metric, polarity) in DRIFT_METRICS.items():
        if len(ordered) < need + window_episodes:
            verdicts.append(
                {
                    "metric": name,
                    "group": group,
                    "baseline": None,
                    "recent": None,
                    "z": None,
                    "sigma": None,
                    "verdict": "insufficient_sample",
                    "reason": (
                        f"에피소드 {len(ordered)}건 — baseline {window_episodes}건 + "
                        f"최근 창 {consecutive}×{window_episodes}건 필요"
                    ),
                    "evidence_ids": [],
                }
            )
            continue
        baseline_rows = ordered[: len(ordered) - need]
        baseline = metric(baseline_rows)
        sigma = _bootstrap_sigma(
            baseline_rows, metric, size=window_episodes, resamples=resamples, seed=seed
        )
        recent_windows = [
            ordered[len(ordered) - need + index * window_episodes:
                    len(ordered) - need + (index + 1) * window_episodes]
            for index in range(consecutive)
        ]
        scores = [metric(rows) for rows in recent_windows]
        if baseline is None or sigma is None or sigma <= 0.0 or any(s is None for s in scores):
            verdicts.append(
                {
                    "metric": name,
                    "group": group,
                    "baseline": baseline,
                    "recent": scores[-1] if scores else None,
                    "z": None,
                    "sigma": sigma,
                    "verdict": "sigma_undefined",
                    "reason": "baseline σ 를 추정할 수 없음(표본 분산 0 또는 지표 미측정)",
                    "evidence_ids": [],
                }
            )
            continue
        zs = [(score - baseline) / sigma for score in scores]
        breached = all(abs(z) >= sigma_threshold for z in zs) and (
            all(z > 0 for z in zs) or all(z < 0 for z in zs)
        )
        evidence_ids = [
            str(row.get("position_id"))
            for rows in recent_windows
            for row in rows
            if row.get("position_id")
        ]
        verdicts.append(
            {
                "metric": name,
                "group": group,
                "baseline": round(baseline, 8),
                "baseline_episodes": len(baseline_rows),
                "recent": round(scores[-1], 8),
                "recent_episodes": window_episodes,
                "z": round(zs[-1], 4),
                "z_series": [round(z, 4) for z in zs],
                "sigma": sigma,
                "sigma_threshold": sigma_threshold,
                "verdict": "drift" if breached else "stable",
                # 극성을 곱한 뒤에야 방향을 말할 수 있다(비용 상승 = 악화).
                "direction": "개선" if zs[-1] * polarity > 0 else "악화",
                "polarity": polarity,
                "reason": None,
                "evidence_ids": evidence_ids[:_EVIDENCE_ID_CAP],
                "evidence_id_count": len(evidence_ids),
            }
        )
    return verdicts


# ── 실험 registry ────────────────────────────────────────────────────────────────────


def registry_view(
    *,
    trials: Sequence[Mapping[str, Any]] = (),
    holdouts: Sequence[Mapping[str, Any]] = (),
    graduation_proposals: Sequence[Mapping[str, Any]] = (),
    reason: str | None = None,
) -> dict:
    """trial 원장 + 기존 졸업 승인 큐 → 실험 표 + 고정 정책 표.

    ``promoted_at``/``rollback_ref`` 는 **현재 생산자가 없다**(acceptance 는 오프라인 CLI 전용).
    없는 것을 지어내지 않고 null + 사유로 남긴다. 승격은 기존 ``/api/graduation_apply``
    승인 경로가 유일하며 이 화면은 새 mutation 을 만들지 않는다.
    """
    holdout_by_campaign = {
        str(row.get("campaign_id")): row for row in holdouts if row.get("campaign_id")
    }
    rows = []
    for trial in trials:
        campaign = str(trial.get("campaign_id") or "")
        access = holdout_by_campaign.get(campaign)
        mode = trial.get("mode")
        rows.append(
            {
                "trial_id": trial.get("trial_id"),
                "campaign_id": campaign or None,
                "hypothesis": trial.get("hypothesis"),
                "mode": mode,
                "status": "홀드아웃 사용" if access else ("봉인 연구" if mode else None),
                "status_reason": None if mode else "trial 원장에 mode 없음",
                "holdout_used": bool(access),
                "holdout_id": (access or {}).get("holdout_id"),
                "holdout_requested_at": (access or {}).get("requested_at"),
                "created_at": trial.get("created_at"),
                "promoted_at": None,
                "promoted_at_reason": "승격 receipt 생산자 없음 — acceptance 는 오프라인 CLI 전용",
                "rollback_ref": None,
                "rollback_ref_reason": "롤백 커밋 원장 생산자 없음",
            }
        )
    rows.sort(key=lambda row: (str(row.get("created_at") or ""), str(row.get("trial_id") or "")))
    pending = [row for row in graduation_proposals if row.get("eligible") and not row.get("already_applied")]
    return {
        "available": reason is None,
        "reason": reason,
        "trials": rows,
        "trial_count": len(rows),
        "holdout_used_count": sum(1 for row in rows if row["holdout_used"]),
        "graduation_pending": len(pending),
        "graduation_route": "/api/graduation",
        "approval_route": "/api/graduation_apply",
        "approval_note": "승격은 기존 졸업 승인 경로 1개 — 이 화면은 제안만 합니다.",
        "auto_change_forbidden": [dict(item) for item in AUTO_CHANGE_FORBIDDEN],
        "auto_change_allowed_with_budget": [dict(item) for item in AUTO_CHANGE_ALLOWED_WITH_BUDGET],
    }


# ── 다음 할 일 보드 ──────────────────────────────────────────────────────────────────

_SEVERITY_SCORE = {"차단": 3.0, "주의": 2.0, "정보": 1.0}
_CATEGORY_ORDER = {"드리프트": 0, "결측": 1, "실험": 2, "계획": 3}


def _recency_weight(age_days: float | None) -> float:
    """최근일수록 큰 가중(반감기 7일). 시각을 모르면 1.0 — 낮춰서 숨기지 않는다."""
    if age_days is None:
        return 1.0
    return round(0.5 ** (max(0.0, age_days) / 7.0), 6)


def _board_item(
    *,
    category: str,
    severity: str,
    title: str,
    evidence: str,
    suggested_slice: str,
    owner: str,
    age_days: float | None = None,
) -> dict:
    weight = _recency_weight(age_days)
    return {
        "category": category,
        "severity": severity,
        "priority": round(_SEVERITY_SCORE.get(severity, 1.0) * weight, 6),
        "title": title,
        "evidence": evidence,
        "suggested_slice": suggested_slice,
        "owner": owner,
    }


def parse_plan_items(text: str, *, anchor: str = "upgrade-campaign-20260913") -> list[dict]:
    """PLAN.md 의 캠페인 절에서 U 표 행을 읽어 미완료 항목을 낸다.

    완료 표기(``✅``/``[x]``/``완료``)가 붙은 행만 닫힌 것으로 본다. 표기가 아예 없으면
    ``미표기``다 — 체크박스 개수를 상태로 착각하지 않는다(§3-N①: 표기는 표기이지 상태가
    아니다). 판정은 표기 그대로 옮기고 여기서 실물을 추정하지 않는다.
    """
    start = text.find(f'id="{anchor}"')
    if start < 0:
        return []
    tail = text[start:]
    end = tail.find('<a id=', 1)
    section = tail[:end] if end > 0 else tail
    items: list[dict] = []
    for line in section.splitlines():
        match = re.match(r"^\|\s*(U\d+)\s*\|([^|]*)\|", line)
        if not match:
            continue
        code, title = match.group(1), match.group(2).strip()
        done = bool(re.search(r"✅|\[x\]|\bDONE\b|완료됨", line))
        items.append(
            {
                "code": code,
                "title": title,
                "done": done,
                "marker": "완료 표기" if done else "미표기",
            }
        )
    return items


def build_board(
    *,
    drift: Sequence[Mapping[str, Any]],
    coverage: Mapping[str, Any],
    registry: Mapping[str, Any],
    plan_items: Sequence[Mapping[str, Any]] = (),
) -> list[dict]:
    """드리프트·결측·실험·계획을 하나의 결정적 순서 보드로. LLM 산문 없음(규칙 기반)."""
    items: list[dict] = []

    for verdict in drift:
        if verdict.get("verdict") != "drift":
            continue
        # 개선 쪽 이탈도 사실이지만 할 일은 아니다 — 등급만 낮추고 숨기지는 않는다.
        items.append(
            _board_item(
                category="드리프트",
                severity="정보" if verdict.get("direction") == "개선" else "주의",
                title=f"{verdict['metric']} {verdict.get('direction') or ''} 드리프트".strip(),
                evidence=(
                    f"baseline {verdict.get('baseline')} → 최근 {verdict.get('recent')} "
                    f"(z {verdict.get('z')}, σ {verdict.get('sigma')}, "
                    f"에피소드 {verdict.get('recent_episodes')}건)"
                ),
                suggested_slice="U7 후속 — 해당 축 분해 후 원인 슬라이스 지정",
                owner="lead",
            )
        )

    for gap in coverage.get("gaps", ()):
        items.append(
            _board_item(
                category="결측",
                severity=str(gap.get("severity") or "주의"),
                title=str(gap.get("title")),
                evidence=str(gap.get("evidence")),
                suggested_slice=str(gap.get("suggested_slice") or "U7 후속 — 생산자 배선"),
                owner=str(gap.get("owner") or "lead"),
                age_days=gap.get("age_days"),
            )
        )

    if registry.get("graduation_pending"):
        items.append(
            _board_item(
                category="실험",
                severity="정보",
                title=f"졸업 승인 대기 {registry['graduation_pending']}건",
                evidence="기존 졸업 큐(/api/graduation)에 적격 제안이 있습니다.",
                suggested_slice="자동매매 → 분석 탭의 졸업 승인",
                owner="대표님 승인",
            )
        )
    for trial in registry.get("trials", ()):
        if trial.get("holdout_used") and not trial.get("promoted_at"):
            items.append(
                _board_item(
                    category="실험",
                    severity="주의",
                    title=f"홀드아웃 소진 — {trial.get('trial_id')}",
                    evidence=(
                        f"holdout {trial.get('holdout_id')} 사용 "
                        f"({trial.get('holdout_requested_at')}) · 승격 receipt 없음"
                    ),
                    suggested_slice="U7 후속 — acceptance receipt 생산자 배선",
                    owner="lead",
                )
            )

    for plan in plan_items:
        if plan.get("done"):
            continue
        items.append(
            _board_item(
                category="계획",
                severity="정보",
                title=f"{plan.get('code')} {plan.get('title')}",
                evidence=f"PLAN.md 업그레이드 캠페인 표 · 상태 {plan.get('marker')}",
                suggested_slice=str(plan.get("code")),
                owner="lead",
            )
        )

    items.sort(
        key=lambda item: (
            -item["priority"],
            _CATEGORY_ORDER.get(item["category"], 9),
            item["title"],
        )
    )
    return items


# ── 원장 조회(read-only) ─────────────────────────────────────────────────────────────


def _connect_ro(path: Path) -> sqlite3.Connection:
    """read-only 커넥션 — 봇이 쓰는 중인 WAL DB 를 byte-identical 로 남긴다."""
    connection = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True, timeout=2.0)
    connection.row_factory = sqlite3.Row
    return connection


def _read(path: Path, missing: str, run: Callable[[sqlite3.Connection], Any], default: Any):
    """원장 하나를 열어 ``run``. 부재·오류는 사유 문자열로 되돌린다(빈 결과로 위장 금지)."""
    if not Path(path).exists():
        return default, f"{missing}: {Path(path).name} 없음"
    try:
        connection = _connect_ro(Path(path))
    except sqlite3.Error as exc:
        return default, f"{missing} 열기 실패: {exc}"
    try:
        return run(connection), None
    except sqlite3.Error as exc:
        return default, f"{missing} 읽기 실패: {exc}"
    finally:
        connection.close()


def _family_by_strategy() -> dict[str, str]:
    """``strategy_id`` → 엣지 패밀리. family 는 durable key 가 아니라 레지스트리에만 있다."""
    import importlib
    import pkgutil

    from auto_trade import weapons as weapons_pkg

    out: dict[str, str] = {}
    for module in pkgutil.iter_modules(weapons_pkg.__path__):
        if module.name.startswith("_"):
            continue
        try:
            spec = importlib.import_module(f"auto_trade.weapons.{module.name}.manifest").SPEC
        except Exception:  # noqa: BLE001 — 한 무기의 import 실패가 표 전체를 지우지 않는다
            continue
        out[spec.strategy_id] = getattr(spec.family, "value", str(spec.family))
    return out


def load_episodes(
    *,
    learning_db: Path,
    runtime_db: Path,
    risk_db: Path,
    cutoff: datetime,
) -> dict:
    """원장 → 에피소드 목록(+미종결·결측 사실). PIT: ``visible_at <= cutoff`` 만 본다."""
    errors: dict[str, str] = {}

    def read_reviews(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT position_id, payload_json, visible_at FROM exit_reviews "
            "WHERE visible_at IS NULL OR visible_at <= ?",
            (cutoff.isoformat(),),
        ).fetchall()

    reviews, error = _read(learning_db, "청산 복기 원장", read_reviews, [])
    if error:
        errors["exit_reviews"] = error

    position_ids = [str(row["position_id"]) for row in reviews]

    def read_fills(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT position_id, action, net_pnl, fee_quote, allocated_funding_quote, "
            "slippage_bps, quantity, price, close_reason, observed_at, initial_risk_cash "
            "FROM shadow_account_fills WHERE available_at IS NULL OR available_at <= ?",
            (cutoff.isoformat(),),
        ).fetchall()

    fills, error = _read(runtime_db, "섀도우 체결 원장", read_fills, [])
    if error:
        errors["shadow_account_fills"] = error

    by_position: dict[str, list[dict]] = {}
    for row in fills:
        by_position.setdefault(str(row["position_id"]), []).append(dict(row))

    def read_layers(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT parent_position_id, entry_role FROM inventory_layers_v1 "
            "WHERE visible_at IS NULL OR visible_at <= ?",
            (cutoff.timestamp(),),
        ).fetchall()

    layers, error = _read(runtime_db, "캠페인 레이어 원장", read_layers, [])
    if error:
        errors["inventory_layers_v1"] = error
    layer_role = {
        str(row["parent_position_id"]): str(row["entry_role"])
        for row in layers
        if row["parent_position_id"]
    }

    def read_cash(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT DISTINCT position_id FROM position_cash_observations_v1 "
            "WHERE written_at >= ?",
            ((cutoff - timedelta(hours=24)).timestamp(),),
        ).fetchall()

    cash_rows, error = _read(runtime_db, "현금경로 관측", read_cash, [])
    if error:
        errors["position_cash_observations_v1"] = error
    cash_positions = {str(row["position_id"]) for row in cash_rows}

    def read_policy(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT position_id, policy_version, evaluated_at FROM risk_decisions "
            "WHERE lane = 'entry' AND verdict = 'allowed' AND policy_version IS NOT NULL "
            "AND position_id IS NOT NULL AND available_at <= ? ORDER BY evaluated_at ASC",
            (cutoff.timestamp(),),
        ).fetchall()

    policy_rows, error = _read(risk_db, "리스크 판정 원장", read_policy, [])
    if error:
        errors["risk_decisions"] = error
    policy_version = {str(row["position_id"]): str(row["policy_version"]) for row in policy_rows}

    try:
        families = _family_by_strategy()
    except Exception as exc:  # noqa: BLE001 — 레지스트리 실패는 사유로 남기고 표는 그린다
        families = {}
        errors["weapon_registry"] = f"{type(exc).__name__}: {exc}"

    episodes: list[dict] = []
    for row in reviews:
        position_id = str(row["position_id"])
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            errors.setdefault("payload_json", f"{position_id} 복기 payload 판독 실패")
            continue
        if not isinstance(payload, dict):
            continue
        strategy_id = payload.get("cell_strategy_id")
        episodes.append(
            build_episode(
                payload,
                position_id=position_id,
                fills=by_position.get(position_id, ()),
                family=families.get(str(strategy_id)) if strategy_id else None,
                policy_version=policy_version.get(position_id),
                # 레이어 행이 없는 포지션 = 단일 레그(캠페인 원장이 차기 전 현재 상태).
                layer_role=layer_role.get(position_id) or "single",
                scenario_kind=None,
                knowledge_at=row["visible_at"],
            )
        )

    reviewed = set(position_ids)
    open_positions = sorted(set(by_position) - reviewed)
    open_episodes = [
        {
            "position_id": position_id,
            "symbol": UNLABELLED,
            "side": UNLABELLED,
            "opened_at": min(
                (
                    moment.isoformat()
                    for moment in (
                        _parse_time(fill.get("observed_at"))
                        for fill in by_position[position_id]
                    )
                    if moment is not None
                ),
                default=None,
            ),
            "fill_count": len(by_position[position_id]),
            "has_cash_path": position_id in cash_positions,
        }
        for position_id in open_positions
    ]
    return {
        "episodes": episodes,
        "open_episodes": open_episodes,
        "cash_path_positions_24h": len(cash_positions),
        "errors": errors,
    }


def coverage_gaps(
    *,
    episodes: Sequence[Mapping[str, Any]],
    open_episodes: Sequence[Mapping[str, Any]],
    errors: Mapping[str, str],
) -> dict:
    """결측을 **숨기지 않고** 항목으로 낸다(§3-O⑤ — 접기·'없음' 라벨은 처리가 아니다)."""
    gaps: list[dict] = []

    without_cash = [row for row in open_episodes if not row.get("has_cash_path")]
    if open_episodes and without_cash:
        gaps.append(
            {
                "title": f"cash path 결측 — 미종결 {len(without_cash)}/{len(open_episodes)}건",
                "evidence": (
                    "최근 24h position_cash_observations_v1 행이 없는 미종결 포지션: "
                    + ", ".join(str(row["position_id"]) for row in without_cash[:5])
                ),
                "severity": "주의",
                "suggested_slice": "U7 후속 — 현금경로 관측 배선 점검",
                "owner": "lead",
            }
        )

    versioned = [
        episode
        for episode in episodes
        if episode["capture"].get("metric_version") == CAPTURE_METRIC_VERSION
    ]
    measured = [episode for episode in versioned if episode["capture"].get("ratio") is not None]
    if versioned and not measured:
        reasons: dict[str, int] = {}
        for episode in versioned:
            code = _label(episode["capture"].get("reason"))
            reasons[code] = reasons.get(code, 0) + 1
        gaps.append(
            {
                "title": f"포획률 미산출 — {CAPTURE_METRIC_VERSION} {len(versioned)}건 전부 결측",
                "evidence": " · ".join(f"{code} {count}건" for code, count in reasons.items()),
                "severity": "주의",
                "suggested_slice": "U7 후속 — 현금경로 표본 격자 완결",
                "owner": "lead",
            }
        )

    for basis in (DECISION_SAMPLED_BASIS, MARK_PATH_BASIS):
        measured_n = sum(
            1 for episode in episodes if episode["excursion"][basis].get("mae_r") is not None
        )
        if episodes and measured_n == 0:
            gaps.append(
                {
                    "title": f"MAE/MFE 미산출 — {basis} 표본 0",
                    "evidence": f"종결 에피소드 {len(episodes)}건 중 이 basis 로 선언된 행 0건",
                    "severity": "주의",
                    "suggested_slice": "U7 후속 — 해당 basis 생산자 배선",
                    "owner": "lead",
                }
            )

    undeclared = sum(1 for episode in episodes if episode["excursion"].get("basis_undeclared"))
    if undeclared:
        gaps.append(
            {
                "title": f"excursion basis 미선언 {undeclared}건",
                "evidence": "mae_r 은 있으나 basis 라벨이 없어 어느 기준인지 판정 불가(구 스키마 행)",
                "severity": "정보",
                "suggested_slice": "U7 후속 — 과거 행 basis 소급 표기 여부 판정",
                "owner": "lead",
            }
        )

    for source, reason in sorted(errors.items()):
        gaps.append(
            {
                "title": f"원장 읽기 실패 — {source}",
                "evidence": reason,
                "severity": "차단",
                "suggested_slice": "U7 후속 — 원장 경로·스키마 확인",
                "owner": "lead",
            }
        )

    return {"gaps": gaps, "gap_count": len(gaps)}


def self_improvement_read_model(
    *,
    learning_db: Path,
    runtime_db: Path,
    risk_db: Path,
    trials_db: Path | None = None,
    plan_path: Path | None = None,
    graduation_proposals: Sequence[Mapping[str, Any]] = (),
    as_of: datetime | None = None,
) -> dict:
    """``/api/self_improvement`` 의 payload. 읽기 전용 · 아무것도 바꾸지 않는다."""
    cutoff = as_of or datetime.now(timezone.utc)
    if cutoff.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")

    loaded = load_episodes(
        learning_db=learning_db, runtime_db=runtime_db, risk_db=risk_db, cutoff=cutoff
    )
    episodes = loaded["episodes"]
    analytics = analytics_view(
        episodes, cutoff=cutoff, open_episodes=loaded["open_episodes"]
    )
    drift = detect_drift(episodes)

    trials: list[dict] = []
    holdouts: list[dict] = []
    registry_reason: str | None = None
    if trials_db is None or not Path(trials_db).exists():
        registry_reason = (
            "trial 원장 없음 — acceptance/trial 은 오프라인 replay CLI 전용(런타임 배선 0)"
        )
    else:
        rows, error = _read(
            Path(trials_db),
            "trial 원장",
            lambda connection: (
                [
                    dict(row)
                    for row in connection.execute(
                        "SELECT trial_id, campaign_id, hypothesis, created_at, mode "
                        "FROM trial_records"
                    )
                ],
                [
                    dict(row)
                    for row in connection.execute(
                        "SELECT campaign_id, holdout_id, requested_at, reason, trial_id "
                        "FROM holdout_access"
                    )
                ],
            ),
            ([], []),
        )
        if error:
            registry_reason = error
        else:
            trials, holdouts = rows

    registry = registry_view(
        trials=trials,
        holdouts=holdouts,
        graduation_proposals=graduation_proposals,
        reason=registry_reason,
    )

    coverage = coverage_gaps(
        episodes=episodes,
        open_episodes=loaded["open_episodes"],
        errors=loaded["errors"],
    )
    plan_items: list[dict] = []
    if plan_path is not None and Path(plan_path).exists():
        plan_items = parse_plan_items(Path(plan_path).read_text(encoding="utf-8"))

    board = build_board(
        drift=drift, coverage=coverage, registry=registry, plan_items=plan_items
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "available": True,
        "reason": None,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cutoff": cutoff.isoformat(),
        "cutoff_kst": cutoff.astimezone(KST).isoformat(timespec="seconds"),
        "analytics": analytics,
        "drift": drift,
        "drift_thresholds": {
            "sigma": DRIFT_SIGMA,
            "consecutive_windows": DRIFT_CONSECUTIVE_WINDOWS,
            "min_episodes": DRIFT_MIN_EPISODES,
            "status": "unverified initial",
        },
        "registry": registry,
        "coverage": coverage,
        "board": board,
        "errors": loaded["errors"],
        "scenario_kind_reason": (
            "scenario kind 는 저장되지 않습니다 — scenarios 원장은 reap 되고 "
            "entry_evidence.candidate_json 에 hypothesis.kind 가 없습니다(실측 2026-09-13)."
        ),
    }
