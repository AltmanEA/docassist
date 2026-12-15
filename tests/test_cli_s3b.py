"""End-to-end CLI tests for the S3b ``apply`` subcommand.

Contract under test (target-task.md §Goal, §Operator decisions):

    python3 -m docassist apply --root R --corpus C --intent FILE
                               --digest HEX [--changelog PATH]

- success → exit 0, stdout JSON envelope ok=true with report.status=="applied"
  and the top-level ``applied`` block; the target file is REALLY changed on
  disk and the per-corpus changelog document is created with its single
  record;
- wrong ``--digest`` → INTENT_MISMATCH envelope, exit 1, NO writes;
- second run of the same intent → ALREADY_APPLIED envelope, exit 1, target
  bytes and changelog unchanged by the refusal;
- missing required flags (--root / --corpus / --intent) or a missing
  --digest → argparse usage errors → exit 2;
- every error-envelope path exits 1; ``--changelog`` custom path respected
  (record lands THERE, default location never created);
- apply over a diverged index cache → INDEX_STALE, exit 1, no records anywhere.

Runs as real subprocesses (``python3 -m docassist``) against temporary corpus
roots, mirroring the legacy S1c/S2/S3a CLI suite style. The ``apply``
subcommand does not exist until slice S3b lands — red until then. Digests are
produced by REAL prepare subprocess runs against the fixture tree, never
hardcoded. Fixture tokens are generated programmatically via mk_id (distinct
salts; fail-fast pairwise uniqueness assert over ALL constants of this module;
literals checked through ID_RE at import).
"""

import hashlib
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


# -- Fixture identifiers -------------------------------------------------------

HOST_DOC_ID = mk_id("D-", 1)     # applied document
PARENT_L1_ID = mk_id("E-", 14)   # replace_body target
SECOND_L1_ID = mk_id("E-", 7)    # untouched neighbour section

