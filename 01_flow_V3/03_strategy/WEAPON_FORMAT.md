# 전략(무기) 파일 표준 양식 — SSOT (2026-08-02 확정)

> 대표님 지시: "전략 파일 양식같은 것도 미리 정해두면 좋겠다." — roster 재구성·전략 양산 전에
> 규격 고정. 이 문서는 **실코드 계약의 거울**이다(계약 본체 = 코드): 아래 file:line 이 검증 SSOT
> 이며, 양식을 어기면 부팅이 거부된다(fail-closed — 조용한 부분 탑재 없음).

## 1. 폴더 구조 — 1전략 = 1폴더 = 5파일

```
00_auto_trade/src/auto_trade/weapons/<strategy_id>/
├── __init__.py       # 비워둔다 (패키지 마커)
├── manifest.py       # SPEC(StrategySpec) + WEAPON(WeaponManifest) — 조립 진입점
├── detectors.py      # closed-bar 증거 탐지기 → Detection 산출
├── blueprint.py      # 시나리오 도면(진입 밴드·SL·TP 기하 + 트리거·무효화 선언)
└── evaluators.py     # TRIGGER_EVALUATORS · INVALIDATION_EVALUATORS 등록 dict
```

- **발견 규칙**(`app/composition.py:75-100`): `weapons/` 하위의 파이썬 패키지 중
  `manifest.py`에 `WEAPON: WeaponManifest`가 있는 것만 무기다. `WEAPON`이 없거나 타입이
  다르면 **부팅 실패**(WeaponAssemblyError — 무시가 아니라 거부).
- 무기 간 상호 import 금지(불변식 7 — 무기는 서로 모른다). 공용 로직이 필요하면
  `strategy/` 공통 계층으로 승격한다.

## 2. manifest.py — 두 심볼이 계약의 전부

```python
SPEC = StrategySpec(...)      # 전략 신원·요구사항 선언
WEAPON = WeaponManifest(      # 조립 계약 (여덟 불변식 검증 대상)
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(<Detector 인스턴스>, ...),
    blueprint=<ScenarioBlueprint 인스턴스>,
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)
```

### StrategySpec 필수 필드 (`strategy/spec.py:91-133` — 전부 fail-closed 검증)

| 필드 | 규격 | 비고 |
|---|---|---|
| `strategy_id` | `<계열><번호>_<서술>_<style>` (예: `RF6_lsr_flat_funding_scalp`) | 폴더명과 동일. 정규화 필수 |
| `label` | 영문 한 줄 요약 | desk 한글명은 §5 해설이 담당 |
| `family` | 계열 슬러그 (예: `positioning_fade`) | desk `_FAMILY_KR` 사전에 한글 추가 |
| `style` | `scalp` / `day` / `swing` | 관리(08) 스타일 정책과 결합 — 라벨-엔진 불일치 금지(§3-J) |
| `detector_ids` | 비어있으면 안 됨, 중복 금지 | detectors.py 의 detector_id 와 1:1 |
| `blueprint_id` | blueprint 버전 포함 (예: `..._V1`) | 도면 개정 시 버전 올림 |
| `required_evidence` | `EvidenceGroup` 비공집합 | 미충족 프레임은 abstain (거짓 발화 방지) |
| `state` | `ACTIVE` / 비활성(+`disabled_reason`) | 비활성도 로스터에 남는다(사유 표시) |
| `parameters` | **모든 튜닝 수치를 여기 선언** | 코드 본문 하드코딩 금지(0-A). `parameter(context, key, default, lower, upper)`로 소비 — 백테스트 `parameter_overrides` 축과 연결 |
| `supported_sides` / `allowed_regimes` | 비공집합 | regime 밖 프레임은 abstain |
| `field_requirements` / `candle_requirements` | 소비하는 필드·TF 전부 선언 | 선언 없이 몰래 읽기 금지 — 게이트가 presence·신선도를 대신 증명해준다 |

### 여덟 불변식 (`strategy/manifest.py` — 부팅 시 전수 검증)

