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
from bizintel.config import ConfigError, load_config
from bizintel.evidence import add_evidence
from bizintel.job_ad import (
    JOB_AD_FILE,
    SOURCES_FILE,
    TARGET_FILE,
    CompanyMismatch,
    JobAdProblem,
    check_job_ad,
    extract_job_ad,
    fetch_html,
    job_ad_source,
    now_date,
    target_region,
)
from bizintel.portal import (
    CANDIDATES_FILE,
    OPPORTUNITY_FILE,
    SIGNALS_FILE,
    SUMMARY_FILE,
    import_portal,
    pick_posting,
)
from bizintel.request_parser import JobAdSource, finalize_intent
from bizintel.runs import (
    RunError,
    load_paste,
    load_request,
    log_event,
    name_after_company,
    new_run,
    read_log,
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
    ck.add_argument("step", choices=["intent", "job-ad"], help="Which hand-over file to check.")
    ck.add_argument("run", help="Run folder path, as printed by new-run.")
    ck.add_argument("--answer", help="The user's answer to a clarification question (logged).")

    fa = sub.add_parser(
        "fetch-ad",
        help="Fetch the job ad URL with plain HTTP and write a draft job_ad.json.",
    )
    fa.add_argument("run", help="Run folder path.")
    fa.add_argument("--url", help="URL to fetch (default: the URL from intent.json).")

    pj = sub.add_parser(
        "pick-portal", help="Choose the job portal posting from portal_candidates.json."
    )
    pj.add_argument("run", help="Run folder path.")
    pj.add_argument("--choice", type=int, help="The number the user picked from the list.")

    ij = sub.add_parser(
        "import-portal",
        help="Map the saved job portal answers into job_ad.json and seed evidence.",
    )
    ij.add_argument("run", help="Run folder path.")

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
        shown = ", ".join(value) if isinstance(value, list) else value
        print(f"  {field}: {shown or '(not stated)'}")
    if intent.ad_reference:
        print(f"  ad_reference: {intent.ad_reference}")
    print(f"RUN {run}")
    return EXIT_OK


def _print_validation(prefix: str, err: ValidationError) -> None:
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(top level)"
        print(f"ERROR {prefix}.{loc}: {e['msg']}")


def _load_intent(run: Path) -> dict | None:
    path = run / "intent.json"
    if not path.exists():
        print("ERROR intent.json is missing; run `bizintel check intent` first")
        return None
    intent = json.loads(path.read_text(encoding="utf-8"))
    if intent.get("clarification_question"):
        print("ERROR intent.json still has an open question; ask it and re-check the intent first")
        return None
    return intent


def _write_register(run: Path, source: dict | None) -> None:
    """Put the job ad at `[0]` of sources.json; keep any other sources already there."""
    path = run / SOURCES_FILE
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    rest = [s for s in existing if s.get("id") != "0"]
    write_json(path, ([source] if source else []) + rest)


def cmd_check_job_ad(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        cfg = load_config()
    except (RunError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    intent = _load_intent(run)
    if intent is None:
        return EXIT_ERROR
    if args.answer:
        log_event(run, "check-job-ad", "answer", answer=args.answer)
    radius = load_request(run).get("radius_km")
    path = run / JOB_AD_FILE
    expected = JobAdSource(intent.get("job_ad_source") or "none")

    if not path.exists():
        if expected is not JobAdSource.NONE:
            print(f"ERROR {path} is missing; the request asks for a {expected.value} job ad")
            return EXIT_ERROR
        target = target_region(intent, None, cfg.region.model_dump(), radius)
        write_json(run / TARGET_FILE, target)
        _write_register(run, None)
        log_event(run, "check-job-ad", "ok", source="none", region=target["name"])
        print("OK job-ad: none (no job ad in this request)")
        print(f"  region: {target['name']} ({target['origin']}, {target['radius_km']} km)")
        print(f"RUN {run}")
        return EXIT_OK

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR job_ad.json is not valid JSON: {e.msg} (line {e.lineno})")
        log_event(run, "check-job-ad", "invalid", error="json")
        return EXIT_ERROR
    try:
        ad = check_job_ad(data, intent=intent, pasted_text=load_paste(run), today=now_date())
    except ValidationError as e:
        _print_validation("job_ad", e)
        log_event(run, "check-job-ad", "invalid", errors=len(e.errors()))
        return EXIT_ERROR
    except JobAdProblem as e:
        for line in e.lines:
            print(f"ERROR {line}")
        log_event(run, "check-job-ad", "invalid", errors=len(e.lines))
        return EXIT_ERROR
    except CompanyMismatch as e:
        log_event(run, "check-job-ad", "question", question=e.question)
        print(f"QUESTION {e.question}")
        print(f"RUN {run}")
        return EXIT_QUESTION

    source = job_ad_source(ad)
    target = target_region(intent, ad, cfg.region.model_dump(), radius)
    write_json(path, ad.model_dump(mode="json"))
    _write_register(run, source.model_dump(mode="json"))
    write_json(run / TARGET_FILE, target)

    filled = {}
    if not intent.get("company"):
        filled["company"] = ad.company
    if not intent.get("role_title"):
        filled["role_title"] = ad.title
    if filled:
        intent.update(filled)
        write_json(run / "intent.json", intent)
        if "company" in filled:
            run = name_after_company(run, ad.company)

    log_event(
        run,
        "check-job-ad",
        "ok",
        source=ad.source.value,
        company=ad.company,
        region=target["name"],
        region_origin=target["origin"],
        offline=ad.offline,
    )
    print(f"OK job-ad: source [0] = {source.publisher}: {source.title} ({source.date_label()})")
    print(f"  retrieved: {ad.retrieved_at:%d.%m.%Y}")
    if ad.url:
        print(f"  url: {ad.url}")
    print(f"  region: {target['name']} ({target['origin']}, {target['radius_km']} km)")
    for field, value in filled.items():
        print(f"  intent.{field} taken from the ad: {value}")
    if ad.offline:
        print("WARNING the ad is offline; the cover will say so")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_fetch_ad(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    url = args.url
    if not url:
        intent_path = run / "intent.json"
        intent = json.loads(intent_path.read_text("utf-8")) if intent_path.exists() else {}
        url = intent.get("ad_reference") if intent.get("job_ad_source") == "url" else None
    if not url:
        print("ERROR no URL: pass --url or check the intent first")
        return EXIT_ERROR
    try:
        final_url, html = fetch_html(url)
    except (OSError, ValueError) as e:
        log_event(run, "fetch-ad", "unreachable", url=url, reason=str(e))
        print(f"ERROR could not fetch {url}: {e}")
        return EXIT_ERROR
    draft = extract_job_ad(html, final_url, now_date())
    write_json(run / JOB_AD_FILE, draft)
    log_event(run, "fetch-ad", "ok", url=final_url, chars=len(draft.get("text") or ""))
    missing = [k for k in ("title", "company", "location", "posted_date") if not draft.get(k)]
    print(f"OK draft {run / JOB_AD_FILE} ({len(draft.get('text') or '')} characters of text)")
    if missing:
        print(f"  fill in from the ad text if it says: {', '.join(missing)}")
    print(f"RUN {run}")
    return EXIT_OK


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_pick_portal(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    intent = _load_intent(run)
    if intent is None:
        return EXIT_ERROR
    path = run / CANDIDATES_FILE
    if not path.exists():
        print(f"ERROR {path} is missing; save the list_opportunities answer there first")
        return EXIT_ERROR
    try:
        data = _read_json(path)
        candidates = data if isinstance(data, list) else data.get("opportunities", [])
        result = pick_posting(
            candidates, intent.get("company"), intent.get("role_title"), args.choice
        )
    except (json.JSONDecodeError, ValidationError, AttributeError) as e:
        print(f"ERROR {CANDIDATES_FILE} is not a list_opportunities answer: {e}")
        return EXIT_ERROR
    if result.error:
        log_event(run, "pick-portal", "not-found", reason=result.error)
        print(f"ERROR {result.error}. Ask the user for a pasted ad or the ad's URL.")
        return EXIT_ERROR
    if result.question:
        log_event(run, "pick-portal", "question", options=len(result.choices))
        print(f"QUESTION {result.question}")
        print(f"RUN {run}")
        return EXIT_QUESTION
    chosen = result.chosen
    assert chosen is not None
    log_event(run, "pick-portal", "ok", opportunity_id=chosen.id, choice=args.choice)
    print(f"OK posting {chosen.id}: {chosen.titel} ({chosen.ort or 'no location'})")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_import_portal(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    opp_path, sig_path = run / OPPORTUNITY_FILE, run / SIGNALS_FILE
    if not opp_path.exists():
        print(f"ERROR {opp_path} is missing; save the get_opportunity answer there first")
        return EXIT_ERROR
    try:
        opportunity = _read_json(opp_path)
        signals = _read_json(sig_path) if sig_path.exists() else None
        job_ad, items, summary = import_portal(opportunity, signals, now_date())
    except json.JSONDecodeError as e:
        print(f"ERROR a saved job portal answer is not valid JSON: {e.msg} (line {e.lineno})")
        return EXIT_ERROR
    except ValidationError as e:
        _print_validation("portal", e)
        return EXIT_ERROR
    picked = [e for e in read_log(run) if e["step"] == "pick-portal" and e["status"] == "ok"]
    if picked and picked[-1]["opportunity_id"] != summary["opportunity_id"]:
        print(
            f"ERROR {OPPORTUNITY_FILE} is posting {summary['opportunity_id']}, "
            f"but {picked[-1]['opportunity_id']} was picked; fetch the picked one"
        )
        return EXIT_ERROR
    write_json(run / JOB_AD_FILE, job_ad)
    write_json(run / SUMMARY_FILE, summary)
    try:
        added, skipped = add_evidence(run, items)
    except ValidationError as e:
        _print_validation("evidence", e)
        return EXIT_ERROR
    log_event(
        run,
        "import-portal",
        "ok",
        opportunity_id=summary["opportunity_id"],
        evidence_added=len(added),
        duplicates=skipped,
        signals_file=signals is not None,
    )
    kinds = {}
    for ev in added:
        kinds[ev.kind] = kinds.get(ev.kind, 0) + 1
    detail = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(kinds.items()))
    print(f"OK import-portal: job_ad.json written ({job_ad['title']}, {job_ad['company']})")
    print(f"  seed evidence: {len(added)} added ({detail or 'none'}), {skipped} duplicates skipped")
    if signals is None:
        print("  note: no portal_signals.json, so no commercial register entries")
    if summary["posting_offline"]:
        print("WARNING the posting is offline according to job portal")
    print("  next: bizintel check job-ad")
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
        return cmd_check_intent(args) if args.step == "intent" else cmd_check_job_ad(args)
    if args.command == "fetch-ad":
        return cmd_fetch_ad(args)
    if args.command == "pick-portal":
        return cmd_pick_portal(args)
    if args.command == "import-portal":
        return cmd_import_portal(args)
    print(f"'{args.command}' is not implemented yet.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
