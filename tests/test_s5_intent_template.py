"""Contract tests for slice S5: writer-axis W1 — ``intent-template`` (cycle
2026-12-17T20-49-s5, target-task.md).

The command is NEW at this baseline: it does not exist yet, so every refusal /
ok assertion below that depends on its output is RED by construction; only the
regression anchors marked ``# anchor: green at baseline`` are GREEN today
(baseline behaviors the template must not change: prepare's gates and messages,
resolve/ID_RE twin envelopes, list --fields version echo, index-staleness
mechanics). Tests run through the REAL CLI via subprocess, so importing this
module never touches an API that does not exist yet.

AC coverage map:

- AC1 — ok envelope keys exactly ``ok, corpus, intent, index, audit`` with
  ``audit == []`` and ``index == {"status": "fresh"}``; skeleton key order
  ``intent_id, corpus, doc_id, base_version, summary, ops``; op key order
  ``op, target, precondition_hash, rationale, <kind placeholders>,
  annotation_reviewed`` LAST with value false.
- AC2 — per-op-kind twin: target shape ({element_id} vs {parent_id,
  paragraph_ordinal: 0}) and ``precondition_hash`` EQUAL to the independently
  recomputed ``subtree_hash`` of the same element (mint/insert_after hash the
  resolved PARENT subtree, write.py Step 6 precedent).
- AC3 — round-trip acceptance anchor: a placeholder-filled skeleton prepares
  ok (prepared, digest present, ``changed_paths == []``); the three
  review-obligatory kinds refuse ANNOTATION_UNREVIEWED as-is and pass after
  flipping ``annotation_reviewed``.
- AC4 — ``base_version`` equals the ``list --fields version`` value of the
  owning document; absent @version counts as "0".
- AC5 — stale proof: a meaningful body edit after emission makes prepare on
  the filled intent refuse STALE_PRECONDITION (hash = live subtree_hash).
- AC6 — refusals: malformed id → ID_UNRESOLVED exit 1 with the resolve twin
  message and no candidates; missing id / duplicate live claims →
  ID_UNRESOLVED; retired duplicates → AMBIGUOUS sorted candidates; owner
  without @id → DOC_ID_MISSING exit 1 single-key recovery; traversal/foreign
  root → OUT_OF_CORPUS; post-reindex drift → INDEX_STALE; broken class map →
  CLASS_MAP_INVALID. Standard error envelope keys throughout.
- AC7 — argparse usage errors (exit 2, usage on stderr, no stdout envelope):
  --op missing / out-of-choices / bogus value, --target missing.
- AC8 — a retired target lands on its terminal successor id (element_id or
  parent_id) with the TERMINAL element's hash.
- AC9 — profile discovery (no --root/--corpus flags under a local
  .docassist/profile.json) and --pretty delivery twin (compact default,
  indent=2 on flag).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORPUS = "project-spec"

# Fixture ids — valid D1-A format: 'D-'/'E-' + 10 uppercase Crockford Base32
# characters (the ID_RE alphabet excludes I, L, O, U; every literal here was
# verified against docassist.metadata.ID_RE).
HOST_DOC_ID = "D-K3M7N5T8WB"     # docs/host.md   (@version: 3)
SEC_A_ID = "E-C4J9H6T2WQ"        # "## Section A" of docs/host.md
SEC_B_ID = "E-F8K2M9T4WS"        # "## Section B" of docs/host.md
OTHER_DOC_ID = "D-B7N4P2R5XM"    # docs/other.md  (NO @version -> base "0")
SEC_C_ID = "E-G5H8J2K7WR"        # section planted under the id-less document
RETIRED_EL_ID = "E-Y6T4W2X8ZB"   # retired into SEC_B_ID via @replaces
SEC_D_ID = "E-J3K7M9N2PB"        # other.md section ("## Gamma")
MISSING_ID = "E-H2J5K8N4PQ"      # valid format, lives nowhere

#: Placeholders the skeleton MUST carry as literals (target-task §step 6);
#: every other string field of the skeleton is pinned to '<FILL:' form too.

RPT_RE = r"^RPT-[0-9A-HJ-KM-NP-TV-Z]{10}$"

# Per-kind contract tables -----------------------------------------------------

#: kind -> required-field placeholders beyond rationale (order = emitted order).
KIND_EXTRA_KEYS = {
    "replace_body": ["body"],
    "replace_annotation": ["annotation"],
    # BLG-sess-docassist-pilot-4: insert_after gained a required label.
    "insert_after": ["label"],
    "delete": [],
    "rename_label": ["label"],
    "mint": ["label", "annotation", "body"],
}

#: review-obligatory kinds (prepare refuses ANNOTATION_UNREVIEWED while false).
REVIEW_KINDS = ("replace_annotation", "rename_label", "mint")

#: position kinds: target names the resolved PARENT, never element_id.
POSITION_KINDS = ("insert_after", "mint")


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


# ---------------------------------------------------------------------------
# Fixture documents
# ---------------------------------------------------------------------------

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: versioned template host | @version: 3 -->

Intro paragraph of the host document.

## Section A
<!-- @id: {SEC_A_ID} | @annotation: plain element target -->

Body of section alpha.

## Section B
<!-- @id: {SEC_B_ID} | @annotation: terminal successor | @replaces: {RETIRED_EL_ID} -->

Body of section beta, replaced once already.

Closing words of the host file after all sections.
"""

