---
type: session_result
status: pending-owner-ok
updated: 2026-09-16
tags: [crypto, strategy, plan, cryptoplan, target-v1]
---
# 세션 결과 — 목표 동결(STRATEGY.md)·계획 재작성·계획 화면 재생성 (2026-09-16)

## 목표 (대표님 발화)
"이거 보고 현재 목표랑 계획 싹 업그레이드 더 심화해보자 … 목표를 정하고 그거에 맞게 계획을 수립 … 계획을 먼저 세우면서 계속 목표가 바뀌어서 작업이 안끝나는거같다" / "astra토론은 생략하고 일단 저렇게 해서 기존 plan.html 큰그림 다이어그램 구조 좀 수정 … 매매 파이프라인 전용 다이어그램과 전략관련 다이어그램 따로 … 전략-시나리오-시장국면-셋업-기하-포지션관리 이걸 한묶음으로 패밀리들 별로 … 연관 코드 파일도 딱 딱 매칭시켜놔서 데드코드도 바로 한눈에".

## 변경 파일
| 파일 | 내용 |
|---|---|
| `STRATEGY.md` (신설, 171,927B) | 매매 도메인 정본. §0 결정 7건·개정 절차 · §1~§13 `TARGET_STATE.md` 본문 채택 · §13 TEST-02 반례 28 판정 · §14 패밀리 묶음 × 코드(공통 엔진 20행 + PB01~05) · §15 무기 19 처분·경로 · §16 코드 지도 367모듈·레인 호출 순서·데드코드 판정 · §17 출처 |
| `PLAN.md` (재작성, 9,191B ≤ 16KB) | §0 완성 형태·판정식·G1~G8 · §1 슬라이스 · §2 28 ID(D01–07·I01–17·R01–04, 옛 30 ID 이관) · §3 OWN-A/B |
| `aibrain/state/STATUS.md` · `CHANGELOG.md` · `01_flow_V3/CHECKLIST.md` | 커서·완료 1줄·지시 1줄 |
| `docs/research/2026-09-16-target-v1/` (신설) | 대표님 원본 zip + 13파일 보존, README frontmatter, `dead_symbols.md`(미참조 공개 심볼 174) |
| `docs/research/README.md` | 색인 추가 |
| `scripts/viz/build_cryptoplan.py` (신설) | 계획 화면 단일 생성 통로 (입력: STRATEGY·PLAN·STATUS·CHANGELOG·research README·git log) |
| `docs/cryptoplan.html` + `cryptoplan-{bigpicture,strategy,plan,code}.html` (재생성, 5장) | 9절: 지금 · 완성 목표 · 다이어그램 A 파이프라인(SVG 10단+storage/app, 리스크 증가/감소 경로) · 다이어그램 B 전략 묶음(PB01~05 단계 체인 + 소속 무기·코드) · 세부 계획 · 반례 28 판정 · 코드 지도(패키지별 접힘, 데드 표시, 검색) · 완성된 사항(git log) · 근거 |

타 세션 미커밋 변경(plan.html→cryptoplan.html 링크 3건·cryptoplan.html 44줄)은 재작성 파일에 흡수됐다(되돌리지 않음).

