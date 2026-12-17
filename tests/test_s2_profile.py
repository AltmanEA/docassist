"""End-to-end CLI tests for slice S2: the machine-readable profile file.

Contract (target-task.md S2 — profile-file, consensus sess-docassist-api §2.4 p.2):

AC1 — discovery and flag-free runs:

- a valid ``.docassist/profile.json`` discovered by an upward search from the
  current working directory supplies default ``--root``/``--corpus`` values, so
  EVERY subcommand runs with NO flags at all; the envelope echoes the profile
  root/label exactly as if the flags had been passed;
- ``cwd/.docassist/profile.json`` is found; a profile in a PARENT directory is
  found (walk up to filesystem root); the FIRST hit while walking up wins (a
  nested deeper profile beats a shallower one);
- every subcommand accepts it uniformly.

AC2 — precedence:

- explicit ``--root`` / ``--corpus`` REPLACE the profile value, independently
  per field;
- ``--profile PATH`` (accepted BEFORE and AFTER the subcommand) beats cwd
  discovery;
- class-map three layers merge: repository defaults < profile ``class_map`` <
  explicit ``--class-map`` flags; on a shared prefix the higher layer wins;
  profile-only entries merge WITH the defaults; zero ``--class-map`` flags with
  a profile yields profile+defaults; without any profile the pure S1 behavior
  is preserved (regression).

AC3 — refusals:

- malformed JSON / non-object top level / unknown key / wrong value type /
  ``--profile`` pointing at a missing-or-unreadable file -> ``PROFILE_INVALID``
  envelope, exit 1, ``error.recovery`` with EXACTLY ONE key ``next``, null
  corpus echoes, ``index.status`` "fresh", ``audit`` []; never argparse exit 2;
- a malformed ``class_map`` entry inside a profile rides downstream and yields
  ``CLASS_MAP_INVALID``, exit 1;
- no root from ANY source (no profile anywhere, no flag) stays the current
  usage error, exit 2.

Run via subprocess against the real CLI from an arbitrary isolated tree: each
test creates its OWN mkdtemp subtree so that upward search can only see files
planted below it (the test harness itself ensures no stray profile exists
anywhere above the tmpdir chain). PYTHONPATH points at the worktree so
``python3 -m docassist`` resolves against the package under test even though
the child cwd is the sandbox, not the repo root.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DOC_ID = "D-QN9J6Y7C9B"

GOOD_DOC = f"""# Spec Index
<!-- @id: {DOC_ID} | @annotation: Entry point -->

## Scope
<!-- @id: E-7K3QF9M2XA | @annotation: Scope and boundaries -->

Scope body text.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run_cli(*args: str, cwd: str = WORKTREE) -> subprocess.CompletedProcess:
    """The real CLI through subprocess with an explicit cwd (S2 discovery needs it)."""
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
    """Upward-search guard: no .docassist/profile.json anywhere above *directory*.

    A foreign profile planted above the sandbox (e.g. by another run or tool)
    would silently satisfy discovery tests that expect exact roots; failing
    loudly here keeps the failure diagnosable instead of mysterious.
    """
    cur = os.path.abspath(directory)
    while True:
        candidate = os.path.join(cur, ".docassist", "profile.json")
        test.assertFalse(
            os.path.isfile(candidate),
            f"a stray profile {candidate} shadows the sandbox; remove it "
            "before running the discovery tests",
        )
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent


class ProfileBase(unittest.TestCase):
    """Isolated sandbox tree: mkdtemp + populated corpus root + safe upward walk."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        assert_no_profile_above(self._tmp.name, self)
        # Corpus root carrying the good document; profiles live elsewhere.
        self.root = os.path.join(self._tmp.name, "corpus")
        write(os.path.join(self.root, "docs", "spec", "index.md"), GOOD_DOC)
        # A separate root used by the override tests.
        self.alt_root = os.path.join(self._tmp.name, "altcorpus")
        write(os.path.join(self.alt_root, "other.md"), GOOD_DOC)

    def tmp_subdir(self, name: str = "sub") -> str:
        path = os.path.join(self._tmp.name, name)
        os.makedirs(path, exist_ok=True)
        return path

    def make_file(self, base: str, rel_path: str, content: str) -> None:
        write(os.path.join(base, *rel_path.split("/")), content)

    def profile_dir(self, where: str, obj) -> str:
        """Write <where>/.docassist/profile.json from *obj* (dict or raw str)."""
        path = os.path.join(where, ".docassist", "profile.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = obj if isinstance(obj, str) else json.dumps(obj)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    # -- assertion helpers ---------------------------------------------------

    def assert_class_of(self, env, rel_path: str, expected: str) -> None:
        classes = {d["path"]: d["class"] for d in env["documents"]}
        self.assertEqual(classes.get(rel_path), expected, msg=f"full map: {classes}")

    def assert_profile_invalid_envelope(self, proc) -> None:
        """Exit 1 + PROFILE_INVALID with single-key 'next' recovery and empty payload."""
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "PROFILE_INVALID")
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())
        recovery = env["error"]["recovery"]
        self.assertIsInstance(recovery, dict)
        self.assertEqual(list(recovery.keys()), ["next"])
        self.assertIsInstance(recovery["next"], str)
        self.assertTrue(recovery["next"].strip())
        self.assertEqual(env["corpus"], {"label": None, "root": None})
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])

    def list_classes(self, cwd: str, *extra):
        """Run `list` in *cwd*; success envelope or CLASS_MAP_INVALID refusal."""
        proc = run_cli("list", *extra, cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# AC1: discovery + flag-free full runs
# ---------------------------------------------------------------------------


class TestAc1DiscoveryAndFlagFreeRuns(ProfileBase):
    def test_list_without_flags_uses_discovered_profile_and_echoes_it(self):
        self.profile_dir(self.root, {"root": self.root, "corpus": "project-spec"})
        cwd = os.path.join(self.root, "docs", "deep")
        os.makedirs(cwd, exist_ok=True)
        env = self.list_classes(cwd)  # profile discovered two levels up
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"], {"label": "project-spec", "root": self.root})

    def test_cwd_local_profile_is_found(self):
        cwd = os.path.join(self.tmp_subdir(), "here")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        env = self.list_classes(cwd)
        self.assertEqual(env["corpus"], {"label": "project-spec", "root": self.root})

    def test_outline_without_flags_echoes_profile_root_and_label(self):
        cwd = os.path.join(self._tmp.name, "workdir")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        proc = run_cli("outline", "--doc", DOC_ID, cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["corpus"], {"label": "project-spec", "root": self.root})

    def test_parent_directory_profile_is_found_by_upward_search(self):
        parent = os.path.join(self._tmp.name, "parentlvl")
        cwd = os.path.join(parent, "child", "grandchild")
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(parent, {"root": self.root, "corpus": "project-spec"})
        env = self.list_classes(cwd)
        self.assertEqual(env["corpus"], {"label": "project-spec", "root": self.root})

    def test_first_hit_while_walking_up_wins_over_deeper_profile(self):
        # Tree: sandbox/.docassist/profile.json (FAR) ...
        far = self.profile_dir(
            self._tmp.name, {"root": self.alt_root, "corpus": "far-corpus"}
        )
        # ... and deep/near/a/b/.docassist/profile.json (NEAR) sharing the SAME
        # last component; from cwd=root/a/b both files are on the upward path,
        # the nearer hit must win. The two profiles name different roots, so
        # the echoed root discriminates unambiguously.
        near_dir = os.path.join(self._tmp.name, "deep", "near", "a", "b")
        os.makedirs(near_dir, exist_ok=True)
        near = self.profile_dir(
            near_dir, {"root": self.root, "corpus": "near-corpus"}
        )
        cwd = os.path.join(near_dir, "x")  # nothing local at the cwd itself
        os.makedirs(cwd, exist_ok=True)
        env = self.list_classes(cwd)
        self.assertEqual(
            env["corpus"], {"label": "near-corpus", "root": self.root},
            msg=f"nearest profile must win (near={near}, far={far})",
        )

    def test_every_subcommand_runs_flag_free_with_profile_uniformly(self):
        cwd = os.path.join(self._tmp.name, "subcmdprobe")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        probes = (
            ("list", ()),
            ("terms", ()),
            ("open", ("--id", DOC_ID)),
            ("resolve", ("--id", DOC_ID)),
            ("mint", ("--kind", "doc")),
            ("reindex", ()),
        )
        for command, extra in probes:
            with self.subTest(command=command):
                proc = run_cli(command, *extra, cwd=cwd)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                env = json.loads(proc.stdout)
                self.assertTrue(env["ok"])
                self.assertEqual(
                    env["corpus"], {"label": "project-spec", "root": self.root}
                )

    def test_no_profile_anywhere_and_no_flags_stays_usage_error_exit_two(self):
        # Regression anchor for AC3's last clause: this sandbox guarantees no
        # .docassist/profile.json exists above cwd, so a bare call must remain
        # the argparse-style usage error (exit 2), never a silent default.
        cwd = os.path.join(self._tmp.name, "bare", "deeper")
        os.makedirs(cwd, exist_ok=True)
        for command in ("list", "outline"):
            with self.subTest(command=command):
                proc = run_cli(command, cwd=cwd)
                self.assertEqual(proc.returncode, 2, msg=proc.stdout)
                self.assertIn("required", proc.stderr.lower())


# ---------------------------------------------------------------------------
# AC2: explicit flags override; three-layer class-map merge
# ---------------------------------------------------------------------------


def _three_layer_root(tmp_dir: str) -> str:
    """A root with the fixture documents the merge battery inspects."""
    root = os.path.join(tmp_dir, "mergecorpus")
    write(os.path.join(root, "CHANGELOGS", "notes.md"), GOOD_DOC.replace(DOC_ID, "D-AAAAAAAAAA"))
    write(os.path.join(root, "sessions", "sess.md"), GOOD_DOC.replace(DOC_ID, "D-BBBBBBBBBB"))
    write(os.path.join(root, "docs", "spec", "index.md"), GOOD_DOC)
    # Distinct id so handbooks/guide.md does not alias docs/spec/index.md (the
    # duplicate-id integrity gate would refuse before any class is reported).
    write(os.path.join(root, "handbooks", "guide.md"), GOOD_DOC.replace(DOC_ID, "D-CCCCCCCCCC"))
    return root


class TestAc2OverridePrecedence(ProfileBase):
    def test_explicit_root_replaces_profile_root_only(self):
        cwd = os.path.join(self._tmp.name, "ovr-root")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        proc = run_cli("list", "--root", self.alt_root, cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(env["corpus"], {"label": "project-spec", "root": self.alt_root})

    def test_explicit_corpus_replaces_profile_corpus_only(self):
        cwd = os.path.join(self._tmp.name, "ovr-corpus")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        proc = run_cli("list", "--corpus", "override-label", cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(env["corpus"], {"label": "override-label", "root": self.root})

    def test_both_flags_replace_both_profile_fields(self):
        cwd = os.path.join(self._tmp.name, "ovr-both")
        self.profile_dir(cwd, {"root": self.root, "corpus": "project-spec"})
        proc = run_cli(
            "list", "--root", self.alt_root, "--corpus", "other-label", cwd=cwd
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(
            env["corpus"], {"label": "other-label", "root": self.alt_root}
        )

    def test_missing_other_required_flag_without_profile_still_exit_two(self):
        # Flags stopped being required=True, but a missing merged value must be
        # re-emitted as parser.error("--root is required ...") -> exit 2.
        proc = run_cli("list", "--corpus", "only-label")
        self.assertEqual(proc.returncode, 2)

    def test_missing_corpus_value_without_profile_is_also_exit_two(self):
        proc = run_cli("list", "--root", self.root)
        self.assertEqual(proc.returncode, 2)


class TestAc2ProfileFlagPrecedence(ProfileBase):
    def test_profile_flag_before_subcommand_beats_discovery(self):
        # Discovery trap: cwd holds a profile naming alt_root...
        cwd = os.path.join(self._tmp.name, "pre-flag")
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(cwd, {"root": self.alt_root, "corpus": "discovered"})
        # ...but the explicit file names the primary root.
        explicit = os.path.join(self._tmp.name, "explicit-pre.json")
        write(explicit, json.dumps({"root": self.root, "corpus": "explicit"}))
        proc = run_cli("--profile", explicit, "list", cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(
            env["corpus"], {"label": "explicit", "root": self.root}
        )

    def test_profile_flag_after_subcommand_beats_discovery(self):
        cwd = os.path.join(self._tmp.name, "post-flag")
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(cwd, {"root": self.alt_root, "corpus": "discovered"})
        explicit = os.path.join(self._tmp.name, "explicit-post.json")
        write(explicit, json.dumps({"root": self.root, "corpus": "explicit"}))
        proc = run_cli("list", "--profile", explicit, cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(env["corpus"], {"label": "explicit", "root": self.root})

    def test_explicit_profile_provides_flags_when_nothing_was_discovered(self):
        cwd = os.path.join(self._tmp.name, "lonely-explicit")
        os.makedirs(cwd, exist_ok=True)
        explicit = os.path.join(self._tmp.name, "only-source.json")
        write(explicit, json.dumps({"root": self.root, "corpus": "explicit"}))
        proc = run_cli("list", "--profile", explicit, cwd=cwd)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(env["corpus"], {"label": "explicit", "root": self.root})


class TestAc2ClassMapThreeLayerMerge(ProfileBase):
    def make_layered_corpus(self) -> tuple[str, str]:
        """Returns (sandbox-cwd, layered corpus root) ready for `list` probes."""
        cwd = os.path.join(self._tmp.name, "layers")
        os.makedirs(cwd, exist_ok=True)
        root = _three_layer_root(self._tmp.name)
        return cwd, root

    def test_zero_class_map_flags_with_profile_yields_profile_plus_defaults(self):
        # Layer (a): profile class_map merges WITH repository defaults —
        # CHANGELOGS=exempt (untouched prefix) survives the profile entries.
        cwd, root = self.make_layered_corpus()
        self.profile_dir(cwd, {
            "root": root,
            "corpus": "layers",
            "class_map": ["handbooks=glossary", "sessions=free-form"],
        })
        env = self.list_classes(cwd)
        self.assert_class_of(env, "handbooks/guide.md", "glossary")      # profile wins its prefix
        self.assert_class_of(env, "CHANGELOGS/notes.md", "exempt")       # default survives
        self.assert_class_of(env, "sessions/sess.md", "free-form")       # profile beats default
        self.assert_class_of(env, "docs/spec/index.md", "governed")      # untouched default

    def test_profile_entry_beats_default_on_shared_prefix(self):
        cwd, root = self.make_layered_corpus()
        self.profile_dir(cwd, {
            "root": root,
            "corpus": "layers",
            "class_map": ["CHANGELOGS=free-form"],
        })
        env = self.list_classes(cwd)
        # Same prefix as the default CHANGELOGS=exempt: the higher layer (profile) wins.
        self.assert_class_of(env, "CHANGELOGS/notes.md", "free-form")
        # Untouched sibling default still survives.
        self.assert_class_of(env, "sessions/sess.md", "decision-record")

    def test_explicit_flag_beats_both_profile_and_default(self):
        cwd, root = self.make_layered_corpus()
        self.profile_dir(cwd, {
            "root": root,
            "corpus": "layers",
            "class_map": ["CHANGELOGS=free-form"],
        })
        env = self.list_classes(cwd, "--class-map", "CHANGELOGS=governed")
        # Explicit layer tops the hierarchy on the shared prefix.
        self.assert_class_of(env, "CHANGELOGS/notes.md", "governed")
        # Lower layers still contribute their own prefixes.
        self.assert_class_of(env, "sessions/sess.md", "decision-record")

    def test_explicit_flag_merges_with_profile_entries_for_other_prefixes(self):
        cwd, root = self.make_layered_corpus()
        self.profile_dir(cwd, {
            "root": root,
            "corpus": "layers",
            "class_map": ["handbooks=glossary"],
        })
        env = self.list_classes(cwd, "--class-map", "docs=glossary")
        self.assert_class_of(env, "handbooks/guide.md", "glossary")     # profile layer
        self.assert_class_of(env, "docs/spec/index.md", "glossary")     # explicit layer
        self.assert_class_of(env, "CHANGELOGS/notes.md", "exempt")      # default layer

    def test_regression_zero_flags_no_profile_keeps_pure_s1_behavior(self):
        # No profile anywhere in this sandbox: the documented S1c behavior must
        # hold exactly — defaults apply, nothing profile-flavored appears.
        cwd = os.path.join(self._tmp.name, "pure-s1")
        os.makedirs(cwd, exist_ok=True)
        root = os.path.join(self._tmp.name, "s1root")
        self.make_file(root, "CHANGELOGS/notes.md", GOOD_DOC.replace(DOC_ID, "D-DDDDDDDDDD"))
        self.make_file(root, "sessions/sess.md", GOOD_DOC.replace(DOC_ID, "D-EEEEEEEEEE"))
        self.make_file(root, "docs/spec/index.md", GOOD_DOC)
        env = self.list_classes(cwd, "--root", root, "--corpus", "s1")
        self.assertEqual(env["corpus"], {"label": "s1", "root": root})
        self.assert_class_of(env, "CHANGELOGS/notes.md", "exempt")
        self.assert_class_of(env, "sessions/sess.md", "decision-record")
        self.assert_class_of(env, "docs/spec/index.md", "governed")


# ---------------------------------------------------------------------------
# AC3: PROFILE_INVALID / CLASS_MAP_INVALID / missing-root refusals
# ---------------------------------------------------------------------------


class TestAc3ProfileInvalidEnvelopes(ProfileBase):
    def probe(self, payload_text: str):
        cwd = os.path.join(self._tmp.name, "bad-" + str(abs(hash(payload_text)) % 10**8))
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(cwd, payload_text)
        return run_cli("list", cwd=cwd)

    def test_malformed_json_yields_profile_invalid_exit_one(self):
        proc = self.probe("{not valid json,,")
        self.assert_profile_invalid_envelope(proc)

    def test_non_object_top_level_yields_profile_invalid(self):
        for bad in ('["root", "corpus"]', '"just-a-string"', "42", "null"):
            with self.subTest(body=bad):
                proc = self.probe(bad)
                self.assert_profile_invalid_envelope(proc)

    def test_unknown_key_fails_closed(self):
        proc = self.probe(json.dumps({
            "root": self.root, "corpus": "x", "corpus_root": "/somewhere",
        }))
        self.assert_profile_invalid_envelope(proc)

    def test_wrong_value_type_yields_profile_invalid(self):
        cases = (
            {"root": 42, "corpus": "x"},                 # root must be string
            {"root": self.root, "corpus": None},         # corpus must be string
            {"root": self.root, "corpus": "x", "class_map": "docs=glossary"},  # not a list
            {"root": self.root, "corpus": "x", "class_map": [1, 2]},           # elements not strings
        )
        for case in cases:
            with self.subTest(case=case):
                proc = self.probe(json.dumps(case))
                self.assert_profile_invalid_envelope(proc)

    def test_profile_flag_to_missing_file_is_never_usage_error(self):
        cwd = os.path.join(self._tmp.name, "missing-profile")
        os.makedirs(cwd, exist_ok=True)
        missing = os.path.join(self._tmp.name, "does-not-exist.json")
        proc = run_cli("list", "--profile", missing, cwd=cwd)
        # The contract explicitly forbids argparse exit 2 here: the profile is
        # data, not usage.
        self.assertNotEqual(proc.returncode, 2)
        self.assert_profile_invalid_envelope(proc)

    def test_profile_flag_to_unreadable_file_yields_profile_invalid(self):
        cwd = os.path.join(self._tmp.name, "unreadable-profile")
        os.makedirs(cwd, exist_ok=True)
        target = os.path.join(self._tmp.name, "locked.json")
        write(target, json.dumps({"root": self.root, "corpus": "x"}))
        if os.name != "posix" or os.getuid() == 0:
            self.skipTest("mode-bit unreadability only applies to non-root POSIX")
        os.chmod(target, 0o000)
        self.addCleanup(os.chmod, target, 0o644)
        try:
            proc = run_cli("list", "--profile", target, cwd=cwd)
        finally:
            os.chmod(target, 0o644)
        self.assertNotEqual(proc.returncode, 2)
        self.assert_profile_invalid_envelope(proc)


class TestAc3MalformedClassMapInProfile(ProfileBase):
    def test_bad_entry_rides_downstream_as_class_map_invalid(self):
        cwd = os.path.join(self._tmp.name, "bad-classmap")
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(cwd, {
            "root": self.root,
            "corpus": "project-spec",
            "class_map": ["badentry"],
        })
        proc = run_cli("list", cwd=cwd)
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")
        self.assertIn("badentry", env["error"]["message"])
        self.assertEqual(list(env["error"]["recovery"].keys()), ["next"])

    def test_valid_entry_followed_by_bad_one_still_refuses(self):
        cwd = os.path.join(self._tmp.name, "mixed-classmap")
        os.makedirs(cwd, exist_ok=True)
        self.profile_dir(cwd, {
            "root": self.root,
            "corpus": "project-spec",
            "class_map": ["docs=glossary", "x=mystery-class"],
        })
        proc = run_cli("list", cwd=cwd)
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")


if __name__ == "__main__":
    unittest.main()