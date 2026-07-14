"""Phase 1.5 S1 — ThesisBuilder build_thesis 단위 검증.

disqualifier 전수(그룹 A 운반 / 그룹 B 재계산) + 그룹 C(regime 방향) 미평가 + ADA 재현
(regime block 운반 → fire 시점 veto = '생각이 주문으로 전달되어 막힌다'). 순수함수·LLM 0.
"""
from __future__ import annotations

from types import SimpleNamespace

import trade.observe.analysis.approach_character as ac
import trade.execute.over_extension_gate as oeg
from trade.entry.thesis_builder import Thesis, build_thesis


def _rec(side="long", sl=99.0, tp=103.0, target_lo=99.5, target_hi=100.5,
         engine="Breakdown", **extra):
    r = {
        "symbol": "ADAUSDT", "side": side, "structural_sl": sl, "tp": tp,
        "target_lo": target_lo, "target_hi": target_hi, "engine": engine,
        "trade_style": "scalp", "decision_id": "d1",
    }
    r.update(extra)
    return r


# ── D1 좌표 무효 → (None, coord_invalid) ──────────────────────────────────────
def test_coord_invalid_returns_none():
    th, reasons = build_thesis(_rec(sl=99.0, tp=103.0), "leg1", mark=98.0)  # long: mark<sl
    assert th is None and "coord_invalid" in reasons


def test_coord_missing_returns_none():
    th, reasons = build_thesis({"symbol": "X", "side": "long"}, "leg1", mark=100.0)
    assert th is None  # sl/tp 결손


# ── D2 EQS poor (rr<1.0, SEQ_RR_ABS_MIN SSOT) ─────────────────────────────────
def test_eqs_poor_blocks():
    # long mark=100, sl=99(risk1), tp=100.5(reward0.5) → rr=0.5 < 1.0 → poor
    th, reasons = build_thesis(_rec(sl=99.0, tp=100.5), "leg1", mark=100.0)
    assert th is not None and not th.is_valid
    assert "eqs_poor" in reasons and th.eqs == "poor"


# ── RC2-(D): 2-leg fire-D2 = blended-avg RR (대표님 결정 ⓐ feasible 실현) ──────
def test_eqs_2leg_blended_passes_where_leg1_only_poor(monkeypatch):
    """2-leg(enter2) 은 leg1(mark)→deep-SL RR<1 이라도 계획 평단(blended) RR≥1 이면 fire-D2 통과.
    long mark=100, deep sl=92.5, tp=106, enter2=95: leg1 RR=(106-100)/(100-92.5)=0.80<1(구 차단) /
    blended avg=0.6·100+0.4·95=98 → RR=(106-98)/(98-92.5)=1.45≥1 → eqs 통과(enqueue↔fire SSOT 정렬).
    (blended-basis 정렬 검증 — EV Stage-2 p_win 차등과 무관, prior 0.5 로 구 breakeven 고정.)"""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.5")
    rec = _rec(sl=92.5, tp=106.0, target_hi=100.0, enter2=95.0)
    th, reasons = build_thesis(rec, "leg1", mark=100.0)
    assert th is not None and "eqs_poor" not in reasons and th.eqs != "poor"


def test_fire_d2_ev_uses_setup_p_win(monkeypatch):
    """EV Stage-2 P2 + graded(2026-07-15): 동일 rr=0.9 서 회귀형(0.55)=통과·추세형(0.40)=deep SKIP.
    fire D2 는 deep −EV(EV<−0.20 floor)만 hard disq — 얕은 −EV 는 통과(seq 서 soft open).
    ⚠️ default prior 임시 baseline(0.505 un-gate) → 차단 검증엔 **문헌값 0.40 명시**."""
    # 회귀형: FearGreedExtreme(비추세) rr=(102.7−100)/(100−97)=0.9 → EV(0.9,0.55)=+0.045 → 통과
    th, reasons = build_thesis(
        _rec(engine="FearGreedExtreme", sl=97.0, tp=102.7, target_hi=100.0), "leg1", mark=100.0)
    assert "eqs_poor" not in reasons
    # 추세형: Breakdown rr=0.9, 문헌 prior 0.40 → EV(0.9,0.40)=0.36−0.60=−0.24 < −0.20(deep) → eqs_poor
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.40")
    th2, reasons2 = build_thesis(
        _rec(engine="Breakdown", sl=97.0, tp=102.7, target_hi=100.0), "leg1", mark=100.0)
    assert "eqs_poor" in reasons2


