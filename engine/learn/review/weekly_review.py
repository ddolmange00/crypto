"""engine/learn/review/weekly_review.py — Loop C 소견 주간문서 (매매 두뇌 복습).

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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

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

    def to_dict(self) -> dict:
        return {
            "n_positions": self.n_positions,
            "n_linked_decisions": self.n_linked_decisions,
            "engine_net_r": self.engine_net_r,
            "loss_modes": self.loss_modes,
            "conviction_stats": self.conviction_stats,
            "recommendations": [vars(r) for r in self.recommendations],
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


def build_weekly_review(trades: List[dict], decisions: List[dict]) -> WeeklyReview:
    from engine.learn.review.attribution import attribution_report
    from engine.learn.review.position_reconstructor import clean_stats_by_cell, build_learning_positions
    from engine.learn.review.confidence_calibration import build_opener_decision_ids
    from engine.learn.review.ledger_venue import resolve_active_venue, PROJECT_ENV_PATH

    # 학습 SSOT(IMP-347/337/372): fill-artifact guard 경유 — bare reconstruct 가 우회하던
    # entry-stale fake-win·fill-divergence 오염을 attribution·conviction·engine_net_r 입력에서 차단.
    positions = build_learning_positions(
        trades, venue=resolve_active_venue(PROJECT_ENV_PATH), apply_fill_guard=True,
    )
    cells = clean_stats_by_cell(positions, by_regime=False)
    attribution = attribution_report(
        decisions, positions, opener_decision_ids=build_opener_decision_ids(trades),
    )
    engine_net_r = {k: v.get("avg_net_r") for k, v in cells.items()}
    return WeeklyReview(
        n_positions=len(positions),
        n_linked_decisions=attribution.get("n_linked", 0),
        engine_net_r=engine_net_r,
        loss_modes=attribution.get("loss_modes", {}),
        conviction_stats=attribution.get("conviction_stats", {}),
        recommendations=_derive_recommendations(cells, attribution),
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
    save: bool = False,
) -> dict:
    """표준 파일 로드 → 주간 소견 build → (옵션) markdown 저장. Returns {review, markdown, saved_path}."""
    dpath = Path(decisions_path or "/Users/ljm/CRYPTO_PROJECT/data/entry_decisions.jsonl")
    tpath = Path(trades_path or "/Users/ljm/CRYPTO_PROJECT/data/trade_log.json")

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
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(tpath)

    review = build_weekly_review(trades, decisions)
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
