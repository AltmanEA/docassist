"""Behavior tests for defect DA-2 — multi-document changelog-stamp false
``INCONSISTENT`` (target-task.md sess-da2-fix; WIP.md "Task: Fix defect DA-2").

Contract under test (target-task.md §Acceptance criteria):

1. MULTI-DOC SCENARIO GREEN: two documents applied sequentially in ONE corpus
   (two ``- intent ...`` records) -> ALL four reads (list/open/outline/resolve)
   on both arms return ok=true; neither document refuses INCONSISTENT. Same
   for three applies across two documents. Pre-fix this reproduces the exact
   DA-2 scenario: head-only matching makes every earlier stamped document a
   false mismatch once a newer record lands below it.

2. CRASH-STATE CONTRACT PRESERVED PER DOCUMENT (not by position): a document
   stamped ``applied X`` while the changelog carries NO record naming X at ANY
   position -> every read + prepare/apply refuse INCONSISTENT with a message
   naming doc_id, the intent id and the word ``changelog``; re-applying the
   same intent heals (``applied.fix == "changelog-completed"``, exactly one
   record appended, document bytes untouched) and the fresh reads afterwards
   answer ok=true.

3. RECORD AT A NON-TAIL POSITION counts: with a proper foreign record BELOW
   it, the stamp's own record on an upper line still satisfies consistency —
   all reads ok=true (the pre-fix head-only code refuses here: this is the
   bug core).

4. FALSE ALREADY_APPLIED EXCLUDED: a record of the intent located anywhere
   that is NOT the tail never converts into a heal, and a plain second apply
   stays ALREADY_APPLIED with zero writes (heal discriminator condition 3
   must use the whole-file predicate too).

5. TRUTHFUL REFUSAL MESSAGE: when records exist but NONE names the stamped
   intent, the INCONSISTENT message must NOT claim the head "names different
   intents"; the missing-file ("the changelog file is missing") and
   no-records-under-H1 ("no records under its H1") reasons keep their current
   wording.

Fixtures mirror tests/test_integrity_s3c.py style: ids via mk_id (distinct
salts; fail-fast pairwise-uniqueness assert; every literal checked through
ID_RE at import). Every digest comes from a REAL prepare run (or the
implementation seam ``intent_digest`` over declared precondition hashes for
heal shapes); trees live in per-test tempdirs. RED against pre-fix code by
design (criteria 1, 3, 4, 5); criteria 2 pin the preserved contract.
"""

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

DOC_A_ID = mk_id("D-", 4)        # first host document
SEC_A_ID = mk_id("E-", 14)       # replace_body target inside DOC_A
DOC_B_ID = mk_id("D-", 9)        # second host document (same corpus)
SEC_B_ID = mk_id("E-", 7)        # replace_body target inside DOC_B

