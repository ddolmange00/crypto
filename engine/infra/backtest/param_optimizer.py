"""engine/infra/backtest/param_optimizer.py — Loop B 파라미터 정교화 (자가발전 R10-3).

⭐ 2026-05-30. "엉터리 수치 → 며칠 뒤 정교화"의 *본체*. 엔진이 threshold YAML 셀에서 읽는
파라미터(atr_sl_mult / ema_pullback_pct / grade_min …)를 **backtest grid + walk-forward
holdout** 으로 교정한다. 기존 `threshold_resolver` 의 `CRYPTO_TH__<KEY>` env override 재사용.

설계 원칙 (적대검수 CF-2 반영):
- **in-sample 최댓값 채택 = 과적합.** train(앞 split_frac)에서 best 선정 → holdout(뒤 구간)에서
  PF≥min · 거래≥min 통과할 때만 **accept**. 통과 못하면 채택 안 함(엉터리 그대로 유지가 안전).
- backtest 실행은 **injectable**(`backtest_fn`) — `data_loader` 가 Binance 네트워크/캐시 의존이라
  단위 테스트와 분리. production 은 `make_backtest_fn` 으로 실 simulator 배선.
- granularity: `CRYPTO_TH__<KEY>` 는 **글로벌 threshold 키**(tier/style/regime 셀 공유)를 덮는다.
  per-engine/per-cell 정교화는 후속(본 v1 은 글로벌 키 정교화 — fee-bleed 직결 atr_sl_mult 등).
- 부분 적용(R10-3 = 옵티마이저). 채택값 영속(`engine_params.json`)·런타임 소비는 R10-4.
"""

from __future__ import annotations

import itertools
import logging
import os
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from engine.infra.backtest.metrics import compute_metrics

logger = logging.getLogger("crypto.engine.infra.backtest.param_optimizer")


@dataclass(frozen=True)
class ValueResult:
    value: float
    train_metric: float        # train 선정 지표 (select_metric)
    train_n: int
    holdout_pf: float
    holdout_expectancy_r: float
    holdout_n: int


@dataclass(frozen=True)
class OptimizeResult:
    key: str
    baseline_value: Optional[float]
    best_value: Optional[float]   # accept 시 채택값, 아니면 None
    accepted: bool
    reason: str
    per_value: tuple              # tuple[ValueResult, ...]

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "baseline_value": self.baseline_value,
            "best_value": self.best_value,
            "accepted": self.accepted,
            "reason": self.reason,
            "per_value": [vars(v) for v in self.per_value],
        }


def _split_by_time(trades: list, split_frac: float) -> tuple:
    """entry_time 오름차순 정렬 후 앞 split_frac = train, 뒤 = holdout (walk-forward)."""
    if not trades:
        return [], []
    ordered = sorted(trades, key=lambda t: getattr(t, "entry_time", 0))
    cut = int(len(ordered) * split_frac)
    return ordered[:cut], ordered[cut:]


