"""Isolated-margin liquidation buffer hard gate (P1).

진입 stop_loss 가 강제청산가 *너머* 또는 청산가에 과근접해 놓이면, SL 이 발화되기 전
청산이 먼저 트리거된다(SL 은 무의미해지고 손실이 계획 R 을 초과). 이 모듈은 SL 까지의
거리가 청산까지의 거리 대비 안전배수(buffer_mult) 이상인지 검사하는 순수함수를 제공한다.

공식 출처 — Binance USDT-M 선물 격리마진 one-way 청산가 닫힌형
(Binance FAQ b3c689c1f50a44cabb3a84e663b81d93, 워크드예제 수치 재현 검증):
    long:  liq = entry × (1 − 1/lev) / (1 − mmr)
    short: liq = entry × (1 + 1/lev) / (1 + mmr)
여기서 lev = 레버리지, mmr = maintenance margin rate. (진입증거금 = notional/lev,
청산은 (증거금 − 손실) = 유지증거금 = notional×mmr 지점에서 발생 → 위 닫힌형.)

순수 함수·의존성 0(math 표준 라이브러리만). risk_engine 이 mmr/buffer_mult 를 config 로부터
주입한다(하드코딩 없음).
"""

from __future__ import annotations

import math
import os
from typing import Optional


def estimate_isolated_liquidation_price(
    entry_price: float,
    leverage: int,
    side: str,
    mmr: float,
) -> Optional[float]:
    """격리마진 one-way 강제청산가 추정.

    Args:
        entry_price: 진입가(양수).
        leverage: 레버리지 정수. <1 → None. long 은 ==1 도 None(청산가 0 = 무의미).
            short 는 lev>=1 에서 계산 — 1x short liq = entry×2/(1+mmr) ≈ +98.7% 실존.
        side: "long" 또는 "short".
        mmr: maintenance margin rate (예: tier-1 0.004~0.0065).

    Returns:
        추정 청산가. lev<1 · long lev==1 · 입력 비유한/비양수/비정상이면 None(미적용).
    """
    if leverage is None or leverage < 1:
        return None
    if not (isinstance(entry_price, (int, float)) and math.isfinite(entry_price)) or entry_price <= 0:
        return None
    if not (isinstance(mmr, (int, float)) and math.isfinite(mmr)):
        return None

    if side == "long":
        if leverage == 1:
            return None  # long 1x: liq = entry×0/(1−mmr) = 0 — 부채 없음, 청산가 무의미.
        denom = 1.0 - mmr
        if denom <= 0:
            return None
        liq = entry_price * (1.0 - 1.0 / leverage) / denom
    elif side == "short":
        denom = 1.0 + mmr
        if denom <= 0:
            return None
        liq = entry_price * (1.0 + 1.0 / leverage) / denom
    else:
        return None

    if not math.isfinite(liq) or liq <= 0:
        return None
    return liq


def check_sl_liquidation_buffer(
    mark_price: Optional[float],
    stop_loss: Optional[float],
    leverage: int,
    side: str,
    *,
    mmr: float,
    buffer_mult: float,
) -> Optional[str]:
    """SL 이 강제청산가 대비 충분한 버퍼를 확보했는지 검사.

    long:  sl_dist = mark − sl ; liq_dist = mark − liq
    short: sl_dist = sl − mark ; liq_dist = liq − mark

    차단: liq_dist < buffer_mult × sl_dist  (청산이 SL 보다 버퍼배수 안쪽에 있음)

    Returns:
        차단 사유 문자열, 또는 None(통과/미적용).
        **미적용(None)** = {lev<1 · long lev==1(청산가 무의미) · stop_loss None(상류
        "requires a stop loss" 차단 영역) · sl_dist<=0(상류 부호검증 차단 영역) ·
        mark 비양수(상류 "Missing positive mark price" 차단 영역)}.
        **fail-closed(사유 반환)** = {비유한 stop_loss("non_finite_stop_loss" — 상류
        finite 검증과 이중) · 비유한 mmr/buffer_mult("non_finite_params" — validate
        비경유 주입 방어겹) · 계산 예외("computation_failed")}.
    """
    if leverage is None or leverage < 1:
        return None  # short 1x 는 실존 청산가(entry×2/(1+mmr)) → lev>=1 에서 평가.
    if stop_loss is None:
        return None  # 상류 "requires a stop loss" 가 차단 — 게이트는 skip.
    if not (isinstance(stop_loss, (int, float)) and math.isfinite(stop_loss)):
        # REFUTE S2 방어겹: 숫자인데 비유한(NaN/±inf)·비수치 타입 → fail-closed(차단).
        return "stop_loss_beyond_liquidation_buffer: non_finite_stop_loss"
    if not (isinstance(mmr, (int, float)) and math.isfinite(mmr)
            and isinstance(buffer_mult, (int, float)) and math.isfinite(buffer_mult)):
        # deep-review 2차 (S3): validate 비경유 Settings 주입(테스트 등) 방어겹 — fail-closed.
        # (mmr NaN 이면 estimate 가 None 반환 → skip = 완화 방향이 되던 구멍 봉합.)
        return "stop_loss_beyond_liquidation_buffer: non_finite_params"
    if mark_price is None or mark_price <= 0:
        return None

    try:
        if side == "long":
            sl_dist = mark_price - stop_loss
        elif side == "short":
            sl_dist = stop_loss - mark_price
        else:
            return None

        # sl_dist<=0 은 상류 부호검증(long SL<mark, short SL>mark)이 이미 차단 → 여기선 미적용.
        if not math.isfinite(sl_dist) or sl_dist <= 0:
            return None

        liq = estimate_isolated_liquidation_price(mark_price, leverage, side, mmr)
        if liq is None:
            return None

        if side == "long":
            liq_dist = mark_price - liq
        else:
            liq_dist = liq - mark_price

        if not math.isfinite(liq_dist):
            return None

        if liq_dist < buffer_mult * sl_dist:
            return (
                "stop_loss_beyond_liquidation_buffer: "
                f"sl_dist={sl_dist / mark_price:.4%} "
                f"liq_dist={liq_dist / mark_price:.4%} "
                f"lev={leverage} mmr={mmr} need>={buffer_mult}x"
            )
    except Exception as exc:  # noqa: BLE001 — 이론상 불가하나 fail-closed(차단) 보장.
        return f"stop_loss_beyond_liquidation_buffer: computation_failed({exc})"

    return None


