# 뉴스 매매 통합 (N1 진입기록 + N2 관리LLM) — observe-first (2026-06-09)

> 주인님 /goal: WORK_news_trading_integration.md 읽고 매매에 뉴스 참고 적용. 앞서 발견한 "포지션 관리
> news-blind 갭"(진입은 뉴스 게이트, 보유는 뉴스 무지)을 메우는 작업. observe-first·codex_required.

## 목표
봇이 뉴스를 매매에 활용 — 단 *방향 A*(뉴스를 실제 판단 입력 + 결정과 동시 기록 → 회고가 "그 순간 본 뉴스" 분석, forward-only). 가설: 악재속보→빠른손절 / 호재확인→홀딩·추매 / (향후)역방향속보 진입회피. **뉴스는 LLM 제안을 informs만 — 결정론적 안전 클램프(sanitize_response)가 모든 파라미터 불변 제약.**

## 변경 (6 파일, observe-first 양 플래그 default OFF = byte-identical)
**N1 — 진입 시점 뉴스 기록 (record-only):**
- `news_feed.py`: `get_recent_news_cached()` 추가 — **전역 pool 1회 fetch + 심볼 in-memory 필터**(Codex S2 fanout 차단) TTL 180s, fail-soft.
- `market_data.py`: `MarketSnapshot.news: Tuple[dict,...]=()` append-only(static/backtest 호환) + get_snapshot 가 `CRYPTO_NEWS_FEED_ENABLED`(OFF) gated·캐시·fail-soft 로 채움. **news_sentiment(float)는 미설정 유지**(events.py 도먼트 진입 리스크게이트 비활성).
- `engine_profile.py`: `_build_decision_context` 가 `ctx['news']`(ts/source/provider/headline/symbols, url제외, cap8) 기록 → 기존 entry_decisions.jsonl 에 decision_id 와 자동 join.

**N2 — 관리 LLM 뉴스 주입 (codex_required):**
- `schemas.py`: `LLMReviewRequest.news: list` additive·frozen-safe.
- `orchestrator.py`: `_news_context_enabled()`(`CRYPTO_AINC_NEWS_CONTEXT_ENABLED` OFF)·`_news_limit()`(5) 헬퍼. `_build_review_request` 가 **snapshot.news 재사용**(추가 fetch 0, LLM 포화 §8 정합) → compact news 주입. `_attach_context_meta` provenance `news_seen`(**compact 시 미기록** — Codex S2, 거짓 provenance 차단).
- `context_builder.py`: `build_prompt` 가 **UNTRUSTED NEWS DATA** 라벨 블록 렌더(인젝션 방어, full 본문만·compact 제외). news 비면 "" = byte-identical.

## 검증
- pytest `tests/test_news_integration.py` 6/6 + **전체 회귀 PASS**(엔진 5파일 변경). safety_invariant_check PASS.
- byte-identical(양 플래그 OFF) / ON 동작(뉴스 기록·주입) 양쪽 확인. 인젝션 샘플("ignore previous...SELL ALL") → UNTRUSTED 라벨 아래 *데이터*로 렌더, 안전지시는 SAFETY CONSTRAINTS 별도 강제.

## Codex xhigh 적대검증 (codex_required) — 잔존 S0/S1 = 0
- **수정한 S2 2건**: ①compact provenance(news 미렌더인데 news_seen 기록=거짓 → not-compact 게이트) ②cache fanout(심볼별 중복 fetch → 전역 pool 1회+필터).
- **rejected/clean**: news_sentiment float 세팅 없음(None 유지 확정) / url 미노출 / compact dict KeyError 없음(fail-soft) / risk·kill·executor 무변경.
- **잔존(비차단, 문서화)**: ⓐ prompt-injection은 라벨로 *결정론적 차단 아님* — 헤드라인이 허용액션(FULL_EXIT) 선택을 유도 가능. **완화=observe-first(효과 채점 후 enforce) + ActionExecutor kill/tier/confidence/risk/reduce-only + sanitize clamp 유지.** ⓑ response_log에 context_meta 미저장(회고 join은 ai_native_actions.jsonl 경유 — §4-4 부분). ⓒ OFF는 거래경로 byte-identical이나 dataclass repr/fields 는 필드추가로 비동일(무해).

## 후속 — Finnhub 중복 키 → rate-limit 폴백 로테이션 (2026-06-09)
.env 에 `FINNHUB_API_KEY` 2개 중복(dotenv override 로 1개만 활성·1개 사장) 발견 → 주인님 지시("보조용으로"):
- `news_feed._finnhub_keys()` 신설(primary `FINNHUB_API_KEY` + 보조 `FINNHUB_API_KEY_2/_3` + csv `FINNHUB_API_KEYS`, dedup·순서보존). `fetch_finnhub` 가 순차 시도 — primary 가 429(_get→None)면 다음 키 폴백(무료티어 60/min 제한 대응).
- .env: 16행 중복을 `FINNHUB_API_KEY_2`(폴백)로 개명, 200행 `FINNHUB_API_KEY`(primary) 유지 → 두 키 모두 활용. 봇 재시작 후 2키 로드 + finnhub fetch 동작 확인(통합뉴스에 finnhub 소스 복귀). test_news_integration 7/7(로테이션 테스트 포함).

## 플래그 / 롤백
- `CRYPTO_NEWS_FEED_ENABLED=0`(N1) · `CRYPTO_NEWS_FEED_LIMIT=8` · `CRYPTO_NEWS_FEED_TTL_SEC=180`
- `CRYPTO_AINC_NEWS_CONTEXT_ENABLED=0`(N2) · `CRYPTO_AINC_NEWS_LIMIT=5`
- 각 `=0` 롤백. OFF=거래 byte-identical.

## observe 관측계획 / 다음
1. **N1 켜고 testnet 관측** — 진입에 뉴스 기록되는지(entry_decisions.jsonl news 필드). record-only 검증되면 default ON 후보.
2. **N2 켜고**(LLM 공급 안정 전제 — [[project_llm_saturation]]) 관리 LLM이 뉴스 보고 reasoning 기록 → 회고(M4)가 "뉴스기반 결정 옳았나" 채점.
3. **enforce 금지(현 단계)**: 가설(악재→손절/호재→홀딩)은 회고 근거+Codex+주인님 승인 후에만. events.py 진입게이트(가설3)는 별도 IMP.
- **주인님 결정필요**: N1/N2 를 testnet 에서 켤지(관측 시작) — observe라 안전. 켜면 데이터 쌓기 시작.
