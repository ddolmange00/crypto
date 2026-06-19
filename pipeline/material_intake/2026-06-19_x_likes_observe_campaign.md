# Material Intake — X likes (2026-06-19, Observe 캠페인 매핑)

## Source
- Date: 2026-06-19
- Source type: `private account feed` / `link collection`
- Source ref: `twitter likes ddolmange00 -n 40 --json` (read-only, own likes)
- User request: "오늘 좋아요한 글 체크 + 스크랩 자료 반영."
- Sensitivity: `private-preference / public-posts` — 원문덤프 미커밋, status-ID/공개URL·프로젝트 매핑만.

## Source Summary
- 좋아요 40건 마이닝. **선행 [2026-06-16_x_likes_idea_mining.md](2026-06-16_x_likes_idea_mining.md)(165건, MI-001~012)와 대조** —
  오늘분 다수는 동일 테마 연속(MI-003 TradingAgents debate / MI-004 uncorrelated strategies /
  MI-008 workflow / MI-009 token hygiene)이라 **재포착 금지**. 본 레코드는 **net-new + 현재 Observe A'
  캠페인에 직접 매핑되는 것만** 기록.
- ⚠️ 소셜 성과주장(PF·win·star·"free"·"$500K"·"most dangerous")은 전부 미검증 hype로 취급(0-A). 채택은
  *아키텍처/개념*만, 성과수치 아님. install/credential/.env/runtime 변경 없음(referenced≠installed).

