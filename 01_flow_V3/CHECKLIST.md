---
type: checklist
status: active
updated: 2026-07-26
tags: [crypto, flow_v3, owner, command, verification]
---

# 대표님 지시 수행 체크리스트

> **용도:** 대표님 지시가 실제로 수행됐는지 빠르게 확인하는 화면이다.
> 이 파일은 계획을 새로 소유하지 않는다. 전체 순서는 [`../PHASE.md`](../PHASE.md), V3 세부 실행 큐는
> [`PLAN.md`](PLAN.md), 구현 디테일은 각 layer plan, 완료 증거는 `pipeline/results/session_*`가 권위다.

## 현재 판정

| 항목 | 판정 |
|---|---|
| V3 전체 | **🚀 V3 단독 정착(운영 cutover 2026-07-20 05:04) — V2 봇 중단 후 V2 코드 `5dbc104`로 전면 purge(대표님 지시)** |
| 현재 작업 | (07-26) **이월 계약·shadow 데이터 준비도 감사 문서화.** flow/kill의 실제 상태를 바로잡고, 승격용 데이터 전에 닫을 evidence-capture→O6→M10→M6→kill counterfactual→M7 순서를 SSOT에 고정했다. 구현은 아직 진행 전이다. |
| 최신 완료 증거 | Phase 1 게이트 7/7·슬라이스 42·M9 이후 슬라이스 43 TP/SL 판단구역과 ADD retry 원자성까지 완료(`44a0c7e5`), 문서 SSOT 동기화 및 local `main` 통합 완료(`139ff938`). `tests/auto_trade` **3515 passed**(2026-07-26 fresh full run). |
| 아직 완료 아님 | Phase 2 승격용 evidence-capture·이월 계약 구현과 수익 게이트, purge 후 stale 참조·문서 정리(Phase 5 잔여) |

**표시 기준:** ✅ 완료 · 🟡 일부 완료/진행 · ⬜ 선행 작업 대기 · 🔒 대표님 승인 전 금지.
✅는 코드·테스트·실제 composition 또는 저장된 session evidence가 있을 때만 표시한다.

## 대표님 지시별 수행 여부

