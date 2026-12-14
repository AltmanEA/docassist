"""End-to-end CLI tests for the S2 subcommands: ``reindex`` and ``mint``.

Contract under test (target-task.md §4, decisions D-S2-1/A + D-S2-3/A):

- ``reindex --root DIR --corpus LABEL`` scans, rebuilds the cache and answers
  ok=true / exit 0 with ``index.status == "rebuilt"``; it never answers
  INDEX_STALE itself (it heals staleness);
- after a tree edit the read commands answer ``INDEX_STALE`` (exit 1), and a
  fresh ``reindex`` restores them to fresh reads (exit 0);
- ``mint --kind doc|element [--count N]`` issues N new Crockford Base32 ids of
  the matching prefix WITHOUT touching ANY file in the corpus (snapshot of the
  whole tree via os.walk before/after must be identical; no ``.docassist/``
  may appear); usage violations (missing kind via argparse choices, count < 1,
  bogus kind) are usage errors → exit 2;
- mint over a stale-but-cached corpus answers ``INDEX_STALE`` → exit 1.

Runs as real subprocesses (``python3 -m docassist``) against temporary corpus
roots, mirroring the legacy S1c CLI suite style. The ``mint``/``reindex``
subcommands do not exist until slice S2 lands — red until then.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import hashlib


WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_RE = re.compile(r"^[DE]-[0-9A-HJKMNP-TV-Z]{10}$")

CORPUS = "project-spec"

DOC_A_ID = "D-QN9J6Y7C9B"
L1_E_ID = "E-VS2SZVS47K"
RETIRED_R = "E-XAAZQ4Y4VG"

BASE_DOC = f"""# Base Document
<!-- @id: {DOC_A_ID} | @annotation: CLI fixture host -->

## Scope Section
<!-- @id: {L1_E_ID} | @annotation: Claims one retired id | @replaces: {RETIRED_R} -->

Section body text.
"""



def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run_cli(*args: str, root_cwd: str | None = None) -> subprocess.CompletedProcess:
    """Invoke ``python3 -m docassist …`` from the worktree (package location)."""
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=root_cwd or WORKTREE,
        capture_output=True,
        text=True,
    )


def tree_snapshot(root: str) -> list[tuple[str, str]]:
    """Deterministic (rel_posix_path, sha256-of-content) snapshot of every file."""
    entries: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
            entries.append((rel, digest))
    entries.sort()
    return entries


class CliFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        write(os.path.join(self.root, "docs", "base.md"), BASE_DOC)

    # -- helpers ------------------------------------------------------------

    def edit_base_doc(self) -> None:
        path = os.path.join(self.root, "docs", "base.md")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\nAppended after the cache snapshot.\n")

    def assert_index_stale_envelope(self, env):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())


class TestReindexSubcommand(CliFixture):
    def test_reindex_valid_corpus_exits_zero_with_rebuilt_status(self):
        proc = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"]["status"], "rebuilt")
        self.assertEqual(env["audit"], [])

    def test_list_after_edit_is_stale_exit_one_then_reindex_restores_fresh_exit_zero(self):
        self.assertEqual(
            run_cli("reindex", "--root", self.root, "--corpus", CORPUS).returncode, 0
        )
        self.edit_base_doc()
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 1)
        self.assert_index_stale_envelope(json.loads(proc.stdout))

        proc = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["index"]["status"], "rebuilt")

        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"], {"status": "fresh"})


class TestMintSubcommandHappyPath(CliFixture):
    def test_mint_doc_count_three_returns_three_distinct_tokens_and_leaves_the_tree_untouched(self):
        before = tree_snapshot(self.root)
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS,
            "--kind", "doc", "--count", "3",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])
        minted = env["minted"]
        self.assertEqual(len(minted), 3)
        self.assertEqual(len(set(minted)), 3)
        for token in minted:
            self.assertRegex(token, TOKEN_RE)
            self.assertTrue(token.startswith("D-"))
        # No writes anywhere: the whole tree is byte-identical afterwards.
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse(os.path.isdir(os.path.join(self.root, ".docassist")))

    def test_mint_element_kind_yields_E_prefixed_tokens(self):
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS,
            "--kind", "element", "--count", "2",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        minted = env["minted"]
        self.assertEqual(len(minted), 2)
        self.assertEqual(len(set(minted)), 2)
        for token in minted:
            self.assertRegex(token, TOKEN_RE)
            self.assertTrue(token.startswith("E-"))

    def test_mint_default_count_without_flag_issues_exactly_one_token(self):
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS, "--kind", "doc"
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(len(env["minted"]), 1)


class TestMintUsageErrors(CliFixture):
    def test_missing_kind_argument_is_a_usage_error_exit_two(self):
        proc = run_cli("mint", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2)

    def test_bogus_kind_is_rejected_by_argparse_choices_exit_two(self):
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS, "--kind", "bogus"
        )
        self.assertEqual(proc.returncode, 2)

    def test_count_zero_is_a_usage_error_exit_two(self):
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS,
            "--kind", "doc", "--count", "0",
        )
        self.assertEqual(proc.returncode, 2)

    def test_negative_count_is_a_usage_error_exit_two(self):
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS,
            "--kind", "element", "--count", "-5",
        )
        self.assertEqual(proc.returncode, 2)


class TestMintStalenessInteraction(CliFixture):
    def test_mint_over_cached_but_stale_corpus_answers_index_stale_exit_one(self):
        self.assertEqual(
            run_cli("reindex", "--root", self.root, "--corpus", CORPUS).returncode, 0
        )
        self.edit_base_doc()
        before = tree_snapshot(self.root)
        proc = run_cli(
            "mint", "--root", self.root, "--corpus", CORPUS,
            "--kind", "doc", "--count", "1",
        )
        self.assertEqual(proc.returncode, 1)
        self.assert_index_stale_envelope(json.loads(proc.stdout))
        # Even the failed mint wrote nothing into the corpus.
        self.assertEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()