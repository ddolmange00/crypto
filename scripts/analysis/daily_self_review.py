#!/usr/bin/env python3
"""매일 00:05 KST 자가발전 리포트 집계기 — CRYPTO_PROJECT V3 (read-only).

대표님 목표: "매일 자가발전하는 트레이딩 시스템." 그 하루치 입력을 **봇 원장에서만** 뽑아
①기계용 JSON ②텔레그램 한국어 요약으로 낸다. 재판정 0 — 봇이 이미 남긴 값을 인용·집계할 뿐,
승률·R·drift 를 여기서 다시 계산해 정의를 이원화하지 않는다.

읽는 원장(전부 ``mode=ro`` · WAL 가동 중 봇을 건드리지 않는다):

===========================  =========================================================
파일                          이 리포트가 쓰는 것
===========================  =========================================================
``runtime.sqlite3``          ``shadow_account_fills`` (진입/추가/청산 건수·drift·슬리피지) ·
                             ``execution_order_facts`` (position → strategy 귀속)
                             campaign/layer/cash 관계(같은 as_of의 기존 09 reducer)
``learning.sqlite3``         ``exit_reviews`` (승률·E[R]·payoff·실현 R 분포·무기별 성적) ·
                             ``manage_decisions`` (액션 실행률·hold 비율) ·
                             ``decision_contexts`` (``MANAGE_POLICY_VERSION`` 코호트) ·
                             ``position_excursions`` (MFE/MAE — 있으면)
``risk_decisions.sqlite3``   06 판정 census (allow/deny × 사유 × sizing_outcome)
``scan_dispositions.sqlite3``01→03 무기별 셀 처분(활성/passive 발화량)
``watch_dispositions.sqlite3``05 watch 레인 보류 census(레그×단계×코드×시간버킷, 2026-09-06~)
``observation_snapshots``    ``market_view_json`` (노출·선택 상태) · data_health (데이터 품질)
``observations.sqlite3``     ``flow_observations`` (하트비트 = 정지 시간)
===========================  =========================================================

정직성 계약(§3-N · §3-O⑤):

* 값이 없으면 **0/False 로 위장하지 않는다** — 절마다 ``available``/``reason`` 을 달고
  숫자 자리는 ``None`` 으로 비운다.
* **효과 단정 금지**: 2주 미만 표본이면 ``sample_sufficiency.insufficient`` 가 참이 되고
  요약 첫 줄에 ``표본 부족`` 라벨이 붙는다. 어떤 절도 "좋아졌다/나빠졌다"를 말하지 않는다.
* **자동 다이얼 변경 없음**: ``next_adjustments`` 는 규칙이 짚은 *후보*이며 이 스크립트는
  ``config/runtime_tuning.json`` 을 포함해 어떤 설정도 쓰지 않는다(대표님·lead 판정 입력).
* 원장에 없는 것은 없다고 적는다 — 예: 05 watch 레인의 **후보별** 보류 카운트는 2026-09-06 부터
  ``watch_dispositions.sqlite3`` 에 있고(그 전 가동분은 ``WatchTickReport.defer_codes`` 인메모리라
  "미기록"으로 적는다), 06 원장의 실제 deny 사유 census 와 ``observation_snapshots`` 의 market_view
  선택 상태는 따로 낸다(셋을 한 숫자로 섞지 않는다).
* campaign 현금/R은 조회 시점까지 **생애 전체**이며 하루 성과와 별개다. 기존 09 reducer를
  재사용하고, funding·주문·배분 증명 결측은 완결 승률 표본으로 집계하지 않는다.

사용:

    python3 scripts/analysis/daily_self_review.py                 # 어제(KST) 요약 + JSON
    python3 scripts/analysis/daily_self_review.py --date 2026-09-04 --format text
    python3 scripts/analysis/daily_self_review.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
import zlib
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "auto_trade_runtime"

_AUTO_TRADE_SRC = PROJECT_ROOT / "00_auto_trade" / "src"
if str(_AUTO_TRADE_SRC) not in sys.path:
    sys.path.insert(0, str(_AUTO_TRADE_SRC))

from auto_trade.market_data.us_session import kst_calendar_day, kst_day_bounds  # noqa: E402
from auto_trade.entry.lifecycle import LegState  # noqa: E402
from auto_trade.storage.observation_snapshots import (  # noqa: E402
    _observation_visibility, observation_read_snapshot,
)
from auto_trade.storage.effect_store import SqliteEffectStore  # noqa: E402
from auto_trade.storage.decision_journal import SqliteDecisionJournal, DecisionJournalConflict  # noqa: E402
from auto_trade.execution.approval import ApprovalConflict  # noqa: E402
from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal  # noqa: E402
from auto_trade.research.learn.risk_decisions import SqliteRiskDecisionStore  # noqa: E402
from auto_trade.research.learn.join_closure import build_join_closure_manifests  # noqa: E402
from auto_trade.research.learn.attribution import (  # noqa: E402
    CASH_CAPTURE_KEYS, aggregate_trade_campaign_economics, attribute_position, validate_cash_capture_v2,
)
from auto_trade.research.learn.exit_review import ExitReviewConflict, read_reviews_with_cash_capture  # noqa: E402

KST = timezone(timedelta(hours=9))

#: KST 달력일 표현식 — 원장의 TEXT 시각은 tz-aware ISO 이므로 sqlite ``datetime()`` 이 UTC 로
#: 정규화한 뒤 +9h. ``scripts/ops/daily_rollup.py`` · ``decision_journal`` 의 표현식 인덱스와
#: **글자 그대로 같은 식**이다(이원화 금지 + 인덱스 사용 조건).
_KST_DAY_SQL = "substr(datetime({column},'+9 hours'),1,10)"

#: 실현 R 분포 버킷 — 전부 **[하한, 상한)** 반개구간이라 이름이 그 사실을 그대로 말한다
#: (정확히 -1.0R 인 전손절은 ``[-1,-0.5)`` 에 들어간다 — ``<-1`` 은 손절보다 더 나쁜 체결).
_R_BUCKETS: tuple[tuple[str, Optional[float], Optional[float]], ...] = (
    ("<-1", None, -1.0),
    ("[-1,-0.5)", -1.0, -0.5),
    ("[-0.5,0)", -0.5, 0.0),
    ("[0,0.5)", 0.0, 0.5),
    ("[0.5,1)", 0.5, 1.0),
    ("[1,2)", 1.0, 2.0),
    (">=2", 2.0, None),
)

#: 2주 = 자가발전 판정을 걸기 위한 최소 관측 창(대표님 계약: "2주 미만 표본은 표본 부족 라벨").
SAMPLE_SUFFICIENCY_DAYS = 14

# Exit-review capture semantics. The stored payload remains immutable; this is the reader's
# explicit interpretation contract and ``review_code_digest`` is the persisted policy cohort axis.
CAPTURE_RATIO_POLICY_VERSION = "cash_capture.v2"
CAPTURE_RATIO_INTRODUCED_ON = "2026-09-11"

# Decision-funnel axis names and order are shared by the daily report and Desk.  Keep labels,
# units, and binding keys here so another surface cannot silently invent a different funnel.
DECISION_FUNNEL_SCHEMA_VERSION = "decision_funnel.v2"
DECISION_FUNNEL_MISSING_DISPLAY = "— / 계측 없음"
DECISION_FUNNEL_AXES: tuple[tuple[str, str, str], ...] = (
    ("opinion_firings", "03 의견 발화", "행"),
    ("materializations", "04 시나리오 물질화", "행"),
    ("unique_scenarios", "고유 시나리오", "시나리오"),
    ("entry_watch", "05 leg 상태·watch 보류", "leg / 5초 틱"),
    ("risk_evaluations", "06 평가", "행"),
    ("unique_intents", "고유 인텐트", "인텐트"),
    ("redecisions", "재판정", "행"),
    ("fills", "07 체결 ENTRY·ADD", "체결"),
    ("closures", "종결 상태", "포지션"),
)

# ── 리포트 트리아지 임계 ───────────────────────────────────────────────────────────────
# 🔴 이 값들은 **매매 다이얼이 아니다.** 어떤 진입·사이징·관리 판정에도 들어가지 않고, 오직
# "이 숫자를 대표님께 후보로 올릴 만큼 두드러지는가"만 고른다. 그래서 연구합의 근거가 아니라
# '눈에 띄는 정도'로 정해도 되는 유일한 축이며, 전부 CLI 로 덮어쓸 수 있다.
DENY_DOMINANCE_RATIO = 3.0      # 한 deny 사유가 승인 건수의 N배
DENY_DOMINANCE_FLOOR = 10       # + 최소 건수(작은 표본의 비율 착시 차단)
RR_GATE_SHARE = 0.30            # reward_to_risk_below_floor 가 전체 deny 에서 차지하는 비중
DRIFT_MEDIAN_CEILING = 1.1      # 체결 리스크 drift 중앙값
HOLD_RATIO_CEILING = 0.99       # 관리 액션이 사실상 hold 뿐
#: S07 개명: 구 ``MARKET_VIEW_INPUTS_FLOOR`` (선별 규칙이 적용된 틱 비율의 하한). 선별 규칙은
#: 폐기됐고 지금 이 바닥이 재는 것은 **조건부 입력을 읽을 수 있었던 틱의 비율**이다 — 이것이 낮으면
#: 06 이 편향·상대강도 없이 배분하고 있다는 뜻이고, 그것은 여전히 보고할 가치가 있는 관측 결함이다.
MARKET_VIEW_INPUTS_FLOOR = 0.5  # market_view 선택이 실제로 적용된 틱 비율
UPTIME_GAP_MULTIPLE = 5.0       # 관측 간격 중앙값의 N배를 넘으면 '갭'

#: 위 임계의 이름 있는 묶음 — ``build_report``/CLI 가 이 키 집합 하나로 주고받는다.
_DEFAULT_THRESHOLDS: Mapping[str, float] = {
    "deny_ratio": DENY_DOMINANCE_RATIO,
    "deny_floor": DENY_DOMINANCE_FLOOR,
    "rr_share": RR_GATE_SHARE,
    "drift_median": DRIFT_MEDIAN_CEILING,
    "hold_ratio": HOLD_RATIO_CEILING,
    "market_view_active": MARKET_VIEW_INPUTS_FLOOR,
    "gap_multiple": UPTIME_GAP_MULTIPLE,
}


# ── 공통 유틸 ────────────────────────────────────────────────────────────────────────


def _ro(path: Path) -> sqlite3.Connection:
    """read-only 커넥션 — 봇이 쓰는 중인 WAL DB 를 건드리지 않는다(desk_data 와 동일 패턴)."""
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    connection.row_factory = sqlite3.Row
    return connection


def _kst_day_expr(column: str) -> str:
    return _KST_DAY_SQL.format(column=column)


def _section(unit: str) -> dict:
    """모든 절의 공통 골격 — 실패는 실패로 보이게(available=False + reason)."""
    return {"available": False, "reason": None, "unit": unit}


def _query(path: Path, missing: str, run: Callable[[sqlite3.Connection], dict]) -> dict:
    """원장 하나를 열어 ``run`` 을 돌리고, 부재·오류를 사유 문자열로 되돌린다.

    ``run`` 이 채운 dict 를 그대로 반환한다. 예외를 삼켜 빈 결과를 '없음'으로 위장하지
    않는다 — 실패 사유가 리포트에 그대로 실린다.
    """
    if not path.exists():
        return {"available": False, "reason": f"{missing}: {path.name} 없음(봇 미가동?)"}
    try:
        connection = _ro(path)
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"{missing} 열기 실패: {exc}"}
    try:
        return run(connection)
    except (sqlite3.Error, ValueError) as exc:
        return {"available": False, "reason": f"{missing} 읽기 실패: {exc}"}
    finally:
        connection.close()


def account_reconciliation_section(runtime_db: Path) -> dict:
    """Reconcile current cash and quantities in ONE read transaction.

    This is a current ledger integrity check, never a historical account-day return.
    Net close-fill P&L already allocates entry fees/funding; summing it and charging
    those costs again would double count. Use gross fills and settlement events.
    Mark-to-market equity needs a separately aligned price snapshot and is unavailable
    here; ``last_equity`` is an older reducer checkpoint, not a current mark.
    """
    def run(connection: sqlite3.Connection) -> dict:
        connection.execute("BEGIN")
        started = datetime.now(timezone.utc).isoformat()
        account = connection.execute(
            "SELECT seed_equity, cash_balance, realized_pnl, fees_paid, funding_pnl "
            "FROM shadow_account_state WHERE singleton_id = 1"
        ).fetchone()
        if account is None:
            raise ValueError("shadow account state is unavailable")

        def finite(value: Any, name: str) -> float:
            values = _numbers([value])
            if not values:
                raise ValueError(f"non-finite or missing {name}")
            return values[0]

        def aware_time(value: Any, name: str) -> datetime:
            if not isinstance(value, str):
                raise ValueError(f"missing {name}")
            moment = datetime.fromisoformat(value)
            if moment.tzinfo is None or moment.utcoffset() is None:
                raise ValueError(f"naive {name}")
            return moment

        state = {key: finite(account[key], key) for key in account.keys()}
        # Read raw rows: SQLite SUM silently ignores NULL, which would turn an
        # incomplete ledger into a plausible zero. Preserve that as unavailable.
        fills = connection.execute(
            "SELECT position_id, action, quantity, realized_pnl, fee_quote, observed_at "
            "FROM shadow_account_fills"
        ).fetchall()
        settlements = connection.execute(
            "SELECT position_id, funding_amount, observed_at FROM shadow_funding_settlements"
        ).fetchall()
        positions = connection.execute(
            "SELECT position_id, quantity FROM shadow_account_positions"
        ).fetchall()
        gross = math.fsum(finite(row["realized_pnl"], "fill.realized_pnl") for row in fills)
        fees = math.fsum(finite(row["fee_quote"], "fill.fee_quote") for row in fills)
        expected_cash = math.fsum((state["seed_equity"], gross, -fees))
        tolerance = max(1e-8, abs(state["seed_equity"]) * 1e-12)
        quantity_parts: dict[str, list[float]] = {}
        entry_quantities: dict[str, list[float]] = {}
        last_close: dict[str, datetime] = {}
        close_fills = 0
        for row in fills:
            pid = row["position_id"]
            if not isinstance(pid, str) or not pid:
                raise ValueError("fill position_id is unavailable")
            quantity = finite(row["quantity"], "fill.quantity")
            if quantity <= 0:
                raise ValueError("fill quantity must be positive")
            action = row["action"]
            if action in ("entry", "add"):
                sign = 1
                entry_quantities.setdefault(pid, []).append(quantity)
            elif action in ("reduce", "protect"):
                sign = -1
                close_fills += 1
                observed = aware_time(row["observed_at"], "close.observed_at")
                last_close[pid] = max(observed, last_close.get(pid, observed))
            else:
                raise ValueError(f"unsupported fill action: {action}")
            quantity_parts.setdefault(pid, []).append(sign * quantity)
        actual = {}
        for row in positions:
            quantity = finite(row["quantity"], "position.quantity")
            if quantity <= 0:
                raise ValueError("open position quantity must be positive")
            actual[row["position_id"]] = quantity
        mismatches = []
        closed_positions: set[str] = set()
        for pid in sorted(set(quantity_parts) | set(actual)):
            expected = math.fsum(quantity_parts.get(pid, ()))
            quantity_tolerance = max(1e-12, math.fsum(entry_quantities.get(pid, ())) * 1e-10)
            residual = actual.get(pid, 0.0) - expected
            if abs(residual) > quantity_tolerance or expected < -quantity_tolerance:
                mismatches.append({"position_id": pid, "residual": residual,
                                   "expected": expected, "actual": actual.get(pid, 0.0)})
            elif pid in entry_quantities and pid not in actual:
                closed_positions.add(pid)
        funding_parts, reversed_parts = [], []
        for row in settlements:
            pid = row["position_id"]
            if pid not in entry_quantities:
                raise ValueError("funding position has no entry evidence")
            amount = finite(row["funding_amount"], "funding_amount")
            observed = aware_time(row["observed_at"], "funding.observed_at")
            # effect_store's full-close correction reverses funding observed
            # AFTER a backdated close, preserving its source row for audit.
            # Match that observed_at contract, not settlement_grid/available_at.
            if pid in closed_positions and observed > last_close[pid]:
                reversed_parts.append(amount)
            else:
                funding_parts.append(amount)
        funding = math.fsum(funding_parts)
        residuals = {
            "cash": state["cash_balance"] - expected_cash,
            "realized_pnl": state["realized_pnl"] - gross,
            "fees_paid": state["fees_paid"] - fees,
            "funding_pnl": state["funding_pnl"] - funding,
        }
        reconciled = all(abs(value) <= tolerance for value in residuals.values()) and not mismatches
        return {
            "available": True,
            "reason": None if reconciled else "ledger reconciliation mismatch",
            "unit": "account quote currency",
            "schema": "account_reconciliation.v1",
            "scope": "current_committed_ledger_snapshot",
            "read_started_at": started,
            "read_completed_at": datetime.now(timezone.utc).isoformat(),
            "historical_as_of": None,
            "reconciled": reconciled,
            "cash_tolerance": tolerance,
            "residuals": residuals,
            "quantity_mismatches": mismatches,
            "state": state,
            "fill_gross_pnl": gross,
            "fill_fees": fees,
            "settlement_funding": funding,
            "funding_reversed_after_close": math.fsum(reversed_parts),
            "funding_reversed_row_count": len(reversed_parts),
            "expected_cash_balance": expected_cash,
            "cash_including_funding": state["cash_balance"] + state["funding_pnl"],
            "fill_count": len(fills),
            "close_fill_count": close_fills,
            "fully_closed_position_count": len(closed_positions),
            "open_position_count": len(positions),
            "equity": None,
            "equity_reason": "aligned current position marks unavailable",
            "coverage": "stored fills, settlements and current account only; no market-path proof",
            "definition": {
                "cash_balance": "seed_equity + sum(fill.realized_pnl) - sum(fill.fee_quote)",
                "equity": "cash_balance + funding_pnl + aligned_unrealized_pnl",
                "close_net_pnl": "already allocates entry fees and funding; not added to cash again",
                "settlements": "native shadow funding minus post-close observed reversals; unsupported types not assumed zero",
            },
        }
    return _query(runtime_db, "계좌 대사", run)


def trade_campaigns_section(runtime_db: Path, *, as_of: datetime) -> dict:
    """Actual campaign lifetime snapshots at the report clock, not day-filtered R.

    Reuse the effect store's PIT readers and existing position/campaign reducers.
    Closed immutable exit-review verdicts cannot supply today's open/partial or
    revised funding economics. No verdict, source receipt, or store is written.
    Each call replaces the mapping keyed by campaign ID; it never adds previous
    report snapshots to this one. Cash amounts/R stay per campaign, not pooled
    across potentially different quote assets or mixed coverage.
    """
    out = {
        **_section("campaign lifetime cash / deployed risk; closed-slice allocated R"),
        "schema": "trade_campaign_attribution_report.v1",
        "as_of": as_of.isoformat(),
        "scope": "campaign_lifetime_as_of_report_generation",
        "day_filtered": False,
        "campaigns": {},
        "campaign_count": None,
        "attributed_campaign_count": None,
        "unavailable_campaign_count": None,
        "settled_sample_count": None,
        "wins": None,
        "win_rate": None,
        "coverage": "unavailable",
        "coverage_counts": {},
        "state_counts": {},
        "unattributed_position_ids": None,
        "unattributed_fill_ids": None,
        "missing_producer_fields": [],
        "definition": {
            "campaign_net_r": "actual cumulative net cash / unique ENTRY+ADD fill initial risk",
            "closed_slice_net_r": "known funding-complete exit net / exit allocated initial risk",
            "sample": "one fully covered settled campaign; never one rung, fill, position or report read",
            "unrealized_mtm": "not included",
            "position_context": "existing attribute_position, economics-only records=(); no new exit verdict",
        },
    }

    def run(connection: sqlite3.Connection) -> dict:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("campaign report cutoff must be timezone-aware")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"trade_campaigns_v1", "inventory_layers_v1", "layer_fill_attributions_v1", "campaign_cash_events_v1"}
        if required - tables:
            return {"available": False, "reason": "missing_campaign_tables: " + ", ".join(sorted(required-tables))}
        reader = SqliteEffectStore(runtime_db, initialize=False, read_only=True)
        try:
            sources = reader.read_trade_campaigns(as_of=as_of)
            fills = reader.read_shadow_fills(as_of=as_of)
        finally:
            reader.close()

        # Normalize repeated deliveries, not economics. Different content under
        # one physical fill ID cannot be resolved by picking whichever came last.
        unique_fills = {}
        for fill in fills:
            if fill.event_id in unique_fills and unique_fills[fill.event_id] != fill:
                raise ValueError("conflicting duplicate physical fill")
            unique_fills[fill.event_id] = fill
        grouped = {}
        for fill in unique_fills.values():
            grouped.setdefault(fill.position_id, []).append(fill)
        campaigns, errors, parent_owners = {}, {}, {}
        missing_fields = set()
        for source in sources:
            campaign_id = source["trade_campaign_id"]
            if not isinstance(campaign_id, str) or not campaign_id:
                raise ValueError("campaign identity unavailable")
            if campaign_id in campaigns and campaigns[campaign_id] != source:
                errors[campaign_id] = "conflicting campaign snapshots at one cutoff"
            campaigns[campaign_id] = source
            for name in ("signed_funding_cash", "funding_complete", "order_coverage_complete", "pending_order_ids"):
                if name not in source:
                    missing_fields.add("campaign." + name)
            for layer in source["layers"]:
                parent_owners.setdefault(layer["parent_position_id"], set()).add(campaign_id)
                if "fill_allocations" not in layer:
                    missing_fields.add("layers[*].fill_allocations")
        for owners in parent_owners.values():
            if len(owners) > 1:
                for campaign_id in owners:
                    errors[campaign_id] = "physical parent belongs to multiple campaigns"

        # Exactly one call to the existing reducer for each recorded parent;
        # empty prepared layers also remain represented. No mirrored R formula.
        positions = {}
        for parent, owners in parent_owners.items():
            try:
                positions[parent] = attribute_position(position_id=parent, records=(), fills=tuple(grouped.get(parent, ())))
            except (ValueError, TypeError, ArithmeticError) as exc:
                for campaign_id in owners:
                    errors[campaign_id] = f"position attribution unavailable: {exc}"
        rows, successful = {}, []
        for campaign_id, source in sorted(campaigns.items()):
            try:
                if campaign_id in errors:
                    raise ValueError(errors[campaign_id])
                parents = sorted({layer["parent_position_id"] for layer in source["layers"]})
                attribution = aggregate_trade_campaign_economics(
                    tuple(positions[parent] for parent in parents), source["layers"], campaign=source,
                    fills=tuple(fill for parent in parents for fill in grouped.get(parent, ())), as_of=as_of,
                )
                payload = asdict(attribution)
                payload.update(as_of=as_of.isoformat(), available=True, symbol=source.get("symbol"))
                rows[campaign_id] = payload
                successful.append(attribution)
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                rows[campaign_id] = {
                    "trade_campaign_id": campaign_id, "as_of": as_of.isoformat(), "available": False,
                    "reason": f"{type(exc).__name__}: {exc}", "coverage": "unavailable",
                    "net_cash": None, "campaign_net_r": None, "closed_slice_net_r": None, "sample_count": None,
                }
        unattributed = sorted(set(grouped)-set(parent_owners))
        complete_read = len(successful) == len(campaigns) and not unattributed
        samples = sum(item.sample_count for item in successful) if complete_read else None
        wins = sum(item.is_win is True for item in successful) if samples else None
        coverage_counts, state_counts = {}, {}
        for row in rows.values():
            _bump(coverage_counts, row["coverage"])
        for item in successful:
            _bump(state_counts, item.state)
        complete = complete_read and all(item.coverage == "complete" for item in successful)
        return {
            "available": bool(successful) or (not campaigns and not unattributed),
            "reason": None if complete else "campaign attribution or source coverage incomplete",
            "campaigns": rows, "campaign_count": len(campaigns), "attributed_campaign_count": len(successful),
            "unavailable_campaign_count": len(campaigns)-len(successful),
            "settled_sample_count": samples, "wins": wins, "win_rate": wins/samples if samples else None,
            "coverage": "complete" if complete else "partial" if successful else "unavailable",
            "coverage_counts": coverage_counts, "state_counts": state_counts,
            "unattributed_position_ids": unattributed,
            "unattributed_fill_ids": sorted(fill.event_id for parent in unattributed for fill in grouped[parent]),
            "missing_producer_fields": sorted(missing_fields),
        }

    try:
        out.update(_query(runtime_db, "campaign 원장", run))
    except (KeyError, TypeError, ArithmeticError, ApprovalConflict) as exc:
        out.update(available=False, reason=f"campaign source contract unavailable: {type(exc).__name__}: {exc}")
    return out


def campaign_lineage_section(runtime_db: Path, learning_db: Path, risk_db: Path, *, as_of: datetime) -> dict:
    """Existing 09 join for recorded campaign parents; rows are not trade samples."""
    out = {**_section("sealed campaign decision → original Risk/manage → actual effect/fill"),
        "as_of": as_of.isoformat(), "scope": "recorded_campaign_parent_lifetime",
        "schema": "campaign_lineage_report.v1", "manifest_count": None,
        "status_counts": {}, "manifests": [], "source_status": {},
        "definition": "provenance rows only; never a win-rate denominator or atomic cross-database snapshot"}
    try:
        if not runtime_db.is_file():
            raise FileNotFoundError(runtime_db)
        journal = CampaignManagementJournal(runtime_db, clock=lambda: as_of, read_only=True)
        records = journal.records_with_inputs(as_of=as_of)
        parents = {p.position_id for snapshot, _ in records for p in snapshot.view.parents}
        effects = SqliteEffectStore(runtime_db, initialize=False, read_only=True)
        try:
            all_traces = effects.read_execution_traces(as_of=as_of)
            parents.update(t.position_id for t in all_traces if t.campaign_dispatch_ref is not None)
            traces = tuple(t for t in all_traces if t.position_id in parents)
            dispositions = effects.read_post_risk_dispositions(as_of=as_of)
        finally:
            effects.close()
        source_status = {"campaign": "available", "execution": "available"}
        manages, risks = (), ()
        try:
            manages = tuple(r for r in SqliteDecisionJournal(learning_db, read_only=True).records(as_of=as_of)
                            if r.position_id in parents)
            source_status["manage"] = "available"
        except (OSError, sqlite3.Error, ValueError, DecisionJournalConflict) as exc:
            source_status["manage"] = f"unavailable: {type(exc).__name__}: {exc}"
        try:
            intent_ids = {t.source_intent_id for t in traces if t.source_intent_id is not None}
            risks = tuple(r for r in SqliteRiskDecisionStore(risk_db, read_only=True).records()
                          if r.position_id in parents or r.intent_id in intent_ids)
            source_status["risk"] = "available"
        except (OSError, sqlite3.Error, ValueError) as exc:
            source_status["risk"] = f"unavailable: {type(exc).__name__}: {exc}"
        manifests = build_join_closure_manifests(as_of=as_of, campaign_records=records,
            execution_traces=traces, manage_records=manages, risk_records=risks,
            post_risk_dispositions=dispositions)
        counts = {}
        for item in manifests:
            _bump(counts, item.closure_status.value)
        out.update(available=True, reason=None if all(v == "available" for v in source_status.values())
            else "some decision sources are unavailable; gaps remain explicit",
            manifest_count=len(manifests), status_counts=counts,
            manifests=[{**asdict(item), "as_of": item.as_of.isoformat(),
                        "semantic_digest": item.semantic_digest} for item in manifests], source_status=source_status)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, ApprovalConflict) as exc:
        out.update(available=False, reason=f"campaign lineage unavailable: {type(exc).__name__}: {exc}")
    return out


def _numbers(values: Iterable[Any]) -> list[float]:
    """유한한 수치만 남긴다 (None·bool·NaN·inf 제거)."""
    out: list[float] = []
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out.append(number)
    return out


def _median(values: Sequence[float]) -> Optional[float]:
    return round(statistics.median(values), 6) if values else None


def _mean(values: Sequence[float]) -> Optional[float]:
    return round(statistics.fmean(values), 6) if values else None


def _ratio(numerator: int, denominator: int) -> Optional[float]:
    """div0 안전 — 분모 0 은 0.0 이 아니라 None(미정의)이다."""
    return round(numerator / denominator, 6) if denominator else None


def _census(counts: Mapping[str, int], *, top: Optional[int] = None) -> list[dict]:
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if top is not None:
        ordered = ordered[:top]
    return [{"code": code, "count": count} for code, count in ordered]


def _bump(counts: dict[str, int], code: str, by: int = 1) -> None:
    counts[code] = counts.get(code, 0) + by


def _loads(raw: Any) -> Optional[dict]:
    """JSON 텍스트 → dict. 손상은 None (호출부가 ``unreadable`` 로 센다)."""
    if not isinstance(raw, (str, bytes)):
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def previous_kst_day(now: Optional[datetime] = None) -> date:
    """기본 대상일 = 어제(KST). 00:05 KST 실행이 '방금 끝난 하루'를 집계하도록."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return kst_calendar_day(moment) - timedelta(days=1)


