"""engine/execute/execution/maker_order_registry.py — IMP-223B Slice 2.

maker(post-only) 진입 working-order 의 **영속 registry + duplicate blocking** 토대.

배경(GPT-Pro xhigh 아키텍처): maker GTX 주문은 미체결 시 거래소에 resting 되며 봇이
추적하지 않으면 orphan/duplicate(IMP-287/292) 가 된다. ∴ submit **전** 메타데이터를
별도 SSOT 에 먼저 적재하고, 동일 symbol 의 미해소 working order 가 있으면 신규 진입을 차단한다.

⚠️ 본 슬라이스 범위:
- registry 자료구조 + 영속화(JSON) + CRUD + has_blocking_entry(symbol).
- executor 의 진입 게이트에 "working maker order = 차단" 훅 연결(entry lock 내부).
- **라이브 주문 제출/취소/monitor 스레드/체결 finalize 는 범위 밖(Slice 3·4·5).**
  submit 경로가 없으므로 현재 registry 는 비어 있어 훅은 사실상 no-op(기존 동작 불변).

상태(status) — 내부 라이프사이클:
- 차단(blocking) = 아직 해소 안 된 working/ambiguous 상태(신규 진입 막아야 함).
- 종결(terminal) = 더는 차단하지 않음.
- ⚠️ CANCEL_UNKNOWN(취소 실패·상태불명) 은 **차단 유지**(guard: cancel 실패가 fillable
  주문을 남기거나 중복 진입을 허용하면 안 됨). 종결로 오판 금지.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
from dataclasses import asdict, dataclass, field, fields
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from trade.infra.common.time_utils import iso_now_kst, now_kst

try:  # cross-process RMW lock(POSIX). 미가용(예: 일부 OS) 시 process-local lock 만.
    import fcntl
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover
    _HAS_FCNTL = False

logger = logging.getLogger("crypto.engine.execute.execution.maker_order_registry")

DecimalLike = Union[Decimal, str, int, float, None]


# ── Decimal 정합 helper (Slice4 선결 #4) ──────────────────────────────────

def to_decimal(value: DecimalLike, *, default: str = "0") -> Decimal:
    """DecimalLike → Decimal. float 는 str 경유(부동소수 artifact 차단). 실패 시 default."""
    if value is None:
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


# ── 예외 (Slice4 선결 #1/#3) ──────────────────────────────────────────────

class MakerRegistryError(RuntimeError):
    """registry 사용 불능(unhealthy/corrupt). maker 진입은 fail-closed 처리되어야 함."""

    def __init__(self, message: str, reason: str = "registry_error") -> None:
        super().__init__(message)
        self.reason = reason


class MakerRegistryCorruptError(MakerRegistryError):
    """registry JSON 파손 — quarantine + unhealthy marker 후 raise."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="corrupt_json")


# ── 상태 상수 ────────────────────────────────────────────────────────────
STATUS_SUBMITTING = "SUBMITTING"          # registry 적재됨, 거래소 응답 전
STATUS_WORKING = "WORKING"                # resting NEW
STATUS_PARTIALLY_FILLED = "PARTIALLY_FILLED"
STATUS_FILLED = "FILLED"                  # 종결
STATUS_CANCEL_REQUESTED = "CANCEL_REQUESTED"
STATUS_CANCELED = "CANCELED"              # 종결(Binance 철자)
STATUS_EXPIRED = "EXPIRED"                # 종결
STATUS_REJECTED = "REJECTED"              # 종결
STATUS_CANCEL_UNKNOWN = "CANCEL_UNKNOWN"  # 취소 실패/상태불명 — 차단 유지

# 차단 집합: 미해소 working/ambiguous. 신규 진입을 막는다.
BLOCKING_STATUSES = frozenset({
    STATUS_SUBMITTING,
    STATUS_WORKING,
    STATUS_PARTIALLY_FILLED,
    STATUS_CANCEL_REQUESTED,
    STATUS_CANCEL_UNKNOWN,
})
# 종결 집합: 더는 차단하지 않음(registry 에서 prune 가능).
TERMINAL_STATUSES = frozenset({
    STATUS_FILLED,
    STATUS_CANCELED,
    STATUS_EXPIRED,
    STATUS_REJECTED,
})


