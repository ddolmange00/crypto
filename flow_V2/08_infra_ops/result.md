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
- 마감 deep-review(order-path, 12파일·설계 3참조): 실행 — 결과는 본 문서 하단에 추기.
