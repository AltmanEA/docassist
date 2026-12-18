"""Behavior tests for ``docassist.write.apply`` — the WRITE half of slice S3b.

Contract under test (target-task.md §Goal, §Operator decisions D-S3-1/4/5/7,
§Ops semantics, §Report, §Idempotence test contract):

    apply(root, corpus, intent, digest, *, class_map=(), corpus_roots=(),
          changelog=None, _mint_override=None) -> dict

(a) SUCCESS: target file rewritten SURGICALLY — every line outside the op's
    span byte-identical (heading, metadata lines, foreign sections, trailing
    newline policy); document metadata line carries @version (inserted or
    bumped, str(int+1), absent counts "0"), @changelog = "applied <intent_id>"
    and canonical field order id → annotation → version → status → changelog;
    one changelog record appended under a single H1 ``# <corpus> changelog``
    with the exact record shape (intent/digest/doc/v-before->v-after/elements/
    one_line summary); envelope ok=true with report.status=="applied" and the
    top-level ``applied`` block {changed, changelog, cache}.

(b) OPS per kind: replace_body / replace_annotation / rename_label / delete
    (with descendants) / insert_after ordinal 0/1/mid (newly minted E-id via
    the documented ``_mint_override`` test seam, L2 heading under the parent)
    / mint (label+annotation+body required, annotation_reviewed enforced).

(c) GATE ORDER (every refusal keeps the tree byte-identical, no temp files in
    the target directory, no cache created when none existed): MALFORMED_INTENT
    → ANNOTATION_UNREVIEWED → OUT_OF_CORPUS → INDEX_STALE (healed via reindex)
    → PARSE_ERROR/ID_UNRESOLVED → base_version STALE_PRECONDITION →
    ALREADY_APPLIED (the durable record WINS over a now-stale base_version) →
    op-level STALE_PRECONDITION → MULTI_DOC_UNSUPPORTED → INTENT_MISMATCH
    (message names BOTH digests). Overlapping spans (delete an ancestor another
    op modifies) → INCONSISTENT naming both op indices.

(d) IDEMPOTENCE: second apply of the same intent → ALREADY_APPLIED with zero
    writes (target bytes unchanged, still exactly ONE changelog record).

(e) CACHE (D-S3-7/A): pre-existing fresh cache → still fresh after apply
    (refresh-only-if-exists); absent cache → apply must NOT create .docassist/.

Fixtures: ids generated programmatically via mk_id (distinct salts; fail-fast
pairwise uniqueness assert over ALL constants; literals checked through ID_RE
at import). Every digest is produced by a REAL prepare run against the fixture
tree (validate_intent + recomputed preimages + intent_digest) — never hardcoded;
sensitivity tests then flip individual intent fields post-prepare to prove
INTENT_MISMATCH. The imports resolve only after slice S3b lands — red until then.
"""

import hashlib
import os
import re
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
# Distinct salts in 1..31 (mk_id bodies collide mod 32 otherwise); the
# fail-fast guard below enforces pairwise uniqueness of EVERY declared token.

HOST_DOC_ID = mk_id("D-", 1)       # the applied document
PARENT_L1_ID = mk_id("E-", 14)     # L1 with a Detail L2 child — main op target
DETAIL_L2_ID = mk_id("E-", 12)     # L2 child — replace_annotation target
SECOND_L1_ID = mk_id("E-", 7)      # standalone L1 — rename_label target
MULTI_PARENT_ID = mk_id("E-", 9)   # L1 with TWO paragraphs — insert_after ordinal mid
FOREIGN_DOC_ID = mk_id("D-", 15)   # foreign document inside the same root
FOREIGN_EL_ID = mk_id("E-", 8)     # live element owned by FOREIGN_DOC_ID
ALIAS_SUCCESSOR_ID = mk_id("E-", 20)  # live successor claiming RETIRED_ROOT_ID
RETIRED_ROOT_ID = mk_id("E-", 30)     # retired id resolved through its alias chain
DEAD_TOKEN = mk_id("E-", 31)       # well-formed id resolving nowhere

_ALIVE_POOL = [mk_id("E-", s) for s in (11, 13, 16, 21, 22)]  # taken-set members
MINTED_TEST_ID = mk_id("E-", 0)     # value handed back by _mint_override

