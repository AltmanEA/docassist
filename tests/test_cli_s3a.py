"""End-to-end CLI tests for the S3a ``prepare`` subcommand.

Contract under test (target-task.md §CLI):

    python3 -m docassist prepare --root R --corpus C --intent FILE
                                 [--class-map ...] [--corpus-root ...] [--changelog PATH]

- success → exit 0, stdout JSON envelope ok=true with the report (report_id,
  status "prepared", intent_digest) and index fresh; the corpus tree is
  byte-identical afterwards (snapshot via os.walk + sha256 before/after);
- the intent file does not exist / is not valid JSON → MALFORMED_INTENT
  envelope on stdout, exit 1;
- every blocker code path (STALE_PRECONDITION, ANNOTATION_UNREVIEWED,
  MULTI_DOC_UNSUPPORTED, OUT_OF_CORPUS, INDEX_STALE, PARSE_ERROR) → exit 1;
- missing required flags (--root / --corpus / --intent) or an unknown extra
  flag → argparse usage errors → exit 2;
- the optional ``--changelog`` flag is accepted alongside everything else.

Runs as real subprocesses (``python3 -m docassist``) against temporary corpus
roots, mirroring the legacy S1c/S2 CLI suite style. The ``prepare`` subcommand
does not exist until slice S3a lands — red until then. Fixture tokens are
generated programmatically via mk_id (distinct salts; fail-fast pairwise
uniqueness assert over ALL constants of this module; literals checked through
ID_RE at import).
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

HOST_DOC_ID = mk_id("D-", 1)     # prepared document
PARENT_L1_ID = mk_id("E-", 14)   # replace_body target
FOREIGN_DOC_ID = mk_id("D-", 15) # foreign document under the same root
FOREIGN_EL_ID = mk_id("E-", 8)   # live element owned by the foreign document
SECOND_L1_ID = mk_id("E-", 7)    # rename_label target inside the host document

_ALL_FIXTURE_IDS = (HOST_DOC_ID, PARENT_L1_ID, FOREIGN_DOC_ID, FOREIGN_EL_ID,
                    SECOND_L1_ID)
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

FOREIGN_DOC = f"""# Foreign Doc
<!-- @id: {FOREIGN_DOC_ID} | @annotation: unrelated neighbour -->

## Foreign Element
<!-- @id: {FOREIGN_EL_ID} | @annotation: lives in the foreign document -->

Foreign body text.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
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


class CliS3aFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        write(os.path.join(self.root, "docs", "host.md"), HOST_DOC)
        self.intent_path = os.path.join(self._tmp.name, "intent.json")

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def canonical_hash(self, element_id: str, text: str = None) -> str:
        """Precondition hash of *element_id* computed through the implementation
        seam itself (the hash VALUE contract lives in tests/test_intent.py)."""
        from docassist.intent import subtree_hash
        from docassist.read import _iter_elements
        from docassist.tree import parse_document

        result = parse_document(text or HOST_DOC, path="docs/host.md")
        for el in _iter_elements(result.document):
            if el.id == element_id:
                return subtree_hash(el)
        raise AssertionError(f"element {element_id} absent from the fixture tree")

    def base_intent(self) -> dict:
        return {
            "intent_id": "cli-s3a-intent",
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

    def write_intent(self, payload) -> str:
        if isinstance(payload, str):
            write(self.intent_path, payload)  # raw text escape hatch
        else:
            with open(self.intent_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        return self.intent_path

    def prepare_args(self, **overrides) -> list:
        args = ["prepare", "--root", overrides.get("root", self.root),
                "--corpus", overrides.get("corpus", CORPUS),
                "--intent", overrides.get("intent", self.intent_path)]
        return args

    def run_prepare(self, **overrides) -> subprocess.CompletedProcess:
        return run_cli(*self.prepare_args(**overrides))


class TestPrepareCliSuccess(CliS3aFixture):
    def test_valid_intent_exits_zero_with_prepared_report_and_untouched_tree(self):
        path = self.write_intent(self.base_intent())
        before = tree_snapshot(self.root)
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["index"], {"status": "fresh"})
        report = env["report"]
        self.assertRegex(report["report_id"], r"^RPT-[0-9A-HJ-KM-NP-TV-Z]{10}$")
        self.assertEqual(report["status"], "prepared")
        self.assertEqual(report["doc_id"], HOST_DOC_ID)
        self.assertEqual(report["doc_version_before"], "0")
        self.assertEqual(report["doc_version_after"], "1")
        self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$")
        # Read-only end to end: the whole tree is byte-identical afterwards.
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))

    def test_optional_flags_class_map_corpus_root_changelog_are_accepted(self):
        path = self.write_intent(self.base_intent())
        proc = run_cli(*self.prepare_args(intent=path),
                       "--class-map", "CHANGELOGS=exempt",
                       "--corpus-root", f"OTHER={os.path.join(self._tmp.name, 'absent')}",
                       "--changelog", os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])