_ALL_FIXTURE_IDS = (DOC_A_ID, SEC_A_ID, DOC_B_ID, SEC_B_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

# Intent ids are free-form lowercase tokens (s3c precedent: "intent-host-rework").
INTENT_A = "intent-a-rework"
INTENT_B = "intent-b-rework"

RECORD_RE = (
    r"^- intent (\S+) digest ([0-9a-f]{64}) doc (\S+) v(\S+)->v(\S+) elements "
    r"(?:[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}|none)"
    r"(?:,(?:[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}|none))*: (.+)$"
)


# -- Fixture documents ---------------------------------------------------------

_DOC_A_BODY = f"""# Doc A
<!-- @id: {DOC_A_ID} | @annotation: first host -->

Intro paragraph.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: first section -->

Body of section one.
"""

_DOC_B_BODY = f"""# Doc B
<!-- @id: {DOC_B_ID} | @annotation: second host -->

Second intro.

## Section One
<!-- @id: {SEC_B_ID} | @annotation: second section -->

Second body.
"""


def make_file(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read_file(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class Da2Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_doc_a(_DOC_A_BODY)
        self.make_doc_b(_DOC_B_BODY)

    # -- tree helpers -------------------------------------------------------

    def path_for(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split("/"))

    def make_doc_a(self, text: str) -> None:
        make_file(self.path_for("docs/a.md"), text)

    def make_doc_b(self, text: str) -> None:
        make_file(self.path_for("docs/b.md"), text)

    def default_changelog_path(self) -> str:
        return self.path_for(f"CHANGELOGS/{CORPUS}.md")

    def record_lines(self) -> list[str]:
        """All markdown record lines currently in the changelog ('' if absent)."""
        path = self.default_changelog_path()
        if not os.path.exists(path):
            return []
        return [line for line in read_file(path).split("\n")[2:] if line.strip()]

    # -- intent builders ------------------------------------------------------

    @staticmethod
    def _subtree_hash(element_id: str, body: str) -> str:
        from docassist.intent import subtree_hash
        from docassist.read import _iter_elements
        from docassist.tree import parse_document

        result = parse_document(body, path="docs/x.md")
        assert result.document is not None
        for el in _iter_elements(result.document):
            if el.id == element_id:
                return subtree_hash(el)
        raise AssertionError(f"element {element_id} missing from fixture tree")

    def intent_a(self, **overrides) -> dict:
        payload = {
            "intent_id": INTENT_A,
            "corpus": CORPUS,
            "doc_id": DOC_A_ID,
            "base_version": "0",
            "summary": "Rework the Doc A section.",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": SEC_A_ID},
                "precondition_hash": self._subtree_hash(SEC_A_ID, _DOC_A_BODY),
                "body": "Rewritten section body.",
                "rationale": "Section text went stale.",
                "annotation_reviewed": False,
            }],
        }
        payload.update(overrides)
        return payload

    def intent_b(self, **overrides) -> dict:
        payload = {
            "intent_id": INTENT_B,
            "corpus": CORPUS,
            "doc_id": DOC_B_ID,
            "base_version": "0",
            "summary": "Rework the Doc B section.",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": SEC_B_ID},
                "precondition_hash": self._subtree_hash(SEC_B_ID, _DOC_B_BODY),
                "body": "Other rewritten section body.",
                "rationale": "Section text went stale.",
                "annotation_reviewed": False,
            }],
        }
        payload.update(overrides)
        return payload

    def do_apply(self, intent: dict, digest: str = None, **kwargs):
        """Prepare-first digest flow (mirrors tests/test_apply.py / s3c)."""
        from docassist.intent import validate_intent
        from docassist.write import apply as apply_fn, prepare

        violations = validate_intent(intent)
        self.assertEqual(violations, [],
                         f"fixture intent violates schema: {violations}")
        if digest is None:
            prep_env = prepare(self.root, CORPUS, intent)
            self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
            digest = prep_env["report"]["intent_digest"]
        kwargs.setdefault("_mint_override", lambda taken: "E-" + "0123456789")
        return apply_fn(self.root, CORPUS, intent, digest, **kwargs)

    def heal_digest_for(self, healed_intent: dict) -> str:
        """Digest recomputed over the CURRENT tree for *healed_intent* through
        the implementation seam ``intent_digest`` (gate-7 formulation; needed
        because the crash-state tree can never pass a pristine prepare)."""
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

    # -- read/write probe sets -----------------------------------------------

    def reads_for_doc_a(self):
        from docassist.read import list_documents, open_element, outline, resolve
        return [
            ("list", lambda: list_documents(self.root, CORPUS)),
            ("open", lambda: open_element(self.root, CORPUS, SEC_A_ID)),
            ("resolve", lambda: resolve(self.root, CORPUS, SEC_A_ID)),
            ("outline", lambda: outline(self.root, CORPUS, DOC_A_ID)),
        ]

    def reads_for_doc_b(self):
        from docassist.read import list_documents, open_element, outline, resolve
        return [
            ("list", lambda: list_documents(self.root, CORPUS)),
            ("open", lambda: open_element(self.root, CORPUS, SEC_B_ID)),
            ("resolve", lambda: resolve(self.root, CORPUS, SEC_B_ID)),
            ("outline", lambda: outline(self.root, CORPUS, DOC_B_ID)),
        ]

    def assert_all_reads_ok(self, intent_id: str):
        for name, call in (self.reads_for_doc_a() + self.reads_for_doc_b()):
            with self.subTest(read=name, subject=intent_id):
                env = call()
                self.assertTrue(env["ok"],
                                f"{name} refused after '{intent_id}' apply: {env}")

    # -- synthetic changelog states --------------------------------------------

    def synthetic_change_log(self, head_content: str) -> None:
        make_file(self.default_changelog_path(), head_content)


