# Session Result — 검토 타이밍 push 알림 (2026-06-10 01:30)

> 주인님 질문: "어차피 데이터 쌓이면 어차피 알림 뜨지않아? … 데이터 쌓이는 동안 할일"
> → 조사 결과 **빈틈 발견**: 데이터 임계 누적 시 대시보드 박스엔 ready 배지가 떴으나
> **텔레그램 push 가 없어** enforce 채점 타이밍을 놓치고 있었다. 그 push 를 구축.

## 1. 빈틈 (조사 사실)
- `crypto_dashboard_state.build_review_queue` 가 10초마다 `data/crypto_dashboard.json`
  `review_queue` 에 트리거별 `ready` 를 기록(IMP-372) → 대시보드 박스엔 표시됨.
- 그러나 `bot.py`/`engine/infra/notify/` 전체 grep 결과 **readiness/enforce 텔레그램 push 0건**.
- 라이브 JSON 확인 시점 **3개 트리거가 이미 ready** 인데 아무 알림 없었음:
  - seq_rr_dynamic_phase2 66/50 ✅
  - seq_floor_revisit 66/40 ✅
  - postexit_drift_enforce 83/30 ✅
  - mfe_enforce_ready 20/30 ❌(미달, 정상)

## 2. 구현 (commit 17c0bef)
- `crypto_dashboard_state.newly_ready_review_items(review_queue, already_alerted)` — 순수
  함수(I/O 0, 단위테스트 대상). ready∧미알림 code 만 반환. 손상 review_queue 안전 degrade.
- `bot._maybe_alert_review_readiness()` — dashboard JSON 의 review_queue 를 읽어 신규 ready
  항목만 1회 push. **fire-once = 디스크 영속 seen-set**(`data/enforce_ready_alerted.json`,
  gitignored). 전송 성공 code 만 기록(실패/bot None → 다음 주기 재시도). throttle
  `CRYPTO_ENFORCE_READY_ALERT_INTERVAL_SEC`(기본 300s)로 10s export 루프 재파싱 방지.
- `_dashboard_export_loop` 에 hook. notification-only·주문/전략 무관·fail-soft(전체 try).
- flag `CRYPTO_ENFORCE_READY_ALERT_ENABLED`(기본 ON).

## 3. 검수 + 라이브 검증
- codex_optional(notification/dashboard, 0 order/risk surface). self-audit: data/ gitignored·
  `.send` 은 heartbeat 동일 contract·단일 caller(throttle global race 0)·atomic 영속 쓰기·
  seen-set 4 trigger 메모리 bound·fail-soft 2중(전체+per-item).
- 회귀 **4402 passed**. 신규 test_review_readiness_alert.py(7) + newly_ready_review_items(4).
- **라이브(PID 72498, 01:37:04)**: Boot audit OK(전 issue 0). 알림 3개 정확 발송
  (`review readiness alert sent: [postexit_drift_enforce, seq_floor_revisit, seq_rr_dynamic_phase2]`),
  mfe(20/30) 제외. seen-set 파일 정확 기록. 다음 cycle 재발송 0(fire-once 확인). 에러 0.

## 4. 정직한 caveat (후속 backlog 후보)
- review_queue 의 `ready` 는 **all-venue total_closed** 기준(IMP-372 설계). 그러나 실제
  enforce 채점의 net-R 은 **paper-clean(reconstructor SSOT)** 필요 → "ready" 가 paper-clean
  n≥30 보다 **먼저** 뜰 수 있음(coarse go-signal). 야간 점검: exit-gate enforce_ready=false
  (paper engine_n max < 30). 즉 **알림 = "가서 보라" 신호**지 "enforce 확정 가능"은 아님.
  → 후속: readiness metric 을 paper-clean 카운트로 정밀화하면 알림이 truly-actionable 시점에
  맞춰짐. (이번 push 는 기존 대시보드 신호를 충실히 미러 — 의미 변경 없이 push 만 추가.)

## 6. WS watchdog 조사 → defer (정직한 결론, 변경 안 함)
"데이터 쌓이는 동안" 후보 1순위였던 WS recv-timeout watchdog 을 read-only 조사한 결과
**이미 다중 완화돼 있어 rushed apply-now 불가**(working 데이터 경로 churn 회피, 0-A):
- `binance_ws_client._stream_loop`: recv timeout 30s→continue 는 정상(조용한 구간 spurious
  reconnect 방지). dead 연결은 라이브러리 ping keepalive(ping_interval=180 + 기본 ping_timeout
  20s)로 ~200s 내 ConnectionClosed→outer except→backoff 재연결.
- **소비자 다중 가드**: ① default authority=`mainnet_public` 이라 WS price 경로 대부분 **우회**
  (REST mainnet 사용, bot.py:1870). ② WS 사용 경로도 `get_mark_price_fresh`/
  `get_last_trade_price_fresh`(max_age 5/10/15s)가 stale 거부→REST fallback. ③ 미가드
  `get_mark_price()`(1875)는 non-default authority(binance_virtual/hybrid)에서만 발화.
- 즉 stale WS = **데이터 손상 아님**(REST 폴백). staleness watchdog 은 per-stream-type 임계
  (illiquid aggtrade 오탐 방지) 설계 필요 + 한계이득 → **designed backlog 로 defer**.
  (개선 여지: ping_interval 180→하향으로 dead 연결 탐지 ~200s→~50s 단축은 1줄·저위험이나
  Binance client-ping rate 검증 후. 아침 검토.)

## 5. 런타임 상태
- 봇 PID **72498**(01:36 재시작), paper, 킬스위치 active:false, scan/monitor 정상, 에러 0.
- git: `feat/decision-feedback-working-memory` 17c0bef. 회귀 4402.
- observe 누적 계속(AB-0025 뉴스 force-refresh·AB-0033 capitulation·exit-vol·regime-fit·반복실수 ledger).
