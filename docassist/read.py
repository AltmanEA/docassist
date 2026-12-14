"""Read operations of slice S1: ``outline``, ``list_documents``,
``open_element`` and ``resolve`` over a governed corpus, with response envelopes.

Envelope contract (target-task.md §§1–3):

- every envelope — success or error — carries ``corpus`` (``label`` always,
  ``root`` echoed exactly as given), ``index`` (``{"status": "fresh"}`` in this
  increment) and ``audit`` (list; empty on errors);
- failure envelopes additionally carry ``error`` = ``{"code", "message"}`` and
  ``candidates`` only where the contract requires it;
- audit entries always carry ``code``, ``severity``, ``message``,
  ``element_id`` (null when not applicable) and ``line`` (null when unknown);
- resolution is exact-ID only: never a best-match, never a similarity fallback;
  duplicate hits -> ``AMBIGUOUS`` with candidates sorted by ``(path, line)``;
- scan covers only ``*.md`` recursively, in deterministic sorted order
  (dirnames sorted, filenames sorted); files without H1 are skipped silently;
- read-only: no writes, no cache, no network.

Slice S1c additions (keyword parameters, defaults preserve prior behaviour):

- ``class_map``: iterable of ``"PREFIX=CLASS"`` strings; longest-prefix-wins
  over the document's relative posix path, default ``governed``; a malformed
  entry yields the envelope error ``CLASS_MAP_INVALID`` (audit always ``[]``);
- ``corpus_roots``: iterable of ``"LABEL=PATH"`` strings naming foreign
  corpora for cross-corpus resolution (``by_id`` only); a PATH that is not an
  existing directory is skipped silently;
- every document dict carries one derived key ``class``;
- advisory reference findings ``DANGLING_REFERENCE`` /
  ``CROSS_CORPUS_REFERENCE`` (see :mod:`docassist.references`) are appended to
  the owning document's audit entries.

The shared corpus scan (:func:`scan_corpus`) parses every document the same way
for all four operations.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from .classify import ClassMapError, classify_path, parse_class_map
from .metadata import ID_RE
from .references import find_reference_findings
from .tree import Element, Finding, ParseResult, parse_document


def _error_envelope(root: str, corpus: str, code: str, message: str,
                    candidates: Optional[list[Any]] = None) -> dict:
    """Standard failure envelope; *candidates* present only when given."""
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


def _audit_entry(finding: Finding) -> dict:
    """Audit entry: fixed keys, nulls where the finding has no value."""
    return {
        "code": finding.code,
        "severity": finding.severity,
        "message": finding.message,
        "element_id": finding.element_id,
        "line": finding.line,
    }


def _parse_s1c_args(class_map, corpus_roots) -> tuple:
    """Parse the S1c keyword parameters once per call.

    Returns ``(mapping, foreign_or_error)`` where *mapping* is ``None`` on a
    class-map validation failure and *foreign_or_error* then carries
    ``{"code": "CLASS_MAP_INVALID", "message": ...}``; on success it is a
    sorted list of ``(label, by_id_set)`` for every existing foreign root.
    A PATH that is not an existing directory is skipped silently.
    """
    try:
        mapping = parse_class_map(class_map)
    except ClassMapError as exc:
        return None, {"code": "CLASS_MAP_INVALID", "message": str(exc)}

    entries: dict[str, str] = {}
    for entry in corpus_roots:
        label, sep, path = str(entry).partition("=")
        if not sep or not label or not path:
            # A malformed corpus-root flag cannot be used for resolution; like
            # a missing directory it contributes nothing (no error contract
            # exists for this input).
            continue
        entries[label] = path
    foreign: list[tuple[str, set[str]]] = []
    for label, path in sorted(entries.items()):
        if not os.path.isdir(path):
            continue  # absent foreign root: skipped silently, resolver-feed only
        feed = scan_corpus(path, label)
        foreign.append((label, set(feed.by_id.keys())))
    return mapping, foreign


def _invalid_class_map_envelope(
    root: str, corpus: str, message: str
) -> dict:
    return _error_envelope(root, corpus, "CLASS_MAP_INVALID", message)


def _reference_findings_for_doc(
    rel_path: str,
    result: ParseResult,
    source_label: str,
    mapping: dict[str, str],
    scan: "CorpusScan",
    foreign: list[tuple[str, set[str]]],
) -> list[Finding]:
    """Reference findings of one document, appended after its parse findings."""
    return find_reference_findings(
        result,
        rel_path,
        source_label,
        mapping,
        set(scan.by_id.keys()),
        set(scan.alias_map.keys()),
        foreign,
    )


class CorpusScan:
    """One deterministic recursive scan of ``*.md`` documents under a root.

    Carries, in document order (relative posix path ascending):

    - ``documents``: parsed results whose file has an H1 (files without H1 are
      skipped silently; unreadable files are skipped too);
    - ``by_id``: live element IDs -> matching elements, in scan order;
    - ``alias_map``: retired IDs claimed via ``@replaces`` -> claiming elements,
      in scan order.
    """

    def __init__(self, root: str, corpus: str) -> None:
        self.root = root
        self.corpus = corpus
        self.documents: list[tuple[str, ParseResult]] = []
        self.by_id: dict[str, list[tuple[Element, str]]] = {}
        self.alias_map: dict[str, list[tuple[Element, str]]] = {}
        self.error_message: Optional[str] = None

    @property
    def out_of_corpus_error(self) -> Optional[str]:
        return self.error_message

    def build(self) -> "CorpusScan":
        """Walk the root; record documents, ID index and alias map."""
        if not os.path.isdir(self.root):
            self.error_message = (
                f"Root '{self.root}' does not exist or is not a directory; "
                "it is outside any governed corpus"
            )
            return self

        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames.sort()
            for name in sorted(filenames):
                if not name.endswith(".md"):
                    continue
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                try:
                    with open(full, encoding="utf-8") as fh:
                        text = fh.read()
                except OSError:
                    continue  # unreadable file: skipped, scan continues
                result = parse_document(text, path=rel)
                if result.document is None:
                    continue  # no H1: not a document, skipped silently
                self.documents.append((rel, result))
                for element in _iter_elements(result.document):
                    if element.id is not None:
                        self.by_id.setdefault(element.id, []).append((element, rel))
                    for retired in element.replaces:
                        self.alias_map.setdefault(retired, []).append((element, rel))

        # Deterministic post-ordering: documents by relative path ascending.
        self.documents.sort(key=lambda pair: pair[0])
        return self


def scan_corpus(root: str, corpus: str) -> CorpusScan:
    """Build the :class:`CorpusScan` shared by all read operations."""
    return CorpusScan(root, corpus).build()


def _iter_elements(element: Element):
    yield element
    for child in element.children:
        yield from _iter_elements(child)


def _chain(element: Element) -> list[Element]:
    """The element's ancestor chain, root-first, itself excluded."""
    chain: list[Element] = []
    node = element
    while getattr(node, "_parent", None) is not None:
        node = node._parent
        chain.append(node)
    chain.reverse()
    return chain


