"""Tests for open_element(root, corpus, element_id) — opening one element by ID (S1b).

Contract (target-task.md §2):

- resolution searches every structural element (document root, L1, L2);
- ancestors are root-first with the element itself excluded;
- body joins blocks with "\n\n", excludes headings and metadata line;
  document body is intro only, not whole file;
- paragraph_count == len(blocks);
- invalid format / zero matches -> ID_UNRESOLVED;
- duplicate ID (possibly in same file) -> AMBIGUOUS with sorted candidates;
- audit = owning document's findings.
"""

import json
import os
import tempfile
import unittest

from docassist import open_element


class OpenFixture(unittest.TestCase):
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
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"]["label"], self.corpus)
        self.assertEqual(env["corpus"]["root"], self.root)
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertIsInstance(env.get("audit"), list)

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )


# Comprehensive test documents with ALL verified Crockford Base32 IDs
COMPLEX_DOC = """# Complex Document
<!-- @id: D-QC2KJQD7RP | @annotation: Main entry | @version: 1.0.0 -->

Document introduction block here.
This spans two lines.

## First Section
<!-- @id: E-XAAZQ4Y4VG | @annotation: Scope area -->

First section first para.
More text in same para.

Second paragraph of first section.

### Subsection Alpha
<!-- @id: E-7368SSPA5X | @annotation: Detail A -->

Alpha subsection body.

### Subsection Beta
<!-- @id: E-CX5B5QZK32 | @annotation: Detail B -->

Beta subsection body.

## Second Section
<!-- @id: E-XK0ZNR47SN | @annotation: Boundaries -->

Only second section content.
"""

L2_ONLY_DOC = """# L2 Only Doc
<!-- @id: D-G8S1TDBCD9 | @annotation: No L1s but has L2 -->

Intro text.

### Deep Orphan Level Two
<!-- @id: E-XKJTA4GANK | @annotation: No parent L1 exists -->

Orphan L2 content attaches to nearest lower element.
"""

DUPLICATE_ID_DOC = """# Duplicate IDs
<!-- @id: D-RY21DQ52XS | @annotation: Testing ambiguity -->

## Section One
<!-- @id: E-WCFSWQHWFK | @annotation: First occurrence -->

One body.

## Section Two  
<!-- @id: E-WCFSWQHWFK | @annotation: Same ID again -->

Two body.
"""


