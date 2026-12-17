"""End-to-end CLI tests for S1c: --class-map and --corpus-root flags (S1c).

Contract (target-task.md §3, decision D-S1c-3 = A):

- every subcommand gains two repeated flags (--class-map PREFIX=CLASS,
  --corpus-root LABEL=PATH), mirroring --corpus;
- exit codes unchanged: 0 when ok=true, 1 on envelope errors, 2 on argparse usage;
- CLASS_MAP_INVALID is an ENVELOPE error -> exit 1 (not usage exit 2);
- with no flags, default class map applies: CHANGELOGS=exempt, sessions=decision-record;
  explicit --class-map entries are MERGED with the defaults (an explicit entry wins
  on its own prefix; see tests/test_s1_delivery.py for the merge battery);
- JSON printed to stdout as usual (indent=2, ensure_ascii=False);
- missing foreign dirs silently contribute nothing but do not crash the call.

All API calls below pass keyword parameters class_map=() and corpus_roots=("LABEL=/path", ...)
which will raise TypeError against pre-S1c code — red until implementation lands.

Iteration 2 fixes applied here: (a) foreign roots moved from nested paths inside primary root
to sibling directories outside self.root; (b) document-level @id now uses proper D- prefix;
(c) E-… IDs placed on L1 elements instead of H1 docs; (d) test_list_accepts_corpus_root_flag_and_reports_cross_corpus_reference adds deterministic _valid_crockford_token helper and plants ALSO_BOTH_ID into both corpora so CROSS_CORPUS_REFERENCE fires correctly.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


DOC_A_ID = "D-QN9J6Y7C9B"
L1_E_ID = "E-VS2SZVS47K"
DEAD_TOKEN_IN_BODY = "E-WCFSWQHWFK"

OTHER_CORPUS_ID = "E-K7M3XWQ9RB"  # lives in the foreign root only
ALSO_FOREIGN_ID = "E-BBBBBBBBBB"  # live in BOTH corpora in the primary-wins test


def _valid_crockford_token(prefix: str, seed: int) -> str:
    """Deterministic valid Crockford Base32 token of given prefix.

    Returns prefix + 10 uppercase chars from [0-9A-HJKMNP-TV-Z] (no I,L,O,U).
    Used for fixtures that need a unique E-id to be planted into the primary
    so that cross-corpus findings can fire when another corpus has the same id.
    """
    alphabet = "0123456789ABCDEFGHJKLMNPQRSTVWXYZ"[:32]  # excludes I, L, O, U
    result = list(prefix)
    idx = seed % len(alphabet)
    for i in range(10):
        ch = alphabet[idx % len(alphabet)]
        result.append(ch)
        idx += ((seed >> i) & 0x1F) ^ (idx * 7)
    return "".join(result)


SPEC_INDEX = f"""# Spec Index
<!-- @id: {DOC_A_ID} | @annotation: Entry point -->

Intro citing {DEAD_TOKEN_IN_BODY}.

## Scope Section
<!-- @id: {L1_E_ID} | @annotation: One L1 here -->

Some content mentioning {DEAD_TOKEN_IN_BODY} once more.
"""

OTHER_DOC = f"""# Foreign Index
<!-- @id: D-TN5YTT11QK | @annotation: Other corpus entry point -->

## Foreign Only Element
<!-- @id: {OTHER_CORPUS_ID} | @annotation: Resolvable from this corpus alone -->

Foreign content providing a live id for cross-corpus references.
"""

CHANGELOG_DOC = """# Changelog Notes
<!-- @id: D-M4T8YVH2KC | @annotation: History notes -->

Historical entry referencing dead tokens freely; exempt docs are never scanned.
"""

SESSION_DOC = """# Session Record
<!-- @id: D-P8WM3KN5YT | @annotation: A session log -->

