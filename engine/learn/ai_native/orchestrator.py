"""IMP-208 — AINative Orchestrator.

bot.py 가 호출할 단일 진입점. 5개 모듈(MarketScenarioAnalyzer / TriggerScorer /
ContextBuilder / LLMReviewer / ActionExecutor) 을 한 흐름으로 묶음.

흐름:
    1. 백그라운드 worker — 5~15분마다 MarketScenarioAnalyzer.refresh()
    2. bot.py monitor 루프에서 evaluate_position(position, snapshot, events) 호출
    3. TriggerScorer → should_call_llm 결정
    4. 발동 시: ContextBuilder → dual_review → ActionExecutor → ActionResult
    5. 카운터 / journal 자동 기록

원칙:
- 미활성 시 (`CRYPTO_AI_NATIVE_ENABLED=0`) 모든 진입 함수 no-op (None 반환)
- 백그라운드 worker 는 daemon thread — bot 종료 시 자동 정리
- 어느 단계든 실패 → 로그 + None — 거래 멈춤 X
- ``CRYPTO_AINC_DRY_RUN=1`` 시 ActionExecutor 가 자체 처리 (broker 호출 X)
"""
from __future__ import annotations

import logging
import math
import os
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from engine.learn.ai_native.action_executor import ActionExecutor, ActionResult
from engine.learn.ai_native.event_collector import PositionView, collect_events, heartbeat_30m_sec
from engine.learn.ai_native.llm_reviewer import dual_review
from engine.learn.ai_native.scenario_analyzer import MarketScenarioAnalyzer
from engine.learn.ai_native.schemas import (
    LLMReviewRequest,
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
)
from engine.learn.ai_native.trigger_scorer import TriggerEvent, TriggerScorer
from trade.learn.response_log import load_recent_responses

# ai_native_enabled 는 trade.learn.feedback.weighted_aggregator 에서 지연 import 한다
# (Wave 4 L-B): weighted_aggregator → schemas → ai_native.__init__ → orchestrator 로 이어지는
# 패키지 로드시 순환을 끊기 위해 함수 지역 import 로 둔다.


def _trend_reversal_enabled() -> bool:
    """AB-0020: 추세전환 분류 + 트리거 emit 실행 여부. default ON(R9 2026-06-23, 대표님 도리:
    observe/enforce mode 토글 제거 → enabled=live, 분류·journal·LLM 리뷰 트리거 emit 통합).
    추세전환 트리거 = LLM 리뷰 유발(결정론 강제청산 아님, LLM 제안+safety clamp). 대표님 /goal
    "단기추세전환이면 단타 주의"가 설계 의도 = 검증설계 live. off(env=0)=rollback(분류·emit 안 함)."""
    return os.environ.get("CRYPTO_TREND_REVERSAL_ENABLED", "1").strip().lower() not in (
        "0", "", "false", "no", "off",
    )


def _time_stop_trigger_enabled() -> bool:
    """2026-06-11: 시간청산 임박 시 LLM 선제 리뷰 트리거. default ON.

    보유가 max_hold 의 frac 이상이면 결정론 time-stop 청산 *전에* LLM 을 리뷰시켜,
    상황 판단 후 EXTEND_HORIZON(swing 승격)으로 홀딩하게 한다(주인님 요청).

    ⚠️ **손실/이익 무관 전 포지션 트리거** (주인님 교정 2026-06-11): "물렸다가 반등 직전
    시간청산"이 최악이므로 **손실 중 포지션이야말로 LLM 이 가장 봐야 할 케이스**다. 손실
    포지션을 제외하지 않는다. '손실 버티기 금지'(feedback_high_return)는 여기서 *제외*가
    아니라 다음 3중 바운드로 보장된다: ①SL 여전히 활성(하방 bounded, 반등 없으면 SL 청산)
    ②no-retreat(LLM 이 SL 후퇴 불가 = 무지성 버티기 차단) ③swing 천장 max_hold 1440(무한연장 불가).
    트리거는 LLM 리뷰만 유발 — 실제 연장은 EXTEND_HORIZON 이 sanitize/risk/kill gauntlet 통과 시에만.
    롤백 =0 → 트리거 미발화(기존 동작, 청산 그대로).
    """
    return os.environ.get("CRYPTO_AINC_TIME_STOP_TRIGGER_ENABLED", "1").strip().lower() not in (
        "0", "", "false", "no", "off",
    )


def _time_stop_trigger_frac() -> float:
    """max_hold 대비 보유 비율 임계(이 이상이면 임박). default 0.8 — 7B 레이턴시 race 회피용 조기 트리거."""
    try:
        v = float(os.environ.get("CRYPTO_AINC_TIME_STOP_TRIGGER_FRAC", "0.8"))
        return v if 0.0 < v <= 1.0 else 0.8
    except (TypeError, ValueError):
        return 0.8


def _scenario_force_refresh_enabled() -> bool:
    """AB-0021: 급변/이벤트 시 시장 시나리오 즉시 재분석(worker 조기 기상). default ON.

    refresh() 가 min-interval(CRYPTO_AINC_SCENARIO_MIN_REFRESH_SEC, 기본 60s)로
    self-throttle → 폭주 안전. 롤백 =0 시 worker 정기 주기(600s)만.
    """
    return os.environ.get("CRYPTO_SCENARIO_FORCE_REFRESH_ENABLED", "1").strip().lower() not in (
        "0", "", "false", "no", "off",
    )


