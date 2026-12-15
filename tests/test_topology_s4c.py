"""Unit tests for ``docassist.topology`` — slice S4c: document split and merge.

Contract under test (target-task-s4c.md §Semantics, §Gate order, §Writes,
§Envelope):

    split_document(root, corpus, doc_id, plan_path, *,
                   changelog=None) -> dict
    merge_documents(root, corpus, into_id, from_ids, *,
                    changelog=None) -> dict

SPLIT fixtures: one document with three L1 sections (EX/EY/EZ bodies distinct,
each exactly two lines) plus intro text between H1 and the first L1.

(a) HAPPY 3-WAY SPLIT: each new file contains its planned L1 section
    byte-identically; every new H1 metadata line carries a valid-format minted
    ``@id`` and ``@replaces: <OLD>``; the three new ids are pairwise distinct;
    the old file is gone; the changelog carries EXACTLY ONE line starting
    ``- split <OLD> ``; envelope ok=true names the old id and all three new
    ids; ``changed_paths`` lists the three new rel paths + the changelog rel
    (+ the cache rel when a cache existed); intro blocks land in the FIRST
    planned document only.

(b) RESOLVE AFTER SPLIT mirrors the S2 multi-claimant answer
    (tests/test_split_merge.py::TestSplitAmbiguousClaimants): resolve(OLD) ->
    ok=false, code AMBIGUOUS, candidates sorted by (path, line), keys exactly
    {path, line, kind, label}; no silent choice.

(c) MALFORMED_PLAN MATRIX (each refusal leaves the root tree hash-identical):
    L1 unassigned; L1 double-assigned; unknown E-id; single document in the
    plan; duplicate destination paths; path escaping the root; missing plan
    file; non-JSON plan body.

(d) MOVE_COLLISION: a planned destination path occupied by an existing file.

(e) ID_UNRESOLVED family: missing doc id; an L1 element id passed as doc_id.

(f) CRASH CONVERGE: forged half states converge to exactly one record and the
    converged tree (old-file-alive / record-missing; full completion kept).

MERGE fixtures: survivor doc (@version: 2) + two absorbed docs (one and two
L1s); a second fixture where the survivor already replaces one absorbed id
(dedup check) and another where it carries NO version at all ("0" -> "1").

(g) HAPPY MERGE: survivor keeps @id and its bytes above the appended region;
    absorbed L1 sections appended byte-identically IN FLAG ORDER; absorbed
    files gone; survivor @replaces gains both absorbed ids deduplicated;
    @version bumped per D-S3-4 grammar (absent counts "0"); EXACTLY ONE line
    starting ``- merge <KEEP> ``; envelope names survivor + absorbed; changed_
    paths complete (absorbed doc rels, changelog rel, cache rel when present).

(h) REFUSALS WRITE NOTHING: --into missing / --from missing -> ID_UNRESOLVED;
    --from == --into -> ID_UNRESOLVED (caller directive §8 pins this code over
    MALFORMED); duplicate --from ids -> MALFORMED_PLAN (caller error, pinned).

(i) CRASH CONVERGE MERGE: record lost while the survivor already carries the
    appended sections -> re-run appends ONLY the record; survivor bytes stay
    UNCHANGED (no double-append); exactly one record.

Caches: absent caches are never created; an existing cache is refreshed and
its rel joins ``changed_paths`` (cache built via reindex in a dedicated test).

Import resolves only after slice S4c lands — red until then (expected baseline
failure). Salts 51..79 keep these fixtures disjoint from every older suite;
the fail-fast assert guards pairwise uniqueness of ALL constants. Pattern:
tests/test_move_s4b.py (two-temp-dir hygiene) and tests/test_apply.py
(minimal corpus builder). Nothing private is asserted: record checks are
black-box on changelog FILE content.
"""

import hashlib
import json
import os
import re
import tempfile
import unittest

from docassist.metadata import ID_RE


