"""IMP-372: 진입 stale 체결가 → 가짜 0분 TP1 → 학습오염 수정 테스트.

검증 축:
- entry_reprice 단위: drift reject(SHORT/LONG) / 소drift re-anchor(R·부호 보존) /
  invalid mark fail-closed / flag OFF passthrough / malformed SL repair 안 함.
- executor 통합: drift reject → blocked / 소drift → re-anchored entry 로 체결 /
  flag OFF → 기존(신호가) 동작.
- 학습 격리: 진입 stale fake-win(opener a17d0fed) 가 build_learning_positions/
  Kelly 가드 코호트에서 제외 / 정상(legit) 포지션은 보존 / flag OFF 면 미격리.
"""

import pytest

from config.settings import Settings
from engine.execute.execution.entry_reprice import (
    REPRICE_DISABLED,
    REPRICE_OK,
    REPRICE_REANCHORED,
    REPRICE_REJECT_DRIFT,
    REPRICE_REJECT_NO_MARK,
    evaluate_entry_reprice,
    reanchor_to_live,
    resolve_live_entry_ref,
)
from engine.execute.execution.executor import Executor
from engine.execute.execution.paper_broker import PaperBroker
from engine.learn.review.position_reconstructor import (
    apply_fill_artifact_guard,
    reconstruct_positions,
)
from engine.learn.review.trade_logger import TradeLogger
from engine.risk.risk.risk_engine import RiskContext, RiskEngine
from trade.strategy.engines.trend_pullback import TradeSignal


def _sig(side, entry, sl, tp1, tp2, symbol="BTCUSDT", score=85, engine=""):
    return TradeSignal(
        symbol=symbol, side=side, entry_price=entry, stop_loss=sl,
        take_profit_1=tp1, take_profit_2=tp2, reason="t",
        analysis_score=score, engine_name=engine,
    )


class _Ctx:
    def __init__(self, marks):
        self.mark_prices = marks


class _Snap:
    def __init__(self, mp):
        self.mark_price = mp


# ── entry_reprice 단위 ───────────────────────────────────────────────────────
def test_short_small_drift_reanchor_preserves_geometry():
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    R = abs(sig.entry_price - sig.stop_loss)
    tp1_dist = abs(sig.take_profit_1 - sig.entry_price)
    live = 61800.0  # ~1.4bps < BTC 30bps
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REANCHORED
    ns = res.signal
    assert ns.entry_price == pytest.approx(live)
    assert abs(ns.entry_price - ns.stop_loss) == pytest.approx(R)          # R 보존
    assert abs(ns.take_profit_1 - ns.entry_price) == pytest.approx(tp1_dist)
    # SHORT geometry 유효: SL>entry, TP1<entry
    assert ns.stop_loss > ns.entry_price
    assert ns.take_profit_1 < ns.entry_price


