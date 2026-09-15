# AI Tribe OS v1 — 설계 보고서

> 작성일: 2026-06-02  
> 현재 코드베이스 실측 기반. 추정 없음.

---

## 1. 한 줄 정의

> **사용자가 "ATR 기반 동적 SL 구현해"를 입력하면,  
> AI 부족이 퀘스트를 받아 탐험·제작·검증·배포하는 과정을 실시간 RTS처럼 관전한다.**

단순 대시보드가 아니라 **AI Agent RTS + 프로젝트 관제 시스템**.  
토큰 0 — 하네스 transcript JSONL을 읽어 상태를 계산, 별도 AI 호출 없음.

---

## 2. 현재 시스템 실측 (근거)

| 항목 | 실측값 |
|---|---|
| 세션 수 | 33개 (`~/.claude/projects/-Users-ljm-CRYPTO-PROJECT/*.jsonl`) |
| 최대 세션 크기 | 18.9 MB |
| 퀘스트 추출 가능성 | 세션별 첫 user 텍스트 메시지로 추출 가능 (단, 일부 세션은 없음) |
| 현재 주요 툴 | Bash(20) · Read(17) · Edit(16) · mcp__codex · Write |
| 에이전트 프레임 | claude 4 / codex 6 / researcher 5 / qa 6 / review 6 / deploy 6 |
| 서버 포트 | 8787, 1.5s 폴링 |

---

## 3. 세계관 구조

```
┌─────────────────── AI Tribe Village ───────────────────┐
│                                                         │
│  🌲 탐험 캠프          🔥 모닥불          ⚒️ 대장간   │
│  (Researcher)         [Quest Board]      (Codex)        │
│                                                         │
│  📜 부족장 천막                          🔍 추적소     │
│  (Claude)                               (QA)           │
│                                                         │
│  👴 장로의 집                           🚪 출정 게이트│
│  (Review)                               (Deploy)        │
└─────────────────────────────────────────────────────────┘
```

**건물 = 에이전트의 홈베이스.** 작업 중이면 건물에 불이 켜지고, 에이전트가 건물 ↔ 모닥불 ↔ 다른 건물을 걸어다님.

---

## 4. 퀘스트 시스템

### 4.1 퀘스트 생성

```
사용자 입력 ("ATR 기반 동적 SL 구현해")
    ↓
transcript 첫 user 메시지 → Quest 객체
    ↓
모닥불 위 📜 Quest Scroll 스폰 (3초간 애니메이션)
    ↓
Claude가 모닥불로 걸어와 집음
```

**Quest 객체 구조:**
```json
{
  "id": "baf7dc2c",
  "title": "ATR 기반 동적 SL 구현",
  "full": "ATR 기반 동적 손절매 로직을 구현하고 백테스트를 추가해줘",
  "started": "14:23:11",
  "elapsed": "00:18:42",
  "status": "in_progress"
}
```

### 4.2 퀘스트 = 세션

세션 1개 = 퀘스트 1개.  
현재 33개 세션 = 33개의 완료/진행 중 퀘스트.  
**퀘스트 보드(오른쪽 패널)**에 최근 5개를 표시.

---

## 5. 핵심 게임 요소

### 5.1 파일 = 아이템 (📜)

```
transcript에서 file_path 추출
    ↓
"risk_engine.py" → 📜 아이템 생성
    ↓
Research가 획득 → Codex로 이동 → 강화 → QA로 이동 → 검증
    ↓
아이템이 에이전트 사이를 물리적으로 날아다님 (포물선 애니)
```

**아이템 등급 (편집 횟수 기반):**
| 편집 횟수 | 등급 | 색상 |
|---|---|---|
| 1~2 | ⬜ 일반 | 흰색 |
| 3~5 | 🟦 희귀 | 파란색 |
| 6~9 | 🟪 영웅 | 보라색 |
| 10+ | 🟨 전설 | 금색 |

### 5.2 버그 = 몬스터 (🐛)

```
transcript에서 "Error", "FAILED", "Exception", "pytest" 실패 감지
    ↓
버그 몬스터 스폰 (QA 추적소 주변)
    ↓
QA가 추적 → Codex 호출 → 처치 → 사라짐
```

**버그 심각도:**
| 패턴 | 등급 | 아이콘 |
|---|---|---|
| Warning | S | 🐛 작은 벌레 |
| AssertionError, KeyError | A | 🐍 뱀 |
| SystemExit, Critical | S+ | 👹 보스 |

