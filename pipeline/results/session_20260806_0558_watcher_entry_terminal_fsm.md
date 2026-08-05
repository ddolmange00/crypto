# 2026-08-06 watcher post-intent FSM / entry terminal 경합 봉합

## 판정

- **완료:** watcher가 INTENT_EMITTED~CANCEL_PENDING의 closed-bar INVALIDATED를 생산하고,
  post-intent 상태에 trigger `max_wait_seconds`를 재사용하지 않는다.
- **완료:** ENTRY claim, 최초 passive accept, taker fill/fallback이 shared SQLite transaction 안에서
  owning leg terminal을 재검한다. 이미 accept된 maker tape fill만 경제사실로 보존하며, 기록 직후
  partial protection을 먼저 arm한다.
- **완료:** L4 mark-window semantic key 정정 + legacy durable key alias/restart, CANCEL_PENDING partial
  sticky reducer, TTL reaper의 기존 terminal cause 보존.
- **미완료 유지:** 06/07 결과→EntryEvent production adapter, invalidation scenario-level timeframe,
  I10a CaptureCompletenessManifest/cross-WAL/disk-full·journal/out-of-order/backup manifest. 따라서
  P2-M10 umbrella 전체 완료가 아니다.

## 근본 원인과 봉합

1. watcher의 초기 state gate가 FSM reducer보다 좁아 intent 이후 closed-bar terminal producer가
   사라졌다. terminal 평가와 trigger 생산 gate를 분리했다.
2. order lane의 사전 `read_leg`와 claim/accept/fill commit 사이에 writer 경합창이 있었다. 각 위험증가
   commit transaction이 terminal authority를 다시 읽도록 했다.
3. passive row 존재만으로 모든 fill을 면제하면 taker fallback도 terminal을 우회한다. 예외를
   `liquidity_role=maker`인 이미 accept된 경제사실로만 좁혔다.
4. partial tape fill과 cancel/invalidation이 같은 tick에 오면 다음 tick까지 protection debt가 남았다.
   delta commit 직후 모든 branch보다 먼저 interim STOP을 arm한다.

## 검증 증거

- `PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` — **100%, exit 0**.
- 영향 10-suite 확대군 — **100%, exit 0**.
- `git diff --check` — exit 0.
- `python3 -m compileall -q 00_auto_trade/src/auto_trade` — exit 0.
- 변경 scope의 주문/서명/private endpoint 문자열 scan — 신규 capability 0.

핵심 회귀는 real app/watch store producer, stale-read→claim, claim→taker fill, claim→passive accept,
passive accepted maker fill 보호, terminal→taker fallback 차단, fresh-handle restart, legacy L4 key
store restart+production registry를 포함한다.

## 독립 검수 disposition

- `maker_safety_audit` (order/race/safety): 초기 S1 3건(TOCTOU, post-intent trigger TTL 오용,
  partial 보호 지연) 및 후속 S1/S2/S3(taker fallback carve-out, accept replay, telemetry)을 채택·봉합.
  최종 재검수 S0~S3 신규 finding 0, ACCEPT.
- `maker_qa_audit` (producer/consumer/completeness): real app/watch E2E, L4 restart E2E, 문서 drift를
  채택·봉합. production 06/07→EntryEvent adapter 부재는 미완료로 유지.
- `maker_resolution_tests` (restart/fault matrix): restart와 원자 postcondition 보강 채택. I10a 및
  P2-M10 umbrella 완료 확대는 기각.
- local `deepseek-r1:7b` indie-review: wrapper prompt가 모델 4096-token context를 초과해 실행 전
  HTTP 400. 완료 검수로 계산하지 않음.
- Grok review: 지정 production scope를 읽는 단계까지 진행했으나 최종 finding 없이 정지해 중단.
  완료 검수로 계산하지 않음. 이전 Grok 무출력 호출도 동일하게 미채택.

## 실행 경계

- bot/runtime 시작·재시작 없음.
- `.env`/dependency/credential 변경 없음.
- mainnet 주문·서명·private endpoint 없음; paper-shadow SQLite/effect projection만 변경.
- 사용자 소유 untracked `docs/hardware/`는 수정·커밋 대상에서 제외.
