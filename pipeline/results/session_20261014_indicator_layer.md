# 2026-10-14 지표 층 — 구간 사이 지표 진입·확인 진입 (엔진 v62, D-69~D-74)

## 1. 목표
정민님 2026-10-14 지시:
- "필요한 코드작업 전부 다 마무리한 뒤에 VWAP·거래량 가중 이평선 같은, 진짜 트레이딩에 잘 쓰이고 도움 되는 지표를 전부 지표로 구현해서 매매에 참고할 수 있도록 시스템 짜놔. 그런 게 전략이고 판단에 쓰이는 거다."
- "매물대 지지·저항 구간 사이에서도 이런 지표들이 특정 시그널을 발화할 때 진입할 수 있고, 지켜보면서 확인하고 진입할 수도 있다."
- 후속 질문: "지표 구간에서도 카드 생성할 수 있는 거 아니야? 지표가 좋은 신호 주면 그것도 카드에 쓸 수 있는 거 아닌가?" → 그렇다. 지표 선 자체를 구간으로 만들어 그 자리에서 카드를 만든다(§3).

선행 작업(v61 남은 코드, 같은 브랜치 `v3/v61-pipeline`, worktree `C:/pt/wt_hier`):
- ebfd1ce6: ⚠-7 사다리 문구를 바로잡음.
- 3d6f63c5: crypto-shadow `no_private_capability` 오탐을 처리함. 데스크 QA 스크립트의 `/listenKey` 차단 정규식을 가드 예외로 둠.
- c1490ee1: D-67 일일 진입 빈도 감시. 퍼널 원장에 KST 일별 진입·카드 수, 최근 31일 단계별 막힘 상위 6을 넣고 하루 15건 미만을 표시함.
- 62545aec: 상주 레지스트리를 MAJOR_* 1.0.14 · SHORT_* 1.0.1로 바꿈. v62 번들 재발행 때 다시 바뀐다.

## 2. 지표별 근거와 역할 (researcher 조사, 2026-10-14)

근거 등급:
- P = 동료 심사 논문
- WP = 워킹페이퍼
- BT = 벤더 백테스트
- PR = 실전가

Δpp는 기본 승률 50% 근처에서 승률이 움직이는 폭이다. Δ5pp ≈ 0.2 로그오즈에 해당한다.

| 지표 | 크립토 근거 | 역할(엔진 v62) | 가중치 |
|---|---|---|---|
| 당일 VWAP(±σ) | 크립토 연구 없음. 주식 QQQ WP(Zarattini & Aziz 2023) | 보조 구간(장전 자리). ±2σ 평균회귀는 다음 묶음 | 0 |
| 주간 VWAP | 없음 | 보조 구간(H1·H4) | 0 |
| 앵커드 VWAP | 없음(PR: Shannon) | 보조 구간. 앵커는 확정 스윙만, PIT | 0 |
| EMA20(·50) | 이평 규칙이 크립토 기술 규칙 중 가장 강하다(Corbet et al. 2019 *FRL*, Grobys et al. 2020 *FRL*, Detzel et al. 2021 *FM*). 5분봉 규칙 단독은 열위(Resta et al. 2020) | 보조 구간(추세 방향 눌림). 추세 일치는 이미 점수에 있다 | 0 (기존 trend 특성) |
| 돈치안 20 | 범위 돌파가 예측력 있는 규칙(Gerritsen et al. 2020 *FRL*, 일봉). 돈치안 앙상블 순 Sharpe > 1.5(Zarattini et al. 2025 WP) | Breakout 점수 특성 `donchian`(4H) | BO 12 |
| 분기 시각 불균형 | Binance 무기한 :00/:15/:30/:45 첫 1분 주문 불균형이 4~12h 예측(Kim & Hansen 2026 arXiv, 단일 WP) | 점수 특성 `qh_imbalance`(실험) | 전 플레이북 8 |
| 1~4h 과열 반전 | BTC 1·2·4h 음의 자기상관(De Nicola 2021), 장중 반전(Wen et al. 2022) | 기존 `overextended` 특성(D-54)이 이미 담음 | 기존 |
| 볼린저 압축 | 주식에서 대중화 뒤 손실(Fang et al. 2014). 크립토 연구 없음 | 기록 특성 `compression` | 0 |
| RSI14 | 오실레이터 계열 표본 안 유의, 표본 밖 BTC 없음(Hudson & Urquhart 2021) | 기록 특성 `rsi`(Cardwell 범위) | 0 |
| 슈퍼트렌드(10,3) | 없음(PR·BT) | 기록 특성 `supertrend`. 추적 청산 A/B는 다음 묶음 | 0 |
| VWAP 위·아래 | 없음 | 기록 특성 `vwap_side` | 0 |
| EMA 배열 | 추세 사실과 중복 | 기록 특성 `ema_stack` | 0 |

