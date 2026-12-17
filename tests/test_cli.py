"""Tests for the thin CLI: ``python3 -m docassist outline``.

Contract (target-task.md §CLI):

- usage: ``python3 -m docassist outline --root DIR --corpus LABEL --doc ID``;
- prints the envelope as compact JSON by default (separators + ensure_ascii=False,
  one trailing newline); ``--pretty`` switches to indent=2 (slice S1 §2.4 AC1);
- exit code 0 when ok is true, 1 when ok is false, 2 on argparse usage errors;
- all three flags required.

Run via subprocess from the worktree root so ``python3 -m docassist``
resolves against the package under test.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GOOD_DOC = """# CLI Spec
<!-- @id: D-QN9J6Y7C9B | @annotation: Entry — ünïcode check | @version: 1 -->

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Scope and boundaries -->

Scope body text.
"""


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=WORKTREE,
        capture_output=True,
        text=True,
    )


class CliBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        spec_dir = os.path.join(self.root, "docs", "spec")
        os.makedirs(spec_dir, exist_ok=True)
        with open(os.path.join(spec_dir, "index.md"), "w", encoding="utf-8") as fh:
            fh.write(GOOD_DOC)

    def base_args(self, doc="D-QN9J6Y7C9B"):
        return ["outline", "--root", self.root, "--corpus", "project-spec", "--doc", doc]


class TestCliExitCodes(CliBase):
    def test_success_exit_zero_and_json_on_stdout(self):
        proc = run_cli(*self.base_args())
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)  # must be valid JSON
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"]["label"], "project-spec")
        self.assertEqual(proc.stderr.strip(), "")

    def test_unresolved_id_exit_one_with_error_envelope(self):
        proc = run_cli(*self.base_args(doc="D-ZZZZZZZZZZ"))
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertEqual(env["corpus"]["label"], "project-spec")

    def test_invalid_doc_format_exit_one(self):
        proc = run_cli(*self.base_args(doc="nope"))
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")

    def test_missing_flag_is_usage_error_exit_two(self):
        # omit --corpus
        proc = run_cli(
            "outline", "--root", self.root, "--doc", "D-QN9J6Y7C9B"
        )
        self.assertEqual(proc.returncode, 2)

    def test_no_flags_at_all_is_usage_error_exit_two(self):
        proc = run_cli("outline")
        self.assertEqual(proc.returncode, 2)

    def test_unknown_subcommand_is_usage_error_exit_two(self):
        proc = run_cli("list", "--root", self.root, "--corpus", "c", "--doc", "D-QN9J6Y7C9B")
        self.assertIn(proc.returncode, (2,))


class TestCliOutputFormat(CliBase):
    def test_json_uses_indent_and_keeps_unicode(self):
        # S1 §2.4 AC1: default stdout is COMPACT JSON (no pretty indentation)
        # with ensure_ascii=False preserved; --pretty restores the indent=2 form.
        proc = run_cli(*self.base_args())
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertNotIn("\n", proc.stdout.rstrip("\n"))  # single compact line
        self.assertTrue(proc.stdout.endswith("\n"))
        self.assertFalse(proc.stdout.endswith("\n\n"))    # exactly one newline
        # ensure_ascii=False -> raw non-ASCII preserved in output bytes
        self.assertIn("ünïcode", proc.stdout)
        env_default = json.loads(proc.stdout)

        pretty = run_cli(*self.base_args(), "--pretty")
        self.assertEqual(pretty.returncode, 0, msg=pretty.stderr)
        # indent=2 -> second line begins with two spaces of indentation
        lines = pretty.stdout.splitlines()
        self.assertGreater(len(lines), 1)
        self.assertTrue(lines[1].startswith("  "))
        # round-trip identical semantics across both modes
        self.assertEqual(json.loads(pretty.stdout), env_default)
        self.assertEqual(env_default["doc"]["annotation"], "Entry — ünïcode check")

    def test_deterministic_repeated_runs(self):
        first = run_cli(*self.base_args())
        second = run_cli(*self.base_args())
        # both runs must succeed with byte-identical envelopes
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(first.stdout, second.stdout)

    def test_no_files_written_by_cli(self):
        before = _snapshot(self.root)
        proc = run_cli(*self.base_args())
        after = _snapshot(self.root)
        # the read succeeded and wrote nothing
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(before, after)


def _snapshot(directory: str):
    out = []
    for dirpath, _dirnames, filenames in os.walk(directory):
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            out.append((os.path.relpath(full, directory), os.path.getsize(full)))
    return sorted(out)


if __name__ == "__main__":
    unittest.main()