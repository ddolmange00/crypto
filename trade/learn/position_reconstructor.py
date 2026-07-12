"""trade/learn/position_reconstructor.py — Data Integrity Engine (Layer 3).

⭐ 2026-05-30 자가발전 Step 0.5 — 외부 AI 협의 설계.
배경: 원본 trade_log 는 partial+final 청산을 *각각 독립 거래*로 기록 → 승/패·손익
이중집계(감사: 16건 중 11건), daily_self_review 는 수수료·qty 무시 별도 산식(8건 승패
뒤집힘). 학습이 이 오염을 먹으면 "더 정교한 쓰레기"가 된다.

원칙 (History Repair O / History Rewrite X):
- **원본은 절대 수정하지 않는다 (immutable).** 본 모듈은 *읽기만* 하고 *깨끗한 파생
  데이터셋*을 산출한다. 학습·통계는 이 파생본만 소비.
- 허용(Repair): 같은 position 의 partial+final 을 **하나의 포지션 P&L 로 결정적 병합**,
  수수료 정확 합산, R 을 초기 진입가·초기 SL 기준으로 산출.
- 금지(Rewrite): 결과(승/패) 추측·변경 절대 금지. 복구 불가·불일치 데이터는 **격리
  (quarantine)** 하고 학습에서 제외 (추측해서 끼워넣지 않는다).

재구성 단위: opener 1행(addon 은 merge_addon_entry 로 이미 1행에 병합됨) + 그 opener 를
가리키는(pair_id==opener.id) 모든 close-side 행(partial 들 + final).
포지션 종료 판정: opener.pair_id 가 final closer id 로 채워졌으면 CLOSED.
"""

from __future__ import annotations

import math
import os
import statistics
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import List, Optional

from trade.execute.price_divergence import symbol_threshold_bps  # IMP-372
from trade.learn.ledger_venue import filter_trades_by_venue  # IMP-354

_QTY_TOL = 1e-6
_OVERCLOSE_TOL = 1.01  # 청산 합계가 opener qty 의 101% 초과면 불일치 → 격리
_UNDERCLOSE_TOL = 0.99  # IMP-311: 청산 합계가 opener qty 의 99% 미만이면 불일치 → 격리 (over-close 와 대칭)


@dataclass
class CleanPosition:
    symbol: str
    direction: str            # LONG | SHORT
    signal: str               # engine name (attribution key)
    open_ts: str
    close_ts: str
    avg_entry_price: float     # opener.price (addon 가중평균)
    total_qty: float
    n_legs: int                # 청산 leg 수 (partial+final)
    has_addon: bool
    gross_pnl: float           # 가격×수량 (절대, 통화단위)
    total_fee: float           # 진입 fee 1회 + 각 청산 fee
    net_pnl: float             # gross - fee
    pnl_pct: float             # net / (avg_entry × total_qty) × 100
    outcome: str               # win | loss | breakeven
    r_multiple: Optional[float]  # 초기 진입가·초기 SL 기준 (gross, 수수료 미반영). 산출불가 시 None
    r_multiple_net: Optional[float] = None  # net_pnl / (초기risk × qty) — fee 반영 R (학습 신호). 산출불가 시 None
    regime: Optional[str] = None  # 체결 시점 regime (Step1 에서 채워짐)
    # style-separation S5(P2-1): opener.trade_style(scalp/day/swing) carry. opener 레코드는 진입
    # 시점 1회 기록이라 현재 진입 스타일이나, **승격-불변 보장은 없다**(래거시/재로그 시 보유 스타일
    # 혼입 가능) → by_style 귀속의 승격-robust SSOT 는 아래 entry_trade_style. "" = 미계측 opener.
    trade_style: str = ""
    # M-E(2026-07-12) 소비 배선: 진입 시점 스타일 태그 carry(opener.entry_trade_style 우선, 결측 시
    # trade_style 폴백=하위호환). trade_style 은 승격(scalp→swing) 반영 보유 스타일이라 by_style
    # 귀속 시 승격분이 SWING 으로 오귀속(dashboard 는 close-레코드 소비) → 진입 SCALP 를 보존하는 이
    # 필드가 **승격-불변 attribution 키**. 결측(레거시/미계측) → trade_style 과 동일(byte-identical).
    entry_trade_style: str = ""
    # E5-잔여(2026-07-12) 소비 배선: 진입 시점 analysis_score carry(opener.entry_score, 결측 None).
    # calibrate 재측정 입력 — 0=미채점도 유효 데이터라 키 부재(None)와 구분(_int_or_none). 순수 라벨.
    entry_score: Optional[int] = None
    # P3-2 (S5 by_strategy): opener.strategy_id carry(미태깅 opener → ""). signal 처럼 결정적
    # attribution 키 — data_rollup.aggregate_trade_log_positions 가 (strategy_id, signal, direction)
    # by_strategy 집계에 소비. 미태깅("")은 "untagged" 버킷으로 격리(실전략 키 병합 금지).
    strategy_id: str = ""
    # 엔진 귀속 SSOT: opener.source_engine carry(발원 엔진 — scenario 단일경로 이후 signal 은
    # "ZoneScenario" 로 붕괴, 원엔진은 source_engine 에만 잔존). data_rollup by_strategy 가 signal
    # 차원을 (source_engine or signal) 로 해소. 미보존 opener → ""(기존 signal 폴백, 하위호환).
    source_engine: str = ""
    build_id: str = ""            # 진입 시점 코드 버전 (Phase 2 stamp) — epoch 귀속용(Phase 4)
    # IMP-307: evidence watermark 용 식별자(자가발전 동일-데이터 재학습 차단). reconstruct 가 채움.
    opener_id: str = ""
    final_close_id: str = ""
    closer_ids: tuple = ()
    # IMP-337 (S1-4 P4): fill_vs_trigger 괴리 학습/Kelly 오염 가드용 metadata (additive).
    # worst = 청산 leg 중 |fill_vs_trigger_bps| 최대(부호 보존) = 포지션 괴리 상한. None=미측정
    # (legacy/trigger 미보유 — 0 아님). measured/missing = bps 보유/미보유 청산 leg 수.
    worst_fill_vs_trigger_bps: Optional[float] = None
    measured_close_legs: int = 0
    missing_fill_bps_legs: int = 0
    # IMP-372: 진입 stale 체결가 → 가짜 0분 TP1 win (학습오염). reconstruct 가 entry-side
    # 괴리로 판정해 채움. True = 학습/Kelly 코호트에서 격리(표시/리포트는 현행 유지 — B+ 설계).
    entry_stale_fake_win: bool = False
    # IMP-372 v2 (2026-06-27): opener 의 entry-side 괴리(체결가 vs 진입시점 live mark[mainnet],
    # 부호 보존 bps). venue 의존 해석: paper=entry staleness(PRIMARY 판정 입력), binance_virtual=
    # testnet↔mainnet venue 괴리(진단용, 격리엔 미사용 — venue-gate). None = 미측정(레거시/addon
    # merge 무효화). 표시/리포트 경로 무영향(additive metadata).
    entry_fill_vs_trigger_bps: Optional[float] = None
    # ghost-drop S1 (2026-06-07, Codex E-S1): userTrades 미검증 외부/native 청산(추정 폴백).
    # 추정 청산가는 favorable mark 면 가짜 win 을 만들 수 있어(risk_engine 은 보수 ≤0 반영하나
    # learning 은 추정가로 net 재구성) 학습/Kelly 코호트에서 격리. closer 의 exit_reason 에
    # EXTERNAL_CLOSE_ESTIMATE 가 있으면 True. 검증(EXTERNAL_CLOSE, userTrades 실손익)은 False(실데이터 유지).
    external_close_estimate: bool = False


