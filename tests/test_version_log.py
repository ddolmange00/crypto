"""Phase 2 — version_log SSOT (build_id 도장 + 변경일지) 단위 테스트."""
from __future__ import annotations

import importlib

import engine.learn.review.version_log as v


def _isolate(tmp_path, monkeypatch):
    """VERSION_LOG_PATH 를 tmp 로 격리 + 캐시/ env 초기화."""
    monkeypatch.delenv(v.ENV_BUILD_ID, raising=False)
    monkeypatch.setattr(v, "VERSION_LOG_PATH", tmp_path / "version_log.jsonl")
    monkeypatch.setattr(v, "_cache", {"mtime": None, "build_id": None})


def test_current_build_id_empty_is_unset(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert v.current_build_id() == v.UNSET_BUILD_ID


def test_append_and_current_returns_latest(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    v.append_version("v-20260603-a", "SEQ 임계 상향", ["CRYPTO_SEQ_RR_ENTER_NOW"])
    v.append_version("v-20260603-b", "Kelly 0.5→0.4", ["CRYPTO_KELLY_FRACTION"])
    assert v.current_build_id() == "v-20260603-b"   # 최신 1건
    entries = v.load_version_log()
    assert [e["build_id"] for e in entries] == ["v-20260603-a", "v-20260603-b"]
    assert entries[0]["flags_changed"] == ["CRYPTO_SEQ_RR_ENTER_NOW"]
    assert entries[0]["date"] == entries[0]["ts"][:10]


def test_env_override_wins(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    v.append_version("v-from-file", "x")
    monkeypatch.setenv(v.ENV_BUILD_ID, "v-forced")
    assert v.current_build_id() == "v-forced"   # env > version_log


def test_append_requires_build_id(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    try:
        v.append_version("", "note")
    except ValueError:
        pass
    else:
        raise AssertionError("빈 build_id 는 ValueError 여야 함")


def test_suggest_build_id_increments(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert v.suggest_build_id("2026-06-03", existing=[]) == "v-20260603-a"
    existing = [{"build_id": "v-20260603-a"}, {"build_id": "v-20260603-b"}]
    assert v.suggest_build_id("2026-06-03", existing=existing) == "v-20260603-c"
    # 다른 날짜는 a 부터
    assert v.suggest_build_id("2026-06-04", existing=existing) == "v-20260604-a"


def test_append_rejects_duplicate_build_id(tmp_path, monkeypatch):
    """Codex S0: 중복 build_id 는 하드 거부(epoch 귀속 오염 방지)."""
    _isolate(tmp_path, monkeypatch)
    v.append_version("v-20260603-a", "first")
    try:
        v.append_version("v-20260603-a", "dup")
    except ValueError:
        pass
    else:
        raise AssertionError("중복 build_id 는 ValueError 여야 함")
    # 다른 id 는 정상
    v.append_version("v-20260603-b", "ok")
    assert len(v.load_version_log()) == 2


def test_current_build_id_failsoft_never_raises(tmp_path, monkeypatch):
    """Codex S1: version_log 가 디렉터리/권한오류여도 current_build_id 는 raise 금지.

    매매 write 임계영역에서 호출되므로 build_id 때문에 trade write 가 깨지면 안 된다.
    VERSION_LOG_PATH 를 '디렉터리'로 두면 read_text 가 IsADirectoryError(OSError) → fail-soft.
    """
    _isolate(tmp_path, monkeypatch)
    bad = tmp_path / "version_log.jsonl"
    bad.mkdir()  # 파일이 아니라 디렉터리 → read_text 시 OSError
    monkeypatch.setattr(v, "VERSION_LOG_PATH", bad)
    # raise 하지 않고 fallback 반환해야 함
    assert v.load_version_log() == []
    assert v.current_build_id() == v.UNSET_BUILD_ID


def test_corrupt_line_skipped(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    v.VERSION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    v.VERSION_LOG_PATH.write_text(
        '{"build_id":"v-ok","note":"good"}\nNOT_JSON\n\n', encoding="utf-8"
    )
    entries = v.load_version_log()
    assert [e["build_id"] for e in entries] == ["v-ok"]   # 손상 줄 skip, 정상만
