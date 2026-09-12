"""Append-only research campaign, trial, and final-holdout access ledger.

Two implementations share one contract: :class:`InMemoryTrialLedger` for tests/ephemeral use and
:class:`SqliteTrialLedger` (WAL, ``BEGIN IMMEDIATE``) for the durable plane. The holdout-access
guard is the load-bearing invariant — final holdout is ONE-USE per campaign, and that fact must
survive a process restart, which is why the in-memory ledger alone was a defect (2026-07-16 검수
S2, 봉합 2026-08-01).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path


#: 이 계보 행이 **무엇을 하는 런**이었나 — 연구 재생(후보를 고르려고 읽은 창)인가, 최종
#: 홀드아웃(그 창으로 채점한 런)인가. 봉인이 "연구가 읽었나"를 답하려면 행 자체가 그 사실을
#: 실어야 한다: 구판은 홀드아웃 런이 자기 행을 ``trial_id`` 로 제외했는데, 연구 런과 모든 축이
#: 같으면 그 하나의 행이 연구 행이자 자기 행이라 봉인이 통째로 우회됐다(2026-09-08 R3 검수 S1).
TRIAL_MODE_RESEARCH = "research_replay"
TRIAL_MODE_FINAL_HOLDOUT = "final_holdout"
_TRIAL_MODES = frozenset({TRIAL_MODE_RESEARCH, TRIAL_MODE_FINAL_HOLDOUT})


def _same_campaign(stored: "Campaign", supplied: "Campaign") -> bool:
    """같은 캠페인인가 — **정체 필드만** 본다(등록 시각은 사실이지 정체가 아니다).

    재등록은 흔한 정상 경로다(배치 CLI 가 매 호출마다 등록을 시도한다). 벽시계까지 비교하면
    두 번째 호출이 "campaign id conflict" 로 죽어, 계보를 기록하려는 쪽이 기록을 포기하게 된다.
    """
    return (
        stored.campaign_id == supplied.campaign_id
        and stored.acceptance_spec_digest == supplied.acceptance_spec_digest
        and stored.final_holdout_id == supplied.final_holdout_id
    )


def _same_trial(stored: "TrialRecord", supplied: "TrialRecord") -> bool:
    """같은 시험인가 — 정체(캠페인·가설·code/data/config digest)만 본다.

    같은 입력의 재실행은 같은 trial 이고(원장이 멱등), 첫 기록 시각이 그 시험이 **언제 처음
    일어났는지**의 사실로 남는다. 가설이나 digest 가 하나라도 다르면 다른 시험이다 — 결과를
    본 뒤 가설만 바꿔 쓰는 것(HARKing)이 정확히 그 경로라 여기서 거절한다.
    """
    return (
        stored.trial_id == supplied.trial_id
        and stored.campaign_id == supplied.campaign_id
        and stored.hypothesis == supplied.hypothesis
        and stored.code_digest == supplied.code_digest
        and stored.data_digest == supplied.data_digest
        and stored.config_digest == supplied.config_digest
        and stored.mode == supplied.mode
    )


def _append_only_research_message() -> str:
    """``append_trial`` 이 홀드아웃 행을 거절하는 사유 — 두 구현 공용.

    모드는 라벨이고 열람은 사실이다. 라벨만 원장 API 로 쓸 수 있으면 "이 창을 홀드아웃으로
    채점했다"는 계보를 남기면서 **아무것도 소모하지 않는다** — 봉인이 세는 것은 연구 행이므로
    그런 행 뒤에도 같은 창의 홀드아웃이 그대로 승인됐다(2026-09-08 R4 검수 S1).
    """
    return (
        f"append_trial records research runs only: a {TRIAL_MODE_FINAL_HOLDOUT} row is written "
        "by open_final_holdout, which binds it to the holdout access in one transaction"
    )


def _orphan_holdout_message(trial_id: str) -> str:
    """열람과 결속되지 않은 홀드아웃 행을 만났을 때 — 뒤늦게 결속해 주지 않는다(fail-closed).

    새 원장에는 그런 행이 생길 수 없다(이 결속이 곧 계약이다). 옛 파일에는 있을 수 있고, 그
    행이야말로 "채점은 했는데 아무것도 소모하지 않은" 런의 흔적이므로 그 창은 더 열지 않는다.
    """
    return (
        f"orphan {TRIAL_MODE_FINAL_HOLDOUT} row {trial_id}: no holdout access is bound to it — "
        "refusing to bind one after the fact"
    )


def _holdout_request(
    trial: "TrialRecord", reason: str, data_identity: str
) -> tuple[str, str]:
    """홀드아웃 열람 요청의 형태 검증 — 두 구현 공용(계약이 갈리면 규율도 갈린다).

    행이 여는 창과 열람이 소모하는 창은 **같은 값**이어야 한다. 둘이 갈리면 계보는 A 를
    채점했다고 적고 봉인은 B 를 닫는다 — 그 틈이 곧 두 번째 열람이다.
    """
    if trial.mode != TRIAL_MODE_FINAL_HOLDOUT:
        raise ValueError(
            f"open_final_holdout needs a trial row in mode {TRIAL_MODE_FINAL_HOLDOUT} "
            f"(got {trial.mode})"
        )
    normalized_reason = _text(reason, "reason")
    identity = _text(data_identity, "data_identity")
    if trial.data_digest != identity:
        raise ValueError(
            "data_identity must equal the trial row's data_digest — the holdout row has to "
            "name the window it opens"
        )
    return normalized_reason, identity


def _researched_message(trial_id: str) -> str:
    """연구가 이미 읽은 데이터를 홀드아웃으로 열려 할 때의 거절 사유 — 두 구현 공용.

    사유 문자열이 갈라지면 호출자가 두 구현을 다르게 잡는다(같은 계약, 같은 문장).
    """
    return (
        f"holdout_already_used_in_research: trial {trial_id} already read this data identity — "
        "a window used to select candidates cannot also be the final holdout"
    )


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _utc_now() -> datetime:
    """Default registry clock — a **module-level** function, never a lambda.

    ``SqliteTrialLedger`` crosses a process boundary by value: the parallel batch lane
    (``replay/batch._batch_replays``) submits the ledger to a *spawn* ``ProcessPoolExecutor``,
    so every attribute it holds must pickle. A default ``clock=lambda: ...`` is pickled by
    qualified name and ``SqliteTrialLedger.<lambda>`` does not exist at module scope →
    ``PicklingError``, i.e. the durable-ledger requirement that gates ``workers=2`` would be
    satisfied by an object that can never reach the worker (2026-09-13).
    """
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    acceptance_spec_digest: str
    final_holdout_id: str
    registered_at: datetime

    def __post_init__(self) -> None:
        for name in ("campaign_id", "acceptance_spec_digest", "final_holdout_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.registered_at, "registered_at")


@dataclass(frozen=True)
class TrialRecord:
    trial_id: str
    campaign_id: str
    hypothesis: str
    code_digest: str
    data_digest: str
    config_digest: str
    created_at: datetime
    #: 연구 재생인가 최종 홀드아웃인가 (:data:`TRIAL_MODE_RESEARCH` / :data:`TRIAL_MODE_FINAL_HOLDOUT`).
    #: 봉인이 세는 것은 **연구가 읽은 창**이므로 이 축이 없으면 셀 수 없다. 기본값이 연구인
    #: 이유는 마이그레이션과 같다 — 모드가 적히기 전의 행은 보수적으로 연구로 본다.
    mode: str = TRIAL_MODE_RESEARCH

    def __post_init__(self) -> None:
        for name in (
            "trial_id",
            "campaign_id",
            "hypothesis",
            "code_digest",
            "data_digest",
            "config_digest",
            "mode",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.mode not in _TRIAL_MODES:
            raise ValueError(f"mode must be one of {sorted(_TRIAL_MODES)}")
        _aware(self.created_at, "created_at")


@dataclass(frozen=True)
class HoldoutAccess:
    campaign_id: str
    holdout_id: str
    requested_at: datetime
    reason: str
    #: WHAT was opened — the data identity (content digests, never a name). This is the seal key:
    #: campaign ids, holdout ids and dataset ids are records, not permissions (2026-09-08 review
    #: S1: renaming any of the three returned an already-read window to "unused").
    data_identity: str = ""
    #: WHICH lineage row this access paid for — written in the same transaction as that row, so
    #: ``final_holdout`` 행 존재 ⇔ 같은 ``trial_id`` 의 열람 행 존재 (2026-09-08 R4 검수 S1).
    #: 빈 값은 이 결속이 생기기 전에 기록된 옛 행뿐이다(마이그레이션 NULL).
    trial_id: str = ""


@dataclass(frozen=True)
class TrialWindow:
    """Physical whole-account KST calendar interval, independent of dataset hashes."""
    start: date
    end: date

    def __post_init__(self):
        if type(self.start) is not date or type(self.end) is not date or self.start >= self.end:
            raise ValueError("trial window must be a nonempty KST date interval")


@dataclass(frozen=True)
class GrowthLookRequest:
    candidate_id: str
    spec_digest: str
    look_index: int
    window: TrialWindow

    def __post_init__(self):
        for name in ("candidate_id", "spec_digest"):
            value = getattr(self, name)
            if type(value) is not str or not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be canonical nonempty text")
        if type(self.look_index) is not int or self.look_index < 1 or type(self.window) is not TrialWindow:
            raise ValueError("growth look needs a positive integer index and typed window")


@dataclass(frozen=True)
class GrowthLookReceipt:
    trial_id: str
    campaign_id: str
    candidate_id: str
    spec_digest: str
    look_index: int
    window: TrialWindow
    code_digest: str
    policy_digest: str
    data_identity: str
    requested_at: datetime
    written_at: datetime
    durable: bool = False


def _window_clock(window, trial, requested_at, observed_at, last_written=None):
    if type(window) is not TrialWindow:
        raise ValueError("a typed physical trial window is required")
    _aware(requested_at, "requested_at")
    _aware(observed_at, "observed_at")
    end = datetime.combine(window.end, day_time(), tzinfo=timezone(timedelta(hours=9)))
    if not max(end, trial.created_at) <= requested_at <= observed_at:
        raise ValueError("window/trial/access must precede the actual registry clock")
    if last_written is not None and observed_at < last_written:
        raise ValueError("physical trial registry clock regressed")


def _growth_request(growth, window, trial, campaign):
    if growth is None:
        return
    if (type(growth) is not GrowthLookRequest or growth.window != window
            or trial.hypothesis != "s18:" + growth.spec_digest
            or campaign.acceptance_spec_digest != growth.spec_digest):
        raise ValueError("growth registry campaign/trial/spec lineage mismatch")


def _growth_receipt(growth, trial, access, written, *, durable=False):
    return GrowthLookReceipt(trial.trial_id, trial.campaign_id, growth.candidate_id,
        growth.spec_digest, growth.look_index, growth.window, trial.code_digest,
        trial.config_digest, trial.data_digest, access.requested_at, written, durable)


class _GrowthBoundLedger:
    """Adapter for the EXISTING acceptance loader guard; no statistical evaluator here."""
    def __init__(self, ledger, spec):
        self.ledger = ledger
        self.request = GrowthLookRequest(spec.candidate_id, spec.digest, spec.look_index,
                                        TrialWindow(spec.window_start, spec.window_end))

    def register_campaign(self, campaign):
        return self.ledger.register_campaign(campaign)

    def open_final_holdout(self, trial, **kwargs):
        return self.ledger.open_final_holdout(trial, window=self.request.window, growth=self.request, **kwargs)


class InMemoryTrialLedger:
    """Same contract as :class:`SqliteTrialLedger` (the durable one) — tests/ephemeral use."""

    def __init__(self, *, clock=_utc_now) -> None:
        self._lock = threading.RLock()
        self._campaigns: dict[str, Campaign] = {}
        self._trials: dict[str, TrialRecord] = {}
        self._holdout_access: dict[str, HoldoutAccess] = {}
        self._clock = clock
        self._windows: dict[str, tuple[TrialWindow, datetime]] = {}
        self._growth_looks: dict[str, GrowthLookReceipt] = {}

    def for_growth(self, spec):
        return _GrowthBoundLedger(self, spec)

    def read_growth_look(self, trial_id):
        with self._lock:
            return self._growth_looks.get(trial_id)

    def next_growth_look_index(self):
        with self._lock:
            return len(self._holdout_access) + 1

    def register_campaign(self, campaign: Campaign) -> Campaign:
        with self._lock:
            existing = self._campaigns.get(campaign.campaign_id)
            if existing is not None:
                if not _same_campaign(existing, campaign):
                    raise RuntimeError("campaign id conflict")
                return existing
            self._campaigns[campaign.campaign_id] = campaign
            return campaign

    def append_trial(self, trial: TrialRecord, *, window: TrialWindow | None = None) -> TrialRecord:
        if trial.mode == TRIAL_MODE_FINAL_HOLDOUT:
            raise RuntimeError(_append_only_research_message())
        with self._lock:
            if trial.campaign_id not in self._campaigns:
                raise RuntimeError("trial campaign does not exist")
            # 두 구현은 **같은 계약**이어야 한다 (S05, latent_coupling): 봉인이 durable 쪽에만
            # 있으면 in-memory 로 검증한 규율이 durable 에서 다르게 굴고, 그 반대도 마찬가지다.
            if trial.campaign_id in self._holdout_access:
                raise RuntimeError(
                    "campaign is sealed: final holdout was already accessed — no further trials"
                )
            existing = self._trials.get(trial.trial_id)
            if existing is not None:
                if not _same_trial(existing, trial):
                    raise RuntimeError("trial id conflict")
                if window is not None and (trial.trial_id not in self._windows or self._windows[trial.trial_id][0] != window):
                    raise RuntimeError("physical trial window conflict; no retroactive attestation")
                return existing
            if window is not None:
                observed = self._clock()
                _window_clock(window, trial, observed, observed, max((w[1] for w in self._windows.values()), default=None))
                self._windows[trial.trial_id] = (window, observed)
            self._trials[trial.trial_id] = trial
            return trial

    def open_final_holdout(
        self,
        trial: TrialRecord,
        *,
        requested_at: datetime,
        reason: str,
        data_identity: str,
        window: TrialWindow | None = None,
        growth: GrowthLookRequest | None = None,
    ) -> HoldoutAccess:
        """Spend this campaign's final holdout ONCE — sealed on the DATA, not on the names.

        열람과 그 계보 행은 **한 트랜잭션**에서만 함께 생긴다 (2026-09-08 R4 검수 S1): 라벨만
        쓰는 길(``append_trial(mode=final_holdout)``)이 열려 있으면 실제 열람 0 건인 채로 "이
        창을 홀드아웃으로 채점했다"가 계보에 남고, 봉인은 연구 행만 세므로 같은 창이 그 뒤에도
        승인된다(Codex 반례). 그래서 이 메서드가 final_holdout 행을 만드는 유일한 길이고,
        불변식은 ``final_holdout 행 존재 ⇔ 같은 trial_id 의 holdout_access 행 존재`` 다.

        ``data_identity`` = the content identity of the window being opened
        (``replay/universe.universe_data_identity``). Three names sit beside it — campaign id,
        holdout id, dataset id — and none of them may buy a second read: each was a live bypass
        (2026-09-08 review S1 #4). The names stay as records so the ledger can answer "who opened
        it and why".

        One more gate sits beside the seal: a window that a RESEARCH trial already read cannot
        become the final holdout (``holdout_already_used_in_research``, 2026-09-08 R2 review S1).
        The access ledger alone cannot see that — it only knows what was opened AS a holdout —
        so both twins check ``trial_records`` for the same data identity, counting RESEARCH rows
        only. 자기 행은 그 검사 **뒤에** 같은 트랜잭션에서 쓰이므로 제외 대상이 아니다: 구판은
        "이 런이 방금 쓴 행"을 ``trial_id`` 로 제외했는데, 계보 축이 연구 런과 같은 홀드아웃
        런은 그 연구 행 자체를 자기 행으로 제외해 봉인을 통째로 우회했다(2026-09-08 R3 검수 S1).
        """
        _aware(requested_at, "requested_at")
        reason, identity = _holdout_request(trial, reason, data_identity)
        campaign_id = trial.campaign_id
        with self._lock:
            campaign = self._campaigns.get(campaign_id)
            if campaign is None:
                raise RuntimeError("campaign does not exist")
            _growth_request(growth, window, trial, campaign)
            spent_here = self._holdout_access.get(campaign_id)
            if spent_here is not None:
                # 같은 런의 재실행만 멱등이다 — 그 판정 근거는 **열람이 이 행에 결속돼 있다**는
                # 사실이지 이름이 같다는 것이 아니다.
                bound = self._trials.get(trial.trial_id)
                if (
                    spent_here.trial_id == trial.trial_id
                    and bound is not None
                    and _same_trial(bound, trial)
                ):
                    if window is not None:
                        recorded = self._windows.get(trial.trial_id)
                        if recorded is None or recorded[0] != window:
                            raise RuntimeError("physical trial window conflict; no retroactive attestation")
                        _window_clock(window, trial, requested_at, self._clock(),
                                      max(w[1] for w in self._windows.values()))
                        if growth is not None and self._growth_looks.get(trial.trial_id) != _growth_receipt(
                                growth, trial, spent_here, recorded[1]):
                            raise RuntimeError("growth look receipt conflict; no retroactive attestation")
                    return spent_here
                raise RuntimeError(
                    "campaign is sealed: final holdout was already accessed"
                )
            elsewhere = next(
                (
                    spent.campaign_id
                    for spent in self._holdout_access.values()
                    if spent.holdout_id == campaign.final_holdout_id
                ),
                None,
            )
            if elsewhere is not None:
                raise RuntimeError(
                    f"final holdout was already accessed by campaign {elsewhere}"
                )
            spent_data = next(
                (
                    spent.campaign_id
                    for spent in self._holdout_access.values()
                    if spent.data_identity == identity
                ),
                None,
            )
            if spent_data is not None:
                raise RuntimeError(
                    "this holdout DATA was already accessed by campaign "
                    f"{spent_data} — a new campaign/holdout/dataset name does not make it unread"
                )
            researched = next(
                (
                    record.trial_id
                    for record in self._trials.values()
                    if record.data_digest == identity
                    and record.mode == TRIAL_MODE_RESEARCH
                ),
                None,
            )
            if researched is not None:
                raise RuntimeError(_researched_message(researched))
            # 남은 것은 이 정체성의 **결속 안 된** 홀드아웃 행뿐이다(결속된 행이면 위의 데이터
            # 봉인이 이미 걸렸다) — 옛 파일의 고아 행이므로 fail-closed 로 거절한다.
            orphan = next(
                (
                    record.trial_id
                    for record in self._trials.values()
                    if record.data_digest == identity
                ),
                None,
            )
            if orphan is not None:
                raise RuntimeError(_orphan_holdout_message(orphan))
            # 이 정체성의 행은 바로 위에서 전부 걸렀으므로, 같은 id 로 남아 있을 수 있는 것은
            # **다른 시험**뿐이다(같은 id·다른 정체성 = 충돌).
            if trial.trial_id in self._trials:
                raise RuntimeError("trial id conflict")
            if window is not None:
                observed = self._clock()
                _window_clock(window, trial, requested_at, observed,
                              max((w[1] for w in self._windows.values()), default=None))
                if any(tid not in self._windows for tid in self._trials) or any(
                        a.trial_id not in self._windows for a in self._holdout_access.values()):
                    raise RuntimeError("physical trial history is unattested; legacy windows are unknown")
                if any(window.start < w.end and w.start < window.end for w, _ in self._windows.values()):
                    raise RuntimeError("physical evaluation window was already consumed")
                if growth is not None and growth.look_index != len(self._holdout_access) + 1:
                    raise RuntimeError("global growth look index conflict")
            access = HoldoutAccess(
                campaign_id=campaign_id,
                holdout_id=campaign.final_holdout_id,
                requested_at=requested_at,
                reason=reason,
                data_identity=identity,
                trial_id=trial.trial_id,
            )
            self._holdout_access[campaign_id] = access
            self._trials[trial.trial_id] = trial
            if window is not None:
                self._windows[trial.trial_id] = (window, observed)
                if growth is not None:
                    self._growth_looks[trial.trial_id] = _growth_receipt(growth, trial, access, observed)
            return access


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class SqliteTrialLedger:
    """Durable (WAL) trial/campaign/holdout-access ledger — same contract as the in-memory one.

    Append-only: campaigns and trials are idempotent on identical payloads and conflict on
    divergent payloads under the same id. ``open_final_holdout`` is single-use per campaign and
    the use is committed durably, so a restart cannot re-open an already-spent holdout.
    """

    def __init__(self, path: str | Path, *, connect_timeout: float = 1.0,
                 clock=_utc_now) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._clock = clock
        self._initialize()

    def for_growth(self, spec):
        return _GrowthBoundLedger(self, spec)

    def read_growth_look(self, trial_id):
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM growth_look_registrations_v1 WHERE trial_id=?", (trial_id,)).fetchone()
            return None if row is None else _growth_from_row(row)
        finally:
            connection.close()

    def next_growth_look_index(self):
        """Advisory next k; open_final_holdout performs the authoritative atomic CAS."""
        connection = self._connect()
        try:
            return connection.execute("SELECT COUNT(*)+1 FROM holdout_access").fetchone()[0]
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        # sqlite3 커넥션의 with-__exit__는 커밋만 하고 close하지 않는다 — 명시 close (quant S3-3).
        connection = self._connect()
        try:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS trial_campaigns (
                    campaign_id TEXT PRIMARY KEY,
                    acceptance_spec_digest TEXT NOT NULL,
                    final_holdout_id TEXT NOT NULL,
                    registered_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trial_records (
                    trial_id TEXT PRIMARY KEY,
                    campaign_id TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    data_digest TEXT NOT NULL,
                    config_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'research_replay'
                );
                CREATE TABLE IF NOT EXISTS holdout_access (
                    campaign_id TEXT PRIMARY KEY,
                    holdout_id TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    data_identity TEXT NOT NULL DEFAULT '',
                    trial_id TEXT
                );
                CREATE TABLE IF NOT EXISTS physical_trial_windows_v1 (
                    trial_id TEXT PRIMARY KEY, window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL, written_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_physical_trial_window
                    ON physical_trial_windows_v1(window_start,window_end);
                CREATE TABLE IF NOT EXISTS growth_look_registrations_v1 (
                    trial_id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL, spec_digest TEXT NOT NULL,
                    look_index INTEGER NOT NULL UNIQUE CHECK(look_index>0),
                    window_start TEXT NOT NULL, window_end TEXT NOT NULL,
                    code_digest TEXT NOT NULL, policy_digest TEXT NOT NULL,
                    data_identity TEXT NOT NULL, requested_at TEXT NOT NULL,
                    written_at TEXT NOT NULL
                );
                """
            )
            # Files written before the data seal existed carry no such column; add it rather
            # than reading NULL as "no data" (a silent hole in the seal).
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(holdout_access)")
            }
            if "data_identity" not in columns:
                connection.execute(
                    "ALTER TABLE holdout_access ADD COLUMN data_identity TEXT NOT NULL "
                    "DEFAULT ''"
                )
            # 열람↔계보 행 결속 축(R4 검수 S1). 옛 행은 결속 없이 기록됐으므로 NULL 을 허용한다
            # — 그 행들은 여전히 봉인을 닫고(캠페인·holdout·데이터 축), 다만 어느 행이 그것을
            # 소모했는지는 답하지 못한다. 새 열람은 전부 자기 행을 싣는다.
            if "trial_id" not in columns:
                connection.execute(
                    "ALTER TABLE holdout_access ADD COLUMN trial_id TEXT"
                )
            # 같은 이유로 모드 축도 뒤늦게 붙는다 — 옛 행은 **연구로 간주**한다(보수적: 연구로
            # 세면 봉인이 닫히는 쪽으로 틀린다). 기본값을 그렇게 두면 마이그레이션이 곧 의미다.
            trial_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(trial_records)")
            }
            if "mode" not in trial_columns:
                connection.execute(
                    "ALTER TABLE trial_records ADD COLUMN mode TEXT NOT NULL "
                    f"DEFAULT '{TRIAL_MODE_RESEARCH}'"
                )
        finally:
            connection.close()

    def register_campaign(self, campaign: Campaign) -> Campaign:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM trial_campaigns WHERE campaign_id = ?",
                (campaign.campaign_id,),
            ).fetchone()
            if row is not None:
                stored = _campaign_from_row(row)
                if not _same_campaign(stored, campaign):
                    raise RuntimeError("campaign id conflict")
                connection.execute("COMMIT")
                return stored
            connection.execute(
                "INSERT INTO trial_campaigns VALUES (?, ?, ?, ?)",
                (
                    campaign.campaign_id,
                    campaign.acceptance_spec_digest,
                    campaign.final_holdout_id,
                    _iso(campaign.registered_at),
                ),
            )
            connection.execute("COMMIT")
            return campaign
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    def append_trial(self, trial: TrialRecord, *, window: TrialWindow | None = None) -> TrialRecord:
        if trial.mode == TRIAL_MODE_FINAL_HOLDOUT:
            raise RuntimeError(_append_only_research_message())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            campaign = connection.execute(
                "SELECT campaign_id FROM trial_campaigns WHERE campaign_id = ?",
                (trial.campaign_id,),
            ).fetchone()
            if campaign is None:
                raise RuntimeError("trial campaign does not exist")
            # HOLDOUT SEAL (codex T5 S1, 2026-08-04): final holdout 을 이미 열람한 캠페인에
            # trial 을 더 쌓을 수 있으면 "홀드아웃 1회" 규율이 사후 튜닝으로 무력화된다 —
            # 열람 기록이 있으면 캠페인은 봉인(추가 trial 거부). 같은 트랜잭션 안에서 검사해
            # 열람과의 경합도 직렬화된다.
            spent = connection.execute(
                "SELECT campaign_id FROM holdout_access WHERE campaign_id = ?",
                (trial.campaign_id,),
            ).fetchone()
            if spent is not None:
                raise RuntimeError(
                    "campaign is sealed: final holdout was already accessed — no further trials"
                )
            row = connection.execute(
                "SELECT * FROM trial_records WHERE trial_id = ?",
                (trial.trial_id,),
            ).fetchone()
            if row is not None:
                stored = _trial_from_row(row)
                if not _same_trial(stored, trial):
                    raise RuntimeError("trial id conflict")
                if window is not None:
                    row = connection.execute("SELECT * FROM physical_trial_windows_v1 WHERE trial_id=?", (trial.trial_id,)).fetchone()
                    if row is None or _window_from_row(row) != window:
                        raise RuntimeError("physical trial window conflict; no retroactive attestation")
                connection.execute("COMMIT")
                return stored
            if window is not None:
                observed = self._clock()
                _window_clock(window, trial, observed, observed, _last_window_clock(connection))
                _insert_window(connection, trial.trial_id, window, observed)
            _insert_trial(connection, trial)
            connection.execute("COMMIT")
            return trial
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()

    def open_final_holdout(
        self,
        trial: TrialRecord,
        *,
        requested_at: datetime,
        reason: str,
        data_identity: str,
        window: TrialWindow | None = None,
        growth: GrowthLookRequest | None = None,
    ) -> HoldoutAccess:
        """Spend the final holdout ONCE, writing its lineage row in the SAME transaction.

        계약은 in-memory 쌍둥이와 같다 — 봉인 키는 데이터 정체이고, ``final_holdout`` 행은
        여기서만 생긴다(``append_trial`` 은 연구 행 전용, R4 검수 S1).
        """
        _aware(requested_at, "requested_at")
        reason, identity = _holdout_request(trial, reason, data_identity)
        campaign_id = trial.campaign_id
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            campaign = connection.execute(
                "SELECT * FROM trial_campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                raise RuntimeError("campaign does not exist")
            _growth_request(growth, window, trial, _campaign_from_row(campaign))
            spent = connection.execute(
                "SELECT * FROM holdout_access WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if spent is not None:
                # 멱등 재실행은 **열람이 이 행에 결속돼 있을 때만** — 이름이 같아서가 아니다.
                bound = connection.execute(
                    "SELECT * FROM trial_records WHERE trial_id = ?",
                    (trial.trial_id,),
                ).fetchone()
                if (
                    spent["trial_id"] == trial.trial_id
                    and bound is not None
                    and _same_trial(_trial_from_row(bound), trial)
                ):
                    replay = _access_from_row(spent)
                    if window is not None:
                        recorded = connection.execute("SELECT * FROM physical_trial_windows_v1 WHERE trial_id=?",
                                                      (trial.trial_id,)).fetchone()
                        if recorded is None or _window_from_row(recorded) != window:
                            raise RuntimeError("physical trial window conflict; no retroactive attestation")
                        _window_clock(window, trial, requested_at, self._clock(), _last_window_clock(connection))
                        row = connection.execute("SELECT * FROM growth_look_registrations_v1 WHERE trial_id=?", (trial.trial_id,)).fetchone()
                        if growth is not None and (row is None or _growth_from_row(row) != _growth_receipt(
                                growth, trial, replay, datetime.fromisoformat(recorded["written_at"]), durable=True)):
                            raise RuntimeError("growth look receipt conflict; no retroactive attestation")
                    connection.execute("COMMIT")
                    return replay
                raise RuntimeError(
                    "campaign is sealed: final holdout was already accessed"
                )
            # HOLDOUT IDENTITY SEAL (S05): 봉인 키가 campaign_id 하나뿐이면 "새 캠페인 id 로
            # 다시 등록"이 이미 열어 본 구간을 미사용으로 되돌린다(같은 final_holdout_id 를 두
            # 캠페인이 나눠 쓰는 경로). 규율이 지키려는 것은 캠페인 이름이 아니라 **그 평가
            # 구간**이므로, 같은 트랜잭션 안에서 holdout_id 로도 대조한다.
            elsewhere = connection.execute(
                "SELECT campaign_id FROM holdout_access WHERE holdout_id = ?",
                (campaign["final_holdout_id"],),
            ).fetchone()
            if elsewhere is not None:
                raise RuntimeError(
                    "final holdout was already accessed by campaign "
                    f"{elsewhere['campaign_id']}"
                )
            # DATA SEAL (S05 검수 S1 #4): 이름 셋(campaign_id·final_holdout_id·dataset_id)이
            # 전부 열람 권한을 만들 수 있었다. 봉인이 지키는 것은 그 **바이트**이므로 같은
            # 트랜잭션 안에서 데이터 정체로도 대조한다.
            spent_data = connection.execute(
                "SELECT campaign_id FROM holdout_access WHERE data_identity = ?",
                (identity,),
            ).fetchone()
            if spent_data is not None:
                raise RuntimeError(
                    "this holdout DATA was already accessed by campaign "
                    f"{spent_data['campaign_id']} — a new campaign/holdout/dataset name does "
                    "not make it unread"
                )
            # RESEARCH SEAL (2026-09-08 R2 검수 S1): 열람 원장만 보면 **연구 trial 이 이미 읽은**
            # 정체성을 홀드아웃으로 승인한다. 그 창으로 후보를 고른 뒤 같은 창으로 채점하면
            # 승격 판정이 자기가 고른 데이터로 자기를 채점한다 — 같은 트랜잭션 안에서 막는다.
            # 이 런의 행은 이 검사 **뒤에** 같은 트랜잭션에서 쓰이므로 제외가 필요 없다(구판은
            # 먼저 쓰고 id 로 제외했고, 그래서 계보 키가 같은 홀드아웃 런이 연구 행 자체를
            # 제외해 봉인을 통째로 우회했다 — R3 검수 S1).
            researched = connection.execute(
                "SELECT trial_id FROM trial_records WHERE data_digest = ? AND mode = ? "
                "LIMIT 1",
                (identity, TRIAL_MODE_RESEARCH),
            ).fetchone()
            if researched is not None:
                raise RuntimeError(_researched_message(researched["trial_id"]))
            # 남은 것은 이 정체성의 **결속 안 된** 홀드아웃 행뿐이다(결속된 행이면 위의 데이터
            # 봉인이 이미 걸렸다) — 옛 파일의 고아 행이므로 fail-closed 로 거절한다.
            orphan = connection.execute(
                "SELECT trial_id FROM trial_records WHERE data_digest = ? LIMIT 1",
                (identity,),
            ).fetchone()
            if orphan is not None:
                raise RuntimeError(_orphan_holdout_message(orphan["trial_id"]))
            # 이 정체성의 행은 바로 위에서 전부 걸렀으므로, 같은 id 로 남아 있을 수 있는 것은
            # **다른 시험**뿐이다(같은 id·다른 정체성 = 충돌).
            existing = connection.execute(
                "SELECT trial_id FROM trial_records WHERE trial_id = ?",
                (trial.trial_id,),
            ).fetchone()
            if existing is not None:
                raise RuntimeError("trial id conflict")
            if window is not None:
                observed = self._clock()
                _window_clock(window, trial, requested_at, observed, _last_window_clock(connection))
                if connection.execute("SELECT 1 FROM trial_records t LEFT JOIN physical_trial_windows_v1 w "
                    "USING(trial_id) WHERE w.trial_id IS NULL LIMIT 1").fetchone() or connection.execute(
                    "SELECT 1 FROM holdout_access h LEFT JOIN physical_trial_windows_v1 w USING(trial_id) "
                    "WHERE w.trial_id IS NULL LIMIT 1").fetchone():
                    raise RuntimeError("physical trial history is unattested; legacy windows are unknown")
                if connection.execute("SELECT 1 FROM physical_trial_windows_v1 WHERE window_start<? AND window_end>? LIMIT 1",
                                      (window.end.isoformat(), window.start.isoformat())).fetchone():
                    raise RuntimeError("physical evaluation window was already consumed")
                if growth is not None and growth.look_index != connection.execute("SELECT COUNT(*)+1 FROM holdout_access").fetchone()[0]:
                    raise RuntimeError("global growth look index conflict")
            access = HoldoutAccess(
                campaign_id=campaign_id,
                holdout_id=campaign["final_holdout_id"],
                requested_at=requested_at,
                reason=reason,
                data_identity=identity,
                trial_id=trial.trial_id,
            )
            connection.execute(
                "INSERT INTO holdout_access "
                "(campaign_id, holdout_id, requested_at, reason, data_identity, trial_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    campaign_id,
                    access.holdout_id,
                    _iso(requested_at),
                    reason,
                    identity,
                    trial.trial_id,
                ),
            )
            # 같은 트랜잭션 — 열람과 그 계보 행은 함께 커밋되거나 함께 사라진다.
            _insert_trial(connection, trial)
            if window is not None:
                _insert_window(connection, trial.trial_id, window, observed)
                if growth is not None:
                    receipt = _growth_receipt(growth, trial, access, observed, durable=True)
                    connection.execute("INSERT INTO growth_look_registrations_v1 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (receipt.trial_id, receipt.campaign_id, receipt.candidate_id, receipt.spec_digest,
                         receipt.look_index, window.start.isoformat(), window.end.isoformat(), trial.code_digest,
                         trial.config_digest, trial.data_digest, _iso(requested_at), _iso(observed)))
            connection.execute("COMMIT")
            return access
        except Exception:
            # BEGIN IMMEDIATE 자체가 lock 타임아웃으로 실패했을 수 있다(트랜잭션 없음) —
            # best-effort ROLLBACK으로 원인 예외("database is locked")를 덮지 않는다 (quant S2-4).
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()


