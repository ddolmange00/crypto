"""bot_commands_state.py — _state 접근 텔레그램 명령 handler (bot.py 에서 추출).

[2026-06-19 P8 Tier7] bot.py(orchestrator) 의 상태변이/조회 명령 handler 4종을 분리.
공유상태(_state/_state_lock)는 bot_state(leaf), valuation 가격은 bot_valuation 에서 import
→ bot.py 와 순환 없음. behavior-preserving: 함수 본문 byte-identical(이동만), logger 채널 "bot" 보존.

- handle_diagnose: 게이트/엔진/스냅샷 진단 리포트.
- handle_ai_status: AI Native LLM 관리 상태.
- handle_positions: 오픈 포지션 + 미실현손익(_get_valuation_price) 표시.
- handle_stop: 봇 종료 요청(_state._shutdown_requested).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Optional

from bot_app.state import _state, _state_lock
from bot_app.valuation import _get_valuation_price

logger = logging.getLogger("bot")


def handle_diagnose(_msg: dict) -> str:
    """IMP-207 확장: 운영 시스템 정합성 1회 점검.

    검사 항목:
    1. 봇 메모리 broker.positions ↔ testnet 실제 포지션 일치
    2. 잔고 일치 (cash_balance vs testnet walletBalance)
    3. Ollama 응답성 (health check)
    4. 가동 시간 + 마지막 시그널 stale 여부
    5. 데드락 감지 (1시간+ 매매 0 + 게이트 차단 ≥ N)
    """
    import os
    from datetime import datetime, timezone

    lines = ["🔍 <b>시스템 진단</b>\n"]
    issues = []

    # 1. broker vs testnet 포지션 일치
    try:
        with _state_lock:
            broker = _state.broker
        if broker is None:
            issues.append("broker 미초기화")
        else:
            mem_syms = set(broker.positions.keys())
            try:
                client = getattr(broker, "_client", None)
                if client is None:
                    raise RuntimeError("client unavailable")
                risk = client.get_position_risk()
                live_syms = {
                    r.get("symbol") for r in risk
                    if isinstance(r, dict) and abs(float(r.get("positionAmt", 0) or 0)) > 0
                }
                lines.append("<b>포지션 (메모리 vs testnet)</b>")
                lines.append(f"• 메모리: {sorted(mem_syms) or '없음'}")
                lines.append(f"• testnet: {sorted(live_syms) or '없음'}")
                only_mem = mem_syms - live_syms
                only_live = live_syms - mem_syms
                if only_mem:
                    issues.append(f"메모리에만: {sorted(only_mem)} (유령)")
                if only_live:
                    issues.append(f"testnet에만: {sorted(only_live)} (재시작 시 reconcile 필요)")
                if not only_mem and not only_live:
                    lines.append("• 일치 ✅")
            except Exception as exc:  # noqa: BLE001
                issues.append(f"testnet 포지션 조회 실패: {exc}")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"포지션 검사 실패: {exc}")

    # 2. 잔고 일치
    try:
        with _state_lock:
            broker = _state.broker
        if broker is not None and hasattr(broker, "_client"):
            client = broker._client
            live_bal = client.get_account_balance("USDT")
            mem_bal = broker.cash_balance
            lines.append("")
            lines.append("<b>잔고</b>")
            lines.append(f"• 메모리: {mem_bal:,.2f} USDT")
            lines.append(f"• testnet: {live_bal:,.2f} USDT" if live_bal else "• testnet: 조회 실패")
            if live_bal and abs(mem_bal - live_bal) > 1.0:
                issues.append(f"잔고 불일치: 메모리 {mem_bal:.2f} vs testnet {live_bal:.2f}")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"잔고 검사 실패: {exc}")

    # 3. Ollama health
    try:
        from trade.learn.ai_native.llm_client import is_ollama_available
        ok = is_ollama_available()
        lines.append("")
        lines.append(f"<b>Ollama</b>: {'🟢 응답' if ok else '🔴 응답 없음'}")
        if not ok:
            issues.append("Ollama 비응답 — AI Native 비활성")
    except Exception as exc:  # noqa: BLE001
        issues.append(f"Ollama 검사 실패: {exc}")

    # 4. 가동 시간 + 데드락 감지
    try:
        with _state_lock:
            started_at = getattr(_state, "started_at", None)
            last_scan = getattr(_state, "last_scan_at", None)
        now = datetime.now(timezone.utc)
        lines.append("")
        lines.append("<b>가동</b>")
        if started_at:
            uptime = now - started_at
            lines.append(f"• uptime: {int(uptime.total_seconds() / 60)}분")
        if last_scan:
            stale = (now - last_scan).total_seconds() / 60
            lines.append(f"• 마지막 스캔: {int(stale)}분 전")
            if stale > 5:
                issues.append(f"스캔 stale: {int(stale)}분")
    except Exception:  # noqa: BLE001
        pass

    # 5. 데드락 감지 — 매매 vs 차단 비율
    try:
        log_path = os.environ.get("CRYPTO_LOG_FILE", "/tmp/cryptobot.log")
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-10000:]
            n_block = sum(1 for l in tail if " SKIP " in l or " BLOCK " in l)
            n_fill = sum(1 for l in tail if "FILLED" in l and "submitted" not in l)
            lines.append("")
            lines.append("<b>매매 활동 (최근 10K 라인)</b>")
            lines.append(f"• 차단: {n_block}건  체결: {n_fill}건")
            if n_block > 100 and n_fill == 0:
                issues.append(f"⚠️ 데드락 의심 — 차단 {n_block}건 vs 체결 0건")
    except Exception:  # noqa: BLE001
        pass

    # 종합
    lines.append("")
    if issues:
        lines.append("<b>⚠️ 발견 이슈</b>")
        for i in issues:
            lines.append(f"• {i}")
    else:
        lines.append("✅ 이슈 없음")

    return "\n".join(lines)

def handle_ai_status(_msg: dict) -> str:
    """IMP-207: AI Native 상태 + 액션 통계 + 현재 시나리오 즉시 조회.

    출력:
    - AI Native 활성/dry_run 여부
    - 현재 시나리오 (scenario, confidence, style, model, latency)
    - 액션 누적 카운트 (HOLD/TIGHTEN_SL/ADD_PARTIAL/...) — executed vs skipped
    - 리뷰 모드 (self_consistency / dual) + N samples
    """
    import os

    lines = ["🤖 <b>AI Native Status</b>\n"]

    # 1) 환경
    enabled = os.environ.get("CRYPTO_AI_NATIVE_ENABLED", "1") not in ("0", "", "false")
    dry_run = os.environ.get("CRYPTO_AINC_DRY_RUN", "0") not in ("0", "", "false")
    hook_on = os.environ.get("CRYPTO_AINC_POSITION_MGR_HOOK", "1") not in ("0", "", "false")
    review_mode = os.environ.get("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    sc_n = os.environ.get("CRYPTO_AINC_SC_N_SAMPLES", "3")
    lines.append(
        f"• 활성: {'✅' if enabled else '❌'}  "
        f"실행: {'🟡 DRY_RUN' if dry_run else '🟢 LIVE'}  "
        f"hook: {'on' if hook_on else 'off'}"
    )
    lines.append(f"• 리뷰: {review_mode} (N={sc_n})")

    # 2) 현재 시나리오
    try:
        from trade.learn.ai_native.scenario_analyzer import MarketScenarioAnalyzer
        analyzer = MarketScenarioAnalyzer()
        ctx = analyzer.get_current()
        lines.append("")
        lines.append("<b>📊 현재 시나리오</b>")
        lines.append(
            f"• {ctx.scenario}  conf={ctx.confidence:.2f}  style={ctx.style_preference}"
        )
        lines.append(
            f"• model={ctx.llm_model}  latency={ctx.llm_latency_ms:.0f}ms"
        )
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n시나리오 조회 실패: {exc}")

    # 3) 보유 포지션 수 (AI Native 평가 대상)
    n_positions = 0
    try:
        with _state_lock:
            broker = _state.broker
        if broker is not None:
            n_positions = len(broker.positions)
    except Exception:  # noqa: BLE001
        pass
    lines.append("")
    lines.append(f"<b>보유 포지션</b>: {n_positions}건  (AI Native 평가 대상)")
    if n_positions == 0:
        lines.append("  └ ※ 보유 0이면 AI Native 액션 평가 자체 X → 액션 카운트 0 정상")

    # 4) 액션 카운터 (메모리)
    try:
        from trade.learn.ai_native import get_default_orchestrator
        with _state_lock:
            risk_engine = _state.risk_engine
            trade_logger = _state.trade_logger
        orch = (
            get_default_orchestrator(broker, risk_engine=risk_engine, trade_logger=trade_logger)
            if broker else None
        )
        if orch is not None:
            snap = orch._executor.counter.snapshot()
            lines.append("")
            lines.append("<b>📈 액션 카운터 (메모리, 봇 재시작 시 리셋)</b>")
            if snap:
                executed = {k: v for k, v in snap.items() if not k.endswith("_skipped")}
                skipped = {k.replace("_skipped", ""): v for k, v in snap.items() if k.endswith("_skipped")}
                for action, n in sorted(executed.items(), key=lambda x: -x[1]):
                    sk = skipped.get(action, 0)
                    lines.append(f"• {action}: {n} (skipped {sk})")
                for action, n in sorted(skipped.items(), key=lambda x: -x[1]):
                    if action not in executed:
                        lines.append(f"• {action}: 0 (skipped {n})")
            else:
                lines.append("  (이번 가동 후 액션 0건)")
        else:
            lines.append("\norchestrator 미초기화")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n카운터 조회 실패: {exc}")

    # 5) 디스크 영구 누적 (jsonl)
    try:
        import os as _os
        from collections import Counter as _C
        from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
        jsonl = str(Settings.ai_native_actions_path)  # byte-id (구 하드코딩 리터럴)
        if _os.path.exists(jsonl):
            exec_c, skip_c = _C(), _C()
            with open(jsonl, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = __import__("json").loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    a = r.get("action", "?")
                    (exec_c if r.get("executed") else skip_c)[a] += 1
            if exec_c or skip_c:
                lines.append("")
                lines.append("<b>💾 디스크 누적 (영구, jsonl)</b>")
                for a, n in exec_c.most_common():
                    sk = skip_c.get(a, 0)
                    lines.append(f"• {a}: {n} (skipped {sk})")
                for a, n in skip_c.most_common():
                    if a not in exec_c:
                        lines.append(f"• {a}: 0 (skipped {n})")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"\n디스크 조회 실패: {exc}")

    # 6) 게이트와 차이 안내
    lines.append("")
    lines.append("<i>💡 /gate_stats 의 차단 건수는 신호 진입(BUY/SELL) 단계.</i>")
    lines.append("<i>   AI Native 액션은 보유 중 포지션의 SL/TP/추매 결정 — 별개 레이어.</i>")

    return "\n".join(lines)

def handle_positions(_msg: dict) -> str:
    """CLAUDE.md §6-2 (2026-05-23): trade_logger 연동 확장.

    추가 표시: engine_name (IMP-064a), MFE/MAE (trade_logger),
    보유시간 (Position.opened_at), R-multiple (IMP-061 initial_stop_loss).
    """
    with _state_lock:
        broker = _state.broker
        trade_logger = _state.trade_logger
        settings = _state.settings
        _last_check_ts = _state.last_monitor_check_ts
        _monitor_interval = _state.monitor_interval_seconds
    if broker is None:
        return "⚠️ 브로커가 초기화되지 않았습니다"

    from datetime import datetime, timezone as _tz
    from trade.infra.common.time_utils import KST as _KST

    # Track A (2026-06-01): 모니터 cycle 생존 표시 — 알림이 없어도 봇이 살아있음을
    # 사용자가 직접 확인. 마지막 체크 + 다음 예상 체크.
    def _monitor_check_header() -> str:
        if _last_check_ts is None:
            return "🩺 모니터: 아직 첫 체크 전\n"
        try:
            _ago = int(time.time() - _last_check_ts)
            _last_hms = datetime.fromtimestamp(_last_check_ts, tz=_KST).strftime("%H:%M:%S")
            _itv = int(_monitor_interval or 0)
            if _itv > 0:
                _next_hms = datetime.fromtimestamp(
                    _last_check_ts + _itv, tz=_KST
                ).strftime("%H:%M:%S")
                return (
                    f"🩺 마지막 체크: {_last_hms} ({_ago}초 전)\n"
                    f"⏭ 다음 예상 체크: {_next_hms} (±{_itv}초 주기)\n"
                )
            return f"🩺 마지막 체크: {_last_hms} ({_ago}초 전)\n"
        except Exception:  # noqa: BLE001
            return ""

    positions = broker.positions
    if not positions:
        return (
            f"📭 오픈 포지션 없음\n"
            f"{_monitor_check_header()}"
            f"💰 잔고: <b>{broker.cash_balance:,.2f} USDT</b>"
        )

    def _pct(price, entry, is_long) -> Optional[float]:
        if price is None or not entry or entry <= 0:
            return None
        return (price - entry) / entry * 100 if is_long else (entry - price) / entry * 100

    try:
        from trade.manage.pyramiding_engine import (
            describe_addon_status as _addon_status,
            is_addon_enabled as _addon_on,
        )
        _addon_enabled = _addon_on()
    except Exception:  # noqa: BLE001
        _addon_enabled = False
        _addon_status = None  # type: ignore[assignment]

    lines = [
        f"💰 잔고: <b>{broker.cash_balance:,.2f} USDT</b>",
        _monitor_check_header().rstrip("\n"),
        "<b>📊 오픈 포지션</b>",
    ]
    for symbol, pos in positions.items():
        is_long = str(getattr(pos, "side", "long")).lower() in {"long", "positionside.long"}
        side_emoji = "🟢 LONG" if is_long else "🔴 SHORT"
        engine = getattr(pos, "signal_engine", "") or "—"
        entry = pos.entry_price
        # 보유 시간
        hold_str = ""
        opened = getattr(pos, "opened_at", None)
        if opened is not None:
            try:
                delta_min = int((datetime.now(_tz.utc) - opened).total_seconds() / 60)
                hold_str = f"{delta_min}m" if delta_min < 60 else f"{delta_min // 60}h{delta_min % 60}m"
            except Exception:  # noqa: BLE001
                hold_str = ""
        # 스타일 + 승격 이력 (B-PRO: DAY 정직 표시 · entry_trade_style 진입태그)
        _style_val = str(getattr(getattr(pos, "trade_style", ""), "value", getattr(pos, "trade_style", "")) or "scalp").lower()
        _entry_style_val = str(getattr(getattr(pos, "entry_trade_style", None), "value",
                                       getattr(pos, "entry_trade_style", None)) or "").lower()
        _promoted = getattr(pos, "promoted_at", None)
        if _style_val == "swing":
            if _promoted is not None:
                try:
                    _ph = _promoted.astimezone(_KST).strftime("%H:%M")
                    _pmin = int((datetime.now(_tz.utc) - _promoted).total_seconds() / 60)
                    style_str = f"SWING ⬆️ (승격 {_ph} KST, +{_pmin}분)"
                except Exception:  # noqa: BLE001
                    style_str = "SWING ⬆️"
            else:
                style_str = "SWING"
            if _entry_style_val and _entry_style_val != "swing":
                style_str += f" · 진입 {_entry_style_val.upper()}"
        elif _style_val == "day":
            style_str = "DAY (데이)"
        else:
            style_str = "SCALP (단타)"
        # 미실현 손익 + R-multiple — IMP-295: lastPrice 우선 valuation SSOT
        mark = _get_valuation_price(symbol)
        upnl_str = ""
        r_str = ""
        cur_pct = _pct(mark, entry, is_long) if mark else None
        if mark:
            upnl = pos.unrealized_pnl(mark)
            upnl_emoji = "📈" if upnl >= 0 else "📉"
            _cur_pct_txt = f" ({cur_pct:+.2f}%)" if cur_pct is not None else ""
            upnl_str = f"\n  {upnl_emoji} 미실현: <b>{upnl:+,.2f} USDT</b>{_cur_pct_txt}"
            try:
                from trade.manage.breakeven_r import compute_r_multiple
                r = compute_r_multiple(pos, mark)
                if r is not None:
                    r_str = f" ({r:+.2f}R)"
            except Exception:  # noqa: BLE001
                pass
        # 현재가(mark) 표시 — 진입가 대비 비교용 (주인님 요청 2026-06-05).
        # mark/cur_pct 는 위 valuation 에서 이미 산출(추가 fetch 없음). 조회불가 시 graceful.
        if mark:
            _cur_pct_str = f" ({cur_pct:+.2f}%)" if cur_pct is not None else ""
            cur_line = f"\n  💹 현재가: <code>{mark:,.4f}</code>{_cur_pct_str}"
        else:
            cur_line = "\n  💹 현재가: <i>조회 불가</i>"
        # MFE/MAE from trade_logger
        mfe_mae_str = ""
        if trade_logger is not None:
            try:
                ex = trade_logger.get_open_position_excursions(symbol)
                if ex is not None:
                    mfe_mae_str = (
                        f"\n  📊 MFE: <b>{ex['mfe_pct']:+.2f}%</b>"
                        f"  MAE: <b>{ex['mae_pct']:+.2f}%</b>"
                    )
            except Exception:  # noqa: BLE001
                pass
        # SL / TP 가격 + 손익률% (Track A)
        def _lvl(label, price) -> str:
            if price is None:
                return ""
            p = _pct(price, entry, is_long)
            pct_txt = f" ({p:+.2f}%)" if p is not None else ""
            return f"\n  {label} <code>{price:,.4f}</code>{pct_txt}"
        sl_line = _lvl("🛑 SL", getattr(pos, "stop_loss", None))
        tp1_line = _lvl("🎯 TP1", getattr(pos, "take_profit_1", None))
        tp2_line = _lvl("🎯 TP2", getattr(pos, "take_profit_2", None))
        # 1차/2차 진입가 (Track A) — 추매 시 entry_price=가중평균, initial=최초.
        init_entry = getattr(pos, "initial_entry_price", None)
        legs = int(getattr(pos, "pyramid_legs", 0) or 0)
        entry_line = f"  진입가: <code>{entry:,.4f}</code>"
        if init_entry is not None and abs(init_entry - entry) > (abs(entry) * 1e-6) and legs > 0:
            entry_line += f" (1차 <code>{init_entry:,.4f}</code>, 추매 {legs}차)"
        # 추매 상태 — B-PYR: R-트리거 SSOT(evaluate_addon). 구 %-profit·"스윙 후만" 표시 폐기.
        if _addon_status is not None:
            try:
                pyr_str = "\n  " + _addon_status(
                    pos, mark, addon_enabled=_addon_enabled, cur_pct=cur_pct,
                )
            except Exception:  # noqa: BLE001 — 표시 실패 시 최소 라벨
                pyr_str = "\n  🔁 추매: 상태 조회 실패"
        else:
            pyr_str = "\n  🔁 추매: 미설정" if not _addon_enabled else "\n  🔁 추매: R-트리거(evaluate_addon)"
        meta = f"\n  🎯 엔진: <i>{engine}</i>  📐 {style_str}"
        if hold_str:
            meta += f"  ⏱ 보유: {hold_str}"
        lines.append(
            f"\n{side_emoji} <b>{symbol}</b>{r_str}"
            f"{meta}\n"
            f"{entry_line}"
            f"  수량: <code>{pos.quantity:.6f}</code>  {pos.leverage}x"
            f"{cur_line}"
            f"{sl_line}{tp1_line}{tp2_line}"
            f"{upnl_str}{mfe_mae_str}{pyr_str}"
        )
    return "\n".join(lines)

def handle_stop(_msg: dict) -> str:
    logger.info("Stop command received via Telegram")
    with _state_lock:
        _state._shutdown_requested = True
    def _shutdown():
        time.sleep(2)
        with _state_lock:
            bot = _state.bot
        if bot:
            bot.stop()
        sys.exit(0)
    threading.Thread(target=_shutdown, daemon=True).start()
    return "🛑 봇 종료 중..."
