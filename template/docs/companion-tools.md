# Companion Tools and Acquisition Workflow

This second brain implements the persistent-wiki pattern described in Andrej
Karpathy's [LLM Wiki][llm-wiki]. The durable architecture has three layers:
immutable raw evidence, an agent-maintained wiki, and the operating rules in
`AGENTS.md`. Every tool below is optional and must preserve those boundaries.

```mermaid
flowchart LR
    A[Capture or export] --> B{Private or durable?}
    B -->|Private| C[raw/local]
    B -->|Durable| D[Declared external source]
    D --> E[Sync immutable snapshot]
    E --> F[Review ingestion queue]
    C --> G[Temporary local query]
    F --> H[Synthesize linked wiki]
    H --> I[Reconcile and lint]
    I --> J[Commit and review]
    J --> K[Browse, query, or present]
```

## Obsidian

Open the brain repository root as an Obsidian vault. The `.obsidian/` directory
is intentionally ignored so themes, hotkeys, and community-plugin settings stay
personal. An embedded terminal plugin can be convenient, but the workflow works
equally well from any terminal or supported coding agent.

Use Obsidian's built-in [Graph view][graph] to browse relationships and identify
isolated or weakly connected pages. The graph is a visualization, not a
validator: use `scripts/lint_wiki.py` for deterministic link and citation checks.

## Web articles with Obsidian Web Clipper

Install the official [Obsidian Web Clipper][clipper], select the intended vault,
and configure its destination based on the material's privacy and lifetime.
Preserve at least the page title, source URL, author when known, publication date
when known, and capture date in the clipped Markdown.

### Private or exploratory capture

Set the Clipper folder to `raw/local/inbox`. This path is ignored by Git and is
not part of the managed ingestion queue. It is suitable for temporary local
questions. Do not commit a wiki page that depends on this material: another
clone cannot validate the local citation.

If the result should become durable, remove secrets and unnecessary personal
data, move it into a managed external capture source, synchronize it, and cite
the resulting snapshot.

### Durable or shared capture

Use a separate capture directory or Git repository as the Clipper vault. Add it
to `sources.json` as a `directory` or `git` source rather than letting the
Clipper write into a managed `raw/` destination. A directory source can use this
shape:

```json
{
  "id": "web-clips",
  "kind": "directory",
  "root_env": "WEB_CLIPS_DIR",
  "tracked_paths": ["."],
  "destination": "raw/web-clips",
  "privacy": "committed",
  "default_authority": "informative",
  "default_stability": "evolving",
  "exclude": [".obsidian/**", "**/.DS_Store"]
}
```

Put the machine-specific path in the ignored `.second-brain/sources.env`:

```bash
WEB_CLIPS_DIR=/absolute/path/to/web-clips
```

Then acquire and inspect the new work:

```bash
.venv/bin/python scripts/sync_sources.py web-clips
.venv/bin/python scripts/ingestion_state.py summary
.venv/bin/python scripts/ingestion_state.py list --source web-clips --status pending
```

Ask the agent to ingest the selected pending paths. Review its proposed wiki
changes, reconcile ingestion state, lint, and commit. Clipping is acquisition;
it never writes directly to `wiki/`.

### Images, PDFs, audio, and transcripts

Web Clipper normally leaves images as remote links. For evidence that must work
offline, use Obsidian's **Download attachments for current file** command and
store the assets alongside the external capture source. See the official
[capture instructions][clip-images]. Avoid downloading decorative images that
add size without evidence value.

Preserve permitted originals and generate deterministic text sidecars for PDFs,
OCR, audio, video, and document-service exports. Snapshot both through a
`directory` source. The agent should read the text first and inspect relevant
images or media separately before synthesizing claims.

## Web gap filling

A lint or query may reveal missing evidence. Web search can identify a source,
but a search result or transient browser response is not durable evidence. Add
the selected page as a declared `url` source, or capture it into the external
inbox above, then sync and ingest it before saving the claim to the wiki.

## QMD search

[QMD][qmd] is deliberately deferred. `wiki/index.md` remains the default
navigation mechanism until the wiki reaches hundreds of pages, agents begin
missing relevant pages, or reading the index becomes expensive.

