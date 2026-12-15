# Work in Progress

## Concept: Documentation Assistant — adoption

- [x] Council review of `docs/spec/project-concept/index.md` (6 roles, 2 rounds; consensus in `sessions/sess-concept-review/`)
- [x] Operator decisions on eight concept questions (`sessions/sess-concept-review/consensus-doc.md` §1a–1b)
- [x] Revision of `docs/spec/project-concept/index.md` to 0.2.0 (commit `cf8adfd`)
- [x] Council review of v0.2.0 (6 roles, 1 discussion round; consensus in `sessions/sess-concept-review-2/`)
- [x] Apply review-2 text edits to project-concept (0.3.0)
- [x] Operator decision (2026-12-15, revised same day): the `.council/` framework corpus does not participate in the pilot — polygon/baseline/cutover run against a host/polygon corpus only; the framework corpus stays on its own framework rules. **Revision (variant A):** the framework corpus IS allowed as read-only *source material* for the polygon copy (snapshot at a fixed pin, staging outside the live tree, marked non-normative); live framework trees (`council-dev/draft/`, `council-dev/docs/`, `../council/`) still never participate and are never migrated (recorded in `docassist/MIGRATION.md` Phase 5)
- [ ] Test polygon: copy of the real corpus plus stress cases
- [ ] Baseline measurement and pilot thresholds (concept §11)
- [ ] Atomic cutover, or rollback to the old system

## Implementation: Documentation Assistant

