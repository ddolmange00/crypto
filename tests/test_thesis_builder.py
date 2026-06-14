"""Phase 1.5 S1 — ThesisBuilder build_thesis 단위 검증.

disqualifier 전수(그룹 A 운반 / 그룹 B 재계산) + 그룹 C(regime 방향) 미평가 + ADA 재현
(regime block 운반 → fire 시점 veto = '생각이 주문으로 전달되어 막힌다'). 순수함수·LLM 0.
"""
from __future__ import annotations

from types import SimpleNamespace

import engine.analysis.approach_character as ac
import engine.execution.over_extension_gate as oeg
from engine.signal.thesis_builder import Thesis, build_thesis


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


# ── candle 헬퍼 (4h 추세 정렬 테스트용) ───────────────────────────────────────
def _candles(closes):
    return [SimpleNamespace(open=c, high=c, low=c, close=c, volume=100.0) for c in closes]


def _bearish_4h():
    return _candles([130.0 - i * 0.5 for i in range(60)])   # 하락 → trend bearish


def _bullish_4h():
    return _candles([100.0 + i * 0.5 for i in range(60)])   # 상승 → trend bullish


# ── D3 Worst-Pocket Eliminator: trend-follow ∧ regime block ∧ thesis 반대(4h) — 3-조건 AND ──
def test_thesis_misaligned_helper():
    """_thesis_misaligned: 진입이 큰 4h 추세 반대일 때만 True(ADA류). flat/미상/정렬은 False(보존)."""
    from engine.signal.thesis_builder import _thesis_misaligned
    assert _thesis_misaligned("long", SimpleNamespace(candles_4h=_bearish_4h())) is True   # long vs 하락=반대
    assert _thesis_misaligned("short", SimpleNamespace(candles_4h=_bearish_4h())) is False  # short vs 하락=정렬
    assert _thesis_misaligned("short", SimpleNamespace(candles_4h=_bullish_4h())) is True   # short vs 상승=반대
    assert _thesis_misaligned("long", SimpleNamespace(candles_4h=_bullish_4h())) is False   # long vs 상승=정렬
    assert _thesis_misaligned("long", SimpleNamespace(candles_4h=())) is False              # 미상=보존


def test_regime_block_fresh_recompute_blocks(monkeypatch):
    """3-조건 충족(trend-follow Breakdown + regime block + 4h 반대) → veto."""
    import engine.signal.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    # long + 하락 4h = thesis 반대
    th, reasons = build_thesis(_rec(side="long", engine="Breakdown"), "leg1", mark=100.0,
                               snapshot=SimpleNamespace(candles_4h=_bearish_4h()))
    assert not th.is_valid and "regime_block" in reasons
    assert th.regime_verdict_fire == "block" and th.block_reasons == ["up_chop"]


def test_regime_block_but_thesis_ALIGNED_not_blocked(monkeypatch):
    """대표님 보존 철학: regime block + trend-follow 라도 thesis 정렬(4h 같은 방향)이면 veto 안 함.
    (block 전체를 hard veto 하지 않음 = 상승장 저항거부숏·하락장 지지반등롱 보존)."""
    import engine.signal.thesis_builder as tb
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
    import engine.signal.thesis_builder as tb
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
def test_approach_panic_misaligned_blocks(monkeypatch):
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "panic", "thesis_aligned": False})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert not th.is_valid and "approach_panic" in reasons


def test_approach_orderly_does_not_block(monkeypatch):
    monkeypatch.setattr(ac, "classify_approach_character",
                        lambda snap, side, **k: {"character": "orderly", "thesis_aligned": True})
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid and "approach_panic" not in reasons


# ── D7 over_extension: mode()=enforce 일 때만 veto (default observe=dormant, enforce 데이터반증) ──
def test_over_extension_block_only_when_enforce(monkeypatch):
    monkeypatch.setattr(oeg, "mode", lambda: "enforce")   # 명시 enforce 시에만 veto
    monkeypatch.setattr(oeg, "evaluate_from_signal",
                        lambda sig, snap: SimpleNamespace(action="block", ext_score=0.9,
                                                          flow_confirm=0.0, flow_strong=False, hardcap=False))
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert not th.is_valid and "over_ext_block" in reasons


def test_over_extension_observe_mode_does_NOT_veto(monkeypatch):
    """deep-review S2: D7 은 over_extension_gate.mode()=observe(default)면 veto 안 함(몰래 enforce 금지)."""
    monkeypatch.setattr(oeg, "mode", lambda: "observe")
    monkeypatch.setattr(oeg, "evaluate_from_signal",
                        lambda sig, snap: SimpleNamespace(action="block", ext_score=0.9,
                                                          flow_confirm=0.0, flow_strong=False, hardcap=False))
    th, reasons = build_thesis(_rec(), "leg1", mark=100.0, snapshot=SimpleNamespace())
    assert th.is_valid and "over_ext_block" not in reasons   # observe → dormant


