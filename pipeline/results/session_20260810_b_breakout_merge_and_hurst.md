---
type: session-result
date: 2026-08-10
scope: 섀도우 준비 캠페인 2일차 — 우선순위 1~4 전부 착지
status: 1·2·3·4 완료 · 5 는 대표님 승인 대기
---

# 2026-08-10 (2) — B_breakout 머지와 Hurst 축 복구

## 0. 다음 세션이 여기서 이어받는다

```
main : 4a6b0f1 계열(최신) · pytest tests/auto_trade -> 5,633 / 0 failures / 1 skipped / exit 0
우선순위 1 (wip 완결·머지)   ✅
우선순위 2 (Hurst AL+창+밴드) ✅
우선순위 3 (트리거↔체결 밴드) ✅ — 적대검수 1회전 S1 반영까지 완료
우선순위 4 (익절 종결 경로)   ✅ — 원인 재확정 후 election seam + 관측 대칭
우선순위 5 (봇 기동·센서스)   🔒 대표님 승인 대기 (정책상 runtime 시작은 명시 승인 필요)
```

## 1. 우선순위 1 — wip 완결 후 main 머지 (c4578bb3)

픽스처 6건이 빨강이었다. **근본은 role 이 아니라 마크다**: `LevelBook` 은 role 을 마크로 배정하므로
(`mid < mark` → SUPPORT) role 은 마크의 함수이지 픽스처가 고정할 수 있는 속성이 아니다. 규칙을
`weapon_fixtures.repartition_by_mark` 한 곳에 두고 전 교정 지점이 프레임 자신의 마크에서 파티션을
유도하게 했다.

**클래스 전수 열거(§3-K, grep 아닌 플러그인 계측 전수 실행):** 생산자가 만들 수 없는 픽스처 책
**25건**. 그중 4건이 이 결함을 지고 있었고 교정했다. 나머지 21건은 **장식적**이다 — 모든 책을
규칙대로 고쳐 넣는 프로브를 전 스위트에 돌렸을 때 초록이 유지됐다(= 어떤 테스트의 통과도 그
불가능한 상태에 의존하지 않는다). 검수가 경계를 더 좁혔다: `require_opinion_anchor` 호출부는
A/B/S 6곳뿐이고 나머지 파티션 읽기는 기하 필터라 이 방식으로 불가능해지지 않는다.

**재발 감사:** `test_breakout_materializes_only_on_a_book_the_producer_could_have_emitted` 가 양방향을
잠근다(정합 책=재료화 / 구 픽스처 모양=앵커 조회 실패). 뮤테이션 검증 — 전 스위트의 책을 강제
교정하면 **정확히 이 테스트만** 빨강.

### 1-b. 적대검수가 이 브랜치에서 잡은 것 (1de534fc)

3렌즈(safety·quant·test-truth) + 렌즈당 독립 refuter, 16 agents. 12건 중 5건 생존, S0 0건.

- **F1 (S2, 프로덕션·제가 실측 재현)** — 파티션 스왑이 role 만 옮긴 게 아니라 **논제를 넓혔다**.
  role 은 "former resistance" 의 *former* 를 대신 지고 있었다. supports 는 마크 아래 전 레벨을
  담으므로 3봉 교차 테스트만 남기면 밴드 안으로 눌렀다가 위로 닫은 평범한 되돌림도 통과한다.
  재현: 최저 low 가 `level.lo` 에 한 번도 못 닿은 창이 "accepted breakout retests former resistance
  as support" 로 재료화. `CellKey` 에 논제 축이 없어 A 와 B 모집단이 한 edge 셀로 섞인다 —
  **센서스가 혼합물을 재게 된다.** 고침 = role 이 대신하던 사실을 직접 진술(돌파봉 이전 구간에서
  가격이 레벨의 먼 쪽 끝을 지났을 것). 돌파봉 자신은 lookback 제외.
- **F2 (S2)** — 이 브랜치가 만든 커버리지 후퇴. S 반증 케이스의 마크가 레벨 밑으로 내려가 LONG
  후보가 0 이 되어, reclaim 연언을 지워도 초록이었다. 마크 교정으로 기권 사유를 reclaim 하나로 좁힘.
