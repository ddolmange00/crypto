# pipeline/tasks — 활성 작업 스크래치 (per-instruction)

> 대표님 지시 **1건**의 in-flight 작업기록: 설계계획 → 구현 → 검수. **임시(scratch)** 다.
> 위치 구분: **phase**=프로젝트 큰틀(`board/phase/PROGRESS`) · **flow**=엔진별 누적 방향(`flow/<engine>/`) · **results**=완료 증거(`pipeline/results/`) · **tasks**=지금 이 지시의 작업기록.

## 파일 규칙
- 1 지시 = 1 파일: `pipeline/tasks/YYYY-MM-DD_<slug>.md`
- 지시 받으면 여기 생성 → 작업 끝나면 distill 후 **삭제**(아래 생명주기).

## 파일 구조 (템플릿)
```markdown
# <작업명> (YYYY-MM-DD)
## 1. 지시/목표        — 대표님 지시 원문 + 검증가능 목표
## 2. 설계계획          — 자료조사 요약·접근·계약(file:line)·안전게이트
## 3. 구현기록          — 변경 파일·핵심 결정·이슈/막힌점
## 4. 검수             — pytest·/deep-review·/indie-review 결과(S0~S3)
## 5. 결과 요약         — 무엇이 됐나 + distill 대상(flow/results/phase 어디로)
```

## ⚠️ 생명주기 (증식 방지 — 핵심)
작업 **완료 시**:
1. **설계** → 해당 `flow/<layer>/<pkg>/` 에 distill(엔진 방향에 녹임)
2. **증거** → `pipeline/results/session_<날짜>_<주제>.md` 저장
3. **Phase 영향** → `board/pipeline/board/phase/PROGRESS.md` 갱신
4. **이 task 파일 삭제** — durable 내용은 위 3곳에 이미 들어감

→ `tasks/`는 항상 **"지금 진행중"인 것만** 남는다. 완료물이 쌓이면 안 됨(그게 증식).
미완 중단 시: 파일 유지(다음 세션 이어받기). 폐기 시: 삭제.
