---
type: plan
status: approved-pending-implementation
updated: 2026-07-11
component: 02_levels
campaign: trade-rebuild Wave 1
author: Fable(lead 지휘·설계) — 구현 = opus 팀
basis: [whitepaper/02_levels.md Part 2, flow_V2/02_levels/research.md]
---

# 02_levels 계획 — trade/levels 재구축 (Wave 1)

## 0. 목표 계약 (goal-contract 압축)

- **목표 결과**: 4폴더(observe/risk/execute/decide)에 산재한 레벨 계층 11모듈이 `trade/levels/` 단일 트리로 이주 완료 — 각 소스가 1파일로 보이고, DESIGN.md가 "TF별 무엇을 보고 → 어떤 알고리즘으로 → 무엇이 나오나"를 답하며, 구 engine/ 경로는 잔존 0(도리 B).
- **검증**: `python3 -m pytest tests/ -q` 전체 PASS(현 479 파일) + 변경 모듈 import 검증 + `grep -rn "observe.analysis.sr_levels\|risk.stop_floor\|..." engine/ bot_app/` 구 경로 참조 0건 + 슬라이스별 아래 명시 게이트.
- **제약(불가침)**: 불변식 I1~I8 · research.md §A 각 모듈 ⭐보존 불변식 전량(구현 diff에서 하나씩 체크) · 레벨은 방향을 만들지 않음 · lookahead 금지(closed-candle only).
- **경계(이번 wave에서 건드리지 않는 것)**: zone_scenario.py 본체(Wave 2 — import 전환만) · executor 스테이지 **순서**(structural→floor; import 전환만) · position_monitor(Wave 3) · EV/entry_quality/win_prior(외부 SSOT) · 안전코어(kill_switch·broker) · M4~M7 거동변경(Park-Irwin 게이트 선결 — 범위 밖).
- **일시정지 조건**: pytest 회귀를 2회 시도로 못 풀 때 · 보존 불변식과 개선이 충돌할 때 · scope 밖 파일 수정이 필요해질 때 → lead 판정.

## 1. 목표 파일 구조

```
trade/levels/
  DESIGN.md            # living 설계 — §4 규격
  api.py               # 단일 진입점: build_sr_map · select_style_sr/directional/significant
                       #   · mtf_confluence_mult (시그니처 현행 유지 — 소비처 최소 diff)
  model.py             # GradedZone(+tier 필드)·TFLevels·SRLevelMap·StyleSR (frozen 유지)
  sources/             # 레벨 후보 생산자 — 1 기준점 = 1 파일, 공통 계약: candles→[RawLevel]
    swing.py           #   프랙탈 스윙 (sr_levels._raw_swing_levels 승계, T1)
    volume_profile.py  #   POC/VAH/VAL (T2)
    fib.py             #   골든포켓 (fibonacci.py 이주, T3 — co-locate만)
    key.py             #   PDH/PDL·PWH/PWL·1h스윙 (key_levels.py 이주, T1 구조)
    round_number.py    #   라운드넘버 (key.py에서 분리 승격, T1 — Osler 메커니즘)
    vwap.py            #   ⭐신설 anchored VWAP (T1 조건부 — anchor 규칙 deterministic 고정)
    liquidation.py     #   ⭐신설 청산 클러스터 (T2 score-only — 데이터 가용성 probe 선행)
    trendline.py       #   ⭐신설 빗각/사선 (T3 observe-only — GradedZone 편입 금지, 동적 feature)
  cluster.py           # _cluster 이중조건 병합 + touch 측정 + 연속강도 합성(zone_score 승계 축소판)
  select.py            # selector 3종 + squeeze-reject + tier 기반 anchor 자격(M5는 게이트 후)
  stops.py             # stop_floor + structural_stop 이주 (carve-out·widen-only·순서 계약 보존)
  targets.py           # tp_policy + exit_depth 이주 (H-1 라이브 배선 판정은 Wave 3 소관)
  basis.py             # sl_basis_registry 이주 (last-writer 체인·"zone_scenario" 키 불변)
```

- primitives(`find_swing_highs/lows`·`wilder_atr`)는 **이번 wave에서 이동하지 않음** — 레벨 밖 다수 엔진이 소비(research A-4). trade/levels가 `engine.observe.analysis`에서 import(잠정 상향 의존 1건, trade/README 이주 지도에 명시). Wave 5(observe 이주) 때 처리.

## 2. 설계 결정 (D1~D9 — 각 결정 = 근거 + 검증)