- **F4/F5 (S3)** — VPVR 격리 복합 테스트가 3 arm 중 2개에서 공허(B=봉수 미달·A=음봉). arm 별 봉 +
  **양성 대조** 도입 → 픽스처가 무기를 못 몰면 양성 대조가 먼저 빨강. SHORT kind 격리 미검증분은
  거울 테스트 신설. 둘 다 뮤테이션으로 실효 확인.

## 2. 우선순위 2 — Hurst 축 (66561560)

### 2-a. ⚠️ 인계문서 §5 의 수치 정정

`session_20260810_hurst_bias_research.md` §5 표의 **'오분류율' 열은 양측이 아니라 한쪽만 센 값**이다
(같은 문서 §5 본문의 "약 44%" 와 자기모순). sd 열은 정확했다. 제 MC 재측정(800 draw):

| n | sd | 문서 오분류율 | **실측 양측 오분류율** |
|---|---|---|---|
| 268 | 0.0629 | 24.8% | **43.6%** |
| 499 | 0.0448 | 14.8% | **25.4%** |
| 1000 | 0.0310 | 4.8% | **11.4%** |
| 1500 | 0.0256 | — | **4.9%** |
| 2000 | 0.0212 | 0.8% | **2.0%** |

즉 승인된 "창 500" 은 14.8% 가 아니라 25% 였다. **대표님 재판정 = 창 500 유지 + 임계 재교정.**

### 2-b. 구현

1. **AL 보정** (`indicators.anis_lloyd_expected_rs`) — C&D (2005) Table 1 과 소수 4자리 일치를 계약
   테스트로 고정. iid 영점 0.5844 → 0.4981. Peters 변형은 기각(실측 반대 과보정 0.4753, 표의 양
   끝에서 AL 보다 멀다 — PyPI `hurst` 기본값이라 라이브러리를 그대로 가져오면 들어온다).
2. **`hurst_from_closes`** — 가격→로그수익률 변환·lag 정책의 단일 진입점. `manage/evidence.py:336`
   이 종가를 그대로 먹여 H≈1.0 포화 → quality 항이 300/300 draw 전부 1.0 인 죽은 상수였다
   (항상 "최대 추세품질"을 주장하는 **fail-OPEN**). 네 번째 오용 자리가 생기지 않게 한 곳으로 모음.
3. **밴드를 귀무분포에서 유도** — 편향을 없애도 밴드가 측정오차보다 좁으면 임계가 아니다. 고정창에서
   0.45/0.55 는 1.08σ 폭 → 순수 랜덤워크의 **28%** 가 비-랜덤 라벨(6,000 draw).
   `σ=0.04615`(n=480·lags 10..50, MC se 0.00042) · `z=1.645` → **[0.4241, 0.5759]**, 실현 오탐 10.33%.
   대가도 같은 draw 로 측정: 진짜 동역학 검출력 82% → 62~66%.
4. **창 고정 suffix** `_HURST_RETURN_WINDOW=480` — 밴드가 그 길이의 σ로 유도됐으므로 창이 흔들리면
   임계가 조용히 틀린다. 미만이면 **기권**(fail-closed). `O5_H1_MIN_HISTORY_BARS` 264 → 495
   (raw fetch 500 = Binance kline 최저 weight 티어 상한이라 rate-limit 비용 증가 0).
5. **잠재결합 봉합** — `_classify_regime` 의 ADX 를 warmed 로. raw 조직은 넘겨받은 **모든** 봉을
   재귀 평활하므로 이 축은 fetch 깊이의 함수였다. 창을 늘리는 순간 Hurst 만이 아니라 ADX 도 같이
   움직였을 것이다.

### 2-c. 이 변경이 **하지 않은** 것

- `build_trend_facts` 의 ATR 은 여전히 raw = fetch 깊이 종속. warmed 로 바꾸면 전 TF 에 140봉 하한이
  걸려 M1 이 기권하고 M5 여유가 4봉만 남는다 → 올바른 처방은 생산자별 고정 suffix, 별도 슬라이스.
  판정 소비자 0 인 관측 기록이라 코드에 명시만 했다. **창 상향으로 H1 trend_facts 행 값이 이동한다.**
- 인계문서 §7 의 잔여 결함(AR(1) 단기의존 → TREND 오독)은 이 처방으로 안 닫힌다. 레짐을 Hurst
  단독축으로 두는 설계의 한계이며 ADX 축과의 결합 규칙 재검토가 필요하다.
- 신규 상장처럼 H1 500봉이 없는 심볼은 이제 레짐 UNKNOWN 이다(fail-closed). CORE 6심볼은 무관.

