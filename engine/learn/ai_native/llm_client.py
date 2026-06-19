"""AI Native LLM 클라이언트 라우터 (IMP-200 §2 / IMP-201~205 공용).

역할:
- Ollama HTTP API 호출 래퍼 (localhost:11434)
- Gemini API 보조 호출 래퍼 (명시 호출 전용, default OFF)
- 모델 라우팅 — Phase별 ModelRole → 실제 모델명 (env override 가능)
- JSON 강제 (``"format": "json"`` 옵션 + 프롬프트 가이드)
- L1~L3 안전망 (schema validate / timeout / fallback to None)

설계 원칙:
- 기존 ``engine/llm_advisor.py`` 는 단발 advisory advisor 용도(JSON 미강제).
  본 모듈은 AI Native 전용 — JSON 강제 + 모델 라우팅 + Dual 합의 지원.
- 호출 sync (urlopen). 호출자가 thread/async 로 wrap.
- 응답 fail → ``None`` 반환 (절대 예외 전파 X — 거래 멈춤 방지).
- Gemini는 Ollama 대체가 아니라 shadow/research/blog 보조 provider다. 기존
  ``generate_json()`` 은 계속 Ollama를 사용한다.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from enum import Enum
from typing import Any, Optional
from urllib.parse import quote
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger("crypto.engine.learn.ai_native.llm_client")


# ── 환경 변수 ────────────────────────────────────────────────────────────────
_OLLAMA_HOST = os.environ.get("CRYPTO_AINC_OLLAMA_URL", "http://localhost:11434")
_DEFAULT_TIMEOUT_S = float(os.environ.get("CRYPTO_AINC_TIMEOUT_SEC", "60"))
_DEFAULT_NIGHTLY_TIMEOUT_S = float(os.environ.get("CRYPTO_AINC_NIGHTLY_TIMEOUT_SEC", "300"))
# Ollama 모델을 GPU 메모리에 상주시켜 cold-start 제거. default 30분.
_DEFAULT_KEEP_ALIVE = os.environ.get("CRYPTO_AINC_OLLAMA_KEEP_ALIVE", "30m")
_GEMINI_BASE_URL = os.environ.get(
    "CRYPTO_AINC_GEMINI_BASE_URL",
    "https://generativelanguage.googleapis.com/v1beta",
).rstrip("/")
_GEMINI_DEFAULT_MODEL = os.environ.get(
    "CRYPTO_AINC_GEMINI_MODEL_DEFAULT",
    "gemini-2.5-flash-lite",
)
_FALSE_VALUES = {"", "0", "false", "False", "no", "off"}


class ModelRole(Enum):
    """Phase별 LLM 역할 (IMP-200 §1 모델 배치)."""

    SCENARIO = "scenario"          # IMP-201 시장 분석 (5~15분 비동기)
    REALTIME_A = "realtime_a"      # IMP-203 Dual A / 진입검증(entry-param, 지연민감·로컬 유지)
    REALTIME_B = "realtime_b"      # IMP-203 Dual B (lineage 다양)
    POSITION_MANAGER = "position_manager"  # IMP-371 관리(position eval) — REALTIME_A 와 분리해
                                   # 무거운 관리 LLM 만 Gemini 오프로딩(진입은 로컬 유지) 가능하게.
    UNIVERSE = "universe"          # IMP-204 동적 universe
    NIGHTLY = "nightly"            # IMP-205 자가진화 (시간 무제한)
    RESEARCH = "research"          # 자료 분석 / 아이디어 추출 보조
    BLOG = "blog"                  # 블로그/문서 초안 보조


class LLMProvider(Enum):
    """Supported LLM providers.

    ``OLLAMA`` is the primary local provider. ``GEMINI`` is an explicit
    auxiliary provider for shadow/research/blog use only.
    """

    OLLAMA = "ollama"
    GEMINI = "gemini"


# ── 모델 매핑 (env override 가능) ────────────────────────────────────────────
_DEFAULT_MODELS: dict[ModelRole, str] = {
    ModelRole.SCENARIO:   "qwen2.5:7b",
    ModelRole.REALTIME_A: "qwen2.5:7b",
    ModelRole.REALTIME_B: "llama3.1:8b",
    ModelRole.POSITION_MANAGER: "qwen2.5:3b",  # IMP-371: 로컬 fallback 모델(주경로는 gemini)
    ModelRole.UNIVERSE:   "qwen2.5:7b",
    ModelRole.NIGHTLY:    "qwen2.5:14b",
    ModelRole.RESEARCH:   "qwen2.5:7b",
    ModelRole.BLOG:       "qwen2.5:7b",
}

_ENV_KEY_BY_ROLE: dict[ModelRole, str] = {
    ModelRole.SCENARIO:   "CRYPTO_AINC_MODEL_SCENARIO",
    ModelRole.REALTIME_A: "CRYPTO_AINC_MODEL_REALTIME_A",
    ModelRole.REALTIME_B: "CRYPTO_AINC_MODEL_REALTIME_B",
    ModelRole.POSITION_MANAGER: "CRYPTO_AINC_MODEL_POSITION_MANAGER",
    ModelRole.UNIVERSE:   "CRYPTO_AINC_MODEL_UNIVERSE",
    ModelRole.NIGHTLY:    "CRYPTO_AINC_MODEL_NIGHTLY",
    ModelRole.RESEARCH:   "CRYPTO_AINC_MODEL_RESEARCH",
    ModelRole.BLOG:       "CRYPTO_AINC_MODEL_BLOG",
}

_GEMINI_ENV_KEY_BY_ROLE: dict[ModelRole, str] = {
    ModelRole.SCENARIO:   "CRYPTO_AINC_GEMINI_MODEL_SCENARIO",
    ModelRole.REALTIME_A: "CRYPTO_AINC_GEMINI_MODEL_REALTIME_A",
    ModelRole.REALTIME_B: "CRYPTO_AINC_GEMINI_MODEL_REALTIME_B",
    ModelRole.POSITION_MANAGER: "CRYPTO_AINC_GEMINI_MODEL_POSITION_MANAGER",
    ModelRole.UNIVERSE:   "CRYPTO_AINC_GEMINI_MODEL_UNIVERSE",
    ModelRole.NIGHTLY:    "CRYPTO_AINC_GEMINI_MODEL_NIGHTLY",
    ModelRole.RESEARCH:   "CRYPTO_AINC_GEMINI_MODEL_RESEARCH",
    ModelRole.BLOG:       "CRYPTO_AINC_GEMINI_MODEL_BLOG",
}


def resolve_model(role: ModelRole) -> str:
    """env override 우선, 없으면 default."""
    return os.environ.get(_ENV_KEY_BY_ROLE[role], "") or _DEFAULT_MODELS[role]


def resolve_gemini_model(role: ModelRole) -> str:
    """Gemini auxiliary model routing. Defaults never affect Ollama routing."""
    return os.environ.get(_GEMINI_ENV_KEY_BY_ROLE[role], "") or _GEMINI_DEFAULT_MODEL


# IMP-328: role별 provider 선택 (ollama↔Gemini 역할 분리). default OLLAMA.
# 무겁고(scenario 25s) 비실시간인 워크로드를 Gemini(1s)로 빼 ollama 큐 적체 해소.
_PROVIDER_ENV_KEY_BY_ROLE: dict[ModelRole, str] = {
    ModelRole.SCENARIO:   "CRYPTO_AINC_PROVIDER_SCENARIO",
    ModelRole.REALTIME_A: "CRYPTO_AINC_PROVIDER_REALTIME_A",
    ModelRole.REALTIME_B: "CRYPTO_AINC_PROVIDER_REALTIME_B",
    ModelRole.POSITION_MANAGER: "CRYPTO_AINC_PROVIDER_POSITION_MANAGER",
    ModelRole.UNIVERSE:   "CRYPTO_AINC_PROVIDER_UNIVERSE",
    ModelRole.NIGHTLY:    "CRYPTO_AINC_PROVIDER_NIGHTLY",
    ModelRole.RESEARCH:   "CRYPTO_AINC_PROVIDER_RESEARCH",
    ModelRole.BLOG:       "CRYPTO_AINC_PROVIDER_BLOG",
}


def resolve_provider(role: ModelRole) -> LLMProvider:
    """role별 LLM provider 선택. env ``CRYPTO_AINC_PROVIDER_<ROLE>`` 로 override.

    default OLLAMA — 기존 동작 보존(env 미설정 role 은 전부 ollama). 'gemini' 로
    지정해도 API 키가 없으면 OLLAMA 로 fallback 한다(키 누락으로 경로가 죽지 않게).
    """
    raw = os.environ.get(_PROVIDER_ENV_KEY_BY_ROLE[role], "").strip().lower()
    if raw == "gemini":
        if is_gemini_configured():
            return LLMProvider.GEMINI
        logger.warning(
            "[llm_client] %s=gemini 인데 API 키 없음 → OLLAMA fallback",
            _PROVIDER_ENV_KEY_BY_ROLE[role],
        )
        return LLMProvider.OLLAMA
    return LLMProvider.OLLAMA


_GEMINI_KEY_ENV_NAMES = (
    "GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3",
    "GEMINI_API_KEY_4", "GEMINI_API_KEY_5", "GOOGLE_API_KEY",
)


def _gemini_api_keys() -> list[str]:
    """Gemini 키 풀 — GEMINI_API_KEY[_2.._5] + GOOGLE_API_KEY. 순서보존·dedup·빈값 제외.

    예비 키를 .env 에 추가하면(GEMINI_API_KEY_2=... 등) 즉시 회전 풀에 합류 → 한 키가 일일
    쿼터(429) 소진돼도 다음 키로 전환(고빈도 진입을 Gemini 로 돌려도 쿼터 분산).
    """
    keys: list[str] = []
    for name in _GEMINI_KEY_ENV_NAMES:
        v = os.environ.get(name, "").strip()
        if v and v not in keys:
            keys.append(v)
    return keys


def _gemini_api_key() -> str:
    """첫 키(backward-compat). 풀은 _gemini_api_keys()."""
    keys = _gemini_api_keys()
    return keys[0] if keys else ""


def is_gemini_configured() -> bool:
    """Return whether at least one Gemini API key is present (값 미노출)."""
    return bool(_gemini_api_keys())


# ── 다중키 쿼터 회전 (2026-06-07) ─────────────────────────────────────────────
# 키별 429(쿼터 소진) 시 그 키를 cooldown 동안 건너뛰고 다음 키로. 호출 내(within-call)
# 회전 + 후속호출 skip(exhausted). thread-safe(스캔/관리/진입 다중 스레드 동시호출).
_gemini_key_lock = threading.Lock()
_gemini_key_exhausted: dict[str, float] = {}   # key → exhausted-until (monotonic)


def _gemini_key_cooldown_sec() -> float:
    """429 후 그 키 skip 시간. 일일/분당 쿼터 혼재 → 보수 default 600s(10분 주기 재시도)."""
    try:
        return float(os.environ.get("CRYPTO_AINC_GEMINI_KEY_COOLDOWN_SEC", "600"))
    except (TypeError, ValueError):
        return 600.0


def _available_gemini_keys() -> list[str]:
    now = time.monotonic()
    with _gemini_key_lock:
        return [k for k in _gemini_api_keys() if _gemini_key_exhausted.get(k, 0.0) <= now]


def _mark_gemini_key_exhausted(key: str) -> None:
    with _gemini_key_lock:
        _gemini_key_exhausted[key] = time.monotonic() + _gemini_key_cooldown_sec()


def gemini_shadow_enabled() -> bool:
    """Explicit Gemini shadow toggle. Default OFF."""
    return os.environ.get("CRYPTO_AINC_GEMINI_SHADOW_ENABLED", "0").strip() not in _FALSE_VALUES


def _gemini_ollama_fallback_enabled() -> bool:
    """AB-0022: Gemini 호출 실패 시 무료 ollama 1회 fallback. default ON.

    "하루 리미트 한도있는 제미나이"가 한도 소진/장애여도 경로가 끊기지 않게.
    롤백 =0 시 Gemini 실패 → None(기존 cache/baseline 동작).
    """
    return os.environ.get("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", "1").strip() not in _FALSE_VALUES


def gbnf_schema_enabled() -> bool:
    """P3 (2026-06-12): GBNF schema-constrained decoding 토글. default ON.

    ON 이면 ollama ``/api/generate`` 의 ``format`` 에 'json' 문자열 대신 *JSON Schema 객체*를
    실어 보낸다 → llama.cpp 가 GBNF 로 컴파일, 디코딩 단계에서 스키마 외 토큰 logit 을 마스킹
    → required 키 누락 0(진입 3b 의 'missing confidence' 92% / 관리 키누락 구조적 제거).
    호출부(entry_parameter_policy·llm_reviewer)가 이 플래그를 보고 role 별 schema 를 주입한다.

    ⚠️ schema 는 *구문(키 존재·타입)* 보장이지 *런타임 안전*(가격·SL후퇴금지·tier·kill) 대체가
    아니다 — parse_response/sanitize_response/ActionExecutor clamp 는 그대로 유지된다(GPT 구조감사).
    =0(롤백) 시 호출부가 schema=None → ``format='json'`` 으로 byte-identical 기존 동작.
    """
    return os.environ.get("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "1").strip() not in _FALSE_VALUES


# ── AB-0022 (Codex S2-1): Gemini circuit breaker ──────────────────────────────
# Gemini 장애/한도 소진 시 매 호출 45s timeout 을 반복하면 self-consistency n=3 ×
# 다포지션 = 수백초 스톨 + ollama fallback 폭주(재포화). 최근 실패를 기억해 cooldown
# 동안 Gemini 를 건너뛰고 바로 ollama 로 → timeout 반복·n배 폭주 차단.
_gemini_breaker_lock = threading.Lock()
_gemini_last_fail_ts = 0.0


def _gemini_breaker_sec() -> float:
    try:
        return float(os.environ.get("CRYPTO_AINC_GEMINI_BREAKER_SEC", "60"))
    except (TypeError, ValueError):
        return 60.0


def _gemini_breaker_open() -> bool:
    """최근 Gemini 실패 후 cooldown 안이면 True(Gemini skip → 바로 ollama)."""
    cooldown = _gemini_breaker_sec()
    if cooldown <= 0:
        return False
    with _gemini_breaker_lock:
        return (time.time() - _gemini_last_fail_ts) < cooldown


def _gemini_breaker_trip() -> None:
    global _gemini_last_fail_ts
    with _gemini_breaker_lock:
        _gemini_last_fail_ts = time.time()


def _gemini_breaker_reset() -> None:
    global _gemini_last_fail_ts
    with _gemini_breaker_lock:
        _gemini_last_fail_ts = 0.0


# ── 핵심 호출 ────────────────────────────────────────────────────────────────


def _ollama_generate_json(
    model: str,
    prompt: str,
    timeout_s: float,
    num_predict: int = 1024,
    temperature: float = 0.2,
    schema: Optional[dict[str, Any]] = None,
) -> tuple[Optional[str], float]:
    """Ollama ``/api/generate`` 호출, JSON 강제.

    ``schema`` 가 주어지면 ``format`` 에 JSON Schema 객체를 실어 GBNF schema-constrained
    decoding(디코딩 단계 키/타입 강제, P3 2026-06-12)을 켠다. None 이면 기존 ``format='json'``
    (느슨한 JSON 모드 — 키 누락 가능)으로 byte-identical 동작.

    Returns:
        (response_text, latency_ms) — 실패 시 (None, latency_ms)
    """
    url = f"{_OLLAMA_HOST}/api/generate"
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": schema if schema else "json",
            "keep_alive": _DEFAULT_KEEP_ALIVE,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(num_predict),
            },
        }
    ).encode("utf-8")
    req = Request(url, data=body, headers={"Content-Type": "application/json"})
    started = time.time()
    try:
        with urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            latency_ms = (time.time() - started) * 1000.0
            return data.get("response", ""), latency_ms
    except (URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        latency_ms = (time.time() - started) * 1000.0
        logger.warning(
            "[ai_native.llm_client] ollama call fail model=%s err=%s latency=%.0fms",
            model, exc, latency_ms,
        )
        return None, latency_ms


def _gemini_generate_json(
    model: str,
    prompt: str,
    timeout_s: float,
    num_predict: int = 1024,
    temperature: float = 0.2,
) -> tuple[Optional[str], float]:
    """Gemini ``generateContent`` JSON-mode call.

    API key is read from ``GEMINI_API_KEY`` or ``GOOGLE_API_KEY`` and is never
    logged. Failure returns ``(None, latency_ms)`` so callers fall back safely.
    """
    started = time.time()
    keys = _available_gemini_keys()
    if not keys:
        # 미설정 또는 전 키 쿼터 소진(cooldown 중) → 실패(브레이커/ollama fallback 위임).
        return None, 0.0

    safe_model = quote(model, safe="-._~")
    url = f"{_GEMINI_BASE_URL}/models/{safe_model}:generateContent"
    body = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": float(temperature),
                "maxOutputTokens": int(num_predict),
                "responseMimeType": "application/json",
            },
        }
    ).encode("utf-8")

    latency_ms = 0.0
    for api_key in keys:   # 429(쿼터) 시 다음 키로 회전 — 키 풀로 쿼터 분산
        req = Request(
            url, data=body,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        )
        try:
            with urlopen(req, timeout=timeout_s) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            latency_ms = (time.time() - started) * 1000.0
        except HTTPError as exc:   # URLError 의 서브클래스 → 먼저 잡아 429 분기
            latency_ms = (time.time() - started) * 1000.0
            if exc.code == 429:    # 쿼터 소진 → 이 키 cooldown 후 다음 키 시도
                _mark_gemini_key_exhausted(api_key)
                logger.warning(
                    "[ai_native.llm_client] gemini 429(quota) → 키 회전(가용 %d개 남음)",
                    len(_available_gemini_keys()),
                )
                continue
            logger.warning(
                "[ai_native.llm_client] gemini http err code=%s model=%s", exc.code, model)
            return None, latency_ms   # 비-429 HTTP 에러 → 키 문제 아님, 회전 무의미
        except (URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            latency_ms = (time.time() - started) * 1000.0
            logger.warning(
                "[ai_native.llm_client] gemini call fail model=%s err=%s latency=%.0fms",
                model, exc, latency_ms,
            )
            return None, latency_ms   # 네트워크/파싱 → 키 무관, 회전 안 함

        # 성공 → 파싱
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            texts = [
                str(part.get("text", ""))
                for part in parts
                if isinstance(part, dict) and part.get("text") is not None
            ]
            return "".join(texts).strip(), latency_ms
        except (KeyError, IndexError, TypeError) as exc:
            logger.warning(
                "[ai_native.llm_client] gemini response parse fail model=%s err=%s", model, exc)
            return None, latency_ms

    # 전 키 429 소진 → ollama fallback 위임.
    logger.warning("[ai_native.llm_client] gemini 전 키 쿼터 소진(429) — ollama fallback")
    return None, latency_ms


def _coerce_provider(provider: LLMProvider | str) -> LLMProvider:
    if isinstance(provider, LLMProvider):
        return provider
    try:
        return LLMProvider(str(provider).strip().lower())
    except ValueError:
        return LLMProvider.OLLAMA


def generate_json(
    role: ModelRole,
    prompt: str,
    *,
    timeout_s: Optional[float] = None,
    num_predict: int = 1024,
    temperature: float = 0.2,
    required_keys: Optional[tuple[str, ...]] = None,
    schema: Optional[dict[str, Any]] = None,
) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """role별 provider 라우팅 + JSON 강제 + schema 검증.

    IMP-328: provider 는 ``resolve_provider(role)`` 가 결정한다(env override,
    default OLLAMA). 기존 호출부는 그대로 — env 미설정 role 은 ollama 유지.

    ``schema`` (P3): ollama 경로에서 GBNF schema-constrained decoding 을 켠다(키 누락 0).
    None=기존 ``format='json'``. Gemini 경로에는 영향 없음(responseMimeType=json 유지). 어느
    경우든 post-hoc ``required_keys`` 검증은 유지(defense-in-depth — schema-off/gemini 경로 커버).
    """
    return generate_json_with_provider(
        resolve_provider(role),
        role,
        prompt,
        timeout_s=timeout_s,
        num_predict=num_predict,
        temperature=temperature,
        required_keys=required_keys,
        schema=schema,
    )


def generate_json_with_provider(
    provider: LLMProvider | str,
    role: ModelRole,
    prompt: str,
    *,
    timeout_s: Optional[float] = None,
    num_predict: int = 1024,
    temperature: float = 0.2,
    required_keys: Optional[tuple[str, ...]] = None,
    schema: Optional[dict[str, Any]] = None,
) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Provider routing + JSON 강제 + schema 검증.

    Args:
        provider: explicit provider. ``gemini`` must only be used for
          shadow/research/blog auxiliary work unless a later Phase promotes it.
        role: ModelRole — 모델 자동 선택
        prompt: LLM 프롬프트 (JSON 출력 요구 사항 포함)
        timeout_s: 응답 timeout (None → role별 기본값)
        num_predict: 응답 토큰 cap
        temperature: 보수성 (낮을수록 결정적, 0.2 권장)
        required_keys: 응답 dict에 반드시 포함돼야 할 key (L1 schema)
        schema: P3 — ollama GBNF schema-constrained decoding 용 JSON Schema 객체.
          None=기존 ``format='json'``. Gemini 경로에는 전달 안 함(기존 JSON 모드 유지).

    Returns:
        (parsed_dict | None, meta) — meta = {model, latency_ms, fallback_reason}
        L1~L3 안전망 발동 시 parsed_dict=None.
    """
    provider_enum = _coerce_provider(provider)
    if timeout_s is None:
        timeout_s = (
            _DEFAULT_NIGHTLY_TIMEOUT_S if role == ModelRole.NIGHTLY else _DEFAULT_TIMEOUT_S
        )

    # schema=None 이면 _ollama_generate_json 에 schema kwarg 를 *전달하지 않는다* →
    # 기존 호출부/테스트 mock(schema 인자 없음)과 byte-identical(0-A 회귀 차단).
    _ollama_schema_kw = {} if schema is None else {"schema": schema}

    gemini_ollama_fellback = False
    if provider_enum == LLMProvider.GEMINI:
        fb_enabled = _gemini_ollama_fallback_enabled()
        # Codex S2-1: circuit open(최근 Gemini 실패) 이면 timeout 반복 회피 위해 바로 ollama.
        if fb_enabled and _gemini_breaker_open():
            model = resolve_model(role)
            raw, latency_ms = _ollama_generate_json(
                model=model, prompt=prompt, timeout_s=timeout_s,
                num_predict=num_predict, temperature=temperature,
                **_ollama_schema_kw,
            )
            provider_enum = LLMProvider.OLLAMA
            call_fail_reason = "gemini_breaker_ollama_fail"
            gemini_ollama_fellback = True
        else:
            model = resolve_gemini_model(role)
            raw, latency_ms = _gemini_generate_json(
                model=model,
                prompt=prompt,
                timeout_s=timeout_s,
                num_predict=num_predict,
                temperature=temperature,
            )
            call_fail_reason = "gemini_call_fail"
            if raw is None:
                # AB-0022: Gemini 실패(한도/네트워크/timeout) → circuit trip + 무료 ollama 1회 fallback.
                if fb_enabled:
                    _gemini_breaker_trip()
                    o_model = resolve_model(role)
                    logger.warning(
                        "[ai_native.llm_client] gemini fail role=%s → ollama fallback model=%s",
                        role.value, o_model,
                    )
                    raw, latency_ms = _ollama_generate_json(
                        model=o_model,
                        prompt=prompt,
                        timeout_s=timeout_s,
                        num_predict=num_predict,
                        temperature=temperature,
                        **_ollama_schema_kw,
                    )
                    call_fail_reason = "gemini_then_ollama_fail"
                    if raw is not None:
                        model = o_model
                        provider_enum = LLMProvider.OLLAMA
                        gemini_ollama_fellback = True
            else:
                _gemini_breaker_reset()  # Gemini 회복 → circuit close
    else:
        model = resolve_model(role)
        raw, latency_ms = _ollama_generate_json(
            model=model,
            prompt=prompt,
            timeout_s=timeout_s,
            num_predict=num_predict,
            temperature=temperature,
            **_ollama_schema_kw,
        )
        call_fail_reason = "ollama_call_fail"

    meta: dict[str, Any] = {
        "model": model,
        "role": role.value,
        "provider": provider_enum.value,
        "latency_ms": round(latency_ms, 1),
        "fallback_reason": None,
        "gemini_ollama_fallback": gemini_ollama_fellback,
    }

    # L3: timeout / network fail
    if raw is None:
        meta["fallback_reason"] = call_fail_reason
        return None, meta

    # L1: JSON parse
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        meta["fallback_reason"] = f"json_parse_fail: {exc.msg}"
        logger.warning(
            "[ai_native.llm_client] JSON parse fail model=%s raw=%s",
            model, raw[:200],
        )
        return None, meta

    if not isinstance(parsed, dict):
        meta["fallback_reason"] = f"not_dict: {type(parsed).__name__}"
        return None, meta

    # L1: required_keys 검증
    if required_keys:
        missing = [k for k in required_keys if k not in parsed]
        if missing:
            meta["fallback_reason"] = f"missing_keys: {missing}"
            logger.warning(
                "[ai_native.llm_client] missing required keys=%s model=%s",
                missing, model,
            )
            return None, meta

    return parsed, meta


