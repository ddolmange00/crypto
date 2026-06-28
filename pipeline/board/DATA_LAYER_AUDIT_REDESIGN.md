---
type: design
status: active
component: infra/ops
updated: 2026-06-27
tags: [crypto, data-layer, governance, audit]
---

# 데이터 레이어 감사 + 재설계 (Design — 실행은 §5 단계별 승인 후)

> 트리거: 대표님 2026-06-27 — "매매 데이터가 어디·어떻게 저장·참조되는지 싹 분석. 불필요/중복/경로불명 점검 →
> 분류폴더 만들고 양식 검수·업그레이드. 이 프로젝트에서 데이터가 제일 중요." 4-에이전트 병렬 감사 + 직접검증.
> 코드 가드 4종 불변. learning_loop 변경(prune/entry_decisions)은 §6 독립검수 대상.

---

## 1. 진단 (측정, 2026-06-27)

**규모:** `data/` 327M(파일 47) · `reports/` 18M(파일 201). 둘 다 gitignore(런타임). **data/의 97% = `entry_decisions.jsonl` 319M.**

### 1-A. ⭐ entry_decisions.jsonl 319M 정밀 (직접검증)
- 56,520건 · **6일치(06-21~27)** · **1레코드 6,433 bytes** · ~9,400건/일 · ~59M/일.
- writer=`engine/decide/signal/engine_profile.py:1450` (호출 `bot_app/scan.py:727`·`loops.py:564,677`). **심볼당·스캔당 1건**(발사 무관 승자후보 전량).
- prune **정상 작동**(`data_rollup.py:382` 14d+gzip, 6일치만 존재=버그 아님). 비대 동인 = **레코드 크기(6.3KB enriched context) × granularity(미발사 후보까지 full-context)**.
- reader 다수(attribution·confidence_calibration·weekly_review·feature_ic_registry·build_engine_corr_map·observe_panel·analysis/* ~15) = **죽은 로그 아님**, learning substrate. → 삭제 아닌 **슬림화** 대상.
- context{}=regime/funding/oi/lsr/rs/sector/trend/**zf_*(zone 9성분)**/**market_state 6그룹**/regime_verdict/elig_*/approach_char/news[8]. 06-19~21 feature 추가로 ~배증.

### 1-B. rotation/prune 갭 (무한 append, prune 미적용)
data_rollup prune 대상 = **5종만**(entry_decisions·shadow_trades·trade_journal·response_log·ai_native_entry_params, `data_rollup.py:382-396`). **누락(무한증가):**
| 파일 | 크기 | writer | reader | 위험 |
|---|---|---|---|---|
| **ai_native_actions.jsonl** | — | action_executor.py:241 | self_evolution(학습입력)·다수 | 🔴 학습입력인데 prune 누락(최우선) |
| reports/would_manage_route.jsonl | 10M | position_monitor.py:75 | analyze_would_exit_routes | 🟠 보유 매사이클(dedup有) |
| reports/scenario_transitions.jsonl | 4.9M | scenario_queue.py:77 | analyze_scenario_cohort | 🟠 전이 append |
| data/macro_metrics.jsonl | 2.9M | scan_helpers.py:377 | **0** | 🟠 매스캔+reader 0 |
| reports/mfe_path.jsonl | — | mfe_path_observer.py:107 | analyze_mfe_path 등 | 🟡 보유 매틱 |
| data/pending_actions.jsonl | — | (ops healthcheck) | session_briefing | 🟡 비우는 코드 0 |
| data/healthcheck.log | 428K | cron append | dashboard fallback | 🟡 로테이션 0 + scan heartbeat에 superseded |
| would_thesis_exit·edge_observe·universe_history | 소 | — | 일부 | 🟢 gated 완만 |

### 1-C. 죽은/고아 (reader 0 또는 미생성/미사용)
- **crypto_project.sqlite3** (settings.py:94 `database_path`) — 파일 없음 + read/write 코드 0 = **죽은 설정**.
- **data/backtest_enriched/** — 빈 디렉터리(V2 wipe 잔존).
- **reports/nightly/** — 194파일 **전부 `item_id=abc123`** placeholder 반복재처리 고아.
- **rollups/*.json** (5파일) — "영구 집계" 설계인데 프로덕션 소비자 0(weekly_review/dashboard 미연결).
- **llm_advice_log.jsonl** — 365d self-prune되나 reader 0(write-only).
- **evolution_history.jsonl** — write-only audit, reader 0.
- **macro_metrics.jsonl·universe_history.jsonl** — reader 0(+rotation 0).
- **mistake_ledger.jsonl·ai_native_entry_params_links.jsonl** — 경로 dormant(미생성).

### 1-D. 경로 거버넌스 (SSOT 침식)
- `config/settings.py`는 **9경로만** 정의(data_dir·state_dir·reports_dir·db·order logs·positions·journal). 나머지 핵심 상태파일(kill_switch·risk_state·dashboard·freq·enforce·funnel·mfe_path·rollups·nightly)은 settings **밖**.
- 3가지 우회 공존: ①모듈자체 `parents[N]` 재계산(kill_switch·mfe_path_observer·score_funnel…) — **깊이 하드코딩=이동 시 깨짐**(kill_switch ×3→×4 버그로 `engine/data/`에 안전상태 오기록 이력!) ②상대문자열 default(`data_rollup.py` `"data"`/`"reports"` = **cwd 의존 위험**) ③settings 경유(일부만).
- `risk_state.json` 파일명이 settings 미정의 → `bot.py:441`·`main.py:197` 하드코딩.

### 1-E. data/ vs reports/ 경계 = 정의 없음
명문 규칙 부재. 성격 같은 jsonl이 양쪽 임의 분산(mfe_path=reports / funnel_events=data, would_*=reports / shadow_trades=data). **기능적 악영향: reports/ observe 저널이 data_rollup prune 밖**(1-B).

### 1-F. 중복 (대부분 의도적, 점검 필요)
- 체결: `*_orders.jsonl`(브로커 raw) ↔ `trade_log.json`(trade_logger 파생) — 의도적(repair가 orders ground-truth로 trade_log 재구성). SSOT=trade_log(읽기는 trade_log_reader 캡슐).
- LLM 액션: `ai_native_actions.jsonl`(full) ↔ `response_log.jsonl`(source=llm history) — 의도적 분리이나 **비대칭 prune**(response_log 14d / actions 무한)으로 동일결정 두 사본이 비대칭 보존.
- baseline 2종(divergence vs cvd_divergence) = **중복 아님**(다른 지표, 정당).
- **명칭 오해**: `reports/trade_journal.jsonl` = 개별 체결 아닌 **스캔 사이클 이벤트**.

---

## 2. 설계 원칙

1. **데이터가 1급 시민.** 경로 SSOT·분류·보존정책·양식을 코드처럼 거버넌스. (repo-file-organization 패턴 적용 — `~/aibrain/library/shared/patterns/`.)
2. **경로 SSOT = `config/settings.py` 단일.** `parents[N]`·상대문자열·호출부 하드코딩 전부 settings 필드로 수렴. 이동·리팩터 안전.
3. **기능별 2-레벨 분류** (sprawl 억제 — 폴더 과다 금지). 아래 §3.
4. **보존정책 명시.** 모든 append 스트림은 prune/cap/rotation 중 하나를 가진다(무한증가 0).
5. **죽은 데이터 제거.** reader 0 + 미래계획 없음 = 삭제. 미래 substrate면 소비 배선 OR cap 부여.
6. **learning_loop 데이터 변경은 lookahead-안전**(§6 독립검수). entry_decisions 슬림화는 IC backfill 설계의도와 trade-off 검토.

---

## 3. 분류 폴더 구조 (제안 — 기능 = 1차축)

> 현 data/ vs reports/ 임의 분산을 **기능 카테고리**로 대체. 경계 규칙을 코드/문서에 명문화.

```
data/
├── ledger/        권위 체결·포지션 원장 (trade_log.json·*_orders.jsonl·trade_journal·positions_*·open_excursions)
├── learning/      학습루프 입력 (entry_decisions·ai_native_actions·ai_native_entry_params·response_log·shadow_trades·rollups·evolution_history·mistake_ledger)
├── observe/       record-only 관찰 저널 (would_*·scenario_transitions·mfe_path·edge_observe·macro_metrics·universe_history)
├── state/         런타임 영속 (kill_switch·risk_state·freq_kill·regime_state·enforce_alerted·*_scheduler·baselines·position_state·scenario_queue)
├── cache/         재생성 가능 캐시 (backtest_enriched·btc_observe)
├── dashboard/     crypto_dashboard.json
├── reports/       사람용 산출 (nightly backtest·daily retro html)
└── logs/          healthcheck.log 등 (logrotate)
```
- **경계 규칙(명문화):** 권위원장=ledger · 학습먹이=learning · 순수관찰=observe · 재시작상태=state · 캐시=cache. 신규 데이터파일은 이 표로 배치(작성자 임의 금지). → settings.py 주석 + AGENTS/DOC_PLACEMENT 코드배치 규칙에 추가.
- **대안:** 최소변경(현 data/·reports 유지 + 경로 SSOT·보존정책만) vs 위 풀 재분류. §5 단계로 분리(B=경로SSOT 먼저, 폴더이동은 그 뒤 안전).

---

## 4. 양식 업그레이드 후보
- **entry_decisions 슬림화**: 발사/enqueue 건=full-context, 비발사 후보=slim(핵심키만) OR context 공통필드 정규화(중복 6그룹/zone 9성분 압축). 6.3KB→목표 <2KB. ⚠️ IC backfill 설계의도(record-only 전량)와 trade-off → learning_loop 검수.
- **trade_journal 명칭**: `cycle_events.jsonl` 로 개명(체결 아님 명확화) — 또는 문서에 성격 명기(개명은 reader 영향).
- **양식 일관성**: append 스트림=jsonl, 상태스냅샷=json overwrite (현재도 대략 준수). trade_log.json 전체 overwrite(647→ 누적 시 비효율)는 유지(페어매칭 필요) 또는 인덱스 분리 검토.
- **schema 버전 필드**: 장수명 학습 jsonl(entry_decisions·ai_native_actions)에 `schema` 키 부여(이미 rollups엔 있음) → 양식 진화 추적.

---

## 5. 단계 실행계획 (설계만 — 각 단계 승인 후, 봇 OFF 확인 필수)

| 단계 | 내용 | 위험 | 상태 |
|---|---|---|---|
| **A. 죽은/고아 제거** | ✅ **완료(`e722bec`)** — sqlite 죽은설정(참조0) 삭제 · nightly 194 abc123 고아 삭제 · backtest_enriched 빈디렉터리 삭제. llm_advice_log·evolution_history reader 배선/cap = C로 이월 | 🟢 | ✅ |
| **B. 경로 SSOT 수렴** | ✅ **완료(`e6d43f2`+`5cbc219`)** — engine 내 모듈별 root 재계산(`parents[3]`/`dirname×4`, 19모듈) → **canonical `config.settings.PROJECT_ROOT`** 단일 수렴(byte-identical 검증). `data_rollup.py` cwd-상대 default(`"data"`) → 절대(실 cwd 버그 제거). kill_switch(정책3) 깊이취약성 근절. **engine fragile root 잔존 0.** ⚠️ 개별 file path 는 여전히 각 모듈서 `PROJECT_ROOT/"data"/X` 빌드(full per-path settings 필드는 미완) → D 는 모듈별 서브폴더 문자열 수정 필요(root 는 canonical) | 🟠→완료 | ✅ |
| **C. 보존정책 완성** | ✅ **완료(`6dbf2ee`)** — data_rollup prune 5→13종(ai_native_actions·macro·observe 저널군 등 추가, ts="ts", 14d, gz 무손실). self_evolution 24h윈도≪14d=학습 안전 | 🟠 learning_loop(§6) | ✅ |
| **D. 폴더 재분류 (settings-SSOT 경유 — 대표님 택)** | **방식**: ①settings 경로필드 ②사이트→`settings.X` 치환 ③분류dir값+mv. ✅ **D-1 토대(`b8de6d5`)** ✅ **D-1b 사이트치환** ✅ **D-2 완전판 완료(2026-06-28, 5커밋 `0e1d4e3`·`62ea6a0`·`853c790`·`884cf79`·`533b6c2`)**: straggler 12종 수렴(C1) + deferred-set 소비자 수렴(C2) + observe writer 3종(C2b) + dir값변경·double-nest교정·물리mv·테스트fixture(C3) + scripts ~43종 수렴(C4). data/{ledger,learning,observe,state} 안착, dashboard/healthcheck=data/ 유지(외부결합). **2-lens REFUTE(safety+researcher) S0/S1=0**(kill_switch·broker·conftest·data_rollup·lookahead clean). | 🟢 봇 OFF·tar 백업 | ✅ **완료** |
| **E. 양식 업그레이드** | ✅ **완료(2026-06-28, 5커밋 `dbc953e`·`35b7923`·`b8fc31b`+마이그레이션+`7426243`)** — entry_decisions 무손실 키-단축 슬림(context 186피처, 키이름이 69% → base36 코드). 측정결과 <2KB 는 무손실 불가(피처 값 1.4KB 바닥) → **분석-무손실 40%**(336MB→193MB) 대표님 택. codec(encode/decode·schema cs=2·v1 passthrough) + writer 인코딩 + 소비자 23 decode 배선(엔진 dashboard 1 + scripts 22; attribution/weekly/data_rollup=top-level만=무영향) + 기존 57541 마이그레이션. **2-lens REFUTE S0/S1=0**(lookahead·context reader 누락·무결성 clean), S2 하더닝 반영(APPEND-ONLY 골든핀·decode 버전 decoupling). | 🟠 learning_loop(§6) | ✅ **완료** |

권장 순서: **A✅ → B✅ → C✅(보존) → D✅(재분류) → E✅(양식).** 🏁 **캠페인 A~E 전부 완료(2026-06-28).** entry_decisions 6.3KB→2.5KB(신규)·전체 336MB→193MB. 잔여 backlog(추적) = 아래 out-of-scope + schema 버전 필드(rollups 만 보유)·trade_journal 명칭(`cycle_events` 후보)·동적 TP1/TP2 = Stage-2.

**D-2 잔여 out-of-scope(추적):** ① `price_divergence_events.jsonl`(reports/, settings 필드 없음·매핑 외 straggler — observe/ 편입 후보) ② `scripts/research/session_report.py`·`scripts/viz/*`·`scripts/diagnostics/*`(inspection_history·doc_location_history·autonomy_state·daily_review 등 매핑 외 비매매 파일 참조) ③ 날짜박힌 one-off 스크립트(historical, 미수렴 의도) ④ `data/cache/`(freq_kill 이동 후 빈 디렉터리·무해) ⑤ broker dead-fallback 리터럴(paper_broker:117·binance_virtual:748, getattr 항상 성공 → dead·무해).

---

## 5-D-next. D-1b 실행 순서 (대표님 확정 2026-06-27: 저위험 카테고리부터 — 다음 세션 착수점)

> 패턴(파일 1개당): ①그 파일의 경로-구성 사이트 전수 grep → ②전부 `settings.<X>_path` 참조로 치환(import 경로 확인) →
> ③`pytest` + 해당 파일 writer/reader가 settings 경로로 resolve 확인 → ④**"raw 파일명 경로구성 잔존 0" grep**(split-brain 차단) → 커밋.
> settings 필드는 D-1 에서 정의됨(현위치 byte-identical) → 치환은 행동 불변. **봇 OFF + tar 백업 선행.**

**순서 (저위험 → 고위험) + 진행상태:**
1. ✅ **cache/dashboard** (`936e391`): btc_observe(+`CRYPTO_BTC_OBSERVE_PATH` env+conftest 격리 신설) · crypto_dashboard · divergence_baseline · cvd_divergence_baseline. reader(build_edge_observe/_build_btc_anchor_card)도 env-or-settings 통일.
2. 🟡 **state** — ✅ risk_state(bot/main, `9ba4844`) · enforce_ready_alerted(`a5a7d97`) · self_evolution_scheduler(`9ba4844`) · funnel_events(`a5a7d97`). ⬜ **data_rollup_state→Phase C 이관**(data_dir 파라미터=C 영역) · ⬜ **freq_kill→cat5 원자**(kill_switch.py + critical_data_backup 와 묶음).
3. 🟡 **observe** — ✅ macro_metrics · universe_history · edge_observe · mfe_path (`a5a7d97`). ⬜ **would_thesis_exit · would_manage_route · scenario_transitions → Phase C/D-2 원자**(writer 외 data_rollup prune list + scripts/analysis 가 raw 경로 → 같은 commit서 동시치환 필수, 아니면 D-2서 split-brain).
4. ✅ **🟡 learning 중간** (`095ddbb`): response_log·shadow_trades·ai_native_entry_params·llm_advice_log·evolution_history·ai_native_actions 13 production read/write 사이트 → Settings.<X>_path. env-default 사이트는 env override 유지(default 만 교체)=conftest 격리 보존. ⭐researcher 가 bot_app/commands_state.py:240(/ai_status reader) 누락 적발→동시치환(내 1차 grep 이 stale worktree bot_commands_state.py 만 봄). 2-lens REFUTE S0/S1=0. (rollups·data_rollup_state=Phase C data_dir 영역, _links 저널=settings 필드 부재로 범위 외.)
5. ✅ **🔴 kill_switch** (`25c8b76`, 정책3): kill_switch.json + freq_kill_deque → str(Settings.*)(str 타입 유지=conftest str patch 전제). CHECK 로직 무변경=경로소스만. daily_self_review _KILL_SWITCH reader 동반. `critical_data_backup.DEFAULT_TARGETS` 는 **D-2 dir-mv 동시치환으로 분리**(대표님 지시). 2-lens REFUTE 6축 반증실패 S0/S1=0.
6. ✅ **🔴 ledger/learning 고위험**: ✅ **trade_log(매매 SSOT)** (`aee115c`): 9 사이트 → Settings.trade_log_path(writer _LOG_PATH str 유지). ✅ **entry_decisions(learning_loop §6)** (`a066f0b`): engine_profile _LOG_PATH writer + weekly/attribution default 3사이트 → Settings.entry_decisions_path, lookahead 0. 각 2-lens REFUTE S0/S1=0. ✅ **trade_journal·positions·orders·open_excursions = 이미 settings-SSOT/격리-파생 확인(치환 불요)**: trade_journal=bot/main/scan_helpers 전부 `settings.journal_path` · orders=broker `log_path or settings.{paper,binance_virtual}_order_log` · positions=broker `getattr(settings,"X_positions_path",dead-fallback)`(instance attr=conftest `__init__.__defaults__` 격리 의존, 치환=격리붕괴라 금지) · open_excursions=trade_logger `Path(self._log_path).parent/...`(테스트 tmp 따라가는 의도적 파생, 치환=prod 오염이라 금지). 잔여 raw=dead fallback+D-2 deferred(critical_data_backup·dashboard param·data_rollup).

**🔎 cat6 발견:**
- **✅ S2 `orphan_closer.py:136` 해결**(`a4a1a1a`, 대표님 "지금 고치자"): None-default `Path(__file__).parent×3`=engine/data/trade_log.json(부재) → orphan 탐지(IMP-100) **dead no-op**(caller binance_virtual.py:766 경로 미전달)이던 것을 canonical Settings.trade_log_path 로 교정 → docstring "advisory-ON" 설계 복원. 거동변화=탐지 재활성(advisory WARNING). **실 장부 close 는 미변경 이중게이트**(APPLY=1+CONFIRM 토큰, prod 미설정)가 차단(write line 181 은 is_apply_enabled return 하류=도달 불가). safety REFUTE 6축 S0/S1=0, prod .env 에 게이트 env 부재 empirically 확인. pytest 5677 EXIT0.
- **⬜ S3 `boot_audit_hook.py:222`** — scripts/diagnostics/crypto_ledger_audit._DEFAULT_LOG_PATH 리터럴 value-import(현재 올바른 경로). D-2 SSOT 수렴 대상.

**🏁 D-1b production 사이트치환 완료** (cat1~6 + entry_decisions + orphan_closer S2 fix). 모든 module-level 하드코딩 read/write 사이트가 settings SSOT 수렴(또는 이미-SSOT/격리-파생 확인). **다음 = D-2 폴더 mv**: 분류dir 6줄(ledger/learning/observe/state/cache/dashboard) + 파일이동 + **전수grep 동시치환**(would_*/scenario_transitions·data_rollup·analysis scripts·critical_data_backup·dashboard root/data_dir param·broker dead-fallback·boot_audit_hook S3 — 현재 byte-id, D-2서만 갈라짐). blast radius 큼(gitignore=git보호0) → tar 백업+단독 신중.
**검수 패턴(확립):** review_priority 사이트는 byte-identity 스크립트(python resolve) → 전 reader/writer 사이트 grep(원자성, **stale worktree 제외 주의**) → pytest → split-brain grep → §2.5 2-lens(safety+researcher REFUTE) → 커밋.

