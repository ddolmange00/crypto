# 미장 지수·이벤트 축 — V2 발굴 + API 실사 + V3 설계안

- 일시: 2026-07-21
- 성격: **조사 + 설계 문서** (read-only 조사, 코드 변경 0)
- 배경: `CLAUDE.md:76` 프로젝트 목적 = *"미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매"*. V3에 이 두 축이 부재(실측: endpoint allowlist=바이낸스 2개, 트리 전체 `fred|newsapi|nasdaq|vix|macro_regime` grep 0건).
- 검증 상태: V2 코드는 `git show 5dbc104^:<경로>`로 **직접 정독**. API는 **실호출 probe**로 확인(키 값 미노출).

---

## 0. 결론 요약 (먼저)

1. **V2의 macro 축은 부분적으로 유령이었다.** FRED 호출이 **존재하지 않는 호스트**(`api.fred.stlouisfed.org` = NXDOMAIN)를 쓰고 있었고, 실패는 `try/except → None`으로 삼켜졌다. `yield_pressure`는 **영구히 `NEUTRAL`**이었다. V2 이식 시 이 코드를 그대로 옮겼으면 같은 유령을 물려받았다.
2. **이벤트 축의 하드 차단은 이미 대표님이 한 번 폐기하셨다** (2026-07-15). V2 최종 상태는 `_HARD_BLOCK_KINDS = frozenset()` → `should_block_entry()`가 **항상 `(False, None)`**. 전부 사이즈 배수(발표창 ×0.5 / 사후 변동성창 ×1.3)로 전환됐다. → **재도입 시 하드 차단으로 되돌리면 대표님 판정을 역행**한다. VOL_SHOCK 교훈과 동일 방향.
3. **뉴스 축은 현재 키로 실시간 불가.** NewsAPI 무료 티어가 **~24시간 지연** 기사만 반환한다(실측: 최신 5건 age 24.1~24.3h). 재난 게이트(해킹·거래중지)에 24시간 지연은 무의미하다.
4. **지수 데이터는 Finnhub ETF 프록시가 정답.** Finnhub 무료는 지수(`^GSPC`)를 차단하지만(`"Market data subscription required for CFD indices"`) **ETF(SPY/QQQ/UUP/TLT/VIXY)는 실시간으로 나온다**(실측 quote_age=0.0h). 공식 키 기반이라 yfinance(비공식 스크레이핑)보다 안정적이다.
5. **설계의 진짜 난점은 "미장은 주말·야간에 닫는다"**이다. V3의 `StrategyFieldRequirement`는 **fail-closed 신선도 검사**라, 미장 필드를 순진하게 선언하면 **주말·야간마다 해당 전략이 전멸**한다 — VOL_SHOCK 사고의 정확한 재현이 된다. §3.2가 이 문제의 해법이다.

---

## 1. V2 발굴 결과

### 1.1 미국 지수 관계성

**데이터 취득** (`trade/observe/scanner/us_market_client.py`)

| 항목 | 값 |
|---|---|
| 출처 | **yfinance (Yahoo Finance)** — 무키, 비공식 |
| 티커 | `^NDX` `^GSPC` `^VIX` `DX-Y.NYB` `^TNX` |
| 캐시 | 300초 |
| 세션 판정 | `zoneinfo(America/New_York)` 기반 pre_market/regular/after_hours/closed, DST 자동. tzdata 부재 시 EST 겨울 UTC 폴백 |
| 특이사항 | yfinance 자체 ERROR 로그 스팸 → 라이브러리 로거를 CRITICAL로 억제 (`us_market_client.py:26`) |

**가공** (`trade/observe/macro_bias.py:199 compute_macro_bias`)

산출 스키마: `risk_regime`(ON/OFF/NEUTRAL) · `dxy_pressure` · `yield_pressure` · `vix_level` · `spx_change_pct` · `dxy_change_pct` · `options_skew_btc`.

분류 임계 (`macro_bias.py:52-64`, `_classify_risk_regime:151`):

```
VIX >= 25.0            → OFF (즉시 반환)
SPX <= -1.0%           → OFF (즉시 반환)
SPX >= +0.5% AND VIX <= 16.0  → ON
  └ 단 DXY >= +0.4% 면 NEUTRAL 로 강등 (달러 강세 = 크립토 역풍)
그 외                   → NEUTRAL
+ Deribit 25δ skew > 15 이고 ON 이면 → NEUTRAL 강등 (IMP-054)
```

**⚠️ 상관계수·베타·리드랙은 없었다.** "미국 지수 관계성"이라는 목적서 문구에 비해 실제 구현은 **단일 시점 임계 분류기**였다. 롤링 상관·베타·리드랙 추정은 코드에 존재하지 않는다(grep 확인 범위: `trade/observe/**`).

**SSOT 계층** (`trade/observe/macro_regime_provider.py`)

IMP-362에서 도입. 두 소비자가 각자 `compute_macro_bias()`를 호출해 **같은 스캔 안에서 서로 다른 regime을 볼 수 있던 버그**(preset=보수 + threshold=느슨 같은 안전 약화 조합)를 단일 캐시 스냅샷으로 수렴시켰다. `RLock` + monotonic TTL 300초.

설계상 잘된 점 2개 — **V3에 반드시 승계할 것**:
- `risk_regime`(대문자)·`threshold_regime`(소문자) **둘 다 제공** → call site가 casing을 재유도하지 않음(드리프트 차단).
- **`degraded` 결과는 캐시하지 않는다**(`:229`). 캐시하면 데이터 복구 후에도 최대 TTL 동안 neutral에 고정된다.

**소비자와 강도**

