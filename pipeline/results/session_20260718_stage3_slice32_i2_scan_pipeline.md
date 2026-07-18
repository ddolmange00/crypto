---
type: session_result
date: 2026-07-18
slice: stage3-32 (I-2)
component: 00_app, 01_observe
tags: [crypto, flow_v3, stage3, I-2, scan-pipeline, capture]
---

# Stage 3 슬라이스 32 — I-2 ScanPipeline 조립 (V3 첫 프로덕션 회로)

## [원인/목표]
V3는 부품 완성·회로 무전기 상태(snapshot 호출자 0·klines fetch 부재·deadline 즉시만료 버그). I-2 = observe→scenario 첫 실배선.

## [lead 판정]
ScanReport frozen dataclass 신설(`Any` 해소)·situation_hint=`spec.family` 재사용(신규 필드 금지)·ScenarioStore/watch 루프=I-3·I-4 이관(mutation 단일경로와 결합)·TickContext deadline=started+scan_timeout 다이얼.

## [수정 내용]
- `observe/capture.py` 신설(`build_symbol_frame`): 5 TF klines fetch→변환→필드 producer 6종→**mark_price→mark remap**(슬라이스 19 D항목 해소 — 소비자 전수는 `mark`를 읽는데 생산자가 `mark_price`를 내던 잠재 결함)→단일 시계→watermark 재유도→O5 배선 계약 3건 이행(절단 H1·고정 창·fraction)→`WEAPON_OWNED` assert(I-1a 의무 이행)→`build_symbol_snapshot`.
- `app/scan.py` 신설(`ScanPipeline`): bounded 동시 심볼 루프·run_in_executor 브리지·CooldownRetryPolicy 소비 sleep·심볼 실패 격리 → snapshot→LevelBook→StrategyEvaluator(family hint)→materialize → ScanReport.
- `binance_rest.py` klines 메서드(429/418→CooldownRequired·비200/empty fail-closed)·config 다이얼(app.scan_*)·runtime deadline 수정.
- 검수 보완 8건: ①watermark 공식 SSOT 단일 함수 ②fetch limits arsenal-유도(정적 맵 드리프트 봉합) ③deadline 실소비(초과 시 skip+표면화) ④per-weapon 실패 격리 ⑤MATERIALIZED e2e ⑥klines 단위 테스트 ⑦문서 정정(Wiring 절 watermark 서술·재시도 규모) ⑧I-3/I-4 이관 주석.

## [영향 범위]
조립·가산만 — execute/risk/manage/learn 로직·무기·organ·producer 로직·V2 무접촉. env 토글 0. 전 네트워크 = allowlist GET.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — lookahead 4중 방어(절단·Guard1·producer null·builder temporal)·watermark byte-동치(동일 함수·동일 입력)·klines 산정 18무기 전수 손검증(모든 TF 여유 ≥3봉)·mark remap 소비자 전수 확인·drop 규칙 무이득 전부 REFUTE 실패. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | lookahead(watermark 이원화·O5 창 불일치·drop 회피·미래 봉) | 양 렌즈 최중점 | **REJECTED(4중 방어 성립)** | — |
| 2 | watermark 공식 이중 복사(드리프트 위험) | 양 렌즈 수렴 S2 | accepted | 보완 ① SSOT 함수 |
| 3 | fetch limits 정적 맵(미래 무기 드리프트 시 조용한 기권) | grok S2 | accepted | 보완 ② arsenal-유도 |
| 4 | deadline 장식 계약(설정만·미소비) | 양 렌즈 | accepted | 보완 ③ 실소비 |
| 5 | 심볼 단위 실패 격리 → 한 무기가 심볼 전체 마스킹 | quant S2 | accepted | 보완 ④ per-weapon |
| 6 | MATERIALIZED 경로 e2e 미검증 | quant S3·grok 노트 | accepted | 보완 ⑤ |
| 7 | mark 어휘 이원화(producer vs canonical) | 양 렌즈 S2 latent | accepted latent | remap=thin adapter 정당(소비자 전수 `mark`) — 어휘 정리=후속, 이관 기록 |
| 8 | **entry-lane이 stale-but-VALID mark를 직신뢰**(freshness 재등급 없음) | quant S2 latent | accepted latent → **이관(I-3/I-4 의무)** | scan lane은 book/materializer가 방어 — entry lane 배선 시 health 게이트 필수 |
| 9 | O5 Guard1=captured_at 기준(watermark 아님 — 2차 방어 갭) | grok S2 | accepted(문서 결함 수준 — capture 선절단이 1차 방어) | 보완 ⑦ 문서 정정, 시그니처 변경 기각 |
| 10 | klines 단위 테스트 공백·재시도 주석 부정확 | grok S2/S3·quant S3 | accepted | 보완 ⑥⑦ |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — I-3·I-4 의무]
- **entry-lane mark freshness 게이트**(#8 — trigger/watcher가 quality만 봄)·mark 어휘 정리(#7)·`app.scan_interval_seconds` 소비(CadencedLoop 배선)·ScenarioStore/watch 루프·04 큐·BootPort/WorkerGroup concrete·09 scan 산출 기록.
- cooldown 재시도가 심볼 전체 fetch 재실행(read-only라 무해 — 효율 후속).
- 페이퍼 관찰: fetch 예산 실사용률·O5 regime 분포.
