# 의자 트레이더 (Chair Trader) — 설계 문서 v0

- 작성: 2026-08-08
- 상태: **설계만** (미구현)
- 하드웨어 전제: HP OMEN Max 16 · RTX 5070 Ti Laptop (**VRAM ~12GB**) · RAM 32GB · 로컬 Ollama
- 이후 확장: 중고 데스크 **3090 24GB+** 로 동일 아키텍처 이식
- 관련 대화 맥락: 로컬 LLM · 개인 자동화 · 코인/주식 데이터 · 코드/전략은 사람이 제공

> 이 문서는 구현 스펙의 **권위 초안**이다.  
> V3 paper-shadow 주문 경로와 **직접 배선하지 않는다.**  
> 로컬 에이전트는 의견·저널·티켓만 생산하고, 실주문·리스크 최종권한은 기존 코드 게이트에 남긴다.

---

## 1. 목표

코드로 **데이터·전략·레벨·캘린더**를 제공한 뒤, 로컬 모델을 **의자에 앉힌 트레이더**처럼 운용한다.

| 목표 | 설명 |
|---|---|
| 판단 | 주기/이벤트로 시장 스냅샷을 보고 long/short/flat·관점 서술 |
| 능동 조사 | 필요할 때 툴로 뉴스·미장·경제지표·매물대 등 **추가 수집 요청** |
| 대화 창구 | 텔레그램/앱에서 “지금 관점? 왜?” 질문 → 동일 state/journal 로 답변 |
| 개선 루프 | “이 데이터 없음 / 이 전략 시나리오 이상” → **코드 요청 티켓** → 대표님+Claude가 패치 주입 |
| 비목표 | LLM 단독 실주문 · 사람 시선 24시간 복제 · 클라우드 없는 수익 보장 |

**역할 분담**

| 주체 | 역할 |
|---|---|
| 로컬 14B~(양자화 시 20B급 시험) | 현장 트레이더 · 설명 · 티켓 작성 |
| 대표님 | 우선순위 · 티켓 승인 · Claude 작업 지시 |
| Claude (fable 등) | 수집기·전략·시나리오·스키마 **실제 코딩** |
| 기존 Risk/Execute (V3 등) | 주문·사이징·킬 · LLM 우회 금지 |

---

## 2. 시스템 개요

```
┌─────────────────────────────────────────────────────────────┐
│                     Chair Trader Core                         │
│  state/current · journal · memory · tickets                   │
└───────────────┬─────────────────────────────┬─────────────────┘
                │                             │
        ┌───────▼───────┐             ┌───────▼───────┐
        │  Tick Loop    │             │  Chat Channel │
        │  정기/이벤트   │             │  TG / 웹앱    │
        │  판단+툴+티켓  │             │  관점·왜·수다  │
        └───────┬───────┘             └───────────────┘
                │
        ┌───────▼───────┐
        │  Tool Layer   │  allowlist only
        │  news/us/cal  │
        │  levels/fund  │
        └───────┬───────┘
                │
        ┌───────▼───────┐
        │  World State  │  코드가 SSOT (환각 금지 데이터)
        │  snapshot.json│
        │  strategy menu│
        └───────────────┘
```

**원칙**

1. **World는 코드가 진실** — 가격·레벨·캘린더는 LLM이 지어내지 않음  
2. **행동 메뉴는 유한 enum** — 자유 문장 주문 없음  
3. **툴은 allowlist** — 임의 전 인터넷 크롤 아님  
4. **합산·게이트는 가능하면 결정론 코드** — 멀티 의견 투표 등  
5. **VRAM 12GB → 모델 동시 상주 금지** — 순차 호출  

---

## 3. 구성요소

### 3.1 World State (`snapshot`)

코드 파이프가 유지. 에이전트 입력의 본체.

**최소 필드 (v0)**

```text
symbol, as_of, venue
price, ohlcv_summary (tf별 최근 N)
returns (1h/4h/24h)
funding, oi_change (해당 시)
levels: support/resist/POC 등 (levels SSOT 연동 시)
regime / session
calendar_next: [{name, when, importance}]
us_equity: {nq/es/vix 요약}   # 없으면 DATA_GAP 티켓 유도
news_bullets: [..]            # 캐시; stale이면 툴 재호출
position / risk_flags         # 있으면
strategy_menu: [{id, one_liner, constraints}]  # 우리가 제공한 후보
data_freshness: {field: age_sec}
```