| # | 결정 | 근거 | 검증 게이트 |
|---|---|---|---|
| **D1** | 이주는 "복사"가 아니라 **개서** — 단 알고리즘 거동은 보존 불변식 우선, 개선은 아래 D2~D8로 한정(무근거 리팩터 금지) | 대표님 규칙2 + 원칙 6(무지성 리팩토링 금지)의 균형 | diff 리뷰에서 보존 체크리스트(research §A ⭐) 전량 대조 |
| **D2** | `GradedZone.tier` 필드 부착(T1/T2/T3, 백서 결정1·M1) — 기존 5-family 분류만, anchor 자격 로직은 **미변경**(M5는 Park-Irwin 후) | 백서 M1(byte-identical 라벨) | 기존 좌표 byte-identical 회귀(pytest + 존 스냅샷 비교) |
| **D3** | 신규 소스 3종: ①`vwap.py` — anchor 규칙 **고정**(룩백 내 최대 prominence 스윙극점 + 주/월 경계 + 거래량 top-k 봉; discretionary 금지) ②`liquidation.py` — forceOrder 실측 binning(B계열) 우선, 투영(A계열)은 OI 가중 보조; **구현 전 데이터 가용성 probe**(forceOrder 히스토리 저장 여부 미확인) ③`trendline.py` — neurotrader 계열 제약 하 slope 최적화 + log-scale 산출·저장 → **S7에서 빗각 전략(엔진)으로 즉시 배선**(D10) | Track B 주제1~3 + 백서 M2(프룬과 동시 = 순증 아닌 교체) | 신규 소스는 **기존 family 좌표 불변**(aux 추가만) — 오프라인 스냅샷 diff 0 + 신규 family 기여 백테 확인 |
| **D10** | **⭐dead-end 금지·2층위 배선 원칙(대표님 2026-07-11 판정 — 계획 개정의 근거)**: 신규 산출물은 상시 observe-only로 남기지 않는다. **층위 구분** — ⓐ*전략 발화 층위*(개별 엔진 native 좌표·조건): 페이퍼 섀도우 실매매가 곧 검증 환경이므로 **즉시 배선**, 결과 나쁘면 해당 전략만 OFF(전례: FearGreed). 신설 엔진은 기존 온보딩 경로 재사용 — 무소속 엔진은 전략R(catchall)이 **scout 0.25× 사이징으로 자동 흡수**(리스크 캡 내장), 성적표(engine_health·by_strategy) 축적 후 정식 전략 승격/OFF 판정. ⓑ*공통 인프라 층위*(전 전략 공유 SR anchor 자격·사이징 load-bearing): 전략 단위 OFF가 불가능한 오염이므로 여기만 Park-Irwin/성적 게이트 뒤(T-tier는 이 층위의 라벨). Track B의 "T3 observe-only" 권고는 ⓑ층위 한정으로 재해석 — ⓐ층위 배선을 막지 않는다 | 대표님 원문: "빗각매매도 하나의 전략… 산출 알고리즘 짠 다음 전략으로 배선… 결과 안 좋으면 전략을 잠시 꺼두면서 보완" + [[feedback_no_dormant_finish_and_integrate]] | S7 게이트 참조 |
| **D4** | **(H-9 반증 반영 개정, 2026-07-11)** zone_score 처분 = 옵션 A(order-path byte-identical): `grade_zones` 삭제(소비자 진짜 0 확인) + **진짜 record-only 42필드만** emit 프룬(zf_* 전부 + 비-strength zstr_*) + 연속강도 합성을 `cluster.py`로 승계. **`zstr_sup/res_strength` 2필드는 emit·산출 유지** — entry_evidence tilt(기본 ON)의 order-path 입력이므로(H-9). H-8 CPU 부채는 부분 실현(직렬화 표면 축소, 강도 계산은 존치)로 정직 기록 | H-9(S4 coder STOP 발견 — "소비자 0" 전제 반증) · 옵션 B(tilt de-wire)는 오프라인 근거 없는 거동 변경이라 도리 B 위반으로 기각 | test_entry_evidence 10/10 유지(byte-identical 증명) + pytest 전체 |
| **D4-b** | **zstr tilt 정당성 판정 슬라이스 등록**: AUC 게이트(M3/M4) 하니스에서 zstr strength의 tilt 기여를 오프라인 측정 → 유지(게이트 통과) 또는 de-wire(미통과, 2-lens REFUTE 동반). 백서 02 P-2 ↔ 03 ④-D′ 모순의 근본 해소 | 미검증 신호가 게이트 없이 order-path에 이미 배선된 기존 상태의 정직화 | M3 선행 |
| **D5** | `stops.py` 통합 이주 — carve-out 3지점(stop_floor 내부 + executor 호출측 + "zone_scenario" 키)·widen-only 양방향·`_swing_extreme` 공용 SSOT·executor 순서(structural→floor) **전량 보존**. 40엔진 SL geometry 통합(백서 결정3·M7)은 **범위 밖**(최대 위험, F1 정합 선결) | research A-7/A-9 ⭐ + 백서 M7 게이트 | `tests/test_stop_floor.py`(carve-out 케이스)·`test_structural_stop.py`·`test_path_gate_coverage_pin.py` PASS |
| **D6** | `targets.py` 이주 + **H-1 기록·이관**: tp_policy는 백테 전용임을 DESIGN.md에 명시(백서 §1.7 반증 정정), position_monitor 라이브 배선 판정은 Wave 3(manage) 슬라이스로 등록. H-7(TP2 소유권)은 Wave 2 이관 | research §0 H-1/H-7 CONFIRMED | simulator import 전환 후 백테 스모크 + 이관 항목이 flow_V2/README 지도에 기재 |
| **D7** | `select.py` squeeze-reject·비교차 선택·center 단일 라우팅 그대로 — **계단식 room(M6)·T3 anchor 박탈(M5)은 범위 밖**(Park-Irwin 선결) | 백서 M5/M6 게이트 | 현행 selector 회귀 pytest |
| **D8** | 위생 정리: H-2 스테일 주석 정정 · H-3 fib docstring 4.236 삭제 · H-5 dead τ "2h" 제거 · H-4 strategies.py 엔진셋 사본에 원본 위치 주석 갱신 · H-6 테스트 신설(`analyze_key_levels` 산출 dedicated·find_swing·wilder_atr) | research A-13 | 신설 테스트 PASS + 주석 diff |
| **D9** | DESIGN.md = §4 규격으로 작성, `flow/03_levels/` 3파일은 tombstone 처리(redirect 1줄) | 문서 이원화 방지(캠페인 규칙) | dangling 참조 grep 0 |

