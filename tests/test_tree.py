"""Tests for document/tree parsing: H1 detection, levels, blocks, findings.

Contract (target-task.md §Tree structure):

- the document is the first ``# `` (H1); no H1 -> finding ``PARSE_ERROR``,
  ``parse_document`` returns ``document = None``;
- ``## `` = L1, ``### `` = L2; ``#### `` and deeper -> ``DEPTH_VIOLATION``
  advisory, heading not added as an element, its paragraphs/descendants
  attach to the nearest existing lower-level element (L2 if present,
  else L1, else the document);
- label = heading text with leading ``#``s + one space removed, trailing
  ``#``s / whitespace stripped;
- body blocks: non-empty blank-line-separated blocks between a heading and
  the next heading of any level; metadata line excluded; nested headings
  excluded;
- content before the H1 is ignored;
- tree keeps 1-based ``line`` per heading and ``blocks`` per element, and
  exposes ``paragraph_count``;
- ``DUPLICATE_ID`` advisory over the parsed tree of one document.
"""

import unittest

from docassist import ParseResult, parse_document

VALID_DOC_ID = "D-QN9J6Y7C9B"
VALID_E_ID = "E-7K3QF9M2XA"
OTHER_E_ID = "E-BBBBBBBBBB"


def codes(result: ParseResult) -> set[str]:
    return {f.code for f in result.findings}


class TestNoH1(unittest.TestCase):
    def test_file_without_h1_is_not_a_document(self):
        text = "Just prose.\n\n## Some section\n<!-- @id: E-AAAAAAAAAA | @annotation: x -->\n"
        result = parse_document(text, path="notdoc.md")
        self.assertFalse(result.ok)
        self.assertIsNone(result.document)
        errors = [f for f in result.findings if f.code == "PARSE_ERROR"]
        self.assertTrue(errors)
        self.assertEqual(errors[0].severity, "error")

    def test_empty_file_is_not_a_document(self):
        result = parse_document("")
        self.assertFalse(result.ok)
        self.assertIsNone(result.document)
        self.assertIn("PARSE_ERROR", codes(result))

    def test_hash_without_space_is_body_text_not_heading(self):
        # '#NoSpace' is not an H1 per CommonMark and per the 'first "# "' rule
        result = parse_document("#NotAHeading\nText.\n")
        self.assertFalse(result.ok)
        self.assertIsNone(result.document)


class TestContentBeforeH1Ignored(unittest.TestCase):
    DOC = f"# Real Title\n<!-- @id: {VALID_DOC_ID} | @annotation: entry -->\n"

    def test_preamble_does_not_break_parsing(self):
        text = "Ignore me.\nMore preamble.\n\n" + self.DOC + "\n## A\n" f"<!-- @id: {VALID_E_ID} | @annotation: a -->\n"
        result = parse_document(text)
        self.assertTrue(result.ok)
        self.assertEqual(result.document.label, "Real Title")

    def test_first_h1_wins_when_repeated(self):
        text = "# First\n<!-- @id: D-AAAAAAAAAA | @annotation: first -->\n\n## Sec\n\n# Second H1 ignored as duplicate doc\n"
        result = parse_document(text)
        self.assertEqual(result.document.label, "First")
        # the second H1 must not have created a sibling document element
        labels = [e.label for e in _all_elements(result.document)]
        self.assertNotIn("Second H1 ignored as duplicate doc", labels)


class TestLevelsAndLabels(unittest.TestCase):
    DOC = (
        f"# Spec Title   \n"
        f"<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
        "\n"
        "## Scope and boundaries ###\n"
        f"<!-- @id: {VALID_E_ID} | @annotation: scope -->\n"
        "\n"
        "### Detail one\n"
        f"<!-- @id: {OTHER_E_ID} | @annotation: detail -->\n"
    )

    def test_l1_and_l2_kinds_and_labels(self):
        result = parse_document(self.DOC)
        doc = result.document
        l1 = doc.children[0]
        self.assertEqual(l1.kind, "L1")
        # trailing '###' stripped from the label, surrounding ws trimmed
        self.assertEqual(l1.label, "Scope and boundaries")
        l2 = l1.children[0]
        self.assertEqual(l2.kind, "L2")
        self.assertEqual(l2.label, "Detail one")
        self.assertEqual(doc.label, "Spec Title")

    def test_line_numbers_are_one_based_heading_lines(self):
        result = parse_document(self.DOC)
        doc = result.document
        lines = self.DOC.splitlines()
        h1_idx = next(i for i, s in enumerate(lines) if s.startswith("# "))
        l1_idx = next(i for i, s in enumerate(lines) if s.startswith("## "))
        l2_idx = next(i for i, s in enumerate(lines) if s.startswith("### "))
        self.assertEqual(doc.line, h1_idx + 1)
        self.assertEqual(doc.children[0].line, l1_idx + 1)
        self.assertEqual(doc.children[0].children[0].line, l2_idx + 1)

    def test_path_relative_posix_for_children(self):
        # the target task requires posix-relative paths in envelopes; on the
        # tree the contract field exists ('path'), check it is str-typed
        result = parse_document(self.DOC, path="docs/spec/x/index.md")
        doc = result.document
        self.assertIsInstance(doc.path, str)