| 소비자 | 입력 | 판정 | **강도** | 근거 |
|---|---|---|---|---|
| `scanner/market_data.py:30` → `MarketSnapshot.regime` → `threshold_resolver` | `threshold_regime` | 18셀(tier×style×regime) 임계 테이블 선택 | **소프트 다이얼** (RSI밴드·vol_mult·atr_sl_mult·grade_min 등 ~11개 수치) — 단 `adx_block`(bool)·`max_open_per_tier`(2→1)는 regime이 **하드 게이트를 켠다** | `config/profiles/tier_thresholds.yaml` (현존, purge 생존) |
| `strategy/regime_preset_selector.py` | `risk_regime` | OFF → `CRYPTO_REGIME_OFF_PRESET`(기본 CORE)로 엔진 세트 축소 | **게이트 (전략 on/off)** — 단 **OFF 분기 하나뿐**, ON/NEUTRAL 미구분 | `regime_preset_selector.py:73-79` |
| `analysis/session_risk_schedule.py:300` | `risk_regime` | 시간대 permission 사다리 ±1단 (RVOL primary, regime modulator) | **소프트, floor 고정** — 동적 레이어는 **BLOCK을 절대 만들지 못함** | `session_risk_schedule.py:300-301` |
| `analysis/market_macro_context.py` | macro_bias 출력 | 컨텍스트 번들 | **표시 전용** (외부 소비자 ~0) | — |

**방향(롱/숏) veto: macro는 하지 않았다.** 폐기된 방향 veto(`confluence.py:300-305`)는 **crypto 1d EMA/ADX 기반 `bull`/`bear`** 라벨이 입력이었지 macro의 `ON/OFF/NEUTRAL`이 아니다. 2026-06-15에 3개 veto 지점(confluence·regime_side_gate·thesis D3) 전부 폐기됐고, `CLAUDE.md:262`에 `[삭제됨] CRYPTO_REGIME_DIRECTION_SOFT — regime 방향정책 폐기(방향=setup 주도)`로 남아 있다.
→ **즉 "미국 지수로 방향을 정한다"는 목적서 문구는 V2에서도 구현된 적이 없다.** (`daily_bias`의 US지수 ±30 가산항이 verdict를 통해 grade tier를 움직인 것이 가장 근접한 사례이나, 이것도 방향 veto가 아니라 임계 이동이다.)

**🔴 치명적 결함 — FRED 침묵 사망 (본 조사 신규 발견)**

```
trade/observe/macro_bias.py:48
  _FRED_BASE = "https://api.fred.stlouisfed.org/series/observations"
trade/observe/scanner/event_calendar_client.py:30
  _FRED_BASE = "https://api.fred.stlouisfed.org/series"
```

실측:
```
$ nslookup api.fred.stlouisfed.org
  ** server can't find api.fred.stlouisfed.org: NXDOMAIN
$ curl https://api.stlouisfed.org/fred/series/observations?series_id=DGS10&...
  HTTP:200  {"observations":[{"date":"2026-07-16","value":"4.57"}, ...]}
```

**올바른 호스트는 `api.stlouisfed.org/fred/...`이다.** V2가 쓴 호스트는 DNS에 존재하지 않는다. `_fetch_observations`는 `URLError`를 잡아 `None`을 반환하므로(`macro_bias.py:129-130`) **한 번도 경보 없이 영구 실패**했다. 결과:
- `yield_5d_change_pct` = 항상 `None` → `yield_pressure` = 항상 `"NEUTRAL"`
- 이벤트 캘린더의 FRED "surprise" 경로도 동일하게 사망

**이것이 이번 작업의 1번 교훈이다.** fail-soft가 fail-silent가 되면 기능이 있는 척하며 죽어 있다. V3 설계는 §3.3의 `DEAD` 상태로 이걸 구조적으로 막는다.

### 1.2 이벤트 기반

**일정 출처** (`trade/observe/event_calendar.py`, `scanner/event_calendar_client.py`)

| 이벤트 | 출처 | 비고 |
|---|---|---|
| FOMC | **하드코딩** `_ALL_FOMC` (2025 8건 + 2026 8건) | 2026 일정은 주석에 *"approximate, update when official schedule releases"* |
| CPI | **하드코딩** `_ALL_CPI` (2025·2026 각 12건) | BLS 스케줄, 08:30 ET |
| NFP | **하드코딩** `_ALL_NFP` (2025·2026 각 12건) | BLS 스케줄, 08:30 ET |
| 실적 (MSTR/COIN/MARA/RIOT) | **Finnhub** `/calendar/earnings` | MSTR = BTC 프록시("moves >5% on earnings 80%+ of the time") |
| 발표 surprise | FRED | **사망**(§1.1) |

DST 처리: FOMC는 `18/19 UTC`, BLS는 `12:30/13:30 UTC`를 `_is_us_dst(seed)`로 분기 — 이건 제대로 돼 있다.

**⚠️ 하드코딩 날짜는 2026-12에 소진된다.** 오늘(2026-07-21) 기준 잔여 런웨이 ≈ 5개월. 2027-01부터 **경보 없이 이벤트 미감지**로 넘어간다(백서에도 S2로 기록됨). V3 재구축 시 **소진 감지 가드가 필수**다.

**창(window) 정의 및 강도 — V2 최종 상태 (2026-07-15 대표님 판정 반영)**

```python
# event_calendar.py:76-79
_HARD_BLOCK_KINDS = frozenset()          # ← 비어 있음
_SIZE_REDUCE_KINDS = frozenset({"fomc","cpi","nfp","core_cpi","core_pce","ppi"})

# event_calendar.py:362 should_block_entry()
if not _HARD_BLOCK_KINDS:
    return False, None                   # ← 항상 차단 없음
```

| 창 | 범위 | 행동 | 강도 |
|---|---|---|---|
| 발표창 | `D-3h ~ D+1h` | `CRYPTO_ECON_RELEASE_SIZE_MULT` **×0.5** | **소프트 (사이즈 축소, 진입 허용)** |
| 사후 변동성창 | `D+1h ~ D+7h` (post 1h + window 6h) | `CRYPTO_EVENT_SIZE_MULT` **×1.3** | **소프트 (사이즈 확대)** |
| 하드 차단 | — | **폐기됨** | — |

우선순위: 발표창 축소가 먼저 평가되고, 걸리면 즉시 반환 → 사후 확대창과 겹칠 수 없다(`entry_size_multiplier:395`).

**포지션 축소 경로** (`trade/risk/event_position_reducer.py`)

| env | 기본값 |
|---|---|
| `CRYPTO_EVENT_REDUCE_ENABLED` | 1 |
| `CRYPTO_EVENT_REDUCE_MINUTES_BEFORE` | 30 |
| `CRYPTO_EVENT_REDUCE_PCT` | 0.5 (50%) |
| `CRYPTO_EVENT_REDUCE_MIN_IMPACT` | 4 |

