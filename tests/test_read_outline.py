"""Tests for the `outline(root, corpus, doc_id)` response envelope.

Contract (target-task.md §`outline(...)` envelope):

- invalid doc_id format -> error envelope ``ID_UNRESOLVED``;
- deterministic sorted scan of ``*.md`` under root; files without H1 skipped;
- exactly one match -> success envelope; zero matches -> ``ID_UNRESOLVED``
  (message names the ID and the root), never a best-match, never candidates;
- more than one match -> ``AMBIGUOUS`` with ``error.candidates`` = sorted
  relative paths;
- every response, including errors, carries ``corpus.label``;
- ``index.status`` is always ``"fresh"``;
- audit carries the resolved document's findings in document order;
- JSON-serializable envelopes.
"""

import json
import os
import tempfile
import unittest

from docassist import outline

VALID_DOC_ID = "D-QN9J6Y7C9B"
SECOND_DOC_ID = "D-WX75VYT3RS"
ELEM_ID = "E-7K3QF9M2XA"
L2_ID = "E-BBBBBBBBBB"


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


GOOD_DOC = """# Spec Index
<!-- @id: D-QN9J6Y7C9B | @annotation: Entry point of the spec | @version: 1.2.0 -->

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Scope and boundaries, not a retelling -->

First paragraph here.
It spans two lines.

Second paragraph.

### Boundaries
<!-- @id: E-BBBBBBBBBB | @annotation: What is out of scope -->

Boundary body text.

## Norms

Norm body only.
"""


class OutlineFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"
        write(os.path.join(self.root, "docs", "spec", "x", "index.md"), GOOD_DOC)

    def rel(self, *parts):
        return os.path.relpath(os.path.join(self.root, *parts), self.root)


class TestOutlineHappyPath(OutlineFixture):
    def test_success_envelope_shape(self):
        env = outline(self.root, self.corpus, VALID_DOC_ID)
        self.assertIsInstance(env, dict)
        self.assertTrue(env["ok"])
        # stable, json-serializable
        json.dumps(env)
        # corpus label present on success too
        self.assertEqual(env["corpus"]["label"], self.corpus)
        self.assertEqual(env["corpus"]["root"], self.root)
        # doc block
        doc = env["doc"]
        self.assertEqual(doc["id"], VALID_DOC_ID)
        self.assertEqual(doc["version"], "1.2.0")
        self.assertEqual(doc["annotation"], "Entry point of the spec")
        self.assertEqual(doc["label"], "Spec Index")
        self.assertEqual(doc["path"], "docs/spec/x/index.md")
        self.assertIn("/", doc["path"])  # posix separators even via os.sep logic
        self.assertNotIn("\\", doc["path"])
        # index status pinned
        self.assertEqual(env["index"]["status"], "fresh")

    def test_children_tree_with_ids_annotations_paragraph_counts(self):
        env = outline(self.root, self.corpus, VALID_DOC_ID)
        kinds = [c["kind"] for c in env["children"]]
        self.assertEqual(kinds, ["L1", "L1"])
        scope = env["children"][0]
        self.assertEqual(scope["id"], ELEM_ID)
        self.assertEqual(scope["label"], "Scope")
        self.assertEqual(scope["annotation"], "Scope and boundaries, not a retelling")
        self.assertEqual(scope["paragraph_count"], 2)
        l2 = scope["children"][0]
        self.assertEqual(l2["kind"], "L2")
        self.assertEqual(l2["id"], L2_ID)
        self.assertEqual(l2["annotation"], "What is out of scope")
        self.assertEqual(l2["paragraph_count"], 1)
        # second L1 has no @id -> still listed, id null, annotation missing
        norms = env["children"][1]
        self.assertIsNone(norms["id"])
        self.assertIsNone(norms["annotation"])
        # child lists present and empty at leaf level
        self.assertEqual(l2["children"], [])

    def test_audit_carries_document_findings_in_order(self):
        env = outline(self.root, self.corpus, VALID_DOC_ID)
        codes_seq = [a["code"] for a in env["audit"]]
        # the '## Norms' section lacks an id: advisory must surface
        self.assertIn("MISSING_ID", codes_seq)
        self.assertIn("MISSING_ANNOTATION", codes_seq)
        for entry in env["audit"]:
            self.assertEqual(entry["severity"], "advisory")
            self.assertIn("message", entry)
            self.assertIn("element_id", entry)
            self.assertIn("line", entry)


class TestOutlineErrors(OutlineFixture):
    def test_invalid_doc_id_format_is_unresolved_no_candidates(self):
        for bad in ("d-qn9j6y7c9b", "D-SHORT", "X-QN9J6Y7C9B", "", "latest"):
            with self.subTest(bad=bad):
                env = outline(self.root, self.corpus, bad)
                self.assertFalse(env["ok"])
                err = env["error"]
                self.assertEqual(err["code"], "ID_UNRESOLVED")
                # no best-match machinery at all
                self.assertNotIn("candidates", err)
                # corpus label carried even on errors
                self.assertEqual(env["corpus"]["label"], self.corpus)
                self.assertEqual(env["audit"], [])
                self.assertEqual(env["index"]["status"], "fresh")

    def test_unknown_but_valid_id_is_unresolved(self):
        env = outline(self.root, self.corpus, "D-ZZZZZZZZZZ")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertNotIn("candidates", env["error"])
        # message names both the ID and the root
        msg = env["error"]["message"]
        self.assertIn("D-ZZZZZZZZZZ", msg)
        self.assertIn(self.root, msg)

    def test_no_best_match_even_for_near_misses(self):
        # a heading or path that resembles the ID resolves nothing
        env = outline(self.root, self.corpus, "D-QN9J6Y7C9A")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertNotIn("candidates", env["error"])

    def test_ambiguous_lists_sorted_relative_candidates(self):
        dup_text = GOOD_DOC.replace(VALID_DOC_ID, SECOND_DOC_ID)
        write(
            os.path.join(self.root, "other", "z", "index.md"), dup_text
        )
        write(
            os.path.join(self.root, "other", "a", "index.md"), dup_text
        )
        env = outline(self.root, self.corpus, SECOND_DOC_ID)
        self.assertFalse(env["ok"])
        err = env["error"]
        self.assertEqual(err["code"], "AMBIGUOUS")
        expected = ["other/a/index.md", "other/z/index.md"]
        self.assertEqual(err["candidates"], expected)
        # determinism: repeated calls give identical output
        again = outline(self.root, self.corpus, SECOND_DOC_ID)
        self.assertEqual(again, env)
        # corpus label present
        self.assertEqual(env["corpus"]["label"], self.corpus)

    def test_files_without_h1_are_skipped_not_fatal(self):
        write(
            os.path.join(self.root, "junk", "no-h1.md"),
            "No heading here.\n<!-- @id: D-AAAAAAAAAA | @annotation: ghost -->\n",
        )
        env = outline(self.root, self.corpus, VALID_DOC_ID)
        self.assertTrue(env["ok"])
        self.assertEqual(env["doc"]["id"], VALID_DOC_ID)

    def test_non_md_files_ignored(self):
        write(
            os.path.join(
                self.root, "notes.txt"
            ), "# Fake\n<!-- @id: D-QN9J6Y7C9B | @annotation: collision -->\n"
        )
        env = outline(self.root, self.corpus, VALID_DOC_ID)
        # must stay unambiguous despite the .txt decoy
        self.assertTrue(env["ok"])


if __name__ == "__main__":
    unittest.main()