def test_fire_d2_shallow_negative_ev_passes(monkeypatch):
    """graded(2026-07-15): 얕은 −EV(−floor ≤ EV < 0)는 fire D2 통과(hard disq 아님) — seq 서 soft open.
    Breakdown rr=1.2, prior 0.40 → EV(1.2,0.40)=0.48−0.60=−0.12 (−0.20 < −0.12 < 0 = 얕은 −EV)."""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.40")
    th, reasons = build_thesis(
        _rec(engine="Breakdown", sl=97.0, tp=103.6, target_hi=100.0), "leg1", mark=100.0)
    assert "eqs_poor" not in reasons   # 얕은 −EV → 구 hard 차단 폐기, 통과


def test_eqs_single_leg_deep_neg_ev_still_blocks():
    """단일-leg(enter2 None) deep −EV(EV<−0.20)는 여전히 eqs_poor(garbage floor 불가침).
    Breakdown prior 0.505, rr=(103.5−100)/(100−92.5)=0.467 → EV≈0.505×0.467−0.495−cost≈−0.26 < −0.20."""
    rec = _rec(sl=92.5, tp=103.5, target_hi=100.0)   # enter2 없음, deep-low rr
    th, reasons = build_thesis(rec, "leg1", mark=100.0)
    assert th is not None and not th.is_valid and "eqs_poor" in reasons


def test_eqs_single_leg_shallow_neg_ev_passes():
    """graded: 단일-leg 얕은 −EV(−floor ≤ EV < 0)는 fire 통과 — 열되 seq 서 작게(구 hard block 폐기).
    Breakdown prior 0.505, rr=(106−100)/(100−92.5)=0.8 → EV≈0.505×0.8−0.495−cost≈−0.10 (얕은)."""
    rec = _rec(sl=92.5, tp=106.0, target_hi=100.0)   # enter2 없음, shallow-neg rr=0.8
    th, reasons = build_thesis(rec, "leg1", mark=100.0)
    assert "eqs_poor" not in reasons


# ── candle 헬퍼 (4h 추세 정렬 테스트용) ───────────────────────────────────────
def _candles(closes):
    return [SimpleNamespace(open=c, high=c, low=c, close=c, volume=100.0) for c in closes]


def _bearish_4h():
    return _candles([130.0 - i * 0.5 for i in range(60)])   # 하락 → trend bearish


def _bullish_4h():
    return _candles([100.0 + i * 0.5 for i in range(60)])   # 상승 → trend bullish


# ── D3 Worst-Pocket Eliminator: trend-follow ∧ regime block ∧ thesis 반대(4h) — 3-조건 AND ──
# [방향 재설계 site3] test_thesis_misaligned_helper 삭제 — _thesis_misaligned 함수 폐기(D3 veto 유일 소비자).


def test_regime_block_recorded_but_not_vetoed(monkeypatch):
    """[방향 재설계 site3, 도리#1] regime block + trend-follow + 4h 반대여도 *veto 안 함*. regime_verdict_fire
    는 journal/observe 로만 기록(소프트 컨텍스트). 추세추종 counter-trend 도 발화(regime 영향=confluence.score 가중)."""
    import trade.entry.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    # long + 하락 4h = 추세추종 counter-trend — 구 D3 면 veto, 이제 발화
    th, reasons = build_thesis(_rec(side="long", engine="Breakdown"), "leg1", mark=100.0,
                               snapshot=SimpleNamespace(candles_4h=_bearish_4h()))
    assert th.is_valid and "regime_block" not in reasons   # 방향 veto 폐기
    assert th.regime_verdict_fire == "block" and th.block_reasons == ["up_chop"]  # journal 보존(소프트)


