# STATUS — CRYPTO_PROJECT 자율 루프 커서

> SSOT는 backlog item들(aibrain/state/backlog/). 이 파일은 그 뷰 + 현재 위치.

## 현재
- 단계: 로컬 작업. 옵시디언 뇌 구축 완료(306 노트). 봇 개선 사이클 진입.
- 마지막 사이클: 2026-06-06 (AB-0003 reconcile — stale 적발)
- 활성 item: 없음 (락 해제됨)

## 모드 (2026-06-06)
- **로컬 작업 단계** — 서버 배포(AB-0007)는 시스템 안정화까지 보류.
- **git 원격 연결됨** — github.com/ddolmange00/crypto (private).
- **옵시디언 vault** — `aibrain/` = vault, 306 원자노트 + Dataview 작동.

## 다음 시드 (다음 기동이 먼저 볼 것)
- 메인 revenue(IMP-357~360 enforce)는 **표본 n≥30 데이터 블록**(봇 가동하며 누적 대기).
- 가용 작업: **IMP-358 Swing Proof-Before-Risk observe**(신규 관측계층, 설계서 有) / **IMP-351 아키텍처 Phase2**(AB-0002, 저위험 리팩터). 주인님 방향 선택 대기.

## 승인 대기 (awaiting-approval)
- 없음

## backlog 요약
| id | title | status | priority |
|---|---|---|---|
| AB-0001 | REGISTRY 이주 | done | P1 |
| AB-0002 | 아키텍처 정리 Phase 2~5 | in-progress | P2 |
| AB-0003 | 테스트넷 가짜 SL (full) | done(이미 활성) | P1 |
| AB-0004 | 메인넷-가격 PaperBroker | done(2026-06-04) | P1 |
| AB-0005 | 체결 가격 괴리 가드 | done(IMP-337) | P2 |
| AB-0006 | net-R 오염 재집계 | deferred(데이터 블록) | P1 |
| AB-0008 | REGISTRY→원자노트 | done | P2 |
| AB-0009 | impact 메타 재감사 | backlog | P3 |

## ⚠️ backlog stale 경고
AB-0003/0004/0005가 REGISTRY 스냅샷 기준 active였으나 실제 2026-06-04 완료+활성.
PHASE_STATUS(권위)와 마이그레이션 backlog 정합 필요(별도 reconcile).

## 최근 사이클
- 2026-06-06 AB-0003 착수→OBSERVE stale 적발→reconcile(AB-0003/4/5 done) PASS
- 2026-06-06 AB-0008 REGISTRY→306 원자노트 PASS
- 2026-06-06 AB-0001 REGISTRY 이주 PASS