## 3. 슬라이스 분해 (각각 독립 검증·독립 커밋)

| # | 슬라이스 | 내용 | 게이트 |
|---|---|---|---|
| **S1** | 골격+모델 | `trade/levels/{model.py, api.py}` 신설 — GradedZone(+tier)·selector 시그니처를 sr_levels에서 이주, sr_levels.py 본체 로직 이동+구파일 삭제, 소비처 4파일 import 전환 | pytest 전체 + 존 좌표 스냅샷 byte-identical |
| **S2** | sources 분해 | swing/volume_profile/fib/key/round_number 분리 이주(+fibonacci.py·key_levels.py 삭제, 소비처 6파일 전환) | pytest + 스냅샷 diff 0 |
| **S3** | 신규 소스 | vwap.py·liquidation.py(probe 선행)·trendline.py 신설(D3) + tier 부착(D2) | 기존 좌표 불변 + 신규 family 오프라인 백테 기여 확인 |
| **S4** | 강도·프룬 | cluster.py 연속강도 승계 + grade_zones 삭제 + emit 프룬(D4) | pytest + emit 소비자 0 확인 |
| **S5** | stops/targets/basis | stop_floor·structural_stop·tp_policy·exit_depth·sl_basis_registry 이주(D5·D6), executor/scan_helpers/pre_tp_profit_trail/simulator import 전환 | pytest(핀 테스트 포함) + 백테 스모크 |
| **S6** | 문서·정리 | DESIGN.md 완성 + flow/03_levels tombstone + H-2/3/5 위생(D8·D9) + result.md 작성 | grep 정합 + 2-lens REFUTE |
| **S7** | **빗각 전략 배선(D10-ⓐ)** | `TrendlineBounce`(빗각 터치 반등, 리테스트 진입) 엔진 신설 — `evaluate(snapshot)→TradeSignal` 계약 준수, trendline.py 소스 소비, ①taxonomy 플러그인 등재(`default_enabled=True`) ②`sl_basis_registry` 등재(`test_engine_roster` pin이 강제) ③전략 소속 = 초기 무소속 → 전략R scout 0.25× 자동 흡수(리스크 캡) ④좌표는 엔진 native(공통 SR anchor 미사용 — ⓑ층위 게이트와 무관) | pytest(`test_engine_roster` 포함) + 봇 재시작 후 페이퍼 발화 확인 + 성적표에 engine 라벨 분리 확인. 이후 성적 축적 → 정식 전략 신설/OFF 판정 |

