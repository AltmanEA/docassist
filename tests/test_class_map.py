"""Scope-class map tests: ``class_map`` kwarg + ``class`` key in envelopes (S1c).

Contract (target-task.md §§Operator decision 1):

- every read function accepts keyword parameters ``class_map=()`` (iterable of
  ``"PREFIX=CLASS"`` strings) and ``corpus_roots=()``;
- PREFIX is a relative posix path prefix of the document (no leading/trailing
  ``/``); matching is longest-prefix-wins over the document's relative posix
  path — a prefix names either a directory subtree or the document file
  itself (segment-aligned, never cutting a path segment); no match ->
  ``"governed"``;
- CLASS must be one of ``governed|glossary|decision-record|exempt|free-form``;
  any other value (or a malformed entry such as ``"bad"``) yields error
  envelope ``error.code == "CLASS_MAP_INVALID"``, ``audit == []``;
- each entry is split on the FIRST ``=`` only, so ``a/b=governed`` is prefix
  ``a/b``, class ``governed``;
- every document dict gains exactly one new key ``"class"``:
  ``list`` -> ``documents[].class``, ``open``/``resolve`` -> ``doc.class``,
  ``outline`` -> ``doc.class``; candidates and audit entries keep their exact
  key sets.

All reference IDs used here are valid D1-A format: 'D-'/'E-' + 10 uppercase
Crockford Base32 characters (alphabet excludes I, L, O, U).
"""

import os
import tempfile
import unittest

from docassist import list_documents, open_element, outline, resolve


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


VALID_CLASSES = {"governed", "glossary", "decision-record", "exempt", "free-form"}

# Corpus layout (all ids valid Crockford Base32):
#   docs/spec/index.md      D-QN9J6Y7C9B  (+ L1 E-7K3QF9M2XA)
#   CHANGELOGS/notes.md     D-WX75VYT3RS
#   sessions/sess-1.md      D-K7M3XWQ9RB
MAIN_DOC = """# Spec Index
<!-- @id: D-QN9J6Y7C9B | @annotation: Entry point | @version: 1 -->

Intro block.

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Scope area -->

Scope body.
"""

CHANGELOG_DOC = """# Changelog Notes
<!-- @id: D-WX75VYT3RS | @annotation: History notes -->

Changelog body.
"""

SESSION_DOC = """# Session One
<!-- @id: D-K7M3XWQ9RB | @annotation: A session record -->

Session body.
"""


class ClassMapFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"
        write(os.path.join(self.root, "docs", "spec", "index.md"), MAIN_DOC)
        write(os.path.join(self.root, "CHANGELOGS", "notes.md"), CHANGELOG_DOC)
        write(os.path.join(self.root, "sessions", "sess-1.md"), SESSION_DOC)

    # -- helpers ------------------------------------------------------------

    def classes_by_path(self, env):
        return {d["path"]: d["class"] for d in env["documents"]}

    def assert_audit_entry_keys(self, entry):
        self.assertEqual(
            set(entry.keys()),
            {"code", "severity", "message", "element_id", "line"},
        )

    def assert_invalid_map_envelope(self, env, root=None):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertEqual(env["audit"], [])
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["corpus"]["label"], self.corpus)


