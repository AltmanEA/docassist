"""Read operations of slice S1: ``outline``, ``list_documents``,
``open_element``, ``search_corpus``, ``open_path`` and ``resolve`` over a
governed corpus, with response envelopes.

Envelope contract (target-task.md §§1–3):

- every envelope — success or error — carries ``corpus`` (``label`` always,
  ``root`` echoed exactly as given), ``index`` (``{"status": "fresh"}`` in this
  increment) and ``audit`` (list; empty on errors);
- failure envelopes additionally carry ``error`` = ``{"code", "message",
  "recovery", "hint"?}`` and ``candidates`` only where the contract requires
  it; ``recovery`` is exactly one key (``heal``/``next``, fixed mapping — see
  :data:`_RECOVERY_MAP`), the sibling ``hint`` exists on ``ID_UNRESOLVED``
  only (slice S1 §2.4 AC2);
- audit entries always carry ``code``, ``severity``, ``message``,
  ``element_id`` (null when not applicable) and ``line`` (null when unknown);
- resolution is exact-ID only: never a best-match, never a similarity fallback;
  duplicate hits -> ``AMBIGUOUS`` with candidates sorted by ``(path, line)``;
- scan covers only ``*.md`` recursively, in deterministic sorted order
  (dirnames sorted, filenames sorted); files without H1 are skipped silently;
- read-only: no writes, no cache, no network.

Slice S1c additions (keyword parameters, defaults preserve prior behaviour):

- ``class_map``: iterable of ``"PREFIX=CLASS"`` strings; longest-prefix-wins
  over the document's relative posix path (a prefix matches the document
  itself or one of its ancestor directories, segment-aligned; file-level
  entries are legal), default ``governed``; a malformed
  entry yields the envelope error ``CLASS_MAP_INVALID`` (audit always ``[]``);
- ``corpus_roots``: iterable of ``"LABEL=PATH"`` strings naming foreign
  corpora for cross-corpus resolution (``by_id`` only); a PATH that is not an
  existing directory is skipped silently;
- every document dict carries one derived key ``class``;
- advisory reference findings ``DANGLING_REFERENCE`` /
  ``CROSS_CORPUS_REFERENCE`` (see :mod:`docassist.references`) are appended to
  the owning document's audit entries.

Slice S2 additions (decisions D-S2-2/A + D-S2-5/A + D-S2-4/A):

- index-cache freshness check on all four read operations (see
  :mod:`docassist.index`): OUT_OF_CORPUS keeps priority over any index state;
  no cache -> reads stay fresh from files and nothing is ever created;
  diverged/corrupted/foreign cache -> ``INDEX_STALE`` error envelope
  (``audit=[]``, message names ``reindex``), healed only by :func:`reindex`;
- ``resolve`` walks retired identifiers transitively through
  :func:`docassist.aliases.walk_alias`: current/alias keep their S1b forms
  (the walk stops at the first live successor), ``ambiguous`` reports AMBIGUOUS
  with sorted candidates, ``cycle`` reports ``ALIAS_CYCLE``;
- advisory ``DUPLICATE_ALIAS``: one finding per claimant of a retired id
  claimed by 2+ live elements, attached to the owning documents' audit arrays
  like the S1c reference findings (only governed/glossary scopes scan);
- public :func:`reindex` rebuilds the cache atomically and answers
  ``index = {"status": "rebuilt", "documents": N}`` (the additional ``documents``
  key is allowed); it never itself answers ``INDEX_STALE``.

Slice S1d additions (decisions D-T-1=B′ … D-T-10=A, see :mod:`docassist.terms`):

- advisory term findings ``MALFORMED_MARKER`` / ``TERM_WITHOUT_ENTRY`` /
  ``TERM_DEPRECATED`` are appended to the owning document's audit entries —
  AFTER its parse findings and its reference/duplicate-alias findings
  (D-T-8=A) — on the success envelopes of ``outline``, ``list``, ``open`` and
  ``resolve``; error envelopes keep ``audit=[]`` and gate precedence is
  unchanged;
- public :func:`terms_report` backs the ``terms`` subcommand: gates identical
  to ``list_documents``, plus the derived coverage payload ``terms`` +
  ``summary`` (a metric; its ``audit`` stays ``[]``).

Slice S4 additions (new read-axis surface; defaults preserve prior behaviour):

- :func:`search_corpus` answers the ``search`` subcommand: mechanical per-element
  phrase matching with two disjoint arrays — ``exact_hits`` (case-sensitive
  occurrences) and ``suggestive`` (case-only differences) — ordered by the fixed
  C3 tie-break (occurrence-kind rank equal < word < sub, then path ascending,
  then corpus scan ordinal); hits carry only ``doc_id, element_id, path, line``
  and the envelope's ``audit`` is ALWAYS ``[]``;
- :func:`open_path` answers ``open --path REL [--id E-… | --section LABEL]``:
  the normalized REL must name a scanned document (else ``PATH_UNRESOLVED``;
  escaping/absolute rides ``OUT_OF_CORPUS``), ``--id`` must then resolve to an
  element of THAT file (else ``PATH_ID_MISMATCH``), and ``--section`` selects by
  exact label equality over L1/L2 elements (0 -> ``SECTION_UNRESOLVED``, >1 ->
  ``AMBIGUOUS`` sorted candidates, never a best-match); ok envelopes are
  byte-for-byte the ``open_element`` twins for the same element;
- five single-key ``next`` recovery entries join :data:`_RECOVERY_MAP`:
  ``SEARCH_PHRASE_INVALID``, ``OPEN_SELECTORS_INVALID``, ``SECTION_UNRESOLVED``,
  ``PATH_UNRESOLVED``, ``PATH_ID_MISMATCH``;
- :func:`element_body` exposes one terminal element's body string for the CLI
  layer's ``resolve --with-body`` injection (identity view + ``body`` last).

The shared corpus scan (:func:`scan_corpus`) parses every document the same way
for all four operations.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Optional

from .aliases import walk_alias
from .classify import ClassMapError, classify_path, parse_class_map
from .index import build_index_data, check_cache, collect_files, write_index
from .intent import create_document_precondition_hash, create_path_problem, subtree_hash
from .metadata import ID_RE
from .references import SCANNED_CLASSES, find_reference_findings
from .terms import build_vocabulary, collect_term_stats, find_term_findings
from .tree import Element, Finding, ParseResult, parse_document


# ---------------------------------------------------------------------------
# Slice S1 §2.4 (AC2): fixed recovery mapping for refusal envelopes
# ---------------------------------------------------------------------------

#: Fixed recovery text per refusal code (target-task.md slice S1). Every
#: ``error.recovery`` object carries EXACTLY ONE key: ``heal`` (the heal action;
#: ``INDEX_STALE`` only) or ``next`` (a next action). Interpolated placeholders
#: are written out literally — operators substitute root/corpus at run time.
_RECOVERY_MAP: dict[str, dict[str, str]] = {
    "INDEX_STALE": {
        "heal": "run 'docassist reindex --root <root> --corpus <corpus>' "
                "to rebuild the index cache",
    },
    "INCONSISTENT": {
        "next": "re-apply the same intent+digest — the apply heal arm "
                "completes the missing changelog record",
    },
    "OUT_OF_CORPUS": {"next": "point --root at an existing corpus root directory"},
    "CLASS_MAP_INVALID": {
        "next": "pass well-formed --class-map PREFIX=CLASS entries (CLASS in "
                "governed|glossary|decision-record|exempt|free-form) and retry",
    },
    # Mechanical error-path hint (operator decision §11.3); mirrored by a
    # sibling ``error.hint`` on ID_UNRESOLVED envelopes. NO similar_ids anywhere.
    "ID_UNRESOLVED": {"next": "try 'resolve --id'"},
    "AMBIGUOUS": {
        "next": "pick one path from error.candidates[] and retry with that exact id",
    },
    "MALFORMED_INTENT": {
        "next": "deliver the element-intent as a readable JSON object file and retry",
    },
    "MALFORMED_PLAN": {
        "next": "deliver a well-formed split-plan JSON object file and retry",
    },
    "STALE_PRECONDITION": {
        "next": "re-run 'docassist prepare', re-confirm with the operator, "
                "then apply with the new digest",
    },
    "INTENT_MISMATCH": {
        "next": "re-run 'docassist prepare' to obtain a fresh intent_digest "
                "for the delivered intent",
    },
    "ALREADY_APPLIED": {
        "next": "no action — the change already landed; verify via the "
                "changelog record",
    },
    "CORPUS_MISMATCH": {
        "next": "pass a destination root and label distinct from the source "
                "(--to-root/--to-corpus)",
    },
    "MOVE_COLLISION": {
        "next": "re-run the identical move to converge, or choose --to-path "
                "no different document occupies",
    },
    "PROFILE_INVALID": {
        "next": "fix or remove the profile file (or pass a valid --profile "
                "PATH) and retry; explicit --root/--corpus flags also override it",
    },
    # Slice S3 (C5): data-like misuse of the list delivery flags — the message
    # names the offending flag; recovery is a plain next action, exit 1.
    "LIST_FLAGS_INVALID": {
        "next": "correct the offending list flag named in the message and "
                "retry (--codes: non-empty comma-separated finding codes; "
                "--fields: 1-5 distinct names from id|label|path|version|"
                "status|annotation|class)",
    },
    # Slice S4: the new read-axis surface refusals (single-key `next`, exit 1).
    "SEARCH_PHRASE_INVALID": {
        "next": "pass a non-empty search phrase containing at least one "
                "non-whitespace character and retry",
    },
    "OPEN_SELECTORS_INVALID": {
        "next": "choose exactly one selector form for open — --id alone, "
                "--path alone, --path + --id, or --path + --section — and "
                "retry; --section is legal only together with --path",
    },
    "SECTION_UNRESOLVED": {
        "next": "pick an L1/L2 label that exists verbatim inside the document "
                "at the given path (open it without --section to see its "
                "sections) and retry",
    },
    "PATH_UNRESOLVED": {
        "next": "pass a relative path naming an existing readable *.md "
                "document under the corpus root (the file must carry an H1) "
                "and retry",
    },
    "PATH_ID_MISMATCH": {
        "next": "drop either --id or --path so only one selector remains, or "
                "pass the identifier owned by the document at the given path "
                "and retry",
    },
    # Slice S5 (W1): an intent can address only an id-carrying document.
    "DOC_ID_MISSING": {
        "next": "add '@id' to the owning document, then retry 'intent-template'",
    },
    # Slice S6 (W2): create_document refusals (single-key `next`, exit 1).
    # PATH_OCCUPIED is the HCD-mandated hint for «путь занят/появился».
    "PATH_INVALID": {
        "next": "use a relative markdown path under the corpus root (no "
                "leading '/', '~' or '..' segments, suffix .md) and retry "
                "'intent-template'",
    },
    "PATH_OCCUPIED": {
        "next": "the path is occupied by a file that appeared since the "
                "intent was authored; pick a different relative path or "
                "remove the competing file, then re-run 'intent-template' "
                "and 'prepare'",
    },
    "DOC_ID_TAKEN": {
        "next": "the document identifier is already owned in this corpus; use "
                "a different doc_id — mint a fresh one via 'intent-template "
                "--op create_document' and re-prepare",
    },
}

#: Slice S6 (W2): deterministic refusal-code CONSTANTS shared between the
#: read and write paths (read owns the single source; write imports them).
PATH_INVALID = "PATH_INVALID"
PATH_OCCUPIED = "PATH_OCCUPIED"
DOC_ID_TAKEN = "DOC_ID_TAKEN"

#: D1-A suffix length of a minted create doc_id (twin of mint.py's contract).
_SUFFIX_LENGTH = 10

#: Fallback recovery for any refusal code outside :data:`_RECOVERY_MAP`.
_RECOVERY_FALLBACK = {
    "next": "correct the defect named in the message and retry — refusals write nothing",
}


def _error_envelope(root: str, corpus: str, code: str, message: str,
                    candidates: Optional[list[Any]] = None) -> dict:
    """Standard failure envelope; *candidates* present only when given.

    Slice S1 §2.4 AC2: the ``error`` object additionally carries ``recovery``
    — exactly one key (``heal`` or ``next``) drawn from
    :data:`_RECOVERY_MAP`, falling back to :data:`_RECOVERY_FALLBACK` — plus,
    on ``ID_UNRESOLVED`` only, the mechanical sibling ``hint``. All other keys
    (``ok``, ``code``, ``message``, ``candidates``, ``corpus``, ``index``,
    ``audit``) keep their S1 shapes unchanged.
    """
    error: dict[str, Any] = {"code": code, "message": message}
    if candidates is not None:
        error["candidates"] = candidates
    error["recovery"] = dict(_RECOVERY_MAP.get(code, _RECOVERY_FALLBACK))
    if code == "ID_UNRESOLVED":
        error["hint"] = _RECOVERY_MAP[code]["next"]
    return {
        "ok": False,
        "error": error,
        "corpus": {"label": corpus, "root": root},
        "index": {"status": "fresh"},
        "audit": [],
    }


# ---------------------------------------------------------------------------
# Slice S2: index-cache gate, duplicate-alias advisories, reindex
# ---------------------------------------------------------------------------


def _stale_envelope(root: str, corpus: str) -> dict:
    """``INDEX_STALE`` envelope (D-S2-5/A): message names ``reindex``, audit []."""
    return _error_envelope(
        root,
        corpus,
        "INDEX_STALE",
        f"The index cache under root '{root}' does not match the corpus files; "
        "run 'docassist reindex' to rebuild it",
    )


def _check_freshness(root: str, corpus: str):
    """Cache gate of one read operation.

    Returns None while reads may proceed (no cache, or matching cache);
    otherwise the ``INDEX_STALE`` envelope. Never writes anything.
    """
    verdict = check_cache(root, corpus)
    if verdict.present and not verdict.matches:
        return _stale_envelope(root, corpus)
    return None


# ---------------------------------------------------------------------------
# Slice S3c: integrity gate — post-rename crash contract (shared helper)
# ---------------------------------------------------------------------------

#: Literal prefix of a document's ``@changelog`` metadata value that arms the
#: integrity gate; everything else (legacy free strings, empty, missing) is
#: inert. The token AFTER the prefix is the intent id the changelog must carry
#: as one of its markdown records anywhere under the H1 (S3c trigger condition;
#: DA-2: not HEAD-only — after a later apply lands below, the head no longer
#: names every stamped intent).
APPLIED_CHANGELOG_PREFIX = "applied "

_APPLIED_TOKEN_RE = re.compile(r"^(\S+)(?:\s|$)")
_RECORD_LINE_RE = re.compile(r"^\s*-\s+intent\s+(\S+)(?:\s|$)")


def _default_changelog_path(root: str, corpus: str) -> str:
    """Default per-corpus changelog document path ``<root>/CHANGELOGS/<corpus>.md``."""
    return os.path.join(root, "CHANGELOGS", f"{corpus}.md")


def _extract_applied_intent_id(value: Optional[str]) -> Optional[str]:
    """Intent id named by a ``@changelog`` value starting with ``"applied "`."""
    if not isinstance(value, str) or not value.startswith(APPLIED_CHANGELOG_PREFIX):
        return None
    match = _APPLIED_TOKEN_RE.match(value[len(APPLIED_CHANGELOG_PREFIX):])
    if match is None:
        return None
    return match.group(1)


def _changelog_records(path: str) -> tuple[bool, bool, list[str]]:
    """Read-only parse of ALL markdown record lines of *path*.

    Returns ``(exists, has_records, records)`` where *records* lists EVERY
    ``- intent ...`` record line under the first H1 heading in source order
    (not only the tail). Empty *records* when the file is absent, holds no H1
    or carries no records under it. Strictly read-only: never writes, never
    invokes external tools. The DA-2 consistency predicate runs over this list,
    mirroring the ALREADY_APPLIED whole-file scan on the write side.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return False, False, []
    lines = text.splitlines()
    h1_seen = False
    records: list[str] = []
    for raw in lines:
        if raw.startswith("# ") and not h1_seen:
            h1_seen = True
            continue
        if not h1_seen or not raw.strip():
            continue
        if _RECORD_LINE_RE.match(raw):
            records.append(raw.strip())
    return True, bool(records), records


def _changelog_records_are_consistent(records: list[str], intent_id: str) -> bool:
    """True iff ANY record line contains the substring ``intent <id> ``.

    Position-independent (DA-2): a record naming the stamped intent satisfies
    consistency wherever it sits among the records under the H1. (The former
    head-only view of this predicate false-refused every earlier-stamped
    document once a newer record landed below it — defect DA-2.)
    """
    return any(f"intent {intent_id} " in line for line in records)


def _integrity_error(scan, root: str, corpus: str, cl_path: str) -> Optional[dict]:
    """The INCONSISTENT envelope over *scan*, or None when every stamped
    document's changelog history is consistent (or untriggered).

    Trigger shape (EXACTLY, S3c): a scanned document whose @id resolves and
    whose metadata carries ``@changelog`` starting with the literal prefix
    ``"applied "``; its intent id must then appear in the changelog as ``intent
    <id> `` (substring) on ANY markdown record line under the H1 — position-
    independent since DA-2 (a head-only check false-refused every earlier-
    stamped document once a newer record landed below it). Documents without
    @id are never checked — which also exempts the changelog document itself
    (its records live below the H1 with no per-record metadata lines); other
    @changelog values never trigger. Multiple inconsistent documents: the
    FIRST by scan order (sorted relative posix path) is NAMED AS THE SUBJECT;
    every stamped mismatching document id still appears in the message. The
    message names doc_id(s), the expected intent id(s) and the word
    ``changelog``, plus what the changelog holds (missing file / no records
    under the H1 / records exist but none names the intent). Audit stays [].
    """
    hits: list[tuple[str, str, str]] = []  # (rel, doc_id, intent_id)
    reason: Optional[str] = None
    exists = True
    for rel, result in scan.documents:
        doc = result.document
        assert doc is not None  # scan keeps only parsed documents
        if doc.id is None:
            continue  # unowned document: never checked
        intent_id = _extract_applied_intent_id(doc.changelog)
        if intent_id is None:
            continue  # legacy/empty/missing @changelog value: inert
        exists, has_records, records = _changelog_records(cl_path)
        if _changelog_records_are_consistent(records, intent_id):
            continue
        if not has_records:
            if not exists:
                cur_reason = "the changelog file is missing"
            else:
                cur_reason = ("the changelog file holds no records under its "
                              "H1")
        else:
            cur_reason = ("the changelog carries records but none of them "
                          f"names '{intent_id}'")
        hits.append((rel, doc.id, intent_id))
        if reason is None:
            reason = cur_reason

    if not hits:
        return None
    rel, doc_id, intent_id = hits[0]
    located = rel if exists else cl_path.replace(os.sep, "/")
    others = ", ".join(f"'{_d}' ('applied {_i}')"
                       for _r, _d, _i in hits[1:])
    return _error_envelope(
        root, corpus, "INCONSISTENT",
        f"Document '{doc_id}' ({located}) declares '@changelog: applied "
        f"{intent_id}' but {reason}; the document and the changelog disagree "
        "(crash between the two renames) — complete the missing changelog "
        f"record of corpus '{corpus}' by re-applying intent '{intent_id}' to "
        f"document '{doc_id}'"
        + (f"; further stamped mismatches: {others}" if others else ""),
    )


def _check_integrity(root: str, corpus: str, scan, *, changelog=None):
    """Shared integrity gate of slice S3c (ONE helper for every call site).

    Returns None when the corpus history is consistent (or nothing arms the
    gate); otherwise the ``INCONSISTENT`` error envelope (audit stays []).
    Placement contract: AFTER OUT_OF_CORPUS, BEFORE the INDEX_STALE cache gate
    (a broken history outranks a stale cache). Strictly read-only: it READS
    the changelog file and never writes anything, never invokes git. Used by
    all four read operations AND by prepare/apply.
    """
    cl_path = _default_changelog_path(root, corpus) if changelog is None else changelog
    return _integrity_error(scan, root, corpus, cl_path)


def _duplicate_alias_findings_for_doc(
    rel_path: str,
    result: ParseResult,
    mapping: dict[str, str],
    scan: "CorpusScan",
) -> list[Finding]:
    """``DUPLICATE_ALIAS`` advisories of one document (S2, D-S2-4/A).

    A retired id claimed by 2+ live elements is a split: EVERY claimant gets
    exactly one advisory (element_id = claimant's own id; message names the
    retired id and the claimant count plus the phrase ``duplicate alias``).
    Like the S1c reference findings, only documents whose scope class is
    ``governed`` or ``glossary`` surface them; the owning document receives
    the copy belonging to its element, deduplicated within the element.
    """
    if result.document is None:
        return []
    if classify_path(rel_path, mapping) not in SCANNED_CLASSES:
        return []

    findings: list[Finding] = []
    seen: set[tuple[Optional[str], str]] = set()

    def add(element: Element, retired: str, claimants: list) -> None:
        if element.id is None:
            return  # not addressable: a duplicate-alias entry could not bind
        key = (element.id, retired)
        if key in seen:
            return
        seen.add(key)
        findings.append(
            Finding(
                code="DUPLICATE_ALIAS",
                severity="advisory",
                message=(
                    f"Retired identifier '{retired}' is claimed by "
                    f"{len(claimants)} live elements — duplicate alias: pick "
                    "one successor explicitly or collapse the chain"
                ),
                element_id=element.id,
                line=element.line,
            )
        )

    for element in _iter_elements(result.document):
        for retired in element.replaces:
            claimants = scan.alias_map.get(retired)
            if not claimants or len(claimants) <= 1:
                continue
            if any(entry_element.id == element.id and entry_rel == rel_path
                   for entry_element, entry_rel in claimants):
                add(element, retired, claimants)

    findings.sort(key=lambda f: (f.line or 0, f.element_id or "", f.code, f.message))
    return findings


def _reference_findings_with_dupes_for_doc(
    rel_path: str,
    result: ParseResult,
    source_label: str,
    mapping: dict[str, str],
    scan: "CorpusScan",
    foreign: list[tuple[str, set[str]]],
) -> list[Finding]:
    """Reference findings + DUPLICATE_ALIAS advisories of one document."""
    return (
        _reference_findings_for_doc(rel_path, result, source_label, mapping, scan, foreign)
        + _duplicate_alias_findings_for_doc(rel_path, result, mapping, scan)
    )


def _term_findings_for_scan(
    rel_path: str,
    result: ParseResult,
    mapping: dict[str, str],
    vocabulary: dict,
) -> list[Finding]:
    """S1d term findings of one document (D-T-8=A): appended AFTER the
    document's own parse findings and its S1c reference/duplicate-alias
    findings. ``[]`` for non-governed/glossary classes."""
    return find_term_findings(result, rel_path, mapping, vocabulary)


def reindex(root: str, corpus: str) -> dict:
    """Rebuild the index cache of *root* and answer ``{"status": "rebuilt"}``.

    The ONLY write operation: scans every readable ``*.md`` under *root*,
    snapshots paths/hashes/live ids/replaced ids into
    ``<root>/.docassist/index.json`` atomically, and returns the success
    envelope ``ok=true``, ``index = {"status": "rebuilt", "documents": N}``,
    ``audit=[]``. A nonexistent root keeps ``OUT_OF_CORPUS`` priority; the
    stale state it heals is never reported as ``INDEX_STALE`` here.
    """
    files = collect_files(root)
    if files is None:
        return _error_envelope(
            root,
            corpus,
            "OUT_OF_CORPUS",
            f"Root '{root}' does not exist or is not a directory; "
            "it is outside any governed corpus",
        )

    # One hash read per file, reused for both the snapshot and the parse.
    entries: list[tuple[str, dict]] = []
    parsed_docs = 0
    for rel, digest in files.items():
        full = os.path.join(root, *rel.split("/"))
        try:
            with open(full, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            entries.append((rel, {"content_hash": digest, "doc_id": None,
                                  "ids": [], "replaces": []}))
            continue
        result = parse_document(text, path=rel)
        if result.document is None:
            # Not a document (no H1): hashed in the snapshot, invisible IDs.
            entries.append((rel, {"content_hash": digest, "doc_id": None,
                                  "ids": [], "replaces": []}))
            continue
        parsed_docs += 1
        doc = result.document
        ids: list[str] = []
        replaces: list[str] = []
        for element in _iter_elements(doc):
            if element.id is not None:
                ids.append(element.id)
            for retired in element.replaces:
                replaces.append(retired)
        entries.append((rel, {"content_hash": digest, "doc_id": doc.id,
                              "ids": ids, "replaces": replaces}))

    data = build_index_data(root, corpus, entries)
    write_index(root, data)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "index": {"status": "rebuilt", "documents": parsed_docs},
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

    # 1a0. OUT_OF_CORPUS gate (S2 priority): a bad root outranks every id-level
    # answer — mirrors the sibling readers' check after their scans.
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # 1a. Integrity gate (S3c): broken history outranks a stale cache; placed
    # after the OUT_OF_CORPUS scan and BEFORE the INDEX_STALE cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2): diverged cache blocks any read of it.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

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

    extra_findings = _reference_findings_with_dupes_for_doc(
        rel, parsed, corpus, mapping, scan, foreign
    )
    vocabulary = build_vocabulary(scan, mapping)
    term_findings = _term_findings_for_scan(rel, parsed, mapping, vocabulary)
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
        "audit": [_audit_entry(f) for f in
                  list(parsed.findings) + extra_findings + term_findings],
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

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    docs: list[dict] = []
    audit: list[dict] = []
    vocabulary = build_vocabulary(scan, mapping)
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
        # parse findings first, then its reference and duplicate-alias findings,
        # then its S1d term findings (D-T-8=A).
        extra_findings = _reference_findings_with_dupes_for_doc(
            rel, result, corpus, mapping, scan, foreign
        )
        term_findings = _term_findings_for_scan(rel, result, mapping, vocabulary)
        audit.extend(_audit_entry(f) for f in
                     list(result.findings) + extra_findings + term_findings)

    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "documents": docs,
        "index": {"status": "fresh"},
        "audit": audit,
    }


# ---------------------------------------------------------------------------
# terms_report (S1d): the `terms` subcommand payload
# ---------------------------------------------------------------------------


def terms_report(root: str, corpus: str, *, class_map=(), corpus_roots=()) -> dict:
    """Derived coverage report of the primary corpus (D-T-5=A).

    Gate order identical to ``list``: CLASS_MAP_INVALID before any scan, then
    OUT_OF_CORPUS, integrity, index-cache — every error keeps ``audit`` [].
    On success: ``terms`` (ordered by document rel path ascending, then entry
    ordinal) plus the ``summary`` object; foreign corpus roots never feed the
    vocabulary and are never scanned.
    """
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, _foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(_foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, _foreign_or_error["message"]
        )

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    vocabulary = build_vocabulary(scan, mapping)
    stats = collect_term_stats(scan, mapping, vocabulary)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "terms": stats["terms"],
        "summary": stats["summary"],
        "index": {"status": "fresh"},
        "audit": [],
    }


# ---------------------------------------------------------------------------
# search_corpus (S4/C3): mechanical phrase search — hits only, never bodies
# ---------------------------------------------------------------------------

#: Occurrence-kind ranks of the fixed C3 tie-break (best rank first).
_MATCH_KIND_RANK = {"equal": 0, "word": 1, "sub": 2}


def _occurrence_rank(phrase: str, candidate: str) -> Optional[int]:
    """Best occurrence kind (its rank) of *phrase* inside *candidate*, or None.

    Three mechanical kinds (C3), all case-sensitive here: ``equal`` — the
    candidate IS the phrase; ``word`` — the whole-word regex
    ``(?<!\\w)<escaped>(?!\\w)`` matches; ``sub`` — plain substring containment.
    The BEST achievable rank wins; whitespace inside *phrase* is irrelevant to
    the matching itself (the tests pin the raw phrase, not token equality).
    """
    if candidate == phrase:
        return _MATCH_KIND_RANK["equal"]
    if re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", candidate):
        return _MATCH_KIND_RANK["word"]
    if phrase in candidate:
        return _MATCH_KIND_RANK["sub"]
    return None


def _match_candidates(element: Element, match: str) -> list[str]:
    """Own-source candidate strings of one element under scope *match*.

    ``body`` → the element's OWN body (joined blocks; descendants' text is a
    different element's business); ``label`` → the label; ``all`` → both, so
    an element is hit once with the best rank any source achieves.
    """
    sources: list[str] = []
    if match in ("body", "all"):
        sources.append("\n\n".join(element.blocks))
    if match in ("label", "all"):
        sources.append(element.label)
    return sources


def search_corpus(root: str, corpus: str, phrase: str, *,
                  match: str = "body", class_map=(), corpus_roots=()) -> dict:
    """Mechanical phrase search over every element of every scanned document.

    Gate order identical to the sibling readers: CLASS_MAP_INVALID before any
    scan, then OUT_OF_CORPUS, integrity, index-cache. Foreign corpus roots are
    resolver-feed only and NEVER feed search results. Every scanned element
    (document/L1/L2, pre-order within each path-ascending document — the same
    enumeration as :func:`_iter_elements` over :class:`CorpusScan`) yields at
    most one entry per array:

    - ``exact_hits[]`` — elements with at least one case-sensitive occurrence
      (any kind); their rank is the best kind achieved;
    - ``suggestive[]`` — elements that match ONLY case-insensitively, ranked on
      the lower-cased pair by the same equal/word/sub rules.

    The arrays are disjoint (an exact hit never rides suggestive). Order inside
    each array is the fixed C3 tie-break: kind rank (equal < word < sub), then
    path ascending, then the corpus-wide scan ordinal. Hit entries carry
    EXACTLY ``{doc_id, element_id, path, line}`` — no bodies, no scores; the
    envelope's ``audit`` is ALWAYS ``[]`` (mechanical, no findings computed).
    Phrase validation stays CLI-layer and precedes this call (fail fast).
    """
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    exact_hits: list[tuple] = []
    suggestive: list[tuple] = []
    ordinal = 0
    lowered_phrase = phrase.lower()
    for rel, result in scan.documents:
        doc = result.document
        assert doc is not None  # scan keeps only documents
        for element in _iter_elements(doc):
            ordinal += 1
            candidates = _match_candidates(element, match)
            rank = min((r for c in candidates
                        if (r := _occurrence_rank(phrase, c)) is not None),
                       default=None)
            if rank is not None:
                exact_hits.append((rank, rel, ordinal, element, doc))
                continue  # exact wins over suggestive for this element
            low_candidates = [c.lower() for c in candidates]
            sugg_rank = min((r for c in low_candidates
                             if (r := _occurrence_rank(lowered_phrase, c)) is not None),
                            default=None)
            if sugg_rank is not None:
                suggestive.append((sugg_rank, rel, ordinal, element, doc))

    def sort_key(entry: tuple) -> tuple:
        rank, rel, ordn, _element, _doc = entry
        return (rank, rel, ordn)

    def hit_entry(entry: tuple) -> dict:
        _rank, rel, _ordn, element, doc = entry
        return {
            "doc_id": doc.id,
            "element_id": element.id,
            "path": rel,
            "line": element.line,
        }

    exact_hits.sort(key=sort_key)
    suggestive.sort(key=sort_key)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "search": {
            "phrase": phrase,
            "match": match,
            "exact_hits": [hit_entry(e) for e in exact_hits],
            "suggestive": [hit_entry(e) for e in suggestive],
        },
        "index": {"status": "fresh"},
        "audit": [],
    }


# ---------------------------------------------------------------------------
# open_path (S4/C2): the --path REL selector family over open_element
# ---------------------------------------------------------------------------


def _open_document_envelope(rel: str, owning: ParseResult, element: Element,
                            root: str, corpus: str,
                            mapping: dict[str, str], scan: "CorpusScan",
                            foreign) -> dict:
    """The byte-for-byte ``open_element`` ok envelope for ONE resolved element.

    Shared tail of :func:`open_element` and :func:`open_path`: link parents,
    run the per-document findings pipeline (own parse findings + reference /
    duplicate-alias + term findings) and emit ``ok, corpus, doc, element,
    index, audit`` with ``element = _element_with_body(...)``.
    """
    doc = owning.document
    assert doc is not None
    _link_parents(doc)

    extra_findings = _reference_findings_with_dupes_for_doc(
        rel, owning, corpus, mapping, scan, foreign
    )
    vocabulary = build_vocabulary(scan, mapping)
    term_findings = _term_findings_for_scan(rel, owning, mapping, vocabulary)
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "doc": _doc_dict(rel, doc, mapping),
        "element": _element_with_body(element),
        "index": {"status": "fresh"},
        "audit": [_audit_entry(f) for f in
                  list(owning.findings) + extra_findings + term_findings],
    }


def open_path(root: str, corpus: str, rel_path: str, *,
              element_id: Optional[str] = None, section: Optional[str] = None,
              class_map=(), corpus_roots=()) -> dict:
    """Open one element addressed through a REL path plus optional selectors.

    Selector forms (CLI-layer validated before this call): ``--path`` alone ->
    the document element of that file; ``--path`` + ``--id`` -> the element via
    the SAME rules as :func:`open_element`, but its file must equal the given
    normalized REL (else ``PATH_ID_MISMATCH``, no candidates key); ``--path`` +
    ``--section LABEL`` -> L1/L2 elements of the document at the REL path
    whose label equals LABEL exactly (case-sensitive string equality, document
    excluded): one match -> that element, zero -> ``SECTION_UNRESOLVED``,
    several -> ``AMBIGUOUS`` sorted by ``(path, line)``, never a best-match.
    (Operator decision 2026-12-17: the candidate set is scoped to the document
    at REL — same-label sections in OTHER files never ride the candidates.)

    Path handling: ``os.path.normpath`` folds harmless middle segments
    (``docs/../docs/host.md`` → ``docs/host.md``); an absolute REL or one still
    leading with ``..`` escapes the root and rides ``OUT_OF_CORPUS`` (message
    names the path); anything else that does not name an existing readable
    ``*.md`` document WITH an H1 under the root is ``PATH_UNRESOLVED``.

    Gate order identical to :func:`open_element` (class-map, OUT_OF_CORPUS,
    integrity, INDEX_STALE) BEFORE path resolution; ok envelopes are
    byte-for-byte the ``open_element`` twins for the same element.
    """
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )
    foreign = foreign_or_error

    normalized = os.path.normpath(rel_path).replace(os.sep, "/")

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    # Path resolution AFTER every shared gate (C2 contract).
    if os.path.isabs(rel_path) or normalized.startswith("../") \
            or normalized == "..":
        return _error_envelope(
            root, corpus, "OUT_OF_CORPUS",
            f"Path '{rel_path}' lies outside the corpus root '{root}': it is "
            "absolute or escapes the root via '..'; pass a relative path "
            "inside the corpus",
        )
    if not normalized.endswith(".md"):
        return _error_envelope(
            root, corpus, "PATH_UNRESOLVED",
            f"Path '{normalized}' does not name a governed document: only "
            "*.md files under the corpus root can be opened by path "
            "(directories and other files are not documents)",
        )

    owning = next((result for r, result in scan.documents if r == normalized), None)
    if owning is None:
        return _error_envelope(
            root, corpus, "PATH_UNRESOLVED",
            f"No governed document was found at path '{normalized}' under root "
            f"'{root}': the file is missing, unreadable or carries no H1 "
            f"(\"# \") heading, so it is not a document",
        )
    doc = owning.document
    assert doc is not None  # scan keeps only parsed documents

    if element_id is not None:
        if not ID_RE.match(element_id):
            return _invalid_id_envelope(root, corpus, element_id)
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
                f"Identifier '{element_id}' resolves to more than one element "
                f"under root '{root}'; pick one candidate explicitly",
                candidates=candidates,
            )
        element, owned_rel = matches[0]
        if owned_rel != normalized:
            return _error_envelope(
                root, corpus, "PATH_ID_MISMATCH",
                f"Identifier '{element_id}' lives in '{owned_rel}', not in the "
                f"requested path '{normalized}': --id and --path name different "
                "documents; drop one selector or pass the id owned by the "
                f"document at '{normalized}'",
            )
        return _open_document_envelope(normalized, owning, element, root,
                                       corpus, mapping, scan, foreign)

    if section is not None:
        # Operator decision 2026-12-17: the candidate set is narrowed to the
        # document at REL — same-label sections in OTHER documents never join
        # it; a label that exists only elsewhere reads SECTION_UNRESOLVED here.
        sections: list[Element] = [
            element
            for element in _iter_elements(doc)
            if element.kind in ("L1", "L2") and element.label == section
        ]
        if not sections:
            return _error_envelope(
                root, corpus, "SECTION_UNRESOLVED",
                f"No L1/L2 section with the label '{section}' exists in the "
                f"document at path '{normalized}' (exact label equality, "
                "never a best-match)",
            )
        if len(sections) > 1:
            candidates = [_candidate((element, normalized))
                          for element in sections]
            candidates.sort(key=lambda c: (c["path"], c["line"]))
            return _error_envelope(
                root, corpus, "AMBIGUOUS",
                f"The label '{section}' names {len(sections)} L1/L2 sections "
                f"inside the document at path '{normalized}'; no best-match "
                "is picked — choose one candidate explicitly",
                candidates=candidates,
            )
        element = sections[0]
        return _open_document_envelope(normalized, owning, element, root, corpus,
                                       mapping, scan, foreign)

    # --path alone: the document element itself.
    return _open_document_envelope(normalized, owning, doc, root, corpus,
                                   mapping, scan, foreign)


def element_body(root: str, corpus: str, identifier: str) -> Optional[str]:
    """Body string of the terminal element behind *identifier*, or None.

    Backs the CLI layer's ``resolve --with-body`` injection: runs the SAME
    gates and alias walk as :func:`resolve` and returns ``"\\n\\n".join(blocks)``
    of the terminal element ONLY when resolve would answer an ok envelope.
    Any refusal, malformed id or unresolvable chain yields None (the CLI never
    transforms refusals — the flag simply finds nothing to inject).
    """
    env = resolve(root, corpus, identifier)
    if not env.get("ok"):
        return None
    current = env["identity"]["current"]
    for entries in scan_corpus(root, corpus).by_id.values():
        for element, _rel in entries:
            if element.id == current:
                return "\n\n".join(element.blocks)
    return None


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

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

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
    return _open_document_envelope(rel, owning, element, root, corpus,
                                   mapping, scan, foreign)


# ---------------------------------------------------------------------------
# resolve (S1b §3)
# ---------------------------------------------------------------------------


def resolve(root: str, corpus: str, identifier: str, *, class_map=(), corpus_roots=()) -> dict:
    """Resolve *identifier* (live ID or transitive ``@replaces`` chain) to identity."""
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

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    # Per target-task.md §3 (S2): the walk is TRANSITIVE through
    # docassist.aliases.walk_alias — live wins at step 0 (a self-claim on a
    # live id resolves "current" and never loops); otherwise every retired id
    # is followed claimant by claimant, stopping at the FIRST live successor
    # (never walking past it). Outcomes:
    #   current/alias -> S1b envelope forms, chain from the walk;
    #   unresolved    -> ID_UNRESOLVED "retired without successor";
    #   ambiguous     -> AMBIGUOUS with sorted candidates, no winner picked;
    #   cycle         -> ALIAS_CYCLE error (loop closure; unreachable through
    #                    real documents, guarded for corrupted graph state).

    walk_result = walk_alias(scan.alias_map, scan.by_id, identifier)

    def _success(resolved_element: Element, rel: str, status: str,
                 chain_ids: list[str], current: str) -> dict:
        owning = next(result for r, result in scan.documents if r == rel)
        doc = owning.document
        assert doc is not None
        _link_parents(doc)
        extra_findings = _reference_findings_with_dupes_for_doc(
            rel, owning, corpus, mapping, scan, foreign
        )
        vocabulary = build_vocabulary(scan, mapping)
        term_findings = _term_findings_for_scan(rel, owning, mapping, vocabulary)
        return {
            "ok": True,
            "corpus": {"label": corpus, "root": root},
            "identity": {
                "requested": identifier,
                "current": current,
                "kind": resolved_element.kind,
                "status": status,
                "chain": chain_ids,
            },
            "doc": _doc_dict(rel, doc, mapping),
            "element": _element_identity(resolved_element),
            "index": {"status": "fresh"},
            "audit": [_audit_entry(f) for f in
                      list(owning.findings) + extra_findings + term_findings],
        }

    def _ambiguous(candidates: list, message: str) -> dict:
        ordered = [_candidate(c) for c in candidates]
        ordered.sort(key=lambda c: (c["path"], c["line"]))
        return _error_envelope(root, corpus, "AMBIGUOUS", message, candidates=ordered)

    if walk_result.kind == "cycle":
        tail = walk_result.chain[-1] if len(walk_result.chain) > 1 else identifier
        return _error_envelope(
            root,
            corpus,
            "ALIAS_CYCLE",
            f"Alias chain starting at '{identifier}' cycles back to "
            f"'{tail}': the @replaces chain under root '{root}' contains a "
            "loop; no terminal successor exists",
        )

    if walk_result.kind == "unresolved":
        return _error_envelope(
            root,
            corpus,
            "ID_UNRESOLVED",
            f"Identifier '{identifier}' was retired without successor "
            f"under root '{root}'",
        )

    if walk_result.kind == "ambiguous":
        split_message = (
            f"Retired identifier '{walk_result.chain[-1]}' is claimed by more "
            f"than one element under root '{root}'; no winner is picked, pick "
            "one candidate explicitly"
        )
        return _ambiguous(walk_result.claimants, split_message)

    # kinds current | alias: final is the first live (element, rel) of the walk.
    current = walk_result.chain[-1]
    terminal_entries = scan.by_id.get(current, [])
    if len(terminal_entries) > 1:
        return _ambiguous(
            terminal_entries,
            f"Identifier '{current}' resolves to more than one element under "
            f"root '{root}'; pick one candidate explicitly",
        )
    resolved_element, rel = terminal_entries[0]
    status = "current" if walk_result.kind == "current" else "alias"
    return _success(resolved_element, rel, status, walk_result.chain, current)


# ---------------------------------------------------------------------------
# intent_template (slice S5/W1): emit a ready element-intent skeleton
# ---------------------------------------------------------------------------

#: Position kinds target the PARENT (``{parent_id, paragraph_ordinal}``); every
#: other op kind targets an existing element directly (``{element_id}``).
_POSITION_KINDS = frozenset({"insert_after", "mint"})

#: Per-kind required-field placeholders beyond ``rationale``, in emitted key
#: order — twin of :data:`docassist.intent._REQUIRED_BY_KIND` plus the fixed
#: placeholder literals of target-task.md §step 5 (plain non-empty strings so
#: the skeleton is schema-valid before filling).
_TEMPLATE_PLACEHOLDERS: dict[str, tuple[tuple[str, str], ...]] = {
    "replace_body": (("body", "<FILL: new body text>"),),
    "replace_annotation": (("annotation", "<FILL: new annotation>"),),
    # BLG-sess-docassist-pilot-4: insert_after's label is schema-required;
    # annotation stays optional (absent => no field rendered), so the
    # skeleton emits no annotation placeholder for it.
    "insert_after": (("label", "<FILL: new section label>"),),
    "delete": (),
    "rename_label": (("label", "<FILL: new label>"),),
    "mint": (
        ("label", "<FILL: new section label>"),
        ("annotation", "<FILL: annotation>"),
        ("body", "<FILL: new element body>"),
    ),
}


def intent_template(root: str, corpus: str, op_kind: str, identifier: str, *,
                    class_map=(), corpus_roots=()) -> dict:
    """Emit the element-intent skeleton for one *op_kind* over *identifier*.

    The mechanical twin of what ``prepare`` recomputes: the *identifier*
    resolves EXACTLY through :func:`docassist.write._resolve_within` (imported
    LOCALLY inside this function — declared deviation to keep the module-level
    read↔write import cycle out; retired inputs land on their terminal
    successor), and every kind's ``precondition_hash`` is
    :func:`~docassist.intent.subtree_hash` of the RESOLVED element — mint and
    insert_after hash their PARENT subtree (write.py Step 6 precedent: the new
    element has no identity yet). ``base_version`` twins prepare's
    ``current_version`` rule (an absent/empty ``@version`` counts as ``"0"``).

    Slice S6 (W2): for *op_kind* ``create_document`` the *identifier* is the
    RELATIVE target path (never an id): gate order adds PATH_INVALID right
    after CLASS_MAP_INVALID and BEFORE any scan, the skeleton mints a FRESH
    D- doc_id (taken = live ids + aliases; minting writes nothing) and emits
    the pinned create key set ``{intent_id, corpus, doc_id, path, title,
    base_version, ops}`` — NO ``summary``. The six element kinds keep their
    contract byte-identical.

    Gate order identical to :func:`open_element`/:func:`search_corpus`:
    CLASS_MAP_INVALID before any scan, then OUT_OF_CORPUS, integrity
    (INCONSISTENT), INDEX_STALE. Id malformedness is data (the
    ``_invalid_id_envelope`` twin), never a usage error. Ok envelope keys are
    exactly ``ok, corpus, intent, index, audit`` with ``index =
    {"status": "fresh"}`` and ``audit`` ALWAYS ``[]`` (mechanical, computes no
    findings — ``search`` precedent). ``annotation_reviewed`` stays ``false``
    for EVERY kind: pre-setting ``true`` would launder the review obligation
    of the three review-obligatory kinds. Read-only: writes nothing anywhere.
    """
    # 0. Invalid class-map entry: rejected before any scan; audit stays [].
    mapping, foreign_or_error = _parse_s1c_args(class_map, corpus_roots)
    if mapping is None:
        assert isinstance(foreign_or_error, dict)
        return _invalid_class_map_envelope(
            root, corpus, foreign_or_error["message"]
        )

    # 0a. Slice S6 (W2): create_document takes a relative PATH, not an id —
    # shape-checked BEFORE any scan (malformed path is data, exit 1).
    if op_kind == "create_document":
        problem = create_path_problem(identifier)
        if problem is not None:
            shown = identifier if identifier else "(empty)"
            return _error_envelope(
                root, corpus, PATH_INVALID,
                f"Invalid create_document target path '{shown}': {problem}",
            )

    # 1. Malformed identifier: the resolve twin envelope verbatim (data, exit
    # 1). Slice S6 (W2): create_document NEVER rides this gate — its
    # --target is a relative path already shape-checked at step 0a.
    if op_kind != "create_document" and not ID_RE.match(identifier):
        return _invalid_id_envelope(root, corpus, identifier)

    scan = scan_corpus(root, corpus)
    if scan.out_of_corpus_error is not None:
        return _error_envelope(root, corpus, "OUT_OF_CORPUS", scan.out_of_corpus_error)

    # 1a. Integrity gate (S3c): after OUT_OF_CORPUS, BEFORE the cache gate.
    integrity = _check_integrity(root, corpus, scan)
    if integrity is not None:
        return integrity

    # 1b. Index-cache gate (S2), after the OUT_OF_CORPUS check.
    stale = _check_freshness(root, corpus)
    if stale is not None:
        return stale

    # 2. Slice S6 (W2): create skeletons need no resolution — the target does
    # not exist yet; its precondition hash proves ABSENCE. Mint a fresh doc_id
    # disjoint from every live id and alias (minting never writes). The mint
    # is DETERMINISTIC over the corpus state (same scan -> same token, so the
    # compact/--pretty delivery twins of one skeleton agree byte-for-byte);
    # any corpus change shifts the derivation, and collisions with *taken*
    # re-derive through mint_id's random twin until disjoint.
    if op_kind == "create_document":
        from .mint import CROCKFORD_ALPHABET, mint_id

        taken = set(scan.by_id.keys()) | set(scan.alias_map.keys())
        rel = identifier
        digest = hashlib.sha256(
            json.dumps(
                {"root": root, "corpus": corpus, "rel": rel,
                 "ids": sorted(taken)},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        candidate = "D-" + "".join(
            CROCKFORD_ALPHABET[int(digest[i * 5:(i + 1) * 5], 16)
                               % len(CROCKFORD_ALPHABET)]
            for i in range(_SUFFIX_LENGTH)
        )
        if candidate in taken:
            # Astronomically unlikely; mint_id's random twin guarantees the
            # disjointness contract either way.
            candidate = mint_id("doc", taken)
        doc_id = candidate
        op: dict[str, Any] = {
            "op": "create_document",
            "target": {},
            "precondition_hash": create_document_precondition_hash(rel),
            "rationale": "<FILL: why this change>",
            "body": "<FILL: new document body>",
            "annotation_reviewed": False,
        }
        return {
            "ok": True,
            "corpus": {"label": corpus, "root": root},
            "intent": {
                "intent_id": "<FILL: unique intent id>",
                "corpus": corpus,
                "doc_id": doc_id,
                "path": rel,
                "title": "<FILL: document title>",
                "base_version": "0",
                "ops": [op],
            },
            "index": {"status": "fresh"},
            "audit": [],
        }

    # 2. Resolution THROUGH prepare's own resolver (local import — the
    # declared twinning rule): failure tuples ride standard refusals with
    # prepare's byte-twin messages/candidates.
    from .write import _resolve_within

    resolution = _resolve_within(scan.by_id, scan.alias_map, identifier)
    if isinstance(resolution[0], str):
        code, message = resolution[0], resolution[1]
        candidates = resolution[2] if len(resolution) > 2 else None
        return _error_envelope(root, corpus, code, message, candidates)
    element, owner_rel = resolution

    # 3. Owning document = root of the parent chain (parents linked locally —
    # scan_corpus does not link them; the _chain-consumer pattern above does).
    owning_doc = next((result.document for r, result in scan.documents
                       if r == owner_rel), None)
    if owning_doc is not None:
        _link_parents(owning_doc)
    chain = _chain(element)
    owning_element = chain[0] if chain else owning_doc
    if owning_element is None or owning_element.id is None:
        return _error_envelope(
            root, corpus, "DOC_ID_MISSING",
            f"Document at '{owner_rel}' carries no @id; an intent cannot "
            "address it — assign an @id to the document first",
        )

    # 4. base_version twins write.py prepare's current_version normalization.
    base_version = (owning_element.version
                    if owning_element.version not in (None, "") else "0")

    # 5. One op object: shared fields, then the kind placeholders, then
    # annotation_reviewed LAST (always false — see docstring).
    precondition_hash = subtree_hash(element)
    if op_kind in _POSITION_KINDS:
        # The resolved element IS the parent: position kinds never carry
        # element_id; ordinal 0 is the mechanical default the worker may adjust.
        target = {"parent_id": element.id, "paragraph_ordinal": 0}
    else:
        # Terminal resolved id: retired inputs already landed on their successor.
        target = {"element_id": element.id}
    op: dict[str, Any] = {
        "op": op_kind,
        "target": target,
        "precondition_hash": precondition_hash,
        "rationale": "<FILL: why this change>",
    }
    for key, placeholder in _TEMPLATE_PLACEHOLDERS[op_kind]:
        op[key] = placeholder
    op["annotation_reviewed"] = False

    # 6./7. Skeleton + ok envelope with the exact pinned key orders.
    return {
        "ok": True,
        "corpus": {"label": corpus, "root": root},
        "intent": {
            "intent_id": "<FILL: unique intent id>",
            "corpus": corpus,
            "doc_id": owning_element.id,
            "base_version": base_version,
            "summary": "<FILL: one-line human summary>",
            "ops": [op],
        },
        "index": {"status": "fresh"},
        "audit": [],
    }
