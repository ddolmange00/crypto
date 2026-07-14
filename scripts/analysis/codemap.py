#!/usr/bin/env python3
"""codemap.py — CRYPTO_PROJECT 전용 코드 아키텍처/건강/검수 맵 생성기.

trade/ · config/ · bot_app/ · dashboard/ 의 파이썬 모듈을 AST 로 정적 스캔해
아래를 계산하고 단일 자립형 HTML(dashboard/codemap.html)로 굽는다:

  · 내부 import 의존성 그래프 + 파이프라인 레이어 색칠
  · review_priority 급소(S0~S3, review_stack.md) 오버레이  ← 우리 고유
  · 건강점수(A~F) + 죽은코드·순환의존·God객체·고결합·복잡도·보안 이슈
  · blast-radius(변경 시 영향반경) · git churn(변경빈도)

건강점수/이슈 판정 규칙은 codeflow(braedonsaunders/codeflow) 의 calcHealth·deadFns·
detectSecurity·calcComplexity 로직을 그대로 이식하되, 정규식 대신 Python AST 로 계산해
정확도를 높였다.  순환/God 페널티는 codeflow 의 min() cap 이 의도한 대로 "이슈 개수"가
아닌 "실제 발생 건수"로 스케일한다(codeflow 는 이슈를 1건으로 집계해 cap 이 무의미해짐).

read-only 정적분석 — 실거래·네트워크·트레이딩 로직 무접촉.  봇을 건드리지 않는다.

실행:  python3 scripts/analysis/codemap.py
산출:  dashboard/codemap.html  (브라우저로 바로 열기 — D3 만 CDN)
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections import defaultdict, deque
from datetime import datetime, timezone

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ROOTS = ["trade", "config", "bot_app", "dashboard"]
OUTPUT_HTML = os.path.join(REPO_ROOT, "dashboard", "codemap.html")

try:
    _MATCH_CASE = ast.match_case  # py3.10+
except AttributeError:  # pragma: no cover
    _MATCH_CASE = ()

# ── 파이프라인 레이어 색 (Observe→…→Manage 흐름 + 인프라/학습) ──
LAYER_COLORS = {
    "observe": "#4c9be8", "levels": "#39c5cf", "strategy": "#a98af6", "entry": "#3fb950",
    "risk": "#f0c090", "manage": "#3fd0b0", "execute": "#e66464", "learn": "#f778ba",
    "infra": "#7d8590", "config": "#6e7b8a", "bot_app": "#f0a060", "dashboard": "#9fd0f5",
    "other": "#586069",
}
# ── review_priority 급소 색 (review_stack.md §2·§3) ──
SEVERITY_COLORS = {"S0": "#ff5c5c", "S1": "#f0a848", "S2": "#d8c84c", "LEARN": "#d768c8", "none": "#3a4250"}
GRADE_COLORS = {"A": "#3fb950", "B": "#8fdbb0", "C": "#f0c090", "D": "#f0a848", "F": "#e66464"}

# 죽은코드 제외 = 동적/프레임워크 진입점 (codeflow deadFns 필터 이식)
FRAMEWORK_ENTRY = {"main", "create_app", "make_app", "get_app", "setup", "configure",
                   "register", "on_startup", "on_shutdown", "lifespan", "run"}
TEST_FIXTURE = {"setUp", "tearDown", "setUpClass", "tearDownClass"}

SECRET_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|api_key|apikey|token|auth)\s*[=:]\s*['\"][^'\"]{4,}['\"]")
SECRET_SAFE = ("os.getenv", "os.environ", "getenv", "environ[", "config.", "settings.",
               "self.", "getattr", "os.environ.get")
SECRET_PLACEHOLDER = ("your_", "example", "xxxx", "placeholder", "<", "${", "...", "dummy",
                      "fake", "changeme", "redacted", "sample")
EVAL_RE = re.compile(r"(?<![\w.])eval\(")
EXEC_RE = re.compile(r"(?<![\w.])exec\(")
PICKLE_RE = re.compile(r"pickle\.loads?\(")
YAML_UNSAFE_RE = re.compile(r"yaml\.load\((?![^)]*Loader)")


def classify_priority(rel_path: str, label: str):
    p = rel_path.lower(); n = label.lower()
    if "binance_virtual" in n or "paper_broker" in n or n.endswith("broker") or "_broker" in n:
        return ("broker_adapter", "S0")
    if "kill_switch" in n:
        return ("kill_switch", "S0")
    if "executor" in n or (p.startswith("trade/execute/") and ("order" in n or "exec" in n)):
        return ("order_execution", "S0")
    if "risk_engine" in n or (p.startswith("trade/risk/") and "engine" in n):
        return ("risk_engine", "S1")
    if "kelly" in n or "sizing" in n or ("size" in n and "position" in n):
        return ("position_sizing", "S1")
    if "liquidation" in n or "position_monitor" in n:
        return ("liquidation_logic", "S1")
    if "stop_loss" in n or n.startswith("sl_") or "_stop" in n or "stop_floor" in n:
        return ("stop_loss_logic", "S1")
    if "correlation_guard" in n or "duplicate" in n or "portfolio" in n or "heat" in n or "concurrent" in n:
        return ("portfolio_allocation", "S2")
    if "gate" in n or "seq_quality" in n or "fee_edge" in n:
        return ("gate_policy", "S2")
    if p.startswith("trade/learn/"):
        return ("learning_loop", "LEARN")
    return ("", "none")


def layer_of(rel_path: str) -> str:
    parts = rel_path.split("/")
    if parts[0] == "trade" and len(parts) > 1:
        return parts[1] if parts[1] in LAYER_COLORS else "other"
    return parts[0] if parts[0] in LAYER_COLORS else "other"


def module_name(rel_path: str) -> str:
    no_ext = rel_path[:-3] if rel_path.endswith(".py") else rel_path
    parts = no_ext.split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def is_test_path(rel: str) -> bool:
    low = rel.lower()
    base = low.split("/")[-1]
    return ("/tests/" in "/" + low or low.startswith("tests/")
            or base.startswith("test_") or base.endswith("_test.py") or "/test_" in low)


def scan_files():
    files = []
    for root in ROOTS:
        base = os.path.join(REPO_ROOT, root)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in {"__pycache__", ".git", "node_modules"}]
            for fn in filenames:
                if fn.endswith(".py"):
                    rel = os.path.relpath(os.path.join(dirpath, fn), REPO_ROOT).replace(os.sep, "/")
                    files.append(rel)
    return sorted(files)


def complexity_of(tree) -> int:
    """근사 cyclomatic complexity (codeflow calcComplexity 이식, AST 기반)."""
    c = 1
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.While, ast.For, ast.AsyncFor, ast.ExceptHandler,
                          ast.With, ast.AsyncWith, ast.IfExp)):
            c += 1
        elif isinstance(n, ast.BoolOp):
            c += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            c += 1 + len(n.ifs)
        elif _MATCH_CASE and isinstance(n, _MATCH_CASE):
            c += 1
    return c


def complexity_level(score: int) -> str:
    if score > 30:
        return "critical"
    if score > 20:
        return "high"
    if score > 10:
        return "medium"
    return "low"


def scan_security(rel: str, src: str):
    """Python 적응 보안 스캔 (codeflow detectSecurity 이식)."""
    findings = []
    if is_test_path(rel):
        return findings
    for i, line in enumerate(src.splitlines(), 1):
        l = line.strip()
        if not l or l.startswith("#"):
            continue
        low = line.lower()
        if (SECRET_RE.search(line) and not any(s in line for s in SECRET_SAFE)
                and not any(p in low for p in SECRET_PLACEHOLDER)):
            findings.append(("high", "하드코딩 시크릿 추정", i, l[:90]))
        if EVAL_RE.search(line):
            findings.append(("high", "eval() 동적 실행", i, l[:90]))
        elif EXEC_RE.search(line):
            findings.append(("high", "exec() 동적 실행", i, l[:90]))
        if "shell=True" in line:
            findings.append(("high", "subprocess shell=True (셸 인젝션)", i, l[:90]))
        if PICKLE_RE.search(line):
            findings.append(("medium", "pickle 역직렬화", i, l[:90]))
        if YAML_UNSAFE_RE.search(line):
            findings.append(("medium", "yaml.load 안전로더 미지정", i, l[:90]))
        if "verify=False" in line:
            findings.append(("medium", "TLS 검증 비활성(verify=False)", i, l[:90]))
    return findings


def parse_file(rel_path: str):
    full = os.path.join(REPO_ROOT, rel_path)
    try:
        with open(full, "r", encoding="utf-8") as f:
            src = f.read()
    except Exception:
        return None
    loc = len(src.splitlines())
    try:
        tree = ast.parse(src, filename=rel_path)
    except SyntaxError:
        return {"loc": loc, "funcs": 0, "classes": 0, "imports": [], "parse_ok": False,
                "complexity": 0, "top_funcs": [], "refs": set(), "security": []}

    funcs = classes = 0
    imports = []
    refs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs += 1
        elif isinstance(node, ast.ClassDef):
            classes += 1
        elif isinstance(node, ast.Import):
            for a in node.names:
                imports.append((a.name, []))
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                if node.module:
                    imports.append((node.module, [a.name for a in node.names]))
                for a in node.names:            # imported symbol = 사용된 이름
                    refs.add(a.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            refs.add(node.attr)
    # __all__ = [...] 에 오른 이름은 export = 사용
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
                and isinstance(node.value, (ast.List, ast.Tuple))):
            for e in node.value.elts:
                if isinstance(e, ast.Constant) and isinstance(e.value, str):
                    refs.add(e.value)

    # 최상위(module-level) 함수만 죽은코드 후보 (codeflow: isTopLevel & !isClassMethod)
    top_funcs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_funcs.append({
                "name": node.name, "line": node.lineno,
                "decorated": len(node.decorator_list) > 0,
            })
    return {"loc": loc, "funcs": funcs, "classes": classes, "imports": imports, "parse_ok": True,
            "complexity": complexity_of(tree), "top_funcs": top_funcs, "refs": refs,
            "security": scan_security(rel_path, src)}


def resolve_import(mod, names, mod_index):
    hits = set()
    if mod in mod_index:
        hits.add(mod_index[mod])
    for nm in names or []:
        cand = f"{mod}.{nm}" if mod else nm
        if cand in mod_index:
            hits.add(mod_index[cand])
    return hits


def git_churn():
    churn = defaultdict(int)
    try:
        out = subprocess.run(
            ["git", "-C", REPO_ROOT, "log", "--pretty=format:", "--no-renames", "--name-only", "--"] + ROOTS,
            capture_output=True, text=True, timeout=60)
        for line in out.stdout.splitlines():
            line = line.strip()
            if line.endswith(".py"):
                churn[line] += 1
    except Exception:
        pass
    return churn


def tarjan_scc(adj, node_ids):
    index, low, on_stack, stack, counter, sccs = {}, {}, {}, [], [0], []

    def strong(v):
        work = [(v, 0)]
        while work:
            node, pi = work[-1]
            if pi == 0:
                index[node] = low[node] = counter[0]; counter[0] += 1
                stack.append(node); on_stack[node] = True
            recurse = False
            neighbors = adj.get(node, [])
            i = pi
            while i < len(neighbors):
                w = neighbors[i]
                if w not in index:
                    work[-1] = (node, i + 1); work.append((w, 0)); recurse = True; break
                elif on_stack.get(w):
                    low[node] = min(low[node], index[w])
                i += 1
            if recurse:
                continue
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop(); on_stack[w] = False; comp.append(w)
                    if w == node:
                        break
                sccs.append(comp)
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])

    for v in node_ids:
        if v not in index:
            strong(v)
    return {n for comp in sccs if len(comp) > 1 for n in comp}


def blast_counts(rev_adj, node_ids):
    counts = {}
    for start in node_ids:
        seen = set(); dq = deque(rev_adj.get(start, []))
        while dq:
            n = dq.popleft()
            if n in seen:
                continue
            seen.add(n)
            for p in rev_adj.get(n, []):
                if p not in seen:
                    dq.append(p)
        counts[start] = len(seen)
    return counts


def build():
    files = scan_files()
    mod_index = {module_name(rel): rel for rel in files}

    nodes, raw_imports, all_refs = {}, {}, set()
    for rel in files:
        info = parse_file(rel)
        if info is None:
            continue
        zone, sev = classify_priority(rel, os.path.basename(rel)[:-3])
        all_refs |= info["refs"]
        nodes[rel] = {
            "id": rel, "label": os.path.basename(rel)[:-3], "dir": os.path.dirname(rel),
            "layer": layer_of(rel), "zone": zone, "severity": sev,
            "loc": info["loc"], "funcs": info["funcs"], "classes": info["classes"],
            "parse_ok": info["parse_ok"], "complexity": info["complexity"],
            "clevel": complexity_level(info["complexity"]),
            "god": info["funcs"] > 15, "long": info["loc"] > 500,
            "security": [{"sev": s[0], "title": s[1], "line": s[2], "code": s[3]} for s in info["security"]],
            "_top_funcs": info["top_funcs"],
        }
        raw_imports[rel] = info["imports"]

    # ── 엣지 해석 (내부 import) ──
    edges, edge_set = [], set()
    adj, rev_adj = defaultdict(list), defaultdict(list)
    for rel, imps in raw_imports.items():
        for mod, names in imps:
            for tgt in resolve_import(mod, names, mod_index):
                if tgt == rel or (rel, tgt) in edge_set:
                    continue
                edge_set.add((rel, tgt)); edges.append({"source": rel, "target": tgt})
                adj[rel].append(tgt); rev_adj[tgt].append(rel)

    # ── 죽은 함수 (호출 0 = all_refs 미포함, codeflow 제외규칙 적용) ──
    for rel, nd in nodes.items():
        dead = []
        if not is_test_path(rel):
            for fn in nd.pop("_top_funcs"):
                name, base = fn["name"], fn["name"]
                if fn["decorated"]:
                    continue
                if base.startswith("__") and base.endswith("__"):
                    continue
                if base.startswith("test_") or base in TEST_FIXTURE:
                    continue
                if base in FRAMEWORK_ENTRY:
                    continue
                if base in ("upgrade", "downgrade") and any(
                        k in rel.lower() for k in ("migration", "alembic", "versions")):
                    continue
                if name not in all_refs:
                    dead.append({"name": name, "line": fn["line"]})
        else:
            nd.pop("_top_funcs", None)
        nd["dead_fns"] = dead

    # ── 차수·churn·순환·blast ──
    churn = git_churn()
    node_ids = list(nodes.keys())
    in_cycle = tarjan_scc(adj, node_ids)
    blast = blast_counts(rev_adj, node_ids)
    for rel, nd in nodes.items():
        nd["outdeg"] = len(adj.get(rel, []))
        nd["indeg"] = len(rev_adj.get(rel, []))
        nd["churn"] = churn.get(rel, 0)
        nd["in_cycle"] = rel in in_cycle
        nd["blast"] = blast.get(rel, 0)

    # ── 순환의존 쌍 (상호 import, codeflow detectCircular) ──
    circ_pairs, seen_pairs = [], set()
    for e in edges:
        if (e["target"], e["source"]) in edge_set:
            key = tuple(sorted((e["source"], e["target"])))
            if key not in seen_pairs:
                seen_pairs.add(key); circ_pairs.append(list(key))

    node_list = list(nodes.values())
    # ── 위험도 합성 (색칠용) ──
    for nd in node_list:
        n_high = sum(1 for s in nd["security"] if s["sev"] == "high")
        n_med = sum(1 for s in nd["security"] if s["sev"] == "medium")
        risk = (2 * nd["in_cycle"] + 2 * nd["god"] + nd["long"]
                + min(3, len(nd["dead_fns"])) + min(3, nd["complexity"] // 15)
                + 3 * n_high + n_med)
        nd["risk"] = risk

    # ── 건강점수 (codeflow calcHealth 이식; 순환/God 은 실제 건수로 스케일) ──
    total_fns = sum(nd["funcs"] for nd in node_list)
    total_dead = sum(len(nd["dead_fns"]) for nd in node_list)
    n_god = sum(1 for nd in node_list if nd["god"])
    n_high_sec = sum(1 for nd in node_list for s in nd["security"] if s["sev"] == "high")
    n_circular = len(circ_pairs)
    avg_coup = (len(edges) / len(node_list)) if node_list else 0
    dead_pct = (total_dead / total_fns * 100) if total_fns else 0

    ded_dead = min(20, dead_pct)
    ded_circular = min(20, n_circular * 5)
    ded_god = min(15, n_god * 3)
    ded_coupling = min(15, max(0, avg_coup - 3) * 2)
    ded_security = min(20, n_high_sec * 5)
    score = max(0, round(100 - ded_dead - ded_circular - ded_god - ded_coupling - ded_security))
    grade = ("A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70
             else "D" if score >= 60 else "F")

    health = {
        "score": score, "grade": grade,
        "ded": {"dead": round(ded_dead, 1), "circular": round(ded_circular, 1),
                "god": round(ded_god, 1), "coupling": round(ded_coupling, 1),
                "security": round(ded_security, 1)},
        "dead_pct": round(dead_pct, 1), "avg_coup": round(avg_coup, 2),
        "total_fns": total_fns, "total_dead": total_dead, "n_god": n_god,
        "n_circular": n_circular, "n_high_sec": n_high_sec,
    }

    # ── 이슈 목록 (검수 네비게이션용) ──
    issues = {
        "dead": [{"file": nd["id"], "name": d["name"], "line": d["line"]}
                 for nd in node_list for d in nd["dead_fns"]],
        "circular": circ_pairs,
        "god": [{"id": nd["id"], "funcs": nd["funcs"], "loc": nd["loc"]}
                for nd in node_list if nd["god"]],
        "long": [{"id": nd["id"], "loc": nd["loc"]} for nd in node_list if nd["long"]],
        "coupled": sorted(
            [{"id": nd["id"], "fan_out": nd["outdeg"]} for nd in node_list if nd["outdeg"] > 8],
            key=lambda x: -x["fan_out"]),
        "complex": sorted(
            [{"id": nd["id"], "score": nd["complexity"]} for nd in node_list if nd["complexity"] > 30],
            key=lambda x: -x["score"]),
        "security": [{"file": nd["id"], "sev": s["sev"], "title": s["title"],
                      "line": s["line"], "code": s["code"]}
                     for nd in node_list for s in nd["security"]],
    }
    issues["dead"].sort(key=lambda x: x["file"])
    issues["god"].sort(key=lambda x: -x["funcs"])
    issues["long"].sort(key=lambda x: -x["loc"])
    issues["security"].sort(key=lambda x: (x["sev"] != "high", x["file"]))

    layer_counts, sev_counts = defaultdict(int), defaultdict(int)
    for nd in node_list:
        layer_counts[nd["layer"]] += 1; sev_counts[nd["severity"]] += 1

    summary = {
        "files": len(node_list), "edges": len(edges),
        "loc": sum(nd["loc"] for nd in node_list),
        "cycles": len(in_cycle), "functions": total_fns,
        "layer_counts": dict(layer_counts), "sev_counts": dict(sev_counts),
        "issue_counts": {k: len(v) for k, v in issues.items()},
    }
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z"),
        "layer_colors": LAYER_COLORS, "severity_colors": SEVERITY_COLORS, "grade_colors": GRADE_COLORS,
        "summary": summary, "health": health, "issues": issues,
        "nodes": node_list, "edges": edges,
    }


def render_html(data):
    return HTML_TEMPLATE.replace("__DATA_JSON__", json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def main():
    data = build()
    os.makedirs(os.path.dirname(OUTPUT_HTML), exist_ok=True)
    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(render_html(data))
    s, h, ic = data["summary"], data["health"], data["summary"]["issue_counts"]
    print(f"✓ codemap 생성: {os.path.relpath(OUTPUT_HTML, REPO_ROOT)}")
    print(f"  파일 {s['files']} · 함수 {s['functions']} · 의존성 {s['edges']} · 총 LOC {s['loc']:,}")
    print(f"  건강점수: {h['score']} ({h['grade']})  "
          f"[dead-{h['ded']['dead']} circ-{h['ded']['circular']} god-{h['ded']['god']} "
          f"coup-{h['ded']['coupling']} sec-{h['ded']['security']}]")
    print(f"  이슈: 죽은함수 {ic['dead']} · 순환 {ic['circular']} · God {ic['god']} · "
          f"Long {ic['long']} · 고결합 {ic['coupled']} · 복잡 {ic['complex']} · 보안 {ic['security']}")
    print(f"  급소: S0={s['sev_counts'].get('S0',0)} S1={s['sev_counts'].get('S1',0)} "
          f"S2={s['sev_counts'].get('S2',0)} LEARN={s['sev_counts'].get('LEARN',0)}")
    print(f"  열기: file://{OUTPUT_HTML}")


# ════════════════════════════════════════════════════════════════════════════
# HTML 템플릿 (D3 v7 CDN, 데이터 인라인 = 단일 자립형)
# ════════════════════════════════════════════════════════════════════════════
HTML_TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CRYPTO CodeMap — 아키텍처·건강·검수 맵</title>
<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>
<style>
  :root{--bg:#0a121a;--panel:#0e141c;--panel2:#141c26;--line:#1e2937;--txt:#e8eef4;
    --muted:#8b98a8;--teal:#3fd0b0;--violet:#a98af6;--red:#e66464;--amber:#f0a848}
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;background:var(--bg);color:var(--txt);
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;
    font-size:13px;overflow:hidden}
  #app{display:flex;flex-direction:column;height:100%}
  header{display:flex;align-items:center;gap:14px;padding:9px 16px;background:var(--panel);
    border-bottom:1px solid var(--line);flex-wrap:wrap}
  header h1{font-size:15px;margin:0;font-weight:700;letter-spacing:.3px}
  header h1 .dot{color:var(--teal)}
  .grade{display:flex;align-items:center;gap:7px;background:var(--panel2);padding:4px 11px 4px 5px;border-radius:20px}
  .grade .g{width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;
    font-weight:800;font-size:15px;color:#08111a}
  .grade .sc{font-size:12px;color:var(--muted)}.grade .sc b{color:var(--txt);font-size:14px}
  .stat{color:var(--muted);font-size:12px}.stat b{color:var(--txt);font-weight:600}
  .grow{flex:1}
  .modes{display:flex;gap:3px;background:var(--panel2);padding:3px;border-radius:8px}
  .modes button{background:transparent;border:0;color:var(--muted);padding:5px 10px;border-radius:6px;
    cursor:pointer;font-size:12px;font-weight:600}
  .modes button.active{background:#22303f;color:var(--txt)}
  #search{background:var(--panel2);border:1px solid var(--line);color:var(--txt);border-radius:7px;
    padding:6px 10px;font-size:12px;width:150px;outline:none}
  #search:focus{border-color:var(--teal)}
  main{flex:1;display:flex;min-height:0}
  #graph{flex:1;position:relative;min-width:0}
  svg{width:100%;height:100%;display:block;cursor:grab}svg:active{cursor:grabbing}
  .link{stroke:#33465a;stroke-opacity:.2}
  .link.hl{stroke:var(--teal);stroke-opacity:.9;stroke-width:1.6px}
  .link.blast{stroke:var(--red);stroke-opacity:.7}
  .node circle{stroke:#0a121a;stroke-width:1px;cursor:pointer}
  .node.dim{opacity:.1}
  .node.sel circle{stroke:#fff;stroke-width:2.4px}
  .node.risky circle{stroke:#ffb020;stroke-width:1.6px}
  .node text{fill:var(--muted);font-size:9px;pointer-events:none;opacity:0}
  .node.show-label text{opacity:1;fill:var(--txt)}
  aside{width:340px;background:var(--panel);border-left:1px solid var(--line);
    display:flex;flex-direction:column;overflow:hidden}
  .tabs{display:flex;border-bottom:1px solid var(--line);flex:none}
  .tabs button{flex:1;background:transparent;border:0;border-bottom:2px solid transparent;color:var(--muted);
    padding:9px 4px;cursor:pointer;font-size:12px;font-weight:600}
  .tabs button.active{color:var(--txt);border-bottom-color:var(--teal)}
  .pane{flex:1;overflow:auto;padding:13px 14px;display:none}.pane.active{display:block}
  h3{margin:0 0 8px;font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted)}
  .lg-item{display:flex;align-items:center;gap:8px;padding:3px 2px;cursor:pointer;font-size:12px;user-select:none}
  .lg-item.off{opacity:.35}.sw{width:11px;height:11px;border-radius:3px;flex:none}
  .lg-item .cnt{margin-left:auto;color:var(--muted);font-size:11px}
  /* 건강 */
  .hcard{background:var(--panel2);border-radius:10px;padding:14px;margin-bottom:14px;text-align:center}
  .hcard .big{font-size:46px;font-weight:800;line-height:1}
  .hcard .lbl{color:var(--muted);font-size:12px;margin-top:3px}
  .ded{margin-top:6px}
  .ded .row{display:flex;align-items:center;gap:8px;font-size:12px;padding:5px 0;border-bottom:1px solid var(--line)}
  .ded .row .name{width:78px;color:var(--muted)}
  .ded .bar{flex:1;height:7px;background:#1a2432;border-radius:4px;overflow:hidden}
  .ded .bar i{display:block;height:100%;background:var(--red);border-radius:4px}
  .ded .row b{width:34px;text-align:right;color:var(--txt)}
  .ded .row.ok b{color:#3fb950}
  /* 이슈 */
  .iss{border:1px solid var(--line);border-radius:8px;margin-bottom:9px;overflow:hidden}
  .iss>summary{list-style:none;cursor:pointer;padding:9px 11px;display:flex;align-items:center;gap:8px;font-weight:600;font-size:12.5px}
  .iss>summary::-webkit-details-marker{display:none}
  .iss>summary .c{margin-left:auto;background:#1a2432;border-radius:20px;padding:1px 9px;font-size:11px;color:var(--txt)}
  .iss .body{padding:2px 11px 10px}
  .iss .it{padding:5px 0;border-top:1px solid var(--line);font-size:11.5px;cursor:pointer}
  .iss .it:hover{color:var(--teal)}
  .iss .it .sub{color:var(--muted);font-size:10.5px;word-break:break-all}
  .iss .it code{color:#f0c090;font-size:10.5px}
  .pill{width:9px;height:9px;border-radius:50%;flex:none;display:inline-block}
  /* 상세 */
  #detail .empty{color:var(--muted);font-size:12px;line-height:1.7}
  #detail h2{font-size:14px;margin:0 0 2px;word-break:break-all}
  #detail .path{color:var(--muted);font-size:11px;margin-bottom:10px;word-break:break-all}
  .badge{display:inline-block;padding:2px 8px;border-radius:20px;font-size:11px;font-weight:700;margin:0 6px 6px 0}
  .kv{display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--line);font-size:12px}
  .kv span:first-child{color:var(--muted)}.kv b{color:var(--txt);font-weight:600}
  .lst{margin:11px 0 0}.lst h4{margin:0 0 5px;font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted)}
  .lst a{display:block;color:#9fd0f5;text-decoration:none;font-size:11px;padding:2px 0;cursor:pointer;word-break:break-all}
  .lst a:hover{color:var(--teal)}
  .warn{color:var(--amber)}.crit{color:var(--red)}
  .hint{position:absolute;bottom:10px;left:12px;color:var(--muted);font-size:11px;
    background:rgba(10,18,26,.8);padding:5px 9px;border-radius:6px;border:1px solid var(--line)}
  .tooltip{position:absolute;pointer-events:none;background:#0a121aee;border:1px solid var(--line);
    border-radius:6px;padding:6px 9px;font-size:11px;color:var(--txt);opacity:0;transition:opacity .1s;max-width:260px}
</style>
</head>
<body>
<div id="app">
  <header>
    <h1><span class="dot">◆</span> CRYPTO CodeMap</h1>
    <div class="grade" id="grade"></div>
    <span class="stat">파일 <b id="s-files">0</b></span>
    <span class="stat">함수 <b id="s-fns">0</b></span>
    <span class="stat">의존성 <b id="s-edges">0</b></span>
    <span class="stat">LOC <b id="s-loc">0</b></span>
    <span class="grow"></span>
    <div class="modes" id="modes">
      <button data-mode="layer" class="active">레이어</button>
      <button data-mode="priority">검수급소</button>
      <button data-mode="risk">위험도</button>
      <button data-mode="complexity">복잡도</button>
      <button data-mode="churn">변경빈도</button>
      <button data-mode="blast">영향반경</button>
    </div>
    <input id="search" placeholder="파일 검색…">
  </header>
  <main>
    <div id="graph">
      <svg id="svg"></svg>
      <div class="hint">노드 클릭 = 영향반경·상세 · 이슈 탭에서 항목 클릭 = 해당 파일로 이동 · 빈곳 클릭 = 해제</div>
      <div class="tooltip" id="tip"></div>
    </div>
    <aside>
      <div class="tabs" id="tabs">
        <button data-tab="health" class="active">건강</button>
        <button data-tab="issues">이슈</button>
        <button data-tab="legend">범례</button>
        <button data-tab="detail">상세</button>
      </div>
      <div class="pane active" id="pane-health"></div>
      <div class="pane" id="pane-issues"></div>
      <div class="pane" id="pane-legend"></div>
      <div class="pane" id="pane-detail"><div class="empty">노드를 클릭하면 상세(레이어·검수급소·의존/피의존·이슈)가 여기 표시됩니다.</div></div>
    </aside>
  </main>
</div>
<script>
const DATA = __DATA_JSON__;
const NODES=DATA.nodes, EDGES=DATA.edges, LC=DATA.layer_colors, SC=DATA.severity_colors,
      GC=DATA.grade_colors, H=DATA.health, ISS=DATA.issues, SUM=DATA.summary;
const byId=new Map(); NODES.forEach(n=>byId.set(n.id,n));
const fwd=new Map(), rev=new Map();
NODES.forEach(n=>{fwd.set(n.id,[]);rev.set(n.id,[]);});
EDGES.forEach(e=>{fwd.get(e.source).push(e.target);rev.get(e.target).push(e.source);});

// 헤더
document.getElementById('s-files').textContent=SUM.files;
document.getElementById('s-fns').textContent=SUM.functions;
document.getElementById('s-edges').textContent=SUM.edges;
document.getElementById('s-loc').textContent=SUM.loc.toLocaleString();
document.getElementById('grade').innerHTML=
  `<div class="g" style="background:${GC[H.grade]}">${H.grade}</div>`
  +`<div class="sc">건강점수<br><b>${H.score}</b>/100</div>`;

let mode='layer';
const hiddenLayers=new Set();
const maxChurn=Math.max(1,d3.max(NODES,n=>n.churn)||1);
const maxBlast=Math.max(1,d3.max(NODES,n=>n.blast)||1);
const maxRisk=Math.max(1,d3.max(NODES,n=>n.risk)||1);
const maxCx=Math.max(1,d3.max(NODES,n=>n.complexity)||1);
const churnScale=d3.scaleSequential(d3.interpolateInferno).domain([0,maxChurn]);
const blastScale=d3.scaleSequential(d3.interpolateTurbo).domain([0,maxBlast]);
const riskScale=d3.scaleSequential(d3.interpolateYlOrRd).domain([0,maxRisk]);
const cxScale=d3.scaleSequential(d3.interpolatePlasma).domain([0,maxCx]);

function colorOf(n){
  if(mode==='layer')return LC[n.layer]||LC.other;
  if(mode==='priority')return SC[n.severity]||SC.none;
  if(mode==='risk')return n.risk?riskScale(0.15*maxRisk+0.85*n.risk):'#2b3542';
  if(mode==='complexity')return n.complexity>3?cxScale(n.complexity):'#2b3542';
  if(mode==='churn')return n.churn?churnScale(n.churn):'#26313f';
  if(mode==='blast')return n.blast?blastScale(n.blast):'#26313f';
  return '#586069';
}
const radius=n=>Math.max(4,Math.min(22,4+Math.sqrt(n.loc)/3));
const isRisky=n=>n.risk>=4;

// SVG
const svgEl=document.getElementById('svg'), svg=d3.select(svgEl);
let W=svgEl.clientWidth,Hh=svgEl.clientHeight;
const g=svg.append('g');
svg.call(d3.zoom().scaleExtent([0.12,5]).on('zoom',ev=>g.attr('transform',ev.transform)));
const link=g.append('g').selectAll('line').data(EDGES).join('line').attr('class','link');
const node=g.append('g').selectAll('g').data(NODES).join('g').attr('class','node');
node.append('circle').attr('r',radius).attr('fill',colorOf);
node.append('text').attr('dx',d=>radius(d)+2).attr('dy',3).text(d=>d.label);

const sim=d3.forceSimulation(NODES)
  .force('link',d3.forceLink(EDGES).id(d=>d.id).distance(38).strength(.5))
  .force('charge',d3.forceManyBody().strength(-95))
  .force('center',d3.forceCenter(W/2,Hh/2))
  .force('collide',d3.forceCollide().radius(d=>radius(d)+3))
  .force('x',d3.forceX(W/2).strength(.03)).force('y',d3.forceY(Hh/2).strength(.03))
  .on('tick',()=>{link.attr('x1',d=>d.source.x).attr('y1',d=>d.source.y).attr('x2',d=>d.target.x).attr('y2',d=>d.target.y);
    node.attr('transform',d=>`translate(${d.x},${d.y})`);});

node.call(d3.drag()
  .on('start',(ev,d)=>{if(!ev.active)sim.alphaTarget(.3).restart();d.fx=d.x;d.fy=d.y;})
  .on('drag',(ev,d)=>{d.fx=ev.x;d.fy=ev.y;})
  .on('end',(ev,d)=>{if(!ev.active)sim.alphaTarget(0);d.fx=null;d.fy=null;}));

const tip=document.getElementById('tip');
node.on('click',(ev,d)=>{ev.stopPropagation();select(d.id);})
    .on('mouseover',(ev,d)=>{tip.style.opacity=1;tip.innerHTML=
      `<b>${d.label}</b> · ${d.layer}${d.severity!=='none'?' · '+d.severity:''}<br>`
      +`LOC ${d.loc} · 함수 ${d.funcs} · 복잡도 ${d.complexity}<br>`
      +`의존 ${d.outdeg} · 피의존 ${d.indeg} · 영향 ${d.blast}`
      +(d.risk?`<br><span style="color:#f0a848">⚠ 위험 ${d.risk}`
        +(d.dead_fns.length?` · 죽은함수 ${d.dead_fns.length}`:'')
        +(d.god?' · God':'')+(d.in_cycle?' · 순환':'')
        +(d.security.length?` · 보안 ${d.security.length}`:'')+'</span>':'');
      posTip(ev);})
    .on('mousemove',posTip).on('mouseout',()=>tip.style.opacity=0);
function posTip(ev){tip.style.left=(ev.offsetX+14)+'px';tip.style.top=(ev.offsetY+8)+'px';}
svg.on('click',()=>select(null));

function reachRev(id){const seen=new Set(),st=[...rev.get(id)];
  while(st.length){const x=st.pop();if(seen.has(x))continue;seen.add(x);
    for(const p of rev.get(x))if(!seen.has(p))st.push(p);}return seen;}

let selected=null;
function select(id){
  selected=id;
  if(!id){node.classed('dim',false).classed('sel',false).classed('show-label',false);
    link.classed('hl',false).classed('blast',false);applyVisibility();return;}
  const blastSet=reachRev(id), deps=new Set(fwd.get(id)), keep=new Set([id,...blastSet,...deps]);
  node.classed('dim',n=>!keep.has(n.id)).classed('sel',n=>n.id===id)
      .classed('show-label',n=>keep.has(n.id));
  link.classed('blast',e=>(e.target.id===id||blastSet.has(e.target.id))&&(blastSet.has(e.source.id)||e.source.id===id))
      .classed('hl',e=>e.source.id===id||e.target.id===id);
  renderDetail(byId.get(id),blastSet,deps);
  showTab('detail');
}

function renderDetail(n){
  const el=document.getElementById('pane-detail');
  if(!n){el.innerHTML='<div class="empty">노드를 클릭하면 상세가 여기 표시됩니다.</div>';return;}
  const lc=LC[n.layer]||LC.other, sco=SC[n.severity]||SC.none;
  const sevLabel={S0:'S0·실행/브로커/킬스위치',S1:'S1·리스크/사이징/청산/손절',S2:'S2·포트폴리오/게이트',LEARN:'학습루프·최중검수',none:'급소 아님'}[n.severity];
  let health='';
  if(n.dead_fns.length) health+=`<div class="lst"><h4 class="crit">죽은 코드 후보 (호출 0)</h4>`
    +n.dead_fns.map(d=>`<a class="crit" style="cursor:default">${d.name}()  ·  L${d.line}</a>`).join('')+`</div>`;
  if(n.security.length) health+=`<div class="lst"><h4 class="crit">보안 발견</h4>`
    +n.security.map(s=>`<a style="cursor:default" class="${s.sev==='high'?'crit':'warn'}">[${s.sev}] ${s.title} · L${s.line}<div class="sub" style="color:var(--muted)"><code>${esc(s.code)}</code></div></a>`).join('')+`</div>`;
  el.innerHTML=`
    <h2>${n.label}.py</h2><div class="path">${n.id}</div>
    <span class="badge" style="background:${lc}22;color:${lc};border:1px solid ${lc}55">${n.layer}</span>
    <span class="badge" style="background:${sco}22;color:${sco};border:1px solid ${sco}66">${sevLabel}${n.zone?(' · '+n.zone):''}</span>
    ${n.god?'<span class="badge" style="background:#e6646422;color:#e66464">God 객체</span>':''}
    ${n.long?'<span class="badge" style="background:#f0a84822;color:#f0a848">Long file</span>':''}
    ${n.in_cycle?'<span class="badge" style="background:#e6646422;color:#e66464">⟲ 순환의존</span>':''}
    ${n.clevel==='critical'||n.clevel==='high'?`<span class="badge" style="background:#f0a84822;color:#f0a848">복잡도 ${n.clevel}</span>`:''}
    <div class="kv"><span>LOC</span><b class="${n.long?'warn':''}">${n.loc}</b></div>
    <div class="kv"><span>함수 / 클래스</span><b class="${n.god?'crit':''}">${n.funcs} / ${n.classes}</b></div>
    <div class="kv"><span>복잡도 (cyclomatic)</span><b class="${n.complexity>30?'crit':n.complexity>20?'warn':''}">${n.complexity} · ${n.clevel}</b></div>
    <div class="kv"><span>변경빈도(git churn)</span><b>${n.churn}</b></div>
    <div class="kv"><span>의존 (imports)</span><b class="${n.outdeg>8?'warn':''}">${n.outdeg}</b></div>
    <div class="kv"><span>피의존 (imported-by)</span><b>${n.indeg}</b></div>
    <div class="kv"><span>영향반경 (변경 파급)</span><b class="${n.blast>10?'crit':''}">${n.blast} 파일</b></div>
    ${health}
    ${listBlock('▲ 피의존 (이 파일을 import)',rev.get(n.id))}
    ${listBlock('▼ 의존 (이 파일이 import)',fwd.get(n.id))}`;
  el.querySelectorAll('a[data-id]').forEach(a=>a.onclick=()=>select(a.getAttribute('data-id')));
}
function listBlock(t,ids){
  if(!ids||!ids.length)return `<div class="lst"><h4>${t}</h4><a style="color:var(--muted);cursor:default">— 없음</a></div>`;
  const rows=ids.slice(0,40).map(id=>{const x=byId.get(id);return `<a data-id="${id}">${x?x.id:id}</a>`;}).join('');
  return `<div class="lst"><h4>${t} (${ids.length})</h4>${rows}${ids.length>40?`<a style="color:var(--muted);cursor:default">…외 ${ids.length-40}</a>`:''}</div>`;
}
function esc(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}

// ── 탭 ──
function showTab(t){
  document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('active',b.getAttribute('data-tab')===t));
  document.querySelectorAll('.pane').forEach(p=>p.classList.toggle('active',p.id==='pane-'+t));
}
document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>showTab(b.getAttribute('data-tab')));

// ── 건강 탭 ──
function renderHealth(){
  const rows=[['죽은코드',H.ded.dead,20,`${H.dead_pct}% (${H.total_dead}/${H.total_fns} 함수)`],
    ['순환의존',H.ded.circular,20,`${H.n_circular} 쌍`],
    ['God객체',H.ded.god,15,`${H.n_god} 파일 (함수>15)`],
    ['결합도',H.ded.coupling,15,`평균 ${H.avg_coup} (의존/파일)`],
    ['보안',H.ded.security,20,`고위험 ${H.n_high_sec} 건`]];
  document.getElementById('pane-health').innerHTML=
    `<div class="hcard"><div class="big" style="color:${GC[H.grade]}">${H.grade}</div>
       <div class="lbl">건강점수 <b style="color:var(--txt)">${H.score}</b> / 100</div></div>
     <h3>감점 내역 (codeflow calcHealth 이식)</h3><div class="ded">`
    +rows.map(([nm,v,mx,sub])=>`<div class="row ${v<=0?'ok':''}"><span class="name">${nm}</span>
        <div class="bar"><i style="width:${Math.min(100,v/mx*100)}%"></i></div>
        <b>${v>0?'−'+v:'0'}</b></div><div class="sub" style="font-size:10.5px;color:var(--muted);margin:-2px 0 4px 86px">${sub}</div>`).join('')
    +`</div><div class="sub" style="color:var(--muted);font-size:10.5px;margin-top:10px;line-height:1.6">
      100 − Σ감점.  A≥90·B≥80·C≥70·D≥60·F.  죽은코드는 최상위 미호출 함수(동적/프레임워크 진입점 제외) — 후보이므로 실코드 확인 권장.</div>`;
}

// ── 이슈 탭 ──
function issItem(html,onclick){return `<div class="it" ${onclick?`data-go="${onclick}"`:''}>${html}</div>`;}
function renderIssues(){
  const c=SUM.issue_counts;
  const secHigh=ISS.security.filter(s=>s.sev==='high').length;
  const blocks=[
    ['보안', c.security, '#e66464', ISS.security.map(s=>
      issItem(`<span class="pill" style="background:${s.sev==='high'?'#e66464':'#f0a848'}"></span> ${s.title}
        <div class="sub">${s.file} · L${s.line} · <code>${esc(s.code)}</code></div>`,s.file)), secHigh?`고위험 ${secHigh}`:''],
    ['순환의존', c.circular, '#e66464', ISS.circular.map(p=>
      issItem(`⟲ ${p[0].split('/').pop()} ↔ ${p[1].split('/').pop()}<div class="sub">${p[0]}<br>${p[1]}</div>`,p[0]))],
    ['죽은 코드 후보', c.dead, '#f0a848', ISS.dead.map(d=>
      issItem(`${d.name}()<div class="sub">${d.file} · L${d.line}</div>`,d.file))],
    ['God 객체 (함수>15)', c.god, '#e66464', ISS.god.map(x=>
      issItem(`${x.id.split('/').pop()} <span style="color:var(--muted)">${x.funcs} 함수 · ${x.loc} 줄</span><div class="sub">${x.id}</div>`,x.id))],
    ['고결합 (import>8)', c.coupled, '#f0a848', ISS.coupled.map(x=>
      issItem(`${x.id.split('/').pop()} <span style="color:var(--muted)">${x.fan_out} 의존</span><div class="sub">${x.id}</div>`,x.id))],
    ['고복잡도 (>30)', c.complex, '#f0a848', ISS.complex.map(x=>
      issItem(`${x.id.split('/').pop()} <span style="color:var(--muted)">복잡도 ${x.score}</span><div class="sub">${x.id}</div>`,x.id))],
    ['Long file (>500줄)', c.long, '#d8c84c', ISS.long.map(x=>
      issItem(`${x.id.split('/').pop()} <span style="color:var(--muted)">${x.loc} 줄</span><div class="sub">${x.id}</div>`,x.id))],
  ];
  document.getElementById('pane-issues').innerHTML=blocks.map(([title,n,col,items,note],i)=>
    `<details class="iss" ${i<2&&n?'open':''}><summary><span class="pill" style="background:${col}"></span>${title}
       ${note?`<span style="color:var(--muted);font-size:10.5px;margin-left:6px">${note}</span>`:''}
       <span class="c">${n}</span></summary>
       <div class="body">${n?items.slice(0,60).join(''):'<div class="it" style="color:var(--muted);cursor:default">— 없음 ✓</div>'}
       ${n>60?`<div class="it" style="color:var(--muted);cursor:default">…외 ${n-60}</div>`:''}</div></details>`).join('');
  document.querySelectorAll('#pane-issues .it[data-go]').forEach(it=>it.onclick=()=>select(it.getAttribute('data-go')));
}

// ── 범례 탭 ──
function renderLegend(){
  const el=document.getElementById('pane-legend');
  if(mode==='layer'){
    const cnt=SUM.layer_counts, order=Object.keys(LC).filter(k=>cnt[k]);
    el.innerHTML='<h3>레이어 (클릭 = 표시/숨김)</h3>'+order.map(k=>
      `<div class="lg-item ${hiddenLayers.has(k)?'off':''}" data-layer="${k}"><span class="sw" style="background:${LC[k]}"></span>${k}<span class="cnt">${cnt[k]}</span></div>`).join('');
    el.querySelectorAll('.lg-item').forEach(it=>it.onclick=()=>{const k=it.getAttribute('data-layer');
      hiddenLayers.has(k)?hiddenLayers.delete(k):hiddenLayers.add(k);it.classList.toggle('off');applyVisibility();});
  }else if(mode==='priority'){
    const c=SUM.sev_counts;
    el.innerHTML='<h3>검수 급소 (review_stack.md)</h3>'+[['S0','실행·브로커·킬스위치'],['S1','리스크·사이징·청산·손절'],['S2','포트폴리오·게이트'],['LEARN','학습루프(최중검수)'],['none','급소 아님']].map(([k,l])=>
      `<div class="lg-item"><span class="sw" style="background:${SC[k]}"></span>${l}<span class="cnt">${c[k]||0}</span></div>`).join('');
  }else if(mode==='risk'){
    el.innerHTML=`<h3>위험도 히트맵</h3><div class="lg-item"><span class="sw" style="background:#2b3542"></span>깨끗</div>
      <div class="lg-item"><span class="sw" style="background:${riskScale(maxRisk*0.5)}"></span>중간</div>
      <div class="lg-item"><span class="sw" style="background:${riskScale(maxRisk)}"></span>높음 (최대 ${maxRisk})</div>
      <div class="sub" style="color:var(--muted);font-size:11px;margin-top:8px;line-height:1.6">위험 = 순환·God·Long·죽은함수·복잡도·보안 합성. 테두리 노랑 = 위험≥4</div>`;
  }else if(mode==='complexity'){
    el.innerHTML=`<h3>복잡도 (cyclomatic)</h3><div class="lg-item"><span class="sw" style="background:#2b3542"></span>단순</div>
      <div class="lg-item"><span class="sw" style="background:${cxScale(maxCx*0.5)}"></span>중간</div>
      <div class="lg-item"><span class="sw" style="background:${cxScale(maxCx)}"></span>높음 (최대 ${maxCx})</div>`;
  }else if(mode==='churn'){
    el.innerHTML=`<h3>변경빈도 (git churn)</h3><div class="lg-item"><span class="sw" style="background:${churnScale(0)}"></span>낮음</div>
      <div class="lg-item"><span class="sw" style="background:${churnScale(maxChurn)}"></span>높음 (최대 ${maxChurn})</div>
      <div class="sub" style="color:var(--muted);font-size:11px;margin-top:6px">자주 바뀐 파일 = 버그·리스크 집중</div>`;
  }else{
    el.innerHTML=`<h3>영향반경 (blast radius)</h3><div class="lg-item"><span class="sw" style="background:${blastScale(0)}"></span>적음</div>
      <div class="lg-item"><span class="sw" style="background:${blastScale(maxBlast)}"></span>많음 (최대 ${maxBlast})</div>
      <div class="sub" style="color:var(--muted);font-size:11px;margin-top:6px">이 파일 변경 시 영향받는 파일 수</div>`;
  }
}
function applyVisibility(){
  node.style('display',n=>hiddenLayers.has(n.layer)?'none':null);
  link.style('display',e=>(hiddenLayers.has(e.source.layer)||hiddenLayers.has(e.target.layer))?'none':null);
}

// ── 검색 ──
document.getElementById('search').addEventListener('input',e=>{
  const q=e.target.value.trim().toLowerCase();
  if(!q){if(!selected){node.classed('dim',false).classed('show-label',false);}return;}
  node.classed('dim',n=>!n.id.toLowerCase().includes(q)).classed('show-label',n=>n.id.toLowerCase().includes(q));
});

// ── 모드 전환 ──
document.querySelectorAll('#modes button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('#modes button').forEach(x=>x.classList.remove('active'));
  b.classList.add('active');mode=b.getAttribute('data-mode');
  node.select('circle').attr('fill',colorOf);
  node.classed('risky',n=>mode==='risk'&&isRisky(n));
  renderLegend();showTab('legend');
});

renderHealth();renderIssues();renderLegend();
window.addEventListener('resize',()=>{W=svgEl.clientWidth;Hh=svgEl.clientHeight;
  sim.force('center',d3.forceCenter(W/2,Hh/2));sim.alpha(.2).restart();});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    sys.exit(main())
