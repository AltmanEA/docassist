"""Unit tests for the S1d term-usage scan: ``docassist/terms.py``.

Contract (target-task.md §§Conventions/Findings, decisions D-T-1=B′, D-T-2=A,
D-T-3=A, D-T-4=A, D-T-5=A, D-T-6=A, D-T-7=A, D-T-8=A, D-T-9=A, D-T-10=A):

API under test (the Code Author implements it VERBATIM — these names and
signatures are binding):

    build_vocabulary(scan, mapping) -> dict[str, TermEntry]
        case-folded form -> TermEntry; scan: CorpusScan, mapping: class map;
        TermEntry fields: entry_id, canonical, synonyms (list, original case),
        status ('deprecated' or None), path (rel path of glossary doc),
        ordinal (index among glossary entries in deterministic order).

    find_term_findings(parsed, rel_path, mapping, vocabulary) -> list[Finding]
        parsed: ParseResult of one document; mapping: class map; vocabulary
        from build_vocabulary; findings sorted by (line, element_id, code,
        message); [] when the class is not governed/glossary.

    collect_term_stats(scan, mapping, vocabulary) -> dict
        {"terms": [ {id, label, status, synonyms, marked: [{element_id, path}],
                     unmarked_occurrences} ... ],
         "summary": {"entries", "marked_entries", "total_marked",
                     "total_unmarked"}}

A mark is exactly ``<dfn>X</dfn>`` on ONE source line inside an element BODY
block: no attributes, no nested markup inside X, X non-empty after strip.
Excluded from scanning: fenced code blocks (``` fences), whole table lines
(first non-space char ``|``), inline code-span content (backtick-delimited),
headings/metadata lines (never body), recognized convention lines of a glossary
entry's first body block (``Synonyms:``/``Status:`` with recognized values).

Foreign-corpus documents never feed the vocabulary and are never scanned for
findings (build_vocabulary only reads glossary-class documents of *scan*).

Every test in this module touches ``docassist.terms``, which does NOT exist
yet: each test fails with a ModuleNotFoundError until the slice lands — red
by design (the failure names the missing implementation).

All token IDs are valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford
Base32 characters (alphabet excludes I, L, O, U).
"""

import os
import tempfile
import unittest

from docassist.classify import parse_class_map
from docassist.read import scan_corpus

GLOSS_DOC_ID = "D-QN9J6Y7C9B"
HOST_DOC_ID = "D-P8WM3KN5YT"
SEC_A_ID = "E-VS2SZVS47K"
SEC_B_ID = "E-XAAZQ4Y4VG"

TERM_MARK = "<dfn>corpus root</dfn>"

# Class map making ``glossary/`` documents glossary-scoped (entries and scan
# scope) while ``docs/`` stays governed by default. Plain string entries per
# docassist.classify.parse_class_map conventions.
GLOSSARY_ENTRIES = ("glossary=glossary",)
GLOSSARY_MAPPING = parse_class_map(GLOSSARY_ENTRIES)
EXEMPT_ENTRIES = ("CHANGELOGS=exempt",)
EXEMPT_MAPPING = parse_class_map(EXEMPT_ENTRIES)


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class TermsFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = self._tmp.name
        self.root = os.path.join(self.base, "primary")
        self.corpus = "project-spec"
        os.makedirs(self.root, exist_ok=True)

    # -- helpers ------------------------------------------------------------

    def make_file(self, base_dir: str, rel_path: str, content: str) -> None:
        write(os.path.join(base_dir, *rel_path.split("/")), content)

    def primary_scan(self, class_map=()):
        mapping = parse_class_map(class_map)
        return scan_corpus(self.root, self.corpus), mapping

    def terms_module(self):
        """Import docassist.terms; an unambiguous, honest failure when red."""
        import docassist.terms as terms  # noqa: F401 (red until implemented)
        return terms

    def build_vocab(self, mapping):
        """Scan the primary root and build the vocabulary against *mapping*."""
        scan, _ = self.primary_scan(mapping)
        return scan, self.terms_module().build_vocabulary(scan, mapping)

    def host_result(self, rel_path: str, class_map=GLOSSARY_ENTRIES):
        """The ParseResult of *rel_path* under a fresh primary scan."""
        scan, _ = self.primary_scan(class_map)
        found = next((r for r_rel, r in scan.documents if r_rel == rel_path), None)
        self.assertIsNotNone(found, f"{rel_path} not parsed into a document")
        return found


# ---------------------------------------------------------------------------
# Vocabulary building (acceptance criterion 1)
# ---------------------------------------------------------------------------


