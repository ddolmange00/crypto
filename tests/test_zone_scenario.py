"""ENTRY_CORE_REBUILD B2 — zone_scenario planner (trade/strategy/scenario/zone_scenario.py).

진입좌표 생산자가 sr_levels(TF-aware strength-graded S/R)를 소비. 핀:
 · enter1/enter2/sl/tp = style TF S/R band 경계(long/short 대칭) · 불변(sl<enter1<tp) · room(B3 duck-type)
 · straddle 가드(현재가 zone 내부=즉발) · born_pct 불변(enter1<mark long) · TF-correct ATR(floor zone TF)
 · min_sl_pct/buffer parity · 좌표 무효/스타일 미상 None · scan-pass enqueue gate OFF=no-op
"""
import types
from collections import defaultdict

import trade.strategy.scenario.zone_scenario as zs
from trade.levels.model import GradedZone, SRLevelMap, StyleSR, TFLevels


def _gz(tf, lo, hi, mark, dens=2):
    """GradedZone 헬퍼 — role 은 build_tf_levels 와 동일(hi<mark→support / lo>mark→resistance / else straddle)."""
    role = "support" if hi < mark else ("resistance" if lo > mark else "straddle")
    return GradedZone(
        tf=tf, center=(lo + hi) / 2.0, lo=float(lo), hi=float(hi), role=role,
        prominence_atr=1.0, touch_count=3, volume_at_level=100.0, family_density=dens,
        age_bars=1, width_atr=0.5, families=("swing",) * max(1, dens), n_levels=dens,
    )


def _srmap(mark, atr_by_tf, zones):
    """zones → SRLevelMap (build_tf_levels 출력 모사: lo<mark→supports / hi>mark→resistances)."""
    g = defaultdict(list)
    for z in zones:
        g[z.tf].append(z)
    by_tf = {}
    for tf, zz in g.items():
        sup = sorted([z for z in zz if z.lo < mark], key=lambda z: z.hi, reverse=True)
        res = sorted([z for z in zz if z.hi > mark], key=lambda z: z.lo)
        by_tf[tf] = TFLevels(tf=tf, atr=float(atr_by_tf.get(tf, 2.0)),
                             supports=tuple(sup), resistances=tuple(res))
    return SRLevelMap(current_price=float(mark), by_tf=by_tf)


def _snap(mark=105.0):
    return types.SimpleNamespace(symbol="BTCUSDT", mark_price=float(mark))


def _patch(monkeypatch, srmap):
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: srmap)
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)  # default 0.25
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)          # default 0.0035


# ── 좌표 산출 (long / short 대칭) ─────────────────────────────────────────────
def test_long_coords(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3),   # nearest support (target)
        _gz("1h", 93, 95, mark, 2),    # deeper support
        _gz("1h", 109, 111, mark, 2),  # resistance (opposite/tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback",
                                 decision_id="d1", trade_style="day")
    assert scn is not None
    assert scn.enter1 == 100.0            # target.hi
    assert scn.enter2 == 95.0             # deeper support.hi
    assert scn.structural_sl == 93.0 - 0.5  # invalidation − 0.25×ATR (프로: 노이즈 버퍼만)
    assert scn.tp == 109.0                # resistance.lo
    assert scn.tp2 == 109.0 + 0.5 * (109.0 - 100.0)   # W2-S7(H-7): tp2 = tp + 0.5×(tp − enter1) = 113.5
    assert scn.density == 3               # target.family_density(명시 매핑)
    assert scn.structural_sl < scn.enter2 < scn.enter1 < scn.tp <= scn.tp2
    assert isinstance(scn.room_fav_r, float) and scn.room_fav_r > 0


def test_short_coords(monkeypatch):
    mark = 95.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 102, mark, 3),   # nearest resistance (target)
        _gz("1h", 105, 107, mark, 2),   # deeper resistance
        _gz("1h", 90, 92, mark, 2),     # support (opposite/tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "short", "Breakdown", trade_style="day")
    assert scn.enter1 == 100.0           # target.lo
    assert scn.enter2 == 105.0           # deeper resistance.lo
    assert scn.structural_sl == 107.0 + 0.5  # 0.25×ATR
    assert scn.tp == 92.0                # support.hi
    assert scn.tp2 == 92.0 - 0.5 * (100.0 - 92.0)   # W2-S7(H-7) 미러: tp2 = tp − 0.5×(enter1 − tp) = 88.0
    assert scn.tp2 < scn.tp < scn.enter1 < scn.enter2 < scn.structural_sl


