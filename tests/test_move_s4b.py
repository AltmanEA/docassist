"""Unit tests for ``docassist.move`` — slice S4b: cross-corpus document move.

Contract under test (target-task-s4b.md §Semantics, §Gate order, §Writes,
§Idempotent crash recovery, §Report envelope):

    move_document(root, corpus, doc_id, to_root, to_corpus, *,
                  to_path=None, changelog=None, to_changelog=None) -> dict

(a) HAPPY PATH: doc bytes at destination == source bytes; source file gone;
    destination scan resolves the doc id, source scan no longer does; BOTH
    changelogs carry EXACTLY one record line starting ``- move <doc_id> ``;
    envelope ok=true and the report names both corpus labels.

(b) changed_paths convention: object keyed by corpus label with rel paths
    RELATIVE TO THEIR OWN ROOT — ``{src_label: [src doc rel, src changelog
    rel], dst_label: [dst doc rel, dst changelog rel]}`` when NO caches
    existed; with pre-existing caches at both roots the cache rel
    ``.docassist/index.json`` joins each side's list.

(c) REFUSALS WRITE NOTHING (full before/after tree hash comparison):
    missing id -> ID_UNRESOLVED; non-document id (L1 heading id) ->
    ID_UNRESOLVED; live same doc id at target -> MOVE_COLLISION; occupied
    to_path file -> MOVE_COLLISION; escaping to_path -> OUT_OF_CORPUS;
    same root+corpus -> CORPUS_MISMATCH.

(d) IDEMPOTENT CRASH RECOVERY — scenario A: destination doc pre-exists with
    SAME bytes, source-changelog record already appended, target record
    MISSING -> re-run converges to exactly one record per changelog, doc only
    at destination. Scenario B: doc in BOTH trees (destination copy
    pre-created) -> re-run removes the source copy, one record each side.

(e) ABSENT CACHES ARE NOT CREATED: no ``.docassist`` directory appears under
    either root when none existed before the move.

The import resolves only after slice S4b lands — red until then (expected
baseline failure). Fixtures use distinct salts through mk_id with a fail-fast
pairwise-uniqueness assert over ALL constants of this module (pattern copied
from tests/test_apply.py); nothing private is imported from docassist.write —
record assertions are black-box on changelog FILE content.
"""

import hashlib
import json
import os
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
# Distinct salts in 32..47 so these fixtures cannot collide with salts used by
# the older suites (which stay green unmodified in the same run).

MOVED_DOC_ID = mk_id("D-", 32)      # the document moving src -> dst
MOVED_L1_ID = mk_id("E-", 33)       # L1 section inside MOVED_DOC_ID
NEUTRAL_DOC_ID = mk_id("D-", 34)    # foreign document living in the DST root
DEAD_TOKEN = mk_id("E-", 36)        # well-formed id resolving nowhere
LONE_EL_ID = mk_id("E-", 37)        # unused elsewhere; reserved for future ops

