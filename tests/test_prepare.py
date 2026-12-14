"""Behavior tests for ``docassist.write.prepare`` — the read-only S3a operation.

Contract under test (target-task.md §Prepare behavior steps 1–10, error codes,
§Operator decisions D-S3-1..4):

    prepare(root, corpus, intent_dict, *, class_map=(), corpus_roots=(), changelog=None)

(a) SUCCESS shape: envelope ok=true, index {"status": "fresh"}, report with
    EXACTLY {report_id, corpus, doc_id, doc_version_before, doc_version_after,
    elements, summary_lines, audit, preconditions, intent_digest, status},
    status=="prepared"; one element entry per op kind whose keys are a subset of
    {id,kind,label,annotation_before?,annotation_after?,change_kind,one_line}
    (mint entries carry id=null, kind=null, label=op.label,
    annotation_after=op.annotation, change_kind="mint", one_line from
    rationale); summary_lines <= 7; doc_version_after = str(int(before)+1)
    with absent version counted as "0"; top-level audit == report.audit.findings.

(b) NEGATIVES, each its own code: MALFORMED_INTENT (schema violations incl.
    empty ops/intent_id), ID_UNRESOLVED (missing doc/target, foreign-doc
    duplicate @id ambiguity), STALE_PRECONDITION (body edited after hash
    computation — message names the element id; base_version mismatch — message
    names base_version), ANNOTATION_UNREVIEWED (replace_annotation/rename_label/
    mint with annotation_reviewed=false; body-only ops stay fine with false),
    MULTI_DOC_UNSUPPORTED (op targeting an element of another document —
    message names BOTH ids), OUT_OF_CORPUS first on a missing root, INDEX_STALE
    over a diverged cache (message names reindex), PARSE_ERROR for a broken
    metadata line in the target document's file.

(c) AUDIT scope: findings come from the TARGET document only — a dangling token
    planted in a FOREIGN document never reaches the report; unaddressed codes
    are advisory and never block (ok stays true); every audit entry keeps
    exactly five keys.

(d) READ-ONLY: the full tree snapshot (os.walk rel paths + sha256 content) is
    byte-identical before/after EVERY prepare call; no .docassist/ appears when
    no cache existed. Even failing prepares write nothing.

(e) CHANGELOG (D-S3-1/A): <root>/CHANGELOGS/<corpus>.md present WITHOUT any @id
    must neither crash prepare nor surface its findings in the report.

Fixture tokens are generated programmatically via mk_id (distinct salts,
fail-fast pairwise uniqueness assert over ALL constants of this module, literals
checked through ID_RE at import). The imports resolve only after slice S3a
lands — red until then.
"""

import hashlib
import os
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
# Distinct salts in 1..30 (mk_id bodies collide mod 32 otherwise); the
# fail-fast guard below enforces pairwise uniqueness of EVERY declared token.

HOST_DOC_ID = mk_id("D-", 1)     # the prepared document
PARENT_L1_ID = mk_id("E-", 14)   # L1 with a Detail L2 child — replace_body/mint parent
DETAIL_L2_ID = mk_id("E-", 12)   # L2 child — delete / replace_annotation targets
SECOND_L1_ID = mk_id("E-", 7)    # standalone L1 — rename_label target
FOREIGN_DOC_ID = mk_id("D-", 15) # foreign document inside the same root
FOREIGN_EL_ID = mk_id("E-", 8)   # live element owned by FOREIGN_DOC_ID
DUP_AMBIG_ID = mk_id("E-", 17)   # the id claimed twice by ONE document (ambiguity)
RETIRED_ROOT_ID = mk_id("E-", 30)  # retired id with a live successor in HOST_DOC
ALIAS_SUCCESSOR_ID = mk_id("E-", 20) # live element claiming RETIRED_ROOT_ID
DEAD_TOKEN = mk_id("E-", 31)        # well-formed id resolving nowhere

_ALL_FIXTURE_IDS = (
    HOST_DOC_ID, PARENT_L1_ID, DETAIL_L2_ID, SECOND_L1_ID,
    FOREIGN_DOC_ID, FOREIGN_EL_ID, DUP_AMBIG_ID,
    RETIRED_ROOT_ID, ALIAS_SUCCESSOR_ID, DEAD_TOKEN,
)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

CORPUS = "project-spec"

