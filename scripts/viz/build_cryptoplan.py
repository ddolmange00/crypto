#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""docs/cryptoplan.html 단일 생성 통로 (손으로 고치지 않는다 — 재생성만).

입력 (이것만 읽는다):
    STRATEGY.md · PLAN.md · plan/scenario_first_v3.md · aibrain/state/STATUS.md · CHANGELOG.md · docs/research/README.md
    + rust/Cargo.toml [workspace] members 와 각 crate 의 Cargo.toml · src/ · tests/ .rs (v3 crate 노드)
    + CHANGELOG 가 인용한 커밋 해시의 `git log -1 --format=%s --stat <hash>` (생성 시 1회)

규격 = ~/aibrain/main/instructions/PROJECT_LAYOUT.md §7 · 시각 문법 = ~/aibrain/domains/create/web/design-grammar.md
화면 명세 = lead 승인본(2026-09-16) 절 9개 · 진행률 3배지 = plan/scenario_first_v3.md §0-1·§0-3 (D08-b).

실행:
    python scripts/viz/build_cryptoplan.py              # docs/cryptoplan*.html 5장 재생성 (exit 0)
    python scripts/viz/build_cryptoplan.py --check      # HTML 을 쓰지 않는다. 파싱 실패·증거 없는 `완료`·
                                                        # 문서 간 상태 불일치가 하나라도 있으면 exit 1
    python scripts/viz/build_cryptoplan.py --json PATH  # SCR-05 진행률 JSON 만 쓴다(HTML 을 쓰지 않는다, 예: ui/desk/preview-live/progress.json)
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
CHAR_BUDGET = 120_000

# 5장 배치 (대표님 2026-09-16 지시 "한 페이지에 큰그림 한페이지에 계획").
# 절 번호·내용·데이터 원천은 그대로, 배치만 나눈다. 파일명 `cryptoplan.html` = 규격 §7 유지.
P_COVER = "cryptoplan.html"
P_BIG = "cryptoplan-bigpicture.html"
P_STRAT = "cryptoplan-strategy.html"
P_PLAN = "cryptoplan-plan.html"
P_CODE = "cryptoplan-code.html"
PAGES = [
    (P_COVER, "표지", "지금 어디까지 왔고 무엇이 되면 끝인가 + 네 장 안내", ["1", "2"]),
    (P_BIG, "큰 그림", "v3 crate 지도, 매매 파이프라인 10단 다이어그램과 레인별 호출 순서", ["3"]),
    (P_STRAT, "전략", "플레이북 PB01~05 × 무기 19 × 코드, 그리고 반례 판정", ["4", "6"]),
    (P_PLAN, "계획", "체크포인트 10행·작업 ID·결정 대기, 그리고 완성된 사항", ["5", "8"]),
    (P_CODE, "코드 지도", "패키지별 모듈 전수·데드코드 판정, 그리고 근거·출처", ["7", "9"]),
]
SECTION_PAGE = {key: name for name, _label, _desc, keys in PAGES for key in keys}

# ---------------------------------------------------------------- 원본 읽기


def read_source(rel: str):
    path = ROOT / rel
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


# build() 1회분 — 화면에 '없음' 블록으로 나간 원본 결손·파싱 실패. --check 가 parse_failures 로 센다.
PARSE_FAILURES: list[str] = []


def missing_block(label: str, rel: str, todo: str) -> str:
    PARSE_FAILURES.append("%s 없음 — %s" % (label, rel))
    return (
        '<div class="empty"><b>%s 없음</b>'
        '<div class="k2">만들 절대경로: <code>%s</code></div>'
        '<div class="k2">먼저 할 일: %s</div></div>'
        % (esc(label), esc(str((ROOT / rel).as_posix())), esc(todo))
    )


def parse_fail(what: str, where: str, todo: str) -> str:
    PARSE_FAILURES.append("%s 파싱 실패 — %s" % (what, where))
    return (
        '<div class="empty"><b>%s 없음 (파싱 실패)</b>'
        '<div class="k2">찾은 곳: <code>%s</code></div>'
        '<div class="k2">먼저 할 일: %s</div></div>'
        % (esc(what), esc(where), esc(todo))
    )


# ---------------------------------------------------------------- 마크다운


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


_CODE = re.compile(r"`([^`]+)`")
_MDLINK_HTTP = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_MDLINK_ANY = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_BARE_URL = re.compile(r"(?<!\S)(https?://[^\s<>\"]+)")


def md_inline(text: str) -> str:
    """셀·문단 1개분 인라인 마크다운 → HTML. 외부 요청 0 (a href 는 요청이 아니다)."""
    out = esc(text)
    stash: list[str] = []

    def keep(m: "re.Match[str]") -> str:
        stash.append(m.group(1))
        return "\x00%d\x00" % (len(stash) - 1)

    out = _CODE.sub(keep, out)
    out = _MDLINK_HTTP.sub(r'<a href="\2" rel="noopener noreferrer">\1</a>', out)
    out = _MDLINK_ANY.sub(r"\1", out)
    out = _BOLD.sub(r"<b>\1</b>", out)
    out = _BARE_URL.sub(r'<a href="\1" rel="noopener noreferrer">\1</a>', out)
    for i, code in enumerate(stash):
        out = out.replace("\x00%d\x00" % i, "<code>%s</code>" % code)
    return out


def split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


_SEP = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")


def normalize(cells: list[str], width: int) -> list[str]:
    cells = list(cells)
    while len(cells) > width and cells and cells[-1] == "":
        cells.pop()
    if len(cells) > width:
        cells = cells[: width - 1] + [" ".join(cells[width - 1 :])]
    while len(cells) < width:
        cells.append("")
    return cells


def parse_tables(chunk: str):
    """(헤더, 행들) 목록. 헤더 행 + 구분 행 + 셀 `|` 이스케이프 없음 가정."""
    tables = []
    if not chunk:
        return tables
    lines = chunk.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("|") and i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            header = split_row(line)
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(normalize(split_row(lines[i]), len(header)))
                i += 1
            tables.append((header, rows))
        else:
            i += 1
    return tables


def table_html(header, rows, cls="t", cell=None, row_attr=None) -> str:
    """`</td>`·`</tr>` 는 HTML5 선택적 종료 태그 — 생략해 문자수를 줄인다."""
    buf = ['<div class="sc"><table class="%s"><thead><tr>' % cls]
    buf.extend("<th>%s" % md_inline(h) for h in header)
    buf.append("</tr></thead><tbody>")
    for r_i, row in enumerate(rows):
        attr = row_attr(r_i, row) if row_attr else ""
        buf.append("<tr%s>" % attr)
        for c_i, text in enumerate(row):
            rendered = cell(r_i, c_i, text, header[c_i]) if cell else md_inline(text)
            buf.append("<td>%s" % rendered)
    buf.append("</tbody></table></div>")
    return "".join(buf)


def render_md(chunk: str, h_level: int = 4, table_cls: str = "t") -> str:
    """산문·표·목록·인용·코드펜스를 그대로 렌더한다 (절 헤딩은 h{h_level})."""
    if not chunk:
        return ""
    out: list[str] = []
    lines = chunk.splitlines()
    i = 0
    para: list[str] = []
    bullets: list[str] = []

    def flush():
        if para:
            out.append("<p>%s</p>" % md_inline(" ".join(para)))
            para.clear()
        if bullets:
            out.append("<ul>%s</ul>" % "".join("<li>%s" % md_inline(b) for b in bullets))
            bullets.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            i += 1
            block = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            out.append("<pre>%s</pre>" % esc("\n".join(block)))
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            flush()
            header = split_row(line)
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(normalize(split_row(lines[i]), len(header)))
                i += 1
            out.append(table_html(header, rows, cls=table_cls))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush()
            out.append("<h%d>%s</h%d>" % (h_level, md_inline(m.group(2)), h_level))
            i += 1
            continue
        if stripped.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>%s</blockquote>" % md_inline(" ".join(quote)))
            continue
        m = re.match(r"^[-*]\s+(.*)$", stripped)
        if m:
            if para:
                out.append("<p>%s</p>" % md_inline(" ".join(para)))
                para.clear()
            bullets.append(m.group(1))
            i += 1
            continue
        m = re.match(r"^\d+\.\s+(.*)$", stripped)
        if m:
            if para:
                out.append("<p>%s</p>" % md_inline(" ".join(para)))
                para.clear()
            bullets.append(m.group(1))
            i += 1
            continue
        if not stripped or stripped == "---":
            flush()
            i += 1
            continue
        if bullets:
            out.append("<ul>%s</ul>" % "".join("<li>%s" % md_inline(b) for b in bullets))
            bullets.clear()
        para.append(stripped)
        i += 1
    flush()
    return "".join(out)


def slice_section(text: str, start: str, end: str | None):
    """start 정규식 매치 지점부터 end 매치 직전까지 (헤딩 포함)."""
    if not text:
        return None
    m = re.search(start, text, re.M)
    if not m:
        return None
    rest = text[m.start() :]
    if end:
        m2 = re.search(end, rest[1:], re.M)
        if m2:
            return rest[: m2.start() + 1]
    return rest


# ---------------------------------------------------------------- 신호·점


def dot(kind: str) -> str:
    return '<i class="d %s"></i>' % kind


def stage_id(stage: str) -> str:
    """단계 키 → 패널 앵커 조각 (research/learn → research-learn)."""
    return stage.replace("/", "-")


def pkg_anchor(pkg: str) -> str:
    """§16 패키지 → 코드 지도 장의 앵커 id (장 사이 링크가 끊기지 않게 절대 앵커로 쓴다)."""
    name = (pkg or "root").strip(" `/")
    if not name:
        name = "root"
    if name.startswith("research"):
        name = "research"
    return "pkg-" + name.replace("/", "-")


# PLAN ID = I20 · D08-b · R07-a · I32-p … (접미 -a~-f·-p). 앞뒤가 글자·하이픈이면 ID 가 아니다
# (LAB-R00 · href="#id-I20" 안의 I20 은 건너뛴다).
ID_TOKEN = r"[IDR]\d{2}(?:-[a-z])?"
_ID_REF = re.compile(r"(?<![\w-])(%s)(?![\w-])" % ID_TOKEN)
# 반례 T01~T137 (+ 층 접미 c · 변형 a/b · ′). 앵커는 번호만(T112c → #T112). '#' 뒤는 이미 링크.
_T_REF = re.compile(r"(?<![\w#-])T(\d{2,3})([a-z]?)(?!\w)")


def link_plan_ids(markup: str) -> str:
    """본문 안의 PLAN ID → 계획 장 절대 앵커. §2 표에 없는 ID 는 글자 그대로 둔다 (죽은 링크 0).

    `I35-a` 처럼 §2 에 없는 접미 ID 는 본 ID(`I35`)만 링크하고 접미는 글자로 남긴다.
    """

    def repl(m: "re.Match[str]") -> str:
        token = m.group(1)
        if token in PLAN_OPEN_IDS:
            return '<a href="%s#id-%s">%s</a>' % (P_PLAN, token, token)
        base = token.split("-")[0]
        if base != token and base in PLAN_OPEN_IDS:
            return '<a href="%s#id-%s">%s</a>%s' % (P_PLAN, base, base, token[len(base):])
        return token

    return _ID_REF.sub(repl, markup)


def link_t_ids(markup: str) -> str:
    """본문 안의 반례 T 번호 → 전략 장 절 6 의 그 행. 반례 표(TEST-01·TEST-03)에 없는 번호는 글자 그대로."""

    def repl(m: "re.Match[str]") -> str:
        anchor = "T" + m.group(1)
        if anchor not in T_ANCHORS:
            return m.group(0)
        return '<a href="%s#%s">%s</a>' % (P_STRAT, anchor, m.group(0))

    return _T_REF.sub(repl, markup)


def status_dot(symbol: str) -> str:
    if symbol.startswith("\u25cf"):  # ●
        return dot("ok")
    if symbol.startswith("\u2715") or symbol.startswith("\u25d0"):  # ✕ ◐
        return dot("no")
    return dot("mid")


# ---------------------------------------------------------------- 자료 적재

STRATEGY = read_source("STRATEGY.md")
PLAN = read_source("PLAN.md")
PLAN_DETAIL_REL = "plan/scenario_first_v3.md"
PLAN_DETAIL = read_source(PLAN_DETAIL_REL)
STATUS = read_source("aibrain/state/STATUS.md")
CHANGELOG = read_source("CHANGELOG.md")
RESEARCH = read_source("docs/research/README.md")

STAGES = [
    ("01", "market_data", "market_data"),
    ("02", "structure", "structure"),
    ("03", "strategies", "strategies"),
    ("04", "setup", "setup"),
    ("05", "entry", "entry"),
    ("06", "risk", "risk"),
    ("07", "execution", "execution"),
    ("08", "position", "position"),
    ("09", "research/learn", "research/learn"),
    ("10", "research/replay", "research/replay"),
]


def strategy_chunk(start: str, end: str | None):
    return slice_section(STRATEGY, start, end)


def counter_tables():
    """§13 반례 원문 표 2개: TEST-01(T01~T42, 판정은 TEST-02) · TEST-03(T43~T137, 표에 판정 열 없음).

    반환 = (TEST-01 (헤더, 행) | None, TEST-03 본문 | None, TEST-03 (헤더, 행) | None).
    """
    t1 = parse_tables(strategy_chunk(r"^### TEST-01 · ", r"^#### TEST-02 · ") or "")
    body3 = doc_block("TEST-03 · ", include_deeper=False)
    t3 = parse_tables(body3 or "")
    return (t1[0] if t1 else None), body3, (t3[0] if t3 else None)


def counter_ids() -> set:
    """전략 장 절 6 이 행 앵커로 싣는 T 번호 전부 (T 링크는 이 집합 안에서만 건다)."""
    t1, _body3, t3 = counter_tables()
    return {row[0].strip("*` ") for table in (t1, t3) if table for row in table[1]}


# §16 패키지별 표 -------------------------------------------------

def parse_code_map():
    """{'16-2': {'title':..., 'pkg':..., 'canon':..., 'header':[], 'rows':[]}}"""
    chunk = strategy_chunk(r"^## §16\. ", r"^## §17\. ")
    packages = {}
    if not chunk:
        return packages, None
    heads = list(re.finditer(r"^### §16-(\d+)\.\s*(.*)$", chunk, re.M))
    for idx, m in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(chunk)
        body = chunk[m.start() : end]
        title = m.group(2).strip()
        pkg = ""
        pm = re.search(r"`([^`]+)`", title)
        if pm:
            pkg = pm.group(1)
        canon = ""
        cm = re.search(r"—\s*(정본 .*)$", title)
        if cm:
            canon = cm.group(1)
        declared = 0
        dm = re.search(r"\((\d+)", title)
        if dm:
            declared = int(dm.group(1))
        tables = parse_tables(body)
        packages["16-%s" % m.group(1)] = {
            "num": int(m.group(1)),
            "title": title,
            "pkg": pkg,
            "canon": canon,
            "declared": declared,
            "body": body,
            "header": tables[0][0] if tables else [],
            "rows": tables[0][1] if tables else [],
        }
    return packages, chunk


CODE_MAP, SEC16 = parse_code_map()

PKG_SECTION = {
    "market_data": "16-2",
    "structure": "16-3",
    "strategies": "16-4",
    "setup": "16-5",
    "entry": "16-6",
    "risk": "16-7",
    "execution": "16-8",
    "position": "16-9",
}


def stage_rows(stage: str):
    if stage in PKG_SECTION:
        pack = CODE_MAP.get(PKG_SECTION[stage])
        return pack["rows"] if pack else []
    pack = CODE_MAP.get("16-10")
    if not pack:
        return []
    want = "replay/" if stage.endswith("replay") else "learn/"
    other = "learn/" if want == "replay/" else "replay/"
    picked = []
    for row in pack["rows"]:
        name = row[0]
        if want in name and other not in name:
            picked.append(row)
    return picked


def dead_count(rows, header) -> int:
    try:
        col = header.index("상태")
    except ValueError:
        return 0
    n = 0
    for row in rows:
        cell = row[col]
        if cell.startswith("\u2715") or cell.startswith("\u25d0"):
            n += 1
    return n


# §2 계약 객체 · 영역 입출력 --------------------------------------

AREA_OF: dict = {}


def parse_area_io():
    """§2 7영역 표 → {영역: (입력, 출력)} (팝업 미니 다이어그램의 원천)."""
    chunk = strategy_chunk(r"^### 새 큰 그림", r"^##### 7영역")
    result = {}
    tables = parse_tables(chunk or "")
    if not tables:
        return result
    header, rows = tables[0]
    try:
        i_in = header.index("입력")
        i_out = header.index("출력")
    except ValueError:
        return result
    for row in rows:
        result[row[0].split("(")[0].strip()] = (row[i_in], row[i_out])
    return result


