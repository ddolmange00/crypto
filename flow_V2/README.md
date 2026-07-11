---
type: board
status: active
updated: 2026-07-11
tags: [crypto, flow_v2, trade-rebuild, campaign, ssot]
---

# flow_V2/ — trade/ 재구축 캠페인 기록 SSOT

> **목적(대표님 2026-07-11):** whitepaper/ 목차를 물리 코드 트리 `trade/`로 물질화하는 재구축 캠페인의 **단계별 리서치·계획·완료 기록**을 누적한다. 구 `flow/`는 engine/ 시대 문서 — 컴포넌트가 trade/로 이주 완료되는 시점에 해당 flow/ 문서는 은퇴(tombstone)한다.
> 설계 기준서 = `whitepaper/`(고정 스냅샷, 2026-07-10 Grok 검수 S0=0). 살아있는 컴포넌트 설계 = 이주 완료 후 `trade/<comp>/DESIGN.md`.

## 캠페인 3대 규칙 (대표님 2026-07-11 확정)

1. **매 단계 리서치 필수 (opus 실행)** — 외부 자료조사(investigate 하니스: fan-out→정독→적대 교차검증→인용) + 내부 코드 지형(researcher: file:line 전수 지도) **이중트랙 병렬**. 백서 §2-2 기조사분은 중복 재조사하지 않고 갭만 보강.
2. **무비판 복사 금지** — 기존 파일을 "비슷한 기능이네" 하고 그대로 가져오지 않는다. 기존 알고리즘의 보완점·부족한 점을 진단하고 **개선판으로 변형해 안착**한다. 단 실사고 봉합 자국(미세 불변식·carve-out·멱등 가드)은 유실 금지 — research.md가 전수 목록화하고 plan.md가 보존/개선을 명시 판정한다.
3. **단계별 기록 누적** — 각 단계 폴더에 `research.md`(조사) → `plan.md`(계약·슬라이스·검증) → `result.md`(완료된 모습·검증 출력·잔여) 3파일. 다음 세션이 그 지점에서 이어받는다.
4. **dead-end 금지(배선 의무, 대표님 2026-07-11)** — 새로 산출하는 레벨·신호·데이터는 소비 전략/엔진이 같은 wave 안에 배선되거나 배선 슬라이스가 명시 등록돼야 한다. 상시 observe-only 신설 금지. **검증은 페이퍼 섀도우 실매매 + 전략 단위 on/off·성적표·suppression으로**(신설 엔진 = 전략R scout 0.25× 자동 흡수 온보딩). 오프라인 게이트(Park-Irwin)는 전략 OFF로 격리 불가능한 **공통 인프라 층위**(전 전략 공유 anchor·사이징 load-bearing)에만 적용한다. 상세 = `02_levels/plan.md` D10.

## 이행 도리 (whitepaper README 승계)

- **도리 B — 전면 교체:** 검증(pytest·오프라인 백테·replay·2-lens REFUTE)은 **교체 전 오프라인**에서 완료 → trade/에 개선판 안착 + 구 engine/ 경로 **같은 슬라이스에서 삭제**(이중 거주 0, 이행 플래그 잔존 0). 관측-병행(record-only/shadow) 이행 금지.
- **안전코어 = 제약, 개선 대상 아님:** kill_switch(fail-CLOSED/OPEN 비대칭)·broker mainnet 3중 게이트·`evaluate_order` 단일 초크포인트·SL no-retreat ratchet은 **byte-identical 이주만** 허용.
- **불변식 I1~I8**(whitepaper/00_overview.md §4) 전 단계 서두 재확인.
- 거동 변경 파라미터는 백서 게이트(Park-Irwin: 비용 포함·OOS·랜덤레벨 대조) 통과 전 load-bearing 금지.

## 단계 지도 (번호 = whitepaper 파일 번호 정렬)

