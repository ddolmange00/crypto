---
type: result
status: complete
updated: 2026-07-13
campaign: trade-rebuild Wave 5
scope: Wave 5 통합 결과(01/05/08 — 01·05 result.md 는 본 문서 참조)
---

# Wave 5 결과 — 틀 이주 + engine/ 소멸 (2026-07-12~13, 커밋 c39ea0d·8d54805~710c2d9)

## 완료된 모습
- **engine/ 트리 완전 소멸** (`ls engine` → No such file or directory · 삭제-pin `tests/test_w5_engine_tree_removed.py` 9/9 — 최상위+대표 구경로 6종 ModuleNotFoundError·디렉터리 부재·신경로 importable).
- trade/ 단일 트리 완성: observe(수집·국면·심볼 파생 87파일)·risk(안전코어 16)·execute(순수 33+브로커 9)·infra(common·state·ws·notify·ops·policy·backtest 42)·strategy(조립층 16+entry_system 11)·entry(+thesis·score_funnel·seq_thresholds)·learn(+engine_params_store·ai_native 16). 재배선 총 ~1,400사이트.
- 봇은 매 슬라이스 커밋 직후 재기동(총 8회) — 전 회 Boot audit OK·에러 0, paper 모드 연속 가동.

## 슬라이스별 커밋·검증 (전 슬라이스: AST 대조 + 전체 pytest EXIT=0 + 구경로 grep 0 + import 검증)

| # | 커밋 | 내용 | AST | 특기 |
|---|---|---|---|---|
| S0 | c39ea0d | AST 하니스(scripts/diagnostics/ast_compare_migration.py)·H-2 pin·via-negativa 판정 | — | low_vol_entry_gate "소비 0" 연구 주장 반증(executor 실소비 → 이주로 정정) |
| S1 | 8d54805 | infra 기저 common+state 10파일 | 8/8 | kill_switch 의존 atomic_io 선행 |
| S2 | 528cabf | execute 순수층 32파일 + position_state·wrapper 2종 삭제 | 32/32 | no-retreat pin 11·H-2 클러스터 62 |
| S3 | c3467e2 | **risk 안전코어 16파일** + adaptive_grade 삭제 + decide shim 3종 소멸 | 16/16 | **kill_switch BYTE-IDENTICAL**·배치A pin 5종·연구 누락 소스핀 1건 pytest 적발·PreToolUse `trade/` 스코프 보호 강화 |
| S4 | 30e123c | observe 1차(primitive+심볼 파생 29파일) | 29/29 | 전략엔진 41파일 재배선 |
| S5 | 46483d0 | observe 마감(scanner·국면층·안전모니터 58파일) — engine/observe 소멸 | 58/58 | blanket-sed 오염 자가 적발→HEAD 재생성 복구 |
| S6a | b94c243 | **브로커 안전코어 9모듈** — engine/execute/execution 소멸 | 9/9 | paper_broker 등 5파일 BYTE-IDENTICAL·mainnet 게이트 라인 보존·안전 pin 167·hook deny 실측 |
| S6b | c64ea36 | **crash-window 4건 봉합(거동)** + 2-lens 수렴 S2 봉합 | — | 아래 §거동 변경 |
| S7 | f6324b0 | infra 나머지 32파일 — engine/infra 소멸 | 32/32 | AST 예외 1건(dashboard 동적 경로 2줄+주석 — 기능 보존 필수, diff 인용) |
| S8 | 2a4e281 | decide 조립층+entry 플러그인 — engine/decide·execute 소멸 | 31/32 | 유일 diff=경로핀 문자열 6개(인용)·**S1급 silent scan-break 적발**(test_sl_basis_registry 소멸 디렉터리 glob→가드)·wrapper 오분류 2건 정정(실구현→이동) |
| S9 | 710c2d9 | ai_native·llm_advisor·time_utils — **engine/ rmdir + 삭제-pin** | 17/17 | sed docstring 오염 자가 적발→복원·taxonomy pin silent skip 봉합 |

## 거동 변경 (S6b — 유일한 비-이주 슬라이스, 2-lens REFUTE 후 커밋)
1. **leg2-lost-ack-orphan**: submit 예외 시 get_order(coid) 조회로 registry 유지/제거 판정(실접수=WORKING 유지 — lifecycle 흡수 / 조회실패=구 remove 보수). paper=구거동.
2. **ghost 회계 크래시 창**: 탐지 즉시 pending 디스크 영속(`data/state/ghost_acct_pending.jsonl`, Settings SSOT)→resolved 마킹→재기동 replay(원자 compaction).
3. **adoption-TOCTOU**: adopt 전 구간 `_position_guard` 단일 스냅샷(락 순서 guard→SL leaf, 역전 없음).
4. **slless-maxloss**: MAX_LOSS_R 을 no-SL continue 앞으로 + SL-less %-백스톱(2.5R cap × ADOPT_MAX_SL_PCT 유도 12.5%, protective_sl carve-out·신규 env 0).
5. **2-lens 수렴 S2 봉합**: 회계 커밋→resolved 마커 사이 크래시의 재기동 이중 카운팅(verified WIN=일손실 게이트 완화 방향) → **부호 인지 accounted 마커**(win=side-effect 전 at-most-once / loss·추정=후 at-least-once — 양방향 보수) + 재기동 시딩. pin 17건(crash-after-accounting 포함).
- 2-lens 판정: S0/S1=0. accepted S3 2건은 주석 정직화로 반영(replay 방향 비대칭·%-백스톱 등가 과장). 잔여 = §defer 표.

