"""Cross-corpus document move — slice S4b (decision D-S4-1/A: an explicit
OPERATOR command, peer of ``reindex``/``mint``; no digest flow).

One document moves from the source corpus root to the target corpus root with
its ID and bytes PRESERVED (paths are not in IDs):

    move_document(root, corpus, doc_id, to_root, to_corpus, *,
                  to_path=None, changelog=None, to_changelog=None) -> dict

Semantics (design §6, fixed by target-task-s4b.md):

1. The whole file moves under the SAME relative path inside the destination
   root (``--to-path`` overrides); ``@id``/``@version`` survive byte-identically.
2. ONE changelog record in EACH corpus changelog (source: moved out; target:
   moved in), template::

       - move <doc_id> digest <move_digest> doc <doc_id> <src>-><dst> \
elements <ids>: moved <src>-><dst> via docassist move

   where ``move_digest`` is sha256 over the canonical JSON of
   {doc_id, src_corpus, dst_corpus, to_path} (first 16 hex chars) and
   ``elements`` lists the document id + its L1 ids.
3. Index caches: refreshed at each root ONLY when one existed before the move
   (D-S3-7 carried); absent caches are NEVER created.

Gate order (target-task §Gate order; every refusal writes NOTHING anywhere):

1. CORPUS_MISMATCH — roots or labels equal (a move is a two-root operation);
2. OUT_OF_CORPUS — either root missing; source & target scans must be healthy;
3. INCONSISTENT — the shared S3c integrity gate over BOTH trees;
4. ID_UNRESOLVED / AMBIGUOUS — the doc id resolves to exactly one DOCUMENT
   element in the source scan (non-document kinds refuse naming the kind);
5. MOVE_COLLISION — (a) the doc id already lives in the TARGET corpus as a
   DIFFERENT document (message names the holder's rel path) or (b) the
   destination path is occupied by a NON-IDENTICAL file;
6. (OUT_OF_CORPUS for an escaping ``--to-path``, resolved early so refusals
   never touch disk regardless of gate order.)

Writes W1..W4 (each individually atomic through the existing helpers):
W1 destination document (``_atomic_write_bytes``, byte-identical payload);
W1.5 history port (D-S4-5/A): every changelog record naming this doc — the
applied record behind an ``@changelog: applied`` stamp and earlier move
records — copied from the source changelog into the target changelog,
append-only and never duplicated (the source changelog is never modified);
W2 move-in record appended to the TARGET changelog (``_append_changelog``);
W3 source file removed (``os.remove``, no-op when already absent);
W4 move-out record appended to the SOURCE changelog.

Idempotent crash recovery: both record appends skip when the changelog ALREADY
carries this digest's ``move <doc_id> digest <move_digest>`` marker, and W3 is
a no-op when the source file is gone — so re-running the identical move after
any mid-sequence crash converges (exactly one record per changelog, the doc
living only at the destination). A destination copy that is BYTE-IDENTICAL to
the moving document is crash-recovery state, NOT a collision; the converge
rule exempts it from both collision arms.

The envelope carries ``changed_paths`` keyed by corpus label with rel paths
RELATIVE TO THEIR OWN ROOT (the caller's commit manifest — docassist never
commits, D-S4-3/A)::

    {"<src_label>": [src doc rel, src changelog rel, src cache rel?],
     "<dst_label>": [dst doc rel, dst changelog rel, dst cache rel?]}
"""

from __future__ import annotations

import hashlib
import json
import os

from .index import build_index_data, cache_path, collect_files, write_index
from .read import (
    _check_integrity,
    _default_changelog_path,
    _error_envelope,
    _iter_elements,
    scan_corpus,
)
from .tree import parse_document
from .write import _append_changelog, _atomic_write_bytes


