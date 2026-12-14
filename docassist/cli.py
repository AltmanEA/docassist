"""Thin CLI: ``python3 -m docassist outline --root DIR --corpus LABEL --doc ID``.

Prints the response envelope as JSON (indent=2, ensure_ascii=False) to
stdout. Exit codes: 0 when the envelope ok is true, 1 when it is false,
2 on argparse usage errors. Stderr stays empty on success. Read-only:
nothing is written anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys

from .read import outline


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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = outline(args.root, args.corpus, args.doc)
    sys.stdout.write(json.dumps(env, indent=2, ensure_ascii=False))
    sys.stdout.write("\n")
    return 0 if env["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())