---
type: result
status: active
updated: 2026-09-06
tags: [crypto, v3, live-frame, watch, manage, disqualifiers, pit, stream]
---

# 라이브 결정 프레임 + HTF 구조 반전 disqualifier (2026-09-05 20:00~ KST)

> 지시 원문(대표님, `/goal`): "현재 전략, 시나리오, 포지션관리부분 개편시켜줘 일일 50퍼 이상 수익 나오도록 …
> 데이터 수집 치밀하게 하는데 그걸 좀 반영 … 범위내의 심볼 치밀하게 관찰하면서 그거에 맞게 매매를 하고
> 실시간으로 진입하고, 진입중에 필요데이터 계속 호출하면서 포지션관리에 참고하도록".
> 인수인계 = [session_20260905_handoff](session_20260905_handoff.md). 계획 권위 = `01_flow_V3/PLAN.md` #15.

## 0. 착수 실측 (2026-09-05 19:4x KST, 전부 probe 값 — 추정 0)

| 항목 | 값 | 확인 |
|---|---|---|
| 봇 | PID 3112 · 13:23 KST 재기동 · 하트비트 8s · kill 0(epoch 27) · 포지션 0 | `crypto_ctl.py bot status` |
| 자본 | last_equity 9,392.8 · 누적 realized −461 · 수수료 146 | `shadow_account_state` |
| 06 도달 | **재기동 후 6.4h 동안 0건** (`risk_decisions` since 04:23Z) | sqlite |
| 09-04 성적 | 종결 12 · 승률 8.3% · E[R] −0.58 · payoff 0.22 | `daily_self_review.py --date 2026-09-04` |
| 09-05 성적 | 종결 1 · −0.12R · 06 승인 1/거부 13(RR 하한 12) | `daily_self_review.py --date 2026-09-05` |
| 04 census(재기동 후, ACTIVE 7) | `missing_required_evidence` ≈85% · `regime_not_allowed` 361/무기(TREND 무기)·962(RANGE 무기) · materialized B 233·A6 84 · defer B `scenario_geometry_incomplete` 80, L1 `fvg_anchor_width_below_noise` 180 | `scan_dispositions` epoch ≥ 1788582180 |
| 진입 레인 | 오늘 인텐트 2건(BNB 롱 00:40Z·BTC 롱 06:00Z) **전부 `band_drift_expired` 은퇴** — 45s mark 로 트리거 → 5s 뒤 live mid 는 밴드 밖 | `v3_runtime.log` |
| 관리 48h | 판정 1,019 · hold 88% · add 56 · partial 31 · tighten 30 · full_exit 1 | `manage_decisions` |
| WS 평면 | frames 10.9M · bookTicker/depth 5심볼 synced · markPrice/kline 프레임 0(호스트 제약) | census 로그 |

## 1. 문제 클래스(§3-K) — "판정 시계가 45s REST 사진에 묶여 있다"

수집은 이미 치밀하다(13 GET/심볼/45s + WS 호가·북). 병목은 **판정 루프가 45초 스냅샷의 `mark` 를 5초마다
9번 재판정**하는 구조다. 인스턴스 전수:

| # | 인스턴스 | 이번 세션 |
|---|---|---|
| C-1 | 05 트리거(`mark_inside_band_evaluator`)가 45s mark 판정 → 인텐트가 05→07 사이에 밴드 이탈 → `band_drift_expired` | **S1 해소** |
| C-2 | 08 관리 frame mark = 45s, live mid 는 `_arm_stop` 가드만 · 9틱 중복 판정 | **S1 해소** |
| C-3 | 08 관리가 HTF 구조 반전을 안 읽음 — 무기 선언 `*_bias_flipped` 3라벨 "unevaluable" | **S2 해소** |
| C-4 | 08 관리가 실시간 북(OBI·스프레드) 미소비 | 미착수(분포 미측정 — 0-A) |
| C-5 | 스캔 45s 고정 폴링(이벤트 구동 아님) | 미착수(효율 문제, 공급 문제 아님) |
| C-6 | B `scenario_geometry_incomplete` 80관측(RR 하한 위 구조 목표 부재) | 미착수(measured-move 목표 = 기하 정책급) |

관습해(기각): 다이얼 상향(R 2~5%·레버 20)으로 50% 를 노림 — 공급 0 위에서 사이즈만 키우면 09-04 −6% 재현.

## 2. S1 — 라이브 결정 프레임 (`observe/live_frame.py`)

**계약**: `overlay_live_quote(snapshot, reading)` = 코히런트 스냅샷의 `mark` 를 스트림 호가 mid(라벨 `quote_mid`,
`meta.source=binance_usdm_public_ws`)로 바꾸고, `captured_at`=max(캡처, 수신), `coherent_watermark`=호가 이벤트
시각으로 **전진**, `frame_id`=`<scan frame>~live:<event ms>`. 캔들·organ·펀딩·OBI·health 는 불변(호가는 봉을 닫지
못한다; 캔들 admission bound 는 전진만 가능). `None`(스냅샷 유지) = 리딩 없음 / 라벨 불일치 / 스냅샷 mark 비VALID /
스냅샷 mark 이벤트보다 안 신선 / 수신<이벤트 / watermark 후퇴.

**PIT 정직성**: 09 결정 저널의 `available_at` = `frame.observed_at`(=watermark). 가격만 바꾸고 watermark 를 두면
watermark 이후 지식을 digest 된 기록에 백데이트(룩어헤드) — `_live_price` 가 명시한 "해제 경로 = manage 틱이 자기 PIT
프레임 발행"을 그대로 구현. 같은 호가 이벤트 → 같은 frame_id → 같은 decision_id(crash-retry 멱등).

**배선**:
- `app/ticks.py::_live_frames` — watch 틱이 심볼별 오버레이 후 `run_scenario_watch_tick` (lookahead 가드
  `coherent_watermark <= now` 동일 적용 · **기저 스캔 프레임이 mark 신선도 한도 안일 때만**(죽은 REST 를 호가가 살릴 수 없음)) ·
  60s 마다 INFO census `watch live frames: k/n symbol-ticks … quote-vs-mark median X bps`(basis 실측 계측).
- `app/manage_execution.py::_live_snapshot` — **frame-age 게이트(REST 스냅샷 기준) 통과 후** 오버레이 → `_mark`(틱당
  심볼 1회 캐시 — 같은 심볼의 포지션들은 한 호가 이벤트를 본다). `ManageFrame.mark_basis`(`snapshot_mark` 기본/`quote_mid`) ·
  결정 레코드 sparse `mark_basis`(quote_mid 일 때만, 디지스트 CONTENT) · ADD 권한 latch·stop-no-effect memo/source_sequence·
  lifecycle prior 제외 = **scan frame 단위**(`base_frame_id`) 유지 · 라이브 프레임의 무지시 동일 판정은 창당 1회 저널 ·
  kill-exit 추정·ADD 체결 기준가는 **스캔 mark**(측정 정의 보존).
- `app/bootstrap.py` — `RuntimeTicks(live_quote_source=source)`.
- `LiveQuoteMid.received_monotonic` 추가(수집기 monotonic 좌표 → 파생 mark 의 cache-age 재판정이 같은 타임라인).
- 기저 상수 SSOT 이동: `STREAM_SOURCE_NAME`·`STREAM_QUOTE_MID_SOURCE_NAME`(오버레이 mark 출처)·`SNAPSHOT_MARK_BASIS`·
  `QUOTE_MID_BASIS`·`LIVE_FRAME_MARKER`·`base_frame_id`/`is_live_frame` → `observe/source_fields.py`(리프) — `manage/ports`·
  `infra/decision_journal` 이 네트워크 모듈 없이 창 정체성을 판단(순환 import 차단). `binance_streams`·`live_frame` 은 재export.

**의도된 비대칭**: 프레임 신선도 게이트는 REST 스냅샷 기준(호가가 죽은 REST 를 살릴 수 없다) · 스톱 체결(exit
레인)은 종전대로 확정봉 저가/고가 · 06 사이징 좌표는 이미 live book 이었음(변경 0).

## 3. S2 — HTF 구조 반전 disqualifier (`manage/disqualifiers.py`)

무기가 선언한 논지 사망 라벨 중 `htf_trend_bias_flipped`(A5, 1h EMA20/50) · `trend_alignment_ended`(BM1, 1h) ·
`downtrend_bias_flipped`/`uptrend_bias_flipped`(A6, 4h EMA20/50) 가 "bias boolean 부재"로 unevaluable 이었다.
시장관 organ 의 **held** 판독 `held_structure_direction`(EMA 순서 ∧ 기울기 부호 일치 ∧ prior 확정봉에서도 같은 순서 —
불일치/미확인=None) 을 **포지션 자기 심볼의 H1/H4 trend_facts** 에 적용해 평가한다: 구조 == side 의 반대 ∧
dwell(`min_dwell_bars`) 통과 → P1 FULL_EXIT. A5 라벨은 추가로 반전 분리 `|EMA20−EMA50|/ATR14(1h)` ≥ 1.0(A5 진입 다이얼
`a5_htf_min_separation_atr` 그대로) 을 요구 — 진입 게이트의 정확한 역(A5 fast>slow ∧ 분리≥1ATR, A6 4h fast<slow, BM1 h1 정렬)이라
0-A 준수(새 상수 0; 2렌즈 검수 후 held·분리 추가 — §3-b).
`producer_version` v2→v3(`EXPECTED_PRODUCER_VERSIONS` 동기). `manage/service.run_manage_tick(h1_structure, h4_structure)`
+ 리플레이 payload 편입. `app/manage_execution` 가 `snapshot.trend_facts[H1/H4]` 에서 계산해 주입.

**드리프트락 구멍 봉합**: A6 가 조건식(`"a" if is_short else "b"`)으로 선언한 `uptrend_bias_flipped`·`pullback_lost_ema20`
은 테스트 AST 수집기가 최상위 상수만 봐서 **라이브에서 `unknown_disqualifier` 주석으로 돌고 있었다** → 수집기가
조건식 안까지 걷고, `pullback_lost_ema20` 은 `_UNEVALUABLE`(진입 EMA20 기준 미재수화) 등재.

## 3-b. 2렌즈 REFUTE(safety-auditor + quant-reviewer, opus, read-only) → 반영 (2026-09-05 20:4x~21:3x KST)

**S0 = 0 (양 렌즈 일치)** — 룩어헤드 공격면(watermark 산술·캔들 admission bound·available_at 순서)을 가장 세게 밀었고 버티는 것을
두 렌즈가 독립 확인. 채널 실측: deep-review 하니스는 Workflow 도구 권한 핸들러 스키마 오류로 2회 호출 실패(환경, 미해결) ·
`indie-review` 는 표준 deepseek-r1 미설치라 gemma4:12b 로 실행 → 요약만 출력, finding 0(모델독립 채널 약함 — `self-reviewed, no cross-model`).

