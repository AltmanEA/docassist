# docassist — corpus migration plan

This plan converts an existing, ungoverned (or differently-governed)
documentation corpus into a **governed corpus** that `docassist` reads,
audits, and writes. It is a plan, not a tool: `docassist` deliberately ships
no in-place converter (the first version validates on a polygon before any
live corpus is touched — concept §12). Every step below is executed as an
ordinary reviewed changeset, and the whole migration lands as one atomic
commit per document (the single-commit invariant).

Read [`INSTALL.md`](INSTALL.md) first (runtime files, class map) and
[`skills/docassist-worker/SKILL.md`](skills/docassist-worker/SKILL.md)
(intent authoring). This file is the migration sequence and its acceptance
criteria.

## When to run this

The target model replaces a line/manifest model **at cutover** and only
after the first version wins on the effectiveness criteria (concept §11–§12):

1. build the polygon — a copy of the real corpus plus stress cases;
2. measure a baseline (tokens/question, correctness, review cost, defect
   counts) with the current system on the same tasks;
3. run the governed copy through the criteria; the operator decides;
4. on success, the validated copy becomes the corpus, the old one is
   archived for rollback. **Atomic** — not a per-file trickle.

This document is the mechanics of step 1 and step 4. It never creates dual
norms: until cutover the old system is authoritative and the governed copy
lives outside the live tree.

## What a governed document looks like

Every governed document carries an inline metadata line directly under its
H1 heading; every structural element (H2 = L1, H3 = L2) carries one directly
under its heading:

```markdown
# Payment Model
<!-- @id: D-KQ7T2M9XWB | @annotation: Payment domain model | @version: 0 | @status: active | @changelog: CHANGELOGS/payment.md -->

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Boundaries of the payment model -->

Body text. A term uses <dfn>element</dfn> once.
```

- `@id` — opaque identifier (`D-`/`E-` + 10 Crockford Base32 chars, no
  I/L/O/U), minted via `docassist mint`, **never hand-typed**.
- `@annotation` — one line telling a reader whether to open the element
  (the disambiguation role; it must not merely restate the heading).
- `@version` — integer counter, `+1` per `apply` (absent means `0`).
- `@status`, `@changelog` — document line only.
- Depth is capped at L1/L2 (H1→H2→H3). Deeper structure forces a split.
- `exempt`-class documents (changelogs, scratch) need no metadata line; they
  are mapped by `--class-map`.

## Migration sequence

### Phase 0 — scope and inventory

- Choose the corpus root and label. A single deployment serves **one**
  active corpus.
- Classify every file with a class map: `glossary` (exactly one — the term
  vocabulary), `decision-record`, `exempt`, and the default governed class.
  Changelogs and generated indices go to `exempt`.
- Record the pre-migration git HEAD as the rollback anchor.

### Phase 1 — structural fit (decisions the tool cannot make)

Run these as plain analysis, not writes; each unresolved case is an operator
decision, not an automatic fix:

- **Depth violations.** Any H4+ (L3) content must be lifted or the document
  split along coherent topic boundaries (a split is cheaper than an
  unpredictable tree). Plan splits now; execute them in Phase 3 with
  `docassist split` or as authored intents.
- **Oversized elements.** An element whose body defeats the read budget is a
  split candidate.
- **Glossary.** Pick or build the single glossary document; its L1 headings
  are the term entries. Fold scattered definitions in.

### Phase 2 — mint identity, build the governed copy outside the live tree

Work in a staging copy (e.g. `sessions/<id>/staging/`, gitignored — never
the live `docs/`), so nothing is half-migrated in place:

1. For each governed document, mint a `D-` id
   (`docassist mint --kind doc`); for each H2/H3, mint an `E-` id.
2. Insert the metadata line under each heading. Carry the old version/status
   into `@version`/`@status`; point `@changelog` at the per-corpus changelog.
3. Write an `@annotation` for every element. An annotation that only
   restates its heading is rewritten. Staleness is an accepted risk — the
   operator judges it at approval.
4. Convert cross-references to bare ID tokens in prose (decision D-S1c-1);
   a reference is now `D-…`/`E-…`, not a heading anchor.
