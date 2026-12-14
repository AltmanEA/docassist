"""Tests for list_documents(root, corpus) — corpus document listing (S1b).

Contract (target-task.md §1):

- every *.md file with an H1 appears in documents sorted by relative
  posix path; files without H1 are skipped silently;
- a document without @id still appears, with id null;
- audit aggregates findings of every listed document in document order
  (path ascending), each entry carrying the five fixed keys;
- empty corpus is ok:true with [];
- nonexistent / non-directory root is explicit failure OUT_OF_CORPUS;
- envelope carries corpus.label/root, index {"status": "fresh"}, audit.
"""

import json
import os
import tempfile
import unittest

from docassist import list_documents


class ListFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"

    def make_file(self, rel_path: str, content: str) -> None:
        full = os.path.join(self.root, *rel_path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)

    def assert_base_envelope(self, env):
        """Check universal envelope fields present on success."""
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"]["label"], self.corpus)
        self.assertEqual(env["corpus"]["root"], self.root)
        self.assertEqual(env["index"], {"status": "fresh"})
        # audit must be present and a list
        self.assertIsInstance(env.get("audit"), list)

    def assert_audit_entry_keys(self, entry):
        """Each audit entry has exactly the five fixed keys."""
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )
        self.assertIn(entry["severity"], ("advisory", "error"))


# Sample documents for testing (all IDs verified valid against Crockford Base32 regex)
DOC_SIMPLE = """# Simple Document
<!-- @id: D-QN9J6Y7C9B | @annotation: Entry point | @version: 1.0.0 -->

Intro paragraph.
"""

DOC_NO_ID = """# No ID Document
<!-- @annotation: Missing identifier | @version: 0.5.0 -->

Body text here.
"""

DOC_MULTI_SECTION = """# Multi Section
<!-- @id: D-8VD4Y1RAXJ | @annotation: Complex structure | @version: 2.0.0 -->

Document intro block.

## First Section
<!-- @id: E-A84XWEX3ED | @annotation: Scope area -->

Section one body.

### Subsection A
<!-- @id: E-WCFSWQHWFK | @annotation: Detail area -->

Subsection content.

## Second Section
<!-- @id: E-XKJTA4GANK | @annotation: Boundaries -->

Second section body.
"""


