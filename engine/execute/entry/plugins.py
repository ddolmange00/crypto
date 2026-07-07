from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EntrySignalPlugin:
    """Signal-function plugin wrapper inside the fixed entry pipeline."""

    plugin_id: str
    env_key: str
    engine: Any
    stage: str = "signal_functions"

    @property
    def engine_class_name(self) -> str:
        return type(self.engine).__name__

    @property
    def engine_name(self) -> str:
        # 2026-07-07 버그fix: 기존엔 engine_logical_name(inner) 그대로라 suffix 미제거
        # 클래스명("FearGreedExtremeEngine")이 반환됐고, lifecycle/registry 정식 논리명
        # ("FearGreedExtreme")과 키공간이 갈라져 **플러그인 엔진 전체가 정비 OFF 불가**였다
        # (active_subset이 래퍼의 이 프로퍼티를 resolve — 코어 엔진만 매칭되던 latent bug).
        # 정식 resolve 규칙(명시 engine_name 속성 → override map → suffix-strip)으로 통일.
        # import는 호출 시점(순환 import 방지 — execute.entry ↔ decide.signal).
        from engine.decide.signal.engine_registry import resolve_logical_name
        return resolve_logical_name(self.engine)

    def evaluate(self, snapshot: Any) -> Any:
        return self.engine.evaluate(snapshot)


def engine_class_name(item: Any) -> str:
    return str(getattr(item, "engine_class_name", "") or type(item).__name__)


__all__ = ("EntrySignalPlugin", "engine_class_name")