## 3. 검증

우선순위 2 시점: `pytest tests/auto_trade` -> 5,608 / 0 failures / 1 skipped / exit 0.
뮤테이션 검증 3건(F1 재현 프로브·F2 reclaim 연언·F5 SHORT kind 필터) 전부 대상 테스트 빨강 확인 후
복원, `git status` 클린 대조 완료. (세션 최종 = 5,633, 아래 우선순위 3·4 절 참조.)

## 6. 시크릿 (대표님 지적 사항 확인 결과)

`docs/PASSWORD.txt`(44B) · `docs/project_secrets.tgz.enc`(20KB) 실측:
- **git 이력 전체에 한 번도 없음** (`git log --all -- <경로>` 0건) · 현재 untracked ·
  `.gitignore:7,8` 등재됨 → **저장소 누수 없음.** 디스크에만 존재.
- 삭제는 비가역이라 대표님 명시 지시 없이 수행하지 않았다.


---

# 우선순위 3 — 트리거↔체결 밴드 상호배타 (`10317f83` → `0dab6bf4`)

## 원인
집행 게이트가 `book mid ∈ entry_band` 를 요구했는데, **그 주석이 스스로 밝히듯** 그 술어는
mark-inside-band 트리거를 거울로 삼은 것이다. closed-reclaim 트리거의 확정 조건은 종가가 밴드
**밖**이다(LONG `close > band.high`). "확정됨"과 "밴드 안"이 구조적으로 동시 성립 불가.

**11무기 실측 계수**(평가기 매핑 전수): A·A5·A6·B·BM1·C1·C2·L3·L4(leg2)·R_gex·S.
나머지 8은 `mark_inside_band` 라 정합. 인계문서의 11이 맞았다.

## 수정
무기별 분기 대신 **트리거가 자기 확정 위치를 선언**한다(`TriggerAssessment.confirmed_beyond_band`
→ `TriggerEvidence` → intent, durable). 집행 영역은 새 상수 없이 fill 게이트가 이미 쓰던
`max_fill_risk_drift` 천장에서 유도한다.

**구현 중 발견**: 같은 파일에 **두 번째 inside-band 펜스**(`_fill_time_gate_reason`)가 있었다.
pre-claim 만 고치면 intent 가 claim 된 뒤 fill 펜스에서 죽는데 그 경로는 보류가 아니라 **소비**다 —
반쪽 수정이 "재시도 가능한 보류"를 "비가역 포기"로 바꿔 이전보다 나빠진다(replay 3테스트가 실증).

## 적대검수가 잡은 것 (S1 — 내 설계 결함)
근단을 stop 에 둔 것이 틀렸다. `(stop, band.low)` = 밴드 위로 수용됐다가 **그 밴드 아래로 되돌아온**
구간이 통째로 허용된다 — 반증된 논지다. 실측: mid 95.05 → 95.16 체결, realized `entry_cost_r`
**0.597 vs 상한 0.33**. 06 은 못 잡는다(전부 `entry_band.reference` 로 값을 매기고 호가를 안 봄).
→ 영역을 **밴드의 상위집합**으로 재정의. 동반 S2 둘도 닫음:
얇은 경계에서 천장이 밴드 안으로 함몰(→ `max(band.high, stop+span)`), pre-claim 이 mid 를·fill 이
fill 을 보는 반스프레드 함정(→ 천장 비교를 테이커 실지불가로).

**가장 아픈 지적**: 이 수정 전체가 초록인 채로 되돌려질 수 있었다(watcher 배선을 `False` 로 바꿔도
전 스위트 통과 — 모든 watcher 테스트가 test-owned 스텁을 씀). 프로덕션 평가기를 실제로 태우는
테스트 신설, 뮤테이션 red 확인.

# 우선순위 4 — 익절 종결 경로 (`dd8fba85` · `65be2233` · `aa2801b7`)

