---
material: MAT-0003
title: X 좋아요 기반 프로젝트 아이디어 수집 (2026-06-16)
source_type: user_dump
origin: user
target_modules: [engine/decide/scenario, engine/decide/signal, engine/observe/regime, engine/risk/risk, engine/learning, infra/data]
target_systems: [system/aibrain]
classification: idea-source
derived_ideas: []
derived_backlog: []
status: classified
source_path: pipeline/material_intake/2026-06-16_x_likes_idea_mining.md
created: 2026-06-16
updated: 2026-06-16
---

# X 좋아요 기반 프로젝트 아이디어 수집

## 무엇인가
대표님 X 좋아요 165건에서 CRYPTO_PROJECT에 쓸 수 있는 아이디어를 추출한 자료. 공개 게시글이지만 "대표님이 무엇을 좋아요했는가"는 선호 정보라 원문 덤프는 커밋하지 않고, 프로젝트 적용 매핑만 남긴다.

## 타깃 매핑 — 어떤 모듈/시스템에 무엇
| 항목 | 타깃 모듈/시스템 | 적용 아이디어 | 비고 |
|---|---|---|---|
| 시장 메모리 판정 | `engine/observe/regime` · `engine/decide/scenario` · `engine/learning` | Ljung-Box/autocorrelation 같은 observe-only `market_memory_state`를 Thesis context로 넣고, trend/reversion 의견의 가중 근거로만 쓴다. | 현재 `rg` 기준 `Ljung`/autocorrelation 구현은 없음. 하드 게이트 금지. |
| 상태 전이 확률 | `engine/observe/regime` · `infra/data` | 기존 macro/regime transition journal 위에 next-state transition matrix를 계산해 Scenario/Thesis가 "현재 상태"뿐 아니라 "다음 상태 가능성"을 참고하게 한다. | `RegimeStateStore`와 `analyze_macro_regime_transitions.py`는 있음. Markov claim 수치는 무시. |
| 구조적 Bull/Bear debate | `engine/decide/scenario` · `engine/learning` | TradingAgents식 찬성/반대 구조를 ThesisBuilder/conviction 정직화에 의미론만 차용한다. | MAT-0001에 이미 포착. 이번 자료는 재확인 근거. |
| 전략 포트폴리오 상관/부드러움 | `engine/learning` · `engine/risk/risk` | 개별 엔진 성과뿐 아니라 엔진 간 상관, contribution, roughness를 학습 진단에 추가한다. | default-OFF 도구로 쓰면 안 됨. 의견 가중/진단으로만 시작. |
| Breakout 일반 필터 | `engine/decide/signal` · `engine/decide/scenario` | 게시글의 특정 전략을 복사하지 않고 `ThesisType.BREAKOUT` 공통 evidence로 "돌파 당시 실제 momentum/room 존재"를 모델링한다. | `SessionRangeBreakout`, SEQ, approach_character와 중복 확인 필요. |
| BTC/macro beta guard | `engine/risk/risk` · `engine/observe/regime` | 주식 인덱스 규칙 대신 BTC/macro risk collapse를 alt 신규진입/수익권 관리 리뷰 컨텍스트로 쓴다. | 이미 macro regime·BTC alignment 일부 보유. 청산 강제는 별도 검증 필요. |
| 동적 워크플로 라우팅 | `system/aibrain` | long-running, parallel, adversarial, generate/filter, loop-until-done 작업에서만 workflow harness를 쓰는 트리거를 정리한다. | `deep-review.js`는 이미 있음. 과사용 금지. |
| 토큰/스킬 위생 | `system/aibrain` | 항상 로드되는 지침·hook·skill을 정기 감사해 실제 쓰는 것만 남긴다. | AB-0014와 연결. 무분별한 스킬 삭제 금지. |

## 차용 가능/금지 (정직)
- 가능:
  - 게시글을 "아이디어 샘플"로만 사용하고, 공통 계약/Thesis/observe feature로 일반화한다.
  - 현재 코드에 없는 축은 observe-only 자료 생산자로 시작한다.
  - 기존 MAT-0001/ThesisBuilder/ThesisType/RegimeStateStore/deep-review를 재사용한다.
- 금지(정책/도메인 밖):
  - X 게시글 성과 수치, PF, win rate, 수익 스크린샷을 검증 증거로 쓰기.
  - 예시 전략명을 env 토글/별도 order path로 구현하기.
  - Polymarket, prediction market, stock-side, or external credential workflow를 현 crypto bot에 섞기.
  - memory/hook/daemon/cookie 도구를 별도 vetting 없이 설치하기.

## 관련
- 원천: `pipeline/material_intake/2026-06-16_x_likes_idea_mining.md`
- 기존 관련 자료: `aibrain/knowledge/materials/MAT-0001_github_crypto_repos_2026-06-14.md`
- 파생: 없음. 이번 세션은 자료 분류까지만 수행.
