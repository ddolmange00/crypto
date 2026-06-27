"""bot_commands_leaf.py — 의존 없는 텔레그램 명령 handler (bot.py 에서 추출).

[2026-06-19 P8 Tier3] bot.py(orchestrator) 에서 _state 미접근·bot 내부함수 미호출인
leaf 명령 handler 13종을 분리. 모듈레벨 의존 = html 하나(engine 호출은 전부 lazy).
behavior-preserving: 함수 본문 byte-identical(이동만). bot.py 는 동일 객체 재노출(main register 호환).
"""

from __future__ import annotations

import html  # noqa: F401  (handler 본문에서 html.escape 사용)


def handle_keyboard(_msg: dict) -> str:
    """IMP-294: 고정 버튼판 복구(사라졌을 때). 응답에 키보드 재첨부됨."""
    return "⌨️ 고정 버튼판을 다시 표시했습니다. 입력창 위 버튼을 사용하세요."

def handle_help(_msg: dict) -> str:
    return (
        "<b>📋 CRYPTO PROJECT 명령어</b>\n\n"
        "/start — 현재 상태 + 잔고\n"
        "/help — 이 도움말\n"
        "/bias — 오늘의 방향성 레포트 (롱/숏 유리한 날)\n"
        "/scan — 지금 바로 시장 스캔 실행\n"
        "/positions — 오픈 포지션 + 미실현 손익\n"
        "/status — 봇 상태 요약\n"
        "/kill — 킬스위치 발동 (신규진입 차단)\n"
        "/killoff — 킬스위치 해제\n"
        "/killall — 전면차단 (진입+청산 모두)\n"
        "/stats — 엔진별 실적 (PF/WR/P&L) — IMP-064b\n"
        "/ai_status — AI Native 상태/시나리오/액션 통계 (alias /ai) — IMP-207\n"
        "/gate_stats — 게이트 차단 사유 통계 (alias /gates) — IMP-108\n"
        "/policy_lab — 차단 신호 shadow 기반 정책 후보 조회 — Phase 2\n"
        "/policy_enqueue — 정책 후보를 backtest queue에 등록 (실행 정책 변경 X)\n"
        "/diagnose — 시스템 정합성 1회 점검 (포지션/잔고/Ollama/데드락) (alias /diag)\n"
        "/threshold_advice — Ollama가 게이트 임계 조정 제안 (alias /advise) — IMP-097\n"
        "/review — Ollama 종료 trade 복기 (신규 분석 + 표시) — IMP-093\n"
        "/reviews — 저장된 최근 리뷰만 표시 (LLM 호출 X)\n"
        "/keyboard — 고정 버튼판 다시 표시 (사라졌을 때)\n"
        "/stop — 봇 종료\n"
    )

def handle_review(_msg: dict) -> str:
    """IMP-093: Ollama 종료 trade 복기 (수동 트리거).

    /review — 신규 trade 5건 분석 후 저장 + 최근 결과 표시.
    /reviews — 저장된 최근 10건 표시만 (LLM 호출 X, 빠름).
    """
    try:
        from engine.learn.review.llm_trade_reviewer import (
            review_batch,
            load_recent_reviews,
            format_reviews_for_telegram,
        )
        result = review_batch(limit=20, skip_existing=True)
        recent = load_recent_reviews(limit=10)
        header = (
            f"🔍 리뷰 신규 {result['n_new']}건 + 기존 {result['n_skipped']}건"
            f"  실패 {result['n_failed']}\n\n"
        )
        return header + format_reviews_for_telegram(recent)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /review 실패: {exc}"

def handle_reviews(_msg: dict) -> str:
    """저장된 최근 리뷰만 표시 (LLM 호출 X)."""
    try:
        from engine.learn.review.llm_trade_reviewer import (
            load_recent_reviews,
            format_reviews_for_telegram,
        )
        return format_reviews_for_telegram(load_recent_reviews(limit=10))
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /reviews 실패: {exc}"

def handle_threshold_advice(_msg: dict) -> str:
    """IMP-097 디딤돌: Ollama 임계 조정 제안 (수동 트리거).

    데이터 입력:
    - 최근 50건 청산 trade (trade_logger)
    - 게이트 차단 통계 (로그 grep)
    LLM 출력: 임계 조정 제안 list (자동 적용 X — 주인님 검토용)
    """
    try:
        from engine.learn.ai_native.threshold_advisor import generate_advice, format_for_telegram
        result = generate_advice(n_recent_trades=50, n_log_lines=20000)
        return format_for_telegram(result)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /threshold_advice 실패: {exc}"