def _labels() -> dict[str, Mapping[str, str]]:
    """한국어 라벨 사전 — SSOT 는 ``scripts/ops/desk_data.py``(복제 금지).

    가져오지 못하면 빈 사전을 쓰고 **코드 원문을 그대로** 표시한다(desk_data 자신의 규칙:
    "사전에 없는 코드는 원문 그대로 — 라벨 미등록이 숨김 사유가 되지 않는다").
    """
    ops = str(PROJECT_ROOT / "scripts" / "ops")
    if ops not in sys.path:
        sys.path.insert(0, ops)
    try:
        import desk_data  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 — 라벨은 표시 편의지 데이터가 아니다
        return {"gate": {}, "action": {}, "situation": {}, "sizing": {}}
    return {
        "gate": getattr(desk_data, "GATE_REASON_KR", {}),
        "action": getattr(desk_data, "ACTION_KR", {}),
        "situation": getattr(desk_data, "SITUATION_KR", {}),
        "sizing": getattr(desk_data, "_SIZING_OUTCOME_KR", {}),
    }


def _weapon_states() -> dict:
    """무기 → 상태(ACTIVE / PASSIVE_OBSERVE / DISABLED_MAINTENANCE).

    SSOT = 무기 매니페스트(``auto_trade.app.composition.discover_weapon_manifests``). 순수
    코드 임포트라 스토어·네트워크를 건드리지 않는다. 임포트 불가 시 상태는 ``미확인``이며,
    무기별 성적 자체는 원장만으로 계속 나온다(상태 축만 비어 있다).
    """
    src = str(PROJECT_ROOT / "00_auto_trade" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from auto_trade.app.composition import discover_weapon_manifests
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"무기 매니페스트 임포트 실패: {exc}", "states": {}}
    try:
        manifests = discover_weapon_manifests()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"무기 매니페스트 조립 실패: {exc}", "states": {}}
    return {
        "available": True,
        "reason": None,
        "states": {
            str(manifest.spec.strategy_id): str(manifest.spec.state.name)
            for manifest in manifests
        },
    }


# ── 절 1. 체결(07) — 진입 수 · drift · 슬리피지 ────────────────────────────────────────


def _summarize_fill_rows(
    rows: Sequence[sqlite3.Row], *, is_target: Callable[[sqlite3.Row], bool]
) -> dict:
    """Summarize fill actions and position closure state once for every consumer.

    Rows before the target window are intentionally retained: they reconstruct the quantity that
    a reduce/protect fill acts on.  Counts and drift/slippage samples include target rows only.
    """
    by_action: dict[str, int] = {}
    drifts: list[float] = []
    slippages: list[float] = []
    remaining: dict[str, float] = {}
    partial_closing_fills = 0
    full_closing_fills = 0
    unclassified_closing_fills = 0
    unknown_action_rows = 0
    positions_closed: set[str] = set()
    partially_reduced_in_window: set[str] = set()
    target_rows = 0
    for row in rows:
        action = str(row["action"] or "unknown")
        position_id = str(row["position_id"] or "")
        quantities = _numbers([row["quantity"]])
        quantity = quantities[0] if quantities and quantities[0] > 0.0 else None
        target = is_target(row)
        if target:
            target_rows += 1
            _bump(by_action, action)
            if action in ("entry", "add"):
                drifts.extend(_numbers([row["fill_risk_drift"]]))
            slippages.extend(_numbers([row["slippage_bps"]]))
            if action not in ("entry", "add", "reduce", "protect"):
                unknown_action_rows += 1
        if not position_id or quantity is None:
            if target and action in ("reduce", "protect"):
                unclassified_closing_fills += 1
            continue
        if action in ("entry", "add"):
            remaining[position_id] = remaining.get(position_id, 0.0) + quantity
            continue
        if action not in ("reduce", "protect"):
            continue
        before = remaining.get(position_id)
        if before is None or before <= 0.0:
            if target:
                unclassified_closing_fills += 1
            continue
        after = max(0.0, before - quantity)
        remaining[position_id] = after
        tolerance = max(1e-12, before * 1e-9)
        if after <= tolerance:
            partially_reduced_in_window.discard(position_id)
            if target:
                full_closing_fills += 1
                positions_closed.add(position_id)
        elif target:
            partial_closing_fills += 1
            partially_reduced_in_window.add(position_id)

    partially_closed_open_positions = sum(
        1
        for position_id in partially_reduced_in_window
        if remaining.get(position_id, 0.0) > 1e-12
    )
    return {
        "rows": target_rows,
        "entries": by_action.get("entry", 0),
        "adds": by_action.get("add", 0),
        "reduces": by_action.get("reduce", 0),
        "protects": by_action.get("protect", 0),
        "closing_fills": by_action.get("reduce", 0) + by_action.get("protect", 0),
        "partial_closing_fills": partial_closing_fills,
        "full_closing_fills": full_closing_fills,
        "unclassified_closing_fills": unclassified_closing_fills,
        "unknown_action_rows": unknown_action_rows,
        "positions_closed": len(positions_closed),
        "fully_closed_positions": len(positions_closed),
        "partially_closed_open_positions": partially_closed_open_positions,
        "by_action": _census(by_action),
        "fill_risk_drift": {
            "n": len(drifts),
            "median": _median(drifts),
            "mean": _mean(drifts),
            "max": round(max(drifts), 6) if drifts else None,
            "reason": None if drifts else "진입/추가 체결에 drift 기록 없음",
        },
        "slippage_bps": {
            "n": len(slippages),
            "median": _median(slippages),
            "reason": None if slippages else "체결에 슬리피지 기록 없음",
        },
    }