5. Add `<dfn>term</dfn>` first-mention marks in prose for glossary terms
   (single-line, no attributes, not inside code or tables — decision D-T-1).

### Phase 3 — index, audit, and repair

On the governed staging copy:

```sh
docassist reindex --root <staging> --corpus <label>
docassist list    --root <staging> --corpus <label> --class-map ...
docassist terms   --root <staging> --corpus <label>
```

Read every advisory finding — do not proceed past ones that indicate real
defects:

- `OUT_OF_CORPUS` / cross-corpus references → fix `--corpus-root` or the ref;
- dangling references → repoint to a live ID or `resolve` an alias;
- `TERM_WITHOUT_ENTRY` → add the glossary entry or drop the `<dfn>`;
- duplicate identifiers / alias cycles → the tool refuses; escalate.

`resolve` walks `@replaces` chains for any identifier retired by a split or
merge during Phase 1.

> **F-010 (BLG-sess-docassist-pilot-5, resolved 2026-12-19)**: a tree
> interrupted mid-apply can carry `@changelog: applied …` stamps without
> their records — reads then answer `INCONSISTENT`. The CLI recovery path
> is executable end-to-end: re-run `docassist prepare` on the SAME intent
> (op precondition hashes recomputed from the current post-apply bytes)
> through the DEFAULT flow — no `--changelog` flag — and the heal arm
> answers the ordinary `ok=true` report; `docassist apply` with that
> digest completes the missing record (`applied.fix ==
> "changelog-completed"`) without rewriting the document. An explicit
> `--changelog PATH` keeps the strict `INCONSISTENT` refusal (the
> operator-specified history stays a consistency check); a different
> (foreign) intent refuses too. Never hand-edit stamps or the changelog;
> if the crash state is not this intent's own stamp, restore the staging
> copy from the Phase-2 mint snapshot and escalate (staging-only hazard).

### Phase 4 — polygon validation (concept §11)

Add stress cases to the governed copy (deep-but-capped trees, in-flight
splits/merges, cross-corpus references, dirty-git targets). Run the baseline
comparison on the same tasks. Numeric thresholds are set here, after the
baseline — not before.

### Phase 5 — atomic cutover (operator decision)

On success the operator decides; no new approval gate is introduced:

- the validated governed copy replaces the live corpus as **one atomic
  commit**;
- the old corpus is moved to an archive path, retained for `git revert`
  rollback;
- the framework corpus under `.council/` (if the host also runs the Council
  framework) is **not** migrated here — operator decision 2026-12-15,
  revised the same day. The pilot (polygon, baseline, cutover) never writes
  to a live framework tree (`draft/`, `docs/`, or an operational workspace):
  they stay on their own framework rules throughout. Per the revision, the
  framework corpus MAY serve as read-only **source material** for the
  polygon copy: take a snapshot at a fixed pin (a recorded commit sha),
  migrate only that snapshot in the staging area, and mark the staging tree
  non-normative (gitignored, clearly labeled) so no reader mistakes it for
  authority. A future migration of a live framework corpus remains its own
  separate decision, not implied by this one.

Rollback at any point before the cutover commit is `git checkout` of the
staging area (nothing live changed). After cutover, rollback is `git revert`
of the single cutover commit.

## Acceptance criteria for the whole migration

- `docassist list` reports every intended governed document, none exempt
  mis-classified.
- `docassist terms` coverage is acceptable per the pilot threshold; every
  remaining `TERM_WITHOUT_ENTRY` is explained.
- No `OUT_OF_CORPUS`, dangling, duplicate-id, or alias-cycle findings.
- Every element has a non-decorative `@annotation`.
- The governed copy answers the baseline task set with the same or better
  scores than the current system (concept §11).
- Exactly one cutover commit exists; `git revert <sha>` returns the old
  corpus cleanly.

## Out of scope for this plan

- Translation or guide regeneration (the target corpus is English-only;
  human guides are retired — concept §12).
- Any automatic in-place rewrite shipped in the tool. Migration is a human-
  supervised changeset, because annotations and reference rewrites carry
  semantics the tool must not invent.
- Framework-corpus migration (separate decision).
