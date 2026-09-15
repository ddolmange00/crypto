# PLAN — crypto (열린 작업만)

> 규격 = `~/aibrain/main/instructions/PROJECT_LAYOUT.md` §2. **열린 것만 적는다.** 닫히면 줄을 지우고 [CHANGELOG.md](CHANGELOG.md)에 한 줄.
> 커서 = [aibrain/state/STATUS.md](aibrain/state/STATUS.md) · 완료 = [CHANGELOG.md](CHANGELOG.md) · 화면 = [docs/plan.html](docs/plan.html) · 안전선·명령 = [AGENTS.md](AGENTS.md) · 구조 = [ARCHITECTURE.md](ARCHITECTURE.md).
> **신설 2026-09-15.** 이전 계획은 `PHASE.md`(22KB)·`01_flow_V3/PLAN.md`(143KB)·`01_flow_V3/CHECKLIST.md`(100KB)에 3중으로 흩어져 있었고 85%가 닫힌 항목이었다. **원문은 삭제하지 않았다** — 세대 판정은 §9, 보존 대상은 [docs/research/README.md](docs/research/README.md).
> 경로 표기는 **RF1(2026-09-14) 이후 새 패키지 이름**을 쓴다(`observe→market_data`·`levels→structure`·`scenario→setup`·`execute→execution`·`manage→position`·`learn|replay→research`·`infra→storage`). 구 이름은 `_legacy_paths.py` 별칭이며 한 릴리스만 유지된다.

## 0. 큰 그림 — 무엇을 만들면 끝인가

**최종 완성 형태 (측정 가능)**

> **paper-shadow 런타임(mainnet 공개데이터 · 주문·서명 코드 0)이 무인 가동되면서 측정 사다리 M0~M3 를 통과한 상태.**
> M0 = 고유 기회·부분청산·종결·비용·평가자산·PIT 계보가 서로 맞는다.
> M1 = 미사용 holdout 에서 비용 후 셀 엣지와 계좌 로그 성장 **하한 > 0** (예: +0.2R·σ1.2R 이면 **343 고유 기회** 필요).
> M2 = 비중첩 달력월 로그수익 평균 **하한 ≥ log 1.5**.
> M3 = **일 기하평균 하한 ≥ 10%** (예: +12%·σ0.10 이면 **293 KST 달력일** 필요). +3·5% 는 이정표.
> M4 = 기하평균 하한 ≥ 20% **∧** P(일수익 ≥ 20%) 하한 ≥ 95% — **연장선**.
> 단계당 오류예산 α = 0.0125. 분모는 전체 KST 달력일(무거래일·파산 포함, 자정 평가 미확인을 0 으로 채우지 않는다).
> 근거: `01_flow_V3/DESIGN_V2_REBUILD.md`:346,357 (§15.3·§15.4, 대표님 2026-09-08 판정 반영본).

**질적 완성 기준(구세대이나 유효)** — `01_flow_V3/PLAN.md`:215: "페이퍼에서 (전략 × 상황)별 net-R·payoff 가 목표를 넘고 · 저품질 = 진입 0 / 고품질 = 크게 · 안전 불변식(mainnet 차단·kill·SL no-retreat·청산버퍼)이 코드에 실재 · 각 전략이 자기 최적 시나리오·관리와 1:1 로 묶여 발화."

**실거래는 이 형태에 포함되지 않는다** — `PHASE.md`:36 "Mainnet/live trading | 영구 차단".

