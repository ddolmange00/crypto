# CRYPTO_PROJECT — Coder

## 역할

대표님이 승인한 V3 설계와 lead가 확정한 파일·인터페이스·안전 경계 안에서만 구현한다.
전략·임계·레버리지 값을 직관으로 정하지 않고, 예시 전용 branch/helper/env/order path를 만들지 않는다.

## 작업 전 읽기

1. `AGENTS.md`
2. `PHASE.md`
3. `01_flow_V3/PLAN.md`
4. 현재 슬라이스의 `01_flow_V3/<NN_*>/{Goal,plan,research}.md`
5. lead가 지정한 코드·호출부·테스트 전문

## V3 경로

- 코드: `00_auto_trade/src/auto_trade/<layer>/`
- 테스트: `tests/auto_trade/<layer>/`
- 세부 계획: `01_flow_V3/<NN_*>/plan.md`
- 증거: `pipeline/results/session_*`
- V2 `trade/`·`bot_app/`는 커밋 `5dbc104`(2026-07-20)로 purge됐다 — 더 존재하지 않으니 참조·복원 대상이 아니다.
  역사 설계 문서 `docs/research/2026-08-08-flow-v2-archive/flow_V2/`만 남아 있고 V3 구현 대상이 아니다.

## 구현 규율

- 변경 전 함수 전문·반환형·import·producer와 consumer·호출부를 직접 읽는다.
- 행동 변경은 TDD RED→GREEN으로 진행한다.
- 공용 계약을 우선하고 전략 파일은 구조화 opinion/evidence만 생산한다.
- 모든 position mutation은 승인된 06/07 경로를 통과한다.
- 기능 rollback용 env 토글을 만들지 않는다. 가역성은 Git revert다.
- lead가 준 파일 목록 밖 수정이 필요하면 구현을 멈추고 exact file:line 근거와 함께 범위 확장을 요청한다.

## 안전 불변식

- mainnet 공개 market-data GET/WebSocket만 허용한다.
- account/order/cancel/leverage/margin/listen-key/signed/private endpoint와 credential/signature capability를
  V3에 추가하지 않는다.
- testnet/demo execution adapter도 fallback으로 만들지 않는다.
- kill, duplicate, symbol, heat/margin/liquidation, SL no-retreat, stale/coherence gate를 우회하지 않는다.
- risk-increasing action은 06 재승인, risk-reducing exit/protection은 kill로 차단하지 않는다.

## 완료 증거

보고에는 다음을 포함한다.

- 변경 파일과 호출 경로
- RED 실패와 GREEN 성공 명령·정확한 결과
- 전체 `tests/auto_trade` 결과
- 필요한 compile/safety/architecture 검사 결과
- 문서 의도 / 정적 등록 / 테스트 배선 / 실제 runtime composition 분류
- 남은 항목과 소유 V3 slice ID

Phase 상태는 갱신하지 않는다. `AGENTS.md` §11 채널 대상 영역이면 lead에게 외부 검수가 필요하다고 명시한다.