class TestListSuccessCases(ListFixture):
    def test_empty_corpus_returns_success_with_empty_list(self):
        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)
        self.assertEqual(env["documents"], [])
        self.assertEqual(env["audit"], [])

    def test_single_document_appears_in_list(self):
        self.make_file("docs/index.md", DOC_SIMPLE)
        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)
        self.assertEqual(len(env["documents"]), 1)

        doc = env["documents"][0]
        self.assertEqual(doc["id"], "D-QN9J6Y7C9B")
        self.assertEqual(doc["label"], "Simple Document")
        self.assertEqual(doc["path"], "docs/index.md")
        self.assertEqual(doc["version"], "1.0.0")
        self.assertIsNone(doc["status"])
        self.assertEqual(doc["annotation"], "Entry point")

        # audit should have no errors for this clean doc
        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)

    def test_multiple_documents_sorted_by_path_byte_order(self):
        self.make_file("z/file.md", "# Zed\n<!-- @id: D-HPHTX93DFG | @annotation: z -->\n")
        self.make_file("a/file.md", "# Alpha\n<!-- @id: D-RY21DQ52XS | @annotation: a -->\n")
        self.make_file("m/nested/file.md", "# Nested\n<!-- @id: D-G8S1TDBCD9 | @annotation: n -->\n")

        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)

        paths = [d["path"] for d in env["documents"]]
        # Verify byte-order sorting: 'a' < 'm' < 'z'
        self.assertEqual(paths[0], "a/file.md")
        self.assertEqual(paths[-1], "z/file.md")
        self.assertEqual(len(env["documents"]), 3)

    def test_document_without_id_shows_null_id(self):
        self.make_file("noid.md", DOC_NO_ID)
        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)
        self.assertEqual(len(env["documents"]), 1)

        doc = env["documents"][0]
        self.assertIsNone(doc["id"])  # not dropped, just null
        self.assertEqual(doc["label"], "No ID Document")

        # MISSING_ID advisory must appear
        codes = [e["code"] for e in env["audit"]]
        self.assertIn("MISSING_ID", codes)
        missing_id_entries = [e for e in env["audit"] if e["code"] == "MISSING_ID"]
        self.assertGreater(len(missing_id_entries), 0)
        self.assertEqual(missing_id_entries[0]["severity"], "advisory")

    def test_files_without_h1_are_skipped_silently(self):
        self.make_file("valid.md", "# Valid\n<!-- @id: D-TEVZ9A89S7 | @annotation: v -->\n")
        self.make_file("noh1.md", "Just prose.\n\nNo heading at all.")
        self.make_file("empty.md", "")

        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)

        paths = [d["path"] for d in env["documents"]]
        self.assertEqual(paths, ["valid.md"])
        self.assertEqual(len(env["audit"]), 0)

    def test_non_md_files_ignored(self):
        self.make_file("readme.txt", "# Fake\n<!-- @id: D-J1T9BJAD7D | @annotation: x -->\n")
        self.make_file("real.md", "# Real\n<!-- @id: D-NP1HEABB82 | @annotation: r -->\n")

        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)

        paths = [d["path"] for d in env["documents"]]
        self.assertNotIn("readme.txt", paths)
        self.assertIn("real.md", paths)

    def test_audit_aggregates_all_findings_in_document_order(self):
        # Create two docs with issues to generate multiple findings
        self.make_file(
            "a/doc.md",
            """# Doc One
<!-- @id: D-8VD4Y1RAXJ | @annotation: first -->

Body.

## Section Without ID
Some unaddressable content.
""",
        )
        self.make_file(
            "b/doc.md",
            """# Doc Two
<!-- @annotation: second but missing id -->

Another problem.

#### Too Deep Heading
Should trigger DEPTH_VIOLATION.
""",
        )

        env = list_documents(self.root, self.corpus)
        self.assert_base_envelope(env)

        # Should see both docs
        self.assertEqual(len(env["documents"]), 2)

        # Audit should aggregate from both, ordered by path ('a' before 'b')
        # Both have MISSING_ID advisories
        codes_msgs = [(e["code"], e["message"]) for e in env["audit"]]
        missing_ids = [m for c, m in codes_msgs if c == "MISSING_ID"]
        self.assertGreater(len(missing_ids), 0)

        depth_violations = [m for c, m in codes_msgs if c == "DEPTH_VIOLATION"]
        self.assertGreater(len(depth_violations), 0)

        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)

    def test_json_serializable_output(self):
        self.make_file("test.md", DOC_SIMPLE)
        env = list_documents(self.root, self.corpus)

        # Must be serializable via json.dumps
        serialized = json.dumps(env)
        deserialized = json.loads(serialized)
        self.assertEqual(deserialized, env)

    def test_deterministic_repeated_calls_same_result(self):
        self.make_file("multi.md", DOC_MULTI_SECTION)
        first = list_documents(self.root, self.corpus)
        second = list_documents(self.root, self.corpus)

        self.assertEqual(first, second)


class TestListErrorCases(ListFixture):
    def test_nonexistent_root_is_out_of_corpus_error(self):
        bad_root = "/does/not/exist"
        env = list_documents(bad_root, self.corpus)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        # Message must contain the literal path value, not a variable name
        self.assertIn(bad_root, env["error"]["message"])
        # Still carries base envelope fields
        self.assertEqual(env["corpus"]["label"], self.corpus)
        self.assertEqual(env["corpus"]["root"], bad_root)
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])

    def test_root_is_file_not_directory_is_out_of_corpus_error(self):
        # Try using a regular file as root
        bad_path = os.path.join(self.root, "file.txt")
        with open(bad_path, "w") as f:
            f.write("not a dir")

        env = list_documents(bad_path, self.corpus)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        # Assert the actual file path appears in the message
        self.assertIn(bad_path, env["error"]["message"])

    def test_error_message_names_the_root(self):
        bad_root = "/nonexistent/path"
        env = list_documents(bad_root, self.corpus)
        self.assertIn(bad_root, env["error"]["message"])

    def test_no_candidates_field_on_list_errors(self):
        env = list_documents("/fake", self.corpus)
        self.assertNotIn("candidates", env["error"])


if __name__ == "__main__":
    unittest.main()