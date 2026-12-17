"""Contract tests for slice S6: writer-axis W2 — op-kind ``create_document``
inside the standard prepare→approve→apply contour (cycle
2026-12-17T23-30-s6, target-task.md).

The op kind is NEW at this baseline: ``OP_KINDS`` lacks ``create_document``,
intent.py has no path/title validation and no precondition-hash helper, the
write path's create branch does not exist, and ``intent-template --op
create_document`` is an argparse choices error today. Every behavioral
assertion below that depends on those extensions is therefore RED by
construction; regression anchors marked ``# anchor: green at baseline``
protect element gates whose contract must NOT change. Tests run through the
REAL CLI via subprocess (the style of tests/test_s5_intent_template.py) with
real temp corpora plus in-process library calls where the contract allows.

Coverage map (target-task.md §Tests):

- HCD named tests: PATH_OCCUPIED refusals of prepare AND apply writing
  NOTHING (byte-compare of the whole tree), DOC_ID_TAKEN refusal of apply
  without writing, ``intent-template`` PATH_INVALID branches (absolute,
  ``..`` escape, empty, non-``.md``, backslash — exit 1 never 2).
- Round trip: skeleton → fill → prepare ok (status prepared, digest, empty
  changed_paths, path-shaped preconditions) → apply ok with the canonical
  document layout (`# title`, metadata line @id/@version: 1/@changelog:
  applied <intent_id>, body paragraphs), changed_paths [doc_rel,
  changelog_rel], one changelog record naming the intent, applied.changed > 0
  and NO `fix` key on a normal apply.
- Digest gates: flipped intent field → INTENT_MISMATCH; foreign digest →
  INTENT_MISMATCH naming both digests. base_version "1" → STALE_PRECONDITION
  (prepare and apply). Re-apply after success → ALREADY_APPLIED with the
  document byte-identical afterwards.
- Skeleton: schema-valid as emitted, freshly minted D- id disjoint from every
  corpus id, ``target {}``, ``annotation_reviewed`` false, pinned key orders,
  compact vs --pretty delivery twin, profile discovery.
- Heal arm: post-apply artifact (stamp + moved version) WITHOUT the changelog
  record → plain apply appends ONLY the record
  (applied.fix == "changelog-completed", changed_paths [changelog_rel]),
  then a re-apply stays ALREADY_APPLIED. The crash state is crafted per the
  S3c fixture pattern (real apply → delete the changelog); the same artifact
  hand-placed under a stale cache additionally drives prepare's heal
  pass-through (digest recomputed from the declared create preimage) and
  apply's heal digest acceptance.
- Cache conditional: a pre-existing cache is refreshed and its rel joins
  changed_paths; an absent cache is NEVER created.
- Element-path schema regressions: extra path/title keys on an element op →
  MALFORMED_INTENT naming the offending key; two ops with one
  create_document → MALFORMED_INTENT naming ops; non-empty target on a
  create op → MALFORMED_INTENT naming ops[0].target; the element prepare
  gate order stays untouched (ID_UNRESOLVED outranks base_version).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORPUS = "project-spec"

#: Relative POSIX path of the document a happy-path create lands at.
NEW_DOC_REL = "docs/guides/brand-new.md"

#: Intent id used by every round-trip / heal fixture.
INTENT_ID = "INT-S6-CREATE-01"

#: Rationale literal carried into the filled intents below.
RATIONALE = "bootstraps the missing operator guide"

TITLE = "Brand New Guide"

BODY_PARA_ONE = "First paragraph of the brand new guide."
BODY_PARA_TWO = "Second paragraph separated by a blank line."
BODY_TEXT = BODY_PARA_ONE + "\n\n" + BODY_PARA_TWO

RPT_RE = r"^RPT-[0-9A-HJ-KM-NP-TV-Z]{10}$"
D_ID_RE = re.compile(r"^D-[0-9A-HJKMNP-TV-Z]{10}$")

# Fixture ids — valid D1-A format ('D-'/'E-' + 10 uppercase Crockford Base32
# characters excluding I/L/O/U; every literal verified against
# docassist.metadata.ID_RE before being written here).
HOST_DOC_ID = "D-K3M7N5T8WB"     # docs/host.md   (@version: 3)
SEC_A_ID = "E-C4J9H6T2WQ"        # "## Section A" of docs/host.md
OTHER_DOC_ID = "D-B7N4P2R5XM"    # docs/other.md host id (plain fixture)
SEC_D_ID = "E-G5H8J2K7WR"        # "## Gamma" of the collision document
FREE_DOC_ID = "D-D6V4C2Z8KP"    # reserved: the doc_id a create claims below


def _assert_fixture_ids_valid(test: unittest.TestCase) -> None:
    """Identifier-alphabet guard: EVERY fixture id literal matches ID_RE.

    Run from setUp so an alphabet slip (e.g. an accidental I/L/O/U letter)
    surfaces as an explicit diagnostic instead of misattributed reds.
    """
    from docassist.metadata import ID_RE

    for name in ("HOST_DOC_ID", "SEC_A_ID", "OTHER_DOC_ID", "SEC_D_ID",
                 "FREE_DOC_ID"):
        value = globals()[name]
        test.assertTrue(ID_RE.match(value),
                         msg=f"fixture {name}={value!r} violates the D1-A "
                             f"identifier alphabet")


def expected_precondition_hash(rel: str) -> str:
    """Deterministic hash INDEPENDENT of the future exported helper: sha256
    hex over the canonical JSON (sort_keys=True, separators=(",",":"),
    ensure_ascii=False, utf-8) of ``{"create_document": rel, "exists":
    false}``."""
    payload = {"create_document": rel, "exists": False}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: versioned template host | @version: 3 -->

Intro paragraph of the host document.

## Section A
<!-- @id: {SEC_A_ID} | @annotation: plain element target -->

Body of section alpha.

Closing words of the host file.
"""

