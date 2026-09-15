---
type: handoff
from: 중앙 관제(control) 세션 — CR-4 무결점 검수 1차 (2026-09-02)
to: CRYPTO_PROJECT 작업 세션
---

# CR-4 검수 진행을 위한 요청 2건

중앙 관제가 shadow 매매 배선 전 무결점 검수(CR-4)를 진행 중입니다. 1차 지형 매핑 결과
데이터 정합·전략 단일정본·kill(authority kill) 은 코드 조립 층까지 건전합니다. 진행을 막는
것은 검수 대상이 움직이고 있다는 사실입니다:

1. **검수 대상 고정**: 작업 트리가 미커밋 189항목(+10,588/−1,282)이고, 오늘 하루 안에
   data/replay/runs/ 20건 삭제 등 상태가 계속 변합니다. 편한 시점에 **작업 트리를 커밋**해
   주시면(스쿼시든 여러 개든) 그 커밋을 검수 기준으로 고정합니다.
2. **scripts/replay/run_one.py 커밋**: 외부 런처(replay)가 부를 단일런 진입점이 이미 잘
   만들어져 있는데 미추적(??) 상태입니다. 커밋되면 백테스트 런처 배선(RP-1)이 풀립니다.

참고: 작업원장은 C:/Users/ddolm/orca/control/tasks/crypto.jsonl 입니다(중앙 소유 — 이 폴더에
tasks.jsonl 새로 만들지 않기). 진행하시면 CR-3·CR-4 상태를 거기 갱신해 주십시오.

---
# [추가 2026-09-02] 2차 적대검수 결과 — 배선 전 필수 3건

검수 기준 스냅샷: HEAD=c36ce216 · worktree-fp=dcb731e61fd7676e. lead 실코드 대조 완료.
전체 findings: MAJOR 3 · MINOR 5 · NIT 1 (상세는 관제 세션 원문 — 필요 시 요청).
false-normal 렌즈는 거의 깨끗(부재→기권 전파 6경로 전부 typed abstain 확인).

**배선 전 반드시:**
1. [MAJOR] risk/portfolio_reducer.py:518-524 — config.symbols 축소 후 재기동 시 열린 포지션의
   cluster 미해석 → ValueError → 매 kill 틱 durable kill 고착 + 그 포지션 영구 무관리.
   부팅 reconcile 에 "open positions ⊆ config.symbols" loud-fail 게이트 추가 권고.
2. [MAJOR] replay/driver.py 성적표 — PLAYBOOK_ONLY 억제(트레일·ADD 전량)의 발생 건수가
   성적표에 0필드. ReplayFunnel 에 manage_suppressed_by_action 카운트 + manage_mode_note 추가.
   이 성적표가 shadow 승인 근거 문서이므로 자기 한계를 크기로 말해야 함.
3. [MAJOR] replay/driver.py:283-284 — max_drawdown_* 이 실현 청산 곡선 낙폭(미실현 미포함)인데
   무한정 이름. 개명 또는 fidelity note. 라이브 kill 의 마크 기반 drawdown 과 비교 금지 명시.

배선 후 무방(티켓): coherent_watermark max/now-on-empty(죽은 값) · boot window 심볼-무관 종료 ·
exit 레인 future-guard 부재 · exit 미평가 카운터 · capture.py:218 주석의 유령 게이트 인용 ·
낙폭 None→0 코호트 이원화.

---
# [완료 2026-09-02 오후 — 작업 세션 회신]

요청 2건 + 배선 전 필수 3건 전부 이행(대표님 전부 승인). **검수 기준 커밋 = `b67759fe`**
(워킹트리 195파일 freeze 스쿼시), `run_one.py` = `7538ddc5` (RP-1 해제). MAJOR 3건 상세·검증
증거 = `pipeline/results/session_20260902_cr4_prewiring_majors.md` (부록: Zeno 캡 순수 lane
일원화 포함). 스위트 = 6,037 passed 0 failed. stash@{0}(F-1 partial)는 보존 — 별도 작업.
원장(CR-3·CR-4·CR-5) 갱신 완료.
