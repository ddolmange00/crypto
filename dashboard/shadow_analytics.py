"""U7 — 섀도우 매매 분석 read model + 자가발전 진단(드리프트·실험 registry·할 일 보드).

**표본 단위 = EPISODE(캠페인/포지션), 체결(fill)이 아니다.** 승리 캠페인을 100 조각으로
쪼개도 통계가 변하지 않아야 한다(A1 검수 S0 #1 — 체결 행을 표본으로 세면 같은 결과를
분할 수만큼 재가중하게 된다). 따라서 현금·수수료·펀딩·슬리피지는 **에피소드로 먼저 합산**한
뒤에야 평균·PF·분산에 들어간다.

에피소드 키는 **캠페인 관계가 있으면 ``trade_campaign_id``, 없으면 ``position_id``** 다(A2 검수
S0 #5 — 부모 분할도 체결 분할과 똑같이 통계를 뒤집는다: 이긴 캠페인 하나를 부모 100 개로
쪼개면 평균 R −0.333 → +0.961, 승률 33 → 98%). 캠페인 등급의 현금·위험은 기존 학습층
``learn/attribution.aggregate_trade_campaign_economics`` 를 **그대로 호출**해 얻고(새 R 식을
만들지 않는다), 그 계약이 불가하면 물리 체결 합산으로 내려가되 **등급은 캠페인을 유지**한다.
각 에피소드는 자기 등급을 ``grain`` 으로 들고 다닌다(``campaign`` | ``position``).

**PIT**: 모든 원천은 ``visible_at`` 이 봉인됐고 cutoff 이하인 행만 본다(A2 S0 #6 — 미봉인
NULL·cutoff 이후 봉인 행이 7d/30d/all 에 새면 과거 조회가 미래를 읽는다). 체결은 읽기전용
``SqliteEffectStore(initialize=False, read_only=True).read_shadow_fills`` 가 이 규칙과 경제값
revision 선택의 SSOT 다 — 여기서 다시 구현하지 않는다.

포획률(capture ratio)은 **기존 현금경로 계약을 그대로 인용**한다 — 재계산하지 않는다.
``learn/exit_review.read_reviews_with_cash_capture`` 가 원본 복기 + **가시적인 capture
supplement 를 병합한 현재 유효값**을 주는 유일한 조회 API 이고, U7 은 그것만 읽는다(A2 S0 #7 —
원본 행만 읽으면 철회된 capture 가 계속 측정 표본으로 남는다: ``.6`` → supplement 가
``cash_path_gap``·ratio NULL 로 철회해도 ``.6`` 과 ``n_with_capture=1`` 이 유지됐다).
``metric_version == "cash_capture.v2"`` 만 집계한다(v1·무버전은 `legacy` 로 분리). 값이 없으면
0 이 아니라 **null + 사유**다.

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

from auto_trade.research.learn.excursion_stats import (
    DECISION_SAMPLED_BASIS,
    MARK_PATH_BASIS,
    quantile,
)
from auto_trade.research.learn.paired_block import default_block_length
from auto_trade.market_data.us_session import KST, kst_calendar_day

SCHEMA_VERSION = "desk.self-improvement.v1"

#: 표본 1건 = 에피소드 1건. 체결 행이 아니다(분할 불변).
EPISODE_GRAIN = "campaign_episode"

#: 한 에피소드가 실제로 어느 등급으로 묶였는가 — 선언된 ``EPISODE_GRAIN`` 과 달리 행마다 다르다.
#: 캠페인 원장이 관계를 증언하면 ``CAMPAIGN_GRAIN``, 증언이 없으면 물리 부모 1개 = 1 에피소드.
CAMPAIGN_GRAIN = "campaign"
POSITION_GRAIN = "position"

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

#: "인자를 주지 않았다" 와 "None 을 주었다"(= 미측정으로 확정)를 구분하는 sentinel.
_UNSET = object()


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
    """ISO 문자열·epoch 초·``datetime`` → tz-aware UTC. 읽지 못하면 None(추정 금지)."""
    if value is None or isinstance(value, bool):
        return None
    # 원장 reader 는 이미 tz-aware ``datetime`` 을 준다 — 문자열만 받으면 그 값이 조용히
    # None 이 되어 "시각 미상"으로 위장한다(지금 무해 ≠ 정합).
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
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

    **청산 경제값 결측 ≠ 본전**(A2 검수 S1 #13). ENTRY/ADD 의 ``net_pnl`` NULL 은 아직 실현된
    것이 없다는 정상값이라 0 으로 더해도 되지만, **청산 체결의 NULL 은 "얼마였는지 모른다"**
    이며 0 으로 채우면 미지의 청산이 *측정된 본전 1건*으로 둔갑해 승률·기대값·PF 를 전부
    오염시킨다. 그래서 청산 결측이 하나라도 있으면 ``net_cash`` 는 0 이 아니라 **None(미측정)**
    이고, 그 건수는 ``missing_economics`` 로 따로 나온다(숨기지 않는다 — §3-O⑤).

    같은 병의 다른 얼굴: **청산 체결이 하나도 안 보이는 에피소드**(진입만 보이거나 청산 행이
    아직 봉인되지 않은 경우)도 실현 현금이 0 이 아니라 *미상*이다. 이 함수는 복기가 있는
    (=종결된) 에피소드에서만 불리므로, 청산이 안 보이면 그것은 "본전"이 아니라 "못 봤다"다.
    """
    exit_rows = [row for row in fills if row.get("action") in EXIT_ACTIONS]
    missing_economics = sum(1 for row in exit_rows if _finite(row.get("net_pnl")) is None)
    measured = bool(fills) and bool(exit_rows) and not missing_economics
    net_cash = math.fsum(_finite(row.get("net_pnl")) or 0.0 for row in fills)
    fee_cash = math.fsum(_finite(row.get("fee_quote")) or 0.0 for row in fills)
    funding_cash = math.fsum(_finite(row.get("allocated_funding_quote")) or 0.0 for row in fills)
    exit_risk = _numbers(row.get("initial_risk_cash") for row in exit_rows)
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
        "net_cash": round(net_cash, 8) if measured else None,
        "fee_cash": round(fee_cash, 8) if fills else None,
        "funding_cash": round(funding_cash, 8) if fills else None,
        "risk_cash": round(math.fsum(exit_risk), 8) if exit_risk else None,
        "slippage_bps": round(weighted / weight, 6) if weight > 0.0 else None,
        "exit_reason": terminal,
        "missing_economics": missing_economics,
        "missing_economics_reason": (
            None
            if measured
            else (
                f"청산 체결 {missing_economics}건의 net_pnl 미기재 — 현금·승률 표본에서 제외"
                if missing_economics
                else "이 에피소드의 청산 체결이 보이지 않음 — 실현 현금 미상(0 아님)"
            )
        ),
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


