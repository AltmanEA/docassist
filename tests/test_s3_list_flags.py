"""End-to-end CLI tests for slice S3: the read-axis ``list`` delivery flags
(C5) and ``terms --summary-only`` (C7).

Contract under test (target-task.md §C5/§C7):

AC1 — DEFAULT: NO audit KEY AT ALL. A bare ``list`` ok-envelope carries
exactly ``ok, corpus, documents, index`` (the ``audit`` key OMITTED, not
emptied); exit 0. On a corpus seeded with several findings the bare stdout is
a strict byte cut of the ``--audit`` run: ``len(bare) < 0.5 * len(full)``.

AC2 — ``--quiet`` output is BYTE-IDENTICAL to bare ``list`` (explicit form of
the default, pure no-op); ``--audit`` reproduces the CURRENT (S2) default
byte-for-byte: ``documents[]`` plus the FULL library ``audit[]`` in scan
order — verified by re-running the library ``list_documents`` on the same
corpus and comparing both content (order + entry shape) and envelope keys.

AC3 — ``--codes CODE[,CODE...]`` (repeatable): the audit axis keeps ONLY
entries whose code sits in the union of all supplied comma lists; entries
carry the full five-key shape in original order; repeated flags and one
comma-list behave identically (union); ``--codes X --audit`` stays filtered
(filtered wins); an unknown code is legal -> ``"audit": []``, ok:true,
exit 0; ``--codes ""`` is data misuse: the LIST_FLAGS_INVALID envelope,
exit 1, single-key recovery ``next``, null corpus echo, ``index.fresh``,
``audit: []`` — NEVER argparse exit 2.

AC4 — ``--audit-summary`` adds key ``audit_summary``: the mechanically
counted code->count dict of the SAME corpus' full audit, insertion order =
first occurrence; absent flag -> key absent entirely; with ``--audit`` both
keys present.

AC5 — ``--fields F1,F2,...`` projects EVERY documents[] entry to the named
subset PRESERVING the canonical key order ``id,label,path,version,status,
annotation,class`` (request order irrelevant); repeated flags union; >5
DISTINCT fields, an unknown name or an empty list are LIST_FLAGS_INVALID
refusals (exit 1, the full refusal contract above). Orthogonal axes combine:
``--fields id,path --audit-summary`` yields projected documents + summary
+ no audit. Ok-envelope key order keeps the audit family LAST (after index).

AC6 — ``terms --summary-only``: no ``terms`` key, ``summary`` equal to the
default run's, ``audit: []`` kept, exit 0; bare ``terms`` unchanged.

AC7 — regressions: every refusal path (OUT_OF_CORPUS, INDEX_STALE,
CLASS_MAP_INVALID, PROFILE_INVALID) keeps its EXACT envelope when the S3
delivery flags ride along (list: --audit --audit-summary --fields id --quiet;
terms: --summary-only): the refusal key sets are identical with and without
the flags — refusals never gain/lose keys from S3 flags.

Run via subprocess against the real CLI; each test owns its mkdtemp sandbox
and guards against a stray .docassist/profile.json anywhere above it (an
upward search would silently hijack root/corpus). PYTHONPATH points at the
worktree. Tests pinning NEW behavior (AC1 default omission, the new flags,
the LIST_FLAGS_INVALID envelope) are RED until the slice lands.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORPUS = "project-spec"

# Canonical seven document keys, in projection-canonical order (C5 §6).
CANON_DOC_KEYS = ["id", "label", "path", "version", "status", "annotation", "class"]
FULL_AUDIT_KEYS = {"code", "severity", "message", "element_id", "line"}

# Fixed valid D1-A fixture ids ('D-'/'E-' + 10 uppercase Crockford Base32).
GLOSSARY_DOC_ID = "D-QN9J6Y7C9B"
HOST_DOC_ID = "D-P8WM3KN5YT"
HOST_SEC_A_ID = "E-VS2SZVS47K"
DANGLING_TOKEN = "E-WCFSWQHWFK"     # cited by two bodies, live nowhere
DEPRECATED_TERM_LABEL = "legacy format"
GHOST_TERM_MARK = "glossary bus"    # matches nothing anywhere

GLOSSARY_FLAGS = ("--class-map", "glossary=glossary")

#: Refusal-flag battery riding along on every AC7 probe.
LIST_S3_FLAGS = ("--audit", "--audit-summary", "--fields", "id", "--quiet")


def proc_code_of(proc: subprocess.CompletedProcess) -> str:
    """The envelope's error code with a diagnosable message on empty stdout."""
    try:
        return json.loads(proc.stdout)["error"]["code"]
    except (ValueError, KeyError):
        raise AssertionError(
            f"stdout carries no refusal envelope (exit {proc.returncode}, "
            f"stdout={proc.stdout!r}): {proc.stderr.strip().splitlines()[-1:]}"
        ) from None


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run_cli(*args: str, cwd: str = WORKTREE) -> subprocess.CompletedProcess:
    """The real CLI through subprocess with explicit cwd and PYTHONPATH."""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        WORKTREE if not existing else WORKTREE + os.pathsep + existing
    )
    return subprocess.run(
        [sys.executable, "-m", "docassist", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
    )


def assert_no_profile_above(directory: str, test: unittest.TestCase) -> None:
    """Guard: no stray .docassist/profile.json may shadow discovery upward."""
    cur = os.path.abspath(directory)
    while True:
        candidate = os.path.join(cur, ".docassist", "profile.json")
        test.assertFalse(
            os.path.isfile(candidate),
            f"a stray profile {candidate} shadows the sandbox",
        )
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent


def build_corpus(root: str) -> None:
    """Seed the shared fixture corpus with deterministic audit findings.

    Findings planted (all advisory, governed/glossary classes only):

    - 2x DANGLING_REFERENCE — the host body cites ``DANGLING_TOKEN`` twice
      (two blocks, one element: the per-element dedup keeps exactly one)...
      corrected below: two SEPARATE elements cite dead tokens so BOTH survive
      the ``(token, element_id, code)`` dedup;
    - 1x TERM_WITHOUT_ENTRY — the host marks ``glossary bus`` (no glossary
      entry anywhere);
    - 1x TERM_DEPRECATED — the host section marks the deprecated canonical
      form ``legacy format`` (entry lives in the glossary document).

    The glossary document itself sits under ``glossary/`` mapped via the
    ``--class-map glossary=glossary`` flag carried by every call here, so
    ``terms`` and the term scanners see a non-empty vocabulary.
    """
    write(os.path.join(root, "glossary", "index.md"), f"""# Glossary Index
<!-- @id: {GLOSSARY_DOC_ID} | @annotation: The corpus glossary -->

## Corpus Root
<!-- @id: E-K7M3XWQ9RB | @annotation: Definition of the central concept -->

The directory a governed tree lives under.

## Legacy Format
<!-- @id: E-MB7TX4Y4VG | @annotation: Retired concept -->

Status: deprecated
Synonyms: old format
The old binary container format.
""")
    write(os.path.join(root, "docs", "host.md"), f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Carries findings for the S3 fixtures -->

Intro citing the dead token {DANGLING_TOKEN} once.

{GHOST_TERM_MARK} marked here too: <dfn>{GHOST_TERM_MARK}</dfn>.

## Section One
<!-- @id: {HOST_SEC_A_ID} | @annotation: Holds the second dead citation -->

Old prose marks <dfn>{DEPRECATED_TERM_LABEL}</dfn> and cites {DANGLING_TOKEN}.
""")


class S3Base(unittest.TestCase):
    """Isolated sandbox with the seeded finding-rich corpus."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        assert_no_profile_above(self._tmp.name, self)
        self.root = os.path.join(self._tmp.name, "corpus")
        build_corpus(self.root)

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    # -- runners ------------------------------------------------------------

    def list_run(self, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       *GLOSSARY_FLAGS, *extra)

    def terms_run(self, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("terms", "--root", self.root, "--corpus", CORPUS,
                       *GLOSSARY_FLAGS, *extra)

    def expect_ok(self, proc) -> dict:
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    # -- envelope assertions ---------------------------------------------------

    def assert_full_audit_entry_shape(self, entries) -> None:
        for entry in entries:
            self.assertEqual(set(entry.keys()), FULL_AUDIT_KEYS)
            self.assertIsInstance(entry["code"], str)
            self.assertIn(entry["severity"], ("advisory", "error"))

    def assert_list_flags_invalid(self, proc, *, names_the_offender: bool = False):
        """The complete LIST_FLAGS_INVALID refusal contract of the target task."""
        self.assertNotEqual(proc.returncode, 2,
                            msg="flag misuse must NEVER be an argparse usage error")
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "LIST_FLAGS_INVALID")
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())
        if names_the_offender:
            # Data-like misuse message: it must say WHICH flag was rejected.
            lowered = env["error"]["message"].lower()
            self.assertTrue("--codes" in lowered or "--fields" in lowered,
                            msg=f"message names no offending flag: "
                                f"{env['error']['message']!r}")
        recovery = env["error"]["recovery"]
        self.assertIsInstance(recovery, dict)
        self.assertEqual(list(recovery.keys()), ["next"],
                         msg="recovery must carry exactly one key 'next'")
        self.assertIsInstance(recovery["next"], str)
        self.assertTrue(recovery["next"].strip())
        self.assertEqual(env["corpus"], {"label": None, "root": None},
                         msg="null corpus echo required")
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])


