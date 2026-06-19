"""메타인지 organ — confidence_calibration 단위테스트 (결정론·합성데이터).

검증축: (1) AUC 변별 정확성+동률 (2) Spearman 정확성 (3) 퍼지조인 1:1·미래누설無·필터
(4) reliability bins (5) calibrate 종단 (6) monotonicity (7) 경계(빈/단방향/소표본).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from engine.learn.review.confidence_calibration import (
    MatchedPair,
    build_opener_decision_ids,
    calibrate,
    compute_auc,
    join_predictions_to_outcomes,
    reliability_bins,
    spearman,
)


@dataclass
class _Pos:
    """CleanPosition 모의 — 조인이 읽는 속성만."""
    symbol: str
    direction: str
    avg_entry_price: float
    open_ts: str
    r_multiple_net: Optional[float]
    opener_id: str = ""


def _dec(ts, symbol, side, entry_price, conviction, decision_id=None):
    d = {"ts": ts, "symbol": symbol, "side": side,
         "entry_price": entry_price, "conviction": conviction}
    if decision_id is not None:
        d["decision_id"] = decision_id
    return d


# ── AUC ─────────────────────────────────────────────────────────────────────

def test_auc_perfect_discrimination():
    # 승자가 점수 최상위 → AUC 1.0
    assert compute_auc([1, 2, 3, 4], [False, False, True, True]) == 1.0
    # 승자가 최하위 → 0.0
    assert compute_auc([1, 2, 3, 4], [True, True, False, False]) == 0.0


def test_auc_interleaved():
    # 승자 점수 2,4 / 패자 1,3 → 0.75 (수기 검산)
    assert compute_auc([1, 2, 3, 4], [False, True, False, True]) == 0.75


def test_auc_ties_give_half():
    # 동률쌍마다 승1 패1 → 변별 없음 → 0.5
    assert compute_auc([1, 1, 2, 2], [False, True, False, True]) == 0.5


def test_auc_degenerate_none():
    assert compute_auc([1, 2, 3], [True, True, True]) is None   # 음성 0
    assert compute_auc([1, 2, 3], [False, False, False]) is None  # 양성 0
    assert compute_auc([], []) is None


# ── Spearman ─────────────────────────────────────────────────────────────────

def test_spearman_monotone():
    assert spearman([1, 2, 3, 4], [1, 2, 3, 4]) == 1.0
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0


def test_spearman_guards():
    assert spearman([1, 2], [1, 2]) is None         # n<3
    assert spearman([1, 1, 1], [1, 2, 3]) is None   # x 분산 0


# ── 퍼지조인 ─────────────────────────────────────────────────────────────────

def test_join_basic_match():
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.7)]
    pos = [_Pos("BTCUSDT", "LONG", 100.05, "2026-06-01T00:01:00+00:00", 1.2)]
    pairs = join_predictions_to_outcomes(decs, pos)
    assert len(pairs) == 1
    assert pairs[0].conviction == 0.7 and pairs[0].net_r == 1.2 and pairs[0].win is True


def test_join_no_double_count():
    # decision 1개, position 2개(둘 다 조건 충족) → 한 decision 이 한 번만 소비
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.7)]
    pos = [
        _Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:01:00+00:00", 1.0),
        _Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:02:00+00:00", -1.0),
    ]
    pairs = join_predictions_to_outcomes(decs, pos)
    assert len(pairs) == 1   # 한 건만 매칭(중복 소비 없음)


def test_join_side_and_price_and_ts_filters():
    base = "2026-06-01T00:00:00+00:00"
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0)]
    # side 불일치
    assert join_predictions_to_outcomes([_dec(base, "BTCUSDT", "short", 100.0, 0.7)], pos) == []
    # price 허용오차 초과(10% ≫ 15bps)
    assert join_predictions_to_outcomes([_dec(base, "BTCUSDT", "long", 110.0, 0.7)], pos) == []
    # ts 창 초과(2시간 차 > 30분)
    far = "2026-06-01T02:00:00+00:00"
    assert join_predictions_to_outcomes([_dec(far, "BTCUSDT", "long", 100.0, 0.7)], pos) == []


def test_join_picks_nearest_ts():
    # 두 decision 모두 조건 충족 → ts 더 가까운 쪽 선택
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:10:00+00:00", 1.0)]
    decs = [
        _dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.5),  # 10분 전
        _dec("2026-06-01T00:09:00+00:00", "BTCUSDT", "long", 100.0, 0.9),  # 1분 전(더 근접)
    ]
    pairs = join_predictions_to_outcomes(decs, pos)
    assert len(pairs) == 1 and pairs[0].conviction == 0.9


def test_join_skips_none_net_r_and_nonpositive_conviction():
    base = "2026-06-01T00:00:00+00:00"
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", None)]  # net_r None
    assert join_predictions_to_outcomes([_dec(base, "BTCUSDT", "long", 100.0, 0.7)], pos) == []
    pos2 = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0)]
    # conviction 0 → 기본 제외
    assert join_predictions_to_outcomes([_dec(base, "BTCUSDT", "long", 100.0, 0.0)], pos2) == []
    # keep 옵션이면 포함
    kept = join_predictions_to_outcomes(
        [_dec(base, "BTCUSDT", "long", 100.0, 0.0)], pos2, drop_nonpositive_conviction=False)
    assert len(kept) == 1


def test_join_cross_timezone():
    # decision KST(+09:00), position UTC(+00:00) — 동일 절대시각이면 ts 차 0
    decs = [_dec("2026-06-01T09:00:00+09:00", "BTCUSDT", "long", 100.0, 0.8)]
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:00+00:00", 1.5)]
    pairs = join_predictions_to_outcomes(decs, pos)
    assert len(pairs) == 1 and pairs[0].dt_sec == 0.0


# ── reliability bins ─────────────────────────────────────────────────────────

def _mp(conv, net_r):
    win = None if net_r == 0 else net_r > 0
    return MatchedPair(conviction=conv, net_r=net_r, win=win, method="exact",
                       symbol="X", direction="LONG", open_ts="", dt_sec=0.0)


def test_reliability_bins_split_and_winrate():
    pairs = [_mp(0.1, -1), _mp(0.2, -1), _mp(0.8, 1), _mp(0.9, 1)]
    bins = reliability_bins(pairs, n_bins=2)
    assert len(bins) == 2
    assert bins[0].win_rate == 0.0 and bins[1].win_rate == 1.0
    assert bins[0].n == 2 and bins[1].n == 2


def test_reliability_bins_empty():
    assert reliability_bins([], n_bins=3) == []


# ── calibrate 종단 ───────────────────────────────────────────────────────────

def test_calibrate_end_to_end_monotonic():
    # 고확신=승, 저확신=패가 되도록 합성 → AUC 1.0, monotonic True
    decs, pos = [], []
    specs = [(0.5, -1.0), (0.55, -1.0), (0.8, 1.0), (0.85, 1.0)]
    for i, (conv, nr) in enumerate(specs):
        ts = f"2026-06-01T00:{i:02d}:00+00:00"
        decs.append(_dec(ts, "BTCUSDT", "long", 100.0 + i, conv))
        pos.append(_Pos("BTCUSDT", "LONG", 100.0 + i, f"2026-06-01T00:{i:02d}:30+00:00", nr))
    r = calibrate(decs, pos, n_bins=2)
    assert r.n_matched == 4
    assert r.match_rate == 1.0
    assert r.auc == 1.0
    # 이진 win 라벨([0,0,1,1])은 동률로 Spearman 상한이 0.894 — AUC 가 이진 변별 골드.
    assert r.spearman_win is not None and r.spearman_win > 0.85
    assert r.spearman_net_r is not None and r.spearman_net_r > 0.85
    assert r.monotonic_winrate is True
    assert r.n_wins == 2 and r.n_losses == 2


def test_calibrate_match_rate_partial_and_notes():
    # position 2 중 1만 매칭되는 decision → match-rate 0.5 + note
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.7)]
    pos = [
        _Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0),
        _Pos("ETHUSDT", "SHORT", 50.0, "2026-06-01T01:00:00+00:00", -1.0),  # 매칭 decision 없음
    ]
    r = calibrate(decs, pos)
    assert r.n_positions == 2 and r.n_matched == 1
    assert r.match_rate == 0.5
    assert any("미매칭" in n for n in r.notes)


def test_calibrate_empty():
    r = calibrate([], [])
    assert r.n_matched == 0 and r.match_rate == 0.0
    assert r.auc is None and r.spearman_net_r is None


# ── EXACT decision_id 조인 (Codex S2 — 기존 join key 활용) ──────────────────────

def test_build_opener_decision_ids():
    trades = [
        {"id": "op1", "decision_id": "d-aaa", "side": "BUY"},
        {"id": "op2", "decision_id": "d-bbb"},
        {"id": "cl1"},                     # decision_id 없음(청산) → 제외
        {"decision_id": "d-ccc"},          # id 없음 → 제외
    ]
    m = build_opener_decision_ids(trades)
    assert m == {"op1": "d-aaa", "op2": "d-bbb"}


def test_exact_join_basic():
    # opener_id → decision_id → conviction (결정론, ts/price 무관)
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 999.0, 0.81, decision_id="d-x")]
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T05:00:00+00:00", 1.4, opener_id="op7")]
    pairs = join_predictions_to_outcomes(decs, pos, opener_decision_ids={"op7": "d-x"})
    assert len(pairs) == 1
    assert pairs[0].method == "exact"
    assert pairs[0].conviction == 0.81 and pairs[0].net_r == 1.4
    # entry_price 가 전혀 안 맞아도(999 vs 100) exact 는 매칭 — id 가 권위
    assert pairs[0].dt_sec == 0.0


def test_exact_takes_priority_and_consumes_decision():
    # 같은 decision_id 가 fuzzy 후보로도 가능하지만 exact 가 소비 → 두 번 안 쓰임
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.7, decision_id="d-1")]
    pos = [
        _Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0, opener_id="opA"),  # exact
        _Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:01:00+00:00", -1.0, opener_id="opB"),  # fuzzy 후보
    ]
    pairs = join_predictions_to_outcomes(decs, pos, opener_decision_ids={"opA": "d-1"})
    assert len(pairs) == 1 and pairs[0].method == "exact" and pairs[0].net_r == 1.0


def test_opener_with_decision_id_never_fuzzy_misattributes():
    # opener 가 decision_id 를 갖지만 그 id 가 decisions 에 없음 → fuzzy 로 '다른' decision 에
    # 오배정하지 말고 미매칭(Codex S2 권위키 우선).
    decs = [_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, 0.7, decision_id="d-OTHER")]
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0, opener_id="opZ")]
    # opZ → d-MISSING(decisions 에 없음). d-OTHER 가 fuzzy 로 들어오면 안 됨.
    pairs = join_predictions_to_outcomes(decs, pos, opener_decision_ids={"opZ": "d-MISSING"})
    assert pairs == []
    # 비교: opener 에 decision_id 가 아예 없으면(레거시) fuzzy 허용
    pos_legacy = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:30+00:00", 1.0, opener_id="opLeg")]
    pairs2 = join_predictions_to_outcomes(decs, pos_legacy, opener_decision_ids={})
    assert len(pairs2) == 1 and pairs2[0].method == "fuzzy"


# ── 인과창 (Codex S1 — 미래 결정 매칭 차단) ────────────────────────────────────

def test_fuzzy_rejects_future_decision():
    # decision 이 체결보다 미래(>grace) → fuzzy 매칭 금지(lookahead 차단)
    pos = [_Pos("BTCUSDT", "LONG", 100.0, "2026-06-01T00:00:00+00:00", 1.0)]
    future = _dec("2026-06-01T00:10:00+00:00", "BTCUSDT", "long", 100.0, 0.7)  # 10분 후
    assert join_predictions_to_outcomes([future], pos) == []
    # grace(2s, clock-skew만) 내 약간 후행은 허용 — 30초後는 이제 거부(실후행=lookahead, audit S1).
    skew = _dec("2026-06-01T00:00:01+00:00", "BTCUSDT", "long", 100.0, 0.7)    # 1초 후(clock skew)
    assert len(join_predictions_to_outcomes([skew], pos)) == 1
    rejected = _dec("2026-06-01T00:00:30+00:00", "BTCUSDT", "long", 100.0, 0.7)  # 30초 後 = 거부
    assert join_predictions_to_outcomes([rejected], pos) == []


# ── breakeven 처리 (Codex S3 — net_r==0 win/loss 제외) ────────────────────────

def test_breakeven_excluded_from_winloss():
    decs, pos = [], []
    specs = [(0.6, -1.0, "opa"), (0.7, 0.0, "opb"), (0.8, 1.0, "opc")]  # 가운데 breakeven
    omap = {}
    for i, (conv, nr, oid) in enumerate(specs):
        did = f"d-{i}"
        decs.append(_dec("2026-06-01T00:00:00+00:00", "BTCUSDT", "long", 100.0, conv, decision_id=did))
        pos.append(_Pos("BTCUSDT", "LONG", 100.0, f"2026-06-01T00:0{i}:00+00:00", nr, opener_id=oid))
        omap[oid] = did
    r = calibrate(decs, pos, opener_decision_ids=omap, n_bins=1)
    assert r.n_matched == 3
    assert r.n_breakeven == 1
    assert r.n_wins == 1 and r.n_losses == 1   # breakeven 은 양쪽 아님
    assert any("breakeven" in n for n in r.notes)
