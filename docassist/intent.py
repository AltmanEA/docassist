"""Element-intent model of slice S3a: schema validation, precondition hash,
digest and report-id minting.

The element-intent (target-task.md §Intent schema, decisions D-S3-1..4) is a
JSON document describing one document rewrite as a list of operations. This
module owns its machine contract:

- :func:`validate_intent` — structural + semantic schema validation; returns
  one ``(path, reason)`` pair per violated rule (the path names the violated
  location, e.g. ``ops[1].precondition_hash``) and an EMPTY list iff the
  payload satisfies the schema exactly (unknown keys on any level are
  violations — no silent acceptance anywhere);
- :func:`subtree_hash` — the D-S3-3 canonical precondition hash: sha256 hex
  of the canonical JSON serialization (``sort_keys=True``,
  ``separators=(",",":")``, ``ensure_ascii=False``, utf-8 bytes) of the target
  element SUBTREE, where every node serializes
  ``{id, label, annotation, body_blocks, children}`` recursively (children in
  tree order). Body blocks are normalized: trailing whitespace stripped per
  line, leading/trailing blank lines removed;
- :func:`intent_digest` — sha256 hex over the canonical JSON of
  ``{"intent": <the intent dict>, "preimages": sorted recomputed-hash
  entries}``; deterministic under dict insertion order and preimage input
  order, sensitive to ANY field change;
- :func:`mint_report_id` — ``"RPT-" + 10`` Crockford Base32 characters drawn
  from :mod:`secrets` against :data:`docassist.mint.CROCKFORD_ALPHABET`.

No I/O happens here: validation, hashing and minting are pure computations.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from typing import Any

from .metadata import ID_RE, is_valid_id
from .mint import CROCKFORD_ALPHABET
from .tree import Element

# -- Intent schema constants --------------------------------------------------

#: Canonical op kinds of an intent (target-task.md §Intent schema).
OP_KINDS = (
    "replace_body",
    "replace_annotation",
    "insert_after",
    "delete",
    "rename_label",
    "mint",
)

_TOP_LEVEL_KEYS = frozenset(
    {"intent_id", "corpus", "doc_id", "base_version", "ops", "summary"}
)

# Op keys shared by every op kind.
_COMMON_OP_KEYS = frozenset(
    {"op", "target", "precondition_hash", "rationale", "annotation_reviewed"}
)
# Optional text keys accepted on every op kind ("" / None both rejected when present).
_OPTIONAL_TEXT_KEYS = frozenset({"body", "annotation", "label"})
# Per-op required-field matrix (target-task.md §Intent schema).
_REQUIRED_BY_KIND = {
    "replace_body": ("body",),
    "replace_annotation": ("annotation",),
    "insert_after": (),
    "delete": (),
    "rename_label": ("label",),
    "mint": ("label", "annotation", "body"),
}
# Ops that touch annotation/label are rejected by prepare with the dedicated
# code ANNOTATION_UNREVIEWED (target-task.md §Intent schema); validate_intent
# only enforces the FIELD's presence/type, not its truth value.
_REVIEW_OBLIGATORY = frozenset({"replace_annotation", "rename_label", "mint"})
# Direct-target op kinds ({element_id}); insert_after/mint take {parent_id,...}.
_ELEMENT_TARGET_KINDS = frozenset(
    {"replace_body", "replace_annotation", "delete", "rename_label"}
)

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")

_REPORT_PREFIX = "RPT-"
_REPORT_SUFFIX_LENGTH = 10


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def validate_intent(payload: Any) -> list[tuple[str, str]]:
    """Validate *payload* against the intent schema; never raises.

    Returns one ``(path, reason)`` pair per violated rule — *path* names the
    violated location (e.g. ``ops[1].precondition_hash``) — or an empty list
    when the payload satisfies the schema exactly.
    """
    if not isinstance(payload, dict):
        return [("$", f"intent payload must be a JSON object, got {type(payload).__name__}")]

    violations: list[tuple[str, str]] = []

    for key in sorted(set(payload.keys()) - _TOP_LEVEL_KEYS):
        violations.append((key, "unknown top-level key; the intent schema has no such field"))

    for field_name in ("intent_id", "corpus", "doc_id", "base_version", "ops", "summary"):
        if field_name not in payload:
            violations.append((field_name, "required top-level field is missing"))

    # String-typed top-level fields (intent_id additionally non-empty).
    for field_name in ("intent_id", "corpus", "doc_id", "base_version", "summary"):
        if field_name not in payload:
            continue
        value = payload[field_name]
        if not isinstance(value, str):
            violations.append((field_name, "must be a string"))
            continue
        if field_name == "intent_id" and not value.strip():
            violations.append((field_name, "must be a non-empty string"))
        elif field_name == "doc_id":
            if not ID_RE.match(value) or not value.startswith("D-"):
                violations.append(
                    (field_name, "must be a valid document identifier ('D-' + "
                     "10 uppercase Crockford Base32 characters)")
                )

    ops = payload.get("ops")
    if not isinstance(ops, list):
        if "ops" in payload:
            violations.append(("ops", "must be a list of operation objects"))
    elif not ops:
        violations.append(("ops", "must contain at least one operation"))
    else:
        for index, op in enumerate(ops):
            violations.extend(_validate_op(op, index))

    return violations


def _validate_op(op: Any, index: int) -> list[tuple[str, str]]:
    """One op object of ``intent["ops"]``; paths start at ``ops[i]``."""
    prefix = f"ops[{index}]"
    if not isinstance(op, dict):
        return [(prefix, "each op must be a JSON object")]

    violations: list[tuple[str, str]] = []

    for key in sorted(set(op.keys()) - (_COMMON_OP_KEYS | _OPTIONAL_TEXT_KEYS)):
        violations.append((f"{prefix}.{key}", "unknown op key; no such field exists"))

    # op kind
    kind = op.get("op")
    if "op" not in op:
        violations.append((f"{prefix}.op", "required field is missing"))
        kind = None
    elif not isinstance(kind, str):
        violations.append((f"{prefix}.op", "must be a string"))
        kind = None
    elif kind not in OP_KINDS:
        violations.append(
            (f"{prefix}.op", f"must be one of: {', '.join(OP_KINDS)}")
        )
        kind = None

    # Shared scalar fields.
    violations.extend(_check_string_field(op, prefix, "rationale", required=True))
    violations.extend(_check_precondition_hash(op, prefix))
    if "annotation_reviewed" not in op:
        violations.append((f"{prefix}.annotation_reviewed", "required field is missing"))
    elif not isinstance(op["annotation_reviewed"], bool):
        violations.append(
            (f"{prefix}.annotation_reviewed", "must be a boolean (true or false)")
        )

    # Optional text fields: type-checked whenever present (any value invalid).
    for key in sorted(_OPTIONAL_TEXT_KEYS):
        if key in op:
            violations.extend(_check_string_field(op, prefix, key, required=False))

    # Required fields of this op kind (skipped when the kind itself is bad).
    # annotation_reviewed=false on review-obligatory kinds is NOT a
    # malformedness violation: it is rejected by prepare with its own code
    # ANNOTATION_UNREVIEWED (target-task.md §Intent schema).
    if kind is not None:
        for key in _REQUIRED_BY_KIND[kind]:
            if key not in op:
                violations.append((f"{prefix}.{key}", f"required for op kind '{kind}'"))

    # Target shape.
    violations.extend(_target_violations(op, prefix, kind))

    return violations


def _check_string_field(op: dict, prefix: str, key: str, *,
                        required: bool) -> list[tuple[str, str]]:
    """Type check one optional/required string field of an op."""
    path = f"{prefix}.{key}"
    if key not in op:
        if required:
            return [(path, "required field is missing")]
        return []
    value = op[key]
    if not isinstance(value, str):
        return [(path, "must be a string")]
    return []


def _check_precondition_hash(op: dict, prefix: str) -> list[tuple[str, str]]:
    path = f"{prefix}.precondition_hash"
    if "precondition_hash" not in op:
        return [(path, "required field is missing")]
    value = op["precondition_hash"]
    if not isinstance(value, str) or not _HASH_RE.match(value):
        return [(path, "must be a 64-character lowercase hex sha256 string")]
    return []


# ``_validate_op`` resolves the target directly so a missing 'target' key is
# reported once; :func:`_target_violations` carries the per-form logic below.


def _target_violations(op: dict, prefix: str, kind: Any) -> list[tuple[str, str]]:
    path = f"{prefix}.target"
    if "target" not in op:
        return [(path, "required field is missing")]
    target = op["target"]
    if not isinstance(target, dict):
        return [(path, "must be a JSON object naming one target form")]

    violations: list[tuple[str, str]] = []
    for key in sorted(set(target.keys()) - {"element_id", "parent_id", "paragraph_ordinal"}):
        violations.append((f"{path}.{key}", "unknown target key; no such field exists"))

    parentish = "parent_id" in target or "paragraph_ordinal" in target

    if kind in _ELEMENT_TARGET_KINDS:
        if "element_id" not in target:
            violations.append((path, "this op kind targets an existing element by {element_id}"))
            return violations
        element_id = target["element_id"]
        if not isinstance(element_id, str) or not ID_RE.match(element_id):
            violations.append((f"{path}.element_id", "must be a valid D1-A identifier"))
        if parentish:
            violations.append((path, "must be exactly {element_id}; parent_id/"
                                     "paragraph_ordinal are not allowed here"))
        return violations

    if kind == "insert_after" or kind == "mint":
        if "element_id" in target:
            violations.append((path, "insert-after forms target a position via "
                                     "{parent_id, paragraph_ordinal}, not element_id"))
            return violations
        parent_id = target.get("parent_id")
        if "parent_id" not in target:
            violations.append((path, "required for this op kind: {parent_id, "
                                     "paragraph_ordinal}"))
        elif not isinstance(parent_id, str) or not is_valid_id(parent_id):
            violations.append((f"{path}.parent_id", "must be a valid D1-A identifier"))
        ordinal = target.get("paragraph_ordinal")
        if "paragraph_ordinal" not in target:
            violations.append((path, "required for this op kind: {parent_id, "
                                     "paragraph_ordinal}"))
        elif isinstance(ordinal, bool) or not isinstance(ordinal, int):
            violations.append((f"{path}.paragraph_ordinal", "must be a non-negative integer"))
        elif ordinal < 0:
            violations.append((f"{path}.paragraph_ordinal", "must be >= 0"))
        return violations

    # Bad or unknown op kind: the kind violation was already reported above;
    # do not stack speculative target errors on it.
    return violations


# ---------------------------------------------------------------------------
# Canonical subtree hash (D-S3-3)
# ---------------------------------------------------------------------------


def _normalize_block(block: str) -> str:
    """Strip trailing whitespace per line, then leading/trailing blank lines."""
    lines = [line.rstrip() for line in block.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _canonical_node(element: Element) -> dict:
    """Canonical serialization of one element's subtree (ids on every node)."""
    return {
        "id": element.id,
        "label": element.label,
        "annotation": element.annotation,
        "body_blocks": [_normalize_block(b) for b in element.blocks],
        "children": [_canonical_node(child) for child in element.children],
    }


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def subtree_hash(element: Element) -> str:
    """sha256 hex of the canonical JSON serialization of *element*'s subtree.

    Every node serializes ``{id, label, annotation, body_blocks, children}``
    with children in tree order; body blocks are whitespace-normalized (D-S3-3),
    so whitespace-only edits never flip the hash while any meaningful change
    always does.
    """
    return hashlib.sha256(_canonical_json(_canonical_node(element)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Intent digest
# ---------------------------------------------------------------------------


def intent_digest(intent_dict: dict, preimages: list[dict]) -> str:
    """sha256 hex over the canonical JSON of the intent plus its preimages.

    *preimages* are ``{element_id|parent_id, hash}`` entries of recomputed
    source hashes; they are SORTED before serialization, so their input order
    never matters. Deterministic for identical inputs, sensitive to any change
    of any field of the intent or of any preimage entry.
    """
    sorted_preimages = sorted(preimages, key=lambda entry: json.dumps(entry, sort_keys=True))
    payload = {"intent": intent_dict, "preimages": sorted_preimages}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Report-id minter
# ---------------------------------------------------------------------------


def mint_report_id() -> str:
    """Mint one fresh change-report id: ``RPT-`` + 10 random Crockford chars.

    Uses :mod:`secrets` against :data:`~docassist.mint.CROCKFORD_ALPHABET`
    (I/L/O/U excluded); uniqueness is probabilistic like every secret-drawn
    token and global collisions are the accepted D1-A risk.
    """
    suffix = "".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(_REPORT_SUFFIX_LENGTH))
    return _REPORT_PREFIX + suffix


__all__ = ["OP_KINDS", "intent_digest", "mint_report_id", "subtree_hash", "validate_intent"]