| ID | 목표 | 완성 기준 | 관련 항목 |
|---|---|---|---|
| BP-1 | **측정 신뢰(M0)** — 원장이 서로 맞는다 | 부분청산 후 multi-parent 보호 topology · capture digest 결속 · counterfactual 전종 · disk-full/복구 matrix 완결 | EVID-1~4 |
| BP-2 | **양의 엣지(M1)** — 미사용 holdout 에서 하한 > 0 | 승격 증거 생산 + 경제 판정. acceptance 미생산 13 → INCONCLUSIVE 해소 | PIPE-4 · PIPE-6 |
| BP-3 | **전략·시나리오·관리 품질** (대표님 09-14 우선순위 ①) | 패밀리별 관리 정책이 같은 진입의 전체 보상으로 비교되고, 사이징이 성장 최적 해를 따른다 | PIPE-5 · PIPE-7 |
| BP-4 | **리플레이·실험 하니스** — 같은 입력이 같은 결과 | 멀티심볼 공유자본 재생 byte-identical · 전체 가속률·배치 병렬 | PIPE-1 · PIPE-2 · PIPE-3 |
| BP-5 | **M2~M4 평가와 승격 판정** | S18 이 용량·안정성까지 판정하고 Phase 2 승격 게이트를 연다 | PIPE-8 · PIPE-9 |
| BP-6 | **라이브 무인 운영** — 레인이 죽지 않는다 | 영수증 유실 0 유지 · 관제 위임·keepalive · 표면이 판단 근거를 그대로 보여줌 | PERF-1 · PIPE-9 · DESK-1~4 |
| BP-7 | **문서 1세대화** — 계획이 한 곳 | 큐 3중화 해소 · 목표 수치 SSOT 1개 · 구 경로 참조 0 | DOC-1~6 |

**완성 목표 형태 — 파이프라인 10단.** 완성 = 아래 10단이 한 줄로 이어지고 각 단의 열린 항목이 0이 된 상태.

`market_data → structure → strategies → setup → entry → risk → execution → position → research(learn) → research(replay)`

변이 경로 불변식: 리스크 **증가** = `(entry|position) → risk 승인 → execution` · 리스크 **감소** = `position → execution`(kill 도 탈출을 막지 못한다).

## 1. 슬라이스 표

| # | 슬라이스 | 상태 | 내용 | 승인·전제 |
|---|---|---|---|---|
| V1 | V3 이론적 완성 → cutover | 완료 | Phase 1 게이트 7/7 (2026-07-20), V2 코드 `5dbc104` purge | 대표님 2026-07-20 |
| S01–S05 | V2 rebuild 기반 계약 | 완료 | 집계 교정 · 데이터 capability·시간 계약 · 공통 경제기하 · 다중심볼 공유자본 리플레이 · 생애·실험 하니스 (회귀 6619) | 대표님 2026-09-08 판정 5건 |
| S07–S09 · S16a–e | 배분 · 무기 패밀리 · Desk v2 | 완료 | Ledoit-Wolf 공동 배분 · 19무기 family 선언 · Desk 5화면 | 〃 |
| U0–U15 | 09-13 업그레이드 캠페인 | 완료 | TF 시간지평 SSOT·캔들 이력 저장소·kinetics·추정 청산·구조 게이트·구조 스탑·관리 수리 | 대표님 2026-09-13 04:1x |
| RF·S′·I·D·T | 09-14 세대 | 완료 | 코드 지도 + 도메인 이름 재배치(RF0/RF1) · 시나리오 정합 관리(S1′~S3) · 라이브 레인 성능(I1~I4) · 데스크 무계산화(D1~D3) · 트레이더 진단(T1) | 대표님 2026-09-14 02:2x 우선순위 |
| **S06·S10·S11·S12** | 측정 · 집행 잔여 | 진행 중 | 가속률 · RS OOS · 펀딩 표본 · historical A/B 경제 판정 | — |
| **S13·S15** | 관리 · 사이징 | 열림 | 패밀리별 관리 정책 · 성장 최적 사이징 | S12 후 |
| **S14·S17** | 승격 증거 · 관제 | 열림 | 유효 표본·승격 증거 생산 · keepalive·재무 kill 재정의 | S13 후 |
| **S18** | M2~M4 평가 | 열림 | 용량·안정성 판정 → Phase 2 승격 게이트 | S14 후 |

## 2. PIPE — 파이프라인 슬라이스