def mk_id(prefix: str, salt: int) -> str:
    """Deterministic, alphabet-checked D1-A token: prefix + 10 valid chars."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # excludes I, L, O, U
    body = "".join(alphabet[(salt * (i + 3) + i * 11) % len(alphabet)] for i in range(10))
    token = prefix + body
    assert ID_RE.match(token), f"fixture id generation broke: {token!r}"
    return token


# -- Fixture identifiers -------------------------------------------------------
# Salts 51..79, disjoint from every older suite (which stays green unmodified
# in the same run); the guard below enforces pairwise uniqueness at import.

OLD_DOC_ID = mk_id("D-", 51)       # the document being split (D-OLD)
EX_L1_ID = mk_id("E-", 52)         # first L1 section of OLD_DOC_ID
EY_L1_ID = mk_id("E-", 53)         # second L1 section
EZ_L1_ID = mk_id("E-", 54)         # third L1 section
NESTED_L2_ID = mk_id("E-", 55)     # L2 nested under Section Z (travels with it)
GHOST_E_ID = mk_id("E-", 56)       # well-formed element id that exists nowhere

KEEP_DOC_ID = mk_id("D-", 57)      # merge survivor (D-KEEP)
GONE_A_ID = mk_id("D-", 58)        # first absorbed document
GONE_B_ID = mk_id("D-", 59)        # second absorbed document
SURV_A_L1_ID = mk_id("E-", 60)     # sole L1 of GONE_A_ID
SURV_B1_L1_ID = mk_id("E-", 61)    # first L1 of GONE_B_ID
SURV_B2_L1_ID = mk_id("E-", 62)    # second L1 of GONE_B_ID
KEEP_BASE_L1_ID = mk_id("E-", 63)  # L1 carried by the base survivor doc

DEDUP_DOC_ID = mk_id("D-", 64)     # survivor that ALREADY replaces GONE_A_ID
DEDUP_B_ID = mk_id("D-", 65)       # the other absorbed document (dedup pair)
DEDUP_BASE_L1_ID = mk_id("E-", 66)
DEDUP_GONE_L1_ID = mk_id("E-", 67)
DEDUP_B_L1_ID = mk_id("E-", 68)

NOVER_DOC_ID = mk_id("D-", 69)     # survivor WITHOUT any @version field
NOVER_KEEP_L1_ID = mk_id("E-", 70)
NOVER_GONE_ID = mk_id("D-", 71)
NOVER_GONE_L1_ID = mk_id("E-", 72)

CLI_SPLIT_DOC_ID = mk_id("D-", 73)   # doc split through the CLI fixture
CLI_SPLIT_L1_ID = mk_id("E-", 74)    # its single L1
CLI_MERGE_KEEP_ID = mk_id("D-", 75)  # survivor merged through the CLI fixture
CLI_MERGE_GONE_ID = mk_id("D-", 76)  # absorbed doc of the CLI merge fixture
CLI_MERGE_GONE_L1_ID = mk_id("E-", 77)
DEAD_DOC_ID = mk_id("D-", 79)        # well-formed token resolving nowhere

_ALL_FIXTURE_IDS = (
    OLD_DOC_ID, EX_L1_ID, EY_L1_ID, EZ_L1_ID, NESTED_L2_ID, GHOST_E_ID,
    KEEP_DOC_ID, GONE_A_ID, GONE_B_ID, SURV_A_L1_ID, SURV_B1_L1_ID,
    SURV_B2_L1_ID, KEEP_BASE_L1_ID,
    DEDUP_DOC_ID, DEDUP_B_ID, DEDUP_BASE_L1_ID, DEDUP_GONE_L1_ID,
    DEDUP_B_L1_ID,
    NOVER_DOC_ID, NOVER_KEEP_L1_ID, NOVER_GONE_ID, NOVER_GONE_L1_ID,
    CLI_SPLIT_DOC_ID, CLI_SPLIT_L1_ID, CLI_MERGE_KEEP_ID, CLI_MERGE_GONE_ID,
    CLI_MERGE_GONE_L1_ID, DEAD_DOC_ID,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "topo-spec"

# Digest placeholder pinned ONLY as shape: spec literal "<16hex>". The exact
# digest VALUE is an implementation choice — deliberately not asserted.
DIGEST_HEX_RE = "[0-9a-f]{16}"


# -- Fixture documents ---------------------------------------------------------

OLD_DOC = f"""# Three Way Source
<!-- @id: {OLD_DOC_ID} | @annotation: source document carrying three sections -->

Intro paragraph that must travel into the first planned document.

Second intro paragraph still above the first heading.

## Section X
<!-- @id: {EX_L1_ID} | @annotation: first section body -->

EX body text preserved verbatim.

## Section Y
<!-- @id: {EY_L1_ID} | @annotation: second section body -->

EY body text preserved verbatim.

## Section Z
<!-- @id: {EZ_L1_ID} | @annotation: third section body -->

EZ body text preserved verbatim.

### Nested Detail
<!-- @id: {NESTED_L2_ID} | @annotation: detail staying under section z -->

Nested detail travels together with its parent section.
"""

BASE_SURVIVOR = f"""# Base Survivor Doc
<!-- @id: {KEEP_DOC_ID} | @annotation: survivor absorbing two retired ids | @version: 2 -->

Survivor intro stays untouched above the insertion point.

## Keep Section
<!-- @id: {KEEP_BASE_L1_ID} | @annotation: original survivor section -->

Keep body preserved across the merge.
"""

ABSORBED_A = f"""# Absorbed First Doc
<!-- @id: {GONE_A_ID} | @annotation: first document absorbed by the merge -->

## Gone Section One
<!-- @id: {SURV_A_L1_ID} | @annotation: absorbed first section -->

Body one travels into the survivor verbatim.
"""

ABSORBED_B = f"""# Absorbed Second Doc
<!-- @id: {GONE_B_ID} | @annotation: second document absorbed by the merge -->

## Gone Section B1
<!-- @id: {SURV_B1_L1_ID} | @annotation: absorbed section b1 -->

B1 body travels into the survivor verbatim.

## Gone Section B2
<!-- @id: {SURV_B2_L1_ID} | @annotation: absorbed section b2 -->

B2 body travels into the survivor verbatim.
"""

DEDUP_SURVIVOR = f"""# Dedup Survivor Doc
<!-- @id: {DEDUP_DOC_ID} | @annotation: survivor already replacing one absorbed id | @replaces: {GONE_A_ID} -->

Dedup survivor intro line stays put.

## Dedup Keep Section
<!-- @id: {DEDUP_BASE_L1_ID} | @annotation: local section of the dedup survivor -->

Dedup keep body.
"""

DEDUP_GONE_B = f"""# Dedup Absorbed Doc
<!-- @id: {DEDUP_B_ID} | @annotation: absorbed alongside the already-replaced one -->