_ALL_FIXTURE_IDS = (HOST_DOC_ID, PARENT_L1_ID, SECOND_L1_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.

## Section Two
<!-- @id: {SECOND_L1_ID} | @annotation: second section -->

Second body text without any identifier tokens.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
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


def tree_snapshot(root: str) -> list[tuple[str, str]]:
    """Deterministic (rel_posix_path, sha256-of-content) snapshot of every file."""
    entries: list[tuple[str, str]] = []
    if not os.path.isdir(root):
        return entries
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


class CliS3bFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        write(os.path.join(self.root, "docs", "host.md"), HOST_DOC)
        self.intent_path = os.path.join(self._tmp.name, "intent.json")
        self.host_rel = "docs/host.md"
        self.changelog_rel = os.path.join("CHANGELOGS", f"{CORPUS}.md")

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def host_path(self) -> str:
        return os.path.join(self.root, *self.host_rel.split("/"))

    def canonical_hash(self, element_id: str, text: str = None) -> str:
        """Precondition hash of *element_id* through the implementation seam
        (the hash VALUE contract lives in tests/test_intent.py)."""
        from docassist.intent import subtree_hash
        from docassist.read import _iter_elements
        from docassist.tree import parse_document

        result = parse_document(text or HOST_DOC, path=self.host_rel)
        for el in _iter_elements(result.document):
            if el.id == element_id:
                return subtree_hash(el)
        raise AssertionError(f"element {element_id} absent from the fixture tree")

    def base_intent(self, **overrides) -> dict:
        payload = {
            "intent_id": "cli-s3b-intent",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rewrite the Section One body via the CLI.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": self.canonical_hash(PARENT_L1_ID),
                    "body": "Fully rewritten body landed through the CLI.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def write_intent(self, payload) -> str:
        if isinstance(payload, str):
            write(self.intent_path, payload)  # raw text escape hatch
        else:
            with open(self.intent_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        return self.intent_path

    def fresh_digest(self, intent_payload: dict) -> str:
        """Digest through a REAL prepare subprocess run against this tree."""
        path = self.write_intent(intent_payload)
        proc = run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", path)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)
        return env["report"]["intent_digest"]

    def apply_args(self, **overrides) -> list:
        args = ["apply", "--root", overrides.get("root", self.root),
                "--corpus", overrides.get("corpus", CORPUS),
                "--intent", overrides.get("intent", self.intent_path)]
        if overrides.get("digest", True) is not None:
            args += ["--digest", overrides.get("digest")]
        return args

    def run_apply(self, **overrides) -> subprocess.CompletedProcess:
        return run_cli(*self.apply_args(**overrides))


class TestApplyCliSuccess(CliS3bFixture):
    def test_valid_intent_exits_zero_changes_file_and_creates_changelog(self):
        intent = self.base_intent()
        digest = self.fresh_digest(intent)
        path = self.write_intent(intent)
        before_tree = tree_snapshot(self.root)
        proc = self.run_apply(intent=path, digest=digest)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"], {"status": "fresh"})
        report = env["report"]
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["doc_id"], HOST_DOC_ID)
        self.assertEqual(report["doc_version_before"], "0")
        self.assertEqual(report["doc_version_after"], "1")
        self.assertEqual(report["intent_digest"], digest)
        applied = env["applied"]
        self.assertEqual(set(applied.keys()), {"changed", "changelog", "cache"})
        self.assertGreater(applied["changed"], 0)
        self.assertEqual(applied["cache"], "absent")
        # The target file REALLY changed; only it and the changelog were written.
        after_text = read(self.host_path())
        self.assertNotEqual(after_text, HOST_DOC)
        self.assertIn("Fully rewritten body landed through the CLI.", after_text)
        self.assertIn("@version: 1", after_text.splitlines()[1])
        after_tree = tree_snapshot(self.root)
        before_hashes = dict(before_tree)
        changed_or_new = [rel for rel, digest_h in after_tree
                          if before_hashes.get(rel) != digest_h]
        self.assertEqual(set(changed_or_new),
                         {self.host_rel, self.changelog_rel})
        # No cache was created (none existed before).
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))

    def test_changelog_created_with_h1_blank_line_and_one_record(self):
        intent = self.base_intent()
        digest = self.fresh_digest(intent)
        proc = self.run_apply(intent=self.write_intent(intent), digest=digest)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        content = read(os.path.join(self.root, *self.changelog_rel.split(os.sep)))
        lines = content.split("\n")
        self.assertEqual(lines[0], f"# {CORPUS} changelog")
        self.assertEqual(lines[1], "")
        records = [line for line in lines[2:] if line.strip()]
        self.assertEqual(len(records), 1, content)
        self.assertIn("intent cli-s3b-intent", records[0])
        self.assertIn(f"digest {digest}", records[0])
        self.assertIn(f"doc {HOST_DOC_ID}", records[0])
        self.assertIn("v0->v1", records[0])
        self.assertIn(f"{PARENT_L1_ID}", records[0])

    def test_custom_changelog_path_is_respected(self):
        intent = self.base_intent()
        digest = self.fresh_digest(intent)
        custom_rel = os.path.join("logs", "custom.md")
        custom_path = os.path.join(self.root, *custom_rel.split(os.sep))
        proc = run_cli(*self.apply_args(intent=self.write_intent(intent),
                                        digest=digest),
                       "--changelog", custom_path)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertTrue(os.path.isfile(custom_path))
        first = read(custom_path).split("\n")[0]
        self.assertEqual(first, f"# {CORPUS} changelog")
        # The default location was NOT created alongside it.
        self.assertFalse(os.path.exists(
            os.path.join(self.root, *self.changelog_rel.split(os.sep))))