| ID | 항목 | 상태 | 출처 |
|---|---|---|---|
| PIPE-1 (S06) | 리플레이 **전체 재생 가속률·초기 색인·배치 병렬화** 잔여 (확정봉 캐시·Hurst 로그수익률 캐시는 채택, ADX 전체 봉 캐시는 비용 근거 부족으로 기각·원복) | in_progress | `01_flow_V3/PLAN.md`:30 |
| PIPE-2 (S11) | 패밀리④ 자료 계약 — **8시간 펀딩 표본의 의미**와 패밀리 전체 | in_progress | 〃:31 |
| PIPE-3 (S10) | RS/lead-lag OOS·coverage — 실행 계수 `conditional_tilt_r = 0.0`, **INCONCLUSIVE 유지** | in_progress | 〃:32 |
| PIPE-4 (S12) | 총비용 집행 — **historical 노출·경제 비교**(고정 KST 09-03~09 A/B 실행 중, 경제 판정 미완료) | in_progress | 〃:33, :1083 |
| PIPE-5 (S13) | 패밀리별 보유·트레일·부분청산·ADD 정책 — 실체결 손익 비대칭 공동 진단(최근 30종결: 평균 순익 +15.60 / 평균 순손실 −29.94 USDT, 수수료/승인위험 중앙값 0.221R) | open | 〃:38 |
| PIPE-6 (S14) | 성과 귀속·유효 표본·**승격 증거 생산** — acceptance 미생산 13 → INCONCLUSIVE 해소 | open | `DESIGN_V2_REBUILD.md`:274 |
| PIPE-7 (S15) | 성장 최적 사이징(R4 §2·§3) — `RiskLimits` → 정책 버전, 파산 terminal 원장화 | open | 〃:275 |
| PIPE-8 (S18) | **M2~M4 용량·안정성 평가** — 최종 승격 판정 | open | 〃:278 |
| PIPE-9 (S17) | 관제 위임·keepalive + 재무 kill 재정의(UCB·e-process) | open | 〃:277 |

## 3. EVID — Phase 2 승격 증거

| ID | 항목 | 상태 | 출처 |
|---|---|---|---|
| EVID-1 (P2-D0/I10a) | evidence capture + recovery matrix — multi-parent 보호 topology · capture root/content digest 결속 · suppressed/reversal counterfactual · disk-full·backup/restore 복구 | in_progress | `01_flow_V3/PLAN.md`:486 |
| EVID-2 (P2-O6) | `EventWindowFact` 를 snapshot→setup→risk→position→journal **한 revision** 으로 결속 | in_progress | 〃:497 |
| EVID-3 (P2-M7) | LLM proposal durable outbox/trace · strict parser · deterministic fallback | open | 〃:508 |
| EVID-4 (P2-D1) | data-ready E2E semantic replay → **promotion-grade 누적 기준시각 기록** | open | 〃:510 |

> **M0 는 아직 통과가 아니다** — `PHASE.md`:97 "…완결되지 않아 현재까지 쌓인 원장은 승격·임계 튜닝의 최종 증거로는 **잠정 데이터**다".

## 4. PERF — 라이브 성능 · 안정

| ID | 항목 | 상태 | 출처 |
|---|---|---|---|
| PERF-1 (I5) | `source_raw_retention` prune 를 레인 밖 + 인덱스로 이전 — **현재 7일 기본값으로 revert 됨**. 09-15 02:12 라이브에서 `SourceWriteQueueTimeout … this receipt has no second copy` 1초에 7회 재발 + `exit_review` 백그라운드 68.83s | open | 커밋 `994b2037` 메시지 (**권위 문서 미기재** — DOC-1) |

## 5. DESK — 화면 · 표면