## Dedup Gone Section
<!-- @id: {DEDUP_B_L1_ID} | @annotation: absorbed section of the dedup doc -->

Dedup gone body.
"""

NOVER_SURVIVOR = f"""# Noversion Survivor Doc
<!-- @id: {NOVER_DOC_ID} | @annotation: survivor without any version field -->

Noversion survivor intro.

## Noversion Keep Section
<!-- @id: {NOVER_KEEP_L1_ID} | @annotation: local noversion section -->

Noversion keep body.
"""

NOVER_ABSORBED = f"""# Noversion Absorbed Doc
<!-- @id: {NOVER_GONE_ID} | @annotation: absorbed into the noversion survivor -->

## Noversion Gone Section
<!-- @id: {NOVER_GONE_L1_ID} | @annotation: absorbed noversion section -->

Noversion gone body.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def l1_blocks_from_text(text: str) -> dict[str, str]:
    """Map every L1 label of *text* to its block ('## Label\\n...' through EOF/next L1)."""
    lines = text.split("\n")
    heads = [(idx, len(line)) for idx, line in enumerate(lines)
             if line.startswith("## ") and not line.startswith("### ")]
    blocks: dict[str, str] = {}
    for pos, (idx, _level) in enumerate(heads):
        end = len(lines)
        for n_idx, _n_level in heads[pos + 1:]:
            end = n_idx
            break
        label = lines[idx][3:].strip()
        assert label not in blocks, f"duplicate L1 label {label!r}"
        blocks[label] = "\n".join(lines[idx:end]).rstrip("\n") + "\n"
    return blocks


def tree_snapshot(root: str) -> list[tuple[str, str]]:
    """Deterministic (rel_posix_path, sha256-of-content) snapshot of every file."""
    entries: list[tuple[str, str]] = []
    if not os.path.isdir(root):
        return entries
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
            entries.append((rel, digest))
    entries.sort()
    return entries


def record_lines(changelog_path: str, old_id: str, verb: str) -> list[str]:
    """Lines starting ``- <verb> <old_id> `` inside *changelog_path*."""
    if not os.path.isfile(changelog_path):
        return []
    prefix = f"- {verb} {old_id} "
    with open(changelog_path, encoding="utf-8") as fh:
        return [line for line in fh.read().split("\n")
                if line.startswith(prefix)]


