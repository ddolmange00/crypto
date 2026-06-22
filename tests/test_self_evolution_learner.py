"""tests/test_self_evolution_learner.py — 자가발전 Step 2.

trade_log 실현 expectancy(net R) 기반 weapon weight 학습기 검증.
견고성 스택: N 게이트 · shrinkage · 델타 cap · floor/ceil · death 방지 · 키 일치.
"""
from __future__ import annotations

from engine.learn.ai_native.self_evolution import (
    derive_weapon_deltas_from_cells,
    load_clean_engine_cells,
    run_evolution_from_trades,
)


def _cell(n, net_r, *, std=None, **extra):
    # IMP-307: 학습기는 n_net_r(net R 표본수) + std_net_r 로 LCB(avg − z·std/√n) 산출.
    # std 기본 = max(0.1, |net_r|·0.5) → 양 avg 는 보통 LCB>0(upweight 적격), 음 avg 는 LCB<0.
    # LCB 부호를 명시 통제하려면 std= 로 지정.
    if std is None:
        std = max(0.1, abs(net_r) * 0.5)
    return {"n_closed": n, "n_net_r": n, "avg_net_r": net_r, "std_net_r": std,
            "win_rate": 50.0, "total_net_pnl": 0.0, "signal": "E", "regime": None, **extra}


