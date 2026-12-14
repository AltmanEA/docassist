"""Tests for strict metadata-line parsing (D2-A) and ID validation (D1-A).

All metadata behaviour is exercised through the public `parse_document`
entry point: a metadata line is the single HTML comment directly below a
heading. Contract under test (target-task.md §Metadata line):

- fields are ``@name: value`` separated by `` | ``;
- ``@id`` absent -> ``MISSING_ID`` advisory, ``id`` stays ``None``;
- ``@annotation`` absent -> ``MISSING_ANNOTATION`` advisory;
- any malformed line -> a ``PARSE_ERROR`` finding AND no field of that
  line is applied (``id = None``, ``annotation = None``, ``replaces = []``);
  never a silent fallback;
- element IDs must start with ``E-``, document IDs with ``D-``;
- annotation is one phrase: non-empty, no ``|`` inside (the separator),
  no ``-->`` inside;
- a blank/absent line below a heading means there is no metadata line at
  all: ``MISSING_ID`` + ``MISSING_ANNOTATION``;
- a line that is not immediately below a heading is body text; a
  comment-like ``<!--``+``@`` line directly below a heading that is
  malformed is ``PARSE_ERROR``, not body.
"""

import re
import unittest

from docassist import Finding, ParseResult, parse_document

ID_RE = re.compile(r"^[DE]-[0-9A-HJKMNP-TV-Z]{10}$")

VALID_ELEMENT_ID = "E-7K3QF9M2XA"   # uppercase Crockford Base32 body
VALID_DOC_ID = "D-QN9J6Y7C9B"


def codes(result: ParseResult) -> set[str]:
    return {f.code for f in result.findings}


def findings_with_code(result: ParseResult, code: str) -> list[Finding]:
    return [f for f in result.findings if f.code == code]


class TestIs_valid_id(unittest.TestCase):
    """D1-A format: ``^[DE]-[0-9A-HJKMNP-TV-Z]{10}$``."""

    def test_reference_regex_agrees_on_examples(self):
        # sanity-check the fixture ids against the contract regex itself
        for value in ("D-7K3QF9M2XA", VALID_DOC_ID):
            self.assertRegex(value, ID_RE)

    def test_prefix_is_rejected(self):
        # wrong prefix letter entirely
        from docassist import is_valid_id

        self.assertFalse(is_valid_id("X-7K3QF9M2XA"))
        self.assertFalse(is_valid_id("F-7K3QF9M2XA"))

    def test_lowercase_and_mixed_case_rejected(self):
        from docassist import is_valid_id

        self.assertFalse(is_valid_id("d-7k3qf9m2xa"))
        self.assertFalse(is_valid_id("D-7k3qf9m2xa"))

    def test_wrong_body_length_rejected(self):
        from docassist import is_valid_id

        self.assertFalse(is_valid_id("D-7K3QF9M2X"))   # 9 chars after prefix
        self.assertFalse(is_valid_id("D-7K3QF9M2XA1"))  # 11 chars
        self.assertFalse(is_valid_id("D-"))             # no body

    def test_crockford_excluded_letters_rejected(self):
        from docassist import is_valid_id

        # I, L, O, U never appear in a Crockford Base32 alphabet position
        self.assertFalse(is_valid_id("D-I-AAAAAA"))  # structural nonsense
        bad_bodies = ["IIAAAAAAAA", "LLLLLLLLLL", "OOOOOOOOOO", "UUUUUUUUUU"]
        for body in bad_bodies:
            self.assertFalse(
                is_valid_id(f"D-{body}"),
                f"excluded letter in body: D-{body}",
            )

    def test_empty_and_garbage_rejected(self):
        from docassist import is_valid_id

        for value in ("", " ", "D- 7K3QF9M2XA", "E-7K3QF9M2XA extra"):
            self.assertFalse(is_valid_id(value))

    def test_no_path_or_label_leakage_in_ids(self):
        # IDs are opaque: anything resembling a path/label form is invalid
        from docassist import is_valid_id

        self.assertFalse(is_valid_id("docs/spec/x/index.md"))
        self.assertFalse(is_valid_id("D-index"))
        self.assertFalse(is_valid_id("/root/D-7K3QF9M2XA"))


class TestParseResultShape(unittest.TestCase):
    def test_parse_result_exposes_ok_document_findings(self):
        result = parse_document("# Title\n")
        self.assertIsInstance(result, ParseResult)
        self.assertIsInstance(result.ok, bool)
        self.assertIsInstance(result.findings, list)
        for f in result.findings:
            self.assertIn(f.severity, ("error", "advisory"))
            self.assertTrue(f.code)
            self.assertTrue(f.message)