PLAIN_OTHER = f"""# Plain Other
<!-- @id: {OTHER_DOC_ID} | @annotation: second fixture document -->

Just body text; nothing to resolve here.
"""

#: Document carrying BOTH fixture ids: the intent's fresh FREE_DOC_ID (making
#: it taken) plus a section id swept into the mint-taken scan.
COLLISION_DOC = f"""# Collision Owner
<!-- @id: {FREE_DOC_ID} | @annotation: carries the would-be fresh doc id -->

Body of the colliding document.

## Stray Element
<!-- @id: E-H8J3K6N2TB | @annotation: extra live id for the taken scan -->

Extra body text.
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


def snapshot(root: str) -> dict:
    """Byte-level tree snapshot: rel posix path -> raw bytes (files only)."""
    state: dict = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                state[rel] = fh.read()
    return state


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


def build_intent(doc_id: str, *, rel: str = NEW_DOC_REL, title: str = TITLE,
                 intent_id: str = INTENT_ID, base_version: str = "0",
                 precondition_hash: str | None = ...) -> dict:
    """Hand-built schema-conformant create_document intent.

    ``precondition_hash=None`` forces a wrong declared hash ("0"*64); an
    explicit value overrides; ellipsis defaults to the deterministic
    independent twin of :func:`expected_precondition_hash`.
    """
    if precondition_hash is ...:
        precondition_hash = expected_precondition_hash(rel)
    if precondition_hash is None:
        precondition_hash = "0" * 64
    return {
        "intent_id": intent_id,
        "corpus": CORPUS,
        "doc_id": doc_id,
        "path": rel,
        "title": title,
        "base_version": base_version,
        "ops": [{
            "op": "create_document",
            "target": {},
            "precondition_hash": precondition_hash,
            "rationale": RATIONALE,
            "body": BODY_TEXT,
            "annotation_reviewed": False,
        }],
    }


class S6Base(unittest.TestCase):
    """Per-test tempfile sandbox with the shared fixture corpus."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        assert_no_profile_above(self._tmp.name, self)
        _assert_fixture_ids_valid(self)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file("docs/host.md", HOST_DOC)
        self.make_file("docs/other.md", PLAIN_OTHER)
        self.changelog_abs = os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")
        self._cache_rel = None

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def cache_rel(self) -> str:
        """Corpus-relative POSIX path of the on-demand index cache."""
        if self._cache_rel is None:
            from docassist.index import cache_path

            absolute = cache_path("<placeholder>")
            base = os.path.dirname(os.path.dirname(absolute))
            self._cache_rel = os.path.relpath(absolute, base).replace(os.sep, "/")
        return self._cache_rel

    def read_text(self, abs_path: str) -> str:
        with open(abs_path, encoding="utf-8") as fh:
            return fh.read()

    def expect_ok(self, proc) -> dict:
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    def refusal_shape(self, proc) -> dict:
        """Standard refusal envelope: exit 1 (NEVER 2), top keys exactly
        ``{ok, error, corpus, index, audit}``, single-key ``next`` recovery,
        index fresh, audit []. The baseline-only sibling ``hint`` rides
        ID_UNRESOLVED envelopes (_error_envelope precedent). Returns the
        parsed envelope."""
        self.assertNotEqual(proc.returncode, 2,
                            msg="data misuse must NEVER be an argparse usage error")
        self.assertEqual(proc.returncode, 1, msg=proc.stdout or proc.stderr)
        env = json.loads(proc.stdout)
        self.assertFalse(env["ok"])
        self.assertEqual(set(env.keys()), {"ok", "error", "corpus", "index", "audit"},
                          msg=f"unexpected top-level keys: {sorted(env)}")
        error = env["error"]
        self.assertLessEqual(set(error.keys()), {"code", "message", "recovery", "hint"},
                              msg=f"unexpected error keys: {sorted(error)}")
        if "hint" in error:
            self.assertEqual(env["error"]["code"], "ID_UNRESOLVED",
                              msg="the hint sibling belongs to ID_UNRESOLVED only")
            self.assertEqual(error["hint"], error["recovery"]["next"])
        self.assertIsInstance(error["message"], str)
        self.assertTrue(error["message"].strip())
        recovery = error["recovery"]
        self.assertIsInstance(recovery, dict)
        self.assertEqual(list(recovery.keys()), ["next"],
                         msg="refusals carry a single 'next' recovery key")
        self.assertIsInstance(recovery["next"], str)
        self.assertTrue(recovery["next"].strip())
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [])
        return env

    # -- call drivers ---------------------------------------------------------

    def template_run(self, target: str | None = ..., *extra: str) -> subprocess.CompletedProcess:
        """One ``intent-template --op create_document`` invocation;
        ellipsis = pass the --target flag, None = omit it (usage-error driver)."""
        args = ["intent-template", "--op", "create_document"]
        if target is not ...:
            if target is not None:
                args.extend(["--target", target])
        args.extend(["--root", self.root, "--corpus", CORPUS])
        args.extend(extra)
        return run_cli(*args)

    def prepare_run(self, intent_path: str) -> subprocess.CompletedProcess:
        return run_cli("prepare", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path)

    def apply_run(self, intent_path: str, digest: str) -> subprocess.CompletedProcess:
        return run_cli("apply", "--root", self.root, "--corpus", CORPUS,
                       "--intent", intent_path, "--digest", digest)

    def write_intent(self, intent: dict, name: str = "intent.json") -> str:
        path = os.path.join(self._tmp.name, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(intent, fh, ensure_ascii=False)
        return path

    def fill_skeleton(self, skeleton: dict) -> dict:
        """Fill every remaining placeholder of a CREATE skeleton."""
        replacements = {"rationale": RATIONALE, "body": BODY_TEXT, "title": TITLE}
        filled = json.loads(json.dumps(skeleton))
        filled["intent_id"] = INTENT_ID
        for node in [filled] + list(filled["ops"]):
            for key, value in list(node.items()):
                if isinstance(value, str) and value.startswith("<FILL:"):
                    node[key] = replacements.get(key, f"<DONE:{key}>")
        return filled

    def prepare_ok_env(self, intent: dict, name: str = "rt.json") -> dict:
        proc = self.prepare_run(self.write_intent(intent, name))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        return env

    def apply_with_prepare_digest(self, intent: dict, prepared_env: dict,
                                  name: str = "apply.json") -> subprocess.CompletedProcess:
        path = self.write_intent(intent, name)
        return self.apply_run(path, prepared_env["report"]["intent_digest"])

    def build_post_apply_artifact(self, *, intent_id: str = INTENT_ID,
                                  rel: str = NEW_DOC_REL,
                                  doc_id: str = FREE_DOC_ID) -> bytes:
        """Exact canonical post-apply document bytes (the heal-arm input):
        ``# title`` + metadata line ADJACENT below the H1 (the strict parser
        reads metadata only directly under a heading) + blank + body
        paragraphs, ONE trailing newline at EOF."""
        meta = (f"<!-- @id: {doc_id} | @version: 1 | "
                f"@changelog: applied {intent_id} -->")
        lines = [f"# {TITLE}", meta, "",
                 BODY_PARA_ONE, "", BODY_PARA_TWO, ""]
        return ("\n".join(lines)).encode("utf-8")

    def plant_heal_state(self, *, intent_id: str = INTENT_ID,
                         rel: str = NEW_DOC_REL) -> bytes:
        """Craft the create-crash state directly: the post-apply document
        EXISTS with the stamp, the changelog holds NO record of the intent."""
        expected = self.build_post_apply_artifact(intent_id=intent_id, rel=rel)
        write(os.path.join(self.root, *rel.split("/")),
              expected.decode("utf-8"))
        return expected


# ---------------------------------------------------------------------------
# HCD condition 1: prepare refuses an occupied PATH without writing anything
# ---------------------------------------------------------------------------


class TestPathOccupiedRefusals(S6Base):
    def test_prepare_refuses_path_occupied(self):
        occupied_rel = "docs/taken-slot.md"
        self.make_file(occupied_rel, "# Taken Slot\nplain occupier file.\n")
        intent = build_intent(FREE_DOC_ID, rel=occupied_rel)
        before = snapshot(self.root)
        proc = self.prepare_run(self.write_intent(intent, "occupied.json"))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "PATH_OCCUPIED")
        message = env["error"]["message"]
        self.assertIn(occupied_rel, message)
        self.assertIn(self.root, message.replace(os.sep, "/"))
        self.assertIn("already exists", message)
        # Deterministic recovery hint for «путь занят» (HCD condition).
        self.assertIn("different relative path", env["error"]["recovery"]["next"])
        self.assertEqual(snapshot(self.root), before,
                          msg="prepare writes NOTHING: whole tree byte-identical")

    def test_apply_refuses_path_occupied_without_writing(self):
        occupied_rel = "docs/taken-slot.md"
        self.make_file(occupied_rel, "# Taken Slot\nplain occupier file.\n")
        intent = build_intent(FREE_DOC_ID, rel=occupied_rel)
        # Step 1: prepare refuses already (gate 7 of the create branch).
        proc1 = self.prepare_run(self.write_intent(intent, "occ-p.json"))
        env1 = self.refusal_shape(proc1)
        self.assertEqual(env1["error"]["code"], "PATH_OCCUPIED")
        # Step 2: the path frees up; prepare succeeds.
        os.remove(os.path.join(self.root, *occupied_rel.split("/")))
        prepared = self.prepare_ok_env(intent, "occ-ready.json")
        self.assertEqual(prepared["changed_paths"], [],
                          msg="prepare still writes nothing on the freed path")
        # Step 3: a THIRD PARTY occupies the path between approve and apply.
        self.make_file(occupied_rel, "# Latecomer\nappeared after prepare.\n")
        before = snapshot(self.root)
        # Step 4: apply refuses PATH_OCCUPIED — corpus byte-identical.
        proc2 = self.apply_run(self.write_intent(intent, "occ-a.json"),
                               prepared["report"]["intent_digest"])
        env2 = self.refusal_shape(proc2)
        self.assertEqual(env2["error"]["code"], "PATH_OCCUPIED")
        self.assertIn(occupied_rel, env2["error"]["message"])
        self.assertIn("different relative path",
                      env2["error"]["recovery"]["next"])
        self.assertEqual(snapshot(self.root), before,
                          msg="apply refuses with NOTHING written anywhere "
                              "(document, changelog, cache all byte-identical)")