def test_long_small_drift_reanchor_preserves_geometry():
    sig = _sig("long", 100.0, 98.0, 103.0, 106.0, symbol="ETHUSDT")
    R = abs(sig.entry_price - sig.stop_loss)
    live = 100.2  # 20bps < ETH 35bps
    res = evaluate_entry_reprice(sig, _Ctx({"ETHUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REANCHORED
    ns = res.signal
    assert abs(ns.entry_price - ns.stop_loss) == pytest.approx(R)
    assert ns.stop_loss < ns.entry_price
    assert ns.take_profit_1 > ns.entry_price


def test_short_drift_reject():
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    live = 60816.0  # 163bps >> BTC 30bps
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REJECT_DRIFT
    assert res.blocked
    assert res.drift_bps > 100
    assert "entry_stale_signal_drift" in res.reason


def test_long_drift_reject():
    sig = _sig("long", 100.0, 98.0, 103.0, 106.0, symbol="ETHUSDT")
    live = 99.0  # 100bps >> ETH 35bps
    res = evaluate_entry_reprice(sig, _Ctx({"ETHUSDT": live}), _Snap(live), enabled=True)
    assert res.status == REPRICE_REJECT_DRIFT
    assert res.blocked


def test_invalid_mark_fail_closed():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    # context mark 없음 + snapshot 없음 → fail-closed (signal.entry_price fallback 금지)
    res = evaluate_entry_reprice(sig, _Ctx({}), None, enabled=True)
    assert res.status == REPRICE_REJECT_NO_MARK
    assert res.blocked
    assert res.reason == "entry_live_mark_unavailable"


def test_invalid_mark_nonpositive_fail_closed():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    for bad in (0.0, -5.0, float("nan"), float("inf")):
        res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": bad}), _Snap(bad), enabled=True)
        assert res.status == REPRICE_REJECT_NO_MARK, bad


def test_snapshot_fallback_when_context_mark_missing():
    # context mark 없음 → snapshot.mark_price fallback
    assert resolve_live_entry_ref("XRPUSDT", _Ctx({}), _Snap(100.05)) == pytest.approx(100.05)


def test_snapshot_fallback_when_context_mark_invalid():
    # codex S3-4: context mark 가 0/nan/inf(invalid)이어도 valid snapshot 으로 fallback.
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        ref = resolve_live_entry_ref("BTCUSDT", _Ctx({"BTCUSDT": bad}), _Snap(60816.0))
        assert ref == pytest.approx(60816.0), bad


def test_both_invalid_returns_none():
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({"BTCUSDT": 0.0}), _Snap(0.0)) is None
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({}), _Snap(float("nan"))) is None
    assert resolve_live_entry_ref("BTCUSDT", _Ctx({}), None) is None


def test_context_mark_uppercase_key_match():
    # mark_prices 키가 대문자만 있어도 매칭
    assert resolve_live_entry_ref("btcusdt", _Ctx({"BTCUSDT": 60800.0}), None) == pytest.approx(60800.0)


def test_flag_off_passthrough():
    sig = _sig("short", 61808.0, 62730.0, 60898.0, 59799.0)
    live = 60816.0  # 큰 drift 이지만 flag OFF → passthrough
    res = evaluate_entry_reprice(sig, _Ctx({"BTCUSDT": live}), _Snap(live), enabled=False)
    assert res.status == REPRICE_DISABLED
    assert res.signal is sig
    assert not res.blocked


def test_reanchor_does_not_repair_malformed_sl():
    # LONG 인데 SL>entry (malformed) → 평행이동은 부호 보존 → 여전히 malformed (repair 안 함)
    sig = _sig("long", 100.0, 101.0, 105.0, 110.0)
    new_sig, detail = reanchor_to_live(sig, 100.0)  # delta=0
    assert detail is not None
    assert new_sig.stop_loss > new_sig.entry_price  # 여전히 invalid (repair 안 됨)


# ── executor 통합 ────────────────────────────────────────────────────────────
def _exec(tmp_path, monkeypatch, *, flag=True):
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")  # SEQ 격리(reprice 만 검증)
    monkeypatch.setenv("CRYPTO_DUPLICATE_GUARD_ENABLED", "0")  # 테스트간 교차 차단
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        # ⚠️ 실거래 paper state(data/positions_paper.json) 오염 방지 — tmp 격리 필수.
        paper_positions_path=tmp_path / "positions_paper.json",
        entry_live_mark_reprice_enabled=flag,
    ).validate()
    broker = PaperBroker(settings)
    executor = Executor(settings, broker, RiskEngine(settings))
    return executor, broker


def test_executor_drift_reject_blocks(tmp_path, monkeypatch):
    executor, broker = _exec(tmp_path, monkeypatch, flag=True)
    sig = _sig("short", 61808.6185, 62730.7739, 60898.8261, 59799.6575)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 60816.0})  # 163bps
    report = executor.execute_signal(sig, ctx)
    assert report.status == "blocked"
    assert "reject_drift" in report.reason or "entry_stale_signal_drift" in report.reason


