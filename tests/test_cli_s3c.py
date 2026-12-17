"""End-to-end CLI tests for slice S3c: the INCONSISTENT gate surfacing through
the read subcommands, the crash-between-renames recovery via ``apply``, and the
UNCOMMITTED_DRIFT advisory in the write-path envelopes.

Contract under test (target-task.md §CLI / §Goal):

- No new subcommands. Reads on an inconsistent corpus (document stamped
  ``@changelog: applied <id>`` whose changelog record is absent) -> error
  envelope ok=false error.code=="INCONSISTENT" on stdout, exit 1; the tree is
  untouched by the refusal.
- Recovery e2e: scripted crash (real apply subprocess -> delete the changelog
  file) -> read exits 1 INCONSISTENT -> re-``apply`` of the SAME intent with a
  CURRENT-tree digest completes the missing record (exit 0, report.status
  "applied", applied.fix=="changelog-completed") -> the next read exits 0
  fresh again -> a second apply answers ALREADY_APPLIED, exit 1.
- UNCOMMITTED_DRIFT battery: prepare→apply→direct edit→prepare shows the
  five-key advisory {code, severity, message(element_id/line nulls)} while the
  exit code stays 0; after committing the edit the advisory disappears.
- Digests come from REAL prepare subprocess runs against the fixture tree,
  never hardcoded. Fixture tokens via mk_id (distinct salts; fail-fast
  pairwise-uniqueness assert over ALL constants of this module). The legacy
  353 stay green UNMODIFIED.
"""

import hashlib
import json
import os
import shutil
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

HOST_DOC_ID = mk_id("D-", 4)        # the stamped host document
PARENT_L1_ID = mk_id("E-", 14)      # replace_body target inside HOST_DOC
SECOND_L1_ID = mk_id("E-", 7)       # untouched neighbour section

_ALL_FIXTURE_IDS = (HOST_DOC_ID, PARENT_L1_ID, SECOND_L1_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

AUDIT_KEYS_EXACT = {"code", "severity", "message", "element_id", "line"}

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


HAS_GIT = shutil.which("git") is not None


class CliS3cFixture(unittest.TestCase):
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

    def changelog_path(self) -> str:
        return os.path.join(self.root, *self.changelog_rel.split("/"))

    def canonical_hash(self, element_id: str, text: str = None) -> str:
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
            "intent_id": "cli-s3c-intent",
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
        with open(self.intent_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        return self.intent_path

    def run_prepare(self, intent_payload=None) -> subprocess.CompletedProcess:
        path = self.intent_path if intent_payload is None \
            else self.write_intent(intent_payload)
        return run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", path)

    def run_apply(self, digest: str, intent_path: str = None,
                  extra: tuple = ()) -> subprocess.CompletedProcess:
        return run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path or self.intent_path,
                       "--digest", digest, *extra)

    def fresh_digest(self, intent_payload) -> str:
        """Digest through a REAL prepare subprocess run against this tree."""
        proc = self.run_prepare(intent_payload)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)
        return env["report"]["intent_digest"]

    def heal_intent_for(self, post_bytes: str, intent_id: str) -> dict:
        """The fix-path intent: same identity/ops as the original, op hash
        recomputed from the CURRENT (post-first-apply) bytes."""
        healed = self.base_intent(intent_id=intent_id)
        healed["ops"][0]["precondition_hash"] = self.canonical_hash(
            PARENT_L1_ID, post_bytes)
        return healed


