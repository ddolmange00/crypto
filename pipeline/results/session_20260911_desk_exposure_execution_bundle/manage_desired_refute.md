# Manage desired-source REFUTE — 2026-09-13 KST

검수자 K. **accepted S1 두 원인(R1 재개, R2 ordinary 실행권한), 새 accepted S0 없음. 기존 회귀 51개 통과.** 소스/테스트 수정 0, 운영 DB 접근 0. 임시 paper fixture와 메모리 monkeypatch만 사용했습니다. 최초 관찰 01:44:57 KST, 중간 확정 결과 저장 01:51 KST. B의 ledger 및 이후 W의 A5 actual-lot/canonical-partial-quantity 수정은 동시 작업입니다. A5와 기존 pending REDUCE cancel finding은 중복 발견으로 계산하지 않습니다.

인수 직전 lead 업데이트: **R1 채택·보완 중**. gate `_capture_exposure_basis`의 기존 source 복구와 immutable-origin 영구 회귀를 추가하고 gate 두 suite 통과(`gate_source_recovery.txt`)를 보고했습니다. app prior-source 읽기 전 `campaign_source_recovery` callback은 W, bootstrap 주입은 lead가 진행합니다. 이는 lead 제공 상태이며 K가 후속 패치를 재검증한 결과는 아닙니다. **R2a supersession와 R2b WINDOW exact-expiry 실제 체결 증거는 아래 모두 저장 완료했습니다.**

대상: lead 작성 `app/manage_execution.py`, `app/bootstrap.py`, `manage/models.py`, `manage/lifecycle.py`의 desired-source 생산→공동 target→journal→실행. K가 작성한 risk/gate/exposure store는 소비 계약 확인 대상이며 독립 검수라고 주장하지 않습니다. 안전 렌즈 Russell 1명 사용 후 종료; 두 번째 요청은 실제 thread cap으로 생성되지 않았습니다. 외부 조사·LLM·replay·운영 동작은 실행하지 않았고, 적용할 세션 제공 skill은 없었습니다.

## 확정 finding

| ID | 판정 / 등급 | 재현 및 영향 | 코드 근거 | 최소 보완 계약 |
|---|---|---|---|---|
| R1 | accepted / S1 | desired source/target 첫 tx commit 성공 후 seal 실패. pipeline을 재생성해 두 HOLD tick을 실행해도 `desired source is unsealed or from the future; recover before allocation`으로 보통 축소가 재개되지 않음. 명시적 `recover_latest()` 후 동일 source로 실제 축소·stop 재설정 성공. 미래 source를 소비하는 누수는 아니며, 영속 source 복구 배선 누락으로 ordinary management가 계속 막히는 문제입니다. | `app/manage_execution.py:1737` source 읽기→allocation, `:1768`은 campaign journal만 recover, `:1814` prior-source strict read. `app/bootstrap.py:1531` allocator 위임. `infra/exposure_targets.py:557` 기존 복구 helper. `rg recover_latest 00_auto_trade/src/auto_trade`에서 해당 helper 정의만 발견. | runtime 정상 관리의 snapshot 이전에 기존 committed target/source 복구를 실제 clock으로 수행하고 이후 반드시 새 book capture/solve. 원 source evidence/expiry를 재발급하거나 옛 target 좌표를 재사용하지 않음. ordinary 복구 실패가 P0/P1·보호주문 경로를 막지 않아야 함. |
| R2 | accepted / S1 | (a) journal.commit 직후 실제 gate로 stronger source와 target revision 3 발행, parent version=1·Q=0.078 유지. 이전 결정이 체결되어 Q=0.0468, 최신 목표 Q=0.0234. (b) 같은 틈에서 WINDOW source가 정확히 만료돼 `expired`인데 이전 일반 축소가 체결됨. 둘 다 reduced=1/rearmed=1/errors=[]. | `app/manage_execution.py:1778` journal commit, `:1890` fresh parent-version 검사, `:1917` 실행. `:5198` prepare→claim. `infra/effect_store.py:4789` prepare 본문, `:5017` target 검사는 ENTRY/ADD만, `:5039` REDUCE는 actual residual 검사. `:10625` REDUCE durable denial은 approval TTL 이후 None. | source에서 유래한 P2/P3 일반 REDUCE에 영속 원결정/target/source 권한 검사를 prepare와 claim tx에 추가. 최신 target와 원 source active/lineage, 실제 parent/Q/I/R 및 physical clock을 재검증. P0/P1·PROTECT의 기존 긴급 경로는 유지. 상세 아래. |

R1 기존 테스트와 차이: `tests/auto_trade/app/test_manage_campaign_execution.py:231`은 **target seal 완료 후 journal.capture 실패**만 재현합니다. 아래는 **target commit 후 target seal 실패**입니다. 재생성한 것은 pipeline 객체이며 전체 OS 프로세스 재시작을 실행했다고 주장하지 않습니다. 같은 실제 임시 DB에서 재개 실패와 기존 helper로 회복되는 경계까지 확인했습니다.

실행 명령: repo root에서 아래 PowerShell; exit 0, 약 4.98초. 기존 fixture가 출력하는 exchangeInfo fallback 로그는 fake transport 경로입니다.

```powershell
@'
import sys, tempfile
from pathlib import Path
sys.path.insert(0, '00_auto_trade/src')
import pytest
from tests.auto_trade.app.test_manage_campaign_execution import (
    campaign, _ordinary_reduction, _pending, _pipeline, _advance, _rows, _joint)
from tests.auto_trade.app.test_manage_add_execution import _lease
from auto_trade.infra.exposure_targets import ExposureTargetsStore
with tempfile.TemporaryDirectory(prefix='desired-refute-seal-', dir='.tmp') as directory:
    gen = campaign.__wrapped__(Path(directory))
    h = next(gen)
    try:
        p = _ordinary_reduction(h)
        with pytest.MonkeyPatch.context() as patch:
            def fail_seal(self, digest):
                raise OSError('probe crash after target source commit')
            patch.setattr(ExposureTargetsStore, '_seal', fail_seal)
            errors = []
            result = h.pipeline._execute_campaign_plans(
                (p,), _lease(h.assembled), p.frame.observed_at, errors)
            print('initial', result, errors)
        print('committed', _rows(h,
            'SELECT decision_revision,visible_at FROM exposure_targets_v1 ORDER BY decision_revision'))
        h.pipeline = _pipeline(h.assembled)
        for tick in range(2):
            now = _advance(h)
            hold = _pending(h, with_add=False)
            errors = []
            result = h.pipeline._execute_campaign_plans(
                (hold,), _lease(h.assembled), now, errors)
            print('recreated_pipeline_hold', tick, result, errors)
            assert errors and 'desired source is unsealed' in str(errors)
        ExposureTargetsStore(h.assembled.effect_store.capture_source_path,
            clock=h.assembled.ticks._exchange_clock.now).recover_latest()
        now = _advance(h)
        h.assembled.effect_store.advance_protective_eval_watermark(p.plan.position_id, '3m', now)
        result = _joint(h, _pending(h, with_add=False))
        print('explicit_recovery', result)
        assert result['reduced'] == 1
    finally:
        try:
            next(gen)
        except StopIteration:
            pass
'@ | .venv/Scripts/python.exe -B -
```

요약 출력:

```text
initial reduced=0; OSError: probe crash after target source commit
committed revision=1 visible_at=1784376000.0; revision=2 visible_at=None
recreated_pipeline_hold 0 reduced=0; ApprovalConflict: desired source is unsealed or from the future; recover before allocation
recreated_pipeline_hold 1 reduced=0; ApprovalConflict: desired source is unsealed or from the future; recover before allocation
explicit_recovery reduced=1 rearmed=1
```

## R2 재현과 원인

R2a는 **더 강한 후속 source가 실제 발행된 뒤 옛 결정을 실행한 것**까지 입증합니다. 과다축소나 손익 손실은 입증하지 않았습니다. 후속 tick에서 나머지 축소가 가능하더라도, 이미 교체된 결정의 실행권한이 계속 유효한 것은 별도 결함입니다. R2b는 지원 WINDOW 계약의 만료 후 실행입니다. 현재 app live producer `manage_execution.py:1848`은 EPISODE를 생성하므로, WINDOW가 현재 live 데이터에서 생산된다고 주장하지 않습니다.

R2a 안전 검수자 실제 실행 원문, 01:50:46–48 KST / exit 0:

