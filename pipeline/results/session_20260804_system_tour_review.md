# 시스템 투어 독립검수 캠페인 (2026-08-04) — codex·grok 도메인별 전수 검수·즉시 수정

> 대표님 지시: "그록과 코덱스에 시스템을 하나하나 소개하면서 코드 다 뜯어 검수받고, 타당하면
> 바로바로 수정·구현. 어정쩡하고 배선 안 된 것 남아있더라 — 꼼꼼하게 독립검수 받으며 발전."
> 방식: 도메인별 자기완결 브리프 작성 → codex(gpt-5.6, read-only)·grok 2채널 병렬 → finding
> 전건 실코드 대조 3분류(accepted/rejected/uncertain) → 채택 즉시 수정+테스트+커밋.

## 레인 현황

| 레인 | 상태 | 커밋 |
|---|---|---|
| T0 코덱스 감사 HEAD 재대조 | ✅ 표 수신·P1 처리(아래) | 0acdef4a·6d225108 |
| T1 데이터 수집·활용 (grok) | ✅ 4건 채택 수정 | 7586f938 |
| T2 UI·관제·브리핑 (codex+grok) | ✅ 15+건 채택 수정 | 436b1f5b |
| T3 신호·시나리오 (codex+grok) | ✅ 2배치 채택 수정 | 1258fe1c·a5c15da7 |
| T4 주문·리스크·관리 (codex+grok) | ✅ 채택 수정 | 60e92add |
| T5 학습·백테스팅·flow 정합 (grok 완주+codex 재실행 완주) | ✅ 2배치 채택 수정 | c3103a1f·49fd6d4d |

## T0 — 08-01 감사 원장 HEAD 재대조 (codex 전 행 재판정 수신)

**codex "즉시가치 top5" 처리:**

1. **05-4/07-4 밴드 밖 체결 방지** — ✅ **완료(0acdef4a)**. 집행 시점 존 재확인:
   `EntryExecutionOutcome.BAND_DRIFTED`(비소비 보류→다음 틱 재시도). **술어 = far-touch(ask)가
   아니라 북 mid**(트리거의 mark-inside-band 미러) — far-touch 였다면 상단 접촉+스프레드 교차를
   전부 굶겼다(replay 실측으로 확인: 스크립트 데이터셋 0체결). 폭주 경제성은 하류 fill
   risk-drift 상한(1.8x)이 계속 캡. 검증: 유닛 3케이스+통합 픽스처(mid=밴드 상단 접촉이 mid
   술어의 라이브 증명)+replay 종단(보류→존 복귀 체결) — 전 트리 green.
2. **04-6/app-1 frame_id 시나리오 증식** — ⬜ **설계 슬라이스로 이월**. scenario_id 는 blueprint
   input digest(프레임 가변 입력 포함)+정책 스칼라의 해시 — 단순 키 교체가 아니라 "geometry 가
   이동한 같은 셋업" 갱신 의미론(supersede-or-keep)이 필요. 진입 idempotency·leg lifecycle 과
   결합된 review_priority 급.
3. **02-5 level_id 가격 포함** — ❌ **실측 기각(재분류)**. observation_snapshots 3일 20,880행
   실측: 스캔 간 매칭 레벨의 **96.7%가 제로 드리프트**(원시 id 이미 안정), 비제로 드리프트
   분포(p50 0.056%·p90 0.56%)와 이웃 레벨 간격 분포(p1 0.077%)가 **겹침** — 어떤 고정 그리드도
   "이동한 같은 레벨"과 "다른 레벨"을 못 가른다. 양자화 = churn 3.3%→~1.8% 개선 대가로 ~1%
   교차 오염(다른 구조가 같은 id → 학습 이력 오염). 학습(02-3/09-5)은 id 조인이 아니라 **채점
   시점 좌표-허용오차 매칭**으로 설계한다(해당 슬라이스 설계 노트).
4. **07-1/07-2 maker 경로 미배선** — ⬜ 이월(집행 경제성 설계 슬라이스 — `simulate_passive_fill`
   완성·호출 0 사실 확인).