OTHER_DOC = f"""# Other Doc
<!-- @id: {OTHER_DOC_ID} | @annotation: unversioned second document -->

## Gamma
<!-- @id: {SEC_D_ID} | @annotation: gamma section -->

Gamma body text goes here.

## Delta
<!-- @id: {SEC_C_ID} | @annotation: delta section, alias target -->

Delta body cites nothing at all.
"""

UNVERSIONED_DOC = f"""# Unversioned Document
<!-- @id: {OTHER_DOC_ID} | @annotation: carries no @version metadata -->

Plain body of the unversioned document.
"""

PLAIN_DOC = """# Plain Document
<!-- @annotation: intentionally id-less document element -->

Some unaddressed body text in an unidentified document.
"""

ALIAS_DOC = f"""# Alias Host
<!-- @id: {HOST_DOC_ID} | @annotation: hosts the two-hop retired chain -->

## Successor One
<!-- @id: {SEC_A_ID} | @annotation: first hop | @replaces: {RETIRED_EL_ID} -->

First successor body.

## Successor Two
<!-- @id: {SEC_B_ID} | @annotation: terminal hop | @replaces: {SEC_A_ID} -->

Terminal successor body.
"""

#: The live id claimed by TWO elements in the duplicate-live-claims fixture.
LIVE_CLAIM_A_ID = "E-M8N3P5R7TB"


