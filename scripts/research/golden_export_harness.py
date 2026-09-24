#!/usr/bin/env python3
"""I30-a C30-11 golden primitive 공용 틀 — legacy_git_sha 고정 · Arm A 원천 무결 검증 · golden.v1 정준 줄 · 목록.

형식 = ARCHITECTURE §7-2 한 줄 정준 JSON
``{"schema":"golden.v1","primitive","case_id","legacy_symbol","legacy_git_sha","input","expected","compare"}``.
정준 인코딩 = §5-6(키 사전순, 구분자 ``,`` ``:``, float 금지 — 레거시 f64는 ``{"f64b": "<16 hex>"}``).
가격·수량·비율 = e8 정수, 시각 = epoch µs UTC(§5-1). Arm A 코드는 ``.venv-win`` 으로 **import만** 하고
(바이트코드도 쓰지 않는다), 불러온 모든 ``auto_trade`` 원천 파일이 ``LEGACY_GIT_SHA`` 커밋과 같은지 대조한 뒤에만 쓴다.

입력 단계(§7-2 ①)의 ``crypto_etl export-fixture`` 는 2026-09-25 현재 없어서, 사례 입력은 각
``golden_export_<p>.py`` 안의 대표·경계 사례로 고정한다.

실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_harness.py --list``
      → ``tests/v3/golden/primitive/*/cases.jsonl`` 검증 + ``golden_list.json``(소비 ID별 목록) 작성.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
ARM_A_SRC = ROOT / "00_auto_trade" / "src"
GOLDEN_ROOT = ROOT / "tests" / "v3" / "golden" / "primitive"
LIST_PATH = GOLDEN_ROOT / "golden_list.json"
SCHEMA = "golden.v1"
#: C10-14(kill 입력 단일화, a29b3043) 뒤의 HEAD. Arm A 원천의 마지막 변경 커밋은 a29b3043 이고 이 커밋까지 동일하다.
LEGACY_GIT_SHA = "75116beb8fe6ab5d638705c7f7fea422ee4e874a"

COMPARE_MODES: Mapping[str, str] = {
    "exact": "expected 의 모든 필드(정수·문자열·bool·null·배열)가 정확히 같아야 한다",
    "e8_round": "expected 의 *_f64b 는 레거시 f64 원값, *_e8_round 는 round_half_even(f64 × 1e8). "
    "v3 정수 결과는 *_e8_round 와의 차이 ≤ 1(e8 1단위)",
    "reject": "레거시가 예외(expected.error)를 냈다. v3 는 같은 입력을 거부(Err·Deny)해야 한다. 메시지는 참고용",
    "deny_superset": "레거시가 거절했다(expected.reasons). v3 는 거절해야 한다. v3 에 대응 축이 있는 레거시 사유는 "
    "그 v3 거절 사유를 포함해야 하고(대응표는 소비 ID가 구현 때 정한다), v3 가 폐기한 축(heat 등 D-8 A군)의 "
    "사유는 참고용이다. v3 전용 사유가 더 있어도 된다",
    "control": "대조군(레거시 허용). 단일 교란 사례의 원인을 귀속하는 데만 쓰고 v3 결과를 강제하지 않는다",
}


@dataclass(frozen=True)
class PrimitiveSpec:
    """golden primitive 1종의 동결 정의 (소비 ID·v3 owner·레거시 심볼)."""

    legacy_symbols: Tuple[str, ...]
    v3_owner: str
    consumers: Tuple[str, ...]
    checks: Tuple[str, ...]
    t_refs: Tuple[str, ...]
    verdict: str
    note: str


PRIMITIVE_CATALOG: Mapping[str, PrimitiveSpec] = {
    "stop_no_retreat": PrimitiveSpec(
        legacy_symbols=(
            "position/stops.py::enforce_no_retreat",
            "position/stops.py::apply_stop_update",
            "position/service.py::more_protective_stop",
        ),
        v3_owner="crypto-campaign::ratchet · crypto-shadow::protection(ProtectionState 필드별 version CAS)",
        consumers=("I30",),
        checks=("C70-03", "C70-09"),
        t_refs=("T31", "T32", "T103"),
        verdict="PORT-SEMANTICS",
        note="롱 = max·숏 = min, stale version = 거부(개선 여부보다 먼저), 비개선 = no-op, 비정상 가격은 버전 비교 전에 거부",
    ),
    "net_breakeven_line": PrimitiveSpec(
        legacy_symbols=("position/payoff.py::net_breakeven_price",),
        v3_owner="crypto-campaign::manage(규칙 C 문턱 평단 + c_rt · 절제 ⑦ B)",
        consumers=("I30",),
        checks=("C70-02", "C70-09", "C70-10"),
        t_refs=("T12",),
        verdict="ADAPT",
        note="레거시 = 대칭 편도 비용 f(왕복/2)·slip 0의 닫힌 식. v3 일반식(진입 f_m·청산 f_t·slip 분리)은 "
        "f_m = f_t = f, slip = 0에서 이 값과 같아야 한다",
    ),
    "leg_lifecycle": PrimitiveSpec(
        legacy_symbols=(
            "entry/lifecycle.py::reduce_leg",
            "entry/lifecycle.py::can_publish_setup_terminal",
        ),
        v3_owner="crypto-scenario::book(카드 단계·consume_key) · crypto-shadow::fills(주문 상태기계 EXEC-04)",
        consumers=("I27",),
        checks=("C50-06", "C50-09"),
        t_refs=("T06", "T18", "T20"),
        verdict="PORT-SEMANTICS",
        note="event_id 멱등(중복 = no-op, revision 검사보다 먼저) · revision +1 · 시각 역행 거부 · 종결 뒤 재무장 금지 · "
        "종결 뒤 늦은 체결 = PROTECTIVE_RECONCILE_REQUIRED. v3는 사전 트리거 상태와 주문 상태를 두 reducer로 나눈다",
    ),
    "isolated_liquidation_price": PrimitiveSpec(
        legacy_symbols=("risk/liquidation.py::projected_liquidation_price",),
        v3_owner="crypto-campaign::feasibility(liq_feasible)",
        consumers=("I29",),
        checks=("C60-05", "C60-09"),
        t_refs=("T14", "T84", "T131"),
        verdict="PORT-SEMANTICS",
        note="격리 청산가 롱 (qP − m)/(q(1 − mmr)) · 숏 (m + qP)/(q(1 + mmr)), m = qP/L. 레거시는 유지증거금 정액을 "
        "생략한다 = v3 mmr_cum 0(단일 티어, RISK-00 §3)과 같은 식",
    ),
    "venue_qty_filter": PrimitiveSpec(
        legacy_symbols=(
            "risk/models.py::VenueBracket.quantize_quantity",
            "risk/models.py::VenueBracket.meets_venue_minimums",
        ),
        v3_owner="crypto-domain InstrumentSpec · crypto-py quantize_from_f64_snap(float 기원 입력 전용, ARCH §5-2)",
        consumers=("I29",),
        checks=("C60-03", "C60-09"),
        t_refs=("T96",),
        verdict="PORT-SEMANTICS",
        note="floor(q/step), step의 1e-9 이내 부족만 다음 배수로 보정(_STEP_SNAP_FRACTION), 올림 금지, 1 step 미만·비유한 = 0. "
        "최소 수량·최소 명목 미달 = 불통과. 커널 정수 경로에는 snap이 없다",
    ),
    "add_risk_gate": PrimitiveSpec(
        legacy_symbols=("risk/management.py::evaluate_management_intent",),
        v3_owner="crypto-campaign::approval · crypto-campaign::{feasibility, protection_debt}",
        consumers=("I29", "I30"),
        checks=("C60-05", "C60-07", "C60-09", "C70-04", "C70-09"),
        t_refs=("T14", "T21", "T36", "T43", "T45"),
        verdict="ADAPT",
        note="위험 증가(ADD) 거절 축만 동결: 보호 부채·kill·미확인 주문·무보호·밴드가 stop 관통·stale 버전·소비된 leg·"
        "허용 밖 심볼·만료 의도·합산(blended) 청산 버퍼. 허용 사례의 수량(레거시 min-combine)은 v3 사이징(RISK-00)과 달라 동결하지 않는다",
    ),
}


# ---------------------------------------------------------------- 값 변환 (§5-1·§5-2·§5-6)


def e8_to_float(value: int) -> float:
    """e8 정수 → f64 (|n| < 2^53 이면 정확 반올림 나눗셈, ARCH §5-2)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("e8 value must be int")
    if abs(value) >= 2 ** 53:
        raise ValueError("e8 value out of exact f64 range")
    return value / 100_000_000


