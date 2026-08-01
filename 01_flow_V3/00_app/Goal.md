---
type: design
status: active
updated: 2026-07-16
component: 00_app
tags: [crypto, flow_v3, goal, app, orchestrator, final_form]
authority: final-form Goal (구현 전 SSOT)
code_target: 00_auto_trade/src/auto_trade/app/
reference_live: bot.py · bot_app/{loops,scan,state,background_admin}.py
---

# 00_app — Goal (최종 구현 형태)

> **구축 방법론:** ① 본 Goal(최종 형태) 확정 → ② 세부 구현 계획 → ③ 슬라이스마다 재조사·구체화 후 구현.  
> **본 층은 마지막에 조립한다.** 알파·도면·리스크 본문을 여기 두지 않는다.

---

## 0. 한 줄

**프로세스를 켜고, 정해진 루프만 돌리며, 각 층 산출을 순서대로 호출하는 오케스트레이터.**  
시장 해석·시나리오 발명·사이징·발주 정책의 소유자가 아니다.

---

## 1. 왜 이 층이 있는가

| 없으면 | 있으면 |
|---|---|
| 전략·리스크·브로커가 제각각 `while True` | **단일 런타임 심장** — 재시작·감시·스케줄 한곳 |
| 관측 실패가 봇 전체 크래시 | 루프 단위 fail-soft + 경보 |
| UI가 데이터 SSOT인 척 | UI는 **표면**, 데이터는 01·04·10 |

---

## 2. 최종 구현 형태 (다 됐을 때 모습)

### 2.1 프로세스

```text
PYTHONPATH=00_auto_trade/src python -m auto_trade.app
  ├─ boot: env/mode/kill 로드 (10_infra)
  ├─ asyncio 감독 (Python 3.9 호환, 사망 경보·재기동 예산)
  ├─ scan_loop        ──► 01→02→03→04 (시나리오 적재)
  ├─ scenario_watch   ──► 04 큐 상태 + 05 fire/entry
  ├─ position_loop    ──► 08 manage (체결 후)
  ├─ reconcile_loop   ──► 07 브로커 상태 ↔ 로컬 state (10)
  └─ export/notify    ──► 대시보드·텔레그램 (내용은 01/09 소비)
```

### 2.2 루프 계약

| 루프 | 주기 감각 | 호출 | 소유 데이터 |
|---|---|---|---|
| scan | 분~수 분 | 01 snapshot → 02 levels → 03 opinions → 04 build/enqueue | 없음 (위임) |
| scenario_watch | 초~수십 초 | 04 queue 읽기 → 05 evaluate/fire | 없음 |
| position | ~5s | 08 check_and_act | 없음 |
| reconcile | 분 | 07 positions/orders ↔ 10 state | 없음 |
| admin/export | 분~시 | 대시보드 파일·알림 | 스케줄만 |

### 2.3 명시적으로 안 하는 일

- Snapshot 스키마 정의 (01)  
- VPVR/S/R 계산 (02)  
- 전략 의견·시나리오 좌표 (03·04)  
- 존 확증 수학 (05)  
- kill/사이징 정책 (06)  
- REST 서명 (07)  
- 21 상황 표 (08)  
- rollup 정책 본문 (09)  
- 심볼 env SSOT 본문 (10; 읽기만)

### 2.4 UI / 텔레그램

- **표면**: 상태 표시, 수동 명령(`/status`, 스캔 트리거 등).  
- 시장·거시 페이지 내용 = **01 스냅샷 소비 예시**.  
- 시나리오 보드 = **04 큐 소비**.  
- 앱이 “NO PLAN”을 발명하지 않음 — 활성 시나리오가 있으면 그걸 표시.

---

## 3. 입·출력

| in | out |
|---|---|
| 10: mode, symbols, paths, kill path | 프로세스 생존 · 루프 헬스 |
| 각 층 public API | 로그 · 알림 이벤트 (시크릿 없음) |

**공개 API (목표 이름)**

- `run_forever()` / `run_once_scan()`  
- `health()` — 루프·브로커 모드·kill 상태 요약  

---

## 4. 불변

