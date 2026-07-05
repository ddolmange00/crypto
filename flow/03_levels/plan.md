---
type: design
status: active
updated: 2026-07-05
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