def test_executor_small_drift_reanchors_fill(tmp_path, monkeypatch):
    executor, broker = _exec(tmp_path, monkeypatch, flag=True)
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.2})  # 20bps < 30
    report = executor.execute_signal(sig, ctx)
    assert report.status == "filled"
    pos = broker.positions.get("BTCUSDT")
    assert pos is not None
    # 체결가가 신호가(100.0) 아닌 live mark(100.2) 기준이어야 함(slippage ±)
    assert pos.entry_price > 100.1


def test_executor_flag_off_zero_divergence_fills(tmp_path, monkeypatch):
    # flag OFF + mark==신호가 → reprice 무간섭, 정상 체결(기존 동작 보존).
    executor, broker = _exec(tmp_path, monkeypatch, flag=False)
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.0})
    report = executor.execute_signal(sig, ctx)
    assert report.status == "filled"
    assert broker.positions.get("BTCUSDT") is not None


def test_executor_reprice_resolves_sizing_riskgate_desync(tmp_path, monkeypatch):
    """버그의 핵심 desync: sizing 은 entry(신호가), risk gate 는 mark 로 risk 산출 → 괴리 시
    risk-cap 오차단. flag ON 의 re-anchor 가 둘을 live mark 로 정렬 → 정상 체결.
    flag OFF(기존) 는 동일 입력에서 'risk exceeds cap' 으로 차단됨(=desync 재현)."""
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0)
    ex_on, b_on = _exec(tmp_path / "on", monkeypatch, flag=True)
    ctx_on = RiskContext(equity=b_on.cash_balance, open_positions=b_on.positions,
                         mark_prices={"BTCUSDT": 100.2})  # 20bps < 임계
    assert ex_on.execute_signal(sig, ctx_on).status == "filled"

    ex_off, b_off = _exec(tmp_path / "off", monkeypatch, flag=False)
    ctx_off = RiskContext(equity=b_off.cash_balance, open_positions=b_off.positions,
                          mark_prices={"BTCUSDT": 100.2})
    rep_off = ex_off.execute_signal(sig, ctx_off)
    # flag OFF: sizing(entry)↔risk gate(mark) desync → 오차단(기존 취약 동작).
    assert rep_off.status == "blocked"


# ── 학습 격리 (entry-stale fake-win) ──────────────────────────────────────────
def _contaminated_trades():
    """실오염 건(a17d0fed/aee9f23b) 재현: SHORT 진입 stale → 6초만에 TP1 partial."""
    opener = dict(
        id="a17d0fed", ts="2026-06-05T22:57:59+09:00", symbol="BTCUSDT", side="SELL",
        direction="SHORT", qty=0.04092, price=61808.6185, signal="Breakdown", mode="paper",
        pair_id="2c4173ef", stop_loss=62730.7739, tp1=60898.8261, tp2=59799.6575,
        fee=1.0117, initial_entry_price=61808.6185, initial_stop_loss=62730.7739)
    partial = dict(
        id="aee9f23b", ts="2026-06-05T22:58:05+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.02046, price=60822.2816, signal="Breakdown",
        pair_id="a17d0fed", fee=0.498, trigger_price=60816.2, fill_vs_trigger_bps=1.0,
        exit_reason="TP1_HIT", note="partial_close")
    final = dict(
        id="2c4173ef", ts="2026-06-05T23:58:00+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.02046, price=60800.0, signal="Breakdown",
        pair_id="a17d0fed", fee=0.498, trigger_price=60800.0, fill_vs_trigger_bps=1.0,
        exit_reason="FULL_CLOSE", note="full_close")
    return [opener, partial, final]