## 실행한 검증과 결과
| 명령 | 결과 |
|---|---|
| `python docs/research/2026-09-16-target-v1/validate_bundle.py` | `PASS: documents, 28 tasks, acyclic dependencies, 30 mappings, 19 strategies, 194 goals, 159 open statements.` |
| 인용 경로 실재 검사(`check_paths.py`, STRATEGY.md 백틱 `.py` 경로) | `354 cited; missing: 0` |
| `wc -c PLAN.md` | 9,191 B (상한 16,384) |
| `python scripts/viz/build_cryptoplan.py` | 9절 생성, `총 문자수 177,034 (목표 120,000)` — **초과 57,034자**, 절별: 코드 지도 50,212 · 전략 묶음 38,814 · 완성된 사항 32,159 |
| `rg -c '<script[^>]+src=|<link[^>]+href=|@import|fonts\.g' docs/cryptoplan.html` | 0 (외부 요청 0) |
| `html.parser` 구조 검사 | tags 6,336 · 파싱 오류 0 |
| 브라우저(Chrome, iframe 375·390·768·1280) 접힘·펼침 | 4폭 모두 `scrollWidth == clientWidth`(넘침 0) · 콘솔 오류 0 — 1차에 `.kv` 격자·긴 URL 넘침 발견 → 생성기 CSS 2회 수정(`minmax(0,1fr)`·`overflow-wrap:anywhere`) 후 통과 |
| 정본↔계획 정합(스크립트) | STRATEGY가 참조하는 PLAN ID 누락 0 · 반례 판정 28행 · PB 헤더 5 · §15 ACTIVE 8 |
| pytest | **실행 안 함**(문서·스크립트 변경, 봇 가동 중 pytest 금지 규약) |

## 실측 요점(D07)
- 반례 28: COVERED 21 · PARTIAL 5(T09·T10·T22·T24·T25) · MISSING 2(**T08** rung 산술 보간 `setup/geometry_primitives/ladder.py:243-245`, **T12** 1R 자동 BE `position/soft_facts.py:123`).
- RR 게이트 3다이얼은 S03에서 거부 권한 박탈(`risk/models.py:78-85,132-134`) · "필수 2+보조 1" 전역 규칙 코드에 없음(`strategies/confluence.py:173`) · 1:1 전략↔도면은 부팅 불변식(`strategies/registry.py:28-44`) · LLM clamp 라이브 배선 0.
- 로스터 ACTIVE 8(B·BM2·RF3·L1·S·A·A5·A6)/PASSIVE 11. 스캘핑 8종 중 ACTIVE는 BM2·RF3.
- 데드코드: 1순위 `strategies/migration_manifest.py`(참조 0·테스트 0), 2순위 `research/replay/decision_audit.py`; 테스트 전용 4; 별칭 패키지 10은 `position/evaluations.py:90-94` 때문에 삭제 금지. 미참조 공개 심볼 174(77파일, 후보).

## 남은 위험·결정 대기
- ~~OWN-B 화면 크기~~ → 대표님 2차 지시("페이지 구분해서 배치")로 **5장 분할**(표지 15,920 · 큰 그림 21,679 · 전략 64,629 · 계획 50,489 · 코드 지도 70,099자, 모두 ≤ 120,000). 내부 링크 205건 깨짐 0 · 5장×4폭 접힘/펼침 넘침 0 · 콘솔 오류 0. 커맨더센터 등록이 표지만 가리키면 나머지 4장은 표지 목록 링크로 연다.
- **OWN-A**: BM2·RF3 강등은 재기동 필요 — 이번 세션은 로스터·코드·봇을 건드리지 않았다(`./ctl bot status` 09-16 02:2x: PID 19392 가동, kill_entries=0, 포지션 4).
- 다이어그램 A의 "열린 ID 수"는 §14 "차이 → PLAN" 문구 기준의 결정론적 귀속이라 §14가 언급하지 않는 단(market_data·execution·research)은 0으로 표시된다.
- 조사 미확인 영역은 `STRATEGY.md` §14-7·§16-14에 명시(detector 본문 19·blueprint materialize 17·risk sizing/engine 본문·position service 본문·테스트 ~30파일만 열람).

