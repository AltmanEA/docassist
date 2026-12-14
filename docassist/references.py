"""Body-token reference scanning: DANGLING_REFERENCE and
CROSS_CORPUS_REFERENCE findings (slice S1c, decision D-S1c-1 = A).

A *reference* is a bare ID token — exact ``ID_RE`` format, not anchored —
appearing in element BODY blocks only (headings and metadata lines never are
body). Tokens must be delimited by string start/end or a character that is
neither alphanumeric nor a hyphen, so ID-shaped substrings glued inside longer
alphanumeric runs never match.

Resolution model of ``resolve`` applies: a token is live in the primary corpus
when it appears in ``by_id`` or ``alias_map`` (one-hop); it is live in a
foreign corpus root only through that corpus' ``by_id`` (alias maps of foreign
corpora are never walked).

Findings (both severity ``advisory``, exactly the five fixed audit keys):

- zero resolutions anywhere -> ``DANGLING_REFERENCE``, message names the
  token and the element label;
- resolved only in foreign corpora -> ``CROSS_CORPUS_REFERENCE``, message
  names the token and both corpus labels;
- resolved in the primary corpus -> never a finding (primary wins);
- deduplicated by ``(token, element_id, code)`` per document.

Only documents whose scope class is ``governed`` or ``glossary`` are scanned;
foreign-corpus scans are resolver-feed only and never produce findings.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from .classify import classify_path
from .metadata import ID_RE
from .tree import Element, Finding, ParseResult

# Unanchored ID-shape scan; the fullmatch check against ID_RE plus the
# delimiter rule below carry the strictness.
_TOKEN_SCAN_RE = re.compile(r"[DE]-[0-9A-HJKMNP-TV-Z]{10}")

SCANNED_CLASSES = frozenset({"governed", "glossary"})


def find_reference_findings(
    parsed: ParseResult,
    rel_path: str,
    source_label: str,
    mapping: dict[str, str],
    primary_by_id: set[str],
    primary_alias: set[str],
    foreign_roots: Iterable[tuple[str, set[str]]],
) -> list[Finding]:
    """Reference findings for one parsed governed/glossary-class document.

    *parsed* is the :class:`~docassist.tree.ParseResult` of the document (only
    its tree is read); *foreign_roots* yields ``(label, by_id_set)`` pairs of
    existing foreign corpus roots. Returns findings sorted deterministically
    by ``(line, element_id, code, message)``.
    """
    if parsed.document is None:
        return []
    cls = classify_path(rel_path, mapping)
    if cls not in SCANNED_CLASSES:
        return []

    foreign_list = list(foreign_roots)
    findings: list[Finding] = []
    seen: set[tuple[str, Optional[str], str]] = set()

    def resolve_token(token: str) -> tuple[Optional[str], Optional[str]]:
        """Return ``(code, joined-foreign-labels-or-None)``; ``(None, _)`` when
        the token resolves in the primary corpus (never a finding)."""
        if token in primary_by_id or token in primary_alias:
            return None, None
        hits = [label for label, ids in foreign_list if token in ids]
        if not hits:
            return "DANGLING_REFERENCE", None
        hits.sort()
        return "CROSS_CORPUS_REFERENCE", ", ".join(hits)

    def message_for(code: str, token: str, foreign_labels: Optional[str],
                    element: Element) -> str:
        label = _sanitize(element.label)
        if code == "DANGLING_REFERENCE":
            return (
                f"Dangling reference '{token}' in element '{label}': "
                "the identifier resolves nowhere in the corpus or any configured "
                "corpus root"
            )
        return (
            f"Cross-corpus reference '{token}' in element '{label}' of "
            f"corpus '{source_label}': the identifier is live in corpus(es) "
            f"{foreign_labels}, not in the primary corpus"
        )

    def scan_block(element: Element, block: str, line_no: Optional[int]) -> None:
        for token in _extract_tokens(block):
            code, foreign_labels = resolve_token(token)
            if code is None:
                continue
            dedup_key = (token, element.id, code)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            findings.append(
                Finding(
                    code=code,
                    severity="advisory",
                    message=message_for(code, token, foreign_labels, element),
                    element_id=element.id,
                    line=line_no,
                )
            )

    def walk(element: Element, inherited_line: Optional[int]) -> None:
        # Each block inherits the element's heading line as best-known line
        # (blocks themselves carry no stored line numbers in the two-level
        # model); null only for the synthetic top call, which always has one.
        for block in element.blocks:
            scan_block(element, block, element.line if element.line is not None else inherited_line)
        for child in element.children:
            walk(child, element.line)

    walk(parsed.document, None)
    findings.sort(key=lambda f: (f.line or 0, f.element_id or "", f.code, f.message))
    return findings


def _sanitize(label: str) -> str:
    """Strip ID-shaped tokens from an element label embedded in a message.

    Headings and metadata lines are not body, so a token living only in a
    heading must never reach an audit message — including via the element's
    own label. The label stays verbatim everywhere except here; replacing
    tokens with '<id>' keeps messages informative and deterministic.
    """
    return _TOKEN_SCAN_RE.sub("<id>", label)


def _extract_tokens(text: str) -> list[str]:
    """ID-shaped tokens of *text*, delimiter-checked, order-preserving unique.

    A candidate matches only when both its outer neighbours (if any) are
    neither alphanumeric nor ``-`` — that is the start/end-of-string or a
    non-alphanumeric-non-hyphen character — and the extracted candidate must
    satisfy the full ``ID_RE`` semantics (fullmatch). Inner delimiters never
    disqualify a token: ``D-QN9J6Y7C9B/E-K7M3XWQ9RB`` (slash-delimited pair)
    yields two tokens; ``1-E-VS2SZVS47K`` and ``E-BBBBBBBBBBx`` yield none.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for m in _TOKEN_SCAN_RE.finditer(text):
        candidate = m.group(0)
        if not ID_RE.fullmatch(candidate):
            continue
        start, end = m.span()
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if before.isalnum() or before == "-":
            continue
        if after.isalnum() or after == "-":
            continue
        if candidate not in seen:
            seen.add(candidate)
            tokens.append(candidate)
    return tokens


__all__ = ["find_reference_findings"]