def test_regime_block_but_thesis_ALIGNED_not_blocked(monkeypatch):
    """대표님 보존 철학: regime block + trend-follow 라도 thesis 정렬(4h 같은 방향)이면 veto 안 함.
    (block 전체를 hard veto 하지 않음 = 상승장 저항거부숏·하락장 지지반등롱 보존)."""
    import trade.entry.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    # long + 상승 4h = thesis 정렬 → 최악 포켓 아님 → 통과
    th, reasons = build_thesis(_rec(side="long", engine="Breakdown"), "leg1", mark=100.0,
                               snapshot=SimpleNamespace(candles_4h=_bullish_4h()))
    assert th.is_valid and "regime_block" not in reasons


def test_regime_block_carry_alone_does_NOT_veto():
    """G3 핵심: snapshot 없으면 carry 만으로 regime_block veto 안 함 — stale carry veto 폐기
    (과거 설계가 rec['regime_verdict']='block' 단독으로 막던 것 → fresh-only 전환, staleness 제거)."""
    th, reasons = build_thesis(_rec(regime_verdict="block"), "leg1", mark=100.0)  # snapshot=None
    assert th.is_valid and "regime_block" not in reasons


def test_regime_block_reversal_engine_exempt(monkeypatch):
    """G2: reversal/support-bounce 엔진(_TREND_FOLLOWING 밖)은 momentum-block 면제(반등보존, 100%숏 회귀차단)."""
    import trade.entry.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    th, reasons = build_thesis(_rec(engine="SupportDipLong"), "leg1", mark=100.0,
                               snapshot=SimpleNamespace())
    assert th.is_valid and "regime_block" not in reasons   # reversal 엔진 → D3 면제


# ── D4 eligibility=suppress: DEFER(observe-only, veto 아님) — forward cohort+codex-quant 전 미enforce ──
def test_eligibility_suppress_deferred_no_veto():
    th, reasons = build_thesis(_rec(elig_verdict="suppress"), "leg1", mark=100.0,
                               snapshot=SimpleNamespace())
    assert th.is_valid and "elig_suppress" not in reasons   # D4 deferred(safety lens +EV 포켓 보존)


# ── D6 approach=panic ∧ thesis 역행 (그룹 B, snapshot 재계산) ──────────────────
def test_approach_panic_misaligned_penalizes(monkeypatch):
    """[S4c] approach_panic(미시구조 soft) → binary veto 폐기 → is_valid 유지 + score_penalty 합류."""
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "panic", "thesis_aligned": False})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid                                   # soft → 차단 안 함
    assert "approach_panic" in reasons                   # disqualifiers 기록은 유지
    assert "approach_panic" in th.soft_disqualifiers
    assert th.score_penalty > 0


def test_approach_orderly_does_not_block(monkeypatch):
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "orderly", "thesis_aligned": True})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid and "approach_panic" not in reasons


# ── D7 over_extension: thesis 가 평가하지 않음 (S4c, deep-review S2: executor._apply_over_extension_gate SSOT) ──
def test_over_extension_not_evaluated_by_thesis(monkeypatch):
    """[S4c] over_ext 는 executor 단일경로 SSOT — enabled+block 이어도 thesis disq 에 안 들어감.
    (과거: thesis-soft + executor-hard 이중게이트 → soft 강등이 executor binary block 에 무효화 = 비대칭 해소.)"""
    monkeypatch.setattr(oeg, "is_enabled", lambda: True)
    monkeypatch.setattr(oeg, "evaluate_from_signal",
                        lambda sig, snap: SimpleNamespace(action="block", ext_score=0.9,
                                                          flow_confirm=0.0, flow_strong=False, hardcap=False))
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid                                       # thesis 는 over_ext 무관
    assert "over_ext_block" not in reasons and "over_ext_block" not in th.soft_disqualifiers


# ── 그룹 C: regime *방향* hard-block 은 ThesisBuilder 가 판정 안 함(executor 소유) ──
def test_regime_side_NOT_evaluated(monkeypatch):
    # counter-trend 처럼 보이는 rec(short) + 좋은 좌표 + 그룹A/B 트리거 없음 → 방향 이유로 막지 않음
    # (방향 무개입 검증 — EV Stage-2 p_win 차등과 무관, prior 0.5.)
    # ⚠️ E3(cost_R): rr=1.0·p=0.5 는 fee-aware EV floor(비용 −0.04R)에 걸리므로 D2 와 무관하게
    # RR 여유(short sl=103·tp=95.5 → rr=1.5, EV≈+0.21R)를 둬 D3(방향) 미평가만 격리 검증.
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.5")
    th, reasons = build_thesis(_rec(side="short", sl=103.0, tp=95.5, engine="Breakdown"),
                               "leg1", mark=100.0)
    assert th.is_valid
    assert not any(k in r for r in reasons for k in ("side", "direction", "counter", "regime_side"))


