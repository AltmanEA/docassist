# docassist — host installation guide

This guide installs the documentation assistant (`docassist`) into a host
project (a repository outside this one) and sets up the runtime files the
tool owns. The operator call contract — actors, the read → prepare →
approval → apply → commit flow, digest binding — is a separate document:
[`README.md`](README.md). This file is installation only.

Companion docs in the same package tree:

- [`MIGRATION.md`](MIGRATION.md) — converting an existing corpus into a
  governed corpus (phases, polygon validation, atomic cutover, rollback).
- [`skills/docassist-worker/SKILL.md`](skills/docassist-worker/SKILL.md) —
  the Worker agent skill that drives the write path (intent authoring,
  precondition-hash via `intent-template`, refusal handling). Drop it into
  the host's skills directory to register it.

## Prerequisites

- Python **>= 3.10** (CPython; `argparse`, `hashlib`, `json`, `os`, `re`,
  `secrets`, `subprocess`, `tempfile` — standard library only, no runtime
  dependencies).
- `git` on `PATH` — required only for the advisory `UNCOMMITTED_DRIFT`
  check in the write path (`apply`, `move`, `split`, `merge` probe
  `git status --porcelain` for their target files). Read operations never
  invoke git.
- The host repository is git-tracked if you want the drift advisory;
  without git, writes still work (the probe fails silently).

## Install

Build a wheel from a checkout of this repository:

```sh
python3 -m pip wheel --no-deps -w <wheelhouse> <checkout-dir>
```

Install it into the host project's environment:

```sh
python3 -m venv <host>/.venv
<host>/.venv/bin/pip install --no-deps <wheelhouse>/docassist-<version>-py3-none-any.whl
```

Verify:

```sh
<host>/.venv/bin/docassist --version   # → docassist <version>
<host>/.venv/bin/python -m docassist --help
```

Both invocations are equivalent: the `docassist` console script and
`python3 -m docassist` run the same CLI. If the package is used directly
from a checkout (no install), run `python3 -m docassist` from the checkout
root — that is how this repository's own tests invoke it.

## What the tool owns under a corpus root

Every command takes `--root <corpus-root> --corpus <label>` (plus
subcommand-specific flags). Three runtime surfaces live under the corpus
root; the tool creates all of them on demand and nothing else:

| Path | Owner | Host handling |
|---|---|---|
| `<root>/.docassist/index.json` | the on-demand index cache (slice S2) — built by `reindex`, refreshed by `apply`/`move`/`split`/`merge` only if it already exists | **add `<root>/.docassist/` to the host `.gitignore` — never commit the cache** |
| `<root>/CHANGELOGS/<corpus>.md` | the changelog document (default per D-S3-1; override with `--changelog <path>` on `prepare`/`apply`/`move`, `--to-changelog` for the destination side of `move`) | commit it — it is part of every transport commit via `changed_paths` |
| corpus `.md` files | governed documents with the metadata line (`<!-- @id: ... -->`) | commit; write only through `apply`/`move`/`split`/`merge` |

Governed document format: each document and structural element carries an
inline HTML-comment metadata line (`@id`, `@annotation`, `@version`). The
`mint` subcommand produces valid `D-`/`E-` identifiers:

```sh
docassist mint --root docs --corpus main --kind doc --count 1
```

## Scope class map

The audit checks (`outline`/`list`/`open`/`resolve`/`terms`, plus `prepare`)
classify documents by longest-prefix match on the corpus-relative path:

```sh
docassist list --root docs --corpus main --class-map CHANGELOGS=exempt --class-map archive=exempt
```

Entries are `PATTERN=class`; repeated flags MERGE over the profile
`class_map` and the default map `CHANGELOGS=exempt`,
`sessions=decision-record` — three layers (explicit flags > profile >
defaults), a higher layer winning a shared prefix, zero flags behaving
exactly as the layers below supply. A `PATTERN` may name a directory
(classifying its whole subtree) or a single document file
(`docs/spec/index.md=exempt`); a longest match wins and matching is
segment-aligned (a prefix that cuts a path segment never matches).
Classes that
matter: `glossary` (term vocabulary for `terms`), `exempt` (skipped by
governed-document checks). Use `--corpus-root LABEL=PATH` (repeatable) to
resolve cross-corpus references against foreign corpora.

## Profile file

A host project may ship a machine-readable profile so routine calls omit
`--root`/`--corpus`/`--class-map` (the role analogue of `AGENTS.md`, operator
decision §11.2). It is a JSON object at `.docassist/profile.json` with at
most the keys `root` (string), `corpus` (string) and `class_map` (list of
`PATTERN=class` strings):

```json
{ "root": "docs", "corpus": "main", "class_map": ["archive=exempt"] }
```

Discovery: the first `.docassist/profile.json` found walking up from the
current directory; `--profile PATH` (before or after the subcommand) pins one
file with no search. Explicit flags override profile values per field; a
malformed or unreadable profile fails closed with the `PROFILE_INVALID`
envelope (exit 1), never a usage error. The full contract is in
[`README.md`](README.md) (Delivery format).

## Command map

