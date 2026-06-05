"""성장차트 시계열 (순수 함수, IO 없음) — PnL 개편 Phase 3.

대시보드 절대 USDT 곡선과 별개로 "발전 중인가"를 보는 3패널 + BTC 벤치마크:
  ① TWR (Time-Weighted Return) — 그날 시작자본 대비 일별 % 를 곱으로 체이닝.
     절대 USDT 가 아니라 시드 대비 성장률 → 입출금/시드변화에도 안 깨짐.
  ② rolling net-R — 건당 net R(수수료 반영)의 이동평균. 0선 돌파 = 지금 발전/퇴보.
  ③ underwater — TWR equity 의 고점 대비 낙폭(회복력) + BTC 벤치마크로 알파 분리.

모든 입력은 호출부(crypto_dashboard_state)가 파일/네트워크에서 모아 주입한다(테스트 결정성).
net-R = r_multiple_net (CleanPosition, fee 반영). gross 금지 (Phase 1 net 강제와 동일).
"""
from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Mapping, Optional, Sequence


def build_twr_series(
    daily_series: Sequence[Mapping[str, Any]],
    starting_equity: float,
) -> List[dict]:
    """일별 net 손익 → TWR 누적 % 곡선 (패널 ①).

    daily_series: [{"date","pnl"(net USDT)}...] 시간순(load_crypto_data 의 'daily').
    각 날 daily_pct = pnl / 그날시작자본, 그날시작자본 = 이전날까지 누적 반영.
    반환 [{date, equity_start, daily_pct, twr_cum_pct}].
    """
    out: List[dict] = []
    if not starting_equity or starting_equity <= 0:
        return out
    equity = float(starting_equity)
    factor = 1.0
    for row in daily_series:
        equity_start = equity
        # Codex S1: 누적 손실로 자본이 이미 소진(≤0)되면 이후 수익률 정의 불가 → 시계열 종료.
        if equity_start <= 0:
            break
        pnl = float(row.get("pnl", 0.0) or 0.0)
        daily_pct = pnl / equity_start
        growth_factor = 1.0 + daily_pct
        if growth_factor <= 0.0:
            # 단일일 손실이 그날 자본 전체를 소진(청산) → -100% 종료점 기록 후 중단
            # (factor 가 음수로 가서 이후 전 구간 부호 오염되는 것 차단).
            out.append({
                "date": row.get("date"),
                "equity_start": round(equity_start, 4),
                "daily_pct": round(daily_pct * 100.0, 4),
                "twr_cum_pct": -100.0,
            })
            break
        factor *= growth_factor
        out.append({
            "date": row.get("date"),
            "equity_start": round(equity_start, 4),
            "daily_pct": round(daily_pct * 100.0, 4),
            "twr_cum_pct": round((factor - 1.0) * 100.0, 4),
        })
        equity = equity_start + pnl   # 다음날 시작자본 = 실현손익 반영
    return out


def build_rolling_net_r(
    positions: Sequence[Any],
    *,
    window: int = 20,
) -> List[dict]:
    """건당 net-R 이동평균 (패널 ②). positions = CleanPosition (close_ts, r_multiple_net).

    close_ts 시간순 정렬 후 rolling mean. window 미만 구간도 부분평균을 내되 n_in_window
    로 표본 부족을 표시(렌더러가 회색 처리 → 표본 게이트는 Phase 4). net-R None(SL無)은 제외.
    반환 [{idx, date, net_r, rolling_net_r, n_in_window}].
    """
    window = max(1, int(window))   # Codex S3: window<=0 직접호출 시 0-division 방지
    valid = [
        p for p in positions
        if isinstance(getattr(p, "r_multiple_net", None), (int, float))
    ]
    valid.sort(key=lambda p: str(getattr(p, "close_ts", "") or ""))
    out: List[dict] = []
    win: deque = deque(maxlen=window)
    for i, p in enumerate(valid):
        nr = float(p.r_multiple_net)
        win.append(nr)
        out.append({
            "idx": i + 1,
            "date": str(getattr(p, "close_ts", "") or "")[:10],
            "net_r": round(nr, 4),
            "rolling_net_r": round(sum(win) / len(win), 4),
            "n_in_window": len(win),
        })
    return out


