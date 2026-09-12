---
name: second-brain
description: Use a registered LLM-maintained second brain to synchronize sources, ingest knowledge, answer or save queries, and lint or verify its wiki. Use when the user refers to a second brain, maintained wiki, or registered project knowledge base.
---

# Second Brain

Resolve the requested knowledge-base repository with the bundled
`scripts/resolve_brain.py`. Prefer an explicit brain ID; otherwise resolve from
the current working directory, configured default, or sole registry entry. If
resolution is ambiguous, show the available IDs and ask the user to choose.

Validate that the resolved repository contains `AGENTS.md`, `wiki/index.md`, and
`sources.json`. Read `AGENTS.md` before acting and let it govern schema,
authority, privacy, and Git discipline. Read `CLAUDE.md` too when present;
`AGENTS.md` is canonical if they differ.

Route the operation without duplicating repository policy:

- **Sync:** use the repository's source-sync script. Distinguish local snapshot
  freshness from upstream freshness. Fetch only when acquisition was requested
  and the source declaration permits it.
- **Ingest:** summarize ingestion state, inspect only relevant pending or deleted
  paths, and follow the repository's review, citation, index, and logging rules.
- **Query:** start from `wiki/index.md`, verify material claims against cited raw
  evidence, label inference, and remain read-only unless saving was requested.
- **Lint:** run deterministic state and wiki checks, then perform the semantic
  review required by the repository. Report findings unless repairs were asked.
- **Verify:** combine source freshness, ingestion state, deterministic lint, and
  semantic source verification.

Never mutate an external source system merely because it is registered. Managed
raw snapshots change only through acquisition; local-only sources remain outside
Git; ordinary queries never write to the wiki.
