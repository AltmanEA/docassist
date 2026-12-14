"""Dangling reference detection tests: ``DANGLING_REFERENCE`` advisory findings (S1c).

Contract (target-task.md §2 Dangling reference, decision D-S1c-1 = A):

- a reference is a bare ID token ('D-'/'E-', exact ID_RE character class, not
  anchored) in element BODY text — headings and metadata lines are never body;
- a token resolves if it is a live element ID in the primary corpus (by_id +
  alias_map, the one-hop model of resolve) or a live by_id in any corpus root;
- zero resolutions anywhere -> finding ``DANGLING_REFERENCE``, severity
  ``"advisory"``, message names the token and the phrase ``dangling reference``;
- scans cover ONLY governed and glossary documents; exempt, decision-record and
  free-form documents produce no reference findings;
- the same unresolved token within one element is reported once; the same token
  in different elements yields one finding per element;
- the audit entry carries exactly five keys; ``element_id`` is the ID of the
  CONTAINING element (null when that element itself has no ID);
- @replaces values are metadata, never scanned; ID-like substrings embedded in
  longer alphanumeric runs are not matches.

All API calls below pass the S1c keyword parameters (``class_map``,
``corpus_roots``): against the pre-S1c code they raise TypeError, i.e. these
tests are red until the slice is implemented.

All token IDs are valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford Base32
characters (alphabet excludes I, L, O, U).
"""

import os
import tempfile
import unittest

from docassist import list_documents, open_element, outline, resolve

AUDIT_KEYS = {"code", "severity", "message", "element_id", "line"}


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


# Tokens. LIVE_DOC_ID exists as an element id in fixtures; DEAD_* are
# well-formed but appear nowhere else in the corpus. HOST_DOC carries a dead
# token in its intro paragraph so that every structural element of the document
# (document/L1/L2) sees at least one reference to scan.
LIVE_DOC_ID = "D-QN9J6Y7C9B"
DEAD_TOKEN_1 = "E-K7M3XWQ9RB"
DEAD_TOKEN_2 = "D-P8WM3KN5YT"

HOST_DOC_BODY_ONLY = f"""# Host Document
<!-- @id: {LIVE_DOC_ID} | @annotation: Host with body references -->

Intro block mentioning {DEAD_TOKEN_1}.

## First Section
<!-- @id: E-VS2SZVS47K | @annotation: Has its own body -->

Section body cites {DEAD_TOKEN_2}.

## Second Section
<!-- @id: E-XAAZQ4Y4VG | @annotation: Another addressed section -->

Another section body citing {DEAD_TOKEN_1} once more.

## Unaddressed Section
No identifier on this heading, but its body still scans for tokens like {DEAD_TOKEN_1}.
"""

CLEAN_DOC = f"""# Clean Document
<!-- @id: {LIVE_DOC_ID} | @annotation: No reference issues -->

Plain prose about documentation with no identifiers anywhere.
"""


class ReferenceFindingFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def dangling_entries(self, env):
        return [e for e in env["audit"] if e["code"] == "DANGLING_REFERENCE"]

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(set(entry.keys()), AUDIT_KEYS)


