import json

import pytest

from engine.learn.ai_native.llm_client import (
    LLMProvider,
    ModelRole,
    generate_json,
    generate_json_with_provider,
    generate_shadow_json,
    gemini_shadow_enabled,
    is_gemini_configured,
    resolve_gemini_model,
    resolve_provider,
)


@pytest.fixture(autouse=True)
def _reset_gemini_breaker():
    """AB-0022: circuit breaker 전역상태 테스트 격리(오염 방지)."""
    from engine.learn.ai_native.llm_client import _gemini_breaker_reset
    _gemini_breaker_reset()
    yield
    _gemini_breaker_reset()


def test_generate_json_keeps_ollama_as_default(monkeypatch):
    calls = {"provider": None}

    def _fake_ollama(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        calls["provider"] = "ollama"
        return '{"action":"HOLD","confidence":0.7}', 12.3

    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json", _fake_ollama)
    parsed, meta = generate_json(
        ModelRole.REALTIME_A,
        "prompt",
        required_keys=("action", "confidence"),
    )

    assert calls["provider"] == "ollama"
    assert parsed == {"action": "HOLD", "confidence": 0.7}
    assert meta["provider"] == "ollama"
    assert meta["fallback_reason"] is None


def test_generate_json_with_provider_uses_gemini_only_when_explicit(monkeypatch):
    def _fake_gemini(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return '{"summary":"ok","ideas":[],"safety_checks":[],"deferred_items":[]}', 45.6

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fake_gemini)

    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI,
        ModelRole.RESEARCH,
        "prompt",
        required_keys=("summary", "ideas", "safety_checks", "deferred_items"),
    )

    assert parsed["summary"] == "ok"
    assert meta["provider"] == "gemini"
    assert meta["model"] == "gemini-2.5-flash-lite"


def test_gemini_call_without_key_fails_closed(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    # AB-0022: fallback OFF 면 기존 fail-closed(gemini→None) 동작 보존.
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", "0")

    parsed, meta = generate_json_with_provider(
        "gemini",
        ModelRole.RESEARCH,
        "prompt",
        required_keys=("summary",),
    )

    assert parsed is None
    assert meta["provider"] == "gemini"
    assert meta["fallback_reason"] == "gemini_call_fail"


# ── AB-0022 G-CADENCE: Gemini→ollama fallback ─────────────────────────────────


def test_gemini_fail_falls_back_to_ollama(monkeypatch):
    """Gemini 실패(한도/장애) + fallback ON → 무료 ollama 로 graceful degrade."""
    monkeypatch.delenv("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", raising=False)  # default ON

    def _fail_gemini(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return None, 0.0  # 한도 소진/네트워크 실패 시뮬

    def _ok_ollama(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return '{"action":"HOLD","confidence":0.6}', 9.0

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fail_gemini)
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json", _ok_ollama)

    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "prompt",
        required_keys=("action", "confidence"),
    )
    assert parsed == {"action": "HOLD", "confidence": 0.6}
    assert meta["provider"] == "ollama"        # 실제 사용 provider 반영
    assert meta["gemini_ollama_fallback"] is True


def test_gemini_and_ollama_both_fail(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", raising=False)
    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json",
                        lambda *a, **k: (None, 0.0))
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json",
                        lambda *a, **k: (None, 0.0))
    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "prompt",
    )
    assert parsed is None
    assert meta["fallback_reason"] == "gemini_then_ollama_fail"
    assert meta["gemini_ollama_fallback"] is False


def test_gemini_breaker_skips_gemini_after_fail(monkeypatch):
    """Codex S2-1: circuit open — 첫 Gemini 실패 후 cooldown 안에서는 Gemini 미시도(바로 ollama)."""
    monkeypatch.delenv("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", raising=False)
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_BREAKER_SEC", "60")
    gem_calls = {"n": 0}

    def _fail_gem(*a, **k):
        gem_calls["n"] += 1
        return None, 0.0

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fail_gem)
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json",
                        lambda *a, **k: ('{"action":"HOLD","confidence":0.5}', 5.0))
    p1, m1 = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "p", required_keys=("action",))
    p2, m2 = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "p", required_keys=("action",))
    assert gem_calls["n"] == 1                 # 2번째는 Gemini 안 부름(breaker open)
    assert m2["provider"] == "ollama"
    assert m2["gemini_ollama_fallback"] is True


def test_gemini_breaker_resets_on_success(monkeypatch):
    """Gemini 회복 → circuit close(다음 호출 다시 Gemini 시도)."""
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_BREAKER_SEC", "60")
    from engine.learn.ai_native.llm_client import _gemini_breaker_trip, _gemini_breaker_open
    _gemini_breaker_trip()
    assert _gemini_breaker_open() is True
    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json",
                        lambda *a, **k: ('{"action":"HOLD"}', 3.0))
    # breaker open 이라 이번엔 ollama 로 가지만, 성공 경로 검증은 reset 후
    from engine.learn.ai_native.llm_client import _gemini_breaker_reset
    _gemini_breaker_reset()
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json",
                        lambda *a, **k: (None, 0.0))
    p, m = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "p", required_keys=("action",))
    assert m["provider"] == "gemini"           # reset 후 Gemini 시도
    assert _gemini_breaker_open() is False      # 성공 → close 유지