def handle_policy_lab(_msg: dict) -> str:
    """Phase 2: blocked-opportunity policy lab summary."""
    try:
        from engine.infra.policy.shadow_policy_lab import load_policy_lab
        report = load_policy_lab()
        lines = ["🧪 <b>Policy Lab</b> — blocked shadow outcomes"]
        lines.append(
            f"• closed={report.get('closed', 0)} open={report.get('open', 0)} "
            f"WR={report.get('win_rate', 0)}% avg={report.get('avg_pnl_pct', 0)}%"
        )
        lines.append(
            f"• candidates={len(report.get('candidates') or [])} "
            f"queue_ready={report.get('queue_ready_count', 0)} "
            f"authority=<code>{report.get('authority')}</code>"
        )
        experiments = report.get("experiment_suggestions") or []
        if experiments:
            lines.append("\n<b>Backtest experiments</b>")
            for exp in experiments[:5]:
                lines.append(
                    f"• <code>{exp.get('env_var') or exp.get('gate_name')}</code> "
                    f"{exp.get('current_value', '—')}→<b>{exp.get('suggested_value', 'review')}</b> "
                    f"({exp.get('symbol') or exp.get('policy_lab_key')}, conf={exp.get('confidence')})"
                )
        else:
            actions = report.get("next_actions") or ["collect more shadow outcomes"]
            lines.append("\n" + " / ".join(str(x) for x in actions[:3]))
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /policy_lab 실패: {exc}"

def handle_policy_enqueue(_msg: dict) -> str:
    """Phase 2: enqueue policy lab experiments for offline backtest only."""
    try:
        from engine.learn.review.small_alt_promotion import queue_shadow_winner_experiments

        result = queue_shadow_winner_experiments(min_confidence=0.55)
        ids = result.get("added_ids") or []
        if not ids:
            ids = result.get("queued_ids") or []
        ready = result.get("queue_ready_count", 0)
        winners = result.get("shadow_winner_ids") or []
        existing = result.get("existing_queue_ids") or []
        if not ids:
            return (
                "🧪 <b>Policy Lab Queue</b>\n"
                f"등록 0건 / queue-ready {ready}건\n"
                f"shadow-winner 기록 {len(winners)}건 / 기존 큐 {len(existing)}건\n"
                "조건 충족 후보가 없거나 이미 큐에 있습니다. 실행 정책은 변경되지 않았습니다."
            )
        return (
            "🧪 <b>Policy Lab Queue</b>\n"
            f"등록 {len(ids)}건 / queue-ready {ready}건\n"
            f"shadow-winner 기록 {len(winners)}건 / 기존 큐 {len(existing)}건\n"
            f"ids: <code>{', '.join(ids[:6])}</code>\n"
            "실행 정책은 변경되지 않았고, backtest_queue에만 기록했습니다."
        )
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /policy_enqueue 실패: {exc}"

def handle_gate_stats(_msg: dict) -> str:
    """IMP-108/IMP-097 디딤돌: 게이트 차단 사유 통계 (로그 기반).

    /gate_stats — 최근 N라인 로그를 grep해 SKIP/BLOCK 사유별 카운트.
    매매 데드락 진단 즉시 도구. 추가 인프라 X (로그만 활용).
    """
    import os
    import re
    from collections import Counter

    log_path = os.environ.get("CRYPTO_LOG_FILE", "/tmp/cryptobot.log")
    if not os.path.exists(log_path):
        return "⚠️ 로그 파일 없음 (CRYPTO_LOG_FILE 미설정)"

    # 최근 N라인만 (메모리 보호)
    n_lines = 20000
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()[-n_lines:]
    except OSError as exc:
        return f"⚠️ 로그 읽기 실패: {exc}"

    # 패턴: "SKIP — <gate_name>(:| =| 공백)" 또는 "BLOCK SYM long/short — <gate_name>..."
    skip_re = re.compile(r"(?:SKIP|BLOCK)\s+[A-Z]+\s+(?:long|short)?\s*[—-]\s*([a-z_]+)[\s:=]")
    skip_re2 = re.compile(r"SKIP\s+[—-]\s+([a-z_]+)[\s:=]")
    blocks: Counter = Counter()
    for line in lines:
        m = skip_re.search(line) or skip_re2.search(line)
        if m:
            blocks[m.group(1)] += 1

    if not blocks:
        return (
            f"📊 <b>게이트 차단 통계</b>\n"
            f"(최근 {len(lines)} 라인 분석)\n\n"
            f"차단 0건 — 게이트 통과 정상 or 신호 자체 없음"
        )

    out = ["📊 <b>게이트 차단 통계</b>", f"(최근 {len(lines)} 라인 분석)\n"]
    total = sum(blocks.values())
    for gate, n in blocks.most_common(10):
        pct = n / total * 100
        out.append(f"• <code>{gate}</code>: <b>{n}건</b> ({pct:.0f}%)")
    out.append(f"\n총 차단: {total}건")
    out.append("\n💡 통과율 높이려면 /ai_status 로 신호 빈도 확인 후 임계 조정 검토.")
    out.append("   (임계값 변경은 §0-A 데이터 근거 필요 — IMP-097 트랙)")
    return "\n".join(out)