class TestClassMatching(ClassMapFixture):
    def test_no_match_defaults_to_governed(self):
        env = list_documents(self.root, self.corpus, class_map=())
        self.assertTrue(env["ok"])
        self.assertCountEqual(
            list(self.classes_by_path(env).values()), ["governed"] * 3
        )

    def test_exact_prefix_match_assigns_class(self):
        env = list_documents(
            self.root, self.corpus, class_map=("CHANGELOGS=exempt",)
        )
        self.assertTrue(env["ok"])
        classes = self.classes_by_path(env)
        self.assertEqual(classes["CHANGELOGS/notes.md"], "exempt")
        self.assertEqual(classes["docs/spec/index.md"], "governed")
        self.assertEqual(classes["sessions/sess-1.md"], "governed")

    def test_longest_prefix_wins_over_shallower_prefix(self):
        write(os.path.join(self.root, "docs", "other.md"), SESSION_DOC)
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(
                "docs=governed",
                "docs/spec=exempt",
            ),
        )
        self.assertTrue(env["ok"])
        classes = self.classes_by_path(env)
        self.assertEqual(classes["docs/other.md"], "governed")
        self.assertEqual(classes["docs/spec/index.md"], "exempt")

    def test_split_on_first_equals_only(self):
        # Prefix 'a/b' contains no '='; a hypothetical second '=' stays in CLASS
        # and is invalid — so we verify well-formed multi-slash prefixes work:
        env = list_documents(
            self.root,
            self.corpus,
            class_map=("docs/spec=free-form",),
        )
        self.assertTrue(env["ok"])
        self.assertEqual(
            self.classes_by_path(env)["docs/spec/index.md"], "free-form"
        )

    def test_all_five_valid_class_values_accepted(self):
        for cls in sorted(VALID_CLASSES):
            with self.subTest(cls=cls):
                env = list_documents(self.root, self.corpus, class_map=(f"docs={cls}",))
                self.assertTrue(env["ok"], msg=f"class {cls} rejected")
                self.assertEqual(self.classes_by_path(env)["docs/spec/index.md"], cls)

    def test_file_level_entry_matches_exact_document(self):
        # BLG-sess-docassist-pilot-1: a prefix naming a WHOLE file path must
        # classify that document (longest-prefix match over the relative
        # posix path includes matching the document itself).
        env = list_documents(
            self.root, self.corpus, class_map=("CHANGELOGS/notes.md=exempt",)
        )
        self.assertTrue(env["ok"])
        classes = self.classes_by_path(env)
        self.assertEqual(classes["CHANGELOGS/notes.md"], "exempt")
        self.assertEqual(classes["docs/spec/index.md"], "governed")
        self.assertEqual(classes["sessions/sess-1.md"], "governed")

    def test_file_level_entry_beats_shallower_directory_entry(self):
        env = list_documents(
            self.root,
            self.corpus,
            class_map=(
                "CHANGELOGS=governed",
                "CHANGELOGS/notes.md=exempt",
            ),
        )
        self.assertTrue(env["ok"])
        classes = self.classes_by_path(env)
        self.assertEqual(classes["CHANGELOGS/notes.md"], "exempt")

    def test_prefix_without_segment_boundary_does_not_match(self):
        # 'docs/spe' is a raw string prefix of 'docs/spec/index.md' but not a
        # path prefix: matching is segment-aligned, so it must stay governed.
        env = list_documents(
            self.root, self.corpus, class_map=("docs/spe=exempt",)
        )
        self.assertTrue(env["ok"])
        self.assertEqual(self.classes_by_path(env)["docs/spec/index.md"], "governed")

    def test_leading_slash_prefix_does_not_match(self):
        # '/docs' has a leading slash: per contract PREFIX carries no '/'-ends,
        # so '/docs=exempt' must not classify 'docs/spec/index.md'.
        env = list_documents(self.root, self.corpus, class_map=("/docs=exempt",))
        self.assertTrue(env["ok"])
        # either accepted-as-no-match (governed) or CLASS_MAP_INVALID; never exempt
        if env["ok"]:
            self.assertNotIn("exempt", self.classes_by_path(env).values())