def parse_contracts():
    chunk = strategy_chunk(r"^##### 7영역 ↔ 현행 코드 10단", r"^### 용어를 고정한다")
    result = {}
    if not chunk:
        return result, None
    tables = parse_tables(chunk)
    if not tables:
        return result, chunk
    header, rows = tables[0]
    try:
        p_i = header.index("코드 패키지")
        c_i = next(i for i, h in enumerate(header) if h.startswith("계약 객체"))
    except (ValueError, StopIteration):
        return result, chunk
    for row in rows:
        for token in [t.strip(" `") for t in re.split(r"→|·", row[p_i]) if t.strip(" `")]:
            AREA_OF.setdefault(token.split("<")[0].rstrip("/"), row[0].split("(")[0].strip())
    for row in rows:
        pkgs = [p.strip(" `") for p in re.split(r"→|·", row[p_i]) if p.strip(" `")]
        contracts = [c.strip() for c in row[c_i].split(" · ") if c.strip()]
        if len(pkgs) == 1:
            result[pkgs[0].rstrip("/")] = " · ".join(contracts)
            continue
        for i, pkg in enumerate(pkgs):
            key = pkg.rstrip("/")
            if len(pkgs) == len(contracts):
                result[key] = contracts[i]
            else:
                result[key] = contracts[0] if i == 0 and contracts else "—"
    return result, chunk


CONTRACTS, SEC2_CHUNK = parse_contracts()
AREA_IO = parse_area_io()


def contract_of(stage: str) -> str:
    for key, value in CONTRACTS.items():
        base = key.split("<")[0].rstrip("/")
        if base == stage or key.rstrip("/") == stage:
            return value
    return "—"


def contract_names(stage: str) -> str:
    raw = contract_of(stage)
    names = [c for c in re.findall(r"`([^`]+)`", raw) if "/" not in c and ":" not in c]
    return " · ".join(names) if names else "—"


# §14 → PLAN ID ---------------------------------------------------

_STAGE_TOKEN = re.compile(
    r"\b(research/learn|research/replay|market_data|structure|strategies|setup|entry|risk|execution|position"
    r"|storage|app)/"
)


def parse_family_tables():
    chunk = strategy_chunk(r"^## §14\. ", r"^## §15\. ")
    sections = {}
    if not chunk:
        return sections, None
    heads = list(re.finditer(r"^### §14-(\d+)\.\s*(.*)$", chunk, re.M))
    for idx, m in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(chunk)
        body = chunk[m.start() : end]
        tables = parse_tables(body)
        sections["14-%s" % m.group(1)] = {
            "num": int(m.group(1)),
            "title": m.group(2).strip(),
            "body": body,
            "header": tables[0][0] if tables else [],
            "rows": tables[0][1] if tables else [],
        }
    return sections, chunk


FAMILY, SEC14 = parse_family_tables()


def plan_ids_by_stage():
    mapping = {stage: set() for _, stage, _ in STAGES}
    mapping["storage"] = set()
    mapping["app"] = set()
    for key, data in FAMILY.items():
        if not data["rows"]:
            continue
        for row in data["rows"]:
            ids = set(_ID_REF.findall(row[-1]))
            if not ids:
                continue
            text = " ".join(row)
            for token in set(_STAGE_TOKEN.findall(text)):
                if token in mapping:
                    mapping[token] |= ids
    return mapping


# 단계별 완성 목표 패널 (절 3 다이어그램 A 노드 클릭) ---------------