def fills_section(runtime_db: Path, kst_day: str) -> dict:
    """그 날 체결된 행 — 진입/추가/청산 건수 + 체결 리스크 drift·슬리피지 중앙값.

    ``fill_risk_drift`` = 계획한 리스크 대비 **실제 체결이 짊어진** 리스크 배수(진입/추가
    체결에만 존재). 1.0 이면 계획대로 들어갔다는 뜻이고, 클수록 스톱까지의 거리가 계획보다
    벌어진 채 들어갔다는 뜻이다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("체결(행)")
        day = _kst_day_expr("observed_at")
        rows = connection.execute(
            "SELECT event_id, position_id, action, quantity, observed_at, "
            "fill_risk_drift, slippage_bps, "  # noqa: S608 — 자리표시자만 보간
            f"{day} AS kst_day FROM shadow_account_fills "
            f"WHERE {day} <= ? ORDER BY datetime(observed_at), event_id",
            (kst_day,),
        ).fetchall()
        summary = _summarize_fill_rows(
            rows,
            is_target=lambda row: str(row["kst_day"] or "") == kst_day,
        )
        out.update({
            "available": True,
            "reason": None if summary["rows"] else "이 날 체결 없음",
            **summary,
        })
        return out

    return _query(runtime_db, "체결 원장", run)


_FUNNEL_LEG_STATES = tuple(state.value for state in LegState)
_FUNNEL_LEG_STATE_LABELS = {
    "waiting": "대기",
    "approaching": "접근",
    "armed": "무장",
    "intent_emitted": "의도 발행",
    "risk_denied": "리스크 거절",
    "approved": "승인",
    "submission_pending": "제출 대기",
    "working": "주문 대기",
    "partially_filled": "부분 체결",
    "filled": "체결",
    "cancel_pending": "취소 대기",
    "cancelled": "취소",
    "rejected": "주문 거절",
    "invalidated": "무효화",
    "expired": "만료",
    "protective_reconcile_required": "보호 정합 필요",
}


def scenario_leg_section(runtime_db: Path, start: datetime, end: datetime) -> dict:
    """04 scenarios and 05 leg lifecycle state inside an explicit point-in-time window."""
    if any(moment.tzinfo is None or moment.utcoffset() is None for moment in (start, end)):
        raise ValueError("start and end must be timezone-aware")

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("leg(행)")
        rows = connection.execute(
            "SELECT s.scenario_id, l.runtime_json FROM scenarios s "
            "JOIN scenario_legs l ON l.scenario_id = s.scenario_id "
            "WHERE datetime(s.created_at) >= datetime(?) AND datetime(s.created_at) < datetime(?)",
            (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()),
        ).fetchall()
        by_state = {state: 0 for state in _FUNNEL_LEG_STATES}
        scenarios: set[str] = set()
        unparsable = 0
        unknown_states: dict[str, int] = {}
        for row in rows:
            scenarios.add(str(row["scenario_id"]))
            try:
                state = str((json.loads(row["runtime_json"] or "{}") or {}).get("state") or "")
            except (TypeError, ValueError):
                unparsable += 1
                continue
            if not state:
                unparsable += 1
                continue
            if state not in by_state:
                unparsable += 1
                _bump(unknown_states, state)
                continue
            by_state[state] += 1
        out.update({
            "available": True,
            "reason": None if rows else "이 창에 생성된 시나리오 없음",
            "legs": len(rows),
            "scenarios": len(scenarios),
            "by_state": by_state,
            "unparsable_legs": unparsable,
            "unknown_states": _census(unknown_states),
        })
        return out

    return _query(runtime_db, "시나리오 원장", run)


def funnel_fills_section(runtime_db: Path, start: datetime, end: datetime) -> dict:
    """07 ENTRY/ADD and closure axes for an arbitrary window using the daily fill arithmetic."""
    if any(moment.tzinfo is None or moment.utcoffset() is None for moment in (start, end)):
        raise ValueError("start and end must be timezone-aware")

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("체결(행)")
        columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(shadow_account_fills)")
        }
        drift_sql = "fill_risk_drift" if "fill_risk_drift" in columns else "NULL"
        slippage_sql = "slippage_bps" if "slippage_bps" in columns else "NULL"
        start_iso = start.astimezone(timezone.utc).isoformat()
        end_iso = end.astimezone(timezone.utc).isoformat()
        rows = connection.execute(
            "SELECT event_id, position_id, action, quantity, observed_at, "
            f"{drift_sql} AS fill_risk_drift, {slippage_sql} AS slippage_bps, "
            "CASE WHEN datetime(observed_at) >= datetime(?) "
            "AND datetime(observed_at) < datetime(?) THEN 1 ELSE 0 END AS in_window "
            "FROM shadow_account_fills WHERE datetime(observed_at) < datetime(?) "
            "ORDER BY datetime(observed_at), event_id",
            (start_iso, end_iso, end_iso),
        ).fetchall()
        summary = _summarize_fill_rows(rows, is_target=lambda row: bool(row["in_window"]))
        out.update({
            "available": True,
            "reason": None if summary["rows"] else "이 창에 체결 없음",
            **summary,
        })
        return out

    return _query(runtime_db, "체결 원장", run)


# ── 절 2. 청산 복기(09) — 승률 · E[R] · payoff · 실현 R 분포 ─────────────────────────


def _r_bucket(value: float) -> str:
    """실현 R 을 _R_BUCKETS 의 [low, high) 구간 하나에 넣는다 (경계는 하한 포함)."""
    for name, low, high in _R_BUCKETS:
        if low is not None and value < low:
            continue
        if high is not None and value >= high:
            continue
        return name
    return _R_BUCKETS[-1][0]


def outcomes_section(learning_db: Path, kst_day: str, *, as_of: Optional[datetime] = None) -> dict:
    """그 날 **종결된** 포지션의 성적 — 봇이 남긴 ``realized_net_r`` 의 인용·합산.

    * ``win_rate`` = ``realized_net_r > 0`` 인 비율 (R 값이 있는 행만 분모).
    * ``expected_r`` = 그 날 실현 R 의 평균 = **표본 E[R]**(미래 기대값의 추정이 아니다).
    * ``payoff`` = 평균 이익 R / |평균 손실 R| — 손실이 0건이면 정의되지 않으므로 ``None``.
    """

    cutoff = as_of or datetime.now(timezone.utc)

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("종결 포지션(행)")
        overlays: dict[str, dict] = {}
        capture_read_error = None
        try:
            overlays = {
                p["position_id"]: p for p in read_reviews_with_cash_capture(learning_db, as_of=cutoff)
                if p.get("capture_metric_version") == "cash_capture.v2"
            }
        except (sqlite3.Error, ValueError, KeyError, TypeError, IndexError, ExitReviewConflict) as exc:
            capture_read_error = f"{type(exc).__name__}: {exc}"
        day = _kst_day_expr("closed_at")
        rows = connection.execute(
            "SELECT position_id, verdict, regret_kind, realized_net_r, payload_json "  # noqa: S608
            f"FROM exit_reviews WHERE {day} = ?",
            (kst_day,),
        ).fetchall()
        realized = _numbers([row["realized_net_r"] for row in rows])
        wins = [value for value in realized if value > 0.0]
        losses = [value for value in realized if value < 0.0]
        buckets = {name: 0 for name, _, _ in _R_BUCKETS}
        for value in realized:
            buckets[_r_bucket(value)] += 1

        verdicts: dict[str, int] = {}
        regrets: dict[str, int] = {}
        channels: dict[str, int] = {}
        legacy_captures: list[float] = []
        captures: list[float] = []
        terminal_cash: list[float] = []
        cash_by_asset: dict[str, list[float]] = {}
        capture_metric_versions: dict[str, int] = {}
        capture_unavailable_reasons: dict[str, int] = {}
        capture_coverage: dict[str, int] = {}
        maes: list[float] = []
        holds: list[float] = []
        capture_field_absent = 0
        mae_field_absent = 0
        capture_negative_causes: dict[str, int] = {}
        capture_policy_versions: dict[str, int] = {}
        capture_formula_mismatches = 0
        by_strategy: dict[str, dict] = {}
        unreadable_payloads = 0
        for row in rows:
            _bump(verdicts, str(row["verdict"] or "unknown"))
            _bump(regrets, str(row["regret_kind"] or "unknown"))
            payload = _loads(row["payload_json"])
            if payload is None:
                unreadable_payloads += 1
                strategy = "unattributed"
            else:
                _bump(channels, str(payload.get("exit_channel") or "unknown"))
                capture_values = _numbers([payload.get("capture_ratio")])
                if "capture_ratio" not in payload:
                    capture_field_absent += 1
                legacy_version = payload.get("capture_metric_version")
                capture_payload = dict(payload)
                overlay = overlays.get(row["position_id"])
                if overlay is not None:
                    capture_payload.update({k: overlay[k] for k in CASH_CAPTURE_KEYS if k in overlay})
                metric_version = capture_payload.get("capture_metric_version")
                _bump(capture_metric_versions, str(metric_version or "legacy_unversioned"))
                _bump(capture_coverage, str(capture_payload.get("capture_coverage") or "unproven"))
                if metric_version == "cash_capture.v2":
                    try:
                        validate_cash_capture_v2(capture_payload)
                    except (ValueError, TypeError):
                        _bump(capture_unavailable_reasons, "invalid_capture_contract")
                    else:
                        if overlay is None:
                            _bump(capture_unavailable_reasons, "capture_visibility_unproven")
                        else:
                            if capture_payload["capture_status"] == "available":
                                captures.append(capture_payload["capture_ratio"])
                            else:
                                _bump(capture_unavailable_reasons, capture_payload["capture_reason"])
                            amount = _numbers([capture_payload.get("capture_terminal_net_pnl")])
                            if amount:
                                terminal_cash.extend(amount)
                                asset = str(capture_payload.get("capture_quote_asset") or "unspecified")
                                cash_by_asset.setdefault(asset, []).extend(amount)
                elif metric_version == "cash_capture.v1":
                    # v1 proves terminal cash only. A ratio on that version is invalid,
                    # even if a malformed payload claims status='available'. A later path
                    # metric needs its own explicit interpretation/coverage contract.
                    reason = str(payload.get("capture_reason") or "capture_reason_missing")
                    if payload.get("capture_ratio") is not None:
                        reason = "unexpected_ratio_for_terminal_only_metric"
                    _bump(capture_unavailable_reasons, reason)
                    if (payload.get("capture_basis") == "position_lifecycle_net_cash_quote"
                            and payload.get("capture_coverage") == "terminal_only"
                            and payload.get("capture_status") == "unavailable"
                            and reason == "liquidatable_cash_path_not_recorded"):
                        terminal_cash.extend(_numbers([payload.get("capture_terminal_net_pnl")]))
                        cash_by_asset.setdefault("unspecified", []).extend(
                            _numbers([payload.get("capture_terminal_net_pnl")]))
                else:
                    _bump(capture_unavailable_reasons,
                          "legacy_unit_and_coverage_unproven" if not metric_version
                          else "unsupported_capture_metric_version")
                if capture_values and not legacy_version:
                    capture = capture_values[0]
                    legacy_captures.append(capture)
                    _bump(
                        capture_policy_versions,
                        str(payload.get("review_code_digest") or "legacy_unversioned"),
                    )
                    if capture < 0.0:
                        numerator_values = _numbers(
                            [payload.get("realized_net_r", row["realized_net_r"])]
                        )
                        denominator_values = _numbers([payload.get("peak_favorable_r")])
                        if (
                            numerator_values
                            and denominator_values
                            and numerator_values[0] < 0.0
                            and denominator_values[0] > 0.0
                        ):
                            expected = numerator_values[0] / denominator_values[0]
                            if math.isclose(capture, expected, rel_tol=1e-9, abs_tol=1e-12):
                                cause = "negative_realized_net_r_over_positive_peak"
                            else:
                                cause = "stored_formula_mismatch"
                                capture_formula_mismatches += 1
                        else:
                            cause = "inputs_missing_or_invalid"
                        _bump(capture_negative_causes, cause)
                if "mae_r" not in payload:
                    mae_field_absent += 1
                maes.extend(_numbers([payload.get("mae_r")]))
                holds.extend(_numbers([payload.get("holding_seconds")]))
                strategy = str(payload.get("cell_strategy_id") or "unattributed")
            cell = by_strategy.setdefault(
                strategy, {"strategy_id": strategy, "closes": 0, "wins": 0, "net_r": []}
            )
            cell["closes"] += 1
            value = _numbers([row["realized_net_r"]])
            if value:
                cell["net_r"].append(value[0])
                if value[0] > 0.0:
                    cell["wins"] += 1

        mean_win, mean_loss = _mean(wins), _mean(losses)
        payoff: Optional[float] = None
        payoff_reason: Optional[str] = None
        if not realized:
            payoff_reason = "R 이 기록된 종결 0건 — payoff 미정의"
        elif mean_loss is None or mean_loss == 0.0:
            payoff_reason = "손실 표본 0 — payoff 미정의(분모 없음)"
        elif mean_win is None:
            payoff_reason = "이익 표본 0 — payoff 미정의(분자 없음)"
        else:
            payoff = round(mean_win / abs(mean_loss), 6)
        out.update({
            "available": True,
            "reason": None if rows else "이 날 종결된 포지션 없음",
            "closes": len(rows),
            "scored": len(realized),
            "unscored": len(rows) - len(realized),
            "unreadable_payloads": unreadable_payloads,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": _ratio(len(wins), len(realized)),
            "expected_r": _mean(realized),
            "sum_net_r": round(sum(realized), 6) if realized else None,
            "mean_win_r": mean_win,
            "mean_loss_r": mean_loss,
            "payoff": payoff,
            "payoff_reason": payoff_reason,
            "r_distribution": buckets,
            "verdicts": _census(verdicts),
            "regret_kinds": _census(regrets),
            "exit_channels": _census(channels),
            "capture_ratio_median": _median(captures),
            "mae_r_median": _median(maes),
            "mae_r": {
                "n": len(maes),
                "missing": len(rows) - len(maes),
                "field_absent": mae_field_absent,
                "median": _median(maes),
                "minimum": round(min(maes), 6) if maes else None,
                "maximum": round(max(maes), 6) if maes else None,
                "unit": "EntryR",
                "missing_policy": "preserve_as_missing_never_zero_fill",
            },
            "capture_ratio": {
                "n": len(captures),
                "missing": len(rows) - len(captures),
                "field_absent": capture_field_absent,
                "median": _median(captures),
                "minimum": min(captures) if captures else None,
                "maximum": max(captures) if captures else None,
                "negative": sum(value < 0 for value in captures),
                "below_minus_one": sum(value < -1 for value in captures),
                "read_error": capture_read_error,
                "unavailable_reasons": _census(capture_unavailable_reasons),
                "coverage": _census(capture_coverage),
                "terminal_cash": {"n": len(terminal_cash), "unit": "quote currency",
                                  "sum": (math.fsum(terminal_cash)
                                          if terminal_cash and len(cash_by_asset) == 1 else None)},
                "terminal_cash_by_asset": {
                    asset: {"n": len(values), "sum": math.fsum(values)}
                    for asset, values in sorted(cash_by_asset.items())
                },
                "definition": {
                    "policy_version": CAPTURE_RATIO_POLICY_VERSION,
                    "introduced_on": CAPTURE_RATIO_INTRODUCED_ON,
                    "numerator": "terminal_net_pnl",
                    "numerator_unit": "quote currency",
                    "denominator": "peak_observed_book_taker_net_cash_when_positive",
                    "denominator_unit": "quote currency",
                    "result_unit": "ratio",
                    "negative_policy": "preserve_unclamped",
                    "policy_cohort_field": "capture_metric_version",
                },
                "policy_versions": _census(capture_metric_versions),
                "cause_note": "관측 호가와 종결 현금의 비교입니다. 관측 사이 시장 전체의 최대값은 미확인입니다.",
                "legacy_ratio": {
                    "n": len(legacy_captures),
                    "median": _median(legacy_captures),
                    "minimum": min(legacy_captures) if legacy_captures else None,
                    "maximum": max(legacy_captures) if legacy_captures else None,
                    "negative": sum(1 for value in legacy_captures if value < 0),
                    "below_minus_one": sum(1 for value in legacy_captures if value < -1),
                    "negative_causes": _census(capture_negative_causes),
                    "formula_mismatches": capture_formula_mismatches,
                    "policy_versions": _census(capture_policy_versions),
                    "basis": "BlendedR / decision-sampled EntryR; comparability unproven",
                    "use_for_capture_or_policy": False,
                },
            },
            "holding_seconds_median": _median(holds),
            "by_strategy": [
                {
                    "strategy_id": cell["strategy_id"],
                    "closes": cell["closes"],
                    "wins": cell["wins"],
                    "win_rate": _ratio(cell["wins"], len(cell["net_r"])),
                    "sum_net_r": round(sum(cell["net_r"]), 6) if cell["net_r"] else None,
                    "mean_net_r": _mean(cell["net_r"]),
                }
                for cell in sorted(
                    by_strategy.values(), key=lambda item: (-item["closes"], item["strategy_id"])
                )
            ],
        })
        return out

    return _query(learning_db, "청산 복기 원장", run)


def sample_sufficiency(learning_db: Path, kst_day: str, *, days: int = SAMPLE_SUFFICIENCY_DAYS) -> dict:
    """직전 ``days`` KST 달력일의 관측 길이와 성과 분모 — 무거래일도 0으로 포함한다.

    원장 최초 종결일 이후의 달력일을 coverage 로 삼는다. 청산 행이 있는 날만 세던 종전 방식은
    무거래일을 분모에서 지워 일별 성과와 관측 기간을 동시에 부풀렸다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("KST일")
        day = _kst_day_expr("closed_at")
        floor = (date.fromisoformat(kst_day) - timedelta(days=days - 1)).isoformat()
        rows = connection.execute(
            f"SELECT {day} AS kst_day, COUNT(*) AS closes, "  # noqa: S608
            "SUM(realized_net_r) AS net_r FROM exit_reviews "
            f"WHERE {day} >= ? AND {day} <= ? GROUP BY kst_day",
            (floor, kst_day),
        ).fetchall()
        first_row = connection.execute(
            f"SELECT MIN({day}) AS first_kst_day FROM exit_reviews WHERE {day} <= ?",  # noqa: S608
            (kst_day,),
        ).fetchone()
        observed_days = [str(row["kst_day"]) for row in rows if row["kst_day"] is not None]
        total = sum(int(row["closes"] or 0) for row in rows)
        net_rs = _numbers([row["net_r"] for row in rows])
        first_kst_day = (
            None if first_row is None or first_row["first_kst_day"] is None
            else date.fromisoformat(str(first_row["first_kst_day"]))
        )
        window_start = date.fromisoformat(floor)
        window_end = date.fromisoformat(kst_day)
        coverage_start = max(window_start, first_kst_day) if first_kst_day else None
        calendar_days = (
            (window_end - coverage_start).days + 1 if coverage_start is not None else 0
        )
        days_without_closes = max(0, calendar_days - len(observed_days))
        sum_net_r = round(sum(net_rs), 6) if net_rs else None
        insufficient = calendar_days < days or total == 0
        out.update({
            "available": True,
            "reason": None,
            "window_days": days,
            "window_from": floor,
            "window_to": kst_day,
            "calendar_days": calendar_days,
            "days_with_closes": len(observed_days),
            "days_without_closes": days_without_closes,
            "closes_in_window": total,
            "closes_per_calendar_day": (
                round(total / calendar_days, 6) if calendar_days else None
            ),
            "sum_net_r": sum_net_r,
            "mean_net_r_per_calendar_day": (
                round(sum(net_rs) / calendar_days, 6)
                if calendar_days and net_rs else None
            ),
            "insufficient": insufficient,
            "label": "표본 부족" if insufficient else "표본 충족",
            "note": (
                f"KST 달력일 {calendar_days}/{days} (무거래 {days_without_closes}일), "
                f"종결 {total}건 — 효과(개선/악화) 단정 금지"
                if insufficient
                else f"KST 달력일 {calendar_days}/{days} (무거래 {days_without_closes}일), "
                f"종결 {total}건 — 추세 언급 가능(단정은 여전히 측정 후)"
            ),
        })
        return out

    return _query(learning_db, "청산 복기 원장", run)