| # | 렌즈 | 판정 | 내용 | 조치 |
|---|---|---|---|---|
| S1 | safety | **accepted** | `base_frame_id` 가 마커 뒤를 전부 잘라 프로덕션 manage frame id `manage:<scan>~live:<ms>:<pos>` 에서만 `:<pos>` 접미가 사라짐 → 라이브 틱과 비라이브 틱(스트림 1s 침묵)이 한 관측 창의 정체성에 불일치 → ADD 권한 latch 창 내 재개방 | `~live:\d+` 세그먼트만 제거하는 정규식으로 교체(리프 `source_fields`), 프로덕션 형태 테스트 |
| S1 | quant | **accepted** | watch 레인의 유일한 신선도 게이트가 `mark` 필드 재판정인데 오버레이가 그 필드를 바꿔 **stale 스캔 프레임**(수 분 전 봉·레짐·레벨) 위에서 레그가 무장 가능 — manage 레인은 기저 프레임 게이트를 먼저 두었는데 watch 는 없었음 | `_live_frames` 가 기저 스냅샷 watermark 나이 > `mark_freshness_policy` 한도면 오버레이 금지(비수치 한도 = 판정 불가 = 오버레이 금지) |
| S1 | safety | **accepted** | kill-exit 추정 payload 가 `mark_basis=snapshot_mark` 를 하드코딩한 채 라이브 mid 를 넣어 `drift_r`(프레임 mark vs 집행 북) 정의가 붕괴 | 측정은 **스캔 mark**(+그 mark 의 favorable_r) 로 유지 — 판정은 라이브, "프레임 이후 시장 이동" 측정은 정의된 프레임 유지. ADD 체결 `slippage_bps` 기준가(S2-7)도 동일 |
| S1 | quant | **accepted** | A5 `htf_trend_bias_flipped` 가 진입 게이트의 역이 아님 — A5 는 `\|EMA20−EMA50\| ≥ 1.0 ATR(1h)` 로 진입했는데 exit 는 ε 반전에도 발화(A5 자체 실측 "1 ATR 미만 = 노이즈") + 첫 확정봉 반전에 P1 | ① 전 라벨: **prior 확정봉에서도 순서가 유지된 반전만**(`held_structure_direction`, 조직의 `prior_ema_values` 사용 — `invalidation_held` 도리) ② A5 라벨: 반전 분리 ≥ `htf_flip_min_separation_atr`(=A5 다이얼 1.0, 새 상수 0) · ATR 미산출 = UNEVALUABLE |
| S2 | safety | accepted | dwell 3봉 = M3 9분 — H1/H4 이벤트의 hysteresis 로 무의미 | 위 ①(2연속 확정봉 hold)이 실제 지속 확인; dwell 은 포지션 나이 하한으로 문서 정직화 |
| S2 | safety | accepted | 결정 저널·DC1 컨텍스트·09 이벤트가 틱당(5s) 기록 → ~9× 증폭, 실행 앞 `learning.sqlite3` 잠금 표면 | 라이브 프레임의 **무지시(HOLD류) 동일 판정은 스캔 창당 1회**만 저널(pre-live 의 decision_id 충돌 밀도 복원; 지시·ADD·취소 있는 판정은 틱마다 기록). 메모는 durable 쓰기 성공 후 arm |
| S2 | safety | accepted | stop-no-effect census 의 durable dedup(source_sequence 에 decision_id)이 라이브에서 무력 | 라이브 프레임 source_sequence = 창 키(position·base frame·version·situation·action·reason) |
| S2 | safety | accepted(§3-J) | mark 스트림이 배달되는 호스트에선 진짜 스트림 mark 를 mid 가 매 틱 덮어씀 | 기존 mark 출처가 `STREAM_SOURCE_NAME` 이면 오버레이 금지 · 오버레이 산출 mark 는 `STREAM_QUOTE_MID_SOURCE_NAME` 으로 출처 분리 |
| S2 | quant | accepted | `_lifecycle_pending(exclude_frame_id)` 가 라이브 id 리터럴 비교 → 직전 5s 틱이 "prior" 로 복원(결정 불변, 텔레메트리 ~9× 오염) | 저널 비교를 base frame 단위로(`decision_journal`) — 한 파일이 "라이브 프레임 = 새 창?" 에 두 답을 하던 것 통일 |
| S2 | quant | accepted(§3-J) | `structure_direction` EMA 20/50 상수 vs 무기 진입 EMA 다이얼 — 재튠 시 P1 이 다른 스택을 판정 | 드리프트락 테스트(A5/BM1/A6 manifest EMA = 20/50 · A5 분리 다이얼 = config) |
| S2 | quant | **uncertain → defer** | `LIQUIDATION_IMMINENT` 가 mid 로 판정(거래소는 mark). 청산버퍼 1% 대비 basis 수 bps → 결정 영향 미미, 방향 보수적이나 보장 아님 | 미조치(명시 결정) — 재기동 후 basis 실측(§4 census) 뒤 필요 시 기저 mark 판정으로 분리 |
| S2 | quant | uncertain → measure | MFE 원장이 3기저(스캔 mark·quote mid·확정봉 극값) 혼합, peak 별 출처 없음; basis 크기 "한 자릿수 bps" 는 **미측정 주장**(U-1) | census 로그에 `quote-vs-mark median bps` 계측 추가(측정 먼저, 0-A). peak 출처 컬럼은 후속 |
| S2 | quant | accepted(완화) | excursion 극값 통계(MAE·giveback)가 표본 밀도 9× 로 레벨 이동 | 위 HOLD 창당 1회 저널로 밀도 종전 복원 → 대부분 완화; `excursion_sample_count` 층화는 후속 |
| S2 | safety | uncertain → measure | 무효화 mark-폴백(확정봉 미가용 시)이 5s mid 샘플로 9× 민감 | 라이브에서 H1/M15 봉 상존 → 폴백 도달 희귀. 재기동 후 `structural_invalidation` × `invalidation_closed_confirmed None` census |
| S3 | 양쪽 | accepted | 메모 타입 주석 · getattr 테스트 더블 흔적 · 무오버레이 시 새 매핑 객체 · 두 포지션 같은 심볼이 다른 호가 이벤트 판정 | 전부 반영(틱당 심볼 1회 오버레이 캐시 포함) |
| 기각(양 렌즈 확인) | | | watermark<event 백데이트 · 미admitted 봉 admit · 9× 결정행이 shrinkage n 부풀림(n = 포지션 수) · 진입 dedup(intent_id=scenario/leg/revision) · `~live:` 와 hex frame id 충돌 · F7 타임라인 분열 · funding accrual 에 mid 유입 · BM1/A6 라벨 비대칭 | — |

**S3-2 정직 기록**: `disqualifier.v2→v3` + payload 키 추가로 기존 저장 컨텍스트의 semantic replay 는 `UNSUPPORTED`(버전 범프의 확립된 패턴 — 과거 코호트 replay 상실).

## 3-c. 마감 probe 가 드러낸 관제 CLI 결함 → 수정 (2026-09-05 21:28~21:48 KST)

**증상**(실측 21:28): `./ctl bot status` 가 `bot: ❌ 미가동` + `▶ 종합: 🚨 봇이 일하고 있지 않습니다.` 를 찍는데, **같은 출력**에
`runtime.lock PID 기록: 3112 (flock 점유 중 · PID 생존)` · `관측 하트비트: ✅ 8초 전` · 로그 45s 간격 갱신(scan 646→647)이 있었다.
(CLAUDE.md §5-OPS 의 `./ctl all status` 는 존재하지 않는 타깃 — argparse `choices=["bot"]` — 이라 그 줄도 정정.)

**Root cause**(코드·실행으로 확인): 래퍼 `ctl` 이 `exec python3` = 시스템 Python312 → `import psutil` 실패(`ModuleNotFoundError`) →
`_ps_lines()` 가 `except Exception: pass` 로 삼킨 뒤 Windows 분기에서 **빈 목록** 반환 → `find_processes("bot")` 0건 → 거짓 "미가동".
같은 조건에서 `stop` 은 "종료할 프로세스 없음"(봇 생존)인데 자동매매 의사 플래그는 **먼저** OFF 로 기록되고, `restart` 는
stop no-op → start → `runtime.lock 을 PID 3112 이 잡고 있습니다` rc 1 → **승인 뒤 재기동 절차 자체가 이 호스트에서 불가능한 상태**였다.
venv 인터프리터(`.venv-win`, psutil 7.2.2)로 직접 호출하면 `find_processes → [PID 3112 proofs=cwd+lock]` 정상 — 09-05 오전 세션은
이 경로(`.venv-win/Scripts/python scripts/ops/crypto_ctl.py bot status`)를 썼기 때문에 결함이 드러나지 않았다(핸드오프 §probe).
부수 실측: `Win32_Process` 로 보면 봇은 부모 47384(`.venv-win\Scripts\python.exe` 런처) + 자식 3112(기저 Python312) 쌍이고 lock 은 자식이 잡음
(`_collapse_parent_child_matches` 가 이미 처리하는 형태 — 스폰 경로는 정상).

**영구 해결**: ① `ctl` 래퍼 = 프로젝트 venv 인터프리터 우선(`.venv-win/Scripts/python.exe` → `.venv/bin/python` → `.venv/Scripts/python.exe`
→ `python3`, `python_bin()` 과 같은 후보 순서) ② `scripts/ops/crypto_ctl.py`: `ProcessEnumerationUnavailable` + `process_enumeration_check()` —
Windows 에서 psutil 부재·고장은 빈 목록이 아니라 typed 예외(`_ps_lines` 방어선 2 포함); `dispatch` 가 **어떤 판정·상태 변경보다 먼저**
검사해 `⛔ 프로세스 열람 불가 … ▶ 종합: 판정 보류(봇 가동 여부 미확인 — 미가동이 아니다).` rc 2 로 멈춘다(§3-O② 조용한 폴백 제거)
③ 배너에 `python=<interpreter>` 표기(어느 인터프리터로 돌았는지 항상 보이게).

**재발 방지 가드**: `tests/test_crypto_ctl_lock.py` +3 — psutil 부재 시 status/stop/restart/start/keepalive **전부 rc 2** · 의사 플래그/spawn/
terminate 호출 0 · 정확 거짓 문구(`❌ 미가동`·`일하고 있지 않습니다`) 부재 / `_ps_lines`·`find_processes` typed 예외 / 래퍼 후보 순서 +
CRLF 0 + `sh -n` 드리프트락. 문서: CLAUDE.md §5-OPS(`./ctl all status`→`./ctl bot status`, 인터프리터 불릿) · `scripts/ops/README.md` 호출 줄.

**검증(실행 인용)**: 첫 실행 `1 failed, 143 passed, 1 skipped` — 실패는 **내 단언**이 보류 문구 "미가동이 아니다" 의 부분문자열 "미가동" 에
걸린 것(동작은 정상) → 단언을 정확 거짓 문구로 교정 → `tests/test_crypto_ctl_lock.py` `22 passed, 1 skipped` · 소비자 3파일
(`test_crypto_ctl_lock`·`test_crypto_desk`·`test_windows_desktop`) **`144 passed, 1 skipped in 19.26s`** · ruff `All checks passed!`.
실행 증명 21:47: `./ctl bot status` → `python=C:\Users\ddolm\orca\crypto\.venv-win\Scripts\python.exe` · `bot: ✅ 실행중 PID 3112 |
uptime 08:23:17 | 소유증명 cwd+lock` · `▶ 종합: ✅ 봇이 살아서 정상 가동 중입니다.` rc 0 / `python3 scripts/ops/crypto_ctl.py bot status` →
`⛔ 프로세스 열람 불가 — 이 인터프리터에는 psutil 이 없어 …` `▶ 종합: 판정 보류(봇 가동 여부 미확인 — 미가동이 아니다).` rc 2.

## 4. 검증 (2026-09-05 21:28 KST 회귀 완료 확인 · 21:48 마감 — 전부 실행 출력 인용)

- **전체 회귀**(라이브 봇과 격리된 `.venv-win`, 캐시 비활성): `.venv-win/Scripts/python -m pytest -p no:cacheprovider tests/auto_trade` →
  **`6417 passed, 1 skipped in 423.12s (0:07:03)`**, EXIT 0, 출력 내 `FAILED|ERROR` 0건. 09-05 오전 기준선 = `6,281 passed, 1 skipped`
  (`session_20260905_full_audit_and_surgery_plan.md` §회귀). 본 슬라이스 신규 테스트 함수 = **57**(수정 파일 43 + 신규
  `tests/auto_trade/observe/test_live_frame.py` 14, 삭제 0 — 파라미터 케이스 미포함).
- **ruff**(`--select F,E9,B,PLE`, 변경 22파일 + ctl 2파일): `All checks passed!`
- **import 검증**(변경 런타임 모듈 13개, `.venv-win`): `imports ok: 13 modules`
- **검수 채널**: 2렌즈 REFUTE(safety-auditor + quant-reviewer, opus, read-only) **S0 = 0** · accepted 전건 반영(§3-b) · deep-review 하니스 =
  Workflow 도구 권한 핸들러 스키마 오류 2회(환경, 미해결) · indie-review = 표준 deepseek-r1 미설치 → gemma4:12b 요약만(finding 0) →
  모델-독립 채널 정직 표기 **`self-reviewed, no cross-model`**.
- **라이브 무영향**: 봇 PID 3112(커밋 `53699f3e` 코드) 가동 지속 — `./ctl bot status` 21:47 KST: uptime 08:23:17 · 하트비트 40초 ·
  kill_entries=0(epoch 27) · 열린 포지션 0 · 스트림 census `book_ticker=5 mark=0 bars=0`(이 호스트 = bookTicker 만 배달, 오버레이 입력 존재).
  **재기동 미실행**(🔒 runtime 시작 = 대표님 승인). 커밋 없음(지시 없음) — 작업 트리 27+4 파일 수정, `git status` 로 대조 완료.

## 5. 남은 것 · 판정 대기

- **봇 재기동 완료(대표님 직접 실행)**: 로그 `crypto_ctl start` 09-05 **22:05:17 KST** 와 **23:51:51 KST** 2회(둘 다
  `.venv-win` 인터프리터). 23:51 재기동 직전 graceful 종료는 기존에 알려진 `RuntimeCleanupError: telegram command desk did not
  stop before the shutdown deadline` traceback 1건으로 끝남(핸드오프 §10 관측과 동일 — 종료 경로 잔여, 신 코드 무관).
  현재 PID 14096, 01:29 KST 실측 uptime 01:37:21 · 하트비트 29초 · kill 0(epoch 27) · 열린 포지션 0. 첫 실측 = §6.
- C-4(라이브 북 소비)·C-5(이벤트 구동 스캔)·C-6(B measured-move 목표) = 후속 슬라이스(§1 표 사유).
- 50%/일 산술: 리스크%×E[R]×건수. 현재 공급(06 도달 0/6.4h)에서는 어떤 다이얼로도 불가 — 이번 슬라이스는 공급
  손실(밴드 이탈 은퇴)과 관리 반응 지연(45s)을 제거하는 구조 수술이며, 효과는 2주 표본 후 측정(§3-N).

## 6. 재기동 후 첫 실측 (22:05:17 → 09-06 01:33 KST, 약 3.5h — 전부 read-only probe, 추정 0)

| 축 | 실측 | 판정 |
|---|---|---|
| 라이브 프레임(watch) | census 206줄, **12,578/12,620 심볼-틱(99.7%)** 이 스트림 호가로 판정 · quote-vs-mark median bps min 0.20 / **p50 1.06** / max 8.91 | S1 배선 작동. basis 는 한 자릿수 bps(U-1 실측 확정 — LIQUIDATION_IMMINENT mid 판정 보류 유지 근거) |
| manage 라이브 프레임 | `manage_decisions` 재기동 후 0행(열린 포지션 0) | 미측정 — 포지션 발생 후 `~live:` 비율 확인 |
| 03 의견 | `scan_dispositions` 활성 810행(관측 52,820) · 발화 407 · abstain 403(`missing_required_evidence` 231 · `regime_not_allowed` 172) | — |
| 04 시나리오 | **materialized 109 — 전부 `A6_breakdown_short_swing` XRPUSDT long**(재스캔마다 재물질화, 런타임 store 는 1건 `scenario-cc2b22c4…` leg1 **armed**, rev 2, 01:30 KST) · reject 298 전부 `passive_observe`(RF6 ETH short — PASSIVE 로스터) | 공급 = 1 레그 |
| 05 진입 | `watch tick: 1 emission(s) held by quarter-boundary cooloff` **4회**(23:15:00 · 23:30:00 · 23:45:00 · 23:45:05 KST — 전부 봉경계 첫 10초) → 그 뒤 **인텐트 0 · `band_drift_expired` 0** | 트리거가 봉경계 첫 10초에만 서고 쿨오프(10s) 뒤 재평가에서 서지 않음 — **원인 미확인(가설: 확정봉 트리거가 봉 마감 순간에만 참)**. 다음 수술 후보 1순위 |
| 06 도달 | `risk_decisions` 재기동 후 **0** (최신 09:47 KST) | 공급 병목은 05 트리거×쿨오프 상호작용으로 이동 |
| 오류 | ERROR 2건 = `macro_collector: DGS10 feed DEAD`(기존, 시간당) · WARNING `portfolio_reducer` watermark 역행 20건(0.02~0.2s, 자기 표기 "lane/clock ordering artifact") · 신 코드 예외 0 | 신 코드 무결 |