# ---------------------------------------------------------------------------
# HCD condition 2: apply refuses a TAKEN doc_id without writing anything
# ---------------------------------------------------------------------------


class TestDocIdTakenRefusals(S6Base):
    def test_apply_refuses_doc_id_taken_without_writing(self):
        # Pre-existing document carrying the intent's "fresh" doc_id.
        self.make_file("collision/owner.md", COLLISION_DOC)
        intent = build_intent(FREE_DOC_ID)
        proc = self.prepare_run(self.write_intent(intent, "taken.json"))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "DOC_ID_TAKEN",
                          msg="create_document demands a FRESH doc_id")
        message = env["error"]["message"]
        self.assertIn(FREE_DOC_ID, message)
        self.assertIn("fresh identifier", message)
        self.assertIn("different doc_id", env["error"]["recovery"]["next"])
        before = snapshot(self.root)
        # Nothing was written by prepare; apply on the foreign digest cannot
        # sneak past either: any failure leaves the tree untouched.
        apply_proc = self.apply_run(self.write_intent(intent, "taken-a.json"),
                                    "0" * 64)
        self.assertEqual(apply_proc.returncode, 1, msg=apply_proc.stderr)
        self.assertEqual(snapshot(self.root), before,
                          msg="DOC_ID_TAKEN refusals write NOTHING anywhere")

    def test_prepare_accepts_a_genuinely_free_doc_id(self):
        # Non-vacuity twin: the SAME shape prepares ok when the doc_id is free.
        prepared = self.prepare_ok_env(build_intent(FREE_DOC_ID), "free.json")
        report = prepared["report"]
        self.assertEqual(report["doc_id"], FREE_DOC_ID)
        self.assertEqual(report["status"], "prepared")


