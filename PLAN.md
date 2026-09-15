# PLAN — crypto (열린 작업만)

> 규격 = `~/aibrain/main/instructions/PROJECT_LAYOUT.md` §2. **열린 것만 적는다.** 닫히면 줄을 지우고 [CHANGELOG.md](CHANGELOG.md)에 한 줄.
> 목표 정본 = [STRATEGY.md](STRATEGY.md) · 커서 = [aibrain/state/STATUS.md](aibrain/state/STATUS.md) · 화면 = [docs/cryptoplan.html](docs/cryptoplan.html) · 안전선 = [AGENTS.md](AGENTS.md) · 코드 지도 = [ARCHITECTURE.md](ARCHITECTURE.md)·`STRATEGY.md` §16.
> **2026-09-16 재작성.** 계획은 목표(STRATEGY.md)에서 파생한다. 계획이 목표를 바꾸지 않는다. 옛 ID 30건(PIPE/EVID/PERF/DESK/DOC/OWN)은 §2 "옛" 칸으로 전부 이관했고 매핑 원문 = `docs/research/2026-09-16-target-v1/MIGRATION.md`.

## 0. 큰 그림 — 무엇을 만들면 끝인가

**최종 완성 형태** (`STRATEGY.md` §0-1 원문)

> paper-shadow 런타임(mainnet 공개데이터 · 주문·서명 코드 0)이, 같은 관측·같은 정책에서 같은 결정을 내리고 진입·추가·보유·축소·청산을 한 캠페인으로 관리하면서, 측정 사다리 M0→M1→M2→M3를 통과한 상태. 목표 함수 = 비용·펀딩·미실현손익을 모두 넣은 계좌의 지속 가능한 로그 성장.

**판정식** = 측정 사다리(`STRATEGY.md` §0-2 D-1): M0 측정 신뢰 · M1 미사용 holdout 비용 후 엣지 하한 > 0 · M2 월 로그수익 하한 ≥ log 1.5 · **M3 일 기하평균 하한 ≥ 10%** · M4 ≥ 20% 연장선. 실거래는 포함되지 않는다(`AGENTS.md` §1).

| 목표 | 완성 기준 | 귀속 ID |
|---|---|---|
| G1 목표·계약 동결 | 헌장·용어·플레이북·관리·리스크·반례가 한 정본에 있고 충돌 0 | D01–D06 |
| G2 저장소 대조 | 28반례 × 기존 테스트, 19무기 × 5플레이북 코드 매핑, 데드코드 표시 | D07 |
| G3 기반 정합(M0) | PIT·이력·회계·기록 레인이 같은 revision·같은 시각을 끝까지 전달 | I01·I02·I03·I11 |
| G4 PB01 수직 경로 | 눌림 구축→재개 불타기→구조 보호→복기가 원천부터 종결까지 이어짐 | I04·I08·I09·I05 |
| G5 나머지 플레이북 | PB02~05가 공용 부품으로 연결, 양방향 장부 능력 판정 | I06·I07·I10 |
| G6 증거·승격(M1~) | 재생·지표 생산자·동결 정책 비교가 PASS/FAIL/INCONCLUSIVE를 낸다 | I12·I13·I14 |
| G7 무인 운영·인수 | 관제·LLM 근거·복구 시험·문서 재생성 | I15·I16·I17 |
| G8 연구(주력과 분리) | 양방향 무손절 비교·포지셔닝·RS·장기 평가 | R01–R04 |

**파이프라인 10단** `market_data → structure → strategies → setup → entry → risk → execution → position → research(learn) → research(replay)`. 리스크 증가 = `(entry|position)→risk→execution`, 감소 = `position→execution`.

## 1. 슬라이스 표