GOOD_HASH = "a" * 64  # well-formed placeholder 64-hex hash

REPORT_KEYS_EXACT = {
    "report_id", "corpus", "doc_id", "doc_version_before", "doc_version_after",
    "elements", "summary_lines", "audit", "preconditions", "intent_digest",
    "status",
}
ELEMENT_KEYS_ALLOWED = {
    "id", "kind", "label", "annotation_before", "annotation_after",
    "change_kind", "one_line",
}
AUDIT_KEYS_EXACT = {"code", "severity", "message", "element_id", "line"}
RPT_RE = r"^RPT-[0-9A-HJ-KM-NP-TV-Z]{10}$"

# -- Fixture documents --------------------------------------------------------

HOST_DOC = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.

### Detail
<!-- @id: {DETAIL_L2_ID} | @annotation: detail annot -->

Detail body here.

## Section Two
<!-- @id: {SECOND_L1_ID} | @annotation: second section -->

Second body.
"""

HOST_DOC_VERSIONED = f"""# Host Doc
<!-- @id: {HOST_DOC_ID} | @annotation: host annot | @version: 4 -->

Intro paragraph.

## Section One
<!-- @id: {PARENT_L1_ID} | @annotation: first section -->

Body of section one.
"""

FOREIGN_DOC = f"""# Foreign Doc
<!-- @id: {FOREIGN_DOC_ID} | @annotation: unrelated neighbour -->

## Foreign Element
<!-- @id: {FOREIGN_EL_ID} | @annotation: lives in the foreign document -->

Foreign body cites {DEAD_TOKEN}.
"""

DUP_AMBIG_DOC = f"""# Dup Ambig Doc
<!-- @id: {HOST_DOC_ID} | @annotation: claims the doubled id twice -->

## Claim A
<!-- @id: {DUP_AMBIG_ID} | @annotation: first claimant of the doubled id -->

Body A.

## Claim B
<!-- @id: {DUP_AMBIG_ID} | @annotation: also claims the doubled id -->

Body B.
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


def subtree_hash_for(text: str, pick) -> str:
    """Canonical subtree hash of *pick*(document) of parsed *text*.

    Uses the implementation seam itself when available (single source of the
    canonical form, D-S3-3); the hash VALUES their stability/sensitivity is
    pinned in tests/test_intent.py against a literal reference.
    """
    from docassist.intent import subtree_hash
    from docassist.tree import parse_document

    result = parse_document(text, path="docs/host.md")
    assert result.document is not None
    return subtree_hash(pick(result.document))


def ref_hash_of(element_id: str, text: str = None) -> str:
    """Reference precondition hash of the element *element_id* in the default
    fixture tree (or a custom *text*)."""
    def pick(doc):
        from docassist.read import _iter_elements
        for el in _iter_elements(doc):
            if el.id == element_id:
                return el
        raise AssertionError(f"element {element_id} missing from fixture tree")
    return subtree_hash_for(text or HOST_DOC, pick)


class PrepareFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, "corpus")
        os.makedirs(self.root, exist_ok=True)
        self.make_file("docs/host.md", HOST_DOC)

    # -- helpers ------------------------------------------------------------

    def make_file(self, rel_path: str, content: str) -> None:
        write(os.path.join(self.root, *rel_path.split("/")), content)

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

    def do_prepare(self, intent=None, **kwargs):
        from docassist.write import prepare

        kwargs.setdefault("class_map", ())
        kwargs.setdefault("corpus_roots", ())
        return prepare(self.root, CORPUS,
                       intent if intent is not None else self.intent(), **kwargs)

    def assert_error(self, env, code: str):
        self.assertFalse(env["ok"])
        self.assertEqual(env["error"]["code"], code)
        self.assertIsInstance(env["error"]["message"], str)
        self.assertTrue(env["error"]["message"].strip())

    def assert_report_shape(self, env):
        self.assertTrue(env["ok"], f"prepare failed: {env}")
        self.assertEqual(env["corpus"], {"label": CORPUS, "root": self.root})
        self.assertEqual(env["index"], {"status": "fresh"})
        report = env["report"]
        self.assertEqual(set(report.keys()), REPORT_KEYS_EXACT)
        self.assertRegex(report["report_id"], RPT_RE)
        self.assertEqual(report["corpus"], CORPUS)
        self.assertEqual(report["doc_id"], HOST_DOC_ID)
        self.assertEqual(report["status"], "prepared")
        self.assertLessEqual(len(report["summary_lines"]), 7)
        self.assertIsInstance(report["summary_lines"], list)
        for line in report["summary_lines"]:
            self.assertIsInstance(line, str)
        self.assertRegex(report["intent_digest"], r"^[0-9a-f]{64}$")
        # Top-level audit mirrors the report findings exactly.
        self.assertEqual(env["audit"], report["audit"]["findings"])
        for entry in env["audit"] + report["audit"]["findings"]:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)
        return report

    def codes_in(self, entries) -> list:
        return [e["code"] for e in entries]


