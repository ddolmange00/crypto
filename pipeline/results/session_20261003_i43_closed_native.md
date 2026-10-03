# 2026-10-03 I43 — 종료 캠페인 native 재고 정합

## 구현·검증 중

현재 커서: 첫6target18384는 새 fixture가 pure `DurableTransition`에 없는 seq를 읽어752bdb E0609→611623 exit1로 끝났다. 실제 committed seq는 verified LedgerReader row에서 읽도록 고쳤고 unused import를 제거했다. 생산자/회계/보호 계약은 완화하지 않았다. source/초기5target35645를 재검증 중이다. 직전 v39 archive 지원도 source 목록에 추가했으며 fresh CLI/IR/registry의 실제 검증은 아직 남는다. 수정 후 production12경로 manual safety dd67f3 PASS(env-key lint만 제외, kill wiring 포함), 소유16Rust fmt b0e7ba exit0, 과거186파일 SHA256/크기 변경0·신규TOML2개/현재188파일을 확인했다. 이 정적 결과를 체결/보호 동작 인수로 읽지 않는다.

목표는 ② 전체 패키지 paper-shadow 실행 환경/실제 desk→같은 커널① 연구→여러③이다. 직전 종료 원본의 retained-open campaign 복구 조립/정규 native 소비는 부분 인수했고, 이번은 retained-closed campaign의 실제 재고·보호·감축·계좌 연결이다. 전체 I43/② 및 goal은 미완이다. 제거된 orphan 상태 재구성·기정산 funding correction·full-state/source 자동 전달은 후속이며 기존 guard를 유지한다.

현재 코드에서 closed 캠페인은 stage 기장·보호 평가·effect 노출·공유 자본/계좌 계산에서 제외되는 것을 추적했다. 원본 assembler만 허용해서는 실제 재고가 경제/보호 소비에서 누락되므로 같은 common booking/protection/effect/account 경로를 함께 보완한다. 새 승인·executor·raw receipt ingress·시장 Tape 신원/stream은 추가하지 않는다.

구현은 committed source/원래 release·current cumulative settlement/내재 layer·pin/card/view/confirmed barrier 대사를 유지한다. campaign-close source의 reason이 현재 종료 reason과 일치하고 보호 state/book이 남아 있는 경우만 조립한다. non-flat 상태의 임의 closed annotation은 거부한다. 폐기된 native producer는 tick하지 않고 미소비 suffix만 기존 booking으로 정산→최신 원본 archive→제거한다. 원래 종료/card lifecycle·계획은 재개하지 않으며 새 CampaignOpened/Closed/CapitalReserved를 만들지 않는다. closed 원장의 추가 entry fee·reduce 실현 손익/fee는 기존 closed totals에 delta만 더한다. 공통 보호/mandatory reduce는 실제 inventory를 읽고 shared feasibility·claim과 account mark/open quantity도 이를 포함한다.

이미 체결된 stop version의 잔여는 기존 no-retreat/다음 분 rearm을 사용한다. 현재 분의 보호 평가 전에 미래 effective line을 전달하지 않도록 기존 평가 순서를 유지한다. 역사적 funding 경계를 넘는 체결은 보정 구현 전까지 기존 오류로 거부한다. archive를 full checkpoint로 쓰거나 없는 orphan ledger를 추측하지 않는다.

실제 검증 계획은 합성 원본을 실제 Kernel 종료/원장→verified reader에서 읽고 같은 fixture ledger/chain으로 추가 native 부분/전량·kill·optional frozen·actual writer failure·기정산 guard를 전달한다. 원래 close/pin/최초 release 보존·추가 체결/강제 reduce·비용/잔고/미실현·반복/stale·writer hard latch/SQL chain을 확인한다. 운영 lake/store에 대한 replay나 봇 기동은 하지 않는다. 새 폐쇄 재고 시험은 아직 실행 인수 전이다.

check8461/9498f3 exit0(11.17s)로 초기 lib/source target 컴파일을 확인했다. CLI25903/12faa4 exit0(build4m28s) 뒤 전체 compile은 직전 v39의 archive 지원 목록 누락으로 exit1이었다. 실제6target18384는 현재 own handle에서 live로 확인하고 대기 중이며 테스트 동작 증거로 대체하지 않는다. 소유14Rust 경로 fmt4c28de는exit0이다. 판단 의미가 바뀌므로 engine v40·참조 A/B0.32.0의 신규 TOML만 만들었고 과거186파일은 baseline으로 고정했다. archive 지원 보완·새 IR/manifest·불변 SHA256·동작/clippy/manual safety·문서 마감은 아직 남는다.

범위=runtime terminal assembler/native consumer/booking/protection/effect·equity/shared exposure/계좌 projection, engine version, source tests/새 closed fixture, 최신 registry 참조와 신규 불변 A/B. 지침/기존 미커밋 변경·과거 package 자산을 보존한다. runtime/collector 기동·킬·비밀·설치/의존·운영 데이터·FINAL·commit/push 변경0. 공유 rust/target 하나만 사용한다.

2026-10-03 11:07:17 +09:00 임시물 prefix 잔여0·C 여유323729948672B·공유 target7114785836B를 실측했다. 별도 빌드/worktree/download/운영 데이터 사본0·직접 삭제/회수0B, 다른 작업자의 자료를 정리하지 않았다. 현재5target35645는 live 검증 중이므로 최종 시험/임시물·IR/문서 마감 전이다. PLAN/상세plan/STATUS/ARCHITECTURE에는 미인수 초안과 기존 인수를 구분해 기록했다. 소유 tracked 경로 diff --check d7f4be exit0(CRLF 안내만 출력). 새 실행 의미의 동작 결과를 수거한 다음 최신 CLI/archive/IR·registry와 필요한 관련 회귀/clippy·자산/HTML 검사를 닫는다.