# ===========================================================================
# 1. Criterion 1: two/three applies across documents — ALL reads stay green
# ===========================================================================

class TestMultiDocSequentialApplies(Da2Fixture):
    """The exact DA-2 reproduction from WIP.md: apply doc A, apply doc B,
    then EVERY read on both arms answers ok=true."""

    def test_two_applies_across_two_docs_keep_all_reads_green(self):
        env_a = self.do_apply(self.intent_a())
        self.assertTrue(env_a["ok"], env_a)
        env_b = self.do_apply(self.intent_b())
        self.assertTrue(env_b["ok"], env_b)
        # Both records landed...
        self.assertEqual(len(self.record_lines()), 2,
                         read_file(self.default_changelog_path()))
        # ...and NEITHER stamped document trips the integrity gate anymore.
        self.assert_all_reads_ok(INTENT_A)
        self.assert_all_reads_ok(INTENT_B)

    def test_three_applies_across_two_docs_keep_all_reads_green(self):
        env_a1 = self.do_apply(self.intent_a())
        self.assertTrue(env_a1["ok"], env_a1)
        env_b1 = self.do_apply(self.intent_b())
        self.assertTrue(env_b1["ok"], env_b1)
        # Third apply: ANOTHER edit to doc A. The document now sits at version
        # "1" with a rewritten body, so the re-edit intent must declare the
        # CURRENT state (same pattern as
        # test_second_apply_of_non_tail_intent_stays_already_applied): fresh
        # intent_id (a repeat of INTENT_A would be Gate-5 ALREADY_APPLIED),
        # base_version="1", precondition hash over the post-first-apply bytes.
        third = self.intent_a(
            intent_id="intent-a-third-pass",
            base_version="1",
            ops=[{**self.intent_a()["ops"][0],
                  "body": "Third rewrite of the section.",
                  "precondition_hash": self._subtree_hash(
                      SEC_A_ID, read_file(self.path_for("docs/a.md")))}])
        env_a2 = self.do_apply(third)
        self.assertTrue(env_a2["ok"], env_a2)
        self.assertEqual(len(self.record_lines()), 3,
                         read_file(self.default_changelog_path()))
        self.assert_all_reads_ok(INTENT_A)
        self.assert_all_reads_ok("intent-a-third-pass")
        self.assert_all_reads_ok(INTENT_B)


# ===========================================================================
# 2. Criterion 2: crash-state caught PER DOCUMENT regardless of position
# ===========================================================================