def doc_block(name: str, include_deeper: bool = True):
    """정본 헤딩 하나 + 그 본문을 원문 그대로 잘라낸다. 못 찾으면 None."""
    if not STRATEGY:
        return None
    m = re.search(r"^(#{2,4})\s+" + re.escape(name), STRATEGY, re.M)
    if not m:
        return None
    level = len(m.group(1))
    stop = level if include_deeper else 6
    rest = STRATEGY[m.end(0) :]
    nxt = re.search(r"^#{1,%d}\s+" % stop, rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    return STRATEGY[m.start(0) : m.end(0)] + body


def completion_test(section_heading: str):
    """`**완료 시험:**` 문단 (그 절 안에서만)."""
    chunk = strategy_chunk(r"^%s" % re.escape(section_heading), r"^## §\d+\. ")
    if not chunk:
        return None
    for line in chunk.splitlines():
        if line.strip().startswith("**완료 시험:**"):
            return line.strip()
    return None


def pbcore_row(label: str):
    """§5 PB-CORE 표에서 한 항목 행만 (원문 셀 그대로)."""
    block = doc_block("PB-CORE", include_deeper=False)
    if not block:
        return None
    tables = parse_tables(block)
    if not tables:
        return None
    header, rows = tables[0]
    for row in rows:
        if row[0].strip().strip("*") == label:
            return table_html(header, [row])
    return None


# 노드 → 정본 절 (lead 승인 배치 2026-09-16). "완료 시험"은 패널 맨 위에 강조한다.
STAGE_PANEL_SPEC = {
    "market_data": ("§3 OBS-01~OBS-04·OBS-07", "## §3. 시장관측·구조의 목표 상태",
                    [("b", "OBS-01"), ("b", "OBS-02"), ("b", "OBS-03"), ("b", "OBS-04"), ("b", "OBS-07")]),
    "structure": ("§3 OBS-05·OBS-06", "## §3. 시장관측·구조의 목표 상태",
                  [("b", "OBS-05"), ("b", "OBS-06")]),
    "strategies": ("§5 PB-CORE · §4 STATE-03·STATE-04", "## §4. 시장상태·국면·경쟁 가설",
                   [("s", "PB-CORE"), ("p", "트리거 사건 표·ε·필수/보조 논리 = 05 entry 패널(§5 공통 트리거 문법) — 같은 원문을 두 번 싣지 않는다."),
                    ("b", "STATE-03"), ("b", "STATE-04")]),
    "setup": ("§5 PB-CORE 시나리오 항목 · §2 부분 관측·재계획 · §12 PARAM-01", None,
              [("r", "시나리오"), ("b", "부분 관측·재계획"), ("b", "PARAM-01")]),
    "entry": ("§5 공통 트리거 문법", None, [("b", "공통 트리거 문법")]),
    "risk": ("§8 RISK-01~RISK-06", "## §8. 포트폴리오·리스크·사이징",
             [("b", "RISK-01"), ("b", "RISK-02"), ("b", "RISK-03"), ("b", "RISK-04"), ("b", "RISK-05"), ("b", "RISK-06")]),
    "execution": ("§9 EXEC-01~EXEC-04 · ACCOUNT-01", "## §9. 집행·보호·회계·복구",
                  [("b", "EXEC-01"), ("b", "EXEC-02"), ("b", "EXEC-03"), ("b", "EXEC-04"), ("b", "ACCOUNT-01")]),
    "position": ("§6 MGMT-01~MGMT-06", None,
                 [("b", "MGMT-01"), ("b", "MGMT-02"), ("b", "MGMT-03"), ("b", "MGMT-04"), ("b", "MGMT-05"), ("b", "MGMT-06")]),
    "research/learn": ("§10 EVID-01·EVID-03~EVID-06", None,
                       [("b", "EVID-01"), ("b", "EVID-03"), ("b", "EVID-04"), ("b", "EVID-05"), ("b", "EVID-06")]),
    "research/replay": ("§10 EVID-02 · §7 LAB-R00·LAB-R01", None,
                        [("b", "EVID-02"), ("b", "LAB-R00"), ("b", "LAB-R01"), ("b", "반드시 비교할 기준선")]),
    "storage": ("§9 EXEC-05·ACCOUNT-01 · §3 OBS-07", None,
                [("b", "EXEC-05"), ("b", "OBS-07"), ("b", "ACCOUNT-01")]),
    "app": ("§11 OPS-01~OPS-04", None,
            [("b", "OPS-01"), ("b", "OPS-02"), ("b", "OPS-03"), ("b", "OPS-04")]),
}


def t_ids_by_package():
    """§13 TEST-02 판정표의 '구현' 열이 가리키는 패키지 → 반례 T 목록."""
    chunk = strategy_chunk(r"^#### TEST-02 · ", r"^#### 계약 실재 확인")
    mapping = {}
    if not chunk:
        return mapping
    tables = parse_tables(chunk)
    if not tables:
        return mapping
    header, rows = tables[0]
    try:
        impl = header.index("구현")
    except ValueError:
        return mapping
    for row in rows:
        tid = row[0].strip("*` ")
        for token in set(_STAGE_TOKEN.findall(row[impl])):
            mapping.setdefault(token, []).append(tid)
    return mapping


# PLAN ------------------------------------------------------------

def plan_tables(text: str | None):
    result = {}
    if not text:
        return result
    slice0 = slice_section(text, r"^## 0\. ", r"^## 1\. ")
    slice1 = slice_section(text, r"^## 1\. ", r"^## 2\. ")
    slice2 = slice_section(text, r"^## 2\. ", r"^## 3\. ")
    slice3 = slice_section(text, r"^## 3\. ", r"^## 4\. ")
    for name, chunk in (("0", slice0), ("1", slice1), ("2", slice2), ("3", slice3)):
        tables = parse_tables(chunk or "")
        result[name] = tables[0] if tables else None
        result[name + "_chunk"] = chunk
    return result


PLAN_T = plan_tables(PLAN)
PLAN_OPEN_IDS: dict[str, str] = {}
if PLAN_T.get("2"):
    _h2, _r2 = PLAN_T["2"]
    try:
        _idc = _h2.index("ID")
        _stc = _h2.index("상태")
    except ValueError:
        _idc, _stc = 0, len(_h2) - 1
    for _row in _r2:
        PLAN_OPEN_IDS[_row[_idc].strip("*` ")] = _row[_stc]
T_ANCHORS = counter_ids()


# ---------------------------------------------------------------- 진행률 3배지 (D08-b)
# 정의 = plan §0-1(설계·플랫폼·경제성 세 배지, 합치지 않는다) · §0-3(다음 눈금 g/n, n 은 0% 에서 동결) ·
# PLAN §1(화면 % = `완료` 행 수 ÷ 10). 상태의 원천 = PLAN.md §1·§2·§3 표. check 목록·동결 n = plan §0-3·§1.

S_TODO, S_ACTIVE, DONE, S_LOCK = "⬜", "🟡", "완료", "🔒"  # 미착수 · 진행 · 완료 (PLAN §1 범례) · 🔒 (CHECKLIST 범례)
STATE_SYMBOLS = (S_TODO, S_ACTIVE, DONE, S_LOCK)
NOT_STARTED = (S_TODO, S_LOCK)
RUNG_PCTS = tuple(range(10, 101, 10))
# 경제성 판정 기록의 소유 ID = plan §1-9 C90-07(M0 판정)·C90-08(M1 판정 기록). 상태 집합 = plan §7.
ECONOMICS_OWNER = "I33"
_M_STATE = re.compile(
    r"(?<![\w-])M([0-3])\s*[=:]?\s*(NOT_RUN|PENDING_FORWARD(?:\([^)]*\))?|PASS|FAIL|INCONCLUSIVE"
    r"|SAMPLE_INSUFFICIENT|DATA_UNAVAILABLE)(?!\w)"
)
# check 표기 = plan §0-2 `C<눈금>-<nn>` 과 묶음 `C10-07~10·12` · `C100-01~03`.
_CHECK_EXPR = re.compile(r"(?<![\w-])C(\d{2,3})-(\d{2}(?:~\d{2})?(?:·\d{2}(?:~\d{2})?)*)")
# PLAN §2 상태 칸은 check 바로 뒤의 세 표기만 상태로 읽는다: `C10-05 green` · `C10-02 red` · `C00-09(D08-b)만 열림`.
_DECL_TAIL = re.compile(r"[\s*]*(?:\([^()]*\))?\s*(?:(green|red)(?![A-Za-z])|(만\s*열림))")
# plan §1 '포함 ID · check' 칸의 `I20(C10-01~03·14)` · `R05·R07-a(C90-03)` 묶음.
_OWNER_GROUP = re.compile(r"(?<![\w-])((?:%s)(?:·(?:%s))*)\(([^)]*)\)" % (ID_TOKEN, ID_TOKEN))
# 증거 = `pipeline/results/session_*.md` (plan §0-2 green 조건 2 · §0-4).
_SESSION = re.compile(r"(?:pipeline/results/)?(session_[\w.\-]+?\.md)")


def expand_check_match(m: "re.Match[str]") -> list[str]:
    tick = m.group(1)
    out = []
    for item in m.group(2).split("·"):
        lo, _sep, hi = item.partition("~")
        out.extend("C%s-%02d" % (tick, n) for n in range(int(lo), int(hi or lo) + 1))
    return out


def expand_checks(text: str) -> list[str]:
    """`C10-07~10 · C10-12` → C10-07 · C10-08 · C10-09 · C10-10 · C10-12 (등장 순서, 중복 제거)."""
    out: list[str] = []
    for m in _CHECK_EXPR.finditer(text or ""):
        out.extend(c for c in expand_check_match(m) if c not in out)
    return out


def check_tick(cid: str) -> int:
    return int(cid[1:].split("-")[0])


def state_token(cell: str):
    """상태 칸 맨 앞 기호(원문 그대로). 범례 밖이면 None."""
    text = (cell or "").strip()
    return next((s for s in STATE_SYMBOLS if text.startswith(s)), None)


def column_map(header, names, where: str, issues: dict):
    missing = [n for n in names if n not in header]
    if missing:
        issues["parse_failures"].append("%s 열 없음: %s" % (where, " · ".join(missing)))
        return None
    return {n: header.index(n) for n in names}


def evidence_files(text: str, root: Path):
    """글 안의 `session_*.md` 인용 → (있는 파일, 없는 파일). 위치 = <root>/pipeline/results/."""
    found, absent = [], []
    for name in dict.fromkeys(_SESSION.findall(text or "")):
        (found if (root / "pipeline" / "results" / name).is_file() else absent).append(name)
    return found, absent


def changelog_line(token: str, changelog_text: str | None):
    """PLAN 머리말 '닫히면 줄을 지우고 CHANGELOG 에 한 줄' — §2 에 없는 ID 의 닫힘 줄."""
    pattern = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(token))
    for line in (changelog_text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("- ") and pattern.search(stripped):
            return stripped
    return None


def frozen_n(detail_text: str | None, issues: dict) -> dict:
    """plan §0-3 동결 n 표 → {10: 18, …, 100: 12}."""
    chunk = slice_section(detail_text, r"^### §0-3 ", r"^### §0-4 ")
    for header, rows in parse_tables(chunk or ""):
        if header[:1] != ["눈금"]:
            continue
        for row in rows:
            if row[0] != "n":
                continue
            try:
                values = {int(h): int(v) for h, v in zip(header[1:], row[1:], strict=True)}
            except ValueError:
                break
            if tuple(sorted(values)) == RUNG_PCTS:
                return values
    issues["parse_failures"].append("plan §0-3 동결 n 표(눈금 10~100 × n) 파싱 실패 — %s" % PLAN_DETAIL_REL)
    return {}


def check_universe(detail_text: str | None, issues: dict) -> dict:
    """plan §1 눈금별 check 와 소유 ID → {눈금: {'checks': {check: [소유 ID | '공통']}, 'n_stated': n}}.

    0% = §1-0 표(check · 내용 · 소유), 10~100% = 각 눈금 표의 '포함 ID · check' 칸.
    """
    pf = issues["parse_failures"].append
    out: dict = {}
    sec = slice_section(detail_text, r"^## §1\. ", r"^## §2\. ")
    if not sec:
        pf("plan §1 체크포인트 게이트 없음 — %s" % PLAN_DETAIL_REL)
        return out
    heads = list(re.finditer(r"^### ", sec, re.M))
    for i, head in enumerate(heads):
        body = sec[head.start() : heads[i + 1].start() if i + 1 < len(heads) else len(sec)]
        m = re.match(r"### §1-\d+ (\d+)% ", body)
        if not m:
            continue
        tick = int(m.group(1))
        checks: dict = {}
        n_stated = None
        tables = parse_tables(body)
        if tick == 0:
            for header, rows in tables:
                if header[:1] == ["check"]:
                    for row in rows:
                        checks[row[0].strip("*` ")] = _ID_REF.findall(row[-1])[:1]
        else:
            cell = next((row[1] for _h, rows in tables for row in rows if row[0].strip() == "포함 ID · check"), None)
            if cell is None:
                pf("plan §1 %d%% '포함 ID · check' 칸 없음" % tick)
                continue
            for group in _OWNER_GROUP.finditer(cell):
                for cid in expand_checks(group.group(2)):
                    checks.setdefault(cid, []).extend(group.group(1).split("·"))
            for common in re.finditer(r"공통\s+", cell):
                em = _CHECK_EXPR.match(cell, common.end())
                for cid in expand_check_match(em) if em else []:
                    checks.setdefault(cid, []).append("공통")
            nm = re.search(r"\bn\s*=\s*(\d+)", cell)
            n_stated = int(nm.group(1)) if nm else None
            if n_stated is None:
                pf("plan §1 %d%% 'n = ' 없음" % tick)
        stray = [c for c in checks if check_tick(c) != tick]
        if stray or not checks:
            pf("plan §1 %d%% check 목록 이상: %s" % (tick, " · ".join(stray) or "비어 있음"))
        out[tick] = {"checks": checks, "n_stated": n_stated}
    return out


def detail_sections(detail_text: str | None):
    """plan §2 `### <ID> · 제목 (<눈금>% …)` 절 → [(IDs, 눈금 int | '연구' | None, 헤딩, 본문)]. §2 가 없으면 None."""
    sec = slice_section(detail_text, r"^## §2\. ", r"^## §3\. ")
    if not sec:
        return None
    heads = list(re.finditer(r"^### (.+)$", sec, re.M))
    out = []
    for i, head in enumerate(heads):
        title = head.group(1).strip()
        lead = re.match(r"(%s(?:\s*·\s*%s)*)" % (ID_TOKEN, ID_TOKEN), title)
        paren = re.search(r"\(\s*(?:(\d+)%|(연구))[^()]*\)\s*$", title)
        tick = (int(paren.group(1)) if paren.group(1) else "연구") if paren else None
        body = sec[head.start() : heads[i + 1].start() if i + 1 < len(heads) else len(sec)]
        out.append((re.split(r"\s*·\s*", lead.group(1)) if lead else [], tick, title, body))
    return out


def detail_headings(detail_text: str | None, issues: dict):
    """plan §2 헤딩 → {ID: 눈금(int) | '연구'}. §2 자체가 없으면 None (파싱 실패 1건, 대조는 건너뛴다)."""
    sections = detail_sections(detail_text)
    if sections is None:
        issues["parse_failures"].append("plan §2 ID 상세 없음 — %s" % PLAN_DETAIL_REL)
        return None
    out: dict = {}
    for tokens, tick, title, _body in sections:
        if not tokens or tick is None:
            issues["parse_failures"].append("plan §2 헤딩 형식(`### <ID> · 제목 (<눈금>%)`) 아님: " + title)
            continue
        out.update((token, tick) for token in tokens)
    return out


def build_progress(plan_text, detail_text, changelog_text, status_text, root: Path) -> dict:
    """PLAN §1·§2·§3 표 + plan §0-3·§1·§2 → 세 배지 · 눈금 · ID · 결정 대기 + --check 3종 목록."""
    issues: dict = {"parse_failures": [], "evidence_missing": [], "state_mismatch": []}
    pf, ev, sm = (issues[k].append for k in ("parse_failures", "evidence_missing", "state_mismatch"))
    tables = plan_tables(plan_text)
    if not plan_text:
        pf("PLAN.md 없음")

    ids, by_id, row_text, accept = [], {}, {}, {}
    t2 = tables.get("2")
    c2 = column_map(t2[0], ("ID", "눈금", "작업", "선행", "수용", "상태"), "PLAN.md §2", issues) if t2 else None
    if plan_text and not t2:
        pf("PLAN.md §2 작업 ID 표 없음")
    for row in t2[1] if c2 else []:
        token, rung_raw, state = row[c2["ID"]].strip("*` "), row[c2["눈금"]].strip(), state_token(row[c2["상태"]])
        rung = int(rung_raw) if rung_raw in {str(p) for p in (0,) + RUNG_PCTS} else ("연구" if rung_raw == "연구" else None)
        if not re.fullmatch(ID_TOKEN, token) or token in by_id:
            pf("PLAN.md §2 ID 형식 아님 또는 중복: %r" % token)
            continue
        if rung is None:
            pf("PLAN.md §2 %s 눈금 %r — 0 · 10~100 · 연구 중 하나" % (token, rung_raw))
        if state is None:
            pf("PLAN.md §2 %s 상태 칸이 ⬜·🟡·완료·🔒 로 시작하지 않음: %r" % (token, row[c2["상태"]][:16]))
        entry = {"id": token, "rung": rung, "title": row[c2["작업"]], "status_text": row[c2["상태"]], "state": state}
        ids.append(entry)
        by_id[token], row_text[token], accept[token] = entry, " ".join(row), row[c2["수용"]]

    rungs = []
    t1 = tables.get("1")
    c1 = column_map(t1[0], ("눈금", "이름", "포함 ID", "수용 게이트", "상태"), "PLAN.md §1", issues) if t1 else None
    if plan_text and not t1:
        pf("PLAN.md §1 진행률 표 없음")
    for row in t1[1] if c1 else []:
        pm, state = re.fullmatch(r"(\d+)%", row[c1["눈금"]].strip()), state_token(row[c1["상태"]])
        if not pm:
            pf("PLAN.md §1 눈금 칸 %r — `NN%%` 형식" % row[c1["눈금"]])
            continue
        if state is None:
            pf("PLAN.md §1 %s 상태 칸 %r — ⬜ · 🟡 · `완료` 중 하나 (✅ 대신 `완료`)" % (pm.group(0), row[c1["상태"]]))
        rungs.append({"pct": int(pm.group(1)), "name": row[c1["이름"]], "ids": _ID_REF.findall(row[c1["포함 ID"]]),
                      "gate": row[c1["수용 게이트"]], "status": state, "_row": " ".join(row)})
    if c1 and tuple(r["pct"] for r in rungs) != RUNG_PCTS:
        pf("PLAN.md §1 눈금 = %s — 10%%~100%% 10행이어야 화면 %% = 완료 행 수 ÷ 10"
           % " · ".join("%d%%" % r["pct"] for r in rungs))

    decisions = []
    t3 = tables.get("3")
    c3 = column_map(t3[0], ("ID", "항목", "내용"), "PLAN.md §3", issues) if t3 else None
    if plan_text and not t3:
        pf("PLAN.md §3 결정 대기 표 없음")
    for row in t3[1] if c3 else []:
        decisions.append({"id": row[c3["ID"]].strip("*` "), "title": row[c3["항목"]], "text": row[c3["내용"]]})

    def effective(token: str):
        """§2 에 있으면 그 상태, 없으면 CHANGELOG 닫힘 줄이 있을 때만 `완료`."""
        if token in by_id:
            return by_id[token]["state"], None
        line = changelog_line(token, changelog_text)
        return (DONE, line) if line else (None, None)

    # check 상태: PLAN §2 상태 칸의 green/red/만 열림 기록 + 소유 ID 완료 + 눈금 행 완료
    frozen = frozen_n(detail_text, issues)
    universe = check_universe(detail_text, issues)
    known = {c for u in universe.values() for c in u["checks"]}
    green: dict = {}
    red: dict = {}
    for entry in ids:
        text = entry["status_text"]
        for m in _CHECK_EXPR.finditer(text):
            tail = _DECL_TAIL.match(text, m.end())
            if not tail:
                continue
            cids = expand_check_match(m)
            if known and any(c not in known for c in cids):
                pf("PLAN.md §2 %s 상태 칸 %s — plan §1 check 목록에 없음" % (entry["id"], m.group(0)))
            if tail.group(1):
                for c in cids:
                    (green if tail.group(1) == "green" else red).setdefault(c, []).append(entry["id"])
                continue
            for c in expand_checks(accept[entry["id"]]):  # `X 만 열림` = 이 행 수용 check 중 X 밖은 green
                if c not in cids:
                    green.setdefault(c, []).append(entry["id"])
    rung_state = {r["pct"]: r["status"] for r in rungs}
    detail = {}
    for tick, u in sorted(universe.items()):
        g_list = sorted(
            c for c, owners in u["checks"].items()
            if c in green or rung_state.get(tick) == DONE
            or any(effective(o)[0] == DONE for o in owners if o != "공통")
        )
        n = frozen.get(tick, len(u["checks"])) if tick else len(u["checks"])
        detail[tick] = {"g": len(g_list), "n": n, "green": g_list, "red": sorted(c for c in u["checks"] if c in red)}
        both = [c for c in g_list if c in red]
        if both:
            sm("check %s — green 과 red 가 함께 기록됨(%s)" % (" · ".join(both), " · ".join(sorted({i for c in both for i in red[c]}))))
        if tick and frozen.get(tick) is not None and frozen[tick] != len(u["checks"]):
            sm("plan §0-3 동결 n %d%% = %d ↔ plan §1 check %d개" % (tick, frozen[tick], len(u["checks"])))
        if tick and u["n_stated"] is not None and frozen.get(tick) not in (None, u["n_stated"]):
            sm("plan §0-3 동결 n %d%% = %d ↔ plan §1 'n = %d'" % (tick, frozen[tick], u["n_stated"]))
    for entry in ids:
        early = [c for c in expand_checks(accept[entry["id"]]) if c in green]
        if entry["state"] in NOT_STARTED and early:
            sm("PLAN.md §2 %s = %s 인데 check %s green 기록" % (entry["id"], entry["state"], " · ".join(early)))

    # PLAN §1 행 ↔ §2 ID (눈금·상태) · §2 ↔ plan §2 상세 헤딩
    listed = {}
    for r in rungs:
        known_states = []
        for token in r["ids"]:
            listed[token] = r["pct"]
            state, _line = effective(token)
            if token in by_id and by_id[token]["rung"] != r["pct"]:
                sm("PLAN.md §1 %d%% 행 %s ↔ §2 눈금 %s" % (r["pct"], token, by_id[token]["rung"]))
            if state is None and token not in by_id:
                sm("PLAN.md §1 %d%% 행 %s — §2 표에도 CHANGELOG 에도 없음" % (r["pct"], token))
            if state:
                known_states.append(state)
        if not r["ids"]:
            pf("PLAN.md §1 %d%% 포함 ID 없음" % r["pct"])
        started = any(s in (S_ACTIVE, DONE) for s in known_states)
        if r["status"] == DONE and any(s != DONE for s in known_states):
            sm("PLAN.md §1 %d%% = 완료 인데 포함 ID 중 완료 아님: %s"
               % (r["pct"], " · ".join(t for t in r["ids"] if effective(t)[0] not in (DONE, None))))
        if r["status"] in NOT_STARTED and started:
            sm("PLAN.md §1 %d%% = %s 인데 포함 ID 가 진행·완료" % (r["pct"], r["status"]))
        if r["status"] == S_ACTIVE and known_states and not started:
            sm("PLAN.md §1 %d%% = 🟡 인데 포함 ID 전부 미착수" % r["pct"])
    heads = detail_headings(detail_text, issues)
    for entry in ids:
        if isinstance(entry["rung"], int) and entry["rung"] >= 10 and entry["id"] not in listed:
            sm("PLAN.md §2 %s(눈금 %d) — §1 %d%% 행 포함 ID 에 없음" % (entry["id"], entry["rung"], entry["rung"]))
        if heads is None:
            continue
        if entry["id"] not in heads:
            sm("PLAN.md §2 %s — plan §2 상세 헤딩 `### %s · ` 없음" % (entry["id"], entry["id"]))
        elif entry["rung"] is not None and heads[entry["id"]] != entry["rung"]:
            sm("PLAN.md §2 %s 눈금 %s ↔ plan §2 헤딩 %s" % (entry["id"], entry["rung"], heads[entry["id"]]))

    done_rows = sum(1 for r in rungs if r["status"] == DONE)
    platform_pct = done_rows * 100 // len(RUNG_PCTS)
    for line in (status_text or "").splitlines():
        cm = re.search(r"진행률\s*(\d+)%", line) if line.strip().startswith("- **현재**") else None
        if cm and int(cm.group(1)) != platform_pct:
            sm("aibrain/state/STATUS.md 현재 = 진행률 %s%% ↔ PLAN §1 완료 %d행 = %d%%" % (cm.group(1), done_rows, platform_pct))

    # 증거 없는 `완료` (plan §0-4): §2 ID 는 자기 행의 session 인용, §1 행은 자기 행 또는 포함 ID 전부의 증거
    for entry in ids:
        if entry["state"] == DONE:
            found, absent = evidence_files(row_text[entry["id"]], root)
            if absent or not found:
                ev("PLAN.md §2 %s = 완료 — %s" % (entry["id"], "인용 파일 없음: " + " · ".join(absent) if absent
                                                  else "증거 `pipeline/results/session_*.md` 인용 없음"))
    for r in rungs:
        if r["status"] != DONE:
            continue
        found, absent = evidence_files(r["_row"], root)
        if found and not absent:
            continue
        lacking = []
        for token in r["ids"]:
            source = row_text.get(token) or changelog_line(token, changelog_text) or ""
            f, a = evidence_files(source, root)
            if a or not (f or (token not in by_id and _HASH.search(source))):
                lacking.append(token)
        if absent or lacking:
            ev("PLAN.md §1 %d%% = 완료 — 증거 없음: %s" % (r["pct"], " · ".join(absent + lacking)))

    nxt = next((r for r in rungs if r["status"] != DONE), None)
    nd = detail.get(nxt["pct"]) if nxt else None
    ahead = sum(v["g"] for t, v in detail.items() if nxt and t > nxt["pct"])
    label = "%d%%" % platform_pct
    if nd:
        label += " (다음 눈금 %d/%d%s)" % (nd["g"], nd["n"], " · 선행 green %d" % ahead if ahead else "")
    d0 = detail.get(0, {"g": 0, "n": 0, "green": []})
    design = {"g": d0["g"], "n": d0["n"],
              "open": sorted(c for c in universe.get(0, {}).get("checks", {}) if c not in d0["green"])}
    design["label"] = "설계 PASS" if d0["n"] and d0["g"] == d0["n"] else "설계 %d/%d" % (d0["g"], d0["n"])
    owner_state, owner_line = effective(ECONOMICS_OWNER)
    recorded = {m.group(1): m.group(2) for m in _M_STATE.finditer(
        by_id[ECONOMICS_OWNER]["status_text"] if ECONOMICS_OWNER in by_id else owner_line or "")}
    economics = {
        "M%s" % k: recorded.get(k) or ("NOT_RUN" if owner_state in NOT_STARTED else None) for k in "0123"
    }
    return {
        "platform_pct": platform_pct,
        "badges": {
            "platform": {"pct": platform_pct, "done_rows": done_rows, "rows": len(RUNG_PCTS),
                         "next": {"pct": nxt["pct"], "g": nd["g"], "n": nd["n"]} if nd else None,
                         "ahead_green": ahead, "label": label},
            "design": design,
            "economics": economics,
        },
        "rungs": [{"pct": r["pct"], "name": r["name"], "ids": r["ids"], "gate": r["gate"], "status": r["status"],
                   "detail": detail.get(r["pct"])} for r in rungs],
        "ids": ids,
        "decisions_pending": decisions,
        "issues": issues,
    }


def economics_label(economics: dict) -> str:
    return " · ".join("%s %s" % (k, v or "기록 없음") for k, v in economics.items())


# ---------------------------------------------------------------- 절 1


def progress_badges_html(model: dict) -> str:
    """세 배지 — 플랫폼(막대) · 설계 · 경제성. 하나의 완료율로 합치지 않는다 (plan §0-1)."""
    badges = model["badges"]
    platform, design = badges["platform"], badges["design"]
    nxt = platform["next"]
    detail = ""
    if nxt:
        detail = " · 다음 눈금 %d%% green check %d/%d (n = plan §0-3 동결값, %%에 가산 0)" % (nxt["pct"], nxt["g"], nxt["n"])
        if platform["ahead_green"]:
            detail += " · 선행 green %d" % platform["ahead_green"]
    return (
        '<div class="kpi"><div><div class="kpi-val">%s</div>'
        '<div class="k2">플랫폼 — PLAN §1 <code>완료</code> %d행 ÷ %d%s</div></div>'
        '<div class="bar"><span style="width:%d%%"></span></div></div>'
        % (esc(platform["label"]), platform["done_rows"], platform["rows"], esc(detail), platform["pct"])
    ) + tiles(
        [
            (design["label"], "설계 — plan §1-0 C00 check" + (" · 열림 %s" % " ".join(design["open"]) if design["open"] else "")),
            (economics_label(badges["economics"]), "경제성 — PLAN §2 %s 상태 칸의 M 판정 기록 (plan §7)" % ECONOMICS_OWNER),
        ]
    ) + (
        '<p class="k2">세 배지는 합치지 않는다(plan §0-1). check 상태는 PLAN §2 상태 칸의 <code>C… green</code> · '
        "<code>C… red</code> · <code>C…만 열림</code> 기록과 소유 ID <code>완료</code>만 읽는다. 경제성은 판정 기록이 "
        "없을 때 소유 ID가 미착수(⬜)면 NOT_RUN, 그 밖은 ‘기록 없음’.</p>"
    )


def section_now():
    items = 0
    parts = ['<section id="s1"><div class="eyebrow">절 1</div><h2>지금 — 어디까지 왔나</h2>']
    table = PLAN_T.get("1")
    if not table:
        parts.append(missing_block("PLAN.md §1 진행률 표", "PLAN.md", "눈금 10행 표(상태 칸 포함)를 §1에 적는다."))
    else:
        items += 3
        parts.append(progress_badges_html(PROGRESS))
    if not STATUS:
        parts.append(missing_block("aibrain/state/STATUS.md", "aibrain/state/STATUS.md", "현재·가동·다음·결정 대기 4줄을 적는다."))
    else:
        bullets = [l.strip()[2:] for l in STATUS.splitlines() if l.strip().startswith("- ")]
        if not bullets:
            parts.append(parse_fail("STATUS 커서 4줄", "aibrain/state/STATUS.md", "`- **현재**:` 형식 불릿을 적는다."))
        else:
            items += len(bullets)
            parts.append('<div class="eyebrow mt24">STATUS 커서 (원문 인용)</div><ul class="cursor">')
            parts.append("".join("<li>%s" % md_inline(b) for b in bullets))
            parts.append("</ul>")
            parts.append('<p class="k2">봇 실시간 상태는 이 화면이 아니라 <code>./ctl bot status</code> 실측이다 — 위는 STATUS.md 원문 인용.</p>')
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 2


def section_goal():
    items = 0
    parts = ['<section id="s2"><div class="eyebrow">절 2</div><h2>완성 목표 — 무엇이 되면 끝인가</h2>']
    one_line = strategy_chunk(r"^### §0-1\. ", r"^### §0-2\. ")
    if not one_line:
        parts.append(missing_block("STRATEGY.md §0-1 한 줄 목표", "STRATEGY.md", "§0-1 에 한 줄 목표를 blockquote 로 적는다."))
    else:
        quote = [l.strip().lstrip(">").strip() for l in one_line.splitlines() if l.strip().startswith(">")]
        if quote:
            items += 1
            parts.append("<blockquote>%s</blockquote>" % md_inline(" ".join(quote)))
        else:
            parts.append(parse_fail("§0-1 원문", "STRATEGY.md §0-1", "목표 문장을 `> ` blockquote 로 적는다."))

    decisions = strategy_chunk(r"^### §0-2\. ", r"^### §0-3\. ")
    tables = parse_tables(decisions or "")
    ladder = []
    if tables:
        header, rows = tables[0]
        for row in rows:
            if row[0].strip() == "D-1":
                m = re.search(r"측정 사다리 1개\*\*:(.*?)단계당", row[2], re.S)
                if m:
                    for piece in m.group(1).split("→"):
                        piece = piece.strip().strip("*").strip()
                        if re.match(r"^\*{0,2}M[0-4]\b", piece.strip("*")):
                            ladder.append(piece.rstrip(". "))
    if ladder:
        items += len(ladder)
        parts.append('<div class="eyebrow mt24">측정 사다리 M0~M4 (§0-2 D-1 원문 발췌)</div><ul class="ladder">')
        parts.append("".join("<li>%s" % md_inline(x) for x in ladder))
        parts.append("</ul>")
        parts.append('<p class="k2">일 +10%(2026-07-26) · 일 +20%/월 +50%(09-07) · 일일 +50%(09-05) = <b>역사</b> 표기 (§0-2 D-1).</p>')
    else:
        parts.append(parse_fail("측정 사다리 M0~M4", "STRATEGY.md §0-2 D-1 셀", "D-1 결정 칸에 `측정 사다리 1개**:` 로 시작하는 M0→M4 문장을 둔다."))

    if tables:
        items += len(tables[0][1])
        parts.append('<div class="eyebrow mt24">결정 7건 (§0-2)</div>')
        parts.append(table_html(tables[0][0], tables[0][1], cls="t dec"))
    else:
        parts.append(missing_block("STRATEGY.md §0-2 결정 표", "STRATEGY.md", "§0-2 에 결정 표(# / 쟁점 / 결정 / 영향 절)를 적는다."))

    goal_table = PLAN_T.get("0")
    if goal_table:
        header, rows = goal_table
        items += len(rows)

        def cell(r_i, c_i, text, name):
            if name.startswith("귀속"):
                return link_plan_ids(md_inline(text))
            return md_inline(text)

        parts.append('<div class="eyebrow mt24">목표별 완성 기준 (PLAN §0)</div>')
        parts.append(table_html(header, rows, cell=cell))
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 3 (다이어그램 A)


def diagram_a_svg(stage_data):
    node_w, node_h, gap = 204, 104, 20
    x0, row1_y, row2_y = 30, 56, 238
    nodes = []
    for i, (num, stage, _key) in enumerate(STAGES):
        col = i % 5
        y = row1_y if i < 5 else row2_y
        x = x0 + col * (node_w + gap)
        nodes.append((x, y, num, stage, stage_data[stage]))

    out = [
        '<svg viewBox="0 0 1160 496" role="img" aria-label="매매 파이프라인 10단 다이어그램" class="dg">',
        "<defs>",
        '<marker id="ag" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M0 0 L8 4 L0 8 z" fill="#5a5a5a"/></marker>',
        '<marker id="ar" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M0 0 L8 4 L0 8 z" fill="#ef4444"/></marker>',
        '<marker id="ao" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M0 0 L8 4 L0 8 z" fill="#22c55e"/></marker>',
        "</defs>",
    ]

    # 직선 흐름 (같은 행)
    for i in range(9):
        if i == 4:
            continue  # 05 → 06 은 줄바꿈 경로
        if i == 5:
            continue  # 06 → 07 은 리스크 증가 경로
        sx = nodes[i][0] + node_w
        sy = nodes[i][1] + node_h / 2
        out.append(
            '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#5a5a5a" stroke-width="1.5" marker-end="url(#ag)"/>'
            % (sx + 2, sy, sx + gap - 5, sy)
        )
    # 05 entry → 06 risk (리스크 증가, 줄바꿈)
    out.append(
        '<path d="M%d %d H1146 V178 H14 V%d H%d" fill="none" stroke="#ef4444" stroke-width="1.5" marker-end="url(#ar)"/>'
        % (nodes[4][0] + node_w + 2, row1_y + node_h / 2, row2_y + node_h / 2, x0 - 6)
    )
    # 06 risk → 07 execution (리스크 증가)
    out.append(
        '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#ef4444" stroke-width="1.5" marker-end="url(#ar)"/>'
        % (nodes[5][0] + node_w + 2, row2_y + node_h / 2, nodes[6][0] - 5, row2_y + node_h / 2)
    )
    # 08 position → 06 risk (ADD 재승인, 리스크 증가)
    pos_cx = nodes[7][0] + node_w / 2
    risk_cx = nodes[5][0] + node_w / 2
    out.append(
        '<path d="M%d %d V366 H%d V%d" fill="none" stroke="#ef4444" stroke-width="1.5" stroke-dasharray="5 3" marker-end="url(#ar)"/>'
        % (pos_cx, row2_y + node_h, risk_cx, row2_y + node_h + 6)
    )
    # 08 position → 07 execution (리스크 감소)
    exec_cx = nodes[6][0] + node_w / 2
    out.append(
        '<path d="M%d %d V210 H%d V%d" fill="none" stroke="#22c55e" stroke-width="1.5" marker-end="url(#ao)"/>'
        % (pos_cx + 30, row2_y, exec_cx + 30, row2_y - 6)
    )

    for x, y, num, stage, data in nodes:
        out.append(
            '<a class="nd" href="#stage-%s" aria-label="%s 단계별 완성 목표 열기">' % (esc(stage_id(stage)), esc(stage))
        )
        out.append(
            '<rect x="%d" y="%d" width="%d" height="%d" rx="7" fill="#1a1a1a" stroke="#2a2a2a"/>'
            % (x, y, node_w, node_h)
        )
        out.append(
            '<circle cx="%d" cy="%d" r="4" fill="%s"/>'
            % (x + node_w - 14, y + 16, "#ef4444" if data["dead"] else "#22c55e")
        )
        out.append(
            '<text x="%d" y="%d" class="nt">%s %s/</text>' % (x + 12, y + 21, num, esc(stage))
        )
        out.append('<text x="%d" y="%d" class="nc">%s</text>' % (x + 12, y + 39, esc(data["contract"])))
        out.append('<text x="%d" y="%d" class="nm">%s</text>' % (x + 12, y + 55, esc(data["module_label"])))
        out.append(
            '<text x="%d" y="%d" class="nm">열린 ID %d · 데드/테스트전용 %d</text>'
            % (x + 12, y + 69, data["open_ids"], data["dead"])
        )
        if data["modules"]:
            width = max(2, int(round((node_w - 24) * data["dead"] / data["modules"])))
            out.append(
                '<rect x="%d" y="%d" width="%d" height="4" rx="2" fill="#242424"/>' % (x + 12, y + 76, node_w - 24)
            )
            if data["dead"]:
                out.append('<rect x="%d" y="%d" width="%d" height="4" rx="2" fill="#ef4444"/>' % (x + 12, y + 76, width))
        ids = data["id_list"]
        if ids:
            out.append('<text x="%d" y="%d" class="ni">%s</text>' % (x + 12, y + 95, esc(" ".join(sorted(ids)))))
        out.append("</a>")

    # storage · app 띠
    for stage, label, y, note in (
        ("storage", "storage/  (전 단계 공용 · 효과 원장 · kill · 저널)", 396, "16-11"),
        ("app", "app/  (조립·레인 호출 순서만 · 어떤 단계도 app/ 을 import 하지 않는다)", 440, "16-12"),
    ):
        data = stage_data.get(stage, {})
        out.append(
            '<a class="nd" href="#stage-%s" aria-label="%s 단계별 완성 목표 열기">' % (esc(stage_id(stage)), esc(stage))
        )
        out.append('<rect x="30" y="%d" width="1100" height="34" rx="7" fill="#161616" stroke="#2a2a2a"/>' % y)
        out.append('<text x="42" y="%d" class="nb">%s</text>' % (y + 22, esc(label)))
        out.append(
            '<text x="1118" y="%d" class="nm" text-anchor="end">%s</text>'
            % (y + 22, esc(data.get("module_label", "")))
        )
        out.append("</a>")
    out.append("</svg>")
    return "".join(out)


PANEL_REPORT: list = []


def tiles(items) -> str:
    """지표 타일 줄 — 카드 반복이 아니라 스트립 1개 (design-grammar §1-2 A)."""
    cells = "".join(
        '<div class="tl"><b>%s</b><span>%s</span></div>' % (esc(str(value)), esc(label))
        for value, label in items
    )
    return '<div class="tiles">%s</div>' % cells


def verdict_map():
    """{T01: COVERED|PARTIAL|MISSING}"""
    chunk = strategy_chunk(r"^#### TEST-02 · ", r"^#### 계약 실재 확인")
    out = {}
    tables = parse_tables(chunk or "")
    if not tables:
        return out
    for row in tables[0][1]:
        key = row[0].strip("*` ")
        raw = row[1].replace("*", "").strip() if row[1].strip() else "—"
        verdict = next((v for v in ("COVERED", "PARTIAL", "MISSING") if raw.startswith(v)), raw.split()[0])
        out[key] = verdict
    return out


VERDICT_CLASS = {"COVERED": "v1", "PARTIAL": "v2", "MISSING": "v0"}


def verdict_dot(v: str) -> str:
    return '<i class="d %s"></i>' % {"COVERED": "n1", "PARTIAL": "half", "MISSING": "no"}.get(v, "mid")


def mini_flow_svg(stage: str, contract: str) -> str:
    """이 단계의 입력 → 처리 → 출력 (§2 7영역 표 원문)."""
    area = AREA_OF.get(stage, "")
    io = AREA_IO.get(area)
    if not io:
        return parse_fail(
            "%s 의 입력·출력" % stage,
            "STRATEGY.md §2 7영역 표 (영역 “%s”)" % (area or "미매핑"),
            "§2 표의 영역 이름과 10단 표의 영역 칸을 맞춘다.",
        )
    def wrap(text, width):
        words = [w.strip() for w in re.split(r"[·,]\s*", re.sub(r"`", "", text)) if w.strip()]
        lines, cur = [], ""
        for w in words:
            if len(cur) + len(w) + 1 > width:
                if cur:
                    lines.append(cur)
                cur = w
            else:
                cur = (cur + " · " + w) if cur else w
        if cur:
            lines.append(cur)
        return lines[:3]

    boxes = [
        (20, "입력", wrap(io[0], 26)),
        (330, "%s/" % stage, wrap(contract if contract != "—" else "이 패키지", 26)),
        (640, "출력", wrap(io[1], 26)),
    ]
    mid = "mfa-" + stage_id(stage)
    out = ['<svg viewBox="0 0 920 120" role="img" aria-label="%s 입력 처리 출력" class="mf">' % esc(stage)]
    out.append(
        '<defs><marker id="%s" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M0 0 L8 4 L0 8 z" fill="#5a5a5a"/></marker></defs>' % esc(mid)
    )
    for i, (x, label, lines) in enumerate(boxes):
        fill = "#242424" if i == 1 else "#161616"
        out.append(
            '<rect x="%d" y="16" width="260" height="88" rx="7" fill="%s" stroke="#2a2a2a"/>' % (x, fill)
        )
        out.append('<text x="%d" y="38" class="mfl">%s</text>' % (x + 14, esc(label)))
        for j, line in enumerate(lines):
            out.append('<text x="%d" y="%d" class="mft">%s</text>' % (x + 14, 58 + j * 15, esc(line)))
        if i < 2:
            out.append(
                '<line x1="%d" y1="60" x2="%d" y2="60" stroke="#5a5a5a" stroke-width="1.5" marker-end="url(#%s)"/>'
                % (x + 264, x + 304, mid)
            )
    out.append("</svg>")
    return '<div class="sc">%s</div>' % "".join(out)


NODE_LABELS = {
    "market_data": "01 market_data/",
    "structure": "02 structure/",
    "strategies": "03 strategies/",
    "setup": "04 setup/",
    "entry": "05 entry/",
    "risk": "06 risk/",
    "execution": "07 execution/",
    "position": "08 position/",
    "research/learn": "09 research/learn/",
    "research/replay": "10 research/replay/",
    "storage": "storage/ (전 단계 공용)",
    "app": "app/ (조립·레인)",
}


def stage_panel(stage: str, data: dict, t_map: dict, verdicts: dict):
    """노드 클릭 모달 — 지표 타일 → 입력·처리·출력 → 완료 시험 체크 → 정본 원문(접힘)."""
    spec = STAGE_PANEL_SPEC.get(stage)
    label = NODE_LABELS.get(stage, stage)
    ids = sorted(data.get("id_list", set()))
    tids = t_map.get(stage, [])
    contract = contract_of(stage)
    names = contract_names(stage)

    head = [
        '<div class="dlghead"><b id="dt-%s">%s</b><span class="k2">완성 목표 — 정본 %s</span>'
        % (esc(stage_id(stage)), esc(label), esc(spec[0] if spec else "?")),
        '<button type="button" class="x" data-close aria-label="닫기">×</button></div>',
    ]
    body = [
        tiles(
            [
                (data.get("modules", 0), "모듈 (§16 행)"),
                (len(ids), "열린 PLAN ID"),
                (len(tids), "반례 T"),
                (data.get("dead", 0), "데드·테스트전용"),
                (len(spec[2]) if spec else 0, "정본 절 블록"),
            ]
        ),
        '<div class="k2 shm">계약 객체 %s</div>' % (md_inline(contract) if contract != "—" else "—"),
        '<div class="shm">%s%s<a href="%s#%s" class="xl">코드 지도 → 모듈 전수</a></div>'
        % (
            "".join('<a href="%s#id-%s" class="chip">%s</a>' % (P_PLAN, i, i) for i in ids),
            "".join(
                '<a href="%s#%s" class="chip">%s%s</a>' % (P_STRAT, t, verdict_dot(verdicts.get(t, "")), t)
                for t in tids
            ),
            P_CODE,
            pkg_anchor(stage),
        ),
        '<h4>입력 → 처리 → 출력 (§2 7영역 표)</h4>',
        mini_flow_svg(stage, names),
    ]
    filled = 0
    missing = []
    drop_done = False

    def strip_done(raw: str) -> str:
        if not drop_done:
            return raw
        return "\n".join(l for l in raw.splitlines() if not l.strip().startswith("**완료 시험:**"))

    if not spec:
        missing.append(stage)
    else:
        _canon, done_section, blocks = spec
        if done_section:
            done = completion_test(done_section)
            if done:
                raw = done.replace("**완료 시험:**", "").strip().rstrip(".")
                checks = [c.strip() for c in raw.split(",") if c.strip()]
                body.append(
                    '<h4>완료 시험 %d항목 (%s 원문)</h4><ul class="chk">%s</ul>'
                    % (len(checks), esc(done_section.split(".")[0].replace("## ", "")),
                       "".join('<li>%s</li>' % md_inline(c) for c in checks))
                )
                if tids:
                    body.append(
                        '<div class="chkv">%s</div><p class="k2">완료 시험 항목과 반례 T는 정본이 1:1로 잇지 않는다 — '
                        "항목은 §의 원문, 점은 §13 판정표(%s채움=COVERED · %s반=PARTIAL · %s빔=MISSING).</p>"
                        % (
                            "".join(
                                '<span class="cv">%s%s <em>%s</em></span>'
                                % (verdict_dot(verdicts.get(t, "")), t, esc(verdicts.get(t, "—")))
                                for t in tids
                            ),
                            verdict_dot("COVERED"),
                            verdict_dot("PARTIAL"),
                            verdict_dot("MISSING"),
                        )
                    )
                filled += 1
                drop_done = True  # 아래 절 본문에서 같은 문단을 두 번 싣지 않는다
            else:
                missing.append("%s 의 **완료 시험:** 문단" % done_section)
                body.append(
                    parse_fail(
                        "완료 시험 문단",
                        "STRATEGY.md %s" % done_section,
                        "그 절 끝에 `**완료 시험:**` 문단을 둔다.",
                    )
                )
        body.append('<h4>정본 절 원문 (펼치면 그대로)</h4>')
        for kind, name in blocks:
            if kind == "p":
                body.append('<p class="k2">%s</p>' % md_inline(name))
                continue
            summary, chunk = name, None
            if kind == "r":
                chunk = pbcore_row(name)
                summary = "§5 PB-CORE 표 — “%s” 항목" % name
                where = "STRATEGY.md §5 PB-CORE 표의 “%s” 행" % name
            else:
                raw = doc_block(name, include_deeper=(kind != "s"))
                where = "STRATEGY.md 헤딩 “%s”" % name
                if raw:
                    lines = strip_done(raw).splitlines()
                    summary = lines[0].lstrip("# ").strip()
                    chunk = render_md("\n".join(lines[1:]), h_level=5)
            if chunk:
                body.append('<details class="blk"><summary>%s</summary>%s</details>' % (md_inline(summary), chunk))
                filled += 1
            else:
                missing.append(where)
                body.append(parse_fail(name, where, "정본에서 그 헤딩 이름을 확인하고 생성기 STAGE_PANEL_SPEC 을 맞춘다."))
    return (
        '<dialog class="stage" id="stage-%s" aria-labelledby="dt-%s">%s<div class="dlgbody">%s</div></dialog>'
        % (esc(stage_id(stage)), esc(stage_id(stage)), "".join(head), "".join(body)),
        filled,
        missing,
    )


LANE_COLS = [s for _n, s, _k in STAGES] + ["storage", "app"]


def swimlane_svg(header, rows):
    """레인 × 단계 스윔레인 — 점 = 그 레인의 '호출 순서' 셀이 지목한 패키지, 숫자 = 등장 순서."""
    try:
        lane_i = header.index("레인")
        call_i = next(i for i, h in enumerate(header) if h.startswith("호출 순서"))
    except (ValueError, StopIteration):
        return None
    num_to_stage = {num: stage for num, stage, _k in STAGES}
    x0, col_w, y0, row_h = 118, 84, 52, 30
    width = x0 + col_w * len(LANE_COLS) + 12
    height = y0 + row_h * len(rows) + 16
    out = ['<svg viewBox="0 0 %d %d" role="img" aria-label="레인별 호출 순서 스윔레인" class="sw">' % (width, height)]
    for c, stage in enumerate(LANE_COLS):
        cx = x0 + col_w * c + col_w / 2
        out.append('<text x="%d" y="26" class="swh" text-anchor="middle">%s</text>' % (cx, esc(stage)))
        out.append('<line x1="%d" y1="34" x2="%d" y2="%d" stroke="#1f1f1f"/>' % (cx, cx, height - 12))
    for r, row in enumerate(rows):
        y = y0 + row_h * r + row_h / 2
        out.append('<text x="12" y="%d" class="swl">%s</text>' % (y + 4, esc(row[lane_i].strip("*` "))))
        seen = []
        scanned = row[call_i] if call_i < len(row) else ""
        if not re.search(r"\w+/", scanned):
            scanned = " ".join(row[1:])
        for m in re.finditer(
            r"(research/learn|research/replay|market_data|structure|strategies|setup|entry|risk|execution|position|storage|app)/"
            r"|(?<![\w.:])(0[1-9]|10)(?![\w.:])",
            scanned,
        ):
            stage = m.group(1) or num_to_stage.get(m.group(2))
            if stage and stage in LANE_COLS and stage not in seen:
                seen.append(stage)
        if not seen:
            out.append('<text x="%d" y="%d" class="swn">지목 없음</text>' % (x0, y + 4))
            continue
        xs = sorted(x0 + col_w * LANE_COLS.index(s) + col_w / 2 for s in seen)
        out.append(
            '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#3a3a3a" stroke-width="1.5"/>' % (xs[0], y, xs[-1], y)
        )
        for order, stage in enumerate(seen, start=1):
            cx = x0 + col_w * LANE_COLS.index(stage) + col_w / 2
            out.append('<circle cx="%d" cy="%d" r="5" fill="#a1a1a1"/>' % (cx, y))
            out.append('<text x="%d" y="%d" class="swn" text-anchor="middle">%d</text>' % (cx, y - 9, order))
    out.append("</svg>")
    return '<div class="sc">%s</div>' % "".join(out)


def line_count(path: Path) -> int:
    data = path.read_bytes()
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def rust_crates():
    """rust/Cargo.toml [workspace] members → [{name, deps, description, src, tests}] — 생성 시점 실측.

    deps = 그 crate Cargo.toml [dependencies] 중 workspace member · src/tests = (.rs 파일 수, 줄 수).
    실패는 (None, 사유).
    """
    text = read_source("rust/Cargo.toml")
    if text is None:
        return None, "rust/Cargo.toml 없음"
    try:
        members = list(tomllib.loads(text)["workspace"]["members"])
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as exc:
        return None, "rust/Cargo.toml [workspace] members 파싱 실패 (%s)" % exc
    if not members:
        return None, "rust/Cargo.toml [workspace] members 비어 있음"
    crates = []
    for name in members:
        manifest = read_source("rust/%s/Cargo.toml" % name)
        if manifest is None:
            return None, "rust/%s/Cargo.toml 없음" % name
        try:
            data = tomllib.loads(manifest)
        except tomllib.TOMLDecodeError as exc:
            return None, "rust/%s/Cargo.toml 파싱 실패 (%s)" % (name, exc)
        stats = {}
        for part in ("src", "tests"):
            files = sorted((ROOT / "rust" / name / part).rglob("*.rs"))
            stats[part] = (len(files), sum(line_count(p) for p in files))
        crates.append({
            "name": name,
            "deps": [d for d in data.get("dependencies", {}) if d in members],
            "description": data.get("package", {}).get("description", ""),
            "src": stats["src"],
            "tests": stats["tests"],
        })
    return crates, None


def crate_layout(crates) -> dict:
    """열 = crypto-* 의존의 최장 경로 깊이, 행 = 같은 열 안의 members 순서 → {crate: (열, 행)}."""
    by_name = {c["name"]: c for c in crates}
    depth: dict = {}

    def walk(name, trail):
        if name in trail:
            raise ValueError("의존 순환 " + " → ".join(trail + (name,)))
        if name not in depth:
            depth[name] = 1 + max((walk(d, trail + (name,)) for d in by_name[name]["deps"]), default=-1)
        return depth[name]

    pos, used = {}, {}
    for c in crates:
        col = walk(c["name"], ())
        pos[c["name"]] = (col, used.get(col, 0))
        used[col] = used.get(col, 0) + 1
    return pos


def reduced_edges(crates) -> list:
    """직접 의존 중 다른 의존을 거쳐서도 닿는 간선은 그림에서 뺀다 (표에는 직접 의존 전부)."""
    by_name = {c["name"]: c for c in crates}
    reach: dict = {}

    def closure(name):
        if name not in reach:
            reach[name] = set()
            for d in by_name[name]["deps"]:
                reach[name] |= {d} | closure(d)
        return reach[name]

    return [
        (c["name"], d)
        for c in crates
        for d in c["deps"]
        if not any(d in closure(o) for o in c["deps"] if o != d)
    ]


def crate_plan_ids(names) -> dict:
    """plan §2 ID 상세 절 본문이 crate 이름을 언급하면 그 ID (PLAN §2 에 열린 것만) — 언급이지 소유 판정이 아니다."""
    out = {n: [] for n in names}
    for tokens, _tick, _title, body in detail_sections(PLAN_DETAIL) or []:
        open_tokens = [t for t in tokens if t in PLAN_OPEN_IDS]
        for n in names:
            if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(n), body):
                out[n].extend(t for t in open_tokens if t not in out[n])
    return out


