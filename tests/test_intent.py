"""Tests for the S3a element-intent module (``docassist/intent.py``).

Contract under test (target-task.md §Intent schema, decisions D-S3-1..4,
§Prepare behavior steps 1/7/8):

(a) Schema validation: ``validate_intent(payload) -> list[(path, reason)]`` —
    an EMPTY list iff the payload satisfies the intent schema exactly; every
    violation yields ONE entry whose path names the violated location (e.g.
    ``ops[1].precondition_hash``) and whose reason is non-empty. Covered
    violations: empty/non-string intent_id, missing top-level fields, unknown
    top-level key, corpus not a string, doc_id outside the valid D- id form,
    base_version not a string, ops not a list, empty ops, ops[i] not an object,
    unknown op kind, body-only op with {parent_id, paragraph_ordinal} target,
    insert_after without ordinal, negative paragraph_ordinal, bad precondition
    hash (length/hex case), per-op required field missing/wrong type, extra op
    keys, annotation_reviewed not a bool.

(b) Canonical subtree hash (D-S3-3): sha256 hex of the canonical JSON
    serialization (``sort_keys=True, separators=(",",":"), ensure_ascii=False``,
    utf-8) of the target element SUBTREE — label + annotation + normalized body
    blocks (strip trailing whitespace per line, strip leading/trailing blank
    lines, blocks joined with "\\n\\n") + ordered child ids recursively.
    - STABILITY: whitespace-only edits of bodies (trailing spaces/tabs on body
      lines, extra blank lines between paragraphs) never change the hash;
    - SENSITIVITY: any label / annotation / body-word / child-id-or-order
      change flips it;
    - one EXACT deterministic reference value is pinned for a fixed tree.
    # AMBIGUOUS: D-S3-3 lists "ordered child IDs (recursively)" among the
    serialized parts while also saying "body blocks"; the test pins the literal
    reading — every subtree node serializes {id,label,annotation,body_blocks,
    children[...]} (ids on EVERY node, recursively) — the only reading where
    child order AND recursive descendant bodies can both matter. Implementers
    must match this exact canonical shape.

(c) ``intent_digest(intent_dict, preimages) -> str``: sha256 hex over canonical
    JSON of ``{"intent": <normalized intent dict>, "preimages": sorted list of
    recomputed {element_id|parent_id, hash} entries}``. Deterministic (same
    inputs -> same digest regardless of dict insertion order), sensitive to any
    ops field change and to any preimage change.

(d) ``mint_report_id() -> str``: format ``RPT-[0-9A-HJ-KM-NP-TV-Z]{10}``
    (Crockford Base32 suffix reusing mint.CROCKFORD_ALPHABET + secrets); 200
    mints are pairwise unique.

Fixture tokens are generated programmatically via mk_id (the S2 salt-collision
lesson applies: distinct salts in 1..30, pairwise-uniqueness fail-fast assert
over ALL constants of this module, literals checked through ID_RE at import).
The imports resolve only after slice S3a lands — red until then.
"""

import hashlib
import json
import unittest

from docassist.intent import intent_digest, mint_report_id, subtree_hash, validate_intent
from docassist.metadata import ID_RE
from docassist.tree import parse_document