def _window_from_row(row):
    return TrialWindow(date.fromisoformat(row["window_start"]), date.fromisoformat(row["window_end"]))


def _last_window_clock(connection):
    value = connection.execute("SELECT MAX(written_at) FROM physical_trial_windows_v1").fetchone()[0]
    return None if value is None else datetime.fromisoformat(value)


def _insert_window(connection, trial_id, window, observed):
    connection.execute("INSERT INTO physical_trial_windows_v1 VALUES (?,?,?,?)",
                       (trial_id, window.start.isoformat(), window.end.isoformat(), _iso(observed)))


def _growth_from_row(row):
    return GrowthLookReceipt(row["trial_id"], row["campaign_id"], row["candidate_id"], row["spec_digest"],
        row["look_index"], _window_from_row(row), row["code_digest"], row["policy_digest"], row["data_identity"],
        datetime.fromisoformat(row["requested_at"]), datetime.fromisoformat(row["written_at"]), True)


def _insert_trial(connection: sqlite3.Connection, trial: TrialRecord) -> None:
    """계보 행 삽입 — 두 쓰기 경로(연구 append · 홀드아웃 원자 열람)가 같은 문장을 쓴다.

    열 이름을 적는다: 마이그레이션으로 ``mode`` 가 뒤에 붙은 파일과 처음부터 있던 파일의 열
    순서가 같다는 가정에 기대지 않기 위함.
    """
    connection.execute(
        "INSERT INTO trial_records "
        "(trial_id, campaign_id, hypothesis, code_digest, data_digest, "
        "config_digest, created_at, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            trial.trial_id,
            trial.campaign_id,
            trial.hypothesis,
            trial.code_digest,
            trial.data_digest,
            trial.config_digest,
            _iso(trial.created_at),
            trial.mode,
        ),
    )


