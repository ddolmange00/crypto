---
type: design
status: active
updated: 2026-07-09
component: levels
tags: [crypto, levels, plan]
---

# 03_levels — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).

## 개편 슬라이스
1. **SSOT 수렴** — 손절 로직 24파일·익절 17파일·전고저 8곳 → levels 10개로 통합, 소비처 전부 참조로 리팩터.
2. **중복 제거** — `key_levels._detect_swings` ↔ `sr_levels._raw_swing_levels` 단일화.
3. **style별 분기** — squeeze fee_floor·min_sl_distance style-blind → 단타/스윙 분리(진입 0건 scalp squeeze 근본 대응).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `observe/analysis/SR_ALGORITHM_REDESIGN.md` — 2단 클러스터 + 역할분류(chain-merge 버그 수정).
- `observe/analysis/SR_OBSERVE_REDESIGN.md` — ZoneStrength 배선 + forward 검증 + family 확장.
- `observe/analysis/CONFLUENCE_ZONE_DESIGN.md` — geometry + hold/break bias 2레이어.

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** 좌표 계산 SSOT 정합(1-e 일원화 커밋 7c06ac8) — 이번 감사 신규 결함 0.
- **배정**: P4 백테 패리티에서 sr_levels/zone 좌표 함수를 시뮬레이터가 **그대로 재사용**(재구현 금지 — 이원화는 데이터 소스 분기에서 온다, §7-8③). style별 squeeze/min_sl 분기 슬라이스는 07 EV Stage-2 와 연동 유지.
- **모델 티어**: P4 참여 시 Opus.

## 관측 피처 후보 — 유튜브 folklore 이중검증 잔여 (2026-07-09, observe-only)

> 출처 = 불장단타왕(YouTube) 매매기법 조사. **지식 = aibrain `domains/invest/crypto/research/traders_crypto.md §1-12`, 아이디어 큐 = `pipeline/IDEAS.md` IDEA-불장단타왕.** 내부 실코드 대조(researcher ×3) + 외부 이론 REFUTE(Grok 라이브웹) 이중트랙 완료 — **유튜버 3규칙 원형은 전부 기각**(각도=folklore·VWMA100 하드룰=folklore·저변동 배율↓=Moreira-Muir 학술 역행). 증거 있는 잔여 2개만 **observe-only 후보**로 등재(하드게이트 금지·Stage-2 코호트 net-R 후에만 결정경로 연결).

1. **`prior_touch_count`** (레벨 사전 터치 횟수) — S/R 존이 진입 전 몇 번 터치됐나. Grok: touch-count는 weak~moderate 학술 근거(Osler). 현재 미계산(researcher 확인). 통합점 = S/R 존 산출부(`sr_levels`/`zone_score`)에 카운트 필드 추가, `approach_character` 소비 라인과 병렬 관측. ⚠️ 유튜버 "기하 접근각도(candle_slope−ma_slope)"는 **기각**(스케일 의존 서사) — 속도(velocity) 축은 `approach_character.py`가 이미 보유하므로 신규 각도 피처 안 만듦.
2. **`dist_session_vwap`** (세션 VWAP 거리, 일반 관측 지표) — Grok: TP 앵커 1순위 후보는 롤링 VWMA100 아닌 **session/anchored VWAP**(기관 벤치마크). 우리는 VWAP를 2개 역추세 엔진(`vwap_band_reversion`·`vwap_reclaim`)에서만 TP앵커로 쓰고 **일반 관측 지표로는 미노출**. 통합점 = `engine/observe/analysis/vwap.py`(이미 존재) → 02_observe_symbol 상태벡터에 `dist_session_vwap` 노출. ⚠️ 코인 24h anchor 정의(UTC00 vs NY vs Asia) = 곧 전략 정의 → **암묵 이식 금지, anchor는 명시 실험**. VWMA100 강제 1차익절 = **기각**.

- **기각 기록(재조사 방지)**: ①MA 기하 접근각도 = folklore(velocity는 approach_character 기보유) ②VWMA100 무조건 1차익절 = folklore(session VWAP이 표준·2엔진 기보유) ③저변동 배율↓ = 우리 Moreira-Muir vol-targeting 설계 역행 + "한방청산"은 `liquidation_gate` 기방어 → **채택 안 함**(session_20260709 근거).