class TopologyFixture(unittest.TestCase):
    """Root lives inside tempdir A; the plan/changelog file may live OUTSIDE
    it (tempdir B) so refusals can be proven to touch NEITHER tree."""

    def setUp(self):
        self._tmp_a = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_a.cleanup)
        self._tmp_b = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_b.cleanup)
        self.root = os.path.join(self._tmp_a.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.plan_dir = os.path.join(self._tmp_b.name, "plans")
        os.makedirs(self.plan_dir, exist_ok=True)
        self.old_rel = "docs/three-way.md"
        write(os.path.join(self.root, *self.old_rel.split("/")), OLD_DOC)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def survivor_path(self) -> str:
        # Orchestrator fixture fix (S4c): shared by the merge classes.
        return os.path.join(self.root, "docs", "base-survivor.md")

    def old_path(self) -> str:
        return os.path.join(self.root, *self.old_rel.split("/"))

    def changelog_path(self) -> str:
        return os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")

    def plan_path(self, documents, name: str = "plan.json"):
        """Write a plan JSON object outside the corpus root; return its path."""
        path = os.path.join(self.plan_dir, name)
        write(path, json.dumps({"documents": documents}))
        return path

    def call_split(self, **overrides):
        """Invoke the S4c split contract entry point with keyword arguments.

        Orchestrator fixture fix (S4c): the happy-plan default must be
        materialized LAZILY — evaluating it eagerly wrote plan.json before
        applying overrides, silently replacing the test's own bad plan when
        it used the same default filename (and leaving a stray file that
        tripped the nothing-written tree snapshots).
        """
        from docassist.topology import split_document

        kwargs = dict(
            root=self.root,
            corpus=CORPUS,
            doc_id=OLD_DOC_ID,
        )
        if "plan_path" not in overrides:
            kwargs["plan_path"] = self.happy_plan_path()
        kwargs.update(overrides)
        return split_document(**kwargs)

    def happy_plan_path(self):
        return self.plan_path([
            {"path": "out/ex.md", "title": "X Part", "l1_ids": [EX_L1_ID]},
            {"path": "out/ey.md", "title": "Y Part", "l1_ids": [EY_L1_ID]},
            {"path": "out/ez.md", "title": "Z Part", "l1_ids": [EZ_L1_ID]},
        ])

    def call_merge(self, **overrides):
        """Invoke the S4c merge contract entry point with keyword arguments."""
        from docassist.topology import merge_documents

        kwargs = dict(
            root=self.root,
            corpus=CORPUS,
            into_id=KEEP_DOC_ID,
            from_ids=[GONE_A_ID, GONE_B_ID],
        )
        kwargs.update(overrides)
        return merge_documents(**kwargs)

    def build_cache_at(self, root: str) -> None:
        """Materialise ``<root>/.docassist/index.json`` via the public helper."""
        from docassist.read import reindex

        result = reindex(root, CORPUS)
        self.assertTrue(result["ok"], f"reindex fixture failed for {root}: {result}")

    def assert_error(self, env, code: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())

    def doc_meta_line(self, rel_path: str) -> str:
        """The metadata comment line directly below the H1 of a file under root."""
        full = os.path.join(self.root, *rel_path.split("/"))
        lines = read(full).split("\n")
        self.assertTrue(lines[0].startswith("# "), f"missing H1 in {rel_path}")
        meta = lines[1]
        self.assertTrue(meta.strip().startswith("<!--"),
                        f"missing metadata line in {rel_path}: {meta!r}")
        return meta

    def l1_blocks_by_label(self, rel_path: str) -> dict[str, str]:
        """Map every L1 label of a file to its block text ('## Label\\n...').

        Blocks span from the heading to just before the next heading of equal
        or shallower level — mirroring the two-level tree model's spans.
        """
        full = os.path.join(self.root, *rel_path.split("/"))
        return l1_blocks_from_text(read(full))


class TestSplitHappyPath(TopologyFixture):
    def test_three_way_split_preserves_l1_bytes_and_reports_every_new_id(self):
        expected_changed = {"out/ex.md", "out/ey.md", "out/ez.md",
                            f"CHANGELOGS/{CORPUS}.md", self.old_rel}

        env = self.call_split()
        self.assertTrue(env["ok"], env)

        # Old file gone; three fresh files exist.
        self.assertFalse(os.path.exists(self.old_path()))
        new_rels = ("out/ex.md", "out/ey.md", "out/ez.md")
        for rel in new_rels:
            self.assertTrue(os.path.isfile(os.path.join(self.root, *rel.split("/"))),
                            f"missing split output {rel}")

        # Each L1 section arrives BYTE-IDENTICALLY under its own new file.
        src_blocks = l1_blocks_from_text(OLD_DOC)
        for rel, label in (("out/ex.md", "Section X"),
                           ("out/ey.md", "Section Y"),
                           ("out/ez.md", "Section Z")):
            blocks = self.l1_blocks_by_label(rel)
            self.assertIn(label, blocks, f"{rel} lacks {label!r}: {blocks}")
            self.assertEqual(blocks[label], src_blocks[label],
                             f"{rel} section {label!r} differs from the source block")

        # New H1 metadata lines: valid minted @id + @replaces naming OLD.
        new_ids = []
        for rel in new_rels:
            meta = self.doc_meta_line(rel)
            m = re.search(r"@id:\s*(\S+)\s*\|", meta)
            self.assertIsNotNone(m, f"{rel} metadata lacks @id: {meta!r}")
            new_id = m.group(1).rstrip("|").strip()
            self.assertTrue(ID_RE.match(new_id), f"minted id invalid format: {new_id!r}")
            r_match = re.search(r"@replaces:\s*(.*?)\s*-->", meta)
            self.assertIsNotNone(r_match, f"{rel} metadata lacks @replaces: {meta!r}")
            replaces = [t.strip() for t in r_match.group(1).split(",")]
            self.assertEqual(replaces, [OLD_DOC_ID],
                             f"{rel} @replaces must name exactly the old doc: {meta!r}")
            new_ids.append(new_id)

        # Three pairwise-distinct minted ids.
        self.assertEqual(len(set(new_ids)), 3, f"duplicate new ids: {new_ids}")

        # Intro blocks appear in the FIRST planned document only.
        first_text = read(os.path.join(self.root, *new_rels[0].split("/")))
        self.assertIn("Intro paragraph that must travel into the first "
                      "planned document.", first_text)
        self.assertIn("Second intro paragraph still above the first heading.",
                      first_text)
        for rel in new_rels[1:]:
            text = read(os.path.join(self.root, *rel.split("/")))
            self.assertNotIn("Intro paragraph that must travel into the first",
                             text, f"intro leaked into {rel}")
            self.assertNotIn("Second intro paragraph still above the first",
                             text, f"intro leaked into {rel}")

        # Changelog: EXACTLY ONE line starting "- split <OLD> ", digest-shaped.
        records = record_lines(self.changelog_path(), OLD_DOC_ID, "split")
        self.assertEqual(len(records), 1, f"split records: {records}")
        pattern = rf"^- split {OLD_DOC_ID} digest ({DIGEST_HEX_RE}) doc (\S+) elements (\S+): .+$"
        match = re.match(pattern, records[0])
        self.assertIsNotNone(match, f"record shape wrong: {records[0]!r}")
        listed = [tok for tok in match.group(3).replace(",", " ").split()
                  if tok != "none"]
        self.assertEqual(sorted(listed), sorted([OLD_DOC_ID] + new_ids),
                         f"elements field must name old + new ids: {match.group(3)!r}")

        # Envelope names the old id and every new id somewhere in serialised form.
        blob = json.dumps(env, sort_keys=True)
        for ident in [OLD_DOC_ID] + new_ids:
            self.assertIn(ident, blob, f"envelope does not name {ident}: {env}")

        # changed_paths: plain list of rel paths covering everything written.
        changed = set(env["changed_paths"])
        self.assertEqual(expected_changed - changed, set(),
                         f"changed_paths misses parts of the manifest: {sorted(expected_changed)}")
        self.assertNotIn(".docassist/index.json", changed,
                          "cache rel must NOT appear when no cache existed")

    def test_existing_cache_is_refreshed_and_listed_in_changed_paths(self):
        self.build_cache_at(self.root)
        env = self.call_split()
        self.assertTrue(env["ok"], env)
        changed = set(env["changed_paths"])
        self.assertIn(".docassist/index.json", changed,
                      f"refreshed cache rel missing from changed_paths: {sorted(changed)}")
        expected_changed = {"out/ex.md", "out/ey.md", "out/ez.md",
                            f"CHANGELOGS/{CORPUS}.md", self.old_rel,
                            ".docassist/index.json"}
        self.assertEqual(expected_changed - changed, set(),
                         f"changed_paths incomplete with cache: {sorted(changed)}")
        # Cache was rebuilt against the POST-split tree (fresh: stale-free).
        from docassist.index import check_cache

        verdict = check_cache(self.root, CORPUS)
        self.assertTrue(verdict.present and verdict.matches,
                        f"cache must be refreshed post-split: {verdict}")

    def test_absent_cache_is_never_created(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))
        env = self.call_split()
        self.assertTrue(env["ok"], env)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")),
                          "split must never create the index cache")
        self.assertNotIn(".docassist/index.json",
                          set(env.get("changed_paths", [])))

    def test_resolve_of_old_id_after_split_is_ambiguous_with_all_candidates(self):
        env = self.call_split()
        self.assertTrue(env["ok"], env)

        from docassist import resolve

        res = resolve(self.root, CORPUS, OLD_DOC_ID, class_map=(), corpus_roots=())
        # Mirrors tests/test_split_merge.py::TestSplitAmbiguousClaimants —
        # the S2 multi-claimant SPLIT-family answer, never a silent choice.
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "AMBIGUOUS")
        candidates = res["error"]["candidates"]
        self.assertEqual(len(candidates), 3,
                          f"all three successors must be candidates: {candidates}")
        pairs = [(c["path"], c["line"]) for c in candidates]
        self.assertEqual(pairs, sorted(pairs),
                          f"candidates must be sorted by (path, line): {pairs}")
        for cand in candidates:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})
            self.assertEqual(cand["kind"], "document",
                              f"split alias candidate must be a DOCUMENT: {cand}")