def test_s2_enqueue_rr_gate_rejects_low_rr(monkeypatch):
    """S2(2026-06-15): RR<SEQ_RR_ABS_MIN(1.0) -EV 셋업은 enqueue 거부(None). **단일-leg**(deeper 없음)로
    leg2 blended 교란 배제 — 저항(tp)이 enter1 대비 너무 가까워 보상<리스크. S1 squeeze 와 별개(gap 충분)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3),    # target support → enter1=100 (단일-leg: deeper support 없음 → SL=97.5)
        _gz("1h", 101, 103, mark, 2),   # resistance → tp=101, RR=(101-100)/(100-97.5)=0.4 <1
    ])
    _patch(monkeypatch, sm)
    # gap(101-100=1) > squeeze_tol → S1 통과. 단일-leg RR 0.4<1 → S2 거부.
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_s2_enqueue_rr_gate_blended_for_2leg(monkeypatch):
    """RC2(2026-06-29): 2-leg 은 leg1→deep-SL RR 이 계획 RR 과소평가 → **blended-avg(0.6/0.4) RR** 로 평가
    (P2 blended_avg_rr_gate 정합). leg1 RR<1 이라도 leg2 가 평단 개선해 blended≥1 이면 enqueue 통과."""
    mark = 105.0
    # target[98,100] enter1=100, deeper[93,95] enter2=95 → SL=92.5, resistance[106,108] tp=106.
    # leg1 RR=(106-100)/(100-92.5)=0.80<1(구 거부) / blended avg=0.6·100+0.4·95=98 → RR=(106-98)/(98-92.5)=1.45≥1 통과.
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 106, 108, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn is not None and scn.enter2 == 95.0      # 2-leg blended RR 1.45 → 통과
    # 대조: 2-leg 라도 blended 까지 -EV(tp 초근접)면 여전히 거부. resistance[100.6,102] → tp=100.6,
    # blended RR=(100.6-98)/(98-92.5)=0.47<1 → None (selectivity 보존, RC2 는 측정교정이지 완화 아님).
    sm2 = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 100.6, 102, mark, 2),
    ])
    _patch(monkeypatch, sm2)
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_p_win_injected_skips_engine_health_read(monkeypatch):
    """P4 Slice-2 S1(2026-07-07): p_win 주입 시 resolve_entry_p_win(engine_health 디스크 read) 미호출
    — 백테 결정론 seam. 주입값이 EV 판정에 실사용됨을 rr=0.4 기하로 확인(p 0.9→통과 / 0.5→rr_poor)."""
    import trade.entry.win_prior as wp

    def _must_not_call(*a, **k):
        raise AssertionError("resolve_entry_p_win must not be called when p_win is injected")

    monkeypatch.setattr(wp, "resolve_entry_p_win", _must_not_call)
    mark = 100.5
    # 단일-leg: target[98,100] enter1=100, res[101.2,102](lo>mark → 유효 opposite) → tp=101.2,
    # SL=98−0.25×2=97.5 → RR=(101.2−100)/(100−97.5)=0.48 ∈ (breakeven(0.9)=0.111, breakeven(0.5)=1.0).
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 101.2, 102, mark, 2),
    ])
    _patch(monkeypatch, sm)
    # p_win=0.9 → breakeven RR≈0.111 < 0.48 → +EV 통과(scenario 생성, health 미read).
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day", p_win=0.9)
    assert scn is not None and scn.enter1 == 100.0
    # p_win=0.5 → breakeven RR=1.0 > 0.48 → -EV rr_poor 거부(주입값이 판정을 실제로 좌우).
    blk = []
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day",
                                  p_win=0.5, block_reason=blk) is None
    assert blk[-1] == "rr_poor"


def test_p_win_default_none_uses_live_resolver(monkeypatch):
    """S1 회귀(a): p_win 미주입(None=기본) 시 현행 resolve_entry_p_win 경로 그대로(라이브 byte-identical)."""
    import trade.entry.win_prior as wp
    calls = []
    monkeypatch.setattr(wp, "resolve_entry_p_win",
                        lambda eng, style, st="": calls.append((eng, style, st)) or 0.55)
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [   # test_long_coords 기하(RR 게이트 통과)
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback", trade_style="day")
    assert scn is not None
    assert calls == [("TrendPullback", "day", "")]   # MR(st="") = engine 기반 유지(byte-identical, 1회 호출)


def test_s2_enqueue_room_gate_rejects_insufficient(monkeypatch):
    """S2: room 산출됐는데 부족(room_sufficient=False)이면 RR≥1 이어도 enqueue 거부(None)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [   # test_long_coords geometry = RR 1.2(RR 게이트 통과)
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    import trade.observe.analysis.entry_quality as eq
    monkeypatch.setattr(eq, "compute_expected_net_r",   # **kw: fee_rate kwarg(SSOT 전달) 수용
                        lambda e, sl, side, ssr, **kw: {"room_fav_r": 0.1, "room_sufficient": False})
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None  # room 게이트 거부


def test_no_deeper_zone_still_scale_in_enter2(monkeypatch):
    """깊은 zone 없어도 single 강등 금지 — enter2 fraction 합성 + scale_in."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn is not None
    assert scn.structural_sl == 98.0 - 0.5
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1


# ── B2 신규 가드: straddle / born_pct / TF-correct ATR ───────────────────────
def test_straddle_nearest_skipped_uses_deeper_band(monkeypatch):
    """RC1(2026-06-29): nearest band 가 straddle(mark 관통)이면 *전체 setup 을 reject 하지 않고*
    그 다음 비-straddle 밴드(price 아래 support / 위 resistance)를 target 으로 쓴다.

    구: select_style_sr 가 max-hi support([104,106] straddle)를 뽑아 D1/born_pct 로 None →
    유효 deeper support([98,100]) 진입까지 폐기(scalp 100% squeeze-reject 의 동족 결함).
    신: straddle 제외 → target=[98,100], enter1=100<mark=105 = 정상 되돌아옴 진입('즉발 추격'의 반대)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 104, 106, mark, 2),   # straddle (mark 내부) — 구 로직이 nearest 로 뽑던 band(제외 대상)
        _gz("1h", 98, 100, mark, 3),    # 실제 되돌아옴 target(hi=100<mark)
        _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn is not None and scn.enter1 == 100.0 and scn.enter1 < mark  # straddle skip→deeper support
    # short 미러: 저항측 straddle([94,96]) 제외 → target=[100,102](lo=100>mark=95)
    sm2 = _srmap(95.0, {"1h": 2.0}, [
        _gz("1h", 94, 96, 95.0, 2), _gz("1h", 100, 102, 95.0, 2), _gz("1h", 88, 90, 95.0, 2),
    ])
    _patch(monkeypatch, sm2)
    scn2 = zs.build_zone_scenario(_snap(95.0), "short", "X", trade_style="day")
    assert scn2 is not None and scn2.enter1 == 100.0 and scn2.enter1 > 95.0


