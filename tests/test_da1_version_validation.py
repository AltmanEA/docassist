"""Behavior tests for DA-1: parse-time rejection of a non-integer @version.

Contract under test (target-task.md §Required behavior A–C, operator decision
D-DA1-1 2026-12-17):

(a) METADATA layer — ``parse_metadata_line(..., is_document=True)``: ``@version``
    is valid iff it matches ``^[0-9]+$`` (non-negative decimal counter,
    D-S3-4/A). Malformed values — semver ``"2.2.0"``, empty, whitespace-only,
    negative ``"-1"`` — yield a non-None ``error`` reason naming ``@version``,
    and NO field of the line is applied (the strictness every other field
    branch already has: returned fields carry no values). Absent ``@version``
    stays valid (None; the write path counts it as "0"). Bare integers like
    "7" stay valid and round-trip VERBATIM into ``fields.version``.

(b) TREE layer — ``parse_document`` on a document line carrying ``@version:
    2.2.0`` emits a PARSE_ERROR finding naming ``@version`` and applies no
    field of that line: the document tree exists (has H1) but its identity is
    gone — ``id is None`` and ``version is None`` — exactly like any other
    malformed metadata line. Children still parse.

(c) WRITE layer (the DA-1 reproduction) — ``prepare(root, corpus, intent)``
    over a corpus whose target document carries ``@version: 2.2.0`` returns
    the standard refusal envelope ``ok=false, error.code == "PARSE_ERROR"``
    (decision-4 pre-emption: the malformed line kills the doc's @id and the
    corpus-wide PARSE_ERROR check pre-empts ID_UNRESOLVED) — NEVER the bare
    ``ValueError`` from ``str(int(current_version) + 1)``. Each call is wrapped:
    an exception IS a test failure, never a test error. Same for ``apply``
    (with a schema-valid intent and digest, apply must refuse before ANY
    write). Pre-fix baseline these two are RED (crash / ok=true); the rest of
    this module is green both before and after.

(d) READ consistency — no read-command behavior change vs. any other
    malformed metadata line: ``list_documents`` -> ok:true with the document
    listed, ``id is None``, ``version is None``, audit carrying the file's
    PARSE_ERROR entry; ``open_element`` by a CHILD id inside that document ->
    ok:true with the owning document's PARSE_ERROR in audit; ``outline``/
    ``open_element`` addressed by the document's own id -> ok:false
    ID_UNRESOLVED (strictness precedent: no field applied => the document is
    not addressable). No read ever crashes.

Precondition hashes are computed through the public seams at run time
(``parse_document`` + ``subtree_hash``), per the tests/test_prepare.py
``ref_hash_of`` pattern — never hardcoded — so the same fixture body runs
pre-fix (reaches the crash site) and post-fix (envelope returned).

Fixture ids follow the established mk_id convention (salted, Crockford
Base32-checked, pairwise-uniqueness asserted at import).
"""

import os
import tempfile
import unittest

from docassist.metadata import parse_metadata_line

# -- Fixture identifiers -------------------------------------------------------
# Salts 41/42 are unused by tests/test_prepare.py fixtures; uniqueness among
# THIS module's constants is asserted below.

VERSION_DOC_ID = "D-VF3QBZK7VF"        # document with the malformed counter
VERSION_CHILD_ID = "E-YK8XJ7WH6V"      # child element (parses normally)