@dataclass
class OpenPartialRealized:
    """IMP-368: 미청산 포지션의 부분익절(TP1 등) leg 별 실현 net.

    reconstruct_positions 는 미청산(pair_id=None)을 학습/closed cohort 에서 제외한다
    (P&L 미확정 — 올바름). 그러나 부분익절로 이미 '챙긴' 실현분은 대시보드 누적 수익실현
    (=은행에 챙긴 돈)에 반영돼야 한다(주인님 지적 2026-06-05). net_realized 는 entry_fee 를
    청산비율(cq/oqty)로 안분해 round-trip net 과 정합(완전청산 시 누적 total 이 튀지 않음).
    학습/win_rate/per-engine 은 closed cohort(positions) 그대로 — 불변."""
    symbol: str
    direction: str
    signal: str
    close_ts: str
    net_realized: float
    closed_qty: float
    opener_qty: float
    # P3-2: opener.strategy_id carry(미태깅 → ""). signal 대칭 유지 — 현재 by_strategy 집계는
    # closed cohort(positions)만 소비하고 open_partials 는 미소비이나, signal 처럼 attribution 키를
    # 함께 보존한다(누락 시 미래 open-partial by_strategy 뷰에서 재배선 필요).
    strategy_id: str = ""
    # 엔진 귀속 SSOT: opener.source_engine carry — CleanPosition 대칭 유지(미래 open-partial
    # by_strategy 뷰가 source_engine 우선 해소를 재배선 없이 소비하도록). 미보존 opener → "".
    source_engine: str = ""


@dataclass
class ReconResult:
    positions: List[CleanPosition] = field(default_factory=list)  # CLOSED clean
    quarantined: List[dict] = field(default_factory=list)         # {opener_id, reason, ...}
    audit: List[str] = field(default_factory=list)
    # IMP-368: 미청산 포지션의 부분익절 실현분(leg 별). closed cohort 와 분리(학습 불변).
    open_partials: List[OpenPartialRealized] = field(default_factory=list)

    def n_closed(self) -> int:
        return len(self.positions)


def _is_open_side(t: dict) -> bool:
    d = t.get("direction"); s = t.get("side")
    return (d == "LONG" and s == "BUY") or (d == "SHORT" and s == "SELL")


def _is_close_side(t: dict) -> bool:
    d = t.get("direction"); s = t.get("side")
    return (d == "LONG" and s == "SELL") or (d == "SHORT" and s == "BUY")


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _int_count(v) -> int:
    """opener count 필드(addon_count/ladder_leg_count)를 안전 int 로. NaN/Inf/invalid → 0.

    ⚠️ ``int(_f(v))`` 직접 쓰면 안 된다 — ``_f(float('nan'))`` 는 float(nan) 이 성공해 NaN 을
    그대로 반환하고(default 는 TypeError/ValueError 경로에만 작동) ``int(nan)`` 이 ValueError,
    ``int(inf)`` 가 OverflowError 를 던진다 → corrupt ledger row 1개가 reconstruct_positions 전체를
    크래시(reconstructor 의 corrupt-row 내성 계약 위반, deep-review S2). isfinite 선검사로 차단."""
    f = _f(v, 0.0)
    if not math.isfinite(f):
        return 0
    try:
        return int(f)
    except (TypeError, ValueError, OverflowError):
        return 0


def _int_or_none(v) -> Optional[int]:
    """optional int 라벨(entry_score 등)을 안전 int 로. 부재/NaN/Inf/invalid → None.

    _int_count 와 달리 **부재를 0 아닌 None 으로 보존** — entry_score 0=미채점(유효 데이터)과
    키 부재(None)를 구분해야 calibrate 재측정 표본이 오염되지 않는다(키 부재≠0). corrupt-row
    내성(문자열/NaN 이 reconstruct 전체를 크래시하지 않도록) = _int_count 와 동일 계약."""
    if v is None:
        return None
    f = _f(v, default=float("nan"))
    if not math.isfinite(f):
        return None
    try:
        return int(f)
    except (TypeError, ValueError, OverflowError):
        return None


# ── IMP-372: 진입 stale 체결가 → 가짜 0분 TP1 win 학습격리 ────────────────────────
# 버그: 진입 MARKET 이 신호가(=15m 캔들 close, stale)로 체결 → live mark 가 이미 TP1 너머라
# 진입 직후(≤window초) TP1 partial 발화 = 가짜 즉시익절. close-side fill_vs_trigger 가드
# (IMP-337)는 close row bps≈1.0 이라 못 잡음(close fill≈close trigger). (실오염 건 opener
# a17d0fed: 163bps.)
#
# v2 (2026-06-27, deep-review focus=learning-loop 적발): v1 의 proxy 휴리스틱(최초 close
# trigger_price 를 '진입시점 live mark' 의 proxy 로 사용)은 **정상 빠른 스캘프 TP1 승리를
# 오격리**했다. trigger_price 는 TP1 *발화시점* mark 라, 진입이 fresh(체결≈진입시점 mark)였고
# 가격이 60초 내 TP1 로 genuine 이동한 승리도 |entry−trigger|≈TP1거리(1.5×ATR)>임계 가 되어
# 조건④ 충족 → window(60s)만이 유일 방어. 그런데 1m/3m 스캘프는 <60s TP1 이 정상(설계상
# CRYPTO_SCALP_1M_ENABLED=1, TP1=entry+rr·ATR) → 방어 붕괴. scalp 가 opener 의 49.5% →
# Kelly·self_evolution 코호트에서 '빠르게 이긴' 거래만 체계적 누락 → 엔진 net-R/win_rate 하향
# 편향 → 우량 스캘프 부당 강등.
#
# v2 수정: **entry-side 괴리를 직접 측정**한다(close-side fill_vs_trigger 의 entry 대칭 —
# IMP-337 가 잔여 갭으로 남긴 부분). executor 가 진입시점 live mark(reprice live_ref = 공개
# mainnet mark)를 opener.entry_trigger_price 로 기록, trade_logger 가 entry_fill_vs_trigger_bps
# 도출. 재구성기 PRIMARY = |entry_fill_vs_trigger_bps|>임계(proxy·window 불요).
#
# ⚠️ v2.1 (deep-review S2 2건 반영): 위 측정은 **venue 의존**이다 — paper 는 fill=신호가(mainnet
# anchor)라 값=진짜 staleness(=reprice 사후 drift 와 동치)지만, binance_virtual 은 fill=testnet
# avgPrice ≠ mainnet mark 라 값=testnet↔mainnet venue noise(staleness 아님). 또 P1(stale 신호가
# 체결)은 paper `_fill_locked` 전용 현상이고 testnet 은 live 체결이라 미발생. 따라서 entry-stale
# 판정은 **paper 행에만** 적용한다(venue-gate) — binance_virtual(권장 런타임, opener 의 ~56%)에서
# 정상 빠른 스캘프를 venue noise 로 부당 제외하던 오격리 차단. addon/ladder 병합 진입(평단)은
# leg1 측정과 desync + 단일leg 0분 fake win 정의 밖이라 미판정(multi-leg gate). binance_virtual
# 의 entry-side venue artifact 는 close-side 왕복 가드(IMP-337)가 담당. fresh fill(정상 스캘프)=
# 괴리≈slippage→미격리, stale fill(paper, 신호가 체결)=괴리 큼→격리. 레거시 paper 행(entry-side
# 미측정, frozen)만 구 proxy 휴리스틱 폴백(a17d0fed 유지). 보수적 격리(학습 위생).


