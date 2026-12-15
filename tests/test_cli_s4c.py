"""Minimal end-to-end CLI tests for slice S4c: the ``split``/``merge`` subcommands.

Contract under test (target-task-s4c.md §CLI shapes):

    docassist split --root DIR --corpus L --doc D-OLD --plan FILE [--changelog P]
    docassist merge --root DIR --corpus L --into D-KEEP --from D-GONE \
        [--from ...] [--changelog P]

Four tests only (unit-level behaviour lives in tests/test_topology_s4c.py):

1. SPLIT HAPPY PATH: exit 0; stdout parses as an ok=true envelope naming every
   MINTED successor id (found by diffing pre/post scan ids — mint values are
   cryptographically random and cannot be predicted); changed_paths is a plain
   list covering the three new rel paths, the changelog and the old rel.
2. SPLIT MALFORMED PLAN REFUSAL: nonzero exit with code MALFORMED_PLAN carried
   in the stdout JSON envelope (exit 1 — operational refusal, not usage error).
3. MERGE HAPPY PATH: exit 0; ok=true envelope names the survivor and absorbed
   ids; changed_paths lists the survivor rel and both absorbed rels.
4. DISCOVERABILITY: ``--help`` output lists BOTH ``split`` and ``merge``.

Fixtures use distinct salts through mk_id with a fail-fast pairwise-uniqueness
assert over ALL constants of this module (pattern from tests/test_apply.py /
tests/test_cli_s4b.py); salts here stay disjoint from tests/test_topology_s4c.py
(51..79 vs 80..89). The import resolves only after slice S4c lands — red until
then (expected baseline failure). No git commands are ever run here.
"""

import json
import os
import re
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


# -- Fixture identifiers (salts 80..89, disjoint from every other suite) -------

CLI_SPLIT_DOC_ID = mk_id("D-", 80)      # the document split via the CLI
CLI_SPLIT_L1_A_ID = mk_id("E-", 81)     # first L1 of CLI_SPLIT_DOC_ID
CLI_SPLIT_L1_B_ID = mk_id("E-", 82)     # second L1 of CLI_SPLIT_DOC_ID
CLI_MERGE_KEEP_ID = mk_id("D-", 83)     # survivor merged via the CLI
CLI_MERGE_GONE_ID = mk_id("D-", 84)     # absorbed doc of the CLI merge
CLI_MERGE_GONE_L1_ID = mk_id("E-", 85)  # its sole L1
CLI_DEAD_DOC_ID = mk_id("D-", 86)       # well-formed token resolving nowhere

_ALL_FIXTURE_IDS = (
    CLI_SPLIT_DOC_ID, CLI_SPLIT_L1_A_ID, CLI_SPLIT_L1_B_ID,
    CLI_MERGE_KEEP_ID, CLI_MERGE_GONE_ID, CLI_MERGE_GONE_L1_ID,
    CLI_DEAD_DOC_ID,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "cli-topo-spec"

CLI_SPLIT_DOC = f"""# Cli Split Source
<!-- @id: {CLI_SPLIT_DOC_ID} | @annotation: source document split through the CLI -->

Intro paragraph rides into the first planned document.

## Cli Section A
<!-- @id: {CLI_SPLIT_L1_A_ID} | @annotation: first cli section -->

A body must arrive byte-identically.

## Cli Section B
<!-- @id: {CLI_SPLIT_L1_B_ID} | @annotation: second cli section -->

B body must arrive byte-identically.
"""

CLI_MERGE_KEEP = f"""# Cli Merge Survivor
<!-- @id: {CLI_MERGE_KEEP_ID} | @annotation: cli survivor absorbing one retired doc -->

Cli survivor intro stays put.

## Cli Keep Section
<!-- @id: {mk_id("E-", 87)} | @annotation: local cli survivor section -->

Cli keep body.
"""

CLI_MERGE_GONE = f"""# Cli Merge Absorbed
<!-- @id: {CLI_MERGE_GONE_ID} | @annotation: cli document absorbed by the merge -->

## Cli Gone Section
<!-- @id: {CLI_MERGE_GONE_L1_ID} | @annotation: absorbed cli section -->

Cli gone body travels into the survivor.
"""

NEW_ID_RE = re.compile(r"\b[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}\b")


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def run_cli(*args: str) -> subprocess.CompletedProcess:
    """Invoke ``python3 -m docassist …`` from the worktree (package location)."""
    worktree = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=worktree,
        capture_output=True,
        text=True,
    )


def ids_in_text(root: str) -> set[str]:
    """Every well-formed id token appearing anywhere under *root* (pre-split ids)."""
    found: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            with open(os.path.join(dirpath, name), encoding="utf-8") as fh:
                found.update(NEW_ID_RE.findall(fh.read()))
    return found