| 대표님 지시·의도 | 상태 | 확인 결과 | 상세·증거 |
|---|---:|---|---|
| V3를 00~10 단일 구조로 처음부터 재구축 | ✅ | Phase 1(V3 이론적 완성) 게이트 7/7 통과(2026-07-20)·V3 단독 cutover 완료. M6·M7·O6=Phase 2 이월 | [게이트 감사](../pipeline/results/session_20260720_phase1_gate_audit.md) · [현재 스냅샷](PLAN.md#6-현재-스냅샷-2026-07-26-갱신--상세--2-슬라이스-진행-현황-표) |
| (07-19) 미커밋 작업 정리·커밋 + 워크트리 정리 | ✅ | V2 4일치 56파일 회귀 6건 근본수정 후 주제별 4커밋(`aca22a2`·`6fee37b`·`1ab1d03`·`10e9915`) + grok S1 봉합(`ccbb83f`) · 워크트리 3개 백업 후 제거·고아 테스트 삭제 | [42i-d 세션 결과 선행 작업 절](../pipeline/results/session_20260719_slice42id_soft_facts.md) |
| (07-19) 대시보드 제대로 싹 업그레이드 | 🟡 | S1 표시결함 5종(`693d312`)+S2 거울 1차(도면 생애·조기컷 표면화)+S3 도리 정합(합성 라벨 격리·카탈로그 드리프트 2건 정정·SEQ 게이지 단일소스, `d25a2a6`) 완료. 잔여=B3~B6(성과 티어시트·엣지 스트립 등)은 백로그 SSOT 권고대로 V3 정산 스키마 확정 후 일괄 | [백로그 SSOT](../ops/dashboard.md) |
| (07-19) 텔레그램 알림 손보기 | ✅ | S4 신뢰성 근본(전송 SSOT·429/4096 가드·dead 3종 판정) `725af6e` + S5 내용 풍부화(closed R/MFE·일일 결산 00:05 KST) `f68a7b7`. 라이브 반영은 봇 재시작 필요 | 커밋 `725af6e`·`f68a7b7` |
| (07-20) kill_exit 판정 이행(would-flatten 관찰·manual 채널) | ✅ | `6326a27` — 2308 passed·2-lens S0=0. 트립: `python3 -m auto_trade.app kill-manual --reason ...` | 커밋 `6326a27` |
| (07-19) V2→V3 전면 교체까지 | ✅ | **운영 cutover 완료(07-20 05:04)** — V2 중단·V3 단독(알림 4종 포함). 이후 대표님 지시로 V2 코드 `5dbc104`로 전면 purge(선집행) | [cutover 결과](../pipeline/results/session_20260720_v3_sole_runner_cutover.md) · [전체 승격 순서](../PHASE.md#3-전체-승격-순서) |
| 전체 설계 승인 후 구현 착수 | ✅ | Stage 0 설계 완료와 대표님 착수 승인 기록 확인 | [Stage 0~2](PLAN.md#stage-0--전-11층-설계조사-완성--완료-2026-07-17-증거--pipelineresultssession_20260717_stage0_design_completemd) |
| V3 코드는 `00_auto_trade`, V2는 cutover까지 보존 후 정리 | ✅ | V3 생산·테스트 경로 분리 유지. cutover(07-20)까지 V2 보존 후 대표님 지시로 `5dbc104` 전면 purge | [PHASE 문서 경계](../PHASE.md#2-문서-권위와-읽는-순서) · [V3 PLAN 상단](PLAN.md) |
| mainnet 공개데이터 + 내부 paper-shadow, 외부 주문·서명·testnet adapter 0 | ✅ | X9/X10과 architecture/safety 검증 완료. mainnet 주문 경로 추가 없음 | [최종 목표 구조확정 4](PLAN.md#1-무엇을-만드는가-북극성--돈을-번다) · [슬라이스 37~40](PLAN.md#stage-2--구현-bot-off--순서-중요---대표님-착수-승인-2026-07-17) |
| 전략은 의견 생산자이며 주문은 단일 Risk→Execute 경로 | ✅ | 05→06→07 폐회로 + 관리 ADD의 06/07 경로까지 완결(42i-f/g) | [파이프라인 맵](PLAN.md#1-파이프라인-맵-번호-ssot) · [08 manage MF5](08_manage/plan.md#mf5--0607-라우팅-신설-구조확정-2-착지--현재-섬) |
| 적은 심볼·고품질 진입·공격형 수익 구조 | 🟡 | 구조적 결격/하드 안전선과 sizing 기반은 구현. 최종 net-R 수익 검증은 Phase 2 대기 | [공격성×선별](PLAN.md#-설계-철학--공격성--선별-대표님-2026-07-16-캠페인-상위-계약) · [수익 게이트](PLAN.md#수익-게이트-배관검증--수익검증) |
| 연속 점수로 진입을 차단하지 않고 binary 무효화만 차단 | ✅ | 계약·telemetry + manage disqualifier 연결 완결(42i-e — 평가5/unevaluable26 정직 이관) | [구조확정 5](PLAN.md#1-무엇을-만드는가-북극성--돈을-번다) · [42i-e](08_manage/plan.md#mf3--payoff-계산기-winner-크게--loser-빨리) |
| 전략별 weapon 콜로케이션과 boot fail-closed | ✅ | weapon manifest/discovery와 18 ACTIVE 전략 하베스트 완료 | [슬라이스 6~28](PLAN.md#stage-2--구현-bot-off--순서-중요---대표님-착수-승인-2026-07-17) · [03 strategy plan](03_strategy/plan.md) |
| Observe→Scenario→Entry→Risk→Execute 한 바퀴 실제 조립 | ✅ | Stage 3 I-5, X9/X10, crash 복원까지 완료 | [슬라이스 30~40](PLAN.md#stage-2--구현-bot-off--순서-중요---대표님-착수-승인-2026-07-17) |
| 포지션 관리가 노련한 트레이더처럼 conviction·눌림재개·ADD·충돌을 처리 | ✅ | conviction·soft facts·ADD·MF6 충돌 매트릭스(231쌍)까지 완결(42i-d~g·42j) | [08 manage 상태](08_manage/plan.md#4-상태) · [MF2~MF6](08_manage/plan.md#3-part-설계-반영-2026-07-17--기존구현-검토payoff-보완-lead-실코드-재검증) |
| 매매 상황 21개는 하한이며 충돌 상황을 계속 확장 | ✅ | 42j MF6 231쌍 전수 property-lock 완결(feasible 169·carve-out 포함) | [MF6 상황 매트릭스](08_manage/plan.md#mf6--실행-디테일-상황-매트릭스-대표님-2026-07-17-20년차-트레이더--예시클래스-승격) |
| 전 계층 이론 완성 뒤 성능·수익 검증 | ⬜ | 의도대로 아직 실행하지 않음. Phase 1 완료 후 nested WFA/holdout/net-R 검증 | [PHASE 2](../PHASE.md#5-phase-2--paper-shadow-검증수익-게이트) · [Stage 4](PLAN.md#stage-4--검증수익-게이트) |
| V3 Dashboard 구축 | ⬜ | Phase 3 대기. V3 원장 read-only consumer로 구축 예정 | [제품 Phase 3](../PHASE.md#3-전체-승격-순서) |
| Telegram 알림·조회 관제 | 🟡 | 알림 최소본 + **조회 명령 desk** (`/status` `/positions` `/today` `/market` `/news` `/macro` `/kill` · `/killclear confirm`) 구현(2026-07-25). 봇 재시작 후 활성. financial kill 텔레그램 해제 불가 | [제품 Phase 4](../PHASE.md#3-전체-승격-순서) · `infra/telegram_desk.py` |
| V3 cutover와 V2 정리 | 🟡 | cutover(07-20 05:04)·V2 코드 purge(`5dbc104`) 선집행 완료. 잔여 stale 참조 정리는 진행 | [cutover 조건](../PHASE.md#6-phase-35-제품-표면과-cutover) |
| 계획·설계 파일을 `PHASE → V3 PLAN → layer plan`으로 통합 | ✅ | 중복·완료·superseded 51개 제거, 지침·bootstrap·검증 도구 정렬 | [통합 결과](../pipeline/results/session_20260719_1556_planning_ssot_consolidation.md) |
| 개편된 지침·phase·설계·flow 문서 무결 점검·보완 | ✅ | 본체 무결 확인. wrapper 잔존 참조 11건·drift-audit 스캔 공백·AGENTS 팀표 v2 불일치 등 보완 적용, drift audit PASS. 개편+보완 커밋 `90858b4`(대표님 승인) · 라이브 cron(crypto-daily-retro) 소스도 승인받아 PHASE/CHECKLIST/PLAN 체계로 교체 완료 | [점검 결과](../pipeline/results/session_20260719_docstack_overhaul_audit.md) |
| 대표님 지시 수행 여부를 한 장에서 확인 | ✅ | 이 체크리스트 생성, 각 항목에 상세·증거 링크 연결 | 이 파일 |
| 문서 최신화+codex 전체 독립검수+보완 업그레이드 → 무결 판정 시 봇 재점화 (07-20 밤) | 🟡 | 밤샘 캠페인 진행 중 — A 문서 stale 전수조사·B codex 크리티컬 검수 병렬 가동. 무결 판정 전 재점화 금지 | [캠페인 로그](../pipeline/results/session_20260720_overnight_upgrade_campaign.md) · [건의 2026-07-20-02](../건의사항.md) |
| (07-23) 알고리즘 최종점검 — 전략·시나리오 타당성·익절/손절, "위아래 발라먹기" | ✅ | 3축 적대검수+grok+codex 감사: **전략·시나리오는 탄탄, EXIT/관리가 결함**(payoff 0.74·MFE 반납 −67%·불타기 1/7148·89% CONT). A6 숏 게이트 부실·롱측 차트패턴 부재 식별 | [감사 보고서](../pipeline/results/session_20260723_algo_audit_updown.md) |
| (07-26) 포획률·전략·시나리오 개선 ("사이즈는 메모만, 포획률부터") | 🟡 | **포획률 계측 1급화**(`3883fb1` — exit_reviews 에 peak_favorable_r·capture_ratio, `scripts/analysis/capture_audit.py` 분해 리포트) + **위험국면 사이징 ENTRY 배선**(`42d9159` — 완성된 방어가 라이브에서 죽어 있던 갭) + **구조 TF 하한**(`a2c35cc` — 3분봉 그리드(0.019%)가 수수료 바닥(0.242%) 안쪽인데 "major 레벨"로 읽히던 결함; 위치-앵커 소비자만 필터, 심판-봉 소비자는 지평 불일치라 의도적 미필터). 3렌즈 S0=0·3395 passed·봇 재기동 완료. **효과 미측정** | memory project_capture_rate_campaign · [사이징 확대 계획](memory project_sizing_scaleup_plan) |
| (07-26) 전면 업그레이드 /loop 캠페인 — "과적합·꼬인 알고리즘 싹 수술 + 이론값 기본 세팅 + 데이터 수집 확장(빗각·추세선·수평선·매물대·지지저항·이평선 등) + 전략·시나리오·포지션관리 전부 업그레이드, 완주까지" | 🟡 | **5배치 배포 완료(~14:20)**: ①DC-1 kline확장+SL-1 스톱전진 수술+C5′ VPVR 수수료술어(`ecf3c3cc..fa792400`) ②FEE-1 수수료 0.05% 현실화+PYR-1 불타기 Turtle 정합·쿠션바운드+HF-1 PIT(`a33d98de`) ③LV-1 abstain fail-closed+C3 졸업 이론값·계약CAS(`28cfbb51`) ④**수평 S/R 계보+EMA/빗각 organ+죽어있던 무기 3종(A/B/S) 부활 건전화**(`f18342d5`) ⑤튜닝 19다이얼+CVD fact·영속(`1f3869fe`·`8f9ee050`). 전 배치 다채널 검수(2렌즈+codex+grok — S0 2건 발견·전건 봉합). 이후 **~배치-11**(07-27 03:3x `71190fab` PID 35101): P2 큐 D0→O6→M10→M6→KX 완주 + KILL-1 kill 2축 분리(ADD deny 37%가 자기차단이었음을 실측) + `daily_loss:` 실처분 승격(`drawdown:`은 해제경로 부재로 관측 유지 — KILL-2 대기). 4채널 검수 S0 4건 전건 봉합·4891 passed. **대표님 정정(07-27) 반영: 수수료 71%는 증상, 본질=gross edge** → MK-1/M1 보류, 전면=진입확증·러너점화·시나리오. 오염 자백 2건(가짜 "MFE 0.000"·"라쳇 발화 0회" — 실제 0.30%) 정정 완료. 수술 원장·이월 SSOT=[DESIGN_PROFIT_BREAKTHROUGH.md](DESIGN_PROFIT_BREAKTHROUGH.md) §5-A | 라이브 실측: bar_flow delta_z 실값 유입·ADVERSE 102회·A_pullback 시나리오 69건(부활 확인) · 계좌 분해: gross −$240/수수료 −$582/회전 155× · **배치-12~16**(07-27 새벽~08:1x): ⑫RUN-1 abstain 귀속(계측, `867d7463`) ⑬**WPN-1 A5/A6 전제 구현 수술**(추세강도 게이트·되돌림 ATR화·닫힌봉 확증 — 발화 ~88%↓ 의도, `179b5cc8`) ⑭**ADD 규율 수술**(대표님 "먼지·연사·계획없는 추매" 지적 — venue 최소주문 필터·secondary 캡3·프레임 래치·품질 게이트·수수료 실익 증명, `ccea0ece`) ⑮⑯**전담팀 아키텍처 S1~S2**(대표님 비전 4건 → 설계 SSOT `08_manage/DESIGN_POSITION_TEAM.md` 2,143줄 + Charter 산출·영속·소비 재배선 — **포지션-정규화 문턱 라이브 실동**, `425da3de`·`804995f7`) ⑰**전담팀 S7 SignalFlow 계측**(position_signal_arrivals durable+reaper 동봉·저널 sparse 4키·거동 diff 0, `092ccc80`) ⑱**전담팀 S3 레벨-터치 판단층**(층1 봉합 1차 — barrier 뱅크 H1 접근-성격 조건부(82%/69% 셀만 억제·H1+ 지평 배리어만)·TP1_REACHED P4 강등·관측/판정 분리(BarrierRejectionRead)·억제 감사 sparse 키, 3채널(safety·quant opus+grok) S0/S1=0·4892 passed, `0280e401`, 봇 PID 2111 배포). ⑲**전담팀 S4 실현 액션 판단층**(층1 봉합 2차 — ADVERSE·REVERSAL 이중게이트(conviction∧proven) TIGHTEN 연화·완화하한 cross-band 확장·F6 barrier floor charter화(resolver 신설)·policy v3, 3채널 S1 3건 전건 봉합·4901 passed, `a070726a`, 봇 PID 37099 배포. ⚠️S8 선행조건 = λ̂ 분모 창-비정합 봉합). ⑳**전담팀 S5 ADD-2 통합 예산**(pyramid+secondary 한 풀(다이얼 병행 실동)·간격 ATR화(κ<1 공밴드 회귀 봉합)·⑧-1 희석 바운드 q≤Q·g/(fav−g)·⑧-2 partial-then-add 캡 구멍 봉합·MR secondary 금지(charter-first)·SECONDARY barrier_room — 3채널 S0=0·4913 passed, `a09a8bd3`, 봇 PID 71712 배포). 배치-11 효과 실측: ADD deny 중 kill_entries 461→**0건**. 전 배치 codex/grok 게이트 S0=0. ㉑**전담팀 S5-b 라쳇 blended-base**(§1.7-b 절벽 제거 — 계획 add 체결이 signal-exit 라쳇을 영구 정지시키던 결함, base=initial+계획체결합, 3채널 공격 6축 전부 반박실패·S0/S1=0·4917 passed, 커밋+봇 PID 86368 배포). ㉒**전담팀 S6 구조 리테스트 판단층**(⭐3렌즈가 1차안(role-flip 쿼리)을 프로덕션 no-op으로 반증 — 설계 ⑧-3 전제(앵커 생산자 부재)가 코드로 거짓 판명(positional role이 이미 공급). 재설계=positional 계약 producer-lock·2-닫힌봉 리테스트 전용 술어(S3b 미러)·구조-우선 add 밴드(스톱 클립)·라벨 귀인 정합, 3채널 S0=0·4922 passed, 커밋+봇 PID 11949 배포). ㉓**S8 선행 λ̂ 분모 봉합**(창-교집합·observed_at 축·노출정규화 rate_per_observation·부스러기 게이트 — 2채널 2패스 S0=0·4925 passed, 커밋+봇 PID 24033). ㉔**전담팀 S8 본체 SignalFlow 소비+스위칭 점화**(parameter-free excess `count>λ̂·w∧weapons≥2`(z_ref·k census-pending 유지)·REVERSAL 4카테고리 ≥3 점화(바 불변)·ADVERSE 가산·P4 hold grant 단일관문 경유·favorability flow 4인자 — 3채널(safety·quant opus+grok) 합류 S1 2건(hold 관문 우회·expected=0 과점화, grok 라이브 실측 6/20셀 λ̂=0 확증) 전건 봉합 + side별 λ̂ 자가캐치·disjoint baseline·저널 4키(§5.7 반증 경로)·다이얼 부팅트랩 봉합, S0=0·4942 passed, `984fd925`, 봇 PID 45902 배포 · [상세](../pipeline/results/session_20260727_s8_signalflow_consumption.md)). ㉕**전담팀 S9 Outlook 산출·저널링**(계측 전용 — outlook.py 7축 present-only 합성(증거강도 가중·forward-reweight prior)·결정 후 합성=거동 diff 0·저널 3키(provenance)·conformance_trough durable 단조 MIN — 3채널(quant learning_loop+safety opus+grok) **S0 1건 적발·즉시 봉합**(fold의 position_id 속성 부재 → chartered 포지션 보호 tick 중단, 앱 테스트 전원 charter-less라 잠복 — id SSOT+소비계약 테스트로 클래스 사멸) + giveback/proof tick-SSOT·room 게이트 분자 SSOT(barrier_room_atr)·no_evidence/stale trough 오염 게이트 전건 봉합, 4955 passed, `393f4e65`, 봇 PID 69548 배포, **라이브 probe: 5포지션 trough 실착륙·에러 0** · [상세](../pipeline/results/session_20260727_s9_outlook.md)). 전담팀 잔여 = S10(Outlook degree 배선 — F6 사분면·revision 비단조·trough 밀도 3건 선판정) |
| (07-26) 코덱스 감사 + "일 +10% 이상" 목표 고정 통합 설계파일 작성 ("한계 설정 말고 크게") | ✅ | **설계 문서 산출·목표 고정 반영 완료**([DESIGN_PROFIT_BREAKTHROUGH.md](DESIGN_PROFIT_BREAKTHROUGH.md)) — 목표 = 일 +10% 이상 고정, 전 게이트를 목표 역산으로 설계. 수익 방정식 + "+10% 하루의 해부"(러너 1~2개×3R+×3% 주엔진·베이스 북 흑자·장내 복리), 현재 실측 E[net R] −0.141R·일 8~36건·5일 −14.38R. 게이트 G0(P2 큐)→G1(베이스 북 흑자화)→G2(러너 공장+사냥)→G3(사이징 6배 🔒)→G4(차별화 축)→G5(수익 게이트), 완성 기준 10항(기준 9=일 +10% 분포). 게이트 실행·SSOT 편입은 대표님 판단 대기 | 원장 직접 쿼리(07-26)·[코덱스 감사](../pipeline/results/session_20260726_0730_deferred_contract_shadow_readiness_audit.md) |
| (07-26) 이월 계약 보완과 정교한 shadow 데이터 기반을 먼저 완성 | 🟡 | **감사·문서 반영 완료, 구현 대기.** flow producer·ADVERSE/REVERSAL·manual kill은 이미 실배선. 실제 잔여=M6 secondary/reverse 종단, M7 proposal trace·06/07 route, O6 provenance, M10 lifecycle/restart, drawdown 반사실 평가, 전 경로 evidence-capture | [중앙 실행 큐](PLAN.md#phase-2-승격용-데이터-준비-큐-2026-07-26) · [감사 증거](../pipeline/results/session_20260726_0730_deferred_contract_shadow_readiness_audit.md) |
| (07-23) "먹을때크게·자를때빠르게" 수술 (codex+grok 동시활용·재가동 전 결함 해결) | ✅ | **#2 라쳇**(가격-피크 게이트·runner↑·구조우선, 3채널 S0=0 `e431856`·`7592a6e`) + **#1-a journal 공존버그**(codex 발견 `a406344`) + **#1-body PYRAMID 부활**(permission-only, 3채널+quant S1 근본수정 `b102564`·`ed76c88`) + **#3 net-BE**(`b06bc02`). 조기-BE·crash-replay·A6게이트·#4는 후속. **효과=재가동 페이퍼 관측 후 측정(미단정)** | [수술 설계·상태](../pipeline/results/session_20260723_pyramid_revival_design.md) · memory project_winner_capture_surgery |
| (07-25) "최근 청산내역 보고 지금 시스템이면 어땠을지 예측·회고, 부족한 부분 찾자" → 청산 결함 2종 수정 | ✅ | **실측 반사실**(exit_reviews 95건): 현 시스템 post-S1 **+2.89R·승률65%**(pre-S1 −12.0R·35%)로 개선됐으나 병목 이동 — **missed_runner 45%**(트레일이 정상 눌림에 승자 절단: BNB숏 peak+0.59R→+0.2R 청산→이후+2.24R) · **premature_stop**(structural_invalidation 후 reclaim, BNB 4건). **A**(`aa77b84`) 러너 트레일 3단 trend-strength 다이얼(regime TREND+구조 intact→wide 3.0, 순수 widening) · **B**(`17f770e`) invalidation 1봉 reclaim hold. 3렌즈 **S0=0**·보완 `23894ac`·pytest **3296**. **효과 미측정(페이퍼 대기)** | [설계·검수](08_manage/EXIT_runner_hold_and_reclaim_design.md) · memory project_final_10pct_roadmap |
| (07-25) 다른 세션 scenario_store 작업 마무리·통일·워크트리 정리 | ✅ | **작업 검증**: db-lock 근본수정(`fd19876`→`432bea3`) + Layer-0 dead-scenario reaper(`c67f776`→`b989750`, ticks 배선+prune 스크립트+테스트 337줄) 병합 확인·pytest **3315**. **🔴배포갭 발견**: 커밋만 되고 재시작 안 돼 봇이 26,143 불멸 시나리오 스캔에 갈려 **stall**(CPU 60~100%·17분 무진전·포지션 관리 중단). **복구**: 정지→`prune --apply --vacuum`(24,159→**67행**, 안전검사 전부 0)→재시작 → DB 124MB→**7MB**·CPU→0.4%·lock에러 0·manage 재개. **워크트리 3개 제거**(패치 백업 후)·병합/폐기 브랜치 9개 삭제(잔존=main·feat/flow-v3-baseline·codex-m11-ref) | memory project_scenario_store_layer0_reaper |
| (07-25) "이긴 걸 키워야 고수익 — 불타기 정교하게(끝물·즉시털림 금지)" B1 구조-확인 불타기 | ✅ | **실측 정정**: 설계 근본원인(BE out-rank) 반증 — BE 3회만 선출·PYRAMID 저널 0회=**생산 자체 0**(트리거 협소). 해법=S3b 반대면 **continuation-break 트리거**(measured move, forward_barrier 필수) + 끝물 5축(favorable_max 2.0R·adverse-context 5팩트 배제·barrier-room·소진배제·감소사이징). 3렌즈(safety+quant+grok) **S0=0**·pytest **3284 PASS**. §3.4 스탑=기존 scaling_cap 커버(코드 무변경). **효과=재가동 페이퍼 관측 후 측정(미단정)** | [설계·검수](08_manage/B1_structure_pyramid_design.md) · memory project_final_10pct_roadmap |
| (07-26) Claude 중단 작업 인계 — TP/SL 좌표를 전략별 판단 개시 구역으로 전환 | ✅ | 좌표=P4 판단 사실, 기존 P3 부분익절·P5 확인형 ADD 공존, P0/P1·resting SL 불변. 구조 목표 runtime fee/identity/실체결 하한·부모보호 6축 crash-resume·expired READY reservation 원자 release까지 봉합. 최종 독립 REFUTE 반영 후 accepted S0~S2=0, **3515 passed**, 코드·테스트 `44a0c7e5`. 봇/운영DB/.env 미변경 | [완료 증거](../pipeline/results/session_20260726_tp_sl_judgment_zone_and_cost_floor.md) · [04 계약](04_scenario/plan.md#g11--구조-좌표의-관리-판단구역-handoff-대표님-2026-07-26-완료) · [08 계약](08_manage/plan.md#mf7--tpsl-판단-개시-구역-대표님-2026-07-26-완료) |

## 지금 남은 실행 순서

| 순서 | 작업 | 상태 | 상세 |
|---:|---|---:|---|
| 1 | 42i-c conviction 4그룹 생산자 + 실제 LevelBook | ✅ | [`3379de9` 결과](../pipeline/results/session_20260719_slice42ic_conviction_producers.md) |
| 2 | 42i-d soft facts + REGIME_TRANSITION | ✅ | [`13b4798` 결과](../pipeline/results/session_20260719_slice42id_soft_facts.md) — 1781 passed·3채널 S0=0 |
| 3 | 42i-e disqualifier evaluator (조기컷 arming·귀인=M9 이관) | ✅ | [`a30e00f` 결과](../pipeline/results/session_20260719_slice42ie_disqualifiers.md) — 1809 passed·전 채널 S0=0 |
| 4 | 42i-f ADD 계획 조립 | ✅ | [`c55d8bd` 결과](../pipeline/results/session_20260719_slice42if_add_assembly.md) — 1847 passed·전 채널 S0=0·이중 ADD 잠금 완성 |
| 5 | 42i-g ADD 06/07 실행 경로 | ✅ | [`a172f09` 결과](../pipeline/results/session_20260719_slice42ig_add_execution.md) — 1859 passed·전 채널 S0=0·다중-parent 보호 완결 |
| 6 | 42i-h kill_exit·REVERSAL/ADVERSE detector | 🟡 | **07-26 현행 대조:** flow store→PIT reader→manage는 실배선되어 detector가 min-n 충족 시 발화하도록 구성됐고 `manual:` kill은 실제 flatten 활성. 잔여는 `drawdown:` counterfactual evaluator와 처분 승격(🔒대표님 승인), `daily_loss:` 별도 처분, 장기 factor evidence journal | [`8564cf9` 원설계](../pipeline/results/session_20260719_slice42ih_killexit_flow.md) · [현행 감사](../pipeline/results/session_20260726_0730_deferred_contract_shadow_readiness_audit.md) |
| 7 | 42j MF6 상황·액션 충돌 매트릭스 | ✅ | a+b [`4598041`](../pipeline/results/session_20260720_slice42jab_conflict_matrix.md)(231쌍 전수 잠금·CANCEL_RESTING) + c/d `1bb4e22`(F3-stale·§4.4 정밀화·kill 셀) — 2209 passed·전 채널 S0=0 |
| 8 | Phase 1 전체 완료 게이트 재검증 | ✅ | 게이트 7항목 전부 통과 — [감사](../pipeline/results/session_20260720_phase1_gate_audit.md) · [M9 완결·통과 판정](../pipeline/results/session_20260720_m9_attribution_phase1_close.md) (2268 passed) |
| 9 | paper-shadow 수익 게이트 | 🟡 | **V3 단독 가동(cutover 07-20 05:04)** — V2 중단. 현재 원장은 진단용 provisional이며 P2-D0~D1 준비 게이트 통과 뒤 기록을 promotion-grade 기준선으로 삼아 PF/net-R을 판정 |
| 10 | Phase 3 Dashboard·Phase 4 Telegram 관제·Phase 5 V2 정리 | 🟡 | 최소 V3 대시보드 직독·텔레그램 4종은 cutover 동반 완료. V2 코드 정리는 `5dbc104`로 선집행. 전용 제품 표면은 대표님 승인 후 | [전체 승격 순서](../PHASE.md#3-전체-승격-순서) |

## 갱신 규칙

1. 대표님이 새 구조·기능·정리 지시를 내리면 이 표에 **의도 단위 한 줄**을 추가한다.
2. 세부 task를 이 파일에 복제하지 않고 owning plan과 session evidence를 링크한다.
3. 테스트·실코드·runtime composition 증거 전에는 ✅로 바꾸지 않는다.
4. 일부만 끝났으면 🟡, 선행 작업 전이면 ⬜, 대표님 승인이 필요하면 🔒로 유지한다.
5. `PHASE.md` 또는 `PLAN.md`와 충돌하면 해당 권위 문서를 먼저 고친 뒤 이 체크리스트를 동기화한다.
