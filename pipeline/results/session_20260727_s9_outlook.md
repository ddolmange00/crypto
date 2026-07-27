# 전담팀 S9 — PositionOutlook 산출·저널링 (계측 전용, 2026-07-27)

커밋 = S9 feat 커밋(직전 `984fd925` S8에 이어) · 봇 PID 69548 배포 · pytest **4955 passed** · 설계 = `DESIGN_POSITION_TEAM.md` §6

## [원인/목적]
owner "큰 그림을 계속 대충 그리면서 그 그림대로" — 관리 판단이 tick 불리언(`is_alive`)에 붕괴된 것의 측정 기반. S9 = 산출·저널·trough만(소비 = S10).

## [수정 내용]
- `manage/outlook.py` 신설 — `compose_position_outlook`: 7축(thesis/giveback/approach/progress/structure/regime/flow) present-only 재정규화, 가중 = 증거강도 티어(approach 1.0은 벨tick만/off-bell 0.4 — 측정 코호트 규율 §3-G), 전부 forward-reweight prior 정직 표기.
- service — 결정·directive·intent 확정 **후** 합성(거동 diff 0 구조 보장), charter 없으면 None(②→③ 선행조건), compose fail-soft.
- journal — `outlook_stage/conformance/revision` 3키(sparse·provenance) + 검증 · effect_store — `conformance_trough` durable 단조 MIN(`peak_favorable_price` 쌍둥이, DDL+마이그레이션 양쪽 SSOT) · app — prior revision은 기존 `latest_record_for_position` 판독 편승(신규 저장소 0), trough fold(composed-only·stale-frame 게이트·fail-soft).

## [검수 — 3채널 REFUTE(quant learning_loop 최중 + safety opus + grok)]
**S0 1건 적발·확정·즉시 봉합**(safety 적발→probe 확정→quant 합류): app fold가 `position.position_id`(속성 부재) 판독 → AttributeError가 except 핸들러 안에서 재발 → **chartered 포지션 전부의 보호 tick 중단**(kill-exit 포함). 앱 테스트 전부가 charter 없는 픽스처라 4953 green인 채 잠복(수제 픽스처 착시 재발 클래스). 봉합 = id SSOT(`_position_id`) + **소비 계약 테스트**(chartered `run_once` → position_errors=() ∧ trough 실착륙).

채택 봉합(전건 같은 슬라이스): giveback/proof 분모를 tick SSOT(`tick_giveback_cap_r/tick_proof_r` — ladder 반영)로 · room을 게이트 자신의 분자(`barrier_room_atr` 생산자 노출, mid/ATR — edge 기반 재유도는 밴드 반폭만큼 협착·밴드 내 역전) + 생산자 lock · no_evidence 0.0/stale-frame trough 오염 게이트 · vacuous monkeypatch(tuple 계약 + tick 생존 assert) · `_NO_STRUCTURE`(unusable book)를 −1이 아닌 결측 drop(자가캐치) · 죽은 가드 제거 · DDL/주석 정렬 · compose fail-soft+로거.

문서 lock(defer — S10 착수 시 판정): F6 approach 사분면 2개=측정된 0(유리 사분면 상시 뮤트 — 확장은 미측정 prior라 census 대상) · F8 revision 비단조(lineage 힌트로 정직 표기) · F9 trough는 저널로 재구성 불가(extremum SSOT vs sampled lineage 구분 명시) · tick당 write 1회 lock-계열 잔존.

기각(근거): lookahead(전 입력 watermark·closed-bar·prior PIT 계약 확인) · 거동 diff(소비자 grep 전수 0 + prior_revision 변주 lock) · provenance 분류(§S7 선례·실측 근거) · giveback 부호(peak≥fav 구조 보장) · 구조축 2³ 전수 오분류 0.

## [검증 결과]
pytest **4955 passed**(S9 lock 12 + 소비계약 + 생산자 lock). **라이브 probe**: 배포 후 5개 chartered 포지션 전부 `conformance_trough` 실착륙(−0.448~+0.248), fold/compose 에러 로그 0 — 생산자→소비자 배선 라이브 실동(§3-O).

## [남은 위험 요소]
S10(소비) 착수 전 판정 필요 3건은 위 문서 lock 참조. 효과(conformance의 예후 변별력)는 저널 코호트 축적 후 §7.4 AUC 관측으로.
