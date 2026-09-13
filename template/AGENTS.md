# LLM-Maintained Second Brain

This repository is a persistent, Git-versioned knowledge base. Humans choose
sources and questions. Agents maintain the synthesized wiki.

## Data model

- `raw/` contains immutable source snapshots. Only source synchronization or a
  dedicated acquisition workflow may change managed raw paths.
- `wiki/` contains agent-maintained Markdown organized around durable concepts,
  decisions, projects, runbooks, and lessons.
- `wiki/index.md` is the knowledge map. Read it before querying or editing.
- `wiki/log.md` is the append-only operation history, not an index.
- `sources.json` declares source acquisition, authority, stability, and privacy.
- `state/ingestion.json` records current and ingested hashes plus affected pages.

The machine-local brain registry's `source_roots` are discovery paths, not
evidence declarations. They may route many independent repositories to this
brain without copying their source code. Only entries in `sources.json` may own
managed raw snapshots.

Raw material is evidence, not undifferentiated truth. Apply the configured
authority and stability rules. Normative sources outrank informative sources;
anecdotal sources may add context but cannot create or weaken rules. When equal-
authority sources conflict, preserve the disagreement explicitly. Within one
authority class, raw text takes precedence over wiki paraphrase.

## Sensitive and local sources

Sources with `privacy: local-only` must remain outside Git. Never read or ingest
credential-, password-, secret-, token-, or private-key-like files. Ignore
editor state, operating-system metadata, empty untitled notes, and source-specific
exclusions. Do not copy secrets or unnecessarily identifying data into the wiki.

Acquisition tools may write only to an ignored local source or an external
source root. They must never write synthesized content directly into `wiki/`.
A durable wiki claim discovered through web search or a clipper must first be
captured as a declared managed source. Local-only evidence may support a
temporary answer, but it must be promoted to a sanitized managed source before
the derived wiki page is committed or shared.

## Operations

### Sync

Run `python3 scripts/sync_sources.py` before ingesting managed sources. Git
sources export committed refs, directory sources snapshot normalized exports,
and URL sources preserve fetched responses. `--check` validates the configured
local source without writing. `--upstream-check` separately checks configured
Git remotes. `--fetch` is allowed only during requested acquisition and only for
sources declaring `fetch: true`.

Sync must stage and validate a complete snapshot, atomically replace only the
declared destination, and update ingestion state. It never edits the wiki.
"Local snapshot current" is not "upstream current" unless both checks pass.

### Ingest

1. Run `python3 scripts/ingestion_state.py summary`, then select exact paths with
   `list --source`, `--status`, and `--prefix`. Include deleted entries when
   resolving removals.
2. Read each selected source completely. Verify its manifest and hash, determine
   authority and stability, and separate source facts from inference.
3. Read the index and existing related pages. Present the proposed page changes
   before writing unless unattended batch ingestion was explicitly requested.
4. Update existing concept-oriented pages before creating overlapping pages.
   Do not create a summary page per source by default.
5. Keep claims close to raw links and page citations. Preserve contradictions,
   supersession, historical context, and uncertainty rather than blending them.
6. Update related links and `wiki/index.md`, then run
   `python3 scripts/ingestion_state.py reconcile`. Mark intentionally unused
   files `ignored`, failures `failed`, and reviewed deletions `resolved`.
7. Append one parseable entry to `wiki/log.md` naming source paths, hashes, and
   wiki pages changed.

### Query

Read `wiki/index.md`, relevant wiki pages, and their cited raw sources. Answer
with supporting links. Label inference and unstable evidence. Queries are
read-only unless the user explicitly asks to save a reusable answer.

Search indexes, graph views, and metadata queries are discovery aids. Treat
their results as candidate paths, read the selected files, and verify material
claims against current raw evidence. A generated presentation or dashboard is a
derived view, not a new source of truth.

### Lint and verify

Run `python3 scripts/ingestion_state.py reconcile --check` and
`python3 scripts/lint_wiki.py`, then perform semantic review for contradictions,
unsupported claims, stale synthesis, overlaps, orphan concepts, missing links,
knowledge gaps, authority violations, and accidental sensitive content. Report
findings by default; repair only when requested.

## Wiki page schema

Every durable page starts with:

```yaml
---
title: Human-readable title
type: concept | decision | project | runbook | lesson
authority: normative | informative | mixed
sources:
  - id: source-id
    path: docs/example.md
    revision: optional-source-revision
    sha256: current-content-hash
reviewed: YYYY-MM-DD
---
```

Use repository-relative Markdown links for raw sources and Obsidian `[[links]]`
for wiki pages. The content hash or directory tree fingerprint is the validity
key; `revision` records provenance and need not equal the latest source revision.
Local citations require a current `sha256` and no revision.

A normative page may cite only sources configured as normative. An informative
page carries no rules. A mixed page must cite both authority classes and separate
`## Normative baseline` from `## Informative evidence`. Directory citations use
`tree:` instead of `sha256:`. Add every durable page to `wiki/index.md`.

## Git discipline

Use one writer at a time. Start writes with a clean tree and `git pull --ff-only`
when a remote exists. Never discard human changes or force-push. Before commit,
run source freshness, ingestion-state, wiki lint, tests, and `git diff`. Keep raw
snapshot commits separate from wiki synthesis when practical. Automated ingest
must use a review branch or pull request rather than a protected branch.