_ALL_FIXTURE_IDS = (MOVED_DOC_ID, MOVED_L1_ID, NEUTRAL_DOC_ID,
                    DEAD_TOKEN, LONE_EL_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

SRC_CORPUS = "src-archive"
DST_CORPUS = "dst-handbook"

# -- Fixture documents ---------------------------------------------------------

MOVED_DOC = f"""# Moved Doc
<!-- @id: {MOVED_DOC_ID} | @annotation: moves between corpora -->

Intro paragraph preserved verbatim by the move.

## Section One
<!-- @id: {MOVED_L1_ID} | @annotation: first section -->

Body of section one must arrive byte-identically.
"""

NEUTRAL_DST_DOC = f"""# Neutral Dst Doc
<!-- @id: {NEUTRAL_DOC_ID} | @annotation: bystander in the destination -->

Nothing about this document changes during any move.

## Stay Section
<!-- @id: {LONE_EL_ID} | annotation placeholder not an element id -->

Stay body text without identifier tokens.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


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


def move_record_lines(changelog_path: str, doc_id: str) -> list[str]:
    """Lines starting ``- move <doc_id> `` inside *changelog_path*."""
    if not os.path.isfile(changelog_path):
        return []
    prefix = f"- move {doc_id} "
    with open(changelog_path, encoding="utf-8") as fh:
        return [line for line in fh.read().split("\n")
                if line.startswith(prefix)]


class MoveFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = os.path.join(self._tmp.name, "roots")
        self.src_root = os.path.join(base, "src")
        self.dst_root = os.path.join(base, "dst")
        os.makedirs(self.src_root, exist_ok=True)
        os.makedirs(self.dst_root, exist_ok=True)
        self.moved_rel = "docs/moved.md"
        self.neutral_rel = "docs/neutral.md"
        write(os.path.join(self.src_root, *self.moved_rel.split("/")), MOVED_DOC)
        write(os.path.join(self.dst_root, *self.neutral_rel.split("/")),
              NEUTRAL_DST_DOC)

    # -- helpers ------------------------------------------------------------

    def src_doc_path(self) -> str:
        return os.path.join(self.src_root, *self.moved_rel.split("/"))

    def dst_doc_path(self) -> str:
        return os.path.join(self.dst_root, *self.moved_rel.split("/"))

    def src_changelog_path(self) -> str:
        return os.path.join(self.src_root, "CHANGELOGS", f"{SRC_CORPUS}.md")

    def dst_changelog_path(self) -> str:
        return os.path.join(self.dst_root, "CHANGELOGS", f"{DST_CORPUS}.md")

    def call_move(self, **overrides):
        """Invoke the S4b contract entry point with keyword-heavy arguments."""
        from docassist.move import move_document

        kwargs = dict(
            root=self.src_root,
            corpus=SRC_CORPUS,
            doc_id=MOVED_DOC_ID,
            to_root=self.dst_root,
            to_corpus=DST_CORPUS,
        )
        kwargs.update(overrides)
        return move_document(**kwargs)

    def resolve_in_scan(self, root: str, corpus: str, doc_id: str) -> bool:
        """True when *root*'s scan yields *doc_id* as a DOCUMENT-element id."""
        from docassist.read import scan_corpus

        scan = scan_corpus(root, corpus)
        for _rel, result in scan.documents:
            doc = result.document
            if doc is None:
                continue
            stack = [doc]
            while stack:
                el = stack.pop()
                if el.kind == "document" and el.id == doc_id:
                    return True
                stack.extend(el.children)
        return False

    def build_cache_at(self, root: str, corpus: str) -> str:
        """Materialise ``<root>/.docassist/index.json`` via the public helper."""
        from docassist.index import cache_path
        from docassist.read import reindex

        result = reindex(root, corpus)
        assert result["ok"], f"reindex fixture failed for {root}: {result}"
        return cache_path(root)

    def assert_error(self, env, code: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())


class TestMoveHappyPath(MoveFixture):
    def test_move_preserves_bytes_and_exactly_one_record_per_changelog(self):
        src_bytes = read(self.src_doc_path())
        env = self.call_move()

        # (a) Bytes land identically at the destination; source file is gone.
        self.assertTrue(env["ok"], env)
        self.assertTrue(os.path.isfile(self.dst_doc_path()))
        self.assertEqual(read(self.dst_doc_path()), src_bytes)
        self.assertFalse(os.path.exists(self.src_doc_path()))

        # Scans: the destination resolves the doc id; the source no longer does.
        self.assertTrue(self.resolve_in_scan(self.dst_root, DST_CORPUS,
                                             MOVED_DOC_ID))
        self.assertFalse(self.resolve_in_scan(self.src_root, SRC_CORPUS,
                                              MOVED_DOC_ID))

        # Both changelogs: EXACTLY one record each, prefixed "- move <id> ".
        src_records = move_record_lines(self.src_changelog_path(), MOVED_DOC_ID)
        dst_records = move_record_lines(self.dst_changelog_path(), MOVED_DOC_ID)
        self.assertEqual(len(src_records), 1,
                         f"source changelog move records: {src_records}")
        self.assertEqual(len(dst_records), 1,
                         f"destination changelog move records: {dst_records}")

        # Envelope names BOTH corpus labels (report surface; labels are unique
        # fixture strings, so their presence anywhere in the serialized envelope
        # can only come from the move report's corpus blocks).
        blob = json.dumps(env, sort_keys=True)
        self.assertIn(SRC_CORPUS, blob)
        self.assertIn(DST_CORPUS, blob)

    def test_changed_paths_no_caches(self):
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        expected = {
            SRC_CORPUS: ["docs/moved.md", f"CHANGELOGS/{SRC_CORPUS}.md"],
            DST_CORPUS: ["docs/moved.md", f"CHANGELOGS/{DST_CORPUS}.md"],
        }
        self.assertEqual(env["changed_paths"], expected)

    def test_changed_paths_with_existing_caches_join_cache_rel_on_both_sides(self):
        self.build_cache_at(self.src_root, SRC_CORPUS)
        self.build_cache_at(self.dst_root, DST_CORPUS)
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        for label in (SRC_CORPUS, DST_CORPUS):
            listed = env["changed_paths"][label]
            self.assertIn(".docassist/index.json", listed)
            self.assertIn("docs/moved.md", listed)
            self.assertIn(f"CHANGELOGS/{label}.md", listed)


class TestMoveRefusalsWriteNothing(MoveFixture):
    def refusal_hygiene(self, before_src, before_dst):
        self.assertEqual(tree_snapshot(self.src_root), before_src)
        self.assertEqual(tree_snapshot(self.dst_root), before_dst)

    def test_missing_doc_id_is_unresolved(self):
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        dead_doc = DEAD_TOKEN.replace("E-", "D-")  # well-formed, resolves nowhere
        env = self.call_move(doc_id=dead_doc)
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(dead_doc, env["error"]["message"])
        self.refusal_hygiene(before_src, before_dst)

    def test_non_document_l1_id_is_unresolved_naming_the_kind(self):
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move(doc_id=MOVED_L1_ID)  # exists, but kind=="L1"
        self.assert_error(env, "ID_UNRESOLVED")
        # Message names the element kind rather than pretending absence.
        self.assertRegex(env["error"]["message"].lower(), r"(l1|section|element)")
        self.refusal_hygiene(before_src, before_dst)

    def test_live_same_doc_id_at_target_is_move_collision(self):
        # A DIFFERENT document already lives at the destination carrying the
        # SAME doc id as the mover -> collision (gate 5a), message names the
        # holder's rel path. Nothing changes anywhere on refusal.
        holder = f"""# Collision Holder Doc
<!-- @id: {MOVED_DOC_ID} | @annotation: already lives at the target -->

Holder body prevents the second move from landing.
"""
        holder_rel = "other/holder.md"
        write(os.path.join(self.dst_root, *holder_rel.split("/")), holder)
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move()
        self.assert_error(env, "MOVE_COLLISION")
        msg = env["error"]["message"]
        # Gate 5a contract: the message names the holder's rel path.
        self.assertIn("other/holder.md", msg.replace(os.sep, "/"))
        self.refusal_hygiene(before_src, before_dst)

    def test_occupied_destination_path_is_move_collision(self):
        # Default to_path (same relative path) already taken at the target.
        write(self.dst_doc_path(), "# Occupant\nNot a governed document.\n")
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move()
        self.assert_error(env, "MOVE_COLLISION")
        self.refusal_hygiene(before_src, before_dst)

    def test_explicit_to_path_occupancy_is_move_collision(self):
        write(os.path.join(self.dst_root, "taken", "spot.md"), "x\n")
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move(to_path="taken/spot.md")
        self.assert_error(env, "MOVE_COLLISION")
        self.refusal_hygiene(before_src, before_dst)

    def test_escaping_to_path_is_out_of_corpus(self):
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move(to_path="../escaped.md")
        self.assert_error(env, "OUT_OF_CORPUS")
        self.refusal_hygiene(before_src, before_dst)

    def test_same_root_and_corpus_is_corpus_mismatch(self):
        before_src = tree_snapshot(self.src_root)
        before_dst = tree_snapshot(self.dst_root)
        env = self.call_move(to_root=self.src_root, to_corpus=SRC_CORPUS)
        self.assert_error(env, "CORPUS_MISMATCH")
        self.refusal_hygiene(before_src, before_dst)


class TestMoveCrashRecovery(MoveFixture):
    def test_scenario_a_missing_target_record_converges(self):
        # Forge the post-W2/W4-but-record-lost state: run a real move once,
        # then delete the destination record line and the destination file —
        # leaving the source record and the source changelog intact.
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        src_lines = read(self.src_changelog_path()).split("\n")
        self.assertEqual(len(move_record_lines(self.src_changelog_path(),
                                               MOVED_DOC_ID)), 1)
        # Drop the dst record AND the dst doc; restore the src file too.
        os.remove(self.dst_changelog_path())
        os.remove(self.dst_doc_path())
        write(self.src_doc_path(), MOVED_DOC)

        # Re-run: the identical move converges — docs only at dst, ONE record
        # per changelog. Here BOTH records were deleted above, so this run
        # appends both fresh; the skip-when-recorded variant (source record
        # kept) is asserted below via the second forge.
        env2 = self.call_move()
        self.assertTrue(env2["ok"], env2)
        self.assertFalse(os.path.exists(self.src_doc_path()))
        self.assertTrue(os.path.isfile(self.dst_doc_path()))
        self.assertEqual(len(move_record_lines(self.src_changelog_path(),
                                               MOVED_DOC_ID)), 1)
        self.assertEqual(len(move_record_lines(self.dst_changelog_path(),
                                               MOVED_DOC_ID)), 1)

        # Skip-when-recorded half: SOURCE record now survives the next forge —
        # delete only the dst doc + dst record, restore the src file, re-run.
        os.remove(self.dst_doc_path())
        os.remove(self.dst_changelog_path())
        write(self.src_doc_path(), MOVED_DOC)
        env3 = self.call_move()
        self.assertTrue(env3["ok"], env3)
        self.assertEqual(len(move_record_lines(self.src_changelog_path(),
                                               MOVED_DOC_ID)), 1,
                         "source record must be skipped, not duplicated")
        self.assertEqual(len(move_record_lines(self.dst_changelog_path(),
                                               MOVED_DOC_ID)), 1)

    def test_scenario_b_doc_in_both_trees_re_run_removes_source_copy(self):
        # Pre-create the destination copy (crash after W1 only): doc now lives
        # in BOTH trees. Re-running the identical move must converge: remove
        # the source copy, exactly one record each side. AMBIGUOUS: with a live
        # dst holder the collision gate could refuse first — but a re-run that
        # converges IS this state's recovery; if the implementation refuses
        # instead of converging, this red tells the implementer which way to go.
        write(self.dst_doc_path(), MOVED_DOC)
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        self.assertFalse(os.path.exists(self.src_doc_path()))
        self.assertTrue(os.path.isfile(self.dst_doc_path()))
        self.assertEqual(read(self.dst_doc_path()), MOVED_DOC)
        self.assertEqual(len(move_record_lines(self.src_changelog_path(),
                                               MOVED_DOC_ID)), 1)
        self.assertEqual(len(move_record_lines(self.dst_changelog_path(),
                                               MOVED_DOC_ID)), 1)


class TestMoveAppliedHistoryPorted(MoveFixture):
    """D-S4-5/A (2026-12-15): a document stamped '@changelog: applied <intent>'
    carries its applied record(s) in the SOURCE corpus changelog. A plain file
    move would strand them there and the destination's S3c integrity gate
    would refuse every read with INCONSISTENT. Move therefore COPIES every
    changelog record naming this doc (intent records and earlier move records)
    into the destination changelog BEFORE appending its own move-in record;
    the source changelog keeps its history untouched, and re-runs never
    duplicate a line that is already present."""

    APPLIED_INTENT = "I-PORT-1"

    def setUp(self):
        super().setUp()
        # Re-stamp the moving doc as versioned with an applied intent, exactly
        # the shape apply leaves behind (S3b/S3c contract).
        stamped = MOVED_DOC.replace(
            f"<!-- @id: {MOVED_DOC_ID} | @annotation: moves between corpora -->",
            f"<!-- @id: {MOVED_DOC_ID} | @annotation: moves between corpora"
            f" | @version: 1 | @changelog: applied {self.APPLIED_INTENT} -->",
        )
        assert stamped != MOVED_DOC, "fixture stamp did not apply"
        write(self.src_doc_path(), stamped)
        self.applied_record = (
            f"- intent {self.APPLIED_INTENT} digest 0123456789abcdef "
            f"doc {MOVED_DOC_ID} v0->v1 elements {MOVED_L1_ID}: ported history"
        )
        write(self.src_changelog_path(),
              f"# {SRC_CORPUS} changelog\n\n{self.applied_record}\n")

    def test_applied_record_ports_and_destination_reads_clean(self):
        env = self.call_move()
        self.assertTrue(env["ok"], env)

        dst_cl = read(self.dst_changelog_path())
        # The applied record lives at the destination now ...
        self.assertIn(self.applied_record, dst_cl)
        # ... BEFORE the move record (chronological append order preserved).
        self.assertLess(dst_cl.index(self.applied_record),
                        dst_cl.index(f"- move {MOVED_DOC_ID} "))
        # The source changelog keeps its full history untouched.
        self.assertIn(self.applied_record, read(self.src_changelog_path()))
        # Reads in the destination are CLEAN: no INCONSISTENT (the S3c gate
        # matches the stamp against the destination changelog head).
        from docassist.read import open_element

        body = open_element(self.dst_root, DST_CORPUS, MOVED_DOC_ID)
        self.assertTrue(body["ok"], body)

    def test_rerun_does_not_duplicate_ported_records(self):
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        dst_before = read(self.dst_changelog_path())

        # Forge the crashed re-run: source copy restored, target copy intact.
        write(self.src_doc_path(), read(self.dst_doc_path()))
        env2 = self.call_move()
        self.assertTrue(env2["ok"], env2)
        dst_after = read(self.dst_changelog_path())
        self.assertEqual(dst_after, dst_before,
                         "re-run must not duplicate ported or move records")
        self.assertEqual(dst_after.count(self.applied_record), 1)


class TestMoveCachesNeverCreated(MoveFixture):
    def test_absent_caches_are_not_created_by_a_successful_move(self):
        self.assertFalse(os.path.exists(os.path.join(self.src_root, ".docassist")))
        self.assertFalse(os.path.exists(os.path.join(self.dst_root, ".docassist")))
        env = self.call_move()
        self.assertTrue(env["ok"], env)
        self.assertFalse(os.path.exists(os.path.join(self.src_root, ".docassist")),
                         "move must never create the source cache")
        self.assertFalse(os.path.exists(os.path.join(self.dst_root, ".docassist")),
                         "move must never create the destination cache")


if __name__ == "__main__":
    unittest.main()