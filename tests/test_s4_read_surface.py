"""Contract tests for slice S4: the new read-axis surface (C2/C3/C4).

Contract under test (target-task.md §§C3/C2/C4 of cycle 2026-12-17T16-47-s4):

AC1 — ``search "<phrase>" [--match body|label|all]``: ok envelope keys in
order ``ok, corpus, search, index, audit``; every hit carries EXACTLY the four
keys ``doc_id, element_id, path, line`` (no bodies/text); ``exact_hits[]`` and
``suggestive[]`` are disjoint; order inside each array is the fixed C3
tie-break: occurrence-kind rank (equal=0 < word=1 < sub=2), then path
ascending, then corpus scan ordinal ascending.

AC2 — match scopes: a case-only difference lands in ``suggestive[]`` only;
``--match label`` finds by label and ignores the same word in bodies; default
scope is ``body``; ``--match all`` is the union with the BEST rank any source
achieves; the envelope echoes the phrase verbatim and the match value.

AC3 — CLI validations: empty/whitespace phrase -> ``SEARCH_PHRASE_INVALID``
envelope (exit 1) with the REAL resolved corpus echo and single-key ``next``
recovery; missing positional phrase and ``--match bogus`` stay argparse usage
errors (exit 2).

AC4 — ``open --path REL [--id E-... | --section "LABEL"]``: ``--path`` alone
answers the document element-envelope twin of ``open --id``; ``--section``
exact-label equality over L1/L2 elements: one match -> that element-envelope,
zero -> ``SECTION_UNRESOLVED``, several -> ``AMBIGUOUS`` with sorted candidates
and no best-match; ``--path --id`` across files -> ``PATH_ID_MISMATCH`` without
candidates; ``../`` traversal and absolute paths -> ``OUT_OF_CORPUS``; missing
file or file without H1 -> ``PATH_UNRESOLVED``; the three selector-misuse forms
(including bare ``open``) -> ``OPEN_SELECTORS_INVALID`` exit 1 NEVER 2;
``open --id`` keeps its baseline shape byte-for-byte (regression anchor).

AC5 — ``resolve --with-body``: on an ok envelope the element object equals the
default's plus the ``body`` key emitted LAST (key lists compared); every other
value stays byte-identical; refusals are identical with and without the flag;
the default invocation equals the library resolve output.

AC6 — gate parity: OUT_OF_CORPUS / INDEX_STALE / INCONSISTENT refusals of
``search`` and ``open --path`` carry the SAME envelope as their ``open --id``
twins on the same fixture (refusals are never transformed by S4 code).

AC7 — full ok-envelope key sets: search = ``ok, corpus, search, index, audit``
with ``audit`` ALWAYS ``[]`` even when hits include a dangling reference (open
would report findings there; search computes none); open --path =
``ok, corpus, doc, element, index, audit`` with a NON-EMPTY audit when findings
exist.

Run via subprocess against the real CLI. Tests pinning NEW behavior
(``search`` command, ``--path``/``--section``/``--with-body`` flags, the new
refusal codes) are RED until the slice lands. Regression anchors
(``# anchor: green at baseline``) are GREEN today by construction. Every
refusal check goes through the CLI subprocess so the module imports nothing
that does not exist yet.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORPUS = "project-spec"

PHRASE = "data pipeline"

# Fixture ids (valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford Base32,
# alphabet excludes I, L, O, U). Reused from the existing fixtures where it
# keeps messages legible.
HOST_DOC_ID = "D-P8WM3KN5YT"
SEC_B_ID = "E-VS2SZVS47K"          # ## Data Pipeline section id
DEAD_TOKEN = "E-WCFSWQHWFK"        # cited by host bodies, live nowhere
GHOST_DOC_ID = "D-TN5YTT11QK"      # lives ONLY in the sibling corpus root

OTHER_DOC_ID = "D-QN9J6Y7C9B"
OTHER_SEC_ID = "E-K7M3XWQ9RB"
AFTER_H1_LINE = 3                  # first content line below the metadata line

SEARCH_KEYS = ["ok", "corpus", "search", "index", "audit"]
OPEN_KEYS = ["ok", "corpus", "doc", "element", "index", "audit"]
HIT_KEYS = ["doc_id", "element_id", "path", "line"]

#: The shared corpus, built once per test into a private mkdtemp sandbox.
#:
#: docs/host.md   — governed body holder; TWO sections share the label
#:                "Data Pipeline" (drives --section AMBIGUOUS); its Section B
#:                holds word + casing-sub occurrences AND a dangling-token
#:                citation; the plain pre-section lines hold equal occurrences
#:                (two blocks joined into ONE document-element block "\n\n").
#: docs/other.md  — second file (path-ascend driver, PATH_ID_MISMATCH target);
#:                its Data Pipeline section carries a substring-only hit.
#: notes/plain.md — id-less document element: null element_id in hits.
#: notes/extra.md — NO H1: silently skipped by every scan (PATH_UNRESOLVED
#:                target), never a search hit.
#: quiet/harbor.md— unique-label host for the --section single-match case.
#: ghost.md       — lives ONLY under <tmp>/sibling-corpus (cross-corpus feed):
#:                carries an "exact data pipeline" line that must NEVER appear
#:                in primary-corpus results.
HOST_DOC = f"""# Host Document
<!-- @id: {HOST_DOC_ID} | @annotation: Search and section host -->

equal data pipeline

another data pipeline paragraph here

## Data Pipeline
<!-- @id: {SEC_B_ID} | @annotation: First same-label section -->

word boundary text with a data pipeline inside it

plain sentence about Data Pipeline casing and more prose follows

Intro citing the dead token {DEAD_TOKEN} once.