# ── 전부 통과 → 유효 Thesis ───────────────────────────────────────────────────
def test_valid_thesis_passes():
    th, reasons = build_thesis(_rec(sl=99.0, tp=103.0), "leg1", mark=100.0)
    assert th.is_valid and reasons == []
    assert th.eqs == "good" and th.rr == 3.0
    assert th.source_engine == "Breakdown" and th.entry_zone == (99.5, 100.5)


def test_snapshot_none_skips_group_B(monkeypatch):
    # snapshot=None → approach/over_ext 평가 안 함(설령 patch 돼있어도 호출 X)
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda *a, **k: {"character": "panic", "thesis_aligned": False})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=None)
    assert th.is_valid and "approach_panic" not in reasons


# ── [방향 재설계 site3] ADA류 추세추종 counter-trend: regime veto 폐기 → 발화(소프트만) ──────
def test_ada_style_counter_trend_not_vetoed_by_regime(monkeypatch):
    """[도리#1] ADA류(추세추종 Donchian 롱, 4h bearish=counter)도 regime 으로 hard-veto 안 함 — 발화한다.
    regime_verdict_fire 는 journal 기록(소프트). 품질 필터는 grade(score, 별도)가, regime 방향영향은
    confluence.score 가중(site1)이 담당. ⚠️ 구 D3 veto(ADA 차단)는 도리#1·#2(이전데이터=쓰레기)로 폐기."""
    import trade.entry.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    rec = _rec(side="long", sl=99.0, tp=103.0, engine="DonchianVolumeBreakout")
    th, reasons = build_thesis(rec, "leg1", mark=100.0,
                               snapshot=SimpleNamespace(candles_4h=_bearish_4h()))
    assert th.is_valid and "regime_block" not in reasons   # 방향 veto 폐기 → 발화
    assert th.regime_verdict_fire == "block"               # journal 보존(소프트 컨텍스트)
    assert isinstance(th, Thesis)


# ── 실 recompute 경로 행동커버 (deep-review S3 cov: 키스톤 핵심로직이 전부 stub 였음) ──
#    cell 만 mock(up_chop) — _recompute 입력prep + classify_momentum_verdict(real)는 실제 실행.
def _snap_for_recompute():
    return SimpleNamespace(candles_1h=(), candles_4h=(), candles_15m=(),
                           funding_rate=0.0, open_interest_change_pct=0.0)


def test_recompute_real_up_chop_returns_block(monkeypatch):
    import trade.observe.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    from trade.entry.thesis_builder import _recompute_momentum_verdict
    out = _recompute_momentum_verdict(_snap_for_recompute())
    assert out is not None and out["momentum_verdict"] == "block" and "up_chop" in out["block_reasons"]


def test_recompute_unknown_cell_returns_none(monkeypatch):
    """unknown-sentinel: cell='unknown' → label None 정규화 → 전입력 미상 → None(거짓 verdict 누수 차단)."""
    import trade.observe.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("unknown", "insufficient"))
    from trade.entry.thesis_builder import _recompute_momentum_verdict
    snap = SimpleNamespace(candles_1h=(), candles_4h=(), candles_15m=(),
                           funding_rate=None, open_interest_change_pct=None)
    assert _recompute_momentum_verdict(snap) is None


def test_d3_real_recompute_records_verdict_no_veto(monkeypatch):
    """[방향 재설계 site3] 실제 _recompute(cell=up_chop)로 regime_verdict_fire='block' 기록되나 veto 안 함.
    추세추종 counter-trend(4h 반대)도 발화 — regime 은 방향 막지 않음(도리#1). regime_verdict_fire=journal."""
    import trade.observe.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    snap = SimpleNamespace(candles_1h=(), candles_4h=_bearish_4h(), candles_15m=(),
                           funding_rate=0.0, open_interest_change_pct=0.0)
    th, reasons = build_thesis(_rec(side="long", engine="Breakdown"), "leg1", mark=100.0, snapshot=snap)
    assert th.is_valid and "regime_block" not in reasons   # veto 폐기
    assert th.regime_verdict_fire == "block"               # journal 기록(소프트)


