"""무기 소스가 선언한 다이얼 **접근자 계약**의 SSOT — 이름·default·범위를 AST 로 읽는다.

왜 소스를 읽나: 무기의 다이얼 도메인은 manifest 가 아니라 detector 본문의
``parameter(context, name, default, lower=, upper=)`` / ``integer_parameter(...)`` 가 소유한다
(:mod:`auto_trade.strategies.primitives`). 그 범위는 **런타임 판독 시점**에만 강제되므로, 범위를
벗어난 백테스트 오버라이드는 조립을 통과하고 런이 몇 시간 돈 **뒤에**
``DetectorConfigurationError`` 로 셀마다 죽는다(후보 0 인 "정상" 성적표 =
``replay/driver._refuse_misconfigured_run`` 이 사후에 잡던 것). 여기서 같은 선언을 정적으로
읽어 :func:`~auto_trade.app.composition._apply_parameter_overrides` 가 **조립에서** 거절한다.

읽는 대상은 무기 폴더의 세 파일뿐이다(:data:`ACCESSOR_FILES`) — 다이얼 읽기를 공용 프리미티브로
옮기면 이 인구조사가 조용히 눈이 머는데, 그것이 미러 detector 병합(S09)에서 "다이얼 읽기는
무기 파일에 남긴다"는 규칙의 이유다.

정적으로 못 읽는 형태(지역변수·표현식 default/bound)는 **추정하지 않고** 그 축을 ``None`` 으로
남긴다 — 없는 제약을 지어내지 않는다(0-A). 다만 못 읽은 것을 **통과로 읽지도 않는다**
(2026-09-09 Codex astra S2): 범위를 못 읽은 지점은 그 키의 오버라이드를, 다이얼 이름조차 못 읽은
지점은 그 무기의 오버라이드 전부를 사유 ``accessor_unresolved`` 로 거절한다 — 인구조사의 눈먼
자리가 곧 검사 면제가 되면 이 게이트는 있으나 마나다. 같은 이유로 호출 형태도 별칭 import·
키워드 인자·모듈 속성 호출까지 본다. 값 판정 자체는 :meth:`ParameterAccessor.violation` 하나가
소유하고, 그 식은 런타임 접근자의 부등호를 그대로 따른다(두 곳이 다른 규칙을 갖는 이원화 금지).
"""

from __future__ import annotations

import ast
import importlib
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

#: 무기 폴더에서 런타임 다이얼 판독이 일어나는 파일 전량 (manifest.py 는 선언, 여기는 소비).
ACCESSOR_FILES: tuple[str, ...] = ("detectors.py", "blueprint.py", "evaluators.py")
_ACCESSOR_FUNCTIONS = ("parameter", "integer_parameter")
#: 정적으로 해석되지 않은 판독 지점 때문에 오버라이드를 거절할 때 쓰는 사유 어휘.
ACCESSOR_UNRESOLVED = "accessor_unresolved"


@dataclass(frozen=True)
class ParameterAccessor:
    """한 detector 판독 지점이 선언한 다이얼 계약 (이름·default·도메인)."""

    strategy_id: str
    name: str
    file_name: str
    lineno: int
    #: 정적으로 해석된 default. ``None`` = 지역변수·표현식이라 이 검사의 대상이 아니다.
    default: float | None
    lower: float | None
    upper: float | None
    lower_inclusive: bool
    integer: bool
    #: 정적으로 못 읽은 도메인 축 이름들(``lower``/``upper``). 비어 있지 않으면 이 지점이
    #: 값을 어떻게 판정하는지 모르므로, 그 키의 오버라이드는 **거절**된다(fail-closed).
    unresolved: tuple[str, ...] = ()

    @property
    def site(self) -> str:
        return f"{self.strategy_id}/{self.file_name}:{self.lineno}"

    def violation(self, value: float) -> str | None:
        """``value`` 가 이 판독 지점에서 거절되는 이유 — 통과하면 ``None``.

        부등호는 ``strategy/primitives.parameter`` 와 같다: 하한은 기본 **배타**이고
        ``lower_inclusive`` 일 때만 포함, 상한은 포함. ``integer_parameter`` 는 하한 포함 +
        정수 요구다.

        도메인을 못 읽은 지점은 "제약 없음"이 아니라 **거절**이다: 범위를 모르는 채 통과시키면
        그 런은 매 틱 ``DetectorConfigurationError`` 로 죽고 후보 0 인 정상처럼 보이는 성적표가
        남는다(2026-09-09 Codex astra S2 — 조용한 통과 금지).
        """
        if self.unresolved:
            return (
                f"{self.name}={float(value)!r} cannot be checked: {ACCESSOR_UNRESOLVED} "
                f"({'/'.join(self.unresolved)} is not a static literal) ({self.site})"
            )
        number = float(value)
        if not math.isfinite(number):
            return f"{self.name} must be finite ({self.site})"
        if self.lower is not None:
            if self.lower_inclusive and number < self.lower:
                return (
                    f"{self.name}={number!r} is below the detector bound "
                    f"[{self.lower}, {self.upper}] ({self.site})"
                )
            if not self.lower_inclusive and number <= self.lower:
                return (
                    f"{self.name}={number!r} is not above the exclusive lower bound "
                    f"{self.lower} ({self.site})"
                )
        if self.upper is not None and number > self.upper:
            return (
                f"{self.name}={number!r} is above the detector bound "
                f"{self.upper} ({self.site})"
            )
        if self.integer and not number.is_integer():
            return f"{self.name}={number!r} must be an integer ({self.site})"
        return None