class S5Base(unittest.TestCase):
    """Per-test tempfile sandbox with the shared fixture corpus."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        assert_no_profile_above(self._tmp.name, self)
        self.root = os.path.join(self._tmp.name, "corpus")
        self.foreign = os.path.join(self._tmp.name, "sibling-corpus")
        os.makedirs(self.root, exist_ok=True)
        os.makedirs(self.foreign, exist_ok=True)
        self.make_file("docs/host.md", HOST_DOC)
        self.make_file("docs/other.md", OTHER_DOC)
        self.make_file("ghost.md", "# Ghost\n<!-- @id: D-TN5YTT11QK | @annotation: foreign -->\n",
                       base=self.foreign)
        self.ghost_root = os.path.join(self._tmp.name, "no-such-root")

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str,
                  base: str | None = None) -> None:
        write(os.path.join(base if base is not None else self.root,
                           *rel_path.split("/")), content)

    def template_run(self, op: str | None = ...,
                     target: str | None = ..., *extra: str) -> subprocess.CompletedProcess:
        """One ``intent-template`` invocation; ellipsis = pass the flag.

        ``--op``/``--target`` stay OMITTED when their argument is ``None``
        (argparse usage-error drivers), otherwise ride verbatim.
        """
        args = ["intent-template"]
        if op is not ...:
            if op is not None:
                args.extend(["--op", op])
        if target is not ...:
            if target is not None:
                args.extend(["--target", target])
        args.extend(["--root", self.root, "--corpus", CORPUS])
        args.extend(extra)
        return run_cli(*args)

    def expect_ok(self, proc) -> dict:
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    def code_of(self, proc) -> str:
        try:
            return json.loads(proc.stdout)["error"]["code"]
        except (ValueError, KeyError):
            raise AssertionError(
                f"stdout carries no refusal envelope (exit {proc.returncode}, "
                f"stdout={proc.stdout!r}): {proc.stderr.strip().splitlines()[-1:]}"
            ) from None

    def refusal_shape(self, proc, *, allow_candidates: bool = False) -> dict:
        """Standard refusal envelope: exit 1, top keys exactly
        ``{ok, error, corpus, index, audit}``, error keys exactly
        ``{code, message, recovery[, hint][, candidates]}`` (candidates/hint
        only where the contract allows them), single-key ``next`` recovery,
        index fresh, audit []. Returns the parsed envelope."""
        self.assertNotEqual(proc.returncode, 2,
                            msg="data misuse must NEVER be an argparse usage error")
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(set(env.keys()), {"ok", "error", "corpus", "index", "audit"},
                         msg=f"unexpected top-level keys: {sorted(env)}")
        error = env["error"]
        # 'hint' rides ID_UNRESOLVED envelopes at baseline (_error_envelope);
        # 'candidates' only where the contract allows them.
        allowed = {"code", "message", "recovery", "hint"}
        if allow_candidates:
            allowed.add("candidates")
        self.assertLessEqual(set(error.keys()), allowed,
                             msg=f"unexpected error keys: {sorted(error)}")
        self.assertIsInstance(error["message"], str)
        self.assertTrue(error["message"].strip())
        recovery = error["recovery"]
        self.assertIsInstance(recovery, dict)
        self.assertIn(len(recovery.keys()), (1,),
                      msg="recovery must carry exactly one key")
        key = next(iter(recovery))
        self.assertIn(key, ("heal", "next"))
        self.assertIsInstance(recovery[key], str)
        self.assertTrue(recovery[key].strip())
        if "hint" in error:
            self.assertEqual(error["hint"], recovery["next"])
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])
        return env

    def skeleton_of(self, proc):
        """Ok-envelope skeleton extraction with the AC1 envelope contract."""
        env = self.expect_ok(proc)
        self.assertEqual(list(env.keys()), ["ok", "corpus", "intent", "index", "audit"],
                          msg="AC1 ok-envelope key order")
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [],
                          msg="AC1: intent-template audit is ALWAYS []")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        return env["intent"]

    def template_skeleton(self, op: str, target: str):
        """Skeleton of a successful template call (envelope checked)."""
        return self.skeleton_of(self.template_run(op, target))

    def fill(self, skeleton: dict, *, reviewed: bool = False) -> dict:
        """Fill every remaining placeholder of *skel*; returns the intent."""
        filled = json.loads(json.dumps(skeleton))
        filled["intent_id"] = "INT-TEST-ONE-01"
        filled["summary"] = "Filled summary for round-trip"
        todo = [filled] + [op for op in filled["ops"]]
        for node in todo:
            for key, value in list(node.items()):
                if isinstance(value, str) and value.startswith("<FILL:"):
                    node[key] = f"<DONE:{key}>"
        op = filled["ops"][0]
        op["annotation_reviewed"] = reviewed
        return filled

    def write_intent(self, intent: dict, name: str = "intent.json") -> str:
        path = os.path.join(self._tmp.name, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(intent, fh, ensure_ascii=False)
        return path

    def prepare_run(self, intent_path: str) -> subprocess.CompletedProcess:
        return run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path)

    def independent_hash(self, element_id: str, rel: str) -> str:
        """Independent subtree_hash computation over the corpus SOURCE files."""
        from docassist.intent import subtree_hash
        from docassist.tree import parse_document

        with open(os.path.join(self.root, *rel.split("/")), encoding="utf-8") as fh:
            result = parse_document(fh.read(), path=rel)
        assert result.document is not None, f"fixture {rel} lost its H1"

        def walk(el):
            yield el
            for child in el.children:
                yield from walk(child)

        for el in walk(result.document):
            if el.id == element_id:
                return subtree_hash(el)
        raise AssertionError(f"element {element_id} missing from fixture tree {rel}")


# ---------------------------------------------------------------------------
# AC1: ok envelope + skeleton/op key order contracts
# ---------------------------------------------------------------------------


class TestAc1EnvelopeShape(S5Base):
    def test_ok_envelope_keys_audit_empty_index_fresh(self):
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        self.assertEqual(list(skel.keys()),
                         ["intent_id", "corpus", "doc_id", "base_version",
                          "summary", "ops"],
                          msg="AC1 skeleton key order")
        self.assertEqual(len(skel["ops"]), 1)

    def test_op_key_order_placeholders_then_annotation_reviewed_last_false(self):
        expected_extra = {k: v for k, v in KIND_EXTRA_KEYS.items()}
        for kind in ("replace_body", "replace_annotation", "insert_after",
                     "delete", "rename_label", "mint"):
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                op = skel["ops"][0]
                expected = (["op", "target", "precondition_hash", "rationale"]
                            + expected_extra[kind] + ["annotation_reviewed"])
                self.assertEqual(list(op.keys()), expected,
                                 msg="AC1 op key order: shared fields, then "
                                     "kind placeholders, then annotation_reviewed last")
                self.assertEqual(op["op"], kind)
                self.assertIs(op["annotation_reviewed"], False,
                              msg="AC1: the template NEVER pre-set true "
                                  "(review laundering)")

    def test_every_emitted_placeholder_is_a_fill_literal(self):
        # Non-vacuity + tamper guard: EVERY string field outside known-safe
        # computed values must start with '<FILL:', so a future tweak cannot
        # smuggle non-placeholder prose past the round-trip filler.
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        safe = {"corpus", "doc_id", "base_version", "intent_id", "summary",
                "rationale", "op", "element_id", "parent_id",
                "precondition_hash", "paragraph_ordinal", "annotation_reviewed",
                "body", "annotation", "label", "target"}
        offenders = []

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in safe:
                        continue
                    if isinstance(value, str) and value.startswith("<FILL:") is False:
                        offenders.append((key, value))
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(skel)
        self.assertEqual(offenders, [],
                          msg=f"skeleton carries non-placeholder strings: {offenders}")
        # The known-safe fields DO hold placeholders where the contract says.
        self.assertEqual(skel["intent_id"], "<FILL: unique intent id>")
        self.assertEqual(skel["summary"], "<FILL: one-line human summary>")
        self.assertEqual(skel["ops"][0]["rationale"], "<FILL: why this change>")
        self.assertEqual(skel["ops"][0]["body"], "<FILL: new body text>")

    def test_skeleton_is_schema_valid_before_filling(self):
        # The template MUST emit a validate_intent-clean intent so prepare can
        # accept it once placeholders are filled (target-task §step 6 note).
        from docassist.intent import validate_intent
        for kind in ("replace_body", "replace_annotation", "insert_after",
                     "delete", "rename_label", "mint"):
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                probe = json.loads(json.dumps(skel))
                probe["intent_id"] = "INT-PROBE-OK-01"
                probe["summary"] = "probe"
                violations = validate_intent(probe)
                self.assertEqual(violations, [],
                                  msg=f"{kind} skeleton violates schema: {violations}")


# ---------------------------------------------------------------------------
# AC2: per-kind target shape + precondition_hash twin
# ---------------------------------------------------------------------------


class TestAc2HashTwin(S5Base):
    def test_element_kinds_target_terminal_id_with_own_subtree_hash(self):
        for kind in ("replace_body", "replace_annotation", "delete", "rename_label"):
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                target = skel["ops"][0]["target"]
                self.assertEqual(list(target.keys()), ["element_id"],
                                  msg="element-target kinds carry {element_id} only")
                self.assertEqual(target["element_id"], SEC_A_ID)
                self.assertEqual(skel["ops"][0]["precondition_hash"],
                                 self.independent_hash(SEC_A_ID, "docs/host.md"),
                                  msg="AC2: precondition_hash must equal the "
                                      "independently computed subtree_hash twin")

    def test_position_kinds_target_parent_with_parent_subtree_hash(self):
        for kind in ("insert_after", "mint"):
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                target = skel["ops"][0]["target"]
                self.assertEqual(sorted(target.keys()),
                                 ["paragraph_ordinal", "parent_id"],
                                  msg="position kinds carry {parent_id, "
                                      "paragraph_ordinal}, never element_id")
                self.assertEqual(target["parent_id"], SEC_A_ID)
                self.assertEqual(target["paragraph_ordinal"], 0,
                                  msg="paragraph_ordinal 0 is the mechanical default")
                self.assertEqual(skel["ops"][0]["precondition_hash"],
                                 self.independent_hash(SEC_A_ID, "docs/host.md"),
                                  msg="position kinds hash the PARENT subtree "
                                      "(write.py Step 6 precedent)")

    def test_document_parent_and_e_parent_both_resolve(self):
        # D- target (document parent) and E- target both work for both
        # position kinds; the D- form resolves the document itself.
        for kind in POSITION_KINDS:
            for target_id, rel in ((HOST_DOC_ID, "docs/host.md"),
                                   (SEC_B_ID, "docs/host.md")):
                with self.subTest(kind=kind, target=target_id):
                    skel = self.template_skeleton(kind, target_id)
                    target = skel["ops"][0]["target"]
                    self.assertEqual(target["parent_id"], target_id)
                    self.assertEqual(skel["ops"][0]["precondition_hash"],
                                     self.independent_hash(target_id, rel))

    def test_skeleton_carries_the_resolved_doc_id_and_base_version(self):
        # An E- target inside docs/host.md names the OWNING document.
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        self.assertEqual(skel["doc_id"], HOST_DOC_ID)
        self.assertEqual(skel["corpus"], CORPUS)

    def test_per_kind_required_placeholders_present(self):
        for kind, extras in KIND_EXTRA_KEYS.items():
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                op = skel["ops"][0]
                for key in extras:
                    self.assertIn(key, op,
                                  msg=f"{kind} must carry the required placeholder '{key}'")
                    self.assertTrue(op[key].startswith("<FILL:"))


# ---------------------------------------------------------------------------
# AC3: round-trip in prepare (the acceptance anchor)
# ---------------------------------------------------------------------------


class TestAc3RoundTripPrepare(S5Base):
    def test_filled_skeleton_prepares_ok_for_every_kind(self):
        targets = {
            "replace_body": SEC_A_ID,
            "replace_annotation": SEC_A_ID,
            "insert_after": SEC_A_ID,
            "delete": SEC_A_ID,
            "rename_label": SEC_A_ID,
            "mint": SEC_A_ID,
        }
        for kind, target_id in targets.items():
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, target_id)
                filled = self.fill(skel, reviewed=(kind in REVIEW_KINDS))
                path = self.write_intent(filled, f"intent-{kind}.json")
                proc = self.prepare_run(path)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
                env = json.loads(proc.stdout)
                self.assertTrue(env["ok"], msg=proc.stdout)
                report = env["report"]
                self.assertEqual(report["status"], "prepared")
                self.assertRegex(report["report_id"], RPT_RE)
                self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$",
                                  msg="AC3: intent_digest present and sha256-hex")
                self.assertEqual(report["doc_id"], skel["doc_id"])
                self.assertEqual(env["changed_paths"], [],
                                  msg="prepare writes NOTHING: empty manifest")
                # mint/insert_after precondition rows name the parent.
                if kind in POSITION_KINDS:
                    self.assertIn("parent_id", report["preconditions"][0])
                else:
                    self.assertIn("element_id", report["preconditions"][0])

    def test_review_obligatory_kinds_refuse_then_pass_when_flipped(self):
        for kind in REVIEW_KINDS:
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                # As-is template: dedicated review refusal, NOT a schema error.
                as_is = self.write_intent(self.fill(skel), f"intent-{kind}-asis.json")
                proc = self.prepare_run(as_is)
                self.assertEqual(proc.returncode, 1)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "ANNOTATION_UNREVIEWED")
                # After a genuine review flip: ok.
                flipped = self.write_intent(
                    self.fill(skel, reviewed=True), f"intent-{kind}-rev.json")
                good = self.prepare_run(flipped)
                self.assertEqual(good.returncode, 0, msg=good.stderr or good.stdout)
                good_env = json.loads(good.stdout)
                self.assertTrue(good_env["ok"])
                self.assertEqual(good_env["report"]["status"], "prepared")

    def test_non_review_kinds_prepare_with_flag_false(self):
        # replace_body/delete carry annotation_reviewed=false but must NOT
        # trigger the review gate (non-vacuity of the AC3 flip loop above).
        for kind in ("replace_body", "delete"):
            with self.subTest(kind=kind):
                skel = self.template_skeleton(kind, SEC_A_ID)
                filled = self.fill(skel, reviewed=False)
                proc = self.prepare_run(self.write_intent(filled, f"i-{kind}.json"))
                self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)


# ---------------------------------------------------------------------------
# AC4: base_version twin
# ---------------------------------------------------------------------------


class TestAc4BaseVersionTwin(S5Base):
    def listed_version(self, doc_id: str) -> str:
        # anchor: green at baseline — `list --fields version` projection exists
        # today; only the comparison target is new. NOTE: list echoes an ABSENT
        # @version as null (the '0' normalization belongs to prepare/template).
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--fields", "id,version")
        env = self.expect_ok(proc)
        for doc in env["documents"]:
            if doc["id"] == doc_id:
                return doc["version"]
        raise AssertionError(f"document {doc_id} missing from list")

    def test_base_version_equals_list_field_version(self):
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        self.assertEqual(skel["base_version"], "3")
        self.assertEqual(skel["base_version"], self.listed_version(HOST_DOC_ID),
                          msg="AC4: base_version is the list --fields version twin")

    def test_base_version_zero_without_version_metadata(self):
        # docs/other.md carries NO @version -> skeleton "0" (write.py prepare's
        # current_version normalization; raw list echoes null there).
        self.assertIsNone(self.listed_version(OTHER_DOC_ID))
        skel = self.template_skeleton("replace_body", SEC_D_ID)
        self.assertEqual(skel["base_version"], "0")


# ---------------------------------------------------------------------------
# AC5: stale proof — the hash is the LIVE subtree hash
# ---------------------------------------------------------------------------


class TestAc5StaleProof(S5Base):
    def test_body_edit_after_emission_makes_prepare_refuse_stale(self):
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        filled = self.fill(skel)
        # Meaningful (whitespace-preserving) edit AFTER template emission.
        self.make_file("docs/host.md", HOST_DOC.replace(
            "Body of section alpha.", "Body of section alpha, REWRITTEN."))
        proc = self.prepare_run(self.write_intent(filled, "stale.json"))
        self.assertEqual(proc.returncode, 1)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION",
                          msg="AC5: a live drift must flip the recomputed hash")
        self.assertIn(SEC_A_ID, env["error"]["message"])

    def test_whitespace_only_edit_does_not_flip_the_template_hash(self):
        # The counterpart non-vacuity pin: normalization ignores whitespace,
        # so prepare still passes on the same filled intent (anchor: the
        # normalize semantics is baseline behavior of intent.subtree_hash).
        skel = self.template_skeleton("replace_body", SEC_A_ID)
        filled = self.fill(skel)
        edited = HOST_DOC.replace(
            "Intro paragraph of the host document.\n\n## Section A",
            "  Intro paragraph of the host document. \t\n\n\n## Section A")
        self.make_file("docs/host.md", edited)
        proc = self.prepare_run(self.write_intent(filled, "ws.json"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)


# ---------------------------------------------------------------------------
# AC6: refusals
# ---------------------------------------------------------------------------


class TestAc6Refusals(S5Base):
    def test_malformed_id_is_unresolved_exit_one_with_twin_message(self):
        # 'E-ILL0000000' contains forbidden letters I/L -> malformed data.
        bad_ids = ("E-ILL0000000", "not-an-id", "D-SHORT",
                   "e-k3m7n5t8wb", "E-K3M7N5T8WBB")
        for bad in bad_ids:
            with self.subTest(bad=bad):
                env = self.refusal_shape(self.template_run("replace_body", bad))
                self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
                self.assertIn("is not a valid D1-A id", env["error"]["message"])
                self.assertIn(bad, env["error"]["message"])
                self.assertNotIn("candidates", env["error"],
                                  msg="malformed id carries no candidates")
        # Message TWIN: byte-equal to resolve's own malformed-id message.
        mine_env = self.refusal_shape(
            self.template_run("replace_body", "E-ILL0000000"))
        twin_proc = run_cli("resolve", "--root", self.root, "--corpus", CORPUS,
                            "--id", "E-ILL0000000")
        self.assertEqual(twin_proc.returncode, 1, msg=twin_proc.stderr)
        twin_env = json.loads(twin_proc.stdout)
        self.assertFalse(twin_env["ok"])
        self.assertEqual(mine_env["error"]["message"],
                          twin_env["error"]["message"],
                          msg="the malformed-id message is the resolve twin")

    def test_missing_id_is_unresolved_without_candidates(self):
        env = self.refusal_shape(self.template_run("replace_body", MISSING_ID))
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn(MISSING_ID, env["error"]["message"])
        self.assertNotIn("candidates", env["error"])

    def test_duplicate_live_claims_are_unresolved(self):
        # Two elements literally claiming the SAME live id (one file each).
        self.make_file("dup/a.md", f"""# Dup A
