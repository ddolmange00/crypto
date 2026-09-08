# HANDOFF → Codex (2026-08-18, Claude 세션 종료 인계)

> 작성: Claude lead 세션(2026-08-16~18 캠페인) 종료 시점. 이 문서 하나로 현재 상태를
> 파악할 수 있게 쓴 인계서다. 계획 권위 = `PHASE.md` → `01_flow_V3/PLAN.md`,
> 이번 캠페인의 실행 원장 = [`01_flow_V3/DESIGN_FLESH_AND_SKIN.md`](../01_flow_V3/DESIGN_FLESH_AND_SKIN.md)
> + [`pipeline/results/session_20260816_ra_backtest_opening.md`](../pipeline/results/session_20260816_ra_backtest_opening.md).

## 0. 지금 상태 (2026-08-18 낮)

- HEAD = `fedf3206` (`main` == `feature/f-axis-flesh`, 원격 미푸시 ~26커밋).
- **워킹트리 clean.** 단 **stash 1개**: "F-1 partial: D4 요청낭비+D3 basis" —
  중단된 에이전트의 **미검증** 편집(capture/binance_rest/scan/observation_snapshots).
  재개하려면 `git stash pop` 후 **테스트부터**(킬 시점에 검증 직전이었음).
- 봇 = 정지(Phase 2-R 유지). 백테스트 캠페인 = **대표님 지시로 전면 중단**
  (스케줄 태스크 삭제·워커 0). 대표님 최종 지시 = "stop 그만하자".
- 전체 스위트 = 마지막 확인 기준 green(6,235+, 각 커밋마다 게이트).

## 1. 이번 캠페인이 커밋한 것 (26커밋 요약, 축별)

| 축 | 내용 | 대표 커밋 |
|---|---|---|
| 계획 | 전면 감사 계획문서(5축 병렬 감사, file:line 근거) | `606b320f` |
| A3 | 백테스트 파라미터 변주축 — 81 다이얼 승격 + overrides seam(fail-closed) | `a38a1134` |
| A4 | **매뉴얼-전용 채점 모드**(동적 격자 억제 — 상황-선언 분류·억제 저널 기록·라이브 불가침) | `3bf434e0`+`0f3069d7` |
| A5 | 이벤트 캘린더 2021-08 백필 107건(1차출처) + 기존 2025 오류 정정 + BEFORE_COVERAGE | `dc218d9e` |
| A6 | 홀드아웃 IS/OOS + 일관성 라벨 + R-공간 낙폭(REFUTE 반영) | `41d11ea6`+`821112ce` |
| perf | transport 서빙 2회(funding O(n²) 제거·bisect 캐시) · sqlite 풀링(UAF 봉합 포함) · loader 지연화 2단계(RSS 6.4GB→712MB) · kill 레인 풀링 | `3746c703`~`b121f928`, `561671c9` |
| **perf(라이브 이득)** | **capture 봉인 부분 인덱스** — `_seal_visibility` 무인덱스 풀스캔이 이차 감속(캠페인 정지 실사고)의 근본. 라이브 manage 틱 동일 스캔도 해소 | `7c57e744` |
| U축 | :9102 완전 삭제·데스크 일원화 / 백테스트 페이지(런 비교·변주 폼·홀드아웃) / 레이아웃 계약 / **차트 스택**(lightweight-charts v5+캔버스 폴백+귀속 하드배선) | `29403cdf`, `fa8a91f9`, 차트 커밋 |
| L축 | `GET /api/context`(토큰 예산·스키마 버전) / LLM 5지점 조립 통일 / 일 롤업 / blob 인덱스(json_valid 가드 — 부팅 킬러 봉합) | L축 커밋 |
| dataset | `--skip-series`(bookTicker 150GB/심볼 제외 판정) / funding PIT 제3팔(2021 지터) | `0e186cbf`, `6d82742d` |

## 2. 백테스트 자산 (중단됐지만 전량 보존 — 재개 = 이어서)

- 데이터셋 4심볼 missing 0: `data/replay/datasets/` — BTC 5년(`c2eb4576c7f9`),
  ETH/SOL/XRP 2021-12~(`a3919cf14b5f`/`4626c952059b`/`d6b3a1829404`).
- 완료 런은 `data/replay/runs/*/report.json` 존재분만 유효(배치가 run_id로 재사용).
  미완 run 디렉터리 다수 잔존 — 배치가 자기 차례에 자동 폐기·재실행하므로 방치 무해.
- 재개 절차 = `01_flow_V3/11_replay/RUNBOOK.md` §3 (`scripts/replay/run_batch_pipeline.ps1`).
  **주의 3건(전부 실사고에서 학습)**: ①세션 소속 프로세스는 세션 종료와 동반 사망 —
  장기 실행은 **작업 스케줄러 경유**(단 schtasks 기본이 BelowNormal+전력 스로틀 →
  래퍼에서 `PriorityClass=Normal`+`powercfg /powerthrottling disable` 자가 설정,
  예시 = `data/replay/launch_a.ps1`) ②`perfboostmode`가 꺼져 있으면 클럭 2.0GHz 고정
  (해제됨 — 재발 시 `powercfg -setacvalueindex scheme_current sub_processor
  perfboostmode 2`) ③wigolo(웹 MCP) node 프로세스가 GB급으로 누수됨 — RAM 실종 시
  1순위 용의자.

## 3. 남은 큐 (착수 순 권장)