def test_straddle_only_support_still_rejected(monkeypatch):
    """비-straddle 밴드가 *없으면*(straddle 만 존재) 여전히 None — 되돌아옴 target 부재."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 104, 106, mark, 2),   # straddle only (price 아래 support 없음)
        _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_same_object_straddle_rejected(monkeypatch):
    """nearest_support is nearest_resistance(동일 straddle band) → None."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 104, 106, mark, 2)])  # 유일 band = straddle
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_born_pct_enter1_above_mark_rejected(monkeypatch):
    """born_pct 불변: long enter1>=mark(끝물 즉발)면 None. select_style_sr 가 비정상 좌표를 줘도 가드.

    (실 경로에선 clean support.hi<mark 라 straddle 가드가 1차 — 본 테스트는 born_pct 가드 자체를 핀)."""
    mark = 100.0
    # role='support' 인데 hi>=mark 인 비정상 zone 을 select_style_sr 가 반환하도록 직접 주입
    bad_sup = GradedZone(tf="1h", center=101, lo=99, hi=102, role="support",
                         prominence_atr=1.0, touch_count=1, volume_at_level=1.0,
                         family_density=2, age_bars=1, width_atr=0.1, families=("swing",), n_levels=2)
    res = _gz("1h", 109, 111, mark, 2)
    sm = _srmap(mark, {"1h": 2.0}, [res])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    monkeypatch.setattr(zs, "select_style_sr",
                        lambda srmap, tfs, m: StyleSR(tfs=("1h",), nearest_support=bad_sup,
                                                      nearest_resistance=res))
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_atr_uses_floor_zone_tf(monkeypatch):
    """buffer 는 floor zone 의 *소속 TF* ATR 사용(target TF 아님) — 단일 15m-ATR 폐기 검증."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0, "15m": 4.0}, [
        _gz("1h", 98, 100, mark, 3),    # target (1h, atr 2.0)
        _gz("15m", 93, 95, mark, 2),    # deeper (15m, atr 4.0) → floor zone
        _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn.enter2 == 95.0
    # buf = 0.25 × ATR(15m=4.0) = 1.0 → SL = 93 − 1.0 = 92.0
    assert scn.structural_sl == 92.0
    assert scn.atr == 4.0               # floor zone TF ATR


def test_density_maps_family_density(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 4), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn.density == 4             # target.family_density (silent 0 아님)


# ── min SL 거리 가드 (parity 보존) ──────────────────────────────────────────
def test_enter2_glued_to_sl_resynthesizes_not_single(monkeypatch):
    """깊은 leg 가 SL glue 붙어도 single 강등 금지 — fraction 재합성으로 enter2 유지."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 0.01}, [
        _gz("1h", 98, 100, mark, 3),
        _gz("1h", 94.0, 94.1, mark, 2),   # 얇은 깊은 band + 작은 ATR
        _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn is not None
    assert scn.enter1 == 100.0
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert abs(float(scn.enter2) - float(scn.structural_sl)) >= 0.35 * 0.99  # glue floor 이상


