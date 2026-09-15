# 원본 미완료 계획 이관

원본 표30개를 대상으로 한 이관이다. 상단 KPI50과의 차이는 저장소에서 별도 대조한다.

| 원본 ID | 원본 내용 | 새 작업 |
|---|---|---|
| PIPE-1 | 리플레이 전체 재생 가속률·초기 색인·배치 병렬화 잔여 (확정봉 캐시·Hurst 로그수익률 캐시는 채택, ADX 전체 봉 캐시는 비용 근거 부족으로 기각·원복) / in_progress / 01_flow_V3/PLAN.md :30 | I12 |
| PIPE-2 | 패밀리④ 자료 계약 — 8시간 펀딩 표본의 의미 와 패밀리 전체 / in_progress / 〃:31 | D02, I02, R02 |
| PIPE-3 | RS/lead-lag OOS·coverage — 실행 계수 conditional_tilt_r = 0.0 , INCONCLUSIVE 유지 / in_progress / 〃:32 | R03 |
| PIPE-4 | 총비용 집행 — historical 노출·경제 비교 (고정 KST 09-03~09 A/B 실행 중, 경제 판정 미완료) / in_progress / 〃:33, :1083 | D05, I11, I09, I14 |
| PIPE-5 | 패밀리별 보유·트레일·부분청산·ADD 정책 — 실체결 손익 비대칭 공동 진단(최근 30종결: 평균 순익 +15.60 / 평균 순손실 −29.94 USDT, 수수료/승인위험 중앙값 0.221R) / open / 〃:38 | D03, D04, I05, I14 |
| PIPE-6 | 성과 귀속·유효 표본· 승격 증거 생산 — acceptance 미생산 13 → INCONCLUSIVE 해소 / open / DESIGN_V2_REBUILD.md :274 | D06, I11, I13, I14 |
| PIPE-7 | 성장 최적 사이징(R4 §2·§3) — RiskLimits → 정책 버전, 파산 terminal 원장화 / open / 〃:275 | D05, I08 |
| PIPE-8 | M2~M4 용량·안정성 평가 — 최종 승격 판정 / open / 〃:278 | D06, R04 |
| PIPE-9 | 관제 위임·keepalive + 재무 kill 재정의(UCB·e-process) / open / 〃:277 | I16, R04 |
| EVID-1 | evidence capture + recovery matrix — multi-parent 보호 topology · capture root/content digest 결속 · suppressed/reversal counterfactual · disk-full·backup/restore 복구 / in_progress / 01_flow_V3/PLAN.md :486 | I01, I09, I16 |
| EVID-2 | EventWindowFact 를 snapshot→setup→risk→position→journal 한 revision 으로 결속 / in_progress / 〃:497 | D02, I02 |
| EVID-3 | LLM proposal durable outbox/trace · strict parser · deterministic fallback / open / 〃:508 | I15 |
| EVID-4 | data-ready E2E semantic replay → promotion-grade 누적 기준시각 기록 / open / 〃:510 | D06, I12, I13 |
| PERF-1 | source_raw_retention prune 를 레인 밖 + 인덱스로 이전 — 현재 7일 기본값으로 revert 됨 . 09-15 02:12 라이브에서 SourceWriteQueueTimeout … this receipt has no second copy 1초에 7회 재발 + exit_review 백그라운드 68.83s / open / 커밋 994b2037 메시지 ( 권위 문서 미기재 — DOC-1) | I01 |
| DESK-1 | 정기 오케스트레이터 same-minute exclusive-per-project 충돌 미실증 / in_progress / 01_flow_V3/PLAN.md :34,35 | I16 |
| DESK-2 | DESIGN_DESK_V2.md §23(DX07 이미지 기반 5화면)은 계획이며 아직 배포되지 않았다 / open / DESIGN_DESK_V2.md :11 | I15 |
| DESK-3 | 관찰·자가발전 빈 상태 ·시장 길이 차이 검수 / open / 01_flow_V3/PLAN.md :1045 | I15 |
| DESK-4 | 자동매매 화면 운영 / 분석 / 전략 (09-11 승인·구현 중) / open / 〃:1058 | I15 |
| DESK-5 | DX09 이월 항목 포함 통합·인계·운영 반영 / open / 〃:146 | I17 |
| DOC-1 | 09-14 세대 전체가 권위 문서에 없다 — RF0/RF1·S1′/S1x/S2′/S2b/S2c/S3·F1·I1~I5·D1~D3·T1/T2·P0 커밋 30여 건이 PHASE.md · PLAN.md · CHECKLIST.md 어디에도 ID 로 등장하지 않는다(grep 0건). I5 는 커밋 메시지에만 존재 / open / 실측 git log vs 세 문서 | D07 |
| DOC-2 | 큐 3중화 — 01_flow_V3/PLAN.md §21(S01~S18) · §41(09-13 U 캠페인) · §75(09-11 DX00~DX09). 어느 ID 로 보고할지 미정의 → S-ID 하나로 정규화 + U/DX 매핑표 1개 / open / 〃:21,41,75 | D07 |
| DOC-3 | 목표 수치 3갈래 — DESIGN_PROFIT_BREAKTHROUGH.md §0.3 "일 +10%" vs DESIGN_V2_REBUILD.md :346 M 사다리 vs PLAN.md :361 "일일 +50% 이상". SSOT 를 M 사다리 하나로 못 박고 나머지는 역사 표기 / open / 세 파일 | D01 |
| DOC-4 | "현재 bot/collector 는 OFF" 가 거짓 상태 — PLAN.md :968· CHECKLIST.md :111. 실측은 가동 중(09-15 02:12 scan tick #254, WAL mtime 11:12 KST). 2026-08-18 스냅샷 문단이 그대로 남음 → 삭제, 상태는 ./ctl bot status 실측으로만 / open / 두 파일 vs logs/v3_runtime.log | D07 |
| DOC-5 | `ARCHITECTURE.md` 자기 모순 — :3 "코드는 아직 이동하지 않았다" vs :35 "R1 이동 완료 2026-09-14". 실측은 이동 완료 → :3 삭제 / open / ARCHITECTURE.md :3,35 | D07 |
| DOC-6 | 구 패키지 경로 참조 대량 잔존 — PLAN.md 전반· session_20260914_entry_structure_pipeline.md §8 이 observe/ · levels/ · scenario/ · manage/ · learn/ · infra/ 를 소유 파일로 지정. shim 은 한 릴리스만 유지 / open / _legacy_paths.py :1 | D07 |
| DOC-7 | PHASE.md "Immediate next task" 칸이 이틀 뒤처짐(U9-c·U8·U3 이 진행 중이라 적었으나 셋 다 착륙) → 이 PLAN.md 링크로 축약, 상태 복제 중단 / open / PHASE.md :5,22 | D07 |
| DOC-8 | 열린 슬라이스가 완료 체크박스 [x] 문장 내부에 매립 ( PLAN.md :34 한 줄에 S13~S18 6건) → 각자 행으로 승격(이 파일 §2 가 그 결과) / open / 〃:34 | D07 |
| OWN-1 | 목표 수치 SSOT / 북극성이 "일 +20% 안정 / 최소 월 +50%"(09-07 지시)인데 실행 판정은 M 사다리(M3 = 일 기하평균 하한 10%)로 되어 있고, 구 문서에는 "일 +10%"·"일일 +50%"도 살아 있다. 어느 것을 판정식으로 쓸지 한 줄 확정이 필요하다(DOC-3). | D01, D05 |
| OWN-2 | 문서 세대 정리 범위 / 폐기 6문서(약 420KB)를 docs/research/ 로 옮길지, 제자리에 폐기 헤더만 붙일지. 실측 : 그중 4개가 살아 있는 실행 큐( PHASE.md · PLAN.md · CHECKLIST.md )에서 직접 참조되고(각 3·2·1·1건), 저장소 전체로는 md 38개 가 이 6문서를 참조한다. 옮기면 38파일 참조를 같은 작업에서 전부 고쳐야 한다(반쪽짜리 금지) → [docs/research/README.md](docs/research/README.md). | D07 |
| OWN-3 | PERF-1(I5) 우선순위 / 라이브에서 영수증 유실이 재발 중이다(09-15 02:12 실측 7회/초). 09-14 우선순위 ①(전략·시나리오·관리)보다 먼저 볼지. | D07 |


# 전략19개 처분 제안

| 원본 전략 | 새 귀속 | 처분 | 근거·조건 |
|---|---|---|---|
| A_pullback_swing | PB01 | 병합 | 지지 눌림 변형으로 통합. 반복 터치=실재 주문 같은 해석은 관측/가설로 분리. |
| A5_htf_day_pullback | PB01 | 병합 | 시간대 역할·재개 트리거 부품 재사용. HTF 전체 방향 차단은 플레이북 지원 조건으로 정합. |
| A6_breakdown_short_swing | PB01 | 병합 | 되반등 거부·추세 재개를 방향 대칭 변형으로 통합. |
| B_breakout_day | PB02 | 유지·정교화 | 돌파 수용/리테스트의 대안 경로와 무효화·추가를 한 정책으로. |
| BM2_vol_contraction_scalp | PB02 / 연구 | 스캘핑 주력 제외 | 수축 탐지 부품은 재사용 후보. 비스캘핑 정책으로 바꾸면 새 버전·새 경제성 검증. |
| L1_fvg_reclaim_day | PB03 | 하위 가설 병합 | FVG는 기하 특징, 미체결 주문 실재의 증거가 아님. 회복 사건과 기여도를 검증. |
| S_sweep_reversal_swing | PB03 | 유지·정교화 | 스윕→회복→후속구조·관리의 통합 계약으로. |
| RF3_crowd_fade_scalp | R02 | 스캘핑 주력 제외 | 포지셔닝 특징은 연구 입력으로 보존, 계정비율을 자금·주체 의도로 단정하지 않음. |
| BM1_momentum_burst_scalp | 연구 아카이브 | 스캘핑 주력 제외 | 임펄스/확장 특징만 공용 연구 부품 후보, 승격 자동 해제 없음. |
| BM3_day5m_transition_day | PB05 | 보조 탐지 병합 | Supertrend flip을 반전 확정으로 단정하지 않고 구조전환의 보조 사건으로 평가. |
| C1_topping_reversal_swing | PB05 | 기하 부품 병합 | 패턴별 별도 봇 대신 기존 구조 실패·전환 템플릿의 특징. 관찰상태 자동 승격 금지. |
| C2_bear_continuation_swing | PB02 / PB01 | 기하 부품 병합 | 수축·지속 구조에 매핑. 중복 기회·수익을 독립으로 합산하지 않음. |
| L3_trendline_bounce_day | PB01 / 연구 | 보조 앵커 연구 | 동적 앵커 구분 유지. 동일 지평에서 구조 앵커 대비 추가 가치 검증. |
| L4_scalp3m_mr_scalp | 연구 아카이브 | 스캘핑 주력 제외 | 3분봉 밴드 페이드 로스터 제외. 원 데이터·실험 이력 보존. |
| RF1_band_fade_scalp | PB04 / 연구 | 스캘핑 주력 제외 | 회귀 탐지 부품 재사용 가능하나 스캘핑 보유·출구를 그대로 이식하지 않음. |
| L2_naked_poc_magnet_scalp | 구조 맥락 / 연구 | 스캘핑 주력 제외 | POC 좌표는 유지, 자석 수익 가설은 분리·재검증. |
| R_gex_reversal_scalp | R02 | 만기·옵션 연구 분리 | 이름은 scalp지만 원문상 실제 지평은 데이. 이름만 보고 스캘핑 실패로 처분하지 않음. |
| RF4_funding_fade_scalp | R02 | 스캘핑 주력 제외 | 실제 정산·비용·지평 검증까지 연구로 제한. |
| RF6_lsr_flat_funding_scalp | R02 / 병합 후보 | 스캘핑 주력 제외 | RF 계열 중복 가설·자료군으로 정리하고 독립알파 입증 전 별도 전략화 금지. |