def handle_stats(_msg: dict) -> str:
    """IMP-064b: 엔진별 실적 요약 — log_trade 누적 데이터 기준."""
    try:
        from engine.learn.review.trade_logger import get_stats_by_engine
        stats = get_stats_by_engine()
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ /stats 실패: {exc}"

    if not stats:
        return (
            "📊 <b>엔진별 실적</b>\n\n"
            "아직 closed trade 가 없습니다.\n"
            "(IMP-064a 적용 이후 새 거래부터 집계됩니다.)"
        )

    # P&L 큰 순으로 정렬.
    ranked = sorted(stats.items(), key=lambda kv: -kv[1]["total_pnl_pct"])
    lines = ["📊 <b>엔진별 실적</b> (closed pairs 기준)\n"]
    for name, s in ranked:
        pf_str = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "—"
        ar = f"{s['avg_r']:+.2f}R" if s["avg_r"] is not None else "—"
        lines.append(
            f"• <b>{name}</b>\n"
            f"  n={s['n_closed']}  WR={s['win_rate']:.1f}%  PF={pf_str}\n"
            f"  ΣP&L={s['total_pnl_pct']:+.2f}%  avgR={ar}"
        )
    return "\n".join(lines)

def handle_bias(_msg: dict) -> str:
    try:
        from engine.observe.analysis.daily_bias_report import generate_daily_bias
        from engine.observe.scanner.binance_live_client import BinanceLiveClient
        from engine.observe.scanner.us_market_client import USMarketClient
        from engine.observe.scanner.event_calendar_client import EventCalendarClient
        from engine.observe.scanner.earnings_calendar_client import EarningsCalendarClient
        from engine.observe.scanner.social_monitor_client import SocialMonitorClient

        us = USMarketClient().get_live_snapshot()
        macro = EventCalendarClient().get_macro_events()
        earnings = EarningsCalendarClient().get_earnings_events()
        social = SocialMonitorClient().get_social_events()
        binance = BinanceLiveClient()
        c4h = binance.get_candles("BTCUSDT", "4h", limit=60)
        c1d = binance.get_candles("BTCUSDT", "1d", limit=30)

        report = generate_daily_bias(
            us_indices=us,
            macro_events=macro,
            earnings_events=earnings,
            social_events=social,
            btc_candles_4h=c4h,
            btc_candles_1d=c1d,
        )
        return report.to_telegram_message()
    except Exception as exc:  # noqa: BLE001
        return f"⚠️ 바이어스 생성 실패: {html.escape(str(exc)[:200])}"

def handle_kill(_msg: dict) -> str:
    """킬스위치 발동 (신규진입 차단, 청산 허용)."""
    from engine.risk.risk.kill_switch import set_kill, is_kill_active, format_kill_status
    if is_kill_active():
        label = format_kill_status(short=False)
        return f"⛔ 현재 킬스위치 활성: {label}\n/killoff 로 해제"
    set_kill(True, reason="Telegram /kill", mode="entry_only")
    return "⛔ <b>킬스위치 발동</b> — 신규진입 차단 (청산은 허용)\n/killoff 로 해제"

def handle_killoff(_msg: dict) -> str:
    """킬스위치 해제."""
    from engine.risk.risk.kill_switch import reset_kill
    reset_kill(reason="Telegram /killoff")
    return "✅ 킬스위치 해제됨 — 정상 매매 재개"

def handle_killall(_msg: dict) -> str:
    """전면차단 — 진입+청산 모두 차단."""
    from engine.risk.risk.kill_switch import set_kill
    set_kill(True, reason="Telegram /killall", mode="all_block")
    return "🚨 <b>전면차단 (ALL_BLOCK)</b> — 진입+청산 모두 차단\n/killoff 로 해제"
