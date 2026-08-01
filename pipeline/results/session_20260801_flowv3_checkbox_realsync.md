# 세션 결과 — flow_V3 문서 규약 확정 + 11계층 체크박스 실물 전수 동기화 (2026-08-01)

> **대표님 지시(원문 요지):** "goal.md에는 내가 말한 큰 틀과 큼직한 디테일, plan.md는 너가 스스로 조사(research.md에 기록)해서 하나하나 기록하고, 체크리스트로 작업하면 체크 좀 해두고. 지금 자꾸 문제가 많아 — 빵꾸도 많고 디테일이 너무 놓쳐져 있어."
> **수행:** ①3층 문서 규약을 `01_flow_V3/README.md`에 확정 ②11계층 Goal/plan 체크박스 471개를 실코드·테스트와 전수 대조(감사 서브에이전트 4팀, opus, read-only) ③lead 표본 재검증 후 문서 일괄 동기화.

## 1. 검증 기준선

- V3 전체 테스트: **5,159 tests collected · 전체 실행 exit 0 (전부 통과)** — `PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade`
- `[x]` 승격 기준 = 구현 코드 실재(file:line) + 해당 테스트 파일 실재 + 스위트 green. 프로세스 항목(조사·감사)은 산출물 실재로 판정.
- lead 표본 재검증(무작위 대조): loops.py 예외 삼킴·supervisor+테스트·smoke:307·learn event_window 0건·19 ACTIVE weapons·EMA warm-up·legacy import 0·acceptance int-skip·ES 하한 없음·InMemoryTrialLedger·ladder frac·_durable_denial_reason·Situation 27값 — **전부 감사 판정과 일치.**

## 2. 감사 결과 총괄 (471 체크박스)

| 계층 | 총 | [x] 승격 | 문구 정정([~] 재정의) | 폐기([-]) | 진짜 잔여 성격 |
|---|---|---|---|---|---|
| 00_app | 28 | 6 | 5 | 1 | loops 예외 삼킴·watchdog·backpressure·ports 확장 |
| 01_observe | 27 | 7 | 5 | 0 | ObservationFrame·arch test 잠금·09 journal provenance |
| 02_levels | 34 | 1 | 2 | 0 | **드리프트 아님** — codex D02 target 기준 정직한 미착수(구현 0) |
| 03_strategy | 42 | 12 | 6 | 0 | H4 7종·특수 4종·EMA/magic 상수·manifest stale |
| 04_scenario | 46 | 14 | 4 | 0 | SL/TP 기하 SSOT(G2/G3/G5/G6/G9) |
| 05_entry | 34 | 9 | 7 | 0 | post-intent 생산자·E5 release·typed defer |
| 06_risk | 44 | 10 | 7 | 0 | PSD 상관·partial consumption·M7 LLM |
| 07_execute | 45 | 29 | 6 | 1 | 데드맨 T·property-based·liveness trap probe |
| 08_manage | 74 | 30 | 4 | 0 | M7 LLM 배선·조기컷 arming·survival curve |
| 09_learn | 56 | 3 | 6 | 0 | **문서가 정직** — L2/L4/L6~L10 진짜 미구현 |
| 10_infra | 31 | 9 | 7 | 1 | checksum/backup·watchdog·rate meter·I5 coordinator |
| **합계** | **461+10 SUPERSEDED류** | **130** | **59** | **3** | |

**거짓 체크(FALSE-CHECK) = 전 계층 0건.** 기존 [x]는 전수/표본 대조 모두 실증됨. 드리프트는 전부 "미체크인데 이미 구현" 방향.

**계층별 드리프트 성격 3분류:**
- **문서 뒤처짐(대부분)**: 07(29건)·08(30건)이 최대 — 특히 08 Goal §10은 10/10 전부 구현+테스트 실재인데 전부 미체크였음.
- **문서가 앞섬(02_levels)**: 2026-07-30 codex 캠페인이 체크박스를 미래 target(D02-01~09) 기준으로 재작성 — 미체크가 정직한 상태.
- **문서가 정직(09_learn)**: plan §1 선언 9파일(reconstruct·metrics·folds·multiple_tests·bootstrap·stress·promotion·llm_review·reports) 통째 미생성 — 미체크 유지가 맞음.

## 3. 확정된 진짜 빵꾸 목록 (동기화 후 남은 미체크 = 실작업 대상)

### A. 안전·운영 (우선순위 상)
1. **`app/loops.py:71-78` tick 예외 삼킴** — 지속 실패 tick이 supervisor 재시작 예산으로 승격 안 됨(codex R8·S1, 00 Task 4.8). worker 사망 경로만 escalate.
2. **heartbeat artifact·external watchdog 부재** — `publish_health`=logger 1줄, 외부 liveness는 ctl의 간접 추론뿐.
3. **`AppHealth` 3필드뿐** — kill_state/data_state/loops 없음 → 단일 phase reducer 미성립.
4. **backup/checksum manifest 전무** — 다중 sqlite plane(effect/scenario/learning/observations) 복구 기준점 없음.
5. **데드맨 타이머 T 부재** — protection_debt 에스컬레이션은 상태 기반만, 경과시간 입력 0.
6. **bounded backpressure 부재** (00 Goal:114).