def test_quarantine_flags_contaminated(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    res = reconstruct_positions(_contaminated_trades())
    assert len(res.positions) == 1
    assert res.positions[0].entry_stale_fake_win is True
    # 학습 가드 적용 → 제외
    assert apply_fill_artifact_guard(res.positions) == []


def test_quarantine_off_keeps_contaminated(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_FILL_DIVERGENCE_GUARD_ENABLED", "0")
    res = reconstruct_positions(_contaminated_trades())
    # 플래그 OFF → 학습 격리 안 함 (flag 으로 롤백 가능)
    assert len(apply_fill_artifact_guard(res.positions)) == 1


def test_quarantine_keeps_legit_slow_tp1(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    trades = _contaminated_trades()
    # TP1 을 15분 뒤로(window 밖) → fake-win 아님
    trades[1]["ts"] = "2026-06-05T23:13:05+09:00"
    trades[1]["id"] = "legitpart"
    res = reconstruct_positions(trades)
    assert res.positions[0].entry_stale_fake_win is False
    assert len(apply_fill_artifact_guard(res.positions)) == 1


def test_quarantine_keeps_legit_fast_entry_at_mark(monkeypatch):
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    # 진입가 ≈ live mark(trigger≈tp1) → entry_bps 미미 → 격리 안 함(정상 빠른 익절).
    opener = dict(id="legit2", ts="2026-06-05T10:00:00+09:00", symbol="BTCUSDT", side="SELL",
        direction="SHORT", qty=0.01, price=60905.0, signal="Breakdown", pair_id="c3", mode="paper",
        stop_loss=61500.0, tp1=60898.8261, tp2=60000.0, fee=0.1,
        initial_entry_price=60905.0, initial_stop_loss=61500.0)
    partial = dict(id="cp3", ts="2026-06-05T10:00:30+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.005, price=60898.0, pair_id="legit2", fee=0.05,
        trigger_price=60899.0, exit_reason="TP1_HIT", note="partial_close")
    final = dict(id="c3", ts="2026-06-05T10:30:00+09:00", symbol="BTCUSDT", side="BUY",
        direction="SHORT", qty=0.005, price=60898.0, pair_id="legit2", fee=0.05,
        trigger_price=60898.0, exit_reason="FULL_CLOSE", note="full_close")
    res = reconstruct_positions([opener, partial, final])
    assert res.positions[0].entry_stale_fake_win is False


# ── v2 (2026-06-27): entry-side 괴리 직접 변별 — 정상 빠른 스캘프 보존 ────────────────
# deep-review focus=learning-loop 적발: v1 proxy 휴리스틱이 '정상 빠른 스캘프 TP1 win' 을
# 오격리(trigger_price=TP1 발화시점 mark 라 fresh 진입 + genuine <60s 이동도 |entry−trigger|≈
# TP1거리>임계 → window 만이 방어, 그러나 1m/3m 스캘프는 <60s TP1 이 정상). v2 = opener 의
# entry_fill_vs_trigger_bps(진입 체결가 vs 진입시점 live mark) 직접 측정으로 변별.

def _fast_scalp_trades(*, entry_fvt, born_past=True, mode="paper", extra_opener=None):
    """fresh 진입 + 60초 내 TP1 win(=v1 오격리 시나리오). entry_fvt 만 fresh/stale 구분.

    LONG: 진입 100.02, TP1 100.5(48bps 거리 > BTC 30bps 임계), TP1 partial 30초 후.
    trigger 100.51 ≥ tp1 → v1 born_past_tp1 True + |entry−trigger|≈48bps>임계 → v1 이면 격리.
    mode: venue-gate 검증용(paper=판정 / binance_virtual=venue noise 미판정).
    extra_opener: opener 에 병합할 추가 키(addon_count 등 multi-leg gate 검증용).
    """
    opener = dict(
        id="fastscalp", ts="2026-06-27T10:00:00+09:00", symbol="BTCUSDT", side="BUY",
        direction="LONG", qty=0.01, price=100.02, signal="Scalp1m", pair_id="fs_final",
        stop_loss=99.5, tp1=100.5, tp2=101.0, fee=0.05, trade_style="scalp", mode=mode,
        initial_entry_price=100.02, initial_stop_loss=99.5,
        entry_trigger_price=100.0, entry_fill_vs_trigger_bps=entry_fvt)
    if extra_opener:
        opener.update(extra_opener)
    partial = dict(
        id="fs_p", ts="2026-06-27T10:00:30+09:00", symbol="BTCUSDT", side="SELL",
        direction="LONG", qty=0.005, price=100.5, pair_id="fastscalp", fee=0.025,
        trigger_price=100.51 if born_past else 100.49,
        exit_reason="TP1_HIT", note="partial_close")
    final = dict(
        id="fs_final", ts="2026-06-27T10:05:00+09:00", symbol="BTCUSDT", side="SELL",
        direction="LONG", qty=0.005, price=100.6, pair_id="fastscalp", fee=0.025,
        trigger_price=100.6, exit_reason="FULL_CLOSE", note="full_close")
    return [opener, partial, final]


def test_v2_genuine_fast_scalp_fresh_entry_preserved(monkeypatch):
    """⭐ deep-review pin: fresh 진입(entry_fvt≈slippage) + 60초내 48bps TP1 win → 미격리.

    v1 이면 born_past_tp1 True + entry_bps 48bps > 30bps + <60s → 격리(false positive).
    v2 PRIMARY: |entry_fvt|=3bps < 30bps thr → fresh → 미격리.
    """
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    res = reconstruct_positions(_fast_scalp_trades(entry_fvt=3.0))
    p = res.positions[0]
    assert p.entry_stale_fake_win is False, "fresh fill 정상 빠른 스캘프가 오격리됨"
    assert p.entry_fill_vs_trigger_bps == pytest.approx(3.0)  # carry 투명성
    assert len(apply_fill_artifact_guard(res.positions)) == 1  # 코호트 보존


def test_v2_stale_fill_new_data_flagged(monkeypatch):
    """신규 데이터 stale fill(reprice OFF 시 신호가 체결) → PRIMARY 가 격리.

    |entry_fvt|=150bps > 30bps thr → stale → 격리. window/born_past 무관(직접 측정).
    """
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    res = reconstruct_positions(_fast_scalp_trades(entry_fvt=150.0))
    assert res.positions[0].entry_stale_fake_win is True
    assert apply_fill_artifact_guard(res.positions) == []


def test_v2_primary_overrides_legacy_window_geometry(monkeypatch):
    """PRIMARY(entry_fvt) 가 있으면 레거시 4조건(window/born_past/entry_bps)을 무시한다.

    동일 trades(born_past_tp1 True, entry_bps 48bps, <60s = v1 격리 조건 충족)라도
    entry_fvt 만으로 갈림: 3bps→미격리, 150bps→격리. → 변별자가 entry_fvt 로 이동했음을 핀.
    """
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    assert reconstruct_positions(_fast_scalp_trades(entry_fvt=3.0)).positions[0].entry_stale_fake_win is False
    assert reconstruct_positions(_fast_scalp_trades(entry_fvt=150.0)).positions[0].entry_stale_fake_win is True


def test_v2_threshold_boundary(monkeypatch):
    """BTC 임계 30bps 경계: 29bps 미격리 / 31bps 격리 (PRIMARY는 strict >)."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    assert reconstruct_positions(_fast_scalp_trades(entry_fvt=29.0)).positions[0].entry_stale_fake_win is False
    assert reconstruct_positions(_fast_scalp_trades(entry_fvt=31.0)).positions[0].entry_stale_fake_win is True


def test_v2_legacy_row_without_entry_fvt_uses_fallback(monkeypatch):
    """entry-side 미측정(레거시) 행은 구 proxy 휴리스틱으로 폴백 — a17d0fed(paper) 격리 유지."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    res = reconstruct_positions(_contaminated_trades())  # entry_fvt 없음, mode=paper
    p = res.positions[0]
    assert p.entry_stale_fake_win is True            # FALLBACK 작동
    assert p.entry_fill_vs_trigger_bps is None        # 미측정 → None carry


# ── v2.1 (deep-review S2 2건): venue-gate(paper-only) + multi-leg gate ────────────────
# deep-review 적발: ① binance_virtual 은 fill=testnet avgPrice ≠ mainnet mark 라 entry_fvt=
# venue noise(staleness 아님) → 정상 스캘프를 venue 괴리로 재격리. P1(stale 신호가 체결)은
# paper 전용(a17d0fed mode=paper) → paper 행만 판정. ② addon/ladder 평단 진입은 leg1 측정과
# desync + 단일leg fake win 아님 → 미판정.

def test_v21_binance_virtual_venue_noise_not_quarantined(monkeypatch):
    """⭐ deep-review S2-1: binance_virtual 에서 큰 entry_fvt(=testnet↔mainnet venue noise)라도
    정상 빠른 스캘프는 미격리(venue-gate). 같은 entry_fvt 가 paper 면 격리됨을 대조."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    # binance_virtual: 40bps venue noise(ETH35/FIL·DOGE45 수준 정상 testnet 괴리) → 미격리
    bv = reconstruct_positions(_fast_scalp_trades(entry_fvt=40.0, mode="binance_virtual")).positions[0]
    assert bv.entry_stale_fake_win is False, "binance_virtual venue noise 가 정상 스캘프를 오격리"
    assert bv.entry_fill_vs_trigger_bps == pytest.approx(40.0)  # 진단용 carry 는 유지
    assert len(apply_fill_artifact_guard([bv])) == 1            # 코호트 보존
    # 대조: 동일 40bps 가 paper 면(같은 프레임 staleness) 격리.
    pp = reconstruct_positions(_fast_scalp_trades(entry_fvt=40.0, mode="paper")).positions[0]
    assert pp.entry_stale_fake_win is True


def test_v21_addon_position_not_quarantined(monkeypatch):
    """deep-review S2-2: addon(pyramid) 병합 진입은 leg1 entry_fvt 와 desync + 단일leg 0분
    fake win 아님 → 미판정. addon_count>0 면 큰 entry_fvt 라도 격리 안 함."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    # paper + 큰 entry_fvt(150bps) 인데 addon_count=1 → multi-leg gate 로 미판정.
    p = reconstruct_positions(
        _fast_scalp_trades(entry_fvt=150.0, mode="paper", extra_opener={"addon_count": 1})
    ).positions[0]
    assert p.entry_stale_fake_win is False
    # ladder_leg_count 도 동일(ladder 는 addon_count 안 올림).
    p2 = reconstruct_positions(
        _fast_scalp_trades(entry_fvt=150.0, mode="paper", extra_opener={"ladder_leg_count": 1})
    ).positions[0]
    assert p2.entry_stale_fake_win is False


def test_v21_merge_addon_invalidates_entry_fvt(tmp_path):
    """producer: merge_addon_entry 가 opener.price 평단 갱신 시 entry-side 측정을 무효화한다
    (leg1 잔재로 stale 오판 방지)."""
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.01, price=100.0,
                 signal="Scalp1m", mode="binance_virtual", stop_loss=99.0, tp1=101.0,
                 entry_trigger_price=99.5)  # entry_fvt 기록됨(50bps)
    rows = tl._load()
    op = [r for r in rows if r.get("side") == "BUY"][-1]
    assert "entry_fill_vs_trigger_bps" in op  # 최초 기록 확인
    tl.merge_addon_entry(symbol="BTCUSDT", direction="LONG", added_qty=0.01, added_price=100.5)
    rows2 = tl._load()
    op2 = [r for r in rows2 if r.get("side") == "BUY"][-1]
    assert op2["addon_count"] == 1
    assert "entry_fill_vs_trigger_bps" not in op2  # 평단 갱신 → 무효화
    assert "entry_trigger_price" not in op2


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_v21_multileg_gate_corrupt_count_no_crash(monkeypatch, bad):
    """deep-review S2: multi-leg gate 가 corrupt addon_count/ladder_leg_count(NaN/Inf)에
    int() 크래시하면 안 됨 — reconstruct_positions 의 corrupt-row 내성 계약 유지.

    int(_f(nan)) 는 ValueError, int(_f(inf)) 는 OverflowError 였음 → _int_count 가 isfinite
    선검사로 0(=addon 없음) 처리. 핵심 계약 = reconstruct 가 예외 없이 완주 + flag 는 bool.
    corrupt count 는 0 으로 안전 격하돼 포지션은 PRIMARY 로 정상 판정된다(entry_fvt 200>임계 → True)."""
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "1")
    for key in ("addon_count", "ladder_leg_count"):
        trades = _fast_scalp_trades(entry_fvt=200.0, mode="paper", extra_opener={key: bad})
        res = reconstruct_positions(trades)  # ValueError/OverflowError 없이 완주해야 함
        assert len(res.positions) == 1
        # corrupt count → _int_count 0 → multi-leg gate 미발동 → PRIMARY 정상 판정(bool).
        assert isinstance(res.positions[0].entry_stale_fake_win, bool)
        assert res.positions[0].entry_stale_fake_win is True  # entry_fvt 200 > 임계
    # has_addon(CleanPosition) 도 corrupt count 에서 크래시 없이 False.
    p = reconstruct_positions(
        _fast_scalp_trades(entry_fvt=5.0, mode="paper", extra_opener={"addon_count": bad})
    ).positions[0]
    assert p.has_addon is False


def test_v2_executor_records_entry_side_divergence(tmp_path, monkeypatch):
    """producer 통합: executor 진입이 opener 에 entry_trigger_price + entry_fill_vs_trigger_bps
    를 기록한다(reprice ON 소drift → re-anchor → fill≈live mark → 괴리≈slippage)."""
    monkeypatch.setenv("CRYPTO_FEE_EDGE_GATE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SEQ_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_DUPLICATE_GUARD_ENABLED", "0")
    settings = Settings(
        paper_order_log=tmp_path / "orders.jsonl",
        paper_positions_path=tmp_path / "positions_paper.json",
        entry_live_mark_reprice_enabled=True,
    ).validate()
    broker = PaperBroker(settings)
    tl = TradeLogger(log_path=tmp_path / "trade_log.json")
    executor = Executor(settings, broker, RiskEngine(settings), trade_logger=tl)
    sig = _sig("long", 100.0, 95.0, 105.0, 110.0, engine="Scalp1m")
    ctx = RiskContext(equity=broker.cash_balance, open_positions=broker.positions,
                      mark_prices={"BTCUSDT": 100.2})  # 20bps < 30 → re-anchor
    report = executor.execute_signal(sig, ctx)
    assert report.status == "filled"
    # opener 행 검사: entry-side 측정 필드 기록 확인.
    rows = tl._load()
    openers = [r for r in rows if r.get("direction") == "LONG" and r.get("side") == "BUY"]
    assert openers, "opener row not logged"
    op = openers[-1]
    assert "entry_trigger_price" in op
    assert op["entry_trigger_price"] == pytest.approx(100.2, abs=0.01)  # live mark
    assert "entry_fill_vs_trigger_bps" in op
    # fill≈live mark(re-anchored) → 괴리 작음(슬리피지 수준, BTC 30bps thr 미만).
    assert abs(op["entry_fill_vs_trigger_bps"]) < 30.0
    # 재구성기가 이 fresh 진입을 stale 로 오판하지 않음.
    res = reconstruct_positions(rows)
    assert all(not p.entry_stale_fake_win for p in res.positions)
