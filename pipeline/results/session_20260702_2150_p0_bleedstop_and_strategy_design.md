# 세션 결과 — P0 지혈 실행 + P1 전략층 설계 (2026-07-02 저녁)

> 선행 = 냉정진단(`session_20260702_2117_trading_system_cold_audit.md`). 대표님 승인("전략 설계 부재 동의,
> 최적화 필요") → P0 지혈 즉시 실행 + P1 전략층 설계 문서. TrendPhase S2 소비는 다음 슬라이스(명시 경계).

## P0 지혈 — 실행 완료

1. **fade 엔진 격리 집행** — `FearGreedExtreme`·`LongShortRatioExtreme`·`MaxPainPin` →
   lifecycle **EXPERIMENTAL**(평가+shadow 유지, 실발주만 차단. DISABLED가 아닌 이유: 과거 결론이
   "격리 + LSR 포켓 보존 observe"). `data/learning/engine_lifecycle.json` 영속 확인.
   사전 검증: 스크래치 lifecycle 경로에서 active_subset/partition 키 = suffix-strip 논리명임을 프로브로
   확정(풀 클래스명은 매칭 안 됨 — 첫 프로브 실패가 잡아낸 함정).
2. **enqueue block 사유 계측** (병목 1위 75% 블랙박스 해소) — `build_zone_scenario`에 `block_reason`
   out-param(관측 전용, 로직 무영향) + 19개 사유 라벨(side_invalid/engine_empty/style_unknown/mark_invalid/
   sr_map_missing/no_target_zone/straddle/**born_pct**/atr_invalid/coords_invalid/coord_invariant(+leg2)/
   min_sl_distance/**room_insufficient**/**rr_poor**), 디스패처 관통, `maybe_enqueue_scenario`가
   `record_funnel(..., reason=)`로 기록(기존 reason kwarg 재사용). 구계약 호환(미전달 호출부 무영향) 스모크 확인.
3. **vol_state 주석-코드 모순 해소** — threshold_resolver.py L77 "cohort 전 default OFF" 주석이 stale
   (실제 의도 = default ON, explicit OFF=rollback, 2026-06-23 dormant-flag 도리). 주석을 사실로 정정 +
   `CRYPTO_VOL_STATE_ENABLED` ENV_FLAGS_HISTORY 소급 등재. **동작 무변경**(클램프 존재 확인).
4. **healthcheck cron 경로 수정** — `scripts/cryptobot_healthcheck.py`(부재) → `scripts/ops/…`(실존,
   --help 동작 확인). 5분마다 실패하던 좀비 감지 복구.
5. **문서 드리프트 정정** — CLAUDE.md·ENV_FLAGS_HISTORY의 SEQ_LIVE_RR_MIN 1.5→1.3(코드 SSOT 정합),
   SYSTEM_FLOW_MAP "★0-fill 직결 갭 2개" → P1a 해소 사실 반영(42 fill 실증 병기),
   scan.py 자기진화 스케줄러 주석 stale(.env=0) → 실측(.env=1, WFA kept=0으로 no-op) 정정.

## P1 — 전략층 설계 (SSOT 신설)

`flow/STRATEGY_LAYER_DESIGN.md` — C안(StrategySpec 선언 레지스트리) 확정:
- 계약: strategy_id/engines/regime_condition/style/entry_condition/gate_overrides/sizing/manage/
  **enabled=False(default-OFF 규약)**/stage(shadow→live)/priority.
- 불변 3규약: env 플래그 신설 금지(trading_modes override rule 재사용) · 주문 단일경로 무접촉 ·
  섀도우 검증 = paired_challenger+EXPERIMENTAL 재사용.
- 초기 로스터: 전략A(순국면 눌림목 스윙, QUEUE_PULLBACK만) · 전략B(추세초입 breakout) ·
  전략Z(fade 격리 번들 — 오늘 lifecycle 집행분 승계).
- 구현 슬라이스 S1~S6 + parity 강제(전략 전부 OFF = 현행 byte-identical).

## 검증

- 관련 테스트(zone_scenario/scenario_queue/funnel/enqueue) 119건 PASS · py_compile 전건 OK ·
  block_reason 스모크(사유 캡처+구계약 호환) PASS · **전체 pytest 전건 PASS (EXIT=0, 5,813+)**.
- 코드 변경 = zone_scenario.py(계측)·pipeline.py(계측)·threshold_resolver.py(주석)·scan.py(주석) —
  게이트/좌표/사이징 로직 무변경. lifecycle은 데이터 파일(코드 아님).

## 다음 슬라이스 (우선순위)

1. **TrendPhase S2 소비**(dip-long 억제 — HARD_SL −49.5R 직격, 설계 완료 상태) — review_priority 최중검수.
2. 전략층 S1(StrategySpec 선언) → S2(scan resolve+태깅).
3. 봇 재가동 후 enqueue 사유 분포 첫 수확(born_pct vs room vs rr 지배 판정) → 전략 regime_condition 수치에 입력.
