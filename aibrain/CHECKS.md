# CHECKS — CRYPTO_PROJECT 검증 매트릭스

> "완료" 선언 전 반드시 통과. impact class별. 명령 실체는 PROFILE.yaml `checks:`.

| impact class | 필수 검증 | 비고 |
|---|---|---|
| docs-only | (없음) | 산문/문서만 |
| internal-logic | unit + import | 회귀 0건 |
| signal/quant | unit + import + `/codex-quant` | lookahead·NaN·과적합 |
| risk/safety | unit + import + `/codex-safety` (S0 차단) | binance_virtual·risk·kill·gate |
| learning-loop | unit + `/codex-review` + `/codex-quant` 둘 다 | 학습 오염=전엔진 오염 |
| infra/config | unit + 수동확인 | config/settings.py = protected → 승인 |
| external/security | — | **자율 불가, APPROVAL** |

## 게이트 규칙
- required 검증 1개라도 FAIL → "완료" 금지. rollback plan 실행 + journal에 FAIL 기록.
- risk/safety/learning: 채택된(실코드 확인) **S0 finding(실거래누수·kill_switch 우회·lookahead) 1개라도 있으면 즉시 차단**. S1~S3은 보완 입력으로 기록하며 완료 차단 사유가 아님.
- 검증 미실행을 통과로 간주 금지 (POLICY P4).
- **상태 검증기 강제 (Codex S1-4)**: 모든 사이클 commit 전 `python3 scripts/aibrain_validate_state.py` 통과.
- **verification class = max-risk 자동산출**: impact_scope 에 safety/revenue/learning/execution/infra 중 하나라도 있으면 `docs-only` 금지(가장 위험한 class 채택). 검증기가 이를 강제.

## CRYPTO 추가 검증
- 퀀트 변경: division by zero / NaN / None 비교 / lookahead 직접 확인.
- 진입/청산 변경: long `sl<entry`·`tp1>entry`·`rr>0` (short 반대) 논리 검증.
- IMP 변경: 단일 플래그 ON/OFF 양쪽 동작 테스트.
- 테스트 실행은 Claude 몫(codex는 read-only). `python3 -m pytest tests/ -q` 직접 실행.
