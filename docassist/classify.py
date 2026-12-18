"""Scope-class map parsing, validation and matching (slice S1c).

A scope class is the derived audit-scope label of one governed document. The
map is an iterable of ``"PREFIX=CLASS"`` strings (CLI flag ``--class-map``,
repeated): *PREFIX* is a relative posix path prefix without leading or
trailing ``/``; each entry splits on the FIRST ``=`` only; matching is
longest-prefix-wins over the document's relative posix path — a prefix
matches when it names the document itself (file-level entry) or one of its
ancestor directories, always segment-aligned; no match yields ``governed``.

Validation is strict: any malformed entry, empty prefix/class, or class outside
the allowed set raises :class:`ClassMapError`, surfaced by the read operations
as a ``CLASS_MAP_INVALID`` envelope error.
"""

from __future__ import annotations

VALID_CLASSES = ("governed", "glossary", "decision-record", "exempt", "free-form")

DEFAULT_CLASS = "governed"


class ClassMapError(ValueError):
    """Raised for a malformed class-map entry; message names the bad entry."""


def parse_class_map(entries) -> dict[str, str]:
    """Validate *entries* and return their ``(prefix -> class)`` mapping.

    Raises :class:`ClassMapError` naming the offending entry verbatim. Entries
    split on the first ``=`` only, so a second ``=`` ends up in the CLASS part
    and fails class validation there.
    """
    mapping: dict[str, str] = {}
    for entry in entries:
        prefix, sep, cls = str(entry).partition("=")
        if not sep:
            raise ClassMapError(
                f"Invalid --class-map entry '{entry}': expected 'PREFIX=CLASS'"
            )
        if not prefix:
            raise ClassMapError(f"Invalid --class-map entry '{entry}': empty prefix")
        if cls not in VALID_CLASSES:
            raise ClassMapError(
                f"Invalid --class-map entry '{entry}': class must be one of "
                f"{', '.join(VALID_CLASSES)}"
            )
        mapping[prefix] = cls
    return mapping


def classify_path(rel_path: str, mapping: dict[str, str]) -> str:
    """Longest-prefix-wins class of the relative posix path *rel_path*.

    A *prefix* matches when it equals the document path (file-level entry) or
    names one of its ancestor directories; matching is segment-aligned, so a
    raw string prefix that cuts a path segment (``docs/spe`` vs
    ``docs/spec/index.md``) never matches.
    """
    best_prefix = ""
    best_class = DEFAULT_CLASS
    for prefix, cls in sorted(mapping.items()):
        if rel_path == prefix or rel_path.startswith(prefix + "/"):
            if len(prefix) > len(best_prefix):
                best_prefix = prefix
                best_class = cls
    return best_class