def mk_id(prefix: str, salt: int) -> str:
    """Deterministic, alphabet-checked D1-A token: prefix + 10 valid chars."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # excludes I, L, O, U
    body = "".join(alphabet[(salt * (i + 3) + i * 11) % len(alphabet)] for i in range(10))
    token = prefix + body
    assert ID_RE.match(token), f"fixture id generation broke: {token!r}"
    return token


# -- Fixture identifiers -------------------------------------------------------
# mk_id's body depends on the salt only mod 32, so every fixture takes a
# DISTINCT salt in 1..30 and the fail-fast guard below enforces that no two
# declared tokens (any prefix included) are identical — lesson of S2
# iteration 1 (silent mod-32 collisions caught only after the fact).

HOST_DOC_ID = mk_id("D-", 1)     # document hosting the prepared elements
PARENT_L1_ID = mk_id("E-", 14)   # L1 holding the Detail L2 child
DETAIL_L2_ID = mk_id("E-", 12)   # L2 child of PARENT_L1_ID
SECOND_L1_ID = mk_id("E-", 7)    # second L1 of the host document

# Fail-fast (S2 lesson): no two declared fixture tokens may be identical,
# whatever their prefix — a mod-32 salt twin would otherwise slip through.
_ALL_FIXTURE_IDS = (HOST_DOC_ID, PARENT_L1_ID, DETAIL_L2_ID, SECOND_L1_ID)
assert len(_ALL_FIXTURE_IDS) == len(set(_ALL_FIXTURE_IDS)), \
    f"fixture id collision among {sorted(_ALL_FIXTURE_IDS)}"

GOOD_HASH = "a" * 64             # well-formed placeholder 64-hex hash

BODY_HEX = ("0123456789abcdef" * 4)  # exactly 64 lowercase hex chars


class TestValidateIntentWellFormed(unittest.TestCase):
    """A fully valid intent yields NO violation entries at all."""

    def base_intent(self) -> dict:
        return {
            "intent_id": "intent-0001",
            "corpus": "project-spec",
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rewrite one section body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": GOOD_HASH,
                    "body": "New section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }

    def test_valid_minimal_replace_body_intent_yields_empty_violations(self):
        self.assertEqual(validate_intent(self.base_intent()), [])

    def test_valid_annotation_ops_with_reviewed_true_yield_no_violations(self):
        intent = self.base_intent()
        intent["ops"] = [
            {
                "op": "replace_annotation",
                "target": {"element_id": DETAIL_L2_ID},
                "precondition_hash": GOOD_HASH,
                "annotation": "Refined detail annotation.",
                "rationale": "Annotation drifted from content.",
                "annotation_reviewed": True,
            },
            {
                "op": "rename_label",
                "target": {"element_id": SECOND_L1_ID},
                "precondition_hash": GOOD_HASH,
                "label": "Renamed Section",
                "rationale": "Label no longer matches content.",
                "annotation_reviewed": True,
            },
        ]
        self.assertEqual(validate_intent(intent), [])

    def test_valid_delete_and_mint_ops_yield_no_violations(self):
        intent = self.base_intent()
        intent["ops"] = [
            {
                "op": "delete",
                "target": {"element_id": DETAIL_L2_ID},
                "precondition_hash": GOOD_HASH,
                "rationale": "Obsolete detail.",
                "annotation_reviewed": False,
            },
            {
                "op": "mint",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": GOOD_HASH,
                "label": "Brand New Section",
                "annotation": "Fresh annotation for the new section.",
                "body": "Body of the freshly minted section.",
                "rationale": "Topic needs its own section.",
                "annotation_reviewed": True,
            },
        ]
        self.assertEqual(validate_intent(intent), [])

    def test_valid_insert_after_op_with_ordinal_target_yields_no_violations(self):
        # BLG-sess-docassist-pilot-4 (F-009): the schema now REQUIRES a label
        # on insert_after (it renders a heading; no label => empty heading =>
        # PARSE_ERROR). The structural target form {parent_id,
        # paragraph_ordinal>=0} plus label/body/rationale stays valid, and
        # annotation remains OPTIONAL (absent => no field rendered).
        intent = self.base_intent()
        intent["ops"] = [
            {
                "op": "insert_after",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": GOOD_HASH,
                "label": "Inserted Section",
                "body": "Inserted paragraph text.",
                "rationale": "Insertion keeps surrounding flow coherent.",
                "annotation_reviewed": False,
            }
        ]
        self.assertEqual(validate_intent(intent), [])


class TestValidateIntentViolations(unittest.TestCase):
    """Every single violation appears as exactly one (path, reason) pair whose
    path names the violated location."""

    def base_intent(self) -> dict:
        return {
            "intent_id": "intent-0001",
            "corpus": "project-spec",
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rewrite one section body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": GOOD_HASH,
                    "body": "New section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }

    def paths(self, intent) -> list:
        violations = validate_intent(intent)
        self.assertTrue(violations, "expected at least one violation entry")
        for item in violations:
            self.assertIsInstance(item, tuple)
            self.assertEqual(len(item), 2, f"violation entry must be (path, reason): {item!r}")
            path, reason = item
            self.assertIsInstance(path, str)
            self.assertTrue(path, "violation path must be non-empty")
            self.assertIsInstance(reason, str)
            self.assertTrue(reason.strip(), "violation reason must be non-empty")
        return [path for path, _ in violations]

    def message_of(self, intent, needle: str):
        """Fail when no violation path contains *needle*."""
        got = self.paths(intent)
        self.assertTrue(
            any(needle in p for p in got),
            f"no violation path containing {needle!r} among {got}",
        )

    # -- top-level fields -----------------------------------------------------

    def test_payload_must_be_a_mapping(self):
        for bad in ([], "intent", 7, None):
            violations = validate_intent(bad)
            self.assertTrue(violations, f"payload {bad!r} must be rejected")

    def test_missing_top_level_field_is_reported_at_that_field(self):
        intent = self.base_intent()
        del intent["intent_id"]
        self.message_of(intent, "intent_id")

    def test_every_missing_top_level_field_is_named(self):
        for field in ("intent_id", "corpus", "doc_id", "base_version", "ops", "summary"):
            intent = self.base_intent()
            del intent[field]
            self.message_of(intent, field)

    def test_unknown_top_level_key_is_rejected_naming_the_key(self):
        intent = self.base_intent()
        intent["bonus"] = True
        self.message_of(intent, "bonus")

    def test_insert_after_without_label_is_a_violation(self):
        # BLG-sess-docassist-pilot-4 (F-009): no label => required violation.
        intent = self.base_intent()
        intent["ops"] = [
            {
                "op": "insert_after",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": GOOD_HASH,
                "body": "Inserted paragraph text.",
                "rationale": "Insertion without any label.",
                "annotation_reviewed": False,
            }
        ]
        self.message_of(intent, "ops[0].label")

    def test_insert_after_blank_label_is_a_violation(self):
        # BLG-sess-docassist-pilot-4 (F-009): a whitespace-only label is
        # present-but-blank — still renders an empty heading => violation.
        intent = self.base_intent()
        intent["ops"] = [
            {
                "op": "insert_after",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": GOOD_HASH,
                "label": "  ",
                "body": "Inserted paragraph text.",
                "rationale": "Blank label must not pass.",
                "annotation_reviewed": False,
            }
        ]
        self.message_of(intent, "ops[0].label")

    def test_empty_intent_id_is_rejected(self):
        intent = self.base_intent()
        intent["intent_id"] = ""
        self.message_of(intent, "intent_id")

    def test_non_string_fields_are_rejected_by_path(self):
        for field, bad in (("intent_id", 42), ("corpus", []), ("doc_id", 3.5),
                           ("base_version", 0), ("summary", {})):
            intent = self.base_intent()
            intent[field] = bad
            self.message_of(intent, field)

    def test_doc_id_outside_d_form_is_rejected_at_doc_id(self):
        for bad in (PARENT_L1_ID, "D-SHORT", "D-" + "I" * 10, "d-" + "a" * 10):
            intent = self.base_intent()
            intent["doc_id"] = bad
            self.message_of(intent, "doc_id")

    # -- ops container ---------------------------------------------------------

    def test_ops_not_a_list_is_rejected_at_ops(self):
        intent = self.base_intent()
        intent["ops"] = {"op": "replace_body"}
        self.message_of(intent, "ops")

    def test_empty_ops_list_is_rejected(self):
        intent = self.base_intent()
        intent["ops"] = []
        self.message_of(intent, "ops")

    def test_op_entry_not_an_object_is_rejected_at_index(self):
        intent = self.base_intent()
        intent["ops"].append("delete-everything")
        self.message_of(intent, "ops[1]")

    def test_second_op_bad_hash_names_exact_index_path(self):
        intent = self.base_intent()
        intent["ops"].append(
            {
                "op": "delete",
                "target": {"element_id": DETAIL_L2_ID},
                "precondition_hash": "not-a-hash",
                "rationale": "Obsolete.",
                "annotation_reviewed": False,
            }
        )
        self.message_of(intent, "ops[1].precondition_hash")

    # -- per-op shape ------------------------------------------------------------

    def test_unknown_op_kind_is_rejected(self):
        intent = self.base_intent()
        intent["ops"][0]["op"] = "polish"
        self.message_of(intent, "ops[0].op")

    def test_missing_op_kind_is_rejected(self):
        intent = self.base_intent()
        del intent["ops"][0]["op"]
        self.message_of(intent, "ops[0].op")

    def test_precondition_hash_must_be_64_lowercase_hex(self):
        for bad in ("abc123", "g" * 64, "A" * 64, "a" * 63, "a" * 65, None):
            intent = self.base_intent()
            intent["ops"][0]["precondition_hash"] = bad
            self.message_of(intent, "ops[0].precondition_hash")

    def test_unknown_extra_key_on_op_is_rejected_naming_the_key(self):
        intent = self.base_intent()
        intent["ops"][0]["severity"] = "high"
        self.message_of(intent, "severity")

    def test_missing_required_fields_on_each_op_kind(self):
        cases = [
            ("replace_body", {"body": "x"}, ["body"]),
            ("replace_annotation", {"annotation": "x"}, ["annotation"]),
            ("rename_label", {"label": "x"}, ["label"]),
            ("delete", {}, ["rationale"]),
            ("mint", {"label": "l", "annotation": "a", "body": "b"}, ["rationale"]),
        ]
        for op, present, missing_expected in cases:
            for absent in missing_expected:
                intent = self.base_intent()
                op_obj = {
                    "op": op,
                    "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0}
                    if op == "mint" else {"element_id": PARENT_L1_ID},
                    "precondition_hash": GOOD_HASH,
                    "rationale": "reason",
                    "annotation_reviewed": op in ("replace_annotation", "rename_label", "mint"),
                }
                op_obj.update(present)
                del op_obj[absent]
                intent["ops"][0] = op_obj
                self.message_of(intent, f"ops[0].{absent}")

    def test_non_string_optional_text_fields_are_rejected_by_path(self):
        intent = self.base_intent()
        intent["ops"][0]["body"] = 5
        self.message_of(intent, "ops[0].body")
        intent = self.base_intent()
        intent["ops"][0]["rationale"] = None
        self.message_of(intent, "ops[0].rationale")

    def test_annotation_reviewed_must_be_bool(self):
        intent = self.base_intent()
        intent["ops"][0]["annotation_reviewed"] = "false"
        self.message_of(intent, "ops[0].annotation_reviewed")

    def test_missing_annotation_reviewed_is_rejected(self):
        intent = self.base_intent()
        del intent["ops"][0]["annotation_reviewed"]
        self.message_of(intent, "ops[0].annotation_reviewed")

    # -- target forms -------------------------------------------------------------

    def test_missing_target_is_rejected(self):
        intent = self.base_intent()
        del intent["ops"][0]["target"]
        self.message_of(intent, "ops[0].target")

    def test_target_not_an_object_is_rejected(self):
        intent = self.base_intent()
        intent["ops"][0]["target"] = PARENT_L1_ID
        self.message_of(intent, "ops[0].target")

    def test_element_id_target_must_be_live_id_form(self):
        intent = self.base_intent()
        intent["ops"][0]["target"] = {"element_id": "E-BAD-ID"}
        self.message_of(intent, "ops[0].target.element_id")

    def test_body_only_op_with_ordinal_target_is_malformed(self):
        # replace_body/delete/rename_label/replace_annotation MUST use {element_id}.
        for op in ("replace_body", "delete", "rename_label", "replace_annotation"):
            intent = self.base_intent()
            extra = {
                "replace_body": {"body": "x"},
                "delete": {},
                "rename_label": {"label": "L"},
                "replace_annotation": {"annotation": "A"},
            }[op]
            intent["ops"][0] = {
                "op": op,
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": 0},
                "precondition_hash": GOOD_HASH,
                "rationale": "reason",
                "annotation_reviewed": op in ("replace_annotation",),
                **extra,
            }
            self.message_of(intent, "ops[0].target")

    def test_mint_requires_parent_id_and_paragraph_ordinal_targets(self):
        intent = self.base_intent()
        intent["ops"][0] = {
            "op": "mint",
            "target": {"element_id": PARENT_L1_ID},
            "precondition_hash": GOOD_HASH,
            "label": "L",
            "annotation": "A",
            "body": "B",
            "rationale": "reason",
            "annotation_reviewed": True,
        }
        self.message_of(intent, "ops[0].target")

    def test_insert_after_without_ordinal_is_rejected(self):
        intent = self.base_intent()
        intent["ops"][0] = {
            "op": "insert_after",
            "target": {"parent_id": HOST_DOC_ID},
            "precondition_hash": GOOD_HASH,
            "body": "text",
            "rationale": "reason",
            "annotation_reviewed": False,
        }
        self.message_of(intent, "ops[0].target")

    def test_negative_paragraph_ordinal_is_rejected(self):
        for op in ("insert_after", "mint"):
            intent = self.base_intent()
            extra = {
                "mint": {"label": "L", "annotation": "A", "body": "B"},
                "insert_after": {"body": "text"},
            }[op]
            intent["ops"][0] = {
                "op": op,
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": -1},
                "precondition_hash": GOOD_HASH,
                "rationale": "reason",
                "annotation_reviewed": op == "mint",
                **extra,
            }
            self.message_of(intent, "ops[0].target.paragraph_ordinal")

    def test_paragraph_ordinal_must_be_int_not_bool_not_str(self):
        for bad in (True, "0", 1.0):
            intent = self.base_intent()
            intent["ops"][0] = {
                "op": "insert_after",
                "target": {"parent_id": HOST_DOC_ID, "paragraph_ordinal": bad},
                "precondition_hash": GOOD_HASH,
                "body": "text",
                "rationale": "reason",
                "annotation_reviewed": False,
            }
            self.message_of(intent, "ops[0].target.paragraph_ordinal")


class TestSubtreeHash(unittest.TestCase):
    """Canonical D-S3-3 subtree hash against real parsed trees.

    # AMBIGUOUS (module docstring): the canonical node shape is pinned here by
    the REFERENCE constant below — full recursive {id,label,annotation,
    body_blocks,children} serialization. The reference was computed with the
    documented algorithm itself; what the tests pin is its CONTRACT behaviour:
    stability under whitespace-only edits and sensitivity to every meaningful
    part. An implementation matching D-S3-3 literally lands on the reference;
    should the implementer argue a different-but-valid serialization, the
    reference equality is the disagreement point recorded here.
    """

    TREE = f"""# Host Doc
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

    # Exact deterministic reference for Section One's subtree, produced by the
    # algorithm documented in D-S3-3 (node = {id,label,annotation,body_blocks,
    # children[]}, canonical JSON sort_keys/separators/ensure_ascii=False,
    # sha256 of the utf-8 bytes). Literal pin required by the task prompt.
    REFERENCE_SECTION_ONE_HASH = (
        "b93ed2268c9eb5cd14a7b8c976169898d0931ae7f76d51171406d1571dd5d9b5"
    )

    def parse_target(self, text: str = None):
        result = parse_document(text or self.TREE, path="docs/host.md")
        self.assertIsNotNone(result.document)
        return result.document.children[0]  # Section One (has the Detail child)

    def test_reference_hash_literal_for_fixed_tree(self):
        got = subtree_hash(self.parse_target())
        self.assertEqual(got, self.REFERENCE_SECTION_ONE_HASH)

    def test_hash_is_64_hex_sha256_shape(self):
        got = subtree_hash(self.parse_target())
        self.assertRegex(got, r"^[0-9a-f]{64}$")

    def test_trailing_whitespace_edits_never_change_the_hash(self):
        ws = self.TREE.replace(
            "Body of section one.", "Body of section one.    \t "
        ).replace("Detail body here.", "Detail body here.   ")
        got = subtree_hash(self.parse_target(ws))
        self.assertEqual(got, self.REFERENCE_SECTION_ONE_HASH)

    def test_extra_blank_lines_between_blocks_never_change_the_hash(self):
        spaced = self.TREE.replace(
            "Body of section one.\n", "Body of section one.\n\n\n   \n"
        )
        got = subtree_hash(self.parse_target(spaced))
        self.assertEqual(got, self.REFERENCE_SECTION_ONE_HASH)

    def test_label_change_changes_the_hash(self):
        moved = self.TREE.replace("## Section One", "## Section Renamed")
        self.assertNotEqual(subtree_hash(self.parse_target(moved)),
                            self.REFERENCE_SECTION_ONE_HASH)

    def test_annotation_change_changes_the_hash(self):
        moved = self.TREE.replace("@annotation: first section", "@annotation: v2 annot")
        self.assertNotEqual(subtree_hash(self.parse_target(moved)),
                            self.REFERENCE_SECTION_ONE_HASH)

    def test_body_word_change_changes_the_hash(self):
        moved = self.TREE.replace("Body of section one.", "Body of section ONE!")
        self.assertNotEqual(subtree_hash(self.parse_target(moved)),
                            self.REFERENCE_SECTION_ONE_HASH)

    def test_child_identity_or_order_changes_the_hash(self):
        # Direct child-id rule: a parent's hash holds its children's ids in
        # ORDER, so renaming the child id of Section One flips the reference.
        renamed = self.TREE.replace(DETAIL_L2_ID, SECOND_L1_ID)
        flipped_doc = parse_document(renamed, path="docs/host.md").document
        parent_after_rename = flipped_doc.children[0]
        self.assertNotEqual(subtree_hash(parent_after_rename),
                            self.REFERENCE_SECTION_ONE_HASH)

    def test_paragraph_block_split_inside_a_body_stays_in_blocks_list(self):
        # A blank line inside a body yields TWO blocks; normalization joins
        # them with "\n\n", which differs from one single-block paragraph —
        # body CONTENT changed (block boundary), so the hash must flip. This
        # pins that "blocks joined with \\n\\n" is part of the hashed shape and
        # paragraph boundaries are not flattened away.
        split = self.TREE.replace(
            "Body of section one.", "Body of section one.\n\nSecond para here."
        )
        moved = parse_document(split, path="docs/host.md")
        self.assertIsNotNone(moved.document)
        self.assertEqual(len(moved.document.children[0].blocks), 2)
        self.assertNotEqual(subtree_hash(moved.document.children[0]),
                            self.REFERENCE_SECTION_ONE_HASH)


