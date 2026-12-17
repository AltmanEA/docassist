"""End-to-end CLI tests for S1d: the ``terms`` subcommand and term findings
wired into the read envelopes (target-task.md §§Wiring/`terms` subcommand).

Contract under test:

- ``python3 -m docassist terms --root R --corpus L [--class-map ...]
  [--corpus-root ...]`` answers the standard envelope: ``ok``,
  ``corpus {label, root}``, ``index {status}``, ``audit`` plus a success
  payload ``terms`` — a list in deterministic order (document rel path
  ascending, then entry ordinal) of ``{id, label, status, synonyms, marked,
  unmarked_occurrences}`` and a ``summary`` object
  ``{"entries", "marked_entries", "total_marked", "total_unmarked"}``;
- gates behave exactly like ``list``: CLASS_MAP_INVALID before any scan,
  OUT_OF_CORPUS for a missing root, audit stays ``[]`` on every error;
- term findings ``TERM_WITHOUT_ENTRY`` / ``TERM_DEPRECATED`` /
  ``MALFORMED_MARKER`` appear in the ``audit`` arrays of ``list`` and ``open``
  envelopes, appended AFTER the document's own parse findings and its S1c
  reference/duplicate-alias findings (D-T-8=A), deterministically ordered;
- foreign corpus roots never feed the glossary vocabulary and foreign bodies
  are never scanned: a mark matching an entry that exists only in a foreign
  root yields TERM_WITHOUT_ENTRY through the CLI too;
- exit codes ride the shared rule: ok -> 0, envelope error -> 1, argparse
  usage -> 2.

These tests run the real CLI via subprocess against pre-S1d code: today the
``terms`` invocation dies with an argparse usage error (exit 2) and the
``list``/``open`` audits carry no term codes — red until the slice lands.

All token IDs are valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford
Base32 characters (alphabet excludes I, L, O, U).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


GLOSS_DOC_ID = "D-QN9J6Y7C9B"
HOST_DOC_ID = "D-P8WM3KN5YT"
SEC_A_ID = "E-VS2SZVS47K"
GLOSSES = ("glossary=glossary", "docs=governed")

LIVE_TERM_LABEL = "Corpus Root"          # canonical form; entry id below
LIVE_TERM_ID = "E-K7M3XWQ9RB"
DEPRECATED_TERM_ID = "E-WCFSWQHWFK"      # canonical "Legacy Format"
GHOST_MARK_TEXT = "glossary bus"         # matches nothing anywhere

GLOSSARY_DOC = f"""# Glossary Index
<!-- @id: {GLOSS_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: {LIVE_TERM_ID} | @annotation: Definition of the central concept -->

The directory a governed tree lives under.

## Legacy Format
<!-- @id: {DEPRECATED_TERM_ID} | @annotation: Retired concept -->

Status: deprecated
Synonyms: old format
The old binary container format.
"""

HOST_WITH_TERM_FINDINGS = f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Carries term usages -->

Intro mentions <dfn>{GHOST_MARK_TEXT}</dfn> which has no entry.

## Section One
<!-- @id: {SEC_A_ID} | @annotation: Deprecated-side usage -->

Old prose marks <dfn>legacy format</dfn> and again <dfn>legacy format</dfn>.
"""

HOST_WITH_MALFORMED = f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Malformed-mark host -->

Attr shape: <dfn class="x">corpus root</dfn> carries attributes.

Nested markup: <dfn><b>corpus root</b></dfn> nests a tag inside.

Stray close alone on a line: </dfn>

Unterminated open: <dfn>corpus root goes to the end of line
"""

CLEAN_HOST_DOC = f"""# Clean Host
<!-- @id: {HOST_DOC_ID} | @annotation: Only live marks -->

One clean usage: <dfn>corpus root</dfn>, nothing else.
"""

FOREIGN_GLOSSARY_DOC = """# Foreign Glossary
<!-- @id: D-TN5YTT11QK | @annotation: Foreign glossary document -->

## Ghost Entry
<!-- @id: E-BBBBBBBBBB | @annotation: Exists only in the foreign corpus -->

Foreign-only definition of ghost entry.
"""


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=WORKTREE,
        capture_output=True,
        text=True,
    )


class CliTermsFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"
        self.base = os.path.dirname(self.root)
        self.make_file("glossary/index.md", GLOSSARY_DOC)

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def class_flags(self):
        flags = []
        for entry in GLOSSES:
            flags.extend(["--class-map", entry])
        return flags

    def run_terms(self, *extra: str):
        return run_cli("terms", "--root", self.root, "--corpus", self.corpus,
                       *self.class_flags(), *extra)

    def assert_audit_entry_keys(self, env):
        for entry in env.get("audit", []):
            self.assertEqual(
                set(entry.keys()),
                {"code", "severity", "message", "element_id", "line"},
            )

    def audit_of(self, env, code):
        return [e for e in env["audit"] if e["code"] == code]


# ---------------------------------------------------------------------------
# `terms` subcommand: envelope shape, ordering, summary (criterion 9)
# ---------------------------------------------------------------------------


class TestTermsSubcommandEnvelope(CliTermsFixture):
    def test_success_envelope_shape_and_payload(self):
        self.make_file("docs/host.md", HOST_WITH_TERM_FINDINGS)
        proc = self.run_terms()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"], {"label": self.corpus, "root": self.root})
        self.assertEqual(env["index"]["status"], "fresh")
        self.assertEqual(env["audit"], [])
        self.assertIn("terms", env)
        entries = env["terms"]
        ids = [t["id"] for t in entries]
        # Deterministic order: document rel path asc, then entry ordinal.
        self.assertEqual(ids, [LIVE_TERM_ID, DEPRECATED_TERM_ID])
        for t in entries:
            self.assertEqual(
                set(t.keys()),
                {"id", "label", "status", "synonyms", "marked",
                 "unmarked_occurrences"},
            )
        legacy = next(t for t in entries if t["id"] == DEPRECATED_TERM_ID)
        self.assertEqual(legacy["status"], "deprecated")
        self.assertEqual([s.casefold() for s in legacy["synonyms"]], ["old format"])
        live = entries[0]
        self.assertIsNone(live["status"])
        self.assertEqual(live["label"], LIVE_TERM_LABEL)

    def test_summary_counts(self):
        self.make_file("docs/host.md", CLEAN_HOST_DOC)
        proc = self.run_terms()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        summary = env["summary"]
        self.assertEqual(set(summary.keys()),
                         {"entries", "marked_entries", "total_marked",
                          "total_unmarked"})
        self.assertEqual(summary["entries"], 2)
        # The clean host carries ONE valid mark (its document-level element),
        # deduped to one backlink; the canonical form never appears as an
        # unmarked occurrence in scanned scope (the only pair sits inside the
        # mark itself, which is excluded from counting).
        self.assertEqual(summary["marked_entries"], 1)
        self.assertEqual(summary["total_marked"], 1)
        self.assertEqual(summary["total_unmarked"], 0)
        self.assertEqual(
            summary["total_unmarked"],
            sum(t["unmarked_occurrences"] for t in env["terms"]),
        )

    def test_backlinks_deduped_and_unmarked_exclusions_via_cli(self):
        self.make_file(
            "docs/multi.md",
            f"""# Multi Host
<!-- @id: {HOST_DOC_ID} | @annotation: Double-mark section -->

## Repeated Marker
<!-- @id: {SEC_A_ID} | @annotation: Marks the same term twice -->

<dfn>corpus root</dfn> once and <dfn>corpus root</dfn> twice — one element, ONE backlink.
Plural must not count: corpus roots and terms are different words.
Code-span occurrence excluded: `corpus root` sits in backticks.

| Table line | corpus root | still excluded — whole line never scanned |
""",
        )
        proc = self.run_terms()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        live = next(t for t in env["terms"] if t["id"] == LIVE_TERM_ID)
        self.assertEqual(len(live["marked"]), 1,
                         f"backlinks must dedup per element: {live['marked']}")
        self.assertEqual(live["marked"][0]["element_id"], SEC_A_ID)
        self.assertEqual(live["marked"][0]["path"], "docs/multi.md")
        # Grounded count: both mark contents are excluded from counting, the
        # backtick span is inert, the leading-'|' table line is never scanned
        # and the plural line matches nothing under word boundaries -> no
        # unmarked occurrence survives on this document.
        self.assertEqual(live["unmarked_occurrences"], 0,
                         f"got {live['unmarked_occurrences']}: every candidate sits in a mark, code span or table line")

    def test_gates_identical_to_list(self):
        # Missing root -> OUT_OF_CORPUS envelope, audit [], exit 1.
        proc = run_cli("terms", "--root", os.path.join(self.base, "no-such-dir"),
                       "--corpus", self.corpus, *self.class_flags())
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        self.assertEqual(env["audit"], [])

    def test_bad_class_map_envelope_error_exit_one(self):
        proc = run_cli("terms", "--root", self.root, "--corpus", self.corpus,
                       "--class-map", "x=mystery")
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertEqual(env["audit"], [])

    def test_missing_required_flag_is_usage_error_exit_two(self):
        proc = run_cli("terms", "--corpus", self.corpus)  # forgot --root
        self.assertEqual(proc.returncode, 2)


# ---------------------------------------------------------------------------
# Wiring: term findings inside list/open envelopes (criteria 7, 8)
# ---------------------------------------------------------------------------


class TestTermFindingsWiredIntoReads(CliTermsFixture):
    def test_list_envelope_carries_term_findings_in_deterministic_order(self):
        self.make_file("docs/host.md", HOST_WITH_TERM_FINDINGS)
        # S3: --audit restores the full audit[] this test inspects; the default
        # list envelope now omits the key entirely.
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus,
                       *self.class_flags(), "--audit")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assert_audit_entry_keys(env)
        without = self.audit_of(env, "TERM_WITHOUT_ENTRY")
        deprecated = self.audit_of(env, "TERM_DEPRECATED")
        self.assertEqual(len(without), 1)
        self.assertEqual(len(deprecated), 1)
        self.assertIn(GHOST_MARK_TEXT, without[0]["message"].lower())
        self.assertIn(DEPRECATED_TERM_ID, deprecated[0]["message"])
        self.assertEqual(deprecated[0]["element_id"], SEC_A_ID)
        self.assertEqual(deprecated[0]["severity"], "advisory")
        self.assertIsNotNone(deprecated[0]["line"])
        # Per-document ordering contract (D-T-8=A): the document's own parse
        # findings come first, then reference/dupe findings, then term findings.
        term_codes = {"TERM_WITHOUT_ENTRY", "TERM_DEPRECATED", "MALFORMED_MARKER"}
        ref_codes = {"DANGLING_REFERENCE", "CROSS_CORPUS_REFERENCE",
                     "DUPLICATE_ALIAS"}
        last_ref = max((i for i, e in enumerate(env["audit"])
                        if e["code"] in ref_codes), default=-1)
        first_term = min(i for i, e in enumerate(env["audit"])
                         if e["code"] in term_codes)
        self.assertGreater(first_term, last_ref,
                           "term findings must append AFTER reference findings")

    def test_open_envelope_carries_term_findings(self):
        self.make_file("docs/host.md", HOST_WITH_TERM_FINDINGS)
        proc = run_cli("open", "--root", self.root, "--corpus", self.corpus,
                       "--id", SEC_A_ID, *self.class_flags())
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        deprecated = self.audit_of(env, "TERM_DEPRECATED")
        self.assertEqual(len(deprecated), 1)
        self.assertIn("legacy format", deprecated[0]["message"].lower())
        self.assertEqual(deprecated[0]["severity"], "advisory")
        # Same-element duplicate marks dedup to one finding.
        malformed = self.audit_of(env, "MALFORMED_MARKER")
        self.assertEqual(malformed, [])

    def test_open_envelope_carries_malformed_marker_finding(self):
        self.make_file("docs/malformed.md", HOST_WITH_MALFORMED)
        proc = run_cli("open", "--root", self.root, "--corpus", self.corpus,
                       "--id", HOST_DOC_ID, *self.class_flags())
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        malformed = self.audit_of(env, "MALFORMED_MARKER")
        self.assertGreaterEqual(len(malformed), 4,
                                f"attr/nested/stray/unterminated shapes must report: {[e['message'] for e in malformed]}")
        for entry in malformed:
            self.assertEqual(entry["severity"], "advisory")

    def test_live_only_host_produces_no_term_findings(self):
        self.make_file("docs/clean.md", CLEAN_HOST_DOC)
        # S3: --audit keeps the scan real (vacuous emptiness is not evidence).
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus,
                       *self.class_flags(), "--audit")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        codes = {e["code"] for e in env["audit"]}
        self.assertFalse(codes & {"TERM_WITHOUT_ENTRY", "TERM_DEPRECATED",
                                  "MALFORMED_MARKER"},
                         f"clean marks must stay invisible: {codes}")

    def test_foreign_root_never_feeds_vocabulary_via_cli(self):
        # Mark matching an entry that exists ONLY in the foreign root ->
        # TERM_WITHOUT_ENTRY (foreign corpora never feed the vocabulary);
        # the foreign body itself is never scanned for findings.
        other_root = os.path.join(self.base, "_foreign_glossary")
        write(os.path.join(other_root, "index.md"), FOREIGN_GLOSSARY_DOC)
        self.make_file(
            "docs/host.md",
            f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Foreign-only match host -->

Body marks <dfn>ghost entry</dfn>, defined nowhere locally.
""",
        )
        proc = run_cli(
            "list", "--root", self.root, "--corpus", self.corpus,
            *self.class_flags(), "--corpus-root", f"OTHER={other_root}",
            "--audit",  # S3: full audit[] required by this test's assertions
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        without = self.audit_of(env, "TERM_WITHOUT_ENTRY")
        joined = "\n".join(e["message"] for e in without)
        self.assertIn("ghost entry", joined.lower(),
                      f"foreign-only entry must NOT resolve: {joined!r}")
        # And the terms payload lists no foreign entry either.
        proc2 = self.run_terms("--corpus-root", f"OTHER={other_root}")
        env2 = json.loads(proc2.stdout)
        labels = {t["label"] for t in env2["terms"]}
        self.assertNotIn("Ghost Entry", labels)

    def test_error_envelopes_keep_audit_empty_and_gate_precedence(self):
        # CLASS_MAP_INVALID outranks everything (before any scan).
        proc = run_cli("open", "--root", self.root, "--corpus", self.corpus,
                       "--id", HOST_DOC_ID, "--class-map", "bad-entry")
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertEqual(env["audit"], [])
        # OUT_OF_CORPUS keeps priority over index state.
        proc = run_cli("open", "--root", os.path.join(self.base, "no-such"),
                       "--corpus", self.corpus, "--id", HOST_DOC_ID,
                       *self.class_flags())
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        self.assertEqual(env["audit"], [])


if __name__ == "__main__":
    unittest.main()