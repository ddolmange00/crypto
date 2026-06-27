---
description: Codex에게 동적 실패 시나리오 레드팀을 위임한다(시장×봇동작으로 데이터오염·게이트우회·학습귀속오류). 인자=선택적 집중 영역
---

> ⛔ **DEPRECATED (2026-06-26): Codex 종료로 `mcp__codex__codex` 사용 불가.** 동적 레드팀은 `/deep-review`(다관점 Claude, 실패모드 페르소나) + `thinking-red-team`·`thinking-pre-mortem`·`thinking-feedback-loops` 스킬로 대체. 최고위험 S0 시나리오만 대표님 ChatGPT-웹 교차. 아래 본문은 dormant.

너는 Codex MCP 에이전트(`mcp__codex__codex`)를 **레드팀**으로 소환한다. 정적 검수(`/codex-review`·`/codex-safety`)가 못 잡는 **시스템 레벨 동적 실패**를 노린다: "시장이 이렇게 움직이고 봇이 이 상태일 때, 안전속성이 깨지거나 학습 데이터가 오염되는가?"

> **추론 강도(2026-06-01 상시 high/xhigh):** 레드팀은 `config: {"model_reasoning_effort": "xhigh"}` (Bash: `-c model_reasoning_effort=xhigh`)로 호출한다. medium 이하 금지.

## 토큰 절약 원칙 (핵심)
Codex가 **자기 쿼터로 레포 전체를 읽고** 시나리오를 설계하게 하라. 너(Claude)는 미리 파일을 잔뜩 읽지 마라 — Codex가 지목한 **구체적 경로만** 사후에 grep/Read로 좁게 검증한다. 무거운 분석은 Codex 쿼터, 좁은 확인만 Claude 토큰.

## 집중 영역
$ARGUMENTS
(비어 있으면: 진입·청산·게이트(IMP-282 3단)·sizing·kill_switch·경험 데이터 체인(decision_id/shadow/롤업) 전체)

## 실행
`mcp__codex__codex` 호출: `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.
프롬프트로 지시: "이 코인선물 자동매매 봇(Binance **testnet/binance_virtual 전용·실거래 차단**, 5분 스캔 + position_monitor 청산 + 데이터 생성 모드 gate 3단)의 코드를 직접 읽고, **안전속성이 깨지거나 학습 데이터가 오염되는 동적 시나리오**를 적대적으로 설계하라. 각 시나리오는 *시장 이벤트 + 봇 내부 상태 + 타이밍*의 조합으로 구체화."
반드시 다루게 할 시나리오 축:
1. **실거래 누수 트리거** — 설정 오염/모드 분기/fallback로 mainnet 발주가 발생하는 동적 경로(최우선).
2. **게이트 우회 / 폭주** — data_gen execute 전환이 downstream(kill/risk/duplicate)을 건너뛰거나, size_mult가 0→full로 뒤집히는 조합.
3. **청산 갇힘** — 진입 게이트나 예외가 청산까지 막아 포지션이 보호 없이 노출.
4. **학습 데이터 오염** — decision_id 체인 끊김, sl_basis stale 라벨, shadow horizon/롤업이 잘못된 귀속을 학습시키는 경로(데이터 위생).
5. **동시 발생** — kill switch flip + 청산 진행 중, 중복 포지션 가드 + 추매, correlation 게이트 경계.
6. **데이터 갭/펀딩/세션** — 캔들 stale·funding 8h 경계·KST 세션 전환 중 진입·청산 거동.
출력: `[S0/S1/S2/S3] 시나리오명 — 트리거 조합(시장+상태+타이밍) — 어떤 안전속성/데이터무결성이 깨지나 — 코드 근거 파일:라인(있으면) — 완화안`. 추상론 금지, 재현 가능한 구체 시나리오만.
(S0=실거래누수/정책위반/학습오염 · S1=사이징·청산 안전 · S2=edge · S3=경미)

## 레드팀 후 (0-A/0-C/0-D + 완료 게이트)
1. 각 시나리오의 코드 근거를 **직접 grep/Read로 좁게 확인** — 실제로 그 구멍이 있는지(Codex 추정일 수 있음).
2. **accepted / rejected / uncertain** 3분류(근거 1줄) → accepted 를 경우의수·버그 4요소로 주인님 보고. uncertain 은 testnet 검증 대상으로 REGISTRY 추적.
3. **🚫 accepted S0/S1 시나리오는 가드 추가(테스트로 재현 후 수정) 전 완료·라이브 관측 진입 금지.** 이미 가드가 있으면 "방어됨"으로 닫고 어느 코드가 막는지 명시.
