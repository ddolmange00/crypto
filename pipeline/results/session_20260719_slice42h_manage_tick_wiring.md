---
type: session_result
date: 2026-07-19
slice: 42h (manage service + tick 배선 — 하드 fact 닫힌 루프)
component: 08_manage, 00_app, 06_risk(청산가드), 07_execute(claim 바운드·read model)
tags: [crypto, flow_v3, manage, tick, wiring, crash-safety, double-close]
---

# 슬라이스 42h — 판정 스파인이 루프에 붙다 (하드 fact 닫힌 루프)

## [원인/목표]
42a~42g의 판정 조각 전부가 소비자 0 — exit tick은 기계적 bracket 트리거만 알았다. 42h가 스파인을 run_forever 루프에 배선. 완료 정의 = 42e/f/g가 쌓은 배선 계약 10항 전수 이행 + 설계패스 이중청산 3장치.

## [수정 내용]
- `manage/service.py` 신설(순수): closed-bar 검증→classify(하드 7종)→lifecycle→double-resolve(TP1이면 scale-out fraction geometry 주입)→레인 조립. ADD route = typed defer(42i — 죽은 배선 금지). conviction 중립 주입(생산자=42i, n_groups>0 시 무수정 활성).
- `app/manage_execution.py` 신설: frame 조립(실잔량·평단·레버리지 read model + 06 `projected_liquidation_price` guard(격리 표준식 — 2렌즈 독립 유도 일치·maintenance_amount 생략=양측 보수 확인) + 시나리오 invalidation/TP1(wrong-side면 None abstain)) → 레인 실행(flatten/partial+rearm/degraded-rearm) → 저널.
- `app/ticks.py` manage tick: exit와 **동일 reducer guard+단일 executor+effect-outbox lease 합류**(2렌즈 "실공유" 확정). worker/bootstrap/config 등록(6→7 루프).
- `infra/effect_store.py`: claim-time REDUCE residual 바운드(`reduce_exceeds_open`/`position_not_open` typed denial — 이중청산 belt-and-suspenders) + OpenProtectedPosition read-only 확장(open_quantity·average_entry_price·entry_leverage).
- `manage/ports.py` `leg_id` 필드(갭#1 판정 — 포지션 정체성 frame 소유, intent 빌더 외부 인자 제거).
- **검수 봉합 4건(S1)**: ①**keystone** — closePosition 보호 체결=현재 잔량(실거래소 의미): exit 레인 스냅샷·재무장 주문 모두 실잔량 기준 → TP1 부분청산 후 잔량 STOP 체결불가(grok 실행 재현) 역전 ②**reduce-first 재배열** — supersede 선행이 만들던 crash-window 무방비 고아(quant 추적 입증: 보호 leg 0 포지션은 reader에서 영구 제외) 제거, keystone 덕에 어느 중단점에서도 구 leg가 잔량에 유효한 보호(상태표 무방비 0) ③thin-book 부분체결 = partial 보고+old bracket 유지(거짓 flatten 봉합) ④kill_exit_required = typed `KillExitSource` port(kill.py 확인: exit-요구 axis 실부재 — kill_entries 프록시는 freq-kill 전 포지션 청산 과잉이라 금지, 생산자=42i).
- S2 봉합: TP1 wrong-side abstain·degraded same-stop no_change(매 tick churn 제거)·position_version 명명 상수·TP1 이중 메커니즘(entry full-close TP vs manage partial 경합) 문서화+테스트 lock·rearmed 관측성·reverse-order 이중청산 테스트.

## [영향 범위]
V2 무접촉. entry/exit 파이프라인: exit 레인 보호 수량 소스만 변경(full 포지션에서 거동 동일 — 기존 스위트 무회귀가 증거). soft facts·ADD 실행·LLM(M7) 미배선(42i).

## [검증 결과]
- lead 직접: **1696 passed in 16.47s**(42g 1664 → +32: service 10·claim 3·integration 11·liquidation 8) · safety_invariant(manage+risk+execute+app) **PASS** · manage arch grep 0.
- 2렌즈 REFUTE: **S0=0**. 정확 판정(교차): 청산가 수식 LONG/SHORT 독립 유도 일치·직렬화 실공유·claim 바운드 join-key·residual 실재조회. S1 4건(위 봉합) + S2 다수 — 전부 봉합/typed seam화. grok "커밋 보류" → 봉합 후 해소, quant "GO".
- 이중청산 양방향: exit-먼저(reader 제외)·manage-먼저(취소 leg 재트리거 0) 테스트 고정. crash 중단점별(reduce 전/후·rearm 전/후·supersede 전/후) 무방비 0+수렴 테스트.

## [남은 위험 요소 — 42i 이관 원장]
①ADD 실행(P5 soft fact 생산자+06 R4'' 소비 배선+42g 3계약 이행) ②soft fact classifier(TREND_ALIVE 등 — runner 트레일 실발화 전제) ③conviction 6그룹 증거 생산자 ④runner TP 재무장+entry TP leg 소유권 판정(TP1 이중 메커니즘 해소) ⑤kill_exit 생산자(R2 확장) ⑥position_version 소스 ⑦repeated-TP1 스냅샷 간 멱등 ⑧X7 잔량 재체결. 42j = MF6 충돌 매트릭스(degraded×kill 포함)+CANCEL_RESTING 빌더.
