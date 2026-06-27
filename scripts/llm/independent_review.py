#!/usr/bin/env python3
"""Independent (model-independent) adversarial code review — Codex(gpt-5.5) 대체.

배경: ChatGPT Pro/Codex 구독 종료(~2026-06-23)로 programmatic 한 gpt-5.5 교차검수가
끊겼다. `/deep-review`(Claude 서브에이전트)는 *맥락-독립이지 모델-독립이 아니다*(lead와
맹점 공유). 이 도구는 **non-Claude** 모델을 codex 자리에 배선해 *진짜 다른 모델*의 적대 검수를 복구한다.

기본 provider = **로컬 ollama `deepseek-r1:7b`** (`--provider local`):
  - 코드가 기기 밖으로 안 나감 = **유출 0**(private 트레이딩봇 IP 보호), 무료, 키 불필요.
  - reasoning 모델 — 라이브 비교(2026-06-26)에서 llama-70b 의 산발적 환각보다 *집중된·검증가능한*
    finding 을 냄(틀려도 실 불변식 확인을 강제하는 "생산적 오탐").
opt-in provider = **Groq `llama-3.3-70b-versatile`** (`--provider groq`):
  - 더 큰 모델이나 **private 코드를 외부(무료 3자)로 전송 = IP 노출**. 대표님 명시 승인(2026-06-26)+
    settings.local.json 권한 룰 하에만. 비민감 코드/강한 2차 의견용.

정직한 한계: 두 모델 다 gpt-5.5보다 약하다. 이건 *능력*이 아니라 *독립성*(다른 모델 = 다른 맹점)
채널이다. 최고위험 S0 영역은 대표님 ChatGPT-웹 수동검수 교차가 더 강하다(codex_delegation 일몰 배너).

사용:
    python3 scripts/independent_review.py --diff                                  # 로컬 deepseek-r1 (기본)
    python3 scripts/independent_review.py engine/risk/risk/risk_engine.py --focus order-path
    python3 scripts/independent_review.py f1.py --provider groq --context "비민감 IMP-XXX"  # 외부(승인필요)

환경변수:
    OLLAMA_BASE_URL   (선택)  로컬 기본 http://localhost:11434/v1
    GROQ_API_KEY      (groq 모드 필수)  .env 에 저장 (gitignore됨). console.groq.com/keys
    GROQ_MODEL        (선택)  groq 모드 모델 override
    GROQ_BASE_URL     (선택)  groq 모드 base url override (GitHub Models / OpenRouter 등 교체)
    --model           (선택)  provider 무관 모델 직접 지정

read-only: 이 스크립트는 어떤 파일도 수정하지 않는다(codex read-only 샌드박스와 동일 계약).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

# ── 시크릿 누수 가드: 절대 전송 금지 파일 패턴 (codex_delegation 안전 도리) ──
_SECRET_NAME_HINTS = (".env", "secret", "credential", "api_key", "apikey", "token",
                      "id_rsa", ".pem", ".key", "positions_binance")
_MAX_CHARS_PER_FILE = 60_000   # 파일당 상한 (과대 입력 컷)
_MAX_TOTAL_CHARS = 180_000     # 전체 입력 상한 (~128k ctx 안전 여유)

_FOCUS_LENS = {
    "order-path": "execution/risk/broker/sizing/SL — 실주문 누수·reduce-only·idempotency·부호·정밀도",
    "learning-loop": "data_rollup/shadow/engine_profile/self_evolution/suppression — lookahead·귀속오염·과적합",
    "signal-side": "signal/scanner/analysis — 방향 일관성·div0/NaN·lookahead·경계 과적합",
    "general": "정확성·None/NaN·경계·계약 드리프트·회귀",
}

_SYSTEM_PROMPT = """You are an ADVERSARIAL independent code reviewer for a crypto-futures
trading bot. You are a DIFFERENT model from the author (who is Claude) — your value is
catching blind spots the author shares with its own reviewers. Be skeptical. Default to
finding problems, not approving.

