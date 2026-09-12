# Material Intake — 크립토 데이터와 알고리즘 논리 감사

## Source

- Date: 2026-09-11 KST
- Source type: paste / link / manual note
- Source: 대표님 제공 7개 금융 사이트 활용 제안, TradingView 커뮤니티 자동화 설명과 SEC EDGAR 링크.
- Request: 전략·시나리오·포지션 관리의 논리 전반을 조사하고, 크립토에 유용한 데이터 수집·표현과 개선 방향을 논문 수준 보고서로 작성.
- Sensitivity: 운영 성과와 코드 분석은 private, 외부 원문은 public.

## Source Summary

원천 자료를 정규화해 기존 위험 승인 경로로 전달하는 방향은 적합하다. 사이트 스크린샷을 주문 근거로 직접 사용하는 방식, 근거 없는 72점 임계, 모든 이벤트의 일률적 -30/+15분 차단은 채택된 계약이 아니다. 13F/Form4의 공개 시차와 거래 지평을 검증하며, 자체 계산과 TradingView 신호의 중복 여부를 확인한다.

## Project Relevance

현재 S12 집행 비용 실측, S13 관리 정책, S14 성과 귀속, S15 공동 사이징과 연결한다. 신규 독립 주문 경로 없이 observe→opinion→scenario→entry/risk→execute→manage→learn의 기존 계약을 강화한다. 이번에는 조사·보고서만 작성하며 소스·설정·운영 수집기 변경은 하지 않는다.

## Disposition

| Theme | 처리 | 확인 기준 |
|---|---|---|
| 기존 전략·시나리오·관리의 논리 일치 | apply now: 코드 감사와 보고서 | file:line·반례·기존 테스트 대조 |
| 비용·시장 노출 대비 순성과 | apply now: 읽기 전용 범위 검증 | KST 날짜·분모·표본·정책 버전 분리 |
| 원천 시각과 소비 권한이 붙은 추가 데이터 | 설계 제안 | 공개시각·coverage·기존 소비자·증분 효용 |
| TradingView webhook | 조건부 후순위 | 자체 신호 중복·봉 확정·재전송·식별자·PIT |
| 고정 점수72 및 일괄 이벤트 창 | 그대로 도입 기각 | 임의 수치이고 현 계약과 효과 검증 미대조 |
| 주식 사이트의 크립토 단기 직접 신호화 | 범위 제외 | 정보 지평 부적합·지연·중복 |

최종 분석과 출처는 `pipeline/results/session_20260911_algorithm_research.md`에 통합한다.


### 2026-09-11 연구 보강 반영

기존 `pipeline/results/session_20260911_algorithm_research.md` 보강: 계좌 대사·경제 단위, intent 이후 의미 계약, 기존 취소/재시작/OCO 및 maker MODEL 구현 대조, 데이터별 coverage·공식 문헌 정정, 발견별 증거 단계와 재현 bundle. 기존 방어 부재·maker 영구 무표본 주장은 기각. 운영/측정/연구 우선순위를 분리했으며 알고리즘 구현 상태는 변경하지 않음. root 기존 계약 테스트 276 passed.