---

## 5-D-2. D-2 폴더 재분류 정밀 매핑 (대표님 택 = 완전판, 2026-06-28)

> 인벤토리 직접검증 결과 **범위가 D-1b 기록보다 큼**: settings 필드를 안 거치는 **straggler ~12종**(§3 설계엔 포함되나 D-1b 미수렴) 추가 발견 → 완전판은 이들도 settings-governed 로 만들어 올바른 서브폴더 안착. tar 백업 `~/CRYPTO_data_archive_d2_20260628_044020.tar.gz`(40M). 봇 OFF.

**3단 스테이징(blast radius 최소화 — 코드=git보호, 데이터만 gitignore):**
- **Commit 1**: straggler에 settings 필드 부여 + 사이트 수렴(경로=현 flat `data/X` byte-identical, **파일 미이동**). env override·`_PROD` 가드·conftest 격리 보존.
- **Commit 2**: deferred-set raw 참조(critical_data_backup·data_rollup·scripts·healthcheck·boot_audit_hook S3)를 settings로 치환 + **double-nest 표현식 교정**(`funnel_events_path`/`freq_kill_path`/`position_state_path` 가 `rt_state_dir/"state"|"cache"/...` → dir값 변경 시 `data/state/state/...` 이중중첩 → resolved byte-identical 유지하며 표현식 정리). 여전히 미이동.
- **Commit 3 (원자)**: 7개 분류dir 값 서브폴더로 변경 + separate-field(positions/orders/journal) ledger 라우팅 + 서브폴더 생성 + 전 파일 물리 mv. 데이터가 실제 움직이는 유일 커밋.

