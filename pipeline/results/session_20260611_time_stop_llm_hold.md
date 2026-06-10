# 세션 결과 — 시간청산 임박 LLM 홀딩 트리거 + EXTEND_HORIZON enum S1 교정 (2026-06-11)

## 발단: 주인님 의문
"시간청산 후 같은 포지션 재진입(수수료 두배) 손실. LLM이 시간청산 임박 시 상황 보고 계속 홀딩 결정 못 내리나?"

## 진단 (실코드)
두 갭 확인:
- **갭①**: 시간청산은 결정론 monitor 루프에서 닫히고 LLM은 비동기·지연 → 청산 임박 시점에 LLM이 개입 못 함. `CRYPTO_LLM_EXIT_SANITY_ENABLED=0`(동기 LLM 거부 게이트 OFF). 단 결정론 adaptive_time_stop은 이미 추세 winner를 연장(default enforce).
- **갭②**: `signal_cooldown`(재진입 방지) 코드는 있으나 진입 경로 미배선(소비자 0) → 청산 후 즉시 재진입 = 이중수수료. (별건으로 남김.)

주인님 선택 = **갭① (LLM 홀딩 개입)**.

## 구현 (갭①, 커밋 0d88e70→d4cae33→55bdf22)
- `orchestrator.propose_position_action`에 **`time_stop_imminent` 트리거** — 보유가 `resolve_max_hold`의 frac(0.8) 이상이면 결정론 청산 *전에* LLM 선제 리뷰. 단독으로 trigger threshold(70) 교차 = 청산 전 리뷰 보장. LLM이 EXTEND_HORIZON(swing 승격→max_hold 60→1440분)으로 상황 판단 홀딩.
- **주인님 교정 반영(d4cae33)**: 처음 r_floor=0(비손실만 트리거)로 했으나 주인님이 "물렸다가 반등 직전 시간청산이 최악 → loser가 가장 봐야 할 케이스"로 교정. **loser 제외 가드 제거 → 손실/이익 무관 전 포지션 트리거.** "손실 버티기 금지"는 제외가 아니라 3중 바운드(①SL 활성=하방 bounded ②no-retreat=SL 후퇴 불가 ③swing 천장 1440)로 보장.

## deep-review (order-path) → 진짜 S1 적발·교정 (55bdf22)
deep-review가 코드 변경(d4cae33)을 감지해 r_floor 관련 finding을 stale로 정확히 기각(harness refute 작동). 핵심 발견:
- **[S1] EXTEND_HORIZON/DOWNGRADE_HORIZON trade_style enum 오염** (기존 버그, 내 변경이 노출↑): `position.trade_style = "swing"`(raw str) → Position enum 불변식 우회로 깨짐. `==`비교는 우연히 True(time-stop 멀쩡)지만 **.value가 None** → 청산 학습레코드(position_monitor:1482)에서 trade_style=None 유실 → per-style 귀속 오염(learning_loop §6). **ground-truth로 실증 확정.** 교정: `TradeStyle.SWING/SCALP` enum(canonical writer 정합). 신규 2테스트(실 Position enum 보존).
- [S2] loser 연장 = **주인님 교정대로 by-design**(SL+no-retreat+swing천장 바운드) → 가드 재추가 거부.
- time_stop_imminent 가중치 60→70(동적 하향 margin).

## 검증
- 전체 회귀 exit 0, safety PASS. 봇 재기동(PID 23802, paper, AI Native hook ON) — 트리거 라이브.

## 다음
- 갭② `signal_cooldown` 배선(재진입 이중수수료 직접 수정) — 별건, 주인님 결정 시.
- Codex 복구(9:26): 시간청산 트리거 + trade_style S1 confirmatory(learning_loop/exit codex_required).
- 관측: 포지션 보유 시 `time_stop_imminent` 트리거 발화 + LLM EXTEND_HORIZON 결정 로그.