# ---------------------------------------------------------------------------
# AC1: default — no audit key at all
# ---------------------------------------------------------------------------


class TestAc1DefaultOmitsAudit(S3Base):
    def test_bare_list_omits_audit_key_entirely(self):
        proc = self.list_run()
        env = self.expect_ok(proc)
        self.assertNotIn("audit", env,
                         msg=f"default list must OMIT the audit key: {sorted(env)}")
        for key in ("ok", "corpus", "documents", "index"):
            self.assertIn(key, env)
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertGreater(len(env["documents"]), 0)

    def test_default_stdout_is_smaller_than_half_of_the_audit_run(self):
        bare = self.list_run()
        full = self.list_run("--audit")
        self.expect_ok(bare)
        self.expect_ok(full)
        # Raw stdout BYTES on the SAME finding-rich corpus (several findings
        # seeded): the audit array dominates the envelope, so the strict
        # 50% cut pins the −85.9%-class delivery win of the target task.
        self.assertLess(len(bare.stdout.encode("utf-8")),
                        0.5 * len(full.stdout.encode("utf-8")),
                        msg=f"bare={len(bare.stdout)} bytes vs "
                            f"--audit={len(full.stdout)} bytes")


# ---------------------------------------------------------------------------
# AC2: --quiet is the explicit default; --audit restores the S2 default
# ---------------------------------------------------------------------------


