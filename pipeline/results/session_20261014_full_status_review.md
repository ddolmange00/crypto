# 2026-10-14 전체 진행 상황 · 최종 목표 · 매매 논리 · 실거래 연결 · 정리 대상 — 팩트 기준 전수 정리

> **후속(10-15 00시)**: 아래 「본트리 v59」 상태는 10-15 00시 엔진 v63(v60~v62 포함) 본 트리 병합으로 바뀌었다(빌드 전, 상주 미배포). 조치 기록 = `session_20261014_pre_shadow_s1_fixes.md`.

> 정민님 지시(2026-10-14): "전체 진행상황 파악하고 지금 시스템 최종 목표 형태와 지금까지 구현된 사항, 더 남은 부분 전부 보기 쉽게 정리. 추측 말고 팩트. 매매 논리·전략·시나리오·진입·포지션관리 로직 자세히, 보완점. 실거래 연결 방법. 데드코드·불필요·과복잡 정리 방안."
> 읽기 전용 조사다. 코드·설정·운영 상태를 바꾸지 않았고 프로세스를 띄우거나 내리지 않았다. 이 파일 1개만 새로 썼다(AGENTS §6).
>
> **네 가지 "현재"를 구분한다.** 표의 「출처」열은 아래 중 하나다.
> - `명세` = STRATEGY.md 결정 D-xx · ARCHITECTURE.md · PLAN.md
> - `본트리 v59` = `C:/Users/ddolm/orca/crypto`(브랜치 backtest-v2-5s-checkpoint, 58bb645c), 10-12 20:23 상주 배포본
> - `wt_hier v62` = `C:/pt/wt_hier`(브랜치 v3/v61-pipeline, 6c01e557, 16커밋 앞), **미병합·미배포**
> - `실측` = 이 세션에서 직접 읽은 프로세스·원장·파일 상태(2026-10-14 14:0x KST)
>
> 근거 문서: `C:/pt/wt_hier/docs/architecture/trading_pipeline_v3.md`(10-13·14, 설계↔코드 1:1 대조, 규칙 107행 · 결함 ⚠-1~14 · 미구현 ❌-1~13 · 결정 Q1~Q15 · §10 v61/v62 현황). 이 문서를 다시 쓰지 않고 그 위에 실측과 미확인 파일 판독을 얹었다.

---

## §1. 실측 현재 상태 (2026-10-14 14:0x KST)

### 1-1. 가동 상태

| 항목 | 값 | 근거 |
|---|---|---|
| **Rust v3 상주(native resident, v59)** | **미가동**. 마지막 run 10-13 20:26 기동 → 22:38 정상 정지(`stop_reason = StopFile`, 파일 내용 "ctl native graceful stop") | `./ctl --backend native bot status` · `data/runtime_v3/lifecycle/resident-31db918c….json` |
| 정지 사유 기록 | **미발견**(범위: `C:/pt/wt_hier/pipeline/results/session_2026101[34]*.md`, `logs/native_resident.log`). 시각상 10-14 02:26~04:25 v62 시험 슬롯(-j1·BelowNormal) 직전이지만 이것은 추정이다 | `session_20261014_indicator_layer.md` §5 |
| v59 상주 실가동 기간 | 10-12 20:23 → 10-13 20:23(24h `DurationElapsed`) → 20:26 재기동 → 22:38 정지. 합계 약 26시간 | lifecycle `resident-e6ca26e9…json`·`resident-31db918c…json` |
| **v59 상주 매매 결과** | **캠페인 0 · 체결 0 · 실현 0 · 수수료 0**(두 run 모두 `campaigns_seen 0`). 자산 10,000 USDT 불변 | 같은 report json `economics` |
| v59 원장 내용(10-06 seed~10-13 13:38 UTC) | 5,274행 = LevelEvent 2,413 · MapRevision 912 · CapabilityDegraded 838 · CapabilityRecovered 516 · RetentionApplied 390 · FundingSettled 110 · AccountingBoundary 54 · Checkpoint 31 · **PackageEvaluated 9** · AuthorityChanged 1. **카드·주문·체결 행 0**(근거: 위 10종이 원장 kind 전부이며 ScenarioRevision·FillObserved·주문 kind가 없음. 비교: v59 11일 재생은 PackageEvaluated 15,826행) | `data/runtime_v3/ledger.sqlite3` RO 조회 |
| 권한(kill) | native: `CLEAR`, epoch 2(10-12 20:44 kill-clear 적용). Arm A: `KILL_FLATTEN` epoch 103(09-23 /kill 래치, 영구 정지 상태라 의미 없음). ctl은 둘을 "불일치"로 표시 | `./ctl bot status` 두 backend |
| 상주 건강 신호 | 체크포인트 36.6MB(`size_alert=true`, 경보 8MB) · tape_maintenance `last_error = "P3 Tape seal refused: P0Pressure"` · `ORDERBOOK_L2 MISSING/RECOVERING` 반복(v58부터, 1,095행/45h) | `logs/native_resident.log` 끝 · map_hierarchy §20 |
| **Arm A Python 봇** | 영구 정지(D-36). 2026-09-23 14:24:01 KST 마지막 로그, `runtime phase -> failed`. 열린 포지션 0 | `./ctl bot status` · STRATEGY D-36 |
| surface(읽기 전용 API) | `:9113` LISTENING, PID 21124 = **`rust/target/debug/crypto-surface.exe`(debug 빌드)**, readmodel = `data/runtime_v3/readmodel` | `netstat`·`Get-CimInstance` |
| 구 Python 데스크 `:9103` | 미청취 | `netstat` |
| 보조 프로세스 | `scripts/ops/crypto_book_relay.py --run`이 **2개 동시**(PID 22316 `.venv-win`, PID 13612 시스템 Python312). `crypto_macro_refresh.log` 10-14 13:27 갱신 | `Get-CimInstance` · `logs/` |
| 디스크 | C: 953GB 중 여유 **82GB(92% 사용)**. ARCHITECTURE §3-7 디스크 게이트 = 여유 ≥ 115GB → **게이트 미달** | `df` · ARCH §3-7 |
| `data/` 68GB 구성 | `auto_trade_runtime` **51GB**(Arm A 레거시: runtime.sqlite3 22G · source_availability 12G · ollama_desk_brief 7.8G · liquidation_estimates 3.3G · capture_completeness 2.7G) · `runtime_v3_archive` 9.2GB(16세대, v58_20261010a 3.8G · v58_20261012a 3.4G) · `runtime_v3` 2.3GB · `replay_archive` 2.0GB · `lake` 1.9GB · `replay` 1.6GB | `du` |
| 빌드 산출물 | `rust/target` 5.2GB(본 트리) + 작업자 전용 `C:/pt/target_wt`(미측정) | `du` |
| 로그 | `logs/v3_runtime.log` 330MB(Arm A, 09-23 종료) · `crypto_desk_boot.log` 17.8MB(09-26) · `native_resident.log` 294KB | `ls -la logs/` |

### 1-2. 코드 트리 상태