_ALL_FIXTURE_IDS = (
    HOST_DOC_ID, PARENT_L1_ID, DETAIL_L2_ID, SECOND_L1_ID, MULTI_PARENT_ID,
    FOREIGN_DOC_ID, FOREIGN_EL_ID, ALIAS_SUCCESSOR_ID, RETIRED_ROOT_ID,
    DEAD_TOKEN, MINTED_TEST_ID, *_ALIVE_POOL,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

GOOD_HASH = "a" * 64  # well-formed placeholder 64-hex hash

AUDIT_KEYS_EXACT = {"code", "severity", "message", "element_id", "line"}

# Record regexes pinned to the target-task literal template
# (D-S3-1/A): "- intent <id> digest <hex> doc <id> v<b>->v<a> elements <e|none>: <text>"
ELEMENTS_FIELD_RE = r"(?:[DE]-[0-9A-HJ-KM-NP-TV-Z]{10}|none)"
RECORD_RE = (
    r"^- intent (\S+) digest ([0-9a-f]{64}) doc (\S+) v(\S+)->v(\S+) elements "
    rf"({ELEMENTS_FIELD_RE}(?:,{ELEMENTS_FIELD_RE})*): (.+)$"
)

DOC_METADATA_ORDER = ("@id", "@annotation", "@version", "@status", "@changelog")

# -- Fixture documents --------------------------------------------------------

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.
Second line of the same paragraph.

### Detail
<!-- @id: {DETAIL_L2_ID} | @annotation: detail annot -->

Detail body here.

## Section Two
<!-- @id: {SECOND_L1_ID} | @annotation: second section -->

Second body.
"""

# No trailing newline at end of file (trailing-newline preservation variant).
HOST_DOC_NO_FINAL_NEWLINE = HOST_DOC.rstrip("\n")

HOST_DOC_VERSIONED = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot | @version: 4 -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.
"""

HOST_DOC_VERSIONED_WITH_STATUS = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot | @version: 2 | @status: draft -->

Intro paragraph.

## Multi Parent
<!-- @id: {MULTI_PARENT_ID} | @annotation: two paragraphs -->

First paragraph text.

Second paragraph text.

## Tail Section
<!-- @id: {SECOND_L1_ID} | @annotation: final tail section -->

Tail body.
"""

FOREIGN_DOC = f"""# Foreign Doc
<!-- @id: {FOREIGN_DOC_ID} | @annotation: unrelated neighbour -->

## Foreign Element
<!-- @id: {FOREIGN_EL_ID} | @annotation: lives in the foreign document -->

Foreign body cites {DEAD_TOKEN}.
"""

ALIAS_HOST_DOC = f"""# Alias Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: hosts the alias chain hop -->

## Successor Section
<!-- @id: {ALIAS_SUCCESSOR_ID} | @annotation: live successor | @replaces: {RETIRED_ROOT_ID} -->

Successor body.
"""

BROKEN_META_DOC = f"""# Broken Target Doc
<!-- @id: {HOST_DOC_ID} | bogus token here -->

Intro citing {DEAD_TOKEN}.

## A Section
<!-- @id: {PARENT_L1_ID} | @annotation: ok section -->

Section body.
"""


def write(path: str, text: str) -> None:
    """Create directories as needed and write *text* to *path*."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def dir_names(target_dir: str) -> set:
    """Names directly inside *target_dir* (for temp-file-leftover checks)."""
    if not os.path.isdir(target_dir):
        return set()
    return set(os.listdir(target_dir))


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


def ref_hash_of(element_id: str, text: str = None) -> str:
    """Reference precondition hash of *element_id* through the implementation
    seam (value contract lives in tests/test_intent.py)."""
    from docassist.intent import subtree_hash
    from docassist.read import _iter_elements
    from docassist.tree import parse_document

    result = parse_document(text or HOST_DOC, path="docs/host.md")
    assert result.document is not None
    for el in _iter_elements(result.document):
        if el.id == element_id:
            return subtree_hash(el)
    raise AssertionError(f"element {element_id} missing from the fixture tree")


def prepare_envelope(root: str, intent: dict, **kwargs):
    """Run the real S3a prepare over *root*; returns (env, violations)."""
    from docassist.intent import validate_intent
    from docassist.write import prepare

    violations = validate_intent(intent)
    env = prepare(root, CORPUS, intent, class_map=(), corpus_roots=(), **kwargs)
    return env, violations


class ApplyFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file("docs/host.md", HOST_DOC)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

    def host_path(self) -> str:
        return os.path.join(self.root, "docs", "host.md")

    def default_changelog_path(self) -> str:
        return os.path.join(self.root, "CHANGELOGS", f"{CORPUS}.md")

    def intent(self, **overrides) -> dict:
        payload = {
            "intent_id": "intent-host-rework",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rework the Section One body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": ref_hash_of(PARENT_L1_ID),
                    "body": "Fully rewritten section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def do_apply(self, intent=None, digest=None, expect_ok=True, **kwargs):
        """Prepare-first digest flow: digest always comes from a real prepare.

        Pass *digest* explicitly (any string) to drive gates the pristine
        prepare would refuse itself (stale precondition, overlap, multi-doc,
        unreviewed annotation); pass None only when prepare over the given
        tree+intent is expected to succeed and its recomputed digest should be
        used. With an explicit digest the schema-violation pre-assert is skipped
        too — apply's MALFORMED_INTENT gate answers those instead.
        """
        from docassist.write import apply as apply_fn

        source_intent = intent if intent is not None else self.intent()
        if digest is None:
            prep_env, violations = prepare_envelope(self.root, source_intent)
            self.assertEqual(violations, [],
                             f"fixture intent violates schema: {violations}")
            self.assertTrue(prep_env["ok"], f"prepare must succeed: {prep_env}")
            good_digest = prep_env["report"]["intent_digest"]
        else:
            good_digest = digest
        kwargs.setdefault("_mint_override", lambda taken: MINTED_TEST_ID)
        env = apply_fn(self.root, CORPUS, source_intent, good_digest, **kwargs)
        return env

    def digest_for(self, source_intent: dict, delivered_intent: dict) -> str:
        """Digest apply would recompute for *delivered_intent* (gate 7).

        Apply keys the recomputation by RESOLVED identity with the DECLARED
        precondition_hash values in prepare's exact entry shape. So the flow is:
        prepare the SOURCE intent on the live tree (declared hashes verified),
        take its ``report["preconditions"]``, project them onto the
        {element_id|parent_id, hash} form and feed THAT preimage list together
        with the delivered intent into ``intent_digest``. Used when a test needs
        to sail an edited-tree intent past the digest gate INTO a later one.
        """
        from docassist.intent import intent_digest

        prep_env, _ = prepare_envelope(self.root, source_intent)
        self.assertTrue(prep_env["ok"], f"source prepare must succeed: {prep_env}")
        preimages = [
            {"element_id": p["element_id"], "hash": p["precondition_hash"]}
            if "element_id" in p else
            {"parent_id": p["parent_id"], "hash": p["precondition_hash"]}
            for p in prep_env["report"]["preconditions"]
        ]
        return intent_digest(delivered_intent, preimages)

    def assert_error(self, env, code: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())

    def assert_failure_hygiene(self, before_tree, before_doc_bytes,
                               before_changelog_exists, before_names,
                               before_cache_existed=None):
        """Every refusal keeps all three guarantees of the crash contract."""
        self.assertEqual(tree_snapshot(self.root), before_tree)
        if before_doc_bytes is not None:
            self.assertEqual(read(self.host_path()), before_doc_bytes)
        if before_changelog_exists:
            self.assertTrue(os.path.isfile(self.default_changelog_path()))
        else:
            self.assertFalse(os.path.exists(self.default_changelog_path()))
        self.assertEqual(dir_names(os.path.dirname(self.host_path())), before_names)
        cache_existed = os.path.isdir(os.path.join(self.root, ".docassist")) \
            if before_cache_existed is None else before_cache_existed
        self.assertEqual(os.path.isdir(os.path.join(self.root, ".docassist")),
                         cache_existed)

    def assert_applied_shape(self, env):
        self.assertTrue(env["ok"], f"apply failed: {env}")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        self.assertEqual(env["index"], {"status": "fresh"})
        report = env["report"]
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["doc_id"], HOST_DOC_ID)
        self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$")
        self.assertLessEqual(len(report["summary_lines"]), 7)
        applied = env["applied"]
        self.assertEqual(set(applied.keys()), {"changed", "changelog", "cache"})
        self.assertIsInstance(applied["changed"], int)
        self.assertIn(applied["cache"], ("refreshed", "absent"))
        for entry in env["audit"] + report["audit"]["findings"]:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)
        return report


