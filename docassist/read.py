"""The ``outline(root, corpus, doc_id)`` read operation and response envelope.

Envelope contract (target-task.md §`outline(...)` envelope):

- every envelope — success or error — carries ``corpus`` (``label`` always,
  ``root`` as given), ``index`` (``{"status": "fresh"}`` in this increment)
  and ``audit`` (list; empty on errors);
- invalid ``doc_id`` format -> ``ID_UNRESOLVED`` with no candidates; zero
  matches -> ``ID_UNRESOLVED`` whose message names both the ID and the root;
  multiple matches -> ``AMBIGUOUS`` with ``candidates`` = sorted relative
  posix paths. Never a best-match;
- scan covers only ``*.md`` recursively, in deterministic sorted order;
  files without H1 are skipped silently;
- audit entries always carry ``code``, ``severity``, ``message``,
  ``element_id`` (null when not applicable) and ``line`` (null when unknown),
  in document order.

Read-only: no writes, no cache, no network.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from .metadata import ID_RE
from .tree import Finding, parse_document


def outline(root: str, corpus: str, doc_id: str) -> dict:
    """Resolve *doc_id* within *root* and return the JSON-serializable envelope."""

    def error_envelope(code: str, message: str, candidates: Optional[list[str]] = None) -> dict:
        error: dict[str, Any] = {"code": code, "message": message}
        if candidates is not None:
            error["candidates"] = candidates
        return {
            "ok": False,
            "error": error,
            "corpus": {"label": corpus, "root": root},
            "index": {"status": "fresh"},
            "audit": [],
        }

    # 1. Invalid ID format: unresolved, never scanned, no candidates.
    if not ID_RE.match(doc_id):
        return error_envelope(
            "ID_UNRESOLVED",
            f"Identifier '{doc_id}' is not a valid D1-A id "
            f"(expected 'D-'/'E-' + 10 uppercase Crockford Base32 characters)",
        )

    # 2. Deterministic recursive scan of '*.md'.
    matches: list[tuple[str, Any]] = []  # (relative posix path, ParseResult)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.endswith(".md"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            try:
                with open(full, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                continue  # unreadable file: skipped, scan continues
            result = parse_document(text, path=rel)
            if result.document is None:
                continue  # no H1: not a document, skipped silently
            if result.document.id == doc_id:
                matches.append((rel, result))

    # 3./4. Zero or one match.
    if not matches:
        return error_envelope(
            "ID_UNRESOLVED",
            f"No document with identifier '{doc_id}' found under root '{root}' "
            "(exact-id resolution only; never a best-match)",
        )
    if len(matches) > 1:
        return error_envelope(
            "AMBIGUOUS",
            f"Identifier '{doc_id}' resolves to more than one document under "
            f"root '{root}'; pick one candidate explicitly",
            candidates=[rel for rel, _ in sorted(matches)],
        )

    # 5. Exactly one match: success envelope.
    rel, parsed = matches[0]
    doc = parsed.document
    assert doc is not None  # narrowed above

    def child_dict(element) -> dict:
        return {
            "id": element.id,
            "kind": element.kind,
            "label": element.label,
            "annotation": element.annotation,
            "paragraph_count": element.paragraph_count,
            "children": [child_dict(child) for child in element.children],
        }

    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "doc": {
            "id": doc.id,
            "version": doc.version,
            "path": rel,
            "label": doc.label,
            "annotation": doc.annotation,
        },
        "children": [child_dict(child) for child in doc.children],
        "index": {"status": "fresh"},
        "audit": [_audit_entry(f) for f in parsed.findings],
    }


def _audit_entry(finding: Finding) -> dict:
    """Audit entry: fixed keys, nulls where the finding has no value."""
    return {
        "code": finding.code,
        "severity": finding.severity,
        "message": finding.message,
        "element_id": finding.element_id,
        "line": finding.line,
    }