# session_20260727 — S8 선행: λ̂ 분모 창-교집합 봉합 (2패스)

- **커밋**: git log(fix learn λ̂) · 봇 PID 24033 · **4925 passed** · 2채널(quant opus·grok) S0=0
- **원인**: `baseline_arrival_rate`가 런을 opening frame으로 귀속 + 수명 전체 SUM — 선행-개시 런 0기여(조용한 창 오판) + as-of 창에 미래 프레임 누수(S8 소비 시 PIT S0).
- **수정(2패스)**: 1패스=창-교집합 비례 가중 → 검수가 잔존 3건 적발: ①가중 축이 event_time(균일성 무보증·동일-워터마크 런 점-전량가중) → **observed_at 축**으로(max_observation_gap 불변식이 걸린 유일 축) ②rate가 노출 미정규화(regime-조건 분자/wall-clock 분모 → λ̂ 과소 → 과점화 방향) → **rate_per_observation**(단위 폐쇄) 신설·S8 소비 지정 ③float 승격이 "표본 없으면 abstain"을 부스러기로 무력화 → **≥1.0 온전 관측 게이트**.
- **잠금**: 걸침 런 2.5 기여·as-of 미래 절반 배제·분자 정수성(fired 비압축 대들보)·부스러기 None.
- **defer 등재**: 쿼리 인덱스(S2-6 — 라이브 행수·EXPLAIN 실측 후, 추정 배선 금지)·named params(S3-9)·available_at knowledge-time 정책과 arrivals의 regime 축 부재(S8 소비 설계 소관)·historical vs live density 스큐(보수 방향, 문서화됨).
- **다음**: S8 본체(same_pressure→P4 hold 3축·opposite_pressure→ADVERSE 가산+REVERSAL 4번째 카테고리·P1 early-add) — z_ref·k는 미검증 prior라 census에서 선택(§5.3), rate_per_observation 소비.
