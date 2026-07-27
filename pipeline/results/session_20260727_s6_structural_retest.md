# session_20260727 — 전담팀 S6: 구조 리테스트 판단층 (3렌즈 반증 → 재설계)

- **커밋**: git log(feat manage S6) · **배포**: 봇 PID 11949 · **4922 passed** · 3채널 S0=0
- **⭐ 이 슬라이스의 교훈(검수 스택의 존재 이유)**: 1차 구현(role-flip broken 쿼리 + 트레일 앵커 추가)은 **프로덕션에서 영구 no-op**이었다 — `build_level_book`이 role을 빌드시점 mark 위치로 배정하므로 "돌파당한 구저항"은 다음 빌드에서 이미 SUPPORT다(설계 ⑧-3의 "생산자 없음" 전제 자체가 코드로 거짓). 수제 픽스처가 생산자-불가능 형상(mark 아래 RESISTANCE)으로 4건의 초록 테스트를 만들어 착시를 완성했고, safety(F1 불변식 사슬)와 quant(공집합 증명)와 grok(half-break)이 각자 다른 각도에서 이를 적발했다. 검수 없었으면 "구현 완료"로 거짓 기록될 뻔한 사례 — 거동 0 슬라이스가 이행 원장에 오르는 것이 정확히 §3-N의 오염이다.
- **재설계 실구현**: ①positional-role 계약 producer-lock 테스트(F1 뿌리 잠금) ②P3 리테스트 = 포지션 뒤 구조 밴드(기존 positional 쿼리 SSOT) + `_structural_retest_hold` 2-닫힌봉 전용 술어(prior 밴드 전체 클리어(최근성 내장) ∧ 딥 후 밴드 위 되마감 — S3b 미러; grok의 half-break·quant의 1-bin 협폭 needle 동시 제거) ③구조-우선 add 밴드(current_stop 위 nextafter 클립 — 06 F3 자기-거부 차단) ④trigger 라벨 실통과-분기 기준(귀인) ⑤아키텍처 census mixed consumer 등재.
- **잔여 등재**: POC가 `nearest_*`에서 도달 불가(role=NODE — 선재 결함, kinds 표기 과장 · 별도 티켓) · 리테스트 분기와 되돌림 캡의 same-tick 정합(quant uncertain — 관측) · 스톱-리테스트존 버퍼 근접(F5 — noise floor가 경계, rung_preserving 미적용은 permission-only 설계 의도, 관측).
- **다음**: S8(선행: `learn/scan_disposition` λ̂ 분모 창-교집합 재정의 — 미봉합 소비=PIT S0) → S9 → S10.
