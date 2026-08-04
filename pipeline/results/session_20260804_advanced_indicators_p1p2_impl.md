# 고급 지표 조사 → P1·P2 구현 + 금지 등재 (2026-08-04)

> 대표님 판정: "이거 읽고 진행하자" — [`ADVANCED_INDICATORS_RESEARCH.md`](../../01_flow_V3/03_strategy/ADVANCED_INDICATORS_RESEARCH.md) §3 액션 1·2·3 실행.
> 4번(aggTrades 파이프)은 문서 명시대로 새 컴퓨터/디스크 결정과 묶여 이번 스코프 제외.
> 작업 방식: researcher(opus)×2 병렬 지형조사 → coder(opus)×4 병렬 구현(스트림 장애로 전원 스톨
> → lead 인라인 인수·완결) → lead 최종 검수 1회.

## 슬라이스별 착지

| 슬라이스 | 내용 | 핵심 파일 | 테스트 |
|---|---|---|---|
| **S1a** GK+RS 변동성 organ | `garman_klass_variance`/`rogers_satchell_variance` + `build_range_vol_facts`(스무딩 14=ATR 창 · 백분위 prior 100/최소표본 20 = VOL_SHOCK 쌍 재사용, 상수 동일성 테스트로 잠금) → `RangeVolFacts` → snapshot 마운트(frame_id 불포함) → `range_vol_json` 영속(ALTER 마이그레이션). `_percentile_rank`를 `indicators.midrank_percentile`로 이동(단일 정의, conditions 무회귀) | `observe/indicators.py`·`observe/models.py`·`observe/builder.py`·`app/scan.py`·`infra/observation_snapshots.py` | `tests/auto_trade/observe/test_range_vol.py`(15) + scan 미러 1 |
| **S1b** hazard 4축(사이징 소비자) | `range_vol_size_multiplier(gk_pct)` — 심볼 자신의 실현 GK 백분위, **축소 전용**(중앙값 이하 무보정 → 최고 ×0.5, ^VIX 축과 동일 곡선·상수 재사용). entry 레인 = 신규 `snapshot_source` 포트(레지스트리 PIT-bounded `current(now)`), manage ADD 레인 = 기존 `snapshot_source` 재사용. 부재/기권 = 축 불참(1.0) | `risk/hazard_sizing_policy.py`·`app/entry_execution.py`·`app/manage_execution.py`·`app/bootstrap.py` | `test_hazard_sizing_wiring.py` +3(조립 identity·값 흐름·정책 곡선) |
| **S2a** 분기시 진입 쿨오프 | `:00/:15/:30/:45` 직후 `QUARTER_COOLOFF_SECONDS=10.0`(Kim-Hansen 2026 경계 첫 10초 체결 +26%) 동안 ARMED 레그의 intent 발화를 **DEFER**(skip 아님 — 5s 틱 재평가·max_wait 자동 상한). UTC 정규화(+05:45류 오프셋 격자 이탈 방지). 다이얼 `entry.quarter_cooloff_seconds`(0,60] bootstrap→ticks→watch→watcher 전 구간 스레딩. 청산·관리 불적용 | `entry/watcher.py`·`app/watch.py`·`app/ticks.py`·`app/bootstrap.py`·`infra/config.py`·`config/runtime_tuning.example.json` | watcher 9 + tick 스레딩 1 + bounds 3 |
| **S3** 라운드넘버 파티션 | `levels/round_grid.py` — unit=10^k(mark/10^k∈[10,100)), tier 1/2(뒷자리 0 개수), 관측 도메인 내만, 정수 경로 좌표(부동소수 표류 0). `LevelBook.round_levels` **별도 파티션**(naked POC 선례 — S/R 불진입: kind 무필터 무기 10종 TP 앵커 오염 차단, CODEX_DESIGN §50 query-context-only 준수). 소비 표면 = `query.round_levels_between` opt-in | `levels/round_grid.py`(신규)·`levels/models.py`·`levels/book.py`·`levels/query.py` | `test_round_grid.py`(전체 levels 135 통과·아키텍처 게이트 3종 무수정 통과) |
| **S4** 데스크 방향 축 5종 | `일목 구도(1d)`(+26 변위 = past_idx 계산분 — 누설 봉쇄)·`돈치안 20일 위치(1d)`(직전 20봉 제외)·`현물 CVD(1h)`(2×takerBuyBase−volume = 봇 SSOT 동일식)·`현물-선물 CVD 괴리(1h)`(공통 타임스탬프 24봉)·`시간대 변동성(30d)`(GK 24버킷·버킷 표본≥20). 전 축 확정봉만(`_closed_klines` forming 드롭)·결측=미발행·CVD/변동성 lean=중립 고정(검정 0건 정직 표기). **+침묵 폴백 수술**: `_cached`가 예외를 삼켜 실패 사유 표기가 죽어 있던 것을 `_cached_or_failure`(실패 sentinel·60s 단기 캐시)로 봉합 | `scripts/ops/desk_data.py` | `tests/test_desk_direction_axes.py`(15) |
| **S5** 금지 등재 | `WEAPON_FORMAT.md §7-b` 금지 5종(피보나치 앵커·킬존 하드게이트·스퀴즈 방향추종·요일 방향규칙·Inducement/OTE — 출처 딸린 기각 근거 표) + 공통 함정 4 · `deep-review.js` `banned_indicators` 렌즈 신설 → signal-side 렌즈셋 편입(node --check 통과) | `01_flow_V3/03_strategy/WEAPON_FORMAT.md`·`.claude/workflows/deep-review.js` | — |