```powershell
@'
import sys,tempfile,pathlib,logging,hashlib,datetime
sys.dont_write_bytecode=True
r=pathlib.Path.cwd();sys.path[:0]=[str(r),str(r/'00_auto_trade/src')];logging.disable(logging.CRITICAL)
import pytest
import tests.auto_trade.app.test_manage_campaign_execution as t
p=r/'00_auto_trade/src/auto_trade/app/manage_execution.py'
print('START',datetime.datetime.now().astimezone().isoformat(),hashlib.sha256(p.read_bytes()).hexdigest())
gen=t.campaign.__wrapped__(pathlib.Path(tempfile.mkdtemp(prefix='safety_source_toctou_',dir=r/'.tmp')));h=next(gen)
try:
 pending=t._ordinary_reduction(h);initial=t._position(h);now=pending.frame.observed_at
 commit=h.pipeline._campaign_journal.commit;pub=[]
 def raced(*a,**kw):
  receipt=commit(*a,**kw)
  newer=t._ordinary_reduction(h,fraction=.7,evidence='refute:new-stronger-source-after-commit')
  portfolio=h.assembled.portfolio_store.current(now)
  requests=h.pipeline._campaign_target_requests((newer,),portfolio,now)
  batch=h.assembled.ticks._manage_pipeline._campaign_allocator((),portfolio,now=now,target_requests=requests)
  pub.append(batch.targets.parents[0])
  assert t._position(h).position_version==initial.position_version
  print('NEW_SOURCE_PUBLISHED','requests=',len(requests),'revision=',pub[-1].decision_revision,'target_q=',pub[-1].target_notional_usdt/pub[-1].valuation_price)
  return receipt
 with pytest.MonkeyPatch.context() as mp:
  mp.setattr(h.pipeline._campaign_journal,'commit',raced);errors=[]
  totals=h.pipeline._execute_campaign_plans((pending,),t._lease(h.assembled),now,errors)
 current=t._position(h)
 print('RESULT',totals,errors,'initial=',initial.open_quantity,'actual=',current.open_quantity,'old_target=',initial.open_quantity*.6,'new_target=',initial.open_quantity*.3)
 assert pub and not errors and totals['reduced']==1 and current.open_quantity==pytest.approx(initial.open_quantity*.6)
 print('ACCEPTED S1: superseded source/target still filled stale ordinary reduction')
finally:gen.close()
print('END',datetime.datetime.now().astimezone().isoformat(),hashlib.sha256(p.read_bytes()).hexdigest())
'@ | python -B -
```

```text
NEW_SOURCE_PUBLISHED requests=1 revision=3 target_q=0.023400000000000004
RESULT reduced=1 rearmed=1 errors=[] initial=0.078 actual=0.046799999999999994 old_target=0.0468 new_target=0.0234
START/END app SHA256=6d4363ec1fc056f65ca170200032deb3bfd01235b6ad92e373b799efdd687cfd
```

R2b K의 실제 WINDOW exact-expiry 실행 원문, exit 0 / 4.42초:

```powershell
@'
import sys, tempfile
from pathlib import Path
from dataclasses import replace
from datetime import timedelta
sys.path.insert(0, '00_auto_trade/src')
import pytest
from tests.auto_trade.app.test_manage_campaign_execution import campaign, _ordinary_reduction, _advance, _position
from tests.auto_trade.app.test_manage_add_execution import _lease
from auto_trade.risk.models import ExposureDemandValidity
with tempfile.TemporaryDirectory(prefix='desired-refute-window-', dir='.tmp') as directory:
    gen = campaign.__wrapped__(Path(directory)); h = next(gen)
    try:
        pending = _ordinary_reduction(h)
        original_allocator = h.pipeline._campaign_allocator
        original_commit = h.pipeline._campaign_journal.commit
        before = _position(h)
        source_info = {}
        def allocate(requests, portfolio, *, now, target_requests=()):
            adapted = tuple(replace(request, demand=replace(request.demand,
                validity_kind=ExposureDemandValidity.WINDOW, episode_id=None,
                expires_at=now + timedelta(seconds=1))) for request in target_requests)
            source_info['expiry'] = adapted[0].demand.expires_at
            return original_allocator(requests, portfolio, now=now, target_requests=adapted)
        def commit(*args, **kwargs):
            result = original_commit(*args, **kwargs)
            now = _advance(h)
            h.assembled.effect_store.advance_protective_eval_watermark(pending.plan.position_id, '3m', now)
            owners, sources = h.assembled.effect_store.read_management_exposure_basis(as_of=now)
            source = sources[pending.plan.position_id].demand
            source_info.update(now=now, status=source.status_at(now), version=_position(h).position_version)
            return result
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(h.pipeline, '_campaign_allocator', allocate)
            patch.setattr(h.pipeline._campaign_journal, 'commit', commit)
            errors = []
            result = h.pipeline._execute_campaign_plans((pending,), _lease(h.assembled), pending.frame.observed_at, errors)
        print('WINDOW_PROBE', {'before_Q':before.open_quantity, 'before_version':before.position_version,
              'after_Q':_position(h).open_quantity, 'source':source_info,'totals':result,'errors':errors})
        assert source_info['status'] == 'expired' and source_info['now'] == source_info['expiry']
        assert source_info['version'] == before.position_version
        assert result['reduced'] == 1 and not errors
    finally:
        try: next(gen)
        except StopIteration: pass
'@ | .venv/Scripts/python.exe -B -
```

```text
before_Q=0.078 before_version=1 after_Q=0.046799999999999994
expiry=now=2026-07-18T12:06:01+00:00 status=expired version=1
totals={flattened:0,reduced:1,rearmed:1,partial:0,added:0} errors=[]
```

R2 대조군 실행 원문(01:50:08–13 KST / exit 0). 최초 ordinary 탐색은 source 없이 target만 바꿔 publisher가 거부했습니다. 이 시도는 **rejected**, accepted 근거와 혼합하지 않습니다. P0 liquidation, P1 thesis-disqualifier는 후속 목표에도 전량청산이 유지됐습니다.

```powershell
@'
import sys,tempfile,pathlib,hashlib,datetime,logging
sys.dont_write_bytecode=True
root=pathlib.Path.cwd();sys.path[:0]=[str(root),str(root/'00_auto_trade/src')];logging.disable(logging.CRITICAL)
import pytest
import tests.auto_trade.app.test_manage_campaign_execution as t
from auto_trade.manage.models import Situation,SituationFact
p=root/'00_auto_trade/src/auto_trade/app/manage_execution.py'
print('START',datetime.datetime.now().astimezone().isoformat(),hashlib.sha256(p.read_bytes()).hexdigest(),flush=True)
for label in ('ordinary','p0','p1'):
 tmp=pathlib.Path(tempfile.mkdtemp(prefix='safety_target_toctou_',dir=root/'.tmp'));gen=t.campaign.__wrapped__(tmp);h=next(gen)
 try:
  initial=t._position(h);now=h.assembled.ticks._exchange_clock.now()
  pending=t._ordinary_reduction(h) if label=='ordinary' else t._pending(h,with_add=False,facts=(SituationFact(Situation.LIQUIDATION_IMMINENT if label=='p0' else Situation.THESIS_DISQUALIFIER_FIRED,now,('refute:hard-control',)),))
  original=h.pipeline._campaign_journal.commit;published=[]
  def replace_target_after_commit(*a,**kw):
   receipt=original(*a,**kw)
   before=t._position(h)
   batch=t._declared_target_allocator(h,initial.open_quantity*0.3)((),h.assembled.portfolio_store.current(now),now=now)
   after=t._position(h)
   assert before.position_version==after.position_version==initial.position_version
   published.append(batch.targets.parents[0]);return receipt
  with pytest.MonkeyPatch.context() as mp:
   mp.setattr(h.pipeline._campaign_journal,'commit',replace_target_after_commit)
   errors=[];totals=h.pipeline._execute_campaign_plans((pending,),t._lease(h.assembled),now,errors)
  positions=h.assembled.effect_store.read_open_protective_positions();qty=positions[0].open_quantity if positions else 0
  print(label,'errors=',errors,'totals=',totals,'initial_q=',initial.open_quantity,'after_q=',qty,'published=',len(published),flush=True)
  if not published:continue
  target=published[0]
  print('new_target_q=',target.target_notional_usdt/target.valuation_price,'new_target_revision=',target.decision_revision,'new_target_digest=',target.binding_digest,flush=True)
  if label=='ordinary':
   assert not errors and totals['reduced']==1 and qty==pytest.approx(initial.open_quantity*.6)
   print('ACCEPTED S1 stale ordinary target dispatch after newer target; expected old dispatch refusal',flush=True)
  else:
   assert totals['flattened']==1 and qty==0 and not errors
   print('CONTROL PASS hard exit allowed despite newer target',flush=True)
 finally:gen.close()
print('END',datetime.datetime.now().astimezone().isoformat(),hashlib.sha256(p.read_bytes()).hexdigest(),flush=True)
'@ | python -B -
```

```text
ordinary: published=0 reduced=0; ApprovalConflict: target does not preserve original desired quantity/expiry
p0: published=1 new_target_revision=4 new_target_q=0.0234 flattened=1 after_q=0 errors=[]
p1: published=1 new_target_revision=4 new_target_q=0.0234 flattened=1 after_q=0 errors=[]
```

### Lead 인수용 최소 권한 계약