| Command | Purpose |
|---|---|
| `outline` / `list` / `open` / `resolve` | read path + structural audit (envelopes on stdout, exit 0/1); `open` selectors `--id` alone \| `--path REL` \| `--path + --id` \| `--path + --section LABEL` (misuse → `OPEN_SELECTORS_INVALID`, exit 1, never 2); `resolve --with-body` appends the terminal element's body (one call vs resolve→open) |
| `search` | mechanical phrase search `"<phrase>" [--match body\|label\|all]`: `exact_hits`/`suggestive` of `{doc_id, element_id, path, line}` without bodies, `audit: []` always; empty phrase → `SEARCH_PHRASE_INVALID` (exit 1) |
| `list` delivery flags | `--audit` (full `audit[]`; a bare `list` omits the key), `--quiet` (explicit default, no-op), `--codes CODE,…` (filtered full audit, repeatable union), `--audit-summary` (`code:count` of the full audit), `--fields id,path,…` (≤5-field projection, canonical order); misuse → `LIST_FLAGS_INVALID` (exit 1) |
| `terms` | derived term coverage: glossary vocabulary, backlinks, unmarked occurrences (`--summary-only`: counters only, no `terms` array) |
| `reindex` | rebuild `<root>/.docassist/index.json` (heals `INDEX_STALE`) |
| `mint` | fresh identifiers, no writes |
| `intent-template` | read-only intent skeleton `--op {replace_body\|replace_annotation\|insert_after\|delete\|rename_label\|mint} --target ID`: `precondition_hash`, `base_version` and `doc_id` precomputed from source; remaining fields are `<FILL:` placeholders, `annotation_reviewed` always `false`; `--op create_document --target REL.md` mints a fresh `doc_id` and pins the path-absence hash (`PATH_INVALID` on a malformed path, exit 1); missing/bogus flags → argparse exit 2 |
| `prepare` / `apply` | the two write-path operations over an intent — element-intent or single-op `create_document` (`--intent <path>` JSON; `apply` also takes `--digest <hex>`) |
| `move` / `split` / `merge` | operator topology operations (cross-corpus move; document split into N files; merge N into one) |

All output is a JSON envelope on stdout: `"ok"` plus payload or
`code`/`message`; exit codes: 0 ok, 1 refused envelope, 2 argparse usage
error. Default serialization is compact one-line JSON; the global `--pretty`
flag (accepted before or after the subcommand) switches to `indent=2`. Every
refusal envelope carries `error.recovery` — exactly one key, `heal` (run the
named healing command, e.g. `reindex` for `INDEX_STALE`) or `next` (the
corrective step) — and `ID_UNRESOLVED` additionally carries the mechanical
`error.hint: "try 'resolve --id'"`.

## Transport (caller-side commits)

`docassist` never runs `git commit` (operator decision D-S4-3=A). Every
successful write ok-envelope carries `changed_paths` — the complete,
corpus-relative commit manifest (document → changelog → cache order). The
CALLER commits exactly those paths as one atomic commit. See the flow,
digest binding, and refusal codes (`INTENT_MISMATCH`, `STALE_PRECONDITION`,
`INCONSISTENT`, `UNCOMMITTED_DRIFT`, `PATH_INVALID`, `PATH_OCCUPIED`,
`DOC_ID_TAKEN`, ...) in [`README.md`](README.md).

## Relationship to the framework audit tools

`docassist` ships its own structural audit (dangling references,
cross-corpus references, scope classes, term usage) — that is the audit the
host project gets with this package. The Council framework tools under
`.council/tools/` (`check_all.py`, `gen_manifest.py`, ...) audit the
**framework documentation rules** (manifest, Spec+Guide tree, language
policy) and are host-owned implementation files of THIS repository, not a
docassist dependency. A host adopting the framework corpus separately may
vendor `.council/tools/` the same isolated-install way.

The two audit layers do **not** overlap in object, trigger, or source.
`check_all.py` never reads `.docassist/` state or any element metadata
line; `docassist` never reads `docs-manifest.yaml` or any frontmatter
field — its only git use is the advisory `UNCOMMITTED_DRIFT` porcelain
probe in the write path.

| Layer | Tool | Audits | Emits |
|---|---|---|---|
| content/structure | `docassist` audit reads (`outline`/`list`/`open`/`resolve`/`terms`) | governed-corpus content: identifier references, alias integrity, `<dfn>` term usage against the glossary | advisory findings on stdout (`audit` array) |
| form/regime | `.council/tools/check_all.py` | the framework documentation rules: manifest parity, Spec+Guide tree, frontmatter schema, naming, changelog-path, language policy, backlog schema, tool inventory | `rule=<id> severity=<low\|medium\|high> file=<path>` lines, exit 0/1/2 |

`docassist` audit finding codes, by source module:

- `DANGLING_REFERENCE`, `CROSS_CORPUS_REFERENCE` — body-token reference
  scan (`references.py`, decision D-S1c-1);
- `DUPLICATE_ID`, `PARSE_ERROR`, `DEPTH_VIOLATION`, `MISSING_ID`,
  `MISSING_ANNOTATION` — one document's parsed tree (`tree.py`);
- `DUPLICATE_ALIAS` — retired-id claimants (`read.py`, D-S2-4/A);
- `MALFORMED_MARKER`, `TERM_WITHOUT_ENTRY`, `TERM_DEPRECATED` — `<dfn>`
  term-usage scan (`terms.py`, D-T-1).

These are advisory, printed inside the read envelope, and never block (exit
stays 0 unless a read itself is refused). They check *meaning-bearing
structure* — does this ID resolve, does this term have a glossary entry, is
this alias retired cleanly. `check_all.py` checks *document regime* — is
this file in the manifest, does its frontmatter match the schema, is the
language policy respected, is a changelog path present — none of which
requires an `@id` line, and none of which `docassist` inspects.

A host that runs both audits runs them **independently**: `docassist` audits
are part of the Worker's read step and surface at approval time; the
framework audit (if the host also adopts the Council rules corpus) is the
host's own pre-commit advisory. Neither consumes the other's output.

## Upgrade and rollback

The package is pure Python with no stored schema beyond the cache; the
cache is regenerable (`reindex`), so an upgrade is: install the new wheel,
run `reindex` per corpus root, done. Rollback is `pip install` of the older
wheel plus `reindex`. Corpus files are never rewritten by upgrades.