## 2차 지시 (같은 날 저녁) — 정답지 v2 초안 · 팝업 UI · 커맨더센터 수리
- 대표님 원문: "팝업으로 … 시각화도 … 정답지를 확정시켜놓고 그거에 맞게 구현 계획 … 외부 논문·트위터·유튜브 검색 … 국장·미장 동시에 … llm배치·애매한 계약 규약 확립 … 안전? 개나줘버려 … 진입으로 손실관리" + 다른 세션 답변(A 제거·B 유지, 정교한 무효화·손절·분할·2차진입).
- 산출: `STRATEGY.md` v2 초안(§0-5 D-8~D-12, §18~§23, §5 번역표, §6 MGMT-07; 152k자, 인용 경로 395건 실재 — 크립토·`stockbot-v3`·`marketdata`) · 조사 원문 4파일(`docs/research/2026-09-16-target-v2-research/`) · 계획 화면 5장 재생성(모달 팝업·스윔레인·타일·히트 스트립, 5장×4폭 넘침 0·콘솔 0) · 커맨더센터 `/plan?id=&page=` 서빙(control `c22a95b`, 테스트 8+27 OK, 재기동 후 5장 200).
- 조사 채널 실측: YouTube 자막 29편 직독(yt-dlp) · 논문 WebSearch/WebFetch(SSRN·ScienceDirect 403) · X 미수집(쿠키 미설정) · WebSearch 세션 예산 200/200 소진 2회(exa로 대체).
- **검수 요청(대표님)**: D-8(A/B 분리 확정) · D-11(국장 단타 vs 스윙: ⓐ/ⓑ/ⓒ, 추천 ⓐ) · D-13(실거래 차단 방식: 크립토식 코드 부재 vs 국장식 env 게이트) · §18 임계값 전부 미검증(백테스트 전 확정 금지) · §21-3 KRX 애프터마켓 규격은 P2(원문 미확보).
- 실행 안 함: pytest(문서 변경) · 봇·데스크 기동 · `runtime_tuning` 변경(D-8 다이얼은 확정 후).

## 3차 지시 — 범위 = 크립토만 (D-9)
- 대표님 원문: "주식 매매 관련된 건 여기서 지우자 크립토만 신경써. 미장 지수 관련해서는 크립토 영향 가니까 뺄 수는 없는데 주식 매매는 여기서 다룰 주제가 아니야".
- 제거: §0-5 D-11(국장 단타)·D-13 · §18-1/§18-2 국장·미장 주식 이벤트 표 · §19 주식 enum(8-K/DART/실적) · §21 멀티마켓(국장·미장 코드 매칭·KRX/미장 규격·§21-5) · §22 A14 · §23-3 국장 전체·§23-4 미장 주식 행 · `research_kr.md`(→ `~/aibrain/domains/invest/stocks/research/2026-09-16-kr-market-research.md`).
- 유지: 미 거시(CPI/NFP/FOMC·MWCB) → 크립토 컨텍스트 표(§18-2) · BTC–지수 상관(§21-2) · KST 시간표(§21-1) · Binance 규격(§21-3) · LLM 계약(크립토 enum으로 교체) · 학술·크립토 실전 근거.
- 검증: 인용 경로 실재 검사 · 5장 재생성 · 외부 요청 0.

## 4차 — 외부 검수(GPT, 대표님 전달) 반영 · 세션 종료
- 채택 4묶음: D-8 명시적 플래그 계약(`daily_loss_kill/heat_limit/cluster_limit.enabled=false`, 1.0은 마이그레이션 임시값)과 §8·§12·§20-5·§23 전파("고정 계좌 상한 없음 ≠ 수량 무제한") · §18 값 상태 태그 5종 + `UNMEASURED→ABSTAIN`(중립 세탁 금지, 조회표는 아직 미존재 명시) · §19 `EventClassificationV1`(10필드) + `ClassificationEnvelopeV1`(폴백도 스키마 통과) + projection 2종 · §20 제목 "우선순위 결정표", `UNKNOWN_UNSUPPORTED` 기본 행(정합→보호→REPLAN→WAIT 순), PLANNED/KILL/OPEN+DATA_GAP/UNKNOWN 행, BUILD 조건 명문화.
- 기각: "초기 단계·초보" 프레임(사실 판단과 무관). 검수 원문은 대화 기록에만(정본에 실지 않음).
- 코드 변경 0(대표님: 다음 주). 인용 경로 361 실재 · 5장 재생성.
