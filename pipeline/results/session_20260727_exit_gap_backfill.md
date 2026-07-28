# session_20260727_exit_gap_backfill — 관측공백 갭체결 근본수정 (구현·검수·커밋 / 배포는 재기동 승인 대기)

- 일시: 2026-07-27 저녁~밤 (KST) · 봇 OFF 유지(대표님 지시 — 커밋까지만, 재기동 금지)
- 지시: "관측공백 갭체결 재발방지 수정 — exit 레인이 공백 후 재생 시 klines 소급으로 실제 첫 관통 봉 체결. 구현·검수·커밋까지, 배포는 재기동 승인 시"

## [원인] (실측 확정)

- 사고(2026-07-27 오후): ~2h 관측공백 후 핫스팟 재개 순간 exit 레인이 보호스톱 3건(BTC/XRP/DOGE)을 **전부 같은 봉(08:18 UTC close)의 gap-through open**(스톱 대비 −0.20~−0.32%)에 체결. klines 소급 실측 = 실제 첫 관통 봉(06:33/07:09/07:33 UTC)의 open은 스톱 위 → 실거래소면 스톱가 체결. (원장은 별도 세션이 실거래소 등가로 정정 완료 — `.bak_gap_fix_20260727` ×3 DB. λ 관례: 정정가는 스톱가 기준이며 신규 체결 모델은 stop+λ+fee.)
- 근본원인: `app/exit_execution.py`의 봉 공급이 스냅샷의 **유계 M3 kline 창**뿐 → 공백이 창보다 길면 실관통 봉이 평가에서 영영 누락, 창의 첫 봉이 이미 스톱 아래서 열려 `_trigger_fill_price`의 open_through 분기로 그 open에 체결. **봉 단위 체결 모델은 옳았고, 봉 공급이 구멍**이었다.

## [수정 내용]

1. **포지션별 평가 워터마크 durable** (`infra/effect_store.py`): `protective_eval_watermarks(position_id PK, timeframe, evaluated_through)` — "어느 닫힌 봉 close까지 무발화 평가 완료"의 유일한 durable 증거. 단조 advance(no-op는 write-lock 없이 읽기 선판정 — 07-25 lock-churn 클래스 회피), 전량청산 트랜잭션에서 행 삭제(고아 0).
2. **klines 범위 fetch** (`observe/sources/binance_rest.py::klines_range`): 공개 GET `/fapi/v1/klines` startTime/endTime, 페이지 실패=전체 raise(부분 반환 금지), [start,end) 창 필터(포함-봉 드랍).
3. **exit 레인 소급 평가** (`app/exit_execution.py`): resume=max(워터마크, 최초 leg activation) → 창 그리드 역산으로 구멍 산출 → **tick당 1청크(≤1000봉=M3 50h, GET 1회) 소급**해 창보다 먼저 시간순 평가. 부분 청크는 창을 보류하고 워터마크만 전진(다음 tick 이어받음 — 임의 길이 공백도 유한 tick에 수렴, 4s tick 예산에 페이지 폭주 없음). 구멍 미증명(실패/불연속/백오프)=**defer, 창 평가 금지**(이 레인의 갭 체결 경로 구조적 제거). 실패=60s 백오프, 429/418=venue Retry-After 존중. `deferred` 계수기 신설+`ticks.py` 로그 표면 배선(생산자-소비자 쌍).
4. **형제 CANCEL 클램프** (`execute/shadow.py::_execution_event`): 비-FILLED 이벤트 observed_at을 그 다리의 last_observed_at 하한으로 클램프 — 재무장(now 스탬프)된 형제가 과거 봉 CANCEL로 `observed_at cannot regress`에 걸려 청산 배치가 영구 실패하던 경로(quant S1) 제거. FILLED는 봉 close 유지(백데이트가 목적, activation 게이트가 역행을 구조 배제). funding catch-up의 close 시각은 FILLED 이벤트 기준으로 고정.
5. **bootstrap 주입**: capture와 같은 REST 소스의 `_RestProtectiveBackfill` 어댑터, 필수 인자(조용한 폴백 금지).
- 경계(의도): 진입·관리 레인은 소급하지 않음 — 실거래소 등가(오프라인 중 거래소에 실존하는 것은 resting 보호 브래킷뿐). 배포 첫 부팅의 기존 포지션 전생애 재평가는 **의도된 소급 정산**(시딩하면 현 오프라인 구간에서 사고 재현 — 현재 열린 SOL이 수혜 대상).

