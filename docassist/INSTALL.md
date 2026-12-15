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
  precondition-hash recipe, refusal handling). Drop it into the host's
  skills directory to register it.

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

Entries are `PATTERN=class`; repeated flags replace (never merge) the
default map `CHANGELOGS=exempt`, `sessions=decision-record`. Classes that
matter: `glossary` (term vocabulary for `terms`), `exempt` (skipped by
governed-document checks). Use `--corpus-root LABEL=PATH` (repeatable) to
resolve cross-corpus references against foreign corpora.

## Command map

| Command | Purpose |
|---|---|
| `outline` / `list` / `open` / `resolve` | read path + structural audit (envelopes on stdout, exit 0/1) |
| `terms` | derived term coverage: glossary vocabulary, backlinks, unmarked occurrences |
| `reindex` | rebuild `<root>/.docassist/index.json` (heals `INDEX_STALE`) |
| `mint` | fresh identifiers, no writes |
| `prepare` / `apply` | the two write-path operations over an element-intent (`--intent <path>` JSON; `apply` also takes `--digest <hex>`) |
| `move` / `split` / `merge` | operator topology operations (cross-corpus move; document split into N files; merge N into one) |

All output is a JSON envelope on stdout: `"ok"` plus payload or
`code`/`message`; exit codes: 0 ok, 1 refused envelope, 2 argparse usage
error.

## Transport (caller-side commits)

`docassist` never runs `git commit` (operator decision D-S4-3=A). Every
successful write ok-envelope carries `changed_paths` — the complete,
corpus-relative commit manifest (document → changelog → cache order). The
CALLER commits exactly those paths as one atomic commit. See the flow,
digest binding, and refusal codes (`INTENT_MISMATCH`, `STALE_PRECONDITION`,
`INCONSISTENT`, `UNCOMMITTED_DRIFT`, ...) in [`README.md`](README.md).

## Relationship to the framework audit tools

`docassist` ships its own structural audit (dangling references,
cross-corpus references, scope classes, term usage) — that is the audit the
host project gets with this package. The Council framework tools under
`.council/tools/` (`check_all.py`, `gen_manifest.py`, ...) audit the
**framework documentation rules** (manifest, Spec+Guide tree, language
policy) and are host-owned implementation files of THIS repository, not a
docassist dependency. A host adopting the framework corpus separately may
vendor `.council/tools/` the same isolated-install way; the two audit layers
do not overlap in scope: `check_all.py` never reads `.docassist/` state and
`docassist` never reads the manifest.

## Upgrade and rollback

The package is pure Python with no stored schema beyond the cache; the
cache is regenerable (`reindex`), so an upgrade is: install the new wheel,
run `reindex` per corpus root, done. Rollback is `pip install` of the older
wheel plus `reindex`. Corpus files are never rewritten by upgrades.