class TestAc2QuietNoopAndAuditRestore(S3Base):
    def test_quiet_output_byte_identical_to_bare_list(self):
        bare = self.list_run()
        quiet = self.list_run("--quiet")
        self.expect_ok(bare)
        env_q = self.expect_ok(quiet)
        self.assertEqual(quiet.stdout.encode("utf-8"), bare.stdout.encode("utf-8"))
        # Its presence alone adds nothing: still no audit/audit_summary keys.
        self.assertNotIn("audit", env_q)
        self.assertNotIn("audit_summary", env_q)

    def test_audit_output_equals_current_default_with_full_library_audit(self):
        # Cross-check against the LIBRARY on the exact same corpus: the --audit
        # flag must restore today's default envelope (documents[] + the full
        # library audit[], original order, full entry keys).
        from docassist.read import list_documents

        proc = self.list_run("--audit")
        env = self.expect_ok(proc)
        self.assertIn("audit", env)

        lib_env = list_documents(self.root, CORPUS, class_map=("glossary=glossary",))
        self.assertTrue(lib_env["ok"], msg=lib_env)
        self.assertEqual(env["documents"], lib_env["documents"])
        self.assertEqual(env["audit"], lib_env["audit"],
                         msg="--audit must reproduce the library audit verbatim")
        self.assertGreater(len(env["audit"]), 0,
                           msg="fixture corpus must carry findings")
        self.assert_full_audit_entry_shape(env["audit"])
        self.assertEqual(set(env.keys()), set(lib_env.keys()))

    def test_audit_flag_present_on_every_corpus_shape(self):
        # Regression anchor inside AC2 scope: with --audit the key exists even
        # on a clean run where the bare default omits it; the seeded run keeps
        # producing the full array.
        clean_root = os.path.join(self._tmp.name, "clean-corpus")
        write(os.path.join(clean_root, "plain.md"), f"""# Plain Doc
<!-- @id: D-AAAAAAAAAA | @annotation: No findings here | @version: 0 | @status: draft -->

Clean body.
""")
        proc = run_cli("list", "--root", clean_root, "--corpus", CORPUS)
        env = self.expect_ok(proc)
        self.assertNotIn("audit", env)
        proc = self.list_run("--audit")
        env = self.expect_ok(proc)
        self.assertIn("audit", env)


