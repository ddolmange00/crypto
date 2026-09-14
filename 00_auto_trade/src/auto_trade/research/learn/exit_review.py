"""Durable post-hoc exit-review plane (M9-c LIVE wiring) — the bot's own trade self-critique.

대표님 요구: "매매 복기 — 잘 한 매매인지 아쉬운 부분 보완할 부분 잘한부분 섬세하게." This module makes
the bot judge every CLOSED shadow position for itself: for each fully-closed position it joins what 08
manage decided (the durable :class:`~auto_trade.position.journal.ManageDecisionRecord` stream) with what
the account realized (the effect store's :class:`~auto_trade.storage.effect_store.ShadowFillRecord`
fills) and the price CONTINUATION after the exit, via the pure M9-c core
(:func:`auto_trade.research.learn.attribution.attribute_position`), into ONE immutable exit-regret VERDICT and
persists it durably. Before this slice that core existed but was called by NOTHING in the runtime
(offline-replay only); this is its live producer.

VERDICT (봇 판독, not a re-judgment): the coarse operator label is a FIXED lookup off the M9-c
:class:`~auto_trade.research.learn.attribution.RegretKind` — CAPTURED / CORRECT_INVALIDATION → ``good`` (잘함),
MISSED_RUNNER / PREMATURE_STOP → ``regret`` (아쉬움), UNEVALUABLE → ``unevaluable`` (판정 불가). A
consumer (dashboard / 복기) QUOTES ``verdict`` + ``regret_kind`` + the arithmetic (``realized_net_r``,
``markout_final_r``); it never re-derives them (feedback_dashboard_mirror_of_bot).

LOOKAHEAD RED LINE (S0 — the learning-loop invariant). The markout deliberately reads marks AFTER the
exit; that is safe ONLY because this whole plane is MEASUREMENT, never a decision input:

  * The verdict is derived from :func:`attribute_position` (post-hoc markout of post-exit candles) and
    written to a DEDICATED ``exit_reviews`` table that NOTHING in the observe/scenario/strategy/entry/
    manage decision plane reads — an AST arch test (``tests/auto_trade/research/learn/test_attribution_isolation``)
    forbids the decision plane from importing this module OR the attribution core.
  * The post-exit price series is filtered to marks STRICTLY after the close instant
    (``observed_at > closed_at``) AND at-or-before the review clock (``observed_at <= now``) — a
    point-in-time upper bound, so a review can never read a mark stamped after it ran.
  * A verdict is computed ONCE per position (the ``_reviewed_ids`` gate skips any already-persisted
    position) and is IMMUTABLE thereafter; a divergent re-write raises :class:`ExitReviewConflict`
    (append-only correction-chain discipline, mirroring the decision journal / event ledger).

Fail-soft: the review is subordinate to trading. It runs on a slow non-critical loop, each position's
attribution is isolated (a bad row is logged and skipped, never crashes the batch), and the store lives
on the DEDICATED ``learning.sqlite3`` file (never the effect store's execution write lock). A review
failure can never block or delay the protection of an open position.

MARKOUT DATA (라이브 확보 = 관측 캔들 누적). Exit-regret needs price AFTER the exit, so it cannot be
judged at the close instant — it matures as the bot keeps observing. The only durable per-symbol price
series the bot records is the observation-snapshot plane's marks (~scan cadence). A position is
reviewed once EITHER a full markout horizon of post-exit marks has accumulated OR a wait deadline has
elapsed (the backstop for a sparsely-observed / stale symbol, so a position is not re-scanned forever);
whatever marks exist at that point are the honest markout (fewer → shorter horizon; none → an honest
UNEVALUABLE verdict, still recorded so the position is marked reviewed).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Protocol, Sequence, Tuple

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    install_capture_receipt_schema,
    record_capture_receipt,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.research.learn.counterfactual import (
    CounterfactualOutcomeV1,
    CounterfactualStatus,
    SqliteCounterfactualOutcomeStore,
    source_id_digest,
)
from auto_trade.research.learn.attribution import (
    DEFAULT_MARKOUT_HORIZON_BARS,
    DEFAULT_REGRET_THRESHOLD_R,
    RegretKind,
    aggregate_realized_economics,
    attribute_position,
    derive_cash_capture,
    CashCapture,
    CASH_CAPTURE_KEYS,
    cash_capture_payload,
    derive_cash_path_capture,
    validate_cash_capture_v2,
)
from auto_trade.storage.effect_store import cash_path_digest
from auto_trade.research.learn.events import build_event
from auto_trade.research.learn.excursion_stats import (
    MARK_PATH_BASIS,
    ExcursionMeasures,
    PositionExcursion,
    SqlitePositionExcursionStore,
    derive_excursion,
    derive_mark_path_excursion,
)
from auto_trade.position.charter import kappa_scale_for
from auto_trade.position.journal import ManageDecisionRecord, decision_record_digest
from auto_trade.position.kill_counterfactual import (
    DISPOSITION_FLATTENED,
    DISPOSITION_OBSERVED,
)
import auto_trade.research.learn.attribution as _attribution_module
import auto_trade.research.learn.excursion_stats as _excursion_module
import auto_trade.research.learn.counterfactual as _counterfactual_module
import auto_trade.position.kill_counterfactual as _kill_counterfactual_module
import auto_trade.position.journal as _manage_journal_module
import auto_trade.execution.shadow as _shadow_fill_module
from auto_trade.market_data.models import CandleBar
from auto_trade.setup.edge import CellKey


def _review_code_digest() -> str:
    """Content identity of the code that turns frozen sources into an exit verdict."""
    paths = (
        Path(__file__),
        Path(_attribution_module.__file__),
        Path(_excursion_module.__file__),
        Path(_manage_journal_module.__file__),
    )
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda item: str(item)):
        digest.update(str(path.name).encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


_REVIEW_CODE_DIGEST = _review_code_digest()


def _counterfactual_code_digest() -> str:
    digest = hashlib.sha256()
    paths = (
            Path(__file__),
            Path(_counterfactual_module.__file__),
            Path(_kill_counterfactual_module.__file__),
        Path(_shadow_fill_module.__file__),
    )
    for path in sorted(paths, key=lambda item: str(item)):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


_COUNTERFACTUAL_CODE_DIGEST = _counterfactual_code_digest()


def read_reviews_with_cash_capture(
    path: str | Path, *, as_of: datetime, limit: Optional[int] = None,
) -> Tuple[dict, ...]:
    """Read-only consumer API: immutable verdict plus latest visible capture supplement.

    No constructor, migrations, visibility sealing, or historical UPDATE. Only capture fields
    are superseded. A historical mixed-R ratio is exposed as legacy_ratio, never recomputed.
    Older schemas without both review/visibility timestamps attest no visible rows. The table's
    position_id is authoritative for the returned join key; stored payloads remain unchanged.
    """
    if as_of.tzinfo is None or (limit is not None and (type(limit) is not int or limit < 1)):
        raise ValueError("invalid review cutoff/limit")
    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN")
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "exit_reviews" not in tables:
            return ()
        columns = {r["name"] for r in connection.execute("PRAGMA table_info(exit_reviews)")}
        if not {"reviewed_at", "visible_at"}.issubset(columns):
            return ()
        rows = connection.execute("SELECT rowid AS ordinal, * FROM exit_reviews").fetchall()
        supplements = (
            connection.execute(
                "SELECT rowid AS ordinal, * FROM cash_capture_supplements_v2 "
                "WHERE recorded_at <= ? AND visible_at <= ? ORDER BY recorded_at, rowid",
                (as_of.timestamp(), as_of.timestamp()),
            ).fetchall() if "cash_capture_supplements_v2" in tables else ()
        )
        connection.execute("COMMIT")
    finally:
        connection.close()
    latest = {}
    for row in supplements:
        payload = json.loads(row["payload_json"])
        validate_cash_capture_v2(payload)
        if cash_path_digest([row["position_id"], payload, row["code_digest"]]) != row["revision_id"]:
            raise ExitReviewConflict("cash supplement source digest mismatch")
        latest[row["position_id"]] = (row, payload)
    eligible = [
        row for row in rows if row["reviewed_at"] is not None and row["visible_at"] is not None
        and datetime.fromisoformat(row["reviewed_at"]) <= as_of
        and datetime.fromisoformat(row["visible_at"]) <= as_of
    ]
    eligible.sort(key=lambda row: (datetime.fromisoformat(row["reviewed_at"]), row["ordinal"]),
                  reverse=True)
    output = []
    for row in eligible[:limit]:
        payload = json.loads(row["payload_json"])
        if payload.get("capture_metric_version") == "cash_capture.v1":
            _record_from_row(row)  # retain the exact v1 strict-null/terminal evidence contract
        if payload.get("capture_metric_version") is None and payload.get("capture_ratio") is not None:
            payload["legacy_ratio"] = payload["capture_ratio"]
            payload["capture_ratio"] = None
        if row["position_id"] in latest:
            supplement, fields = latest[row["position_id"]]
            payload.update(fields)
            payload["capture_supplement_id"] = supplement["revision_id"]
            payload["capture_supplement_available_at"] = datetime.fromtimestamp(
                supplement["visible_at"], timezone.utc,
            ).isoformat()
        if payload.get("capture_metric_version") == "cash_capture.v2":
            validate_cash_capture_v2(payload)
        payload["position_id"] = row["position_id"]
        output.append(payload)
    return tuple(output)

logger = logging.getLogger(__name__)

# Subordinate-plane connect timeout (mirrors decision_journal / event_ledger): the exit-review write
# is never on a trading tick's critical path, so it fails soft in ~1s under any residual contention.
_CONNECT_TIMEOUT_SECONDS = 1.0

# The exit fills that realize a position (its close), and the entry fills that fund it. Public
# OrderAction values — the SAME partition the attribution core / calibration store use.
_EXIT_ACTIONS = (OrderAction.REDUCE, OrderAction.PROTECT)

# Wait-deadline backstop (seconds): a closed position is reviewed as soon as a FULL markout horizon of
# post-exit marks accrues; if the symbol is observed too sparsely for that (or observation stalled),
# it is reviewed anyway once this long has passed since the close, taking whatever marks exist (honest
# short/absent markout).
#
# 2026-07-22 — 30분 → 2시간 (대표님: "스윙이면 몇분 더 들고있었을때 최대수익 ... 팔고나서 몇분
# 찔금 관찰하고 복기하는게 매매 복기냐"). At the ~30s mark cadence the OLD pairing (6-mark horizon,
# 30 min deadline) matured on horizon accrual after roughly THREE MINUTES, so every verdict — including
# those on positions the bot itself labelled 스윙 — was decided on a few minutes of tape. A swing thesis
# resolves over hours; three minutes cannot distinguish "the cut was right" from "it had not moved yet".
# Paired with ``DEFAULT_MARKOUT_HORIZON_BARS`` = 240 (~2h at the same cadence) so the two dials agree on
# the SAME intended window and neither silently truncates the other. This is a deliberate judgment about
# how long a thesis needs to play out, not a measured constant — it is a forward-tuning target, and the
# cost is that a verdict now appears ~2h after the close instead of ~3 min.
DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS = 7200.0

# The degenerate post-exit candle's span. A mark is an instantaneous price point, but the pure markout
# core takes ``CandleBar`` (which requires ``close_time > open_time``); one microsecond is the minimal
# valid span. ``compute_markout`` reads ONLY ``open_time`` (for the ``> closed_at`` filter and order)
# and ``close`` (the price) — every other OHLC field is set to the mark, so the wrapper is a faithful
# carrier of the observed mark, never a fabricated candle shape.
_MARK_CANDLE_SPAN = timedelta(microseconds=1)


# Fixed coarse operator verdict per exit-regret bucket (봇 판독 lookup — NOT a re-judgment).
_VERDICT_BY_REGRET = {
    RegretKind.CAPTURED: "good",  # winner, little more was available → 잘한 매매
    RegretKind.CORRECT_INVALIDATION: "good",  # loss cut, price kept going against → 옳은 손절
    RegretKind.MISSED_RUNNER: "regret",  # winner, a lot more was available → 아쉬움(일찍 나옴)
    RegretKind.PREMATURE_STOP: "regret",  # loss cut, price then recovered → 아쉬움(성급한 손절)
    # 손실 청산인데 청산 후 움직임이 노이즈 수준 → 손절이 옳았다는 증거가 없다. "good" 이 아니라
    # 별도 등급이다(2026-07-22): 이전에는 이것도 "잘한 매매" 로 나가서, 청산 후 -0.03R 움직인
    # 매매가 "옳은 손절" 로 칭찬받았다. 증거 없는 칭찬은 학습을 오염시킨다.
    RegretKind.INDECISIVE: "inconclusive",  # 손절 정당성 미입증 → 판정 보류(노이즈)
    RegretKind.UNEVALUABLE: "unevaluable",  # markout / net-R absent → 판정 불가
}


def verdict_for(regret_kind: RegretKind) -> str:
    """The coarse operator label (good / regret / unevaluable) for an exit-regret bucket."""
    return _VERDICT_BY_REGRET[regret_kind]


def capture_ratio(
    realized_net_r: Optional[float], peak_favorable_r: Optional[float]
) -> Optional[float]:
    """Legacy scalar division, retained solely for historical research reproducibility.

    These arguments do NOT prove comparable R bases or path coverage. The exit-review producer
    uses ``derive_cash_capture`` instead. This helper must not label a ratio as cash captured or
    regenerate missing historical values. Negative historical outputs remain unclamped.
    """
    if realized_net_r is None or peak_favorable_r is None:
        return None
    if not math.isfinite(realized_net_r) or not math.isfinite(peak_favorable_r):
        return None
    if peak_favorable_r <= 0.0:
        return None
    return realized_net_r / peak_favorable_r


def marks_to_post_exit_candles(
    marks: Sequence[Tuple[datetime, float]]
) -> Tuple[CandleBar, ...]:
    """Wrap observed ``(observed_at, mark_price)`` marks as post-exit candles for the markout core.

    Each mark becomes a degenerate ``CandleBar`` whose ``close`` IS the observed mark and whose
    ``open_time`` IS the observation instant — the only two fields :func:`compute_markout` reads. The
    OHLC are all set to the mark (a flat one-tick bar) so the ``CandleBar`` invariants hold; a
    non-finite / non-positive mark is skipped (it cannot be a price). This is a faithful carrier of the
    bot's observed mark, never a re-derived candle.
    """
    candles: List[CandleBar] = []
    for observed_at, mark_price in marks:
        if not math.isfinite(mark_price) or mark_price <= 0:
            continue
        candles.append(
            CandleBar(
                open_time=observed_at,
                close_time=observed_at + _MARK_CANDLE_SPAN,
                open=mark_price,
                high=mark_price,
                low=mark_price,
                close=mark_price,
                volume=0.0,
            )
        )
    return tuple(candles)


def _entry_per_unit_risk(fills: Sequence[ShadowFillRecord]) -> Optional[float]:
    """1R in PRICE for this position: the ORIGINAL entry's ``initial_risk_cash / quantity``.

    This is the denominator ``app/manage_execution._favorable_r`` pins for the position's whole
    life — an ADD deliberately does NOT re-base it (re-basing would reset a proven runner's R). ADD
    fills are therefore excluded here, and the mark-path excursion lands in the SAME EntryR unit the
    decision-sampled series is already in. ``None`` when no ENTRY fill carries a usable risk.
    """
    entries = tuple(fill for fill in fills if fill.action is OrderAction.ENTRY)
    if not entries:
        return None
    quantity = math.fsum(float(fill.quantity) for fill in entries)
    risk_cash = math.fsum(float(fill.initial_risk_cash) for fill in entries)
    if not math.isfinite(quantity) or quantity <= 0.0:
        return None
    if not math.isfinite(risk_cash) or risk_cash <= 0.0:
        return None
    return risk_cash / quantity


def _average_entry_schedule(
    fills: Sequence[ShadowFillRecord],
) -> Tuple[Tuple[datetime, float], ...]:
    """The running average entry price and the instant each value took effect.

    One entry per quantity-INCREASING fill (ENTRY/ADD) — that is where the reference price of
    ``favorable_r`` moves. A REDUCE does not move the basis, but it is NOT inert: it lowers the
    REMAINING QUANTITY the next ADD is blended against. Folding entries alone left the reduced
    quantity in the denominator, so a partial exit followed by an ADD reconstructed an average
    entry that never existed (astra A2 #3, S0: ``ENTRY 2@100 -> REDUCE 1 -> ADD 1@130`` is 115,
    not 110 — and at a mark of 115 the 110 basis fabricates +0.5R of favorable excursion on a flat
    position, inflating MFE by exactly the basis error).

    The accounting is the ledger's, not a second one: ``infra/trade_campaign_ledger``'s physical
    average-cost walk over a parent's fills (the ``remaining_accounting_cost_cash`` semantics =
    remaining quantity * this basis) folds an increase as ``(qty * basis + amount * price) /
    (qty + amount)`` and subtracts quantity on a decrease while leaving ``basis`` untouched. Both
    exit actions decrease exposure (REDUCE and the protective PROTECT close).

    Remaining quantity FLOORS at zero. The ledger clamps the same quantity where it is consumed
    (``max(0.0, open_qty)``); an over-exit is an inconsistent lifecycle, and without the floor here
    the next ADD would divide by a negative denominator instead. Malformed fills (non-finite or
    non-positive quantity, and for increases also price) are skipped rather than folded into an
    average they would corrupt.
    """
    schedule: List[Tuple[datetime, float]] = []
    quantity = 0.0
    basis = 0.0
    for fill in sorted(
        (
            f
            for f in fills
            if f.action
            in (OrderAction.ENTRY, OrderAction.ADD, OrderAction.REDUCE, OrderAction.PROTECT)
        ),
        key=lambda f: (f.observed_at, f.event_id),
    ):
        size = float(fill.quantity)
        if not math.isfinite(size) or size <= 0.0:
            continue
        if fill.action in (OrderAction.REDUCE, OrderAction.PROTECT):
            quantity = max(0.0, quantity - size)
            continue
        price = float(fill.price)
        if not math.isfinite(price) or price <= 0.0:
            continue
        basis = (quantity * basis + size * price) / (quantity + size)
        quantity += size
        schedule.append((fill.observed_at, basis))
    return tuple(schedule)


def birth_cell_key(fills: Sequence[ShadowFillRecord]) -> Optional[CellKey]:
    """The position's BIRTH attribution cell from its ENTRY fills, or ``None`` (fail-soft).

    손익 귀속 사슬 (P2-D0-c). A verdict that does not say WHICH WEAPON owned the position cannot be
    acted on: the loss table is a list of exit reasons with no owner. The axes are read from the fills
    the review ALREADY holds — every :class:`~auto_trade.storage.effect_store.ShadowFillRecord` carries
    its order's ``strategy_id`` / ``regime`` / ``position_side`` / ``style``, joined by the store from
    the IMMUTABLE ``execution_order_facts`` row — so nothing here depends on the ``scenarios`` table,
    whose rows the Layer-0 dead-scenario reaper removes (measured 2026-07-26: 0 of 108 reviewed
    positions still had a scenario row, while 108 of 108 still had their entry order facts).

    Attribution is fixed by the **ENTRY** fills only, the same rule the calibration store's birth
    attribution applies: an 08 ADD is deliberately re-approved against the CURRENT market regime, so
    its own key may differ without the position changing owner. Later fills still count in the economic
    fold; they can never RELABEL the outcome. No exit-side or current-market fallback exists — that
    would be a lookahead into facts the open never had.

    ``None`` (never a guess) when there is no ENTRY fill, when any ENTRY fragment is missing an axis
    (a legacy / pre-CellKey entry), or when multi-fragment ENTRY fills disagree on the cell.
    """
    entries = tuple(fill for fill in fills if fill.action is OrderAction.ENTRY)
    if not entries:
        return None
    keys = set()
    for fill in entries:
        if (
            fill.strategy_id is None
            or fill.regime is None
            or fill.position_side is None
            or fill.style is None
        ):
            return None
        try:
            keys.add(
                CellKey(
                    strategy_id=fill.strategy_id,
                    regime=fill.regime,
                    side=fill.position_side,
                    style=fill.style,
                )
            )
        except ValueError:
            return None  # a blank axis is not a cell
    if len(keys) != 1:
        return None
    return next(iter(keys))


def _symbol_and_side_from_position_id(position_id: str) -> Optional[Tuple[str, str]]:
    """Peel the trailing ``:{symbol}:{position_side}`` a position_id ends with (or None if malformed).

    ``position_id = f"{scenario_id}:{leg_id}:{symbol}:{position_side}"`` (effect_store /
    manage_execution / exit_execution SSOT). ``scenario_id`` may itself contain colons, so the symbol
    and side are peeled from the RIGHT (``rsplit(":", 2)``); a symbol (BTCUSDT) and a side (long/short)
    never contain a colon, so this recovers them unambiguously. Returns None when the id has too few
    segments to carry both (a malformed id is skipped, never guessed).
    """
    parts = position_id.rsplit(":", 2)
    if len(parts) != 3 or not parts[1].strip() or not parts[2].strip():
        return None
    return parts[1].strip().upper(), parts[2].strip()


@dataclass(frozen=True)
class ExitReviewRecord:
    """One position's immutable exit-review verdict — the durable read contract for the 복기 consumer.

    Every field is a value the bot itself derived (mirror discipline): ``verdict`` / ``regret_kind``
    are the M9-c classification, ``realized_net_r`` / ``cost_r`` / ``markout_final_r`` are its
    arithmetic, ``terminal_*`` is the last elected manage intent. A consumer quotes these; it never
    re-judges. Optionals are ``None`` when honestly absent (never zero-filled).
    """

    position_id: str
    symbol: str
    side: str
    opened_at: Optional[datetime]
    closed_at: datetime
    reviewed_at: datetime
    holding_seconds: Optional[float]
    decision_count: int
    exit_channel: str
    realized_net_r: Optional[float]
    cost_r: Optional[float]
    markout_evaluable: bool
    markout_final_r: Optional[float]
    markout_horizon_bars: int
    regret_kind: str
    regret_threshold_r: float
    verdict: str
    reason: str
    terminal_situation: Optional[str]
    terminal_action: Optional[str]
    terminal_reason: Optional[str]
    # The post-exit PATH (2026-07-22) — what the 복기 카드 needs to answer 대표님's actual questions:
    # "몇 분 더 들고 있었으면 최대 얼마?" (peak + when) and "손절이 실제로 얼마를 피해줬나?" (trough).
    # ``span_seconds`` states how long the window really covered, so a short read can never again be
    # presented as a settled judgment. Defaulted so an older persisted payload still loads.
    markout_peak_r: Optional[float] = None
    markout_peak_offset_seconds: Optional[float] = None
    markout_trough_r: Optional[float] = None
    markout_trough_offset_seconds: Optional[float] = None
    markout_span_seconds: Optional[float] = None
    # 포획률 계측 (2026-07-26 — 대표님 "너무 익절을 빨리한다"의 상시 계기판).
    # ``peak_favorable_r`` = 보유 **중** 도달했던 최대 유리 이동(EntryR). markout_* 은 청산 *이후*
    # 경로라 "먹을 수 있었는데 뱉은 양"을 못 잰다 — 그 분모가 여기 있다.
    # Unversioned historical ratios divided BlendedR by EntryR: preserve their bytes, but never
    # pool them with versioned cash evidence. New rows explicitly carry availability and basis.
    peak_favorable_r: Optional[float] = None
    capture_ratio: Optional[float] = None
    capture_metric_version: Optional[str] = None
    capture_status: Optional[str] = None
    capture_basis: Optional[str] = None
    capture_coverage: Optional[str] = None
    capture_reason: Optional[str] = None
    capture_terminal_net_pnl: Optional[float] = None
    capture_peak_net_pnl: Optional[float] = None
    capture_path_basis: Optional[str] = None
    capture_knowledge_basis: Optional[str] = None
    capture_sample_count: Optional[int] = None
    capture_expected_sample_count: Optional[int] = None
    capture_max_gap_seconds: Optional[float] = None
    capture_source_digest: Optional[str] = None
    capture_quote_asset: Optional[str] = None
    # 보유-중 여정 계측 (M-A, 2026-09-05 — 대표님 "R 을 미리 정하지 말고 유동적으로"의 데이터 반쪽).
    # 셋 다 청산 *이전*, 봇이 그 순간 실제로 본 값(결정 저널 ``favorable_r`` / ``max_favorable_r``)
    # 에서만 접는다 — markout(청산 이후)은 여기 섞이지 않는다.
    #   ``mae_r``            = 진입가 대비 최대 불리 이동의 크기(>= 0)
    #   ``peak_giveback_r``  = 고점 대비 최대 반납. ``giveback_cap_r`` 이 판정하는 바로 그 양·단위다
    #                          (manage/lifecycle.py:79 와 동일한 ``peak - favorable_r``).
    #   ``time_to_peak_seconds`` = 진입 → MFE 최초 도달까지의 경과 초
    #   ``excursion_sample_count`` = 두 읽기를 모두 담은 결정 틱 수(극값이 측정된 밀도)
    # ``None`` = 정직한 결측(결정 기록 전무 / 두 읽기 결측). 0 으로 위장하지 않는다 — 결측을 값으로
    # 바꾸면 셀 분위수가 조용히 오염된다. 결측 시 키 자체가 payload 에서 빠져 구버전 row 와
    # byte-identical 하다.
    mae_r: Optional[float] = None
    peak_giveback_r: Optional[float] = None
    time_to_peak_seconds: Optional[float] = None
    excursion_sample_count: Optional[int] = None
    excursion_basis: Optional[str] = None
    excursion_coverage: Optional[str] = None
    excursion_max_gap_seconds: Optional[float] = None
    # 마크 경로 여정 계측 (U2-4, 2026-09-13) — 위 7개와 **같은 양을 다른 증거로** 잰 두 번째 계열이다.
    # 위 계열은 결정이 journal 된 순간들만 본다: 두 manage 틱 사이에 열렸다 닫힌 낙폭은 아예 존재한 적이
    # 없는 것이 된다(실제로 MAE 가 과소 보고된다). 이 계열은 포지션이 열려 있던 구간의 **관측 마크
    # 시계열**을 같은 EntryR 단위로 접어 그 사이를 메운다(``learn.excursion_stats.
    # derive_mark_path_excursion``). 둘은 **절대 한 분위수에 섞지 않는다** — 측정계가 다르다.
    #
    # ``mark_path_basis`` = ``mark_path_entry_r``(항상), ``mark_path_coverage`` = ``mark_sampled``
    # (절대 "complete" 가 아니다 — 이것도 표본 경로이지 시장의 진짜 극값이 아니다),
    # ``mark_path_max_gap_seconds`` = 보유구간 양 끝을 포함한 최대 미관측 구간.
    # ``None`` = 정직한 결측(마크 부재 / 리스크 분모 부재) → payload 에서 키 자체가 빠져 구버전 row 와
    # byte-identical 하다.
    mark_path_mfe_r: Optional[float] = None
    mark_path_mae_r: Optional[float] = None
    mark_path_peak_giveback_r: Optional[float] = None
    mark_path_time_to_peak_seconds: Optional[float] = None
    mark_path_sample_count: Optional[int] = None
    mark_path_basis: Optional[str] = None
    mark_path_coverage: Optional[str] = None
    mark_path_max_gap_seconds: Optional[float] = None
    # 손익 귀속 사슬 (P2-D0-c, 2026-07-26) — WHOSE trade this verdict judges. The four
    # :class:`~auto_trade.setup.edge.CellKey` axes of the position's BIRTH cell, flattened one
    # scalar per axis, read from the ENTRY fills at verdict time (:func:`birth_cell_key`).
    #
    # Before this the verdict named the exit REASON but not the WEAPON, and the ``scenarios`` join that
    # could recover it is reaped — so the loss table had no owner and no surgery target could be
    # identified (measured: 33 ``structural_invalidation`` closes produced 122% of the loss, 0 of them
    # attributable). ``None`` = honestly unresolvable (no/incomplete/conflicting ENTRY facts); the four
    # keys are then OMITTED from the payload entirely, so a pre-slice row stays byte-identical.
    cell_strategy_id: Optional[str] = None
    cell_regime: Optional[str] = None
    cell_side: Optional[str] = None
    cell_style: Optional[str] = None
    # P2-KX kill-exit join (2026-07-26) — "그때 킬로 청산한 것이 옳았나". When a kill demanded (or, in the
    # dormant seam, would have demanded) this position's exit while it was open, the 08 lane recorded a
    # COST-HONEST valuation of that flatten; these fields join it to what HOLDING actually produced
    # (``realized_net_r`` + the multi-horizon ``markout_*`` peak/trough this record already carries).
    #
    # ``kill_hold_minus_flatten_r`` > 0 = holding beat the kill exit (the kill would have cost us);
    # < 0 = the kill saved us. It is ``None`` unless the two sides are provably in the SAME R unit —
    # single ENTRY leg (no ADD re-based the risk), nothing already reduced before the kill instant, and
    # a flatten the visible depth could fully absorb. The entry-side fee is added back to the flatten
    # branch because ``realized_net_r`` carries it and the exit-side valuation does not; funding is
    # deliberately NOT normalized away (holding really does pay it). Absent = the axes are omitted from
    # the payload entirely, so a pre-slice row stays byte-identical.
    #
    # ``kill_policy_version`` is the DISPOSITION POLICY that priced the joined episode
    # (``AuthorityKillExitSource.policy_version`` — e.g. which prefixes flattened vs were only
    # observed). Without it a consumer pools evidence from before and after a promotion/demotion as if
    # one policy produced it, which is exactly what the provenance string was stamped for. ``None`` =
    # a legacy row whose event carried no policy (never fabricated).
    kill_epoch: Optional[int] = None
    kill_reason: Optional[str] = None
    kill_disposition: Optional[str] = None
    kill_policy_version: Optional[str] = None
    kill_observed_at: Optional[datetime] = None
    kill_episode_count: Optional[int] = None
    kill_flatten_net_r: Optional[float] = None
    kill_flatten_cost_r: Optional[float] = None
    kill_hold_minus_flatten_r: Optional[float] = None
    kill_source_event_id: Optional[str] = None
    kill_source_event_digest: Optional[str] = None
    kill_episode_source_refs: Tuple[Tuple[str, str, str, str, str, str], ...] = ()
    kill_episode_source_digest: Optional[str] = None
    # Exact source closure. New reviews bind to the precise facts they consumed; legacy rows keep
    # these sparse fields empty and are consequently readable but not promotion-grade.
    source_fill_event_ids: Tuple[str, ...] = ()
    source_fill_digest: Optional[str] = None
    source_fill_economics_refs: Tuple[Tuple[str, str, bool], ...] = ()
    source_fill_economics_digest: Optional[str] = None
    source_decision_ids: Tuple[str, ...] = ()
    source_decision_digest: Optional[str] = None
    source_decision_record_refs: Tuple[Tuple[str, str], ...] = ()
    source_decision_record_digest: Optional[str] = None
    source_mark_count: Optional[int] = None
    source_mark_digest: Optional[str] = None
    review_code_digest: Optional[str] = None
    review_config_digest: Optional[str] = None

    def __post_init__(self) -> None:
        if self.capture_metric_version == "cash_capture.v2":
            validate_cash_capture_v2({key: getattr(self, key) for key in CASH_CAPTURE_KEYS})
        elif self.capture_metric_version is not None:
            if (
                self.capture_metric_version != "cash_capture.v1"
                or self.capture_status != "unavailable"
                or self.capture_basis != "position_lifecycle_net_cash_quote"
                or self.capture_ratio is not None
            ):
                raise ValueError("cash_capture.v1 cannot claim an available path ratio")
            if self.capture_coverage == "terminal_only":
                if (self.capture_reason != "liquidatable_cash_path_not_recorded"
                        or isinstance(self.capture_terminal_net_pnl, bool)
                        or not isinstance(self.capture_terminal_net_pnl, (int, float))
                        or not math.isfinite(self.capture_terminal_net_pnl)):
                    raise ValueError("terminal_only capture requires verified finite terminal cash")
            elif self.capture_coverage != "unavailable" or (
                self.capture_terminal_net_pnl is not None or self.capture_reason not in {
                    "position_not_closed", "fill_identity_invalid", "fill_quantity_invalid",
                    "funding_incomplete", "terminal_cash_missing", "terminal_cash_does_not_reconcile",
                }
            ):
                raise ValueError("unavailable capture requires a failure reason and no terminal cash")
        elif any(getattr(self, key) is not None for key in _CAPTURE_KEYS):
            raise ValueError("cash capture evidence requires its metric version")
        fill_ids = tuple(str(value).strip() for value in self.source_fill_event_ids)
        decision_ids = tuple(str(value).strip() for value in self.source_decision_ids)
        if any(not value for value in (*fill_ids, *decision_ids)):
            raise ValueError("exit-review source ids must be non-empty")
        if len(fill_ids) != len(set(fill_ids)) or len(decision_ids) != len(set(decision_ids)):
            raise ValueError("exit-review source ids must be unique")
        object.__setattr__(self, "source_fill_event_ids", fill_ids)
        object.__setattr__(self, "source_decision_ids", decision_ids)
        fill_economics_refs = tuple(
            (str(event_id).strip(), str(digest).strip(), bool(complete))
            for event_id, digest, complete in self.source_fill_economics_refs
        )
        decision_record_refs = tuple(
            (str(decision_id).strip(), str(digest).strip())
            for decision_id, digest in self.source_decision_record_refs
        )
        if any(not event_id or not digest for event_id, digest, _ in fill_economics_refs):
            raise ValueError("source fill economics refs require non-empty ids and digests")
        if any(not decision_id or not digest for decision_id, digest in decision_record_refs):
            raise ValueError("source decision record refs require non-empty ids and digests")
        if fill_economics_refs and tuple(item[0] for item in fill_economics_refs) != fill_ids:
            raise ValueError("source fill economics refs must exactly follow fill ids")
        if decision_record_refs and tuple(item[0] for item in decision_record_refs) != decision_ids:
            raise ValueError("source decision record refs must exactly follow decision ids")
        object.__setattr__(self, "source_fill_economics_refs", fill_economics_refs)
        object.__setattr__(self, "source_decision_record_refs", decision_record_refs)
        if fill_ids and self.source_fill_digest is None:
            raise ValueError("source fill ids require a digest")
        if decision_ids and self.source_decision_digest is None:
            raise ValueError("source decision ids require a digest")
        if self.source_fill_digest is not None and self.source_fill_digest != _source_digest(fill_ids):
            raise ValueError("source_fill_digest does not bind source_fill_event_ids")
        if (
            self.source_decision_digest is not None
            and self.source_decision_digest != _source_digest(decision_ids)
        ):
            raise ValueError("source_decision_digest does not bind source_decision_ids")
        if fill_economics_refs and self.source_fill_economics_digest is None:
            raise ValueError("source fill economics refs require a digest")
        if (
            self.source_fill_economics_digest is not None
            and self.source_fill_economics_digest != _source_digest(fill_economics_refs)
        ):
            raise ValueError("source_fill_economics_digest does not bind exact fill economics")
        if decision_record_refs and self.source_decision_record_digest is None:
            raise ValueError("source decision record refs require a digest")
        if (
            self.source_decision_record_digest is not None
            and self.source_decision_record_digest != _source_digest(decision_record_refs)
        ):
            raise ValueError("source_decision_record_digest does not bind decision content")
        if (self.source_mark_count is None) != (self.source_mark_digest is None):
            raise ValueError("source mark count and digest must be present together")
        if self.source_mark_count is not None and self.source_mark_count < 0:
            raise ValueError("source_mark_count must be non-negative")
        source_planes_present = (
            self.source_fill_digest is not None,
            self.source_decision_digest is not None,
            self.source_mark_digest is not None,
        )
        if any(source_planes_present) and not all(source_planes_present):
            raise ValueError(
                "exit-review v2 source closure requires fill, decision, and mark provenance"
            )
        kill_refs = tuple(
            tuple(str(value).strip() for value in item)
            for item in self.kill_episode_source_refs
        )
        if any(len(item) != 6 or any(not value for value in item) for item in kill_refs):
            raise ValueError("kill episode source refs require six non-empty provenance fields")
        if len(kill_refs) != len(set(kill_refs)):
            raise ValueError("kill episode source refs must be unique")
        object.__setattr__(self, "kill_episode_source_refs", kill_refs)
        if (bool(kill_refs)) != (self.kill_episode_source_digest is not None):
            raise ValueError("kill episode source refs and digest must be present together")
        if (
            self.kill_episode_source_digest is not None
            and self.kill_episode_source_digest != _source_digest(kill_refs)
        ):
            raise ValueError("kill_episode_source_digest does not bind the full episode set")
        if (self.review_code_digest is None) != (self.review_config_digest is None):
            raise ValueError("review code and config digests must be present together")


class ExitReviewConflict(RuntimeError):
    """A different verdict payload was presented for an already-reviewed ``position_id``.

    The verdict is computed ONCE at markout maturity and is immutable; a divergent re-write means a
    recompute produced a different measurement (e.g. more post-exit marks accrued after the row was
    already final). The append-only plane fails closed rather than silently overwrite a committed
    verdict — the ``_reviewed_ids`` gate normally prevents any recompute, so this is a defensive guard.
    """


class KillEpisodeReadError(RuntimeError):
    """A configured kill evidence namespace could not be read completely and exactly."""


@dataclass(frozen=True)
class KillEpisode:
    """One durable kill-exit valuation for a position (P2-KX 09 side of the join).

    Parsed from the 08 evidence event the manage tick appended when a kill demanded (or would have
    demanded) this position's exit. ``disposition`` distinguishes a REAL flatten's cost
    (``flattened``) from a dormant counterfactual (``observed``); the R fields are the cost-honest
    valuation (:mod:`auto_trade.position.kill_counterfactual`) and are ``None`` when the book was
    unavailable at the kill instant (the mark-only degradation — never zero-filled).

    ``policy_version`` is the event's own disposition-policy stamp (which prefixes flattened vs were
    observed when this episode was priced). It is PRESERVED here rather than dropped so a verdict can
    never silently pool pre- and post-promotion evidence; ``None`` on a legacy event that carried none.
    """

    position_id: str
    kill_epoch: Optional[int]
    reason: str
    disposition: str
    observed_at: datetime
    flatten_net_r: Optional[float]
    mark_only_net_r: Optional[float]
    cost_r: Optional[float]
    complete: bool
    source_kind: str = "legacy_unknown"
    source_event_available_at: Optional[datetime] = None
    policy_version: Optional[str] = None
    source_event_id: Optional[str] = None
    source_event_digest: Optional[str] = None
    fill_model: Optional[str] = None
    book_frame_id: Optional[str] = None
    book_digest: Optional[str] = None
    book_as_of: Optional[datetime] = None
    top_of_book_price: Optional[float] = None
    taker_fee_rate: Optional[float] = None
    latency_adverse_move_bps: Optional[float] = None
    book_impact_bps: Optional[float] = None
    reference_mark: Optional[float] = None
    executable_price: Optional[float] = None
    filled_quantity: Optional[float] = None
    slippage_bps: Optional[float] = None
    fee_quote: Optional[float] = None
    gross_pnl_quote: Optional[float] = None
    net_pnl_quote: Optional[float] = None
    incremental_gross_pnl_quote: Optional[float] = None
    incremental_net_pnl_quote: Optional[float] = None
    incremental_net_r: Optional[float] = None
    execution_cost_r: Optional[float] = None
    risk_cash_basis: Optional[float] = None


class KillEpisodeReader(Protocol):
    def kill_episodes(self, *, as_of: datetime) -> Sequence[KillEpisode]: ...


class LedgerKillEpisodeReader:
    """Reads the 08 kill-exit valuation events out of the durable evidence ledger.

    Uses the ledger's INDEXED source_sequence-prefix read, so the join never deserializes the whole
    ledger. PIT: only events whose ``available_at <= as_of`` are returned (a kill episode is not
    joinable before its own knowledge was durable). Fail-soft: a malformed/legacy payload is skipped
    rather than aborting a review batch.

    KNOWN LIMIT (S3, accepted 2026-07-27 — stated so no consumer over-trusts it): this reader does NOT
    collapse the ledger's append-only CORRECTION CHAIN. If a kill-exit event were ever superseded by a
    correction event, both would be returned and the join would treat them as two episodes. It is
    latent, not live: no writer in this lane emits corrections today (the 08 lane appends once per
    (reason, position, epoch) and swallows the conflict on replay), so the chain is always length 1.
    Wiring a correction writer REQUIRES teaching this reader to collapse the chain first.
    """

    #: (source_sequence namespace, ledger source) of both kill-exit evidence lanes.
    _NAMESPACES = (
        "kill_exit_flatten_estimate:",
        "kill_exit_would_flatten:",
    )
    _SOURCE = "manage"

    def __init__(self, ledger) -> None:
        self._ledger = ledger

    def kill_episodes(self, *, as_of: datetime) -> Tuple[KillEpisode, ...]:
        _aware(as_of, "as_of")
        episodes: List[KillEpisode] = []
        for namespace in self._NAMESPACES:
            try:
                events = self._ledger.events_by_source_prefix(self._SOURCE, namespace)
            except Exception as exc:  # noqa: BLE001 - immutable review must defer on partial input
                raise KillEpisodeReadError(
                    f"kill-episode namespace read failed: {namespace}"
                ) from exc
            for event in events:
                if event.available_at > as_of:
                    continue
                if event.position_id is None:
                    raise KillEpisodeReadError(
                        f"kill-episode event lacks position identity: {event.event_id}"
                    )
                payload = event.payload
                reason = payload.get("reason")
                if not isinstance(reason, str) or not reason:
                    raise KillEpisodeReadError(
                        f"kill-episode event has malformed reason: {event.event_id}"
                    )
                episodes.append(
                    KillEpisode(
                        position_id=event.position_id,
                        kill_epoch=_optional_int(payload.get("kill_epoch")),
                        reason=reason,
                        disposition=str(payload.get("disposition", "")),
                        observed_at=event.observed_at,
                        flatten_net_r=_optional_float(payload.get("net_r")),
                        mark_only_net_r=_optional_float(payload.get("mark_only_net_r")),
                        cost_r=_optional_float(payload.get("cost_r")),
                        complete=bool(payload.get("complete", False)),
                        # Envelope provenance (not payload): the disposition policy that priced it.
                        source_kind=namespace.removesuffix(":"),
                        source_event_available_at=event.available_at,
                        policy_version=event.policy_version,
                        source_event_id=event.event_id,
                        source_event_digest=event.payload_digest,
                        fill_model=(
                            str(payload["fill_model"])
                            if isinstance(payload.get("fill_model"), str)
                            else None
                        ),
                        book_frame_id=(
                            str(payload["book_frame_id"])
                            if isinstance(payload.get("book_frame_id"), str)
                            else None
                        ),
                        book_digest=(
                            str(payload["book_digest"])
                            if isinstance(payload.get("book_digest"), str)
                            else None
                        ),
                        book_as_of=(
                            datetime.fromisoformat(str(payload["book_as_of"]))
                            if isinstance(payload.get("book_as_of"), str)
                            else None
                        ),
                        top_of_book_price=_optional_float(payload.get("top_of_book_price")),
                        taker_fee_rate=_optional_float(payload.get("taker_fee_rate")),
                        latency_adverse_move_bps=_optional_float(
                            payload.get("latency_adverse_move_bps")
                        ),
                        book_impact_bps=_optional_float(payload.get("book_impact_bps")),
                        reference_mark=_optional_float(payload.get("reference_mark")),
                        executable_price=_optional_float(payload.get("executable_price")),
                        filled_quantity=_optional_float(payload.get("filled_quantity")),
                        slippage_bps=_optional_float(payload.get("slippage_bps")),
                        fee_quote=_optional_float(payload.get("fee_quote")),
                        gross_pnl_quote=_optional_float(payload.get("gross_pnl_quote")),
                        net_pnl_quote=_optional_float(payload.get("net_pnl_quote")),
                        incremental_gross_pnl_quote=_optional_float(
                            payload.get("incremental_gross_pnl_quote")
                        ),
                        incremental_net_pnl_quote=_optional_float(
                            payload.get("incremental_net_pnl_quote")
                        ),
                        incremental_net_r=_optional_float(
                            payload.get("incremental_net_r")
                        ),
                        execution_cost_r=_optional_float(payload.get("execution_cost_r")),
                        risk_cash_basis=_optional_float(payload.get("risk_cash_basis")),
                    )
                )
        return tuple(sorted(episodes, key=lambda item: item.observed_at))


class ShadowFillReader(Protocol):
    def read_shadow_fills(self, *, as_of: datetime) -> Tuple[ShadowFillRecord, ...]: ...


class DecisionRecordReader(Protocol):
    def records_for_position(
        self, position_id: str, *, as_of: datetime
    ) -> Tuple[ManageDecisionRecord, ...]: ...


class MarkSeriesReader(Protocol):
    #: ``until`` is the KNOWLEDGE cut; ``observed_until`` the optional MARKET-time ceiling (both
    #: bounds are needed here — the in-trade path ends at the close, the review clock does not).
    def marks_after(
        self, symbol: str, after: datetime, *, until: Optional[datetime] = None,
        observed_until: Optional[datetime] = None,
    ) -> Sequence[Tuple[datetime, float]]: ...


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _optional_float(value: object) -> Optional[float]:
    """A FINITE float from a payload value, else ``None`` — a missing measure is never zero-filled."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _optional_int(value: object) -> Optional[int]:
    """An int from a payload value, else ``None`` (a bool is not an epoch)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


# The P2-D0-c birth-cell axes, in payload/rehydration order. Serialized SPARSELY (omitted when the
# cell is unresolvable) so a pre-slice payload stays byte-identical — the same lossless-schema-addition
# discipline the decision journal's ``_SPARSE_KEYS`` uses.
_CELL_KEYS: Tuple[str, ...] = (
    "cell_strategy_id",
    "cell_regime",
    "cell_side",
    "cell_style",
)

# The P2-KX kill-join axes, serialized under the SAME sparse discipline (absent when this position
# never met a kill while open) so a pre-slice payload stays byte-identical. ``kill_observed_at`` is
# handled separately (a datetime needs ISO encoding).
_KILL_KEYS: Tuple[str, ...] = (
    "kill_epoch",
    "kill_reason",
    "kill_disposition",
    "kill_policy_version",
    "kill_episode_count",
    "kill_flatten_net_r",
    "kill_flatten_cost_r",
    "kill_hold_minus_flatten_r",
    "kill_source_event_id",
    "kill_source_event_digest",
    "kill_episode_source_digest",
)

# The M-A in-trade excursion axes, serialized under the SAME sparse discipline (absent when nothing
# was measurable) so a pre-slice payload stays byte-identical.
_EXCURSION_KEYS: Tuple[str, ...] = (
    "mae_r",
    "peak_giveback_r",
    "time_to_peak_seconds",
    "excursion_sample_count",
    "excursion_basis",
    "excursion_coverage",
    "excursion_max_gap_seconds",
)

# The U2-4 mark-path excursion axes — the SECOND labelled series, serialized under the same sparse
# discipline so a pre-slice payload stays byte-identical.
_MARK_PATH_KEYS: Tuple[str, ...] = (
    "mark_path_mfe_r",
    "mark_path_mae_r",
    "mark_path_peak_giveback_r",
    "mark_path_time_to_peak_seconds",
    "mark_path_sample_count",
    "mark_path_basis",
    "mark_path_coverage",
    "mark_path_max_gap_seconds",
)

_CAPTURE_KEYS: Tuple[str, ...] = (
    "capture_metric_version", "capture_status", "capture_basis", "capture_coverage",
    "capture_reason", "capture_terminal_net_pnl",
    "capture_peak_net_pnl", "capture_path_basis", "capture_knowledge_basis",
    "capture_sample_count", "capture_expected_sample_count", "capture_max_gap_seconds",
    "capture_source_digest",
    "capture_quote_asset",
)

_SOURCE_KEYS: Tuple[str, ...] = (
    "source_fill_digest",
    "source_fill_economics_digest",
    "source_decision_digest",
    "source_decision_record_digest",
    "source_mark_count",
    "source_mark_digest",
    "review_code_digest",
    "review_config_digest",
)


def _source_digest(items: Sequence[object]) -> str:
    encoded = json.dumps(
        list(items), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _fill_content_digest(fill: ShadowFillRecord) -> str:
    """Bind a review to the economics it actually consumed, including legacy typed fixtures."""
    if fill.economics_digest:
        return fill.economics_digest
    return _source_digest((
        fill.event_id,
        fill.realized_pnl,
        fill.fee_quote,
        fill.allocated_entry_fee_quote,
        fill.allocated_funding_quote,
        fill.net_pnl,
        fill.net_r,
        fill.slippage_bps,
        bool(fill.funding_complete),
    ))


def _payload_json(record: ExitReviewRecord) -> str:
    """Canonical JSON of the verdict payload — the idempotency / conflict key (event-ledger style)."""
    payload = {
        "position_id": record.position_id,
        "symbol": record.symbol,
        "side": record.side,
        "opened_at": None if record.opened_at is None else _iso(record.opened_at),
        "closed_at": _iso(record.closed_at),
        # ``reviewed_at`` is provenance (WHEN the immutable verdict was computed), not verdict content,
        # so it is deliberately EXCLUDED from the conflict key — the same review re-run a tick later is
        # an idempotent no-op, not a false conflict (mirrors the decision journal's available_at).
        "holding_seconds": record.holding_seconds,
        "decision_count": record.decision_count,
        "exit_channel": record.exit_channel,
        "realized_net_r": record.realized_net_r,
        "cost_r": record.cost_r,
        "markout_evaluable": record.markout_evaluable,
        "markout_final_r": record.markout_final_r,
        "markout_peak_r": record.markout_peak_r,
        "markout_peak_offset_seconds": record.markout_peak_offset_seconds,
        "markout_trough_r": record.markout_trough_r,
        "markout_trough_offset_seconds": record.markout_trough_offset_seconds,
        "markout_span_seconds": record.markout_span_seconds,
        "markout_horizon_bars": record.markout_horizon_bars,
        "regret_kind": record.regret_kind,
        "regret_threshold_r": record.regret_threshold_r,
        "verdict": record.verdict,
        "reason": record.reason,
        "terminal_situation": record.terminal_situation,
        "terminal_action": record.terminal_action,
        "terminal_reason": record.terminal_reason,
        "peak_favorable_r": record.peak_favorable_r,
        "capture_ratio": record.capture_ratio,
    }
    # P2-D0-c cell axes are SPARSE: present only when the birth cell resolved. An unresolvable cell
    # therefore serializes to the EXACT pre-slice bytes, so a re-presented legacy payload is an
    # idempotent no-op rather than a false :class:`ExitReviewConflict`.
    for key in (
        _CELL_KEYS + _EXCURSION_KEYS + _MARK_PATH_KEYS + _CAPTURE_KEYS + _KILL_KEYS + _SOURCE_KEYS
    ):
        value = getattr(record, key)
        if value is not None:
            payload[key] = value
    if record.source_fill_event_ids:
        payload["source_fill_event_ids"] = list(record.source_fill_event_ids)
    if record.source_fill_economics_refs:
        payload["source_fill_economics_refs"] = [
            list(item) for item in record.source_fill_economics_refs
        ]
    if record.source_decision_ids:
        payload["source_decision_ids"] = list(record.source_decision_ids)
    if record.source_decision_record_refs:
        payload["source_decision_record_refs"] = [
            list(item) for item in record.source_decision_record_refs
        ]
    if record.kill_episode_source_refs:
        payload["kill_episode_source_refs"] = [
            list(item) for item in record.kill_episode_source_refs
        ]
    if record.kill_observed_at is not None:
        payload["kill_observed_at"] = _iso(record.kill_observed_at)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class SqliteExitReviewStore:
    """Durable (WAL) append-only exit-review verdicts + the live batch reviewer.

    Storage discipline mirrors the decision journal / event ledger: WAL, ``BEGIN IMMEDIATE`` writes,
    append-only rows keyed on ``position_id``, idempotent re-record, conflict-on-divergent-payload.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        horizon_bars: int = DEFAULT_MARKOUT_HORIZON_BARS,
        regret_threshold_r: float = DEFAULT_REGRET_THRESHOLD_R,
        wait_deadline_seconds: float = DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS,
        capture_manifest: SqliteCaptureCompletenessManifest | None = None,
        capture_runtime_id: str | None = None,
        counterfactual_store: SqliteCounterfactualOutcomeStore | None = None,
        # M-A/M-B 유동 관리 계수 평면. ``None`` (기본) = 계측 자체가 없고 이 클래스의 거동은
        # 슬라이스 이전과 byte-identical 하다 — dormant 플래그가 아니라 "미배선" 상태다.
        excursion_store: SqlitePositionExcursionStore | None = None,
        knowledge_clock=None,
        cash_capture_ledger=None,
    ) -> None:
        self._cash_capture_ledger = cash_capture_ledger
        if horizon_bars <= 0:
            raise ValueError("horizon_bars must be positive")
        if not math.isfinite(regret_threshold_r) or regret_threshold_r < 0:
            raise ValueError("regret_threshold_r must be finite and non-negative")
        if not math.isfinite(wait_deadline_seconds) or wait_deadline_seconds <= 0:
            raise ValueError("wait_deadline_seconds must be finite and positive")
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._horizon_bars = int(horizon_bars)
        self._regret_threshold_r = float(regret_threshold_r)
        self._wait_deadline_seconds = float(wait_deadline_seconds)
        self._review_code_digest = _REVIEW_CODE_DIGEST
        self._review_config_digest = _source_digest((
            "exit_review.config.v1",
            self._horizon_bars,
            self._regret_threshold_r,
            self._wait_deadline_seconds,
        ))
        self._counterfactual_store = counterfactual_store
        self._excursion_store = excursion_store
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._capture_coordinator = (
            None
            if capture_manifest is None
            else CaptureCoordinator(
                capture_manifest,
                runtime_id=capture_runtime_id,
                worker="exit-review",
            )
        )
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS cash_capture_supplements_v2 (
                    revision_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    prior_revision_id TEXT,
                    recorded_at REAL NOT NULL,
                    visible_at REAL,
                    code_digest TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cash_supplement_position
                    ON cash_capture_supplements_v2(position_id, recorded_at);
                CREATE TABLE IF NOT EXISTS cash_capture_ledger_deliveries_v2 (
                    revision_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exit_reviews (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    reviewed_at TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    regret_kind TEXT NOT NULL,
                    realized_net_r REAL,
                    markout_final_r REAL,
                    payload_json TEXT NOT NULL,
                    visible_at TEXT
                );
                """
            )
            install_capture_receipt_schema(connection)
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(exit_reviews)")
            }
            if "visible_at" not in columns:
                connection.execute("ALTER TABLE exit_reviews ADD COLUMN visible_at TEXT")

    # -- write ---------------------------------------------------------------

    def record(self, record: ExitReviewRecord) -> bool:
        """Append one verdict (append-only, idempotent on ``position_id``).

        Returns ``True`` when a NEW verdict row was written, ``False`` when the SAME verdict was
        already stored (idempotent no-op). Raises :class:`ExitReviewConflict` when a DIFFERENT payload
        is presented for an existing ``position_id`` (an immutable verdict is never overwritten).
        """
        _aware(record.closed_at, "closed_at")
        _aware(record.reviewed_at, "reviewed_at")
        encoded = _payload_json(record)
        payload_digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        expectation = (
            None
            if self._capture_coordinator is None
            else self._capture_coordinator.begin(
                tick_id=f"exit-review:{_iso(record.reviewed_at)}",
                plane=CapturePlane.EXIT_REVIEW,
                source_store=self.capture_source_store,
                scope_key=record.position_id,
                expected=1,
                expected_digest=payload_digest,
                opened_at=record.reviewed_at,
                settle_after=record.reviewed_at,
            )
        )
        connection = self._connect()
        receipt = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_json, reviewed_at FROM exit_reviews WHERE position_id = ?",
                (record.position_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload_json"] != encoded:
                    raise ExitReviewConflict(
                        f"position_id {record.position_id} already reviewed with a different verdict"
                    )
                inserted = False
            else:
                connection.execute(
                """
                INSERT INTO exit_reviews (
                    position_id, symbol, closed_at, reviewed_at, verdict, regret_kind,
                    realized_net_r, markout_final_r, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                    record.position_id,
                    record.symbol,
                    _iso(record.closed_at),
                    _iso(record.reviewed_at),
                    record.verdict,
                    record.regret_kind,
                    record.realized_net_r,
                    record.markout_final_r,
                    encoded,
                    ),
                )
                inserted = True
            if expectation is not None:
                durable_reviewed_at = (
                    record.reviewed_at
                    if existing is None
                    else datetime.fromisoformat(existing["reviewed_at"])
                )
                receipt = CaptureReceipt(
                    attempt_id=expectation.attempt_id,
                    plane=CapturePlane.EXIT_REVIEW,
                    source_store=expectation.source_store,
                    source_key=record.position_id,
                    source_digest=payload_digest,
                    expectation_digest=expectation.expected_digest,
                    written=int(inserted),
                    duplicate=int(not inserted),
                    conflict=0,
                    error=0,
                    committed_at=durable_reviewed_at,
                    source_available_at=durable_reviewed_at,
                )
                record_capture_receipt(connection, receipt)
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        if receipt is not None:
            self._capture_coordinator.reconcile(receipt)
        self._seal_review_visibility()
        return inserted

    def _seal_review_visibility(self) -> None:
        visible_at = self._knowledge_clock()
        _aware(visible_at, "knowledge_clock")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT position_id, reviewed_at FROM exit_reviews WHERE visible_at IS NULL"
            ).fetchall()
            for row in rows:
                row_visible = max(visible_at, datetime.fromisoformat(row["reviewed_at"]))
                connection.execute(
                    "UPDATE exit_reviews SET visible_at = ? WHERE position_id = ?",
                    (_iso(row_visible), row["position_id"]),
                )
            connection.execute("COMMIT")

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    # -- read ----------------------------------------------------------------

    def read(self, position_id: str) -> Optional[ExitReviewRecord]:
        """Return one position's stored verdict, or ``None``."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json, reviewed_at FROM exit_reviews WHERE position_id = ?",
                (position_id,),
            ).fetchone()
        return None if row is None else _record_from_row(row)

    def reviews(
        self, *, as_of: Optional[datetime] = None, limit: Optional[int] = None
    ) -> Tuple[ExitReviewRecord, ...]:
        """Every stored verdict, most-recently-reviewed first (the 복기 consumer read)."""
        if as_of is not None:
            _aware(as_of, "as_of")
            self._seal_review_visibility()
        query = (
            "SELECT payload_json, reviewed_at FROM exit_reviews "
        )
        params: tuple = ()
        if as_of is not None:
            query += (
                "WHERE reviewed_at <= ? AND visible_at IS NOT NULL AND visible_at <= ? "
            )
            params = (_iso(as_of), _iso(as_of))
        query += "ORDER BY reviewed_at DESC, rowid DESC"
        if limit is not None:
            query += " LIMIT ?"
            params += (int(limit),)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return tuple(_record_from_row(row) for row in rows)

    def _record_cash_supplement(self, position_id: str, capture: CashCapture, now: datetime) -> None:
        payload = cash_capture_payload(capture)
        validate_cash_capture_v2(payload)
        revision_id = cash_path_digest([position_id, payload, self._review_code_digest])
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT revision_id FROM cash_capture_supplements_v2 WHERE revision_id = ?",
                    (revision_id,),
                ).fetchone()
                if existing is None:
                    prior = connection.execute(
                        "SELECT revision_id FROM cash_capture_supplements_v2 WHERE position_id = ? "
                        "ORDER BY recorded_at DESC, rowid DESC LIMIT 1", (position_id,),
                    ).fetchone()
                    recorded_at = max(now, self._knowledge_clock())
                    connection.execute(
                        "INSERT INTO cash_capture_supplements_v2 VALUES (?, ?, ?, ?, NULL, ?, ?)",
                        (revision_id, position_id, None if prior is None else prior["revision_id"],
                         recorded_at.timestamp(), self._review_code_digest,
                         json.dumps(payload, sort_keys=True, allow_nan=False)),
                    )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self.reconcile_cash_capture_ledger(position_id=position_id)

    def reconcile_cash_capture_ledger(self, *, position_id: Optional[str] = None) -> int:
        """Deliver every pending immutable revision, including pre-seal/ack crash recovery.

        Acknowledgements are separate from source payloads. A crash after ledger append but before
        acknowledgement retries the same envelope; the ledger's idempotent append owns deduplication.
        The batch caller drains all positions even when today's fill/source readers return nothing.
        """
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "UPDATE cash_capture_supplements_v2 SET visible_at = MAX(?, recorded_at) "
                    "WHERE visible_at IS NULL", (self._knowledge_clock().timestamp(),),
                )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            if self._cash_capture_ledger is None:
                return 0
            query = (
                "SELECT source.* FROM cash_capture_supplements_v2 source "
                "LEFT JOIN cash_capture_ledger_deliveries_v2 delivered "
                "ON delivered.revision_id = source.revision_id "
                "WHERE delivered.revision_id IS NULL AND source.visible_at IS NOT NULL"
            )
            parameters = ()
            if position_id is not None:
                query += " AND source.position_id = ?"
                parameters = (position_id,)
            saved_rows = connection.execute(query + " ORDER BY source.rowid", parameters).fetchall()
        delivered = 0
        for saved in saved_rows:
            payload = json.loads(saved["payload_json"])
            validate_cash_capture_v2(payload)
            revision_id = saved["revision_id"]
            if cash_path_digest([saved["position_id"], payload, saved["code_digest"]]) != revision_id:
                raise ExitReviewConflict("cash supplement source digest mismatch")
            at = datetime.fromtimestamp(saved["visible_at"], timezone.utc)
            event = build_event(
                event_type="cash_capture.supplement", source="cash_capture",
                source_sequence=revision_id,
                payload=dict(payload, revision_id=revision_id,
                             prior_revision_id=saved["prior_revision_id"]),
                event_time=at, observed_at=at, ingested_at=at, available_at=at,
                position_id=saved["position_id"], schema_version=2,
            )
            self._cash_capture_ledger.append(event)
            with self._connect() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO cash_capture_ledger_deliveries_v2 VALUES (?, ?)",
                    (revision_id, event.event_id),
                )
            delivered += 1
        return delivered

    def _reviewed_ids(self) -> frozenset[str]:
        with self._connect() as connection:
            rows = connection.execute("SELECT position_id FROM exit_reviews").fetchall()
        return frozenset(row["position_id"] for row in rows)

    # -- batch reviewer (live wiring) ----------------------------------------

    def review_matured_positions(
        self,
        *,
        fill_reader: ShadowFillReader,
        decision_reader: DecisionRecordReader,
        mark_reader: MarkSeriesReader,
        now: datetime,
        kill_reader: Optional[KillEpisodeReader] = None,
        cash_path_reader=None,
    ) -> int:
        """Review every CLOSED, markout-mature, not-yet-reviewed position; return rows written.

        Pure orchestration over injected readers + the pure attribution core. Each position is
        isolated (fail-soft): a bad position is logged and skipped, never aborting the batch. Nothing
        here writes any trading/decision state — only the ``exit_reviews`` verdict rows.
        """
        _aware(now, "now")
        try:
            self.reconcile_cash_capture_ledger()
        except Exception:
            logger.warning("cash supplement index recovery deferred", exc_info=True)
        fills = tuple(
            fill
            for fill in fill_reader.read_shadow_fills(as_of=now)
            if fill.observed_at <= now
            and fill.available_at is not None
            and fill.available_at <= now
        )
        grouped: dict[str, List[ShadowFillRecord]] = {}
        for fill in fills:
            grouped.setdefault(fill.position_id, []).append(fill)

        # P2-KX: the kill-exit valuations are read ONCE per batch (one indexed prefix scan) and
        # grouped by position — never per position. Unwired reader -> no kill axes (byte-identical).
        kill_episodes: dict[str, List[KillEpisode]] = {}
        if kill_reader is not None:
            try:
                for episode in kill_reader.kill_episodes(as_of=now):
                    kill_episodes.setdefault(episode.position_id, []).append(episode)
            except Exception:  # noqa: BLE001 — evidence read is subordinate to the verdict batch
                # A configured source failing is UNKNOWN, not an observed absence.  Deferring this
                # slow-loop write avoids permanently sealing an incomplete immutable review.
                logger.warning("kill-episode batch read failed; exit review deferred", exc_info=True)
                return 0

        already = self._reviewed_ids()
        written = 0
        for position_id, position_fills in grouped.items():
            capture = None
            if cash_path_reader is not None:
                try:
                    capture = derive_cash_path_capture(
                        position_fills, cash_path_reader.read_cash_path(position_id, as_of=now),
                    )
                    self._record_cash_supplement(position_id, capture, now)
                except Exception:
                    logger.warning("cash path review deferred position=%s", position_id, exc_info=True)
                    continue
            if position_id in already:
                continue
            try:
                if self._review_one(
                    position_id=position_id,
                    fills=position_fills,
                    decision_reader=decision_reader,
                    mark_reader=mark_reader,
                    now=now,
                    kill_episodes=tuple(kill_episodes.get(position_id, ())),
                    cash_capture=capture,
                ):
                    written += 1
            except ExitReviewConflict:
                # An immutable verdict must never be silently overwritten — surface it (defensive; the
                # already-reviewed gate normally prevents any recompute).
                raise
            except Exception:  # noqa: BLE001 — one bad position must not abort the batch
                logger.debug(
                    "exit-review skipped position %s (fail-soft)", position_id, exc_info=True
                )
        # M-B: the per-cell coefficients are re-estimated exactly when the census actually GREW, so
        # the estimator needs no lane of its own (a second tick would only re-derive the same
        # deterministic digest). Fail-soft like every other subordinate write here: an estimate that
        # cannot be produced leaves the previous one standing, and a consumer that finds none keeps
        # the global book value.
        if written and self._excursion_store is not None:
            try:
                self._excursion_store.estimate_coefficients(as_of=now)
            except Exception:  # noqa: BLE001 — measurement must never disturb the verdict batch
                logger.warning("management-coefficient estimate failed", exc_info=True)
        return written

    def _review_one(
        self,
        *,
        position_id: str,
        fills: Sequence[ShadowFillRecord],
        decision_reader: DecisionRecordReader,
        mark_reader: MarkSeriesReader,
        now: datetime,
        kill_episodes: Sequence[KillEpisode] = (),
        cash_capture: Optional[CashCapture] = None,
    ) -> bool:
        exit_fills = tuple(fill for fill in fills if fill.action in _EXIT_ACTIONS)
        if exit_fills and not all(fill.funding_complete for fill in exit_fills):
            # A close can land before the venue publishes the exact boundary rate/mark.  It remains
            # a valid risk-reducing execution, but sealing an immutable review with zero funding
            # would turn source latency into optimistic learning.  The effect-store reconciler
            # later revises the fill economics and flips this proof bit.
            return False
        economics = aggregate_realized_economics(fills)
        if not economics.is_closed:
            return False  # still open — nothing to review yet
        exits = tuple(f for f in fills if f.action in _EXIT_ACTIONS)
        closed_at = max(f.observed_at for f in exits)
        if closed_at > now:
            # A close stamped after the review clock cannot be reviewed point-in-time (never observed
            # its own future). Defensive: read_shadow_fills already filters observed_at <= now.
            return False

        parsed = _symbol_and_side_from_position_id(position_id)
        if parsed is None:
            logger.debug("exit-review: unparseable position_id %s", position_id)
            return False
        symbol, _side = parsed

        # Post-exit price continuation: marks STRICTLY after the close and at-or-before now (PIT upper
        # bound). Never a re-derivation — the bot's own observed marks, wrapped as the markout core's
        # candle input.
        marks = mark_reader.marks_after(symbol, closed_at, until=now)
        post_exit_candles = marks_to_post_exit_candles(marks)

        # Maturity: review once a FULL horizon has accrued OR the wait deadline has elapsed (the
        # backstop so a sparsely-observed position is not re-scanned forever — it is then judged on
        # whatever marks exist, honestly UNEVALUABLE when none).
        elapsed = (now - closed_at).total_seconds()
        mature = (
            len(post_exit_candles) >= self._horizon_bars
            or elapsed >= self._wait_deadline_seconds
        )
        if not mature:
            return False

        # 손익 귀속 (P2-D0-c): the BIRTH cell, read from the ENTRY fills THIS review already holds.
        # Stamped at verdict time so the attribution never depends on the reap-prone ``scenarios``
        # join. ``None`` when unresolvable — the axes then stay absent (never guessed).
        cell = birth_cell_key(fills)
        records = decision_reader.records_for_position(position_id, as_of=min(now, closed_at))
        attribution = attribute_position(
            position_id=position_id,
            records=records,
            fills=fills,
            post_exit_candles=post_exit_candles,
            horizon_bars=self._horizon_bars,
            regret_threshold_r=self._regret_threshold_r,
        )
        regret = attribution.regret
        markout = attribution.markout
        # M-A: the in-trade journey, folded from the SAME point-in-time record set the attribution
        # used (``as_of = min(now, closed_at)``) — so nothing observed after the close can reach it.
        excursion = derive_excursion(
            tuple(
                (record.observed_at, record.favorable_r, record.max_favorable_r)
                for record in records
            ),
            opened_at=attribution.opened_at,
            peak_favorable_r=attribution.peak_favorable_r,
            closed_at=closed_at,
        )
        # U2-4: the SAME holding interval, folded from the observation plane's marks instead of
        # the decision journal. Two bounds, and they are different questions: ``until`` is the
        # KNOWLEDGE cut (the review clock this whole verdict runs on) and ``observed_until`` is the
        # MARKET-time ceiling (the close). Nothing post-close can reach it, so the PIT contract is
        # the decision series' contract. The event bound is pushed into the query rather than
        # filtered in Python: a position closed days ago would otherwise fetch every mark since —
        # the tail this lane immediately discards — which is what a live manage tick measured as
        # ``position_marks=1.15s`` of a 2.14s total.
        mark_path = ExcursionMeasures(
            mfe_r=None, mae_r=None, peak_giveback_r=None, time_to_peak_seconds=None,
            sample_count=0, basis=MARK_PATH_BASIS,
        )
        if attribution.opened_at is not None and _side.lower() in ("long", "short"):
            in_trade_marks = tuple(
                mark_reader.marks_after(
                    symbol, attribution.opened_at, until=now, observed_until=closed_at
                )
            )
            mark_path = derive_mark_path_excursion(
                in_trade_marks,
                side=_side.lower(),
                per_unit_risk_price=_entry_per_unit_risk(fills),
                entry_basis=_average_entry_schedule(fills),
                opened_at=attribution.opened_at,
                closed_at=closed_at,
            )
        capture = cash_capture if cash_capture is not None else derive_cash_capture(fills)
        kill = _join_kill_episodes(
            kill_episodes,
            fills=fills,
            exits=exits,
            closed_at=closed_at,
            economics=attribution.economics,
        )
        review = ExitReviewRecord(
            position_id=position_id,
            symbol=symbol,
            side=_side,
            opened_at=attribution.opened_at,
            closed_at=closed_at,
            reviewed_at=now,
            holding_seconds=attribution.holding_seconds,
            decision_count=attribution.decision_count,
            exit_channel=attribution.exit_channel.value,
            realized_net_r=attribution.economics.realized_net_r,
            cost_r=attribution.economics.cost_r,
            markout_evaluable=markout.evaluable,
            markout_final_r=markout.final_r,
            markout_peak_r=markout.peak_r,
            markout_peak_offset_seconds=markout.peak_offset_seconds,
            markout_trough_r=markout.trough_r,
            markout_trough_offset_seconds=markout.trough_offset_seconds,
            markout_span_seconds=markout.span_seconds,
            markout_horizon_bars=markout.horizon_bars,
            regret_kind=regret.kind.value,
            regret_threshold_r=regret.regret_threshold_r,
            verdict=verdict_for(regret.kind),
            reason=regret.reason,
            terminal_situation=attribution.terminal_situation,
            terminal_action=attribution.terminal_action,
            terminal_reason=attribution.terminal_reason,
            peak_favorable_r=attribution.peak_favorable_r,
            **cash_capture_payload(capture),
            mae_r=excursion.mae_r,
            peak_giveback_r=excursion.peak_giveback_r,
            time_to_peak_seconds=excursion.time_to_peak_seconds,
            excursion_sample_count=(
                excursion.sample_count if excursion.sample_count else None
            ),
            excursion_basis=excursion.basis,
            excursion_coverage=excursion.coverage,
            excursion_max_gap_seconds=excursion.max_gap_seconds,
            mark_path_mfe_r=mark_path.mfe_r,
            mark_path_mae_r=mark_path.mae_r,
            mark_path_peak_giveback_r=mark_path.peak_giveback_r,
            mark_path_time_to_peak_seconds=mark_path.time_to_peak_seconds,
            mark_path_sample_count=(
                mark_path.sample_count if mark_path.sample_count else None
            ),
            mark_path_basis=mark_path.basis if mark_path.sample_count else None,
            mark_path_coverage=(
                mark_path.coverage if mark_path.sample_count else None
            ),
            mark_path_max_gap_seconds=mark_path.max_gap_seconds,
            cell_strategy_id=None if cell is None else cell.strategy_id,
            cell_regime=None if cell is None else cell.regime,
            cell_side=None if cell is None else cell.side.value,
            cell_style=None if cell is None else cell.style,
            source_fill_event_ids=tuple(sorted(fill.event_id for fill in fills)),
            source_fill_digest=_source_digest(tuple(sorted(fill.event_id for fill in fills))),
            source_fill_economics_refs=tuple(sorted(
                (fill.event_id, _fill_content_digest(fill), bool(fill.funding_complete))
                for fill in fills
            )),
            source_fill_economics_digest=_source_digest(tuple(sorted(
                (fill.event_id, _fill_content_digest(fill), bool(fill.funding_complete))
                for fill in fills
            ))),
            source_decision_ids=tuple(sorted(record.decision_id for record in records)),
            source_decision_digest=_source_digest(
                tuple(sorted(record.decision_id for record in records))
            ),
            source_decision_record_refs=tuple(sorted(
                (record.decision_id, decision_record_digest(record)) for record in records
            )),
            source_decision_record_digest=_source_digest(tuple(sorted(
                (record.decision_id, decision_record_digest(record)) for record in records
            ))),
            source_mark_count=len(marks),
            source_mark_digest=_source_digest(
                tuple(
                    (timestamp.astimezone(timezone.utc).isoformat(), float(price))
                    for timestamp, price in marks
                )
            ),
            review_code_digest=self._review_code_digest,
            review_config_digest=self._review_config_digest,
            **kill,
        )
        if self._counterfactual_store is not None:
            self._record_kill_counterfactuals(
                review=review,
                fills=fills,
                episodes=kill_episodes,
                now=now,
            )
        self._record_excursion(
            review=review,
            attribution=attribution,
            excursion=excursion,
            cell=cell,
            fills=fills,
            records=records,
            now=now,
        )
        return self.record(review)

    def _record_excursion(
        self,
        *,
        review: ExitReviewRecord,
        attribution,
        excursion: ExcursionMeasures,
        cell,
        fills: Sequence[ShadowFillRecord],
        now: datetime,
        records: Sequence[ManageDecisionRecord],
    ) -> None:
        """Fold this position's in-trade excursion into the census plane (M-A), or skip honestly.

        ``records`` are the SAME point-in-time decision records the excursion was folded from; the
        birth ``charter_kappa`` they carry (a birth fact, identical on every record of one position)
        becomes the row's ``kappa_scale`` through ``manage/charter.kappa_scale_for`` — the ONE
        definition the charter itself applies — so the census can divide each give-back by its own κ
        scaling (κ 정규화 분모, 2026-09-06). No record with a charter census → ``kappa_scale`` stays
        ``None`` (a legacy row: raw quantiles only, never imputed).

        SKIPPED — never guessed — whenever the row would not be a usable learning observation:
        no census plane wired, no birth cell (the same completeness rule the calibration store
        applies), no realized net R, no measurable excursion, or entry fills that disagree on the
        correlation cluster (the dependence coordinate ``n_eff`` needs).

        Fail-soft: this is measurement subordinate to the verdict. A census fault is logged and the
        verdict is still written — losing a coefficient sample is cheap, losing a verdict is not.
        """
        store = self._excursion_store
        if store is None or cell is None:
            return
        net_r = attribution.economics.realized_net_r
        if (
            net_r is None
            or not math.isfinite(float(net_r))
            or excursion.mfe_r is None
            or excursion.mae_r is None
            or excursion.peak_giveback_r is None
            or attribution.opened_at is None
        ):
            return
        clusters = {
            fill.correlation_cluster
            for fill in fills
            if fill.action is OrderAction.ENTRY
        }
        if len(clusters) != 1 or None in clusters:
            return
        # Birth κ → the row's own κ scaling. Every record of one position carries the same charter
        # census (immutable by mechanism — COALESCE first-write-wins), so the first record that has
        # one IS the birth fact; none → a legacy row (raw quantiles only, never imputed).
        kappa_scale: Optional[float] = None
        birth_kappa = next(
            (record.charter_kappa for record in records if record.charter_kappa is not None),
            None,
        )
        if birth_kappa is None:
            # Legacy (pre-charter-census) position: the row keeps raw quantiles only. Said out loud
            # so a wiring regression that stops delivering the census cannot pass as "legacy".
            logger.info(
                "excursion census: position %s carries no birth charter kappa — recorded without "
                "kappa_scale (raw quantiles only)",
                review.position_id,
            )
        else:
            try:
                kappa_scale = kappa_scale_for(float(birth_kappa))
            except (TypeError, ValueError):
                logger.warning(
                    "excursion census: birth charter kappa %r of position %s is not normalizable — "
                    "recorded without kappa_scale",
                    birth_kappa,
                    review.position_id,
                    exc_info=True,
                )
                kappa_scale = None
        try:
            store.record(
                PositionExcursion(
                    position_id=review.position_id,
                    strategy_id=cell.strategy_id,
                    regime=cell.regime,
                    side=cell.side.value,
                    style=cell.style,
                    correlation_cluster=next(iter(clusters)),
                    net_r=float(net_r),
                    mfe_r=excursion.mfe_r,
                    mae_r=excursion.mae_r,
                    peak_giveback_r=excursion.peak_giveback_r,
                    time_to_peak_seconds=excursion.time_to_peak_seconds,
                    holding_seconds=attribution.holding_seconds,
                    sample_count=excursion.sample_count,
                    opened_at=attribution.opened_at,
                    closed_at=review.closed_at,
                    available_at=now,
                    kappa_scale=kappa_scale,
                )
            )
        except Exception:  # noqa: BLE001 — census must never cost a verdict
            logger.warning(
                "excursion census skipped position %s (fail-soft)",
                review.position_id,
                exc_info=True,
            )

    def _record_kill_counterfactuals(
        self,
        *,
        review: ExitReviewRecord,
        fills: Sequence[ShadowFillRecord],
        episodes: Sequence[KillEpisode],
        now: datetime,
    ) -> None:
        """Materialize each exact kill-flatten alternative against the actual closed fill set."""
        if self._counterfactual_store is None:
            return
        actual_ids = tuple(sorted(fill.event_id for fill in fills))
        actual_digest = source_id_digest(actual_ids)
        for episode in episodes:
            if (
                episode.position_id != review.position_id
                or episode.source_kind != "kill_exit_would_flatten"
                or episode.disposition != DISPOSITION_OBSERVED
                or episode.observed_at > review.closed_at
                or not episode.source_event_id
                or not episode.source_event_digest
            ):
                continue
            market_ids = tuple(
                sorted(
                    value
                    for value in (
                        episode.source_event_id,
                        (
                            None
                            if episode.book_frame_id is None
                            else f"book:{episode.book_frame_id}"
                        ),
                        (
                            None
                            if episode.book_digest is None
                            else f"book_digest:{episode.book_digest}"
                        ),
                    )
                    if value is not None
                )
            )
            required = {
                "book_frame_id": episode.book_frame_id,
                "book_digest": episode.book_digest,
                "book_as_of": episode.book_as_of,
                "fill_model": episode.fill_model,
                "top_of_book_price": episode.top_of_book_price,
                "executable_price": episode.executable_price,
                "filled_quantity": episode.filled_quantity,
                "taker_fee_rate": episode.taker_fee_rate,
                "latency_adverse_move_bps": episode.latency_adverse_move_bps,
                "book_impact_bps": episode.book_impact_bps,
                "fee_quote": episode.fee_quote,
                "execution_cost_r": episode.execution_cost_r,
                "risk_cash_basis": episode.risk_cash_basis,
            }
            evaluable = episode.complete and all(value is not None for value in required.values())
            if evaluable:
                # ``execution_cost_r`` is measured inside the book clock and already separates
                # book-walk+latency+fee from mark→book drift.  Remove the separately reported fee
                # to expose pure executable slippage without double counting or losing direction.
                slippage_quote = max(
                    0.0,
                    float(episode.execution_cost_r)
                    * float(episode.risk_cash_basis)
                    - float(episode.fee_quote),
                )
                status = CounterfactualStatus.EVALUABLE
                reason = "exact_public_book_immediate_execution_cost"
                economics = dict(
                    gross_pnl_quote=-slippage_quote,
                    fee_quote=float(episode.fee_quote),
                    funding_quote=0.0,
                    slippage_quote=slippage_quote,
                    net_pnl_quote=-slippage_quote - float(episode.fee_quote),
                    net_r=-float(episode.execution_cost_r),
                )
            else:
                status = CounterfactualStatus.UNEVALUABLE
                missing = tuple(sorted(name for name, value in required.items() if value is None))
                reason = (
                    "kill_flatten_incomplete_depth"
                    if not episode.complete
                    else f"kill_flatten_missing:{','.join(missing)}"
                )
                economics = {}
            outcome = CounterfactualOutcomeV1(
                root_kind="kill_episode",
                root_id=episode.source_event_id,
                root_digest=episode.source_event_digest,
                candidate_id=(
                    f"kill_flatten:{review.position_id}:"
                    f"{episode.kill_epoch if episode.kill_epoch is not None else episode.source_event_id}"
                ),
                policy_version=episode.policy_version or "legacy_unversioned",
                # Immediate flatten is a fixed treatment horizon.  Wall-clock review delay is not
                # part of treatment identity and must not create another outcome on retry.
                horizon_seconds=0,
                horizon_kind="immediate_root_book",
                economics_basis="post_root_incremental",
                model_version=episode.fill_model or "kill_flatten.unknown_model",
                config_digest=source_id_digest((
                    "immediate_book_execution_cost.v1",
                    episode.policy_version or "legacy_unversioned",
                    episode.fill_model or "kill_flatten.unknown_model",
                    str(episode.taker_fee_rate),
                    str(episode.latency_adverse_move_bps),
                )),
                code_digest=_COUNTERFACTUAL_CODE_DIGEST,
                status=status,
                reason=reason,
                actual_fill_event_ids=actual_ids,
                actual_fill_digest=actual_digest,
                market_source_ids=market_ids,
                market_source_digest=source_id_digest(market_ids),
                evaluated_at=now,
                available_at=now,
                written_at=now,
                **economics,
            )
            self._counterfactual_store.record(outcome)


def _join_kill_episodes(
    episodes: Sequence[KillEpisode],
    *,
    fills: Sequence[ShadowFillRecord],
    exits: Sequence[ShadowFillRecord],
    closed_at: datetime,
    economics,
) -> dict:
    """Join this position's kill-exit valuation(s) to what HOLDING actually produced (P2-KX ②).

    Returns the ``ExitReviewRecord`` kill axes as kwargs — an EMPTY dict when this position never met
    a kill while it was open (the axes then stay absent and the payload is byte-identical to a
    pre-slice row).

    SELECTION RULE (2026-07-27 fix — a policy boundary used to hide the decision that mattered):

      1. If ANY joinable episode actually FLATTENED (``disposition == 'flattened'``), the EARLIEST of
         those is joined. A flatten is not an opinion about this position, it is the decision that
         ENDED it, so it is the decision the comparison is about.
      2. Otherwise (only would-flatten counterfactuals exist) the EARLIEST joinable episode is used —
         the instant a kill first would have demanded this position's exit.

    Before rule 1 the join was "earliest, period", so a position held across a disposition change
    (a dormant ``observed`` episode early, the ``flattened`` one that actually closed it later)
    reported the OBSERVED counterfactual and buried the real exit — pooling evidence across the very
    policy boundary ``kill_policy_version`` exists to separate. Later episodes of the same hold are
    still counted (``kill_episode_count``) so a consumer can see the position met more than one kill.

    ``kill_hold_minus_flatten_r`` is formed ONLY when both branches are provably in the same R unit
    (see :class:`ExitReviewRecord`); otherwise it is ``None`` and the consumer reads the two sides
    separately. Never a fabricated scalar — an incomparable pair is reported as incomparable.
    """
    joinable = tuple(e for e in episodes if e.observed_at <= closed_at)
    if not joinable:
        return {}
    flattened = tuple(e for e in joinable if e.disposition == DISPOSITION_FLATTENED)
    episode = min(flattened or joinable, key=lambda item: item.observed_at)
    episode_refs = tuple(sorted(
        (
            str(item.source_event_id or ""),
            str(item.source_event_digest or ""),
            item.observed_at.astimezone(timezone.utc).isoformat(),
            (
                item.source_event_available_at.astimezone(timezone.utc).isoformat()
                if item.source_event_available_at is not None
                else ""
            ),
            item.source_kind,
            item.disposition,
        )
        for item in joinable
    ))
    if any(any(not value for value in item) for item in episode_refs):
        # A verdict may remain readable without kill provenance, but a newly materialized review must
        # never seal a partially identified episode set as exact.
        raise KillEpisodeReadError("joinable kill episode lacks exact source provenance")
    axes: dict = {
        "kill_epoch": episode.kill_epoch,
        "kill_reason": episode.reason,
        "kill_disposition": episode.disposition or None,
        "kill_policy_version": episode.policy_version,
        "kill_observed_at": episode.observed_at,
        "kill_episode_count": len(joinable),
        "kill_flatten_net_r": episode.flatten_net_r,
        "kill_flatten_cost_r": episode.cost_r,
        "kill_hold_minus_flatten_r": None,
        "kill_source_event_id": episode.source_event_id,
        "kill_source_event_digest": episode.source_event_digest,
        "kill_episode_source_refs": episode_refs,
        "kill_episode_source_digest": _source_digest(episode_refs),
    }
    realized_net_r = economics.realized_net_r
    total_risk_cash = economics.total_initial_risk_cash
    comparable = (
        episode.complete
        and episode.flatten_net_r is not None
        and realized_net_r is not None
        and _finite_positive(total_risk_cash)
        # A post-ADD position's blended risk unit is NOT the entry-leg unit the 08 valuation used.
        and not any(fill.action is OrderAction.ADD for fill in fills)
        # A reduce BEFORE the kill means the valuation covered only the residual while the realized
        # R covers the whole position — different coverage, not comparable.
        and all(fill.observed_at > episode.observed_at for fill in exits)
    )
    if comparable:
        # The realized branch carries the entry-side fee (it is inside ``net_pnl``); the exit-side
        # valuation does not. Add it back so the delta measures the DECISION, not that asymmetry.
        entry_fee_r = (
            sum(float(fill.allocated_entry_fee_quote) for fill in exits) / total_risk_cash
        )
        axes["kill_hold_minus_flatten_r"] = realized_net_r - (
            episode.flatten_net_r - entry_fee_r
        )
    return axes


def _finite_positive(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value > 0
    )


def _record_from_row(row: sqlite3.Row) -> ExitReviewRecord:
    """Rehydrate a verdict from its ``payload_json`` + the durable ``reviewed_at`` column.

    ``reviewed_at`` is deliberately NOT in ``payload_json`` (it is provenance, excluded from the
    conflict key), so it is read from its own column — the single durable source of the review instant.
    """
    payload = json.loads(row["payload_json"])

    def _dt(value: Optional[str]) -> Optional[datetime]:
        return None if value is None else datetime.fromisoformat(value)

    return ExitReviewRecord(
        position_id=payload["position_id"],
        symbol=payload["symbol"],
        side=payload["side"],
        opened_at=_dt(payload["opened_at"]),
        closed_at=datetime.fromisoformat(payload["closed_at"]),
        reviewed_at=datetime.fromisoformat(row["reviewed_at"]),
        holding_seconds=payload["holding_seconds"],
        decision_count=int(payload["decision_count"]),
        exit_channel=payload["exit_channel"],
        realized_net_r=payload["realized_net_r"],
        cost_r=payload["cost_r"],
        markout_evaluable=bool(payload["markout_evaluable"]),
        markout_final_r=payload["markout_final_r"],
        peak_favorable_r=payload.get("peak_favorable_r"),
        capture_ratio=payload.get("capture_ratio"),
        **{key: payload.get(key) for key in _CAPTURE_KEYS},
        markout_peak_r=payload.get("markout_peak_r"),
        markout_peak_offset_seconds=payload.get("markout_peak_offset_seconds"),
        markout_trough_r=payload.get("markout_trough_r"),
        markout_trough_offset_seconds=payload.get("markout_trough_offset_seconds"),
        markout_span_seconds=payload.get("markout_span_seconds"),
        markout_horizon_bars=int(payload["markout_horizon_bars"]),
        regret_kind=payload["regret_kind"],
        regret_threshold_r=float(payload["regret_threshold_r"]),
        verdict=payload["verdict"],
        reason=payload["reason"],
        terminal_situation=payload["terminal_situation"],
        terminal_action=payload["terminal_action"],
        terminal_reason=payload["terminal_reason"],
        # Sparse cell axes: absent -> None (a pre-slice row, or a verdict whose birth cell could not
        # be resolved). Never reconstructed from the current market state on read.
        cell_strategy_id=payload.get("cell_strategy_id"),
        cell_regime=payload.get("cell_regime"),
        cell_side=payload.get("cell_side"),
        cell_style=payload.get("cell_style"),
        # Sparse M-A excursion axes: absent -> None (a pre-slice row, or a position whose decision
        # records carried neither excursion read). Never reconstructed on read.
        mae_r=payload.get("mae_r"),
        peak_giveback_r=payload.get("peak_giveback_r"),
        time_to_peak_seconds=payload.get("time_to_peak_seconds"),
        excursion_sample_count=payload.get("excursion_sample_count"),
        excursion_basis=payload.get("excursion_basis"),
        excursion_coverage=payload.get("excursion_coverage"),
        excursion_max_gap_seconds=payload.get("excursion_max_gap_seconds"),
        # Sparse U2-4 mark-path axes: absent -> None (a pre-slice row, or a position whose holding
        # interval recorded no usable mark). Never reconstructed on read.
        **{key: payload.get(key) for key in _MARK_PATH_KEYS},
        # Sparse P2-KX kill-join axes: absent -> None (a pre-slice row, or a position that never met
        # a kill while open).
        kill_epoch=payload.get("kill_epoch"),
        kill_reason=payload.get("kill_reason"),
        kill_disposition=payload.get("kill_disposition"),
        kill_policy_version=payload.get("kill_policy_version"),
        kill_observed_at=_dt(payload.get("kill_observed_at")),
        kill_episode_count=payload.get("kill_episode_count"),
        kill_flatten_net_r=payload.get("kill_flatten_net_r"),
        kill_flatten_cost_r=payload.get("kill_flatten_cost_r"),
        kill_hold_minus_flatten_r=payload.get("kill_hold_minus_flatten_r"),
        kill_source_event_id=payload.get("kill_source_event_id"),
        kill_source_event_digest=payload.get("kill_source_event_digest"),
        kill_episode_source_refs=tuple(
            tuple(item) for item in payload.get("kill_episode_source_refs", ())
        ),
        kill_episode_source_digest=payload.get("kill_episode_source_digest"),
        source_fill_event_ids=tuple(payload.get("source_fill_event_ids", ())),
        source_fill_digest=payload.get("source_fill_digest"),
        source_fill_economics_refs=tuple(
            tuple(item) for item in payload.get("source_fill_economics_refs", ())
        ),
        source_fill_economics_digest=payload.get("source_fill_economics_digest"),
        source_decision_ids=tuple(payload.get("source_decision_ids", ())),
        source_decision_digest=payload.get("source_decision_digest"),
        source_decision_record_refs=tuple(
            tuple(item) for item in payload.get("source_decision_record_refs", ())
        ),
        source_decision_record_digest=payload.get("source_decision_record_digest"),
        source_mark_count=payload.get("source_mark_count"),
        source_mark_digest=payload.get("source_mark_digest"),
        review_code_digest=payload.get("review_code_digest"),
        review_config_digest=payload.get("review_config_digest"),
    )


__all__ = [
    "DEFAULT_MARKOUT_WAIT_DEADLINE_SECONDS",
    "DecisionRecordReader",
    "ExitReviewConflict",
    "ExitReviewRecord",
    "KillEpisode",
    "KillEpisodeReadError",
    "KillEpisodeReader",
    "LedgerKillEpisodeReader",
    "MarkSeriesReader",
    "ShadowFillReader",
    "SqliteExitReviewStore",
    "birth_cell_key",
    "marks_to_post_exit_candles",
    "verdict_for",
]
