---
date: 2026-08-09
agents: [lead, ui_path_researcher, direction_research, qa]
topic: observation_ai_panel_and_direction_evidence
---

# Session — 관찰탭 AI 복원 + 방향 증거 계약

## 결과

- 사라진 AI 카드는 backend/Ollama 장애가 아니라, 관찰 skeleton을 다시 만든 뒤 symbol 조회 키만 남아
  새 `#side-ai` DOM을 채우지 않는 frontend state 결함으로 확정하고 복구했다.
- 구 `롱 N · 숏 N` 휴리스틱을 `direction_evidence.v1`로 교체했다. 현재 로컬 BTC snapshot은 609분
  이상 낡았으므로 새 판정은 `ABSTAIN / 판독 보류 / 근거 균형 0`이다.
- 로컬 LLM은 방향 문장을 생성하지 않는다. evidence digest별로 중요 evidence id만 JSON 선택하고,
  verdict·calibration·근거 문장은 서버가 원 구조화 증거에서 합성한다.
- 주문·서명·broker·risk·position path는 변경하지 않았다. 전부 관찰 UI의 읽기 전용 advisory다.

## 근본원인

### AI 카드 소실

`loadWatch()`는 TF 변경, 같은 심볼 재선택, 탭 재진입 때 skeleton을 재생성한다. 구 `loadWatchAi()`는
`aiFetchedFor === curSym`이면 반환하여 새 빈 DOM을 복원하지 않았다. 실패 뒤에도 키가 남아 재시도도
막혔다. 실제 9103 화면에서 `1시간` 버튼 클릭 후 `#side-ai`가 빈 문자열이 되는 것을 재현했다.

### 방향 판독 오판 위험

- screenshot의 `1h +8.3%`는 `4h +9.1%` 안에 포함되는데 각각 1표였다.
- snapshot age 583분 이상을 freshness gate 없이 현재 방향표로 사용했다.
- RSI mean-reversion, raw funding sign, 구조 공간, 봇 plan side를 한 점수에 섞었다.
- 봇 plan을 다시 독립 판독 feature로 넣어 자기확증했다.
- 저장된 direction feed는 약 10시간·7,730 반복축일 뿐 horizon/event time/forward return/OOS
  calibration이 없어 정확도 표본이 아니다.
- current 15-axis API는 당시 `long 0 / short 1 / neutral 14`여서 구 `롱 3 / 숏 0`과도 모순됐다.

## 구현

### UI state

- symbol별 실제 AI payload cache로 skeleton 재생성 즉시 복원.
- symbol별 in-flight request dedupe와 요청 시점 symbol capture로 늦은 응답의 타 심볼 덮어쓰기 차단.
- 성공 payload는 복원용으로 보존하되 10초마다 backend evidence-digest cache를 재확인.
- wall-clock age 숫자는 digest에서 정규화해 같은 snapshot의 10초 재확인이 Ollama 재생성을 만들지 않음.
- server cache는 bounded per-key lock single-flight로 동일 digest의 두 탭 동시 요청을 1회 producer로
  병합하되, 최대 90초 Ollama 호출이 다른 status/axis/cache key를 막지 않는다.
- 실패는 cache하지 않고 재시도 버튼 제공.
- LLM text/model/caveat/error를 HTML escape 후 렌더.

### `direction_evidence.v1`

- horizon: 다음 4시간.
- 1h·4h taker flow는 독립표가 아닌 `flow` 한 그룹.
- desk 기존 기준인 snapshot 30분 초과, `data_health != healthy`,
  `level_book_quality != valid`, 레짐 누락은 모두 evidence contribution 0 + ABSTAIN.
- transition/range, 근거 충돌, 동일 방향 독립 기여 2그룹 미만은 ABSTAIN.
- RSI는 가격반응·레짐 검증 전 context, funding은 rolling extreme 검증 전 crowding context,
  bot plan은 별도 comparison context로 두고 점수에서 제외.