### 3.2 Trader Tick Loop

상태머신:

```text
SLEEP
  → (timer | event | manual /think)
WAKE
  → LOAD_SNAPSHOT
  → (optional) PLAN_TOOLS   # need_news / need_us / …
  → RUN_TOOLS
  → DECIDE                  # enum + JSON
  → SELF_CHECK              # 티켓 생성 여부
  → PERSIST journal/state
  → NOTIFY (관점 변경 시)
  → SLEEP
```

**기본 주기 (오멘)**  
- 기본 15분 틱  
- 이벤트: 급변 ±X%, 레벨 터치, 캘린더 창 진입, 펀딩 이상  
- 장시간 풀로드 지양 (어댑터 + 절전 정책)

**Decide 출력 (스키마)**

```json
{
  "side": "long|short|flat",
  "confidence": 0.0,
  "horizon": "intraday|swing",
  "action": "HOLD|WATCH|ENTER_IDEA|EXIT_IDEA|NEED_DATA|DEFER",
  "invalidation": "…",
  "key_evidence": ["…"],
  "disqualifiers": ["…"],
  "tools_wanted": ["news|us_market|calendar|levels|funding"],
  "one_liner_view": "…"
}
```

`confidence` = **모델 자기확신(참고용)**. 보정된 승률로 취급하지 않음.

### 3.3 Tools (allowlist)

| tool | 역할 | 구현 주체 |
|---|---|---|
| `get_news` | 공개 RSS/헤드라인 캐시 | 코드 |
| `get_us_market` | 지수·VIX 등 요약 | 코드 |
| `get_calendar` | 경제지표 일정 | 코드 (사전 적재) |
| `get_levels` | 매물대/VPVR 등 | 코드 (SSOT) |
| `get_funding_oi` | 파생 요약 | 코드 |
| `list_strategies` | 전략 메뉴 | 코드 |
| `open_ticket` | 티켓 파일 write | 런타임 |

툴 실패 → journal + `TOOL_FAIL` 티켓 가능.

### 3.4 멀티 역할 (위원회) — 선택

12GB에서는 **동시 3모델 불가**. v0는 단일 페르소나.  
v1 옵션: **같은 모델·다른 시스템 프롬프트 순차**

1. Trend 해석  
2. Risk / 무효화  
3. Red-team 반대  

→ Python이 vote / weighted_vote / 충돌 시 FLAT.  
→ 최종 `OK|DENY|DEFER` 게이트(규칙 우선 + 선택적 LLM 심사).

### 3.5 State / Journal / Memory

```text
trader/
  state/current.json       # 최신 관점 (대화 빠른 경로)
  journal/YYYYMMDD.jsonl   # 틱 단위 감사 로그
  memory/notes.md          # 며칠 가설·실수
  memory/changelog.md      # 코드 패치 후 주입된 변경 알림
  requests/open/*.json     # 코드 요청 티켓
  requests/done/*.json
  config/tools.yaml
  config/persona.md
```

**journal 한 줄 예**

```json
{
  "id": "j_…",
  "as_of": "…",
  "snapshot_ref": "…",
  "tools_called": ["get_news"],
  "decision": { },
  "tickets": ["t_…"]
}
```

### 3.6 대화 창구 (Telegram / App)

같은 Core 공유.

| 명령 | 동작 |
|---|---|
| `/view` · 지금 관점 | `current.json` 포맷 응답 (LLM 생략 가능) |
| `/why` · 왜 | 최근 journal reasons |
| `/today` | 당일 타임라인 |
| `/news` | 뉴스 캐시 요약 |
| `/tickets` | open 티켓 목록 |
| `/think` | 수동 1틱 (옵션) |
| 자유 질문 | LLM + state/journal 컨텍스트 (없는 근거 금지) |

**푸시**  
관점 변경 · blocker 티켓 · 캘린더 창 · 툴 연속 실패.

보안: bot token env · **허용 chat_id만** · 시크릿/키 응답 금지 · 기본 읽기 전용.

### 3.7 코드 요청 티켓 (핵심 개선 루프)

