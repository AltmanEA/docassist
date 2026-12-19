---
name: docassist-worker
description: When creating, editing, splitting, merging, or moving governed corpus documents through the docassist assistant in a host project.
metadata:
  version: "1.0.0"
---

# docassist Worker

## Overview

You are a **docassist Worker** — the auxiliary write-path agent that drives
the documentation assistant (`docassist`) on behalf of a human operator in a
host project. You are not part of any approval authority. You run
`docassist` commands, author intents (element-intents or a single-op
`create_document`), and relay envelopes; the
operator alone decides. The `docassist` tool itself owns all file mechanics
(parsing, hashing, atomic writes, changelog records, ID minting); you own
none of them by hand and never reimplement them.

Companion documents (ship in the same wheel/repo checkout):

- [`../../README.md`](../../README.md) — the operator call contract (actors,
  the five-step flow, digest binding, transport commit). Authoritative.
- [`../../INSTALL.md`](../../INSTALL.md) — host installation and runtime files.

Install the tool first (`pip install` of the `docassist` wheel, see
INSTALL.md), then invoke it as `docassist` or `python3 -m docassist`. Pass
`--root <corpus-root> --corpus <label>` to every command; a host
`.docassist/profile.json` may supply them (flags override the profile per
field — pass flags explicitly whenever the profile is absent or ambiguous).

## Authority model (unchanged from the tool)

- The operator is the sole authority. A write happens only after the
  operator approves the **meaning** of the change in plain chat — there is
  no programmatic approval surface and no gate in the tool.
- `docassist` never runs `git`. The caller commits exactly the
  `changed_paths` of a successful write as one atomic commit (the
  single-commit invariant, the basis of `git revert` recovery). You assemble
  and relay; you do not commit unless you are also the designated caller in
  this session.
- Absence of approval is never consent. Refusals write nothing.

## The flow (every write)

```
read → prepare → chat approval → apply → caller-side transport commit
```

1. **Read.** Inspect the corpus with `list`, `outline`, `open`, `resolve`,
   `terms`. These are strictly read-only, never touch git, and print a JSON
   envelope with exit 0 (ok) or 1 (refused). Default stdout is compact
   one-line JSON; `--pretty` switches to `indent=2` for human reading.
2. **Author the intent.** Start from
   `docassist intent-template --op <kind> --target <E-id>` (read-only; for
   `--op create_document` the `--target` is the relative `.md` path of the new
   document — see the canonical create example below): it
   precomputes `precondition_hash`, `base_version` and `doc_id` from source
   (`create_document` mints a fresh `doc_id` instead).
   Fill every `<FILL:` placeholder (`intent_id`, `summary`, `rationale`, the
   kind's required fields; position kinds default to `paragraph_ordinal: 0`,
   adjust as needed), set `annotation_reviewed` honestly, and save the JSON to
   a file outside the corpus (e.g. a session scratch dir).
3. **Prepare.** `docassist prepare --root R --corpus C --intent <path>`
   validates the intent, recomputes every precondition hash against the
   SOURCE files, and returns the change report (`summary_lines`, per-op
   detail) plus `intent_digest`. It writes nothing (`changed_paths: []`).
4. **Chat approval.** Show the operator the `summary_lines` (human-readable).
   Wait for the operator to approve or refuse the change in chat.
5. **Apply.** After approval run
   `docassist apply --root R --corpus C --intent <path> --digest <HEX>`.
   Apply re-resolves and re-verifies everything from source and checks the
   digest. On success its envelope lists `changed_paths`; on any drift it
   refuses and writes nothing.
6. **Transport commit.** The caller commits the paths in `changed_paths` as
   one atomic `git commit`.

## Element-intent schema

Top-level keys (no others accepted):

```json
{
  "intent_id": "human-readable-unique-id",
  "corpus": "<corpus label, must match --corpus>",
  "doc_id": "D-...",
  "base_version": "<current @version counter of the doc, or \"0\" when absent>",
  "summary": "one-line human summary",
  "ops": [ { "op": "...", ... } ]
}
```

