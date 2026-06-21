# CAPABILITY_WISHLIST — 원하는 역량/도구 후보

> `/self-improve` Triage 가 역량 갭을 여기 등록하고, Act 가 자작/획득해 상태를 갱신한다.
> 상태: wanted(원함) → vetting(검증중) → installed/built(완료) → rejected(기각, 사유).

| ID | 역량/도구 | 종류 | 동기(갭) | 상태 | 비고 |
|---|---|---|---|---|---|
| W-0001 | 견고한 project-root 리졸버 | 내부 유틸 | dirname-카운트 ROOT 가 모듈 이동에 취약(L-0002) | wanted | 마커파일(.git/AGENTS.md) 탐색 기반 `engine/infra/paths.py` 후보 |
| W-0002 | safe-probe 스킬 | 자작 스킬 | 상태-영속 컴포넌트 라이브 오염 방지(L-0001) | built | `.claude/skills/safe-probe/` |
| W-0003 | root-cause-trace 스킬 | 자작 스킬 | 근본추적 디버깅 재사용(L-0003) | built | `.claude/skills/root-cause-trace/` |

| W-0004 | ruff (Python 린터) | 외부 CLI(pip) | 린터 0개 설치 — 미사용 import·부호·None·죽은코드 자동검출 | **installed** | ruff 0.15.18 설치(2026-06-21 대표님 standing 승인). 실행=`python3 -m ruff check <path>`. 즉시가치: trade_logger.py math 미사용 적발, 엔진 238건(99 unused-import·**3 F821 undefined-name=잠재버그→W-0005**). |
| W-0005 | F821 undefined-name 3건 조사 | 내부 버그수정 | ruff 가 엔진에서 undefined-name 3건 검출 — 진짜 실버그(NameError) 가능 | wanted | 다음 `/self-improve` Act: `python3 -m ruff check engine/ --select F821` 로 위치확인→실버그면 수정(review_priority면 Codex). |

## 도구 발굴 메모 (외부 CLI/MCP/커넥터 후보 — Vetting 결과)
> 발굴 시 여기 적고 → Vetting Gate 8범주 → 통과+저위험=설치+통보 / 보안민감=surface→승인.
- 2026-06-21 mcp-registry 검색(python/lint/static-analysis/testing) = **MCP 후보 없음**(린팅은 CLI 영역). 발굴기능 정상.
- **ruff (W-0004)** = 검증 통과·저위험이나 dependency install 이라 surface(대표님 승인 대기). 승인 시 `/self-improve` Act 가 설치+검증.