def build_underwater(twr_series: Sequence[Mapping[str, Any]]) -> List[dict]:
    """TWR equity 고점 대비 낙폭 (패널 ③). build_twr_series 출력을 받는다.

    drawdown 은 equity 비율 기준: (1+cum/100)/(1+peak/100) - 1. 반환
    [{date, twr_cum_pct, peak_pct, drawdown_pct}]. drawdown_pct ≤ 0 (고점=0).
    """
    out: List[dict] = []
    peak = 0.0
    for row in twr_series:
        cum = float(row.get("twr_cum_pct", 0.0) or 0.0)
        peak = max(peak, cum)
        eq = 1.0 + cum / 100.0
        pk = 1.0 + peak / 100.0
        drawdown = (eq / pk - 1.0) * 100.0 if pk else 0.0
        out.append({
            "date": row.get("date"),
            "twr_cum_pct": round(cum, 4),
            "peak_pct": round(peak, 4),
            "drawdown_pct": round(drawdown, 4),
        })
    return out


def build_benchmark(btc_closes_by_date: Optional[Mapping[str, float]]) -> List[dict]:
    """BTC 단순보유 누적 % (패널 ③ 회색 오버레이, 알파 분리용).

    btc_closes_by_date: {YYYY-MM-DD: close}. 첫 날 종가 기준 정규화. 비거나 base=0 이면 [].
    반환 [{date, btc_cum_pct}].
    """
    if not btc_closes_by_date:
        return []
    dates = sorted(btc_closes_by_date)
    base = float(btc_closes_by_date[dates[0]] or 0.0)
    if base <= 0:
        return []
    return [
        {"date": d, "btc_cum_pct": round((float(btc_closes_by_date[d]) / base - 1.0) * 100.0, 4)}
        for d in dates
    ]


def build_growth(
    daily_series: Sequence[Mapping[str, Any]],
    starting_equity: float,
    positions: Sequence[Any],
    *,
    btc_closes_by_date: Optional[Mapping[str, float]] = None,
    window: int = 20,
) -> Dict[str, Any]:
    """3패널 + 벤치마크 통합 빌더. crypto_dashboard_state 가 입력을 모아 호출."""
    twr = build_twr_series(daily_series, starting_equity)
    rolling = build_rolling_net_r(positions, window=window)
    underwater = build_underwater(twr)
    # Codex S1: BTC 벤치마크를 TWR 기간 [첫 매매일..마지막 매매일] 로 정렬해야 alpha 가 동일
    # 구간 비교가 된다(미정렬 시 마지막 매매 이후 BTC 움직임이 alpha 에 섞여 materially wrong).
    # date 문자열(YYYY-MM-DD)은 사전식=시간순. base/final 둘 다 매매 구간 경계로 고정.
    aligned_btc = btc_closes_by_date
    if btc_closes_by_date and twr:
        lo, hi = twr[0]["date"], twr[-1]["date"]
        aligned_btc = {d: c for d, c in btc_closes_by_date.items() if lo <= d <= hi}
    benchmark = build_benchmark(aligned_btc)

    final_twr = twr[-1]["twr_cum_pct"] if twr else 0.0
    max_dd = min((u["drawdown_pct"] for u in underwater), default=0.0)
    final_btc = benchmark[-1]["btc_cum_pct"] if benchmark else None
    alpha = round(final_twr - final_btc, 4) if final_btc is not None else None

    return {
        "twr": twr,
        "rolling_net_r": rolling,
        "underwater": underwater,
        "benchmark_btc": benchmark,
        "meta": {
            "starting_equity": round(float(starting_equity), 4) if starting_equity else None,
            "rolling_window": window,
            "n_trades_net_r": len(rolling),
            "twr_final_pct": final_twr,
            "max_drawdown_pct": round(max_dd, 4),
            "btc_final_pct": final_btc,
            "alpha_vs_btc_pct": alpha,   # TWR − BTC: 시장 대비 초과(내 실력분)
            # 투명성(Codex S2): alpha 는 arithmetic proxy(동일 매매구간 정렬), TWR 은
            # realized-only(open/unrealized 미반영, 주인님 의도=그날 시작자본 대비 실현 %).
            "alpha_method": "arithmetic_aligned",
            "twr_basis": "realized_only",
        },
    }
