# 2026-06-06 session — 옵시디언 vault 구조화 + git 원격 연결

- item: 뇌 시스템 옵시디언 구조화 (주인님 지시), git 원격 push
- observed: REGISTRY 280 IMP 중 255개가 409KB 단일파일에 묻힘. 인덱스 파일 3개로 phase 라벨 충돌 수습 중. 손 인덱스 stale 반복(2026-05-25 audit 적발).
- decided: vault=.aibrain (뇌=vault). 묻힘 해결=원자노트+Dataview 자동인덱스(손 인덱스 폐기)+Forgotten 감시+inbox triage.
- acted:
  - git: origin=github.com/ddolmange00/crypto(private) 연결, main push 완료(d63ba67).
  - vault 골격: knowledge/{ideas,phases,architecture}, _maps, _inbox 생성.
  - MOC 3종(Dataview): Active-Board / Forgotten(anti-burial 핵심) / Idea-Index + Home.
  - 예시 원자노트 3(IMP-356-360 in-progress / IMP-205 deferred / IMP-075 done) + 템플릿 + inbox 규칙.
  - AB-0008(280 일괄 마이그레이션) 추적 등록.
- verified: 봇 코드 0변경(docs only). vault=마크다운이라 옵시디언 미설치여도 구조 완성. Dataview 쿼리 작성(플러그인 설치 후 작동).
- approval: git push = 주인님이 레포 제공+"작업하고있어" 지시 = 승인. 시크릿 미추적 재확인(.env not tracked).
- reflect: 자가점검 4 — ①추측? 묻힘 수치는 실측(grep). 옵시디언 MCP 미연결도 실검색 확인 후 보고(단정 X). ②band-aid? 일괄 280 강행 대신 골격+예시+추적작업으로 분리(근거). ③검증없는 완료? vault 골격 파일 생성 확인. ④APPROVAL? git push만, 승인됨. → YES 0건.
- next_seed: 주인님 옵시디언 설치+Dataview 확인 → 보이면 AB-0008(280 일괄, 서브에이전트). 옵시디언 MCP 연결은 그 후. 병행: 실제 봇 개선(AB-0003).