= impact≥4 이벤트 **발표 30분 전에 보유 포지션 50%를 `reduce_only`로 축소**. 진입 차단이 아니라 **기존 포지션 리스크 감소**다. 결정층(`risk/`)과 실행층(`execute/event_reduce_executor.py`)이 분리돼 있고, `test_p7_event_reduce_inversion_contract.py`는 **risk→execution 방향 import가 0인지**를 AST로 검사하는 계약 테스트다(역방향 결합 차단).

**알려진 문제**
- **S2 (백로그 이월, 미해결):** `event_reduce_executor.py:62-68` — `risk_engine=None`이면 브로커를 직접 호출해 **ALL_BLOCK(kill) 우회** 가능. reduce_only + 프로덕션 주입 경로가 있어 S0은 아니라고 판정됨.
- IMP-099-B `_is_event_window` 실구현 미착수 → 4-regime 이벤트 감지 미연결.
- `trade/infra/ws/event_dispatcher.py`는 **시장 이벤트와 무관**하다 — Binance WS(aggTrade/depth/forceOrder) 내부 pub/sub이며 dormant였다. 이름만 헷갈리므로 V3 설계에서 혼동 금지.

### 1.3 뉴스

**출처·신선도** (`trade/observe/scanner/news_feed.py`): Finnhub + RSS(cointelegraph/decrypt/coindesk) + cryptocurrency.cv. 캐시 TTL 180초. **전역 pool 1회 fetch 후 심볼별 인메모리 필터**(초기엔 심볼별 재fetch로 fanout 폭주 → Codex S2로 봉합).

**스코어링** (`trade/risk/news_sentiment_gate.py:94 classify_headline`) — **키워드 정규식 사전. LLM 아님.**

```
hack 80 · delist/bankruptcy 75 · halt/outage 70   → disaster (진입 차단)
regulation 60 · macro 55 · approval 50            → 비-disaster (게이트 미등록)
```

**소비자와 강도 — 메모리 기록의 정정**

프로젝트 메모리에 *"뉴스는 진입게이트 아님"*으로 기록돼 있으나, 실코드 docstring(`news_sentiment_gate.py:1-22`)이 더 정확한 그림을 준다:

> **재난-안전 전용**(뉴스 소비모델 재설계 2026-06-15, 대표님 승인). 거래소 해킹·상장폐지·거래중지 같은 *예측불가 점프변동성* 이벤트 발생 시 ±N분 신규진입을 잠시 막는다(방향무관 안전레인, kill_switch 동급). **진입 시점 뉴스의 *방향* 예측력은 ≈0(priced-in/lag)**이라 일반/긍정/규제/매크로 뉴스로 진입을 막지 않는다.

→ 정확한 표현은 **"방향성 게이트가 아니다. 재난 안전 게이트로는 하드하게 작동했다."**

| 소비 지점 | 강도 | 숫자 |
|---|---|---|
| 재난 진입 차단 (`should_block_entry`) | **하드, 방향무관, fail-CLOSED** | 카테고리별 창: hack/delist **240분**, halt **120분**, 미매칭 30분 |
| ADD(불타기) veto | **하드, 비대칭** | `news_adverse=True` → block. **악재면 차단만, 호재 요구는 없음** |
| 관리 LLM 컨텍스트 | **소프트 (informs only)** | `UNTRUSTED NEWS DATA` 라벨 + `sanitize_response` 전 파라미터 클램프 |
| `daily_bias` 기여 | **소프트, 캡** | **±10** (`_NEWS_TREND_CAP`) — 명시 사유 *"뉴스가 단독으로 verdict 못 흔들게"*. 비교: US지수 ±30, VIX ≥30 −20 |
| force-refresh | **observe(기록만)** 기본 | `impact ≥ 70` 트리거 |
| 뉴스 기반 청산 | **없음** | 25단계 관리 우선순위 체인에 뉴스 청산 단계 부재. *"news-exit 레버 = 지금 data-viable 아님"*으로 명시 기각 |