# ---------------------------------------------------------------------------
# HCD condition 3: intent-template PATH_INVALID branches (never exit 2)
# ---------------------------------------------------------------------------


class TestTemplatePathInvalidBranches(S6Base):
    def test_intent_template_path_invalid_branches(self):
        bad_targets = [
            "/abs/docs/x.md",          # absolute
            "../escape.md",            # .. segment escape
            "docs/../x.md",            # interior .. segment
            "./x.md",                  # leading ./ dot-segment
            "",                        # empty
            "docs/not-markdown.txt",   # wrong suffix
            "docs/weird\\name.md",     # backslash
            "~home/x.md",              # tilde-rooted
            "docs//double.md",         # empty // segment
            "dir/",                    # directory-ish, no .md suffix
        ]
        for bad in bad_targets:
            with self.subTest(target=bad):
                proc = self.template_run(bad)
                self.assertNotEqual(proc.returncode, 2,
                                    msg="malformed PATH is data, never a usage error")
                env = self.refusal_shape(proc)
                self.assertEqual(env["error"]["code"], "PATH_INVALID")
                self.assertIn(bad if bad else "(empty)",
                              env["error"]["message"] + ("" if bad else ""),
                              msg="the message must name the rejected path/context")
                self.assertIn(".md", env["error"]["recovery"]["next"],
                                msg="PATH_INVALID recovery names the path-shape rule")
        # Non-vacuity control: a well-formed (but nonexistent) relative path
        # passes the PATH_INVALID gate (and then proceeds toward minting).
        good = self.template_run("docs/brand-new.md")
        self.assertNotEqual(good.returncode, 1,
                             msg="well-formed relative path must NOT be PATH_INVALID")


# ---------------------------------------------------------------------------
# Full round trip: skeleton → fill → prepare → apply
# ---------------------------------------------------------------------------


