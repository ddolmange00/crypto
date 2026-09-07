---
type: result
status: active
updated: 2026-09-08
tags: [crypto, v2-rebuild, s01, replay, learn, daily-review]
---
# S01 성과·분모·종결 집계 교정 — 구현 증거

## 결과

- replay driver의 종결 정의를 `청산 체결 존재`에서 `청산 체결 존재 AND 창 끝 잔량 없음`으로 교정했다.
- driver/report 모두 ENTRY, ADD, 청산 체결, 부분청산 후 열린 포지션, 완전 종결 포지션을 별도 축으로 낸다.
- 일일 리포트는 03 의견 발화, 04 시나리오 물질화, 고유 시나리오, 06 평가 행, 고유 인텐트, 재판정을 분리한다.
- 일 단위 성과 분모는 KST 달력일이며, 원장 최초 종결 이후 창 안의 무거래일을 0일 성과로 포함한다. 저장·정렬 시각은 기존 UTC 그대로다.
- MAE 결측과 음수 capture ratio는 저장값을 바꾸지 않고 보존하며 유효 n·결측 n·정책 digest 코호트를 함께 표시한다.

## 원인과 계약 대조

- `replay/driver.py`는 REDUCE/PROTECT가 하나라도 있으면 그 position_id를 종결로 셌지만, `replay/report.py`는 창 끝 open position id를 제외했다. OPEN→30% REDUCE 반례가 driver `(1,1,1)`, 기대 `(1,0,1)`로 재현됐다.
- `scan_dispositions.candidate`는 04 물질화 성공이고 03 발화는 `opinion_fired`다. fired row는 압축되지 않으며 `first_opinion_id`/`first_scenario_id`가 이미 존재한다.
- `risk_decisions`는 `intent_id`/`decision_id`/`scenario_id`를 이미 저장한다. 동일 `intent_id`의 두 번째 이후 행을 재판정으로 센다.
- `exit_reviews.payload_json.cell_strategy_id`가 전략 귀속 SSOT다. 신규 SQL 컬럼은 필요하지 않았다.

## capture ratio 원인 분류

- 생산식: `realized_net_r / peak_favorable_r`, 분자·분모 모두 EntryR, 결과는 무차원 ratio다.
- 정책: `peak_favorable_r <= 0` 또는 입력 결측/비유한이면 `None`; 음수는 clamp하지 않는다.
- 계측 도입일: 2026-07-26. 저장된 `review_code_digest`가 코드 정책 코호트다.
- read-only 운영 원장 대조: 38행 중 MAE 필드 부재 33, MAE 유효 5; capture 유효 34, 결측 4, 음수 24, `< -1` 16. 최솟값은 `-1.2631150865500311R / 0.007794835463229874R = -162.04512494310507`이었다.
- 분류: 수익권을 아주 작게 거친 뒤 더 큰 손실로 종결되어 작은 양의 MFE 분모가 손실을 확대해 보이는 정상 산술이다. 0 대체·부호 오류·단위 불일치는 확인되지 않았다. 값은 보존하고 유효 n과 함께 해석한다.
- 운영 SQLite는 URI `mode=ro` + `PRAGMA query_only=ON`으로만 읽었고, probe 전후 크기·mtime이 동일했다.

## 검증

요청 1차 묶음:

```text
....................                                                     [100%]
```

learn/replay 전체:

```text
.......                                                                  [100%]
```

추가 소비자 검증:

```text
..                                                                       [100%]
```

정적 확인: 변경 Python 10파일 `compile()` 성공, `git diff --check` 성공.

## 경계와 잔여

- 운영 데이터·설정·`.env`·봇 프로세스·kill/risk/execute 코드는 변경하지 않았다.
- 과거 exit-review payload, 시각, digest는 변경하지 않았다.
- 작성자 외 Claude 검수와 lead 커밋은 남아 있어 PLAN의 S01은 아직 미체크다.

## lead 검증·검수 (Claude Fable, 2026-09-08)

- 회귀(lead 실행, `-o addopts=""`): `tests/auto_trade/learn tests/auto_trade/replay tests/test_daily_self_review.py tests/test_crypto_desk.py` → **`715 passed in 100.12s`**.
- 스코프 확인: `git diff --stat -- data config risk/ execute/ infra/kill.py` = 0 파일. `desk_data.py` 는 소비자 재배선(add_fills)으로 diff 에 포함 — 계약 대상 목록엔 없었으나 §3-O 소비자 전수 재배선에 해당.
- 작성자 외 검수(opus code-reviewer, REFUTE): S0 0 · **S2 2건 accepted → lead 반영**: ①`desk_data.py:4369` `add_fills or 0` 이 batch_version ≤7 행에서 추가 체결 0 을 지어냄(silent_fallback) → 키 부재면 `None` + `entries_include_adds` 플래그 ②HANDOFF_CODEX.md·11_replay/Goal.md 의 소비 기준(7/5)을 8/6 으로 갱신. **S3 4건 기록(미반영, 후속)**: 완전청산 판정 epsilon 이 `daily_self_review.py:322`(상대 1e-9)·`effect_store.py:9365`·`report.py:110`(절대 1e-12) 로 3 방언 · 압축 기권 run 의 KST 자정 걸침 이중 집계(`daily_self_review.py:1052`, 03/04 축은 무영향) · `decision_funnel` JSON 만 생산되고 텍스트 렌더 없음(S16 Desk 로) · `mae_r_median` 중복 키. 안전 훅의 `desk_data.py:3025/4697` 은 기존 현물 공개 GET(diff 밖). 새 테스트는 pre-change 코드에서 실패함을 리뷰어가 코드 대조로 확인(driver `(1,1,1)` vs 기대 `(1,0,1)`).