# ── 절 3. 06 리스크 판정 census ─────────────────────────────────────────────────────


def risk_census_section(risk_db: Path, start: datetime, end: datetime) -> dict:
    """06 판정 원장 — lane×verdict + **deny 사유 전수** + sizing_outcome.

    🔴 census 불연속(원장 docstring 인용): 증거금 예산 소진은 2026-09-03 이전엔
    ``liquidation_buffer_unavailable`` 로, 이후엔 ``margin_capacity_exhausted`` 로 기록된다.
    그 경계를 넘는 시계열은 **두 문자열을 합산**해야 연속이다. 이 리포트는 하루치라 합산하지
    않고 둘을 그대로 보여준다(합산은 소비자가 판단할 몫).
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("판정(행)")
        rows = connection.execute(
            "SELECT lane, verdict, reasons_json, sizing_outcome, strategy_id, "
            "intent_id, decision_id, scenario_id "
            "FROM risk_decisions WHERE evaluated_at >= ? AND evaluated_at < ?",
            (start.timestamp(), end.timestamp()),
        ).fetchall()
        lane_verdict: dict[str, int] = {}
        deny_reasons: dict[str, int] = {}
        sizing: dict[str, int] = {}
        by_strategy: dict[str, dict[str, int]] = {}
        intent_ids: set[str] = set()
        decision_ids: set[str] = set()
        scenario_ids: set[str] = set()
        intent_evaluations: dict[str, int] = {}
        lane_intents: dict[str, set[str]] = {}
        unreadable_reasons = 0
        for row in rows:
            lane = str(row["lane"] or "unknown")
            verdict = str(row["verdict"] or "unknown")
            intent_id = str(row["intent_id"] or "")
            decision_id = str(row["decision_id"] or "")
            scenario_id = str(row["scenario_id"] or "")
            if intent_id:
                intent_ids.add(intent_id)
                lane_intents.setdefault(lane, set()).add(intent_id)
                _bump(intent_evaluations, intent_id)
            if decision_id:
                decision_ids.add(decision_id)
            if scenario_id:
                scenario_ids.add(scenario_id)
            _bump(lane_verdict, f"{lane}_{verdict}")
            cell = by_strategy.setdefault(
                str(row["strategy_id"] or "unattributed"), {"allowed": 0, "deny": 0, "other": 0}
            )
            cell["allowed" if verdict == "allowed" else ("deny" if verdict == "deny" else "other")] += 1
            if row["sizing_outcome"]:
                _bump(sizing, str(row["sizing_outcome"]))
            if verdict == "allowed":
                continue
            try:
                reasons = json.loads(row["reasons_json"] or "[]")
            except (TypeError, ValueError):
                unreadable_reasons += 1
                continue
            if not isinstance(reasons, list):
                unreadable_reasons += 1
                continue
            for reason in reasons:
                _bump(deny_reasons, str(reason))
        allowed = sum(count for key, count in lane_verdict.items() if key.endswith("_allowed"))
        denied = sum(count for key, count in lane_verdict.items() if key.endswith("_deny"))
        out.update({
            "available": True,
            "reason": None if rows else "이 창에 06 판정 없음",
            "rows": len(rows),
            "evaluations": len(rows),
            "unique_intents": len(intent_ids),
            "unique_decisions": len(decision_ids),
            "redecisions": sum(max(0, count - 1) for count in intent_evaluations.values()),
            "unique_scenarios": len(scenario_ids),
            "missing_intent_ids": sum(1 for row in rows if not row["intent_id"]),
            "missing_scenario_ids": sum(1 for row in rows if not row["scenario_id"]),
            "allowed": allowed,
            "denied": denied,
            "entry_allowed": lane_verdict.get("entry_allowed", 0),
            "entry_deny": lane_verdict.get("entry_deny", 0),
            "add_allowed": lane_verdict.get("add_allowed", 0),
            "add_deny": lane_verdict.get("add_deny", 0),
            "entry_unique_intents": len(lane_intents.get("entry", set())),
            "add_unique_intents": len(lane_intents.get("add", set())),
            "by_lane_verdict": _census(lane_verdict),
            "deny_reasons": _census(deny_reasons),
            "deny_reason_total": sum(deny_reasons.values()),
            "unreadable_reasons": unreadable_reasons,
            "sizing_outcomes": _census(sizing),
            "by_strategy": {key: dict(value) for key, value in sorted(by_strategy.items())},
            "census_note": (
                "margin_capacity_exhausted 와 liquidation_buffer_unavailable 는 2026-09-03 "
                "이전/이후로 같은 원인을 다르게 기록한다 — 날짜를 넘는 비교는 합산 필요."
            ),
        })
        return out

    return _query(risk_db, "06 판정 원장", run)


def watch_defer_counts(watch_db: Optional[Path], start: datetime, end: datetime) -> dict:
    """05 watch 레인이 후보를 보류한 건수 — ``watch_dispositions.sqlite3`` (레그×단계×코드×시간버킷).

    ``stage='gate'`` = opportunity gate 가 INTENT 판정을 미룬 것(``allocation:*`` ·
    ``arbiter_deferred`` · ``outbox_conflict`` · ``strategy:not_entering`` ...),
    ``stage='watch'`` = watcher 자체 DEFER(``quarter_boundary_cooloff`` · ``mark_stale`` ·
    ``confirmation_no_longer_valid`` ...). 건수 = 5s 틱 단위 관측 횟수(후보 수가 아니다).
    시간버킷(UTC 정시)은 KST 일 경계(15:00Z)에 정렬되므로 창 안 버킷을 그대로 합산한다.
    원장 파일이 없으면 0 이 아니라 부재다(2026-09-06 census 코드 이전 가동분은 인메모리였다).
    """
    if watch_db is None:
        return {"available": False, "reason": "05 watch 보류 원장 경로 미지정"}
    if not watch_db.exists():
        return {
            "available": False,
            "reason": (
                f"{watch_db.name} 없음 — 2026-09-06 census 코드 이전 가동분(인메모리, 미기록). "
                "0건이 아니다."
            ),
        }

    def run(connection: sqlite3.Connection) -> dict:
        rows = connection.execute(
            "SELECT scenario_id, leg_id, symbol, strategy_id, side, stage, code, count "
            "FROM watch_dispositions WHERE bucket_start >= ? AND bucket_start < ?",
            (start.timestamp(), end.timestamp()),
        ).fetchall()
        gate: dict[str, int] = {}
        watch: dict[str, int] = {}
        events: dict[str, int] = {}
        noops: dict[str, int] = {}
        candidates: dict[tuple, int] = {}
        funnel: dict[tuple, dict[str, int]] = {}
        for row in rows:
            count = int(row["count"])
            stage = row["stage"]
            if stage == "gate":
                _bump(gate, str(row["code"]), count)
                key = (
                    str(row["symbol"]), str(row["side"]), str(row["strategy_id"]),
                    str(row["code"]),
                )
                candidates[key] = candidates.get(key, 0) + count
            elif stage == "event":
                # lifecycle facts (leg_approached / leg_armed / scenario_invalidated /
                # scenario_expired / intent_emitted) — the supply funnel per (symbol, strategy, side)
                _bump(events, str(row["code"]), count)
                cell = (str(row["symbol"]), str(row["strategy_id"]), str(row["side"]))
                _bump(funnel.setdefault(cell, {}), str(row["code"]), count)
            elif stage == "noop":
                # alive-but-not-at-band ticks (waiting_for_approach / waiting_for_confirmation …)
                _bump(noops, str(row["code"]), count)
            else:
                _bump(watch, str(row["code"]), count)
        held = sorted(candidates.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
        funnel_rows = sorted(
            (
                {"symbol": symbol, "strategy_id": strategy_id, "side": side, **codes}
                for (symbol, strategy_id, side), codes in funnel.items()
            ),
            key=lambda item: (-sum(v for k, v in item.items() if isinstance(v, int)), item["symbol"]),
        )[:12]
        return {
            "available": True,
            "reason": None if rows else "이 창에 보류 기록 없음(레그 부재 또는 전부 즉시 발행)",
            "unit": "5s 틱 관측 횟수",
            "rows": len(rows),
            "gate_holds": _census(gate),
            "watch_defers": _census(watch),
            "events": _census(events),
            "watch_noops": _census(noops),
            "funnel_by_cell": funnel_rows,
            "held_candidates": [
                {"symbol": symbol, "side": side, "strategy_id": strategy_id, "code": code,
                 "count": count}
                for (symbol, side, strategy_id, code), count in held
            ],
        }

    return _query(watch_db, "05 watch 보류 원장", run)


# ── 절 4. market_view (노출 예산 · 선택 상태 · 05 후보 보류) ─────────────────────────


def _observation_history_window(
    connection: sqlite3.Connection, start: datetime, end: datetime,
) -> list[sqlite3.Row]:
    """All frame revisions observed in [start,end) and known strictly before end.

    This census counts rows, not latest projections. Legacy unknown physical
    clocks use captured-at; written but unsealed rows are never counted.
    """
    with observation_read_snapshot(connection) as cursor:
        columns = {row["name"] for row in cursor.execute(
            "PRAGMA table_info(observation_snapshots)"
        )}
        clocks = {"written_at", "visible_at"} & columns
        if clocks and len(clocks) != 2:
            raise sqlite3.DatabaseError("unsupported partial observation knowledge-clock schema")
        clause, _ = _observation_visibility(None, has_clocks=bool(clocks))
        clause += " AND observed_at>=? AND observed_at<? AND captured_at<?"
        args = (start.timestamp(), end.timestamp(), end.timestamp())
        if clocks:
            clause += " AND (written_at IS NULL OR written_at<?) AND (visible_at IS NULL OR visible_at<?)"
            args += (end.timestamp(), end.timestamp())
        return cursor.execute(
            "SELECT * FROM observation_snapshots WHERE " + clause, args,
        ).fetchall()


def _observation_count_units(rows: Sequence[sqlite3.Row]) -> dict:
    unique = len({(row["symbol"], row["observed_at"]) for row in rows})
    return {
        "count_unit": "observation_frame_revision_rows",
        "unique_observations": unique,
        "extra_revisions": len(rows) - unique,
        "knowledge_cutoff": "strictly_before_window_end",
    }


def market_view_section(
    snapshots_db: Path, start: datetime, end: datetime, *, watch_db: Optional[Path] = None
) -> dict:
    """관측 스냅샷에 durable 하게 남은 ``market_view`` 상태 + 05 watch 레인의 후보별 보류 census.

    ``candidate_defer_counts`` 는 2026-09-06 부터 ``watch_dispositions.sqlite3``
    (``learn/watch_disposition`` — ``app/ticks.py`` 가 watch 틱마다 레그×단계×코드×시간버킷으로
    upsert) 에서 읽는다. 그 전에는 ``WatchTickReport.defer_codes`` 인메모리에만 있어 "미기록"으로
    적었고, 실제로 유일한 armed 레그가 (S07 이 폐기한) ``market_view:not_selected`` 로 3.5h
    보류된 것을 어떤 표면도 보지 못했다. 원장이 없으면(구 코드로 가동·파일 부재) 여전히 0 이 아니라 부재를 적는다.
    **조건부 입력이 실제로 읽을 수 있었던 비율**(``inputs_active``)과 상대강도 순위 분포는 스냅샷
    원장에서 낸다. S07(R4 §2-c): 3심볼 선별 규칙이 폐기돼 "방향 유니버스"는 더 이상 존재하지 않는다
    — 대신 06 이 조건부 분포 입력으로 소비하는 **순위 자체**를 센다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("관측 스냅샷(행)")
        rows = _observation_history_window(connection, start, end)
        recorded = 0
        active = 0
        unreadable = 0
        bias: dict[str, int] = {}
        reasons: dict[str, int] = {}
        top_ranked: dict[str, int] = {}
        anchors: dict[str, int] = {}
        for row in rows:
            raw = row["market_view_json"]
            if raw is None:
                continue
            recorded += 1
            view = _loads(raw)
            if view is None:
                unreadable += 1
                continue
            _bump(bias, str(view.get("btc_bias") or "unknown"))
            # S07 검수 (safety F12): rows written BEFORE the cutover carry the retired key
            # ``selection_active`` for the same fact (the anchor was present and a peer was
            # rankable). Reading only the new key scored every pre-cutover row as inactive, which
            # dropped this section's own gate below its floor for any window that straddles the
            # change — a measurement artefact reported as a degradation. Both keys, one meaning.
            if view.get("inputs_active") is True or view.get("selection_active") is True:
                active += 1
                _bump(anchors, str(view.get("anchor_symbol") or "unknown"))
                ranks = view.get("rs_rank") or {}
                if isinstance(ranks, dict) and ranks:
                    # 어떤 심볼이 얼마나 자주 최상위 상대강도였나 — 폐기된 "롱 유니버스" 대신
                    # 실제로 06 에 들어가는 READING 의 분포다.
                    strongest = min(ranks.items(), key=lambda kv: (kv[1], kv[0]))[0]
                    _bump(top_ranked, str(strongest))
            for reason in view.get("reasons") or []:
                _bump(reasons, str(reason))
        out.update({
            "available": True,
            "reason": None if rows else "이 창에 관측 스냅샷 없음",
            "snapshots": len(rows),
            **_observation_count_units(rows),
            "with_market_view": recorded,
            "without_market_view": len(rows) - recorded,
            "unreadable": unreadable,
            "inputs_active": active,
            "inputs_active_rate": _ratio(active, recorded - unreadable),
            "btc_bias": _census(bias),
            "inactive_reasons": _census(reasons),
            "top_relative_strength": _census(top_ranked, top=8),
            "anchor": _census(anchors, top=4),
            "candidate_defer_counts": watch_defer_counts(watch_db, start, end),
        })
        return out

    return _query(snapshots_db, "관측 스냅샷 원장", run)


