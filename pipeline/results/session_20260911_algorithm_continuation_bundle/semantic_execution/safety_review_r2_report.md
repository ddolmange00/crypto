# Execution / safety REFUTE — R2 closure

2026-09-11. **The two accepted R1 S1 findings are closed on the frozen R2 source
identified below. No new accepted S0/S1 finding was found in this bounded re-review.**
The wider engine regression remains lead-owned. This is the same Astra reviewer
family, not a claim of model-independent validation.

## Reproduced closure

| R1 finding / additional boundary | Executed R2 result | Disposition |
| --- | --- | --- |
| S1-1: accept→NEW crash, withdrawal, restart with maker tape0.3 | Replayed the exact original probe. Deterministic NEW recovery records and protects0.3, maker fee0.005994, effect stays CLAIMED, reservation PARTIALLY_CONSUMED, READY intent remains pending, cancel requested at NOW+20. The no-withdrawal control still records/protects0.3. | **accepted finding, fixed/closed** |
| S1-2: corrupted original declaration hash on accepted NEW/PARTIAL | Replayed the exact original three cases. Corrupt NEW records/protects0.3; corrupt PARTIAL advances0.4→0.7 and protects0.7. Both request cancellation at NOW+20 and retain the pending intent; the valid-record control remains equivalent. Corruption is logged explicitly. | **accepted finding, fixed/closed** |
| Expired PARTIAL with valid withdrawal | Real maker partial0.4, then terminal expired tape0.7 with coverage through+125s, execution+130s: records/protects0.7; exactly two maker fills, total fee0.013986; no taker fill; residual reservation CONSUMED, intent consumed; repeat changes no economics. | **rejected residual-stranding/fallback concern** |
| Expired PARTIAL with corrupt withdrawal | Same terminal tape and economic assertions, while the original hash remains corrupt. Typed invalid declaration prevents taker fallback and permits maker accounting/protection plus residual settlement. Original candidate/intent bytes preserved. | **rejected residual-stranding/fallback concern** |
| Stale decision / unsealed withdrawal | Both original clock probes pass. Decision+10s requests cancellation at actual knowledge+20s, retains reservation until coverage, then credits/protects pre-cancel maker0.3 and settles with the first cutoff unchanged. | **rejected backdating/premature-release concern** |
| Corrupt record injected immediately before fresh prepare/claim/accept/fill | All four real store seams raise `EntryDeclarationInvalid`; zero maker acceptance and zero economic fill. The prepare case leaves approvals/outbox/reservations/projections all empty. Later seams preserve existing durable state without inventing exposure. | **rejected broad fail-open concern** |
| Direct generic abandon of PREPARED+durable passive acceptance | `resume_entry_or_abandon` raises `ApprovalConflict` requiring reconciliation; effect CLAIMED, reservation RESERVED, economics unchanged and intent READY. | **rejected alternate-abandon bypass** |

The independent probe driver uses the original R1 functions by import, without running
their old evidence-writing mains. It also adds two terminal cases, four corrupt fresh
exposure seams, and a direct store-abandon case: **14 distinct scenarios verified**.
The first driver run reports13 successful cases and one review-fixture exception:
`read_projection` raises `KeyError` before any successful prepare, while that probe
incorrectly expected None. The single corrected prepare recheck passes and explicitly
asserts the six affected table counts are zero. This was a probe error, not a production
finding; the original run/traceback remains preserved. It is not described as an
uninterrupted14-case suite pass.

Evidence:

- [Probe driver](safety_review_r2_probe.py), [14-case output including original fixture failure](safety_review_r2_probe.json), [full log](safety_review_r2_probe.log).
- [Corrected prepare recheck](safety_review_r2_prepare_recheck.py), [successful result](safety_review_r2_prepare_recheck.json).
- [Source before](safety_review_r2_source_before.json), [source after](safety_review_r2_source_after.json), [executed source ZIP](safety_review_r2_source.zip).

All663 tracked source/test/consumer files remained identical over the probe and the
single-case recheck. Frozen passive test file SHA256 matches the lead/Gibbs value:
`06898e11b0026544f2571245b89aa663b7aae4f4c09ee10c60c70ab94e7bda95`.
All instantiated stores use the OS TEMP roots recorded in outputs. This R2 review did
not inspect operational DB contents or sample operational files, start/stop runtimes,
install dependencies, access network, edit source/tests, or spawn subagents.

## Fresh-exposure, kill and fencing regressions