**해석(§3-N)**: 라이브 프레임은 설계대로 작동하지만 이 3.5h 표본에선 06 도달을 만들지 못했다 — 트리거 자체가 봉경계 첫 10초에만
서기 때문에 쿨오프가 그 4번을 전부 보류했다(코드 주석은 "봉경계 첫 초에만 존재하는 진입은 불리한 체결이라 건너뛰는 것이 의도" —
2026-08-04 codex 판정). **A6 확정봉 트리거 + 10s 쿨오프의 상호작용이 공급을 0 으로 만드는지**는 다음 세션이 트리거 assessment
로그(INFO 없음 — census 추가 필요)로 확정해야 한다. 효과 판정은 여전히 2주 표본 후.

## 7. /loop 1회차 — "05 트리거×쿨오프" 수술: 원인 확정 → 관측 구멍 봉합 (09-06 01:35~02:40 KST)

**원인 확정(코드·데이터, 추정 0)**: 쿨오프가 아니다. 유일한 armed 레그(`scenario-cc2b22c4…` A6 XRPUSDT long, 01:15 생성·01:30 armed)는
매 5s 틱 트리거가 **확정**되었고, `app/watch.py` 2단계(phase-1 hold → phase-2 `opportunity_gate.admit`)에서 **`market_view:not_selected`**
로 매 틱 보류되었다. 시장관(대표님 09-05 채택 V-3: bias neutral → long=[BTC, RS 1위], short=[BTC, RS 최하])의 재기동 후 유니버스는
`long=['BNBUSDT','BTCUSDT']`/`['BTCUSDT','ETHUSDT']` · `short=['BTCUSDT','XRPUSDT']`(로그 92줄 전수) — XRP **long** 은 정의상 밖.
쿨오프 hold 4회는 같은 레그가 봉경계 첫 10초에 걸린 것일 뿐(그 뒤 틱들은 게이트가 보류). **게이트는 설계대로 동작**했다 — 문제는
그 보류가 **어느 표면에도 남지 않은 것**: ① gate 의 `not_selected` 분기는 조립 전 `continue` 라 요약 로그(`if not candidates` 뒤)에 닿지
않음(E-5 outbox 기각과 같은 클래스, 코드만 다름) ② `ticks.py` watch 요약은 `quarter_boundary_cooloff` 만 로그 ③ durable 원장 부재 —
`daily_self_review.py` 가 이미 "05 후보별 defer 는 인메모리라 미기록"으로 명시해 둔 바로 그 구멍. 3.5h 동안 로그 0줄·원장 0행.

**교정(관측 클래스 전수 — 선별 규칙·쿨오프 정책은 불변)**:
- `learn/watch_disposition.py`(신규): `LegDisposition`(시나리오·레그·심볼·무기·side·stage∈{watch,gate}·code) +
  `SqliteWatchDispositionStore` — `watch_dispositions.sqlite3`, (UTC 시간버킷, 시나리오, 레그, 단계, 코드) 키 upsert(count 누적·first/last).
  시간버킷은 KST 일 경계(15:00Z)에 정렬.
- `app/watch.py`: `WatchTickReport.leg_defers` — phase-1 DEFER(쿨오프·mark_stale·confirmation_no_longer_valid…)·reverse_snapshot·phase-2
  게이트 보류를 **레그 단위**로 보고(`defer_codes` 는 유지).
- `app/ticks.py`: `_record_watch_dispositions` — 틱마다 durable 기록(fail-soft: 예외는 래치된 WARNING 1줄, 다음 성공 시 해제) + **60s
  census** `watch tick: intent verdict(s) held by the opportunity gate (last 60s): market_view:not_selected=12 …`.
- `app/opportunity_gate.py`: `not_selected` 집합이 바뀔 때 1줄(E-5 래치) — `opportunity gate: N scenario(s) deferred — outside market
  view[rev] universe (long=… short=…): XRPUSDT/long A6_… scenario-…`.
- `app/bootstrap.py`: 스토어 fail-soft 조립 + `RuntimeTicks(watch_disposition_store=…)` + assembly 필드/close.
- `scripts/analysis/daily_self_review.py`: `candidate_defer_counts` 를 원장에서 읽음(gate_holds·watch_defers·held_candidates top 8;
  파일 부재 = "없음 — census 코드 이전 가동분, 0건이 아니다") · 요약 줄 · `next_adjustments` 규칙 "not_selected 보류 > 0 ∧ 06 진입 판정 0
  → 대표님 판정 후보(규칙 자동 변경 없음)".

**검증(실행 인용)**: 표적 6파일 `109 passed` · ruff 12파일 `All checks passed!` · import ok. 신규 테스트: 스토어 8 · watch 리포트 2(확장) ·
gate 래치 2 · ticks census 5(프로덕션 호출 지점 포함) · bootstrap 배선 1(확장) · 리포트 3. 전체 회귀는 백그라운드 실행 → §7-b.

**대표님 판정 사항(코드로 바꾸지 않음)**: 현재 3.5h 표본에서 03/04 가 만든 셋업은 XRP long 하나뿐이고 시장관은 그것을 정의상 배제한다.
선택지 = ⓐ 규칙 유지(공급은 선별 심볼 위 무기 발화에 달림 — 추가 수술 = BTC/BNB/ETH 에서 무기가 왜 안 서나: abstain
`missing_required_evidence` 231·`regime_not_allowed` 172) ⓑ 유니버스 확대(롱 = BTC + RS 상위 2) ⓒ 비선별 심볼은 차단이 아니라 사이즈
축소(§3-O④ — 이진 게이트 대신 소프트 다이얼). 제 추천 = **ⓐ 유지 + 다음 수술을 03/04 공급(선별 심볼 위)으로** — 09-04 −6% 의 뿌리가
"RS 최하위 알트 롱" 이었고 규칙은 그 재발을 막고 있다(§3-N: 3.5h 표본으로 규칙을 바꾸지 않는다). 재기동 후 census 가 쌓이면 리포트가 그
숫자를 낸다.

**§7-b 전체 회귀(02:44 KST 완료, 라이브 봇과 격리된 `.venv-win`)**: `pytest -p no:cacheprovider tests/auto_trade tests/test_daily_self_review.py tests/test_crypto_ctl_lock.py`
→ **`6481 passed, 2 skipped in 342.03s (0:05:42)`**, EXIT 0, `FAILED|ERROR` 0건(skip 2 = 기존 1 + ctl POSIX fcntl 테스트 Windows skip).

## 8. /loop 1회차(계속) — 종료 경로 잔여(텔레그램 데스크 stop 타임아웃) 근본원인 → 수정 · 로그 위생 2건 판정 (09-06 02:45~03:00 KST)

**증상**: graceful 종료마다 `RuntimeCleanupError: … TimeoutError: telegram command desk did not stop before the shutdown deadline`
traceback + `runtime phase -> failed`(09-05 23:51 재기동 실측: `stopping` 14:51:33.295Z → `failed` 14:51:48.309Z = **정확히 15.0s**).

**Root cause(코드)**: `app/worker_group.AppWorkerGroup.stop` 은 하나의 종료 예산 `_SHUTDOWN_DEADLINE_SECONDS = 15.0` 을 supervisor →
executor quiescence → 스트림 수집기 → force-order 수집기 → **데스크 순으로 잔여분**을 넘기고, `TelegramCommandDesk.stop(join_timeout)` 은
스레드가 살아 있으면 raise 한다(의도된 loud failure). 그런데 데스크 스레드는 `getUpdates` 롱폴 안에서 **서버 보류 25s(`poll_timeout_seconds`) ·
클라이언트 상한 35s(`request_timeout_seconds`)** 로 블록되고 `request_stop()` 은 진행 중 요청을 끊지 못한다 → 조용한 채팅에서는 진행 중 폴이
15s 예산 안에 돌아올 수 없어 **재기동마다 구조적으로 실패**. 데스크 종료 자체가 아니라 롱폴 창과 종료 예산의 계약 불일치.

**영구 해결**: `infra/telegram_desk.poll_timeouts_for_shutdown_budget(budget)` — HTTP 타임아웃 = budget − 3s(12s), 롱폴 보류 = HTTP − 4s(8s;
Telegram 계약: HTTP 타임아웃 > 보류). 클래스 기본값도 이 유도값(25/35 → 8/12) · `build_telegram_desk_from_env(shutdown_deadline_seconds=…)` 가
`worker_group.SHUTDOWN_DEADLINE_SECONDS`(공개 별칭 신설)를 bootstrap 에서 받아 유도 → **한 예산, 한 출처**. `__init__` 이 `request > poll` 을
검증(보류가 요청보다 길면 매 조용한 폴이 잘려 죽은 피드처럼 보임). 예산이 너무 작아 HTTP 상한이 예산 안에 못 들면 loud ValueError.
데스크의 `stop()` loud-failure 계약은 유지(진짜 hang 은 여전히 드러남).

**재발 방지 가드(`tests/auto_trade/infra/test_telegram_desk.py` +5)**: 유도값 (8, 12) · 드리프트락 `DEFAULT_SHUTDOWN_BUDGET_SECONDS ==
worker_group.SHUTDOWN_DEADLINE_SECONDS` · env 빌더가 예산을 상속 · `request <= poll` 거부 · **진행 중 폴이 예산 안에 풀리는 실행 테스트**(HTTP
0.3s < join 1.5s → stop 성공) · **09-05 실패 재현**(보류 2s > join 0.2s → TimeoutError). 표적 `test_telegram_desk + test_bootstrap_runtime +
test_executor_quiescence` → **`47 passed`** · ruff clean. 전체 회귀 → §8-b.

**로그 위생 판정(코드·로그 대조, 변경 없음)**:
- `macro feeds DEAD … DGS10` 시간당 ERROR: `_fred_field` 가 `MacroFetchError` 에만 DEAD 를 매기고 실제 원인은 **FRED API `HTTP 500`**(15:00·16:00·
  17:00Z 3회; 전 로그 DGS10 DEAD 22회 · VIXCLS DEAD 15회 = 두 시리즈 모두 간헐 → 시리즈별 요청 결함 아닌 **외부 피드 장애**). "feed down, not
  market closed" 분류는 정확 — 코드 변경 0(via-negativa). 잔여 위험 = 외부.
- `portfolio_reducer` watermark 역행 WARNING 20건(0.016~0.204s): 같은 risk day 안의 lane/clock 순서 artifact 를 **의도적으로 허용**하고 경고만
  남기는 코드(주석: "수치 2차 한계는 추측이라 두지 않는다"). 설계된 관측 — 변경 0.

**§8-b 전체 회귀(03:05 KST 완료)**: `pytest -p no:cacheprovider tests/auto_trade tests/test_daily_self_review.py tests/test_crypto_ctl_lock.py` →
**`6486 passed, 2 skipped in 312.23s (0:05:12)`**, EXIT 0, `FAILED|ERROR` 0건.

## 9. /loop 1회차(계속) — 3차 이월 큐 ①②: κ 정규화 분모 + giveback 자체 k (09-06 03:15~04:04 KST)

**출발(09-05 감사 S2-4/5, "계수 실효 가중 승격 전 필수")**: `manage/charter` 의 `kind_mult × kappa_scale` 곱이 κ 를 이중계상(셀 give-back 분위수가 코호트 평균
`g(κ)` 를 이미 품음 → 임시로 곱을 [0.6,1.6] 클램프) · k 가 net_r 프록시로 측정돼 giveback 계수에 전용(라벨만 정직화).

**구현**: ① `manage/charter.kappa_scale_for(κ)` 단일 정의(charter 출생 적용 + census 재유도) + `KAPPA_SCALE_SIGNATURE`(census code digest 에 결속) ②
`learn/exit_review._record_excursion(records=…)` 가 결정 저널의 출생 `charter_kappa`(불변, COALESCE first-write-wins) 로 `kappa_scale` 을 excursion 행에 기록(부재 =
레거시, INFO 로그 · 유도 실패 = WARNING) ③ `learn/excursion_stats`: `PositionExcursion.kappa_scale`·`peak_giveback_norm_r`, 계수에 `peak_giveback_norm_q75_r`·
`normalized_sample_count`·`normalized_n_eff`, 스키마 제자리 마이그레이션(IMMEDIATE 트랜잭션·duplicate column 허용), k 를 **정규화 give-back** 위에서 측정(레거시 행
제외, 프록시 없음), 계수 identity(`data_digest`)에 각 행 κ + 전역 k 결속, `record()` 는 κ 부재 행 1회 백필·상이 κ 는 conflict ④ `giveback_mult_raw` = 정규화 q75 / book ⑤
**`coefficient_evidence()`** 한 지점: h_raw(정규화 q75) · n = floor(`normalized_n_eff`) · k = max(측정 k, `GIVEBACK_K_FLOOR_UNTIL_PROMOTION`=150) → `app/entry_execution`
소비자는 이 함수만 호출 ⑥ `learn/calibration.derive_shrinkage_k(cell_samples)` 양 중립화 ⑦ 데스크 `excursion_census_payload` 가 정규화 컬럼을 표시(미마이그레이션
원장은 None) · note 정직화.

**2렌즈 REFUTE(safety-auditor + quant-reviewer, opus, read-only) — S0 0, 산술 제가 재계산해 채택**:

