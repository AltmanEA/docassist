"""Minimal end-to-end CLI tests for slice S4b: the ``move`` subcommand.

Contract under test (target-task-s4b.md §CLI shape):

    docassist move --root <src> --corpus <src-label> --doc D-... \
        --to-root <dst> --to-corpus <dst-label> [--to-path <rel.md>] \
        [--changelog <path>] [--to-changelog <path>]

Three tests only (the unit-level behaviour lives in tests/test_move_s4b.py):

1. HAPPY PATH: exit 0; stdout parses as an ok=true envelope whose serialized
   form names BOTH corpus labels and reports changed_paths keyed by those
   labels.
2. REFUSAL: a missing doc id -> NONZERO exit with the error code ID_UNRESOLVED
   carried in the stdout JSON envelope.
3. DISCOVERABILITY: ``--help`` output lists the ``move`` subcommand.

Fixtures use distinct salts through mk_id with a fail-fast pairwise-uniqueness
assert over ALL constants of this module (pattern from tests/test_apply.py /
tests/test_cli_s3c.py). The import resolves only after slice S4b lands — red
until then (expected baseline failure). No git commands are ever run here.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from docassist.metadata import ID_RE


def mk_id(prefix: str, salt: int) -> str:
    """Deterministic, alphabet-checked D1-A token: prefix + 10 valid chars."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # excludes I, L, O, U
    body = "".join(alphabet[(salt * (i + 3) + i * 11) % len(alphabet)] for i in range(10))
    token = prefix + body
    assert ID_RE.match(token), f"fixture id generation broke: {token!r}"
    return token


# -- Fixture identifiers (salts 48..49, disjoint from every other suite) -------

CLI_DOC_ID = mk_id("D-", 48)        # the document moved via the CLI
CLI_L1_ID = mk_id("E-", 49)         # L1 section inside CLI_DOC_ID

_ALL_FIXTURE_IDS = (CLI_DOC_ID, CLI_L1_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

SRC_CORPUS = "cli-src-archive"
DST_CORPUS = "cli-dst-handbook"

CLI_DOC = f"""# Cli Moved Doc
<!-- @id: {CLI_DOC_ID} | @annotation: moved through the CLI -->

Intro paragraph travels intact across corpora.

## Section One
<!-- @id: {CLI_L1_ID} | @annotation: first section -->

Body arrives byte-identically at the destination root.
"""


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run_cli(*args: str) -> subprocess.CompletedProcess:
    """Invoke ``python3 -m docassist …`` from the worktree (package location)."""
    worktree = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=worktree,
        capture_output=True,
        text=True,
    )


class CliS4bFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = os.path.join(self._tmp.name, "roots")
        self.src_root = os.path.join(base, "src")
        self.dst_root = os.path.join(base, "dst")
        os.makedirs(self.src_root, exist_ok=True)
        os.makedirs(self.dst_root, exist_ok=True)
        self.doc_rel = "docs/moved.md"
        write(os.path.join(self.src_root, *self.doc_rel.split("/")), CLI_DOC)

    def dst_doc_path(self) -> str:
        return os.path.join(self.dst_root, *self.doc_rel.split("/"))

    def run_move(self, **overrides) -> subprocess.CompletedProcess:
        kwargs = {
            "root": self.src_root,
            "corpus": SRC_CORPUS,
            "doc": CLI_DOC_ID,
            "to_root": self.dst_root,
            "to_corpus": DST_CORPUS,
        }
        kwargs.update(overrides)
        args = ["move"]
        for key, value in kwargs.items():
            args += [f"--{key.replace('_', '-')}", value]
        return run_cli(*args)


class TestMoveCliHappyPath(CliS4bFixture):
    def test_move_exits_zero_with_both_labels_in_envelope(self):
        proc = self.run_move()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)
        blob = json.dumps(env, sort_keys=True)
        self.assertIn(SRC_CORPUS, blob)
        self.assertIn(DST_CORPUS, blob)
        # changed_paths follows the two-keyed-label convention (§Report).
        self.assertIsInstance(env.get("changed_paths"), dict)
        self.assertIn(SRC_CORPUS, env["changed_paths"])
        self.assertIn(DST_CORPUS, env["changed_paths"])
        self.assertTrue(os.path.isfile(self.dst_doc_path()))
        self.assertFalse(os.path.exists(
            os.path.join(self.src_root, *self.doc_rel.split("/"))))


class TestMoveCliRefusal(CliS4bFixture):
    def test_missing_doc_id_exits_nonzero_with_id_unresolved(self):
        dead = mk_id("D-", 50)  # well-formed token, resolves nowhere
        proc = self.run_move(doc=dead)
        self.assertNotEqual(proc.returncode, 0, msg=proc.stdout)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")


class TestMoveCliDiscoverability(CliS4bFixture):
    def test_help_lists_the_move_subcommand(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("move", proc.stdout)


if __name__ == "__main__":
    unittest.main()