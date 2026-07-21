# V3 네트워크 순단 복원력 결함 — 근본 진단 + 수정 설계

- 작성: 2026-07-21 15:50 KST · 담당: network-resilience 조사(opus) · 상태: **설계(구현 미착수)**
- 트리거: 대표님 — "V2에서는 한번도 이런 걸로 킬스위치 안 켜지고 문제 삼지 않았는데 V3는 왜?"
- 실측 증상: fapi.binance.com(선물 API)만 TCP SYN 무응답(curl 000, 5회 지속·간헐). google/binance-spot/DNS 정상.
  V3 봇 = scan 관측 0으로 3.4h 정지 + `reducer:unavailable` kill 래치 + 재기동 시 `pre-first-scan boot window` 이탈 후 재-trip.
- **경계 구분**: fapi 도달 불가 자체는 외부 요인(cloudfront 엣지/ISP — 시간 지나면 복구). **V3가 그 순단을 못 견디는 것은 코드 결함**이다. 아래는 후자만 다룬다.

---

## 1. 근본 진단 (backward-trace, 추정 아님 — file:line 근거)

### 증상 A — 3.4h 관측 0 (재연결/캐시 부재)

역추적:
1. `RuntimeTicks.scan_tick` → `ScanPipeline.run_scan` → 심볼별 `_scan_symbol` (`app/scan.py:335-360`).
2. `_scan_symbol` 재시도 루프는 **`CooldownRequired`(HTTP 429/418)만** 잡아 백오프 재시도한다(`app/scan.py:343-354`).
3. TCP 연결 실패(SYN 무응답·reset·timeout)는 `TransportNetworkError`로 표면화된다 — `observe/sources/urllib_transport.py:153-156`가 `URLError`/`OSError`를 이 예외로 승격.
4. `TransportNetworkError`는 `CooldownRequired`가 **아니므로** 제네릭 `except Exception`(`app/scan.py:355`)으로 떨어져 **즉시** `_error_outcome`으로 심볼 격리된다. **재시도 없음·백오프 없음·캐시 폴백 없음.**
5. `_scan_symbol_sync`는 `build_symbol_frame`을 **먼저** 호출(`app/scan.py:365`)하고 그 안의 첫 GET이 raise하므로 `snapshot_registry.publish`(`app/scan.py:376`)에 **도달하지 못한다** → 해당 심볼 마크 미발행.
6. 순단 동안 매 scan tick: 6개 심볼 전부 즉시 실패 → 레지스트리에 신선 마크 0 유입 → **3.4h 내내 관측 0**. 봇은 죽은 게 아니라 cadence마다 즉시 실패하며 아무것도 발행하지 않는 상태로 회전.

> 자기유발 rate-limit ban(조사항목 2) 가설 = **코드상 기각.** 연결 실패에는 tight 재시도 루프가 없고(재시도는 cooldown 전용), 연결 실패는 `DEFAULT_TIMEOUT_SECONDS=10.0`(`urllib_transport.py:51`) connect 타임아웃 + 30s cadence로 자연 스로틀된다. 즉 000은 외부(edge/ISP)이지 자초한 ban이 아니다. (라이브 로그의 429/418 부재로 최종 확증 가능 — 로그 파일 미열람이라 **코드기반 판정**으로 표기.)

### 증상 B — `reducer:unavailable` kill 과민 (핵심, **열린 포지션 전제**)