| 판정 | 내용 | 조치 |
|---|---|---|
| S1 accepted(양 렌즈) | give-back 위에서 잰 k 는 셀 내 분산↓·셀 간 차이↑ 로 **붕괴**(픽스처 EPV 0.04/VHM 0.487 → k 0.082; quant 예 k 6e-4) → n=2~3 에 가중 0.97 = 두세 표본으로 cap 이 클램프 끝(−40%)까지 — 문서의 가드(1) "k≈150" 은 net_r 성질이라 소멸 | 소비자 k 하한 = calibration 의 **문서화된 보수 하한 150**(새 상수 아님, 드리프트락 테스트) → 라이브 가중은 변경 전과 동일(n/(n+150)), 측정 k 는 정직 저장·표시. 하한 해제 = 대표님 승격 판정. 가드 도달가능성 테스트(k 0.082·하한 후 가중 3/153) |
| S1 accepted(양 렌즈) | 신뢰도 n(`n_eff`, 셀 전체 행)과 분위수(κ 보유 행만) 코호트 불일치 — 레거시 20 + 신규 2 행이면 2표본 분위수에 22 의 가중; `normalized_sample_count` 는 소비자 0(생산자만) | `normalized_n_eff`(정규화 행의 n_eff) 신설·소비자가 그것만 사용(테스트: n=2, not 22) |
| S2 accepted | "κ 를 정확히 한 번" 은 κ∈[1.25,3.33] 에서만 참 — 노이즈 하한 0.5/κ 가 cap 을 지배하는 정책-하한 코호트(κ<0.625, 헤더 자기 기록 71%) 는 잔차 1/κ(κ=0.4: 0.78 vs 0.25, 3.1배) · 절단점도 비균일 | 주석·docstring 에 잔차와 정확 분모(포지션 자신의 `giveback_cap_r/book`, 저널 미탑재 → 후속) 명시. 계수 지배 가중 승격 금지(Tobit/KM 절단 보정 전) |
| S2 accepted | k 는 전 셀 공통인데 계수 PK 가 셀 행만 결속 → 셀 A 는 k None 으로 영구 동결 | `data_digest` 에 각 행 κ + 전역 k 결속(테스트: 셀 B 도착 시 셀 A 재기록·동일 입력은 no-op) |
| S2 accepted | `content()` 가 κ 를 제외 → conflict 탐지·계수 identity 가 κ 에 맹목 · κ 정의(charter 상수)가 어떤 digest 에도 미결속 | `KAPPA_SCALE_SIGNATURE` → code digest · `record()` κ 백필/충돌 · `data_digest` 에 κ |
| S2 accepted | 데스크 note "k 는 net_r 프록시"·raw q75 표시, docstring 3곳 구식 | 전수 갱신 |
| S3 accepted | `records=()` 기본값+`getattr` 무음 폴백 · 마이그레이션 check-then-ALTER 비트랜잭션 | 필수 인자·직접 속성·로그 · IMMEDIATE 트랜잭션 + duplicate 허용 |
| 기각(양 렌즈) | PIT 누수(κ 는 출생 사실·available/visible 이중 필터) · div0(κ≥0.6) · type-7 분위수 기대값 · None 폴백이 프록시보다 나쁘다 | — |
| uncertain(quant) | 정규화 후 계수의 부호(완화/축소)가 셀의 κ 구성으로 결정될 가능성 | 실 census 분포 측정 후 판정(현재 라이브 `position_excursions` 1행·계수 0행 — 측정 불가) |

**변경 전 대비 라이브 효과**: 하한 150 으로 가중이 동일하므로 **지금 라이브 관리 임계는 변경 전과 byte 수준으로 같다**(계수 0행). 바뀐 것은 정직성(κ 이중계상 제거·같은
양의 k·같은 코호트 n)과 승격 게이트의 명시성. 잔여 = 정확 분모(저널 `charter_giveback_cap_r`) · 절단 보정 · 승격 판정(대표님).

**검증**: 표적 learn·charter·entry_execution·desk **384 passed** · ruff: 변경 파일 clean(단 `app/entry_execution.py` 1426·1451행 기존 B904 2건은 제 편집 밖 except 절 —
미수정, 기록) · 훅 경고 desk_data 3025·4696행 = 08-03/04 기존 공개 spot 가격 GET URL(허용 공개 데이터, 미변경). 전체 회귀 → §9-b.

**§9-b 전체 회귀(04:08 KST 완료)**: `pytest -p no:cacheprovider tests/auto_trade tests/test_daily_self_review.py tests/test_crypto_ctl_lock.py tests/test_crypto_desk.py`
→ **`6596 passed, 2 skipped in 314.53s (0:05:14)`**, EXIT 0, `FAILED|ERROR` 0건(데스크 테스트 포함으로 §8-b 보다 분모 증가).

## 10. /loop 1회차(계속) — 3차 이월 ③ RS 초과수익 분모: "원장 두 서열 비교" 를 가능하게 하는 측정-먼저 (09-06 04:10~04:16 KST)

**판정**: 감사 S2-1(RS 분모 = 자기 총변동성 → 알트 전부 BTC 추종 시 변동성 정렬로 붕괴)의 처방은 "`market_view_json` 원장으로 두 서열을 비교한 뒤 교체".
실측: 원장 8,062행의 `market_view_json` 은 **`rs_rank`(최종 서열)만** 담고 심볼별 입력(수익률·gk_vol)이 없어 대안 서열을 오프라인에서 계산할 수 없다 →
비교는 지금 불가(가설을 판정할 데이터 부재). 규칙 교체 없이 **입력을 내구 기록**하는 것이 이 항목의 정직한 다음 단계다.

**구현**: `observe/market_view.MarketView.rs_inputs`(기본 빈 매핑) — `build_market_view` 가 `MarketViewInput` 에서 **추출만**(재유도 0): 앵커 수익률(호라이즌별),
심볼별 `returns`·`gk_vol`·`h1_close_time`(정렬 좌표) — **제외된 심볼도 기록**(정렬 불일치·결측이 연구의 관심). `payload()` 에 `rs_inputs` 키 추가 → `observation_snapshots
.market_view_json` 에 틱마다 저장(스캔 45s, ~300B/행). `digest` 는 payload 전체라 서열이 같아도 입력이 다르면 다른 view. 소비자(데스크 `market_view_payload` ·
일일 리포트 `market_view_section`)는 `.get()` 기반이라 새 키 무영향(실코드 확인). 테스트 +2(추출 정합·JSON 왕복·제외 심볼 기록·빈 입력).
표적 `test_market_view + test_arbiter_universe + daily_self_review + crypto_desk` **180 passed** · ruff clean.

**후속(데이터 축적 후)**: 저장된 `rs_inputs` 의 초과수익 시계열로 초과수익 변동성 분모 서열을 계산해 `rs_rank` 와 대조(순서 상관·상위/최하 일치율) → 교체 판정.
규칙·선별은 불변(대표님 유니버스 판정 ⓐ/ⓑ/ⓒ 와 별개).

**§10-b 전체 회귀(04:22 KST 완료)**: `pytest -p no:cacheprovider tests/auto_trade tests/test_daily_self_review.py tests/test_crypto_ctl_lock.py tests/test_crypto_desk.py`
→ **`6598 passed, 2 skipped in 342.45s (0:05:42)`**, EXIT 0, `FAILED|ERROR` 0건.

## 11. /loop 1회차(계속) — 검수 보류분 ③ 무효화 mark-폴백 census (09-06 04:22~04:28 KST)

**근거(§3-b 보류 항목)**: 라이브 프레임 뒤 무효화의 mark 폴백(확정봉 미가용 시 `closed_confirmed:None`)은 5s 호가 mid 표본이라 민감도가 9배 — "재기동 후
census 로 확인" 이 처방이었다. 실코드: classifier 가 STRUCTURAL_INVALIDATION 발화 시 `closed_confirmed:<True|False|None>` 을 evidence 로 `_emit` 하고, 그 사실은
`decision_contexts.context_json` 의 `firing_facts[].evidence_refs` 에 내구 저장된다(라이브 400행 실측으로 키·형태 확인; 최근 400행에 구조 무효화 발화 0).

**구현**: `daily_self_review._policy_version_cohort` 가 이미 그 날의 컨텍스트를 전부 펼치므로 같은 패스에서 `structural_invalidation` 발화 사실의 기저를 셈 →
`manage.policy_versions.invalidation_basis = {structural_invalidation_facts, by_basis[mark_fallback|closed_bar_confirmed|closed_bar_inside], mark_fallback_rate(0/0=None)}`.
추가 I/O 0. 테스트 +2(폴백 2·확정 1·타 상황 미집계 · 발화 0 = 빈 census, None 비율). `test_daily_self_review + test_crypto_desk` 전부 통과 · ruff clean.
봇 코드 무변경(리포트만) — 재기동 불필요, 다음 00:05 KST 리포트부터 반영.

## 12. /loop 종료 정리 (09-06 04:31 KST) — 이 루프가 남긴 것 · 대표님 판정 목록 · 측정 계획

**커밋 7건(브랜치 `feature/f-axis-flesh`, push 미실행 — 지시 없음)**: `9e24f25f` ctl 거짓 미가동 · `999b0ef7` 라이브 결정 프레임+HTF disqualifier ·
`50d3b9f5` 05 보류 census · `cb715f09` 데스크 종료 예산 · `70db7ce2` κ 정규화 분모+giveback k · `ccfbe526` RS 입력 기록 · `18abcf20` 무효화 mark-폴백 census.
**라이브 봇은 아직 PID 14096(23:51 재기동, 커밋 `999b0ef7` 이전 작업 트리 = 라이브 프레임+HTF 코드)** — 이후 6 커밋(census·데스크 종료·κ·RS 입력)은 **재기동 시 반영**.

**루프가 확정한 사실(전부 실측)**: ① 재기동 후 05 공급 병목 = 쿨오프 아님, opportunity gate `market_view:not_selected`(대표님 V-3 유니버스가 유일 셋업 XRP long 을
정의상 배제) — 3.5h 무음 보류가 로그 0줄·원장 0행이던 관측 구멍 봉합 ② 재기동마다 나던 RuntimeCleanupError = 데스크 롱폴 25/35s vs 종료 예산 15s 계약 불일치 →
예산에서 유도 ③ κ 이중계상 제거 + give-back 위 k 는 붕괴(0.082) → 승격 전 k 하한 150 으로 라이브 가중 불변 ④ RS 분모 비교는 원장에 입력이 없어 불가 → 입력 기록 시작
⑤ 결함 B(틱 TimeoutError) 재기동 후 6.5h 0건 — 감시 유지 ⑥ DGS10 DEAD = FRED HTTP 500 외부 · portfolio_reducer 역행 = 설계된 허용.

**대표님 판정 목록(제가 못 하는 이유 = 정책·제품 방향·runtime 시작)**:
1. **재기동** `./ctl bot restart` — census·데스크 종료 수정·κ 계수·RS 입력 기록이 라이브에 반영되려면 필요(runtime 시작 = 승인 사항).
2. **유니버스 규칙** ⓐ 유지(추천) / ⓑ 롱 = BTC + RS 상위 2 / ⓒ 비선별 심볼 사이즈 축소(소프트 다이얼) — 현재 3.5h 표본에선 03/04 셋업이 XRP long 하나라 규칙이
   공급 전부를 막았음. ⓐ 유지 시 다음 수술 = 선별 심볼(BTC/BNB/ETH) 위 03/04 공급(abstain `missing_required_evidence` 231·`regime_not_allowed` 172).
3. **관리 계수 승격**: `GIVEBACK_K_FLOOR_UNTIL_PROMOTION`(150) 해제 여부 — 정규화 행 축적·실측 k 확인 뒤.
4. **push 여부** · **indie-review 모델(deepseek-r1) 설치**(의존성 설치 = 승인).

**측정 계획(재기동 후 일일 리포트 00:05 KST)**: `candidate_defer_counts`(05 보류: gate 코드별·후보별) · `invalidation_basis`(mark 폴백 비율) · 06 도달/deny census ·
`watch live frames` 로그 census(스트림 판정 비율·basis bps) · `management_coefficients` 정규화 행 수·측정 k · `market_view_json.rs_inputs` 축적 → 2주 뒤 두 서열 비교.

**미착수(루프 밖으로 이월, 사유)**: MFE peak 출처 컬럼(effect store 스키마·basis 1 bps 실측으로 우선순위↓) · excursion 밀도 층화(임계 판정 필요) · 정확 κ 분모(저널
`charter_giveback_cap_r`) · C-4 라이브 북 소비(분포 측정 먼저) · C-5 이벤트 구동 스캔 · C-6 B measured-move(기하 정책급 = 대표님) · P2-D0/I10a · O6 · M7 · D1(다중 세션 규모).

## 13. 2차 재기동(09-06 09:34:42 KST, PID 31716 — 대표님 직접) 후 실측 + 05 공급 깔때기 census 커밋 (09-06 09:40~10:45 KST)

**라이브에 올라간 코드** = `678ddc19`(루프 7 커밋 전부: census·데스크 종료 예산·κ 계수·RS 입력 기록 포함). 재기동 후 신 코드 경로 예외 0(`WARNING/ERROR` 정확 토큰 grep — venue silent 2줄만).

**재기동 후 첫 06 통과·체결(2026-09-05 이후 처음, 전부 `execution_order_facts`/`execution_projections`/`shadow_account_positions` 실측, UTC)**:
| 시각 | 심볼·전략 | 체결 | 보호 |
|---|---|---|---|
| 00:45:33 | ETHUSDT A6 long | market 3.354 @ 2485.94 | stop_market 2457.998 → 01:00~01:40 사이 **12회 전진**(2480.92 → 2497.74, `tighten_stop accepted`) · 01:21:23 partial exit 1.815 @ 2492.26 → 잔량 1.539(이 시점 mark 2507.2) |
| 01:00:33 | BNBUSDT L1_fvg_reclaim_day short | market 5.76 @ 767.44 | stop_market 775.96(new) · 관리 = HOLD 연속 |