def test_gemini_fallback_disabled_no_ollama_attempt(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_OLLAMA_FALLBACK_ENABLED", "0")
    called = {"ollama": False}

    def _spy_ollama(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        called["ollama"] = True
        return '{"x":1}', 1.0

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json",
                        lambda *a, **k: (None, 0.0))
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json", _spy_ollama)
    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI, ModelRole.POSITION_MANAGER, "prompt",
    )
    assert parsed is None
    assert called["ollama"] is False          # fallback OFF → ollama 미시도
    assert meta["fallback_reason"] == "gemini_call_fail"


def test_generate_shadow_json_default_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_GEMINI_SHADOW_ENABLED", raising=False)

    parsed, meta = generate_shadow_json(ModelRole.REALTIME_A, "prompt")

    assert parsed is None
    assert meta["provider"] == "gemini"
    assert meta["fallback_reason"] == "shadow_disabled"


def test_generate_shadow_json_enabled_uses_provider(monkeypatch):
    def _fake_gemini(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return '{"action":"HOLD","confidence":0.8}', 10.0

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fake_gemini)

    parsed, meta = generate_shadow_json(
        ModelRole.REALTIME_A,
        "prompt",
        required_keys=("action", "confidence"),
        enabled=True,
    )

    assert parsed == {"action": "HOLD", "confidence": 0.8}
    assert meta["provider"] == "gemini"
    assert meta["fallback_reason"] is None


def test_gemini_env_helpers(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_SHADOW_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_GEMINI_MODEL_RESEARCH", "gemini-test-model")

    assert is_gemini_configured() is True
    assert gemini_shadow_enabled() is True
    assert resolve_gemini_model(ModelRole.RESEARCH) == "gemini-test-model"


def test_gemini_response_parser_extracts_candidate_text(monkeypatch):
    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{"text": '{"summary":"ok"}'}],
                    },
                }],
            }).encode("utf-8")

    def _fake_urlopen(req, timeout):
        assert req.headers["X-goog-api-key"] == "test-key"
        return _Resp()

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("engine.learn.ai_native.llm_client.urlopen", _fake_urlopen)

    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI,
        ModelRole.RESEARCH,
        "prompt",
        required_keys=("summary",),
    )

    assert parsed == {"summary": "ok"}
    assert meta["provider"] == "gemini"


def test_generate_json_missing_required_key_rejects(monkeypatch):
    def _fake_gemini(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return '{"summary":"ok"}', 10.0

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fake_gemini)

    parsed, meta = generate_json_with_provider(
        LLMProvider.GEMINI,
        ModelRole.RESEARCH,
        "prompt",
        required_keys=("summary", "ideas"),
    )

    assert parsed is None
    assert "missing_keys" in meta["fallback_reason"]


# ── IMP-328: role별 provider 라우팅 (ollama↔Gemini 역할 분리) ──

def test_resolve_provider_default_ollama(monkeypatch):
    """provider env 미설정 role 은 전부 OLLAMA (기존 동작 보존)."""
    for role in (ModelRole.SCENARIO, ModelRole.REALTIME_A, ModelRole.NIGHTLY):
        monkeypatch.delenv(f"CRYPTO_AINC_PROVIDER_{role.name}", raising=False)
        assert resolve_provider(role) == LLMProvider.OLLAMA


def test_resolve_provider_scenario_gemini_with_key(monkeypatch):
    """scenario provider=gemini + 키 있으면 GEMINI 로 라우팅."""
    monkeypatch.setenv("CRYPTO_AINC_PROVIDER_SCENARIO", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert resolve_provider(ModelRole.SCENARIO) == LLMProvider.GEMINI
    # 다른 role 은 영향 없음
    monkeypatch.delenv("CRYPTO_AINC_PROVIDER_REALTIME_A", raising=False)
    assert resolve_provider(ModelRole.REALTIME_A) == LLMProvider.OLLAMA


def test_resolve_provider_gemini_no_key_falls_back_ollama(monkeypatch):
    """gemini 지정해도 API 키 없으면 OLLAMA fallback (경로가 키 누락으로 안 죽게)."""
    monkeypatch.setenv("CRYPTO_AINC_PROVIDER_SCENARIO", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert resolve_provider(ModelRole.SCENARIO) == LLMProvider.OLLAMA


def test_generate_json_scenario_routes_to_gemini(monkeypatch):
    """SCENARIO provider=gemini 면 generate_json 이 ollama 안 거치고 Gemini 로 간다."""
    monkeypatch.setenv("CRYPTO_AINC_PROVIDER_SCENARIO", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _fake_gemini(model, prompt, timeout_s, num_predict=1024, temperature=0.2):
        return '{"scenario":"RANGE"}', 1.0

    def _fail_ollama(*a, **k):
        raise AssertionError("scenario must not hit ollama when provider=gemini")

    monkeypatch.setattr("engine.learn.ai_native.llm_client._gemini_generate_json", _fake_gemini)
    monkeypatch.setattr("engine.learn.ai_native.llm_client._ollama_generate_json", _fail_ollama)

    parsed, meta = generate_json(ModelRole.SCENARIO, "prompt", required_keys=("scenario",))
    assert parsed == {"scenario": "RANGE"}
    assert meta["provider"] == "gemini"
