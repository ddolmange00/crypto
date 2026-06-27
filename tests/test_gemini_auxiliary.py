import json

from scripts.llm import gemini_auxiliary as aux


def test_build_aux_prompt_redaction_instruction_present():
    prompt = aux.build_aux_prompt("research", "source text")
    assert "Return strict JSON" in prompt
    assert "redact" in prompt
    assert "SOURCE MATERIAL" in prompt


def test_gemini_auxiliary_requires_external_ack(capsys):
    code = aux.main(["--role", "research"])
    captured = capsys.readouterr()

    assert code == 2
    assert "--allow-external" in captured.err


def test_gemini_auxiliary_requires_key(monkeypatch, tmp_path, capsys):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("hello", encoding="utf-8")
    monkeypatch.setattr(aux, "is_gemini_configured", lambda: False)

    code = aux.main([
        "--role", "research",
        "--prompt-file", str(prompt),
        "--allow-external",
    ])
    captured = capsys.readouterr()

    assert code == 2
    assert "GEMINI_API_KEY" in captured.err


def test_gemini_auxiliary_writes_json_output(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.md"
    out = tmp_path / "out.json"
    prompt.write_text("hello", encoding="utf-8")
    monkeypatch.setattr(aux, "is_gemini_configured", lambda: True)

    def _fake_generate(provider, role, prompt_text, **kwargs):
        assert provider.value == "gemini"
        assert role.value == "research"
        assert kwargs["required_keys"] == ("summary", "ideas", "safety_checks", "deferred_items")
        return {
            "summary": "ok",
            "ideas": [],
            "safety_checks": [],
            "deferred_items": [],
        }, {"provider": "gemini", "fallback_reason": None}

    monkeypatch.setattr(aux, "generate_json_with_provider", _fake_generate)

    code = aux.main([
        "--role", "research",
        "--prompt-file", str(prompt),
        "--out", str(out),
        "--allow-external",
    ])

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["result"]["summary"] == "ok"
