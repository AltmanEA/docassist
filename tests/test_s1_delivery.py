"""Delivery/format contract tests for slice S1 (sess-docassist-api §2.4).

Contract under test (target-task.md items 1–3):

1. COMPACT STDOUT BY DEFAULT (AC1): ``python3 -m docassist …`` prints the
   envelope as compact JSON (``separators=(",", ":")``, ``ensure_ascii=False``)
   followed by exactly ONE trailing newline — no pretty indentation anywhere,
   raw non-ASCII preserved (round-trip identical). The new global ``--pretty``
   flag switches stdout to the previous ``indent=2`` serialization that parses
   identically and also ends with exactly one newline; repeated runs stay
   byte-identical in both modes.

2. RECOVERY FIELD IN EVERY REFUSAL (AC2): every error envelope's ``error``
   object carries ``recovery`` — an object with EXACTLY ONE key: ``heal`` (the
   heal action, ``INDEX_STALE`` only) or ``next``. Fixed mapping verified
   through natural CLI paths: ID_UNRESOLVED (+ sibling ``error.hint`` ==
   ``"try 'resolve --id'"``), INDEX_STALE (heal naming ``reindex``),
   CLASS_MAP_INVALID, OUT_OF_CORPUS, AMBIGUOUS, MALFORMED_INTENT,
   INTENT_MISMATCH, ALREADY_APPLIED, STALE_PRECONDITION, CORPUS_MISMATCH,
   MOVE_COLLISION, INCONSISTENT. MALFORMED_PLAN doubles as the fallback
   exemplar: a code outside the fixed table gets the same centrally-shaped
   ``next`` (verbatim string pinned by NEXT_UNKNOWN_CODE). Existing keys
   (ok/code/message/candidates/corpus/index/audit) unchanged; ``hint`` appears
   ONLY on ID_UNRESOLVED.

3. CLASS-MAP MERGE SEMANTICS (AC3): explicit ``--class-map`` entries are
   MERGED with the repository defaults (CHANGELOGS=exempt,
   sessions=decision-record) instead of replacing them; an explicit entry wins
   over a default sharing its prefix; zero flags behave exactly as before; a
   malformed explicit entry still yields the ``CLASS_MAP_INVALID`` envelope
   with exit 1 (never argparse exit 2) AND now carries the recovery ``next``.

Fixtures mirror tests/test_cli.py / test_cli_s1c.py / test_cli_s3b.py /
test_move_s4b.py: real subprocesses, temporary corpus roots, programmatically
generated mk_id tokens with a fail-fast pairwise-uniqueness assert. Digests
come from REAL prepare subprocess runs, never hardcoded. Red until the
implementation lands (delivery fields absent pre-change).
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


# -- Fixture identifiers -------------------------------------------------------
# Distinct salts in the 48..58 range so these fixtures cannot collide with ids
# minted by older suites running in the same test run.

HOST_DOC_ID = mk_id("D-", 48)     # applied document (prepare/apply flows)
TARGET_L1_ID = mk_id("E-", 49)    # replace_body target inside HOST_DOC
AMBIG_DOC_ID = mk_id("D-", 50)    # document living TWICE -> outline AMBIGUOUS
MISSING_DOC_ID = mk_id("D-", 51)  # well-formed id resolving nowhere
MOVER_DOC_ID = mk_id("D-", 53)    # document moving src -> dst

_ALL_FIXTURE_IDS = (HOST_DOC_ID, TARGET_L1_ID, AMBIG_DOC_ID, MISSING_DOC_ID, MOVER_DOC_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"
SRC_CORPUS = "src-archive"
DST_CORPUS = "dst-handbook"

#: The exact strings pinned by the fixed recovery mapping of the target task.
RECOVERY_HINT_RESOLVE = "try 'resolve --id'"
NEXT_UNKNOWN_CODE = ("correct the defect named in the message and retry — "
                     "refusals write nothing")

GOOD_DOC = """# Unicode Spec
<!-- @id: D-QN9J6Y7C9B | @annotation: Entry — ünïcode check | @version: 1 -->

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Scope and boundaries -->

Scope body text.
"""

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {TARGET_L1_ID} | @annotation: first section -->

Body of section one.
"""

AMBIG_TWIN_A = f"""# Twin Alpha
<!-- @id: {AMBIG_DOC_ID} | @annotation: first holder of the twin id -->

First copy of the ambiguous document.
"""