**06 census(risk_decisions, 최근 7일 08-30~09-06)**: allowed 42 / deny 683. deny 사유(건, 중복 코드 집합 기준): `size_below_economic_floor` 345 · `symbol_position_exists` 132 · `target_reward_under_fee_floor` 55 · `add_below_min_unit` 52 · `liquidation_buffer_unavailable` 52 · `add_rung_reward_under_fee_floor` 25. 재기동 후 06 판정 = allowed 2(ETH·BNB) / deny 0.
→ 06 도달 자체는 살아 있고, 최다 deny 는 **경제 하한**(양자화된 리스크 < `min_size_fraction_of_intent × intended_risk_cash`, `risk/sizing.py`) — 계좌 규모 vs 스캘프 기하의 문제라 다이얼/정책급(대표님 판정 목록에 추가, 아래 §14).

**"manage_decisions 0행" 이상 — 결함 아님(실측으로 해소)**: 10:00 KST 시점 조회에서 재기동 후 저널 0행이었던 것은 ETH 포지션이 `proof_r` 아래(`no_stop_candidate:below_proof`)에 있는 동안 매 틱이 **TIGHTEN_STOP + 지시 없음** = F7 규약(2026-07-26)대로 결정 저널이 아니라 09 증거 원장 `manage.stop_no_effect`(재기동 후 36건: below_proof 27 → floor_no_improvement 5 → no_improvement 4) 에만 기록되기 때문. 스톱이 처음 전진한 01:00:28Z 부터 저널 기록 시작(01:21 KST 현재 42행: ETH tighten_stop 5 · BNB hold 37). **`~live:` 비율(대표님 측정 요청)**: 42행 중 20행(48%) — ETH 5/5 live, BNB 15 live / 22 scan(§14 의 원인).

**05 공급 깔때기 census 커밋 `f3d2e6c8`**: watch 레인이 레그 생애 EVENT(`leg_approached`/`leg_armed`/`intent_emitted`…)와 대기 NOOP 을 같은 `watch_dispositions.sqlite3` 원장(시간버킷×시나리오×레그×stage×code upsert)에 기록하고, 일일 리포트가 `events`/`watch_noops`/`funnel_by_cell`(심볼×전략별 물질화→approached→armed→intent) 을 냄 — 시나리오 행은 reap 되어 "어느 단계에서 멈추나"의 durable 흔적이 없던 구멍. 커밋 전 회귀 실행 출력 **`6603 passed, 2 skipped in 552.37s`**(그 실행의 수집 범위는 출력 인용 그대로 — `tests/` 전체 수집 7,012건 기준 결과는 §14 의 재실행).

## 14. 재기동 후 첫 두 포지션이 드러낸 manage 레인 결함 2건 → 원천 수정 (09-06 10:00~11:1x KST, 전부 실측)

**증상**: `logs/v3_runtime.log` 01:01:33~48Z(10:01 KST) BNB HOLD 결정 `manage-393347…` 에 `manage decision journal DIVERGENCE` ERROR 4줄(5s 간격) + 09 원장 `manage.decision_divergence` 1건.

**근본 원인 ① — 스캔 프레임 재틱은 같은 decision_id 인데 레코드는 같지 않다.** 결정 저널은 "결정 = 프레임의 순수 함수"를 전제로 같은 id 재쓰기를 멱등 no-op 으로 처리하는데, 저널 레코드의 증거 필드 `conviction_delta` / `signal_opposite_expected` / `outlook_conformance` 는 스트림 평면(주문흐름·신호 도착)에서 읽혀 틱마다 드리프트한다(같은 창의 BNB 레코드 2건 실측: −0.4335 vs −0.4398 · 8.811 vs 8.801 · 0.1219 vs 0.1210). 두 번째 쓰기 = `DecisionJournalConflict` → ERROR + 가짜 divergence 이벤트. **클래스는 라이브 프레임 이전부터**: 09 원장 divergence 이벤트 09-02 8 · 09-03 33 · 09-04 9(hold/tighten_stop/add_partial) · 09-06 1. 라이브 프레임은 틱마다 다른 id 를 주고 hold 메모가 접어서 오히려 드물어졌고, 남은 경로 = 한 창 안에서 scan-basis 틱이 **두 번 이상** 나오는 경우(아래 ②).

**근본 원인 ② — manage 레인이 결정 시각보다 늦게 호가를 읽는다.** 같은 분에 watch 레인 census 는 60/60 심볼-틱 live 인데, manage 저널(00:34~01:21Z)은 BNB **scan 22 / live 15**(ETH tighten_stop 5/5 live). 두 레인은 같은 `live_quote_mid`·같은 overlay 를 쓴다. 차이 = 룩어헤드 가드 `live.coherent_watermark <= now` 의 `now`: watch 는 `now` 직후 바로 읽고, manage 는 `now` 를 잡은 뒤 포지션·펀딩 sqlite 읽기와 **앞 포지션의 판정**을 거쳐 읽는다(로그 실측: ETH 결정 01:41:13.340 → BNB 01:41:13.452, **112ms**). 최신 호가의 venue 시각 ≈ 수신 − 편도지연 + 시계차 이고, 이 호스트는 **시계가 거래소보다 +18ms 앞**(`/fapi/v1/time` 5회, RTT 64~109ms), 편도 ~35~55ms, bookTicker 73~440건/s(공개 WS 60s 프로브: BNB 4,390 · ETH 26,629 · BTC 5,891 · SOL 3,953 · XRP 2,791 · **최대 갭 0.20~0.75s**) → `now` 뒤 ~60ms 이상 지나 읽으면 최신 호가가 "결정 시각의 미래"로 판정돼 45s 스냅샷 mark 로 폴백. 두 번째 포지션이 지연을 부담한다. 1.0s 신선도 캡(`LIVE_MID_PREFER_MAX_AGE_SECONDS`)은 원인 아님(최대 갭 <1s, 변경 0). 스트림 재연결·gap 도 아님(로그 01:01:20~55Z 스트림 이벤트 0). *가드 거부 카운트의 직접 계측은 없어 이 메커니즘은 "전 측정과 정합하는 유일한 레인-비대칭 경로"이며, 재기동 후 저널 basis 비율(BNB scan/live)로 사후 검증한다.*

**수정(`app/manage_execution.py`)**:
- ① `_live_hold_key`/`_live_hold_memo` → **`_hold_window_key`/`_hold_window_memo`**: 지시 없는 판정은 프레임 종류와 무관하게 `(창 base_frame, is_live, version, situation, action, reason)` 키로 창당 1회만 저널(scan 1 + live 1 밀도 유지 → `~live:` 비율 census 의미 불변). 값은 **집합**(창이 scan→live→scan 으로 플리커해도 첫 scan 레코드와 재충돌 없음; 창이 바뀌면 옛 키 제거). 효과 있는 결정(directive/ADD/cancel)은 전과 같이 틱마다 저널. `_record_decision` docstring 의 "순수 함수" 주장을 "선출된 결정은 순수, 증거 필드는 아님"으로 정직화.
- ② `_run_once`: `now` 직후 `snapshots` 를 읽고 **전 심볼 라이브 프레임을 먼저 해소**(`_live_tick_cache` 선채움) → 포지션 읽기·펀딩 정산·판정은 그 뒤. 두 레인이 같은 "지금"을 본다.
- 테스트 +3(`test_manage_live_price.py`): 같은 scan 창 재틱에 증거 드리프트 → 저널 1행·divergence 0·ERROR 0, live 는 별도 1행, 이후 scan 재틱도 재충돌 0, 메모 = {scan, live} 2키 / `_hold_window_key` basis 분리·효과 결정 None / 포지션 읽기가 200ms 걸리는 동안 새 호가가 계속 오는 상황에서 **결정 시각의 호가**로 live 판정. 소스만 stash 한 실패-먼저 확인: 결정-시각 테스트 `'snapshot_mark' == 'quote_mid'` 실패, 나머지 2건 속성 부재로 실패 → 복원 후 3건 통과.
- 회귀 교정 1건: `test_context_omitted_retries_emit_one_semantic_missing_event` 는 같은 decision_id 재시도를 같은 창 재틱으로 모델링했는데 이제 메모가 접으므로, 실제 그 경로(재시작/메모 축출 후 재시도)대로 재시도 전 `_hold_window_memo.clear()`.
- ruff(F,E9,B,PLE) clean · `test_manage_execution.py` 109 passed · `test_manage_live_price.py` 24 passed.

**대표님 판정 목록 추가**: 06 최다 deny `size_below_economic_floor`(7일 345/683) — 양자화된 리스크가 의도 리스크의 최소 비율 아래(계좌 규모 vs 스캘프 기하). 사이즈 다이얼(`risk.style_base_r_*`/`target_notional_fraction`) 또는 하한 비율은 정책급이라 제가 정하지 않습니다(§5-TUNE 다이얼로 조정 가능, 재기동 필요).

**전체 회귀(교정 후 재실행, `pytest -q tests` 종료코드 0)**: **7010 passed, 2 skipped, 0 failed**(`-q -q` 로 요약행이 없어 진행 문자 집계; `--collect-only` 합계 7,012 = 7,010+2 로 대조).

## 15. 대표님 일괄 승인("재기동 너가 하고 너 추천대로 전부 승인") → 3차 재기동 · push · 모델 설치 · 03 근접-실패 census (09-06 13:0x~15:xx KST)

**승인 항목의 판정·이행(전부 실측)**:
| 항목 | 추천 | 이행 |
|---|---|---|
| 재기동 | 실행 | `./ctl bot restart` 04:54:05Z(13:54 KST) → PID 27036(venv 런처 5664의 자식) · 부팅 후 WARNING/ERROR 0 · watch 60/60 live · 스트림 5심볼 synced. **종료 시점 열린 포지션 0** — 두 포지션은 재기동 전에 보호 스톱으로 종결(아래) |
| 06 `size_below_economic_floor` 345건 | **다이얼 변경 없음** | 345건 전부 09-03(60)·09-04(285), 09-05 개편 후 **0건**. 바인딩 후보 = `margin_capacity` 159 USDT(총 증거금 상한 0.50 에 포지션이 가득 찬 상태) → 양자화 수량이 먼지 → 하한이 먼지 진입을 막은 정상 동작 |
| 유니버스 규칙 | ⓐ 유지 | 확정(변경 0). 다음 수술 = 선별 심볼 위 03/04 공급(아래 census) |
| 관리 계수 승격(k 하한 150 해제) | 보류 유지 | 정규화 행 축적·실측 k 확인 뒤 |
| push | 실행 | `git push origin feature/f-axis-flesh` 6c025451..3c4df691(53 커밋) |
| indie-review 모델 | `deepseek-r1:7b` 설치 | `ollama pull` 완료(4.7 GB, 디스크 잔여 87 GB) — `scripts/llm/independent_review.py` 기본 provider 가 이 모델 |

**재기동 전 두 포지션의 종결(shadow_account_fills 실측, UTC)**: ETH A6 long — partial 1.815 @ 2492.26(`profit_barrier_rejection`) + 보호 스톱 1.539 @ 2498.83(03:30) = 실현 +$31.32 gross / **+$22.97 net / +0.508R**(수수료 $8.35). BNB L1 short — partial 3.127 @ 765.71 + 보호 스톱 2.633 @ 766.17(03:42) = +$8.79 / **+$4.37 net / +0.165R**. KST 09-06 누계 실현 +$40.11 gross / +$27.34 net(6 체결). 둘 다 스톱이 진입가 안쪽으로 전진한 뒤 찍혀 소폭 익절 — 계좌 누적 실현은 −$421.13(`shadow_account_state`).

**03 공급 census(24h 09-05 05Z~09-06 05Z, `scan_dispositions`, 무기당 19,690 셀-관측)**: 후보를 낸 무기 5/19 — B 374(ETH long 181·SOL 103·XRP 61·BTC 29) · A6 400(XRP 180·SOL 120·ETH 100) · L1 80(BNB short 60·XRP long 20) · RF3 26(ETH short) · S 20(XRP long). **14 무기 = 0 후보**: `missing_required_evidence` 63~100% + `regime_not_allowed` 30~70%(레짐 점유 transition 35% / range 35% / trend 30%). 선언된 관측 요구 미충족(`required_field_missing:*`) = **0건** → 피드 부재가 아니다. 그런데 `missing_required_evidence` ≈ `no_usable_detection`(13,088 vs 12,537) = "탐지기가 보고 아무것도 못 찾음" — 어느 가드(레짐? 봉 수? mean break 없음? bounce leg 부족?)에서 멈췄는지는 원장에 없었다 → 임계 수술의 근거가 없는 상태.

