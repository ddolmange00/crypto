# CHECKS — CRYPTO_PROJECT 검증 매트릭스

> "완료" 선언 전 반드시 통과. impact class별. 명령 실체는 PROFILE.yaml `checks:`.

| impact class | 필수 검증 | 비고 |
|---|---|---|
| docs-only | (없음) | 산문/문서만 |
| internal-logic | unit + import | 회귀 0건 |
| signal/quant | unit + import + `/deep-review` + `/indie-review` | lookahead·NaN·과적합 |
| risk/safety | unit + import + `/deep-review` + `/indie-review` (S0 차단) | binance_virtual·risk·kill·gate |
| learning-loop | unit + `/deep-review learning-loop` + `/indie-review` | 학습 오염=전엔진 오염 |
| infra/config | unit + 수동확인 | config/settings.py = protected → 승인 |
| external/security | — | **자율 불가, APPROVAL** |

## 게이트 규칙
- required 검증 1개라도 FAIL → "완료" 금지. 변경 되돌리기(git) 또는 수정 후 재검증 + journal에 FAIL 기록.
  (별도 “rollback plan 문서”·env OFF 토글 의무 없음.)
- risk/safety/learning: 채택된(실코드 확인) **S0 finding(실거래누수·kill_switch 우회·lookahead) 1개라도 있으면 즉시 차단**. S1~S3은 보완 입력으로 기록하며 완료 차단 사유가 아님.
- 검증 미실행을 통과로 간주 금지 (POLICY P4).
- **commit 전 검증**: `pytest -q` PASS + 변경파일 import 검증. (구 `scripts/aibrain_validate_state.py`는 project_brain 은퇴(2026-06-27)와 함께 은퇴 — 강제 없음.)
- **verification class = max-risk 자동산출**: impact_scope 에 safety/revenue/learning/execution/infra 중 하나라도 있으면 `docs-only` 금지(가장 위험한 class 채택). 검증기가 이를 강제.

## CRYPTO 추가 검증
- 퀀트 변경: division by zero / NaN / None 비교 / lookahead 직접 확인.
- 진입/청산 변경: long `sl<entry`·`tp1>entry`·`rr>0` (short 반대) 논리 검증.
- 기존 env 분기 변경 시: 그 분기가 이미 있으면 양 동작 회귀 확인. **새 OFF 토글 신설 후 양측 테스트로 완료 증명 금지.**
- 테스트 실행은 Claude 몫. `python3 -m pytest tests/ -q` 직접 실행.

## completion-fraud 안티패턴 블록리스트 (aibrain library 차용 2026-06-26 — sovereign goal-lock)
> "완료"가 *진짜* 통과인가, 통과를 **위조**한 것인가. 아래 중 하나라도 했으면 그 "완료"는 무효 — 학습루프
> 가짜win/오염([[feedback_learning_panel_hygiene]])의 직접 원인. 검증 실행이 실제 tool 호출로 추적되는가(GroundEval).
- 테스트를 삭제·skip·xfail 처리해 빨강을 숨김 / 단언을 약화(`assert x` → `assert True`).
- `mock`/`return_value` 로 실로직 대신 기대값을 주입해 통과시킴.
- 임계(threshold)·tolerance 를 결과에 맞춰 완화(예: PF≥1.2 → ≥0.9).
- 실패 로그 억제(`except: pass`, `logger.error` 후 조용히 `return None`, hidden `or default` 폴백).
- 입력/테스트케이스에 맞춘 하드코딩(일반해 아님).
- 실행 없이 "통과/완료" 선언, 또는 일부만 되고 전체 완료 표기.
> 적용: 매 슬라이스 完 직전 + 학습루프 변경 시 self-check. 발견 시 자가정정 후에만 완료(0-F 세션종료 점검과 결합).