def test_b_sw_swing_enter2_kept_when_above_base_glue_floor(monkeypatch):
    """B-SW residual: enter2−sl 이 base floor 는 넘고 style(swing) floor 미만이어도 2-leg 유지.

    구 버그: enter2 glue 에 scenario_min_sl_distance(style) 적용 → swing 1.35× 로
    정상 평단 leg 가 single 로 drop. glue 는 base noise only.
    """
    mark = 105.0
    # swing sr_tfs=4h — enter1=100, enter2=94.0, SL=93.62−0.0025=93.6175
    # enter2−sl = 0.3825 ∈ (0.35 base, 0.4725 swing style) → 구=drop · 신=keep
    sm = _srmap(mark, {"4h": 0.01}, [
        _gz("4h", 98, 100, mark, 3),
        _gz("4h", 93.62, 94.0, mark, 2),
        _gz("4h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(
        _snap(mark), "long", "TrendPullback", trade_style="swing",
    )
    assert scn is not None
    assert scn.enter1 == 100.0
    assert scn.enter2 == 94.0
    assert scn.leg_policy == "scale_in"
    gap = abs(float(scn.enter2) - float(scn.structural_sl))
    assert gap > 0.35
    assert gap < 0.4725  # style floor 미만 구간 핀(구 버그면 enter2 is None)


def test_enter1_glued_to_sl_rejects(monkeypatch):
    """enter1 이 SL 에 sub-floor 로 붙은 저품질 zone 은 reject(None)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 0.01}, [
        _gz("1h", 99.95, 100.0, mark, 3), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_short_enter2_glued_resynthesizes_not_single(monkeypatch):
    mark = 95.0
    sm = _srmap(mark, {"1h": 0.01}, [
        _gz("1h", 100, 102, mark, 3),
        _gz("1h", 105.0, 105.1, mark, 2),
        _gz("1h", 90, 92, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "short", "Breakdown", trade_style="day")
    assert scn is not None
    assert scn.enter1 == 100.0
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.enter1 < scn.enter2 < scn.structural_sl


# ── None 케이스 (좌표 무효 / 스타일 미상 / no-opposite / bad side) ──────────────
def test_none_when_no_opposite_zone(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 98, 100, mark, 3)])  # 저항 없음
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day") is None


def test_none_on_bad_side_or_no_srmap(monkeypatch):
    sm = _srmap(105.0, {"1h": 2.0}, [_gz("1h", 98, 100, 105.0, 3), _gz("1h", 109, 111, 105.0, 2)])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(), "neutral", "X", trade_style="day") is None
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: None)
    assert zs.build_zone_scenario(_snap(), "long", "X", trade_style="day") is None


def test_invalid_trade_style_returns_none(monkeypatch):
    """normalize_style 미상(예 'foo') → None(ValueError 가 maybe_enqueue 까지 안 샘, fail-soft)."""
    sm = _srmap(105.0, {"1h": 2.0}, [_gz("1h", 98, 100, 105.0, 3), _gz("1h", 109, 111, 105.0, 2)])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(), "long", "X", trade_style="foo") is None
    assert zs.build_zone_scenario(_snap(), "long", "X", trade_style="") is None


def test_empty_engine_rejected(monkeypatch):
    sm = _srmap(105.0, {"1h": 2.0}, [_gz("1h", 98, 100, 105.0, 3), _gz("1h", 109, 111, 105.0, 2)])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(_snap(), "long", "", trade_style="day") is None
    assert zs.build_zone_scenario(_snap(), "long", "   ", trade_style="day") is None
    assert zs.build_zone_scenario(_snap(), "long", "TrendPullback", trade_style="day") is not None


def test_no_mark_price_returns_none(monkeypatch):
    sm = _srmap(105.0, {"1h": 2.0}, [_gz("1h", 98, 100, 105.0, 3), _gz("1h", 109, 111, 105.0, 2)])
    _patch(monkeypatch, sm)
    assert zs.build_zone_scenario(types.SimpleNamespace(symbol="X", mark_price=0.0),
                                  "long", "X", trade_style="day") is None


# ── room (compute_expected_net_r duck-type 재사용) ──────────────────────────
def test_room_uses_ssr_duck_type(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    # room_fav_r = (tp 109 − enter1 100)/(enter1 100 − sl 92.5) = 9/7.5 = 1.2
    assert scn is not None
    assert scn.room_fav_r is not None and abs(scn.room_fav_r - 1.2) < 0.01


# ── carry 전파 (하류 계약 보존) ──────────────────────────────────────────────
def test_carry_fields_propagated(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    carry = {"conviction": 0.67, "n_bases": 2, "analysis_score": 80,
             "regime_verdict": "block", "regime_block_reasons": ["up_chop"],
             "btc_thesis_aligned": False, "elig_verdict": "suppress",
             "elig_engine_net_r": -0.3, "elig_strength": 0.5}
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback", trade_style="day", carry=carry)
    assert scn.conviction == 0.67 and scn.n_bases == 2 and scn.analysis_score == 80
    assert scn.regime_verdict == "block" and scn.regime_block_reasons == ["up_chop"]
    assert scn.btc_thesis_aligned is False
    assert scn.elig_verdict == "suppress" and scn.elig_engine_net_r == -0.3


def test_carry_none_defaults(monkeypatch):
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "X", trade_style="day")
    assert scn.conviction == 0.0 and scn.regime_verdict == "" and scn.analysis_score == 55
    assert scn.btc_thesis_aligned is None and scn.elig_verdict == ""


def test_consensus_size_mult_carry_3hop(monkeypatch):
    """W2-S9 S2: 레버 #2 consensus_size_mult 운반 사슬 3-hop 관통 pin — 비중립 1.37 이 fire TradeSignal
    까지 보존. 어느 hop(zone_scenario.py:424 키 · fire.py:167 키)이 rename/오타로 회귀하면 중립 1.0 으로
    조용히 죽는데 스위트는 green 이던 침묵 실패 지점을 덮는다. 실 큐 직렬화 경로(as_dict) 관통."""
    from trade.strategy.scenario.fire import build_scenario_signal
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    # hop 1→2: scan carry(engine_profile.py:1451) → ZoneScenario.consensus_size_mult(zone_scenario.py:424)
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback", trade_style="day",
                                 carry={"consensus_size_mult": 1.37})
    assert scn is not None and scn.consensus_size_mult == 1.37
    # hop 3: 큐 직렬화(as_dict — records.append 실경로)
    rec = scn.as_dict()
    assert rec["consensus_size_mult"] == 1.37
    # hop 4: fire signal(fire.py:167 _safe_mult)
    sig = build_scenario_signal(rec, "leg1", mark=100.0)   # sl<100<tp 좌표 통과
    assert sig is not None and sig.consensus_size_mult == 1.37
    # 회귀(키 유실) 시 소비 seam 이 중립 1.0 으로 fail-soft(_safe_mult) — 침묵 신경중화 관측 근거.
    rec.pop("consensus_size_mult")
    sig_missing = build_scenario_signal(rec, "leg1", mark=100.0)
    assert sig_missing is not None and sig_missing.consensus_size_mult == 1.0


def test_carry_end_to_end_into_thesis(monkeypatch):
    """carry(regime_verdict) 전파 보존. [방향 재설계 site3] regime 은 더 이상 veto 안 함 — fresh recompute
    block 이어도 regime_verdict_fire 만 journal 기록(소프트), is_valid=True(발화)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    import trade.entry.thesis_builder as tb
    from trade.entry.thesis_builder import build_thesis
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback", trade_style="day",
                                 carry={"regime_verdict": "block"})
    rec = scn.as_dict()
    assert rec["regime_verdict"] == "block"          # carry 전파 보존
    th0, r0 = build_thesis(rec, "leg1", mark=100.0)   # stale carry 단독 → veto 안 함(원래도)
    assert th0.is_valid and "regime_block" not in r0
    # fresh recompute block 이어도 regime veto 폐기(site3) → 발화, regime_verdict_fire 는 journal 기록
    monkeypatch.setattr(tb, "_recompute_momentum_verdict",
                        lambda snap: {"momentum_verdict": "block", "block_reasons": ["up_chop"]})
    th, reasons = build_thesis(rec, "leg1", mark=100.0, snapshot=types.SimpleNamespace())
    assert th.is_valid and "regime_block" not in reasons   # 방향 veto 폐기
    assert th.regime_verdict_fire == "block"               # journal 보존(소프트)


# [B5 제거] test_maybe_enqueue_off_noop — zone-entry/trading-style OFF 계약
# 폐기(zone-entry 단일 = is_scenario_entry_enabled 항상 True → enqueue 항상 시도). OFF no-op 상태 없음.


# ── B3a: refresh_fire_coords (fire-시점 stale-TP/free-fall 검증, Codex 교정판) ─────
def _rec(side="long", sl=92.5, tp=109.0, enter1=100.0, style="day"):
    return {"side": side, "structural_sl": sl, "tp": tp, "enter1": enter1, "trade_style": style}


def test_refresh_survive_price_inside_support_band(monkeypatch):
    """⭐Codex S2 회귀 핀: fire 시점 가격이 진입 support 밴드 *안*(straddle)이어도 SURVIVE.
    (원버그: role!='support' 로 정상 fire 를 거의 다 오차단했음)."""
    mark = 99.0  # support [98,100] 안 → straddle 로 재분류되지만 정상 fire
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 98, 100, mark, 3), _gz("1h", 109, 111, mark, 2)])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    assert zs.refresh_fire_coords(_rec(tp=109.0), mark, _snap(mark)) == (None, None)


