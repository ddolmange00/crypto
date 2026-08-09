---
type: session-result
date: 2026-08-10
scope: 전 시스템 검수 (exe·데이터수집·소비배선·LLM·안전·전략19종·시나리오정합·학습·테스트·리플레이·구조)
harness: workflow A(12 agents) + workflow B(16 agents), 모두 opus/high, 축별 독립 REFUTE 검증 통과
lead_verified: pytest 실행·git 상태·시크릿·무기 개수·실거래 누수 grep
---

# 2026-08-10 전 시스템 검수 — 대표님 지시 "모든 시스템 부분 완전 꼼꼼하게"

## 0. 최종 판정

**"전략만 새로 수립하고 섀도우로 돌리며 튜닝" 단계가 아니다.** 전략을 담는 **공통 계약 5개**가
현재 어떤 전략을 넣어도 같은 방식으로 무력화시킨다. 뼈대(01→07 진입측)는 견고하나
관리측(08)·채점측(09)·백테스트 루프가 전략 재수립을 받아낼 상태가 아니다.

## 1. lead 직접 실측 (1차 출처)

| 항목 | 결과 | 근거 |
|---|---|---|
| 전체 테스트 | **5,589 수집 / 전부 통과 (exit 0)**, 260 파일 | `.venv-win\Scripts\python.exe -m pytest -q tests/auto_trade` 실행 |
| 실거래 누수 | **0건** | src 전수 grep(hmac/signature/X-MBX-APIKEY/order/listenKey) → 주문·서명 코드 없음. `infra/market_data.py:47`은 해당 토큰을 금지어로 보유 |
| 봇 가동 | **정지** (stale lock 잔존) | `runtime.lock` PID 48516 미생존. 최종 런타임 기록 2026-08-10 00:46 |
| 무기 개수 | **19종** (문서·프롬프트의 17/18은 드리프트) | `weapons/` 디렉터리 20개 중 `__pycache__` 제외 |
| untracked 프로덕션 모듈 | **11개** | `git status --porcelain 00_auto_trade/src` |
| 시크릿 | `docs/PASSWORD.txt`(44B)·`docs/project_secrets.tgz.enc` **untracked + .gitignore 미등재** | `git status` + `.gitignore` grep 0건 |
| replay 데이터 | **0건** — `data/replay/` 디렉터리 자체 부재 | `Test-Path data/replay` = false |

## 2. 즉시 조치 (S1 — 대표님 확인 필요)

### 2-1. 시크릿이 커밋 사정권에 있다
`docs/PASSWORD.txt`, `docs/project_secrets.tgz.enc`가 untracked이면서 `.gitignore`에 없다.
**지금 `git add -A`를 하면 원격(private이지만) 저장소에 비밀번호가 영구 기록된다.**
2026-08-04 실사고(하니스 프로브 미복원분이 `git add -A`로 쓸려 들어간 `c017f0e7` 오염)와 같은 표면.

### 2-2. git HEAD 체크아웃은 부팅 불가
untracked 11개 중 `app/execution_capture.py`는 주문 경로 3개가 **직접 import**한다
(`entry_execution.py:85,349` · `exit_execution.py:94,228` · `manage_execution.py:72`).
나머지 10개: `infra/capture_receipts.py`, `infra/telegram_ssl.py`, `infra/windows_stop.py`,
`learn/capture_completeness.py`, `learn/counterfactual.py`, `learn/join_closure.py`,
`learn/semantic_replay.py`, `manage/evaluations.py`, `replay/_cli.py`, `replay/decision_audit.py`.
즉 **현재 동작하는 시스템은 워킹트리에만 존재**한다. 디스크 사고 = 전량 소실.

## 3. 축별 결과

### A1 exe / 데스크톱
- exe는 뷰어가 아니라 **수명주기 컨트롤러**. 기동 → `crypto_desk.py --ensure`(:9103, kill 래치 활성 시
  관측모드 봇 자동기동), 종료 → `--teardown`(포지션 0이면 봇 graceful 정지). ProcessLease로 직렬화.
- 경로 처리 건전(`sys._MEIPASS` 0건, DB는 디스크 ROOT 기준). WebView2 DLL 전량 번들 확인.
  exe(08-09 03:47) > 소스(03:45) — 동기화됨.