class TestClassFieldOnEnvelopes(ClassMapFixture):
    def test_list_documents_entries_gain_class_key(self):
        env = list_documents(self.root, self.corpus, class_map=())
        self.assertTrue(env["ok"])
        for doc in env["documents"]:
            self.assertIn("class", doc)
            self.assertIn(doc["class"], VALID_CLASSES)

    def test_open_doc_gains_class_key(self):
        env = open_element(
            self.root, self.corpus, "D-WX75VYT3RS", class_map=("CHANGELOGS=exempt",)
        )
        self.assertTrue(env["ok"])
        self.assertIn("class", env["doc"])
        self.assertEqual(env["doc"]["class"], "exempt")

    def test_open_default_class_is_governed(self):
        env = open_element(self.root, self.corpus, "D-QN9J6Y7C9B")
        self.assertTrue(env["ok"])
        self.assertEqual(env["doc"]["class"], "governed")

    def test_resolve_doc_gains_class_key(self):
        env = resolve(
            self.root, self.corpus, "D-K7M3XWQ9RB", class_map=("sessions=decision-record",)
        )
        self.assertTrue(env["ok"])
        self.assertEqual(env["doc"]["class"], "decision-record")

    def test_outline_doc_gains_class_key(self):
        env = outline(
            self.root, self.corpus, "D-QN9J6Y7C9B", class_map=("docs=free-form",)
        )
        self.assertTrue(env["ok"])
        self.assertEqual(env["doc"]["class"], "free-form")

    def test_candidates_keep_exact_key_set_on_ambiguous(self):
        # Same id in two files -> AMBIGUOUS; candidate dicts unchanged.
        write(os.path.join(self.root, "dup.md"), SESSION_DOC.replace("D-K7M3XWQ9RB", "D-M4T8YVH2KC"))
        dup = SESSION_DOC.replace("D-K7M3XWQ9RB", "D-M4T8YVH2KC")
        write(os.path.join(self.root, "dup2.md"), dup)
        env = resolve(
            self.root, self.corpus, "D-M4T8YVH2KC", class_map=("sessions=decision-record",)
        )
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")
        for cand in env["error"]["candidates"]:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})

    def test_audit_entries_keep_exactly_five_keys_with_class_map(self):
        env = list_documents(
            self.root,
            self.corpus,
            class_map=("sessions=decision-record", "CHANGELOGS=exempt"),
        )
        self.assertTrue(env["ok"])
        for entry in env["audit"]:
            self.assert_audit_entry_keys(entry)


class TestInvalidClassMap(ClassMapFixture):
    BAD_ENTRIES = [
        ("bad", "no equals sign at all"),
        ("x=mystery", "unknown class name"),
        ("=exempt", "empty prefix"),
        ("docs=", "empty class"),
        ("CHANGELOGS=EXEMPT", "class names are lowercase hyphenated values"),
        ("a=b=c", "second equals is part of the class -> invalid class 'b=c'"),
    ]

    def test_list_with_bad_entry_is_class_map_invalid(self):
        for entry, why in self.BAD_ENTRIES:
            with self.subTest(entry=entry, why=why):
                env = list_documents(self.root, self.corpus, class_map=(entry,))
                self.assert_invalid_map_envelope(env)
                # message names the bad entry
                self.assertIn(entry, env["error"]["message"])

    def test_open_with_bad_entry_is_class_map_invalid(self):
        env = open_element(self.root, self.corpus, "D-QN9J6Y7C9B", class_map=("x=mystery",))
        self.assert_invalid_map_envelope(env)

    def test_resolve_with_bad_entry_is_class_map_invalid(self):
        env = resolve(self.root, self.corpus, "D-QN9J6Y7C9B", class_map=("x=mystery",))
        self.assert_invalid_map_envelope(env)

    def test_outline_with_bad_entry_is_class_map_invalid(self):
        env = outline(self.root, self.corpus, "D-QN9J6Y7C9B", class_map=("bad",))
        self.assert_invalid_map_envelope(env)

    def test_error_message_names_the_bad_entry(self):
        env = list_documents(self.root, self.corpus, class_map=("a/b=nonsense",))
        self.assertFalse(env["ok"])
        self.assertIn("a/b=nonsense", env["error"]["message"])


if __name__ == "__main__":
    unittest.main()