def test_refresh_long_free_fall_no_support(monkeypatch):
    """long free-fall: 진입측 지지 전무(nearest_support None) → no_support skip."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 109, 111, mark, 2)])  # 저항만, 지지 lo<mark 없음
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    assert zs.refresh_fire_coords(_rec(), mark, _snap(mark)) == (None, "no_support")


def test_refresh_long_no_false_skip_price_in_lower_band(monkeypatch):
    """⭐P2.5 회귀핀(2026-06-15): fire 시점 가격이 진입 지지밴드 *하반부*(mark<center)면 P0b center-routing
    이 그 밴드를 resistance 로만 라우팅 → 구 select_style_sr.nearest_support=None=false 'no_support' skip.
    fix: 전 zone pool 의 lo<=m 로 free-fall 판정 → lo<mark 인 구조가 있으니 free-fall 아님 → SURVIVE."""
    mark = 98.5  # 밴드 [98,100] 하반부 (center 99 > 98.5)
    band = _gz("1h", 98, 100, mark)  # center=99>mark → production 은 resistances 로만 라우팅
    sm = SRLevelMap(current_price=mark, by_tf={"1h": TFLevels(
        tf="1h", atr=2.0, supports=(), resistances=(band,))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    # supports 비어도 lo=98<=98.5 인 zone 이 있어 free-fall 아님 → frozen 진행
    assert zs.refresh_fire_coords(_rec(tp=109.0), mark, _snap(mark)) == (None, None)


def test_refresh_long_tp_room_blocked(monkeypatch):
    """stale 낙관 TP: 안쪽 새 저항 — 재앵커 RR 이 deep −EV 면 frozen 유지(OWNER B3 2026-07-15).

    구거동: updates tp=102. 신거동: RR 0.27 deep −EV → reanchor 거부(fire_block 루프 방지).
    """
    mark = 100.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 97, 99, mark, 3),    # 지지(nearest_support 존재 — free-fall 아님)
        _gz("1h", 102, 103, mark, 2),  # 새 저항(room 안: 100<102<109)
        _gz("1h", 109, 111, mark, 2),  # 원 frozen_tp 근방
    ])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    _u, _r = zs.refresh_fire_coords(_rec(tp=109.0), mark, _snap(mark))
    # OWNER B3: 재앵커가 도면을 죽이면 rejected 플래그(frozen TP 유지 힌트)
    assert _r is None and _u is not None and _u.get("reanchor_rejected") is True
    assert _u.get("rejected_tp") == 102.0


def test_refresh_long_tp_blocked_through_straddle(monkeypatch):
    """straddle 안에서도 안쪽 저항 검출 — deep −EV 재앵커는 rejected 플래그."""
    mark = 99.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3),   # 진입 straddle(resistance 후보에도 들어감, lo98<99)
        _gz("1h", 102, 103, mark, 2),  # 새 저항(현재가 위, room 안: 99<102<109)
        _gz("1h", 109, 111, mark, 2),
    ])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    _u, _r = zs.refresh_fire_coords(_rec(tp=109.0), mark, _snap(mark))
    assert _r is None and _u is not None and _u.get("reanchor_rejected") is True


def test_refresh_long_tp_reanchor_when_rr_ok(monkeypatch):
    """재앵커 후에도 RR 이 살면 updates 적용(건강한 재앵커 보존)."""
    mark = 100.0
    # tight SL → small risk so tp=105 still RR>1
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 97, 99, mark, 3),
        _gz("1h", 105, 106, mark, 2),  # reanchor target
        _gz("1h", 120, 122, mark, 2),
    ])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    _u, _r = zs.refresh_fire_coords(_rec(sl=98.0, tp=120.0), mark, _snap(mark))
    assert _r is None and _u is not None and _u["tp"] == 105.0


def test_refresh_empty_by_tf_frozen_proceed(monkeypatch):
    """build_sr_map 가 빈 SRLevelMap(by_tf={}) 반환(캔들부족)=검증불가 → frozen 진행."""
    from trade.levels.model import SRLevelMap
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: SRLevelMap(current_price=105.0, by_tf={}))
    assert zs.refresh_fire_coords(_rec(), 105.0, _snap()) == (None, None)


def test_refresh_long_survive_resistance_at_tp(monkeypatch):
    """반대구조가 frozen_tp 이상(room 막힘 아님) → survive."""
    mark = 100.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 97, 99, mark, 3), _gz("1h", 109, 111, mark, 2)])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    # nearest_resistance.lo=109, frozen_tp=109 → 100<109<109 거짓 → survive
    assert zs.refresh_fire_coords(_rec(tp=109.0), mark, _snap(mark)) == (None, None)


def test_refresh_short_survive(monkeypatch):
    """short 생존: nearest_resistance 존재 + frozen_tp 안쪽 새 지지 없음 → survive."""
    mark = 100.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 100, 102, mark, 3), _gz("1h", 90, 92, mark, 2)])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    # nearest_support.hi=92, frozen_tp=92 → 92<92<100 거짓 → survive
    assert zs.refresh_fire_coords(_rec(side="short", sl=104.0, tp=92.0), mark, _snap(mark)) == (None, None)


def test_refresh_short_free_fall_no_resistance(monkeypatch):
    """short free-fall: 진입측 저항 전무(nearest_resistance None) → no_resistance skip."""
    mark = 95.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 88, 90, mark, 2)])  # 지지만, 저항 hi>mark 없음
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    assert zs.refresh_fire_coords(_rec(side="short", sl=104.0, tp=92.0), mark, _snap(mark)) \
        == (None, "no_resistance")


def test_refresh_short_tp_room_blocked(monkeypatch):
    """short stale TP: 안쪽 새 지지 — deep −EV 재앵커면 frozen 유지(OWNER B3)."""
    mark = 100.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 101, 103, mark, 3),  # 저항(nearest_resistance 존재)
        _gz("1h", 97, 98, mark, 2),    # 새 지지(room 안: 92<98<100)
        _gz("1h", 90, 92, mark, 2),
    ])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    _u, _r = zs.refresh_fire_coords(_rec(side="short", sl=104.0, tp=92.0), mark, _snap(mark))
    assert _r is None and _u is not None and _u.get("reanchor_rejected") is True
    assert _u.get("rejected_tp") == 98.0


def test_refresh_srmap_none_frozen_proceed(monkeypatch):
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: None)
    assert zs.refresh_fire_coords(_rec(), 105.0, _snap()) == (None, None)


def test_refresh_bad_style_frozen_proceed(monkeypatch):
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: None)
    assert zs.refresh_fire_coords(_rec(style="foo"), 105.0, _snap()) == (None, None)


def test_refresh_exception_fail_soft(monkeypatch):
    def _boom(s, tfs=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(zs, "build_sr_map", _boom)
    assert zs.refresh_fire_coords(_rec(), 105.0, _snap()) == (None, None)


def test_refresh_bad_side_frozen_proceed():
    assert zs.refresh_fire_coords(_rec(side="neutral"), 105.0, _snap()) == (None, None)


def test_refresh_does_not_mutate_rec(monkeypatch):
    mark = 99.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 98, 100, mark, 3), _gz("1h", 109, 111, mark, 2)])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    rec = _rec()
    import copy
    before = copy.deepcopy(rec)
    zs.refresh_fire_coords(rec, mark, _snap(mark))
    assert rec == before


# ── tp 앵커 = enter1 위 최근접 구조 (panel 2026-06-16, fire tp_room 정합) ──────────
def test_long_tp_anchors_to_nearest_structure_above_enter1(monkeypatch):
    """⭐panel 2026-06-16: tp = enter1 위 *최근접* all_zones 구조(supports+resistances, fire overhead 동일
    기준). P0b center-routing 으로 enter1~mark 사이 zone 이 supports 로 라우팅돼 nearest_resistance(opposite)
    에서 누락돼도 tp 는 그 최근접 zone 을 집는다 — 구 tp=opposite.lo(먼 저항)는 fire 때 그 중간구조가
    overhead 로 재출현해 tp_room_blocked churn(3129건) 유발. enter1 기준 통일로 enqueue tp ≡ fire overhead."""
    mark = 105.0
    target = _gz("1h", 99, 100, mark, 3)          # nearest_support → enter1=100
    inter = _gz("1h", 102, 103, mark, 2)          # lo=102>enter1, hi<mark → supports 라우팅(opposite 누락)
    far_res = _gz("1h", 109, 111, mark, 2)        # nearest_resistance(opposite) — 구 tp 소스
    sm = SRLevelMap(current_price=mark, by_tf={"1h": TFLevels(
        tf="1h", atr=2.0, supports=(target, inter), resistances=(far_res,))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    monkeypatch.setattr(zs, "select_style_sr",
                        lambda srmap, tfs, m: StyleSR(tfs=("1h",), nearest_support=target,
                                                      nearest_resistance=far_res))
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    # B2 day SL 폭↑ → 가까운 TP(102) 기하 RR 이 prior0.5 에서 rr_poor 가능 → p_win 주입으로 기하만 검증
    scn = zs.build_zone_scenario(
        _snap(mark), "long", "TrendPullback", trade_style="day", p_win=0.9,
    )
    assert scn is not None
    assert scn.enter1 == 100.0
    assert scn.tp == 102.0          # inter.lo (구코드면 far_res.lo=109.0) — fire overhead 와 정합
    assert scn.structural_sl < scn.enter1 < scn.tp


def test_short_tp_anchors_to_nearest_structure_below_enter1(monkeypatch):
    """미러: short tp = enter1 아래 최근접 all_zones 구조(구 opposite.hi 먼 지지 아님)."""
    mark = 95.0
    target = _gz("1h", 100, 101, mark, 3)         # nearest_resistance → enter1=100
    inter = _gz("1h", 97, 98, mark, 2)            # hi=98<enter1=100, lo>mark → resistances 라우팅
    far_sup = _gz("1h", 89, 91, mark, 2)          # nearest_support(opposite) — 구 tp 소스
    sm = SRLevelMap(current_price=mark, by_tf={"1h": TFLevels(
        tf="1h", atr=2.0, supports=(far_sup,), resistances=(target, inter))})
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    monkeypatch.setattr(zs, "select_style_sr",
                        lambda srmap, tfs, m: StyleSR(tfs=("1h",), nearest_support=far_sup,
                                                      nearest_resistance=target))
    monkeypatch.delenv("CRYPTO_SCENARIO_SL_BUFFER_ATR", raising=False)
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    scn = zs.build_zone_scenario(
        _snap(mark), "short", "Breakdown", trade_style="day", p_win=0.9,
    )
    assert scn is not None
    assert scn.enter1 == 100.0
    assert scn.tp == 98.0           # inter.hi (구코드면 far_sup.hi=91.0)
    assert scn.tp < scn.enter1 < scn.structural_sl


# ── refresh_fire_coords: tp_room 기준 = enter1, free-fall = m (panel 2026-06-16) ──
def test_refresh_long_tp_room_uses_enter1_not_mark(monkeypatch):
    """⭐panel 2026-06-16: tp_room 기준=enter1(frozen 계획 진입가) 이지 live m 아님. fire 는 m<=enter1 라
    m 기준이면 enter1~m 사이 *진입측* 구조(cheaper 진입, tp 장애물 아님)를 오집계해 정상 fire 를 과차단.
    enter1 기준은 그 구조를 무시(통과) — 진짜 staleness(enter1 위 새 구조)만 잡는다."""
    enter1 = 100.0
    mark = 98.0  # 가격이 enter1 아래로 overshoot (fire 트리거 m<=enter1)
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 95, 97, mark, 3),       # 진입측 지지(lo<=m → free-fall 아님)
        _gz("1h", 99, 99.5, mark, 2),     # enter1~m 사이 구조(lo=99 ∈ (98,100)) — m 기준이면 차단됨
        _gz("1h", 109, 111, mark, 2),     # frozen_tp 근방 저항
    ])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    # enter1=100 기준 overhead={109} (99<=100 제외) → min 109<109 거짓 → survive (구 m 기준이면 tp_room_blocked)
    assert zs.refresh_fire_coords(_rec(tp=109.0, enter1=100.0), mark, _snap(mark)) == (None, None)


def test_refresh_enter1_corrupt_frozen_proceed(monkeypatch):
    """S2(panel 2026-06-16): 손상 enter1(None/0/str/음수) → 예외 없이 frozen 진행(fail-soft, broad except 비의존)."""
    mark = 100.0
    sm = _srmap(mark, {"1h": 2.0}, [_gz("1h", 97, 99, mark, 3), _gz("1h", 109, 111, mark, 2)])
    monkeypatch.setattr(zs, "build_sr_map", lambda s, tfs=None: sm)
    for bad in (None, 0, "x", -5):
        rec = _rec(tp=109.0)
        rec["enter1"] = bad
        assert zs.refresh_fire_coords(rec, mark, _snap(mark)) == (None, None)


# ── step4 S1: #4 Resistance Breakout Retest Long (라우팅 + tight SL) ──────────────
def test_breakout_retest_long_tight_sl(monkeypatch):
    """⭐S1 #4: BREAKOUT 엔진 long → breakout-retest = MR 기하 + **tight SL** + scale_in enter2."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 103, mark, 3),   # former resistance(돌파됨) → nearest_support(=retest level)
        _gz("1h", 95, 97, mark, 2),     # 더 깊은 지지 (MR 이면 SL 여기, breakout-retest 는 무시)
        _gz("1h", 108, 110, mark, 2),   # 다음 상위 저항 (tp)
    ])
    _patch(monkeypatch, sm)
    # EV Stage-2 p_win 차등과 무관한 breakout-retest 기하 검증 — prior 0.5 로 구 breakeven(1.0) 고정.
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.5")
    scn = zs.build_zone_scenario(_snap(mark), "long", "DonchianVolumeBreakout", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == "breakout_retest_long"
    assert scn.enter1 == 103.0                # target.hi (retest level)
    assert scn.structural_sl == 100.0 - 0.5   # tight noise buffer
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1
    assert scn.tp == 108.0                    # overhead
    assert scn.structural_sl < scn.enter1 < scn.tp


def test_enqueue_ev_gate_uses_setup_p_win(monkeypatch):
    """EV Stage-2 P2 + graded(2026-07-15): enqueue rr_poor 컷이 셋업별 p_win 을 소비하되 **deep(EV<−0.20
    floor)만 hard 차단**. 동일 rr≈1.43 기하에서 — prior 0.30(EV≈−0.27 deep)→차단(None) ·
    prior 0.40(EV≈−0.03 얕은)→통과(seq 서 soft open) · prior 0.5(EV≈+0.22)→통과. graded 전환으로
    구 "EV<0 이진 차단"이 얕은 −EV 를 열어준다(p_win 차등은 deep 경계에서만 판정을 바꿈).
    ⚠️ default prior 임시 baseline(0.505 un-gate) → 차단 공식 검증엔 **문헌값/deep prior 명시**."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 103, mark, 3),
        _gz("1h", 95, 97, mark, 2),
        _gz("1h", 108, 110, mark, 2),
    ])
    _patch(monkeypatch, sm)
    # scale_in 평단 RR↑ 이므로 deep 차단 prior 를 더 낮게(0.15). 구 single enter1 RR≈1.43·p=0.30
    # 기준은 2-leg 이후 무효 → 블렌디드 평단 기준 deep floor 검증.
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.15")
    blocked = zs.build_zone_scenario(_snap(mark), "long", "DonchianVolumeBreakout", trade_style="day")
    assert blocked is None
    # 중간 prior 0.40 → graded 통과(deep 아님)
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.40")
    shallow = zs.build_zone_scenario(_snap(mark), "long", "DonchianVolumeBreakout", trade_style="day")
    assert shallow is not None
    assert shallow.leg_policy == "scale_in" and shallow.enter2 is not None
    # prior 0.5 → 통과
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.5")
    passed = zs.build_zone_scenario(_snap(mark), "long", "DonchianVolumeBreakout", trade_style="day")
    assert passed is not None


def test_momentum_short_routes_to_mr(monkeypatch):
    """momentum-impulse short(MomentumBurst)는 구조-breakdown 아님 → MR deep 폴백(tight 아님). scenario_type=''."""
    mark = 95.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 102, mark, 3),   # nearest resistance (target for short)
        _gz("1h", 105, 107, mark, 2),   # deeper resistance (MR leg2)
        _gz("1h", 90, 92, mark, 2),     # support (tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "short", "MomentumBurst", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == ""            # MR 폴백(momentum=구조 breakdown 아님)
    assert scn.enter2 == 105.0                # deep MR leg (tight 아님)


def test_mr_scenario_type_default_empty(monkeypatch):
    """MR 엔진 → scenario_type='' (byte-identical 라벨, 행동 동일)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3), _gz("1h", 93, 95, mark, 2), _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "TrendPullback", trade_style="day")
    assert scn is not None and scn.scenario_type == ""


