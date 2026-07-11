"""Trade style lifecycle: promotion, pyramid eligibility, SL/TP recompute."""
from __future__ import annotations

import logging
import math
import os
from typing import Optional, Tuple

from engine.execute.execution.base import TradeStyle

logger = logging.getLogger(__name__)

# SCALP: tight / SWING: wide
_SWING_SL_ATR_MULT = 1.5    # SWING SL = SCALP SL × 1.5
_SWING_TP1_RR = 1.5         # SWING TP1 = risk × 1.5
_SWING_TP2_RR = 3.5         # SWING TP2 = risk × 3.5


def promote_risk_basis_initial() -> bool:
    """⭐ 숏 TP2 손실영역 버그 수정 (2026-06-05) — 승격 SL/TP 재계산의 risk 기준.

    ON(default): risk 를 진입 시점 고정값 initial_stop_loss(R 계산 기준선)로 산정.
    OFF: legacy — 라이브 stop_loss 로 산정.

    근거: 라이브 stop_loss 는 apply_breakeven_r/trail 로 진입가 쪽(또는 넘어) 이동했을 수
    있다. 숏에서 BE 가 SL 을 entry 아래로 끌면 current_risk = stop_loss − entry 가 음수가
    되고, new_tp2 = entry − current_risk×3.5 = entry + 양수 → TP2 가 진입가 위(손실영역)에
    잡힌다. initial_stop_loss 는 __post_init__ 에서 진입 SL 로 고정되어 항상 손실측 → 부호
    안정. (정합성/버그 수정 → default ON. 롤백: =0.)
    """
    return os.getenv("CRYPTO_PROMOTE_RISK_BASIS_INITIAL", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def scalp_promotion_guard_mode() -> str:
    """⭐ IMP-366 (2026-06-05) — Scalp Promotion Profit Guard 모드.

    SCALP→SWING 승격이 가까운 스캘핑 TP1 을 먼 SWING TP1 로 덮어쓰고 BE-R 이 SL 을 본절로
    당겨, 반등 시 스캘핑이었다면 확실히 먹었을 익절을 놓치는 문제(주인님 지적, XRPUSDT 실증).

    - "off": legacy — 승격이 TP1 을 SWING TP1 로 덮어씀(기존 동작). guard 없음.
    - "observe"(default): 기존 동작 유지 + 승격 직전 스캘핑 TP1 보존·로그(would-action 관측,
      행동 무변경). testnet/paper 가 검증환경이므로 관측을 default 로 시작.
    - "enforce": 승격 시 take_profit_1 을 스캘핑 TP1 로 *유지*(TP2 만 swing 확장) → 기존 TP1
      부분익절 블록이 스캘핑 TP1 에서 일부 실현 후 잔량 swing. **임계(qty 비율 등)는 mfe_path
      표본 누적 후 데이터로 결정 — 표본 부족 시 enforce 금지(observe 유지).**

    롤백: =off (또는 observe 로 행동 무변경). [[feedback_promote_preserve_scalp_profit]]
    """
    raw = os.getenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", "observe").strip().lower()
    if raw not in ("off", "observe", "enforce"):
        return "observe"
    return raw


def require_trend_flip_for_promotion() -> bool:
    """⭐ Gap1 (2026-05-30) — 승격에 추세전환 확인을 요구할지.

    기본 ON: 추세가 포지션 방향과 일치(롱→bullish / 숏→bearish)할 때만 승격.
        역추세 스캘프는 추세가 내 편으로 *전환*돼야 스윙 승격(주인님 시그니처 전략).
    """
    return os.getenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", "1").strip().lower() in (
        "1", "true", "yes", "on",
    )


