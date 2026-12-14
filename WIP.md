# Work in Progress

## Concept: Documentation Assistant — adoption

- [x] Council review of `docs/spec/project-concept/index.md` (6 roles, 2 rounds; consensus in `sessions/sess-concept-review/`)
- [x] Operator decisions on eight concept questions (`sessions/sess-concept-review/consensus-doc.md` §1a–1b)
- [x] Revision of `docs/spec/project-concept/index.md` to 0.2.0 (commit `cf8adfd`)
- [x] Council review of v0.2.0 (6 roles, 1 discussion round; consensus in `sessions/sess-concept-review-2/`)
- [x] Apply review-2 text edits to project-concept (0.3.0)
- [ ] Test polygon: copy of the real corpus plus stress cases
- [ ] Baseline measurement and pilot thresholds (concept §11)
- [ ] Atomic cutover, or rollback to the old system

## Implementation: Documentation Assistant

- [x] Annul the first implementation-design session (`sessions/sess-impl-design/ANNULLED.md`)
- [x] Prepare the launch prompt for the principles consilium (`sessions/sess-impl-principles/launch-prompt.md`)
- [x] Principles consilium: run `sess-impl-principles` (consensus in `sessions/sess-impl-principles/consensus-doc.md`)
- [x] Operator decisions D1–D3 recorded (§6): D1-A (topology + derived label), D2-A (no stored level axis), D3-A (Documentator sole writer)
- [x] Transfer adopted principles into `docs/spec/project-concept/index.md` via Documentation Worker (0.4.0, commit `c0c72d1`)
- [x] Implementation design consilium: run `sess-impl-design-2` (consensus in `sessions/sess-impl-design-2/consensus-doc.md`)
- [x] Operator decisions D1–D3 recorded: D1-A (opaque `D-`/`E-` Base32 IDs), D2-A (inline HTML-comment metadata line), D3-A (single-document atomic apply in v1)
- [ ] First version build (slices S1–S4 defined by the implementation design)
  - [x] S1a: tree parser + metadata line + `outline` envelope + CLI (63 tests green; `docassist/`, run `sessions/sess-build-s1/impl-run-2026-12-14T11-25-00-1/`)
  - [x] S1b: `list`, `open`, `resolve` — 104 tests green; alias resolution is one hop by construction (a `@replaces` edge lives on a live successor); run `sessions/sess-build-s1b/impl-run-2026-12-14T12-53-00-1/`
  - [ ] S1c: remaining read-only audit — dangling reference, term without entry, cross-corpus reference, scope-class map
    BLOCKER: needs operator decision on reference syntax in body and on glossary entry form (which element declares a term)
  - [ ] S2: minter, on-demand index cache + `reindex`, stale detection, split/merge resolution
  - [ ] S3: element-intent, `prepare`/`apply`, changelog, precondition hash, negative paths
  - [ ] S4: Council/Worker call contract, approval digest, transport commit, cross-corpus move, split/merge

## Archived