class TestApplyReplaceBodySuccess(ApplyFixture):
    def test_replace_body_rewrites_only_the_body_span_byte_exact(self):
        before_text = read(self.host_path())
        env = self.do_apply()
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # Byte-identical context: H1 heading and the intro section stay put;
        # everything from the target heading up to Section Two is the op's body
        # SPAN. Per the contract span definition ("heading line to the line
        # before the next heading of same-or-shallower depth") the Detail L2
        # subsection is INSIDE the PARENT_L1 span, so replace_body rewrites it
        # away with the body — asserted below instead of preserved.
        self.assertEqual(after_lines[0], before_lines[0])
        self.assertEqual(after_lines[2:6], before_lines[2:6])
        # The old parent content AND the swallowed descendant are gone.
        for gone in ("Body of section one.", "Second line of the same paragraph.",
                     "### Detail", DETAIL_L2_ID, "Detail body here."):
            self.assertNotIn(gone, after_lines)
        # The new body landed between the untouched metadata line and Section
        # Two; Section Two itself survives byte-identical.
        meta_idx = after_lines.index(
            f"<!-- @id: {PARENT_L1_ID} | @annotation: first section -->")
        self.assertIn("Fully rewritten section body.", after_lines[meta_idx + 1:])
        two_idx = after_lines.index(f"## Section Two")
        self.assertEqual(after_lines[two_idx:], before_lines[before_lines.index("## Section Two"):])
        self.assertIn("Second body.", after_lines)
        # The file ends with a newline exactly like the original did.
        self.assertTrue(read(self.host_path()).endswith("\n"))
        # Document metadata: version inserted (absent counts as 0 -> 1),
        # changelog stamp recorded, canonical field order.
        meta = after_lines[1]
        self.assertIn("@version: 1", meta)
        self.assertIn(f"@changelog: applied {'intent-host-rework'}", meta)
        fields_in_order = [name for name in DOC_METADATA_ORDER if f"{name}: " in meta]
        expected_present = ["@id", "@annotation", "@version", "@changelog"]
        self.assertEqual(fields_in_order, expected_present)

    def test_version_bumps_four_to_five_on_a_versioned_document(self):
        self.make_file("docs/host.md", HOST_DOC_VERSIONED)
        intent = self.intent(base_version="4")
        intent["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, HOST_DOC_VERSIONED)
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        report = env["report"]
        self.assertEqual(report["doc_version_before"], "4")
        self.assertEqual(report["doc_version_after"], "5")
        meta = read(self.host_path()).splitlines()[1]
        self.assertIn("@version: 5", meta)
        self.assertIn(f"@changelog: applied {intent['intent_id']}", meta)

    def test_status_field_survives_and_orders_between_version_and_changelog(self):
        text = HOST_DOC_VERSIONED_WITH_STATUS
        self.make_file("docs/host.md", text)
        intent = self.intent(
            base_version="2",
            ops=[{
                "op": "replace_body",
                "target": {"element_id": MULTI_PARENT_ID},
                "precondition_hash": ref_hash_of(MULTI_PARENT_ID, text),
                "body": "Single consolidated paragraph.",
                "rationale": "Two thin paragraphs became one.",
                "annotation_reviewed": False,
            }],
        )
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        meta = read(self.host_path()).splitlines()[1]
        fields_in_order = [name for name in DOC_METADATA_ORDER if f"{name}: " in meta]
        self.assertEqual(fields_in_order,
                         ["@id", "@annotation", "@version", "@status", "@changelog"])
        self.assertIn("@status: draft", meta)
        self.assertIn("@version: 3", meta)

    def test_trailing_newline_policy_preserved_when_file_ends_without_one(self):
        no_newline = HOST_DOC_NO_FINAL_NEWLINE
        self.make_file("docs/host.md", no_newline)
        intent = self.intent()
        intent["ops"][0]["precondition_hash"] = ref_hash_of(PARENT_L1_ID, no_newline)
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after = read(self.host_path())
        # Untouched tail keeps its exact end-of-file form: the original ended
        # WITHOUT a final newline, so the rewrite must not invent one.
        self.assertFalse(after.endswith("\n"))
        self.assertEqual(after.splitlines()[-1], "Second body.")

    def test_retired_alias_target_resolves_through_chain_at_apply_time(self):
        self.make_file("alias/host.md", ALIAS_HOST_DOC)
        intent = self.intent(
            ops=[{
                "op": "replace_body",
                "target": {"element_id": RETIRED_ROOT_ID},  # retired; successor live
                "precondition_hash": ref_hash_of(ALIAS_SUCCESSOR_ID, ALIAS_HOST_DOC),
                "body": "Updated successor body.",
                "rationale": "Successor text needs refresh.",
                "annotation_reviewed": False,
            }]
        )
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after = read(os.path.join(self.root, "alias", "host.md"))
        self.assertIn("Updated successor body.", after)
        self.assertIn(ALIAS_SUCCESSOR_ID, after)


class TestApplyChangelogDocument(ApplyFixture):
    def test_first_record_creates_file_with_h1_blank_line_and_exact_shape(self):
        env = self.do_apply()
        report = self.assert_applied_shape(env)
        path = self.default_changelog_path()
        self.assertTrue(os.path.isfile(path))
        content = read(path)
        lines = content.split("\n")
        self.assertEqual(lines[0], f"# {CORPUS} changelog")
        self.assertEqual(lines[1], "")
        records = [line for line in lines[2:] if line.strip()]
        self.assertEqual(len(records), 1, content)
        match = re.match(RECORD_RE, records[0])
        self.assertIsNotNone(match, records[0])
        intent_id, digest, doc_id, v_before, v_after, elements, one_line = match.groups()
        self.assertEqual(intent_id, "intent-host-rework")
        self.assertEqual(digest, report["intent_digest"])
        self.assertEqual(doc_id, HOST_DOC_ID)
        self.assertEqual(v_before, "0")
        self.assertEqual(v_after, "1")
        # elements field: comma-joined ids of the op's resolved targets; a
        # body-only single-element apply lands exactly that element id.
        joined = elements.split(",")
        self.assertIn(PARENT_L1_ID, joined)
        for token in joined:
            self.assertRegex(token, ELEMENTS_FIELD_RE)
        self.assertTrue(one_line.strip())
        self.assertEqual(report["doc_version_after"], "1")

    def test_multi_element_ops_join_ids_or_minted_none_into_one_record(self):
        env = self.do_apply()  # first apply lands the baseline record
        report = self.assert_applied_shape(env)
        # The second intent is authored against the POST-first-apply tree, so
        # every precondition hash must be recomputed from the CURRENT file.
        current_text = read(self.host_path())
        intent2 = self.intent(
            intent_id="intent-second-pass",
            base_version="1",
            ops=[
                {
                    "op": "rename_label",
                    "target": {"element_id": SECOND_L1_ID},
                    "precondition_hash": ref_hash_of(SECOND_L1_ID, current_text),
                    "label": "Renamed Section Two",
                    "rationale": "Label misfits content.",
                    "annotation_reviewed": True,
                },
                {
                    "op": "mint",
                    "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                    "precondition_hash": ref_hash_of(HOST_DOC_ID, current_text),
                    "label": "Fresh Section",
                    "annotation": "Annotation of the new section.",
                    "body": "Body of the new section.",
                    "rationale": "Topic needs its own section.",
                    "annotation_reviewed": True,
                },
            ],
        )
        env2 = self.do_apply(intent2)
        self.assert_applied_shape(env2)
        content = read(self.default_changelog_path())
        records = [line for line in content.split("\n")[2:] if line.strip()]
        self.assertEqual(len(records), 2, content)
        match = re.match(RECORD_RE, records[1])
        self.assertIsNotNone(match, records[1])
        _, digest2, doc2, vb, va, elements2, one_line2 = match.groups()
        self.assertEqual(digest2, env2["report"]["intent_digest"])
        self.assertEqual(doc2, HOST_DOC_ID)
        self.assertEqual((vb, va), ("1", "2"))
        # elements: comma-joined resolved ids of every non-positional op in op
        # order — the mint contributes "none" by contract, so a rename+mint
        # record carries exactly two tokens.
        joined = elements2.split(",")
        self.assertEqual(joined, [SECOND_L1_ID, "none"], elements2)
        self.assertTrue(one_line2.strip())

    def test_explicit_changelog_path_is_respected(self):
        custom = os.path.join(self.root, "logs", "custom.md")
        env = self.do_apply(changelog=custom)
        self.assert_applied_shape(env)
        self.assertTrue(os.path.isfile(custom))
        self.assertFalse(os.path.exists(self.default_changelog_path()))
        first = read(custom).split("\n")[0]
        self.assertEqual(first, f"# {CORPUS} changelog")

    def test_second_apply_appends_preserving_prior_record_bytes_exactly(self):
        env1 = self.do_apply()
        self.assert_applied_shape(env1)
        first_record = read(self.default_changelog_path()).split("\n")[2]
        # The second intent is authored against the POST-first-apply tree: its
        # op precondition hash must be recomputed from the CURRENT file bytes.
        current_text = read(self.host_path())
        intent2 = self.intent(intent_id="intent-second-pass", base_version="1",
                              ops=[self.intent()["ops"][0]])
        intent2["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, current_text)
        intent2["ops"][0]["body"] = "Second rewrite body."
        intent2["ops"][0]["rationale"] = "Rewrite once more."
        env2 = self.do_apply(intent2)
        self.assert_applied_shape(env2)
        lines = read(self.default_changelog_path()).split("\n")
        self.assertEqual(lines[2], first_record)  # prior bytes untouched
        self.assertEqual(len([line for line in lines[2:] if line.strip()]), 2)


class TestApplyOperationsPerKind(ApplyFixture):
    def test_replace_annotation_changes_only_the_metadata_value(self):
        before_text = read(self.host_path())
        intent = self.intent(ops=[{
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharper detail annotation.",
            "rationale": "Annotation drifted.",
            "annotation_reviewed": True,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        idx = before_lines.index("### Detail")
        self.assertEqual(after_lines[idx], "### Detail")  # heading untouched
        self.assertIn("@id:", after_lines[idx + 1])  # metadata line still there
        # Exact rewritten metadata line: the new annotation value in place and
        # the old fixture value ("detail annot") necessarily gone.
        self.assertEqual(
            after_lines[idx + 1],
            f"<!-- @id: {DETAIL_L2_ID} | @annotation: Sharper detail annotation. -->")
        # Everything else byte-identical except the document metadata line (1).
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines)) if a != b]
        self.assertEqual(diffs, [1, idx + 1], diffs)

    def test_rename_label_changes_only_the_heading_text(self):
        before_text = read(self.host_path())
        intent = self.intent(ops=[{
            "op": "rename_label",
            "target": {"element_id": SECOND_L1_ID},
            "precondition_hash": ref_hash_of(SECOND_L1_ID),
            "label": "Renamed Section Two",
            "rationale": "Label misfits content.",
            "annotation_reviewed": True,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        idx = before_lines.index("## Section Two")
        self.assertEqual(after_lines[idx], "## Renamed Section Two")
        self.assertIn("@annotation: second section", after_lines[idx + 1])
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines)) if a != b]
        self.assertEqual(diffs, [1, idx], diffs)

    def test_delete_removes_section_with_descendants_entirely(self):
        intent = self.intent(ops=[{
            "op": "delete",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "rationale": "Obsolete section.",
            "annotation_reviewed": False,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after = read(self.host_path())
        self.assertNotIn(DETAIL_L2_ID, after)
        self.assertNotIn(PARENT_L1_ID, after)
        self.assertNotIn("### Detail", after)
        self.assertNotIn("Body of section one.", after)
        self.assertIn(SECOND_L1_ID, after)  # sibling survives untouched
        self.assertIn("Intro paragraph.", after)

    def test_insert_after_ordinal_zero_lands_directly_after_parent_metadata(self):
        intent = self.intent(ops=[{
            "op": "insert_after",
            "target": {"parent_id": PARENT_L1_ID, "paragraph_ordinal": 0},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "label": "Brand New Subsection",
            "annotation": "Annotation of the inserted part.",
            "body": "Body of the inserted part.",
            "rationale": "Needs its own home.",
            "annotation_reviewed": True,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        anchor = after_lines.index(f"<!-- @id: {PARENT_L1_ID} | @annotation: first section -->")
        # ordinal 0 = directly after the parent's metadata line.
        self.assertEqual(after_lines[anchor + 1], "## Brand New Subsection")
        self.assertEqual(after_lines[anchor + 2],
                         f"<!-- @id: {MINTED_TEST_ID} | @annotation: Annotation of the inserted part. -->")
        self.assertEqual(after_lines[anchor + 4], "Body of the inserted part.")
        self.assertEqual(after_lines[anchor + 3], "")
        # Predecessor paragraph moved down intact.
        self.assertIn("Body of section one.", after_lines[anchor + 5:])

    def test_insert_after_ordinal_one_and_mid_positions(self):
        # Ordinal 1 on the genuine two-paragraph fixture parent (MULTI_PARENT_ID
        # in HOST_DOC_VERSIONED_WITH_STATUS: 'First paragraph text.' and
        # 'Second paragraph text.' separated by a blank — exactly ONE paragraph
        # boundary). The PARENT_L1 fixture body is a SINGLE consecutive
        # non-blank block under the legacy parse contract, so no interior split
        # exists there to host the insertion.
        text = HOST_DOC_VERSIONED_WITH_STATUS
        self.make_file("multi/host.md", text)
        intent = self.intent(
            intent_id="intent-mid-insert",
            base_version="2",
            ops=[{
                "op": "insert_after",
                "target": {"parent_id": MULTI_PARENT_ID, "paragraph_ordinal": 1},
                "precondition_hash": ref_hash_of(MULTI_PARENT_ID, text),
                "label": "Between Paragraphs",
                "annotation": "Landed between the two paragraphs.",
                "body": "Bridge body.",
                "rationale": "Gap needs structure.",
                "annotation_reviewed": True,
            }],
        )
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        lines = read(os.path.join(self.root, "multi", "host.md")).splitlines()
        mid = lines.index("## Between Paragraphs")
        # Canonical inserted block: heading, metadata line, blank, body — with
        # NO trailing blank: the single blank separator that originally
        # followed the anchor point is consumed by the insertion window, so
        # the block's body abuts the following paragraph directly.
        self.assertEqual(lines[mid - 1], "First paragraph text.")
        self.assertEqual(
            lines[mid + 1],
            f"<!-- @id: {MINTED_TEST_ID} | @annotation: Landed between the two paragraphs. -->")
        self.assertEqual(lines[mid + 2], "")
        self.assertEqual(lines[mid + 3], "Bridge body.")
        self.assertEqual(lines[mid + 4], "Second paragraph text.")

        # Past-the-end ordinal clamps to the parent's last content line: an
        # ordinal beyond the paragraph count lands after the FINAL paragraph
        # of the parent ('Second paragraph text.'), before the blank separator
        # that precedes the next heading. (The first insert moved that blank
        # down, so the clamp now sits right above it.)
        intent_tail = self.intent(
            intent_id="intent-tail-insert",
            base_version="3",
            ops=[{
                "op": "insert_after",
                "target": {"parent_id": MULTI_PARENT_ID, "paragraph_ordinal": 9},
                "precondition_hash": ref_hash_of(MULTI_PARENT_ID, text),
                "label": "Tail Insert",
                "annotation": "Clamped after the last paragraph.",
                "body": "Tail body.",
                "rationale": "Ordinal beyond the end.",
                "annotation_reviewed": True,
            }],
        )
        # Post-first-apply state: recompute against the CURRENT bytes, bump
        # base_version to the post-insert document version.
        current_text = read(os.path.join(self.root, "multi", "host.md"))
        intent_tail["ops"][0]["precondition_hash"] = ref_hash_of(
            MULTI_PARENT_ID, current_text)
        env_tail = self.do_apply(intent_tail)
        self.assert_applied_shape(env_tail)
        lines_tail = read(os.path.join(self.root, "multi", "host.md")).splitlines()
        tail_idx = lines_tail.index("## Tail Insert")
        # Anchor was the parent's last content line; with the original gap
        # consumed by the block, Section One's tail ('Second paragraph text.')
        # is NOT adjacent — the FIRST inserted section follows. Assert the
        # clamp position relative to the stable neighbours instead.
        self.assertEqual(lines_tail[tail_idx + 1],
                         f"<!-- @id: {MINTED_TEST_ID} | @annotation: Clamped after the last paragraph. -->")
        self.assertEqual(lines_tail[tail_idx + 2], "")
        self.assertEqual(lines_tail[tail_idx + 3], "Tail body.")
        self.assertEqual(lines_tail[tail_idx - 1], "First paragraph text.")

    def test_mint_requires_label_annotation_body_and_review(self):
        # Success half: a complete, reviewed mint op applies and lands the
        # canonical block shape.
        def mint_op(**replacements):
            payload = {
                "op": "mint",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": ref_hash_of(HOST_DOC_ID),
                "label": "Fresh Section",
                "annotation": "Annotation of the new section.",
                "body": "Body of the new section.",
                "rationale": "Topic needs its own section.",
                "annotation_reviewed": True,
            }
            payload.update(replacements)
            return payload

        env = self.do_apply(self.intent(ops=[mint_op()]))
        self.assert_applied_shape(env)
        after = read(self.host_path())
        self.assertIn("## Fresh Section", after)
        self.assertIn(f"<!-- @id: {MINTED_TEST_ID} | @annotation: Annotation of the new section. -->", after)
        self.assertIn("Body of the new section.", after)

        # Broken-field loop: schema-invalid ops go STRAIGHT to apply (bypassing
        # do_apply, whose fixture-intent precondition asserts no violations).
        # MALFORMED_INTENT is gate 1 — nothing touches the disk.
        from docassist.write import apply as apply_fn
        for missing in ("label", "annotation", "body"):
            broken = {k: v for k, v in mint_op().items() if k != missing}
            env_bad = apply_fn(self.root, CORPUS, self.intent(ops=[broken]),
                               GOOD_HASH,
                               _mint_override=lambda taken: MINTED_TEST_ID)
            self.assertFalse(env_bad["ok"])
            self.assertEqual(env_bad["error"]["code"], "MALFORMED_INTENT")

        # Unreviewed annotation refusal (gate 2): the review=False intent is
        # schema-valid but prepare over it would ALSO refuse with the same code,
        # so re-seed the pristine host (the hash must match again) and drive
        # apply DIRECTLY with a placeholder digest — proving the refusal comes
        # from apply's own gate chain ahead of any document work.
        self.make_file("docs/host.md", HOST_DOC)
        env_unrev = apply_fn(
            self.root, CORPUS,
            self.intent(ops=[mint_op(annotation_reviewed=False)]), GOOD_HASH,
            _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env_unrev, "ANNOTATION_UNREVIEWED")

    def test_mint_overrides_receive_the_full_taken_set(self):
        seen: list[set] = []

        def spy(taken):
            seen.append(set(taken))
            return MINTED_TEST_ID

        intent = self.intent(ops=[{
            "op": "mint",
            "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
            "precondition_hash": ref_hash_of(HOST_DOC_ID),
            "label": "Spy Section",
            "annotation": "Taken-set spy.",
            "body": "Spy body.",
            "rationale": "Prove the override sees taken ids.",
            "annotation_reviewed": True,
        }])
        env = self.do_apply(intent, _mint_override=spy)
        self.assert_applied_shape(env)
        self.assertEqual(len(seen), 1)
        self.assertIn(PARENT_L1_ID, seen[0])
        self.assertIn(DETAIL_L2_ID, seen[0])
        self.assertIn(HOST_DOC_ID, seen[0])


class TestApplyDocLevelAnnotation(ApplyFixture):
    """BLG-sess-docassist-pilot-3 — doc-level ``replace_annotation`` semantics.

    Operator-approved semantics: an annotation op targeting the DOCUMENT
    element rides the same D-S3-4/A document-metadata rebuild every apply
    already performs — the document keeps exactly ONE metadata line carrying
    the new annotation, the bumped ``@version`` and the ``@changelog`` stamp,
    so the record's ``v{n}->v{n+1}`` transition is truthful (the defect
    rendered TWO lines: an unbumped annotation-edit line plus a stamped
    version line, and the parser — first metadata line only — still counted
    the document at ``v{n}``).
    """

    def doc_annot_intent(self, **overrides) -> dict:
        payload = {
            "intent_id": "intent-doc-annot",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Re-annotate the document itself.",
            "ops": [{
                "op": "replace_annotation",
                "target": {"element_id": HOST_DOC_ID},
                "precondition_hash": ref_hash_of(HOST_DOC_ID),
                "annotation": "Revised host annotation.",
                "rationale": "Doc-level annotation rework.",
                "annotation_reviewed": True,
            }],
        }
        payload.update(overrides)
        return payload

    def test_doc_level_replace_annotation_lands_one_bumped_metadata_line(self):
        before_text = read(self.host_path())
        env = self.do_apply(self.doc_annot_intent())
        report = self.assert_applied_shape(env)
        self.assertEqual((report["doc_version_before"],
                          report["doc_version_after"]), ("0", "1"))
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # EXACTLY ONE document-metadata line survives: the defect left a
        # second one (the op's own rewrite alongside the rebuild's stamp).
        meta_lines = [i for i, ln in enumerate(after_lines)
                      if ln.startswith(f"<!-- @id: {HOST_DOC_ID}")]
        self.assertEqual(meta_lines, [1], after_lines)
        # Canonical field order id → annotation → version → changelog.
        self.assertEqual(
            after_lines[1],
            f"<!-- @id: {HOST_DOC_ID} | @annotation: Revised host annotation."
            f" | @version: 1 | @changelog: applied intent-doc-annot -->")
        # Everything else byte-identical: only the metadata line moved.
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines))
                 if a != b]
        self.assertEqual(diffs, [1], diffs)
        # The parser's view (FIRST metadata line — the fix-arm stamp reader)
        # is the whole truth: bumped, re-annotated, stamped.
        from docassist.tree import parse_document
        parsed = parse_document(read(self.host_path()), path="docs/host.md")
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.document.version, "1")
        self.assertEqual(parsed.document.annotation, "Revised host annotation.")
        self.assertEqual(parsed.document.changelog,
                         "applied intent-doc-annot")

    def test_doc_level_record_is_truthful_and_reapply_is_already_applied(self):
        # Digest captured BEFORE the first apply: the second delivery keeps
        # base_version "0" while the document moved to "1", so a fresh
        # prepare would (correctly) refuse STALE_PRECONDITION and the
        # stamp/record reader under test could not be observed (same
        # precedence pattern as TestGateOrderAppliedPrecedence).
        prep_env, _ = prepare_envelope(self.root, self.doc_annot_intent())
        self.assertTrue(prep_env["ok"], prep_env)
        digest = prep_env["report"]["intent_digest"]

        env = self.do_apply(self.doc_annot_intent(), digest=digest)
        self.assert_applied_shape(env)
        content = read(self.default_changelog_path())
        records = [ln for ln in content.split("\n")[2:] if ln.strip()]
        self.assertEqual(len(records), 1, content)
        match = re.match(RECORD_RE, records[0])
        self.assertIsNotNone(match, records[0])
        (_intent_id, rec_digest, rec_doc, v_before, v_after, elements,
         _one) = match.groups()
        self.assertEqual((v_before, v_after), ("0", "1"))
        self.assertEqual(rec_digest, digest)
        self.assertEqual(rec_doc, HOST_DOC_ID)
        self.assertEqual(elements.split(","), [HOST_DOC_ID])

        # Re-delivering the SAME intent must answer ALREADY_APPLIED (durable
        # changelog record) with zero further writes.
        before = tree_snapshot(self.root)
        env2 = self.do_apply(self.doc_annot_intent(), digest=digest)
        self.assert_error(env2, "ALREADY_APPLIED")
        self.assertEqual(tree_snapshot(self.root), before)
        records2 = [ln for ln in read(self.default_changelog_path())
                    .split("\n")[2:] if ln.strip()]
        self.assertEqual(len(records2), 1)


class TestGateOrderMalformedToReview(ApplyFixture):
    def test_malformed_intent_wins_over_everything(self):
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        bad = self.intent(extra_field=1)  # unknown key -> schema violation
        from docassist.write import apply as apply_fn
        env = apply_fn(self.root, CORPUS, bad, GOOD_HASH)
        self.assert_error(env, "MALFORMED_INTENT")
        self.assert_failure_hygiene(before, read(self.host_path()), False,
                                    before_names)

    def test_insert_after_without_label_is_malformed_intent_zero_writes(self):
        # BLG-sess-docassist-pilot-4 (F-009): an insert_after op without a
        # label renders '## ' (empty heading) — a PARSE_ERROR the read path
        # cannot resolve. The label is now a required field: prepare/apply
        # refuse at the schema gate and NOTHING lands on disk.
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        bad = self.intent(ops=[{
            "op": "insert_after",
            "target": {"parent_id": PARENT_L1_ID, "paragraph_ordinal": 0},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "body": "Glossary probe body.",
            "rationale": "Drill without a label.",
            "annotation_reviewed": False,
        }])
        from docassist.write import apply as apply_fn
        env = apply_fn(self.root, CORPUS, bad, GOOD_HASH)
        self.assert_error(env, "MALFORMED_INTENT")
        self.assertIn("label", env["error"]["message"])
        self.assert_failure_hygiene(before, read(self.host_path()), False,
                                    before_names)

    def test_blank_label_is_rejected_for_position_kinds(self):
        # BLG-sess-docassist-pilot-4 (F-009): a whitespace label passes a
        # bare isinstance check yet still renders an empty heading; required
        # text fields must be non-whitespace.
        for op_kind in ("insert_after", "mint"):
            with self.subTest(op=op_kind):
                fields = {"insert_after": {}, "mint": {
                    "annotation": "A", "body": "B"}}[op_kind]
                bad = self.intent(ops=[{
                    "op": op_kind,
                    "target": {"parent_id": PARENT_L1_ID, "paragraph_ordinal": 0},
                    "precondition_hash": ref_hash_of(PARENT_L1_ID),
                    "label": "   ",
                    "rationale": "Whitespace label.",
                    "annotation_reviewed": True,
                    **fields,
                }])
                from docassist.write import apply as apply_fn
                env = apply_fn(self.root, CORPUS, bad, GOOD_HASH)
                self.assert_error(env, "MALFORMED_INTENT")

    def test_insert_after_without_annotation_omits_the_field(self):
        # BLG-sess-docassist-pilot-4 (F-009): annotation stays OPTIONAL on
        # insert_after; when absent the minted metadata line must carry only
        # @id (the legal annotation-less state of an incremental corpus),
        # never an empty '@annotation:' — which parsed as PARSE_ERROR severity
        # error and made the new id refuse ID_UNRESOLVED on reads.
        intent = self.intent(ops=[{
            "op": "insert_after",
            "target": {"parent_id": PARENT_L1_ID, "paragraph_ordinal": 0},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "label": "Annotation-less Section",
            "body": "Body of the annotation-less part.",
            "rationale": "Incremental insertion; annotation lands later.",
            "annotation_reviewed": False,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        lines = read(self.host_path()).splitlines()
        anchor = lines.index(
            f"<!-- @id: {PARENT_L1_ID} | @annotation: first section -->")
        self.assertEqual(lines[anchor + 1], "## Annotation-less Section")
        # The exact contract: @id ONLY — no dangling '@annotation:'.
        self.assertEqual(lines[anchor + 2], f"<!-- @id: {MINTED_TEST_ID} -->")
        # Whole-corpus audit: the minted id is readable and parse-clean; the
        # only new advisory on it is MISSING_ANNOTATION (by design).
        from docassist.read import scan_corpus
        scan = scan_corpus(self.root, CORPUS)
        parse_errors = [f for rel, res in scan.documents
                        for f in res.findings if f.code == "PARSE_ERROR"]
        self.assertEqual(parse_errors, [],
                         f"PARSE_ERROR must be zero: {parse_errors}")
        self.assertIn(MINTED_TEST_ID, scan.by_id)
        minted_findings = [f for rel, res in scan.documents
                           for f in res.findings
                           if f.element_id == MINTED_TEST_ID]
        self.assertTrue(minted_findings
                        and all(f.code == "MISSING_ANNOTATION"
                                for f in minted_findings),
                        f"expected MISSING_ANNOTATION only: "
                        f"{[(f.code, f.element_id) for f in minted_findings]}")

    def test_annotation_unreviewed_beats_corpus_gates_on_missing_root(self):
        from docassist.write import apply as apply_fn
        intent = self.intent(ops=[{
            "op": "rename_label",
            "target": {"element_id": SECOND_L1_ID},
            "precondition_hash": ref_hash_of(SECOND_L1_ID),
            "label": "X", "rationale": "R", "annotation_reviewed": False,
        }])
        env = apply_fn(os.path.join(self._tmp.name, "nope"), CORPUS, intent,
                       GOOD_HASH)
        self.assert_error(env, "ANNOTATION_UNREVIEWED")

    def test_out_of_corpus_missing_root_before_any_doc_work(self):
        from docassist.write import apply as apply_fn
        env = apply_fn(os.path.join(self._tmp.name, "missing"), CORPUS,
                       self.intent(), GOOD_HASH)
        self.assert_error(env, "OUT_OF_CORPUS")
        self.assertFalse(os.path.exists(
            os.path.join(self._tmp.name, "missing", ".docassist")))


class TestGateOrderCacheAndDoc(ApplyFixture):
    def test_diverged_cache_yields_index_stale_then_heals_via_reindex(self):
        from docassist.read import reindex

        rebuilt = reindex(self.root, CORPUS)
        self.assertTrue(rebuilt["ok"])
        before_names = dir_names(os.path.join(self.root, ".docassist"))
        self.make_file("drift/note.md", "# Drift Note\nAppended after caching.\n")
        # Snapshot taken AFTER the drift file exists (refusal must leave the
        # drifted tree — INCLUDING the drift file and diverged cache — alone).
        before = tree_snapshot(self.root)
        env = self.do_apply(expect_ok=False, digest="0" * 64)
        self.assert_error(env, "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())
        # Refusal left everything (including the diverged cache) untouched.
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(dir_names(os.path.join(self.root, ".docassist")),
                         before_names)
        # Heal, then the same intent applies cleanly.
        healed = reindex(self.root, CORPUS)
        self.assertTrue(healed["ok"])
        env2 = self.do_apply()
        self.assert_applied_shape(env2)
        self.assertEqual(env2["applied"]["cache"], "refreshed")

    def test_parse_error_in_target_file_blocks_apply(self):
        self.make_file("docs/host.md", BROKEN_META_DOC)
        intent = self.intent(doc_id=HOST_DOC_ID)
        env, violations = prepare_envelope(self.root, intent)
        self.assertFalse(env["ok"])  # prepare itself refuses: PARSE_ERROR
        self.assertEqual(env["error"]["code"], "PARSE_ERROR")
        before = tree_snapshot(self.root)
        from docassist.write import apply as apply_fn
        env2 = apply_fn(self.root, CORPUS, intent, GOOD_HASH)
        self.assert_error(env2, "PARSE_ERROR")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_missing_doc_id_yields_id_unresolved_naming_it(self):
        dead = DEAD_TOKEN.replace("E-", "D-")
        intent = self.intent(doc_id=dead)  # schema-valid, unresolvable doc_id
        from docassist.write import apply as apply_fn

        env = apply_fn(self.root, CORPUS, intent, GOOD_HASH,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(dead, env["error"]["message"])

    def test_missing_element_target_yields_id_unresolved_naming_it(self):
        intent = self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": DEAD_TOKEN},
            "precondition_hash": GOOD_HASH,
            "body": "x", "rationale": "R", "annotation_reviewed": False,
        }])
        from docassist.write import apply as apply_fn

        env = apply_fn(self.root, CORPUS, intent, GOOD_HASH,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(DEAD_TOKEN, env["error"]["message"])


class TestGateOrderAppliedPrecedence(ApplyFixture):
    def test_already_applied_wins_over_now_stale_base_version(self):
        # Capture the digest from the FIRST successful prepare BEFORE anything
        # is applied, then pass it EXPLICITLY to both apply calls. The second
        # call must never re-prepare: post-first-apply the document is already
        # @version 1 while the intent still declares base_version "0", so a
        # fresh prepare would (correctly) refuse with STALE_PRECONDITION and
        # the precedence under test could not be observed.
        prep_env, _ = prepare_envelope(self.root, self.intent())
        self.assertTrue(prep_env["ok"])
        digest = prep_env["report"]["intent_digest"]

        env1 = self.do_apply(digest=digest)
        self.assert_applied_shape(env1)
        after_first = read(self.host_path())
        tree_after_first = tree_snapshot(self.root)
        # The intent still declares base_version "0"; the document is now "1".
        # Re-applying it must answer ALREADY_APPLIED, NOT STALE_PRECONDITION:
        # the durable changelog record outranks the stale precondition.
        env2 = self.do_apply(digest=digest)
        self.assert_error(env2, "ALREADY_APPLIED")
        msg = env2["error"]["message"]
        self.assertIn("intent-host-rework", msg)
        self.assertEqual(read(self.host_path()), after_first)
        self.assertEqual(tree_snapshot(self.root), tree_after_first)
        records = [line for line in read(self.default_changelog_path())
                   .split("\n")[2:] if line.strip()]
        self.assertEqual(len(records), 1)

    def test_op_level_stale_precondition_names_the_changed_element(self):
        # Digest computed from the PRISTINE intent via a real prepare; then the
        # target body is edited, so apply's op-level precondition re-check must
        # refuse with STALE_PRECONDITION naming the element id. The tree stays
        # schema- and resolvable-valid everywhere, so every gate ahead of the
        # op-precondition check passes for BOTH the fresh and the stale digest.
        pristine_env, _ = prepare_envelope(self.root, self.intent())
        self.assertTrue(pristine_env["ok"])
        good = pristine_env["report"]["intent_digest"]

        before_tree = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        from docassist.write import apply as apply_fn

        # Gate-order discrimination: the WRONG digest over the pristine tree
        # lands on INTENT_MISMATCH — proving the mismatch gate is NOT shadowed
        # by any earlier failure mode.
        env_mismatch = apply_fn(
            self.root, CORPUS, self.intent(), "d" * 64,
            _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env_mismatch, "INTENT_MISMATCH")

        # Op-level staleness: the correct digest, but the target body was
        # edited after the digest was computed.
        self.make_file("docs/host.md",
                       HOST_DOC.replace("Body of section one.",
                                        "Edited AFTER the digest was computed."))
        before = tree_snapshot(self.root)
        env = apply_fn(self.root, CORPUS, self.intent(), good,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "STALE_PRECONDITION")
        self.assertIn(PARENT_L1_ID, env["error"]["message"])
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(dir_names(os.path.dirname(self.host_path())), before_names)

    def test_foreign_element_target_yields_multi_doc_both_ids(self):
        self.make_file("foreign/doc.md", FOREIGN_DOC)
        intent = self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": FOREIGN_EL_ID},
            "precondition_hash": ref_hash_of(FOREIGN_EL_ID, FOREIGN_DOC),
            "body": "x", "rationale": "R", "annotation_reviewed": False,
        }])
        # The target hash is genuine for the foreign element: every doc-level
        # gate passes and apply must refuse MULTI_DOC_UNSUPPORTED from its own
        # op-resolution stage (digest value irrelevant at this point).
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        from docassist.write import apply as apply_fn

        env = apply_fn(self.root, CORPUS, intent, GOOD_HASH,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "MULTI_DOC_UNSUPPORTED")
        msg = env["error"]["message"]
        self.assertIn(FOREIGN_DOC_ID, msg)
        self.assertIn(HOST_DOC_ID, msg)
        self.assert_failure_hygiene(before, read(self.host_path()), False,
                                    before_names)


class TestGateOrderDigest(ApplyFixture):
    def test_wrong_digest_is_intent_mismatch_naming_both_digests(self):
        prep_env, _ = prepare_envelope(self.root, self.intent())
        self.assertTrue(prep_env["ok"])
        good = prep_env["report"]["intent_digest"]
        wrong = "f" * 64
        self.assertNotEqual(good, wrong)
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        from docassist.write import apply as apply_fn

        # The digest is the LAST gate (target-task order), so it is reached
        # with a fully valid intent AND tree: everything up to op resolution
        # passes, then the recomputed digest != provided -> refusal.
        env = apply_fn(self.root, CORPUS, self.intent(), wrong,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "INTENT_MISMATCH")
        msg = env["error"]["message"]
        self.assertIn(wrong, msg)
        self.assertIn(good, msg)
        self.assert_failure_hygiene(before, read(self.host_path()), False,
                                    before_names)

    def test_any_intent_field_edit_after_prepare_flips_the_digest(self):
        prep_env, _ = prepare_envelope(self.root, self.intent())
        self.assertTrue(prep_env["ok"])
        good = prep_env["report"]["intent_digest"]
        mutations = {
            "intent_id": "intent-renamed-post-prepare",
            "base_version": "7",
            "summary": "Different summary wording.",
        }
        from docassist.write import apply as apply_fn

        # Every mutation is SCHEMA-valid and its preconditions still match the
        # pristine tree, so only the digest can refuse — in both directions
        # the message must carry both digests.
        for field_name, value in mutations.items():
            touched = self.intent(**{field_name: value})
            env = apply_fn(self.root, CORPUS, touched, good,
                           _mint_override=lambda taken: MINTED_TEST_ID)
            self.assert_error(env, "INTENT_MISMATCH")
            self.assertRegex(env["error"]["message"], r"[0-9a-f]{64}")
        # An op-body edit flips it as well (hash untouched, body changed).
        touched_ops = self.intent()
        touched_ops["ops"][0]["body"] = "Tampered body text."
        env = apply_fn(self.root, CORPUS, touched_ops, good,
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "INTENT_MISMATCH")


class TestAppliedBlockAndAudit(ApplyFixture):
    def test_applied_block_reports_change_size_changelog_path_and_absent_cache(self):
        before_doc = read(self.host_path())
        env = self.do_apply()
        report = self.assert_applied_shape(env)
        applied = env["applied"]
        after_doc = read(self.host_path())
        self.assertGreater(applied["changed"], 0)
        self.assertIsInstance(applied["changed"], int)
        self.assertNotEqual(after_doc, before_doc)
        self.assertEqual(applied["cache"], "absent")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))
        self.assertEqual(os.path.basename(applied["changelog"]), f"{CORPUS}.md")

    def test_existing_fresh_cache_is_refreshed_not_left_stale(self):
        from docassist.index import check_cache
        from docassist.read import reindex

        self.assertTrue(reindex(self.root, CORPUS)["ok"])
        env = self.do_apply()
        self.assert_applied_shape(env)
        self.assertEqual(env["applied"]["cache"], "refreshed")
        verdict = check_cache(self.root, CORPUS)
        self.assertTrue(verdict.present)
        self.assertTrue(verdict.matches)

    def test_audit_entries_are_five_key_target_document_scope(self):
        # Plant a REAL advisory finding in the target document (a dangling id
        # token, exactly like the legacy S1c fixtures): a clean fixture would
        # legitimately carry an EMPTY findings list, and "entries non-empty"
        # would then assert a behavior the contract never demands. The second
        # apply's audit reflects the POST-write tree, so the planted finding
        # must survive the rewrite — it lives inside the untouched Section Two.
        self.make_file("docs/host.md",
                       HOST_DOC.replace("Second body.", f"Second body citing {DEAD_TOKEN}."))
        current = read(self.host_path())
        intent = self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID, current),
            "body": "Fully rewritten section body.",
            "rationale": "Section text went stale.",
            "annotation_reviewed": False,
        }])
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        entries = env["audit"] + env["report"]["audit"]["findings"]
        self.assertTrue(entries)
        codes = [entry["code"] for entry in env["audit"]]
        self.assertIn("DANGLING_REFERENCE", codes)
        for entry in entries:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)


