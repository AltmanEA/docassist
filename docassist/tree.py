"""Strict parsing of a document into a ``document -> L1 -> L2`` tree (D2-A/D1-A).

Rules implemented here (target-task.md §Tree structure):

- the document is the FIRST ``# `` (H1) heading; a file without H1 is not a
  document (``PARSE_ERROR``, ``document is None``);
- ``## `` = L1, ``### `` = L2; ``#### `` and deeper -> ``DEPTH_VIOLATION``
  advisory: the heading is skipped and its paragraphs/descendants attach to
  the nearest existing lower-level element (L2 > L1 > document);
- label = heading text with leading ``#``s + one space removed, trailing
  ``#``s and surrounding whitespace stripped;
- body blocks are non-empty blank-line-separated texts between headings,
  excluding the metadata line; headings are never body blocks; a malformed
  metadata-looking line below a heading yields PARSE_ERROR and is also
  excluded from the body;
- content before the H1 is ignored; a second or later H1 line is body text of
  the currently open element, never another document;
- every structural element carries 1-based ``line`` and ``blocks``;
  ``paragraph_count == len(blocks)``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, Optional

from .metadata import is_metadata_candidate, parse_metadata_line

_HEADING_RE = re.compile(r"^(#{1,6})(\s.*)$")


@dataclass
class Finding:
    """One audit finding. *severity* is ``"error"`` or ``"advisory"``."""

    code: str
    severity: str
    message: str
    element_id: Optional[str] = None
    line: Optional[int] = None


@dataclass
class Element:
    """A structural element of a document (the document itself included)."""

    id: Optional[str] = None
    kind: str = "document"  # "document" | "L1" | "L2"
    label: str = ""
    annotation: Optional[str] = None
    replaces: list[str] = field(default_factory=list)
    version: Optional[str] = None
    status: Optional[str] = None
    changelog: Optional[str] = None
    path: str = ""
    line: Optional[int] = None
    blocks: list[str] = field(default_factory=list)
    children: list["Element"] = field(default_factory=list)

    @property
    def paragraph_count(self) -> int:
        return len(self.blocks)


@dataclass
class ParseResult:
    """Outcome of :func:`parse_document`.

    ``ok`` is False ONLY when the file is not a document at all (no H1, so
    ``document is None``). Advisory findings never flip ``ok``; per-element
    PARSE_ERROR findings keep it true because the document tree exists.
    """

    ok: bool
    document: Optional[Element]
    findings: list[Finding] = field(default_factory=list)


def _clean_label(heading_text: str) -> str:
    """Strip leading '#'s (+ one space) and trailing '#'s/whitespace."""
    text = heading_text.strip()
    text = text.lstrip("#").strip()
    return text.rstrip("#").strip()


def _iter_elements(element: Element) -> Iterator[Element]:
    yield element
    for child in element.children:
        yield from _iter_elements(child)


def _match_heading(line: str) -> Optional[tuple[int, str]]:
    """Return ``(level, raw text after hashes)`` for an ATX heading, else None."""
    m = _HEADING_RE.match(line)
    if m is None:
        return None
    return (len(m.group(1)), m.group(2))


def parse_document(text: str, path: str = "") -> ParseResult:
    """Parse *text* strictly into a document tree. Never raises on bad input."""
    findings: list[Finding] = []

    def add(
        code: str,
        severity: str,
        message: str,
        element: Optional[Element],
        line_no: Optional[int],
    ) -> None:
        findings.append(
            Finding(
                code=code,
                severity=severity,
                message=message,
                element_id=None if element is None else element.id,
                line=line_no,
            )
        )

    lines = text.splitlines()
    doc_start: Optional[int] = None  # index of the first 'H1' line
    for idx, raw in enumerate(lines):
        head = _match_heading(raw)
        if head is not None and head[0] == 1:
            doc_start = idx
            break

    if doc_start is None:
        add(
            "PARSE_ERROR",
            "error",
            f"{path or '<input>'}: no H1 ('# ') heading found; "
            "file is not a governed document",
            None,
            None,
        )
        return ParseResult(ok=False, document=None, findings=findings)

    document = Element(kind="document", path=path, line=doc_start + 1)
    l1: Optional[Element] = None
    l2: Optional[Element] = None

    buf: list[tuple[int, str]] = []  # (1-based line number, raw text)
    skipped_lines: set[int] = set()  # consumed metadata lines, excluded from body

    def deepest() -> Element:
        return l2 if l2 is not None else l1 if l1 is not None else document

    def flush(current: Optional[Element]) -> None:
        """Close the buffered lines as paragraphs of *current* (default: nearest).

        A blank line ends a paragraph; any other content line — including a
        metadata look-alike that is NOT directly below a heading — is body
        text and joins the open paragraph. Only lines in ``skipped_lines``
        (a well-formed or malformed metadata line directly under a heading)
        are excluded from the body entirely.
        """
        nonlocal buf
        target = current if current is not None else deepest()
        chunk: list[str] = []
        for line_no, bline in buf:
            if line_no in skipped_lines:
                continue  # metadata line (or its malformed stand-in): never body
            if not bline.strip():
                if chunk:
                    target.blocks.append("\n".join(chunk))
                    chunk = []
            else:
                chunk.append(bline)
        if chunk:
            target.blocks.append("\n".join(chunk))
        buf = []

    def read_metadata(element: Element, heading_idx: int, is_doc: bool) -> None:
        """Try the single line directly below *element*'s heading as metadata."""
        nxt_idx = heading_idx + 1
        if nxt_idx >= len(lines):
            return  # absent line: no metadata
        nxt = lines[nxt_idx]
        if not nxt.strip():
            return  # blank line below heading: no metadata line at all
        if not is_metadata_candidate(nxt):
            return  # ordinary body text: no metadata attempt
        fields, err = parse_metadata_line(nxt, is_document=is_doc)
        if err is not None:
            add(
                "PARSE_ERROR",
                "error",
                f"{path or '<input>'} line {nxt_idx + 1}: malformed metadata "
                f"line ({err}); no field of this line was applied",
                None,
                nxt_idx + 1,
            )
            # Strictness: nothing applied; the malformed comment-like line is
            # an error artifact, never a body block. MISSING_* advisories are
            # suppressed — they would just restate the already-reported defect.
            skipped_lines.add(nxt_idx + 1)
            return
        element.id = fields.id
        element.annotation = fields.annotation
        element.replaces = list(fields.replaces)
        if is_doc:
            element.version = fields.version
            element.status = fields.status
            element.changelog = fields.changelog
        skipped_lines.add(nxt_idx + 1)  # metadata line, never a body block

    def emit_missing(element: Element, label: str, subject: str) -> None:
        """MISSING_ID / MISSING_ANNOTATION advisories unless the element's own
        metadata line was malformed — a PARSE_ERROR already reports that defect,
        and strictness applies nothing, so restating it would be noise."""
        meta_line = (element.line or -1) + 1
        if any(f.code == "PARSE_ERROR" and f.line == meta_line for f in findings):
            return
        if element.id is None:
            add(
                "MISSING_ID",
                "advisory",
                f"{subject} '{label}' has no valid @id; it is not addressable",
                element,
                element.line,
            )
        if element.annotation is None:
            add(
                "MISSING_ANNOTATION",
                "advisory",
                f"{subject} '{label}' has no @annotation",
                element,
                element.line,
            )

    for idx in range(doc_start, len(lines)):
        head = _match_heading(lines[idx])
        if head is None:
            buf.append((idx + 1, lines[idx]))
            continue
        level, heading_rest = head
        line_no = idx + 1
        label = _clean_label(heading_rest)

        if idx == doc_start:
            # Preamble content before the H1 is ignored.
            buf = []
            document.label = label
            read_metadata(document, idx, is_doc=True)
            emit_missing(document, label, "Document")
            continue

        if level == 1:
            # Second or later H1: body text of the currently open element.
            buf.append((line_no, lines[idx]))
            continue

        # Flush everything seen so far onto the nearest existing element.
        flush(deepest())

        if level <= 3:
            kind = "L1" if level == 2 else "L2"
            element = Element(kind=kind, label=label, path=path, line=line_no)
            if kind == "L1":
                # An L1 belongs directly under the document.
                document.children.append(element)
                l1, l2 = element, None
            else:
                # An L2 nests under its L1; without one it is an orphan and
                # attaches to the nearest existing lower-level element: the
                # document itself.
                parent = l1 if l1 is not None else document
                parent.children.append(element)
                l2 = element
            read_metadata(element, idx, is_doc=False)
            emit_missing(element, label, "Element")
        else:
            # DEPTH_VIOLATION: the heading is skipped; subsequent paragraphs
            # and descendants attach to the nearest existing lower-level
            # element (deepest() above), per the two-level model.
            add(
                "DEPTH_VIOLATION",
                "advisory",
                f"Heading depth #{level} exceeds the two-level model (line "
                f"{line_no}); heading '{label}' skipped, its content attaches "
                "to the nearest existing element",
                deepest(),
                line_no,
            )
            # The skipped heading line itself is dropped, not rendered as body.
            continue

    flush(None)

    _check_duplicate_ids(document, findings, path, add)

    return ParseResult(ok=True, document=document, findings=findings)


def _check_duplicate_ids(
    document: Element,
    findings: list[Finding],
    path: str,
    add,
) -> None:
    """DUPLICATE_ID (advisory) over the parsed tree of one document."""
    seen: dict[str, Element] = {}
    duplicates: set[str] = set()
    for el in _iter_elements(document):
        if el.id is None:
            continue
        if el.id in seen:
            duplicates.add(el.id)
        else:
            seen[el.id] = el
    for el in _iter_elements(document):
        if el.id in duplicates:
            add(
                "DUPLICATE_ID",
                "advisory",
                f"{path or '<input>'}: identifier {el.id} is used by more than "
                f"one element of the document ('{el.label}')",
                el,
                el.line,
            )