## [영향 범위]

exit 레인(보호 체결)·shadow 이벤트 스탬프·effect_store 신규 테이블(부가 DDL만, 기존 행 rewrite 0)·ticks 로그. 진입/관리/kill/risk 로직 불변. env 토글 0(구조 상수 2개: 청크 1000=venue 1페이지, 백오프 60s=근거 주석).

## [검증 결과]

- `PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **EXIT=0, 5021 tests collected(실측)** (신규: 갭 8종·청크/백오프/배선계약 3종·klines_range 7종·형제클램프 1종). 오늘 사고 재현 픽스처 = "실관통 봉·스톱가 체결, 재개 봉 open 아님" assert 통과.
- 검수: **2렌즈(opus) 적대 REFUTE 완료 — S0=0 합의.** quant S1 2건(형제 CANCEL 역행·무한 defer/GET 연소) + safety S1(4s tick 내 무경계 I/O·전생애 소급 무시딩) 전건 실코드 확증 후 같은 슬라이스에서 봉합(위 3·4). safety S2(429 무시·defer 무계측·no-op write-lock·생산 fetch 경로 테스트 0) 전건 봉합.
- **모델-독립 검수(grok) 완료(07-28 네트워크 복귀 후)**: verdict = "핵심 갭 백필 설계는 07-27 사고 클래스를 구조적으로 제거, S0=0". 단 **S1 1건 적발·채택** — 형제 CANCEL 클램프가 projection 역행은 풀었으나 `record_execution_batch`의 'share one market fact' 완결성 불변식(effect_store 구 :4774-4776)에 여전히 영구 거절(스태거 재무장 시). e2e로 RED 실측 재현 후 **불변식을 'FILLED가 market fact, 형제는 ≥'로 최소 완화 + 배치 관통 e2e 신설**(`6025cd3f`, 5022 tests EXIT=0). grok S2 4건 = 전부 기지 잔여와 일치(아래 2), funding 스킵은 S0 no-lookahead 게이트의 의도된 honest under-count(docstring 명시). 반증 실패 6각도(워터마크 스킵·off-by-one·실거래 신설·kill 우회·lookahead·네트워크 표면) 확인.

## [남은 위험 요소 / 이월]

1. ✅ **배포 게이트 2건 해소(07-28)**: ① grok 모델-독립 검수 완료(S1 1건 봉합 `6025cd3f` — 위 검증 결과) ② **venue endTime 의미론 라이브 프로브 통과** — 실서버 실측(공개 GET 3건): startTime/endTime = **openTime 필터·경계 inclusive** 확정(정렬창 10봉 정확 반환·비정렬 start는 다음 봉부터·endTime==openTime 봉 포함). `klines_range`의 `end_ms−1` 가정과 정확히 일치 — 프로덕션 전량-defer 위험 없음. **재기동은 대표님 승인만 남음.**
2. S2 잔여(문서 lock, 비차단): ⓐ 재무장 경합 — 08 재무장이 gap 증거를 다리 교체로 소실시키는 등가 드리프트(사이클 순서 exit→manage가 완화, manage측 gap 가드는 백로그) ⓑ 백데이트 fill의 `available_at` 부재 — B7-b 선결 ②와 동일 축(학습 PIT 컷 미래 과제, 현 소비자 무배선=잠복) ⓒ lease fence 신선도 절반은 과거-봉 이벤트에 수정 전부터 불활성(owner+token이 실질 가드) ⓓ venue 결측 봉(거래소 점검 등)=영구 defer+60s 백오프 — 운영자 로그 표면화됨, 수동 해소(kill-manual) 경로 유효.
3. deepseek ollama ctx 4096 → 대형 diff 검수 불가 — ollama 설정 상향 후보(별도).

## 다음

봇 재기동은 **대표님 승인 후에만**: `./ctl bot restart` 전에 위 배포 게이트 2건 수행. 재기동 직후 첫 exit tick이 SOL(오늘 01:00 UTC activation)의 오프라인 구간을 소급 평가한다 — 스톱 관통이 있었다면 실관통 봉·스톱가로 정산되는 것이 정상(오늘 수동 정정의 자동화가 곧 이 수정).
