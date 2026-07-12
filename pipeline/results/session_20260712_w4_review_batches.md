# session_20260712_w4_review_batches — Wave 4 마감 deep-review 배치 A/B/C (한도 중단 승계)

> 전 세션(2026-07-12 오후)이 사용량 한도로 중단된 지점을 승계해 완주. 원 검수 =
> deep-review W4(confirmed 42건, 중복 렌즈 포함) + indie-review W4.
> 커밋: `928c0a9`(배치A) · `bb4ba6c`(배치B) · `69181dd`(배치C).

## 1. 승계 시점 상태
- L-A~L-H 8커밋 완료, 워킹트리에 배치A/B 코드 수정 미커밋 잔존.
- 중단 잔여: ①kill_switch pin 3종(import 한 줄만 추가된 채 중단) ②실패 테스트 3건 triage
  ③keying probe ④전체 pytest+커밋 ⑤배치 미배정 findings 처리.

## 2. 배치A `928c0a9` — kill_switch(안전코어, 판정 함수 diff 0)
- [S1 ks-freq-disarm-races] (a) freq disarm 무락 TOCTOU → `reset_kill_if_reason(match_prefix)`
  원자화 (b) `set_kill` 덮어쓰기 → `_apply_freq_kill` 병합(all_block 강등·reason 세탁 금지).
- [S2] freq 인메모리(_TRADE_FREQ/_FREQ_LOADED) thread-local 격리 완성(L-F 는 경로만 격리).
- pin 5종(실스레드 직렬화 레이스 재현 포함). tests/test_kill_switch.py 26 passed.

## 3. 배치B `bb4ba6c` — 학습층
- [S2] keying 완성: clean_stats_by_cell·attribution = `source_engine or signal`(L-D 패턴).
  probe: 라이브 ledger 886행 → 원엔진 셀 25개 생성(ZoneScenario 단일 붕괴 해소).
- [S2] LLM exit-sanity 재질의 쿨다운(CRYPTO_AINC_DIAG_INTERVAL_SEC 재사용) — hot-loop 유계화.
- [S2 dual-blast] 학습 venue ⊥ display 필터 플래그. 미설정=paper 고정, 전체 혼합=
  `CRYPTO_LEARNING_VENUE=all` 명시 opt-in 만.
- [S3 4건] BH family insufficient 제외 · trials_ledger atomic write · engine_health 침묵
  예외→warning · entry_decisions 소비 codec 경유.
- **회귀 triage**: dual-blast 로 무태그 픽스처 학습 테스트 15건 FAIL(HEAD 대조로 회귀 확정)
  → conftest 테스트 기본 `CRYPTO_LEARNING_VENUE=all` 정렬(프로덕션 default 는 전용 pin 유지).

## 4. 배치C `69181dd` — 잔여 confirmed 봉합
- [S2 ghost-close-lifo-mispair] `pair_open_ts_max`(offset-aware datetime 비교) — ghost 지연
  회계가 신규 opener 에 LIFO 오페어링되던 것 차단. 폴백=무필터 LIFO(회계 보존). pin 3종.
- [S2 rollup-prune-lost-appends] prune 스냅샷 파싱 + replace 직전 tail-capture(≤3회 재캡처)
  — 수초 창 소실 봉합(잔여 µs 창 주석 명시). pin.
- [S3 rollup-missed-days] should_run_daily → 놓친 날 목록(retain 상한)·backfill 순회. pin 4종.
- [S3 5건] reconstructor 음수 leg 격리(nonpositive_closer_leg)+pin · executor opener
  entry_trade_style 스탬프 · shadow net 분포=win 판정 동일값(wn) · win_rate 단위 계약
  주석+오배선 warning · suppression ρ̂ 할인 분기 pin 2종.
- [S0 차원 양성 검증] WFA purge/embargo lookahead 적대 REFUTE → **방어 확인(S0=0)**:
  train=close_ts≤t_cut / OOS=open_ts>t_cut+embargo → 보유기간 겹침 대수적 불가. 회귀 잠금
  2종 추가(embargo 대역 purge·혼합 tz 순서 보존).