class TestCrashStatePerDocument(Da2Fixture):
    def crash_state_with_records_at_any_position(self):
        """Real apply of intent A -> delete the changelog -> hand-write THREE
        foreign records (so 'records exist') with NO record naming intent A at
        ANY position, plus doc B stamped ``applied INTENT_B`` whose OWN record
        is present too. Both documents are then integrity-refused while NEITHER
        is heal-shaped for intent A (A: never-applied version; B: its record
        exists), so the write arm must answer INCONSISTENT and every read
        refuses — mirroring the s3c matrix foreign-head trigger shape exactly.
        Returns (stamped_bytes, healed)."""
        intent = self.intent_a(intent_id=INTENT_A)
        env = self.do_apply(intent)
        self.assertTrue(env["ok"], env)
        stamped = read_file(self.path_for("docs/a.md"))
        os.remove(self.default_changelog_path())
        stamped_b = _DOC_B_BODY.replace(
            "@annotation: second host -->",
            f"@annotation: second host | @changelog: applied {INTENT_B} -->")
        self.make_doc_b(stamped_b)
        # Three foreign records so the head is unambiguously "a different
        # intent" for BOTH stamped documents; NONE names intent A anywhere.
        self.synthetic_change_log(
            f"# {CORPUS} changelog\n\n"
            "- intent other-one digest " + "e" * 64 + f" doc {DOC_B_ID} "
            f"v0->v1 elements none: unrelated earlier change\n"
            f"- intent other-two digest {'b' * 64} doc {DOC_B_ID} "
            f"v1->v2 elements none: middle record, also not intent A\n"
            f"- intent other-three digest {'f' * 64} doc {DOC_B_ID} "
            f"v2->v3 elements none: newest record, still not intent A\n")
        healed = self.intent_a(intent_id=INTENT_A)
        healed["ops"][0]["precondition_hash"] = self._subtree_hash(
            SEC_A_ID, stamped)
        return stamped, healed

    def test_no_record_anywhere_refuses_every_read_and_write(self):
        # READS: every read refuses INCONSISTENT naming doc_id, intent id and
        # the word "changelog". Pre-fix this is ALSO red (doc B's false
        # mismatch outranks in scan order), but never green.
        self.crash_state_with_records_at_any_position()
        for name, call in (self.reads_for_doc_a() + self.reads_for_doc_b()):
            with self.subTest(read=name):
                env = call()
                self.assertFalse(env["ok"], env)
                self.assertEqual(env["error"]["code"], "INCONSISTENT")
                msg = env["error"]["message"]
                self.assertIn(DOC_A_ID, msg)
                self.assertIn(INTENT_A, msg)
                self.assertIn("changelog", msg)
                self.assertEqual(env["audit"], [])

    def minimal_crash_state(self):
        """Single-stamp heal-shaped state: real apply of intent A -> delete
        the changelog -> hand-write TWO unrelated foreign records at any
        positions, NONE naming intent A. Only doc A carries a stamp, so the
        write arm sees an ordinary heal candidate."""
        env = self.do_apply(self.intent_a(intent_id=INTENT_A))
        self.assertTrue(env["ok"], env)
        stamped = read_file(self.path_for("docs/a.md"))
        os.remove(self.default_changelog_path())
        # Only doc A is stamped in this tree: a heal-shaped apply must take
        # the FIX arm (s3c discipline); the single-stamp state keeps the write
        # arm deterministic for the heal assertions below.
        self.synthetic_change_log(
            f"# {CORPUS} changelog\n\n"
            "- intent other-one digest " + "e" * 64 + f" doc {DOC_B_ID} "
            f"v0->v1 elements none: unrelated earlier change\n"
            f"- intent other-two digest {'f' * 64} doc {DOC_B_ID} "
            f"v0->v2 elements none: newest record, still not intent A\n")
        healed = self.intent_a(intent_id=INTENT_A)
        healed["ops"][0]["precondition_hash"] = self._subtree_hash(
            SEC_A_ID, stamped)
        return stamped, healed

    def test_apply_on_never_applied_stamp_refuses_inconsistent(self):
        # WRITE arm on the never-applied minimal state: doc A carries the stamp
        # but version "0" (never really applied), so it is NOT heal-shaped —
        # the integrity gate must answer INCONSISTENT naming doc_id + intent id
        # before any digest check. Criterion 2's apply-refusal clause.
        self.minimal_crash_state_never_applied()
        from docassist.write import apply as apply_fn
        intent = self.intent_a(intent_id=INTENT_A)
        env = apply_fn(self.root, CORPUS, intent, "0" * 64,
                       _mint_override=lambda taken: "E-" + "0123456789")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INCONSISTENT")
        self.assertIn(DOC_A_ID, env["error"]["message"])
        self.assertIn(INTENT_A, env["error"]["message"])

    def minimal_crash_state_never_applied(self):
        """Hand-built never-applied stamp: doc A carries
        ``@changelog: applied INTENT_A`` while its version stays "0" (the
        document NEVER really moved on) and the changelog holds foreign records
        only. NOT heal-shaped (version condition fails), so every read AND the
        write arm answer INCONSISTENT — the s3c missing-record contract."""
        stamped_a = _DOC_A_BODY.replace(
            "@annotation: first host -->",
            f"@annotation: first host | @changelog: applied {INTENT_A} -->")
        self.make_doc_a(stamped_a)
        self.synthetic_change_log(
            f"# {CORPUS} changelog\n\n"
            "- intent other-one digest " + "e" * 64 + f" doc {DOC_B_ID} "
            f"v0->v1 elements none: unrelated earlier change\n"
            f"- intent other-two digest {'f' * 64} doc {DOC_B_ID} "
            f"v0->v2 elements none: newest record, still not intent A\n")

    def test_reapply_same_intent_heals_with_one_record_bytes_untouched(self):
        stamped, healed = self.minimal_crash_state()
        records_before = self.record_lines()
        self.assertEqual(len(records_before), 2)
        digest = self.heal_digest_for(healed)
        env = self.do_apply(healed, digest)
        self.assertTrue(env["ok"], f"heal apply failed: {env}")
        self.assertEqual(env["report"]["status"], "applied")
        self.assertEqual(env["applied"]["fix"], "changelog-completed")
        # Document bytes UNCHANGED by the fix path.
        self.assertEqual(read_file(self.path_for("docs/a.md")), stamped)
        # Exactly ONE record added; the appended record sits BELOW the older
        # two (append-anywhere proven again once the predicate is whole-file).
        records_after = self.record_lines()
        self.assertEqual(len(records_after), 3)
        added = [r for r in records_after if r not in records_before]
        self.assertEqual(len(added), 1, records_after)
        match = re.match(RECORD_RE, added[0])
        self.assertIsNotNone(match, added[0])
        self.assertEqual(match.group(1), INTENT_A)
        self.assertEqual(match.group(3), DOC_A_ID)
        # The three top-level reads answer ok=true on the healed tree (green
        # pre-fix too — only ONE stamp exists here and its record now matches).
        from docassist.read import list_documents, outline, resolve
        for name, call in (("list", lambda: list_documents(self.root, CORPUS)),
                           ("outline", lambda: outline(self.root, CORPUS,
                                                       DOC_A_ID)),
                           ("resolve", lambda: resolve(self.root, CORPUS,
                                                       SEC_A_ID))):
            fresh = call()
            self.assertTrue(fresh["ok"], f"{name} still refuses: {fresh}")