def float_to_e8_exact(value: float) -> int:
    """레거시가 입력 중 하나를 고르거나 정확한 10진 배수를 돌려준 f64 → e8 정수 (정확하지 않으면 실패)."""
    scaled = Decimal(repr(float(value))) * 100_000_000
    if scaled != scaled.to_integral_value():
        raise ValueError(f"f64 {value!r} is not an exact e8 multiple")
    return int(scaled)


def float_to_e8_round(value: float) -> int:
    """f64 → round_half_even(x × 1e8) (§5-2 stat → 정수 규칙, Decimal 정확 계산)."""
    return int((Decimal(float(value)) * 100_000_000).to_integral_value())


def f64b(value: float) -> Dict[str, str]:
    return {"f64b": struct.pack(">d", float(value)).hex()}


def from_f64b(value: Mapping[str, str]) -> float:
    return struct.unpack(">d", bytes.fromhex(value["f64b"]))[0]


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def us_to_datetime(value: int) -> datetime:
    return _EPOCH + timedelta(microseconds=value)


def datetime_to_us(value: datetime) -> int:
    delta = value - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def capture(fn: Callable[[], object]) -> Tuple[Optional[object], Optional[Dict[str, str]]]:
    """``fn()`` 결과 또는 예외 기록 ``{"error": 클래스, "error_message": 문자열}``."""
    try:
        return fn(), None
    except (ValueError, TypeError, KeyError) as exc:
        return None, {"error": type(exc).__name__, "error_message": str(exc)}