The independent selected pytest run executed15 functions / **23 cases passed**, with
zero failures, errors or skips. XML7.087s, wrapper8.125s. All663 files stayed unchanged.
The assertions cover:

- Valid declaration writes before prepare/claim/taker-fill, and between claim and
  passive accept; same-client taker fallback after a late declaration write.
- Kill after accepted NEW and PARTIAL, preservation of protected filled quantity,
  and valid pre-cancel tape attribution after kill epoch advancement.
- Taker claim→fill kill, trip→clear epoch invalidation, and restart after kill.
- Concurrent exactly-once claim and rejection of replaced fencing token, wrong
  ownership aggregate, durable authority-axis mismatch, and untrusted context fields.
- Durable execution/protection recovery and replay without duplicate effects.

Evidence: [verification](safety_review_r2_boundaries/verification.json),
[exact commands](safety_review_r2_boundaries/started.json),
[JUnit](safety_review_r2_boundaries/junit.xml), [log](safety_review_r2_boundaries/pytest.log).
Its source archive SHA256 is
`3d57551de8a8e5521b7c79e6f8c618011829ccf167579edb62578c8b1fee99e1`.
Counts overlap lead and Gibbs runs; do not add them to64,508 or the full-engine total.

Gibbs's [QA2 report](passive_r2_report.md) was read and its scope was distinguished:
four regressions cover the accepted-before-NEW app dispatch, direct store guard, and
corrupt NEW/PARTIAL working orders. The expired terminal partial probes above are
additional independent checks. Pasteur's six typed-error checks and the lead's local
DeepSeek disposition were not rerun or presented as this reviewer's own execution.

## Why the implementation closes the findings

`app/entry_execution.py:773` dispatches durable passive acceptance before generic
permission refusal, only for a CLAIMED effect and the appropriate projection states.
PREPARED uses the existing deterministic resume path; accepted NEW/PARTIAL/FILLED use
the existing drive. This preserves the separation between unaccepted new exposure
and already accepted obligations without creating another order path.

`_drive_passive_entry` records tape and protects partial quantity before its strict
declaration read (`:2239`). Only `EntryDeclarationInvalid` is converted into the
explicit `entry_declaration_invalid` reason (`:2243`), with a diagnostic. That reason
feeds both working cancellation and terminal settlement, so expiration cannot lead
to an unguarded fallback or a protection/settlement dead end. It joins the refreshed
knowledge-clock cancellation branch (`:2387`).

`infra/effect_store.py:5053` checks durable passive acceptance inside the generic
abandon transaction, even when its projection is still PREPARED and zero-fill. The
existing lease fence remains before this check. It rejects rather than releases an
accepted obligation. This defense is independently exercised above.

`infra/scenario_store.py:1014` defines a typed ValueError subclass. The strict helper
wraps declaration record validation failures (`:1049`) and its recognized schema
error, while unrelated database operational errors are re-raised and decision-clock
validation remains outside the conversion. The application catches that specific
class only after accepted fact/protection handling. No helper returns permission
on corrupt-record validation.

The exact R1→R2 source delta is limited to `_process_intent`, `_drive_passive_entry`,
`_cancel_working_passive`, `resume_entry_or_abandon`, and the declaration helper/type.
All13 risk module files, manage_execution.py, watch.py, entry/lifecycle.py,
execute/models.py and entry/idempotency.py remain byte-identical to the reviewed R1
snapshot. No ADD, sizing/risk, management policy, kill epoch or order/fill fence code
was relaxed. [Normalized delta](safety_review_r2_delta.patch),
[function impact and boundary hashes](safety_review_r2_impact.json).

Frozen hashes:

- `app/entry_execution.py`: `e838e82103002e8a5fca6af2a936f9812a312b64a4f67577eef8d0950deacd36`
- `infra/effect_store.py`: `5b5764ea4ed6ca61b74f452c267b3b80230c7ec6dded2baaa1993cd9c254f42e`
- `infra/scenario_store.py`: `ed504543338f232557b6731eb05991581ea6c0df6f30313bcb39cdde4c3c106a`
- Probe source ZIP: `021aac758ac04959ca39b725d2110d803de2aa86e40374d8d6642fcaf1a178ab`.

The historical R1 findings and evidence are retained. Before appending closure, the
original report bytes were preserved as `safety_review_r2_original_report.md`; the
R1 artifact index is a historical seal and is not overwritten. Final R2 file hashes
are in `safety_review_r2_artifact_index.json`. This closure applies to the demonstrated
two failure paths and the stated regression scope, not a claim of complete engine
correctness or historical trading performance.