1. 기존 `ApprovedOrder.source_decision_id`→봉인된 campaign journal의 원 `ManageDecision`/`campaign_plan`을 같은 effect DB tx에서 찾아 실제 campaign·parent·side·version·canonical decision·target revision/digest를 결속합니다. app이 최신 target을 임의 부착하거나 source ID를 새로 구성하는 방식은 피합니다. 기존 `CampaignActionPlan`의 `target_decision_revision`/`target_binding_digest`와 journal `snapshot_json`을 재사용할 수 있습니다. 기존 decoder가 복원한 snapshot의 `source_json` 안에 `target_publication`이 있습니다(`trade_campaign_ledger.py:2069`, `:2080`).
2. **source 기반 P2/P3 일반 REDUCE만** prepare/claim에서 최신 가시 target와 동일 결속인지, 원 desired source가 decision_at에 active인지, 명시 predecessor/supersession·원결정 digest가 일치하는지 검사합니다. expiry exact는 inactive이며 None/unknown·미봉인·cutoff 후 successor는 옛 source로 fallback하지 않습니다. 승인 TTL을 source expiry로 대신하지 않습니다.
3. clock은 실제 knowledge clock을 새로 읽고 같은 write tx의 durable visibility/authority와 비교합니다. app dispatch 검사만으로 끝내면 prepare→claim 경합이 남습니다. 봉인된 source/target와 실제 Q/I/R를 읽어 자기 주문의 filled+residual을 한 번만 계산하고, 원 full quantity를 이중 공제하지 않습니다. 현재 `_reduce_residual_denial`은 물리 Q 상한만 지키므로 원천 권한 검사와 역할이 다릅니다.
4. P0/P1·PROTECT는 기존 urgent owner를 유지합니다. 이 분류는 durable 원결정으로 증명해야 하며 호출자 flag만으로 우회시키지 않습니다. 이미 기록된 fill/accepted-maker late fill은 사실로 보존하고, 아직 실행되지 않은 ordinary effect의 재개·재검증은 durable binding으로 확인합니다. journal→dispatch뿐 아니라 prepare→claim/READY·CLAIMED 재개까지 회귀가 필요합니다.

권장 수정 범위: lead/W 소유 `app/manage_execution.py`의 전달·재개, lead `infra/effect_store.py`의 prepare/claim·재개, B/lead `infra/trade_campaign_ledger.py`의 기존 journal/normal-source provenance resolver. exposure source reader는 기존 계약 재사용. 이번 검수에서는 어느 파일도 수정하지 않았습니다.

## 기각·미확인 및 정상 경로 증거

| 가설 / 범위 | 판정 | 실제 근거·제한 |
|---|---|---|
| source를 바꾸지 않고 더 낮은 target만 넣어 실행 가능 | rejected | 위 첫 ordinary probe는 publisher에서 `target does not preserve original desired quantity/expiry`로 거부. R2a는 실제 `_campaign_target_requests`가 만든 명시 predecessor 후속 source를 사용합니다. |
| receipt/own-fill만으로 source 무한 재발급·runner floor 반복축소 | rejected in tested scope | `_campaign_target_requests:1826` 내용/election 기반 evidence, `:1831` 동일 evidence 또는 약한 D 재발급 억제, `:1855` explicit predecessor. 기존 실제 source/fill/restart·stronger signal·same-content-new-receipt 테스트 통과. 모든 market feature 변화의 의미를 입증한 것은 아닙니다. |
| 원 P0/P1·stop·normal directive가 항상 target에 덮임 | rejected in tested scope | pure 원 source priority/stop 보존 및 expired unknown/P0/P1 테스트, 실제 protection-repair-before-allocation/actual tighten→P1 exit, 위 경합 P0/P1 대조 통과. R2는 source 권한 만료/교체에 한정합니다. |
| 원 source canonical decision digest 변조가 runtime read에 통과 | rejected at authority boundary | `infra/exposure_targets.py:62` 비교, `:83` decoder가 같은 타입 재구성. 아래 inline probe에서 stop 4.0→3.9 변경 시 `demand source decision digest differs`. pure `TradeCampaignParent`만 단독 생성하는 테스트와 실제 영속 source 진입점을 구분합니다. |
| full target-journal 재개가 전부 구현됨 | rejected | sealed target 이후 journal crash는 기존 테스트 통과. target 자체 unsealed 재개는 R1 실제 실패. |
| journal commit 뒤 unknown successor, prepare→claim-only 경합, 전체 OS 재시작 | uncertain / 미실행 | R2a successor와 R2b exact WINDOW expiry는 실행. 이 추가 경우는 같은 원인에 대한 필요 회귀이며 별도 확정 finding 수에 포함하지 않음. |
| pending cancellation provenance / A5 actual-lot/canonical quantity | 기존 소유자 수정 중 / 이번 판정 제외 | B/W 알려진 작업을 중복 계상하지 않음. 이번 실행 결과는 아래 hash 시점 소스 기준. |

runner-floor scalar 부재 주장은 이미 이전 결과에서 철회했으며 여기서 재확인합니다: `manage/ports.py:152`의 `partial_residual_floor: Optional[float]`, `manage/service.py:2942` 소비, `app/manage_execution.py:4190` actual `tp1_residual_floor` 공급이 존재합니다. 현재 desired source는 이미 cap된 `directive.supersede.residual_quantity`를 `:1825`에서 사용합니다. 새 floor helper 필요 주장은 하지 않습니다.

canonical 변조 대조 실제 실행(exit 0 / 1.31초):

```powershell
@'
import sys
from dataclasses import replace
sys.path.insert(0, '00_auto_trade/src')
from tests.auto_trade.manage.test_campaign_controller import _desired_parent
from auto_trade.infra.exposure_targets import ExposureDemandSource, exposure_decision_digest
p = _desired_parent()
d = replace(p.desired_demand, source_decision_digest=exposure_decision_digest(p.desired_decision))
ExposureDemandSource(d, p.desired_decision)
wrong = replace(p.desired_decision, proposed_geometry=replace(p.desired_decision.proposed_geometry, stop_price=3.9))
try:
    ExposureDemandSource(d, wrong)
except ValueError as exc:
    assert str(exc) == 'demand source decision digest differs'
    print('CANONICAL_SOURCE_TAMPER_REJECTED', str(exc))
else:
    raise AssertionError('tampered original source accepted')
'@ | .venv/Scripts/python.exe -B -
```

## 실행한 기존 회귀

