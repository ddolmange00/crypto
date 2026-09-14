"""옛 패키지 경로 → 새 경로 **별칭** (R1 디렉터리 이동, 2026-09-14).

한 릴리스만 유지하는 호환 계층이다. 복사본을 만들지 않고 ``sys.modules`` 에 새
모듈 객체를 그대로 다시 등록한다 — durable 원장·설정 문자열에 박힌 옛
``module:qualname``(``position/evaluations.py`` 의 ``$dataclass``,
``app/composition.py`` 의 설정 모듈명)이 디코드될 때 **같은 클래스 객체**를
돌려줘야 ``isinstance``·dataclass 재구성이 깨지지 않기 때문이다.

별칭은 옛 패키지의 ``__init__.py`` 가 import 될 때만 설치된다(사전 훅 없음).
파이썬 import 기계는 하위 모듈을 찾기 전에 부모 패키지를 먼저 import 하므로,
``import auto_trade.market_data.capture`` 는 이 shim 이 등록해 둔 항목을 만나 새
모듈을 그대로 받는다.
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
from types import ModuleType
from typing import Iterator, Mapping, Sequence, Tuple


def _walk(package: ModuleType, exclude: Sequence[str] = ()) -> Iterator[Tuple[str, ModuleType]]:
    """``package`` 하위 전 모듈을 (상대 이름, 모듈) 로 내놓는다 — import 실패는 숨기지 않는다."""
    search = getattr(package, "__path__", None)
    if search is None:
        return
    prefix = package.__name__ + "."
    for info in pkgutil.iter_modules(list(search)):
        if info.name in exclude:
            continue
        module = importlib.import_module(prefix + info.name)
        yield info.name, module
        if info.ispkg:
            for tail, nested in _walk(module):
                yield f"{info.name}.{tail}", nested


def _bind(old_name: str, module: ModuleType) -> None:
    if sys.modules.get(old_name) is module:
        return
    sys.modules[old_name] = module


def alias_package(old_name: str, new_name: str, exclude: Sequence[str] = ()) -> ModuleType:
    """옛 패키지 이름 전체(하위 모듈 포함)를 새 패키지의 동일 객체로 등록한다.

    ``exclude`` 는 새 패키지의 **직계 자식 중** 옛 이름 공간에 없던 것(예:
    ``strategies/<family>/`` — 옛 ``strategy/`` 에는 없던 무기 폴더)을 뺀다.
    """
    package = importlib.import_module(new_name)
    for tail, module in _walk(package, tuple(exclude)):
        _bind(f"{old_name}.{tail}", module)
    sys.modules[old_name] = package
    return package


def alias_module(old_name: str, new_name: str) -> ModuleType:
    """옛 단일 모듈 이름을 새 모듈의 동일 객체로 등록한다."""
    module = importlib.import_module(new_name)
    sys.modules[old_name] = module
    return module


def alias_children(old_package: str, mapping: Mapping[str, str]) -> None:
    """옛 패키지의 **자식별로** 새 위치가 다를 때 (무기 → family 폴더)."""
    shim = sys.modules[old_package]
    for child, new_name in mapping.items():
        package = importlib.import_module(new_name)
        for tail, module in _walk(package):
            _bind(f"{old_package}.{child}.{tail}", module)
        _bind(f"{old_package}.{child}", package)
        setattr(shim, child, package)