- [x] Distribution packaging + host install guide (operator task 2026-12-15): `pyproject.toml` (zero-deps wheel, console script, dynamic version), CLI `--version`, `docassist/INSTALL.md` (wheel install, runtime files, `.gitignore`, class map, transport, framework-audit boundary)
- [x] Audit boundary expanded (operator task 2026-12-15, p.9): INSTALL.md "Relationship to the framework audit tools" now carries the two-layer table (content/structure vs form/regime), the full docassist finding-code map by source module (DANGLING/CROSS_CORPUS_REFERENCE, DUPLICATE_ID, DUPLICATE_ALIAS, MALFORMED_MARKER/TERM_WITHOUT_ENTRY/TERM_DEPRECATED), and verified non-overlap claims (check_all has 0 `.docassist` refs; docassist never reads the manifest; its only git use is the UNCOMMITTED_DRIFT probe)
- [x] Worker wrapper + corpus migration plan (operator task 2026-12-15): `docassist/skills/docassist-worker/SKILL.md` (drives read → prepare → approve → apply → transport commit, intent schema, public precondition-hash recipe, refusal table) + `docassist/MIGRATION.md` (phases 0-5: scope, structural fit, mint outside live tree, audit/repair, polygon validation, atomic cutover with rollback); package-data ships all docs in the wheel
- [x] Annul the first implementation-design session (`sessions/sess-impl-design/ANNULLED.md`)
- [x] Prepare the launch prompt for the principles consilium (`sessions/sess-impl-principles/launch-prompt.md`)
- [x] Principles consilium: run `sess-impl-principles` (consensus in `sessions/sess-impl-principles/consensus-doc.md`)
- [x] Operator decisions D1–D3 recorded (§6): D1-A (topology + derived label), D2-A (no stored level axis), D3-A (Documentator sole writer)
- [x] Transfer adopted principles into `docs/spec/project-concept/index.md` via Documentation Worker (0.4.0, commit `c0c72d1`)
- [x] Implementation design consilium: run `sess-impl-design-2` (consensus in `sessions/sess-impl-design-2/consensus-doc.md`)
- [x] Operator decisions D1–D3 recorded: D1-A (opaque `D-`/`E-` Base32 IDs), D2-A (inline HTML-comment metadata line), D3-A (single-document atomic apply in v1)
- [x] First version build (slices S1–S4 defined by the implementation design) — complete 2026-12-15, 445 tests green; end-to-end S4 acceptance smoke passed (outline → prepare/apply → move with history port → apply → split → merge)
  - [x] S1a: tree parser + metadata line + `outline` envelope + CLI (63 tests green; `docassist/`, run `sessions/sess-build-s1/impl-run-2026-12-14T11-25-00-1/`)
  - [x] S1b: `list`, `open`, `resolve` — 104 tests green; alias resolution is one hop by construction (a `@replaces` edge lives on a live successor); run `sessions/sess-build-s1b/impl-run-2026-12-14T12-53-00-1/`
  - [x] S1c: read-only audit — dangling reference, cross-corpus reference, scope-class map (159 tests green; `docassist/classify.py`, `docassist/references.py`; run `sessions/sess-build-s1c/impl-run-2026-12-14T15-30-00-1/`)
    Operator decisions (2026-12-14): D-S1c-1=A (reference is a bare ID token in prose), D-S1c-2=A (term = L1 of a glossary-class document), D-S1c-3=A (launch flags `--class-map`/`--corpus-root`)
  - [x] S1d: `<dfn>` term-usage scan — TERM_WITHOUT_ENTRY / TERM_DEPRECATED / MALFORMED_MARKER (all advisory) + derived coverage/backlinks via `terms` CLI — 479 tests green (445 baseline + 34 new); `docassist/terms.py`, `terms_report` in `read.py`; run `sessions/sess-build-s1d/impl-run-2026-12-15T13-05-1/` (Level-0 pass, single iteration; model `neuraldeep/qwen3.6-35b-a3b` — skill-default `freetoken/Qwen3.6-35B-A3B-NVFP4` absent from provider list)
    Operator decisions (2026-12-15, term marker): D-T-1=B′ (`<dfn>X</dfn>` single-line, no attrs/nested markup; bodies except code/tables), D-T-2=A (case-fold exact, no stemming), D-T-3=A (TERM_DEPRECATED), D-T-4=A (TERM_WITHOUT_ENTRY advisory in v1), D-T-5=A (derived backlinks + coverage, no file), D-T-6=A (inline-HTML whitelist: `<dfn>` only); scope decisions: D-T-7=A (entry-body `Synonyms:`/`Status:` convention lines), D-T-8=A (findings into read/prepare audit arrays, all advisory), D-T-9=A (read-only CLI `terms`), D-T-10=A (other inline HTML not flagged in v1)
  - [x] S2: minter, on-demand index cache + `reindex`, stale detection, split/merge resolution (206 tests green; `docassist/mint.py`, `index.py`, `aliases.py`; run `sessions/sess-build-s2/impl-run-2026-12-14T20-00-57-1/`)
    Operator decisions (2026-12-14): D-S2-1=A (secrets minter + anti-collision), D-S2-2=A (JSON cache `<root>/.docassist/index.json`), D-S2-3=A (mint subcommand, no writes), D-S2-4=A (split→AMBIGUOUS candidates, cycle→ALIAS_CYCLE, DUPLICATE_ALIAS advisory), D-S2-5=A (diverged cache → INDEX_STALE, explicit reindex heals; absent cache reads stay fresh from files)
    Reconciled under S1b invariant: resolve stops at first live successor; multi-hop walk tested on `walk_alias` seam only
  - [x] S3a: element-intent schema + read-only `prepare` (change report + intent digest) — 308 tests green; `docassist/intent.py`, `docassist/write.py`; run `sessions/sess-build-s3/impl-run-2026-12-14T22-30-1/`
    Operator decisions (2026-12-14): D-S3-1=A (changelog = exempt per-corpus document, default `<root>/CHANGELOGS/<corpus>.md`, `--changelog` flag), D-S3-2=A (intent via `--intent <path>` JSON file), D-S3-3=A (precondition_hash = canonical hash of the whole element subtree), D-S3-4=A (`@version` integer counter +1 per apply; absent = 0), D-S3-5=A (ALREADY_APPLIED via intent_id in changelog — S3b), D-S3-6=A (UNCOMMITTED_DRIFT via targeted git status in write path — S3b/S3c); extra codes approved: MALFORMED_INTENT, ANNOTATION_UNREVIEWED
  - [x] S3b: `apply` — single-document atomic write (staging+fsync+one os.replace), version counter, changelog document, ALREADY_APPLIED, cache-refresh-only-if-exists — 353 tests green; run `sessions/sess-build-s3/impl-run-2026-12-15T08-20-1/`
    Operator decision (2026-12-15): D-S3-7=A (apply refreshes the index cache only if it already exists; never creates it — consistent with D-S3-5/A on-demand cache)
  - [x] S3c: integrity — INCONSISTENT gate on all four reads + prepare/apply (after OUT_OF_CORPUS, before INDEX_STALE), idempotent changelog completion (`applied.fix=changelog-completed`), UNCOMMITTED_DRIFT advisory via targeted git status (write path only, never blocks), acceptance battery — 388 tests green; run `sessions/sess-build-s3/impl-run-2026-12-15T08-55-1/`
  - [x] S4: Council/Worker call contract, approval digest, transport commit, cross-corpus move, split/merge (S4a 3bd102b + S4b 3e21a07 + S4c this commit; 443 tests green)
    Operator decisions (2026-12-15): D-S4-1=A (move = separate CLI command, operator operation not agent intent), D-S4-2=A (document split/merge = CLI commands; element-level split/merge stays intent-ops from S3), D-S4-3=A (transport commit: docassist never commits; reports carry `changed_paths` manifest; call contract documented in prose), extra codes approved: MOVE_COLLISION (move target collision refusal), MALFORMED_PLAN (split-plan / merge caller-error validation, D-S4-4=A 2026-12-15)
   - [x] S4a: transport contract — `changed_paths` on prepare/apply/heal envelopes (heal arm excludes doc path), `docassist/README.md` call contract — 395 tests green; run `sessions/sess-build-s4/impl-run-2026-12-15T10-15-1/`
   - [x] S4b: `move` — cross-corpus document move, both changelogs, MOVE_COLLISION, idempotent crash recovery — 411 tests green; `docassist/move.py`; run `sessions/sess-build-s4/impl-run-2026-12-15T10-40-1/`
   - [x] S4c: `split`/`merge` — document-level with `@replaces` aliases, changelog records, SPLIT resolve acceptance — 443 tests green; `docassist/topology.py`; run `sessions/sess-build-s4/impl-run-2026-12-15T11-10-1/` (three micro-parts after operator directive to shrink subagent scope; code-author fix_arm rulings: L2 travel with parent, byte-stable split re-run, record-only merge re-run)

## Archived