class TestOpenSuccessCases(OpenFixture):
    def test_document_root_has_empty_ancestors_array(self):
        self.make_file("doc.md", COMPLEX_DOC)
        
        env = open_element(self.root, self.corpus, "D-QC2KJQD7RP")
        self.assert_base_envelope(env)

        elem = env["element"]
        self.assertEqual(elem["kind"], "document")
        self.assertEqual(elem["id"], "D-QC2KJQD7RP")
        self.assertEqual(elem["label"], "Complex Document")
        self.assertEqual(elem["annotation"], "Main entry")
        
        # Ancestors must be empty for document root
        self.assertEqual(elem["ancestors"], [])

        # Body should be intro only (between H1 metadata and first L1)
        expected_intro = "Document introduction block here.\nThis spans two lines."
        self.assertEqual(elem["body"], expected_intro)
        self.assertEqual(elem["paragraph_count"], 1)

    def test_l1_element_has_one_ancestor_document(self):
        self.make_file("doc.md", COMPLEX_DOC)

        env = open_element(self.root, self.corpus, "E-XAAZQ4Y4VG")
        self.assert_base_envelope(env)

        elem = env["element"]
        self.assertEqual(elem["kind"], "L1")
        self.assertEqual(elem["id"], "E-XAAZQ4Y4VG")

        ancestors = elem["ancestors"]
        self.assertEqual(len(ancestors), 1)
        self.assertEqual(ancestors[0]["kind"], "document")
        self.assertEqual(ancestors[0]["id"], "D-QC2KJQD7RP")
        self.assertEqual(ancestors[0]["label"], "Complex Document")

        # Body should contain both paragraphs joined with double newline
        self.assertIn("First section first para.", elem["body"])
        self.assertIn("More text in same para.", elem["body"])
        self.assertIn("Second paragraph of first section.", elem["body"])
        self.assertNotIn("#", elem["body"])  # no heading characters

    def test_l2_element_has_two_ancestors_document_and_l1(self):
        self.make_file("doc.md", COMPLEX_DOC)

        env = open_element(self.root, self.corpus, "E-7368SSPA5X")
        self.assert_base_envelope(env)

        elem = env["element"]
        self.assertEqual(elem["kind"], "L2")

        ancestors = elem["ancestors"]
        self.assertEqual(len(ancestors), 2)
        # Root-first order
        self.assertEqual(ancestors[0]["kind"], "document")
        self.assertEqual(ancestors[1]["kind"], "L1")
        self.assertEqual(ancestors[0]["id"], "D-QC2KJQD7RP")
        self.assertEqual(ancestors[1]["id"], "E-XAAZQ4Y4VG")

        # Body should exclude heading and metadata
        self.assertEqual(elem["body"], "Alpha subsection body.")
        self.assertEqual(elem["paragraph_count"], 1)

    def test_body_never_contains_metadata_line_or_heading(self):
        self.make_file("doc.md", COMPLEX_DOC)

        # Test multiple elements' bodies don't leak structure
        for eid in ["D-QC2KJQD7RP", "E-XAAZQ4Y4VG", "E-7368SSPA5X"]:
            with self.subTest(eid=eid):
                env = open_element(self.root, self.corpus, eid)
                self.assert_base_envelope(env)

                body = env["element"]["body"]
                self.assertNotIn("# ", body)  # no H1/H2/H3 markers
                self.assertNotIn("<!--", body)  # no HTML comments (metadata)
                self.assertFalse(body.startswith("@"))  # no field names

    def test_paragraph_count_matches_number_of_blocks_in_body(self):
        self.make_file("doc.md", COMPLEX_DOC)

        env = open_element(self.root, self.corpus, "E-XAAZQ4Y4VG")
        self.assert_base_envelope(env)

        elem = env["element"]
        body_blocks = elem["body"].split("\n\n") if elem["body"] else []
        self.assertEqual(elem["paragraph_count"], len(body_blocks))

    def test_document_body_is_intro_not_whole_file(self):
        self.make_file("doc.md", COMPLEX_DOC)

        env = open_element(self.root, self.corpus, "D-QC2KJQD7RP")
        self.assert_base_envelope(env)

        elem = env["element"]
        # Intro is between metadata line and first ## heading
        self.assertIn("Document introduction block here.", elem["body"])
        # But NOT sections below
        self.assertNotIn("First Section", elem["body"])
        self.assertNotIn("Subsection", elem["body"])

    def test_orphan_l2_attaches_to_nearest_lower_element_in_tree(self):
        self.make_file("orphan.md", L2_ONLY_DOC)

        # The orphan L2 without an L1 parent will attach to document
        # Its ancestor chain should show [document]
        env = open_element(self.root, self.corpus, "E-XKJTA4GANK")
        self.assert_base_envelope(env)

        elem = env["element"]
        self.assertEqual(elem["kind"], "L2")

        ancestors = elem["ancestors"]
        # Should have exactly one ancestor: the document
        self.assertEqual(len(ancestors), 1)
        self.assertEqual(ancestors[0]["kind"], "document")

    def test_audit_carries_owning_documents_findings(self):
        # Create a doc that generates MISSING_ID on some sections
        self.make_file(
            "missing.md",
            """# Missing Some Metadata
<!-- @annotation: Entry point missing id | @version: 0.1.0 -->

Intro.

## Normal Section
<!-- @id: E-NWWK9C0B98 | @annotation: good -->

Good section.

## Bad Section Without Anything
Bad section content.
""",
        )

        env = open_element(self.root, self.corpus, "E-NWWK9C0B98")
        self.assert_base_envelope(env)

        # Audit should include findings from the whole document
        codes = [e["code"] for e in env["audit"]]
        # At minimum should see MISSING_ID for the document
        self.assertIn("MISSING_ID", codes)

        # All entries should have proper keys
        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)

    def test_json_serializable_envelope(self):
        self.make_file("test.md", COMPLEX_DOC)
        env = open_element(self.root, self.corpus, "D-QC2KJQD7RP")

        serialized = json.dumps(env, indent=2)
        deserialized = json.loads(serialized)
        self.assertEqual(deserialized, env)