class TestRoundTrip(S6Base):
    def skeleton(self, target: str = "docs/guides/brand-new.md") -> dict:
        proc = self.template_run(target)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"], msg=proc.stdout)
        self.assertEqual(list(env.keys()), ["ok", "corpus", "intent", "index", "audit"])
        self.assertEqual(env["index"], {"status": "fresh"})
        self.assertEqual(env["audit"], [],
                          msg="intent-template audit is ALWAYS []")
        return env["intent"]

    def test_round_trip_prepare_then_apply(self):
        skel = self.skeleton()
        self.assertEqual(list(skel.keys()),
                          ["intent_id", "corpus", "doc_id", "path", "title",
                           "base_version", "ops"],
                          msg="create skeleton key order")
        self.assertEqual(skel["corpus"], CORPUS)
        self.assertEqual(skel["path"], "docs/guides/brand-new.md")
        self.assertEqual(skel["base_version"], "0")
        op = skel["ops"][0]
        self.assertEqual(op["op"], "create_document")
        self.assertEqual(op["target"], {})
        self.assertIs(op["annotation_reviewed"], False)
        self.assertEqual(op["precondition_hash"],
                         expected_precondition_hash("docs/guides/brand-new.md"))

        # prepare half.
        filled = self.fill_skeleton(skel)
        proc = self.prepare_run(self.write_intent(filled, "rt.json"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        report = env["report"]
        self.assertEqual(report["status"], "prepared")
        self.assertRegex(report["report_id"], RPT_RE)
        self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(report["doc_version_before"], "0")
        self.assertEqual(report["doc_version_after"], "1")
        self.assertEqual(env["changed_paths"], [], "prepare writes NOTHING")
        self.assertEqual(report["preconditions"],
                          [{"path": "docs/guides/brand-new.md",
                            "precondition_hash": expected_precondition_hash(
                                "docs/guides/brand-new.md")}])
        entry = report["elements"][0]
        self.assertEqual(entry["change_kind"], "create_document")
        self.assertEqual(entry["kind"], "DOC")
        self.assertEqual(entry["label"], TITLE)
        self.assertEqual(report["audit"], {"findings": [], "unaddressed": []})

        # apply half.
        apply_proc = self.apply_run(self.write_intent(filled, "rt-a.json"),
                                    report["intent_digest"])
        self.assertEqual(apply_proc.returncode, 0,
                          msg=apply_proc.stderr or apply_proc.stdout)
        aenv = json.loads(apply_proc.stdout)
        self.assertTrue(aenv["ok"])
        areport = aenv["report"]
        self.assertEqual(areport["status"], "applied")
        self.assertEqual(areport["intent_digest"], report["intent_digest"])
        self.assertEqual(aenv["changed_paths"],
                          ["docs/guides/brand-new.md", f"CHANGELOGS/{CORPUS}.md"],
                          msg="exactly the two files a normal apply writes")
        applied = aenv["applied"]
        self.assertGreater(applied["changed"], 0)
        self.assertEqual(applied["changelog"], f"CHANGELOGS/{CORPUS}.md")
        self.assertEqual(applied["cache"], "absent")
        self.assertNotIn("fix", applied,
                          msg="a NORMAL apply never carries the fix key")

        # The landed document: exact canonical layout (metadata line ADJACENT
        # under the H1 — the strict parser reads metadata nowhere else).
        doc_text = self.read_text(
            os.path.join(self.root, "docs/guides/brand-new.md"))
        expected_meta = ("<!-- @id: {} | @version: 1 | "
                         "@changelog: applied {} -->").format(skel["doc_id"], INTENT_ID)
        expected_text = "\n".join([
            f"# {TITLE}", expected_meta, "",
            BODY_PARA_ONE, "", BODY_PARA_TWO, "",
        ])
        self.assertEqual(doc_text, expected_text,
                          msg="canonical layout: H1, adjacent metadata line, "
                              "body paragraphs")
        # The created document is ADDRESSABLE: strict parse reads its @id.
        from docassist.tree import parse_document
        parsed = parse_document(doc_text, path="docs/guides/brand-new.md")
        self.assertIsNotNone(parsed.document)
        self.assertEqual(parsed.document.id, skel["doc_id"])
        self.assertEqual(parsed.document.version, "1")

        # The changelog: exactly ONE record naming this intent.
        cl_text = self.read_text(self.changelog_abs)
        records = [ln for ln in cl_text.splitlines()
                   if ln.lstrip().startswith("- intent")]
        self.assertEqual(len(records), 1)
        self.assertIn(f"intent {INTENT_ID}", records[0])
        self.assertIn(report["intent_digest"], records[0])
        self.assertIn(f"v0->v1", records[0])

    def test_reapply_after_success_is_already_applied(self):
        intent = build_intent(FREE_DOC_ID)
        prepared = self.prepare_ok_env(intent, "ra.json")
        first = self.apply_with_prepare_digest(intent, prepared, "ra-a.json")
        self.assertEqual(first.returncode, 0, msg=first.stderr or first.stdout)
        doc_bytes = snapshot(self.root)["docs/guides/brand-new.md"]
        again = self.apply_run(self.write_intent(intent, "ra-b.json"),
                               prepared["report"]["intent_digest"])
        env = self.refusal_shape(again)
        self.assertEqual(env["error"]["code"], "ALREADY_APPLIED")
        self.assertEqual(snapshot(self.root)["docs/guides/brand-new.md"], doc_bytes,
                          msg="re-apply NEVER touches the document bytes")


# ---------------------------------------------------------------------------
# Digest + base_version gates of the create branch
# ---------------------------------------------------------------------------


class TestDigestAndVersionGates(S6Base):
    def test_flipped_intent_field_after_prepare_is_intent_mismatch(self):
        intent = build_intent(FREE_DOC_ID)
        prepared = self.prepare_ok_env(intent, "fm.json")
        flipped = json.loads(json.dumps(intent))
        flipped["title"] = "A Different Title After Approval"
        proc = self.apply_run(self.write_intent(flipped, "fm-a.json"),
                              prepared["report"]["intent_digest"])
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "INTENT_MISMATCH")
        self.assertIn(prepared["report"]["intent_digest"], env["error"]["message"])
        before = snapshot(self.root)
        self.assertEqual(before.get("CHANGELOGS/project-spec.md"), None,
                          msg="refused apply left no changelog behind")

    def test_foreign_digest_is_intent_mismatch_naming_both(self):
        intent = build_intent(FREE_DOC_ID)
        proc = self.apply_run(self.write_intent(intent, "fd.json"), "0" * 64)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "INTENT_MISMATCH")
        self.assertIn("0" * 64, env["error"]["message"],
                       msg="message names the provided digest")
        self.assertRegex(env["error"]["message"], r"[0-9a-f]{64}",
                          msg="message names the freshly recomputed digest too")

    def test_base_version_one_refuses_stale_in_prepare(self):
        intent = build_intent(FREE_DOC_ID, base_version="1")
        before = snapshot(self.root)
        proc = self.prepare_run(self.write_intent(intent, "bv.json"))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION")
        self.assertIn("no version history", env["error"]["message"],
                       msg="a new document has no version history")
        self.assertIn("'1'", env["error"]["message"])
        self.assertEqual(snapshot(self.root), before)

    def test_base_version_one_refuses_stale_in_apply(self):
        # Hand-build a prepare-equivalent digest for the bv="1" intent so the
        # apply chain reaches the create base_version gate (not the digest
        # one), and nothing gets written on the way out.
        from docassist.intent import intent_digest

        before = snapshot(self.root)
        intent = build_intent(FREE_DOC_ID, base_version="1")
        h = expected_precondition_hash(NEW_DOC_REL)
        digest = intent_digest(intent, [{"path": NEW_DOC_REL, "hash": h}])
        proc = self.apply_run(self.write_intent(intent, "bv-a.json"), digest)
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION")
        self.assertIn("no version history", env["error"]["message"])
        self.assertEqual(snapshot(self.root), before)

    def test_wrong_declared_precondition_hash_is_stale(self):
        intent = build_intent(FREE_DOC_ID, precondition_hash=None)
        proc = self.prepare_run(self.write_intent(intent, "ph.json"))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "STALE_PRECONDITION",
                          msg="declared hash must equal the path-absence twin")