def _trend_reversal_min_emit_sec() -> float:
    """AB-0020 (Codex S2): 동일 reversal 의 enforce 재발화 최소 간격(초). default 300.

    같은 (horizon,direction,kind) reversal 이 지속되면 이 간격 내 재발화 억제 → 30초
    cooldown 만으로 LLM 폭주하던 것 차단. fingerprint 변하면 즉시 재발화.
    R9(2026-06-23) Codex S3: 비유한/음수 → default(0 이하 clamp — dedup 무력화 방지).
    """
    try:
        v = float(os.environ.get("CRYPTO_TREND_REVERSAL_MIN_EMIT_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0
    return v if (math.isfinite(v) and v >= 0.0) else 300.0

logger = logging.getLogger("crypto.engine.learn.ai_native.orchestrator")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def scenario_worker_interval_sec() -> int:
    # AB-0022: 주인님 설계 "30분마다 심층분석". G-FORCEREFRESH(AB-0021)가 급변/구조전환
    # 시 즉시 재분석하므로 정기 주기는 30분으로 길게(쿼터 절약) + 이벤트 드리븐 결합.
    try:
        return max(30, int(os.environ.get("CRYPTO_AINC_SCENARIO_WORKER_SEC", "1800")))
    except (TypeError, ValueError):
        return 1800


def position_mgr_hook_enabled() -> bool:
    """position_monitor 안의 evaluate_position hook 활성 여부."""
    return os.environ.get("CRYPTO_AINC_POSITION_MGR_HOOK", "1").strip() not in (
        "", "0", "false", "False", "no", "off",
    )


def _orch_r_use_initial_sl() -> bool:
    """IMP-296: orchestrator R 분모를 initial_stop_loss 로 (canonical). default ON.
    =0 시 구 동작(current stop_loss 분모)."""
    return os.environ.get("CRYPTO_ORCH_R_USE_INITIAL_SL", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


# 결정-피드백 작업기억(LLMReviewRequest.history)에서 제외할 plumbing/조인키.
# symbol=현재 포지션과 중복 / pair_id·decision_id=불투명 조인키(시장신호 아님, 작은 ollama 잡음)
# / details=free-form blob(프롬프트 비대화 위험). None 값과 함께 드롭 → 결정-관련 필드만 주입.
_HISTORY_DROP_KEYS: frozenset = frozenset({"symbol", "pair_id", "decision_id", "details"})


def _history_limit() -> int:
    """결정-피드백 작업기억(LLMReviewRequest.history) 주입 건수. default 3.

    response_log 의 직전 N개 대응(BE-R/트레일/TIME_STOP/TP/LLM액션)을 최근순으로 LLM
    프롬프트 'RECENT DECISION HISTORY' 슬롯에 주입 → dlPFC reward-guided working memory
    (직전 결정 참조, brain-design). record_response 의 역(read) = load_recent_responses.
    - 0 = OFF(history=[] → 기존 동작 byte-identical 롤백; single change=rollback plan).
    - R9(2026-06-23): compact 프롬프트(IMP-370) 제거 → history 항상 렌더(full 단일화).
    """
    try:
        return max(0, int(os.environ.get("CRYPTO_AINC_HISTORY_LIMIT", "3")))
    except (TypeError, ValueError):
        return 3


def _news_context_enabled() -> bool:
    """뉴스 통합 N2: 관리 LLM 프롬프트에 뉴스 주입 여부. default ON.

    ON 이면 snapshot.news(N1 이 채운 것 재사용 — 추가 fetch 0)를 LLMReviewRequest.news 로 주입 →
    프롬프트에 UNTRUSTED 라벨로 렌더. OFF 면 news=[] → 기존 동작 byte-identical(single change=rollback).
    효과 관측은 회고(M4)가 'LLM 이 뉴스 보고 무슨 결정'을 채점 → 근거+Codex+승인 후에만 enforce.
    """
    return os.environ.get("CRYPTO_AINC_NEWS_CONTEXT_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on")


def _news_limit() -> int:
    try:
        return max(0, int(os.environ.get("CRYPTO_AINC_NEWS_LIMIT", "5")))
    except (TypeError, ValueError):
        return 5


# 뉴스 compact dict 에서 LLM 프롬프트에 실을 키(url 제외 — 인젝션·토큰 절약).
_NEWS_CONTEXT_KEYS = ("ts", "source", "provider", "headline", "summary", "symbols")


# ── P3 (2026-06-12): 비동기 제안 staleness window env화 + 진단 계측 ───────────
# 라이브 진단(2026-06-12): 관리 7b 호출이 단일 ollama 경합으로 45s 타임아웃(25/25) →
# 제안이 아예 미생성 → 33h+ 0액션. + pop staleness 15s 가 2차 게이트. 그동안 모든 단계가
# silent(DEBUG/없음)라 라이브서 근본을 못 봤음 → 아래 진단 계측으로 단계별 가시화.
_LEGACY_PROPOSAL_MAX_AGE_SEC = 15.0


def _proposal_max_age_sec() -> float:
    """비동기 제안 stale-drop 임계(초). default 15(=byte-identical 레거시).

    ollama-7b 관리 latency(라이브 warm 11s, 경합 시 더 김)를 고려해 7b 운영 시 45~60s 로
    넓힐 수 있다. 단 widen = '오래된 LLM 판단을 현재가에 적용' 위험 → apply 직전 가격 재검증
    (apply_proposal._stale_price_drop_reason)이 widen 시에만 활성화돼 stale-price 청산을 차단한다(S1).
    0/음수/파싱실패 → 레거시 15 로 안전 복귀. 롤백 = 미설정/15 → 기존 동작 byte-identical.
    """
    try:
        v = float(os.environ.get("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", str(_LEGACY_PROPOSAL_MAX_AGE_SEC)))
        return v if v > 0 else _LEGACY_PROPOSAL_MAX_AGE_SEC
    except (TypeError, ValueError):
        return _LEGACY_PROPOSAL_MAX_AGE_SEC


def _proposal_price_drift_cap() -> float:
    """widen 된 staleness window 에서 propose-시점가 대비 apply-시점가 허용 drift(비율).

    default 0.005(0.5%). 0 = drift 검증 비활성(가격 미상만 차단). propose 시점 LLM 판단이
    apply 시점 현재가와 이 이상 벌어지면 제안을 drop(stale-price SL/TP/exit 차단, Codex S1).
    """
    try:
        v = float(os.environ.get("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", "0.005"))
        return v if v >= 0 else 0.005
    except (TypeError, ValueError):
        return 0.005


def _diag_interval_sec() -> float:
    """진단 롤업 INFO 출력 주기(초). default 300(5분). 0 = 비활성."""
    try:
        return float(os.environ.get("CRYPTO_AINC_DIAG_INTERVAL_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0


class _OrchestratorDiag:
    """AI Native 관리 파이프라인 단계별 진단 카운터 (record-only·thread-safe).

    propose→trigger→LLM→stale-gate→apply 흐름의 각 분기를 카운트해 주기적으로 INFO 롤업.
    그동안 silent(DEBUG/무로그)이던 단계(no-LLM skip·LLM fallback·stale-drop)를 라이브서
    한 줄로 가시화 → '왜 액션 0인가'를 재시작 후 로그로 확정. 주문/실행에 무영향(순수 계측)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._lat_sum = 0.0
        self._lat_max = 0.0
        self._lat_n = 0
        self._last_emit = time.monotonic()

    def inc(self, key: str, n: int = 1) -> None:
        try:
            with self._lock:
                self._counts[key] = self._counts.get(key, 0) + n
        except Exception:  # noqa: BLE001 — 계측 실패가 거래 흐름을 깨지 않게
            pass

    def record_latency(self, ms: Any) -> None:
        try:
            v = float(ms)
        except (TypeError, ValueError):
            return
        if v <= 0:
            return
        with self._lock:
            self._lat_sum += v
            self._lat_n += 1
            if v > self._lat_max:
                self._lat_max = v

    def maybe_emit(self) -> None:
        """주기 경과 시 윈도우 카운트를 INFO 로 출력하고 리셋(rolling window)."""
        interval = _diag_interval_sec()
        if interval <= 0:
            return
        now = time.monotonic()
        with self._lock:
            if now - self._last_emit < interval:
                return
            counts = dict(self._counts)
            lat_n, lat_sum, lat_max = self._lat_n, self._lat_sum, self._lat_max
            window = now - self._last_emit
            self._counts.clear()
            self._lat_sum = self._lat_max = 0.0
            self._lat_n = 0
            self._last_emit = now
        if not counts and lat_n == 0:
            return
        avg = (lat_sum / lat_n) if lat_n else 0.0
        logger.info(
            "[ainc-diag] window=%.0fs propose=%d no_llm=%d generated=%d fallback=%d "
            "stale_age=%d stale_opened=%d stale_price=%d applied=%d | mgmt_lat avg=%.0fms max=%.0fms n=%d",
            window,
            counts.get("propose", 0), counts.get("no_llm_skip", 0),
            counts.get("proposal_generated", 0), counts.get("proposal_fallback", 0),
            counts.get("stale_age_drop", 0), counts.get("stale_opened_at_drop", 0),
            counts.get("stale_price_drop", 0), counts.get("applied", 0),
            avg, lat_max, lat_n,
        )


# ── 메인 클래스 ─────────────────────────────────────────────────────────────


class AINativeOrchestrator:
    """모듈 통합 + bot.py 진입점."""

    def __init__(
        self,
        broker,
        *,
        analyzer: Optional[MarketScenarioAnalyzer] = None,
        trigger_scorer: Optional[TriggerScorer] = None,
        executor: Optional[ActionExecutor] = None,
        kill_switch_check: Optional[Callable[[str], bool]] = None,
        notifier: Optional[Any] = None,
        risk_engine: Optional[Any] = None,
        trade_logger: Optional[Any] = None,
    ):
        self._broker = broker
        self._analyzer = analyzer or MarketScenarioAnalyzer()
        self._scorer = trigger_scorer or TriggerScorer()
        self._executor = executor or ActionExecutor(
            broker,
            kill_switch_check=kill_switch_check,
            risk_engine=risk_engine,
            trade_logger=trade_logger,
        )
        self._notifier = notifier  # TelegramNotifier (선택). None 이면 알림 skip

        # 백그라운드 worker 상태
        self._worker_thread: Optional[threading.Thread] = None
        self._worker_stop = threading.Event()
        self._force_refresh = threading.Event()  # AB-0021: 이벤트 기반 즉시 재분석 신호

        # 포지션별 last_llm_call_ts (heartbeat 계산용)
        self._last_llm_ts: dict[tuple[str, str], datetime] = {}
        self._last_obi_sign: dict[str, int] = {}
        self._last_milestone_r: dict[tuple[str, str], float] = {}
        # AB-0020 (Codex S2): enforce 반복 발화 억제 — (symbol,side)→(fingerprint, ts)
        self._last_reversal_emit: dict[tuple[str, str], tuple[tuple, datetime]] = {}
        # IMP-330: 비동기 LLM 평가 worker — propose(트리거+dual_review)를 monitor 빠른
        # 루프에서 분리. monitor enqueue(non-blocking) → worker propose → result,
        # monitor 가 pop_ready_proposal + apply_proposal(stale 검증)로 적용.
        self._eval_queue: "queue.Queue" = queue.Queue(maxsize=64)
        self._eval_results: dict[tuple[str, str], tuple] = {}
        self._eval_results_lock = threading.Lock()
        self._eval_worker_thread: Optional[threading.Thread] = None
        self._eval_worker_stop = threading.Event()
        # P3 (2026-06-12): 관리 파이프라인 단계별 진단 계측(record-only). 근본확정·복구검증용.
        self._diag = _OrchestratorDiag()

    # ── 백그라운드 worker ─────────────────────────────────────────────────
    def start_background(
        self,
        quant_inputs_provider: Callable[[], dict[str, Any]],
    ) -> None:
        """ScenarioAnalyzer 백그라운드 worker 시작.

        Args:
            quant_inputs_provider: 매 cycle 호출되는 callable. ``collect_inputs(...)``
                결과 dict 를 리턴해야 함. bot.py 에서 최근 snapshots/macro 제공.
        """
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_stop.clear()

        def _loop():
            interval = scenario_worker_interval_sec()
            logger.info("[orchestrator] scenario worker started interval=%ds", interval)
            while not self._worker_stop.is_set():
                # AB-0021: refresh 직전에 pending 신호 소비(clear-before-work) — refresh 중
                # 도착한 force 요청은 set 유지되어 아래 대기에서 잡힘(유실 방지, Codex S2).
                self._force_refresh.clear()
                try:
                    from trade.learn.feedback.weighted_aggregator import ai_native_enabled
                    if ai_native_enabled():
                        inputs = quant_inputs_provider()
                        if inputs:
                            self._analyzer.refresh(inputs)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[orchestrator] scenario worker cycle fail: %s", exc)
                # interval 대기 — force_refresh 시 조기 기상. 단 min-interval 안이면 refresh()가
                # 캐시만 반환(유실)하므로 실제 refresh 가능 시점(eta)까지 sleep 후 기상.
                waited = 0.0
                while waited < interval and not self._worker_stop.is_set():
                    if self._force_refresh.wait(timeout=1.0):
                        eta = self._analyzer.seconds_until_refresh_allowed()
                        slept = 0.0
                        while slept < eta and not self._worker_stop.is_set():
                            time.sleep(1.0)
                            slept += 1.0
                        logger.info(
                            "[orchestrator] scenario force-refresh — 이벤트 즉시 재분석(eta=%.0fs)", eta,
                        )
                        break  # → top: clear + 실제 refresh
                    waited += 1.0
            logger.info("[orchestrator] scenario worker stopped")

        self._worker_thread = threading.Thread(target=_loop, name="ainc-scenario", daemon=True)
        self._worker_thread.start()

    def request_scenario_refresh(self, reason: str = "") -> None:
        """AB-0021: 이벤트 기반 즉시 시장 재분석 요청 — scenario worker 조기 기상.

        무거운 LLM 호출은 worker 스레드에 유지(논블로킹). refresh() 가 min-interval
        self-throttle → 폭주 안전. worker 미가동/flag OFF 면 no-op.
        """
        if not _scenario_force_refresh_enabled():
            return
        self._force_refresh.set()
        if reason:
            logger.debug("[orchestrator] scenario force-refresh requested: %s", reason)

    def stop_background(self, timeout: float = 5.0) -> None:
        if self._worker_thread is None:
            return
        self._worker_stop.set()
        self._worker_thread.join(timeout=timeout)
        self._worker_thread = None

    # ── IMP-330: 비동기 LLM 평가 worker (propose 를 monitor 빠른 루프에서 분리) ──
    def start_eval_worker(self) -> None:
        """propose(LLM dual_review) 전용 worker thread 시작. monitor 빠른 루프와 분리해
        SL/TP 집행이 LLM 동기 대기에 막히지 않게 한다."""
        if self._eval_worker_thread is not None and self._eval_worker_thread.is_alive():
            return
        self._eval_worker_stop.clear()

        def _loop():
            logger.info("[orchestrator] eval worker started (async propose)")
            while not self._eval_worker_stop.is_set():
                try:
                    position, kwargs, _enqueued_at = self._eval_queue.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    response = self.propose_position_action(position, **kwargs)
                    if response is not None:
                        symbol = str(getattr(position, "symbol", "") or "")
                        _s = getattr(position, "side", "")
                        side = (_s.value if hasattr(_s, "value") else str(_s)).upper()
                        with self._eval_results_lock:
                            # IMP-330 S1-2: 완료 시각이 아닌 enqueue 시각 저장 → 큐 backlog 시
                            # 옛 snapshot 으로 만든 제안이 "방금 완료"로 통과하는 것 방지(신선도).
                            self._eval_results[(symbol, side)] = (
                                response, getattr(position, "opened_at", None), _enqueued_at,
                            )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[orchestrator] eval worker propose fail: %s", exc)
            logger.info("[orchestrator] eval worker stopped")

        self._eval_worker_thread = threading.Thread(
            target=_loop, name="ainc-eval", daemon=True,
        )
        self._eval_worker_thread.start()

    def stop_eval_worker(self, timeout: float = 5.0) -> None:
        if self._eval_worker_thread is None:
            return
        self._eval_worker_stop.set()
        self._eval_worker_thread.join(timeout=timeout)
        self._eval_worker_thread = None

    def enqueue_position_eval(self, position: Any, **kwargs: Any) -> bool:
        """monitor 빠른 루프가 호출: propose task 를 worker queue 에 non-blocking push.
        큐 full 이면 drop(이번 tick skip → 다음 tick 재시도). SL 집행을 막지 않는다."""
        try:
            self._eval_queue.put_nowait((position, kwargs, time.time()))
            return True
        except queue.Full:
            return False

    def pop_ready_proposal(
        self, symbol: str, side: str, position: Any = None, *, max_age_sec: Optional[float] = None,
    ) -> Optional["LLMReviewResponse"]:
        """worker 가 생성한 제안을 1회성으로 꺼낸다. stale 시 drop:
        ① enqueue 후 max_age_sec 초과(S1-2: 완료 아닌 enqueue 시각=데이터 신선도)
        ② position.opened_at 이 worker 캡처 시점과 불일치(재진입/다른 포지션) → 옛 제안을
        새 포지션에 적용하는 사고 차단(IMP-330 stale guard, codex S1).

        P3 (2026-06-12): max_age_sec=None 이면 env(CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC, default 15)
        에서 해소 → 명시 인자(테스트)는 그대로 우선. stale-drop 을 diag 로 계측(그동안 silent)."""
        with self._eval_results_lock:
            item = self._eval_results.pop((symbol, side), None)
        if item is None:
            return None
        response, captured_opened_at, enqueued_at = item
        eff_max_age = max_age_sec if max_age_sec is not None else _proposal_max_age_sec()
        # IMP-330 S1-2: enqueue 후 경과 기준(완료 시각 아님) → backlog stale 데이터 차단.
        if time.time() - enqueued_at > eff_max_age:
            self._diag.inc("stale_age_drop")
            return None
        if position is not None and captured_opened_at is not None:
            if getattr(position, "opened_at", None) != captured_opened_at:
                self._diag.inc("stale_opened_at_drop")
                return None  # 재진입/다른 포지션 — stale, 적용 안 함
        return response

    def get_current_context(self) -> MarketContext:
        return self._analyzer.get_current()

    # ── 포지션 평가 진입점 ────────────────────────────────────────────────
    def evaluate_position(self, position: Any, **kwargs: Any) -> Optional[ActionResult]:
        """동기 경로: propose(트리거+LLM) + apply(execute). 기존 호출부 보존.

        IMP-330: 비동기는 monitor 가 propose_position_action(worker thread)와
        apply_proposal(빠른 루프 stale 검증 후)을 분리 호출 → SL/TP 집행이 LLM 동기
        대기에 막히지 않는다. 이 래퍼는 둘을 순차로 호출(동작 무변경).
        """
        response = self.propose_position_action(position, **kwargs)
        if response is None:
            return None
        # current_price(검증된 live mark)를 SL wrong-side 가드로 전달(propose 와 동일 kwargs 소스).
        return self.apply_proposal(
            response, position, current_price=kwargs.get("current_price")
        )

    def _classify_reversal(self, snapshot: Any) -> Optional[Any]:
        """AB-0020: snapshot 캔들 → TrendReversalReport. snapshot 없거나 실패 시 None.

        순수 분류기(engine.observe.analysis.trend_reversal) — 부작용 없음. lazy import.
        """
        if snapshot is None:
            return None
        try:
            from engine.observe.analysis.trend_reversal import classify_trend_reversal
            return classify_trend_reversal(
                candles_5m=getattr(snapshot, "candles_5m", None),
                candles_15m=getattr(snapshot, "candles_15m", None),
                candles_1h=getattr(snapshot, "candles_1h", None),
                candles_4h=getattr(snapshot, "candles_4h", None),
                candles_1d=getattr(snapshot, "candles_1d", None),
            )
        except (NameError, AttributeError, ImportError, TypeError, KeyError) as exc:
            # 코드버그(trend_reversal rename→ImportError, classify 계약 드리프트→AttributeError
            # 등)는 ERROR 로 명시 표면화(0-A·per-case). classify_trend_reversal 은 데이터 부족
            # TF 를 'if not candles: continue' 로 내부 skip(예외 X)하므로 이 except 엔 코드버그만
            # 도달 = silent None → AB-0020/0021 동적시나리오 트리거가 영영 미발화(keystone 분류기
            # 사망)되던 것 가시화. re-raise 는 안 함(per-case): 본 메서드는 position-mgmt
            # (propose_position_action) 경로라 re-raise 가 monitor tick/exits 를 위협할 수 있어,
            # 안전한 None(=전환 미감지) 동작을 보존하는 loud-graceful.
            logger.error("[trend_reversal] CODE BUG (not data) — scenario trigger disabled: %s", exc)
            return None
        except Exception as exc:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 None(전환 미감지)
            logger.debug("[trend_reversal] classify fail: %s", exc)
            return None

    def propose_position_action(
        self,
        position: Any,
        *,
        snapshot: Any = None,
        multi_tf_state: Optional[dict[str, TFState]] = None,
        micro: Optional[MicroSnapshot] = None,
        atr_history: Optional[list[float]] = None,
        last_atr: Optional[float] = None,
        volume_history: Optional[list[float]] = None,
        last_volume: Optional[float] = None,
        oi_change_pct_5m: Optional[float] = None,
        rsi_5m: Optional[float] = None,
        ema_cross_5m: bool = False,
        macd_divergence: bool = False,
        same_dir_signal_score: Optional[int] = None,
        opposite_signal_score: Optional[int] = None,
        same_dir_signal_age_sec: Optional[float] = None,
        opposite_signal_age_sec: Optional[float] = None,
        recent_liquidation_usd_long: Optional[float] = None,
        recent_liquidation_usd_short: Optional[float] = None,
        obi: Optional[float] = None,
        fomc_minutes_until: Optional[float] = None,
        btc_dom_changed: bool = False,
        current_price: Optional[float] = None,
    ) -> Optional["LLMReviewResponse"]:
        """IMP-330 propose 단계: 트리거 점수 → LLM Dual review. execute 는 하지 않고
        LLMReviewResponse(제안)만 반환한다(비동기 worker 가 호출). 미활성/트리거 미달/
        LLM 실패 시 None.
        """
        from trade.learn.feedback.weighted_aggregator import ai_native_enabled
        if not ai_native_enabled():
            return None

        symbol = str(getattr(position, "symbol", "") or "")
        side_attr = getattr(position, "side", "")
        side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
        if not symbol or not side:
            return None

        # P3 진단: propose 진입 카운트 + 주기 롤업(record-only).
        self._diag.inc("propose")
        self._diag.maybe_emit()

        key = (symbol, side)
        now = datetime.now(timezone.utc)
        last_call_ts = self._last_llm_ts.get(key)
        last_call_sec = (now - last_call_ts).total_seconds() if last_call_ts else None
        if last_call_ts is None and getattr(position, "opened_at", None) is not None:
            last_call_sec = float(heartbeat_30m_sec())

        # PositionView for event_collector
        entry = float(getattr(position, "entry_price", 0.0) or 0.0)
        # IMP(2026-06-01 S1 fix): 주입된 검증 현재가(lastPrice) 우선 — Position 에 mark_price
        # 필드가 없어 기존엔 항상 entry fallback(r_multiple=0 → LLM 이 모든 포지션을 본절로 봐
        # TIGHTEN/TRAIL 안 함). monitor 가 resolve_trigger_price 결과를 current_price 로 전달.
        current = float(current_price or 0.0)
        if current <= 0:
            current = float(getattr(position, "mark_price", 0.0) or 0.0)
        if current <= 0:
            current = entry
        sl = float(getattr(position, "stop_loss", entry) or entry)
        r_multiple = self._compute_r_multiple(position, current)
        last_milestone = self._last_milestone_r.get(key)
        view = PositionView(
            symbol=symbol,
            side=side,
            entry=entry,
            current=current,
            sl=sl,
            r_multiple=r_multiple,
            last_llm_call_seconds_ago=last_call_sec,
            last_milestone_r=last_milestone,
            last_obi_sign=self._last_obi_sign.get(symbol, 0),
        )

        # 1) 이벤트 수집
        events = collect_events(
            view,
            atr_history=atr_history, last_atr=last_atr,
            volume_history=volume_history, last_volume=last_volume,
            oi_change_pct_5m=oi_change_pct_5m,
            rsi_5m=rsi_5m,
            ema_cross_5m=ema_cross_5m,
            macd_divergence=macd_divergence,
            same_dir_signal_score=same_dir_signal_score,
            opposite_signal_score=opposite_signal_score,
            same_dir_signal_age_sec=same_dir_signal_age_sec,
            opposite_signal_age_sec=opposite_signal_age_sec,
            recent_liquidation_usd_long=recent_liquidation_usd_long,
            recent_liquidation_usd_short=recent_liquidation_usd_short,
            obi=obi,
            fomc_minutes_until=fomc_minutes_until,
            btc_dom_changed=btc_dom_changed,
        )

        # 시간청산 임박 트리거 (2026-06-11): 보유가 max_hold 임박이면 손실/이익 무관 LLM 선제 리뷰.
        # 결정론 time-stop 청산 전에 LLM 이 EXTEND_HORIZON 으로 상황 판단 홀딩 가능(주인님 요청).
        # ⚠️ 손실 포지션도 트리거(주인님 교정): "물렸다가 반등 직전 시간청산"이 최악 → loser 가
        # 가장 봐야 할 케이스. 손실 버티기 차단은 SL(하방 bounded)+no-retreat+swing 천장 3중으로.
        # 조기(frac=0.8) 트리거로 LLM 레이턴시 race 회피. 트리거=리뷰 유발만, 연장은 gauntlet 통과 시.
        if _time_stop_trigger_enabled():
            try:
                opened = getattr(position, "opened_at", None)
                if opened is not None:
                    from trade.manage.triple_barrier import resolve_max_hold
                    max_hold = resolve_max_hold(position)
                    hold_min = (time.time() - opened.timestamp()) / 60.0
                    if max_hold and max_hold > 0 and hold_min >= _time_stop_trigger_frac() * max_hold:
                        events.append(TriggerEvent(
                            "time_stop_imminent",
                            detail=f"hold={hold_min:.0f}/{int(max_hold)}min r={r_multiple:.2f}",
                        ))
            except Exception as _ts_exc:  # noqa: BLE001 — 트리거 실패는 리뷰 흐름을 깨지 않음
                logger.debug("[time_stop_trigger] skip %s: %s", symbol, _ts_exc)

        # 다음 cycle 위해 상태 갱신 (obi sign / milestone)
        if obi is not None:
            self._last_obi_sign[symbol] = 1 if obi > 0 else (-1 if obi < 0 else 0)
        self._update_milestone_state(key, r_multiple)

        # AB-0020 G-REVERSAL: 추세전환 단/장기 분류 → 트리거 emit(R9 2026-06-23: observe 제거, enabled=live).
        # 단기전환 + 보유 scalp = "주의"(LLM 리뷰 우선). 결정론 강제청산 아님(LLM 제안+safety clamp).
        reversal_report = None
        if _trend_reversal_enabled():
            rev = self._classify_reversal(snapshot)
            reversal_report = rev
            if rev is not None and rev.is_active:
                logger.info(
                    "[trend_reversal] %s %s kind=%s horizon=%s dir=%s conf=%.2f ev=%s",
                    symbol, side, rev.kind, rev.horizon, rev.direction, rev.confidence,
                    ";".join(rev.evidence),
                )
                # Codex S2: 동일 reversal fingerprint 지속 시 min-interval 내 재발화 억제.
                fp = (rev.horizon, rev.direction, rev.kind)
                prev_emit = self._last_reversal_emit.get(key)
                should_emit = (
                    prev_emit is None
                    or prev_emit[0] != fp
                    or (now - prev_emit[1]).total_seconds() >= _trend_reversal_min_emit_sec()
                )
                if should_emit:
                    self._last_reversal_emit[key] = (fp, now)
                    if rev.is_short_term:
                        events.append(TriggerEvent(
                            "trend_reversal_short",
                            detail=f"{rev.direction} {rev.kind} conf={rev.confidence:.2f}",
                        ))
                    if rev.is_long_term:
                        events.append(TriggerEvent(
                            "trend_reversal_long",
                            detail=f"{rev.direction} {rev.kind} conf={rev.confidence:.2f}",
                        ))

        # 2) 트리거 스코어
        ctx = self._analyzer.get_current()
        decision = self._scorer.evaluate(symbol, side, events, ctx=ctx, now=now)

        # AB-0021 G-FORCEREFRESH: 급변(immediate 수준) 또는 confirmed 장기 추세전환 시
        # 시장 시나리오 즉시 재분석 요청(worker 조기 기상, 논블로킹·self-throttle).
        _long_structural = (
            reversal_report is not None
            and getattr(reversal_report, "is_long_term", False)
            and getattr(reversal_report, "kind", "") == "confirmed"
        )
        if decision.immediate or _long_structural:
            self.request_scenario_refresh(
                reason=f"{symbol} score={decision.score} immediate={decision.immediate} "
                       f"long_struct={_long_structural}"
            )

        if not decision.should_call_llm:
            self._diag.inc("no_llm_skip")
            logger.debug(
                "[orchestrator] %s %s no-LLM score=%d reason=%s",
                symbol, side, decision.score, decision.reason,
            )
            return None

        # 3) LLM Dual review
        self._last_llm_ts[key] = now
        try:
            req = self._build_review_request(
                position=position, current=current, entry=entry, sl=sl,
                r_multiple=r_multiple, ctx=ctx,
                multi_tf_state=multi_tf_state, micro=micro,
                triggers_fired=[ev.detail or ev.name for ev in events],
                news_raw=getattr(snapshot, "news", ()),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestrator] build review request fail %s: %s", symbol, exc)
            return None

        try:
            response: LLMReviewResponse = dual_review(req)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orchestrator] dual_review fail %s: %s", symbol, exc)
            return None
        response = self._attach_context_meta(response, req, decision, position=position, current=current)
        # P3 진단: 실제 LLM 제안이 생성됐는지(generated) vs LLM 실패/무합의 fallback HOLD 인지 계측 +
        # 관리 LLM latency 기록 → 라이브서 '7b 타임아웃으로 fallback 만 나오는가'를 한 줄 롤업으로 확정.
        if getattr(response, "fallback", False):
            self._diag.inc("proposal_fallback")
        else:
            self._diag.inc("proposal_generated")
        self._diag.record_latency(getattr(response, "llm_latency_ms", 0.0))
        # IMP-330: propose 는 여기까지(LLM 제안 생성). execute/알림은 apply_proposal 담당 —
        # 동기 경로는 evaluate_position 래퍼가, 비동기는 monitor 빠른 루프가 stale 검증 후 호출.
        return response

    def apply_proposal(
        self,
        response: "LLMReviewResponse",
        position: Any,
        *,
        symbol: str = "",
        side: str = "",
        current_price: Optional[float] = None,
    ) -> Optional[ActionResult]:
        """LLM 제안(response) → 실제 적용(ActionExecutor.execute + 알림).

        IMP-330: propose(LLM dual_review)와 분리. 비동기 worker 가 propose 만 돌리고
        monitor 빠른 루프가 이 메서드를 stale 검증 후 호출하면 SL 집행이 LLM 에 안 막힌다.
        symbol/side 미지정 시 position 에서 재계산(독립 호출 안전).
        """
        if not symbol:
            symbol = str(getattr(position, "symbol", "") or "")
        if not side:
            _s = getattr(position, "side", "")
            side = (_s.value if hasattr(_s, "value") else str(_s)).upper()

        # P3 (Codex S1): staleness window 를 레거시 15s 너머로 넓혔다면, propose-시점가와 apply-시점
        # 현재가가 벌어진 '오래된 판단'을 현재가에 적용하는 위험이 생긴다 → apply 직전 가격 재검증.
        # widen 안 됐으면(default 15) 이 블록은 no-op = byte-identical(executor 자체 SL wrong-side
        # 가드는 항상 유지). HOLD(무위험)는 면제. drop 시 diag 계측 후 미적용(return None).
        if _proposal_max_age_sec() > _LEGACY_PROPOSAL_MAX_AGE_SEC:
            _drop = self._stale_price_drop_reason(response, current_price)
            if _drop is not None:
                self._diag.inc("stale_price_drop")
                logger.info(
                    "[orchestrator] %s %s stale-price drop(%s) action=%s — 미적용",
                    symbol, side, _drop, getattr(response, "action", ""),
                )
                return None

        # 4) ActionExecutor — current_price(검증된 live mark)를 SL wrong-side 가드(S1)에 전달.
        try:
            result = self._executor.execute(response, position, current_price=current_price)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[orchestrator] executor fail %s %s: %s", symbol, response.action, exc)
            return None

        if result.executed:
            self._diag.inc("applied")
        logger.info(
            "[orchestrator] %s %s → %s exec=%s reason=%s",
            symbol, side, result.action, result.executed, result.reason,
        )

        # 텔레그램 알림 — HOLD/no-op 제외, 실제 변경/발주 액션만
        if (
            self._notifier is not None
            and result.executed
            and result.action != "HOLD"
        ):
            try:
                self._send_action_notification(symbol, side, position, response, result)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[orchestrator] notify fail %s: %s", symbol, exc)

        return result

    def _stale_price_drop_reason(
        self, response: "LLMReviewResponse", current_price: Optional[float],
    ) -> Optional[str]:
        """widen 된 staleness window 에서 propose-시점가 대비 apply-시점가의 stale 여부 판정.

        반환 None = 적용 허용. 문자열 = drop 사유(stale-price 청산/관리 차단, Codex S1):
        - HOLD: 무위험 no-op → 항상 허용(None).
        - current_price 미상/<=0: widen 제안은 fresh 가격으로 재anchor 불가 → 비-HOLD drop
          ('no_live_price'). 단 라이브 호출부(bot.py)는 검증가만 주입하므로 방어적 가드.
        - propose_price(_attach_context_meta 가 기록한 propose-시점 current) 부재: drift 산출
          불가 → executor 의 액션별 가드(SL wrong-side 등)에 위임(None).
        - |apply_price − propose_price| / propose_price > cap: 'price_drift ...' drop.
        """
        if str(getattr(response, "action", "HOLD") or "HOLD") == "HOLD":
            return None
        try:
            cur = float(current_price) if current_price is not None else 0.0
        except (TypeError, ValueError):
            cur = 0.0
        if cur <= 0:
            return "no_live_price"
        pp_raw = (getattr(response, "context_meta", None) or {}).get("propose_price")
        try:
            pp = float(pp_raw) if pp_raw is not None else 0.0
        except (TypeError, ValueError):
            pp = 0.0
        if pp <= 0:
            return None  # propose 시점가 미상 → executor 액션별 가드에 위임
        drift = abs(cur - pp) / pp
        cap = _proposal_price_drift_cap()
        if cap > 0 and drift > cap:
            return f"price_drift {drift * 100:.2f}%>{cap * 100:.2f}%"
        return None

    def _send_action_notification(
        self,
        symbol: str,
        side: str,
        position: Any,
        response: LLMReviewResponse,
        result: Any,
    ) -> None:
        """AI Native 액션 실행 시 텔레그램 알림.

        HOLD/실패는 호출 X. 변경/발주 액션만.
        """
        action = result.action
        conf = response.confidence
        params = response.params or {}
        emoji = {
            "TIGHTEN_SL": "🛡️", "TRAIL_LOOSE": "📐", "TRAIL_TIGHT": "📐",
            "EXTEND_HORIZON": "⏩", "DOWNGRADE_HORIZON": "⏪",
            "ADD_PARTIAL": "➕", "PARTIAL_EXIT": "📤", "FULL_EXIT": "🚪",
            "HEDGE_SMALL": "⚖️",
        }.get(action, "🤖")

        # 액션별 세부 메시지
        detail_lines = []
        if action == "TIGHTEN_SL":
            old_sl = getattr(position, "stop_loss", None)  # 이미 갱신된 후
            new_sl = params.get("new_sl")
            # action_executor 가 ActionResult.broker_meta 에 old_sl/new_sl 넣어줌
            # (frozen dataclass — `.result` 속성 없음. 야간 감사 2026-06-09 키경로 정정).
            r = getattr(result, "broker_meta", None) or {}
            if isinstance(r, dict):
                old_sl = r.get("old_sl", old_sl)
                new_sl = r.get("new_sl", new_sl)
            detail_lines.append(f"SL: {old_sl} → {new_sl}")
        elif action in ("TRAIL_LOOSE", "TRAIL_TIGHT"):
            detail_lines.append(f"trail ATR ×{params.get('trail_atr_mult')}")
        elif action == "EXTEND_HORIZON":
            detail_lines.append(f"새 TP2: {params.get('new_tp2')} (style 한 칸↑: scalp→day→swing)")
        elif action == "DOWNGRADE_HORIZON":
            detail_lines.append(f"새 TP1: {params.get('new_tp1')} (style 한 칸↓: swing→day→scalp)")
        elif action == "ADD_PARTIAL":
            detail_lines.append(f"추매 ratio: {params.get('addon_qty_ratio')}×initial")
        elif action == "PARTIAL_EXIT":
            detail_lines.append(f"청산 ratio: {params.get('exit_ratio')}×qty")
        elif action == "FULL_EXIT":
            detail_lines.append("전량 청산")
        elif action == "HEDGE_SMALL":
            detail_lines.append(f"hedge ratio: {params.get('hedge_qty_ratio')}×qty")

        reasoning = (response.reasoning or "").strip()[:120]
        msg_lines = [
            f"{emoji} AI Native: {action}",
            f"{symbol} {side} | conf={conf:.2f}",
        ]
        msg_lines.extend(detail_lines)
        if reasoning:
            msg_lines.append(f"💬 {reasoning}")
        if response.risk_flags:
            msg_lines.append(f"⚠️ {', '.join(response.risk_flags[:5])}")

        msg = "\n".join(msg_lines)
        # TelegramNotifier 는 send(msg) 또는 _send_message(msg) 노출. 둘 다 지원.
        if hasattr(self._notifier, "_send_message"):
            self._notifier._send_message(msg)
        elif hasattr(self._notifier, "send"):
            self._notifier.send(msg)

    # ── 내부 유틸 ────────────────────────────────────────────────────────
    def _compute_r_multiple(self, position: Any, current: float) -> float:
        """현재가 기준 R-multiple.

        IMP-296 (2026-06-01) R-state machine 통합: 위험 분모를 **initial_stop_loss**(IMP-061
        고정 R 기준선)로 — breakeven_r/pyramiding/trade_logger 와 동일 공식. 기존엔 current
        stop_loss 를 썼는데, BE-R 이 SL→본절(entry) 로 옮기면 분모≈0 → R=0.0 반환 →
        LLM 이 익절 중 포지션을 다시 본절(0R)로 봐 동적관리 무력화(IMP-290 과 같은 계열, 다른 경로).
        SL ratchet 시에도 분모가 줄어 R 왜곡. initial_stop_loss 없으면 stop_loss→entry 순 fallback.
        롤백: CRYPTO_ORCH_R_USE_INITIAL_SL=0 (구 current-SL 동작).
        """
        if not _orch_r_use_initial_sl():
            # 롤백 경로(레거시): current stop_loss 분모 (IMP-296 이전 동작).
            entry = float(getattr(position, "entry_price", 0.0) or 0.0)
            sl = float(getattr(position, "stop_loss", entry) or entry)
            if entry <= 0 or abs(entry - sl) < 1e-9:
                return 0.0
            side_attr = getattr(position, "side", "")
            side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
            risk = abs(entry - sl)
            return round((current - entry) / risk, 4) if side == "LONG" else round((entry - current) / risk, 4)
        # IMP-297: 동적관리(마일스톤/TP)는 execution_r — 단일 출처 위임.
        # None(산출불가)은 기존 contract 유지 위해 0.0.  학습용 strategy_r 은 별도 기록(_build_review_request/journal).
        from engine.execute.execution.r_multiples import execution_r
        r = execution_r(position, current)
        return round(r, 4) if r is not None else 0.0

    def _update_milestone_state(self, key: tuple[str, str], current_r: float) -> None:
        """양 방향 마일스톤을 단방향 max(절대값) 추적 — 단순 정책."""
        prev = self._last_milestone_r.get(key)
        if prev is None:
            self._last_milestone_r[key] = current_r
            return
        # 진행 방향이 같으면 갱신 (멀어진 쪽으로만)
        if abs(current_r) > abs(prev):
            self._last_milestone_r[key] = current_r

    def _build_review_request(
        self,
        *,
        position: Any,
        current: float,
        entry: float,
        sl: float,
        r_multiple: float,
        ctx: MarketContext,
        multi_tf_state: Optional[dict[str, TFState]],
        micro: Optional[MicroSnapshot],
        triggers_fired: list[str],
        news_raw: Any = (),
    ) -> LLMReviewRequest:
        symbol = str(getattr(position, "symbol", "") or "")
        side_attr = getattr(position, "side", "")
        side = (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()
        qty = float(getattr(position, "quantity", 0.0) or 0.0)
        initial_qty = float(getattr(position, "initial_quantity", qty) or qty)
        initial_sl = float(getattr(position, "initial_stop_loss", sl) or sl)
        tp1 = getattr(position, "take_profit_1", None)
        tp2 = getattr(position, "take_profit_2", None)
        persona = str(getattr(position, "persona", "") or "SCALP_BURST")
        opened_at = getattr(position, "opened_at", None)
        try:
            holding_min = (datetime.now(timezone.utc) - opened_at).total_seconds() / 60.0 if opened_at else 0.0
        except Exception:  # noqa: BLE001
            holding_min = 0.0
        pyramiding_legs = int(getattr(position, "pyramiding_legs", 0) or 0)

        snap = PositionSnapshot(
            symbol=symbol, side=side, entry=entry, current=current, sl=sl,
            initial_sl=initial_sl,
            tp1=float(tp1) if tp1 is not None else None,
            tp2=float(tp2) if tp2 is not None else None,
            qty=qty, initial_qty=initial_qty,
            r_multiple=r_multiple, holding_min=holding_min,
            persona=persona,
            pyramiding_legs=pyramiding_legs,
            max_pyramiding_legs=int(getattr(position, "max_pyramiding_legs", 3) or 3),
            # ⑤-S2: 진입 시나리오 컨텍스트 주입(S0a carry 소비). LLM 입력만 — 신규 액션경로 0.
            scenario_type=str(getattr(position, "scenario_type", "") or ""),
            structural_exit_target=getattr(position, "structural_exit_target", None),
            structural_invalidation=getattr(position, "structural_invalidation", None),
        )
        # 결정-피드백 작업기억: 이 심볼·측의 직전 대응 N건(최근순)을 history 슬롯에 주입.
        # load_recent_responses 는 fail-soft(파일없음/파싱오류 → []) → 관리흐름 무영향.
        # 현재 결정은 실행 후 기록되므로 build 시점엔 직전 액션만 존재 = lookahead-clean.
        history = [
            {k: v for k, v in r.items() if v is not None and k not in _HISTORY_DROP_KEYS}
            for r in load_recent_responses(symbol, side=side, limit=_history_limit())
        ]
        # 뉴스 통합 N2: OFF(default)면 news=[] = byte-identical. ON 이면 snapshot.news(N1) 재사용해
        # compact dict(url 제외) 로 주입. 추가 네트워크 fetch 0(LLM 포화 §8 정합). fail-soft.
        news_ctx: list = []
        if _news_context_enabled():
            try:
                _lim = _news_limit()
                news_ctx = [
                    {k: d[k] for k in _NEWS_CONTEXT_KEYS if k in d}
                    for d in (news_raw or ()) if isinstance(d, dict)
                ][:_lim]
            except Exception:  # noqa: BLE001 — 뉴스 컨텍스트 실패는 흡수(관리흐름 무영향)
                news_ctx = []
        return LLMReviewRequest(
            position=snap,
            market=ctx,
            multi_tf=multi_tf_state or {},
            micro=micro or MicroSnapshot(0.0, 0.0, 0.0, 0.0, 0.0),
            triggers_fired=triggers_fired,
            history=history,
            news=news_ctx,
            constraints=SafetyConstraints(),
            request_id=f"{symbol}-{int(time.time())}",
            ts=datetime.now(timezone.utc),
        )

    def _attach_context_meta(
        self,
        response: LLMReviewResponse,
        req: LLMReviewRequest,
        decision: Any,
        position: Any = None,
        current: float = 0.0,
    ) -> LLMReviewResponse:
        """Attach deterministic market/regime metadata before journaling."""
        import dataclasses as _dc

        context_meta = {
            "scenario": req.market.scenario,
            "scenario_confidence": req.market.confidence,
            "style_preference": req.market.style_preference,
            "regime_metadata": dict(req.market.regime_metadata or {}),
            "trigger_score": getattr(decision, "score", None),
            "trigger_threshold": getattr(decision, "threshold", None),
            "trigger_immediate": bool(getattr(decision, "immediate", False)),
            "trigger_reason": str(getattr(decision, "reason", ""))[:200],
            "triggers_fired": list(req.triggers_fired or [])[:20],
        }
        # 뉴스 통합 N2-4 provenance: 관리가 *실제 본* 뉴스 digest 기록 → 회고(M4) join.
        # R9/dormant-정리(2026-06-23): compact 프롬프트 제거(full 단일화) → news 항상 렌더 →
        # req.news 있으면 무조건 LLM 이 봄 = news_seen 기록(과거 compact-미렌더 가드 불필요해짐).
        try:
            _news = req.news or []
            if _news:
                context_meta["news_seen"] = {
                    "n": len(_news),
                    "headlines": [str(d.get("headline", ""))[:120] for d in _news[:5]
                                  if isinstance(d, dict)],
                }
        except Exception:  # noqa: BLE001
            pass
        # IMP-297 가드레일: naked r_multiple 학습 유입 차단 — dual-R 스냅샷 + basis 동반 기록.
        if position is not None and current and current > 0:
            try:
                from engine.execute.execution.r_multiples import r_snapshot
                context_meta["r_basis"] = r_snapshot(position, current)
            except Exception:  # noqa: BLE001
                pass
        # P3 (Codex S1): apply 시점 stale-price 재검증(apply_proposal._stale_price_drop_reason)의
        # 기준 anchor = 이 propose-시점 현재가. additive·journal-safe(소비자 하위호환).
        if current and current > 0:
            context_meta["propose_price"] = float(current)
        return _dc.replace(response, context_meta=context_meta)


# ── 모듈 싱글톤 ──────────────────────────────────────────────────────────────
_default: Optional[AINativeOrchestrator] = None
_default_lock = threading.Lock()


def get_default_orchestrator(
    broker=None,
    *,
    notifier=None,
    risk_engine=None,
    trade_logger=None,
) -> Optional[AINativeOrchestrator]:
    """싱글톤 (broker + notifier 한번만 주입).

    Args:
        broker: 첫 호출 시 필수.
        notifier: TelegramNotifier 등 알림 객체. 액션 실행 시 알림 발송용. 선택.
        risk_engine: ActionExecutor broker 액션용 RiskEngine. 늦은 주입 가능.

    Returns:
        None if broker 미주입 + 미초기화.
    """
    global _default
    with _default_lock:
        if _default is None:
            if broker is None:
                return None
            _default = AINativeOrchestrator(
                broker,
                notifier=notifier,
                risk_engine=risk_engine,
                trade_logger=trade_logger,
            )
        elif notifier is not None and _default._notifier is None:
            # 늦은 주입 — 재시작 없이 hot-attach
            _default._notifier = notifier
        if _default is not None and risk_engine is not None:
            _default._executor._risk_engine = risk_engine
        if _default is not None and trade_logger is not None:
            _default._executor._trade_logger = trade_logger
        return _default


def reset_default_orchestrator() -> None:
    """테스트용 — 싱글톤 초기화."""
    global _default
    with _default_lock:
        if _default is not None:
            try:
                _default.stop_background()
            except Exception:  # noqa: BLE001
                pass
        _default = None
