## BLG-sess-doc-1
- summary: протокол вызова docassist и его документация правятся только вместе
- origin: sess-docassist-pilot2/orchestrator
- related_subjects: SUBJ-002, SUBJ-008
- severity: medium
- impact: расхождение prose-контракта с кодом = дефект документации
- status: resolved
- annotation: resolved 2026-12-19 — prose-contract gap closed: host Documentation Worker skill (.agents/skills/documentation/SKILL.md, council-dev, v3.0.2→3.1.0) дополнен секцией «Docassist write path (operator disposition (a), AGENTS.md §2)» — выбор маршрута (prepare/apply vs прямые правки), карточный гейт ≤30 ops + санкционирование op kinds на пачку, annotation obligations, corpus-changelog = implementation artifact не manifest, инварианты без изменений; текст синхронизирован с фактическим поведением CLI 0.1.3 (prepare --intent / apply --intent --digest, верифицировано e2e 2026-12-19); операторское approve карты в чате 2026-12-19
- justification_hash: sha256:0bea96c428d9df596a821fb0f05a3685cb5d95b8ea654c162c3155f1c003e1e5

## BLG-sessmeta-1
- summary: достройка корпусов метаданными элементов идёт инкрементально, без bulk-окна
- origin: sess-meta-principles/operations
- related_subjects: SUBJ-001
- severity: medium
- impact: bulk-окно обходит цикл одобрения и контроль аудита коммита
- status: resolved
- annotation: resolved 2026-12-21 — tooling deliverable complete: element-metadata advisory detector in .council/tools/check_all.py (commit cab5c7b, 2026-12-17); read-only status report 2026-12-21: 0 of 60 level-2 headings across the six corpus documents carry a minimal metadata block, findings stable at 60 since detector introduction (at rest, no work-down); incremental corpus completion deferred to the ordinary approval cycle — the detector remains an informational, never-gating advisory; promoted by operator 2026-12-17 (candidate O, sess-meta-principles §5)
- justification_hash: sha256:b594722fb4742d1f2bf6a7147f8ed225aee9c9f4a8b496e809a60cdd99655c2c



## BLG-sess-docassist-pilot-1
- summary: file-level class_map entries unsatisfiable: classify.py matches only strict directory prefixes
- origin: sess-docassist-pilot/orchestrator
- related_subjects: SUBJ-002
- severity: high
- impact: selective governance on a mixed tree inexpressible (KC-1 blocking for live-corpus migration); README/docstring promise longest-prefix match — prose-contract divergence with code (classify.py:56)
- status: resolved
- annotation: resolved 2026-12-18 — code aligned to promised longest-prefix semantics: classify_path also matches a prefix equal to the document path (segment-aligned, file-level entries legal); prose contracts (classify/read docstrings, INSTALL.md, worker SKILL.md) synced; tests test_class_map.py file-level cases
- justification_hash: sha256:594a6886e0f8cdd603f0fbc35d0b895cd2bbae711495f8b15b7999b3a049f28c

## BLG-sess-docassist-pilot-2
- summary: overlap gate refuses parent+descendant replace_annotation in one intent (subtree-span line ranges)
- origin: sess-docassist-pilot/orchestrator
- related_subjects: SUBJ-002
- severity: medium
- impact: bulk annotation of a whole element tree requires depth-layered intents (~3x intent count plus per-layer base_version rebase); whole-tree authoring cost inflated for migration
- status: resolved
- annotation: resolved 2026-12-18 — overlap guard compares per-op ACTUAL touch intervals (annotation→metadata line, rename→heading line, body→body block, delete→full span, doc-annotation→doc metadata line, positional exempt) instead of subtree spans; parent+descendant edits coexist in one intent, genuinely same-lines conflicts (two annotations on one element, delete ancestor + inner edit) still INCONSISTENT naming both ops; tests-first TestParentDescendantSingleIntent in test_apply.py (6 cases, anti-reversed-TDD red→green, TestOverlappingOpsInconsistent unchanged), prose contracts synced (write.py docstrings, docassist/README.md, worker SKILL.md); full suite 724 passed
- justification_hash: sha256:26bfca917fc3f935cdc0c0b4ea874335f3ad2f944414c2d37ad7a499844726f9