아래 선택식으로 **51개 exit 0**, 출력 100%. 저장소 addopts로 요약 수가 생략되어 같은 선택식을 collect-only(`-o addopts=''`)로 대조: `51/191 tests collected (140 deselected) in 1.54s`. 실제 실행에는 앞선 다른 `-k`도 있었으나 pytest는 마지막 아래 선택식만 적용했습니다. 추가 전체 회귀/무거운 replay는 실행하지 않았습니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/auto_trade/manage/test_campaign_controller.py tests/auto_trade/app/test_manage_campaign_execution.py -k 'original_normal_reduction or stronger_signal or source_target_commit or last_closed_parent or runtime_defers or new_receipt_same_market or actual_protection_repair or actual_tighten or original_partial or hold_and_own or expired_original or target_cannot_change or urgent_exit or campaign_parent_rejects_unpaired or p0_p1 or p1_dead or future_fact'
```

주요 실제 app coverage: `test_manage_campaign_execution.py:180` 원 D·stop·fill·floor·재생성, `:209` stronger signal lineage, `:231` sealed target→journal crash, `:255` empty tick FLAT, `:279` run_once ordinary deferral, `:425` receipt-only ADD 비갱신, `:517` evidence failure에도 protection 선행, `:870` tighten 후 P1 exit. pure coverage는 `test_campaign_controller.py:104` 원 source 보존, `:120` own-fill/HOLD, `:128` expiry, `:138` D 변조, `:144` urgent 우선, `:425` P0/P1×불완전 입력, `:572` future fact.

**현재 실패 경계는 R1/R2 inline probes로 보존했습니다.** 소스 수정 금지이므로 새 tracked failing pytest 파일을 추가하지 않았습니다. 위 probe의 exit 0은 결함을 재현하는 assertion이 성립했다는 뜻이지 수정 통과가 아닙니다.

## 관찰 스냅샷

01:44:57 KST SHA256, 경로는 `00_auto_trade/src/auto_trade/` 상대:

| 파일 | SHA256 |
|---|---|
| app/manage_execution.py | 6D4363EC1FC056F65CA170200032DEB3BFD01235B6AD92E373B799EFDD687CFD |
| app/bootstrap.py | 906BDBCBF0616B32D2CDB556D7EB288AB97742C8B8E2C91589C822CAA581F42E |
| manage/models.py | 29084BA0B256B959A7B5CC52B399880ED42D624A4B47FFA07BC3978C942AFC0C |
| manage/lifecycle.py | 970069D41EFCEF082A1A06E49813814DEF55798DDAB6D8202F0888511D262612 |
| infra/trade_campaign_ledger.py (B 수정 중) | 4792465F0CBCD0DC103E2AA098EB16249629738AD2EB1004210E206F36F93D4D |
| infra/effect_store.py (01:53:03 추가 확인) | DAEBE02BBF88D16FC81D44108DA254349E4B6F108DB01BF39480568D2A8D6F84 |

01:53:03 KST 재확인에서 첫 5개 hash는 위와 동일했습니다. W의 후속 패치에 이 결과를 통과 도장으로 적용하지 않습니다. 인수 대상은 두 실제 실패 원인과 원문 재현·긴급 대조군이며, 후속 수정 소유권은 lead/B/W에게 있습니다. 확인한 범위 밖의 부재나 경제적 성능을 주장하지 않습니다.

**01:59:37 KST 최종 저장 전 W 수정 관찰:** app/manage_execution.py=`046ADCFD55A0458C6EE0A52F48DE4CE11044C6BB116619A8AAAC9418DDB3E2CB`, manage/models.py=`D185BCA357E75F9B3E2A97F93790D328918FE93FE99E1F0EC4BA09CFA003455E`, manage/lifecycle.py=`835E1861EEC52C794822264F0410184E9CF4DF903BA4E3C5AF1575E4A3616CCB`. bootstrap/ledger/effect hash는 위와 동일합니다. 이후 소스의 dispatch는 `manage_execution.py:1881`, prepare 호출은 `:5228`로 이동했습니다. 본문 R1/R2 실행 근거의 행은 앞선 관찰 스냅샷 기준입니다. 이 새 W 스냅샷 전체를 재시험했다고 주장하지 않으며, R1/R2 보완 검증은 lead 인수 후 별도로 필요합니다.

## 2026-09-13 02:24 KST 이후 — W A5/R1 + lead/B R2 독립 후속 REFUTE

K는 app·시간·영속 실행권한, Aristotle 1명은 W의 순수 수량/격자/priority를 분담합니다. 외부 모델/LLM/replay/운영 DB·소스/테스트 편집 없음. K 자신의 gate/source 구현은 이번 독립 검수 대상이 아닙니다. W 인수 `manage_campaign_execution/a5_implementation.md`와 lead `verification/campaign_dispatch_races_fixture_fixed.txt`(8 passed/10.86s)는 읽었으며 작성자 결과와 아래 독립 실행을 구분합니다. lead의 후속 54-app 통과 및 unselected-source-parent guard 보완은 전달받은 상태이고 이번 새 finding의 반례를 포함했다고 주장하지 않습니다.

### F3 — accepted S1: pending R이 있는 P0/P1 full-close의 cap/approval 불일치

**02:28:15 KST 실제 재현, exit 0 / 6.68초.** 실제 임시 paper ENTRY/보호→ordinary REDUCE 준비·claim 후 fill 직전 중단→새 P0/P1 campaign decision/dispatch 순서입니다. Q=0.078, 실제 미체결 R=0.031. 새 hard decision은 FULL_EXIT, priority=0 또는1, cap=Q−R=0.047인데 `build_flatten_directive`의 approval은 full Q=0.078입니다. R2 prepare에서 `campaign_dispatch_quantity_exceeds_cap`으로 거부되고 새 체결0·Q=0.078·현금 불변입니다.

| 근거 | 의미 |
|---|---|
| `manage/lifecycle.py:433` hard pending_reduce, `:436` quantity=Q−R | 원 priority/full action을 유지하면서 부분 잔량 cap을 기록 |
| `manage/intent.py::build_flatten_directive` 및 `app/manage_execution.py:1946` builder 선택 | FULL_EXIT가 frame의 전체 Q approval로 변환됨 |
| `app/manage_execution.py:3836` FlattenDirective→`_market_reduce`, `:5248` 부근 prepare | 그 전체 quantity로 실제 effect 준비를 시도 |
| `infra/trade_campaign_ledger.py:2165` 부근 quantity/cap 검사, 뒤의 urgent return | urgent 우회 이전에 Q > Q−R이 거부됨 |

재현 범위는 실제 `_execute_campaign_plans`→journal→dispatch→prepare이며, `run_once` 전체에서 이 입력이 반드시 생성된다고 주장하지 않습니다. 그러나 public campaign controller의 P0/P1×pending-R 계약과 실제 소비 경로가 불일치함은 실행으로 확인했습니다. A5 optional grid나 release 구현 문제가 아니며, R2의 원천 검사를 제거할 근거도 아닙니다.

최소 보완: hard decision cap·approval·order가 **같은 실제 R 처리 계약**을 가져야 합니다. accepted/unknown R을 0으로 바꾸거나 urgent라서 cap 검사를 일괄 무시하지 않습니다. 기존 미수락 ordinary R을 먼저 원자적 취소할 수 있는 경우에는 확정 후 Q를 재결속하고, 이미 수락된 R을 남기는 경우에는 새 urgent 주문을 Q−R에 맞추는 기존 실행 수량 경로가 필요합니다. 원 P0/P1 priority·보호·late-fill 사실 기록은 유지합니다. cap=0 및 accepted/unknown R 대조도 후속 회귀에 포함해야 합니다.

실제 실행 원문:

```powershell
@'
import sys, tempfile, logging, json, hashlib
from pathlib import Path
from datetime import datetime
sys.path.insert(0, '00_auto_trade/src')
logging.disable(logging.CRITICAL)
import pytest
import tests.auto_trade.app.test_manage_campaign_execution as t
from auto_trade.manage.models import Situation, SituationFact
for label,situation in [('p0',Situation.LIQUIDATION_IMMINENT),('p1',Situation.THESIS_DISQUALIFIER_FIRED)]:
    gen=t.campaign.__wrapped__(Path(tempfile.mkdtemp(prefix='a5-urgent-pending-',dir='.tmp'))); h=next(gen)
    try:
        with pytest.MonkeyPatch.context() as mp:
            old=t._pending_reduce(h,mp)
        now=t._advance(h)
        pending=t._pending(h,with_add=False,facts=(SituationFact(situation,now,('refute:urgent-with-working-reduce',)),))
        before=t._position(h)
        economics=t._economics(h)
        errors=[]
        totals=h.pipeline._execute_campaign_plans((pending,),t._lease(h.assembled),now,errors)
        recorded=json.loads(t._receipts(h)[-1]['decisions_json'])
        q=before.open_quantity
        r=h.assembled.effect_store.read_projection(old).requested_quantity
        print(label,{'Q':q,'R':r,'decisions':[(x['action'],x['priority'],x['campaign_plan']['requested_quantity']) for x in recorded],
            'totals':totals,'errors':errors,'after_Q':t._position(h).open_quantity})
        assert recorded[0]['campaign_plan']['requested_quantity']==pytest.approx(q-r)
        assert not any(totals.values()) and any('campaign_dispatch_quantity_exceeds_cap' in e for _,e in errors)
        assert t._position(h).open_quantity==q and t._economics(h)==economics
    finally:gen.close()
for name in ('app/manage_execution.py','manage/lifecycle.py','manage/intent.py','infra/trade_campaign_ledger.py'):
    p=Path('00_auto_trade/src/auto_trade')/name
    print('HASH',name,hashlib.sha256(p.read_bytes()).hexdigest())
print('AT',datetime.now().astimezone().isoformat())
'@ | .venv/Scripts/python.exe -B -
```

```text
p0 Q=.078 R=.031 decision=(full_exit,0,.047) all totals=0
  ApprovalConflict: campaign_dispatch_quantity_exceeds_cap; after_Q=.078
p1 Q=.078 R=.031 decision=(full_exit,1,.047) all totals=0
  ApprovalConflict: campaign_dispatch_quantity_exceeds_cap; after_Q=.078
```

초기 같은 P1 probe는 반례 출력 후 TemporaryDirectory cleanup의 Windows open SQLite handle 때문에 exit 1이었습니다. 위 재실행은 repo `.tmp` fixture와 gen.close로 분리해 assertion 및 exit 0을 확인했습니다. 정리 오류를 제품 finding으로 계산하지 않았습니다.

02:28 실행 hash: app/manage_execution `02860045CAA313E114E8733B09A788FDFBD9F25B41D2F55B2330737CA9FFE495`; lifecycle `835E1861EEC52C794822264F0410184E9CF4DF903BA4E3C5AF1575E4A3616CCB`; intent `09AA2D5B198934417CF54AA02E0CFBD756D63F5D074ADD1A120593CE54768CD4`; 작성 중 B ledger `B9A8F7CAF84A772091101EC06B40698F6C4AEDF4F23E6478B5E7A3E553C50C8A`. 아래는 이번 후속 검수의 최종 인수 내용입니다.

### F4 — accepted S2: canonical PARTIAL이 기존 residual-ratio 검사와 양립하지 않음

Aristotle의 독립 quant probe를 K가 **02:36:01 KST, exit 0 / 1.00초**에 assertion으로 재현했습니다. 유효한 typed controller 입력 Q=100, D=.005, price=5, step=.001에서 controller는 canonical PARTIAL=99.995를 선출합니다. builder는 `residual/Q=.00005 < DUST_RESIDUAL_FRACTION(.0001)`로 `ValueError: partial exit leaves dust residual (full close); use FULL_EXIT / EXIT_ONLY`를 발생시킵니다.

생산 `manage/lifecycle.py:523`→`:533` 격자 내림→`:541` PARTIAL 선출, 소비 `manage/intent.py:647` canonical 수량 보존→`:668` 기존 ratio 거부, 실제 adapter 호출점 `app/manage_execution.py:1948`입니다. controller의 유효 반환이 builder의 입력 계약을 만족하지 않습니다. **이번 실증은 controller→builder 순수 계약까지이며, 실제 normal source producer가 이 Q/D 비율을 발행하는 run_once 반례는 미실행**입니다. F3의 실제 prepare 거부와 같은 수준의 live 경로 실증으로 확대하지 않습니다.

최소 보완: canonical absolute PARTIAL의 잔량 검사를 controller와 builder가 공유하는 의미로 맞춰야 합니다. D>0을 없애 FULL로 승격하면 원 desired-source 보존이 깨집니다. 현재 예외를 잡아 성공 처리하거나 새 경제적 숫자를 추가하는 것도 해결이 아닙니다. 실제 생산 가능한 source fixture와 `D>0, D/Q<.0001`, 정확한 grid, 원 stop/floor 보존 회귀가 필요합니다. 권장 소유 파일은 W/lead의 `manage/lifecycle.py`, `manage/intent.py`, 관련 controller/intent 테스트입니다.

재현 명령(파일 생성 없음; 마지막 import 이후 현재 U1 optional 모델 변경이 들어온 상태도 아래 hash로 구분):

```powershell
@'
import sys
sys.path.insert(0,'00_auto_trade/src')
from tests.auto_trade.manage import test_campaign_controller as t
from auto_trade.manage.lifecycle import propose_campaign_actions
from auto_trade.manage.intent import build_reduce_directive,build_flatten_directive
from auto_trade.manage.models import Priority,ManageAction
from auto_trade.manage.priority import _POLICY
from auto_trade.manage.ports import ManageFrame,PositionSnapshot
hard=[x for x in _POLICY.values() if x.priority<=Priority.P1_HARD_INVALIDATION]
assert len(hard)==6 and all(x.action is not ManageAction.PARTIAL_EXIT and
    x.conviction_action is not ManageAction.PARTIAL_EXIT for x in hard)