5. **06-6 1차40/2차60 R 예약 미배선** — ⬜ **RS 슬롯 캠페인 슬라이스로 이월(사유 명시)**.
   실코드 확인: ADD 레인 `allocation_frac=1.0` + 공유 R 예산 차감(`risk/management.py:367`·
   `risk/sizing.py:221-250`) — codex 주장 정확. 단 `AllocationPlan.add_reserve_frac` 모델은
   실존하고, ADD 예산식 구조상 **LEG1 선언을 0.40 으로 내리면 60% 가 자연히 남는다** — 즉 진짜
   배선 지점은 무기들의 LEG1=1.0 선언(10/16 무기). 이를 슬롯 차터·신호 흡수 규칙 없이 일괄
   시행하면 ADD 없는 스캘핑 무기 전체 사이즈 −60% = 수익 북극성 역행. SYSTEM_AUDIT §5 자체가
   RS 파라미터를 "측정으로 정한다"(새 컴퓨터 백테스트 대기)로 묶어둠 — 40/60 은 그 캠페인의
   1슬라이스로 시행해야 반쪽이 안 된다.

**추가 처리:**
- **04-7 RF3 신선도 자기기아** — ✅ **완료(6d225108)**. HEAD 재실측 41.9% 자기기아
  (`required_field_event_stale:taker` 52,948/126,306). 라이브 프로브: /futures/data 5m 버킷
  시리즈는 버킷 경계 스탬프 — LSR 최신점 age [296,596]s 순환(구 600s 한도 = 마진 4초), **taker 는
  한 버킷 추가 지연 발행**(같은 순간 596s vs 296s). 한도를 발행주기 기반으로 재설정: LSR 파생
  660s(300×2+60) · taker 960s(300×3+60) · RF6 LSR 600→660. producer 는 항상 최신 행만 집으므로
  한도는 진짜 outage 에서만 기각.
- **P00-5 셧다운 writer quiescence** — ⬜ 이월(uncertain·설계 필요). 유기(wait=False)는 아키텍처가
  "크래시와 동일 경로"로 설계(WAL+boot reconcile 치유)한 상태고, 무조건 wait=True 는 2026-07-25
  SIGTERM hang 계보 재도입 위험. bounded quiescence 는 executor 재설계 필요.
- **08-2/10-1 reverse 1,785줄** — ⬜ 대표님 기각 결정과 "조립까지 실존" 상태가 충돌(codex 재분류:
  implemented-not-observed). 제거는 entry_execution·bootstrap 결합 2파일 동반 수술 — 별도 정리
  슬라이스(P3).

## T1 — 데이터 수집·활용 (grok, S0 없음) → 커밋 7586f938

**accepted(수정 완료):**
1. 데스크 zero-fill 3곳(펀딩 `or 0.0`·FNG `or 0`=극단공포·LSR 괴리 `else 0.0`) → fail-loud
   (KeyError/ValueError 가 `_cached_or_failure` 실패 사유로 표면화). 0.0≠미상 계약 복원.
2. `trend_facts`(DC-4 EMA 스택+빗각) **완전 고아**(매 스캔 계산·소비 0·영속 0 — codex 01-6 교차
   확인) → observation_snapshots `trend_json` additive 컬럼+마이그레이션+scan 미러 요약
   (`_summarize_trend`). durable 표본 축 부여(전략 소비는 로스터 국면).
3. ATR 이중 정의(VOL_SHOCK=SMA vs 나머지=Wilder, 동일 라벨) → S1→S2 재분류(원시값 미수출·overlay
   boolean 만 나감). 수식 변경은 census 근거 없는 파라미터 변경(0-A 위반)이라 기각하고
   `_sma_atr_pct_series` 개명+문서 잠금(수식·임계 동시 이동 계약).
4. 데스크 GK/midrank 복제 → midrank 본체를 봇 SSOT 위임(빈 입력=None 엄격 계약은 데스크 유지),
   GK 는 입력 타입이 달라(CandleBar vs raw dict) 래퍼 유지+교차 참조 잠금.

**rejected:** ccxt/ta-lib/NautilusTrader 도입(정책 충돌·이중화 악화 — grok 스스로 비권장 명시) ·
"indicators EMA 스택 문서 거짓" sub-claim(문서는 주기 선정 근거 서술이라 정확).

**이월(재료):** index_price 봇 경로 무소비(S2) · openInterestHist warm-start(조언 — flow store
cold-start 개선) · LIQUIDITY_DROUGHT 등 스켈레톤 오버레이 latent blackout(S2 — 구현 시 무기
blocked 목록 정리 동반) · direction_feed wall-clock/axis_id(S2 — 스키마 마이그레이션 동반) ·
capture 비계약 필드 실패의 관찰 평면 침묵(S2) · GAPPED 품질 축 사문화(S3).

