# CHANGELOG — crypto

> 닫힌 항목 한 줄. 증가만 한다. 열린 작업은 [PLAN.md](PLAN.md), 커서는 [aibrain/state/STATUS.md](aibrain/state/STATUS.md).
> 2026-09-15 신설. 아래는 `PHASE.md`·`01_flow_V3/PLAN.md`(143KB)·`01_flow_V3/CHECKLIST.md`(100KB)의 닫힌 항목과 `pipeline/results/session_*` 증거를 의미 단위로 요약한 것이다. **원문은 전부 제자리에 있다**(삭제 0건 — 세대 판정은 `PLAN.md` §9).
> "완료"는 코드·테스트·실제 composition 또는 저장된 session evidence 가 있을 때만 적었다.

## 2026-09 — v3 구현 (plan/scenario_first_v3.md)

- 2026-09-29 — **I38 독립 검수(muse) · 수정** — S0 0, S1 3·S2 3 수정: Finnhub 키 오류문 비노출, Ollaya 장애·enum 밖 = FALLBACK 1경로, `EVENT_IMPACT` 활성 = `affected`, 인용 없는 영향 주장 거부, outbox = `data/exchange_v3/semantic/outbox/<YYYY-MM>.jsonl` 행 append(§3 n행), TEXT 지문 = 봉투 전체. 증거 = `pipeline/results/session_20260929_v3_i38_review.md`
- 2026-09-28 — **I38-e 옵션·거래소 간(C90-22)** — Deribit DVOL·GEX, Bybit·OKX OI·펀딩, 코인베이스 프리미엄 공개 수집·백필 → 카드 증거 `VOL_REGIME`·`OPTIONS_GAMMA`·`CROSS_VENUE`, 절제 ㉘㉙. 증거 = `pipeline/results/session_20260928_v3_i38e.md`
- 2026-09-28 — **I38-d 뉴스·공시 분류(C90-20)** — 공식 RSS·Finnhub 수집, Ollaya 상주 1차 + Ollama 유휴 2차, 카드 증거 `EVENT_IMPACT`·폴백 보류, 절제 ㉗, 거시 숫자 브리핑(템플릿). 증거 = `pipeline/results/session_20260928_v3_i38d.md`
- 2026-09-28 — **I38-f 거시 서프라이즈 `완료`** — Kalshi 예측시장 내재 기대치(`MARKET_IMPLIED`) + FRED 초판 → z → 카드 증거 `MACRO_SURPRISE`, 절제 ㉖. 증거 = `pipeline/results/session_20260928_v3_i38f.md`
- 2026-09-28 — **I38-c 컨텍스트 층 ③ `완료`** — CPI·NFP·PCE·FOMC 발표 일정표(2017-07~2026-12) → D-30 이벤트 창 생산자, 미 거시 일간(ALFRED 초판) → `MACRO_REGIME` 카드 증거, 절제 ㉔㉕. 증거 = `pipeline/results/session_20260928_v3_i38c.md`
- 2026-09-27 — **I38-b 컨텍스트 층 ② `완료`** — 라이브 포지셔닝·정산 펀딩·Hyperliquid 조회 수집, OI 이력 전 기간, 유료 히트맵 대신 자체 청산맵(Rust) → 카드 증거 `LIQ_PRESSURE`, 절제 ㉓. 증거 = `pipeline/results/session_20260927_v3_i38b.md`
- 2026-09-27 — **I38-a 컨텍스트 층 ① `완료`(대표님 "권장대로 가자")** — 무료 아카이브(펀딩·metrics 5m 전 기간, aggTrades 2026-08~) 적재 뒤 원본 삭제, 실제 펀딩·RF3/4/6 증거·CVD·테이커 비중·ATR 5m 커널 연결(엔진 v3), 절제 ⑳㉑㉒, golden 재동결. 증거 = `pipeline/results/session_20260927_v3_i38a.md`
- 2026-09-27 — **80% 눈금 `완료`(대표님 "끝나면 끄고 마무리")** — 섀도우 3-arm·보호 판정(I31) · 원장·Tape·Kernel::step·DecisionHash·Golden Tape v2·복구·퍼널(I32) · crypto-py·u64 id 16-hex(I32-p) · 공개 ingest·census·기록기 기동 모드와 실측 39분(I34-a, 24h는 대표님 단축), 독립 검수 S0 8건 수정(`77e9d377`). 증거 = `pipeline/results/session_20260926_v3_80pct.md`
- 2026-09-26 — **70% 눈금 `완료`(대표님 "쭉 진행하자")** — 관리 문법·보호 2선·PYRAMID·체크포인트·승격·회계·절제 arm·핀 기하 논지(I30), 독립 검수 S0 0. 증거 = `pipeline/results/session_20260926_v3_70pct.md`
- 2026-09-26 — **60% 눈금 `완료`(대표님 "쭉 진행하자")** — 미세구조·SCOUT 강등(I28) · 사이징·feasibility·예약·승인·보호 부채(I29), 독립 검수 S0 3건 수정. 증거 = `pipeline/results/session_20260926_v3_60pct.md`
- 2026-09-26 — **50% 눈금 `완료`(대표님 OK)** — 카드북·여지 게이트·트리거·의도·레시피 9종·조기 경제성(I26·I27, `4c46e330`); C50-14 INSUFFICIENT(n 19 < 30) → D-32 = 60% 진행(대표님 "쭉 진행하자"). 증거 = `pipeline/results/session_20260926_v3_50pct.md`
- 2026-09-26 — **40% 눈금 `완료`(대표님 OK)** — LSM 21행·barrier 전순서·추세 5상태·정렬·rank · 부모 등급 카드 탐색 범위 한정 · 지도 replay builder(close당 1.96 s → 1.5 ms)(I24·I25, `0b84d89e`). 증거 = `pipeline/results/session_20260926_v3_40pct.md`
- 2026-09-26 — **20%·30% 눈금 `완료`(대표님 OK)** — H1 레이크·domain SSOT·Arm A 원장 COLD(I21·I22·I20-e, `39ccd4ef` `75116beb`) · 지도 생산자·밀도·관리 코드 이관 동결(I23·I23-d·I30-a, `1f800ffc` `cfe5467e`). 10%는 I20·I20-b·I20-c·I20-f·I21-a `완료`, I20-d(C10-16)·C10-13 남음. 증거 = `pipeline/results/session_20260925_v3_{20pct_slice3,30pct_slice1}.md`

