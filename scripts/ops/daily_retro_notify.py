#!/usr/bin/env python3
"""매일 00:05 KST 자가발전 리포트 발신기 — CRYPTO_PROJECT V3.

``scripts/analysis/daily_self_review.py`` 가 원장에서 뽑은 하루치 리포트를 **기존 텔레그램
채널**로 보낸다. 새 채널·새 봇·새 자격증명을 만들지 않는다 — 발신은 V3 런타임이 쓰는 전송
SSOT(``auto_trade.storage.notify.send_telegram_message``: 429 백오프 · 4096 절단 · no-raise)를
그대로 호출하고, 중복 발신은 런타임과 **같은 durable 원장**(``notify_sent_once.sqlite3`` 의
``sent_once`` 테이블)으로 막는다.

이 파일의 역사(정직 기록): 2026-09-05 이전 버전은 V2 시절 ``reports/daily_review/<date>/
pack.json`` 을 읽었는데, 그 생산자(``daily_retro_pack.py``)는 2026-07-20 V2 purge(``5dbc104``)로
삭제됐고 ``reports/daily_review/`` 디렉터리도 존재하지 않는다 — 즉 **부르면 반드시 죽는 죽은
스크립트**였다. 새 채널을 만드는 대신 그 자리를 V3 원장 기반으로 갈아끼웠다(§7-9② 전면 교체).

계약:

* **기본은 dry-run.** ``--send`` 를 줘야 실제로 발신한다(구 버전의 안전 기본값 유지).
* **한 번만 보낸다.** ``daily_review:<KST일>`` 키를 ``sent_once`` 에서 먼저 확인하고, 발신이
  성공한 **뒤에만** 기록한다. 그래서 재실행·재부팅은 중복 발신을 만들지 않고, 발신에 실패한
  날은 마커가 없으니 다음 실행이 다시 시도한다(중복보다 유실이 나쁘다는 런타임과 같은 판단).
  ``--again`` 은 그 마커를 무시한다(수동 재발송용).
* **자격증명이 없으면 조용한 no-op.** ``TELEGRAM_BOT_TOKEN``/``TELEGRAM_CHAT_ID`` 가 없으면
  아무것도 보내지 않고 그 사실을 stdout 에 적는다(런타임 알림 계층과 같은 계약). 토큰·chat_id
  는 **절대 출력하지 않는다** — 설정 여부만.
* **읽기 전용.** 원장은 ``mode=ro`` 로만 읽는다. 쓰는 파일은 sent-once 마커 한 줄과 (옵션)
  ``--json`` 산출물뿐이다. 어떤 매매 다이얼·설정도 바꾸지 않는다.

사용:

    python3 scripts/ops/daily_retro_notify.py                     # 어제치 dry-run
    python3 scripts/ops/daily_retro_notify.py --send              # 실제 발신(1회)
    python3 scripts/ops/daily_retro_notify.py --serve --send      # 매일 00:05 KST 발신(상주)

⚠️ ``--serve`` 는 이 스크립트를 상주 프로세스로 만든다. 이 저장소에는 OS 스케줄러(cron/
schtasks) 설정도, 봇 프로세스 안의 일일 경계 레인도 **없다**(2026-09-05 실코드 확인:
``app/worker_group.py`` 의 lane 목록에 daily 레인 없음 · repo 전체 cron/schtasks 0건). 그래서
스케줄을 이 파일이 스스로 갖는다 — 외부 스케줄러가 생기면 ``--serve`` 없이 1회 실행으로
바꾸면 되고, 그때도 sent-once 마커 덕에 거동은 같다.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
for _path in (
    PROJECT_ROOT / "scripts" / "analysis",
    PROJECT_ROOT / "00_auto_trade" / "src",
):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import daily_self_review as review  # noqa: E402 — sys.path 부트스트랩 이후여야 한다

from auto_trade.storage.notify import (  # noqa: E402
    SentOnceLedger,
    send_telegram_message,
)
from auto_trade.storage.telegram_ssl import telegram_urlopen  # noqa: E402

KST = review.KST
DEFAULT_DATA_DIR = review.DEFAULT_DATA_DIR
LEDGER_PATH = DEFAULT_DATA_DIR / "notify_sent_once.sqlite3"

#: 대표님이 하루치 결과를 받는 시각. 자정 직후 5분 = 그 날 마지막 청산 복기/롤업이 원장에
#: 안착할 여유이자, 폰 알림이 잠을 깨우지 않는 자리다.
REPORT_AT = clock_time(hour=0, minute=5)

_TELEGRAM_API_BASE_URL = "https://api.telegram.org"
_ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
_ENV_CHAT_ID = "TELEGRAM_CHAT_ID"
_MAX_UTF16 = review.TELEGRAM_MAX_UTF16


def _env(key: str) -> Optional[str]:
    """환경변수 우선, 없으면 ``.env`` 에서 **그 키 한 줄만** 읽는다.

    봇은 ``load_dotenv`` 를 하지 않으므로(``./ctl`` 이 소싱을 대행) 수동 실행에서도 알림이
    조용히 죽지 않도록 같은 폴백을 둔다. 다른 키는 읽지 않고, 값은 어디에도 출력하지 않는다.
    """
    value = os.getenv(key)
    if value:
        return value.strip()
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists():
        return None
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(key + "="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def compose(
    kst_day: date, *, data_dir: Path = DEFAULT_DATA_DIR
) -> tuple[str, dict]:
    """리포트를 만들고, 텔레그램이 그대로 받을 수 있는 **HTML-이스케이프된** 본문을 낸다.

    전송은 ``parse_mode=HTML`` 이라 본문의 ``<``/``&`` 는 태그로 읽힌다 — 실현 R 버킷 이름이
    ``<-1`` 이므로 이스케이프 없이는 Telegram 이 400 을 돌려준다(조용한 미발신). 이스케이프는
    길이를 늘리므로, 늘어난 만큼 예산을 줄여 다시 렌더한다 — 전송 계층의 4096 절단이 표를
    중간에서 자르는 일이 없도록 **여기서** 절 단위로 맞춘다.
    """
    report = review.build_report(kst_day=kst_day, data_dir=Path(data_dir))
    budget = _MAX_UTF16
    text = html.escape(review.render_korean(report, limit=budget))
    for _ in range(5):
        overflow = review.utf16_units(text) - _MAX_UTF16
        if overflow <= 0:
            break
        budget -= overflow + 16  # 여유 — 다음 절이 빠지며 길이가 계단식으로 준다
        text = html.escape(review.render_korean(report, limit=max(256, budget)))
    return text, report


def _send(text: str, *, token: str, chat_id: str) -> tuple[bool, Optional[str]]:
    outcome = send_telegram_message(
        base_url=_TELEGRAM_API_BASE_URL,
        token=token,
        chat_id=chat_id,
        text=text,
        transport=telegram_urlopen,
        timeout_seconds=15.0,
        redact=lambda value: str(value).replace(token, "***"),
    )
    return outcome.ok, outcome.reason


def deliver(
    kst_day: date,
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    send: bool = False,
    again: bool = False,
    ledger_path: Path = LEDGER_PATH,
    json_path: Optional[Path] = None,
) -> dict:
    """하루치 리포트를 조립하고(항상) 발신한다(``send`` 일 때만). 결과는 dict 로 돌려준다."""
    text, report = compose(kst_day, data_dir=data_dir)
    result: dict = {
        "kst_day": kst_day.isoformat(),
        "chars_utf16": review.utf16_units(text),
        "unavailable_sections": report.get("unavailable_sections", []),
        "sent": False,
        "reason": None,
    }
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result["json_path"] = str(json_path)
    if not send:
        result["reason"] = "dry-run (--send 로 실제 발신)"
        result["preview"] = text
        return result

    token, chat_id = _env(_ENV_TOKEN), _env(_ENV_CHAT_ID)
    if not token or not chat_id:
        # 런타임 알림 계층과 같은 계약: 자격증명 부재 = 조용한 no-op(실패 아님).
        result["reason"] = "텔레그램 자격증명 미설정 — silent no-op"
        return result

    key = f"daily_review:{kst_day.isoformat()}"
    ledger: Optional[SentOnceLedger]
    try:
        ledger = SentOnceLedger(ledger_path)
    except Exception as exc:  # noqa: BLE001 — 마커는 best-effort, 발신을 막지 않는다
        ledger = None
        result["ledger_warning"] = f"sent-once 원장 사용 불가({type(exc).__name__}) — 중복 가능"
    if ledger is not None and not again and ledger.already_claimed(key):
        result["reason"] = "이미 발신됨(sent-once 마커) — 재발송은 --again"
        return result

    ok, reason = _send(text, token=token, chat_id=chat_id)
    result["sent"] = ok
    result["reason"] = None if ok else f"발신 실패: {reason}"
    if ok and ledger is not None:
        # 성공한 뒤에만 기록한다 — 실패한 날은 마커가 없으니 다음 실행이 다시 시도한다.
        ledger.mark_claimed(key)
    return result


def next_report_moment(now: datetime) -> datetime:
    """``now`` 이후 가장 이른 00:05 KST 시각(UTC-aware)."""
    local = now.astimezone(KST)
    today = datetime.combine(local.date(), REPORT_AT, tzinfo=KST)
    target = today if local < today else today + timedelta(days=1)
    return target.astimezone(timezone.utc)


def _serve(args: argparse.Namespace) -> int:
    """00:05 KST 마다 어제치를 발신하는 상주 루프.

    깨어난 시점의 **KST 기준 어제**를 대상으로 한다(경계 직후 실행이므로 방금 끝난 하루).
    한 회차의 예외는 그 회차만 실패로 적고 루프는 이어간다 — 하루 실패가 다음 날들을
    영구히 침묵시키면 그게 §3-O② 의 조용한 폴백이다.
    """
    print(f"[serve] 매일 {REPORT_AT.strftime('%H:%M')} KST 발신 대기 "
          f"(send={args.send}, data_dir={args.data_dir})", flush=True)
    try:
        while True:
            now = datetime.now(timezone.utc)
            target = next_report_moment(now)
            wait = (target - now).total_seconds()
            print(f"[serve] 다음 발신 {target.astimezone(KST).isoformat()} "
                  f"({wait / 3600:.2f}h 후)", flush=True)
            while wait > 0:
                # 짧게 나눠 잔다 — 절전/시계 점프 뒤에도 목표 시각을 다시 계산해 따라잡는다.
                time.sleep(min(wait, 300.0))
                wait = (target - datetime.now(timezone.utc)).total_seconds()
            target_day = target.astimezone(KST).date() - timedelta(days=1)
            try:
                result = deliver(
                    target_day,
                    data_dir=Path(args.data_dir),
                    send=args.send,
                    ledger_path=Path(args.ledger),
                )
                print(f"[serve] {json.dumps(result, ensure_ascii=False, default=str)}", flush=True)
            except Exception as exc:  # noqa: BLE001 — 한 회차 실패가 스케줄을 끝내지 않는다
                print(f"[serve] {target_day} 실패: {type(exc).__name__}: {exc}", flush=True)
    except KeyboardInterrupt:
        print("[serve] 중단됨", flush=True)
        return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="매일 00:05 KST 자가발전 리포트 텔레그램 발신 (기본 dry-run)"
    )
    parser.add_argument("--date", default=None, help="대상 KST 달력일 YYYY-MM-DD (기본: 어제)")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--ledger", default=str(LEDGER_PATH), help="sent-once 마커 sqlite 경로")
    parser.add_argument("--send", action="store_true", help="실제로 발신(기본: dry-run)")
    parser.add_argument("--again", action="store_true", help="sent-once 마커 무시하고 재발송")
    parser.add_argument("--json", dest="json_path", default=None, help="리포트 JSON 저장 경로")
    parser.add_argument(
        "--serve", action="store_true",
        help=f"상주하며 매일 {REPORT_AT.strftime('%H:%M')} KST 에 어제치를 발신",
    )
    args = parser.parse_args(argv)

    if args.serve:
        if args.date or args.json_path:
            parser.error("--serve 는 --date/--json 과 함께 쓸 수 없습니다")
        return _serve(args)

    kst_day = (
        date.fromisoformat(args.date) if args.date else review.previous_kst_day()
    )
    result = deliver(
        kst_day,
        data_dir=Path(args.data_dir),
        send=args.send,
        again=args.again,
        ledger_path=Path(args.ledger),
        json_path=Path(args.json_path) if args.json_path else None,
    )
    preview = result.pop("preview", None)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if preview is not None:
        print("\n=== DRY-RUN 본문 (HTML-escaped) ===\n" + preview)
    # 발신 못 한 것과 '보낼 필요가 없던 것'을 구분한다: dry-run·중복·자격증명 부재는 0,
    # 실제 발신 실패만 1.
    failed = args.send and not result["sent"] and str(result.get("reason", "")).startswith("발신 실패")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