class TestValidMetadataLine(unittest.TestCase):
    DOC_TEXT = f"""# Spec Index
<!-- @id: {VALID_DOC_ID} | @annotation: Entry point of the spec | @version: 1.2.0 | @status: draft -->

## Scope
<!-- @id: {VALID_ELEMENT_ID} | @annotation: Scope and boundaries, not a retelling -->

Intro paragraph one.
"""

    def test_valid_line_parses_all_fields(self):
        result = parse_document(self.DOC_TEXT)
        self.assertTrue(result.ok, f"findings: {[vars(f) for f in result.findings]}")
        doc = result.document
        self.assertIsNotNone(doc)
        self.assertEqual(doc.id, VALID_DOC_ID)
        self.assertEqual(doc.kind, "document")
        self.assertEqual(doc.version, "1.2.0")
        self.assertEqual(doc.status, "draft")
        self.assertEqual(findings_with_code(result, "PARSE_ERROR"), [])

    def test_valid_element_line_sets_id_annotation(self):
        result = parse_document(self.DOC_TEXT)
        l1 = result.document.children[0]
        self.assertEqual(l1.id, VALID_ELEMENT_ID)
        self.assertEqual(l1.kind, "L1")
        self.assertEqual(l1.annotation, "Scope and boundaries, not a retelling")
        self.assertNotIn("MISSING_ID", codes(result))
        self.assertNotIn("MISSING_ANNOTATION", codes(result))

    def test_replaces_list_parsed_trimmed(self):
        old1 = "E-AAAABBBB11"
        old2 = "E-CCCCDDDD22"
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "## Child\n"
            f"<!-- @id: {VALID_ELEMENT_ID} | @annotation: c | @replaces: {old1}, {old2} -->\n"
        )
        result = parse_document(text)
        child = result.document.children[0]
        self.assertEqual(child.replaces, [old1, old2])
        self.assertNotIn("PARSE_ERROR", codes(result))

    def test_status_field_only_on_document_not_element(self):
        # @status is a document-only field; on an element it is unknown
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: d -->\n"
            "## Child\n"
            f"<!-- @id: {VALID_ELEMENT_ID} | @annotation: c | @status: draft -->\n"
        )
        result = parse_document(text)
        self.assertIn("PARSE_ERROR", codes(result))


class TestMissingFields(unittest.TestCase):
    def test_missing_id_emits_missing_id_advisory(self):
        text = "# Doc\n<!-- @id: D-QN9J6Y7C9B | @annotation: entry -->\n\n## Child\n<!-- @annotation: no id here -->\n"
        result = parse_document(text)
        missing = findings_with_code(result, "MISSING_ID")
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].severity, "advisory")
        # element remains readable: no PARSE_ERROR for a merely missing id
        self.assertNotIn("PARSE_ERROR", codes(result))
        self.assertIsNone(result.document.children[0].id)

    def test_missing_annotation_emits_advisory_and_stays_readable(self):
        text = f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: entry -->\n\n## Child\n<!-- @id: {VALID_ELEMENT_ID} -->\nBody stays.\n"
        result = parse_document(text)
        missing = findings_with_code(result, "MISSING_ANNOTATION")
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].severity, "advisory")
        child = result.document.children[0]
        self.assertEqual(child.id, VALID_ELEMENT_ID)
        self.assertTrue(result.ok)

    def test_absent_metadata_line_yields_both_advisories(self):
        text = f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: entry -->\n\n## Child\nBody text right away.\n"
        result = parse_document(text)
        self.assertIn("MISSING_ID", codes(result))
        self.assertIn("MISSING_ANNOTATION", codes(result))
        self.assertNotIn("PARSE_ERROR", codes(result))
        child = result.document.children[0]
        self.assertIsNone(child.id)
        self.assertIsNone(child.annotation)

    def test_blank_line_below_heading_means_no_metadata(self):
        text = (
            f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: entry -->\n"
            "\n"
            "## Child\n"
            "\n"
            "Some body after the blank.\n"
        )
        result = parse_document(text)
        self.assertIn("MISSING_ID", codes(result))
        self.assertIn("MISSING_ANNOTATION", codes(result))
        # the blank does not swallow body paragraphs
        blocks = result.document.children[0].blocks
        self.assertEqual(blocks, ["Some body after the blank."])


