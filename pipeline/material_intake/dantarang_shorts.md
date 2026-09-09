# Material Intake — DantaRang 쇼츠와 거래 근거

## Source

- Date: 2026-09-10 KST
- Source type: `link` / `manual note`
- Source: https://www.youtube.com/@DantaRang/shorts
- User request: 쇼츠의 이론을 봇의 전략·매매 스타일로 검토하고, 진입·청산 당시 이유가 남고 읽히도록 개선한다. GPT Web 이미지·아이디어 협업을 적극 활용해 대시보드를 전면 개편한다.
- Sensitivity: public source. 개인 계좌·로그·자격정보는 영상 조사/이미지 프롬프트에 전달하지 않는다.

## 2026-09-10 — 원천 확인

표시 채널명 **불장단타왕**, handle `@DantaRang`. 60개 쇼츠 메타데이터 중 10개 한국어 자동자막을
실제 읽었다(10/10 다운로드 성공, 나머지50개는 제목만 확인). 영상 속 차트·음성은 직접 검증하지
않았으며 자동자막 오인식 가능성이 남는다. 수익·승률·예측력 검증이 아니다. 공개 yt-dlp 원문은
`C:/Users/ddolm/AppData/Local/Temp/dantarang-source-bba4eb68be9343b39350f278ebf428df`에 있다.
lead는 눌림목/분할매수/시나리오 3편의 정리 자막을 추가 대조했다.