## 원인 재확정 — 인계문서 전제는 과했다
"익절 종결 경로 부재 → 원장 손실 편향" 중 **앞 절반만 사실**이고 결론은 틀렸다. 대기 TP 가 없는
것은 S6 설계이고, **대기 보호 스톱 자체가 익절 종결 경로**다 — 트레일이 진입가를 넘는 것을 막는
클램프가 없다(`stops.py:27-34` no-retreat 는 현재 스톱만 비교 · `payoff.py:672-688` floor 는 mark
상대 · `manage_execution.py:4832-4843` 은 fill 상대 side 체크를 *"profit-lock 은 유효한 보호 이동"*
이라며 의도적으로 끈다). 문서화된 실측도 post-S1 코호트 +2.89R·승률 65%.
학습 상태 의존도 없다 — 익절 경로 어디도 calibration/graduation 을 읽지 않는다.

## 실재한 결함 2개
**(a) 트레일 동결.** ZENO 가드(2026-07-20)가 첫 partial 에 durable 러너 floor 를 박은 뒤로, 지속
발화 사실(REGIME_TRANSITION 은 current≠birth 인 동안 매 틱)은 두 번째 틱부터 아무것도 못 줄이면서
(`exhausted → HOLD`) **여전히 election 을 이긴다.** 기하는 당선 액션에만 계산되므로 P4 트레일이
스톱 후보를 영영 못 내고 SL 이 잔여 수명 내내 얼어붙는다. ZENO 주석은 "러너를 보호 스톱에 남긴다"고
결론지었으나 **election 을 놓지 않는다는 것**을 계산에 넣지 않았다. `barrier_facts.py:242` 가 같은
클래스를 "the c527 class" 라 명명하고 `PROFIT_BARRIER_REJECTION` **한 곳만** 고쳐뒀다.

클래스 전수(정책표 기계 추출): base=PARTIAL_EXIT 이면서 self-latch 없는 지속 사실 =
REGIME_TRANSITION(P3) · ADVERSE_LIQUIDITY_SHIFT(P2, 라이브 102회) · EVENT_WINDOW_APPROACHING(생산자
부재, 선제 포함). SIGNAL_DECAY 는 cap 을 우회하므로 no-op 이 될 수 없어 제외.

⚠️ **생산자 self-latch(조사 권고)는 기각했다.** 그러면 사실이 fact set 에서 사라지는데, 두 사실 모두
ADD 차단 집합 구성원이라 **레짐 전환·적대 유동성 국면에서 피라미드 ADD 를 푼다**(실패① 끝물 불타기).
이익 보호 수정이 리스크 증가 부작용을 내는 형태. → **election 층에만** seam
(`resolve_manage_action(partial_budget_exhausted=...)`). 사실은 남고 선택에서만 빠진다.

신호도 한 번 틀렸다: 처음 쓴 `partial_episode_consumed`(에피소드 개시)는 "예산 소진"과 다르다 —
첫 partial 이 승인량보다 적게 체결되면 재발화가 정당하다. 기존 테스트가 목표 0.033 인데 0.0528 에서
멈춘 것을 잡았고, `_cap_partial_reduce` 와 같은 산술의 신호로 교체.

**(b) 관측 비대칭.** 보호 스톱은 확정봉 low/high 로 **연속** 판정되는데(`shadow.py:295`),
`max_favorable_r` 의 재료인 peak 은 ~45초 mark **점표본**뿐이었다. 두 축을 다른 경로로 재면 모든
트레일이 늦는다 — 스캔 사이의 유리한 이탈은 존재한 적 없는 일이 된다. → 같은 확정봉의 유리한
극값을 peak 에 접는다(트레일이 쓰는 `_closed_candles` 그대로 · 룩어헤드 아님).

그 수정에서 **내가 낸 2차 결함도 스스로 잡아 고쳤다**: 창을 manage suffix 전체(140봉 ≈ 7시간)로
두면 **포지션이 없던 시간의 가격**이 MFE 로 크레딧된다 → `first_fill_at` 이후 **열린** 봉만 접도록
한정(체결에 걸친 봉은 통째로 버림 = fail-closed).

## 남은 위험 (조치 완료 아님이 아니라, 판정이 필요한 것)
- 4번 슬라이스의 적대검수가 **진행 중**(3렌즈+refuter). 결과 반영 후 종결.
- `test_download_writes_verified_bytes_and_reuses_them_on_a_second_run` 이 전체 스위트에서 **1회**
  실패 후 격리·재실행 4회 통과. 출력을 못 남겨 재현 불가이고 `.part` 경로·digest 정렬 모두 결정론임을
  확인했다. 원인 미확정으로 남긴다(추정으로 고치지 않는다). replay 데이터셋은 이 기기에 0건이라
  섀도우 센서스 경로 밖이다.
