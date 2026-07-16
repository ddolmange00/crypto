---
type: board
status: active
updated: 2026-07-16
tags: [crypto, auto_trade, code]
---

# 00_auto_trade/ — code tree (greenfield)

> **Design / research / goals:** only under **`01_flow_V3/`**  
> **Here:** numbered layer indexes + production package under `src/auto_trade/`. Not wired to bot until cutover.  
> Live runtime: `trade/` · `bot_app/`

## Pipeline folders

| # | Folder | Code note |
|---|---|---|
| 00 | `00_app/` | lifecycle controller + non-overlapping cadence core |
| 01 | `01_observe/` | immutable facts, provenance/freshness, health, order-book sync core |
| 02 | `02_levels/` | immutable level book, profile/build/query core |
| 03 | `03_strategy/` | detector protocol, exact roster, structured opinions/confluence core |
| 04 | `04_scenario/` | 1:1 blueprint registry, geometry, edge/feasibility/arbiter core |
| 05 | `05_entry/` | trigger registry, leg lifecycle, quantity-free idempotent intent core |
| 06 | `06_risk/` | explicit risk units, hard caps, portfolio heat, approval core |
| 07 | `07_execute/` | approval-bound order and durable one-use approval ledger core |
| 08 | `08_manage/` | exact 21 situations, one-action priority lattice, stop clamp core |
| 09 | `09_learn/` | point-in-time immutable event and append-only correction ledger core |
| 10 | `10_infra/` | typed config/endpoints and coherent health/recovery core |

Order path: **05 → 06 → 07**.

## Production import layout

Numbered folder names are not valid identifiers in ordinary Python import statements. Production code therefore lives at:

`00_auto_trade/src/auto_trade/{app,observe,levels,strategy,scenario,entry,risk,execute,manage,learn,infra}/`

Current implementation is a **contract-complete core, not an operational cutover**. Durable state/outbox, concrete
market adapters, all strategy blueprints, full position-management proposals, validation engine, composition root, and
legacy migration remain tracked in each layer's `plan.md`. No V3 module is wired to `bot.py` or allowed to place a
mainnet order.