역추적:
1. `RuntimeTicks.kill_tick` → `_run_kill_sync`(`app/ticks.py:474`) → `portfolio_store.current_reduction(now)`.
2. → `_reduce_account` → `_position_risks` → `_mark(symbol, mark_snapshots, watermark)`(`risk/portfolio_reducer.py:456`).
3. 마크 리더 = `CoherentSnapshotRegistry.current(watermark)`. **`current()`는 `watermark − coherent_watermark > max_transport_age_seconds`인 스냅샷을 필터로 제거**(`app/snapshot_registry.py:86-93`).
4. 프레임 신선도 한계 = **90초**(`_MARK_MAX_AGE_SECONDS = 90.0`, `observe/capture.py:89`·127). 순단으로 마지막 좋은 마크가 90s를 넘기면 `current()`가 **빈 매핑** 반환.
5. `_mark`(`risk/portfolio_reducer.py:544-549): `snapshot is None` → `ValueError("mark snapshot unavailable for {symbol}")`.
6. raise가 전파 → `current_reduction` 실패 → `_run_kill_sync`의 `except Exception`(`app/ticks.py:477`) → `trip_if_clear(REDUCER_UNAVAILABLE_REASON)`(`app/ticks.py:490-492`) → **kill TRIP + 대표님 텔레그램 알림**(`infra/notify.py:534-560` observe_kill_state는 active kill에 알림).

**과민의 본질**: 열린 포지션에서 **일시적 관측 공백(마크 90s 초과 미신선)** 을 durable kill로 처리한다. 코드는 "지금 마크를 못 본다"(데이터 피드 순단 — 정상적·회복가능)를 "account/store가 깨졌다"(진짜 무결성 손실)와 **동일 클래스**로 취급한다.

> **자가치유는 되지만**(`app/ticks.py:502-513`: 다음 `current_reduction` 성공 시 `clear_if_reason(REDUCER_KILL_REASON_PREFIX)`가 reducer: kill을 해제), 그 조건이 "fapi 복귀"라서 3.4h 순단 동안엔 매 tick 재-trip한다. 실제 피해 = ①routine 순단에 대표님 페이징 ②진입 차단 지속 ③재기동 시 DEGRADED 낙하(아래 C) ④간헐 순단이면 trip↔clear flap(epoch bump·알림 반복).

### 증상 C — 재기동으로 못 빠져나옴

1. cold-registry boot window는 **첫 scan tick의 `finally`에서 닫힌다**(`app/ticks.py:255-262`, `_boot_scan_complete=True` — 실패한 scan도 닫음). 즉 재기동 후 ~1 cadence면 window 소멸.
2. fapi 여전히 down → 첫 scan 실패 → 마크 0 → window 닫힘 → 다음 kill_tick이 reducer 정독 → 열린 포지션 → 스테일 마크 → `reducer:unavailable` 재-trip. 재기동이 **같은 함정으로 착지**.
3. 추가로, 열린 포지션 boot reconcile은 manage-lane 보호 재무장에 마크가 필요(`app/boot.py` reconcile) → fapi down 시 not-ready → 런타임 **DEGRADED(protective_only)** 시작.
4. `exchange clock: no sample within 1.0s round-trip bound`(`observe/sources/exchange_clock.py:295-303`)는 **양성 부작용**이다 — `refresh()`는 never-raise, offset 0.0 유지(`exchange_clock.py:274-288`). boot 블로커가 아니라 fapi 불통의 공동 증상일 뿐.

### 왜 직전 kill-flap 수정들이 이걸 못 막았나
2026-07-21 kill-flap 3종 수정은 전부 **클럭/부팅 아티팩트** 축이었다:
- cold-registry BOOT window(빈 레지스트리 @ 재시작, `app/ticks.py:311-359`),
- recovery-kill trip-side 히스테리시스(protection_debt flap, `app/ticks.py:554-579`),
- clock-artifact skew 복구(future_source_timestamp, `risk/portfolio_reducer.py:59-98`).

**어느 것도 지속적 mid-session 연결 순단(마크가 진짜로 aged-out)을 커버하지 않는다.** `app/ticks.py:345-347` 주석이 명시: mid-session 스테일은 "fails closed through the reducer exactly as before" = reducer:unavailable trip. 이 축이 미커버 잔여다(§3-N④ 레거시 계산+소비 쌍확인 누락 지점).

---

## 2. V2 대조 (5dbc104^ `trade/observe/scanner/binance_live_client.py`)

| 축 | V2 | V3(현행) |
|---|---|---|
| 연결 실패 처리 | `_get`이 `HTTPError`/`URLError` catch → **None 반환**, "rest of the pipeline can degrade rather than crash"(class docstring). caller는 `[]`/None로 우아하게 강등 | `TransportNetworkError` raise → 심볼 즉시 격리, 재시도 0 |
| 캐시 폴백 | **60s TTL 캐시**(`cache_ttl_seconds=60`) — 60s 미만 순단은 캐시로 완전 흡수 | 캐시 폴백 없음 — 순단 즉시 레지스트리 null |
| 스테일 등급 | warn **300s** / block **900s**(`CRYPTO_STALE_PRICE_WARN_SEC`/`_BLOCK_SEC`) — 순단을 **차단**은 하되 **kill은 아님** | 마크 **90s** 초과 → reducer:unavailable **kill trip + 알림** |
| kill 근거 | manual·freq window·PnL·drawdown(`trade/risk/kill_switch.py`) — **마크 가용성과 무관** | 마크 미가용이 kill을 유발(reducer가 마크 필요·fail-closed) |
| 순단 후 복귀 | 데이터 오면 seamless 재개(재기동 불요) | 재기동 시 DEGRADED 낙하 + 재-trip |

**핵심**: V2도 3.4h fapi 순단이면 신호는 0이다(이건 순단의 본질 — 불가피). 그러나 V2는 ①kill 안 켬 ②대표님 안 페이징 ③60s 캐시로 **간헐** 순단을 아예 안 보이게 흡수 ④복귀 시 seamless. V3는 셋 다 실패하고 간헐 순단마다 kill flap을 만든다. **fapi 간헐(대표님 "간헐")** 이 V2/V3 격차를 가장 크게 벌리는 지점 — V2 60s 캐시 + graceful degrade가 흡수했을 것을 V3는 90s 무관용 + 즉시 심볼드롭으로 kill로 증폭.

---

## 3. 수정 설계 (V2 거동 복원 + V3 안전 불변 유지)

### 안전 불변 (교체 대상 아님 — 제약)
- 실거래 영구 차단(공개 GET only), kill authority 무우회, lookahead 무변경(90s는 *진입 신선도*엔 유지 — 아래는 *열린 포지션 마킹* 관용만 분리).
- 진짜 위험(store/account 무결성 손실, 지속 장애)은 여전히 fail-closed.
- 리스크-감소(청산·SL) 경로는 kill 불차단(구조확정 2) — 유지.

### Fix 1 (핵심) — 관측 공백을 kill에서 분리 (feed-transient ≠ integrity-loss)
`_run_kill_sync`의 `except Exception`(`app/ticks.py:477`)이 **두 실패 클래스를 하나로 뭉친다**: (a) 마크 미가용(피드 순단 — 회복가능) vs (b) shadow account/store 무결성 손실(`"shadow account state is unavailable"` 등). 분리한다:
- `current_reduction`이 **마크 미가용 단독**으로 실패 → 전용 예외(`MarkUnavailable`)로 표면화. kill_tick은 이를 **진입 보류(hold)** 로 처리: 신규 진입은 fail-closed 차단(entry claim 자체 authority read가 이미 함) + **durable reducer:unavailable kill은 trip하지 않음** + 대표님 알림 억제. 피드 복귀 시 자동 재개(기존 symmetric release 불요 — 애초에 trip 안 함).
- (b) store/account 결함 → **현행대로 fail-closed kill**(진짜 무결성 손실이 맞음).
- **경계**: 순단이 진짜 장기(예: 열린 포지션 + 마크 미가용 지속 > 설정 임계, 대표님 결정 D-2)면 그때는 escalate — 장기 리스크 실명은 위험하므로. 단 escalate 형태는 "durable kill + 알림"이되 임계를 90s가 아닌 V2급(수 분)으로.

### Fix 2 — 열린 포지션 마킹용 last-good 마크 관용 (V2 캐시 패리티)
열린 포지션의 reducer 마킹은 **90s보다 훨씬 관대한 스테일 관용**을 갖는다(V2 stale-block 900s 참조). 근거: 보호 STOP은 resting 주문(shadow는 exit_tick의 종가 트리거)이라 **기계적 안전 바닥은 reducer 마크에 의존하지 않는다**; reducer 마크는 포트폴리오 equity/drawdown/heat용이라 수십~수백 초 스테일을 감내 가능. 구현 후보: `snapshot_registry.current`의 프레임-age 필터를 진입용(90s)과 **열린-포지션-마킹용(예: 600~900s tiered)** 로 분리, 또는 reducer에 별도 `mark_hold_max_age`. **진입 신선도 90s는 불변**(lookahead 계약).

### Fix 3 — scan 연결 실패 재시도 + 지수 백오프 + 단기 캐시 (V2 governor 패리티)
`_scan_symbol` 재시도 루프가 `TransportNetworkError`도 bounded 지수 백오프로 재시도(`app/scan.py:343` 분기 확장). V2 governor(`base 2s·cap 60s`)와 동형 — 이미 `CooldownRetryPolicy`가 그 계산을 갖고 있으니 연결-실패용 재시도 정책으로 재사용. **주의**: 이건 *blip*(초 단위)만 흡수한다 — 3.4h 지속 순단은 재시도로 못 막으므로 Fix 1·2가 kill의 진짜 방벽. + 단기 last-good 마크 캐시로 scan이 간헐 gap에 레지스트리를 null치지 않게(V2 60s 캐시 패리티) — 선택.

### Fix 4 — 알림 위생
routine transient feed gap엔 대표님 페이징 금지; 지속/진짜 무결성 손실만 페이징(Fix 1의 클래스 분리가 자동으로 이걸 달성 — 피드-transient는 애초에 kill·알림 미발생).

---

## 4. 슬라이스 분해 (각 2-lens[safety-auditor+quant-reviewer] REFUTE + grok 독립검수)

> review_priority 인접(kill·execution·risk). S0(실거래누수/kill 우회/lookahead) 발견 시 즉시 차단. 각 슬라이스 교체 전 오프라인 검증 완료 후 전면 교체(§7-9②).

- **S1 — 실패 클래스 분리(Fix 1)**: `current_reduction`/`_reduce_account`에 `MarkUnavailable` vs 무결성-결함 구분 도입, `_run_kill_sync`가 마크-미가용 단독을 hold로 처리(kill 미trip·알림 억제). 진입은 여전히 fail-closed. 테스트: 열린 포지션 + 마크 stale → kill 미trip·진입 차단·피드 복귀 시 자동 재개 / store 결함 → 현행대로 kill trip. **최중검수(kill authority 변경)**.
- **S2 — 열린-포지션 마크 관용(Fix 2)**: 진입 90s와 분리된 마킹 hold-age. lookahead 미회귀(진입 신선도 90s 불변) 검증이 quant-reviewer 핵심. 테스트: 마크 age 90~600s에서 열린 포지션 마킹 성립·진입 후보는 여전히 stale 배제.
- **S3 — 장기 순단 escalation 경계(Fix 1 경계)**: 마크 미가용 지속 > 임계(D-2) → escalate. 임계·escalate 형태 확정. 테스트: 임계 이하 hold·초과 escalate.
- **S4 — scan 연결 재시도+백오프(Fix 3)**: `_scan_symbol`에 `TransportNetworkError` 재시도 분기. 하머링/자기-ban 부재 검증(백오프 cap). 테스트: 연결 실패 N회 후 격리·백오프 준수·성공 시 즉시 발행.
- **S5(선택) — 단기 last-good 마크 캐시(Fix 3 보조)**: 간헐 gap 흡수. 스테일 오염 방지 가드.
- **S6 — 알림 위생 회귀 테스트(Fix 4)**: transient feed gap에 알림 0, 지속/무결성엔 알림 1.

---

## 5. 대표님 결정 항목

- **D-1 (제품방향)**: 열린 포지션 + fapi 지속 순단 시 최종 정책 = **"kill 대신 진입-보류 hold"**(V2 거동)로 확정? (권장: 예 — kill은 store/account 무결성 손실·장기 순단에만.) *내가 못 정하는 이유: 리스크 정책 소유권은 대표님.*
- **D-2 (임계)**: 열린 포지션 마크 미가용을 "장기(escalate)"로 볼 임계 초 = ? (권장: V2 stale-block 패리티 **900s**, 마킹 hold-age는 그 이하 tiered.) *내가 못 정하는 이유: 리스크 관용도 판정.*
- **D-3 (범위)**: S5(단기 마크 캐시)를 이번 범위에 포함? (권장: 포함 — 간헐 순단이 대표님이 겪은 주 증상.)

---

## 6. 원칙15 형식 요약

- **[원인]** ①scan이 `TransportNetworkError`(연결 실패)를 재시도 안 하고 즉시 심볼 격리 → 마크 미발행(`app/scan.py:343-360`). ②열린 포지션에서 마크 90s 초과 미신선(`observe/capture.py:89`, `app/snapshot_registry.py:86-93`) → reducer `_mark` raise(`risk/portfolio_reducer.py:549`) → `_run_kill_sync` except가 `reducer:unavailable` kill trip(`app/ticks.py:477-492`). 관측 공백을 무결성 손실과 동일 클래스로 처리한 것이 근본. 직전 kill-flap 수정들은 클럭/부팅 축만 커버, mid-session 연결 순단은 미커버(`app/ticks.py:345-347`).
- **[수정 내용]** 설계만(구현 미착수). Fix1 관측공백↔무결성손실 클래스 분리(마크-transient=hold, kill 미trip). Fix2 열린-포지션 마킹 스테일 관용 확대(V2 900s 패리티, 진입 90s 불변). Fix3 scan 연결-실패 재시도+백오프(V2 governor). Fix4 알림 위생.
- **[영향 범위]** review_priority: `app/ticks.py`(kill_tick), `risk/portfolio_reducer.py`, `app/snapshot_registry.py`, `app/scan.py`. 안전 불변(실거래 차단·kill 무우회·lookahead·exit 불차단) 전부 제약으로 보존.
- **[검증 결과]** 코드 근거 전량 file:line 인용(추정 0). V2 대조 = 5dbc104^ 실코드. 설계 문서 = 본 파일. **구현·테스트·커밋은 별도**(설계 먼저 — 대표님 D-1~D-3 결정 후).
- **[남은 위험 요소]** ①Fix2 스테일 관용 확대는 열린 포지션을 최대 hold-age만큼 스테일 가격으로 마킹 — equity/drawdown 순간 부정확(보호 STOP resting이 기계적 바닥이라 허용가능하나 임계=D-2 판정 필요). ②라이브 로그 미열람 — 429/418 부재(자기-ban 기각)는 코드기반 판정, 로그로 최종 확증 권장. ③fapi 도달 불가 자체는 외부(코드 무관) — 시간 경과로 복구.

---

## 7. 구현 완료 (2026-07-21 저녁 세션)

**상태: 구현·검수·테스트 완료 → 배포 대기(대표님 재시작 승인).** 근본원인은 실측 재검증됨 — fapi.binance.com(선물)만 **간헐** 도달불가(TCP는 연결·TLS 핸드셰이크 stall — self-ban 아님·DNS 아님, 한국 ISP/geo 선물 간섭 유력). 스팟(api.binance.com) 정상. 봇은 fapi 복귀 시 **자동 재개**(실측: 12:18 정지 → 18:21 healthy 재개·kill_entries=False). V3 코드 결함 = 그 순단을 킬-스팸/재시작함정으로 증폭한 것.

- **S1(Fix①)**: `_mark` 5개 raise → `MarkUnavailable`(ValueError 하위). `ticks._run_kill_sync`가 `except MarkUnavailable`(except Exception 앞)로 HOLD — durable kill 미트립·기존 kill 미해제. 무결성 손실(store/account)은 여전히 durable kill.
- **S3(Fix①경계)**: `_MARK_UNAVAILABLE_ESCALATION_SECONDS`=900s 지속 시 escalate. `_mark_unavailable_since` 타이머(성공 시 리셋).
- **S2(Fix②)**: kill 경로만 `current_reduction(mark_hold_max_age_seconds=900)` — 열린-포지션 마킹 관용 확대. 진입 경로 `current()`는 90s 불변(lookahead). registry `current(max_age_seconds=)` future-guard 무완화. **주의: S2(900s)+S3(900s) 가산 → 최악 ~1800s** (resting SL·진입 fail-closed로 bound).
- **S4(Fix③)**: `scan._scan_symbol`이 `TransportNetworkError` 재시도(base0.5·cap2.0·max3, deadline 예산 가드). blip만 흡수.
- **S6(Fix④)+가시성**: 킬-스팸 제거 + **`notify_feed_gap`(엣지 1회)** 신설 — `_observe_scan`이 전 심볼 실패 2 tick 지속 시 "데이터 피드 순단" 1회, 복구 시 "복구" 1회. 대표님 가시성 유지·스팸 0.

**검수**: 2-lens 적대(safety-auditor+quant-reviewer) **S0=0·apply now**. findings 반영: S3 거짓 dial 주석 교정·가산 시간창 문서화. 미반영(비차단 follow-up): 단일심볼→포트폴리오 kill suspension(per-symbol 격리)·future-frame HOLD 로그 구분·scan connect-overshoot 예산 테스트.
**테스트**: `tests/auto_trade` **2819 passed, 0 failed**. 신규: MarkUnavailable HOLD/escalate/recover·registry wide-bound(4)·scan network-retry(3)·feed_gap 알림(3).

---

## 8. 후속 조사 — 유령 포지션 + 정산 정리 미완결 (2026-07-21 밤)

네트워크 수정 배포 후 드러난 `recovery:protective_only` 킬을 추적한 결과(별개 사안):

### 8.1 유령 포지션 (자가 해소됨)
- BNBUSDT `scenario-95f3f27`·DOGEUSDT `scenario-ae4caa9d` 가 **09:42:00 보호 STOP 체결로 전량 청산**되어 `shadow_account_fills` 에 손익 확정(BNB **+$106.53 / +3.11R**, DOGE −$8.59 / −0.60R)됐으나, `shadow_account_positions` 행이 **은퇴되지 않아 유령**으로 잔존(`position_version=2` = entry+TP1 까지만, 청산 mutation 없음).
- 결과: 활성 보호 STOP 0 → protection_debt = 전량 → `recovery:protective_only` 킬 **정상 발화**(무보호 감지). manage 는 `scenario_expired·no_stop_candidate` 로 공회전.
- 순단(12:18)·재시작(18:xx) **이전(09:42)** 발생 → 네트워크 이슈와 무관. 네트워크 수정이 `reducer:unavailable` 스팸을 걷어내며 **가려져 있던 진짜 킬 사유를 드러낸 것**.
- **재시작 후 자가 해소**: boot reconcile 의 보호 재무장 + exit 레인이 유령을 정상 은퇴. **재청산 fill 0건 → 손익 중복계상 없음**(검증: 청산성 fill 이 09:42 원본 1건씩만). kill 해제·신규 진입 재개 확인.
- **미해결(정직)**: 09:42 당시 은퇴가 왜 누락됐는지 **정확한 코드 라인 미확정**. `record_execution_batch` 는 단일 트랜잭션(fill+마커+DELETE)으로 원자적으로 보여 모순이 남고, 유령 실물이 이미 정리되어 라이브 재현 불가. **갭은 "복구가 boot 전용"** — mid-session 유령은 재시작 전까지 stall.

### 8.2 outbox 정산 미종료 (코드 근본 확정 → 수정)
- **근본**: `terminalize_unknown_orders` 는 `state=UNKNOWN_RECONCILE` 만 훑는데, 자체 docstring 이 밝히듯 섀도우 venue 엔 그 상태를 만드는 producer 가 없어 **영구 dormant**. 즉 **체결/취소로 resolved 된 보호주문의 READY outbox 를 종료시키는 sweep 이 부재** → 무한 누적(라이브 실측 ready 314건: 취소 242·체결 14·활성 4 / claimed 188).
- **수정**: `SqliteEffectStore.terminalize_settled_orders()` 신설 — projection 이 TERMINAL(FILLED/CANCELED/REJECTED/EXPIRED)인 **READY + action=protect** 행만 `TERMINAL` 로 종료. **state-only**(포지션·fill·예약·equity 무기록), 멱등. `ticks._run_calibration_sync` 에서 주기 실행(fail-soft 격리).
- **§3-J 잠재결합 제거**: `reap_expired_reservations` 가 RESERVED 예약을 outbox `state IN (READY, CLAIMED)` 조인으로 해제하므로, 예약을 소유한 risk-증가(ENTRY/ADD) 행을 종료하면 cap 이 고아가 된다 → **sweep 을 PROTECT 로 한정**(보호주문은 관리승인 경로라 예약 무소유). 회귀 테스트로 잠금.
- **검증**: 신규 테스트 3종(활성 스톱 불가침·취소 스톱 종료+멱등·예약보유 ENTRY 불가침), `tests/auto_trade` **2822 passed**. **라이브 store 사본 리허설**: ready 314→4(=활성 4 보존), terminal 310, **포지션·fill원장·equity·claimed 전부 불변**, 2회차 0건.

### 8.3 남은 것 (미착수 — 별도 슬라이스 권장)
- **유령 자가복구의 주기화**: 현재 boot 전용이라 mid-session 유령이 재시작까지 진입을 막는다. "fills 로 이미 0 이 된 포지션 행을 재-fill 없이 멱등 은퇴" 하는 주기 패스가 필요(회계 최고 검수 등급 — 재현 근거 확보 후 착수 권장).
- `claimed` 188건의 종료 경로(엔트리 예약 상태기계 소관)는 이번 범위 밖.