**빼는 것(같은 정보 이중 계산 또는 근거 없음):**
- OBV: CVD가 더 많은 정보를 담는다.
- MACD·Stochastic RSI·CCI: RSI와 같은 최근 수익률 변환이다.
- ADX·EMA 리본·PSAR: 효율비·EMA 추세와 중복이다.
- 일목: 9/26/52 중간값이라 돈치안과 중복이다.
- 하이킨아시: 체결할 수 없는 가격이라 판단·체결에 쓰면 편향된다.
- 클래식·카마릴라 피벗: 근거가 없다. 전일·전주 고저종은 기존 기간 레벨에 있다.

**출처 목록:**
- Corbet, Eraslan, Lucey & Sensoy (2019) *FRL* 31:32–37
- Grobys, Ahmed & Sapkota (2020) *FRL* 32
- Detzel et al. (2021) *Financial Management* 50(1)
- Gerritsen et al. (2020) *FRL* 34:101263
- Zarattini, Pagani & Barbon (2025) WP rp2580
- Hudson & Urquhart (2021) *Ann. Oper. Res.* 297
- Resta, Pagnottoni & De Giuli (2020) *Risks* 8(2):44
- De Nicola (2021) *Ledger* 6
- Wen et al. (2022) *NAJEF* 62
- Shen, Urquhart & Wang (2022) *Financial Review* 57(2)
- Kim & Hansen (2026) arXiv 2607.09426
- Fang, Jacobsen & Qin (2014) *JPM*
- Zarattini & Aziz (2023) SSRN 4631351

## 3. 설계 (STRATEGY D-69~D-74)

- **D-70 보조 구간.** 지표 선(EMA20·50, 당일·주간·앵커드 VWAP)을 sTF 마감마다 계산한다. 선 ± 0.25·A_s 폭의 구간으로 만들어 지도 `ViewSet.overlays`에 넣는다.
  - 정적 구간과 겹치는 것은 버린다(그 자리는 구조 카드가 맡는다).
  - 레인당 최대 4개다.
  - 등급 Minor이고 blocking이 아니다. 목표·위치·방어 구간으로 쓰지 않는다.
  - LSM은 같은 행으로 접근·닿음·버팀을 추적한다. 그래서 닿음 → 분 단위 장전(D-49) → 하위 TF 발화 → 사다리(D-53) → 관리 경로를 그대로 쓴다.
- **D-71 IND_PULLBACK.**
  - 보조 구간의 반전형(SB-R·RF-R) 카드다. 15m·1H·4H에서, 추세 방향(WITH)일 때만 만든다.
  - 여지 1.5R 이상, T1 = 다음 구조 구간, 우선순위 2다.
  - SHORT_*는 구조 구간만 맡는다(`anchor_line = STRUCTURE`).
- **D-72 점수 특성 7개.**
  - `donchian`(BO 12)과 `qh_imbalance`(8, 실험)에만 가중치를 준다.
  - `vwap_side`·`ema_stack`·`compression`·`rsi`·`supertrend`는 가중치 0으로 기록만 한다.
- **D-73 역추세 확인 진입.** CounterTrend 카드는 SCOUT 없이 CONFIRMATION부터 들어가고, SCOUT 예산은 확인 단계로 넘긴다.
- **D-74 진입마다 점수 기록.** 원장 `EntryPayload`와 카드북 readmodel에 남긴다. 섀도우 50건 검증의 재료다.

## 4. 구현 현황 (브랜치 `v3/v61-pipeline`, worktree `C:/pt/wt_hier`)
| 커밋 | 내용 |
|---|---|
| ebfd1ce6 · 3d6f63c5 · c1490ee1 · 62545aec | v61 남은 코드: ⚠-7 문구, 섀도우 안전 시험 오탐, D-67 일일 진입 빈도 감시, 상주 레지스트리 |
| 809b2a4c | `crypto-map/src/studies.rs`: VWAP·σ, 직전 돈치안 채널, 볼린저 폭 순위, 와일더 RSI, 슈퍼트렌드. 순수 함수이고 §5-4 연산만 쓴다 |
| 77791563 | D-70·D-71 보조 구간: `crypto-map/src/overlay.rs`, `ViewSet.overlays`, `ViewId` 보조 표식(u32::MAX), LSM 트랙 생성, 재지정 금지, 런타임 map close 연결, 카드 `anchor_line`, 패키지 사실 `anchor_line` |
| da0e8d90 | D-72 점수 특성(`score/indicators.rs` + 커널 `entry/indicators.rs`), D-73 역추세 확인 진입(`entry.counter_trend_confirm_only` + SCOUT 예산 이월), D-74 `EntryPayload.score` |
| (이번 커밋) | 엔진 v62, 번들 MAJOR_* 1.0.15 · REFERENCE_* 0.53.0 · SHORT_* 1.0.2(`create_when anchor_line = STRUCTURE`) · IND_PULLBACK 1.0.0, 레지스트리, 번들 스키마 `anchor_line`, STRATEGY D-69~D-74 본문 |

