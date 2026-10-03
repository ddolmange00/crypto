# 2026-10-02 I43 — 시간별 재고·보호·펀딩 소비

## 10:58 KST 최종 회귀 결과 수거

11:10 KST 패키지/자산 마감: 최신 release CLI의 compile1127cd exit0는56 unchanged, verifyee4e47 exit0는56 match다. 참조 A/B 현재168파일의 SHA256/크기를 대사해 기존162파일 변경0, 이전168파일 변경0을 확인했다. 공유 target7001269109B/C여유327735545856B는11:02:48 실측이며 Z11 8GB 안이다. 새 scratch/worktree/빌드 사본/download/운영 데이터 사본0, 직접 삭제/확보0B. 문서 정합은 계획 갱신의 생성기d677f8·check41f4a9·scoped diff8d38aa exit0를 읽은 증거이며 새 브라우저 검수가 아니다. 시간별 재고 작업의 실행/자산 부분 인수를 마감하고 다음 I43 과거 mark 시점/최초 정산·terminal 원본 보존으로 넘어간다. 기정산 보정·terminal/orphan/closed·readiness·전체②는 미완이다.

최종 accounting/Kernel7target55548/173e27 exit0(build12m59s): accounting_identity10·accounting_inventory6·reservation11·kernel_funding4·kernel_reuse5·native_fill_booking1(16사례)·package_binding39 통과다. inventory의 수량2종×보존3경계×scope3종18사례 강화와 반복 감축/새 진입을 포함한다. 아래55548 빌드 중은 당시 기록이며 이 결과로 갱신한다. 이 계획 검토에서 새 매매 시험을 실행하지 않고 기존 실행 출력을 수거했다. 최신 CLI56버전 compile/verify·과거162파일 불변 및 자원/문서 마감 대사는 아직 남는다. I43/② 전체 인수와 PACKAGE_PROGRAMS_UNBOUND는 그대로 미완/차단이다.

## 목표와 실제 출발점

지속 목표=② 전체 패키지 paper-shadow 실행 환경/실제 desk→동일 커널① 연구→여러③. 직전 v35 native runtime 기장/frozen 보호는 부분 통과했지만 package_binding의 activation_at_bar_close_keeps_fills_that_happened_before_the_command_boundary는 과거 보호 backlog에 새 체결을 합칠 때 inventory-history-required로 실패했다(56860/625927). 회귀 입력/가드를 완화하지 않고 실제 소비 경계를 수정한다. 운영 기동·실주문·외부 adapter·비밀/킬·설치·commit/push 변경0, PACKAGE_PROGRAMS_UNBOUND 유지.

## 반영한 경계(검증 중)

- 기존 CampaignLedger에 경제 시각별 누계와 현재 살아 있는 레이어/진입 시각별 수량 projection을 연결했다. ordinary reduce는 기존 레이어 pro-rata/평균 원가 계약을 유지하며 같은 규칙으로 진입 시각별 수량을 배분한다. 과거 보호는 해당 분봉 마감까지 진입했고 아직 남은 수량/레이어만 감축한다. 이후 진입분을 과거 stop 가격으로 팔거나 이미 감축한 물량을 다시 팔지 않는다.
- shadow ProtectionInput은 명시적인 surviving quantity history를 읽으며 결손/미래/역행/실재고 불일치를 거부한다. 과거 stop이 일부만 감축하면 잔여는 현재 시각의 공통 Emergency reduce와 다음 경계의 새 보호 주문 신원으로 넘긴다. 가격은 그대로여서 SL widening0, 원래 filled stop version 재사용0. optional frozen에도 공통 effect gate에서 취소/감축/재무장한다.
- cohort의 비례 감축 잔여는 instrument step보다 작은 조각일 수 있다. 보호 체결은 기존 floor_to_step으로 내림하며 올림으로 이후 진입분을 과거 가격에 청산하지 않는다. 양의 과거 노출이 한 step 미만이면 fill/fee를 만들지 않고 ProtectionTriggered(fill_e8 없음)를 기록해 현재 actual inventory의 공통 Emergency reduce로 넘긴다. 의무 전량 감축 앞의 같은 캠페인 선택 TACTICAL/부분 exit는 제거하여 reduction share를 먼저 소비하지 않게 한다.
- funding은 정산 직전 수량을 조회해 same-close fill 이전 순서를 유지한다. 실제 exit 후 늦게 관측된 정산도 해당 시각 노출을 기장하고 closed 합계에는 새 funding delta만 반영한다. 이전에 이미 정산된 시각 앞의 새 native entry와 과거 stop의 funding 보정은 아직 explicit 거부이며 전체 late funding 인수가 아니다.
- 기존 보호 미확정 구간과 funding watermark가 필요한 가장 이른 경계까지 memory를 유지하고 그 앞을 prefix로 접는다. 새 writer/저장 경로/loop·틱별 snapshot append 없음. 영속 체결/원장 증거의 행을 수정/삭제하지 않는다. ledger의 Debug digest에 projection이 포함돼 DecisionHash가 읽는다.
- engine v36/참조 A·B0.28.0 source 2개를 새로 만들고 과거 버전은 보존했다. 공개 strategy primitive/schema나 패키지 매매 파라미터를 확장하지 않는다. 새 IR/manifest 생성·불변 검증은 최신 compiler로 수거한다.

## 검증 커서