- CONFIRMED 결함: ①크래시·강제종료 시 teardown 미실행 → 데스크·LLM 사이클 무기한 잔류
  (대표님 "앱 끄면 꺼지게 — CPU" 계약이 정상종료에서만 성립) ②'봇 시작'과 자동기동 **두 경로 모두**
  `--no-dash` 미전달 → 은퇴 선언된 :9102 uvicorn 매번 동반 기동, 종료마다 20초 낭비(로그 실증)
  ③데스크 종료가 Windows에서 항상 `taskkill /F /T` ④조용한 폴백 6곳(사유 소실) ⑤desktop/windows
  일체 git 미추적인데 추적 중인 `crypto_ctl.py`가 미추적 `win_process`를 import.

### A2 데이터 수집 — 이 저장소에서 가장 규율이 강한 축
- **룩어헤드 0건 확인.** 단일 capture clock 1회 판독(`capture.py:258`) → coherent watermark
  = min(captured_at, required event_time)(`builder.py:33-53`) → per-timeframe 수신시각으로
  형성 중 봉 승격 차단(`builder.py:131-150`). 지표는 전부 잘린 closed window에서만 계산.
- 거래소 시계 오프셋 실보정(5회 샘플·RTT 최소 채택·초과 시 클램프 아닌 거부, `exchange_clock.py`),
  프로덕션 scan clock에 실주입(`bootstrap.py:769`). 전 경로 aware UTC 강제.
- 수집 필드 = 14 GET/심볼/틱(klines·premiumIndex·openInterest·LSR·taker·topLSR·divergence·
  fundingRate·fundingInfo). 주기 scan 45s / watch·entry·exit·manage 5s / kill 10s / macro 120s / GEX 300s.
- CONFIRMED 결함: mark 신선도 90초가 scan cadence 다이얼과 비결합(다이얼 상향 시 조용한 기아→kill) ·
  429/418 쿨다운이 kline 경로에서 삼켜져 rate-limit이 '데이터 없음'으로 둔갑 ·
  문서(CLAUDE.md §4 "env 소비자는 notify.py 유일")가 거짓 — FINNHUB/FRED 키가 매크로·뉴스·GEX 전 계층 게이트.

### A3 수집 데이터가 매매에 쓰이는가
- 대체로 정직하다(결측을 0/중립으로 위조하는 폴백이 결정 경로에 거의 없음).
- CONFIRMED 결함: ①매크로 레인 "ZERO trading impact" 주석 **3곳 + 2곳(검증자 추가) 전부 거짓** —
  실제로는 `hazard_size_multiplier`(포지션 크기)와 `MACRO_FAVORABLE_HOLD`(홀드 연장)를 바꾼다
  ②벤더 키 부재 시 하자드 사이징 축 + **키가 필요 없는 Deribit GEX 레인까지** 로그 한 줄 없이 사멸
  → ACTIVE 무기 `R_gex_reversal_scalp` 영구 기권 ③dead collection: `index_price` 소비자 0,
  `trend_facts`/`bar_flow_facts` 판정 소비자 0 ④heat 정의 이원화(stop 없는 포지션에 `heat.py`는
  fail-closed, `sizing.py`는 fail-open 0).

### A4 LLM 개입 — 봇 결정에는 0
- **봇 프로세스(`auto_trade/**`) 안에서 주문·진입·사이징·청산·스톱 어디에도 개입하지 않는다.**
  근거: bootstrap/composition에 LLM 어댑터 주입 0건, `auto_trade` 트리 `ollama` grep 0건,
  `clamp_management_proposal` 프로덕션 호출자 0건, 봇이 `ollama_*.sqlite3`를 여는 코드 0건.
- 실가동 LLM = **봇 밖 데스크 프로세스** 4표면: ①`ollama_desk_brief`(30분 주기 브리핑)
  ②`ollama_manage_shadow`(관리 판정 그림자 채점) ③`ollama_trade_review`(청산 복기)
  ④`desk_data.direction_ai`(증거 id 3개 선택만, 실패 시 결정론 폴백).
  최대 권한 쓰기 = `generate_bundle_from_draft`(백테스트 번들 생성, 3겹 fail-closed).
- 엔드포인트 loopback 하드 강제(`ollama_client.py:43-47`), 스키마 위반 시 행 미저장(fail-closed),
  LLM 실패 = 낡은 값 유지(거짓 갱신 없음).