### B. 수익 정밀도 (04 SL/TP 기하 SSOT — MISSING 8건이 한 덩어리)
7. **G2 gross-RR 바닥** — RR 검사가 BM1·R_gex·RF1 인라인 3건뿐, 나머지 16무기 0 (비용 하한은 별도 이중 방어 실재 — 처방 범위 재판정 필요).
8. **G3 노이즈 버퍼 4종 불일치** — uncertainty/0.0/width-frac/ATR유도 무기별 제각각, `scenario/sl_tp.py` 미신설.
9. **G5 target 사다리·LVN-skip 부재** — 단일 최근접-비용통과 선택뿐.
10. **G6/G9 commission_r 부재·blended RR 미재계산** — 왕복 수수료가 `max()`에 삼켜짐(geometry 층; 06 관리경로엔 blended 실재).
11. **EMA warm-up 결함** — `weapons/A_pullback_swing/detectors.py:138` 최소봉수=period(EMA50≈SMA50, 백테↔라이브 skew).
12. **magic constants** — 동 파일 :74,88,150,157 리터럴(0-A 위반).

### C. 학습 무결성 (09 — Phase 2 승격 판정 전 필수)
13. **acceptance 3결함**: `acceptance.py:131-135` int/bool isfinite 우회 · `:182` ES 하한 없음(음수 통과) · `:197` insufficient가 REJECT 뒤 평가.
14. **holdout 원장 InMemory 단독** — 재시작 시 단일접근 가드 리셋(`trials.py:66`).
15. **PIT `latest_available` 미배선** — 호출부 0·__init__ 미export (S0-uncertain).
16. **09 journal에 event-window/hazard provenance 0건** — 사이징 ×0.5 사건이 원장에 안 남아 귀인 불가.
17. **L6~L10 미구현** — folds/DSR·PBO·FDR/stress/promotion 상태기계/LLM review.
18. **`migration_manifest.py` stale** — REWRITTEN 5엔진 vs 실물 19 ACTIVE(`assert_cutover_ready` 과잉 비관).

### D. 배선 잔여 (설계 완료·소비자 미배선)
19. **M7 LLM proposal 전체** — typed clamp 코어만 실재, production caller/outbox/journal/재주입 0 + escalate 무조건 통과(S3-1: LLM 단독 P4 HOLD runner→FULL_EXIT 가능 — 배선 시 함께 봉합 필수).
20. **06 PSD 상관** — 문자열 cluster 맵뿐, rolling ρ·PSD 투영 부재.
21. **partial consumption 생산자 0** — `PARTIALLY_CONSUMED` 상태만 정의.
22. **05 post-intent 이벤트 생산자 0** — RISK_APPROVED~FILLED FSM 수신 가능·생산자 없음(08이 별도 생산).
23. **EntryPreparationService가 여전히 `app/` 소유** — app=ports-only 미달(00 Task 4.10 절반).

### E. latent·기타
24. invalidation TF leg 키잉(`entry/invalidation.py:62`) · touch_reclaim dead code(`trigger.py:86-123`) · typed defer 미협소화(`watcher.py:178,224`) · portfolio-version liveness trap(정적 확정 불가 — **실측 probe 필요**) · 08 Goal §3 상황표 22행→실물 27 갱신 · 01 "02/03 REST 우회 0" arch test 미잠금 · 트렌드라인 fit log-tolerance drift.

## 4. 문서 규약 (동시 확정 — `01_flow_V3/README.md` §문서 규약)

Goal.md=대표님 층(큰 틀+큼직한 디테일 소제목, 발화 원문 인용) / research.md=Claude 조사층 / plan.md=Claude 실행층(체크리스트, **작업한 그 턴에 체크 동기화 의무**). 재승인 3경우만: 큰 틀 변경·안전 경계·비가역. CODEX_DESIGN류는 참고 자료(승인 표면 아님).

## 5. 감사 방법·한계

- 4팀 병렬(각 opus·read-only) → lead 표본 재검증 13건 전부 일치 후 채택. 각 부재 판정은 2각도 이상 grep + 탐색 범위 명시.
- 한계: breadth 매핑이지 S0/S1 적대 검수가 아님(안전 sign-off는 기존 review_stack 소관). `pipeline/results/session_*` 전수는 미대조 — 세션 원장에만 증거가 있는 항목이 있다면 일부 MISSING은 "inspected scope에서 미발견"으로 읽어야 함.

[원인] 체크박스가 "작업한 턴에 동기화" 규율 없이 방치 → 문서 34% 체크 vs 실물 대부분 구현의 대규모 드리프트.
[수정 내용] 규약 확정(README) + 130건 [x] 승격·59건 잔여범위 재정의·3건 폐기 + 진짜 빵꾸 24군 확정.
[영향 범위] 01_flow_V3/{README,00~10 Goal/plan}.md — 코드 무변경.
[검증 결과] pytest 전체 exit 0(5,159 tests) · 표본 재검증 13/13 일치.
[남은 위험 요소] §3 A~E 목록이 실작업 큐. 특히 A-1(예외 삼킴)·C-13(acceptance 결함)은 각각 운영 침묵실패·승격 판정 오염으로 직결.
