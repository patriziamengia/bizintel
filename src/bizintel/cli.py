"""`bizintel` toolbox: the commands the `/bizintel` Claude Code skill calls.

Output is short plain text the skill can act on. Exit codes:
0 = ok, 1 = error or invalid hand-over file, 3 = a clarification question must be asked.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from bizintel import __version__
from bizintel.request_parser import finalize_intent
from bizintel.runs import (
    RunError,
    load_paste,
    load_request,
    log_event,
    name_after_company,
    new_run,
    require_run,
    write_json,
)

EXIT_OK, EXIT_ERROR, EXIT_QUESTION = 0, 1, 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bizintel",
        description=(
            "Toolbox behind the /bizintel Claude Code skill: creates run folders, validates each "
            "hand-over file and builds a Business Intelligence Briefing in which every statement "
            "has a dated source."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    nr = sub.add_parser("new-run", help="Create a run folder for a request; prints its path.")
    nr.add_argument("request", help='e.g. "background check for the job portal ad for Roche S&OP"')
    nr.add_argument("--paste", metavar="FILE", help="File with a pasted job ad ('-' = stdin).")
    nr.add_argument("--lang", choices=["de", "en"], help="Report language (default: config).")
    nr.add_argument("--radius", type=int, help="Radius around the target region in km.")
    nr.add_argument("--runs-dir", help="Where run folders go (default: ./runs).")

    ck = sub.add_parser("check", help="Validate a hand-over file in a run folder.")
    ck.add_argument("step", choices=["intent"], help="Which hand-over file to check.")
    ck.add_argument("run", help="Run folder path, as printed by new-run.")
    ck.add_argument("--answer", help="The user's answer to a clarification question (logged).")

    add = sub.add_parser("add", help="Add a company to the watchlist. (T-20)")
    add.add_argument("company")
    sub.add_parser("list-runs", help="List past runs. (T-19)")
    return parser


def _read_paste(arg: str | None) -> str | None:
    if arg is None:
        return None
    if arg == "-":
        return sys.stdin.read()
    return Path(arg).read_text(encoding="utf-8")


def cmd_new_run(args: argparse.Namespace) -> int:
    try:
        pasted = _read_paste(args.paste)
    except OSError as e:
        print(f"ERROR cannot read paste file: {e}", file=sys.stderr)
        return EXIT_ERROR
    run = new_run(
        args.request, pasted_text=pasted, lang=args.lang, radius_km=args.radius, base=args.runs_dir
    )
    print(f"RUN {run}")
    return EXIT_OK


def cmd_check_intent(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return EXIT_ERROR
    request = load_request(run)["request"]
    pasted = load_paste(run)
    path = run / "intent.json"

    if args.answer:
        log_event(run, "check-intent", "answer", answer=args.answer)

    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"ERROR intent.json is not valid JSON: {e.msg} (line {e.lineno})")
            log_event(run, "check-intent", "invalid", error="json")
            return EXIT_ERROR
    elif request or pasted:
        print(f"ERROR {path} is missing; write it first (schema in SKILL.md)")
        return EXIT_ERROR

    try:
        intent = finalize_intent(data, request, pasted)
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"]) or "(top level)"
            print(f"ERROR intent.{loc}: {err['msg']}")
        log_event(run, "check-intent", "invalid", errors=len(e.errors()))
        return EXIT_ERROR

    write_json(path, intent.model_dump(mode="json"))
    if intent.needs_clarification:
        log_event(run, "check-intent", "question", question=intent.clarification_question)
        print(f"QUESTION {intent.clarification_question}")
        print(f"RUN {run}")
        return EXIT_QUESTION

    if intent.company:
        run = name_after_company(run, intent.company)
    log_event(run, "check-intent", "ok", company=intent.company, source=intent.job_ad_source)
    print("OK intent")
    for field in ("company", "role_title", "function_focus", "region", "job_ad_source"):
        value = getattr(intent, field)
        print(f"  {field}: {', '.join(value) if isinstance(value, list) else value}")
    if intent.ad_reference:
        print(f"  ad_reference: {intent.ad_reference}")
    print(f"RUN {run}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_OK
    if args.command == "new-run":
        return cmd_new_run(args)
    if args.command == "check":
        return cmd_check_intent(args)
    print(f"'{args.command}' is not implemented yet.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