class _MoveGateError(Exception):
    """Internal refusal carrier; unwrapped into the error envelope once."""

    def __init__(self, code: str, message: str, candidates=None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.candidates = candidates


def move_document(root: str, corpus: str, doc_id: str, to_root: str,
                  to_corpus: str, *, to_path=None, changelog=None,
                  to_changelog=None) -> dict:
    """Move one document between two corpora (slice S4b contract).

    See the module docstring for gates, write order, the converge rule and
    the label-keyed ``changed_paths`` manifest. Refusals write NOTHING
    anywhere and carry no temp-file residue (every write goes through the
    atomic helpers of :mod:`docassist.write` / :mod:`docassist.index`).
    """
    try:
        return _move_checked(root, corpus, doc_id, to_root, to_corpus,
                             to_path, changelog, to_changelog)
    except _MoveGateError as exc:
        candidates = exc.candidates if exc.candidates is not None else None
        return _error_envelope(root, corpus, exc.code, exc.message, candidates)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_rel(to_root: str, rel: str) -> str:
    """Join *rel* inside *to_root*, refusing escapes (posix-normalised).

    Absolute inputs and any traversal that lands outside *to_root* resolve to
    ``None`` so the caller can answer OUT_OF_CORPUS without touching disk.
    """
    cleaned = rel.strip().replace(os.sep, "/").lstrip("/")
    joined = os.path.normpath(os.path.join(to_root, *cleaned.split("/")))
    base = os.path.normpath(to_root)
    prefix = base + os.sep
    if not joined.startswith(prefix):
        return None
    return joined


def _sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _move_digest(doc_id: str, src_corpus: str, dst_corpus: str,
                 rel: str) -> str:
    """Canonical-JSON digest marker of one move identity (spec §record)."""
    canonical = json.dumps(
        {"doc_id": doc_id, "src_corpus": src_corpus, "dst_corpus": dst_corpus,
         "to_path": rel},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return _sha256_hex(canonical.encode("utf-8"))[:16]


def _changelog_has_move_record(path: str, doc_id: str, digest: str) -> bool:
    """True when the changelog file already carries this move's marker line.

    Read-only skip-check of the idempotence contract (W2/W4): marker is the
    exact substring ``- move <doc_id> digest <digest>``.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return False
    marker = f"- move {doc_id} digest {digest}"
    return any(line.startswith(marker) for line in text.splitlines())


def _port_doc_history(cl_src: str, cl_dst: str, doc_id: str,
                      to_corpus: str) -> None:
    """Copy every changelog record naming *doc_id* from source to target (W1.5).

    D-S4-5/A (2026-12-15): a stamped document (``@changelog: applied <intent>``)
    keeps its applied record — and every earlier record naming the doc — in the
    SOURCE changelog. A plain file move would strand them there and the
    destination's S3c integrity gate would then refuse every read of the doc
    with INCONSISTENT. Each record line is appended to the target changelog in
    source chronology; lines the target already carries are never duplicated
    (idempotent re-runs and repeated moves stay byte-stable). The source
    changelog is NEVER modified: history is ported by copy, not by cut.
    """
    try:
        with open(cl_src, encoding="utf-8") as fh:
            src_lines = fh.read().splitlines()
    except OSError:
        return  # no source history to port
    records = [line for line in src_lines
               if (line.startswith("- intent ") and f" doc {doc_id} " in line)
               or line.startswith(f"- move {doc_id} ")]
    if not records:
        return
    try:
        with open(cl_dst, encoding="utf-8") as fh:
            existing = set(fh.read().splitlines())
    except OSError:
        existing = set()
    for record in records:
        if record not in existing:
            _append_changelog(cl_dst, to_corpus, record)
            existing.add(record)


def _refresh_existing_cache(root: str, corpus: str) -> None:
    """Rebuild the index cache of *root* from scratch — ONLY when it existed.

    Same deterministic feed :func:`docassist.read.reindex` uses; an absent
    cache is never created (D-S3-7 carried, refresh-only-if-exists).
    """
    files = collect_files(root) or {}
    entries: list[tuple[str, dict]] = []
    for rel, file_digest in files.items():
        full = os.path.join(root, *rel.split("/"))
        try:
            with open(full, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            entries.append((rel, {"content_hash": file_digest, "doc_id": None,
                                  "ids": [], "replaces": []}))
            continue
        parsed = parse_document(text, path=rel)
        if parsed.document is None:
            entries.append((rel, {"content_hash": file_digest, "doc_id": None,
                                  "ids": [], "replaces": []}))
            continue
        ids: list[str] = []
        replaces: list[str] = []
        for el in _iter_elements(parsed.document):
            if el.id is not None:
                ids.append(el.id)
            replaces.extend(el.replaces)
        entries.append((rel, {"content_hash": file_digest,
                              "doc_id": parsed.document.id,
                              "ids": ids, "replaces": replaces}))
    write_index(root, build_index_data(root, corpus, entries))


# ---------------------------------------------------------------------------
# Gate chain + writes
# ---------------------------------------------------------------------------


def _move_checked(root, corpus, doc_id, to_root, to_corpus,
                  to_path, changelog, to_changelog) -> dict:
    # Gate: same root AND label — a move is a two-root/two-label operation.
    if os.path.abspath(root) == os.path.abspath(to_root) and corpus == to_corpus:
        raise _MoveGateError(
            "CORPUS_MISMATCH",
            f"Source and destination are the same root '{root}' with the same "
            f"corpus label '{corpus}'; a move crosses TWO distinct corpora",
        )

    # Escaping --to-path resolves before anything reads or writes (gate 6;
    # placed early so the refusal never depends on disk state).
    dest_rel = to_path if to_path is not None else None

    # Scans + existence (both roots must exist; integrity runs over BOTH).
    scan_src = scan_corpus(root, corpus)
    if scan_src.out_of_corpus_error is not None:
        raise _MoveGateError("OUT_OF_CORPUS", scan_src.out_of_corpus_error)
    scan_dst = scan_corpus(to_root, to_corpus)
    if scan_dst.out_of_corpus_error is not None:
        raise _MoveGateError("OUT_OF_CORPUS", scan_dst.out_of_corpus_error)

    cl_src = changelog if changelog is not None \
        else _default_changelog_path(root, corpus)
    cl_dst = to_changelog if to_changelog is not None \
        else _default_changelog_path(to_root, to_corpus)

    integrity_src = _check_integrity(root, corpus, scan_src, changelog=cl_src)
    if integrity_src is not None:
        raise _MoveGateError(integrity_src["error"]["code"],
                             integrity_src["error"]["message"])
    integrity_dst = _check_integrity(to_root, to_corpus, scan_dst,
                                     changelog=cl_dst)
    if integrity_dst is not None:
        raise _MoveGateError(integrity_dst["error"]["code"],
                             integrity_dst["error"]["message"])

    # Resolve the doc id in the SOURCE scan: exactly one DOCUMENT element.
    docs = [(rel, result.document) for rel, result in scan_src.documents
            if result.document is not None and result.document.id == doc_id]
    if not docs:
        elements_hit = scan_src.by_id.get(doc_id)
        if elements_hit:
            el, el_rel = elements_hit[0]
            raise _MoveGateError(
                "ID_UNRESOLVED",
                f"Identifier '{doc_id}' exists under root '{root}' as an "
                f"{el.kind.upper()} section element ('{el.label}', in "
                f"'{el_rel}') but a move relocates DOCUMENTS only; non-"
                "document element ids cannot be moved",
            )
        raise _MoveGateError(
            "ID_UNRESOLVED",
            f"No document with identifier '{doc_id}' found under root "
            f"'{root}' (exact-id resolution only; never a best-match)",
        )
    if len(docs) > 1:
        raise _MoveGateError(
            "AMBIGUOUS",
            f"Identifier '{doc_id}' resolves to more than one document under "
            f"root '{root}'; pick one candidate explicitly",
            candidates=[rel for rel, _ in sorted(docs)],
        )
    src_rel, doc = docs[0]

    # Destination path resolution (default: the same relative path).
    if dest_rel is None:
        dest_rel = src_rel.replace(os.sep, "/")
    dest_abs = _resolve_rel(to_root, dest_rel)
    if dest_abs is None:
        raise _MoveGateError(
            "OUT_OF_CORPUS",
            f"The destination path '{dest_rel}' escapes the destination root "
            f"'{to_root}'; a move stays INSIDE the target corpus",
        )
    dest_rel = os.path.relpath(dest_abs, to_root).replace(os.sep, "/")

    # Source bytes read ONCE here; every later use reuses them.
    src_doc_abs = os.path.join(root, *src_rel.split("/"))
    try:
        with open(src_doc_abs, "rb") as fh:
            src_bytes = fh.read()
    except OSError:
        raise _MoveGateError(
            "ID_UNRESOLVED",
            f"The document file for identifier '{doc_id}' "
            f"('{src_rel}') could not be read under root '{root}'",
        )

    # Gate 5a: live same doc id in the TARGET corpus as a DIFFERENT document.
    holders = [(rel, result) for rel, result in scan_dst.documents
               if result.document is not None
               and result.document.id == doc_id and rel != dest_rel]
    for rel, result in holders:
        full = os.path.join(to_root, *rel.split("/"))
        try:
            with open(full, "rb") as fh:
                other_bytes = fh.read()
        except OSError:
            other_bytes = None
        if other_bytes == src_bytes:
            continue  # crash-recovery twin at a foreign path: converge below
        raise _MoveGateError(
            "MOVE_COLLISION",
            f"A different document with identifier '{doc_id}' already lives at "
            f"'{rel}' under the destination root '{to_root}'; resolve the "
            "collision before moving",
        )

    # Gate 5b: destination path occupied by a NON-IDENTICAL file. A
    # byte-identical occupant is the W1-crash twin — crash recovery, NOT a
    # collision (converge rule, target-task §Idempotent crash recovery).
    if os.path.isfile(dest_abs):
        try:
            with open(dest_abs, "rb") as fh:
                occupant = fh.read()
        except OSError:
            occupant = None
        if occupant != src_bytes:
            raise _MoveGateError(
                "MOVE_COLLISION",
                f"The destination path '{dest_rel}' under root '{to_root}' is "
                "already occupied by a DIFFERENT file; move refuses to "
                "overwrite unrelated content",
            )

    # Records: one grammar line per side, same digest marker on both.
    digest = _move_digest(doc_id, corpus, to_corpus, dest_rel)
    l1_ids = [el.id for el in _iter_elements(doc)
              if el.kind == "L1" and el.id is not None]
    ids_field = ",".join([doc_id] + l1_ids)
    record = (f"- move {doc_id} digest {digest} doc {doc_id} "
              f"{corpus}->{to_corpus} elements {ids_field}: "
              f"moved {corpus}->{to_corpus} via docassist move")

    # Cache existence decided BEFORE any write (D-S3-7 refresh-only-if-exists).
    src_cache_existed = os.path.isfile(cache_path(root))
    dst_cache_existed = os.path.isfile(cache_path(to_root))

    # W1: destination document, byte-identical payload, atomically.
    os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
    _atomic_write_bytes(dest_abs, src_bytes)

    # W1.5 (D-S4-5/A): port this document's changelog HISTORY to the target
    # changelog BEFORE the move-in record. A document whose metadata carries
    # '@changelog: applied <intent>' keeps its applied record (and every
    # earlier record naming the doc) in the SOURCE changelog; a plain file
    # move would strand them there and the destination's S3c integrity gate
    # would refuse every read with INCONSISTENT. Every line naming this doc
    # (intent records and earlier move records) is copied over, preserving
    # chronology; lines already present at the target are never duplicated.
    _port_doc_history(cl_src, cl_dst, doc_id, to_corpus)

    # W2: move-in record to the TARGET changelog (skip-when-recorded).
    if not _changelog_has_move_record(cl_dst, doc_id, digest):
        _append_changelog(cl_dst, to_corpus, record)

    # W3: remove the source file (no-op when already absent — the dual-tree
    # crash state converges through this step alone).
    if os.path.isfile(src_doc_abs):
        os.remove(src_doc_abs)

    # W4: move-out record to the SOURCE changelog (skip-when-recorded).
    if not _changelog_has_move_record(cl_src, doc_id, digest):
        _append_changelog(cl_src, corpus, record)

    # Caches: refreshed ONLY where they existed pre-move; never created.
    src_cache_status = "absent"
    if src_cache_existed:
        _refresh_existing_cache(root, corpus)
        src_cache_status = "refreshed"
    dst_cache_status = "absent"
    if dst_cache_existed:
        _refresh_existing_cache(to_root, to_corpus)
        dst_cache_status = "refreshed"

    src_changed = [src_rel, os.path.relpath(cl_src, root).replace(os.sep, "/")]
    if src_cache_status == "refreshed":
        src_changed.append(".docassist/index.json")
    dst_changed = [dest_rel, os.path.relpath(cl_dst, to_root).replace(os.sep, "/")]
    if dst_cache_status == "refreshed":
        dst_changed.append(".docassist/index.json")

    return {
        "ok": True,
        "corpora": {
            "src": {"label": corpus, "root": root},
            "dst": {"label": to_corpus, "root": to_root},
        },
        "index": {
            "src": {"status": src_cache_status},
            "dst": {"status": dst_cache_status},
        },
        "report": {
            "status": "moved",
            "doc": {
                "id": doc_id,
                "version": doc.version,
                "path": dest_rel,
                "old_path": src_rel,
            },
            "src_corpus": corpus,
            "dst_corpus": to_corpus,
            "move_digest": digest,
        },
        "audit": [],
        "changed_paths": {corpus: src_changed, to_corpus: dst_changed},
        "applied": {},
    }


__all__ = ["move_document"]
