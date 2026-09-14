"""Typed, immutable runtime configuration for the V3 application."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Tuple


CORE_SYMBOLS: Tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
    # DOGEUSDT 제외 (대표님 2026-09-05: "너무 밈이야") — BTC 앵커 + 메이저 알트 4 로 관찰·매매 집중.
)


class RuntimeMode(str, Enum):
    # SHADOW is the ONLY runtime mode: paper-shadow @ mainnet public data (실거래 영구 차단).
    # The former PAPER_REPLAY / BINANCE_VIRTUAL enum members were removed with the demo-fapi
    # effect scaffold (구조확정 4, binance_virtual 은퇴) so the config can no longer express a
    # non-shadow execution venue at all.
    SHADOW = "shadow"


# O5 market-condition dials register here as typed numeric dials. The plan (§6.1)
# promised ``auto_trade.storage.settings`` but that module was never created, so the
# dials land in this existing registry instead — the minimal-change extension of the
# established typed-dial SSOT (lead judgment 2026-07-18). The default *values* live
# consumer-side in ``observe/conditions.py`` (matching how every registered dial
# keeps its default at the consumer); ``test_conditions`` asserts
# every conditions default sits inside these registered bounds so the two never drift.
#
# I-2 scan-loop cadence dials follow the same pattern: keys + bounds register here, the
# default *values* live consumer-side in ``app/types.py`` (``DEFAULT_SCAN_*_SECONDS``).
# I-3b adds the scenario-watch cadence dial the same way; its CadencedLoop is assembled
# in I-4 (``DEFAULT_WATCH_INTERVAL_SECONDS`` lives consumer-side in ``app/types.py``).
APP_SCAN_INTERVAL_KEY = "app.scan_interval_seconds"
APP_SCAN_TIMEOUT_KEY = "app.scan_timeout_seconds"
APP_WATCH_INTERVAL_KEY = "app.watch_interval_seconds"
# Execution fee SSOT (I-4a): the single taker/maker rate every fee sink must charge. The
# default *values* live consumer-side in ``app/fees.py`` (matching how conditions/scan dials
# keep defaults at the consumer); only the keys + sanity bounds register here. Both the
# shadow ledger fallback fee (SqliteEffectStore.shadow_fee_rate) and the entry-execution
# taker fill (EntryExecutionPipeline.taker_fee_rate) resolve from this one source so a
# persisted fill and a feeless-event fallback can never price at two different rates.
EXECUTION_TAKER_FEE_KEY = "execution.taker_fee_rate"
EXECUTION_MAKER_FEE_KEY = "execution.maker_fee_rate"
# Venue bracket notional cap (I-4a): the per-symbol notional ceiling the static
# ConfigVenueBracketPort serves until a real per-tier ``leverageBracket`` source exists. The
# default *value* lives consumer-side in ``app/venue_bracket.py`` (``_CONSERVATIVE_MAX_NOTIONAL``,
# matching how conditions/scan/fee dials keep their defaults at the consumer); only the key +
# sanity bounds register here.
VENUE_MAX_NOTIONAL_KEY = "venue.max_notional_usdt"
# Execution latency-slippage dial (I-4b): the assumed adverse mid-move (bps) a shadow taker
# fill pays for decide->execute latency (``EntryExecutionPipeline.latency_adverse_move_bps``).
# Same execution-economics family as the fee dials; the default *value* lives consumer-side in
# ``app/fees.py`` (``DEFAULT_LATENCY_ADVERSE_MOVE_BPS``, a conservative paper-tuning target),
# only the key + sanity bounds register here.
EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY = "execution.latency_adverse_move_bps"
# Maker(passive) 진입 경로 다이얼 (maker 캠페인 E — 설계 SSOT 01_flow_V3/07_execute/
# MAKER_WIRING_DESIGN.md §④). 규약 동일: 키+bounds 만 여기, 기본 *값*은 consumer 소유
# (resolver 2종 = ``entry/execution_policy.py``, poll = ``app/types.py``, 취소크레딧 =
# ``execute/queue_model.open_passive_state`` 호출부). env 토글 신설 금지 — ``MAKER_ENABLED``
# 류 이중 경로 없이 무기 선언(``EntryExecutionPreference``)만이 경로를 가른다.
EXECUTION_PASSIVE_MAX_WAIT_KEY = "execution.passive_max_wait_seconds"
EXECUTION_PASSIVE_MIN_SPREAD_BPS_KEY = "execution.passive_min_spread_bps"
EXECUTION_PASSIVE_POLL_INTERVAL_KEY = "execution.passive_poll_interval_seconds"
EXECUTION_PASSIVE_CANCELLATION_CREDIT_RATIO_KEY = (
    "execution.passive_cancellation_credit_ratio"
)
# I-4b loop cadence dials: the scenario-entry / kill-recovery / calibration loops each consume
# an interval dial the same way scan/watch do. Default *values* live consumer-side in
# ``app/types.py`` (``DEFAULT_*_INTERVAL_SECONDS``); only the keys + sanity bounds register here.
APP_ENTRY_INTERVAL_KEY = "app.entry_interval_seconds"
APP_EXIT_INTERVAL_KEY = "app.exit_interval_seconds"
APP_MANAGE_INTERVAL_KEY = "app.manage_interval_seconds"
APP_KILL_INTERVAL_KEY = "app.kill_interval_seconds"
APP_CALIBRATION_INTERVAL_KEY = "app.calibration_interval_seconds"
# M9-c exit-review lane cadence (post-hoc trade self-critique; record-only, non-critical). Same
# dial pattern as calibration — default *value* lives consumer-side in ``app/types.py``.
APP_EXIT_REVIEW_INTERVAL_KEY = "app.exit_review_interval_seconds"
# Graduation proof lane cadence (record-only proof runner; non-critical). Same dial pattern as
# calibration/exit-review — default *value* lives consumer-side in ``app/types.py``.
APP_GRADUATION_PROOF_INTERVAL_KEY = "app.graduation_proof_interval_seconds"
APP_CLOCK_INTERVAL_KEY = "app.clock_interval_seconds"
APP_MACRO_INTERVAL_KEY = "app.macro_interval_seconds"
ENTRY_BAND_DRIFT_MAX_HOLDS_KEY = "entry.band_drift_max_holds"
# S03 (2026-09-08) closed-reclaim 진입 허용영역의 원단 스팬 배수. 구 코드는 이 스팬을
# ``risk.max_fill_risk_drift`` 에서 빌려 썼기 때문에 그 다이얼을 기준값으로 강등하면 진입
# 영역이 조용히 바뀌었다 — 역할을 분리해 별도 키로 등록한다. 기본 *값*은 consumer
# (``risk/economic_geometry.DEFAULT_RECLAIM_REGION_SPAN_MULT`` = 1.8, UNMEASURED CARRY-OVER)
# 가 소유하고 여기는 키 + 범위만 등록한다.
ENTRY_RECLAIM_REGION_SPAN_MULT_KEY = "entry.reclaim_region_span_mult"

# KILL-1 (2026-07-27) freq-kill rate ceilings — TWO INDEPENDENT axes. Before this slice ONE counter
# summed ENTRY + ADD claims against ONE threshold, so a winner being pyramided on plan (Turtle 유닛
# 계단식 증량) spent the budget meant for runaway NEW-position churn and the bot killed its own entries
# (실측 2026-07-26T15:54 window: 5 ADD + 1 ENTRY -> ``entry_rate:6/10m``). The two axes now count and
# trip separately; the default *values* live consumer-side in ``infra/kill.py`` (``KillPolicyTuning``,
# with the ADD ceiling DERIVED — see ``derive_add_rate_count``), only keys + bounds register here.
#: U10-1 (2026-09-13) 관측 원본 응답 보존기간(일). ``source_raw.raw_payload`` 만 대상이고
#: revision/receipt/visibility 는 영구 보존된다 — PIT 증거 계약(DX01)은 그 셋이 지키고
#: raw 바이트는 **재파생(re-derivation)** 용이다. 기본값은 소비부가 소유한다
#: (``infra/source_availability.DEFAULT_SOURCE_RAW_RETENTION_DAYS`` = 7.0); 여기는 키+범위만 등록.
SOURCE_RAW_RETENTION_DAYS_KEY = "observe.source_raw_retention_days"
KILL_ENTRY_RATE_COUNT_KEY = "kill.entry_rate_count"
KILL_ADD_RATE_COUNT_KEY = "kill.add_rate_count"
NUMERIC_TUNING_KEYS = frozenset(
    {
        # S2a (2026-08-03) 분기시 경계 진입 쿨오프: :00/:15/:30/:45 직후 이 초 동안은 ARMED 레그의
        # EntryIntent 발화를 **지연**한다(skip 아님 — 레그는 ARMED 유지, 다음 watch 틱 5s 에 재평가).
        # 기본값은 consumer(``entry/watcher.QUARTER_COOLOFF_SECONDS``)가 소유하고 여기는 키+범위만
        # 등록한다. bounds 는 lower-EXCLUSIVE 라 exact 0 은 거부된다 — 완전 disable 은 다이얼이 아니라
        # ``watch_leg(quarter_cooloff_seconds=0.0)`` 직접 주입(봉경계 정렬 하네스용)이다.
        "entry.quarter_cooloff_seconds",
        # S03: reclaim 허용영역 스팬 배수(위 KEY 주석). 강등된 drift 다이얼과 분리된 역할.
        ENTRY_RECLAIM_REGION_SPAN_MULT_KEY,
        # E-2 (2026-09-03 실가동 부검) BAND_DRIFTED 연속 보류 상한: 집행 틱에 book mid 가
        # 트리거 선언 영역 밖이면 그 틱은 체결하지 않고 intent 를 **보류**하는데(비소비),
        # 보류된 intent 는 04 기회 게이트에서 자기 심볼을 intent TTL(15분 = 180 틱) 내내
        # 점유해 다른 시나리오를 전부 defer 시켰다. 실측(2026-09-03 v3_runtime.log 의
        # 시각인장 구간 587 hold-tick): 보류 streak 7 개가 그 전부였고 개별 streak 은
        # 177·174·169·55 틱 = 사실상 intent TTL 을 통째로 채웠다. 이 횟수만큼 연속
        # 보류되면 EXPIRED 로 은퇴시켜 심볼을 놓아준다
        # (watcher 의 ARMED->트리거 정상 경로로 복귀 — 셋업 폐기가 아니다). 기본값은
        # consumer(``app/entry_execution.DEFAULT_BAND_DRIFT_MAX_HOLDS`` = 3)가 소유하고
        # 여기는 키+범위만 등록한다. 소비 시 ``int()`` 로 절삭된다(kill.*_rate_count 와 동일
        # 규약)이므로 정수로 적는다.
        ENTRY_BAND_DRIFT_MAX_HOLDS_KEY,
        # S1 (2026-07-24) chop-shakeout 결정성 게이트: 닫힌봉 무효화 이탈이 STRUCTURAL_INVALIDATION 을
        # 발화하려면 넘어야 하는 ATR 노이즈 밴드 배수(비-chop / RANGE·TRANSITION chop). bounds 는 lower-
        # EXCLUSIVE (0,5] 라 exact 0 은 거부된다 — 작은 양수로 낮추면 밴드≈0≈pre-S1(거의 항상 발화). 완전
        # disable(byte-identical pre-S1)은 InvalidationDecisivenessConfig(enabled=False)/None 주입.
        # manage_execution.InvalidationDecisivenessConfig.from_tuning 이 소비.
        "manage.invalidation_decisive_atr_mult",
        "manage.invalidation_decisive_atr_mult_chop",
        # ── 08 관리층 다이얼 (C6, 대표님 2026-07-26 "섀도우 모드 돌리면서 튜닝 가능하도록") ──────────
        # 관리층 config 들은 dataclass 기본값이 코드에 박혀 있어 수치 하나를 바꾸려면 소스를 고치고
        # 재배포해야 했다. 여기 등록된 키는 ``config/runtime_tuning.json`` → ``RuntimeConfig.
        # numeric_tuning`` → 각 config 의 ``from_tuning`` 으로 흐르고, composition root 한 곳
        # (``app/bootstrap._manage_configs_from_tuning``)이 전 관리층 config 를 만들어 주입한다.
        # **기본값은 consumer(manage/*.py)가 계속 소유** — 미주입 시 거동은 byte-identical 이다.
        #
        # 노출 원칙(§7-6 다이얼 남발 금지): 파생 SSOT 상수(proof_r·수수료·ATR/스윙 조직 주기)와
        # 부호 규약(trend_align_min)은 노출하지 않는다 — 노출하면 하나의 상수가 여러 개로 갈라진다.
        #
        # signal-exit 라쳇 (manage/signal_exit.py — 신호 감쇠 시 얼마나 빨리 줄이나):
        "manage.signal_exit_hold_full_health",
        "manage.signal_exit_hold_full_health_continuation",
        "manage.signal_exit_hold_full_health_mean_reversion",
        "manage.signal_exit_scalp_gamma",
        "manage.signal_exit_swing_gamma",
        "manage.signal_exit_giveback_floor_r",
        "manage.signal_exit_giveback_span_top_r",
        # 트레일·BE·TP1 (manage/payoff.py + manage/soft_facts.py — winner 를 얼마나 넓게 두나):
        "manage.trail_atr_buffer_mult",
        "manage.trail_runner_slack",
        "manage.trail_runner_slack_strong",
        "manage.trail_proof_r",
        "manage.breakeven_earned_r",
        "manage.min_seconds_before_breakeven",
        "manage.tp1_scaleout_base",
        # 불타기(피라미드) 발화 envelope (manage/adds.py + manage/barrier_facts.py):
        "manage.pyramid_proof_r",
        "manage.pyramid_max_adds",
        "manage.pyramid_retrace_min_r",
        "manage.pyramid_retrace_max_r",
        "manage.pyramid_min_room_atr",
        # ADD-1 (2026-07-27): 2차신호(secondary) add 의 **포지션당 유닛 상한**. 이 축이 없어서 한
        # 포지션에 15회(DOGE)·10회(ETH) 추매가 들어갔다 — 피라미드 계열엔 있던 카운트 캡이 secondary
        # 계열엔 없었다(식별자가 시나리오 id 라 새 시나리오마다 새 권한). 기본값 3 = pyramid 와 동일
        # (Turtle 4유닛 계보, manage/adds.py 근거 주석 참조).
        "manage.secondary_max_adds_per_position",
        # B6 F-2 (2026-09-03): secondary add 의 **근접 핀** — rung 밴드에서 몇 밴드폭까지 벗어난
        # mark 를 허용하나. LADDER 는 mark 가 밴드 **안**일 때만 발화하고 rung 이 체결 좌표지만,
        # SECONDARY 는 한쪽 부등식(pullback zone)만 보고 체결은 **시장가 @ mark** 라 되돌림 후
        # 달아난 가격을 추격 체결할 수 있었다(상한이 체결시 risk-drift 1.8x 뿐 — 위치가 아니라
        # 리스크 상한이다). 기본 1.0 = "밴드 폭 하나만큼까지". 이 값은 forward-reweight 대상
        # (09 add 체결 drift 센서스)이지 실측 최적값이 아니다.
        "manage.secondary_max_chase_band_widths",
        # M2-1 (2026-09-03): LADDER·SECONDARY 확인 윈도(닫힌 M3 봉 수). 구 규칙은 봉 **1개**가
        # (밴드 dip + 밴드 **안** 종가 + 방향 마감)을 동시에 만족해야 했는데 밴드 폭이 VPVR bin 1개라
        # 사실상 바늘구멍이었다(실측: 2차신호 지지 4,352회 → ADD intent 12 → 체결 1). 윈도 안 어느
        # 봉이든 dip 했고 마지막 봉이 방향 마감이면 확정하되, 윈도 안에 **역방향 이탈 마감**이 있으면
        # 무효다. 1 = 구 단일봉 창(밴드-안-종가 조항 제외).
        "manage.add_confirm_window_seconds",
        # 구조 배리어 익절 (manage/barrier_facts.py):
        "manage.profit_barrier_min_favorable_r",
        "manage.signal_baseline_window_hours",
        # ── 포지션 사이징·노출 한도 다이얼 (대표님 2026-07-26: "사이즈를 키우고 싶다 — 일단 설정화만
        # 해두고 값은 그대로") ────────────────────────────────────────────────────────────────
        # 기존엔 RiskLimits dataclass 기본값이 코드에 박혀 있어 수치를 바꾸려면 소스를 고쳐야 했다.
        # 여기 등록해 두면 `RuntimeConfig.numeric_tuning` 로 주입되고, 범위를 벗어난 값은 부팅에서
        # 거부된다(오타로 10배 사이즈가 나가는 사고 차단). **기본값은 consumer(risk/models.py
        # RiskLimits)가 계속 소유** — 기존 다이얼과 동일한 규약이라
        # 미주입 시 거동은 byte-identical 이다.
        #
        # 사이즈를 "키우는" 주 레버 3개:
        #   * ``risk.target_notional_fraction``  포지션 1건 목표 명목가(자본 배수). 현재 1.0(=100%).
        #     dataclass 에 1.0 상한이 없어 위로 열려 있다 — 이게 사이즈 확대의 1차 손잡이다.
        #     주의: 사이징은 ``stop_fraction = risk_fraction / target_notional_fraction`` 이라
        #     이 값을 올리면 **스톱이 좁아진다**(같은 리스크로 더 큰 명목가). 수수료/리스크 비율이
        #     같이 오르므로 ``max_entry_cost_r`` 게이트에 먼저 걸릴 수 있다.
        #   * ``risk.style_base_r_*``            스타일별 트레이드당 기본 리스크(현재 scalp 0.005 /
        #     day 0.01 / swing 0.01). 리스크 기반 사이징이라 실질 사이즈를 직접 키운다.
        #   * ``risk.max_total_margin_fraction`` 동시 보유 총 증거금 상한(현재 0.50 = 자본 50%).
        # 나머지는 안전망(heat·심볼 캡·레버리지·일일손실·MDD)이며, 사이즈를 키울 때 함께 올리지
        # 않으면 이들이 먼저 물려 실제 사이즈가 안 커진다(그래서 같이 노출한다).
        #
        # 정합 제약은 RiskLimits.__post_init__ 이 계속 강제한다: 단위 필드는 (0,1] · 트레이드 리스크
        # <= heat/cluster 캡 · style_base_r <= max_trade_risk_fraction. 잘못된 조합은 부팅 실패로
        # 드러나지 조용히 클램프되지 않는다.
        "risk.target_notional_fraction",
        "risk.max_total_margin_fraction",
        # 리스크-증가 레그 1건의 증거금 발자국(자본 대비, 2026-09-03 실가동 부검). 레버리지 솔버가
        # "맞는 최저 레버리지"를 고르므로 기준이 총 예산이면 첫 진입이 예산의 50~100% 를 삼켜 봇이
        # 1포지션에 갇힌다(실측 $2,666→$3,035→$44→deny 52건). LEG1·래더 LEG2·ADD 유닛 각각에 적용
        # (포지션당이면 후속 레그가 굶는다). 미주입 = max_total_margin_fraction(종전 거동).
        "risk.per_leg_margin_fraction",
        "risk.max_trade_risk_fraction",
        "risk.max_portfolio_heat_fraction",
        "risk.max_cluster_heat_fraction",
        "risk.max_symbol_notional_fraction",
        "risk.max_leverage",
        "risk.max_daily_loss_fraction",
        "risk.style_base_r_scalp",
        "risk.style_base_r_day",
        "risk.style_base_r_swing",
        # ADD-1 (2026-07-27): 추매 1건의 **최소 유의미 크기** = 현재 보유수량 대비 비율. 거래소
        # minNotional($5~20)만으로는 $0.16 추매가 통과해 수수료만 물었다. 기본 0.25 = Turtle 4유닛
        # 계보(마지막 유닛이 완성 포지션의 1/4). 근거 = risk/models.py RiskLimits 필드 주석.
        "risk.min_add_fraction_of_open",
        # 신규 레그의 경제적 최소 사이즈 = 의도 리스크 대비 비율(2026-09-03 실가동 부검). 캡에 깎여
        # 의도의 0.04%~4.4% 로 나간 먼지 레그 7건이 수수료·원장 오염·심볼 점유만 남겼다. 미달이면
        # deny 후 다음 틱 재시도(셋업 유실 아님). 기본 0.25 = ADD-1 Turtle 유닛 계보와 동일.
        "risk.min_size_fraction_of_intent",
        # 체결시점 리스크-드리프트 상한 (2026-07-28 신설 · 07-29 전수 백필로 기본값 정정). 승인 예산
        # 대비 **실제 체결가 기준** 진입 리스크 배수의 천장 — 넘기면 리사이즈가 아니라 포기. 기본 1.8 =
        # **전 체결 백필(n=193)의 p95 인접 꼬리 컷**(중앙 1.074·p95 1.721·최대 2.41 — 1.15 였다면
        # 역사적 진입 36.3% 거부 = 과차단, 손실코호트 n=28 기반 1차 라벨은 생존편향으로 반증됨).
        # 근본해(06 을 adverse_entry 좌표로 사이징 → 체계 성분 소멸) 후 잔차 분포로 재조임 예정.
        # 근거·소비자 = risk/models.py RiskLimits.max_fill_risk_drift.
        "risk.max_fill_risk_drift",
        # 보상/리스크 비 하한 (2026-09-05 게이트 감사). 기존 경제 게이트 2종은 각각 수수료 대 스톱 ·
        # 수수료 대 목표만 봐서 **목표와 스톱을 서로 비교하는 게이트가 없었다** — 0.303% 목표 대
        # 1.00% 스톱(RR 0.30)이 둘 다 통과했다. 기본 1.2 = BM1 무기가 자체적으로 갖고 있던
        # ``reward >= risk``(1.0)의 승격 + 왕복 집행비용 여유. 근거·소비자 = risk/models.py
        # RiskLimits.min_reward_to_risk.
        "risk.min_reward_to_risk",
        "conditions.regime_adx_trend",
        "conditions.regime_adx_range",
        "conditions.regime_hurst_trend",
        "conditions.regime_hurst_range",
        "conditions.vol_shock_enter_pct",
        "conditions.vol_shock_exit_pct",
        "conditions.derivative_dislocation_enter",
        # NOTE: ``conditions.derivative_dislocation_exit`` was removed as a dead dial — a
        # single point-in-time funding sample has no series to run exit hysteresis over, so
        # the key was inert. Re-register it (here and in observe.conditions) once an O6+
        # funding *series* makes genuine exit hysteresis evaluable.
        APP_SCAN_INTERVAL_KEY,
        APP_SCAN_TIMEOUT_KEY,
        APP_WATCH_INTERVAL_KEY,
        APP_ENTRY_INTERVAL_KEY,
        APP_EXIT_INTERVAL_KEY,
        APP_MANAGE_INTERVAL_KEY,
        APP_KILL_INTERVAL_KEY,
        APP_CALIBRATION_INTERVAL_KEY,
        APP_EXIT_REVIEW_INTERVAL_KEY,
        APP_GRADUATION_PROOF_INTERVAL_KEY,
        APP_CLOCK_INTERVAL_KEY,
        APP_MACRO_INTERVAL_KEY,
        KILL_ENTRY_RATE_COUNT_KEY,
        KILL_ADD_RATE_COUNT_KEY,
        EXECUTION_TAKER_FEE_KEY,
        EXECUTION_MAKER_FEE_KEY,
        EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY,
        EXECUTION_PASSIVE_MAX_WAIT_KEY,
        EXECUTION_PASSIVE_MIN_SPREAD_BPS_KEY,
        EXECUTION_PASSIVE_POLL_INTERVAL_KEY,
        EXECUTION_PASSIVE_CANCELLATION_CREDIT_RATIO_KEY,
        VENUE_MAX_NOTIONAL_KEY,
        # O6 macro risk-score synthesizer (observe/risk_score.py) — the five SIGNED ETF-proxy
        # weights + the neutral deadband + the B4 trail-and-hold R floor. Documented research
        # priors (crypto-direction sign baked in), forward-reweight targets once Stage-1 data
        # accumulates. env-free typed dials (구조확정 env 정책: no new pipeline env toggle).
        "macro.risk_weight_spy",
        "macro.risk_weight_qqq",
        "macro.risk_weight_uup",
        "macro.risk_weight_tlt",
        "macro.risk_weight_vixy",
        "macro.risk_neutral_band",
        "macro.hold_floor_r",
        # S07 (R4 §2-c): BTC bias·RS 조건부 tilt 의 **스케일**(R 단위). 후보의 μ 에 더해지는
        # 방향 점수(±1, 측정치)에 곱해지는 계수다. 기본 0.0 = "아직 측정 안 된 효과는 0" —
        # 계수를 여기서 지어내면 사이징 경로에 직관 하드코딩이 앉는다(0-A).
        # **S10 측정 완료(2026-09-09) — 값은 0.0 그대로.** 아카이브 4심볼(BNB 데이터셋 부재로
        # peers=3, 라이브는 4)·H1 횡단면 40,858건·2021-12-01~2026-07-30 에서 RS 순위 갈래의 IC 는
        # 라이브 지평에서 **유의하게 음수**였다(1h -0.0347 [-0.0444,-0.0252] · 4h -0.0169
        # [-0.0287,-0.0036], 꼬리당 α=0.0125/6) — 양의 계수는 μ 를 반대로 밀었을 것이다. 그럼에도
        # 음수로 뒤집지 않은 이유는 **스케일 미측정**이다: 풀링 기울기 구간이 0 을 품고(1h
        # [-8.0e-05,+2.4e-05]) 그 단위는 R 이 아니라 가격분수라, R 로 옮기려면 다리별
        # risk_unit_fraction 분모가 필요한데 아카이브 표본에 그 값이 없다.
        # 증거 = pipeline/results/session_20260909_s10_rs_vs_leadlag.md.
        # (구 ``market_view.max_side_r`` / ``max_gross_r`` = 고정 2R/2R/3R 노출 예산은 S07 에서
        # 공동 배분으로 대체돼 **폐기**. 등록 안 된 키는 부팅 실패이므로 옛 파일은 여기서 잡힌다.)
        "allocation.conditional_tilt_r",
        SOURCE_RAW_RETENTION_DAYS_KEY,
    }
)
#: 은퇴한 다이얼 키 → 운영자에게 돌려줄 **이전 안내**. 등록 밖 키는 어차피 부팅 실패지만
#: (``not a registered numeric tuning key``), 단위가 바뀐 이전은 오타와 다르다 — 운영자가 값을
#: 그대로 새 키에 옮기면 3봉이 3초가 된다. 그래서 사유 대신 **환산식**을 돌려준다(U9-c).
RETIRED_NUMERIC_TUNING_KEYS = MappingProxyType(
    {
        "manage.min_bars_before_breakeven": (
            "manage.min_seconds_before_breakeven — 단위가 봉에서 초로 바뀌었다(U9-c). "
            "구 값 N 봉은 관리 cadence(M3, 180s) 기준 N*180 초다(구 기본 3봉 = 540)."
        ),
        "manage.add_confirm_window_bars": (
            "manage.add_confirm_window_seconds — 단위가 봉에서 초로 바뀌었다(U9-c). "
            "구 값 N 봉은 관리 cadence(M3, 180s) 기준 N*180 초다(구 기본 3봉 = 540)."
        ),
    }
)
NUMERIC_TUNING_BOUNDS = MappingProxyType(
    {
        # 원본 응답 보존기간(일). lower-EXCLUSIVE 라 0 은 거부된다 — 0 은 "쓰자마자 지운다"
        # 여서 보존정책이 아니라 수집 중단이고, 그런 의도라면 다이얼이 아니라 캡처 자체를 끔는
        # 결정이다. 상한 90 일 = 실측 증가속도(~378 MB/일)에서 ~34 GB 로, 그 위는 보존정책이
        # 아니라 무제한과 같다. 기본 7 은 그 상한의 13분의 1 이다.
        SOURCE_RAW_RETENTION_DAYS_KEY: (0.0, 90.0),
        # 분기시 쿨오프 창(초). 상한 60 = 1분 = "1분을 통째로 못 들어가면 게이트가 아니라 정책 변경"
        # 선이고, 현재 기본값 10 은 그 6분의 1 이다. lower-EXCLUSIVE 라 0 은 거부(위 주석 참조).
        "entry.quarter_cooloff_seconds": (0.0, 60.0),
        # reclaim 영역 스팬 배수. lower-EXCLUSIVE 라 1.0 은 거부된다 — 스팬이 정확히 1R 이면
        # 허용영역의 원단이 스톱에서 딱 1R 이라 확정 되돌파의 상위집합이 밴드로 붕괴한다
        # (영역 계약 자체가 사라짐). 상한 3 = "예산의 3 배 거리까지 체결을 허용" 선이고,
        # 그 위는 영역이 아니라 무제한이다. 기본 1.8 은 강등된 drift 상한에서 이어받은
        # UNMEASURED CARRY-OVER 다.
        ENTRY_RECLAIM_REGION_SPAN_MULT_KEY: (1.0, 3.0),
        # 연속 보류 상한(틱). lower-EXCLUSIVE 라 0 은 거부된다 — 0 은 "밴드 밖이면 즉시 포기"
        # 여서 07-28 이 세운 "지연하되 건너뛰지 않는다" 보류 계약 자체를 없앤다. 상한 60 =
        # 5분(entry tick 5s)이고, intent TTL 15분(180틱)보다 한참 짧아 그 위로는 다이얼이
        # 다시 무발동이 된다.
        # ⚠️ 이 범위는 "0 만 거부"가 아니다(quant S3-2 정정): 소비부가 ``int()`` 로 절삭한 뒤
        # 생성자가 ``>= 1`` 인 int 를 재검증하므로(``app/entry_execution`` band_drift_max_holds),
        # 범위 안이지만 절삭 결과가 0 이 되는 값(0.5, 0.9 …)도 **부팅에서 거부**된다. 즉 실효
        # 정의역은 [1, 60] 의 정수다.
        ENTRY_BAND_DRIFT_MAX_HOLDS_KEY: (0.0, 60.0),
        "manage.invalidation_decisive_atr_mult": (0.0, 5.0),
        "manage.invalidation_decisive_atr_mult_chop": (0.0, 5.0),
        # ── 08 관리층 다이얼 bounds (C6) ────────────────────────────────────────────────────────
        # bounds 는 lower-EXCLUSIVE ``(low, high]`` 라 **exact 0 은 항상 거부**된다(0 을 쓰려면 아주
        # 작은 양수). 여기 범위는 "명백한 오타" 차단선이고, 정합성(2차 방어)은 각 dataclass
        # ``__post_init__`` 이 계속 강제한다 — 범위는 통과해도 조합이 깨지면 **부팅 실패**다:
        #   * hold_full_health* / tp1_scaleout_base 는 dataclass 가 strictly < 1 을 요구하므로
        #     상한을 0.99 로 두어 레지스트리 범위가 dataclass 계약 안쪽에 있게 한다.
        #   * scalp_gamma > swing_gamma · trail_runner_slack_strong >= trail_runner_slack >= 1.0 ·
        #     tp1 min(0.3) <= base <= max(0.7) · pyramid retrace min < effective max(=min(선언,0.5))
        #     는 dataclass 가 검증한다(이 범위만 통과해도 조합이 어긋나면 안 뜬다).
        "manage.signal_exit_hold_full_health": (0.0, 0.99),
        "manage.signal_exit_hold_full_health_continuation": (0.0, 0.99),
        "manage.signal_exit_hold_full_health_mean_reversion": (0.0, 0.99),
        # 라쳇 민감도 지수. 1 = 선형, >1 = 첫 약화에 급하게 축소, <1 = 되돌림 관용. 10 = 사실상
        # 계단함수라 그 위는 오타로 본다.
        "manage.signal_exit_scalp_gamma": (0.0, 10.0),
        "manage.signal_exit_swing_gamma": (0.0, 10.0),
        # 가격 반납 램프(R 단위). 5R 반납을 기다리는 설정은 게이트를 사실상 끄는 것이라 상한으로 막는다.
        "manage.signal_exit_giveback_floor_r": (0.0, 5.0),
        "manage.signal_exit_giveback_span_top_r": (0.0, 10.0),
        # 트레일 ATR 노이즈 버퍼 배수(현재 0.5) + runner slack 2단(1.5 / 3.0). slack 은 dataclass 가
        # >= 1.0 을 강제하므로 1 미만 값은 부팅에서 거부된다(winner 트레일을 조이는 방향 금지).
        "manage.trail_atr_buffer_mult": (0.0, 5.0),
        "manage.trail_runner_slack": (0.0, 10.0),
        "manage.trail_runner_slack_strong": (0.0, 10.0),
        # 트레일 전용 earned-progress 바(R, 현재 0.2). 공용 proof 상수(0.5 — 피라미드·신호축소)와
        # 분리된 리스크-**감소** 전용 문턱이다. dataclass 가 ``<= min_proven_r`` 를 강제하므로
        # 0.5 를 넘기면 부팅에서 거부된다(보호 이동이 리스크 증가보다 늦게 열리는 역전 금지).
        "manage.trail_proof_r": (0.0, 0.5),
        # BREAKEVEN_EARNED 임계(R). 현재 1.0R.
        "manage.breakeven_earned_r": (0.0, 10.0),
        # BE 이전 최소 생존 **시간(초)** — 소비부에서 int() 로 절단한 뒤 관리 TF 로 봉을 파생한다
        # (현재 540s = M3 3봉). 상한은 구 100봉과 같은 span(100 × 180s = 18,000s)이라 등가 이전이다.
        "manage.min_seconds_before_breakeven": (0.0, 18_000.0),
        # TP1 기본 축소 비율(현재 0.5). dataclass 의 min(0.3)~max(0.7) 밖이면 부팅 실패.
        "manage.tp1_scaleout_base": (0.0, 0.99),
        # 불타기 발화 envelope. proof=증명 임계 R(현재 0.5) · max_adds=Turtle 유닛 상한(현재 3, 정수
        # 절단) · retrace 밴드(현재 0.2~0.5R) · min_room_atr=다음 배리어까지 필요한 runway(현재 1.0 ATR).
        #
        # retrace 상한의 범위가 0.5 인 이유(C6 REFUTE — 조용한 no-op 제거): 실효 상한은
        # ``AddConfig.effective_retrace_max_r = min(선언, lifecycle giveback cap 0.5)`` 이라 0.5 를
        # 넘겨 적어도 거동이 안 변한다("고쳤는데 안 바뀐다" = bootstrap 의 "never a silent clamp"
        # 서술과 모순). 선언 범위를 실효 범위와 같게 잘라 0.5 초과는 **부팅에서 거부**한다. 이 상한을
        # 진짜로 올리려면 giveback cap(=EXHAUSTION_GIVEBACK 발화선) 자체를 바꿔야 하며, 그건 다이얼이
        # 아니라 설계 변경이다.
        "manage.pyramid_proof_r": (0.0, 5.0),
        "manage.pyramid_max_adds": (0.0, 20.0),
        "manage.pyramid_retrace_min_r": (0.0, 5.0),
        "manage.pyramid_retrace_max_r": (0.0, 0.5),
        "manage.pyramid_min_room_atr": (0.0, 10.0),
        # secondary 유닛 상한(현재 3, 정수 절단). 상한 20 = pyramid_max_adds 와 같은 "이 값이면 캡이
        # 무의미" 선. 낮추는 방향(조이기)은 항상 허용된다.
        "manage.secondary_max_adds_per_position": (0.0, 20.0),
        # 확인 윈도(**초**, 현재 540 = M3 3봉, 정수 절단). 하한은 lower-EXCLUSIVE 라 0 은 거부되고
        # dataclass 가 "관리 봉 1개 이상"을 재검증한다(윈도 0 = 확인 자체를 끄는 것이라 금지).
        # 상한 3,600s = 60분 — 구 상한 20봉 @M3 와 같은 span 이고, 그 이상은 "확인"이 아니라
        # 오래된 기억이라 오타로 본다.
        "manage.add_confirm_window_seconds": (0.0, 3_600.0),
        # secondary 근접 핀(밴드폭 배수, 현재 1.0). lower-EXCLUSIVE 라 0 은 거부되고 dataclass 도
        # > 0 을 재검증한다 — 0 은 "밴드 밖이면 무조건 거부"라 밴드 경계 float 흔들림에 걸려 계열이
        # 사실상 꺼진다. 상한 10 = 밴드 10개 폭이면 핀이 무의미해지는 선(= 추격 무제한 복귀).
        "manage.secondary_max_chase_band_widths": (0.0, 10.0),
        # 구조 배리어 거부 익절의 승자 하한(현재 0.3R).
        "manage.profit_barrier_min_favorable_r": (0.0, 5.0),
        "manage.signal_baseline_window_hours": (1.0, 168.0),
        # 사이징 한도 bounds — 위로 열되(대표님 "키우고 싶다") 오타성 폭주는 막는 천장.
        # bounds 는 lower-EXCLUSIVE (low, high] 라 0 은 항상 거부된다.
        # 5.0 = 자본의 5배 명목가까지 허용(현재 1.0). 10x 레버리지 상한과 곱해도 청산버퍼 게이트가
        # 별도로 물리므로 여기서는 "명백한 오타(50)"만 차단한다.
        "risk.target_notional_fraction": (0.0, 5.0),
        # 단위 필드들은 dataclass 가 (0,1] 을 강제하므로 bounds 도 동일하게 둔다(이중 방어).
        "risk.max_total_margin_fraction": (0.0, 1.0),
        # 레그당 증거금 발자국. dataclass 가 (0, max_total_margin_fraction] 을 강제한다(이중 방어).
        "risk.per_leg_margin_fraction": (0.0, 1.0),
        # 트레이드당 리스크는 heat 캡 이하여야 하고(dataclass 강제) 1 미만이어야 한다. 0.5 는
        # "한 방에 자본 절반"이라 이미 비현실적 — 0.05 를 5 로 잘못 넣는 사고를 잡는 천장.
        "risk.max_trade_risk_fraction": (0.0, 0.5),
        "risk.max_portfolio_heat_fraction": (0.0, 1.0),
        "risk.max_cluster_heat_fraction": (0.0, 1.0),
        # 심볼당 명목가 배수(현재 2.0 = 200%). 단위 필드가 아니라 위로 열려 있다.
        "risk.max_symbol_notional_fraction": (0.0, 10.0),
        # 정수로 강제되지만 다이얼은 float 로 들어오므로 소비부에서 int() 변환한다.
        "risk.max_leverage": (0.0, 25.0),
        "risk.max_daily_loss_fraction": (0.0, 1.0),
        # 스타일별 기본 리스크(현재 scalp 0.005 / day 0.01 / swing 0.01). dataclass 가
        # style_base_r <= max_trade_risk_fraction 을 강제하므로 캡을 넘기면 부팅에서 거부된다.
        "risk.style_base_r_scalp": (0.0, 0.5),
        "risk.style_base_r_day": (0.0, 0.5),
        "risk.style_base_r_swing": (0.0, 0.5),
        # 최소 유의미 추매 비율. dataclass 가 (0,1] 을 강제하므로 bounds 도 동일(이중 방어). 1.0 =
        # "추매는 최소한 현재 포지션과 같은 크기여야 한다"(사실상 ADD 봉쇄)가 상한이다.
        "risk.min_add_fraction_of_open": (0.0, 1.0),
        # 경제적 최소 사이즈 비율. dataclass 는 [0,1](0=끔) 을 허용하지만 다이얼 파일로 0 을 넣어 끄는
        # 것은 막는다(lower-EXCLUSIVE) — 끄는 것은 정책 변경이라 코드 기본값에서만.
        "risk.min_size_fraction_of_intent": (0.0, 1.0),
        # 드리프트 상한. bounds 는 lower-EXCLUSIVE ``(low, high]`` 라 **1.0 은 거부**된다 — 정확히 1.0 은
        # "역방향 슬리피지 1틱도 불허" = 진입 레인 영구 폐쇄이므로 다이얼로 표현 가능해서는 안 된다.
        # 상한 2.0 = 예산의 2배 = "게이트가 무의미" 선(실측 최악 드리프트가 1.80x 였다). 두 경계 모두
        # ``RiskLimits.__post_init__`` 이 동일하게 재강제한다(이중화) — 여기는 다이얼 **파일**만 막고,
        # 직접 생성 경로는 dataclass 가 막는다. 조이는 방향(1.0 초과의 더 낮은 값)은 항상 허용.
        "risk.max_fill_risk_drift": (1.0, 2.0),
        # 보상/리스크 비 하한. lower-EXCLUSIVE 라 0 은 거부된다 — 0 은 게이트를 파일로 끄는 것이고,
        # 끄는 것은 정책 변경이라 코드 기본값에서만 한다(min_size_fraction_of_intent 와 같은 규약).
        # 상한 10 = "리스크의 10배를 못 벌면 안 한다" 선으로, 그 위는 사실상 진입 레인 폐쇄라
        # 다이얼로 표현 가능해서는 안 된다. dataclass 는 > 0 만 재강제한다(직접 생성 경로).
        "risk.min_reward_to_risk": (0.0, 10.0),
        "conditions.regime_adx_trend": (0.0, 100.0),
        "conditions.regime_adx_range": (0.0, 100.0),
        "conditions.regime_hurst_trend": (0.0, 1.0),
        "conditions.regime_hurst_range": (0.0, 1.0),
        "conditions.vol_shock_enter_pct": (0.0, 100.0),
        "conditions.vol_shock_exit_pct": (0.0, 100.0),
        "conditions.derivative_dislocation_enter": (0.0, 1.0),
        # Scan cadence must be positive; ceilings are generous sanity bounds (interval
        # up to 1h, one scan tick up to 10m) so a fat-fingered dial fails config
        # validation instead of freezing or thrashing the poller.
        APP_SCAN_INTERVAL_KEY: (0.0, 3600.0),
        APP_SCAN_TIMEOUT_KEY: (0.0, 600.0),
        # Scenario-watch cadence must be positive; ceiling matches the scan interval
        # sanity bound (up to 1h) so a fat-fingered dial fails config validation.
        APP_WATCH_INTERVAL_KEY: (0.0, 3600.0),
        # Entry/exit/kill/calibration cadences share the same positive-and-<=1h sanity bound
        # as the scan/watch intervals so a fat-fingered cadence fails config validation.
        APP_ENTRY_INTERVAL_KEY: (0.0, 3600.0),
        APP_EXIT_INTERVAL_KEY: (0.0, 3600.0),
        APP_MANAGE_INTERVAL_KEY: (0.0, 3600.0),
        APP_KILL_INTERVAL_KEY: (0.0, 3600.0),
        APP_CALIBRATION_INTERVAL_KEY: (0.0, 3600.0),
        # Exit-review cadence (same positive-and-<=1h sanity bound). A slow record-only lane.
        APP_EXIT_REVIEW_INTERVAL_KEY: (0.0, 3600.0),
        # Graduation proof cadence (same positive-and-<=1h sanity bound). A slow record-only lane.
        APP_GRADUATION_PROOF_INTERVAL_KEY: (0.0, 3600.0),
        # Exchange clock-offset refresh cadence (same positive-and-<=1h sanity bound).
        APP_CLOCK_INTERVAL_KEY: (0.0, 3600.0),
        # O6 macro-collector cadence (same positive-and-<=1h sanity bound). Slow lane; a
        # fat-fingered sub-second value would just hammer the vendor GETs, so it fails
        # config validation instead.
        APP_MACRO_INTERVAL_KEY: (0.0, 3600.0),
        # KILL-1 freq-kill ceilings (claims per ``KillPolicyTuning.window_minutes``, default 10m).
        # Integers arriving as floats — the consumer truncates with ``int()`` like the other count
        # dials (``manage.pyramid_max_adds`` / ``risk.max_leverage``). Each ceiling is the "이 값이면
        # 게이트가 무의미" line, not a policy: a dial above it would only disable that kill silently, so
        # it fails config validation instead. Lower is always allowed (tightening).
        #   * ENTRY: the DERIVED default is ``symbol_count x (1 + max_reentries_per_window)`` = 12 for
        #     the 6-symbol book (``infra/kill.derive_entry_rate_count``); the bound must sit ABOVE the
        #     structural normal maximum, since a bound below it is the very self-block this axis had
        #     (count=5 < 6 symbols). The 1000 ceiling is deliberate HEADROOM, not a target: a runaway
        #     claim-storm (6 symbols x one claim per 5s entry tick) would need ~14 minutes to reach it,
        #     i.e. it could no longer latch inside the 10-minute window at all — that is the "gate is
        #     meaningless" line, and it stays wide so a future larger symbol universe can still be
        #     dialled. Anything near it disables the axis; the live value is 12.
        #   * ADD: derived default 24, unchanged 100 ceiling (~4x).
        KILL_ENTRY_RATE_COUNT_KEY: (0.0, 1000.0),
        KILL_ADD_RATE_COUNT_KEY: (0.0, 100.0),
        # Fees must be positive; the 1% ceiling is a generous sanity bound (Binance VIP0
        # taker is 0.05%, far below) so a fat-fingered fee fails config validation instead
        # of silently draining the shadow ledger. A literal zero-fee run is set by direct
        # constructor injection in tests, not via config (0.0 is outside these bounds).
        EXECUTION_TAKER_FEE_KEY: (0.0, 0.01),
        EXECUTION_MAKER_FEE_KEY: (0.0, 0.01),
        # Latency slippage must be positive; the 100 bps ceiling is a generous sanity bound
        # (the conservative default is 1 bps, far below) so a fat-fingered value fails config
        # validation instead of silently modelling an implausible fill cost.
        EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY: (0.0, 100.0),
        # Passive resting 예산(초): 상한 900 = intent TTL(15분, entry/idempotency
        # ``_INTENT_FRESHNESS``)과 동일선 — 그보다 긴 예산은 resolver 의 잔여-TTL 게이트가
        # 전부 taker 로 강등시켜 다이얼이 무의미해지는 선이라 부팅에서 거부한다.
        EXECUTION_PASSIVE_MAX_WAIT_KEY: (0.0, 900.0),
        # 최소 스프레드 게이트(bps): lower-EXCLUSIVE 라 파일로 exact 0(무발동)은 못 넣는다 —
        # 무발동이 기본값이므로 키를 생략하면 된다. 상한 1000bps(10%)는 sanity 선.
        EXECUTION_PASSIVE_MIN_SPREAD_BPS_KEY: (0.0, 1000.0),
        # Collector poll 주기: worker cadence 공통 sanity 상한(1h)과 동일.
        EXECUTION_PASSIVE_POLL_INTERVAL_KEY: (0.0, 3600.0),
        # X7 취소크레딧 비율 ∈ (0,1): 앞선 큐의 취소 이탈 가정 — 1 이상은 큐를 음수로
        # 만드는 비물리 값이라 거부. exact 0(보수 기본)은 키 생략으로 표현한다.
        EXECUTION_PASSIVE_CANCELLATION_CREDIT_RATIO_KEY: (0.0, 1.0),
        # Venue notional cap must be positive; the 100M USDT ceiling is a generous sanity
        # bound for the placeholder single-tier bracket (default 1M, far below) so a
        # fat-fingered dial fails config validation instead of silently over-permitting size.
        VENUE_MAX_NOTIONAL_KEY: (0.0, 100_000_000.0),
        # Macro risk-score weights are SIGNED (crypto-direction sign baked in), so the bound is
        # symmetric [-1, 1]; the synthesizer clamps the composite to [-1, 1] regardless. The
        # neutral band is a |score| deadband in [0, 1]; the hold floor is an at/below-breakeven R
        # in [-1, 0] (never an unbounded negative — a deep loser is still flattened at time-stop).
        "macro.risk_weight_spy": (-1.0, 1.0),
        "macro.risk_weight_qqq": (-1.0, 1.0),
        "macro.risk_weight_uup": (-1.0, 1.0),
        "macro.risk_weight_tlt": (-1.0, 1.0),
        "macro.risk_weight_vixy": (-1.0, 1.0),
        "macro.risk_neutral_band": (0.0, 1.0),
        "macro.hold_floor_r": (-1.0, 0.0),
        # 조건부 tilt 스케일(R). 양방향 대칭이라 하한이 음수다 — 음의 계수는 "RS 상위가 오히려
        # 불리하다"는 **측정 결과**일 수 있고(평균회귀 가설), 그것을 표현 못 하는 다이얼은
        # 측정 결과를 못 싣는다. 폭 ±1R = 후보 1건의 기대 R 을 통째로 뒤집는 크기라 오타
        # 차단선으로만 쓴다(현재 기본 0.0). 공용 규약 ``(low, high]`` 아래서 0.0 은
        # -1.0 < 0.0 <= 1.0 이라 **유효**하다 — 다른 다이얼과 달리 0 을 거부하지 않는 것이
        # 맞다. 여기서 0 은 "그 축을 봉쇄"가 아니라 "그 축의 측정된 효과가 아직 0"이기 때문.
        "allocation.conditional_tilt_r": (-1.0, 1.0),
    }
)


@dataclass(frozen=True)
class RuntimeConfig:
    mode: RuntimeMode
    symbols: Tuple[str, ...] = CORE_SYMBOLS
    # 부팅 단언용 선언(boot.set_weapon_ids: expected ⊆ discovered) — 조립을 좁히지 **않는다**.
    # 좁히는 seam 은 build_runtime(strategy_ids=)뿐(2렌즈 A3: 동명이인 혼동 제거, 2026-08-02).
    expected_strategy_ids: Tuple[str, ...] = ()
    numeric_tuning: Mapping[str, float] = field(default_factory=dict)
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.mode, RuntimeMode):
            raise TypeError("mode must be a RuntimeMode")
        if self.version < 1:
            raise ValueError("config version must be positive")

        symbols = tuple(value.strip().upper() for value in self.symbols)
        if not symbols or any(not value for value in symbols):
            raise ValueError("symbols must be non-empty")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be unique")

        strategies = tuple(value.strip() for value in self.expected_strategy_ids)
        if any(not value for value in strategies):
            raise ValueError("strategy ids must be non-empty")
        if len(set(strategies)) != len(strategies):
            raise ValueError("strategy ids must be unique")

        tuning: dict[str, float] = {}
        for raw_key, raw_value in self.numeric_tuning.items():
            key = raw_key.strip().lower()
            if not key:
                raise ValueError("numeric tuning key must be non-empty")
            if key not in NUMERIC_TUNING_KEYS:
                migration = RETIRED_NUMERIC_TUNING_KEYS.get(key)
                if migration is not None:
                    raise ValueError(
                        f"retired numeric tuning key: {raw_key} -> use {migration}"
                    )
                raise ValueError(f"not a registered numeric tuning key: {raw_key}")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise TypeError(f"numeric tuning value must be numeric: {raw_key}")
            value = float(raw_value)
            if not math.isfinite(value):
                raise ValueError(f"numeric tuning value must be finite: {raw_key}")
            lower, upper = NUMERIC_TUNING_BOUNDS[key]
            if not lower < value <= upper:
                raise ValueError(f"numeric tuning value outside registered bounds: {raw_key}")
            tuning[key] = value

        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "expected_strategy_ids", strategies)
        object.__setattr__(self, "numeric_tuning", MappingProxyType(tuning))

    @property
    def digest(self) -> str:
        payload = {
            "mode": self.mode.value,
            "symbols": self.symbols,
            "strategy_ids": self.expected_strategy_ids,  # digest 키는 저장물 호환 유지
            "numeric_tuning": dict(self.numeric_tuning),
            "version": self.version,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()


# 운영자 튜닝 파일 (대표님 2026-07-26 "env 에서 수치값 설정하게 할 수 있나").
# 정책: V3 는 파이프라인 env 토글을 만들지 않는다(구조확정). 대신 **등록된 typed 다이얼**을 담는
# JSON 파일 하나를 운영자 표면으로 둔다 — 키·범위는 위 레지스트리가 소유하고, 파일은 값만 덮어쓴다.
#   * 파일이 없으면 → 빈 튜닝 → 전 소비자가 자기 기본값 사용(현재 라이브 상태와 byte-identical).
#   * 등록 안 된 키·범위 밖 값 → **부팅 실패**(조용한 무시·클램프 없음). 오타로 사이즈가 10배
#     나가는 사고를 기동 시점에 잡는다.
RUNTIME_TUNING_FILENAME = "runtime_tuning.json"


def load_numeric_tuning(config_dir) -> Mapping[str, float]:
    """``config/runtime_tuning.json`` 을 읽어 numeric_tuning 매핑으로 돌려준다(없으면 빈 매핑).

    반환값은 그대로 ``RuntimeConfig(numeric_tuning=...)`` 에 넣으면 되고, 키/범위 검증은
    ``RuntimeConfig.__post_init__`` 이 수행한다(검증 SSOT 이원화 금지 — 여기서 다시 검사하지 않는다).
    파일이 깨졌으면 그대로 예외를 올린다: 잘못된 튜닝으로 조용히 기동하는 것보다 안 뜨는 게 안전하다.
    """
    from pathlib import Path

    path = Path(config_dir) / RUNTIME_TUNING_FILENAME
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"{RUNTIME_TUNING_FILENAME} must contain a JSON object")
    # ``_`` 로 시작하는 키는 주석용으로 허용하고 버린다(JSON 에 주석이 없으므로).
    return {k: v for k, v in payload.items() if not str(k).startswith("_")}
