---
description: CRYPTO_PROJECT /goal 실행 계약을 만든 뒤 진행한다. 인자=대표님 목표 또는 작업 설명
---

# CRYPTO_PROJECT `/goal`

`/goal`은 이 프로젝트에서 단순 계획 명령이 아니라 **검증 가능한 실행 계약**이다.
대표님 요청을 바로 좁은 예시 구현으로 줄이지 말고, 먼저 아래 Goal Contract를 만든 뒤
`AGENTS.md`, `aibrain/`, active Phase board, 안전 경계 안에서 실행한다.

## 입력

$ARGUMENTS

비어 있으면 대표님에게 목표를 다시 달라고 짧게 요청한다.

## 1. Goal Contract 먼저 작성

한국어로 짧게 작성한다. `/goal` 명령문을 따로 복사해야 하는 상황이면 prefix는 반드시 `/goal`로 둔다.

필수 항목:

1. **목표 결과**: 활동이 아니라 끝났을 때 사실로 확인 가능한 상태.
2. **검증**: 실행할 명령, 로그, 스크린샷, 파일, 리포트, runtime evidence.
3. **제약**: 바꾸면 안 되는 동작, 공개 계약, 데이터 형식, 안전 정책.
4. **경계**: 허용 파일/디렉터리와 금지 파일/디렉터리.
5. **반복 전략**: 한 번에 한 초점, 실패 후 로그/테스트/문서 등 새 증거를 보고 조정.
6. **완료 조건**: 어떤 증거가 있으면 멈출 수 있는지.
7. **일시정지 조건**: 대표님 결정, credentials, `.env`, paid service, destructive action,
   live/mainnet order, scope conflict, 같은 blocker 3연속 반복.
8. **증거 기록**: 의미 있는 작업이면 `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md`.

## 2. CRYPTO_PROJECT 고정 제약

- 대표님 호칭은 항상 `대표님`.
- 예시는 의도 설명용 샘플이다. 명시적으로 "이 예시만"이 아니면 큰 틀, 계층, 공통 계약부터 잡는다.
- 전략은 주문 실행기가 아니라 Thesis 참고 의견 생산자다.
- 주문 경로는 `Observe -> Scenario -> Thesis -> RiskGate -> Execution -> Manage` 단일 경로다.
- Binance mainnet/live 주문, 실계좌 발주, risk gate/kill switch/duplicate guard 우회는 금지.
- `.env`, credentials, external-service auth, Notion publish, runtime collector start, live execution, dependency install은 명시 승인 없이는 하지 않는다.
- Phase/status 주장은 `pipeline/improvements/PHASE_STATUS.md`와 실제 검증 결과에 근거한다.

## 3. Bootstrap / Discovery

작업 전 아래를 확인한다.

- `AGENTS.md`
- `aibrain/CHARTER.md`
- `aibrain/MISSION.md`
- `aibrain/AUTHORITY.md`
- `aibrain/state/STATUS.md`
- 최신 관련 `aibrain/state/JOURNAL/`
- `pipeline/improvements/PHASE_STATUS.md`
- 최신 관련 `pipeline/results/session_*`

파일 범위가 명확하면 다음을 사용한다.

```bash
python3 scripts/task_packet.py --goal "<대표님 목표>" --paths <files...>
```

파일 범위가 불명확하면 먼저 read-only mapping을 수행하고, target files를 좁힌 뒤 task packet을 만든다.

## 4. 실행 정책

- 목표가 충분히 명확하고 저위험이면 묻지 말고 진행한다.
- 비용, 위험, 소유권, 제품 방향, 외부 권한이 바뀌는 선택지는 2-3개 선택지로 짧게 묻는다.
- 같은 실패를 반복하지 않는다. 같은 blocker가 3번 연속이면 `blocked`로 보고한다.
- 완료 전에는 `verification-before-completion` 원칙을 적용해 방금 실행한 검증 결과만 말한다.

## 5. 최소 Goal Contract 출력 형태

```text
목표 결과:
검증:
제약:
경계:
반복 전략:
완료 조건:
일시정지 조건:
증거 기록:
```

이 계약을 작성한 뒤, pause 조건이 없으면 실행한다.