class TestSplitMalformedPlanMatrix(TopologyFixture):
    """Every refusal leaves BOTH trees byte-identical (full-tree hash compare)."""

    def refuse_and_check_nothing_written(self, **overrides):
        before_root = tree_snapshot(self.root)
        before_plans = tree_snapshot(self.plan_dir)
        env = self.call_split(**overrides)
        self.assert_error(env, "MALFORMED_PLAN")
        self.assertEqual(tree_snapshot(self.root), before_root,
                          "refusal mutated the corpus tree")
        self.assertEqual(tree_snapshot(self.plan_dir), before_plans,
                          "refusal touched the plan side")
        return env

    def test_unassigned_l1_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(doc_id=OLD_DOC_ID, plan_path=self.plan_path([
            {"path": "out/ex.md", "title": "X Part", "l1_ids": [EX_L1_ID]},
            {"path": "out/ey.md", "title": "Y Part", "l1_ids": [EY_L1_ID]},
        ]))

    def test_double_assigned_l1_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(plan_path=self.plan_path([
            {"path": "out/ex.md", "title": "X Part", "l1_ids": [EX_L1_ID, EY_L1_ID]},
            {"path": "out/ey.md", "title": "Y Part", "l1_ids": [EY_L1_ID]},
        ]))

    def test_unknown_element_id_in_plan_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(plan_path=self.plan_path([
            {"path": "out/ex.md", "title": "X Part", "l1_ids": [GHOST_E_ID]},
            {"path": "out/ey.md", "title": "Y Part", "l1_ids": [EY_L1_ID, EZ_L1_ID]},
        ]))

    def test_single_document_plan_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(plan_path=self.plan_path([
            {"path": "out/only.md", "title": "Everything",
             "l1_ids": [EX_L1_ID, EY_L1_ID, EZ_L1_ID]},
        ]))

    def test_duplicate_destination_paths_are_malformed_plan(self):
        self.refuse_and_check_nothing_written(plan_path=self.plan_path([
            {"path": "out/same.md", "title": "X Part", "l1_ids": [EX_L1_ID]},
            {"path": "out/same.md", "title": "Y Part", "l1_ids": [EY_L1_ID, EZ_L1_ID]},
        ]))

    def test_escaping_destination_path_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(plan_path=self.plan_path([
            {"path": "../escaped.md", "title": "Escapee", "l1_ids": [EX_L1_ID]},
            {"path": "out/stay.md", "title": "Stayer", "l1_ids": [EY_L1_ID, EZ_L1_ID]},
        ]))

    def test_missing_plan_file_is_malformed_plan(self):
        self.refuse_and_check_nothing_written(
            plan_path=os.path.join(self.plan_dir, "no-such-plan.json"))

    def test_non_json_plan_body_is_malformed_plan(self):
        bad = os.path.join(self.plan_dir, "broken.json")
        write(bad, "{not valid json at all")
        before_root = tree_snapshot(self.root)
        before_plans = tree_snapshot(self.plan_dir)
        env = self.call_split(plan_path=bad)
        self.assert_error(env, "MALFORMED_PLAN")
        self.assertEqual(tree_snapshot(self.root), before_root)
        self.assertEqual(tree_snapshot(self.plan_dir), before_plans)

    def test_plan_file_outside_root_is_untouched_by_a_successful_split(self):
        # The plan lives OUTSIDE the corpus root (tempdir B); a successful
        # split must leave it byte-identical — only the corpus changes.
        plan_path = self.happy_plan_path()
        before_plans = tree_snapshot(self.plan_dir)
        env = self.call_split(plan_path=plan_path)
        self.assertTrue(env["ok"], env)
        self.assertEqual(tree_snapshot(self.plan_dir), before_plans)