①타입·신원 정합(SPEC/blueprint/strategy_id) ②detector↔spec detector_ids 1:1
③detector마다 트리거 evaluator 존재 ④무효화 evaluator 등록 정합 ⑤anchor kind 유효
⑥blueprint↔spec 1:1(bijection) ⑦무기 간 import 격리 ⑧arsenal 비공집합·중복 금지.

## 3. 행동 계약 (detectors/blueprint/evaluators가 지켜야 하는 것)

- **closed-bar만**: 진행 중 봉 값 소비 금지(lookahead = S0). 입력은 `_gated_field_value` 류
  요구사항-게이트 통과 필드만.
- **전략은 의견 생산자**: 산출 = `StrategyOpinion`(등급 의견)이지 주문이 아니다. 주문 경로는
  항상 `01→…→06 리스크→07 실행` 단일 경로.
- **오버레이 차단은 detector 소유**: `_BLOCKED_OVERLAYS`를 전략이 선언하고 스스로 abstain.
  진입 레인은 블랭킷 거부하지 않는다(2026-07-21 확정).
- **트리거 대기(`max_wait_seconds`) 설계 주의 — 2026-08-02 병목 교훈**: 대기 900s(1봉)짜리
  전략은 라이브 30s 관측 케이던스 전제다. 백테스트 step(표준 5m)에서 관측 기회가
  `max_wait_seconds / step` 회뿐임을 확인하고, 최소 step의 3배 이상을 권장. 1봉 대기가
  전략 본질이면 그 사실을 blueprint 주석에 남긴다(성적표의 낮은 진입 빈도를 결함으로
  오독하지 않게).

## 4. 백테스트 번들 양식 — bundle.json (전략·시나리오·관리 한 세트)

Replay Lab "폴더 추가 → 인식" 흐름의 교환 형식. 실체 = `replay/bundle.py:27`
`StrategyBundle`(+`manage/playbook.py` `ManagementPlaybook`) — JSON 은 그 직렬화다.

```json
{
  "bundle_id": "A-pullback-tight-tp-v3",
  "strategy_id": "A_pullback_swing",
  "notes": "TP1 앞당김 실험 — 2026-08-02",
  "parameter_overrides": {"a_pullback_zone_tolerance": 0.002},
  "playbook": {
    "playbook_id": "partial-1r-be",
    "steps": [
      {"action": "partial_exit", "trigger_r": 1.0, "fraction": 0.3},
      {"action": "move_stop",    "trigger_r": 1.5, "stop_to_r": 0.0}
    ]
  }
}
```

> 로더 = `replay/bundle.py` `load_bundle_file(path)` / `bundle_from_document(doc)` —
> 모르는 키·잘못된 타입은 자리와 함께 크게 거절(조용한 기본값 금지), 값 검증(오름차순·
> fraction 합·no-retreat·유한 숫자)은 실물 `__post_init__` 소유. `action` 은 enum 값
> (`partial_exit`/`move_stop`) — 대소문자는 관용 수용. 번들 파일 표준 위치 =
> `data/replay/bundles/<이름>.json` (desk Replay Lab 이 이 폴더를 스캔).

- `parameter_overrides` 키는 SPEC `parameters`에 **이미 선언된 키만** 유한 숫자로
  (`bundle.py:38-45` 검증). 미배선 축이 남아 있으면 런이 거부된다(ReplayRefused —
  거짓 digest 성적표 방지, `driver.py`).
- `playbook.steps`는 trigger_r 오름차순·fraction 합<1·no-retreat(`playbook.py` 검증).
- 번들 digest = (bundle_id, strategy_id, playbook, overrides) 해시 → run_id 입력
  결정론의 한 축. **같은 번들 = 같은 성적**(byte-identical 실측 계약).

## 5. 한글 해설 — `scripts/ops/weapon_briefs.json` (desk 전략 카드 소비)

전략 추가 시 같은 커밋에서 5필드 한글 해설을 함께 넣는다(실코드 논지에서 추출 — 마케팅 문구 금지):