print('P0/P1 policies=6 PARTIAL=0')
for q,desired,floor in [(100.,.005,0.),(.078,.0761,.0075),(.078,0.,1e12)]:
    p=t._parent(remaining_quantity=q)
    v,target=t._case((p,),(desired,),rebalance_floor_notional_usdt=floor)
    d,=propose_campaign_actions(v,target)
    f=ManageFrame(frame_id='refute',observed_at=t.NOW,mark_price=5.,
        kill_exit_required=False,protected_quantity=q,
        position=PositionSnapshot(position_id=p.position_id,
            position_version=p.position_version,symbol='BTCUSDT',side=p.side,
            entry_price=5.,open_quantity=q,scenario_id='refute',leg_id='refute'))
    if q==100.:
        assert d.action is ManageAction.PARTIAL_EXIT and d.campaign_plan.requested_quantity==99.995
        try:build_reduce_directive(d,f,issued_at=t.NOW,ttl_sec=30)
        except ValueError as e:
            assert 'dust residual' in str(e)
            print('F4 REPRODUCED',q,desired,d.campaign_plan.requested_quantity,str(e))
        else:raise AssertionError('expected current contract mismatch')
    elif desired>0:
        a=build_reduce_directive(d,f,issued_at=t.NOW,ttl_sec=30)
        assert a.approval.quantity==.001 and a.approval.quantity*5<floor
        print('FLOOR OBSERVATION raw_delta=',(q-desired)*5,'floor=',floor,
              'actual_notional=',a.approval.quantity*5)
    else:
        a=build_flatten_directive(d,f,issued_at=t.NOW,ttl_sec=30)
        assert d.action is ManageAction.FULL_EXIT and a.approval.quantity==q
        print('FULL CONTROL floor=',floor,'quantity=',a.approval.quantity)
'@ | .venv/Scripts/python.exe -B -
```

```text
P0/P1 policies=6 PARTIAL=0
F4 REPRODUCED 100.0 0.005 99.995 partial exit leaves dust residual (full close); use FULL_EXIT / EXIT_ONLY
FLOOR OBSERVATION raw_delta= 0.009499999999999995 floor= 0.0075 actual_notional= 0.005
FULL CONTROL floor= 1000000000000.0 quantity= 0.078
```

### 이번 판정: 수정 확인 / 기각 / 미확인

| 경계 | 판정 | 실행 또는 코드 근거와 한계 |
|---|---|---|
| 앞선 R1: target commit→seal failure 후 prior source 읽기 | **resolved in tested scope** | `app/manage_execution.py:1710` paired callback 필수, `:1714` 복구 후 actual clock 재취득; bootstrap `:1547` 주입. 실제 `test_committed_unsealed_target_recovers_before_hold_source_read:1175`, recovery fail/missing 2건, protection 선행·새 clock·urgent 결과 보존 3건 통과. 앞선 01시대 R1 실패 서술은 보완 전 증거입니다. |
| 앞선 R2: journal/prepare/fill 사이 source successor·WINDOW expiry | **resolved in tested scope** | app `test_original_reduction_authority_is_rechecked_at_actual_effect_boundary:840`의 commit/prepare/fill×successor/expiry 6건, `:805` 새 journal 이후 미실행 fill 거부+새 cancel 1건 통과. B effect의 실제 prepare/claim/첫 taker fill tx 공통 ref 호출과 대조. |
| R2 unknown target / source 없는 target revision 변경 | **rejected as current leak in tested scope** | B `test_trade_campaign_ledger.py:152` prepare/claim/fill×unknown/target_drift 6건 통과. fill은 옛 event clock을 주어도 현재 권한으로 거부하며 position/fill/campaign cash/attribution 네 표 불변을 assertion. U1 후속 전 범위 검증은 아님. |
| 원 P0/P1이 ordinary target successor 때문에 모두 차단 | **rejected in no-pending-R controls** | B `:179` P0/P1 2건 실제 prepare→claim→fill→flat 통과. F3의 R>0 케이스는 별도 accepted S1이며 이 대조가 해결하지 못합니다. |
| 현재 P0/P1 PARTIAL이 bracket 누락 때문에 차단 | **rejected** | `manage/priority.py:44`의 P0/P1 6개 정책은 기본·대안 모두 PARTIAL을 생성하지 않음. 위 inline assertion. 현재 도달하지 않는 경로를 urgent 누수로 주장하지 않습니다. |
| original source expiry를 fresh bracket receipt가 갱신 | **rejected at inspected adapter boundary** | `app/manage_execution.py:1932` 원 bracket digest/version/usability와 `:1936` 현재 filter를 각각 검증하며 as_of/expires_at은 filter 동등성에서만 제외. 원 window 검사를 제거하지 않음. 아래 실제 bracket 선택 테스트로 추가 대조합니다. |
| legacy 주문이 retry에서 새 campaign ref 획득 | **rejected in tested scope** | B `:267` 기존 NULL 유지·retroattach 거부·column 없는 read-only 재개에서 migration 0. `:188` 새 campaign 누락 ref 거부·원 ref immutable, `:130` actual fill과 read-only reopen trace 통과. |
| lot 내림 뒤 승인 notional이 rebalance floor보다 작음 | **uncertain, 숫자 관찰만 확정** | 위 .0095 raw delta→floor .0075 통과→.005 실행 notional. `lifecycle.py:513`에서 floor, `:533`에서 grid 적용. plan06 `:280`은 목표 변경 deadband·비용 기반 HOLD를 요구하나 해당 scalar를 최소 주문 notional로 정의하지는 않음. 실제 비용 입력/경제적 계약 미확인으로 S1/S2 확정 수에 넣지 않습니다. ENTRY minNotional을 REDUCE에 가져오는 수정은 제안하지 않음. |
| accepted-maker late fill을 R2가 새 ordinary 권한으로 검열 | **코드 대조에서 그 경로의 fence 제외 확인; 새 결합 반례는 미실행** | effect `:6529`는 passive acceptance row가 있는 maker를 제외. row 생산 `accept_passive_order:2408` 자체는 현재 campaign/target/budget를 검증하고 `:2416`에서 기록. 이는 bare maker 문자열만으로 우회하는 경로와 다름. 새 campaign ref×accepted maker×expiry 실제 결합 fixture는 이번 선택 테스트에 없음. |
| 첫 taker partial 뒤 잔여와 후속 권한 변경 | **uncertain / 이번 새 probe 미실행** | effect `:6531` first positive fill만 fence. app은 PREPARED 주문에서만 새 market fill을 시뮬레이션하고 이미 PARTIAL인 투영은 partial 결과로 반환하는 기존 경로가 있음. 추가 체결 사실 보존과 신규 실행 권한을 구분해야 하며, 조건 하나만 보고 누수로 확정하지 않음. |
| 원 residual floor scalar 부재 / 새 helper 필요 | **rejected, 기존 정정 유지** | `manage/ports.py`의 실제 `partial_residual_floor`와 service 소비 존재. app `:1953` 원 D를 partial floor로 보내고 `:3930` campaign canonical plan은 기존 fraction cap 재실행을 피함. bool만 있다는 옛 주장은 이미 철회했으며 부활시키지 않음. |

F3/F4 외 새 S0/S1 실증은 없습니다. accepted는 해당 반례가 실제 성립했다는 뜻이며 수정 완료 표기가 아닙니다. 소스 변경 0이므로 tracked failing pytest를 추가하지 않았습니다. F3/F4 inline exit 0은 **실패 동작을 기대한 assertion이 통과**한 결과입니다.

### 독립 실행 명령과 결과

K — 실제 app R1/R2, 직렬 실행:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py -k 'original_reduction_authority or unexecuted_campaign_reduce or committed_unsealed_target or paired_recovery_failure or recovery_advances_knowledge or recovery_failure'
```

`13 passed, 41 deselected in 28.93s`.

K — B 변경 중 의존성의 경합/urgent/legacy 선택 실행:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/infra/test_trade_campaign_ledger.py -k 'dispatch_durable_p0_p1 or dispatch_legacy_null or dispatch_new_campaign or dispatch_ref_preserves or (dispatch_ordinary_races and (unknown or target_drift))'
```

`11 passed, 65 deselected in 12.98s`.

K — 실제 A5 bracket 누락/만료/변경과 FULL 대조, 앞 테스트 종료 후 직렬 실행:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py -k 'actual_missing_or_unusable_bracket or actual_missing_bracket_and_large_floor or actual_partial_rechecks_current_bracket'
```

`11 passed, 43 deselected in 14.09s`. 누락/잘못된 bracket에서 optional partial 억제, 큰 floor·bracket 누락이어도 ordinary D0 및 P0/P1 FULL 허용, 원 bracket 만료·version/filter 변경 재검증을 실제 app fixture에서 확인했습니다. F3의 pending-R 조건은 이 선택군에 없으며 해결 증거가 아닙니다.

