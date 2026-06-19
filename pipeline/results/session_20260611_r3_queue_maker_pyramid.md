# 세션 결과 — R3 나머지(②QUEUE 실큐·③maker·⑤추매) + Understand/deep-review 워크플로 (2026-06-11)

> Ultracode 모드. 구현 전 Understand 워크플로(5 에이전트)로 정밀 ground-truth → 구현 → deep-review 검증.

## 1. Understand 워크플로 (wevvu9koj) — 구현 전 정밀 매핑

3 기능 readers + 공유 인프라 reader + 종합. 핵심 발견:
- **③ maker = paper에서 구조적 불가**: paper_broker 가 post_only 미독(grep 0)·LIMIT=IOC(cross 즉시/no-cross REJECTED)·LIMIT default OFF + pending_maker lifecycle 데몬이 `broker._client` 부재로 paper self-skip(bot.py:3943). resting maker = binance_virtual 전용. → paper서 maker 켜기 = "fee-bps 절감 가정 주입 이상 무의미"(maker fill study 결론과 정합).
- **② QUEUE = paper-safe in-process 큐로 가능**: mark=mainnet 실값으로 풀백 target 직접 판정 → MARKET 진입 경로는 회계·학습 유효. 거래소 resting-limit lifecycle 재사용은 paper 불가(패턴만 차용).
- **⑤ 추매**: 권고 절반(monitor default-off 게이트) 이미 충족, 단일화만 미해결. 둘 다 ADDON OFF라 실위험 0이나 데이터도 미수집.

종합 판정: 이번 세션 = ② observe 풀백큐, defer ③(paper 불가+Codex)·⑤(ADDON OFF+S1).

## 2. ② QUEUE_PULLBACK in-process 풀백 대기큐 구현 (커밋 60ff507)

- `engine/execute/execution/pullback_queue.py`: QUEUE_PULLBACK 신호를 JSON 영속 큐 기록 + watcher(evaluate_pass)가 현재 mark 로 판정. target=신호 geometry 기반(entry 에서 stop 방향 k×R 되돌림, 직관 하드코딩 금지).
- executor.py SEQ 블록: seq_mode==QUEUE_PULLBACK 시 enqueue(observe — 진입흐름 무변경, fail-soft).
- bot.py: 스캔말미 `_maybe_pullback_queue_pass` watcher → journal `pullback_queue_observe`(fail-soft).
- observe = journal-only, default OFF. 8 신규 테스트.

## 3. deep-review (wkikwulbv, order-path, 19 confirmed/4 refuted) → 측정무결성 4결함 교정 (커밋 b453c06)

deep-review 가 RISK=0(observe-only)이나 **코호트 무결성 결함**(feature 의 핵심 산출물) 적발:
- **crash→reached 오라벨(최고위험)**: 롱이 stop 아래 폭락(최대손실)해도 reached=mark<=target 라 '더 좋은 진입기회'로 집계 → enforce 시 폭락을 호기로 오인. 교정: **stop 돌파=invalidated 신규 outcome**, reached=stop<mark<=target(건강한 풀백 zone)로 한정.
- TTL mark-부재 무한증식 → TTL 을 mark 이전 검사 + corrupt-ts evict.
- save 실패 이중카운트 → _save→bool, 실패 시 outcome 미커밋.
- cross-process lost-update → fcntl.flock(maker_order_registry SSOT 정합).
- malformed-SL abs() 흡수 → side-aware None. symbol 정규화.
- 5 신규 회귀 테스트. 전체 회귀 exit 0, S0/S1=0.

## 4. 활성화 + 검증
- `.env CRYPTO_PULLBACK_QUEUE_ENABLED=1` + 봇 재기동(PID 10272, paper). observe 수집 개시. 에러 0.
- ①SEQ 부활도 동 세션 이전 단계서 side-blind 교정 완료(커밋 950a11e+d5c2b21).

## 5. defer 정직 기록
- **③ maker 실발주**: paper 구조적 불가(실증). maker_shadow(bot.py:2210, default ON)가 paper 의 올바른 측정 도구. 실발주는 testnet GTX + INTENT_MAKER_ENTRY submit 배선 1개(인프라 100% 완성) + order_execution/broker_adapter S1 → Codex 필요. **별 트랙**.
- **⑤ 추매 단일화**: monitor %-경로 → evaluate_addon(R-기반) 위임 방향 명확하나, ADDON OFF라 observe 데이터 미수집 + enforce=SL raise 부호 S1 → Codex 필요. ADDON observe 배포가 선행돼야 가치.

## 6. ②enforce 선결 — EV 판정 파이프라인 구축 (커밋 e76c164)

코호트 수집 → '풀백 대기가 +EV 인가' 판정 도구 완성:
- **decision_id forward-join**: pullback 레코드+outcome 에 decision_id enrich(executor 가 signal.decision_id 전달). reconstruct_positions 의 opener_id → trade_log decision_id 환원으로 **즉시진입(data_gen) 트레이드 net-R 와 join**(paper 79 decision 가용 확인).
- **EV 프레임** (`scripts/analyze_pullback_queue.py`): enforce('풀백 대기') vs baseline('즉시 진입') per-signal delta —
  - reached → target 에서 진입: enforce_R = net-R + geometry 변환((exit−target)/(target−stop)). delta = enforce_R − baseline_R.
  - invalidated/runaway/expired → 진입 안 함: delta = −baseline_R (손실회피 +, 놓침 −).
  - 총 EV delta>0 이면 풀백 대기 enforce 가 +EV.
- **enforce 게이트**: n≥30 + join coverage≥0.5 + EV≠0 (feedback_trading_algo_vetting 즉흥 enforce 금지 준수).
- 신규 7테스트(geometry long/short·EV delta 수학·게이트·빈 journal). 전체 회귀 exit 0.
- **현재 상태**: n=1(insufficient)·enforce_ready=False. 봇(PID 13026, decision_id enrich 라이브) 가동하며 누적.

모니터: `python3 scripts/analyze_pullback_queue.py [--json]`. enforce_ready=true 도달 + EV>0 시 → Codex(/codex-safety, 재진입 게이트 재주행 S1 설계) 후 enforce 승격.

## 7. 다음
- ②enforce: 코호트 누적 → analyzer enforce_ready 도달 판정 → Codex 후 재진입 enforce 설계.
- Codex 복구(9:26): ①②codex_required confirmatory + ③maker(testnet)·⑤추매 enforce.