**구현 — 03 근접-실패(near-miss) census**:
- `strategy/detector.py`: `DetectionTrace`(detector 별 **첫** 실패 가드 1개 기록, 코드만) · `DetectionContext.trace`(additive, 기본 None) · `UNINSTRUMENTED_ABSTENTION`.
- `strategy/primitives.py`: `abstain(context, reason)`(기록 후 None 반환 — `return abstain(context, "...")` 한 줄 가드 유지) · 공용 `usable`(data_health/level_book/`regime_not_usable:<r>`/`frame_leads_decision_clock`/`frame_stale`)·`candles`(`candles_insufficient:<tf>`)가 **19무기 전부**에 공통 가드 사유를 공급.
- `strategy/evaluator.py`: 프레임당 trace 1개를 `replace(context, trace=…)`로 부착, detector 별 begin/end, None 반환 detector 의 사유(없으면 `uninstrumented`)를 `combine_detections(detector_abstentions=…)` → `StrategyOpinion.detector_abstentions`(읽기 전용, 발화 detector 와의 동시 기재 거부, opinion_id 불변).
- `app/scan.py` → `ScanDispositionRecord.near_miss` → `learn/scan_disposition.py`: 컬럼 `near_miss_json`(idempotent ALTER, 레거시 NULL = 미계측) — run 확장 시 `{detector: {reason: frames}}` **합산**(압축 run 에서도 n=프레임 수), detector 당 사유 16개 초과는 `_other`, run 정체성(`_same_fact`)엔 불포함.
- `scripts/analysis/daily_self_review.py` `weapons_section`: 무기별 `near_miss`(frames·uninstrumented_frames·top 8) — 컬럼 없으면 그 절만 미계측 표기.
- 무기 이식(패턴 가드 명명): **L1**(`_latest_reclaimed_gap` 이 `no_gap_in_lookback/gap_not_fresh/gap_not_touched/gap_not_reclaimed` 반환) · **A6**(no_mean_break·no_ema_rejection·bounce_leg_too_small·rsi_too_extended·h1_trend_against·h4_not_aligned·no_volume_decay_or_reversal·panic_approach_against·blocked_overlay·…) · **B**(no_accepted_break·acceptance_quality_below_min·volume_ratio_below_min·volume_baseline_*) · **A5**(no_pullback_to_mean·no_breakout_past_pullback_bar·htf_flat·htf_separation_below_min·…). 나머지 15무기는 공통 가드 사유 + 패턴 부재 시 `uninstrumented`(정직 미계측) — 후속 이식 대상.
- 테스트 +22 함수: trace 계약 9(`test_near_miss_trace.py`: 첫 사유·스코프 밖 무시·primitives 사유·evaluator 양측 기록·uninstrumented·요구 게이트 skip 시 빈 맵·컨텍스트 불변·combine 통과·L1 4분류) · 저장소 5(합산·정체성 불포함·NULL 읽기·`_other` 상한·레거시 마이그레이션) · 스캔 레인 3(가드 이름 도달·uninstrumented·발화 셀 0) · 리포트 2(합산·순위 / 컬럼 부재 미계측) · A6 1(가드 6종) · B 2(가드 3종).
- ruff clean. 라이브 DB 리포트 dry-run: 19무기 전부 `near_miss.available=False`(컬럼은 신 코드 첫 기동 때 생성 — 🔒 재기동 시 반영).

**검증(커밋 `69bef305` 직전 실행 출력)**: `pytest tests` **7032 passed, 2 skipped in 306.83s** · ruff clean · 라이브 `scan_dispositions.sqlite3` 복사본에 스토어 오픈 → `near_miss_json` 컬럼 생성 4ms, 레거시 4,825 run 이 빈 맵(미계측)으로 읽힘.

**4차 재기동(05:47Z = 14:47 KST, PID 37760, 종료 시점 포지션 0)으로 census 가동 확인**: 첫 2 스캔 뒤 `near_miss_json` 96행. 계측 무기의 실사유 착륙 — A5 `no_pullback_to_mean` 6 · A6 `h1_trend_against` 6 · B `no_accepted_break` 4 · L1 `gap_not_fresh` 2/`gap_not_touched` 2; 미이식 15무기 = `uninstrumented`(정직 미계측). 부팅 후 신규 WARNING/ERROR 0(DGS10 FRED 502 는 이전 프로세스·외부).

**ACTIVE 로스터 7/7 계측(`accb6b1a`)**: 나머지 활성 무기 BM2·RF3·S 의 패턴 가드도 명명(BM2 no_squeeze/no_band_breakout_with_trend/volume_expansion_below_min… · RF3 crowd_z_below_threshold/crowd_divergence_sign_mismatch/flow_not_flipped/no_reversal_candle… · S no_sweep_reclaim/sweep_volume_or_wick_below_min/reclaim_quality_below_min…). 표적 929 passed · ruff clean. PASSIVE 12무기(`uninstrumented`)는 후속 이식 — 다음 재기동 때 라이브 반영.

## 16. 재기동 자유 루프 — PASSIVE 12무기 가드 명명 이식 → 19/19 계측 + manage 레인 수정 검증 (09-06 23:2x ~ 09-07 00:2x KST, 전부 실측)

**착수 실측(23:28 KST)**: 봇 PID 35828 = **5차 재기동(20:40 KST, capture session `45c5d3ff…`)** — 이 세션에서 ACTIVE 7무기 `uninstrumented` 0 이므로
`accb6b1a`(BM2·RF3·S)는 이미 라이브였다. PASSIVE 12무기는 전부 `uninstrumented`(현 세션 A 1,508 · BM1 2,624 · BM3 2,724 · C1 8,106 · C2 5,496 · L2/L4/RF4/RF6/R 916 ·
L3 1,374 · RF1 1,832 프레임).

**manage 레인 수정(`2caca58d`, 3차 재기동 13:54 KST 반영) 사후 검증 — 대표님 측정 요청**: 수정 후 발생한 포지션 = XRP 숏 2건(05:15Z 진입 → 05:36Z 보호스톱 −$57.10 net/−1.212R ·
07:02Z 진입 → 07:18Z 부분청산 +$8.17 → 09:18Z 보호스톱, 합 −$5.18 net/−0.197R). `manage_decisions` **130행 전부 `mark_basis=quote_mid`**(28/28 · 102/102; 수정 전 BNB 는 scan 22/live 15)
· 로그 `DIVERGENCE` 3차 재기동 이후 **0건**(전체 이력 412건, 마지막 02:27Z = 수정 전) · 09 원장 `manage.decision_divergence` 0건. 클래스 해소로 판정(표본 2 포지션·130행).

**PASSIVE 12무기 이식(`a721e103`)** — opus 일꾼 4명 병렬(3무기씩, 파일 분리로 충돌 0) + lead 최종 검수:
- 264 개 `return None` → 184 곳 `abstain(context, "<code>")` 1:1 치환, 78 곳 bare 유지(strategy_id/`usable`/`candles` 공통 경로 + 헬퍼가 이미 명명한 호출부 + 순수 헬퍼 `_adx`/`_ols`/`_stop_band` 는 호출부 명명).
  헬퍼 4개(`BM1._shape`·`RF1._stop_band`·`RF1._avg_volume`·`R._swing_stop_band`)만 `context` 첫 인자 추가. **가드 순서·병합·임계·반환값 불변.**
- lead 검수(diff 기계 감사): 비기계적 변경 = import·헬퍼 시그니처·주석뿐. 코드 126개 전부 snake_case·값 없음. 어휘 통일 1건(C2 `insufficient_pivots`→`pivots_insufficient`).
  판정 2건: 헬퍼측/호출측 명명 혼재 허용(trace 는 detector 스코프라 census 동일) · R 의 한 가드 안 조건부 2코드(`gamma_pin_fact_missing|unusable` · `time_to_expiry_below_min|above_max`) 채택(다이얼이 다름).
- 가드 도달가능성 테스트 +13 함수(무기당 ≥1, 실제 픽스처로 ≥2 코드 도달·첫 사유 승리).
- 검수 메모(코드 불변, census 해석 시 주의): ① 일꾼 주장 "`atr_unavailable` 이 `candles` 하한으로 영구 0(C1·L2·L4)" 은 **기각** — `observe/indicators.wilder_atr` 는 봉 수 부족뿐 아니라 평활 ATR 이 유한·양수가 아닐 때(무변동 창)도 None 을 반환하므로 도달 가능(1차 출처 확인, §16-b 에서 분리 코드로 정직화) ② 병합 가드의 복합 코드
  (`indicators_unavailable`(L4·RF1)·`adx_below_min`(C2)·`h1_trend_too_strong`(RF6)·`adx_above_max`(RF1: ADX None=평탄 테이프도 "추세" 로 셈)·`apex_missing_or_out_of_horizon`(C1)·
  `no_pullback_reclaim`(A: SWING 레벨 부재 vs 미터치 미분리)·`no_trendline_bounce`(L3: 3개 continue 분기 합산)) → census 물량이 실제로 실리면 분리 ③ C2 `_common` 의 `blocked_overlay`/`adx_below_min` 은
  4 detector 에 각각 기록(무기 프레임 대비 4×) + `_BLOCKED_OVERLAYS = 전체` 라 지배 가능 ④ C1/C2 롱·숏 거울의 가드 비대칭(measured_move/height) 은 설계 잔재 — 카운트 차이를 버그로 읽지 말 것.
- ruff 동일 설정 HEAD 78 = 작업트리 78(신규 0). 전체 회귀 = 아래 §16-b.

**6차 재기동(15:09:16Z = 09-07 00:09 KST, PID 36000, 종료 시점 포지션 0)** → 첫 스캔 `near_miss_json` 96행: **18무기 실사유 착륙·`uninstrumented` 0**(S 는 첫 스캔에 행 없음 — 레짐 게이트 선차단, 결함 아님).
착륙 예: A `no_trend_alignment`/`no_pullback_reclaim` · BM1 `no_impulse_breakout` · BM3 `no_supertrend_flip` · C1 `head_not_above_shoulders`/`no_prior_downtrend` · C2 `no_prior_downtrend`/`pole_below_min` ·
L2 `no_naked_poc_reversal` · L3 `no_trendline_bounce` · L4 `no_band_rejection` · RF1 `no_band_reentry`/`adx_above_max` · RF4 `funding_below_threshold` · RF6 `lsr_not_extreme` · R `gamma_pin_fact_missing`/`no_reversal_candle`.
부팅 후 WARNING/ERROR 0.

**ACTIVE 7 근접-실패 1차 판독(09-06 부분일, 일일 리포트 dry-run — 임계 수술 후보의 예비 근거, 확정은 만 1일치 후)**: A6 `h1_trend_against` 2,934(숏 구조) + 롱 구조 `no_mean_break` 1,410 ·
B `no_accepted_break` 2,312 → `volume_ratio_below_min` 1,220 · A5 `no_pullback_to_mean` 2,606 → `no_breakout_past_pullback_bar` 824 · L1 `gap_not_touched` 1,778/`gap_not_fresh` 980/`no_gap_in_lookback` 960 ·
BM2 `no_squeeze` 1,822(후보 0 — 스퀴즈 비율 0.55 가 첫 후보) · RF3 `crowd_z_below_threshold` 924 · S `no_sweep_reclaim` 868. 공통 관찰 = 대부분 **패턴 전제 부재**(첫 가드)에서 멈추고 두 번째 가드(수량·품질 임계)가 그 다음.
→ 09-07 00:05 리포트(09-06 일자, PASSIVE 미포함) + 09-08 00:05 리포트(09-07 일자, 19무기 전량)로 **무기×detector×사유 순위**를 뽑아 "두 번째 가드에서 멈춘 물량이 큰 셀"을 임계 수술 후보로 확정.

**다음**: census 1일 판독(09-08 00:05 KST 리포트 = 09-07 일자 19무기 전량) → 임계 수술 후보 확정(데이터 근거·다이얼 = `NUMERIC_TUNING_KEYS`/무기 parameter) → 포지션 발생 시 basis·DIVERGENCE 재검(표본 확대).

## 16-b. 남은 위험 전부 해소 + census 예비 판독 → 임계 수술 후보 (09-07 00:5x ~ 01:xx KST, 대표님 "남은 위험요소 전부 해결하고 다음작업 진행해")

**해소 ① 복합 코드 클래스(§3-K 전수 = 19무기 grep `_or_`·병합 None 가드 19곳) → 조건부 단일 코드(커밋 `f440e75d`)**: 가드 구조·순서·임계 불변, `abstain` 인자만 조건식.
A `no_swing_level`(책에 SWING 부재=공급) | `no_pullback_reclaim`(시장) · BM1 `stoch_out_of_band` | `adx_below_min` · C1 `pivot_separation_below_min` | `pivot_age_above_max` · `shoulder_separation_below_min` | `shoulder_age_above_max` ·
`apex_missing` | `apex_behind_confirmation` | `apex_beyond_horizon` · C2 `atr_unavailable` | `adx_unavailable` | `adx_below_min` · L4 `bollinger_unavailable` | `atr_unavailable` | `rsi_unavailable` · RF1 `atr_unavailable` | `rsi_unavailable` ·
`adx_unavailable` | `adx_above_max` · `vwap_band_unavailable` | `atr_unavailable` · RF4/RF6 `h1_adx_unavailable` | `h1_adx_above_max`(RF6 `h1_trend_too_strong` 폐기 — 평탄 테이프를 "추세"로 세던 오류 제거) · S `sweep_volume_below_min` | `sweep_wick_below_min` ·
L3 `no_fitted_trendline` | `trendline_slope_against_side` | `trendline_not_touched` | `no_directional_reclaim_close`(루프의 세 `continue` 를 도달 단계 불리언 3개로 기록 — 판정 무영향). A6 `no_volume_decay_or_reversal` 은 AND 조건(둘 다 부재)이라 분리 대상 아님. BM1 `momentum_indicators_unavailable` 은 가용성 전용이라 유지.
**해소 ② 리포트 `frames` 4× 계상**: `near_miss.frames` = detector 별 합의 **최대**(무기가 멈춘 프레임 수의 하한) + `frames_by_detector` 신설(테스트 갱신). **해소 ③ push** = 실행(아래). **해소 ④** 일꾼의 "`atr_unavailable` 영구 0" 주장 기각(§16 정정).

**census 예비 판독(6차 재기동 후 50분 = 115 run, 19무기 전량 · 정확 판독은 09-08 00:05 리포트)** — 무기 프레임 대비 **임계 가드**(전제는 통과했는데 수량·품질 문턱에서 정지)의 점유율과 그 다이얼:

| 무기 · detector | 임계 사유 | 점유 | 다이얼(현재값) | 비고 |
|---|---|---|---|---|
| RF3 crowd_top_divergence_fade | `crowd_z_below_threshold` | 100%(09-06 전일도 1,116/1,116) | `rf3_z_threshold` 2.0 | 전제(bar_flow 등) 전부 통과 — z 문턱 단일 병목 |
| RF4 funding_contrarian_fade | `funding_below_threshold` | 100% | `rf4_funding_overheated` 0.0005 | 펀딩 과열 문턱 단일 병목 |
| RF6 lsr_flat_funding_fade | `lsr_not_extreme` | 100% | `rf6_lsr_long_extreme` 2.5 / `rf6_lsr_short_extreme` 0.4 | LSR 극단 문턱 단일 병목 |
| RF1 vwap_sigma_band_reversion | `adx_above_max` | 94% | `rf1_vwap_adx_max` 20 | 레인지 게이트가 거의 항상 차단(분리 후 `adx_unavailable` 0 확인 필요) |
| BM1 두 detector | `impulse_shape_out_of_band` | 92% | `bm1_min_body_ratio` 0.60 · `bm1_max_trigger_range_atr` 3.5 · `bm1_min_trigger_range_atr` 1.0 | 임펄스 돌파는 있는데(전제 통과) 봉 형상 밴드에서 정지 |
| L3 trendline_bounce_structure | `volume_ratio_below_min` | 62% | `trendline_volume_ratio` 1.2 | 볼륨 문턱이 추세선 판정보다 **앞**에 있어 추세선 유무를 가림(가드 순서 자체가 관측을 막음 — 분리 후 확인) |
| C2 bull_flag_structure | `pole_below_min` | 52% | `c2_flag_pole_min_atr` 2.5 | |
| B breakout_flow_quality | `volume_ratio_below_min` | 44%(전일 29%) | `breakout_volume_ratio` 1.5 | ACTIVE — 전일 632 프레임 |
| A5 htf_trend_alignment | `htf_separation_below_min` | 33% | `a5_htf_min_separation_atr` 1.0 | |
| A pullback_structure | `structure_quality_below_min` | 33% | `minimum_structure_quality` 0.60 | |
| R gex_expiry_pin_fade | `displacement_below_min` | 29% | `gex_min_displacement_frac` 0.005 | 50% 는 `gamma_pin_fact_missing`(옵션체인 없는 심볼 = 정상) |
| S sweep_reclaim_quality | `reclaim_quality_below_min` | 21% | `minimum_reclaim_quality` 0.65 | ACTIVE |
| B breakout_acceptance | `acceptance_quality_below_min` | 21%(전일 13%) | acceptance 품질 문턱 | ACTIVE |

전제 부재가 지배하는 무기(임계 수술 무의미, 시장이 셋업을 안 줌): BM2 `no_squeeze` 92% · BM3 `no_supertrend_flip` 100% · L1 `gap_not_touched` 100% · L2/L4 100% · C1 대부분 `no_prior_*trend` / `head_not_above_shoulders` · A6 `h1_trend_against`/`no_ema_rejection`.

**판정(냉정)**: 위 표는 "어느 문턱이 공급을 막나" 이지 "문턱을 낮추면 돈이 되나" 가 아니다. 문턱 완화 = 진입 정책급(0-A: 직관 하드코딩 금지, 근거 = 백테/실측) 이며, census 는 **첫 실패 가드**만 기록해 "문턱에서 얼마나 모자랐나"(마진 분포)가 없다. 따라서 수술 확정에 필요한 다음 계측 =
**임계 가드의 마진 분포**(문턱 대비 측정값의 비율을 프레임마다 내구 기록 — 코드 키는 그대로, 값은 별도 채널) → "문턱을 x 로 내리면 프레임 n 개가 통과"를 데이터로 낸 뒤, PASSIVE 무기는 observe 전용이라 통과분의 **가상 결과**(scenario 도면 기준 MFE/MAE)로 채점해야 완화 근거가 된다. 이것이 다음 엔지니어링 슬라이스(§16-c 착수).

**7차 재기동(16:07:20Z = 09-07 01:07 KST, PID 42164, 종료 시점 포지션 0) 실측**: 첫 스캔 100행 — 분리 코드 착륙(C1 `pivot_separation_below_min` · RF1 `adx_above_max`), 옛 복합 코드 0, `uninstrumented` 0, 부팅 후 WARNING/ERROR 0(외부 DNS/watermark 제외).
push `origin/feature/f-axis-flesh` = `f440e75d`. 전체 회귀 인용: `7045 passed, 2 skipped in 506.49s (0:08:26)`.

## 16-c. PLAN #24 — 임계 가드 마진 census 구현 (09-07 01:2x ~ 02:xx KST)

**설계(lead)**: `abstain(context, code, margin=)` — 가드가 비교한 값으로만 `measured/threshold`(min 쪽) 또는 `threshold/measured`(max 쪽), 밴드는 위반한 가장 가까운 경계, 1.0 = 문턱, 분모 양수일 때만.
`DetectionTrace` 는 **첫 사유에만** 마진을 동반(비유한은 ValueError). 코드 키는 그대로, 마진은 별도 채널: evaluator → `StrategyOpinion.detector_abstention_margins`(정체성 제외, 키 ⊆ abstentions) →
`ScanDispositionRecord.near_miss_margin`(run 정체성 제외) → `scan_dispositions.near_miss_margin_json` `{detector:{reason:{bin:frames}}}`(고정 5빈 `<0.50 / 0.50-0.80 / 0.80-0.95 / 0.95-1.00 / >1.00`;
음수 마진은 `<0.50` 에 포함, 정확히 1.00 은 `0.95-1.00`(문턱 위에 앉은 가드 = 정당한 근접), `>1.00` = 계약 위반 신호 보존; run 확장 합산·레거시 NULL=미계측·16개 초과 `_other`) → 일일 리포트 `near_miss.top[].margin_bins` +
`near_miss.relax_admits`(5%/20%/50% 완화 시 통과 프레임 **하한** = 누적 빈, `over_edge_frames` 포함, 컬럼 부재 = 미계측 별도 플래그).

**구현(opus 일꾼 3명 병렬: A 코어 배관 / B ACTIVE 7 / C PASSIVE 12 + lead 병합 감사)** — 커밋 `af8a4b0d`:
- 코어: evaluator +8 · models +30 · confluence +5 · scan +6 · scan_disposition +135 · daily_self_review +68, 테스트 +14(trace 첫 사유·비유한 raise / opinion 검증·정체성 불변 / 저장 합산·NULL·`_same_fact` 무시·마이그레이션 / 리포트 빈·relax 산술·미계측).
- 무기: **19무기 79 마진 사이트**(ACTIVE 21 · PASSIVE 58; L1·L2 는 임계 가드 없음 = 테스트로 "측정된 없음" 고정). 마진 부여 규칙 = 문턱이 **다이얼 × 스케일** 인 가드만(가격 레벨 ± 가산 허용치 류는 비율이 항상 ~1 이라 `0.95-1.00` 빈을 거짓 충전 → 제외; TTL 은 다이얼이라 포함). 무기당 손계산 정확값 테스트(예: RF3 1.6/2.0 · RF4 0.0004/0.0005 · RF6 2.0/2.5·0.4/0.5 · B 1.0/1.5 · L3 100/120).
- lead 감사: 79 사이트 분모 전수 스캔 → RF6 `lsr` 분모 미가드 1건 수정(`if lsr > 0 else None`) · 테스트 헬퍼 중복(`_s_guard_trace`) 병합 · 일꾼 C 의 "BM1/L2/L4 ATR 0 나눗셈(S2)" 주장은 **기각**(`wilder_atr` 가 비양수 ATR 을 None 으로 반환 — 1차 출처 확인) · 일꾼 B 의 S2(A6 `no_ema_rejection`·BM2 `no_band_breakout_with_trend` 는 AND 복합이라 마진 불가) 는 census 물량 확인 후 후속.
- ruff 동일 설정 HEAD 341 = 작업트리 341(신규 0). 전체 회귀 = 아래.

**전체 회귀(커밋 직전 실행 인용)**: `7078 passed, 2 skipped in 349.80s (0:05:49)`(RF6 분모 가드 1행 이전 트리) + 그 1행 후 표적 `test_rf6_lsr_flat_funding + test_near_miss_trace` 39 passed.
**8차 재기동(17:10:36Z = 09-07 02:10 KST, PID 30572, 종료 시점 포지션 0) 실측**: `near_miss_margin_json` 컬럼 생성, 첫 스캔 102행 중 58행이 마진 보유, `>1.00`(계약 위반) 0, 부팅 후 WARNING/ERROR 0.
첫 빈 착륙(50분 뒤 정확 판독 아님, 착륙 증거): RF3 `crowd_z_below_threshold` {<0.50: 2, 0.50-0.80: 2} · RF4 `funding_below_threshold` {<0.50: 4} · RF6 `lsr_not_extreme` {<0.50: 2, **0.95-1.00: 2**} ·
RF1 `adx_above_max` {0.50-0.80: 4} · BM1 `impulse_shape_out_of_band` {<0.50: 8, 0.50-0.80: 4} · L3 `volume_ratio_below_min` {<0.50: 6} · R `displacement_below_min` {0.80-0.95: 2} · S `sweep_volume_below_min` {0.50-0.80: 2}.
→ 이제 09-08 00:05 리포트의 `relax_admits` 가 "5/20/50% 완화 시 통과 프레임 하한" 을 무기×detector×사유별로 낸다. 완화 판정 규칙(§16-b 판정 유지): 마진 분포 + PASSIVE 통과분 가상 결과 채점 뒤에만.

**다음**: ① 09-08 00:05 리포트(09-07 일자, 19무기 전량 + 마진 빈) 판독 → 임계 수술 후보 순위 확정 ② PASSIVE 통과분 가상 결과 채점 경로 설계(도면 MFE/MAE) ③ A6 `no_ema_rejection`·BM2 `no_band_breakout_with_trend` AND 복합 코드는 census 물량 확인 후 분리 ④ 포지션 발생 시 basis·DIVERGENCE 재검(표본 확대).

## 16-d. 잔여 위험 2차 해소 + 완화 채점 경로 조사 (09-07 02:2x ~ 02:4x KST)

**해소 ① 오판 재발 방지**: 메모리 `feedback-live-probe-alarms`(ctl PID = 런처 자식 · 스캔 수 = scan 로그 줄). **해소 ② AND 복합 3곳**(커밋 `f8f52c42`, 9차 재기동 02:24 KST): A6 `no_ema_rejection` → `ema_not_approached_from_pullback_side | ema_touch_beyond_tolerance(마진) | rejection_body_beyond_tolerance(마진)` ·
A6 `h4_not_aligned` → `h4_close_not_beyond_ema20 | h4_ema_order_against` · BM2 `no_band_breakout_with_trend` → `no_band_close_beyond_edge | band_breakout_against_h1_trend`. 판정식 불변. 회귀 `7078 passed, 2 skipped in 401.51s`. 재기동 후 4스캔 102행: A6 `ema_touch_beyond_tolerance` 12 착륙·옛 코드 0·오류 0.

**해소 ③ "완화 근거 부재" — researcher(opus, read-only) 조사 결과(file:line 전부 확인됨)**:
- PASSIVE 후보는 04 `scenario/materializer.py:359-360` 에서 `REJECT:passive_observe` — 도면(SL/TP) 자체가 계산되지 않고 scenario_store 에도 안 쓰인다 → 라이브 원장으로는 PASSIVE 가상 결과 재구성 **불가**.
- 저장 프레임으로 detector 재실행 **불가**: `SymbolSnapshot` 직렬화 없음(생성자 1곳 `observe/builder.py:249`), `observation_snapshots` 는 요약(캔들 없음, 3일 보존).
- **있는 것**: Replay Lab(`auto_trade.replay`, 바이낸스 공개 아카이브 5년 데이터셋 4심볼 디스크 보유, `scripts/replay/run_one.py --bundle` 로 무기 1개 `parameter_overrides` 적용, LATTICE 관리모드 = 라이브 거울, 채점 net_r/PF/expectancy/IS-OOS). 전판 실행은 대표님 08-02 보류("컴터 사면") — 단일 무기·짧은 창은 그 결정의 범위 밖(비용 실측 후 판정).
- **없는 것 3개**: ⓐ 리플레이 드라이버가 `exit_review_tick` 을 안 돌려 MFE/MAE 행 0(`replay/driver.py:668-673` vs `app/ticks.py:960-974`) ⓑ PASSIVE 를 리플레이에서 ACTIVE 로 강제할 roster-state seam 없음(`StrategyBundle` 에 state 필드 없음, `composition._apply_parameter_overrides` 는 parameters 만) ⓒ hit-TP1 율 필드 없음.
- 주의: census `relax_admits`(라이브 프레임)와 리플레이 `scan_candidates`(아카이브)는 **다른 모집단** — 보고에서 혼동 금지.