1. cutover 전 라이브 `bot.py`/`bot_app` 삭제 금지.  
2. app 레이어에서 `broker.submit` 직접 호출 금지 (항상 05→06→07).  
3. mainnet 주문 경로·LIVE 플래그 신설 금지.  
4. paper shadow는 대표님 명시 기동 시 장기 실행 가능. 단발 `scan-once`도 같은 public API를 사용한다.
5. WS 이벤트는 enqueue/notify만 가능하고 07 submit을 직접 호출하지 않는다.
6. bounded queue·입력 freshness·loop overrun을 health에 노출하며, stale/unknown이면 신규 위험 증가를 막는다.
7. singleton primitive는 10이 제공하고 00 process entry가 정확히 한 번 호출한다.

---

## 5. 완성 조건

> 2026-08-01 실물 동기화 감사(체크=코드+테스트 실재 확인분만) — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [~] 루프 표가 코드 entry와 1:1 — 코드 레지스트리 실재(`app/worker_group.py:160-262`), §2.2 표가 stale(reconcile은 boot 단계, admin/export 루프 부재)  
- [ ] 각 루프가 하위 층 함수만 호출 (비즈니스 로직 0) — 미달: `app/` 15,010행 중 manage_execution 5,859·entry_execution 1,371 등 도메인 로직 상주, arch test는 5파일만 검사  
- [x] thread supervisor 또는 동등 감시 — `app/supervisor.py` + `tests/auto_trade/app/test_supervisor.py`  
- [~] supervisor와 다른 failure domain의 외부 process liveness 검사 — `crypto_ctl.py:374` 간접 추론만, heartbeat artifact·상시 watchdog 부재  
- [~] loop×store 쓰기 권한·failure matrix·bounded backpressure 테스트 — crash matrix 실재(`test_shadow_x10_crash.py` 10종), bounded backpressure 부재  
- [x] paper/testnet only boot 검증 — `RuntimeMode`=SHADOW 단일 + `test_config_endpoints.py:25`(live mode 표현 불가)  
- [x] 대시보드/텔레그램이 01·04를 읽기만 함 — `crypto_reader.py:2480` RO 직독 · `telegram_desk.py`(kill authority만 mutate) + `test_telegram_desk.py`  

---

## 6. 참고 (라이브)

`bot_app/loops.py`, `scan.py`, `state.py`, `background_admin.py` — 오케스트레이션 패턴 참고. 이관 시 **얇게** 재조립.

---

## 7. flow_V2 하베스트 반영 (2026-07-16)

- **singleton flock 부팅 불변**: `acquire_or_exit()`의 flock·보유 FD·exit 2 의미를 이관한다. PID는 진단 정보일 뿐이고 stale unlink/PID-alive 판정은 하지 않는다. V3에서는 singleton OFF 토글을 이식하지 않는다.
- **TaskSupervisor + 외부 liveness**: 등록=scan/watch/manage/reconcile/safety, 사망 시 제한 재기동+경보. supervisor 자신은 자기 사망을 복구할 수 없으므로 1h heartbeat를 최종 백스톱으로 과장하지 않고, 10의 외부 watchdog이 5분 이내 health stale을 감지한다.
- **WS fast-path = enqueue-only / notify-only**: WS 급변 이벤트는 즉시 발주 없음(enqueue만), 주문은 항상 05→06→07 폴링경로 재사용. §4 불변에 "WS 급변→즉시발주 금지" 추가(단일주문경로 우회 벡터 원천 차단). fast_path 켜도 order-path 무관 계약 테스트 필수.
- **대시보드 export = display-only + net-R SSOT**: trading-state read-only 로드 → `reconstruct_positions` net-R 복원 → **atomic(tmp→replace) write**. **gross R을 net 자리에 쓰지 않는 명시 가드**(degraded fallback만 `avg_r_basis` 라벨). 대시보드 유일 write=자신 JSON(order-path mutation 0).
- **가져오지 말 것**: event-bus 전면전환(코어6엔 loop 충분, 재작성 리스크>이득) · ML meta-model 신설·multi-agent LLM 확장(Profit Mirage) · broker Protocol 밖 `_mode=="paper"` 분기 누수 이식.
