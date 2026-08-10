---
type: session-result
date: 2026-08-10
scope: 섀도우 준비 캠페인 2일차 — wip 완결·머지(1) + Hurst 보정·창·밴드(2)
status: 우선순위 1·2 착지 · 3·4 미착수 · 5 보류(4 선행)
---

# 2026-08-10 (2) — B_breakout 머지와 Hurst 축 복구

## 0. 다음 세션이 여기서 이어받는다

```
main : 66561560 · pytest tests/auto_trade -> 5,608 / 0 failures / 1 skipped / exit 0
우선순위 1 (wip 완결·머지)   ✅
우선순위 2 (Hurst AL+창+밴드) ✅
우선순위 3 (트리거↔체결 밴드) ⬜ 미착수 — §4 에 진단 근거만 확보
우선순위 4 (익절 종결 경로)   ⬜ 미착수 — §5 에 전제 재검증 결과
우선순위 5 (봇 기동·센서스)   🔒 4 선행 후 대표님 승인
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

```
pytest tests/auto_trade   ->  5,608 tests / 0 failures / 0 errors / 1 skipped / exit 0
```
뮤테이션 검증 3건(F1 재현 프로브·F2 reclaim 연언·F5 SHORT kind 필터) 전부 대상 테스트 빨강 확인 후
복원, `git status` 클린 대조 완료.

## 4. 우선순위 3 준비 — 트리거↔체결 밴드 (미착수, 진단 근거만)

`build_single_leg_candidate` 는 진입 밴드를 앵커 레벨의 밴드 그대로 쓴다(`PriceBand(entry.lo,
entry.hi, entry.mid)`, single_leg.py:70). 그런데 집행 게이트는 `entry_band.low <= book_mid <=
entry_band.high` 를 요구한다(`app/entry_execution.py:746`). B_breakout 의 트리거 확정 조건은
"close_accepts_beyond_broken_level" = 종가가 `level.hi` **위**이므로, **확정되는 순간 마크는 밴드
밖**이고 다음 틱마다 `BAND_DRIFTED` 로 보류된다. 구조적 상호배타가 맞다.

**남은 일** = 19무기 각각에 대해 (트리거 확정 술어) ∩ (마크 ∈ 진입밴드) = ∅ 인지 판정해 11무기를
확정하고, 밴드 정의와 트리거 정의 중 어느 쪽을 옮길지 결정. 이건 04 도면 계약 변경이라
`build_single_leg_candidate` 소비자 전수(§3-O①)가 딸린다.

## 5. 우선순위 4 준비 — 익절 종결 경로 (전제 재검증 결과)

인계문서의 "`exit_policy` 항상 non-None → 보호 TP 영구 미무장 → 원장 손실 편향" 중 **앞 절반은
사실이고 뒤 절반은 아직 미검증**이다.

- 사실: `entry_execution.py:2172` 가 `exit_policy is None` 일 때만 TP 주문을 낸다. 전 무기가
  `thesis_kind`+`runner_fraction` 을 선언하므로 거래소에 대기하는 익절 주문은 없다. 이것은 결함이
  아니라 S6 설계("TP 제거 — 청산은 신호가 죽어서지 좌표 도달이 아니다")다.
- 미검증: "그래서 원장이 손실 편향된다". 익절 경로는 존재한다 — `SIGNAL_DECAY` ·
  `PROFIT_BARRIER_REJECTION` 이 P3_PROFIT_PROTECT/PARTIAL_EXIT 로 배선돼 있고 러너는 트레일 SL 이
  받는다. 다만 **FULL_EXIT 로 가는 상황 6종(LIQUIDATION_IMMINENT·STRUCTURAL_INVALIDATION·
  KILL_EXIT·THESIS_DISQUALIFIER·SCENARIO_EXPIRED·TIME_BUDGET) 중 익절 종결은 하나도 없다.**
  즉 승자의 종결은 트레일 SL 아니면 시간 만료뿐이다.

**남은 일** = "승자가 실제로 이익 상태로 종결될 수 있는가"를 코드가 아니라 **실측**으로 확정.
`manage/stops.py` 트레일이 SL 을 이익 구간으로 실제로 래칫하는지, 그 래칫이 어떤 조건에서 발화하는지
추적해야 한다. 판정 전에 센서스를 돌리면 원장을 못 쓰게 될 위험이 남는다.

## 6. 시크릿 (대표님 지적 사항 확인 결과)

`docs/PASSWORD.txt`(44B) · `docs/project_secrets.tgz.enc`(20KB) 실측:
- **git 이력 전체에 한 번도 없음** (`git log --all -- <경로>` 0건) · 현재 untracked ·
  `.gitignore:7,8` 등재됨 → **저장소 누수 없음.** 디스크에만 존재.
- 삭제는 비가역이라 대표님 명시 지시 없이 수행하지 않았다.