This project has ABSOLUTE safety invariants (S0 = hard block):
  - real_money_leak: any real-account/mainnet ORDER placement (signed /order, /account,
    API-key/HMAC paths). NOTE: unauthenticated PUBLIC mainnet GET market-data
    (klines/funding/OI/LSR) is ALLOWED — do NOT flag those as leaks.
  - policy_break: bypassing kill_switch should_block_entry/exit, or trading non-approved symbols.
  - lookahead: future data leaking into training/backtest/signal.

Grade EVERY finding with severity:
  S0 = real_money_leak | policy_break | lookahead  (CRITICAL, must block)
  S1 = risk_miscalculation | stoploss_bug          (major)
  S2 = logic_bug | edge_case                        (normal)
  S3 = style | refactor                             (minor)

For each finding give: [Severity] file:line — concise claim — why it's real — suggested fix.
If you are UNCERTAIN whether code truly does X, say so (mark 'uncertain') rather than asserting.
End with: a one-line VERDICT and an explicit "S0 present? yes/no".
Do not invent line numbers — cite only what you can see. Be concise; no preamble."""


def _is_secret(path: str) -> bool:
    low = path.lower()
    return any(h in low for h in _SECRET_NAME_HINTS)


def _collect_diff() -> str:
    try:
        out = subprocess.run(
            ["git", "diff", "HEAD"], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parent.parent.parent, timeout=30,
        )
        return out.stdout
    except Exception as exc:  # noqa: BLE001
        print(f"[error] git diff 실패: {exc}", file=sys.stderr)
        return ""


def _collect_files(paths: list[str]) -> str:
    blocks: list[str] = []
    total = 0
    for p in paths:
        if _is_secret(p):
            print(f"[skip] 시크릿 의심 파일 전송 차단: {p}", file=sys.stderr)
            continue
        fp = Path(p)
        if not fp.is_file():
            print(f"[skip] 파일 없음: {p}", file=sys.stderr)
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            print(f"[skip] 읽기 실패 {p}: {exc}", file=sys.stderr)
            continue
        if len(text) > _MAX_CHARS_PER_FILE:
            text = text[:_MAX_CHARS_PER_FILE] + "\n... [truncated]\n"
        if total + len(text) > _MAX_TOTAL_CHARS:
            print(f"[warn] 전체 입력 상한 도달 — {p} 이후 생략", file=sys.stderr)
            break
        total += len(text)
        # cat -n 형식: 모델이 file:line 인용하도록
        numbered = "\n".join(f"{i+1}\t{ln}" for i, ln in enumerate(text.splitlines()))
        blocks.append(f"===== FILE: {p} =====\n{numbered}")
    return "\n\n".join(blocks)


def main() -> int:
    ap = argparse.ArgumentParser(description="non-Claude 무료 LLM 적대 검수 (codex 대체)")
    ap.add_argument("files", nargs="*", help="검수 대상 파일 경로")
    ap.add_argument("--diff", action="store_true", help="working-tree git diff(HEAD) 검수")
    ap.add_argument("--focus", choices=sorted(_FOCUS_LENS), default="general")
    ap.add_argument("--context", default="", help="변경 의도/IMP 노트 (한 줄)")
    ap.add_argument("--provider", choices=["groq", "local"], default="local",
                    help="local(기본)=ollama deepseek-r1(유출0·무료·키불필요) · groq=외부 llama-3.3-70b(코드 전송·IP노출, opt-in)")
    ap.add_argument("--model", default="", help="모델 override (provider 기본값 대체)")
    args = ap.parse_args()

    # .env 로드 (bot.py 패턴 재사용) — 별도 셸/세션에서도 키 접근 가능.
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env", override=False)
    except ImportError:
        pass

    if args.provider == "local":
        # 로컬 ollama (OpenAI 호환). 코드가 기기 밖으로 안 나감 = 유출 0, 키 불필요.
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        api_key = "ollama"  # ollama 는 키 검증 안 함 (dummy)
        default_model = "deepseek-r1:7b"
    else:
        # 외부 provider = private 코드를 제3자로 전송(IP 노출, 비가역). 표준 정책 = 로컬 전용.
        # 이중 방어: ① Claude Code 분류기가 exfiltration 하드블록 ② 스크립트가 명시 옵트인 요구.
        # "비민감/민감" 파일 분류는 신뢰 불가(엣지가 로직 전체에 퍼짐) → 판단 게이트 대신 구조로 차단.
        if os.getenv("INDIE_REVIEW_ALLOW_EXTERNAL") != "1":
            print(
                "[차단] --provider groq = private 코드 외부 전송(IP 노출, 비가역).\n"
                "  표준 정책: 로컬 전용(--provider local, 기본). 외부는 의도적 옵트인 필요.\n"
                "  정말 보내려면(비공개 가능 코드라고 대표님이 직접 판단했을 때만):\n"
                "    INDIE_REVIEW_ALLOW_EXTERNAL=1 python3 scripts/independent_review.py ... --provider groq\n"
                "  (그래도 Claude Code 분류기가 별도로 막을 수 있음 — 그게 정상 동작.)",
                file=sys.stderr,
            )
            return 2
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            print(
                "[설정 필요] GROQ_API_KEY 미설정.\n"
                "  1) console.groq.com/keys 에서 무카드·이메일 가입 후 키 발급\n"
                "  2) .env 에 GROQ_API_KEY=gsk_... 추가 (또는 --provider local 로 로컬 사용)",
                file=sys.stderr,
            )
            return 2
        base_url = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
        default_model = "llama-3.3-70b-versatile"

    if args.diff:
        payload = _collect_diff()
        kind = "git diff (HEAD)"
    elif args.files:
        payload = _collect_files(args.files)
        kind = f"{len(args.files)} file(s)"
    else:
        ap.error("검수 대상 필요: 파일 경로들 또는 --diff")
        return 2

    if not payload.strip():
        print("[error] 검수할 내용이 비었습니다.", file=sys.stderr)
        return 1

    model = args.model or os.getenv("GROQ_MODEL", "") or default_model

    try:
        from openai import OpenAI
    except ImportError:
        print("[error] openai 라이브러리 필요: pip install openai", file=sys.stderr)
        return 1

    client = OpenAI(base_url=base_url, api_key=api_key)
    lens = _FOCUS_LENS[args.focus]
    user_msg = (
        f"REVIEW TARGET: {kind}\n"
        f"FOCUS LENS: {args.focus} — {lens}\n"
        f"AUTHOR CONTEXT: {args.context or '(none)'}\n\n"
        f"Adversarially review the following. Try to REFUTE its correctness.\n\n{payload}"
    )

    print(f"[independent-review] model={model} via {base_url}  focus={args.focus}", file=sys.stderr)
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.2,
            max_tokens=6144 if args.provider == "local" else 2048,  # reasoning 모델은 think 토큰 여유
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[error] LLM 호출 실패: {exc}", file=sys.stderr)
        return 1

    content = (resp.choices[0].message.content or "").strip()
    # reasoning 모델(deepseek-r1 등)의 <think>...</think> 사고블록 제거 — findings 만 표시
    import re as _re
    content = _re.sub(r"<think>.*?</think>", "", content, flags=_re.DOTALL).strip()
    print("\n" + "=" * 70)
    print(f"INDEPENDENT ADVERSARIAL REVIEW  ({model}, non-Claude)")
    print("=" * 70)
    print(content)
    print("=" * 70)
    print("⚠️ 모델-독립이나 추론력은 gpt-5.5 미만. accepted/rejected/uncertain 3분류 후 "
          "실코드 대조하여 채택(0-A/0-D). S0는 ChatGPT-웹 수동검수 교차 권장.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
