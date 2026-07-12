"""trade/learn/weekly_review.py — Loop C 소견 주간문서 (매매 두뇌 복습).

⭐ 2026-05-30. TRADING_BRAIN_ARCHITECTURE.md Loop C (주인님 아이디어: 소견→주간 문서→사람 승인).

L3 attribution(계산실수/잘못된매칭) + 엔진별 net R(정화 통계) + conviction 검증을 **종합** →
**규칙 기반 소견 + 사람 승인 체크리스트**(파라미터 튜닝/엔진 검토/L2 활성 후보). 승인된 것만
Loop B/D 또는 활성으로 흘려보내는 다리.

원칙(§0-A 추측 금지): 소견은 **데이터에서 결정적으로 도출**(LLM 환각 아님). 인과 단언은 데이터 근거
있을 때만. 자동 적용 X — 사람 승인 게이트(고위험은 반드시 문서 경유). LLM 정성 보강은 후속(backtest
통과 전 채택 금지 게이트와 함께).
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional, Tuple

from trade.infra.common.time_utils import KST as _KST

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.learn.review.weekly_review")

_REVIEW_DIR = Path("/Users/ljm/CRYPTO_PROJECT/pipeline/weekly_trade_review")
_MIN_N = 10   # 엔진 권고 최소 표본


@dataclass
class Recommendation:
    category: str          # engine_underperform / calc_error / wrong_match / conviction_enable
    title: str
    rationale: str         # 데이터 근거
    action: str            # 사람이 승인 시 할 일 (Loop B/D/L2)
    priority: str          # high / medium / low


@dataclass
class WeeklyReview:
    n_positions: int
    n_linked_decisions: int
    engine_net_r: dict                 # {engine: avg_net_r}
    loss_modes: dict                   # {calc_error, wrong_match, unknown}
    conviction_stats: dict
    recommendations: List[Recommendation] = field(default_factory=list)
    strategy_stats: dict = field(default_factory=dict)  # {strategy_id: clean_stats} (전략 단위 성과)
    style_stats: dict = field(default_factory=dict)     # {trade_style: clean_stats} (scalp/day/swing)

    def to_dict(self) -> dict:
        return {
            "n_positions": self.n_positions,
            "n_linked_decisions": self.n_linked_decisions,
            "engine_net_r": self.engine_net_r,
            "loss_modes": self.loss_modes,
            "conviction_stats": self.conviction_stats,
            "recommendations": [vars(r) for r in self.recommendations],
            "strategy_stats": self.strategy_stats,
            "style_stats": self.style_stats,
        }


def _derive_recommendations(engine_cells: dict, attribution: dict) -> List[Recommendation]:
    recs: List[Recommendation] = []

    # 1. 엔진별 부진 (net R 음수, 표본 충분) → 파라미터/스코핑 검토
    for eng, st in sorted(engine_cells.items(), key=lambda x: (x[1].get("avg_net_r") or 0.0)):
        n = int(st.get("n_closed", 0) or 0)
        nr = st.get("avg_net_r")
        if n >= _MIN_N and nr is not None and nr < 0:
            recs.append(Recommendation(
                category="engine_underperform",
                title=f"{eng}: net R {nr:+.3f} (n={n}, 승률 {st.get('win_rate')}%) 부진",
                rationale=f"fee 반영 net R 음수. 표본 {n}건.",
                action=f"Loop B param grid({eng} 관련 threshold) 또는 regime scoping 검토 후 승인",
                priority="high" if nr < -0.3 else "medium",
            ))

    # 2. 패배 2분류 → Loop B (계산실수) / Loop D (잘못된 매칭)
    lm = attribution.get("loss_modes", {}) or {}
    if lm.get("calc_error", 0) > 0:
        recs.append(Recommendation(
            category="calc_error",
            title=f"계산실수 패배 {lm['calc_error']}건 — 조건 맞았는데 수치 빗나감",
            rationale="핵심 조건 강했는데 패배 → SL/TP/사이즈 기하 문제 의심.",
            action="해당 엔진 파라미터 Loop B grid(walk-forward holdout) 후 승인 적용",
            priority="high",
        ))
    if lm.get("wrong_match", 0) > 0:
        recs.append(Recommendation(
            category="wrong_match",
            title=f"잘못된 매칭 패배 {lm['wrong_match']}건 — 핵심조건 약한데 적용",
            rationale="유형의 근거 조건이 약한 상황에서 진입 → 조건↔유형 매칭 규칙 문제.",
            action="Loop D: 해당 조건 강할 때만 적용하도록 regime/조건 affinity 재학습",
            priority="high",
        ))

    # 3. conviction 검증 → L2 ConvictionSizer 활성 권고
    cs = attribution.get("conviction_stats", {}) or {}
    buckets = [(k, v) for k, v in cs.items() if v.get("n", 0) >= 5]
    if len(buckets) >= 2:
        hi = max(buckets, key=lambda kv: kv[1].get("win_rate", 0))
        lo = min(buckets, key=lambda kv: kv[1].get("win_rate", 0))
        if hi[1].get("win_rate", 0) - lo[1].get("win_rate", 0) >= 10:
            recs.append(Recommendation(
                category="conviction_enable",
                title=f"고conviction({hi[0]}) 승률 {hi[1]['win_rate']}% > 저({lo[0]}) {lo[1]['win_rate']}%",
                rationale="다근거(고conviction) 진입이 실제로 더 이김 → ConvictionSizer 활성 근거.",
                action="CRYPTO_CONVICTION_SIZING_ENABLED=1 + executor 배선 후 paper 관측",
                priority="medium",
            ))
    return recs


def _iso_week_bounds(week_label: str) -> Optional[Tuple[str, str]]:
    """'YYYY-Www' (ISO 8601 주 라벨) → (월요일 00:00 KST, 다음 월요일 00:00 KST) ISO 문자열.

    파싱 불가(빈값·비표준 라벨)면 None → 호출부가 rolling lookback 으로 폴백.
    반개구간 [월, 다음월) 로 filter_positions_by_close_ts(max_ts 배타)와 정합.
    **KST 프레임**: 라벨은 week_label(now_kst()) 로 KST-ISO주에서 형성되고 trade ts 도 KST(+09:00)
    라 경계를 KST 월요일로 잡아야 ±9h smearing·미래하한(구 UTC 프레임 버그)이 없다. close_ts 는
    tz-aware 비교라 저장 tz 무관 정확."""
    m = re.fullmatch(r"\s*(\d{4})-W(\d{2})\s*", week_label or "")
    if not m:
        return None
    try:
        mon = datetime.strptime(
            f"{m.group(1)}-W{m.group(2)}-1", "%G-W%V-%u"
        ).replace(tzinfo=_KST)
    except ValueError:
        return None
    return mon.isoformat(), (mon + timedelta(days=7)).isoformat()


def build_weekly_review(
    trades: List[dict],
    decisions: List[dict],
    *,
    lookback_days: int = 0,
    min_ts: str = "",
    max_ts: str = "",
) -> WeeklyReview:
    from trade.learn.attribution import attribution_report
    from trade.learn.position_reconstructor import (
        clean_stats_by_cell, clean_stats_by_key, build_learning_positions,
    )
    from trade.learn.confidence_calibration import build_opener_decision_ids
    from trade.learn.ledger_venue import resolve_learning_venue, PROJECT_ENV_PATH

    # 학습 SSOT(IMP-347/337/372): fill-artifact guard 경유 — bare reconstruct 가 우회하던
    # entry-stale fake-win·fill-divergence 오염을 attribution·conviction·engine_net_r 입력에서 차단.
    # 시간창(lookback_days / [min_ts, max_ts)): 누적 전체가 아니라 주간 코호트만 집계 —
    # 페어링은 전체 trade 로 하고 close_ts 로 position 을 슬라이스(open/close 페어 무손상·lookahead 없음).
    positions = build_learning_positions(
        trades, venue=resolve_learning_venue(PROJECT_ENV_PATH), apply_fill_guard=True,
        lookback_days=lookback_days, min_ts=min_ts, max_ts=max_ts,
    )
    cells = clean_stats_by_cell(positions, by_regime=False)
    attribution = attribution_report(
        decisions, positions, opener_decision_ids=build_opener_decision_ids(trades),
    )
    engine_net_r = {k: v.get("avg_net_r") for k, v in cells.items()}
    # 전략/스타일 단위 성과(같은 windowed 코호트 재사용 — 뷰 축만 다름). strategy_id/trade_style 은
    # CleanPosition 에 carry 됨. 미태깅은 "untagged" 버킷 격리(실전략 키 붕괴 방지, clean_stats_by_key).
    strategy_stats = clean_stats_by_key(positions, key_fn=lambda p: getattr(p, "strategy_id", ""))
    # by_style 은 **승격-불변** entry_trade_style 로 귀속(quant REFUTE S2-1) — trade_style 은 승격
    # 반영 보유 스타일이라 scalp→swing 승격분이 SWING 으로 오귀속. entry_trade_style 은 결측 시
    # trade_style byte-identical 폴백 내장(position_reconstructor.py:617-619) = 레거시 동일·신규 robust.
    style_stats = clean_stats_by_key(
        positions, key_fn=lambda p: getattr(p, "entry_trade_style", ""),
    )
    return WeeklyReview(
        n_positions=len(positions),
        n_linked_decisions=attribution.get("n_linked", 0),
        engine_net_r=engine_net_r,
        loss_modes=attribution.get("loss_modes", {}),
        conviction_stats=attribution.get("conviction_stats", {}),
        recommendations=_derive_recommendations(cells, attribution),
        strategy_stats=strategy_stats,
        style_stats=style_stats,
    )


def format_markdown(review: WeeklyReview, *, week_label: str = "") -> str:
    lines = [
        f"# 주간 매매 소견 — {week_label}".rstrip(),
        "",
        f"- 정화 포지션: **{review.n_positions}** / entry_decision 링크: **{review.n_linked_decisions}**",
        f"- 패배 분류: {review.loss_modes or '(데이터 없음)'}",
        "",
        "## 엔진별 net R (fee 반영)",
    ]
    for eng, nr in sorted(review.engine_net_r.items(), key=lambda x: (x[1] or 0.0)):
        lines.append(f"- {eng}: {nr if nr is None else round(nr, 4)}")

    def _stats_block(title: str, stats: dict) -> List[str]:
        """전략/스타일 단위 성과 블록(n·승률·avg net R). net R 오름차순(부진 먼저)."""
        out = ["", title]
        if not stats:
            return out + ["- (데이터 없음)"]
        for key, st in sorted(stats.items(), key=lambda x: (x[1].get("avg_net_r") or 0.0)):
            nr = st.get("avg_net_r")
            out.append(
                f"- {key}: n={int(st.get('n_closed', 0) or 0)} "
                f"WR={float(st.get('win_rate', 0.0) or 0.0):.1f}% "
                f"netR={nr if nr is None else round(nr, 4)}"
            )
        return out

    lines += _stats_block("## 전략 단위 성과 (by_strategy · fee 반영)", review.strategy_stats)
    lines += _stats_block("## 스타일 단위 성과 (scalp/day/swing · fee 반영)", review.style_stats)
    lines += ["", "## conviction 구간별 승률", f"- {review.conviction_stats or '(링크 데이터 누적 중)'}",
              "", "## 소견 / 사람 승인 체크리스트", ""]
    if not review.recommendations:
        lines.append("- (권고 없음 — 데이터 누적 중이거나 부진 엔진 없음)")
    for r in review.recommendations:
        lines.append(f"- [ ] **[{r.priority}/{r.category}]** {r.title}")
        lines.append(f"      - 근거: {r.rationale}")
        lines.append(f"      - 조치(승인 시): {r.action}")
    lines += ["", "> ⚠️ 자동 적용 X. 승인된 항목만 Loop B(파라미터)/Loop D(매칭)/L2(활성)로 진행."]
    return "\n".join(lines)


def run_weekly_review(
    *,
    decisions_path: Optional[str] = None,
    trades_path: Optional[str] = None,
    week_label: str = "",
    lookback_days: Optional[int] = None,
    save: bool = False,
) -> dict:
    """표준 파일 로드 → 주간 소견 build → (옵션) markdown 저장. Returns {review, markdown, saved_path}.

    시간창(누적 오염 봉합): week_label 이 ISO 주(YYYY-Www)면 그 주 [월, 다음월) 로 정확 windowing,
    아니면 rolling lookback(기본 7일 · CRYPTO_WEEKLY_REVIEW_LOOKBACK_DAYS 로 override)로 폴백.
    구 거동(누적 전체)은 lookback_days=0 + 비-ISO 라벨로 명시 요청 시에만."""
    dpath = Path(decisions_path or Settings.entry_decisions_path)  # 경로 SSOT (byte-id)
    tpath = Path(trades_path or Settings.trade_log_path)  # 경로 SSOT (byte-id)

    decisions: List[dict] = []
    if dpath.exists():
        for line in dpath.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    decisions.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    # R3 (2026-06-13): raw 읽기 SSOT 위임(byte-identical list-or-[], read-only 리포팅).
    from trade.learn.trade_log_reader import load_raw_trades
    trades = load_raw_trades(tpath)

    # 시간창 결정: ISO 주 라벨이면 정확 [월, 다음월), 아니면 rolling lookback 폴백.
    _bounds = _iso_week_bounds(week_label)
    if _bounds is not None:
        _min_ts, _max_ts, _lookback = _bounds[0], _bounds[1], 0
    else:
        _min_ts, _max_ts = "", ""
        if lookback_days is None:
            lookback_days = int(os.getenv("CRYPTO_WEEKLY_REVIEW_LOOKBACK_DAYS", "7") or 7)
        _lookback = max(0, lookback_days)
    review = build_weekly_review(
        trades, decisions, lookback_days=_lookback, min_ts=_min_ts, max_ts=_max_ts,
    )
    md = format_markdown(review, week_label=week_label)

    # IMP-300 (A): P4 카운터팩추얼(동적관리 가치) review-only 섹션 부착.
    # 추천/정책엔 미반영 — 운영자 가시화만. fail-soft(실패해도 주간소견 정상).
    p4_summary = None
    try:
        p4_summary = _p4_counterfactual_summary(tpath)
        md = md + "\n\n" + _format_p4_section(p4_summary)
    except Exception:  # noqa: BLE001
        pass

    saved = None
    if save:
        _REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        out = _REVIEW_DIR / f"{week_label or 'latest'}.md"
        out.write_text(md, encoding="utf-8")
        saved = str(out)
    return {"review": review.to_dict(), "markdown": md, "saved_path": saved,
            "p4_counterfactual": p4_summary}


def _p4_counterfactual_summary(trade_log_path: Path) -> dict:
    """P4 카운터팩추얼 aggregate(trade_records 제외) — review-only."""
    from scripts.analysis.p4_counterfactual_analytics import run as _p4_run
    full = _p4_run(trade_log_path, Settings.response_log_path)  # 경로 SSOT (byte-id)
    return {k: v for k, v in full.items() if k != "trade_records"}


def _format_p4_section(p4: dict) -> str:
    """P4 aggregate → markdown (review-only, 정책 입력 아님 명시)."""
    cm = p4.get("clean_management_value_add", {}) or {}
    lines = [
        "## P4 동적관리 가치 (counterfactual, review-only)",
        "",
        f"- 평가 trade: **{p4.get('n_trades_evaluated', 0)}** / confidence: {p4.get('confidence_mix', {})}",
        f"- clean value-add(vs initial SL/TP2): **{cm.get('avg_strategy_r_vs_initial_sl_tp2')}** "
        f"strategy_R (n_clean={cm.get('n_clean', 0)})",
    ]
    by_action = p4.get("by_action", {}) or {}
    if by_action:
        lines.append("- 액션별:")
        for act, st in by_action.items():
            lines.append(f"    - {act}: n={st.get('n')} avg_stop_Δr={st.get('avg_stop_delta_r')} {st.get('labels')}")
    lines += ["",
              "> ⚠️ **review-only, 정책/weapon weight 입력 아님.** clean subset 은 selection-biased(censored/"
              "indeterminate/add-on 제외) → 대표값 아님. whole-hold MFE/MAE 기반(tick-path 진실 아님)."]
    return "\n".join(lines)


__all__ = ["Recommendation", "WeeklyReview", "build_weekly_review", "format_markdown", "run_weekly_review"]