class TestOpenErrorCases(OpenFixture):
    def test_invalid_id_format_returns_id_unresolved_no_candidates(self):
        bad_ids = ["x-nvalid-id", "", "D-short", "E-IIIIIIIIII", "D-Eeeeeeeee"]
        for bad_id in bad_ids:
            with self.subTest(bad_id=bad_id):
                env = open_element(self.root, self.corpus, bad_id)
                self.assertFalse(env["ok"])
                self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
                self.assertNotIn("candidates", env["error"])
                # Still carries base fields
                self.assertEqual(env["index"], {"status": "fresh"})
                self.assertEqual(env["audit"], [])

    def test_unknown_but_valid_id_is_unresolved_with_message_naming_both(self):
        unknown_id = "D-ZZZZZZZZ99"
        env = open_element(self.root, self.corpus, unknown_id)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        msg = env["error"]["message"]
        self.assertIn(unknown_id, msg)
        self.assertIn(self.root, msg)
        self.assertNotIn("candidates", env["error"])

    def test_duplicate_ids_same_file_return_ambiguous_with_sorted_candidates(self):
        self.make_file("dup.md", DUPLICATE_ID_DOC)

        env = open_element(self.root, self.corpus, "E-WCFSWQHWFK")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")

        candidates = env["error"]["candidates"]
        self.assertEqual(len(candidates), 2)

        # Candidates must have required keys and be sorted by (path, line)
        for cand in candidates:
            self.assertIn("path", cand)
            self.assertIn("line", cand)
            self.assertIn("kind", cand)
            self.assertIn("label", cand)

        paths_lines = [(c["path"], c["line"]) for c in candidates]
        self.assertEqual(paths_lines, sorted(paths_lines))

    def test_duplicate_ids_different_files_sorted_by_path_then_line(self):
        dup_text = DUPLICATE_ID_DOC.replace("E-WCFSWQHWFK", "E-VS2SZVS47K")
        self.make_file("a/dup.md", dup_text)
        self.make_file("b/dup.md", dup_text)

        env = open_element(self.root, self.corpus, "E-VS2SZVS47K")
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")

        candidates = env["error"]["candidates"]
        # Two elements per file, two files -> 4 total candidates
        self.assertEqual(len(candidates), 4)

        # First two entries are from a/dup.md with ascending line numbers
        self.assertEqual(candidates[0]["path"], "a/dup.md")
        self.assertEqual(candidates[1]["path"], "a/dup.md")
        
        # Last two are from b/dup.md
        self.assertEqual(candidates[2]["path"], "b/dup.md")
        self.assertEqual(candidates[3]["path"], "b/dup.md")

        # Whole list equals its own sorted((path, line)) ordering
        paths_lines = [(c["path"], c["line"]) for c in candidates]
        self.assertEqual(paths_lines, sorted(paths_lines))

        # Each candidate object has correct shape
        for cand in candidates:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})

    def test_deterministic_repeated_calls_same_result(self):
        self.make_file("stable.md", COMPLEX_DOC)
        first = open_element(self.root, self.corpus, "E-XAAZQ4Y4VG")
        second = open_element(self.root, self.corpus, "E-XAAZQ4Y4VG")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()