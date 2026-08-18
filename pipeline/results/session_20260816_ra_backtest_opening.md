# 2026-08-16 — R-A 백테스트 개통 캠페인 (전면 감사 → 실행 1일차)

> 대표님 지시: ①"데이터 수집~데스크앱 전면 최적화·검수·외부조사 → 계획문서"(오전) ②"승인.
> 이 컴퓨터에서 다운로드부터 R-A 진행해. 노트북 새로 장만했어"(오후) ③"클린 벤치 돌려서
> 5년 로컬 가능한지 확정해줘" ④"벤치 끝나면 전체 테스트 돌리고 커밋까지".
> 계획 SSOT = [`01_flow_V3/DESIGN_FLESH_AND_SKIN.md`](../../01_flow_V3/DESIGN_FLESH_AND_SKIN.md).

## 커밋 (5건, 전부 전체 스위트 green 후)

| 커밋 | 내용 |
|---|---|
| `606b320f` | docs: 전면 감사 계획문서(5축 병렬 감사) + R_gex 성적표 재분류(no_gamma_producer) |
| `a38a1134` | A3: 백테스트 파라미터 변주축 개방 — 81 다이얼 승격(17무기) + overrides seam(fail-closed 5규칙) + construction-bound 침묵무효 차단 + ReplayMisconfigured(정의역 밖 override는 성적표 미작성 거부). 2렌즈 REFUTE 채택 8건 반영 |
| `3746c703` | transport 서빙 캐시 — **진짜 병목 = funding 경계조회 O(n²)**(창끝 요청 1건 594ms 실측). 30일 풀런 690.7→442.9ms/틱(−36%), funding 마이크로벤치 577×. byte-identity 3-way sha256 증명(통제군 포함) |
| `0e186cbf` | dataset `--skip-series` — bookTicker(심볼당 ~150GB) 제외 축. 제외=manifest 명시 기록(MISSING 위장 금지), 기존 id 하위호환 실측 잠금 |
| `f02da193` | sqlite 연결 풀링(8 store, 스레드-로컬) — connect 31.3→9.4/틱, 동일조건 40틱 305→145ms/틱. **kill authority는 의도적 비풀링**(파일교체 fail-closed 계약 보존). CPython sqlite lru_cache 자기순환 발견→종료 핸들락 봉합. 2렌즈 REFUTE S0=0 |

## 5년 로컬 백테스트 판정 경과

1. **결정론 ✅ 확정**: 30일 리플레이 2회 byte-identical(run_id·economics·funnel·전문) — 사전파싱 캐시 채택 확정. 크로스머신 결정론도 확인(30일 데이터셋 digest가 macOS 기준과 동일).
2. **속도**: 측정 오염 3회 끝에 확보한 사실 — 30일 풀런(step 15m, 2,880틱) 기준 수술 전 690.7 → transport 후 442.9 → +sqlite 후 **정확한 절대치는 부하 오염으로 미확정**(동일 코드 2런이 295↔449ms — STOCKBOT 워커·다운로드 병행 부하). 유일한 부하-강건 증거 = 동일조건 40틱 A/B: **305.4→144.6ms/틱**. ⚠️ 직전 세션 보고 중 "232ms/틱(5m)"은 스텝 오인(기본 15m)으로 **정정**.
3. **잔여 판정 절차**: idle 머신(새벽)에서 2,880틱 A/B 페어 재실측 → ms/틱 확정 → 5년 76런 병렬 환산(loader eager RAM ~6.2GB/프로세스 외삽이 병렬도 상한 — 후속 수술 후보).

## 실사고·발견

- **bookTicker 디스크 폭주**: 5년 빌드가 bookTicker 일별(파일당 ~157MB)을 기본 포함 → BTC 부분본 50GB에서 중지·삭제·회수(98GB 복원). 판정 = 5년 캠페인 제외(REQUIRED 아님·ModeledBook 폴백 `MODELED` 정직 표기·2024-04+ 미발행이라 균일 기준이 채점에 정합). 기다운로드 필수 4시리즈는 신규 데이터셋 dir로 무손실 이관(파일 수 정확 일치 검증).
- **리플레이 fundingInfo 미서빙 매 틱 예외**(계획 D4 추가), **3일 소창 fundingRate PIT 경계 거부**(소창 실험 차단 — 이월).
- **프로파일 착시 교훈**: cProfile tottime 상위가 klines로 보였으나 실체는 funding 경로(코드객체 대조로 확정) — "제일 큰 숫자"가 아니라 "실제 라인"을 확인해야 함.

## 검수 채널 사용 내역

A3·sqlite 슬라이스 각각 2렌즈 opus REFUTE(code-reviewer+quant / safety-auditor+code-reviewer), 전 findings 3분류·채택분 전량 반영. 모델-독립(codex/grok)은 이 Windows 기기 미설치로 미수행 — **self-reviewed + 2-lens opus, no cross-model** 정직 표기. transport/dataset 슬라이스는 byte-identity 증명이 주 게이트.