class TestFailureHygieneNoLeftovers(ApplyFixture):
    def test_target_directory_names_unchanged_on_refusal_paths(self):
        from docassist.write import apply as apply_fn

        # (intent overrides, digest to pass, expected code)
        cases = [
            ({"extra_field": 1}, GOOD_HASH, "MALFORMED_INTENT"),
            ({"base_version": "99"}, None, "STALE_PRECONDITION"),
            ({}, "e" * 64, "INTENT_MISMATCH"),
        ]
        for overrides, digest, code in cases:
            with self.subTest(code=code):
                before_tree = tree_snapshot(self.root)
                before_names = dir_names(os.path.dirname(self.host_path()))

                intent = self.intent(**overrides)
                if digest is None:
                    # The bv="99" variant: prepare over THIS intent would
                    # refuse (its own base_version check is unconditional), so
                    # build the digest the way apply recomputes it instead —
                    # preimages from a source-intent prepare projected into
                    # {element_id|parent_id, hash} form, fed together with the
                    # delivered bv="99" intent. Apply then sails past the
                    # digest gate and refuses on base_version alone.
                    digest = self.digest_for(self.intent(), intent)
                env = apply_fn(self.root, CORPUS, intent, digest,
                               _mint_override=lambda taken: MINTED_TEST_ID)
                self.assert_error(env, code)
                self.assert_failure_hygiene(before_tree, read(self.host_path()),
                                            False, before_names)


