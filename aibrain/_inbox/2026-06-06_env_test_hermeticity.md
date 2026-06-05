---
type: inbox-idea
created: 2026-06-06
tags: [test-hermeticity, infra, tech-debt]
---

# 아이디어: .env 누수 테스트 오염 systemic 방어

## 발견 맥락
AB-0010에서 red 테스트 근본원인 = `bot.py:45 load_dotenv(override=True)`가 `import bot` 시
.env의 behavior 플래그(enforce 등)를 os.environ에 **영구 주입** → default 의존 테스트 오염.
conftest가 이미 _disable_* fixture를 변수마다 **하나씩 땜질**로 방어 중(6+개).

## 방향 (whack-a-mole 종식)
- 옵션A: conftest에서 테스트 세션 시작 시 CRYPTO_* behavior 플래그 전체를 베이스라인(코드 default)으로
  정규화하는 단일 autouse fixture. 신규 .env 플래그 추가해도 자동 격리.
- 옵션B: 테스트가 .env를 아예 안 읽게 — bot import 경로의 load_dotenv를 test guard(PYTEST_CURRENT_TEST)로 skip.
- 위험: 일부 테스트가 .env 값을 의도적으로 기대할 수 있음 → 전수 확인 필요. codex 검증 권장.

## 가치
신규 기능 .env 활성화마다 red 테스트 터지는 비용 제거 = 자율 루프 VERIFY 게이트 안정성↑(MISSION 기둥3 토대).
→ triage 후 knowledge/ideas/ 승격 또는 AB 배정.
