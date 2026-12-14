"""D1-A identifier minter (slice S2, decision D-S2-1 = A).

:meth:`mint_id` issues one opaque ``D-``/``E-`` token per call: the prefix is
derived from *kind*, the suffix is exactly 10 characters of Crockford Base32
(``0123456789ABCDEFGHJKMNPQRSTVWXYZ`` — uppercase only, ``I``/``L``/``O``/``U``
excluded) drawn from :mod:`secrets`. Anti-collision re-mints whenever the
candidate intersects *taken*; uniqueness is therefore guaranteed only within
one scan (global collisions are the accepted D1-A risk). Minting never writes
anything anywhere — persistence is a later slice (decision D-S2-3/A).
"""

from __future__ import annotations

import secrets

# Uppercase Crockford Base32 alphabet: digits plus letters without I/L/O/U.
CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_SUFFIX_LENGTH = 10

_PREFIXES = {"doc": "D-", "element": "E-"}


def mint_id(kind: str, taken) -> str:
    """Return one fresh D1-A identifier of *kind* outside *taken*.

    *kind* must be ``"doc"`` or ``"element"`` (anything else raises
    :class:`ValueError`). The result is ``prefix + 10`` cryptographically
    random Crockford Base32 characters; on collision with *taken* it is
    re-minted until disjoint. *taken* may be any iterable of strings (it is
    materialised once into a set).
    """
    try:
        prefix = _PREFIXES[kind]
    except (KeyError, TypeError):
        raise ValueError(
            f"Invalid kind {kind!r}: expected 'doc' or 'element'"
        ) from None

    taken_set = set(taken)
    while True:
        token = prefix + "".join(
            secrets.choice(CROCKFORD_ALPHABET) for _ in range(_SUFFIX_LENGTH)
        )
        if token not in taken_set:
            return token


__all__ = ["CROCKFORD_ALPHABET", "mint_id"]