def _access_from_row(row: sqlite3.Row) -> HoldoutAccess:
    return HoldoutAccess(
        campaign_id=row["campaign_id"],
        holdout_id=row["holdout_id"],
        requested_at=datetime.fromisoformat(row["requested_at"]),
        reason=row["reason"],
        data_identity=row["data_identity"],
        # 결속 전에 기록된 옛 행은 NULL 이다 — 빈 문자열로 읽어 "결속 없음"을 그대로 말한다.
        trial_id=row["trial_id"] or "",
    )


def _campaign_from_row(row: sqlite3.Row) -> Campaign:
    return Campaign(
        campaign_id=row["campaign_id"],
        acceptance_spec_digest=row["acceptance_spec_digest"],
        final_holdout_id=row["final_holdout_id"],
        registered_at=datetime.fromisoformat(row["registered_at"]),
    )


def _trial_from_row(row: sqlite3.Row) -> TrialRecord:
    return TrialRecord(
        trial_id=row["trial_id"],
        campaign_id=row["campaign_id"],
        hypothesis=row["hypothesis"],
        code_digest=row["code_digest"],
        data_digest=row["data_digest"],
        config_digest=row["config_digest"],
        created_at=datetime.fromisoformat(row["created_at"]),
        mode=row["mode"],
    )