# ── 절 5. 관리(08) 액션 실행률 + 정책 버전 코호트 ──────────────────────────────────


def manage_section(learning_db: Path, kst_day: str) -> dict:
    """그 날 관리 판정의 액션·상황 분포 + ``MANAGE_POLICY_VERSION`` 코호트.

    액션/상황은 ``manage_decisions.record_json`` 의 ``$.action`` / ``$.situation``
    (표현식 인덱스와 **같은 식**으로 질의 — ``iif(json_valid(...))`` 포함).

    정책 버전은 ``manage_decisions`` 에는 없다(``manage/journal._record_payload`` 키 집합 —
    실코드 확인). durable 하게 남는 자리는 ``decision_contexts`` 뿐이라 거기서 읽는다:
    ``context_encoding`` 이 NULL/``plain`` 이면 ``context_json`` 원문, ``blob-zlib-v1`` 이면
    zlib 압축 skeleton 이다. skeleton 은 큰 값만 digest 로 치환한 **정상 JSON** 이고
    ``policy_version`` 은 짧은 문자열이라 그 안에 그대로 남는다 — blob 을 펼치지 않아도 읽힌다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("관리 판정(행)")
        day = _kst_day_expr("observed_at")
        safe = "iif(json_valid(record_json), record_json, '{}')"
        rows = connection.execute(
            f"SELECT json_extract({safe},'$.situation') AS situation, "  # noqa: S608
            f"json_extract({safe},'$.action') AS action, COUNT(*) AS n "
            f"FROM manage_decisions WHERE {day} = ? GROUP BY situation, action",
            (kst_day,),
        ).fetchall()
        situations: dict[str, int] = {}
        actions: dict[str, int] = {}
        total = 0
        for row in rows:
            count = int(row["n"] or 0)
            total += count
            _bump(situations, "unreadable" if row["situation"] is None else str(row["situation"]), count)
            _bump(actions, "unreadable" if row["action"] is None else str(row["action"]), count)
        holds = actions.get("hold", 0)
        out.update({
            "available": True,
            "reason": None if total else "이 날 관리 판정 없음",
            "decisions": total,
            "by_action": _census(actions),
            "by_situation": _census(situations, top=12),
            "holds": holds,
            "acted": total - holds,
            "hold_ratio": _ratio(holds, total),
            "action_rate": _ratio(total - holds, total),
            "policy_versions": _policy_version_cohort(connection, kst_day),
        })
        return out

    return _query(learning_db, "관리 판정 저널", run)


def _policy_version_cohort(connection: sqlite3.Connection, kst_day: str) -> dict:
    """그 날 결정들의 ``policy_version`` 코호트(v4/v5 …) — 판독 실패는 버킷으로 센다."""
    out = _section("결정(행)")
    day = _kst_day_expr("d.observed_at")
    try:
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(decision_contexts)").fetchall()
        }
    except sqlite3.Error as exc:
        out["reason"] = f"decision_contexts 스키마 확인 실패: {exc}"
        return out
    if not columns:
        out["reason"] = "decision_contexts 테이블 없음 — 정책 버전 미기록"
        return out
    compacted = {"context_encoding", "context_skeleton"} <= columns
    # 별칭을 명시한다 — 한정 컬럼(``c.x``)의 결과 이름은 sqlite 빌드 설정에 달려 있어
    # ``row["context_json"]`` 이 조용히 KeyError 가 날 수 있다.
    select = "c.context_json AS context_json" + (
        ", c.context_encoding AS context_encoding, c.context_skeleton AS context_skeleton"
        if compacted
        else ""
    )
    try:
        rows = connection.execute(
            f"SELECT {select} FROM manage_decisions d "  # noqa: S608 — 컬럼 리터럴 + 자리표시자
            f"JOIN decision_contexts c ON c.decision_id = d.decision_id WHERE {day} = ?",
            (kst_day,),
        ).fetchall()
    except sqlite3.Error as exc:
        out["reason"] = f"decision_contexts 읽기 실패: {exc}"
        return out
    versions: dict[str, int] = {}
    # 무효화 판정 기저 census(2026-09-06 검수 보류분): STRUCTURAL_INVALIDATION 발화 사실의
    # ``closed_confirmed:<True|False|None>`` — None = 닫힌봉 미가용으로 **mark 폴백**(라이브 프레임
    # 뒤로는 5s 호가 mid 표본이라 민감도 9×). 같은 컨텍스트를 이미 펼치므로 추가 I/O 0.
    invalidation_basis: dict[str, int] = {}
    invalidation_facts = 0
    for row in rows:
        encoding = row["context_encoding"] if compacted else None
        if encoding in (None, "plain"):
            payload = _loads(row["context_json"])
        elif encoding == "blob-zlib-v1":
            try:
                payload = _loads(zlib.decompress(row["context_skeleton"]).decode("utf-8"))
            except Exception:  # noqa: BLE001 — 손상은 손상으로 보이게(버킷)
                payload = None
        else:
            _bump(versions, f"unknown_encoding:{encoding}")
            continue
        if payload is None:
            _bump(versions, "unreadable")
            continue
        _bump(versions, str(payload.get("policy_version") or "unversioned"))
        for fact in payload.get("firing_facts") or []:
            if not isinstance(fact, dict) or fact.get("situation") != "structural_invalidation":
                continue
            invalidation_facts += 1
            refs = [str(ref) for ref in (fact.get("evidence_refs") or [])]
            basis = next(
                (ref.split(":", 1)[1] for ref in refs if ref.startswith("closed_confirmed:")),
                None,
            )
            _bump(
                invalidation_basis,
                {"None": "mark_fallback", "True": "closed_bar_confirmed",
                 "False": "closed_bar_inside"}.get(basis, f"unlabeled:{basis}"),
            )
    out.update({
        "available": True,
        "reason": None if rows else "이 날 결정 컨텍스트 없음",
        "contexts": len(rows),
        "cohorts": _census(versions),
        "invalidation_basis": {
            "structural_invalidation_facts": invalidation_facts,
            "by_basis": _census(invalidation_basis),
            "mark_fallback_rate": _ratio(
                invalidation_basis.get("mark_fallback", 0), invalidation_facts
            ),
            "note": (
                "mark_fallback = 닫힌봉 미가용 상태에서 mark 로 판정한 구조 무효화 발화(폴백은 fail-safe "
                "설계·라이브 프레임 뒤 5s mid 표본으로 민감도↑). 발화 사실 수이며 포지션 수가 아니다."
            ),
        },
        "note": (
            "코호트 성적 비교(버전별 승률·R)는 결정→포지션 귀속이 필요하고, 그 조인은 "
            "여기서 만들지 않았다 — 이 절은 '어느 버전이 몇 번 판정했는가'까지다."
        ),
    })
    return out


# ── 절 6. 무기별 발화(01→03) ───────────────────────────────────────────────────────


def weapons_section(
    scan_db: Path,
    start: datetime,
    end: datetime,
    *,
    states: Mapping[str, str],
    include_diagnostics: bool = True,
) -> dict:
    """무기별 스캔 셀 처분 — 활성(ACTIVE)과 관측전용(PASSIVE_OBSERVE)을 **분리**해서 낸다.

    PASSIVE 무기는 정의상 시나리오를 만들지 않으므로(``StrategyState.may_materialize``),
    같은 표에서 활성 무기와 진입 건수로 비교하면 거짓 열위로 읽힌다 — 그래서 나눈다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("셀(심볼×전략×방향)")
        # 근접-실패(near-miss) census 컬럼(2026-09-06)은 봇이 새 코드로 첫 기동할 때 생긴다 —
        # 없으면 그 절만 "미계측"으로 내고 무기별 처분은 그대로 낸다(리포트 전체를 죽이지 않음).
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(scan_dispositions)")
        }
        near_miss_available = include_diagnostics and "near_miss_json" in columns
        # 임계 마진 census(2026-09-07)는 별도 컬럼 — 사유만 있는 구 DB 에서도 near_miss 절은 그대로 나오고
        # 마진 절만 미계측으로 표기한다(두 컬럼의 가용성은 서로 독립).
        margin_available = include_diagnostics and "near_miss_margin_json" in columns
        identity_available = {"first_opinion_id", "first_scenario_id"}.issubset(columns)
        near_miss_select = ", near_miss_json" if near_miss_available else ""
        near_miss_select += ", near_miss_margin_json" if margin_available else ""
        identity_select = (
            ", first_opinion_id, first_scenario_id" if identity_available else ""
        )
        rows = connection.execute(
            f"SELECT strategy_id, disposition, reason, opinion_fired{near_miss_select}"
            f"{identity_select} "
            "FROM scan_dispositions WHERE last_event_time >= ? AND first_event_time < ?",
            (start.timestamp(), end.timestamp()),
        ).fetchall()
        by_strategy: dict[str, dict] = {}
        all_opinion_ids: set[str] = set()
        all_scenario_ids: set[str] = set()
        missing_opinion_ids = 0
        missing_scenario_ids = 0
        abstain_reasons: dict[str, int] = {}
        unparsable_diagnostic_fields = 0
        for row in rows:
            strategy = str(row["strategy_id"] or "unattributed")
            cell = by_strategy.setdefault(
                strategy,
                {
                    "strategy_id": strategy,
                    "cells": 0,
                    "opinions": 0,
                    "materializations": 0,
                    "opinion_ids": set(),
                    "scenario_ids": set(),
                    "dispositions": {},
                    "near_miss": {},
                    "margins": {},
                    "unparsable_diagnostic_fields": 0,
                },
            )
            cell["cells"] += 1
            if row["opinion_fired"]:
                cell["opinions"] += 1
                if identity_available and row["first_opinion_id"]:
                    opinion_id = str(row["first_opinion_id"])
                    cell["opinion_ids"].add(opinion_id)
                    all_opinion_ids.add(opinion_id)
                elif identity_available:
                    missing_opinion_ids += 1
            disposition = str(row["disposition"] or "unknown")
            if disposition == "abstain":
                _bump(abstain_reasons, str(row["reason"] or ""))
            if disposition == "candidate":
                cell["materializations"] += 1
                if identity_available and row["first_scenario_id"]:
                    scenario_id = str(row["first_scenario_id"])
                    cell["scenario_ids"].add(scenario_id)
                    all_scenario_ids.add(scenario_id)
                elif identity_available:
                    missing_scenario_ids += 1
            _bump(cell["dispositions"], disposition)
            if near_miss_available and row["near_miss_json"]:
                try:
                    # {detector: {reason: frames}} — 프레임 단위 정확 카운트(run 압축과 무관).
                    document = json.loads(row["near_miss_json"])
                    if not isinstance(document, Mapping):
                        raise ValueError("near_miss_json must be an object")
                    for detector, reasons in document.items():
                        if not isinstance(reasons, Mapping):
                            raise ValueError("near_miss_json detector value must be an object")
                        bucket = cell["near_miss"].setdefault(str(detector), {})
                        for reason, frames in reasons.items():
                            bucket[str(reason)] = bucket.get(str(reason), 0) + int(frames)
                except (TypeError, ValueError):
                    cell["unparsable_diagnostic_fields"] += 1
                    unparsable_diagnostic_fields += 1
            if margin_available and row["near_miss_margin_json"]:
                try:
                    # {detector: {reason: {bin: frames}}} — 문턱 대비 거리 분포(가드가 비교한 값으로만).
                    document = json.loads(row["near_miss_margin_json"])
                    if not isinstance(document, Mapping):
                        raise ValueError("near_miss_margin_json must be an object")
                    for detector, reasons in document.items():
                        if not isinstance(reasons, Mapping):
                            raise ValueError("near_miss_margin_json detector value must be an object")
                        by_reason = cell["margins"].setdefault(str(detector), {})
                        for reason, bins in reasons.items():
                            if not isinstance(bins, Mapping):
                                raise ValueError("near_miss_margin_json reason value must be an object")
                            bucket = by_reason.setdefault(str(reason), {})
                            for label, frames in bins.items():
                                bucket[str(label)] = bucket.get(str(label), 0) + int(frames)
                except (TypeError, ValueError):
                    cell["unparsable_diagnostic_fields"] += 1
                    unparsable_diagnostic_fields += 1

        def near_miss(cell: dict) -> dict:
            """무기의 detector 별 '첫 실패 가드' 분포 — 임계 수술의 근거(어느 가드가 공급을 막나)."""
            if not near_miss_available:
                reason = (
                    "상세 진단 생략(깔때기 경량 창)"
                    if not include_diagnostics
                    else "near_miss_json 컬럼 없음(신 코드 첫 기동 전)"
                )
                return {"available": False, "reason": reason}
            flat = [
                {"detector": detector, "reason": reason, "frames": frames}
                for detector, reasons in cell["near_miss"].items()
                for reason, frames in reasons.items()
            ]
            flat.sort(key=lambda item: (-item["frames"], item["detector"], item["reason"]))
            # 프레임은 detector 별로 센다 — 한 무기의 N detector 가 같은 프레임에서 각자 멈추면 (공유 _setup 의
            # 한 사유가 N 번) 합산은 무기 프레임의 N 배가 된다. 무기 수준 ``frames`` = 가장 많이 멈춘 detector 의
            # 프레임 수(= 그 무기가 멈춘 프레임 수의 하한), detector 별 합계는 ``frames_by_detector`` 에 따로.
            by_detector = {
                detector: sum(reasons.values()) for detector, reasons in cell["near_miss"].items()
            }
            uninstrumented = sum(
                item["frames"] for item in flat if item["reason"] == "uninstrumented"
            )
            top = flat[:8]
            for item in top:
                bins = cell["margins"].get(item["detector"], {}).get(item["reason"])
                if bins:
                    item["margin_bins"] = dict(sorted(bins.items()))
            result = {
                "available": True,
                "frames": max(by_detector.values(), default=0),
                "frames_by_detector": dict(sorted(by_detector.items())),
                "uninstrumented_frames": uninstrumented,
                "top": top,
                "relax_admits": relax_admits(cell),
            }
            if cell["unparsable_diagnostic_fields"]:
                result.update({
                    "missing_n": cell["unparsable_diagnostic_fields"],
                    "reason": (
                        f"손상 near-miss JSON {cell['unparsable_diagnostic_fields']}개 필드 건너뜀"
                    ),
                })
            return result

        def relax_admits(cell: dict) -> dict:
            """문턱을 5%/20%/50% 완화했다면 통과했을 프레임 수 — 임계 수술의 유일한 정량 근거.

            빈은 구간이므로 각 수치는 **하한 추정**이다: ``0.80-0.95`` 빈의 프레임은 '최대 20% 완화면
            통과'이지 '20% 가 필요'가 아니다(원 비율은 저장하지 않는다 — run 압축과 양립 불가).
            ``>1.00``(비율상 통과인데 발화)은 계약 위반 신호라 어느 완화 수치에도 넣지 않는다.
            """
            if not margin_available:
                return {
                    "available": False,
                    "reason": "near_miss_margin_json 컬럼 없음(신 코드 첫 기동 전)",
                }
            entries = [
                {
                    "detector": detector,
                    "reason": reason,
                    "margin_frames": sum(bins.values()),
                    "relax_5pct": bins.get("0.95-1.00", 0),
                    "relax_20pct": bins.get("0.95-1.00", 0) + bins.get("0.80-0.95", 0),
                    "relax_50pct": (
                        bins.get("0.95-1.00", 0)
                        + bins.get("0.80-0.95", 0)
                        + bins.get("0.50-0.80", 0)
                    ),
                }
                for detector, reasons in cell["margins"].items()
                for reason, bins in reasons.items()
            ]
            entries.sort(
                key=lambda item: (
                    -item["relax_50pct"],
                    -item["margin_frames"],
                    item["detector"],
                    item["reason"],
                )
            )
            return {
                "available": True,
                # 비율상 통과인데 가드가 발화한 프레임 = 마진 계약 위반 신호(부호·짝 오류). 0 이 정상.
                "over_edge_frames": sum(
                    bins.get(">1.00", 0)
                    for reasons in cell["margins"].values()
                    for bins in reasons.values()
                ),
                "by_reason": entries,
            }

        def render(strategy: str, cell: dict) -> dict:
            return {
                "strategy_id": strategy,
                "state": states.get(strategy, "미확인"),
                "cells": cell["cells"],
                "opinions_fired": cell["opinions"],
                "opinion_firings": cell["opinions"],
                "unique_opinions": (
                    len(cell["opinion_ids"]) if identity_available else None
                ),
                "candidates": cell["materializations"],
                "materializations": cell["materializations"],
                "unique_scenarios": (
                    len(cell["scenario_ids"]) if identity_available else None
                ),
                "by_disposition": _census(cell["dispositions"]),
                "near_miss": near_miss(cell),
            }

        rendered = [render(key, value) for key, value in by_strategy.items()]
        rendered.sort(key=lambda item: (-item["opinions_fired"], item["strategy_id"]))
        try:
            from dashboard.crypto_reader import _FUNNEL_REASON_LABEL as funnel_reason_labels
        except Exception:  # noqa: BLE001 — 라벨 로드 실패 시 원문 코드는 보존한다
            funnel_reason_labels = {}

        def abstain_card(code: str, count: int) -> dict:
            label = funnel_reason_labels.get(code, code or "사유 미기록")
            return {"reason": code, "label": label, "count": count}

        abstain_top = [
            abstain_card(code, count)
            for code, count in sorted(abstain_reasons.items(), key=lambda item: (-item[1], item[0]))[:8]
        ]
        out.update({
            "available": True,
            "reason": None if rows else "이 창에 스캔 처분 없음",
            "cells": len(rows),
            "run_rows": len(rows),
            "opinion_firings": sum(item["opinion_firings"] for item in rendered),
            "materializations": sum(item["materializations"] for item in rendered),
            "unique_opinions": len(all_opinion_ids) if identity_available else None,
            "unique_scenarios": len(all_scenario_ids) if identity_available else None,
            "missing_opinion_ids": missing_opinion_ids if identity_available else None,
            "missing_scenario_ids": missing_scenario_ids if identity_available else None,
            "identity_available": identity_available,
            "abstain_total": sum(abstain_reasons.values()),
            "abstain_top": abstain_top,
            "unparsable_diagnostic_fields": unparsable_diagnostic_fields,
            "count_contract": (
                "03=opinion_fired rows; 04=disposition candidate rows; identities use "
                "first_opinion_id/first_scenario_id. Fired rows are uncompressed."
            ),
            "active": [item for item in rendered if item["state"] == "ACTIVE"],
            "passive": [item for item in rendered if item["state"] == "PASSIVE_OBSERVE"],
            "other": [
                item for item in rendered
                if item["state"] not in ("ACTIVE", "PASSIVE_OBSERVE")
            ],
        })
        return out

    return _query(scan_db, "스캔 처분 원장", run)


