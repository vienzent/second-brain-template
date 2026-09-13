# Second Brain Template

A reusable starter for an LLM-maintained, Git-versioned knowledge base. It turns
immutable source snapshots into a persistent, interlinked Markdown wiki instead
of reconstructing all synthesis at query time.

The design is inspired by Andrej Karpathy's
[LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)
pattern. This template makes that idea operational with deterministic source
snapshots, an ingestion queue, authority and stability rules, hash-validated
citations, privacy boundaries, and repeatable linting.

The kit creates a separate brain repository for each coherent knowledge domain.
One brain can cover an interconnected ecosystem of independently versioned
applications. A bundled generic skill locates those repositories through one
machine-local registry, so source paths and personal configuration never enter
Git.

## Create a brain

Interactive setup:

```bash
python3 scripts/create_brain.py
```

Repeatable setup:

```bash
python3 scripts/create_brain.py /path/to/example-brain \
  --id example \
  --name "Example" \
  --source-repo /path/to/example-application \
  --source-root /path/to/related-service \
  --non-interactive
```

The command detects committed `docs/` and `standards/` paths by default,
snapshots the source, creates the ingestion queue, runs tests and lint,
initializes a `main` Git repository, commits the result, and registers it only
after validation succeeds. Use repeated `--tracked-path`, `--normative-prefix`,
or `--historical-prefix` options for another layout.

Use repeated `--source-root` options to route agents from related repositories
to the same brain. Routing roots are not automatically copied into `raw/`.
Declare only useful documentation from those repositories as independent Git
sources in the generated brain's `sources.json`; keep live code in its original
repository.

By default setup creates an ignored `.venv` and installs `requirements.txt`.
Use `--skip-venv` only when the current Python already provides PyYAML. Use
`--git-user-name` and `--git-user-email` together to configure identity only in
the new brain. Otherwise the command uses effective system or global Git
identity. Use `--no-commit` when identity is intentionally unavailable.

## Install the registry skill

Preview or install the same `second-brain` skill for Claude Code and Codex:

```bash
python3 scripts/install_skill.py --dry-run
python3 scripts/install_skill.py --agent both
```

The installer refuses to replace an unmanaged skill unless `--force` is given.
It initializes, but never overwrites, this registry:

```text
${SECOND_BRAINS_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/second-brain/brains.json}
```

The skill selects a brain by explicit ID, current brain directory, registered
application source root, configured default, or sole registry entry. It then
reads that brain's `AGENTS.md`; policy stays with the knowledge base rather than
being duplicated in the global skill.

## Companion tools

The [companion-tool and acquisition guide](template/docs/companion-tools.md)
explains how Obsidian, Web Clipper, Graph view, Dataview, Marp, and eventually
QMD fit into the workflow. These tools remain optional: none of them replaces
the source registry, ingestion state, citations, or wiki linting.

## Source model

Generated brains support:

- Git repositories exported from an explicit committed ref;
- deterministic directory exports from chat, document, ticket, OCR,
  transcription, and other acquisition tools;
- size-limited HTTP(S) responses;
- local-only notes that remain ignored by Git.

Every managed snapshot records origin, revision, tree fingerprints, file hashes,
MIME types, and sizes. Sync produces added/changed/deleted ingestion state but
never edits the wiki. Wiki citations use content hashes for validity, so an
unrelated source commit does not stale unchanged knowledge.

## Build the ZIP

The release command requires a clean committed tree and archives only tracked
files:

```bash
scripts/build_release.sh
```

It produces `dist/second-brain-template.zip` and its `.sha256` checksum without
including `.git`, local configuration, virtual environments, caches, personal
sources, or prior release files.

## Validate the kit

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile scripts/*.py skill/second-brain/scripts/*.py template/scripts/*.py
```

The integration suite generates brains and installs skills only inside temporary
directories. It does not publish a remote, alter live agent configuration, or
register a real project.