- CONFIRMED 결함: `manage/llm.py` clamp 코어가 생산자 0인 dead wiring(배선 시점 잠재결함 3종 내장) ·
  `utils/llm_async_check.py`가 purge된 V2 `llm_advisor`를 부르는 죽은 훅(전 예외 삼킴) ·
  대시보드 clamp 배지가 검사 4종 뺀 오프라인 근사인데 UI에 근사 표기 없음.

### A5 자동매매 안전
- 공격해도 깨지지 않은 것: 실거래 누수(GET 하드코딩 + 경로 allowlist + 금지 파라미터 이중 차단),
  kill claim→fill TOCTOU, mutation 단일경로(07), SL no-retreat CAS, 멱등키, reducer-lock 직렬화.
- **CONFIRMED S1**: kill authority의 metric 축이 **단일 슬롯이고 선점이 없다** — 하위 사유
  (`recovery:`/`worker_critical:`/`entry_rate:`)가 축을 점유한 상태에서 일일손실 -5%가 터지면
  `daily_loss:` 사유가 기록되지 않아 **전 포지션 flatten이 발화하지 않는다**(진입 차단은 유지).
- CONFIRMED S2: 기본 다이얼(`target_notional_fraction=1.0` × `max_total_margin_fraction=0.50`)이
  산술적으로 **동시 포지션 1건**을 강제 → heat·cluster·6심볼 분산 장치가 전부 사문화.
- CONFIRMED S2: late-fill 카브아웃이 REJECTED/EXPIRED 주문을 FILLED로 되살린다.

### A6 데이터 갭
- 2026-07-21의 "미장·이벤트 축 부재"는 **더 이상 사실이 아니다**. 실가동 확인(read-only probe):
  macro_observations 9필드×14행(최신 08-09 15:45 UTC), gex BTC 7/ETH 6 FRESH, news 37행.
  소스 6 호스트 = fapi.binance · fstream · finnhub · FRED · yahoo(^VIX/^TNX) · deribit.
- **그러나 미장 축은 03 전략·04 시나리오·05 진입·06 리스크에 단 한 줄도 닿지 않는다**
  (weapons/·strategy/·scenario/·risk/engine.py grep 0). 닿는 곳은 사이징 축소 배수와
  08 홀드/ADD 넛지뿐. 즉 "미국 지수 관계성 기반 방향성 매매"는 여전히 미구현이고,
  있는 것은 "미국 지수 기반 위험 축소"다.
- CONFIRMED 결함: 미장 change_pct를 세션 감쇠 없이 24/7 소비(금요일 종가가 주말 내내 사이즈를 줄임) ·
  주말·휴장 행이 ^VIX 백분위 분포를 중복 오염(사이징 직결) · ^VIX 레짐이 20일 표본 요구인데 실측 2일 ·
  이벤트 캘린더 100% 하드코딩, 2026-12 소진 · 미구현 오버레이 3종(CONTAGION·LIQUIDITY_DROUGHT·
  EXCHANGE_DEGRADED)을 6개 fade 무기가 차단조건으로 선언 → 영구 무발화 · forceOrder 청산 스트림
  durable 저장 0(캐스케이드 히스토리 영구 유실) · 호가(depth) 시계열 미저장.
- 추가수집 우선순위(전부 무키 또는 기존 키 재사용): **P1** OI 히스토리 5m(이미 allowlist, 소비자만 없음)
  **P2** 현물 가격/거래량(api.binance.com → 현물-선물 CVD gap) **P3** 지수선물 ES=F/NQ=F(Yahoo 무키,
  호스트 이미 allowlist → 미장 24/5 복원) **P4** FRED 히스토리 백필(레짐 백분위 즉시 활성)
  **P5** forceOrder durable 저장(이미 수신 중, 저장만 없음 — 시간 민감) **P6** depth 시계열 OBI
  **P7** Deribit 옵션 taker 방향(GEX 부호 실측). desk는 이미 현물 CVD·DVOL·IV 스큐·OI 사분면을
  수집 중이나 봇 배선 0 — 새 벤더보다 **이미 흐르는 데이터를 판단 경로에 붙이는 것이 1순위**.