`enable` 토글은 [도리#6]에 따라 **제거**되어 게이트가 상시 활성이었다(`:18` — *"enable 토글 없음 — 게이트 항상 활성"*).

**알려진 문제**
- **방향 판정 불가**: `NewsEvent`에 sentiment 필드가 없다. 해킹과 ETF 승인이 **같은 impact 축**을 쓴다("긍정도 변동성↑" 설계).
- `news_classifier.py`(231줄, 방향·관련도·소스티어 분류 코어)는 **프로덕션 소비자 0 = dead code**. 제대로 된 분류기를 만들어놓고 배선하지 않았다.
- dedup TTL 버그: 180초(=fetch 캐시 TTL)를 재발화 TTL로 오용 → **동일 헤드라인 57회/3h 재발화**. 6시간으로 수정.
- 오분류 FP 실적발: `"Yuga Rescues...Exploit"`이 hack/80으로 발화 → negative-filter 추가. **단 공유 `classify_headline`은 미변경 — 필터는 force-refresh 경로에만 적용, 진입 게이트는 보수 차단 유지.**
- 뉴스 point-in-time 백테 가드 부재(publish-time vs ingest-time 정합 미구현).

### 1.4 왜 V3에 이식되지 않았는가

V3 코드가 스스로 답을 남겨두었다 — 추측이 아니다:

```python
# observe/conditions.py:194-203
# Six overlays kept as contract skeletons only (never activated) with a coverage reason.
# Inventing thresholds/feeds for these would be a guess (0-A) or a duplicate.
_UNIMPLEMENTED_OVERLAYS = {
    MarketOverlay.EVENT_WINDOW: "no_feed(o6_macro_calendar_unbuilt)",
    ...
}
```

즉 **의도적 보류**다. `MarketOverlay.EVENT_WINDOW` enum·`Situation.EVENT_WINDOW_APPROACHING`·`manage/priority.py:104-108`의 정책 배선은 **이미 존재**하고, 생산자(피드)만 없다. O6 슬라이스(`01_flow_V3/01_observe/plan.md:339` "Slice O6 - MarketContext", `:346` "macro calendar/event window")가 미착수 상태로 남아 있다.

→ **소켓은 이미 파여 있다. 플러그를 만들면 된다.**

---

## 2. API 실사 결과 (실호출 probe, 키 값 미노출)

### 2.1 키 존재 확인

```
FRED_API_KEY:       PRESENT len=32
FINNHUB_API_KEY:    PRESENT len=40
FINNHUB_API_KEY_2:  PRESENT len=40
NEWS_API_KEY:       PRESENT len=32
CRYPTOPANIC_TOKEN:  ABSENT
```

### 2.2 실호출 결과

| API | 엔드포인트 | 결과 | 판정 |
|---|---|---|---|
| **FRED** | `api.fred.stlouisfed.org/...` (V2가 쓴 호스트) | **NXDOMAIN — 호스트 부재** | ❌ V2 코드 그대로면 사망 |
| **FRED** | `api.stlouisfed.org/fred/series/observations` (올바른 호스트) | **HTTP 200**, DGS10 최신 `2026-07-16: 4.57` | ✅ 키 유효 |
| **FRED** | 동, `VIXCLS` | HTTP 200, 최신 `2026-07-17: 18.77` | ✅ 단 **일간·지연** |
| **Finnhub** | `/quote?symbol=AAPL` | HTTP 200 `{c,d,dp,h,l,o,pc,t}` | ✅ 키 유효 |
| **Finnhub** | `/quote?symbol=^GSPC` | `{"error":"Market data subscription required for CFD indices."}` | ❌ **지수 차단** |
| **Finnhub** | `/calendar/earnings?symbol=MSTR` | HTTP 200 — **MSTR 2026-07-30 Q2 실적 확인** | ✅ |
| **Finnhub** | `/calendar/economic` | **HTTP 403** `"You don't have access to this resource."` | ❌ **경제 캘린더 유료** |
| **NewsAPI** | `/v2/everything?q=bitcoin` | HTTP 200, total 22,590 | ⚠️ **아래 참조** |
| **Stooq** (키 불필요 대안) | `/q/d/l/?s=^spx` | **JS proof-of-work 안티봇** | ❌ 프로그램 접근 불가 |
| **yfinance 1.2.0** (설치됨) | `^GSPC ^VIX DX-Y.NYB ^TNX` | ✅ 전부 성공 (SPX 7457.35, VIX 18.66, DXY 100.93, 10Y 4.60) | ⚠️ 비공식 |

### 2.3 NewsAPI 신선도 — 결정적 제약

```
age=  24.1h  Crypto Briefing   | Iran intensifies missile attacks on US bases...
age=  24.1h  Crypto Briefing   | Prediction markets capture 27% of World Cup...
age=  24.2h  XDA Developers    | This open-source extension lets you rewrite...
age=  24.3h  Crypto Briefing   | FIFA World Cup final spotlights crypto's...
```

`sortBy=publishedAt`으로 **가장 최신**을 요청했는데 최신이 24.1시간 전이다. NewsAPI 무료(Developer) 플랜의 **24시간 지연 정책**이 실측으로 확인됐다.

**⇒ 뉴스 축은 현재 키로 실시간 재난 게이트를 구성할 수 없다.** 거래소 해킹을 24시간 뒤에 아는 게이트는 가치가 0이다(오히려 이미 가격에 반영된 뒤 진입만 막아 손해). §5 미결정 사항 D 참조.

### 2.4 지수 데이터 — Finnhub ETF 프록시가 최선

Finnhub 무료는 지수를 막지만 **ETF는 주식으로 취급되어 실시간으로 나온다**:

```
SPY   S&P500 ETF         c=  743.06  dp= -0.03%  quote_age=0.0h
QQQ   Nasdaq100 ETF      c=  698.03  dp= +0.39%  quote_age=0.0h
UUP   Dollar idx ETF     c=   28.40  dp= +0.25%  quote_age=0.0h
TLT   20y Treasury ETF   c=   83.96  dp= -0.66%  quote_age=0.0h
VIXY  VIX futures ETF    c=   21.20  dp= -2.08%  quote_age=0.0h
GLD   Gold               c=  367.80  dp= -0.17%  quote_age=0.0h
```

**yfinance 대비 우위 (권장 이유):**
1. **공식 키 기반 API** — yfinance는 Yahoo 비공식 스크레이핑이라 예고 없이 깨진다(V2가 로거를 CRITICAL로 억제해야 했던 것 자체가 불안정성의 증거).
2. **`t` (quote timestamp) 제공** → V3 PIT 계약의 `event_time`을 **정직하게** 채울 수 있다. 이게 §3.3 설계의 핵심 입력이다.
3. **`pc` (previous close) 제공** → % 변화가 명확히 정의된다.
4. 키 2개 보유 → 레이트리밋 여유(무료 60 calls/min).

**한계:** ETF는 지수의 완전 대체가 아니다 — 배당·추적오차·프리마켓 거래시간 차이가 있다. **레벨이 아니라 방향·변화율·레짐 판정에만 쓰면 실무상 무해**하다. VIXY는 VIX 현물이 아니라 **VIX 선물 ETF**라 콘탱고 드래그가 있어 **레벨 임계(예: VIX≥25)에 그대로 쓰면 안 된다** — 백분위/변화율로만 쓸 것.

**무료 티어 정리**

| API | 한도 | 지연 | 과거 범위 | 실시간 매매 적합성 |
|---|---|---|---|---|
| FRED | 실질 무제한(관례 120 req/min) | **일간 시리즈, 1~3일 발행 지연** | 수십 년 | ❌ 실시간 부적합 / ✅ 느린 매크로(금리 추세)·백테 기준선 |
| Finnhub (quote) | 60 calls/min | **실시간(age 0.0h)** | — | ✅ 적합 |
| Finnhub (earnings cal) | 60 calls/min | 일 단위 | — | ✅ 적합 |
| Finnhub (economic cal) | **403 유료** | — | — | ❌ 사용 불가 |
| NewsAPI | 100 req/day | **24시간 지연** | 1개월 | ❌ 부적합 |
| yfinance | 비공식·불안정 | 준실시간 | 수십 년 | ⚠️ 백업만 |

---

## 3. V3 설계안

> **원칙:** V2 코드를 옮기는 게 아니라 **V2가 무엇을 왜 했는지**를 V3 계약 위에 다시 짓는다. V2의 검증된 판정(하드 차단 폐기·degraded 미캐시·casing 이중 제공)은 승계하고, 결함(FRED 침묵 사망·상관계수 부재·주말 미고려)은 원천 제거한다.

### 3.1 관측 계층 배선 — 심볼-무관 전역 컨텍스트

**판정: `SymbolSnapshot`에 넣지 않는다. O6 `MarketContext`를 만든다.**

근거:
1. **이미 설계된 계약이다.** `01_flow_V3/01_observe/plan.md:372` — `ObservationFrame = MarketContext + SymbolSnapshot[]`. 현재 `grep MarketContext|ObservationFrame` = **0건**(미구축). 신설이 아니라 **계획된 슬라이스 이행**이다.
2. **전역 사실을 N개 스냅샷에 복제하면 불일치가 난다.** 이건 V2가 실제로 겪은 버그다(IMP-361: 두 경로가 같은 스캔에서 다른 regime을 봄 → `macro_regime_provider` SSOT로 봉합). 같은 실수를 반복하지 않는다.
3. 6심볼 × 매 스캔마다 동일 매크로 필드를 복제하면 저장·저널 비용도 6배가 된다.

```
ObservationFrame
├── MarketContext          ← 신규 (심볼-무관, 프레임당 1개)
│   ├── us_market: UsMarketContext      (SPY/QQQ/UUP/TLT/VIXY quote + 세션 상태)
│   ├── macro_calendar: EventContext    (다가오는 이벤트 + 창 판정)
│   └── resolved_at / freshness         (§3.3)
└── SymbolSnapshot[]       ← 기존 (심볼별, 무변경)
```

**`SymbolSnapshot`은 손대지 않는다.** 이게 착탈 구조 보존의 핵심이다(§3.4).

### 3.2 ⭐ 핵심 난점 — 미장 캐이던스와 V3 fail-closed 신선도의 충돌

**문제의 정확한 형태**

V3의 전략 요구사항 검사는 fail-closed다:

```python
# strategy/requirements.py:56-66
reason = _age_reason("required_field_event", requirement.name,
    (context.evaluated_at - observed.meta.event_time).total_seconds(),
    requirement.max_event_age_seconds)
if reason: reasons.append(reason)     # → 전략 실격
```

미장은 **주 5일 × 6.5시간**만 열린다. 24/7 코인 대비:
- 금요일 16:00 ET 마감 → 월요일 09:30 ET 개장 = **65.5시간 공백**
- 평일 야간도 매일 **17.5시간 공백**
- 미장 개장 비율 ≈ 주당 32.5h / 168h = **19.3%**

**순진하게 `max_event_age_seconds=600`으로 SPY를 선언하면, 그 전략은 시간의 80.7%를 실격 상태로 보낸다.** 이게 정확히 VOL_SHOCK 사고의 재현이다 — 상대적/조건부 통계를 이진 차단기로 바꾸면 항상 켜져 있는 차단기가 된다.

**해법: 세 시계를 분리하고, "장 마감"을 실패가 아닌 정상 상태로 승격**

V3 `FieldMeta`는 이미 필요한 재료를 갖고 있다:
- `received_time` — **우리가 가져온 시각** (주말에도 방금)
- `event_time` — **원 시세의 시각** (주말엔 65시간 전)
- `received_monotonic`, `source`, `quality`

여기에 **세션 정규화 계층**을 더한다:

```
UsSessionState  = REGULAR | PRE_MARKET | AFTER_HOURS | CLOSED_WEEKEND | CLOSED_HOLIDAY
MacroFreshness  = FRESH | SESSION_CLOSED | DEGRADED | DEAD
```

**판정 규칙 (생산자가 미장 캘린더로 계산):**

| 조건 | `MacroFreshness` | 의미 |
|---|---|---|
| 미장 개장 중 + `event_time` 나이 ≤ 예산 | `FRESH` | 정상 |
| 미장 마감 중 + `event_time` ≈ **직전 정규 마감 시각** | `SESSION_CLOSED` | **정상.** 마지막 종가를 들고 있음 |
| 미장 개장 중인데 `event_time`이 예산 초과 | `DEGRADED` | 피드 지연 — 이상 |
| `event_time`이 **직전 마감보다도 오래됨** / fetch 연속 실패 | `DEAD` | **피드 사망 — 경보** |

**`DEAD` 상태가 FRED 침묵 사망의 구조적 해독제다.** V2는 실패를 `None`으로 삼켰다. V3는 "장이 닫혀서 안 오는 것"과 "고장나서 안 오는 것"을 **미장 캘린더로 구분**하므로, 호스트 오타 같은 사고가 첫 개장 시간에 `DEAD`로 드러난다.

**전략은 wall-clock 나이가 아니라 `MacroFreshness`로 게이트한다.** `SESSION_CLOSED`는 실격 사유가 아니다.

**Lookahead 처리**

- **런타임:** `event_time ≤ captured_at`이 항상 참(미장 시세는 과거)이므로 R6 불변식(`observe/models.py:286-294`)을 자연히 만족한다.
- **진짜 위험은 학습·리플레이**다. 저널에 `resolved_at`만 남기고 `event_time`을 안 남기면, 리플레이가 **일요일 결정에 월요일 시세**를 쓸 수 있다. → `MarketContext`는 `learn/point_in_time.py` 가용시계에 **필드별 `event_time`과 함께** 기록한다. 이건 S0(lookahead) 영역이므로 §4 Stage 1의 검증 항목에 포함한다.
- **이벤트 캘린더는 예외적으로 미래를 안다** (FOMC 일정은 공개 정보). 이건 lookahead가 아니다 — 단 **"일정"만 미래이고 "결과"는 절대 아니다**. 발표 수치(surprise)는 발표 시각 이후에만 가용해야 한다. 이 경계를 타입으로 분리한다(`ScheduledEvent.scheduled_at` vs `EventOutcome.released_at`).

**주말·공휴일 캘린더**: NYSE 휴장일은 하드코딩이 불가피하나 FOMC와 달리 **규칙 기반 유도가 가능**하다(고정일 + Good Friday 등). 소진 가드는 §3.5와 동일하게 적용한다.

### 3.3 소비 지점과 강도

> **설계 규칙 (VOL_SHOCK + 2026-07-15 판정에서 도출):**
> **상대 통계·조건부 상태를 이진 차단기로 만들지 않는다.** 매크로·이벤트는 **연속 배수(사이징)**로 들어가고, 하드 차단은 도메인 안전선(kill switch·실거래 차단)에만 허용한다.

| # | 소비 지점 | 입력 | **강도** | 근거 |
|---|---|---|---|---|
| C1 | `risk/sizing.py` — 이벤트 발표창 사이즈 배수 | `EventContext.window` | **소프트 ×0.5** (V2 최종값 승계) | 2026-07-15 대표님 판정 = 하드 차단 폐기·축소 전환. **재litigate 금지** |
| C2 | `risk/sizing.py` — 사후 변동성창 배수 | `EventContext.window` | **소프트 ×1.3** | 동상 |
| C3 | `risk/sizing.py` — macro risk 기울기 | `UsMarketContext.risk_score` (연속) | **소프트, 연속 배수** — 계단 임계 아님 | VOL_SHOCK 교훈: 이산 라벨은 whipsaw + 이진화 유혹 |
| C4 | `manage/` — 이벤트 임박 시 포지션 축소 | `Situation.EVENT_WINDOW_APPROACHING` | **소프트** — 이미 배선됨(`priority.py:104-108`: `P3_PROFIT_PROTECT`/`PARTIAL_EXIT`, conviction 시 `TIGHTEN_STOP`) | **생산자만 만들면 됨.** V2의 "일괄 50% 축소"보다 이미 정교함 |
| C5 | `observe/conditions.py` — `MarketOverlay.EVENT_WINDOW` | `EventContext` | **Stage 1 = 기록 전용** | 소켓 존재(`conditions.py:201`) |
| C6 | 방향 판정 | — | **넣지 않음 (기본값)** | §5 결정사항 A |
| C7 | 뉴스 재난 게이트 | — | **보류** — NewsAPI 24h 지연으로 불가 | §5 결정사항 D |

**C3 상세 — 이산 라벨을 쓰지 않는 이유**

V2는 `ON/OFF/NEUTRAL` 3라벨 + 하드 임계(VIX≥25, SPX≤−1%)였고, **경계 진동으로 인접 스캔마다 preset과 threshold cell이 교란되는 whipsaw**가 실제 문제로 기록됐다(히스테리시스 env가 추가됐으나 기본 0=OFF로 미적용). 라벨을 emit하면 소비자가 소프트 가중치를 만들 수 없다.

→ V3는 **연속 `risk_score ∈ [-1, +1]`**을 emit하고, 소비자가 필요하면 자기 임계를 갖는다. 라벨(`ON/OFF/NEUTRAL`)은 **표시·로깅용 파생값**으로만 제공한다(V2의 casing 이중 제공 아이디어를 계승하되, 권위는 연속값에 둔다).

`risk_score` 구성은 **Stage 1의 관측 데이터로 확정**한다 — 지금 가중치를 하드코딩하는 것은 0-A 위반이다. 초기값은 연구 합의 prior + 실측 shrinkage(§7-8②)로 잡되, **Stage 1에서는 원 재료(각 ETF의 dp, 백분위)만 기록**하고 합성식은 Stage 2 진입 시 데이터로 정한다.

### 3.4 전략 플러그인 정합 — 착탈 구조 보존

**요구:** 미장·이벤트를 쓰는 전략과 안 쓰는 전략이 공존해야 하고, weapon 폴더 착탈이 깨지면 안 된다.

**설계:**

1. **`SymbolSnapshot`·`StrategySpec.field_requirements` 무변경** → 기존 전략 **전부 영향 0**. 이게 착탈 보존의 근거다.
2. **새 선언 채널**을 `StrategySpec`에 추가:

```
StrategySpec
├── field_requirements: Tuple[StrategyFieldRequirement, ...]   # 기존, 무변경
└── macro_requirements: Tuple[MacroRequirement, ...] = ()      # 신규, 기본 빈 튜플
```

```
MacroRequirement
├── name: str                          # "us.spy.change_pct" 등
├── accept_session_closed: bool        # ⭐ 핵심 스위치
└── max_stale_sessions: float          # 세션 단위 나이 (wall-clock 아님)
```

**기본값 `()`이므로 선언하지 않은 전략은 검사 자체를 통과하지 않는다 — 아예 평가되지 않는다.** 현행 weapon 폴더 어느 것도 수정할 필요가 없다.

3. **`accept_session_closed`의 의미가 전략 철학을 표현한다:**
   - `True` — "금요일 종가 기준 매크로 배경을 주말에도 쓰겠다" (느린 매크로 추세형)
   - `False` — "미장이 열려 있을 때만 발화하겠다" (미장 연동 스캘프형). 이 전략은 **의도적으로** 시간의 ~19%만 산다. 사고가 아니라 설계다.

4. **실격 사유 어휘 분리**: `macro_session_closed`(정상 미발화)와 `macro_feed_dead`(이상)를 **다른 사유 문자열**로 남긴다. 같은 문자열이면 §1.1 FRED 사고처럼 고장이 정상에 묻힌다.

5. `WeaponManifest`는 무변경 — `spec` 안에 `macro_requirements`가 실리므로 매니페스트 구조는 그대로다.

### 3.5 인프라 경계

**엔드포인트 계약 분리 (중요)**

현재 `infra/endpoints.py` docstring: *"Only public unauthenticated market-data GET/WS endpoints exist here"* — **credential-free가 명시 계약**이다. 매크로 피드는 API 키를 쓴다.

→ **`infra/endpoints.py`에 섞지 않는다.** 별도 `infra/macro_endpoints.py`를 만들고 다음을 계약으로 못박는다:
- 거래소 호스트 금지(바이낸스 호스트 리터럴 불가)
- 주문·계정·서명 capability 0 (GET only)
- 키는 **시세 조회 전용 3자 API 키**이며 거래소 크레덴셜이 아님을 문서·테스트로 명시

`scripts/diagnostics/safety_invariant_check.py`는 `FORBIDDEN_EXECUTION_HOSTS`(바이낸스 주문 경로)와 `CRYPTO_*` orphan env 린트를 검사한다. 매크로 호스트(stlouisfed/finnhub)는 여기 걸리지 않으나, **매크로 트리에 대해서도 "주문 host 0 · 서명 0"을 검사하도록 타깃을 확장**할 것을 권한다(신규 외부 IO 표면이 생기므로).

**FRED 호스트 회귀 방지**: `api.stlouisfed.org/fred/...`를 상수로 두고, **DNS/HTTP 성공을 검증하는 테스트 또는 기동 시 self-check**를 넣는다. §1.1 사고는 "URL 오타 + fail-soft"의 조합이었고, 둘 중 하나만 막아도 안 났다.

**이벤트 날짜 소진 가드 (필수)**: 하드코딩 일정의 **최종 날짜 − 오늘 < 60일**이면 경보(텔레그램/로그 ERROR)를 발생시킨다. 2026-12 소진이 확정돼 있으므로 이건 선택이 아니다.

---

## 4. 단계적 도입안

> 각 단계는 **다음 단계로 갈 근거가 되는 데이터**를 명시한다. "느낌상 잘 되면 켠다"는 금지.

### Stage 1 — 관측·기록 전용 (매매 영향 0)

**범위**
- `infra/macro_endpoints.py` + Finnhub ETF quote / FRED / Finnhub earnings transport (주입식, 기존 `market_data.py` 패턴 재사용)
- `observe/us_session.py` — 미장 세션 캘린더 + `UsSessionState` / `MacroFreshness` 판정
- `observe/market_context.py` — `MarketContext` 조립 + `ObservationFrame`
- 이벤트 캘린더(FOMC/CPI/NFP 하드코딩 + 소진 가드, Finnhub earnings)
- `learn/` 저널에 `MarketContext`를 **필드별 `event_time`과 함께** 기록
- 대시보드 패널(관측 표시, 봇 판독 인용만 — `feedback_dashboard_mirror_of_bot` 준수)

**매매 경로 배선: 0.** `MarketOverlay.EVENT_WINDOW`도 아직 켜지 않는다(overlay는 detector disqualifier로 흘러 이진화되므로).

**Stage 2 진입 근거 (전부 충족해야 함)**
1. **주말 1회 이상 통과** — 금요일 마감→월요일 개장 구간에서 `SESSION_CLOSED`가 정상 유지되고 `DEGRADED`/`DEAD` 오탐 0.
2. **미장 공휴일 1회 통과** — 공휴일이 `CLOSED_HOLIDAY`로 잡히고 `DEAD`로 오분류되지 않음.
3. **피드 사망 감지 실증** — 키를 일시 무효화하거나 호스트를 오타내는 **fault injection**에서 `DEAD`가 실제로 발화(§1.1 재발 방지의 직접 검증).
4. **이벤트 창 정확도** — FOMC(2026-07-29) 또는 CPI(2026-08-12) 최소 1회에서 창 진입·이탈 시각이 실제 발표 시각과 ±5분 내 일치.
5. **`risk_score` 재료 분포 확보** — 최소 20 미장 세션분의 ETF dp/백분위 시계열이 저널에 축적(합성식을 데이터로 정하기 위한 최소 표본).
6. **PIT 무결** — 리플레이에서 `MarketContext`가 결정 시각 이후 `event_time`을 절대 노출하지 않음(S0 lookahead 검사).

### Stage 2 — 조건부 소비 (사이징만)

**범위**
- C1/C2 이벤트 사이즈 배수 (×0.5 / ×1.3 — V2 최종값을 prior로 시작)
- C4 `EVENT_WINDOW_APPROACHING` 생산자 배선 (관리층 정책은 이미 존재)
- C3 macro `risk_score` → 사이징 기울기. **Stage 1 데이터로 합성식 확정 후**에만.
- `NUMERIC_TUNING_KEYS`에 `macro.*` 다이얼 등록(env 토글 아님 — typed config)

**진입 차단은 여전히 0.** 방향 판정 개입 0.

**Stage 3 진입 근거**
1. `learn/attribution.py`로 **매크로 상태별 net-R 분해**가 가능할 만큼 표본 축적 — 이벤트 창 진입 표본 최소 30건 이상(그 미만이면 배수 조정 근거로 쓰지 않는다).
2. 이벤트 창 배수가 실제로 net-R을 개선했는지 **attribution으로 판정**(악화 시 배수를 1.0으로 되돌리고 Stage 3 보류).
3. `risk_score`와 forward net-R 간 IC가 표본 대비 유의미한지 base-rate 기준으로 판정(`thinking-bayesian`).

### Stage 3 — 미장 연동 전략 신설

**범위**
- `weapons/<신규 id>/` — `macro_requirements`를 선언하는 첫 전략 폴더
- 후보 아키타입(설계 시 재조사 대상): 미장 개장 갭 연동 / VIX 급등 후 되돌림 / FOMC 사후 변동성 포착(C2 창을 능동 활용)

**여기서 처음으로 "미국 지수 관계성"이 방향 생성에 참여한다** — 단 **전략 내부의 의견(`StrategyOpinion`)으로서**이지, 파이프라인 전역 veto로서가 아니다. 이게 `0-ARCH`(전략=의견 생산자, 주문은 단일 경로) 정합이다.

---

## 5. 대표님 결정 필요 항목

> 전략 철학·비용이 걸린 결정이라 제가 임의로 정하지 않았습니다.

**A. 미국 지수를 방향 판정에 넣을 것인가?**
- 제 권고: **기본은 "아니오"** — Stage 3의 전략 내부 의견으로만. 근거: ①V2에서도 macro가 방향을 정한 적은 없다 ②방향 hard-veto는 2026-06-15에 3곳 전부 폐기됐고, 폐기 사유가 *"~100% 숏 제조"* 실측이었다 ③방향=setup 주도가 현행 도리(`CLAUDE.md:262`).
- 대표님이 "지수 방향 = 코인 방향"을 **명시 전략으로** 원하시면 Stage 3 전략으로 구현하되, 파이프라인 전역이 아니라 그 weapon 폴더 안에 가둡니다.

**B. 이벤트 창에서 매매를 멈출 것인가, 줄일 것인가?**
- V2 최종 판정(2026-07-15 대표님)은 **"멈추지 말고 줄여라"**(하드 차단 폐기 → ×0.5). 제 설계는 이걸 승계했습니다.
- **이 판정을 유지하시는지 확인만 필요**합니다. 뒤집으신다면 하드 차단은 §3.3 설계 규칙의 예외로 명시 기록하겠습니다.

**C. 미장 연동 전략이 "미장 개장 시간에만" 동작해도 되는가?**
- `accept_session_closed=False`면 그 전략은 **시간의 ~19%만** 산다. 24/7 코인 봇에서 이게 수용 가능한 설계인지 판단이 필요합니다.
- 제 권고: **수용**. 미장 연동이라는 전제상 자연스럽고, 착탈 구조라 다른 전략은 영향받지 않습니다.

**D. 뉴스 축을 어떻게 할 것인가?** (실측: NewsAPI 무료 = 24시간 지연)
1. **보류** — 지수·이벤트 축만 구축 (제 권고: **이것**. 지연된 뉴스는 가치가 0이고, 무료 재료로 지수·이벤트는 충분히 됨)
2. 유료 전환 — NewsAPI 유료 또는 CryptoPanic 등 실시간 소스 도입 (비용 발생 → 대표님 승인 사항)
3. 무키 RSS만으로 재구축 — V2가 쓰던 cointelegraph/decrypt/coindesk RSS는 무료·실시간. 단 V2의 키워드 사전은 **방향 판정 불가**(해킹=ETF승인 동일 축)라는 근본 한계가 있었음

**E. 지수 소스 — Finnhub ETF 프록시 vs yfinance?**
- 제 권고: **Finnhub ETF 프록시를 주 소스, yfinance를 백업**. 근거 §2.4(공식 API·`t` 타임스탬프 제공·안정성).
- 다만 ETF는 지수의 근사이고 **VIXY는 VIX 선물이라 레벨 임계에 쓸 수 없다**(백분위/변화율만). 이 근사를 수용하실지 확인이 필요합니다. 정확한 지수 레벨이 필요하면 유료 구독 사안입니다.

**F. 2027년 이후 이벤트 일정 갱신 주체**
- FOMC/CPI/NFP 하드코딩이 **2026-12에 소진**됩니다(잔여 ~5개월). Finnhub 경제 캘린더는 403(유료).
- 제 권고: 소진 가드(§3.5)를 넣고 **연 1회 수동 갱신**. 자동화는 무료 소스가 없어 비용 사안입니다.

---

## 6. 남은 위험 요소

| # | 위험 | 등급 | 처리 |
|---|---|---|---|
| 1 | 미장 필드를 `StrategyFieldRequirement`로 순진하게 선언 → 주말·야간 전략 전멸 | **S1** | §3.2 세션 정규화 설계로 원천 차단. 구현 시 이 계약을 어기는 PR은 반려 |
| 2 | 매크로 라벨을 이진 차단기로 소비 (VOL_SHOCK 재현) | **S1** | §3.3 연속 배수 규칙. Stage 1에서 overlay조차 켜지 않음 |
| 3 | 하드코딩 이벤트 일정 2026-12 소진 → 침묵 미감지 | **S2** | §3.5 소진 가드 (60일 전 경보) — 구현 필수 항목 |
| 4 | 외부 API 침묵 사망 (FRED 사고 재발) | **S1** | §3.2 `DEAD` 상태 + Stage 1 진입근거 3번(fault injection 실증) |
| 5 | `MarketContext` PIT 미기록 → 리플레이 lookahead | **S0 후보** | Stage 1 진입근거 6번. learning-loop 영역이므로 `/deep-review learning-loop` 대상 |
| 6 | ETF 프록시 추적오차 (특히 VIXY 콘탱고) | **S2** | 레벨 임계 금지, 백분위·변화율만. 결정사항 E |
| 7 | 신규 외부 IO 표면 3개 추가 → 장애·레이트리밋 노출 확대 | **S2** | 전부 fail-soft + `DEAD` 관측. 매매 경로는 Stage 2까지 매크로 부재 시 배수 1.0(=무영향)으로 동작 |
| 8 | `event_reduce_executor` kill 우회 (V2 S2 미해결) | **S2** | V3 재구축 시 **이식 금지** — 축소는 `08→07` 리스크-감소 보호경로로만(구조확정 2) |

---

## 7. 검증 결과 (본 조사)

- V2 소스 정독: `git show 5dbc104^:` 로 16개 파일 추출·정독 (macro_bias 301줄 / macro_regime_provider 247줄 / event_calendar 451줄 / event_calendar_client 466줄 / news_sentiment_gate 339줄 등)
- API 실호출: FRED(2 호스트 대조) · Finnhub(quote·earnings·economic 3종 + ETF 6종) · NewsAPI · Stooq · yfinance — **키 값 미노출 확인**
- V3 계약 실독: `observe/health.py` `observe/quality.py` `observe/models.py` `observe/conditions.py` `strategy/requirements.py` `strategy/spec.py` `strategy/manifest.py` `infra/endpoints.py` `infra/config.py` `scripts/diagnostics/safety_invariant_check.py`
- **코드 변경 0** — 본 문서만 신규 생성
- 라이브 봇·대시보드 **미접촉** (재시작 0)

**미확인으로 남긴 것 (추측하지 않음):**
- V2 `engine_presets.py`의 preset별 엔진 멤버십 (regime OFF 시 실제로 어떤 엔진이 꺼졌는지) — 설계 판단에 불필요해 추적 중단
- `CRYPTO_NEWS_GATE_ENABLED` 토글 제거 커밋 시점 (docstring이 [도리#6] 근거를 명시하므로 추가 확인 불요)
- ETF 프록시와 원지수 간 실제 추적오차 크기 — Stage 1 관측 데이터로 측정할 항목