class TestSplitCollisionAndUnresolved(TopologyFixture):
    def test_occupied_destination_path_is_move_collision(self):
        occupier_rel = "out/ex.md"
        self.make_file(occupier_rel, "# Occupant\nNot part of the split.\n")
        before = tree_snapshot(self.root)
        env = self.call_split()  # happy plan whose FIRST dest is taken
        self.assert_error(env, "MOVE_COLLISION")
        self.assertEqual(tree_snapshot(self.root), before,
                          "collision refusal mutated the tree")

    def test_missing_doc_id_is_unresolved(self):
        before = tree_snapshot(self.root)
        env = self.call_split(doc_id=DEAD_DOC_ID)
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(DEAD_DOC_ID, env["error"]["message"])
        self.assertEqual(tree_snapshot(self.root), before)

    def test_l1_id_as_doc_id_is_unresolved_naming_the_kind(self):
        before = tree_snapshot(self.root)
        env = self.call_split(doc_id=EY_L1_ID)  # exists, but kind=="L1"
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertRegex(env["error"]["message"].lower(),
                          r"(l1|section|element)")
        self.assertEqual(tree_snapshot(self.root), before)


class TestSplitCrashConvergence(TopologyFixture):
    def forge_half_state(self):
        """Forge the pre-W2/W3 crash half-state from a converged split: new
        files EXIST, the old file is RESTORED, and the changelog record is
        DELETED (the whole changelog holds nothing else in this fixture)."""
        env = self.call_split()
        self.assertTrue(env["ok"], env)
        write(self.old_path(), OLD_DOC)   # crash before removal -> old back
        os.remove(self.changelog_path())  # crash before the record append

    def forge_completed_kept(self):
        """Forge FULL completion kept as-is, minus nothing: re-run sees the
        exact post-split tree including the single record."""
        env = self.call_split()
        self.assertTrue(env["ok"], env)

    def test_half_state_without_record_converges_to_exactly_one_record(self):
        # Forge: crash BEFORE the old-file removal/record — new files written,
        # old file still present, no changelog record anywhere. Re-run converges.
        self.forge_half_state()
        self.assertTrue(os.path.isfile(self.old_path()))
        self.assertEqual(record_lines(self.changelog_path(), OLD_DOC_ID, "split"), [])

        env = self.call_split()
        self.assertTrue(env["ok"], env)
        self.assertFalse(os.path.exists(self.old_path()),
                          "converged split must remove the old file")
        for rel in ("out/ex.md", "out/ey.md", "out/ez.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.root, *rel.split("/"))))
        src_blocks = l1_blocks_from_text(OLD_DOC)
        ez_blocks = l1_blocks_from_text(read(os.path.join(self.root, "out", "ez.md")))
        self.assertEqual(ez_blocks["Section Z"], src_blocks["Section Z"],
                          "converged re-run must keep Section Z byte-identical")
        # AMBIGUOUS flag for the Code Author: whether the converge re-run also
        # keeps the NESTED L2 child of Section Z inside out/ez.md (the spec says
        # 'every L1 element keeps its E-id' without pinning descendant copies).
        self.assertIn(NESTED_L2_ID, read(os.path.join(self.root, "out", "ez.md")),
                      "nested L2 detail travels together with its parent section")
        records = record_lines(self.changelog_path(), OLD_DOC_ID, "split")
        self.assertEqual(len(records), 1,
                          f"exactly one split record after converge: {records}")

    def test_completed_state_is_idempotent_when_rerun(self):
        # Forge: FULL completion kept as-is (new files, no old file, record
        # intact). A second identical call must converge with ONE record.
        self.forge_completed_kept()
        before_tree = tree_snapshot(self.root)

        env = self.call_split()
        self.assertTrue(env["ok"], env)
        self.assertEqual(tree_snapshot(self.root), before_tree,
                          "idempotent re-run must not rewrite the converged tree")
        records = record_lines(self.changelog_path(), OLD_DOC_ID, "split")
        self.assertEqual(len(records), 1,
                          f"exactly one split record after re-run: {records}")


class TestMergeHappyPath(TopologyFixture):
    def setUp(self):
        super().setUp()
        self.make_file("docs/base-survivor.md", BASE_SURVIVOR)
        self.absorbed_a_rel = "docs/gone-a.md"
        self.absorbed_b_rel = "docs/gone-b.md"
        self.make_file(self.absorbed_a_rel, ABSORBED_A)
        self.make_file(self.absorbed_b_rel, ABSORBED_B)

    def survivor_path(self) -> str:
        return os.path.join(self.root, "docs", "base-survivor.md")

    def test_survivor_keeps_head_bytes_gains_replaces_and_bumps_version(self):
        # Orchestrator fixture fix (S4c): source blocks must be captured
        # BEFORE the merge — the happy path removes the absorbed files, so
        # reading them afterwards could never work.
        sources = {
            rel: l1_blocks_from_text(
                read(os.path.join(self.root, *rel.split("/"))))
            for rel in (self.absorbed_a_rel, self.absorbed_b_rel)
        }
        env = self.call_merge()
        self.assertTrue(env["ok"], env)

        surv_text = read(self.survivor_path())

        # Pre-existing bytes above the appended region survive untouched.
        self.assertIn("# Base Survivor Doc", surv_text)
        head_meta = surv_text.split("\n")[1]
        self.assertIn(f"@id: {KEEP_DOC_ID}", head_meta)
        self.assertIn("Survivor intro stays untouched above the insertion point.",
                      surv_text)
        self.assertIn("## Keep Section", surv_text)

        # Absorbed L1 sections appended byte-identically, in flag order.
        for rel, labels in ((self.absorbed_a_rel, ["Gone Section One"]),
                            (self.absorbed_b_rel, ["Gone Section B1",
                                                   "Gone Section B2"])):
            src = sources[rel]
            dst = self.l1_blocks_by_label("docs/base-survivor.md")
            previous_pos = -1
            for label in labels:
                self.assertIn(label, dst, f"survivor lacks appended {label!r}")
                self.assertEqual(dst[label], src[label],
                                  f"appended {label!r} differs from the source block")
                pos = surv_text.index(f"## {label}")
                self.assertGreater(pos, previous_pos,
                                    f"append order wrong around {label!r}")
                previous_pos = pos

        # Absorbed files removed.
        self.assertFalse(os.path.exists(os.path.join(self.root, *self.absorbed_a_rel.split("/"))))
        self.assertFalse(os.path.exists(os.path.join(self.root, *self.absorbed_b_rel.split("/"))))

        # @replaces gains BOTH absorbed ids, deduplicated, canonical order last.
        self.assertIn("@replaces:", head_meta)
        replaces_field = head_meta.split("@replaces:")[1].split("-->")[0]
        replaces = [tok.strip() for tok in replaces_field.split(",") if tok.strip()]
        self.assertEqual(len(replaces), len(set(replaces)),
                          f"absorbed ids duplicated in @replaces: {head_meta!r}")
        for ident in (GONE_A_ID, GONE_B_ID):
            self.assertIn(ident, replaces, f"@replaces misses {ident}: {head_meta!r}")
        # Canonical field order preserved: @replaces stays after @version.
        self.assertLess(head_meta.index("@version:"), head_meta.index("@replaces:"))

        # Version bumped per D-S3-4 grammar: "2" -> "3".
        v_match = re.search(r"@version:\s*(\d+)", head_meta)
        self.assertIsNotNone(v_match, f"survivor lost @version: {head_meta!r}")
        self.assertEqual(v_match.group(1), "3",
                          f"version must bump +1: {head_meta!r}")

        # Exactly ONE "- merge <KEEP> " record.
        records = record_lines(self.changelog_path(), KEEP_DOC_ID, "merge")
        self.assertEqual(len(records), 1, f"merge records: {records}")
        self.assertRegex(records[0],
                          rf"^- merge {KEEP_DOC_ID} digest {DIGEST_HEX_RE} ")

        # Envelope names survivor + absorbed ids; changed_paths complete.
        blob = json.dumps(env, sort_keys=True)
        for ident in (KEEP_DOC_ID, GONE_A_ID, GONE_B_ID):
            self.assertIn(ident, blob, f"envelope does not name {ident}: {env}")
        expected_changed = {"docs/base-survivor.md", self.absorbed_a_rel,
                            self.absorbed_b_rel, f"CHANGELOGS/{CORPUS}.md"}
        changed = set(env["changed_paths"])
        self.assertEqual(expected_changed - changed, set(),
                          f"changed_paths incomplete: {sorted(changed)}")
        self.assertNotIn(".docassist/index.json", changed)

    def test_replaces_deduplicates_when_survivor_already_absorbs_one_id(self):
        self.make_file("docs/dedup-survivor.md", DEDUP_SURVIVOR)
        self.make_file("docs/dedup-gone-b.md", DEDUP_GONE_B)
        env = self.call_merge(into_id=DEDUP_DOC_ID,
                              from_ids=[GONE_A_ID, DEDUP_B_ID])
        self.assertTrue(env["ok"], env)
        meta = read(os.path.join(self.root, "docs", "dedup-survivor.md")).split("\n")[1]
        replaces_field = meta.split("@replaces:")[1].split("-->")[0]
        replaces = [tok.strip() for tok in replaces_field.split(",") if tok.strip()]
        self.assertEqual(len(replaces), len(set(replaces)),
                          f"@replaces must deduplicate: {meta!r}")
        self.assertEqual(sorted(replaces), sorted([GONE_A_ID, DEDUP_B_ID]),
                          f"@replaces membership wrong: {meta!r}")

    def test_absent_version_counts_as_zero_and_bumps_to_one(self):
        self.make_file("docs/noversion-survivor.md", NOVER_SURVIVOR)
        self.make_file("docs/noversion-gone.md", NOVER_ABSORBED)
        env = self.call_merge(into_id=NOVER_DOC_ID, from_ids=[NOVER_GONE_ID])
        self.assertTrue(env["ok"], env)
        meta = read(os.path.join(self.root, "docs", "noversion-survivor.md")).split("\n")[1]
        v_match = re.search(r"@version:\s*(\d+)", meta)
        self.assertIsNotNone(v_match,
                              f"merge must stamp @version when absent: {meta!r}")
        self.assertEqual(v_match.group(1), "1",
                          f"absent version counts '0' -> '1': {meta!r}")

    def test_absent_cache_is_never_created_by_merge(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))
        env = self.call_merge()
        self.assertTrue(env["ok"], env)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")),
                          "merge must never create the index cache")

    def test_existing_cache_is_refreshed_and_listed_in_changed_paths(self):
        self.build_cache_at(self.root)
        env = self.call_merge()
        self.assertTrue(env["ok"], env)
        changed = set(env["changed_paths"])
        self.assertIn(".docassist/index.json", changed,
                      f"refreshed cache rel missing: {sorted(changed)}")