## 2026-09 — 목표 동결 (STRATEGY.md)

- 2026-09-16 — **정답지 v2 초안(검수 대기, 외부 GPT 검수 4묶음 반영: D-8 비활성 플래그 계약·§18 값 상태 태그/UNMEASURED→ABSTAIN·§19 EventClassificationV1/Envelope·§20 UNKNOWN_UNSUPPORTED 기본 행)** — `STRATEGY.md` §0-5 D-8~D-12 · §18 이벤트·지표 결정 규칙+PB06 · §19 LLM 배치 계약 · §20 상황 매트릭스 · §21 미 거시·지수 컨텍스트 + Binance 규격(주식 매매 내용은 3차 지시 D-9로 제거, 국장 조사 원문은 aibrain 주식 폴더로 이관) · §22 계약 규약 20 · §23 근거 대장. 외부 조사 원문 `docs/research/2026-09-16-target-v2-research/`(3파일). 계획 화면 단계 노드 모달 팝업·스윔레인·히트 스트립(`8d86001c`), 커맨더센터 세부 장 서빙(control `c22a95b`)
- 2026-09-16 — **목표 정본 `STRATEGY.md` 신설** — `docs/research/2026-09-16-target-v1/TARGET_STATE.md` 본문(헌장·7영역·플레이북 PB01~05·캠페인 관리·양방향 연구·리스크·집행·검증·반례 T01~T28) 채택 + 결정 7건(측정 사다리 1개 M3=일 기하평균 하한 10% · 구조 보호선 우선 · 스캘핑 8종 주력 제외 계획 · 플레이북 1:N 소유권) + 저장소 실측(§14 패밀리 묶음 × 코드 · §15 무기 19 처분 · §16 코드 지도·데드코드). `PLAN.md` 28 ID 재작성(옛 30 ID 전부 이관), `docs/cryptoplan.html` 표지 + 큰 그림·전략·계획·코드 지도 4장을 `scripts/viz/build_cryptoplan.py` 한 통로로 재생성(파이프라인·전략 다이어그램 + 코드 매핑·데드코드)

## 2026-09 — 09-14 세대 (코드 지도 · 전략 정합 · 라이브 성능)

