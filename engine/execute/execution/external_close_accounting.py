"""engine/execute/execution/external_close_accounting.py — ghost-drop(외부/native 청산) 회계 헬퍼.

문제 (Codex xhigh 안전감사 S1, 2026-06-07):
- 거래소 native STOP(disaster_stop)·외부·수동 청산으로 포지션이 닫히면 봇의 정상
  청산경로 ``PositionMonitor._close_full`` 을 거치지 않고, ``reconcile_runtime`` 의
  ghost-drop(``del self._positions[symbol]``)으로만 감지된다.
- 그 결과 (1) ``risk_engine.record_trade_result()`` 미호출 → 일손실 한도·연속손실
  킬스위치가 native/외부 청산 손실을 **누락 카운팅**(리스크 게이트 우회), (2)
  ``trade_logger`` exit 미기록 → 학습 귀속(attribution)이 그 거래를 놓침.

본 모듈은 ghost-drop 시 **실현손익을 거래소 SSOT(userTrades)에서 산출**하는 순수
(I/O 없는) 헬퍼를 제공한다. 실거래 무접촉 — 회계/기록 전용. PositionMonitor 가 이 결과로
``record_trade_result`` + ``_log_exit`` 를 호출한다(engine/execute/execution/position_monitor.py).

실현손익 SSOT = userTrades (positionRisk 는 청산 후 stale 가능 — feedback_exchange_position_ssot).
``realizedPnl`` 은 commission 제외 gross — ``BinanceFuturesVirtualBroker._build_fill`` 의
``realized_pnl=(price-entry)*qty`` 및 ``_close_full`` 의 record 규약(gross)과 일치한다.

이중카운트 회피 (비중첩):
- 부분익절(TP1) 후 잔량이 외부청산되는 경우, TP1 의 실현손익은 이미 ``_close_partial``
  의 ``record_trade_result`` 로 기록됐다. 따라서 본 헬퍼는 **잔량(target_qty)만큼만**,
  거래소 청산-측 체결을 **최근순(most-recent-first)** 으로 채워 실현손익을 산출한다 →
  더 오래된 TP1 체결은 닿지 않아 이중카운트가 구조적으로 발생하지 않는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Tuple

# qty 매칭 허용오차 — 거래소 step_size 라운딩보다 충분히 작은 절대 epsilon.
_QTY_EPS = 1e-9


def is_ghost_drop_accounting_enabled() -> bool:
    """ghost-drop 회계 반영 토글(rollback 플래그).

    default ON — 정합성/버그 수정(누락 카운팅 복원)은 testnet 검증 환경에서 켜고 관측한다
    (CLAUDE.md IMP 프로세스 · feedback_verified_features_default_on). ``=0/false/no/off``
    시 회계 미반영(기존 동작 = ghost-drop 알림만, 회계 누락) 으로 byte-identical 롤백.
    """
    return os.getenv("CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class ExternalCloseAccounting:
    """userTrades 로 산출한 외부청산 회계 결과.

    realized_pnl: 청산-측 체결의 gross 실현손익 합(commission 제외 — _close_full 규약 일치).
    commission:   동 체결의 수수료 합(net-R 재구성용 — trade_logger fee 로 전달).
    exit_price:   동 체결의 수량가중 평균 청산가(VWAP).
    matched_qty:  실제 매칭된 청산 수량(= target_qty, 커버 실패 시 None 반환이므로 항상 충족).
    trade_count:  매칭에 사용된 체결 row 수.
    """
    realized_pnl: float
    commission: float
    exit_price: float
    matched_qty: float
    trade_count: int
    terminal_trade_id: int  # 매칭된 청산 체결 중 최대 거래id — dedup identity(0=미상).


def compute_external_close_pnl(
    trades: Iterable[Any],
    *,
    is_long: bool,
    target_qty: float,
    end_ms: Optional[int] = None,
    qty_eps: float = _QTY_EPS,
) -> Optional[ExternalCloseAccounting]:
    """userTrades(raw list) 에서 외부청산 ``target_qty`` 만큼의 실현손익/수수료/VWAP 산출.

    순수 함수 — I/O 없음. 거래소 응답을 그대로 받는다.

    Args:
        trades: GET /fapi/v1/userTrades 응답 row 들. 각 row 는 dict-like 로
            ``side``("BUY"/"SELL"), ``qty``, ``price``, ``realizedPnl``, ``commission``,
            ``time``(ms), ``id`` 를 가진다(문자열/숫자 혼용 허용 — 방어적 파싱).
        is_long: 청산 대상 포지션이 LONG 인지. LONG 청산-측 체결 = SELL, SHORT = BUY.
        target_qty: 외부청산된 수량(= ghost-drop 직전 로컬 포지션 잔량).
        end_ms: lookahead 바운드(Codex S1) — ghost-drop 탐지시각(+skew grace) ms. 이보다 나중
            체결은 제외(탐지 이후 발생한 무관한 체결이 최근순 매칭에 끼어 손익/streak 오염 차단).
            None 이면 미적용.
        qty_eps: 수량 매칭 허용오차.

    Returns:
        ExternalCloseAccounting — 청산-측 체결(realized≠0)이 ``target_qty`` 를 **정확히** 커버할 때.
        None — 커버 부족이거나 단일 체결이 잔량 초과(오염 의심)일 때(호출자가 보수적 추정 폴백).
        target_qty<=0 이면 None.

    No-slice 정책(Codex 퀀트감사 S1): reduce-only 청산은 청산-측 체결 합이 정확히 포지션
    수량과 일치 → 최근순으로 **온전한 체결만** 더하면 경계에서 정확히 target 에 도달한다(slice
    불필요). 어떤 체결을 더하면 target 을 초과한다면, 그 체결은 단일 row 에 close+open 이 섞인
    flip 또는 무관한 추가 청산-측 volume 일 수 있다(realizedPnl 의 qty-선형 안분이 부정확) →
    안분(slice) 하지 않고 중단 → 커버 부족 → None(추정 폴백). 이로써 flip/open 오염을 회계에서
    배제하고, 깨끗·정확히 일치하는 경우만 거래소 realizedPnl 을 그대로 채택한다.
    """
    if target_qty is None or target_qty <= qty_eps:
        return None

    close_side = "SELL" if is_long else "BUY"
    rows: list[dict] = []
    for t in trades:
        try:
            getter = t.get if hasattr(t, "get") else (lambda k, d=None: getattr(t, k, d))
            if str(getter("side", "")).strip().upper() != close_side:
                continue
            trade_ms = int(getter("time", 0) or 0)
            if end_ms is not None and trade_ms > end_ms:
                continue  # lookahead 바운드 — 탐지 이후 체결 제외(Codex S1)
            qty = abs(float(getter("qty", 0.0) or 0.0))
            if qty <= qty_eps:
                continue
            realized = float(getter("realizedPnl", 0.0) or 0.0)
            # realizedPnl==0 = 개시/추매(opening) 체결이거나 정확한 breakeven. 특히 청산 후
            # 반대방향 신규 진입(open)도 같은 exchange side 라 side 필터만으로는 섞인다(Codex
            # 안전감사 S1: 손실 close 가 더 '최신' zero-realized open 에 밀려 매칭에서 누락 →
            # realized=0 반환 → 손실 누락 카운팅). '실제 손익을 실현한 청산 체결' 만 남겨 이를
            # 배제한다. 진짜 breakeven close(손익 정확히 0)는 누락 시 커버 부족 → 추정 폴백
            # (보수적 ≤0)로 처리되어 손실게이트엔 안전 방향.
            if realized == 0.0:
                continue
            rows.append(
                {
                    "qty": qty,
                    "price": float(getter("price", 0.0) or 0.0),
                    "realized": realized,
                    "commission": float(getter("commission", 0.0) or 0.0),
                    "time": trade_ms,
                    "id": int(getter("id", 0) or 0),
                }
            )
        except (TypeError, ValueError):
            continue

    if not rows:
        return None

    # 최근순(most-recent-first) — 외부청산 체결은 항상 과거 TP1 부분익절보다 나중.
    rows.sort(key=lambda r: r["time"], reverse=True)

    realized = 0.0
    commission = 0.0
    notional = 0.0
    matched = 0.0
    count = 0
    terminal_id = 0
    for r in rows:
        if matched + qty_eps >= target_qty:
            break
        if matched + r["qty"] > target_qty + qty_eps:
            # 이 체결을 더하면 target 초과 = 청산-측 volume 이 잔량 초과(flip/open 혼입 등 오염
            # 의심). slice(부분 안분)는 close+open 혼합 체결에서 realizedPnl 안분이 부정확 →
            # 중단 → 커버 부족으로 None(추정 폴백). 깨끗히 일치하는 경우만 채택.
            break
        realized += r["realized"]
        commission += r["commission"]
        notional += r["price"] * r["qty"]
        matched += r["qty"]
        count += 1
        if r["id"] > terminal_id:
            terminal_id = r["id"]

    # 커버 실패(온전 체결로 target 정확 도달 못함): 손실 누락 위험 → None(호출자 추정 폴백).
    if matched + qty_eps < float(target_qty):
        return None

    exit_price = notional / matched if matched > qty_eps else 0.0
    return ExternalCloseAccounting(
        realized_pnl=realized,
        commission=commission,
        exit_price=exit_price,
        matched_qty=matched,
        trade_count=count,
        terminal_trade_id=terminal_id,
    )


def conservative_risk_pnl(
    *,
    is_long: bool,
    entry: float,
    stop_loss: Optional[float],
    mark: Optional[float],
    qty: float,
) -> float:
    """추정 폴백 시 risk_engine 에 반영할 **보수적(≤0)** 실현손익(Codex 안전감사 S1).

    userTrades 미가용이라 청산가가 불확실할 때, stale-favorable mark 가 실제 손실을 가짜
    이익(또는 0)으로 만들어 일손실 게이트를 완화하거나 연속손실 streak 을 reset 하는 우회를
    막는다. 가용한 좌표(mark/SL/entry) 중 **손실 방향 worst** 를 청산가로 가정한다:
      - LONG : exit = min(가용 {mark, SL, entry})  → realized = (exit-entry)*qty ≤ 0
      - SHORT: exit = max(가용 {mark, SL, entry})  → realized = (entry-exit)*qty ≤ 0
    entry 는 항상 후보(검증된 양수) → 결과는 항상 ≤0(과대 손실은 손실게이트엔 안전 방향, 단
    학습용 trade_logger 에는 이 값이 아니라 mark 기반 추정가가 EXTERNAL_CLOSE_ESTIMATE 로 기록).

    disaster_stop(보호 STOP)은 통상 손실 청산이므로 worst-of 가 SL 손실을 포착해 '0 카운팅
    (원 S1 버그)' 보다 정확하다. entry<=0 면 0.0(상위에서 이미 가드).

    B-S1 한계(Codex 감사 → S2 수용, 2026-06-07): SL=None(adopted orphan) **이고** mark 미가용/
    favorable 이면 candidates=[entry] → 결과 0(손실 미반영). userTrades 미가용 fallback 한정이고
    (binance_virtual 은 fetch_user_trades 존재 → verified 지배) 가격 정보 전무 시 손실을 **날조하지
    않는** 보수적 선택이다(0=skip → streak 미오염, daily_pnl 1건 미반영=under-protect 방향이나
    fabrication 회피). 완전해소는 청산가 SSOT(userTrades) 확보가 선결 — 추정으로 손실 날조 금지.
    """
    if entry <= 0 or qty <= 0:
        return 0.0
    candidates = [entry]
    try:
        if mark is not None and float(mark) > 0:
            candidates.append(float(mark))
    except (TypeError, ValueError):
        pass
    try:
        if stop_loss is not None and float(stop_loss) > 0:
            candidates.append(float(stop_loss))
    except (TypeError, ValueError):
        pass
    if is_long:
        exit_px = min(candidates)
        return (exit_px - entry) * qty
    exit_px = max(candidates)
    return (entry - exit_px) * qty


def estimate_external_exit_price(
    symbol: str,
    position: Any,
    mark_prices: Optional[dict],
) -> Tuple[float, str]:
    """userTrades 미가용 시 추정 청산가 + basis 라벨.

    폴백 순서: 마지막 관측 mark → native STOP(=SL) → 진입가. ``_notify_external_close`` 의
    추정 표기와 동일 산식/라벨(0-D 정직 표기 — 추정을 'mark 기준' 으로 단언하지 않음).
    회계와 알림이 같은 추정 청산가를 쓰도록 SSOT 화한다.

    Returns: (exit_price, basis_label). entry<=0 이고 mark/SL 도 없으면 (0.0, ...).
    """
    entry = float(getattr(position, "entry_price", 0.0) or 0.0)
    sl = getattr(position, "stop_loss", None)
    mark = mark_prices.get(symbol) if mark_prices else None
    if mark is not None and float(mark) > 0:
        return float(mark), "마지막 mark"
    if sl is not None and float(sl) > 0:
        return float(sl), "native STOP(SL)"
    return entry, "진입가(가격 미상)"
