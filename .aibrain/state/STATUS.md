# STATUS — CRYPTO_PROJECT 자율 루프 커서

> SSOT는 backlog item들(.aibrain/state/backlog/). 이 파일은 그 뷰 + 현재 위치.

## 현재
- 단계: **Phase 1 사이클 1회 완료** (AB-0001 이주 — 루프 작동 검증됨). 다음 = 실작업 사이클 or Phase 2 cron.
- 마지막 사이클: 2026-06-06 (AB-0001, PASS)
- 활성 item: 없음 (락 해제됨)

## 모드 (2026-06-06)
- **로컬 작업 단계** — 서버 배포(AB-0007)는 시스템 안정화까지 보류. 실시간 손질 多.
- **git 원격 연결됨** — github.com/ddolmange00/crypto (private), main push 완료.
- **옵시디언 vault 구조화됨** — `.aibrain/` = vault. 주인님 옵시디언 설치 대기 중.

## 다음 시드 (다음 기동이 먼저 볼 것)
- 활성 우선순위: AB-0003(가짜SL full P1) → AB-0004(메인넷가격 페이퍼 P1, AB-0003선행) → AB-0006(net-R 재집계). AB-0002(아키텍처 Phase2) 병행 가능.

## 승인 대기 (awaiting-approval)
- 없음

## backlog 요약
| id | title | status | priority |
|---|---|---|---|
| AB-0001 | REGISTRY 이주 | done | P1 |
| AB-0002 | 아키텍처 정리 Phase 2~5 | in-progress | P2 |
| AB-0003 | 테스트넷 가짜 SL 차단 (full) | in-progress | P1 |
| AB-0004 | 메인넷-가격 PaperBroker 전환 | backlog | P1 |
| AB-0005 | 체결 가격 괴리 가드 | backlog | P2 |
| AB-0006 | net-R 오염 보정 재집계 | backlog | P1 |

## 최근 사이클
- 2026-06-06 AB-0001 REGISTRY 이주(활성 5건) PASS