## BLG-sess-docassist-pilot-3
- summary: doc-level replace_annotation does not bump @version yet its changelog record claims v{n}->v{n+1}
- origin: sess-docassist-pilot/orchestrator
- related_subjects: SUBJ-002
- severity: medium
- impact: changelog (the commit-audit artifact of record) carries transitions that never occurred; doc-annotation bump semantics undefined — either bump or exempt-and-fix the record
- status: resolved
- annotation: resolved 2026-12-18 — operator chose BUMP semantics: doc-targeted replace_annotation folds its annotation into the D-S3-4/A document-metadata rebuild (one metadata line: annotation + @version n+1 + @changelog stamp; record truthful); tests-first TestApplyDocLevelAnnotation in test_apply.py, prose contracts synced (write.py docstrings, docassist/README.md, worker SKILL.md); full suite 718 passed
- justification_hash: sha256:423654de3a959680317d29f8b698dfc9747b1800a90e466f516620e0b52e170c

## BLG-sess-docassist-pilot-4
- summary: insert_after/mint render empty metadata fields (blank H2 heading plus '@annotation:' with no value) into the corpus
- origin: sess-docassist-pilot/orchestrator
- related_subjects: SUBJ-002
- severity: high
- impact: docassist's own apply output carries PARSE_ERROR findings with severity error and the minted ids then refuse ID_UNRESOLVED on reads; prepare/apply pass the op silently — write path produces a state its own read path cannot parse (P1 before any live migration); fix direction: omit absent optional fields when rendering, or require them
- status: resolved
- annotation: resolved 2026-12-18 — two-sided fix: (1) insert_after's label is now schema-required and blank labels are refused (_REQUIRED_BY_KIND gained label; validate_intent adds a non-blank check for required string fields, so a whitespace label no longer renders an empty heading); (2) the mint/insert_after render site emits ONLY @id when annotation is absent, never '@annotation: ' with an empty value (annotation stays OPTIONAL — absent is the legal annotation-less incremental-corpus state). intent-template gained the insert_after label placeholder so skeletons stay schema-valid. tests-first: TestApplyPositionalKinds 3 cases (no-label→MALFORMED_INTENT zero-writes, blank-label refused, label-only apply renders bare <!-- @id: --> + scan_corpus PARSE_ERROR=0 + minted id resolvable); test_intent 2 violation cases + updated valid case; test_s5 KIND_EXTRA_KEYS table synced; prose contracts synced (write.py render-site comment, docassist/README.md generic required-fields line stays true, worker SKILL.md insert_after row); full suite 729 passed
- justification_hash: sha256:6148e2285f389f254b6df5ffafc61d2e8650b47de6b9ca5de043f7ef0d0b4f65

## BLG-sess-docassist-pilot-5
- summary: heal arm arms only in-process: CLI prepare refuses INCONSISTENT over a crash tree so the fix-arm digest is not obtainable via CLI
- origin: sess-docassist-pilot/orchestrator
- related_subjects: SUBJ-002
- severity: medium
- impact: the INCONSISTENT envelope's own recovery line (re-apply the same intent and digest) is not executable end-to-end via the CLI; crash recovery requires in-process prepare() to re-attest the op hash — MIGRATION Phase-3 prose must state this explicitly
- status: resolved
- annotation: resolved 2026-12-19 — minimal CLI pass-through (candidate mechanism, Maximum simplicity): _prepare_envelope now passes changelog=args.changelog verbatim (the library already resolves the identical <root>/CHANGELOGS/<corpus>.md default via _default_changelog_path when None), so the absent-flag default CLI flow arrives as changelog=None and arms the existing in-process heal arm; an explicit --changelog keeps the strict integrity refusal (operator-specified history stays a checked path); no new flags/subcommands; apply-side fix branch unchanged. tests-first: new tests/test_cli_heal_recovery.py (crash tree + default prepare returns ok=true healed report and the subprocess digest completes via apply fix=changelog-completed, tree byte-stable; explicit --changelog at the default location still INCONSISTENT; foreign intent still refuses; healthy-tree guard) + TestCrashRecoveryE2E step 4 inverted from the defect-asserting exit-1 pre-check to the healed exit-0 report (obsolete in-process current_tree_digest helper deleted); prose contracts synced same changeset (cli.py module docstring S3a + _prepare_envelope docstring + --changelog help, write.py prepare docstring/integrity-gate and S6 create-arm comments/_prepare_create_fix_arm_env docstring — comment-only, AST-proven, docassist/MIGRATION.md F-010 note rewritten, docassist-worker SKILL.md INCONSISTENT row now names the CLI recovery action); full suite 733 passed
- justification_hash: sha256:a92ea2c1ef97d07f1e72bde8cc78deebf67299509039fa31c1ba9d846637039c