def crate_map_svg(crates, pos, edges, mentions) -> str:
    w, h, gx, gy, x0, y0 = 156, 70, 20, 22, 16, 16
    cols = 1 + max(c for c, _r in pos.values())
    rows = 1 + max(r for _c, r in pos.values())
    width, height = x0 * 2 + cols * (w + gx) - gx, y0 * 2 + rows * (h + gy) - gy + 8

    def box(name):
        col, row = pos[name]
        return x0 + col * (w + gx), y0 + row * (h + gy)

    out = [
        '<svg viewBox="0 0 %d %d" role="img" aria-label="v3 crate 의존 지도" class="dg">' % (width, height),
        '<defs><marker id="ac" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M0 0 L8 4 L0 8 z" fill="#5a5a5a"/></marker></defs>',
    ]
    far = [e for e in edges if pos[e[0]][0] - pos[e[1]][0] != 1]
    for a, b in edges:
        (ax, ay), (bx, by) = box(a), box(b)
        if (a, b) in far:  # 열을 건너뛰는 간선 = 아래쪽 행 밑 통로로 돌린다
            lane = y0 + max(pos[a][1], pos[b][1]) * (h + gy) + h + gy / 2 + 4 * far.index((a, b))
            out.append(
                '<path d="M%d %d V%d H%d V%d" fill="none" stroke="#5a5a5a" stroke-width="1.5" marker-end="url(#ac)"/>'
                % (ax + w / 2, ay + h, lane, bx + w / 2, by + h + 3)
            )
        else:
            out.append(
                '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#5a5a5a" stroke-width="1.5" marker-end="url(#ac)"/>'
                % (ax - 2, ay + h / 2, bx + w + 5, by + h / 2)
            )
    for c in crates:
        x, y = box(c["name"])
        ids = " ".join(mentions.get(c["name"], [])) or "plan §2 언급 ID 없음"
        out.append('<a class="nd" href="#crate-%s" aria-label="%s 표 행으로">' % (esc(c["name"]), esc(c["name"])))
        out.append('<rect x="%d" y="%d" width="%d" height="%d" rx="7" fill="#1a1a1a" stroke="#2a2a2a"/>' % (x, y, w, h))
        out.append('<text x="%d" y="%d" class="nt">%s</text>' % (x + 10, y + 18, esc(c["name"])))
        out.append('<text x="%d" y="%d" class="nm">rust/%s/</text>' % (x + 10, y + 33, esc(c["name"])))
        out.append(
            '<text x="%d" y="%d" class="nm">src %d·%s줄 · tests %d·%s줄</text>'
            % (x + 10, y + 48, c["src"][0], "{:,}".format(c["src"][1]), c["tests"][0], "{:,}".format(c["tests"][1]))
        )
        out.append('<text x="%d" y="%d" class="ni">%s</text>' % (x + 10, y + 63, esc(ids if len(ids) <= 24 else ids[:23] + "…")))
        out.append("</a>")
    out.append("</svg>")
    return "".join(out)