_ALL_FIXTURE_IDS = (VERSION_DOC_ID, VERSION_CHILD_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"
GOOD_HASH = "a" * 64  # well-formed placeholder digest for the apply refusal test

# The exact DA-1 reproduction shape: one malformed @version on the document
# line, everything else pristine.
VERSIONED_BAD_DOC = f"""# Spec
<!-- @id: {VERSION_DOC_ID} | @annotation: Entry | @version: 2.2.0 -->
## S1
<!-- @id: {VERSION_CHILD_ID} | @annotation: Scope -->
body
"""

VALID_VERSIONED_DOC = f"""# Spec
<!-- @id: {VERSION_DOC_ID} | @annotation: Entry | @version: 7 -->
## S1
<!-- @id: {VERSION_CHILD_ID} | @annotation: Scope -->
body
"""


def codes(entries) -> list[str]:
    return [e["code"] for e in entries]


def child_subtree_hash(text: str = VERSIONED_BAD_DOC) -> str:
    """Runtime precondition hash of VERSION_CHILD_ID through the public seams
    (parse_document + subtree_hash), per the ref_hash_of pattern."""
    from docassist.intent import subtree_hash
    from docassist.read import _iter_elements
    from docassist.tree import parse_document

    result = parse_document(text, path="docs/host.md")
    assert result.document is not None
    for el in _iter_elements(result.document):
        if el.id == VERSION_CHILD_ID:
            return subtree_hash(el)
    raise AssertionError("child element missing from the fixture tree")


def doc_line(version_field: str) -> str:
    """One document metadata line with the given literal @version value."""
    return (f"<!-- @id: {VERSION_DOC_ID} | @annotation: Entry "
            f"| @version: {version_field} -->")


class TestMetadataVersionValidation(unittest.TestCase):
    """Layer A: parse_metadata_line validates @version as ^[0-9]+$."""

    def test_semver_version_yields_error_naming_version(self):
        fields, error = parse_metadata_line(doc_line("2.2.0"), is_document=True)
        self.assertIsNotNone(error, "semver '@version: 2.2.0' must be rejected")
        self.assertIn("@version", error)

    def test_empty_version_yields_error_naming_version(self):
        fields, error = parse_metadata_line(doc_line(""), is_document=True)
        self.assertIsNotNone(error, "empty '@version:' must be rejected")
        self.assertIn("@version", error)

    def test_whitespace_only_version_is_rejected_like_empty(self):
        # 'value' is stripped before validation, so whitespace collapses to
        # the empty case: still malformed, still naming @version.
        fields, error = parse_metadata_line(doc_line("   "), is_document=True)
        self.assertIsNotNone(error, "whitespace-only '@version:' must be rejected")
        self.assertIn("@version", error)

    def test_negative_version_yields_error_naming_version(self):
        fields, error = parse_metadata_line(doc_line("-1"), is_document=True)
        self.assertIsNotNone(error, "negative '@version: -1' must be rejected")
        self.assertIn("@version", error)

    def test_invalid_version_applies_no_field_of_the_line(self):
        # Strictness shared by every field branch: on error the returned
        # MetadataFields carries NO applied values.
        line = ("<!-- @id: " + VERSION_DOC_ID +
                " | @annotation: Entry | @version: 2.2.0 -->")
        fields, error = parse_metadata_line(line, is_document=True)
        self.assertIsNotNone(error)
        self.assertIsNone(fields.id)
        self.assertIsNone(fields.annotation)
        self.assertIsNone(fields.version)
        self.assertEqual(fields.replaces, [])

    def test_absent_version_stays_valid_none(self):
        # D-S3-4/A: absent @version is valid (None; write counts it as "0").
        line = f"<!-- @id: {VERSION_DOC_ID} | @annotation: Entry -->"
        fields, error = parse_metadata_line(line, is_document=True)
        self.assertIsNone(error)
        self.assertIsNone(fields.version)
        self.assertEqual(fields.id, VERSION_DOC_ID)

    def test_bare_integer_versions_round_trip_verbatim(self):
        for value in ("0", "7"):
            with self.subTest(value=value):
                fields, error = parse_metadata_line(
                    doc_line(value), is_document=True)
                self.assertIsNone(error)
                self.assertEqual(fields.version, value)

    def test_version_field_on_element_line_is_unknown_not_a_counter_case(self):
        # Sanity anchor: @version remains a DOC-only field (unknown on an
        # element line) — the new validation never loosens the field table.
        line = (f"<!-- @id: {VERSION_CHILD_ID} | @annotation: S "
                "| @version: 2.2.0 -->")
        fields, error = parse_metadata_line(line, is_document=False)
        self.assertIsNotNone(error)
        self.assertIn("@version", error)


class TestTreeRejectsMalformedVersion(unittest.TestCase):
    """Layer B: parse_document turns the bad doc line into a discarded line."""

    def test_tree_emits_parse_error_and_applies_no_doc_field(self):
        from docassist.tree import parse_document

        result = parse_document(VERSIONED_BAD_DOC, path="docs/a.md")
        # Has H1: the document tree itself exists.
        self.assertTrue(result.ok)
        self.assertIsNotNone(result.document)
        parse_errors = [f for f in result.findings if f.code == "PARSE_ERROR"]
        self.assertTrue(parse_errors, "malformed @version must emit PARSE_ERROR")
        self.assertTrue(any("@version" in f.message for f in parse_errors),
                        [f.message for f in parse_errors])
        # Strictness: no field of the document line was applied.
        self.assertIsNone(result.document.id)
        self.assertIsNone(result.document.version)
        # Children still parse normally.
        self.assertEqual(len(result.document.children), 1)
        self.assertEqual(result.document.children[0].id, VERSION_CHILD_ID)


class Da1Fixture(unittest.TestCase):
    """Shared fixture root/corpus for the write- and read-layer groups."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file("docs/host.md", VERSIONED_BAD_DOC)

    def make_file(self, rel_path: str, content: str) -> None:
        full = os.path.join(self.root, *rel_path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)

    def intent(self, **overrides) -> dict:
        payload = {
            "intent_id": "intent-da1-refusal",
            "corpus": CORPUS,
            "doc_id": VERSION_DOC_ID,
            "base_version": "2.2.0",  # mirrors the document's declared counter
            "summary": "Replace the scope body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": VERSION_CHILD_ID},
                    "precondition_hash": child_subtree_hash(),
                    "body": "New body.",
                    "rationale": "Stale text.",
                    "annotation_reviewed": False,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def assert_error(self, env, code: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())


class TestWriteRefusesNotCrashes(Da1Fixture):
    """Layer C: the DA-1 reproduction — refusal envelope, never ValueError.

    Every prepare/apply call is wrapped: an escaping exception is recorded as
    a TEST FAILURE (self.fail), so pre-fix code shows red here instead of
    crashing the runner (and pre-fix the envelopes would also be wrong).
    """

    def test_prepare_returns_parse_error_envelope_not_value_error(self):
        from docassist.write import prepare

        try:
            env = prepare(self.root, CORPUS, self.intent(),
                          class_map=(), corpus_roots=())
        except Exception as exc:  # noqa: BLE001 — the whole point of DA-1
            self.fail(f"prepare must refuse with an envelope, not raise "
                      f"{type(exc).__name__}: {exc}")
        self.assert_error(env, "PARSE_ERROR")

    def test_apply_refuses_with_parse_error_before_any_write(self):
        from docassist.write import apply as apply_fn

        try:
            # Gate-5 (doc resolution / PARSE_ERROR pre-emption) fires BEFORE
            # the gate-7 digest compare, so the digest value cannot mask the
            # refusal under test — a placeholder is sufficient here.
            env = apply_fn(self.root, CORPUS, self.intent(), GOOD_HASH,
                           class_map=(), corpus_roots=())
        except Exception as exc:  # noqa: BLE001
            self.fail(f"apply must refuse with an envelope, not raise "
                      f"{type(exc).__name__}: {exc}")
        self.assert_error(env, "PARSE_ERROR")
        # Refusal leaves zero state: nothing written anywhere.
        self.assertFalse(os.path.exists(
            os.path.join(self.root, ".docassist")))
        self.assertFalse(os.path.exists(
            os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")))
        with open(os.path.join(self.root, "docs", "host.md"),
                  encoding="utf-8") as fh:
            self.assertEqual(fh.read(), VERSIONED_BAD_DOC)

    def test_control_valid_integer_version_does_not_preempt_with_parse_error(self):
        # Control proving the refusal above is caused by the MALFORMED
        # counter, not by the fixture itself: with @version: 7 the same
        # corpus+intent proceeds past the gate chain (STALE_PRECONDITION on
        # base_version — NOT PARSE_ERROR, NOT a crash). Stays green
        # pre- and post-fix.
        from docassist.write import prepare

        self.make_file("docs/host.md", VALID_VERSIONED_DOC)
        intent = self.intent(base_version="99")
        try:
            env = prepare(self.root, CORPUS, intent,
                          class_map=(), corpus_roots=())
        except Exception as exc:  # noqa: BLE001
            self.fail(f"valid versioned prepare must not raise "
                      f"{type(exc).__name__}: {exc}")
        self.assertFalse(env["ok"])
        self.assertNotEqual(env["error"]["code"], "PARSE_ERROR")
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION")


class TestReadConsistency(Da1Fixture):
    """Layer D: reads behave exactly like any other malformed metadata line."""

    def test_list_lists_document_with_null_id_and_version_plus_audit(self):
        from docassist import list_documents

        env = list_documents(self.root, CORPUS)
        self.assertTrue(env["ok"], f"list must succeed: {env}")
        self.assertEqual(len(env["documents"]), 1)
        doc = env["documents"][0]
        self.assertIsNone(doc["id"])
        self.assertIsNone(doc["version"])
        parse_entries = [e for e in env["audit"]
                         if e["code"] == "PARSE_ERROR"]
        self.assertTrue(parse_entries, codes(env["audit"]))
        self.assertTrue(any("@version" in e["message"]
                            for e in parse_entries), parse_entries)

    def test_open_child_of_malformed_doc_succeeds_with_doc_audit_entry(self):
        from docassist import open_element

        env = open_element(self.root, CORPUS, VERSION_CHILD_ID)
        self.assertTrue(env["ok"], f"child open must succeed: {env}")
        self.assertEqual(env["element"]["id"], VERSION_CHILD_ID)
        # Owning document's fields were never applied.
        self.assertIsNone(env["doc"]["id"])
        self.assertIsNone(env["doc"]["version"])
        parse_entries = [e for e in env["audit"]
                         if e["code"] == "PARSE_ERROR"]
        self.assertTrue(parse_entries, codes(env["audit"]))
        self.assertTrue(any("@version" in e["message"]
                            for e in parse_entries), parse_entries)

    def test_outline_by_document_own_id_is_id_unresolved(self):
        from docassist import outline

        env = outline(self.root, CORPUS, VERSION_DOC_ID)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn(VERSION_DOC_ID, env["error"]["message"])

    def test_open_by_document_own_id_is_id_unresolved(self):
        from docassist import open_element

        env = open_element(self.root, CORPUS, VERSION_DOC_ID)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn(VERSION_DOC_ID, env["error"]["message"])


if __name__ == "__main__":
    unittest.main()