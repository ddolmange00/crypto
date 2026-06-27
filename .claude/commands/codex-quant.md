---
description: Codex에게 퀀트 로직 독립검증을 위임한다(수식·과적합·look-ahead·fee/slippage·표본). 인자=대상 엔진/로직
---

> ⛔ **DEPRECATED (2026-06-26): Codex 종료로 `mcp__codex__codex` 사용 불가.** 퀀트검증은 아래로 라우팅:
> - **`/indie-review <files> --focus learning-loop`**(또는 signal-side, 로컬 deepseek-r1) + **`/deep-review`** focus=learning-loop/signal-side — 둘 다 가산.
> - `thinking-bayesian`/`thinking-probabilistic` 스킬로 IC/AUC/표본 base-rate 해석. S0(lookahead/data_leakage)만 ChatGPT-웹 교차. 아래는 dormant.

너는 Codex MCP 에이전트(`mcp__codex__codex`)를 **퀀트 로직 검증관**으로 소환한다. **구현된 수식을 독립 2차 모델로 검증**하는 단계다(설계가 아니라 검증).

> **추론 강도(2026-06-01 상시 high/xhigh):** 퀀트 검증은 `config: {"model_reasoning_effort": "xhigh"}` (Bash: `-c model_reasoning_effort=xhigh`)로 호출한다. medium 이하 금지.

## 대상
$ARGUMENTS
(예: `engine/decide/signal/*` 진입 수식, `engine/risk/risk/fee_edge_gate.py` breakeven_wr, `engine/decide/signal/seq_quality.py` live_rr, `engine/risk/risk/kelly_sizing.py` Half Kelly, ATR(Wilder)/EMA/RSI/Supertrend/BB, gate_policy 3단 경계, 백테스트/롤업 집계)

## 실행
`mcp__codex__codex` 호출: `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.
프롬프트에 대상 파일을 직접 읽고 **아래 퀀트 체크리스트 전 항목**을 점검하라고 지시:

```yaml
quant_checklist:
  lookahead_bias:    # 미완성 봉 혼입, 청산가가 진입시점 미래정보 사용, shadow/롤업 geometry 가정
  survivorship_bias: # 상장폐지/델리스팅 심볼 누락, universe 가 현재 생존 심볼만
  data_leakage:      # 테스트/학습에 미래 데이터 누설, decision_id 체인으로 결과가 진입판정에 역류
  overfitting:       # 매직넘버·curve-fit 임계값, 표본 적은 곳 끼워맞춤, 근거없는 직관 박힌 값(0-A 위반)
  fee_model:         # 왕복 수수료 부호·배수, maker/taker 구분, funding rate(8h) 반영
  slippage_model:    # 슬리피지 버퍼 현실성, 시장가 체결 가정
  sample_size:       # 통계 판단의 최소 표본(예 kelly min_sample), N 작은데 단정
  selection_bias:    # 차단/shadow 분포로 경계 정할 때 outcome 누락분 무시(생존자만 측정)
```

추가 축: 표준 수식 정확성(Wilder ATR=RMA·RSI14·be_wr=(risk+cost)/(reward+risk)·Half Kelly=Thorp×0.5), long/short 부호 대칭, division-by-zero/NaN/None(honest-None 지키는가).

출력 형식(반드시):
`[S0/S1/S2/S3] 체크항목 — 파일:라인 — 무엇이 틀렸나 — 올바른 정의/근거 — 권고`
(S0=lookahead/data_leakage 같은 학습·정책 오염 / S1=수식·사이징 오산 / S2=edge_case / S3=style). 발견만, 칭찬 금지.

## 검증 후 (0-A + 백테↔테스트넷 분리 + 완료 게이트)
Codex 지적을 실제 코드·표준 정의로 직접 대조 → **accepted / rejected / uncertain** 3분류(근거 1줄씩). 백테 결과로 파라미터 바꾸자는 제안은 보류(봇 로직 일치 + 분/스캘프는 테스트넷 관측 전; 백테=스윙/고TF). **accepted S0/S1 1개라도 있으면 해당 IMP 완료 금지.** 주인님 보고 후 결정.