def section_crates():
    """절 3 앞머리 — v3 crate 지도. 노드 = rust/Cargo.toml members, 화살표 = crate Cargo.toml 의 crypto-* 의존."""
    head = '<div class="eyebrow">v3 crate 지도 — <code>rust/</code> 실측 (목표 구조·의존 방향 정본 = ARCHITECTURE §1)</div>'
    crates, error = rust_crates()
    if error:
        return head + parse_fail("v3 crate 노드", error, "rust/Cargo.toml [workspace] members 와 각 crate Cargo.toml 을 확인한다."), 0
    try:
        pos = crate_layout(crates)
    except ValueError as exc:
        return head + parse_fail("v3 crate 의존 깊이", str(exc), "crate Cargo.toml 의 crypto-* 의존 순환을 없앤다."), 0
    mentions = crate_plan_ids([c["name"] for c in crates])
    header = ["crate", "위치", "직접 의존 (Cargo.toml)", "src .rs", "tests .rs", "설명 (Cargo.toml description)", "plan §2 언급 ID"]
    rows = [
        [
            c["name"],
            "`rust/%s/`" % c["name"],
            " · ".join(c["deps"]) or "—",
            "%d파일 %s줄" % (c["src"][0], "{:,}".format(c["src"][1])),
            "%d파일 %s줄" % (c["tests"][0], "{:,}".format(c["tests"][1])),
            c["description"] or "—",
            " ".join(mentions[c["name"]]) or "—",
        ]
        for c in crates
    ]

    def cell(r_i, c_i, text, name):
        if c_i == 0:
            return "<b>%s</b>" % esc(text)
        if name.startswith("plan"):
            return link_plan_ids(md_inline(text))
        return md_inline(text)

    return (
        head
        + '<div class="sc">%s</div>' % crate_map_svg(crates, pos, reduced_edges(crates), mentions)
        + '<p class="k2">노드 = <code>rust/Cargo.toml</code> [workspace] members · 열 = <code>crypto-*</code> 의존의 최장 깊이 · '
        "화살표 머리 = 의존 대상(다른 의존을 거쳐 닿는 간선은 그림에서 생략, 표는 직접 의존 전부) · 파일·줄 = 생성 시점 "
        "<code>src/</code>·<code>tests/</code> .rs 실측 · 언급 ID = plan §2 그 ID 절이 crate 이름을 적은 것(소유 판정 아님). "
        "노드를 누르면 표의 그 행으로 간다.</p>"
        + table_html(header, rows, cell=cell, row_attr=lambda r_i, row: ' id="crate-%s"' % esc(row[0]))
    ), len(crates)


def section_pipeline():
    items = 0
    parts = ['<section id="s3"><div class="eyebrow">절 3</div><h2>다이어그램 A — 매매 파이프라인</h2>']
    crate_html, crate_items = section_crates()
    items += crate_items
    parts.append(crate_html)
    parts.append(
        '<div class="eyebrow mt24">Arm A 10단 — 현행 Python <code>00_auto_trade/src/auto_trade/</code> '
        "(역사·유지보수, STRATEGY §16)</div>"
    )
    if not CODE_MAP or not SEC16:
        parts.append(missing_block("STRATEGY.md §16 코드 지도", "STRATEGY.md", "§16 에 패키지별 모듈 표(파일·줄·책임·핵심 심볼·importer·상태)를 적는다."))
        parts.append("</section>")
        return "".join(parts), items

    by_stage = plan_ids_by_stage()
    stage_data = {}
    band_section = {"storage": "16-11", "app": "16-12"}
    for stage in [s for _n, s, _k in STAGES] + ["storage", "app"]:
        section_key = PKG_SECTION.get(stage) or band_section.get(stage) or "16-10"
        pack = CODE_MAP.get(section_key, {})
        pack_rows = pack.get("rows", []) if stage in band_section else stage_rows(stage)
        header = pack.get("header", [])
        ids = {i for i in by_stage.get(stage, set()) if i in PLAN_OPEN_IDS}
        declared = pack.get("declared", 0) if (stage in PKG_SECTION or stage in band_section) else 0
        label = "모듈 %d행" % len(pack_rows)
        if declared and declared != len(pack_rows):
            label += " · §16 선언 %d" % declared
        contract = contract_names(stage)
        if len(contract) > 34:
            contract = contract[:33] + "…"
        stage_data[stage] = {
            "contract": contract,
            "modules": len(pack_rows),
            "module_label": label,
            "dead": dead_count(pack_rows, header),
            "open_ids": len(ids),
            "id_list": ids,
        }
    items += len(STAGES)
    parts.append(
        tiles(
            [
                (len(STAGES), "파이프라인 단"),
                (sum(stage_data[s]["modules"] for s in LANE_COLS), "모듈 (§16 행)"),
                (len({i for s in LANE_COLS for i in stage_data[s]["id_list"]}), "열린 PLAN ID"),
                (sum(stage_data[s]["dead"] for s in LANE_COLS), "데드·테스트전용 후보"),
                (len(CODE_MAP.get("16-0", {}).get("rows", [])), "레인"),
            ]
        )
    )
    parts.append('<div class="sc">%s</div>' % diagram_a_svg(stage_data))
    parts.append(
        '<div class="legend">'
        '<span><i class="ln g"></i>데이터 흐름</span>'
        '<span><i class="ln r"></i>리스크 증가 (entry|position → risk → execution)</span>'
        '<span><i class="ln o"></i>리스크 감소 (position → execution)</span>'
        '<span>%s데드/테스트전용 후보 있음</span><span>%s없음</span>'
        "</div>" % (dot("no"), dot("ok"))
    )
    parts.append('<p class="k2">노드를 누르면 아래에 그 단계의 <b>완성 목표(정본 원문)</b>가 열린다 — 한 번에 하나, 페이지 이동 없음.</p>')

    t_map = t_ids_by_package()
    verdicts = verdict_map()
    panel_report = []
    for stage in [s for _n, s, _k in STAGES] + ["storage", "app"]:
        panel, filled, missing = stage_panel(stage, stage_data[stage], t_map, verdicts)
        parts.append(panel)
        items += filled
        panel_report.append((stage, filled, missing))
    PANEL_REPORT.extend(panel_report)
    parts.append(
        '<p class="k2">노드 수치 — 계약 객체 = <b>§2</b> 7영역↔10단 표 · 모듈 = <b>§16</b> 해당 패키지 표의 행 수'
        "(§16 절 제목이 선언한 파일 수와 다르면 병기 — 무기 95파일처럼 표에 개별 행이 없는 경우) · "
        "열린 ID = <b>§14</b> 각 행의 “차이 → PLAN” ID 를 그 행이 언급한 패키지에 귀속시킨 뒤 PLAN §2 에 살아 있는 것만 집계 · "
        "데드/테스트전용 = §16 상태 ✕·◐ 행 수.</p>"
    )

    parts.append(
        '<div class="eyebrow mt24">각 단의 모듈 전수 → 코드 지도 장</div><div class="xlist">%s</div>'
        % "".join(
            '<a href="%s#%s">%s %s/</a>' % (P_CODE, pkg_anchor(stage), num, esc(stage))
            for num, stage, _key in STAGES
        )
    )

    lane = CODE_MAP.get("16-0")
    if lane:
        items += len(lane["rows"])
        parts.append('<div class="eyebrow mt24">레인별 호출 순서 (§16-0)</div>')
        swim = swimlane_svg(lane["header"], lane["rows"])
        if swim:
            parts.append(swim)
            parts.append(
                '<p class="k2">점 = 그 레인 행이 지목한 패키지(코드 경로 또는 단 번호), 숫자 = 행 안 등장 순서. '
                "경로가 한 칸도 없는 행은 그 행 전체를 읽는다(§16-0 kill 행처럼 칸이 합쳐진 경우). "
                "원문 표·조립 코드는 아래를 펼친다.</p>"
            )
        else:
            parts.append(parse_fail("레인 스윔레인", "STRATEGY.md §16-0 표", "레인·호출 순서 열 이름을 확인한다."))
        parts.append(
            '<details class="blk"><summary>§16-0 원문 — app 조립 순서와 레인 표</summary>%s</details>'
            % render_md(re.sub(r"^### §16-0\..*$", "", lane["body"], count=1, flags=re.M), table_cls="t lane")
        )
    else:
        parts.append(parse_fail("§16-0 레인 표", "STRATEGY.md §16-0", "app 조립 → 10단 호출 순서 표를 §16-0 에 적는다."))
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 4 (다이어그램 B)