```json
"<strategy_id>": {
  "why":          "만든 이유 — 어떤 시장 비효율을 먹는가",
  "entry":        "진입 — 어떤 봉·필드 조건에서 어느 좌표로",
  "invalidation": "무효화·손절 — 논지가 깨지는 조건",
  "target":       "타깃 — TP 좌표의 근거",
  "params":       "핵심 파라미터 — 이름=값 (SPEC parameters 와 일치)"
}
```

## 6. 자동 기록 (전략 파일을 바꾸면 따라오는 것 — 배선 완료 2026-08-02)

- **소스 스냅샷**: 배치 성적표가 돌 때마다 `data/replay/batches/strategy_snapshots/`에
  그 시점 소스 tar.gz(sha256, 내용 결정론)가 저장된다 — "어떤 코드의 성적인지" 영구 고정.
- **변천사 원장**: `data/replay/strategy_history/<id>.jsonl`에 코드 해시·데이터셋·성적
  요약이 누적 — desk 전략 카드 "변천사" 섹션이 표시. 파일을 수정하면 다음 배치에서
  새 해시 행이 자동으로 쌓인다(수동 기록 불필요).

## 7-b. 금지 지표·좌표 (기각 근거 확보 — 재발명 금지, 2026-08-03 등재)

> 근거 SSOT = [ADVANCED_INDICATORS_RESEARCH.md](ADVANCED_INDICATORS_RESEARCH.md)(2026-08-02 전면 조사 —
> 논문 50여 편 대조, 대표님 2026-08-03 "진행" 판정). 아래를 전략·시나리오·SL/TP 앵커·게이트 제안에
> 쓰지 않는다. 미래 세션에서 제안이 나오면 **이 표가 기각 근거**다(검수 렌즈 `banned_indicators` 연동).

| 금지 | 기각 근거 (출처) |
|---|---|
| 피보나치 되돌림/확장을 SL/TP·진입 앵커로 | Batchelor-Ramyar 2006(랜덤 대비 무차이·"과학적 근거 결여") · Tsinaslanidis 2021 ESWA(존 차이 없음·B&H 미달·존 폭 인공물). 좌표 후보는 라운드넘버+VPVR이 우월 |
| 킬존(런던/NY 세션) 하드게이트 | 변동성·거래량 상승은 실증이나 **수익은 킬존 밖 22-23 UTC에 몰림**(Quantpedia, Gemini 6.3y) — 변동성≠엣지. 시간대는 관측 피처로만 |
| 볼린저 스퀴즈 방향 추종 | 720만 테스트 유의 0 · Fang 2017 감쇠. 스퀴즈는 변동성 플래그로만 |
| 요일 방향규칙 | 소멸·컷오프 아티팩트(일요일 23시 1시간 집중, intraday FE 통제 시 소멸) |
| ICT Inducement · OTE(0.62-0.79) | Inducement=정의 불가 · OTE 0.705=도출 근거 없음. 실질=range position 정규화(%B와 동일 정보) — 검증된 연속 변수로 대체 |

**공통 함정 4(전략 구현 착수 게이트에 복사)**: ①스윙/피벗은 `t+R` 확정 — `confirmed_at` 없이 쓰면
룩어헤드 S0 ②developing VP/미마감 봉 값은 판단 입력 금지(확정치만) ③정의 이본(wick vs close 미티게이션,
VA 확장 등)은 config 사전 고정 — 사후 선택 = 원하는 결론 제조 ④바운스율 검증엔 placebo 레벨 대조 최소 요건.

## 7. 신규 전략 체크리스트 (완료 정의)

1. 폴더 5파일 + SPEC/WEAPON — `PYTHONPATH=00_auto_trade/src python3 -c
   "from auto_trade.app.composition import assemble_weapons; assemble_weapons()"` 통과
   (여덟 불변식 전수).
2. `pytest -q tests/auto_trade` PASS.
3. `weapon_briefs.json` 5필드 한글 해설 + desk `_WEAPON_KR`/`_FAMILY_KR` 사전 등록.
4. 백테스트 1회: `python3 -m auto_trade.replay.batch --dataset <ds> --strategies <id>`
   → 성적·스냅샷·변천사 자동 기록 확인.
5. review_priority 해당 시(detector가 sizing/exit 인접) 2렌즈 검수.
