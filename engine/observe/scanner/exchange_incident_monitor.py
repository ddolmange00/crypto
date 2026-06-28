"""Binance 거래소 사고/장애 모니터 — KillSwitch 자동 트리거.

감지 항목:
1. REST API ping latency 비정상 (>2000ms 또는 연속 실패) → entry_only
2. Binance system status 공지 (maintenance / withdrawal halt) → all_block
   (system status API: https://www.binance.com/bapi/composite/v1/public/cms/article/list/query)

Refs: #94 Exchange incident monitoring
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)


_PING_URL_MAINNET = "https://fapi.binance.com/fapi/v1/ping"  # paper/폴백용(공개·무서명 GET, 정책 허용)
_REQUEST_TIMEOUT = 5
_USER_AGENT = "crypto-project-incident-monitor/1.0"


def _ping_url() -> str:
    """헬스 ping URL — **봇이 실제 거래하는 venue 에 정렬**(2026-06-28, ENTRY_GATE 진단 정정1).

    배경(★며칠 0-fill 직접원인): 구 코드는 mainnet(`fapi.binance.com`)만 ping 했는데 봇은
    testnet(`demo-fapi.binance.com`)에서 거래한다. 학교/제한망이 *mainnet 만* 막으면 testnet
    거래가 멀쩡해도 ping 이 연속 실패 → entry_only 트립 → 게다가 mainnet 이 계속 안 닿아
    `auto-recover`(3 OK ping 필요)가 영영 못 일어남 = 며칠 0-fill. **헬스 신호를 거래 venue 에
    맞추면 "거래 가능성"을 정확 반영**(testnet 닿으면 ok, testnet 진짜 다운이면 트립=정상).

    안전(정책3): kill_switch 게이트 자체는 불변 — 헬스 신호 *정확도*만 개선. 봇은 mainnet
    주문을 절대 안 하므로(정책1) mainnet 헬스로 게이팅하던 것이 오히려 버그였다. ping=공개·무서명
    GET(주문/계좌/서명 경로 아님). env `CRYPTO_INCIDENT_PING_URL` 로 명시 override 가능.
    """
    override = os.getenv("CRYPTO_INCIDENT_PING_URL", "").strip()
    if override:
        return override
    try:
        from config.settings import BINANCE_VIRTUAL_BASE_URL, BINANCE_VIRTUAL_MODE
        # load_settings 와 동일 mode 결정(SSOT): BOT_MODE env > binance_virtual 기본.
        mode = (os.getenv("BOT_MODE") or BINANCE_VIRTUAL_MODE).strip().lower()
        if mode == BINANCE_VIRTUAL_MODE:
            return BINANCE_VIRTUAL_BASE_URL.rstrip("/") + "/fapi/v1/ping"
    except Exception:  # noqa: BLE001 — never-raise(모니터 silent 중단 방지): import/resolve 실패 시 폴백
        pass
    return _PING_URL_MAINNET  # paper(오프라인=모니터 무의미) 등 = mainnet 폴백

# 임계값 (default — env override 가능)
_LATENCY_WARN_MS = 2000.0
_LATENCY_CRIT_MS = 5000.0
_CONSECUTIVE_FAIL_WARN = 3
_CONSECUTIVE_FAIL_CRIT = 5


def _fail_warn_threshold() -> int:
    """ping 연속실패 → warn(entry_only) 트립 임계. default 3 보존(미설정=byte-identical).
    배경: testnet WS keepalive(1011) 끊김·flaky 로컬 네트워크에서 REST ping 3연속 실패가 잦아
    entry_only 가 과민 트립(2026-06-26 진단). 안정 네트워크면 default, flaky 환경은 상향 권장.
    안전: 임계 상향은 *실거래 누수와 무관*(testnet/paper) — 진짜 거래소 장애는 latency_crit/announcement
    가 별도 포착하고 auto-recover(IMP-291)가 회복. window(history_size)≤설정값이면 트립 불가(더 관대)."""
    try:
        return max(1, int(os.getenv("CRYPTO_INCIDENT_FAIL_WARN", str(_CONSECUTIVE_FAIL_WARN))))
    except (TypeError, ValueError):
        return _CONSECUTIVE_FAIL_WARN


def _fail_crit_threshold() -> int:
    """ping 연속실패 → critical(all_block) 트립 임계. default 5 보존."""
    try:
        return max(1, int(os.getenv("CRYPTO_INCIDENT_FAIL_CRIT", str(_CONSECUTIVE_FAIL_CRIT))))
    except (TypeError, ValueError):
        return _CONSECUTIVE_FAIL_CRIT

# IMP-291 (2026-06-01): incident-origin 트립 자동 회복.
# 배경(주인님 라이브 적발): testnet WS 1초 끊김(1011 keepalive)으로 5연속 ping 실패 →
# binance_outage all_block 트립 → 디스크 영속 → API 복구 후에도 자동 해제 경로가 전혀
# 없어 부팅마다 영구 차단("계속 발동"). freq-kill 만 auto-disarm 있고 incident 트립은 무회복.
# 해법: 이 모니터가 건 health-origin 트립(아래 prefix)만, severity 가 N회 연속 ok 면 auto-disarm.
# announcement / 수동 / depeg / daily-loss / freq 트립은 절대 자동 해제 안 함(실사건·인간 판단).
_INCIDENT_HEALTH_REASON_PREFIXES = (
    "binance_outage",
    "binance_unstable",
    "binance_latency",
)


def _auto_recover_enabled() -> bool:
    # 데이터위생/버그수정 → default ON. =0 시 OFF(수동 /killoff 만).
    return os.getenv("CRYPTO_INCIDENT_AUTO_RECOVER", "1").strip().lower() not in ("0", "false", "no", "off")


def _recover_ok_ticks() -> int:
    # severity 가 이만큼 연속 ok 여야 auto-disarm. default 3 (오탐 1~2회 ping 회복 흔들림 방지).
    try:
        return max(1, int(os.getenv("CRYPTO_INCIDENT_RECOVER_OK_TICKS", "3")))
    except (TypeError, ValueError):
        return 3


def _is_health_origin_reason(reason: str) -> bool:
    r = (reason or "").strip().lower()
    return any(r.startswith(p) for p in _INCIDENT_HEALTH_REASON_PREFIXES)

# 위험 키워드 (공지/뉴스 텍스트 검색)
_INCIDENT_KEYWORDS = (
    "withdrawal halt",
    "deposit suspended",
    "trading halt",
    "incident",
    "outage",
    "system maintenance",
    "emergency",
    "hack",
    "exploit",
)


@dataclass(frozen=True)
class HealthSample:
    timestamp: float
    latency_ms: Optional[float]
    success: bool


@dataclass(frozen=True)
class IncidentReport:
    samples: List[HealthSample]
    avg_latency_ms: Optional[float]
    consecutive_fails: int
    severity: str             # "ok" / "warn" / "critical"
    trigger_reason: str

    @property
    def should_trigger_kill(self) -> bool:
        return self.severity in ("warn", "critical")


def _ping_binance() -> HealthSample:
    """Binance Futures REST ping(활성 거래 venue). 성공/지연 측정."""
    req = urllib.request.Request(_ping_url(), headers={"User-Agent": _USER_AGENT})
    start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT) as resp:
            resp.read()
        latency = (time.time() - start) * 1000.0
        return HealthSample(timestamp=start, latency_ms=latency, success=True)
    except (urllib.error.URLError, OSError) as exc:
        logger.warning("Binance ping failed: %s", exc)
        return HealthSample(timestamp=start, latency_ms=None, success=False)


def _scan_text_for_incidents(texts: List[str]) -> Tuple[bool, str]:
    """텍스트 목록에서 위험 키워드 검출."""
    for text in texts:
        if not text:
            continue
        low = text.lower()
        for kw in _INCIDENT_KEYWORDS:
            if kw in low:
                return True, kw
    return False, ""


class ExchangeIncidentMonitor:
    """Binance 거래소 헬스/사고 모니터.

    - sample_health(): 1회 ping → HealthSample
    - check_health(): 최근 N개 샘플 종합 → IncidentReport
    - check_announcements(texts): 공지/뉴스 텍스트에서 위험 키워드 검출
    - auto_trigger(): warn/critical 시 KillSwitch 자동 활성화
    """

    def __init__(
        self,
        pinger: Callable[[], HealthSample] = _ping_binance,
        history_size: int = 5,
    ) -> None:
        self._ping = pinger
        self._history: List[HealthSample] = []
        self._history_size = history_size
        self._consecutive_ok = 0  # IMP-291: 연속 health-ok tick (auto-recover 판정)

    def sample_health(self) -> HealthSample:
        sample = self._ping()
        self._history.append(sample)
        if len(self._history) > self._history_size:
            self._history.pop(0)
        return sample

    def check_health(self) -> IncidentReport:
        samples = list(self._history)
        if not samples:
            return IncidentReport(
                samples=[],
                avg_latency_ms=None,
                consecutive_fails=0,
                severity="ok",
                trigger_reason="",
            )

        # 연속 실패 카운트 (가장 최근부터 역순)
        consecutive_fails = 0
        for s in reversed(samples):
            if not s.success:
                consecutive_fails += 1
            else:
                break

        latencies = [s.latency_ms for s in samples if s.success and s.latency_ms is not None]
        avg_latency = sum(latencies) / len(latencies) if latencies else None

        # 심각도 판단 (임계는 env override 가능 — testnet flaky 네트워크 과민 완화)
        if consecutive_fails >= _fail_crit_threshold():
            severity = "critical"
            reason = f"binance_outage_consecutive_fails_{consecutive_fails}"
        elif avg_latency is not None and avg_latency >= _LATENCY_CRIT_MS:
            severity = "critical"
            reason = f"binance_latency_critical_{avg_latency:.0f}ms"
        elif consecutive_fails >= _fail_warn_threshold():
            severity = "warn"
            reason = f"binance_unstable_consecutive_fails_{consecutive_fails}"
        elif avg_latency is not None and avg_latency >= _LATENCY_WARN_MS:
            severity = "warn"
            reason = f"binance_latency_warn_{avg_latency:.0f}ms"
        else:
            severity = "ok"
            reason = ""

        return IncidentReport(
            samples=samples,
            avg_latency_ms=avg_latency,
            consecutive_fails=consecutive_fails,
            severity=severity,
            trigger_reason=reason,
        )

    def check_announcements(self, texts: List[str]) -> Optional[str]:
        """공지/뉴스에 위험 키워드 발견 시 trigger_reason 반환."""
        found, kw = _scan_text_for_incidents(texts)
        if found:
            return f"binance_announcement_{kw.replace(' ', '_')}"
        return None

    def auto_trigger(self, announcement_texts: Optional[List[str]] = None) -> IncidentReport:
        """헬스 샘플 + 공지 검사 → KillSwitch 활성화.

        announcement_texts가 주어지면 함께 검사.
        """
        # 1회 ping (이미 샘플 있으면 누적, 없으면 첫 샘플)
        self.sample_health()
        report = self.check_health()

        # 공지 검사
        ann_reason = None
        if announcement_texts:
            ann_reason = self.check_announcements(announcement_texts)

        if report.should_trigger_kill or ann_reason:
            from engine.risk.risk.kill_switch import set_kill
            # 공지가 발견되면 무조건 critical (all_block)
            if ann_reason:
                mode = "all_block"
                reason = ann_reason
            else:
                mode = "all_block" if report.severity == "critical" else "entry_only"
                reason = report.trigger_reason
            set_kill(active=True, reason=reason, mode=mode)
            logger.warning("[EXCHANGE] %s → KillSwitch %s", reason, mode)
            self._consecutive_ok = 0
        else:
            # IMP-291: severity ok 누적 → 이 모니터가 건 health-origin 트립만 auto-disarm.
            # 단 flapping 방지(S2): 최근 ping 1회라도 실패면(집계 severity 는 아직 ok 여도)
            # 카운터를 0 으로 리셋 → "지속적으로 건강한 N tick" 만 회복 자격.
            latest_ok = bool(report.samples and report.samples[-1].success)
            if latest_ok:
                self._consecutive_ok += 1
            else:
                self._consecutive_ok = 0
            self._maybe_auto_recover()

        return report

    def _maybe_auto_recover(self) -> None:
        """health severity 가 _recover_ok_ticks() 회 연속 ok 면,
        이 모니터발 health-origin 킬스위치 트립을 자동 해제. (IMP-291)

        - announcement / 수동 / depeg / daily-loss / freq 트립은 reason prefix 불일치 → 건드리지 않음.
        - 비활성(active=False) 이면 no-op.
        """
        if not _auto_recover_enabled():
            return
        if self._consecutive_ok < _recover_ok_ticks():
            return
        from engine.risk.risk.kill_switch import get_kill_info, is_kill_active, reset_kill_if_reason
        if not is_kill_active():
            return
        info = get_kill_info()
        reason = info.get("reason", "")
        if not _is_health_origin_reason(reason):
            return  # 다른 사유의 트립은 인간 판단 영역 — 자동 해제 금지
        # 원자적 compare-and-clear (S1/TOCTOU 방지): reason 이 그대로일 때만 해제.
        # read→reset 사이 다른 thread 가 새 non-health kill 을 세웠다면 reason 불일치 → no-op.
        cleared = reset_kill_if_reason(
            expected_reason=reason,
            new_reason=f"auto-recover: binance health ok {self._consecutive_ok} ticks (was: {reason})",
        )
        if cleared:
            logger.warning(
                "[EXCHANGE] auto-recover — health ok %d ticks → KillSwitch 해제 (이전 사유: %s)",
                self._consecutive_ok, reason,
            )
            self._consecutive_ok = 0
