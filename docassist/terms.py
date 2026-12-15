"""Body-block ``<dfn>`` term-usage scanning: MALFORMED_MARKER,
TERM_WITHOUT_ENTRY and TERM_DEPRECATED findings plus derived coverage
backlinks (slice S1d, decisions D-T-1=B′ … D-T-10=A).

A *glossary entry* is an L1 element of a document whose scope class is
``glossary``; its canonical form is the element label, its entry ID the
element id. The FIRST body block of an entry may carry convention lines —
whole block lines matched case-insensitively on prefix:

- ``Synonyms: a, b, c`` — comma-separated synonym forms, trimmed, empty
  tokens ignored; a missing line means no synonyms;
- ``Status: deprecated | canonical | synonym`` — value case-insensitive;
  only ``deprecated`` marks the entry deprecated, the other two are normal;
  an UNRECOGNIZED value makes the line plain body text (not a convention
  line, status stays None).

Recognized convention lines are stripped from the scanned body text (they
never produce findings) but affect nothing else. A vocabulary FORM is one
entry's canonical label or one synonym; :func:`build_vocabulary` maps every
case-folded form to its entry, FIRST entry wins on collisions in
deterministic order (document rel path ascending, then entry ordinal within
the document) — no finding for collisions in v1. Foreign corpus roots never
feed the vocabulary: the caller builds it from the primary scan only.

A *mark* is exactly ``<dfn>X</dfn>`` on ONE source line inside an element
BODY block: no attributes, no nested markup inside X, X non-empty after
strip. Scanned scope = body blocks of governed/glossary documents only
(headings and metadata lines are never body). Per line, fenced code blocks
(``` fences), whole table lines (first non-space char ``|``) and inline
code-span content (backtick-delimited segments) are excluded; multiple
marks per line are allowed and scanned left-to-right.

Findings (ALL severity ``advisory``, the five fixed audit keys):

- ``MALFORMED_MARKER`` — one per malformed occurrence (attribute shape,
  nested markup, empty content, stray closing tag without an opening on
  that line, unterminated opening without a complete valid mark closing on
  that line); dedup by ``(element_id, line, code, message)``;
- ``TERM_WITHOUT_ENTRY`` — mark text matching NO vocabulary form
  (case-folded exact); dedup by ``(element_id, code, folded text)``; the
  message names the mark text and the element label;
- ``TERM_DEPRECATED`` — mark text matching a form of a deprecated entry
  (via canonical OR synonym); same dedup; the message names the mark text,
  the entry ID and the element label.

A mark resolving to a live (non-deprecated) entry never produces a finding.
Non-mark inline HTML (``<b>``, ``<br>``, …) is NEVER flagged (D-T-10=A).
Findings come pre-sorted deterministically by ``(line, element_id, code,
message)`` — the same ordering as the S1c reference findings.

:func:`collect_term_stats` derives the read-only coverage report of the
``terms`` subcommand: per-entry backlinks (deduped per marking element) and
whole-word unmarked occurrence counts of each CANONICAL form in scanned
body scope, excluding occurrences inside valid marks, code spans, fenced
blocks and table lines. It is a metric, never a finding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .classify import classify_path
from .references import SCANNED_CLASSES
from .tree import Element, Finding, ParseResult

# --- line-level shapes ------------------------------------------------------

#: One VALID mark: exactly <dfn>X</dfn>, no attributes, no nested markup in X.
_VALID_MARK_RE = re.compile(r"<dfn>([^<>]*)</dfn>")

#: Any dfn opening tag (attrs/space included) and any dfn closing tag.
_OPEN_TAG_RE = re.compile(r"<dfn\b[^>]*>")
_CLOSE_TAG_RE = re.compile(r"</dfn\s*>")

#: Fenced-code fence marker: a line whose first non-space characters are ```
#: OR whose last non-space characters are ``` (a fence may open at the END of
#: a prose line — the exclusion fixture grounds exactly that shape). Fence
#: markers are matched on the RAW line, before code-span blanking.
_FENCE_START_RE = re.compile(r"^\s*```")
_FENCE_END_RE = re.compile(r"```\s*$")

#: Whole table line: first non-space character is ``|``.
_TABLE_LINE_RE = re.compile(r"^\s*\|")

#: Inline code span: a backtick-delimited segment within a line.
_CODE_SPAN_RE = re.compile(r"`[^`]*`")

#: Recognized convention-line prefixes (matched case-insensitively).
_SYNONYMS_RE = re.compile(r"^synonyms:\s*(.*)$", re.IGNORECASE)
_STATUS_RE = re.compile(r"^status:\s*(\S*)\s*$", re.IGNORECASE)

#: Status values recognized as convention lines; only 'deprecated' carries
#: meaning, 'canonical'/'synonym' are treated as normal.
_STATUS_CANONICAL = {"canonical", "synonym", "deprecated"}


@dataclass
class TermEntry:
    """One glossary vocabulary entry (D-S1c-2=A + D-T-7=A).

    ``entry_id`` is the entry's element ID; ``canonical`` its label;
    ``synonyms`` the parsed ``Synonyms:`` forms in original case;
    ``status`` is ``"deprecated"`` or None; ``path`` the rel posix path of
    the owning glossary document; ``ordinal`` the index among all glossary
    entries in deterministic order (document rel path ascending, then entry
    ordinal within the document).
    """

    entry_id: Optional[str]
    canonical: str
    synonyms: list[str] = field(default_factory=list)
    status: Optional[str] = None
    path: str = ""
    ordinal: int = 0

    @property
    def order_key(self) -> tuple[str, int]:
        """Deterministic position: (document rel path, entry ordinal)."""
        return (self.path, self.ordinal)


def _iter_elements(element: Element):
    yield element
    for child in element.children:
        yield from _iter_elements(child)


def _parse_conventions(entry: Element) -> tuple[list[str], Optional[str]]:
    """(synonyms, status) carried by an entry's FIRST body block.

    Only whole lines of the first block are considered. An unrecognized
    Status value is NOT a convention line — it stays plain body text.
    """
    synonyms: list[str] = []
    status: Optional[str] = None
    if not entry.blocks:
        return synonyms, status
    for raw in entry.blocks[0].splitlines():
        line = raw.strip()
        m_syn = _SYNONYMS_RE.match(line)
        if m_syn is not None:
            for token in m_syn.group(1).split(","):
                token = token.strip()
                if token:
                    synonyms.append(token)
            continue
        m_status = _STATUS_RE.match(line)
        if m_status is not None:
            value = m_status.group(1).casefold()
            if value in _STATUS_CANONICAL:
                if value == "deprecated":
                    status = "deprecated"
                # 'canonical'/'synonym' are treated as normal: no status set.
                continue
            # Unrecognized value: plain body text, never a convention line.
    return synonyms, status


def build_vocabulary(scan, mapping: dict[str, str]) -> dict[str, TermEntry]:
    """Case-folded form -> :class:`TermEntry` over the PRIMARY scan.

    *scan* is the :class:`~docassist.read.CorpusScan` of the primary root
    (foreign feeds are structurally absent); *mapping* the class map. Only
    glossary-class documents contribute: every L1 element of such a
    document is one entry (canonical = its label, ID = its element id),
    visited in scan order (documents sorted by rel path ascending, tree
    order within a document). Two entries claiming the same form: FIRST
    wins — no finding for collisions in v1.
    """
    vocabulary: dict[str, TermEntry] = {}
    ordinal = 0
    for rel, result in scan.documents:
        if result.document is None:
            continue
        if classify_path(rel, mapping) != "glossary":
            continue
        for element in _iter_elements(result.document):
            if element.kind != "L1":
                continue
            synonyms, status = _parse_conventions(element)
            entry = TermEntry(
                entry_id=element.id,
                canonical=element.label,
                synonyms=synonyms,
                status=status,
                path=rel,
                ordinal=ordinal,
            )
            ordinal += 1
            for form in [entry.canonical, *entry.synonyms]:
                folded = form.casefold()
                if folded not in vocabulary:
                    vocabulary[folded] = entry
    return vocabulary


def _ordered_entries(vocabulary: dict[str, TermEntry]) -> list[TermEntry]:
    """Distinct entries in deterministic order (path asc, ordinal asc)."""
    seen: dict[tuple[str, int], TermEntry] = {}
    for entry in vocabulary.values():
        seen.setdefault(entry.order_key, entry)
    return sorted(seen.values(), key=lambda e: e.order_key)


def _strip_code_spans(text: str) -> str:
    """Blank out inline code-span content (length-preserving, so spans of
    valid marks keep their offsets); the blanked characters can never form
    word-boundary matches nor dfn tags."""
    return _CODE_SPAN_RE.sub(lambda m: "\x00" * len(m.group(0)), text)


def _is_recognized_status(line: str) -> bool:
    m = _STATUS_RE.match(line)
    return m is not None and m.group(1).casefold() in _STATUS_CANONICAL


def _is_fence_line(raw: str) -> bool:
    """True for fence markers at the START or the END of a raw line.

    A fence may open on the trailing edge of a prose line (the exclusion
    fixture grounds ``Line inside a fence: ``` ``); both edges toggle the
    scan state, so the interior is excluded. Matched on the RAW line only —
    code spans never blank fence state (D-T exclusions)."""
    return bool(_FENCE_START_RE.match(raw) or _FENCE_END_RE.search(raw))


# ---------------------------------------------------------------------------
# Findings on one document
# ---------------------------------------------------------------------------


def find_term_findings(
    parsed: ParseResult,
    rel_path: str,
    mapping: dict[str, str],
    vocabulary: dict[str, TermEntry],
) -> list[Finding]:
    """Term findings of one parsed governed/glossary-class document.

    Returns advisory findings sorted by ``(line, element_id, code, message)``;
    ``[]`` when the document's class is outside SCANNED_CLASSES or the parse
    produced no document. See the module docstring for the mark syntax,
    exclusions, codes and dedup rules.
    """
    if parsed.document is None:
        return []
    cls = classify_path(rel_path, mapping)
    if cls not in SCANNED_CLASSES:
        return []

    findings: list[Finding] = []
    seen_malformed: set[tuple[Optional[str], Optional[int], str, str]] = set()
    seen_term: set[tuple[Optional[str], str, str]] = set()
    doc_is_glossary = cls == "glossary"

    def add_malformed(element: Element, reason: str,
                      line_no: Optional[int]) -> None:
        message = (
            f"Malformed <dfn> mark in element '{element.label}': {reason}; "
            "a mark must be exactly <dfn>...</dfn> on one line"
        )
        key = (element.id, line_no, "MALFORMED_MARKER", message)
        if key in seen_malformed:
            return
        seen_malformed.add(key)
        findings.append(
            Finding(
                code="MALFORMED_MARKER",
                severity="advisory",
                message=message,
                element_id=element.id,
                line=line_no,
            )
        )

    def add_term(code: str, element: Element, mark_text: str,
                 entry: Optional[TermEntry], line_no: Optional[int]) -> None:
        folded = mark_text.casefold()
        key = (element.id, code, folded)
        if key in seen_term:
            return
        seen_term.add(key)
        if code == "TERM_WITHOUT_ENTRY":
            message = (
                f"Marked term '{mark_text}' in element '{element.label}' "
                "matches no glossary entry: the marked form is unknown to "
                "the corpus vocabulary"
            )
        else:
            assert entry is not None
            message = (
                f"Marked term '{mark_text}' in element '{element.label}' "
                f"resolves to deprecated glossary entry '{entry.canonical}' "
                f"('{entry.entry_id}'): replace the term with its current "
                "successor"
            )
        findings.append(
            Finding(
                code=code,
                severity="advisory",
                message=message,
                element_id=element.id,
                line=line_no,
            )
        )

    def scan_mark(line: str, element: Element, line_no: Optional[int]) -> None:
        """Validate one scannable body line left-to-right."""
        # Valid strict marks resolve first; their spans are shielded from the
        # malformed-shape checks below.
        covered: set[int] = set()
        for m in _VALID_MARK_RE.finditer(line):
            text = m.group(1)
            if not text.strip():
                continue
            start, stop = m.span()
            covered.update(range(start, stop))
            entry = vocabulary.get(text.casefold())
            if entry is None:
                add_term("TERM_WITHOUT_ENTRY", element, text.strip(), None, line_no)
            elif entry.status == "deprecated":
                add_term("TERM_DEPRECATED", element, text.strip(), entry, line_no)

        opens = list(_OPEN_TAG_RE.finditer(line))
        closes = list(_CLOSE_TAG_RE.finditer(line))

        # Attribute/whitespace shapes: any opening tag that is not exactly
        # '<dfn>' carries unexpected content before its '>'.
        for m in opens:
            if m.start() in covered:
                continue
            if m.group(0) != "<dfn>":
                add_malformed(
                    element,
                    f"the opening tag carries unexpected content "
                    f"({m.group(0)!r})",
                    line_no,
                )

        # Nested markup / empty content inside an otherwise well-formed shell
        # ('<dfn><b>x</b></dfn>', '<dfn>   </dfn>'): the strict valid-mark
        # regex does not match these, so their shells need dedicated reasons.
        for m in _VALID_SHELL_RE.finditer(line):
            if m.start() in covered:
                continue
            content = m.group(1)
            if not content.strip():
                add_malformed(element, "the marked content is empty", line_no)
            elif "<" in content or ">" in content:
                add_malformed(
                    element,
                    "the marked content carries nested markup",
                    line_no,
                )

        # Stray closing tag: '</dfn>' with no opening before it on this line.
        for m in closes:
            if m.start() in covered:
                continue
            if not any(o.start() < m.start() and o.start() not in covered
                       for o in opens):
                add_malformed(
                    element,
                    "'</dfn>' appears with no '<dfn>' opening on the same line",
                    line_no,
                )

        # Unterminated opening: an opening tag with no closing tag at all
        # after it on the same line (a malformed mark never closes there).
        for o in opens:
            if o.start() in covered:
                continue
            tail = line[o.end():]
            if not _CLOSE_TAG_RE.search(tail):
                add_malformed(
                    element,
                    "the opening '<dfn>' never closes on the same line",
                    line_no,
                )

    def walk(element: Element, inherited_line: Optional[int],
             strip_conventions: bool) -> None:
        line_no = element.line if element.line is not None else inherited_line
        for block_index, block in enumerate(element.blocks):
            first_block = block_index == 0 and strip_conventions
            in_fence = False
            for raw in block.splitlines():
                lowered = raw.lower()
                # FENCE markers are checked on the RAW line (before code-span
                # blanking): a fence inside backticks is still prose, while a
                # real fence toggles the block's scan state.
                if _is_fence_line(raw):
                    in_fence = not in_fence
                    continue
                if in_fence or _TABLE_LINE_RE.match(raw):
                    continue  # fence interior / whole table line: never scanned
                working = _strip_code_spans(raw)
                if first_block:
                    stripped = working.strip()
                    if _SYNONYMS_RE.match(stripped) or _is_recognized_status(stripped):
                        continue  # recognized convention line: stripped
                if "<dfn" in lowered or "</dfn" in lowered:
                    scan_mark(working, element, line_no)
        for child in element.children:
            # Convention stripping applies to the FIRST body block of every
            # glossary ENTRY — an L1 child of a glossary-class document. The
            # document element itself never carries convention lines.
            child_strip = doc_is_glossary and child.kind == "L1"
            walk(child, element.line, child_strip)

    walk(parsed.document, None, False)

    findings.sort(key=lambda f: (f.line or 0, f.element_id or "", f.code, f.message))
    return findings


#: Well-formed '<dfn>...</dfn>' shell whose CONTENT is the defect (nested
#: markup or whitespace-only); the strict valid-mark regex rejects both.
_VALID_SHELL_RE = re.compile(r"<dfn>((?:(?!<dfn>).)*?)</dfn\s*>", re.DOTALL)


# ---------------------------------------------------------------------------
# Derived coverage report (the `terms` subcommand payload)
# ---------------------------------------------------------------------------


def collect_term_stats(scan, mapping: dict[str, str],
                       vocabulary: dict[str, TermEntry]) -> dict:
    """Derived coverage/backlink report over the PRIMARY scan (D-T-5=A).

    ``{"terms": [...], "summary": {...}``` where *terms* is ordered by
    (document rel path ascending, then entry ordinal) and carries, per
    entry, the exact keys ``id``, ``label``, ``status``, ``synonyms``,
    ``marked`` (deduped backlinks ``{element_id, path}``) and
    ``unmarked_occurrences`` — case-insensitive WHOLE-WORD occurrences of
    the CANONICAL form only (word boundary: neighbours neither alphanumeric
    nor ``-``), excluding occurrences inside valid marks, code spans, fenced
    blocks and table lines. *summary* counts ``entries``, ``marked_entries``,
    ``total_marked`` (deduped backlinks) and ``total_unmarked``.
    """
    entries = _ordered_entries(vocabulary)
    marked_by_entry: dict[Optional[str], dict[tuple[Optional[str], str], None]] = {
        entry.entry_id: {} for entry in entries
    }
    unmarked_by_entry: dict[Optional[str], int] = {
        entry.entry_id: 0 for entry in entries
    }
    # Folded forms of each entry (canonical + synonyms) for backlink matching.
    forms_by_entry: dict[Optional[str], set[str]] = {
        entry.entry_id: {entry.canonical.casefold(),
                         *(s.casefold() for s in entry.synonyms)}
        for entry in entries
    }
    # Canonical-form word-boundary patterns for unmarked counting.
    canon_pattern_by_entry: dict[Optional[str], re.Pattern] = {}
    for entry in entries:
        # Whole-word matching of the canonical form: single spaces between
        # words stay flexible (a mark/prose may wrap them), and both outer
        # neighbours must be neither alphanumeric nor '-' (word boundary).
        parts = [re.escape(word) for word in entry.canonical.strip().split()]
        body = r"[\s]+".join(parts) if parts else ""
        canon_pattern_by_entry[entry.entry_id] = re.compile(
            rf"(?<![A-Za-z0-9_-]){body}(?![A-Za-z0-9_-])",
            re.IGNORECASE,
        )

    for rel, result in scan.documents:
        if result.document is None:
            continue
        cls = classify_path(rel, mapping)
        if cls not in SCANNED_CLASSES:
            continue
        _walk_and_measure(result.document, rel, cls, marked_by_entry,
                          unmarked_by_entry, forms_by_entry,
                          canon_pattern_by_entry)

    terms: list[dict] = []
    total_marked = 0
    total_unmarked = 0
    marked_entries = 0
    for entry in entries:
        backlinks = [
            {"element_id": element_id, "path": path}
            for (element_id, path) in sorted(
                marked_by_entry.get(entry.entry_id, {}).keys(),
                key=lambda pair: (pair[1], str(pair[0])),
            )
        ]
        unmarked = unmarked_by_entry.get(entry.entry_id, 0)
        terms.append(
            {
                "id": entry.entry_id,
                "label": entry.canonical,
                "status": entry.status,
                "synonyms": list(entry.synonyms),
                "marked": backlinks,
                "unmarked_occurrences": unmarked,
            }
        )
        total_marked += len(backlinks)
        if backlinks:
            marked_entries += 1
        total_unmarked += unmarked

    return {
        "terms": terms,
        "summary": {
            "entries": len(terms),
            "marked_entries": marked_entries,
            "total_marked": total_marked,
            "total_unmarked": total_unmarked,
        },
    }


def _walk_and_measure(root: Element, rel: str, cls: str,
                      marked_by_entry, unmarked_by_entry,
                      forms_by_entry, canon_pattern_by_entry) -> None:
    """Walk one document tree recording backlinks and unmarked counts."""

    def walk(element: Element, strip_conventions: bool) -> None:
        for block_index, block in enumerate(element.blocks):
            first_block = block_index == 0 and strip_conventions
            in_fence = False
            for raw in block.splitlines():
                if _is_fence_line(raw):
                    in_fence = not in_fence
                    continue
                if in_fence or _TABLE_LINE_RE.match(raw):
                    continue
                working = _strip_code_spans(raw)
                if first_block:
                    stripped = working.strip()
                    if _SYNONYMS_RE.match(stripped) or _is_recognized_status(stripped):
                        continue
                _measure_line(working, rel, element, marked_by_entry,
                              unmarked_by_entry, forms_by_entry,
                              canon_pattern_by_entry)
        for child in element.children:
            walk(child, False)

    walk(root, cls == "glossary")


def _measure_line(line: str, rel: str, element: Element,
                  marked_by_entry, unmarked_by_entry,
                  forms_by_entry, canon_pattern_by_entry) -> None:
    """Backlinks + unmarked canonical counts contributed by one line."""
    # Valid marks => backlinks (resolved against every entry's folded forms;
    # deduped per element downstream). Their spans shield the line from the
    # unmarked counting below.
    mark_spans: list[tuple[int, int]] = []
    for m in _VALID_MARK_RE.finditer(line):
        text = m.group(1)
        if not text.strip():
            continue
        mark_spans.append(m.span())
        folded = text.strip().casefold()
        for entry_id, forms in forms_by_entry.items():
            if folded in forms and entry_id in marked_by_entry:
                marked_by_entry[entry_id][(element.id, rel)] = None
                break

    # Unmarked whole-word occurrences of each canonical form, outside marks.
    for entry_id, pattern in canon_pattern_by_entry.items():
        count = 0
        for m in pattern.finditer(line):
            start, stop = m.span()
            if any(a <= start and stop <= b for a, b in mark_spans):
                continue
            count += 1
        if count:
            unmarked_by_entry[entry_id] = \
                unmarked_by_entry.get(entry_id, 0) + count


__all__ = ["TermEntry", "build_vocabulary", "find_term_findings",
           "collect_term_stats"]