Aristotle — W 순수 controller/intent, 직접 실행한 출력 인수:

```powershell
python -B -m pytest -o addopts= -q --tb=short -p no:cacheprovider tests/auto_trade/manage/test_campaign_controller.py tests/auto_trade/manage/test_intent.py
```

`231 passed in 0.74s`. 독립 quant 하위 역할은 결과 인수 후 종료했습니다. 작성자 W의 48, lead의 54 app/82 gate, B의 진행 중 231+fixture 보완과 이 숫자들을 합산하지 않습니다.

### A5 관찰 전후 hash와 변경 경계

02:24 KST 관찰→02:28 F3 actual→Aristotle 02:29 종료→K 02:36:01 F4 assertion 전후 순서입니다. 02:36의 아래 값은 inline probe의 시작·종료에서 모두 동일했습니다. **manage/models·execute/models·B ledger/effect는 검수 도중 다른 소유자가 변경했으므로, 앞의 test 결과를 이 후속 U1 전체 승인으로 적용하지 않습니다.** 특히 13/11 테스트 process의 파일별 import 순간 hash를 별도 추적한 것은 아닙니다. F3는 02:28 hash, F4는 02:36 hash로 재현 범위를 고정합니다.

경로는 `00_auto_trade/src/auto_trade/` 상대입니다.

| 파일 | 02:24 SHA256 | 02:36:01 SHA256 |
|---|---|---|
| manage/models.py | D185BCA357E75F9B3E2A97F93790D328918FE93FE99E1F0EC4BA09CFA003455E | 5C6F224687DB3B92C4BB8893135B38C8DDB7A8C9F3227D50E5B7B97E019E250A |
| manage/lifecycle.py | 835E1861EEC52C794822264F0410184E9CF4DF903BA4E3C5AF1575E4A3616CCB | 동일 |
| manage/intent.py | 09AA2D5B198934417CF54AA02E0CFBD756D63F5D074ADD1A120593CE54768CD4 | 동일 |
| app/manage_execution.py | 02860045CAA313E114E8733B09A788FDFBD9F25B41D2F55B2330737CA9FFE495 | 동일 |
| app/bootstrap.py | 31E697178302F3ECAD237283B75B80BF04D4C878409663D12AA5B7875AD194BF | 동일 |
| infra/trade_campaign_ledger.py (B) | B9A8F7CAF84A772091101EC06B40698F6C4AEDF4F23E6478B5E7A3E553C50C8A | E961D8E3DA0B6FA969D51D32F3352CFEB408AC946746D89279D41EA3342A194A |
| infra/effect_store.py (B/lead) | 5767F87A05CDC01377E8B78745A83AED36E6292F5869F04EC75A8DF393926DC4 | 18214AECD26CB18AA7D001AEEC616E42786005DA24CE2E0BB7E0FADBE8AB75B1 |
| execute/models.py (B/lead) | AE06A0561D7B909AC8C780634C144CB90BDE1367EB945829DD29B233C638CD96 | CAB76B89EF7E5B726405561611EC852F5B85A23630FC1B9C8316462743D1DB62 |

02:36 test SHA256: app/test_manage_campaign_execution `A5A0D6107881109F11F95950E52C7F13323A54B924552C46355D69A5ED14372C`; manage/test_campaign_controller `A100E65974A1372234B6BD73EB23C08C5D5224359F270CB835D4DE7D0D650504`; manage/test_intent `84E366AA4B6051D2F72EF6A5D74449077ED4A0D57647B7D87D6173D16D8D90C9`; infra/test_trade_campaign_ledger `F77BEE078F9338393D75C2ED5D960C347DE45A47743F5FCCFFE26B18A808A28D`.

**02:40:01 KST 저장 전 변경 관찰:** lead U1/후속 작업으로 manage/models=`BDC6BDC1919E017BCEDF0E928994FE1CBFBA30C0CDA9456BC0C79FBF6CB1C15F`, lifecycle=`7DD6CAEBCFF02A74BC5C63FE012C50091AE523DBB43B0BF833BF856528D3BC50`, app/manage_execution=`9E943B9B65837CF7A61E8EF4C2D5887CF803E8C4DF933523909D8DDCEE3E0C17`, B ledger=`EB21A91D16AE6DF01752DC16A8DEA8C73A3DA90AEBF179D33836CE95994C6D96`로 바뀌었습니다. intent/effect/execute 모델은 02:36 값과 동일합니다. 앞선 A5 판정은 고정된 probe 시점 기준이며 이 02:40 후속 구현 전체를 재검증한 것이 아닙니다. lead가 F3를 채택해 실제 full-close·pending R/unknown 관계를 검토 중이라는 회신을 받았습니다. 현재 F3의 수정 완료·재검증은 미확인입니다.

이번 쓰기는 본 결과 파일뿐입니다. source·tracked test 수정, 새 release 구현·U1 selector·S18 구현, 자작 gate의 독립 검수로 범위를 넓히지 않았습니다. 인수 대상은 **F3 accepted S1 실제 dispatch 반례, F4 accepted S2 순수 계약 반례, R1/R2 및 A5 선택 회귀 결과와 위 한계**입니다.

## F3 수정 후 독립 재확인 — 실제 관찰 시계 2026-09-13 02:42:03 KST 이후

lead 저장 출력 `verification/campaign_urgent_pending_after.txt`를 직접 읽었습니다: **34 passed, 277 deselected in 3.61s**. 작성자 결과이며 아래 독립 실행과 구분합니다. 현재 `manage/lifecycle.py:434`는 hard FULL_EXIT/EXIT_ONLY의 cap을 `parent.remaining_quantity`로 사용합니다. pending R을 체결된 재고로 공제하지 않는 변경이며 builder의 actual-Q close_position 의미와 일치합니다. 원 R2 cap 검사는 유지되어 있습니다.