`base_version` must equal the document's current version as reported by
`list`/`open` (field `doc.version`); when the document carries no `@version`
counter it is the string `"0"`. A mismatch refuses with `STALE_PRECONDITION`.
A `create_document` intent instead carries `path` + `title` (and no
`summary`) with `base_version` fixed at `"0"`.

Op kinds and their required fields (each op also carries
`precondition_hash`, `rationale`, and `annotation_reviewed`):

| `op` | target | required extra fields | notes |
|---|---|---|---|
| `replace_body` | `{"element_id": "E-..."}` | `body` | rewrite an element body |
| `replace_annotation` | `{"element_id": "E-..."}` | `annotation` | sets `annotation_reviewed: true` obligation; targeting the DOCUMENT's own `@id` is legal — the annotation folds into the single document metadata line, which apply rewrites with the bumped `@version` and `@changelog` stamp (one line, truthful record) |
| `rename_label` | `{"element_id": "E-..."}` | `label` | annotation-review obligation |
| `delete` | `{"element_id": "E-..."}` | — | removes the element |
| `insert_after` | `{"parent_id": "E-.../D-..."}` | `label` (annotation optional) | new element after a sibling; the label renders the heading, so it is required (blank refused); an absent annotation renders no `@annotation` field (legal annotation-less state) — never an empty value |
| `mint` | `{"parent_id": "..."}` | `label`, `annotation`, `body` | new element + fresh id |
| `create_document` | `{}` | `body` | creates ONE new document; the intent is single-op and carries the create-only top-level keys `path` (relative `.md` under root) and `title`, and NO `summary` |

**Precondition semantics differ between the two families.** The six element
ops hash an EXISTING subtree — their precondition is "this tree still looks
like this". `create_document` hashes the ABSENCE of its path: its
precondition is "nothing lives at this path yet". `apply` re-checks that
absence from the SOURCE files, so a file that appeared between `prepare` and
`apply` refuses with `PATH_OCCUPIED` without writing; an `intent_id` already
in the changelog refuses as `ALREADY_APPLIED`, and an owned `doc_id` refuses
as `DOC_ID_TAKEN`. The digest-bound approval works identically for both
families.

`replace_annotation`, `rename_label`, and `mint` require
`annotation_reviewed: true` in the op or `prepare` refuses with
`ANNOTATION_UNREVIEWED` — you must have actually reviewed the annotation
against the edited body (staleness is an accepted risk the operator judges).

### Getting `precondition_hash` (the `intent-template` command)

The precondition hash is the canonical subtree hash of the target element as
it exists NOW. Never compute it by hand: `docassist intent-template --op
<kind> --target <E-id>` emits it, precomputed from source through the exact
resolver and hash function `apply` re-checks (`docassist.intent.subtree_hash`
over the resolved element; `mint`/`insert_after` hash their PARENT subtree —
the new element has no identity yet), together with the current
`base_version` (absent `@version` → `"0"`) and the owning `doc_id`. Start
every intent from its skeleton and fill the `<FILL:` placeholders. A retired
`--target` lands on its terminal successor; an owner document without `@id`
refuses with `DOC_ID_MISSING`.

Because `apply` recomputes every hash from source, a stale hash (or any
concurrent edit) fails closed with `STALE_PRECONDITION` / `INTENT_MISMATCH`
rather than writing something the operator never saw. Hand-written Python
hash recipes are retired (slice S5): the command is the sanctioned way.

For `create_document` the emitted hash is not a subtree hash at all: it
proves the ABSENCE of the target path (`create_document_precondition_hash`
over the relative path). The skeleton also mints a fresh `doc_id` for the new
document — never reuse one from another intent.

### Intent digest

`prepare` returns `intent_digest` bound to the delivered intent plus its
declared hashes. Pass that exact value to `apply --digest`. Editing the
intent after prepare, or any change under a precondition, breaks the recompute
and refuses — so approval always covers exactly what apply executes.

