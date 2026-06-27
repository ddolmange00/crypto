---
description: Codex(독립 2차 모델)에게 적대적 코드 검수를 위임한다. 인자=검수 대상(파일/모듈/IMP/diff 설명)
---

> ⛔ **DEPRECATED (2026-06-26): Codex(gpt-5.5) 구독 종료(~2026-06-23)로 `mcp__codex__codex` 사용 불가.** 실제 적대검수는 아래로 라우팅:
> - **로컬 다른모델: `/indie-review <files|--diff> --focus general`** (deepseek-r1, 유출0·무료)
> - **다관점 Claude: `/deep-review`** — 둘 다 돌려 가산. 최고위험 S0만 대표님 ChatGPT-웹 수동 교차.
> - 상세 = `.claude/rules/codex_delegation.md` 일몰배너. 아래 본문은 Codex 부활 시에만 유효(dormant).

너는 Codex MCP 에이전트(`mcp__codex__codex`)를 **독립 검수자**로 소환한다. Codex는 너와 다른 모델이라 너의 맹점을 잡는 것이 목적이다. (MCP 미로드 시 Bash `codex exec --sandbox read-only --skip-git-repo-check`로 대체)

## 대상
$ARGUMENTS
(비어 있으면 현재 작업 중인 변경. 이 레포는 git 아님 → 수정 파일 목록 + 핵심 함수를 직접 열거해 Codex 프롬프트에 명시하라.)

## 실행
`mcp__codex__codex` 호출:
- `cwd`: `/Users/ljm/CRYPTO_PROJECT`
- `sandbox`: `read-only` (검수는 절대 파일 수정 금지)
- `approval-policy`: `never`
- `prompt`: 아래를 채워 전달
  - 대상 파일/범위를 명시하고 "직접 읽어서" 검수하라고 지시
  - 검수 축: ① 정확성 버그 ② None/NaN/division-by-zero/lookahead ③ **호출부·반환 dict key·필드명·import 정합성**(이 레포는 0-A "추정 금지" 원칙 — 추정한 함수/키/경로를 의심하라; 데이터 배관·fee/부호·no-op 같은 미세 포인트 포함) ④ 기존 반환 dict/key 삭제·rename 시 호출부 전체 수정됐는가(회귀) ⑤ 안전 불변식 위반(SL>entry(long)·tp1<entry(long)·rr<0)
  - 출력 형식: `[S0/S1/S2/S3] 파일:라인 — 증상 — 근본원인 — 권고` 리스트. 칭찬·요약 금지, 발견만.
    (S0=실거래누수/정책위반/lookahead · S1=리스크오산/stoploss버그 · S2=logic/edge · S3=style/refactor)

## 검수 후 (중요 — 0-A/0-D + 완료 게이트)
Codex 출력을 **그대로 믿지 마라.** Codex도 환각한다(오탐 많음). 각 지적을:
1. 실제 코드를 grep/Read로 직접 대조해 사실 확인
2. **accepted / rejected / uncertain** 3분류 + 근거 1줄씩(rejected=환각 사유, uncertain=테스트넷 검증 필요)
3. accepted 를 S등급순으로 정리해 주인님께 보고. 수정 여부는 주인님 결정 후 진행
4. **🚫 accepted S0 또는 S1 이 1개라도 있으면 이 IMP "완료" 선언 금지** — 해소 후에만. S2/S3 은 defer 가능(REGISTRY 기록)

비용은 ChatGPT Pro 쿼터(Claude 토큰 아님). 의미 있는 시점에만 호출하라.
