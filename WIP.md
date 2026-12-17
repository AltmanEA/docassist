# Work in Progress

## Documenter interface implementation (sess-docassist-api §2, operator go-ahead 2026-12-17)

1. [x] S0 — confirm Implementation Worker subagent model = neuraldeep_xl/qwen3.6-unlim-xl; register this task
2. [x] S1 — delivery/format contract (§2.4): compact stdout default (audit[] out of default path), recovery field in every refusal, mechanical `hint: "try 'resolve --id'"` in ID_UNRESOLVED, class-map merge semantics
3. [x] S2 — profile-file (root config: root/corpus/class-map defaults) with merge-with-explicit-flags semantics
4. [x] S3 — read-axis `list` flags (§2.1 C5): documents[] without audit[] by default, `--codes`, `--audit-summary`, `--fields`; `terms --summary-only` (C7)
5. [ ] S4 — read-axis new surface: `search "<phrase>" [--match body|label|all]` (C3), `open --path REL` (C2), `resolve --with-body` (C4)
6. [ ] S5 — writer-axis `intent-template --op <kind> --target <E-id>` read-only command (W1), replacing the Python recipe in worker SKILL
7. [ ] S6 — writer-axis `create_document` op-kind inside prepare/apply contour (§3) + precondition-semantics paragraph (skill + README)
8. [ ] S7 — command→layer ownership table (§2.5 / A3) in both tool READMEs + final prose-contract sweep; archive this task

Archived task history: see `WIP-ARCHIVE.md` (repository root, implementation file; AGENTS.md §1.9 — moved out of the trailing `## Archived` section on 2026-12-17 when the archive exceeded ~50 entries).