## Project Relevance — 현재 캠페인 직접 연결
- 활성 작업 = **①시장분석(Observe) A→A'** ([MARKET_ANALYSIS_OBSERVE_REDESIGN.md](../improvements/MARKET_ANALYSIS_OBSERVE_REDESIGN.md)).
- **자기검증 신호**: 오늘 구현(effective_breadth.py, cross_engine √N_eff)이 선행 MI-004("uncorrelated
  strategies를 1급 학습지표로")의 실현. 좋아요 테마가 캠페인 방향과 수렴 = 방향 타당성 외부 교차확인.

## Extracted Ideas (net-new only)

| ID | Idea | Evidence (status-ID) | 캠페인 매핑 | Risk/Safety | Verification | Routing |
|---|---|---|---|---|---|---|
| MI-013 | **Dealer Gamma Exposure(GEX)를 G5 옵션 차원 업그레이드로** — 딜러 감마가 강제 매수/매도 레벨(자석/변동성 억제) 형성 | `2067...`(L1vsun, GEX/CBOE "where MM forced to buy/sell"). 설계 §2.2 G5=옵션(현재 max_pain_pin만). | Observe §6 G5: max-pain → **GEX 추가**. 크립토 GEX=Deribit 옵션 OI 기반(주식 CBOE 아님 — 예시 venue 일반화 금지, 0-ARCH). `engine/signal/setup_primitives.max_pain_pin_conditions` 인접 | 옵션데이터 가용성 확인 필요(Deribit 공개 OI=정책 허용 GET). 자석↔방향 혼동 금지(GEX=변동성 구조지 방향 veto 아님) | `max_pain_pin` 소비경로 + Deribit OI 필드 grep 후. /codex-quant(감마 부호·딜러 포지셔닝 가정) | **Phase defer → Observe 슬라이스 E(G5)** |
| MI-014 | **Overfit-detection을 Learning loop 정식 게이트로** — "1000 전략 중 999는 계좌를 비운다, 진짜 하나를 뽑는 방법(quant desk 수년 사용)" = walk-forward/CPCV/PBO/deflated-Sharpe | `2067...`(antpalkin), `2067...`(RohOnChain quant bible 류). | 우리 도리 *재확인*: "in-sample 자명우위 배제, forward/OOS cohort 전용"(설계 §7·eligibility_map gate). 컴포넌트 ⑦ 학습. 신규 아님=**기존 forward-IC 규율의 형식화**(deflated Sharpe/PBO 지표 추가) | 성과주장 무시. PBO=多시행 backtest 통계지 라이브 게이트 아님 — 우리는 forward shadow가 1차 | López de Prado PBO/CPCV 공식 확인 + `scripts/feature_ic_registry.py`·`build_eligibility_map.py` 와 정합 | **Phase defer → 컴포넌트 ⑦ 학습** (reinforce 기존 도리) |
| MI-015 | TimesFM 류 시계열 foundation model(zero-shot 예측) | `2067...`(TugserOkur/nicos_ai, Google TimesFM). | 외부 예측모델 = 우리 setup-주도/구조-기반 철학과 상충(블랙박스 방향예측). G1 추세 보조 가능성만 | 무검증 "zero-shot crypto" 주장. 의존성·추론비용·블랙박스 | — | **reject**(철학상충, 성과 미검증) |
| MI-016 | DevSpace "2x Codex limits"(ChatGPT웹↔로컬 MCP 터널) | `2067...`(LinearUncle/wshxnv). | [[project_codex_subscription_ending]](~06-23 종료)에 표면상 매력. 단 ngrok/Cloudflare 터널+로컬파일 CRUD를 공개노출 = **보안 vetting gate 8범주 직격** | 내network 천공·MCP 공개노출·로컬 fs 외부접근 = 高위험. AGENTS.md "paywall/login/tunnel bypass locked" | External MCP Vetting Gate(미통과 시 reject) | **defer-vet → 기본 reject 성향**(보안). 대안=Exa+deep-research 자급(이미 설치) |
| MI-017 | 워크플로/도리 위생(cc-thinking-skills 39모델, Karpathy 12 CLAUDE.md 규칙, headroom 컨텍스트압축, 40논문→리뷰) | `2067...`(tjboudreaux/sairahul1/midudev/ChrisSlacker). | 선행 MI-008/MI-009(R7 워크플로/토큰 위생) 연속. 본 repo 도리 이미 성숙(CLAUDE.md 0-A~0-G, deep-review, aibrain) | skill/hook bloat 금지(representative-example 도리) | 중복 always-load만 정리 | `already captured`(MI-008/009 연속) |
| MI-018 | 무료/로컬 LLM(MiniMax M3, Gemma4 Coder, nvidia, free-claude-code redirect) | `2067...`(jahooma/DataChaz/enoch4306 등). | ollama 무료 divergence 경로 이미 보유(codex_delegation §2.3). 신규 채택 불요 | redirect/무료주장=계정·데이터 위험. install 금지 | — | `reject`(기존 ollama 충분) |
| MI-019 | 스윙 셋업 차트 라이브러리(Qullamaggie 1200 setups, Denis Hamel swing study) | `2024...`(TheShortBear), `2067...`(Stnxbt). | 컴포넌트 ②차트패턴 참고자료(주식 스윙=TF/venue 일반화 주의). 진입 코어 안정 후 | 주식셋업→크립토 직이식 금지 | — | **Phase defer → 컴포넌트 ②** (참고) |

## Routing 요약
- **apply now**: 없음(전부 설계/defer — 현재 Observe 슬라이스 진행 중).
- **Phase defer**: MI-013(Observe-E G5 GEX), MI-014(⑦ 학습 PBO/deflated-Sharpe 형식화), MI-019(② 차트패턴).
- **reject**: MI-015(TimesFM 철학상충), MI-018(무료LLM 중복).
- **defer-vet(보안)**: MI-016(DevSpace 터널 — vetting gate, 기본 reject 성향).
- **already captured**: MI-017(MI-008/009 연속).

## 안전·정직
- install/MCP등록/credential/.env/runtime 변경 0. referenced만(성과주장 미검증).
- 실거래차단·killswitch·S0/S1 게이트·예시일반화(0-ARCH) 불변.
- Observe 캠페인 매핑 = 설계문서가 가리키는 슬롯(E/⑦/②)에 *defer*, 별도 IMP 남발 안 함(테마 클러스터).