독립 실행:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/manage/test_campaign_controller.py tests/auto_trade/app/test_manage_campaign_execution.py -k 'urgent_full_close_uses_actual_inventory or hard_close_tracks_actual_inventory or p0_p1_preserves_existing_election'
```

**2 failed, 31 passed, 226 deselected in 3.24s**. pure 31개는 actual Q, unknown pending, pending cancel, unknown Q→None, 원 priority/cancel companion 및 실제 Q/version 변경 identity를 통과했습니다. 두 actual app 테스트는 아래 F5에서 ordinary pending fixture 생성 중 실패하여 **F3 수정 경계에는 도달하지 못했습니다**. 따라서 이번 독립 결과는 F3 pure 수정 확인이며 actual dispatch 수정 완료 확인은 아직 아닙니다.

작성자의 새 actual test(`tests/auto_trade/app/test_manage_campaign_execution.py:805`) assertions도 읽었습니다: FULL filled 합계=actual Q, old pending projection 불변, 뒤늦은 미실행 old taker fill은 superseded로 거부되고 네 경제 표가 그대로입니다. 실제 test 재실행이 F5 전에 실패했으므로 이 assertion들이 이번 독립 실행에서 성립했다고 표현하지 않습니다.

### F5 — accepted S1, 작성 중 B/U1 스냅샷의 origin 변수 타입 충돌

**실제 실패:** 두 P0/P1 case가 `_pending_reduce:711`에서 동일하게 다음 오류를 받았습니다.

```text
AttributeError: 'sqlite3.Row' object has no attribute 'intent'
FAILED test_urgent_full_close_uses_actual_inventory_despite_unfilled_ordinary_reduction[liquidation_imminent]
FAILED test_urgent_full_close_uses_actual_inventory_despite_unfilled_ordinary_reduction[thesis_disqualifier_fired]
```

`infra/trade_campaign_ledger.py:2040`의 `_origin_head()`는 typed `PendingCampaignAddOrigin` 목록을 `origins`로 받습니다. 같은 `capture()`의 `:2059`에서 부모별 scenario 소유권 SQL `fetchall()`이 **동일 변수 origins를 sqlite3.Row 목록으로 덮습니다**. `:2090`의 `o.intent.position_id`가 이 Row에 접근하여 실패합니다. ADD가 없는 ordinary REDUCE fixture에서도 부모의 기존 ENTRY provenance row가 있으므로 실제 재현됩니다. producer→consumer 전체가 같은 함수이며 원인 별도 추측은 필요하지 않습니다.

**범위:** B가 작성 중인 U1 의존성을 관찰한 통합 실패입니다. F3 cap 실패의 재발이나 최종 B 구현의 검수 판정으로 합치지 않습니다. app은 ordinary campaign을 준비하지 못하며 본 테스트는 새 urgent 동작을 아직 만들지 못합니다. 최소 보완은 typed origin 목록과 SQL scenario origin 목록의 변수 분리입니다. 해당 source 소유는 B/lead이고 K 소스 편집 0입니다. 위 실제 2개 test와 ordinary REDUCE/HOLD·ADD origin capture 회귀가 필요합니다.

실제 시계 및 SHA256:

| 파일 | 02:42:03.436739+09:00 관찰 | 02:43:02.951980+09:00 관찰 |
|---|---|---|
| manage/models.py | BDC6BDC1919E017BCEDF0E928994FE1CBFBA30C0CDA9456BC0C79FBF6CB1C15F | 동일 |
| manage/lifecycle.py | 78FE6D434FCC865CD1716D5F404A20DAB5063D4DBAA4AA32614A5D3056F3844F | 동일 |
| app/manage_execution.py | 9E943B9B65837CF7A61E8EF4C2D5887CF803E8C4DF933523909D8DDCEE3E0C17 | 동일 |
| infra/trade_campaign_ledger.py (B 작성 중) | 69B7ECD98285C06934287249A328AB369B3C90E4BB2BDBD92213F1115F966607 | 3D26ECF012F66D33C42C5CD6BBF9E1A0BD5EC0F0641163A0F7E48CDBFB288E6C |
| infra/effect_store.py | 18214AECD26CB18AA7D001AEEC616E42786005DA24CE2E0BB7E0FADBE8AB75B1 | 동일 |

B 파일은 이 사이에도 변경됐고 02:43 후 원문 read에서 위 충돌을 확인했습니다. test import 순간 파일 hash를 고정 복사한 것은 아닙니다. F4는 별도 accepted S2 순수 계약으로 유지하며 이번 작업에서 source를 바꾸지 않았습니다.

**추가 read-only 대조:** R2 `validate_campaign_dispatch_ref`의 quantity/cap 검사는 urgent 분기보다 앞에 그대로 존재합니다(02:44 원문 `trade_campaign_ledger.py:2513`→`:2521`). 기존 `effect_store.py:10700`의 claim-time actual position 수량 재조회와 `position_not_open/reduce_exceeds_open`도 유지됩니다. `:8250`의 orphan REDUCE 정리는 zero-fill READY/CLAIMED+PREPARED에 한정하며 이미 채워진 투영을 지우는 코드가 아닙니다. 이 대조는 guard가 없다는 가설을 기각하는 코드 근거이고, 막힌 actual test를 대신하는 실행 검증은 아닙니다.

**실제 시계 02:45:28.995668+09:00 최종 확인:** B ledger SHA256=`26F3B6B1185863831C697ED303CBAD8948DC4861F4A50772125870CAD92C31B6`. 변경 중에도 F5의 변수 충돌이 `:2042` typed origins→`:2061` SQL origins→`:2092` `.intent` 소비로 남아 있습니다. 같은 실패를 반복 실행하지 않았습니다. 다음 actual F3 검증은 이 의존성 수정 후 위 두 app case를 다시 실행하면 됩니다. 이번 턴 결과는 **F3 pure 31 통과 / actual 2개는 F5로 미도달 / F5 accepted S1 통합 오류**입니다.

## 2026-09-13 02:58:32 KST 이후 superseding review — F3/F4/F5 수정 확인과 U1

**이 절이 F3/F4/F5의 최신 상태입니다. 앞선 accepted 반례와 02:45 실패는 역사 증거로 보존합니다.** 소스/테스트 편집 없이 임시 fixture에서 독립 실행했습니다. B 파일은 계속 작성 중이므로 아래 관찰 hash와 테스트 process가 읽은 범위를 구분합니다.

| finding | 최신 판정 | 독립 확인 |
|---|---|---|
| F3 pending-R hard FULL cap 불일치 | **accepted → fixed in tested scope** | permanent actual P0/P1 2개 통과. FULL quantity=actual Q, 옛 pending projection 불변, 뒤늦은 미실행 old fill 거부·경제 불변까지 assertion 도달. R2 cap guard 완화 없음. |
| F4 canonical absolute PARTIAL의 ratio 거부 | **accepted → fixed in tested scope** | permanent pure 1개 + actual gate/journal/effect/잔여 보호/재시작 1개 통과. canonical quantity는 양수 잔량 조건을 유지하고 legacy fraction ratio에만 예외. legacy `test_partial_exit_dust_residual_is_rejected`도 별도 통과. 실제 normal source가 임의의 극소 D를 생산한다는 주장은 하지 않음. |
| F5 typed origin/SQL Row 변수 충돌 | **accepted → fixed in tested scope** | B의 `source_scenarios` 분리 원문 확인. 위 actual 3개가 기존 F5 실패점을 지나 완료했고 U1 restoration actual 6개도 통과. 02:45의 오류를 현재 미해결로 읽으면 안 됩니다. |

사용자가 말한 F3 2 + F4 2는 현재 파일에서 **F3 actual 2, F4 pure 1+actual 1**로 확인됩니다. actual 4개라고 숫자를 부풀리지 않습니다. legacy ratio 대조 1개를 더해 독립 총 5개입니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py -k 'urgent_full_close_uses_actual_inventory or absolute_positive_target_retains_small_legal_residual'
# 3 passed, 59 deselected in 8.98s
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/manage/test_campaign_controller.py::test_absolute_partial_keeps_positive_target_below_legacy_fraction_floor tests/auto_trade/manage/test_intent.py::test_partial_exit_dust_residual_is_rejected
# 2 passed in 0.59s
```

작성자 receipts 직접 read: `campaign_urgent_pending_after.txt`=34 passed/3.61s, `campaign_absolute_dust_capture_fixed.txt`=8 passed/3.25s, `campaign_origin_capture_scope_fixed.txt`=1 passed/4.58s, `campaign_origin_app_second.txt`=6 passed/17.78s. 이 숫자들은 독립 실행에 합산하지 않습니다.

### U1 현재 실제 경로와 독립 선택 실행

`app/manage_execution.py:1718` `_campaign_add_origins`→`:1728` 원 full intent 복원→CLAIMED면 `:1736` 기존 attempt 재개; 나머지는 `:1753` 현재 입력/06 사전검증→`:1765` 원 cap을 포함한 plural request→`:1776` 단일 공동 allocation→`:1808` capture→`:1817` sealed 선택 commit→`:1835` 기존 dispatch 경로입니다. actual dispatch는 원 intent의 생성/만료·rung·decision identity를 바꾸지 않습니다. legacy/new fresh ADD 선출과 carried origin은 `manage/lifecycle.py:556`에서 new evidence 또는 원 expires_at으로 구분합니다.

B `trade_campaign_ledger.py:1690`은 원 fresh ADD 선택에서 full intent+원 cap/expiry를 만들고, `:1705` exact original PK를 다시 검증합니다. `:1722`는 최신 head 하나와 그 exact origin 참조만 읽으며 positive fill/expiry/terminal/physical parent version/root 변경을 퇴역 이유로 구분합니다. `:1815` disposition은 동일 campaign/revision/decision에만 적용하고 unsealed/future를 거부합니다. `commit:2244`는 새 row에 selection_digest를 기록하며, read가 legacy NULL을 채워 넣는 방식은 아닙니다. 행 번호는 이 절 최초 read 시점이며 B 후속 편집으로 이동할 수 있습니다.

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py -k 'same_evidence_restores_original or expired_original_add or same_evidence_without_original or claimed_original_add_resumes or stale_claimed_origin_releases'
# 6 passed, 60 deselected in 19.75s
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/infra/test_trade_campaign_ledger.py -k 'add_origin_resumed_partial_or_full or add_origin_requires_sealed_exact_original_selection or add_origin_disposition_seal_restart or add_origin_zero_fill_terminal or add_origin_pre_effect_disposition or add_origin_full_intent_ttl'
# 10 passed, 88 deselected in 25.69s
```

위 실제 assertions: HOLD/새 normal frame에서 원 full payload 복원, 원 TTL exact 만료 시 same-E 발급 0/new-E fresh 대조, 원선출 없는 same-E 증가 0, 유효 CLAIMED는 allocator/새 approval 호출 0·동일 client_order_id로 fill, 옛 target CLAIMED는 원 예약 해제 후 다음 tick 새 attempt, actual partial/full positive fill의 원 rung 소모·중복 event idempotency·top-up 0, zero-fill terminal의 원 권한 보존, 동일 선택 disposition의 prepare 차단과 재봉인/clock 역행 거부.

추가 READY/deferral 선택 검증:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/app/test_manage_campaign_execution.py -k 'ready_original_waits or resume_only_call_cannot or final_risk_deferral_preserves'
# 4 passed, 62 deselected in 15.76s
```

READY는 original reservation expiry exact까지 기다리고 이후 resolver가 **예약만 released로 바꾸며 READY outbox 이력을 유지**합니다. 다음 `:attempt-1`은 같은 original intent/ref로 새 공동 승인 후 실제 fill합니다. 이를 DENIED여야 한다고 요구했던 작성자 테스트 가정은 제품 결함이 아니며 정정된 assertion으로 독립 통과했습니다. `existing_attempt_only`의 지정 coid가 현재 attempt와 다르면 fresh RiskGate 호출 0·경제 변화 0. final 06 평가를 실제로 통과시킨 뒤 거부 결과를 주입한 두 case는 effect 생성 0, disposition 원 written_at 보존, seal 실패 후 실제 복구 clock 가시화, 이후 원 origin 재사용을 확인했습니다.

### U1 추가 REFUTE probe — CLAIMED 재개 직후 원 TTL이 만료되는 실제 경합

**실제 wall clock 03:02:23.901607~03:02:25.350379 KST**, shell exit 0 / 4.00초. fixture 시간은 `2026-07-18T12:06:02+00:00`이며 wall clock과 혼동하지 않습니다. 실제 ENTRY/보호→2초 TTL ADD를 prepare/claim 후 fill 전 중단→1초 후 HOLD에서 원 attempt 재개→`_fill_add` 진입 직전에 마지막 1초 진행→실제 book/fill validation 순서입니다. allocator를 실패 spy로 막아 새 target/승인이 생기지 않음을 확인했습니다. 원 TTL은 재발급하지 않았습니다.

