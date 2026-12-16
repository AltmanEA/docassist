# Work in Progress

## Concept: Documentation Assistant — adoption

- [x] Council review of `docs/spec/project-concept/index.md` (6 roles, 2 rounds; consensus in `sessions/sess-concept-review/`)
- [x] Operator decisions on eight concept questions (`sessions/sess-concept-review/consensus-doc.md` §1a–1b)
- [x] Revision of `docs/spec/project-concept/index.md` to 0.2.0 (commit `cf8adfd`)
- [x] Council review of v0.2.0 (6 roles, 1 discussion round; consensus in `sessions/sess-concept-review-2/`)
- [x] Apply review-2 text edits to project-concept (0.3.0)
- [x] Operator decision (2026-12-15, revised same day): the `.council/` framework corpus does not participate in the pilot — polygon/baseline/cutover run against a host/polygon corpus only; the framework corpus stays on its own framework rules. **Revision (variant A):** the framework corpus IS allowed as read-only *source material* for the polygon copy (snapshot at a fixed pin, staging outside the live tree, marked non-normative); live framework trees (`council-dev/draft/`, `council-dev/docs/`, `../council/`) still never participate and are never migrated (recorded in `docassist/MIGRATION.md` Phase 5)
- [x] Test polygon: copy of the real corpus plus stress cases — snapshot of `council-dev/docs/spec/` at pin `f5cce93` (v3-dev, byte-identical git-archive extraction, 32 files) + 6 stress docs (deep tree w/ live refs, malformed dfn marks, dangling refs, oversized element, split candidate, merge pair) in `sessions/sess-docassist-pilot/polygon/` (gitignored, NON-NORMATIVE.md marker, docassist 0.1.0 from wheel in clean venv); provenance + audit runs in `sessions/sess-docassist-pilot/migration-log.jsonl` (pre-migration state: 409 MISSING_ID / 409 MISSING_ANNOTATION / 3 DEPTH_VIOLATION live-spec findings; stress cases add MALFORMED_MARKER×2, DANGLING_REFERENCE×2, TERM_WITHOUT_ENTRY×3 — all detected)
- [x] Baseline measurement and pilot thresholds (concept §11) — **measured 2026-12-16** (`sessions/sess-docassist-pilot/BASELINE.md` + JSONs): read arm 8/8 correct, R7 whole-corpus audit 5.3× byte win (280KB→52KB), single-doc reads 5× LOSE until envelope compacting lands (defect-candidate #4); edit arm both pass — operator review surface 61–67 B/task vs whole-file diff, DANGLING 2→0 verified. Threshold proposal reviewed by operator → pilot declared NOT PASSED (see next row)
- [ ] Pilot verdict: **NOT PASSED снят оператором 2026-12-16** — passed axes: correctness 8/8, review cost (61–67 B), audit/structural (R7 5.3×), scale; FAILED single-doc read (~4.5×) and structural (1.8×) **отозваны как артефакт нереалистичных задач** (operator decision, verbatim: «Оставляем один вывод — нужно пересмотреть пилот, оставить там реальные сценарии работы»): protocol charged full-corpus `list` per task, but a real agent routes via AGENTS.md/manifest → file header `@id` → in-prose ID links; `list` is only legitimate at cold start and whole-corpus questions. The `sess-docassist-readcost` consilium (root-cause analysis: audit array = 42 KB of 49 KB compact list) was dissolved by the operator as mis-scoped; its D-RC-1…7 proposals are unadopted candidates (records deleted 2026-12-16, launch-prompt retained). Superseded by pilot v2: launch prompt `sessions/sess-docassist-pilot2/launch-prompt.md` (task classes: known-route, link-follow, cold-start, corpus-wide; both-arm charging rules; thresholds set only AFTER re-measure; DA-2 closed as precondition); formal §12 verdict only after the new measurement
- [x] Pilot v2 protocol approved (`sessions/sess-docassist-pilot2/consensus-doc.md`, 2026-12-16, resolved: 6 roles): operator replied «одобряю 1–9, принять, подтверждаю» — D-P2-1…9 approved; BLG-sess-doc-1 promoted to backlog; report-language norm (Russian, terms in parens) confirmed. Outstanding operator calls at kickoff: router-constant variant (D-P2-4 a/b; recommended b-exclude), K1 open-docid shortcut, live dual-agent correctness run, scale-probe timing (recommended second step)
- [ ] Pilot v2 re-measure (after approve) — see task below; formal §12 verdict only after it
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

## Task: Fix defect DA-1 — `prepare`/`apply` crash on non-integer `@version`

Found by the pilot 2026-12-16 (`sessions/sess-docassist-pilot/BASELINE.md` §Findings, defect 1): a document whose metadata carries a non-integer `@version` (e.g. semver `2.2.0`) crashes `prepare` with a bare `ValueError` at `docassist/write.py:441` (`int(current_version) + 1`) instead of returning a refusal envelope. D-S3-4/A defines `@version` as an integer counter; the parser (`metadata.py`) never validates it.

Plan:
1. Decide refusal semantics with operator: which code (`PARSE_ERROR` on the metadata line vs a new code) and whether the check belongs in `metadata.py` field validation (parse-time, all commands see it) or at the write-path bump site only — recommended: parse-time validation, malformed counter = malformed metadata line
2. Tests first (TDD): reproduce crash → expect refusal envelope; non-integer/empty/whitespace/negative `@version` cases; reads (`list`/`outline`/`open`) behavior on a doc with bad counter consistent with the chosen layer
3. Implement; keep 479+ tests green; update prose contracts touched (README/SKILL.md refusal tables) if a new code is introduced

## Task: Fix defect DA-2 — multi-document changelog-stamp false `INCONSISTENT`

Found by the pilot 2026-12-16 (`BASELINE.md` defect 2): the S3c integrity check (`docassist/read.py:183` `_changelog_head_is_consistent`) compares a document's `@changelog: applied <intent_id>` stamp against the changelog HEAD record ONLY. After a second apply to any document in the same corpus, earlier stamped documents no longer match the head and every read refuses `INCONSISTENT` (reproduced: two applies → `list` refuses). Crash-recovery semantics are correct for one document; ordinary multi-document corpora break.

Plan:
1. Design decision with operator (pick one): (a) compare against the last N head records (window), (b) scan all changelog records for `intent <id>` (exact, cost: read whole changelog per check), (c) stamp stores enough to locate its own record (e.g. digest) and the check looks up by that key — recommended (c) as it preserves the crash-recovery contract per document rather than by position
2. Tests first (TDD): two documents applied sequentially in one corpus → all reads ok; crash-state per document still heals (`changelog-completed`); regression test for the original single-document crash recovery must stay green
3. Implement in `read.py` (and `write.py` heal arm if the stamp format changes); no shipped corpora to migrate (confirm with operator)
4. Re-run the pilot multi-doc scenario (`sessions/sess-docassist-pilot/measure_edit.py`) as acceptance; keep 479+ tests green; update S3c prose contract (spec `documenter-service` audit contract + INSTALL/README refusal descriptions) in the same changeset

## Task: Fix defect DA-3 — polygon-governed contaminated by the prior edit arm

Found by the pilot2 consilium 2026-12-16 (`sessions/sess-docassist-pilot2/review-reliability-p2.md` [critical] + `review-operations-p2.md` [high], corroborated by orchestrator grep): the controlled tree `sessions/sess-docassist-pilot/polygon-governed/` carries post-pilot residue — `@version: 1 | @changelog: applied pilot-E2-clean` on `stress/defects.md` line 2, the matching intent record in `CHANGELOGS/framework.md`, and a live `.docassist/index.json`. Re-measuring reads on this tree inherits post-edit state; once DA-2 is unfixed, any further apply flips every read to `INCONSISTENT` (reproducible). Fix is procedural, not code (pin `f5cce93` is never recreated): each series runs on a fresh byte-identical copy extracted into a new directory; original stays frozen; `.docassist/` removed in the copy before the series.

Plan:
1. Mark `polygon-governed/` read-only / frozen for measurement; document that reads run only on a fresh copy from pin `f5cce93` (extraction-to-new-dir ≠ recreating the pin — cleared in D-P2-6)
2. Bake pre/post hash passport + `.docassist/` removal into `measure_read2.py` preconditions (refuse-to-start on mismatch)
3. No product-code change; acceptance = re-measure run reports clean precondition snapshot

## Task: Pilot v2 re-measure (read axis)

Blocked on: DA-2 closed (hard precondition; else only the read arm runs on a clean copy with no applies, edit arm deferred — D-P2-6, operator approved 2026-12-16); DA-1 desirable. Protocol owner: `consensus-doc.md` D-P2-* (approved, not restated here).

Plan:
1. Operator approve/refuse each D-P2 decision; record router-constant variant (D-P2-4 a/b) and open-question calls (§6: `open`-docid K1 shortcut, live dual-agent correctness run, ~200-file scale probe, report language)
2. Freeze gold anchors (≥2 per class К1–К4: prompt + file + element-id + verbatim quote + expected audit codes) into the consensus before the run; hash the frozen set (D-P2-2)
3. Write `measure_read2.py` + runbook in `sessions/sess-docassist-pilot2/` (reuse `measure_read.py` harness; drop per-task `list` charge; fail-closed anchor precheck, determinism precheck, append-only results.jsonl, versioned JSON schema — D-P2-8); prose contracts (README/worker SKILL) synchronized in the same changeset if the call contract moves
4. Run both arms on fresh copies from pin `f5cce93` (DA-3 procedure); record hashes/tool version
5. Propose thresholds to operator as a separate post-run step (no pass/fail column in the script); threshold change only via a new session (D-P2-7)
6. Formal §12 verdict bound to the new protocol; old baseline reported as historical conservative bound only (D-P2-9)

## Archived