def test_route_scenario_type():
    """라우터: 구조-레벨 breakout 엔진+long→breakout-retest, 그 외→MR(""). 미등록→MR(0-A fail-safe)."""
    assert zs._route_scenario_type("DonchianVolumeBreakout", "long") == "breakout_retest_long"
    assert zs._route_scenario_type("BullFlag", "long") == "breakout_retest_long"   # 차트패턴 돌파
    assert zs._route_scenario_type("MomentumBurst", "long") == ""             # BREAKOUT thesis 지만 momentum-impulse=제외(Codex S2)
    assert zs._route_scenario_type("Scalp1m", "long") == ""                   # EMA교차 모멘텀=제외
    assert zs._route_scenario_type("CrowdedSqueeze", "long") == ""            # broken S/R level 미보장=제외(Codex 재검수)
    assert zs._route_scenario_type("SupportDipLong", "long") == ""            # SUPPORT_BOUNCE → MR
    assert zs._route_scenario_type("UnknownEngineXYZ", "long") == ""          # 미등록 → MR
    # S2 sweep-reclaim 라우팅
    assert zs._route_scenario_type("WyckoffSpring", "long") == "sweep_reclaim_long"
    assert zs._route_scenario_type("HTFSwingFailure", "short") == "sweep_reclaim_short"
    assert zs._route_scenario_type("LiquidationRecover", "long") == "sweep_reclaim_long"
    assert zs._route_scenario_type("AlBrooks2ndEntry", "long") == ""          # 방향불문 래퍼=제외(carve-out)
    assert zs._route_scenario_type("MaxPainPin", "long") == ""                # 자석fade=제외
    # S3 breakdown-short 라우팅
    assert zs._route_scenario_type("DescendingTriangle", "short") == "support_breakdown_short"
    assert zs._route_scenario_type("DonchianVolumeBreakout", "short") == "support_breakdown_short"
    assert zs._route_scenario_type("DescendingTriangle", "long") == ""        # bearish 패턴 long=MR
    assert zs._route_scenario_type("MomentumBurst", "short") == ""            # momentum-impulse short=MR