def promotion_secure_floor_enabled() -> bool:
    """⭐ IMP-374 (2026-06-06) — 승격 시 이익 floor(본절) 설치 + 최소 R 게이트.

    문제(라이브 BTC): 승격이 가까운 스캘프 TP1 을 먼 swing TP1 로 밀어내는데, 그 구간에
    BE-R(default OFF, 1.0R)·giveback(observe)·scalp TP1(멀리) 어느 보호도 없어 +수익이
    원래 손실측 SL 까지 round-trip = 승자→손실. (multi-agent + Codex 진단.)
    ON(default): ① check_promotion 에 favorable_r ≥ floor_min_r 게이트(보호 가능한 R 에서만 승격)
    ② promote_to_swing 이 승격 직후 SL 을 본절 floor(compute_be_offset_raw, BE-R 와 동일 SSOT)
    로 ratchet — no-retreat 라 tighten-only(이미 더 타이트하면 무영향). OFF: legacy.
    """
    return os.getenv("CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED", "1").strip().lower() not in (
        "", "0", "false", "no", "off",
    )


def promotion_floor_min_r() -> float:
    """승격 허용·floor 설치 최소 favorable_r (execution_r SSOT). default 0.5R."""
    try:
        v = float(os.getenv("CRYPTO_PROMOTION_FLOOR_MIN_R", "0.5"))
    except (TypeError, ValueError):
        return 0.5
    return v if (math.isfinite(v) and v >= 0) else 0.5  # Codex S2: nan/음수 방어


def promotion_min_score() -> int:
    """E(대표님 2026-07-09) 승격 "타점" 게이트 — 진입 시점 analysis_score(Position.entry_score) 최소 임계.
    저품질 진입(낮은 방향-편향 confluence)은 스윙 승격 제외. **default 0 = 게이트 무효(기존 거동 보존)** —
    대표님이 env 로 상향(예 70=A급). 관례값+forward 튜닝(load-bearing 아님). nan/inf/음수 방어
    (promotion_floor_min_r 패턴 일관 — int(inf) OverflowError 회피, quant REFUTE S3)."""
    try:
        f = float(os.getenv("CRYPTO_PROMOTION_MIN_SCORE", "0"))
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(f) or f < 0:  # nan/±inf/음수 → 0(게이트 무효)
        return 0
    return int(f)