- UI는 evidence balance, 독립 기여 그룹, 모순, stale/missing, 보류 사유, 무효화,
  `forward-return OOS 보정 전 — 신뢰도 미산출`을 표시.

### LLM grounding

- cache key=`symbol + SHA-256(evidence packet)`.
- 모델 출력 계약=`{"evidence_ids": [...]}`만. 모델이 임의 `decision`, `confidence`, `text`를 반환해도
  소비하지 않는다.
- evidence id는 deterministic groups의 allowlist와 대조하고 최대 3개만 채택한다.
- verdict/calibration/근거/모순/stale/무효화 문장은 서버가 deterministic snapshot에서 합성한다.
- 생성 실패는 failure TTL 0이라 UI 재시도가 실제 producer를 다시 호출한다.
- future/NaN/inf observation time은 0분으로 clamp하지 않고 unknown-time ABSTAIN으로 거부한다.

## 조사 근거와 disposition

- flow는 가격 반응과 horizon을 함께 봐야 하고, OI level과 funding sign은 direction oracle이 아니다.
- confidence는 OOS correctness frequency와 맞는 calibration 뒤에만 표시한다.
- 정식 출력은 `NEUTRAL`(작은 이동 예측)과 `ABSTAIN`(판단 근거 부족)을 구분한다.
- 상세·출처는 `01_flow_V3/01_observe/research.md`의 2026-08-09 절에 흡수했다.
- 향후 empirical reliability는 09 Learn/11 Replay에서 point-in-time forward-return label,
  purged walk-forward, untouched holdout, Brier/ECE와 risk-coverage를 만든 뒤에만 승격한다.

## 독립 QA

QA accepted finding 10건을 전부 보완했다.

1. prompt-only LLM 재판정 → evidence-id selection + server synthesis.
2. 실패 300초 cache → failure TTL 0.
3. browser symbol-only 5분 cache → payload 즉시 복원 + 10초 backend digest 재확인.
4. missing regime/quality가 bias 허용 → healthy/valid/known-regime fail-closed gate.
5. 정적 UI test 한계 → 실제 브라우저에서 TF 변경·탭 왕복·같은 심볼 재선택을 추가 실증.
6. age 문자열로 같은 snapshot digest 변동 → age 제거·stale 문구 정규화.
7. 두 탭 동일 digest Ollama 중복 → `_cached_or_failure` single-flight.
8. future/NaN/inf time의 0분 clamp → typed finite/nonnegative age helper.
9. 실제로는 server cache 확인인 `다시 생성` → `다시 확인`으로 정직화.
10. single-flight가 전역 lock으로 unrelated desk cache 정지 → bounded per-key lock stripe로 분리.

최종 독립 재검수는 **잔존 S0/S1/S2 없음**으로 판정했다. 자동화된 browser race test 부재만 S3
test-gap이며, 이번 세션의 실제 Browser TF/탭/동일심볼 실증으로 현재 동작은 확인했다.

## 검증

- `py_compile scripts/ops/desk_data.py scripts/ops/crypto_desk.py`: pass.
- `pytest tests/test_desk_direction_axes.py tests/test_windows_desktop.py -q`: **31 passed**.
- `pytest tests/test_crypto_desk.py -k "not graduation_apply_arms" -q`: **8 passed**.
- QA 최종 합본(`direction + crypto_desk + windows`): **40 passed**.
- 신규 계약 test: nested flow 1그룹, stale ABSTAIN, unknown regime/degraded quality ABSTAIN,
  digest cache invalidation/age 안정성, adversarial LLM keys 무시, 실패 즉시 retry,
  concurrent same-key single-flight, slow-key/unrelated-key nonblocking, future/NaN/inf age reject,
  UI payload rehydrate.
- 실제 local qwen `qwen2.5:14b`: `판독 보류 (ABSTAIN)` 헤더, selected evidence ids
  `momentum/crowding/flow`, 609.4분 stale과 보류 사유를 원 evidence 문장으로 출력.
- 실제 9103 browser: 최초 카드, TF 변경, brief→watch 왕복, 같은 BTC 재선택 모두
  `#side-ai .card == 1`이고 text 유지.