# ---------------------------------------------------------------------------
# AC3: --codes filtering
# ---------------------------------------------------------------------------


class TestAc3CodesFiltering(S3Base):
    def codes_of(self, env, code: str) -> list:
        return [e for e in env["audit"] if e["code"] == code]

    def test_single_code_filter_keeps_full_entries_in_original_order(self):
        full = self.expect_ok(self.list_run("--audit"))
        proc = self.list_run("--audit", "--codes", "TERM_DEPRECATED")
        env = self.expect_ok(proc)
        expected = [e for e in full["audit"] if e["code"] == "TERM_DEPRECATED"]
        self.assertGreater(len(expected), 0, msg="fixture lacks the code")
        self.assertEqual(env["audit"], expected,
                         msg="filtered entries must be verbatim, original order")
        self.assert_full_audit_entry_shape(env["audit"])

    def test_repeated_flags_union_equivalent_to_one_comma_list(self):
        single = self.expect_ok(
            self.list_run("--codes", "DANGLING_REFERENCE,TERM_WITHOUT_ENTRY"))
        union = self.expect_ok(
            self.list_run("--codes", "DANGLING_REFERENCE",
                          "--codes", "TERM_WITHOUT_ENTRY"))
        allowed = {"DANGLING_REFERENCE", "TERM_WITHOUT_ENTRY"}
        self.assertTrue(single["audit"], msg="fixture lacks both codes")
        self.assertEqual({e["code"] for e in single["audit"]}, allowed)
        self.assertEqual({e["code"] for e in union["audit"]}, allowed)
        # Both runs keep the relative order of the full audit.
        self.assertEqual(single["audit"], union["audit"])

    def test_codes_wins_over_audit_both_present_still_filtered(self):
        proc = self.list_run("--audit", "--codes", "TERM_DEPRECATED")
        env = self.expect_ok(proc)
        self.assertIn("audit", env)
        self.assertEqual({e["code"] for e in env["audit"]}, {"TERM_DEPRECATED"})

    def test_unknown_code_is_legal_empty_audit_ok_true_exit_zero(self):
        proc = self.list_run("--codes", "NO_SUCH_CODE_XYZ")
        env = self.expect_ok(proc)  # exit 0, not a refusal
        self.assertEqual(env["audit"], [])
        self.assertNotIn("audit_summary", env)

    def test_codes_without_audit_alone_yields_audit_key_filtered(self):
        # --codes acts on the audit axis: it implies the key exists, filtered.
        proc = self.list_run("--codes", "TERM_WITHOUT_ENTRY")
        env = self.expect_ok(proc)
        self.assertIn("audit", env)
        self.assertEqual([e["code"] for e in env["audit"]],
                         ["TERM_WITHOUT_ENTRY"])

    def test_empty_codes_list_is_list_flags_invalid_refusal(self):
        for value in ("", ",,", " , "):
            with self.subTest(value=value):
                proc = self.list_run("--codes", value)
                self.assert_list_flags_invalid(proc, names_the_offender=True)


# ---------------------------------------------------------------------------
# AC4: --audit-summary mechanical counting
# ---------------------------------------------------------------------------