| 원천·확인 구간 | 확인한 명제 | 채택 범위·반례 |
|---|---|---|
| [눌림목 매매에서 눌림은 언제냐](https://www.youtube.com/watch?v=Mj1akArkMYo&t=14s) 00:14–38 | 하락폭만 보고 진입하지 말고 추세 전환을 구분 | 추세/확정 조건 대조. 15분200선과1시간50선은 시간 길이가 같아도 값이 같지 않다 |
| [인생배팅해도 되는 타점](https://www.youtube.com/watch?v=I6A0rKVmNbw&t=10s) 00:10–46 | 일봉50/200선 위치와 간격으로 초기 상승 설명 | 전재산 베팅·예측력은 채택하지 않음. 지표 관측은 기존 시간봉 계약 |
| [손실은 적게, 수익은 크게 가져가는 법](https://www.youtube.com/watch?v=IcRAackKAuo&t=5s) 00:05–37 | 높아지는 저점·반복 접촉 사례 | 영상 차트의 정확한 진입/청산 좌표 미확인 |
| [시간축 보는 법](https://www.youtube.com/watch?v=EzddAYOipr8&t=16s) 00:16–35 | 교차 전 진입과 전저점 무효화 설명 | 조기 진입 확률 공식 미제공; 확정 구조/무효화 계약만 대조 |
| [상승 추세가 바로 하락으로 바뀌지 않는 이유](https://www.youtube.com/watch?v=CX-rLjkvbqQ&t=17s) 00:17–48 | 롱 청산 후 횡보·반등과 숏 시나리오 구분 | 모든 경우 재시험을 보장하지 않음. 청산≠반대 진입 |
| [숏은 언제부터 칠 수 있을까?](https://www.youtube.com/watch?v=jeRVdUd48FA&t=13s) 00:13–26 | 하락 추세 속 반등 숏을 구분 | 상승했다는 사실만으로 숏 조건 성립 불가 |
| [분할매수와 물타기의 차이점](https://www.youtube.com/watch?v=4mkTfi12KGE) 00:00–46 | 사전 구간·손절·위험 계획과 손실 추격 추가를 구분 | 기존 planned ADD 경로 대조; 손실·평단만으로 추가 진입 안 됨 |
| [손절의 진짜 의미](https://www.youtube.com/watch?v=aq3_BLnMrhU&t=20s) 00:20–26 | 틀린 선택 수정이라는 손절의 의미 | 구체적인 스톱 산식은 제시되지 않음 |
| [매매 시나리오가 중요한 이유](https://www.youtube.com/watch?v=Sr01uAJwRBI&t=8s) 00:08–38 | 유리/불리한 경로와 대응 여력을 사전 고려 | 원래 논지·무효화·예상 경로 보존에 흡수 |
| [매물대를 쉽게 보는 방법](https://www.youtube.com/watch?v=FOU4-5O5KGQ&t=25s) 00:25–56 | CoinGlass 청산 히트맵 사례 | 원문은 order block 아닌 청산 추정 밀도. 방향 확정 신호로 승격하지 않음 |

## Project Relevance

- Active Phase: V2 rebuild. 기존 S12 및 후속 S11/S13/S14/S16의 공통 계약을 강화한다.
- Theme: `decision_evidence` — 당시 관측 → 구조·조건 → 선택 → 집행 → 관리 변화 → 청산 → 사후 복기.
- Existing path: `DESIGN_DESK_V2.md`가 `/api/trade open_positions[].plan_brief`와 관리 결정 표시를 확인한다.
  실제 producer→원장→조회 경로를 mapper가 대조한 뒤 birth archive→RO journal→Desk로 연결했다.
- General contract: 원래 가설·무효화·스톱/목표의 출처와 당시 시각을 보존하고, 이후 관리 결정·사후
  복기를 구분한다. 저장되지 않은 과거 근거는 미기록으로 표시하며 이후 가격으로 꾸며내지 않는다.

## Apply Now

- 사용자 요청으로 확정된 작업: 거래 근거의 저장/조회/표시 경로 검수 및 전면 Desk 개편.
- 검증: 진입·관리·보호청산의 동일 position identity, 미래 자료의 과거 설명 혼입 방지, 결측·오류·
  재시작·중복, 320/375/720/1440/1920px·키보드·긴 실제 내용·실제 데이터 화면.
- GPT 이미지 프롬프트: 화면 목적·사용 장면·선택-상세 정보구조·필드 의미·예시 표시·정상/미측정/
  사후평가 상태·모바일 동작·과장 장식 배제를 포함한다. 가상 시안 값은 운영 데이터로 사용하지 않는다.

## Extracted Ideas

| 일반 주제 | 실제 코드 증거 (`00_auto_trade/src/auto_trade/` 기준) | 판정 |
|---|---|---|
| 추세·방향·시간봉·확정 구조 | `strategy/requirements.py:125`, `evaluator.py:102`, `pattern_primitives.py:877`, `primitives.py:165` | already implemented. 오른쪽 확인 봉이 없으면 pivot 확정 아님; 다른 시간봉 EMA의 동일 기간을 동일 값으로 취급하지 않음 |
| 진입 위치·무효화·비용 반영 목표 | `scenario/materializer.py:426` → `scenario/geometry.py:49,105` | already implemented. 목표 중앙값이 좋아도 가까운 경계 보상이 비용보다 작으면 부족 |
| 계획된 ADD | `geometry_primitives/ladder.py:197,283`, `manage/adds.py:812,1054,1090`, `manage/priority.py:203` | already implemented. 사전 leg·구간·현재 조건 필요, 단순 평단 개선을 trigger로 사용하지 않음 |
| 청산 밀도의 조건부 참고 | `strategy/models.py:38,149`, `strategy/confluence.py:165` | 공통 evidence group/시각/방향 계약 확인. 청산별 전체 producer 배선은 이번 제한 조사에서 미확인 |
| 최초 근거의 지속 보존 | `infra/scenario_store.py` 소비된 intent/dead scenario 정리 | **apply now**: 같은 새 intent CAS의 불변 snapshot, 별도 저장소/주문 경로 없음 |
| 거래 선택의 비용 단위 | `scenario/arbiter.py` rank와 graduated admission | **apply now**: 승인 R 단위로 양쪽 통일. 유효 fixture에서4실패→수정 후80통과(양방향·역전·같은/미기록 분모) |

MA 반례(분석): 15분 종가 `[100,100,100,104]`를50회 반복하면200-SMA=101, 같은 기간의
1시간 마지막 종가50개 SMA=104다. 실제 채널의 MA 종류는 자동자막만으로 확정하지 않는다.
원천 연구자가 대조한 공식 자료는 [TradingView SMA](https://www.tradingview.com/support/solutions/43000696841-simple-moving-average/),
[CME position size](https://www.cmegroup.com/education/courses/trade-and-risk-management/proper-position-size),
[CoinGlass heatmap](https://docs.coinglass.com/reference/liquidation-heatmap)이다.

신규 채널 전용 전략·MA 진입 임계·자동 레버리지 확대는 도입하지 않았다. 공통 계약의 실제 결함과
기록 경로를 보완했다. 남은50편 원문·영상 차트·성과 검증은 이번10편 확인과 구별한다.

## Promotion Log

- 현재 계획 소유: `01_flow_V3/PLAN.md`, `DESIGN_DESK_V2.md`, 관련 layer plan.
- 조사 역할: Lovelace(원천 영상), Popper(기존 근거 계약). lead가 채택/기각/미확인을 판정한다.
- 구현·검증: [진입 근거·Desk 세션 결과](../results/session_20260910_decision_evidence_desk.md).