- 2026-09-15 — **계획 3파일 신설**: `PLAN.md`·`aibrain/state/STATUS.md`·`CHANGELOG.md` + 계획 화면 `docs/cryptoplan.html`. 설계 6세대 현행 판정 확정
- 2026-09-14 — D3 데스크 요청 경로 무계산화 — 백그라운드 리프레셔가 심볼별 스냅샷 발행, 핸들러는 캐시만 읽음 (`7a33409b`)
- 2026-09-14 — D2 데스크 첫 화면 단일 cutoff 번들 45s TTL — source-definition 질의 2.11s → 0.00s (`028869ff`)
- 2026-09-14 — I4 campaign-flat 패스를 settled-input digest 로 래치 — 틱당 연결 19→1, 중앙값 582ms → 25ms (`4a51a683`)
- 2026-09-14 — I3 리플레이 데이터셋(2021~)에서 라이브 캔들 저장소 시드 (`2a2a0ee4`) · I2 캔들 창 캐시 (`5cba98ed`)
- 2026-09-14 — I1 관리 레인 틱 비용 — 관측 패널 마크 재사용 92.9 → 5.6ms, source 읽기 31.3 → 5.9ms
- 2026-09-14 — **RF1 도메인 이름 패키지 재배치** — `observe→market_data`·`levels→structure`·`scenario→setup`·`execute→execution`·`manage→position`·`learn|replay→research`·`infra→storage`·`strategy+weapons→strategies/<family>`. 수집 10,544 테스트 0 오류, shim 12쌍 identity PASS (`ddef4acd`)
- 2026-09-14 — RF0 사람이 읽는 코드 지도 — `ARCHITECTURE.md` + 층별 `README.md` + 역방향 import tripwire (`af139dad`)
- 2026-09-14 — S1′/S1x 시나리오 정합 포지션 관리(목표 도달 시 선언된 TP 실현·선언 R 기준 BE) (`4f39dc6a`·`95eb6ca6`)
- 2026-09-14 — S2′/S2b/S2c 전 blueprint 2차 진입 정책 선언 + LadderPolicy(왕복 비용 미상환 rung 강등) (`82697e2c`·`f449ab19`·`2cc174ba`)
- 2026-09-14 — S3 manage 기권 사유(`no_stop_candidate:*`·`add_lane_deferred_*`)를 결정 저널에 영속 (`2432a57d`)
- 2026-09-14 — F1 전략 패밀리 메타데이터 19 manifest (`d92a2cab`·`7e523049`)
- 2026-09-14 — U3e 전제 재검증 durable floor · PREPARED/TTL 복구 사유 보존 · 구조 축이 대기 진입 취소 (`bdc6fa5c`)
- 2026-09-14 — **U13 구조 스탑 단일 관문**(backing 구조 너머 +0.25 ATR · 0.5 ATR 바닥 · 도달 한계 K=3.0) + U12b 구조-위치 재작업 + **U15 포지션 관리 수리**(give-back 18건 원인 = 보호 하한·유령 ADD rung, BE 도달 2→9/18) (`de48b6b4`·`3697de2f`·`54f74707`)
- 2026-09-14 — HF11b 레인 안전 `source_availability` 쓰기 + U14 근거리 레벨·`structure_conflict` 데스크 배선 (`e4042eeb`)
- 2026-09-14 — T1 트레이더 진단 80건 부검 — 스탑 폭·추격·give-back·비용 (`research/T1_trader_diagnosis_20260914.md`)

## 2026-09 — 09-13 업그레이드 캠페인