**분류dir 값 변경(Commit 3):** `ledger_dir`→`data/ledger` · `learning_dir`→`data/learning` · `observe_dir`→`data/observe` · `obs_reports_dir`→`data/observe`(reports/→data/observe 이동) · `rt_state_dir`→`data/state` · `dashboard_dir`→`data/dashboard` · `logs_dir`→`data/logs`.

**물리 이동 매핑(resolved current → target):**
| 카테고리 | 파일 | current | target |
|---|---|---|---|
| **ledger/** | trade_log·open_excursions·positions_paper·positions_binance_virtual | data/ | data/ledger/ |
| | trade_journal·paper_orders·binance_virtual_orders | reports/ | data/ledger/ |
| **learning/** | entry_decisions·response_log·ai_native_actions·ai_native_entry_params(+_links)·shadow_trades·evolution_history·llm_advice_log·data_rollup_state·self_evolution_scheduler·rollups/ | data/ | data/learning/ |
| | **straggler**: mistake_ledger·small_alt_promotions·backtest_queue·trade_reviews·maker_shadow·env_changes·weapon_weights·engine_params·engine_lifecycle·eligibility_map | data/ | data/learning/ |
| **observe/** | macro_metrics·universe_history·btc_observe·divergence_baseline·cvd_divergence_baseline | data/ | data/observe/ |
| | would_manage_route·would_thesis_exit·scenario_transitions·mfe_path·edge_observe | reports/ | data/observe/ |
| **state/** | kill_switch·risk_state·enforce_ready_alerted·pending_actions | data/ | data/state/ |
| | **straggler**: version_log | data/ | data/state/ |
| | freq_kill_deque | data/cache/ | data/state/ |
| | funnel_events·position_state·maker_entry_orders·scenario_queue(+.lock)·scenario_cooldown·pullback_queue.lock | data/state/ | data/state/ (제자리, 표현식만 정리) |
| **dashboard/** | crypto_dashboard | data/ | data/dashboard/ |
| **logs/** | healthcheck.log | data/ | data/logs/ |
| (제자리) | regime_state/·cache/(backtest_cache 등)·reports/nightly·backtest_enriched | — | 변동없음 |

**conftest 격리 검증(positions/orders/journal 이동 안전):** `_isolate_live_positions_path_in_tests`(conftest:171)는 `Settings.__init__.__defaults__` 를 **파일명(`d.name`)으로 매칭** 치환 → settings 값을 서브폴더로 바꿔도 `.name` 불변 → tmp redirect 유지. 메모리 "치환=격리붕괴" 경고는 *사이트 치환*에 대한 것, settings *값* 변경(서브폴더 prefix)은 무영향.

## 6. 검수 게이트
- B의 kill_switch/risk 경로, C의 prune(learning_loop lookahead), E의 entry_decisions 슬림화 = review_priority. 변경 시 `/deep-review`(focus=learning-loop/order-path) + 역할 에이전트 ≥2 적대렌즈. S0(실거래누수/kill우회/lookahead)만 즉시 차단.
- 데이터 이동 전 백업(data/reports gitignore=git 보호 없음 → tar).