**v59 비교군**(`apply_v59_strategy_arms`)에서는 보조 구간(`map.overlay = OFF`), 점수(`ScorePolicy::OFF`, 지표 포함), 확인 진입을 모두 끈다. 끈 상태의 새 필드는 해시에서 빠지므로 earlier-arm 바이트는 그대로다.

**rustfmt 주의.** 저장소에 rustfmt 설정이 없고, 기존 파일 일부는 기본 형식이 아니다. 파일 전체에 rustfmt를 돌리면 형식만 바뀐 줄이 생긴다. 이번에 생긴 것(orders.rs, arbitration.rs, tests/score.rs, kernel_fixture)은 되돌렸다. 새 파일만 rustfmt로 정리했다.

## 5. 시험·검증 (10-14 슬롯 02:26~04:25, stockbot 6e 배정, -j1·BelowNormal·실행 파일 1개씩)
- **기준(v61 HEAD 89b3457b + v61 남은 코드 4커밋)**:
  - 실행 파일 177개(5개 크레이트 77 + crypto-runtime 100)를 모두 돌렸다. DLL 초기화 실패는 0건이다. 10-13 실행에서는 76개가 실행조차 되지 않았다.
  - 5개 크레이트에서는 `recipe_packages` 6건(워크트리 CRLF로 이미 알려진 실패)만 실패했다.
  - runtime 실패 52건은 세 가지로 나뉜다.
    - 환경: 워크트리에 `data/lake`·`.venv-win`이 없어서 생긴다(context_layer·macro_context·replay_determinism·kernel_stage·quarantine·options_cross_venue·control::tests).
    - 기존 실패 목록(`known_red.txt`)에 있는 것.
    - M15 직렬화 비교 시험 1건: 시험 자체의 결함(Value 키 정렬)이다. v62 커밋에서 고쳤다.
- **v62(58c3bcf3)**:
  - 177개 중 176개를 실행했다. 1개(major_kernel)는 슬롯 마감 04:25에 가드가 멈췄다.
  - 기준에 없던 새 실패는 2건이다. `i47_identity`의 map 해시 차이는 D-70 `map.overlay` 직렬화로 의도한 변경이고 시험에 기록했다. `major_structure`는 1.0.14 고정을 1.0.15로 바꿨다. 둘 다 고쳤지만 아직 재실행하지 않았다.
  - `kernel_core5_capital` 2건이 실패에서 통과로 바뀌었다. 267초 걸리는 시험이라 타이밍성으로 본다. 고쳐졌다고 주장하지 않는다.
- **단위 시험(직접 실행)**:
  - crypto-map: overlay 5, studies 5, lsm 보조 트랙 1 — 통과.
  - crypto-scenario: score 18(D-72 2건 포함) — 통과.
- **check --tests**: domain·map·scenario·campaign·shadow·runtime·surface 통과. crypto-py는 `MemberSource::IndicatorLine` 분기가 빠져 컴파일 오류가 날 상태였고, 고쳤지만 아직 확인하지 않았다.
- **안전 불변식**: `safety_invariant_check.py`로 변경 파일 전부를 검사했고 통과했다.
- **아직 안 한 것**(다음 슬롯, `C:/pt/hier_ab/v62_slot2.sh`):
  1. crypto-py check
  2. clippy -D warnings
  3. 목표 시험 재실행
  4. release `--features live` 빌드
  5. 11일 기능 확인 재생 3회(full · IND 제외 · IND만)
  6. 수락 검사 `v62_accept.py`: 보조 카드·IND 캠페인·FIRED donchian/qh_imbalance·D-73 확인 진입 경로·원장 행 3배 상한·퍼널 항등식
  7. 3.1년 재생
- **D-73 경로 확인(코드)**: `trigger.rs:191` `find_next_stage`는 카드가 TRIGGERED가 되면 미체결 SCOUT를 은퇴시키고, 캠페인이 없으면 CONFIRMATION을 다음 단계로 고른다. 그래서 SCOUT가 거부돼도 확인 진입은 열린다. 실제로 발생하는지는 재생에서 `score:ENTER:CounterTrend:Confirmation > 0`으로 확인한다.
- 브랜치 이름은 아직 `v3/v61-pipeline`이지만 내용은 엔진 v62다.

## 6. 남은 위험
- VWAP 계열은 크립토 근거가 없다. 그래서 장전 자리로만 쓰고 점수 가중치는 주지 않는다. 판정은 섀도우가 한다.
- 보조 구간이 늘면 접근·닿음 사건과 카드 행이 늘어난다. 11일 기능 확인 재생에서 원장 행/일을 재고, 3배를 넘으면 배포를 막는다(원장 1GB 경보, ARCHITECTURE §3 a).