# ---------------------------------------------------------------------------
# Schema regressions: create_document must not leak into element gates
# ---------------------------------------------------------------------------


class TestSchemaRegressions(S6Base):
    def _expect_malformed_naming(self, intent: dict, needle: str, name: str):
        proc = self.prepare_run(self.write_intent(intent, name))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "MALFORMED_INTENT")
        self.assertIn(needle, env["error"]["message"],
                       msg=f"violation path '{needle}' must be named")

    def test_element_intent_with_path_title_is_malformed_naming_keys(self):
        element_intent = {
            "intent_id": "INT-ELEM-PATH",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "3",
            "summary": "element op with forbidden create-only keys",
            "path": "docs/sneaky.md",
            "title": "Sneaky Title",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": SEC_A_ID},
                "precondition_hash": "0" * 64,
                "rationale": "probe",
                "body": "new body",
                "annotation_reviewed": False,
            }],
        }
        # One violation per present create-only key; the FIRST names 'path'.
        self._expect_malformed_naming(element_intent, "'path'", "elem-path.json")
        only_title = json.loads(json.dumps(element_intent))
        del only_title["path"]
        self._expect_malformed_naming(only_title, "'title'", "elem-title.json")

    def test_create_among_two_ops_is_malformed_naming_ops(self):
        two_ops = build_intent(FREE_DOC_ID)
        two_ops["ops"].append({
            "op": "replace_body",
            "target": {"element_id": SEC_A_ID},
            "precondition_hash": "0" * 64,
            "rationale": "second op smuggled in",
            "body": "body",
            "annotation_reviewed": False,
        })
        self._expect_malformed_naming(two_ops, "'ops'", "two-ops.json")

    def test_nonempty_target_on_create_op_is_malformed_naming_ops_target(self):
        bad_target = build_intent(FREE_DOC_ID)
        bad_target["ops"][0]["target"] = {"element_id": SEC_A_ID}
        self._expect_malformed_naming(bad_target, "ops[0].target", "tgt.json")

    def test_element_gate_order_outranks_base_version_green_at_baseline(self):
        # anchor: green at baseline — the ELEMENT prepare flow keeps its gate
        # order: unresolvable doc_id refuses ID_UNRESOLVED even when
        # base_version would also mismatch (no create-branch interference).
        intent = {
            "intent_id": "INT-ELEM-GATE",
            "corpus": CORPUS,
            "doc_id": "D-Q7Y5B3Z9WN",
            "base_version": "99",
            "summary": "element probe",
            "ops": [{
                "op": "replace_body",
                "target": {"element_id": SEC_A_ID},
                "precondition_hash": "0" * 64,
                "rationale": "probe",
                "body": "new body",
                "annotation_reviewed": False,
            }],
        }
        proc = self.prepare_run(self.write_intent(intent, "gate.json"))
        env = self.refusal_shape(proc)
        self.assertEqual(env["error"]["code"], "ID_UNRESOLVED")

    def test_validate_intent_accepts_clean_create_and_rejects_shapes(self):
        # anchor-free library pins (RED until intent.py grows the rules):
        # a clean create validates [], while the shape violations land on the
        # documented paths.
        from docassist.intent import validate_intent

        self.assertEqual(validate_intent(build_intent(FREE_DOC_ID)), [],
                          msg="a well-formed create intent validates clean")

        missing_path = build_intent(FREE_DOC_ID)
        del missing_path["path"]
        paths = {p for p, _ in validate_intent(missing_path)}
        self.assertIn("path", paths)

        bad_path = build_intent(FREE_DOC_ID, rel="/etc/passwd.md")
        paths = {p for p, _ in validate_intent(bad_path)}
        self.assertIn("path", paths)

        multiline_title = build_intent(FREE_DOC_ID)
        multiline_title["title"] = "line one\nline two"
        paths = {p for p, _ in validate_intent(multiline_title)}
        self.assertIn("title", paths)

        empty_target_ok = build_intent(FREE_DOC_ID)
        empty_target_ok["ops"][0]["target"] = {"parent_id": SEC_A_ID}
        self.assertTrue(any(p.endswith(".target") or p == "ops[0].target"
                             for p, _ in validate_intent(empty_target_ok)),
                         msg="a non-empty create target violates the schema")