# ---------------------------------------------------------------- 정준 줄


def _reject_floats(value: object, path: str = "$") -> None:
    if isinstance(value, float):
        raise TypeError(f"float in golden payload at {path} (use e8 int or f64b)")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise TypeError(f"non-ASCII/non-str key at {path}")
            _reject_floats(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_floats(item, f"{path}[{index}]")
    elif isinstance(value, int) and not isinstance(value, bool) and not -(2 ** 63) <= value < 2 ** 63:
        raise TypeError(f"int outside i64 at {path}")


def canonical_line(payload: Mapping[str, object]) -> str:
    _reject_floats(payload)
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def golden_case(
    primitive: str,
    case_id: str,
    legacy_symbol: str,
    input_payload: Mapping[str, object],
    expected: Mapping[str, object],
    compare: str,
) -> Dict[str, object]:
    if primitive not in PRIMITIVE_CATALOG:
        raise KeyError(f"unknown primitive {primitive}")
    if legacy_symbol not in PRIMITIVE_CATALOG[primitive].legacy_symbols:
        raise KeyError(f"{legacy_symbol} is not a declared legacy symbol of {primitive}")
    if compare not in COMPARE_MODES:
        raise KeyError(f"unknown compare mode {compare}")
    return {
        "schema": SCHEMA,
        "primitive": primitive,
        "case_id": case_id,
        "legacy_symbol": legacy_symbol,
        "legacy_git_sha": LEGACY_GIT_SHA,
        "input": dict(input_payload),
        "expected": dict(expected),
        "compare": compare,
    }


# ---------------------------------------------------------------- Arm A 원천 무결


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def prepare_legacy_imports() -> None:
    """Arm A 를 import 가능하게 하되 바이트코드를 쓰지 않는다. 고정 커밋이 HEAD 조상인지 확인한다."""
    sys.dont_write_bytecode = True
    _git("cat-file", "-e", f"{LEGACY_GIT_SHA}^{{commit}}")
    _git("merge-base", "--is-ancestor", LEGACY_GIT_SHA, "HEAD")
    if str(ARM_A_SRC) not in sys.path:
        sys.path.insert(0, str(ARM_A_SRC))


def verify_loaded_legacy_sources() -> int:
    """불러온 ``auto_trade`` 원천 파일이 전부 ``LEGACY_GIT_SHA`` 와 같은지 대조한다(다르면 실패)."""
    loaded: List[str] = []
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if not path:
            continue
        resolved = Path(path).resolve()
        try:
            loaded.append(resolved.relative_to(ROOT).as_posix())
        except ValueError:
            continue
    legacy = sorted(p for p in loaded if p.startswith("00_auto_trade/src/auto_trade/"))
    if not legacy:
        raise RuntimeError("no Arm A module was imported")
    dirty = _git("diff", "--name-only", LEGACY_GIT_SHA, "--", *legacy).split()
    if dirty:
        raise RuntimeError(f"legacy sources differ from {LEGACY_GIT_SHA}: {dirty}")
    return len(legacy)


# ---------------------------------------------------------------- 쓰기·목록


def write_cases(primitive: str, cases: Sequence[Mapping[str, object]], out: Path) -> Tuple[int, str]:
    seen = set()
    lines = []
    for case in cases:
        if case["primitive"] != primitive:
            raise ValueError("primitive mismatch")
        if case["case_id"] in seen:
            raise ValueError(f"duplicate case_id {case['case_id']}")
        seen.add(case["case_id"])
        lines.append(canonical_line(case))
    data = ("\n".join(lines) + "\n").encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return len(lines), hashlib.sha256(data).hexdigest()


def run_exporter(
    primitive: str,
    build_cases: Callable[[], Sequence[Mapping[str, object]]],
    argv: Optional[Sequence[str]] = None,
) -> int:
    """``golden_export_<p>.py`` 공통 진입점: 고정 커밋 확인 → 사례 생성 → 원천 대조 → cases.jsonl."""
    parser = argparse.ArgumentParser(description=f"golden export: {primitive}")
    parser.add_argument("--out", type=Path, default=GOLDEN_ROOT / primitive / "cases.jsonl")
    args = parser.parse_args(argv)
    prepare_legacy_imports()
    cases = build_cases()
    legacy_files = verify_loaded_legacy_sources()
    rows, digest = write_cases(primitive, cases, args.out)
    print(
        f"golden_export primitive={primitive} rows={rows} legacy_git_sha={LEGACY_GIT_SHA} "
        f"legacy_files={legacy_files} sha256={digest}"
    )
    return 0


def build_list() -> Dict[str, object]:
    """cases.jsonl 전부를 검증해 소비 ID별 golden 목록을 만든다."""
    primitives: Dict[str, object] = {}
    consumers: Dict[str, List[str]] = {}
    for name, spec in sorted(PRIMITIVE_CATALOG.items()):
        path = GOLDEN_ROOT / name / "cases.jsonl"
        raw = path.read_bytes()
        rows = 0
        modes: Dict[str, int] = {}
        symbols = set()
        for line in raw.decode("utf-8").splitlines():
            record = json.loads(line)
            if canonical_line(record) != line:
                raise ValueError(f"{path}: non-canonical line {rows + 1}")
            if (
                record["schema"] != SCHEMA
                or record["primitive"] != name
                or record["legacy_git_sha"] != LEGACY_GIT_SHA
                or record["compare"] not in COMPARE_MODES
                or record["legacy_symbol"] not in spec.legacy_symbols
            ):
                raise ValueError(f"{path}: invalid header on line {rows + 1}")
            rows += 1
            modes[record["compare"]] = modes.get(record["compare"], 0) + 1
            symbols.add(record["legacy_symbol"])
        primitives[name] = {
            "cases": f"{name}/cases.jsonl",
            "rows": rows,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "compare_counts": dict(sorted(modes.items())),
            "legacy_symbols": list(spec.legacy_symbols),
            "legacy_symbols_covered": sorted(symbols),
            "generator": f"scripts/research/golden_export_{name}.py",
            "v3_owner": spec.v3_owner,
            "consumers": list(spec.consumers),
            "checks": list(spec.checks),
            "t_refs": list(spec.t_refs),
            "verdict": spec.verdict,
            "note": spec.note,
        }
        for consumer in spec.consumers:
            consumers.setdefault(consumer, []).append(name)
    return {
        "schema": "golden_list.v1",
        "frozen_by": "I30-a C30-11",
        "legacy_git_sha": LEGACY_GIT_SHA,
        "legacy_root": "00_auto_trade/src/auto_trade",
        "row_format": "ARCHITECTURE.md §7-2 golden.v1",
        "interpreter": ".venv-win/Scripts/python.exe (read-only)",
        "compare_modes": dict(COMPARE_MODES),
        "consumers": {key: sorted(value) for key, value in sorted(consumers.items())},
        "primitives": primitives,
        "total_rows": sum(item["rows"] for item in primitives.values()),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--list", action="store_true", help="golden_list.json 작성")
    args = parser.parse_args(argv)
    if not args.list:
        parser.error("--list 만 지원한다(사례 생성은 golden_export_<p>.py)")
    listing = build_list()
    LIST_PATH.write_text(
        json.dumps(listing, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    counts = " ".join(f"{k}={len(v)}" for k, v in listing["consumers"].items())
    print(
        f"golden_list primitives={len(listing['primitives'])} total_rows={listing['total_rows']} "
        f"consumers[{counts}] legacy_git_sha={LEGACY_GIT_SHA}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
