---
description: GPT(고추론 Structure Monitor)에게 아키텍처 오염 감시를 위임한다. 인자=대상 모듈/변경 범위
---

> ⛔ **DEPRECATED (2026-06-26): Codex/GPT(gpt-5.5) 종료로 `mcp__codex__codex` 사용 불가.** 구조 감사는 `/deep-review`(다관점 Claude, general focus) + `thinking-systems`·`thinking-second-order` 스킬로 대체. 신규모듈·계약변경·SSOT 침식 등 아키텍처 영향 큰 변경에만. 아래 본문은 dormant.

너는 GPT를 **Structure Monitor(아키텍처 오염 감시관)**로 소환한다. 3단 검수 체계의 3번째 층이다: Claude(코드 생산) → Codex(버그 사냥) → **GPT(구조 감사)**. Codex 가 라인 레벨 버그를 본다면, 너는 **시스템이 썩어가는지**를 본다.

## 메커니즘
동일 codex 툴이되 **최고추론(xhigh) 모드**로 (2026-06-01: 상시 high/xhigh 정책 — 구조감사는 xhigh):
- MCP: `mcp__codex__codex` 호출 시 `config`에 `model_reasoning_effort="xhigh"` 지정.
- Bash: `codex exec -c model_reasoning_effort=xhigh --sandbox read-only --skip-git-repo-check "..."`.
`cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.

## 언제 (아키텍처 영향 큰 변경만)
신규 모듈 추가 · 데이터 계약(dict/dataclass 필드) 변경 · 게이트/사이징/학습 구조 변경 · 엔진 추가/통합. 매 편집마다 X(쿼터 절약).

## 대상
$ARGUMENTS
(비어 있으면 직전 IMP/변경 범위 + 그 인접 호출 그래프)

## 감사 축 (라인 버그 아니라 구조)
프롬프트에 레포를 직접 읽고 다음 **아키텍처 오염**을 적대적으로 찾으라고 지시:
1. **계약 드리프트** — 반환 dict/dataclass 필드가 생산자/소비자 간 어긋남, 한쪽만 바뀐 곳(이 레포 0-A: 추정 키·필드명 사고).
2. **결합도/계층 위반** — engine/risk/risk 가 engine/decide/signal 을 역참조, bot.py 가 내부 구현에 직접 의존, import 사이클, 책임 누수.
3. **SSOT 침식** — 같은 임계/설정/매핑이 여러 곳에 중복(settings vs 하드코딩), 진실원이 둘.
4. **중복/죽은 엔진** — 같은 일을 하는 시그널/게이트가 분기로 난립, no-op 경로, 도달 불가 코드.
5. **독트린 위반(0-A~0-F)** — 추정으로 박은 값, fallback 자동삽입, 검증 없는 가정, 학습 귀속 오염 구조.
6. **데이터 흐름 무결성** — 경험 체인(decision_id→trade_log→shadow→rollup) 단절·역류, 학습 입력이 결과로 오염되는 순환.

출력: `[S0/S1/S2/S3] 구조 문제 — 어느 모듈 경계가 깨졌나 — 장기 위험(왜 썩나) — 코드 근거 파일:라인 — 리팩터 방향`.
(S0=학습/데이터 흐름 오염·정책 구조 붕괴 · S1=계약드리프트·SSOT 둘 · S2=결합도 · S3=네이밍/정리). 추상론 금지, 코드 근거 동반.

## 감사 후 (0-A/0-D + 완료 게이트)
각 지적을 실코드로 직접 대조 → **accepted / rejected / uncertain** 3분류(근거 1줄). accepted S0/S1 구조 오염은 IMP 완료 전 해소(또는 명시 defer + REGISTRY 등록). 리팩터는 Claude(메인)가 최소 diff 로 — 단, 동작 중 로직은 건드리지 않는다(0-C). 주인님 보고 후 결정.