| 단계 | 백서 | trade/ 목적지 | 성격 | 상태 |
|---|---|---|---|---|
| **02_levels** | 02_levels.md | `trade/levels/` | **Wave 1** — 4폴더 산재 11모듈 단일화 + 정점 개선 | 🟠 구현 중 — S1 ✅ cd0de62 · S2 ✅ 56b4d43 · S3 ✅ 97dc056 · **S7 ✅ 6a2e31f(빗각 전략 라이브, 2-lens S0=0)** · S4 ✅ b497c51(H-9 반증 반영 옵션 A) / S5 진행 → S6(문서+deep/indie-review) |
| 03_strategy_scenario | 03_strategy_scenario.md | `trade/strategy/` | Wave 2 — 엔진 계약·mixing·9셀 매트릭스·시나리오 | ⚪ 대기 |
| 04_entry | 04_entry.md | `trade/entry/` | Wave 3 — EV·등급·사이징·OrderRequest seam | ⚪ 대기 |
| 06_manage | 06_manage.md | `trade/manage/` | Wave 3 — 5초 관리 루프 | ⚪ 대기 |
| 07_learn | 07_learn.md | `trade/learn/` | Wave 4 — 되먹임 (최중검수, learning-loop S0 규율) | ⚪ 대기 |
| 01_observation | 01_observation.md | `trade/observe/` | Wave 5 — [틀] 수집 계층 이주(개서 최소) | ⚪ 대기 |
| 05_risk | 05_risk.md | `trade/risk/` | Wave 5 — [틀·안전코어] byte-identical 이주 | ⚪ 대기 |
| 08_infra_ops | 08_infra_ops.md | `trade/execute/`·`trade/infra/` | Wave 5 — [틀·안전코어] byte-identical 이주 + engine/ 소멸 | ⚪ 대기 |
| F2_backtest_parity | 00 §5-1 축 H | `trade/infra/backtest` | Wave 1~2 병행 — 거동 교체 검증의 선결 인프라 | ⚪ 대기 |

상태 어휘: ⚪ 대기 · 🔵 리서치 · 🟡 계획 · 🟠 구현 · 🟢 완료(result.md + 검증 출력 존재 시에만).

## 잔여 등록 (deep-review Wave 1 pass, 2026-07-11 — 전부 이주 이전부터 존재한 latent, S0/S1=0)

| # | finding (S2 이상) | 배정 |
|---|---|---|
| R-1 | **paper resting leg2 체결 직후 재시작 → 체결이 CANCELED 오분류** — ledger 귀속 영구 소실, opener qty↔포지션 발산(학습 venue=paper라 net-R 오염 직결). `_filled_resting` in-memory 전용이 뿌리 | **독립 수정 슬라이스(우선)** — 05_risk/08_infra wave 대기 없이 착수 가능 |
| R-2 | **resting leg2 증거금 미예약** — compute_used_margin이 오픈 포지션만 합산, 교차 심볼 인터리빙으로 max_total_margin_pct 초과 가능. + scout 봉쇄 2축 침식(max_concurrent 마스터OFF·전략R 정비OFF 시 grade 강제 소실)·kill 후 leg2 체결 race | **risk 슬라이스(2-lens 필수)** — 05_risk wave 또는 선행 독립 |
| R-3 | **maybe_enqueue_scenario 2중 무음 except** — 유일 큐잉 경로 예외 시 로그 0, 진입만 조용히 0 | Wave 2(03_strategy 이주 시 로깅 배선) |
| R-4 | codec 미등록 1~2자 키 silent 오복원 + iter 비-dict 라인 크래시 · 'floor' 라벨 이중 스탬퍼 귀속 합산 | Wave 4(07_learn) |
| R-5 | trendline 트리거봉 ATR 채널 자기확장(S3) · TrendlineBounce long 선평가 편향(S3) | 페이퍼 성적표 관찰로 판정 |

Wave 1 자체 파일의 채택 findings(무터치 발화·hvn 절단·내부 carve-out·wrong-side 가드·문서 정합·테스트 핀)는 S6 마감 배치에서 수정 완료 처리. zstr 값-동일성은 lead A/B probe 실측으로 확정(5,184 조합 동일, 불일치=생산불가 2h TF뿐 — flow_V2/02_levels/result.md).

## 검증 게이트 (전 단계 공통)

- 구조 이주 포함 슬라이스: `python3 -m pytest tests/ -q` 전체 PASS + 변경 모듈 import 검증 + 구 경로 참조 grep 0건.
- 거동 변경 슬라이스: 위 + 오프라인 백테/replay 근거 + 2-lens REFUTE(safety-reviewer + quant-reviewer, S0=0) — review_priority 영역은 `/deep-review` + `/indie-review` 가산.
- 완료 선언은 result.md에 검증 명령 출력 인용이 있을 때만.