class TestReadsOnInconsistentCorpus(CliS3cFixture):
    """Every read subcommand answers the INCONSISTENT envelope, exit 1."""

    def stamp_and_break_history(self, intent_id: str = "cli-s3c-intent") -> str:
        """Real apply (record lands), then DELETE the changelog: the rename
        window closed mid-crash."""
        intent = self.base_intent(intent_id=intent_id)
        digest = self.fresh_digest(intent)
        path = self.write_intent(intent)
        proc = self.run_apply(digest, intent_path=path)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        os.remove(self.changelog_path())
        return intent_id

    def check_read_exits_one_inconsistent(self, args, intent_id: str):
        before = tree_snapshot(self.root)
        proc = run_cli(*args)
        self.assertEqual(proc.returncode, 1, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INCONSISTENT")
        msg = env["error"]["message"]
        self.assertIn(HOST_DOC_ID, msg)
        self.assertIn(intent_id, msg)
        self.assertIn("changelog", msg)
        self.assertEqual(env["audit"], [])
        # Reads refuse WITHOUT writing anything.
        self.assertEqual(tree_snapshot(self.root), before)

    def test_list_subcommand_exit_one_inconsistent(self):
        intent_id = self.stamp_and_break_history()
        self.check_read_exits_one_inconsistent(
            ["list", "--root", self.root, "--corpus", CORPUS], intent_id)

    def test_outline_subcommand_exit_one_inconsistent(self):
        intent_id = self.stamp_and_break_history()
        self.check_read_exits_one_inconsistent(
            ["outline", "--root", self.root, "--corpus", CORPUS,
             "--doc", HOST_DOC_ID], intent_id)

    def test_open_subcommand_exit_one_inconsistent(self):
        intent_id = self.stamp_and_break_history()
        self.check_read_exits_one_inconsistent(
            ["open", "--root", self.root, "--corpus", CORPUS,
             "--id", PARENT_L1_ID], intent_id)

    def test_resolve_subcommand_exit_one_inconsistent(self):
        intent_id = self.stamp_and_break_history()
        self.check_read_exits_one_inconsistent(
            ["resolve", "--root", self.root, "--corpus", CORPUS,
             "--id", PARENT_L1_ID], intent_id)


class TestCrashRecoveryE2E(CliS3cFixture):
    """Scripted sequence: apply -> crash (record lost) -> read INCONSISTENT ->
    fix apply (exit 0) -> read fresh -> second apply ALREADY_APPLIED."""

    def test_full_recovery_script_via_cli(self):
        intent = self.base_intent()
        digest = self.fresh_digest(intent)
        path = self.write_intent(intent)

        # 1. Real apply lands the rewrite + the record.
        proc1 = self.run_apply(digest, intent_path=path)
        self.assertEqual(proc1.returncode, 0, msg=proc1.stderr)
        post_bytes = read(self.host_path())
        self.assertIn("@version: 1", post_bytes.splitlines()[1])

        # 2. Crash simulation: the record half of the rename vanished.
        os.remove(self.changelog_path())

        # 3. First read of anything refuses INCONSISTENT, exit 1.
        read_proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(read_proc.returncode, 1, msg=read_proc.stderr)
        env = json.loads(read_proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "INCONSISTENT")

        # 4. Fix: re-apply the SAME intent with the digest apply recomputes
        #    over the CURRENT tree. The CLI prepare cannot mint it here: on the
        #    BROKEN tree the integrity gate outranks prepare's own report
        #    assembly (prepare exits 1 INCONSISTENT), so the fix digest goes
        #    through the in-process formulation mirroring write.apply's own
        #    gate-7 recomputation instead.
        # AMBIGUOUS: the contract says "re-apply of the SAME intent+digest" but
        # also "digest recomputed from CURRENT state"; encoded as op hashes
        # re-minted from post-crash bytes + a gate-7-form digest computed
        # in-process (verified equal to prepare's projected-preimage form on
        # healthy trees). A different digest derivation fails steps 5/7 by design.
        healed = self.heal_intent_for(post_bytes, "cli-s3c-intent")
        fix_path = self.write_intent(healed)
        fix_digest = self.current_tree_digest(healed)

        #    The pre-check documents WHY the CLI prepare cannot mint it.
        blocked = self.run_prepare(healed)
        self.assertEqual(blocked.returncode, 1)
        self.assertEqual(json.loads(blocked.stdout)["error"]["code"],
                         "INCONSISTENT")

        # 5. The fix apply completes: exit 0, status applied, fix marker.
        proc_fix = self.run_apply(fix_digest, intent_path=fix_path)
        self.assertEqual(proc_fix.returncode, 0, msg=proc_fix.stderr)
        env_fix = json.loads(proc_fix.stdout)
        self.assertTrue(env_fix["ok"])
        self.assertEqual(env_fix["report"]["status"], "applied")
        self.assertEqual(env_fix["applied"]["fix"], "changelog-completed")
        # Document bytes unchanged by the completion (no rewrite/bump).
        self.assertEqual(read(self.host_path()), post_bytes)
        records = [line for line in read(self.changelog_path())
                   .split("\n")[2:] if line.strip()]
        self.assertEqual(len(records), 1, read(self.changelog_path()))
        self.assertIn("intent cli-s3c-intent ", records[0])

        # 6. The next read is fresh again, exit 0 — and no INCONSISTENT entry
        #    anywhere (the completed record satisfies the gate).
        # S3: --audit keeps the "no INCONSISTENT code" check non-vacuous.
        proc_after = run_cli("list", "--root", self.root, "--corpus", CORPUS, "--audit")
        self.assertEqual(proc_after.returncode, 0, msg=proc_after.stderr)
        env_after = json.loads(proc_after.stdout)
        self.assertTrue(env_after["ok"])
        self.assertNotIn("INCONSISTENT",
                         [e["code"] for e in env_after["audit"]])

        # 7. Plain second apply of the completed pair: ALREADY_APPLIED, exit 1.
        proc_again = self.run_apply(fix_digest, intent_path=fix_path)
        self.assertEqual(proc_again.returncode, 1)
        env_again = json.loads(proc_again.stdout)
        self.assertFalse(env_again["ok"])
        self.assertEqual(env_again["error"]["code"], "ALREADY_APPLIED")

    def current_tree_digest(self, intent_payload: dict) -> str:
        """Digest apply recomputes over the live tree (gate-7 formulation):
        prepare-style projection is unavailable via the CLI on a broken tree,
        so mirror write.apply's own recomputation in-process (stdlib only)."""
        from docassist.intent import intent_digest
        from docassist.read import scan_corpus
        from docassist.write import _parse_s1c_args, _resolve_target_in_scan

        mapping, foreign_or_error = _parse_s1c_args((), ())
        scan = scan_corpus(self.root, CORPUS)
        preimages = []
        for op in intent_payload["ops"]:
            target = op["target"]
            identifier = target.get("element_id") or target.get("parent_id")
            element, _owner = _resolve_target_in_scan(scan, identifier)
            if "element_id" in target:
                preimages.append({"element_id": element.id,
                                  "hash": op["precondition_hash"]})
            else:
                preimages.append({
                    "parent_id": element.id,
                    "paragraph_ordinal": target["paragraph_ordinal"],
                    "hash": op["precondition_hash"],
                })
        return intent_digest(intent_payload, preimages)


@unittest.skipUnless(HAS_GIT, "git executable not available")
class TestUncommittedDriftBatteryE2E(CliS3cFixture):
    """Design §5 battery line: prepare→apply→direct edit→prepare shows the
    drift advisory at exit 0; after commit the advisory disappears."""

    def git(self, *args):
        proc = subprocess.run(["git", *args], cwd=self.root,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        return proc

    def init_clean_repo(self) -> None:
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "T")
        self.git("add", "-A")
        self.git("commit", "-qm", "clean corpus seed")

    def drift_entries(self, env) -> list:
        buckets = [env.get("audit", [])]
        report = env.get("report")
        if isinstance(report, dict):
            buckets.append(report.get("audit", {}).get("findings", []))
        out = []
        for bucket in buckets:
            out.extend(e for e in bucket if e.get("code") == "UNCOMMITTED_DRIFT")
        return out

    def test_direct_edit_visible_to_next_write_call_as_advisory(self):
        self.init_clean_repo()
        # Baseline: clean committed tree -> no drift advisory, exit 0.
        intent = self.base_intent()
        proc_clean = self.run_prepare(intent)
        self.assertEqual(proc_clean.returncode, 0, msg=proc_clean.stderr)
        env_clean = json.loads(proc_clean.stdout)
        self.assertTrue(env_clean["ok"])
        self.assertEqual(self.drift_entries(env_clean), [])

        # Direct edit to a committed governed file, left uncommitted.
        # AMBIGUOUS: the battery line says only "a direct edit … becomes
        # visible"; encoded for an edit APPENDED to the target document's body
        # (still parsing cleanly) — an implementer probing different rel paths
        # (e.g. CHANGELOGS/ too) still satisfies the >=1-entry assertion, but
        # the message must name the edited file's rel path.
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("drift appended directly\n")
        edited_text = read(self.host_path())
        edited = self.base_intent()
        edited["ops"][0]["precondition_hash"] = self.canonical_hash(
            PARENT_L1_ID, edited_text)

        proc = self.run_prepare(edited)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], proc.stdout)  # NEVER blocks
        entries = self.drift_entries(env)
        self.assertGreaterEqual(len(entries), 1, json.dumps(env)[:800])
        for entry in entries:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)
            self.assertEqual(entry["code"], "UNCOMMITTED_DRIFT")
            self.assertEqual(entry["severity"], "advisory")
            self.assertIn(self.host_rel.replace(os.sep, "/"), entry["message"])
            self.assertIsNone(entry["element_id"])
            self.assertIsNone(entry["line"])

        # After committing the edit the very same call is silent again.
        self.git("add", "-A")
        self.git("commit", "-qm", "land the drift")
        proc_after = self.run_prepare(edited)
        self.assertEqual(proc_after.returncode, 0, msg=proc_after.stderr)
        env_after = json.loads(proc_after.stdout)
        self.assertTrue(env_after["ok"])
        self.assertEqual(self.drift_entries(env_after), [])

    def test_reads_on_a_dirty_repo_stay_clean_and_exit_zero(self):
        self.init_clean_repo()
        with open(self.host_path(), "a", encoding="utf-8") as fh:
            fh.write("uncommitted drift on a clean-reading corpus\n")
        before = tree_snapshot(self.root)
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS, "--audit")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        codes = [e["code"] for e in env["audit"]]
        self.assertNotIn("UNCOMMITTED_DRIFT", codes)
        self.assertEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