PB_TO_SECTION = {"PB01": "14-1", "PB02": "14-2", "PB03": "14-3", "PB04": "14-4", "PB05": "14-5"}


def playbook_prose(pb: str):
    chunk = strategy_chunk(r"^### %s · " % pb, r"^(### PB0[0-9] · |#### 주력 범위)")
    if not chunk:
        return None, None
    hypothesis = ""
    for line in chunk.splitlines():
        if line.strip().startswith("**가설:**"):
            hypothesis = line.strip()[len("**가설:**") :].strip()
            break
    body = "\n".join(chunk.splitlines()[1:])
    return hypothesis, body


def weapon_rows():
    chunk = strategy_chunk(r"^## §15\. ", r"^## §16\. ")
    if not chunk:
        return None, None, None
    tables = parse_tables(chunk)
    if not tables:
        return None, None, chunk
    return tables[0][0], tables[0][1], chunk


def section_families():
    items = 0
    parts = ['<section id="s4"><div class="eyebrow">절 4</div><h2>다이어그램 B — 전략 묶음 (플레이북 × 무기 × 코드)</h2>']
    if not FAMILY:
        parts.append(missing_block("STRATEGY.md §14 패밀리 묶음", "STRATEGY.md", "§14-1~§14-5 에 플레이북별 단계 표(단계·목표·현행 코드·차이→PLAN)를 적는다."))
        parts.append("</section>")
        return "".join(parts), items

    w_h0, w_r0, _w_c0 = weapon_rows()
    verdicts = verdict_map()
    counts = {}
    for v in verdicts.values():
        counts[v] = counts.get(v, 0) + 1
    active = sum(1 for r in (w_r0 or []) if "ACTIVE" in r[2] and "PASSIVE" not in r[2])
    parts.append(
        tiles(
            [
                (len([k for k in PB_TO_SECTION.values() if k in FAMILY]), "플레이북 PB"),
                (len(w_r0 or []), "무기 (§15)"),
                (active, "ACTIVE 로스터"),
                (sum(len(d["rows"]) for k, d in FAMILY.items() if k != "14-0"), "단계 행 (§14)"),
                ("%d / %d / %d" % (counts.get("COVERED", 0), counts.get("PARTIAL", 0), counts.get("MISSING", 0)),
                 "반례 COVERED / PARTIAL / MISSING"),
            ]
        )
    )

    common = FAMILY.get("14-0")
    if common:
        parts.append(
            '<details class="blk"><summary>공통 엔진 — 모든 플레이북이 공유하는 현행 정책 (§14-0, %d줄)</summary>%s</details>'
            % (len(common["rows"]), render_md(re.sub(r"^### §14-0\..*$", "", common["body"], count=1, flags=re.M)))
        )
        items += len(common["rows"])

    w_header, w_rows, w_chunk = weapon_rows()
    used_weapons = set()

    for pb, key in PB_TO_SECTION.items():
        data = FAMILY.get(key)
        if not data:
            parts.append(parse_fail("%s 단계 표" % pb, "STRATEGY.md §%s" % key, "§%s 에 단계·목표·현행 코드·차이 표를 적는다." % key))
            continue
        title = data["title"].split("·", 1)[-1].strip() if "·" in data["title"] else data["title"]
        hypothesis, prose = playbook_prose(pb)
        parts.append('<div class="pb" id="%s">' % pb)
        parts.append('<h3><span class="pbid">%s</span> %s</h3>' % (pb, esc(title)))
        if hypothesis:
            parts.append('<p class="hyp">%s</p>' % md_inline(hypothesis))
        else:
            parts.append(parse_fail("%s 가설" % pb, "STRATEGY.md §5 %s" % pb, "§5 %s 블록에 `**가설:**` 줄을 둔다." % pb))

        header, rows = data["header"], data["rows"]
        if rows:
            items += len(rows)
            labels = header[1:]
            parts.append('<div class="chain">')
            for i, row in enumerate(rows):
                arrow = '<i class="ar">\u203a</i>' if i < len(rows) - 1 else ""
                body = []
                for c_i, label in enumerate(labels, start=1):
                    value = md_inline(row[c_i])
                    if c_i == len(labels):
                        value = link_plan_ids(value)
                    body.append('<div class="k">%s</div><div class="v">%s</div>' % (md_inline(label), value))
                parts.append(
                    "<details><summary><span class=\"n\">%d</span>%s%s</summary><div class=\"kv\">%s</div></details>"
                    % (i + 1, md_inline(row[0]), arrow, "".join(body))
                )
            parts.append("</div>")
        else:
            parts.append(parse_fail("%s 단계 체인" % pb, "STRATEGY.md §%s 표" % key, "단계 행을 채운다."))

        if w_rows:
            try:
                own_i = w_header.index("새 귀속")
            except ValueError:
                own_i = 6
            mine = [r for r in w_rows if pb in r[own_i]]
            for r in mine:
                used_weapons.add(r[0])
            if mine:
                items += len(mine)
                sub_header = ["무기 · 경로", "상태", "style·TF", "도면(location/thesis/runner/2차)", "트리거 → 무효화", "처분", "근거·조건"]
                sub_rows = []
                for r in mine:
                    path = "`strategies/%s/%s/`" % (r[1].strip(" `"), r[0].strip(" `"))
                    sub_rows.append([r[0] + " — " + path, r[2], r[3], r[4], r[5], r[7], r[8]])

                def cell(r_i, c_i, text, name):
                    if c_i == 0:
                        return '%s <a href="%s#%s" class="xl">코드 지도</a>' % (
                            md_inline(text),
                            P_CODE,
                            pkg_anchor("strategies"),
                        )
                    if c_i == 1:
                        active = "ACTIVE" in text and "PASSIVE" not in text
                        return (dot("ok") if active else dot("mid")) + md_inline(text)
                    return md_inline(text)

                parts.append('<div class="eyebrow">소속 무기 %d (§15 처분)</div>' % len(mine))
                parts.append(table_html(sub_header, sub_rows, cls="t wp", cell=cell))
            else:
                parts.append('<p class="k2">§15 “새 귀속” 칸에 %s 로 귀속된 무기 없음.</p>' % pb)

        if prose:
            parts.append(
                '<details class="blk"><summary>§5 %s 플레이북 계약 원문 (셋업·시나리오·진입·추가·관리·무효화·검증)</summary>%s</details>'
                % (pb, render_md(prose, h_level=5))
            )
        parts.append("</div>")

    if w_rows:
        rest = [r for r in w_rows if r[0] not in used_weapons]
        if rest:
            items += len(rest)
            sub_header = ["무기 · 경로", "상태", "style·TF", "새 귀속", "처분", "근거·조건"]
            sub_rows = [
                [r[0] + " — " + "`strategies/%s/%s/`" % (r[1].strip(" `"), r[0].strip(" `")), r[2], r[3], r[6], r[7], r[8]]
                for r in rest
            ]

            def cell(r_i, c_i, text, name):
                if c_i == 0:
                    return '%s <a href="%s#%s" class="xl">코드 지도</a>' % (
                        md_inline(text),
                        P_CODE,
                        pkg_anchor("strategies"),
                    )
                if c_i == 1:
                    active = "ACTIVE" in text and "PASSIVE" not in text
                    return (dot("ok") if active else dot("mid")) + md_inline(text)
                return md_inline(text)

            parts.append('<div class="pb"><h3><span class="pbid">—</span> PB 미귀속 무기 %d (연구·아카이브 · §15)</h3>' % len(rest))
            parts.append(table_html(sub_header, sub_rows, cls="t wp", cell=cell))
            parts.append("</div>")
    elif w_chunk is None:
        parts.append(missing_block("STRATEGY.md §15 무기 처분 표", "STRATEGY.md", "§15 에 무기 19 처분 표를 적는다."))

    for key, label in (("14-6", "새 목표와 충돌하는 현행 정책 (§14-6)"), ("14-7", "미확인 영역 (§14-7)")):
        data = FAMILY.get(key)
        if data:
            parts.append(
                '<details class="blk"><summary>%s</summary>%s</details>'
                % (label, render_md(re.sub(r"^### §14-\d+\..*$", "", data["body"], count=1, flags=re.M)))
            )
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 5


def section_plan():
    items = 0
    parts = ['<section id="s5"><div class="eyebrow">절 5</div><h2>세부 계획 — 무엇을 어떤 순서로</h2>']
    if not PLAN:
        parts.append(missing_block("PLAN.md", "PLAN.md", "열린 작업만 담은 계획 파일을 만든다 (규격 PROJECT_LAYOUT §2)."))
        parts.append("</section>")
        return "".join(parts), items

    verdicts = verdict_map()
    weeks = {}
    if PLAN_T.get("2"):
        h2, r2 = PLAN_T["2"]
        try:
            w_i = h2.index("주차")
        except ValueError:
            w_i = 1
        for row in r2:
            key = row[w_i].strip("*` ") or "—"
            weeks[key] = weeks.get(key, 0) + 1
    badges = PROGRESS["badges"]
    parts.append(
        tiles(
            [
                (badges["platform"]["label"], "플랫폼 (§1 완료 ÷ 10)"),
                (badges["design"]["label"], "설계 (C00)"),
                (sum(weeks.values()), "작업 ID"),
            ]
            + [(v, "%s 건" % k) for k, v in sorted(weeks.items())]
            + [
                (len(PLAN_T.get("3", ([], []))[1]) if PLAN_T.get("3") else 0, "결정 대기"),
                (sum(1 for v in verdicts.values() if v == "MISSING"), "반례 MISSING (TEST-02)"),
            ]
        )
    )

    if PLAN_T.get("1"):
        header, rows = PLAN_T["1"]
        items += len(rows)
        detail = {r["pct"]: r["detail"] for r in PROGRESS["rungs"]}
        tick_i = header.index("눈금") if "눈금" in header else 0

        def cell(r_i, c_i, text, name):
            if name == "상태":
                return (dot("ok") if state_token(text) == DONE else dot("mid")) + md_inline(text)
            if name == "포함 ID":
                return link_plan_ids(md_inline(text))
            if name.startswith("수용"):
                return link_t_ids(md_inline(text))
            return md_inline(text)

        def gn(row):
            m = re.fullmatch(r"(\d+)%", row[tick_i].strip())
            d = detail.get(int(m.group(1))) if m else None
            return "%d/%d" % (d["g"], d["n"]) if d else "—"

        parts.append('<div class="eyebrow">체크포인트 10행 (PLAN §1) — green check g/n 은 표시만, %에 가산 0</div>')
        parts.append(table_html(header + ["green check g/n"], [row + [gn(row)] for row in rows], cell=cell))

    if PLAN_T.get("2"):
        header, rows = PLAN_T["2"]
        items += len(rows)
        try:
            id_i = header.index("ID")
        except ValueError:
            id_i = 0

        def cell(r_i, c_i, text, name):
            out = md_inline(text)
            if name == "선행":
                out = link_plan_ids(out)
            elif name.startswith("수용"):
                out = link_t_ids(out)
            elif name == "ID":
                out = '<b>%s</b>' % out
            return out

        def row_attr(r_i, row):
            return ' id="id-%s"' % esc(row[id_i].strip("*` "))

        parts.append('<div class="eyebrow mt24">작업 ID %d (PLAN §2) — 선행 ID·수용 시험 T 는 같은 페이지로 이동</div>' % len(rows))
        parts.append(table_html(header, rows, cell=cell, row_attr=row_attr))
        tail = PLAN_T.get("2_chunk") or ""
        note = [l.strip() for l in tail.splitlines() if l.strip().startswith("작업 순서")]
        if note:
            parts.append("<p>%s</p>" % md_inline(note[0]))

    if PLAN_T.get("3"):
        header, rows = PLAN_T["3"]
        items += len(rows)
        parts.append('<div class="eyebrow mt24">대표님 결정 대기 (PLAN §3)</div>')
        parts.append(table_html(header, rows, cls="t dec"))
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 6


def section_counters():
    items = 0
    _table1, body3, table3 = counter_tables()
    parts = [
        '<section id="s6"><div class="eyebrow">절 6</div><h2>반례 %d — 어떤 상황을 보장해야 하고 지금 어디까지 되나</h2>'
        % len(T_ANCHORS)
    ]
    t1 = strategy_chunk(r"^### TEST-01 · ", r"^#### TEST-02 · ")
    t2 = strategy_chunk(r"^#### TEST-02 · ", r"^#### 계약 실재 확인")
    if not t1 or not t2:
        parts.append(missing_block("STRATEGY.md §13 반례 표", "STRATEGY.md", "§13 TEST-01(반례 표)과 TEST-02(판정표)를 적는다."))
        parts.append("</section>")
        return "".join(parts), items

    tables1 = parse_tables(t1)
    tables2 = parse_tables(t2)
    if not tables1 or not tables2:
        parts.append(parse_fail("반례 표", "STRATEGY.md §13", "마크다운 표 형식(헤더+구분행)을 지킨다."))
        parts.append("</section>")
        return "".join(parts), items

    verdicts = {}
    h2, r2 = tables2[0]
    for row in r2:
        verdicts[row[0].strip("*` ")] = row
    summary = [l.strip() for l in t2.splitlines() if l.strip().startswith("**COVERED")]
    if summary:
        parts.append("<p>%s</p>" % md_inline(summary[0]))

    strip = []
    for row in tables1[0][1]:
        tid = row[0].strip("*` ")
        v = verdicts.get(tid)
        verdict = (v[1].replace("*", "").strip().split() or ["—"])[0] if v else "—"
        strip.append(
            '<a class="hc %s" href="#%s" title="%s %s"><i></i><span>%s</span></a>'
            % (VERDICT_CLASS.get(verdict, "v2"), esc(tid), esc(tid), esc(verdict), esc(tid[1:]))
        )
    parts.append('<div class="heat">%s</div>' % "".join(strip))
    parts.append(
        '<div class="legend"><span><i class="hk v1"></i>COVERED</span><span><i class="hk v2"></i>PARTIAL</span>'
        '<span><i class="hk v0"></i>MISSING</span><span class="k2">칸을 누르면 아래 표의 그 행으로 간다</span></div>'
    )

    header = ["T", "판정", "주입할 상황", "기대 결과", "근거 테스트", "구현", "부족한 것 → PLAN"]
    rows = []
    h1, r1 = tables1[0]
    for row in r1:
        tid = row[0].strip("*` ")
        v = verdicts.get(tid)
        rows.append([tid, v[1] if v else "판정 없음", row[1], row[2], v[2] if v else "—", v[3] if v else "—", v[4] if v else "—"])
    items += len(rows)

    def cell(r_i, c_i, text, name):
        if c_i == 0:
            return "<b>%s</b>" % md_inline(text)
        if c_i == 1:
            plain = text.replace("*", "").strip()
            if plain.startswith("COVERED"):
                return dot("ok") + md_inline(text)
            if plain.startswith("MISSING"):
                return dot("no") + md_inline(text)
            return dot("mid") + md_inline(text)
        if name.startswith("부족한 것"):
            return link_plan_ids(md_inline(text))
        return md_inline(text)

    def row_attr(r_i, row):
        return ' id="%s"' % esc(row[0])

    parts.append(table_html(header, rows, cls="t ct", cell=cell, row_attr=row_attr))

    if table3:
        h3, r3 = table3
        items += len(r3)
        intro = "\n".join(l for l in (body3 or "").splitlines()[1:] if not l.lstrip().startswith("|"))

        def cell3(r_i, c_i, text, name):
            if c_i == 0:
                return "<b>%s</b>" % md_inline(text)
            if name.startswith("PLAN"):
                return link_plan_ids(md_inline(text))
            return md_inline(text)

        parts.append(
            '<div class="eyebrow mt24">TEST-03 · 반례 %s~%s (%d행) — 원문 표, 판정 열 없음</div>'
            % (esc(r3[0][0].strip("*` ")), esc(r3[-1][0].strip("*` ")), len(r3))
        )
        parts.append(render_md(intro))
        parts.append(
            table_html(h3, r3, cls="t ct", cell=cell3, row_attr=lambda r_i, row: ' id="%s"' % esc(row[0].strip("*` ")))
        )
    else:
        parts.append(parse_fail("TEST-03 반례 표", "STRATEGY.md §13 TEST-03", "TEST-03 표(ID·주입할 상황·기대 결과·출처·PLAN·check)를 적는다."))

    contract_chunk = strategy_chunk(r"^#### 계약 실재 확인", r"^#### 설계·구현·경제성 완료는 분리한다")
    if contract_chunk:
        parts.append('<details class="blk"><summary>계약 실재 확인 · 미확인 범위 (D07)</summary>%s</details>' % render_md(contract_chunk, h_level=5))
    cover = strategy_chunk(r"^### COVER-01 · ", r"^### TEST-01 · ")
    if cover:
        parts.append('<details class="blk"><summary>시장상황 12종 × 신규/관리/실패 모드 (COVER-01)</summary>%s</details>' % render_md(cover, h_level=5))
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 7