- 순서 원칙: S1→S2는 연속(좌표 SSOT 이동), S3·S4는 병행 가능, S5는 S1 후 언제든, S6·S7 최후(S7은 S3의 trendline.py 선결).
- **vwap/liquidation 소스의 전략 배선 지도(D10-ⓐ 후속)**: anchored VWAP → 기존 `VWAPReclaim`(세션 VWAP) 강화 또는 AVWAP reclaim 전략 신설, 청산 클러스터 → `LiquidationRecover`·`Tier1LiquidationReentry`의 레벨 컨텍스트 주입 — 기존 엔진 거동 변경이므로 Wave 2(전략층 개서) 슬라이스로 등록(여기서 배선 누락 금지).
- **검수**: stops/basis는 review_priority(stop_loss_logic) — S5 후 `safety-reviewer`+`quant-reviewer` 2-lens REFUTE 필수, S0=0 확인. 전체 완료 시 `/deep-review` 권장.
- **봇 운영**: 각 슬라이스 커밋 후 봇 재시작 필요(import 경로 변경). 슬라이스 사이 시스템은 항상 온전(단일 거주).

## 4. DESIGN.md 규격 (대표님 요구 "열면 보이는 설계")

각 소스 파일당 한 표:

| 항목 | 내용 |
|---|---|
| 무엇을 보나(입력) | TF·캔들 수·보조 데이터(예: swing — TF별 확정봉, scale 2/3/5 프랙탈) |
| 어떻게 만드나(알고리즘) | 수식·임계와 그 근거(문헌/실측/미검증 구분 — 0-A) |
| 무엇이 나오나(출력) | RawLevel(price, family, tier, prominence, …) |
| 누가 쓰나(소비) | cluster→select→zone_scenario 경로 + **배선 전략**(이 소스를 소비하는 엔진/전략 — 없으면 배선 슬라이스 번호 명기, 공란 금지 D10) |
| 증거 등급 | T1/T2/T3(공통 anchor 자격 층위 ⓑ의 라벨) + 근거 1줄 + Park-Irwin 통과 여부 |

+ 문서 말미: 병합·강도 합성 전체 흐름도, 보존 불변식 목록(research §A ⭐ 승계), 백서 M3~M7 후속 게이트 상태.

## 4-b. S7 검수 결과 기록 (2026-07-11, 커밋 6a2e31f)

- **2-lens REFUTE 완료**: safety(단일경로·게이트 우회·mainnet·등재 6지점) + quant(수식 손재계산·lookahead 3가설 기각·미러 대칭) — **S0=0·S1=0**.
- **수술 반영 3건**: ①reclaim 마진 게이트(0.25×ATR — 비관통 fit 상 close>line 자명성 보강) ②터치=독립 클러스터 계수(연속봉 이중계상 제거) ③트리거 봉 제외 fit(자기참조 제거, value_at(n_bars) 1봉 연장 검사). fee 하한 = executor fee_edge 하류 binding 확인(executor.py:810).
- **defer(S3, 페이퍼 성적표 소관)**: 동시 성립 시 long 선평가 편향 · 엔진 자체 쿨다운 없음(큐 dedup/cooldown 흡수 전제) · TP 양수 가드(형제 공통 컨벤션).
- **/deep-review signal-side + /indie-review**: S5(stops/basis 이주)와 묶어 S6에서 1회 실행(중복 검수 방지).

## 5. Wave 1 범위 밖 이관 기록 (누락 방지)

- **M3** Park-Irwin harness — F2 백테 패리티 선결(캠페인 병행 트랙).
- **M5** T3-only anchor 박탈 / **M6** 계단식 room / **M7** SL geometry 40엔진 통합 — M3 통과 후.
- **H-1** tp_policy 라이브 배선 판정 → Wave 3(06_manage). **H-7** TP2 소유권 → Wave 2(03_strategy_scenario).
- EV prior 복귀(백서 축 B)·shrink k 통일(축 C) — 04_entry/07_learn wave 소관.
- **F-1(safety 2-lens 발견, S2)**: 스캔 facade(`adapters.py:59`·`scan.py:649`)에 엔진별 예외 격리 없음 — 엔진 1개 예외가 사이클 전체 진입평가 중단(fail-closed라 안전 방향, 전 엔진 공유 구조). `EngineRegistry.safe_evaluate` 기존재 — 배선만 필요. **Wave 2(strategy 이주) 슬라이스로 등록.**