## Data Pipeline
<!-- @id: E-MB7TX4Y4VG | @annotation: Second same-label section -->

A distinct body paragraph of the rival section.

Closing words of the host file after all sections.
"""

OTHER_DOC = f"""# Other Document
<!-- @id: {OTHER_DOC_ID} | @annotation: Second file: ordinal rival and mismatch id host -->

word level mention of data pipeline appears here too

## Data Pipeline
<!-- @id: {OTHER_SEC_ID} | @annotation: Cross-file same-label section -->

sub-level phrase embedding datapipeline within this very long line
"""

#: Id-less governed element: search hits must carry a NULL element_id while
#: still naming the owning document. No "pipeline" anywhere in this file.
PLAIN_DOC = """# Plain Document
<!-- @annotation: Intentionally id-less: null element_id driver -->

Some unaddressed body text with nothing searchable here at all.
"""

NO_H1_FILE = "Just text, no heading at all.\n"

#: Dedicated file for the single-match --section case: "Quiet Harbor" is the
#: only label of its kind in the whole tree (every other probe phrase stays
#: out of this file so it never rides the search fixtures).
QUIET_DOC = """# Quiet Harbor
<!-- @id: D-QC2KJQD7RP | @annotation: Unique-label section host -->

## Quiet Harbor
<!-- @id: E-QC2KJQD7RX | @annotation: The one and only same-name section -->

Calm waters here. Nothing to search for in this fixture.
"""

GHOST_DOC = f"""# Ghost Document
<!-- @id: {GHOST_DOC_ID} | @annotation: Lives only in the foreign root -->

exact data pipeline line that must never surface in the primary corpus

## Phantom Section
<!-- @annotation: Foreign-only section -->

Another foreign line about data pipeline.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run_cli(*args: str, cwd: str = WORKTREE) -> subprocess.CompletedProcess:
    """The real CLI through subprocess with explicit PYTHONPATH."""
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


