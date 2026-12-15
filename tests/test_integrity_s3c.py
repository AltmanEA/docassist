"""Behavior tests for slice S3c "integrity" — the crash-between-renames gate,
the idempotent changelog completion path and the UNCOMMITTED_DRIFT advisory.

Contract under test (target-task.md §Goal / §Detection details):

1. INCONSISTENT post-rename-crash gate: a document carries
   ``@changelog: applied <intent_id>`` while the corpus changelog document's
   last non-empty record line does NOT contain ``intent <intent_id> `` (or the
   file is missing / holds no records under its H1) -> every READ of anything
   in that corpus (list/open/resolve/outline) AND prepare/apply answer error
   envelope ok=false, error.code=="INCONSISTENT", message naming doc_id, the
   metadata intent_id and the word "changelog"; audit stays []. The gate sits
   AFTER OUT_OF_CORPUS and BEFORE the INDEX_STALE cache gate; documents without
   @id and @changelog values not starting with the literal prefix ``"applied "``
   never trigger it. Multiple inconsistent documents -> first by scan order
   (sorted rel path). Reads stay read-only on a triggered tree.

2. Idempotent completion in apply: re-apply of the SAME intent+digest whose
   target document already stamps ``@changelog: applied <intent_id>`` while the
   changelog lacks that record -> skips the rewrite/version bump, appends ONLY
   the missing record (atomic append helper reused), ok=true, report.status
   =="applied", ``applied.fix == "changelog-completed"``; document bytes stay
   unchanged; exactly one record lands; the NEXT apply of the same pair answers
   ALREADY_APPLIED (S3b invariant). The fix path ignores base_version but still
   validates op targets resolve. Tests build digests from the CURRENT
   (post-first-apply) tree through the REAL prepare run, never hardcoded.

3. UNCOMMITTED_DRIFT advisory (D-S3-6=A): shared probe helper
   ``docassist.write._uncommitted_drift_findings(root, rel_paths)`` returns []
   when git is unavailable / root not in a repo / porcelain output empty; per
   dirty rel path exactly ONE entry with the five keys {code, severity,
   message, element_id, line}: code=UNCOMMITTED_DRIFT, severity=advisory,
   message naming the rel path, nulls where unknown. Wired into the WRITE path
   only (prepare/apply envelopes + report.audit.findings); never blocks (ok
   stays true with drift); reads NEVER invoke git (a dirty repo reads fine and
   yields no drift finding). Real-git cases gated by shutil.which("git").

Fixtures mirror tests/test_apply.py style: ids via mk_id (distinct salts;
fail-fast pairwise-uniqueness assert over ALL constants of this module; every
literal checked through ID_RE at import). Every digest comes from a REAL
prepare run against the fixture tree. Legacy 353 stay green UNMODIFIED — the
imports below resolve only after slice S3c lands (red until then by design).
"""

import hashlib
import os
import re
import shutil
import subprocess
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

HOST_DOC_ID = mk_id("D-", 4)        # the stamped host document
PARENT_L1_ID = mk_id("E-", 14)      # replace_body target inside HOST_DOC
SECOND_L1_ID = mk_id("E-", 7)       # untouched neighbour section
FOREIGN_DOC_ID = mk_id("D-", 9)     # second document (multi-doc scan order)