class TestDanglingDetection(ReferenceFindingFixture):
    def test_bare_dead_token_in_body_yields_advisory_finding(self):
        self.make_file("docs/host.md", HOST_DOC_BODY_ONLY)
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        entries = self.dangling_entries(env)
        self.assertGreaterEqual(len(entries), 1)
        msg_all = " ".join(e["message"] for e in entries)
        self.assertIn(DEAD_TOKEN_1, msg_all)
        self.assertIn("dangling reference", msg_all.lower())

    def test_finding_severity_is_advisory_and_entry_has_five_keys(self):
        self.make_file("docs/host.md", HOST_DOC_BODY_ONLY)
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        entries = self.dangling_entries(env)
        self.assertGreaterEqual(len(entries), 1)
        for entry in entries:
            self.assertEqual(entry["severity"], "advisory")
            self.assert_audit_entry_keys(entry)

    def test_live_ids_in_primary_corpus_produce_no_reference_findings(self):
        self.make_file("docs/live.md", CLEAN_DOC)
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"])
        codes = [e["code"] for e in env["audit"]]
        self.assertNotIn("DANGLING_REFERENCE", codes)
        self.assertNotIn("CROSS_CORPUS_REFERENCE", codes)

    def test_body_token_resolved_by_alias_hop_is_not_dangling(self):
        # The token below is retired but claimed via @replaces: the one-hop
        # model of resolve counts it as resolved, so no finding may appear.
        retired = "E-BYHY4A6ZYK"
        successor_elem = "E-VS2SZVS47K"
        self.make_file(
            "docs/alias.md",
            f"""# Alias Host
<!-- @id: {LIVE_DOC_ID} | @annotation: Resolves via replaces hop -->

Prose cites the retired token {retired} deliberately.

## Claimant
<!-- @id: {successor_elem} | @annotation: Claims the retired token | @replaces: {retired} -->

Claiming section body.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        self.assertTrue(env["ok"])
        codes_msgs = [(e["code"], e["message"]) for e in env["audit"]]
        danglings = [m for c, m in codes_msgs if c == "DANGLING_REFERENCE"]
        self.assertFalse(any(retired in m for m in danglings))


class TestClassExclusions(ReferenceFindingFixture):
    def test_exempt_document_body_tokens_are_never_reported(self):
        self.make_file(
            "CHANGELOGS/notes.md",
            f"""# Changelog Notes
<!-- @id: {LIVE_DOC_ID} | @annotation: Historical notes -->

Historical entry mentioning {DEAD_TOKEN_1} long ago.
""",
        )
        env = list_documents(
            self.root, self.corpus, class_map=("CHANGELOGS=exempt",), corpus_roots=()
        )
        self.assertTrue(env["ok"])
        messages = " ".join(e["message"] for e in env["audit"])
        self.assertNotIn(DEAD_TOKEN_1, messages)
        self.assertEqual(self.dangling_entries(env), [])

    def test_decision_record_body_tokens_are_not_reported(self):
        self.make_file(
            "sessions/sess-1.md",
            f"""# Session Record
<!-- @id: {LIVE_DOC_ID} | @annotation: Decisions taken -->

Session body citing {DEAD_TOKEN_1} casually.
""",
        )
        env = list_documents(
            self.root,
            self.corpus,
            class_map=("sessions=decision-record",),
            corpus_roots=(),
        )
        self.assertTrue(env["ok"])
        self.assertEqual(self.dangling_entries(env), [])

    def test_free_form_body_tokens_are_not_reported(self):
        self.make_file(
            "scratch/notes.md",
            f"""# Scratch Notes
<!-- @id: {LIVE_DOC_ID} | @annotation: Unstructured -->

Rough notes dropping {DEAD_TOKEN_1} mid-thought.
""",
        )
        env = list_documents(
            self.root, self.corpus, class_map=("scratch=free-form",), corpus_roots=()
        )
        self.assertTrue(env["ok"])
        self.assertEqual(self.dangling_entries(env), [])

    def test_glossary_documents_are_scanned_like_governed(self):
        self.make_file(
            "glossary/terms.md",
            f"""# Glossary Terms
<!-- @id: {LIVE_DOC_ID} | @annotation: Terms index -->

Term entry pointing at {DEAD_TOKEN_1} for details.
""",
        )
        env = list_documents(
            self.root, self.corpus, class_map=("glossary=glossary",), corpus_roots=()
        )
        self.assertTrue(env["ok"])
        self.assertGreaterEqual(len(self.dangling_entries(env)), 1)


class TestDeduplication(ReferenceFindingFixture):
    def test_same_dead_token_twice_in_one_block_reports_once(self):
        self.make_file(
            "docs/dup.md",
            f"""# Dup Within Element
<!-- @id: {LIVE_DOC_ID} | @annotation: Same token twice -->

The token {DEAD_TOKEN_1} appears again {DEAD_TOKEN_1} within this single paragraph.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        hits = [
            e for e in self.dangling_entries(env) if DEAD_TOKEN_1 in e["message"]
        ]
        self.assertEqual(len(hits), 1)

    def test_same_dead_token_in_different_elements_reports_per_element(self):
        self.make_file(
            "docs/per-element.md",
            f"""# Per Element Findings
<!-- @id: {LIVE_DOC_ID} | @annotation: Two hosting sections -->

Intro repeats nothing itself.

## Section One
<!-- @id: E-VS2SZVS47K | @annotation: Hosts first copy -->

First paragraph of section one mentioning {DEAD_TOKEN_1}.

Second paragraph also citing {DEAD_TOKEN_1} again within the same element.

## Section Two
<!-- @id: E-PS588KH33V | @annotation: Hosts second copy -->

Second copy of {DEAD_TOKEN_1} lives here as well.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        hits = [
            e for e in self.dangling_entries(env) if DEAD_TOKEN_1 in e["message"]
        ]
        # Two distinct elements -> two distinct findings (same token deduplicated per element).
        self.assertEqual(len(hits), 2)
        element_ids = {h["element_id"] for h in hits}
        self.assertEqual(element_ids, {"E-VS2SZVS47K", "E-PS588KH33V"})

    def test_finding_on_unaddressed_element_carries_null_element_id(self):
        self.make_file(
            "docs/noid-host.md",
            f"""# Noid Host
<!-- @id: {LIVE_DOC_ID} | @annotation: Hosting doc has an id -->

## Nameless Section
This section has no @id of its own yet mentions {DEAD_TOKEN_1}.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        hits = [
            e for e in self.dangling_entries(env) if DEAD_TOKEN_1 in e["message"]
        ]
        self.assertEqual(len(hits), 1)
        self.assertIsNone(hits[0]["element_id"])


class TestNonBodyAndNearMissTokens(ReferenceFindingFixture):
    def test_replaces_metadata_values_are_not_scanned(self):
        # The retired token lives only on a metadata line (@replaces); metadata
        # is not body, so no finding may name it.
        retired_only_in_meta = "E-NHMWN4BMK2"
        claimant = "E-XAAZQ4Y4VG"
        self.make_file(
            "docs/meta-only.md",
            f"""# Meta Only References
<!-- @id: {LIVE_DOC_ID} | @annotation: Retired ids live on metadata lines -->

## Claimant Section
<!-- @id: {claimant} | @annotation: Replaces a retired id | @replaces: {retired_only_in_meta} -->

Clean body text without any identifier tokens.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        messages = " ".join(e["message"] for e in env["audit"])
        self.assertNotIn(retired_only_in_meta, messages)

    def test_id_shaped_substring_inside_word_is_not_a_match(self):
        # Padded forms below violate the delimiter rule of the contract; none
        # may be reported as a reference (neither dangling nor cross-corpus).
        padded_forms = [
            f"x{DEAD_TOKEN_1}",       # glued to a letter
            f"{DEAD_TOKEN_1}x",       # trailing letter
            f"1-{DEAD_TOKEN_1[2:]}",  # altered prefix, different shape anyway
        ]
        body = " ".join(padded_forms)
        self.make_file(
            "docs/padded.md",
            f"""# Padded Forms
<!-- @id: {LIVE_DOC_ID} | @annotation: Near-miss tokens only -->

Paragraph with glued forms: {body}
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        messages = " ".join(e["message"] for e in env["audit"])
        for form in padded_forms:
            self.assertNotIn(form, messages)

    def test_headings_and_metadata_lines_are_not_body(self):
        # A token placed only in a heading text never reaches the scan. The
        # section below deliberately lacks @id/@annotation, so the S1a
        # MISSING_ID/MISSING_ANNOTATION advisories cite its label verbatim —
        # hence the check filters to DANGLING_REFERENCE findings only.
        ghost = "E-SAP9NBS5VF"
        self.make_file(
            "docs/headings.md",
            f"""# Headings Not Scanned
<!-- @id: {LIVE_DOC_ID} | @annotation: Token lives in a heading only -->

## Scope {ghost}

Heading-only token must not produce any reference finding; this body stays clean.
""",
        )
        env = list_documents(self.root, self.corpus, class_map=(), corpus_roots=())
        dangling_messages = " ".join(e["message"] for e in self.dangling_entries(env))
        self.assertNotIn(ghost, dangling_messages)


class TestPerOperationAudit(ReferenceFindingFixture):
    def test_open_and_resolve_and_outline_surface_host_audit_findings(self):
        self.make_file("docs/host.md", HOST_DOC_BODY_ONLY)
        calls = [
            lambda: open_element(self.root, self.corpus, LIVE_DOC_ID, class_map=(), corpus_roots=()),
            lambda: resolve(self.root, self.corpus, LIVE_DOC_ID, class_map=(), corpus_roots=()),
            lambda: outline(self.root, self.corpus, LIVE_DOC_ID, class_map=(), corpus_roots=()),
        ]
        for call in calls:
            env = call()
            self.assertTrue(env["ok"])
            codes = [e["code"] for e in env["audit"]]
            self.assertIn("DANGLING_REFERENCE", codes)
            for entry in env["audit"]:
                self.assert_audit_entry_keys(entry)


if __name__ == "__main__":
    unittest.main()