def _link_parents(document: Element) -> None:
    """Set ``_parent`` links on the tree so chains can be reconstructed."""

    def walk(element: Element) -> None:
        for child in element.children:
            child._parent = element
            walk(child)

    document._parent = None
    walk(document)


def _ancestor_dicts(element: Element) -> list[dict]:
    return [
        {"id": anc.id, "kind": anc.kind, "label": anc.label}
        for anc in _chain(element)
    ]


def _doc_dict(rel_path: str, doc: Element, mapping: Optional[dict[str, str]] = None) -> dict:
    return {
        "id": doc.id,
        "version": doc.version,
        "path": rel_path,
        "label": doc.label,
        "annotation": doc.annotation,
        "status": doc.status,
        "class": classify_path(rel_path, mapping or {}),
    }


def _element_with_body(element: Element) -> dict:
    return {
        "id": element.id,
        "kind": element.kind,
        "label": element.label,
        "annotation": element.annotation,
        "paragraph_count": len(element.blocks),
        "ancestors": _ancestor_dicts(element),
        "body": "\n\n".join(element.blocks),
    }


def _element_identity(element: Element) -> dict:
    """Identity view used by ``resolve``: everything except the body."""
    return {
        "id": element.id,
        "kind": element.kind,
        "label": element.label,
        "annotation": element.annotation,
        "paragraph_count": len(element.blocks),
        "ancestors": _ancestor_dicts(element),
    }


def _candidate(entry: tuple[Element, str]) -> dict:
    element, rel = entry
    return {
        "path": rel,
        "line": element.line,
        "kind": element.kind,
        "label": element.label,
    }


def _invalid_id_envelope(root: str, corpus: str, identifier: str) -> dict:
    return _error_envelope(
        root,
        corpus,
        "ID_UNRESOLVED",
        f"Identifier '{identifier}' is not a valid D1-A id "
        "(expected 'D-'/'E-' + 10 uppercase Crockford Base32 characters)",
    )