class CliS4cFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        write(os.path.join(self.root, "docs", "cli-split.md"), CLI_SPLIT_DOC)

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def plan_path(self, documents, name: str = "plan.json") -> str:
        path = os.path.join(self.root, "plans", name)
        write(path, json.dumps({"documents": documents}))
        return path

    def changelog_path(self) -> str:
        return os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")

    def run_split(self, **overrides) -> subprocess.CompletedProcess:
        # Orchestrator fixture fix (S4c): lazy default — eager
        # two_way_plan_path() overwrote the test's own bad plan when both
        # used the default plan.json filename.
        kwargs = {
            "root": self.root,
            "corpus": CORPUS,
            "doc": CLI_SPLIT_DOC_ID,
        }
        if "plan" not in overrides:
            kwargs["plan"] = self.two_way_plan_path()
        kwargs.update(overrides)
        args = ["split"]
        for key, value in kwargs.items():
            args += [f"--{key.replace('_', '-')}", value]
        return run_cli(*args)

    def two_way_plan_path(self) -> str:
        return self.plan_path([
            {"path": "out/a.md", "title": "A Part", "l1_ids": [CLI_SPLIT_L1_A_ID]},
            {"path": "out/b.md", "title": "B Part", "l1_ids": [CLI_SPLIT_L1_B_ID]},
        ])

    def run_merge(self, **overrides) -> subprocess.CompletedProcess:
        kwargs = {
            "root": self.root,
            "corpus": CORPUS,
            "into": CLI_MERGE_KEEP_ID,
            "from": CLI_MERGE_GONE_ID,
        }
        kwargs.update(overrides)
        args = ["merge"]
        for key, value in kwargs.items():
            args += [f"--{key.replace('_', '-')}", value]
        return run_cli(*args)


class TestSplitCliHappyPath(CliS4cFixture):
    def test_split_exits_zero_with_every_minted_id_in_the_envelope(self):
        before_ids = ids_in_text(self.root)
        proc = self.run_split()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)

        # Minted values are unpredictable: locate them as the NEW well-formed
        # tokens introduced by the split, then demand the envelope names each.
        after_ids = ids_in_text(self.root)
        new_ids = after_ids - before_ids
        self.assertGreaterEqual(len(new_ids), 2,
                                f"no minted ids found after split: {after_ids}")
        blob = json.dumps(env, sort_keys=True)
        for new_id in new_ids:
            self.assertIn(new_id, blob,
                          f"envelope must name every minted id {new_id}: {env}")

        # changed_paths: plain list (single root — NOT move's label-keyed object)
        # covering the two new files, the changelog and the removed old file.
        changed = env.get("changed_paths")
        self.assertIsInstance(changed, list,
                              "changed_paths must be a plain list for single-root ops")
        expected = {"out/a.md", "out/b.md", f"CHANGELOGS/{CORPUS}.md",
                    os.path.join("docs", "cli-split.md").replace(os.sep, "/")}
        self.assertEqual(expected - set(changed), set(),
                          f"changed_paths incomplete: {sorted(changed)}")
        # And the physical tree matches.
        self.assertFalse(os.path.exists(os.path.join(self.root, "docs", "cli-split.md")))
        for rel in ("out/a.md", "out/b.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.root, *rel.split("/"))),
                            f"missing split output {rel}")


class TestSplitCliMalformedPlan(CliS4cFixture):
    def test_malformed_plan_refusal_carries_the_code_on_stdout_json(self):
        bad = self.plan_path([
            {"path": "out/only.md", "title": "Everything",
             "l1_ids": [CLI_SPLIT_L1_A_ID]},
        ])
        proc = self.run_split(plan=bad)
        self.assertNotEqual(proc.returncode, 0, msg=proc.stdout)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_PLAN")
        # Refusal hygiene: nothing was written to the corpus.
        self.assertFalse(os.path.exists(os.path.join(self.root, "out")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "docs", "cli-split.md")))


class TestMergeCliHappyPath(CliS4cFixture):
    def test_merge_exits_zero_naming_survivor_and_absorbed(self):
        make_file_rel = "docs/cli-merge.md"
        self.make_file(make_file_rel, CLI_MERGE_KEEP)
        self.make_file("docs/cli-gone.md", CLI_MERGE_GONE)
        proc = self.run_merge()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)

        blob = json.dumps(env, sort_keys=True)
        for ident in (CLI_MERGE_KEEP_ID, CLI_MERGE_GONE_ID):
            self.assertIn(ident, blob,
                          f"envelope must name {ident}: {env}")

        changed = set(env.get("changed_paths", []))
        expected = {"docs/cli-merge.md", "docs/cli-gone.md",
                    f"CHANGELOGS/{CORPUS}.md"}
        self.assertEqual(expected - changed, set(),
                          f"changed_paths incomplete: {sorted(changed)}")
        self.assertFalse(os.path.exists(os.path.join(self.root, "docs", "cli-gone.md")))
        merged = read(os.path.join(self.root, *make_file_rel.split("/")))
        self.assertIn("@replaces:", merged)
        self.assertIn(CLI_MERGE_GONE_ID, merged)
        self.assertIn("## Cli Gone Section", merged)


class TestTopologyCliDiscoverability(CliS4cFixture):
    def test_help_lists_both_split_and_merge_subcommands(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("split", proc.stdout)
        self.assertIn("merge", proc.stdout)


if __name__ == "__main__":
    unittest.main()