def section_codemap():
    items = 0
    parts = ['<section id="s7"><div class="eyebrow">절 7</div><h2>코드 지도 — 이 파일이 뭘 하고 어디 속하며 죽었나</h2>']
    if not CODE_MAP:
        parts.append(missing_block("STRATEGY.md §16 코드 지도", "STRATEGY.md", "§16 에 패키지별 모듈 표를 적는다."))
        parts.append("</section>")
        return "".join(parts), items

    intro = slice_section(SEC16 or "", r"^## §16\. ", r"^### §16-0\.")
    state_counts = {}
    for key, pack in CODE_MAP.items():
        if not re.match(r"16-(1[0-2]|[1-9])$", key):
            continue
        try:
            col = pack["header"].index("상태")
        except ValueError:
            continue
        for row in pack["rows"]:
            symbol = row[col].replace("*", "").strip()[:1]
            if symbol:
                state_counts[symbol] = state_counts.get(symbol, 0) + 1
    declared_files = ""
    if intro:
        m = re.search(r"\*\*([\d,]+) 파일", intro)
        if m:
            declared_files = m.group(1)
    parts.append(
        tiles(
            [
                (declared_files or "?", "파일 전수 (§16 선언)"),
                (sum(state_counts.values()), "표 행"),
                (state_counts.get("●", 0), "● 활성"),
                (state_counts.get("○", 0), "○ 재수출·외부 표면"),
                (state_counts.get("◐", 0), "◐ 테스트·스크립트 전용"),
                (state_counts.get("✕", 0), "✕ 참조 0 (데드 후보)"),
                (state_counts.get("⇢", 0), "⇢ legacy shim"),
            ]
        )
    )
    if intro:
        parts.append(render_md(re.sub(r"^## §16\..*$", "", intro, count=1, flags=re.M)))

    dead = CODE_MAP.get("16-13")
    if dead:
        items += len(dead["rows"])

        def cell(r_i, c_i, text, name):
            if name == "판정":
                plain = text.replace("*", "")
                if plain.startswith("\u2715"):
                    return dot("no") + md_inline(text)
                if plain.startswith("\u25d0") or plain.startswith("\u21e2"):
                    return dot("mid") + md_inline(text)
                return dot("ok") + md_inline(text)
            return md_inline(text)

        body = re.sub(r"^### §16-13\..*$", "", dead["body"], count=1, flags=re.M)
        tail = "\n".join(l for l in body.splitlines() if not l.lstrip().startswith("|"))
        parts.append('<div class="eyebrow mt24">데드코드 판정표 (§16-13)</div>')
        parts.append(table_html(dead["header"], dead["rows"], cls="t dead", cell=cell))
        parts.append(render_md(tail))

    parts.append(
        '<div class="tools"><input id="q" type="search" placeholder="파일명·심볼 필터 (예: ladder, effect_store, payoff)" '
        'autocomplete="off" spellcheck="false"><span id="qn" class="k2"></span></div>'
    )

    order = ["16-1", "16-2", "16-3", "16-4", "16-5", "16-6", "16-7", "16-8", "16-9", "16-10", "16-11", "16-12"]
    for key in order:
        pack = CODE_MAP.get(key)
        if not pack:
            parts.append(parse_fail("§%s 패키지 표" % key, "STRATEGY.md §%s" % key, "해당 패키지의 모듈 표를 적는다."))
            continue
        rows, header = pack["rows"], pack["header"]
        items += len(rows)
        dead_n = dead_count(rows, header)

        def cell(r_i, c_i, text, name):
            if name == "상태":
                return status_dot(text.replace("*", "")) + md_inline(text)
            return md_inline(text)

        declared = pack.get("declared", 0)
        rows_label = "표 %d행" % len(rows) + (" · §16 선언 %d" % declared if declared and declared != len(rows) else "")
        parts.append(
            '<details class="pkg" id="%s"><summary><b>%s</b> <span class="k2">%s · %s · 데드/테스트전용 후보 %d</span>%s</summary>%s</details>'
            % (
                pkg_anchor(pack["pkg"] or ("root" if key == "16-1" else pack["title"])),
                esc(pack["pkg"] or pack["title"].split("—")[0].strip()),
                esc(pack["canon"] or ""),
                esc(rows_label),
                dead_n,
                dot("no") if dead_n else dot("ok"),
                table_html(header, rows, cls="t cm", cell=cell),
            )
        )

    unknown = CODE_MAP.get("16-14")
    if unknown:
        parts.append(
            '<details class="blk"><summary>미확인 영역 (§16-14)</summary>%s</details>'
            % render_md(re.sub(r"^### §16-14\..*$", "", unknown["body"], count=1, flags=re.M))
        )
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 절 8

_HASH = re.compile(r"`([0-9a-f]{7,10})`")
GIT_FILE_CAP = 15


def git_commit(hash_: str):
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "log", "-1", "--format=%s", "--stat", hash_],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    lines = proc.stdout.rstrip("\n").split("\n")
    subject = lines[0]
    body = [l for l in lines[1:] if l.strip()]
    summary = ""
    if body and "changed" in body[-1]:
        summary = body[-1].strip()
        body = body[:-1]
    files = []
    for line in body:
        parts = line.rsplit("|", 1)
        if len(parts) == 2:
            count = parts[1].strip().split()
            files.append("%s  %s" % (parts[0].strip(), count[0] if count else ""))
        else:
            files.append(line.strip())
    return {"subject": subject, "summary": summary, "files": files[:GIT_FILE_CAP], "more": max(0, len(files) - GIT_FILE_CAP)}


def section_done():
    items = 0
    git_calls = 0
    parts = ['<section id="s8"><div class="eyebrow">절 8</div><h2>완성된 사항 — 뭘 왜 그렇게 만들었나</h2>']
    if not CHANGELOG:
        parts.append(missing_block("CHANGELOG.md", "CHANGELOG.md", "닫힌 항목을 한 줄씩 적는다 (증가만)."))
        parts.append("</section>")
        return "".join(parts), items, git_calls

    parts.append(
        '<p class="k2">인용 커밋 = 줄 안의 <b>첫</b> 해시 1개. 펼치면 <code>git log -1 --format=%s --stat &lt;hash&gt;</code> '
        "결과(제목 + 변경 파일 최대 %d개)를 보여준다 — 생성 시 1회 조회.</p>" % ("%s", GIT_FILE_CAP)
    )
    current = None
    for line in CHANGELOG.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if current is not None:
                parts.append("</div>")
            parts.append('<div class="eyebrow mt24">%s</div><div class="log">' % md_inline(stripped[3:]))
            current = True
            continue
        if not stripped.startswith("- "):
            continue
        if current is None:
            parts.append('<div class="log">')
            current = True
        text = stripped[2:]
        items += 1
        m = _HASH.search(text)
        if not m:
            parts.append('<div class="lg"><div class="lh">%s</div><div class="k2">커밋 인용 없음</div></div>' % md_inline(text))
            continue
        git_calls += 1
        info = git_commit(m.group(1))
        if not info:
            parts.append(
                '<div class="lg"><div class="lh">%s</div><div class="k2">커밋 <code>%s</code> 조회 실패 — 이 저장소에 없음</div></div>'
                % (md_inline(text), esc(m.group(1)))
            )
            continue
        detail = ['<div class="gs">%s</div>' % md_inline(info["subject"])]
        if info["summary"]:
            detail.append('<div class="k2">%s</div>' % md_inline(info["summary"]))
        if info["files"]:
            detail.append("<pre>%s</pre>" % esc("\n".join(info["files"])))
        if info["more"]:
            detail.append(
                '<div class="k2">… 외 %d개 파일 — 전량 = <code>git log -1 --stat %s</code></div>'
                % (info["more"], esc(m.group(1)))
            )
        parts.append(
            '<details class="lg"><summary><span class="lh">%s</span></summary>%s</details>'
            % (md_inline(text), "".join(detail))
        )
    if current is not None:
        parts.append("</div>")
    parts.append("</section>")
    return "".join(parts), items, git_calls


# ---------------------------------------------------------------- 절 9


def section_sources():
    items = 0
    parts = ['<section id="s9"><div class="eyebrow">절 9</div><h2>근거 · 출처 — 어디서 왔나</h2>']
    if not RESEARCH:
        parts.append(missing_block("docs/research/README.md", "docs/research/README.md", "조사·설계 원문 색인을 만든다."))
    else:
        body = re.sub(r"^---\n.*?\n---\n", "", RESEARCH, count=1, flags=re.S)
        tables = parse_tables(body)
        items += sum(len(t[1]) for t in tables)
        parts.append('<details class="blk" open><summary>docs/research 색인 (원문 = <code>docs/research/README.md</code>)</summary>%s</details>' % render_md(body, h_level=4))

    chunk = strategy_chunk(r"^## §17\. ", None)
    if not chunk:
        parts.append(parse_fail("STRATEGY.md §17 출처", "STRATEGY.md §17", "출처 10건(S1~S10)과 사용 방식을 §17 에 적는다."))
    else:
        items += len(re.findall(r"^#### S\d+ · ", chunk, re.M))
        parts.append('<details class="blk"><summary>STRATEGY §17 출처·근거 범위 (O1 · 사용 방식 · S1~S10)</summary>%s</details>' % render_md(re.sub(r"^## §17\..*$", "", chunk, count=1, flags=re.M)))
    parts.append(
        '<p class="k2">이 화면은 <code>scripts/viz/build_cryptoplan.py</code> 가 <code>STRATEGY.md</code> · <code>PLAN.md</code> · '
        "<code>plan/scenario_first_v3.md</code> · <code>aibrain/state/STATUS.md</code> · <code>CHANGELOG.md</code> · "
        "<code>docs/research/README.md</code> 여섯 파일, <code>rust/</code> crate 매니페스트·소스, "
        "<code>git log</code> 만 읽어 생성한다. 손으로 고치지 않는다 — 내용을 바꾸려면 원본 파일을 고치고 다시 생성한다.</p>"
    )
    parts.append("</section>")
    return "".join(parts), items


# ---------------------------------------------------------------- 셸

CSS = """
:root{--bg:#111111;--s1:#161616;--s2:#1a1a1a;--s3:#242424;--bd:#2a2a2a;
--t1:#e0e0e0;--t2:#a1a1a1;--t3:#8c8c8c;--ok:#22c55e;--no:#ef4444;--mid:#8c8c8c}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--t1);font:400 13px/1.5 -apple-system,"Segoe UI Variable",system-ui,"Malgun Gothic","Apple SD Gothic Neo",sans-serif}
[hidden]{display:none!important}
.wrap{max-width:1280px;margin:0 auto;padding:16px}
h1{font-size:22px;font-weight:700;margin:0 0 8px;letter-spacing:0}
h2{font-size:17px;font-weight:600;margin:0 0 16px;color:var(--t1)}
h3{font-size:14px;font-weight:600;margin:0 0 8px}
h4,h5{font-size:12px;font-weight:600;margin:16px 0 8px;color:var(--t2)}
p{margin:0 0 8px;color:var(--t2)}
a{color:var(--t1);text-decoration:none;border-bottom:1px solid var(--bd)}
a:hover,a:focus-visible{color:var(--t1);border-bottom-color:var(--t3)}
code{font-family:ui-monospace,"Cascadia Mono",Consolas,monospace;font-size:11.5px;color:var(--t1);background:var(--s3);border-radius:4px;padding:0 4px}
b{font-weight:600;color:var(--t1)}
pre{margin:8px 0;padding:8px;background:var(--s1);border:1px solid var(--bd);border-radius:6px;overflow-x:auto;font-family:ui-monospace,Consolas,monospace;font-size:11px;line-height:1.5;color:var(--t2);white-space:pre}
blockquote{margin:0 0 16px;padding:8px 0 8px 12px;border-left:1px solid var(--bd);color:var(--t1);font-size:14px;line-height:1.6}
ul{margin:0 0 8px;padding-left:18px;color:var(--t2)}
li{margin:0 0 4px}
.eyebrow{font-size:11px;font-weight:600;color:var(--t3);margin:0 0 8px}
.mt24{margin-top:24px}
.k2{color:var(--t3);font-size:11.5px}
header.top{border-bottom:1px solid var(--bd);background:var(--s2);position:sticky;top:0;z-index:5}
header.top .wrap{padding:8px 16px}
nav{display:flex;gap:8px;overflow-x:auto;padding-top:8px;-webkit-overflow-scrolling:touch}
nav a{flex:0 0 auto;font-size:11.5px;color:var(--t2);border:1px solid var(--bd);border-radius:6px;padding:4px 8px;background:var(--s1)}
nav button{flex:0 0 auto;font:inherit;font-size:11.5px;color:var(--t2);background:var(--s3);border:1px solid var(--bd);border-radius:6px;padding:4px 8px;cursor:pointer}
nav a.here{color:var(--t1);background:var(--s3);border-color:var(--t3)}
nav .sep{flex:0 0 auto;width:1px;background:var(--bd);margin:2px 4px}
.xlist{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 8px}
.xlist a{flex:0 0 auto;font-size:11.5px;color:var(--t2);border:1px solid var(--bd);border-radius:6px;padding:4px 8px;background:var(--s1)}
a.xl{font-size:11px;color:var(--t3);border-bottom-style:dotted;white-space:nowrap}
ul.pgs{list-style:none;padding:0;margin:0}
ul.pgs li{padding:12px 0;border-bottom:1px solid var(--bd)}
ul.pgs a{font-size:14px;font-weight:600;border-bottom:0}
ul.pgs .pd{color:var(--t2);margin-top:4px}
ul.pgs .pm{color:var(--t3);font-size:11.5px;margin-top:4px}
section{padding:24px 0;border-top:1px solid var(--bd)}
section:first-of-type{border-top:0}
.kpi{display:flex;flex-wrap:wrap;gap:16px;align-items:center;background:var(--s2);border:1px solid var(--bd);border-radius:7px;padding:16px}
.kpi-val{font-size:26px;font-weight:700;line-height:1.1;color:var(--t1)}
.bar{flex:1 1 220px;height:6px;border-radius:3px;background:var(--s3);overflow:hidden}
.bar span{display:block;height:6px;background:var(--ok)}
ul.cursor{list-style:none;padding:0}
ul.cursor li{padding:8px 0;border-bottom:1px solid var(--bd);color:var(--t2);line-height:1.6}
ul.ladder{list-style:none;padding:0}
ul.ladder li{padding:4px 0;color:var(--t2)}
.sc{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:0 0 8px}
table{border-collapse:collapse;width:100%;font-size:12px}
th{text-align:left;font-weight:600;font-size:11px;color:var(--t3);padding:6px 8px;border-bottom:1px solid var(--bd);white-space:nowrap}
td{padding:6px 8px;border-bottom:1px solid var(--bd);color:var(--t2);vertical-align:top;line-height:1.45}
td:first-child{color:var(--t1)}
table.cm td:nth-child(2){text-align:right;white-space:nowrap}
table.lane td,table.ct td{min-width:0}
.d{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:6px;vertical-align:1px;background:var(--mid)}
.d.ok{background:var(--ok)}
.d.no{background:var(--no)}
.legend{display:flex;flex-wrap:wrap;gap:16px;font-size:11.5px;color:var(--t3);margin:8px 0}
.ln{display:inline-block;width:16px;height:2px;margin-right:6px;vertical-align:4px;background:#5a5a5a}
.ln.r{background:var(--no)}
.ln.o{background:var(--ok)}
svg.dg{display:block;width:100%;min-width:900px;height:auto}
svg a.nd{cursor:pointer}
svg a.on>rect{fill:#242424;stroke:#8c8c8c}
svg a.nd:focus{outline:none}
svg a.nd:focus>rect,svg a.nd:hover>rect{stroke:#8c8c8c}
dialog.stage{width:min(920px,92vw);max-width:min(920px,92vw);max-height:85vh;padding:0;border:1px solid var(--bd);border-radius:7px;background:var(--s2);color:var(--t1);overflow:hidden}
dialog.stage::backdrop{background:rgba(0,0,0,.66)}
.dlghead{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;padding:12px 16px;border-bottom:1px solid var(--bd);background:var(--s2)}
.dlghead b{font-size:14px}
.dlghead .k2{flex:1 1 auto;min-width:0}
.dlghead .x{font:inherit;font-size:16px;line-height:1;color:var(--t2);background:var(--s3);border:1px solid var(--bd);border-radius:6px;padding:2px 8px;cursor:pointer}
.dlgbody{overflow-y:auto;max-height:calc(85vh - 54px);padding:16px}
body.lock{overflow:hidden}
.shm{margin:0 0 8px}
.chip{display:inline-block;font-size:11px;color:var(--t2);background:var(--s3);border:1px solid var(--bd);border-radius:6px;padding:2px 6px;margin:0 4px 4px 0}
svg.mf{display:block;width:100%;min-width:640px;height:auto}
svg .mfl{font-size:10px;fill:#8c8c8c}
svg .mft{font-size:11px;fill:#a1a1a1}
svg.sw{display:block;width:100%;min-width:900px;height:auto}
svg .swh{font-size:9.5px;fill:#8c8c8c}
svg .swl{font-size:11px;fill:#e0e0e0}
svg .swn{font-size:9px;fill:#8c8c8c}
ul.chk{list-style:none;padding:0;margin:0 0 8px}
ul.chk li{position:relative;padding:4px 0 4px 18px;color:var(--t2)}
ul.chk li::before{content:"";position:absolute;left:0;top:10px;width:8px;height:8px;border:1px solid var(--t3);border-radius:3px}
.chkv{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 8px}
.cv{font-size:11.5px;color:var(--t2)}
.cv em{font-style:normal;color:var(--t3);font-size:11px}
.tiles{display:flex;flex-wrap:wrap;border:1px solid var(--bd);border-radius:7px;background:var(--s2);margin:0 0 16px;overflow:hidden}
.tl{flex:1 1 128px;min-width:0;padding:8px 12px;border-left:1px solid var(--bd)}
.tl:first-child{border-left:0}
.tl b{display:block;font-size:17px;font-weight:600;color:var(--t1);line-height:1.2}
.tl span{display:block;font-size:10.5px;color:var(--t3);margin-top:2px}
.heat{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 8px}
.hc{flex:0 0 auto;width:34px;border:0;text-align:center;text-decoration:none}
.hc i{display:block;height:26px;border-radius:3px;background:#4a4a4a}
.hc span{display:block;font-size:9.5px;color:var(--t3);margin-top:2px}
.hc.v1 i{background:#8c8c8c}
.hc.v2 i{background:#4a4a4a}
.hc.v0 i{background:var(--no)}
.hk{display:inline-block;width:14px;height:8px;border-radius:3px;margin-right:6px;background:#4a4a4a;vertical-align:1px}
.hk.v1{background:#8c8c8c}
.hk.v0{background:var(--no)}
.d.n1{background:var(--t2)}
.d.half{background:linear-gradient(90deg,var(--t2) 0 50%,#3a3a3a 50% 100%)}
dialog.stage h4{margin-top:24px}
svg.dg text{font-family:inherit}
svg .nt{font-size:12px;font-weight:600;fill:#e0e0e0}
svg .nc{font-size:10.5px;fill:#a1a1a1}
svg .nm{font-size:10px;fill:#8c8c8c}
svg .ni{font-size:10px;fill:#a1a1a1}
svg .nb{font-size:11.5px;font-weight:500;fill:#a1a1a1}
details{border:1px solid var(--bd);border-radius:6px;background:var(--s2);margin:0 0 8px}
details>summary{padding:8px 10px;cursor:pointer;font-size:12px;font-weight:500;color:var(--t1);list-style:none}
details>summary::-webkit-details-marker{display:none}
details>summary::before{content:"+";display:inline-block;width:12px;color:var(--t3);font-weight:400}
details[open]>summary::before{content:"\\2212"}
details.blk>*:not(summary),details.pkg>*:not(summary){padding:0 10px 10px}
details.pkg>.sc,details.blk>.sc{padding:0 10px 10px}
.pb{margin:0 0 24px;padding:16px;background:var(--s2);border:1px solid var(--bd);border-radius:7px}
.pbid{display:inline-block;background:var(--s3);border-radius:6px;padding:1px 6px;margin-right:8px;font-size:12px;color:var(--t2)}
.hyp{color:var(--t1);margin-bottom:16px}
.chain{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px}
.chain>details{flex:0 1 auto;margin:0;background:var(--s3)}
.chain>details[open]{flex:1 0 100%}
.chain>details>summary{padding:6px 10px;font-size:11.5px}
.chain>details>summary::before{content:""}
.chain .n{display:inline-block;min-width:14px;color:var(--t3)}
.chain .ar{font-style:normal;color:var(--t3);margin-left:8px}
.kv{display:grid;grid-template-columns:112px minmax(0,1fr);gap:4px 8px;padding:8px 10px 10px;border-top:1px solid var(--bd);font-size:11.5px;min-width:0}
.kv .k{color:var(--t3);min-width:0;overflow-wrap:anywhere}
.kv .v{color:var(--t2);min-width:0;overflow-wrap:anywhere}
.chain>details{min-width:0;max-width:100%}
code,a{overflow-wrap:anywhere;word-break:break-word}
p,li,summary,.hyp,.gs{min-width:0;overflow-wrap:anywhere}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:16px 0 8px}
#q{flex:1 1 240px;min-width:0;font:inherit;font-size:12px;color:var(--t1);background:var(--s3);border:1px solid var(--bd);border-radius:6px;padding:6px 8px}
#q::placeholder{color:var(--t3)}
.log{margin:0 0 8px}
.lg{margin:0 0 4px}
div.lg{padding:8px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--s2)}
.lh{color:var(--t2)}
.gs{color:var(--t1);padding:8px 10px 0;line-height:1.6}
.empty{border:1px solid var(--bd);border-radius:6px;background:var(--s1);padding:16px;margin:0 0 16px}
.empty b{color:var(--t1)}
footer{border-top:1px solid var(--bd);padding:16px 0;color:var(--t3);font-size:11.5px}
@media (max-width:620px){
.kv{grid-template-columns:minmax(0,1fr)}
.wrap{padding:12px}
h1{font-size:20px}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
"""