class TestPrepareSuccess(PrepareFixture):
    def test_replace_body_success_envelope_and_version_bump_from_zero(self):
        before = tree_snapshot(self.root)
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        self.assertEqual(report["doc_version_before"], "0")  # absent version counts as 0
        self.assertEqual(report["doc_version_after"], "1")
        self.assertEqual(len(report["elements"]), 1)
        el = report["elements"][0]
        self.assertTrue(set(el.keys()) <= ELEMENT_KEYS_ALLOWED, el)
        self.assertEqual(el["id"], PARENT_L1_ID)
        self.assertEqual(el["kind"], "L1")
        self.assertEqual(el["label"], "Section One")
        self.assertEqual(el["annotation_before"], "first section")
        self.assertEqual(el["annotation_after"], "first section")  # unchanged by a body op
        self.assertEqual(el["change_kind"], "replace_body")
        self.assertIsInstance(el["one_line"], str)
        self.assertTrue(el["one_line"].strip())
        # Preconditions mirror every resolved op target.
        self.assertEqual(len(report["preconditions"]), 1)
        pre = report["preconditions"][0]
        self.assertEqual(pre.get("element_id"), PARENT_L1_ID)
        self.assertEqual(pre["precondition_hash"], ref_hash_of(PARENT_L1_ID))
        # Nothing was written anywhere.
        self.assertEqual(tree_snapshot(self.root), before)

    def test_versioned_document_counts_current_int_plus_one(self):
        self.make_file("docs/host.md", HOST_DOC_VERSIONED)
        intent = self.intent()
        intent["base_version"] = "4"
        intent["ops"][0]["precondition_hash"] = ref_hash_of(
            PARENT_L1_ID, HOST_DOC_VERSIONED)
        env = self.do_prepare(intent)
        report = self.assert_report_shape(env)
        self.assertEqual(report["doc_version_before"], "4")
        self.assertEqual(report["doc_version_after"], "5")

    def test_base_version_mismatch_is_stale_precondition_naming_base_version(self):
        self.make_file("docs/host.md", HOST_DOC_VERSIONED)
        intent = self.intent(base_version="3")
        env = self.do_prepare(intent)
        self.assert_error(env, "STALE_PRECONDITION")
        self.assertIn("base_version", env["error"]["message"])

    def test_all_five_op_kinds_each_contribute_an_element_entry(self):
        # One intent exercising every non-mint op kind plus a separate mint op.
        body_ops = [
            {
                "op": "replace_body",
                "target": {"element_id": PARENT_L1_ID},
                "precondition_hash": ref_hash_of(PARENT_L1_ID),
                "body": "Rewritten body.",
                "rationale": "Stale text.",
                "annotation_reviewed": False,
            },
            {
                "op": "replace_annotation",
                "target": {"element_id": DETAIL_L2_ID},
                "precondition_hash": ref_hash_of(DETAIL_L2_ID),
                "annotation": "Sharper detail annotation.",
                "rationale": "Annotation drifted.",
                "annotation_reviewed": True,
            },
            {
                "op": "rename_label",
                "target": {"element_id": SECOND_L1_ID},
                "precondition_hash": ref_hash_of(SECOND_L1_ID),
                "label": "Renamed Section Two",
                "rationale": "Label misfits content.",
                "annotation_reviewed": True,
            },
            {
                "op": "delete",
                "target": {"element_id": DETAIL_L2_ID},
                "precondition_hash": ref_hash_of(DETAIL_L2_ID),
                "rationale": "Obsolete subsection.",
                "annotation_reviewed": False,
            },
            {
                "op": "mint",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": ref_hash_of(HOST_DOC_ID),
                "label": "Fresh Section",
                "annotation": "Annotation of the new section.",
                "body": "Body of the new section.",
                "rationale": "Topic needs its own section.",
                "annotation_reviewed": True,
            },
        ]
        intent = self.intent(ops=body_ops)
        env = self.do_prepare(intent)
        report = self.assert_report_shape(env)
        kinds = [el.get("change_kind") for el in report["elements"]]
        self.assertEqual(sorted(kinds), ["delete", "mint", "rename_label",
                                         "replace_annotation", "replace_body"])
        for el in report["elements"]:
            self.assertTrue(set(el.keys()) <= ELEMENT_KEYS_ALLOWED, el)

        minted = next(el for el in report["elements"] if el["change_kind"] == "mint")
        self.assertIsNone(minted["id"])
        self.assertIsNone(minted["kind"])
        self.assertEqual(minted["label"], "Fresh Section")
        self.assertEqual(minted["annotation_after"], "Annotation of the new section.")
        self.assertEqual(minted["one_line"], "Topic needs its own section.")

        renamed = next(el for el in report["elements"]
                       if el["change_kind"] == "rename_label")
        self.assertEqual(renamed["label"], "Renamed Section Two")
        replaced_ann = next(el for el in report["elements"]
                            if el["change_kind"] == "replace_annotation")
        self.assertEqual(replaced_ann["annotation_before"], "detail annot")
        self.assertEqual(replaced_ann["annotation_after"], "Sharper detail annotation.")

        # Preconditions carry every op target: element ids for the four direct
        # ops and the parent identity for the mint op.
        pres = report["preconditions"]
        self.assertEqual(len(pres), 5)
        parents = [p for p in pres if p.get("parent_id") == HOST_DOC_ID]
        self.assertEqual(len(parents), 1)
        self.assertEqual(parents[0].get("paragraph_ordinal"), 0)
        for pre in pres:
            self.assertTrue({"element_id", "parent_id"} & set(pre.keys()), pre)

    def test_summary_lines_capped_at_seven_for_many_ops(self):
        many = [
            {
                "op": "replace_body",
                "target": {"element_id": element_id},
                "precondition_hash": ref_hash_of(element_id),
                "body": f"Body variant {i}.",
                "rationale": f"Reason number {i} long enough to need truncation.",
                "annotation_reviewed": False,
            }
            for i, element_id in enumerate(
                (PARENT_L1_ID, DETAIL_L2_ID, SECOND_L1_ID, PARENT_L1_ID,
                 DETAIL_L2_ID, SECOND_L1_ID, PARENT_L1_ID, DETAIL_L2_ID)
            )
        ]
        env = self.do_prepare(self.intent(ops=many))
        report = self.assert_report_shape(env)
        self.assertLessEqual(len(report["summary_lines"]), 7)

    def test_retired_alias_target_resolves_to_the_live_successor(self):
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
        env = self.do_prepare(intent)
        report = self.assert_report_shape(env)
        el = report["elements"][0]
        self.assertEqual(el["id"], ALIAS_SUCCESSOR_ID)  # the LIVE successor is reported