class TestIntentDigest(unittest.TestCase):
    """Determinism + sensitivity of intent_digest(intent_dict, preimages)."""

    def base_intent(self) -> dict:
        return {
            "intent_id": "intent-0001",
            "corpus": "project-spec",
            "doc_id": HOST_DOC_ID,
            "base_version": "0",
            "summary": "Rewrite one section body.",
            "ops": [
                {
                    "op": "replace_body",
                    "target": {"element_id": PARENT_L1_ID},
                    "precondition_hash": GOOD_HASH,
                    "body": "New section body.",
                    "rationale": "Section text went stale.",
                    "annotation_reviewed": False,
                }
            ],
        }

    BASE_PREIMAGES = [
        {"element_id": PARENT_L1_ID, "hash": GOOD_HASH},
        {"parent_id": HOST_DOC_ID, "hash": BODY_HEX},
    ]

    def test_same_inputs_yield_identical_digest(self):
        digest_a = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        digest_b = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        self.assertEqual(digest_a, digest_b)
        self.assertRegex(digest_a, r"^[0-9a-f]{64}$")

    def test_key_insertion_order_does_not_matter(self):
        shuffled = {k: self.base_intent()[k] for k in reversed(list(self.base_intent()))}
        self.assertEqual(
            intent_digest(shuffled, list(self.BASE_PREIMAGES)),
            intent_digest(self.base_intent(), list(self.BASE_PREIMAGES)),
        )

    def test_every_ops_field_change_flips_the_digest(self):
        base = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        mutations = {
            "op": lambda o: o.update(op="delete"),
            "body": lambda o: o.update(body="Other text."),
            "precondition_hash": lambda o: o.update(precondition_hash=BODY_HEX),
            "rationale": lambda o: o.update(rationale="Different reason."),
            "annotation_reviewed": lambda o: o.update(annotation_reviewed=True),
            "target": lambda o: o.update(target={"element_id": DETAIL_L2_ID}),
        }
        for name, mutate in mutations.items():
            intent = self.base_intent()
            mutate(intent["ops"][0])
            self.assertNotEqual(
                intent_digest(intent, list(self.BASE_PREIMAGES)), base,
                msg=f"digest must react to ops[0].{name}",
            )

    def test_top_level_field_changes_flip_the_digest(self):
        base = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        for field, value in (("intent_id", "other"), ("corpus", "other-corpus"),
                             ("summary", "Other summary."), ("base_version", "3")):
            intent = self.base_intent()
            intent[field] = value
            self.assertNotEqual(
                intent_digest(intent, list(self.BASE_PREIMAGES)), base,
                msg=f"digest must react to {field}",
            )

    def test_preimage_change_flips_the_digest(self):
        base = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        other = json.loads(json.dumps(self.BASE_PREIMAGES))
        other[0]["hash"] = BODY_HEX
        self.assertNotEqual(
            intent_digest(self.base_intent(), other), base,
            msg="digest must react to preimage hash changes",
        )
        shorter = self.BASE_PREIMAGES[:1]
        self.assertNotEqual(
            intent_digest(self.base_intent(), shorter), base,
            msg="digest must react to preimage set changes",
        )

    def test_unsorted_preimages_normalize_to_the_same_digest(self):
        # Preimages are a SORTED list inside the hashed canonical JSON; feeding
        # the same entries in the opposite input order must NOT matter.
        forward = intent_digest(self.base_intent(), list(self.BASE_PREIMAGES))
        backward = intent_digest(self.base_intent(), list(reversed(self.BASE_PREIMAGES)))
        self.assertEqual(forward, backward)


class TestMintReportId(unittest.TestCase):
    def test_format_matches_rpt_crockford_base32_ten_chars(self):
        for _ in range(50):
            self.assertRegex(mint_report_id(), r"^RPT-[0-9A-HJ-KM-NP-TV-Z]{10}$")

    def test_two_hundred_mints_are_pairwise_unique(self):
        issued = {mint_report_id() for _ in range(200)}
        self.assertEqual(len(issued), 200)

    def test_alphabet_excludes_ambiguous_crockford_letters(self):
        # 'I', 'L', 'O', 'U' must never appear in any minted suffix.
        for _ in range(300):
            token = mint_report_id()
            suffix = token[len("RPT-"):]
            for forbidden in "ILOU":
                self.assertNotIn(forbidden, suffix)


# Late import kept AFTER the constants so a broken generation fails loudly at
# import time before any test runs.
from docassist.intent import subtree_hash  # noqa: E402


if __name__ == "__main__":
    unittest.main()