<!-- @id: {HOST_DOC_ID} | @annotation: first claimant host -->

## Claim A
<!-- @id: {LIVE_CLAIM_A_ID} | @annotation: first live claimant -->

Claims it loudly.
""")
        self.make_file("dup/b.md", f"""# Dup B
<!-- @id: {OTHER_DOC_ID} | @annotation: second claimant host -->

## Claim B Copy
<!-- @id: {LIVE_CLAIM_A_ID} | @annotation: clones the same live id -->

Clone body of the rival file.
""")
        env = self.refusal_shape(self.template_run("replace_body", LIVE_CLAIM_A_ID))
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED",
                          msg="duplicate LIVE claims refuse winner-picking")
        self.assertNotIn("candidates", env["error"])

    def test_retired_duplicate_claims_are_ambiguous_sorted(self):
        retired = "E-W9X4B7D2F6"
        self.make_file("dups/one.md", f"""# Dup One
<!-- @id: {HOST_DOC_ID} | @annotation: first claimant host -->

## Claimer A
<!-- @id: E-MB7TX4Y4VG | @annotation: claims the split | @replaces: {retired} -->

Claims it loudly.
""")
        self.make_file("dups/two.md", f"""# Dup Two
<!-- @id: {OTHER_DOC_ID} | @annotation: second claimant host -->