class TestPrepareMalformedIntent(PrepareFixture):
    def test_empty_ops_is_malformed(self):
        env = self.do_prepare(self.intent(ops=[]))
        self.assert_error(env, "MALFORMED_INTENT")

    def test_empty_intent_id_is_malformed(self):
        env = self.do_prepare(self.intent(intent_id=""))
        self.assert_error(env, "MALFORMED_INTENT")

    def test_unknown_top_level_key_is_malformed(self):
        env = self.do_prepare(self.intent(extra_field=1))
        self.assert_error(env, "MALFORMED_INTENT")

    def test_bad_doc_id_form_is_malformed(self):
        env = self.do_prepare(self.intent(doc_id="D-nope"))
        self.assert_error(env, "MALFORMED_INTENT")

    def test_bad_precondition_hash_hex_is_malformed(self):
        intent = self.intent()
        intent["ops"][0]["precondition_hash"] = "zz" + GOOD_HASH[2:]
        env = self.do_prepare(intent)
        self.assert_error(env, "MALFORMED_INTENT")

    def test_negative_paragraph_ordinal_is_malformed(self):
        intent = self.intent(ops=[{
            "op": "mint",
            "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": -1},
            "precondition_hash": GOOD_HASH,
            "label": "L", "annotation": "A", "body": "B",
            "rationale": "R", "annotation_reviewed": True,
        }])
        env = self.do_prepare(intent)
        self.assert_error(env, "MALFORMED_INTENT")

    def test_payload_not_a_dict_is_malformed(self):
        env = self.do_prepare(["not", "an", "intent"])
        self.assert_error(env, "MALFORMED_INTENT")

    def test_second_op_violation_message_names_the_indexed_path(self):
        intent = self.intent()
        intent["ops"].append({
            "op": "polish",  # unknown kind
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": GOOD_HASH,
            "rationale": "R", "annotation_reviewed": False,
        })
        env = self.do_prepare(intent)
        self.assert_error(env, "MALFORMED_INTENT")
        self.assertIn("ops[1]", env["error"]["message"])