| # | 슬라이스 | 상태 | 내용 | 승인·전제 |
|---|---|---|---|---|
| V1 | V3 이론적 완성 → cutover | 완료 | Phase 1 게이트 7/7 (07-20), V2 purge | 07-20 |
| S01–S09·S16 | V2 rebuild 기반·배분·패밀리·Desk | 완료 | 집계 교정·데이터 계약·경제기하·공유자본 리플레이·Ledoit-Wolf·19무기 family·5화면 | 09-08 |
| U0–U15 | 09-13 업그레이드 | 완료 | TF SSOT·캔들 저장소·kinetics·추정 청산·구조 게이트·구조 스탑·관리 수리 | 09-13 |
| RF·S′·I·D·T | 09-14 세대 | 완료 | 코드 지도·도메인 재배치·시나리오 정합 관리·레인 성능·데스크 무계산화 | 09-14 |
| **W1 D01–D07** | 목표 동결·저장소 대조 | 진행 중 | STRATEGY.md 채택(D01–06) + 코드 대조·큐 동결(D07) | 09-16 |
| **W2 I01–I17** | 기반 정합 → PB01 수직 → PB02~05 → 증거 → 인수 | 열림 | §2 순서. 날짜는 목표, 완료는 증거로만 | D07 후 |
| **R01–R04** | 연구(주력 인수와 분리) | 열림 | 양방향·포지셔닝·RS·장기 평가 | 자료 적격 후 |

## 2. 작업 ID (상세 = `docs/research/2026-09-16-target-v1/PLAN.md` 같은 ID · 반례 T = `STRATEGY.md` §13)

| ID | 주차 | 작업 | 선행 | 수용 시험 | 옛 ID | 상태 |
|---|---|---|---|---|---|---|
| D01 | W1 | 목표 헌장·용어·권한 정합 | — | 충돌 0 · 수익목표≠개발완료 | OWN-1 DOC-3 | 🟡 STRATEGY.md §0–§2 |
| D02 | W1 | 관측·구조·국면 계약 | D01 | 입력/단위/시각/갭/미측정 정의 | EVID-2 PIPE-2 | 🟡 §3–§4 채택 · 코드 대조=D07 |
| D03 | W1 | 플레이북 5종·19전략 처분 | D01 D02 | 템플릿마다 논지·트리거·보호·추가·청산·반례 | PIPE-5 | 🟡 §5·§14·§15 |
| D04 | W1 | 캠페인·동적 관리·개정 규칙 | D03 | T07–T18 전이 일관 | PIPE-5 | 🟡 §6 |
| D05 | W1 | 리스크·비용·양방향 연구 계약 | D03 | net/gross·평단/구조보호·손실/미실현 분리 | PIPE-4 PIPE-7 OWN-1 | 🟡 §7–§9 |
| D06 | W1 | 알파 검증·반례·파라미터 동결 | D04 D05 | 소비만 하는 승격지표 0 · 미측정=INCONCLUSIVE | PIPE-6 PIPE-8 EVID-4 | 🟡 §10·§12·§13 |
| D07 | W1 | 저장소 대조·미완료 큐 동결 | D06 | 옛 ID 미분류 0 · 새 ID마다 owner·deps·시험 | DOC-1 2 4 5 6 7 8 OWN-2 3 | 🟡 §14–§16 실측 완료(반례 COVERED 21·PARTIAL 5·MISSING 2, 데드 후보 12, 미참조 심볼 174) |
| I01 | W2 | 실시간 기록·retention 병목 | D07 | T03 T26 | PERF-1 EVID-1 | ⬜ |
| I02 | W2 | 프레임·이력·상태 계약 연결 | D07 | T01–T06 | EVID-2 PIPE-2 | ⬜ |
| I03 | W2 | 구조 앵커·시나리오 원본 영속화 + 1:N 소유권(D-4) | I02 | T07 **T08(MISSING: rung 산술 보간 `ladder.py:243`)** | 신규 | ⬜ |
| I04 | W2 | 트리거 상태기계·캠페인 코어(재개 확증 사건·순서 모호 기록) | I03 | T06 T10(PARTIAL) T11 T18 | 신규 | ⬜ |
| I11 | W2 | 계좌·캠페인 비용 회계 대사 | I02 | T14 T16 T22–T24(T24 PARTIAL) | PIPE-4 PIPE-6 | ⬜ |
| I08 | W2 | 공동 사이징·예약·위험 재승인 | I03 I04 I11 | 필수 프로필 완결 · 승인 초과 0 | PIPE-7 | ⬜ |
| I09 | W2 | 집행·부분체결·보호 재무장 | I04 I08 | T19–T21 T24 | PIPE-4 EVID-1 | ⬜ |
| I05 | W2 | **PB01 수직 경로 완결**(구조 보호선 우선, 고정 R BE 비교군 = D-2) | I01–04 I08 I09 I11 | T09(PARTIAL) **T12(MISSING: 1R 자동 BE `soft_facts.py:123`)** T13–T18 | PIPE-5 | ⬜ |
| I06 | W2 | PB02·PB03 연결 | I05 | 같은 입력 → 의미별 발화/취소 | 신규 | ⬜ |
| I07 | W2 | PB04·PB05 연결 | I05 | 박스 무한확장 0 · 약화≠반전 | 신규 | ⬜ |
| I10 | W2 | 양방향 재고 장부·능력 검증 | I07 I08 I09 I11 | T22(PARTIAL) T23 · 실계좌 모드 변경 0 | 신규 | ⬜ 조건부 |
| I12 | W2 | 리플레이·실험 실행 성능 | I05–07 I09 I11 | 동일 입력 동일 결과 | PIPE-1 EVID-4 | ⬜ |
| I13 | W2 | 통계·승격 지표 생산자 | I02 I11 | 미생산=PASS 0 | PIPE-6 EVID-4 | ⬜ |
| I14 | W2 | 동결 정책 비교·불확실성 판정 | I12 I13 | PASS/FAIL/INCONCLUSIVE | PIPE-4 5 6 | ⬜ |
| I15 | W2 | 관제 화면·LLM 근거 연결 | I03 I11 | T25(PARTIAL: 라이브 LLM 배선 0) · 실데이터/미측정/예시 분리 | DESK-2 3 4 EVID-3 | ⬜ |
| I16 | W2 | 장애·관제·복구 통합 시험 | I01 I09 I15 | T19–T27 · 복구 전 신규 0 | DESK-1 PIPE-9 EVID-1 | ⬜ |
| I17 | W2 | 인수·이월·문서 재생성·구판 제거(데드 1·2순위 `migration_manifest.py`·`decision_audit.py`) | I05–I16 | 검증 없이 완료 0 · 화면 규격 §7 | DESK-5 | ⬜ |
| R01 | 연구 | 양방향 무손절 원안 vs 제한안 | I10 I11 I12 | T28 | 신규 | ⬜ |
| R02 | 연구 | 포지셔닝·펀딩·이벤트 가설 | D02 I13 | 외부차단 자료 가정 0 | PIPE-2 | ⬜ |
| R03 | 연구 | 상대강도·lead-lag 재평가 | I13 | conditional tilt 기본 0 유지 | PIPE-3 | ⬜ |
| R04 | 연구 | 성장·용량·안정성 장기 평가 | I14 I16 | 2주 경과로 PASS 금지 | PIPE-8 PIPE-9 | ⬜ |

