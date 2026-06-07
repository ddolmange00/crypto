# STATUS — CRYPTO_PROJECT 자율 루프 커서

> SSOT는 backlog item들(aibrain/state/backlog/). 이 파일은 그 뷰 + 현재 위치.
> 매 기동: CHARTER → MISSION → AUTHORITY → 이 STATUS → 최근 JOURNAL/PITFALLS.
> ⭐ **활성화 상태(observe→enforce 순차)는 `aibrain/state/ACTIVATION.md` — 데이터 볼 때 먼저 확인.**
>    체커: `python3 scripts/activation_readiness.py`. (AB-0026~0031 동적화/승률, 게이트 enforce 승격 조건 추적.)

## 현재 (2026-06-08) — 자가발전 뇌 운영 체크포인트 (엔진 v0.8.0)
- **VERIFY 게이트 green** (전체 회귀 0 fail). MISSION 활성(5기둥). git 원격. vault 306노트.
- 봇 paper 가동 중(표본 누적). 데이터 무한증식 통제 확인(data_rollup 14일 + 하우스키핑).
- 지침 부트스트랩에 aibrain 연결됨(새 세션이 뇌 발견). CLAUDE.md 706→575줄 슬림.
- **feat/decision-feedback-working-memory → main FF 병합 완료 (2026-06-08, 9커밋/94파일).** 검수: 워크플로 6차원 PASS(blocker 0) + Codex xhigh 독립감사 SAFE(채택 S0/S1=0).

## 다음 시드 (가용 — 우선순위)
1. **AB-0017** (기둥2, codex-gated): response_log/ai_native_entry_params를 data_rollup prune에 추가. 소비처 window 확인 + Codex+Quant.
2. **AB-0013** (기둥3): 자율 의사결정 룰. 메인 revenue(IMP-357~360 enforce)는 표본 n≥30 블록 → 봇 가동으로 누적 대기.
3. AB-0014(토큰 라우팅) / AB-0009(impact 재감사 P3) / AB-0002(dashboard 가격그룹, test urlopen 동반).

## 승인 대기
- 없음

## backlog 요약 (활성만)
> ⚙️ 이 표는 generated view — `python3 scripts/aibrain_validate_state.py --fix-status` 로 재생성. 손으로 수정 금지.
| id | title | status | pri |
|---|---|---|---|
| AB-0002 | 아키텍처 정리 — 대형 파일 분할 (behavior-prese | backlog | P2 |
| AB-0006 | net-R 성능결론 오염 보정 (테스트넷 가짜 SL 제외 후  | deferred | P1 |
| AB-0007 | 서버 배포 (오라클 24h 봇 + 하루 1~2회 진단패스) | deferred | P3 |
| AB-0009 | 원자노트 impact 메타데이터 재감사 (마이그레이션 후속) | backlog | P3 |
| AB-0012 | 에이전트 친화 참고 인덱스 | backlog | P2 |
| AB-0013 | 자율 의사결정 기준 (튜닝/엔진/기능) | backlog | P2 |
| AB-0014 | 토큰 효율 라우팅 강화 | backlog | P3 |
| AB-0015 | 아이디어 파이프라인 자동화 | backlog | P3 |
| AB-0016 | 지침 dedup/추가분리 — 0-A~0-F→POLICY SSO | deferred | P3 |
| AB-0017 | data_rollup prune에 response_log +  | deferred | P3 |
| AB-0025 | 뉴스(IMP-C3) → force-refresh/reversa | backlog | P2 |
| AB-0029 | 신규 고-엣지 엔진 스위트 (E1~E10) — VWAPBand | backlog | P2 |

> done: AB-0001, AB-0003, AB-0004, AB-0005, AB-0008, AB-0010, AB-0011, AB-0019, AB-0020, AB-0021, AB-0022, AB-0023, AB-0024, AB-0026, AB-0027, AB-0028, AB-0030, AB-0031

## 엔진 등급 (검수 루프) — ✅ **S-grade 달성** (Codex 9R, 2026-06-06)
- 궤적: R1 **B** → R2~R4 **A** → R5~R8 **A+** → R9 **S** (thread 019e99f6).
- per-dim: Completeness S / Coherence S / Robustness S- / Anti-gaming S- / Actionability S.
- 강제 메커니즘(선언→기계): validator(스키마·lock TTL·STATUS drift·파생impact·verification max-risk·approval gate·meta hash chain·evidence 제조차단·도구 self-protection) + manifest 무결성. 엔진 v0.8.0.
- 도구: `scripts/aibrain_validate_state.py`(boot pre-flight + commit gate), `scripts/aibrain_manifest.py`. ~/aibrain/tools/ 이식.

## 최근 사이클 (v0.6.0 → v0.8.0)
- v0.8.0: 라이브 뇌 대시보드 전면보강(Phase보드+날짜별 타임라인+MISSION 전문+자동갱신) + post-commit hook 자동재생성
- v0.7.0: LOOP RECORD에 git 커밋+푸시 의무화(17h 미커밋 사고 재발방지), ghost-drop 회계, bugclass(except-masking) sweep
- v0.6.0: default-OFF 금지 규칙(CHARTER) + 11엔진 default ON 전환(검증완료/paper=시드보호 불필요)
- v0.5.0: 엔진 S-grade hardening — 불변식 강제 도구 2종 + 거버넌스 보강
- 멀티세션 작업물 main FF 병합(검수 후, blocker 0)