# ===========================================================================
# 3. Criteria 3 + 4: non-tail positions and the ALREADY_APPLIED guard
# ===========================================================================

class TestNonTailPositions(Da2Fixture):
    def build_non_tail_state(self):
        """Hand-build the consistent state directly: doc A stamped applied
        INTENT_A whose record sits ABOVE a newer record of doc B (positions
        swapped vs natural order). Consistency MUST hold by content, not
        position — the pre-fix head-only code refuses here."""
        self.synthetic_change_log(
            f"# {CORPUS} changelog\n\n"
            f"- intent {INTENT_A} digest {'a' * 64} doc {DOC_A_ID} "
            f"v0->v1 elements {SEC_A_ID}: prior complete record for doc A\n"
            f"- intent {INTENT_B} digest {'b' * 64} doc {DOC_B_ID} "
            f"v0->v1 elements {SEC_B_ID}: newer record landing below it\n")
        stamped_a = _DOC_A_BODY.replace(
            "@annotation: first host -->",
            f"@annotation: first host | @changelog: applied {INTENT_A} -->")
        stamped_b = _DOC_B_BODY.replace(
            "@annotation: second host -->",
            f"@annotation: second host | @changelog: applied {INTENT_B} -->")
        self.make_doc_a(stamped_a)
        self.make_doc_b(stamped_b)

    def test_record_above_newer_record_keeps_all_reads_green(self):
        # Criterion 3 (bug core): a record NOT at the tail still counts.
        self.build_non_tail_state()
        self.assert_all_reads_ok(INTENT_A)
        self.assert_all_reads_ok(INTENT_B)

    def test_second_apply_of_non_tail_intent_stays_already_applied(self):
        # Criterion 4: the record of the intent exists at a NON-tail position;
        # the plain second apply must answer ALREADY_APPLIED — never heal,
        # never INCONSISTENT — with zero writes.
        self.build_non_tail_state()
        tree_files = sorted(
            os.path.join(dirpath, name)
            for dirpath, _dirnames, filenames in os.walk(self.root)
            for name in filenames)
        before = [(os.path.relpath(p, self.root), os.path.getsize(p))
                  for p in tree_files]
        intent = self.intent_a(intent_id=INTENT_A)
        intent["base_version"] = "1"  # document already moved on
        intent["ops"][0]["precondition_hash"] = self._subtree_hash(
            SEC_A_ID, read_file(self.path_for("docs/a.md")))
        env = self.do_apply(intent, digest="0" * 64)
        self.assertFalse(env["ok"], env)
        self.assertEqual(env["error"]["code"], "ALREADY_APPLIED")
        self.assertNotEqual(env["error"].get("code"), "INCONSISTENT")
        self.assertNotIn("fix", env.get("applied", {}))
        # Zero writes: identical relative paths and sizes (no record added).
        after = [(os.path.relpath(p, self.root), os.path.getsize(p))
                 for p in sorted(
                     os.path.join(d, n)
                     for d, _dn, fs in os.walk(self.root) for n in fs)]
        self.assertEqual(before, after)
        self.assertEqual(len(self.record_lines()), 2)