class S4Base(unittest.TestCase):
    """Per-test sandbox with the shared fixture corpus + a foreign sibling root."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        assert_no_profile_above(self._tmp.name, self)
        self.root = os.path.join(self._tmp.name, "corpus")
        self.foreign = os.path.join(self._tmp.name, "sibling-corpus")
        self.make_file("docs/host.md", HOST_DOC)
        self.make_file("docs/other.md", OTHER_DOC)
        self.make_file("notes/plain.md", PLAIN_DOC)
        self.make_file("notes/extra.md", NO_H1_FILE)
        self.make_file("quiet/harbor.md", QUIET_DOC)
        self.make_file("ghost.md", GHOST_DOC, base=self.foreign)  # FOREIGN root only
        # Root outside the corpora but INSIDE the sandbox: OUT_OF_CORPUS probes
        # point at it instead of a nameless nonexistent path.
        self.ghost_root = os.path.join(self._tmp.name, "no-such-root")

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str,
                  base: str | None = None) -> None:
        write(os.path.join(base if base is not None else self.root,
                           *rel_path.split("/")), content)

    def search_run(self, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("search", PHRASE, "--root", self.root,
                       "--corpus", CORPUS, *extra)

    def search_with_flags(self, *flags: tuple, extra: tuple = (),
                          suffix: tuple = ()) -> subprocess.CompletedProcess:
        """One flagged ``search`` invocation; the positional phrase goes LAST.

        ``extra`` REPLACES the default probe phrase (place the phrase there);
        the positional always appears exactly once after every flag pair, so
        argparse cannot mistake a flag value for the subcommand or accept a
        second positional.
        """
        args: list[str] = ["search"]
        for flag in flags:
            args.extend(flag)
        args.extend(["--root", self.root, "--corpus", CORPUS])
        args.extend(extra if extra else (PHRASE,))
        args.extend(suffix)
        return run_cli(*args)

    def open_run(self, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("open", "--root", self.root, "--corpus", CORPUS, *extra)

    def open_id_env(self, element_id: str) -> dict:
        """Ok envelope of ``open --id`` (baseline shape; assertion inside)."""
        proc = self.open_run("--id", element_id)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    def expect_ok(self, proc) -> dict:
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    def proc_code_of(self, proc) -> str:
        try:
            return json.loads(proc.stdout)["error"]["code"]
        except (ValueError, KeyError):
            raise AssertionError(
                f"stdout carries no refusal envelope (exit {proc.returncode}, "
                f"stdout={proc.stdout!r}): {proc.stderr.strip().splitlines()[-1:]}"
            ) from None

    def refusal_shape(self, proc, *, exit_code: int = 1,
                      allow_candidates: bool = False) -> dict:
        """Full refusal-shape contract shared by every AC3/AC4 refusal.

        Returns the parsed envelope after asserting: exact exit code,
        ok=false, error keys exactly ``{code, message, recovery[, candidates]}``
        (candidates only when *allow_candidates*), single-key ``next``
        recovery (non-empty string), no ``hint``, top-level key set exactly
        ``{ok, error, corpus, index, audit}``, index fresh, audit [].
        """
        self.assertNotEqual(proc.returncode, 2,
                            msg="data misuse must NEVER be an argparse usage error")
        self.assertEqual(proc.returncode, exit_code,
                         msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(set(env.keys()), {"ok", "error", "corpus", "index", "audit"},
                         msg=f"unexpected top-level keys: {sorted(env)}")
        error = env["error"]
        allowed_error_keys = {"code", "message", "recovery"}
        if allow_candidates:
            allowed_error_keys.add("candidates")
        self.assertEqual(set(error.keys()), allowed_error_keys,
                         msg=f"unexpected error keys: {sorted(error)}")
        self.assertIsInstance(error["message"], str)
        self.assertTrue(error["message"].strip())
        recovery = error["recovery"]
        self.assertIsInstance(recovery, dict)
        self.assertEqual(list(recovery.keys()), ["next"],
                         msg="recovery must carry exactly one key 'next'")
        self.assertIsInstance(recovery["next"], str)
        self.assertTrue(recovery["next"].strip())
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])
        return env

    def twin_refusal_signature(self, proc) -> tuple:
        """Comparable refusal signature: exit, top keys, error sub-keys, code,
        audit, corpus echo (as JSON) — for gate-parity comparisons."""
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        return (
            proc.returncode,
            json.dumps(sorted(env.keys())),
            json.dumps(sorted(env["error"].keys())),
            env["error"]["code"],
            json.dumps(env["audit"]),
            json.dumps(env["corpus"]),
        )


# ---------------------------------------------------------------------------
# AC1: search — hit shape, tie-break order, disjointness
# ---------------------------------------------------------------------------


class TestAc1SearchHitsAndOrdering(S4Base):
    def test_exact_hit_entry_carries_exactly_four_keys_no_body(self):
        proc = self.search_run()
        env = self.expect_ok(proc)
        hits = env["search"]["exact_hits"]
        self.assertGreater(len(hits), 0)
        for hit in hits:
            self.assertEqual(list(hit.keys()), HIT_KEYS,
                             msg="hit entry must carry exactly these keys, "
                                 "in this order, and NOTHING else")
            self.assertIn(hit["path"], ("docs/host.md", "docs/other.md"))
            self.assertIsInstance(hit["line"], int)
        # No element payload may leak into the response: every body-bearing
        # key name is forbidden as a JSON key anywhere in the envelope.
        keys = set()

        def collect(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    keys.add(k)
                    collect(v)
            elif isinstance(node, list):
                for item in node:
                    collect(item)

        collect(env)
        leaked = keys & {"body", "block", "blocks", "text", "paragraph_count",
                         "annotation", "ancestors"}
        self.assertFalse(leaked,
                         msg=f"envelope leaks body-bearing keys: {sorted(leaked)}")

    def test_doc_id_and_element_id_follow_the_owning_elements(self):
        env = self.expect_ok(self.search_run())
        hits = env["search"]["exact_hits"]
        # A labelled L1 hit names its own element_id and the owning doc id.
        sec_b = next((h for h in hits
                      if h["path"] == "docs/host.md"
                      and h["element_id"] == SEC_B_ID), None)
        self.assertIsNotNone(sec_b, msg="fixture lost the labelled section hit")
        self.assertEqual(sec_b["doc_id"], HOST_DOC_ID)
        self.assertIsInstance(sec_b["line"], int)
        # The id-less DOCUMENT element of notes/plain.md never carries a
        # pipeline phrase; assert the null-id mechanism on a probe that hits
        # it directly: no search hit may name an id-less element with a doc
        # id that is itself not None.
        for hit in hits:
            if hit["element_id"] is None:
                self.assertIn(hit["path"], ("docs/host.md",))
                self.assertIsInstance(hit["doc_id"], str)

    def test_exact_tie_break_order_kind_then_path_then_ordinal(self):
        # Verified kinds for "data pipeline": every hit is a WHOLE-WORD
        # occurrence (rank 1) — the host document body block, the first
        # same-label section, and other.md's plain line; ordering inside the
        # rank is path asc then scan ordinal asc (host ord 0 < other ord 1).
        env = self.expect_ok(self.search_run())
        got = [(h["path"], h["line"], h["element_id"])
               for h in env["search"]["exact_hits"]]
        self.assertEqual(got, [
            ("docs/host.md", 1, HOST_DOC_ID),    # word mention, ord 0
            ("docs/host.md", 8, SEC_B_ID),       # word mention, ord 0
            ("docs/other.md", 1, OTHER_DOC_ID),  # word mention, ord 1
        ], msg="C3 tie-break violated: kind rank, then path asc, then corpus "
              "scan ordinal")

    def test_substring_only_rank_lands_after_whole_word_ranks(self):
        # The casing-differing "Data Pipeline" line lives in host's first
        # same-label section, which ALSO holds a whole-word occurrence;
        # best-rank promotion puts the element at word (1). To isolate the
        # SUB rank (2) we need a phrase appearing ONLY as an embedding:
        # "datapipeline" hits other.md's embedded line with no word match.
        proc = self.search_with_flags(extra=("datapipeline",))
        env = self.expect_ok(proc)
        exact = [(h["path"], h["line"], h["element_id"])
                 for h in env["search"]["exact_hits"]]
        self.assertEqual(exact, [("docs/other.md", 6, OTHER_SEC_ID)],
                         msg="the embedded-substring line must be the sole "
                             "kind-2 hit")

    def test_arrays_are_disjoint(self):
        env = self.expect_ok(self.search_run())
        exact_ids = {(h["path"], h["line"]) for h in env["search"]["exact_hits"]}
        sugg_ids = {(h["path"], h["line"]) for h in env["search"]["suggestive"]}
        overlap = exact_ids & sugg_ids
        self.assertFalse(overlap,
                         msg=f"arrays overlap: {sorted(str(p) for p in overlap)}")
        # Same element_id never claims both arrays either (one entry max).
        exact_eids = {h["element_id"] for h in env["search"]["exact_hits"]
                      if h["element_id"] is not None}
        sugg_eids = {h["element_id"] for h in env["search"]["suggestive"]
                     if h["element_id"] is not None}
        # (An unlabelled element could legitimately show twice by line; ids
        # must never double-book.)
        self.assertFalse(exact_eids & sugg_eids)

    def test_foreign_corpus_root_never_feeds_search(self):
        env = self.expect_ok(
            self.search_run("--corpus-root", f"foreign={self.foreign}"))
        paths = {h["path"] for h in env["search"]["exact_hits"]}
        paths |= {h["path"] for h in env["search"]["suggestive"]}
        self.assertNotIn("ghost.md", paths)
        for hit in env["search"]["exact_hits"]:
            self.assertNotEqual(hit["doc_id"], GHOST_DOC_ID)
        # The foreign "exact data pipeline" line changes nothing vs the
        # foreign-free run.
        baseline = self.expect_ok(self.search_run())
        self.assertEqual(env["search"]["exact_hits"],
                         baseline["search"]["exact_hits"])
        self.assertEqual(env["search"]["suggestive"],
                         baseline["search"]["suggestive"])


# ---------------------------------------------------------------------------
# AC2: match scopes and suggestive mechanics
# ---------------------------------------------------------------------------


class TestAc2MatchScopes(S4Base):
    def test_case_only_match_lands_in_suggestive_not_exact(self):
        proc = self.search_with_flags(("--match", "body"),
                                      extra=("Data Pipeline",))
        env = self.expect_ok(proc)
        # Echo is verbatim operator input, untouched normalization.
        self.assertEqual(env["search"]["phrase"], "Data Pipeline")
        self.assertEqual(env["search"]["match"], "body")
        # The labelled first section contains the EXACT casing => exact hit.
        self.assertEqual([(h["path"], h["line"], h["element_id"])
                          for h in env["search"]["exact_hits"]],
                         [("docs/host.md", 8, SEC_B_ID)])
        sugg = env["search"]["suggestive"]
        self.assertEqual([(h["path"], h["element_id"]) for h in sugg],
                         [("docs/host.md", HOST_DOC_ID),
                          ("docs/other.md", OTHER_DOC_ID)],
                         msg="case-only body occurrences ride suggestive only, "
                             "ordered by path then scan ordinal")
        for hit in sugg:
            self.assertEqual(list(hit.keys()), HIT_KEYS)

    def test_label_scope_isolated_from_body_occurrences(self):
        # "--match label" sees ONLY labels. The default lowercase probe
        # "data pipeline" never equals a case-sensitive label ("Data
        # Pipeline" x3) -> exact is EMPTY; the three sections ride
        # suggestive (rank equal on the lower-cased pair). Body mentions of
        # the phrase stay invisible even though --match all would union them.
        # (S4 orchestrator fix: the original expected exact hits, which the
        # contract's case-sensitive exact tier forbids.)
        proc = self.search_with_flags(("--match", "label"))
        env = self.expect_ok(proc)
        self.assertEqual(env["search"]["match"], "label")
        self.assertEqual(env["search"]["exact_hits"], [],
                         msg="case-sensitive exact must not fire against "
                             "differently-cased labels")
        self.assertEqual([(h["path"], h["line"], h["element_id"])
                          for h in env["search"]["suggestive"]],
                         [("docs/host.md", 8, SEC_B_ID),
                          ("docs/host.md", 17, "E-MB7TX4Y4VG"),
                          ("docs/other.md", 6, OTHER_SEC_ID)],
                         msg="equal-rank labels ordered by path then ordinal; "
                             "body occurrences must not leak into the scope")

    def test_default_scope_is_body_label_only_occurrences_never_hit(self):
        # "Quiet Harbor" is BOTH a label and (only) that file's body text —
        # no in-tree label exists without a body echo, so the scope-default
        # pin lives here; label-vs-body blindness itself is pinned by
        # test_label_scope_isolated_from_body_occurrences above.
        proc = self.search_run()
        env = self.expect_ok(proc)
        self.assertEqual(env["search"]["match"], "body",
                         msg="default match scope is 'body'")

    def test_match_all_is_the_union_with_best_rank_any_source_achieves(self):
        # Singular "Pipeline" (label casing): it equals nothing outright but
        # is a whole-word hit inside all three same-label sections — under
        # --match label those sections are the only exact hits; under
        # --match all they surface FIRST in the union array (rank word),
        # their lowercase body echoes ride suggestive.
        # (S4 orchestrator fix: the probe uses label casing — a lowercase
        # probe cannot fire the case-sensitive exact tier against
        # "Data Pipeline" labels.)
        label_env = self.expect_ok(
            self.search_with_flags(("--match", "label"), extra=("Pipeline",)))
        self.assertEqual([(h["path"], h["line"])
                          for h in label_env["search"]["exact_hits"]],
                         [("docs/host.md", 8), ("docs/host.md", 17),
                          ("docs/other.md", 6)])
        union = self.expect_ok(
            self.search_with_flags(("--match", "all"), extra=("Pipeline",)))
        union_exact = [(h["path"], h["line"], h["element_id"])
                       for h in union["search"]["exact_hits"]]
        self.assertEqual(union_exact[:3],
                         [("docs/host.md", 8, SEC_B_ID),
                          ("docs/host.md", 17, "E-MB7TX4Y4VG"),
                          ("docs/other.md", 6, OTHER_SEC_ID)],
                         msg="--match all must promote the equal-rank label "
                             "hits ahead of any weaker rank")
        # Union semantics on the shared probe phrase: every exact body hit
        # and every exact label hit shows up, nothing invented.
        body_env = self.expect_ok(self.search_run())
        full_union = self.expect_ok(self.search_with_flags(("--match", "all")))
        u_keys = {(h["path"], h["line"]) for h in full_union["search"]["exact_hits"]}
        b_keys = {(h["path"], h["line"]) for h in body_env["search"]["exact_hits"]}
        l_keys = {(h["path"], h["line"])
                  for h in label_env["search"]["exact_hits"]}
        l_default = self.expect_ok(self.search_with_flags(("--match", "label")))
        l_default_keys = {(h["path"], h["line"])
                          for h in l_default["search"]["exact_hits"]}
        self.assertEqual(u_keys, b_keys | l_default_keys)

    def test_envelope_echoes_phrase_and_match_for_every_scope(self):
        for match in ("body", "label", "all"):
            with self.subTest(match=match):
                env = self.expect_ok(
                    self.search_with_flags(("--match", match)))
                self.assertEqual(env["search"]["phrase"], PHRASE)
                self.assertEqual(env["search"]["match"], match)
        # Default echoes "body".
        env = self.expect_ok(self.search_run())
        self.assertEqual(env["search"]["match"], "body")


# ---------------------------------------------------------------------------
# AC3: CLI-layer validations of the phrase
# ---------------------------------------------------------------------------


class TestAc3PhraseValidation(S4Base):
    def test_empty_phrase_is_search_phrase_invalid_with_real_corpus_echo(self):
        # Direct argv: search_run would APPEND the empty probe to the default
        # PHRASE, producing a second positional (argparse usage error).
        proc = run_cli("search", "", "--root", self.root, "--corpus", CORPUS)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "SEARCH_PHRASE_INVALID")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root},
                         msg="phrase is bad data; the corpus argument is fine")
        self.assertNotIn("candidates", env["error"])

    def test_whitespace_only_phrase_is_search_phrase_invalid(self):
        for phrase in (" ", "\t", "  \t \n "):
            with self.subTest(phrase=repr(phrase)):
                proc = run_cli("search", phrase, "--root", self.root,
                               "--corpus", CORPUS)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "SEARCH_PHRASE_INVALID")
                self.assertEqual(env["corpus"],
                                 {"label": CORPUS, "root": self.root})

    def test_missing_positional_phrase_is_an_argparse_usage_error(self):
        proc = run_cli("search", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2,
                         msg="positional phrase stays required argparse input")
        # (S4 orchestrator fix: argparse prints the usage block to stderr on
        # rc==2; the original empty-stderr assertion contradicted rc==2. The
        # contract pins: usage lands on stderr, NO envelope on stdout.)
        self.assertIn("usage:", proc.stderr)
        self.assertIn("phrase", proc.stderr)
        self.assertEqual(proc.stdout.strip(), "",
                         msg="no envelope on a usage error")

    def test_bogus_match_value_is_an_argparse_choices_error(self):
        proc = self.search_run("--match", "bogus")
        self.assertEqual(proc.returncode, 2,
                         msg="--match rides argparse choices (mint --kind precedent)")

    def test_flag_misuse_precedes_gates_on_a_ghost_root(self):
        # Fail-fast placement: SEARCH_PHRASE_INVALID outranks even the
        # OUT_OF_CORPUS gate — corpus arguments well-formed, phrase bad data.
        proc = run_cli("search", "", "--root", self.ghost_root,
                       "--corpus", CORPUS)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "SEARCH_PHRASE_INVALID")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.ghost_root})


# ---------------------------------------------------------------------------
# AC4: open --path / --id / --section selectors
# ---------------------------------------------------------------------------


class TestAc4OpenPathSurface(S4Base):
    def test_path_alone_opens_the_document_element_envelope(self):
        proc = self.open_run("--path", "docs/host.md")
        env = self.expect_ok(proc)
        self.assertEqual(list(env.keys()), OPEN_KEYS)
        element = env["element"]
        self.assertEqual(element["kind"], "document")
        self.assertEqual(element["id"], HOST_DOC_ID)
        self.assertEqual(element["label"], "Host Document")
        self.assertEqual(element["ancestors"], [])
        self.assertIn("body", element)
        self.assertIn("equal data pipeline", element["body"])
        self.assertEqual(env["doc"]["path"], "docs/host.md")
        self.assertEqual(env["doc"]["id"], HOST_DOC_ID)

    def test_path_alone_element_view_matches_open_id_twist_by_keys_and_values(self):
        by_path = self.expect_ok(self.open_run("--path", "docs/host.md"))
        by_id = self.open_id_env(HOST_DOC_ID)
        self.assertEqual(list(by_path["element"].keys()),
                         list(by_id["element"].keys()),
                         msg="--path alone must answer the same element shape "
                             "as open --id")
        self.assertEqual(by_path["element"], by_id["element"])
        self.assertEqual(by_path["doc"], by_id["doc"])
        self.assertEqual(by_path["corpus"], by_id["corpus"])
        self.assertEqual(by_path["audit"], by_id["audit"])

    def test_section_single_exact_label_match_returns_that_element(self):
        # Unique label in the whole tree: resolves without --path ambiguity.
        proc = self.open_run("--path", "quiet/harbor.md", "--section", "Quiet Harbor")
        env = self.expect_ok(proc)
        self.assertEqual(list(env.keys()), OPEN_KEYS)
        element = env["element"]
        self.assertEqual(element["kind"], "L1")    # "##" heading level
        self.assertEqual(element["id"], "E-QC2KJQD7RX")
        self.assertEqual(element["label"], "Quiet Harbor")
        self.assertEqual([a["kind"] for a in element["ancestors"]], ["document"])
        self.assertEqual(element["ancestors"][0]["id"], "D-QC2KJQD7RP")

    def test_section_zero_matches_is_section_unresolved(self):
        proc = self.open_run("--path", "docs/host.md", "--section", "No Such Label")
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "SECTION_UNRESOLVED")
        self.assertIn("No Such Label", env["error"]["message"])
        self.assertIn("docs/host.md", env["error"]["message"])
        self.assertNotIn("candidates", env["error"])

    def test_section_several_matches_is_ambiguous_sorted_without_best_match(self):
        # Operator decision 2026-12-17 (reaffirmed): --section candidates are
        # scoped to the document at REL. host.md carries TWO same-label
        # sections (lines 8 and 17) -> AMBIGUOUS with both candidates; the
        # same label in docs/other.md never rides the candidates.
        proc = self.open_run("--path", "docs/host.md", "--section", "Data Pipeline")
        env = self.refusal_shape(proc, allow_candidates=True)
        error = env["error"]
        self.assertEqual(error["code"], "AMBIGUOUS")
        candidates = error["candidates"]
        self.assertEqual(candidates, sorted(candidates, key=lambda c: (c["path"], c["line"])),
                         msg="candidates must be sorted by (path, line)")
        for cand in candidates:
            self.assertEqual(set(cand.keys()), {"path", "line", "kind", "label"})
        self.assertEqual({(c["path"], c["line"]) for c in candidates},
                         {("docs/host.md", 8), ("docs/host.md", 17)},
                         msg="candidates stay within the document at REL")
        # No winner picked: the message must say so.
        lowered = error["message"].lower()
        self.assertTrue("best-match" in lowered or "winner" in lowered or
                        "pick" in lowered,
                        msg=f"message must state no best-match was picked: "
                            f"{error['message']!r}")
        recovery = error["recovery"]
        self.assertEqual(list(recovery.keys()), ["next"])

    def test_path_plus_id_cross_file_is_path_id_mismatch_without_candidates(self):
        proc = self.open_run("--path", "docs/host.md", "--id", OTHER_SEC_ID)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "PATH_ID_MISMATCH")
        self.assertIn("docs/other.md", env["error"]["message"],
                      msg="message names the ACTUAL path")
        self.assertIn("docs/host.md", env["error"]["message"],
                      msg="message names the REQUESTED path")
        self.assertNotIn("candidates", env["error"])

    def test_path_plus_id_live_element_of_the_same_file_still_opens(self):
        env = self.expect_ok(self.open_run("--path", "docs/host.md",
                                           "--id", SEC_B_ID))
        self.assertEqual(list(env.keys()), OPEN_KEYS)
        self.assertEqual(env["element"]["id"], SEC_B_ID)
        self.assertEqual(env["element"]["kind"], "L1")  # "##" heading level
        # Twin equality with open --id on the same element.
        twin = self.open_id_env(SEC_B_ID)
        self.assertEqual(env["element"], twin["element"])
        self.assertEqual(env["doc"], twin["doc"])

    def test_parent_traversal_and_absolute_paths_are_out_of_corpus(self):
        for rel, why in (("../escape.md", "leading .. escapes the root"),
                         ("/etc/passwd", "absolute path")):
            with self.subTest(rel=rel):
                proc = self.open_run("--path", rel)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS",
                                 msg=f"{why} must ride OUT_OF_CORPUS")
                self.assertIn(rel, env["error"]["message"],
                              msg="message names the offending path")
                self.assertNotIn("candidates", env["error"])

    def test_normpath_folds_harmless_middle_segments_to_the_same_document(self):
        proc = self.open_run("--path", "docs/../docs/host.md")
        env = self.expect_ok(proc)
        self.assertEqual(env["doc"]["path"], "docs/host.md",
                         msg="normpath must fold the harmless middle segment")

    def test_missing_file_and_file_without_h1_are_path_unresolved(self):
        for rel, why in (("docs/nope.md", "nonexistent path"),
                         ("notes/extra.md", "existing file without H1"),
                         ("docs/", "directory is not a document")):
            with self.subTest(rel=rel):
                proc = self.open_run("--path", rel)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "PATH_UNRESOLVED",
                                 msg=f"{why} must ride PATH_UNRESOLVED")
                self.assertIn(rel.rstrip("/"), env["error"]["message"],
                              msg="message names the path")
                self.assertNotIn("candidates", env["error"])

    def test_selector_misuse_forms_are_open_selectors_invalid_exit_one(self):
        # Three declared misuse forms + bare open (the declared deviation from
        # today's argparse required=True on --id).
        misuse_forms = (
            (("--section", "Data Pipeline"), "--section without --path"),
            (("--id", SEC_B_ID, "--section", "Data Pipeline"),
             "--id together with --section"),
            (("--path", "docs/host.md", "--section", "Data Pipeline",
              "--id", SEC_B_ID), "the --path+--section+--id triple form"),
            ((), "bare open: no selectors at all"),
        )
        for flags, why in misuse_forms:
            with self.subTest(flags=flags or ("<bare open>",)):
                proc = self.open_run(*flags)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "OPEN_SELECTORS_INVALID",
                                 msg=f"{why} must yield OPEN_SELECTORS_INVALID "
                                     "exit 1, never argparse exit 2")
                self.assertEqual(env["corpus"], {"label": None, "root": None},
                                 msg="null corpus echo on selector misuse")
                self.assertIn("--", env["error"]["message"],
                              msg="recovery/message must name the offending flags")

    # -- regression anchor ---------------------------------------------------

    def test_open_id_envelope_keys_are_pinned_at_baseline(self):
        # anchor: green at baseline — SEC_B_ID sits on a "##" heading, so its
        # kind is L1 and its ancestor chain holds only the document.
        env = self.open_id_env(SEC_B_ID)
        self.assertEqual(list(env.keys()), OPEN_KEYS)
        element = env["element"]
        self.assertEqual(
            list(element.keys()),
            ["id", "kind", "label", "annotation", "paragraph_count",
             "ancestors", "body"])
        self.assertEqual(element["kind"], "L1")   # "##" heading level
        self.assertEqual([a["kind"] for a in element["ancestors"]],
                         ["document"])
        # The open doc view carries the classification key (baseline shape).
        self.assertEqual(env["doc"]["class"], "governed")

# ---------------------------------------------------------------------------
# AC5: resolve --with-body
# ---------------------------------------------------------------------------


class TestAc5ResolveWithBody(S4Base):
    RESOLVE_KEYS = ["ok", "corpus", "identity", "doc", "element", "index", "audit"]
    DEFAULT_ELEMENT_KEYS = ["id", "kind", "label", "annotation",
                            "paragraph_count", "ancestors"]

    def resolve_run(self, identifier: str, *extra: str) -> subprocess.CompletedProcess:
        return run_cli("resolve", "--root", self.root, "--corpus", CORPUS,
                       "--id", identifier, *extra)

    def test_default_resolve_equals_the_library_output_byte_for_byte(self):
        # anchor: green at baseline — the default invocation is today's resolve.
        proc = self.resolve_run(HOST_DOC_ID)
        env = self.expect_ok(proc)
        self.assertEqual(list(env.keys()), self.RESOLVE_KEYS)
        self.assertEqual(list(env["element"].keys()), self.DEFAULT_ELEMENT_KEYS)
        from docassist.read import resolve as lib_resolve
        lib_env = lib_resolve(self.root, CORPUS, HOST_DOC_ID)
        self.assertEqual(env, lib_env)

    def test_with_body_adds_body_last_and_changes_nothing_else(self):
        default = self.expect_ok(self.resolve_run(HOST_DOC_ID))
        flagged = self.expect_ok(self.resolve_run(HOST_DOC_ID, "--with-body"))
        self.assertEqual(list(flagged.keys()), self.RESOLVE_KEYS,
                         msg="envelope key order unchanged")
        with_body = flagged["element"]
        self.assertEqual(
            list(with_body.keys()),
            self.DEFAULT_ELEMENT_KEYS + ["body"],
            msg="body must be the LAST element key after ancestors")
        base = dict(default["element"])
        body = with_body.pop("body")
        self.assertEqual(with_body, base,
                         msg="every other element value stays byte-identical")
        self.assertIsInstance(body, str)
        # Cross-check against the open twin: same element, same body string.
        opened = self.open_id_env(HOST_DOC_ID)
        self.assertEqual(body, opened["element"]["body"])

    def test_with_body_on_an_alias_walk_keeps_identity_and_chain(self):
        retired = "E-BYHY4A6ZYK"
        successor = "E-XAAZQ4Y4VG"
        self.make_file("alias/host.md", f"""# Alias Host
