"""Thin CLI for the docassist read operations (slice S1/S1b).

Usage:

    python3 -m docassist outline --root DIR --corpus LABEL --doc ID
    python3 -m docassist list    --root DIR --corpus LABEL
    python3 -m docassist open    --root DIR --corpus LABEL --id ID
    python3 -m docassist resolve --root DIR --corpus LABEL --id ID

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

    list_p = sub.add_parser(
        "list", help="List every governed document under the corpus root."
    )
    list_p.add_argument("--root", required=True, help="Corpus root directory.")
    list_p.add_argument("--corpus", required=True, help="Corpus label.")

    open_p = sub.add_parser(
        "open", help="Open one element (document/L1/L2) by its ID."
    )
    open_p.add_argument("--root", required=True, help="Corpus root directory.")
    open_p.add_argument("--corpus", required=True, help="Corpus label.")
    open_p.add_argument("--id", required=True, help="Element identifier (D-/E-...).")

    resolve_p = sub.add_parser(
        "resolve", help="Resolve an identifier through @replaces alias chains."
    )
    resolve_p.add_argument("--root", required=True, help="Corpus root directory.")
    resolve_p.add_argument("--corpus", required=True, help="Corpus label.")
    resolve_p.add_argument("--id", required=True, help="Identifier to resolve.")

    return parser


def _dispatch(args: argparse.Namespace) -> dict:
    if args.command == "outline":
        return outline(args.root, args.corpus, args.doc)
    if args.command == "list":
        return list_documents(args.root, args.corpus)
    if args.command == "open":
        return open_element(args.root, args.corpus, args.id)
    if args.command == "resolve":
        return resolve(args.root, args.corpus, args.id)
    raise SystemExit(f"unknown subcommand: {args.command}")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = _dispatch(args)
    sys.stdout.write(json.dumps(env, indent=2, ensure_ascii=False))
    sys.stdout.write("\n")
    return 0 if env["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())