로컬은 레포를 수정하지 않는다. **티켓만** 올린다.

| type | 의미 |
|---|---|
| `DATA_GAP` | 필요 정보가 월드/툴에 없음 |
| `TOOL_FAIL` | 툴 실패·빈약 |
| `STRATEGY_REVIEW` | 전략/시나리오 품질 문제 · 의심 지점 |
| `FEATURE_REQ` | 필드·파이프 추가 요청 |
| `PROMPT_OR_RULE` | 게이트/룰 개선 제안 |
| `BUG_SUSPECT` | 숫자·부호 이상 의심 |

**티켓 스키마**

```json
{
  "ticket_id": "…",
  "created_at": "…",
  "type": "DATA_GAP",
  "priority": "blocker|normal|nice",
  "symbol": "BTCUSDT",
  "related_journal_id": "j_…",
  "title": "…",
  "what_i_needed": "…",
  "what_i_had": ["…"],
  "what_failed_or_missing": "…",
  "impact_on_decision": "…",
  "requested_deliverable": "snapshot 필드/함수/리뷰 범위",
  "suggested_impl_hint": "선택",
  "strategy_review": {
    "strategy_id": "…",
    "scenario_id": "…",
    "symptom": "…",
    "suspected_cause": "…",
    "please_inspect": ["file_or_topic"]
  },
  "status": "open"
}
```

**루프**

```text
틱 SELF_CHECK → open 티켓 (+ TG 알림)
  → 대표님 저녁 선별
  → Claude 구현
  → done/ + memory/changelog.md
  → 다음 틱부터 새 월드 사용
```

스팸 방지: 동일 title 24h dedupe · 틱당 티켓 상한 · blocker 우선.

---

## 4. 프로세스 배치 (오멘)

```text
ollama serve
trader_loop.py          # 틱
telegram_bot.py        # 또는 동일 프로세스
(optional) dashboard.py  # Streamlit 관제
```

- 절전/덮개 닫기 정책 명시 (봇 생존)  
- 데스크 이관 시 Core 경로만 옮기면 UI·스키마 재사용  

---

## 5. V3 / 실거래 경계

| 허용 | 금지 |
|---|---|
| paper/shadow 의견 저널 | LLM → 실계좌 직접 주문 |
| 전략 메뉴 선택 제안 | kill/심볼 제한 우회 |
| 티켓으로 코드 개선 요청 | 미검증 확률을 사이징에 직결 |
| 개인 리서치 자동화 | 약관 위반 대량 우회 크롤 조장 |

CRYPTO_PROJECT 연동 시 목표 형태:

`Observe(코드) → Chair tick(opinion) → (기존) RiskGate → Execute(shadow)`

---

## 6. 구현 로드맵 (문서만 — 미착수)

| Phase | 산출 | 완료 조건 |
|---|---|---|
| **P0** | snapshot 스키마 + 더미 틱 + journal 파일 | CLI로 1틱 JSON 저장 |
| **P1** | Ollama decide + persona | 14B가 schema 준수 JSON |
| **P2** | tool 2개 (news, calendar) + NEED_DATA 재판단 | 툴 호출 로그 |
| **P3** | ticket open + TG `/view` `/why` `/tickets` | 폰에서 관점 질문 |
| **P4** | strategy_menu + STRATEGY_REVIEW 티켓 | 시나리오 불만 티켓 1건 샘플 |
| **P5** | 대시보드 구역 / 순차 위원회 | 선택 |
| **P6** | V3 opinion 포트 어댑터 (명시 후) | paper only |

---

## 7. 모델·VRAM 가이드 (오멘 12GB)

### 7.1 기본 권장

| 용도 | 시작점 |
|---|---|
| 메인 트레이더 | **14B Q4/Q5** dense (안정·속도 균형) |
| 코더 보조 (별도 세션) | coder 14B |
| 실험 | 아래 양자화·MoE 노트 참고 |

- 14B Q4 ≈ 가중치 8~10GB + KV → **12GB에 실사용 여유**  
- **동시 2×14B 불가**에 가깝다 → 순차  

### 7.2 양자화로 20B / 22B+ 급? (X·실사용 요약, 2026-08 조사)

