# 세션 결과 — CR-4 배선 전 필수 MAJOR 3건 해소 (2026-09-02)

> 지시: 대표님 "HANDOFF 파일 읽고 배선 전 필수부터 작업 진행하자"
> 근거 문서: `HANDOFF-cr4-audit-freeze.md` §추가(2차 적대검수 — 배선 전 반드시 3건)
> 관제 원장: `~/orca/control/tasks/crypto.jsonl` CR-5 → done 갱신 완료.

## 수행 내용 (실코드 file:line)

### MAJOR-1 — config 축소 × 열린 포지션 = 부팅 loud-fail 게이트
- `app/boot.py` `AppBoot.reconcile()` — `read_shadow_account()` 직후 "open positions ⊆
  config.symbols" 게이트. 위반 심볼 열거 + 복구 경로(심볼 원복 or 구 config 로 플랫튼)를
  메시지로 명시하고 RuntimeError (부팅 FAILED, fail-closed).
- 근본 결함: `risk/portfolio_reducer.py:518-524` — cluster 맵이 `config.symbols` 파생이라
  (`app/bootstrap.py:298`) 축소 재기동 시 매 kill 틱 ValueError → `reducer:unavailable`
  durable kill 영구 고착(해제가 성공한 reducer read 를 요구) + orphan 포지션 무기한 무관리.
- **판정 트레이드오프(2렌즈 F-1, lead 채택 근거)**: 게이트 없던 종전 거동은 "orphan 동결 +
  in-config 레인 반생존"이라 즉사보다 부드럽지만, 래치된 kill 이 오설정을 가리는 무기한
  반고장이다. `symbols` 는 런타임 주입 경로가 없어(`__main__.py` — 소스 편집만) 축소는 항상
  의도적 변경이므로, 정확한 복구 메시지를 든 즉시 거부를 채택. 근거는 boot.py 주석에 고정.

### MAJOR-2 — 성적표가 매뉴얼-only 억제의 크기를 말한다
- `replay/driver.py` — `ReplayFunnel.manage_suppressed_by_action`(액션별 카운트) +
  `ReplayReport.manage_mode_note`(`REPLAY_MANAGE_MODE_NOTE`). `REPORT_VERSION` 3→4.
- 집계 = `infra/decision_journal.py` 신설 `suppression_counts(reason_prefix)` — bounded SQL
  aggregate(json_valid 가드·substr 정확 접두·digest 미검증 계약 명시). 전량 `records()`
  로드안은 2렌즈 REFUTE(F-3)로 기각: 무관 행 1개 corruption 이 다 끝난 런의 성적표를 죽임.
- **카운트는 하한(note 에 명시)**: 게이트 ②(선출 후 억제, `manual_only_suppressed:<action>`
  저널 행)만 세어진다. 생산 지점 4곳 폐쇄(게이트 ①)·ADD 레인 차단(게이트 ③, 로그만)·매뉴얼
  스텝 발화 틱(overlay 가 사유를 `playbook_*` 로 대체 — `manage/playbook.py:600-612` 실확인)은
  흔적이 없거나 대체돼 미포함. 게이트 ① 폐쇄가 ②에 도달하는 액션 라벨을 바꿀 수 있음도 고지.