class TestMergeRefusalsWriteNothing(TopologyFixture):
    def setUp(self):
        # Orchestrator fixture fix (S4c): refusals must be proven against a
        # REAL corpus — without the files every refusal degenerates into
        # ID_UNRESOLVED and the dedicated gates (self-absorption, duplicate
        # from_ids) are never actually exercised.
        super().setUp()
        self.make_file("docs/base-survivor.md", BASE_SURVIVOR)
        self.make_file("docs/gone-a.md", ABSORBED_A)
        self.make_file("docs/gone-b.md", ABSORBED_B)
    def setUp(self):
        super().setUp()
        self.make_file("docs/base-survivor.md", BASE_SURVIVOR)
        self.make_file("docs/gone-a.md", ABSORBED_A)
        self.make_file("docs/gone-b.md", ABSORBED_B)

    def refuse_and_check_nothing_written(self, code: str, **overrides):
        before = tree_snapshot(self.root)
        env = self.call_merge(**overrides)
        self.assert_error(env, code)
        self.assertEqual(tree_snapshot(self.root), before,
                          f"refusal ({code}) mutated the tree")
        return env

    def test_missing_into_id_is_unresolved(self):
        self.refuse_and_check_nothing_written(
            "ID_UNRESOLVED", into_id=DEAD_DOC_ID)

    def test_missing_from_id_is_unresolved(self):
        self.refuse_and_check_nothing_written(
            "ID_UNRESOLVED", from_ids=[GONE_A_ID, DEAD_DOC_ID])

    def test_from_equal_into_is_refused_with_id_unresolved(self):
        # Caller directive §8 pins the CODE: ID_UNRESOLVED (not MALFORMED).
        # Self-absorption has no legitimate meaning and the id "is" alive —
        # pinning the code keeps the refusal message-independent.
        self.refuse_and_check_nothing_written(
            "ID_UNRESOLVED", into_id=KEEP_DOC_ID,
            from_ids=[KEEP_DOC_ID, GONE_A_ID])

    def test_duplicate_from_ids_is_refused_with_malformed_plan(self):
        # Caller directive §8 pins the CODE: MALFORMED_PLAN — duplicate flags
        # are a caller error in the invocation, not an id-resolution failure.
        self.refuse_and_check_nothing_written(
            "MALFORMED_PLAN", from_ids=[GONE_A_ID, GONE_A_ID])


