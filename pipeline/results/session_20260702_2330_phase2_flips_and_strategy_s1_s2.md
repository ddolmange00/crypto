# 세션 결과 — 2차 플래그 전환 + 전략층 S1·S2 구현 (2026-07-02 심야)

> 대표님 지시: ①"코드 플래그도 판정 나오면 default on으로 싹 전환" ②"엔진-발화 vs 전략-발화 구분 설계"
> ③"2차 전환 끝나면 전략층 S1부터 구현 시작". 설계 SSOT = flow/STRATEGY_LAYER_DESIGN.md(§1.5 발화 3모드 추가).

## 1. default-OFF 정책 잔재 청산 (지침+코드 전면)

- **지침 위반 24건 수정 완료**(별도 감사 → 수정 에이전트): 살아있는 backlog 규범 6 + 설계문서 좀비 규율 12
  + 검증후켜기/stale 5 + 메모리 1. ⭐CLAUDE.md 뉴스 플래그 `=0` 오기재(실코드 ON) 등 사실오류 정정.
  잔존 observe-first = 전부 historical 표기만.
- **1차 전환 12종**(정렬형 5 + 활성화 7) + **2차 전환 4종**: EXIT_VOL_CHANDELIER·PARTIAL(R9 보류를
  대표님 지시로 해제), ENGINE_PARAMS(파일 부재=no-op 안전), **MAXHOLD_LENGTHEN은 '녹여넣기'로 완성 후 ON** —
  Codex S2 선결조건인 min(엔진캡, vol_adjusted) 합성을 `apply_vol_state_to_max_hold(lengthen_cap=)`로 구현,
  position_monitor가 native+ATS엔진캡을 전달, 캡 미상=연장 금지(fail-conservative). 스모크: 240→min(300,260)=260 ✓.
- **전환 제외 확정**: MTF_SWING(엔진 미배선 — S2-b 녹여넣기 대상)·AINC_UNIVERSE_LLM(호출자 0 — 삭제 후보)·
  정당 opt-in 17종(켜면 역효과: DRY_RUN=실행정지, ALLOW_LOOSEN=한도완화, LEG2_FIXED_FALLBACK=0-A 위반,
  VOL_TARGET_SIZE_UP=Q1 안전결함 선결 등). 원장 = ENV_FLAGS_HISTORY.md 1·2차 항목.
- 테스트 낙진: default 단언 개명 + explicit-off(env=0) rollback 경로 보존(assert 약화 0) — 수리 에이전트
  + 리드 2차분 직접 수리.

## 2. 전략층 구현 (S1 + S2)

- **S1 `config/strategies.py`**: StrategySpec(엔진셋·RegimeCond·EntryCond·SizingCond·ManageCond·FireCond(k_of_n)·
  state=ACTIVE 기본·priority·catchall) + 전략A(순국면 눌림목 스윙)/B(추세초입 breakout-retest)/Z(fade 정비중)/
  R(탐사 catchall, scout_only) + 조회 헬퍼 + validate_registry. 엔진 어휘 = 논리명(로스터 53종 대조).
- **S2 (태깅 배선 — 행동 불변)**: `resolve_signal_owner()`(§1.5 E/R-fire 판정) → engine_profile carry 태깅 →
  ZoneScenario 계약 확장(strategy_id·fire_mode 옵셔널 — 구 레코드 하위호환) → scenario_queue 레코드 영속.
  이제 모든 신규 시나리오에 소유 전략이 찍힌다. 사이징/게이트 주입은 S4(의도적 분리 — S2는 parity).
- 테스트: tests/test_strategy_registry.py 10종(무결성·로스터정합·breakout 사본≡원본·default=ACTIVE 도리·
  정비 제외·priority 소유권·catchall 유일·E/R 판정·계약 보존/하위호환).

## 3. 검증

- **전체 pytest 전건 PASS(EXIT=0)** — 2차 전환 후 1회 + S2 배선 후 1회(연속 그린).
- lengthen 합성 스모크 5케이스 전부 기대값 일치. py_compile 전건 OK.

## 4. 다음 슬라이스

- **S3 regime_condition 소비** — 첫 *행동 변화* 슬라이스(전략A alignment=역국면 dip 차단 = HARD_SL −49.5R 직격,
  TrendPhase S2 소비와 합류). review_priority → /deep-review(order-path) + /indie-review + 2-lens 검수.
- S4 주입(사이징/게이트) → S5 rollup by_strategy → S6 정비 lifecycle 영속 → S7 S-fire 합성.
- 잔여: AINC_UNIVERSE_LLM 삭제 결정, MTF_SWING 녹여넣기(스윙게이트 S2-b), 봇 재가동 시 enqueue 사유 분포 수확.
