"""Durable append-only manage decision journal (M9-a).

Persists one :class:`~auto_trade.position.journal.ManageDecisionRecord` per elected manage decision.
It is the CONTENT SSOT for manage-decision attribution — the elected + suppressed situations, the R
coordinates, and the assembled directive / add-intent parameters live here and nowhere else (the 09
point-in-time event ledger holds only a digest reference back to a row here, never a copy).

A separate lightweight store (not an ``effect_store`` table) is the natural home: the effect store is
LIVE-PAPER execution truth (reservations / approvals / shadow fills), a different domain with a
different retention/replay contract. This store mirrors the ``scenario_store`` durability discipline
instead — a WAL database, ``BEGIN IMMEDIATE`` write transactions, append-only rows, and an idempotent
re-record keyed on ``decision_id``:

  * ``manage_decisions`` — one row per elected decision, ``decision_id`` PRIMARY KEY, the serialized
    record verbatim + its digest + the point-in-time identity columns (``position_id`` /
    ``observed_at``) queryable without deserializing.

Append-only + idempotent (M9-a contract): ``decision_id`` is the invariant logical decision identity
(``Goal §2`` — it folds the frame id + position version + facts, so it is unique per position per
tick and stable across a crash-resume of the SAME tick). Re-recording the SAME decision is a no-op;
re-recording a DIFFERENT payload under the same ``decision_id`` is a crash-replay divergence and
raises :class:`DecisionJournalConflict` (mirrors the event ledger / scenario intent-outbox discipline)
— never a silent overwrite of an already-attributed decision.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import zlib
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path
from typing import Callable, Mapping, MutableMapping, Optional, Tuple

from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    CaptureReceiptIntent,
    install_capture_receipt_schema,
    read_capture_receipt,
    record_capture_receipt,
)

from auto_trade.market_data.source_fields import base_frame_id
from auto_trade.position.journal import (
    DecisionContextSnapshotV1,
    ManageDecisionRecord,
    decision_context_digest,
    decision_record_digest,
    deserialize_decision_context,
    deserialize_decision_record,
    legacy_inclusive_record_digest,
    serialize_decision_record,
    serialize_decision_context,
)


# The learning attribution plane is SUBORDINATE to the manage tick: a durable write here must never
# delay the tick that protects an open position. So the connect timeout is SHORT (the tick's fail-soft
# swallow fires in ~1s under lock contention, not the sqlite default) AND the plane lives on its own
# db file (bootstrap wires ``learning_db``), so it never contends with the effect store's execution
# writes in the first place. 1s is ample for a quick BEGIN IMMEDIATE append when uncontended.
_CONNECT_TIMEOUT_SECONDS = 1.0

# Bounded newest-first scan for the M10 lifecycle-prior restore: manage re-ticks one frozen frame
# roughly every 5s inside a ~30s scan window (~6 rows per frame), so this covers ~10 frames of
# re-ticks. A bound (rather than an unbounded walk) keeps the per-tick read O(1) in journal size.
_PRIOR_SCAN_LIMIT = 64


logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 저장층 컨텍스트 codec — **이 코드는 반드시 ``manage/`` 밖에 있어야 한다.**
# ``manage.evaluations.manage_semantic_code_digest()`` 는 ``manage/*.py`` 전체를 원시 바이트로
# 해시하고, ``learn/semantic_replay.py`` 는 그 digest 가 다르면 저장된 결정의 재생을 통째로
# 거부한다(``semantic_code_digest_mismatch``). 실측(2026-09-03): 이 codec 을
# ``manage/journal.py`` 에 뒀을 때 digest 가 00d43f19→82bb7cb1 로 바뀌어 **기존 618행 전량이
# 재생 불가**가 됐다(quant REFUTE F1 채택). 저장 표현은 판정 의미가 아니므로 그 폐포 밖이
# 옳은 자리이고, 여기 두면 이후 저장포맷 변경이 재생 코퍼스를 다시 전멸시키지 않는다.
# ─────────────────────────────────────────────────────────────────────────────
#: 저장층 압축에서 blob 으로 뽑아낼 최소 크기. 이보다 작은 값은 skeleton 에 그대로 둔다 —
#: 작은 값까지 참조로 바꾸면 blob 행만 늘고 절약이 없다(실측: 41개 항목 중 큰 4개가 페이로드의 95%).
_CONTEXT_BLOB_MIN_BYTES = 4096
#: skeleton 안에서 "이 자리는 내용주소 참조"임을 나타내는 태그. ``manage/evaluations.py`` 의 replay
#: 인코더 태그($dataclass/$mapping/$tuple/...)와 겹치지 않는 **저장 전용** 이름이라, 혹시라도
#: 복원되지 않은 채 replay 디코더에 닿으면 조용히 통과하지 않고 "unsupported" 로 터진다(fail-loud).
_CONTEXT_BLOB_TAG = "$blob"

#: replay 페이로드 문자열을 싣는 컨텍스트 필드 — 큰 반복 값은 전부 이 안에 있다.
_REPLAY_PAYLOAD_FIELDS = (
    "semantic_replay_input_json",
    "semantic_replay_overlay_input_json",
)


def _compact_mapping_text(text: str, blobs: MutableMapping[str, str]) -> str:
    """``{"$mapping": [[k, v], ...]}`` 의 큰 값을 내용주소 참조로 바꾼 문자열."""

    document = json.loads(text)
    mapping = document.get("$mapping") if isinstance(document, dict) else None
    if not isinstance(mapping, list):
        return text
    rewritten = []
    staged: dict[str, str] = {}
    for pair in mapping:
        if not (isinstance(pair, list) and len(pair) == 2):
            # 모르는 모양은 손대지 않는다. 이미 만든 blob 은 **등록하지 않는다** —
            # skeleton 이 참조하지 않는 고아 행이 남는다(safety REFUTE A10/S3 채택).
            return text
        key, value = pair
        blob = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        if len(blob.encode("utf-8")) >= _CONTEXT_BLOB_MIN_BYTES:
            digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
            staged[digest] = blob
            rewritten.append([key, {_CONTEXT_BLOB_TAG: digest}])
        else:
            rewritten.append([key, value])
    blobs.update(staged)
    return json.dumps(
        {"$mapping": rewritten},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _expand_mapping_text(text: str, resolve: Callable[[str], str]) -> str:
    """:func:`_compact_mapping_text` 의 역 — 원문 그대로 복원."""

    document = json.loads(text)
    mapping = document.get("$mapping") if isinstance(document, dict) else None
    if not isinstance(mapping, list):
        return text
    restored = []
    for pair in mapping:
        # 역함수는 정함수와 **같은 가드**를 가져야 한다 — 한쪽만 관대하면 왕복 검증이
        # ``(원문, {})`` 폴백 대신 예외로 터진다(safety REFUTE A3 채택).
        if not (isinstance(pair, list) and len(pair) == 2):
            return text
        key, value = pair
        if isinstance(value, dict) and set(value) == {_CONTEXT_BLOB_TAG}:
            restored.append([key, json.loads(resolve(str(value[_CONTEXT_BLOB_TAG])))])
        else:
            restored.append([key, value])
    return json.dumps(
        {"$mapping": restored},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def compact_serialized_context(encoded: str) -> Tuple[str, Mapping[str, str]]:
    """저장용 skeleton + ``{digest: blob}`` 로 쪼갠다 (저장층 전용 · 의미 무변경).

    왜: 결정마다 그 틱의 시장 원본이 통째로 다시 저장된다 — 실측(2026-09-03) 612행 220.3MB 중
    ``htf_candles`` 112.7MB 가 **고유본 19개**(32.2x 중복)다. 1h/4h 봉은 시간당 한 번 바뀌는데
    5초 틱마다 181KB 를 새로 쓴 결과다. 여기서 같은 내용은 한 번만 남긴다.

    **복원이 바이트 동일하지 않으면 압축을 포기한다**: 왕복 검증에 실패하면 원문과 빈 매핑을
    돌려주므로(호출자는 그대로 저장) 인코딩 드리프트가 원장을 조용히 오염시킬 수 없다.
    digest·재생·귀인 계약은 이 함수 위에서 전혀 바뀌지 않는다(저장 바이트만 바뀐다).
    """

    try:
        payload = json.loads(encoded)
        blobs: MutableMapping[str, str] = {}
        for field in _REPLAY_PAYLOAD_FIELDS:
            text = payload.get(field)
            if isinstance(text, str) and text:
                payload[field] = _compact_mapping_text(text, blobs)
        if not blobs:
            return encoded, {}
        skeleton = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if expand_serialized_context(skeleton, blobs.__getitem__) != encoded:
            return encoded, {}
        return skeleton, dict(blobs)
    except Exception:  # noqa: BLE001
        # 압축은 **선택적 최적화**다 — 어떤 이유로든 실패하면 원문을 그대로 저장한다.
        # 예외를 위로 던지면 저널 쓰기가 실패하고 그 결정은 원장에서 사라진다
        # (``record_bundle`` 실패는 manage tick 에서 fail-soft 로 삼켜진다).
        logger.warning(
            "decision context compaction failed — storing the plain payload", exc_info=True
        )
        return encoded, {}


def expand_serialized_context(skeleton: str, resolve: Callable[[str], str]) -> str:
    """저장 skeleton 을 ``serialize_decision_context`` 원문 그대로 되돌린다."""

    payload = json.loads(skeleton)
    for field in _REPLAY_PAYLOAD_FIELDS:
        text = payload.get(field)
        if isinstance(text, str) and text:
            payload[field] = _expand_mapping_text(text, resolve)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)



class DecisionJournalConflict(RuntimeError):
    """A different record payload was recorded under an already-used ``decision_id``.

    The decision_id is the invariant logical decision identity; a divergent payload for the same id
    means a crash-replay wrote a different decision under the same logical key. The append-only journal
    fails closed rather than overwrite the already-attributed decision.
    """


class DecisionJournalCorruption(RuntimeError):
    """A stored row's recomputed digest disagrees with its persisted ``payload_digest``.

    The append-only journal stamps every row with ``payload_digest`` = digest(record_json). On read,
    the record is re-derived from ``record_json`` and its digest recomputed; a mismatch means the row
    was mutated out of band (an append-only-bypass edit to either column). Reading fails closed rather
    than hand a silently-tampered decision to replay / attribution.
    """


class DecisionContextConflict(DecisionJournalConflict):
    """The one-to-one context for a decision is absent or differs from the committed context."""


class SqliteDecisionJournal:
    """Durable append-only manage decision journal with idempotent, conflict-detecting records."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = _CONNECT_TIMEOUT_SECONDS,
        read_only: bool = False,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._read_only = bool(read_only)
        #: 압축 컬럼 보유 여부(첫 읽기에 1회 probe). 마이그레이션 전 백업본을 read_only 로
        #: 열 수 있으므로 컬럼 존재를 가정하지 않는다.
        self._compaction_columns: Optional[bool] = None
        if self._read_only:
            if not Path(self._path).is_file():
                raise FileNotFoundError(self._path)
        else:
            self._initialize()

    def _connect(self) -> sqlite3.Connection:
        target = self._path
        uri = False
        if self._read_only:
            target = f"file:{Path(self._path).resolve().as_posix()}?mode=ro"
            uri = True
        connection = sqlite3.connect(
            target,
            timeout=self._connect_timeout,
            isolation_level=None,
            uri=uri,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @staticmethod
    def _digest_matches(record: ManageDecisionRecord, stored_digest: str) -> bool:
        """Does ``stored_digest`` identify ``record`` under EITHER durable digest formula?

        Two formulas exist in already-committed data, and the store must recognize both WITHOUT
        rewriting a row (a rewrite is what breaks the 09 ledger's ``record_digest`` links):

        * the current content digest (``available_at`` excluded) — every row from Slice-11 on, and
          every pre-Slice-10 row, whose stored digest was computed over the same key set;
        * the Slice-10-era inclusive digest — rows committed in the window where ``available_at`` was
          folded into the digest.

        Accepting either is version tolerance, not a weaker guard: both are a sha256 over the record's
        full content, so a content edit still fails both.
        """
        if stored_digest == decision_record_digest(record):
            return True
        return stored_digest == legacy_inclusive_record_digest(record)

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ManageDecisionRecord:
        """Deserialize a row and cross-check its integrity against the stored columns.

        Append-only integrity guard, two halves:

        * CONTENT — a mismatch between ``payload_digest`` and the digest recomputed from
          ``record_json`` is out-of-band tampering.
        * AVAILABILITY — ``available_at`` is deliberately outside the digest (see
          :func:`~auto_trade.position.journal._digest_payload`), so its integrity comes from agreeing
          with its own durable column: an edit of either side alone is caught here. A NULL column is a
          LEGACY row (pre-Slice-10, never rewritten) — nothing to cross-check, and the record already
          reports ``available_at_verified=False``.

        Either mismatch raises :class:`DecisionJournalCorruption` rather than returning a row whose
        content no longer matches its committed identity.
        """
        record = deserialize_decision_record(row["record_json"])
        if not SqliteDecisionJournal._digest_matches(record, row["payload_digest"]):
            raise DecisionJournalCorruption(
                f"decision row digest mismatch stored={row['payload_digest']} "
                f"recomputed={decision_record_digest(record)}"
            )
        stored_available_at = row["available_at"]
        if stored_available_at is not None:
            if not record.available_at_verified:
                raise DecisionJournalCorruption(
                    "decision row carries an available_at column but its record_json does not"
                )
            if record.available_at.isoformat() != stored_available_at:
                raise DecisionJournalCorruption(
                    f"decision row available_at mismatch stored={stored_available_at} "
                    f"record={record.available_at.isoformat()}"
                )
        return record

    def _initialize(self) -> None:
        with self._connect() as connection:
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
                CREATE TABLE IF NOT EXISTS manage_decisions (
                    decision_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    available_at TEXT,
                    payload_digest TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    seq INTEGER
                );
                CREATE TABLE IF NOT EXISTS manage_decisions_seq (
                    id INTEGER PRIMARY KEY AUTOINCREMENT
                );
                CREATE TABLE IF NOT EXISTS decision_contexts (
                    decision_id TEXT PRIMARY KEY,
                    schema_version INTEGER NOT NULL,
                    available_at TEXT NOT NULL,
                    context_digest TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    -- 저장 인코딩(NULL/'plain' = 원문 그대로 · 'blob-zlib-v1' = 아래 두 컬럼).
                    -- 새 store 가 마이그레이션 경로에만 의존하지 않도록 여기서도 선언한다
                    -- (safety REFUTE A6 채택 — 한 슬라이스의 두 반쪽이 다른 메커니즘이면
                    -- 스키마 구성 경로가 갈라지는 순간 'no such column' 이 된다).
                    context_encoding TEXT,
                    context_skeleton BLOB,
                    FOREIGN KEY (decision_id) REFERENCES manage_decisions(decision_id)
                );
                -- 저장층 내용주소화(2026-09-03): 결정마다 그 틱의 시장 원본이 통째로 다시
                -- 저장됐다 — 실측 612행 220.3MB 중 ``htf_candles`` 112.7MB 가 고유본 19개
                -- (32.2x 중복). 같은 내용은 여기에 한 번만 두고 컨텍스트는 digest 로 가리킨다.
                -- payload = zlib 압축된 UTF-8 JSON. 원장은 append-only 라(decision_contexts 에
                -- DELETE 경로 0 — grep 실확인) 참조 유실이 설계상 없으므로 GC 가 필요 없다.
                -- 유일한 잔여 창: 백필이 blob INSERT 와 행 UPDATE 사이에서 크래시하면 참조
                -- 없는 blob 이 남는다(무해 — 재시도가 같은 digest 를 재사용한다). 쓰기 경로는
                -- 같은 ``BEGIN IMMEDIATE`` 안이라 원자적이다(safety REFUTE A10 채택).
                CREATE TABLE IF NOT EXISTS decision_context_blobs (
                    blob_digest TEXT PRIMARY KEY,
                    payload BLOB NOT NULL
                );
                -- M10: the per-position reads (``records_for_position`` replay and the per-tick
                -- ``latest_record_for_position`` lifecycle restore) are O(rows) table scans without
                -- it, and the manage tick runs one restore per open position every few seconds.
                -- Pure additive DDL (idempotent, no row rewrite, digests untouched).
                CREATE INDEX IF NOT EXISTS idx_manage_decisions_position_seq
                    ON manage_decisions (position_id, seq);
                -- L2 (2026-08-17): the blob is not queryable — every "what happened today"
                -- read parses EVERY ``record_json`` row in Python (desk liveness count,
                -- desk_data.manage_decision_mix). This expression index makes the KST-day
                -- slice + situation/action tally an index seek instead of a full table scan
                -- plus JSON parse. Same additive DDL contract as the index above: idempotent,
                -- no row rewrite, digests untouched (``record_json`` is read, never modified).
                --
                -- ``iif(json_valid(...))`` is load-bearing: measured on this interpreter
                -- (sqlite 3.49.1), a bare ``json_extract`` over a table containing ONE malformed
                -- blob raises "malformed JSON" — aborting CREATE INDEX and therefore this
                -- journal's construction, so a single tampered row would stop the bot from
                -- booting. Wrapped, such a row indexes as NULL and the read reports it as
                -- unreadable instead of losing the whole tally (the read guard in
                -- ``_row_to_record`` still rejects tampered rows on the record path).
                -- Requires expression indexes (SQLite >= 3.9), JSON1 (>= 3.38), iif() (>= 3.32).
                CREATE INDEX IF NOT EXISTS idx_manage_decisions_kst_day_situation
                    ON manage_decisions (
                        substr(datetime(observed_at,'+9 hours'),1,10),
                        json_extract(iif(json_valid(record_json), record_json, '{}'),'$.situation'),
                        json_extract(iif(json_valid(record_json), record_json, '{}'),'$.action')
                    );
                """
            )
            install_capture_receipt_schema(connection)
            self._migrate_available_at(connection)

    @staticmethod
    def _migrate_available_at(connection: sqlite3.Connection) -> None:
        """Idempotent Slice-10 schema addition: add the ``available_at`` column. NOTHING else.

        Slice-11 correction (S1, reproduced on a copy of the live db): the original migration also
        REWROTE every legacy row — re-serializing it with ``available_at = observed_at`` and
        RECOMPUTING its ``payload_digest``. Two defects followed, both fatal to already-committed
        evidence:

        * **Cross-plane reference breakage.** The 09 event ledger stores an IMMUTABLE
          ``record_digest`` link back to each row. Recomputing the digest invalidated every existing
          link (measured on a copy of the live learning db: 61/61 valid → 0/61) — and bootstrap
          constructs this journal on the SAME db file before the ledger, so the damage would land at
          the next process start.
        * **Corruption laundering.** The rewrite never verified the digest it was replacing, so a row
          already tampered out of band (``pre_valid=False``) came out re-stamped and readable
          (``post_valid=True``), defeating the read guard in :meth:`_row_to_record`.

        Both defects existed only because the digest had to be recomputed. It no longer does:
        ``available_at`` is excluded from the digest payload
        (:func:`~auto_trade.position.journal._digest_payload`), so a legacy row validates exactly as
        stored and needs no rewrite. Its ``available_at`` column stays NULL — the honest "미확인"
        marker (0-A: the true availability of a pre-Slice-10 row is unrecoverable, so it is not
        invented), and its deserialized record reports ``available_at_verified=False``.

        The ALTER is idempotent (column-presence guard) and is a pure DDL append — an interrupted run
        simply re-adds nothing on the next construction.
        """
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(manage_decisions)"
            ).fetchall()
        }
        if "available_at" not in columns:
            connection.execute(
                "ALTER TABLE manage_decisions ADD COLUMN available_at TEXT"
            )
        # 저장 인코딩 표식 + 압축 skeleton. 구 행은 ``context_encoding`` 이 NULL 이고
        # ``context_json`` 에 원문이 그대로 있으므로 그대로 읽힌다(무손상 · 재작성 0).
        context_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(decision_contexts)"
            ).fetchall()
        }
        if "context_encoding" not in context_columns:
            connection.execute(
                "ALTER TABLE decision_contexts ADD COLUMN context_encoding TEXT"
            )
        if "context_skeleton" not in context_columns:
            connection.execute(
                "ALTER TABLE decision_contexts ADD COLUMN context_skeleton BLOB"
            )

    #: 저장 인코딩 표식. NULL/``plain`` = ``context_json`` 에 원문 그대로(구 행). ``blob-zlib-v1``
    #: = ``context_skeleton`` 에 zlib 압축 skeleton, 큰 값은 ``decision_context_blobs`` 참조.
    _CONTEXT_ENCODING_V1 = "blob-zlib-v1"

    def _has_compaction_columns(self, connection: sqlite3.Connection) -> bool:
        """이 store 가 압축 컬럼을 가졌는가.

        ``read_only=True`` 는 ``_initialize()`` 를 건너뛰므로(스키마를 만들지 않는 계약)
        **마이그레이션 전 백업본**을 읽기 전용으로 열면 새 컬럼이 없다 — 그 상태에서 컬럼을
        무조건 SELECT 하면 감사(``replay/decision_audit.py``) 전체가 ``no such column`` 으로
        죽는다(safety REFUTE A7 채택). 구 store 는 정의상 전부 plain 이라 컬럼이 없어도
        원문을 그대로 읽으면 된다.
        """

        if self._compaction_columns is None:
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(decision_contexts)"
                ).fetchall()
            }
            self._compaction_columns = {"context_encoding", "context_skeleton"} <= columns
        return self._compaction_columns

    def _store_context_bytes(
        self, connection: sqlite3.Connection, encoded: str
    ) -> "tuple[str, str, bytes | None]":
        """컨텍스트 원문을 저장 표현으로 바꾸고 blob 을 적재한다.

        ``compact_serialized_context`` 가 왕복 바이트 동일을 스스로 검증하고, 실패하면 원문과
        빈 매핑을 돌려준다 — 그 경우 여기서도 구 방식(plain)으로 저장하므로 인코딩 드리프트가
        원장을 오염시키는 경로가 없다.
        """

        skeleton, blobs = compact_serialized_context(encoded)
        if not blobs:
            return "plain", encoded, None
        for digest, blob in blobs.items():
            connection.execute(
                "INSERT OR IGNORE INTO decision_context_blobs (blob_digest, payload) "
                "VALUES (?, ?)",
                (digest, zlib.compress(blob.encode("utf-8"), 6)),
            )
        return (
            self._CONTEXT_ENCODING_V1,
            "",
            zlib.compress(skeleton.encode("utf-8"), 6),
        )

    def _load_context_text(
        self, connection: sqlite3.Connection, row: sqlite3.Row
    ) -> str:
        """저장 표현을 ``serialize_decision_context`` 원문으로 되돌린다."""

        encoding = row["context_encoding"] if "context_encoding" in row.keys() else None
        if encoding in (None, "plain"):
            return row["context_json"]
        if encoding != self._CONTEXT_ENCODING_V1:
            # 모르는 인코딩을 'plain' 으로 강등하면 ``context_json`` 이 '' 인 행에서 빈 값이
            # 통과한다 — 조용한 폴백 금지(§3-O② · safety REFUTE A8 채택).
            raise DecisionJournalCorruption(
                f"unknown decision context encoding: {encoding!r}"
            )
        try:
            skeleton = zlib.decompress(row["context_skeleton"]).decode("utf-8")
        except Exception as exc:  # noqa: BLE001 — 손상은 손상으로 보이게 한다
            raise DecisionJournalCorruption(
                "decision context skeleton is unreadable"
            ) from exc

        def resolve(digest: str) -> str:
            found = connection.execute(
                "SELECT payload FROM decision_context_blobs WHERE blob_digest = ?",
                (digest,),
            ).fetchone()
            if found is None:
                # 원장은 append-only 라 이 경로는 물리적 손상뿐이다 — 조용히 빈 값을 넣지 않는다.
                raise DecisionJournalCorruption(
                    f"decision context blob missing: {digest}"
                )
            try:
                text = zlib.decompress(found["payload"]).decode("utf-8")
            except Exception as exc:  # noqa: BLE001
                raise DecisionJournalCorruption(
                    f"decision context blob is unreadable: {digest}"
                ) from exc
            # 내용주소는 스스로를 검증한다 — 이름이 곧 내용의 해시이므로 대조가 무료다
            # (quant REFUTE F2 채택: 읽기 경로에 바이트 대조가 하나도 없었다).
            if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
                raise DecisionJournalCorruption(
                    f"decision context blob digest mismatch: {digest}"
                )
            return text

        return expand_serialized_context(skeleton, resolve)

    def compact_stored_contexts(
        self, *, limit: int = 200, after_rowid: int = 0
    ) -> "tuple[int, int, Optional[int]]":
        """구 ``plain`` 행을 **무손실로** 내용주소 표현으로 재인코딩한다 (삭제 0).

        새 인코딩은 새 행에만 적용되므로 이미 쌓인 행(실측 618행 222.5MB)은 그대로 남는다.
        이 메서드가 그 잔량을 회수한다 — 각 행을 원문으로 읽어 압축 표현으로 다시 쓰고,
        **원문 복원이 바이트 동일할 때만** 교체한다(아니면 그 행은 건너뛴다).
        ``context_digest`` 는 원문 위에서 계산된 값이라 손대지 않는다.

        커밋 단위는 **문장 단위**다(``isolation_level=None`` autocommit — 명시 ``BEGIN`` 없음).
        이 store 의 쓰기 락은 보호 경로가 쓰는 락과 같으므로(2026-07-25 실측
        ``database is locked``) 한 트랜잭션으로 전량을 잡지 않는 편이 오히려 안전하다.

        **rowid 로 페이징한다**: 압축 대상이 없는 행(4KB 이상 값이 없어 영구히 ``plain``)이
        앞쪽에 몰리면 고정 ``LIMIT`` 재조회는 같은 행만 다시 보고 ``rewritten==0`` 으로
        멈춘다 — 뒤쪽 압축 가능한 행이 영원히 남는다(safety REFUTE A5 채택).
        **행 단위로 예외를 격리한다**: 파싱 불가한 구 행 하나가 전체 백필을 영구히 막지
        못한다(A4 채택 — 이 파일이 인덱스 생성에서 이미 같은 클래스를 방어한다).

        반환 = ``(재인코딩된 행 수, 남은 plain 행 수, 다음 커서)``. **커서가 ``None`` 이면
        스캔이 끝난 것**이다 — 남은 행 수는 0 이 아닐 수 있다(영구 plain 행). 이 구분이 없으면
        호출자가 "볼 게 없는데 남아 있다"에서 영원히 도는 무한 루프가 된다(자가유발 결함,
        2026-09-03 테스트 hang 으로 실측). 멱등이다.
        """

        if limit <= 0:
            raise ValueError("limit must be positive")
        rewritten = 0
        last_rowid: Optional[int] = None
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT rowid AS row_id, decision_id, context_json FROM decision_contexts "
                "WHERE (context_encoding IS NULL OR context_encoding = 'plain') "
                "AND rowid > ? ORDER BY rowid LIMIT ?",
                (after_rowid, limit),
            ).fetchall()
            for row in rows:
                last_rowid = row["row_id"]
                try:
                    encoding, plain_text, skeleton_bytes = self._store_context_bytes(
                        connection, row["context_json"]
                    )
                    if encoding != self._CONTEXT_ENCODING_V1:
                        continue  # 압축 대상 없음/왕복 검증 실패 — 원문을 그대로 둔다
                    connection.execute(
                        "UPDATE decision_contexts SET context_json = ?, context_encoding = ?, "
                        "context_skeleton = ? WHERE decision_id = ?",
                        (plain_text, encoding, skeleton_bytes, row["decision_id"]),
                    )
                except Exception:  # noqa: BLE001 — 한 행이 백필 전체를 막지 못한다
                    logger.warning(
                        "skipping decision context during compaction: %s",
                        row["decision_id"],
                        exc_info=True,
                    )
                    continue
                rewritten += 1
            remaining = connection.execute(
                "SELECT COUNT(*) FROM decision_contexts "
                "WHERE context_encoding IS NULL OR context_encoding = 'plain'"
            ).fetchone()[0]
        return rewritten, remaining, last_rowid

    def record(
        self,
        record: ManageDecisionRecord,
        *,
        capture_expectation: Optional[CaptureReceiptIntent] = None,
    ) -> bool:
        """Append one decision record (append-only, idempotent on ``decision_id``).

        Returns ``True`` when a NEW row was written, ``False`` when the SAME record was already
        stored (idempotent no-op — a crash-resume of the same tick). Raises
        :class:`DecisionJournalConflict` when a DIFFERENT payload is presented for an existing
        ``decision_id`` (a divergence the append-only journal never overwrites).
        """
        return self.record_bundle(
            record, None, capture_expectation=capture_expectation
        )

    def record_bundle(
        self,
        record: ManageDecisionRecord,
        context: "DecisionContextSnapshotV1 | None",
        *,
        capture_expectation: Optional[CaptureReceiptIntent] = None,
    ) -> bool:
        """Atomically append a parent decision and its optional one-to-one DC1 context.

        A context is never backfilled onto an existing context-less parent: that would falsely make
        a non-atomic historical write look complete.  Same parent+context is an idempotent no-op;
        any different/absent child is an explicit conflict.
        """
        if not record.available_at_verified:
            raise ValueError("cannot record a decision whose available_at is unverified")
        if context is not None:
            if not isinstance(context, DecisionContextSnapshotV1):
                raise ValueError("context must be a DecisionContextSnapshotV1")
            if context.decision_id != record.decision_id:
                raise ValueError("context decision_id differs from its parent")
            if context.evaluated_at != record.observed_at:
                raise ValueError("context evaluated_at differs from parent observed_at")
            if context.available_at < record.available_at:
                raise ValueError("context available_at precedes parent available_at")
            facts = {item.situation: item for item in context.firing_facts}
            required = {record.situation, *record.suppressed_situations}
            if not required.issubset(facts):
                raise ValueError("context does not close the parent elected/suppressed lattice")
            if facts[record.situation].evidence_refs != context.elected_evidence_refs:
                raise ValueError("context elected evidence differs from its parent projection")
        digest = decision_record_digest(record)
        encoded = serialize_decision_record(record)
        context_digest = None if context is None else decision_context_digest(context)
        context_encoded = None if context is None else serialize_decision_context(context)
        expected_components = 2 if capture_expectation is not None else 0
        if capture_expectation is not None:
            if (
                capture_expectation.plane is not CapturePlane.MANAGE_DECISION
                or capture_expectation.source_store != self.capture_source_store
                or capture_expectation.scope_key != record.decision_id
                or capture_expectation.expected != expected_components
                or capture_expectation.expectation_digest != record.decision_id
            ):
                raise ValueError("capture expectation does not bind to this decision bundle")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_digest, available_at FROM manage_decisions "
                "WHERE decision_id = ?",
                (record.decision_id,),
            ).fetchone()
            if existing is not None:
                if not self._digest_matches(record, existing["payload_digest"]):
                    raise DecisionJournalConflict(
                        f"decision_id {record.decision_id} already recorded with a different payload"
                    )
                # ``available_at`` sits outside the digest (Slice-11), so divergence detection reads
                # its own column: identical content presented with a DIFFERENT availability is still a
                # replay divergence, not an idempotent no-op. A NULL column is a legacy row whose
                # availability was never recorded — unknown, so it carries no divergence signal.
                stored_available_at = existing["available_at"]
                if (
                    stored_available_at is not None
                    and stored_available_at != record.available_at.isoformat()
                ):
                    raise DecisionJournalConflict(
                        f"decision_id {record.decision_id} already recorded with a different "
                        f"available_at (stored={stored_available_at} "
                        f"new={record.available_at.isoformat()})"
                    )
                existing_context = connection.execute(
                    "SELECT context_digest, available_at, context_json, context_encoding, "
                    "context_skeleton FROM decision_contexts WHERE decision_id = ?",
                    (record.decision_id,),
                ).fetchone()
                if context is None and existing_context is not None:
                    raise DecisionContextConflict(
                        f"decision_id {record.decision_id} retry omitted its committed context"
                    )
                if context is not None:
                    if existing_context is None:
                        raise DecisionContextConflict(
                            f"decision_id {record.decision_id} was recorded without an atomic context"
                        )
                    same_context = existing_context["context_digest"] == context_digest
                    if not same_context:
                        stored_context = deserialize_decision_context(
                            self._load_context_text(connection, existing_context)
                        )
                        # A later observation of the exact same frozen context cannot move its
                        # earliest availability backwards.  Normalize only the proposed clock to
                        # the committed earlier value; every semantic field must still match.
                        same_context = (
                            context.available_at >= stored_context.available_at
                            and replace(context, available_at=stored_context.available_at)
                            == stored_context
                        )
                    if not same_context:
                        raise DecisionContextConflict(
                            f"decision_id {record.decision_id} has a different context"
                        )
                if capture_expectation is not None:
                    duplicate_components = 1 + (1 if existing_context is not None else 0)
                    record_capture_receipt(
                        connection,
                        self._capture_receipt_for_bundle(
                            capture_expectation,
                            record=record,
                            context_digest=(
                                None
                                if existing_context is None
                                else existing_context["context_digest"]
                            ),
                            written=0,
                            duplicate=duplicate_components,
                            error=expected_components - duplicate_components,
                        ),
                    )
                connection.execute("COMMIT")
                return False
            # Monotonic append ordering: a dedicated AUTOINCREMENT table hands out the seq so
            # ``records`` can return rows in durable append order (a decision_id is a content hash,
            # not ordered). The insert is inside the same transaction, so a rolled-back record burns
            # no seq that a committed row later reuses.
            cursor = connection.execute(
                "INSERT INTO manage_decisions_seq DEFAULT VALUES"
            )
            seq = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO manage_decisions (
                    decision_id, position_id, observed_at, available_at,
                    payload_digest, record_json, seq
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.decision_id,
                    record.position_id,
                    record.observed_at.isoformat(),
                    record.available_at.isoformat(),
                    digest,
                    encoded,
                    seq,
                ),
            )
            if context is not None:
                # 저장 바이트만 바뀐다 — ``context_digest`` 는 원문(serialize_decision_context)
                # 위에서 계산된 값 그대로이고, 읽기 경로가 원문을 복원해 재검증한다.
                encoding, plain_text, skeleton_bytes = self._store_context_bytes(
                    connection, context_encoded
                )
                connection.execute(
                    """
                    INSERT INTO decision_contexts (
                        decision_id, schema_version, available_at, context_digest,
                        context_json, context_encoding, context_skeleton
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.decision_id,
                        context.schema_version,
                        context.available_at.isoformat(),
                        context_digest,
                        plain_text,
                        encoding,
                        skeleton_bytes,
                    ),
                )
            if capture_expectation is not None:
                written_components = 1 + (1 if context is not None else 0)
                record_capture_receipt(
                    connection,
                    self._capture_receipt_for_bundle(
                        capture_expectation,
                        record=record,
                        context_digest=context_digest,
                        written=written_components,
                        duplicate=0,
                        error=expected_components - written_components,
                    ),
                )
            connection.execute("COMMIT")
            return True
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    def capture_receipt(self, attempt_id: str) -> Optional[CaptureReceipt]:
        return read_capture_receipt(self._path, attempt_id)

    def _capture_receipt_for_bundle(
        self,
        expectation: CaptureReceiptIntent,
        *,
        record: ManageDecisionRecord,
        context_digest: Optional[str],
        written: int,
        duplicate: int,
        error: int,
    ) -> CaptureReceipt:
        source_digest = decision_record_digest(record)
        if context_digest is not None:
            source_digest = f"{source_digest}:{context_digest}"
        return CaptureReceipt(
            attempt_id=expectation.attempt_id,
            plane=CapturePlane.MANAGE_DECISION,
            source_store=self.capture_source_store,
            source_key=record.decision_id,
            source_digest=source_digest,
            expectation_digest=expectation.expectation_digest,
            written=written,
            duplicate=duplicate,
            conflict=0,
            error=error,
            committed_at=max(datetime.now(timezone.utc), record.available_at),
            source_available_at=record.available_at,
        )

    def read_context(
        self, decision_id: str, *, as_of: "datetime | None" = None
    ) -> "DecisionContextSnapshotV1 | None":
        """Read and integrity-check the one-to-one context, or ``None`` for a legacy parent."""
        if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
            raise ValueError("as_of must be timezone-aware")
        parent = self.read(decision_id)
        time_clause = ""
        params: list[object] = [decision_id]
        if as_of is not None:
            time_clause = (
                " AND julianday(c.available_at) <= julianday(?)"
                " AND julianday(m.available_at) <= julianday(?)"
            )
            cut = as_of.astimezone(timezone.utc).isoformat()
            params.extend((cut, cut))
        with self._connect() as connection:
            row = connection.execute(
                "SELECT c.schema_version, c.available_at, c.context_digest, c.context_json, "
                + (
                    "c.context_encoding, c.context_skeleton, "
                    if self._has_compaction_columns(connection)
                    else ""
                ) +
                "m.decision_id AS parent_decision_id, m.observed_at AS parent_observed_at, "
                "m.available_at AS parent_available_at "
                "FROM decision_contexts c LEFT JOIN manage_decisions m "
                "ON m.decision_id = c.decision_id WHERE c.decision_id = ?"
                + time_clause,
                tuple(params),
            ).fetchone()
            # 같은 커넥션 안에서 blob 을 해소한다 — 행과 그 blob 은 한 스냅샷에서 읽어야 하고
            # (append-only 라 실질 무해하지만 두 번 여는 이유가 없다), 풀은 스레드당 1개다.
            context_text = (
                None if row is None else self._load_context_text(connection, row)
            )
        if row is None:
            return None
        if row["parent_decision_id"] is None or parent is None:
            raise DecisionJournalCorruption("decision context parent is missing")
        # 저장된 ``context_digest`` 는 **원문 텍스트**의 sha256 이다(``decision_context_digest``).
        # 객체를 재직렬화한 digest 만 대조하면 "복원 텍스트는 다른데 객체는 같은" 차이가
        # 통과한다 — 압축/복원 경로가 생긴 지금 그게 유일한 사각이었다(quant REFUTE F2 채택).
        if hashlib.sha256(context_text.encode("utf-8")).hexdigest() != row["context_digest"]:
            raise DecisionJournalCorruption("decision context bytes differ from their digest")
        context = deserialize_decision_context(context_text)
        if context.schema_version != row["schema_version"]:
            raise DecisionJournalCorruption("decision context schema_version mismatch")
        if context.available_at.isoformat() != row["available_at"]:
            raise DecisionJournalCorruption("decision context available_at mismatch")
        if decision_context_digest(context) != row["context_digest"]:
            raise DecisionJournalCorruption("decision context digest mismatch")
        if context.evaluated_at.isoformat() != row["parent_observed_at"]:
            raise DecisionJournalCorruption("decision context evaluated_at differs from parent")
        if context.available_at < datetime.fromisoformat(row["parent_available_at"]):
            raise DecisionJournalCorruption("decision context available_at precedes parent")
        facts = {item.situation: item for item in context.firing_facts}
        required = {parent.situation, *parent.suppressed_situations}
        if not required.issubset(facts):
            raise DecisionJournalCorruption("decision context does not close its parent lattice")
        if facts[parent.situation].evidence_refs != context.elected_evidence_refs:
            raise DecisionJournalCorruption("decision context elected evidence differs from parent")
        return context

    def read(self, decision_id: str) -> "ManageDecisionRecord | None":
        """Reconstruct a single recorded decision by id (digest cross-checked), or ``None``."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT record_json, payload_digest, available_at FROM manage_decisions "
                "WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row)

    def records(
        self, *, as_of: "datetime | None" = None
    ) -> Tuple[ManageDecisionRecord, ...]:
        """Return every recorded decision in durable append order (oldest first, digest-checked)."""
        if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
            raise ValueError("as_of must be timezone-aware")
        sql = (
            "SELECT record_json, payload_digest, available_at FROM manage_decisions"
        )
        params: tuple[object, ...] = ()
        if as_of is not None:
            sql += " WHERE julianday(available_at) <= julianday(?)"
            params = (as_of.astimezone(timezone.utc).isoformat(),)
        sql += " ORDER BY seq, decision_id"
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return tuple(self._row_to_record(row) for row in rows)

    def suppression_counts(self, reason_prefix: str) -> "dict[str, int]":
        """Count suppressed-decision rows by original action (bounded reporting aggregate).

        Reads ONLY rows whose journaled ``reason`` starts with ``reason_prefix`` (the predicate is
        pushed into SQL — an exact ``substr`` compare, not LIKE, because a prefix like
        ``manual_only_suppressed:`` carries ``_`` LIKE-wildcards), keyed by the typed
        ``suppressed_action``; a legacy row without the typed key falls back to the reason suffix.

        Deliberately NOT the digest-checked record path (``records``/``read`` own decision CONTENT):
        this is a report-time COUNT, and re-verifying every row here would let ONE corrupt unrelated
        row destroy the scorecard of an already-finished replay run. A malformed ``record_json`` blob
        extracts as NULL (the ``iif(json_valid(...))`` guard, same contract as the L2 day index
        above) and is simply not counted.
        """
        if not reason_prefix:
            raise ValueError("reason_prefix must be non-empty")
        sql = (
            "SELECT json_extract(iif(json_valid(record_json), record_json, '{}'),"
            " '$.reason') AS reason,"
            " json_extract(iif(json_valid(record_json), record_json, '{}'),"
            " '$.suppressed_action') AS suppressed_action"
            " FROM manage_decisions"
            " WHERE substr(json_extract(iif(json_valid(record_json), record_json, '{}'),"
            " '$.reason'), 1, ?) = ?"
        )
        counts: dict[str, int] = {}
        with self._connect() as connection:
            rows = connection.execute(sql, (len(reason_prefix), reason_prefix)).fetchall()
        for row in rows:
            action = row["suppressed_action"] or str(row["reason"])[len(reason_prefix):]
            counts[action] = counts.get(action, 0) + 1
        return counts

    def latest_record_for_position(
        self,
        position_id: str,
        *,
        not_after_observed_at: "datetime | None" = None,
        exclude_frame_id: "str | None" = None,
        scan_limit: int = _PRIOR_SCAN_LIMIT,
    ) -> "ManageDecisionRecord | None":
        """The MOST RECENT recorded decision for one position (M10 lifecycle restore), or ``None``.

        Bounded (``ORDER BY seq DESC LIMIT 1`` over the position index), because the manage tick calls
        it once per open position per tick to restore the durable ``prior`` lifecycle state — the
        unbounded ``records_for_position`` replay read would grow with the journal.

        Durable append order (``seq``) is the authority for "most recent", not ``observed_at``: several
        ticks share one frame watermark, so the clock does not order them.

        Two filters, both required by the lifecycle restore (which passes the current frame's identity
        and watermark):

        * ``exclude_frame_id`` — **frame identity**, not the clock, decides what "a previous
          observation" is. Manage re-ticks one frozen frame several times per scan, and those re-ticks
          are the SAME observation being re-processed, not prior evidence. Excluding by frame is also
          the only formulation that survives a FROZEN watermark (a required-field event_time stall —
          the live fapi TLS-stall class — leaves the watermark pinned while new frames keep arriving);
          a watermark-only filter would silently degrade every such frame to ``no_prior``.
        * ``not_after_observed_at`` — a point-in-time GUARD: never adopt a prior whose observation
          instant is in the future of the current frame (an out-of-order publication would otherwise
          seed the reducer with evidence the decision could not have had). Compared with
          ``julianday()`` on BOTH sides, so a stored row written with a non-UTC offset is normalized
          instead of being TEXT-compared (a raw string compare puts ``...T02:30-05:00`` before
          ``...T07:30+00:00`` even though they are the same instant — the codex-reproduced defect).
          Rows are written by :meth:`record` from ``datetime.isoformat()``, so mixed offsets are
          possible in principle and must not be trusted to sort lexicographically.

        Together they also preserve **crash-retry idempotency**: ``decision_id`` folds the frame +
        version + facts + action but NOT the lifecycle payload, so without the frame filter a
        re-record of the SAME tick would restore the prior from its OWN first write and present a
        different payload (a phantom :class:`DecisionJournalConflict`).

        ``scan_limit`` bounds the work: rows are read newest-first for this position and the first one
        from a DIFFERENT frame wins. Manage re-ticks a frame ~6x, so the default covers ~10 frames of
        re-ticks; if every scanned row belongs to the excluded frame the result is ``None`` (an honest
        "no prior found within the bound", never a guess).

        Digest-cross-checked like every other read, so a tampered row fails closed instead of seeding
        the reducer with a forged prior.
        """
        if not_after_observed_at is not None and (
            not_after_observed_at.tzinfo is None
            or not_after_observed_at.utcoffset() is None
        ):
            raise ValueError("not_after_observed_at must be timezone-aware")
        if not isinstance(scan_limit, int) or isinstance(scan_limit, bool) or scan_limit < 1:
            raise ValueError("scan_limit must be a positive int")
        sql = "SELECT record_json, payload_digest, available_at FROM manage_decisions WHERE position_id = ?"
        params: list[object] = [position_id]
        if not_after_observed_at is not None:
            sql += " AND julianday(observed_at) <= julianday(?)"
            params.append(not_after_observed_at.astimezone(timezone.utc).isoformat())
        sql += " ORDER BY seq DESC, decision_id DESC LIMIT ?"
        params.append(scan_limit)
        with self._connect() as connection:
            rows = connection.execute(sql, tuple(params)).fetchall()
        for row in rows:
            record = self._row_to_record(row)
            # SCAN-WINDOW identity (2026-09-05 live decision frame): a quote-anchored re-tick carries
            # ``~live:<ms>`` inside its frame id, so two ticks of ONE scan window differ literally while
            # being the SAME observation window this filter exists to exclude. Compare the base ids.
            if exclude_frame_id is not None and base_frame_id(record.frame_id) == base_frame_id(
                exclude_frame_id
            ):
                continue
            return record
        return None

    def records_for_position(
        self, position_id: str, *, as_of: datetime | None = None
    ) -> Tuple[ManageDecisionRecord, ...]:
        """Return durable decisions known by ``as_of`` in append order.

        ``available_at`` is the physical knowledge clock. Filtering only ``observed_at`` would let
        a later-published/backfilled decision enter an earlier exit-review cut.
        """
        if as_of is not None and (
            as_of.tzinfo is None or as_of.utcoffset() is None
        ):
            raise ValueError("as_of must be timezone-aware")
        sql = (
            "SELECT record_json, payload_digest, available_at FROM manage_decisions "
            "WHERE position_id = ?"
        )
        params: list[object] = [position_id]
        if as_of is not None:
            sql += " AND julianday(available_at) <= julianday(?)"
            params.append(as_of.astimezone(timezone.utc).isoformat())
        sql += " ORDER BY seq, decision_id"
        with self._connect() as connection:
            rows = connection.execute(sql, tuple(params)).fetchall()
        return tuple(self._row_to_record(row) for row in rows)


__all__ = [
    "DecisionContextConflict",
    "DecisionJournalConflict",
    "DecisionJournalCorruption",
    "SqliteDecisionJournal",
]
