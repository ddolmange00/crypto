# session_20260727 — 전담팀 S5-b: 계획 유닛 라쳇 blended-base

- **커밋**: git log 참조(feat manage S5-b) · **배포**: 봇 PID 86368 · **4917 passed**
- **원인**: F5 부작용 — 계획 add 1회 체결 → `has_filled_add` 영구 abstain → SIGNAL_DECAY가 그 포지션 잔여 생애 전체에서 사망(§1.7-b 절벽).
- **수정**: `filled_add_quantity` SUM(rung_ids 술어 동일) → `ratchet_base_quantity`(base=initial+계획체결합, classifier·service 단일 헬퍼) → 라쳇 재개. 구 REFUTE-C 가드는 미귀속 수량으로 협소화 + understated-base belt.
- **검증**: 3채널(safety·quant opus+grok) S0/S1=0 — 공격 6축(add-leg 덤프·R앵커 단위·코호트·레인 이원화·watermark·zero-fill) 전부 반박 실패. 수치 잠금 테스트 7종.
- **잔여 등재**: ①재진입 화신 스코프 — 종단 계약("닫힌 position_id 재개방 불가, 새 진입=새 leg" — manage_execution reverse-sweep 문서화)이 봉인, 가정 명시 ②add 누적 시 per-unit R 게이트가 현금 반납에 비스케일(charter.add_total_risk_r 미구현 — S5 잔여로 이월) ③denied-reduce 반복 시 트레일 억제(선재 클래스, 페이퍼 관측 항목) ④entry 요청량 vs 체결량 혼합 base(보수 방향, 문서화 완료).
- **다음**: S6(구조 앵커 생산자 + P3) → S8(선행: λ̂ 분모 창-교집합).