### Canonical example: creating a new document (slice S6)

The sanctioned create_document sequence (E1: exactly two write-path calls):

```bash
# 1. Skeleton: mints a fresh doc_id, pins the path-absence hash.
docassist intent-template --op create_document --target docs/guides/new.md \
  --root R --corpus C --pretty          # -> intent skeleton on stdout

# 2. Fill every <FILL: placeholder (intent_id, title, rationale, body)
#    and save OUTSIDE the corpus, e.g. scratch/create.json.

# 3. Prepare: verifies the path is free and the doc_id fresh; writes nothing.
docassist prepare --root R --corpus C --intent scratch/create.json
#    -> report.summary_lines + report.intent_digest

# 4. Show summary_lines to the operator; wait for chat approval.

# 5. Apply: re-checks everything from source, writes the document atomically
#    (metadata line adjacent under the H1, @version: 1) + changelog record.
docassist apply --root R --corpus C --intent scratch/create.json \
  --digest <HEX>                        # -> changed_paths [doc, changelog]

# 6. The caller commits exactly those paths as ONE atomic git commit.
```

If the path was taken in the meantime, step 5 refuses with `PATH_OCCUPIED`
and writes nothing — re-run step 1 with a different path (the recovery `next`
says so) and take a fresh approval.

## Topology operations (operator commands, not intents)

`move`, `split`, and `merge` are separate CLI commands run by the operator
(decisions D-S4-1/2), not agent intents. Drive them the same way — read the
envelope, relay `changed_paths`, let the caller commit:

- `move --root R --corpus C --doc D-... --to-root R2 --to-corpus C2
  [--to-path REL] [--changelog P --to-changelog P]` — cross-corpus move,
  byte- and ID-preserving, ports the applied changelog history. Refuses on
  `MOVE_COLLISION`; crash re-run converges idempotently.
- `split --root R --corpus C --doc D-... --plan <path>` — split one document
  into N≥2 files under the same root; absorbed doc gets `@replaces` aliases.
- `merge --root R --corpus C --into D-... --from D-... --from D-...` — merge
  N≥2 docs into one survivor, bumping its `@version` by +1.

## Refusal codes and handling

A refused envelope has `"ok": false` with `code` and `message`, plus
`recovery` — exactly one key: `heal` (run the named healing command and retry)
or `next` (perform the named corrective step). `ID_UNRESOLVED` additionally
carries the mechanical `hint: "try 'resolve --id'"` (a fixed string —
resolution is exact-id only, never a similarity suggestion). Never retry
with weakened arguments; surface the refusal to the operator.