class TestPrepareUnresolvedAndAmbiguous(PrepareFixture):
    def test_missing_doc_id_yields_id_unresolved_naming_it(self):
        env = self.do_prepare(self.intent(doc_id=DEAD_TOKEN.replace("E-", "D-")))
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(DEAD_TOKEN.replace("E-", "D-"), env["error"]["message"])

    def test_missing_element_target_yields_id_unresolved_naming_it(self):
        intent = self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": DEAD_TOKEN},
            "precondition_hash": GOOD_HASH,
            "body": "x", "rationale": "R", "annotation_reviewed": False,
        }])
        env = self.do_prepare(intent)
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(DEAD_TOKEN, env["error"]["message"])

    def test_duplicate_id_within_target_document_is_id_unresolved(self):
        # Two live claims of the SAME id inside ONE document: exact-id
        # resolution is ambiguous -> ID_UNRESOLVED (message names the id).
        # The duplicate document carries its own D- id, and its SECOND_L1_ID
        # claim would be foreign to the host doc anyway — DUP_AMBIG_ID lives
        # twice in this file only.
        dup_doc = DUP_AMBIG_DOC.replace(HOST_DOC_ID, mk_id("D-", 2), 1)
        self.make_file("dups/doc.md", dup_doc)
        env = self.do_prepare(self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": DUP_AMBIG_ID},
            "precondition_hash": GOOD_HASH,
            "body": "x", "rationale": "R", "annotation_reviewed": False,
        }]))
        self.assert_error(env, "ID_UNRESOLVED")
        self.assertIn(DUP_AMBIG_ID, env["error"]["message"])


class TestPrepareStalePrecondition(PrepareFixture):
    def test_body_edit_after_hash_computation_yields_stale_naming_the_id(self):
        intent = self.intent()  # hash computed against the pristine tree
        self.make_file("docs/host.md",
                       HOST_DOC.replace("Body of section one.",
                                        "Edited AFTER the hash was computed."))
        env = self.do_prepare(intent)
        self.assert_error(env, "STALE_PRECONDITION")
        self.assertIn(PARENT_L1_ID, env["error"]["message"])

    def test_annotation_edit_flips_subtree_hash_too(self):
        intent = self.intent(ops=[{
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "New annotation.",
            "rationale": "Refresh.", "annotation_reviewed": True,
        }])
        self.make_file("docs/host.md",
                       HOST_DOC.replace("@annotation: detail annot", "@annotation: tampered"))
        env = self.do_prepare(intent)
        self.assert_error(env, "STALE_PRECONDITION")
        self.assertIn(DETAIL_L2_ID, env["error"]["message"])

    def test_whitespace_only_edit_keeps_preconditions_fresh(self):
        # D-S3-3 stability must hold end-to-end: trailing whitespace added to
        # the body does NOT break the precondition check.
        self.make_file("docs/host.md",
                       HOST_DOC.replace("Body of section one.",
                                        "Body of section one.    "))
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        self.assertEqual(report["preconditions"][0]["precondition_hash"],
                         ref_hash_of(PARENT_L1_ID))