1. **stash 처리**: F-1(D4 요청 낭비 제거 — topLSR 무소비 fetch·fundingInfo 6중복,
   시간당 ~2,880 GET / D3 basis 계측 — index_price가 공짜로 오는데 소비·저장 0).
   pop → 테스트 → 완성. 원 브리프 요지는 `DESIGN_FLESH_AND_SKIN.md` §2-A D3/D4.
2. **F-2 매크로/미장 증거축**(프로젝트 정체성 복원 — 대표님 2026-07-21 "당연 구축해야지"):
   설계 자료집이 완성돼 있음 — 세션결과 폴더의 F-2 조사 산출(공급 인벤토리·Route A/B
   비교·V2 레거시 신호·후보 4안·제약 전수). **lead 설계 판정 완료분**: ①키 결박 해체
   (무키 Deribit GEX/Yahoo 축을 EVENT_WINDOW 선례로 무조건 조립 — R_gex 거짓 0의
   뿌리) ②`MacroAlignmentFact` Route-A 배선(R_gex 8단 사슬 템플릿) ③무기 편입은
   대표님 기판정("예측력 측정 후") 보존 — 비활성 스캐폴드까지만.
3. F축 잔여: N4(파생 3블록 detector 수렴)·N6(롱 대칭 무기)·D8(freshness 계약).
4. 이월 급소 원장(`DESIGN_FLESH_AND_SKIN.md` + Task #8): RuntimeTicks default-executor
   미조인 / replay fundingInfo 근본(transport 서빙 or 1회 기록 — CLI 침묵은 임시) /
   소창 fundingRate PIT / blueprint 재조립 seam(A3-c — 대기시간 다이얼 15무기 확장의
   전제) / fingerprint 2-슬롯 / suppressed_action 타입 컬럼 / run_id 코드 digest(B7).
5. 데스크 실브라우저 스크린샷 QA(앱 기동 시 1회) · lightweight-charts SRI 해시(1줄).

## 4. 함정·계약 (새 작업자가 밟기 쉬운 것)

- **커밋 규율**: 병행 에이전트 있을 때 광역 `git add`/`git rm` 스테이징 오염 실사고
  2회 — pathspec 커밋만. 검수 하니스 가동 중 커밋 금지(review_stack).
- **manage 계층** = review_priority: manual-only 모드(ManageMode)는 리플레이 전용
  seam — 라이브 조립이 non-LATTICE를 받으면 raise(transport+clock 지문). 건드리면
  2렌즈 REFUTE 필수.
- 성적표 소비 시: **batch_version 9 / report_version 7**(2026-09-08 S04 유니버스: 한 런이 여러 데이터셋(심볼)을 하나의 가상시계·자본·reservation·kill authority 로 재생한다. `dataset.datasets`=[{id,digest,symbol}] · `dataset.exchange_info_source`(규칙 스냅샷을 준 데이터셋 = 가장 이른 serverTime 하나, 병합 없음) · 배치 헤더 `universe_id`/`datasets`/`symbols`, 출력 `<universe_id>__<step>.json`. **`dataset.dataset_id`/`digest` 는 이제 유니버스 좌표**이고 데이터셋 하나짜리 런에서는 종전 값과 같다. 판 7 은 **시간 동작 계약**도 싣는다(`time_axis`): 리플레이가 라이브와 같은 쿼터 쿨오프를 쓰고(구판은 조립에서 0.0 으로 껐다), 봉 사이의 정산·KST 자정·마감시각(쿨오프 종료·인텐트/시나리오 TTL)을 좌표로 밟는다. **레인 순서는 모든 좌표에서 라이브 워커 순서 단일**이다(2026-09-08 2차 검수: 정산 좌표만 진입을 뒤로 돌린 1차 교정은 리플레이를 라이브보다 엄격하게 만들어 되돌렸다 — 라이브 5s 루프는 독립이라 같은 순간 `entry→manage` 가 가능하고, 기본 채점 권한은 LATTICE = 라이브 거울이다). 8/6 이하 행은 전부 단일 심볼 런이고 **결정 시각 자체가 다르다** — 같은 잣대로 비교 금지) / 그 이전 기준 = batch_version 8 / report_version 6(2026-09-08 S01: ENTRY/ADD 분리 `add_fills` 신설, `positions_closed` = 창 끝 잔량 0 인 완전 종결만, `partially_closed_open_positions` 신설 — 8/6 미만 행의 `entry_fills` 는 ENTRY+ADD 합산이고 `add_fills` 키 부재 = 결측이지 0 아님) / 그 이전 = batch_version 7 / report_version 5 / quant v2(2026-09-03 대표님 (b) —
  5/7 = 관리 권한이 런 파라미터화, **기본 LATTICE = 라이브 거울**·note 모드 의존;
  4/6 = 매뉴얼-only 채점 + 억제 크기 `manage_suppressed_by_action` + 낙폭 개명
  `max_realized_drawdown_*`; report 판 3 = 소스 digest). **축 구분: report_version ≤4 /
  batch_version ≤6 = 전부 매뉴얼-only 채점 · report_version 5 / batch_version 7 = 모드
  명시(기본 격자)** — 두 축은 관리 권한이 달라 비교 금지, 구판(manage_mode 부재)은
  "격자 혼합 채점"이라 역시 비교 금지.
- cProfile 시간값은 이 워크로드에서 ~5배 왜곡(호출 과다 코드 과대) — 성능 수치는
  perf_counter로. run_replay 기본 스텝 = **15m**(캠페인 표준은 5m — 혼동 실사고 있었음).
- `pytest -q`는 pyproject addopts와 겹쳐 `-qq`가 되어 요약이 사라짐 —
  `-o addopts=""` 필수.
