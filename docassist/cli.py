"""Thin CLI for the docassist read operations (slice S1/S1b/S1c/S2/S3) plus the
read-only ``prepare`` of slice S3a.

Usage:

    python3 -m docassist outline  --root DIR --corpus LABEL --doc ID  [flags]
    python3 -m docassist list     --root DIR --corpus LABEL           [flags]
    python3 -m docassist terms    --root DIR --corpus LABEL           [flags]
    python3 -m docassist open     --root DIR --corpus LABEL (--id ID | --path REL) [flags]
    python3 -m docassist resolve  --root DIR --corpus LABEL --id ID   [flags]
    python3 -m docassist search   "PHRASE"  --root DIR --corpus LABEL [--match SCOPE]
    python3 -m docassist reindex  --root DIR --corpus LABEL
    python3 -m docassist mint     --root DIR --corpus LABEL --kind doc|element [--count N]
    python3 -m docassist prepare  --root DIR --corpus LABEL --intent FILE [flags]
    python3 -m docassist intent-template --op KIND --target ID
                                 --root DIR --corpus LABEL        [flags]
    python3 -m docassist move     --root SRC --corpus L1 --doc ID --to-root DST
                                 --to-corpus L2 [--to-path REL] [--changelog P]
                                 [--to-changelog P]
    python3 -m docassist split    --root DIR --corpus LABEL --doc D-...
                                 --plan FILE [--changelog P]
    python3 -m docassist merge    --root DIR --corpus LABEL --into D-...
                                 --from D-... (repeatable) [--changelog P]

where ``[flags]`` are the repeated slice-S1c options ``--class-map
PREFIX=CLASS`` and ``--corpus-root LABEL=PATH`` on every subcommand. Explicit
``--class-map`` entries are MERGED with the repository defaults
``CHANGELOGS=exempt`` and ``sessions=decision-record``; an explicit entry wins
over a default sharing its prefix, zero flags behave exactly as the bare
defaults. A malformed map entry is an envelope error (``CLASS_MAP_INVALID``,
exit 1), never a usage error.

Slice S2 adds the machine-readable **profile file** (slice S2 §2.4 p.2): a
JSON object supplying default ``root``, ``corpus`` and ``class_map`` values so
routine calls omit the flags. Discovery: an explicit ``--profile PATH`` (accepted
BEFORE and AFTER the subcommand) names that file with no search; otherwise the
first ``.docassist/profile.json`` found while walking up from the cwd to the
filesystem root wins (no hit -> pure flag behavior). Merge precedence per field:
an explicit flag REPLACES the profile value; when neither supplies a value the
missing flag is re-emitted as a usage error (exit 2 preserved). The class map is
three layers — repository defaults < profile ``class_map`` < explicit
``--class-map`` flags — higher layer winning a shared prefix; a malformed entry
from ANY layer rides downstream into the ``CLASS_MAP_INVALID`` envelope (exit 1).
A malformed profile itself (bad JSON, non-object top level, unknown key, wrong
value type, missing/unreadable ``--profile`` file) is data, not usage: the
``PROFILE_INVALID`` envelope (exit 1), never argparse exit 2. Profile checks run
BEFORE the merged-flag check. ``corpus_root``/``--to-root``/``--to-corpus`` are
NOT covered by profiles. Library API unchanged — everything here is CLI-layer.

A global ``--pretty`` flag (accepted by every subcommand, like ``--version``)
switches stdout to pretty serialization; see the delivery contract below.

Slice S2 subcommands (no class-map/corpus-root flags — neither depends on
classes): ``reindex`` rebuilds the index cache under ``<root>/.docassist/``
(the only file write); ``mint`` issues fresh Crockford Base32 identifiers
taken against the current scan (live + alias ids) WITHOUT writing ANY corpus
file. A diverged index cache answers ``INDEX_STALE`` (exit 1) everywhere,
including ``mint``; ``reindex`` itself heals it. Usage violations (missing or
bogus ``--kind`` via argparse choices, ``--count`` below 1) exit 2.

Slice S3a subcommand: ``prepare`` loads the element-intent JSON from
``--intent PATH`` and returns the read-only change report (see
:func:`docassist.write.prepare`). An intent file that is missing, not valid
JSON or not a JSON object yields the ``MALFORMED_INTENT`` envelope with exit
1; missing/bogus required flags stay argparse usage errors (exit 2). The
optional ``--changelog PATH`` names the exempt per-corpus document of
D-S3-1/A (default ``<root>/CHANGELOGS/<corpus>.md``); S3a accepts it without
acting on it. Absence also matters on an integrity-broken tree: over a crash
state interrupted mid-apply, default prepare (no flag) of the very stamped
intent returns the healed ok=true report — the recovery line "re-apply the
same intent" works end-to-end via the CLI — while an explicit
``--changelog PATH`` keeps the plain ``INCONSISTENT`` refusal. ``prepare``
writes NOTHING anywhere.

Slice S5 subcommand: ``intent-template`` emits the ready element-intent
skeleton for ONE op (writer-axis W1): ``--op`` rides argparse choices over
:data:`docassist.intent.OP_KINDS` and ``--target`` is a D-/E- identifier —
missing/bogus values of either stay usage errors (exit 2), while id
malformedness is data refused in the library (ID_UNRESOLVED, exit 1, twin
``resolve``). See :func:`docassist.read.intent_template`; nothing is written.

Slice S6 addition to that subcommand (writer-axis W2): with
``--op create_document`` the skeleton describes ONE brand-new governed
markdown document instead of an existing element — ``--target`` then names
the RELATIVE ``.md`` path of the new file under root (validated like the
prepare PATH gates; refusals are data envelopes, never exit 2) and
``doc_id`` is MINTED fresh per invocation by the template itself (no
``--target`` identifier resolution happens on this branch). Every other op
kind keeps the element ``--target`` semantics unchanged.

Slice S4b subcommand: ``move`` relocates ONE document between two corpora —
explicit operator operation (D-S4-1/A), no digest flow (peer of ``reindex``/
``mint``). Source and destination roots must differ with distinct labels
(``CORPUS_MISMATCH`` otherwise); refusals write nothing anywhere; re-running
the identical move after a crash converges to exactly one record per
changelog (see :mod:`docassist.move`). ``changed_paths`` in its envelope is
an OBJECT keyed by corpus label with rel paths relative to their own roots —
the caller's commit manifest (D-S4-3/A); docassist itself never commits.

Slice S3 adds the delivery flags (C5/C7, CLI layer only — the library keeps
raw semantics): bare ``list`` OMITS the ``audit`` key entirely; ``--quiet`` is
the explicit form of that default (pure no-op); ``--audit`` restores the full
library ``audit[]`` (today's S2 default byte-for-byte); ``--codes CODE,...``
(repeatable, comma lists union) filters the audit array to entries whose code
is in the union — filtered wins over ``--audit``, unknown codes are legal
(empty audit); ``--audit-summary`` adds the mechanically counted
code→count dict of the FULL audit (never of the ``--codes`` filter),
first-occurrence key order; ``--fields F,...`` (repeatable, union) projects
every ``documents[]`` entry onto at most five distinct keys of
``id,label,path,version,status,annotation,class`` in canonical order.
Misused ``--codes``/``--fields`` values are data misuse: the
``LIST_FLAGS_INVALID`` envelope (exit 1), never argparse exit 2. Ok-envelope
key order keeps the audit family last (after ``index``); refusals are never
transformed. ``terms --summary-only`` drops the ``terms`` array only —
``summary``, the ``audit`` echo and every refusal stay untouched.

Slice S4 adds the new read-axis surface (library side in :mod:`docassist.read`:
:func:`~docassist.read.search_corpus`, :func:`~docassist.read.open_path`):
``search PHRASE [--match body|label|all]`` returns mechanical phrase hits
(``exact_hits`` case-sensitive, ``suggestive`` case-only; entries carry only
``doc_id, element_id, path, line``; empty/whitespace-only phrases are the
``SEARCH_PHRASE_INVALID`` envelope with the REAL corpus echo, checked BEFORE
any library call; missing phrase and bogus ``--match`` stay usage errors);
``open`` accepts the selector family ``--id`` alone | ``--path REL`` |
``--path + --id`` | ``--path + --section LABEL`` — any other combination
(including bare open) is the ``OPEN_SELECTORS_INVALID`` envelope (exit 1, null
corpus echo), never argparse exit 2; ``resolve --with-body`` appends the
terminal element's body string as the LAST key of an ok envelope's ``element``
object (default output stays byte-identical; refusals are never transformed).

Prints the response envelope to stdout as COMPACT JSON (slice S1 §2.4 AC1:
``separators=(",", ":")``, ``ensure_ascii=False``, exactly one trailing
newline); the global ``--pretty`` flag switches to ``indent=2`` with
``ensure_ascii=False``. Exit codes: 0 when the envelope ok is true, 1 when it
is false, 2 on argparse usage errors. Stderr stays empty on success. Read-only
apart from the explicit ``reindex`` write.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .index import check_cache
from .intent import OP_KINDS
from .mint import mint_id
from .read import (intent_template, list_documents, open_element, open_path,
                   outline, reindex, resolve, scan_corpus, search_corpus,
                   terms_report)

# Repository defaults applied only when zero --class-map flags are given.
DEFAULT_CLASS_MAP = ("CHANGELOGS=exempt", "sessions=decision-record")

# Slice S3 (C5): canonical seven document keys — also the projection order of
# ``--fields`` regardless of the request order inside each comma list.
CANON_DOC_KEYS = ("id", "label", "path", "version", "status", "annotation", "class")

#: Distinct-field cap for one ``--fields`` projection (target-task §C5).
MAX_LIST_FIELDS = 5


def _split_flag_list(values) -> tuple[str, ...]:
    """Split repeated comma-separated flag *values* into stripped tokens.

    Repeated flags union in first-appearance order; empty segments drop out so
    ``"a,,b"`` and a bare ``""`` behave the same way — an all-empty input is
    what tells the caller the list itself was empty.
    """
    items: list[str] = []
    seen: set[str] = set()
    for value in values or ():
        for token in str(value).split(","):
            token = token.strip()
            if token and token not in seen:
                seen.add(token)
                items.append(token)
    return tuple(items)


def _list_flags_error(corpus: str, message: str) -> dict:
    """LIST_FLAGS_INVALID refusal envelope (slice S3 C5): data misuse, exit 1.

    The corpus echo is NULL — the defect lives in the flags themselves, not
    in any corpus; ``index.fresh`` and ``audit: []`` come from the shared
    :func:`docassist.read._error_envelope`, the recovery rides its single
    ``next`` entry for this code.
    """
    from .read import _error_envelope

    return _error_envelope(None, None, "LIST_FLAGS_INVALID", message)


def _search_phrase_invalid(root, corpus: str, phrase: str) -> dict:
    """SEARCH_PHRASE_INVALID refusal envelope (slice S4/C3): data misuse, exit 1.

    The corpus echo carries the REAL resolved ``{label, root}``: the corpus
    arguments are well-formed here — only the search phrase is bad data
    (empty or whitespace-only). The check fails fast in the CLI layer BEFORE
    any library call, so it outranks even the OUT_OF_CORPUS gate.
    """
    from .read import _error_envelope

    return _error_envelope(
        root, corpus, "SEARCH_PHRASE_INVALID",
        f"The search phrase {phrase!r} carries no content; pass a phrase with "
        "at least one non-whitespace character",
    )


def _open_selectors_invalid(args: argparse.Namespace) -> dict | None:
    """OPEN_SELECTORS_INVALID refusal for every selector-misuse form (C2), else None.

    Valid forms: ``--id`` alone (today's behavior), ``--path`` alone,
    ``--path + --id``, ``--path + --section``. Everything else — ``--section``
    without ``--path``, ``--id`` together with ``--section``, and bare open —
    is data misuse checked fail-fast BEFORE any library call: exit-1 envelope
    with a NULL corpus echo (the defect lives in the flags, not in any corpus);
    never an argparse usage error. (Declared deviation: bare open previously
    hit argparse ``required=True`` exit 2; slice S4 pins it to this envelope.)
    """
    from .read import _error_envelope

    has_id = getattr(args, "id", None) is not None
    has_path = getattr(args, "path", None) is not None
    has_section = getattr(args, "section", None) is not None

    violation: str | None = None
    if has_section and not has_path:
        violation = ("'--section' is a document-local selector and requires "
                     "'--path'; it cannot stand alone")
    elif has_id and has_section:
        violation = ("'--id' and '--section' are alternative element selectors "
                     "and cannot combine ('--section' additionally requires "
                     "'--path')")
    elif not has_id and not has_path:
        violation = ("open needs exactly one selector: an element id "
                     "('--id'), a relative document path ('--path', optionally "
                     "with '--id' or '--section'), but none was given")

    if violation is None:
        return None
    return _error_envelope(
        None, None, "OPEN_SELECTORS_INVALID",
        f"Invalid open selector combination: {violation}; valid forms are "
        "--id alone, --path alone, --path + --id and --path + --section",
    )


def _resolve_with_body_env(env: dict, args: argparse.Namespace) -> dict:
    """Inject the terminal element's body into a resolve ok-envelope (C4).

    ``resolve --with-body`` on an OK envelope appends the key ``body`` LAST to
    the ``element`` object (value: the terminal element's joined blocks — the
    same string ``open`` would report for it). Without the flag, or on ANY
    refusal, the envelope passes through byte-identical: refusals never gain
    keys, and the default output keeps its exact shape.
    """
    if not env.get("ok"):
        return env
    from .read import element_body

    body = element_body(args.root, args.corpus, args.id)
    if body is None:
        return env
    element = dict(env["element"])
    element["body"] = body
    transformed = dict(env)
    transformed["element"] = element
    return transformed


def _validate_list_flags(args: argparse.Namespace) -> dict | None:
    """Validate the S3 delivery flags BEFORE any library call (fail fast).

    Returns the LIST_FLAGS_INVALID envelope on misuse, else None: an empty
    ``--codes``/``--fields`` list, more than MAX_LIST_FIELDS distinct
    ``--fields`` names or an unknown field name. Unknown CODES stay legal
    (the filter simply matches nothing); every defect exits 1 with the
    refusal envelope — messages name the offending flag, never argparse
    usage exit 2.
    """
    fields_raw = getattr(args, "fields", None)
    if fields_raw is not None:
        fields = _split_flag_list(fields_raw)
        if not fields:
            return _list_flags_error(
                args.corpus,
                f"--fields carries no non-empty name; pass a comma-separated "
                f"subset of {'|'.join(CANON_DOC_KEYS)} "
                f"(at most {MAX_LIST_FIELDS} distinct)",
            )
        if len(fields) > MAX_LIST_FIELDS:
            return _list_flags_error(
                args.corpus,
                f"--fields asks for {len(fields)} distinct names, more than "
                f"the limit of {MAX_LIST_FIELDS}; valid domain: "
                f"{'|'.join(CANON_DOC_KEYS)}",
            )
        unknown = [f for f in fields if f not in CANON_DOC_KEYS]
        if unknown:
            return _list_flags_error(
                args.corpus,
                f"--fields names unknown document key(s) "
                f"{', '.join(repr(u) for u in unknown)}; valid domain: "
                f"{'|'.join(CANON_DOC_KEYS)}",
            )
    codes_raw = getattr(args, "codes", None)
    if codes_raw is not None and not _split_flag_list(codes_raw):
        return _list_flags_error(
            args.corpus,
            "--codes carries no non-empty audit code; supply at least one "
            "finding code per comma-separated segment (an unknown code is "
            "legal — it merely filters the audit to [])",
        )
    return None


def _project_documents(documents: list[dict], fields: tuple[str, ...]) -> list[dict]:
    """Project every entry onto *fields* in CANON_DOC_KEYS order (S3 C5)."""
    return [{key: doc[key] for key in CANON_DOC_KEYS if key in set(fields)}
            for doc in documents]


def _filter_audit(audit: list[dict], codes: tuple[str, ...]) -> list[dict]:
    """Keep full audit entries whose code sits in *codes*, original order."""
    allowed = set(codes)
    return [entry for entry in audit if entry["code"] in allowed]


def _count_audit_codes(audit: list[dict]) -> dict[str, int]:
    """Mechanical code→count map of the FULL audit; key order = first occurrence."""
    counts: dict[str, int] = {}
    for entry in audit:
        counts[entry["code"]] = counts.get(entry["code"], 0) + 1
    return counts


def _list_delivery_env(env: dict, args: argparse.Namespace) -> dict:
    """Transform a list ok-envelope per the S3 delivery flags (CLI layer).

    Refusals pass through untouched (never gain/lose keys); on ok envelopes
    the ``audit`` family is rebuilt AFTER the library call: default drops the
    key entirely, ``--quiet`` is the explicit default (no-op), ``--codes``
    filters (and wins over ``--audit``), ``--audit-summary`` counts the FULL
    library audit, ``--fields`` projects documents in canonical order. Final
    key order: ok, corpus, documents, index, then audit / audit_summary.
    """
    if not env.get("ok"):
        return env

    fields = _split_flag_list(getattr(args, "fields", None))
    codes = _split_flag_list(getattr(args, "codes", None))
    want_audit = bool(getattr(args, "audit", False)) or bool(codes)
    want_summary = bool(getattr(args, "audit_summary", False))

    documents = _project_documents(env["documents"], fields) if fields \
        else env["documents"]
    transformed: dict = {
        "ok": env["ok"],
        "corpus": env["corpus"],
        "documents": documents,
        "index": env["index"],
    }
    if want_audit:
        transformed["audit"] = (
            _filter_audit(env["audit"], codes) if codes else env["audit"]
        )
    if want_summary:
        # Orthogonal axes: the summary always counts the FULL library audit,
        # regardless of the --codes filter riding alongside it.
        transformed["audit_summary"] = _count_audit_codes(env["audit"])
    return transformed


def _terms_summary_only_env(env: dict) -> dict:
    """Drop the ``terms`` array from a terms ok-envelope (slice S3 C7).

    Everything else stays verbatim — ``summary``, the ``audit`` echo ``[]``
    and every refusal path keeps its exact shape; absent flag = untouched.
    """
    if not env.get("ok"):
        return env
    return {key: value for key, value in env.items() if key != "terms"}


def _merge_class_map(explicit, profile_map=()) -> tuple[str, ...]:
    """CLI-layer class-map merge (slice S1 §2.4 AC3, extended by slice S2).

    Three layers, highest priority first: explicit ``--class-map`` entries >
    profile ``class_map`` > repository defaults. Entries are de-duplicated by
    PREFIX (text before the first ``=``) with the HIGHER layer winning: a lower
    entry on a prefix already claimed above is dropped, so a valid explicit
    entry fully replaces a conflicting one. Malformed entries are never fixed
    or filtered by content here — they ride downstream into the parser and yield
    the CLASS_MAP_INVALID envelope; like their well-formed siblings they still
    claim their (malformed) prefix and suppress lower layers on it. With
    *profile_map* empty this is exactly the pure S1 behavior. Library functions
    keep raw semantics: merging happens ONLY here.
    """
    def _keep(layer: list[str], seen: set[str]) -> list[str]:
        kept = []
        for e in layer:
            prefix = str(e).partition("=")[0]
            if prefix not in seen:
                seen.add(prefix)
                kept.append(str(e))
        return kept

    merged = _keep([str(e) for e in explicit], set())
    merged += _keep([str(e) for e in profile_map], {e.partition("=")[0] for e in merged})
    merged += _keep(
        list(DEFAULT_CLASS_MAP), {e.partition("=")[0] for e in merged}
    )
    return tuple(merged)


def _add_profile_flag(parser: argparse.ArgumentParser) -> None:
    """Attach the global ``--profile PATH`` flag to one parser (main + subparser).

    Same SUPPRESS technique as :func:`_add_pretty_flag`: whichever side sees
    the flag sets ``args.profile``, so an explicit profile beats discovery
    regardless of whether it appears BEFORE or AFTER the subcommand. The path
    is data, not usage: every load/validation defect rides the PROFILE_INVALID
    envelope (exit 1), never argparse exit 2.
    """
    parser.add_argument(
        "--profile",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help=(
            "Profile JSON file supplying default --root/--corpus/class_map "
            "values (default: the first .docassist/profile.json found while "
            "walking up from the current directory)."
        ),
    )


def _add_pretty_flag(sub_parser: argparse.ArgumentParser) -> None:
    """Attach the global ``--pretty`` stdout switch to one subcommand parser.

    Also registered on the main parser; with ``default=argparse.SUPPRESS`` on
    both sides, whichever side sees the flag sets ``args.pretty`` and the other
    leaves it unset — :func:`main` falls back to False via getattr.
    """
    sub_parser.add_argument(
        "--pretty",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print the envelope as pretty JSON (indent=2) instead of compact.",
    )


def _add_s1c_flags(sub_parser: argparse.ArgumentParser) -> None:
    """Attach the two repeated S1c launch flags to one subcommand parser."""
    sub_parser.add_argument(
        "--class-map",
        action="append",
        default=None,
        metavar="PREFIX=CLASS",
        help=(
            "Scope-class mapping entry (repeatable); CLASS in "
            "governed|glossary|decision-record|exempt|free-form. Entries are "
            "merged over the profile class_map and the repository defaults "
            "CHANGELOGS=exempt and sessions=decision-record; an explicit entry "
            "wins over a lower layer sharing its prefix."
        ),
    )
    sub_parser.add_argument(
        "--corpus-root",
        action="append",
        default=None,
        metavar="LABEL=PATH",
        help=(
            "Foreign corpus root for cross-corpus resolution (repeatable); "
            "a PATH that is not an existing directory is skipped silently."
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    from . import __version__

    parser = argparse.ArgumentParser(
        prog="docassist",
        description="Documentation assistant: read operations over a governed corpus.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    _add_pretty_flag(parser)  # before the subcommand (global --pretty DOCASSIST ...)
    _add_profile_flag(parser)  # explicit profile BEFORE the subcommand
    sub = parser.add_subparsers(dest="command", required=True)

    def add_sub(name: str, **kwargs) -> argparse.ArgumentParser:
        """Every subcommand parser also accepts ``--pretty``/``--profile`` after it."""
        p = sub.add_parser(name, **kwargs)
        _add_pretty_flag(p)
        _add_profile_flag(p)
        return p

    outline_p = add_sub(
        "outline", help="Annotation-tree outline of one document by its ID."
    )
    outline_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    outline_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    outline_p.add_argument("--doc", required=True, help="Document identifier (D-...).")
    _add_s1c_flags(outline_p)

    list_p = add_sub(
        "list", help="List every governed document under the corpus root."
    )
    list_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    list_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    _add_s1c_flags(list_p)
    # Slice S3 (C5) delivery flags — ordinary (never profile-supplied) flags.
    list_p.add_argument(
        "--quiet", action="store_true",
        help=(
            "Explicit form of the default delivery (pure no-op): bare output "
            "omits the audit key entirely."
        ),
    )
    list_p.add_argument(
        "--audit", action="store_true",
        help=(
            "Include the full library audit[] array in the ok envelope "
            "(the pre-S3 default)."
        ),
    )
    list_p.add_argument(
        "--codes", action="append", default=None, metavar="CODE[,CODE...]",
        help=(
            "Keep only audit entries whose code is in this comma-separated "
            "list (repeatable; lists union); filtered wins over --audit. An "
            "unknown code is legal and yields an empty audit."
        ),
    )
    list_p.add_argument(
        "--audit-summary", action="store_true", dest="audit_summary",
        help=(
            "Add audit_summary: a code->count map of the FULL library audit "
            "(first-occurrence key order), independent of any --codes filter."
        ),
    )
    list_p.add_argument(
        "--fields", action="append", default=None, metavar="F1,F2,...",
        help=(
            "Project every documents[] entry onto this comma-separated "
            "subset (repeatable; sets union) of id|label|path|version|"
            "status|annotation|class, at most 5 distinct names, emitted in "
            "canonical key order."
        ),
    )

    terms_p = add_sub(
        "terms",
        help=(
            "Derived term-coverage report: glossary vocabulary with backlinks "
            "and unmarked canonical-form occurrence counts (slice S1d)."
        ),
    )
    terms_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    terms_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    _add_s1c_flags(terms_p)
    terms_p.add_argument(
        "--summary-only", action="store_true", dest="summary_only",
        help=(
            "Omit the terms array from the ok envelope, keeping summary, "
            "index and the audit echo unchanged."
        ),
    )

    open_p = add_sub(
        "open",
        help="Open one element (document/L1/L2) by ID, or a document/section "
             "by path (+ optional id/section selectors).",
    )
    open_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    open_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    # Slice S4 selector family: --id alone | --path | --path + --id |
    # --path + --section. Selector validation is CLI-layer fail-fast (the
    # OPEN_SELECTORS_INVALID envelope); argparse only guards flag syntax.
    open_p.add_argument("--id", required=False, help="Element identifier (D-/E-...).")
    open_p.add_argument(
        "--path", default=None, metavar="REL",
        help=(
            "Relative path of the document inside the corpus root; opens the "
            "document element alone, or combines with --id (the id must live "
            "in that file) or --section (exact L1/L2 label)."
        ),
    )
    open_p.add_argument(
        "--section", default=None, metavar="LABEL",
        help=(
            "Exact L1/L2 section label inside the --path document (requires "
            "--path; case-sensitive string equality, never a best-match)."
        ),
    )
    _add_s1c_flags(open_p)

    resolve_p = add_sub(
        "resolve", help="Resolve an identifier through @replaces alias chains."
    )
    resolve_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    resolve_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    resolve_p.add_argument("--id", required=True, help="Identifier to resolve.")
    _add_s1c_flags(resolve_p)
    resolve_p.add_argument(
        "--with-body", action="store_true", dest="with_body",
        help=(
            "Append the terminal element's body string as the LAST key of its "
            "element object on ok envelopes (refusals stay untouched; without "
            "the flag the output is byte-identical to the library form)."
        ),
    )

    search_p = add_sub(
        "search",
        help="Mechanical phrase search over every corpus element (hits only).",
    )
    search_p.add_argument(
        "phrase", help=(
            "Search phrase compared against element labels/bodies; empty or "
            "whitespace-only phrases are refused SEARCH_PHRASE_INVALID (exit 1)."
        ),
    )
    search_p.add_argument(
        "--match", choices=("body", "label", "all"), default="body",
        help=(
            "Match scope: 'body' (default, own body blocks only), 'label' "
            "(headings only), 'all' (union; each element keeps the best rank "
            "any source achieves)."
        ),
    )
    search_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    search_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    _add_s1c_flags(search_p)

    reindex_p = add_sub(
        "reindex", help="Rebuild the index cache of the corpus root."
    )
    reindex_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    reindex_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )

    mint_p = add_sub(
        "mint", help="Mint fresh identifiers without writing any corpus file."
    )
    mint_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    mint_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    mint_p.add_argument(
        "--kind", required=True, choices=("doc", "element"),
        help="Identifier kind: 'doc' (D- prefix) or 'element' (E- prefix).",
    )
    mint_p.add_argument(
        "--count", type=int, default=1, metavar="N",
        help="Number of identifiers to mint (default 1; must be >= 1).",
    )

    prepare_p = add_sub(
        "prepare",
        help="Validate an element-intent and return the change report (read-only).",
    )
    prepare_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    prepare_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    prepare_p.add_argument(
        "--intent", required=True, metavar="PATH",
        help="Path to the element-intent JSON file.",
    )
    prepare_p.add_argument(
        "--changelog", default=None, metavar="PATH",
        help=(
            "Exempt per-corpus changelog document (D-S3-1/A); defaults to "
            "<root>/CHANGELOGS/<corpus>.md. S3a accepts it without acting. "
            "Absent: a healable crash tree lets prepare answer its healed "
            "report; present: the integrity check stays strict."
        ),
    )
    _add_s1c_flags(prepare_p)

    intent_template_p = add_sub(
        "intent-template",
        help=(
            "Emit the element-intent skeleton for one op kind: precondition "
            "hash, base_version and owning doc_id computed from source; "
            "remaining fields are '<FILL:' placeholders (read-only)."
        ),
    )
    intent_template_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    intent_template_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    intent_template_p.add_argument(
        "--op", required=True, choices=OP_KINDS,
        help=(
            "Element-intent operation kind: one of " +
            "|".join(OP_KINDS) + "."
        ),
    )
    intent_template_p.add_argument(
        "--target", required=True, metavar="ID",
        help=(
            "Target identifier (D-/E-...): an existing element, or a position "
            "kind's parent; retired ids land on their terminal successor."
        ),
    )
    _add_s1c_flags(intent_template_p)

    apply_p = add_sub(
        "apply",
        help="Apply a verified element-intent: one atomic write + changelog record.",
    )
    apply_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    apply_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    apply_p.add_argument(
        "--intent", required=True, metavar="PATH",
        help="Path to the element-intent JSON file.",
    )
    apply_p.add_argument(
        "--digest", required=True, metavar="HEX",
        help=(
            "The 64-hex intent digest produced by 'docassist prepare'; apply "
            "recomputes it from source and refuses INTENT_MISMATCH on any "
            "difference."
        ),
    )
    apply_p.add_argument(
        "--changelog", default=None, metavar="PATH",
        help=(
            "Exempt per-corpus changelog document (D-S3-1/A); defaults to "
            "<root>/CHANGELOGS/<corpus>.md — created on first record."
        ),
    )
    _add_s1c_flags(apply_p)

    move_p = add_sub(
        "move",
        help="Move one document between two corpora (ID and bytes preserved).",
    )
    move_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Source corpus root; may come from .docassist/profile.json."
    )
    move_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Source corpus label; may come from .docassist/profile.json."
    )
    move_p.add_argument("--doc", required=True, help="Document identifier (D-...).")
    move_p.add_argument("--to-root", required=True, help="Destination corpus root.")
    move_p.add_argument(
        "--to-corpus", required=True, help="Destination corpus label."
    )
    move_p.add_argument(
        "--to-path", default=None, metavar="REL",
        help=(
            "Relative destination path inside --to-root; defaults to the same "
            "relative path as under --root. Escaping the destination root is "
            "refused OUT_OF_CORPUS."
        ),
    )
    move_p.add_argument(
        "--changelog", default=None, metavar="PATH",
        help=(
            "Source-changelog document (moved-out record); defaults to "
            "<root>/CHANGELOGS/<corpus>.md."
        ),
    )
    move_p.add_argument(
        "--to-changelog", default=None, metavar="PATH",
        help=(
            "Destination-changelog document (moved-in record); defaults to "
            "<to-root>/CHANGELOGS/<to-corpus>.md."
        ),
    )

    split_p = add_sub(
        "split",
        help="Split one document into N>=2 new files under the same root.",
    )
    split_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    split_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    split_p.add_argument("--doc", required=True, help="Document identifier (D-...).")
    split_p.add_argument(
        "--plan", required=True, metavar="FILE",
        help=(
            "Path to the split-plan JSON file describing the N>=2-way split "
            "(L1 section assignments)."
        ),
    )
    split_p.add_argument(
        "--changelog", default=None, metavar="PATH",
        help=(
            "Exempt per-corpus changelog document (split-out record); defaults "
            "to <root>/CHANGELOGS/<corpus>.md."
        ),
    )

    merge_p = add_sub(
        "merge",
        help="Merge N>=2 absorbed documents INTO one surviving document.",
    )
    merge_p.add_argument(
        "--root", default=None, metavar="DIR",
        help="Corpus root directory; may come from .docassist/profile.json."
    )
    merge_p.add_argument(
        "--corpus", default=None, metavar="LABEL",
        help="Corpus label; may come from .docassist/profile.json."
    )
    merge_p.add_argument("--into", required=True, metavar="D-...", help="Surviving document ID.")
    merge_p.add_argument(
        "--from", action="append", required=True, dest="from_ids", metavar="D-...",
        help=(
            "Absorbed document ID (repeatable; every from flag must name a distinct "
            "identity). Self-absorption (--into appearing among --from) is refused."
        ),
    )
    merge_p.add_argument(
        "--changelog", default=None, metavar="PATH",
        help=(
            "Exempt per-corpus changelog document (merge-in record); defaults to "
            "<root>/CHANGELOGS/<corpus>.md."
        ),
    )

    return parser


def _mint_envelope(args: argparse.Namespace) -> dict:
    """Build the ``mint`` envelope: scan-aware taken set, no writes anywhere."""
    from .read import _error_envelope  # same envelope shape as every operation

    if not os.path.isdir(args.root):
        return _error_envelope(
            args.root,
            args.corpus,
            "OUT_OF_CORPUS",
            f"Root '{args.root}' does not exist or is not a directory; it is "
            "outside any governed corpus",
        )

    verdict = check_cache(args.root, args.corpus)
    if verdict.present and not verdict.matches:
        return _error_envelope(
            args.root,
            args.corpus,
            "INDEX_STALE",
            f"The index cache under root '{args.root}' does not match the "
            "corpus files; run 'docassist reindex' to rebuild it",
        )

    scan = scan_corpus(args.root, args.corpus)
    taken: set[str] = set(scan.by_id.keys()) | set(scan.alias_map.keys())
    minted: list[str] = []
    for _ in range(args.count):
        token = mint_id(args.kind, taken)
        taken.add(token)
        minted.append(token)

    return {
        "ok": True,
        "corpus": {"label": args.corpus, "root": args.root},
        "index": {"status": "fresh"},
        "minted": minted,
        "audit": [],
    }


def _prepare_envelope(args: argparse.Namespace) -> dict:
    """Load the intent file and delegate to :func:`docassist.write.prepare`.

    A missing/unreadable/non-JSON/non-object intent file is an intent-level
    defect, not a usage one: it yields the ``MALFORMED_INTENT`` error envelope
    (exit 1 via the shared code path). Missing/bogus FLAGS stay argparse
    errors (exit 2) — argparse only ever sees well-formed invocations here.

    ``--changelog`` rides through VERBATIM (no default pre-resolution): when
    absent, write.prepare resolves the same ``<root>/CHANGELOGS/<corpus>.md``
    default itself AND its crash heal arm arms — over a healable tree whose
    history was interrupted mid-apply, prepare of exactly the stamped intent
    returns the ordinary ok=true healed report instead of INCONSISTENT. An
    explicit ``--changelog PATH`` is passed on as-is and keeps the plain
    strict integrity refusal (operator-specified history stays checked).

    The class-map/corpus-root kwargs keep the read-operation convention
    (repository defaults when no ``--class-map`` was passed); they never reach
    S3a's audit scope, which is bound to the target document alone.
    """
    from .read import _error_envelope
    from .write import prepare

    payload = _load_intent_file(args)
    if isinstance(payload, dict) and payload.get("__cli_error__"):
        return payload["__cli_error__"]

    return prepare(args.root, args.corpus, payload,
                   class_map=args.class_map or (), corpus_roots=args.corpus_root or (),
                   changelog=args.changelog)


def _load_intent_file(args: argparse.Namespace):
    """Parsed JSON object of *args.intent*, or a MALFORMED_INTENT envelope.

    Shared by ``prepare`` and ``apply``: a missing/unreadable/non-JSON/
    non-object intent FILE is an intent-level defect (exit 1 envelope), never
    an argparse usage error (missing/bogus FLAGS stay exit 2 upstream).
    """
    from .read import _error_envelope

    try:
        with open(args.intent, encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        return {"__cli_error__": _error_envelope(
            args.root, args.corpus, "MALFORMED_INTENT",
            f"The intent file '{args.intent}' could not be read or parsed as "
            "JSON; deliver the element-intent as a JSON object file")}
    if not isinstance(payload, dict):
        return {"__cli_error__": _error_envelope(
            args.root, args.corpus, "MALFORMED_INTENT",
            f"The intent file '{args.intent}' must contain a JSON object, got "
            f"{type(payload).__name__}")}
    return payload


def _apply_envelope(args: argparse.Namespace) -> dict:
    """Load the intent file and delegate to :func:`docassist.write.apply`.

    Same CLI contract as prepare for intent-file defects (MALFORMED_INTENT
    envelope, exit 1); the digest arrives as a required flag (argparse guards
    its presence, exit 2 otherwise). Exit codes ride the shared main() rule:
    ok envelope -> 0, any error envelope -> 1.
    """
    from .write import apply

    payload = _load_intent_file(args)
    if isinstance(payload, dict) and payload.get("__cli_error__"):
        return payload["__cli_error__"]

    changelog = args.changelog if args.changelog is not None \
        else os.path.join(args.root, "CHANGELOGS", f"{args.corpus}.md")
    return apply(args.root, args.corpus, payload, args.digest,
                 class_map=args.class_map or (), corpus_roots=args.corpus_root or (),
                 changelog=changelog)


def _move_envelope(args: argparse.Namespace) -> dict:
    """Delegate to :func:`docassist.move.move_document` (slice S4b).

    Same CLI contract as apply/prepare: missing/bogus FLAGS stay argparse
    usage errors (exit 2); every operational refusal rides the shared main()
    rule — error envelope on stdout, exit 1. The changelog paths default per
    D-S3-1/A relative to their own roots inside move.py itself.
    """
    from .move import move_document

    return move_document(
        args.root, args.corpus, args.doc, args.to_root, args.to_corpus,
        to_path=args.to_path, changelog=args.changelog,
        to_changelog=args.to_changelog,
    )


def _split_envelope(args: argparse.Namespace) -> dict:
    """Delegate to :func:`docassist.topology.split_document` (slice S4c)."""
    from .topology import split_document

    return split_document(
        args.root, args.corpus, args.doc, plan_path=args.plan, changelog=args.changelog,
    )


def _merge_envelope(args: argparse.Namespace) -> dict:
    """Delegate to :func:`docassist.topology.merge_documents` (slice S4c)."""
    from .topology import merge_documents

    return merge_documents(
        args.root, args.corpus, args.into, args.from_ids, changelog=args.changelog,
    )


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> dict:
    profile = getattr(args, "_profile", None) or {}
    if args.command == "reindex":
        return reindex(args.root, args.corpus)
    if args.command == "mint":
        if args.count < 1:
            # Usage violation (target-task.md §4): argparse cannot express the
            # positive-int domain, so report through parser.error -> exit 2.
            parser.error(f"--count must be >= 1 (got {args.count})")
        return _mint_envelope(args)
    if args.command == "prepare":
        return _prepare_envelope(args)
    if args.command == "apply":
        return _apply_envelope(args)
    if args.command == "move":
        return _move_envelope(args)
    if args.command == "split":
        return _split_envelope(args)
    if args.command == "merge":
        return _merge_envelope(args)

    # CLI-layer merge (S1 §2.4 AC3 + S2 three layers): explicit entries win on
    # their prefix, then profile class_map entries, defaults survive what no
    # higher layer declared; malformed entries from ANY layer ride along into
    # the downstream parser and yield the CLASS_MAP_INVALID envelope.
    class_map = _merge_class_map(
        args.class_map or (), profile_map=profile.get("class_map", ())
    )
    corpus_roots = args.corpus_root or ()
    if args.command == "outline":
        return outline(
            args.root, args.corpus, args.doc,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "list":
        # Slice S3 (C5): flag misuse is data, not usage — validate BEFORE the
        # library call (fail fast; list is read-only anyway). The ok envelope
        # is then transformed per the delivery flags; refusals ride through.
        invalid = _validate_list_flags(args)
        if invalid is not None:
            return invalid
        env = list_documents(
            args.root, args.corpus, class_map=class_map, corpus_roots=corpus_roots
        )
        return _list_delivery_env(env, args)
    if args.command == "terms":
        env = terms_report(
            args.root, args.corpus, class_map=class_map, corpus_roots=corpus_roots
        )
        # Slice S3 (C7): --summary-only drops only the terms array of an ok
        # envelope; refusals keep their exact shape either way.
        if getattr(args, "summary_only", False):
            return _terms_summary_only_env(env)
        return env
    if args.command == "open":
        # Slice S4 (C2): selector validation is CLI-layer fail-fast BEFORE any
        # library call — every misuse form is the OPEN_SELECTORS_INVALID
        # envelope (exit 1, null corpus echo), never argparse exit 2. The
        # --id alone form keeps today's open_element behavior byte-for-byte.
        invalid = _open_selectors_invalid(args)
        if invalid is not None:
            return invalid
        if args.path is None:
            return open_element(
                args.root, args.corpus, args.id,
                class_map=class_map, corpus_roots=corpus_roots,
            )
        return open_path(
            args.root, args.corpus, args.path,
            element_id=args.id, section=args.section,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "search":
        # Slice S4 (C3): phrase validation precedes even the library gates
        # (_validate_list_flags precedent) — an empty/whitespace-only phrase
        # is data misuse with the REAL resolved corpus echo, exit 1. Missing
        # positional phrases and bogus --match values stay argparse errors.
        if not str(args.phrase).strip():
            return _search_phrase_invalid(args.root, args.corpus, args.phrase)
        return search_corpus(
            args.root, args.corpus, args.phrase, match=args.match,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "intent-template":
        # Slice S5 (W1): no CLI-layer fail-fast here — --op rides argparse
        # choices (exit 2), --target is argparse-required (exit 2), and id
        # malformedness is a DATA refusal inside the library (ID_UNRESOLVED,
        # twin resolve). Same flag threading as search.
        return intent_template(
            args.root, args.corpus, args.op, args.target,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "resolve":
        env = resolve(
            args.root, args.corpus, args.id,
            class_map=class_map, corpus_roots=corpus_roots,
        )
        # Slice S4 (C4): --with-body injects the terminal element's body as
        # the LAST key of the element object on ok envelopes only; refusals
        # ride through untouched and the default stays byte-identical.
        if getattr(args, "with_body", False):
            return _resolve_with_body_env(env, args)
        return env
    raise SystemExit(f"unknown subcommand: {args.command}")  # pragma: no cover


def _resolve_profile(args: argparse.Namespace) -> dict:
    """Resolve the S2 profile for *args*; returns ``{}`` when no profile applies.

    An explicit ``--profile PATH`` (accepted before AND after the subcommand —
    both sides set ``args.profile`` via SUPPRESS) is that file with NO upward
    search; otherwise the first ``.docassist/profile.json`` found while walking
    up from the cwd wins; no hit anywhere yields ``{}`` (pure flag behavior).
    Any load/validation defect — including a missing or unreadable explicit
    file — is data, not usage: it raises ``SystemExit(1)`` after printing the
    PROFILE_INVALID envelope through the same compact/pretty path as every
    other operation (never argparse exit 2).

    Merged-flag policy lives in :func:`main` and runs strictly AFTER this: a
    profile refusal does not require --root/--corpus at all.
    """
    from .profile import discover_profile_path, load_profile
    from .read import _error_envelope

    explicit = getattr(args, "profile", None)
    if explicit is not None:
        path = explicit
    else:
        path = discover_profile_path()
    if path is None:
        return {}

    payload, reason = load_profile(path)
    if payload is None:
        env = _error_envelope(
            None, None, "PROFILE_INVALID", f"{reason}; supply the values via flags"
        )
        if getattr(args, "pretty", False):
            sys.stdout.write(json.dumps(env, indent=2, ensure_ascii=False))
        else:
            sys.stdout.write(json.dumps(env, separators=(",", ":"), ensure_ascii=False))
        sys.stdout.write("\n")
        raise SystemExit(1)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Slice S2 order of checks: profile FIRST (refusal needs no root/corpus),
    # then per-field merge (flag replaces profile value), then the merged-value
    # check re-emitted as a usage error so exit 2 is preserved for any command.
    profile = _resolve_profile(args)
    args._profile = profile  # the class-map layer feed for _dispatch
    # Every subcommand takes --root/--corpus (SUPPRESS keeps the flags off args
    # when absent); merge per field: an explicit flag replaces the profile value.
    if not hasattr(args, "root"):
        args.root = None
    if not hasattr(args, "corpus"):
        args.corpus = None
    merged_root = args.root or profile.get("root")
    merged_corpus = args.corpus or profile.get("corpus")
    if merged_root is None:
        parser.error("--root is required (pass it or supply it via the profile)")
    if merged_corpus is None:
        parser.error("--corpus is required (pass it or supply it via the profile)")
    args.root, args.corpus = merged_root, merged_corpus
    env = _dispatch(args, parser)
    # Slice S1 §2.4 AC1: compact JSON by default; --pretty restores indent=2.
    if getattr(args, "pretty", False):
        sys.stdout.write(json.dumps(env, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(json.dumps(env, separators=(",", ":"), ensure_ascii=False))
    sys.stdout.write("\n")
    return 0 if env["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