JS = """
(function(){
var q=document.getElementById('q'),qn=document.getElementById('qn');
if(q){
var packs=[].slice.call(document.querySelectorAll('details.pkg'));
var sets=packs.map(function(p){return {el:p,rows:[].slice.call(p.querySelectorAll('table.cm tbody tr'))};});
var run=function(){
  var v=q.value.trim().toLowerCase(),hit=0;
  sets.forEach(function(s){
    var n=0;
    s.rows.forEach(function(tr){
      var ok=!v||tr.textContent.toLowerCase().indexOf(v)>=0;
      tr.hidden=!ok; if(ok)n++;
    });
    hit+=n;
    s.el.hidden=!!v&&n===0;
    if(v)s.el.open=n>0;
  });
  qn.textContent=v?(hit+'행 일치'):'';
};
q.addEventListener('input',run);
}
var marks=[].slice.call(document.querySelectorAll('svg a.nd'));
var mark=function(){
  var h=location.hash;
  marks.forEach(function(a){
    a.setAttribute('class',a.getAttribute('href')===h?'nd on':'nd');
  });
};
var dlgs=[].slice.call(document.querySelectorAll('dialog.stage'));
var cur=null;
var closeDlg=function(push){
  if(!cur)return;
  var d=cur;cur=null;
  if(d.open&&d.close)d.close();
  document.body.classList.remove('lock');
  if(push&&location.hash.indexOf('#stage-')===0){
    history.replaceState(null,'',location.pathname+location.search+'#s3');
    mark();
  }
};
dlgs.forEach(function(d){
  d.addEventListener('cancel',function(){closeDlg(true);});
  d.addEventListener('close',function(){closeDlg(true);});
  d.addEventListener('click',function(e){
    if(e.target===d)closeDlg(true);
    if(e.target&&e.target.hasAttribute&&e.target.hasAttribute('data-close'))closeDlg(true);
  });
});
var openDlg=function(id){
  var d=document.getElementById(id);
  if(!d||!d.showModal){return false;}
  if(cur&&cur!==d){var p=cur;cur=null;if(p.open)p.close();}
  if(!d.open){cur=d;d.showModal();document.body.classList.add('lock');}
  else{cur=d;}
  return true;
};
var openHash=function(){
  mark();
  var h=location.hash; if(!h||h.length<2){closeDlg(false);return;}
  if(h.indexOf('#stage-')===0){if(openDlg(h.slice(1)))return;}
  else{closeDlg(false);}
  var el;try{el=document.querySelector(h);}catch(e){return;}
  if(!el)return;
  var n=el;
  while(n){if(n.tagName==='DETAILS')n.open=true;n=n.parentElement;}
  el.scrollIntoView();
};
openHash();
window.addEventListener('hashchange',openHash);
var x=document.getElementById('xall');
if(x){x.addEventListener('click',function(){
  var open=x.getAttribute('data-o')!=='1';
  [].forEach.call(document.querySelectorAll('details'),function(d){d.open=open;});
  x.setAttribute('data-o',open?'1':'0');
  x.textContent=open?'전체 접기':'전체 펼치기';
});}
})();
"""


SECTION_TITLES = {
    "1": "1 지금",
    "2": "2 완성 목표",
    "3": "3 다이어그램 A 파이프라인",
    "4": "4 다이어그램 B 전략 묶음",
    "5": "5 세부 계획",
    "6": "6 반례",
    "7": "7 코드 지도",
    "8": "8 완성된 사항",
    "9": "9 근거·출처",
}


def page_shell(filename: str, label: str, section_keys, body: str, built) -> str:
    nav = []
    for name, nav_label, _desc, _keys in PAGES:
        here = ' class="here"' if name == filename else ""
        nav.append('<a href="%s"%s>%s</a>' % (name, here, esc(nav_label)))
    nav.append('<span class="sep"></span>')
    for key in section_keys:
        nav.append('<a href="#s%s">%s</a>' % (key, esc(SECTION_TITLES[key])))
    title = "코인 자동매매 (CRYPTO_PROJECT) 계획"
    if filename != P_COVER:
        title = "%s — %s" % (title, label)
    return (
        "<!doctype html>\n<html lang=\"ko\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title>"
        "<style>%s</style></head><body>"
        '<header class="top"><div class="wrap"><h1>%s</h1>'
        '<div class="k2">목표 정본 STRATEGY.md · 계획 PLAN.md + plan/scenario_first_v3.md · 커서 STATUS.md · 완료 CHANGELOG.md · '
        "근거 docs/research · v3 crate rust/ — 다섯 장 전부 이 원본에서 생성된다 (<code>scripts/viz/build_cryptoplan.py</code>)</div>"
        '<nav>%s<button id="xall" type="button" data-o="0">전체 펼치기</button></nav></div></header>'
        '<main class="wrap">%s</main>'
        '<footer class="wrap">재생성 = <code>python scripts/viz/build_cryptoplan.py</code> (5장 동시) · '
        "검사 = <code>--check</code> · "
        "외부 요청 0 (스크립트·폰트·이미지 전부 인라인) · 손으로 고치지 않는다</footer>"
        "<script>%s</script></body></html>"
    ) % (esc(title), CSS, esc(title), "".join(nav), body, JS)


def cover_index(page_stats) -> str:
    """표지의 네 장 안내 — 같은 종류 4개이므로 카드가 아니라 목록."""
    rows = []
    for name, label, desc, keys in PAGES:
        if name == P_COVER:
            continue
        items, size = page_stats.get(name, (0, 0))
        sections = " · ".join(SECTION_TITLES[k] for k in keys)
        rows.append(
            '<li><a href="%s">%s</a><div class="pd">%s</div>'
            '<div class="pm">절 %s · 항목 %d · %s자 · <code>docs/%s</code></div></li>'
            % (name, esc(label), esc(desc), esc(sections), items, "{:,}".format(size), esc(name))
        )
    return (
        '<section id="s0"><div class="eyebrow">페이지 안내</div>'
        "<h2>네 장 — 무엇이 어디에 있나</h2>"
        '<ul class="pgs">%s</ul>'
        '<p class="k2">장이 바뀌어도 절 번호는 그대로다. 장 사이 링크(작업 ID → 계획 · 수용 시험 T → 반례 · 무기 → 코드 지도)는 '
        "파일명을 포함한 절대 앵커라 어느 장에서 눌러도 끊기지 않는다.</p></section>"
        % "".join(rows)
    )


# build() 1회분 진행률 모델 (build_progress 결과). 절 1·5 화면과 --check · --json 이 같은 값을 쓴다.
PROGRESS: dict = {}


def build():
    PANEL_REPORT.clear()
    PARSE_FAILURES.clear()
    PROGRESS.clear()
    PROGRESS.update(build_progress(PLAN, PLAN_DETAIL, CHANGELOG, STATUS, ROOT))
    built = {}
    for key, fn in (
        ("1", section_now),
        ("2", section_goal),
        ("3", section_pipeline),
        ("4", section_families),
        ("5", section_plan),
        ("6", section_counters),
        ("7", section_codemap),
        ("9", section_sources),
    ):
        built[key] = fn()
    s8, n8, git_calls = section_done()
    built["8"] = (s8, n8)

    page_stats = {}
    bodies = {}
    for name, label, _desc, keys in PAGES:
        if name == P_COVER:
            continue
        body = "".join(built[k][0] for k in keys)
        bodies[name] = body
        doc = page_shell(name, label, keys, body, built)
        page_stats[name] = (sum(built[k][1] for k in keys), len(doc))

    cover_keys = ["1", "2"]
    cover_body = "".join(built[k][0] for k in cover_keys) + cover_index(page_stats)
    bodies[P_COVER] = cover_body

    docs = {}
    for name, label, _desc, keys in PAGES:
        docs[name] = page_shell(name, label, keys, bodies[name], built)
    return docs, built, git_calls


CHECK_KINDS = ("parse_failures", "evidence_missing", "state_mismatch")


def check_findings(model: dict) -> dict:
    """--check 3종: 진행률 모델의 목록 + 화면에 '없음' 블록으로 나간 파싱 실패."""
    found = {kind: list(model["issues"][kind]) for kind in CHECK_KINDS}
    found["parse_failures"] += PARSE_FAILURES
    return found


def print_findings(found: dict) -> None:
    for kind in CHECK_KINDS:
        for item in found[kind]:
            print("[%s] %s" % (kind, item))
    print(" ".join("%s=%d" % (kind, len(found[kind])) for kind in CHECK_KINDS))


def write_progress_json(path: Path, model: dict) -> None:
    """SCR-05 진행률 파일. 화면은 이 값에 서식만 입힌다(재계산 0). 임시 파일 → 교체 — 읽는 쪽이 반쪽 파일을 보지 않는다."""
    payload = {"schema": "progress.v1", "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    payload.update((key, model[key]) for key in ("platform_pct", "badges", "rungs", "ids", "decisions_pending"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="docs/cryptoplan*.html 단일 생성 통로")
    parser.add_argument(
        "--check",
        action="store_true",
        help="HTML 을 쓰지 않는다. 파싱 실패·증거 없는 `완료`·문서 간 상태 불일치가 하나라도 있으면 exit 1",
    )
    parser.add_argument("--json", type=Path, metavar="PATH", help="SCR-05 진행률 JSON 을 PATH 에 쓴다")
    args = parser.parse_args(argv)
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure:  # cp949 콘솔에서 상태 기호(⬜·🟡)가 인코딩 예외로 출력을 끊지 않게
        reconfigure(errors="backslashreplace")
    docs, built, git_calls = build()
    found = check_findings(PROGRESS)
    if args.json:
        write_progress_json(args.json, PROGRESS)
        print("진행률 JSON: %s" % args.json)
    if args.check:
        print_findings(found)
        return 1 if any(found.values()) else 0
    if args.json:
        return 0  # --json writes only the JSON; the tracked docs/cryptoplan*.html change only on a plain run
    DOCS.mkdir(parents=True, exist_ok=True)
    over = 0
    print("git log 조회: %d회 (CHANGELOG 인용 해시, 생성 시 1회)" % git_calls)
    print("%-34s %-26s %8s %10s" % ("장 (docs/)", "절", "항목", "문자수"))
    for name, label, _desc, keys in PAGES:
        doc = docs[name]
        (DOCS / name).write_text(doc, encoding="utf-8", newline="\n")
        items = sum(built[k][1] for k in keys)
        print(
            "%-34s %-26s %8d %10s%s"
            % (
                name,
                " · ".join(SECTION_TITLES[k] for k in keys) + ("" if name != P_COVER else " · 안내"),
                items,
                "{:,}".format(len(doc)),
                "  ← 상한 %s자 초과 %s자" % ("{:,}".format(CHAR_BUDGET), "{:,}".format(len(doc) - CHAR_BUDGET))
                if len(doc) > CHAR_BUDGET
                else "",
            )
        )
        if len(doc) > CHAR_BUDGET:
            over += 1
    print()
    print("%-34s %-26s %8s %10s" % ("(절별 내역)", "", "항목", "문자수"))
    for key in sorted(built):
        html_part, items = built[key]
        print("%-34s %-26s %8d %10s" % ("  → " + SECTION_PAGE[key], SECTION_TITLES[key], items, "{:,}".format(len(html_part))))
    print()
    print("%-34s %-26s %8s %s" % ("절 3 노드 패널", "정본 절", "채운 블록", "없음 처리"))
    miss_total = 0
    for stage, filled, missing in PANEL_REPORT:
        spec = STAGE_PANEL_SPEC.get(stage)
        miss_total += len(missing)
        print(
            "%-34s %-26s %8d %s"
            % ("  " + NODE_LABELS.get(stage, stage), spec[0] if spec else "(명세 없음)", filled,
               "0" if not missing else "%d — %s" % (len(missing), " / ".join(missing)))
        )
    print("노드 12개 · '없음' 처리 %d건" % miss_total)

    total = sum(len(d) for d in docs.values())
    print()
    print("5장 합계 %s자 · 장별 상한 %s자" % ("{:,}".format(total), "{:,}".format(CHAR_BUDGET)))
    if over:
        print("상한 초과 %d장 — 내용을 지우지 않고 그대로 둔다 (PLAN §3 OWN-B 판단 대상)." % over)
    else:
        print("모든 장이 상한 이내.")
    badges = PROGRESS["badges"]
    print()
    print("진행률 — 플랫폼 %s · %s · 경제성 %s"
          % (badges["platform"]["label"], badges["design"]["label"], economics_label(badges["economics"])))
    print_findings(found)  # 정보 — 기본 실행은 exit 0 (판정은 --check)
    return 0


if __name__ == "__main__":
    sys.exit(main())