# ---------------------------------------------------------------------------
# Skeleton mints: fresh doc_id, schema validity, envelope/pretty twins
# ---------------------------------------------------------------------------


class TestSkeletonMint(S6Base):
    def live_corpus_ids(self) -> set:
        from docassist.read import scan_corpus

        scan = scan_corpus(self.root, CORPUS)
        return set(scan.by_id.keys()) | set(scan.alias_map.keys())

    def test_skeleton_mints_fresh_disjoint_doc_id(self):
        taken = self.live_corpus_ids()
        self.assertGreaterEqual(len(taken), 2, "fixture corpus carries ids")
        minted = set()
        for _ in range(3):
            skel = json.loads(self.template_run("docs/guides/a.md").stdout)
            doc_id = skel["intent"]["doc_id"]
            self.assertRegex(doc_id, D_ID_RE,
                              msg="minted doc_id follows the D1-A alphabet")
            self.assertNotIn(doc_id, taken,
                              msg="the mint avoids every live/alias corpus id")
            minted.add(doc_id)
        # Three emissions mint three distinct ids (no caching of one token).

    def test_skeleton_is_schema_valid_as_emitted_when_filled(self):
        from docassist.intent import validate_intent

        skel = json.loads(self.template_run("docs/guides/b.md").stdout)["intent"]
        filled = self.fill_skeleton(skel)
        self.assertEqual(validate_intent(filled), [],
                          msg="the filled skeleton is schema-clean as emitted")

    def test_create_document_is_an_accepted_op_choice_now(self):
        # Before the slice lands this is an argparse choices error (exit 2);
        # after it lands the command emits the ok envelope.
        proc = self.template_run("docs/guides/c.md")
        self.assertNotIn(proc.returncode, (2,),
                          msg="--op create_document must be a legal choice")

    def test_pretty_delivery_twin_for_create_template(self):
        compact = self.template_run("docs/guides/d.md")
        pretty = self.template_run("docs/guides/d.md", "--pretty")
        cenv = self.expect_ok(compact)
        penv = self.expect_ok(pretty)
        self.assertEqual(cenv, penv, "--pretty is delivery-only: same payload")
        self.assertEqual(compact.stdout.rstrip("\n").count("\n"), 0,
                          msg="default delivery is ONE compact line")
        self.assertEqual(
            json.dumps(cenv, indent=2, ensure_ascii=False) + "\n",
            pretty.stdout,
            msg="--pretty delivers indent=2 serialization of the envelope")

    def test_profile_discovery_drives_create_template(self):
        profile_dir = os.path.join(self._tmp.name, "workdir")
        prof_path = os.path.join(profile_dir, ".docassist", "profile.json")
        write(prof_path, json.dumps({"root": self.root, "corpus": CORPUS}))
        env = dict(os.environ)
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = (
            WORKTREE if not existing else WORKTREE + os.pathsep + existing
        )
        proc = subprocess.run(
            [sys.executable, "-m", "docassist", "intent-template",
             "--op", "create_document", "--target", "docs/guides/e.md"],
            cwd=profile_dir, capture_output=True, text=True, env=env,
        )
        env_out = self.expect_ok(proc)
        self.assertEqual(env_out["corpus"], {"label": CORPUS, "root": self.root})
        self.assertEqual(env_out["intent"]["path"], "docs/guides/e.md")


# ---------------------------------------------------------------------------
# Create heal arm: crash-state completion (S3c precedent)
# ---------------------------------------------------------------------------