class TestPrepareCliIntentFileErrors(CliS3aFixture):
    def test_missing_intent_file_is_malformed_exit_one(self):
        proc = self.run_prepare(intent=os.path.join(self._tmp.name, "nope.json"))
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")

    def test_non_json_intent_file_is_malformed_exit_one(self):
        path = self.write_intent("{ this is not JSON ] ")
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")

    def test_json_but_not_an_object_is_malformed_exit_one(self):
        path = self.write_intent("[1, 2, 3]")
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")


class TestPrepareCliBlockers(CliS3aFixture):
    def test_stale_precondition_exits_one(self):
        path = self.write_intent(self.base_intent())
        self.make_file("docs/host.md",
                       HOST_DOC.replace("Body of section one.", "Edited after hashing."))
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION")
        self.assertIn(PARENT_L1_ID, env["error"]["message"])

    def test_annotation_unreviewed_exits_one(self):
        intent = self.base_intent()
        intent["ops"][0].update({
            "op": "rename_label",
            "target": {"element_id": SECOND_L1_ID},
            "label": "Renamed",
            "precondition_hash": self.canonical_hash(SECOND_L1_ID),
            "annotation_reviewed": False,
        })
        del intent["ops"][0]["body"]
        path = self.write_intent(intent)
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "ANNOTATION_UNREVIEWED")

    def test_multi_doc_unsupported_exits_one_naming_both_ids(self):
        self.make_file("foreign/doc.md", FOREIGN_DOC)
        intent = self.base_intent()
        intent["ops"][0]["target"] = {"element_id": FOREIGN_EL_ID}
        intent["ops"][0]["precondition_hash"] = "a" * 64
        path = self.write_intent(intent)
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "MULTI_DOC_UNSUPPORTED")
        self.assertIn(FOREIGN_DOC_ID, env["error"]["message"])
        self.assertIn(HOST_DOC_ID, env["error"]["message"])

    def test_out_of_corpus_root_exits_one_first(self):
        path = self.write_intent(self.base_intent())
        proc = self.run_prepare(root=os.path.join(self._tmp.name, "missing"), intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")

    def test_index_stale_after_cache_divergence_exits_one(self):
        path = self.write_intent(self.base_intent())
        rebuilt = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(rebuilt.returncode, 0, msg=rebuilt.stderr)
        self.make_file("docs/host.md", HOST_DOC + "\nDrift appended post-cache.\n")
        proc = self.run_prepare(intent=path)
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())


class TestPrepareCliUsage(CliS3aFixture):
    def test_missing_intent_flag_is_usage_error_exit_two(self):
        proc = run_cli("prepare", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2)

    def test_missing_root_flag_is_usage_error_exit_two(self):
        path = self.write_intent(self.base_intent())
        proc = run_cli("prepare", "--corpus", CORPUS, "--intent", path)
        self.assertEqual(proc.returncode, 2)

    def test_missing_corpus_flag_is_usage_error_exit_two(self):
        path = self.write_intent(self.base_intent())
        proc = run_cli("prepare", "--root", self.root, "--intent", path)
        self.assertEqual(proc.returncode, 2)

    def test_unknown_extra_flag_is_usage_error_exit_two(self):
        path = self.write_intent(self.base_intent())
        proc = run_cli(*self.prepare_args(intent=path), "--bogus-flag", "x")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