def _weapon_directory(strategy_id: str) -> Path:
    # 지연 임포트: ``strategies/__init__`` 가 이 모듈 쪽을 끌어오는 방향이 정상이라, 여기서
    # 모듈 최상단에 되짚으면 순환이 된다. 인구조사는 조립·테스트에서만 불린다.
    import auto_trade.strategies as strategies_package

    directory = strategies_package.weapon_directory(strategy_id)
    if directory is None:
        # 없는 무기는 빈 폴더와 같게 다룬다 — 호출자가 "판독 지점 0" 으로 거절한다.
        return strategies_package.weapon_family_roots()[0] / strategy_id
    return directory


def _weapon_module(strategy_id: str) -> str:
    import auto_trade.strategies as strategies_package

    module_name = strategies_package.weapon_package_name(strategy_id)
    if module_name is None:
        raise ModuleNotFoundError(f"unknown weapon package: {strategy_id}")
    return module_name


def _resolved_name(strategy_id: str, file_name: str, identifier: str) -> float | None:
    module = importlib.import_module(
        f"{_weapon_module(strategy_id)}.{file_name[:-3]}"
    )
    value = getattr(module, identifier, None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None  # 수치가 아닌 이름은 이 검사의 대상이 아니다
    return float(value)


def _static_number(
    node: ast.AST | None, strategy_id: str, file_name: str
) -> float | None:
    """AST 노드에서 **정적으로 확정되는** 수치만 뽑는다 (아니면 ``None``).

    형태 3가지: 리터럴 · ``float(<리터럴>)`` · 모듈 상수 이름(그 모듈을 임포트해 해석 —
    2026-08-16 검수 S2: 이름 default 를 건너뛰면 상수를 바꿔도 SPEC 과의 드리프트가 안 보인다).
    """
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, bool):
            return None
        return float(node.value)
    if (
        isinstance(node, ast.Call)
        and getattr(node.func, "id", "") == "float"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, (int, float))
        and not isinstance(node.args[0].value, bool)
    ):
        return float(node.args[0].value)
    if isinstance(node, ast.Name):
        return _resolved_name(strategy_id, file_name, node.id)
    return None


def _accessor_bindings(tree: ast.AST) -> dict[str, str]:
    """이 파일에서 접근자를 가리키는 **지역 이름** → 정식 이름.

    별칭 import(``from ... import parameter as dial``)를 놓치면 그 파일의 판독 지점이 통째로
    인구조사 밖으로 사라진다 — 도메인 밖 오버라이드가 "판독 지점 없음"으로 조용히 통과한다.
    """
    bindings = {name: name for name in _ACCESSOR_FUNCTIONS}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for alias in node.names:
            canonical = alias.name.rsplit(".", 1)[-1]
            if canonical in _ACCESSOR_FUNCTIONS and alias.asname:
                bindings[alias.asname] = canonical
    return bindings


def _accessor_function(node: ast.Call, bindings: Mapping[str, str]) -> str | None:
    """``node`` 가 접근자 호출이면 그 정식 이름, 아니면 ``None``."""
    func = node.func
    if isinstance(func, ast.Name):
        return bindings.get(func.id)
    if isinstance(func, ast.Attribute) and func.attr in _ACCESSOR_FUNCTIONS:
        return func.attr
    return None