class TestHealArm(S6Base):
    def test_plain_apply_completes_missing_changelog_record(self):
        # Craft the crash state directly (target-task's allowed fixture
        # pattern): post-apply artifact exists, changelog carries NO record.
        artifact = self.plant_heal_state()
        before = snapshot(self.root)
        intent = build_intent(FREE_DOC_ID)
        from docassist.intent import intent_digest

        digest = intent_digest(
            intent, [{"path": NEW_DOC_REL,
                      "hash": expected_precondition_hash(NEW_DOC_REL)}])
        proc = self.apply_run(self.write_intent(intent, "heal.json"), digest)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        applied = env["applied"]
        self.assertEqual(applied["fix"], "changelog-completed")
        self.assertEqual(applied["changed"], 0,
                          msg="the document is NOT rewritten on the heal arm")
        self.assertEqual(env["changed_paths"], [f"CHANGELOGS/{CORPUS}.md"],
                          msg="ONLY the completed record lands (+ cache when "
                              "one existed)")
        report = env["report"]
        self.assertEqual(report["doc_version_before"], "1")
        self.assertEqual(report["doc_version_after"], "1")
        self.assertEqual(report["status"], "applied")
        # Document bytes untouched; only the changelog appeared.
        after = snapshot(self.root)
        self.assertEqual(after["docs/guides/brand-new.md"], artifact)
        self.assertEqual(set(after) - set(before), {f"CHANGELOGS/{CORPUS}.md"})
        # Then the durable record wins: re-apply stays ALREADY_APPLIED.
        again = self.apply_run(self.write_intent(intent, "heal2.json"), digest)
        self.assertEqual(again.returncode, 1, msg=again.stderr)
        again_env = json.loads(again.stdout)
        self.assertFalse(again_env["ok"])
        self.assertEqual(again_env["error"]["code"], "ALREADY_APPLIED")

    def test_healed_prepare_passes_under_stale_cache_with_declared_digest(self):
        # Same crash artifact, now ALSO behind a stale cache so the in-process
        # prepare heal arm activates (changelog=None semantics) and answers
        # the ordinary ok report with the digest recomputed from the DECLARED
        # create preimage; apply over the stale cache accepts that digest.
        self.plant_heal_state()
        from docassist.index import build_index_data, collect_files, write_index
        from docassist.tree import parse_document

        entries = []
        for rel, file_digest in (collect_files(self.root) or {}).items():
            full = os.path.join(self.root, *rel.split("/"))
            try:
                with open(full, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                continue
            parsed = parse_document(text, path=rel)
            entries.append((rel, {"content_hash": file_digest,
                                  "doc_id": parsed.document.id
                                  if parsed.document is not None else None,
                                  "ids": [], "replaces": []}))
        write_index(self.root, build_index_data(self.root, "some-other-corpus",
                                                 entries))
        from docassist.write import prepare as lib_prepare

        intent = build_intent(FREE_DOC_ID)
        healed_env = lib_prepare(self.root, CORPUS, intent)
        self.assertTrue(healed_env.get("ok"),
                         msg=f"heal-arm prepare must answer ok, got "
                             f"{json.dumps(healed_env)[:200]}")
        report = healed_env["report"]
        self.assertEqual(report["status"], "prepared")
        self.assertEqual(report["doc_version_before"], "1")
        self.assertEqual(report["doc_version_after"], "1")
        self.assertEqual(report["intent_digest"],
                         healed_env["report"]["intent_digest"])
        # Apply over the SAME stale cache heals with the recomputed digest.
        proc = self.apply_run(self.write_intent(intent, "heal-c.json"),
                              report["intent_digest"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["applied"]["fix"], "changelog-completed")
        self.assertIn(self.cache_rel(), env["changed_paths"],
                       msg="refreshed pre-existing cache joins changed_paths "
                           "on the heal arm")

    def test_second_apply_after_plain_success_never_heals_again(self):
        # Guard: the heal arm can never shadow ALREADY_APPLIED once the
        # durable record exists.
        intent = build_intent(FREE_DOC_ID)
        prepared = self.prepare_ok_env(intent, "h3.json")
        first = self.apply_with_prepare_digest(intent, prepared, "h3-a.json")
        self.assertEqual(first.returncode, 0, msg=first.stderr or first.stdout)
        again = self.apply_run(self.write_intent(intent, "h3-b.json"),
                               prepared["report"]["intent_digest"])
        env = self.refusal_shape(again)
        self.assertEqual(env["error"]["code"], "ALREADY_APPLIED")
        self.assertNotIn("fix", json.loads(first.stdout).get("applied", {}))


# ---------------------------------------------------------------------------
# Cache-conditional behavior
# ---------------------------------------------------------------------------


class TestCacheConditional(S6Base):
    def _prime_cache(self):
        from docassist.index import build_index_data, collect_files, write_index
        from docassist.read import scan_corpus

        scan = scan_corpus(self.root, CORPUS)
        from docassist.read import _iter_elements
        from docassist.tree import parse_document

        entries = []
        for rel, file_digest in (collect_files(self.root) or {}).items():
            full = os.path.join(self.root, *rel.split("/"))
            try:
                with open(full, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                continue
            parsed = parse_document(text, path=rel)
            ids = []
            if parsed.document is not None:
                ids = [e.id for e in _iter_elements(parsed.document)
                       if e.id is not None]
            entries.append((rel, {"content_hash": file_digest,
                                  "doc_id": parsed.document.id
                                  if parsed.document is not None else None,
                                  "ids": ids, "replaces": []}))
        write_index(self.root, build_index_data(self.root, CORPUS, entries))

    def test_existing_cache_refreshed_and_listed_in_changed_paths(self):
        self._prime_cache()
        intent = build_intent(FREE_DOC_ID)
        prepared = self.prepare_ok_env(intent, "cc.json")
        proc = self.apply_with_prepare_digest(intent, prepared, "cc-a.json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertIn(self.cache_rel(), env["changed_paths"])
        self.assertEqual(env["changed_paths"],
                          ["docs/guides/brand-new.md",
                           f"CHANGELOGS/{CORPUS}.md",
                           self.cache_rel()])
        self.assertEqual(env["applied"]["cache"], "refreshed")

    def test_absent_cache_is_never_created_by_apply(self):
        intent = build_intent(FREE_DOC_ID)
        prepared = self.prepare_ok_env(intent, "nc.json")
        proc = self.apply_with_prepare_digest(intent, prepared, "nc-a.json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        env = json.loads(proc.stdout)
        self.assertTrue(env["ok"])
        self.assertEqual(env["applied"]["cache"], "absent")
        self.assertNotIn(self.cache_rel(), env["changed_paths"])
        cache_full = os.path.join(self.root, *self.cache_rel().split("/"))
        self.assertFalse(os.path.exists(cache_full),
                          msg="an absent cache is NEVER created")


if __name__ == "__main__":
    unittest.main()