# Binance USDⓈ-M 선물 심볼 형식: base(영숫자≥2) + quote-asset(USDT/USDC/BUSD).
# (Codex S1: [A-Z0-9]{4,} 만으로는 "TRUE"/"1234" 같은 비-심볼이 통과 → quote suffix 강제.
#  universe 정적목록 대신 형식 검증 — extended/custom tier 도 수용, 결합도↓.)
_SYMBOL_RE = re.compile(r"[A-Z0-9]{2,}(?:USDT|USDC|BUSD)")


def _normalize_symbol(sym: Any) -> str:
    if sym is None:
        return ""
    try:
        return str(sym).strip().upper()
    except Exception:  # noqa: BLE001
        return ""


def _validate_record_integrity(coid: Any, record: "MakerOrderRecord") -> Optional[str]:
    """load 된 record 의 identity/integrity 검증. 위반 시 사유 문자열, 정상이면 None.

    ⚠️ Codex S1: symbol=null/빈값 같은 위반은 생성자 예외 없이 통과하지만 has_blocking_entry 의
    symbol 매칭을 깨 false-open 을 만든다 → load 단계에서 fail-closed(quarantine)로 차단.
    (status 는 미인식이어도 허용 — '불명이지만 실재 가능' 으로 보고 차단 유지하는 게 안전.)
    """
    if not isinstance(coid, str) or not coid:
        return "empty/non-str key"
    if not isinstance(record.client_order_id, str) or record.client_order_id != coid:
        return f"client_order_id mismatch/non-str ({record.client_order_id!r} != {coid!r})"
    # Codex S1(3차): symbol 은 반드시 str(비-str JSON 값이 str() 로 강제변환돼 매칭을 깨는 fail-open
    # 차단) + Binance 형식([A-Z0-9] 대문자, 길이≥4). non-str(123/true) → 거부.
    if not isinstance(record.symbol, str):
        return f"non-str symbol: {record.symbol!r}"
    _sym = record.symbol.strip().upper()
    if not _SYMBOL_RE.fullmatch(_sym):
        return f"invalid symbol format: {record.symbol!r}"
    if not isinstance(record.side, str) or record.side.strip().upper() not in ("BUY", "SELL"):
        return f"invalid side: {record.side!r}"
    if not isinstance(record.status, str) or not record.status:
        return "empty/non-str status"
    if not (isinstance(record.price, Decimal) and record.price > 0):
        return f"non-positive price: {record.price!r}"
    if not (isinstance(record.orig_qty, Decimal) and record.orig_qty > 0):
        return f"non-positive orig_qty: {record.orig_qty!r}"
    if not (isinstance(record.executed_qty, Decimal) and record.executed_qty >= 0):
        return f"negative executed_qty: {record.executed_qty!r}"
    # type(x) is int: bool 은 int subclass 라 isinstance 통과 → 명시 배제.
    if record.leverage is not None and type(record.leverage) is not int:
        return f"non-int leverage: {record.leverage!r}"
    if record.ttl_deadline_ms is not None and type(record.ttl_deadline_ms) is not int:
        return f"non-int ttl_deadline_ms: {record.ttl_deadline_ms!r}"
    # IMP-284 ③-C Slice1: finalize 메타 검증(garbage 영속 차단).
    if record.intent is not None and not isinstance(record.intent, str):
        return f"non-str intent: {record.intent!r}"
    # applied_executed_qty 는 항상 존재(default 0) — Decimal & >=0 필수(멱등 finalize 기준).
    if not (isinstance(record.applied_executed_qty, Decimal) and record.applied_executed_qty >= 0):
        return f"non-positive applied_executed_qty: {record.applied_executed_qty!r}"
    if record.parent_position_qty_before is not None and not (
        isinstance(record.parent_position_qty_before, Decimal)
        and record.parent_position_qty_before >= 0
    ):
        return f"invalid parent_position_qty_before: {record.parent_position_qty_before!r}"
    if record.parent_entry_before is not None and not (
        isinstance(record.parent_entry_before, Decimal) and record.parent_entry_before > 0
    ):
        return f"invalid parent_entry_before: {record.parent_entry_before!r}"
    if record.parent_trade_log_id is not None and not isinstance(record.parent_trade_log_id, str):
        return f"non-str parent_trade_log_id: {record.parent_trade_log_id!r}"
    if record.finalized_at is not None and not isinstance(record.finalized_at, str):
        return f"non-str finalized_at: {record.finalized_at!r}"
    if record.cancel_reason is not None and not isinstance(record.cancel_reason, str):
        return f"non-str cancel_reason: {record.cancel_reason!r}"
    return None