```text
PASS actual expiry after CLAIMED resume before book/fill
expiry=['2026-07-18T12:06:02+00:00']
totals={flattened:0,reduced:0,rearmed:0,partial:0,added:0}
outbox={state:denied, reason:campaign_dispatch_origin_retired}
reservation={state:released}; new_target=False; new_fill=False
```

원 position/fill/cash, 원 source/target publication은 그대로이고 reservation만 해제됩니다. **재개 입구 검사 후 만료가 새 fill에 통과한다는 가설은 이 실제 경합에서 rejected**입니다. `app/manage_execution.py:7535` book receipt 이후 재검증과 effect의 실제 clock 기반 origin 검사를 모두 거친 결과입니다.

재현 전체(운영 DB 접근 없음):

```powershell
@'
import sys,tempfile,logging
from pathlib import Path
from dataclasses import replace
from datetime import timedelta
sys.path.insert(0,'00_auto_trade/src')
import pytest
from tests.auto_trade.app import test_manage_campaign_execution as t
from auto_trade.infra.effect_store import EffectState
logging.disable(logging.CRITICAL)
g=t.campaign.__wrapped__(Path(tempfile.mkdtemp(prefix='u1-expiry-refute-',dir='.tmp')))
h=next(g)
try:
    pending=t._pending(h)
    expiry=t._ADD_NOW+timedelta(seconds=2)
    intent=replace(pending.plan.add_intent,expires_at=expiry)
    pending=replace(pending,plan=replace(pending.plan,add_intent=intent))
    with pytest.MonkeyPatch.context() as mp:
        def crash(*a,**kw):raise RuntimeError('u1 probe after claim')
        mp.setattr(h.pipeline,'_fill_add',crash)
        errors=[]
        h.pipeline._execute_campaign_plans((pending,),t._lease(h.assembled),t._ADD_NOW,errors)
        assert len(errors)==1 and 'u1 probe after claim' in errors[0][1],errors
    trace,=t._add_traces(h)
    assert trace.effect_state==EffectState.CLAIMED.value and trace.cumulative_filled_quantity==0
    before=t._economics(h)
    targets=t._rows(h,'SELECT * FROM exposure_targets_v1 ORDER BY decision_revision')
    t._advance(h)
    h.pipeline=t._pipeline(h.assembled)
    original_fill=h.pipeline._fill_add
    seen=[]
    with pytest.MonkeyPatch.context() as mp:
        def expire_before_book(*a,**kw):
            actual=t._advance(h)
            assert actual==expiry
            seen.append(actual.isoformat())
            return original_fill(*a,**kw)
        mp.setattr(h.pipeline,'_fill_add',expire_before_book)
        mp.setattr(h.pipeline,'_campaign_allocator',lambda *a,**kw:
            (_ for _ in ()).throw(AssertionError('resumed attempt reallocated')))
        totals=t._joint(h,t._pending(h,with_add=False))
    after=t._economics(h)
    effects=h.assembled.effect_store
    row,=t._rows(h,'SELECT state,reason FROM effect_outbox WHERE client_order_id=?',
                (trace.client_order_id,))
    res,=t._rows(h,'SELECT state FROM risk_reservations WHERE reservation_id=?',
                (trace.actual_reservation_id,))
    assert seen and not any(totals.values())
    assert effects.read_projection(trace.client_order_id).cumulative_filled_quantity==0
    assert row['state']=='denied' and res['state']=='released'
    assert {k:v for k,v in before.items() if k!='risk_reservations'}=={
        k:v for k,v in after.items() if k!='risk_reservations'}
    assert t._rows(h,'SELECT * FROM exposure_targets_v1 ORDER BY decision_revision')==targets
    print('PASS',seen,totals,row,res,'no new target/fill')
finally:g.close()
'@ | .venv/Scripts/python.exe -B -
```

### U1 최종 분류와 인수 경계

| 가설 | 판정 | 범위 |
|---|---|---|
| 새 receipt/HOLD가 원 ADD의 TTL·payload를 갱신하거나 원선출 없는 same-E를 허가 | **rejected in tested scope** | actual restoration/expiry/no-origin/new-E 대조 4 cases. |
| 현재 CLAIMED 재개가 새 allocation/approval을 만들거나 원본보다 큰 cap을 사용 | **rejected in tested scope** | valid same-attempt test와 원 cap/identity 검증. TTL 경합 probe는 새 target/fill 0까지 대조. |
| old-target CLAIMED·zero-fill/final-risk refusal이 origin을 삭제하거나 예약을 가상 회수 | **rejected in tested scope** | DENIED+reservation release는 실제 effect transaction 결과이며 다음 tick에만 새 attempt. final-risk deferral은 원 origin을 보존하고 exact selection disposition을 봉인. READY outbox 유지와 구분. |
| positive partial fill 후 원 permission으로 남은 original full Q를 top-up | **rejected in tested scope** | B 실제 .5/1.0 fill, 중복 event, 원 rung 소모, direct 재호출 fill 0·protection assertion 통과. 새 임의 cap이나 경제적 deadband 추가 없음. |
| legacy selection_digest를 읽으며 새 권한으로 backfill | **코드 대조에서 rejected; 전체 legacy 조합 미시험** | schema는 nullable column만 추가(`:129`), 새 commit이 digest를 생산(`:2258`), dispatch original lookup은 없는 digest를 거부(`:2459`). legacy 역사 read와 현재 실행 허가를 구분. |
| 여러 부모에서 원 CLAIMED 재개가 다른 부모의 normal P2/P3 REDUCE를 지연 | **uncertain / actual 다부모 probe 미실행** | app `:1738`은 기존 attempt 처리 후 batch에서 return합니다. 다음 book 재조회 목적은 명시되어 있으나, 이번 actual test는 단일 부모입니다. fresh 선출 ADD가 아니라 기존 attempt임을 구분하며 starvation/priority violation을 확정하지 않습니다. 보호·P0/P1은 run_once 선행 경로를 별도 유지합니다. |
| 실제 owner lease 교체와 재개·accepted-maker late fill·일괄 다부모 실패의 모든 조합 | **uncertain / 이번 선택 범위 밖** | `existing_attempt_only` identity race test는 진짜 ownership lease 탈취 경합과 다릅니다. accepted-maker에 새 권한 검사를 덧씌우거나 체결 사실 검열을 제안하지 않습니다. |

**결론:** 이번 bounded 독립 검수의 **25개 pytest + 실제 TTL 경합 probe 1개가 통과**, 새 accepted S0/S1은 없습니다. F3/F4/F5는 위 재현 범위에서 fixed로 supersede합니다. U1의 전체 조합·작성 중 B 최종 파일 전체·경제적 성과까지 입증한 결과는 아닙니다. 현재 새 failing test는 이 선택 집합에서 없습니다. release 구현의 다음 배정에 이 결과를 인수할 수 있으며, 이번 턴에서 release 소스 작업을 시작하지 않았습니다.

### 이번 관찰 hash

실제 wall clock **02:58:32.832836→03:06:38.217386 KST**. 아래 경로는 `00_auto_trade/src/auto_trade/` 상대입니다. B를 제외한 source hash는 두 시점에 동일했습니다. TTL probe 전후 app hash도 동일했습니다.

| 파일 | SHA256 (03:06:38) |
|---|---|
| manage/models.py | BDC6BDC1919E017BCEDF0E928994FE1CBFBA30C0CDA9456BC0C79FBF6CB1C15F |
| manage/lifecycle.py | 78FE6D434FCC865CD1716D5F404A20DAB5063D4DBAA4AA32614A5D3056F3844F |
| manage/intent.py | CC935039A1DF4AD673505F7BF3E9FF842A1139358424405361865BB74DAD4F4F |
| app/manage_execution.py | 07CEFCCAD3E63ADED9E9BCD9B71BC725B6D870935BF58F7F1B18CF75E2D1DC1B |
| infra/trade_campaign_ledger.py (B 작성 중) | 8A529A620E718A8F79674B58EC945369F3A31C6D5A1761D29579CB20D21A6FDB |
| infra/effect_store.py | 18214AECD26CB18AA7D001AEEC616E42786005DA24CE2E0BB7E0FADBE8AB75B1 |
| execute/models.py | CAB76B89EF7E5B726405561611EC852F5B85A23630FC1B9C8316462743D1DB62 |

B 시작 hash=`4FC37312426FCB174FF5A83E70BDF90278647AD45B9045F5F5985E0A44F6578C`, 03:04 중간=`EB21A0DD3E510633DDBE4B826D35DF339BA0993D6E0DE31D1F632011D646CF36`. test import 순간 B 파일을 따로 고정 복사하지 않았으므로 마지막 hash 전체를 모든 테스트가 읽었다고 주장하지 않습니다.

최종 test hash: app/test_manage_campaign_execution=`BBA8AFDDFF65C2DD06A0C16D6C215600E87877C1FD2C8F381A00B39FB4B525E4`, manage/test_campaign_controller=`231CEDCE7C9EC89A576F9FFAC15250DE8F6CAE318EF9DB7BCF6EB66BE6E2AB29`, infra/test_trade_campaign_ledger=`F155CBC4579220DB6127C5D2172C2DB73BF0114B5513157F75DC2AD7F544C9D5`. No source/test/dependency edits, no heavy replay/LLM/운영 DB 실행. 쓰기는 본 누적 report와 격리 pytest/tmp fixture뿐입니다.
