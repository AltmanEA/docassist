# docassist — operator call contract

Installation into a host project (wheel, venv, runtime files, `.gitignore`,
class map) is documented in [`INSTALL.md`](INSTALL.md); this file is the
call contract only.

The documentation assistant (`docassist`) is the write layer of the Council
documentation model. It implements exactly two write-path operations,
`prepare` and `apply`, over an **element-intent** — a structured change
proposal that names element ids and precondition hashes, never line numbers
(the single-op `create_document` intent is the one exception: it carries the
new document's relative `path` and `title`, see the create section below).
This README is the prose contract for how the surrounding
actors drive those operations; it is documentation only, with no code gate
enforcing it (operator decision D-S4-3=A).

## Delivery format

Every command answers one JSON envelope on stdout. Default serialization is
COMPACT: one line, `separators=(",", ":")`, `ensure_ascii=False`, exactly one
trailing newline — the machine-readable default for agents. The global
`--pretty` flag (accepted before or after the subcommand, like `--version`)
switches to `indent=2` for human reading; the parsed content is identical
either way. Exit codes: `0` ok, `1` refused envelope, `2` argparse usage
error.

Every refusal envelope carries `error.recovery` — an object with EXACTLY one
key: `heal` (run the named healing command and retry, e.g. `reindex` for
`INDEX_STALE`) or `next` (perform the named corrective step; refusals write
nothing, so a retry is always safe). The mapping is fixed per refusal code in
the tool. `ID_UNRESOLVED` additionally carries the mechanical sibling
`error.hint: "try 'resolve --id'"` — a fixed string, never a similarity
suggestion; resolution stays exact-id only.

The **profile file** supplies default `--root`, `--corpus` and `class_map`
values so routine calls omit the flags: a JSON object at
`.docassist/profile.json` (a machine config at the project root, the role
analogue of `AGENTS.md`). Discovery: an explicit `--profile PATH` (accepted
before or after the subcommand) pins exactly that file with no search;
otherwise the first `.docassist/profile.json` found walking up from the
current directory to the filesystem root wins; no hit means pure flag
behavior. Merge precedence is per field: an explicit flag REPLACES the
profile value; when neither supplies `root` or `corpus` the missing value is
re-emitted as a usage error (exit 2). The profile is data, not usage: a
malformed profile — bad JSON, non-object top level, unknown key, wrong value
type, or a missing/unreadable `--profile` file — fails closed with the
`PROFILE_INVALID` envelope (exit 1, single-key `next` recovery), never
argparse exit 2. Only `root`, `corpus` and `class_map` are profile-supplied;
destination flags (`--to-root`, `--to-corpus`) and `--corpus-root` are not.

`--class-map PREFIX=CLASS` entries (flag or profile) MERGE over the repository
defaults (`CHANGELOGS=exempt`, `sessions=decision-record`) in three layers —
explicit flags > profile `class_map` > defaults — a higher layer winning a
shared prefix; zero flags behave exactly as the layers below supply, and a
malformed entry from ANY layer still answers the `CLASS_MAP_INVALID` envelope
(exit 1), never a usage error. The merge lives in the CLI layer only; the
library API keeps raw map semantics.

**List delivery flags** (slice S3, CLI layer only — the library keeps raw
semantics): a bare `list` omits the `audit` key ENTIRELY (the audit payload
was 85.9% of the envelope by the spec model; measured 95.6% on the basis
corpus), so the routine read is a compact catalogue. `--quiet` is the
explicit form of that default (a pure no-op). `--audit` restores the full
`audit[]` array — the audit-scenario flag. `--codes CODE,CODE,...`
(repeatable; lists union) keeps only audit entries whose code is in the
union, as full entries in original order; it implies the `audit` key and
wins over `--audit`, and an unknown code is legal (the filter simply matches
nothing). `--audit-summary` adds `audit_summary` — a mechanically counted
`code → count` map of the FULL library audit (orthogonal to `--codes`), in
first-occurrence key order. `--fields F1,F2,...` (repeatable; sets union)
projects every `documents[]` entry onto at most 5 distinct names from
`id|label|path|version|status|annotation|class`, always emitted in that
canonical order. Misused `--codes`/`--fields` values are data, not usage:
the `LIST_FLAGS_INVALID` envelope (exit 1, single-key `next` recovery),
never argparse exit 2. Ok-envelope key order keeps the audit family last
(`ok, corpus, documents, index`, then `audit` / `audit_summary`); refusals
are never transformed by these flags. `terms --summary-only` drops only the
`terms` array, keeping `summary`, the `audit` echo and every refusal intact.

## Actors

| Actor | Role in the write flow |
|---|---|
| Council / orchestrator | authors the element-intent JSON and runs `prepare`; presents the change report in chat |
| Documentation Worker agent | executes `prepare`, then `apply` after approval; assembles the changeset; relays envelopes |
| Operator | approves the MEANING of the change in plain chat from the summary — semantic approval, no tool gate; owns the audit trail |
| Caller (the side that commits) | performs the single atomic `git commit` of every path listed in `changed_paths` |
| Documentator (`docassist` itself) | parsing, verification, hashing, digest, atomic renames, changelog record — all file mechanics; never touches git history |

## The flow: read → prepare → chat approval → apply → caller-side commit

1. **Read.** Inspect the corpus through the read operations (`list`, `open`,
   `resolve`, `outline`, `search`, `terms`, `intent-template`). Reads are
   strictly read-only and never invoke git. `open` answers by exact id or by
   a relative document path (with an optional `--id` / `--section` element
   selector inside that file). `intent-template` emits the element-intent
   skeleton for one op with its precondition hash precomputed (see below);
   with `--op create_document` it emits the create skeleton instead, minting
   a fresh `doc_id` (see the create section below).
2. **Prepare.** `docassist.write.prepare(root, corpus, intent)` validates the
   intent schema, resolves every target by exact id against the SOURCE files
   (a `create_document` intent instead re-checks the ABSENCE of its path),
   recomputes every per-op `precondition_hash`, checks annotation review, and
   returns the change report plus the `intent_digest`. It writes NOTHING
   anywhere — its ok-envelope carries `"changed_paths": []` to make the
   symmetry explicit.
3. **Chat approval.** The operator reads the human-readable `summary_lines`
   and approves (or refuses) the meaning of the change in chat. There is no
   programmatic approval surface: the approval is conversational, and the
   commit audit downstream is the durable error control.
4. **Apply.** After approval, the SAME intent object plus the digest taken
   from the prepare report goes to `docassist.write.apply(...)`. Apply
   re-resolves and re-verifies EVERYTHING from the source files — it never
   trusts the cache — and verifies the provided `intent_digest` against a
   fresh recompute before writing. If anything moved since prepare ran, apply
   refuses instead of guessing: `INTENT_MISMATCH` when the digest no longer
   matches the delivered intent + current tree, `STALE_PRECONDITION` when a
   base version or an op precondition hash drifted. A refusal writes nothing
   anywhere; re-run prepare, re-confirm with the operator, retry.
5. **Caller-side transport commit.** The successful apply ok-envelope lists
   every file the operation wrote under the root key **`changed_paths`**
   (corpus-relative POSIX paths, document → changelog → cache order). The
   CALLER commits exactly those paths as ONE atomic `git commit` — that
   commit is the *transport commit*, the single point at which the change
   becomes visible to git history. `changed_paths` is the caller's commit
   manifest; it is authoritative, complete, and never hypothetical.

**Document-targeted `replace_annotation`.** An annotation op whose
`element_id` is the document's own `@id` behaves like every other apply under
D-S3-4/A: the document keeps exactly ONE metadata line, and that single line
carries the new annotation together with the bumped `@version` and the
`@changelog: applied <intent_id>` stamp. The changelog record's
`v{n}->v{n+1}` transition therefore always names a transition that really
happened (BLG-sess-docassist-pilot-3: an earlier build buffered the annotation
edit as a SECOND metadata line, which the first-line-only parser never saw).

**Overlap semantics (what a refusal really means).** Apply refuses an intent
with `INCONSISTENT` (naming both op indices) only when two ops ACTUALLY TOUCH
the same lines of the target document — per-op touch intervals, never whole
subtree spans: an element `replace_annotation` touches its metadata line, a
`rename_label` its heading line, a `replace_body` its body block, a `delete`
its FULL span (it removes everything inside), a document-targeted
`replace_annotation` the document metadata line; positional inserts are
exempt. So a parent-level and a descendant-level edit in ONE intent coexist
(BLG-sess-docassist-pilot-2: the old subtree-span comparison refused every
containment pair, inflating whole-tree annotation to ~3x layered intents),
while genuinely contradictory edits stay refused — two annotation ops on the
same element, or a `delete` ancestor plus any edit inside its branch.

## Digest binding

`intent_digest` binds the approved text to the bytes: it is computed over the
intent AS DELIVERED together with its declared precondition hashes. Passing
it to `apply` proves both halves are still consistent with each other; any
edit to the intent fields or any change under the preconditions fails the
recompute and answers `INTENT_MISMATCH` / `STALE_PRECONDITION` rather than
applying something the operator never saw. Approval therefore covers exactly
what apply will execute.

## changed_paths — the commit manifest

- Normal apply, no index cache existed: `[doc_rel, changelog_rel]`. An absent
  cache is never created, so it is not listed.
- Normal apply where a cache existed before the write: the refreshed cache
  joins last — `[doc_rel, changelog_rel, ".docassist/index.json"]`.
- Heal arm (`applied.fix == "changelog-completed"`): the document was NOT
  rewritten, so its path does NOT appear — `[changelog_rel]` only. This
  absence is the key discriminator when choosing what to commit.
- Prepare: always `[]`. Error envelopes (`ok=false`) carry NO `changed_paths`
  key at all; a refusal has written nothing to commit.

## docassist never commits

docassist **never commits**. It never invokes `git commit`, `git add`, or any
history-writing git command — git is used solely by the advisory
`UNCOMMITTED_DRIFT` probe (a read-only targeted `git status --porcelain` on
the write path that warns when governed files are dirty relative to HEAD).
All atomicity lives at the filesystem level: whole-file temp-write + fsync +
exactly one `os.replace` per artifact. Transporting the change into history —
one atomic commit by the caller over the manifest above — is the operator's
side of the contract, observable by the commit audit.

## Idempotence: ALREADY_APPLIED

Every successful apply appends one durable record to the per-corpus
changelog naming the intent id and digest. Re-applying the same intent later
answers `ALREADY_APPLIED` before anything is written: the durable record
outranks even a now-stale base version. A duplicated or replayed apply is
therefore harmless, and the changelog doubles as the human-readable audit of
everything that ever landed.

## The heal arm: changelog completion after a crash between renames

A window exists between the document rename and the changelog append: if the
process dies there, the document is already stamped `@changelog: applied
<intent_id>` while the changelog carries NO record naming that intent at any
position. Re-applying the same
intent+digest detects exactly this state and HEALS it instead of refusing:
the document rewrite and version bump are skipped, ONLY the missing
changelog record is appended (`applied.fix == "changelog-completed"`, base
version deliberately unchecked because the document already moved on), and
`changed_paths` lists just the changelog. The fix digest comes from the CLI
itself: `docassist prepare` of the same intent (op hashes recomputed from the
post-crash bytes) WITHOUT `--changelog` answers the healed ok=true report on
this tree; an explicit `--changelog PATH` keeps the strict `INCONSISTENT`
refusal. Recovery is idempotent by design —
no manual reconciliation is ever needed.

## Move manifest: cross-corpus move and its changed_paths convention

Slice S4b adds `docassist move --root SRC --corpus L1 --doc D-... --to-root DST
--to-corpus L2 [--to-path REL] [--changelog P] [--to-changelog P]`. Because a
move is the only TWO-ROOT operation, its success envelope carries `changed_paths`
as an OBJECT keyed by corpus label — not the flat list apply uses. Each side's
value lists paths RELATIVE TO ITS OWN ROOT: `[<doc rel>, <changelog rel>]`, with
the refreshed cache rel `.docassist/index.json` appended on a side ONLY when
that root already had an index cache before the move (absent caches are never
created). The caller commits each side in its own repository; docassist itself
never commits (D-S4-3/A).

The write order is W1 destination document → W1.5 history port → W2 target
changelog record → W3 source removal → W4 source changelog record, each
individually atomic. An
identical re-run after any mid-sequence crash CONVERGES instead of colliding:
both records skip when the changelog already carries this move's digest marker,
the history port never duplicates a line the target already holds,
and the source removal is a no-op when the file is gone. A destination file
byte-identical to the moving document is treated as that crash state and
overwritten through the converge rule; MOVE_COLLISION fires only for a
DIFFERENT live document holding the same ID or a NON-IDENTICAL occupant at the
destination path — refusals always write nothing anywhere.

History port (D-S4-5/A, 2026-12-15): a document whose metadata carries
`@changelog: applied <intent>` keeps its applied record — and every earlier
changelog record naming the doc — in the SOURCE changelog, so a plain file move
would strand them there and the destination's INCONSISTENT integrity gate would
refuse every read. Before appending its own move-in record, move COPIES every
such record line into the target changelog in source chronology (append-only;
the source changelog is never modified). The caller commits the ported lines on
the destination side as part of the same atomic commit.

## Split & merge manifest: changed_paths for topology operations (slice S4c)

`split_document(root, corpus, doc_id, plan_path=..., changelog=...)` splits ONE old document into N>=2 new files within a single root. Its success envelope's `changed_paths` is a plain LIST (not an object like move): `[old_rel, *new_rels, <changelog rel>]`, with `.docassist/index.json` appended last ONLY if the index cache existed BEFORE split ran (absent caches are never created). Re-running the identical split after a crash converges via the changelog marker—the second invocation sees the record exists and returns byte-stable results without rewriting documents. The caller commits exactly those paths as one atomic commit per side (root-relative POSIX paths).

`merge_documents(root, corpus, into_id, from_ids=[...], changelog=...)` absorbs N>=2 documents INTO one survivor. Survivor metadata gains absorbed ids in @replaces (deduped), bumps @version by +1 (absent counts '0'), and appends every L1 section from all absorbed files BYTE-EXACTLY IN FROM_IDS ORDER. Absorbed files are removed. Success envelope `changed_paths` includes the survivor rel, each absorbed file's rel (pre-deletion location), and changelog rel—cache appended similarly. Crash-convergence: if sections are already present AND absorbed files are gone, a "record lost" half-state re-run APPENDS ONLY THE RECORD LINE without touching survivor bytes or version again. Both split and merge refuse with MALFORMED_PLAN for duplicate flags, out-of-corpus gates, and other violations that must write NOTHING anywhere.

## Phrase search and path-addressed open (slice S4)

`search "<phrase>" [--match body|label|all]` is a mechanical phrase search:
`exact_hits[]` (case-sensitive occurrences) and `suggestive[]` (case-only
matches, disjoint from exact). Each hit carries EXACTLY
`{doc_id, element_id, path, line}` — no bodies, no excerpt, no score (the
ranked `locate` primitive was rejected by consensus; ordering is the fixed
tie-break kind-rank equal<word<sub, then path ascending, then scan ordinal).
A hit entry runs ≈90 B measured on the basis corpus (model 120–180 B). The
envelope is `ok, corpus, search, index, audit` with `audit` ALWAYS `[]` —
search computes no findings; run `list --audit` or `open` for the audit axis.
Zero hits is a success (both arrays empty). An empty/whitespace phrase is the
`SEARCH_PHRASE_INVALID` envelope (exit 1, the real corpus echo), never a
usage error.

`open --path REL` closes the known-path gap (the honest 4.5× grep/sed deficit
on known paths): its document envelope is BYTE-IDENTICAL to `open --id` on
the same file. Add `--id E-…` to address an element that must live in that
file (else `PATH_ID_MISMATCH`), or `--section "<label>"` for the unique L1/L2
element of that document whose label equals the string exactly — candidates
are scoped to the file at REL (operator decision): one match → its
element-envelope, zero → `SECTION_UNRESOLVED`, several → `AMBIGUOUS` with
sorted candidates, never a best-match. A relative path that escapes the root
rides `OUT_OF_CORPUS`; a non-document rides `PATH_UNRESOLVED`. The valid
selector forms are `--id` alone | `--path` alone | `--path + --id` |
`--path + --section`; any other combination is `OPEN_SELECTORS_INVALID`
(exit 1, null corpus echo), never argparse exit 2.

`resolve --id … [--with-body]`: the flag appends the resolved terminal
element's body as the LAST key of the `element` object on ok envelopes — one
call where `resolve`→`open` used to take two. Without the flag the output is
byte-identical to the library form, and refusals are never transformed.

## Intent skeleton: `intent-template` (slice S5)

`intent-template --op <kind> --target <E-id>` is a read-only skeleton emitter
for ONE element-intent op. It computes from SOURCE exactly what `prepare`
later re-verifies — the `precondition_hash` (via the very resolver and
`subtree_hash` `prepare` re-checks; `mint`/`insert_after` hash the resolved
PARENT subtree, the new element having no identity yet), the current
`base_version` (an absent `@version` counts as `"0"`) and the owning
`doc_id` — and returns a schema-valid skeleton whose remaining fields are
`<FILL: …>` placeholders you complete: `intent_id`, `summary`, `rationale`
plus the kind's required fields (`body` / `annotation` / `label`).
`annotation_reviewed` is always emitted `false`: the review obligation of the
annotation/label/mint kinds is yours to discharge, never pre-set by the tool.
The ok envelope is `ok, corpus, intent, index, audit` with `audit` ALWAYS
`[]`. A malformed `--target` id is the `ID_UNRESOLVED` refusal and an
owner document without `@id` is `DOC_ID_MISSING` (exit 1, data refusals with
the standard recovery shape); missing or bogus `--op` / `--target` flags are
argparse usage errors (exit 2). Position targets default to
`paragraph_ordinal: 0`, which you may adjust.

## Creating a document: the `create_document` op-kind (slice S6)

`create_document` is the seventh op kind and creates ONE brand-new governed
markdown document inside the STANDARD contour — there is no separate writer
command and E1 costs exactly two write-path calls (`prepare` → chat approval
→ `apply`). The intent is single-op and carries the create-only top-level
keys `path` (relative `.md` path under the corpus root) and `title`; it has
no `summary`. Start from `intent-template --op create_document --target
<rel.md>`: it mints a FRESH `doc_id` into the skeleton (disjoint from every
live and alias id of the corpus) and pins the path-absence `precondition_hash`
alongside `base_version: "0"`. `apply` writes the document with the metadata
line ADJACENT under the H1 (`@id`, `@version: 1`, `@changelog: applied
<intent_id>`) plus the changelog record through the same atomic pattern the
element path uses; `changed_paths` is `[doc_rel, changelog_rel]` (plus the
cache when one existed). Refusals: a malformed `--target` path is
`PATH_INVALID`, an already-owned `doc_id` is `DOC_ID_TAKEN`, an occupied path
is `PATH_OCCUPIED` (exit 1, each with its recovery `next`) — and every
refusal writes nothing anywhere.

**Precondition semantics diverge between the two op families.** The six
element ops hash an EXISTING subtree (`subtree_hash` of the resolved element,
or of its parent for the position kinds) — their precondition is "this tree
still looks like this". `create_document` instead hashes the ABSENCE of its
path: the precondition is "nothing lives at this path". `apply` re-checks the
absence against the SOURCE files, so a file that appeared between `prepare`
and `apply` refuses with `PATH_OCCUPIED` without writing — the digest-bound
approval and the durable-record `ALREADY_APPLIED` replay guard stay in force
exactly as for element intents.

## Term-usage scan: the `terms` subcommand and term audit codes (slice S1d)

Slice S1d scans governed/glossary bodies for `<dfn>` term usage against a
glossary-derived vocabulary. A glossary **entry** is an L1 element of a
`glossary`-class document; its canonical form is its label. The FIRST body
block of an entry may carry convention lines — `Synonyms: a, b, c`
(comma-separated, trimmed, empty tokens ignored) and `Status: deprecated |
canonical | synonym` (value case-insensitive; only `deprecated` carries
meaning, an unrecognized value stays plain body text). Recognized convention
lines are stripped from the scanned body. Two entries claiming the same form:
FIRST wins in deterministic order (document rel path ascending, then entry
ordinal); collisions never produce findings. Foreign corpus roots never feed
the vocabulary.

A **mark** is exactly `<dfn>X</dfn>` on ONE source line inside an element body
block: no attributes, no nested markup inside X, X non-empty after strip.
Fenced code blocks (``` fences at either edge of a line), whole table lines
(first non-space char `|`) and inline backtick spans are excluded; multiple
marks per line are allowed. Non-mark inline HTML (`<b>`, `<br>`, …) is never
flagged. Three advisory audit codes exist (the five fixed audit keys always):

- `MALFORMED_MARKER` — malformed mark shapes (attribute-bearing opening tag,
  nested markup, empty content, stray `</dfn>` with no opening on the line,
  unterminated `<dfn>`); dedup by `(element_id, line, code, message)`;
- `TERM_WITHOUT_ENTRY` — mark text matching NO vocabulary form
  (case-folded exact); dedup by `(element_id, code, folded text)`;
- `TERM_DEPRECATED` — mark text resolving to a deprecated entry via its
  canonical form OR a synonym; the message names the mark text, the entry's
  canonical form and its entry id; same dedup as above.

Term findings ride the `audit` arrays of `list`, `open`, `outline` and
`resolve` success envelopes, appended AFTER the document's own parse findings
and its reference/duplicate-alias findings (D-T-8=A), deterministically sorted
by `(line, element_id, code, message)`. All error envelopes keep `audit: []`;
gate precedence is unchanged (CLASS_MAP_INVALID → OUT_OF_CORPUS →
INCONSISTENT → INDEX_STALE).

`docassist terms --root R --corpus L [--class-map ...] [--corpus-root ...]`
answers the standard envelope plus a derived coverage payload (a metric,
never findings — `audit` stays `[]` on success): `terms`, ordered by document
rel path ascending then entry ordinal, each entry carrying exactly
`{id, label, status, synonyms, marked, unmarked_occurrences}` where `marked`
lists deduped backlinks `{element_id, path}` (one per marking element) and
`unmarked_occurrences` counts case-insensitive WHOLE-WORD occurrences of the
CANONICAL form only (word boundary: neighbours neither alphanumeric nor `-`),
excluding occurrences inside valid marks, code spans, fenced blocks and table
lines; and `summary {entries, marked_entries, total_marked, total_unmarked}`.
Gates behave exactly like `list`: CLASS_MAP_INVALID before any scan,
OUT_OF_CORPUS for a missing root, exit codes 0/1/2 per the shared rule.

## Layer ownership: one capability, one owner (slice S7)

Consensus `sess-docassist-api` §2.5 (SUBJ-007) fixes the boundary between the
two tool layers and their orchestrator. **Rule: one capability belongs to
exactly one owning layer — double coverage is a design defect.** This README
is the canonical home of the table text; the companion inventory
(`.council/tools/README.md`, "Layer boundary with docassist") mirrors it by
prose-contract reference — the two auditors are never merged.

| Layer | Owns |
|---|---|
| `docassist` | everything that requires corpus parsing/identification: the read commands (`list`, `open`, `resolve`, `outline`, `search`, `terms`, `intent-template`), the write path (`prepare`/`apply`, including the `create_document` op kind), topology (`reindex`, `mint`, `move`, `split`, `merge`), and the structural audit (dangling/cross-corpus references, duplicate id/alias, parse and depth, missing metadata, term usage) |
| `.council/tools/` | compliance audit against the documentation rules (`check_all.py` — advisory, off the read hot path), manifest generation (`gen_manifest.py`), versioning (`bump_version.py`) |
| Documentation Worker skill | sole orchestrator of both layers plus the routes (prose); never a calculator — `intent-template` replaces hand-written Python hash recipes |

**Audit-axes ownership.** Each tool owns exactly one axis of finding codes and
never emits the other's: `docassist` owns the structural axis (`DANGLING_`,
`CROSS_CORPUS_`, `DUPLICATE_`, `PARSE_`, `DEPTH_`, `MISSING_`, `TERM_`,
`MALFORMED_MARKER`) surfaced inside read envelopes, while
`.council/tools/check_all.py` owns the compliance axis (`rule=<id> severity=…`
lines: manifest parity, frontmatter schema, naming, changelog-path, language
policy, backlog schema, tool inventory). Neither consumes the other's output;
the finding-code census per module lives in
[`INSTALL.md`](INSTALL.md) ("Relationship to the framework audit tools").
