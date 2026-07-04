---
type: research
status: active
updated: 2026-07-04
component: reactive
tags: [crypto, reactive, research]
---

# 06_reactive — 자료조사·근거

> 반응형 저지연 진입(Tier1 이벤트 + 분봉 scalp/day)의 설계 근거. 실코드·문헌·백테 근거 누적.
> ⚠️ 흡수 소스 빈약(마스터맵) — 아래는 실코드(engine 13파일) 직접 read + 관련 메모리 근거.

## Tier1 이벤트 신호 근거 (실코드 docstring)
- **청산 캐스케이드 재진입**(`tier1_liquidation_reentry.py`): WS `forceOrder` 스트림이 개별 청산 fill 을 실시간 push. 대형 청산(≥`CRYPTO_LIQUIDATION_MIN_USD`, default $1M)=강제 unwind 신호. 경험적으로(보고서 §5.2.2 — hgnx/binance-liquidation-track) 대형 캐스케이드는 단명 overshoot 후 1~3분 역방향 mean reversion. long 청산(강제 매도)→하방 overshoot→delay 60s(`CRYPTO_LIQUIDATION_REENTRY_DELAY_SEC`) 후 매수. R:R 2.0(TP +2% / SL −1%), hold 5~15분.
- **OBI 극단**(`tier1_obi_extreme.py`): 오더북 불균형 극단 반응.
- **펀딩 절벽**(`tier1_funding_cliff.py`): 펀딩 절벽 반응.

## dispatcher 우선순위·쿨다운 근거 (실코드)
- `tier1_dispatcher.py` = `engine.infra.ws.event_dispatcher` 하류, `Executor` 상류. WS 프레임 → Tier1 3신호 평가 → 우선순위 강제 + per-symbol 쿨다운 → `Executor.execute_signal` 비동기 호출.
- 우선순위(동시 발화, 동일 심볼): `liquidation > obi_extreme > funding_cliff`.
- 쿨다운 `CRYPTO_TIER1_COOLDOWN_SEC`(default 300s). 성공 fill 또는 downstream 게이트 차단 둘 다 쿨다운 리셋 — 쿨다운 창 내 중복 silent drop. 3신호 심볼당 공유.
- Executor 동기 클래스 → dispatcher가 `asyncio.to_thread`로 offload(WS 루프 미차단).

## 다근거·FOMO 방지 근거 (메모리)
- [[project_low_freq_root_cause]] — 봇 −EV 근본 = 끝자락 진입 follow-through 부재. 반응형이 단일근거로 남발하면 동일 FOMO 재발 → **다근거 동시 트리거 게이트가 정당**.
- [[project_anticipatory_entry]] — 현 1m = 끝자락 FOMO. 목표 = 움직임 *전* 포지셔닝. geometry는 추세시작/FOMO 동일 → FLOW로 판별. 반응형은 이 판별을 WS 다근거로 대체.

## 스타일 소유권 근거 (메모리)
- [[project_open_path_trade_style_scalp]] — swing 신호도 진입 시 scalp 60min time-stop → style=엔진 소유 원칙. reactive는 신호 TF 좌표 존중(TF-blind 병합 금지).
- [[feedback_signal_diversity]] — 좋은 진입 패턴은 통합 금지, 독립 엔진 유지(다양성이 무기). Tier1 3신호·scalp/day를 하나로 합치지 않고 독립 유지.

## 미해결·후속
- reactive 경로 정식화(현재 flow 뼈대 미표현) — 신규 서술 진행 중.
- 다근거 게이트 임계(볼밴/청산맵/뉴스 동시 정렬 조건) = 데이터 근거 후 확정(0-A, 맹목 임계 금지).
- WS 인프라 트랙(binance_ws_client·fast_path_runner 안정화)은 02_observe_symbol/infra 소유 — 여기는 소비.