작업 순서 = 표 순서(I11·I08·I09가 I05 앞). 각 작업 보고 = `ID / 이전 상태 / 재사용·변경 파일 / 동작 계약 / 실행한 시험과 결과 / 비교실험 ref / 남은 제한 / 구판 제거 / rollback / 새 상태`.

## 3. 대표님 결정 대기

| ID | 항목 | 내용 |
|---|---|---|
| OWN-A | 스캘핑 2종 로스터 강등 시점 | BM2·RF3(ACTIVE)를 PASSIVE로 내리려면 재기동 필요. D07 대조 후 판정(`STRATEGY.md` D-3). |
| OWN-B | 계획 화면 크기 | `docs/cryptoplan.html`이 규격 §7 상한(120,000자)을 넘는다(이전 1.24M자). 상세 화면을 유지할지, 커맨더센터용 축약판을 따로 생성할지. |
| OWN-C | 폐기 6문서 이관 | 옛 OWN-2. 38파일 참조 전수 갱신과 함께 한 번에(`docs/research/README.md`). |

## 4. 안전 경계 (불변)

mainnet 실발주 영구 차단(주문·서명 코드 0 + arch test) · kill 우회 금지 · mutation 단일경로 · SL no-retreat · 청산버퍼. 기동·재기동·중지·`scan-once`·smoke는 대표님 승인 후 `./ctl`로만. 상세 = [AGENTS.md](AGENTS.md).