AMBIG_TWIN_B = f"""# Twin Beta
<!-- @id: {AMBIG_DOC_ID} | @annotation: second holder of the twin id -->

Second copy of the ambiguous document.
"""

MOVED_DOC = f"""# Moved Doc
<!-- @id: {MOVER_DOC_ID} | @annotation: moves between corpora -->

Intro paragraph preserved verbatim by the move.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=WORKTREE,
        capture_output=True,
        text=True,
    )


class DeliveryBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.tmp_dir = self._tmp.name
        write(os.path.join(self.root, "docs", "spec", "index.md"), GOOD_DOC)

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    # -- recovery assertions -----------------------------------------------

    def assert_next_recovery(self, env, expected_text: str) -> None:
        """The error block carries recovery={"next": expected_text}, one key."""
        error = env["error"]
        self.assertIn("recovery", error, f"envelope lacks recovery: {env}")
        self.assertIsInstance(error["recovery"], dict)
        self.assertEqual(list(error["recovery"].keys()), ["next"])
        self.assertEqual(error["recovery"]["next"], expected_text)

    def assert_heal_recovery(self, env) -> None:
        """The error block carries recovery={"heal": ...}, one key, reindex-flavored."""
        error = env["error"]
        self.assertIn("recovery", error, f"envelope lacks recovery: {env}")
        self.assertIsInstance(error["recovery"], dict)
        self.assertEqual(list(error["recovery"].keys()), ["heal"])
        heal = error["recovery"]["heal"]
        self.assertIsInstance(heal, str)
        self.assertTrue(heal.strip())

    def expect_error_env(self, proc, code: str):
        """Exit 1 + parseable stdout envelope with ok=false and *code*."""
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        return env


class TestCompactDefaultOutput(DeliveryBase):
    def test_default_stdout_is_compact_single_line_unicode_and_one_newline(self):
        proc = run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                       "--doc", "D-QN9J6Y7C9B")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertNotIn("\n", proc.stdout.rstrip("\n"))  # exactly one line
        self.assertTrue(proc.stdout.endswith("\n"))
        self.assertFalse(proc.stdout.endswith("\n\n"))
        self.assertNotIn('"\\n  "', proc.stdout)          # no pretty indent marker
        self.assertNotIn('\n  "', proc.stdout)            # no line starting with indent+key
        # ensure_ascii=False: raw non-ASCII bytes preserved
        self.assertIn("ünïcode", proc.stdout)
        self.assertIn("—", proc.stdout)
        # Round-trip identity: compact form re-serializes to itself byte-for-byte.
        env = json.loads(proc.stdout)
        compact = json.dumps(env, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(proc.stdout, compact + "\n")
        self.assertEqual(env["doc"]["annotation"], "Entry — ünïcode check")

    def test_repeated_runs_are_byte_identical_in_compact_mode(self):
        first = run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                        "--doc", "D-QN9J6Y7C9B")
        second = run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                         "--doc", "D-QN9J6Y7C9B")
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(first.stdout, second.stdout)


class TestPrettyFlag(DeliveryBase):
    def pretty_args(self, extra=()):
        return ["outline", "--root", self.root, "--corpus", CORPUS,
                "--doc", "D-QN9J6Y7C9B", *extra]

    def test_pretty_is_indent_two_parses_identically_one_trailing_newline(self):
        plain = run_cli(*self.pretty_args())
        pretty = run_cli(*self.pretty_args(), "--pretty")
        self.assertEqual(pretty.returncode, 0, msg=pretty.stderr)
        self.assertEqual(plain.returncode, 0, msg=plain.stderr)
        env_plain = json.loads(plain.stdout)
        env_pretty = json.loads(pretty.stdout)
        # indent=2 serialization: second line begins with two spaces
        lines = pretty.stdout.splitlines()
        self.assertGreater(len(lines), 1)
        self.assertTrue(lines[1].startswith("  "))
        # Identical semantics on both sides.
        self.assertEqual(env_pretty, env_plain)
        self.assertEqual(pretty.stdout,
                         json.dumps(env_pretty, indent=2, ensure_ascii=False) + "\n")
        self.assertFalse(pretty.stdout.endswith("\n\n"))
        # ensure_ascii=False preserved in pretty mode too.
        self.assertIn("ünïcode", pretty.stdout)

    def test_pretty_accepted_on_other_subcommands_repeated_runs_identical(self):
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS, "--pretty")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        again = run_cli("list", "--root", self.root, "--corpus", CORPUS, "--pretty")
        self.assertEqual(again.returncode, 0, msg=again.stderr)
        self.assertEqual(proc.stdout, again.stdout)
        json.loads(proc.stdout)  # valid JSON


class TestRecoveryMapping(DeliveryBase):
    def test_id_unresolved_via_outline_carries_hint_and_next(self):
        proc = run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                       "--doc", MISSING_DOC_ID)
        env = self.expect_error_env(proc, "ID_UNRESOLVED")
        self.assertEqual(env["error"]["hint"], RECOVERY_HINT_RESOLVE)
        self.assert_next_recovery(env, RECOVERY_HINT_RESOLVE)
        # hint is a SIBLING of recovery, never nested inside it.
        self.assertNotIn("hint", env["error"]["recovery"])

    def test_index_stale_via_list_carries_heal_naming_reindex(self):
        # Build a fresh cache, then diverge it with a post-cache edit.
        built = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        self.make_file("drift/note.md", "# Drift Note\nAdded after caching.\n")
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        env = self.expect_error_env(proc, "INDEX_STALE")
        self.assert_heal_recovery(env)
        heal = env["error"]["recovery"]["heal"]
        self.assertIn("reindex", heal)
        # Envelope hygiene: audit stays empty on refusals.
        self.assertEqual(env["audit"], [])

    def test_class_map_invalid_bad_entry_carries_next_and_no_hint(self):
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--class-map", "badentry")
        env = self.expect_error_env(proc, "CLASS_MAP_INVALID")
        self.assertIn("badentry", env["error"]["message"])
        self.assert_next_recovery(env, (
            "pass well-formed --class-map PREFIX=CLASS entries (CLASS in "
            "governed|glossary|decision-record|exempt|free-form) and retry"))
        # hint belongs ONLY to ID_UNRESOLVED.
        self.assertNotIn("hint", env["error"])

    def test_out_of_corpus_via_mint_carries_next(self):
        ghost = os.path.join(self.tmp_dir, "no-such-root")
        proc = run_cli("mint", "--root", ghost, "--corpus", CORPUS, "--kind", "doc")
        env = self.expect_error_env(proc, "OUT_OF_CORPUS")
        self.assert_next_recovery(env, "point --root at an existing corpus root directory")

    def test_ambiguous_via_duplicate_outline_id_carries_next_and_candidates(self):
        self.make_file("dup/a.md", AMBIG_TWIN_A)
        self.make_file("dup/b.md", AMBIG_TWIN_B)
        proc = run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                       "--doc", AMBIG_DOC_ID)
        env = self.expect_error_env(proc, "AMBIGUOUS")
        self.assert_next_recovery(
            env, "pick one path from error.candidates[] and retry with that exact id")
        # candidates behavior untouched: list of sorted rel paths.
        self.assertEqual(env["error"]["candidates"], ["dup/a.md", "dup/b.md"])

    def test_malformed_intent_via_prepare_carries_next(self):
        intent_path = os.path.join(self.tmp_dir, "broken-intent.json")
        write(intent_path, "{ this is not JSON ] ")
        proc = run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path)
        env = self.expect_error_env(proc, "MALFORMED_INTENT")
        self.assert_next_recovery(
            env, "deliver the element-intent as a readable JSON object file and retry")

    def test_apply_gate_chain_carries_mapped_next_actions(self):
        """INTENT_MISMATCH / ALREADY_APPLIED / STALE_PRECONDITION via apply."""
        self.make_file("docs/host.md", HOST_DOC)

        def canonical_hash(element_id: str) -> str:
            from docassist.intent import subtree_hash
            from docassist.read import _iter_elements
            from docassist.tree import parse_document

            result = parse_document(HOST_DOC, path="docs/host.md")
            for el in _iter_elements(result.document):
                if el.id == element_id:
                    return subtree_hash(el)
            raise AssertionError(f"element {element_id} absent from fixture tree")

        intent = {
            "intent_id": "s1-delivery-intent",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rewrite the Section One body.",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": TARGET_L1_ID},
                "precondition_hash": canonical_hash(TARGET_L1_ID),
                "body": "Fully rewritten body landed through the delivery suite.",
                "rationale": "Section text went stale.",
                "annotation_reviewed": False,
            }],
        }
        intent_path = os.path.join(self.tmp_dir, "intent.json")
        with open(intent_path, "w", encoding="utf-8") as fh:
            json.dump(intent, fh)

        # Good digest straight from prepare.
        prep = run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path)
        self.assertEqual(prep.returncode, 0, msg=prep.stdout)
        good_digest = json.loads(prep.stdout)["report"]["intent_digest"]

        # 1. Wrong digest -> INTENT_MISMATCH.
        proc = run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path, "--digest", "b" * 64)
        env = self.expect_error_env(proc, "INTENT_MISMATCH")
        self.assert_next_recovery(
            env, "re-run 'docassist prepare' to obtain a fresh intent_digest "
                 "for the delivered intent")

        # 2. First good apply lands (exit 0), second -> ALREADY_APPLIED.
        first = run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                        "--intent", intent_path, "--digest", good_digest)
        self.assertEqual(first.returncode, 0, msg=first.stdout)
        proc = run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path, "--digest", good_digest)
        env = self.expect_error_env(proc, "ALREADY_APPLIED")
        self.assert_next_recovery(
            env, "no action — the change already landed; verify via the "
                 "changelog record")

    def test_stale_precondition_via_base_version_drift_before_any_apply(self):
        """STALE_PRECONDITION through its simplest natural CLI path."""
        from docassist.intent import subtree_hash
        from docassist.read import _iter_elements
        from docassist.tree import parse_document

        result = parse_document(HOST_DOC, path="docs/host.md")
        precondition = next(
            subtree_hash(el) for el in _iter_elements(result.document)
            if el.id == TARGET_L1_ID
        )
        intent = {
            "intent_id": "s1-delivery-stale",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "99",   # declared version does not exist
            "summary": "Rewrite the Section One body.",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": TARGET_L1_ID},
                "precondition_hash": precondition,
                "body": "Rewritten body.",
                "rationale": "Section text went stale.",
                "annotation_reviewed": False,
            }],
        }
        self.make_file("docs/host.md", HOST_DOC)
        intent_path = os.path.join(self.tmp_dir, "stale-intent.json")
        with open(intent_path, "w", encoding="utf-8") as fh:
            json.dump(intent, fh)
        proc = run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path)
        env = self.expect_error_env(proc, "STALE_PRECONDITION")
        self.assert_next_recovery(
            env, "re-run 'docassist prepare', re-confirm with the operator, "
                 "then apply with the new digest")

    def test_move_same_root_and_corpus_is_corpus_mismatch_with_next(self):
        proc = run_cli(
            "move", "--root", self.root, "--corpus", SRC_CORPUS,
            "--doc", MOVER_DOC_ID, "--to-root", self.root,
            "--to-corpus", SRC_CORPUS,
        )
        env = self.expect_error_env(proc, "CORPUS_MISMATCH")
        self.assert_next_recovery(
            env, "pass a destination root and label distinct from the source "
                 "(--to-root/--to-corpus)")

    def test_move_occupied_destination_is_move_collision_with_next(self):
        self.make_file("docs/moved.md", MOVED_DOC)
        other_root = os.path.join(self.tmp_dir, "other-root")
        os.makedirs(other_root, exist_ok=True)
        # The default destination path (same relative path) is occupied here.
        write(os.path.join(other_root, "docs", "moved.md"),
              "# Occupant\nUnrelated content that must not be overwritten.\n")
        proc = run_cli(
            "move", "--root", self.root, "--corpus", SRC_CORPUS,
            "--doc", MOVER_DOC_ID, "--to-root", other_root,
            "--to-corpus", DST_CORPUS,
        )
        env = self.expect_error_env(proc, "MOVE_COLLISION")
        self.assert_next_recovery(
            env, "re-run the identical move to converge, or choose --to-path "
                 "no different document occupies")

    def test_unknown_code_gets_fallback_next(self):
        """Fallback contract for a code OUTSIDE the fixed mapping.

        ALIAS_CYCLE is structurally unreachable through real corpora (see
        aliases.py), so the fallback branch has no natural CLI trigger; the
        pinned shape it must take is nevertheless exercised here: ``merge
        --into X --from X --from X`` refuses with MALFORMED_PLAN through the
        same central producer, carrying one-key recovery text — every error
        envelope rides the identical centrally-shaped recovery object. The
        fallback STRING itself (generic next clause of the target-task table)
        is pinned verbatim by NEXT_UNKNOWN_CODE for the default branch.
        """
        gone = mk_id("D-", 56)    # survivor, also repeated among --from flags
        other = mk_id("D-", 57)   # second distinct absorbed id (must be live)
        self.make_file("docs/gone.md", f"""# Gone Doc