def _capture_not_defined(parents: int) -> dict:
    """캠페인이 부모 여러 개를 묶었을 때의 포획률 칸 — 0 도 값도 아닌 **미정의 + 사유**.

    포획률은 ``position_lifecycle_net_cash_quote`` basis 의 *포지션* 지표다. 부모 N 개를 한
    캠페인으로 묶는 순간 그 중 하나를 대표로 쓰거나 평균 내는 것은 정의에 없는 값을 만드는
    것이다(A1 #12 의 basis 혼합 금지와 같은 축) — 그래서 값 대신 사유를 낸다.
    """
    return {
        "ratio": None,
        "metric_version": None,
        "status": None,
        "reason": f"캠페인 부모 {parents}개 — 포지션 단위 포획률의 캠페인 등급 합산 정의 없음",
        "coverage": None,
        "legacy_ratio": None,
    }


def _excursion_not_defined() -> dict:
    """캠페인 등급의 MAE/MFE 칸 — 두 basis 모두 표본 없음(값을 지어내지 않는다)."""
    empty = {
        "mae_r": None,
        "mfe_r": None,
        "sample_count": None,
        "coverage": None,
        "max_gap_seconds": None,
    }
    return {
        DECISION_SAMPLED_BASIS: dict(empty),
        MARK_PATH_BASIS: dict(empty),
        "basis_undeclared": False,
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
    grain: str = POSITION_GRAIN,
    campaign_id: str | None = None,
    position_ids: Sequence[str] = (),
    economics: Mapping[str, Any] | None = None,
    net_r: Any = _UNSET,
    capture: Mapping[str, Any] | None = None,
    excursion: Mapping[str, Any] | None = None,
    span: tuple[Any, Any] | None = None,
) -> dict:
    """청산 복기 payload 한 건 + 그 에피소드의 체결들 → 에피소드 1건(순수).

    ``grain`` 이 ``CAMPAIGN_GRAIN`` 이면 ``fills`` 는 캠페인 소속 **전 부모의 체결**이고,
    ``economics``/``net_r`` 로 학습층 캠페인 귀속값을 주입할 수 있다(주입이 없으면 물리 체결
    합산이 그대로 쓰인다 — 어느 쪽이든 등급은 캠페인이라 부모 분할이 표본 수를 늘리지 못한다).

    ``span`` = ``(opened_at, closed_at)`` — 캠페인 등급의 **전체 범위**(A3 검수 S2 #9). 여러 부모를
    묶은 에피소드에서 대표 복기 한 건의 시각을 쓰면 캠페인이 마지막 부모만큼만 산 것으로 줄어든다
    (반례: p1 00:00→04:00 · p2 03:00→04:00 → 03:00 시작·60분). 범위를 주면 보유시간도
    ``closed − opened`` 로 같은 좌표에서 나오고, 세션 버킷·KST 일도 그 범위를 따른다. 주지 않으면
    포지션 등급 그대로 원장의 ``opened_at``/``closed_at``/``holding_seconds`` 를 인용한다.
    """
    if span is None:
        opened_at = _parse_time(payload.get("opened_at"))
        closed_at = _parse_time(payload.get("closed_at"))
        holding = _finite(payload.get("holding_seconds"))
    else:
        opened_at, closed_at = _parse_time(span[0]), _parse_time(span[1])
        holding = (
            (closed_at - opened_at).total_seconds()
            if opened_at is not None and closed_at is not None
            else None
        )
    # 모든 에피소드가 자기 경제값 출처를 들고 다닌다 — 캠페인 행에만 붙이면 소비자가
    # ``episode["economics_source"]`` 를 쓰는 순간 포지션 행에서 KeyError 가 난다(§3-J).
    rollup = {
        **_fill_rollup(fills),
        "economics_source": "fill_rollup",
        "economics_reason": None,
        "campaign_coverage": None,
        "campaign_state": None,
        # 캠페인 종결 근거 — 포지션 등급에서도 키가 존재해야 소비자가 안전하다(§3-J).
        "campaign_pending_orders": [],
        "campaign_sample_count": None,
    }
    if economics:
        rollup.update(economics)
    return {
        "position_id": position_id,
        "grain": grain,
        "campaign_id": campaign_id,
        "position_ids": list(position_ids) or [position_id],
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
        "net_r": (
            _finite(payload.get("realized_net_r")) if net_r is _UNSET else _finite(net_r)
        ),
        "cost_r": _finite(payload.get("cost_r")),
        "verdict": payload.get("verdict"),
        "regret_kind": payload.get("regret_kind"),
        "exit_channel": payload.get("exit_channel"),
        "capture": dict(capture) if capture is not None else _capture_block(payload),
        "excursion": dict(excursion) if excursion is not None else _excursion_block(payload),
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
    known_exit = [episode for episode in episodes if episode.get("exit_reason")]
    invalidations = sum(
        1 for episode in known_exit if episode.get("exit_reason") in INVALIDATION_CLOSE_REASONS
    )
    grain_counts: dict[str, int] = {}
    for episode in episodes:
        code = _label(episode.get("grain"))
        grain_counts[code] = grain_counts.get(code, 0) + 1
    # 실현 현금을 못 읽은 에피소드는 위 ``net_cash`` 표본에서 이미 빠져 있다(``_fill_rollup``
    # 이 None 을 낸다). 빠졌다는 사실 자체를 화면에 내보내지 않으면 "표본이 원래 그만큼"으로
    # 보이므로 에피소드 수(=미상)와 체결 건수(=net_pnl 결측)를 같이 낸다.
    missing_fills = sum(int(episode.get("missing_economics") or 0) for episode in episodes)
    missing_episodes = sum(1 for episode in episodes if episode.get("net_cash") is None)
    loss_total = math.fsum(losses)
    return {
        "episodes": len(episodes),
        "episode_grain": EPISODE_GRAIN,
        "grain_counts": [
            {"grain": code, "count": count}
            for code, count in sorted(grain_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "missing_economics_episodes": missing_episodes,
        "missing_economics_fills": missing_fills,
        "missing_economics_reason": (
            None
            if not missing_episodes
            else (
                f"실현 현금 미상 에피소드 {missing_episodes}건"
                f"(그 중 청산 net_pnl 미기재 체결 {missing_fills}건) — "
                "현금·승률·PF 표본에서 제외했습니다"
            )
        ),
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
        # 분모 = 청산 사유를 아는 에피소드(모르는 행을 '무효화 아님'으로 세지 않는다).
        "invalidation_rate": _ratio(invalidations, len(known_exit)),
        "invalidation_measured": len(known_exit),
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
                    # 캠페인 등급 행은 부모 여러 개를 대표한다 — 포지션 1건으로 읽히면 안 된다.
                    "grain": episode.get("grain", POSITION_GRAIN),
                    "position_count": len(episode.get("position_ids") or [1]),
                    # **왜** 아직 결과가 아닌지를 같이 낸다(§3-O⑤ — 빈칸으로 숨기지 않는다).
                    "open_reason": episode.get("open_reason"),
                    "pending_order_ids": list(episode.get("pending_order_ids") or []),
                }
                for episode in open_episodes
            ],
            "note": (
                "우측 절단(미종결) — 종결 통계에 섞지 않습니다. 캠페인 등급 행은 부모 하나라도 "
                "복기 전이면 아직 결과가 아닙니다."
            ),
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


def _cost_share(rows: Sequence[Mapping[str, Any]], field: str, *, sign: int) -> float | None:
    """비용 / 승인위험 — 기존 프로젝트 단위(``cost_r``)와 같은 축이다.

    **절댓값을 쓰지 않는다**(A2 검수 S1 #15). 원장 부호 규약의 1차 출처는
    ``learn/attribution.py`` 의 청산 현금 항등식이다::

        net_pnl = realized_pnl − fee_quote − allocated_entry_fee_quote + allocated_funding_quote

    즉 **펀딩은 +로 들어간다** — 양수 = 수취(이익), 음수 = 지급(비용). 수수료는 −로 들어가
    양수 = 비용, 음수 = 리베이트(같은 파일이 "Signed entry fees may be rebates and must not be
    clipped" 라고 명시한다). ``abs()`` 를 씌우면 **받은 펀딩이 늘어난 것을 "비용 상승·악화"로**
    보고하게 된다(검수 반례: 지급 −10 → 수취 +40 이 비용비중 .12 → .42 로 "악화"). 그래서 이
    함수는 부호를 보존하고, 호출자가 ``sign`` 으로 "비용 방향"을 선언한다: 수수료는 ``+1``
    (양수가 비용), 펀딩은 ``-1``(양수가 수취이므로 뒤집어야 비용이 된다). 결과는 두 지표 모두
    **양수 = 순비용, 음수 = 순이익**이라 극성 ``-1``(클수록 나쁨)이 일관되게 성립한다.

    분모는 승인위험 합이다. 음수·0 이면 비중이 정의되지 않으므로 ``abs()`` 로 부호를 지워
    양수인 척하지 않고 **None(미정의)** 을 낸다.
    """
    cost = math.fsum(sign * (_finite(row.get(field)) or 0.0) for row in rows)
    risk = math.fsum(_finite(row.get("risk_cash")) or 0.0 for row in rows)
    return _ratio(cost, risk) if risk > 0.0 else None


def _metric_funding_share(rows: Sequence[Mapping[str, Any]]) -> float | None:
    """순 펀딩 **비용** 비중 — 지급이 양수, 수취가 음수(원장 부호를 뒤집어 비용축에 맞춘다)."""
    return _cost_share(rows, "funding_cash", sign=-1)


def _metric_fee_share(rows: Sequence[Mapping[str, Any]]) -> float | None:
    """순 수수료 비중 — 지급이 양수, 리베이트가 음수(원장 부호 그대로가 이미 비용축)."""
    return _cost_share(rows, "fee_cash", sign=+1)


def _metric_invalidation(rows: Sequence[Mapping[str, Any]]) -> float | None:
    """무효화 청산 비율 — 분모는 **청산 사유를 아는** 에피소드다.

    사유를 모르는 행을 "무효화 아님"으로 세면 결측이 분모에만 들어가 비율을 체계적으로 낮춘다
    (``win_rate`` 가 측정된 현금만 세는 것과 같은 규칙).
    """
    known = [row for row in rows if row.get("exit_reason")]
    if not known:
        return None
    hits = sum(1 for row in known if row.get("exit_reason") in INVALIDATION_CLOSE_REASONS)
    return _ratio(hits, len(known))


def _has(field: str) -> Callable[[Mapping[str, Any]], bool]:
    return lambda row: _finite(row.get(field)) is not None


def _has_cost(field: str) -> Callable[[Mapping[str, Any]], bool]:
    """비중 지표의 유효 관측 = 분자·분모가 **둘 다** 있는 행."""
    return lambda row: (
        _finite(row.get(field)) is not None and _finite(row.get("risk_cash")) is not None
    )


def _has_exit_reason(row: Mapping[str, Any]) -> bool:
    """무효화 비율의 유효 관측 = **어떻게 끝났는지 아는** 행.

    사유를 모르는 행을 "무효화 아님"으로 세면 결측이 분모에만 들어가 비율을 체계적으로 낮춘다.
    """
    return bool(row.get("exit_reason"))


#: 지표 → (계산기, 극성, 유효 관측 판정). 극성 ``+1`` = 클수록 좋음, ``-1`` = 클수록 나쁨.
#: 극성을 선언하지 않으면 수수료가 오른 것을 "개선"이라 부르게 된다 — 방향 라벨은 부호만으로
#: 결정되지 않는다.
#:
#: **유효 관측 판정이 세 번째 칸에 있는 이유**(A2 검수 S1 #14): 표본 하한(≥20)은 *행 수*가
#: 아니라 *그 지표가 실제로 측정된 관측 수*에 걸려야 한다. 20 행 중 ``net_r`` 이 하나만 유효해도
#: 행 수로 세면 "최근 20건"으로 통과하고, baseline σ 는 20 건 평균의 산포인데 최근값은 1 건
#: 평균이라 스케일이 달라 z 가 폭주한다(검수 실측 ``z = −4056.6309``). 그래서 창 분할도 σ
#: 재표본도 **유효 관측만** 골라 같은 크기로 맞춘다.
DRIFT_METRICS: dict[
    str,
    tuple[
        Callable[[Sequence[Mapping[str, Any]]], float | None],
        int,
        Callable[[Mapping[str, Any]], bool],
    ],
] = {
    "expectancy_cash": (_metric_expectancy, +1, _has("net_cash")),
    "avg_net_r": (_metric_avg_net_r, +1, _has("net_r")),
    "win_rate": (_metric_win_rate, +1, _has("net_cash")),
    "funding_cost_share": (_metric_funding_share, -1, _has_cost("funding_cash")),
    "invalidation_rate": (_metric_invalidation, -1, _has_exit_reason),
    "fee_share": (_metric_fee_share, -1, _has_cost("fee_cash")),
}


def _bootstrap_sigma(
    rows: Sequence[Mapping[str, Any]],
    metric: Callable[[Sequence[Mapping[str, Any]]], float | None],
    *,
    size: int,
    resamples: int,
    seed: int,
) -> tuple[float | None, int]:
    """통계량의 재표본 표준편차 + **유효 draw 수**. 블록 길이 = SSOT(``default_block_length``).

    에피소드는 시간축에서 자기상관이 있다(같은 레짐이 이어진다). 독립 재표본은 σ 를 과소
    추정하므로 순환 블록으로 뽑는다. 시드 고정 = 같은 원장이면 같은 판정(재현 가능).

    ``rows`` 는 호출자가 **해당 지표의 유효 관측만** 걸러서 넘긴다 — 그래야 draw 한 건이 최근
    창과 같은 크기(``size``)의 유효 관측으로 계산되어 z 의 스케일이 맞는다(A2 #14). 유효 draw
    수를 함께 돌려주어 호출자가 "σ 는 나왔지만 근거가 몇 개였나"를 숨기지 않고 낸다.
    """
    if len(rows) < 2 or size <= 0:
        return None, 0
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
        return None, len(draws)
    sigma = statistics.pstdev(draws)
    return (round(sigma, 8) if math.isfinite(sigma) else None), len(draws)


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
    """최근 창이 baseline 분포에서 ``sigma_threshold`` σ 밖으로 ``consecutive`` 창 연속 벗어나면 **이상 후보**.

    반환 = ``{metric, group, baseline, recent, z, verdict, evidence_ids}`` 목록.
    ``verdict`` ∈ ``drift`` | ``stable`` | ``insufficient_sample`` | ``sigma_undefined``.
    ``drift`` 는 **이상 후보**라는 뜻이지 드리프트 확정이 아니다 — 2σ 규칙의 heavy-tail 오탐률은
    미검증이고(A2 검수 판정), 임계는 전부 ``# unverified initial`` 이며 어떤 다이얼도 여기서
    바뀌지 않는다.

    창 분할은 **지표별 유효 관측** 위에서 한다(A2 #14). 행 수로 세면 20 행 중 1 건만 유효한
    창이 "20건짜리 창"으로 통과해 σ 스케일이 어긋난다.
    """
    ordered = _chronological(episodes)
    verdicts: list[dict] = []
    need = window_episodes * consecutive
    for name, (metric, polarity, is_valid) in DRIFT_METRICS.items():
        valid = [row for row in ordered if is_valid(row)]
        if len(valid) < need + window_episodes:
            verdicts.append(
                {
                    "metric": name,
                    "group": group,
                    "baseline": None,
                    "recent": None,
                    "z": None,
                    "sigma": None,
                    "verdict": "insufficient_sample",
                    "valid_observations": len(valid),
                    "rows": len(ordered),
                    "reason": (
                        f"이 지표의 유효 관측 {len(valid)}건(에피소드 {len(ordered)}건) — "
                        f"baseline {window_episodes}건 + 최근 창 {consecutive}×{window_episodes}건 필요"
                    ),
                    "evidence_ids": [],
                }
            )
            continue
        baseline_rows = valid[: len(valid) - need]
        baseline = metric(baseline_rows)
        sigma, draws = _bootstrap_sigma(
            baseline_rows, metric, size=window_episodes, resamples=resamples, seed=seed
        )
        recent_windows = [
            valid[len(valid) - need + index * window_episodes:
                  len(valid) - need + (index + 1) * window_episodes]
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
                    "valid_observations": len(valid),
                    "rows": len(ordered),
                    "bootstrap_draws": draws,
                    "reason": (
                        "baseline σ 를 추정할 수 없음(표본 분산 0, 유효 재표본 "
                        f"{draws}건, 또는 지표 미측정)"
                    ),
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
                # 행 수가 아니라 이 지표의 **유효 관측 수**다(창 하나당 정확히 이만큼).
                "recent_episodes": window_episodes,
                "valid_observations": len(valid),
                "rows": len(ordered),
                "bootstrap_draws": draws,
                "z": round(zs[-1], 4),
                "z_series": [round(z, 4) for z in zs],
                "sigma": sigma,
                "sigma_threshold": sigma_threshold,
                # ``drift`` = 이상 후보이지 확정이 아니다(2σ 오탐률 미검증).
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

#: 보드 카테고리. ``이상 후보`` 는 옛 "드리프트"다 — 2σ 규칙은 코드상 **후보 탐지**이고
#: heavy-tail 오탐률은 미검증이라(A2 검수 판정) "드리프트 확정"이라 부르지 않는다.
DRIFT_CATEGORY = "이상 후보"
_CATEGORY_ORDER = {DRIFT_CATEGORY: 0, "결측": 1, "실험": 2, "계획": 3}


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
                category=DRIFT_CATEGORY,
                severity="정보" if verdict.get("direction") == "개선" else "주의",
                title=f"{verdict['metric']} {verdict.get('direction') or ''} 이상 후보".strip(),
                evidence=(
                    f"baseline {verdict.get('baseline')} → 최근 {verdict.get('recent')} "
                    f"(z {verdict.get('z')}, σ {verdict.get('sigma')}, "
                    f"유효 관측 {verdict.get('recent_episodes')}건) · 후보이지 확정 아님"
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

    from auto_trade import strategies as strategies_pkg

    out: dict[str, str] = {}
    # R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹 — 계열 폴더를 먼저 편다.
    for root in strategies_pkg.weapon_family_roots():
        for module in pkgutil.iter_modules([str(root)]):
            if module.name.startswith("_"):
                continue
            module_name = f"{strategies_pkg.__name__}.{root.name}.{module.name}.manifest"
            try:
                spec = importlib.import_module(module_name).SPEC
            except Exception:  # noqa: BLE001 — 한 무기의 import 실패가 표 전체를 지우지 않는다
                continue
            out[spec.strategy_id] = getattr(spec.family, "value", str(spec.family))
    return out


def _fill_row(record: Any) -> dict:
    """``ShadowFillRecord`` → ``_fill_rollup`` 입력 dict(원장 컬럼명 그대로).

    이름을 바꾸지 않는 이유: 롤업이 읽는 키가 곧 원장 계약이라, 여기서 별칭을 만들면 스키마가
    바뀌었을 때 조용히 0/None 으로 떨어진다(§3-O② 조용한 폴백 금지).
    """
    return {
        "position_id": record.position_id,
        "action": record.action.value,
        "net_pnl": record.net_pnl,
        "fee_quote": record.fee_quote,
        "allocated_funding_quote": record.allocated_funding_quote,
        "slippage_bps": record.slippage_bps,
        "quantity": record.quantity,
        "price": record.price,
        "close_reason": record.close_reason,
        "observed_at": record.observed_at,
        "initial_risk_cash": record.initial_risk_cash,
    }


def _read_store(path: Path, missing: str, run: Callable[[Any], Any], default: Any):
    """읽기 전용 effect store 하나를 열어 ``run``. 부재·오류는 사유 문자열로 돌려준다.

    ``initialize=False, read_only=True`` — 스키마 설치도 visibility 봉인도 하지 않는다(조회가
    원장을 바꾸면 그것은 더 이상 조회가 아니다). PIT 필터와 경제값 revision 선택은 그 store 의
    ``read_shadow_fills`` 가 SSOT 이고 여기서 다시 만들지 않는다.
    """
    from auto_trade.storage.effect_store import SqliteEffectStore

    if not Path(path).exists():
        return default, f"{missing}: {Path(path).name} 없음"
    try:
        reader = SqliteEffectStore(Path(path), initialize=False, read_only=True)
    except (sqlite3.Error, ValueError) as exc:
        return default, f"{missing} 열기 실패: {exc}"
    try:
        return run(reader), None
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        return default, f"{missing} 읽기 실패: {type(exc).__name__}: {exc}"
    finally:
        reader.close()


def _campaign_membership(campaigns: Sequence[Mapping[str, Any]]) -> tuple[dict, dict]:
    """캠페인 projection → ``parent_position_id → trade_campaign_id`` + 소유권 충돌.

    한 부모가 두 캠페인에 걸리면 어느 쪽으로 묶어도 그 캠페인의 현금이 틀어진다. 임의로 하나를
    고르지 않고 **충돌로 보고**한 뒤 그 부모는 포지션 등급으로 남긴다(추정 금지).
    """
    owners: dict[str, set] = {}
    for campaign in campaigns:
        campaign_id = str(campaign.get("trade_campaign_id") or "")
        for layer in campaign.get("layers") or ():
            parent = layer.get("parent_position_id")
            if campaign_id and parent:
                owners.setdefault(str(parent), set()).add(campaign_id)
    membership = {parent: next(iter(ids)) for parent, ids in owners.items() if len(ids) == 1}
    conflicts = {parent: sorted(ids) for parent, ids in owners.items() if len(ids) > 1}
    return membership, conflicts


def _campaign_layer_role(campaign: Mapping[str, Any]) -> str:
    """캠페인 한 건의 레이어 역할 라벨 — 여러 역할이 섞이면 합쳐 보여준다(하나만 고르지 않는다)."""
    roles = sorted(
        {
            str(layer.get("entry_role"))
            for layer in campaign.get("layers") or ()
            if layer.get("entry_role")
        }
    )
    return "+".join(roles) if roles else "single"


def _campaign_economics(
    campaign: Mapping[str, Any],
    fills_by_position: Mapping[str, Sequence[Any]],
    *,
    cutoff: datetime,
) -> tuple[Any, str | None]:
    """기존 학습층 reducer 를 **그대로** 불러 캠페인 현금·위험을 얻는다(새 R 식 금지).

    ``scripts/analysis/daily_self_review.py`` 가 쓰는 것과 같은 호출 형태다: 부모마다
    ``attribute_position`` 을 경제값 전용(``records=()``)으로 한 번 돌리고, 그 결과와 같은
    cutoff 의 projection·체결을 ``aggregate_trade_campaign_economics`` 에 넘긴다. 계약 위반
    (coverage 불일치·미래 영수증 등)은 ValueError 로 나오며, 그때는 값을 지어내지 않고
    **사유만** 돌려준다.
    """
    from auto_trade.research.learn.attribution import (
        aggregate_trade_campaign_economics,
        attribute_position,
    )

    parents = sorted(
        {
            str(layer["parent_position_id"])
            for layer in campaign.get("layers") or ()
            if layer.get("parent_position_id")
        }
    )
    try:
        attributions = tuple(
            attribute_position(
                position_id=parent, records=(), fills=tuple(fills_by_position.get(parent, ()))
            )
            for parent in parents
        )
        return (
            aggregate_trade_campaign_economics(
                attributions,
                campaign["layers"],
                campaign=campaign,
                fills=tuple(
                    fill for parent in parents for fill in fills_by_position.get(parent, ())
                ),
                as_of=cutoff,
            ),
            None,
        )
    except (ValueError, TypeError, KeyError, ArithmeticError, OverflowError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def load_episodes(
    *,
    learning_db: Path,
    runtime_db: Path,
    risk_db: Path,
    cutoff: datetime,
) -> dict:
    """원장 → 에피소드 목록(+미종결·결측 사실).

    **PIT (A2 검수 S0 #6).** 모든 원천은 가시 시각이 봉인됐고 cutoff 이하인 행만 본다 — 미봉인
    (``visible_at IS NULL``) 행과 cutoff 이후에 봉인된 행은 그 시점의 지식이 아니다. 체결은
    읽기 전용 effect store 가 그 규칙 + 경제값 revision 선택까지 소유하고, 복기는
    ``read_reviews_with_cash_capture`` 가 소유한다(둘 다 기존 API — 여기서 재구현하지 않는다).

    **등급 (A2 검수 S0 #5).** 캠페인 원장이 부모 관계를 증언하면 캠페인 1건 = 에피소드 1건이다.
    증언이 없으면 포지션 1건 = 에피소드 1건이고, 그 사실은 각 행의 ``grain`` 으로 나온다.
    """
    errors: dict[str, str] = {}

    def read_review_visibility(connection: sqlite3.Connection) -> dict:
        # ``read_reviews_with_cash_capture`` 가 돌려주지 않는 유일한 원장 사실이 행 자체의 가시
        # 시각이라, 같은 PIT 조건으로 한 번 더 읽어 ``knowledge_at`` 을 채운다(없는 값을
        # closed_at 으로 조용히 대체하지 않는다).
        return {
            str(row["position_id"]): row["visible_at"]
            for row in connection.execute(
                "SELECT position_id, visible_at FROM exit_reviews "
                "WHERE visible_at IS NOT NULL AND visible_at <= ?",
                (cutoff.isoformat(),),
            )
        }

    visible_at_by_position, error = _read(
        learning_db, "청산 복기 가시시각", read_review_visibility, {}
    )
    if error:
        errors["exit_reviews_visibility"] = error

    reviews: list[dict] = []
    if Path(learning_db).exists():
        from auto_trade.research.learn.exit_review import read_reviews_with_cash_capture

        try:
            reviews = [
                dict(payload)
                for payload in read_reviews_with_cash_capture(learning_db, as_of=cutoff)
            ]
        except Exception as exc:  # noqa: BLE001 — 원장 1건의 계약 위반이 표 전체를 지우지 않는다
            errors["exit_reviews"] = f"청산 복기 원장 읽기 실패: {type(exc).__name__}: {exc}"
    else:
        errors["exit_reviews"] = f"청산 복기 원장: {Path(learning_db).name} 없음"

    review_by_position = {str(payload["position_id"]): payload for payload in reviews}

    def read_runtime(reader: Any) -> tuple:
        return reader.read_shadow_fills(as_of=cutoff), reader.read_trade_campaigns(as_of=cutoff)

    (fills, campaigns), error = _read_store(
        runtime_db, "섀도우 체결·캠페인 원장", read_runtime, ((), ())
    )
    if error:
        errors["shadow_account_fills"] = error

    by_position: dict[str, list] = {}
    for record in fills:
        by_position.setdefault(str(record.position_id), []).append(record)

    membership, conflicts = _campaign_membership(campaigns)
    if conflicts:
        errors["trade_campaign_membership"] = (
            "물리 부모가 두 캠페인에 걸쳐 있음 — 포지션 등급으로 남김: "
            + ", ".join(f"{parent}({'/'.join(ids)})" for parent, ids in sorted(conflicts.items()))
        )

    def read_cash(connection: sqlite3.Connection) -> set:
        # 상한이 없으면 cutoff **이후**의 관측이 cutoff 시점 coverage 에 들어간다(A2 S0 #6).
        return {
            str(row["position_id"])
            for row in connection.execute(
                "SELECT DISTINCT position_id FROM position_cash_observations_v1 "
                "WHERE written_at >= ? AND written_at <= ? AND available_at <= ? "
                "AND visible_at IS NOT NULL AND visible_at <= ?",
                (
                    (cutoff - timedelta(hours=24)).timestamp(),
                    cutoff.timestamp(),
                    cutoff.timestamp(),
                    cutoff.timestamp(),
                ),
            )
        }

    cash_positions, error = _read(runtime_db, "현금경로 관측", read_cash, set())
    if error:
        errors["position_cash_observations_v1"] = error

    def read_policy(connection: sqlite3.Connection) -> dict:
        # ``risk_decisions`` 에는 ``visible_at`` 컬럼이 없다(실측 2026-09-13: PRAGMA/스키마 확인)
        # — 이 원장의 가시성 계약은 ``available_at`` 하나이므로 그것만 건다.
        return {
            str(row["position_id"]): str(row["policy_version"])
            for row in connection.execute(
                "SELECT position_id, policy_version, evaluated_at FROM risk_decisions "
                "WHERE lane = 'entry' AND verdict = 'allowed' AND policy_version IS NOT NULL "
                "AND position_id IS NOT NULL AND evaluated_at <= ? AND available_at <= ? "
                "ORDER BY evaluated_at ASC",
                (cutoff.timestamp(), cutoff.timestamp()),
            )
        }

    policy_version, error = _read(risk_db, "리스크 판정 원장", read_policy, {})
    if error:
        errors["risk_decisions"] = error

    try:
        families = _family_by_strategy()
    except Exception as exc:  # noqa: BLE001 — 레지스트리 실패는 사유로 남기고 표는 그린다
        families = {}
        errors["weapon_registry"] = f"{type(exc).__name__}: {exc}"

    def labels(payload: Mapping[str, Any]) -> dict:
        strategy_id = payload.get("cell_strategy_id")
        return {
            "family": families.get(str(strategy_id)) if strategy_id else None,
            "policy_version": policy_version.get(str(payload["position_id"])),
        }

    episodes: list[dict] = []
    open_episodes: list[dict] = []
    claimed: set[str] = set()

    for campaign in campaigns:
        campaign_id = str(campaign.get("trade_campaign_id") or "")
        parents = sorted(
            {
                str(layer.get("parent_position_id") or "")
                for layer in campaign.get("layers") or ()
                if layer.get("parent_position_id")
                and membership.get(str(layer["parent_position_id"])) == campaign_id
            }
        )
        if not parents:
            continue
        claimed.update(parents)
        member_fills = [record for parent in parents for record in by_position.get(parent, [])]
        funded = [parent for parent in parents if by_position.get(parent)]
        member_reviews = [
            review_by_position[parent] for parent in parents if parent in review_by_position
        ]
        attribution, reason = _campaign_economics(campaign, by_position, cutoff=cutoff)
        # ``pending_order_ids`` 는 주문 coverage 가 **완전할 때만** 튜플이고(불완전하면 None),
        # 비어 있지 않다는 것은 "아직 체결될 수 있는 주문이 원장에 남아 있다"는 증언이다.
        pending_orders = campaign.get("pending_order_ids")
        pending_orders = list(pending_orders) if pending_orders else []
        unreviewed = [parent for parent in funded if parent not in review_by_position]
        if not funded:
            open_reason = "체결된 부모가 없음 — 캠페인이 아직 시작되지 않았습니다"
        elif unreviewed:
            # 일부 부모만 복기된 캠페인은 **아직 끝나지 않았다** — 종결 통계에 넣으면 우측 절단
            # 표본을 완결 결과로 세게 된다.
            open_reason = (
                f"복기 전 부모 {len(unreviewed)}/{len(funded)}건 — 아직 끝나지 않았습니다"
            )
        elif pending_orders:
            # A3 검수 S1 #1: 체결된 부모의 복기만 보면, 미체결 진입 주문이 남은 부모는 애초에
            # ``funded`` 에 없어 종결 검사를 통과한다 — 귀속 reducer 는 같은 원장으로
            # ``sample_count=0 · reasons=('orders_pending',)`` 를 내는데 화면만 "종결 1건·승률
            # 100%" 가 된다. 아직 현금이 더 들어올 수 있는 캠페인은 결과가 아니다.
            open_reason = (
                "미체결 주문 " + ", ".join(pending_orders) + " 이 남아 있음 — "
                "아직 체결될 수 있습니다"
            )
        elif attribution is not None and attribution.state != "closed":
            open_reason = f"귀속 reducer 판정 state={attribution.state} — 물리 종결 미확정"
        else:
            open_reason = None
        if open_reason is not None:
            open_episodes.append(
                {
                    "position_id": campaign_id,
                    "grain": CAMPAIGN_GRAIN,
                    "campaign_id": campaign_id,
                    "position_ids": parents,
                    "symbol": _label(campaign.get("symbol")),
                    "side": UNLABELLED,
                    "opened_at": min(
                        (record.observed_at.isoformat() for record in member_fills),
                        default=None,
                    ),
                    "fill_count": len(member_fills),
                    "has_cash_path": any(parent in cash_positions for parent in parents),
                    "open_reason": open_reason,
                    "pending_order_ids": pending_orders,
                    "campaign_sample_count": (
                        None if attribution is None else attribution.sample_count
                    ),
                }
            )
            continue
        representative = max(
            member_reviews,
            key=lambda payload: (
                _parse_time(payload.get("closed_at")) or datetime.min.replace(tzinfo=timezone.utc),
                str(payload["position_id"]),
            ),
        )
        # 캠페인 범위 = 가장 이른 개시 → 가장 늦은 종결(A3 #9). 복기에 시각이 없으면 체결 관측
        # 시각으로만 보완한다 — 없는 시각을 대표 부모의 것으로 대체하지 않는다.
        opens = [
            moment
            for moment in (_parse_time(item.get("opened_at")) for item in member_reviews)
            if moment is not None
        ]
        closes = [
            moment
            for moment in (_parse_time(item.get("closed_at")) for item in member_reviews)
            if moment is not None
        ]
        fill_times = [record.observed_at for record in member_fills]
        campaign_span = (
            min(opens) if opens else (min(fill_times) if fill_times else None),
            max(closes) if closes else (max(fill_times) if fill_times else None),
        )
        rows = [_fill_row(record) for record in member_fills]
        if (
            attribution is not None
            and attribution.net_cash is not None
            and attribution.allocated_initial_risk_cash is not None
        ):
            economics = {
                "net_cash": round(float(attribution.net_cash), 8),
                "fee_cash": (
                    None
                    if attribution.paid_fee_cash is None
                    else round(float(attribution.paid_fee_cash), 8)
                ),
                "funding_cash": (
                    None
                    if attribution.signed_funding_cash is None
                    else round(float(attribution.signed_funding_cash), 8)
                ),
                "risk_cash": round(float(attribution.allocated_initial_risk_cash), 8),
                "economics_source": "campaign_attribution",
                "economics_reason": None,
                "campaign_coverage": attribution.coverage,
                "campaign_state": attribution.state,
                "campaign_pending_orders": pending_orders,
                "campaign_sample_count": attribution.sample_count,
            }
            net_r = attribution.closed_slice_net_r
        else:
            # 물리 체결 합산으로 내려가되 **등급은 캠페인**이다 — 여기서 포지션 등급으로 되돌리면
            # 바로 그 S0(부모 분할이 표본 수를 늘림)이 되살아난다.
            rollup = _fill_rollup(rows)
            economics = {
                "economics_source": "fill_rollup",
                "economics_reason": reason or "캠페인 귀속 현금·위험 미확정 — 물리 체결 합산",
                "campaign_coverage": None if attribution is None else attribution.coverage,
                "campaign_state": None if attribution is None else attribution.state,
                "campaign_pending_orders": pending_orders,
                "campaign_sample_count": (
                    None if attribution is None else attribution.sample_count
                ),
            }
            # 원장과 같은 식: Σ(청산 net_pnl) / Σ(청산 initial_risk_cash). 진입 체결의 net_pnl 은
            # 언제나 NULL 이라(실측 effect_store: 종결 분기에서만 기록) 롤업의 ``net_cash`` 가 곧
            # 청산 합이고 ``risk_cash`` 가 곧 그 분모다 — 새 식이 아니다.
            net_r = (
                None
                if rollup["net_cash"] is None
                else _ratio(rollup["net_cash"], rollup["risk_cash"])
            )
        single = len(member_reviews) == 1
        episodes.append(
            build_episode(
                representative,
                position_id=campaign_id,
                fills=rows,
                layer_role=_campaign_layer_role(campaign),
                scenario_kind=None,
                knowledge_at=max(
                    (visible_at_by_position.get(parent) or "" for parent in parents), default=""
                )
                or None,
                grain=CAMPAIGN_GRAIN,
                campaign_id=campaign_id,
                position_ids=parents,
                economics=economics,
                net_r=net_r,
                capture=None if single else _capture_not_defined(len(member_reviews)),
                excursion=None if single else _excursion_not_defined(),
                span=campaign_span,
                **labels(representative),
            )
        )

    for position_id, payload in sorted(review_by_position.items()):
        if position_id in claimed:
            continue
        episodes.append(
            build_episode(
                payload,
                position_id=position_id,
                fills=[_fill_row(record) for record in by_position.get(position_id, [])],
                # 캠페인 원장이 이 부모를 증언하지 않았다 = 단일 레그.
                layer_role="single",
                scenario_kind=None,
                knowledge_at=visible_at_by_position.get(position_id),
                grain=POSITION_GRAIN,
                campaign_id=None,
                **labels(payload),
            )
        )

    for position_id in sorted(set(by_position) - claimed - set(review_by_position)):
        open_episodes.append(
            {
                "position_id": position_id,
                "grain": POSITION_GRAIN,
                "campaign_id": None,
                "position_ids": [position_id],
                "symbol": UNLABELLED,
                "side": UNLABELLED,
                "opened_at": min(
                    (record.observed_at.isoformat() for record in by_position[position_id]),
                    default=None,
                ),
                "fill_count": len(by_position[position_id]),
                "has_cash_path": position_id in cash_positions,
                "open_reason": "청산 복기 없음 — 아직 종결 판정이 나오지 않았습니다",
                "pending_order_ids": [],
                "campaign_sample_count": None,
            }
        )

    open_episodes.sort(key=lambda row: str(row["position_id"]))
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