def optimize_param(
    key: str,
    grid: Sequence[float],
    backtest_fn: Callable[[float], list],
    *,
    initial_balance: float = 10_000.0,
    split_frac: float = 0.7,
    select_metric: str = "expectancy_r",
    min_holdout_trades: int = 50,
    min_holdout_pf: float = 1.2,
    baseline_value: Optional[float] = None,
) -> OptimizeResult:
    """grid 의 각 값으로 backtest → walk-forward 분할 → train best 선정 → holdout 검증.

    Args:
        key: threshold 키 (예 "atr_sl_mult"). 영속/로깅용 식별자.
        grid: 탐색할 값들.
        backtest_fn: ``(value) -> list[ClosedTrade]``. 해당 value 로 backtest 실행한 체결.
        split_frac: train 비율 (기본 0.7 → 앞 70% train, 뒤 30% holdout).
        select_metric: train 에서 best 선정 지표 (BacktestMetrics 속성, 기본 expectancy_r).
        min_holdout_trades / min_holdout_pf: holdout accept 게이트.
        baseline_value: 현행값 (참고/영속 비교용).

    Returns:
        OptimizeResult — accepted 시 best_value 채택, 아니면 None(변경 안 함).
    """
    per: List[ValueResult] = []
    for value in grid:
        trades = backtest_fn(value) or []
        train, holdout = _split_by_time(trades, split_frac)
        tm = compute_metrics(train, initial_balance)
        hm = compute_metrics(holdout, initial_balance)
        per.append(ValueResult(
            value=float(value),
            train_metric=float(getattr(tm, select_metric, 0.0) or 0.0),
            train_n=int(tm.total_trades),
            holdout_pf=float(hm.profit_factor),
            holdout_expectancy_r=float(hm.expectancy_r),
            holdout_n=int(hm.total_trades),
        ))

    if not per:
        return OptimizeResult(key, baseline_value, None, False, "empty_grid", ())

    # train 지표 최고값 선정 (in-sample best)
    best = max(per, key=lambda v: v.train_metric)

    # holdout 게이트 (out-of-sample 검증) — 과적합 채택 차단
    passes = (best.holdout_n >= min_holdout_trades and best.holdout_pf >= min_holdout_pf)
    reason = (
        f"train_best value={best.value} {select_metric}={best.train_metric:.4f}; "
        f"holdout pf={best.holdout_pf:.2f} n={best.holdout_n} "
        f"(gate pf>={min_holdout_pf}, n>={min_holdout_trades}) → "
        f"{'ACCEPT' if passes else 'REJECT(holdout 미달)'}"
    )
    logger.info("[param_optimizer] %s: %s", key, reason)
    return OptimizeResult(
        key=key,
        baseline_value=baseline_value,
        best_value=best.value if passes else None,
        accepted=passes,
        reason=reason,
        per_value=tuple(per),
    )


def make_backtest_fn(
    key: str,
    *,
    symbol: str,
    primary_tf: str,
    years: int = 2,
    apply_weapon_weights: bool = True,
    **config_kwargs,
) -> Callable[[float], list]:
    """production backtest_fn: ``CRYPTO_TH__<KEY>=value`` 설정 후 실 simulator 실행.

    weapon_weight parity(R10-1) 기본 ON — live 선택을 재현. config_kwargs 로
    BacktestConfig 추가 필드 전달(regime 등). env 는 호출 후 원복(누수 방지).
    """
    env_name = f"CRYPTO_TH__{key.upper()}"

    def _fn(value: float) -> list:
        from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator
        prev = os.environ.get(env_name)
        os.environ[env_name] = str(value)
        try:
            cfg = BacktestConfig(
                symbol=symbol,
                primary_tf=primary_tf,
                years=years,
                apply_weapon_weights=apply_weapon_weights,
                **config_kwargs,
            )
            return BacktestSimulator().run(cfg)
        finally:
            if prev is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = prev

    return _fn


# ─────────────────────────────────────────────────────────────────────────────
# 멀티파라미터 (R10-3 확장) — 단일 파라미터로 흑자 불가 시 조합 탐색
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ComboResult:
    combo: dict
    train_metric: float
    train_n: int
    holdout_pf: float
    holdout_expectancy_r: float
    holdout_n: int


@dataclass(frozen=True)
class MultiOptimizeResult:
    keys: tuple
    baselines: dict
    best_combo: Optional[dict]    # accept 시 채택 combo {key: value}, 아니면 None
    accepted: bool
    reason: str
    per_combo: tuple              # tuple[ComboResult, ...]

    def to_dict(self) -> dict:
        return {
            "keys": list(self.keys),
            "baselines": self.baselines,
            "best_combo": self.best_combo,
            "accepted": self.accepted,
            "reason": self.reason,
            "per_combo": [vars(c) for c in self.per_combo],
        }


def _combos(grids: Dict[str, Sequence[float]]) -> List[dict]:
    keys = list(grids.keys())
    value_lists = [list(grids[k]) for k in keys]
    return [dict(zip(keys, vals)) for vals in itertools.product(*value_lists)]


