#!/usr/bin/env python3
"""AI TRIBE WORKSPACE — 실시간 에이전트 작업 시각화 서버.

토큰 0: Claude Code 하네스가 자동으로 남기는 세션 transcript JSONL 을
읽어 6개 에이전트의 현재 작업 상태를 계산한다. 별도 AI 호출 없음.

실행:  python3 viz/server.py
보기:  http://localhost:8787
"""
from __future__ import annotations

import calendar
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("TRIBE_VIZ_PORT", "8787"))
HERE = Path(__file__).resolve().parent
# 하네스가 모든 프로젝트 transcript 를 저장하는 루트
PROJECTS_DIR = Path.home() / ".claude" / "projects"
# 기본 프로젝트(미지정 시) — None 이면 "가장 최근 활동 프로젝트" 자동 선택
DEFAULT_PROJECT_SLUG = None

# 작업이 "진행 중"으로 보이는 시간창 (초). 마지막 활동이 이 안이면 working.
ACTIVE_WINDOW_SEC = 25



def friendly_name(slug: str) -> str:
    """프로젝트 slug → 사람이 읽기 좋은 이름.
    예) -Users-ljm-CRYPTO-PROJECT → CRYPTO-PROJECT
        -Users-ljm-STOCKBOT-V2--claude-worktrees-optimistic-brown-f7864b
          → STOCKBOT-V2 (wt: optimistic-brown)
        -Users-ljm → ~ (home)
    """
    s = slug
    for pre in ("-Users-ljm-", "-Users-ljm"):
        if s.startswith(pre):
            s = s[len(pre):]
            break
    if not s:
        return "~ (home)"
    s = s.lstrip("-")
    # worktree 구분: ...--claude-worktrees-<label>
    if "--claude-worktrees-" in s:
        base, wt = s.split("--claude-worktrees-", 1)
        # 끝의 랜덤 해시(마지막 -xxxxxx) 제거해 라벨만
        parts = wt.rsplit("-", 1)
        label = parts[0] if len(parts) == 2 and len(parts[1]) >= 6 else wt
        return f"{base} (wt: {label})"
    return s


def project_dir(slug: str) -> Path:
    return PROJECTS_DIR / slug


def list_projects() -> list[dict]:
    """모든 프로젝트 목록 (최근 활동순). worktree 포함."""
    if not PROJECTS_DIR.is_dir():
        return []
    now = time.time()
    rows = []
    for d in PROJECTS_DIR.iterdir():
        if not d.is_dir():
            continue
        js = list(d.glob("*.jsonl"))
        if not js:
            continue
        last = max(p.stat().st_mtime for p in js)
        rows.append({
            "slug": d.name,
            "name": friendly_name(d.name),
            "sessions": len(js),
            "time": time.strftime("%m/%d %H:%M", time.localtime(last)),
            "last_ts": last,
            "live": (now - last) < 300,
        })
    rows.sort(key=lambda r: -r["last_ts"])
    return rows


def resolve_project(slug: str | None) -> str | None:
    """요청 slug 검증 / 기본값(가장 최근 활동 프로젝트) 결정."""
    if slug and (PROJECTS_DIR / slug).is_dir():
        return slug
    if DEFAULT_PROJECT_SLUG and (PROJECTS_DIR / DEFAULT_PROJECT_SLUG).is_dir():
        return DEFAULT_PROJECT_SLUG
    projs = list_projects()
    return projs[0]["slug"] if projs else None


def latest_transcript(slug: str) -> Path | None:
    d = project_dir(slug)
    if not d.is_dir():
        return None
    files = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def find_transcript(session_id: str, slug: str) -> Path | None:
    """세션 ID(앞 8자 또는 전체)로 transcript 파일 찾기."""
    d = project_dir(slug)
    if not d.is_dir():
        return None
    for f in d.glob("*.jsonl"):
        if f.stem.startswith(session_id) or f.stem == session_id:
            return f
    return None