| 트리 | 브랜치·커밋 | 엔진 | 상태 |
|---|---|---|---|
| 본 트리 `orca/crypto` | backtest-v2-5s-checkpoint · 58bb645c(10-12) | `crypto-runtime.kernel.v59` | 배포본. **미커밋 10파일**(+349/−98): `ui/desk/src/lib/{desk,data,shell,scenario-projection}.js`·`desk.css`·`readmodel.generated.ts`·`SCREENS.md`·`tests/v3/desk_projection.mjs`·`research/lab/.../timeframes.py`·`session_20261010_recovery_apply.md` = 10-13 "데스크 관찰 차트 = 엔진 지도" 작업(배포는 v60 상주 뒤로 미룸) |
| `C:/pt/wt_hier` | v3/v61-pipeline · 6c01e557(10-14 04:46) | **v62** | v60(D-47~D-55) + v61(D-56~D-68) + v62(D-69~D-74) 전부 포함. 작업 트리 clean. **본 트리에 미병합, 미배포, 새 genesis 필요** |
| `C:/pt/wt_ladder` · `wt_m15` | v3/ladder-d53 · v3/resident-m15 | v60 조각 | v61-pipeline 계보에 병합됨(브랜치만 남음) |
| `C:/pt/wt_i43f`·`wt_i43f2` | detached 149e308a · 5bf69b4f | v44 시기 | I43 F 작업 잔여(10-05) |
| `wt_live_ui_polish`·`wt_ui_current_polish`·`wt_ui_vnext` | gpt/* 3개 | — | 09-22 UI 시안 |
| `orca/crypto-baseline-ab`·`crypto-scenario-v1` | 20bf76ed(detached·feature/scenario-intelligence-v1) | — | 9월 연구 트리 |
| 브랜치 수 | 30+ (그중 `worktree-agent-*` 10개) | — | 과제 C(§8) |

### 1-3. 경제성 증거 (전부 "이익 증거 없음")

| 구분 | 수치 | 성격 | 출처 |
|---|---|---|---|
| v59 상주 26h(10-12~13) | 캠페인 0 | 실가동, 매매 자체가 0 | 실측 |
| v59 11일 재생(BURNED 2026-08-20~31, CORE5) | 카드 97 · 주문 17 · 캠페인 3(1승 2패) · 순 **−$72.89** | 기능 확인용 창(I-14: 11일은 근거 아님) | pro_pipeline_v60 §10 |
| v60 MAJOR만 | 카드 416 · 캠페인 22 · 6승 15패 · 순 −$115.51 | 같음 | 같음 |
| v60 전체(MAJOR+SHORT_*) | 카드 1,108 · 주문 207 · 캠페인 69(66종료) · 18승 48패 · 실현 −$150.74 · 수수료 $92.19 · 순 **−$199.38(−2.0%)** | 같음. 손실 축 = NEUTRAL 38건 −$195 · EMERGENCY 표기 54건 −$371(추적 익절 포함) · 승 축 = T1_REJECT_RUNNER 6/6 +$135 | 같음 |
| v61·v62 재생 | 11일 기능 재생·`v62_accept.py` 수락 검사 계획만. **수치 미기록** | — | indicator_layer §5 |
| 3.1년 재생(D-68 기본 창, 2022-08-01~2025-03-27 + 2026-05-15~) | **미실행** | 성과 판정의 1차 과거 근거 | pipeline §8·§9 |
| 장기 A/B v58 vs v59(13구간×2) | 미실행(호스트 공동 큐 대기) | — | map_hierarchy §11 |
| Arm A 역사 | 수수료 798 > 실현 +18 · LAB A 롱 PF 0.548 · PB01 PF 0.639(비용 후 음수) | 영구 정지 사유 | STRATEGY §0-3 09-23 |

---

## §2. 최종 목표 형태 (명세)

### 2-1. 한 줄 목표와 세 영역 (STRATEGY D-39 · §0-1)

| 영역 | 내용 | 완료 판정 |
|---|---|---|
| ② 실행 환경 | 국면·시나리오·진입·관리를 **한 전략패키지로 교체할 수 있는 Rust 단일 커널** paper-shadow 상주 + 데스크 | PLAN 90%·100% 눈금 게이트(아래) |
| ① 연구 환경 | 같은 커널로 재생·백테스트·비교(R10·R11) | ② 인수 뒤 |
| ③ 전략패키지 다수 | 패키지 생성·검증·비교·승격(R12·I33) | 경제성은 플랫폼과 분리 판정(D-40) |

경제 목표: 비용·펀딩·미실현 포함 계좌 성장 M1→M3(D-1), 정민님 목표 "일 10~30%"(I-1, 10-13). 판정 원천 1순위 = **전방 섀도우**(D-42), 과거 재생은 후보 선별(①~⑦)·선택 확인(⑧). 정민님 2026-10-07 지시(세션 메모리 `project-v3-completion-scope`, 저장소 문서 아님): v3 완성 범위 = 섀도우 가동 + 데스크 완전 연결 + UI/UX까지, 5일 soak·경제성은 제외 — PLAN 100% 행은 아직 5일 soak를 게이트에 두고 있어 **문서 간 불일치**(§4-6).

### 2-2. 파이프라인과 crate 10개 (ARCHITECTURE §1)

```
공개 WS/REST → crypto-runtime::live → Tape(write-ahead) → Kernel::step(단일 스레드, 1m barrier)
  crypto-data(봉 SSOT·PIT·호가·mark) → crypto-map(뷰·blocking·LSM·추세·정렬)
  → crypto-scenario(카드·여지 게이트·트리거·레시피·점수) → crypto-campaign(승인·사이징·관리 R0~R19)
  → crypto-shadow(지정가·3-arm 체결·보호) → DurableTransition → crypto-store(원장·레이크·보관)
                                             └→ projection → readmodel → crypto-surface(:9113) → ui/desk(Svelte)
재생 = 같은 Kernel::step에 봉인 Tape 공급
```

| crate | 책임 | src 줄 | tests 줄 |
|---|---|---|---|
| crypto-domain | 타입·수치·시간·정준 인코딩·fingerprint | 7,090 | 2,413 |
| crypto-data | 봉 집계·PIT·호가·barrier(IO 0) | 2,664 | 2,611 |
| crypto-map | 레벨 생산자·뷰·blocking·LSM·추세·정렬(+v62 studies·overlay) | 15,329 | 6,809 |
| crypto-scenario | 카드·트리거·레시피·rank·여지·점수 | 18,730 | 11,763 |
| crypto-campaign | 승인·사이징·관리·PYRAMID·ratchet·회계 | 10,429 | 7,991 |
| crypto-shadow | 지정가·체결·보호·effect gate(private endpoint 0) | 4,031 | 3,642 |
| crypto-store | 레이크·Tape·원장·체크포인트·보존 | 30,489 | 14,279 |
| crypto-runtime | 조립·Kernel::step·live·replay·resident·maintain·CLI | **104,499(395파일)** | 66,651 |
| crypto-surface | Axum readmodel·WS·dist 서빙 | 1,147 | 593 |
| crypto-py | PyO3 순수 함수 | 1,128 | 0 |
| 합계 | | **195,536** | **116,752** |

(본 트리 v59 기준. wt_hier v62는 src 195,957줄.)

### 2-3. 전략패키지 = 교체 단위

패키지 번들(`strategies/packages/<ID>/<ver>/bundle.toml`)이 국면 적격(`regime.eligible_when`)·카드 생성(`scenario.create_when`·limits)·진입 단계(`entry.stages` × 레시피 조건)·관리 바인딩(`management.bindings` build/pyramid/promote/replan)·검증 상태를 한 파일에 선언하고, `crypto-runtime bundle compile`이 IR·해시로 봉인한다. 캠페인은 생성 시 패키지 내용 해시·정책·엔진 버전을 핀하고 자동 교체하지 않는다(D-39).

| 레지스트리 | 활성 패키지 | 출처 |
|---|---|---|
| 본트리 v59 `config/v3/strategy_registry.major_draft.v1.toml` | MAJOR_REJECTION 1.0.12 · MAJOR_ACCEPTANCE 1.0.12 (priority 5, H1·H4, CORE5). `strategy_registry.v1.toml`은 `active = []` | 본트리 |
| wt_hier v62 레지스트리 | MAJOR_* 1.0.15 · SHORT_REJECTION/ACCEPTANCE 1.0.2(M15·H1, priority 3) · IND_PULLBACK 1.0.0 · REFERENCE_* 0.53.0 | indicator_layer §4 |
| 후보 9종(A·A5·A6·B·BM2·C1·C2·L1·CTR) | DRAFT·비활성·경제성 미측정(10-12 사전 등록) | `strategies/packages/` |

### 2-4. "끝"의 정의 — PLAN 눈금 게이트

| 눈금 | 수용 게이트(요약) |
|---|---|
| 90% | 내용 해시 · 조건/관리 **실제 평가** · 패키지 핀 · PIT/결정론 · revision · 복구 · authority · 저장 인수. M1 독립 |
| 100% | 참조 A/B 실제 판단 차이 · 캠페인 핀 유지 · failure matrix 확장 · 5일 soak(예산·divergence 0·저장 plateau) · 복원 · legacy zero |

---

## §3. 지금까지 구현된 것

### 3-1. PLAN 체크포인트 10행 (PLAN §1, 표 갱신 기준 10-05)

| 눈금 | 이름 | 상태 | 비고 |
|---|---|---|---|
| 10% | 기준선 봉인·저장 계약·도구체인·holdout | 🟡 | I20·I20-b·c·d·f·I21-a 중 디스크 게이트(≥115GB) 현재 미달 |
| 20% | 레이크 + domain·수치·시간·봉 SSOT | 완료 | |
| 30% | 지도 생산자 + 이관 동결 | 완료 | |
| 40% | LSM·추세·rank | 완료 | |
| 50% | 카드북 + 트리거·레시피 | 완료 | |
| 60% | 미세구조 + 자본·리스크 | 완료 | |
| 70% | 관리 문법·회계·절제 arm | 완료 | |
| 80% | 섀도우·재생·공개 ingest 기록기 | 완료 | |
| 90% | 전체 패키지 실행 배선 + 24/7 shadow 코어 | 🟡 | I38-a~f 완료 · I39~I43 🟡 · I44 ⬜ · I34-b 🟡(실측상 상주는 10-12~13 26h 가동함) |
| 100% | 데스크·패키지 교체·오류·soak·인수 | ⬜ | I35·I37·I45·I46 ⬜ |

PLAN이 스스로 적듯 "70%는 v3.1 체크포인트 7/10의 기록이고 전체 완성률이 아니다". 새 진행률 숫자는 만들지 않는다. PLAN §2 작업 ID 56행 = 완료 33 · 🟡 9 · ⬜ 14.

### 3-2. 엔진 버전 계보와 결정 D-39~D-74 — 어디에 있는가

| 엔진 | 결정 | 핵심 | 위치 |
|---|---|---|---|
| v44(10-05) | I43 E 단일 원장 | 회계 확정 경계(AccountingBoundary)·writer failure latch | 본트리 |
| v56~v58(10-07) | D-43·D-44 | 지도 앵커·목표 = 상위 TF, 정렬 = 다이얼(게이트 아님), 비상선 여유 0.5→0.1·A_pin | 본트리 |
| **v59(10-12, 배포)** | D-45·D-46 | 장애물(blocking) = 자기 멤버 D1+ 스윙 피벗 ≥2 또는 W1 1개만(기간 레벨·HVN·POC는 비-blocking 참조) · 추세 결손 1봉 이어 읽기 · W1 워밍업 50주 · near_major = MAJOR ∧ blocking | 본트리 |
| v60 | D-47~D-55 | 카드 기준점 = **닿은 뷰**(blocking은 T1·T2·room에만) · TF별 구간 폭(뷰 ≤ 1·A_s) · **분 단위 장전**(마감 안 기다림) · M15 시나리오 TF(opt-in) · 목표 사다리 NEXT_ZONE·단기 패키지 SHORT_* · 시간 손절 없음 · **SCOUT 사다리 3다리 30/30/40(계획된 물타기)** · **진입 점수 층**(문헌 사전 로그오즈·기대R 관문·등급) · 빈 기록 축소 | wt_hier |
| v61 | D-56~D-68 | 승자 과소 적재 해소(미체결 SCOUT 예산 → CONFIRMATION 이월, 지정가 = 최우선 호가) · 같은 심볼·방향 캠페인 1개 + 깨진 레벨 재진입 금지 · H4 반대 = 역추세 플레이북 · 점수·여지 게이트 구멍 · one-way 판정 소비 · TRAIL_STOP 사유 분리 + 추적 단계 여유 0.25 · 점수 등급 = 위험 0.5~3% · 국면별 가중치 · 외부 데이터 5특성(OI·펀딩·CVD·포지셔닝·DVOL/RS) · 구간 강도 특성 · 진입 빈도 감시(15~30/일) · 검증 창 ≥1년 | wt_hier |
| **v62(10-14, wt_hier 최신)** | D-69~D-74 | 지표 층: VWAP·EMA 보조 구간(overlay view) · IND_PULLBACK 패키지(구간 사이 지표 눌림 진입) · 지표 점수 특성 7(가중치는 돈치안·분기 시각 불균형만) · 역추세는 확인 진입만(SCOUT 금지, 예산 이월) · 진입마다 점수 기록 | wt_hier |

### 3-3. 설계↔코드 대조 결과 (trading_pipeline_v3.md, v60 기준 107행 → §10 v62 반영)

| 상태(v60 시점) | 행 수 | v62에서의 처리 |
|---|---|---|
| ✅ 명세 = 코드 | 67 (작성자 직접 확인 12 · 조사 에이전트 file:line 55) | 유지 |
| 🟡 부분 | 16 | 일부 문서 개정 남음(§4-5) |
| ⚠ 결함 | 14 | **⚠-1~8 코드 수정됨**(D-57~D-62, 커밋 cf899561·2ee10213·aef807a2·8042866f·3c18a414·ebfd1ce6·cc13dbfb) · **⚠-9~13 미처리**(D-56: 별도 명세 예정) · ⚠-14 수정 |
| ❌ 미구현 | 13 | ❌-1·2·3·5·8 코드 있음 · ❌-4 일부(P6=D-71, P2=D-73 있음, **P3 되돌림 숏·P5 RVOL+CVD 돌파 트리거 없음**) · ❌-6 일부(상대강도 있음, 도미넌스 없음) · ❌-7·9·11·12 미구현 · ❌-10·13 일부 |

v62 시험(indicator_layer §5, 10-14 02:26~04:25): 실행 파일 177개 전부 실행 · 5개 crate 실패 = `recipe_packages` 6건(worktree CRLF, 기존) · runtime 실패 52건(기존 실패 목록·v59 arm 고정·환경) · **새 실패 2건**(`i47_identity` map 해시 = D-70 의도 변경, `major_structure` 1.0.14→1.0.15 고정) 둘 다 고쳤으나 **재실행 전** · crypto-py `MemberSource::IndicatorLine` 분기 누락을 고쳤으나 **미확인** · `safety_invariant_check.py` 통과.

### 3-4. 운영 기반(본트리에 실재, 실측으로 확인된 것)

| 것 | 상태 | 근거 |
|---|---|---|
| 상주 bootstrap 9단계(configuration → … → public-market-loop) · 복구(checkpoint·Tape·WAL) · 체크포인트 매시 | 10-13 두 run 통과 | `native_resident.log` |
| kill 권한 경로 `./ctl bot kill-manual/kill-clear --backend native` → inbox → 원장 AuthorityChanged | 10-12 20:44 적용 확인 | map_hierarchy §20 |
| surface readmodel 12축(`/api/v1/rm/{axis}`) · ui/desk 7화면(brief·obs·trade·strat·bt·sys·log) | surface 가동 중(debug) | §1-1 · SCREENS.md |
| 데이터 수집: 봉·마크·펀딩·OI·포지셔닝·거시 달력·DVOL·공포탐욕·스테이블·COT(I38·I47) | 레이크 적재됨. **판단에 쓰이는 것은 봉·마크·펀딩(비용)·달력·호가(체결)만**(v59) | pipeline §3 |

---

## §4. 남은 것

### 4-1. 즉시 결정·승인이 걸린 것

| # | 항목 | 왜 막혀 있나 | 결정자 |
|---|---|---|---|
| 1 | **상주 재기동**(v59 그대로 또는 v62) | 10-13 22:38 정지 뒤 미가동. 재기동은 승인 사항(AGENTS §7) | 정민님 |
| 2 | **v62 병합·배포**(wt_hier → 본 트리, 새 genesis, 킬 해제) | pipeline §8 순서 중 ①STRATEGY 개정(결정 표 완료 D-56~D-74 · 본문 개정 잔여 §4-5) ②결함 수정(⚠-1~8 완료) ③미구현(일부) ④v61 기본값 커널 통합 시험(일부) ⑤독립 검수 1회(미실행) ⑥release 빌드 ⑦**3.1년 재생(미실행)** ⑧배포 승인 | 정민님 |
| 3 | 데스크 10파일 미커밋(10-13 "엔진 지도") | v60 상주 뒤 배포로 미뤄 둠. v62 readmodel 스키마와 함께 빌드 필요 | lead |
| 4 | 디스크 게이트 미달(82GB < 115GB) | OWN-I(09-24 승인)대로 `data/auto_trade_runtime` 51GB 처분 = 매니페스트 → 보관·대사 → 별도 삭제 호출 3단계. 아직 0단계 | 정민님(최종 삭제) |
| 5 | Q12 백테스트 5년 | 잠금 해제(VALIDATION·B08)는 정민님 결정. 권고 = 3.1년 진행 | 정민님 |

### 4-2. PLAN 열린 작업 ID

| ID | 눈금 | 내용 | 상태(PLAN 기재, 10-05) |
|---|---|---|---|
| I39 | 90 | 커널 식별·PIT·측정 신뢰 차단점 | 🟡 golden 재동결·debug/release 대조·상주 예산 미실행 |
| I40 | 90 | 전체 패키지 schema·컴파일 IR | 🟡 |
| I41 | 90 | 활성 레지스트리·선택·핀·교체 | 🟡 교체 E2E 인수 남음 |
| I42 | 90 | 국면·시나리오·진입 조건 실제 배선 | 🟡 |
| I43 | 90 | 관리·승격/재계획 revision·대기 주문 정합 | 🟡 |
| I44 | 90 | 전체 상태 checkpoint·증분 복구·호환성 | ⬜(실측: 10-06~10 복구 작업으로 상당 부분 구현됐으나 PLAN 미갱신) |
| I34-b | 90 | 상주 입력→커널→shadow·supervisor·inbox | 🟡(실측: 26h 가동) |
| I35 | 100 | surface + ui/desk + 텔레그램 | ⬜(실측: surface·desk 가동, 텔레그램 Rust 알림 경로 없음) |
| I37 | 100 | failure matrix·5일 soak·백업 복원·legacy zero | ⬜ |
| I45 | 100 | 참조 패키지 A/B·교체 E2E | ⬜ |
| I46 | 100 | 패키지 실패·공유 자본·데스크 명령 | ⬜ |
| I33 · I33-p | 연구 | 검증 사다리 · **forward 창 사전 등록**(등록 전엔 섀도우를 M 판정에 못 씀, D-42) | 🟡 · ⬜ |
| R10 · R11 · R12 | 연구 | 연구 실행기 · 통계/체결/펀딩 평가 · 패키지 제작/승격 | ⬜ · ⬜ · 🟡 |

### 4-3. 매매 경로 결함·미구현 잔여 (pipeline §4·§10 기준, v62 뒤에도 남은 것)

| # | 항목 | 영향 | 위치 |
|---|---|---|---|
| ⚠-9 | 전환 위험 hazard `CONFIRMED` 도달 불가(`opposite_accept: false` 고정) | D-38 R7(상위 TF 반대 구조 → 러너 0·PYRAMID 금지) 입력이 막힘. 정민님 I-3 "추세 끝물" 보호 비활성 | `crypto-runtime/src/dump/lsm/lines.rs:421` |
| ⚠-10 | 재생에서 봉 capability를 READY로 하드코딩 | 결손 구간이 정상 데이터로 재생됨 | `replay/inputs.rs:55~65` |
| ⚠-11 | 상주 보조 축(거시·옵션·거래소 간) 시작 시점 동결, 재적재 없음 | DVOL(6h)·프리미엄(2h) 항상 UNKNOWN → D-64 HighVol의 DVOL 조건·D-65 DVOL 특성이 상주에서 0 | `resident/config.rs:240` · `original.rs:33~50` |
| ⚠-12 | 호가 OFI·흡수 생산 0(`books: &[]`) | 이 호스트에서 WS로 유일하게 들어오는 depth가 판단에 닿지 않음 | `replay/driver/step.rs:271~272` |
| ⚠-13 | 관리 R0(회계 불일치)·PROTECT_ONLY·R16 BUILD 행이 상수·None 입력으로 발동 불가 | 명세 관리 행 일부가 죽어 있음 | `manage/input.rs:130,143` |
| ❌-4 잔여 | P3 이탈 후 되돌림 숏("휩쏘 반등 때 숏") · P5 RVOL ≥1.5 ∧ CVD 동조 돌파 트리거 | 정민님 I-8 상황별 대응 2개 미구현(RVOL은 점수 특성만) | — |
| ❌-6 잔여 | 도미넌스 기반 알트 선별 | — | — |
| ❌-7 | 진입 중 실시간 데이터로 청산·축소 | 증가 차단에만 쓰임 | — |
| ❌-9 | 15m 롤링 트림(667일 상한 → 새 genesis 필요) | 운영 | — |
| ❌-10 잔여 | 데스크: 발화 지점·카드별 p·기대R·특성 기여도 표시 | 섀도우 판정을 정민님이 눈으로 못 봄 | readmodel 스키마 개정 필요 |
| ❌-11 | 섀도우 가중치 교정 도구(플레이북별 50건 → 부호 반대면 0) | 재료(D-74 기록)만 있음 | — |
| ❌-12 | 빠른 재생 모드 | 측정 출력만 | — |
| ❌-13 잔여 | v61/v62 기본값 커널 통합 시험 | `kernel_v61_*` 4개는 순수 함수 수준. 통합 픽스처는 전부 v59 arm 고정 | `tests/kernel_fixture/mod.rs:151` |

### 4-4. 운영·인프라 잔여

| 항목 | 근거 |
|---|---|
| Tape 원본 삭제 = native retirement API 구현 선행(현재 `require_generic_removal_authority`가 무조건 거절, 10-07부터) | map_hierarchy §20 |
| 상주 체크포인트 36MB(경보 8MB 초과 상시) · Tape seal `P0Pressure` 반복 | `native_resident.log` |
| surface가 debug 빌드로 가동 중 | §1-1 |
| `crypto_book_relay.py` 2중 실행 | §1-1 |
| 장기 A/B v58 vs v59 · 3.1년 재생 · 호스트 공동 큐(stockbot) 슬롯 | map_hierarchy §11 · pipeline §8 |
| Rust 텔레그램 알림 경로 0(FallbackAlert 등은 원장 기록만) | PLAN OWN-O |

### 4-5. STRATEGY 본문 개정 잔여 (결정 표 ≠ 본문, pipeline §7)

D-47(생성 조건 ①·OBS-04·N1) · D-48(OBS-04 7단계·불변식·T62) · D-44(카드별 표·MGMT-05 등 7곳 0.5·A_pin) · D-52(MGMT-07 "타임스톱 채택"·§20-5) · D-53(§0-3 "v61 후보") · D-50(§5 "TF 2") · D-54(RISK-00 "배수 둘뿐"·I14·D-15) · PARAM-00에 `card.target`·`entry.score`·`entry.quiet_idle_evidence` 행 없음. **본 트리 STRATEGY.md는 D-46까지만** 있다(wt_hier는 D-74까지).

### 4-6. 문서 간 불일치 (사실로만 기록)

| 불일치 | A | B |
|---|---|---|
| v3 완성 범위 | 정민님 10-07 지시(세션 메모리, 저장소 문서 아님): 5일 soak·경제성 제외 | PLAN 100% 행: 5일 soak 포함 |
| 상주 상태 | PLAN I34-b 🟡·I44 ⬜ | 실측: 상주 26h 가동·복구 10-06~10 완료 기록 |
| 결정 범위 | 본 트리 STRATEGY D-46까지 | wt_hier D-74까지 |
| ctl authority 비교 | "불일치/미확인" 경보 | Arm A 영구 정지라 비교 자체가 의미 없음 |

---

## §5. 실제 매매 논리 — 지도 → 추세 → 카드 → 장전·발화 → 점수 → 사이징 → 주문 → 관리 → 청산

기준 = **wt_hier v62 코드**(배포본 v59와 다른 곳은 「v59」로 표시). file:line은 `C:/pt/wt_hier/rust/` 상대 경로이며 pipeline 문서가 확인한 것을 그대로 인용한다. pipeline 문서 §9가 "열지 않았다"고 적은 파일은 이번 세션의 에이전트 판독 결과(§5-12)로 보완한다. 그 외는 "확인됨"으로 올리지 않는다.

### 5-1. 한 분(1m barrier)의 처리 순서 (`crypto-runtime/src/kernel/mod.rs::step_with_current_quotes` :512~657)

```
① 이벤트 정렬·펀딩 관측 → ② 권한(kill)·capability → ③ 시장 입력(봉·마크·호가) → ④ 패키지 활성
→ ⑤ 펀딩 정산 → ⑥ 진입 체결·대기 손절·보호 평가(신규보다 먼저)
→ ⑦ 심볼별 봉 적용·지도·LSM(BTC 먼저) → ⑧ BTC 컨텍스트 → ⑨ 시나리오 책(카드 생성·개정·장전)
→ ⑩ 캠페인(진입 단계·점수·사이징·승인·관리 R0~R18) → ⑪ 회계 결합·퍼널 → ⑫ 해시 체인 원장
```
늦은 봉(late)이 있는 분은 catch-up만 하고 진입 0(소급 진입 금지, T93).

### 5-2. 입력 (OBS-01·02)

| 규칙 | 코드 | 상태 |
|---|---|---|
| 1m 확정봉이 유일 원천, 상위 TF(5m·15m·1H·4H·D1·W1·MO1)는 메모리 파생, 판단은 확정봉만(PIT) | BarBook `read_closed` · `kernel/symbol.rs:522~525` | ✅ |
| TF별 최소 이력(D1 365 등) 미달 = NOT_READY, 신규 0 | `book/create.rs:70~80` | ✅ |
| mark 사슬 S1 WS markPrice(이 호스트 프레임 0) → S2 REST premiumIndex 5s → S3 markPriceKlines → S4 last 1m | `live/sources.rs:44~49` · `kernel/symbol.rs:349~394` | ✅ |
| 15m 레인은 M15 바인딩 패키지가 있을 때만(D-50) | `strategy_registry/bootstrap.rs:182~189` | ✅(롤링 트림 ❌-9) |

### 5-3. 지도 — 레벨·구간(뷰)·blocking·강도 (OBS-03·04, D-45·D-47·D-48·D-70)

| 단계 | 규칙 | 코드 |
|---|---|---|
| 생산자 | 스윙 피벗 클러스터(k: 1H 4·4H 4·D1 5·W1 2·15m 3) · VP HVN/LVN/POC(창 1H 168·4H 180) · 기간 레벨(PDH/PDL/PWH/PWL/PMH/PML) · naked POC · 라운드(강도 보정) · 청산 압력(보정자) | `crypto-map/src/producers/*` |
| 뷰 7단계 | 멤버(available_at ≤ T) → 피로도(τ > 3인 sTF MINOR 제외) → 단일 연결(간격 ≤ 0.5·A_s) → core_cap 분할(> 1.0·A_s) → 극점형 밴드(HIGH [p−w, p]·LOW [p, p+w]·CENTER) → 겹침 자르기·흡수 → 신원(부모 level_id, sub) | `views.rs`(§5-12 판독) |
| **D-48 TF별 폭**(v60+) | 멤버 밴드 = 0.5·min(ATR_멤버TF, 1.0·A_s), **뷰 폭 ≤ 1.0·A_s**. v59는 모든 멤버에 카드 A_s 하나(폭 상한 2·A_s+k·min_w) | `views.rs:44~61, 458~481` · `policy.rs:258~261` |
| **D-45 blocking** | 자기 멤버에 TF ≥ max(sTF, D1) 확정 스윙 피벗 **≥ 2개** 또는 W1 스윙 1개 → blocking(앵커·T1·T2·여지 계산용 장애물). 기간 레벨·HVN·naked POC·D1 피벗 1개짜리는 **비-blocking 참조**(지도·LSM·관리에 남음) | `blocking.rs:437~467` · `policy.rs:205` |
| 등급 | MAJOR ⇔ D1+ 기간·피벗 포함 ∨ (4H 멤버 ≥ 2 ∧ 반응 ≥ 1·ATR_4H) ∨ 부모 MAJOR | `blocking.rs:135, 385~391` |
| 강도 | 순위 튜플(최고 TF·TF별 멤버 수·스윙·기간·매물대). v59·v60 = 표시만. **v61 D-66 = 점수 특성 `strength`**(강 +1/약 −1, 가중 10~15, 게이트 아님) | `views/strength.rs` · `score.rs` |
| **D-70 보조 구간**(v62) | 레인 마감마다 지표 선을 구간으로: M15 = EMA20·당일 VWAP / H1 = EMA20·50·당일·주간·앵커드 VWAP(4H+ 스윙) / H4 = EMA20·50·주간·앵커드(D1+ 스윙). VWAP 원천 = 확정봉 (H+L+C)/3 × 거래량. 재지정 금지, 자기 LSM 트랙 | `crypto-map/src/overlay.rs`(714줄) · `studies.rs` |

### 5-4. 레벨 상태기계 LSM (OBS-05) — 시나리오 4종의 엔진

상태 6개 `IDLE·APPROACHING·TESTING·HELD·BROKEN_PROV·EXPIRED`, (level_id#sub, sTF)마다 에피소드. TOUCH에서 기하 `{lo, hi, mid, ε, A}` 동결.

```
IDLE ─L01 APPROACH(1m 거리 ≤ 1.5·A)─▶ APPROACHING ─L02 TOUCH(1m 범위 겹침)─▶ TESTING
TESTING ─L06 HELD{REJECT·SWEEP·DEPART}(종가 NEAR_OUT ∧ 형태)─▶ HELD ─L17 LEAVE(> 2.0·A)─▶ IDLE
TESTING ─L05 CLOSE_BREAK(종가 BEYOND = 경계+ε 밖)─▶ BROKEN_PROV ─L10 ACCEPT(BEYOND 종가 2개) · L11 ACCEPT(RETEST_HOLD)─▶ IDLE(a 반전, ROLE_FLIP)
BROKEN_PROV ─L14 BREAK_FAIL(종가 ≤ mid)─▶ TESTING(새 에피소드) · ─L13 BREAK_VOID(dwell ≥ 3)─▶ TESTING
TESTING ─L09 TEST_TIMEOUT(dwell ≥ 12)─▶ APPROACHING · HELD ─L15 BEYOND─▶ BROKEN_PROV · HELD ─L16 재접촉─▶ TESTING
```
종가 대역 NEAR_OUT / NEAR_HALF / FAR_HALF / DEAD(경계 밖 ε 이내) / BEYOND. 형태: REJECT(꼬리 ≥ 0.6·범위) · SWEEP_RECLAIM/RETURN · DEPART(≥ 1.0·A) · HOLD_SHAPE · departure_ok(돌파 뒤 1m 3봉이 리테스트 띠 밖). 임계(`policy.rs:472~488`): ε 0.25·A, n_arm 1.5, n_leave 2.0, accept 2봉, retest dwell 3, test dwell 12, shape 0.6, depart 1.0, band 0.15, sep_1m 3. 시나리오 대응: **지지 반등 SB** = a=ABOVE TESTING→HELD ∨ 하향 BROKEN_PROV→BREAK_FAIL · **지지 이탈 SX** = a=ABOVE BROKEN_PROV→ACCEPT · **저항 돌파 RB** = a=BELOW BROKEN_PROV→ACCEPT · **돌파 실패 RF** = a=BELOW TESTING→HELD ∨ 상향 BREAK_FAIL. 행 본문 코드 대조 = §5-12.

### 5-5. 추세·정렬·rank (STATE-01~04)

| 축 | 규칙 | 코드 | 상태 |
|---|---|---|---|
| ① 방향 | EMA20/50 순서 ∧ ATR 정규화 기울기 부호 ∧ HH/HL 구조가 **모두** 일치할 때만 UP/DOWN, 아니면 RANGE/TRANSITION/UNKNOWN. 기울기 창 1H 72·4H 36·D1 45·W1 30·15m 64, 결손 1봉 이어 읽기(D-46) | `trend/mod.rs:125~170, 218~250` | ✅ |
| ② 위치 | 위·아래 가장 가까운 MAJOR ∧ blocking 구역까지 여지, near_major ≤ 1.0·A_s | `trend/location.rs` | ✅ |
| ③ 건강도 | 효율비 ER·되돌림 깊이 → HEALTHY/WEAKENING/BROKEN/UNKNOWN | `trend/health.rs` | ✅ |
| ④ 성숙도 | EARLY/MID/LATE(레그 ≥ 3 ∨ 현재 레그 ≥ 2×중앙값)/EXHAUSTED(LATE ∧ 실패 연장 ∧ near_major) | `trend/maturity.rs` | ✅ |
| ⑤ 전환 위험 hazard | 방어 HL/LH 구역 LSM: TESTING=RISING, BROKEN_PROV=HIGH, 반대 ACCEPT=CONFIRMED | `dump/lsm/lines.rs:421` **`opposite_accept: false` 고정** | **⚠-9 CONFIRMED 도달 불가** |
| map_bias | D1 방향 → RANGE/UNKNOWN/TRANSITION이면 W1 → 그래도면 NEUTRAL | `alignment.rs:53~84` | ✅ |
| 정렬 | flow = 4H. WITH ⇔ 카드 방향 = map_bias ∧ flow ∈ {같은 방향, RANGE} · NEUTRAL ⇔ map_bias NEUTRAL ∨ flow 반대 · AGAINST ⇔ 방향 ≠ map_bias ≠ NEUTRAL. BTC 컨텍스트: BTC MAJOR 저항 TESTING이면 알트 롱 ≤ NEUTRAL | `alignment.rs:94~107, 145~171` | ✅ |
| 정렬 다이얼 | room_min_r 0.8/1.0/1.2 · m_align 1.0/0.7/0.5 · runner_fraction 0.6/0.4/0 | `cards/policy.rs` · `entry/approve.rs:512` | ✅ |
| rank | first-match 5행: hazard HIGH ∨ TRANSITION ∨ TF_CONFLICT → 전부 부 · NEUTRAL(RANGE) → SB·RF 주 · UP ∧ 건강 나쁨 → 전부 부 · UP ∧ HEALTHY ∧ (EXHAUSTED ∨ LATE ∧ near_major) → RF 주 · UP ∧ HEALTHY 그 외 → SB·RB 주 (DOWN은 미러). SECONDARY = SCOUT 0·m_rank 0.7 | `rank.rs:94~119` | ✅ |

정렬은 **게이트가 아니라 다이얼**이다(D-43). 상위 하락이 롱을 막지 않는다. 다만 SHORT_ACCEPTANCE·IND_PULLBACK 패키지는 `eligible_when alignment = WITH`를 패키지 예외로 둔다(D-68 ②·D-71).

### 5-6. 시나리오 카드 (SC-CORE, D-15·D-47·D-49·D-51)

| 항목 | 규칙 | 코드 | 상태 |
|---|---|---|---|
| 짝 2장 | 접근 방향 a=ABOVE → SB(반등 LONG) ↔ SX(이탈 SHORT) · a=BELOW → RF(거부 SHORT) ↔ RB(돌파 LONG). 확률 없음, 주/부 rank만 | `book/create.rs:164~236` | ✅ |
| 변형 | SB-R/S/F · SX-A(SX-C 비활성) · RB-R(RB-C 비활성) · RF-R/U/F | `cards/` | ✅ |
| **기준점(앵커)** | v59: 가장 가까운 blocking 뷰만(실가동 후보 1,710 중 83% NOT_ACTIVE → 카드 0). **v60+ D-47: 레벨 사건이 닿은 그 뷰**. blocking은 T1·T2·여지에만 | `create.rs:213~219` · `targets.rs:54~64` | ✅(직접) |
| **장전 시점** | v59: sTF 마감에만 카드 생성(:17 접촉 → :00 카드, 사이 발화 손실). **v60+ D-49: APPROACH/TOUCH가 있는 분에 즉시 카드**(직전 마감 PIT 맥락). 11일 재생 카드 35 → 1,108 | `driver/kernel_api.rs:164~200` · `kernel/symbol.rs:741~754` | ✅(직접), 커널 시험 없음 |
| 생성 조건 ①~⑧ | 활성 레벨 ∧ T1 산출 ∧ 여지 게이트 ∧ \|entry−E\| > \|entry−I\|+tick ∧ 능력 READY ∧ 중복 키 (symbol, level_id, side, branch) 없음 ∧ rank·정렬 ∧ CORE5 | `create.rs:70~80, 128~161, 298~394` | ✅ |
| 목표 | T1 = 앵커 너머 진입 방향 가장 가까운 blocking(앵커에 붙은 0.25·A_s 조각 건너뜀), T2 = 다음 blocking, 없으면 BLUE_SKY(앵커 먼 경계 ± 직전 레그 높이). **D-51 패키지 `target = NEXT_ZONE`**(단기): 2R 이상 떨어진 아무 뷰, 실제 장애물보다 멀지 않게 | `targets.rs:299~362, 403~495` | ✅(상수 하드코딩 🟡) |
| **여지 게이트** | `u(P) = \|P−E\| + slip + f_m·P + f_t·E` · `cost = f_m·P + f_t·T1_near + slip + fund_rate·P` · `net_room_r = (\|T1_near−P\| − cost)/u ≥ room_min_r[정렬] ∧ target ≥ 3·cost`. 통과 못 하면 카드 미생성(먼 레벨로 건너뛰지 않음). 가격 상한 p* = 이 부등식의 선형해 | `room_gate.rs:103~151` · `risk_geometry.rs:202~344` | ✅(직접) |
| 논지선 I·비상선 E | `I_long = lo − ε` · `E_long = min(I, TOUCH 이후 스윕 저점) − max(0.1·A_pin, tick)`(D-44; v57 이하 0.5). 첫 체결에 동결, 이후 조이기만 | `cards/policy.rs:357` emergency_m 0.10 | ✅ |
| TTL | 15m 24 · 1H 24 · 4H 30 sTF봉(패키지 min). 만료 = 대기 카드 소멸, 체결 있고 미TRIGGERED면 다음 종가 EXIT(SCOUT_UNCONFIRMED) | `create.rs:395` · `lifecycle.rs:54~84` | ✅ |
| 수명 | CREATED → ARMED → TRIGGERED → CLOSED/INVALIDATED/EXPIRED. 짝이 먼저 TRIGGERED ∧ 체결 0 = INVALIDATED(PAIR) | `lifecycle.rs:204~250` | ✅ |
| **one-way·중복** | 열린 캠페인 반대 방향 = DENY `OPPOSITE_CAMPAIGN_OPEN` · 열린 캠페인 T1 구역 진입 억제 · 같은 level·방향 다른 sTF = 캠페인 1개. v59·v60은 판정을 만들고 **개수만 셈(⚠-1)**. **v61 D-61: 승인에 연결** | `arbitrate.rs:158~246` → v61 cf899561 | v62 ✅ |
| **D-58**(v61) | 살아 있는 (symbol, side) 캠페인 있으면 새 캠페인 증가 단계 거절 `SYMBOL_SIDE_OPEN`(추가는 그 캠페인의 사다리·PYRAMID로만) · 손실 종료(EMERGENCY·THESIS·STRUCTURE_STOP·SCOUT_UNCONFIRMED)한 (symbol, level_id, side)는 반대면 접근 또는 조건 충족 전까지 재진입 금지 | 커밋 D-58 | v62 ✅ |
| 패키지 선택 | priority 순으로 regime·create 프로그램이 참인 첫 패키지(MAJOR 5 > SHORT 3) | `strategy_registry/cards.rs:97~216` | ✅ `package_binding` 44/44 |

### 5-7. 장전·발화 — 트리거 문법과 단계 (ENTRY)

| 단계 | 자격 사건 | 주문 가격(post-only, 롱) | 시간 상자 | 코드 |
|---|---|---|---|---|
| SCOUT(40%) 거부형 SB/RF | sTF TESTING ∧ (5m REJECT 꼬리 ≥ 0.6 ∨ 1m 스윕 뒤 5봉 안 되찾기). SB-S/RF-U = BROKEN_PROV 중 첫 5m 재진입 종가 | `min(best_bid, hi + 0.15·A_s, p*)` | 5m 3봉 | `trigger/scout.rs:42~96, 127~188` ✅ |
| SCOUT 돌파형 RB/SX | 15m 종가 ≥ hi + 0.25·ATR_15m ∧ departure_ok(1m 3봉 띠 밖) → 리테스트 띠 resting. 15m 종가 ≤ mid면 취소 | `min(best_bid, hi + 0.15·A_s, p*)` | TRIGGERED·BREAK_FAIL·TTL까지 | `scout.rs:194~242` ✅ |
| **SCOUT 사다리 D-53**(v60+) | SCOUT 발화 시 다리 1 = 지금 가격(peg cap), 다리 2·3 = 구간 안 무효화 쪽으로 n등분한 **고정 지정가**(I 앞·E에서 ε 밖). 수량 30/30/40 = `floor_step(R0·s_SCOUT·w_i/u(P_i))`(깊은 다리가 E에 가까워 수량 큼). AGAINST = 1다리. TRIGGERED이면 남은 다리 취소 | — | — | `entry/trigger.rs:546~580` · `intent/ladder.rs:51~169` ✅(직접) |
| CONFIRMATION(35%) | TRIGGERED(거부형 HELD ∨ 반대 BREAK_FAIL / 돌파형 ACCEPT) | v60: SCOUT 페그와 같음(되돌림 대기) → **v61 D-57: 게시 시점 최우선 호가**(best_bid, BOOK 없으면 직전 1m 종가), 매분 재페그, 미체결 SCOUT 예산 **이월** | 1 sTF봉 | `trigger/confirm.rs`(§5-12) · `entry/trigger.rs:166~222` |
| CONVICTION(25%) | TRIGGERED ∧ sTF 새 HL(k_trail=2) 확정 > I ∧ 현재가 ∈ build zone [hi, hi+0.5·A_s] | `min(best_bid, build_zone_hi, p*)` | 1 sTF봉 | `trigger/mod.rs`(§5-12) |
| **D-73 역추세**(v62) | 점수 플레이북 CounterTrend면 SCOUT 승인 안 함(`COUNTER_TREND_CONFIRM_ONLY`), HELD/BREAK_FAIL 뒤 CONFIRMATION부터, SCOUT 몫 이월 | — | — | `trigger.rs:191 find_next_stage` |
| 단계 재게이트 | 단계마다 실제 지정가로 여지 게이트 재검사, 실패 = SKIPPED(가격 조정·재배분 없음). v60은 사이징 재게이트가 패키지 바닥 1.2를 안 썼음(⚠-5) → **v61 D-60 ②** | — | — | `intent.rs:346~366` · `entry/sizing.rs` |
| 이벤트 창 | CPI·NFP·PCE −5/+15분 · FOMC −15/+30분: 증가 0, 창 안 사건 미소비, 감축·보호는 정상 | — | — | `entry/trigger.rs:358~367` · `event_window_kernel.rs` ✅(직접) |
| 미구현 트리거 | P3 이탈 후 되돌림 숏 · P5 RVOL ≥1.5 ∧ CVD 돌파 · 호가 OFI·흡수(코드 있으나 `books: &[]`로 생산 0, ⚠-12) | — | — | ❌ |

### 5-8. 진입 점수 (D-54 · D-59 · D-63~D-66 · D-72, v60+)

```
플레이북 분류(D-59): SB-S·RF-U → FailedBreak · RB·SX → Breakout ·
                     (방향 ≠ map_bias ≠ NEUTRAL) ∨ (방향 = map_bias ∧ H4 flow 반대) → CounterTrend · 그 외 → TrendPullback
특성(각 −1/0/+1, 미확인 0): D-54 9개(일봉 추세·4h 과열·롱 at 지지·라운드·스윕 되찾기·RVOL·5m CHoCH·고변동·개장 시간)
  + D-65 5개(OI 4h 변화×가격 방향 · 펀딩 극단 역행 |f|≥0.0005 · CVD(kline taker) · 포지셔닝 쏠림 · DVOL/상대강도)
  + D-66 strength + D-72 7개(가중치는 donchian 4H·qh_imbalance만, RSI·BB·슈퍼트렌드·VWAP side·EMA stack은 기록)
가중치 = 플레이북별 사전 로그오즈(×100 정수, 예 돌파 RVOL 40·역추세 CHoCH 40·스윕 30) × 국면 배수(D-64: HighVol → Trend → Range 순 판정)
p0 = 1/(1+R_T1) (무작위 보행 기준) → logit + Σ(가중×특성)/100 → p
기대R = p·R_T1 − (1−p).  기대R < 0 → 단계 거부 SCORE_EXPECTED_R_BELOW
등급: 하(<0.10R) ×0.5 · 중 ×1.0 · 상(≥0.30R) ×2.0 · 최상(≥0.60R) ×3.0 → R0_plan에 1회 곱(D-63; v60은 ×0.5/1/1.5)
```
코드 `crypto-scenario/src/score.rs`(882줄). 특성 수·배수의 코드 대조 = §5-12. 가중치는 백테스트 튜닝이 아니라 문헌·실전 사전값이며 판정은 섀도우가 한다(정민님 10-13, D-74 기록 → §7-1 절차 50건 뒤 부호 검증).

### 5-9. 사이징·레버리지·배분 (RISK-00 · D-18 · D-63)

```
Equity_snapshot = init 10,000 + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현)   (미실현 이익 제외; v60은 마지막 1m 종가 기준 ⚠-14 → v61 수정)
R0_plan = r_fraction 1% × Equity × m_align{1.0, 0.7, 0.5} × m_rank{1.0, 0.7} × 점수 등급{0.5, 1, 2, 3}  — 캠페인 동안 불변
q_stage = floor_step(R0_plan × s_stage / u(P_stage)),  s = SCOUT 0.40(사다리 30/30/40) / CONFIRMATION 0.35 / CONVICTION 0.25
R_filled = Σ체결 q_i·u_i ≤ R0_plan  (PYRAMID 한도의 기준; 미체결 예산 이월은 D-57 1회만)
최소수량·MIN_NOTIONAL(BTC 50·ETH 20 USDT) 미달 다리 = 폐기(올려 맞추지 않음)
레버리지 L* = min(10, 청산가가 E_rt + stress_slip + 0.5·A_s 바깥에 남는 최고 정수), ISOLATED. L* < 1 → DENY LIQ_BEFORE_EMERGENCY
공동 배분: admission_key = (rank 주>부, 정렬 WITH>NEUTRAL>AGAINST, net_room_r↓, sTF 4H>1H, 심볼 순, card_id) 순 탐욕, Σ증거금+수수료 ≤ Equity, 탈락 = CAPACITY_RANKED_OUT
```
코드 `entry/sizing.rs:88~99` · `crypto-campaign/src/sizing/mod.rs:101~128, 342~401` · `feasibility/mod.rs:428~447` · `approval/allocate.rs:159~217`. 1R 보장: 모든 체결분이 E에서 taker 청산돼도 손실 ≤ R0_plan. 레버리지는 수익 배수가 아니라 증거금 효율이다.

### 5-10. 주문·체결 모형 (EXEC, 섀도우)

| 항목 | 규칙 | 코드 |
|---|---|---|
| 지정가 | post-only, 롱 `min(best_bid, 경계+0.15·A_s, p*)`, post-only 거절이면 다음 틱 재페그 | `intent.rs:192~262` · `effects/orders.rs:65~172` |
| 체결 3-arm | TOB(가격 도달) · **trade-through(가격을 관통해야 체결, 보수 arm)** · 큐 모형(aggTrades READY 구간만) | `kernel/protection.rs:152~213` · `crypto-shadow/src/fills.rs:25~41` · `arms.rs:137~142` |
| 스윕 심화 | 게시~체결 사이 스윕이 E 산출값보다 깊어지면 cancel/replace, E·q 재산출·게이트 재실행 | `orders.rs:337~419` |
| 수수료 | maker 0.0002 · taker 0.0005 | 정책 상수 |
| 보호 체결가 | `min(E_rt, 관통 1m 봉 시가) − 비관 slip`(taker) | `protection.rs:216~271` |
| EXIT 순서 | 증가 주문 취소 → reduce-only 청산 → 보호 재무장 | `orders.rs:478~531` |
| taker 진입 | 기본 0(D-31) | — |

### 5-11. 캠페인 관리 (MGMT-00~07) — first-match R0~R19, 평가마다 결정 묶음 1개

우선순위 문자열: **회계·권한·보호 이상 → EMERGENCY → HARD_INVALIDATION → 미체결 증가 정리 → 감축 → 보호 조정 → 승격/재계획 → 신규/추가**.

| 행 | 조건 | 행동 | 코드 상태 |
|---|---|---|---|
| R0 | 원장·재고 불일치 | RECONCILE(증가 0, 보호 유지) | **⚠-13 상수 입력으로 발동 불가** |
| R1 | KILL_FLATTEN 래치 | 전 미체결 취소 → reduce-only EXIT | ✅ |
| R2 | E_rt 관통(mark 1m) | stop 체결 기장 | ✅ |
| R3 | 청산 버퍼 위반 | REDUCE → feasible까지, 불가면 EXIT | ✅ |
| R4 | 보호 PENDING/DEGRADED | <5분 재무장·증가 0 / ≥5분 reduce-only EXIT | v60 기준 시각 결함(⚠-4) → v61 수정 |
| R5 | 짝 발화(핀 기하: 반대 ACCEPT 2봉 ∨ RETEST_REJECT/HOLD) | 증가 취소 → EXIT(THESIS) | ✅ |
| R6 | sTF 종가가 S_close 너머 | EXIT(STRUCTURE_STOP) | ✅ |
| R7 | 상위 TF 반대 구조 CONFIRMED(1H 카드 = 4H, 4H 카드 = D1) | 증가 취소 · runner 0 · PROMOTE/PYRAMID 금지 래치(**EXIT 아님**, D-38) | 행은 있으나 입력 hazard CONFIRMED가 ⚠-9로 막혀 있을 수 있음 |
| R8 | TTL ∧ 미TRIGGERED ∧ 재고 | 종가 EXIT(SCOUT_UNCONFIRMED) | ✅ |
| R9 | 앵커 RISK(진입 구역 1봉 반대 BEYOND 종가) | BUILD·PYRAMID 미체결 취소, HOLD | ✅ |
| R10 | KILL_ENTRIES · DATA_GAP · MARK_UNAVAILABLE · 이벤트 창 · W4 · UNKNOWN_UNSUPPORTED | 증가 취소(감축·보호 계속) | ✅(DATA_GAP은 Tape capability 없으면 항상 통과 ⚠-10) |
| R11 | **T 사건 매트릭스**(아래) | 칸 | ✅(일부 직접) |
| R12 | HOLD_CHECKPOINT: v59 = 경과 ≥ horizon(1H 72·4H 60) ∨ 비용 ≥ 0.25·R0 ∨ BREAK_VOID ∨ CRITICAL. **v60+ D-52: 시간 조건 끔** | room_now ≥ 문턱 ∧ 연장 < 2 → HOLD / 이익 ∧ REDUCE 미사용 → REDUCE / 그 외 EXIT | ✅(직접) |
| R13 | 새 k_trail 스윙 확정 | ADJUST_PROTECTION(ratchet) | ✅ |
| R14 | PROMOTE 조건 | ScenarioChangeRequest(PROMOTE) → scenario reducer가 revision | `manage/changes.rs`(§5-12) |
| R15 | PULLBACK_RESUME ∧ PYRAMID 적격 | PYRAMID ② | `pyramid`(§5-12) |
| R16 | BUILD 단계 자격 | BUILD CapitalRequest | **⚠-13 `build_stage` 항상 None** |
| R17 | T EXPIRE ∨ 진입 띠와 T 사이 새 blocking | REPLAN(T := 다음 blocking), 보호 불변 | ✅ |
| R18 | THESIS_DEGRADE 단독(RF3/RF4/RF6 군중 CONFLICTING·정렬 하향·room 재검 실패) | HOLD, ADD_BLOCK | ✅ |
| R19 | 그 외 | HOLD | ✅ |

**T 사건 × 정렬 매트릭스(R11, 롱 기준, `manage/cells.rs:19~222` · `matrix.rs:64~265`)**

| T 사건 | WITH(TACTICAL 40 / 러너 60) | NEUTRAL(60/40) | AGAINST(100/0) |
|---|---|---|---|
| 첫 체결·APPROACH | TACTICAL 몫을 `T_near + 0.10·A_pin`에 post-only resting | 같음 | 전량 resting |
| T1_NEAR_REJECT(T까지 ≤ n_arm·A ∧ 미터치 ∧ CLV ≤ 0.3) | TACTICAL 미체결분 `max(best_ask, c − 0.25·A)`에 매도 | 같음 | 전량 |
| TOUCH(resting 체결) | REDUCE 기장 | 같음 | 전량 → CLOSED |
| REJECT(HELD) | **규칙 C**: S_cand = 평단 위 최근 k_trail HL − ε. `S_cand ≥ 평단 + c_rt`면 러너 유지·S 상향, 아니면 러너 EXIT | 같음 | — |
| ACCEPT(2봉) | `S := max(S, T.lo − ε)` · resting 취소 · **REPLAN**(T := 다음 blocking, 관리 카드 재생성) · **PYRAMID ①** resting | + PROMOTE 검사 | — |
| BREAK_FAIL | 러너 절반 실현 + S 상향 | 러너 전량 실현 | — |
| LEAVE | HOLD(보호가 담당) | 같음 | 같음 |

**보호 2선(MGMT-05)**: `S_close`(sTF 종가 기준, 초기값 없음) · `E_rt`(mark 1m 관통, 거래소 STOP_MARKET workingType=MARK 모형). ratchet은 **구조 사건만**: 새 k_trail(2) 스윙 − ε · T ACCEPT → T.lo − ε · PROMOTE · 규칙 C. 시간·R·MFE ratchet 없음, 자동 BE 없음(D-25 규칙 C). `E_rt = S_close − max(0.1·A_pin, tick)`; **v61 D-62**: S_close가 평단의 이익 쪽으로 넘어간 뒤의 래칫은 여유 0.25·A_pin, E_rt 체결 사유 = `TRAIL_STOP`(이익 쪽) / `EMERGENCY`(손실 쪽) 분리. no-retreat는 모든 stop source 공통 불변식(CAS). 봉 중간 최대 반납 = S_close − E_rt.

**PYRAMID(MGMT-03, `reservation/pyramid_limit.rs:85~141`)**: 적격 = (WITH ∨ PROMOTED) ∧ R_E 손익 > 0 ∧ ¬EXHAUSTED ∧ T 비PROVISIONAL ∧ 새 T 기준 여지 통과 ∧ 창 밖 ∧ PROTECTED ∧ 미체결 BUILD 회수 ∧ n < 2 ∧ ¬kill ∧ ¬R7. 경로 ① T ACCEPT 뒤 뒤집힌 구역 띠 `min(best_bid, T.hi + 0.10·A_pin, p*)` 3 sTF봉 · ② PULLBACK_RESUME 뒤 조정 내부 LH + 0.10·A_pin 1 sTF봉. 레이어 위험 ≤ 0.5·R_filled·0.5^(n−1), 캠페인 합산 비상선 손실 ≤ R0_plan. 손실 중 PYRAMID 0, NEUTRAL은 PROMOTE 전 0, AGAINST 0.

**청산 사유(닫힌 집합)**: KILL_FLATTEN · EMERGENCY · TRAIL_STOP(v61) · MARGIN · THESIS{ACCEPT_AGAINST|BREAK_FAIL|PAIR_HELD|RETEST_REJECT|RETEST_HOLD_AGAINST} · STRUCTURE_STOP · SCOUT_UNCONFIRMED · TACTICAL_TP · T1_NEAR_REJECT · T1_REJECT_RUNNER · T1_FULL · T1_BREAK_FAIL{HALF|ALL} · PYRAMID_RETEST_FAIL · CHECKPOINT{REDUCE|EXIT} + `_LATE`.

**권한·회계**: genesis = KILL_ENTRIES(epoch 1), 해제는 정민님 `kill-clear`만, `ApprovedOrderIntent{intent_hash, kill_epoch, expiry, reservation_id}`가 shadow의 유일 입력, kill_epoch 증가 뒤 효과 거절(reduce-only는 통과). 원장 = append-only 해시 체인, 회계 확정 경계(AccountingBoundary).

### 5-12. 이번 세션에서 직접 연 "미확인" 파일 판독 (pipeline §9 목록, wt_hier v62)

읽기 전용 에이전트(researcher)가 코드를 열어 판독했고, lead가 아래 ★ 표시 7건을 원문으로 교차 확인했다. 실행·측정은 없다.

| 파일 | 하는 일(코드) | 정본 대조 | 비고 |
|---|---|---|---|
| `kernel/campaign/manage/{advance,changes,thesis,package_axes}.rs`(pipeline §9가 적은 `crypto-campaign/src/manage/`에는 없음, 실제 위치는 runtime) | advance: sTF 마감에서만 PROMOTE 판정, PYRAMID ①(T ACCEPT, 다음 blocking 기준)·②(PULLBACK_RESUME, 현재 T 기준) 적격 사실, R17용 새 blocking 스냅샷. changes: PROMOTE/REPLAN을 `ScenarioChangeRequest`로 만들고 scenario writer 응답 뒤 정렬 WITH·새 target·증가 취소·`apply_close_stop(T.lo − ε)`. thesis: 첫 체결 다음 step에 논지 핀(기하+TOUCH), 1m마다 Intrabar·sTF 마감마다 Close로 짝 발화 판정, 사망은 종결까지 보존. package_axes: 공통 스톱 체결 뒤 패키지 비상 축은 **진단만** 기록 | MGMT-06 PROMOTE 5조건 전부 있음 + 추가 2(캠페인당 1회 `AlreadyPromoted`, 패키지 `permissions.promote`). thesis health 4층 전부 생산자 있음 | ★ `advance.rs:29~31` "BUILD stage fact stays `None`" 확인. **R16은 설계상 죽은 행**이고 BUILD는 진입 경로(step ⑨)가 대신 게시한다(관리 결정이 증가를 막은 카드는 건너뜀). pipeline ⚠-13 중 R16은 "대체 경로 있음", R0(`accounting = Consistent` 상수)·PROTECT_ONLY(`fingerprint = Identical` 상수)·`also_accepted = []`(한 봉 다중 관통)·`best_opposite = None`(NEAR_REJECT 가격)은 **진짜 미배선** |
| `kernel/campaign/entry/pyramid.rs` + `crypto-campaign/src/pyramid/` | ① R11 ACCEPT 칸(`permissions.pyramid_accept ∧ WITH ∧ eligible`) · ② R15(PULLBACK_RESUME 증명 ∧ eligible) → `PendingPyramid` → 같은 step 진입 경로 후보 → 승인 → `post_increase`. 적격 블록 14종(AgainstAlignment·NeutralNotPromoted·NotInProfit·Exhausted·TargetProvisional·RoomFail·EventWindow·NotProtected·BuildOutstanding·PyramidOutstanding·MaxAdds·ContinuationUsed·Kill·HtfReversalLatch) | 가격 ① `min(best_bid, T.hi + 0.10·A_pin, p*)` 3봉 · ② `min(best_bid, LH + 0.10·A_pin, p*)` 1봉(재페그 상한 +0.15) · 한도 `0.5·R_filled·0.5^(n−1)`, `max_adds 2` = MGMT-03 ✓ | 두 경로 모두 주문까지 배선됨. 단 ★ `manage/mod.rs:39` 모듈 문서 "**none is filled today**"(PYRAMID ① 체결 0) — 측정이 아니라 코드 주석. 패키지 선언: MJR_REJECTION 레시피 `[pyramid] events = [PULLBACK_RESUME]`, B 레시피 `[RETEST_AFTER_T_ACCEPT]` |
| `crypto-scenario/src/bundle/stages.rs` | 단계 가용성·빌드존 계산만. 시간 상자는 `trigger/policy.rs:104~105`(SCOUT 5m 3봉 · CONFIRMATION/CONVICTION 1 sTF봉), 취소는 `UpstreamCancel` 10변형(`limit_policy.rs:59~76`) | 시간 상자 ✓. 취소 생산자: `StageRecheckFailed`(펀딩 홀드·패키지 can_increase·패키지 리뷰·터치 재게이트)·`Exit`·`MacroWindow`·`Ttl`(카드 소멸)·`Triggered`(SCOUT) · `evaluate_tick` 내부 kill·상자 만기·mark E 관통·스윕 재게이트 | **신규 발견**: SC-CORE 단계표의 취소 조건 **sTF RISK · 짝 TRIGGERED · 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD · PYRAMID 조건**에 해당하는 변형(`StfRisk·PairTriggered·CloseAtOrBelowMid·BreakFailOrHeld·PyramidCondition`)은 enum에만 있고 **생성 지점 0**(범위: `rust/` 전체 grep). 간접 경로(카드 소멸 → `Ttl`, 패키지 리뷰 → `StageRecheckFailed`)만 있음. 북 lifecycle 전이까지는 추적하지 않음 |
| `book/pricing.rs` · `book/package_review.rs` | 재가격: TOUCH 바인딩(동결 기하+스윕) · APPROACHING 중 뷰/T1 변경(MapRevision, 실패 → INVALIDATED(ROOM)) · 더 가까운 T1. 패키지 리뷰: 매 step 열린 패키지 카드마다 FactSnapshot → `invalidated`/`entry_allowed`, `valid_until = 이 sTF 봉 마감`, 체결 0 ∧ invalidated → Invalidated | SC-CORE REVISED/REPLAN 행 ✓. 패키지 room 문턱은 `max`로 조이기만 ✓ | — |
| `trigger/confirm.rs` | CONFIRMATION: 카드 트랙 LevelEvent(available_at ≤ decision_at) → Rejection+HELD{Reject/Sweep/Depart}·Rejection+BREAK_FAIL·Acceptance+ACCEPT(RETEST_HOLD/REJECT 포함). CONVICTION: TRIGGERED 뒤 ∧ k_trail 2 피벗이 마지막 봉에서 확정 ∧ 이전 같은 쪽 피벗보다 높고 `> thesis_px` ∧ build zone. 무효화(T11): 거부형 CLOSE_BREAK·ACCEPT, 돌파형 ACCEPT 전 HELD·BREAK_FAIL·BREAK_VOID, EXPIRE | ✓ | ★ **신규(경미)**: CONVICTION의 build zone 판정은 `confirm.bar.close`(**sTF 종가**, `confirm.rs:111`)이고 정본은 "현재가가 build zone 안" |
| `crypto-shadow/src/limit_policy.rs` | 상한 `min(cap_px, p*)`, cap = 경계 + 0.15·A_s(CONVICTION은 build_zone_k). BOOK 있으면 `min(bid, aligned)`·`px ≥ ask`면 PostOnlyRejected → 재페그. BOOK 없으면 고정가 `min(cap, p*)`, 큐 arm 열지 않음. D-57 ② 터치 페그 = best_bid(결손 시 last ∓ tick). 틱 순서 terminal → upstream cancel → kill → 상자 → mark E 관통 → 스윕 재계획(수량 증가 금지) → 재페그 | EXEC-00 ✓, T97 ✓ | — |
| `crypto-map/src/lsm/{mod,close,intrabar,work}.rs` | L01~L21 **21행 전부 소재**(L07·L08·L19는 계약상 무사건). L05 `start_break` · L06 형태 우선순위 SWEEP > REJECT > DEPART · L10 `accept_count ≥ 2`(돌파봉 #1) · L11 `departure_ok ∧ is_retest_hold` · L13 `dwell ≥ retest_dwell_max 3` → BREAK_VOID · L14 `NearOut∣NearHalf` → BREAK_FAIL 새 에피소드 · L20 GAPPED 봉당 1회 · L21 ROLE_UNCERTAIN | OBS-05 ✓(정책값 `policy.rs:481~491`) | pipeline 🟡 "전이 행 본문 미확인" → 확인됨 |
| `crypto-map/src/views.rs` | 1 멤버·2 피로도(`blocking.rs:239, 173`) → 3 단일연결 `gap ≤ link` → 4 `apply_core_cap`(D-48: 밴드 hull > W_max도 분할) → 5 `compute_band_widths` = `member_w·min(ATR_TF, tf_band_cap·A_s)` 클램프 [min_w, W_max] → 6 겹침 절단·흡수(cap 넘으면 `ViewWidthCap` 제외) → 7 신원(앵커 멤버 digest). `max_view_width 1.00`·`tf_band_cap 1.00`, 기본 `ViewWidthRule::D48` | OBS-04 7단계 ✓ · D-48 ✓ | pipeline 🟡 "단계 본문 미확인" → 확인됨 |
| `kernel/funding.rs` + `accounting/funding.rs` | 격자 = 에포크 8h 배수(00/08/16 UTC), due ⇔ 유예 2분 뒤. 관측 없으면 `funding_fallback 0.0001`(0.01%/interval, `FallbackAssumed`). 부호: 롱은 rate ≥ 0에 지급, 숏은 rate < 0에 지급(폴백은 항상 지급). 지급 올림·수취 내림. 정산 직전 재고 > 0인 캠페인(닫힌 것 포함) 기장, 지급분만 비용 예산 합산 | EXEC-00·§21-3 ✓ | pipeline 🟡 → 확인됨 |
| `crypto-scenario/src/score.rs` + `score/{indicators,regime}.rs` | `classify_playbook`: SbS∣RfU → FailedBreak · RB∣SX → Breakout · (방향 ≠ map_bias ≠ NEUTRAL) ∨ (방향 = map_bias ∧ H4 flow 반대) → CounterTrend · 그 외 TrendPullback. 특성 **22개** = 15(`ScoreFeatures`: trend·overextended·support_long·round_number·sweep·rvol·choch·high_vol·session·oi·funding·cvd·crowd·rs·strength) + 7(`IndicatorFeatures`: donchian·qh_imbalance·vwap_side·ema_stack·compression·rsi·supertrend). 국면 HighVol → Trend → Range, 배수표 D-64 그대로. 지표 가중치 donchian 12(Breakout)·qh_imbalance 8(전부), 나머지 0. 등급 V61/V62 = ×0.5/1.0/2.0/3.0(V60 arm 0.5/1/1.5). `p = e^t/(R + e^t)`, `E[R] = p·(R+1) − 1`, 정수 고정소수 | D-54·D-59·D-63·D-64·D-65·D-66·D-72 ✓ | `score/{external,strength}.rs`(D-65 문턱·D-66 판정 본문)는 열지 않음 |

이 절에서 확인되지 않은 것: `approval/allocate.rs`·`kernel/ledger.rs`·`strategy_registry/*`·`protection/lines.rs`·`manage/{checkpoint,package_target}.rs`·REFERENCE_* 0.53.0 번들·MAJOR/SHORT 1.0.15/1.0.2가 핀한 레시피 버전.

### 5-13. 실제 캠페인 1건으로 보는 흐름 (pipeline §6, v60 재생, ETH 숏 2026-08-21 23:27~08-22 12:26)

| 단계 | 기록 | 뜻 |
|---|---|---|
| 카드 | ETH · M15 · SHORT · WITH · PRIMARY | D1 하락 ∧ H4 하락/박스 |
| 크기 | R0_plan $145.27 = 1% × $9,686 × 1.0 × 1.0 × 등급 1.5 | D-54 |
| E | 2,556.70 = max(I, 스윕 고점) + 0.1·A | D-44 |
| SCOUT 사다리 23:25 | 다리 1 0.689 ETH(페그) · 다리 2 0.932 @2,542.45 · 다리 3 1.526 @2,545.93 | D-53 |
| 체결 23:27 | 다리 1만 2,535.85 체결(trade-through) → 23:28 다리 2·3 취소(TRIGGERED) | |
| CONFIRMATION 23:31 | 0.2008 @2,535.85 게시 → 23:46 미체결 만료 | 가격이 이미 내려감 |
| 실제 담긴 위험 | ≈ $14.4 = **R0의 약 10%** | **⚠-8 승자 과소 적재** → v61 D-57 |
| 보호 | S_close 2,533 → 2,531 → 2,469 → 2,452 → 2,434(스윙 래칫) | D-2 정상 |
| 익절 | 05:10 TACTICAL 0.275 @2,461.78 · 10:31 0.165 @2,411.76 | MGMT-02 |
| 청산 | 12:26 E_rt 관통 0.249 @2,437.75, 사유 EMERGENCY(실제는 추적 익절) | ⚠-6 → v61 TRAIL_STOP |
| 결과 | +$65.27(수수료 8.68, 펀딩 −2.74) = 담긴 위험 대비 +4.5R, **계획 R0 대비 +0.45R** | 4.9% 움직임을 잡고도 작게 끝남 |

---

## §6. 보완하면 좋을 것 — 사실에서 출발

**출발점**: 이익 증거가 아직 하나도 없다(§1-3). v59 상주는 매매 0, v60 11일은 −2%, 3.1년 재생은 미실행. 아래 표의 「상태」는 "이미 결정·구현됨(섀도우 검증 대기)" / "결정됐으나 미구현" / "신규 제안"으로 나눈다.

| # | 제안 | 근거(사실) | 상태 |
|---|---|---|---|
| 1 | **v62 배포가 가장 큰 보완이다.** v59는 카드 자체가 안 생긴다(83% NOT_ACTIVE, 원장에 카드 0). D-47·D-49가 그걸 고친다. 단 §4-1 #2 게이트(새 실패 2건 재실행·crypto-py check·clippy·독립 검수·3.1년 재생) 통과가 전제이며 "지금 바로 배포"가 아니다 | §1-1 원장 · pipeline D-47 근거 | 구현됨, 게이트 통과 뒤 배포 승인 대기 |
| 2 | 승자 과소 적재(계획 R0의 10%만 담김)·NEUTRAL 숏 손실·동일 레벨 재진입·겹친 캠페인 | pipeline §6 · v60 축별 분석 | D-57·D-58·D-59·D-61로 구현됨, 섀도우 검증 대기 |
| 3 | **hazard CONFIRMED 복구(⚠-9)**. 정민님 I-3 "추세 끝물 진입 → 꺾일 때 손절"을 막는 유일한 상위 TF 보호(R7)가 입력 없이 서 있다 | `dump/lsm/lines.rs:421` | 결정됨(D-56 v62 이후 명세), **미구현** |
| 4 | **상주 보조 축 동결 해소(⚠-11)**. 이대로면 D-64 HighVol(DVOL)·D-65 DVOL 특성이 상주에서 항상 0이 되어 섀도우가 그 특성을 판정할 수 없다. 같은 이유로 D-65 oi·funding 특성이 **상주에서 실제로 값을 받는지**(OI 1m R5는 staging만, 레이크 발행 없음) 배포 전 1회 확인이 필요하다 | pipeline §3 데이터 지도 | 결정됨, 미구현 + **신규: 상주 특성 공급 점검** |
| 5 | **호가 OFI·흡수 배선(⚠-12)**. 이 호스트 WS는 bookTicker·depth만 배달한다(memory). 유일한 실시간 미세구조를 안 쓰고 있다 | `driver/step.rs:271~272` | 결정됨, 미구현 |
| 6 | **v62 기본값 커널 통합 시험(❌-13)을 배포 게이트로**. 지금 통합 픽스처는 전부 v59 arm이라 분 장전·사다리·점수·one-way·D-58은 커널 수준에서 한 번도 통합 시험되지 않았다 | `kernel_fixture/mod.rs:151` | 결정됨, 일부 |
| 7 | **E_rt 초기 여유 0.1·A_pin의 손실 쪽 검증**. v60 54건 EMERGENCY 중 추적 익절과 손절이 섞여 원인 분리가 안 됐다(D-62가 사유를 나눔). 분리 뒤 3.1년 재생의 R07-a arm(emergency_m 0.1/0.25/0.5)으로 **손절 쪽** 꼬리 털림을 재야 한다. 가중치는 사전값이지만 비상선 여유는 PARAM-00 격자에 이미 있는 측정 대상이다 | PARAM-00 `mgmt.emergency_m` 격자 | 신규(절차) |
| 8 | **섀도우 판정의 사전 등록(I33-p)을 먼저**. D-42가 "등록 전에는 forward 창을 M 판정에 쓰지 않는다"고 못 박았는데 ⬜다. v62를 띄워도 등록이 없으면 그 결과로 아무것도 결정할 수 없다. 최소 항목: 창 길이, 플레이북별 표본 50건(§7-1), 등급별 실현 R(D-63), 중단 규칙 | STRATEGY D-42 · PLAN I33-p | 결정됨, 미착수 |
| 9 | **목표 산술을 보고서에 고정**. 일 10% = 1% 위험·하루 10R, D-63 최대 3%면 3.3R, D-67 하루 15~30건이면 건당 비용 후 E[R] 0.1~0.7이 필요하다. 지금 어떤 수치도 이를 뒷받침하지 않는다. 섀도우 일일 보고(D-67)에 "하루 R 합계 / 필요 R"을 한 줄로 두면 매일 거리를 본다 | pipeline §1 | 신규(표시) |
| 10 | **P3·P5 트리거 구현**(정민님 I-8 "휩쏘 반등 때 숏", "돌파엔 거래량") | pipeline Q15 승인 | 결정됨, 미구현 |
| 11 | **데스크에 카드별 p·기대R·특성 기여·발화 지점**(❌-10). 정민님이 섀도우 판정을 눈으로 하려면 이것이 먼저다 | D-74 원장 기록은 있음 | 결정됨, 데스크 병합 때 |
| 12 | **상주 건강**: 체크포인트 36MB(경보 8MB의 4.5배) 상시·Tape seal P0Pressure 반복. 재기동 전 원인 1줄 확정 | `native_resident.log` | 신규(점검) |
| 13 | **복잡도 동결**: `live/` 43k줄은 10-06~10 복구 작업으로 커졌다. 10-12 정민님 "섀도우에서 조회 API 대체 과잉구현 금지"에 따라 복구·정밀 재개 기능 추가는 멈추고 매매 경로 결함(3·4·5)에 집중 | memory 10-12 | 신규(원칙 재확인) |
| 14 | 데스크 10파일 미커밋을 v62 readmodel 스키마와 함께 커밋 | §1-2 | 작업 |
| 15 | **SC-CORE 취소 조건 5개의 직접 배선 없음**(이번 세션 신규 발견). 게시된 SCOUT/CONFIRMATION 주문을 "sTF RISK · 짝 TRIGGERED · 15m 종가 ≤ mid · sTF BREAK_FAIL/HELD"로 즉시 취소하는 생산자가 없고, 카드 소멸 → `Ttl`·패키지 리뷰 → `StageRecheckFailed`의 간접 경로만 있다. 반대 사건이 난 뒤 지정가가 한 봉 더 걸려 있을 수 있다 | §5-12 `limit_policy.rs:59~76` enum 대비 생성 지점 0(범위 rust/ 전체) | 신규(결함 후보, 북 lifecycle 추적으로 확정 필요) |
| 16 | 관리 입력 상수 4개 실배선: `accounting = Consistent`(R0) · `fingerprint = Identical`(PROTECT_ONLY) · `also_accepted = []`(한 봉 다중 관통 S 상향) · `best_opposite = None`(T1_NEAR_REJECT 가격이 종가 기준 고정) | §5-12 `manage/input.rs:130, 145, 246, 248` | ⚠-13 범위 확장(신규 2건) |
| 17 | PYRAMID ①은 배선됐으나 "none is filled today"(코드 주석). 11일 재생·섀도우에서 PYRAMID 체결 수를 D-67 일일 보고에 넣어 **불타기가 실제로 발동하는지** 본다(09-29 재생 불타기 0회) | §5-12 `manage/mod.rs:39` · pipeline §1 | 신규(측정) |
| 18 | CONVICTION build zone 판정이 현재가가 아니라 sTF 종가(`confirm.rs:111`). 정본 "현재가" 문구와 다름. 1봉 지연 진입이 될 수 있다. 정본·코드 중 하나로 맞춘다 | §5-12 | 신규(경미, 결정) |

**하지 말아야 할 것(정민님 원칙과 충돌)**: 고정 % giveback·시간 손절(D-52)·자동 BE(D-25)·백테스트로 가중치 튜닝(10-13)·AND 게이트 추가(I-9)·뉴스 가중치(D-41).

---

## §7. 실거래 연결 — 어디에 무엇이 붙는가 (설계 설명, 코드 아님)

전제: 이 저장소는 **실주문 capability를 영구 차단**한다(AGENTS §1~§2). 아래는 "연결하려면 어디가 경계인가"를 코드 사실로 적은 것이고, 연결 자체는 정민님의 AGENTS 개정 결정이 선행한다.

### 7-1. 지금 코드에서 "의도 → 효과" 통로 (wt_hier v62, lead ★ 교차 확인)

```
카드·단계 자격 → 점수·사이징 → approve_risk_increase(gate.rs:102, 거절 축 9)
  → RiskApproval / ApprovedOrderIntent{approval_id, intent_hash, kill_epoch, reservation_id, qty, limit_px, expiry}
     (certificate.rs:61~82, 생성자 pub(super), Deserialize·Clone 없음 = 위조 불가)
  → effect_gate(effect_gate.rs:341: 취소 → 감축 → 재무장 → 증가 순, 증가는 post-only ∧ 같은 step EXIT 아님 ∧ 반대 재고 없음 ∧ admit)
  → AdmittedEffect::Increase → post_increase(orders.rs:67~174) → WorkingOrder(post-only limit, 섀도우 큐)
  → [섀도우 체결 발명] evaluate_order_bar(3-arm) · evaluate_exit_fill · TACTICAL 인라인 · protection_eval::try_fill(E_rt) · evaluate_current_mark
  → book_stage_fill / book_reduce_fill / close_campaign(booking.rs) → 원장 FillObserved · ProtectionTriggered · CampaignClosed
```

| 사실 | 근거 |
|---|---|
| **"native" = 상주 자신의 섀도우 체결 생산자**. 외부 체결을 받아들이는 경로가 아니다 | ★ `crypto-shadow/src/order_source.rs:1` "Checked native producer provenance, not a receipt ingress or an execution adapter" · ★ `kernel/native_fills.rs:1~4` "No raw receipt ingress, new approval, executor" |
| Tape 입력 종류에 **체결·영수증이 없다** | ★ `kernel/event.rs:106~120` `EventPayload` = Operator·InboxAvailability·PackageActivation·RetentionAudit·Capability·Bar·Mark·Book·Trade·TradeMinute·Funding·Positioning·Liquidation. `EventClass`(envelope.rs:98~107)에도 체결 클래스 없음 |
| `WorkingOrder.fills`를 쓰는 함수는 내부 둘(`book_bar`·`record_late_fill`)뿐이고 `record_late_fill`의 유일 호출자는 자기 캡처 복원 | `fills.rs:257, 316~356` · `terminal_source/restore.rs:194~196` |
| E_rt 실행 = **거래소 STOP_MARKET(workingType=MARK_PRICE) 모형을 소프트웨어로 흉내** | ★ `protection/mark.rs:12~13` · 체결가 `min(E_rt, 1m 시가) − slip`, taker |
| 안전 트립와이어 3종 | `arch_deps.rs`: workspace 멤버 **정확히 10개**(★ :31~42, 새 crate = `unexpected-member` 실패) · 서명/난수 crate 금지 · `no_private_capability.rs`: rust·python·strategies·config/v3·ui/desk 전수에서 `/fapi/v1/order`·`listenKey`·`signature`·`X-MBX-APIKEY`·`recvWindow`·`testnet`·hmac·ccxt 등 토큰 금지(주석·문자열 포함) · `arch_kernel_purity.rs`: 커널에 시계·스레드·fs·net 금지 |

**결론(에이전트 판독, lead 확인 ★ 3건)**: 커널을 바꾸지 않고 외부 체결을 넣을 수 있는가 → **아니오**. 이유 ① Tape에 체결 이벤트 종류가 없다 ② 영수증 타입이 없다 ③ 외부 체결 소비자가 없다 ④ 별도 crate를 workspace에 넣으면 `arch_deps`가 깨진다 ⑤ `rust/` 안의 주문 경로 문자열은 `no_private_capability`에 걸린다.

### 7-2. 가장 간단한 연결 형태 — "커널은 의도 생산자, 집행은 저장소 밖 어댑터"

실거래에서 거래소가 소유하는 것(게시·ack·큐 위치·부분 체결·취소·스톱 발동)을 커널이 흉내 내던 부분만 떼어 내고, 승인·보호·회계·kill은 그대로 쓴다.

| 구성 | 내용 | 재사용/신설 |
|---|---|---|
| **A. 커널(그대로)** | 지도 → 카드 → 점수 → 사이징 → `approve_risk_increase` → `effect_gate` → `AdmittedEffect`. kill 권한·no-retreat CAS·회계 항등식·원장 체인 그대로 | 재사용 8개 경계: `OrderIntent`·`ShadowFill`·`ProtectionState`·`approve_risk_increase`·`ApprovedOrderIntent::admit`·`effect_gate`·`book_*_fill/close_campaign`·`manage_decide` |
| **B. 의도 발행(신설, 작음)** | `AdmittedEffect`(증가·감축·취소·보호선 변경)를 **원장 또는 outbox 파일**로 내보낸다. 이미 원장이 append-only 해시 체인이므로 outbox = 원장 reader로 충분 | 신설(읽기 전용 export) |
| **C. 집행 어댑터(저장소 밖 별도 프로세스·별도 repo)** | ① outbox 구독 → Binance USDⓈ-M: 증가 = post-only 지정가(거절 시 재페그), 감축 = reduce-only, E_rt = 거래소 상주 STOP_MARKET(workingType=MARK, reduce-only, 전량) ② 거래소 사용자 스트림·체결 조회로 체결·취소·부분 체결 수신 ③ 재기동 때 포지션·미체결 조회로 대사(memory 10-12: 실거래면 조회 API로 끝남) ④ KILL_FLATTEN = 전 주문 취소 + reduce-only 시장가 ⑤ 레버리지·격리·one-way 모드는 심볼당 1회 설정 | 신설. **이 저장소 밖**이어야 트립와이어와 AGENTS §2 문구를 유지할 수 있다. (이 표에 거래소 엔드포인트·토큰 이름을 적지 않은 이유: `no_private_capability.rs`가 문서 문자열에서도 오탐을 낸 전례 3d6f63c5) |
| **D. 체결 유입(커널 변경, 작음)** | `EventPayload::ExecutionReport{approval_id, intent_hash, venue_order_id, qty, px, fee, ts}` 1종 추가 + 소비자 1개: `approval_id·intent_hash·qty ≤ admitted` 검증 뒤 기존 `book_stage_fill/book_reduce_fill` 호출(현재 `native_fills.rs`의 접두 검증 `validate_native_prefix`와 같은 꼴). 섀도우 체결 발명 7함수는 venue = LIVE일 때 비활성 | 커널 변경 2곳 |
| **E. 보호 대사** | 커널의 mark 기반 `protection_eval`은 **감시자**로 유지(거래소 STOP이 발동했어야 하는데 보고가 없으면 경보·강제 감축) | 재사용 |

바꿔 말하면 **대체 7개**(`evaluate_order_bar`·`evaluate_exit_fill`·`evaluate_exit_quote`·TACTICAL 인라인 체결·`protection_eval::try_fill`·`evaluate_current_mark`·`WorkingOrder::evaluate_tick/requote/open_queue_at`)와 **신설 3개**(outbox export · 어댑터 프로세스 · ExecutionReport 소비자)다.

### 7-3. 섀도우와 실거래가 다른 곳 — 연결 전 측정 대상

| 항목 | 섀도우(지금) | 실거래 | 왜 중요한가 |
|---|---|---|---|
| maker 체결 | trade-through arm(가격을 관통해야 체결, 보수) + TOB 미기장 + 큐 모형(aggTrades READY만) | 큐 위치·post-only 거절·부분 체결 | ⚠-8 승자 과소 적재의 원인이 바로 "post-only가 지나간 가격에 걸림". 실거래는 더 나쁠 수도 좋을 수도 있다 |
| 체결 시각 | 봉 마감(1m barrier) | 실시간 | 지정가는 분 단위 재페그라 큰 차이는 없으나 E_rt 소급 판정과 거래소 STOP 발동 시각이 어긋남 |
| E_rt | mark 1m high/low 관통, 체결가 `min(E_rt, 시가) − slip` | 거래소 STOP_MARKET 발동 → 시장가 체결(슬리피지 실제) | PROTECTION_SLIPPAGE_EXCESS 실측 가능 |
| 펀딩 | 00/08/16 격자 + 폴백 0.01% | 실정산 | 비용식 검증 |
| 청산가 | `mmr_table.v1` 단일 티어(BTC 0.004 … BNB 0.010 C_MODELLED) | 티어·유지증거금 실제 | LIQ_BEFORE_EMERGENCY 보수성 확인 |
| 수수료 | maker 2bp · taker 5bp | VIP 등급·BNB 할인 | 비용 가정 |
| 재기동 | 체크포인트·Tape·WAL 복구(수만 줄) | 조회 API 대사 1회 | 복구 코드의 상당 부분이 불필요해진다(§8 과복잡 축) |

### 7-4. 순서(정민님 결정이 걸린 곳)

1. **AGENTS §1~§2 개정 결정**(현재 "permanently blocked"·"testnet도 금지"). 개정 없이는 어떤 코드도 쓰지 않는다.
2. 어댑터 저장소 신설(이 저장소 밖), D의 커널 변경 2곳은 별도 브랜치·새 엔진 버전·새 genesis.
3. 섀도우를 **계속 병행**해 같은 의도에 대한 섀도우 체결 vs 실제 체결을 매일 대조(D-42의 판정 원천 유지).
4. 소액·CORE5 중 1심볼 → kill 매핑 확인(KILL_ENTRIES/FLATTEN/CLEAR) → 확대.
5. 섀도우 결과가 이익을 보여 주기 전에는 1~4 모두 시작하지 않는 것이 D-33·D-40의 뜻이다(§1-3: 지금은 이익 증거 0).

---

## §8. 데드코드·불필요·과복잡 — 발견과 판정 (삭제 0)

읽기 전용 에이전트(general-purpose, `find·grep·du·git` 읽기 명령만)가 본 트리를 전수 조사했고, lead가 ★ 표시 6건을 재측정했다. **이 세션에서 지운 것은 없다.** 판정 어휘: 운영 사용 / 시험 전용 / 참고 자료 / 미발견(= 범위 S: 코드 파일 전체, `.git`·target·node_modules·venv·data·pipeline 제외, 시험 디렉터리는 별도 열). 처분 원칙은 10-07 정민님 "추측 삭제 금지·원인 확정 뒤", OWN-I "매니페스트 → 보관·대사 → 별도 삭제 호출", "거래 증거 삭제 0"이다.

### 8-1. 디스크 — 효과가 가장 큰 곳 (C: 여유 82GB, 게이트 115GB)

| 대상 | 크기 | 성격 | 판정 | 절차 |
|---|---|---|---|---|
| `data/auto_trade_runtime` | **51GB**(runtime.sqlite3 22G · source_availability 12G · ollama_desk_brief 7.8G · liquidation_estimates 3.3G · capture_completeness 2.7G · 그 외) | Arm A 레거시 런타임 저장소. 09-24 봉인 기준선 55.1GB(I20 C10-01: 82테이블 529,321행 verify 82/82) | **보관 → 처분(OWN-I 승인됨)** | ① 처분 매니페스트 ② COLD(`G:\내 드라이브\crypto_cold\`, OWN-G)로 보관·해시 대사 ③ 정민님 별도 삭제 호출. 거래 증거(원장 테이블)는 보관본에 남는다 |
| `research/lab/Kraken_OHLCVT.zip` | ★ **7.4GiB**(7,885,068,519 B, 09-16), 미추적·.gitignore 없음 | 다운로드 원본(Kraken 과거 봉). `crypto_etl/kraken_ohlcvt.py:49` ARCHIVE_PATH가 가리킴 | **보관 후보**(레이크에 적재됐는지 확인 뒤 COLD로) | `crypto_etl kraken-ohlcvt` 적재 완료 매니페스트 확인 → COLD 이동 → .gitignore 등록 |
| `data/runtime_v3_archive` | 9.2GB, 16세대(v56 1 · v57 1 · v58 13 · v59 failed_start 1), 큰 것 v58_20261010a 3.8G · v58_20261012a 3.4G | 재기동·새 genesis마다 "삭제 0"으로 옮긴 옛 계보(원장·체크포인트·Tape·readmodel). **정책표에 없음** | **보관**(COLD) + 정책표 등록 | ARCH §3-2 저장 계약표에 행 추가(보존 기간·상한) → COLD 이동. 삭제는 Tape retirement API(§4-4) 뒤 |
| `data/replay_archive` 2.0G · `data/replay` 1.6G(datasets 1.6G 09-21) | 09-11~09-21 재생 번들·데이터셋 | 정책표에 없음(정책의 `data/replay_v3`는 디스크에 없음) | 참고 자료 → COLD | 같음 |
| `pipeline/scratch` | ★ **427MB, 2,295경로, 미추적·.gitignore 없음** | 10-05~10-09 세션 스크래치(15 하위: framework_repair·recovery_completion·desk-browser·surface-tests 등) | 정리 후보 | 각 세션 결과 md에 인용된 것만 `*_assets/`로 옮기고 나머지 삭제(소유 세션 확인 뒤). `.gitignore`에 `pipeline/scratch/` 추가 |
| `pipeline/results` 미추적 | ★ 59파일 104.3MB(0916 lab/r0 계열 20 · 10-07~14 세션 md 7 + assets 3 등) | 세션 결과 | **커밋 대상**(증거) | 큰 assets는 크기 확인 뒤 커밋 또는 COLD |
| `logs/v3_runtime.log` 330MB · `crypto_desk_boot.log` 17.8MB | Arm A·구 데스크 로그(09-23·09-26 종료) | 정책표 위치 불일치(정책 `data/runtime_v3/logs/`, 실제 루트 `logs/`) | 압축 보관 | COLD |
| `rust/target` 5.2GB · `C:/pt/target_wt`(미측정) | 빌드 산출물 | 저장소당 1개 원칙(PRINCIPLES §4-1) | 유지. debug 산출물 우선 정리 | `cargo clean -p` 단위 |
| `.tmp/` 214MB(하한, 10개 하위 권한 거부) · `.tmp_pytest_*` 8개(0B) · `.pytest-temp-s16b` · `.pytest-tmp` · `.codex-scratch`(빈) | 09-08~09-21 pytest·검수 스크래치 | 임시물 | 삭제 후보(소유 세션 종료 확인) | 빈 디렉터리 8개는 즉시, `.tmp/`는 하위별 생성 세션 확인 |

### 8-2. 저장 정책표(ARCH §3-2) 대조 — "정책 없는 저장 경로 = 설계 미완"

| 구분 | 경로 |
|---|---|
| ★ 디스크에 있으나 정책표에 없음 | `data/auto_trade_runtime` 51G · `data/runtime_v3_archive` 9.2G · `data/replay_archive` 2.0G · `data/replay` 1.6G · `data/direction_feed` 110M · `data/reference` 20M · `data/desk_jobs` 6.8M · `data/backups` 4K · 루트 `logs/` 333M |
| 정책표에 있으나 디스크에 없음 | `data/exchange_v3` · `data/replay_v3` |
| 정책 루트 | runtime_v3 · lake · archive · research_v3 · exchange_v3 · replay_v3 |

### 8-3. Python — 두 세계 중 "현행 Arm A 세계"의 실제 도달 범위

| 대상 | 규모 | 호출자(코드) | 판정 | 처분 제안 |
|---|---|---|---|---|
| `00_auto_trade/src/auto_trade` | 187,681줄 / 367파일 | 운영 호출 0(D-36 영구 정지). golden oracle 읽기(I23 parity·`crypto-map/tests/pycompat.rs` → `scripts/research/golden_export_map.py`) | 참고 자료(기준선) | **동결 유지**. 처분은 PLAN I37 "legacy zero"(100% 눈금)에서. 그 전에 golden fixture로 쓰는 함수 목록을 추출해 `tests/v3/golden/`에 고정하면 나머지는 지울 수 있다 |
| `tests/auto_trade` | 185,038줄 | Arm A 전용 | 시험 전용(정지 코드의 시험) | I37과 함께. 봇 정지 중 실행 금지(memory 09-14) |
| Arm A 별칭 shim 10 + `_legacy_paths.py` + `app/{scan,watch}.py` | 11파일 ≈ 150줄 | 비테스트 importer 0(`.tmp/` 스크래치 1건뿐). ★ `position/evaluations.py:90~94` 옛 접두 5개 문자열 존재 | §16-13 8행 "삭제 금지" **유지**, 7행 "테스트 3" → 현재 **0** | 원장 디코드 허용목록이 사라질 때(I37) 같이 |
| `config/settings.py`(638줄)·`trading_modes.py`·`universe.py` | V2 유물 | Arm A src import 0 ✔(AGENTS §1 사실). 단 `dashboard/crypto_reader.py` 5곳·`desk_data.py`·analysis 3·llm 3이 settings를 지연 import | 참고 자료(데스크 체인) | 구 데스크와 함께 |
| `dashboard/` | 10,390줄 / 6파일 | `crypto_desk.py`·`desk_data.py`·`daily_self_review.py`·`ollama_desk_brief.py`·시험 12. Rust·ui/desk·ctl·python 0 | 운영 사용(구 데스크 체인) **현재 미가동**(:9103 미청취, 마지막 기동 09-26) | v3 데스크(surface+ui/desk)가 SCREENS.md 7화면을 다 덮으면 `crypto_desk.py`+`desk_data.py`(9,846줄)+`dashboard/`+`scripts/ops/desk/`(10,719줄 js) = **약 31,000줄 한 덩어리**로 은퇴. 단 `crypto_desk.py`를 `desktop/windows/crypto_trader.py`가 스폰하므로 데스크톱 앱과 함께 결정 |
| `scripts/ops` 29항목 | 19,718줄 + desk js 10,719 | 운영 사용 확정: `crypto_ctl`·`crypto_book_relay`·`win_process`·`desk_jobs`·`daily_rollup`·`weapon_briefs.json`·`crypto_contracts` 경유. 로그·정책 선언으로만 확인: `crypto_surface`·`crypto_desk_feed`·`crypto_macro_refresh`·`crypto_backtest`(호출 주체 = 레포 밖 커맨더, 미조사). **미발견 9**: crypto_operator·arm_a_baseline_seal·prune_dead_scenarios·repurge_false_exit_verdicts·refactor_move_packages·daily_retro_html·drain_hypothesis_journal·aibrain_housekeeping·bot_healthcheck(README "V2 유물")·generate_readmodel_schema·build_desktop_app.sh·sync_learning_assets.sh | 혼합 | 미발견 9 + 수동 CLI(arm_a_baseline_seal·prune_dead_scenarios·refactor_move_packages는 일회성 이관 도구로 역할 끝남) → `scripts/_retired/` 또는 삭제 후보. lead 사전 측정 "직접 호출 13"은 **주석·md 적중을 포함한 과대 측정**이었다(5건 정정) |
| `scripts/analysis` 16 / 7,393줄 | — | 운영 0. 데스크 체인(daily_self_review·score_calibration)·시험 8. **미발견 8**(cascade_backtest·fill_divergence_report·outlook_cohort_report·payoff_audit·regime_axis_census·retro_swing_blocked·signal_block_funnel·weekly_evolution_summary) | 시험 전용/미발견 | Arm A 분석 도구 → I37 묶음 |
| `scripts/llm` 20 / 5,563줄 | — | 데스크 체인 2(ollama_client·ollama_desk_brief). **미발견 10** | 시험 전용/미발견 | Ollama 브리핑은 v3 데스크에 없음(D-41·OPS-02) → I37 묶음 |
| `scripts/research` 35 / 8,206줄 | — | 운영 0. `r07a_grid_run.sh` ← `tests/v3/test_r07a_runner.py`. 수동 CLI 26(golden_export_* 6·m2~m8 7·study 다수). `trend_direction_hysteresis_study.py` 미추적 | 참고 자료 | 연구 기록으로 보존하되 `docs/research/` 또는 `research/`로 이동 검토(scripts/는 운영 도구만) |
| `scripts/diagnostics` 16 / 4,386줄 | — | 운영 사용 1(`safety_invariant_check` ← hooks). `install_git_hooks.sh` 체인은 `.git/hooks` 미설치. **미발견 6** | 혼합 | 미발견 6 삭제 후보 |
| `scripts/replay` 4 · `scripts/macro` 1 · `scripts/social` 2 · `scripts/viz` 6 | 562 · 954 · 452 · 3,762줄 | replay = Arm A 재생(시험만) · macro/social = 시험만 · viz `build_cryptoplan` = ui 수동 체인(`refresh-preview-data.mjs`, package.json 미등록), viz 미발견 4 | 시험 전용/참고 | I37 묶음, build_cryptoplan은 유지 |
| `python/src` | 16,009줄 | `crypto_contracts`(ctl operator inbox) 운영 사용 · `crypto_etl`(CLI 13 서브커맨드, I47 백필 전부 여기) 운영 사용 · `crypto_research` 연구 스크립트만 · `crypto_semantic` 외부 호출 0 | 운영 2 / 참고 1 / 시험 전용 1 | `crypto_semantic`(964줄)은 텍스트 분류(D-41 알림만)라 소비자 생기기 전 보류 |
| `research/lab` | 15,200줄 py + 7.8GB | ctl·Rust 호출 0. `crypto_etl/holdout.py`·`kraken_ohlcvt.py` 경로 상수만 | 참고 자료 | §8-1 zip 처리 + 코드는 `docs/research/`급 보관 |
| `tests/*.py` 50파일 23,462줄(`tests/v3/`는 py 1 + mjs 1 + golden 22) | — | auto_trade 16파일·dashboard 12·config 6·sys.path 8. 가장 큰 `test_crypto_desk.py` 4,673줄 | Arm A·구 데스크 시험 | I37 묶음 |
| `rust/crypto-py` | 1,128줄 | 소비자 = `python/tests/test_crypto_py_smoke.py`뿐. pyproject·uv.lock에 maturin 없음 | 시험 전용 | ARCH §10 분담의 "PyO3 순수 함수" 계약은 유지하되 **소비자 0**을 ARCH에 적시. 연구 환경(R10)이 쓰기 전까지 빌드 제외 유지 |

### 8-4. 저장소·git 위생

| 대상 | 실측 | 판정 |
|---|---|---|
| 루트 `Home.md`·`건의사항.md`(28KB, 09-03)·`SCENARIO_FIRST_MASTER_SPEC.md`(803B, 미추적, 내용 = 단편 1개)·`GPTfeedback/`(92K, 미추적) | md 상호 참조만 | `SCENARIO_FIRST_MASTER_SPEC.md`는 STRATEGY §0-3가 이미 담은 내용 → 삭제 후보. `GPTfeedback/`은 `docs/research/2026-09-16-target-v2-research/`로 이동. 나머지는 참고 |
| `docs/hardware/`(1.2MB PC 조립 PDF) · `desktop/`(36MB, build/dist 34MB는 gitignore) · `pinescript/` | 프로젝트 무관 또는 구 데스크톱 | 참고 자료. `docs/hardware`는 저장소 밖으로 |
| `docs/cryptoplan*.html` 5(647KB, 10-04) | `build_cryptoplan.py` 산출물 | 생성물은 커밋하지 않고 생성기만 두는 쪽으로 |
| `.claude/launch.json` | Mac 경로 `/Users/ljm/...` — 이 호스트와 불일치 | 갱신 또는 삭제 |
| 브랜치 45(로컬 35) 중 ★ `worktree-agent-*` **15개 전부 HEAD에 포함**(branch-only 0) · 8~9월 feature/gpt 브랜치 10여 개(branch-only ≤ 2) | OWN-J(.git 정리) 09-24 승인, Codex 유휴 때 | `worktree-agent-*` 15 = 안전 삭제 후보(reflog로 복구 가능). worktree 11 중 `wt_i43f`(0 ahead)·`wt_ladder`·`wt_m15`(v61-pipeline에 병합)·gpt UI 3개·`crypto-baseline-ab`(0 ahead) = 정리 후보, `wt_i43f2`(1 ahead "tmp: I43 F-1 uncommitted")는 내용 확인 뒤 |
| 미추적 2,873경로 | scratch 2,295 · research/lab 514 · results 59 · 기타 5 | 위 표대로 |

### 8-5. Rust — 복잡도 신호와 줄일 축 (재작성 아님)

| 신호 | 측정 | 뜻 |
|---|---|---|
| 모듈 깊이 ≥ 5 | ★ 59파일(깊이 5: 41 · 6: 14 · 7: 4) 중 **53개가 `crypto-runtime/src/live/recorder/`** (예: `live/recorder/checkpoint/recovery/market/phase/transport.rs`) | 복구·재개 기능이 10-06~10-10 사이 한 축으로 쌓임 |
| `live/` 42,940줄 | `recorder/` 35,535(121파일) 중 `resident/` 9,567 · `inputs/` 5,313 · `checkpoint/recovery` 3,136 · `session/` 3,152 · `sink/` 2,992 | 매매 의미 0인 운영 코드가 커널 체인(domain~shadow 58k줄)의 **74%** |
| `src/` 안에 박힌 시험 | 31파일 **9,430줄**(`*_tests.rs`·`tests/`), 최대 `restart_tests.rs` 1,070 | src 줄 수를 부풀리고 `tests/` 구조와 이중 |
| 파일 크기 경고선(AGENTS §4 500/800) | src 500줄 초과 **40파일**, 800 초과 13(최대 `crypto-store/src/tape/writer.rs` 1,340) | 게이트가 선언만 있고 강제 수단 없음 |
| 동명 파일 | `snapshot.rs` **55개**(runtime 29·map 10) · `artifact.rs` 16 · `policy.rs` 11 · `mod.rs` 71 | 체크포인트 직렬화 패턴이 모듈마다 복제됨 |
| `#[allow(dead_code)]` | 41건, **전부 tests/fixture**(src에는 `options_ctx.rs` 8필드·`full_state.rs` 1건) | src 데드코드는 lint로 막혀 있음(좋음) |
| CLI 서브커맨드 17 | scripts·ui 코드 호출 = `resident`·`perf replay`·`archive seal/verify`·`maintain`·`bars/map dump` 6종. `lsm·liqmap·ablation·cold-verify·cold-source-pins·record·holdout·lake·recipe`는 md 흔적만 | 연구·검증용 CLI. 삭제 대상은 아니나 "운영 CLI / 연구 CLI"로 bin을 나누면 `crypto-runtime.rs` 643줄·`evidence.rs` 809줄이 줄어든다 |
| `crypto-runtime` 표면 | pub fn 1,688 · src 395파일 | 조립 crate가 커널 6개 합보다 크다 |

줄일 축(제안, 매매 코드 무변경):
1. **복구·재개 축 동결**(§6-13). `live/recorder/checkpoint/recovery/*`·`resident/command/*`의 새 기능 추가를 멈추고, 실거래 전환 시 §7-3 "조회 API 대사"로 대체될 부분을 표시해 둔다.
2. **src 안 시험 9,430줄을 `tests/`로 이동**(동작 무변경, 같은 crate). src 줄 수 10% 감소.
3. **체크포인트 직렬화 공통화**: `snapshot.rs`/`artifact.rs` 71개가 같은 꼴(capture/restore/digest)인지 1회 조사 → 매크로 또는 trait 1개로.
4. **파일 크기 게이트를 시험으로**: `arch_kernel_purity.rs`에 "src 파일 ≤ 800줄(선언 파일 예외 목록)" 단언을 추가하면 40파일이 즉시 드러난다. 분할은 매매 행동 변경과 다른 diff로(OPS-03).
5. **bin 분리**: `crypto-runtime`(resident·replay·maintain·archive) / `crypto-evidence`(dump·perf·lsm·liqmap·ablation·holdout·cold-*).

### 8-6. 실행 중 발견 (보고만, 조작 없음)

| 발견 | 근거 | 뜻 |
|---|---|---|
| surface가 **debug 빌드**로 가동 | PID 21124 `rust/target/debug/crypto-surface.exe` | release로 교체 권장(성능·크기). 다른 세션 소유 가능성이 있어 lead가 내리지 않음 |
| `crypto_book_relay.py --run` **2개 동시** | PID 22316(.venv-win)·13612(시스템 Python312) | ★ `logs/crypto_book_relay.log` 10-14 01:47·04:20 `PermissionError … deskfeed/book/BTC.tmp` rename 실패 — **두 프로세스가 같은 tmp 파일을 두고 경쟁하는 것이 원인일 가능성**(추정, 재현 전). `crypto_surface.py:157`이 relay를 스폰하므로 surface 재기동 때 이전 relay가 안 죽었을 수 있다 |
| `crypto_backtest.log` 10-07 `TypeError Decimal/float` 5줄(BTC~BNB) | `logs/` | 데스크 백테스트 실행 경로가 10-07 이후 수정됐는지 미확인(cce821d7 "lake Decimal volume" 수정이 같은 날) |
| `.git/hooks` 비샘플 훅 0 | `install_git_hooks.sh` 미실행 | `verify_all`·`verify_policy_consistency` 체인은 수동 |

### 8-7. 체계적으로 잡는 방안 — 한 번에 지우지 말고 "도달 가능성 그래프"를 시험으로 둔다

| 단계 | 내용 | 산출물 |
|---|---|---|
| 1 | **저장 경로 = 정책표 SSOT 강제**: `maintain --plan`이 정책표 밖 `data/*` 루트를 `UNREGISTERED_PATH`로 보고(지금은 조용함). 8-2의 8개 경로를 등록(보존·상한·COLD) 또는 보관 | ARCH §3-2 행 추가 · 정비 보고 1줄 |
| 2 | **Python 도달 그래프 시험**: 뿌리 = `ctl`·`crypto_ctl.py`·`crypto_surface.py`·`crypto_book_relay.py`·`crypto_desk_feed.py`·`crypto_macro_refresh.py`·`.claude/hooks/*`·`storage_policy.toml` readers·`python/pyproject` entry points. 뿌리에서 import/subprocess로 닿지 않는 `scripts/**/*.py`를 목록으로 출력하고, 목록이 늘면 실패하는 시험 1개 | `tests/v3/test_script_reachability.py` + 허용목록 파일 |
| 3 | **레거시 묶음 1개로 은퇴**(I37): `00_auto_trade`·`tests/auto_trade`·`tests/*.py` 50·`dashboard`·`scripts/{analysis,llm,replay,macro,social}`·`scripts/ops` 구 데스크 체인·`config/{settings,trading_modes,universe}.py`·`desktop/` = **약 420k줄**. 순서: golden oracle 함수 목록 → fixture 고정(`tests/v3/golden/`) → 원장 디코드 허용목록 제거 → git tag `legacy-arm-a-final` → 삭제 PR 1개 | 정민님 승인 1회(I37) |
| 4 | **Rust 구조 게이트**(8-5의 2·4): src 내 시험 이동, 파일 크기 단언, snapshot 공통화 조사 | 매매 행동 무변경 diff 3개 |
| 5 | **git 위생**(OWN-J): `worktree-agent-*` 15 삭제, 병합된 worktree 6개 `git worktree remove`, 미추적 scratch 정리·gitignore | Codex 유휴 창에서 |
| 6 | **STRATEGY §16-13 갱신**: 7행(테스트 0)·새 미발견 목록 반영. 데드코드 표는 문서가 아니라 2단계 시험 출력으로 대체 | 문서 1회 |

---

## §9. 확인 범위와 한계

- lead가 직접 읽은 것: STRATEGY §0~§6·§8·§9·§12(본 트리 + wt_hier 결정 표 D-47~D-74), ARCHITECTURE §0~§2, PLAN §0~§4, STATUS 전문, trading_pipeline_v3.md 전문, session_20261012_map_hierarchy §11·§20, session_20261013_pro_pipeline_v60 §9·§10, session_20261014_indicator_layer §1·§4·§5·§6, 활성 번들·레시피 TOML(MAJOR_* 1.0.12·B·MJR_REJECTION·A), 레지스트리·resident.toml·storage_policy 경로, lifecycle report 2개, v59 원장(RO 집계), 프로세스·포트·디스크·로그.
- 에이전트 2개(읽기 전용): ① researcher가 wt_hier v62 코드 약 60파일을 열어 §5-12·§7 재료를 냈고, lead가 ★ 7건(EventPayload 종류·native_fills/order_source 모듈 문서·advance BUILD None·confirm.rs 종가 기준·arch_deps 멤버 고정·manage/mod.rs "none is filled today"·mark.rs STOP_MARKET 주석)을 원문으로 재확인했다. ② general-purpose가 본 트리 도달 가능성·구조·git·데이터를 grep·du로 측정했고, lead가 ★ 6건(scratch 427MB 미추적·Kraken zip 7.4GiB 미추적·정책표 루트 6종·worktree-agent 15·results 미추적 104MB·relay 로그 PermissionError)을 재측정했다.
- §5의 나머지 file:line은 pipeline 문서 인용이다. 그 문서 스스로 67행 중 55행이 조사 에이전트 확인이라고 적었다. 이번 §5-12가 그 중 LSM 21행·뷰 7단계·funding·confirm·pricing·limit_policy·score를 확인됨으로 올렸고, `score/{external,strength}.rs`·`approval/allocate.rs`·`kernel/ledger.rs`·`protection/lines.rs`·`manage/{checkpoint,package_target}.rs`·`strategy_registry/*`는 여전히 열지 않았다.
- 실행하지 않은 것: cargo·pytest·재생·상주 기동·삭제·프로세스 조작. 수치는 전부 기존 기록 인용 또는 이번 세션 read-only 측정이다.
- 추정으로 표시한 것: 10-13 22:38 정지 사유(시각 상관만) · relay PermissionError의 원인(2중 실행 가능성).
- 이 세션이 만든 것: 이 파일 1개. 임시 파일·worktree·빌드 사본·프로세스 0. 확보 용량 0B(삭제 없음).
