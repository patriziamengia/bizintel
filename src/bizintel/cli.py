"""Command-line entry point.

The subcommands are placeholders until T-21; they share the pipeline code with the web UI.
"""

from __future__ import annotations

import argparse
import sys

from bizintel import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bizintel",
        description=(
            "Research a company behind a job ad and produce a Business Intelligence Briefing "
            "(PDF + HTML) in which every statement has a dated source."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    run = sub.add_parser("run", help="Run a background check for a free-text request.")
    run.add_argument("request", help='e.g. "background check for the job portal ad for Roche S&OP"')
    run.add_argument("--paste", metavar="FILE", help="Text file with the pasted job ad.")
    run.add_argument("--url", help="URL of the job ad.")
    run.add_argument("--radius", type=int, help="Radius around the target region in km.")
    run.add_argument(
        "--lang", choices=["de", "en"], help="Report language (default: from config, en)."
    )

    add = sub.add_parser("add", help="Add a company to the watchlist.")
    add.add_argument("company")

    sub.add_parser("list-runs", help="List past runs.")
    sub.add_parser("serve", help="Start the local web UI on localhost.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    print(f"'{args.command}' is not implemented yet.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