# Slice4 선결 #4: registry lifecycle 숫자 canonical type = Decimal, JSON = string.
# IMP-284 ③-C Slice1: parent snapshot / applied qty 도 Decimal canonical(멱등 finalize 기준).
_DECIMAL_FIELDS = (
    "price", "orig_qty", "executed_qty",
    "stop_loss", "take_profit_1", "take_profit_2",
    "best_bid_at_signal", "best_ask_at_signal",
    "parent_position_qty_before", "parent_entry_before", "applied_executed_qty",
    "structural_sl",
)

# IMP-284 ③-C Slice1: working maker 주문의 의도 분류(lifecycle finalize 분기용).
INTENT_MAKER_ENTRY = "maker_entry"    # IMP-223B 단발 maker 초기진입(신규 포지션 생성)
INTENT_LADDER_LEG2 = "ladder_leg2"    # IMP-284 분할진입 2차(기존 leg1 포지션에 병합)
_KNOWN_INTENTS = frozenset({INTENT_MAKER_ENTRY, INTENT_LADDER_LEG2})


@dataclass
class MakerOrderRecord:
    """working maker 주문 1건. submit 전 메타데이터까지 적재(체결 시 포지션 복원용).

    숫자(가격/수량) 필드는 canonical=Decimal(부동소수 artifact 차단). JSON 영속은 string.
    """
    client_order_id: str
    symbol: str
    side: str                       # "BUY" / "SELL"
    status: str
    price: Decimal                  # maker limit 가
    orig_qty: Decimal
    executed_qty: Decimal = Decimal("0")
    order_id: Optional[int] = None  # 거래소 orderId(응답 후 채움; 보조 조회키)
    # ── 체결 시 포지션 생성에 필요한 메타데이터(GPT-Pro: submit 전 저장) ──
    stop_loss: Optional[Decimal] = None
    take_profit_1: Optional[Decimal] = None
    take_profit_2: Optional[Decimal] = None
    leverage: Optional[int] = None
    signal_engine: Optional[str] = None
    trade_style: Optional[str] = None
    decision_id: Optional[str] = None
    # ── counterfactual 측정용 신호시점 호가(223C 배선; 선택) ──
    best_bid_at_signal: Optional[Decimal] = None
    best_ask_at_signal: Optional[Decimal] = None
    # ── TTL/타임스탬프 ──
    ttl_deadline_ms: Optional[int] = None
    created_at: str = ""
    updated_at: str = ""
    # ── IMP-284 ③-C Slice1: lifecycle finalize 메타(멱등성·의도분류) ──
    # intent: 이 working 주문이 신규 진입(maker_entry)인지 기존 포지션 병합(ladder_leg2)인지.
    #   finalize 경로 분기에 사용. None=legacy(미분류 — 기존 maker shadow record 흡수).
    intent: Optional[str] = None
    # parent_*: ladder_leg2 reserve 시점의 leg1 포지션 스냅샷(병합 멱등성 기준).
    #   finalize 시 "현재 포지션 qty 가 parent_position_qty_before + applied_executed_qty 와
    #   일치하는가"로 crash 후 double-apply 를 판별. ladder 전용(maker_entry 는 None).
    parent_trade_log_id: Optional[str] = None
    parent_position_qty_before: Optional[Decimal] = None
    parent_entry_before: Optional[Decimal] = None
    # applied_executed_qty: 이미 포지션에 병합 완료한 체결 누계(멱등 finalize SSOT).
    #   finalize 는 delta=(executed_qty − applied_executed_qty)만 병합 후 이 값을 executed_qty 로
    #   끌어올린다. 재실행/crash-resume 시 delta=0 이면 no-op(이중 편입 차단). default 0.
    applied_executed_qty: Decimal = Decimal("0")
    # finalized_at: 종결(FILLED 전량 병합 / 취소) 처리 완료 시각. None=미종결.
    finalized_at: Optional[str] = None
    # cancel_reason: 취소 트리거 사유(ttl / parent_flat / sl_hit / tp1 / kill_switch / ...).
    cancel_reason: Optional[str] = None
    # ── §8 SetupValidityGate(Path B leg2 resting 셋업 재판정) 입력 (ladder_leg2 전용) ──
    #   scenario_type: invalidated_by_scenario 의 archetype 라벨(cohort 귀속; 빈값=라벨만 생략, 판정 무영향).
    #   structural_sl: 구조 무효화선(=signal.structural_invalidation / ZoneScenario.structural_sl) — leg2
    #     resting 이 이 선을 종가이탈하면 셋업 무효 → 취소. rec.stop_loss(보호 stop)와 별개 가능해 명시 carry.
    scenario_type: Optional[str] = None
    structural_sl: Optional[Decimal] = None

    def __post_init__(self) -> None:
        # 입력이 float/str/int 든 Decimal 로 정규화(legacy float JSON 흡수 포함).
        for fname in _DECIMAL_FIELDS:
            v = getattr(self, fname)
            if v is not None:
                setattr(self, fname, to_decimal(v))

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def is_blocking(self) -> bool:
        # Codex S2 fail-closed: 종결 4개가 아니면 차단(미인식/미매핑 status 도 차단).
        # maker 추적 주문 guard 목적상 "확실히 종결" 외에는 중복 진입을 막는 것이 안전.
        # BLOCKING_STATUSES 는 문서/테스트용 명시 집합(이 집합 ⊂ '비종결').
        return self.status not in TERMINAL_STATUSES