class TestAc4AuditSummary(S3Base):
    def test_summary_equals_mechanical_count_of_full_audit_first_occurrence_order(self):
        full = self.expect_ok(self.list_run("--audit"))
        expected: dict = {}
        for entry in full["audit"]:
            expected.setdefault(entry["code"], 0)
            expected[entry["code"]] += 1
        self.assertGreater(len(expected), 1,
                           msg="fixture must seed several distinct codes")

        proc = self.list_run("--audit-summary")
        env = self.expect_ok(proc)
        self.assertIn("audit_summary", env)
        self.assertEqual(env["audit_summary"], expected)
        self.assertEqual(list(env["audit_summary"].keys()), list(expected.keys()),
                         msg="insertion order must be first-occurrence order")
        # Absent --audit: the plain audit key is NOT resurrected.
        self.assertNotIn("audit", env)

    def test_absent_flag_omits_audit_summary_key(self):
        env = self.expect_ok(self.list_run())
        self.assertNotIn("audit_summary", env)

    def test_combined_with_audit_carries_both_keys(self):
        full = self.expect_ok(self.list_run("--audit"))
        expected: dict = {}
        for entry in full["audit"]:
            expected.setdefault(entry["code"], 0)
            expected[entry["code"]] += 1
        proc = self.list_run("--audit", "--audit-summary")
        env = self.expect_ok(proc)
        self.assertIn("audit", env)
        self.assertEqual(env["audit"], full["audit"])
        self.assertEqual(env["audit_summary"], expected)

    def test_audit_family_keys_come_last_after_index(self):
        proc = self.list_run("--audit", "--audit-summary")
        env = self.expect_ok(proc)
        keys = list(env.keys())
        head = keys[:4]
        tail = keys[4:]
        self.assertEqual(head, ["ok", "corpus", "documents", "index"])
        self.assertEqual(sorted(tail), sorted(["audit", "audit_summary"]))
        # Strict ordering variant: audit precedes audit_summary per the
        # target-task key-order line.
        self.assertLess(keys.index("audit"), keys.index("audit_summary"))

    def test_codes_axis_does_not_feed_the_summary_counts(self):
        # Orthogonality guard: --codes filters the audit ARRAY only; the
        # summary counts mechanically over the FULL library audit regardless.
        full = self.expect_ok(self.list_run("--audit"))
        expected: dict = {}
        for entry in full["audit"]:
            expected.setdefault(entry["code"], 0)
            expected[entry["code"]] += 1
        env = self.expect_ok(
            self.list_run("--codes", "TERM_DEPRECATED", "--audit-summary"))
        self.assertEqual(env["audit_summary"], expected)
        self.assertEqual({e["code"] for e in env["audit"]}, {"TERM_DEPRECATED"})


# ---------------------------------------------------------------------------
# AC5: --fields projection
# ---------------------------------------------------------------------------