class TestBuildVocabulary(TermsFixture):
    def test_glossary_entry_yields_canonical_form_and_fields(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: E-K7M3XWQ9RB | @annotation: Definition of the central concept -->

The directory a governed tree lives under.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        entry = vocab.get("corpus root")
        self.assertIsNotNone(entry, f"'corpus root' missing from {sorted(vocab)}")
        self.assertEqual(entry.entry_id, "E-K7M3XWQ9RB")
        self.assertEqual(entry.canonical, "Corpus Root")
        self.assertEqual(list(entry.synonyms), [])
        self.assertIsNone(entry.status)
        self.assertEqual(entry.path, "glossary/index.md")
        self.assertEqual(entry.ordinal, 0)

    def test_synonyms_line_parsed_comma_separated_trimmed_empty_tokens_ignored(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: E-K7M3XWQ9RB | @annotation: Definition -->

Synonyms: Corpusroot, root dir ,, 
The directory a governed tree lives under.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        entry = vocab["corpus root"]
        self.assertEqual(
            [s.casefold() for s in entry.synonyms], ["corpusroot", "root dir"]
        )
        # Forms map back to the same entry; original case preserved in the list.
        self.assertIs(vocab.get("corpusroot"), entry)
        self.assertIs(vocab.get("root dir"), entry)

    def test_status_deprecated_recognized_case_insensitive(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Old Format
<!-- @id: E-WCFSWQHWFK | @annotation: Retired concept -->

Status: DEPRECATED
The legacy container format, kept for history.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        entry = vocab["old format"]
        self.assertEqual(entry.status, "deprecated")

    def test_status_canonical_and_synonym_are_normal_no_special_status(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Alpha
<!-- @id: E-BBBBBBBBBB | @annotation: A live term -->

Status: Canonical
First definition.

## Beta
<!-- @id: E-M4T8YVH2KC | @annotation: Another live term -->

Status: synonym
Second definition.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        self.assertIsNone(vocab["alpha"].status)
        self.assertIsNone(vocab["beta"].status)

    def test_unknown_status_value_is_plain_body_not_convention(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Mystery
<!-- @id: E-8RZD7N6QMB | @annotation: Odd entry -->

Status: weird
Some mystery body text.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        entry = vocab["mystery"]
        self.assertIsNone(entry.status, "unrecognized Status value must NOT set status")

        # And the line stays plain body: its words are scannable, i.e. a mark
        # written on the very convention-looking line still resolves via... well,
        # nothing matches here — the decisive check is that the entry IS still
        # a vocabulary member with status None and the body carries the text.
        parsed_doc = next(r for rel, r in scan.documents if rel == "glossary/index.md")
        blocks = parsed_doc.document.children[0].blocks
        joined = "\n".join(blocks)
        self.assertIn("Status: weird", joined, "unknown Status line stays body text")

    def test_duplicate_forms_first_entry_wins_deterministic_order(self):
        # Same form claimed twice across two glossary docs: FIRST wins by
        # (document rel path ascending, then entry ordinal). No finding for
        # collisions in v1.
        self.make_file(
            self.root,
            "glossary/a.md",
            f"""# First Glossary Doc
<!-- @id: {GLOSS_DOC_ID} | @annotation: Alphabetically earlier glossary file -->

## Shared Term
<!-- @id: E-VS2SZVS47K | @annotation: First claimant of the form -->

Definition from doc a.
""",
        )
        self.make_file(
            self.root,
            "glossary/b.md",
            """# Second Glossary Doc
<!-- @id: D-QWR4JKT9MC | @annotation: Alphabetically later glossary file -->

## Shared Term
<!-- @id: E-XAAZQ4Y4VG | @annotation: Second claimant of the form -->

Definition from doc b.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        winner = vocab.get("shared term")
        self.assertIsNotNone(winner)
        self.assertEqual(winner.entry_id, "E-VS2SZVS47K")
        self.assertEqual(winner.path, "glossary/a.md")

    def test_foreign_corpus_root_never_feeds_vocabulary(self):
        # Acceptance criterion 8: a mark matching an entry that exists ONLY in
        # a foreign corpus root must still be TERM_WITHOUT_ENTRY — foreign
        # corpora never feed the vocabulary. build_vocabulary sees ONE scan;
        # the foreign root's documents are simply not part of it.
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Primary Glossary
<!-- @id: {GLOSS_DOC_ID} | @annotation: Local glossary -->

## Local Term
<!-- @id: E-K7M3XWQ9RB | @annotation: A primary entry -->

Local definition only.
""",
        )
        other_root = os.path.join(self.base, "foreign")
        write(
            os.path.join(other_root, "index.md"),
            """# Foreign Glossary
<!-- @id: D-TN5YTT11QK | @annotation: Foreign glossary document -->

## Ghost Entry
<!-- @id: E-BBBBBBBBBB | @annotation: Exists only in the foreign corpus -->

Foreign-only definition of ghost entry.
""",
        )
        # Scan ONLY the primary root (the foreign root is never passed to
        # build_vocabulary); the ghost form must be absent from the vocabulary.
        scan, _ = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, GLOSSARY_MAPPING)
        self.assertIn("local term", vocab)
        self.assertNotIn("ghost entry", vocab)

    def test_non_glossary_documents_never_feed_vocabulary(self):
        self.make_file(
            self.root,
            "docs/plain.md",
            f"""# Plain Doc
<!-- @id: {GLOSS_DOC_ID} | @annotation: Not a glossary -->

## Ghost Term
<!-- @id: E-K7M3XWQ9RB | @annotation: Looks like an entry but class is governed -->

Body of the impostor entry.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        vocab = self.terms_module().build_vocabulary(scan, mapping)
        self.assertNotIn("ghost term", vocab)


# ---------------------------------------------------------------------------
# Findings on one parsed document (acceptance criteria 2-6, 11)
# ---------------------------------------------------------------------------


class TestTermFindings(TermsFixture):
    def host_with_body(self, blocks=None):
        """Write a glossary entry + a governed host carrying TERM_MARK usage."""
        blocks = blocks or []
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: E-K7M3XWQ9RB | @annotation: Definition of the central concept -->

The directory a governed tree lives under.

## Legacy Format
<!-- @id: E-WCFSWQHWFK | @annotation: Retired concept -->

Status: deprecated
The old binary container format.
""",
        )
        extra = "".join(f"\n{b}\n" for b in blocks)
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Carries the mark usages -->

Intro paragraph uses {TERM_MARK} in prose.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: Holds term usage -->

Section body mentions {TERM_MARK} again.
{extra}""",
        )

    def scan_pair(self):
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        return terms, vocab, result

    def test_valid_mark_resolving_to_live_entry_yields_no_finding(self):
        self.host_with_body()
        terms, vocab, result = self.scan_pair()
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        self.assertEqual(findings, [], "live-entry marks must never produce findings")

    def test_mark_matching_no_form_yields_term_without_entry_advisory(self):
        self.host_with_body(blocks=["Extra bad term <dfn>glossary bus</dfn> here too."])
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        own = [f for f in findings if f.code == "TERM_WITHOUT_ENTRY"]
        self.assertGreaterEqual(len(own), 1, f"no TERM_WITHOUT_ENTRY: {[f.code for f in findings]}")
        msgs = "\n".join(f.message for f in own)
        self.assertIn("glossary bus", msgs.lower(), "message must name the mark text")
        for f in own:
            self.assertEqual(f.severity, "advisory")
            self.assertIsNotNone(f.element_id)
            self.assertIsNotNone(f.line)

    def test_mark_matching_deprecated_entry_via_canonical_or_synonym_yields_term_deprecated(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Legacy Format
<!-- @id: E-WCFSWQHWFK | @annotation: Retired concept -->

Status: deprecated
Synonyms: old format
The old binary container format.
""",
        )
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Mark user -->

Canonical-side usage <dfn>legacy format</dfn> appears here.

## Section Two
<!-- @id: {SEC_A_ID} | @annotation: Synonym-side usage -->

Synonym-side usage <dfn>old format</dfn> appears here too.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        dep = [f for f in findings if f.code == "TERM_DEPRECATED"]
        self.assertEqual(len(dep), 2, f"one per occurrence-site dedup key: {[(f.code, f.message) for f in findings]}")
        for f in dep:
            self.assertEqual(f.severity, "advisory")
            self.assertIn("legacy format", f.message.lower())
            self.assertIn("E-WCFSWQHWFK", f.message)

    def test_malformed_marker_variants_all_reported(self):
        self.host_with_body(blocks=[
            "Bad attr mark: <dfn class=\"x\">corpus root</dfn>.",
            "Nested markup: <dfn><b>corpus root</b></dfn>.",
            "Empty content: <dfn>   </dfn>.",
            "Stray closing tag alone: </dfn>",
            "Unterminated opening: <dfn>corpus root",
        ])
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        mal = [f for f in findings if f.code == "MALFORMED_MARKER"]
        self.assertGreaterEqual(len(mal), 5,
                                f"all five malformed shapes must report: {[f.message for f in findings]}")
        for f in mal:
            self.assertEqual(f.severity, "advisory")

    def test_exclusions_fenced_code_table_lines_inline_spans_headings(self):
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Exclusion checks -->

Line inside a fence: ```
<dfn>glossary bus</dfn>
```

| Table line | <dfn>glossary bus</dfn> | cell |

Inline span: `<dfn>glossary bus</dfn>` is inert inside backticks.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        self.assertEqual(
            findings, [],
            "fenced blocks, table lines, inline spans and headings never yield findings",
        )

    def test_same_bad_mark_twice_in_one_element_reports_once(self):
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Dedup host -->

First <dfn>glossary bus</dfn> mention.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: Twice-bad section -->

Second <dfn>glossary bus</dfn> mention within the SAME element? No — different element below.
Third <dfn>glossary bus</dfn> repeat here.
""",
        )
        # Make it really the same element twice: append another bad mark into
        # the same section body (second paragraph of SEC_A).
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Dedup host -->

Doc-level intro clean.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: Twice-bad section -->

Bad mark one: <dfn>glossary bus</dfn>.

Bad mark two, identical form, same element: <dfn>glossary bus</dfn>.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        own = [f for f in findings if f.code == "TERM_WITHOUT_ENTRY"]
        self.assertEqual(len(own), 1, f"same (element, code, folded text) must dedup: {[f.message for f in own]}")

    def test_non_mark_inline_html_produces_no_finding(self):
        # D-T-10=A: <b>, <br>, arbitrary HTML without dfn marks never flagged.
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: HTML host -->

Plain <b>bold</b> text and a line break<br>plus <i>italics</i>; no dfn anywhere.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        self.assertEqual(findings, [], "non-mark HTML must never yield a finding")

    def test_nongoverned_nonglossary_classes_never_scanned(self):
        self.make_file(
            self.root,
            "CHANGELOGS/notes.md",
            f"""# Changelog Notes
<!-- @id: {HOST_DOC_ID} | @annotation: Exempt scope -->

Exempt entry uses <dfn>glossary bus</dfn> freely.
""",
        )
        scan, mapping = self.primary_scan(("CHANGELOGS=exempt",))
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "CHANGELOGS/notes.md")
        findings = terms.find_term_findings(result, "CHANGELOGS/notes.md",
                                            EXEMPT_MAPPING, vocab)
        self.assertEqual(findings, [], "exempt classes produce no term findings")

    def test_convention_lines_of_first_block_are_stripped_from_body_scan(self):
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: Convention stripping -->

## Live Term
<!-- @id: E-K7M3XWQ9RB | @annotation: Entry whose convention lines carry fake marks -->

Synonyms: <dfn>fake synonym</dfn>, other alias
Status: canonical
Real body sentence follows without marks.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "glossary/index.md")
        findings = terms.find_term_findings(result, "glossary/index.md", GLOSSARY_MAPPING, vocab)
        self.assertEqual(
            findings, [],
            "recognized convention lines never produce findings (stripped from scan)",
        )

    def test_deterministic_sorting_by_line_element_code_message(self):
        self.host_with_body(blocks=[
            "Extra bad term <dfn>another ghost</dfn> here too.",
            "Another <dfn>zeta phantom</dfn> instance.",
        ])
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        result = next(r for rel, r in scan.documents if rel == "docs/host.md")
        findings = terms.find_term_findings(result, "docs/host.md", GLOSSARY_MAPPING, vocab)
        keys = [(f.line or 0, f.element_id or "", f.code, f.message) for f in findings]
        self.assertEqual(keys, sorted(keys), "findings must come pre-sorted deterministically")


# ---------------------------------------------------------------------------
# Coverage stats (acceptance criterion 9 unit side)
# ---------------------------------------------------------------------------


class TestCollectTermStats(TermsFixture):
    def setUp(self):
        super().setUp()
        self.make_file(
            self.root,
            "glossary/index.md",
            f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: E-K7M3XWQ9RB | @annotation: Central concept -->

The directory a governed tree lives under.

## Legacy Format
<!-- @id: E-WCFSWQHWFK | @annotation: Retired concept -->

Status: deprecated
Synonyms: old format
The old binary container format.
""",
        )

    def coverage_fixture(self):
        """Counting fixture. Ground truth per the contract rules:

        - document intro: 1 canonical pair INSIDE a valid mark -> marked only;
        - Section One: TWO bare prose mentions (counted) + one plural control
          line ("terms ... roots" matches nothing under word boundaries);
        - Section Two: occurrence inside a mark (excluded), occurrence inside
          a backtick code span (excluded), occurrence on a leading-'|' table
          line (whole line never scanned, excluded).
        """
        self.make_file(
            self.root,
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Counting host -->

Mark usage: {TERM_MARK}.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: Bare occurrences -->

The corpus root is mentioned bare once, twice in a row: corpus root.
Plural must NOT match: terms corpus roots are different words.

## Section Two
<!-- @id: {SEC_B_ID} | @annotation: Excluded occurrences -->

Occurrence inside mark excluded: {TERM_MARK} counts as marked, not unmarked.
Occurrence inside code span excluded: `corpus root` sits in backticks.

| Table line | corpus root | still excluded — whole line never scanned |
""",
        )

    def stats(self, class_map=GLOSSARY_ENTRIES):
        """Coverage fixture first; ONE scan then feeds vocab + stats."""
        self.coverage_fixture()
        mapping = parse_class_map(class_map)
        scan = scan_corpus(self.root, self.corpus)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        out = terms.collect_term_stats(scan, mapping, vocab)
        return out

    def test_terms_list_ordered_and_shaped(self):
        out = self.stats()
        ids = [t["id"] for t in out["terms"]]
        self.assertEqual(ids, ["E-K7M3XWQ9RB", "E-WCFSWQHWFK"],
                         "terms ordered by (path asc, entry ordinal)")
        for t in out["terms"]:
            self.assertEqual(set(t.keys()),
                             {"id", "label", "status", "synonyms", "marked",
                              "unmarked_occurrences"})
        root_entry = out["terms"][0]
        self.assertEqual(root_entry["label"], "Corpus Root")
        self.assertIsNone(root_entry["status"])
        legacy = out["terms"][1]
        self.assertEqual(legacy["status"], "deprecated")
        self.assertEqual([s.casefold() for s in legacy["synonyms"]], ["old format"])

    def test_backlinks_deduped_per_element(self):
        self.make_file(
            self.root,
            "docs/multi.md",
            f"""# Multi Host
<!-- @id: {HOST_DOC_ID} | @annotation: Double-mark section -->

## Repeated Marker
<!-- @id: {SEC_A_ID} | @annotation: Marks the same term twice -->

{TERM_MARK} and again {TERM_MARK} — one element marking twice is ONE backlink.
""",
        )
        scan, mapping = self.primary_scan(GLOSSARY_ENTRIES)
        terms = self.terms_module()
        vocab = terms.build_vocabulary(scan, mapping)
        out = terms.collect_term_stats(scan, mapping, vocab)
        root_entry = next(t for t in out["terms"] if t["id"] == "E-K7M3XWQ9RB")
        backlinks = root_entry["marked"]
        self.assertEqual(len(backlinks), 1, f"backlinks must dedup per element: {backlinks}")
        self.assertEqual(backlinks[0]["element_id"], SEC_A_ID)
        self.assertEqual(backlinks[0]["path"], "docs/multi.md")

    def test_unmarked_occurrences_word_boundary_and_exclusions(self):
        out = self.stats()
        root_entry = next(t for t in out["terms"] if t["id"] == "E-K7M3XWQ9RB")
        # Ground truth: exactly two bare prose mentions on Section One's first
        # line count ("The corpus root ..." + "...row: corpus root."); the
        # intro mark content, Section Two's mark content, the backtick code
        # span and the leading-'|' table line are excluded by scope, and the
        # plural line ("terms ... roots") never matches under word boundaries.
        self.assertEqual(root_entry["unmarked_occurrences"], 2,
                         f"got {root_entry['unmarked_occurrences']}: word-boundary + exclusion contract")

    def test_summary_counts(self):
        out = self.stats()
        summary = out["summary"]
        self.assertEqual(set(summary.keys()),
                         {"entries", "marked_entries", "total_marked",
                          "total_unmarked"})
        self.assertEqual(summary["entries"], 2)
        # Ground truth (reference walk of the contract rules over this exact
        # fixture): the ONLY marking elements are the host document's intro
        # block (element D-P8WM3KN5YT) and Section Two (SEC_B_ID), both
        # marking E-K7M3XWQ9RB once each — two distinct elements, so dedup
        # leaves exactly two backlinks on ONE entry; legacy format is never
        # marked or mentioned bare anywhere in scanned scope.
        self.assertEqual(summary["marked_entries"], 1)
        self.assertEqual(summary["total_marked"], 2)
        # total_unmarked: exactly Section One's two bare prose mentions
        # ("The corpus root ..." + "...row: corpus root."); every other
        # candidate sits inside a mark, a code span, a leading-'|' table line
        # or fails the word-boundary plural rule.
        self.assertEqual(summary["total_unmarked"], 2)


if __name__ == "__main__":
    unittest.main()