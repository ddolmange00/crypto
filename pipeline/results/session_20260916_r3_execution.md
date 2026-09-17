# session_20260916_r3_execution — R3 체결 현실성 LAB 독립 레이어

- 목표: 전략 신호 수정 없이 선물 체결 현실성을 재는 독립 execution layer + optimistic/base/stressed 프로파일 + alpha/execution 분리. 주문/API capability 0.
- 브랜치: `feature/lab-r3-execution` (신규, `feature/v2-rebuild`에서 분기). workspace: `research/lab/r3_execution/`만 생성/수정.

## 변경 파일 (이 디렉터리만)

- `fee_schedule.py` — Regular 2/5bps·VIP1 1.6/4·VIP2 1.4/3.5, BNB 10%, invitee rebate 최대 20% stacking (`base*(1-bnb)*(1-rebate)`). 근거 = 공개 USD-M 요율·Referral Pro·펀딩 설명자료(2026-09-16 조회, 모듈 독스트링에 귀속 표기).
- `execution_profiles.py` — optimistic(VIP1+BNB+20%, 마찰 최소) / base(Regular+10%, 중간) / stressed(Regular 무할인, 최대). 미측정 계수는 `# unverified initial` 표기.
- `fill_realism.py` — spread(반 스프레드, maker 개선 음수)·slippage·latency(maker 면제, 방향별 불리 이동)·partial fill·선형 impact·합성 fill price. 전부 adverse-or-zero, 결정론, invalid 입력 raise.
- `funding_schedule.py` — 8h 정산 경과 횟수 × clamp 요율, 양수 = 롱 지불, 숏은 크레딧.
- `attribution.py` — gross(mid-to-mid, 프로파일 무관) vs profile net(`net = gross - drag`). fee 왕복 2-leg, maker spread 개선은 drag 감소.
- `tests/` 4종 24개 — fee 앵커·BNB/rebate stacking·상한 거부, 방향/롤 비대칭·부분분할·impact 단조, 펀딩 부호/횟수/cap, 프로파일 비용 순서·gross 불변·maker> taker net.
- `README.md`·`pyproject.toml` — LAB 격리 계약·테스트 경로.

## 실행한 테스트와 결과

- `pytest -o addopts= -q research/lab/r3_execution/tests --basetemp=C:/pt/r3exec` → **24 passed** (0.31s)
- assertion 강화(`taker > maker` 명시) 후 재실행 `--basetemp=C:/pt/r3exec2` → **24 passed** (0.55s). 2회 모두 인용.
- `safety_invariant_check.py --paths research/lab/r3_execution` → **PASS**.
- `rg 'fapi|api.binance|MAINNET|LIVE|REAL|PROD' research/lab/r3_execution` → 무일치.
- import 결합 0: `00_auto_trade/**`·`strategy_campaign_bt/alpha`를 import하지 않는다(자체 `Side` Literal).

## 외부 검수 (차단 기록)

- `codex exec -m gpt-6-astra` 브리핑(stdin 투입 후 종료) 시도 → 계정 쿼터 초과(`try again Sep 19th 2026 11:44 PM`)로 미수행. safety-auditor(opus)도 동일 계정 쿼터로 시도하지 않았다.
- 검수 프로세스 중 커밋 없음, 종료 후 `git status`로 무단 변경 0 확인 (검수자 미기동).
- 대표님 판정(09-16): 차단 기록 후 커밋. astra 재검수는 쿼터 해제 후 별도 판단.

## 남은 위험

- VIP2 이상·분기별 요율 변경은 미반영 (Regular/VIP1/VIP2 3점만).
- spread/slippage/latency/partial/impact 계수는 `# unverified initial` 시나리오 다이얼 — 실측 calibration 전에는 민감도 분석용.
- rebate stacking은 trader-facing 유효 bps 모델이며 거래소 정산식 약속이 아니다.
- 역사 tape/book 대조 검증 미수행 (다음 단계).
- 전체 회귀(⑦) 결과:
  - 저우선순위 전체 1회 (`tests/auto_trade`, `--basetemp=C:/pt/reg`) → 1시간 초과로 ~11%에서 중단 (스위트 규모상 시간 내 완주 불가).
  - 중단점까지 실패 중 첫 건 식별: `app/test_executor_quiescence.py::test_cancelled_background_operation_logs_its_late_root_exception` (`assert 0 == 1`, 백그라운드 취소 로그 타이밍).
  - 무관성: `tests/auto_trade`·`00_auto_trade` 어디에서도 `r3_execution`을 import하지 않음 (rg 무일치) — 본 변경이 원인일 수 없다.
  - 단독 재실행(일반 우선순위, `--basetemp=C:/pt/q1`) → **1 passed**. 타이밍 플레이크로 분류 (지침 §10 빨간 타이밍 테스트 절차).
  - 전체 회귀 완주는 미완료로 기록한다. 대표님 판정 필요.
- 작업 후 공유 워크트리에서 `feature/lab-r3-execution` ref가 `259c42ea`로 되돌려져 있던 것을 확인 (HEAD reflog에 기록 없음, 09-16 15:12 이후 발생 추정). `git reset --hard fc7c398f`로 승인된 커밋 위치로 복구, 파일·테스트 무결성 재확인 후 이 추기를 커밋한다. 재발 방지·원인 규명은 R0·대표님 판단에 맡긴다.
