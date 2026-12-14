"""Index cache of one corpus root (slice S2, decisions D-S2-2/A + D-S2-5/A).

The cache is a single JSON file ``<root>/.docassist/index.json`` with the
stable format::

    {"format": 1, "corpus": "<label>",
     "files": [{"path": rel_posix, "content_hash": sha256_hex,
                "doc_id": str|null, "ids": [...], "replaces": [...]}, ...]}

*files* is sorted by relative posix path ascending; every readable ``*.md``
file under the root appears (deterministically), so an unreadable/unparseable
tree cannot masquerade as a fresh cache. The snapshot never contains timestamps
or anything else non-deterministic: reindex → delete → reindex yields a
byte-identical file (rebuild-from-source acceptance criterion).

Freshness model (:class:`CacheCheck`): no cache on disk -> ``matches`` is True
and ``present`` False — reads stay fresh FROM FILES and the cache is NEVER
created by a read operation. A cache that exists is compared against a full
re-hash of the tree (mtime is not truth): missing/corrupted/non-object JSON,
``format != 1``, foreign ``corpus`` label, or any difference in the set of
file paths or their content hashes marks the cache diverged. Only
:func:`write_index` writes anything (temp file in ``<root>/.docassist/`` plus
:meth:`os.replace`, atomic); :func:`check_cache` is strictly read-only.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass

CACHE_FORMAT = 1
CACHE_DIR_NAME = ".docassist"
CACHE_FILE_NAME = "index.json"


@dataclass(frozen=True)
class CacheCheck:
    """Result of comparing the on-disk cache against the current tree.

    - ``present``: a cache file exists under ``<root>/.docassist/``;
    - ``matches``: usable for freshness decisions (True when absent — stale
      policy: no cache means reads from files, never a failure).
    """

    present: bool
    matches: bool


def cache_path(root: str) -> str:
    """Canonical location of the index cache of *root*."""
    return os.path.join(root, CACHE_DIR_NAME, CACHE_FILE_NAME)


def _sha256_of(path: str) -> str | None:
    """sha256 hex digest of the file bytes at *path*, None when unreadable."""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def collect_files(root: str) -> dict[str, str] | None:
    """Deterministic ``{rel_posix: sha256_hex}`` map of every ``*.md`` file.

    Returns None when *root* is not an existing directory (OUT_OF_CORPUS
    priority is then decided by the caller). Directories and filenames are
    sorted during the walk; the returned mapping is sorted by path ascending.
    """
    if not os.path.isdir(root):
        return None
    collected: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if not name.endswith(".md"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            digest = _sha256_of(full)
            if digest is not None:
                collected[rel] = digest
    return {rel: collected[rel] for rel in sorted(collected)}


def check_cache(root: str, corpus: str) -> CacheCheck:
    """Read-only freshness comparison of the cache against the live tree.

    Never writes anything. Absent cache -> ``(present=False, matches=True)``.
    Everything unusable (unreadable/corrupt/non-object JSON, wrong format,
    foreign corpus, differing path set or hashes) -> ``(True, False)``.
    """
    path = cache_path(root)
    if not os.path.isfile(path):
        return CacheCheck(present=False, matches=True)

    live = collect_files(root)
    if live is None:
        # Root vanished since the scan started: nothing fresh can be said,
        # but callers treat OUT_OF_CORPUS first anyway.
        return CacheCheck(present=True, matches=False)

    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return CacheCheck(present=True, matches=False)

    if not isinstance(data, dict):
        return CacheCheck(present=True, matches=False)
    if data.get("format") != CACHE_FORMAT or data.get("corpus") != corpus:
        return CacheCheck(present=True, matches=False)

    cached: dict[str, str] = {}
    files = data.get("files")
    if not isinstance(files, list):
        return CacheCheck(present=True, matches=False)
    for entry in files:
        if not isinstance(entry, dict):
            return CacheCheck(present=True, matches=False)
        p = entry.get("path")
        h = entry.get("content_hash")
        if not isinstance(p, str) or not isinstance(h, str):
            return CacheCheck(present=True, matches=False)
        cached[p] = h

    if cached != live:
        return CacheCheck(present=True, matches=False)
    return CacheCheck(present=True, matches=True)


def build_index_data(root: str, corpus: str, scan_entries: list[tuple[str, dict]]) -> dict:
    """Assemble the deterministic cache document for *root*.

    *scan_entries* is the sequence ``(rel_path, file_entry)`` covering EVERY
    readable ``*.md`` under the root exactly once (files without an H1 carry
    null ``doc_id`` and empty ``ids``/``replaces`` so that the path-set
    comparison of :func:`check_cache` stays symmetric with
    :func:`collect_files`). Each *file_entry* carries ``content_hash``,
    ``doc_id``, ``ids`` and ``replaces``. The output is sorted by relative
    posix path ascending and holds no timestamps: same tree input -> byte-
    identical JSON serialisation (rebuild-from-source acceptance criterion).
    """
    files: list[dict] = []
    for rel, entry in sorted(scan_entries, key=lambda pair: pair[0]):
        files.append(
            {
                "path": rel,
                "content_hash": entry["content_hash"],
                "doc_id": entry.get("doc_id"),
                "ids": list(entry.get("ids") or []),
                "replaces": list(entry.get("replaces") or []),
            }
        )
    return {"format": CACHE_FORMAT, "corpus": corpus, "files": files}


def write_index(root: str, data: dict) -> None:
    """Atomically persist *data* as ``<root>/.docassist/index.json``.

    Writes a uniquely named temp file inside the cache directory and commits
    it with :func:`os.replace`; readers never observe a half-written cache.
    """
    directory = os.path.join(root, CACHE_DIR_NAME)
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix="index.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, cache_path(root))
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


__all__ = [
    "CACHE_FORMAT",
    "CacheCheck",
    "build_index_data",
    "cache_path",
    "check_cache",
    "collect_files",
    "write_index",
]