_RECORD_FIELDS = frozenset(f.name for f in fields(MakerOrderRecord))


# ── 결과/상태 dataclass (Slice4 선결 #1/#2/#5) ─────────────────────────────

@dataclass(frozen=True)
class RegistryHealth:
    healthy: bool
    reason: str = "ok"               # ok | corrupt_json | os_error | unhealthy_marker
    corrupt_backup_path: Optional[str] = None
    message: str = ""


@dataclass(frozen=True)
class ReserveResult:
    reserved: bool
    reason: str                      # reserved | blocking_order_exists | registry_unhealthy
    record: Optional[MakerOrderRecord] = None
    blocking_client_order_id: Optional[str] = None
    health: Optional[RegistryHealth] = None


@dataclass(frozen=True)
class RegistryStatusMapping:
    mapped_status: Optional[str]
    should_update: bool
    terminal: bool
    blocking: bool
    reason: str


@dataclass(frozen=True)
class QtyDelta:
    orig_qty: Decimal
    executed_qty: Decimal
    residual_qty: Decimal
    residual_is_dust: bool
    filled_is_manageable: bool


# Slice4 선결 #5: Binance raw status → 내부 registry status 매핑.
_RAW_TO_REGISTRY: Dict[str, str] = {
    "NEW": STATUS_WORKING,
    "PENDING_NEW": STATUS_WORKING,
    "PARTIALLY_FILLED": STATUS_PARTIALLY_FILLED,
    "FILLED": STATUS_FILLED,
    "CANCELED": STATUS_CANCELED,
    "EXPIRED": STATUS_EXPIRED,
    "EXPIRED_IN_MATCH": STATUS_EXPIRED,
    "REJECTED": STATUS_REJECTED,
}


