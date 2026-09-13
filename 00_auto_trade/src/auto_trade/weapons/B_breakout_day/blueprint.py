"""Entry blueprint for B_breakout_day — accepted break, two structurally distinct entries.

TWO PATHS, ONE LEG (2026-09-04 램프 실측 봉합). The weapon used to emit a SINGLE leg whose
band is the broken level and whose trigger (``new_closed_reclaim_evaluator``) demands a NEW
closed 15m bar to trade back DOWN INTO that band (``candle.low <= band.high``) and close beyond
it. In a vertical ramp that bar never arrives: the 2026-09-03 20:00~01:00 KST slice produced 5
scenarios (BTC/DOGE/SOL/XRP/ETH, all LONG, direction 5/5 correct) whose mark sat +0.27%~+3.24%
ABOVE the band at creation and whose subsequent lows never touched it — 0 fires, every leg died
at ``max_wait``. The 15m retest is DOUBLE-COUNTED: ``detectors._setup`` already requires a closed
retest bar (``retest.low <= level.hi * (1 + tolerance)`` AND ``retest.close > level.hi``), so the
opinion cannot exist unless the retest ALREADY happened on a closed bar. Demanding a second one
at 05 is the starvation.

So this blueprint now chooses, per materialization, WHICH entry the market currently supports:

* ACCEPTANCE — the last CLOSED 15m bar closed beyond the broken level and the resulting stop
  distance is still structural (``<= _ACCEPTANCE_MAX_REACH_ATR`` x ATR). Band =
  ``[level.hi, close + buffer]`` (mirrored for SHORT), trigger = ``mark_inside_band_evaluator``.
  The band's NEAR edge is the broken level itself, so a price that DOES fall back to retest is
  still inside the band — the two paths are an OR resolved by whichever the market reaches
  first, without a second leg.
* RETEST — everything else (no closed bars, no ATR, close not yet beyond the level, or a close
  that has run structurally too far). Byte-identical to the pre-2026-09-04 behaviour.

WHY NOT TWO LEGS (검토 후 기각, 근거 = 실코드): ``risk/engine.py:169-183`` denies a ``LEG1``
whose symbol already carries a position and denies a ``LEG2`` that has neither an own-group
reservation nor a same-side parent position. Two ALTERNATIVE legs therefore cannot both be
primary: whichever is filed as LEG2 is refused ``symbol_position_exists`` when it fires first,
and ``on_fail`` carries no sibling-cancel machinery (``infra/scenario_store.py:460`` — declared,
not consumed). A single leg whose band spans both entries expresses "first one wins" exactly,
adds no framework surface, and cannot double-enter.

WHY THE BAND MOVES RATHER THAN THE PREDICATE (근거 = 실코드): keeping the level band and merely
dropping the touch requirement would fire the trigger and then starve at 07.
``entry/execution_policy.entry_region_verdict`` gives a beyond-band confirmation the region
``[band.low, max(band.high, stop + max_fill_risk_drift x risk_per_unit)]``; with
``risk_per_unit = band.mid - stop`` on this weapon's thin SWING band the ceiling collapses to
``band.high``, so an entry above the level would be held ``BAND_DRIFTED`` forever. Live geometry
confirms the thinness: the 2026-09-03 BTC scenario's band was [79522.3, 79539.9] against a
79513.5 stop — a 0.022% risk unit. Anchoring the band on the acceptance close is also what makes
the risk unit structural again (~0.3% = ~1 ATR instead of ~0.1 ATR).
"""

from __future__ import annotations

import math
from dataclasses import replace

from auto_trade.observe.indicators import warmed_wilder_atr
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.single_leg import build_single_leg_candidate
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import Side


_TRIGGER_PATIENCE_SECONDS = 4500

#: 수용 경로의 대기창 = 15m 1봉. 밴드가 **그 봉의 종가**에 걸려 있으므로 다음 봉이 닫히면
#: 좌표 자체가 낡는다 — 다음 스캔이 새 종가로 재-materialize 한다(기하 지문이 달라지므로
#: ``infra/scenario_store`` 가 supersede 한다). 시간축 추격 방지도 겸한다.
_ACCEPTANCE_PATIENCE_SECONDS = 900