def leg2_rearm_revalidation_enabled() -> bool:
    """F9-b: resting leg2 체결 前 blended 청산버퍼 재검증 활성화. default ON, =0 rollback.

    F9-a(risk_engine 게이트 정합)는 플래그 없이 항상 적용 — 본 플래그는 F9-b(paper resting
    fill 전 재검증 / binance_virtual lifecycle 재평가)만 gate 한다.
    """
    return os.getenv("CRYPTO_LEG2_REARM_REVALIDATION_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def check_blended_addon_liquidation_buffer(
    existing_quantity: Optional[float],
    existing_entry: Optional[float],
    existing_stop_loss: Optional[float],
    new_quantity: Optional[float],
    new_entry: Optional[float],
    new_stop_loss: Optional[float],
    leverage: int,
    side: str,
    *,
    mmr: float,
    buffer_mult: float,
) -> Optional[str]:
    """동방향 add-on 후 blended 평단 기준 청산버퍼 검사(순수).

    단독-at-mark 근사(check_sl_liquidation_buffer 단독 호출)가 놓치는 '평단 이동으로 청산가가
    SL 안쪽으로 당겨지는' add-on 케이스를 잡는다. F9-a(risk_engine 진입 게이트)·F9-b(resting
    leg2 체결 前 재검증) 공용 SSOT — 세 소비지점(risk_engine·paper_broker·pending lifecycle)
    이 동일 로직을 재사용(이원화 방지).

    - blended entry = Σ(qty·price)/Σqty (기존 leg + 신규 leg) — blended_avg_rr_gate.blended_avg_entry 재사용.
    - 참조점 = blended entry(at-entry projection; check_sl_liquidation_buffer 의 첫 인자로 위임 →
      sl_dist·liq_dist 모두 blended entry 기준으로 내부 일관).
    - 보수 SL = 청산가에 더 가까운(=위험한) 쪽: long → min(SL), short → max(SL).
      한쪽 SL 만 유효하면 그것 사용, 둘 다 부재/비유한이면 None(판정 불가 → fail-open).
    - 산출 불가(평단 None·side 부정·qty 캐스팅 실패)면 None(fail-open — 오차단/오취소 방지;
      확실한 위반에만 차단). leverage 는 add-on 후 실효 레버(호출부에서 max(기존,신규) 주입).

    Returns: 차단 사유("blended_addon_" 접두), 통과/판정불가 시 None.
    """
    if side not in ("long", "short"):
        return None
    # blended_avg_entry 의 무거운 의존(entry_quality_score)은 lazy — 여기선 순수 평단만 사용하나
    # 모듈 import 시점 결합 회피 위해 함수-지역 import(blended_avg_rr_gate 자체 패턴 동형).
    from engine.execute.execution.blended_avg_rr_gate import blended_avg_entry

    try:
        eq = float(existing_quantity) if existing_quantity is not None else 0.0
        nq = float(new_quantity) if new_quantity is not None else 0.0
    except (TypeError, ValueError):
        return None
    blended = blended_avg_entry([(eq, existing_entry), (nq, new_entry)])
    if blended is None:
        return None

    sls = [
        s for s in (existing_stop_loss, new_stop_loss)
        if isinstance(s, (int, float)) and math.isfinite(s)
    ]
    if not sls:
        return None  # 유효 SL 없음 → 판정 불가(fail-open; 상류 "requires a stop loss" 가 별도 차단).
    conservative_sl = min(sls) if side == "long" else max(sls)

    reason = check_sl_liquidation_buffer(
        blended, conservative_sl, leverage, side, mmr=mmr, buffer_mult=buffer_mult,
    )
    if reason:
        return f"blended_addon_{reason}"
    return None
