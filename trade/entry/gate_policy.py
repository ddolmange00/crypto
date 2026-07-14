"""trade/entry/gate_policy.py — IMP-282 게이트 철학 전환 (3단 필터).

배경(독트린): 현재 목표는 즉각 수익이 아니라 **다양한 경험·시나리오 + 충실한 결과
데이터 수집·정교화**다. testnet 은 100% 활용할 검증 엔진. 그런데 fee_edge/SEQ 게이트가
자본보호 목적으로 marginal 진입을 전량 차단 → 매매 0건 → 데이터 굶음(목표와 충돌).

해법: 차단 사유를 **3단**으로 재분류.
  · drop    — 명백한 쓰레기(임계 한참 미달·구조적 음의 EV) → 체결 X, 기록 X.
  · shadow  — marginal·검증가치 있음 → 체결 X, shadow 충실 기록(시나리오 대상).
  · execute — 충분히 양호 → **테스트넷 실제 체결**(자본보호 차단 해제, 데이터 위생만).

플래그: ``CRYPTO_GATE_MODE``
  · "legacy"(default) — 기존 동작 100% 보존. classify_* 는 항상 SHADOW(=차단+shadow 기록).
                        execute 전환 절대 없음 → no-op.
  · "data_gen"        — 3단 분류 활성. marginal 일부를 테스트넷 체결로 전환.

⚠️ 경계 임계(EXEC/DROP)는 **정책 선택**이지 코드 사실이 아니다(0-A). default 는 실측 분포
(reports/trade_journal.jsonl 2026-06-01: fee_edge_blocked 1902건 breakeven_wr p25/median
0.549·p90 0.645 / seq_blocked 1908건 live_rr median 0.75)에 근거해 도출했으나, fee_edge/SEQ
차단엔 realized-PnL shadow 가 없어 **outcome 검증 전까지 잠정값**이다. data_gen 가동 후
execute/shadow tier 를 결과와 함께 기록 → 재fit. 전부 env 로 조정 가능.

KEEP HARD(불가침 — 안전/데이터위생/실거래금지 정책): kill_switch · daily/consecutive loss ·
symbol universe · leverage cap · equity · duplicate_position · notional caps. 본 모듈은
fee_edge/SEQ(자본보호성 진입품질 게이트)만 재분류한다.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass

# 3단 tier 라벨 (SSOT)
GATE_DROP = "drop"
GATE_SHADOW = "shadow"
GATE_EXECUTE = "execute"


@dataclass(frozen=True)
class GateVerdict:
    """게이트 차단의 3단 분류 결과.

    tier: drop / shadow / execute
    reason: 분류 사유 (로깅/저널용)
    size_mult: execute 전환 시 권장 사이즈 배수 (보수). shadow/drop 시 0.0.
    """
    tier: str
    reason: str
    size_mult: float = 0.0


# ─── 모드 ────────────────────────────────────────────────────────────────

def gate_mode() -> str:
    """CRYPTO_GATE_MODE — "legacy"(default) | "data_gen"."""
    raw = os.getenv("CRYPTO_GATE_MODE", "legacy").strip().lower()
    return "data_gen" if raw == "data_gen" else "legacy"


def is_data_gen_mode() -> bool:
    return gate_mode() == "data_gen"


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    # NaN/inf 거부(시블링 kelly_sizing/seq_quality/win_prior _env_float 대칭) → default 폴백.
    # "nan"/"inf" 는 float 파싱을 통과하는 유일 문자열이라, 미가드 시 classify_fee_edge/classify_seq
    # 의 임계 비교(wr<=ceiling 등)가 전부 False 로 무너져 tier 분류가 조용히 오라우팅된다.
    return v if math.isfinite(v) else default


# ─── fee_edge 3단 ─────────────────────────────────────────────────────────
# 경계(breakeven_wr 기준, ceiling=0.45 초과분만 들어옴):
#   ceiling < wr ≤ EXEC_CEILING(0.55)  → execute (marginal·실측 WR 47.3% 근처, 테스트넷 가치)
#   EXEC_CEILING < wr ≤ DROP_FLOOR(0.62) → shadow (검증가치)
#   wr > DROP_FLOOR                     → drop   (>62% WR 필요 = 구조적 음의 EV)

def _fee_exec_ceiling() -> float:
    return _env_float("CRYPTO_GATE_FEE_EXEC_CEILING", 0.55)


def _fee_drop_floor() -> float:
    return _env_float("CRYPTO_GATE_FEE_DROP_FLOOR", 0.62)


def fee_edge_drop_floor() -> float:
    """Public: fee_edge garbage 하한 (be_wr 초과 시 HARD block). default 0.62."""
    return _fee_drop_floor()


# ── fee_edge 게이트 config + breakeven (E3, 2026-07-12: 구 fee_edge_gate.py(구 risk 층) 흡수) ──
# fee_edge 를 별도 게이트에서 EV 축(entry_quality_score.cost_r)으로 통합. 토글·상한·손익분기 승률
# 산출을 gate_policy(fee_edge 분류 SSOT)로 이주. breakeven_wr=(1+cost_r)/(rr+1) == 구 (risk+cost)/
# (reward+risk) 동일량(research §C). 임계(0.55/0.62)·SHADOW/DROP 라우팅은 classify_fee_edge 불변.

def is_fee_edge_gate_enabled() -> bool:
    """fee_edge 손익분기 게이트 활성 여부(구 fee_edge_gate.is_fee_edge_gate_enabled 승계).
    env CRYPTO_FEE_EDGE_GATE_ENABLED (default 1=ON, 출혈신호 차단; =0 시 no-op)."""
    raw = os.getenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def fee_edge_breakeven_ceiling() -> float:
    """손익분기 승률 상한(구 fee_edge_gate._breakeven_ceiling 승계). 범위 밖이면 default 0.45.
    env CRYPTO_FEE_EDGE_BREAKEVEN_CEILING."""
    try:
        value = float(os.getenv("CRYPTO_FEE_EDGE_BREAKEVEN_CEILING", "0.45"))
    except (TypeError, ValueError):
        return 0.45
    if not 0.0 < value < 1.0:
        return 0.45
    return value


def fee_edge_soft_size_mult() -> float:
    """ceiling 초과·garbage 미만 marginal 진입 시 size_mult (튜닝 스칼라, ON/OFF 토글 아님).

    env CRYPTO_FEE_EDGE_SOFT_SIZE_MULT default 0.5.
    """
    raw = _env_float("CRYPTO_FEE_EDGE_SOFT_SIZE_MULT", 0.5)
    if not 0.0 < raw <= 1.0:
        return 0.5
    return raw


def fee_edge_breakeven_wr(entry, sl, tp1, side, style, *, funding_rate=None):
    """진입 손익분기 승률 = (1+cost_r)/(rr+1) — 구 fee_edge_gate.compute_breakeven_wr **동일량**
    (research §C E3 등가). cost_r 로 slippage(0.0005)/funding 편입(EV 축 단일 비용 소스).

    degenerate/wrong-side/non-finite geometry → **None(fail-CLOSED)**: compute_rr 이 None(entry/tp/sl
    결측·비정상·역방향·역행)을 반환하면 그대로 None → 호출부가 차단(IMP-309 승계). funding_rate None =
    parity(구 fee_edge 무funding — research §C: slippage 포함이 parity 조건이고 funding 은 후속 배선)."""
    from trade.entry.entry_quality_score import (
        breakeven_win_rate, compute_rr, cost_r_from_geometry,
    )
    rr = compute_rr(entry, sl, tp1, side)
    if rr is None:
        return None
    cr = cost_r_from_geometry(entry, sl, style, side, funding_rate=funding_rate)
    return breakeven_win_rate(rr, cr)


def classify_fee_edge(breakeven_wr) -> GateVerdict:
    """fee_edge 차단을 drop/shadow/execute 로 분류.

    breakeven_wr: compute_breakeven_wr 의 첫 요소. None(계산불가)이면 보수적 shadow.
    legacy 모드 → 항상 SHADOW(기존 차단+기록 동작 보존).
    """
    if not is_data_gen_mode():
        return GateVerdict(GATE_SHADOW, "legacy")
    if breakeven_wr is None:
        return GateVerdict(GATE_SHADOW, "fee_edge_wr_unavailable")

    wr = float(breakeven_wr)
    exec_ceiling = _fee_exec_ceiling()
    drop_floor = _fee_drop_floor()
    if wr <= exec_ceiling:
        return GateVerdict(GATE_EXECUTE, f"fee_edge_marginal wr={wr:.3f}<= {exec_ceiling:.2f}",
                           size_mult=1.0)
    if wr <= drop_floor:
        return GateVerdict(GATE_SHADOW, f"fee_edge_shadow wr={wr:.3f}<= {drop_floor:.2f}")
    return GateVerdict(GATE_DROP, f"fee_edge_garbage wr={wr:.3f}> {drop_floor:.2f}")


# ─── SEQ 3단 ──────────────────────────────────────────────────────────────
# live_rr 기준:
#   live_rr ≥ EXEC_RR(1.0)        → execute (절대 SKIP 임계 충족, 테스트넷 체결)
#   DROP_RR(0.5) ≤ live_rr < 1.0  → shadow  (음의 geometry 지만 회복가능 — 학습가치)
#   live_rr < DROP_RR             → drop    (RR<0.5 = 손실 ≥2배, 구조적 쓰레기)
# 특수: momentum Broken(방향 정반대) → drop / thin-chase(타이밍만) → shadow(execute 금지)
# execute 전환 사이즈는 보수 배수(SKIP 은 원래 0.0 → 양수로 강제해야 체결).

def _seq_exec_rr() -> float:
    return _env_float("CRYPTO_GATE_SEQ_EXEC_RR", 1.0)


def _seq_drop_rr() -> float:
    return _env_float("CRYPTO_GATE_SEQ_DROP_RR", 0.5)


def _seq_exec_size_mult() -> float:
    # marginal 진입은 작게 — 보수 default 0.5 (검증 후 조정).
    # ⚠️ (0, 1.0] 로 클램프: env 오설정(0/음수/>1.0)이 사이즈 배수로 새는 것을 여기서 차단.
    #    (IMP-308 S1/G13 이후 executor._position_size 는 sm≤0 → 0 qty(진입 skip)이므로 하류에서도
    #    풀사이즈 오진입은 없다 — 구 sanitizer(sm≤0→1.0 full)는 폐기됨. 본 클램프는 심층방어.)
    raw = _env_float("CRYPTO_GATE_SEQ_EXEC_SIZE_MULT", 0.5)
    if not 0.0 < raw <= 1.0:
        return 0.5
    return raw


def classify_seq(mode: str, live_rr, reason: str = "") -> GateVerdict:
    """SEQ SKIP/QUEUE_PULLBACK 차단을 drop/shadow/execute 로 분류.

    ⚠️ **superseded / test-only (2026-07-15)**: 라이브 executor._apply_seq_gate 는 더 이상 이 함수를
    호출하지 않는다 — CRYPTO_GATE_MODE-legacy(전량 shadow=hard block)를 폐기하고 fee_edge 와 동일한
    단일 soft 경로(SKIP=hard / QUEUE=ev_soft_size_mult 개방)로 직접 배선했다. 본 함수는 현재
    tests/test_gate_policy 만 참조(3-tier 분류기 원형 보존). 라이브 seq 사이징 SSOT =
    decide_entry_mode + executor._apply_seq_gate + Kelly.

    mode: seq 모드 문자열 (SKIP / QUEUE_PULLBACK …).
    live_rr: SignalHealth.live_rr (None 가능).
    reason: decide_entry_mode 사유 (momentum/thin-chase 특수 분기 식별용).
    legacy 모드 → 항상 SHADOW.
    """
    if not is_data_gen_mode():
        return GateVerdict(GATE_SHADOW, "legacy")

    r = (reason or "").lower()
    # 방향 정반대(momentum Broken) → drop. RR 무관(seq 가 RR 계산 전 반환).
    if "momentum" in r and "broken" in r:
        return GateVerdict(GATE_DROP, "seq_momentum_broken")
    # thin-chase(얇은 추격) → 타이밍 문제 → shadow (추격 체결 금지).
    if "추격" in (reason or "") or "chase" in r:
        return GateVerdict(GATE_SHADOW, "seq_thin_chase")

    if live_rr is None:
        return GateVerdict(GATE_SHADOW, "seq_rr_unavailable")

    rr = float(live_rr)
    exec_rr = _seq_exec_rr()
    drop_rr = _seq_drop_rr()
    if rr >= exec_rr:
        return GateVerdict(GATE_EXECUTE, f"seq_marginal rr={rr:.2f}>= {exec_rr:.2f}",
                           size_mult=_seq_exec_size_mult())
    if rr >= drop_rr:
        return GateVerdict(GATE_SHADOW, f"seq_shadow rr={rr:.2f}>= {drop_rr:.2f}")
    return GateVerdict(GATE_DROP, f"seq_garbage rr={rr:.2f}< {drop_rr:.2f}")


# ─── alt_gate 3단 ─────────────────────────────────────────────────────────
# alt_gate(AltGateResult.block_kind)는 이질적 다중체크 → 범주(kind) 의미로 tier 결정.
# (연속 margin 미사용 — 숫자 파싱 회피·견고. margin 정교화는 검증 후 후속.)
#   drop    — 방향 반대/거래불가/하이진: orderflow_opposite·funding_extreme·liquidity·other
#   execute — 품질/방향확신 단일임계(테스트넷 데이터 가치): score_low·btc_misalign
#   shadow  — 저유동성/복합저품질/스퀴즈(기록만, 체결X): rvol_low·grade_c·squeeze
# 근거: 방향 반대·오더북 결측은 "절대 깨끗한 거래 아님"=drop / 점수·BTC정렬은 임계 근접 marginal
#       =execute / rvol(저거래량)·grade_c(복합 약체)·squeeze(펌프 역행)는 체결가치 낮아 기록만.

_ALT_DROP_KINDS = frozenset(
    {"orderflow_opposite", "funding_extreme", "liquidity", "other"})
# margin(value/threshold) 기반 분류 대상 — deep-miss 는 execute 에서 제외(데이터 오염 방지).
_ALT_MARGIN_KINDS = frozenset({"score_low", "btc_misalign"})
_ALT_SHADOW_KINDS = frozenset({"rvol_low", "grade_c", "squeeze"})


def _alt_exec_ratio() -> float:
    # value/threshold ≥ 이 비율 → execute (임계 근접 marginal). 검증 후 조정.
    return _env_float("CRYPTO_GATE_ALT_EXEC_RATIO", 0.90)


def _alt_shadow_ratio() -> float:
    # 이 비율 ≤ ratio < exec → shadow. 미만 → drop(deep miss = 쓰레기).
    return _env_float("CRYPTO_GATE_ALT_SHADOW_RATIO", 0.60)


def classify_alt_gate(block_kind: str, *, value=None, threshold=None) -> GateVerdict:
    """alt_gate 차단(block_kind)을 drop/shadow/execute 로 분류.

    legacy 모드 → 항상 SHADOW(기존 차단+shadow 기록 동작 보존).
    EXECUTE 후보(score_low/btc_misalign)는 **margin(value/threshold) 비율**로 분류:
      ratio=value/threshold (min-floor) → ≥exec execute / ≥shadow shadow / 미만 drop.
      margin 미상(None/threshold≤0) → 보수적 SHADOW(맹목 execute 금지 — score 0 오염 방지).
    그 외 kind → 기존 drop/shadow 고정. 미상/빈 kind → SHADOW.
    alt_gate 는 executor *이전* 단계 → execute 시 사이즈 조정 불필요(executor 정상 사이징).
    """
    if not is_data_gen_mode():
        return GateVerdict(GATE_SHADOW, "legacy")
    kind = (block_kind or "").strip().lower()
    if kind in _ALT_MARGIN_KINDS:
        try:
            v = float(value); t = float(threshold)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return GateVerdict(GATE_SHADOW, f"alt_margin_unavailable kind={kind}")
        if t <= 0:
            return GateVerdict(GATE_SHADOW, f"alt_margin_bad_threshold kind={kind}")
        ratio = v / t
        if ratio >= _alt_exec_ratio():
            return GateVerdict(GATE_EXECUTE, f"alt_marginal kind={kind} ratio={ratio:.2f}",
                               size_mult=1.0)
        if ratio >= _alt_shadow_ratio():
            return GateVerdict(GATE_SHADOW, f"alt_shadow kind={kind} ratio={ratio:.2f}")
        return GateVerdict(GATE_DROP, f"alt_deepmiss kind={kind} ratio={ratio:.2f}")
    if kind in _ALT_DROP_KINDS:
        return GateVerdict(GATE_DROP, f"alt_garbage kind={kind}")
    if kind in _ALT_SHADOW_KINDS:
        return GateVerdict(GATE_SHADOW, f"alt_shadow kind={kind}")
    return GateVerdict(GATE_SHADOW, f"alt_unknown kind={kind or 'none'}")
