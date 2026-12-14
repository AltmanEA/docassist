"""Thin CLI for the docassist read operations (slice S1/S1b/S1c).

Usage:

    python3 -m docassist outline --root DIR --corpus LABEL --doc ID  [flags]
    python3 -m docassist list    --root DIR --corpus LABEL           [flags]
    python3 -m docassist open    --root DIR --corpus LABEL --id ID   [flags]
    python3 -m docassist resolve --root DIR --corpus LABEL --id ID   [flags]

where ``[flags]`` are the repeated slice-S1c options ``--class-map
PREFIX=CLASS`` and ``--corpus-root LABEL=PATH`` on every subcommand. With no
``--class-map`` flag at all the repository defaults ``CHANGELOGS=exempt`` and
``sessions=decision-record`` apply; once any ``--class-map`` is passed the
defaults are NOT merged in. A malformed map entry is an envelope error
(``CLASS_MAP_INVALID``, exit 1), never a usage error.

Prints the response envelope as JSON (indent=2, ensure_ascii=False) to
stdout. Exit codes: 0 when the envelope ok is true, 1 when it is false,
2 on argparse usage errors. Stderr stays empty on success. Read-only:
nothing is written anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys

from .read import list_documents, open_element, outline, resolve

# Repository defaults applied only when zero --class-map flags are given.
DEFAULT_CLASS_MAP = ("CHANGELOGS=exempt", "sessions=decision-record")


def _add_s1c_flags(sub_parser: argparse.ArgumentParser) -> None:
    """Attach the two repeated S1c launch flags to one subcommand parser."""
    sub_parser.add_argument(
        "--class-map",
        action="append",
        default=None,
        metavar="PREFIX=CLASS",
        help=(
            "Scope-class mapping entry (repeatable); CLASS in "
            "governed|glossary|decision-record|exempt|free-form. When omitted "
            "entirely the defaults CHANGELOGS=exempt and "
            "sessions=decision-record apply."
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
    parser = argparse.ArgumentParser(
        prog="docassist",
        description="Documentation assistant: read operations over a governed corpus.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    outline_p = sub.add_parser(
        "outline", help="Annotation-tree outline of one document by its ID."
    )
    outline_p.add_argument("--root", required=True, help="Corpus root directory.")
    outline_p.add_argument("--corpus", required=True, help="Corpus label.")
    outline_p.add_argument("--doc", required=True, help="Document identifier (D-...).")
    _add_s1c_flags(outline_p)

    list_p = sub.add_parser(
        "list", help="List every governed document under the corpus root."
    )
    list_p.add_argument("--root", required=True, help="Corpus root directory.")
    list_p.add_argument("--corpus", required=True, help="Corpus label.")
    _add_s1c_flags(list_p)

    open_p = sub.add_parser(
        "open", help="Open one element (document/L1/L2) by its ID."
    )
    open_p.add_argument("--root", required=True, help="Corpus root directory.")
    open_p.add_argument("--corpus", required=True, help="Corpus label.")
    open_p.add_argument("--id", required=True, help="Element identifier (D-/E-...).")
    _add_s1c_flags(open_p)

    resolve_p = sub.add_parser(
        "resolve", help="Resolve an identifier through @replaces alias chains."
    )
    resolve_p.add_argument("--root", required=True, help="Corpus root directory.")
    resolve_p.add_argument("--corpus", required=True, help="Corpus label.")
    resolve_p.add_argument("--id", required=True, help="Identifier to resolve.")
    _add_s1c_flags(resolve_p)

    return parser


def _dispatch(args: argparse.Namespace) -> dict:
    # Defaults only when zero --class-map flags were passed; never merged.
    class_map = args.class_map if args.class_map else DEFAULT_CLASS_MAP
    corpus_roots = args.corpus_root or ()
    if args.command == "outline":
        return outline(
            args.root, args.corpus, args.doc,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "list":
        return list_documents(
            args.root, args.corpus, class_map=class_map, corpus_roots=corpus_roots
        )
    if args.command == "open":
        return open_element(
            args.root, args.corpus, args.id,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    if args.command == "resolve":
        return resolve(
            args.root, args.corpus, args.id,
            class_map=class_map, corpus_roots=corpus_roots,
        )
    raise SystemExit(f"unknown subcommand: {args.command}")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = _dispatch(args)
    sys.stdout.write(json.dumps(env, indent=2, ensure_ascii=False))
    sys.stdout.write("\n")
    return 0 if env["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())