# ─────────────────────────────────────────────────────────────────────────────
# N 게이트
# ─────────────────────────────────────────────────────────────────────────────
def test_n_gate_blocks_small_sample(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    assert derive_weapon_deltas_from_cells({"Scalp3m": _cell(29, 0.5)}, {}) == {}


def test_n_gate_allows_sufficient_sample(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    d = derive_weapon_deltas_from_cells({"Scalp3m": _cell(30, 0.5)}, {})
    assert "Scalp3m" in d


# ─────────────────────────────────────────────────────────────────────────────
# expectancy 부호 → weight 방향
# ─────────────────────────────────────────────────────────────────────────────
def test_positive_expectancy_raises_weight(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    d = derive_weapon_deltas_from_cells({"Scalp3m": _cell(100, 0.5)}, {})
    assert d["Scalp3m"] > 0


def test_negative_expectancy_lowers_weight(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    d = derive_weapon_deltas_from_cells({"Breakdown": _cell(100, -0.5)}, {})
    assert d["Breakdown"] < 0


def test_none_net_r_skipped(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    assert derive_weapon_deltas_from_cells({"E": {"n_closed": 100, "avg_net_r": None}}, {}) == {}


# ─────────────────────────────────────────────────────────────────────────────
# 델타 cap (단일 갱신 |Δ|≤cap)
# ─────────────────────────────────────────────────────────────────────────────
def test_delta_cap_limits_single_update(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP", "0.05")
    # 거대한 expectancy 라도 한 번에 0.05 초과 이동 불가
    d = derive_weapon_deltas_from_cells({"E": _cell(1000, 5.0)}, {"E": 1.0})
    assert abs(d["E"]) <= 0.05 + 1e-9
    assert d["E"] == 0.05


# ─────────────────────────────────────────────────────────────────────────────
# shrinkage (소표본일수록 적게 이동)
# ─────────────────────────────────────────────────────────────────────────────
def test_shrinkage_small_n_moves_less(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP", "1.0")  # cap 해제로 shrinkage 효과 노출
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_SHRINKAGE_K", "20")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_EXPECTANCY_GAIN", "0.5")
    small = derive_weapon_deltas_from_cells({"E": _cell(30, 0.4)}, {})["E"]
    large = derive_weapon_deltas_from_cells({"E": _cell(300, 0.4)}, {})["E"]
    assert large > small > 0  # 표본 많을수록 prior 수축 덜함 → 더 큰 이동


# ─────────────────────────────────────────────────────────────────────────────
# floor / ceil + death 방지
# ─────────────────────────────────────────────────────────────────────────────
def test_floor_death_prevention(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP", "1.0")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_FLOOR", "0.3")
    # 극단 음수 expectancy + 이미 floor → 0 으로 죽지 않음
    d = derive_weapon_deltas_from_cells({"E": _cell(1000, -10.0)}, {"E": 0.3})
    new_w = 0.3 + d.get("E", 0.0)
    assert new_w >= 0.3 - 1e-9
    # 신규(기본 1.0)에서 극단 음수 → floor 까지만(한 번에 cap=1.0 허용이므로 0.3 도달)
    d2 = derive_weapon_deltas_from_cells({"E": _cell(1000, -10.0)}, {"E": 1.0})
    assert 1.0 + d2["E"] >= 0.3 - 1e-9


def test_ceil_cap(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_DELTA_CAP", "1.0")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_WEIGHT_CEIL", "1.7")
    d = derive_weapon_deltas_from_cells({"E": _cell(1000, 10.0)}, {"E": 1.0})
    assert 1.0 + d["E"] <= 1.7 + 1e-9


# ─────────────────────────────────────────────────────────────────────────────
# 키 일치: 학습 산출 키 = runtime engine_name (trade_log signal)
# ─────────────────────────────────────────────────────────────────────────────
def test_keys_match_runtime_engine_names(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    cells = {"Scalp3m": _cell(50, 0.3), "TrendPullback": _cell(50, 0.3)}
    d = derive_weapon_deltas_from_cells(cells, {})
    # "...Signal" 접미사 없는 runtime 이름 그대로 (aggregator lookup 키와 일치)
    assert set(d) <= {"Scalp3m", "TrendPullback"}
    assert "Scalp3mSignal" not in d


# ─────────────────────────────────────────────────────────────────────────────
# end-to-end: trade_log → 학습 → EvolutionUpdate
# ─────────────────────────────────────────────────────────────────────────────
def _pair(i, engine="TrendPullback", entry=100.0, sl=95.0, exit_=110.0):
    oid, cid = f"o{i}", f"c{i}"
    return [
        {"id": oid, "ts": "2026-05-30T01:00:00+09:00", "symbol": "BTCUSDT",
         "side": "BUY", "direction": "LONG", "qty": 1.0, "price": entry,
         "signal": engine, "pair_id": cid,
         "initial_entry_price": entry, "initial_stop_loss": sl},
        {"id": cid, "ts": "2026-05-30T02:00:00+09:00", "symbol": "BTCUSDT",
         "side": "SELL", "direction": "LONG", "qty": 1.0, "price": exit_, "pair_id": oid},
    ]


# ── S1-WFA: run_evolution_from_trades 는 이제 purged walk-forward 게이트를 거친다 ──────
# (설계 flow/learn/ai_native/WFA_GATE_DESIGN.md §8). effectful mutation = OOS-validated only.
# 단일 시간대 trade(_pair)는 OOS fold 가 비어 fail-closed(무mutation)되므로, mutation 경로를
# 검증하는 테스트는 train(early)+oos(late) 두 시간대로 분할된 trade 를 공급해야 한다.
_WFA_TRAIN_O, _WFA_TRAIN_C = "2026-01-01T00:00:00+00:00", "2026-01-01T02:00:00+00:00"
_WFA_OOS_O, _WFA_OOS_C = "2026-06-01T00:00:00+00:00", "2026-06-01T02:00:00+00:00"


def _pair_at(i, open_ts, close_ts, engine="TrendPullback", entry=100.0, sl=95.0, exit_=110.0):
    oid, cid = f"o{i}", f"c{i}"
    return [
        {"id": oid, "ts": open_ts, "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 1.0, "price": entry, "signal": engine, "pair_id": cid,
         "initial_entry_price": entry, "initial_stop_loss": sl},
        {"id": cid, "ts": close_ts, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 1.0, "price": exit_, "pair_id": oid},
    ]


def _wfa_split_trades(n_train=12, n_oos=8, engine="TrendPullback", **kw):
    """train(early ts) + oos(late ts) 승리 pair — WFA 게이트 통과(net_r≈2.0 양 edge 지속).

    OOS_FRAC=0.5 + n_train>n_oos → t_cut 이 train 블록(최소 close)에 떨어져 clean split."""
    out = []
    for i in range(n_train):
        out += _pair_at(i, _WFA_TRAIN_O, _WFA_TRAIN_C, engine=engine, **kw)
    for j in range(n_oos):
        out += _pair_at(1000 + j, _WFA_OOS_O, _WFA_OOS_C, engine=engine, **kw)
    return out


def _set_wfa_env(monkeypatch):
    """결정적 게이트 통과 환경(낮은 표본문턱 + OOS_FRAC=0.5 + embargo 0)."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "5")
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_OOS_FRAC", "0.5")
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_MIN_OOS", "3")
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_EMBARGO_HOURS", "0")


def test_run_evolution_from_trades_end_to_end(monkeypatch, tmp_path):
    _set_wfa_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "hist.jsonl"))
    trades = _wfa_split_trades(12, 8)        # train 12 + oos 8 승리 롱(net_r≈2.0, OOS 양 edge 지속)
    upd = run_evolution_from_trades(trades=trades, current_weapon_weights={}, dry_run=True)
    assert "TrendPullback" in upd.weapon_weight_deltas   # train delta 가 OOS 검증 통과
    assert upd.weapon_weight_deltas["TrendPullback"] > 0
    assert upd.dry_run is True
    assert upd.applied is False
    assert upd.persisted is False            # dry_run → 영속 X
    assert upd.n_records == 20               # 12 + 8 closed positions
    assert "wfa" in upd.rationale
    assert (tmp_path / "hist.jsonl").exists()


def test_run_evolution_from_trades_below_gate_no_learn(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "hist.jsonl"))
    trades = []
    for i in range(10):                      # 10 < 30 → 학습 X
        trades.extend(_pair(i))
    upd = run_evolution_from_trades(trades=trades, current_weapon_weights={}, dry_run=True)
    assert upd.weapon_weight_deltas == {}
    assert upd.n_records == 10


def test_run_evolution_persists_on_apply(monkeypatch, tmp_path):
    """Step3 배선: applied(non-dry) 시 weapon_weights.json 에 절대 가중치 영속."""
    from engine.learn.ai_native.weapon_weights_store import load_weapon_weights

    _set_wfa_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(tmp_path / "w.json"))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "h.jsonl"))
    trades = _wfa_split_trades(12, 8)        # 승리 TrendPullback train+oos (net_r≈2.0)
    upd = run_evolution_from_trades(trades=trades, dry_run=False)   # applied
    assert "TrendPullback" in upd.weapon_weight_deltas
    assert upd.persisted is True             # 게이트 통과 → 영속
    w = load_weapon_weights(tmp_path / "w.json")
    assert "TrendPullback" in w
    assert w["TrendPullback"] > 1.0          # 양의 학습이 절대 가중치로 영속
    from engine.learn.ai_native.weapon_weights_store import load_learned_as_of_ts
    assert load_learned_as_of_ts(tmp_path / "w.json") == _WFA_TRAIN_C   # stamp = max train close


def test_run_evolution_dry_run_does_not_persist(monkeypatch, tmp_path):
    """dry_run 시 영속 X (관측만)."""
    from engine.learn.ai_native.weapon_weights_store import load_weapon_weights

    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(tmp_path / "w.json"))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "h.jsonl"))
    trades = []
    for i in range(35):
        trades.extend(_pair(i))
    run_evolution_from_trades(trades=trades, dry_run=True)
    assert load_weapon_weights(tmp_path / "w.json") == {}   # 파일 미생성


# ─────────────────────────────────────────────────────────────────────────────
# A1 상대중심화 — 적자국면 무차별 하향 방지 (적대검수 C1)
# ─────────────────────────────────────────────────────────────────────────────
def _cell2(n, net_r, *, std=None):
    if std is None:
        std = max(0.1, abs(net_r) * 0.5)
    return {"n_closed": n, "n_net_r": n, "avg_net_r": net_r, "std_net_r": std}


def test_relative_centering_multi_engine_discriminates(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.delenv("CRYPTO_EVOLVE_RELATIVE", raising=False)  # default ON
    d = derive_weapon_deltas_from_cells(
        {"A": _cell2(100, 0.6), "B": _cell2(100, 0.2)}, {})
    assert d["A"] > 0 and d["B"] < 0  # median 기준 위/아래


def test_relative_all_negative_no_upweight(monkeypatch):
    """IMP-307: 전 엔진 net 음수(LCB≤0)면 least-bad 도 **upweight 금지**. worst 만 하향,
    least-bad 는 최대 no-op. (구 정책 "적자국면 least-bad↑" 폐기 — net-loser 선택압 차단.)"""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.delenv("CRYPTO_EVOLVE_RELATIVE", raising=False)
    d = derive_weapon_deltas_from_cells(
        {"A": _cell2(100, -0.2), "B": _cell2(100, -0.6)}, {})
    assert d.get("A", 0.0) <= 0.0   # least-bad 도 절대 상승 X
    assert d["B"] < 0               # worst 하향


def test_relative_all_equal_no_move(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.delenv("CRYPTO_EVOLVE_RELATIVE", raising=False)
    d = derive_weapon_deltas_from_cells(
        {"A": _cell2(100, -0.5), "B": _cell2(100, -0.5)}, {})
    assert d == {}  # 동률 → 센터링 0 → 무변경


def test_relative_off_reverts_to_absolute_mass_downweight(monkeypatch):
    """RELATIVE=0 롤백 → 절대(구 동작): 전 엔진 음수면 전부 하향."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_EVOLVE_RELATIVE", "0")
    d = derive_weapon_deltas_from_cells(
        {"A": _cell2(100, -0.5), "B": _cell2(100, -0.5)}, {})
    assert d["A"] < 0 and d["B"] < 0  # 절대 → 무차별 하향(롤백 동작)


def test_single_engine_stays_absolute(monkeypatch):
    """적격 1개면 비교 대상 없음 → 절대 (단일 엔진 기존 테스트 호환)."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.delenv("CRYPTO_EVOLVE_RELATIVE", raising=False)
    d = derive_weapon_deltas_from_cells({"A": _cell2(100, -0.5)}, {})
    assert d["A"] < 0  # 단일 → 절대 하향


# ─────────────────────────────────────────────────────────────────────────────
# M1 합성 engine_name 제외
# ─────────────────────────────────────────────────────────────────────────────
def test_exclude_adopted_synthetic_keys(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.delenv("CRYPTO_EVOLVE_RELATIVE", raising=False)
    d = derive_weapon_deltas_from_cells(
        {"ADOPTED": _cell2(100, 0.6), "ADOPTED_SCALP_BURST": _cell2(100, 0.6),
         "TrendPullback": _cell2(100, 0.6)}, {})
    assert "ADOPTED" not in d and "ADOPTED_SCALP_BURST" not in d
    assert "TrendPullback" in d  # 실엔진만 학습


# ─────────────────────────────────────────────────────────────────────────────
# A2 시간창 — 오래된 오염 데이터 제외
# ─────────────────────────────────────────────────────────────────────────────
def _pair_ts(i, engine, open_ts, close_ts):
    oid, cid = f"o{i}", f"c{i}"
    return [
        {"id": oid, "ts": open_ts, "symbol": "BTCUSDT", "side": "BUY", "direction": "LONG",
         "qty": 1.0, "price": 100.0, "signal": engine, "pair_id": cid,
         "initial_entry_price": 100.0, "initial_stop_loss": 95.0},
        {"id": cid, "ts": close_ts, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
         "qty": 1.0, "price": 110.0, "pair_id": oid},
    ]


def test_min_ts_excludes_old_positions(monkeypatch):
    monkeypatch.setenv("CRYPTO_EVOLVE_MIN_TS", "2026-03-01T00:00:00+00:00")
    trades = (_pair_ts(1, "TrendPullback", "2026-01-01T01:00:00+00:00", "2026-01-01T02:00:00+00:00")
              + _pair_ts(2, "Breakdown", "2026-05-29T01:00:00+00:00", "2026-05-29T02:00:00+00:00"))
    cells = load_clean_engine_cells(trades)
    assert "Breakdown" in cells          # cutoff 이후
    assert "TrendPullback" not in cells   # cutoff 이전 → 제외


def test_no_window_keeps_all(monkeypatch):
    monkeypatch.delenv("CRYPTO_EVOLVE_MIN_TS", raising=False)
    monkeypatch.delenv("CRYPTO_EVOLVE_LOOKBACK_DAYS", raising=False)
    trades = (_pair_ts(1, "TrendPullback", "2026-01-01T01:00:00+00:00", "2026-01-01T02:00:00+00:00")
              + _pair_ts(2, "Breakdown", "2026-05-29T01:00:00+00:00", "2026-05-29T02:00:00+00:00"))
    cells = load_clean_engine_cells(trades)
    assert "Breakdown" in cells and "TrendPullback" in cells  # 필터 off → 전부


# ─────────────────────────────────────────────────────────────────────────────
# IMP-307: LCB(absolute-EV floor) — 고분산/소표본 upweight 차단
# ─────────────────────────────────────────────────────────────────────────────
def test_high_std_blocks_upweight(monkeypatch):
    """양의 avg 라도 std 커서 LCB≤0 → upweight 금지(우연한 양의 평균 보호)."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    # avg=0.3, std=3, n=30 → LCB=0.3 - 1.645*3/sqrt(30) ≈ -0.6 < 0
    d = derive_weapon_deltas_from_cells({"E": _cell(30, 0.3, std=3.0)}, {})
    assert d.get("E", 0.0) <= 0.0


def test_lcb_positive_allows_upweight(monkeypatch):
    """낮은 std → LCB>0 → upweight 허용."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    d = derive_weapon_deltas_from_cells({"E": _cell(100, 0.5, std=0.5)}, {})
    assert d["E"] > 0


def test_missing_std_blocks_upweight(monkeypatch):
    """std None(표본<2 등) → LCB 불가 → upweight 금지(보수)."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    d = derive_weapon_deltas_from_cells(
        {"E": {"n_net_r": 100, "avg_net_r": 0.5, "std_net_r": None}}, {})
    assert d.get("E", 0.0) <= 0.0


def test_eligibility_uses_n_net_r_not_n_closed(monkeypatch):
    """IMP-307: 적격 판정은 n_net_r 기준 — n_closed 많아도 net R 표본 부족이면 skip."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "50")
    cell = {"n_closed": 100, "n_net_r": 49, "avg_net_r": 0.5, "std_net_r": 0.3}
    assert derive_weapon_deltas_from_cells({"E": cell}, {}) == {}
    cell50 = {"n_closed": 100, "n_net_r": 50, "avg_net_r": 0.5, "std_net_r": 0.3}
    assert "E" in derive_weapon_deltas_from_cells({"E": cell50}, {})


# ─────────────────────────────────────────────────────────────────────────────
# IMP-307: evidence watermark — 동일 데이터 재학습(compounding) 차단
# ─────────────────────────────────────────────────────────────────────────────
def test_watermark_blocks_same_evidence_recompound(monkeypatch, tmp_path):
    """non-dry 1회 적용 후, 같은 trade 로 재실행 시 mutation skip(no_new_evidence)."""
    _set_wfa_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "hist.jsonl"))
    wpath = tmp_path / "weapon_weights.json"
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(wpath))
    import importlib
    import engine.learn.ai_native.weapon_weights_store as wws
    importlib.reload(wws)
    trades = _wfa_split_trades(12, 8)   # 동일 evidence set (WFA 통과)
    # 1회차: 게이트 통과 → weight 변경 + digest 저장
    u1 = run_evolution_from_trades(trades=trades, dry_run=False)
    w1 = wws.load_weapon_weights(wpath)
    assert u1.weapon_weight_deltas and u1.persisted  # 학습 발생·영속
    assert wws.load_evidence_digest(wpath) is not None
    # 2회차: 같은 trade → no_new_evidence → mutation 없음, weight 불변
    u2 = run_evolution_from_trades(trades=trades, dry_run=False)
    w2 = wws.load_weapon_weights(wpath)
    assert u2.weapon_weight_deltas == {}
    assert u2.persisted is False
    assert "no_new_evidence" in u2.rationale
    assert w1 == w2   # compounding 없음


def test_watermark_new_evidence_allows_mutation(monkeypatch, tmp_path):
    """evidence 가 바뀌면(새 trade 추가) 다시 mutation 허용."""
    _set_wfa_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "hist.jsonl"))
    wpath = tmp_path / "weapon_weights.json"
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(wpath))
    import importlib
    import engine.learn.ai_native.weapon_weights_store as wws
    importlib.reload(wws)
    trades = _wfa_split_trades(16, 8)
    run_evolution_from_trades(trades=trades, dry_run=False)
    d1 = wws.load_evidence_digest(wpath)
    trades = _wfa_split_trades(16, 14)   # oos 청산 추가 → evidence 변경(여전히 clean split: train>oos)
    u2 = run_evolution_from_trades(trades=trades, dry_run=False)
    d2 = wws.load_evidence_digest(wpath)
    assert d2 != d1                   # digest 갱신
    assert u2.persisted is True
    assert "no_new_evidence" not in u2.rationale


def test_watermark_digest_ignores_no_stop_positions():
    """Codex S1-2: r_multiple_net=None(stop 없는) 포지션 추가는 usable evidence 불변 →
    digest 불변(재mutation 차단). digest 는 net-R 포지션만 순회."""
    from engine.learn.ai_native.self_evolution import _evidence_digest
    from engine.learn.review.position_reconstructor import CleanPosition

    def _pos(coid, rnet):
        return CleanPosition(
            symbol="BTCUSDT", direction="LONG", signal="E", open_ts="t0", close_ts="t1",
            avg_entry_price=100.0, total_qty=1.0, n_legs=1, has_addon=False,
            gross_pnl=1.0, total_fee=0.1, net_pnl=0.9, pnl_pct=0.9, outcome="win",
            r_multiple=rnet, r_multiple_net=rnet,
            opener_id=coid, final_close_id="c" + coid, closer_ids=("c" + coid,),
        )
    base = [_pos("1", 1.5), _pos("2", -0.5)]
    d1 = _evidence_digest(base)
    d2 = _evidence_digest(base + [_pos("3", None)])   # stop 없는 포지션 추가
    assert d1 is not None and d1 == d2                 # digest 불변
    d3 = _evidence_digest(base + [_pos("4", 0.8)])     # 진짜 net-R 추가
    assert d3 != d1


def test_watermark_dry_run_never_persists(monkeypatch, tmp_path):
    """dry-run 은 digest/weight 영속 안 함(관측만)."""
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "hist.jsonl"))
    wpath = tmp_path / "weapon_weights.json"
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(wpath))
    import importlib
    import engine.learn.ai_native.weapon_weights_store as wws
    importlib.reload(wws)
    trades = []
    for i in range(35):
        trades.extend(_pair(i))
    run_evolution_from_trades(trades=trades, dry_run=True)
    assert wws.load_evidence_digest(wpath) is None  # 영속 없음