## T2 — UI·관제·브리핑 (codex+grok, S0 없음) → 커밋 436b1f5b

**accepted-안전 계열(codex S1 3건):** teardown 포지션 미확인(None)→0건 취급으로 봇 종료(fail-closed
위반) → 미확인이면 봇 보존+사유 · UI 레일 kill null→'해제' 오표시 → '미확인' · ctl 종합판정 kill
미확인→'✅ 정상 가동' → ⚠️ 미확인 명시.

**accepted-거울·표면화(15+건):** 차트 마커 `'enter'`/`entry` 오타(진입 167건 전부 ▼ — grok 실DB
대조) · `_cached` 예외 삼킴 클래스(양 데스크 사유 보존+락, available:false 래퍼 reason 전파,
markets section_failures, AI 카드 blank_reason 승격) · UI 빈 화면 정직화(perf/방향패널 사유 표기,
관찰 폴링 STALE 배지, replay 진행 폴링 실패 문구) · bot_news V2 `reader.state()` 경유 제거→V3
직독 · direction_ai regime 영구 None 봉합 · 시나리오 `status_raw` 병기(TTL 재해석 정직화) ·
AXVIZ OI 4상한 등록+상태축 빈 미터 제거 · side 결측→'미상' · 합성 PnL 출처 상시 표기 · 관리 저널
손상 행 건수 표면화 · `hold` 번역 · bundle overrides capability handshake(생성 성공→replay 필사
거절이던 모순을 생성 시점 정직 거절로)+저장 원자화+POST 예외 안전망 · drafts engine stale 카피.

**rejected:** `v2_perf_history.json` 참조 = "죽은 V2" (대표님 보존 지시된 성과곡선 역사 소스 —
CLAUDE.md V2 purge 보존 목록 명시) · 데스크 방향축 자체 계산 = 거울 위반 (참고 표면으로 설계·
"봇 판정 아님" 라벨 실존 — 단 codex 의 provenance 3분류(bot_store/display_derived/external) 조언은
장래 개편 재료로 유효).

**이월:** 7s 폴링 전수 집계 비용(fast-path/SSE 설계 조언) · 프로세스 probe 실패→durable 흔적
5분 heuristic 의 bot_alive 표시(개선은 --ensure 결합 재설계 동반) · replay/bundle.py validator 의
관대 강제변환(누락 playbook 기본값·타입 coerce — replay 소관이라 T5 에서 처리) · 빈 '오늘 성적'
카드 소거(S3).

## T3 — 신호·시나리오 (codex S0 1·S1 2·S2 8·S3 2 / grok S1 2·S2 6) → 커밋 1258fe1c·a5c15da7

**accepted-치명(수정 완료):**
1. **S0(codex, 실코드 재검증 확정)**: `watch_tick` 이 `latest()`(워터마크 상한 없음)를 결정 시계
   확보 **전에** 읽어, coherent_watermark 가 결정 시계보다 미래인 프레임(시계 스큐·replay 주입)이
   트리거 evidence 로 소비 가능 → 시계 먼저 + `watermark <= now` 필터(current() (a)절만 — 90s age
   절은 watch 자체 staleness 소유) + loud 드롭 로그 + 경계 포함 잠금 테스트. (행 19에서 ADD GK 축
   `latest()`→`current(as_of)` 로 수술한 것과 같은 클래스의 마지막 잔여.)
2. **S1 identity(codex)**: scenario_id 가 앵커 ID 만 해시(좌표 미포함) — 같은 mid·다른 폭(VPVR
   재비닝)에서 다른 SL/진입이 같은 id 충돌 → INSERT OR IGNORE 가 새 기하를 조용히 폐기, intent 는
   낡은 좌표를 집행 → `bound_geometry`(전 레그·무효화·전 타깃·allocation) digest 편입 + 잠금 테스트.
3. **S1 ADD 관문(codex)**: 중앙 기하검증이 LEG1/LEG2 만 검사 — 무효화선 침범 ADD 밴드 통과 → 전
   레그 fail-closed + 양방향 잠금 테스트.

**accepted-S2(수정 완료):** A6 bounce-volume 판단창의 breakdown 봉 오염(레거시 호출 시점 이식
결함 — `[:-1]` 제외) · B_breakout reliability 0.72 하드코드 → manifest 다이얼 승격(값 불변) ·
`cost_edge_pending` 허수 eligibility 전수 제거(16파일+공용 2곳 — 구조문서 자인 paper tiger) ·
L4 RSI 로컬 사본 → 공유 organ 이관(byte-parity 자인)+수식 레퍼런스 잠금, 볼린저는 엣지 계약이
달라 의도적 로컬 유지 문서 잠금.