def _axis_measurement(
    value: Any,
    *,
    available: bool,
    valid_n: int,
    missing_n: int = 0,
    reason: Optional[str] = None,
    display: Optional[str] = None,
) -> dict:
    """Normalize one funnel cell without manufacturing a numeric zero for missing data."""
    measured = available and value is not None
    if measured and display is None and isinstance(value, (Mapping, list, tuple, set)):
        raise ValueError("structured funnel measurement requires an explicit display")
    return {
        "available": measured,
        "value": value if measured else None,
        "display": (
            display if measured and display is not None
            else (str(value) if measured else DECISION_FUNNEL_MISSING_DISPLAY)
        ),
        "valid_n": max(0, int(valid_n)) if measured else 0,
        "missing_n": max(0, int(missing_n)) if measured else max(1, int(missing_n)),
        "reason": None if measured and not reason else reason,
    }


def _count_field(source: Mapping[str, Any], key: str) -> Optional[int]:
    """Return a non-negative count only when the producer supplied a usable field."""
    raw = source.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _census_total(rows: Any) -> tuple[Optional[int], int]:
    """Return (total, malformed rows); an absent census is missing, not a zero."""
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return None, 1
    total = 0
    missing = 0
    for row in rows:
        count = _count_field(row, "count") if isinstance(row, Mapping) else None
        if count is None:
            missing += 1
        else:
            total += count
    return total, missing


def decision_funnel_section(
    weapons: Mapping[str, Any],
    risk: Mapping[str, Any],
    *,
    scenario: Optional[Mapping[str, Any]] = None,
    watch: Optional[Mapping[str, Any]] = None,
    fills: Optional[Mapping[str, Any]] = None,
) -> dict:
    """Build the nine decision-funnel axes shared by daily review and Desk."""
    scenario = scenario or {}
    watch = watch or {}
    fills = fills or {}
    weapons_available = weapons.get("available") is True
    risk_available = risk.get("available") is True
    scenario_available = scenario.get("available") is True
    watch_available = watch.get("available") is True
    fills_available = fills.get("available") is True

    weapon_rows = _count_field(weapons, "run_rows") if weapons_available else None
    risk_rows = _count_field(risk, "rows") if risk_available else None
    opinion_firings = _count_field(weapons, "opinion_firings") if weapons_available else None
    materializations = _count_field(weapons, "materializations") if weapons_available else None
    identity_available = weapons_available and weapons.get("identity_available") is True
    unique_scenarios = _count_field(weapons, "unique_scenarios") if identity_available else None
    scenario_missing_ids = (
        _count_field(weapons, "missing_scenario_ids") if identity_available else None
    )

    raw_leg_states = scenario.get("by_state") if scenario_available else None
    leg_states = None
    leg_state_missing = 0
    leg_tracked_n = 0
    if isinstance(raw_leg_states, Mapping):
        measured_states = {}
        for state in _FUNNEL_LEG_STATES:
            count = _count_field(raw_leg_states, state)
            if count is None:
                leg_state_missing += 1
            else:
                measured_states[state] = count
        if not leg_state_missing:
            leg_states = measured_states
            leg_tracked_n = sum(measured_states.values())
    elif scenario_available:
        leg_state_missing = len(_FUNNEL_LEG_STATES)
    watch_defers = watch.get("watch_defers") if watch_available else None
    gate_holds = watch.get("gate_holds") if watch_available else None
    watch_defer_total, watch_defer_missing = _census_total(watch_defers)
    gate_hold_total, gate_hold_missing = _census_total(gate_holds)
    scenario_legs = _count_field(scenario, "legs") if scenario_available else None
    unparsable_legs = (
        _count_field(scenario, "unparsable_legs") if scenario_available else None
    )
    watch_rows = _count_field(watch, "rows") if watch_available else None
    entry_watch_value = {
        "leg_states": leg_states,
        "watch_defers": watch_defer_total,
        "gate_holds": gate_hold_total,
    }
    entry_watch_parts = []
    entry_watch_reasons = []
    if scenario_available and leg_states is not None:
        nonzero_states = [
            (code, count) for code, count in leg_states.items() if count
        ]
        entry_watch_parts.append(
            "leg " + (
                " · ".join(
                    f"{_FUNNEL_LEG_STATE_LABELS.get(code, code)} {count}"
                    for code, count in nonzero_states
                )
                if nonzero_states else f"전체 0 ({len(_FUNNEL_LEG_STATES)}상태 계상)"
            )
        )
        if scenario.get("reason"):
            entry_watch_reasons.append(str(scenario["reason"]))
    else:
        entry_watch_parts.append(f"leg {DECISION_FUNNEL_MISSING_DISPLAY}")
        if scenario.get("reason"):
            entry_watch_reasons.append(str(scenario["reason"]))
        elif scenario_available:
            entry_watch_reasons.append("leg 상태 생산 키 없음")
    if watch_available and watch_defer_total is not None and gate_hold_total is not None:
        entry_watch_parts.append(f"watch 보류 {watch_defer_total}")
        entry_watch_parts.append(f"gate 보류 {gate_hold_total}")
        if watch.get("reason"):
            entry_watch_reasons.append(str(watch["reason"]))
    else:
        entry_watch_parts.append(f"watch {DECISION_FUNNEL_MISSING_DISPLAY}")
        if watch.get("reason"):
            entry_watch_reasons.append(str(watch["reason"]))
        elif watch_available:
            entry_watch_reasons.append("watch 보류 생산 키 없음")
    entry_watch_available = (
        (scenario_available and leg_states is not None)
        or (
            watch_available
            and watch_defer_total is not None
            and gate_hold_total is not None
        )
    )

    entries = _count_field(fills, "entries") if fills_available else None
    adds = _count_field(fills, "adds") if fills_available else None
    fill_value = {
        "entry": entries,
        "add": adds,
    }
    fully_closed = _count_field(fills, "fully_closed_positions") if fills_available else None
    partially_closed_open = (
        _count_field(fills, "partially_closed_open_positions") if fills_available else None
    )
    closure_value = {
        "fully_closed_positions": fully_closed,
        "partially_closed_open_positions": partially_closed_open,
    }
    fills_complete = fills_available and entries is not None and adds is not None
    closure_complete = (
        fills_available and fully_closed is not None and partially_closed_open is not None
    )
    missing_intent_ids = _count_field(risk, "missing_intent_ids") if risk_available else None
    risk_evaluations = _count_field(risk, "evaluations") if risk_available else None
    unique_intents = _count_field(risk, "unique_intents") if risk_available else None
    redecisions = _count_field(risk, "redecisions") if risk_available else None
    full_closing_fills = _count_field(fills, "full_closing_fills") if fills_available else None
    partial_closing_fills = _count_field(fills, "partial_closing_fills") if fills_available else None
    unclassified_closing_fills = (
        _count_field(fills, "unclassified_closing_fills") if fills_available else None
    )
    unknown_action_rows = _count_field(fills, "unknown_action_rows") if fills_available else None
    raw_abstain_top = weapons.get("abstain_top") if weapons_available else None
    scan_abstain_total = _count_field(weapons, "abstain_total") if weapons_available else None
    scan_abstain_top = (
        [dict(row) for row in raw_abstain_top if isinstance(row, Mapping)]
        if isinstance(raw_abstain_top, Sequence) and not isinstance(raw_abstain_top, (str, bytes))
        else []
    )
    scan_detail_available = (
        weapons_available
        and scan_abstain_total is not None
        and isinstance(raw_abstain_top, Sequence)
        and not isinstance(raw_abstain_top, (str, bytes))
    )
    scan_detail = {
        "available": scan_detail_available,
        "reason": (
            weapons.get("reason")
            if not weapons_available
            else (None if scan_detail_available else "03 기권 사유 생산 키 없음")
        ),
        "abstain_total": scan_abstain_total if scan_detail_available else None,
        "abstain_top": scan_abstain_top,
    }

    measurements = {
        "opinion_firings": _axis_measurement(
            opinion_firings,
            available=weapons_available and opinion_firings is not None,
            valid_n=weapon_rows if weapon_rows is not None else 0,
            missing_n=0 if weapon_rows is not None else 1,
            reason=(
                weapons.get("reason")
                if not weapons_available or opinion_firings is not None
                else "opinion_firings 생산 키 없음"
            ),
        ),
        "materializations": _axis_measurement(
            materializations,
            available=weapons_available and materializations is not None,
            valid_n=weapon_rows if weapon_rows is not None else 0,
            missing_n=0 if weapon_rows is not None else 1,
            reason=(
                weapons.get("reason")
                if not weapons_available or materializations is not None
                else "materializations 생산 키 없음"
            ),
        ),
        "unique_scenarios": _axis_measurement(
            unique_scenarios,
            available=identity_available and unique_scenarios is not None,
            valid_n=(
                materializations - scenario_missing_ids
                if materializations is not None and scenario_missing_ids is not None
                else 0
            ),
            missing_n=scenario_missing_ids if scenario_missing_ids is not None else 1,
            reason=(
                weapons.get("reason")
                if not weapons_available
                else (
                    "first_scenario_id 계측 없음"
                    if not identity_available
                    else (None if unique_scenarios is not None else "unique_scenarios 생산 키 없음")
                )
            ),
        ),
        "entry_watch": _axis_measurement(
            entry_watch_value if entry_watch_available else None,
            available=entry_watch_available,
            valid_n=(
                leg_tracked_n
                + (watch_rows if watch_rows is not None else 0)
            ),
            missing_n=(
                leg_state_missing
                + watch_defer_missing
                + gate_hold_missing
                + (unparsable_legs if unparsable_legs is not None else 0)
                + (1 if scenario_available and scenario_legs is None else 0)
                + (1 if scenario_available and unparsable_legs is None else 0)
                + (1 if watch_available and watch_rows is None else 0)
                + (0 if scenario_available else 1)
                + (0 if watch_available else 1)
            ),
            reason=" · ".join(dict.fromkeys(entry_watch_reasons)) or None,
            display=" · ".join(entry_watch_parts),
        ),
        "risk_evaluations": _axis_measurement(
            risk_evaluations,
            available=risk_available and risk_evaluations is not None,
            valid_n=risk_rows if risk_rows is not None else 0,
            missing_n=0 if risk_rows is not None else 1,
            reason=(
                risk.get("reason")
                if not risk_available or risk_evaluations is not None
                else "evaluations 생산 키 없음"
            ),
        ),
        "unique_intents": _axis_measurement(
            unique_intents,
            available=risk_available and unique_intents is not None,
            valid_n=(
                risk_rows - missing_intent_ids
                if risk_rows is not None and missing_intent_ids is not None
                else 0
            ),
            missing_n=missing_intent_ids if missing_intent_ids is not None else 1,
            reason=(
                risk.get("reason")
                if not risk_available
                else (
                    "unique_intents 생산 키 없음"
                    if unique_intents is None
                    else (None if missing_intent_ids is not None else "missing_intent_ids 생산 키 없음")
                )
            ),
        ),
        "redecisions": _axis_measurement(
            redecisions,
            available=risk_available and redecisions is not None,
            valid_n=(
                risk_rows - missing_intent_ids
                if risk_rows is not None and missing_intent_ids is not None
                else 0
            ),
            missing_n=missing_intent_ids if missing_intent_ids is not None else 1,
            reason=(
                risk.get("reason")
                if not risk_available
                else (
                    "redecisions 생산 키 없음"
                    if redecisions is None
                    else (None if missing_intent_ids is not None else "missing_intent_ids 생산 키 없음")
                )
            ),
        ),
        "fills": _axis_measurement(
            fill_value if fills_complete else None,
            available=fills_complete,
            valid_n=entries + adds if entries is not None and adds is not None else 0,
            missing_n=unknown_action_rows if unknown_action_rows is not None else 1,
            reason=(
                fills.get("reason")
                if not fills_available
                else (
                    "ENTRY·ADD 생산 키 없음"
                    if not fills_complete
                    else (None if unknown_action_rows is not None else "unknown_action_rows 생산 키 없음")
                )
            ),
            display=(
                f"ENTRY {entries} · ADD {adds}"
                if fills_complete else None
            ),
        ),
        "closures": _axis_measurement(
            closure_value if closure_complete else None,
            available=closure_complete,
            valid_n=(
                full_closing_fills + partial_closing_fills
                if full_closing_fills is not None and partial_closing_fills is not None
                else 0
            ),
            missing_n=(
                unclassified_closing_fills
                if unclassified_closing_fills is not None
                else 1
            ),
            reason=(
                fills.get("reason")
                if not fills_available
                else (
                    "종결 상태 계측 필드 없음"
                    if not closure_complete
                    else (
                        None
                        if unclassified_closing_fills is not None
                        else "unclassified_closing_fills 생산 키 없음"
                    )
                )
            ),
            display=(
                f"완전 종결 {int(closure_value['fully_closed_positions'])} · "
                f"부분청산 후 열림 {int(closure_value['partially_closed_open_positions'])}"
                if closure_complete else None
            ),
        ),
    }
    axes = [
        {"key": key, "label": label, "unit": unit, **measurements[key]}
        for key, label, unit in DECISION_FUNNEL_AXES
    ]
    available = any(axis["available"] for axis in axes)
    missing_sources = [
        name
        for name, source_available in (
            ("scan_dispositions", weapons_available),
            ("risk_decisions", risk_available),
            ("scenario_legs", scenario_available),
            ("watch_dispositions", watch_available),
            ("shadow_account_fills", fills_available),
        )
        if not source_available
    ]
    return {
        "schema_version": DECISION_FUNNEL_SCHEMA_VERSION,
        "available": available,
        "reason": None if available else f"계측 원장 부재: {', '.join(missing_sources)}",
        "opinion_firings": measurements["opinion_firings"]["value"],
        "materializations": measurements["materializations"]["value"],
        "unique_scenarios": measurements["unique_scenarios"]["value"],
        "risk_evaluations": measurements["risk_evaluations"]["value"],
        "unique_intents": measurements["unique_intents"]["value"],
        "redecisions": measurements["redecisions"]["value"],
        "scan": scan_detail,
        "scenario": dict(scenario),
        "watch": dict(watch),
        "risk": dict(risk),
        "fills": dict(fills),
        "closures": closure_value,
        "axes": axes,
        "count_contract": (
            "03 firing=opinion_fired row; 04 materialization=scan disposition candidate row; "
            "identity=distinct persisted id; 06 evaluation=row; redecision=evaluations after "
            "the first per intent_id; ENTRY and ADD remain separate; closure state remains separate"
        ),
    }