When that threshold is reached, keep QMD optional and local:

- index `wiki/` as the default collection;
- index `raw/` as a separate collection used only for explicit evidence search;
- keep QMD configuration, SQLite indexes, and downloaded models outside Git;
- use QMD results only to select files, then read and verify those files;
- run QMD indexing after the existing sync or ingest operation;
- do not use QMD update hooks to pull or modify registered sources.

Start with the CLI so the same workflow works across agents. Use fast keyword
search for exact terms and enable embeddings or hybrid reranking only when
semantic retrieval is worth the additional model download and compute cost.
MCP integration can be added later without changing the knowledge model.

## Dataview dashboards

[Dataview][dataview] can render read-only views from the existing wiki
frontmatter. For example, this lists the oldest-reviewed durable pages:

````markdown
```dataview
TABLE type, authority, reviewed
FROM "wiki"
WHERE file.name != "index" AND file.name != "log"
SORT reviewed ASC
```
````

Prefer Dataview Query Language for dashboards. DataviewJS can access the local
filesystem, so do not run copied JavaScript queries unless they have been
reviewed. A dashboard displays wiki metadata; it does not replace
`wiki/index.md` or linting.

## Marp presentations

[Marp][marp] can turn a cited analysis into HTML, PDF, PPTX, or images. First
save any reusable reasoning as a normal, cited wiki page. Generate transient
deck source and rendered files below the ignored `.second-brain/exports/`
directory, for example:

```bash
npx @marp-team/marp-cli .second-brain/exports/briefing.md --pdf
```

Treat the deck as a derived view. Do not cite it as evidence or let Marp-specific
frontmatter replace the wiki page schema.

## Incremental context and the "hot cache"

The video transcript describes a "hot cache," but the linked LLM Wiki does not
define one. This implementation instead uses `wiki/index.md` for navigation and
content hashes in `state/ingestion.json` to identify only added, changed, or
deleted managed files. That state is reproducible and inspectable; an opaque
cache is not part of the knowledge model.

## Multi-repository ecosystems

Related applications may keep separate Git histories while sharing one brain.
No monorepo conversion, submodule, or wholesale code snapshot is required. Add
each application path to the brain registry's `source_roots` so the skill finds
the same brain when an agent works anywhere in the ecosystem:

```json
{
  "id": "example-ecosystem",
  "path": "/absolute/path/to/example-brain",
  "source_roots": [
    "/absolute/path/to/application-a",
    "/absolute/path/to/application-b",
    "/absolute/path/to/application-c"
  ]
}
```

For a new brain, run the template kit's generator and pass additional routing
paths while creating it:

```bash
python3 scripts/create_brain.py /path/to/example-brain \
  --id example-ecosystem \
  --source-repo /path/to/application-a \
  --source-root /path/to/application-b \
  --source-root /path/to/application-c \
  --non-interactive
```

The primary source contributes its selected `docs/` or `standards/` snapshot.
Additional roots provide discovery only. If another repository has durable
documentation worth ingesting, add a separate Git entry to `sources.json` with
its own ID, `root_env`, tracked paths, and `raw/` destination. Repositories with
no such material still benefit from routing without adding duplicate code.

Use the live repositories for current implementation truth. When a code
investigation produces a conclusion that should survive future code changes,
capture a verified note or selectively snapshot a stable contract, schema,
configuration, or documentation path before citing it in the wiki.

## Git collaboration

For a shared private repository, contributors pull with fast-forward-only
semantics, synchronize their configured sources, and use review branches or pull
requests for automated ingestion. Keep machine paths, credentials, local-only
evidence, editor settings, search indexes, and generated exports out of Git.
One writer should modify the wiki at a time, and every durable claim must remain
verifiable from a committed managed snapshot.

[llm-wiki]: https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f
[clipper]: https://obsidian.md/help/web-clipper
[clip-images]: https://obsidian.md/help/web-clipper/capture
[graph]: https://obsidian.md/help/plugins/graph
[qmd]: https://github.com/tobi/qmd
[dataview]: https://blacksmithgu.github.io/obsidian-dataview/
[marp]: https://marp.app/