### B1~B3 전략 19종 타당성
- 공통: 룩어헤드 **0건**(전 계열 확인). detector 구현 품질 자체는 높음.
- **공통 계약 결함 3개(어떤 새 전략도 그대로 상속)**:
  1. **무기 SL은 집행 스톱이 아니다** — `risk/engine.py:264` `stop_fraction = max(policy, invalidation)`,
     기본 policy = swing/day 1.0% · scalp 0.5%. 무기가 튜닝한 ATR 스톱(0.22~0.54%)은 전부 덮인다.
     동시에 그 값은 08 논제 레인에서 살아 있어 **한 포지션에 스톱 숫자 2개**가 공존.
  2. **RR 하한이 파이프라인 어디에도 없다** — `min_rr`/`risk_reward` grep 0건. TP1은
     "수수료 하한(0.303%)을 넘는 **가장 가까운**" 레벨(`structural_target.py:173-206`)
     → 스톱 1.0% 대비 목표 0.303%(RR≈0.3)가 정상 승인. RF/BM 계열은 목표 분포가 하한에 밀착.
  3. **entry_cost_r 수수료 게이트가 스캘프에서 눈이 멀어 있다** — 게이트가 쓰는 stop_fraction이
     정책 스톱(0.5%)이라 0.20으로 통과하지만, 실제 논제는 더 가까운 invalidation(0.22~0.36%)에서
     죽으므로 실효 cost/risk ≈ 0.48R로 상한 0.33을 넘는다.
- 개별 CONFIRMED:
  - **`B_breakout_day`는 프로덕션에서 시나리오를 0건 생성한다** — LevelBook이 마크 기준으로 role을
    재배정해 `entry.hi >= mark` 가드가 LONG/SHORT 양쪽에서 항상 발화(detector 단계에도 동일 억제).
    이를 통과시킨 회귀 테스트는 실제 book이 만들 수 없는 fixture를 씀 = 검수망이 가려온 결함.
  - `C1` 패턴 유사도 허용오차가 가격분수 항(1.5%)에 지배되어 ATR 항이 죽음 → "이중천정/H&S 형태 검사"가
    사실상 무조건 참. `C2` bear_flag는 패턴을 탐색하지 않고 고정 오프셋 + 창 양끝점을 피벗으로 씀.
  - `S_sweep` 무효화선이 방금 지나온 sweep 꼬리 **안쪽**에 놓임(A_pullback도 동일 클래스) ·
    레짐 계약 분열(spec {RANGE,TRANSITION} vs blueprint RANGE만) → TRANSITION 후보는 영구 defer.
  - **A·C1·C2·S 임계 60여 개에 근거 주석 0개**(A5·A6은 리플레이 실측 통과율까지 기록 — 극단적 비대칭).
  - **detector의 strength/reliability가 어떤 진입·사이징 게이트에도 소비되지 않는다**(confluence는
    그룹 "존재"만 셈). style='scalp' 라벨과 실제 타임프레임 불일치(9종 중 8종이 M15/H1 무기).
  - `TargetSpec.exit_frac`는 전 무기가 선언하고 아무도 읽지 않는 죽은 필드(TP는 전량 closePosition).

### B4 전략↔시나리오↔진입↔관리 배선
- 뼈대는 실제로 fail-closed: 무기 발견이 물리 디렉터리 대조, 8개 arsenal 불변식이 bijection을
  boot에서 강제, 위반 시 프로세스 사망. 19/19 ACTIVE·regime 선언 manifest↔detector 일치.
- CONFIRMED 결함: ①**maker/passive 진입 레인 전체가 dead** — 19무기 중 `execution_preference`
  선언 0 → 100% taker ②`spec.style`이 자유문자열 — `{scalp,day,swing}` 밖 값을 쓴 **신규 무기는
  boot·scan·materialize를 다 통과한 뒤 opportunity gate에서 매 틱 조용히 defer**(경고 로그만,
  카운터·에스컬레이션 없음) ③`manage/playbook.py`(선언 매뉴얼, 대표님 확정 산출물)가
  **replay 전용 — 라이브는 `playbook=None`** ④setup dedup으로 exit_policy.style이 최초 프레임에 동결
  ⑤08 관리 레인이 invalidation observation_rule 레지스트리를 우회 ⑥무기 필수 선언 필드 11개가 write-only.

### B5 학습 루프
- PIT 무결성은 실질이 낫다(`point_in_time.py`는 호출부 0인 장식이지만, 실제 강제는 store 경계의
  이중 시계(observed_at + available_at)에 진짜 걸려 있음). **S0 룩어헤드 0건.**