## Claimer B
<!-- @id: E-VS2SZVS47M | @annotation: also claims | @replaces: {retired} -->

Claims it quietly.
""")
        env = self.refusal_shape(self.template_run("replace_body", retired),
                                 allow_candidates=True)
        self.assertEqual(env["error"]["code"], "AMBIGUOUS")
        candidates = env["error"]["candidates"]
        self.assertEqual(candidates,
                         sorted(candidates, key=lambda c: (c["path"], c["line"])),
                          msg="retired duplicates report sorted candidates")
        self.assertEqual({c["path"] for c in candidates},
                         {"dups/one.md", "dups/two.md"})

    def test_owner_without_id_doc_id_missing(self):
        # An element whose parent-chain root document carries NO @id.
        # Orchestrator fixture fix: SEC_C_ID is already claimed by OTHER_DOC's
        # Delta section; reusing it here produced duplicate live claims
        # (ID_UNRESOLVED is then the normative answer). Distinct unclaimed id:
        self.make_file("docs/plain.md", PLAIN_DOC + """
## Orphan Section
<!-- @id: E-V2C4F6H8KQ | @annotation: section under the id-less document -->

Orphan body.
""")
        proc = self.template_run("replace_body", "E-V2C4F6H8KQ")
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "DOC_ID_MISSING")
        self.assertIn("plain.md", env["error"]["message"].replace(os.sep, "/"))
        recovery = env["error"]["recovery"]
        self.assertEqual(list(recovery.keys()), ["next"],
                          msg="DOC_ID_MISSING recovery is single-key 'next'")
        self.assertIn("@id", recovery["next"])

    def test_traversal_and_foreign_root_are_out_of_corpus(self):
        for root in (self.ghost_root, os.path.join(self.root, "..", "elsewhere")):
            with self.subTest(root=os.path.basename(root)):
                proc = run_cli("intent-template", "--op", "replace_body",
                               "--target", SEC_A_ID, "--root", root,
                               "--corpus", CORPUS)
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "OUT_OF_CORPUS")
                self.assertNotIn("candidates", env["error"])
                self.assertEqual(env["corpus"]["root"], root)

    def test_index_stale_after_reindex_drift(self):
        built = run_cli("reindex", "--root", self.root, "--corpus", CORPUS)
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        self.make_file("docs/host.md", HOST_DOC + "\nDrift line appended post-cache.\n")
        env = self.refusal_shape(self.template_run("replace_body", SEC_A_ID))
        self.assertEqual(env["error"]["code"], "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())

    def test_broken_class_map_is_class_map_invalid_first_gate(self):
        env = self.refusal_shape(
            self.template_run("replace_body", SEC_A_ID, "--class-map", "badentry"))
        self.assertEqual(env["error"]["code"], "CLASS_MAP_INVALID")

    def test_malformed_id_precedes_scan_gate_on_ghost_root(self):
        # Orchestrator adjudication (contract conflict): the open_element /
        # resolve twins check ID_RE BEFORE scan_corpus (read.py), so a
        # malformed id pre-empts OUT_OF_CORPUS. Twin parity wins over the
        # target-task step listing; the refusal is the resolve twin verbatim.
        proc = run_cli("intent-template", "--op", "replace_body",
                       "--target", "E-ILL0000000", "--root", self.ghost_root,
                       "--corpus", CORPUS)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn("is not a valid D1-A id", env["error"]["message"])


# ---------------------------------------------------------------------------
# AC7: argparse usage errors
# ---------------------------------------------------------------------------


class TestAc7ArgparseUsage(S5Base):
    def _assert_usage_error(self, proc, must_mention: str):
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage:", proc.stderr)
        self.assertIn(must_mention, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "",
                          msg="no envelope on a usage error")

    def test_missing_op_flag_is_usage_error(self):
        proc = run_cli("intent-template", "--target", SEC_A_ID,
                       "--root", self.root, "--corpus", CORPUS)
        self._assert_usage_error(proc, "--op")

    def test_missing_target_flag_is_usage_error(self):
        proc = run_cli("intent-template", "--op", "replace_body",
                       "--root", self.root, "--corpus", CORPUS)
        self._assert_usage_error(proc, "--target")

    def test_bogus_op_value_is_choices_usage_error(self):
        proc = run_cli("intent-template", "--op", "bogus-kind",
                       "--target", SEC_A_ID, "--root", self.root,
                       "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2,
                          msg="--op rides argparse choices (mint --kind precedent)")
        self.assertIn("usage:", proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_lowercase_op_value_is_choices_usage_error(self):
        proc = run_cli("intent-template", "--op", "replace-body",
                       "--target", SEC_A_ID, "--root", self.root,
                       "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage:", proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")

    def test_unknown_command_remains_usage_error_at_baseline(self):
        # anchor: green at baseline — before the slice lands the subcommand
        # simply does not exist; after it lands this becomes invalid only if
        # someone renames the command (kept as an existence sentinel).
        proc = run_cli("intent-template", "--root", self.root,
                       "--corpus", CORPUS)
        self.assertEqual(proc.returncode, 2)


class TestAc9GreenAnchors(S5Base):
    """Baseline behaviors AC6/AC7 lean on — GREEN today by construction."""

    def test_list_fields_version_projection_is_green_at_baseline(self):
        # anchor: green at baseline — the AC4 twin's reference side. NOTE:
        # `list` echoes an ABSENT @version as null; the "0" normalization is
        # prepare/template behavior (write.py current_version rule).
        proc = run_cli("list", "--root", self.root, "--corpus", CORPUS,
                       "--fields", "id,version")
        env = self.expect_ok(proc)
        versions = {doc["id"]: doc["version"] for doc in env["documents"]}
        self.assertEqual(versions[HOST_DOC_ID], "3")
        self.assertIsNone(versions[OTHER_DOC_ID],
                          msg="list echoes absent @version as null; the "
                              "skeleton template normalizes it to '0'")

    def test_resolve_malformed_id_envelope_is_green_at_baseline(self):
        # anchor: green at baseline — the AC6 message-twin reference side.
        proc = run_cli("resolve", "--root", self.root, "--corpus", CORPUS,
                       "--id", "E-ILL0000000")
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")
        self.assertIn("is not a valid D1-A id", env["error"]["message"])
        self.assertNotIn("candidates", env["error"])

    def test_prepare_refuses_stale_precondition_on_drift_green_at_baseline(self):
        # anchor: green at baseline — the AC5 mechanism exists today; write.py
        # re-computes subtree_hash from source and refuses the drift.
        intent = {
            "intent_id": "INT-ANCHOR-01",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "3",
            "summary": "anchor probe",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": SEC_A_ID},
                "precondition_hash": "0" * 64,
                "rationale": "probe",
                "body": "new body",
                "annotation_reviewed": False,
            }],
        }
        proc = self.prepare_run(self.write_intent(intent, "anchor.json"))
        self.assertEqual(proc.returncode, 1)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION")

    def test_prepare_accepts_a_filled_handbuilt_intent_green_at_baseline(self):
        # anchor: green at baseline — proves the round-trip TARGET shape:
        # a hand-built skeleton-equivalent intent prepares ok, so the S5 reds
        # are caused solely by the missing template, never by prepare itself.
        intent = {
            "intent_id": "INT-ANCHOR-02",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "3",
            "summary": "anchor probe",
            "ops": [{
                "op": "mint",
                "target": {"parent_id": SEC_A_ID, "paragraph_ordinal": 0},
                "precondition_hash": self.independent_hash(SEC_A_ID, "docs/host.md"),
                "rationale": "probe",
                "label": "New Section",
                "annotation": "fresh",
                "body": "brand new body",
                "annotation_reviewed": True,
            }],
        }
        proc = self.prepare_run(self.write_intent(intent, "anchor2.json"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        report = env["report"]
        self.assertEqual(report["status"], "prepared")
        self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(env["changed_paths"], [])


# ---------------------------------------------------------------------------
# AC8: retired target lands on the terminal successor
# ---------------------------------------------------------------------------


class TestAc8RetiredTarget(S5Base):
    def test_retired_element_target_lands_on_terminal_successor(self):
        skel = self.template_skeleton("replace_body", RETIRED_EL_ID)
        target = skel["ops"][0]["target"]
        self.assertEqual(target["element_id"], SEC_B_ID,
                          msg="retired input lands on its terminal successor id")
        self.assertEqual(skel["ops"][0]["precondition_hash"],
                         self.independent_hash(SEC_B_ID, "docs/host.md"),
                          msg="hash of the TERMINAL element, not the dead one")

    def test_retired_parent_target_lands_on_terminal_successor(self):
        skel = self.template_skeleton("mint", RETIRED_EL_ID)
        target = skel["ops"][0]["target"]
        self.assertEqual(target["parent_id"], SEC_B_ID)
        self.assertNotIn("element_id", target)
        self.assertEqual(skel["ops"][0]["precondition_hash"],
                         self.independent_hash(SEC_B_ID, "docs/host.md"))

    def test_walk_stops_at_first_live_successor(self):
        # Orchestrator rewrite (mechanics proof): a claimant's own id is
        # always live in CorpusScan-built graphs, and walk_alias stops at the
        # FIRST live successor (aliases.py: never walks past a live element) —
        # a multi-hop chain is unreachable through real files (transitivity is
        # unit-tested in tests/test_aliases.py). This pins the real contract:
        # R is claimed by live S1; S1 itself retires into T; walking R lands
        # on S1, never past it onto T.
        self.make_file("alias/chain.md", """# Chain Host
