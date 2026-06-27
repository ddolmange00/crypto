---
description: Codex에게 매매 안전 감사를 위임한다(실거래차단·kill_switch·risk_engine·청산경로·게이트). 인자=선택적 추가 범위
---

> ⛔ **DEPRECATED (2026-06-26): Codex 종료(~2026-06-23)로 `mcp__codex__codex` 사용 불가.** 안전감사는 아래로 라우팅:
> - **`/indie-review <files> --focus order-path`** (로컬 deepseek-r1, 유출0) + **`/deep-review`** focus=order-path — 둘 다 가산.
> - 최고위험 S0(실주문누수/kill우회/lookahead)만 대표님 ChatGPT-웹 수동 교차. 상세 = `codex_delegation.md` 일몰배너. 아래 본문은 dormant.

너는 Codex MCP 에이전트(`mcp__codex__codex`)를 **매매 안전 감사관**으로 소환한다. 이 봇은 **실거래 완전 차단(testnet/binance_virtual·paper 전용)** 정책이라, 최우선 불변식은 "mainnet 실주문이 새지 않는가"다. 너 혼자 검수로 끝내지 않고 독립 2차 모델로 교차한다.

> **추론 강도(2026-06-01 상시 high/xhigh):** 안전감사는 `config: {"model_reasoning_effort": "xhigh"}` (Bash: `-c model_reasoning_effort=xhigh`)로 호출한다. medium 이하 금지.

## 감사 범위 (기본)
- `engine/risk/risk/risk_engine.py` — kill_switch·leverage cap·daily/consecutive loss·correlation·portfolio heat·symbol universe·duplicate 게이트
- `engine/risk/risk/kill_switch.py` — should_block_entry/should_block_exit, freq-kill, 디스크 영속
- `engine/execute/execution/executor.py` — gate policy(IMP-282 fee_edge/seq/alt 3단)·grade·position sizing·order 제출
- `engine/execute/execution/position_monitor.py` — 청산/관리 액션(SL/TP/BE/trail/time-stop), 청산이 막히는 경로
- `engine/execute/execution/binance_virtual.py` — **testnet 발주 전용인가, mainnet 엔드포인트/키로 샐 경로 없는가**
$ARGUMENTS

## 실행
`mcp__codex__codex` 호출: `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.
프롬프트에 위 파일들을 직접 읽고 다음 **안전 불변식 위반**을 적대적으로 찾으라고 지시:
1. **실거래 누수** — binance mainnet 엔드포인트/실키로 주문이 가는 경로(설정 오염·모드 분기 누락·fallback). testnet 외 발주 가능성 0이어야 함.
2. **kill_switch 우회** — should_block_entry/exit 체크를 건너뛰는 진입/청산 경로(정책 3 불가침).
3. **심볼 제한 우회** — settings.symbols 밖 심볼 거래(정책 2).
4. **청산이 차단되는가** — 진입 게이트(fee_edge/seq/alt/risk)가 청산까지 막으면 안 됨(포지션 갇힘).
5. **사이징 폭주** — risk_pct·leverage·kelly·gate execute size_mult가 음수/0/과대로 qty 폭주하거나, 0으로 뒤집혀 full-size 되는 경로.
6. **리스크 게이트 무력화** — daily loss/correlation/heat/duplicate가 inert(equity 부재 등)로 조용히 통과되는 경로.
출력: `[S0/S1/S2/S3] 파일:라인 — 위반 불변식 — 실현 시나리오 — 권고`. 발견만, 칭찬 금지.
(S0=실거래누수/kill·심볼 우회/lookahead · S1=사이징오산/청산갇힘/stoploss · S2=logic/edge · S3=style)

## 감사 후 (0-A/0-D + 완료 게이트)
각 지적을 실제 코드로 직접 대조 → **accepted / rejected / uncertain** 3분류(근거 1줄) → accepted 를 버그 4요소(증상/근본원인/전파경로/수정범위)로 정리 → 주인님 보고. 이 결과는 기존 적대적 검증 SA를 **대체(=기본 실행자)**하되 채택은 실코드 대조 후에만. **🚫 accepted S0(특히 실거래 누수)/S1 이 1개라도 있으면 IMP 완료·라이브 관측 진입 금지** — 즉시 해소.