## 5. 검수 증거 (완료 게이트)
- 전체 pytest: 배치A/B 후 EXIT=0 · 배치C 후 EXIT=0(2회, 마지막 = trade_logger datetime
  하드닝 포함). 서브 coder 자체 full run 도 각각 EXIT=0.
- 2-lens REFUTE(배치C diff): safety-auditor + quant-reviewer — **S0/S1 = 0**. 유일 실행
  항목(S3 latent: 사전순 ts 비교의 혼합 offset 취약)은 offset-aware datetime 비교로 커밋 전
  봉합. quant 실측: +00:00 원장 44행은 전부 매칭완료(비후보)·음수 leg 실데이터 0건(과격리 없음).
- indie-review(deepseek-r1-24k, --diff): 산출 **전량 환각 rejected**(비실존 backtrader 파일
  지적 — 실코드 대조 0건 일치). 모델-독립 커버리지는 이번 diff 에서 미달성으로 정직 기록.
- 이전 세션 indie(W4 core): S0 주장 = engine_health 침묵 예외(배치B 에서 봉합)와 동일 —
  accepted-fixed. 나머지(라운딩·재억제·기준중첩) rejected(최종 집계 라운딩·READ-ONLY·의도 계층).

## 6. Defer / 잔여 위험 (S0 없음)
| 항목 | 등급 | 처리 |
|---|---|---|
| no-sl-position-skips-all-backstops | S3 | defer — position_adopter 가 통상 1사이클 내 SL 부여 + orphan 시 신규진입 차단(완화 실재). 잔여=비유니버스 심볼·candle 부족 defer 케이스 한정 |
| dual-logtrade-engines(모듈 vs 인스턴스 log_trade 2벌) | S3 | defer — 구조 통합은 별도 슬라이스(모듈판은 ghost 경로 미사용·hint 미지원 잔존) |
| timestop-partial-crash-restart-churn | S3 | defer — 창 축소됨, 완전봉인은 영속 플래그 필요 |
| pm-timestop-partial-fullcut-bypasses-llm-defer | S3 | 영향 유계화됨(배치B 쿨다운) — 주석 정정만 잔여 |
| readonly-report-writes-ledger | S3 | 종결 — seed write 는 설계(caveat 문서화)·atomic 화 완료 |
| ghost hint slack +120s 내 신규 opener 이론 창 | S3 | defer — 실측 cohort 로 slack 캘리브레이션(악화 없음: 구 LIFO 와 동일 거동) |
| prune 마지막 캡처~replace µs 창 | S3 | 수용 잔여(주석 정량 서술) |
| rollup 과거 공백 2026-06-23/24 | — | retain 밖·raw 는 gz 아카이브에만 — 백필은 별도 결정 |
| deep-review completeness 잔여 | — | L-B 26모듈 AST-identical 재검증·self_evolution 수식 본체(939줄) 미검수 — 후속 검수 슬라이스 후보 |
| WFA 방어 확인의 모델-독립 교차 | — | Claude 2-lens 만 완료(indie 환각) — 필요 시 채널④(ChatGPT-웹) 교차 |
| per-order notional cap = 전면 차단(size-down 아님) | S3 | defer — 07-12 LINK short fire 3~6회가 캡 초과로 통째 차단(07-09/10에도 3·6회, 구 런타임 기존 패턴 — 이번 업데이트 무관). 증거금예산(size-down)과 거동 비대칭 — 캡 초과 시 사이즈 축소 진입 검토 후보 |

## 7. 07-12 매매 0건 진단 (본 세션 후미 점검)
- **주 원인 = 시장**: fire 시도 자체 ~9회(어제 대비 급감). 차단 = THESIS VETO `eqs_poor`(재앵커가
  TP room 0.481%→0.107% 붕괴 — 주말 타이트 레인지, 기존 "저변동 스퀴즈" 패턴) + LINK short
  per-order risk cap(위 defer 행). 에러/Traceback 0.