## 🚀 발사 기록 (2026-08-17 12:5x KST 추가)

**5년 캠페인 발사** — 4 데이터셋 × 19전략, step 5m, baseline `hold_to_scenario_v1`
manual-only(playbook_only) 채점, 데이터셋 순차(BTC→ETH→SOL→XRP)·로스터 2청크
병렬(대표님 주간 사용 배려 — 새벽 4병렬 증속 예정), 로그 =
`data/replay/logs/campaign_20260817/`. 발사 코드 버전 = `b121f928`(캠페인 중
리플레이-영향 커밋 동결 — run_id 코드-digest 부재(B7)로 인한 버전 혼합 방지).

발사 전 게이트 전부 통과: 4병렬 스모크(총 RSS 2.72GB·스톨 2.44×solo·4/4 완주)
· 5년 전체 5,478 정산 funding 패리티 0 불일치 · byte-identity sha256 전 최적화
라운드(총 4회 수술: transport 서빙 2회·kill 풀링·loader 지연화 2단계) 무결 유지.
최적화 누적: RSS 6,385→712MB(−89%)·정상 틱 중앙값 ~46.6ms(quiet)·kill 레인
13.5→2.2ms. 예상 소요: 2병렬 주간+4병렬 야간 혼합 ≈ 6~8일(BTC 선발대 정본
성적표는 ~2.5일 내).

## 야간 경과 (2026-08-18 02:2x 추가)

- **발사 사망 2회의 근본원인 규명·해소**: detached Start-Process도 하네스 세션
  Job Object에 묶여 세션 종료와 동반 사망(로그 문장 중간 절단으로 확증) →
  **작업 스케줄러 태스크**(CryptoReplayCampaignA/B — 세션 트리 밖)로 재발사.
  A=BTC→ETH·B=SOL→XRP 각 4청크 = **8런 동시**(속도 2배 증강).
- **RAM 고갈 사고**: Available 0MB — 진범은 캠페인이 아니라 **wigolo(웹 MCP)
  node 프로세스 누수 무리**(18개 중첩·최대 11GB). 정리로 +14GB 회복, 8런 체제
  복귀(여유 12.8GB). 재누수 1건 추가 정리(02:14). 감시 루프가 wakeup마다 점검.
- **로그 폭주 봉합**: fundingInfo 미서빙 트레이스백(분당 ~6MB×청크)을 배치 CLI
  에서만 침묵(`f1b9081f` — 채점 바이트 무관, 근본 해소는 이월 #8).
- **U축 완결**: 차트 스택(lightweight-charts v5 + 캔버스 오프라인 폴백 + 귀속
  하드배선, 하니스 44/44 뮤테이션 증명) 커밋 — 설계문서 U축 전 항목 종료.

## 캠페인 중단·전환 (2026-08-18 오전 추가)

- **capture 봉인 이차감속 실사고 근본 해소**: 정지 2런의 원인 = `_seal_visibility`
  UPDATE 3개의 `visible_at IS NULL` 무인덱스 풀스캔(틱당 수 회 × 수백만 행 —
  py-spy 스택 채증·store 크기 상관 실측). 부분 인덱스 3종으로 봉합(`7c57e744`),
  가동 중 20개 store 외부 주입으로 재시작 없이 소생 실측. **라이브 manage 틱의
  동일 스캔도 함께 해소**(캠페인의 실질 수확).
- 추가 스로틀 해소: 스케줄러 태스크 BelowNormal→Normal + perfboostmode(클럭
  2.0GHz 고정 → 부스트 226%).
- **대표님 판정(2026-08-18 오전): "백테스트는 그만하자"** — 캠페인 전면 중단
  (스케줄 태스크 삭제·워커 0). 완료 런·4심볼 데이터셋·Replay Lab 인프라는
  전량 보존 — 재개 시 완료 런 재사용으로 이어서 가능.
- **F축 착수**(동결 해제): F-1 = D4 요청 낭비 제거 + D3 basis 계측 개시 진행,
  F-2 = N5 매크로/미장 증거축 설계 조사 병행.

## 열린 다음 단계 (R-A 잔여)

1. 다운로드 완주 확인(4심볼, bookTicker 제외 — 진행 중) → 새벽 idle A/B 재실측(A2 종결)
2. A4: playbook 채점 정렬(배치가 빈 매뉴얼로 동적 격자를 채점하는 불일치 — B4)
3. A5: 이벤트 캘린더 백필 + hazard 결손 라벨 + UNKNOWN 분모
4. A6: 홀드아웃/워크포워드 배선 → R2 통과 기준
5. 이월: loader eager RAM(병렬 상한), blueprint 재조립 seam(A3-c), fingerprint 2-슬롯, desk UI override 표기