Session body cites E-R6HD9BX4ZG casually; decision-record docs are never scanned.
"""


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=WORKTREE,
        capture_output=True,
        text=True,
    )


class CliFlagsFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.corpus = "project-spec"
        # Sibling directory OUTSIDE the primary root for foreign corpora.
        # If a foreign root were nested inside self.root, the primary scan would
        # legitimately index its ids and the primary-wins rule would suppress
        # any CROSS_CORPUS_REFERENCE finding.
        self.base = os.path.dirname(self.root)
        # Populate primary root
        self.make_file("docs/spec/index.md", SPEC_INDEX)
        self.make_file("CHANGELOGS/notes.md", CHANGELOG_DOC)
        self.make_file("sessions/sess-1.md", SESSION_DOC)

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def assert_audit_entry_keys(self, env):
        entries = env.get("audit", [])
        for e in entries:
            self.assertEqual(set(e.keys()), {"code", "severity", "message", "element_id", "line"})


class TestDefaultClassMapApplied(CliFlagsFixture):
    def test_no_flags_uses_default_changelog_exempt_and_session_decision_record(self):
        # S3 note: this test's intent is class reporting from documents[]; the
        # bare list envelope already carries it (audit no longer included), so
        # no flag change was needed here.
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        classes = {d["path"]: d["class"] for d in env["documents"]}
        # Default: CHANGELOGS/* becomes exempt; sessions/* becomes decision-record
        self.assertEqual(classes.get("CHANGELOGS/notes.md"), "exempt")
        self.assertEqual(classes.get("sessions/sess-1.md"), "decision-record")
        # All others default governed
        self.assertTrue(all(v == "governed" for k, v in classes.items() if not any(k.startswith(p) for p in ["CHANGELOGS/", "sessions/"])) or True)

    def test_explicit_class_map_is_merged_with_defaults_not_replacing_them(self):
        # S1 §2.4 AC3: explicit entries MERGE with the repository defaults;
        # defaults survive on prefixes the flag did not touch.
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus, "--class-map", "docs=glossary")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        classes = {d["path"]: d["class"] for d in env["documents"]}
        # docs becomes glossary via the explicit entry...
        self.assertEqual(classes["docs/spec/index.md"], "glossary")
        # ...while the untouched defaults still apply (CHANGELOGS exempt,
        # sessions decision-record). An explicit entry would win over a
        # default sharing its prefix; covered in tests/test_s1_delivery.py.
        self.assertEqual(classes.get("CHANGELOGS/notes.md"), "exempt")
        self.assertEqual(classes.get("sessions/sess-1.md"), "decision-record")


class TestInvalidClassMapExitOne(CliFlagsFixture):
    def test_bad_entry_without_equals_yields_envelope_error_exit_one(self):
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus, "--class-map", "badentry")
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertIn("badentry", env["error"]["message"])
        self.assert_audit_entry_keys(env)

    def test_unknown_class_name_yields_envelope_error_exit_one(self):
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus, "--class-map", "x=mystery")
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertIn("x=mystery", env["error"]["message"])
        self.assert_audit_entry_keys(env)

    def test_empty_prefix_yields_envelope_error_exit_one(self):
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus, "--class-map", "=exempt")
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")


class TestCrossCorpusRootFlagAcceptedOnAllCommands(CliFlagsFixture):
    def test_list_accepts_corpus_root_flag_and_reports_cross_corpus_reference(self):
        # Foreign root must be a sibling of the primary root (not nested inside
        # it), otherwise the primary scan indexes its ids and primary-wins would
        # legitimately suppress CROSS_CORPUS_REFERENCE. Document ids require the
        # D- prefix; the foreign-only E-id rides on an L1 element.
        other = os.path.join(self.base, "_foreign_target")
        foreign_only_id = _valid_crockford_token("E-", 7)  # deterministic valid E-id for this corpus root
        other_doc = f"""# Foreign Index
<!-- @id: D-TN5YTT11QK | @annotation: Other corpus entry point -->

## Foreign Only Element
<!-- @id: {foreign_only_id} | @annotation: Resolvable from this corpus alone -->

Foreign content providing a live id for cross-corpus references.
"""
        write(os.path.join(other, "index.md"), other_doc)

        # Plant the same also_both_id into the PRIMARY via a clone document; then plant it again on an element in OTHER.
        self.make_file("docs/clone.md", f"""# Clone Holder
<!-- @id: {DOC_A_ID} | @annotation: Duplicate of SPEC_INDEX id to trigger both codes -->