**버그 감지 소스:**
- `reports/trade_journal.jsonl` — 봇 런타임 에러
- transcript의 `pytest` Bash 명령 → 실패 패턴
- transcript의 `Bash` 결과 중 `Error:` 포함 라인

### 5.3 에이전트 상태 머신

```
Idle → Walk → Work → Carry → Celebrate → Idle
```

| 상태 | 트리거 | 머리 위 아이콘 | 애니 |
|---|---|---|---|
| **Idle** | 활동 없음 | (없음) | 4프레임 대기 |
| **Walk** | 목적지 이동 중 | 🧭 | 6프레임 걷기 |
| **Work** | Bash/Edit/Write 실행 중 | ⚒️ 🧪 📜 (역할별) | 4프레임 작업 |
| **Carry** | 파일 아이템 들고 이동 | 📜 | 4프레임 운반 |
| **Celebrate** | 완료 이벤트 | ✨ | 4프레임 환호 |

### 5.4 이동 시스템

현재: 고정 좌표.  
변경: **목적지 큐(queue) 기반 이동.**

```javascript
// 에이전트별 목적지 큐
agent.queue = [
  {x: campfire.x, y: campfire.y, action: "pickup_quest"},
  {x: codex.home.x, y: codex.home.y, action: "deliver_file"},
  {x: home.x, y: home.y, action: "idle"}
]
// 200ms마다 현재 pos → 목적지로 lerp(선형 보간)
// 이동 방향에 따라 스프라이트 x축 반전
```

---

## 6. 세션별 퀘스트 구분 시스템

### 6.1 현재 문제

여러 세션이 동시에 열리면 어느 세션이 지금 작업 중인지 불명확.  
화면이 "가장 최신 transcript"만 보여줌.

### 6.2 해결 설계: 퀘스트 패널

```
┌─ ACTIVE QUEST ─────────────────────┐
│ 🔥 ATR 기반 동적 SL 구현           │
│    세션: baf7dc2c  경과: 00:46:21  │
│    진행: ████████░░ 78%             │
├─ COMPLETED QUESTS ─────────────────┤
│ ✅ TP1 대시보드 가격 버그 수정      │  ← 9aecd3c0
│ ✅ 코인봇 시각화 구현               │  ← 이번 세션
│ ✅ Phase B Kelly Sizing 적용        │  ← 과거 세션
└─────────────────────────────────────┘
```

### 6.3 구현 방식

```python
def list_quests() -> list[dict]:
    """전체 세션을 퀘스트 목록으로 변환."""
    quests = []
    for fpath in sorted(TRANSCRIPT_DIR.glob("*.jsonl"),
                        key=lambda f: f.stat().st_mtime, reverse=True)[:20]:
        # 첫 user 메시지 = 퀘스트 타이틀
        title = extract_first_user_msg(fpath)
        if not title:
            continue
        # 세션 상태 = 마지막 활동 기준
        last_active = get_last_activity_ts(fpath)
        elapsed = now - last_active
        status = "active" if elapsed < 120 else "completed"
        quests.append({
            "id": fpath.stem[:8],
            "title": title[:50],
            "status": status,
            "elapsed": fmt_elapsed(elapsed),
            "size_mb": fpath.stat().st_size / 1024 / 1024
        })
    return quests
```

### 6.4 세션 전환 UX

```
퀘스트 패널에서 과거 퀘스트 클릭
    ↓
해당 세션 transcript로 전환
    ↓
마을이 그 세션의 작업 기록 재생
    ↓
"이 퀘스트에서 누가 뭘 했는지" 리플레이 가능
```

---

## 7. 기술 아키텍처 (MVP)

```
viz/
├── server.py          ← 현재 존재. 확장 필요
│   ├── build_state()  ← 에이전트 상태 (현재)
│   ├── build_quests() ← 퀘스트 목록 (신규)
│   ├── build_items()  ← 파일 아이템 이동 경로 (신규)
│   └── build_bugs()   ← 버그 몬스터 상태 (신규)
├── index.html         ← 현재 존재. 전면 재설계
│   ├── Village map    ← 건물 배치 고정 bg
│   ├── Agent layer    ← 이동/애니메이션 (canvas 또는 CSS)
│   ├── Item layer     ← 파일 아이템 이동 (canvas)
│   ├── Bug layer      ← 버그 몬스터 (canvas)
│   └── UI overlay     ← 퀘스트 패널/로그 (HTML)
├── assets/
│   ├── bg_village.png ← 마을 배경 (고정)
│   ├── building_*.png ← 건물 6종
│   ├── <id>_idle.png  ← 현재 정적 토큰 (재사용)
│   ├── <id>_walk.png  ← 걷기 스프라이트 (신규 필요)
│   └── <id>_work.png  ← 작업 스프라이트 (신규 필요)
├── make_avatar.py     ← 현재 존재
└── slice_frames.py    ← 현재 존재
```