def _scan_weapon(
    strategy_id: str,
) -> tuple[tuple[ParameterAccessor, ...], tuple[str, ...]]:
    """그 무기 소스의 판독 지점 전량 + **어떤 다이얼을 읽는지조차 못 읽은** 지점 전량.

    두 번째 값이 비어 있지 않으면 그 무기의 오버라이드는 어느 키든 "범위 안"이라 말할 수 없다
    (그 지점이 바로 그 키를 읽고 있을 수 있다) — :func:`parameter_bound_violations` 가 전부
    거절한다.
    """
    directory = _weapon_directory(strategy_id)
    found: list[ParameterAccessor] = []
    unreadable: list[str] = []
    for file_name in ACCESSOR_FILES:
        path = directory / file_name
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bindings = _accessor_bindings(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = _accessor_function(node, bindings)
            if function is None:
                continue
            site = f"{strategy_id}/{file_name}:{node.lineno}"
            keywords = {item.arg: item.value for item in node.keywords}
            if None in keywords:  # ``**kwargs`` — 어떤 축이 실렸는지 모른다
                unreadable.append(f"{site} passes ** keywords to {function}")
                continue
            # ``parameter(context, name, default, *, lower, upper)`` — 이름·default 는
            # 위치 또는 키워드로 올 수 있다(키워드 호출을 놓치면 그 지점이 사라진다).
            key = node.args[1] if len(node.args) > 1 else keywords.get("name")
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                unreadable.append(f"{site} does not name its dial with a literal")
                continue
            default_node = (
                node.args[2] if len(node.args) > 2 else keywords.get("default")
            )
            integer = function == "integer_parameter"
            inclusive_node = keywords.get("lower_inclusive")
            # 하한 포함 여부를 못 읽으면 **배타**(더 좁은 쪽)로 읽는다 — 이 축의 모호함은
            # 통과가 아니라 거절 방향이라 fail-closed 를 이미 만족한다.
            lower_inclusive = (
                True
                if integer
                else bool(
                    isinstance(inclusive_node, ast.Constant) and inclusive_node.value
                )
            )
            lower = _static_number(keywords.get("lower"), strategy_id, file_name)
            upper = _static_number(keywords.get("upper"), strategy_id, file_name)
            unresolved = tuple(
                axis
                for axis, value in (("lower", lower), ("upper", upper))
                if value is None
            )
            found.append(
                ParameterAccessor(
                    strategy_id=strategy_id,
                    name=key.value,
                    file_name=file_name,
                    lineno=node.lineno,
                    default=_static_number(default_node, strategy_id, file_name),
                    lower=lower,
                    upper=upper,
                    lower_inclusive=lower_inclusive,
                    integer=integer,
                    unresolved=unresolved,
                )
            )
    return tuple(found), tuple(unreadable)


def weapon_parameter_accessors(strategy_id: str) -> tuple[ParameterAccessor, ...]:
    """그 무기 소스의 다이얼 판독 지점 전량 (선언 순서)."""
    return _scan_weapon(strategy_id)[0]


def weapon_unresolved_accessor_sites(strategy_id: str) -> tuple[str, ...]:
    """다이얼 **이름**조차 정적으로 못 읽은 판독 지점 전량 (비어 있어야 정상)."""
    return _scan_weapon(strategy_id)[1]


def accessor_defaults(strategy_id: str) -> tuple[tuple[str, float, int, str], ...]:
    """드리프트 검사용 (키, default, 줄번호, 파일) — default 를 정적으로 읽은 지점만."""
    return tuple(
        (item.name, item.default, item.lineno, item.file_name)
        for item in weapon_parameter_accessors(strategy_id)
        if item.default is not None
    )


def parameter_bound_violations(
    strategy_id: str, overrides: Mapping[str, float]
) -> tuple[str, ...]:
    """오버라이드 값이 그 무기의 판독 지점 도메인 밖이면 그 자리를 그대로 말한다.

    한 키를 여러 detector 가 서로 다른 범위로 읽을 수 있으므로 **판독 지점 전수**를 본다 —
    하나라도 거절하면 그 런은 그 detector 에서 죽는다.

    인구조사가 못 읽은 지점이 있으면 그것도 거절이다(``accessor_unresolved``): 다이얼 이름을
    못 읽은 지점은 그 무기의 오버라이드 전부를, 범위를 못 읽은 지점은 그 키를 막는다. 조용한
    통과는 "제약이 없다"가 아니라 "제약을 못 봤다"이므로 통과로 읽지 않는다.
    """
    if not overrides:
        return ()
    accessors, unreadable = _scan_weapon(strategy_id)
    messages: list[str] = []
    for key in sorted(overrides):
        for site in unreadable:
            messages.append(f"{key} cannot be checked: {ACCESSOR_UNRESOLVED} — {site}")
        for accessor in accessors:
            if accessor.name != key:
                continue
            violation = accessor.violation(overrides[key])
            if violation is not None:
                messages.append(violation)
    return tuple(messages)


def declared_names(accessors: Iterable[ParameterAccessor]) -> frozenset[str]:
    return frozenset(item.name for item in accessors)


__all__ = [
    "ACCESSOR_FILES",
    "ACCESSOR_UNRESOLVED",
    "ParameterAccessor",
    "accessor_defaults",
    "declared_names",
    "parameter_bound_violations",
    "weapon_parameter_accessors",
    "weapon_unresolved_accessor_sites",
]