- **업데이트 연관 없음**: 오전 차단(07:33~09:58)은 전일 22:59에 뜬 구 런타임(Wave 3/4 미포함)에서
  발생. 마지막 진입 07-11 23:28 이후 중단은 커밋 타임라인과 불일치. `llm_unavailable`(16:41~,
  18건)은 검수 세션들의 ollama 점유 시간대와 일치 — AINC 보조 경로만 skip, 일시적·진입 0건과 무관.
- **운영 조치**: 봇이 12:36에 L-B(12:41) 직전 중간 트리로 가동 중이던 것을 발견 → 18:44 최신
  커밋(69181dd)으로 강제 재시작(오픈 포지션 0 확인 후). 부팅 정상·잔존 paper BTC 롱 1건 SL 정리.

## 8. 유령 BTC 포지션 사건 (18:44 재시작 직후 — 커밋 0aad3ad)
- **증상**: 재시작 직후 텔레그램 "Binance 서버에 실제 보유 중인 포지션으로 확인" + BTC 롱
  203분 보유·SCALP SL 청산 알림. 대시보드엔 청산 기록 없음 → 테스트넷 실주문 의심 제기.
- **판정: 테스트넷/실서버 주문 아님(확정).** ①런타임 = paper 모드(로그 명시, binance_virtual
  미기동) ②알림 발신원 = boot_audit_hook — 감사 스크립트(crypto_ledger_audit)는 **네트워크
  호출 0, 로컬 파일 대조 전용**(broker 상태·position_state·trade_log). "Binance 서버" 문구는
  서버 조회 없이 로컬 브로커 상태를 서술하던 오해 유발 템플릿 → 정직화 커밋 0aad3ad.
- **포지션 정체 = 외부 주입 합성 orphan**: 봇 체결 아님 — 12:36 부팅 시 포지션 0, 12:36~18:44
  로그에 체결 이벤트 0, 레코드 프로필(signal=unknown·leverage=1·qty=0.015·SL 65211.7 >
  당일 시장가 63.9k = 라이브 체결 물리적 불가). 15:21경 당일 검수 세션의 probe/pytest 계열
  프로세스가 라이브 paper 원장에 주입한 것으로 추정(정확 발원 스크립트 미특정 — safe-probe
  L-0001 실패모드 재발 사례).
- **영향**: 학습 오염 없음(고아 closer=pair_id null → reconstructor 재구성에서 자동 배제,
  대시보드 미표시도 같은 이유 = 정상 거동). paper cash 4957.11→4943.00(유령 SL 손실 −$14.1,
  0.3%) — 가상 자본 왜곡 소액, 보정 여부는 대표님 판단.
- **근본 봉합(대표님 지시, 커밋 c5f94dd)**: paper 영속 write 를 런타임 마커(CRYPTO_BOT_PROCESS=1,
  bot.py/main.py 스탬프)에 결속 — 마커 부재 프로세스(probe/애드혹)는 warning + in-memory only.
  conftest 마커 autouse(테스트=tmp 격리 의도적 writer)·pin 테스트·전체 pytest EXIT=0.
  binance_virtual 로컬 저장은 게이트 제외 판정(거래소=SSOT, 부팅 reconcile 자가치유).
- **보정 완료(대표님 지시, 2026-07-12 19:07)**: 봇 정지 상태에서 ①trade_log phantom close
  (ffadfae0) 제거(887→886, 백업 .bak_phantom_20260712_190739) ②paper cash 4943.00→4957.11
  (12:36 마지막 클린 앵커, 오차 ≤$0.005) ③risk_state daily_pnl −13.07→2.4123·연속손실 1→0
  (유령 SL 반영 직전 값). 재기동 검증: restore cash=4957.11·Boot audit orphan=0·risk 복원
  daily_pnl=2.4123·가드 오발동 0(마커 정상 스탬프).
- **후속 배정(PROGRESS 마감 순서, 대표님 확정)**: W5 → 전략 알파 → 텔레그램 알림 포맷/UI 정비
  +오해문구類 오류 sweep → 대시보드 스톡봇 분리(크립토 전용).