def entry_stale_guard_enabled() -> bool:
    """진입 stale fake-win 학습격리 ON/OFF. 기본 ON(정합성 가드, testnet=검증환경).
    fail-closed: 명시적 false 토큰(0/false/no/off)만 OFF. env ``CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED``."""
    raw = (os.environ.get("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def external_close_estimate_guard_enabled() -> bool:
    """ghost-drop 추정 외부청산 학습격리 ON/OFF. 기본 ON(정합성 가드, testnet=검증환경).
    fail-closed: 명시적 false 토큰만 OFF. env ``CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED``."""
    raw = (os.environ.get("CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def entry_stale_fakewin_window_sec() -> float:
    """opener→최초 close leg 최대 경과초(이 안에 TP1 = 가짜 즉시익절 후보). 기본 60.
    <=0/오입력 → 60. env ``CRYPTO_ENTRY_STALE_FAKEWIN_WINDOW_SEC``."""
    raw = os.environ.get("CRYPTO_ENTRY_STALE_FAKEWIN_WINDOW_SEC")
    if raw is None or raw == "":
        return 60.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 60.0
    return v if (math.isfinite(v) and v > 0) else 60.0


def _entry_side_divergence_bps(opener: dict) -> Optional[float]:
    """opener 에 기록된 entry-side 괴리 magnitude(bps). 미기록/무효 → None.

    IMP-372 (2026-06-27): executor 가 진입시점 live mark(reprice live_ref = **공개 mainnet** mark)를
    ``entry_trigger_price`` 로 기록, trade_logger 가 ``entry_fill_vs_trigger_bps``
    (= (fill/live_mark − 1)·1e4)를 도출.

    ⚠️ **이 값의 의미는 venue 의존**(deep-review S2):
      · paper: fill = market_price = signal.entry_price(reprice 가 mainnet live_ref 로 anchor)
        → fill 과 live_mark 가 *동일 mainnet 프레임* → 값 = 진짜 entry **staleness**.
      · binance_virtual: fill = testnet avgPrice(_build_fill) ≠ mainnet mark → 값 = testnet↔mainnet
        **venue 괴리(noise)** 지 staleness 아님. 그래서 stale 판정은 paper 행에만 적용한다
        (호출측 _detect_entry_stale_fake_win 의 venue-gate). 부호 무관 magnitude(NaN/Inf → None)."""
    raw = opener.get("entry_fill_vs_trigger_bps")
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return abs(v) if math.isfinite(v) else None


def _detect_entry_stale_fake_win(
    opener: dict, closers: List[dict], *, symbol: str, direction: str, entry: float,
) -> bool:
    """진입 stale 체결가로 인한 가짜 0분 TP1 win 인가 (학습격리 판정).

    ─ VENUE-GATE (deep-review S2, 2026-06-27): P1(진입 MARKET 이 stale 신호가로 체결 → live mark
      가 이미 TP1 너머 → 0분 가짜 익절)은 **PAPER 브로커 전용** 현상이다. paper `_fill_locked` 만
      market_price(=신호가)로 체결한다. binance_virtual 은 testnet avgPrice(live 체결)로 채우므로
      stale 신호가 체결이 *발생하지 않고*, 또 entry_fvt 가 venue noise 라 격리에 쓰면 정상 스캘프를
      testnet↔mainnet 괴리로 부당 제외(코호트 sampling 편향)한다. → **paper 행만 판정**.
      binance_virtual 의 venue artifact 는 close-side 왕복 가드(IMP-337 worst_fill_vs_trigger_bps)
      담당. (실오염 a17d0fed = mode 'paper' 확인.)

    ─ MULTI-LEG GATE: addon(pyramid)·ladder leg 병합은 opener.price 를 평단으로 덮어쓰는데
      entry_fvt 는 leg1 기준 1회 측정이라 평단을 안 가리킨다(desync, deep-review S2). 더해서
      pyramid/ladder 는 시간 두고 더한 거라 '단일leg 0분 fake win' 정의에 해당 안 한다 → 미격리.

    ─ PRIMARY (paper, entry-side 측정 보유): ``|entry_fill_vs_trigger_bps| > symbol_threshold_bps``
      이면 stale fake-win. paper 에선 fill 과 live_mark 가 동일 mainnet 프레임이라 이 값이 진짜
      staleness 이고 reprice 사후 drift(=신호가 vs mainnet, paper 는 fill==신호가)와 동치다.
      **시간창·trigger-proxy 불요** → fresh 진입(체결≈mark)의 *정상* 빠른 스캘프 TP1 은 괴리≈
      slippage 라 미격리. 진짜 stale(신호가 체결, 괴리 큼)만 격리.

    ─ FALLBACK (레거시 *태그된* paper 행: entry-side 미측정 = pre-2026-06-27, frozen): 구 proxy
      휴리스틱. ① 최초 close leg ≤window초 ② TP1 익절 ③ trigger_price 가 tp1 너머 + favorable
      side ④ |entry−trigger|/trigger×1e4 > 임계. trigger 가 진입시점 mark 의 부정확 proxy 라
      window 로 1차 방어 — PRIMARY 가 우선. 신규 데이터엔 적용 안 됨(reprice ON → entry_trigger_price
      보유). ⚠️ 무태그(mode 부재) 행은 ledger_venue.filter_trades_by_venue 규약상 binance_virtual
      (구 testnet 런타임)로 간주되므로 여기서도 paper 가 아니라 미판정 — 일관됨(무태그=testnet=P1
      미발생). 즉 폴백은 명시 mode=='paper' 태그 행에만 적용된다(v1 은 무태그도 paper 처럼 격리했으나
      그게 venue 규약과 불일치였다).
    """
    # ── VENUE-GATE: stale-signal-fill 은 paper 브로커 전용(testnet 은 live 체결). 비-paper 미판정.
    # 'paper' 직접비교 = filter_trades_by_venue 규약(태그된 paper 만 paper, 무태그=binance_virtual)과
    # 정합 → 무태그/누락 mode 도 미판정(=testnet 취급, P1 미발생). 대소문자·None 안전. ──
    if str(opener.get("mode", "") or "").lower() != "paper":
        return False

    # ── MULTI-LEG GATE: addon/ladder 병합 진입(평단)은 단일leg 0분 fake win 아님 → 미판정. ──
    # merge 가 opener.price 만 바꾸고 entry_fvt 는 leg1 잔재로 남는 desync 도 함께 회피
    # (merge 측은 추가로 entry_fvt 무효화). ladder 는 addon_count 안 올리므로 둘 다 검사.
    if _int_count(opener.get("addon_count")) > 0 or _int_count(opener.get("ladder_leg_count")) > 0:
        return False

    # ── PRIMARY: 기록된 entry-side 괴리 직접 판정 (proxy·window 불요) ──
    entry_bps_recorded = _entry_side_divergence_bps(opener)
    if entry_bps_recorded is not None:
        return entry_bps_recorded > symbol_threshold_bps(symbol)

    # ── FALLBACK: 레거시(entry-side 미측정) proxy 휴리스틱 ──
    if not closers or entry <= 0 or not math.isfinite(entry):
        return False
    tp1 = _f(opener.get("tp1"), 0.0)
    if tp1 <= 0 or not math.isfinite(tp1):
        return False
    d = (direction or "").upper()
    if d not in ("LONG", "SHORT"):
        return False
    open_dt = _parse_close_ts(str(opener.get("ts", "")))
    if open_dt is None:
        return False
    # 최초(가장 이른 ts) close leg — 진입 직후 발화분.
    earliest = None
    earliest_dt = None
    for c in closers:
        cdt = _parse_close_ts(str(c.get("ts", "")))
        if cdt is None:
            continue
        if earliest_dt is None or cdt < earliest_dt:
            earliest_dt = cdt
            earliest = c
    if earliest is None or earliest_dt is None:
        return False
    if (earliest_dt - open_dt).total_seconds() > entry_stale_fakewin_window_sec():
        return False
    exit_reason = str(earliest.get("exit_reason", "") or "").upper()
    note = str(earliest.get("note", "") or "").lower()
    is_tp1 = ("TP1" in exit_reason) or ("tp1" in note) or ("partial" in note)
    if not is_tp1:
        return False
    trig = _f(earliest.get("trigger_price"), 0.0)
    if trig <= 0 or not math.isfinite(trig):
        return False
    if d == "SHORT":
        born_past_tp1 = (trig <= tp1) and (entry > trig)
    else:  # LONG
        born_past_tp1 = (trig >= tp1) and (entry < trig)
    if not born_past_tp1:
        return False
    entry_bps = abs(entry - trig) / trig * 10000.0
    return entry_bps > symbol_threshold_bps(symbol)


def reconstruct_positions(trades: List[dict], *, venue: Optional[str] = None) -> ReconResult:
    """원본 trades(읽기 전용) → 깨끗한 CLOSED 포지션 + 격리 + audit.

    원본은 mutate 하지 않는다.

    IMP-354: ``venue`` 지정 시(예: "paper" / "binance_virtual") 해당 venue 의 엔트리만으로
    페어링한다(엔트리 ``mode`` 태그 기준). opener 와 그 closer 는 같은 venue 런타임이라 mode
    가 동일 → prefilter 가 페어링을 깨지 않는다. venue=None(기본)=전체(백compat·순수). env/flag
    는 호출자(`ledger_venue.resolve_active_venue`)가 읽어 venue 를 명시 전달한다(이 함수는 순수).
    """
    res = ReconResult()
    if not trades:
        return res
    if venue is not None:
        trades = filter_trades_by_venue(trades, venue)
        if not trades:
            return res

    openers = {t.get("id"): t for t in trades if _is_open_side(t) and t.get("id")}
    # opener.id → [close-side rows] (partial + final)
    closers_by_opener: dict = {}
    for t in trades:
        if not _is_close_side(t):
            continue
        pid = t.get("pair_id")
        if pid is None:
            continue
        closers_by_opener.setdefault(pid, []).append(t)

    # orphan closer (opener 없음) 격리
    for pid, cs in closers_by_opener.items():
        if pid not in openers:
            res.quarantined.append({
                "opener_id": pid, "reason": "orphan_closer_no_opener",
                "n_closers": len(cs),
            })

    for oid, opener in openers.items():
        closers = closers_by_opener.get(oid, [])
        # CLOSED 판정: opener.pair_id 가 채워졌으면 종료. 아니면 미청산(스킵).
        if opener.get("pair_id") is None:
            # IMP-368: 미청산이라 closed cohort/학습엔 안 넣지만(P&L 미확정), 부분익절로
            # 이미 '챙긴' 실현분은 별도 집계(open_partials) → 대시보드 누적 수익실현 반영.
            # entry_fee 를 leg 청산비율(cq/oqty)로 안분해 round-trip net 과 정합(완전청산 시
            # 누적 total 안 튐). closers 없으면 순수 오픈(부분익절 無) → 집계 안 함.
            if closers:
                _e = _f(opener.get("price")); _oq = _f(opener.get("qty"))
                _efee = _f(opener.get("fee"))
                # Codex S2: NaN/Inf opener 입력은 net=nan → daily PnL 오염 → opener 전체 skip.
                if _e > 0 and _oq > 0 and math.isfinite(_e) and math.isfinite(_oq) and math.isfinite(_efee):
                    _dir = opener.get("direction")
                    # Codex S2: 유효 leg(가격·수량 양수 + 모두 유한)만 추출. over-close 게이트와
                    # 집계를 **동일 집합**으로 통일 — 음수/비유한 leg 가 _cq_tot 합을 깎아 게이트를
                    # 우회(positive leg 가 oqty 초과인데도 집계)하는 것을 차단.
                    _valid = []
                    for c in closers:
                        cp = _f(c.get("price")); cq = _f(c.get("qty")); cf = _f(c.get("fee"))
                        if cp > 0 and cq > 0 and math.isfinite(cp) and math.isfinite(cq) and math.isfinite(cf):
                            _valid.append((c, cp, cq, cf))
                    _cq_tot = sum(cq for (_c, _cp, cq, _cf) in _valid)
                    # open 포지션은 보유량 초과 청산 불가 → 엄격히 oqty+ε 초과면 데이터 불일치
                    # → 추측 말고 skip(closed cohort 의 1% over-tol 재사용 금지).
                    if 0 < _cq_tot <= _oq + _QTY_TOL:
                        for (c, cp, cq, cf) in _valid:
                            _lg = (cp - _e) * cq if _dir == "LONG" else (_e - cp) * cq
                            _lnet = _lg - cf - (cq / _oq) * _efee
                            res.open_partials.append(OpenPartialRealized(
                                symbol=str(opener.get("symbol", "")),
                                direction=str(_dir or ""),
                                signal=str(opener.get("signal", "") or ""),
                                close_ts=str(c.get("ts", "")),
                                net_realized=round(_lnet, 8),
                                closed_qty=round(cq, 8),  # Codex S3: leg 별 기록 → leg qty
                                opener_qty=round(_oq, 8),
                                strategy_id=str(opener.get("strategy_id", "") or ""),
                                source_engine=str(opener.get("source_engine", "") or ""),
                            ))
            continue  # still open — 학습 대상 아님 (P&L 미확정)
        if not closers:
            res.quarantined.append({
                "opener_id": oid, "reason": "closed_flag_but_no_closers",
            })
            continue

        entry = _f(opener.get("price"))
        oqty = _f(opener.get("qty"))
        if entry <= 0 or oqty <= 0:
            res.quarantined.append({
                "opener_id": oid, "reason": "invalid_opener_price_or_qty",
                "entry": entry, "qty": oqty,
            })
            continue

        direction = opener.get("direction")
        closed_qty = sum(_f(c.get("qty")) for c in closers)
        # nan-divzero sweep (2026-06-07, learning 오염 차단 · Codex S1 보강): gross/net/total_fee
        # 의 **모든 입력**(opener entry/qty/fee + closer 각 price/qty/fee) 유한성 격리. open_partials
        # 분기(위)엔 동일 isfinite 가드가 있으나 CLOSED 본경로엔 없어, 비유한 입력이 over/under-close
        # 게이트(NaN 비교=항상 False)를 silent 통과해 gross/net/r_multiple_net=NaN 으로 학습 코호트를
        # 오염시키던 비대칭. (entry≤0 게이트는 NaN≤0=False 라 NaN 을 못 막음 — isfinite 로 보강.)
        # r_multiple_net 분모(risk_currency)의 NaN 은 기존 `risk_currency>0`=False → None 으로 처리됨.
        if not (
            math.isfinite(entry) and math.isfinite(oqty) and math.isfinite(_f(opener.get("fee")))
            and math.isfinite(closed_qty)
            and all(
                math.isfinite(_f(c.get("price"))) and math.isfinite(_f(c.get("qty")))
                and math.isfinite(_f(c.get("fee"))) for c in closers
            )
        ):
            res.quarantined.append({
                "opener_id": oid, "reason": "non_finite_closer",
            })
            continue
        # W4 배치C (recon-closed-path-skips-leg-sign-validation): 부호 검증 — open-partials 분기
        # (:416-423, cp>0·cq>0 유효 leg 게이트)와 대칭. 음수 qty/price closer 는 closed_qty 합을
        # 깎아 over-close 격리(:479)를 우회하고 gross 루프에서 부호 반전된 가격차로 net·
        # r_multiple_net 을 오염시킨다 — 복구 불가 데이터는 추측 말고 격리(격리 원칙).
        if any(_f(c.get("price")) <= 0 or _f(c.get("qty")) <= 0 for c in closers):
            res.quarantined.append({
                "opener_id": oid, "reason": "nonpositive_closer_leg",
            })
            continue
        # 과청산(데이터 불일치) → 추측 말고 격리
        if closed_qty > oqty * _OVERCLOSE_TOL + _QTY_TOL:
            res.quarantined.append({
                "opener_id": oid, "reason": "over_close_qty_mismatch",
                "opener_qty": oqty, "closed_qty": closed_qty,
            })
            continue
        if closed_qty <= 0:
            res.quarantined.append({
                "opener_id": oid, "reason": "nonpositive_closed_qty",
            })
            continue
        # IMP-311: 미청산(데이터 불일치) → over-close 와 대칭 격리. opener.pair_id 가 채워져
        # 마감 처리됐으나 청산 leg 합이 opener qty 의 99% 미만 = full_close under-fill 또는
        # partial-only pairing(write-side 불일치). 이대로 두면 분자 net(closed leg 합)과
        # 분모 risk_currency=risk×oqty(전체)가 불일치 → net_r 가 ~closed/oqty 배 희석되어
        # 학습 신호 오염. 추측 말고 격리(1% 여유 = lot-size 반올림 허용). 근본(write-side) 별도 추적.
        if closed_qty < oqty * _UNDERCLOSE_TOL - _QTY_TOL:
            res.quarantined.append({
                "opener_id": oid, "reason": "under_close_qty_mismatch",
                "opener_qty": oqty, "closed_qty": closed_qty,
            })
            continue

        # gross P&L = Σ (가격차 × leg qty) — 각 leg 자기 수량 사용 (이중집계 차단)
        gross = 0.0
        exit_notional = 0.0
        for c in closers:
            cp = _f(c.get("price")); cq = _f(c.get("qty"))
            if direction == "LONG":
                gross += (cp - entry) * cq
            else:
                gross += (entry - cp) * cq
            exit_notional += cp * cq
        # fee = 진입 fee 1회 + 각 청산 fee (entry fee 이중차감 차단)
        total_fee = _f(opener.get("fee")) + sum(_f(c.get("fee")) for c in closers)
        net = gross - total_fee
        notional = entry * oqty
        pnl_pct = (net / notional * 100.0) if notional > 0 else 0.0

        if net > 0:
            outcome = "win"
        elif net < 0:
            outcome = "loss"
        else:
            outcome = "breakeven"

        # R-multiple: 초기 진입가·초기 SL 기준 (불변). 청산 가중평균가로 보상 측정.
        # r_mult = gross(가격 R, 수수료 미반영) / r_mult_net = net_pnl/초기달러리스크 (fee 반영, 학습 신호).
        r_mult: Optional[float] = None
        r_mult_net: Optional[float] = None
        init_entry = _f(opener.get("initial_entry_price", entry), entry) or entry
        init_sl_raw = opener.get("initial_stop_loss", opener.get("stop_loss"))
        if init_sl_raw is not None and closed_qty > 0:
            init_sl = _f(init_sl_raw, 0.0)
            risk = abs(init_entry - init_sl)
            if risk > 0:
                avg_exit = exit_notional / closed_qty
                if direction == "LONG":
                    r_mult = (avg_exit - init_entry) / risk
                else:
                    r_mult = (init_entry - avg_exit) / risk
                # net R = net_pnl / (초기 risk_per_unit × 포지션 수량). 수수료 drag 반영.
                risk_currency = risk * oqty
                if risk_currency > 0:
                    r_mult_net = net / risk_currency

        n_legs = len(closers)
        # IMP-337 (S1-4 P4): 청산 leg 별 fill_vs_trigger_bps 중 |값| 최대(부호 보존) = 포지션
        # 괴리 상한. net P&L 은 leg 합산이므로 한 leg 의 큰 괴리도 보상 신호 오염 → max(|bps|).
        # None(legacy/trigger 미보유)은 0 이 아니라 "미측정" → 집계 제외(_f 0-coercion 금지).
        # NaN/Inf(손상 레코드) 도 거부. signed/qty-weighted 는 양·음 상쇄로 artifact 은폐 위험.
        worst_bps: Optional[float] = None
        measured_legs = 0
        for c in closers:
            raw = c.get("fill_vs_trigger_bps")
            if raw is None:
                continue
            try:
                b = float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(b):
                continue
            measured_legs += 1
            if worst_bps is None or abs(b) > abs(worst_bps):
                worst_bps = b
        # IMP-372: 진입 stale 체결가 가짜 0분 TP1 win 판정 (entry-side, 학습격리용).
        entry_stale = _detect_entry_stale_fake_win(
            opener, closers,
            symbol=str(opener.get("symbol", "")),
            direction=str(direction or ""),
            entry=entry,
        )
        # IMP-372 v2: 기록된 entry-side 괴리(부호 보존) carry — 감사/투명성(미측정 → None).
        _entry_fvt_raw = opener.get("entry_fill_vs_trigger_bps")
        try:
            _entry_fvt = float(_entry_fvt_raw) if _entry_fvt_raw is not None else None
        except (TypeError, ValueError):
            _entry_fvt = None
        if _entry_fvt is not None and not math.isfinite(_entry_fvt):
            _entry_fvt = None
        # ghost-drop S1 (Codex E-S1): 미검증 추정 외부청산 close 판정 → 학습 격리(검증 close 는 유지).
        ext_close_estimate = any(
            "EXTERNAL_CLOSE_ESTIMATE" in str(c.get("exit_reason", "") or "").upper()
            for c in closers
        )
        res.positions.append(CleanPosition(
            symbol=str(opener.get("symbol", "")),
            direction=str(direction or ""),
            signal=str(opener.get("signal", "") or ""),
            open_ts=str(opener.get("ts", "")),
            close_ts=str(max((c.get("ts", "") for c in closers), default=opener.get("ts", ""))),
            avg_entry_price=round(entry, 8),
            total_qty=round(oqty, 8),
            n_legs=n_legs,
            has_addon=_int_count(opener.get("addon_count")) > 0,  # NaN/Inf-safe (deep-review S2)
            gross_pnl=round(gross, 8),
            total_fee=round(total_fee, 8),
            net_pnl=round(net, 8),
            pnl_pct=round(pnl_pct, 4),
            outcome=outcome,
            r_multiple=round(r_mult, 4) if r_mult is not None else None,
            r_multiple_net=round(r_mult_net, 4) if r_mult_net is not None else None,
            regime=opener.get("regime"),
            # style-separation S5(P2-1): opener trade_style carry(미계측 opener → ""). 보유 스타일
            # (승격 반영 가능) — by_style 승격-robust 귀속은 아래 entry_trade_style 사용.
            trade_style=str(opener.get("trade_style", "") or ""),
            # M-E 소비 배선: 진입 태그 우선(opener.entry_trade_style), 결측 시 trade_style 폴백
            # (하위호환 — 레거시 미계측 opener 는 trade_style 과 byte-identical). 승격 SWING 오귀속 방지.
            entry_trade_style=str(
                opener.get("entry_trade_style") or opener.get("trade_style", "") or ""
            ),
            # E5-잔여 소비 배선: 진입 analysis_score(opener.entry_score). 부재/비정수 → None(0 보존).
            entry_score=_int_or_none(opener.get("entry_score")),
            # P3-2 (S5 by_strategy): opener strategy_id carry(미태깅 opener → ""). signal 처럼
            # 결정적 attribution 키 — data_rollup by_strategy 가 (strategy_id, signal, direction) 분할에 소비.
            strategy_id=str(opener.get("strategy_id", "") or ""),
            # 엔진 귀속 SSOT: opener source_engine carry(발원 엔진). data_rollup by_strategy 가
            # signal 차원을 (source_engine or signal) 로 해소 — scenario "ZoneScenario" 붕괴 복원.
            source_engine=str(opener.get("source_engine", "") or ""),
            build_id=str(opener.get("build_id", "") or ""),  # Phase 4: epoch 귀속 (진입 버전)
            # IMP-307 watermark id: opener + 청산 leg 식별자(ts 최신=final). 동일 evidence digest 용.
            opener_id=str(oid),
            closer_ids=tuple(sorted(str(c.get("id", "")) for c in closers)),
            # Codex S3: 동일 ts closer 시 입력순서로 digest 불안정 → (ts, id) 2차정렬로 결정적.
            final_close_id=str(
                max(closers, key=lambda c: (str(c.get("ts", "")), str(c.get("id", "")))).get("id", "")
            ) if closers else "",
            # IMP-337 (S1-4 P4): fill_artifact 가드 metadata (additive — 표시 경로 무영향).
            worst_fill_vs_trigger_bps=round(worst_bps, 4) if worst_bps is not None else None,
            measured_close_legs=measured_legs,
            missing_fill_bps_legs=n_legs - measured_legs,
            entry_stale_fake_win=entry_stale,  # IMP-372
            entry_fill_vs_trigger_bps=round(_entry_fvt, 4) if _entry_fvt is not None else None,  # IMP-372 v2
            external_close_estimate=ext_close_estimate,  # ghost-drop S1 (Codex E-S1)
        ))
        if n_legs > 1:
            res.audit.append(
                f"merged {n_legs} legs into 1 position: opener={oid} "
                f"{opener.get('symbol')} {direction} net={net:.4f} outcome={outcome}"
            )

    return res


# ── IMP-337 (S1-4 P4): fill_vs_trigger 괴리 학습/Kelly 오염 가드 (flag-gated) ─────────
# 배경(IMP-335): trigger/valuation=mainnet public, 체결=binance_virtual(testnet). fill(testnet
# avgPrice)이 trigger(mainnet)와 크게 괴리하면 realized P&L/R 이 testnet 체결 artifact → 학습기·
# Kelly 사이징 오염(Codex 2026-06-04 S1). |worst_fill_vs_trigger_bps|>임계 포지션을 adaptive
# 소비자(self_evolution·Kelly R-history)에서만 제외(fill_artifact). 표시/스크립트(/stats·dashboard·
# cohort report)는 현행 유지(B+ 설계 — 별도 라벨 부여 전까지). 임계=32표본 bootstrap(미보정) —
# measured close 100~200 누적 후 재보정 필요. ⚠️ 한계: entry-side 괴리는 미측정(close 행만 bps
# 보유) → 본 가드 = exit artifact guard (entry artifact 는 S1 residual 로 별도 추적).


def fill_divergence_guard_enabled() -> bool:
    """fill_artifact 학습/Kelly 제외 가드 ON/OFF. 기본 ON(정합성 가드, testnet=검증환경).

    fail-closed(Codex S1-2): 명시적 false 토큰(0/false/no/off)일 때만 OFF. 미설정·빈값·오타
    (예 "2"/"garbage")는 ON 유지 — 오타 하나로 정합성 가드가 조용히 꺼지지 않게 한다.
    env ``CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED``."""
    raw = (os.environ.get("CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def fill_divergence_threshold_bps() -> float:
    """|fill_vs_trigger_bps| 제외 임계(bps). 기본 50.0 = 명백 tail artifact 만 제거
    (32표본 bootstrap·미보정 — 데이터 축적 후 재보정). <=0/비유한 → 가드 no-op(제외 안 함).

    env ``CRYPTO_FILL_DIVERGENCE_THRESHOLD_BPS``."""
    raw = os.environ.get("CRYPTO_FILL_DIVERGENCE_THRESHOLD_BPS")
    if raw is None or raw == "":
        return 50.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 50.0
    return v if math.isfinite(v) else 50.0


def is_fill_artifact(position: CleanPosition, threshold_bps: float) -> bool:
    """포지션이 fill_artifact(괴리 과다)인가. worst None(미측정/legacy)→False(보존).
    threshold<=0→False(no-op). 부호 무관 |값| 기준(price_metrics 산식은 signed)."""
    if threshold_bps <= 0:
        return False
    w = position.worst_fill_vs_trigger_bps
    if w is None:
        return False
    try:
        wf = float(w)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(wf):  # S3 하드닝: 외부 구성 inf/nan(런타임 미발생) → 미측정=보존
        return False
    return abs(wf) > threshold_bps


def exclude_fill_artifacts(
    positions: List[CleanPosition], *, threshold_bps: float
) -> List[CleanPosition]:
    """|worst_fill_vs_trigger_bps| > threshold 포지션 제거(순수 함수). threshold<=0 → 원본 그대로."""
    if threshold_bps <= 0:
        return list(positions)
    return [p for p in positions if not is_fill_artifact(p, threshold_bps)]


def exclude_entry_stale_fake_wins(
    positions: List[CleanPosition],
) -> List[CleanPosition]:
    """IMP-372: ``entry_stale_fake_win`` 포지션 제거(순수 함수)."""
    return [p for p in positions if not getattr(p, "entry_stale_fake_win", False)]


def exclude_external_close_estimates(
    positions: List[CleanPosition],
) -> List[CleanPosition]:
    """ghost-drop S1 (Codex E-S1): 미검증 추정 외부청산(``external_close_estimate``) 학습 격리(순수 함수).

    userTrades 미가용 시 추정 청산가(favorable mark 가능)로 net 재구성된 가짜 win 이 학습/Kelly
    귀속을 오염시키지 않게 제외. risk_engine 은 별도 보수(≤0) 반영(position_monitor) → 손실게이트
    안전과 학습 무오염을 분리 보장. 검증(EXTERNAL_CLOSE/userTrades 실손익)은 실데이터라 유지."""
    return [p for p in positions if not getattr(p, "external_close_estimate", False)]


def apply_fill_artifact_guard(positions: List[CleanPosition]) -> List[CleanPosition]:
    """adaptive 소비자(학습기·Kelly·self_evolution) 공용 진입점 — 학습 위생 가드 일괄 적용.

    세 가드를 각자 독립 flag 로 chaining:
      · IMP-337: fill_artifact(exit-side 괴리, |worst_fill_vs_trigger_bps|>임계) 제외.
      · IMP-372: entry-stale fake-win(가짜 0분 TP1, entry-side 괴리) 제외.
      · ghost-drop S1(Codex E-S1): 미검증 추정 외부청산(EXTERNAL_CLOSE_ESTIMATE) 제외.
    모두 OFF → 원본 그대로. 세 가드는 직교(close fill / entry stale / unverified external close)라 순서 무관.

    ⚠️ 표시/리포트 경로에서는 호출하지 않는다(B+ 설계: 표시는 현행 유지)."""
    out = list(positions)
    if fill_divergence_guard_enabled():
        out = exclude_fill_artifacts(out, threshold_bps=fill_divergence_threshold_bps())
    if entry_stale_guard_enabled():
        out = exclude_entry_stale_fake_wins(out)
    if external_close_estimate_guard_enabled():
        out = exclude_external_close_estimates(out)  # ghost-drop S1 (Codex E-S1)
    return out


# ── IMP-347: 학습/사이징 공용 코호트 SSOT (Kelly·self_evolution 단일화) ──────────
def _parse_close_ts(ts: str):
    """close_ts(ISO) → UTC aware datetime. 파싱 불가/빈값 → None.

    self_evolution._parse_ts 와 동일 규약(혼합 TZ/naive→UTC 정규화) — 학습 window 의
    단일 소스(SSOT)로 두 소비자가 동일 파싱을 쓰도록 통일(divergence 차단)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def filter_positions_by_close_ts(
    positions: List[CleanPosition],
    *,
    lookback_days: int = 0,
    min_ts: str = "",
    max_ts: str = "",
    now: Optional[datetime] = None,
) -> List[CleanPosition]:
    """close_ts 기준 시간창 필터 (순수·env 미참조). 전부 미설정(0/"")이면 원본 그대로.

    각 소비자(self_evolution=CRYPTO_EVOLVE_*; 구 Kelly R-history 소비자는 E6/L-C 로 은퇴)가 자신의
    env 로 파라미터를 주입한다 → window 로직은 단일 소스, env 결합은 소비자별 분리(Codex 권고).
    반개구간 [cutoff, max_ts): cutoff = max(now-lookback, min_ts) 하한, max_ts 상한(**배타** —
    주간 코호트가 [월, 다음월) 로 겹치지 않게). 파싱 불가 close_ts 는 필터 활성 시 보수적으로 제외."""
    cutoffs = []
    if lookback_days and lookback_days > 0:
        base = now if now is not None else datetime.now(timezone.utc)
        cutoffs.append(base - timedelta(days=lookback_days))
    if min_ts:
        dt = _parse_close_ts(min_ts)
        if dt is not None:
            cutoffs.append(dt)
    upper = _parse_close_ts(max_ts) if max_ts else None
    if not cutoffs and upper is None:
        return list(positions)
    cutoff = max(cutoffs) if cutoffs else None
    out = []
    for p in positions:
        dt = _parse_close_ts(getattr(p, "close_ts", "") or "")
        if dt is None:
            continue  # 필터 활성 시 파싱 불가 close_ts 보수적 제외
        if cutoff is not None and dt < cutoff:
            continue
        if upper is not None and dt >= upper:  # 배타 상한
            continue
        out.append(p)
    return out


def build_learning_positions(
    trades: List[dict],
    *,
    venue: Optional[str] = None,
    lookback_days: int = 0,
    min_ts: str = "",
    max_ts: str = "",
    require_trade_style: bool = False,
    apply_fill_guard: bool = True,
    now: Optional[datetime] = None,
) -> List[CleanPosition]:
    """학습/사이징 공용 정화 코호트 빌더 (IMP-347).

    파이프라인(IMP-354): (venue filter) → reconstruct → (close_ts window) → (require trade_style)
    → (fill_artifact guard). Kelly(trade_logger)·self_evolution 이 동일 정화 경로를 쓰도록
    단일화(계약 divergence 차단, Codex S1). 순수 함수에 가깝게 — env 는 호출자가 읽어 파라미터로
    주입(여기선 fill guard 만 기존 env 게이트 재사용). ``venue`` 지정 시 reconstruct 전에 해당
    venue 엔트리만으로 페어링(paper↔binance_virtual 성과 혼입 차단). require_trade_style=True 면
    opener.trade_style 부여(계측) 포지션만 남긴다(레거시 미계측 제외 — default OFF: 켜면 표본
    급감 가능, 소비자 판단)."""
    positions = list(reconstruct_positions(trades, venue=venue).positions)
    positions = filter_positions_by_close_ts(
        positions, lookback_days=lookback_days, min_ts=min_ts, max_ts=max_ts, now=now,
    )
    if require_trade_style:
        openers = {
            t.get("id"): t for t in trades
            if isinstance(t, dict) and t.get("id")
        }
        positions = [
            p for p in positions
            if (openers.get(getattr(p, "opener_id", "")) or {}).get("trade_style")
        ]
    if apply_fill_guard:
        positions = apply_fill_artifact_guard(positions)
    return positions


def fill_divergence_recalib_min_samples() -> int:
    """fill 괴리 임계(기본 50bps) 재보정 가능 최소 표본(measured close 행 수). 기본 100 —
    32표본 bootstrap 을 벗어나 분포 꼬리가 안정화되는 보수적 1차 지점(데이터 축적 후 재보정).
    env ``CRYPTO_FILL_DIVERGENCE_RECALIB_MIN``. <=0/오입력 → 100."""
    raw = os.environ.get("CRYPTO_FILL_DIVERGENCE_RECALIB_MIN")
    if raw is None or raw == "":
        return 100
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return 100
    return v if v > 0 else 100


def count_measured_fill_divergence_rows(trades: List[dict]) -> int:
    """fill_vs_trigger_bps 가 기록된 close 행 수 = 괴리 임계 재보정 표본 크기
    (scripts/fill_divergence_report.py 의 'measured' 와 동일 단위). 순수 카운트(가드/학습 무관)."""
    n = 0
    for t in trades or []:
        if isinstance(t, dict) and t.get("fill_vs_trigger_bps") is not None:
            n += 1
    return n


def clean_stats(positions: List[CleanPosition]) -> dict:
    """깨끗한 포지션 리스트 → 통계 (학습/표시 공용 SSOT)."""
    if not positions:
        return {"n_closed": 0, "win_rate": 0.0, "profit_factor": 0.0,
                "total_pnl_pct": 0.0, "total_net_pnl": 0.0, "avg_r": None, "avg_net_r": None,
                "n_wins": 0, "n_losses": 0, "n_net_r": 0, "std_net_r": None}
    wins = [p for p in positions if p.outcome == "win"]
    losses = [p for p in positions if p.outcome == "loss"]
    gross_profit = sum(p.net_pnl for p in wins)
    gross_loss = abs(sum(p.net_pnl for p in losses))
    decided = len(wins) + len(losses)
    rs = [p.r_multiple for p in positions if p.r_multiple is not None]
    net_rs = [p.r_multiple_net for p in positions if p.r_multiple_net is not None]
    # IMP-307: net R 표본수 + 표준편차 — 학습기 LCB(avg − z·std/√n) 산출용.
    # n<2 면 std 불가(1개=0.0, 0개=None) → 학습기는 std None/0 시 보수적으로 upweight 금지.
    n_net_r = len(net_rs)
    std_net_r = (round(statistics.stdev(net_rs), 6) if n_net_r >= 2
                 else (0.0 if n_net_r == 1 else None))
    return {
        "n_closed": len(positions),
        # ⚠️ 단위 계약(win-rate-unit-mismatch-trap, 2026-07-12): 여기 win_rate = **0..100 퍼센트**
        # (표시/리포트 관례). engine_health 의 win_rate 는 **0..1 분수**(shrunk_p_win 입력 계약) —
        # 이름이 같으므로 소비자는 소스별 단위 혼용 금지(오배선 시 p_win prior 균질화 무증상 진행).
        "win_rate": round(len(wins) / decided * 100, 1) if decided else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss > 0 else float("inf"),
        "total_pnl_pct": round(sum(p.pnl_pct for p in positions), 4),
        "total_net_pnl": round(sum(p.net_pnl for p in positions), 8),
        "avg_r": round(sum(rs) / len(rs), 4) if rs else None,
        "avg_net_r": round(sum(net_rs) / len(net_rs), 4) if net_rs else None,
        "n_wins": len(wins), "n_losses": len(losses),
        "n_net_r": n_net_r, "std_net_r": std_net_r,
    }


_UNKNOWN_REGIME = "_UNKNOWN_"


def clean_stats_by_cell(
    positions: List[CleanPosition],
    *,
    by_regime: bool = True,
) -> dict:
    """포지션을 ``signal[ × regime]`` 셀로 그룹화한 per-cell 통계.

    ⭐ 자가발전 Step 2 학습기 입력 SSOT. 학습기는 이 함수가 반환한 셀별 통계
    (net P&L / win_rate / avg_r / 표본수)를 보고 engine 가중치 델타를 산출한다.

    Args:
        positions: ``reconstruct_positions(...).positions`` (정화된 CLOSED 포지션).
        by_regime: True → 셀 키 ``f"{engine}|{regime}"`` (regime 미상은 ``_UNKNOWN_``
            버킷 — 조용한 누락이 아니라 명시적 미상; 학습기가 글로벌 풀로 처리).
            False → 셀 키 ``engine`` (regime 무시, engine 단위 집계).

    엔진 키 = ``source_engine or signal`` (W4 L-D keying 정합, 2026-07-12) — engine_health(:75-88)·
    data_rollup(:308)·suppression 소비자와 동형. 구 ``pos.signal`` 단독 keying 은 시나리오 단일경로(S8)
    이후 전 신규 opener 를 ``"ZoneScenario"`` 단일 셀로 붕괴시켜, self_evolution weapon-weight 학습이
    소비자(weighted_aggregator lookup 키=원엔진명)와 영구 불일치하는 유령 키를 산출했다. source_engine
    미보존 레거시(orphan)는 signal 폴백 잔존(하위호환·무해).

    Returns:
        ``{cell_key: clean_stats(cell_positions), ...}`` (cell_key 정렬).
        각 셀 dict 에 ``signal``(=해소된 엔진명) / ``regime`` 분해 키도 부착.
    """
    cells: dict[str, List[CleanPosition]] = {}
    meta: dict[str, tuple] = {}
    for p in positions:
        sig = (getattr(p, "source_engine", "") or p.signal or "UNKNOWN")
        if by_regime:
            reg = p.regime or _UNKNOWN_REGIME
            key = f"{sig}|{reg}"
        else:
            reg = None
            key = sig
        cells.setdefault(key, []).append(p)
        meta[key] = (sig, reg)

    out: dict = {}
    for key in sorted(cells):
        stat = clean_stats(cells[key])
        sig, reg = meta[key]
        stat["signal"] = sig
        stat["regime"] = reg
        out[key] = stat
    return out


def clean_stats_by_key(
    positions: List[CleanPosition],
    *,
    key_fn,
    untagged_label: str = "untagged",
) -> dict:
    """포지션을 임의 키(``key_fn(p)``)로 그룹화한 per-key ``clean_stats``.

    ``clean_stats_by_cell``(engine 고정 키)의 일반화 sibling — strategy_id·trade_style 등 **다른 축**의
    주기 성과 뷰용(전략/스타일 단위 성적표). ``clean_stats``(per-cohort SSOT) 재사용, 엔진 keying 로직은
    불변(별도 함수라 회귀 0). 빈/None 키는 ``untagged_label`` 버킷으로 격리(실키 병합 금지 — 붕괴 방지).
    """
    groups: dict[str, List[CleanPosition]] = {}
    for p in positions:
        try:
            raw = key_fn(p)
        except Exception:  # noqa: BLE001 — 키 산출 실패는 untagged 로 격리(집계 크래시 방지)
            raw = None
        k = (str(raw).strip() if raw is not None else "") or untagged_label
        groups.setdefault(k, []).append(p)
    return {k: clean_stats(groups[k]) for k in sorted(groups)}