- 소비자 배선(§3-O①): `replay/batch.py` 행(`BATCH_VERSION` 5→6) → `scripts/ops/desk_data.py`
  (`_run_report_entry`·`_batch_entries` metrics `manage_suppressed_total` + 비교표 행
  "격자 억제(하한)" + `_strategy_backtests.manage_suppressed`) → `scripts/ops/desk_ui.html`
  `btRenderReport` "격자 억제" kv 행(액션별 건수, note = 마우스 오버, 구 성적표 = "크기
  미기재"로 0 위장 금지).

### MAJOR-3 — 낙폭 이름 정직화
- `replay/driver.py` `ReplayEconomics.max_drawdown_*` → `max_realized_drawdown_*` + 필드
  주석에 비교 금지 계약(라이브 마크 기반 drawdown 과 비교 금지 — 실현 청산 곡선은 체계적으로
  작음) + 추가 한계 2건(SYSTEM_CLOSE 미제외 전 체결 대상 · net_pnl None→0 낙관 축).
- 소비자 전수 갱신: `batch.py` 행 키 `max_realized_drawdown_fraction`, `desk_data.py` 3곳
  (신 키 우선·구판 폴백), 표시 라벨 "최대 낙폭(실현 청산)"(비교표 + 퀀트 카드) — 라이브
  시가평가 낙폭 라벨과 분리. 구명 잔존 grep 0(레거시 폴백·주석 제외).

### 부수 수정 (스위트 green 확보 중 발견)
- `infra/telegram_desk.py:231` — in-flight 편집이 `import psutil` 을 try 안에 둬 **psutil
  미설치 기기(이 기기 실측)에서 상태 조회 전체가 UnboundLocalError 로 사망** → import 를
  분리해 "PID 확인 실패(psutil 미설치)" 강등으로 근본 수정.
- `docs/HANDOFF_CODEX.md` 판 기준 갱신(batch 6 / report 4).

## 검증 결과
- `pytest tests/auto_trade tests/test_crypto_desk.py -o addopts=""` (1파일 제외, 아래 잔여
  위험 ①): **5,930 passed + desk 60 passed** (최종 재확인 런 결과는 세션 로그).
- 신규 테스트: boot 게이트 2건(`test_boot.py` — orphan raise / in-config 통과),
  suppression_counts 실 sqlite 5행(typed·레거시 폴백·비억제·malformed 무해),
  driver 성적표 스키마 잠금(판 4·note·신 낙폭 키·구 키 부재), batch 판 6 + 행 키 잠금.
- 2렌즈 적대 REFUTE(safety-auditor + quant-reviewer, opus): **S0 = 0**. 채택 반영 =
  F-3(bounded 집계)·F-4/F-5(desk 배선·라벨)·F-6(문서 판)·F-7(boot 주석 정직화)·quant
  #4/#5/#7/#9/#10(note·주석 정확화).

## [부록 2026-09-02 오후 — 대표님 전부 승인 후 진행분]

### RED 해소 = Zeno 캡 순수 lane 일원화 (선재 실결함 2계열 봉합)
킬된 에이전트의 RED 테스트가 겨눈 결함은 실재했다: pinned floor 를 넘는 partial 재시도에서
저널·expected topology 는 **미캡** plan 을 읽고 집행은 캡된 수량을 체결 → `_arm_stop` topology
가드가 매 재시도 fail-closed(구 브래킷 F1 폴백으로 안전하나 재무장 영구 미수렴 + 저널 기대치
거짓). 1차로 app-lane normalize 를 넣었으나 **집중 REFUTE(quant, opus)가 반증**: app 이 plan
을 바꾸면 semantic replay digest(순수 lane 재현)와 어긋나 캡 틱마다 DIVERGED 오염 + 순수 lane
의 기존 캡(`service._cap_partial_directive_to_runner_floor`)과 3중 이원화. 채택 해법:
- **캡 적용 게이트 확장** (`manage/service.py`) — 격자 partial 전체(SIGNAL_DECAY 만 면제,
  플레이북은 구조상 미도달)를 순수 lane 조립 지점에서 캡. 저널·replay digest·topology 가 전부
  캡된 plan 을 읽는다. **선출-해제 집합(3종 latch)은 불변** — 별개 관심사.
- **구 predicate 은퇴** (`manage/priority.py` `is_partial_budget_capped_situation` — 유일
  소비자가 위 게이트여서 삭제, 집합은 해제 루프 소유로 존치).
- **app-lane normalize 회수** + `_arm_stop` topology 비교를 id 정확·수량 1e-9 허용
  (`_topology_matches`) — 섀도우 체결 누적합 1-ulp 잔차의 영구 fail-closed 봉합.
- 테스트: RED 를 순수 lane 경로로 재작성 + 게이트 소스 잠금(`test_service.py`) + 허용오차
  단위 테스트. **전체 스위트 제외 없이 6,037 passed, 0 failed** (`6037 passed, 1 skipped in
  808.85s`).

## 잔여 위험 · 이월 티켓 (침묵 금지 — §3-J)
1. ~~RED (test_manage_add_execution)~~ → **부록대로 근본 해소**(2026-09-02 오후). 남은 관련
   uncertain: service 캡 tolerance(`+1e-12`)와 집행기 백스톱(`>allowed`)의 1e-12 창 — 실측
   probe 대상(집중 REFUTE uncertain).
2. **[S2·latent] cluster 클래스 미완결(2렌즈 F-2)**: 게이트는 `configured_cluster is None`
   분기만 원천 차단. `durable_clusters != {configured}` 분기(후속 "실측 per-symbol cluster
   map" 슬라이스가 열린 포지션과 함께 배포되는 순간 같은 kill 고착 재발 — `bootstrap.py:153-156`
   주석이 예고) + leverage 모호 분기는 미커버. 권고: `_position_risks` 를 `risk/heat.py:70-75`
   fail-closed reason 패턴으로 통일(리듀서 정책 이원화 해소) — review_priority 대수술이라 별도
   슬라이스.
3. **[S2] 매뉴얼 스텝 발화 틱의 억제 기록 소실(quant #4)** — overlay 가 `suppressed_action`
   을 비우고 사유를 대체(`playbook.py:600-612`). note 로 하한 고지했으나 근본은 overlay 에서
   억제 사실 병기(기존 `lattice_abstained:` 분기의 HOLD 확장) — manage 계층 = 2렌즈 필수.
4. **[S3] 낙폭 분수 공식 이원화(quant #3)**: driver=`abs(trough)/seed` vs report.py 자본
   시뮬=`(peak−equity)/peak`. 라벨 분리로 1차 완화, 키 통합은 미착수.
5. **[S3] closes(체결 단위) vs 승률(포지션 코호트) 병렬 표시(quant #6)** — 선재 표시 의미론.
6. **[S3] boot 게이트 실 durable-row e2e(2렌즈 F-8)** — 현 테스트는 계정 stub. e2e 픽스처가
   config 주입을 안 받아 이월.
7. **[uncertain] U1(억제 카운트 ↔ 격자 tighten 행수의 분모 차)·U2(driver/report SYSTEM_CLOSE
   코호트 판정 시점 차)** — 짝 런 실측 probe 로 확정할 것.
8. **모델-독립 검수 미수행**: 본 세션 검수는 Claude 2렌즈뿐(self-reviewed, no cross-model).
   review_priority(boot·reducer 인접) 계약상 `/deep-review` + `/indie-review` 가산 권장.

## 다음 세션 큐 (2026-09-03 세션 종료 브리핑 — 착수 순 권장)

1. **CR-2 shadow 배선 (관제 연동 — 메인)**: CR-4 게이트 전부 해제됨(기준 커밋 `b67759fe`).
   shadow 기동 커맨드 실측 → control `jobs.json` 등록. ⚠️ **봇 기동 자체는 대표님 명시 승인
   후에만**(정책 불변 — `./ctl` 경유, 수동 nohup 금지). 기동 전 `/indie-review` 모델-독립
   가산 권장(이번 검수는 Claude 렌즈만 = self-reviewed 표기 상태).
2. **stash@{0} F-1 완성**: D4 요청낭비 제거(topLSR 무소비 fetch·fundingInfo 6중복 — 시간당
   ~2,880 GET, shadow 가동 품질 직결) + D3 basis 계측. `git stash pop` → **테스트부터**(킬
   시점 미검증). 원 브리프 = `DESIGN_FLESH_AND_SKIN.md` §2-A D3/D4. freeze 커밋과 같은 파일
   (capture/binance_rest/scan/observation_snapshots)이라 pop 충돌 가능 — 충돌 시 stash 쪽을
   freeze 위에 재적용.
3. **F-2 매크로/미장 증거축**: lead 설계 판정 완료분(①무키 Deribit GEX/Yahoo 키결박 해체
   ②`MacroAlignmentFact` Route-A ③무기 편입은 비활성 스캐폴드까지). freeze 에
   `observe/macro_alignment.py`·`macro_relation.py` 등 in-flight 진행분이 이미 들어갔으니
   **잔여 델타부터 대조 후** 착수.
4. F축 잔여: N4(파생 3블록 detector 수렴) · N6(롱 대칭 무기) · D8(freshness 계약).
5. 검수 이월(전부 배선 후 무방 — 본 문서 §잔여 위험 + HANDOFF-cr4 하단 티켓): cluster 클래스
   heat-패턴 통일(reducer 대수술·별도 슬라이스) / playbook overlay 억제 기록 보존 /
   U1·U2·tolerance 1e-12 창 실측 probe / boot 게이트 실 store e2e / suppressed_action 타입
   컬럼 / 데스크 실브라우저 QA · lightweight-charts SRI 1줄.
6. 백테스트 캠페인 재개 = 🔒 대표님 판정(중단 지시 유지 상태). 재개 시 구판 성적표는 판
   4/6 미달로 자동 재실행됨(소스 digest 변경 — 전량 재계산 비용 인지).

## 커밋 상태 (2026-09-03 갱신: 전부 커밋·푸시 완료 — 대표님 전부 승인)
freeze `b67759fe`(195파일 스쿼시, RED 근본 해소 후 스위트 6,037 green) · `run_one.py`
`7538ddc5` · 인계 회신 `4eb61a97`. main 을 feature/f-axis-flesh 팁으로 ff 후 **origin 에
main·feature 둘 다 푸시 완료**. stash@{0}(F-1 partial)만 미커밋 보존(위 큐 #2).