- JavaScript `node --check`: pass.
- read-only DB probe: `ABSTAIN`, balance 0, stale age 601분 이상.
- safety invariant: **0 errors**, 기존 public Binance spot-read literal 2건 warning만 존재.
- `git diff --check`: pass.
- `agent-reach check-update`: v1.5.0 latest.

## 검증 한계와 기존 실패

- lead 합본 실행에서는 기존 `test_desk_graduation_apply_arms_the_cell_end_to_end`가 시간/PIT assertion으로
  간헐 실패했지만, 독립 QA 최종 합본에서는 포함해 40개가 통과했다. 이번 방향/AI 변경과 무관한
  graduation/calibration 경로의 기존 flaky 징후로 기록하며 숨기지 않는다.
- 실행 중인 9103 desk process는 Python module을 hot-reload하지 않으므로 브라우저는 새 HTML만 읽고
  backend는 구 메모리 코드를 유지한다. runtime 재시작 승인 범위를 넓히지 않았으며, 다음 앱 재시작부터
  새 direction/LLM backend가 적용된다.
- 현재 방향 정확도 수치는 **미확인**이다. 이번 변경은 거짓 confidence를 제거하고 검증 가능한 schema를
  만든 것이지, BTC 미래수익 예측 성능을 입증한 것이 아니다.

## 2026-08-09 live observation / RSI strategy follow-up

- `direction_evidence.v2`로 갱신했다. 봇 snapshot이 stale이어도 공개 15m/1h/4h kline과 live funding은
  계속 읽으며, 현재 1h/4h forming window의 `진행분/전체분`, progress, fetch age, taker delta,
  같은 봉 price return, 직전 closed delta를 한 계약에 싣는다.
- 저장 `1h +8.3% / 4h +9.1%`의 실제 뜻을 “마지막 확정 TF봉 한 개”로 정정했다. 하단 snapshot 표는
  과거 확정 기록으로 명시하고, 상단 방향 카드는 현재 forming 관측을 사용한다.
- stale bot age는 구조 레벨/봇 plan context만 제외한다. 공개 live flow·RSI·funding과 공개 closed-H1
  ADX+Hurst regime은 독립 freshness를 가지므로 전체 판독을 stale 하나로 차단하지 않는다.
- RSI는 제거된 것이 아니라 strategy modifier다. current/forming과 확정값을 분리하며 단독 점수에는
  합산하지 않는다. 후속 전수대조에서 desk 120봉 RSI와 각 detector의 26/30/45/50봉 계산창이 달라
  pass/block 재현은 부정확함을 확인했다. M3 raw 관측은 추가하되 전략별 용도만 설명하고, 정확한 상태는
  detector-owned trace 전까지 미확인으로 둔다.
- 공개 BTC read-only probe에서 1h/4h progress와 current/last-closed delta가 즉시 갱신됐고,
  매수 delta와 음의 price return이 함께 나타난 1h는 absorption conflict로 기권했다.
- 수신시각만 새롭고 마지막 봉 사건시각이 오래된 응답도 current로 오인하지 않는다. forming open/end와
  latest-closed cadence를 검증하고, 불일치 시 종료 경과·봉 시각 불일치·RSI 전략 평가중단을 표시한다.
- 검증: direction/crypto desk/Windows 묶음 **66 passed**, `py_compile`, inline JS `node --check`,
  `git diff --check` 통과. live bot/service는 시작하지 않았고 공개 시장데이터 GET만 수행했다.
- 독립 QA 최종 판정: 이 범위 잔존 S0/S1/S2 없음.

## 파일

- `scripts/ops/desk_data.py`
- `scripts/ops/desk_ui.html`
- `tests/test_desk_direction_axes.py`
- `01_flow_V3/01_observe/research.md`
- `01_flow_V3/CHECKLIST.md`
- `pipeline/material_intake/2026-08-09_observation_direction_panel.md`

## 2026-08-09 stale-semantics follow-up