# ---------------------------------------------------------------------------
# outline (S1a behaviour unchanged)
# ---------------------------------------------------------------------------


def outline(root: str, corpus: str, doc_id: str, *, class_map=(), corpus_roots=()) -> dict:
    """Resolve *doc_id* within *root* and return the JSON-serializable envelope."""

    def error_envelope(code: str, message: str, candidates: Optional[list[str]] = None) -> dict:
        return _error_envelope(root, corpus, code, message, candidates)

    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )
    foreign = foreign_or_error

    # 1. Invalid ID format: unresolved, never scanned, no candidates.
    if not ID_RE.match(doc_id):
        return error_envelope(
            "ID_UNRESOLVED",
            f"Identifier '{doc_id}' is not a valid D1-A id "
            f"(expected 'D-'/'E-' + 10 uppercase Crockford Base32 characters)",
        )

    scan = scan_corpus(root, corpus)
    matches = [(rel, result) for rel, result in scan.documents
               if result.document is not None and result.document.id == doc_id]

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

    extra_findings = _reference_findings_for_doc(rel, parsed, corpus, mapping, scan, foreign)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "doc": {
            "id": doc.id,
            "version": doc.version,
            "path": rel,
            "label": doc.label,
            "annotation": doc.annotation,
            "class": classify_path(rel, mapping),
        },
        "children": [child_dict(child) for child in doc.children],
        "index": {"status": "fresh"},
        "audit": [_audit_entry(f) for f in list(parsed.findings) + extra_findings],
    }


# ---------------------------------------------------------------------------
# list_documents (S1b §1)
# ---------------------------------------------------------------------------


def list_documents(root: str, corpus: str, *, class_map=(), corpus_roots=()) -> dict:
    """List every governed document under *root*, sorted by relative path."""
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )
    foreign = foreign_or_error

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    docs: list[dict] = []
    audit: list[dict] = []
    for rel, result in scan.documents:
        doc = result.document
        assert doc is not None  # scan keeps only documents
        docs.append(
            {
                "id": doc.id,
                "label": doc.label,
                "path": rel,
                "version": doc.version,
                "status": doc.status,
                "annotation": doc.annotation,
                "class": classify_path(rel, mapping),
            }
        )
        # Findings aggregate in document order (scan order): the document's own
        # parse findings first, then its reference findings (S1c).
        extra_findings = _reference_findings_for_doc(rel, result, corpus, mapping, scan, foreign)
        audit.extend(_audit_entry(f) for f in list(result.findings) + extra_findings)

    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "documents": docs,
        "index": {"status": "fresh"},
        "audit": audit,
    }


# ---------------------------------------------------------------------------
# open_element (S1b §2)
# ---------------------------------------------------------------------------


def open_element(root: str, corpus: str, element_id: str, *, class_map=(), corpus_roots=()) -> dict:
    """Open one structural element (document/L1/L2) of the corpus by exact ID."""
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )
    foreign = foreign_or_error

    if not ID_RE.match(element_id):
        return _invalid_id_envelope(root, corpus, element_id)

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    matches = scan.by_id.get(element_id, [])
    if not matches:
        return _error_envelope(
            root,
            corpus,
            "ID_UNRESOLVED",
            f"No element with identifier '{element_id}' found under root "
            f"'{root}' (exact-id resolution only; never a best-match)",
        )
    if len(matches) > 1:
        candidates = [_candidate(m) for m in matches]
        candidates.sort(key=lambda c: (c["path"], c["line"]))
        return _error_envelope(
            root,
            corpus,
            "AMBIGUOUS",
            f"Identifier '{element_id}' resolves to more than one element under "
            f"root '{root}'; pick one candidate explicitly",
            candidates=candidates,
        )

    element, rel = matches[0]
    owning = next(result for r, result in scan.documents if r == rel)
    doc = owning.document
    assert doc is not None
    _link_parents(doc)

    extra_findings = _reference_findings_for_doc(rel, owning, corpus, mapping, scan, foreign)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "doc": _doc_dict(rel, doc, mapping),
        "element": _element_with_body(element),
        "index": {"status": "fresh"},
        "audit": [_audit_entry(f) for f in list(owning.findings) + extra_findings],
    }


# ---------------------------------------------------------------------------
# resolve (S1b §3)
# ---------------------------------------------------------------------------