**시도 후 철회(정직 기록):** F13(confluence 0점 증거 = 그룹 충족) — score>0 요구로 닫으려 했으나
B/S 픽스처가 기하와 공설계돼 연쇄 실패, 신호 승인 문턱 변경은 라이브 reliability 분포 실측 없이
강행 불가로 판정(RL-선행 재분류). 코드도 "열어 둔 미해결 계약"으로 명시된 설계 질문.

**이월(설계 슬라이스):** `mark_inside_*` chase 트리거 잔존 무기군(BM2/BM3/RF*/L1 — A5 실측 주석
계보의 무기 거동 대수술, 백테스트 국면 재료. grok 조언: fade 는 `limit_resting` 의미 분리) ·
OpportunityArbiter 미배선(테스트 전용 — 04-6 dedup/supersede 와 같은 슬라이스에서 배선 or 제거
판정) · anchor presence-only 검사(typed AnchorRef 설계) · usable() HEALTHY vs materializer PARTIAL
완화 도달불가(latent) · TP2+ 방향/순서 미검사(latent — 현 무기 단일 TP) · manifest 부팅 검증의
required-evidence coverage / detector 반환 identity 미검(latent) · RF3/BM2 geometry_refs 타깃 누락(S3).

## T4 — 주문·리스크·관리 (codex S0 0·S1 3·S2 1·S3 2 / grok S0 0·S1 2·S2 4) → 커밋 60e92add

**could_not_break 합치(둘 다):** 실주문·서명 capability 0 · kill 방향성(진입 차단·청산 불차단·
PROTECT/REDUCE carve-out) · SL no-retreat funnel · hazard 축소 전용(0.0625 최악) · min-combine
이중차감 미발견 · LONG/SHORT 거울 대칭 · 멱등(claim CAS·digest replay).

**accepted(수정 완료):**
1. **체결북 밴드 펜스(codex S1)**: 오늘 신설한 BAND_DRIFTED 의 사각 — 결정북 전용+fresh 전용이라
   crash-resume 과 집행 depth 이탈을 못 막았다(드리프트 1.3<1.8 통과 재현). 집행북 mid 펜스를
   형제 재검 체인에 편입(terminal abandon `entry_band_departed_at_fill`)+잠금 테스트.
2. **_arm_add_protection 상태기계(grok S1·codex S3 합치)**: outbox 행=armed 로 치던 유일 레인 —
   PREPARED 영구 방치 → _arm_one_stop 과 동일 분기로 통일.
3. leverage +inf 유한성 불변식 · ZERO_FILL 독스트링 드리프트 정정 · ApprovalContext.kill_entries
   advisory-only 봉인 · risk_cash(마크 기준) vs existing_leg_risk_cash(엔트리 기준) 이중 정의 잠금.

**이월(최우선 설계 슬라이스 — 다음 캠페인 후보 1순위):**
- **stale REDUCE 이중청산**(codex S1): 첫 50% REDUCE claim 후 crash → freshness 만료 → 새 50%
  REDUCE + 낡은 effect resume = 전량 청산. **리포 테스트가 결함을 직접 재현·문서화**
  (test_manage_pending_restart.py:540) — recovery sweep(resume·terminalize·abandon 확정) 설계 필요.
- **STOP re-arm gap 소거**(codex S1): re-arm 이 새 STOP 을 now 부터 활성화+기존 취소 → 과거 gap
  봉의 관통이 다음 exit replay 에서 소거 가능. exit 레인 gap guard 자체가 backlog 명시 —
  protective watermark CAS 설계 필요.
- ADD one-per-frame latch 인메모리(재시작 소실 — durable CAS) · fill↔protect 단일 트랜잭션화 ·
  hazard 축 침묵(fail-soft) 텔레메트리 · 1.8x drift 상한은 문서화된 정책으로 유지(백필 근거).

## T5 — 학습·백테스팅·flow 정합 (grok S1 3·S2 5·S3 3 / codex S1 12+·S2 4·S3 2) → 커밋 c3103a1f·49fd6d4d

**accepted(수정 완료):**
1. **net-R 이중 산식(양 채널 S1 합치)**: report/driver 가 per-fill net_r 합산 — 리스크 슬라이스
   분모라 균등 2-leg 청산에서 정확히 2배 부풀림(산술 재현) → 포지션 단위
   `sum(exit net_pnl)/sum(exit initial_risk_cash)` 로 학습 SSOT 와 단일화 + 회귀 테스트(0.1≠0.2).
