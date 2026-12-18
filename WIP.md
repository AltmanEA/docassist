# Work in Progress

Archived task history: see `WIP-ARCHIVE.md` (repository root, implementation file; AGENTS.md §1.9 — moved out of the trailing `## Archived` section on 2026-12-17 when the archive exceeded ~50 entries).

## Archived

2026-12-18: BLG-sess-docassist-pilot-2 — overlap gate now compares per-op touch intervals (annotation→metadata line, rename→heading, body→body block, delete→full span, doc-annotation→doc metadata line, positional exempt) instead of subtree spans, so parent+descendant replace_annotation coexist in one intent while same-lines conflicts stay INCONSISTENT naming both ops (tests-first TestParentDescendantSingleIntent in test_apply.py, TestOverlappingOpsInconsistent unchanged; prose contracts synced: write.py docstrings, docassist/README.md, docassist-worker SKILL.md; full suite 724 passed)
2026-12-18: BLG-sess-docassist-pilot-3 — doc-level replace_annotation now bumps @version (operator chose BUMP semantics: the annotation folds into the D-S3-4/A document-metadata rebuild → one metadata line carrying annotation + @version n+1 + @changelog stamp, so the changelog v{n}->v{n+1} record is truthful; defect had serialized a second metadata line the first-line-only parser never read; tests-first TestApplyDocLevelAnnotation in test_apply.py, prose contracts synced: write.py docstrings, docassist/README.md, docassist-worker SKILL.md; full suite 718 passed)
2026-12-18: BLG-sess-docassist-pilot-1 — classify_path longest-prefix fix (file-level class_map entries now match the document path itself, segment-aligned; tests-first, prose contracts synced: classify.py/read.py docstrings, INSTALL.md, docassist-worker SKILL.md; full suite 716 passed)
2026-12-17: BLG-sessmeta-1 tooling step — element-metadata advisory detector in check_all.py (tests + rule group + README prose-contract sync; medium ceiling, dual-tree, never-gating; 60 informational findings on live corpus, no bulk corpus completion)