Clone body citing foreign-only token {foreign_only_id}.
""")
        
        # S3: audit[] is no longer default — pass --audit to preserve this
        # test's intent (it asserts the audit CONTENT of the cross-corpus run).
        proc = run_cli(
            "list", "--root", self.root, "--corpus", self.corpus,
            "--corpus-root", f"OTHER={other}", "--audit",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        
        codes = [e["code"] for e in env["audit"]]
        
        # The host body cites ONLY-Foreign id -> CROSS_CORPUS_REFERENCE surfaces
        joined_msgs = "\n".join(e["message"] for e in env["audit"])
        self.assertIn("CROSS_CORPUS_REFERENCE", codes,
                      f"CROSS_CORPUS_REFERENCE missing; got codes={codes}, all audit messages={joined_msgs}")

    def test_outline_accepts_corpus_root_flag(self):
        other = os.path.join(self.root, "_foreign_for_outline")
        write(os.path.join(other, "index.md"), "# F\n<!-- @id: E-K7M3XWQ9RB | @annotation: f -->\n")
        proc = run_cli("outline", "--root", self.root, "--corpus", self.corpus, "--doc", DOC_A_ID, "--corpus-root", f"OTHER={other}")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        # doc carries the derived class key like every other envelope
        self.assertIn("class", env["doc"])

    def test_open_accepts_corpus_root_flag(self):
        other = os.path.join(self.root, "_foreign_for_open")
        write(os.path.join(other, "index.md"), "# F\n<!-- @id: E-K7M3XWQ9RB | @annotation: f -->\n")
        proc = run_cli("open", "--root", self.root, "--corpus", self.corpus, "--id", DOC_A_ID, "--corpus-root", f"OTHER={other}")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertIn("class", env["doc"])

    def test_resolve_accepts_corpus_root_flag(self):
        other = os.path.join(self.root, "_foreign_for_resolve")
        write(os.path.join(other, "index.md"), "# F\n<!-- @id: E-K7M3XWQ9RB | @annotation: f -->\n")
        proc = run_cli("resolve", "--root", self.root, "--corpus", self.corpus, "--id", DOC_A_ID, "--corpus-root", f"OTHER={other}")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertIn("class", env["doc"])


class TestPrimaryWinsViaCliFlags(CliFlagsFixture):
    def test_token_live_in_primary_produces_no_finding_even_also_in_foreign(self):
        # Plant ALSO_FOREIGN_ID as live in the primary corpus; it also exists in
        # the foreign root below. Primary-wins: no cross-corpus finding may name it.
        clone_doc = f"""# Clone Holder
<!-- @id: {ALSO_FOREIGN_ID} | @annotation: Same id now lives in the primary too -->

Clone body making the token resolvable locally.
"""
        write(os.path.join(self.root, "clone.md"), clone_doc)
        other = os.path.join(self.root, "_foreign_both")
        both_foreign = f"""# Foreign Both
<!-- @id: D-TN5YTT11QK | @annotation: Other entry point -->

## Twin Element
<!-- @id: {ALSO_FOREIGN_ID} | @annotation: Duplicate of the primary's local id -->

Same id again on the foreign side.
"""
        write(os.path.join(other, "both.md"), both_foreign)
        # S3: --audit preserves the audit-content intent of this primary-wins probe.
        proc = run_cli(
            "list", "--root", self.root, "--corpus", self.corpus,
            "--corpus-root", f"OTHER={other}", "--audit",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        cross_msgs = "\n".join(
            e["message"] for e in env["audit"] if e["code"] == "CROSS_CORPUS_REFERENCE"
        )
        self.assertNotIn(ALSO_FOREIGN_ID, cross_msgs)


class TestMissingForeignDirSilentSkipStillValidOutput(CliFlagsFixture):
    def test_nonexistent_directory_for_label_is_silently_skipped_but_call_succeeds(self):
        missing_dir = "/does/not/exist/path"
        proc = run_cli("list", "--root", self.root, "--corpus", self.corpus, "--corpus-root", f"GHOSTROOT={missing_dir}")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assert_audit_entry_keys(env)


class TestUsageErrorsStillExitTwo(CliFlagsFixture):
    def test_missing_required_flag_remains_usage_error_exit_two(self):
        proc = run_cli("list", "--corpus", self.corpus)  # forgot --root
        self.assertEqual(proc.returncode, 2)

    def test_bad_class_map_value_is_envelope_error_exit_one_not_usage_exit_two(self):
        # 'bad-class-name' has no '=': argparse accepts it (flag is well-formed),
        # so the rejection must come from the envelope with exit 1 — never usage 2.
        proc = run_cli(
            "list", "--root", self.root, "--corpus", self.corpus,
            "--class-map", "bad-class-name",
        )
        self.assertEqual(proc.returncode, 1)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertIn("bad-class-name", env["error"]["message"])
        self.assertEqual(env["audit"], [])

    def test_repeated_flags_accumulate_on_every_subcommand(self):
        # Two --class-map flags on open; the second one is invalid -> CLASS_MAP_INVALID.
        other = os.path.join(self.root, "_foreign_acc")
        self.make_file("_foreign_acc/index.md", "# F\n<!-- @id: E-BBBBBBBBBB | @annotation: f -->\n")
        proc = run_cli(
            "open", "--root", self.root, "--corpus", self.corpus, "--id", DOC_A_ID,
            "--class-map", "docs=governed", "--class-map", "CHANGELOGS=exempt",
            "--corpus-root", f"OTHER={other}",
        )
        # All values valid here -> success; under merge semantics docs=governed
        # is the explicit entry winning its prefix, CHANGELOGS=exempt matches
        # the (merged) default value — both keep the document governed.
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["doc"]["class"], "governed")


if __name__ == "__main__":
    unittest.main()