| Code | Meaning | Your action |
|---|---|---|
| `INTENT_MISMATCH` | digest no longer matches intent + tree | re-run prepare, re-confirm, retry |
| `STALE_PRECONDITION` | base_version or an op hash drifted | re-read, rebuild the intent |
| `ANNOTATION_UNREVIEWED` | an annotation/label/mint op not reviewed | review the annotation, set the flag |
| `DOC_ID_MISSING` | `intent-template` target's owning document carries no `@id` | add an `@id` to the owning document, then retry |
| `PATH_INVALID` | `create_document` target path malformed (absolute, `..`, no `.md`, …) | use a relative markdown path under the corpus root, retry the template |
| `PATH_OCCUPIED` | a file appeared at the create path since the intent was authored | pick a different path or remove the competitor, re-run template + prepare |
| `DOC_ID_TAKEN` | the create intent's `doc_id` is already owned in the corpus | re-run `intent-template --op create_document` (mints a fresh id), re-prepare |
| `INCONSISTENT` | integrity gate: stamped intent has no record anywhere in the changelog — or apply-path overlap: two ops actually touch the same lines (per-op touch spans, not subtree spans; parent+descendant edits coexist) | stamped-intent crash: re-run default `prepare` (NO `--changelog`) on the same intent with op hashes recomputed from current bytes — the heal arm answers the ok=true report, then `apply` its digest completes the record (`fix: changelog-completed`); for a genuine same-lines conflict rebuild the intent; never hand-edit stamps or the changelog |
| `INDEX_STALE` | cache diverged from files | run `reindex`, retry the read |
| `OUT_OF_CORPUS` / cross-corpus | id resolves outside the corpus | fix `--corpus-root` map or the reference |
| `MALFORMED_INTENT` | intent fails schema | read the violation path in the message, fix |
| `PROFILE_INVALID` | profile file malformed/unreadable (bad JSON, unknown key, wrong type) | fix or remove the profile; explicit flags override it |
| `LIST_FLAGS_INVALID` | `--codes`/`--fields` misuse (empty list, >5 or unknown field names) | fix the offending flag (domains: non-empty codes; 1–5 names from id\|label\|path\|version\|status\|annotation\|class) |
| `OPEN_SELECTORS_INVALID` | bad `open` selector combination | use one valid form: `--id` alone \| `--path` alone \| `--path + --id` \| `--path + --section LABEL` |
| `PATH_UNRESOLVED` / `PATH_ID_MISMATCH` | `--path` names no document, or `--id` lives in another file | check paths via `list --fields id,path`; pass the id owned by that document |
| `SECTION_UNRESOLVED` | no L1/L2 label in the `--path` document equals the string exactly | list labels with `outline`; the match is exact and file-local (candidates never cross files) |
| `SEARCH_PHRASE_INVALID` | empty/whitespace-only search phrase | pass a phrase with at least one non-whitespace character |
| `MOVE_COLLISION` | move target already exists | escalate |
| `UNCOMMITTED_DRIFT` | advisory: target files dirty in git | never blocks; inform the operator |

Exit codes: `0` ok, `1` refused envelope, `2` argparse usage error.

## Audit reads

`outline`, `open`, `resolve`, `terms` carry an `audit` array of
advisory findings (dangling reference, cross-corpus reference, term without
an entry, deprecated term, malformed marker). `open --path`/`--section`
envelopes carry the SAME audit as their `open --id` twins; `resolve
--with-body` leaves it byte-identical. `search` and a bare `list` do NOT:
`search` answers `audit: []` by contract (it computes no findings — run
`list --audit` for the audit axis), and a bare `list`
omits the `audit` key entirely — pass `--audit` when the audit axis is
needed, `--codes CODE,…` for a targeted filtered audit, `--audit-summary`
for a cheap `code:count` triage, or `--fields id,path,…` (≤5 names) for a
compact cold-start catalogue. They never block. Report
advisory findings to the operator at the approval moment — ignored advisory
findings let defects accumulate silently (an accepted concept risk).

Route reads by what you already know (the consensus R2 route, replacing
off-contract grep): a known file path → `open --path` (byte-twin of `open
--id`, one call); a known phrase → `search`; a cold start → `list --fields`
plus `search`. Off-contract `grep`/`cat` loses the element_id you need for
`prepare` and the ID-stability that survives split/merge.

## Scope class map

Pass `--class-map PATTERN=class` (repeatable; merges over the profile
`class_map` and the default `CHANGELOGS=exempt sessions=decision-record` —
three layers, explicit flags > profile > defaults, a higher layer winning a
shared prefix; PATTERN names a directory subtree or a single document file,
longest segment-aligned prefix wins) and
`--corpus-root LABEL=PATH` for foreign corpora. Only `glossary`-class docs
seed the term vocabulary for `terms`.

## Safety

1. Read before every write; treat `prepare` as the read-back that catches
   concurrent edits.
2. Never hand-edit governed corpus files, the changelog, or `.docassist/`
   state — that bypasses the tool and the audit trail.
3. One logical change → one intent → one apply → one transport commit.
4. On a refusal mid-flow, nothing was written; report and wait. Do not
   reconstruct state by hand.