class TestApplyCliBlockers(CliS3bFixture):
    def test_wrong_digest_is_intent_mismatch_exit_one_without_writes(self):
        intent = self.base_intent()
        good = self.fresh_digest(intent)
        wrong = "b" * 64
        self.assertNotEqual(good, wrong)
        path = self.write_intent(intent)
        before_tree = tree_snapshot(self.root)
        before_doc = read(self.host_path())
        proc = self.run_apply(intent=path, digest=wrong)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INTENT_MISMATCH")
        msg = env["error"]["message"]
        self.assertIn(wrong, msg)
        self.assertIn(good, msg)
        # Zero writes: whole tree identical, changelog never appeared.
        self.assertEqual(tree_snapshot(self.root), before_tree)
        self.assertEqual(read(self.host_path()), before_doc)
        self.assertFalse(os.path.exists(
            os.path.join(self.root, *self.changelog_rel.split(os.sep))))

    def test_second_run_is_already_applied_exit_one_without_changes(self):
        intent = self.base_intent()
        digest = self.fresh_digest(intent)
        path = self.write_intent(intent)
        proc1 = self.run_apply(intent=path, digest=digest)
        self.assertEqual(proc1.returncode, 0, msg=proc1.stderr)
        doc_after_first = read(self.host_path())
        tree_after_first = tree_snapshot(self.root)
        changelog_after_first = read(
            os.path.join(self.root, *self.changelog_rel.split(os.sep)))
        # Same intent, same digest again: the durable record wins.
        proc2 = self.run_apply(intent=path, digest=digest)
        self.assertEqual(proc2.returncode, 1)
        env2 = json.loads(proc2.stdout)
        self.assertFalse(env2["ok"])
        self.assertEqual(env2["error"]["code"], "ALREADY_APPLIED")
        self.assertIn("cli-s3b-intent", env2["error"]["message"])
        self.assertEqual(read(self.host_path()), doc_after_first)
        self.assertEqual(tree_snapshot(self.root), tree_after_first)
        self.assertEqual(
            read(os.path.join(self.root, *self.changelog_rel.split(os.sep))),
            changelog_after_first)

    def test_index_stale_over_diverged_cache_exits_one_without_records(self):
        intent = self.base_intent()
        path = self.write_intent(intent)
        rebuilt = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(rebuilt.returncode, 0, msg=rebuilt.stderr)
        self.make_file("drift/note.md", "# Drift Note\nAppended after caching.\n")
        digest = "0" * 64  # gate order: cache staleness precedes the digest gate
        proc = self.run_apply(intent=path, digest=digest)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())
        # No records anywhere and the target stayed pristine.
        self.assertFalse(os.path.exists(
            os.path.join(self.root, *self.changelog_rel.split(os.sep))))
        self.assertEqual(read(self.host_path()), HOST_DOC)

    def test_non_json_intent_file_is_malformed_envelope_exit_one(self):
        path = self.write_intent("{ this is not JSON ] ")
        proc = self.run_apply(intent=path, digest="0" * 64)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")


class TestApplyCliUsage(CliS3bFixture):
    def test_missing_digest_flag_is_usage_error_exit_two(self):
        intent = self.base_intent()
        path = self.write_intent(intent)
        proc = self.run_apply(intent=path, digest=None)
        self.assertEqual(proc.returncode, 2)

    def test_missing_intent_flag_is_usage_error_exit_two(self):
        proc = run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                       "--digest", "0" * 64)
        self.assertEqual(proc.returncode, 2)

    def test_missing_root_flag_is_usage_error_exit_two(self):
        intent = self.base_intent()
        path = self.write_intent(intent)
        proc = run_cli("apply", "--corpus", CORPUS, "--intent", path,
                       "--digest", "0" * 64)
        self.assertEqual(proc.returncode, 2)

    def test_missing_corpus_flag_is_usage_error_exit_two(self):
        intent = self.base_intent()
        path = self.write_intent(intent)
        proc = run_cli("apply", "--root", self.root, "--intent", path,
                       "--digest", "0" * 64)
        self.assertEqual(proc.returncode, 2)

    def test_unknown_extra_flag_is_usage_error_exit_two(self):
        intent = self.base_intent()
        path = self.write_intent(intent)
        proc = run_cli(*self.apply_args(intent=path, digest="0" * 64),
                       "--bogus-flag", "x")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