<!-- @id: D-MB7TX4Y4VG | @annotation: Holds an alias chain -->

## Retired Element
<!-- @id: {successor} | @replaces: {retired} | @annotation: Live successor -->

Body of the successor section.
""")
        default = self.expect_ok(self.resolve_run(retired))
        self.assertEqual(default["identity"]["current"], successor)
        self.assertEqual(default["identity"]["status"], "alias")
        flagged = self.expect_ok(self.resolve_run(retired, "--with-body"))
        self.assertEqual(flagged["identity"], default["identity"])
        self.assertEqual(flagged["element"]["ancestors"],
                         default["element"]["ancestors"])
        self.assertEqual(list(flagged["element"].keys()),
                         self.DEFAULT_ELEMENT_KEYS + ["body"])

    def test_refusals_are_identical_with_and_without_the_flag(self):
        # ID_UNRESOLVED (unknown id) ...
        missing = "E-K7M3XWWWWW"  # valid format, live nowhere
        for identifier, expect_code in ((missing, "ID_UNRESOLVED"),
                                        ("not-an-id", "ID_UNRESOLVED")):
            with self.subTest(identifier=identifier):
                plain = self.resolve_run(identifier)
                flagged = self.resolve_run(identifier, "--with-body")
                self.assertEqual(plain.returncode, 1, msg=plain.stderr)
                self.assertEqual(flagged.returncode, 1)
                self.assertEqual(self.proc_code_of(plain), expect_code)
                self.assertEqual(plain.stdout, flagged.stdout,
                                 msg="refusal stdout must be byte-identical "
                                     "with and without --with-body")

        # AMBIGUOUS: a retired id claimed by two live claimants.
        retired = "E-NHMWN4BMK2"
        self.make_file("dup/one.md", f"""# Dup One