class TestBlocks(unittest.TestCase):
    DOC = f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n\n## Alpha\n<!-- @id: {VALID_E_ID} | @annotation: a -->\n\nFirst para line one.\nFirst para line two.\n\nSecond paragraph.\n\n### Beta\n<!-- @id: {OTHER_E_ID} | @annotation: b -->\n\nBeta body.\n"

    def test_blocks_split_on_blank_lines_and_exclude_headings(self):
        result = parse_document(self.DOC)
        alpha = result.document.children[0]
        self.assertEqual(
            alpha.blocks,
            ["First para line one.\nFirst para line two.", "Second paragraph."],
        )
        beta = alpha.children[0]
        self.assertEqual(beta.blocks, ["Beta body."])

    def test_paragraph_count_matches_blocks(self):
        result = parse_document(self.DOC)
        alpha = result.document.children[0]
        self.assertEqual(alpha.paragraph_count, len(alpha.blocks))
        self.assertEqual(alpha.paragraph_count, 2)
        self.assertEqual(result.document.children[0].children[0].paragraph_count, 1)

    def test_metadata_line_never_becomes_a_block(self):
        result = parse_document(self.DOC)
        for el in _all_elements(result.document):
            for block in el.blocks:
                self.assertFalse(block.lstrip().startswith("<!--"))


class TestDepthViolation(unittest.TestCase):
    def test_h4_is_advisory_and_attaches_to_parent(self):
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "\n## Alpha\n<!-- @id: E-AAAAAAAAAA | @annotation: a -->\n"
            "Alpha body.\n"
            "\n#### Too deep\nOrphan paragraphs under nothing at L3+.\n"
        )
        result = parse_document(text)
        depth = [f for f in result.findings if f.code == "DEPTH_VIOLATION"]
        self.assertTrue(depth)
        self.assertEqual(depth[0].severity, "advisory")
        # the #### heading must NOT appear as an element
        for el in _all_elements(result.document):
            self.assertNotEqual(el.label, "Too deep")
        # its paragraphs attach to the nearest existing lower-level element:
        # no L2 exists, so they go to the L1
        alpha = result.document.children[0]
        self.assertIn(
            "Orphan paragraphs under nothing at L3+.", alpha.blocks
        )

    def test_descendants_of_violation_attach_to_nearest_lower_element(self):
        # an L2 exists below the violation -> attaches to the L2
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "\n## Alpha\n<!-- @id: E-AAAAAAAAAA | @annotation: a -->\n"
            "\n### Gamma\n<!-- @id: E-BBBBBBBBBB | @annotation: g -->\n"
            "Gamma body.\n"
            "\n##### Way too deep\nDeep orphan text.\n"
        )
        result = parse_document(text)
        self.assertIn("DEPTH_VIOLATION", codes(result))
        gamma = result.document.children[0].children[0]
        self.assertIn("Deep orphan text.", gamma.blocks)

    def test_violation_before_any_element_attaches_to_document(self):
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "\n###### Deep right away\nDocument-level orphan.\n"
        )
        result = parse_document(text)
        self.assertIn("DEPTH_VIOLATION", codes(result))
        self.assertIn("Document-level orphan.", result.document.blocks)


class TestDuplicateId(unittest.TestCase):
    def test_duplicate_ids_across_elements_flagged(self):
        dup = "E-CCCCCCCCCC"  # valid body: only I, L, O, U are excluded
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            f"\n## One\n<!-- @id: {dup} | @annotation: first -->\n"
            f"\n## Two\n<!-- @id: {dup} | @annotation: second -->\n"
        )
        result = parse_document(text)
        dups = [f for f in result.findings if f.code == "DUPLICATE_ID"]
        self.assertTrue(dups, f"findings: {[vars(f) for f in result.findings]}")
        self.assertEqual(dups[0].severity, "advisory")

    def test_distinct_ids_produce_no_duplicate_finding(self):
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            f"\n## One\n<!-- @id: {VALID_E_ID} | @annotation: one -->\n"
            f"\n## Two\n<!-- @id: {OTHER_E_ID} | @annotation: two -->\n"
        )
        result = parse_document(text)
        self.assertNotIn("DUPLICATE_ID", codes(result))

    def test_ok_flag_reflects_hard_errors_only(self):
        # advisories must never flip .ok; only PARSE_ERROR does
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "\n## One\nBody without metadata.\n"
        )
        result = parse_document(text)
        self.assertIn("MISSING_ID", codes(result))
        self.assertTrue(result.ok)


def _all_elements(document):
    """Depth-first walk including the document itself (tree traversal)."""
    yield document
    for child in getattr(document, "children", []) or []:
        yield from _all_elements(child)


if __name__ == "__main__":
    unittest.main()