class TestMalformedMetadataLines(unittest.TestCase):
    """Each branch -> PARSE_ERROR error-finding and NO field applied."""

    BASE = f"# Doc\n<!-- @id: {VALID_DOC_ID} | @annotation: entry -->\n"

    def run_case(self, child_line: str) -> tuple[ParseResult, object]:
        text = self.BASE + f"\n## Child\n{child_line}\nBody.\n"
        result = parse_document(text)
        errors = findings_with_code(result, "PARSE_ERROR")
        self.assertTrue(
            errors, f"expected PARSE_ERROR for line {child_line!r}"
        )
        self.assertTrue(all(e.severity == "error" for e in errors))
        child = result.document.children[0]
        # strictness: nothing from the malformed line is applied
        self.assertIsNone(child.id)
        self.assertIsNone(child.annotation)
        self.assertEqual(child.replaces, [])
        return result, child

    def test_unknown_field(self):
        self.run_case(
            f"<!-- @id: {VALID_ELEMENT_ID} | @owner: alice -->"
        )

    def test_duplicate_field(self):
        self.run_case(
            f"<!-- @id: {VALID_ELEMENT_ID} | @id: {VALID_ELEMENT_ID} | @annotation: x -->"
        )

    def test_invalid_id_syntax(self):
        # lowercase body / wrong length / excluded letters
        self.run_case("<!-- @id: e-7k3qf9m2xa | @annotation: x -->")
        _, _ = self.run_case("<!-- @id: E-SHORT1 | @annotation: x -->")
        _, _ = self.run_case("<!-- @id: E-IIAAAAAAA1 | @annotation: x -->")

    def test_wrong_prefix_d_on_element(self):
        self.run_case(f"<!-- @id: {VALID_DOC_ID} | @annotation: x -->")

    def test_wrong_prefix_e_on_document(self):
        text = f"# Doc\n<!-- @id: {VALID_ELEMENT_ID} | @annotation: entry -->\n"
        result = parse_document(text)
        self.assertIn("PARSE_ERROR", codes(result))
        doc = result.document
        # document-level failure still yields a document skeleton (H1 exists)
        self.assertIsNotNone(doc)
        self.assertIsNone(doc.id)
        self.assertIsNone(doc.annotation)
        self.assertEqual(doc.replaces, [])

    def test_empty_annotation(self):
        self.run_case(f"<!-- @id: {VALID_ELEMENT_ID} | @annotation:  -->")

    def test_annotation_forbidden_substring(self):
        # annotation must be one phrase: no '-->' inside the value
        self.run_case(f"<!-- @id: {VALID_ELEMENT_ID} | @annotation: ends with --> tail -->")

    def test_missing_at_name_form(self):
        # field present but without the '@name:' shape
        self.run_case("<!-- id: E-7K3QF9M2XA | @annotation: x -->")

    def test_whitespace_only_line_is_body_not_error(self):
        # three spaces is not a metadata line; it is empty body whitespace
        text = self.BASE + "\n## Child\n   \nReal body.\n"
        result = parse_document(text)
        self.assertNotIn("PARSE_ERROR", codes(result))
        self.assertIn("MISSING_ID", codes(result))
        self.assertEqual(result.document.children[0].blocks, ["Real body."])

    def test_comment_like_but_malformed_is_error_not_body(self):
        # starts with <!-- and contains @, but malformed -> PARSE_ERROR
        text = self.BASE + "\n## Child\n<!-- @whatever garbage here -->\n"
        result = parse_document(text)
        self.assertIn("PARSE_ERROR", codes(result))
        # it must NOT have been collected as a body block
        self.assertNotIn("<!-- @whatever garbage here -->", result.document.children[0].blocks)

    def test_plain_html_comment_without_at_is_body(self):
        # '<!--' but no '@' directly below heading: ordinary HTML comment,
        # treated as body text, not a metadata attempt
        text = self.BASE + "\n## Child\n<!-- just a note -->\nAfter.\n"
        result = parse_document(text)
        self.assertNotIn("PARSE_ERROR", codes(result))
        self.assertIn("MISSING_ID", codes(result))

    def test_metadata_lookalike_midway_is_body_text(self):
        # not immediately below the heading -> body, never metadata
        text = (
            self.BASE
            + "\n## Child\n"
            "First real paragraph.\n"
            f"<!-- @id: {VALID_ELEMENT_ID} | @annotation: late -->\n"
        )
        result = parse_document(text)
        self.assertNotIn("PARSE_ERROR", codes(result))
        child = result.document.children[0]
        self.assertIsNone(child.id)
        # blocks are blank-line-separated: the look-alike shares one block
        # with the preceding paragraph; assert containment in the joined text
        joined = "\n".join(child.blocks)
        self.assertIn(f"<!-- @id: {VALID_ELEMENT_ID} | @annotation: late -->", joined)


if __name__ == "__main__":
    unittest.main()