class TestOverlappingOpsInconsistent(ApplyFixture):
    def test_delete_ancestor_plus_modify_descendant_is_inconsistent(self):
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        intent = self.intent(ops=[{
            "op": "delete",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "rationale": "Remove the whole branch.",
            "annotation_reviewed": False,
        }, {
            "op": "replace_body",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "body": "Touch the doomed child anyway.",
            "rationale": "Contradictory on purpose.",
            "annotation_reviewed": False,
        }])
        before_tree2 = tree_snapshot(self.root)
        # The overlapping intent is schema-valid and every hash matches, so a
        # real prepare succeeds and its digest is used verbatim. Overlap
        # detection precedes any write; the code must be INCONSISTENT naming
        # both op indices.
        prep_env, _ = prepare_envelope(self.root, intent)
        self.assertTrue(prep_env["ok"], f"prepare over the overlap intent: {prep_env}")
        from docassist.write import apply as apply_fn

        env = apply_fn(self.root, CORPUS, intent,
                       prep_env["report"]["intent_digest"],
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "INCONSISTENT")
        msg = env["error"]["message"]
        self.assertIn("ops[0]", msg)
        self.assertIn("ops[1]", msg)
        self.assertEqual(tree_snapshot(self.root), before_tree2)
        self.assertEqual(dir_names(os.path.dirname(self.host_path())), before_names)
        self.assertFalse(os.path.exists(self.default_changelog_path()))