def test_d3_real_recompute_reversal_exempt(monkeypatch):
    """G2: 실제 up_chop block 이어도 reversal 엔진(_TREND_FOLLOWING 밖)은 면제(반등보존)."""
    import trade.observe.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    th, reasons = build_thesis(_rec(engine="SupportDipLong"), "leg1", mark=100.0,
                               snapshot=_snap_for_recompute())
    assert th.is_valid and "regime_block" not in reasons


def test_malformed_rec_failsoft_no_crash():
    """Codex S2: conviction/target_lo·hi 가 비정상(문자열)이어도 build_thesis 가 crash 안 함.
    E7(2026-07-12, 백서 04 S4): conviction/n_bases record-only 필드 삭제 → Thesis 미저장. malformed
    conviction 은 여전히 confidence(_safe_float 0.0 폴백)로 흡수돼 crash 안 함을 검증."""
    rec = _rec(sl=99.0, tp=103.0, conviction="abc", n_bases="x",
               target_lo="bad", target_hi=None)
    th, reasons = build_thesis(rec, "leg1", mark=100.0)   # snapshot=None → D3 skip
    assert th is not None                                  # malformed 흡수(_safe_float) → crash 안 함
    assert 0.0 <= th.confidence <= 1.0                     # confidence 유효 float(veto 아님)
    assert th.entry_zone == (0.0, 0.0)                     # malformed → 안전 기본값


def test_trend_following_sssot_resolves(monkeypatch):
    """deep-review S3: _is_trend_following 이 execution._TREND_FOLLOWING(cross-module SSOT)에 의존 —
    rename/이동 시 except→False 로 D3 가 *조용히 전면 무력화*된다. 이 테스트가 그 드리프트를 시끄럽게 잡는다."""
    from trade.entry.thesis_builder import _is_trend_following
    assert _is_trend_following("Breakdown") is True        # 추세추종 → D3 대상
    assert _is_trend_following("DonchianVolumeBreakout") is True
    assert _is_trend_following("SupportDipLong") is False   # reversal → 면제
    assert _is_trend_following("") is False                 # 빈 엔진 → 면제(fail-open, 과차단 금지)


# ── S4c: hard/soft 분리 — HARD(eqs_poor) 는 soft 와 공존해도 여전히 차단 ──
def test_eqs_poor_hard_blocks_even_with_soft(monkeypatch):
    """[S4c] D2 eqs_poor(RR<1=HARD) 는 approach_panic(soft)과 공존해도 binary 차단 유지 — 안전 hard 불변."""
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "panic", "thesis_aligned": False})
    th, reasons = build_thesis(_rec(sl=99.0, tp=100.5), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th is not None and not th.is_valid             # HARD eqs_poor → 차단(soft 가 못 살림)
    assert "eqs_poor" in reasons


def test_thesis_soft_penalty_exact_value(monkeypatch):
    """[S4c] approach_panic(유일 soft) → score_penalty = 1× quality_penalty(정확값)."""
    from trade.entry.score_funnel import quality_penalty
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "panic", "thesis_aligned": False})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid
    assert th.soft_disqualifiers == ["approach_panic"]
    assert th.score_penalty == quality_penalty()


def test_unknown_disqualifier_is_hard_failclosed():
    """[S4c fail-closed] SOFT 화이트리스트 밖 disqualifier(미래/미상 토큰)는 자동 HARD(차단) — 미지 disq 가
    조용히 발주를 허용하지 않게(deep-review S3). Thesis 직접구성으로 정책 핀."""
    th = Thesis(symbol="BTCUSDT", side="long", source_engine="X", decision_id="d",
                thesis=["x"], disqualifiers=["future_unknown_disq"],
                entry_zone=(0.0, 0.0), sl=95.0, tp=[105.0], rr=2.0, style="scalp",
                confidence=0.6, eqs="good")
    assert th.is_valid is False              # 미지 토큰 → HARD(fail-closed)
    assert th.soft_disqualifiers == []       # 화이트리스트 밖 = soft 아님
    assert th.score_penalty == 0.0