def resolve(root: str, corpus: str, identifier: str, *, class_map=(), corpus_roots=()) -> dict:
    """Resolve *identifier* (live ID or single ``@replaces`` hop) to identity."""
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )
    foreign = foreign_or_error

    if not ID_RE.match(identifier):
        return _invalid_id_envelope(root, corpus, identifier)

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # Per target-task.md §3 (amended): the walk is ONE HOP.
    #   - live identifier -> status "current", chain [identifier], unconditionally;
    #   - not live -> look up alias map exactly once:
    #       * one claimant -> status "alias", current = claimant's own live ID;
    #       * multiple -> AMBIGUOUS with sorted candidates;
    #       * none -> ID_UNRESOLVED "retired without successor".
    # A node that is both live and replaced is contradictory data; we never
    # walk through it, so chain has at most two entries.

    chain_ids: list[str] = [identifier]

    # Case 1: identifier is live — resolve to itself, unconditional.
    if identifier in scan.by_id:
        matches = scan.by_id[identifier]
        if len(matches) > 1:
            candidates = [_candidate(m) for m in matches]
            candidates.sort(key=lambda c: (c["path"], c["line"]))
            return _error_envelope(
                root,
                corpus,
                "AMBIGUOUS",
                f"Identifier '{identifier}' resolves to more than one element under "
                f"root '{root}'; pick one candidate explicitly",
                candidates=candidates,
            )
        element, rel = matches[0]
        owning = next(result for r, result in scan.documents if r == rel)
        doc = owning.document
        assert doc is not None
        _link_parents(doc)
        extra_findings = _reference_findings_for_doc(rel, owning, corpus, mapping, scan, foreign)
        return {
            "ok": True,
            "corpus": {"label": corpus, "root": root},
            "identity": {
                "requested": identifier,
                "current": identifier,
                "kind": element.kind,
                "status": "current",
                "chain": chain_ids,
            },
            "doc": _doc_dict(rel, doc, mapping),
            "element": _element_identity(element),
            "index": {"status": "fresh"},
            "audit": [_audit_entry(f) for f in list(owning.findings) + extra_findings],
        }

    # Case 2: identifier is not live — exactly one lookup in alias_map.
    claimants = scan.alias_map.get(identifier)
    if not claimants:
        return _error_envelope(
            root,
            corpus,
            "ID_UNRESOLVED",
            f"Identifier '{identifier}' was retired without successor "
            f"under root '{root}'",
        )
    if len(claimants) > 1:
        candidates = [_candidate(c) for c in claimants]
        candidates.sort(key=lambda c: (c["path"], c["line"]))
        return _error_envelope(
            root,
            corpus,
            "AMBIGUOUS",
            f"Retired identifier '{identifier}' is claimed by more than "
            f"one element under root '{root}'; no winner is picked, pick "
            "one candidate explicitly",
            candidates=candidates,
        )

    # Single claimant: take its own live ID as current.
    element, _rel = claimants[0]
    current = element.id
    chain_ids.append(current)

    # Defensive guard: every successor is a live element with its own ID, so
    # the claimant cannot be missing from by_id; if this ever fired it would
    # indicate corrupted corpus state. We refuse rather than crash.
    matches = scan.by_id.get(current)
    if not matches:
        return _error_envelope(
            root,
            corpus,
            "INCONSISTENT",
            f"Claimant of retired identifier '{identifier}' has no live entry "
            f"in the ID index under root '{root}'; inconsistent corpus",
        )
    if len(matches) > 1:
        candidates = [_candidate(m) for m in matches]
        candidates.sort(key=lambda c: (c["path"], c["line"]))
        return _error_envelope(
            root,
            corpus,
            "AMBIGUOUS",
            f"Identifier '{current}' resolves to more than one element under "
            f"root '{root}'; pick one candidate explicitly",
            candidates=candidates,
        )

    resolved_element, rel = matches[0]
    owning = next(result for r, result in scan.documents if r == rel)
    doc = owning.document
    assert doc is not None
    _link_parents(doc)

    extra_findings = _reference_findings_for_doc(rel, owning, corpus, mapping, scan, foreign)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "identity": {
            "requested": identifier,
            "current": current,
            "kind": resolved_element.kind,
            "status": "alias",
            "chain": chain_ids,
        },
        "doc": _doc_dict(rel, doc, mapping),
        "element": _element_identity(resolved_element),
        "index": {"status": "fresh"},
        "audit": [_audit_entry(f) for f in list(owning.findings) + extra_findings],
    }
