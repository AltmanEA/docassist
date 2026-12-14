"""Cross-corpus reference detection tests: ``CROSS_CORPUS_REFERENCE`` findings (S1c).

Contract (target-task.md §2, decision D-S1c-1 = A):

- a body token that resolves ONLY in a foreign corpus root (via its by_id —
  alias maps of foreign corpora are never walked) produces finding
  CROSS_CORPUS_REFERENCE, severity "advisory"; the message names the token and
  BOTH corpus labels (the source corpus label and the foreign label);
- if the same token also lives in the PRIMARY corpus, it is never a finding,
  even when it exists in a foreign corpus too (primary wins);
- a PATH that does not exist as a directory is skipped silently: it contributes
  no IDs and raises no error;
- foreign-corpus scans never produce findings of their own in the primary
  envelope — malformed metadata there stays invisible;
- a token found nowhere remains DANGLING_REFERENCE.

API contract under test: every read function accepts keyword parameters
``class_map=()`` and ``corpus_roots=()`` (iterables of "PREFIX=CLASS" /
"LABEL=PATH"). Against pre-S1c code these calls raise TypeError — red until
implemented.

All token IDs are valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford Base32
characters (alphabet excludes I, L, O, U).
"""

import os
import tempfile
import unittest

from docassist import list_documents


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


# Live IDs used across fixtures.
HOST_DOC_ID = "D-QN9J6Y7C9B"          # host document in the primary corpus
FOREIGN_ONLY_ID = "E-WCFSWQHWFK"      # lives only in the OTHER corpus
ALSO_FOREIGN_ID = "E-K7M3XWQ9RB"      # duplicated into the primary too
PRIMARY_MIRROR_ID = "D-P8WM3KN5YT"    # D-prefixed clone carrying ALSO_FOREIGN_ID in primary
DEAD_TOKEN = "E-XKJTA4GANK"           # lives nowhere
HOST_DEAD_TOKEN = "E-8RZD7N6QMB"      # cited only in the primary host body


HOST_DOC = f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Primary corpus host -->

Intro paragraph citing {FOREIGN_ONLY_ID} in prose.

## Section One
<!-- @id: E-VS2SZVS47K | @annotation: Holds the second reference -->

Body cites {ALSO_FOREIGN_ID} here as well, and dead token {HOST_DEAD_TOKEN}.
"""

OTHER_CORPUS_DOC = f"""# Foreign Index
<!-- @id: D-M4T8YVH2KC | @annotation: Other corpus entry point -->

## Foreign Element
<!-- @id: {FOREIGN_ONLY_ID} | @annotation: Only resolvable from this corpus -->

Foreign content providing the live ID.

## Duplicated Element
<!-- @id: {ALSO_FOREIGN_ID} | @annotation: This id also goes live in the primary -->

Content duplicating the other corpus' identifier.
"""


class CrossCorpusFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = self._tmp.name
        self.root = os.path.join(self.base, "primary")
        self.corpus = "project-spec"
        write(os.path.join(self.root, "docs", "host.md"), HOST_DOC)
        self.other_root = os.path.join(self.base, "other")
        write(os.path.join(self.other_root, "index.md"), OTHER_CORPUS_DOC)

    def make_file(self, base_dir: str, rel_path: str, content: str) -> None:
        write(os.path.join(base_dir, *rel_path.split("/")), content)

    def reference_entries(self, env, code: str):
        return [e for e in env["audit"] if e["code"] == code]

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )


class TestCrossCorpusDetection(CrossCorpusFixture):
    def test_foreign_only_token_yields_cross_corpus_reference_advisory(self):
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"OTHER={self.other_root}",),
        )
        self.assertTrue(env["ok"])
        entries = self.reference_entries(env, "CROSS_CORPUS_REFERENCE")
        self.assertGreaterEqual(len(entries), 1)
        for entry in entries:
            self.assertEqual(entry["severity"], "advisory")
            self.assert_audit_entry_keys(entry)

    def test_message_names_the_token_and_both_corpus_labels(self):
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"OTHER={self.other_root}",),
        )
        entries = self.reference_entries(env, "CROSS_CORPUS_REFERENCE")
        msgs = [e["message"] for e in entries]
        joined = "\n".join(msgs)
        self.assertIn(FOREIGN_ONLY_ID, joined)
        # both labels must appear: the source corpus label and the foreign label
        self.assertIn(self.corpus, joined)
        self.assertIn("OTHER", joined)

    def test_primary_wins_no_finding_even_when_token_exists_in_two_corpora(self):
        # ALSO_FOREIGN_ID lives in OTHER *and* we plant it live in the primary.
        # Document ids require the D- prefix (metadata.py), so the planted
        # document gets its own D-id and ALSO_FOREIGN_ID rides on an L1 element.
        self.make_file(
            self.root,
            "docs/clone.md",
            f"""# Clone Holder
<!-- @id: {PRIMARY_MIRROR_ID} | @annotation: Same id now lives in the primary too -->

Clone body making the token resolvable locally.

## Mirrored Element
<!-- @id: {ALSO_FOREIGN_ID} | @annotation: Mirrors the foreign live id on an element -->