### 렌더링 전략

| 레이어 | 기술 | 이유 |
|---|---|---|
| 마을 배경·건물 | CSS background-image | 정적, 토큰 0 |
| 에이전트 이동 | CSS transform + JS lerp | 부드럽고 가볍 |
| 파일 아이템 포물선 | Canvas 2D | 정밀한 궤적 필요 |
| 버그 몬스터 | CSS + SVG | 단순 형태 |
| UI 패널 | HTML div | 접근성, 수정 쉬움 |

---

## 8. MVP 구현 단계 (우선순위 순)

### Phase 1 — 이동 시스템 (1일)
- [ ] 에이전트 고정좌표 → 목적지 큐 기반 lerp 이동
- [ ] 이동 방향 스프라이트 반전 (좌/우)
- [ ] 홈 건물 ↔ 모닥불 ↔ 목적지 이동

### Phase 2 — 퀘스트 시스템 (0.5일)
- [ ] `build_quests()` 서버 엔드포인트 (`/quests`)
- [ ] 퀘스트 패널 UI (현재 퀘스트 + 히스토리 5개)
- [ ] 세션 클릭 → transcript 전환

### Phase 3 — 파일 아이템 이동 (1일)
- [ ] Canvas 레이어 추가
- [ ] 파일 편집 이벤트 → 아이템 스폰
- [ ] 포물선 이동 애니메이션 (출발 에이전트 → 도착 에이전트)
- [ ] 아이템 등급(색상) 표시

### Phase 4 — 버그 몬스터 (1일)
- [ ] pytest 실패 / Error 패턴 감지
- [ ] 버그 스폰 애니메이션 (QA 추적소 주변)
- [ ] QA가 추적 → 처치 → 사라짐 이벤트

### Phase 5 — 마을 배경·건물 (0.5일)
- [ ] 건물 6종 에셋 통합 (현재 시트에 있음)
- [ ] 작업 중 건물 발광 효과
- [ ] 마을 배경 이미지 (동굴 → 야외 마을로 변경 옵션)

---

## 9. 세션별 퀘스트 구분 — 실측 현황

현재 33개 세션에서 추출 가능한 퀘스트:

| 세션ID | 크기 | 추출된 퀘스트 |
|---|---|---|
| baf7dc2c | 13.3MB | 코인봇 에이전트 작업 시각화 구현 |
| a42e42e9 | 18.9MB | (추출 불가 — 시스템 메시지만) |
| 9aecd3c0 | 0.4MB | TP1 대시보드 가격 버그 수정 |
| df7cafca | 3.1MB | (추출 불가) |

**추출 불가 세션이 多한 이유:**  
일부 세션은 첫 메시지가 `<system-reminder>` 태그 등 시스템 메시지라 user 텍스트가 늦게 등장.  
→ 첫 60줄이 아니라 **첫 user 텍스트 메시지를 전체에서 스캔**하도록 개선 필요.

---

## 10. 비용 구조 확인

| 구성요소 | 토큰 비용 | 이유 |
|---|---|---|
| 에이전트 이동·애니메이션 | **0** | JS/CSS, 브라우저 처리 |
| 파일 아이템 포물선 | **0** | Canvas, 브라우저 처리 |
| 버그 몬스터 생성 | **0** | transcript 파싱, Python |
| 퀘스트 목록 | **0** | transcript 파싱, Python |
| 상태 폴링 (1.5s) | **0** | 파일 읽기만 |
| **실제 작업** | ✅ 토큰 사용 | 어차피 드는 비용 |

**결론: 시각화 시스템 자체는 무한히 켜둬도 추가 토큰 0.**

---

## 11. 다음 세션 바로 시작 가능한 것

지금 당장 Phase 1(이동)부터 구현 가능.  
현재 에셋(프레임 완성)을 그대로 쓰며 JS lerp 이동만 추가.  
추가 에셋 없이도 동작.

**시작 명령:**
```bash
cd /Users/ljm/CRYPTO_PROJECT
# Phase 1: 에이전트 이동 시스템
# 현재 server.py + index.html 수정만으로 가능
```

---

*AI Tribe OS v1 — 설계 보고서 끝*  
*기반: 실제 transcript 구조 실측 (추정 없음)*