## 설계 확정 (지형조사 근거)

1. **시간대 프로파일은 봇이 아니라 데스크가 계산** — 봇 프레임 창(H1 264봉=11일)으로는 시간대
   버킷 최소표본 20(=20일)을 못 채움(실측 제약) + 스캔주기는 `LoopPolicy` frozen. 봇 사이징
   편입은 GK 실현 백분위 축과의 이중계상 문제도 있어 백테스트 근거 확보 후로 유보(§3-G).
2. **regime 축 추가 안 함** — 3축화는 합의 산술·`CellKey.regime`(학습 셀 식별자) 단절을 유발.
   GK는 fact 기록 + 사이징 축으로만. VOL_SHOCK(observe-only) 무접촉.
3. **분기시 쿨오프 × 봉정렬 하네스** — 리플레이/통합테스트는 정각(봉마감+1ms)에 앉으므로 기본
   게이트가 전부 걸린다. `watch_leg(quarter_cooloff_seconds=0.0)` = 명시적 해제 seam(다이얼은
   lower-exclusive라 0 표현 불가 — 의도). e2e 헬퍼 `_walk_leg_to_intent` 1곳에 주입(전 통합테스트
   경유점). ~~리플레이 드라이버는 현재 기본 ON~~ **[정정 2026-08-04 deep-review 실측]**: '+5m 밀림'은
   5m 스텝 가정이었고, **기본 15m 스텝에서는 매 틱이 쿼터 경계 위(경계+1ms) = 진입 100% 기아**
   (다이얼은 lower-exclusive 라 탈출 불가). 이월 판단 철회 — 드라이버 조립이 봉정렬 하네스
   seam(0.0)을 명시 주입하도록 즉시 수정, 조립 테스트로 잠금.

## 검증

- `PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/` — 신규/영향 서브셋 전부 PASS
  (levels 135 · observe/scan/infra · watcher 34 · watch 13 · hazard/entry/manage/bootstrap ·
  desk 21). 전체 스위트 최종 런 결과는 커밋 메시지에 인용.
  중간 전체 런에서 boundary-clock 클래스 4건(x10 3·external_deadline 1) 발견 → `_walk_leg_to_intent`
  seam 1곳으로 클래스 해결 후 47/47 재통과. `tests/test_crypto_desk.py` HTTP 4건은 전체 스위트
  동시부하에서만 루프백 URLError(단독 3연속 통과) — 기존 플레이크, 본 변경과 무관.
- 데스크 신규 축 라이브 probe(2026-08-04): BTC 일목 구름 안 −2.30% · 돈치안 34% · 현물 CVD +9.1%
  · 괴리 +7.7%p · 15시 UTC 백분위 90 — 5축 전부 실값. 데스크 재시작(신 PID) 후 데몬 기록 확인.
- safety 훅 warning 2건(`desk_data.py` spot URL) = 공개 klines/시세 GET(무인증·무서명·주문 표면 0,
  정책 §2 허용) — 실코드 대조 후 기각(주문/계좌/서명 경로 0 grep 확인).

## 남은 위험·이월

- **봇 프로세스 재시작 전 미발효**: S1a/S1b/S2a/S3은 코드 착지·테스트 통과 상태이며 실행 중인 봇
  (구 코드)에는 재시작 후 반영 — CHECKLIST 행 12의 🔒재시작 승인 게이트를 따름.
- 리플레이 쿨오프 기본 ON fidelity(위 §설계 3) — R-트랙 판정 대기.
- 2렌즈 적대검수(deep-review+grok): 서브에이전트 스트림 인프라 불안정으로 이번 세션 미가동 —
  **self-reviewed, no cross-model** 정직 표기. review_priority(position_sizing·order_execution)
  접점이므로 인프라 회복 시 `/deep-review order-path` + grok 가산 권장(비차단 — S0 자체 검토 0건:
  실거래 표면 0·kill 우회 0·룩어헤드 가드 테스트 잠금).
- aggTrades 파이프(§3-4) = 새 컴퓨터/디스크 결정 대기(대표님).
