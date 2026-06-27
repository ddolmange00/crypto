# 세션 결과 — 전 분야 등급 감사 + 브랜치 병합 + Roadmap v4 (2026-06-10 13:34 KST)

> 주인님 지시: "폴더·파일 계층 전부 체크 → 매매 시스템 작동 흐름 파악 → 알고리즘 구현 적정성/하드코딩/논리 타당성 → 분야별 서브에이전트 → 장세별(하락/상승/횡보/전환) 대응력 → 진입·추매 타이밍 → 분야별 등급+최종 등급 → S++ 보완점 → 남은 phase/아이디어 종합해 phase 새 업데이트"

## 1. 방법

- 8개 read-only 서브에이전트 병렬 감사(병렬 캡 3~5 준수, 2웨이브):
  ①시스템 흐름·배선 ②레짐 대응 ③진입·추매 타이밍 ④리스크·사이징·청산 ⑤하드코딩 스캔(Explore) ⑥학습·자가발전·LLM ⑦데이터·지표 정확성 ⑧백로그·Phase 인벤토리
- 리드 직접 검증: git worktree/branch/log 대조, 병합, 회귀, 봇 재시작.
- Codex 교차검증: 쿼터 소진(복구 6/11)으로 본 세션 미수행 — read-only 감사라 codex_required 비해당. 단 R1 착수 시 codex_required 항목은 `/codex-safety`·`/codex-quant` 필수.

## 2. 최상위 발견 (이 세션의 핵심)

**"기록=완료 / main=부재" S1 클러스터의 정체 = 미병합 브랜치.**
2026-06-08~06-10 작업분 42커밋이 전부 `feat/decision-feedback-working-memory` 에 있었고 main(68feb61)에 미병합.
가동 중이던 봇(PID 94430)도 main 코드로 구동 중 → 해당 수정 전부 라이브 미반영(.env 우회만 적용 상태).

해당 클러스터(병합으로 해소):
- `74206ac` risk_engine KST 거래일 경계 lazy 롤오버(자정 무체결 데드락) + `tests/test_risk_rollover_gap.py`
- `5a0348f` LLM SL wrong-side 가드 + throttle (action_executor)
- `787cb7c` 선행진입 게이트 observe: `over_extension_gate.py`·`reversal_entry_gate.py`·`support_resistance_gate.py`·macro + dip-buy
- `3d0709c` compact 프롬프트 PARAMS BY ACTION 키계약 복원(missing_new_sl 근본수정)
- `beec531` mistake_ledger 학습 위생(가짜win/추정청산 오염 차단)
- 기타: 뉴스 통합(news_feed/news_force_refresh, AB-0025), WS gate observe 테스트, calibration grace 120→2s, 일일회고 M2~M5 스크립트군, confidence_calibration 수정 등

## 3. 조치 (R0)

| 단계 | 결과 |
|---|---|
| untracked 충돌 8파일 | 브랜치 버전과 byte-identical 확인 후 제거(내용 보존) |
| ff-merge | `git merge --ff-only` 68feb61→**d36fd58** (130파일, +14,067/−1,140) |
| 회귀 | `python3 -m pytest tests/ -q` **exit 0 ×2회, 4417 tests collected 전체 PASS** |
| 봇 재시작 | 13:38 KST screen `cryptobot` 재기동, paper 모드·price authority mainnet_public·gemini 키회전 정상·orchestrator async worker 기동 로그 확인 |
| 롤백 | `git reset --hard 68feb61` + 봇 재시작 (병합은 ff라 단일 포인터 이동) |

## 4. 분야별 등급 (병합 후 기준 — 상세 근거는 PHASE_STATUS §Roadmap v4)

리스크 게이트 **S** / 청산 체계 **S** / 데이터·지표 **A** / 시스템 흐름·배선 **A** / 추매·분할 **A** / 사이징 **A** / LLM 동적관리 **B+** / 진입 타이밍 **B+** / 코드 위생 **B+** / 레짐 대응 **B** / 학습·자가발전 **B** → **종합 A−**

핵심 진단: **방어(파산 방지)는 S급으로 완성, 공격(정밀하게 버는 능력)이 observe 적체.**
- 진입 타이밍: SEQ 4축 중 3축(age/drift/momentum)이 호출부 미배선(fire_ts/rvol/rsi 미전달)으로 퇴화 — "끝자락 추격 차단"이 실동작 0. QUEUE_PULLBACK 은 실큐가 아님(즉시 차단 or 즉시 절반 진입). 전 진입 taker MARKET(maker 인프라 완성·휴면).
- 추매: pyramiding 은 가동(수익 중만, 물타기 구조 차단, SL 동반 상향 — 타당). ladder 분할진입은 빌드 완료·실발주 휴면(3플래그 중 2 OFF).
- 레짐: 감지 4종 인프라+방향차단은 ON이나 횡보(regime_engine_gate)·전환(vov freeze·trend_reversal) 대응 핵심이 전부 observe. 이중 regime 피드(엔진=macro 5분 vs grade=daily bias 24h) 비정합. 전환 방어체인 사장(btc_fast_sl 의 `position.regime_changed` 생산자 부재, reverse_exit score≥70 의 long-bias 비대칭 의심).
- 학습: 입력 위생은 S급(net-R SSOT·fill가드·venue 분리·과적합 스택)이나 폐회로가 사실상 Kelly 1개(weapon LEARNED=0·engine_params 파일 부재·attribution 링크 3.6%·daily review 휴면).