- **CONFIRMED S1 — 대표님 현재 국면에 직결**: `CellKey`에 **전략 코드 버전 축이 없다**.
  `strategy_id`를 유지한 채 무기를 재작성하면 **구 로직의 관측·n_eff·band·ARMED 전이가 그대로
  새 전략에 승계**된다(반면 `scan_disposition`은 `arsenal_digest`로 run을 분리 — 같은 시스템 안에서 규율 분열).
- CONFIRMED S1: walk-forward 단조성 증명이 **최초 승격의 정상 경로에서 단일 cut으로 축퇴**하면서
  `monotonicity_verified=True`로 보고 · 부트스트랩 셀에서 EV 게이트(`economically_selectable`) 건너뜀.
- CONFIRMED S2: arm 게이트 다중검정 보정 없음 · 홀드아웃 기구(`acceptance.py`·`trials.py`) 소비자 0 ·
  `join_closure.py`(919줄) 소비자 0 · birth attribution **삼중 구현**(하나만 시나리오 폴백 허용,
  그 소스는 reaper가 지워 시간이 지나면 같은 포지션이 다른 라벨을 받음) ·
  실현결과→매매행동 폐루프가 `calibration.lookup` 단 하나이고 전 셀 ungraduated.

### B6 테스트 진위
- 껍데기가 아니다: 거짓위안 테스트 희소(assert 없는 함수 7개, 전부 정당한 smoke),
  mock 행위검증 0건, 프로덕션 test-only 백도어 0건. kill authority 40+ · effect_store CAS 55 ·
  manage priority lattice C(27,2) 전수 · GET-only allowlist는 진짜 불변식을 잠근다.
- **그러나 "전략을 갈아끼울 때 회귀를 잡아주는가" = 아니오에 가깝다**:
  - **실제 무기 19종 중 0종이 01→09 파이프라인을 통과하는 테스트가 없다.** app 통합 테스트 16개
    전부가 합성 가짜 무기(FakeFiringDetector + SatisfiableAnchorBlueprint)로 돈다.
  - 무기별 계약 테스트가 하드코딩 dict 순회 → **새 무기는 검사 대상에서 아예 빠진다**.
  - 정책2(심볼 제한) deny 분기 `symbol_not_allowed` 테스트 0건.
  - lookahead 방화벽 6개가 CWD 상대경로 → cwd가 다르면 조용히 통과. 대상 목록에서 `app/` 제외.
  - "모든 mutation = 07 경유" 불변식이 테스트로 기계화되어 있지 않음.
  - execute/·scenario·risk·learn·infra 5개 계층에 import 경계 테스트 0건.

### B7 Replay Lab
- **합격점**: 별도 시뮬 경로 없음 — `build_runtime` 단일 조립, 체결은 `execute/shadow`,
  수수료·펀딩 프로덕션 소유, PIT 차단(봉 확정 closeTime+1ms, metrics T+5m), 결정론 run_id +
  byte-identical 리포트 계약. inert notifier·HistoricalTransport 조립 게이트가 raise로 강제.
- **그러나 지금 5년 백테스트로 로스터를 재수립할 수는 없다**:
  - 이 머신에 **데이터셋 0건**(`data/replay` 부재). 필수 시리즈 파티션 1개 404면 5년 런 전체 거부.
    1전략×5년 소요는 캐시 수술 후 **미측정**(구 실측 41h/전략).
  - **전략 파라미터 변주축을 드라이버가 하드 거부** → "백테스트 돌리며 전략을 하나하나 수립"하는
    루프가 코드로 열려 있지 않다.
  - **채점되는 관리가 폐기 지시된 08 동적 격자** — 선언 매뉴얼은 가산 오버레이이고 RUNBOOK 배치는
    빈 매뉴얼로 돈다.
  - 배치 파이프라인이 **19전략 로스터를 하드코딩** → 20번째 무기는 조용히 빠지고 검증은 초록불.
  - 체결·유동성 모델이 창·심볼 무관 상수(2021 알트 구간 낙관 편향) · 이벤트 캘린더 2025-01~이라
    5년 창의 약 68%가 이벤트 게이트 없이 돎 · MDD가 실현 청산만으로 계산(보유 중 낙폭 미반영) ·
    워크포워드·홀드아웃은 문서 주장뿐(`evaluate_acceptance` 소비자 0).
  - 리플레이는 12레인 중 6개만(calibration 사이징·passive tape·macro 부재) · 1런=1전략이라
    포트폴리오 상호작용(heat·동시 캡·상관) 미검증 · step=5m은 라이브 30s의 1/10.

