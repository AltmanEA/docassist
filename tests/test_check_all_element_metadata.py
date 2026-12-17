#!/usr/bin/env python3
"""Tests for the element-metadata advisory rule (BLG-sessmeta-1 tooling step).

Consensus sess-meta-principles (2026-12-17), principle §4.9 of
`docs/spec/project-concept/index.md` (D-M-1): every unit of information under
a level-2 heading carries its own minimal metadata block — an identifier, one
annotation sentence, aliases when needed. Fields stating importance, priority
or rank MUST NOT appear in the block (D-M-5: rank is derived, never stored).
A missing block is a structural advisory finding; the corpus is completed
incrementally through the ordinary approval cycle, so a corpus-scale finding
flood is EXPECTED and informational. Medium ceiling, never-gating (precedent
guide-stale / manifest-source-drift — the block-mode hook greps
`severity=high` and must never trip on this group).

Carrier format (precedent D2-A, sess-impl-design-2 §2.2): ONE line directly
under the heading — `<!-- @id: <id> | @annotation: <one phrase> | @aliases: a, b -->`.

Scope is the dual-tree scan: host corpus (docs/spec, docs/guide, docs/en)
plus every document loaded from --core-root; core-tree findings carry the
`core:` file prefix (core is a separate read-only tree, its paths must not
masquerade as host paths).

Fixture style mirrors tests/test_check_all_ca3_skipguard.py: build an
isolated tree, then vary reality.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    ".council", "tools"))

import check_all  # noqa: E402

_RULE = "element-metadata"


def _doc(body: str) -> str:
    return "# Test Document\n\n" + body


def _meta(ident="E-TESTID0001", annotation="Scope and boundaries.",
          extra=""):
    return f"<!-- @id: {ident} | @annotation: {annotation}{extra} -->\n"


class _Fixture:
    """Isolated repo with a docs/spec tree holding one or more documents."""

    def __init__(self, docs=None, core_docs=None):
        self.root = os.path.join(tempfile.mkdtemp(), "repo")
        docs = docs or {}
        for rel, text in docs.items():
            path = os.path.join(self.root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        self.core_root = None
        if core_docs is not None:
            self.core_root = os.path.join(tempfile.mkdtemp(), "core")
            for rel, text in core_docs.items():
                path = os.path.join(self.core_root, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)

    def findings(self):
        return check_all.scan(self.root, rules=[_RULE],
                              core_root=self.core_root)


class TestMissingBlock(unittest.TestCase):
    def test_missing_block_under_h2_is_medium_finding(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\nSome prose content here.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)
        f = found[0]
        self.assertEqual(f["rule"], _RULE)
        self.assertEqual(f["severity"], "medium")
        self.assertEqual(f["file"], "docs/spec/alpha/index.md")
        self.assertIn("line 3", f["description"])

    def test_valid_block_passes(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n" + _meta() + "\nSome prose content here.\n")})
        self.assertEqual(fx.findings(), [])

    def test_block_with_aliases_passes(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n"
            + _meta(extra=" | @aliases: one, first")
            + "\nSome prose content here.\n")})
        self.assertEqual(fx.findings(), [])

    def test_multiple_sections_reported_per_heading(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\nProse one.\n\n"
            "## Section Two\n\n" + _meta(annotation="Second element.")
            + "\nProse two.\n\n"
            "## Section Three\n\nProse three.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 2)
        descs = [f["description"] for f in found]
        self.assertTrue(any("line 3" in d for d in descs), descs)
        self.assertTrue(any("line 13" in d for d in descs), descs)

    def test_h1_and_h3_never_required(self):
        """Only level-2 headings carry the obligation in this detector."""
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n" + _meta() + "\n"
            "### Sub One\n\nProse.\n\n### Sub Two\n\nMore prose.\n")})
        self.assertEqual(fx.findings(), [])


class TestBlockValidity(unittest.TestCase):
    def test_forbidden_rank_field_flagged(self):
        for key in ("rank", "priority", "importance"):
            with self.subTest(key=key):
                fx = _Fixture({"docs/spec/alpha/index.md": _doc(
                    "## Section One\n\n<!-- @id: E-TESTID0001 | "
                    f"@annotation: Scope. | @{key}: high -->\n\nProse.\n")})
                found = fx.findings()
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["rule"], _RULE)
                self.assertEqual(found[0]["severity"], "medium")
                self.assertIn(key, found[0]["description"])

    def test_block_without_annotation_flagged(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n<!-- @id: E-TESTID0001 -->\n\nProse.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)
        self.assertIn("annotation", found[0]["description"])

    def test_block_without_id_flagged(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n<!-- @annotation: Scope. -->\n\nProse.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)
        self.assertIn("id", found[0]["description"])

    def test_comment_not_a_meta_block_still_missing(self):
        """A plain HTML comment (no @-keys) under the heading is NOT a
        metadata block — the block itself is missing."""
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n<!-- just a note -->\n\nProse.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)

    def test_non_comment_content_under_heading_is_missing(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n" + _meta() + "\n")})
        # valid block, empty body otherwise: no findings
        self.assertEqual(fx.findings(), [])


class TestFenceHandling(unittest.TestCase):
    def test_headings_inside_fences_ignored(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n" + _meta() + "\n"
            "````markdown\n## Example Heading\n\nexample body\n````\n")})
        self.assertEqual(fx.findings(), [])

    def test_fence_marker_as_first_content_line_is_missing(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\n```\ncode\n```\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)


class TestDualTreeScope(unittest.TestCase):
    def test_core_tree_scanned_with_core_prefix(self):
        fx = _Fixture(
            docs={"docs/spec/alpha/index.md": _doc(
                "## Section One\n\n" + _meta() + "\nProse.\n")},
            core_docs={"docs/spec/glossary/index.md": _doc(
                "## Terms\n\nProse in the core tree.\n")})
        found = fx.findings()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["file"],
                         "core:docs/spec/glossary/index.md")
        self.assertIn("core documentation tree", found[0]["description"])

    def test_same_rel_path_both_trees_yields_two_findings(self):
        body = _doc("## Section One\n\nProse.\n")
        fx = _Fixture(docs={"docs/spec/alpha/index.md": body},
                      core_docs={"docs/spec/alpha/index.md": body})
        found = fx.findings()
        self.assertEqual(len(found), 2)
        self.assertEqual({f["file"] for f in found},
                         {"docs/spec/alpha/index.md",
                          "core:docs/spec/alpha/index.md"})

    def test_no_core_root_means_host_only(self):
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## Section One\n\nProse.\n")})
        found = fx.findings()
        self.assertTrue(all(not f["file"].startswith("core:")
                            for f in found))


class TestRegistration(unittest.TestCase):
    def test_rule_group_registered(self):
        self.assertIn(_RULE, check_all.RULE_GROUPS)
        self.assertEqual(check_all.RULE_GROUPS[_RULE], {_RULE})

    def test_dispatch_registered(self):
        names = [name for name, _ in check_all.RULE_DISPATCH]
        self.assertIn(_RULE, names)

    def test_exit_codes_never_critical(self):
        """A whole corpus of block-less docs stays at rc=1 (no high)."""
        fx = _Fixture({"docs/spec/alpha/index.md": _doc(
            "## One\n\nProse.\n\n## Two\n\nMore prose.\n")})
        rc = check_all.main(["--root", fx.root, "--rule", _RULE])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