<!-- @id: {gone} | @annotation: survivor -->

Body.
""")
        self.make_file("docs/other.md", f"""# Other Doc
<!-- @id: {other} | @annotation: first absorbed doc -->

Body.
""")
        proc = run_cli("merge", "--root", self.root, "--corpus", CORPUS,
                       "--into", gone, "--from", other, "--from", other)
        env = self.expect_error_env(proc, "MALFORMED_PLAN")
        recovery = env["error"]["recovery"]
        self.assertEqual(list(recovery.keys()), ["next"])
        self.assertIsInstance(recovery["next"], str)
        self.assertTrue(recovery["next"].strip())

    def test_integrity_inconsistent_stamp_without_record_carries_next(self):
        # Stamp the document metadata with '@changelog: applied <intent>' while
        # no changelog record exists -> the S3c integrity gate refuses reads.
        stamped = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot | @changelog: applied s1-ghost-intent -->

Intro paragraph.
"""
        self.make_file("docs/host.md", stamped)
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        env = self.expect_error_env(proc, "INCONSISTENT")
        self.assert_next_recovery(
            env, "re-apply the same intent+digest — the apply heal arm "
                 "completes the missing changelog record")


class TestFallbackNoHintElsewhere(DeliveryBase):
    def test_hint_only_on_id_unresolved_among_produced_refusals(self):
        procs = [
            run_cli("outline", "--root", self.root, "--corpus", CORPUS,
                    "--doc", MISSING_DOC_ID),
            run_cli("list", "--root", self.root, "--corpus", CORPUS,
                    "--class-map", "badentry"),
            run_cli("outline", "--root", os.path.join(self.tmp_dir, "ghost"),
                    "--corpus", CORPUS, "--doc", "D-QN9J6Y7C9B"),
        ]
        for proc, expected in zip(procs,
                                  ("ID_UNRESOLVED", "CLASS_MAP_INVALID",
                                   "OUT_OF_CORPUS")):
            self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
            env = json.loads(proc.stdout)
            self.assertFalse(env["ok"])
            self.assertEqual(env["error"]["code"], expected)
            if expected == "ID_UNRESOLVED":
                self.assertEqual(env["error"]["hint"], RECOVERY_HINT_RESOLVE)
            else:
                self.assertNotIn("hint", env["error"])