class TestParentDescendantSingleIntent(ApplyFixture):
    """BLG-sess-docassist-pilot-2 — what each op ACTUALLY TOUCHES, not its span.

    Operator-approved semantics: the overlap guard compares per-op touch spans
    (original 0-based half-open line intervals), never element subtree spans.
    A ``replace_annotation`` touches ONLY its own metadata line and a
    ``rename_label`` ONLY its heading line, so parent + descendant annotation/
    label edits coexist in ONE intent while genuinely overlapping edits stay
    refused with INCONSISTENT naming both op indices: two annotation ops on
    the SAME metadata line, or a ``delete`` ancestor whose FULL-span delete
    covers the descendant's touched line. RED before the fix (the subtree-span
    comparison falsely refuses every containment pair), GREEN after.
    """

    def annot_intent(self, *ops, **overrides) -> dict:
        """Multi-op intent builder; base_version "0" over the pristine host."""
        payload = {
            "intent_id": "intent-parent-descendant",
            "corpus": CORPUS,
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Annotate the branch without swallowing it.",
            "ops": list(ops),
        }
        payload.update(overrides)
        return payload

    def test_parent_and_descendant_annotations_apply_in_one_intent(self):
        before_text = read(self.host_path())
        intent = self.annot_intent({
            "op": "replace_annotation",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "annotation": "Sharper first section annotation.",
            "rationale": "Annotation drifted.",
            "annotation_reviewed": True,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharper detail annotation.",
            "rationale": "Annotation drifted.",
            "annotation_reviewed": True,
        })
        env = self.do_apply(intent)
        report = self.assert_applied_shape(env)
        self.assertEqual((report["doc_version_before"],
                          report["doc_version_after"]), ("0", "1"))
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # Each element's OWN metadata line carries its own new annotation,
        # byte-exact (old fixture values necessarily gone).
        parent_idx = next(i for i, ln in enumerate(before_lines)
                          if f"@id: {PARENT_L1_ID}" in ln)
        child_idx = next(i for i, ln in enumerate(before_lines)
                         if f"@id: {DETAIL_L2_ID}" in ln)
        self.assertEqual(
            after_lines[parent_idx],
            f"<!-- @id: {PARENT_L1_ID} | @annotation: "
            f"Sharper first section annotation. -->")
        self.assertEqual(
            after_lines[child_idx],
            f"<!-- @id: {DETAIL_L2_ID} | @annotation: "
            f"Sharper detail annotation. -->")
        # Diff = EXACTLY three lines: document metadata rebuild + the two
        # element metadata lines; everything else byte-identical.
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines))
                 if a != b]
        self.assertEqual(diffs, sorted([1, parent_idx, child_idx]), diffs)
        # Changelog record: elements field in op order, v0->v1 transition.
        content = read(self.default_changelog_path())
        records = [ln for ln in content.split("\n")[2:] if ln.strip()]
        self.assertEqual(len(records), 1, content)
        match = re.match(RECORD_RE, records[0])
        self.assertIsNotNone(match, records[0])
        (_iid, rec_digest, rec_doc, v_before, v_after, elements,
         _one) = match.groups()
        self.assertEqual(elements.split(","), [PARENT_L1_ID, DETAIL_L2_ID],
                         elements)
        self.assertEqual((v_before, v_after), ("0", "1"))
        self.assertEqual(rec_doc, HOST_DOC_ID)
        self.assertEqual(rec_digest, report["intent_digest"])

    def test_doc_level_annotation_plus_descendant_annotation_lands_one_doc_line(self):
        before_text = read(self.host_path())
        intent = self.annot_intent({
            "op": "replace_annotation",
            "target": {"element_id": HOST_DOC_ID},
            "precondition_hash": ref_hash_of(HOST_DOC_ID),
            "annotation": "Revised host annotation.",
            "rationale": "Doc-level annotation rework.",
            "annotation_reviewed": True,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharper detail annotation.",
            "rationale": "Annotation drifted.",
            "annotation_reviewed": True,
        }, intent_id="intent-doc-and-child")
        env = self.do_apply(intent)
        report = self.assert_applied_shape(env)
        self.assertEqual((report["doc_version_before"],
                          report["doc_version_after"]), ("0", "1"))
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # EXACTLY ONE document-metadata line survives, carrying the new doc
        # annotation + bumped version + changelog stamp in canonical order.
        meta_lines = [i for i, ln in enumerate(after_lines)
                      if ln.startswith(f"<!-- @id: {HOST_DOC_ID}")]
        self.assertEqual(meta_lines, [1], after_lines)
        self.assertEqual(
            after_lines[1],
            f"<!-- @id: {HOST_DOC_ID} | @annotation: Revised host annotation."
            f" | @version: 1 | @changelog: applied intent-doc-and-child -->")
        # The child's own metadata line carries its own new annotation.
        child_idx = next(i for i, ln in enumerate(before_lines)
                         if f"@id: {DETAIL_L2_ID}" in ln)
        self.assertEqual(
            after_lines[child_idx],
            f"<!-- @id: {DETAIL_L2_ID} | @annotation: "
            f"Sharper detail annotation. -->")
        # Everything else byte-identical: diff = exactly the two lines.
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines))
                 if a != b]
        self.assertEqual(diffs, [1, child_idx], diffs)

    def test_rename_label_parent_plus_descendant_annotation_is_allowed(self):
        before_text = read(self.host_path())
        intent = self.annot_intent({
            "op": "rename_label",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "label": "Renamed Section One",
            "rationale": "Label misfits content.",
            "annotation_reviewed": True,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharper detail annotation.",
            "rationale": "Annotation drifted.",
            "annotation_reviewed": True,
        })
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # Heading renamed at its own line; the child keeps its id-bearing
        # metadata line and gains its own new annotation.
        h_idx = before_lines.index("## Section One")
        self.assertEqual(after_lines[h_idx], "## Renamed Section One")
        child_idx = next(i for i, ln in enumerate(before_lines)
                         if f"@id: {DETAIL_L2_ID}" in ln)
        self.assertIn(f"@id: {DETAIL_L2_ID}", after_lines[child_idx])
        self.assertEqual(
            after_lines[child_idx],
            f"<!-- @id: {DETAIL_L2_ID} | @annotation: "
            f"Sharper detail annotation. -->")
        # Diff = exactly three lines: document metadata rebuild, the renamed
        # heading and the child's metadata line — nothing else.
        diffs = [i for i, (a, b) in enumerate(zip(before_lines, after_lines))
                 if a != b]
        self.assertEqual(diffs, sorted([1, h_idx, child_idx]), diffs)

    def test_replace_body_plus_annotation_on_same_element_disjoint_touches(self):
        before_text = read(self.host_path())
        intent = self.annot_intent({
            "op": "replace_body",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "body": "Detail body rewritten alongside its annotation.",
            "rationale": "Body and annotation both stale.",
            "annotation_reviewed": False,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharper detail annotation.",
            "rationale": "Annotation drifted too.",
            "annotation_reviewed": True,
        })
        env = self.do_apply(intent)
        self.assert_applied_shape(env)
        after_lines = read(self.host_path()).splitlines()
        before_lines = before_text.splitlines()
        # The body rewrite EXCLUDES the metadata line (touch sets disjoint),
        # so BOTH edits land on the same element: old body text gone...
        self.assertNotIn("Detail body here.", after_lines)
        self.assertIn("Detail body rewritten alongside its annotation.",
                      after_lines)
        # ...and the metadata line carries the NEW annotation (not replaced
        # by the body, not the old value).
        c_idx = next(i for i, ln in enumerate(before_lines)
                     if f"@id: {DETAIL_L2_ID}" in ln)
        self.assertEqual(
            after_lines[c_idx],
            f"<!-- @id: {DETAIL_L2_ID} | @annotation: "
            f"Sharper detail annotation. -->")
        # Nothing but that element's block plus the doc rebuild moved: the
        # H1 and Section Two survive byte-identical from their neighbours.
        sec_two = before_lines.index("## Section Two")
        self.assertEqual(
            after_lines[after_lines.index("## Section Two"):],
            before_lines[sec_two:])
        self.assertEqual(after_lines[0], before_lines[0])
        self.assertEqual(after_lines[2], before_lines[2])  # intro paragraph

    def test_two_annotations_on_one_element_refuse_naming_both_ops(self):
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        intent = self.annot_intent({
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "First attempt wins?",
            "rationale": "Contradictory on purpose.",
            "annotation_reviewed": True,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Second claim on the same line.",
            "rationale": "Contradictory on purpose.",
            "annotation_reviewed": True,
        })
        # Schema-valid with genuine hashes: prepare succeeds (it has NO
        # overlap gate); only apply may refuse — same pattern as
        # TestOverlappingOpsInconsistent.
        prep_env, violations = prepare_envelope(self.root, intent)
        self.assertEqual(violations, [])
        self.assertTrue(prep_env["ok"], f"prepare over overlap intent: {prep_env}")
        from docassist.write import apply as apply_fn
        env = apply_fn(self.root, CORPUS, intent,
                       prep_env["report"]["intent_digest"],
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "INCONSISTENT")
        msg = env["error"]["message"]
        self.assertIn("ops[0]", msg)
        self.assertIn("ops[1]", msg)
        # Zero writes: snapshot/dir names unchanged, no changelog file.
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(dir_names(os.path.dirname(self.host_path())),
                         before_names)
        self.assertFalse(os.path.exists(self.default_changelog_path()))

    def test_delete_parent_plus_descendant_annotation_stays_refused(self):
        before = tree_snapshot(self.root)
        before_names = dir_names(os.path.dirname(self.host_path()))
        intent = self.annot_intent({
            "op": "delete",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": ref_hash_of(PARENT_L1_ID),
            "rationale": "Remove the whole branch.",
            "annotation_reviewed": False,
        }, {
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "Sharpen a doomed child anyway.",
            "rationale": "Contradictory on purpose.",
            "annotation_reviewed": True,
        })
        # Same digest flow as TestOverlappingOpsInconsistent: real prepare
        # passes, apply must refuse — delete keeps its FULL span (deletes
        # everything inside → covers the descendant's metadata line).
        prep_env, violations = prepare_envelope(self.root, intent)
        self.assertEqual(violations, [])
        self.assertTrue(prep_env["ok"], f"prepare over overlap intent: {prep_env}")
        from docassist.write import apply as apply_fn
        env = apply_fn(self.root, CORPUS, intent,
                       prep_env["report"]["intent_digest"],
                       _mint_override=lambda taken: MINTED_TEST_ID)
        self.assert_error(env, "INCONSISTENT")
        msg = env["error"]["message"]
        self.assertIn("ops[0]", msg)
        self.assertIn("ops[1]", msg)
        self.assert_failure_hygiene(before, read(self.host_path()), False,
                                    before_names)


if __name__ == "__main__":
    unittest.main()
