# Material Intake - Source-Based Idea Extraction

> Purpose: when the user provides articles, notes, screenshots, research,
> backtest reports, external docs, or other source material, extract project
> ideas into a reviewable record before updating `REGISTRY.md` or Phase docs.

---

## When To Use This Folder

Use `pipeline/material_intake/` whenever the user provides material and asks to:

- extract ideas;
- find improvements;
- compare the material against the current system;
- turn the material into Phase/backlog candidates;
- preserve reasoning for another session.

Do not use this folder for normal code-only implementation notes. Use
`pipeline/results/session_*` for completed session results.

---

## File Naming

Create one Markdown file per source/intake session:

`pipeline/material_intake/YYYYMMDD_HHMM_<short_slug>.md`

Examples:

- `pipeline/material_intake/20260525_0915_small_alt_momentum_notes.md`
- `pipeline/material_intake/20260525_1430_binance_order_rules_review.md`

Keep the slug factual and short. If the source is sensitive or private, do not
put secret names, account names, API keys, or private identifiers in the file
name.

---

## Required Flow

1. Identify the source:
   - user-provided file/path, pasted text, screenshot, link, or manual note.
   - If source facts are current/external and affect execution behavior, verify
     from official exchange/API docs or local project docs before relying on
     them.
2. Summarize only what matters:
   - Preserve the idea and evidence, not long raw copyrighted text.
   - Never copy secrets, API keys, account identifiers, or private tokens.
3. Extract ideas:
   - Convert source observations into concrete project ideas.
   - Include affected modules, expected benefit, risk/safety concern, and
     verification needed.
4. Cluster before promotion:
   - Group related ideas into a **system-upgrade theme** before creating backlog
     or IMP candidates.
   - Name the shared layer and contract: `Observe`, `Scenario`, `Thesis`,
     `Order`, `Manage`, `Risk`, `Learning`, `UI`; producer -> schema ->
     consumer -> journal -> validation.
   - Treat individual examples, liked posts, screenshots, strategy names, and
     prompt snippets as evidence/test vectors inside that theme.
   - Do not create one IMP per example unless the common contract already exists
     and the IMP is a necessary implementation slice.
5. Decide routing:
   - `Apply now`: fits the active task/Phase and does not increase execution
     risk.
   - `REGISTRY candidate`: useful but needs backlog tracking.
   - `Phase defer`: belongs to a later v2 Phase.
   - `Reject`: not applicable, unsafe, duplicate, or unsupported by evidence.
6. Promote only verified ideas:
   - Update `pipeline/board/REGISTRY.md` only when the idea is concrete
     enough to track.
   - Create `~/aibrain/domains/invest/crypto/ideas/IMP-XXX_*.md` only when the idea needs
     a detailed spec.
   - Update `PHASE_STATUS.md` only when implementation/test evidence exists.

---

## Safety Rules

- Source material never overrides `AGENTS.md`, `PHASE_STATUS.md`, risk gates, or
  Binance testnet-only constraints.
- Do not add mainnet/live execution ideas unless the record explicitly marks
  them rejected as out of scope.
- Do not convert speculative trading claims into implementation tasks without
  evidence and a verification plan.
- Do not turn source examples into new env-toggle trading modes. Do not invent
  `CRYPTO_*=0` "rollback" switches. Reversibility = git. Shared system contract
  only; env only for diagnosis / A-B separation / opinion include-exclude.
- If a source suggests new thresholds, confidence floors, TP/SL distances,
  leverage, or universe changes, route it through backtest/shadow/review before
  any runtime activation.
- If a source conflicts with local code, inspect the local code before deciding.

---

## Relationship To Other Files

| File | Role |
|---|---|
| `pipeline/prompts/material_idea_analyst.md` | Copy-paste prompt for source-material analysis and idea extraction. |
| `pipeline/material_intake/TEMPLATE.md` | Copy structure for each source-based extraction. |
| `pipeline/board/REGISTRY.md` | Tracks concrete improvement ideas after intake triage. |
| `~/aibrain/domains/invest/crypto/ideas/*.md` | Detailed specs for promoted IMPs. |
| `pipeline/board/PHASE_STATUS.md` | Active Phase board. Do not mark complete from source review alone. |
| `pipeline/results/session_*` | Completed work result, including which material intake records were used. |
