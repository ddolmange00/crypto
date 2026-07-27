# 전담팀 S8 본체 — SignalFlow 소비 + 스위칭 점화 (2026-07-27)

커밋 `984fd925` · 봇 PID 45902 배포(`./ctl bot restart`) · pytest **4942 passed** · 설계 SSOT = `01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md` §5.3·§5.5·§6.4·§8.2 S8

## [원인/목적]
S7이 계측만 하던 신호-도착 census를 판단에 최초 소비. 설계 §5.7의 REVERSAL 점화원 부재(라이브 0회 — (1)HTF패턴+(2)모멘텀이 (3)flow와 좀처럼 동시확증 안 됨)를 "반대편 엔진이 자기 기저율 위로 발화"라는 측정된 4번째 카테고리로 봉합.

## [수정 내용]
- `manage/signal_flow.flow_excess` — **parameter-free** 판정(`count > λ̂·w ∧ weapons≥2`). z_ref·shrinkage k = 미검증 prior → census-pending(§5.3 계약 유지). `SignalFlowExcess`에 판정 당시 기대값(`expected_*`) 동반 — 저널 유일 경로.
- `flow_facts` — REVERSAL 4카테고리 **≥3 점화(바 불변)** · ADVERSE 가산 4인자(min 2 불변). pre-S8 호출(None) byte-identical.
- `service` — P4 hold grant 3축(`_flow_extended_hold_context`) · `add_favorability` flow 4번째 인자(`_flow_alignment`, 가중 0.3 macro-tier).
- `app/manage_execution._signal_flow_excess_read` — census tick 전 1회 판독 재사용 · **side별 λ̂ 분리** · **disjoint baseline**(λ̂ 창이 도착 창 시작에서 끝남) · zero-rate/crumb-exposure abstain · `include_peers=False`.
- 저널 S8 4키(`signal_*_excess/_expected` — sparse·provenance) + 직렬화 왕복 · 다이얼 `manage.signal_baseline_window_hours` KEYS 등록 · scan store observed_at 인덱스.

## [검수 — 3채널 REFUTE (safety opus · quant opus · grok 모델독립)]
**S0 = 0 (3채널 일치).** 합류 S1 2건 + S2 6건 — 전건 실코드 재대조 후 같은 슬라이스 봉합:

| # | 판정 | 내용 → 봉합 |
|---|---|---|
| S1-A | accepted(3채널) | hold grant가 `= True` 직접 대입으로 단일 관문(`_time_axis_hold_permitted`)의 2금지(None 분모·[-1,0] floor) 우회 — 손실/평가불가 러너의 시계 flatten이 무동작 TIGHTEN으로 연기 가능 → **관문 경유 재설계**(`_flow_extended_hold_context`: favor_extends_hold 형태, floor=컨텍스트 자신의 bounded floor/기본 0.0). 유의미한 음수 floor는 census-pending(z_ref 동일 규율) |
| S1-B | accepted(3채널·**라이브 확증**) | expected=0 → `count 1 > 0` 자명 성립. grok 실측: 라이브 20셀 중 **6셀 λ̂=0**(전부 short×trend) — 배포 즉시 최빈약 셀에서 REVERSAL 점화됐을 결함 → zero-rate abstain + exposure ≥1.0 게이트(스토어 자신의 계약을 소비부에도) |
| S1-C | accepted→선제봉합 | (검수 소환 직전 자가캐치) OPPOSITE 도착을 포지션 side λ̂로 판정하는 축 오류 → side별 기대 분리. quant가 SHORT 미러 재계산으로 수정 확증 |
| S2 | accepted 6건 | ①다이얼 BOUNDS-only 고아(부팅트랩+死다이얼) → KEYS 등록+`KEYS≡BOUNDS` 계약 테스트 ②`flow_alignment` None→False 강제 → present-only(양측 측정시만) ③baseline 창 겹침(스윙 83% 자기희석) → disjoint ④peer 쿼리 4회/tick 낭비+인덱스 축 불일치 → include_peers 스킵+observed 인덱스 ⑤S8 seam 저널 부재(§5.7 반증 테스트 불가) → 4키 저널 ⑥census regime-blind vs 기대 regime-조건 축 불일치 → **문서 lock+census 슬라이스 이월**(스키마: 도착 행 regime 스탬프) |
| rejected | 근거 대조 | census PIT 누수(available_at≤as_of 확인)·reaper-census 경합(경계 disjoint)·P0/P1/kill/reverse strict 훼손(무변경 확인)·조용한 폴백(warning 실재)·"바가 낮아짐"(바 3 불변, 문제는 4번째의 측정 퇴화였음 → S1-B로 봉합) |
| uncertain(추적) | 2건 | 라이브 CANDIDATE:arrival 비율(이벤트 클래스 편의 — 저널 4키가 측정 경로)·expected=0 발생 빈도(zero-rate abstain으로 무해화, 저널로 관측) |

grok λ̂ 선행분 검수(별도 도착)는 observed_at 축 교체 전 상태 대상(stale) — S2 3건 전부 최종 코드에 기반영/문서lock 확인, 수정 0건.

## [영향 범위]
manage(signal_flow·flow_facts·service·adds·journal)·app(manage_execution·bootstrap)·infra(config)·learn(scan_disposition). reverse PIT strict·kill·P0/P1 무변경(테스트+grep 확인).

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q` → **4942 passed**. 신규 lock 14건: side별 판정 분리·disjoint 창·zero-rate/crumb abstain·store fault fail-soft·regime 부재 쿼리 0·hold 관문 우회 불가 8케이스·present-only alignment 8케이스·저널 4키 왕복/half-측정/census 없는 판정 거부·KEYS≡BOUNDS·peers-off. 배포 후 관리 tick 정상 유입 확인(PID 45902).

## [남은 위험 요소]
- census 분자 regime-blind 잔여 편의(문서 lock — census 슬라이스에서 스키마 봉합).
- hold grant 축의 실효 = breakeven widening 뿐(측정 floor 대기 — 동일 seam 활성화).
- REVERSAL (3)·(4) 상류 입력 공유(이질성 선언보다 약함 — 저널 4키로 ρ̂ 측정 경로 확보, flow_facts 문서 lock).
- 효과 미측정: REVERSAL 점화 빈도·hold grant 발화는 페이퍼 표본 축적 후 저널 코호트로 판정.