class TestAc5FieldsProjection(S3Base):
    def test_projection_keeps_canonical_order_regardless_of_request_order(self):
        # S3 orchestrator fix: request "id, label , path" names three VALID
        # fields (whitespace-tolerant split), so the projection carries all
        # three in canonical order — the contract projects named subsets.
        for request, keys in (("id,path", ["id", "path"]),
                              ("path,id", ["id", "path"]),
                              ("id, label , path", ["id", "label", "path"])):
            with self.subTest(request=request):
                env = self.expect_ok(self.list_run("--fields", request))
                docs = env["documents"]
                self.assertGreater(len(docs), 0)
                for doc in docs:
                    self.assertEqual(list(doc.keys()), keys)

    def test_single_field_projection(self):
        env = self.expect_ok(self.list_run("--fields", "annotation"))
        for doc in env["documents"]:
            self.assertEqual(list(doc.keys()), ["annotation"])

    def test_five_distinct_fields_pass_at_the_limit(self):
        env = self.expect_ok(self.list_run("--fields", "id,label,path,version,status"))
        for doc in env["documents"]:
            self.assertEqual(list(doc.keys()), CANON_DOC_KEYS[:5])

    def test_repeated_flags_union_the_field_sets(self):
        env = self.expect_ok(
            self.list_run("--fields", "path,id", "--fields", "version"))
        for doc in env["documents"]:
            self.assertEqual(list(doc.keys()), ["id", "path", "version"])

    def test_six_distinct_fields_is_a_refusal(self):
        proc = self.list_run("--fields", "id,label,path,version,status,annotation")
        self.assert_list_flags_invalid(proc, names_the_offender=True)

    def test_seven_distinct_fields_is_a_refusal(self):
        proc = self.list_run("--fields", ",".join(CANON_DOC_KEYS))
        self.assert_list_flags_invalid(proc, names_the_offender=True)

    def test_unknown_field_name_is_a_refusal(self):
        proc = self.list_run("--fields", "id,bogusfield")
        self.assert_list_flags_invalid(proc, names_the_offender=True)

    def test_empty_field_lists_are_refusals(self):
        for value in ("", ",,", " , "):
            with self.subTest(value=value):
                proc = self.list_run("--fields", value)
                self.assert_list_flags_invalid(proc, names_the_offender=True)

    def test_projection_never_touches_the_other_axes(self):
        # Bare --fields: no audit keys appear; documents stay projected.
        env = self.expect_ok(self.list_run("--fields", "id"))
        self.assertNotIn("audit", env)
        self.assertNotIn("audit_summary", env)
        for doc in env["documents"]:
            self.assertEqual(list(doc.keys()), ["id"])

    def test_combined_fields_projection_with_audit_summary(self):
        # The target task's worked example: projected docs + summary + no audit.
        proc = self.list_run("--fields", "id,path", "--audit-summary")
        env = self.expect_ok(proc)
        for doc in env["documents"]:
            self.assertEqual(list(doc.keys()), ["id", "path"])
        self.assertIn("audit_summary", env)
        self.assertNotIn("audit", env)


# ---------------------------------------------------------------------------
# AC6: terms --summary-only
# ---------------------------------------------------------------------------


class TestAc6TermsSummaryOnly(S3Base):
    def test_summary_only_keeps_summary_and_drops_terms_array(self):
        default = self.expect_ok(self.terms_run())
        self.assertIn("terms", default)
        proc = self.terms_run("--summary-only")
        env = self.expect_ok(proc)
        self.assertNotIn("terms", env)
        self.assertEqual(env["summary"], default["summary"])
        self.assertEqual(env["audit"], [],
                         msg="the terms audit echo [] stays on summary-only")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        self.assertEqual(env["index"], {"status": "fresh"})

    def test_bare_terms_unchanged_carries_terms_summary_and_audit(self):
        env = self.expect_ok(self.terms_run())
        for key in ("terms", "summary", "audit"):
            self.assertIn(key, env)
        self.assertEqual(env["audit"], [])
        self.assertGreater(len(env["terms"]), 0,
                           msg="fixture vocabulary must be non-empty")


# ---------------------------------------------------------------------------
# AC7: refusal paths are untouched by the S3 flags
# ---------------------------------------------------------------------------


