# Material Intake — CryptoTrader Desk 시나리오·익스포저 아키텍처

## Source

- Date: 2026-09-11
- Source type: file + screenshot + user instruction
- Source: `C:/Users/ddolm/Downloads/CryptoTrader_Desk_데이터기반_시나리오_익스포저_자동매매_아키텍처.docx`
- 보존: [원문 bundle](../results/session_20260911_desk_scenario_exposure_bundle/README.md)
- SHA256: `92b533eae43b04127080abaaeb4813f3b19a3d57e95207d16c714b0cbb24f33d`
- User request: 청산히트맵·롱숏비율·고래·거래소 데이터를 가져올 수 있는지 확인하고, 문서 전체를 읽어 다음 세션 GOAL에서 처리할 모든 계획을 저장.
- Sensitivity: private(user-provided). 원문을 웹 검색/외부 LLM/공개 게시에 전송하지 않음.

## Source Summary

15절·부록 A/B/C·385개 비어 있지 않은 문단·33개 OOXML 표를 읽었다. 임베디드 이미지 없음.
문서는 성능 미검증 개념 제안이며 데이터→근거/반증→두 축→동시 가설→목표노출→캠페인/레이어→위험/집행→복기를 제시한다.
참조 화면은 배치 기준이며 실제 수치·확률의 근거가 아니다. DOCX 작성/편집/레이아웃 납품을 하지 않아 렌더 QA는 수행하지 않았다.

## Project Relevance

Active Phase는 V2 rebuild. 기존 S11 관측 계약, S12 집행/재생, S13 관리, S14 귀속·보정,
S15 공동 배분, S16 Desk, S17 복구, S18 평가에 흡수한다. 기존 계획을 복제한 별도 master/backlog는 만들지 않는다.
TradeCampaign은 기존 연구용 learn.trials.Campaign과 다른 정체성이며, 문서의 직접 주문 권한·score hard gate는 프로젝트 계약에 맞게 수정한다.

## Extracted Ideas

| ID | System theme | Source evidence | Benefit | Risk/verification | Disposition |
|---|---|---|---|---|---|
| DX-DATA | 원천 정의·접근·PIT/coverage | §4/§11 | 실제 비교 가능한 수급 | 유료/키·대표 snapshot/추정 혼동·수정 이력 | next GOAL DX01 |
| DX-EVIDENCE | 두 축·반증·변화 이력·MTF 역할 | §4~5 | 판단·변경 원인 재현 | 중복 투표·미래 source·미보정 확률 | DX02 |
| DX-SCENARIO | 동시 continuation/countertrend/reversal/range | §6 | 가설 공존·무효화 정합성 | 연속 점수 hard gate·TTL 부활 | DX03 |
| DX-CAMPAIGN | 관계·Layer·실체결 귀속 | §7/부록 A | 부분진입/청산/재진입 분석 | 부모 모호성·identity/현금 파괴 | DX04 |
| DX-EXPOSURE | 목표/현재/대기·gross/net·margin | §8~9 | 중복 주문·위험 단위 방지 | net0 hedge·예산 재활용·ECV 비용 중복 | DX05 |
| DX-MANAGE | 상태·hysteresis·re-add·hedge | §10 | 기존 공통 관리 확장 | 한쪽 fill·중복 reduce·kill 우회 | DX06 |
| DX-DESK | 5페이지·근거/원천·Campaign/Exposure 시각화 | §11/부록 C·이미지 | 같은 시점 비교/추적 | dormant renderer·가짜값·선택 손실 | DX07 |
| DX-VALIDATE | correctness/보정/OOS/MC/cost/shadow | §12~14 | 성능과 구현의 증거 분리 | holdout 누수·미성숙 표본·분모 혼합 | DX08/DX09 |

## Apply Now

원문·이미지·hash 보존, 두 역할의 코드 매핑, 공식 공급자 정의·접근 조건 확인,
중앙/소유계층 계획과 UI 설계·PHASE/CHECKLIST 동기화. 구현·운영 수집/재시작·키 설정은 이번 범위가 아니다.

## Deferred To Phase

다음 명시 GOAL에서 DX00~DX09 및 기존 이월을 수행한다. 유료 원천과 키 보유는 미확인이다.
기존 구독 우선·추가 비용은 미승인으로 가정하고, 필요 항목만 blocked_external로 남긴다.
실제 수익성/확률 보정은 데이터를 검증하기 전에는 미확인이다.

## Rejected / Not Useful

- 별도 Campaign broker와 직접 주문 권한.
- 20/30/50·0.60/0.48/0.40·롱36%·신뢰67%를 검증된 기본값으로 복사.
- top trader/Hyperliquid cohort/온체인 whale를 한 통계로 연결.
- heatmap 추정을 실제 청산 전수로 표시, 현재 온체인 개정값을 과거 PIT로 사용.
- 기존 quote/flow/position 상태를 새 UI 계산값으로 덮어쓰기.

## Promotion Log

- REGISTRY updated: no (frozen archive)
- IMP detail file created: no
- Current planning owners: `PHASE.md`, `01_flow_V3/PLAN.md`, owning layer plan/research, `DESIGN_DESK_V2.md` §23.
- Session evidence: [다음 세션 인계](../results/session_20260911_desk_scenario_exposure.md).