## 5. 잔존 결함 등록 (병합 후에도 유효)

S2: 이중 regime 피드 비정합 / SEQ 3축 미배선 / funding 비용 net-R 미반영 / risk-cap↔combined_mult 비정합(silent 거부 가능) / taker_flow forming-bar 혼용(F-1, SpotPerpCVD z-baseline 오염 누적 중) / DST 세션 고정 오프셋(F-2) / weekly_review 입력 비정화(전기간·전 venue) / attribution fuzzy 매칭(EXACT 미사용) / SC_N_SAMPLES=1
S3: suppression.py 완전 미배선(.env ON은 오신) / signal_cooldown 미배선 / volatility.py·regime.py 임계 env 미분리 / kelly.py·trade_logger 모듈/클래스 이중구현 / doc-default 드리프트 다수 / Fear&Greed stale 무기한
미발번 S1(브랜치 외): IMP-340/341(보호주문 write-back orphan STOP·no-retreat) / position desync orphan 주입경로

## 6. Roadmap v4 (PHASE_STATUS 에 SSOT 기록)

R0 정합 복구(본 세션 ①~③ 완료, ④orphan env-key 린트 ⑤표기 정정 잔여) → R1 잔존 S1/S2 청산(Codex 복구 6/11 후 codex_required 진행) → R2 표본 게이트 해제(enforce 직렬: D3 rvol_tod→IMP-357→359→AB-0020→regime_engine_gate→vov→D8→선행진입 게이트) → R3 진입 타이밍 정밀화(SEQ 부활·실큐·maker·ladder) → R4 레짐 정교화(단일 스냅샷 계약·히스테리시스·전환 방어체인·숏 edge cohort) → R5 학습 폐회로 확장(weapon step4·engine_params·LLM 액션 채점 게이트·funding net-R·conviction 재측정) → R6 S++ 검증·승격(golden parity·Bayesian/Bandit shadow·promotion causal evidence·5-L/5-G/5-W).

**R7 최종 마무리(2026-06-10 주인님 지시 추가)**: R0~R6(매매 핵심경로) 밖 잔여 + R 진행 중 신규 발번 아이디어의 종착 트랙. 5범주(위생/리팩터·aibrain 메타·제품기능·owner-gated·아이디어 풀). 핵심경로 비차단·병렬 소화. 운영규칙: 즉시 처리 안 하는 신규 항목은 R7 로 적재 → R-트랙만 보면 잔여 100% 추적(흘리는 항목 0). 상세 = PHASE_STATUS §Roadmap v4 R7 행.

## 6.5 R0 완료 (2026-06-11, 커밋 05d8372)

R0 5단계 전부 완료:
- ① ff-병합(d36fd58) ② 회귀 4417 PASS ③ 봇 재기동(paper·mainnet_public)
- **④ orphan env-key lint** — `scripts/safety_invariant_check.py` 에 `orphan_env_key` 규칙 신설. `.env` CRYPTO_* 키를 전 repo 419파일(tests/project_brain/pipeline 제외, **utils/viz 포함**) literal+f-string dynamic-prefix 소비와 교차검사 → 소비자 0인 키 warning 표면화. missing .env=skip(CI 안전). 신규 4테스트. **FP 교훈**: 초기 스캔이 `utils/` 누락 → `CRYPTO_LLM_ENTRY_PC_ENABLED`(실소비 in utils/llm_async_check.py)를 가짜 orphan 판정. 전 repo 스캔으로 교정 — 불완전 스캔 기준 삭제 안 한 게 실토글 보존. stale orphan 3키(MAJOR_ALT_RS·LLM_REVIEW_MODEL/_ENABLED, 셋 다 no-op) .env 정리. PreToolUse hook 라이브 작동 확인(편집 시 자동 경고).
- **⑤ 표기 정정** — PHASE_STATUS Runtime baseline 행: 현재 가동 venue=paper(IMP-353) 명시.

→ Roadmap v4 R0 트랙 완료. 다음 = R1(Codex 복구 6/11 후 codex_required 진행) 또는 R2 enforce 직렬.

## 7. 다음 세션 권장

1. R0-④ orphan env-key 린트(safety_invariant_check 편입) — 이번 사고("기록=완료/트리=부재") 구조 재발 차단.
2. 6/11 Codex 복구 시: 병합분 중 learning_loop·risk 인접(beec531·74206ac·5a0348f) confirmatory 1회 + R1 착수.
3. R2 모니터: `python3 scripts/analyze_mfe_path.py --venue paper` 주기 확인(enforce_ready).
4. origin push 는 주인님 통보 후(본 세션은 로컬 커밋까지).
