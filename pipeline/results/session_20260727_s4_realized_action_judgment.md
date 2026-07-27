# session_20260727 — 전담팀 S4: 실현 액션 판단층 (층1 봉합 2차)

- **커밋**: `a070726a` (8 files, +368/−33) · **배포**: 봇 재시작 PID 37099
- **설계 SSOT**: `01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md` §3.3 #4·#5 · §4.2 F6 · §8.2 S4
- **캠페인 위치**: S1✅ S2✅ S7✅ S3✅ **S4✅** — 잔여 S5(다음)·S6·S8·S9·S10

## [원인]
실현 강제축소 2건이 판단층 0으로 1층 직결: `ADVERSE_LIQUIDITY_SHIFT`(완화 경로 자체가 없음 — 라이브 102회 발화 축), `REVERSAL_EVIDENCE`(conviction_action 없음 — S8 점화 시 즉시 위해 전환 잠복). barrier winner floor(0.3R 고정)는 S2가 정규화한 charter 단위계와 불일치(같은 0.3R이 tight-stop 출생에선 proof의 62%, wide에선 167%).

## [수정 내용]
- `priority.py`: 두 fact에 `conviction_action=TIGHTEN_STOP` + **이중 게이트**(`_REALIZED_REDUCE_SOFTEN_SITUATIONS` — conviction ∧ proven-winner(트레일 earned-progress와 동일 charter proof 바)). 완화 하한을 cross-band로 확장(억제된 **무조건-요구** P3 partial만 — 조건부 peer 제외로 07-22 churn 클래스 부활 방지, 같은 밴드는 기존 규칙 그대로 = 잠금 거동 보존). 도달 불가 floor 주석(거짓 안전 서술) 전면 교정.
- `models.py`: `MANAGE_POLICY_VERSION` v2→v3 (09 귀인이 S4 전/후 코호트 분리 가능).
- `charter.py`: `effective_barrier_bank_min_favorable_r` 리졸버 신설(FIX-1 — kappa_scale 단일 정규화, 저장 필드는 census 문서로 명시). `service.py`는 이를 소비하고 **rejection face 사본에만** 주입(pyramid face 오염 차단).
- `manage_execution.py`: 연화된(비 EXIT_ONLY) REVERSAL은 reverse 제안 미개시(주 방어 = directive 라우팅, 게이트는 belt — 주석에 명시).

## [3채널 REFUTE 판정] (safety opus · quant opus · grok — S0=0)
S1 3건 전건 채택·봉합: ①**REVERSAL 연화=PARTIAL이 zeno 캡과 결합** → 1회 뱅크 후 영구 exhausted-HOLD + P3/P4 트레일 억제(SL 동결, c527 클래스) + S3b 뱅크의 단일 에피소드 소진 → **대안을 TIGHTEN으로 교체**(매 tick 라쳇·소진 0) ②**무증명 포지션 연화 no-op**(트레일 below_proof abstain → P2 강제축소 tick 무동작) → proven-winner 게이트로 원천 차단 ③**λ̂ 분모 창-비정합**(S7 잔여 — 런 수명 전체 집계 = 과거창 조회 시 미래 프레임 포함, 소비 시 S0 승격) → **S8 선행조건으로 명시 배정**(현재 소비자 0이라 라이브 무해).
S2 채택·봉합: 도달불가 floor 주석 / cross-band 삼킴 / charter 필드 이중산출 / pyramid face 누출 / policy version / vacuous 테스트(전면 재작성 — 이중게이트·cross-band·churn 가드·REVERSAL 실효 클램프·expired∩SIGNAL_DECAY 신거동 잠금).
반박 실패(안전 계약 성립): div0·부호 비대칭·replace 재검증 우회·reverse 체인 영구차단·ADD 누수·P0/P1/kill 침해 전부 0. F6 산술 = 기본 다이얼에서 charter 필드와 **bit-identical**(quant 손계산), floor 범위 [0.18, 0.48]R 유계.

## [검증 결과]
`pytest tests/auto_trade -q -o addopts=` → **4901 passed** EXIT=0 (커밋 전 실측). 신규 상수 0(비율·기존 클램프 재사용 — 0-A).

## [남은 위험 요소]
- 🔴 **S8 선행조건**: `learn/scan_disposition.baseline_arrival_rate` 분모를 창-교집합/as-of 절단으로 재정의 후에만 `opposite_pressure` 소비 배선(미봉합 소비 = PIT S0).
- proven+무앵커 1-tick 창: 연화 TIGHTEN이 anchor 부재로 abstain하면 그 tick은 귀속된 HOLD(기존 브래킷 스톱이 지배 — 무보호 아님). 테스트가 보호 실존+귀속을 잠금.
- barrier floor의 ATR-노이즈 정합(kappa 0.5 코호트에서 0.48R=0.24 ATR < 노이즈 버퍼 0.5 ATR) — 관측 등재(quant Q5: 수수료 관점에선 S4가 flat 0.3R 대비 순개선, `charter_phi` census로 사후 측정 가능).
- 연화 허용 바(delta≥0 중립 포함)는 §6.4 자인 결함 — S10 outlook 등급 교체가 종단 해소.
- 연화 발화 빈도 미실측: ADVERSE 102회 중 (conviction alive ∧ proven) 비율은 페이퍼 저널로 측정 예정.

## 다음
S5 — ADD-2 add_ladder 통합 예산 + 결합위험 봉합(§8.2: scaling_cap has_filled_add 승격·add_fav_ceiling·SECONDARY barrier_room_ok·kill add_rate lock 재검).
