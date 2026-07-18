---
type: task
status: active
updated: 2026-07-18
component: 07_execute
tags: [crypto, flow_v3, stage2, slice26, X7, passive-fill, dispatch-brief]
---

# 슬라이스 브리프 — X7 shadow passive fill (maker/limit 큐 시뮬)

> 계약 SSOT = `01_flow_V3/07_execute/plan.md` §X7(5 불릿: back-of-queue 초기 위치·실 trade-through 볼륨+보수적 cancellation credit·partial/timeout/cancel-fill race·post-fill markout 증거·보수 결과로 스코어링) + §X4b 헤더의 "X7=아키타입 LIMIT 진입 부트스트랩 전제 명시 승격". **템플릿 = X6 aggressive shadow**(순수 시뮬레이터·seed 결정론·network effect 0 — 실코드 정독).

## 원칙 (전부 준수)
1. **보수 방향 단일**: 모든 모호성은 우리에게 불리하게 — 초기 큐=해당 가격 레벨의 가시 depth 전체 뒤(back-of-queue), cancellation credit=보수(하한), fill 판정=trade-through 볼륨이 큐를 **엄격 초과**할 때만, cancel/fill race=보수 해소(결정론 규칙 명시). X4b의 stop=through 보수 규약과 동일 철학.
2. **순수 시뮬레이터**: mainnet 공개 데이터(trade/book 이벤트) 입력의 순수 함수 — 주문/서명/네트워크 코드 0(구조확정 4). X6과 동일한 이벤트 스트림 모델 재사용(이원화 금지 — X6이 쓰는 입력 타입·seed 규약 실독 후 공유).
3. **fail-closed**: stale/crossed/gapped 시퀀스 = X6 동일 규약으로 fail-closed. UNKNOWN 상태 보수 유지.
4. **증거 생산**: partial fill 누적·timeout·post-fill markout(불리 이동) telemetry — 09 스코어링이 소비할 보수 결과 구조체(X6의 shortfall/arrival evidence 패턴 미러).

## 구현
- `00_auto_trade/src/auto_trade/execute/` 내 X6 파일 구조 미러(신규 모듈 — X6 무변경). 큐 모델: 접수 시점 가격 레벨 depth=큐 선행량, 이후 해당 가격 체결(trade-through)만 큐 감소, cancellation credit은 보수 파라미터(기본 0 또는 문헌 하한 — 다이얼 주석). partial fill(체결량>큐 선행 시 잔여만)·timeout(E-TC max_wait 정합)·cancel/fill race 결정론 해소.
- lifecycle: X4b/X5 보호주문·X9 통합과의 접점은 **이번 슬라이스 범위 밖**(진입 fill 시뮬만 — 접점은 주석으로 이관 명시).

## TDD·완료·경계
RED: 큐 전진 산술(trade-through 정확 경계·strict 초과)·partial 누적·timeout·cancel/fill race 양 순서·crossed/gapped fail-closed·seed 결정론(동일 스트림=동일 결과)·markout 부호. 완료 = pytest tests/auto_trade EXIT 0·compileall·safety(risk/execute/infra). X6·risk·infra store·전략층 무접촉. git commit 금지. 0-A STOP = X6의 이벤트 스트림 모델이 passive에 필요한 필드(가격 레벨 depth·개별 체결)를 못 실을 때.