# ── 그룹 C: regime *방향* hard-block 은 ThesisBuilder 가 판정 안 함(executor 소유) ──
def test_regime_side_NOT_evaluated():
    # counter-trend 처럼 보이는 rec(short) + 좋은 좌표 + 그룹A/B 트리거 없음 → 방향 이유로 막지 않음
    th, reasons = build_thesis(_rec(side="short", sl=103.0, tp=97.0, engine="Breakdown"),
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


# ── ⭐ ADA 재현: fire-시점 fresh regime momentum block → 발사 차단 ─────────────
def test_ada_regression_fresh_regime_block_vetoes(monkeypatch):
    """ADA: 추세추종 엔진(Donchian류) 롱이 발화 시점 up_chop bleed 환경이면 fresh-recompute veto.
    '생각(fire-시점 regime block)이 주문을 막는다' — stale carry 아닌 fresh 로(설계변경 Option B)."""
    import engine.signal.thesis_builder as tb
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    rec = _rec(side="long", sl=99.0, tp=103.0, engine="DonchianVolumeBreakout")
    # ADA류: 4h bearish 인데 long = thesis 반대 (Worst-Pocket 3-조건 충족)
    th, reasons = build_thesis(rec, "leg1", mark=100.0,
                               snapshot=SimpleNamespace(candles_4h=_bearish_4h()))
    assert not th.is_valid                  # 발주 보류
    assert "regime_block" in reasons
    assert isinstance(th, Thesis)           # journal 용 Thesis 는 반환됨


# ── 실 recompute 경로 행동커버 (deep-review S3 cov: 키스톤 핵심로직이 전부 stub 였음) ──
#    cell 만 mock(up_chop) — _recompute 입력prep + classify_momentum_verdict(real)는 실제 실행.
def _snap_for_recompute():
    return SimpleNamespace(candles_1h=(), candles_4h=(), candles_15m=(),
                           funding_rate=0.0, open_interest_change_pct=0.0)


def test_recompute_real_up_chop_returns_block(monkeypatch):
    import engine.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    from engine.signal.thesis_builder import _recompute_momentum_verdict
    out = _recompute_momentum_verdict(_snap_for_recompute())
    assert out is not None and out["momentum_verdict"] == "block" and "up_chop" in out["block_reasons"]


def test_recompute_unknown_cell_returns_none(monkeypatch):
    """unknown-sentinel: cell='unknown' → label None 정규화 → 전입력 미상 → None(거짓 verdict 누수 차단)."""
    import engine.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("unknown", "insufficient"))
    from engine.signal.thesis_builder import _recompute_momentum_verdict
    snap = SimpleNamespace(candles_1h=(), candles_4h=(), candles_15m=(),
                           funding_rate=None, open_interest_change_pct=None)
    assert _recompute_momentum_verdict(snap) is None


def test_d3_real_recompute_blocks_trend_following(monkeypatch):
    """D3 가 stub 아닌 실제 _recompute(cell=up_chop)+실제 _thesis_misaligned(4h 반대) 로 veto — end-to-end."""
    import engine.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    snap = SimpleNamespace(candles_1h=(), candles_4h=_bearish_4h(), candles_15m=(),
                           funding_rate=0.0, open_interest_change_pct=0.0)
    th, reasons = build_thesis(_rec(side="long", engine="Breakdown"), "leg1", mark=100.0, snapshot=snap)
    assert not th.is_valid and "regime_block" in reasons and th.regime_verdict_fire == "block"


def test_d3_real_recompute_reversal_exempt(monkeypatch):
    """G2: 실제 up_chop block 이어도 reversal 엔진(_TREND_FOLLOWING 밖)은 면제(반등보존)."""
    import engine.regime.regime_cell as rcell
    monkeypatch.setattr(rcell, "classify_regime_cell", lambda snap: ("up_chop", "mock"))
    th, reasons = build_thesis(_rec(engine="SupportDipLong"), "leg1", mark=100.0,
                               snapshot=_snap_for_recompute())
    assert th.is_valid and "regime_block" not in reasons


def test_malformed_rec_failsoft_no_crash():
    """Codex S2: conviction/n_bases/target_lo·hi 가 비정상(문자열)이어도 build_thesis 가 crash 안 함."""
    rec = _rec(sl=99.0, tp=103.0, conviction="abc", n_bases="x",
               target_lo="bad", target_hi=None)
    th, reasons = build_thesis(rec, "leg1", mark=100.0)   # snapshot=None → D3 skip
    assert th is not None and th.conviction == 0.0 and th.n_bases == 0
    assert th.entry_zone == (0.0, 0.0)                     # malformed → 안전 기본값


def test_trend_following_sssot_resolves(monkeypatch):
    """deep-review S3: _is_trend_following 이 execution._TREND_FOLLOWING(cross-module SSOT)에 의존 —
    rename/이동 시 except→False 로 D3 가 *조용히 전면 무력화*된다. 이 테스트가 그 드리프트를 시끄럽게 잡는다."""
    from engine.signal.thesis_builder import _is_trend_following
    assert _is_trend_following("Breakdown") is True        # 추세추종 → D3 대상
    assert _is_trend_following("DonchianVolumeBreakout") is True
    assert _is_trend_following("SupportDipLong") is False   # reversal → 면제
    assert _is_trend_following("") is False                 # 빈 엔진 → 면제(fail-open, 과차단 금지)