def map_order_query_to_registry_status(
    query: Any, *, prior_status: Optional[str] = None
) -> RegistryStatusMapping:
    """OrderQueryResult(또는 ok/status/error_type 보유 객체) → 내부 status 매핑.

    ⚠️ 조회 에러(ok=False)·미매핑 status 는 **절대 terminal 전환 금지** — prior 유지 + blocking.
    """
    if not getattr(query, "ok", False):
        return RegistryStatusMapping(
            mapped_status=prior_status, should_update=False, terminal=False,
            blocking=True, reason=f"query_not_ok:{getattr(query, 'error_type', None)}",
        )
    raw = getattr(query, "status", None)
    mapped = _RAW_TO_REGISTRY.get(raw) if raw is not None else None
    if mapped is None:
        return RegistryStatusMapping(
            mapped_status=prior_status, should_update=False, terminal=False,
            blocking=True, reason=f"unmapped_status:{raw}",
        )
    return RegistryStatusMapping(
        mapped_status=mapped, should_update=True,
        terminal=(mapped in TERMINAL_STATUSES),
        blocking=(mapped not in TERMINAL_STATUSES),
        reason="ok",
    )


def compute_qty_delta(
    *,
    orig_qty: DecimalLike,
    executed_qty: DecimalLike,
    price: DecimalLike,
    step_size: DecimalLike,
    min_qty: DecimalLike,
    min_notional: DecimalLike,
) -> QtyDelta:
    """partial-fill residual + dust/manageable 판정(전부 Decimal). float artifact 없음."""
    oq = to_decimal(orig_qty)
    eq = to_decimal(executed_qty)
    px = to_decimal(price)
    step = to_decimal(step_size)
    mq = to_decimal(min_qty)
    mn = to_decimal(min_notional)
    residual = oq - eq
    if residual < 0:
        residual = Decimal("0")                       # 미세 초과체결 → residual 0
    floor_qty = max(step, mq) if (step > 0 or mq > 0) else Decimal("0")
    residual_is_dust = residual > 0 and (floor_qty > 0) and residual < floor_qty
    filled_ok_qty = eq >= floor_qty if floor_qty > 0 else eq > 0
    filled_ok_notional = True if (mn <= 0 or px <= 0) else (eq * px >= mn)
    return QtyDelta(
        orig_qty=oq, executed_qty=eq, residual_qty=residual,
        residual_is_dust=residual_is_dust,
        filled_is_manageable=bool(filled_ok_qty and filled_ok_notional),
    )


