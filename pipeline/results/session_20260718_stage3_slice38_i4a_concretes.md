---
type: session_result
date: 2026-07-18
slice: stage3-38 (I-4a)
component: 00_app, 06_risk, 10_infra
tags: [crypto, flow_v3, stage3, I-4a, snapshot-registry, bracket, fees, health]
---

# Stage 3 슬라이스 38 — I-4a: 루프 배선 concrete 신설 5건

## [원인/목표]
I-4 실측(researcher 3분류)에서 확정된 concrete 부재 5건 — I-4b(조립·run_forever)의 전제.

## [수정 내용]
- **coherent snapshot 레지스트리**(`app/snapshot_registry.py` — 단일 mark SSOT §3-J): scan publish → watch `snapshots`·reducer `MarkSnapshotReader` 동일 소비. captured_at 역행 거부·coherent_watermark 정확 일치만 반환(reducer fail-closed 정합).
- **ReservationSnapshotReader**(`app/reservation_reader.py`+effect_store `read_active_reservations` — 읽기만): 활성 상태 집합=heat/engine 기대와 일치. 재구성 3필드(created_at=expires−5s·allocation_frac=1.0·portfolio_version=현 authority)는 **소비처 0 grep 전수 확정**(heat/캡 유입 없음·version은 fail-closed 게이트만).
- **VenueBracketPort config adapter**(`app/venue_bracket.py`): 정적 보수 bracket — isolated 강제·MMR=V2 실측표+폴백 0.01·maintenance_amount=0(**보수 방향 양 렌즈 손계산 확정** — MM 최대→레버 하향)·`config_bracket_version` SSOT.
- **HealthSnapshot 생산자**(`infra/health.py build_health_snapshot`): 실측 pass-through — 보완으로 rate_budget 낙관 기본 제거(필수 인자화).
- **fee SSOT**(`app/fees.py`+config 키): taker/maker 단일 등록 — 보완으로 co-injection 조립 헬퍼(두 sink 동시 공급 — 이중 요율 원천 제거)·max_notional 다이얼화.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — bracket 보수 방향(maint=0·MMR 폴백) 양 렌즈 독립 손계산 성립·재구성 필드 heat/캡 유입 0(grep 전수)·version 레이스 fail-closed·레지스트리 역행 방지. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | rate_budget_available=True 기본=낙관(주석 "보수" 거짓) | grok S1 vs quant 완화(market_fresh 간접 catch) | **lead: S2 하향·기본값 제거** | 보완 ① 필수 인자화+I-4b cooldown 신호 의무 |
| 2 | fee 잠금 테스트=기본값 동치만(override 미잠금 — 조립 망각 시 이중 요율) | grok S2·quant uncertain | accepted | 보완 ② co-injection 조립 헬퍼 |
| 3 | max_notional=1e6 placeholder(RiskLimits 선행 바인딩이라 non-binding) | grok S2 | accepted | 보완 ③ 다이얼화+주석 |
| 4 | **tier-MMR latent**: notional>50k(tier-1) 시 MMR 과소→레버 과대(현재 buffer가 10x 지배·정책 캡 10이 선행이라 non-binding) | quant S2 | accepted latent → **실 bracket 슬라이스 의무**(notional-tier 선택) | 주석 고정 |
| 5 | bracket usable version 잠금=tautology(실경로는 authority publish — I-4b) | quant S3 | accepted | I-4b 조립 테스트 의무 |
| 6 | dual-view 창(watch=latest vs reducer=current(wm)) | grok S3 | accepted | I-4b 단일 시점 전달로 해소 의무 |
| 7 | bracket 비보수·재구성 필드 왜곡·역행 publish·fee bounds | 양 렌즈 REFUTE 시도 | **REJECTED(전부 성립/방어)** | — |
| 8 | version 재스탬프 의미 소실·frac 미래 소비 | grok latent | 기록 | 후속 |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — I-4b 의무 목록]
- fee/bracket **런타임 co-injection 실경로 잠금**(조립 테스트)·`config_bracket_version` authority publish·rate_budget cooldown 신호 연결·dual-view 단일 시점 전달·reducer↔entry tick watermark 시퀀싱(coder latent 1)·interval 다이얼 소비.
- 실 per-tier bracket 슬라이스: notional-tier MMR 선택(#4).
- 페이퍼: bracket 수치·fee VIP 티어 실측.
