# Project Second Brain

This is a local-first, Git-versioned wiki maintained by an LLM agent. Open this
repository as an Obsidian vault or work with it directly through Claude Code or
Codex. `AGENTS.md` is the canonical operating policy.

A brain may represent one project or a coherent ecosystem of related
repositories. Registered `source_roots` locate this brain from those workspaces;
they do not make the repositories evidence sources or copy their code here.

This implementation is inspired by Andrej Karpathy's
[LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)
pattern. See the [companion-tool guide](docs/companion-tools.md) for the complete
capture, ingestion, browsing, search, and presentation workflow.

## Daily workflow

```bash
.venv/bin/python scripts/sync_sources.py --check
.venv/bin/python scripts/ingestion_state.py summary
.venv/bin/python scripts/lint_wiki.py
```

Use `sync_sources.py` without `--check` to acquire selected sources. Ingest the
pending paths into concept-oriented wiki pages, reconcile ingestion state, and
commit snapshot and synthesis changes separately when practical.

## Add another source

Add an entry to `sources.json`. Supported kinds are:

- `git`: selected committed paths from another repository;
- `directory`: a deterministic export from another system or converter;
- `url`: one size-limited HTTP(S) response;
- `local`: an existing ignored directory that sync never changes.

Keep machine paths out of Git. Put environment assignments in the ignored
`.second-brain/sources.env`, or set `SECOND_BRAIN_SOURCE_CONFIG` to another env
file. For example:

```json
{
  "id": "application",
  "kind": "git",
  "root_env": "APPLICATION_REPO",
  "ref": "HEAD",
  "remote": "origin",
  "fetch": false,
  "require_clean": true,
  "tracked_paths": ["docs", "standards"],
  "destination": "raw/application",
  "privacy": "committed",
  "default_authority": "informative",
  "default_stability": "evolving",
  "authority_rules": [
    {"prefix": "standards/", "authority": "normative"}
  ],
  "stability_rules": [
    {"prefix": "standards/", "stability": "stable"}
  ]
}
```

For chat, document-service, ticket, PDF, image, or audio sources, use a dedicated
exporter that preserves permitted originals and produces deterministic text
sidecars. Snapshot the exporter output as a `directory` source. Keep credentials
and external write access outside this repository.

For related code repositories, declare only durable documentation, standards,
contracts, schemas, or other material worth preserving. Agents can inspect live
repositories for current implementation details; capture important conclusions
as managed evidence before committing them as wiki claims.

## Validation

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/ingestion_state.py reconcile --check
.venv/bin/python scripts/lint_wiki.py
```