class TestPrepareAnnotationReviewed(PrepareFixture):
    def annotated_intent(self, op_obj) -> dict:
        return self.intent(ops=[op_obj])

    def test_replace_annotation_without_review_is_rejected(self):
        env = self.do_prepare(self.annotated_intent({
            "op": "replace_annotation",
            "target": {"element_id": DETAIL_L2_ID},
            "precondition_hash": ref_hash_of(DETAIL_L2_ID),
            "annotation": "X", "rationale": "R", "annotation_reviewed": False,
        }))
        self.assert_error(env, "ANNOTATION_UNREVIEWED")

    def test_rename_label_without_review_is_rejected(self):
        env = self.do_prepare(self.annotated_intent({
            "op": "rename_label",
            "target": {"element_id": SECOND_L1_ID},
            "precondition_hash": ref_hash_of(SECOND_L1_ID),
            "label": "L", "rationale": "R", "annotation_reviewed": False,
        }))
        self.assert_error(env, "ANNOTATION_UNREVIEWED")

    def test_mint_without_review_is_rejected(self):
        env = self.do_prepare(self.annotated_intent({
            "op": "mint",
            "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
            "precondition_hash": ref_hash_of(HOST_DOC_ID),
            "label": "L", "annotation": "A", "body": "B",
            "rationale": "R", "annotation_reviewed": False,
        }))
        self.assert_error(env, "ANNOTATION_UNREVIEWED")

    def test_body_only_ops_do_not_require_review(self):
        for op_extra in (
            ({"op": "replace_body", "body": "B"}, False),
            ({"op": "delete"}, False),
        ):
            extra, reviewed = op_extra
            obj = {
                "op": extra.pop("op"),
                "target": {"element_id": PARENT_L1_ID},
                "precondition_hash": ref_hash_of(PARENT_L1_ID),
                "rationale": "R",
                "annotation_reviewed": reviewed,
            }
            obj.update(extra)
            env = self.do_prepare(self.annotated_intent(obj))
            self.assertTrue(env["ok"], f"{obj['op']} must pass without review: {env}")


class TestPrepareMultiDoc(PrepareFixture):
    def test_op_on_foreign_documents_element_yields_multi_doc_both_ids(self):
        self.make_file("foreign/doc.md", FOREIGN_DOC)
        env = self.do_prepare(self.intent(ops=[{
            "op": "replace_body",
            "target": {"element_id": FOREIGN_EL_ID},
            "precondition_hash": GOOD_HASH,
            "body": "x", "rationale": "R", "annotation_reviewed": False,
        }]))
        self.assert_error(env, "MULTI_DOC_UNSUPPORTED")
        msg = env["error"]["message"]
        self.assertIn(FOREIGN_DOC_ID, msg)
        self.assertIn(HOST_DOC_ID, msg)

    def test_foreign_id_inside_the_intent_is_rejected_as_multi_doc(self):
        # The schema has room for NO foreign doc key: an unknown one naming a
        # real foreign document is rejected (MALFORMED_INTENT for the unknown
        # key; the contract forbids silent acceptance either way).
        env = self.do_prepare(self.intent(doc_id_other=FOREIGN_DOC_ID))
        self.assert_error(env, "MALFORMED_INTENT")


class TestPrepareCorpusGates(PrepareFixture):
    def test_nonexistent_root_yields_out_of_corpus_first(self):
        from docassist.write import prepare

        env = prepare(os.path.join(self._tmp.name, "nope"), CORPUS,
                      self.intent(), class_map=(), corpus_roots=())
        self.assert_error(env, "OUT_OF_CORPUS")

    def test_diverged_cache_yields_index_stale_naming_reindex(self):
        from docassist.read import reindex

        rebuilt = reindex(self.root, CORPUS)
        self.assertTrue(rebuilt["ok"])
        self.make_file("docs/host.md", HOST_DOC + "\nDrift appended after caching.\n")
        env = self.do_prepare()
        self.assert_error(env, "INDEX_STALE")
        self.assertIn("reindex", env["error"]["message"].lower())

    def test_matching_cache_lets_prepare_proceed(self):
        from docassist.read import reindex

        self.assertTrue(reindex(self.root, CORPUS)["ok"])
        env = self.do_prepare()
        self.assertTrue(env["ok"], f"fresh-cache prepare must succeed: {env}")

    def test_parse_error_in_target_document_file_blocks_prepare(self):
        self.make_file("docs/host.md", BROKEN_META_DOC)
        env = self.do_prepare(self.intent(doc_id=HOST_DOC_ID))
        self.assert_error(env, "PARSE_ERROR")