첫 check7654/4dbf30 exit1은 KernelError의 NumError 변환3건이며 기존 error 분류로 명시 변환했다. core check cd6b47 exit0(8.21s). 첫7target48821/cd6be4는 accounting_identity10·accounting_inventory5·kernel_funding4·native_fill_booking1 통과 후 package_binding31통과/8실패로 exit1이다. 새0.28.0 IR를 CLI로 생성하기 전 시험한 순서 오류였으며 protection/shadow_fills는 그 실행에서 미실행이다. fresh CLI compile2b7246은54 unchanged/2 written·verify445b96은56 match. 이후 package_binding39·protection10·shadow_fills15의3target69179/c21038 exit0으로 원래 activation_at_bar_close 회귀도 입력 변경 없이 통과했다.

그 뒤 추가한 step 내림/한 step 미만 breach·Emergency 우선순위는 앞선 core 통과로 인수하지 않는다. check3000c6 exit1은 shadow_fills 시험의 Qty import 누락이며 실제 단위와 기대 수량을 변경하지 않고 import를 보완했다. 최종 lib/7target check cc32e7 exit0(6.87s), production13경로 safety47372/756ba6 exit0 PASS. 선택18target66222/14760b exit0(build16m33s): accounting_identity10·accounting_inventory5·reservation11·arch_deps18·arch_kernel_purity15·bundle_cli3·kernel_funding4·kernel_reuse5·native_fill_booking1·package_binding39·strategy_registry6·bundle_entry6·bundle_management12·bundle_stages5·effect_gate5·no_private_capability7·protection10·shadow_fills15 모두 통과. actual dust/frozen 사례는 old0.1+new0.9→actual reduce0.9→old0.01/new0.09를 복원해 past fill0·현재 Emergency0.1→단일 종료를 확인했다.

후속 newer-line 사례를 추가한72276/190ca1 exit1(build1m14s)은 현재98로 ratchet된 상태에서 과거97 보호 사건의 payload가98을 기록하는 결함을 재현했다. 실제 ProtectionTriggered에는 evaluator가 판정한 stop의 가격/version을 넣도록 actual fill/미체결 breach 양쪽을 수정했으며 현재 ProtectionState는 변경하지 않는다. newer-line/frozen의 actual stop·sub-step breach와 원래 사례까지16입력을 검증한다. 최신4lib/18target clippy50521/c3967e exit0(9.80s), 최종 실제 Kernel4target58852는 빌드 중이다. 이 시험은 짧은 synthetic bars와 복원 승인 source/진입 상태를 사용하며 정상 신규 승인·운영 저장소·상주 인수가 아니다. 전체 I43/② 인수를 주장하지 않는다.

## 남은 사항·정리

보호 사건 수정 뒤 실제 Kernel4target58852/a88e08 exit0(build12m28s): kernel_funding4·kernel_reuse5·native_fill_booking1(16사례)·package_binding39 통과. 과거97 사건의 실제 fill/미체결 breach와 현재98 보호선·frozen 종료를 인수했다.

보존 경계 결함62101/2cb61b exit1(build21.74s)을 실행 재현했다. 하나의 레이어에 Ts1/2/3/5/6/7의 Qty(1) 진입 후 Ts4에서 prefix를 접고 Ts8에서 Qty(3)를 일반 감축하자 접은 원장의 Ts4까지 surviving은1, 접지 않은 원장은0이었다. 레이어 안의 개별 내림/identity 잔여 배분이 합쳐진 prefix에 따라 달라진 원인이다. reduce_layer를 누적 비례 감축량의 올림 후 인접 prefix 차이로 각 cohort에 배분하도록 보완했다. 같은 prefix의 합이 같으면 배분도 같고 마지막 누계는 실제 감축 전량과 일치한다. 기존 레이어 사이 pro-rata/identity 잔여와 평균 원가·실제 감축량은 보존한다. accounting3target89116/64107c exit0(build40.30s): identity10·inventory6·reservation11 통과. 이후 수량2종(1/E8+1)×보존3경계(4/5/6)×scope3종(Campaign/Layer/Through)의18사례로 강화하고 반복 접기/감축·새 진입 후의 보호 수량·정산 직전 노출·actual/실현/수수료 동등성과 접힌 map 상한을 확인한다. 최신4lib/18target clippy64984/f92b4a exit0(10.66s), 최종 accounting/Kernel7target55548 빌드 중이다. 이 보완은 이전 Kernel4/18target 통과로 인수하지 않는다. 동작 마감 뒤 기정산 funding/terminal 작업으로 넘어간다.

이미 기정산된 구간의 native/stop funding delta와 보호전용 takeover, terminal native 원본/승인·pin archive/도착·orphan/closed 증가 정합→단일 원장/full-state 복구→전체 readiness/정상 신규 거래→상주/저장/실제 desk/공유 계좌·교체·장애/5일 인수→①→여러③. 최종 시험/clippy/safety/CLI·자산/문서 parity·자원은 마감 때 수거한다. 공유 rust/target 하나 사용·새 scratch/빌드 사본/worktree/download·운영 자료 사본 없음. 직접 삭제/확보0B, 기존 미커밋 변경/다른 프로세스 보존, 목표 active.

후속 검증 중간 증거: prefix 보완 후 production13경로 safety53479/777916 PASS, owned Rust27경로 rustfmt233682 exit0. 진행 화면5장 재생성25db09·문서 check bc2e39 exit0(parse_failures/evidence_missing/state_mismatch 모두0). 기존 bigpicture147792자/상한120000자 초과는 그대로 보고하며 이번 매매 변경의 마감 조건을 완화하거나 내용을 삭제하지 않는다. 최종7target55548의 실제 결과와 최신 CLI56버전 compile/verify·과거162파일 불변 대사는 다음 마감 증거로 수거한다. 이전 실행의 패키지 대사/회귀를 새 prefix 보완의 실행 인수로 대체하지 않는다.
