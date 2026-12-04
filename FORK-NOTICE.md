# Fork notice - Oikodome (internal codename Plasso)

This repository is a fork of **Scenario for Blender**
(https://github.com/scenario-labs/blender-plugin), forked at commit
`d2a03dedd2e541c123487b24a91d01621f262f8f`.

- Upstream copyright: Scenario Inc. First-party upstream code is
  licensed GPL-3.0-or-later (see `LICENSE`); this fork keeps that
  license and all upstream license notices verbatim.
- "Scenario" and the Scenario logo are trademarks of Scenario Inc.
  The GPL grants no trademark rights. This fork's public name is
  **Oikodome** (Greek οἰκοδομή, "building, edification"), chosen
  2026-10-22 after a clearance screening; the extension id, Python
  package and MCP server name were renamed from `scenario` to
  `oikodome` before any public release or user install. **Plasso**
  (Greek πλάσσω, "I mold, I form") remains an internal codename only.
- Purpose of the fork: make the text-only, LLM-backed features
  (Blockout and Prompt Spark) run on the user's own local
  OpenAI-compatible model server or their own API key, with no
  Scenario account required. Plan: `../PHASE-0-PLAN.md` in the
  project folder (decisions D1-D5 resolved 2026-10-22).
- Branch layout: `main` stays exactly at the pinned upstream
  commit. All fork work happens on `oikodome/*` branches (renamed from `plasso/*`).
- This fork is not affiliated with or endorsed by Scenario Inc.
  or the Blender Foundation.
