"""R2 전략 성적표 배치 러너 — 무기고 전 전략을 한 데이터셋에 1전략 1런으로 재생한다.

대전환 계약(대표님 2026-08-01): "전략은 백테스트 돌리면서 하나하나 수립" — 그 성적표 생산기.
실행 단위는 **묶음**(전략+시나리오+관리매뉴얼)이므로 배치도 매뉴얼 없이 채점하지 않는다:
번들이 매뉴얼을 주지 않은 전략은 :data:`BASELINE_SCORING_PLAYBOOK`(선언된 기준 매뉴얼)로
채점되고, 어떤 매뉴얼이 그 행을 채점했는지가 성적표에 **적힌다**(``playbook_id``/
``playbook_digest``/``playbook_source``). 매뉴얼 A/B 는 ``playbooks=`` 인자로 스텝을 실은
매뉴얼을 전략별로 주면 같은 러너가 돌린다.

재현성 규율: run_id 가 입력 결정론이므로 이미 존재하는 런(report.json)은 재실행하지 않고
읽어 온다(같은 입력 = 같은 결과 — R1-8 실측 계약). 산출 =
``data/replay/batches/<universe_id>__<step>.json`` (전략별 핵심 지표 + 각 run_id/디렉터리
포인터 — desk 전략 카드의 '백테스트' 슬롯이 소비). 데이터셋 하나짜리 유니버스의
``universe_id`` 는 그 ``dataset_id`` 그대로라 기존 파일명·소비 경로가 그대로 유지된다.

채점 권한: 모든 행은 **드라이버 기본 관리 권한**(``driver.DEFAULT_REPLAY_MANAGE_MODE`` — 대표님
(b) 2026-09-03 개정으로 LATTICE = 라이브 거울)으로 채점된다. 행·헤더의 ``manage_mode`` 가 실제
권한을 싣는다 — batch_version<=6(매뉴얼-only 채점)과는 관리 축이 달라 같은 잣대로 비교하지 않는다.

과적합 가드: 5년 단일 창 성적으로 로스터를 고르면 홀드아웃이 0 이므로, 각 행은 성적표의
**선언된 IS/OOS 분할**(``replay/report.py`` 의 :data:`~auto_trade.research.replay.report.OOS_HOLDOUT_FRACTION`)
요약을 함께 싣는다 — 두 구간 기대값과 그 부호 일관 라벨. 여기에도 통과/탈락 게이트는 없다
(통과 기준 = 대표님 확정 몫, ``01_flow_V3/11_replay/plan.md:133``).

산출 호환: ``batch_version`` 3 부터 위 playbook 필드가, 4 부터 ``manage_mode`` 가, 5 부터
``split_*`` 홀드아웃 필드가 존재한다. 그 필드가 없는 기존 성적표(version 2 = 매뉴얼 미선언,
3 = 격자 혼합 채점, 4 = 과적합 가드 없음)는 새 성적표와 구분된다 — 옛 파일은 고쳐 쓰지 않는다
(그 런이 무엇을 채점했는지는 그 파일이 말하는 그대로다).

사용:
    PYTHONPATH=00_auto_trade/src python3 -m auto_trade.research.replay.batch \
        --dataset data/replay/datasets/<id> [--strategies RF6_...,A_...] [--runs-root data/replay/runs]
    PYTHONPATH=00_auto_trade/src python3 -m auto_trade.research.replay.batch \
        --datasets data/replay/datasets/<btc>,data/replay/datasets/<eth>   # 한 유니버스로 재생
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import tarfile
from concurrent.futures import Future, ProcessPoolExecutor
from datetime import datetime, timezone
from multiprocessing import get_context
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

from auto_trade.app.composition import assemble_weapons
from auto_trade.position.playbook import ManagementPlaybook
from auto_trade.research.replay.bundle import StrategyBundle
from auto_trade.research.replay.driver import (
    DEFAULT_RUNS_ROOT,
    DEFAULT_REPLAY_MANAGE_MODE,
    REPORT_VERSION,
    ReplayStoreExists,
    runtime_source_content_digest,
    run_replay,
)
from auto_trade.research.replay.report import (
    OOS_HOLDOUT_FRACTION,
    SMALL_SAMPLE_MINIMUM,
    SPLIT_ATTRIBUTION,
    build_quant_report,
)
from auto_trade.research.learn.acceptance import AcceptanceSpec
from auto_trade.research.learn.trials import Campaign, SqliteTrialLedger
from auto_trade.research.replay.universe import (
    dataset_directories as _dataset_directories,
    manifest_refs,
    universe_data_identity,
    universe_identity,
)

logger = logging.getLogger(__name__)

DEFAULT_BATCHES_ROOT = "data/replay/batches"
DEFAULT_HISTORY_ROOT = "data/replay/strategy_history"
#: 성적표 스키마 판 — 3 = playbook identity(어떤 매뉴얼이 이 행을 채점했는가)를 싣는 첫 판.
#: 4 = ``manage_mode``(어떤 관리 권한으로 채점했는가) — A4-b 부터 모든 배치 행은 매뉴얼-only 로
#: 채점된다(격자 재량 억제). 판 3 이하 행은 "격자 + 매뉴얼" 혼합 성적이므로 새 행과 같은 잣대로
#: 비교하면 안 된다. 5 = IS/OOS 홀드아웃 요약(``split_*``) — 판 4 이하 행은 과적합 가드 없이
#: 읽힌 단일 창 성적이다. 6 = 억제 크기(``manage_suppressed_by_action``) + 실현-전용 낙폭 개명
#: (``max_realized_drawdown_fraction`` — 구 ``max_drawdown_fraction`` 은 미실현 미포함 한계를
#: 이름이 숨겼다. report_version 4 와 같은 축).
# 7 = 관리 권한 개정(대표님 (b) 2026-09-03): 기본 채점 = LATTICE(라이브 거울). 판 6 이하는
# 전부 매뉴얼-only 채점이라 관리 축이 다르다 — 재사용·비교 금지(자동 재실행 대상).
# 8 = S01 체결 분모 교정: ``entry_fills`` 는 ENTRY 만, ``add_fills`` 는 ADD 만 센다.
# 9 = S04 유니버스: 한 배치가 **여러 데이터셋(심볼)** 을 한 시계·한 자본으로 채점할 수 있다.
#     헤더의 ``universe_id``/``datasets``/``symbols`` 가 실제 재생 대상을 싣고, ``dataset_id``·
#     ``symbol`` 은 유니버스 좌표(단일 데이터셋이면 종전 값 그대로)다. 판 8 이하 행은 전부 단일
#     심볼 런이라 심볼 간 자본 경합이 채점된 적이 없다 — 같은 잣대로 비교하지 않는다.
BATCH_VERSION = 9

#: 배치 성적표의 **기준 관리 매뉴얼** — 번들이 매뉴얼을 주지 않은 전략은 이것으로 채점된다.
#:
#: 정의 = 선언 스텝 0개, 즉 "시나리오가 곧 관리"다. 중간 선언이 없으므로 이 런의 청산 좌표는
#: 전부 그 전략의 도면이 소유한다 — 손절 = 무기가 그린 invalidation 경계, 익절 = 도면이 선언한
#: TP 좌표. 매뉴얼이 그 사이에 끼워 넣는 규칙은 없다.
#:
#: 근거(대표님 확정):
#: * ``01_flow_V3/11_replay/Goal.md`` §0 [확정] "포지션관리는 그냥 정해진 시나리오 안에서
#:   돌아가게 … 너무 동적인거 조기청산 조기익절 이딴거 다 가져다 버리고 그냥 미리 정해진
#:   시나리오 안에서 매매"(Goal.md:19-21).
#: * 같은 문서 §1-B 원문 "동적 관리 폐기: 조기청산·조기익절 등 시나리오 밖 동적 개입 없음 —
#:   관리는 매뉴얼(사전 선언)이 전부"(Goal.md:45-46 — **2026-09-03 대표님 (b) 로 개정됨**: 현행
#:   기본 채점 = 격자/라이브 거울, 매뉴얼-only 는 선택 모드. 이 baseline 매뉴얼 자체는 그
#:   선택 모드와 "격자 런의 유휴 틱 오버레이" 양쪽에서 여전히 유효한 자산이다).
#: * 선행 측정 설계도 같은 축이다 — ``01_flow_V3/SYSTEM_AUDIT.md`` §15 "관리층을 의도적으로
#:   전부 제거한 상태에서 진입 좌표의 품질만 잰다 · 손절 = 무기가 그린 invalidation.boundary
#:   그대로 · 조기청산 **없음**"(SYSTEM_AUDIT.md:1913-1920). 한 축만 다르다: §15 는 익절을
#:   **2R 고정으로 덮어썼고**(:1919) baseline 은 도면이 선언한 TP 를 그대로 쓴다 — 스키마가
#:   TP 좌표를 다시 그릴 수단을 주지 않고, 확정 문구도 "정해진 시나리오 안에서"이기 때문이다.
#:
#: 왜 스텝을 넣지 않는가(0-A): :class:`~auto_trade.position.playbook.PlaybookStep` 의 좌표계는
#: 진입 대비 **R 하나**뿐이고 도면의 TP 좌표를 참조할 수 없다(``manage/playbook.py:70-99``).
#: 그래서 "TP1 에서 X% / 나머지 TP2" 같은 *시나리오 자신의 사다리*는 이 스키마로 표현되지 않고,
#: 전량 청산도 표현되지 않는다(fraction 합 < 1 — 전량은 시나리오 종결 소유). 임의의 R 좌표
#: (예: 1R 30%)를 기준선으로 삼으면 백테스트 근거 없는 수치가 19 전략 전부의 성적표에 고정된다.
#: 스텝을 가진 매뉴얼은 그것을 **선언한 번들**이 들고 오고(``playbooks=``), 그 성적표는 아래
#: playbook 필드로 baseline 런과 구분된다.
#:
#: 채점 권한(대표님 (b) 2026-09-03, batch_version 7): 리플레이 조립 기본이
#: :data:`~auto_trade.research.replay.driver.DEFAULT_REPLAY_MANAGE_MODE` = **LATTICE(라이브 거울)** 라서
#: 격자 재량 액션(트레일 tighten·비선언 partial·ADD)이 라이브와 동일하게 집행·채점된다.
#: 실행기는 여전히 유휴 틱에 얹힌다(``overlay_playbook`` 계약 불변). 매뉴얼-only 채점(구 §1-B,
#: batch_version 4~6)이 필요하면 드라이버에 ``manage_mode=PLAYBOOK_ONLY`` 를 직접 준다 —
#: 그 성적표와 격자 성적표는 관리 축이 달라 같은 잣대로 비교하지 않는다.
#: (구 §1-B 는 "격자를 매뉴얼 실행기로 대체" 방향을 예고했으나 2026-09-03 개정으로 그 문장도
#: 취소선 — 격자는 채점의 기본 축이 됐고, 철거/대체 판정 자체가 의제에서 내려갔다.)
BASELINE_SCORING_PLAYBOOK = ManagementPlaybook.hold_to_scenario()


def _weapon_source_dir(strategy_id: str) -> Optional[Path]:
    import auto_trade.strategies as strategies_pkg

    return strategies_pkg.weapon_directory(strategy_id)


def _strategy_source_snapshot(strategy_id: str, snapshots_root: Path) -> Optional[dict]:
    """전략 소스 폴더를 결정론적 tar.gz 로 압축해 저장하고 (path, sha256) 를 돌려준다.

    성적표의 "어떤 코드의 성적인지"를 영구 고정한다(대표님 2026-08-02: 수치를 바꿔 재백테스트할
    때 1:1 비교가 가능해야 한다). 같은 소스는 같은 sha256 → 파일 하나로 dedup 된다.
    mtime/uid 를 0 으로 고정해 아카이브 바이트가 소스 내용에만 결정된다.
    """
    src = _weapon_source_dir(strategy_id)
    if src is None or not src.is_dir():
        return None
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=9) as tf:
        for path in sorted(src.rglob("*.py")):
            info = tarfile.TarInfo(name=f"{strategy_id}/{path.relative_to(src)}")
            data = path.read_bytes()
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tf.addfile(info, io.BytesIO(data))
    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    snapshots_root.mkdir(parents=True, exist_ok=True)
    out = snapshots_root / f"{strategy_id}-{digest[:12]}.tar.gz"
    if not out.exists():
        out.write_bytes(raw)
    return {"path": str(out), "source_sha256": digest}


def _append_history(
    history_root: Path,
    strategy_id: str,
    entry: Dict[str, object],
) -> None:
    """전략 변천사 원장 — append-only jsonl.

    같은 (source_sha256, dataset, step, **playbook_digest**, **manage_mode**) 중복은 스킵한다.
    매뉴얼이 키에 들어가는 이유: 같은 코드·같은 창을 다른 관리 매뉴얼로 재채점한 것은 중복이 아니라
    **다른 측정**이다(키에서 빼면 두 번째 매뉴얼의 성적이 원장에서 조용히 사라진다).

    ``manage_mode`` 도 같은 이유로 키에 있다 (A4-b, 재검수 fix-first): 코드·창·매뉴얼이 그대로여도
    **격자 채점본과 매뉴얼-only 채점본은 서로 다른 측정**이다. 키에서 빼면 매뉴얼-only 재채점이
    옛 격자 행과 중복 판정되어 early-return 하고, 두 번째 측정이 원장에서 사라진다 — 위 문단이
    금지하는 바로 그 실패의 재발. 키가 없는 옛 행(``None``)은 그 자체로 "모드 미기재 = 격자 혼합
    채점"이라는 구분자다.

    데이터셋 축은 판 9(S04)부터 ``universe_id`` 다. 옛 행은 그 키가 없으므로 ``dataset_id`` 로
    폴백하고, 단일 데이터셋 유니버스의 ``universe_id`` 는 그 ``dataset_id`` 와 **같은 값**이라
    옛 행과 새 행이 같은 키로 만난다 — 판 올림만으로 원장이 중복 부풀지 않는다.
    """
    history_root.mkdir(parents=True, exist_ok=True)
    path = history_root / f"{strategy_id}.jsonl"

    def _key(record: Dict[str, object]) -> tuple:
        return (
            record.get("source_sha256"),
            record.get("universe_id") or record.get("dataset_id"),
            record.get("step_interval"),
            record.get("playbook_digest"),
            record.get("manage_mode"),
        )

    key = _key(entry)
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                old = json.loads(line)
            except Exception:
                continue
            if _key(old) == key:
                return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


def _all_strategy_ids() -> List[str]:
    return sorted(assemble_weapons().active_weapon_ids)


def _scoring_bundle(strategy_id: str, playbook: ManagementPlaybook) -> StrategyBundle:
    """이 전략을 채점할 묶음 — 매뉴얼이 번들 identity(=run_id)에 들어간다.

    ``bundle_id`` 에 매뉴얼 id 를 적어 두면 런 디렉터리·리포트만 봐도 "어떤 매뉴얼로 채점한
    런인가"가 읽힌다(digest 는 대조용, id 는 사람이 읽는 이름).
    """
    return StrategyBundle(
        bundle_id=f"r2-batch-{strategy_id}@{playbook.playbook_id}",
        strategy_id=strategy_id,
        playbook=playbook,
    )


def _playbook_document(playbook: ManagementPlaybook) -> Dict[str, object]:
    """매뉴얼 그대로의 기록 — id·digest 만이 아니라 선언 스텝 전량을 싣는다.

    digest 는 대조용이지 내용이 아니다: 성적표를 나중에 읽는 사람이 "이 매뉴얼이 무엇을
    선언했나"를 다른 파일 없이 알 수 있어야 한다(스텝 0개면 빈 배열 = 시나리오가 곧 관리).
    """
    return {
        "playbook_id": playbook.playbook_id,
        "digest": playbook.digest,
        "steps": [
            {
                "trigger_r": step.trigger_r,
                "action": step.action.value,
                "fraction": step.fraction,
                "stop_to_r": step.stop_to_r,
            }
            for step in playbook.steps
        ],
    }


def _existing_report(
    runs_root: Path,
    run_id: str,
    *,
    expected_runtime_source_digest: str,
) -> Optional[dict]:
    """이미 존재하는 런의 성적표 — **판과 런타임 소스가 같을 때만** 재사용한다.

    run_id 가 이미 채점 모드를 먹으므로(``driver._run_id``) 옛 격자 런과는 id 부터 다르지만, 그것은
    소금 하나에 의존하는 방어다. 판 대조는 2차 방어다(재검수 채택): 판이 다른 성적표는 다른 스키마·
    다른 채점 계약의 산물이므로, 조용히 새 행에 섞어 넣는 대신 재사용을 거절해 런을 다시 돌린다.
    """
    path = runs_root / run_id / "report.json"
    if not path.exists():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if document.get("report_version") != REPORT_VERSION:
        logger.warning(
            "existing report %s is schema v%s (expected v%s) — not reused",
            run_id,
            document.get("report_version"),
            REPORT_VERSION,
        )
        return None
    observed_digest = document.get("runtime_source_digest")
    if observed_digest != expected_runtime_source_digest:
        logger.warning(
            "existing report %s has runtime source digest %r (expected %s) — not reused",
            run_id,
            observed_digest,
            expected_runtime_source_digest,
        )
        return None
    # 3차 방어(safety REFUTE 2026-09-03 채택): 같은 판 안에서도 채점 모드가 다르면 다른 채점
    # 계약이다 — run_id 소금이 유일 방어가 되지 않게 모드 동등도 명시 대조한다.
    observed_mode = document.get("manage_mode")
    if observed_mode != DEFAULT_REPLAY_MANAGE_MODE.value:
        logger.warning(
            "existing report %s was scored with manage_mode %r (batch scores %s) — not reused",
            run_id,
            observed_mode,
            DEFAULT_REPLAY_MANAGE_MODE.value,
        )
        return None
    return document


class _BatchReplayFailure(RuntimeError):
    """A pickle-safe row failure containing the original exception type and text."""


def _replay_document(directories, strategy_id, playbook, *, runs_root,
                     step_interval, trial_ledger, campaign_id, note):
    """One isolated replay; scorecard/history writes remain in the parent."""
    try:
        try:
            report = run_replay(
                directories, bundle=_scoring_bundle(strategy_id, playbook), runs_root=runs_root,
                step_interval=step_interval, trial_ledger=trial_ledger,
                campaign_id=campaign_id, holdout_reason=f"{note}: {strategy_id}",
            )
            return report.as_document(), False
        except ReplayStoreExists as exc:
            doc = _existing_report(
                runs_root, exc.run_id,
                expected_runtime_source_digest=runtime_source_content_digest(),
            )
            if doc is None:
                raise
            return doc, True
    except Exception as exc:
        # Custom replay exceptions can have non-message constructors. Transport only
        # their original display text, not an object that unpickles with changed args.
        raise _BatchReplayFailure(f"{type(exc).__name__}: {exc}") from None


def _batch_replays(directories, ids, supplied, *, workers, **kwargs):
    # Duplicate ids must keep the old run-then-reuse order, never race for one store.
    if workers == 1 or len(ids) != len(set(ids)):
        for strategy_id in ids:
            future = Future()
            try:
                future.set_result(_replay_document(
                    directories, strategy_id,
                    supplied.get(strategy_id, BASELINE_SCORING_PLAYBOOK), **kwargs,
                ))
            except Exception as exc:
                future.set_exception(exc)
            yield future
        return
    if not ids:
        return
    # Spawn prevents inherited SQLite handles, virtual clocks and indicator state.
    # Only the durable trial ledger is shared; each run retains its own store.
    with ProcessPoolExecutor(max_workers=min(workers, len(ids)),
                             mp_context=get_context("spawn")) as executor:
        futures = [executor.submit(
            _replay_document, directories, strategy_id,
            supplied.get(strategy_id, BASELINE_SCORING_PLAYBOOK), **kwargs,
        ) for strategy_id in ids]
        yield from futures  # Stable input order, including errors and reused reports.


def run_batch(
    dataset_dirs: str | Path | Sequence[str | Path],
    *,
    strategy_ids: Optional[Sequence[str]] = None,
    playbooks: Optional[Mapping[str, ManagementPlaybook]] = None,
    runs_root: str | Path = DEFAULT_RUNS_ROOT,
    batches_root: str | Path = DEFAULT_BATCHES_ROOT,
    seed_capital: float | None = None,
    step_interval: str = "5m",
    trial_ledger: object,
    campaign_id: str,
    hypothesis: str = "strategy sweep",
    workers: int = 1,
) -> Path:
    """전략별 1런 성적표를 쓰고 그 JSON 경로를 돌려준다.

    ``dataset_dirs`` = 데이터셋 디렉터리 하나 또는 여럿(S04 유니버스 — 여럿이면 그 심볼들이
    한 시계·한 자본 위에서 함께 재생된다). 산출 파일명·변천사 키는 **유니버스 좌표**이고,
    데이터셋 하나짜리 유니버스에서는 그 좌표가 종전의 ``dataset_id`` 그대로다(호환).

    ``playbooks`` = 전략별 관리 매뉴얼(번들이 선언한 것). 키가 있는 전략은 그 매뉴얼로,
    없는 전략은 :data:`BASELINE_SCORING_PLAYBOOK` 으로 채점한다 — **번들 매뉴얼이 baseline 을
    이긴다**. 이 창에서 돌지 않는 전략의 매뉴얼을 넘기면 조용히 무시하지 않고 거절한다
    (성적표에 반영되지 않은 입력은 "반영된 척"의 씨앗이다).

    ``trial_ledger``/``campaign_id`` = **필수**다(2026-09-08 검수 S1 #4·S2 #7). 스윕은 이
    저장소에서 가장 많은 시험을 만드는 경로인데 구판은 계보 인자 없이 ``run_replay`` 를 불러
    19 전략 전량이 **미기록**으로 지나갔다 — 그러면 다중 시험 보정(DSR/PBO)의 분모가 될 시도
    전량이 원장에 없다. 조용한 미기록 대신 큰 실패로 막는다. 스윕은 최종 홀드아웃을 열지
    않는다(``final_holdout=False``): 열람은 승격 평가 런의 명시 행위다.
    ``workers`` = 1 or 2 replay processes. The caller allocates these slots within
    the global replay/RAM budget; this does not assert that other runs are idle.
    Parallel runs require a durable SQLite trial ledger. Repeated strategy ids
    retain sequential execution so exact retries cannot race for the same store.
    """
    if type(workers) is not int or workers not in (1, 2):
        raise ValueError("workers must be 1 or 2")
    if workers > 1 and not isinstance(trial_ledger, SqliteTrialLedger):
        raise ValueError("parallel batch requires a durable SqliteTrialLedger")
    if trial_ledger is None:
        raise ValueError(
            "a batch must record its lineage: pass a trial_ledger (19 unrecorded sweep runs "
            "are 19 trials that the multiple-testing correction will never see)"
        )
    if not str(campaign_id).strip():
        raise ValueError("a batch needs a campaign_id (the lineage row's owner)")
    note = str(hypothesis).strip()
    if not note:
        raise ValueError("a batch needs a hypothesis (the ledger records WHY it ran)")
    directories = _dataset_directories(dataset_dirs)
    runs_root = Path(runs_root)
    batches_root = Path(batches_root)
    snapshots_root = batches_root / "strategy_snapshots"
    history_root = batches_root.parent / "strategy_history"
    ids = list(strategy_ids) if strategy_ids else _all_strategy_ids()
    supplied = dict(playbooks or {})
    unknown = sorted(set(supplied) - set(ids))
    if unknown:
        raise ValueError(
            f"playbooks carry strategies that this batch does not score: {unknown}"
        )

    manifests = [
        json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        for directory in directories
    ]
    # 데이터셋 정체 읽기는 ``replay/universe.manifest_refs`` 하나가 소유한다(SSOT): 배치와
    # 드라이버의 계보 게이트가 같은 규칙(문서 digest 인용 + (symbol, dataset_id) 정렬)을 써야
    # 배치 파일명·run identity·holdout 결속 키가 갈라지지 않는다.
    refs = manifest_refs(directories)
    # 유니버스 좌표는 드라이버와 **같은 함수**가 만든다 — 배치 파일명과 run identity 가
    # 갈라지지 않게(SSOT = ``replay/universe.universe_identity``).
    universe_id, universe_digest = universe_identity(refs)
    # ``dataset_digest`` 는 **manifest digest 그대로** 남는다(2026-09-08 검수 S2 #5): 운영
    # 파이프라인이 산출을 입력 manifest 와 대조하고(``scripts/replay/run_batch_pipeline.ps1``
    # 의 ``$document.dataset_digest -ne $Manifest.digest`` throw), 데스크가 같은 키로 두 성적표의
    # 데이터셋 동일성을 판정한다(``scripts/ops/desk_data.py``). 유니버스 좌표는 새 키
    # ``universe_digest`` 가 싣는다 — 값의 의미를 조용히 바꾸는 대신 축을 하나 더 만든다.
    # 여러 데이터셋 유니버스에는 대조할 단일 manifest 가 없으므로 이 키는 비운다(빈 값 =
    # "이 성적표는 단일 데이터셋 대조 대상이 아니다"이고, 두 소비자 모두 빈 값을 건너뛴다).
    dataset_digest = refs[0].digest if len(refs) == 1 else ""
    symbols = sorted(ref.symbol for ref in refs)
    # 공통 창 = 시작일의 최댓값 ~ 종료일의 최솟값(드라이버의 교집합 시간축과 같은 규칙).
    window_start = max(str(document.get("start_date")) for document in manifests)
    window_end = min(str(document.get("end_date")) for document in manifests)
    rows: List[Dict[str, object]] = []
    replays = _batch_replays(
        directories, ids, supplied, workers=workers, runs_root=runs_root,
        step_interval=step_interval, trial_ledger=trial_ledger,
        campaign_id=str(campaign_id).strip(), note=note,
    )
    for index, (strategy_id, replay) in enumerate(zip(ids, replays), start=1):
        playbook = supplied.get(strategy_id, BASELINE_SCORING_PLAYBOOK)
        # 어떤 매뉴얼이 이 행을 채점했는가 — 성공·실패·재사용 무관하게 먼저 적는다(런이 죽어도
        # "무엇을 채점하려 했는지"는 남아야 한다).
        playbook_document = _playbook_document(playbook)
        row: Dict[str, object] = {
            "strategy_id": strategy_id,
            "playbook_id": playbook.playbook_id,
            "playbook_digest": playbook_document["digest"],
            "playbook_steps": playbook_document["steps"],
            "playbook_source": "supplied" if strategy_id in supplied else "baseline",
        }
        try:
            doc, reused = replay.result()
            if reused:
                row["reused"] = True
            economics = doc.get("economics") or {}
            funnel = doc.get("funnel") or {}
            row.update({
                "run_id": doc.get("run_id"),
                "bundle_effect": (doc.get("bundle") or {}).get("effect"),
                # 이 행을 채점한 관리 권한 — 리포트가 말한 값을 그대로 옮긴다(배치가 따로 주장하지
                # 않는다). 재사용된 옛 리포트(판 1)는 이 키가 없어 ``None`` 으로 남고, 그 자체가
                # "격자와 함께 채점된 행"이라는 정직한 표시다.
                "manage_mode": doc.get("manage_mode"),
                # 억제 크기 — 리포트가 센 값을 그대로 옮긴다(배치가 다시 세지 않는다). 판 3 이하
                # 리포트는 이 키가 없어 None 으로 남고, 그것이 "억제 크기 미기재 성적"의 표시다.
                "manage_suppressed_by_action": funnel.get("manage_suppressed_by_action"),
                "candidates": funnel.get("scan_candidates"),
                "entry_fills": funnel.get("entry_fills"),
                "add_fills": funnel.get("add_fills"),
                "closes": economics.get("closes"),
                "wins": economics.get("wins"),
                "losses": economics.get("losses"),
                "net_r_sum": economics.get("net_r_sum"),
                "return_fraction": economics.get("return_fraction"),
                # 실현 청산 곡선 낙폭(미실현 미포함) — report_version 4 개명을 그대로 따른다.
                "max_realized_drawdown_fraction": economics.get(
                    "max_realized_drawdown_fraction"
                ),
                "fees_paid": economics.get("fees_paid"),
            })
            try:
                quant = build_quant_report(
                    runs_root / str(doc.get("run_id")),
                    seed_capital=seed_capital or economics.get("seed_equity") or 10000.0,
                    dataset_meta=doc.get("dataset") or {},
                    fidelity=doc.get("fidelity") or {},
                )
                q = json.loads(quant.to_json()) if hasattr(quant, "to_json") else None
                if q:
                    overall = q.get("overall") or {}
                    dist = q.get("distribution") or {}
                    # 홀드아웃 요약 — 성적표가 계산한 값을 그대로 옮긴다(배치가 다시 자르지 않는다).
                    # 분할 불가(창 미인용)면 키들이 None 으로 남고 ``split_available`` 이 그 사실을
                    # 말한다 — 빈 값이 "0건"이나 "일관됨"으로 읽히지 않게 한다.
                    split = q.get("split") or {}
                    consistency = split.get("consistency") or {}
                    row.update({
                        "profit_factor": overall.get("profit_factor"),
                        "win_rate": overall.get("win_rate"),
                        "expectancy_r": dist.get("expectancy_r"),
                        "by_market_direction": (q.get("breakdowns") or {}).get("by_market_direction"),
                        "split_available": split.get("available"),
                        "split_boundary_at": split.get("boundary_at"),
                        # 학습이 런 안에서 갱신됐는지 — frozen 이 아니면 이 행의 홀드아웃은
                        # 과적합 가드가 아니다(성적표가 프로브한 값 그대로).
                        "split_learning_state": split.get("learning_state"),
                        "split_is_closes": (split.get("in_sample") or {}).get("trades"),
                        "split_oos_closes": (split.get("out_of_sample") or {}).get("trades"),
                        "split_is_expectancy_r": consistency.get("in_sample_expectancy_r"),
                        "split_oos_expectancy_r": consistency.get("out_of_sample_expectancy_r"),
                        # 낙폭은 **R 공간만** 행에 싣는다 — 견적 낙폭%는 그 코호트의 복리 자본
                        # 규모를 타서 전략·구간 간 비교에 쓸 수 없다(quant REFUTE F1).
                        "split_is_max_drawdown_r": (split.get("in_sample") or {}).get(
                            "max_drawdown_r"
                        ),
                        "split_oos_max_drawdown_r": (split.get("out_of_sample") or {}).get(
                            "max_drawdown_r"
                        ),
                        "split_consistency": consistency.get("label"),
                        "warnings": [w.get("code") for w in (q.get("warnings") or [])],
                    })
            except Exception as exc:
                row["quant_error"] = f"{type(exc).__name__}: {exc}"
        except _BatchReplayFailure as exc:
            row["error"] = str(exc)
        except Exception as exc:  # 한 전략 실패가 배치를 죽이지 않는다 — 실패는 실패로 기록
            row["error"] = f"{type(exc).__name__}: {exc}"
        # 소스 스냅샷 + 변천사 원장 (성공·실패 무관 — "이 코드로 이 결과"가 기록의 본질)
        try:
            snap = _strategy_source_snapshot(strategy_id, snapshots_root)
            if snap:
                row["source_sha256"] = snap["source_sha256"]
                row["source_snapshot"] = snap["path"]
                _append_history(history_root, strategy_id, {
                    "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "source_sha256": snap["source_sha256"],
                    "source_snapshot": snap["path"],
                    # 판 9(S04): 데이터셋 축 = 유니버스 좌표(단일이면 종전 dataset_id 와 동일).
                    # 두 키를 함께 적어 옛 원장 행과 같은 어휘로 읽힌다.
                    "universe_id": universe_id,
                    "universe_digest": universe_digest,
                    "dataset_id": universe_id,
                    "dataset_digest": dataset_digest,
                    "datasets": [ref.as_document() for ref in refs],
                    "step_interval": step_interval,
                    # 변천사는 "이 코드로 이 결과"의 원장이다 — 관리 매뉴얼도 그 결과를 만드는
                    # 입력이므로 같이 적히고, 중복 판정 키에도 들어간다(다른 매뉴얼 = 다른 항목).
                    "playbook_id": playbook.playbook_id,
                    "playbook_digest": playbook.digest,
                    # 어떤 관리 권한으로 잰 성적인가 — 중복 판정 키에도 들어간다(위 ``_key``).
                    # 행이 말한 값을 그대로 옮긴다(재사용된 옛 리포트면 None = 모드 미기재).
                    "manage_mode": row.get("manage_mode"),
                    "window": {"start": window_start, "end": window_end},
                    "symbol": "+".join(symbols),
                    "symbols": symbols,
                    "run_id": row.get("run_id"),
                    "candidates": row.get("candidates"),
                    "closes": row.get("closes"),
                    "net_r_sum": row.get("net_r_sum"),
                    "win_rate": row.get("win_rate"),
                    "profit_factor": row.get("profit_factor"),
                    "error": row.get("error"),
                })
        except Exception as exc:
            row["snapshot_error"] = f"{type(exc).__name__}: {exc}"
        rows.append(row)
        done = row.get("error") is None
        logger.warning("batch %d/%d %s %s", index, len(ids), strategy_id,
                       "ok" if done else f"ERROR {row['error']}")
        print(f"[{index}/{len(ids)}] {strategy_id}: "
              + (f"closes={row.get('closes')} net_r={row.get('net_r_sum')}" if done else f"ERROR {row['error']}"),
              flush=True)

    out_root = Path(batches_root)
    out_root.mkdir(parents=True, exist_ok=True)
    out_path = out_root / f"{universe_id}__{step_interval}.json"
    out_path.write_text(json.dumps({
        "batch_version": BATCH_VERSION,
        # 유니버스 좌표 — 데이터셋 하나짜리 배치에서는 종전 dataset_id·dataset_digest 와 같은
        # 자리에 **같은 값**으로, 같은 파일명으로 남는다(기존 소비자 무손상).
        # ``datasets``/``symbols`` 가 실제 재생 대상을 전량 싣고, ``symbol`` 은 여러 심볼이면
        # ``BTCUSDT+ETHUSDT`` 로 이어 적는다.
        "universe_id": universe_id,
        "universe_digest": universe_digest,
        "dataset_id": universe_id,
        "dataset_digest": dataset_digest,
        "datasets": [ref.as_document() for ref in refs],
        "step_interval": step_interval,
        "symbol": "+".join(symbols),
        "symbols": symbols,
        "window": {"start": window_start, "end": window_end},
        # 이 성적표의 기준 매뉴얼 — 행마다 playbook_id 가 있지만, 헤더에도 baseline 을 적어
        # "매뉴얼을 안 준 행은 무엇으로 채점됐나"를 파일 하나로 답할 수 있게 한다.
        "baseline_playbook": _playbook_document(BASELINE_SCORING_PLAYBOOK),
        # 이 배치가 요구한 관리 권한(드라이버 상수). 행마다 리포트가 말한 값이 따로 있으므로,
        # 둘이 다르면 그 행은 옛 리포트를 재사용한 행이다 — 헤더는 "무엇으로 채점하려 했는가"다.
        "manage_mode": DEFAULT_REPLAY_MANAGE_MODE.value,
        # 이 배치가 쓴 홀드아웃 좌표(성적표 기본값 그대로 — 배치는 분할을 재정의하지 않는다).
        # 행의 ``split_boundary_at`` 이 그 좌표로 실제 계산된 경계 시각이다.
        "holdout_split": {
            "fraction": OOS_HOLDOUT_FRACTION,
            "attribution": SPLIT_ATTRIBUTION,
            "minimum_cohort_trades": SMALL_SAMPLE_MINIMUM,
        },
        "rows": rows,
    }, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"batch written: {out_path} ({len(rows)} strategies)", flush=True)
    return out_path


def main() -> None:
    from auto_trade.research.replay._cli import configure_utf8_console

    configure_utf8_console()
    parser = argparse.ArgumentParser(description="R2 strategy scorecard batch")
    parser.add_argument(
        "--dataset",
        default="",
        help="single dataset directory (a length-1 universe — delegates to --datasets)",
    )
    parser.add_argument(
        "--datasets",
        default="",
        help="comma-separated dataset directories replayed as ONE universe "
             "(one virtual clock, one account, one reservation ledger)",
    )
    parser.add_argument("--strategies", default="", help="comma ids (default: all weapons)")
    parser.add_argument("--runs-root", default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1,
                        help="replay process slots within the global replay/RAM budget")
    parser.add_argument(
        "--batches-root",
        default=DEFAULT_BATCHES_ROOT,
        help="batch JSON/snapshot output root (parallel callers must use separate roots)",
    )
    parser.add_argument("--step", default="5m", help="replay step interval (기본 5m — 최단 레그 대기 900s 도 관측되는 실측 판정값)")
    parser.add_argument(
        "--trial-ledger",
        required=True,
        help="research lineage ledger (sqlite path) — every sweep run is recorded as a trial",
    )
    parser.add_argument(
        "--campaign",
        required=True,
        help="campaign id that owns this sweep's trials (registered on first use)",
    )
    parser.add_argument(
        "--hypothesis",
        default="strategy sweep",
        help="why this sweep ran (recorded on every trial row)",
    )
    args = parser.parse_args()
    ids = [s.strip() for s in args.strategies.split(",") if s.strip()] or None
    directories = [item.strip() for item in args.datasets.split(",") if item.strip()]
    if args.dataset:
        # ``--dataset`` 은 길이 1 유니버스로 위임한다(두 인자를 동시에 주면 어느 쪽이 재생됐는지
        # 성적표만 보고 알 수 없으므로 거절한다 — 조용한 우선순위 금지).
        if directories:
            parser.error("pass either --dataset or --datasets, not both")
        directories = [args.dataset]
    if not directories:
        parser.error("--dataset or --datasets is required")
    ledger = SqliteTrialLedger(args.trial_ledger)
    # 캠페인은 계보 행의 주인일 뿐이다 — 등록은 홀드아웃 열람이 아니므로 봉인과 무관하고,
    # 같은 값의 재등록은 멱등이다(다른 값이면 원장이 거절한다).
    ledger.register_campaign(
        Campaign(
            campaign_id=args.campaign.strip(),
            acceptance_spec_digest=AcceptanceSpec.stage_one_default().digest,
            final_holdout_id=f"holdout:{universe_data_identity(manifest_refs(directories))}",
            registered_at=datetime.now(timezone.utc),
        )
    )
    run_batch(
        directories,
        strategy_ids=ids,
        runs_root=args.runs_root,
        batches_root=args.batches_root,
        step_interval=args.step,
        trial_ledger=ledger,
        campaign_id=args.campaign.strip(),
        hypothesis=args.hypothesis,
        workers=args.workers,
    )


if __name__ == "__main__":
    main()
