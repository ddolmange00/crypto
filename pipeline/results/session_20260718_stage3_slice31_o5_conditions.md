---
type: session_result
date: 2026-07-18
slice: stage3-31 (O5)
component: 01_observe
tags: [crypto, flow_v3, stage3, O5, regime, overlay, hurst]
---

# Stage 3 슬라이스 31 — O5 MarketConditionSet 생산자 (regime 2축 + overlay 2종)

## [원인/목표]
I-2 조립의 STOP 지점(MarketConditionSet 생산 0건) 해소. regime = 전 무기 발화 표면·학습 CellKey의 원천.

## [lead 설계 판정]
- regime = legacy 2축 합의(1h ADX 25/20 + Hurst 0.55/0.45) 이식. **UNKNOWN 정책 = 불일치·중간=TRANSITION·양축 산출불능만 UNKNOWN**(매매 0 재발 방지 급소 — 테스트 매트릭스 lock). ER/VR 4축 비이식.
- overlay = 근거 있는 2종만(VOL_SHOCK percentile 85/70 비대칭·DERIVATIVE_DISLOCATION funding 0.003). CONTAGION 제외(수식 출처 부재 — 발명 금지)·DATA_DEGRADED 제외(materializer 비-HEALTHY DEFER와 중복 — via-negativa)·4종 데이터 불가(골격+coverage만).
- 히스테리시스 = bounded-window 순수 재유도(store/wall-clock 금지).
- **coder 0-A STOP 판정(아키텍처 모순)**: observe→strategy import 금지 vs pattern_primitives 수학 재사용 — **Option B 변형 채택**: `observe/indicators.py` 신설(wilder_adx 최소 이동+hurst — "값=observe" 경계 정합), pattern_primitives 재-export(무기 무변경·byte-identity·arch test 무손상). A(경계 테스트 carve-out)는 가드 희석 기각.

## [수정 내용]
- `observe/indicators.py` 신설(wilder_adx byte-이동 + hurst_exponent legacy byte-이식) · `observe/conditions.py` 신설(classify_market_conditions 순수 함수 — no-policy arch test 포함) · pattern_primitives 재-export(+1/−44) · config 다이얼.
- 검수 보완 6건: ①close_time≤captured_at producer-side lookahead 가드 ②evidence 문자열 정직화(밴드 유지 시 거짓 기록 봉합) ③entered_at/revision "window-local" 문서 정정 ④다이얼 실소비 주입+ordering 검증+inert exit 키 제거 ⑤**배선 계약 3건 docstring 명문화**(watermark-절단 입력·고정 길이 윈도우·funding 단위) ⑥carried-ON/창 경계 테스트.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — UNKNOWN 16셀 매트릭스 legacy byte-정합(양 렌즈 독립 손대조)·Hurst byte-parity(독립 재구현 4건 일치)·ADX 이동 무결(is-identity·무기 4종 무변경)·arch test 무손상. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | UNKNOWN 과다/Hurst 왜곡/ADX 이원화/재-export 파급 | 양 렌즈 최중점 REFUTE | **REJECTED(전부 방어 성립)** | — |
| 2 | 절단 창 false-OFF(pre-window enter 복원 불가 — residual shock 통과 방향) | grok S1·quant S2#2 수렴 | accepted(순수 재유도의 구조 한계) | 보완 ⑤ min-history·고정 창 배선 계약 + 한계 명시. percentile 상대성이 자기제한(quant) |
| 3 | evidence 문자열 거짓(밴드 유지 시) | grok S2 | accepted | 보완 ② |
| 4 | entered_at/revision window-local vs 문서 lifetime 주장 | grok S2·quant 확인 | accepted(문서 결함) | 보완 ③ |
| 5 | 다이얼 8종 런타임 미소비(registry 과장)+ordering 미검증+inert exit | grok S2·quant S2#4 | accepted | 보완 ④ |
| 6 | **classify가 lookahead를 스스로 방어 안 함**(배선 실수 시 미래 봉 유입 = wiring-time S0) | quant S2#1 | accepted | 보완 ① producer-side 가드 + I-2 의무 |
| 7 | funding 단위 계약(fraction) 미고정 | quant S2#5 | accepted latent | 보완 ⑤ |
| 8 | materializer any-overlay 전면 DEFER가 무기별 overlay 허용치를 무력화 | quant S3#3 | 기록(기존 소비자 거동) | overlay 정책 정밀화=Stage 4 후보 |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — I-2 의무]
- **배선 계약 3건**(watermark-절단 H1만 전달·고정 길이 윈도우(CellKey 재현성)·funding fraction 단위) — quant "wiring-time S0 전환" 판정 채택, I-2 브리프 필수 항목.
- VOL_SHOCK min-history 하한(≥160봉 권고) — H1 264봉 공급(L2 요구) 시 자연 충족.
- 미구현 overlay 6종(CONTAGION 조사·CASCADE/DROUGHT=I-1b WS·EVENT=O6·EXCHANGE 소스) — 각 사유 docstring.
- regime 다이얼 재캘리브레이션·overlay 오탐률 = 페이퍼 관찰.