<!-- @id: D-QM4W6T8YKB | @annotation: chain host -->

## Successor One
<!-- @id: E-RS5X7Z9AMC | @annotation: first hop | @replaces: E-T2W4X6Z8MD -->

First successor body.

## Successor Two
<!-- @id: E-VP6Y8A2CNE | @annotation: would-be second hop | @replaces: E-RS5X7Z9AMC -->

Second successor body.
""")
        skel = self.template_skeleton("delete", "E-T2W4X6Z8MD")
        self.assertEqual(skel["ops"][0]["target"]["element_id"], "E-RS5X7Z9AMC")
        self.assertEqual(skel["ops"][0]["precondition_hash"],
                         self.independent_hash("E-RS5X7Z9AMC", "alias/chain.md"))


# ---------------------------------------------------------------------------
# AC9: profile discovery + pretty delivery
# ---------------------------------------------------------------------------


class TestAc9ProfileAndPretty(S5Base):
    def test_runs_from_profile_discovery_without_root_corpus_flags(self):
        profile_dir = os.path.join(self._tmp.name, "workdir")
        prof_path = os.path.join(profile_dir, ".docassist", "profile.json")
        write(prof_path, json.dumps({"root": self.root, "corpus": CORPUS}))
        proc = run_cli("intent-template", "--op", "replace_body",
                       "--target", SEC_A_ID, cwd=profile_dir)
        env = self.expect_ok(proc)
        self.assertEqual(list(env.keys()), ["ok", "corpus", "intent", "index", "audit"])
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root},
                          msg="profile-supplied root/corpus ride the echo")
        self.assertEqual(env["intent"]["doc_id"], HOST_DOC_ID)

    def test_pretty_indents_default_is_compact_single_line(self):
        compact_proc = self.template_run("replace_body", SEC_A_ID)
        pretty_proc = self.template_run("replace_body", SEC_A_ID, "--pretty")
        # Red until the slice lands: BOTH runs must answer an ok envelope.
        compact_env = self.expect_ok(compact_proc)
        pretty_env = self.expect_ok(pretty_proc)
        compact = compact_proc.stdout.rstrip("\n")
        # Compact default: one line, tight separators.
        self.assertEqual(compact.count("\n"), 0,
                          msg="default delivery is ONE compact line")
        self.assertEqual(json.loads(compact), compact_env)
        self.assertNotIn('": ', compact, msg="compact uses tight separators")
        # Pretty delivery twin: indent=2 (json.dumps(indent=2) equality pins it).
        self.assertEqual(pretty_env, compact_env,
                          msg="--pretty is delivery-only: same payload")
        self.assertEqual(
            json.dumps(compact_env, indent=2, ensure_ascii=False) + "\n",
            pretty_proc.stdout,
            msg="--pretty delivers indent=2 serialization of the envelope")

    def test_refusal_payload_survives_pretty_untouched(self):
        compact = self.refusal_shape(self.template_run("replace_body", MISSING_ID))
        pretty_proc = self.template_run("replace_body", MISSING_ID, "--pretty")
        self.assertEqual(pretty_proc.returncode, 1, msg=pretty_proc.stderr)
        pretty_env = json.loads(pretty_proc.stdout)
        self.assertFalse(pretty_env["ok"])
        self.assertEqual(pretty_env, compact)


if __name__ == "__main__":
    unittest.main()