class TestPrepareAuditScope(PrepareFixture):
    def dangling_host(self, dead_in: str = DEAD_TOKEN) -> str:
        # The token goes into Section Two's body so the target document itself
        # carries exactly ONE DANGLING_REFERENCE finding. (The document-level
        # block also scans — same element, deduped by (token, element_id).)
        return HOST_DOC.replace("Second body.", f"Second body citing {dead_in}.")

    def test_findings_of_the_target_document_surface_in_the_report(self):
        self.make_file("docs/host.md", self.dangling_host())
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        codes = self.codes_in(report["audit"]["findings"])
        self.assertIn("DANGLING_REFERENCE", codes)
        self.assertIn("DANGLING_REFERENCE", report["audit"]["unaddressed"])

    def test_foreign_document_findings_never_reach_the_report(self):
        self.make_file("docs/host.md", self.dangling_host())
        self.make_file("foreign/doc.md", FOREIGN_DOC)  # carries its OWN dangling token
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        dangling = [e for e in report["audit"]["findings"]
                    if e["code"] == "DANGLING_REFERENCE"]
        self.assertTrue(dangling, "the target doc's own dangling finding must surface")
        # Exactly one dangling finding: the foreign document cites the SAME
        # dead token, but findings of other documents are never included.
        self.assertEqual(len(dangling), 1)
        self.assertEqual(dangling[0]["element_id"], SECOND_L1_ID)
        # No entry anywhere in the report binds to the foreign element.
        for entry in report["audit"]["findings"]:
            self.assertNotEqual(entry["element_id"], FOREIGN_EL_ID)

    def test_findings_never_block_success(self):
        self.make_file("docs/host.md", self.dangling_host())
        env = self.do_prepare()
        self.assertTrue(env["ok"])  # advisory findings: ok stays true
        report = env["report"]
        self.assertGreaterEqual(len(report["audit"]["findings"]), 1)

    def test_every_audit_entry_keeps_exactly_five_keys(self):
        self.make_file("docs/host.md", self.dangling_host())
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        entries = report["audit"]["findings"] + env["audit"]
        self.assertTrue(entries)
        for entry in entries:
            self.assertEqual(set(entry.keys()), AUDIT_KEYS_EXACT)


class TestPrepareIsReadOnly(PrepareFixture):
    def test_successful_prepare_writes_nothing_anywhere(self):
        before = tree_snapshot(self.root)
        env = self.do_prepare()
        self.assertTrue(env["ok"])
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".docassist")))

    def test_failing_prepare_also_writes_nothing(self):
        before = tree_snapshot(self.root)
        env = self.do_prepare(self.intent(base_version="99"))
        self.assertFalse(env["ok"])
        self.assertEqual(tree_snapshot(self.root), before)

    def test_explicit_changelog_path_outside_root_is_ignored_gracefully(self):
        outside = os.path.join(self._tmp.name, "outside.md")
        write(outside, "# External Log\nNo identifier metadata here.\n")
        env = self.do_prepare(changelog=outside)
        self.assertTrue(env["ok"], f"changelog kwarg must be accepted: {env}")

    def test_default_changelog_document_without_id_neither_crashes_nor_surfaces_findings(self):
        # D-S3-1/A: <root>/CHANGELOGS/<corpus>.md exists WITHOUT any @id. It is
        # not addressable by doc_id, so the scan skips it (no H1-less-id crash
        # contract); whatever class rules apply, its own MISSING_* findings must
        # NEVER appear in the prepared report.
        changelog_text = """# Project Changelog
Notes of record without identifier metadata.

## v0.1 Notes
Initial capture prose.
"""
        self.make_file("CHANGELOGS/project-spec.md", changelog_text)
        env = self.do_prepare()
        report = self.assert_report_shape(env)
        messages = " || ".join(e["message"] for e in report["audit"]["findings"])
        for phrase in ("Changelog", "v0.1 Notes"):
            self.assertNotIn(phrase, messages)

    def test_changelog_kwarg_matches_default_location_when_given_explicitly(self):
        changelog_text = """# Explicit Changelog Path
Prose without identifiers.
"""
        self.make_file("CHANGELOGS/project-spec.md", changelog_text)
        explicit = os.path.join(self.root, "CHANGELOGS", "project-spec.md")
        env = self.do_prepare(changelog=explicit)
        self.assertTrue(env["ok"], f"explicit changelog path must be accepted: {env}")


if __name__ == "__main__":
    unittest.main()