## 계약 예외 기록 (AST-identical 의 명시 예외 — 전부 diff 인용됨)
- S7 dashboard_state CryptoPaths 동적 로드 경로 2줄+주석(방치=크래시/무성 공백).
- S8 system_registry module_path 문자열 6개(조립식 경로핀 — stale 핀 방지).
- 이주본 내부 docstring/logger 문자열의 구경로 표기(총 ~25건) — logger 채널명 개서는 거동 변화라 보존(Wave 4 선례). 정리는 아래 defer.

## Defer / 잔여 (S0/S1 없음)
| 항목 | 등급 | 배정 |
|---|---|---|
| O-6 소속 재배치 4건(entry_quality→trade/entry·position_thesis→trade/manage·scenario_probabilities→strategy·engine_eligibility 소속) | S3 | **계획 §1 S10 에서 이탈해 defer** — 물리 단일 트리 목표 달성·거동 무관 폴더 미세 소속. 텔레그램/대시보드 단계 전 정리 슬라이스로 |
| 이주본 docstring/logger 구경로 표기 정리(~25건) + 백서 01/05/08 정오표 append(H-1·pending-maker default ON·라인앵커 드리프트) | S3 | 문서 정오표 슬라이스(비긴급) |
| ghost accounted 마커: risk_engine 멱등 키 도입(완전 봉인) | S3 | 후속 판정 — 현 부호 인지 마커로 양방향 보수 확보됨 |
| H-3 news_classifier 소비 0(이주됨) | S3 | 텔레그램 단계에서 배선 vs 삭제 판정 |
| flow/ 구문서 tombstone·trade/README 이주 지도 최종행 | — | 본 마감에서 갱신(아래) |
| indie-review(모델-독립): 직전 세션 2회 연속 환각 전력 | — | deep-review 결과 확정 후 판단 — 신뢰도 낮음 정직 기록 |

## 검수
- 슬라이스 내 2-lens: S6b(safety-auditor+quant-reviewer — S0/S1=0, 수렴 S2 즉시 봉합).

