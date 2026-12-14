"""Pure transitive alias walking — the :func:`walk_alias` seam (slice S2).

``resolve`` in :mod:`docassist.read` replaces its former one-hop rule with a
transitive walk through this module. The seam exists because cycles are
STRUCTURALLY unreachable through the public API (a live identifier always
terminates a step, so ``@replaces`` chains of real documents can never loop);
the cycle kind is therefore tested directly on synthetic graphs here.

Walk semantics (target-task.md §3):

- *identifier* is live in ``by_id`` -> kind ``"current"``, chain ``[id]``,
  final is its single ``(element, rel)`` entry (a caller may further report
  duplicates among them as AMBIGUOUS; multiple by_id entries for a LIVE id
  keep the legacy resolve behaviour, where step 0 short-circuits before any
  alias lookup);
- not live -> take the claimant list of ``alias_map[id]``: empty or absent ->
  ``"unresolved"``; more than one -> ``"ambiguous"``; exactly one -> append
  the claimant's own live ID to the chain and repeat: if that ID was already
  visited -> ``"cycle"``; if it is live -> ``"alias"`` (the walk stops at the
  first live successor — it never walks PAST a live element); otherwise the
  repetition continues under the same guards (a claimant without a valid ID
  is not a valid continuation, guarded against below).

``alias_map``/``by_id`` values mirror what :class:`docassist.read.CorpusScan`
builds: lists of ``(element, rel)`` tuples over real
:class:`~docassist.tree.Element` objects. The function is pure — no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .metadata import is_valid_id


@dataclass
class AliasWalk:
    """Outcome of :func:`walk_alias`.

    - ``kind``: ``"current" | "alias" | "ambiguous" | "cycle" | "unresolved"``;
    - ``chain``: identifier -> … -> terminal (single entry when ``current``);
    - ``final``: the terminal ``(element, rel)`` pair — only set for
      ``current``/``alias``, None for ambiguous/cycle/unresolved;
    - ``claimants``: the claimant list of the LAST alias step (populated for
      ``ambiguous`` and useful for callers reporting split candidates).
    """

    kind: str
    chain: list[str] = field(default_factory=list)
    final: Optional[tuple[Any, str]] = None
    claimants: list[tuple[Any, str]] = field(default_factory=list)


def walk_alias(
    alias_map: dict[str, list],
    by_id: dict[str, list],
    identifier: str,
) -> AliasWalk:
    """Transitively follow retired identifiers until a live terminal.

    See the module docstring for the full semantics. Never raises on
    malformed graph input; degenerate claims resolve to ``unresolved`` or
    ``cycle`` instead.
    """
    # Step 0: a live identifier wins unconditionally (self-claims included).
    if identifier in by_id:
        entries = by_id[identifier]
        return AliasWalk(
            kind="current", chain=[identifier], final=entries[0], claimants=[]
        )

    chain: list[str] = [identifier]
    visited: set[str] = {identifier}
    current = identifier

    while True:
        claimants = alias_map.get(current)
        if not claimants:
            return AliasWalk(kind="unresolved", chain=chain, final=None, claimants=[])
        if len(claimants) > 1:
            return AliasWalk(
                kind="ambiguous", chain=chain, final=None, claimants=list(claimants)
            )

        element, _rel = claimants[0]
        next_id = getattr(element, "id", None)
        if not isinstance(next_id, str) or not is_valid_id(next_id):
            # A sole claimant without a valid ID cannot continue the chain.
            return AliasWalk(kind="unresolved", chain=chain, final=None,
                             claimants=list(claimants))

        if next_id in visited:
            # Loop closure made visible: the repeated ID joins the chain, so a
            # two-node graph yields at least three entries starting at input.
            chain.append(next_id)
            return AliasWalk(kind="cycle", chain=chain, final=None,
                             claimants=list(claimants))

        chain.append(next_id)
        visited.add(next_id)
        current = next_id

        if current in by_id:
            entries = by_id[current]
            return AliasWalk(
                kind="alias", chain=chain, final=entries[0],
                claimants=list(claimants),
            )


__all__ = ["AliasWalk", "walk_alias"]