Element-level clone of the duplicated identifier.
""",
        )
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"OTHER={self.other_root}",),
        )
        self.assertTrue(env["ok"])
        cross_msgs = [e["message"] for e in self.reference_entries(env, "CROSS_CORPUS_REFERENCE")]
        for msg in cross_msgs:
            self.assertNotIn(ALSO_FOREIGN_ID, msg)
        # ...while the foreign-only token still reports (control assertion)
        joined = "\n".join(cross_msgs)
        self.assertIn(FOREIGN_ONLY_ID, joined)

    def test_token_with_zero_resolutions_stays_dangling_reference(self):
        ghost = DEAD_TOKEN
        self.make_file(
            self.root,
            "docs/ghost.md",
            f"""# Ghost Reference
<!-- @id: {HOST_DOC_ID.replace("D-QN9J6Y7C9B", "D-P8WM3KN5YT")} | @annotation: Mentions a truly dead token -->

Paragraph with dead token {ghost} absent everywhere.
""",
        )
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"OTHER={self.other_root}",),
        )
        danglings = self.reference_entries(env, "DANGLING_REFERENCE")
        joined = "\n".join(e["message"] for e in danglings)
        self.assertIn(ghost, joined)
        self.assertIn("dangling reference", joined.lower())


class TestForeignMissingDirSkipped(CrossCorpusFixture):
    def test_missing_directory_is_skipped_silently_no_error_no_crash(self):
        missing = os.path.join(self.base, "does-not-exist")
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"GHOSTROOT={missing}",),
        )
        self.assertTrue(env["ok"])
        self.assertEqual(env["error"].get("code") if not env["ok"] else None, None)
        # nothing crashed; primary audit simply lacks cross-corpus entries for
        # tokens the missing dir would have resolved
        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)

    def test_missing_dir_does_not_turn_other_tokens_into_findings_of_new_codes(self):
        missing = os.path.join(self.base, "nope")
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"GHOSTROOT={missing}",),
        )
        codes = {e["code"] for e in env["audit"]}
        allowed_codes = {
            "DANGLING_REFERENCE",
            "CROSS_CORPUS_REFERENCE",
            "MISSING_ID",
            "MISSING_ANNOTATION",
            "DUPLICATE_ID",
            "DEPTH_VIOLATION",
            "PARSE_ERROR",
        }
        self.assertTrue(codes.issubset(allowed_codes), msg=f"unexpected codes: {codes}")


class TestForeignScansProduceNoOwnFindings(CrossCorpusFixture):
    def test_malformed_metadata_in_foreign_corpus_never_surfaces(self):
        broken_root = os.path.join(self.base, "broken")
        write(
            os.path.join(broken_root, "bad.md"),
            """# Broken Foreign Doc
<!-- @id: nope | @annotation: bad id on purpose -->

Some prose referencing a token that only exists here: E-R6HD9BX4ZG
""",
        )
        write(
            os.path.join(broken_root, "norefs.md"),
            """# Clean Foreign Doc
<!-- @id: D-TN5YTT11QK | @annotation: Nothing odd here -->

Just ordinary foreign content.
""",
        )
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"BROKEN={broken_root}",),
        )
        self.assertTrue(env["ok"])
        messages = "\n".join(e["message"] for e in env["audit"])
        # No PARSE_ERROR leakage from the foreign malformed line, no dangling
        # finding about a foreign-only token reported as if scanned.
        self.assertNotIn("E-R6HD9BX4ZG", messages)
        parse_errors = [e for e in env["audit"] if e["code"] == "PARSE_ERROR"]
        paths_mentioned = " ".join(e["message"] for e in parse_errors)
        self.assertNotIn("bad.md", paths_mentioned)

    def test_live_ids_inside_foreign_corpus_are_not_scanned_for_dangling_themselves(self):
        # The OTHER corpus itself contains a dangling-looking token in its body;
        # foreign docs are resolver-feed only, so their bodies are never scanned.
        # Document ids require the D- prefix (metadata.py): the foreign doc gets
        # a proper D-id and FOREIGN_ONLY_ID rides on its L1 element.
        nasty_root = os.path.join(self.base, "nasty")
        write(
            os.path.join(nasty_root, "nasty.md"),
            f"""# Nasty Foreign Doc
<!-- @id: D-R6HD9BX4ZG | @annotation: Has a dead token inside its own body -->

This foreign body cites {DEAD_TOKEN} which exists nowhere at all.

## Foreign Live Element
<!-- @id: {FOREIGN_ONLY_ID} | @annotation: Lives here for the resolver only -->

Element carrying the foreign live id; also cites dead token {HOST_DEAD_TOKEN}.
""",
        )
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(),
            corpus_roots=(f"NASTY={nasty_root}",),
        )
        self.assertTrue(env["ok"])
        joined = "\n".join(e["message"] for e in env["audit"])
        # HOST_DEAD_TOKEN appears in the primary host body too (and now also in
        # this foreign doc), so it legitimately shows up as DANGLING exactly once
        # from the primary; the foreign occurrence must not add a second finding.
        dangling_hits = [
            e
            for e in env["audit"]
            if e["code"] == "DANGLING_REFERENCE" and HOST_DEAD_TOKEN in e["message"]
        ]
        self.assertEqual(len(dangling_hits), 1)


if __name__ == "__main__":
    unittest.main()