class TestMergeCrashConvergence(TopologyFixture):
    def setUp(self):
        # Orchestrator fixture fix (S4c): merge fixtures must materialize the
        # survivor + absorbed files first; only TestMergeHappyPath did.
        super().setUp()
        self.make_file("docs/base-survivor.md", BASE_SURVIVOR)
        self.make_file("docs/gone-a.md", ABSORBED_A)
        self.make_file("docs/gone-b.md", ABSORBED_B)

    def test_lost_record_does_not_double_append_sections(self):
        env = self.call_merge()
        self.assertTrue(env["ok"], env)

        # Forge the record-lost half-state: survivor already carries the
        # appended sections, absorbed files already gone — ONLY the merge
        # record line is missing. Strip that line, keep the changelog file.
        cl_text = read(self.changelog_path())
        stripped = "\n".join(
            line for line in cl_text.split("\n")
            if not line.startswith(f"- merge {KEEP_DOC_ID} ")
        )
        self.assertNotEqual(stripped, cl_text, "fixture had no merge record?")
        write(self.changelog_path(), stripped)
        survivor_before = read(self.survivor_path())
        self.assertIn("## Gone Section One", survivor_before)

        # Re-run: the sections are already absorbed, so the survivor bytes
        # must come back UNCHANGED; the record gets appended once.
        env2 = self.call_merge()
        self.assertTrue(env2["ok"], env2)
        survivor_after = read(self.survivor_path())
        self.assertEqual(survivor_after.count("## Gone Section One"), 1,
                          "re-run must NOT double-append absorbed sections")
        self.assertEqual(survivor_after.count("## Gone Section B1"), 1,
                          "re-run must NOT double-append absorbed sections")
        # Bytes equal to the pre-crash converged survivor OR to a version-only
        # delta is NOT acceptable here: convergence means stable bytes. The
        # record was the only missing artifact, so no rewrite may happen.
        self.assertEqual(survivor_after, survivor_before,
                          "crash converge must leave survivor bytes untouched")
        records = record_lines(self.changelog_path(), KEEP_DOC_ID, "merge")
        self.assertEqual(len(records), 1,
                          f"exactly one merge record after converge: {records}")


if __name__ == "__main__":
    unittest.main()