def decision_funnel_window(
    *,
    scan_db: Path,
    risk_db: Path,
    runtime_db: Path,
    watch_db: Path,
    start: datetime,
    end: datetime,
    states: Optional[Mapping[str, str]] = None,
    include_weapon_diagnostics: bool = True,
) -> dict:
    """Read one time window through the shared daily-review calculation path."""
    weapons = weapons_section(
        scan_db,
        start,
        end,
        states=states or {},
        include_diagnostics=include_weapon_diagnostics,
    )
    risk = risk_census_section(risk_db, start, end)
    scenario = scenario_leg_section(runtime_db, start, end)
    watch = watch_defer_counts(watch_db, start, end)
    fills = funnel_fills_section(runtime_db, start, end)
    return decision_funnel_section(
        weapons,
        risk,
        scenario=scenario,
        watch=watch,
        fills=fills,
    )


def decision_funnel_windows(
    today: Mapping[str, Any],
    all_time: Mapping[str, Any],
    *,
    as_of_kst: str,
    kst_day: str,
    all_time_calendar_days: Optional[int],
    first_observed_kst_day: Optional[str],
) -> dict:
    """Combine two calculated windows into the single API/report payload."""
    by_window = {}
    for name, window in (("today", today), ("all_time", all_time)):
        by_window[name] = {
            str(axis.get("key")): axis
            for axis in (window.get("axes") or [])
            if isinstance(axis, Mapping) and axis.get("key")
        }
    axes = []
    for key, label, unit in DECISION_FUNNEL_AXES:
        missing = _axis_measurement(
            None,
            available=False,
            valid_n=0,
            missing_n=1,
            reason=f"{key} 생산 키 없음",
        )
        axes.append({
            "key": key,
            "label": label,
            "unit": unit,
            "today": dict(by_window["today"].get(key, missing)),
            "all_time": dict(by_window["all_time"].get(key, missing)),
        })
        for cell in (axes[-1]["today"], axes[-1]["all_time"]):
            cell.pop("key", None)
            cell.pop("label", None)
            cell.pop("unit", None)
    available = any(
        axis[window]["available"] for axis in axes for window in ("today", "all_time")
    )
    return {
        "schema_version": DECISION_FUNNEL_SCHEMA_VERSION,
        "available": available,
        "reason": None if available else "깔때기 계측 원장을 읽지 못했습니다(축별 사유 참조).",
        "as_of_kst": as_of_kst,
        "kst_day": kst_day,
        "axis_count": len(DECISION_FUNNEL_AXES),
        "axis_order": [key for key, _label, _unit in DECISION_FUNNEL_AXES],
        "axes": axes,
        "calendar_day_denominator": {
            "basis": "KST 달력일(무거래일 포함)",
            "today": 1,
            "all_time": all_time_calendar_days,
            "all_time_display": (
                str(all_time_calendar_days)
                if all_time_calendar_days is not None
                else DECISION_FUNNEL_MISSING_DISPLAY
            ),
            "valid_n": 1 if all_time_calendar_days is not None else 0,
            "missing_n": 0 if all_time_calendar_days is not None else 1,
            "first_observed_kst_day": first_observed_kst_day,
        },
        "missing_display": DECISION_FUNNEL_MISSING_DISPLAY,
        "unit_note": "축마다 단위가 다르므로 단 사이 비율은 산출·표시하지 않습니다.",
        "today": dict(today),
        "all_time": dict(all_time),
    }


# ── 절 7. 가동 시간(하트비트) ───────────────────────────────────────────────────────


def uptime_section(observations_db: Path, start: datetime, end: datetime) -> dict:
    """관측 하트비트(``flow_observations``)의 간격 분포 — '봇이 실제로 일한 시간'.

    갭 임계는 상수가 아니라 **그 날 관측 간격 중앙값의 배수**다(자기교정). 고정 초를 박으면
    스캔 주기 변경 때마다 거짓 경보가 나고, 그 상수는 근거 없는 직관 하드코딩이 된다.
    """

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("초")
        rows = connection.execute(
            "SELECT DISTINCT observed_at FROM flow_observations "
            "WHERE observed_at >= ? AND observed_at < ? ORDER BY observed_at",
            (start.timestamp(), end.timestamp()),
        ).fetchall()
        stamps = _numbers([row["observed_at"] for row in rows])
        if len(stamps) < 2:
            out.update({
                "available": True,
                "reason": (
                    "관측 표본 2건 미만 — 간격을 잴 수 없다"
                    if stamps else "이 창에 관측 하트비트 없음(봇 정지 또는 원장 미생성)"
                ),
                "observations": len(stamps),
            })
            return out
        deltas = [b - a for a, b in zip(stamps, stamps[1:])]
        median = _median(deltas) or 0.0
        threshold = median * UPTIME_GAP_MULTIPLE if median > 0 else None
        gaps = [value for value in deltas if threshold is not None and value > threshold]
        window_seconds = (end - start).total_seconds()
        # 창 양 끝의 공백(첫 관측 전 · 마지막 관측 후)도 정지 시간이다 — 빠뜨리면 하루 종일
        # 꺼져 있다가 1분 켜진 날이 '갭 0'으로 보인다.
        head = max(0.0, stamps[0] - start.timestamp())
        tail = max(0.0, end.timestamp() - stamps[-1])
        downtime = sum(gaps) + head + tail
        coverage = (
            round(max(0.0, window_seconds - downtime) / window_seconds, 6)
            if window_seconds > 0
            else None
        )
        out.update({
            "available": True,
            "reason": None,
            "observations": len(stamps),
            "first_observed_at": datetime.fromtimestamp(stamps[0], tz=KST).isoformat(),
            "last_observed_at": datetime.fromtimestamp(stamps[-1], tz=KST).isoformat(),
            "interval_median_seconds": median,
            "gap_threshold_seconds": round(threshold, 3) if threshold else None,
            "gap_count": len(gaps),
            "gap_max_seconds": round(max(deltas), 3),
            "gap_total_seconds": round(sum(gaps), 3),
            "leading_silence_seconds": round(head, 3),
            "trailing_silence_seconds": round(tail, 3),
            "downtime_seconds": round(downtime, 3),
            "coverage": coverage,
        })
        return out

    return _query(observations_db, "관측 하트비트 원장", run)


# ── 절 8. 데이터 품질 ───────────────────────────────────────────────────────────────


def data_quality_section(snapshots_db: Path, start: datetime, end: datetime) -> dict:
    """관측 스냅샷의 건강도·레벨북 품질·심볼 커버리지 + 결측 필드 사유."""

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("관측 스냅샷(행)")
        rows = _observation_history_window(connection, start, end)
        health: dict[str, int] = {}
        quality: dict[str, int] = {}
        symbols: dict[str, int] = {}
        missing: dict[str, int] = {}
        for row in rows:
            _bump(health, str(row["data_health"] or "unknown"))
            _bump(quality, str(row["level_book_quality"] or "unknown"))
            _bump(symbols, str(row["symbol"] or "unknown"))
            for column in ("mark_price", "index_price", "obi_json", "tick_as_of"):
                if row[column] is None:
                    _bump(missing, column)
        out.update({
            "available": True,
            "reason": None if rows else "이 창에 관측 스냅샷 없음",
            "snapshots": len(rows),
            **_observation_count_units(rows),
            "data_health": _census(health),
            "level_book_quality": _census(quality),
            "by_symbol": _census(symbols),
            "missing_fields": _census(missing),
            "missing_note": "결측 = 그 틱에 그 필드를 못 받았다는 사실이지 0 이 아니다.",
        })
        return out

    return _query(snapshots_db, "관측 스냅샷 원장", run)


# ── 절 9. 다음 조정 후보 (규칙 기반 · 자동 적용 없음) ─────────────────────────────


def next_adjustments(report: Mapping[str, Any], *, thresholds: Mapping[str, float]) -> dict:
    """대표님·lead 가 판정할 **후보 목록**. 이 함수는 아무 설정도 쓰지 않는다.

    각 항목은 ``rule``(무엇을 봤나) · ``measured``(실제 숫자) · ``candidate``(무엇을 검토하나)
    로 이뤄지고, 표본이 부족하면 전 항목에 ``sample_insufficient=True`` 가 붙는다 — 규칙이
    걸렸다는 사실과 그것이 유의미하다는 주장은 다르다.
    """
    items: list[dict] = []
    insufficient = bool((report.get("sample_sufficiency") or {}).get("insufficient"))

    risk = report.get("risk_census") or {}
    if risk.get("available"):
        allowed = int(risk.get("allowed") or 0)
        deny_total = int(risk.get("deny_reason_total") or 0)
        for entry in risk.get("deny_reasons") or []:
            count = int(entry["count"])
            if count < thresholds["deny_floor"]:
                continue
            if allowed == 0 or count >= allowed * thresholds["deny_ratio"]:
                items.append({
                    "rule": (
                        f"06 deny 사유 '{entry['code']}' 가 승인({allowed}건)의 "
                        f"{thresholds['deny_ratio']:g}배 이상이며 {thresholds['deny_floor']:g}건 이상"
                    ),
                    "measured": {"reason": entry["code"], "denies": count, "allowed": allowed},
                    "candidate": "그 사유가 가리키는 게이트/예산 축을 lead 가 재검토",
                })
            if entry["code"] == "reward_to_risk_below_floor" and deny_total:
                share = count / deny_total
                if share > thresholds["rr_share"]:
                    items.append({
                        "rule": (
                            f"RR 하한 거부가 전체 deny 의 {thresholds['rr_share']:.0%} 초과"
                        ),
                        "measured": {"share": round(share, 4), "denies": count, "deny_total": deny_total},
                        "candidate": "risk.min_reward_to_risk 또는 목표 좌표(04 geometry) 재검토",
                    })

    fills = report.get("fills") or {}
    drift = (fills.get("fill_risk_drift") or {}) if fills.get("available") else {}
    if drift.get("median") is not None and drift["median"] > thresholds["drift_median"]:
        items.append({
            "rule": f"체결 리스크 drift 중앙값 > {thresholds['drift_median']:g}",
            "measured": {"median": drift["median"], "n": drift.get("n")},
            "candidate": "진입 트리거 지연·밴드 폭(risk.max_fill_risk_drift) 재검토",
        })

    manage = report.get("manage") or {}
    if manage.get("available") and manage.get("hold_ratio") is not None:
        if manage["hold_ratio"] > thresholds["hold_ratio"]:
            items.append({
                "rule": f"관리 액션 중 hold 비율 > {thresholds['hold_ratio']:.0%}",
                "measured": {
                    "hold_ratio": manage["hold_ratio"],
                    "decisions": manage.get("decisions"),
                    "acted": manage.get("acted"),
                },
                "candidate": "관리 액션이 사실상 발화하지 않는 원인(격자 우선순위·억제) 추적",
            })

    view = report.get("market_view") or {}
    if view.get("available") and view.get("inputs_active_rate") is not None:
        if view["inputs_active_rate"] < thresholds["market_view_active"]:
            items.append({
                "rule": f"market_view 조건부 입력 가용률 < {thresholds['market_view_active']:.0%}",
                "measured": {
                    "rate": view["inputs_active_rate"],
                    "top_inactive_reasons": (view.get("inactive_reasons") or [])[:3],
                },
                "candidate": (
                    "편향·상대강도를 읽지 못한 사유(앵커 구조·레짐·봉 정렬) 해소 — 06 이 조건부 "
                    "입력 없이 배분하고 있다"
                ),
            })
    defers = view.get("candidate_defer_counts") or {}
    risk = report.get("risk_census") or {}
    if defers.get("available") and risk.get("available"):
        # S07: 구 멤버십 코드(``market_view:not_selected``)는 폐기됐다. 같은 결함 — "05 는 계속
        # 보류하는데 06 은 판정 자체가 0" — 을 새 배분 사유로 다시 센다. 코드 접두로 세므로 배분
        # 사유가 늘어도 census 가 자동으로 따라온다(리터럴 한 개를 세던 구판의 취약점 제거).
        allocation_holds = sum(
            item["count"] for item in (defers.get("gate_holds") or [])
            if str(item.get("code", "")).startswith("allocation:")
        )
        entry_evaluations = int(risk.get("entry_allowed") or 0) + int(risk.get("entry_deny") or 0)
        if allocation_holds > 0 and entry_evaluations == 0:
            items.append({
                "rule": "05 gate 가 allocation:* 로 보류한 틱 > 0 인데 06 진입 판정 0",
                "measured": {
                    "allocation_hold_ticks": allocation_holds,
                    "entry_evaluations": entry_evaluations,
                    "held_candidates": (defers.get("held_candidates") or [])[:3],
                },
                "candidate": (
                    "창의 유일 공급이 공동 배분에서 위험을 못 받음 — 상관 추정(Σ̂)·공유 자본·"
                    "미측정 셀 탐색 예산 중 무엇이 묶고 있는지 배분 로그의 사유로 판정"
                ),
            })

    weapons = report.get("weapons") or {}
    if weapons.get("available"):
        active_top = max(
            (item["opinions_fired"] for item in weapons.get("active") or []), default=0
        )
        for item in (weapons.get("passive") or [])[:5]:
            if item["opinions_fired"] > active_top:
                items.append({
                    "rule": "PASSIVE 무기의 의견 발화가 모든 ACTIVE 무기보다 많음",
                    "measured": {
                        "strategy_id": item["strategy_id"],
                        "passive_opinions": item["opinions_fired"],
                        "best_active_opinions": active_top,
                    },
                    "candidate": "그 무기의 졸업(캘리브레이션) 진척 확인 후 활성 승격 검토",
                })

    uptime = report.get("uptime") or {}
    if uptime.get("available") and uptime.get("gap_count"):
        items.append({
            "rule": f"관측 간격이 중앙값의 {thresholds['gap_multiple']:g}배를 넘은 구간 존재",
            "measured": {
                "gaps": uptime["gap_count"],
                "max_gap_seconds": uptime.get("gap_max_seconds"),
                "downtime_seconds": uptime.get("downtime_seconds"),
            },
            "candidate": "그 시각의 v3_runtime.log 대조 — 워커 사망/피드 순단/재기동 여부",
        })

    for item in items:
        item["sample_insufficient"] = insufficient
    return {
        "available": True,
        "reason": None if items else "이 날 규칙에 걸린 후보 없음",
        "auto_applied": False,
        "note": "이 스크립트는 어떤 다이얼도 바꾸지 않는다 — 대표님·lead 판정 입력.",
        "items": items,
    }


# ── 리포트 조립 ────────────────────────────────────────────────────────────────────