def test_breakdown_short_tight_sl(monkeypatch):
    """S3 #2: 구조-breakdown 엔진(DescendingTriangle) short → breakdown-retest short = MR retest 미러 +
    tight SL(broken support 바로 위=거짓붕괴선). born_pct short(enter1>mark, retest=대표님 결정 2026-06-16)."""
    mark = 95.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 97, 100, mark, 3),    # broken support → 이제 nearest_resistance(retest level)
        _gz("1h", 103, 105, mark, 2),   # 더 높은 저항 (MR leg, breakdown 은 무시)
        _gz("1h", 90, 92, mark, 2),     # 다음 하위 지지 (tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "short", "DescendingTriangle", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == "support_breakdown_short"
    assert scn.enter1 == 97.0                  # target.lo (retest level)
    assert scn.structural_sl == 100.0 + 0.5    # tight noise buffer
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.enter1 < scn.enter2 < scn.structural_sl
    assert scn.tp == 92.0
    assert scn.tp < scn.enter1 < scn.structural_sl
    assert scn.enter1 > mark                   # born_pct short (retest = 되돌아옴)


def test_sweep_reclaim_long_tight_sl(monkeypatch):
    """S2 #5: sweep long → tight SL + scale_in enter2 (single 폐기)."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 103, mark, 3),   # swept-and-held support (retest level)
        _gz("1h", 95, 97, mark, 2),     # 더 깊은 지지 (MR 이면 SL 여기 — sweep 은 무시)
        _gz("1h", 108, 110, mark, 2),   # overhead (tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "long", "WyckoffSpring", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == "sweep_reclaim_long"
    assert scn.enter1 == 103.0
    assert scn.structural_sl == 100.0 - 0.5   # tight noise buffer
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1
    assert scn.tp == 108.0


def test_sweep_reclaim_short_tight_sl(monkeypatch):
    """S2 #6: sweep short → tight SL + scale_in enter2."""
    mark = 95.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 97, 100, mark, 3),    # swept-and-held resistance (retest level)
        _gz("1h", 103, 105, mark, 2),   # 더 높은 저항 (MR leg, sweep 은 무시)
        _gz("1h", 90, 92, mark, 2),     # support (tp)
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(_snap(mark), "short", "HTFSwingFailure", trade_style="day")
    assert scn is not None
    assert scn.scenario_type == "sweep_reclaim_short"
    assert scn.enter1 == 97.0                  # target.lo (retest level)
    assert scn.structural_sl == 100.0 + 0.5    # tight noise buffer
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.enter1 < scn.enter2 < scn.structural_sl
    assert scn.tp == 92.0
    assert scn.tp < scn.enter1 < scn.structural_sl


