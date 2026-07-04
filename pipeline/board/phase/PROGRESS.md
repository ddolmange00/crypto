# Phase PROGRESS — 한눈에 진행도 (CRYPTO_PROJECT)

> 대표님 지시(2026-06-14): phase 기록을 3분류 — **PROGRESS(이 파일·한눈에)** / [DONE](DONE.md)(완료) / [DETAIL](DETAIL.md)(디테일).
> ⚠️ active phase 권위 SSOT 는 여전히 `pipeline/board/PHASE_STATUS.md`. 본 3파일은 *뷰/인덱스*(중복 SSOT 금지 — 가리킬 뿐).
> 갱신: 섹터/Phase 전환마다 이 보드 1줄 + DONE append + DETAIL 포인터.

## 지금 무엇을 하고 있나 (2026-06-19)
**활성 트랙 = 5컴포넌트 업그레이드 캠페인** (SSOT: [UPGRADE_MASTER_PLAN.md](../UPGRADE_MASTER_PLAN.md))
깨끗해진 7계층 뼈대 위에서 각 컴포넌트를 *자료조사+설계+구현*으로 하나씩 A→A' 업그레이드.
엔진별 상세 계획 = 각 `flow/<layer>/<pkg>.md`([flow/README](../../../flow/README.md) 인덱스, 2026-06-20 engine/→flow/ 이전). 본 phase = 전역 시퀀싱.

| 컴포넌트 | 상태 | 한 줄 (상세=엔진 README) |
|---|---|---|
| ① 시장분석 (Observe) | ✅ A→A' 완료 | 토대+A~E 슬라이스 완료. [flow/01_observe_market/structure.md](../../../flow/01_observe_market/structure.md) |
| ② 차트패턴 (Scenario) | ✅ C-1~C-6 완료 | 방향=setup SSOT, signal_quality/scenario_classifier 등. [flow/04_strategy/structure.md](../../../flow/04_strategy/structure.md) |
| **③ 지지저항 (Observe)** ← **활성** | 🔄 R-1~R-3 | ZoneStrength 배선·approach·forward검증(AUC0.49→R-4 필수). [flow/03_levels/structure.md](../../../flow/03_levels/structure.md) |
| ③ 지지/저항 | 🟢 성숙 | TF_STYLE_SR P0~P4 라이브 관측 → P5 cohort. (analysis 내) |
| ④ 진입발주 (Execution) | ⏳ 대기 | 6시나리오 S0/S1 검증완료. [engine/execute/execution](../../../engine/execute/execution/)·scenario·thesis |
| ⑤ 포지션관리 (Manage) | 🔴 빈칸 | 전용 설계 없음. [engine/manage/manage](../../../engine/manage/manage/) |
| ⑦ 학습 (Learning) | 🟡 부분 | Loop A 라이브, B/C 미가동. [engine/learn/review](../../../engine/learn/review/) |

**자율 빌드 루프**: 각 컴포넌트를 박사패널 2-pass 사이클(연구→구현→검수→보완→재검수)로 완성 후 다음.

## 관리체계 (2026-06-14 신설 — 3/3 ✅)
- ✅ 외부시스템 관리: [`ops/`](../../../ops/README.md) (대시보드·텔레그램 한눈에, 코드 비파괴 인덱싱)
- ✅ Phase 3분할: PROGRESS(이파일)/DONE/DETAIL (PHASE_STATUS=권위 SSOT 유지)
- ✅ 자료 분류: aibrain `knowledge/materials/MAT-###` + `_maps/Material-Index`(모듈/시스템별 Dataview) + `_material_template`(통제어휘). _inbox 2갈래(아이디어/자료) 흐름.

## 직전 완료 트랙 (참고 — 상세 DONE.md)
- **7계층 뼈대 정리 P1~P8+P7** (2026-06-19): bot.py 5740→1030줄, signal/analysis/execution 계층 분리,
  risk→execution 의존역전. byte-identical·회귀0·Codex S0/S1=0. 지도=[[ARCHITECTURE_MAP_2026-06-17]].
- **매매 재설계 R0~R6 / Phase 1.5 ThesisBuilder** (2026-06-14~): 뼈대 정리 + 5컴포넌트 캠페인으로 흡수·재편.
  잔여 결정(키스톤 D-conf 등)·미배선은 해당 컴포넌트(④진입/⑦학습) 업그레이드에서 처리.

## 다음 1~2 스텝
1. ① 시장분석 슬라이스 C (confluence 6그룹 Score 교체, codex_required) — 박사 2-pass 사이클.
2. 이어서 D(conviction 교체)·E(BTC anchor/ADX-Hurst/basis) → ② 차트패턴.