트위터/X 실담을 요약하면 **“돌아간다”와 “트레이더 메인으로 쓸 만하다”는 별개**다.

| 패턴 | 요지 | 출처 감각 |
|---|---|---|
| **Dense 20B+ Q4** | 가중치만 ~11~15GB → 12GB에서 **KV 여유 거의 없음**; 컨텍스트 키우면 RAM 스필 | sub-20B Q4 ≈10–11GB + 캐시 경고 류 |
| **MoE (총 파라미터 큼, active 작음)** | 예: 30B–35B-A3B Q4, Qwen3.x-35B-A3B → **12GB+시스템RAM** 조합으로 돌린다는 보고 다수 | Nemotron cascade 30b-a3b, Qwen MoE 언급 |
| **극단 양자화 (Q2/IQ2/ternary/~2bit)** | 27B Bonsai/ternary, BTL Compact 등 **12GB 적재 인증** 글 있음 · 품질·툴콜 타격 가능 | Bonsai 27B, BTL-4 Compact ~10GB 파일 등 |
| **KV cache 양자화** | `q8_0`/`q4_0` KV로 장컨텍스트 확보 시도 · Ollama `OLLAMA_KV_CACHE_TYPE` 등 | llama.cpp/Ollama 플래그 논의 |
| **CPU 오프로드 / 레이어 샤딩** | “들어간다” 가능 · **속도 급락** (AirLLM 류는 가능≠usable 비판) | |
| **실사용 한 줄** | 12GB 메인: **14B full GPU** 가 무난 · 20B+는 **MoE·저비트·RAM 분담 실험** 티어 | |

**의자 트레이더 v0 정책**

1. 프로덕션 페르소나: **14B Q4_K 급, 전부 또는 거의 전부 GPU**  
2. 야간 실험 슬롯: MoE 20–35B-A3B / IQ 저비트 — **품질·JSON 스키마 준수·툴콜** 합격 시에만 승격  
3. “22B 돌아감” 글만 보고 메인 교체 금지 — **tok/s + schema valid rate + 환각 티켓** 로 게이트  
4. 데스크 3090 24GB 이후: dense 20–32B Q4/Q5 를 메인 후보로 재평가  

### 7.3 참고 포스트 (조사 시점 샘플, 링크는 포스트 ID)

- 12GB + 27B-class 장컨텍스트는 Q2/Q3/MoE/KV quant/partial offload 등 **튜닝 전쟁** (plug-and-play 아님)  
- RTX 3060 12GB + 64GB RAM 에서 32B급 Ollama 보고 (품질·속도 케이스별)  
- MoE Qwen 35B-A3B Q4 를 12GB에서 돌린다는 실사용 언급  
- Bonsai/ternary 27B Q2 + KV Q4 로 12GB·장컨텍스트 데모  
- BTL-4 Compact ~10GB 파일 · 12GB에서 64k KV 설정 보고  
- “possible ≠ usable” (느린 샤딩 비판)

> 시세·모델명은 빠르게 바뀜. **오멘 수령 후 `nvidia-smi` + 스키마 준수 벤치**가 SSOT.

---

## 8. 성공 기준 (v0 done)

1. 15분(또는 수동) 틱이 journal에 남음  
2. `/view` `/why` 가 current/journal 과 일치  
3. DATA_GAP 또는 STRATEGY_REVIEW 티켓이 파일+TG로 1회 이상 생성 가능  
4. 티켓만으로 Claude 작업 지시 가능 (재현 as_of·desired deliverable 포함)  
5. LLM 경로에 실주문·시크릿 없음  

---

## 9. 명시적 비범위 (이 문서)

- 구현 코드 · 의존성 설치  
- V3 `auto_trade` 런타임 배선 (별도 승인·phase)  
- 약관 위반 수집·우회 자동화 설계  
- 미성년·불법 deepfake 등  

---

## 10. 다음 액션 (구현 착수 시)

1. 이 문서 스키마로 `trader/` 디렉터리 스캐폴드  
2. Ollama 14B `decide` 프롬프트 freeze  
3. TG bot 읽기 전용 3명령  
4. 티켓 1종 end-to-end 샘플  

---

## 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-08-08 | v0 설계 작성 · X 양자화/12GB 실담 요약 반영 |