def test_b3_swing_sweep_stays_tight(monkeypatch):
    """B3: swing + 스윕 = tight SL 유지 + scale_in enter2 (single 폐기 2026-07-15)."""
    mark = 105.0
    # swing sr_tfs = 4h/1d/1w — 맵에 4h 존 공급
    sm = _srmap(mark, {"4h": 2.0}, [
        _gz("4h", 100, 103, mark, 3),
        _gz("4h", 95, 97, mark, 2),
        _gz("4h", 108, 110, mark, 2),
    ])
    _patch(monkeypatch, sm)
    monkeypatch.setenv("CRYPTO_SWING_MR_ROUTING_ENABLED", "0")
    scn = zs.build_zone_scenario(
        _snap(mark), "long", "WyckoffSpring", trade_style="swing",
    )
    assert scn is not None
    assert scn.scenario_type == "sweep_reclaim_long"
    assert scn.structural_sl == 100.0 - 0.5  # tight SL 유지
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1


def test_b3_mr_pullback_deep_not_level_type(monkeypatch):
    """B3: MR(TrendPullback) 은 deep + leg2 (레벨 무효화 타입 아님). day 로 max-risk 통과."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 98, 100, mark, 3),
        _gz("1h", 93, 95, mark, 2),
        _gz("1h", 109, 111, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(
        _snap(mark), "long", "TrendPullback", trade_style="day",
    )
    assert scn is not None
    assert scn.scenario_type == ""
    assert scn.enter2 == 95.0
    assert scn.leg_policy == "scale_in"
    # B5: MR 관측 패밀리
    assert scn.observe_family == "mr"
    assert scn.exit_archetype == "mr_bounce"


def test_b5_sweep_builder_sets_observe_family(monkeypatch):
    """B5: 스윕은 _build_sweep_reclaim 경로 · observe_family=sweep · scale_in 1·2차."""
    mark = 105.0
    sm = _srmap(mark, {"1h": 2.0}, [
        _gz("1h", 100, 103, mark, 3),
        _gz("1h", 95, 97, mark, 2),
        _gz("1h", 108, 110, mark, 2),
    ])
    _patch(monkeypatch, sm)
    scn = zs.build_zone_scenario(
        _snap(mark), "long", "WyckoffSpring", trade_style="day",
    )
    assert scn is not None
    assert scn.scenario_type == "sweep_reclaim_long"
    assert scn.observe_family == "sweep"
    assert scn.exit_archetype == "sweep_reclaim"
    assert scn.leg_policy == "scale_in"
    assert scn.enter2 is not None
    assert scn.structural_sl < scn.enter2 < scn.enter1