def optimize_params(
    grids: Dict[str, Sequence[float]],
    backtest_fn: Callable[[dict], list],
    *,
    initial_balance: float = 10_000.0,
    split_frac: float = 0.7,
    select_metric: str = "expectancy_r",
    min_holdout_trades: int = 50,
    min_holdout_pf: float = 1.2,
    baselines: Optional[dict] = None,
    max_combos: int = 64,
) -> MultiOptimizeResult:
    """다중 threshold 키 조합(cartesian) grid + walk-forward holdout.

    단일(``optimize_param``)으로 흑자 불가 시 조합 탐색(예: atr_sl_mult × grade_min —
    과매매-fee 출혈을 grade_min 상향으로도 공략). holdout 게이트는 동일(과적합 채택 차단).

    Args:
        grids: ``{key: [values]}``. cartesian product 로 조합 생성.
        backtest_fn: ``(combo dict) -> list[ClosedTrade]``.
        max_combos: 조합 폭발 가드. 초과 시 ValueError(arbitrary 절단 대신 명시적 narrowing 강제).

    Returns:
        MultiOptimizeResult — accept 시 best_combo(dict) 채택, 아니면 None.
    """
    combos = _combos(grids)
    if not combos:
        return MultiOptimizeResult(tuple(grids), baselines or {}, None, False, "empty_grid", ())
    if len(combos) > max_combos:
        raise ValueError(
            f"combo 수 {len(combos)} > max_combos {max_combos} — grid 를 좁히거나 max_combos 상향 "
            f"(silent 절단 방지)."
        )

    per: List[ComboResult] = []
    for combo in combos:
        trades = backtest_fn(combo) or []
        train, holdout = _split_by_time(trades, split_frac)
        tm = compute_metrics(train, initial_balance)
        hm = compute_metrics(holdout, initial_balance)
        per.append(ComboResult(
            combo=dict(combo),
            train_metric=float(getattr(tm, select_metric, 0.0) or 0.0),
            train_n=int(tm.total_trades),
            holdout_pf=float(hm.profit_factor),
            holdout_expectancy_r=float(hm.expectancy_r),
            holdout_n=int(hm.total_trades),
        ))

    best = max(per, key=lambda c: c.train_metric)
    passes = (best.holdout_n >= min_holdout_trades and best.holdout_pf >= min_holdout_pf)
    reason = (
        f"train_best combo={best.combo} {select_metric}={best.train_metric:.4f}; "
        f"holdout pf={best.holdout_pf:.2f} n={best.holdout_n} "
        f"(gate pf>={min_holdout_pf}, n>={min_holdout_trades}) → "
        f"{'ACCEPT' if passes else 'REJECT(holdout 미달)'}"
    )
    logger.info("[param_optimizer] multi %s: %s", list(grids), reason)
    return MultiOptimizeResult(
        keys=tuple(grids),
        baselines=baselines or {},
        best_combo=best.combo if passes else None,
        accepted=passes,
        reason=reason,
        per_combo=tuple(per),
    )


def make_backtest_fn_multi(
    keys: Sequence[str],
    *,
    symbol: str,
    primary_tf: str,
    years: int = 2,
    apply_weapon_weights: bool = True,
    **config_kwargs,
) -> Callable[[dict], list]:
    """production multi backtest_fn: combo 의 각 키를 ``CRYPTO_TH__<KEY>`` 로 설정 후 실 backtest.

    env 는 호출 후 전부 원복(누수 방지). weapon_weight parity 기본 ON.
    """
    env_names = {k: f"CRYPTO_TH__{k.upper()}" for k in keys}

    def _fn(combo: dict) -> list:
        from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator
        prev = {k: os.environ.get(env_names.get(k, f"CRYPTO_TH__{k.upper()}")) for k in combo}
        for k, v in combo.items():
            os.environ[env_names.get(k, f"CRYPTO_TH__{k.upper()}")] = str(v)
        try:
            cfg = BacktestConfig(
                symbol=symbol, primary_tf=primary_tf, years=years,
                apply_weapon_weights=apply_weapon_weights, **config_kwargs,
            )
            return BacktestSimulator().run(cfg)
        finally:
            for k in combo:
                en = env_names.get(k, f"CRYPTO_TH__{k.upper()}")
                if prev.get(k) is None:
                    os.environ.pop(en, None)
                else:
                    os.environ[en] = prev[k]

    return _fn


__all__ = [
    "ValueResult", "OptimizeResult", "optimize_param", "make_backtest_fn",
    "ComboResult", "MultiOptimizeResult", "optimize_params", "make_backtest_fn_multi",
]
