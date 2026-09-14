"""A/B 대조 실험 러너 — 두 **구현 트리**를 같은 조건으로 돌려 Δℓ_d 로 판정한다 (R4 §4).

무엇을 비교하나: 정책 A 와 정책 B 를 "같은 시장경로·공유자본·실행모델" 위에서 돌리고, 주
통계량은 **KST 달력일 로그수익의 차** Δℓ_d = ℓ_d(B) − ℓ_d(A) 다. 같은 거래만 추려 짝짓거나
심볼별 독립 계좌를 합산하는 비교는 계약 위반이다(§15.4 비교 계약) — 그래서 이 러너는 각
구현의 **전체 평가자산 경로**만 보고, 거래 단위 대응은 아예 만들지 않는다.

왜 별도 프로세스인가: 두 구현은 서로 다른 소스 트리(git worktree)다. 한 프로세스에 두 버전의
``auto_trade`` 를 import 할 수 없으므로 각 팔을 자식 프로세스로 돌리고 ``PYTHONPATH`` 로 그
트리를 가리킨다. 그 트리의 바이트가 ``runtime_source_content_digest`` 로 들어가므로 두 팔은
**자동으로 다른 run_id** 를 갖는다 — 라벨을 믿는 것이 아니라 내용이 분리를 증명한다. 러너는
두 digest 가 실제로 다른지 확인하고, 같으면 실험을 거절한다(같은 코드를 A/B 라 부르는 것이
대조 실험의 가장 흔한 거짓말이다).

무엇을 **판정하지 않나**: 이 러너는 성과를 주장하지 않는다. 짧은 창의 결과는 거의 항상
``INCONCLUSIVE`` 이고 그것이 정상이다 — 판정을 만드는 것은 창의 길이와 표본이지 러너가 아니다.

**A 팔(구 정책) 트리 구성 규칙** — 2026-09-08 검수 S1 이 잡은 실패에서 나온 계약이다. 첫 실행의
A 트리는 pre-S03 커밋의 *일부* 파일만 되돌린 하이브리드였고, 되돌리지 않은 무기(RF1)의 호출이
되돌린 프리미티브의 구형 계약과 충돌해 그 무기가 매 스캔 TypeError 로 죽었다 — 그 상태로 나온
"A 팔 6 진입"은 정책 A 의 성적이 아니라 **부서진 트리**의 성적이다. 규칙:

1. 결정 계층은 **한 커밋에서 통째로** 가져온다: ``git diff --name-only <base> HEAD -- <pkg>`` 가
   내놓는 파일 중 ``risk/**``·``scenario/**``·``weapons/**``·``entry/**``·``strategy/**``·
   ``app/{entry_execution,entry_service,manage_execution,opportunity_gate,bootstrap}.py``·
   ``execution_costs.py`` 전량(그 커밋에 없던 파일은 삭제). 일부만 되돌리면 같은 계층 안에서
   두 판의 계약이 만난다(위 사고 — 무기는 새 판, 그 무기가 부르는 프리미티브는 옛 판).
   ``strategy/**``·``entry/**`` 를 함께 되돌리는 이유도 같다: 무기 manifest·SPEC 접근자와
   진입 intent 는 무기가 딛는 계약이다.
2. 하니스(``replay/**``·``learn/**``·``infra/**``·``observe/**``·``manage/**``·``execute/**``)는
   **현재 트리**를 쓴다 — 두 팔이 같은 측정기로 채점돼야 Δℓ 가 정책 차이를 잰다. ``app/
   bootstrap.py`` 는 결정 계층의 조립 루트라 되돌리되, 하니스가 요구하는 seam(성숙 다이얼·
   ``correlation_clusters_for``)만 그 위에 이식한다.
3. 조립되는지 **먼저 확인**한다: :func:`assert_arm_assembles` 가 그 트리에서 무기 전량을
   조립해(fail-closed 레지스트리) 실패하면 실험을 시작하지 않는다.
4. 돌고 나서도 확인한다: 스캔 오류(``funnel.scan_errors``)가 한 건이라도 있으면 그 팔은
   측정이 아니라 고장이므로 러너가 결과를 **거절**한다.

사용::

    PYTHONPATH=00_auto_trade/src python3 -m auto_trade.research.replay.experiment \\
        --datasets data/replay/datasets/<btc>,data/replay/datasets/<eth> \\
        --arm-a-source /path/to/worktree-A/00_auto_trade/src \\
        --arm-b-source 00_auto_trade/src \\
        --runs-root %TEMP%/replay-runs --out %TEMP%/experiment.json \\
        --step 5m --warmup-ticks 6048 --max-ticks 300

**팔의 두 번째 축 = 번들**(S09): 같은 소스 트리 위에서 다이얼(``parameter_overrides``)·로스터
가정(``force_state``)·관리 매뉴얼만 다른 A/B 도 같은 러너로 돈다. 그때 두 팔을 가르는 것은
코드가 아니라 번들이므로, 동일성 거절은 "소스도 번들도 같다"일 때만 걸린다::

    ... --arm-a-source 00_auto_trade/src --arm-b-source 00_auto_trade/src \\
        --arm-a-bundle data/replay/bundles/<base>.json \\
        --arm-b-bundle data/replay/bundles/<relaxed>.json
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from auto_trade.research.learn.acceptance import AcceptanceSpec
from auto_trade.research.learn.paired_block import (
    ALTERNATIVE_GREATER,
    DEFAULT_ALPHA,
    DEFAULT_RESAMPLES,
    PairedBlockResult,
    paired_block_bootstrap,
)
from auto_trade.research.learn.trials import Campaign, SqliteTrialLedger, TrialRecord
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.research.replay.bundle import bundle_from_document
from auto_trade.research.replay.driver import (
    _normalized_symbol_order,
    runtime_source_content_digest,
)
from auto_trade.research.replay.universe import manifest_refs, universe_data_identity

logger = logging.getLogger(__name__)

#: 산출 스키마 판.
EXPERIMENT_VERSION = 1
#: 파산 terminal 표기 — W_d 문서의 ``terminal`` 라벨을 통계 입력의 −∞ 로 옮기는 유일한 지점.
_TERMINAL_BANKRUPT = "bankrupt"


class ExperimentRefused(RuntimeError):
    """대조 실험의 전제가 깨졌다 — 조용한 근사 대신 큰 실패."""


@dataclass(frozen=True)
class ArmResult:
    """한 팔의 실행 결과 — 정체(무엇을 돌렸나)와 W_d 경로."""

    label: str
    source_root: str
    run_id: str
    runtime_source_digest: str
    universe_digest: str
    config_digest: str
    evaluation_mode: str
    #: 이 팔이 실제로 돌린 번들의 정체 — 축이 없으면 빈 문자열(번들 없는 트리 대조).
    bundle_id: str = ""
    bundle_digest: str = ""
    #: KST 달력일 → ℓ_d. 파산일은 ``float("-inf")``, 결측일은 키 부재.
    log_returns: Mapping[date, float] = field(default_factory=dict)
    #: 이 팔이 실제로 밟은 KST 달력일 전량(무거래일·결측일 포함).
    days: Tuple[date, ...] = ()
    n_days: int = 0
    missing_days: int = 0
    #: 이 팔이 실제로 돈 창(리포트가 말한 값 그대로) — 두 팔이 같아야 비교가 성립한다.
    window_start: str = ""
    window_end: str = ""
    #: 이 팔이 밟은 전진 좌표 수. 창이 같아도 좌표가 다르면 두 팔은 다른 격자를 걸었다.
    planned_total: int = 0
    #: 스캔 레인이 삼킨 오류 수 — 0 이 아니면 이 팔은 측정이 아니라 고장이다.
    scan_errors: int = 0

    def as_document(self) -> Dict[str, object]:
        return {
            "label": self.label,
            "source_root": self.source_root,
            "run_id": self.run_id,
            "runtime_source_digest": self.runtime_source_digest,
            "universe_digest": self.universe_digest,
            "config_digest": self.config_digest,
            "evaluation_mode": self.evaluation_mode,
            "bundle_id": self.bundle_id,
            "bundle_digest": self.bundle_digest,
            "n_days": self.n_days,
            "missing_days": self.missing_days,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "planned_total": self.planned_total,
            "scan_errors": self.scan_errors,
            "days": [day.isoformat() for day in self.days],
            # 판정을 만든 **증거 그 자체**를 싣는다: 이것이 없으면 산출물을 읽는 쪽이 판정을
            # 다시 계산할 수 없고(재현 불가), 결측·파산이 어느 날이었는지도 알 수 없다.
            # 파산 terminal 은 −∞ 라 JSON 수치가 될 수 없으므로 문자열로 표기한다.
            "log_returns": {
                day.isoformat(): (
                    "-inf" if value == float("-inf") else value
                )
                for day, value in sorted(self.log_returns.items())
            },
        }


@dataclass(frozen=True)
class ExperimentResult:
    arm_a: ArmResult
    arm_b: ArmResult
    verdict: PairedBlockResult
    note: str

    def as_document(self) -> Dict[str, object]:
        return {
            "experiment_version": EXPERIMENT_VERSION,
            "arm_a": self.arm_a.as_document(),
            "arm_b": self.arm_b.as_document(),
            "paired_block": self.verdict.as_document(),
            "note": self.note,
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.as_document(), sort_keys=True, indent=indent)


#: 성적표를 읽는 소비자에게 이 산출이 무엇이 아닌지 말한다(§3-N — 크게 말하지 않는다).
RESULT_NOTE = (
    "Δℓ_d = ln W_d(B) − ln W_d(A) over every KST calendar day both arms evaluated. A short "
    "window is expected to return INCONCLUSIVE: the interval width is set by the number of "
    "paired days, not by the runner. This artifact is a comparison, not a performance claim."
)


def _arm_script() -> str:
    """자식 프로세스가 실행할 코드 — 한 팔을 돌리고 (리포트, W_d) 를 stdout JSON 으로 낸다.

    자식은 **자기 트리의** ``auto_trade`` 를 import 한다(부모의 것이 아니다) — 그래서 판정
    코드·리포트 스키마 모두 그 팔의 것이고, 두 팔이 서로의 코드를 빌려 쓰지 않는다.

    팔의 축은 둘이다(S09 §4 갭 1·2): **소스 트리**와 **번들**. 번들은 ``run_replay`` 의 기존
    인자로 들어가고(드라이버 시그니처 무수정) 그 안에 ``parameter_overrides``·
    ``force_state``·관리 매뉴얼이 있으므로, **같은 트리 위에서 다이얼만 다른 A/B** 가 가능해진다.
    번들 문서도 **그 팔의 트리**가 파싱한다(``bundle_from_document``) — 스키마가 다른 두 판을
    부모가 대신 해석하면 팔이 실제로 무엇을 돌렸는지가 부모의 어휘로 위조된다.
    """
    return (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from auto_trade.research.replay.bundle import bundle_from_document\n"
        "from auto_trade.research.replay.driver import run_replay\n"
        "from auto_trade.research.replay.report import build_quant_report\n"
        "options = json.loads(sys.argv[1])\n"
        "document = options.get('bundle')\n"
        "bundle = None if document is None else bundle_from_document(document)\n"
        "report = run_replay(\n"
        "    options['datasets'],\n"
        "    bundle=bundle,\n"
        "    runs_root=options['runs_root'],\n"
        "    step_interval=options['step'],\n"
        "    warmup_ticks=options['warmup_ticks'],\n"
        "    max_ticks=options['max_ticks'],\n"
        ")\n"
        "document = json.loads(report.to_json())\n"
        "quant = build_quant_report(\n"
        "    Path(options['runs_root']) / report.run_id,\n"
        "    seed_capital=report.economics.seed_equity,\n"
        "    dataset_meta=document['dataset'],\n"
        "    fidelity=document['fidelity'],\n"
        ")\n"
        "sys.stdout.write(json.dumps({\n"
        "    'report': document,\n"
        "    'daily_equity': json.loads(quant.to_json())['daily_equity'],\n"
        "}))\n"
    )


#: 팔 결과가 리포트 문서에서 **실제로 읽는 키 경로** 전량. 목록으로 두는 이유는 하나다:
#: 러너는 리포트를 자식 프로세스의 JSON 으로만 보므로 키 하나가 다른 자리에 있어도 조립·테스트
#: 어디서도 걸리지 않고 **몇 시간짜리 런이 끝난 뒤에** KeyError 로 죽는다(2026-09-08 실측:
#: ``window_start`` 는 최상위가 아니라 ``dataset`` 안에 있었고, 팔 A 가 다 돈 뒤 파싱에서
#: 터졌다). 드라이버 리포트를 실제로 만들어 이 목록을 대조하는 계약 테스트가 그것을 잡는다.
ARM_REPORT_KEY_PATHS: Tuple[Tuple[str, ...], ...] = (
    ("run_id",),
    ("runtime_source_digest",),
    ("config_digest",),
    ("dataset", "digest"),
    ("dataset", "window_start"),
    ("dataset", "window_end"),
    ("review", "evaluation_mode"),
    ("time_axis", "planned_total"),
    ("funnel", "scan_errors"),
    ("bundle", "bundle_id"),
    ("bundle", "digest"),
)

#: 위 목록 중 **없어도 되는** 축 — 그 팔이 번들 없이 돈 옛 판 리포트다(축 없음 = ``""``).
#: 필수로 두면 옛 트리를 A 팔로 세운 실험이 팔을 완주한 **뒤에** 거절된다(몇 시간 폐기).
#: 값이 실제로 돈 그것인지는 계보 대조(``lineage row does not name``)가 계속 본다.
ARM_REPORT_OPTIONAL_KEY_PATHS: Tuple[Tuple[str, ...], ...] = (
    ("bundle", "bundle_id"),
    ("bundle", "digest"),
)

_NO_DEFAULT = object()


def report_value(
    document: Mapping[str, object],
    path: Sequence[str],
    *,
    default: object = _NO_DEFAULT,
) -> object:
    """``path`` 를 따라 리포트 문서에서 값을 꺼낸다 — 없으면 그 자리를 말하며 거절한다.

    ``default`` 를 주면 없는 자리를 그 값으로 읽는다(선택 축 = :data:`ARM_REPORT_OPTIONAL_KEY_PATHS`).
    """
    value: object = document
    for index, key in enumerate(path):
        if not isinstance(value, Mapping) or key not in value:
            if default is not _NO_DEFAULT:
                return default
            raise ExperimentRefused(
                "the arm report does not carry "
                f"{'.'.join(path)} (missing at {'.'.join(path[: index + 1])})"
            )
        value = value[key]
    return value


def _run_arm(
    label: str,
    *,
    source_root: Path,
    datasets: Sequence[str],
    runs_root: Path,
    step: str,
    warmup_ticks: int,
    max_ticks: Optional[int],
    timeout_seconds: float,
    bundle_document: Mapping[str, object] | None = None,
) -> ArmResult:
    options = {
        "datasets": [str(item) for item in datasets],
        "runs_root": str(runs_root),
        "step": step,
        "warmup_ticks": warmup_ticks,
        "max_ticks": max_ticks,
        "bundle": None if bundle_document is None else dict(bundle_document),
    }
    try:
        completed = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", _arm_script(), json.dumps(options)],
            capture_output=True,
            text=True,
            # 로케일 인코딩(Windows cp949)으로 디코딩하면 성적표의 비-ASCII 주석·사유가 깨져
            # JSON 파싱이 죽는다 — 양쪽 끝을 UTF-8 로 고정한다.
            encoding="utf-8",
            errors="replace",
            # 자식은 **오직** 그 팔의 소스 트리만 본다 — 부모의 sys.path 를 물려받으면 어느
            # 트리의 코드가 돌았는지 알 수 없게 된다(대조 실험의 전제 파괴).
            env={
                **_base_env(),
                "PYTHONPATH": str(Path(source_root).resolve()),
                "PYTHONHASHSEED": "0",
                "PYTHONIOENCODING": "utf-8",
            },
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # 시간 초과는 **결과가 아니다**: 잡지 않으면 러너가 원시 예외로 죽어 "무엇이 왜 끝나지
        # 않았나"가 이 러너의 어휘 밖으로 샌다. 반쯤 돈 팔은 측정이 아니므로 거절로 말한다.
        raise ExperimentRefused(
            f"arm {label} did not finish within {timeout_seconds:.0f}s — a half-run arm is not "
            "a measurement (raise timeout_seconds or shorten the window)"
        ) from exc
    if completed.returncode != 0:
        raise ExperimentRefused(
            f"arm {label} failed (exit {completed.returncode}):\n"
            f"{completed.stderr[-4000:]}"
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ExperimentRefused(
            f"arm {label} produced unreadable output: {exc}\n{completed.stdout[:2000]}"
        ) from exc
    return _arm_result(label, Path(source_root), payload)


def _arm_result(
    label: str, source_root: Path, payload: Mapping[str, object]
) -> ArmResult:
    """자식이 돌려준 JSON → :class:`ArmResult`.

    리포트 키 계약(:data:`ARM_REPORT_KEY_PATHS`)의 **소비 지점**이라 별도 함수로 둔다 —
    프로세스를 띄우지 않고 이 파싱만 직접 재는 테스트가 가능해야 옛 판 리포트 같은 형태를
    런 없이 잠글 수 있다.
    """
    report = payload["report"]
    curve = payload["daily_equity"]
    log_returns: Dict[date, float] = {}
    days: List[date] = []
    missing = 0
    for row in curve.get("days", ()):
        day = date.fromisoformat(row["day"])
        days.append(day)
        if row.get("terminal") == _TERMINAL_BANKRUPT:
            log_returns[day] = float("-inf")
            continue
        value = row.get("log_return")
        if value is None:
            missing += 1
            continue
        log_returns[day] = float(value)
    return ArmResult(
        label=label,
        source_root=str(Path(source_root).resolve()),
        run_id=str(report_value(report, ("run_id",))),
        runtime_source_digest=str(report_value(report, ("runtime_source_digest",))),
        universe_digest=str(report_value(report, ("dataset", "digest"))),
        config_digest=str(report_value(report, ("config_digest",))),
        evaluation_mode=str(report_value(report, ("review", "evaluation_mode"))),
        log_returns=log_returns,
        days=tuple(days),
        n_days=len(days),
        missing_days=missing,
        window_start=str(report_value(report, ("dataset", "window_start"))),
        window_end=str(report_value(report, ("dataset", "window_end"))),
        planned_total=int(report_value(report, ("time_axis", "planned_total"))),
        scan_errors=int(report_value(report, ("funnel", "scan_errors"))),
        bundle_id=str(report_value(report, ("bundle", "bundle_id"), default="")),
        bundle_digest=str(report_value(report, ("bundle", "digest"), default="")),
    )


#: 한 팔의 트리가 **조립되는가**를 그 트리 안에서 확인하는 코드. 부모의 ``auto_trade`` 를
#: 쓰지 않는다(그러면 A 트리의 결함이 B 트리의 코드로 가려진다). 번들 축이 있으면 그 번들이
#: 실제로 요구하는 조립(무기 좁힘 + 파라미터 오버라이드 + 강제 상태)을 그대로 시도한다 —
#: 오버라이드가 detector 접근자 도메인 밖이면 여기서 죽는다(S09: 조립이 범위를 본다).
_ASSEMBLY_SMOKE = (
    "import json, sys\n"
    "from auto_trade.app.composition import assemble_weapons\n"
    "document = json.loads(sys.argv[1]) if len(sys.argv) > 1 else None\n"
    "if document is None:\n"
    "    assembly = assemble_weapons()\n"
    "else:\n"
    "    from auto_trade.research.replay.bundle import bundle_from_document\n"
    "    bundle = bundle_from_document(document)\n"
    "    assembly = assemble_weapons(\n"
    "        strategy_ids=(bundle.strategy_id,),\n"
    "        parameter_overrides=bundle.parameter_overrides,\n"
    "        force_state=bundle.force_state,\n"
    "    )\n"
    "sys.stdout.write(json.dumps({\n"
    "    'weapons': sorted(assembly.weapon_ids),\n"
    "}))\n"
)


def assert_arm_assembles(
    label: str,
    *,
    source_root: Path,
    timeout_seconds: float = 300.0,
    bundle_document: Mapping[str, object] | None = None,
) -> Tuple[str, ...]:
    """그 트리에서 이 팔의 조립이 성립하는지 확인하고 무기 id 열을 돌려준다.

    왜 실행 **전**에 하는가: 조립이 깨진 트리로 몇 시간을 돌고 나면 그 성적은 정책의 성적이
    아니라 부서진 트리의 성적인데, 성적표만 보면 그 사실이 "진입이 적었다"로 읽힌다
    (2026-09-08 검수 S1: A 팔 RF1 이 매 스캔 TypeError 로 죽은 채 결과가 나왔다).

    ``bundle_document`` 를 주면 **그 번들의 조립**을 확인한다 — 오타난 다이얼 키·범위 밖 값·
    없는 전략 id 는 런이 아니라 여기서 거절된다.
    """
    command = [sys.executable, "-B", "-X", "utf8", "-c", _ASSEMBLY_SMOKE]
    if bundle_document is not None:
        command.append(json.dumps(dict(bundle_document)))
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={
            **_base_env(),
            "PYTHONPATH": str(Path(source_root).resolve()),
            "PYTHONHASHSEED": "0",
            "PYTHONIOENCODING": "utf-8",
        },
        timeout=timeout_seconds,
        check=False,
    )
    if completed.returncode != 0:
        raise ExperimentRefused(
            f"arm {label} does not assemble ({source_root}) — a tree that cannot build its "
            f"weapons cannot measure a policy:\n{completed.stderr[-4000:]}"
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ExperimentRefused(
            f"arm {label} assembly smoke produced unreadable output: {exc}"
        ) from exc
    weapons = tuple(str(item) for item in payload.get("weapons", ()))
    if not weapons:
        raise ExperimentRefused(
            f"arm {label} assembled ZERO weapons ({source_root}) — that tree scores nothing"
        )
    logger.info("arm %s assembles %d weapon(s)", label, len(weapons))
    return weapons


def _evaluation_window(*, step: str, warmup_ticks: int, max_ticks: Optional[int]) -> str:
    """이 실험이 **어떤 창을 걷는지** — trial 기록 키의 평가창 축 (2026-09-08 R2 검수 S1).

    기록 키가 (캠페인·데이터·코드·팔) 뿐이면 ``max_ticks`` 300 → 600 처럼 창만 바꾼 반복 시험이
    같은 행으로 흡수된다. 원장이 시험을 하나로 세면 다중 시험 보정(DSR)의 분모가 실제보다
    작아지므로, 창은 기록 키의 축이고 그 값이 행에도 인용된다.

    창의 축은 **선언값**(전진 격자·warmup·좌표 상한)이다: 데이터 정체성이 고정된 상태에서 이
    셋이 실제로 걷는 구간(``window_start``/``window_end``·좌표 수)을 결정론적으로 정한다.
    두 팔이 정말 같은 구간·같은 좌표 수를 걸었는지는 팔이 돌아온 뒤 실측값으로 다시 대조한다
    (아래 window/planned_total 거절) — 선언과 실측을 둘 다 본다.
    """
    limit = "all" if max_ticks is None else int(max_ticks)
    return f"step={step} warmup={int(warmup_ticks)} max_ticks={limit}"


def _base_env() -> Dict[str, str]:
    """자식 프로세스의 최소 환경 — 인터프리터가 뜨는 데 필요한 것만 물려준다."""
    import os

    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "PATHEXT", "HOME", "LANG")
    return {name: os.environ[name] for name in keep if name in os.environ}


def run_experiment(
    *,
    datasets: Sequence[str],
    arm_a_source: Path,
    arm_b_source: Path,
    runs_root: Path,
    trial_ledger: object,
    campaign_id: str,
    arm_a_bundle: Mapping[str, object] | None = None,
    arm_b_bundle: Mapping[str, object] | None = None,
    hypothesis: str = "A/B contrast",
    step: str = "5m",
    warmup_ticks: int = 0,
    max_ticks: Optional[int] = None,
    alpha: float = DEFAULT_ALPHA,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = 20260908,
    alternative: str = ALTERNATIVE_GREATER,
    timeout_seconds: float = 3600.0,
) -> ExperimentResult:
    """두 소스 트리를 같은 유니버스·창·자본·정책 스냅샷으로 돌리고 Δℓ_d 를 판정한다.

    ``trial_ledger``/``campaign_id`` 는 **필수**다(2026-09-08 검수 S1 #4): A/B 는 두 개의 시험
    이고, 기록되지 않은 시험은 다중 시험 보정의 분모에 영원히 들어가지 않는다. 두 팔의 trial
    행은 데이터를 열기 **전에** 쌓이고(코드 digest 는 그 트리의 바이트에서 미리 계산한다),
    실험은 최종 홀드아웃을 열지 않는다 — 열람은 승격 평가 런의 명시 행위다. 기록 키는
    (캠페인·데이터 정체성·코드 digest·config digest·**평가창**·팔)이다: 창만 바꾼 반복 시험이
    한 행으로 흡수되면 원장이 시험을 적게 세어 DSR 분모가 훼손된다(:func:`_evaluation_window`).

    ``arm_a_bundle``/``arm_b_bundle`` = 팔의 **두 번째 축**(S09): 그 팔이 돌릴 번들 문서
    (``bundle.json`` 스키마 — 전략 좁힘·``parameter_overrides``·``force_state``·관리 매뉴얼).
    이 축이 있으면 **같은 소스 트리**로도 A/B 가 성립한다 — 그때 두 팔을 가르는 것은 코드가
    아니라 번들이므로, 동일성 거절은 "소스도 번들도 같다"일 때만 걸린다. 번들 정체는 계보
    trial 행의 키에도 들어간다(같은 코드·같은 창의 다른 다이얼이 한 시험으로 흡수되면 DSR
    분모가 훼손된다), 그리고 팔이 돌아온 뒤 리포트가 말한 번들 digest 와 대조된다.

    ``alternative`` = 묻는 단측 가설(기본 "B 가 더 낫다"). 판정은 그 한쪽 경계만 읽는다.
    """
    runs_root = Path(runs_root)
    if trial_ledger is None:
        raise ExperimentRefused(
            "an A/B experiment must record its lineage: pass a trial_ledger (two unrecorded "
            "arms are two trials the multiple-testing correction will never see)"
        )
    if not str(campaign_id).strip():
        raise ExperimentRefused("an A/B experiment needs a campaign_id")
    note = str(hypothesis).strip()
    if not note:
        raise ExperimentRefused("an A/B experiment needs a hypothesis")

    # ① 두 팔이 조립되는지 **먼저** 확인한다(부서진 트리의 성적을 정책의 성적으로 읽지 않는다).
    #    번들 축이 있으면 그 번들의 조립까지 확인한다 — 범위 밖 다이얼은 여기서 죽는다.
    assert_arm_assembles(
        "A",
        source_root=Path(arm_a_source),
        timeout_seconds=timeout_seconds,
        bundle_document=arm_a_bundle,
    )
    assert_arm_assembles(
        "B",
        source_root=Path(arm_b_source),
        timeout_seconds=timeout_seconds,
        bundle_document=arm_b_bundle,
    )

    # ② 계보를 데이터 로드 전에 기록한다. 코드 축은 그 트리의 바이트에서 직접 계산하고
    #    (``runtime_source_content_digest`` 는 루트를 받는다), 데이터 축은 manifest 만 읽는다.
    refs = manifest_refs(list(datasets))
    data_identity = universe_data_identity(refs)
    # 두 팔이 쓸 **정책 스냅샷**을 미리 세운다: 이 러너는 config 를 주지 않으므로 각 팔의
    # ``run_replay`` 가 만드는 그 기본 config 와 같은 것이다(심볼 열은 manifest 에서, 정렬
    # 정규화는 드라이버의 그 함수 하나). 계보 행에 "미정" 같은 자리표시자를 적지 않기 위해
    # 계산해서 적고, 팔이 돌아온 뒤 **실제 값과 대조**해 어긋나면 거절한다(아래).
    expected_config_digest = _normalized_symbol_order(
        RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            symbols=tuple(sorted({ref.symbol for ref in refs})),
        )
    ).digest
    arm_sources = {
        "A": runtime_source_content_digest(Path(arm_a_source) / "auto_trade"),
        "B": runtime_source_content_digest(Path(arm_b_source) / "auto_trade"),
    }
    # 번들 정체는 **부모가** 문서에서 계산한다: 그래야 오타난 번들이 몇 시간짜리 런 뒤가
    # 아니라 여기서 죽고, 계보 행에 자리표시자가 아닌 실제 digest 가 적힌다. 팔이 돌아오면
    # 리포트가 말한 digest 와 다시 대조한다(적어둔 값이 실제로 돈 그것이어야 한다).
    arm_bundles = {"A": arm_a_bundle, "B": arm_b_bundle}
    arm_bundle_objects = {
        label: None if document is None else bundle_from_document(dict(document))
        for label, document in arm_bundles.items()
    }
    arm_bundle_digests = {
        label: "" if bundle is None else bundle.digest
        for label, bundle in arm_bundle_objects.items()
    }
    # 동일성 판정의 축은 **거동**이지 라벨이 아니다(2026-09-09 검수 S2): ``bundle_id`` 만 다른
    # 두 번들은 같은 것을 두 번 재는 것이므로 Δℓ≡0 성적표를 "차이 없음"이라는 측정으로 읽히게
    # 두지 않는다. 런 저장소를 가르는 identity(``digest``)는 계보 대조가 계속 쓴다.
    arm_bundle_behaviors = {
        label: "" if bundle is None else bundle.behavior_digest
        for label, bundle in arm_bundle_objects.items()
    }
    if (
        arm_sources["A"] == arm_sources["B"]
        and arm_bundle_behaviors["A"] == arm_bundle_behaviors["B"]
    ):
        raise ExperimentRefused(
            "both arms point at the SAME runtime source bytes "
            f"({arm_sources['A']}) with the same bundle "
            f"({arm_bundle_behaviors['A'] or 'none'}) — that is one implementation measured "
            "twice, not an A/B comparison"
        )
    window = _evaluation_window(step=step, warmup_ticks=warmup_ticks, max_ticks=max_ticks)
    requested_at = datetime.now(timezone.utc)
    for arm_label, source_digest in sorted(arm_sources.items()):
        trial_ledger.append_trial(
            TrialRecord(
                trial_id="trial-"
                + hashlib.sha256(
                    json.dumps(
                        {
                            "campaign": str(campaign_id).strip(),
                            "data": data_identity,
                            "code": source_digest,
                            "config": expected_config_digest,
                            # 시험을 세는 축도 거동이다 — 이름만 바꾼 반복 시험이 새 행으로
                            # 늘면 다중 시험 보정(DSR)의 분모가 실제보다 커진다.
                            "bundle": arm_bundle_behaviors[arm_label],
                            "window": window,
                            "arm": arm_label,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()[:24],
                campaign_id=str(campaign_id).strip(),
                hypothesis=(
                    f"{note}: arm {arm_label} [{window}]"
                    + (
                        ""
                        if arm_bundles[arm_label] is None
                        else f" bundle={arm_bundle_behaviors[arm_label][:12]}"
                    )
                ),
                code_digest=source_digest,
                data_digest=data_identity,
                config_digest=expected_config_digest,
                created_at=requested_at,
            )
        )

    arm_a = _run_arm(
        "A",
        source_root=Path(arm_a_source),
        datasets=datasets,
        runs_root=runs_root / "arm-a",
        step=step,
        warmup_ticks=warmup_ticks,
        max_ticks=max_ticks,
        timeout_seconds=timeout_seconds,
        bundle_document=arm_a_bundle,
    )
    arm_b = _run_arm(
        "B",
        source_root=Path(arm_b_source),
        datasets=datasets,
        runs_root=runs_root / "arm-b",
        step=step,
        warmup_ticks=warmup_ticks,
        max_ticks=max_ticks,
        timeout_seconds=timeout_seconds,
        bundle_document=arm_b_bundle,
    )
    # 계보 대조가 **먼저**다: 각 팔이 부모가 적어둔 그 번들을 돌았음이 확인돼야, 아래 거동
    # 동일성 판정에 부모가 계산한 ``behavior_digest`` 를 쓸 수 있다(리포트는 identity digest
    # 만 싣는다 — 드라이버는 S07 소유라 무접촉).
    for arm in (arm_a, arm_b):
        expected_bundle = arm_bundle_digests[arm.label]
        if arm.bundle_digest != expected_bundle:
            # 계보 행에 적은 번들 축이 실제로 돈 그것이어야 한다(config 축과 같은 계약).
            raise ExperimentRefused(
                f"arm {arm.label} ran a bundle the lineage row does not name "
                f"({arm.bundle_digest or 'none'} vs recorded {expected_bundle or 'none'})"
            )
    if (
        arm_a.runtime_source_digest == arm_b.runtime_source_digest
        and arm_bundle_behaviors["A"] == arm_bundle_behaviors["B"]
    ):
        raise ExperimentRefused(
            "both arms ran the SAME runtime source bytes "
            f"({arm_a.runtime_source_digest}) with the same bundle "
            f"({arm_bundle_behaviors['A'] or 'none'}) — that is one implementation measured "
            "twice, not an A/B comparison"
        )
    if arm_a.universe_digest != arm_b.universe_digest:
        raise ExperimentRefused(
            "the two arms did not read the same universe "
            f"({arm_a.universe_digest} vs {arm_b.universe_digest}) — a comparison needs the "
            "same market path"
        )
    if arm_a.config_digest != arm_b.config_digest:
        raise ExperimentRefused(
            "the two arms ran different runtime configs "
            f"({arm_a.config_digest} vs {arm_b.config_digest}) — hold the policy snapshot fixed"
        )
    if arm_a.config_digest != expected_config_digest:
        # 계보 행에 적은 config 축이 실제로 돈 그것이어야 한다 — 아니면 원장이 다른 시험을
        # 가리킨다(적어둔 값이 틀렸다는 사실 자체가 거절 사유다).
        raise ExperimentRefused(
            "the arms ran a runtime config the lineage row does not name "
            f"({arm_a.config_digest} vs recorded {expected_config_digest})"
        )
    # 같은 유니버스라도 두 팔이 **같은 창·같은 좌표**를 밟았는지는 별개 사실이다. 어긋나면
    # Δℓ 가 정책 차이가 아니라 창 차이를 재는데, 산출기는 그것을 ``unpaired_days`` 로 조용히
    # 흡수한다(2026-09-08 검수 S2 #8) — 흡수 대신 거절한다.
    if (arm_a.window_start, arm_a.window_end) != (arm_b.window_start, arm_b.window_end):
        raise ExperimentRefused(
            "the two arms ran different windows "
            f"({arm_a.window_start}..{arm_a.window_end} vs "
            f"{arm_b.window_start}..{arm_b.window_end}) — a paired comparison needs one window"
        )
    if arm_a.planned_total != arm_b.planned_total:
        raise ExperimentRefused(
            "the two arms stepped a different number of coordinates "
            f"({arm_a.planned_total} vs {arm_b.planned_total}) — same window, different grid"
        )
    # 스캔 오류가 있는 팔은 측정이 아니라 고장이다(검수 S1: 되돌리다 만 A 트리의 무기가 매
    # 스캔 TypeError 로 죽은 채 "진입 6 건"이 나왔다).
    broken = [arm.label for arm in (arm_a, arm_b) if arm.scan_errors]
    if broken:
        raise ExperimentRefused(
            f"arm(s) {broken} raised scan errors "
            f"(A={arm_a.scan_errors}, B={arm_b.scan_errors}) — a tree whose detectors die is "
            "not a policy under measurement"
        )
    days = sorted(set(arm_a.days) | set(arm_b.days))
    verdict = paired_block_bootstrap(
        arm_a.log_returns,
        arm_b.log_returns,
        days=days,
        alpha=alpha,
        resamples=resamples,
        seed=seed,
        alternative=alternative,
    )
    return ExperimentResult(arm_a=arm_a, arm_b=arm_b, verdict=verdict, note=RESULT_NOTE)


def _bundle_document(path: str | None) -> dict[str, object] | None:
    """CLI 의 번들 경로 → 문서. 없으면 ``None``(축 없음)."""
    if path is None:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", required=True, help="쉼표로 구분한 데이터셋 디렉터리")
    parser.add_argument("--arm-a-source", required=True)
    parser.add_argument("--arm-b-source", required=True)
    parser.add_argument(
        "--arm-a-bundle",
        default=None,
        help="A 팔이 돌릴 bundle.json (생략 = 번들 없는 트리 대조)",
    )
    parser.add_argument(
        "--arm-b-bundle",
        default=None,
        help="B 팔이 돌릴 bundle.json (생략 = 번들 없는 트리 대조)",
    )
    parser.add_argument("--runs-root", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--trial-ledger",
        required=True,
        help="research lineage ledger (sqlite path) — both arms are recorded as trials",
    )
    parser.add_argument("--campaign", required=True, help="campaign id owning these trials")
    parser.add_argument("--hypothesis", default="A/B contrast")
    parser.add_argument("--step", default="5m")
    parser.add_argument("--warmup-ticks", type=int, default=0)
    parser.add_argument("--max-ticks", type=int, default=None)
    parser.add_argument("--alpha", type=float, default=DEFAULT_ALPHA)
    parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
    parser.add_argument("--seed", type=int, default=20260908)
    parser.add_argument("--timeout-seconds", type=float, default=3600.0)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)

    ledger = SqliteTrialLedger(args.trial_ledger)
    ledger.register_campaign(
        Campaign(
            campaign_id=args.campaign.strip(),
            acceptance_spec_digest=AcceptanceSpec.stage_one_default().digest,
            final_holdout_id=f"holdout:{args.campaign.strip()}",
            registered_at=datetime.now(timezone.utc),
        )
    )
    result = run_experiment(
        datasets=[item for item in args.datasets.split(",") if item],
        arm_a_source=Path(args.arm_a_source),
        arm_b_source=Path(args.arm_b_source),
        runs_root=Path(args.runs_root),
        trial_ledger=ledger,
        campaign_id=args.campaign.strip(),
        arm_a_bundle=_bundle_document(args.arm_a_bundle),
        arm_b_bundle=_bundle_document(args.arm_b_bundle),
        hypothesis=args.hypothesis,
        step=args.step,
        warmup_ticks=args.warmup_ticks,
        max_ticks=args.max_ticks,
        alpha=args.alpha,
        resamples=args.resamples,
        seed=args.seed,
        timeout_seconds=args.timeout_seconds,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(result.to_json() + "\n", encoding="utf-8")
    logger.info(
        "experiment verdict=%s n_days=%d mean_diff=%s lcb=%s -> %s",
        result.verdict.verdict,
        result.verdict.n_days,
        result.verdict.mean_diff,
        result.verdict.lcb_one_sided,
        out,
    )
    return 0


__all__ = [
    "ARM_REPORT_KEY_PATHS",
    "ArmResult",
    "assert_arm_assembles",
    "report_value",
    "EXPERIMENT_VERSION",
    "ExperimentRefused",
    "ExperimentResult",
    "RESULT_NOTE",
    "run_experiment",
]


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
