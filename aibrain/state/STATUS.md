# STATUS — CRYPTO_PROJECT 자율 루프 커서

> SSOT는 backlog item들(aibrain/state/backlog/). 이 파일은 그 뷰 + 현재 위치.
> 매 기동: CHARTER → MISSION → AUTHORITY → 이 STATUS → 최근 JOURNAL/PITFALLS.

## 현재 (2026-06-06)
- **VERIFY 게이트 green** — 전체 회귀 exit0/0 fail (AB-0010 red 5건 근본수정 완료).
- MISSION 활성(5기둥). git 원격(ddolmange00/crypto). 옵시디언 vault(306 노트, Dataview).
- 봇: paper(메인넷-가격) 가동 중. 데이터 217→204MB(하우스키핑 1차).

## 다음 시드 (가용 작업 — 우선순위)
1. **AB-0011 후속** (기둥2): active_log rotation — entry_decisions(59M)·trade_journal 등. 기존 `data/archive/*.pruned_*.gz` 메커니즘 + 소비처 확인 후 rotate. backtest_cache gzip은 reader .gz 호환 확인 후.
2. **AB-0013** (기둥3): 자율 의사결정 기준 — 봇이 "뭘 튜닝/엔진추가/보완"할지 데이터 룰. 메인 revenue(IMP-357~360 enforce)는 표본 n≥30 데이터 블록 → 그 표본을 봇 가동으로 누적하며 준비.
3. **AB-0012** (기둥1): 에이전트 참고 인덱스(토큰효율). 4. **AB-0002**: dashboard 추가 분할(가격그룹은 test urlopen patch 갱신 동반).

## 승인 대기
- 없음

## backlog 요약 (활성만)
| id | title | status | pri |
|---|---|---|---|
| AB-0002 | 아키텍처 정리(taxonomy 추출 완료, 잔여) | in-progress | P2 |
| AB-0006 | net-R 재집계 | deferred(데이터) | P1 |
| AB-0011 | 데이터 하우스키핑(1차 완료, rotation 잔여) | in-progress | P1 |
| AB-0012~0015 | MISSION 5기둥 capability | backlog | P2~3 |
| AB-0009 | impact 메타 재감사 | backlog | P3 |
> done: AB-0001/0003/0004/0005/0008/0010

## 최근 사이클 (이번 턴)
- AB-0010 red 5건 근본수정 → 전체 green
- MISSION+capability backlog+하우스키핑(217→204MB)
- AB-0002 taxonomy 추출(dashboard 2997→2864), AB-0003 reconcile(stale 적발)
- AB-0008 REGISTRY→306 원자노트, 옵시디언 vault+git 원격