2. **코호트 위생(양 채널 S1)**: 성적표가 kill 등 SYSTEM-CLOSE 를 혼입 + driver/report 가 서로 다른
   코호트를 한 batch 행에 병합 → `calibration.SYSTEM_CLOSE_REASONS` 공개 승격·양쪽 공유, 부분청산
   미완 포지션도 R 표본 제외, `system_close_excluded` 표면화(전건 목록은 무손실 유지).
3. **번들 타입 게이트(codex S1 #9)**: `float(True)==1.0`·`float("1.5")` 강제변환 봉합(존재 키만 —
   생략은 PlaybookStep action별 배타 검증이 소유하는 정당한 sentinel. 전부 필수화는 기존 포맷
   과차단으로 시도 후 철회).
4. **holdout 봉인(codex S1 #14)**: final holdout 열람 후 trial 추가 가능하던 구멍 → 캠페인 봉인.
5. **run identity(codex S1 #13)**: `mark_price_interval` 이 결과를 바꾸는데 run_id 에 없던 재현성
   구멍 → digest 편입.
6. **dispositions_at PIT 오용 잠금(codex S1 #5)**: event-time 재구성 전용임을 계약 문서로 명시
   (결정 입력·backtest join 금지 — knowledge-time reader 는 run 압축이 per-obs 가용시각을 버려
   별도 설계 필요). 쿼리 반쪽 수정은 불완전이라 하지 않음.
7. PHASE.md 실행 커서 stale(codex #15) 정정 · incomplete economics 경고문 일치화(S3).

**이월(replay/학습 캠페인 설계 슬라이스 — 사유 명시):**
- **동적 관리 방향 충돌(codex #8/#11)**: Goal "매뉴얼만" 확정 vs 런타임 dynamic-lattice 먼저 +
  playbook 은 가산 오버레이 + 누락 playbook 번들이 사실상 동적 관리로 실행. 설계 결정(대표님
  확정 방향의 이행 순서) — 번들 스키마 강화와 함께 replay 캠페인 소관.
- **replay kill/학습 레인 미러(#10)**: scan/watch/entry/exit/manage 만 구동 — daily_loss kill 이
  백테스트에 미적용(낙관 편향). 드라이버 레인 확장 슬라이스.
- **fill-quality 스키마(#7·grok S1-2 동근)**: entry_stale/external_close 등 typed flag 부재 —
  Goal 09 잔여 [~] 로 문서화된 상태. 조언 3(공통 producer→consumer 계약)와 함께.
- 학습 원장 revision 체인화(#6 — calibration DELETE+INSERT·scan UPDATE) · 셀 졸업 proof runner
  (06-1/09-1) · PIT 읽기 API 통합 · roster 프로덕션 게이트(#16 — 로스터 확정 후 배선) ·
  ledger correction fork 허용(#S2) · cooloff seam 의 fidelity 미기록(#S2) · 11_replay Goal/plan
  체크박스 동기화(S3 — under-claim, 문서 패스).

## 캠페인 종결 요약

- **S0 총 1건**(T3 watch lookahead) — 당일 봉합·잠금. 실거래 누수·kill 우회·서명 계열은 5개 도메인
  ×2채널 전부 could_not_break 합치.
- 채택 수정 커밋 11개: 0acdef4a · 6d225108 · 7586f938 · 436b1f5b · 1258fe1c · a5c15da7 · 60e92add ·
  c3103a1f · 49fd6d4d (+문서 a734ff28 등). 매 배치 전 트리 pytest green 인용 후 커밋.
- 시도 후 철회 2건(정직 기록): F13 confluence 0점 게이트(실측 선행 필요) · 번들 step 전부 필수화
  (포맷 과차단).
- 실측 기각 2건: 02-5 레벨 id 양자화(3일 20,880행) · v2_perf_history 참조(보존 지시 소스).

## 후속 슬라이스 (2026-08-05)

- **데스크 방향 타일 말줄임 제거**(`5a143222`) — 대표님 지시. 값줄·판독문·라벨 전문 표시(타일
  세로 성장), 라이브 앱 실렌더 QA로 '…' 0 확인. KPI 스트립·달력 칩은 별도 표면이라 유지.
- **M10 stale-exit recovery sweep**(`f2e3d7e3`) — 투어 이월 1순위 봉합. 원장 프리미티브
  `abandon_stale_management_exit`(REDUCE 한정·미체결만·lease 펜스 CAS) + manage 레인이 stale
  orphan 을 봉인 후 no-pending 사실 반환(fail-open 은 fail-soft 잔여로 강등). 원장 2 + E2E 1
  잠금 테스트, 결함 문서 3곳 현행화.
  **grok 모델-독립 REFUTE 판정(실측 probe 동반): S0 0 · "의도된 이중청산 봉합 성립" · 정당 청산
  봉인/같은 틱 교차/PROTECT·경제 실재 봉인/IMMEDIATE 직렬화 = 전부 could_not_break.** 잔여 3건
  전부 채택 보완(`76790850`): ①DENIED 를 원장 fill 불변식으로 승격(record_execution 이 봉인
  REDUCE 의 FILLED/PARTIAL 직접 거부 — 종전엔 앱 게이트만) ②close_position(전량/kill flatten)
  봉인 면제(중복 flatten 무해 → dup 이득 0, 동결 프레임 kill 지연만 유발하던 것) ③CAS rowcount
  검증+age-blind 계약 문서 잠금. 시계 스큐 봉인(S3)은 sweep 매 틱 재시도+프레임 전진 회복으로
  수용(기록).

- **STOP re-arm gap guard**(`ee51cc3a`) — 투어 이월 2순위 봉합. supersede 가 미소진 gap 봉의
  구-STOP 관통 판정자를 소거하던 잔여(exit 레인 헤더의 문서화된 backlog): `_rearm` 서두에서
  exit-eval 워터마크(cadence 자기서술) lag > 2×step 이면 DEFER — 구 STOP 유지(보호 지속),
  hole 소진 후 자동 진행. 술어 4분기+통합 잠금 테스트. §3-K 동종 잔여 명시: partial-exit 경로의
  supersede 도 같은 클래스나 '부분 체결 후 잔여 재무장' 순서와 얽혀 별도 판정 필요(이월).
- **replay kill 레인 미러**(`7ff2dff6`) — 투어 이월 3순위 봉합. 드라이버가 kill 틱을 생략해
  daily_loss 가 백테스트에서 절대 트립 안 하던 낙관 편향 제거: manage 뒤 kill 레인(라이브 워커
  순서 동일). 운영 축 오발 구조적 부재(마크=같은 경계·notifier inert·콜드 창=scan 선행) —
  스크립트 런 전 통과가 무오발 행동 증거 + 조립 소스 잠금. 트립 측 E2E 는 실데이터 백테스트
  국면에서 자연 검증.
  **두 커밋 grok REFUTE 판정: S0 0 · 방향 성립** (steady-state 오탐·replay 구조 오발·KST 해제
  전부 could_not_break). 잔여 전부 채택 확장(`eafa6600`): ①같은 supersede 클래스 전수 —
  boot(_boot_arm_stop)·partial 잔여 재무장에도 가드(outage 재기동이 gap 실재 국면) ②rowless
  맹점(성공 평가 0의 장기 포지션) → 레그 활성 시각 바운드 ③판정자-실재 정밀화(살아있는 구
  STOP 있을 때만 DEFER — 고아 즉시 무장으로 grok S2 DEBT-고착 완화) ④문서 정직화(exit 헤더
  backlog 현행화·run_id 코드-digest 제외 명시). exit 레인 없는 테스트 하네스 3곳에 신선
  워터마크 전제 명시.

  **운영 이슈(2026-08-05 밤, 세션 중 실측)**: Data 볼륨 100%(여유 130MiB)로 Bash 일시 전면
  불능 — 제 세션 산출물(pytest 임시 969MB·playwright 캐시) 삭제로 3.9GiB 회복. 대형 소비처
  실측: `data/replay/datasets` **22GB**(백테스트 아카이브 — 대표님 자산, 미삭제 보존) ·
  `data/replay/runs` 707MB(재생성 가능 런 스토어). 근본 처분(외장 이전·데이터셋 정리 기준)은
  대표님 결정 필요 — 여유 4GB 미만은 가동 중 봇·데스크의 sqlite 쓰기에 위험.

## 후속 슬라이스 2차 (2026-08-05 심야 — 대표님 "새 컴퓨터 전 코드 완결·codex 와 같이")

- **자동 reverse 계열 전면 철거**(`22045260`) — 기각 결정(SYSTEM_AUDIT §12-A) 이행. 1,785줄+
  결합 전수(entry P2-M6 게이트·manage 생산 9메서드·bootstrap·고아 infra API 3종)·전용 테스트
  3파일 제거, 잔여 참조 0 실측. 부수 실사고 1건(블록 삭제가 인접 @staticmethod 삼킴) 즉시 복구.
- **04-6 setup dedup Phase 1**(`ea733d29`) — **codex 분업**: codex 설계조사(실측 12,132행 증식·
  전이 규칙·B 권고) → lead 구현(원자 supersede·typed 결과·geometry_digest·컬럼 승격+12k 백필)
  → codex 적대 검수(진행 중 — 회신 후 3분류·보완). 진행 시나리오 보존·pristine 만 정리라 손실
  가능 삭제 0. scan stored 계측 재정의.
- **dedup 구현 2채널 검수 완주**: codex REFUTE(S0=0·S1×1·S2×4·S3×1 전부 채택·봉합
  `3ac56cb5` — READY intent 보호·progressed 우선·지문 실행의미 편입·손상row sentinel·
  per-row read 격리·SignalFlow 단위변경 문서lock) → grok 모델-독립 REFUTE(S0=0·S1×1·
  S2×2 채택·봉합 `69965f58` — 프레임 파생 exit_policy.style 지문 제거[SUPERSEDE 폭주
  차단]·user_version 재해시 마이그레이션·poison intent 격리). grok S3(관측 노이즈·광범위
  ValueError)는 문서화 수용.
- **Phase 2 아비터 배선 완료**(`47c3edbc`): watch 2단계(pure-eval→INTENT 유보→게이트
  중재→선택분만 CAS+READY) + `app/opportunity_gate.py` ArbiterOpportunityGate — entry
  레인과 동일 생산자(feasibility·calibration edge·project_heat·06 build_risk_budgeted_
  candidate 첫 프로덕션 소비)로 후보 조립, fail-closed 3층. "구현+테스트 완비·호출 0"
  이던 scenario/arbiter 실배선. 게이트=필수 인자(조용한 무중재 경로 없음), replay 는
  build_runtime 상속. e2e 스모크를 프로덕션 게이트로 구동 green.
- **Phase 2 2채널 검수 완주**: codex REFUTE(S0×1 PIT 시계 세탁·S1×2 교차틱 이중발행/
  allocation 기아·S2×2) 전량 채택·봉합 `92e8107c`(as_of=max(now,received_at)+배치 결정
  시계·ready_intent_reader 점유 유보·allocation_frac 06 소유 편입·scaled_limits 공개
  port) → grok 모델-독립 재검수 **S0=0·S1=0(봉합 4축 반증 실패)**, S2×4 보완 입력 처리
  `6827ff18`(outstanding READY heat 보수 차감·다 leg 합산 청구 + BAND_DRIFTED 점유/
  per-leg 커밋 계약 문서 lock). S0 미해소 잔존 없음.
- **iCloud 백업 이전**(대표님 승인 실행): 원장 스냅샷 67MB + 데이터셋 22GB 전량 업로드·로컬
  해제 진행(22,087→60 파일 잔여) — 여유 3.8→13GiB 회복.

## 후속 슬라이스 3차 (2026-08-05 낮 — "다음 진행" 셀 졸업 루프 완결)

- **셀 졸업 루프 완결**(`dbe126c2`+`22f0adbf`) — 대표님 기록 지시("관리 페이지에 띄우고 승인
  버튼 누르면 적용")의 후반부. 종전 = proof lane record-only 로 전 셀 영구 비졸업(학습→tiered
  사이징 사문). 설계 3원칙: 승격=대표님 버튼만 / 강등=자동(안전) / 유지=자동(armed 한정 —
  승인→거래→강등 쳇바퀴 구조 결함을 fold 트랜잭션 내 proof 재계산 + ARMED 재확인 append 로
  원천 제거, lookup authoritative_arm digest 계약 유지). 데스크(:9103) 승인 큐 카드 + GET
  /api/graduation·POST /api/graduation_apply.
- **grok REFUTE**: S0=0(자동승격·lookahead·강등회피 반증 실패), S1×2 채택 봉합 — 승인 apply 가
  클라이언트 verified 신뢰(단조성 미재계산·digest 미바인딩) → `apply_graduation_approval`
  신설(전 게이트 서버 재계산 + evidence 바인딩, 표본 이동=명시 거부). grok S2 3건: 표본 확장
  자동 재승인 의미론=설계 트레이드오프 수용, stale 주석 봉합, config 기본값 양측 결합 문서화.
  grok 위조 실측 재현을 store 잠금 테스트로 편입.
- **codex 재발사 완주(중립 표현)**: S0×1·S1×1·S2×1 전량 채택 봉합(`7f356ed5`) —
  ①S0 PIT: gap back-fill 소급 스탬프 체결이 과거 cut proof 에 편입(walk-forward 가 미래
  정보) → calibration_observations `available_at` 지식 시각 승격(이중 필터·지식 순 정렬·
  proof currency 2곳, 레거시 백필=observed_at) ②S1: 제안 원장 hard-gate(proposal_exists
  주입 port — arch 경계 유지, 구 dial 제안 배제) ③S2: 승인 원자 계약(최종 ARMED 검증
  실패 = 전체 롤백). codex failing-test 스케치 3종을 잠금 테스트로 그대로 편입.
  잔여 수용: record_monotonicity_verification 은 public trust seam 으로 남음(프로덕션
  호출자 0 실측·docstring 정직 표기·승인 경로 미사용) · fold↔apply 실동시 writer 교차
  테스트 부재(BEGIN IMMEDIATE 직렬화 자체는 성립 확인).

## 후속 슬라이스 4차 (2026-08-05 오후 — maker 설계 확정·scan 캐시 실측 기각)

- **X7 maker 배선 = 전용 캠페인 승격**: codex 설계조사 완주 → SSOT =
  `01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md`(`158070f3`). 판정 = 연결 패치 불가 —
  aggTrades aggregate 신계약(PublicTrade 1개 포장 기각)·X7 durable incremental reducer·
  부분체결 protection generation·PASSIVE_THEN_TAKER 단일 logical plan·깨지는 기존 계약
  15개 전수. 좁은 슬라이스 = 새 미배선 기판(§3-O)이라 fresh 컨텍스트 캠페인으로 착수.
- **scan level-book 캐시 = 실측 기각**: 합성 벤치(실운 윈도 규모 M1 300·M5 300·M15 200·
  H1 270) build_level_book 25.0ms/호출 × 6심볼 = 틱당 150ms = 30s 케이던스의 **0.5% CPU**.
  절약 대상이 사실상 없어 캐시 무효화 복잡성(윈도 identity 키·mark 의존 재분류 분리)이
  순손실 — via-negativa 기각. 스캔 틱 지배 비용은 네트워크 GET.
- **잔여 지도 재확인**: 40/60 R 예약·mark_inside 무기군 = 백테스트 국면 대기 ·
  trend_facts 소비 = 로스터 국면 · 정정 체인·fill-quality = 학습 캠페인 이월(기판정) ·
  maker = 캠페인 SSOT 확정. **즉시 착수 가능한 bounded 코드 슬라이스는 소진** — 다음
  전진은 maker 캠페인 또는 백테스트 국면 진입.

## 후속 슬라이스 5차 (2026-08-05 — maker 캠페인 착수: A+B 완료)

- **슬라이스 A**(`6fd5a1c0`): aggTrades 공개 GET allowlist 등재(자격증명/주문 표면 0 회귀
  유지·replay 미제공 의식 등재) + `PublicAggregateTrade` 계약(aggressor 방향·연속성 축) +
  fail-closed parse/fetch(배열 내부 +1 검증·fromId/startTime 배타).
- **슬라이스 B**(동일 커밋): X7 incremental side-aware reducer — 배치 함수의 3결함(전수
  합산 큐 과차감·호출 간 누적 부재·100ms 집계 순서 소실)을 설계 §② 판정대로 해소.
  배치 simulate_passive_fill 흡수·삭제 판정은 슬라이스 E 예약.
- **잔여**: C(durable passive projection — effect_store 대수술) → D(정책·digest 관통) →
  E(entry 소비자·collector·protection generation·폴백). 검수(2채널 REFUTE)는 order-path
  가 실제로 바뀌는 C~E 착지 시점에 일괄.

## 판정 원칙 메모

- 기각·이월엔 전부 사유를 남겼다(§3-M③: 내가 지금 할 수 있는 것은 즉시 했고, 이월은 "왜 지금이
  아닌가" 1줄 필수).
- 신선도·identity 등 수치 판정은 전부 실측(라이브 프로브·DB 재집계·3일 관측 이력)으로 확정 —
  검수 채널 주장 그대로 옮긴 수치 0건.