| ID | 항목 | 상태 | 출처 |
|---|---|---|---|
| DESK-1 (S16-c) | 정기 오케스트레이터 same-minute `exclusive-per-project` 충돌 **미실증** | in_progress | `01_flow_V3/PLAN.md`:34,35 |
| DESK-2 | `DESIGN_DESK_V2.md` **§23(DX07 이미지 기반 5화면)은 계획이며 아직 배포되지 않았다** | open | `DESIGN_DESK_V2.md`:11 |
| DESK-3 | 관찰·자가발전 **빈 상태**·시장 길이 차이 검수 | open | `01_flow_V3/PLAN.md`:1045 |
| DESK-4 | 자동매매 화면 `운영 / 분석 / 전략` (09-11 승인·구현 중) | open | 〃:1058 |
| DESK-5 | DX09 이월 항목 포함 통합·인계·운영 반영 | open | 〃:146 |

## 6. DOC — 문서 1세대화

| ID | 항목 | 상태 | 출처 |
|---|---|---|---|
| DOC-1 | **09-14 세대 전체가 권위 문서에 없다** — RF0/RF1·S1′/S1x/S2′/S2b/S2c/S3·F1·I1~I5·D1~D3·T1/T2·P0 커밋 30여 건이 `PHASE.md`·`PLAN.md`·`CHECKLIST.md` 어디에도 ID 로 등장하지 않는다(grep 0건). `I5` 는 커밋 메시지에만 존재 | open | 실측 `git log` vs 세 문서 |
| DOC-2 | **큐 3중화** — `01_flow_V3/PLAN.md` §21(S01~S18) · §41(09-13 U 캠페인) · §75(09-11 DX00~DX09). 어느 ID 로 보고할지 미정의 → S-ID 하나로 정규화 + U/DX 매핑표 1개 | open | 〃:21,41,75 |
| DOC-3 | **목표 수치 3갈래** — `DESIGN_PROFIT_BREAKTHROUGH.md` §0.3 "일 +10%" vs `DESIGN_V2_REBUILD.md`:346 M 사다리 vs `PLAN.md`:361 "일일 +50% 이상". SSOT 를 M 사다리 하나로 못 박고 나머지는 역사 표기 | open | 세 파일 |
| DOC-4 | **"현재 bot/collector 는 OFF" 가 거짓 상태** — `PLAN.md`:968·`CHECKLIST.md`:111. 실측은 가동 중(09-15 02:12 scan tick #254, WAL mtime 11:12 KST). 2026-08-18 스냅샷 문단이 그대로 남음 → 삭제, 상태는 `./ctl bot status` 실측으로만 | open | 두 파일 vs `logs/v3_runtime.log` |
| DOC-5 | **`ARCHITECTURE.md` 자기 모순** — :3 "코드는 아직 이동하지 않았다" vs :35 "R1 이동 완료 2026-09-14". 실측은 이동 완료 → :3 삭제 | open | `ARCHITECTURE.md`:3,35 |
| DOC-6 | **구 패키지 경로 참조 대량 잔존** — `PLAN.md` 전반·`session_20260914_entry_structure_pipeline.md` §8 이 `observe/`·`levels/`·`scenario/`·`manage/`·`learn/`·`infra/` 를 소유 파일로 지정. shim 은 한 릴리스만 유지 | open | `_legacy_paths.py`:1 |
| DOC-7 | `PHASE.md` "Immediate next task" 칸이 이틀 뒤처짐(U9-c·U8·U3 이 진행 중이라 적었으나 셋 다 착륙) → 이 `PLAN.md` 링크로 축약, 상태 복제 중단 | open | `PHASE.md`:5,22 |
| DOC-8 | 열린 슬라이스가 완료 체크박스 `[x]` **문장 내부에 매립**(`PLAN.md`:34 한 줄에 S13~S18 6건) → 각자 행으로 승격(이 파일 §2 가 그 결과) | open | 〃:34 |

## 7. OWN — 대표님 결정 대기

| ID | 항목 | 내용 |
|---|---|---|
| OWN-1 | **목표 수치 SSOT** | 북극성이 "일 +20% 안정 / 최소 월 +50%"(09-07 지시)인데 실행 판정은 M 사다리(M3 = 일 기하평균 하한 10%)로 되어 있고, 구 문서에는 "일 +10%"·"일일 +50%"도 살아 있다. **어느 것을 판정식으로 쓸지** 한 줄 확정이 필요하다(DOC-3). |
| OWN-2 | **문서 세대 정리 범위** | 폐기 6문서(약 420KB)를 `docs/research/` 로 옮길지, 제자리에 폐기 헤더만 붙일지. **실측**: 그중 4개가 살아 있는 실행 큐(`PHASE.md`·`PLAN.md`·`CHECKLIST.md`)에서 직접 참조되고(각 3·2·1·1건), 저장소 전체로는 **md 38개**가 이 6문서를 참조한다. 옮기면 38파일 참조를 같은 작업에서 전부 고쳐야 한다(반쪽짜리 금지) → [docs/research/README.md](docs/research/README.md). |
| OWN-3 | **PERF-1(I5) 우선순위** | 라이브에서 영수증 유실이 재발 중이다(09-15 02:12 실측 7회/초). 09-14 우선순위 ①(전략·시나리오·관리)보다 먼저 볼지. |

## 8. 안전 경계 (불변 — 이 계획이 바꾸지 않는다)

mainnet 실발주 **영구 차단**(주문·서명 코드 0 + arch test) · kill 우회 금지 · mutation 단일경로 · SL no-retreat · 청산버퍼. 기동·재기동·중지·`scan-once`·smoke 는 대표님 승인 후 `./ctl` 로만. 상세 = [AGENTS.md](AGENTS.md).

## 9. 현행 판정 (설계 문서 6세대 병존 해소 — 2026-09-15)

| 세대 | 문서 | 판정 | 근거 |
|---|---|---|---|
| 1 (07-16) | `01_flow_V3/README.md` | 부분유효(역사) | Phase 1 완료(`PHASE.md`:107). 파이프라인 번호 SSOT 만 살아 있음 |
| 2 (07-29) | `DESIGN_GROUND_UP.md` · `SYSTEM_AUDIT.md` · `CODEX_SYSTEM_DESIGN.md` · `REPLAY_LAB_DESIGN.md` | **폐기(근거 보존)** | 자기 선언 — "구현 중단 상태" / `status: discussion_draft` · `authority: non-SSOT … until owner adoption` |
| 3 (07-26) | `DESIGN_PROFIT_BREAKTHROUGH.md` | 부분유효 | G0~G5 는 `PHASE.md` §5 에 편입. **§0.3 "일 +10%" 는 M 사다리와 충돌 → 폐기 헤더 필요** |
| 4 (08-16) | `DESIGN_FLESH_AND_SKIN.md` | **폐기(완료됨)** | F-1~F-8 전부 `[x]`, 2026-08-18 방향 전환 |
| **5 (09-08)** | **`DESIGN_V2_REBUILD.md`** | **현행 — 설계 근거 + 목표 정의** | 자기 선언 `adopted 2026-09-08 … 실행 중` / `authority: 실행 큐 권위는 PLAN.md §V2 rebuild` |
| 5b (09-11) | `DESIGN_DESK_V2.md` | 현행(부분) | 권위 = V2_REBUILD §9·§11 S16 행. **§23 은 미배포** |
| **6 (09-13)** | **`01_flow_V3/PLAN.md` §41~ 09-13 캠페인 절** | **현행 — 실행 큐** | "상태: 실행 중". DX00~DX09 를 하위 큐로 흡수 |
| **7 (09-14)** | **문서 없음** — 커밋 + 워커 브리프 | **현행이나 무문서** | DOC-1. 이 `PLAN.md` 가 그 빈자리를 대신한다 |
| — | `flow_V2/` 전량 | 폐기 | `PHASE.md`:63 "역사 설계 문서다 … V3 목표·진행 권위가 아니다" |

**결론**: 지금 실행 근거 = **`AGENTS.md`**(안전선·우선순위·명령) + **이 `PLAN.md`**(열린 큐) + **`DESIGN_V2_REBUILD.md`**(목표 정의·설계 근거). `PHASE.md` 는 Phase 게이트만 소유하고 커서는 `aibrain/state/STATUS.md` 가 소유한다.
