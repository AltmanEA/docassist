"""Strict parsing of the inline metadata line (D2-A) and ID validation (D1-A).

The metadata line is a single HTML comment directly below a heading:

    <!-- @id: E-7K3QF9M2XA | @annotation: Scope and boundaries | @replaces: E-OLD1,E-OLD2 -->

Fields are ``@name: value`` pairs separated by `` | ``. Parsing is strict:
any malformed field on a metadata line yields a ``PARSE_ERROR`` finding and
NO field of that line is applied — never a silent fallback.

A candidate metadata line must be a complete ``<!-- ... -->`` comment that
contains an ``@``; everything else directly below a heading is body text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# D1-A identifier format: 'D-'/'E-' + exactly 10 uppercase Crockford Base32
# characters (alphabet excludes I, L, O, U). Lowercase, wrong length, wrong
# prefix and excluded letters are invalid; identifiers are opaque.
ID_RE = re.compile(r"^[DE]-[0-9A-HJKMNP-TV-Z]{10}$")

# Document-only @version counter (D-S3-4/A): valid iff a non-empty sequence
# of decimal digits ('^[0-9]+$'). Semver strings, empty values and negatives
# are malformed metadata; absent stays valid (the write path counts it "0").
VERSION_RE = re.compile(r"^[0-9]+$")

COMMENT_OPEN = "<!--"
COMMENT_CLOSE = "-->"

# Fields allowed on each kind of metadata line. The document line (directly
# under H1) additionally carries version/status/changelog; those three are
# unknown fields on elements. 'id' and 'annotation' exist on both.
ELEMENT_FIELDS = ("id", "annotation", "replaces")
DOC_ONLY_FIELDS = ("version", "status", "changelog")


def _allowed_fields(is_document: bool) -> tuple[str, ...]:
    return ELEMENT_FIELDS + DOC_ONLY_FIELDS if is_document else ELEMENT_FIELDS


def is_valid_id(value: str) -> bool:
    """True iff *value* matches the D1-A format ``^[DE]-[0-9A-HJKMNP-TV-Z]{10}$``."""
    return bool(ID_RE.match(value))


def is_metadata_candidate(line: str) -> bool:
    """True if *line* is a complete HTML comment containing '@'.

    Such a line directly below a heading is treated as a (possibly
    malformed) metadata attempt: it is parsed strictly or raises PARSE_ERROR.
    A plain HTML comment without '@' (or an unterminated one) is ordinary
    body text, not a metadata attempt.
    """
    stripped = line.strip()
    return (
        stripped.startswith(COMMENT_OPEN)
        and COMMENT_CLOSE in stripped[len(COMMENT_OPEN):]
        and "@" in stripped
    )


@dataclass
class MetadataFields:
    """Parsed result of one metadata line.

    On failure (*error* is not None) no field is applied: id/annotation are
    None, replaces empty, document-only fields None.
    """

    error: Optional[str]  # reason for PARSE_ERROR, None when well-formed
    id: Optional[str] = None
    annotation: Optional[str] = None
    replaces: list[str] = None  # type: ignore[assignment]
    version: Optional[str] = None
    status: Optional[str] = None
    changelog: Optional[str] = None

    def __post_init__(self) -> None:
        if self.replaces is None:
            self.replaces = []


def parse_metadata_line(
    line: str, *, is_document: bool, line_no: int = 0
) -> tuple[MetadataFields, Optional[str]]:
    """Parse one candidate metadata line strictly.

    Returns ``(fields, error)``. *error* is a human-readable reason for a
    ``PARSE_ERROR`` finding (None when the line is well formed). On error the
    returned :class:`MetadataFields` carries no applied values.
    """
    fields = MetadataFields(error=None)
    text = line.strip()

    if not text.startswith(COMMENT_OPEN):
        fields.error = "metadata-like line does not start with '<!--'"
        return fields, fields.error
    close_at = text.find(COMMENT_CLOSE, len(COMMENT_OPEN))
    if close_at < 0:
        fields.error = "metadata line has no closing '-->'"
        return fields, fields.error
    inner = text[len(COMMENT_OPEN) : close_at]
    trailing = text[close_at + len(COMMENT_CLOSE):].strip()
    if trailing:
        fields.error = f"unexpected content after '{COMMENT_CLOSE}': {trailing!r}"
        return fields, fields.error

    raw_fields = [part.strip() for part in inner.split("|")]
    seen: set[str] = set()
    kv_pairs: dict[str, str] = {}

    for part in raw_fields:
        match = re.match(r"^@([A-Za-z]+)\s*:\s*(.*)$", part)
        if not match:
            fields.error = f"field not in '@name: value' form: {part!r}"
            return fields, fields.error
        name = match.group(1)
        value = match.group(2).strip()
        allowed = _allowed_fields(is_document)
        if name not in allowed:
            kind = "document" if is_document else "element"
            fields.error = f"unknown field '@{name}' for {kind} metadata"
            return fields, fields.error
        if name in seen:
            fields.error = f"duplicate field '@{name}'"
            return fields, fields.error
        seen.add(name)
        kv_pairs[name] = value

    # Field-by-field validation.
    for name, value in kv_pairs.items():
        if name == "annotation":
            if not value:
                fields.error = "@annotation is empty"
                return fields, fields.error
            if "|" in value or COMMENT_CLOSE in value:
                fields.error = "@annotation must not contain '|' or '-->'"
                return fields, fields.error
        elif name == "id":
            if not is_valid_id(value):
                fields.error = f"@id is not a valid D1-A identifier: {value!r}"
                return fields, fields.error
            prefix_ok = value.startswith("D-" if is_document else "E-")
            if not prefix_ok:
                want = "D-" if is_document else "E-"
                fields.error = (
                    f"@id has wrong prefix for {kind_of(is_document)} metadata "
                    f"(expected '{want}', got '{value[:2]}')"
                )
                return fields, fields.error
        elif name == "replaces":
            entries = [item.strip() for item in value.split(",")]
            for entry in entries:
                if not is_valid_id(entry):
                    fields.error = f"@replaces contains an invalid ID: {entry!r}"
                    return fields, fields.error
        elif name == "version":
            # D-S3-4/A: the document counter is a non-negative decimal
            # integer; semver strings ('2.2.0'), empty and negative values
            # are malformed (DA-1: this check keeps write.py's int() bump
            # from ever seeing a non-integer). Absent @version never
            # reaches here — it stays valid as None.
            if not VERSION_RE.match(value):
                fields.error = (
                    f"@version is not a valid counter ({value!r}): expected a "
                    "non-empty sequence of decimal digits"
                )
                return fields, fields.error

    fields.id = kv_pairs.get("id")
    fields.annotation = kv_pairs.get("annotation")
    if "replaces" in kv_pairs:
        fields.replaces = [
            item.strip() for item in kv_pairs["replaces"].split(",") if item.strip()
        ]
    fields.version = kv_pairs.get("version")
    fields.status = kv_pairs.get("status")
    fields.changelog = kv_pairs.get("changelog")
    return fields, None


def kind_of(is_document: bool) -> str:
    return "document" if is_document else "element"