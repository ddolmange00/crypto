---
type: session_result
date: 2026-07-18
slice: stage2-25 (L2 fact lifecycle → ACTIVE)
component: 03_strategy, 05_entry
tags: [crypto, flow_v3, stage2, L2, naked_poc, evaluators]
---

# Stage 2 슬라이스 25 — L2 naked-POC evaluator 2종 + 선터치 재검증 → 로스터 17 ACTIVE

## [원인/목표]
L2_naked_poc_magnet_scalp = 유일한 DISABLED 무기("untouched POC lifecycle absent from watcher contract"). researcher 실측으로 통념 반전: **NakedPocFact 생산 체인은 완성**(levels/naked_poc.py → LevelBook.naked_pocs, 터치판정·UNKNOWN/EXPIRED fail-close·replay 테스트) — 진짜 갭 = evaluator 2종(빈 dict)·선터치 재검증. stateful store 불필요(264봉 H1 순수 재유도 — H2c RF3 rolling-z와 동류 아님 확정).

## [lead 설계 판정 3건]
1. **선터치 재검증 = snapshot-only**: watcher 공용 계약(TriggerEvaluator 시그니처) 확장 기각(무기 1개 위해 전 무기 계약 변경 = 폭발반경 과대). 닫힌 M15 overlap 체크를 기존 시그니처 안에서. 해상도=M15 close(문서화).
2. **슬라이스 8 유보(live-mark vs closed-bar) 해소**: trigger = 기존 `mark_inside_band` 의미론 재사용(전 무기 동일 — 신규 제품 표면 아님) / invalidation = closed-bar.
3. **선터치 = invalidation 사유**(magnet 명제 소비 = thesis 소멸).

## [수정 내용]
- `evaluators.py`: trigger = 공용 `mark_inside_band_evaluator` 재사용 / invalidation = `naked_poc_magnet_invalidation_evaluator`(closed 극단 이탈 OR 선터치 — 터치 부등호는 생산자 `naked_poc.py:182`와 byte-동일, 이원화 0).
- `manifest.py`: ACTIVE + disabled_reason 제거 → validate_arsenal invariant 5·8 통과 = **17 ACTIVE·DISABLED 0(전 로스터 가동)**.
- 검수 보완 4건: ①**sub-H1 선터치 갭 봉합** — detector가 발화 전 `(untouched_through, 탐지]` 구간 닫힌 M15 overlap 검사(3구간 분담 불변식: fact≤untouched_through·detector·evaluator>created_at) ②targets[0] 위치 결합 → anchor 매칭+loud fail ③observation_rule 명명 정직화(OR 경로 은폐 제거) ④경계 테스트 5종(탐지 봉 윅·graze 등호·strict boundary·entry-band 비혼동).

## [영향 범위]
L2 패키지(evaluators/manifest/detectors)+테스트. levels 생산자·entry 공용 evaluator·watcher 계약·타 무기 16종 무접촉.

## [검증 결과]
2렌즈(grok+quant opus): **S0=0**(lookahead·mainnet·kill 전부 기각), 승격 무결(invariant 5·8·incomplete-promotion boot 보증 유지)·overlap byte-parity·side 대칭·trigger 키 정합 전부 통과. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **sub-H1 선터치 갭**: 탐지 봉 윅/미완 H1 구간 M15 터치가 fact(H1만)·evaluator(>created_at) 어느 쪽에도 안 걸림 → 이미 터치된 POC로 시나리오 생존 | grok S1(재현)·quant S2-uncertain **수렴** | **accepted** | 보완 ① — detector 발화-전 검사로 3구간 불변식 완성. 방향=자본-안전 false-negative였음(진입 창 오염이지 lookahead 아님) |
| 2 | targets[0] positional 결합(다target 확장 시 오밴드) | 양 렌즈 S2 | accepted latent | 보완 ② |
| 3 | observation_rule 명명이 선터치 OR 경로 은폐 | quant S3(A-2) | accepted | 보완 ③ |
| 4 | 경계 테스트 공백(graze 등호·strict boundary·birth-wick) | 양 렌즈 | accepted | 보완 ④ |
| 5 | forming-bar continue = dead 방어(snapshot 불변식이 선차단) | 양 렌즈 S3 | 기록 | 무해 중복 방어 — 유지 |
| 6 | 닫힌 봉 0개 → ValueError → watcher DEFER(공유 계약) | grok S3 | 기록 | L2 고유 아님·fail-closed 방향 |
| 7 | lookahead·과-invalidation·키 불일치·승격 취약 주장 | 양 렌즈 REFUTE 시도 | **REJECTED** | 전부 반증 실패(통과) |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- ScanPipeline runtime 조립(detector→materializer→watcher)·H1 264봉 실공급 = Stage 3 전 무기 공통(L2 고유 아님 — researcher 확인).
- 선터치 해상도 = M15 closed(intrabar 순간 터치는 다음 봉 마감 확정 — fail-closed 방향, 문서화).
- L2 payoff 다target 확장 시 anchor 매칭 계약 유지 필요(#2 가드가 보호).