class TestClassMapMergeSemantics(DeliveryBase):
    def setUp(self):
        super().setUp()
        self.make_file("CHANGELOGS/notes.md",
                       "# Changelog Notes\n<!-- @id: D-QN9J6Y7C9B -->\n")
        self.make_file("sessions/sess-1.md",
                       "# Session Record\n<!-- @id: E-7K3QF9M2XA -->\n")

    def classes_of(self, env):
        return {d["path"]: d["class"] for d in env["documents"]}

    def test_partial_class_map_keeps_defaults_for_other_prefixes(self):
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--class-map", "docs=glossary")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        classes = self.classes_of(env)
        self.assertEqual(classes["docs/spec/index.md"], "glossary")
        # Defaults survive the merge.
        self.assertEqual(classes["CHANGELOGS/notes.md"], "exempt")
        self.assertEqual(classes["sessions/sess-1.md"], "decision-record")

    def test_explicit_entry_overrides_default_sharing_its_prefix(self):
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--class-map", "CHANGELOGS=governed")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        classes = self.classes_of(json.loads(proc.stdout))
        self.assertEqual(classes["CHANGELOGS/notes.md"], "governed")
        # The OTHER default is untouched.
        self.assertEqual(classes["sessions/sess-1.md"], "decision-record")

    def test_zero_flag_behaviour_is_the_old_defaults_only(self):
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        classes = self.classes_of(json.loads(proc.stdout))
        self.assertEqual(classes["CHANGELOGS/notes.md"], "exempt")
        self.assertEqual(classes["sessions/sess-1.md"], "decision-record")
        self.assertEqual(classes["docs/spec/index.md"], "governed")

    def test_malformed_entry_after_merge_yields_envelope_exit_one(self):
        # Even with VALID defaults in play a bad explicit entry keeps the old
        # envelope refusal path: CLASS_MAP_INVALID, exit 1 (never usage 2).
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--class-map", "docs=glossary", "--class-map", "badentry")
        env = self.expect_error_env(proc, "CLASS_MAP_INVALID")
        self.assertIn("badentry", env["error"]["message"])
        self.assertEqual(env["audit"], [])


if __name__ == "__main__":
    unittest.main()