def generate_shadow_json(
    role: ModelRole,
    prompt: str,
    *,
    provider: LLMProvider | str = LLMProvider.GEMINI,
    timeout_s: Optional[float] = None,
    num_predict: int = 1024,
    temperature: float = 0.2,
    required_keys: Optional[tuple[str, ...]] = None,
    enabled: Optional[bool] = None,
) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Explicit shadow-only helper.

    Default is disabled unless ``CRYPTO_AINC_GEMINI_SHADOW_ENABLED=1`` or the
    caller passes ``enabled=True``. It never writes journals or emits orders.
    """
    if enabled is None:
        enabled = gemini_shadow_enabled()
    provider_enum = _coerce_provider(provider)
    if not enabled:
        return None, {
            "model": resolve_gemini_model(role) if provider_enum == LLMProvider.GEMINI else resolve_model(role),
            "role": role.value,
            "provider": provider_enum.value,
            "latency_ms": 0.0,
            "fallback_reason": "shadow_disabled",
        }
    return generate_json_with_provider(
        provider_enum,
        role,
        prompt,
        timeout_s=timeout_s,
        num_predict=num_predict,
        temperature=temperature,
        required_keys=required_keys,
    )


def is_ollama_available() -> bool:
    """Ollama 서버 헬스체크 — ``/api/tags`` 호출."""
    try:
        req = Request(f"{_OLLAMA_HOST}/api/tags")
        with urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except (URLError, TimeoutError, OSError):
        return False