# ===========================================================================
# 5. Criterion 4: truthful refusal reason selection
# ===========================================================================

class TestRefusalReasonWording(Da2Fixture):
    def _stamp_and_reason(self, head_content):
        stamped_a = _DOC_A_BODY.replace(
            "@annotation: first host -->",
            f"@annotation: first host | @changelog: applied {INTENT_A} -->")
        self.make_doc_a(stamped_a)
        if head_content is not None:
            self.synthetic_change_log(head_content)
        elif os.path.exists(self.default_changelog_path()):
            os.remove(self.default_changelog_path())
        from docassist.read import list_documents
        env = list_documents(self.root, CORPUS)
        self.assertFalse(env["ok"], env)
        self.assertEqual(env["error"]["code"], "INCONSISTENT")
        return env["error"]["message"]

    def test_records_none_names_intent_does_not_claim_different_head_intents(self):
        # Truthful wording: records EXIST but none names the intent — the
        # message must NOT assert the head "names different intents". Pre-fix
        # this is red because the foreign-head reason fires (head-only check);
        # post-fix it must carry the whole-file reason instead. Doc B stays
        # UNSTAMPED so doc A's own mismatch is always the named subject.
        msg = self._stamp_and_reason(
            f"# {CORPUS} changelog\n\n"
            f"- intent other-one digest {'e' * 64} doc {DOC_B_ID} "
            f"v0->v1 elements {SEC_B_ID}: unrelated earlier change\n"
            f"- intent other-two digest {'f' * 64} doc {DOC_B_ID} "
            f"v1->v2 elements none: newest record only\n")
        self.assertNotIn("different intents", msg)
        self.assertNotIn("head names", msg)
        # Truthful form: records exist AND none names the intent; the fixed
        # envelope anatomy (doc_id + intent id + 'changelog') is kept.
        self.assertIn("record", msg)
        self.assertIn("none", msg)
        self.assertIn(DOC_A_ID, msg)
        self.assertIn(INTENT_A, msg)
        self.assertIn("changelog", msg)

    def test_missing_file_reason_wording_is_preserved(self):
        msg = self._stamp_and_reason(None)
        self.assertIn("the changelog file is missing", msg)
        self.assertNotIn("different intents", msg)

    def test_no_records_under_h1_reason_wording_is_preserved(self):
        msg = self._stamp_and_reason(f"# {CORPUS} changelog\n")
        self.assertIn("no records under its H1", msg)
        self.assertNotIn("different intents", msg)


if __name__ == "__main__":
    unittest.main()