#: ATR 기간 — 무기 arsenal 공통값(A5/A6/BM2/C1/C2 전부 14).
_ATR_PERIOD = 14

#: 수용 진입의 **구조적 도달 한계**: entry reference(수용 종가) → invalidation boundary 거리가
#: 이 ATR 배수를 넘으면 스톱은 더 이상 "구조"가 아니라 변동성으로 부풀려진 값이다 →
#: acceptance 경로 미성립(점수 임계가 아니라 기하 결격). 값의 출처는 새 직관이 아니라 이
#: 저장소가 이미 쓰는 상수다: ``weapons/A6_breakdown_short_swing`` 의 ``a6_atr_sl_mult=1.50``
#: (manifest.py:179-185, 레거시 ``tier_thresholds.yaml btc.{scalp,swing}.neutral.atr_sl_mult``)
#: 이 "구조적 스톱이 진입에서 몇 ATR 까지 떨어져도 되는가"에 대한 기존 답이다. 실측 대조:
#: 2026-09-03 램프 5건의 생성시 mark 는 밴드 위 +0.27%~+3.24% 였고, 15m ATR 이 대략 가격의
#: 0.2~0.4% 인 구간이라 하한쪽(+0.27%)만 이 한계 안에 든다 — 즉 이 다이얼은 "가장 덜 달아난
#: 돌파만 산다"로 동작한다. 표본 축적 후 재산출 대상.
_ACCEPTANCE_MAX_REACH_ATR = 1.50

#: 수용 밴드의 원단(롱=상단) 노이즈 버퍼(ATR 배수). 0 이면 밴드 상단 = 종가 정확히 그 값이라
#: mark-inside 트리거가 칼날이 되어(다음 틱에 한 틱만 올라가도 영역 밖) 사실상 발화하지
#: 않는다. 15m 노이즈 단위의 1/4 만 열어 "종가 근방"을 실제로 도달 가능하게 만들되, 위쪽은
#: ``_ACCEPTANCE_MAX_REACH_ATR`` 이 다시 덮는다. 미검증 prior — 표본 축적 후 재산출 대상
#: (``breakout_volume_reliability=0.72`` 와 같은 계열의 선언적 다이얼).
_ACCEPTANCE_BAND_BUFFER_ATR = 0.25

#: 리테스트(종전) 경로 — 밴드 = 돌파 레벨, 확정 = 새 확정봉의 되돌파.
_RETEST_TRIGGER_KEY = ("breakout_retest", "close_accepts_beyond_broken_level")
#: 수용 경로 — 밴드 = [돌파 레벨, 수용 종가 + 버퍼], 확정 = mark 가 그 존 안에 있음.
#: 확정봉 요건은 밴드를 **만들 때** 이미 집행된다(아래 ``_acceptance_zone`` 이 coherent
#: watermark 이하 봉만 읽는다) — 미마감 봉은 좌표에 들어갈 수 없다(룩어헤드 0).
_ACCEPTANCE_TRIGGER_KEY = ("breakout_acceptance", "mark_inside_accepted_break_zone")


#: ``anchor_contract`` 가 선언한 계보 — 목표 후보도 진입과 같은 kind 에서 고른다 (grok S1).
_LEVEL_KIND = LevelKind.SWING


class BreakoutDayBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 돌파 대상이 레벨북 SWING 레벨이고(detectors.py:216-218), 진입 밴드와 스톱이 그 레벨
    #: 밴드에서 직접 나온다(blueprint:162·:184). 돌파 후엔 그 레벨이 진입을 **받치는** 쪽이 된다.
    location_rule = LocationRule.AT_STRUCTURE
    declared_trigger_keys = frozenset({_RETEST_TRIGGER_KEY, _ACCEPTANCE_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MOMENTUM
    runner_fraction = 0.5
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "PYRAMID_ADD"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="B_BREAKOUT_DAY_V1",
            version=1,
            owner_strategy_id="B_breakout_day",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(all_of=frozenset({"swing"})),
        )

    def materialize(
        self,
        opinion,
        level_book,
        snapshot,
        *,
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
    ):
        if snapshot.market_conditions.primary_regime not in {
            MarketRegime.TREND,
            MarketRegime.TRANSITION,
        }:
            raise BlueprintCannotMaterialize("breakout_requires_trend_or_transition", defer=True)
        mark_field = snapshot.fields.get("mark")
        if mark_field is None or not isinstance(mark_field.value, (int, float)):
            raise BlueprintCannotMaterialize("mark_unavailable", defer=True)
        mark = float(mark_field.value)
        source_boundary = max(item.observed_at for item in opinion.detections)

        if opinion.side is Side.LONG:
            targets = [
                level
                for level in level_book.resistances
                if level.kind is _LEVEL_KIND and level.mid > mark
            ]
            # The broken level is BELOW the mark now, so the book files it under SUPPORT — which is
            # exactly what the claim below says ("former resistance as support"). Asking for the
            # RESISTANCE partition contradicted that claim and, because role is assigned by the mark,
            # could only return a level at or above it — which this very guard then rejected. Both
            # sides were unsatisfiable and the weapon materialised nothing live (2026-08-10).
            # "Former resistance, not an ordinary pullback support" is still enforced — by the opinion's
            # anchor id, which only the break detector emits.
            entry = require_opinion_anchor(opinion, level_book, LevelRole.SUPPORT)
            if entry.hi >= mark:
                raise BlueprintCannotMaterialize("opinion_anchor_not_broken")
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets,
                reference=mark,
                side=Side.LONG,
                policy=target_policy,
                style=opinion.style,
            )
            boundary = entry.lo - max(entry.uncertainty, 1e-12) if entry else 0.0
            claim = "accepted breakout retests former resistance as support"
            path = "retest holds then price expands toward next overhead structure"
        else:
            targets = [
                level
                for level in level_book.supports
                if level.kind is _LEVEL_KIND and level.mid < mark
            ]
            # Mirror of the LONG side: a broken-down level sits ABOVE the mark, so the book files it
            # under RESISTANCE — which is what "former support as resistance" means.
            entry = require_opinion_anchor(opinion, level_book, LevelRole.RESISTANCE)
            if entry.lo <= mark:
                raise BlueprintCannotMaterialize("opinion_anchor_not_broken")
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets,
                reference=mark,
                side=Side.SHORT,
                policy=target_policy,
                style=opinion.style,
            )
            boundary = entry.hi + max(entry.uncertainty, 1e-12) if entry else 0.0
            claim = "accepted breakdown retests former support as resistance"
            path = "retest rejects then price expands toward next underlying structure"

        acceptance = self._acceptance_zone(snapshot, entry, boundary, opinion.side)
        if acceptance is not None:
            return replace(build_single_leg_candidate(
                blueprint=self,
                opinion=opinion,
                snapshot=snapshot,
                entry=acceptance,
                # 무효화 기하는 그대로 돌파 레벨이 소유한다 — 진입만 수용 존으로 옮기고
                # 스톱·noise_buffer 는 건드리지 않는다(RR 은 04/06 이 재판정한다).
                invalidation_anchor=entry,
                target=target,
                boundary=boundary,
                trigger_event=_ACCEPTANCE_TRIGGER_KEY[0],
                confirmation=_ACCEPTANCE_TRIGGER_KEY[1],
                trigger_max_wait_seconds=_ACCEPTANCE_PATIENCE_SECONDS,
                trigger_timeframe=Timeframe.M15.value,
                trigger_not_before=source_boundary,
                claim=f"{claim} on a closed-bar acceptance hold",
                expected_path=(
                    "the accepted break holds above the broken level and expands "
                    "toward the next structure"
                    if opinion.side is Side.LONG
                    else "the accepted breakdown holds below the broken level and "
                    "expands toward the next structure"
                ),
                eligibility=("data_healthy", "breakout_regime"),
                max_holding_seconds=7200,
            ), second_entry=self.second_entry)

        return replace(build_single_leg_candidate(
            blueprint=self,
            opinion=opinion,
            snapshot=snapshot,
            entry=entry,
            invalidation_anchor=entry,
            target=target,
            boundary=boundary,
            trigger_event=_RETEST_TRIGGER_KEY[0],
            confirmation=_RETEST_TRIGGER_KEY[1],
            trigger_max_wait_seconds=_TRIGGER_PATIENCE_SECONDS,
            trigger_timeframe=Timeframe.M15.value,
            trigger_not_before=source_boundary,
            claim=claim,
            expected_path=path,
            eligibility=("data_healthy", "breakout_regime"),
            max_holding_seconds=7200,
        ), second_entry=self.second_entry)

    @staticmethod
    def _acceptance_zone(snapshot, level, boundary: float, side: Side):
        """돌파 레벨 너머의 **확정봉 종가 수용** 진입 존, 또는 미성립이면 ``None``.

        ``None`` 은 거부가 아니라 "이번 프레임엔 리테스트 경로가 옳다"는 뜻이다 — 호출부는
        종전 리테스트 레그로 그대로 떨어진다(경로 손실 0).

        미성립 4가지 (전부 기하·데이터 사실이지 점수 임계가 아니다):

        1. 확정봉 없음 / ATR 미산출 — 좌표를 만들 재료가 없다(fail-closed).
        2. 마지막 확정봉 종가가 아직 레벨 너머가 아니다 — 수용이 아직 사실이 아니다.
        3. 진입→무효화 거리가 ``_ACCEPTANCE_MAX_REACH_ATR`` x ATR 초과 — 스톱이 구조가
           아니라 변동성이 된 상태(추격). 이 한계가 W-3 의 구조적 결격이다.
        4. 좌표가 양수·정합이 아니다.

        **룩어헤드 0**: 봉은 ``close_time <= snapshot.coherent_watermark`` 로만 읽는다.
        모델 경계가 이미 이것을 강제하고(``observe/models.validate_closed_candles`` —
        watermark 너머 봉을 실은 ``SymbolSnapshot`` 은 생성 자체가 거부된다) 빌더도
        확정봉으로 잘라 놓지만(``observe/builder`` :136-155), 좌표를 **만드는** 지점은
        ``entry/trigger.py`` 와 같은 규약으로 스스로 한 번 더 집행한다 — 이 필터는 중복이지
        방어의 마지막 줄이 아니며, 그래서 값싸다.
        """
        bars = tuple(
            bar
            for bar in snapshot.candles.get(Timeframe.M15, ())
            if bar.close_time <= snapshot.coherent_watermark
        )
        if not bars:
            return None
        atr = warmed_wilder_atr(bars, _ATR_PERIOD)
        if atr is None or not math.isfinite(atr) or atr <= 0:
            return None
        close = float(bars[-1].close)
        if not math.isfinite(close) or close <= 0:
            return None
        buffer_width = atr * _ACCEPTANCE_BAND_BUFFER_ATR
        if side is Side.LONG:
            if close <= level.hi:
                return None
            low, high = level.hi, close + buffer_width
            reach = close - boundary
        else:
            if close >= level.lo:
                return None
            low, high = close - buffer_width, level.lo
            reach = boundary - close
        if low <= 0 or not low <= close <= high:
            return None
        if reach <= 0 or reach > atr * _ACCEPTANCE_MAX_REACH_ATR:
            return None
        # 파생 진입 앵커: id 를 구분해 기하 지문·시나리오 id 가 리테스트 변형과 갈라지게 한다
        # (하류에 ``leg.anchor_id`` 를 레벨북으로 되풀이 조회하는 소비자는 없다 — 06/07/08/09
        # 전 트리 grep 0건). 무효화·목표 앵커는 실제 레벨 그대로다.
        return replace(
            level,
            id=f"{level.id}~acceptance",
            lo=low,
            mid=close,
            hi=high,
        )


__all__ = ["BreakoutDayBlueprint"]