- Read-only DB verification found the latest BTC snapshot and flow observation at
  2026-08-08 15:57:50 KST. At probe time they were about 708 minutes old; transition,
  1h `+8.31%`, 4h `+9.11%`, and funding `+0.004066%` are all historical values.
- Deterministic `ABSTAIN` remains correct. Flow/funding text now explicitly labels its age
  and says it is not current evidence; stale transition is no longer phrased as the current
  regime. RSI remains non-directional context.
- Server-side evidence selection excludes `quality=context`, so the LLM cannot elevate RSI
  into a key direction reason. Dynamic ages inside group text are canonicalized in the digest,
  preventing the 10-second UI recheck from regenerating Ollama output on every age increment.
- Relevant Windows/direction/process regression group: **64 passed, 2 skipped**. A broader
  group still reproduces the already-recorded unrelated graduation/PIT assertion failure;
  direction/window tests themselves pass.

## 2026-08-09 active timeframe + fact provenance follow-up

- M3 수집은 새 기능이 아니었다. active L4 requirement→arsenal-derived fetch limit→Binance generic
  source→closed-candle builder가 이미 31행(26+5)을 생산한다. desk의 구 3TF 하드코딩이 관찰 누락 원인이었다.
- 관찰 차트/RSI/TradingView를 실제 active fetch 집합 `1m/3m/5m/15m/1h/4h`로 동기화했다.
- 공개 kline 파서가 OHLCV/time invariant를 fail-closed 검증하고 quote volume/trade count/taker base+quote를
  보존한다. M3 raw RSI와 진행률은 표시하되 desk 120봉 계산을 detector 상태로 오인하지 않는다.
- `observation_provenance.v1` 검증표를 추가해 전략 시간축, 현재 파생시장, 모든 분석축, 봇 coherent
  snapshot의 source/event/received/window/status/quality/reason/role을 한 화면에 노출한다.
- 저장만 되고 소비가 없던 range-vol(GK/RS/percentile)과 trend(EMA/ATR-normalized slope) facts,
  bar-flow baseline/window coverage를 하단 스냅샷 표에 추가했다. null은 0이 아니라 기권으로 유지한다.
- OI×price는 stale bot DB 대신 공식 public 5m OI history 13점과 동시간 확정 가격창을 사용한다.
  source window/event age validation을 통과하지 못하면 숨은 중립값이 아니라 수집 실패로 표면화한다.
- direction feed는 기존 행을 보존하는 additive schema migration으로 source clocks/windows/quality를
  기록한다. IV 7~45d filter의 미구현 계약과 하단 LevelBook snapshot-mark 거리 불일치도 함께 닫았다.
- 적대 QA에서 발견한 source-quality 소비 누수, 비유한 IV/OI, kline·OI window 중복/누락,
  direction tile XSS/품질 은폐, future clock clamp, unusable live 값의 `0.0000%`/`Infinity%` 표기를
  모두 fail-closed로 보완했다. Ollama digest는 HTTP 재수신 시각만 제외하고 실제 event/window/value/quality
  변화는 보존한다.
- 정확한 전략 `충족/차단/동반조건 대기`는 아직 저장된 detector trace가 없으므로 **미확인**이다.
  UI heuristic으로 복제하지 않고 향후 typed StrategyConditionTrace가 들어올 때만 노출한다.
- 검증: direction 43 + Windows 23 + crypto desk 8(기존 graduation/PIT 1건 제외) = **74 passed**,
  scan/requirements/L4 **48 passed**, 관련 합계 122; py_compile,
  extracted-JS `node --check`, 공개 read-only BTC M3/OI probe 통과. 봇·서비스·주문 경로 시작/변경 없음.
- 전체 BTC 축 read-only probe: 15축/실패 0. source event 검증 current 11, 원천 timestamp 미제공을
  숨기지 않은 `received_only` 3(DVOL·IV spread·김프), 과거 bot cascade `stale` 1; stale/시각제한 축은
  미보정 label tally에서 제외됐다.