class MakerWorkingOrderRegistry:
    """client_order_id 키 JSON 영속 registry. 스레드 안전(내부 RLock).

    PositionStateStore 패턴 답습(load/save/upsert/remove). 파일은 작아 mutation 마다 저장.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._marker_path = Path(str(self._path) + ".unhealthy")
        self._lock_path = Path(str(self._path) + ".lock")
        self._lock = threading.RLock()

    # ── cross-process RMW 락 (Slice4 선결 #2) ──────────────────────────
    @contextlib.contextmanager
    def _file_lock(self):
        """fcntl.flock 기반 파일락(read-modify-write 임계영역). 미가용 시 no-op(process-local만)."""
        if not _HAS_FCNTL:
            yield
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self._lock_path, "w")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fh, fcntl.LOCK_UN)
            finally:
                fh.close()

    # ── health (Slice4 선결 #1) ─────────────────────────────────────────
    def _quarantine_corrupt(self) -> Optional[str]:
        """파손 파일을 .corrupt-<ts> 로 격리 + .unhealthy marker 생성. 백업 경로 반환."""
        backup = None
        try:
            ts = now_kst().strftime("%Y%m%d_%H%M%S")
            backup_path = Path(str(self._path) + f".corrupt-{ts}")
            if self._path.exists():
                os.replace(self._path, backup_path)
                backup = str(backup_path)
        except OSError as exc:
            logger.error("[maker_registry] quarantine fail: %s", exc)
        try:
            self._marker_path.write_text(
                f"corrupt at {iso_now_kst()} backup={backup}\n", encoding="utf-8"
            )
        except OSError as exc:
            logger.error("[maker_registry] marker write fail: %s", exc)
        logger.error(
            "[maker_registry] CORRUPT registry quarantined → %s; maker entries fail-closed "
            "until manual clear of %s", backup, self._marker_path,
        )
        return backup

    def health(self) -> RegistryHealth:
        """registry 건강 상태. marker/JSON파손/record 스키마위반 → unhealthy(maker 진입 fail-closed).

        authoritative: JSON 파싱뿐 아니라 record 전체 생성까지 시도(_load_locked) → schema-invalid
        record(필수 결손 등)도 검출(Codex S1). corrupt 검출 시 _load_locked 가 quarantine+marker.
        """
        with self._lock:
            if self._marker_path.exists():
                return RegistryHealth(False, "unhealthy_marker", message=str(self._marker_path))
            if not self._path.exists():
                return RegistryHealth(True, "ok")
            try:
                self._load_locked()   # 전체 record 생성 시도(파손/스키마위반 → raise + quarantine)
            except MakerRegistryCorruptError as exc:
                return RegistryHealth(False, "corrupt_json", message=str(exc))
            except MakerRegistryError as exc:
                return RegistryHealth(False, exc.reason, message=str(exc))
            except OSError as exc:
                return RegistryHealth(False, "os_error", message=str(exc))
            return RegistryHealth(True, "ok")

    def is_healthy(self) -> bool:
        return self.health().healthy

    # ── 영속화 ────────────────────────────────────────────────────────
    def _load_locked(self) -> Dict[str, MakerOrderRecord]:
        """디스크 → records. 파손(JSONDecodeError) → 격리 + marker + MakerRegistryCorruptError."""
        if self._marker_path.exists():
            raise MakerRegistryError(
                f"registry unhealthy (marker present): {self._marker_path}", reason="unhealthy_marker"
            )
        if not self._path.exists():
            return {}
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as exc:
            self._quarantine_corrupt()
            raise MakerRegistryCorruptError(f"registry corrupt: {exc}") from exc
        except OSError as exc:
            raise MakerRegistryError(f"registry read error: {exc}", reason="os_error") from exc
        records = payload.get("orders", {})
        # Codex S2: orders 컨테이너 타입 위반(list/null 등)도 fail-closed.
        if not isinstance(records, dict):
            self._quarantine_corrupt()
            raise MakerRegistryCorruptError(f"registry 'orders' not an object: {type(records).__name__}")
        out: Dict[str, MakerOrderRecord] = {}
        for coid, rec in records.items():
            # Codex S1: 개별 record 파손(non-dict / 생성자 실패 / identity·integrity 위반)을 조용히
            # skip 하면 — 실제 working order 가 사라져 has_blocking_entry false-open(중복/orphan).
            # → registry 내용 신뢰 불가로 보고 **전체 fail-closed**(quarantine + marker + raise).
            if not isinstance(rec, dict):
                self._quarantine_corrupt()
                raise MakerRegistryCorruptError(f"registry record not a dict: {coid}")
            # 미래 스키마 추가 필드에 견고하도록 알려진 필드만 통과(legacy float→Decimal 흡수는 __post_init__)
            filtered = {k: v for k, v in rec.items() if k in _RECORD_FIELDS}
            try:
                record = MakerOrderRecord(**filtered)
            except (TypeError, ValueError, InvalidOperation) as exc:
                self._quarantine_corrupt()
                raise MakerRegistryCorruptError(
                    f"registry record schema-invalid ({coid}): {exc}"
                ) from exc
            err = _validate_record_integrity(coid, record)
            if err is not None:
                self._quarantine_corrupt()
                raise MakerRegistryCorruptError(f"registry record invalid ({coid}): {err}")
            out[coid] = record
        return out

    def _save_locked(self, records: Dict[str, MakerOrderRecord]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "orders": {coid: asdict(rec) for coid, rec in sorted(records.items())}
        }
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        # default=str: Decimal → "0.01" 문자열 영속(선결 #4). load 시 __post_init__ 가 Decimal 복원.
        tmp.write_text(json.dumps(payload, sort_keys=True, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)  # 원자적 교체(부분 쓰기 방지)

    # ── 읽기 ──────────────────────────────────────────────────────────
    def load(self) -> Dict[str, MakerOrderRecord]:
        with self._lock:
            return self._load_locked()

    def get(self, client_order_id: str) -> Optional[MakerOrderRecord]:
        with self._lock:
            return self._load_locked().get(client_order_id)

    def working_orders_for(self, symbol: str) -> List[MakerOrderRecord]:
        target = _normalize_symbol(symbol)
        with self._lock:
            return [
                r for r in self._load_locked().values()
                if _normalize_symbol(r.symbol) == target and r.is_blocking
            ]

    def has_blocking_entry(self, symbol: str, *, fail_closed: bool = True) -> bool:
        """동일 symbol 의 미해소(working/ambiguous) maker 주문 존재 여부.

        종결(FILLED/CANCELED/EXPIRED/REJECTED)은 차단 안 함. CANCEL_UNKNOWN/미인식은 차단.
        ⚠️ Slice4 선결 #1: registry unhealthy/corrupt → fail_closed(기본 True)면 **차단**(True)
        반환(working order 가 거래소에 남아있을 수 있어 중복/orphan 방지). taker-only(maker OFF)
        운용은 이 경로를 타지 않으므로 영향 없음.
        """
        target = _normalize_symbol(symbol)
        if not target:
            return False
        with self._lock:
            try:
                records = self._load_locked()
            except MakerRegistryError:
                return fail_closed   # 불명 → 보수적 차단
            for r in records.values():
                if _normalize_symbol(r.symbol) == target and r.is_blocking:
                    return True
        return False

    # ── atomic check-and-reserve (Slice4 선결 #2) ──────────────────────
    def check_and_reserve(self, record: MakerOrderRecord) -> ReserveResult:
        """단일 임계영역에서 (blocking 검사 → 없으면 SUBMITTING 적재). TOCTOU 차단.

        ⚠️ executor 는 여전히 _entry_lock_for(symbol) 안에서 reserve→new_order→update 전체를
        감싼다(process-local). 본 메서드는 file lock(cross-process)+RLock 으로 RMW 를 원자화.
        record.status 는 반드시 SUBMITTING. unhealthy → reserved=False(registry_unhealthy).
        """
        if record.status != STATUS_SUBMITTING:
            raise ValueError(f"check_and_reserve requires status=SUBMITTING, got {record.status}")
        # 쓰기 직전 integrity 검증(garbage 영속 방지 — load-time fail-closed 의 defense-in-depth).
        _err = _validate_record_integrity(record.client_order_id, record)
        if _err is not None:
            raise ValueError(f"check_and_reserve invalid record: {_err}")
        target = _normalize_symbol(record.symbol)
        with self._lock, self._file_lock():
            h = self.health()
            if not h.healthy:
                return ReserveResult(False, "registry_unhealthy", health=h)
            records = self._load_locked()
            # Codex S2: 동일 client_order_id overwrite 금지(retry/id 버그 시 기존 record 유실 방지).
            if record.client_order_id in records:
                return ReserveResult(
                    False, "duplicate_client_order_id",
                    blocking_client_order_id=record.client_order_id,
                )
            for coid, r in records.items():
                if _normalize_symbol(r.symbol) == target and r.is_blocking:
                    return ReserveResult(False, "blocking_order_exists", blocking_client_order_id=coid)
            now = iso_now_kst()
            record.created_at = record.created_at or now
            record.updated_at = now
            records[record.client_order_id] = record
            self._save_locked(records)
            return ReserveResult(True, "reserved", record=record)

    # ── 쓰기 (Codex S2: 모든 RMW 를 file lock 으로 감싸 cross-process 안전) ──
    # ⚠️ _file_lock 은 중첩 금지(같은 프로세스 2개 fd flock = 자기 deadlock). 아래 메서드는
    #    서로를 호출하지 않으며 check_and_reserve 도 자체 save 만 하므로 단일 진입만 한다.
    def add(self, record: MakerOrderRecord) -> None:
        with self._lock, self._file_lock():
            records = self._load_locked()
            now = iso_now_kst()
            record.created_at = record.created_at or now
            record.updated_at = now
            records[record.client_order_id] = record
            self._save_locked(records)

    def update(self, client_order_id: str, **changes: Any) -> Optional[MakerOrderRecord]:
        """기존 record 의 일부 필드 갱신(없으면 None). status/executed_qty/order_id 등."""
        with self._lock, self._file_lock():
            records = self._load_locked()
            rec = records.get(client_order_id)
            if rec is None:
                return None
            for key, val in changes.items():
                if key in _RECORD_FIELDS and key not in ("client_order_id", "created_at"):
                    # 숫자 필드는 Decimal canonical 유지(선결 #4) — None 은 그대로.
                    if key in _DECIMAL_FIELDS and val is not None:
                        val = to_decimal(val)
                    setattr(rec, key, val)
            rec.updated_at = iso_now_kst()
            records[client_order_id] = rec
            self._save_locked(records)
            return rec

    def remove(self, client_order_id: str) -> None:
        with self._lock, self._file_lock():
            records = self._load_locked()
            if client_order_id in records:
                records.pop(client_order_id, None)
                self._save_locked(records)

    def prune_terminal(self, *, require_finalized: bool = False) -> int:
        """종결 상태 record 제거(working/ambiguous 는 유지). 제거 개수 반환.

        require_finalized=True 면 finalized_at 이 설정된 terminal 만 제거(IMP-284 ③-C lifecycle:
        attribution 완료 전 terminal record 삭제 차단 — Codex S2). False(기본)는 모든 terminal 제거.
        """
        with self._lock, self._file_lock():
            records = self._load_locked()
            to_drop = [
                coid for coid, r in records.items()
                if r.is_terminal and (not require_finalized or r.finalized_at is not None)
            ]
            for coid in to_drop:
                records.pop(coid, None)
            if to_drop:
                self._save_locked(records)
            return len(to_drop)


# ── 모듈 싱글톤(executor/monitor 공유) ──────────────────────────────────
_REGISTRY_SINGLETON: Optional[MakerWorkingOrderRegistry] = None
_SINGLETON_LOCK = threading.Lock()


def _default_registry_path() -> Path:
    return Path(
        os.getenv("CRYPTO_MAKER_ORDER_REGISTRY_PATH", "data/state/maker_entry_orders.json")
    )


def get_maker_working_order_registry() -> MakerWorkingOrderRegistry:
    """프로세스 공유 registry 싱글톤(_ENTRY_LOCKS 와 동일한 모듈 싱글톤 패턴)."""
    global _REGISTRY_SINGLETON
    with _SINGLETON_LOCK:
        if _REGISTRY_SINGLETON is None:
            _REGISTRY_SINGLETON = MakerWorkingOrderRegistry(_default_registry_path())
        return _REGISTRY_SINGLETON


def reset_maker_working_order_registry_singleton() -> None:
    """테스트 격리용 — 싱글톤 초기화(런타임에서 호출 금지)."""
    global _REGISTRY_SINGLETON
    with _SINGLETON_LOCK:
        _REGISTRY_SINGLETON = None


__all__ = [
    "MakerOrderRecord",
    "MakerWorkingOrderRegistry",
    "get_maker_working_order_registry",
    "reset_maker_working_order_registry_singleton",
    "to_decimal", "DecimalLike",
    "MakerRegistryError", "MakerRegistryCorruptError",
    "RegistryHealth", "ReserveResult", "RegistryStatusMapping", "QtyDelta",
    "map_order_query_to_registry_status", "compute_qty_delta",
    "BLOCKING_STATUSES",
    "TERMINAL_STATUSES",
    "STATUS_SUBMITTING", "STATUS_WORKING", "STATUS_PARTIALLY_FILLED",
    "STATUS_FILLED", "STATUS_CANCEL_REQUESTED", "STATUS_CANCELED",
    "STATUS_EXPIRED", "STATUS_REJECTED", "STATUS_CANCEL_UNKNOWN",
]