def list_sessions(slug: str) -> list[dict]:
    """특정 프로젝트의 최근 세션 목록 반환."""
    d = project_dir(slug)
    if not d.is_dir():
        return []
    files = sorted(d.glob("*.jsonl"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:20]
    latest = latest_transcript(slug)
    result = []
    for fpath in files:
        # 첫 user 텍스트 메시지 = 퀘스트 타이틀
        title = ""
        try:
            for line in open(fpath, "r", encoding="utf-8"):
                d = json.loads(line)
                msg = d.get("message", {})
                if msg.get("role") == "user" and not d.get("isSidechain"):
                    t = _user_text(msg.get("content"))
                    if t:
                        title = t[:60]
                        break
        except Exception:
            pass
        mtime = fpath.stat().st_mtime
        size_mb = round(fpath.stat().st_size / 1024 / 1024, 1)
        # 마지막 활동이 5분 이내면 "진행 중"
        now = time.time()
        is_live = (now - mtime) < 300
        result.append({
            "id": fpath.stem[:8],
            "full_id": fpath.stem,
            "title": title or "(내용 없음)",
            "time": time.strftime("%m/%d %H:%M", time.localtime(mtime)),
            "size_mb": size_mb,
            "active": fpath == latest,
            "live": is_live,
        })
    return result


MAIN_COLOR = "#4f9fe0"
# 알려진 외부 MCP 서비스 → (표시이름, 색)
MCP_SERVICES = {
    "codex":          ("Codex", "#c08bf0"),     # gpt-5.5 (Pro)
    "ollama":         ("Ollama", "#8a9bb0"),
    "preview":        ("Preview", "#4fd0e0"),
    "notion":         ("Notion", "#cfd6e0"),
    "chrome":         ("Chrome", "#e0b94a"),
    "computer":       ("Computer", "#d0875a"),
    "filesystem":     ("FileSystem", "#6fae6f"),
    "zapier":         ("Zapier", "#e08a5a"),
    "slack":          ("Slack", "#5ab0c8"),
    "session":        ("Session", "#7aa0c0"),
}
SUB_PALETTE = ["#34d39a", "#3fb6c4", "#5fd0a0", "#7ad0b0", "#46c4a0", "#5ab0c8"]
MCP_FALLBACK = ["#d4925a", "#b08bd0", "#8ab0d0", "#c0a060", "#a0c080", "#c88aa0"]


def route_actor(tool: str, inp: dict) -> tuple[str, str, str, str]:
    """tool 한 건 → (actor_id, 표시이름, kind, 작업라벨).
    kind: main(메인 Claude) / subagent(진짜 서브에이전트) / mcp(외부 모델·서비스).
    세션이 실제로 쓴 것만 actor 로 잡힌다(동적)."""
    t = tool or ""
    low = t.lower()
    # ① 진짜 서브에이전트 — Agent/Task + subagent_type
    if t in ("Agent", "Task"):
        st = inp.get("subagent_type") or "general-purpose"
        desc = (inp.get("description") or "").strip()
        return f"sub:{st}", st, "subagent", desc[:42] or "서브에이전트 실행"
    # ② 외부 MCP / 모델 — mcp__<server>__<tool>
    if t.startswith("mcp__"):
        seg = t.split("__")[1] if "__" in t else t
        key = None
        if seg.startswith("codex"):
            key = "codex"
        elif seg.startswith("ollama"):
            key = "ollama"
        elif "preview" in low:
            key = "preview"
        elif "notion" in low:
            key = "notion"
        elif "chrome" in low:
            key = "chrome"
        elif "computer" in low:
            key = "computer"
        elif "filesystem" in low:
            key = "filesystem"
        elif "zapier" in low:
            key = "zapier"
        elif "slack" in low:
            key = "slack"
        elif "ccd_session" in low or "session_mgmt" in low:
            key = "session"
        if key:
            name = MCP_SERVICES[key][0]
        else:
            key = seg                       # 해시형 서버명도 같은 서버면 동일 id (안정)
            name = seg.replace("_", " ").title()[:12]
        return f"mcp:{key}", name, "mcp", pretty_tool(t)
    # ③ 메인 Claude 자체 작업 (Edit/Write/Read/Bash/계획 등)
    if t == "Bash":
        return "main", "CLAUDE", "main", "셸 작업"
    if t in ("Edit", "Write", "Read", "NotebookEdit", "Grep", "Glob"):
        target = inp.get("file_path") or ""
        return "main", "CLAUDE", "main", (Path(target).name if target else (pretty_tool(t) or "작업"))
    if t in ("ExitPlanMode", "AskUserQuestion", "TaskCreate", "TaskUpdate", "Skill"):
        return "main", "CLAUDE", "main", inp.get("skill") or "계획/작성"
    return "main", "CLAUDE", "main", pretty_tool(t) or "작업"


# ── codex 역할 세분화 (하이브리드: 슬래시 우선 → 프롬프트/추론레벨 보강) ──
# codex_delegation.md 기준 6역할. 같은 mcp__codex 툴이라도 역할별로 다른 노드.
CODEX_ROLES = {
    "review":    ("Codex Review",  "#c08bf0", "적대 검수"),   # 버그헌트
    "safety":    ("Codex Safety",  "#e07a9a", "안전 감사"),
    "quant":     ("Codex Quant",   "#8ab0f0", "퀀트 검증"),
    "test":      ("Codex Test",    "#7ad0b0", "테스트 빈틈"),
    "redteam":   ("Codex Redteam", "#e0905a", "레드팀"),
    "structure": ("GPT Structure", "#b89bf0", "구조 감사"),   # gpt-structure(xhigh)
}


def skill_codex_role(skill: str) -> str | None:
    """codex 관련 슬래시/스킬 이름 → 역할키 (가장 신뢰)."""
    s = (skill or "").lower()
    if "codex" not in s and "gpt" not in s and "quant" not in s \
            and "redteam" not in s and "structure" not in s:
        return None
    if "structure" in s or "gpt-struct" in s:
        return "structure"
    if "safety" in s:
        return "safety"
    if "quant" in s:
        return "quant"
    if "redteam" in s:
        return "redteam"
    if "test" in s:
        return "test"
    if "review" in s:
        return "review"
    return None


def detect_codex_role(inp: dict) -> str:
    """프롬프트 키워드 + 추론레벨로 역할 추정(휴리스틱). 슬래시 신호 없을 때 보강.
    근거: 실제 codex 프롬프트 문구('structure advisor','adversarial verification',
    'S0/S1 findings' 등)와 codex_delegation.md 역할 정의."""
    p = (inp.get("prompt") or "").lower()

    def has(*kw):
        return any(k in p for k in kw)

    if has("structure", "architecture", "오염", "계층", "ssot", "coupling",
           "계약 드리프트", "독트린", "구조 감사", "structure monitor"):
        return "structure"
    if has("kill_switch", "kill switch", "liquidation", "청산", "실거래",
           "stop_loss", "stoploss", "안전 감사", "leverage", "sizing", "risk_engine"):
        return "safety"
    if has("lookahead", "look-ahead", "과적합", "overfit", "slippage",
           "수식", "sharpe", "퀀트", "fee_edge", "표본"):
        return "quant"
    if has("redteam", "red team", "레드팀", "fail scenario", "실패 시나리오",
           "데이터오염", "게이트우회"):
        return "redteam"
    if has("미커버", "coverage", "엣지케이스", "edge case", "테스트 빈틈",
           "uncovered", "test gap"):
        return "test"
    return "review"   # 기본 = 적대 검수(버그헌트)


def stage_of(tool: str, inp: dict) -> str | None:
    """tool → 파이프라인 단계(독립 신호). 노드 구성과 분리."""
    t = tool or ""
    if t in ("ExitPlanMode", "AskUserQuestion", "TaskCreate") or "mark_chapter" in t:
        return "PLAN"
    if t in ("WebSearch", "WebFetch", "Agent", "Task") or "search" in t.lower():
        return "RESEARCH"
    if t.startswith("mcp__codex") or "structure" in t.lower():
        return "REVIEW"
    if t == "Bash":
        cmd = (inp.get("command") or "").lower()
        if "pytest" in cmd or "test" in cmd:
            return "TESTING"
        if any(k in cmd for k in ("git push", "deploy", "nohup", "bot.py", "serve")):
            return "DEPLOY"
        return "CODING"
    if t in ("Edit", "Write", "NotebookEdit"):
        return "CODING"
    return None


def pretty_tool(tool: str) -> str:
    """툴 이름을 사람이 읽기 좋게. mcp__server__name → 깔끔한 라벨."""
    t = tool or ""
    if t.startswith("mcp__codex"):
        return "Codex"
    if t.startswith("mcp__ollama"):
        return "Ollama"
    if t.startswith("mcp__Claude_Preview"):
        return "Preview"
    if t.startswith("mcp__"):
        parts = t.split("__")
        return parts[-1].replace("_", " ").title()[:18]
    return t


def file_target(inp: dict) -> str:
    fp = inp.get("file_path")
    if not fp:
        return ""
    # 에셋/이미지 제외 → 실제 작업(코드/문서)만. 프로젝트 무관(멀티프로젝트 지원).
    if "/viz/assets/" in fp:
        return ""
    ext = fp.lower().rsplit(".", 1)[-1] if "." in fp else ""
    if ext in {"png", "jpg", "jpeg", "webp", "gif", "svg"}:
        return ""
    return Path(fp).name


def build_state(session_id: str | None = None, slug: str | None = None) -> dict:
    slug = resolve_project(slug)
    if slug is None:
        return {"agents": [], "activity": [], "files": [],
                "session": None, "project": None, "error": "프로젝트 없음"}
    path = (find_transcript(session_id, slug) if session_id
            else latest_transcript(slug))
    now = time.time()
    # 동적 액터 — 세션이 실제로 쓴 것만 등록된다
    actors: dict[str, dict] = {}
    sub_i = mcp_i = 0

    def ensure_actor(aid, name, kind, color=None):
        nonlocal sub_i, mcp_i
        a = actors.get(aid)
        if a is None:
            if color is None:
                if kind == "main":
                    color = MAIN_COLOR
                elif kind == "subagent":
                    color = SUB_PALETTE[sub_i % len(SUB_PALETTE)]; sub_i += 1
                else:
                    known = MCP_SERVICES.get(aid.split(":", 1)[-1])
                    color = known[1] if known else MCP_FALLBACK[mcp_i % len(MCP_FALLBACK)]
                    mcp_i += 1
            a = actors[aid] = {"id": aid, "name": name, "kind": kind,
                               "color": color, "status": "idle", "task": "",
                               "count": 0, "last_ts": 0.0}
        return a

    ensure_actor("main", "CLAUDE", "main")   # 메인은 항상 존재

    activity = []  # 최근 활동 로그
    files_seen: dict[str, dict] = {}
    command = ""   # 현재 지시 (마지막 user 텍스트)
    tok_out = ctx_tokens = 0      # output 누적 / 현재 컨텍스트 크기
    model = ""                    # 사용 모델
    errors = 0                    # 에러난 tool_result 수
    act_by_id: dict[str, dict] = {}  # tool_use_id → activity row (에러 역참조)
    tool_counts: dict[str, int] = {}  # 툴별 사용 횟수 (분포)
    action_ts: list[tuple] = []   # (epoch, actor_id) — 타임라인 버킷 + 주도 액터
    ctx_samples: list[tuple] = []  # (ctx_tokens, out_cumulative) — 토큰 추이
    stage_hits: dict[str, dict] = {}  # 파이프라인 단계 신호 (독립)
    codex_skill_role = None        # 직전 codex 슬래시 역할(소비 전까지 유지)
    last_codex_role = None         # codex-reply 연속성용
    agent_ids_by_actor: dict[str, list] = {}  # 서브에이전트 actor → Agent 호출 id들
    resulted_ids: set = set()      # tool_result 받은 tool_use_id (실행완료 판정)
    sub_idx: dict[str, int] = {}   # 서브에이전트 타입별 인스턴스 번호
    sub_color: dict[str, str] = {} # 타입별 색 (인스턴스끼리 공유)
    SUB_CAP = 6                    # 타입당 개별노드 최대 — 초과는 "+N" 집계

    if path is None:
        return {"agents": list(actors.values()), "activity": [], "files": [],
                "session": None, "project": slug,
                "project_name": friendly_name(slug), "error": "transcript 없음"}

    # 세션 시작 시각 = 파일 첫 줄 타임스탬프
    start_ts = 0.0
    try:
        with path.open("r", encoding="utf-8") as f:
            first = f.readline()
        start_ts = calendar.timegm(time.strptime(
            (json.loads(first).get("timestamp", ""))[:19], "%Y-%m-%dT%H:%M:%S"))
    except (OSError, ValueError, json.JSONDecodeError):
        start_ts = 0.0

    # 마지막 ~1200줄 파싱 (readlines 는 어차피 전체 I/O → 액터/서브에이전트 커버리지↑)
    try:
        with path.open("r", encoding="utf-8") as f:
            lines = f.readlines()[-1200:]
    except OSError as e:
        return {"agents": list(actors.values()), "activity": [], "files": [],
                "session": None, "project": slug,
                "project_name": friendly_name(slug), "error": str(e)}

    session_id = None
    for line in lines:
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        session_id = d.get("sessionId") or session_id
        msg = d.get("message") or {}
        is_side = bool(d.get("isSidechain"))
        ts_raw = d.get("timestamp", "")
        try:
            ts = calendar.timegm(time.strptime(ts_raw[:19], "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, TypeError):
            ts = 0.0
        # 현재 지시: 사이드체인 아닌 user 텍스트 메시지
        if msg.get("role") == "user" and not is_side:
            txt = _user_text(msg.get("content"))
            if txt:
                command = txt
        # 토큰 사용량 / 모델 (assistant 메시지)
        #  - tok_out: output 누적 = 실제 생성량
        #  - ctx_tokens: 마지막 메시지의 입력 합 = 현재 컨텍스트 크기 (합산 X, 덮어쓰기)
        u = msg.get("usage") or {}
        if u:
            tok_out += u.get("output_tokens", 0)
            ctx_tokens = (u.get("input_tokens", 0)
                          + u.get("cache_read_input_tokens", 0)
                          + u.get("cache_creation_input_tokens", 0)) or ctx_tokens
            ctx_samples.append((ctx_tokens, tok_out))   # 토큰 추이 시계열
        if msg.get("model"):
            model = msg["model"]
        # transcript 타임스탬프는 UTC → KST(UTC+9)로 변환해 표시
        ts_disp = (time.strftime("%H:%M:%S", time.gmtime(ts + 9 * 3600))
                   if ts else ts_raw[11:19])
        for c in (msg.get("content") or []):
            if not isinstance(c, dict):
                continue
            ctype = c.get("type")
            # 에러난 tool_result → 해당 활동 행을 역참조해서 표시
            if ctype == "tool_result":
                resulted_ids.add(c.get("tool_use_id"))   # 실행완료 표시
                if c.get("is_error"):
                    errors += 1
                    obj = act_by_id.get(c.get("tool_use_id"))
                    if obj:
                        obj["error"] = True
                continue
            if ctype != "tool_use":
                continue
            tool = c.get("name", "")
            inp = c.get("input") or {}
            # codex 슬래시 역할 힌트 적재 (소비 전까지 유지)
            if tool == "Skill":
                r = skill_codex_role(inp.get("skill") or inp.get("command") or "")
                if r:
                    codex_skill_role = r
            # codex 역할 세분화 라우팅
            if tool.startswith("mcp__codex"):
                if "codex-reply" in tool and last_codex_role:
                    role = last_codex_role                      # 같은 스레드 후속
                else:
                    role = codex_skill_role or detect_codex_role(inp)
                codex_skill_role = None                          # 소비
                last_codex_role = role
                rname, rcolor, rlabel = CODEX_ROLES[role]
                aid, aname, akind, label = f"codex:{role}", rname, "mcp", rlabel
                st = ensure_actor(aid, aname, akind, rcolor)
            else:
                aid, aname, akind, label = route_actor(tool, inp)
                if akind == "subagent":
                    # 인스턴스별 노드 (Explore #1, #2 …), 타입당 SUB_CAP 초과는 집계
                    sub_type = aname
                    color = sub_color.setdefault(
                        sub_type, SUB_PALETTE[len(sub_color) % len(SUB_PALETTE)])
                    idx = sub_idx.get(sub_type, 0) + 1
                    sub_idx[sub_type] = idx
                    if idx <= SUB_CAP:
                        aid, aname = f"sub:{sub_type}#{idx}", f"{sub_type} #{idx}"
                    else:
                        aid, aname = f"sub:{sub_type}#more", f"{sub_type} +"
                    st = ensure_actor(aid, aname, "subagent", color)
                else:
                    st = ensure_actor(aid, aname, akind)
            st["count"] += 1
            if ts >= st["last_ts"]:
                st["last_ts"] = ts
                st["task"] = label
            row = {"ts": ts_disp, "agent": aid, "tool": pretty_tool(tool),
                   "label": label, "error": False}
            activity.append(row)
            tid = c.get("id")
            if tid:
                act_by_id[tid] = row
                if akind == "subagent":   # 서브에이전트 실행 추적(완료 여부 판정용)
                    agent_ids_by_actor.setdefault(aid, []).append(tid)
            # 툴 분포 + 액션 타임스탬프(타임라인, 주도 액터 포함)
            tname = pretty_tool(tool)
            tool_counts[tname] = tool_counts.get(tname, 0) + 1
            if ts:
                action_ts.append((ts, aid))
            # 파이프라인 단계 신호(독립)
            stg = stage_of(tool, inp)
            if stg:
                h = stage_hits.setdefault(stg, {"count": 0, "last": 0.0})
                h["count"] += 1
                if ts > h["last"]:
                    h["last"] = ts
            ft = file_target(inp)
            if ft:
                prev = files_seen.get(ft, {"touches": 0})
                files_seen[ft] = {"name": ft, "agent": aid, "ts": ts,
                                  "touches": prev["touches"] + 1}

    # 서브에이전트 실행 중 판정: Agent 호출에 아직 tool_result 없으면 = 도는 중
    #  (내부 작업은 부모 transcript 에 없으므로, 적어도 "실행 중"은 working 으로 표시)
    for aid, ids in agent_ids_by_actor.items():
        a = actors.get(aid)
        if not a:
            continue
        running = sum(1 for t in ids if t not in resulted_ids)
        a["running"] = running
        if running:
            a["last_ts"] = now                       # 실행 중 → working + heartbeat live
            a["task"] = f"실행 중 · {running}개" if running > 1 else "실행 중…"

    # 집계(+N) 노드: 이름에 초과 개수 표기
    for a in actors.values():
        if a["kind"] == "subagent" and a["id"].endswith("#more"):
            a["name"] = a["name"].rstrip(" +") + f" +{a['count']}"

    # working/idle 판정 + heartbeat(가장 최근 활동 경과 초)
    max_last_ts = max((st["last_ts"] for st in actors.values()), default=0.0)
    last_action_ago = int(now - max_last_ts) if max_last_ts else None
    for st in actors.values():
        if st["last_ts"] and (now - st["last_ts"]) <= ACTIVE_WINDOW_SEC:
            st["status"] = "working"
        st.pop("last_ts", None)

    # 액터 정렬: main → subagent → mcp, 각 그룹 내 count 내림차순
    kind_order = {"main": 0, "subagent": 1, "mcp": 2}
    agents_out = sorted(actors.values(),
                        key=lambda a: (kind_order.get(a["kind"], 9), -a["count"]))

    # 파일 진행률(의사): 편집 횟수 많을수록 높음
    files = sorted(files_seen.values(), key=lambda x: -x["ts"])[:8]
    for fobj in files:
        fobj["progress"] = min(96, 30 + fobj.pop("touches", 1) * 14)
        fobj.pop("ts", None)

    # 파이프라인 — 독립 단계 신호 기반(액터 구성과 분리)
    stages_def = ["PLAN", "RESEARCH", "CODING", "TESTING", "REVIEW", "DEPLOY"]
    pipeline = []
    done_n = active_n = 0
    for name in stages_def:
        h = stage_hits.get(name)
        if h and (now - h["last"]) <= ACTIVE_WINDOW_SEC:
            stt = "active"; active_n += 1
        elif h and h["count"] > 0:
            stt = "done"; done_n += 1
        else:
            stt = "wait"
        pipeline.append({"name": name, "status": stt})
    overall = int(100 * (done_n + 0.5 * active_n) / len(stages_def))
    cur = next((s["name"] for s in pipeline if s["status"] == "active"), None) \
        or next((s["name"] for s in reversed(pipeline) if s["status"] == "done"), "IDLE")

    # 툴 사용 분포 (상위 6개)
    tool_dist = sorted(
        ({"name": k, "count": v} for k, v in tool_counts.items()),
        key=lambda x: -x["count"])[:6]
    tool_total = sum(tool_counts.values()) or 1

    # 활동 타임라인 — 최근 10분, 30초 버킷 × 20개. 버킷별 count + 주도 에이전트
    SPARK_BUCKETS, BUCKET_SEC = 20, 30
    bucket_agents: list[dict] = [dict() for _ in range(SPARK_BUCKETS)]
    win_start = now - SPARK_BUCKETS * BUCKET_SEC
    for t, aid in action_ts:
        if t >= win_start:
            idx = int((t - win_start) // BUCKET_SEC)
            if 0 <= idx < SPARK_BUCKETS:
                bucket_agents[idx][aid] = bucket_agents[idx].get(aid, 0) + 1
    spark = []
    for bk in bucket_agents:
        n = sum(bk.values())
        dom = max(bk, key=bk.get) if bk else None
        spark.append({"n": n, "agent": dom})

    # 토큰 추이 시계열 — 컨텍스트/누적출력, 최근 ~40 포인트로 다운샘플
    def _downsample(seq, k=40):
        if len(seq) <= k:
            return seq
        step = len(seq) / k
        return [seq[min(len(seq) - 1, int(i * step))] for i in range(k)]
    ctx_series = [c for c, _ in _downsample(ctx_samples)]
    out_series = [o for _, o in _downsample(ctx_samples)]

    # 에이전트별 최근 작업 5개 (노드 호버 디테일용)
    recent_by_agent: dict[str, list] = {}
    for row in activity:
        recent_by_agent.setdefault(row["agent"], []).append(
            {"ts": row["ts"], "label": row["label"], "error": row["error"]})
    recent_by_agent = {k: v[-5:][::-1] for k, v in recent_by_agent.items()}

    # 세션 상태: live(<=25s) / idle(<=5m) / done(>5m 또는 활동 없음)
    if last_action_ago is None or last_action_ago > 300:
        sess_status = "done"
    elif last_action_ago <= ACTIVE_WINDOW_SEC:
        sess_status = "live"
    else:
        sess_status = "idle"

    return {
        "agents": agents_out,
        "activity": activity[-14:][::-1],
        "error_activity": [r for r in activity if r["error"]][-20:][::-1],
        "files": files,
        "pipeline": pipeline,
        "overall": overall,
        "stage": cur,
        "command": command[:120],
        "session": session_id,
        "transcript": path.name,
        "started": time.strftime("%H:%M:%S", time.localtime(start_ts)) if start_ts else "—",
        "elapsed": _fmt_elapsed(now - start_ts) if start_ts else "00:00:00",
        "now": time.strftime("%H:%M:%S"),
        "tokens_out": tok_out,
        "context_tokens": ctx_tokens,
        "model": _short_model(model),
        "errors": errors,
        "last_action_ago": last_action_ago,
        "tool_dist": tool_dist,
        "tool_total": tool_total,
        "spark": spark,
        "ctx_series": ctx_series,
        "out_series": out_series,
        "recent_by_agent": recent_by_agent,
        "sess_status": sess_status,
        "project": slug,
        "project_name": friendly_name(slug),
        "error": None,
    }


def _short_model(m: str) -> str:
    """claude-opus-4-8 → Opus 4.8 형태로 축약."""
    if not m:
        return "—"
    s = m.lower()
    fam = ("Opus" if "opus" in s else "Sonnet" if "sonnet" in s
           else "Haiku" if "haiku" in s else m)
    import re
    nums = re.findall(r"\d+", m)
    ver = "" if len(nums) < 2 else f" {nums[-2]}.{nums[-1]}"
    return f"{fam}{ver}"


def _user_text(content) -> str:
    """user 메시지에서 표시할 텍스트 추출 (tool_result/시스템 리마인더 제외)."""
    if isinstance(content, str):
        t = content.strip()
    else:
        parts = []
        for c in (content or []):
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif isinstance(c, str):
                parts.append(c)
        t = " ".join(parts).strip()
    if not t or t.startswith("<") or "tool_result" in t[:40]:
        return ""
    return t.replace("\n", " ")


def _fmt_elapsed(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 콘솔 소음 제거
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.wfile.write(body)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        if self.path.startswith("/state"):
            qs = parse_qs(urlparse(self.path).query)
            sid = (qs.get("session") or [None])[0]
            proj = (qs.get("project") or [None])[0]
            self._send(200, json.dumps(build_state(sid, proj), ensure_ascii=False),
                       "application/json; charset=utf-8")
            return
        if self.path.startswith("/projects"):
            self._send(200, json.dumps(list_projects(), ensure_ascii=False),
                       "application/json; charset=utf-8")
            return
        if self.path.startswith("/quests"):
            qs = parse_qs(urlparse(self.path).query)
            proj = resolve_project((qs.get("project") or [None])[0])
            sessions = list_sessions(proj) if proj else []
            self._send(200, json.dumps(sessions, ensure_ascii=False),
                       "application/json; charset=utf-8")
            return
        if self.path.startswith("/assets/"):
            asset = HERE / self.path.lstrip("/")
            if asset.is_file():
                ext = asset.suffix.lower()
                ctype = {".png": "image/png", ".webp": "image/webp",
                         ".jpg": "image/jpeg", ".svg": "image/svg+xml"}.get(ext, "application/octet-stream")
                self._send(200, asset.read_bytes(), ctype)
                return
            self._send(404, "not found", "text/plain")
            return
        # 기본: index.html
        idx = HERE / "index.html"
        if idx.is_file():
            self._send(200, idx.read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, "index.html 없음", "text/plain")


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"AI TRIBE WORKSPACE 시각화: http://localhost:{PORT}")
    print(f"projects dir: {PROJECTS_DIR} ({len(list_projects())} projects)")
    print("Ctrl+C 로 종료")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n종료")


if __name__ == "__main__":
    main()