**다음 슬라이스(#25)**: ⓐ+ⓑ 구현(드라이버 exit_review tick · `StrategyBundle.force_state` → `assemble_weapons(force_state=)` · run_id 결속) → RF3 파일럿(ETH, 최근 창, `rf3_z_threshold` 2.0 vs 1.6) 으로 경로 end-to-end 실증 → 결과를 완화 판정 근거의 1차 표본으로.

## 16-e. PLAN #25 파일럿 — 리플레이로 완화 다이얼 채점 경로 end-to-end 실증 (09-07 02:3x ~ 02:4x KST)

**데이터셋**: `auto_trade.replay.dataset --symbol ETHUSDT --days 7 --end 2026-08-31 --skip-series bookTicker` → `ETHUSDT_2026-08-25_2026-08-31_da791360344c`(93파일·missing 0·exchangeInfo 스냅샷). 첫 시도(--end 기본 09-04)는 9월 fundingRate 월 파티션 미발행으로 드라이버가 **정직하게 거부**(`ReplayRefused` — 부분 데이터셋 = 조용한 절단 방지).
**비용 실측**: 7일 2,016틱(5m) = 기준 런 151s · 완화 런 127s → **틱당 ~0.07s, 30일 ≈ 11분** — 대표님 08-02 보류("컴터 사면")는 5년 전판 배치 기준이며 단일 무기·주 단위 창은 이 기기에서 즉시 가능.

| 런 | run_id | 후보 | abstain | defer | 도달 프레임의 마진 빈(`crowd_z_below_threshold`) |
|---|---|---|---|---|---|
| 기준 `rf3_z_threshold` 2.0 | `replay-5340cae0d5b026ff` | **0** | 3,186(`regime_not_allowed` 2,922 · 검출기 도달 264) | 846(워밍업 `required_candles_insufficient:15m`) | `<0.50` 142 · `0.50-0.80` 122 · **0.80 이상 0** |
| 완화 1.6(bundle `rf3-z-1p6`) | `replay-08412e748fd417dc` | **0** | 3,186 | 846 | `<0.50` 118 · `0.50-0.80` 98 · `0.80-0.95` 46 · `0.95-1.00` 2 |

**판정(데이터 근거)**: ① 마진 빈이 완화 결과를 **정확히 예측**했다(기준 런 0.80 이상 0프레임 → 1.6 완화 통과 0) — census `relax_admits` 를 리플레이가 실증. ② 이 창에서 RF3 의 병목은 z 문턱이 아니라 **레짐 게이트(72%)** 와 z 자체의 낮은 분포(도달 264 중 z ≥ 1.0 인 프레임 122)다 → `rf3_z_threshold` 완화는 **기각**(1.0 이하로 내려야 통과가 생기는데 그건 "군중 극단" 전제의 폐기). ③ 라이브 census(09-06)에서 RF3 는 ETH 숏 후보 26건을 냈고 이 리플레이 창(08-25~31)은 0 — 창·시장이 다르므로 라이브 `relax_admits` 와 리플레이 `scan_candidates` 는 다른 모집단(§16-d 주의 유지).
**남은 것**: 완화가 통과를 만드는 셀(예: RF6 `lsr_not_extreme` 라이브 `0.95-1.00` 2건, RF1 `adx_above_max` `0.50-0.80`)에 같은 절차 적용 + PASSIVE 는 #25 force_state 심(일꾼 구현 중)이 있어야 채점 가능 + MFE/MAE 는 exit_review tick 배선 후.

## 16-f. PLAN #25 구현(`1a1a6da4`) + 강제-ACTIVE 30일 파일럿 (09-07 02:5x ~ 03:4x KST)

**구현(opus 코더 + lead 감사)**: `StrategyBundle.force_state`(digest 포함, 문서 키 `"force_state":"active"`) → `build_runtime(force_state=)` → `assemble_weapons(force_state=)`(오버라이드와 같은 fail-closed 좁힘, state→parameters 순, `WeaponForcedStateError`) ·
드라이버 lanes 에 `exit_review` 추가(`run_background` 는 `await asyncio.wrap_future` 로 join 됨 — `ticks.py:418-440` 실확인, 드라이버 flush 불필요) · `quant_report.excursions`(mfe/mae/giveback 분포·`hit_rate_mfe_ge_1r` 는 TP1 대용 프록시로 note 명시·평면 부재/빈/행 3상태) ·
리포트 `bundle.force_state` + effect `forced_state`. 라이브 조립 거동 불변(테스트). 회귀 `7097 passed, 2 skipped in 502.09s` · ruff 신규 0(코더의 UP006/UP045 14건은 `X | None`/`tuple[...]` 로 정리). 판정: 리포트 버전 미범프(가산·batch 캐시 보존) · `bootstrap.py` 3행 심 허용.
**정정**: 커밋 메시지의 "파일럿 번들 4개 포함" 은 부정확 — `data/` 가 gitignore 라 미포함. 재현 자료는 아래에 그대로 둔다.

**번들(`data/replay/bundles/*.json`, 재현용 원문)**:
- `rf3-z-1p6.json`: `{"bundle_id":"rf3-z-1p6","strategy_id":"RF3_crowd_fade_scalp","parameter_overrides":{"rf3_z_threshold":1.6}}`
- `bm1-forced-active.json`: `{"bundle_id":"bm1-forced-active","strategy_id":"BM1_momentum_burst_scalp","parameter_overrides":{},"force_state":"active"}` (`rf1-forced-active.json` 동형)
- `bm1-forced-shape-relax20.json`: `{"bundle_id":"bm1-forced-shape-relax20","strategy_id":"BM1_momentum_burst_scalp","parameter_overrides":{"bm1_min_body_ratio":0.48,"bm1_max_trigger_range_atr":4.375},"force_state":"active"}`
데이터셋: `auto_trade.replay.dataset --symbol ETHUSDT --days 30 --end 2026-08-31 --skip-series bookTicker` → `ETHUSDT_2026-08-02_2026-08-31_02afe139a22d`(392파일·missing 0).

**7일 창(08-25~31) 강제-ACTIVE BM1·RF1**: 후보 0 — BM1 은 관측 4,032 중 **2,754(68%) 가 H1 워밍업 defer**(`required_candles_insufficient:1h`, EMA50 워밍 150봉 ≈ 6.25일) → 7일 창은 H1 무기에 무의미(교훈: 창 ≥ 워밍업+관측 2주).

**30일 창 BM1(틱 8,640 = 런당 ~600s)**:
| 런 | 후보 | 시나리오 | risk 평가 | 체결 | `impulse_shape_out_of_band` 프레임 (빈 0.80-0.95 / 0.95-1.00) | 다음 가드로 이동 |
|---|---|---|---|---|---|---|
| 강제-ACTIVE(`replay-832ab511e83e15f6`) | 3 | **3**(PASSIVE 가 04 통과 — 심 실증) | 0 | 0 | 5,286 (654 / 174) | — |
| 강제 + 형상 20% 완화(`replay-830489b33598850e`) | 3 | 3 | 0 | 0 | 4,914 (678 / 156) | `no_impulse_breakout` 222→378 · `counter_wick_above_max` 0→252 |

**판정(데이터)**: ① `force_state` 심은 04 까지 실증(라벨 `strategy_filter+forced_state`). ② **형상 밴드 20% 완화 = 후보 +0** — shape 를 통과한 프레임이 다음 가드(임펄스 돌파 없음·역방향 꼬리)에서 다시 멈춤 → BM1 봉 형상 다이얼 완화 **기각**. (완화 폭이 예측 828 보다 작게 먹힌 372 는 `bm1_min_trigger_range_atr`(1.0, 미완화) 몫 — 복합 마진이 3다이얼 중 어느 것인지 말하지 않는 한계.) ③ BM1 은 강제해도 30일간 시나리오 3·05 트리거 발화 0 → 이 무기의 공급 천장은 다이얼이 아니라 셋업 희소성(레짐 게이트 7,752 = 45%). ④ excursion 경로(exit_review → MFE/MAE)는 체결이 없어 미실증 → A6(체결 무기) 30일 기준 런으로 확인(아래).

**A6 30일 기준 런(`replay-e7bd0efa7f73db43`, 511s)**: 후보 21 → 시나리오 21 → risk 허용 1 → 체결 1(08-31 18:55Z ETH long 2.098@2476.68, 23:05Z 부분청산 −0.547R) — 창 끝에 포지션 1 개 열림. `build_quant_report(...).excursions` = `{"available": true, "count": 0}` — 평면은 배선됐고(테이블 존재) 창 안에 **종결·성숙한** 포지션이 없어 행 0 이 정직한 상태. MFE/MAE 실행은 종결 포지션이 나오는 창(더 긴 창 또는 활발한 무기)에서 확인 — 단위 테스트(lane 순서 manage→exit_review→kill·리포트 3상태)는 통과.
참고: `run_one.py` 는 quant 리포트를 **계산 가능 여부만** 확인하고 파일로 쓰지 않는다(`report.json` 만 드라이버가 씀) — excursions 를 보려면 `build_quant_report` 를 직접 호출(위 방식).

**이 루프가 남긴 것(전부 실측·커밋·push)**: `f440e75d` 복합 코드 분리·리포트 frames · `af8a4b0d` 마진 census(#24) · `f8f52c42` AND 복합 분리 · `1a1a6da4` Replay 심(#25) · 문서 4종. 재기동 7~9차. 다이얼 판정 = RF3 z 완화·BM1 형상 완화 **기각(데이터)**, 나머지 후보는 09-08 00:05 리포트의 `relax_admits` 로 순위 확정 후 같은 절차.

## 16-g. 잔여 위험 3차 해소 + 매매 빈도 저하 진단 + Codex(gpt-6-astra) 의견 교환 착수 (09-07 18:4x ~ KST)

**해소**: ① BM1 복합 마진 → 구속 다이얼별 3코드(`15ee92fa`, push) ② 번들 미포함 메시지는 §16-f 원문으로 정정 ③ **MFE/MAE 경로 실증**: B_breakout_day ETH 30일 런(`replay-1765ac77eb9121fc`, 767s) — 후보 526 → 06 평가 42(허용 5) → 체결 5 → 종결 5 → `excursions.count 5`
(MFE min/med/max 0.010/0.101/0.180R · MAE 0.287/0.579/0.739R · giveback med 0.68R · time_to_peak med 1,200s · `hit_rate_mfe_ge_1r` 0.0). 5건 전패 net −3.66R(−$284). 참고 사실: 오늘 09:46·18:35 KST 재기동 2회는 대표님 측(제가 아님).

**매매 빈도 저하(대표님 질문) — 원장 실측**: 진입 21(09-03)·12(09-04) → 1·4·0(09-05~07). 원인 = 09-05 07:37 배치(`31d21e4c`·`a2f66aee`)의 공급 필터 3개 중첩: ① 로스터 19→ACTIVE 7(03 후보 3,207→753/일, `reject:passive_observe` 2,414/일; 09-04 후보 1·2위 A_pullback 1,038·C1 812 가 PASSIVE)
② 05 `market_view:not_selected` ~2,000/일(ETH long 2,021 = 최대 후보 셀 359 프레임) ③ 06 `reward_to_risk_below_floor`(1.2 = 코드 주석상 "prior, not measurement", 09-05 이후 06 거부 44 중 43). 06 도달 인텐트 132/436 → 14/27/8. 09-03/04 33건 진입 −$601 → 개편은 손실 억제엔 성공, 공급도 잘랐다.
권장 = 06 RR 하한 마진 census(#24 동형) → 리플레이 채점 → 하한 판정. 03·05 는 정책급(대표님).

**Codex 의견 교환**: `codex` CLI 0.152.1 · 모델 `gpt-6-astra`(xhigh) 로그인 상태 실측. `codex exec -s read-only -C <repo> -m gpt-6-astra` 로 자기완결 브리프(시스템·위 진단표·제약·요구 산출 4항: 판정/재설계안/영향순 5수술/Claude 진단 반박) 전달 — 결과 = §16-h.

## 16-h. Codex(gpt-6-astra) 의견 교환 결과 + lead 대조 (09-07 19:0x ~ 19:2x KST)

**Codex 판정(원문 = `pipeline/results/codex_astra_opinion_20260907.md`)**: **표적 재설계 — 전면 재작성 반대, "다이얼 중첩일 뿐" 이라는 Claude 결론에도 반대.** 근거 3: 보존할 실행 구조(플러그인 조립·06 거부 시 실행 중단 경계) 존재 · **04/06 경제기하 계약이 다름**(04 = RR×스타일 기본 스톱, 06 = max(정책 스톱, 무효화 폭)+불리한 진입가 → 같은 기하가 04 통과→06 RR 거부) · **리플레이가 단일 심볼이라 유니버스 게이트(시장관) 검증 불가**(`selection_active=False`).
반론 2(자기 판정에 대한): 더 작은 수술로 충분할 수도 / 더 큰 전략 재설계(진입 RR 은 첫 목표만 평가하는데 B 는 신호 청산·runner 선언)가 필요할 수도.

**Codex 의 Claude 진단 반박 5건 — lead 가 원장·코드로 대조, 전부 채택**:
| 반박 | 대조 결과 |
|---|---|
| "03 후보 −75%" 라벨 오류 — `opinion_fired` 가 03, `disposition` 은 04 | ✅ 03 발화 4,430(09-04)→3,620(09-06) = **−18%**, 04 물질화 3,207→781 = **−76%**. 감소는 04 의 `passive_observe` 거절에서 난다 |
| 보류 틱 ≠ 기회 수 | ✅ ETH long `market_view:not_selected` 2,021틱 = **시나리오 11개**, 전체 3,145틱 = 21개 |
| 06 행 ≠ 고유 인텐트 | ✅ 09-04 행 563 / 고유 229(Codex 436/207 은 창 절단 차이, 요지 동일) |
| 04/06 경제기하 이원화 | ✅ `structural_target.py:176`(RR × `stop_fraction_by_style`) vs `engine.py:232-241`(`max(policy, invalidation)` + adverse entry) — 계약 2개 |
| 리플레이 단일심볼 → 시장관 검증 불가 | ✅ `driver.py:788 _refuse_uncovered_symbols` · `market_view.py:600 selection_active` |
추가 채택: RR 거부는 조기 반환이라 43건이 "살릴 수 있는 43건" 이 아님(뒤 게이트 미실행) · `relax_admits` 는 첫 가드 마진이지 완화 후 진입 수 아님 · 손실액 감소 ≠ 손실률 개선(표본 구성 변동).

**합의(두 모델 일치)**: 처음부터 갈아엎지 않는다. **표적 재설계** — ① 04/06 경제기하 **단일 순수 평가기**(진입 좌표·무장 스톱·목표·비용·제약별 마진 한 결과) 로 두 계산부 교체(선행 측정 = RR 거부 43건의 스톱·진입가·목표·tail 분해) ② 리플레이 **다중 심볼·공유 포트폴리오**(유니버스 게이트 판정 전제) ③ 기회 게이트(`opportunity_gate.admit`) 재설계 후보 비교 ④ PASSIVE 로스터 무기별 재심사(`force_state` 리플레이, 관리까지) ⑤ 데스크 **조회 모델 교체**(프레임→시나리오→인텐트→판정→체결 고유 수 funnel) + 화면 4개(오늘 = 고유 신규 진입 수 / 기회 손실 = 끝내 진입 못한 고유 시나리오 수 / 포지션 = 총 위험 R / 실험 = 검증 구간 추가 진입/일) + `serve()` 의 수집 스레드 소유 분리. 바이트 보존 = endpoint allowlist·shadow fill·kill authority·원장.
**lead 의견 차이 1**: Codex 의 "손실률 비악화가 미입증" 은 맞고, 그래서 순서를 측정(①의 43건 분해 + ②) → 설계 → 교체로 고정한다(§7-8⑤). 재작성 일정 "몇 주" 는 제 미확인 추정이었음(정정).