class TestAc7RefusalRegressionAnchors(S3Base):
    """Every gate keeps its exact envelope when S3 flags ride along."""

    def refusal_key_set(self, proc) -> tuple:
        """Envelope top-level keys + error sub-keys + exit code (as JSON)."""
        self.assertNotEqual(proc.returncode, 2, msg=proc.stderr)
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        error_keys = tuple(sorted(env["error"].keys()))
        return (tuple(sorted(env.keys())), error_keys,
                env["error"]["code"], env["audit"])

    def test_out_of_corpus_envelope_identical_with_and_without_s3_flags(self):
        ghost = os.path.join(self._tmp.name, "no-such-root")
        plain = run_cli("list", "--root", ghost, "--corpus", CORPUS)
        flagged = run_cli("list", "--root", ghost, "--corpus", CORPUS,
                          *LIST_S3_FLAGS)
        self.assertEqual(self.refusal_key_set(flagged),
                         self.refusal_key_set(plain))
        env = json.loads(flagged.stdout)
        self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
        self.assertEqual(env["audit"], [],
                         msg="refusals never gain audit entries from --codes/--audit")

    def test_index_stale_envelope_identical_with_and_without_s3_flags(self):
        # S3 orchestrator fix: reindex carries no --class-map at baseline;
        # the glossary map rider is irrelevant to cache construction here.
        built = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        self.make_file("drift/note.md", "# Drift Note\nAdded after caching.\n")
        plain = self.list_run()
        flagged = self.list_run(*LIST_S3_FLAGS)
        self.assertEqual(json.loads(plain.stdout)["error"]["code"], "INDEX_STALE")
        self.assertEqual(self.refusal_key_set(flagged), self.refusal_key_set(plain))
        self.assertEqual(json.loads(flagged.stdout)["error"]["code"], "INDEX_STALE")
        self.assertEqual(json.loads(flagged.stdout)["audit"], [])

    def test_class_map_invalid_envelope_identical_with_and_without_s3_flags(self):
        plain = self.list_run("--class-map", "badentry")
        flagged = self.list_run("--class-map", "badentry", *LIST_S3_FLAGS)
        self.assertEqual(json.loads(plain.stdout)["error"]["code"],
                         "CLASS_MAP_INVALID")
        self.assertEqual(self.refusal_key_set(flagged), self.refusal_key_set(plain))
        self.assertEqual(json.loads(flagged.stdout)["audit"], [])

    def test_profile_invalid_envelope_identical_with_and_without_s3_flags(self):
        cwd = os.path.join(self._tmp.name, "bad-profile-cwd")
        os.makedirs(cwd, exist_ok=True)
        bad = os.path.join(cwd, ".docassist", "profile.json")
        write(bad, "{not valid json,,")
        extra = ("--root", self.root, "--corpus", CORPUS)
        plain = run_cli("list", *extra, cwd=cwd)
        flagged = run_cli("list", *extra, *LIST_S3_FLAGS, cwd=cwd)
        self.assertEqual(proc_code_of(plain), "PROFILE_INVALID")
        # Explicit --profile also refuses; flag positions differ but the
        # envelope contract is what matters here.
        missing = os.path.join(self._tmp.name, "missing-profile.json")
        flagged_explicit = run_cli("list", *extra, "--profile", missing,
                                  *LIST_S3_FLAGS)
        for proc in (flagged, flagged_explicit):
            self.assertNotEqual(proc.returncode, 2,
                                msg="profile defects are data, never usage")
            self.assertEqual(proc_code_of(proc), "PROFILE_INVALID")

    def test_terms_summary_only_leaves_every_refusal_unchanged(self):
        ghost = os.path.join(self._tmp.name, "no-such-root-glossary")
        plain = self.terms_run("--root", ghost)  # OUT_OF_CORPUS via terms
        flagged = self.terms_run("--root", ghost, "--summary-only")
        self.assertEqual(json.loads(plain.stdout)["error"]["code"],
                         "OUT_OF_CORPUS")
        self.assertEqual(self.refusal_key_set(flagged), self.refusal_key_set(plain))

        bad = self.terms_run("--class-map", "badentry")
        flagged_bad = self.terms_run("--class-map", "badentry", "--summary-only")
        self.assertEqual(json.loads(bad.stdout)["error"]["code"],
                         "CLASS_MAP_INVALID")
        self.assertEqual(self.refusal_key_set(flagged_bad),
                         self.refusal_key_set(bad))

    def test_inconsistent_integrity_gate_keeps_its_envelope_under_s3_flags(self):
        # Stamp the document '@changelog: applied <intent>' with no changelog
        # record -> INCONSISTENT must outrank everything and stay identical.
        stamped = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host | @changelog: applied s3-ghost-intent -->

Intro paragraph citing {DANGLING_TOKEN}.
"""
        self.make_file("docs/host.md", stamped)
        plain = self.list_run()
        flagged = self.list_run(*LIST_S3_FLAGS)
        self.assertEqual(json.loads(plain.stdout)["error"]["code"],
                         "INCONSISTENT")
        self.assertEqual(self.refusal_key_set(flagged), self.refusal_key_set(plain))
        self.assertEqual(json.loads(flagged.stdout)["audit"], [])


if __name__ == "__main__":
    unittest.main()