class StyleManager:
    """단타/스윙 스타일 전환 및 추매 관리."""

    def __init__(self, settings) -> None:
        self._settings = settings

    def check_promotion(
        self, position, mark_price: float, trend: Optional[str] = None
    ) -> bool:
        """단타/데이 → 스윙 승격 여부 판단.

        조건:
        1. 현재 스타일이 SCALP 또는 DAY (S4-b: DAY 도 승격 대상 — 구식엔 SCALP 만이라 DAY 영구 방치).
           강한 favorable+추세정렬 시 horizon 을 SWING(최대)으로 확장. promote_to_swing geometry(×1.5
           SL·RR 1.5/3.5)·임계(scalp_to_swing_min_profit_pct)는 day 도 공유(day 전용값은 P5 cohort).
        2. TP1 미도달 (tp1_hit=False)
        3. 수익률 >= scalp_to_swing_min_profit_pct
        4. (옵션, Gap1) require_trend_flip_for_promotion() ON 시:
           추세(trend)가 포지션 방향과 일치해야 함 (롱→"bullish" / 숏→"bearish").
           역추세 진입은 추세가 내 편으로 전환돼야 승격. trend 미확인(None)이면 승격 보류.

        Args:
            trend: 해당 심볼의 추세 방향 ("bullish"/"bearish"/None). 미주입 시 None.
        """
        if position.trade_style not in (TradeStyle.SCALP, TradeStyle.DAY):
            return False
        if position.tp1_hit:
            return False

        if position.side.value == "long":
            profit_pct = (mark_price - position.entry_price) / position.entry_price * 100
        else:
            profit_pct = (position.entry_price - mark_price) / position.entry_price * 100

        if profit_pct < self._settings.scalp_to_swing_min_profit_pct:
            return False

        # ⭐ E(대표님 2026-07-09) 타점 게이트 — 진입 품질(entry_score=진입시점 analysis_score) 최소 임계
        # 미만이면 승격 제외("타점 좋으면 스윙 전환"). default 임계 0=무효(기존 거동 보존). getattr-safe.
        if int(getattr(position, "entry_score", 0) or 0) < promotion_min_score():
            return False

        # ⭐ Gap1 — 추세전환 확인 게이트 (default ON: 추세가 포지션 방향과 일치할 때만 승격).
        if require_trend_flip_for_promotion():
            favored = "bullish" if position.side.value == "long" else "bearish"
            if trend != favored:
                return False

        # ⭐ IMP-374 — 최소 R 게이트: 보호 floor 를 설치할 만큼 R 이 쌓였을 때만 승격.
        # (%-기준 승격이 BE-R/giveback 보호 공백인 micro-R 구간에서 발화 → TP 멀어지고 floor
        # 없이 round-trip 하는 충돌 차단. execution_r SSOT = BE-R 와 동일 좌표.)
        if promotion_secure_floor_enabled():
            from engine.execute.execution.r_multiples import execution_r
            fav_r = execution_r(position, mark_price)
            if fav_r is None or not math.isfinite(fav_r) or fav_r < promotion_floor_min_r():
                return False

        return True

    def promote_to_swing(self, position, mark_price: float) -> bool:
        """포지션을 스윙으로 승격: SL/TP 재계산 후 in-place 수정.

        Returns:
            True  — 실제로 SWING 으로 승격됨(state mutation 완료).
            False — 보류(SL/entry None·invalid mark·loss-side basis 부재). 호출자는 False 면
                    승격 알림/로그를 남기면 안 된다(Codex S2: action↔state 정합).
        """
        if position.stop_loss is None or position.entry_price is None:
            return False
        # mark/entry 유효성 (Codex S2): None/0/음수/NaN 방어. nan<=0 은 False 라 후속
        # 임계·클램프 비교를 조용히 우회한다 → fail-closed 로 승격 보류.
        if not (math.isfinite(mark_price) and math.isfinite(position.entry_price)
                and mark_price > 0 and position.entry_price > 0):
            logger.warning(
                "%s promote_to_swing: invalid mark/entry (mark=%s entry=%s) — promotion skipped",
                position.symbol, mark_price, position.entry_price,
            )
            return False

        # 숏 TP2 손실영역 버그 수정 (2026-06-05): risk 기준선을 진입 시점 고정값
        # initial_stop_loss 로 산정(default). 라이브 stop_loss 는 BE/trail 로 진입가 쪽(또는
        # 넘어) 이동 → current_risk 축소·부호반전 → RR 파생 TP1/TP2 오염(숏 TP2 가 진입가
        # 위=손실영역). initial_stop_loss 는 __post_init__ 에서 진입 SL 로 고정 → 부호 안정.
        # 플래그 OFF 시 legacy(라이브 stop_loss) 우선.
        # Codex S2 (fail-closed): 기준선이 손실측(롱<entry / 숏>entry)이 아니면(오염된
        # initial_stop_loss·디스크 메타) current_risk 가 음수/0 → geometry 붕괴. 손실측 후보를
        # initial→live(플래그 ON) 또는 live→initial(OFF) 순으로 고르고, 둘 다 아니면 승격 보류.
        is_long = position.side.value == "long"

        def _loss_side(sl) -> bool:
            if sl is None or not math.isfinite(sl) or sl <= 0:
                return False
            return (sl < position.entry_price) if is_long else (sl > position.entry_price)

        if promote_risk_basis_initial() and position.initial_stop_loss is not None:
            candidates = [position.initial_stop_loss, position.stop_loss]
        else:
            candidates = [position.stop_loss, position.initial_stop_loss]
        basis_sl = next((sl for sl in candidates if _loss_side(sl)), None)
        if basis_sl is None:
            logger.warning(
                "%s promote_to_swing: no loss-side SL basis (initial=%s live=%s entry=%.4f) "
                "— promotion skipped (geometry 보호)",
                position.symbol, position.initial_stop_loss, position.stop_loss,
                position.entry_price,
            )
            return False

        if is_long:
            # SWING SL: entry - (entry - basis_sl) * 1.5  (SL 더 넓게)
            current_risk = position.entry_price - basis_sl
            new_sl = position.entry_price - current_risk * _SWING_SL_ATR_MULT
            new_tp1 = position.entry_price + current_risk * _SWING_TP1_RR
            new_tp2 = position.entry_price + current_risk * _SWING_TP2_RR

            # SL 안전성 검증: SL이 현재가보다 불리한 방향인지 확인
            if new_sl >= mark_price:
                # 롱에서 SL이 현재가 이상이면 즉시 손절 위험 → 현재가 -1%로 클램프
                new_sl = mark_price * 0.99
                logger.warning(
                    "%s promote_to_swing: SL clamped to mark_price*0.99=%.4f (was above mark)",
                    position.symbol, new_sl,
                )
            if new_tp1 <= mark_price:
                # TP1이 현재가 이하이면 의미 없음 → 현재가 +1.5%로 재설정
                new_tp1 = mark_price * 1.015
                logger.warning(
                    "%s promote_to_swing: TP1 clamped to mark_price*1.015=%.4f (was below mark)",
                    position.symbol, new_tp1,
                )
        else:
            current_risk = basis_sl - position.entry_price
            new_sl = position.entry_price + current_risk * _SWING_SL_ATR_MULT
            new_tp1 = position.entry_price - current_risk * _SWING_TP1_RR
            new_tp2 = position.entry_price - current_risk * _SWING_TP2_RR

            # SL 안전성 검증: SL이 현재가보다 불리한 방향인지 확인
            if new_sl <= mark_price:
                # 숏에서 SL이 현재가 이하이면 즉시 손절 위험 → 현재가 +1%로 클램프
                new_sl = mark_price * 1.01
                logger.warning(
                    "%s promote_to_swing: SL clamped to mark_price*1.01=%.4f (was below mark)",
                    position.symbol, new_sl,
                )
            if new_tp1 >= mark_price:
                # TP1이 현재가 이상이면 의미 없음 → 현재가 -1.5%로 재설정
                new_tp1 = mark_price * 0.985
                logger.warning(
                    "%s promote_to_swing: TP1 clamped to mark_price*0.985=%.4f (was above mark)",
                    position.symbol, new_tp1,
                )
        # ── TP2 geometry 강제 (Codex S2 + XRPUSDT 버그 직접 차단층) ──────────────
        # 정상 RR(양수 risk)에서도, TP1 이 mark 기준으로 클램프되면(tiny-risk + 깊은 승격
        # 수익) TP2 가 TP1 안쪽에 남아 TP2↔TP1 역전이 날 수 있다. 또한 risk 부호반전 시
        # TP2 가 진입가 손실측에 잡힌다. → 롱 TP2 는 max(TP1, mark, entry) 초과, 숏 TP2 는
        # min(TP1, mark, entry) 미만이 되도록 강제(이익측·TP1 너머 보장).
        if is_long:
            floor = max(new_tp1, mark_price, position.entry_price)
            if new_tp2 <= floor:
                new_tp2 = floor * 1.01
                logger.warning(
                    "%s promote_to_swing: TP2 raised to %.4f (geometry: TP1/mark/entry 너머 강제)",
                    position.symbol, new_tp2,
                )
        else:
            ceil = min(new_tp1, mark_price, position.entry_price)
            if new_tp2 >= ceil:
                new_tp2 = ceil * 0.99
                logger.warning(
                    "%s promote_to_swing: TP2 lowered to %.4f (geometry: TP1/mark/entry 아래 강제)",
                    position.symbol, new_tp2,
                )

        # IMP-366: Scalp Promotion Profit Guard — 승격 직전 스캘핑 TP1 보존.
        # 항상 기록(영속/관측). enforce 모드는 아래에서 take_profit_1 을 이 값으로 유지한다.
        guard_mode = scalp_promotion_guard_mode()
        scalp_tp1 = position.take_profit_1  # 덮어쓰기 전 원래 스캘핑 TP1
        # Codex S3: off 는 exact no-op(보조 상태도 미기록 = legacy 완전동일). observe/enforce 만 기록.
        if guard_mode != "off" and position.pre_promotion_tp1 is None and scalp_tp1 is not None:
            position.pre_promotion_tp1 = scalp_tp1

        # 검증 통과 후에만 포지션 수정
        # M-E (2026-07-12): trade_style 덮어쓰기 전에 진입 태그 보존(멱등 — 최초 1회만).
        # __post_init__ 이 진입 시점 이미 SCALP 로 초기화하므로 정상 흐름에선 no-op이나, 구 디스크
        # 복원 등으로 None 인 케이스를 대비한 fail-safe. 이미 값이 있으면 불변(승격이 진입 태그를
        # 오염시키지 않도록 = 오귀속 제거의 핵심). trade_style 은 아래에서 SWING 으로 덮어써 관리
        # 정책이 현 보유 스타일(SWING) 기준으로 동작(거동 불변).
        if getattr(position, "entry_trade_style", None) is None:
            position.entry_trade_style = position.trade_style
        position.trade_style = TradeStyle.SWING
        # IMP-SLLOCK (P0 정합): SCALP→SWING 승격은 SL 을 ×1.5 넓힌다(=후퇴). 프로젝트 정책
        # (PHASE_STATUS 2026-05-26 line 357)은 이 넓힘을 no-retreat 위반(P0)으로 본다. 플래그 ON
        # (기본)이면 set_stop_loss 가 후퇴 방향이면 거부 → 더 타이트한 기존 SL 유지(TP 확대·
        # style 전환·promoted_at 은 그대로 적용 = 수익 단타를 swing 목표로 끌되 SL 은 타이트 유지).
        # OFF 시 기존 넓힘 동작으로 롤백.
        # ⭐ IMP-374 — 승격 시 이익 floor(본절) 설치. 기존 동작은 swing SL(×1.5 넓힘)을
        # set_stop_loss 에 넘기지만 no-retreat 가 거부 → 원래 손실측 SL 유지(보호 공백).
        # favorable_r ≥ floor_min_r 이면 넓은 SL 대신 *본절 floor*(compute_be_offset_raw,
        # BE-R 동일 SSOT)를 넘긴다 — 더 타이트하므로 no-retreat 가 수락 → SL 이 본절로 ratchet.
        # crossed-stop(즉시청산) 방어: 롱 floor<mark / 숏 floor>mark 일 때만. (Codex S1: sign.)
        sl_to_apply = new_sl
        floor_secured = False
        if promotion_secure_floor_enabled():
            from engine.execute.execution.r_multiples import execution_r
            from .breakeven_r import compute_be_offset_raw
            _fav_r = execution_r(position, mark_price)
            if _fav_r is not None and math.isfinite(_fav_r) and _fav_r >= promotion_floor_min_r():
                _off = compute_be_offset_raw(position.entry_price, position.initial_stop_loss)
                if _off is not None and math.isfinite(_off) and _off >= 0:
                    _secured = (position.entry_price + _off) if is_long else (position.entry_price - _off)
                    _crossed = (_secured >= mark_price) if is_long else (_secured <= mark_price)
                    if math.isfinite(_secured) and _secured > 0 and not _crossed:
                        sl_to_apply = _secured
                        floor_secured = True

        from engine.execute.execution.base import sl_mutation_lock_enabled
        if sl_mutation_lock_enabled() and hasattr(position, "set_stop_loss"):
            if not position.set_stop_loss(sl_to_apply):
                logger.warning(
                    "%s promote_to_swing: SL update rejected by no-retreat "
                    "(proposed=%.4f kept=%.4f secured_floor=%s) — P0 정합, TP/style 만 적용",
                    position.symbol, sl_to_apply, position.stop_loss, floor_secured,
                )
            elif floor_secured:
                logger.info(
                    "%s promote_to_swing: IMP-374 secured break-even floor SL=%.4f (favorable_r≥%.2f)",
                    position.symbol, position.stop_loss, promotion_floor_min_r(),
                )
        else:
            position.stop_loss = sl_to_apply
        # IMP-366: enforce 모드는 take_profit_1 을 스캘핑 TP1 로 유지(SWING TP1 로 덮지 않음)
        # → 기존 TP1 부분익절 블록이 스캘핑 TP1 에서 일부 실현 후 잔량을 SWING TP2 로 추격한다.
        # off/observe 는 legacy(SWING TP1). enforce 라도 scalp_tp1 이 무효면 SWING TP1 fallback.
        # 유효 조건 (Codex S2 — TP1↔TP2 역전 방지): scalp_tp1 이 이익측이고 + swing TP2 *안쪽*
        # (정상 lifecycle: 롱 entry<scalp_tp1<TP2 / 숏 TP2<scalp_tp1<entry)일 때만 유지.
        # 작은 risk + 먼 scalp TP1 이면 scalp_tp1 이 swing TP2 너머 → 역전(TP1>TP2 롱) → fallback.
        _keep_scalp_tp1 = (
            guard_mode == "enforce"
            and scalp_tp1 is not None
            and math.isfinite(scalp_tp1) and scalp_tp1 > 0
            and ((is_long and position.entry_price < scalp_tp1 < new_tp2)
                 or (not is_long and new_tp2 < scalp_tp1 < position.entry_price))
        )
        position.take_profit_1 = scalp_tp1 if _keep_scalp_tp1 else new_tp1
        position.take_profit_2 = new_tp2
        # Track A (2026-06-01): 승격 시각 기록 (이력 표시 + 재시작 보존).
        from datetime import datetime, timezone  # noqa: E402
        position.promoted_at = datetime.now(timezone.utc)
        # Codex S3: 실제 적용된 SL(no-retreat 거부 시 기존값 유지)을 기록 — proposed(new_sl)
        # 과 불일치 방지. IMP-366: guard_mode + TP1 보존 여부 함께 기록(관측).
        logger.info(
            "Promoted %s to SWING [guard=%s tp1_kept=%s]: SL=%.4f TP1=%.4f TP2=%.4f",
            position.symbol, guard_mode, _keep_scalp_tp1,
            position.stop_loss, position.take_profit_1, position.take_profit_2,
        )
        return True

    def check_pyramid(self, position, mark_price: float) -> Tuple[bool, float]:
        """⚠️ DEPRECATED(2026-07-09): 불타기 결정 SSOT = `pyramiding_engine.evaluate_addon`(대표님 4조건).
        이 %-profit 트리거는 이원화 제거로 **프로덕션 미호출**(monitor 는 evaluate_addon 사용). 테스트/표시
        (commands_state swing_pyramid_*)만 잔존 — 후속 정리 대상(S3). 신규 소비 금지.

        추매(불타기) 가능 여부 + 수량 반환.

        S4-b: SWING 뿐 아니라 DAY 도 추매 대상(구식엔 SWING 만이라 DAY 가 추세 추매서 누락). 추매 임계·
        leg 비율(swing_pyramid_*)은 day 공유(day 전용값은 P5 cohort). 추매는 profit_pct·max_legs 게이트.

        Returns: (should_pyramid, qty)
        """
        if position.trade_style not in (TradeStyle.SWING, TradeStyle.DAY):
            return False, 0.0
        if position.pyramid_legs >= self._settings.swing_pyramid_max_legs:
            return False, 0.0
        if position.tp1_hit:
            return False, 0.0  # TP1 이미 도달 후 추매 금지

        # 수익률 체크
        if position.side.value == "long":
            profit_pct = (mark_price - position.entry_price) / position.entry_price * 100
        else:
            profit_pct = (position.entry_price - mark_price) / position.entry_price * 100

        if profit_pct < self._settings.swing_pyramid_profit_pct:
            return False, 0.0

        # 수량: initial_quantity 대비 leg별 비율 (settings에서 관리)
        ratios = [
            self._settings.swing_pyramid_leg1_qty_pct,
            self._settings.swing_pyramid_leg2_qty_pct,
        ]
        ratio = ratios[position.pyramid_legs] if position.pyramid_legs < len(ratios) else 0.20
        qty = position.initial_quantity * ratio
        if qty <= 0:
            return False, 0.0

        return True, qty
