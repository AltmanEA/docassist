"""Profile-file loader, validation and discovery (slice S2).

A profile is a JSON object file supplying default ``--root``, ``--corpus`` and
``class_map`` values so routine CLI calls omit them. Discovery: an explicit
``--profile PATH`` wins; otherwise the first ``.docassist/profile.json`` found
while walking up from the current working directory to the filesystem root is
used. POSIX only.

Validation fails closed: malformed JSON, a non-object top level, any unknown
key or a wrong value type makes the whole profile invalid — the caller turns
that into a ``PROFILE_INVALID`` envelope (exit 1), never a usage error (the
profile is data, not usage). Class-map entries are NOT validated here: they
ride downstream into the shared parser untouched, yielding the existing
``CLASS_MAP_INVALID`` envelope when malformed (same rule as explicit flags).

No profile file present anywhere is a legal state (no error): callers fall
back to the pure flag behavior.
"""

from __future__ import annotations

import json
import os

#: File name discovered by the upward search, relative to each walked directory.
DISCOVERY_NAME = os.path.join(".docassist", "profile.json")

#: Only these keys may appear in a profile; anything else fails closed.
_PROFILE_KEYS = ("root", "corpus", "class_map")


def discover_profile_path(start_dir: str | None = None) -> str | None:
    """First ``.docassist/profile.json`` at or above *start_dir*, or None.

    Walks parent directories up to the filesystem root; the FIRST hit wins (a
    deeper profile beats a shallower one). A path that exists but is not a
    regular file is not treated as a hit and the walk continues.
    """
    cur = os.path.abspath(start_dir if start_dir is not None else os.getcwd())
    while True:
        candidate = os.path.join(cur, DISCOVERY_NAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def load_profile(path: str):
    """Load and validate the profile file at *path*.

    Returns ``(profile, None)`` on success — *profile* a dict with AT MOST the
    known optional keys ``root`` (str), ``corpus`` (str) and ``class_map``
    (list of str), missing keys simply absent — or ``(None, reason)`` where
    *reason* names the defect for the PROFILE_INVALID message. An unreadable,
    missing or invalid file yields ``(None, reason)``; only "no profile was
    requested/discovered" stays outside this function's contract.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError:
        return None, f"the profile file '{path}' could not be read"
    except ValueError:
        return None, (
            f"the profile file '{path}' is not valid JSON"
        )
    if not isinstance(payload, dict):
        return None, (
            f"the profile file '{path}' must contain a JSON object, got "
            f"{type(payload).__name__}"
        )
    unknown = sorted(k for k in payload if k not in _PROFILE_KEYS)
    if unknown:
        return None, (
            f"the profile file '{path}' has unknown key(s): {', '.join(unknown)}; "
            f"allowed keys are {', '.join(_PROFILE_KEYS)}"
        )
    for key in ("root", "corpus"):
        value = payload.get(key)
        if key in payload and not isinstance(value, str):
            return None, (
                f"the profile key '{key}' in '{path}' must be a string, got "
                f"{type(value).__name__}"
            )
    class_map = payload.get("class_map")
    if "class_map" in payload and (
        not isinstance(class_map, list)
        or not all(isinstance(e, str) for e in class_map)
    ):
        return None, (
            f"the profile key 'class_map' in '{path}' must be a list of "
            "'PREFIX=CLASS' strings"
        )
    return payload, None