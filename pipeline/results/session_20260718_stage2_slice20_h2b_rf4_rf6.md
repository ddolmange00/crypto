---
type: session_result
date: 2026-07-18
slice: stage2-20 (H2b)
component: 03_strategy, 04_scenario, weapons
tags: [crypto, flow_v3, stage2, RF4, RF6, field-based, StrategyFieldRequirement]
---

# Stage 2 슬라이스 20 — H2b: RF4_funding_fade_scalp + RF6_lsr_flat_funding_scalp (첫 field-based 무기)

## [원인/목표]
H2 갭 교정(researcher 실측)에서 RF4·RF6은 O2 코어필드 생산자(슬라이스 19) 선행 후 착수로 판정된 field-based 무기. O2 완료로 언블록 → 첫 `StrategyFieldRequirement` 소비 + `strategy/requirements.py` 게이트 경로(무선례) 첫 실검증이 이 슬라이스의 핵심 계약.

## [수정 내용]
- 신규 무기 2종(각 manifest/detectors/blueprint/evaluators 콜로케이션, RF1 템플릿 미러):
  - `weapons/RF4_funding_fade_scalp/` — |funding|≥0.0005 역행 fade, 1h ADX(14)<25, EMA20/50 ×1.005/×0.995 약추세 정렬, 15m RSI 25/75 가드. 근거 = `trade/strategy/engines/funding_contrarian_signal.py`(임계 전부 file:line 주석).
  - `weapons/RF6_lsr_flat_funding_scalp/` — LSR ≥2.5→SHORT/≤0.4→LONG, **funding flat |f|≤0.00005 게이트**(정체성 — `regime_classifier.py:194-198`), ADX<28, RSI 28/72. 근거 = `long_short_ratio_signal.py`.
- **첫 field_requirements 실사용**: funding_rate(event/receive 180s)·long_short_ratio(event 600s=2×5m 버킷/receive 180s), allowed_sources=O2 `binance_rest` SOURCE_NAME, FieldValueKind.NUMBER. 다이얼 근거 = cadence 사실(주석) — 수익상수 아님, 페이퍼 튜닝 대상.
- 게이트 통합 증명: 카운팅 probe로 필드 MISSING/INVALID/event-stale/receive-stale/wrong-source → `probe.calls==0`+ABSTAIN+정확한 disqualifier, VALID→calls==1→CANDIDATE.
- detector-게이트 이원화 0: 판정은 requirements.py 단독 소유, detector는 `_gated_field_value`(loud-fail 계약 docstring)로 값만 소비.
- allowed_regimes={RANGE, TRANSITION} — legacy ADX<25/28(약추세 허용) 매핑, UNKNOWN/TREND fail-closed(lead 판정·양 렌즈 REFUTE 실패로 확정).
- SL=ATR prior-window 버퍼(RF4 1.2×/RF6 1.0× — legacy 배수 계승), TP=LevelBook fade 방향 최근접·없으면 REJECT(fail-closed). RR 바닥은 G2 공유 open item(RF1 동일 — 로컬 신설 없음).
- 검수 보완: 테스트 갭 3건 추가(RF6 blocked-overlay fail-closed·ADX 경계 25/28 inclusive-block 양측 실측·RF4 LONG-side EMA 차단 방향).

## [영향 범위]
weapons 신규 2 + 테스트 3파일(로스터 전수 열거 append). execute/risk/infra/기존 무기 무접촉(git 확인). 로스터 **12 ACTIVE**(L2만 DISABLED 유지).

## [검증 결과]
- 2렌즈 적대검수: **grok 독립**(S0=0·S1=0, legacy 손대조 표 — 임계·등호·대칭 전부 일치) + **quant-reviewer opus**(S0=0·S1=0, 4방향 부호 손계산·div0 REFUTED·경계 inclusive 확인).
- pytest tests/auto_trade / compileall / safety_invariant_check — 보완 포함 최종 수치는 커밋 메시지 참조(전부 EXIT 0).

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | legacy analyze_snapshot confluence 차단(block_long/short) 미이식 | grok S2-1·quant S3 | accepted-as-intended | V3 계층 분리: _BLOCKED_OVERLAYS+regime+usable이 대체(RF1 선례 공유). 1:1 조건 매핑 아님 명시 |
| 2 | ATR 창 prior-only vs legacy full → SL 수치 차이 | grok S2-2·quant S3 | accepted-as-intended | closed-bar 규율 승격(코드 문서화). lookahead 아님 |
| 3 | RF4 동적 funding 임계(_funding_dyn_on) 미이식 | grok S2-3 | defer | static 0.0005 baseline 문서화. 동적화=캘리브레이션층 소관 |
| 4 | detector 단독 호출 시 게이트 미강제 | grok S2-4 vs quant REFUTED | latent 기록 | 생산 경로 유일 배선(evaluator.py:49 단일 callsite)·loud-fail 계약 docstring. 직접 호출=테스트만 |
| 5 | **LSR 600s vs watermark frame 180s 미래 wiring 충돌** | grok S2-5·quant S2 수렴 | accepted latent → **이관** | build_symbol_snapshot는 현재 무호출. required-field wiring 시 watermark 정책과 600s 다이얼 동시 재설계 |
| 6 | allowed_regimes 3중 소스(manifest/detector/blueprint) | quant S2 | latent 기록 | AND-게이트라 발산=과차단(fail-closed). RF1 기존 패턴 — 로스터 횡단 정리 후보 |
| 7 | 테스트 갭 3건(RF6 overlay·ADX 경계·RF4 long-EMA) | grok S3-4·quant S3 | accepted | 보완 적용(테스트만) |
| 8 | RSI None 시 legacy=스킵발화 vs V3=fail-closed | grok S3-2 | accepted-as-intended | 더 보수 방향 |

**S0 잔존: 없음** (양 렌즈 일치).

## [남은 위험 요소 / 이관]
- **(#5) LSR 600s×watermark**: `build_symbol_snapshot` 실배선(Stage 3 통합) 시 long_short_ratio를 required observe 필드로 등록하면 usable 180s frame 게이트가 600s 다이얼을 침묵 사문화 — wiring 슬라이스에서 동시 재설계 필수.
- (#3) RF4 동적 funding 임계 — 캘리브레이션/페이퍼 튜닝 소관.
- (#6) regime 3중 소스 — 로스터 횡단 SSOT화 후보(fail-closed라 급하지 않음).
- legacy confluence→overlay 대체 매핑의 의도 확정은 본 세션결과 문서화로 갈음(#1).
- G2 gross-RR 바닥(04 공유) — 기존 open item 유지.