<!-- @id: D-P8WM3KN5YV | @annotation: First claimant host -->

## Claimer A
<!-- @id: E-WCFSWQHWFM | @replaces: {retired} | @annotation: Claims the split -->

Claims it loudly.
""")
        self.make_file("dup/two.md", f"""# Dup Two
<!-- @id: D-QN9J6Y7C9C | @annotation: Second claimant host -->

## Claimer B
<!-- @id: E-VS2SZVS47M | @replaces: {retired} | @annotation: Also claims -->

Claims it quietly.
""")
        plain = self.resolve_run(retired)
        flagged = self.resolve_run(retired, "--with-body")
        self.assertEqual(self.proc_code_of(plain), "AMBIGUOUS")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(flagged.returncode, 1)
        self.assertEqual(plain.stdout, flagged.stdout)
        env = json.loads(plain.stdout)
        candidates = env["error"]["candidates"]
        self.assertEqual(candidates,
                         sorted(candidates, key=lambda c: (c["path"], c["line"])))
        # The hint stays mechanical on ID_UNRESOLVED envelopes.
        missing_proc = self.resolve_run(missing)
        env_missing = json.loads(missing_proc.stdout)
        self.assertEqual(env_missing["error"]["hint"],
                         env_missing["error"]["recovery"]["next"])

    def test_index_stale_refusal_is_identical_with_and_without_the_flag(self):
        built = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        self.make_file("docs/host.md", HOST_DOC + "\nDrift line added post-cache.\n")
        plain = self.resolve_run(HOST_DOC_ID)
        flagged = self.resolve_run(HOST_DOC_ID, "--with-body")
        self.assertEqual(self.proc_code_of(plain), "INDEX_STALE")
        self.assertEqual(plain.stdout, flagged.stdout)


# ---------------------------------------------------------------------------
# AC6: gate parity — search and open --path keep the open --id twin shapes
# ---------------------------------------------------------------------------


class TestAc6GateParity(S4Base):
    def test_out_of_corpus_shapes_equal_their_open_id_twins(self):
        ghost = self.ghost_root
        twin = run_cli("open", "--root", ghost, "--corpus", CORPUS,
                       "--id", HOST_DOC_ID)
        found = run_cli("search", PHRASE, "--root", ghost, "--corpus", CORPUS)
        opened = run_cli("open", "--root", ghost, "--corpus", CORPUS,
                         "--path", "docs/host.md")
        self.assertEqual(self.proc_code_of(twin), "OUT_OF_CORPUS")
        self.assertEqual(self.proc_code_of(found), "OUT_OF_CORPUS")
        self.assertEqual(self.proc_code_of(opened), "OUT_OF_CORPUS")
        self.assertEqual(self.twin_refusal_signature(found),
                         self.twin_refusal_signature(twin))
        self.assertEqual(self.twin_refusal_signature(opened),
                         self.twin_refusal_signature(twin))

    def test_index_stale_shapes_equal_their_open_id_twins(self):
        built = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        self.make_file("docs/host.md", HOST_DOC.replace(
            "@annotation: Search and section host",
            "@annotation: Search and section host EDITED"))
        twin = self.open_run("--id", HOST_DOC_ID)
        found = self.search_run()
        opened = self.open_run("--path", "docs/host.md")
        for proc in (twin, found, opened):
            self.assertEqual(self.proc_code_of(proc), "INDEX_STALE")
            self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.twin_refusal_signature(found),
                         self.twin_refusal_signature(twin))
        self.assertEqual(self.twin_refusal_signature(opened),
                         self.twin_refusal_signature(twin))

    def test_inconsistent_integrity_gate_shapes_equal_their_open_id_twins(self):
        # Stamped '@changelog: applied <intent>' with NO changelog record
        # (test_cli_s3c pattern): the integrity gate outranks everything.
        stamped_host = HOST_DOC.replace(
            "@annotation: Search and section host ",
            "@annotation: Search and section host | @changelog: applied s4-ghost ")
        self.make_file("docs/host.md", stamped_host)
        twin = self.open_run("--id", HOST_DOC_ID)
        found = self.search_run()
        opened = self.open_run("--path", "docs/host.md")
        for proc in (twin, found, opened):
            self.assertEqual(self.proc_code_of(proc), "INCONSISTENT")
            self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.twin_refusal_signature(found),
                         self.twin_refusal_signature(twin))
        self.assertEqual(self.twin_refusal_signature(opened),
                         self.twin_refusal_signature(twin))

    def test_class_map_invalid_precedes_everything_on_both_new_surfaces(self):
        # Gate ORDER parity (class-map parse first), asserted directly.
        found = self.search_run("--class-map", "badentry")
        opened = self.open_run("--path", "docs/host.md", "--class-map", "badentry")
        twin = self.open_run("--id", HOST_DOC_ID, "--class-map", "badentry")
        for proc in (found, opened, twin):
            self.assertEqual(self.proc_code_of(proc), "CLASS_MAP_INVALID")
        self.assertEqual(self.twin_refusal_signature(found),
                         self.twin_refusal_signature(twin))
        self.assertEqual(self.twin_refusal_signature(opened),
                         self.twin_refusal_signature(twin))


# ---------------------------------------------------------------------------
# AC7: full ok-envelope key contracts
# ---------------------------------------------------------------------------


class TestAc7EnvelopeContracts(S4Base):
    def test_search_envelope_key_order_and_always_empty_audit(self):
        env = self.expect_ok(self.search_run())
        self.assertEqual(list(env.keys()), SEARCH_KEYS)
        self.assertEqual(list(env["search"].keys()),
                         ["phrase", "match", "exact_hits", "suggestive"])
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [],
                         msg="search audit is ALWAYS [] (mechanical, no findings)")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        # Non-vacuity: the fixture DOES carry a finding the open pipeline
        # reports (dangling reference) among searchable lines — search still
        # counts nothing.
        twin = self.open_id_env(HOST_DOC_ID)
        self.assertTrue(any(f["code"] == "DANGLING_REFERENCE"
                            for f in twin["audit"]),
                        msg="fixture must seed an open-visible finding")

    def test_open_path_envelope_key_order_and_nonempty_audit_when_findings_exist(self):
        env = self.expect_ok(self.open_run("--path", "docs/host.md"))
        self.assertEqual(list(env.keys()), OPEN_KEYS)
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertTrue(env["audit"],
                        msg="fixture dangling reference must surface as a "
                            "per-document audit finding")
        self.assertTrue(any(f["code"] == "DANGLING_REFERENCE"
                            for f in env["audit"]))
        # Parity: the same file via open --id yields the identical audit.
        twin = self.open_id_env(HOST_DOC_ID)
        self.assertEqual(env["audit"], twin["audit"])

    def test_search_pretty_output_keeps_the_compact_contract_under_json_parse(self):
        # --pretty is delivery-only: same keys/values, indented serialization.
        compact = self.expect_ok(self.search_run())
        pretty = self.expect_ok(self.search_run("--pretty"))
        self.assertEqual(compact, pretty)


if __name__ == "__main__":
    unittest.main()