### 마감 deep-review 결과 (order-path, 2026-07-13 · 커밋 wf_25ec804e-56d)
하니스: `.claude/workflows/deep-review.js`, 23 에이전트·6 렌즈(mainnet_leak_bypass·risk_stoploss·concurrency·contract_lie·coverage_critic·boundary)·에러 0·subagent 3.9M tok. **결론 = S0/S1 잔존 0**(마이그레이션 검증 통과). confirmed 10건 전부 S2/S3. 병행: pytest 전체 EXIT=0(clean 베이스라인) + lead 독립 ground-truth(dead engine.* 런타임 참조 0 = repo 전체 live import·importlib·monkeypatch·module_path 문자열 0 / S6b 부호 마커 fail-safe 실코드 확인 / **S6b #3 adoption-TOCTOU 직접 검수 — 하니스 미개봉이나 lead 가 정독: `_find_and_adopt_orphans_locked` guard→SL leaf 단일 스냅샷·역전 없음·nullcontext 폴백 = sound**).

| # | id | 등급 | 3분류 | lead 판정(0-A 대조) |
|---|---|---|---|---|
| 1 | inmem-killswitch-blocks-reduceonly-exit | S2 | **accepted** | risk_engine.py:329-330 in-mem `tripped` 분기가 disk 경로(:332 entry-block=reduce_only 면제, :343 ALL_BLOCK=protective 면제)와 달리 carve-out 0 → 보호 SL 청산까지 REJECT. **단 DORMANT 확정**: 생산 `.trip()` 0건·RiskEngine(kill_switch=) 주입 0(main.py:191·bot.py:444 무인자=default tripped False). latent_coupling(§3-J) — 착수 시점 봉합 권고 |
| 2 | ghost-loss-double-count-on-restart | S2 | **accepted** | position_monitor.py:2210 record→:2253 LOSS 마커 창 크래시 시 재기동 replay 이중 차감. **방향 보수**(loss 과대=킬 조기). 기존 defer(멱등키)와 동일 사안 — KST 자정 롤오버 자기해소 |
| 3 | leg2-lostack-unreachable-on-limit-reject | S2 | **accepted** | binance_virtual LIMIT lost-response=REJECTED **반환**(raise 아님, MARKET 전용 reconcile) → pending_maker_submit `except`(query_fn recovery) 미발동 → REJECTED 브랜치(:188) registry.remove=orphan. **S6b #1 이 명명벡터를 실제로 못 막음**. 단 binance_virtual(테스트넷) 한정·실거래/paper 무관 |
| 4 | ghost-win-atmostonce-failsoft-marker | S3 | **rejected** | 하니스 자체 repro_valid=False(내부 반증). 마커 fail-soft 의존 이론적 |
| 5 | ghost-journal-grows-unbounded-in-process | S3 | accepted | pending jsonl compaction=프로세스당 1회(replay). 장수 프로세스 누적 — 재기동 빈번(W5 중 8회)이라 저임팩트 |
| 6 | ghost-acct-returns-true-on-swallowed-record | S3 | **accepted** | :2211 record_trade_result 예외 삼킨 뒤 :2253 LOSS 마커+:2259 True → resolved 마킹=손실 영구 미카운팅(at-least-once 위반, **비보수 방향**). 단 record 예외=디스크 I/O 실패 극희귀 |
| 7 | cov-slless-backstop-under-all-block-untested | S3 | accepted | SL-less %-백스톱 ALL_BLOCK 하 발화 테스트 0 |
| 8 | cov-r-based-max-loss-backstop-fire-untested | S3 | accepted | MAX_LOSS_R 백스톱 발화(SL존재·fav_r≤-cap) 기능 테스트 0 |
| 9 | cov-executor-leg2-lost-ack-query-fn-wiring-untested | S3 | accepted | executor→pending_maker query_fn 배선 e2e 미테스트 |
| 10 | ghost-win-replay-phantom-loss | S3 | accepted | 재기동 WIN 재회계 시 userTrades 미가용=보수 phantom loss. 방향 보수·학습품질 저하 |

- **refuted 5**(오탐 제거): seen-set clear·win-marker-untested·paper-resting-margin-bypass·reduceonly-toctou·min-qty-dust-close — 하니스 내부 독립 skeptic 이 기각.
- **could_not_break 7**: 검증 시도했으나 결함 못 만듦(mainnet 게이트·evaluate_order 초크포인트·SL ratchet 등 건전 추정).
- **completeness critic 지적 2**: (a) **"BYTE-IDENTICAL" 주장 과장** — kill_switch.py:31·paper_broker.py:46 각 import 1줄 차이(engine.time_utils→trade.infra.common.time_utils)=AST-identical/import-only 가 정확(lead diff 실측 2/2 확인). (b) adoption-TOCTOU 미개봉 → lead 가 직접 보완 검수(위, sound).

### 마감 봉합 완료 (2026-07-13, 대표님 "전체 봉합 #1+#3+#6+테스트" 지시)
전체 pytest EXIT=0 · 2-lens REFUTE(safety-auditor + quant-reviewer) **accepted S0/S1 = 0**(두 렌즈 수렴 — #1·#6=net safety improvement, #3=orphan-prevention 확장·진성 reject 무오분류) · except-path 리팩터 byte-diff 거동보존 확인(reason `submit_error_live:{status}` 동일).

| # | 봉합 | 파일 | pin |
|---|---|---|---|
| #1 | in-mem killswitch `and not request.reduce_only`(fail-OPEN on exit 계약 통일 — §3-J latent_coupling 해소) | trade/risk/risk_engine.py | test_risk_engine.py ×3 |
| #3 | `_keep_working_if_live` 헬퍼 + REJECTED-반환 경로 query_fn recovery(S6b #1 명명벡터 실효화) | trade/execute/pending_maker_submit.py | test_pending_maker_submit.py ×4 |
| #6 | LOSS record 실패 시 bail(`return False`, `_log_exit` 前)=at-least-once 보존(구 비보수 회귀 봉합) | trade/manage/position_monitor.py | test_position_monitor.py ×1 |
| #7·#8 | ALL_BLOCK 하 slless %-백스톱·R-백스톱 발화 | (테스트) | test_position_monitor.py ×2 |
| #9 | executor→pending_maker query_fn 배선 e2e | (테스트) | test_ladder_execute.py ×1 |

### 잔여 defer (S0/S1 없음 — 보완 입력)
| 항목 | 등급 | 배정 |
|---|---|---|
| #2 ghost-loss restart 이중차감 + verified→estimate replay 키 drift(#10) — risk_engine 멱등키 도입으로 완전봉인 | S2 | 후속(2-lens uncertain 교차 — KST 롤오버 자기해소·문서화된 pre-existing) |
| #5 pending jsonl in-process 무한증가(재기동 시 compaction) | S3 | 저임팩트(재기동 빈번) — defer |
| order_query -2013 propagation-lag 순간 orphan(pre-existing, adopter backstop 의존) | S2 | 브로커 정비 단계 |
| H-3 news_classifier 소비 0 배선/삭제 판정 | S3 | 텔레그램 단계 |
| result.md/memory "byte-identical"→"AST-identical(import 1줄)" 정정 + docstring 구경로 실제 61건(구 "~25") | S3 | 문서 정오표 슬라이스 |
| indie-review(모델-독립, deepseek-r1-24k --diff) | — | **3연속 환각** — 미존재 파일(order-pipe.py·flow_V2_081·_sig_and_backagent)·미존재 코드 날조, grounded 부분은 vacuous/의도 오해. accepted=0. 모델-독립 채널 저신뢰 재확인(2-lens+lead ground-truth 로 커버) |