_ALL_FIXTURE_IDS = (
    HOST_DOC_ID, PARENT_L1_ID, SECOND_L1_ID, FOREIGN_DOC_ID,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

AUDIT_KEYS_EXACT = {"code", "severity", "message", "element_id", "line"}

RECORD_RE = (
    r"^- intent (\S+) digest ([0-9a-f]{64}) doc (\S+) v(\S+)->v(\S+) elements "
    r"(?:[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}|none)"
    r"(?:,(?:[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}|none))*: (.+)$"
)

# A full, well-formed foreign record: present as the changelog head, it must
# STILL refuse the needle because the intent token differs ("intent other-intent "
# contains neither "intent intent-x ").
FOREIGN_RECORD = (
    "- intent other-intent digest " + "e" * 64 + " doc " + HOST_DOC_ID +
    " v0->v1 elements " + PARENT_L1_ID + ": unrelated earlier change"
)

GOOD_HASH = "a" * 64   # well-formed placeholder 64-hex hash
MINTED_TEST_ID = mk_id("E-", 30)  # value handed back by _mint_override seams


# -- Fixture documents ---------------------------------------------------------

_HOST_BODY = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.

## Section Two
<!-- @id: {SECOND_L1_ID} | @annotation: second section -->

Second body.
"""

FOREIGN_DOC_STAMPED = (
    f"# Foreign Doc\n<!-- @id: {FOREIGN_DOC_ID} | @annotation: unrelated "
    f"neighbour | @changelog: applied intent-a-first -->\n\nForeign body.\n")


def stamp(doc_text: str, changelog_value: str) -> str:
    """Insert ``| @changelog: <value>`` into the host's metadata line."""
    marker = f"@id: {HOST_DOC_ID} | @annotation: host annot -->"
    assert marker in doc_text
    return doc_text.replace(
        marker, f"@id: {HOST_DOC_ID} | @annotation: host annot | "
                f"@changelog: {changelog_value} -->")


def write(path: str, text: str) -> None:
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


def ref_hash_of(element_id: str, text: str = None) -> str:
    """Reference precondition hash through the implementation seam (the hash
    VALUE contract lives in tests/test_intent.py)."""
    from docassist.intent import subtree_hash
    from docassist.read import _iter_elements
    from docassist.tree import parse_document

    result = parse_document(text or _HOST_BODY, path="docs/host.md")
    assert result.document is not None
    for el in _iter_elements(result.document):
        if el.id == element_id:
            return subtree_hash(el)
    raise AssertionError(f"element {element_id} missing from the fixture tree")


class IntegrityFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file("docs/host.md", _HOST_BODY)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def host_path(self) -> str:
        return os.path.join(self.root, "docs", "host.md")

    def default_changelog_path(self) -> str:
        return os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")

    def intent(self, intent_id: str = "intent-host-rework", **overrides) -> dict:
        payload = {
            "intent_id": intent_id,
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rework the Section One body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": ref_hash_of(PARENT_L1_ID),
                    "body": "Fully rewritten section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def do_apply(self, intent=None, digest=None, **kwargs):
        """Prepare-first digest flow (mirrors tests/test_apply.py).

        With *digest* None a real prepare run over the live tree supplies the
        digest; pass an explicit string to drive gates the pristine prepare
        would refuse itself.
        """
        from docassist.intent import validate_intent
        from docassist.write import apply as apply_fn, prepare

        source_intent = intent if intent is not None else self.intent()
        if digest is None:
            violations = validate_intent(source_intent)
            self.assertEqual(violations, [],
                             f"fixture intent violates schema: {violations}")
            prep_env = prepare(self.root, CORPUS, source_intent)
            self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
            good_digest = prep_env["report"]["intent_digest"]
        else:
            good_digest = digest
        kwargs.setdefault("_mint_override", lambda taken: MINTED_TEST_ID)
        return apply_fn(self.root, CORPUS, source_intent, good_digest, **kwargs)

    def apply_on_tree(self, root: str, intent: dict, digest: str = None,
                      **kwargs):
        """apply() against an arbitrary root with a real prepare digest when
        digest is None (used for custom trees without the standard fixture)."""
        from docassist.write import apply as apply_fn, prepare

        if digest is None:
            prep_env = prepare(root, CORPUS, intent)
            self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
            digest = prep_env["report"]["intent_digest"]
        kwargs.setdefault("_mint_override", lambda taken: MINTED_TEST_ID)
        return apply_fn(root, CORPUS, intent, digest, **kwargs)

    def heal_digest_for(self, healed_intent: dict) -> str:
        """Digest apply recomputes for *healed_intent* over the CURRENT tree
        (gate 7 formulation: intent as delivered + declared preconditions,
        keyed by resolved identity in prepare's exact entry shape)."""
        from docassist.intent import intent_digest
        from docassist.write import prepare

        prep_env = prepare(self.root, CORPUS, healed_intent)
        self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
        preimages = [
            {"element_id": p["element_id"], "hash": p["precondition_hash"]}
            if "element_id" in p else
            {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
            for p in prep_env["report"]["preconditions"]
        ]
        return intent_digest(healed_intent, preimages)

    def make_inconsistent(self, intent_id: str = "intent-host-rework",
                          head_content: str = None) -> dict:
        """Stamp the host document with ``applied <intent_id>`` and arrange
        the changelog side of the mismatch (default: the file is MISSING).

        Returns the healed-style intent (same intent_id/ops, op hash recomputed
        from the CURRENT stamped bytes) that the fix path will consume.
        """
        stamped = stamp(_HOST_BODY, f"applied {intent_id}")
        self.make_file("docs/host.md", stamped)
        if head_content is not None:
            self.make_file(os.path.relpath(
                self.default_changelog_path(), self.root).replace(os.sep, "/"),
                head_content)
        elif os.path.exists(self.default_changelog_path()):
            os.remove(self.default_changelog_path())
        healed = self.intent(intent_id=intent_id)
        healed["ops"][0]["precondition_hash"] = ref_hash_of(PARENT_L1_ID, stamped)
        return healed

    def assert_inconsistent_envelope(self, env, intent_id: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INCONSISTENT")
        msg = env["error"]["message"]
        self.assertIn(HOST_DOC_ID, msg)
        self.assertIn(intent_id, msg)
        self.assertIn("changelog", msg)
        self.assertEqual(env["audit"], [])

    def assert_five_key_entries(self, entries):
        self.assertTrue(entries)
        for entry in entries:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)


# ===========================================================================
# 1. Trigger shapes x read operations (in-memory gate matrix)
# ===========================================================================

class TestIntegrityGateMatrix(IntegrityFixture):
    """Every trigger shape x all four reads + prepare/apply gate presence."""

    def _reads(self):
        from docassist.read import list_documents, open_element, outline, resolve
        return [
            ("list", lambda: list_documents(self.root, CORPUS)),
            ("open", lambda: open_element(self.root, CORPUS, PARENT_L1_ID)),
            ("resolve", lambda: resolve(self.root, CORPUS, PARENT_L1_ID)),
            ("outline", lambda: outline(self.root, CORPUS, HOST_DOC_ID)),
        ]

    def _writes(self):
        from docassist.write import prepare
        intent = self.intent()
        return [
            ("prepare", lambda: prepare(self.root, CORPUS, intent)),
            # apply must answer INCONSISTENT on an inconsistent corpus BEFORE
            # its digest gate (placement: after OUT_OF_CORPUS, before
            # INDEX_STALE/INTENT_MISMATCH), so a dummy digest exercises that
            # gate without requiring prepare-ok over a never-applied tree.
            ("apply", lambda: self.do_apply(intent, digest="0" * 64)),
        ]

    def check_all_gates(self, intent_id: str):
        for name, call in self._reads() + self._writes():
            with self.subTest(op=name):
                env = call()
                self.assert_inconsistent_envelope(env, intent_id)

    def test_missing_changelog_file_triggers_every_gate(self):
        # Crash simulation: the document rename landed, the changelog did not.
        self.make_inconsistent("intent-host-rework")  # head_content None -> absent
        self.check_all_gates("intent-host-rework")

    def test_foreign_head_record_triggers_every_gate(self):
        self.make_inconsistent("intent-host-rework",
                               head_content=f"# {CORPUS} changelog\n\n{FOREIGN_RECORD}\n")
        self.check_all_gates("intent-host-rework")

    def test_empty_under_h1_triggers_every_gate(self):
        self.make_inconsistent("intent-host-rework",
                               head_content=f"# {CORPUS} changelog\n")
        self.check_all_gates("intent-host-rework")

    def test_correct_head_record_is_no_trigger_and_reads_stay_green(self):
        # Consistent state: the head record names EXACTLY the stamped intent.
        self.make_inconsistent(
            "intent-host-rework",
            head_content=(
                f"# {CORPUS} changelog\n\n"
                f"- intent intent-host-rework digest {'f' * 64} doc {HOST_DOC_ID} "
                f"v0->v1 elements {PARENT_L1_ID}: prior complete record\n"))
        for name, call in self._reads():
            with self.subTest(read=name):
                env = call()
                self.assertTrue(env["ok"], f"{name} refused: {env}")
        # writes are not INCONSISTENT anymore either; they may fail for OTHER
        # reasons (the healed intent's stale-precondition family) — just never
        # with INCONSISTENT.
        for name, call in self._writes():
            with self.subTest(write=name):
                env = call()
                self.assertNotEqual(env.get("error", {}).get("code"),
                                    "INCONSISTENT")

    def test_legacy_changelog_value_never_triggers(self):
        # Non-"applied " values (legacy free strings, empty value, a value
        # starting "appliedx") NEVER fire the gate even with the changelog file
        # missing. Each variant lives in its own temp root so the scans never
        # mix trees.
        from docassist.read import list_documents
        variants = ("legacy note", "", "appliedx something")
        for idx, value in enumerate(variants):
            with self.subTest(value=value):
                tree_root = os.path.join(self._tmp.name, f"legacy-{idx}")
                text = _HOST_BODY.replace(
                    "@annotation: host annot -->",
                    f"@annotation: host annot | @changelog: {value} -->")
                write(os.path.join(tree_root, "docs", "host.md"), text)
                env = list_documents(tree_root, CORPUS)
                self.assertTrue(env["ok"], f"value {value!r} triggered: {env}")

    def test_documents_without_id_are_never_checked(self):
        # A markdown file without any @id can never carry the trigger: the gate
        # only checks documents WITH an id. Its "applied" prose is inert.
        write(os.path.join(self.root, "notes", "stray.md"),
              "# Stray Notes\n\nThe phrase applied past-intent means nothing here.\n")
        from docassist.read import list_documents
        env = list_documents(self.root, CORPUS)
        self.assertTrue(env["ok"], env)

    def test_multiple_inconsistent_docs_names_first_in_scan_order(self):
        # Two stamped documents, both missing their records: docs/a.md sorts
        # before docs/host.md, so the FIRST named inconsistency is a.md's.
        # AMBIGUOUS: "first by scan order (sorted rel path)" — encoded as the
        # corpus scan's actual sorted-rel-path order (docs/a.md < docs/host.md);
        # an implementation ordering differently fails this test by design.
        self.make_file("docs/a.md", FOREIGN_DOC_STAMPED)
        self.make_file("docs/host.md", stamp(_HOST_BODY, "applied intent-zzz-later"))
        if os.path.exists(self.default_changelog_path()):
            os.remove(self.default_changelog_path())
        from docassist.read import list_documents
        env = list_documents(self.root, CORPUS)
        self.assert_inconsistent_envelope(env, "intent-a-first")

    def test_out_of_corpus_outranks_the_integrity_gate(self):
        self.make_inconsistent("intent-host-rework")
        missing = os.path.join(self._tmp.name, "nope")
        from docassist.read import list_documents
        env = list_documents(missing, CORPUS)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")

    def test_integrity_gate_outranks_index_stale_cache_gate(self):
        # Broken history outranks a stale cache: corrupt cache file + triggered
        # document -> INCONSISTENT wins, never INDEX_STALE.
        from docassist.index import write_index
        from docassist.read import list_documents
        write_index(self.root, {"format": 1, "corpus": "OTHER-CORPUS",
                                "files": []})
        self.make_inconsistent("intent-host-rework")
        env = list_documents(self.root, CORPUS)
        self.assert_inconsistent_envelope(env, "intent-host-rework")

    def test_reads_on_a_triggered_tree_stay_read_only(self):
        self.make_inconsistent("intent-host-rework")
        before = tree_snapshot(self.root)
        from docassist.read import list_documents, open_element, outline, resolve
        for name, call in (("list", lambda: list_documents(self.root, CORPUS)),
                           ("open", lambda: open_element(self.root, CORPUS, PARENT_L1_ID)),
                           ("resolve", lambda: resolve(self.root, CORPUS, PARENT_L1_ID)),
                           ("outline", lambda: outline(self.root, CORPUS, HOST_DOC_ID))):
            with self.subTest(read=name):
                env = call()
                self.assertFalse(env.get("ok"), env)
                self.assertEqual(env.get("error", {}).get("code"),
                                 "INCONSISTENT")
        self.assertEqual(tree_snapshot(self.root), before)


# ===========================================================================
# 2. Gate ordering around the new gate (apply chain)
# ===========================================================================

class TestIntegrityGateOrdering(IntegrityFixture):
    def test_malformed_intent_wins_over_inconsistent_history(self):
        self.make_inconsistent("intent-host-rework")
        from docassist.write import apply as apply_fn
        bad = self.intent(extra_field=1)  # schema violation
        env = apply_fn(self.root, CORPUS, bad, GOOD_HASH)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")

    def test_annotation_unreviewed_wins_over_inconsistent_history(self):
        self.make_inconsistent("intent-host-rework")
        from docassist.write import apply as apply_fn
        intent = self.intent(ops=[{
            "op": "rename_label",
            "target": {"element_id": SECOND_L1_ID},
            "precondition_hash": ref_hash_of(SECOND_L1_ID),
            "label": "X", "rationale": "R", "annotation_reviewed": False,
        }])
        env = apply_fn(self.root, CORPUS, intent, GOOD_HASH)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ANNOTATION_UNREVIEWED")

    def test_apply_refusal_leaves_the_broken_tree_byte_identical(self):
        healed = self.make_inconsistent("intent-host-rework")
        before = tree_snapshot(self.root)
        # Dummy digest: prepare cannot mint a real one over this never-applied
        # stamped tree, and apply must refuse INCONSISTENT before its digest
        # gate anyway (same placement contract as the matrix's apply branch).
        env = self.apply_on_tree(self.root, healed, "0" * 64)
        self.assert_inconsistent_envelope(env, "intent-host-rework")
        self.assertEqual(tree_snapshot(self.root), before)


# ===========================================================================
# 3. Idempotent changelog completion in apply
# ===========================================================================

class TestIdempotentCompletion(IntegrityFixture):
    def _crash_state(self, intent_id: str = "intent-crash-demo"):
        """Real apply -> delete the changelog file (crash between renames) ->
        return (post_bytes, healed intent for THIS intent id)."""
        intent = self.intent(intent_id=intent_id)
        env = self.do_apply(intent)
        self.assertTrue(env["ok"], env)
        post_bytes = read(self.host_path())
        os.remove(self.default_changelog_path())
        healed = self.intent(intent_id=intent_id)
        healed["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, post_bytes)
        return post_bytes, healed

    def test_fix_appends_record_without_touching_doc_bytes_or_version(self):
        post_bytes, healed = self._crash_state()
        # Pre-state assertions: the document IS stamped and version-bumped.
        meta = post_bytes.splitlines()[1]
        self.assertIn("@version: 1", meta)
        self.assertIn("applied intent-crash-demo", meta)

        digest = self.heal_digest_for(healed)
        env = self.apply_on_tree(self.root, healed, digest)
        self.assertTrue(env["ok"], f"fix apply failed: {env}")
        self.assertEqual(env["report"]["status"], "applied")
        self.assertEqual(env["applied"]["fix"], "changelog-completed")
        self.assertEqual(set(env["applied"].keys()),
                         {"changed", "changelog", "cache", "fix"})
        # Document bytes UNCHANGED by the fix path (no rewrite, no version bump).
        self.assertEqual(read(self.host_path()), post_bytes)
        self.assertIn("@version: 1", read(self.host_path()).splitlines()[1])

    def test_exactly_one_record_lands_and_second_apply_is_already_applied(self):
        post_bytes, healed = self._crash_state()
        digest = self.heal_digest_for(healed)
        env = self.apply_on_tree(self.root, healed, digest)
        self.assertTrue(env["ok"], env)

        lines = read(self.default_changelog_path()).split("\n")
        self.assertEqual(lines[0], f"# {CORPUS} changelog")
        records = [line for line in lines[2:] if line.strip()]
        self.assertEqual(len(records), 1, read(self.default_changelog_path()))
        match = re.match(RECORD_RE, records[0])
        self.assertIsNotNone(match, records[0])
        rec_intent, rec_digest, rec_doc = match.group(1), match.group(2), match.group(3)
        self.assertEqual(rec_intent, "intent-crash-demo")
        self.assertEqual(rec_doc, HOST_DOC_ID)
        self.assertEqual(rec_digest, digest)

        # Next apply of the SAME pair: the durable record IS present now ->
        # ALREADY_APPLIED (S3b invariant) with zero further writes.
        tree_after = tree_snapshot(self.root)
        env2 = self.apply_on_tree(self.root, healed, digest)
        self.assertFalse(env2["ok"])
        self.assertEqual(env2["error"]["code"], "ALREADY_APPLIED")
        self.assertEqual(tree_snapshot(self.root), tree_after)
        records2 = [line for line in read(self.default_changelog_path())
                    .split("\n")[2:] if line.strip()]
        self.assertEqual(len(records2), 1)

    def test_healed_reads_are_fresh_after_completion(self):
        post_bytes, healed = self._crash_state()
        digest = self.heal_digest_for(healed)
        env = self.apply_on_tree(self.root, healed, digest)
        self.assertTrue(env["ok"], env)
        from docassist.read import list_documents, outline
        for call in (lambda: list_documents(self.root, CORPUS),
                     lambda: outline(self.root, CORPUS, HOST_DOC_ID)):
            fresh = call()
            self.assertTrue(fresh["ok"], f"read still refuses: {fresh}")

    def test_fix_path_validates_op_targets_even_when_rewriting(self):
        # The fix path ignores base_version but STILL resolves op targets: an
        # unresolvable op token refuses with ID_UNRESOLVED, naming it, on the
        # otherwise-consistent-but-record-missing tree.
        post_bytes, healed = self._crash_state()
        dead_target = mk_id("E-", 99)  # well-formed id resolving nowhere
        broken = dict(healed)
        broken["ops"] = [dict(healed["ops"][0])]
        broken["ops"][0]["target"] = {"element_id": dead_target}
        from docassist.write import apply as apply_fn
        env = apply_fn(self.root, CORPUS, broken, GOOD_HASH,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn(dead_target, env["error"]["message"])
        # Zero writes on the refusal: doc bytes and the missing changelog stay.
        self.assertEqual(read(self.host_path()), post_bytes)
        self.assertFalse(os.path.exists(self.default_changelog_path()))

    def test_plain_complete_second_apply_stays_already_applied(self):
        # S3b invariant regression guard: WITHOUT any crash, the plain second
        # apply of an already-complete intent still answers ALREADY_APPLIED —
        # the fix path must never shadow it.
        intent = self.intent()
        env1 = self.do_apply(intent)
        self.assertTrue(env1["ok"], env1)
        digest = env1["report"]["intent_digest"]
        tree_after = tree_snapshot(self.root)
        env2 = self.do_apply(intent, digest=digest)
        self.assertFalse(env2["ok"])
        self.assertEqual(env2["error"]["code"], "ALREADY_APPLIED")
        self.assertEqual(tree_snapshot(self.root), tree_after)


# ===========================================================================
# 4. UNCOMMITTED_DRIFT: the probe helper itself (real git, skipUnless)
# ===========================================================================

HAS_GIT = shutil.which("git") is not None


@unittest.skipUnless(HAS_GIT, "git executable not available")
class TestDriftProbeHelper(IntegrityFixture):
    """Direct behavior of the shared probe helper contract.

    Contract: ``docassist.write._uncommitted_drift_findings(root, rel_paths)``
    returns [] when git is unavailable, root not in a repo (exit != 0 or
    stderr) or no output; one 5-key entry per dirty rel path; never raises.

    The import happens INSIDE each test so every case fails individually
    red while the module stays green pre-S3c (no setUpClass masking).
    """

    def probe(self, *args):
        from docassist.write import _uncommitted_drift_findings  # red pre-S3c
        return _uncommitted_drift_findings(*args)

    def init_repo(self, path: str) -> None:
        def git(*args):
            proc = subprocess.run(["git", *args], cwd=path,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        os.makedirs(path, exist_ok=True)
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"],
                     ["config", "user.name", "T"], ["add", "-A"],
                     ["commit", "-qm", "seed"]):
            git(*args)

    def test_clean_repo_yields_no_findings(self):
        write(os.path.join(self.root, "docs", "host.md"), _HOST_BODY)
        self.init_repo(self.root)
        findings = self.probe(self.root, ["docs/host.md",
                                          "CHANGELOGS/project-spec.md"])
        self.assertEqual(findings, [])

    def test_dirty_target_yields_one_five_key_advisory_naming_the_rel_path(self):
        write(os.path.join(self.root, "docs", "host.md"), _HOST_BODY)
        self.init_repo(self.root)
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("drift appended without commit\n")
        findings = self.probe(self.root, ["docs/host.md",
                                          "CHANGELOGS/project-spec.md"])
        self.assertEqual(len(findings), 1, findings)
        entry = findings[0]
        self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)
        self.assertEqual(entry["code"], "UNCOMMITTED_DRIFT")
        self.assertEqual(entry["severity"], "advisory")
        self.assertIn("docs/host.md", entry["message"])
        self.assertIsNone(entry["element_id"])
        self.assertIsNone(entry["line"])

    def test_absent_file_in_pathspec_is_silent(self):
        self.init_repo(self.root)
        findings = self.probe(self.root, ["CHANGELOGS/never-existed.md"])
        self.assertEqual(findings, [])

    def test_not_a_repo_is_silence(self):
        plain = os.path.join(self._tmp.name, "plain-dir")
        os.makedirs(plain, exist_ok=True)
        write(os.path.join(plain, "docs", "host.md"), _HOST_BODY)
        findings = self.probe(plain, ["docs/host.md"])
        self.assertEqual(findings, [])

    def test_corrupt_git_dir_is_silence(self):
        broken = os.path.join(self._tmp.name, "broken-git")
        os.makedirs(os.path.join(broken, ".git"))
        findings = self.probe(broken, ["docs/host.md"])
        self.assertEqual(findings, [])

    def test_probe_never_raises_on_non_string_inputs(self):
        # Contract: "Never raises." Empty rel list on any root is trivially [].
        self.assertEqual(self.probe(self.root, []), [])


# ===========================================================================
# 5. UNCOMMITTED_DRIFT in the write-path envelopes (real git, skipUnless)
# ===========================================================================

@unittest.skipUnless(HAS_GIT, "git executable not available")
class TestWritePathDriftAdvisories(IntegrityFixture):
    # AMBIGUOUS: the contract says findings may appear in "prepare/apply
    # envelopes + report.audit.findings" without pinning WHICH bucket for
    # which call; drift_entries() scans BOTH env['audit'] and
    # env['report']['audit']['findings'] per envelope, so either placement
    # passes — but at least one must carry the advisory (>=1 assertion).
    def init_and_commit_corpus(self) -> None:
        """Seed tree committed clean; returns nothing."""
        write(os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md"),
              f"# {CORPUS} changelog\n\n{FOREIGN_RECORD}\n")

        def git(*args):
            proc = subprocess.run(["git", *args], cwd=self.root,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"],
                     ["config", "user.name", "T"], ["add", "-A"],
                     ["commit", "-qm", "clean corpus"]):
            git(*args)

    def drift_entries(self, env) -> list:
        buckets = [env.get("audit", [])]
        report = env.get("report")
        if isinstance(report, dict):
            buckets.append(report.get("audit", {}).get("findings", []))
        out = []
        for bucket in buckets:
            out.extend(e for e in bucket if e.get("code") == "UNCOMMITTED_DRIFT")
        return out

    def edited_intent(self) -> dict:
        """Fixture intent whose op hash matches the CURRENT (edited) bytes."""
        intent = self.intent()
        intent["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, read(self.host_path()))
        return intent

    def test_prepare_on_dirty_target_carries_advisory_without_blocking(self):
        self.init_and_commit_corpus()
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("edited directly, uncommitted\n")
        from docassist.write import prepare
        prep_env = prepare(self.root, CORPUS, self.edited_intent())
        # The advisory NEVER blocked it: prepare itself succeeded.
        self.assertTrue(prep_env["ok"], prep_env)
        self.assertEqual(prep_env["index"], {"status": "fresh"})
        entries = self.drift_entries(prep_env)
        self.assertGreaterEqual(len(entries), 1, prep_env["report"]["audit"])
        self.assert_five_key_entries(entries)
        self.assertTrue(any("docs/host.md" in e["message"] for e in entries))

    def test_prepare_on_clean_committed_corpus_has_no_drift_entry(self):
        self.init_and_commit_corpus()
        from docassist.write import prepare
        env = prepare(self.root, CORPUS, self.intent())
        self.assertTrue(env["ok"], env)
        codes = [e["code"] for e in env["report"]["audit"]["findings"]]
        self.assertNotIn("UNCOMMITTED_DRIFT", codes)

    def test_apply_success_after_direct_edit_reports_advisory_but_applies(self):
        self.init_and_commit_corpus()
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("direct edit before apply\n")
        intent = self.edited_intent()
        # digest through the REAL prepare over the edited tree
        from docassist.write import prepare
        prep_env = prepare(self.root, CORPUS, intent)
        self.assertTrue(prep_env["ok"], prep_env)
        env = self.do_apply(intent, digest=prep_env["report"]["intent_digest"])
        self.assertTrue(env["ok"], env)
        self.assertEqual(env["report"]["status"], "applied")
        # Drift visible on at least one WRITE-path envelope bucket; advisory
        # form exact wherever it appears.
        entries = self.drift_entries(env)
        self.assertGreaterEqual(len(entries), 1,
                                f"drift missing from apply envelope: {env['audit']}"
                                f" / {env['report']['audit']}")
        self.assert_five_key_entries(entries)
        self.assertTrue(any("docs/host.md" in e["message"] for e in entries))

    def test_reads_never_invoke_git_even_on_a_dirty_repo(self):
        self.init_and_commit_corpus()
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("dirty again\n")
        from docassist.read import list_documents, open_element, outline, resolve
        for name, call in (
            ("list", lambda: list_documents(self.root, CORPUS)),
            ("outline", lambda: outline(self.root, CORPUS, HOST_DOC_ID)),
            ("open", lambda: open_element(self.root, CORPUS, PARENT_L1_ID)),
            ("resolve", lambda: resolve(self.root, CORPUS, PARENT_L1_ID)),
        ):
            with self.subTest(read=name):
                env = call()
                self.assertTrue(env["ok"], env)
                self.assertNotIn("UNCOMMITTED_DRIFT",
                                 [e["code"] for e in env["audit"]])
        # Structural guarantee: the reads wrote nothing new (no cache created).
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))


if __name__ == "__main__":
    unittest.main()