- 2026-09-13 — U12 19무기 × 6항목 감사 + 근거리 다중-터치 레벨 + `structure_location` 단일 게이트 (대표님 SOL 추격숏 지시) (`ff2dc023`)
- 2026-09-13 — U10 raw 응답 보존 영수증 + 데스크 read model 상한(콜드 110.8s 전체 스캔 제거, observe payload 4.0 → 0.34MB) (`cd00521a`)
- 2026-09-13 — U5/U5b/U5c 추정 청산 분포 v1(ESTIMATE identity · 봉인 후 사후평가) + 결함 8건 수리 (`120775de`·`856c75d0`)
- 2026-09-13 — **U9-a/b1/b2/c TF 시간지평 정책 SSOT + 캔들 이력 저장소** — 재기동 후 6분 내 전 TF 백필(1m 3,032·15m 3,030봉), 무기 lookback 초 단위 선언, Hurst 창 512 (`143bafd1`·`005f17f7`·`0bea3831`·`687871e6`)
- 2026-09-13 — U8 impeccable 5페이지 재정돈 (`2cd2b671`) · U7+F2/F2b 섀도우 분석 read model + 자가발전 페이지 (`192153a9`·`52b48ce7`)
- 2026-09-13 — U6+F4/F4b 시나리오 log-odds(계보 dedup·감쇠·TTL>hysteresis) + 미래 시각 증거 거부 (`c42d33c5`·`93e15fe2`)
- 2026-09-13 — U4/U4b 관측 kinetics 층(level/velocity/acceleration) + 청산 프린트 원장 + `openInterestHist` 생산자 (`27eb52f3`)
- 2026-09-13 — U0/U0-b/U0-c + U1/U2 코덱스 트리 green 커밋·봇 재기동, 데스크 차트 마커/작도, 측정 계약 (`77c8f00c`)
- 2026-09-13 — 라이브 핫픽스 1~8 — 관측 틱 covering index(manage 3~4s → 50ms), reducer 레인 상한 10s, 데스크 자기 강등, `source_availability` WAL 전환

## 2026-09 — V2 rebuild 기반

- 2026-09-11 — 알고리즘 연구·보강 4라운드(포획률 단위·현금 대사·영속 진입 이력·S11/S12 검증) — 엔진 7435 → 7926 passed / 1 skipped
- 2026-09-10 — Desk 과업형 5화면(브리핑·자동매매·관측·백테스트·자가발전) 재구성 + 거래별 근거·거절 사후 결과 배포 (401회귀·watch65)
- 2026-09-09 — S12 공통 MODEL 측정 배선 + 통합 회귀 7479 passed / 1 skipped
- 2026-09-08 — **S01~S05 착륙** — 집계 교정 / 데이터 capability·시간 계약 / 공통 경제기하 / 다중심볼 공유자본 리플레이 / 거래 생애·실험 하니스 (전체 회귀 6619 passed)
- 2026-09-08 — S07~S09 상관 인지 공동 배분(Ledoit-Wolf 수축) · 19무기 패밀리 정리 · 패밀리①② 정리 · S16-a~e Desk v2 5화면
- 2026-09-08 — **`DESIGN_V2_REBUILD.md` 채택** — 대표님 판정 5건(측정정의·계획·위임표 항목별 발효·Codex 일꾼 유지·루프 착수)
- 2026-09-06 — 05 공급 깔때기 census · manage 저널 DIVERGENCE 클래스 원천 제거 (`f3d2e6c8`·`2caca58d`)
- 2026-09-05 — 캠페인 3·4차 — 시장관 층(BTC bias·RS 선별) · 라이브 결정 프레임(스트림 호가 mid 판정 99.7%) · HTF 구조 반전 disqualifier (회귀 6417 passed)
- 2026-09-03 — 리플레이 기본 채점 권한을 LATTICE(라이브 거울)로 개정 (`7260e210`) · 봇-앱 수명 분리 (`29a4f031`) · CR-2 관제 배선
- 2026-09-02 — CR-4 배선 전 MAJOR 3건 봉합 (검수 기준 커밋 `b67759fe`, 6,037 passed)

## 2026-08 이전

- 2026-08-18 — F축 F-1~F-8 완료 — macro Route-A · OBI census · side-parametric geometry · Atlas Desk UI 이식 (5935 passed / 1 skipped)
- 2026-08-18 — 5년 Replay 캠페인 중단(대표님 방향 전환) — 완료 런·데이터셋·Replay Lab 은 보존
- 2026-08-04 — drawdown 킬 축 은퇴(자기잠금 구조) · reverse 전면 철거
- 2026-07-26 — 수익 돌파 게이트 G0~G5 구조 편입 (대표님 승인)
- 2026-07-20 — **Phase 1(V3 이론적 완성) 게이트 7/7 통과** → 같은 날 05:04 V3 단독 운영 cutover, V2 봇 중단 (2268 passed)
- 2026-07-20 — V2 코드·데이터·테스트 `5dbc104` 전면 purge (대표님 지시). `flow_V2/` 는 역사 문서로만 보존
- 2026-07-17 — Stage 0 전 11층 설계·조사 완성 + 구조 확정 5건(organ × weapon · mutation 단일경로 · edge 게이트 부트스트랩 · venue = paper 섀도우 @ mainnet · 진입 차단 권한 = 무효화 조건만)
