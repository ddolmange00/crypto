"""engine/learn/review/improvement_proposer.py — DailyReport → 개선 제안 변환.

⭐ 2026-05-27 신규 — daily_self_review 의 진단을 REGISTRY 후보 / Telegram 메시지로 변환.

## 원칙
- 자동 적용 X — proposer 는 **출력만** 함. REGISTRY 자동 쓰기 X.
- 모든 제안은 (1) 근거 (2) 방향 (3) 기대 효과 (4) Phase 매핑 4요소 포함 (CLAUDE.md §0-E).
- LLM 호출 X — 본 모듈은 결정론적 패턴 매칭. LLM 분석은 별도 모듈에서.

## 입력
``engine.learn.review.daily_self_review.DailyReport``

## 출력
list[Improvement] + 포맷터 (REGISTRY / Telegram / Markdown)
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

from engine.learn.review.daily_self_review import Anomaly, DailyReport


@dataclass
class Improvement:
    category: str           # "engine" / "ai_native" / "infra" / "policy" / "ops"
    title: str
    rationale: str          # 근거 (데이터)
    direction: str          # 방향 (구체적)
    expected_effect: str    # 기대 효과
    phase: str              # "Phase 3" / "Phase 4" / "Phase 5" / "Phase 6" / "Phase 7"
    priority: str           # "P0" / "P1" / "P2" / "P3"
    evidence: dict = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# 패턴 매칭 규칙
# ─────────────────────────────────────────────────────────────────────────────
def _from_engine_underperform(anomaly: Anomaly) -> Improvement:
    ev = anomaly.evidence
    return Improvement(
        category="engine",
        title=f"엔진 '{ev.get('signal')}' 단기 부진 — 파라미터 검토 또는 임시 OFF",
        rationale=(
            f"{ev.get('signal')} win_rate {ev.get('win_rate_pct')}% "
            f"(n={ev.get('n_trades')}, total_pnl {ev.get('total_pnl_pct')}%, "
            f"PF={ev.get('profit_factor')})"
        ),
        direction=(
            "1일 표본이므로 (a) 1주 누적 후 재검토 (b) Phase 4 백테스트 grid 로 임계 변경 시뮬 "
            "(c) 그래도 부진하면 default OFF env 토글 추가"
        ),
        expected_effect="저성과 엔진의 신호 노이즈 감소 → 전체 win_rate 개선",
        phase="Phase 4",
        priority="P2",
        evidence=ev,
    )


def _from_loss_streak(anomaly: Anomaly) -> Improvement:
    ev = anomaly.evidence
    severity = anomaly.severity
    prio = "P1" if severity == "critical" else "P2"
    return Improvement(
        category="ops",
        title=f"연속 손절 {ev.get('max_streak')}건 — 일일 cooldown 도입 검토",
        rationale=f"loss_streak={ev.get('max_streak')} ({ev.get('start_ts')} ~ {ev.get('end_ts')})",
        direction=(
            "STOCKBOT_V2 의 risk_governor 패턴 (연속 3 손절 → 60분 cooldown) 이식 검토. "
            "기존 engine/risk/risk/risk_engine.py 에 session-aware multiplier 추가"
        ),
        expected_effect="losing streak 시 자동 사이즈 축소로 drawdown 가속 차단",
        phase="Phase 5",
        priority=prio,
        evidence=ev,
    )


def _from_kill_switch(anomaly: Anomaly) -> Improvement:
    ev = anomaly.evidence
    return Improvement(
        category="ops",
        title="킬스위치 활성 — 근본 원인 조사 + 재시작 절차 확인",
        rationale=f"mode={ev.get('mode')} reason={ev.get('reason')} activated_at={ev.get('activated_at')}",
        direction=(
            "1) 발동 원인 로그 확인 (data/kill_switch.json + /tmp/cryptobot.log) "
            "2) 근본 원인 fix 후 controlled reset (scripts/restart_bot.sh) "
            "3) 같은 원인 재발 방지 패턴 추가"
        ),
        expected_effect="자동 차단 정상 작동 검증 + 운영 다운타임 최소화",
        phase="Phase 5",
        priority="P0",
        evidence=ev,
    )


def _from_hold_ratio(anomaly: Anomaly) -> Improvement:
    ev = anomaly.evidence
    return Improvement(
        category="ai_native",
        title=f"LLM action HOLD 비율 {ev.get('ratio'):.0%} — trigger weight 조정 검토",
        rationale=f"HOLD {ev.get('hold_count')}/{ev.get('total')}",
        direction=(
            "engine/learn/ai_native/trigger_scorer.py 의 heartbeat_30m / regime_change weight 점검. "
            "또는 engine/learn/ai_native/llm_reviewer.py 의 confidence floor 완화 시뮬"
        ),
        expected_effect="LLM 이 실제 관리 액션을 더 자주 제안 → Phase 3 evidence 누적 가속",
        phase="Phase 3",
        priority="P2",
        evidence=ev,
    )


def _from_llm_fallback(anomaly: Anomaly) -> Improvement:
    ev = anomaly.evidence
    return Improvement(
        category="infra",
        title=f"LLM unavailable 비율 {ev.get('ratio'):.0%} — Ollama 가용성 점검",
        rationale=f"llm_unavailable {ev.get('unavailable')}/{ev.get('total')}",
        direction=(
            "1) Ollama 프로세스 상태 (ps aux | grep ollama) "
            "2) 모델 메모리 사용량 (ollama ps) "
            "3) timeout 임계 확인 (현재 entry param 20s) "
            "4) Qwen 7b 모델 재로드 또는 fallback provider 검토 (Gemini default OFF)"
        ),
        expected_effect="entry param LLM 호출 성공률 회복 → applied=true 비율 상승",
        phase="Phase 3",
        priority="P1",
        evidence=ev,
    )


_DISPATCH = {
    "loss_streak": _from_loss_streak,
    "kill_switch": _from_kill_switch,
    "hold_ratio": _from_hold_ratio,
    "llm_fallback": _from_llm_fallback,
    "engine_underperform": _from_engine_underperform,
}


# ─────────────────────────────────────────────────────────────────────────────
# 종합 진단 — 데이터 패턴 기반 메타 제안
# ─────────────────────────────────────────────────────────────────────────────
def _from_overall_metrics(report: DailyReport) -> list[Improvement]:
    out: list[Improvement] = []
    m = report.metrics
    n_closed = m.get("n_closed", 0)
    if n_closed >= 10 and m.get("win_rate_pct", 0) < 30:
        out.append(
            Improvement(
                category="policy",
                title=f"일일 win_rate {m['win_rate_pct']}% — 시장 regime 미스매치 가능성",
                rationale=f"n_closed={n_closed}, win_rate={m['win_rate_pct']}%, total_pnl={m['total_pnl_pct']}%",
                direction=(
                    "engine/observe/analysis/daily_bias_report.py verdict 와 실제 거래 방향 일치율 확인. "
                    "STAND_DOWN 게이팅 미작동 가능성 점검"
                ),
                expected_effect="잘못된 regime 진입 차단 → win_rate 회복",
                phase="Phase 2",
                priority="P1",
                evidence={"metrics": m},
            )
        )
    if n_closed == 0 and report.metrics.get("n_opened", 0) == 0:
        out.append(
            Improvement(
                category="ops",
                title="거래 0건 — runtime 점검 또는 정상 STAND_DOWN 확인",
                rationale="n_opened=0, n_closed=0",
                direction=(
                    "1) bot.py 프로세스 alive 확인 (ps aux | grep bot.py) "
                    "2) daily_bias verdict STAND_DOWN 인지 확인 "
                    "3) 킬스위치 active 확인 "
                    "4) signal scan 로그 확인"
                ),
                expected_effect="false negative (시스템 down) 조기 감지",
                phase="Phase 5",
                priority="P0",
                evidence={"metrics": m},
            )
        )
    return out


def _from_entry_params_zero_applied(report: DailyReport) -> list[Improvement]:
    out: list[Improvement] = []
    ep = report.entry_params
    n = ep.get("n_decisions", 0)
    applied = ep.get("applied_count", 0)
    if n >= 20 and applied == 0:
        out.append(
            Improvement(
                category="ai_native",
                title=f"Entry param 결정 {n}건 중 applied 0건 — 정책 너무 보수적",
                rationale=f"n_decisions={n}, applied=0, reasons={ep.get('reasons')}",
                direction=(
                    "engine/learn/ai_native/entry_parameter_policy.py 의 clamp 범위 / "
                    "confidence floor / fallback 조건 검토"
                ),
                expected_effect="LLM 추천이 실거래에 반영되는 비율 회복",
                phase="Phase 3",
                priority="P1",
                evidence={"entry_params": ep},
            )
        )
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 메인 진입점
# ─────────────────────────────────────────────────────────────────────────────
def propose_improvements(report: DailyReport) -> list[Improvement]:
    """DailyReport → Improvement 리스트.

    Anomaly 별 dispatch + overall metric 기반 메타 제안.
    """
    out: list[Improvement] = []
    for a in report.anomalies:
        fn = _DISPATCH.get(a.category)
        if fn:
            out.append(fn(a))
    out.extend(_from_overall_metrics(report))
    out.extend(_from_entry_params_zero_applied(report))
    # 중복 제거 (title 기준)
    seen: set[str] = set()
    dedup: list[Improvement] = []
    for imp in out:
        if imp.title in seen:
            continue
        seen.add(imp.title)
        dedup.append(imp)
    return dedup


# ─────────────────────────────────────────────────────────────────────────────
# 포맷터
# ─────────────────────────────────────────────────────────────────────────────
def format_for_registry(improvements: list[Improvement], date_kst: str) -> str:
    """REGISTRY.md '미분류 대기' 섹션에 붙여넣을 markdown 텍스트.

    자동 쓰기 X — 출력만. 주인님이 직접 검토 후 REGISTRY 에 추가.
    """
    if not improvements:
        return f"<!-- {date_kst} 자가검토: 신규 제안 없음 -->"
    lines = [
        f"<!-- {date_kst} 자가검토에서 추출된 신규 IMP 후보 (수동 검토 후 등재) -->",
        "",
    ]
    for i, imp in enumerate(improvements, 1):
        lines.extend(
            [
                f"### [신규 후보 #{i}] {imp.title}",
                f"- **카테고리**: {imp.category} / **Phase**: {imp.phase} / **우선순위**: {imp.priority}",
                f"- **근거**: {imp.rationale}",
                f"- **방향**: {imp.direction}",
                f"- **기대 효과**: {imp.expected_effect}",
                "",
            ]
        )
    return "\n".join(lines)


def format_for_telegram(report: DailyReport, improvements: list[Improvement]) -> str:
    """간결한 Telegram 메시지 (약 4000자 이내)."""
    m = report.metrics
    lines = [
        f"📊 일일 자가검토 ({report.date_kst})",
        "",
        f"📈 거래: 진입 {m.get('n_opened')}건 / 청산 {m.get('n_closed')}건",
        f"   win_rate {m.get('win_rate_pct')}% / total_pnl {m.get('total_pnl_pct')}%",
    ]
    if m.get("best_trade"):
        b = m["best_trade"]
        lines.append(f"   🏆 best: {b['symbol']} {b['signal']} +{b['pnl_pct']}%")
    if m.get("worst_trade"):
        w = m["worst_trade"]
        lines.append(f"   ⛔ worst: {w['symbol']} {w['signal']} {w['pnl_pct']}%")

    eng = report.engines
    if eng:
        lines.append("")
        lines.append("🔧 엔진별 성과:")
        for sig, s in sorted(eng.items(), key=lambda kv: -kv[1]["n_trades"])[:5]:
            lines.append(
                f"  · {sig}: n={s['n_trades']} WR={s['win_rate_pct']}% "
                f"PnL={s['total_pnl_pct']}% PF={s['profit_factor']}"
            )

    ai = report.ai_native_actions
    if ai.get("n_actions", 0) > 0:
        lines.append("")
        lines.append(f"🧠 AI Native: {ai['n_actions']}건 (avg_conf {ai['avg_confidence']})")
        for act, cnt in sorted(ai.get("by_action", {}).items(), key=lambda kv: -kv[1])[:4]:
            lines.append(f"  · {act}: {cnt}")
        lines.append(f"  · fallback {ai['fallback_count']} / executed {ai['executed_count']}")

    if report.anomalies:
        lines.append("")
        lines.append("⚠️ 감지된 이상치:")
        for a in report.anomalies:
            icon = {"info": "ℹ️", "warn": "⚠️", "critical": "🚨"}.get(a.severity, "•")
            lines.append(f"  {icon} [{a.category}] {a.detail}")

    if improvements:
        lines.append("")
        lines.append(f"💡 개선 제안 {len(improvements)}건:")
        for i, imp in enumerate(improvements[:5], 1):
            lines.append(f"  {i}. [{imp.priority}] {imp.title}")

    return "\n".join(lines)


def format_for_markdown(report: DailyReport, improvements: list[Improvement]) -> str:
    """상세 Markdown 리포트 (reports/daily_review/YYYY-MM-DD.md 저장용)."""
    m = report.metrics
    out = [
        f"# 일일 자가검토 — {report.date_kst}",
        "",
        f"> 생성 시각: {report.generated_at}",
        "",
        "## 1. 일일 통계",
        "",
        f"- 진입: **{m.get('n_opened')}**건",
        f"- 청산: **{m.get('n_closed')}**건 (승 {m.get('win_count')} / 패 {m.get('loss_count')})",
        f"- Win rate: **{m.get('win_rate_pct')}%**",
        f"- 총 PnL: **{m.get('total_pnl_pct')}%** (평균 {m.get('avg_pnl_pct')}%)",
        f"- 거래 심볼: {', '.join(m.get('symbols_traded', [])) or '(없음)'}",
        "",
    ]
    if m.get("best_trade"):
        b = m["best_trade"]
        out.append(f"**Best**: {b['symbol']} ({b['signal']}) {b['pnl_pct']}% — {b.get('exit_reason','')}")
    if m.get("worst_trade"):
        w = m["worst_trade"]
        out.append(f"**Worst**: {w['symbol']} ({w['signal']}) {w['pnl_pct']}% — {w.get('exit_reason','')}")

    out.append("")
    out.append("## 2. 엔진별 성과")
    out.append("")
    if not report.engines:
        out.append("(거래 없음)")
    else:
        out.append("| Engine | n | WR% | total PnL% | PF | symbols |")
        out.append("|---|---|---|---|---|---|")
        for sig, s in sorted(report.engines.items(), key=lambda kv: -kv[1]["n_trades"]):
            out.append(
                f"| {sig} | {s['n_trades']} | {s['win_rate_pct']} | {s['total_pnl_pct']} | "
                f"{s['profit_factor']} | {', '.join(s['symbols'])} |"
            )
    out.append("")

    out.append("## 3. AI Native Actions")
    out.append("")
    ai = report.ai_native_actions
    if ai.get("n_actions", 0) == 0:
        out.append("(액션 없음)")
    else:
        out.append(f"- 총 {ai['n_actions']}건, avg_confidence {ai['avg_confidence']}")
        out.append(f"- fallback {ai['fallback_count']} ({ai['fallback_ratio']*100:.1f}%)")
        out.append(f"- executed {ai['executed_count']} / dry_run {ai['dry_run_count']}")
        out.append("")
        out.append("| Action | Count |")
        out.append("|---|---|")
        for act, cnt in sorted(ai.get("by_action", {}).items(), key=lambda kv: -kv[1]):
            out.append(f"| {act} | {cnt} |")
    out.append("")

    out.append("## 4. Entry Param Policy")
    out.append("")
    ep = report.entry_params
    if ep.get("n_decisions", 0) == 0:
        out.append("(결정 없음)")
    else:
        out.append(
            f"- 결정 {ep['n_decisions']}건 / applied {ep['applied_count']} ({ep['applied_ratio']*100:.1f}%)"
        )
        out.append(f"- LLM unavailable {ep['llm_unavailable']} / avg latency {ep['avg_latency_ms']}ms")
        out.append("")
        out.append("| Reason | Count |")
        out.append("|---|---|")
        for r, c in sorted(ep.get("reasons", {}).items(), key=lambda kv: -kv[1]):
            out.append(f"| {r} | {c} |")
    out.append("")

    out.append("## 5. 감지된 이상치")
    out.append("")
    if not report.anomalies:
        out.append("(없음)")
    else:
        for a in report.anomalies:
            icon = {"info": "ℹ️", "warn": "⚠️", "critical": "🚨"}.get(a.severity, "•")
            out.append(f"- {icon} **[{a.category}]** {a.detail}")
    out.append("")

    out.append("## 6. 개선 제안")
    out.append("")
    if not improvements:
        out.append("(없음)")
    else:
        for i, imp in enumerate(improvements, 1):
            out.append(f"### {i}. [{imp.priority}] {imp.title}")
            out.append(f"- **카테고리**: {imp.category} / **Phase**: {imp.phase}")
            out.append(f"- **근거**: {imp.rationale}")
            out.append(f"- **방향**: {imp.direction}")
            out.append(f"- **기대 효과**: {imp.expected_effect}")
            out.append("")

    out.append("---")
    out.append(f"> _본 리포트는 자동 생성 진단입니다. 자동 적용 없음 — 주인님 검토 후 REGISTRY 등재._")
    return "\n".join(out)


__all__ = [
    "Improvement",
    "propose_improvements",
    "format_for_registry",
    "format_for_telegram",
    "format_for_markdown",
]