### B8 뼈대 무결성
- 진입측은 준비됨: 코어 전 계층에 하드코딩 전략 ID **0건**, 무기 발견 fail-closed,
  백테스터가 프로덕션 composition root 재사용(엔진 이원화 없음), TODO/FIXME/XXX/HACK **src 전체 0건**,
  except-pass 12곳 전부 근거 주석 있음.
- CONFIRMED 결함: **무기 선언 논지-무효화 33종 중 28종(85%)이 구조적 발화 불가** — 무기 단위로는
  **19무기 중 14무기가 발화 가능 disqualifier 0건**(차트·패턴 기반 무기 전부). `effect_store.py`
  10,553줄 god object가 6개 도메인 역방향 import · `manage/disqualifiers.py`가 RF3/RF4/RF6 진입
  임계를 값으로 복제(참조 주석의 행번호는 이미 stale) · CLAUDE.md 모듈 표가 실코드 절반 미반영
  (비-무기 모듈 192개 중 104개 미기재, replay(11) 계층 통째 누락, 경로가 아직 macOS) ·
  `.tmp_probe_lifecycle_2`/`.tmp_probe_visibility_2` 잔재(실DB 사본, .gitignore 미등재).

## 4. 전략 재수립 착수 전 반드시 닫아야 할 것 (권장 순서)

**0단계 — 보존·안전 (즉시)**
1. `docs/PASSWORD.txt`·`docs/project_secrets.tgz.enc`를 `.gitignore`에 등재
2. untracked 프로덕션 모듈 11개 + `scripts/ops/win_process.py` + `desktop/windows/*`(소스) 커밋
3. `.tmp_probe_*` 2개 제거

**1단계 — 전략 그릇 계약 (이것이 없으면 새 전략도 같은 결과)**
4. 스톱 소유권 확정: 구조 스톱을 집행 스톱으로 승격 + 사이징 축소, 또는 무기 ATR 스톱 다이얼 제거
5. RR 하한 게이트 신설(`nearest_target_clearing_cost`에 min_RR, 또는 06 게이트)
6. `entry_cost_r`의 stop_fraction 소스를 실효 이탈거리로 교정
7. `spec.style`을 Enum으로 잠그고 gate defer에 카운터·에스컬레이션 추가
8. 논지-무효화 어휘 33종의 발화 가능성 복구(또는 선언 금지 + boot fail-closed)
9. `manage/playbook.py`를 라이브 `build_runtime`에 배선(현재 replay 전용)

**2단계 — 채점 신뢰성**
10. `CellKey`에 전략 코드 digest 축 추가(구 전략 학습상태 승계 차단)
11. walk-forward 단조성 축퇴 시 `verified=False` 반환
12. kill metric 축 선점 규칙(daily_loss/drawdown이 하위 사유를 밀어내도록)

**3단계 — 백테스트 루프 개통**
13. 데이터셋 다운로드(RUNBOOK §1, 심볼당 ~2.4만 파일·370MB)
14. 드라이버에 파라미터 변주축 개통(현재 하드 거부) — "백테스트로 전략 수립"의 전제
15. 배치 로스터 하드코딩 → `assemble_weapons()` 동적 유도로 통일
16. 무기 19종 중 최소 대표 3종에 01→09 E2E 테스트 신설(현재 0종)

## 5. 남은 위험 요소
- 본 검수는 **정적 분석 + read-only probe**다. 실가동에서만 드러나는 계열(부팅 순서 경합·시계 드리프트·
  반복 적용 발산)은 이번 범위 밖이다(PRINCIPLES §3-O⑥).
- `S_sweep quality 실효 임계 0.95%`, `L3 진입 창 체결 가능성`, `RF6 정체성 게이트 발화 가능성`,
  `L4 목표 도달성`은 UNCERTAIN — 리플레이 실측으로만 확정 가능.
- 문서 주장 "3515 passed"는 낡음(현재 5,589). 문서-코드 드리프트는 CLAUDE.md가 가장 크다.