def build_report(
    *,
    kst_day: date,
    data_dir: Path = DEFAULT_DATA_DIR,
    thresholds: Optional[Mapping[str, float]] = None,
    generated_at: Optional[datetime] = None,
) -> dict:
    """하루치 자가발전 리포트(기계용 JSON). 순수 읽기 — 어떤 파일도 쓰지 않는다."""
    day = kst_day.isoformat()
    start, end = kst_day_bounds(kst_day)
    base = Path(data_dir)
    dials = dict(_DEFAULT_THRESHOLDS)
    if thresholds:
        dials.update(thresholds)
    weapon_states = _weapon_states()
    moment = generated_at or datetime.now(timezone.utc)

    report: dict[str, Any] = {
        "schema": "daily_self_review.v2",
        "kst_day": day,
        "window_utc": {"from": start.isoformat(), "to": end.isoformat()},
        "generated_at": moment.astimezone(KST).isoformat(),
        "data_dir": str(base),
        "weapon_states": weapon_states,
        "thresholds": dials,
        "fills": fills_section(base / "runtime.sqlite3", day),
        "account_reconciliation": account_reconciliation_section(base / "runtime.sqlite3"),
        "trade_campaigns": trade_campaigns_section(base / "runtime.sqlite3", as_of=moment),
        "campaign_lineage": campaign_lineage_section(base / "runtime.sqlite3", base / "learning.sqlite3",
            base / "risk_decisions.sqlite3", as_of=moment),
        "outcomes": outcomes_section(base / "learning.sqlite3", day, as_of=moment),
        "sample_sufficiency": sample_sufficiency(base / "learning.sqlite3", day),
        "risk_census": risk_census_section(base / "risk_decisions.sqlite3", start, end),
        "market_view": market_view_section(
            base / "observation_snapshots.sqlite3", start, end,
            watch_db=base / "watch_dispositions.sqlite3",
        ),
        "manage": manage_section(base / "learning.sqlite3", day),
        "weapons": weapons_section(
            base / "scan_dispositions.sqlite3", start, end,
            states=weapon_states.get("states") or {},
        ),
        "uptime": uptime_section(base / "observations.sqlite3", start, end),
        "data_quality": data_quality_section(base / "observation_snapshots.sqlite3", start, end),
    }
    report["decision_funnel"] = decision_funnel_section(
        report["weapons"],
        report["risk_census"],
        scenario=scenario_leg_section(base / "runtime.sqlite3", start, end),
        watch=(report["market_view"].get("candidate_defer_counts") or {}),
        fills=report["fills"],
    )
    report["next_adjustments"] = next_adjustments(report, thresholds=dials)
    report["unavailable_sections"] = [
        name
        for name, value in report.items()
        if isinstance(value, dict) and value.get("available") is False
    ]
    return report


# ── 한국어 요약 (텔레그램) ──────────────────────────────────────────────────────────

#: 텔레그램 sendMessage 상한(UTF-16 코드 단위). ``infra/notify._TELEGRAM_MAX_UTF16`` 과 같은 값.
TELEGRAM_MAX_UTF16 = 4096


def utf16_units(text: str) -> int:
    """텔레그램의 길이 단위 = UTF-16 코드 단위(서러게이트 쌍은 2). 발신기도 이걸 쓴다."""
    return len(text.encode("utf-16-le")) // 2


_utf16_units = utf16_units  # 모듈 내부 호출부 호환


def _num(value: Any, digits: int = 2, suffix: str = "") -> str:
    """숫자 렌더 — 없으면 ``미확인``(0 으로 위장하지 않는다)."""
    if value is None:
        return "미확인"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return "미확인"


def _pct(value: Any, digits: int = 1) -> str:
    if value is None:
        return "미확인"
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "미확인"


def _label(labels: Mapping[str, str], code: str) -> str:
    return labels.get(code, code)


def _blocks(report: Mapping[str, Any]) -> list[str]:
    """우선순위 순서의 요약 블록. 앞쪽일수록 먼저 살아남는다."""
    labels = _labels()
    out: list[str] = []

    sufficiency = report.get("sample_sufficiency") or {}
    head = f"🧭 자가발전 리포트 {report.get('kst_day')} (paper-shadow)"
    if sufficiency.get("available"):
        head += f"\n[{sufficiency.get('label')}] {sufficiency.get('note')}"
    else:
        head += f"\n[표본 미확인] {sufficiency.get('reason')}"
    out.append(head)

    outcomes = report.get("outcomes") or {}
    if outcomes.get("available"):
        lines = [
            f"📊 성적 — 종결 {outcomes.get('closes')}건 (R 기록 {outcomes.get('scored')}건)",
            f"승률 {_pct(outcomes.get('win_rate'))} · E[R] {_num(outcomes.get('expected_r'), 3)}"
            f" · 합계 {_num(outcomes.get('sum_net_r'), 3)}R",
            f"payoff {_num(outcomes.get('payoff'), 2)}"
            + (f" ({outcomes.get('payoff_reason')})" if outcomes.get("payoff") is None else "")
            + f" · 평균이익 {_num(outcomes.get('mean_win_r'), 3)}R"
            f" / 평균손실 {_num(outcomes.get('mean_loss_r'), 3)}R",
        ]
        distribution = outcomes.get("r_distribution") or {}
        if any(distribution.values()):
            lines.append(
                "R분포 " + " · ".join(
                    f"{name} {distribution.get(name, 0)}" for name, _, _ in _R_BUCKETS
                    if distribution.get(name)
                )
            )
        mae = outcomes.get("mae_r") or {}
        capture = outcomes.get("capture_ratio") or {}
        lines.append(
            f"MAE 중앙 {_num(mae.get('median'), 3)}R (n={mae.get('n')}/{outcomes.get('closes')}, "
            f"결측 {mae.get('missing')}) · capture 중앙 {_num(capture.get('median'), 3)} "
            f"(n={capture.get('n')}/{outcomes.get('closes')}, 음수 {capture.get('negative')}, "
            f"<-1 {capture.get('below_minus_one')})"
        )
        if capture.get("cause_note"):
            lines.append(str(capture["cause_note"]))
        out.append("\n".join(lines))
    else:
        out.append(f"📊 성적 — 미확인: {outcomes.get('reason')}")

    campaigns = report.get("trade_campaigns") or {}
    if campaigns.get("available"):
        body = [f"캠페인(조회 시점 생애누적) — {campaigns.get('campaign_count')}개 · "
                f"완결 표본 {_num(campaigns.get('settled_sample_count'), 0)} · "
                f"coverage {campaigns.get('coverage')}"]
        for campaign_id, item in list(campaigns.get("campaigns", {}).items())[:2]:
            body.append(f"{item.get('symbol') or campaign_id}: 실제 현금 {_num(item.get('net_cash'))} · "
                f"누적 R {_num(item.get('campaign_net_r'), 3)} / "
                f"닫힌 slice R {_num(item.get('closed_slice_net_r'), 3)} · {item.get('coverage')}")
        body.append("보고일 하루 성과와 별도 · funding/주문/배분 증명 결측은 미확인")
        out.append("\n".join(body))
    elif campaigns:
        out.append(f"캠페인 — 미확인: {campaigns.get('reason')}")

    lineage = report.get("campaign_lineage") or {}
    if lineage.get("available"):
        counts = lineage.get("status_counts") or {}
        out.append(f"실행 근거 연결 — 누락 {counts.get('gap', 0)} · 불일치 {counts.get('conflict', 0)} · "
            f"미실행 대기 {counts.get('pending_execution', 0)} · 과거 증명 미확인 {counts.get('legacy_unverified', 0)}\n"
            "연결 상태 수이며 거래 표본 수가 아닙니다")
    elif lineage:
        out.append(f"실행 근거 연결 — 미확인: {lineage.get('reason')}")

    fills = report.get("fills") or {}
    if fills.get("available"):
        drift = fills.get("fill_risk_drift") or {}
        slip = fills.get("slippage_bps") or {}
        out.append(
            f"🎯 체결 — 진입 {fills.get('entries')} · 추가 {fills.get('adds')}"
            f" · 축소 {fills.get('reduces')} · 보호 {fills.get('protects')}\n"
            f"청산 체결 {fills.get('closing_fills')} (부분 {fills.get('partial_closing_fills')}"
            f" · 완전 {fills.get('full_closing_fills')} · 미분류 {fills.get('unclassified_closing_fills')})"
            f" · 종결 포지션 {fills.get('positions_closed')}\n"
            f"drift 중앙 {_num(drift.get('median'), 3)} (n={drift.get('n')})"
            f" · 슬리피지 중앙 {_num(slip.get('median'), 2, 'bps')}"
        )
    else:
        out.append(f"🎯 체결 — 미확인: {fills.get('reason')}")

    reconciliation = report.get("account_reconciliation") or {}
    if reconciliation.get("available"):
        status = "일치" if reconciliation.get("reconciled") else "불일치"
        out.append(
            f"계좌 대사(조회 시점 누적) — {status} · 열린 포지션 "
            f"{reconciliation.get('open_position_count')}개 · "
            "평가자산은 같은 시점 가격이 없어 미측정"
        )

    risk = report.get("risk_census") or {}
    if risk.get("available"):
        top = (risk.get("deny_reasons") or [])[:5]
        body = [
            f"🚧 06 판정 — 승인 {risk.get('allowed')} · 거부 {risk.get('denied')}"
            f" (진입 {risk.get('entry_allowed')}/{risk.get('entry_deny')}"
            f" · 추가 {risk.get('add_allowed')}/{risk.get('add_deny')})",
            f"평가 {risk.get('evaluations')} · 고유 인텐트 {risk.get('unique_intents')}"
            f" · 재판정 {risk.get('redecisions')}",
        ]
        if top:
            body.append("거부 사유 " + " · ".join(
                f"{_label(labels['gate'], item['code'])} {item['count']}" for item in top
            ))
        sizing = (risk.get("sizing_outcomes") or [])[:3]
        if sizing:
            body.append("사이징 " + " · ".join(
                f"{_label(labels['sizing'], item['code'])} {item['count']}" for item in sizing
            ))
        out.append("\n".join(body))
    else:
        out.append(f"🚧 06 판정 — 미확인: {risk.get('reason')}")

    manage = report.get("manage") or {}
    if manage.get("available"):
        actions = [item for item in (manage.get("by_action") or []) if item["code"] != "hold"][:4]
        body = [
            f"🛠 관리 — 판정 {manage.get('decisions')}건 · hold {_pct(manage.get('hold_ratio'))}"
            f" · 액션 {manage.get('acted')}건"
        ]
        if actions:
            body.append("액션 " + " · ".join(
                f"{_label(labels['action'], item['code'])} {item['count']}" for item in actions
            ))
        cohort = manage.get("policy_versions") or {}
        if not cohort.get("available"):
            body.append(f"정책 코호트 미확인: {cohort.get('reason')}")
        elif cohort.get("cohorts"):
            body.append("정책 " + " · ".join(
                f"{item['code']} {item['count']}" for item in cohort["cohorts"][:3]
            ))
        else:
            body.append("정책 코호트 없음(결정 컨텍스트 미기록)")
        out.append("\n".join(body))
    else:
        out.append(f"🛠 관리 — 미확인: {manage.get('reason')}")

    weapons = report.get("weapons") or {}
    if weapons.get("available"):
        def render(items: Sequence[Mapping[str, Any]]) -> str:
            return " · ".join(
                f"{item['strategy_id']} {item['opinions_fired']}/{item['cells']}"
                for item in items[:4]
            ) or "없음"
        out.append(
            f"🔧 무기 — 03 발화 {weapons.get('opinion_firings')} · 04 물질화 "
            f"{weapons.get('materializations')} · 고유 시나리오 {weapons.get('unique_scenarios')}\n"
            "(의견발화/셀)\n"
            f"활성 {render(weapons.get('active') or [])}\n"
            f"관측전용 {render(weapons.get('passive') or [])}"
        )
    else:
        out.append(f"🔧 무기 — 미확인: {weapons.get('reason')}")

    by_strategy = (outcomes.get("by_strategy") or []) if outcomes.get("available") else []
    if by_strategy:
        out.append("🏷 무기별 성적 " + " · ".join(
            f"{item['strategy_id']} {item['closes']}건 {_num(item['sum_net_r'], 2)}R"
            for item in by_strategy[:5]
        ))

    uptime = report.get("uptime") or {}
    if uptime.get("available"):
        out.append(
            f"⏱ 가동 — 관측 {uptime.get('observations')}건"
            f" · 커버리지 {_pct(uptime.get('coverage'))}"
            f" · 갭 {uptime.get('gap_count', 0)}회"
            f" (최대 {_num(uptime.get('gap_max_seconds'), 0, 's')}"
            f" · 정지 {_num(uptime.get('downtime_seconds'), 0, 's')})"
        )
    else:
        out.append(f"⏱ 가동 — 미확인: {uptime.get('reason')}")

    view = report.get("market_view") or {}
    if view.get("available"):
        defers = view.get("candidate_defer_counts") or {}
        if defers.get("available"):
            gate = ", ".join(
                f"{item['code']} {item['count']}" for item in (defers.get("gate_holds") or [])[:3]
            ) or "0"
            held = "; ".join(
                f"{item['symbol']}/{item['side']} {item['strategy_id']} {item['code']} {item['count']}"
                for item in (defers.get("held_candidates") or [])[:2]
            )
            defer_line = f"05 보류(5s 틱): gate {gate}" + (f" · 후보 {held}" if held else "")
        else:
            defer_line = f"05 보류 건수: 미기록 — {defers.get('reason')}"
        out.append(
            f"🧲 market_view — 조건부 입력 가용 {_pct(view.get('inputs_active_rate'))}"
            f" ({view.get('inputs_active')}/{view.get('with_market_view')} 스냅샷)\n"
            f"{defer_line}"
        )

    quality = report.get("data_quality") or {}
    if quality.get("available"):
        health = " · ".join(
            f"{item['code']} {item['count']}" for item in (quality.get("data_health") or [])[:3]
        )
        missing = " · ".join(
            f"{item['code']} {item['count']}" for item in (quality.get("missing_fields") or [])[:3]
        )
        out.append(
            f"🩺 데이터 — 스냅샷 {quality.get('snapshots')}건"
            + (f"\n건강도 {health}" if health else "")
            + (f"\n결측 {missing}" if missing else "")
        )

    adjustments = report.get("next_adjustments") or {}
    items = adjustments.get("items") or []
    if items:
        lines = ["💡 다음 조정 후보 (자동 적용 없음 — 대표님 판정)"]
        for index, item in enumerate(items[:5], start=1):
            lines.append(f"{index}. {item['rule']} → {item['candidate']}")
        if any(item.get("sample_insufficient") for item in items):
            lines.append("※ 표본 부족 구간 — 규칙 발화는 사실이나 효과는 단정 불가")
        out.append("\n".join(lines))
    else:
        out.append(f"💡 다음 조정 후보 — {adjustments.get('reason')}")

    return out


def render_korean(report: Mapping[str, Any], *, limit: int = TELEGRAM_MAX_UTF16) -> str:
    """텔레그램 1건에 들어가는 한국어 요약. 상한을 넘으면 **절 단위로** 줄인다.

    문자열을 중간에서 자르지 않는다 — 잘린 표는 거짓 표가 되기 때문이다. 대신 낮은 우선순위
    절을 통째로 빼고, 몇 개를 뺐는지 마지막 줄에 명시한다(숨김이 아니라 고지).
    """
    blocks = _blocks(report)
    # 생략 고지가 들어갈 자리를 **먼저** 확보한다 — 마지막에 붙이려다 상한을 넘겨
    # 다시 자르는(그래서 고지 자체가 잘리는) 경로를 없앤다. 자릿수는 넉넉히 3자리.
    reserve = _utf16_units("\n\n…(999개 절 생략 — 전문은 JSON)")
    kept: list[str] = []
    dropped = 0
    for block in blocks:
        candidate = "\n\n".join(kept + [block])
        if _utf16_units(candidate) + reserve <= limit:
            kept.append(block)
        else:
            dropped += 1
    text = "\n\n".join(kept)
    if dropped:
        text += f"\n\n…({dropped}개 절 생략 — 전문은 JSON)"
    return text


# ── CLI ────────────────────────────────────────────────────────────────────────────


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="매일 00:05 KST 자가발전 리포트 집계 (read-only)"
    )
    parser.add_argument(
        "--date", help="대상 KST 달력일 YYYY-MM-DD (기본: 어제)", default=None
    )
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument(
        "--format", choices=("json", "text", "both"), default="both",
        help="json=기계용 · text=텔레그램 요약 · both=둘 다",
    )
    parser.add_argument("--json", dest="json_path", default=None, help="JSON 을 이 경로에 저장")
    for name, default in sorted(_DEFAULT_THRESHOLDS.items()):
        parser.add_argument(f"--{name.replace('_', '-')}", type=float, default=default)
    args = parser.parse_args(argv)

    kst_day = date.fromisoformat(args.date) if args.date else previous_kst_day()
    thresholds = {name: float(getattr(args, name)) for name in _DEFAULT_THRESHOLDS}
    report = build_report(
        kst_day=kst_day, data_dir=Path(args.data_dir), thresholds=thresholds
    )
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.format in ("json", "both") and not args.json_path:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.format in ("text", "both"):
        print(render_korean(report))
    # 종료코드는 '읽을 수 있었나'만 말한다 — 성적의 좋고 나쁨은 코드로 표현하지 않는다.
    return 0 if not report["unavailable_sections"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
