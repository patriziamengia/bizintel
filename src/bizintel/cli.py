"""`bizintel` toolbox: the commands the `/bizintel` Claude Code skill calls.

Output is short plain text the skill can act on. Exit codes:
0 = ok, 1 = error or invalid hand-over file, 3 = a clarification question must be asked,
4 = the run's search or fetch limit is reached (stop collecting and go on).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from bizintel import __version__, pipeline, render, seen
from bizintel.collect import (
    CollectError,
    LimitReached,
    add_items,
    load_plan,
    record_fetch,
    record_search,
    record_unreachable,
)
from bizintel.collect import status as collect_status
from bizintel.config import Config, ConfigError, load_config, save_config
from bizintel.dates import decide
from bizintel.evidence import load_evidence, save_evidence
from bizintel.geo import resolve_target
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
from bizintel.methodik import METHODIK_FILE, run_facts
from bizintel.methodik import paragraphs as methodik_paragraphs
from bizintel.models import WatchlistEntry, format_date_ch
from bizintel.narrative import (
    NARRATIVE_CHECKED_FILE,
    NARRATIVE_FILE,
    NARRATIVE_VERDICTS_FILE,
    SUMMARY_FILE,
    NarrativeIn,
    build_checked,
    check_items,
    claim_table,
    narrative_hash,
    sentence_claims,
    structure_problems,
    summarize,
)
from bizintel.rank import rank_signals
from bizintel.region import (
    REGION_FILE,
    SITES_FILE,
    SitesIn,
    check_sites,
    key_insight,
    signal_places,
    unknown_ids,
)
from bizintel.register import REGISTER_FILE, build_register, register_problems, report_blocks
from bizintel.request_parser import JobAdSource, finalize_intent
from bizintel.research_plan import (
    EXTRA_FILE,
    MAX_EXTRA,
    PLAN_FILE,
    ExtraTask,
    PlanError,
    build_plan,
    previous_finished_run,
)
from bizintel.runs import (
    RunError,
    load_paste,
    load_request,
    log_event,
    name_after_company,
    new_run,
    read_log,
    require_run,
    runs_dir,
    write_json,
)
from bizintel.scoring import classify_place, find_terms, load_rules, score_signals
from bizintel.signals import SIGNALS_FILE, check_signals, drop_invalid
from bizintel.table import TABLE_CHECKED_FILE, TABLE_FILE, TableIn, check_table
from bizintel.verify import (
    VERDICTS_FILE,
    VERIFICATION_FILE,
    ClaimResult,
    Verdict,
    apply_verdicts,
    known_words_for,
    signals_hash,
    verify_signals,
)

EXIT_OK, EXIT_ERROR, EXIT_QUESTION, EXIT_LIMIT = 0, 1, 3, 4

# The only files the skill writes into a run folder itself, and the command that reads and
# checks each one. Everything else in a run folder is written by the toolbox.
HANDOVER_FILES: dict[str, str] = {
    "intent.json": "check intent",
    JOB_AD_FILE: "check job-ad",
    EXTRA_FILE: "plan",
    SIGNALS_FILE: "check signals",
    VERDICTS_FILE: "verify --apply",
    SITES_FILE: "region",
    NARRATIVE_FILE: "check narrative",
    NARRATIVE_VERDICTS_FILE: "check narrative",
    TABLE_FILE: "table",
}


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
    nr.add_argument(
        "request", help='e.g. "background check on Roche, S&OP role in Basel" or a job ad URL'
    )
    nr.add_argument("--paste", metavar="FILE", help="File with a pasted job ad ('-' = stdin).")
    nr.add_argument("--lang", choices=["de", "en"], help="Report language (default: config).")
    nr.add_argument("--radius", type=int, help="Radius around the target region in km.")
    nr.add_argument("--runs-dir", help="Where run folders go (default: ./runs).")

    ck = sub.add_parser("check", help="Validate a hand-over file in a run folder.")
    ck.add_argument(
        "step",
        choices=["intent", "job-ad", "signals", "narrative"],
        help="Which hand-over file to check.",
    )
    ck.add_argument("run", help="Run folder path, as printed by new-run.")
    ck.add_argument("--answer", help="The user's answer to a clarification question (logged).")
    ck.add_argument(
        "--drop",
        action="store_true",
        help="narrative: remove sentences and claims that fail instead of stopping.",
    )

    fa = sub.add_parser(
        "fetch-ad",
        help="Fetch the job ad URL with plain HTTP and write a draft job_ad.json.",
    )
    fa.add_argument("run", help="Run folder path.")
    fa.add_argument("--url", help="URL to fetch (default: the URL from intent.json).")

    pl = sub.add_parser("plan", help="Build the research plan (plan.json) for a run.")
    pl.add_argument("run", help="Run folder path.")
    pl.add_argument("--sector", help='Industry of the company, e.g. "Pharma", "Medtech".')

    ev = sub.add_parser("evidence", help="Count searches and fetches, record evidence.")
    evs = ev.add_subparsers(dest="action", metavar="<action>", required=True)
    es = evs.add_parser("search", help="Record a web search before running it (counts).")
    es.add_argument("run")
    es.add_argument("task", help="Plan task id (S01…), or 'new' for a follow-up search.")
    es.add_argument("--query", help="Search text (required for 'new').")
    es.add_argument("--scope", help="Scope of a follow-up search (required for 'new').")
    ef = evs.add_parser("fetch", help="Record a page fetch before running it (counts).")
    ef.add_argument("run")
    ef.add_argument("url")
    ef.add_argument("--task", help="Task the page belongs to.")
    ea = evs.add_parser("add", help="Store evidence items (JSON object or list).")
    ea.add_argument("run")
    ea.add_argument("--file", default="-", help="JSON file ('-' = stdin, the default).")
    eu = evs.add_parser("unreachable", help="Record a page that could not be read.")
    eu.add_argument("run")
    eu.add_argument("url")
    eu.add_argument("reason")
    eu.add_argument("--task")
    est = evs.add_parser("status", help="Searches and fetches used, evidence per scope.")
    est.add_argument("run")

    dt = sub.add_parser("dates", help="Set the publication date of every evidence record.")
    dt.add_argument("run")
    dt.add_argument(
        "--fetch",
        action="store_true",
        help="Read each page with plain HTTP to find its date metadata (no API, not counted).",
    )
    dt.add_argument("--max", type=int, default=60, help="Most pages to read (default 60).")

    vf = sub.add_parser("verify", help="Check every claim against its cited excerpts.")
    vf.add_argument("run")
    vf.add_argument(
        "--apply",
        action="store_true",
        help="Apply verdicts.json: remove failed and unsupported claims, mark as verified.",
    )

    rk = sub.add_parser(
        "rank", help="Order sources best first, merge duplicate events, flag single voices."
    )
    rk.add_argument("run")

    sc = sub.add_parser("score", help="Set HOCH / MITTEL / TIEF for every signal, with reasons.")
    sc.add_argument("run")
    sc.add_argument("--rules", help="Scoring rules file (default: config, else built-in).")

    rg = sub.add_parser(
        "region", help="Distances to the target region, Plan B employers, key insight."
    )
    rg.add_argument("run")

    sm = sub.add_parser("summary", help="Counters and the Top 5 job opportunity leads.")
    sm.add_argument("run")

    tb = sub.add_parser("table", help="Check table.json and build the opportunity table.")
    tb.add_argument("run")

    rr = sub.add_parser("register", help="Number the sources and build the Quelle: lines.")
    rr.add_argument("run")

    rd = sub.add_parser("render", help="Render the briefing as PDF and HTML.")
    rd.add_argument("run")
    rd.add_argument("--no-pdf", action="store_true", help="Write the HTML only.")

    add = sub.add_parser("add", help="Add a company to the watchlist.")
    add.add_argument("company")
    add.add_argument(
        "--subsidiary", action="append", default=[], help="A subsidiary to search too (repeatable)."
    )
    add.add_argument(
        "--alias", action="append", default=[], help="Another name of the company (repeatable)."
    )
    st = sub.add_parser("status", help="Show which steps of a run are done and what is next.")
    st.add_argument("run")

    lr = sub.add_parser("list-runs", help="List past runs and write runs/index.html.")
    lr.add_argument("--runs-dir", help="Where run folders are (default: ./runs).")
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
    )
    print(f"OK job-ad: source [0] = {source.publisher}: {source.title} ({source.date_label()})")
    print(f"  retrieved: {ad.retrieved_at:%d.%m.%Y}")
    if ad.url:
        print(f"  url: {ad.url}")
    print(f"  region: {target['name']} ({target['origin']}, {target['radius_km']} km)")
    for field, value in filled.items():
        print(f"  intent.{field} taken from the ad: {value}")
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


def cmd_plan(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        cfg = load_config()
    except (RunError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    intent = _load_intent(run)
    if intent is None:
        return EXIT_ERROR
    if not (run / TARGET_FILE).exists():
        print("ERROR target.json is missing; run `bizintel check job-ad` first")
        return EXIT_ERROR
    target = json.loads((run / TARGET_FILE).read_text(encoding="utf-8"))
    job_ad = (
        json.loads((run / JOB_AD_FILE).read_text("utf-8")) if (run / JOB_AD_FILE).exists() else None
    )

    extras: list[ExtraTask] = []
    extra_path = run / EXTRA_FILE
    if extra_path.exists():
        try:
            raw = json.loads(extra_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"ERROR {EXTRA_FILE} is not valid JSON: {e.msg} (line {e.lineno})")
            return EXIT_ERROR
        if not isinstance(raw, list) or len(raw) > MAX_EXTRA:
            print(f"ERROR {EXTRA_FILE} must be a list of at most {MAX_EXTRA} searches")
            return EXIT_ERROR
        try:
            extras = TypeAdapter(list[ExtraTask]).validate_python(raw)
        except ValidationError as e:
            _print_validation("plan_extra", e)
            return EXIT_ERROR

    company = intent.get("company") or ""
    names: list[str] = []
    for name in (company, (job_ad or {}).get("company")):
        watch = cfg.find_watch(name) if name else None
        if watch:
            names = watch.names()
            break
    previous = previous_finished_run(run, company) if company else None
    try:
        plan = build_plan(
            intent=intent,
            job_ad=job_ad,
            target=target,
            names=names,
            sector=args.sector,
            limits={"searches": cfg.max_searches_per_run, "fetches": cfg.max_fetches_per_run},
            today=now_date(),
            previous_run=previous,
            extras=extras,
        )
    except PlanError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    write_json(run / PLAN_FILE, plan)
    planned = plan["planned"]
    log_event(
        run,
        "plan",
        "ok",
        searches=planned["searches"],
        fetches=planned["fetches"],
        window=plan["window"]["kind"],
        extras=len(extras),
        dropped=plan["dropped"],
    )
    scopes = sorted({t["scope"] for t in plan["tasks"]})
    w = plan["window"]
    print(
        f"OK plan: {planned['searches']} searches, {planned['fetches']} page fetches "
        f"(limits {plan['limits']['searches']}/{plan['limits']['fetches']}; the rest is reserve)"
    )
    print(f"  window: {w['since']} to {w['until']} ({w['kind'].replace('_', ' ')})")
    print(f"  languages: {', '.join(plan['languages'])}; names: {', '.join(plan['names'])}")
    print(f"  covers: {', '.join(scopes)}")
    if plan["dropped"]:
        print(f"  {plan['dropped']} lower-priority searches left out to stay within the limit")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_evidence(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        if args.action == "search":
            task, query, n, limit = record_search(run, args.task, args.query, args.scope)
            print(f"OK search {task} ({n}/{limit} used): {query}")
        elif args.action == "fetch":
            n, limit = record_fetch(run, args.url, args.task)
            print(f"OK fetch ({n}/{limit} used): {args.url}")
        elif args.action == "unreachable":
            record_unreachable(run, args.url, args.reason, args.task)
            print(f"OK unreachable recorded: {args.url} ({args.reason})")
        elif args.action == "add":
            return _evidence_add(run, args.file)
        else:
            st = collect_status(run)
            print(
                f"OK status: searches {st['searches']}, fetches {st['fetches']}, "
                f"evidence {st['evidence']}"
            )
            print("  per scope: " + ", ".join(f"{k} {v}" for k, v in st["per_scope"].items()))
            print(f"  open tasks: {', '.join(st['open_tasks']) or 'none'}")
            if st["follow_ups"]:
                print(f"  follow-up searches: {', '.join(st['follow_ups'])}")
            for u in st["unreachable"]:
                print(f"  unreachable: {u['url']} ({u['reason']})")
    except LimitReached as e:
        print(f"LIMIT {e}. Stop collecting; go on with the evidence you have.")
        return EXIT_LIMIT
    except (RunError, CollectError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    return EXIT_OK


def _evidence_add(run: Path, file: str) -> int:
    try:
        raw = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
        data = json.loads(raw)
    except OSError as e:
        print(f"ERROR cannot read {file}: {e}")
        return EXIT_ERROR
    except json.JSONDecodeError as e:
        print(f"ERROR evidence is not valid JSON: {e.msg} (line {e.lineno})")
        return EXIT_ERROR
    items = data if isinstance(data, list) else [data]
    try:
        added, dupes, notes = add_items(run, items, now_date())
    except ValidationError as e:
        _print_validation("evidence", e)
        log_event(run, "evidence-add", "invalid", errors=len(e.errors()))
        return EXIT_ERROR
    log_event(run, "evidence-add", "ok", added=[e.id for e in added], duplicates=dupes)
    ids = ", ".join(f"{e.id} ({e.publisher}, {e.published_date or 'no date'})" for e in added)
    print(f"OK evidence: {len(added)} added{': ' + ids if ids else ''}; {dupes} already stored")
    for note in notes:
        print(f"NOTE {note}")
    return EXIT_OK


def cmd_dates(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    try:
        items = load_evidence(run)
    except ValidationError as e:
        _print_validation("evidence", e)
        return EXIT_ERROR
    if not items:
        print("ERROR no evidence yet; collect it first (bizintel evidence add)")
        return EXIT_ERROR

    updated, methods, read, failed = [], {}, 0, []
    for ev in items:
        html = None
        if args.fetch and ev.date_method != "metadata" and read < args.max:
            read += 1
            try:
                _, html = fetch_html(ev.url, timeout=10)
            except (OSError, ValueError) as e:
                failed.append(ev.id)
                log_event(run, "dates", "page-not-read", id=ev.id, url=ev.url, reason=str(e))
        seen = ev.published_date_seen
        if html is None and ev.date_method in ("metadata", "text"):
            updated.append(ev)  # found earlier from the page; keep it
            methods[ev.date_method] = methods.get(ev.date_method, 0) + 1
            continue
        found, method, note = decide(ev.url, html, seen, ev.retrieved_at)
        updated.append(
            ev.model_copy(
                update={
                    "published_date": found,
                    "date_method": method,
                    "date_note": note,
                }
            )
        )
        key = method or "none"
        methods[key] = methods.get(key, 0) + 1

    save_evidence(run, updated)
    log_event(run, "dates", "ok", methods=methods, pages_read=read, not_read=len(failed))
    order = ["metadata", "url", "text", "seen", "none"]
    summary = ", ".join(f"{k} {methods[k]}" for k in order if k in methods)
    print(f"OK dates: {len(updated)} sources ({summary})")
    if args.fetch:
        print(f"  pages read: {read - len(failed)}, could not read: {len(failed)}")
    for ev in updated:
        if ev.date_note:
            print(f"NOTE {ev.id}: {ev.date_note}")
    undated = [ev for ev in updated if ev.published_date is None]
    for ev in undated:
        print(f"  {ev.id} has no publication date; shown as retrieved {ev.retrieved_at:%d.%m.%Y}")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_check_signals(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        evidence = load_evidence(run)
    except (RunError, CollectError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    path = run / SIGNALS_FILE
    if not path.exists():
        print(f"ERROR {path} is missing; write it first (schema in SKILL.md)")
        return EXIT_ERROR
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR signals.json is not valid JSON: {e.msg} (line {e.lineno})")
        log_event(run, "check-signals", "invalid", problems=1)
        return EXIT_ERROR

    since = date.fromisoformat(plan["window"]["since"])
    signals, problems, broken = check_signals(data, {e.id for e in evidence}, since, now_date())
    urls = {e.id: e.url for e in evidence}
    seen_before = seen.already_reported(
        plan["company"], [s.model_dump(mode="json") for s in signals], urls, run.name
    )
    if seen_before:  # reported in an earlier briefing: left out, whatever else is wrong with it
        signals = [s for s in signals if s.id not in seen_before]
        problems = [p for p in problems if p.signal.split(" ")[0] not in seen_before]
        for sid, info in seen_before.items():
            when = format_date_ch(date.fromisoformat(info["reported_on"]))
            print(f"SEEN {sid}: already reported on {when} ({info['why']}, run {info['run']})")
    earlier = [
        e for e in read_log(run) if e["step"] == "check-signals" and e["status"] == "invalid"
    ]

    if problems and not earlier:
        for p in problems:
            print(f"ERROR {p.line()}")
        log_event(run, "check-signals", "invalid", problems=len(problems))
        print("Fix these in signals.json and check again; what is still invalid then is dropped.")
        return EXIT_ERROR

    dropped: list[dict[str, str]] = []
    if problems:
        if not isinstance(data, dict) or not isinstance(data.get("signals"), list):
            for p in problems:
                print(f"ERROR {p.line()}")
            return EXIT_ERROR
        signals, dropped = drop_invalid(signals, problems, broken)
        for d in dropped:
            log_event(run, "check-signals", "dropped", what=d["what"], reason=d["reason"])
            print(f"DROPPED {d['what']}: {d['reason']}")

    write_json(path, {"signals": [s.model_dump(mode="json") for s in signals]})
    counts: dict[str, int] = {}
    for s in signals:
        counts[s.category.value] = counts.get(s.category.value, 0) + 1
    for sid, info in seen_before.items():
        log_event(
            run,
            "check-signals",
            "seen",
            signal=sid,
            reported_in=info["run"],
            reported_on=info["reported_on"],
            why=info["why"],
        )
    log_event(
        run,
        "check-signals",
        "ok",
        signals=len(signals),
        dropped=len(dropped),
        seen=len(seen_before),
    )
    print(
        f"OK signals: {len(signals)} ({', '.join(f'{k} {v}' for k, v in counts.items()) or 'none'})"
    )
    if not signals and seen_before:
        print(
            f"NOTE no new signals: all {len(seen_before)} were reported in an earlier briefing. "
            "Nothing to report; the run ends here."
        )
    elif not signals:
        print("WARNING no signal left; the report will only have the job ad and context")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        evidence = load_evidence(run)
    except (RunError, CollectError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    path = run / SIGNALS_FILE
    checked = [e for e in read_log(run) if e["step"] == "check-signals" and e["status"] == "ok"]
    if not path.exists() or not checked:
        print("ERROR run `bizintel check signals` first")
        return EXIT_ERROR
    data = json.loads(path.read_text(encoding="utf-8"))
    signals = data["signals"]
    if args.apply:
        return _verify_apply(run, data, signals)

    results = verify_signals(signals, evidence, known_words_for(plan))
    write_json(
        run / VERIFICATION_FILE,
        {
            "signals_hash": signals_hash(signals),
            "results": [r.model_dump() for r in results],
        },
    )
    counts = {s: sum(r.status == s for r in results) for s in ("pass", "fail", "read")}
    log_event(run, "verify", "checked", **counts)
    print(
        f"OK verify: {len(results)} claims: {counts['pass']} pass, {counts['fail']} fail, "
        f"{counts['read']} to read"
    )
    for r in results:
        if r.status == "fail":
            print(f"FAIL {r.claim}: {'; '.join(r.reasons)}")
    for r in results:
        if r.status == "read":
            print(f"READ {r.claim} [{', '.join(r.evidence)}]: {r.text}")
    if counts["read"]:
        print(f"  next: write {VERDICTS_FILE} for the READ claims, then run verify --apply")
    else:
        print("  next: run verify --apply")
    print(f"RUN {run}")
    return EXIT_OK


def _verify_apply(run: Path, data: dict, signals: list[dict]) -> int:
    vpath = run / VERIFICATION_FILE
    if not vpath.exists():
        print("ERROR run `bizintel verify` first")
        return EXIT_ERROR
    verification = json.loads(vpath.read_text(encoding="utf-8"))
    if verification["signals_hash"] != signals_hash(signals):
        print("ERROR signals.json changed after `bizintel verify`; run verify again")
        return EXIT_ERROR
    results = [ClaimResult.model_validate(r) for r in verification["results"]]
    verdicts: list[Verdict] = []
    dpath = run / VERDICTS_FILE
    if dpath.exists():
        try:
            verdicts = TypeAdapter(list[Verdict]).validate_json(dpath.read_text("utf-8"))
        except ValidationError as e:
            _print_validation("verdicts", e)
            return EXIT_ERROR
    known = {r.claim for r in results}
    unknown = [v.claim for v in verdicts if v.claim not in known]
    if unknown:
        print(f"ERROR verdicts for claims that don't exist: {', '.join(unknown)}")
        return EXIT_ERROR
    kept, removed, missing = apply_verdicts(signals, results, verdicts)
    if missing:
        print(f"ERROR no verdict yet for: {', '.join(missing)}")
        return EXIT_ERROR
    for r in removed:
        log_event(run, "verify", "removed", claim=r["claim"], reason=r["reason"], text=r["text"])
        print(f"REMOVED {r['claim']}: {r['reason']}")
    write_json(
        run / SIGNALS_FILE,
        {
            "verified": {
                "date": now_date().isoformat(),
                "hash": signals_hash(kept),
                "claims_checked": len(results),
                "claims_removed": len(removed),
            },
            "signals": kept,
        },
    )
    n_claims = sum(len(s["facts"]) + 1 for s in kept)
    log_event(run, "verify", "ok", signals=len(kept), claims=n_claims, removed=len(removed))
    print(f"OK verified: {len(kept)} signals with {n_claims} claims; {len(removed)} removed")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_rank(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        evidence = load_evidence(run)
    except (RunError, CollectError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    path = run / SIGNALS_FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    verified = data.get("verified")
    if not verified:
        print("ERROR signals are not verified; run `bizintel verify --apply` first")
        return EXIT_ERROR
    if verified.get("hash") != signals_hash(data["signals"]):
        print("ERROR signals.json changed after verification; run check, verify and --apply again")
        return EXIT_ERROR
    ranked, merges, trimmed = rank_signals(data["signals"], evidence, known_words_for(plan))
    for m in merges:
        log_event(run, "rank", "merged", into=m["into"], merged=m["merged"], reason=m["reason"])
        print(f"MERGED {', '.join(m['merged'])} into {m['into']}: {m['reason']}")
    for t in trimmed:
        log_event(run, "rank", "trimmed", signal=t["signal"], source=t["from"], text=t["text"])
        print(f"TRIMMED {t['signal']} (fact from {t['from']}, more than 3 facts): {t['text']}")
    voices = sum(
        c.get("single_voice", False) for s in ranked for c in [*s["facts"], s["job_implication"]]
    )
    write_json(
        path,
        {
            "verified": {**verified, "hash": signals_hash(ranked)},
            "ranked": {
                "date": now_date().isoformat(),
                "merged": sum(len(m["merged"]) for m in merges),
                "single_voice_claims": voices,
            },
            "signals": ranked,
        },
    )
    log_event(run, "rank", "ok", signals=len(ranked), merged=len(merges), single_voice=voices)
    print(
        f"OK ranked: {len(ranked)} signals; {sum(len(m['merged']) for m in merges)} merged; "
        f"{voices} single-voice claims"
    )
    print(f"RUN {run}")
    return EXIT_OK


def cmd_score(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        rules_path = args.rules or load_config().scoring_rules
        rules = load_rules(rules_path)
    except (RunError, CollectError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    except OSError as e:
        print(f"ERROR cannot read the scoring rules: {e}")
        return EXIT_ERROR
    except (ValidationError, ValueError) as e:
        print(f"ERROR the scoring rules are invalid: {e}")
        return EXIT_ERROR
    path = run / SIGNALS_FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not data.get("ranked"):
        print("ERROR signals are not ranked; run `bizintel rank` first")
        return EXIT_ERROR
    if data["verified"].get("hash") != signals_hash(data["signals"]):
        print("ERROR signals.json changed after verification; run check, verify and --apply again")
        return EXIT_ERROR
    focus = plan.get("function_focus") or []
    target = resolve_target(plan.get("region") or {"name": "", "radius_km": 10})
    region = target.get("name") or ""
    scored = score_signals(data["signals"], focus, region, now_date(), rules, target)
    counts = {p: sum(s["priority"] == p for s in scored) for p in ("HOCH", "MITTEL", "TIEF")}
    for s in scored:
        print(f"{s['priority']:<6} {s['id']} {s['headline']}: {'; '.join(s['score']['reasons'])}")
        log_event(run, "score", "signal", signal=s["id"], priority=s["priority"])
    write_json(
        path,
        {
            **{k: v for k, v in data.items() if k != "signals"},
            "verified": {**data["verified"], "hash": signals_hash(scored)},
            "scored": {
                "date": now_date().isoformat(),
                "rules": str(rules_path) if rules_path else "built-in",
                **counts,
            },
            "signals": scored,
        },
    )
    log_event(run, "score", "ok", **counts)
    print(
        f"OK scored: {len(scored)} signals: {counts['HOCH']} HOCH, {counts['MITTEL']} MITTEL, "
        f"{counts['TIEF']} TIEF"
    )
    print(f"RUN {run}")
    return EXIT_OK


def cmd_region(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        evidence = load_evidence(run)
        cfg = load_config()
        rules = load_rules(cfg.scoring_rules)
    except (RunError, CollectError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    except (OSError, ValidationError, ValueError) as e:
        print(f"ERROR the scoring rules cannot be used: {e}")
        return EXIT_ERROR
    path = run / SIGNALS_FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not data.get("scored"):
        print("ERROR signals are not scored; run `bizintel score` first")
        return EXIT_ERROR
    target = resolve_target(plan.get("region") or {"name": "", "radius_km": 10})
    if target.get("lat") is None:
        print(f"WARNING no coordinates for '{target.get('name')}'; distances can't be measured")

    spath = run / SITES_FILE
    sites_in = SitesIn()
    if spath.exists():
        try:
            sites_in = SitesIn.model_validate_json(spath.read_text(encoding="utf-8"))
        except ValidationError as e:
            _print_validation("sites", e)
            return EXIT_ERROR
        problems = unknown_ids(sites_in, {e.id for e in evidence})
        if problems:
            for p in problems:
                print(f"ERROR {p}")
            return EXIT_ERROR
    else:
        print(f"NOTE no {SITES_FILE}: the key insight uses the signals only")

    company = plan.get("company") or (plan.get("names") or ["?"])[0]
    sites, plan_b, dropped = check_sites(
        sites_in,
        evidence,
        target,
        plan.get("names") or [company],
        lambda name: cfg.find_watch(name) is not None,
    )
    places = signal_places(
        data["signals"], target, lambda p: find_terms(p, rules.location.remote_markers)
    )
    insight = key_insight(company, target, sites, data["signals"], places)
    for d in dropped:
        log_event(run, "region", "dropped", what=d["what"], reason=d["reason"])
        print(f"DROPPED {d['what']}: {d['reason']}")
    unknown = sorted({s["place"] for s in sites if not s["known"]})
    unknown += sorted(
        {
            p["place"]
            for p in places
            if not p["known"] and classify_place(p["place"], rules.location)[0] == "unknown"
        }
    )
    for place in dict.fromkeys(unknown):
        print(f"NOTE no distance for '{place}' (not in the place list)")
    for s in sites:
        where = f"approx. {s['approx_km']} km" if "approx_km" in s else "distance unknown"
        inside = " (in the radius)" if s.get("within_radius") else ""
        print(f"SITE {s['name']}, {s['place']}: {where}{inside}")
    for b in plan_b:
        print(f"PLANB {b['company']}, {b['place']}: approx. {b['approx_km']} km; {b['hint']['en']}")
    write_json(
        run / REGION_FILE,
        {
            "target": target,
            "distances_approximate": True,
            "sites": sites,
            "plan_b": plan_b,
            "signal_places": places,
            "dropped": dropped,
            "unknown_places": list(dict.fromkeys(unknown)),
            "key_insight": insight,
        },
    )
    log_event(
        run,
        "region",
        "ok",
        sites=len(sites),
        plan_b=len(plan_b),
        dropped=len(dropped),
        insight=len(insight["en"]),
    )
    print(
        f"OK region: {len(sites)} sites, {len(plan_b)} Plan B employers, "
        f"{len(insight['en'])} key-insight sentences"
    )
    for claim in insight["en"]:
        print(f"  {claim['text']} [{', '.join(claim['evidence'])}]")
    print(f"RUN {run}")
    return EXIT_OK


def _scored(run: Path) -> dict | None:
    path = run / SIGNALS_FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not data.get("scored"):
        print("ERROR signals are not scored; run `bizintel score` first")
        return None
    return data


def _region(run: Path) -> dict | None:
    path = run / REGION_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def cmd_summary(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        rules = load_rules(load_config().scoring_rules)
    except (RunError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    except (OSError, ValidationError, ValueError) as e:
        print(f"ERROR the scoring rules cannot be used: {e}")
        return EXIT_ERROR
    data = _scored(run)
    if data is None:
        return EXIT_ERROR
    region = _region(run)
    if region is None:
        print(f"NOTE no {REGION_FILE}: run `bizintel region` first for the Plan B lead")
    summary = summarize(data["signals"], region, rules)
    write_json(run / SUMMARY_FILE, summary)
    c = summary["counters"]
    log_event(run, "summary", "ok", leads=len(summary["leads"]), **c)
    print(
        f"OK summary: {c['HOCH']} HOCH, {c['MITTEL']} MITTEL, {c['TIEF']} TIEF, {c['total']} total"
    )
    for lead in summary["leads"]:
        points = f" ({lead['points']} points)" if "points" in lead else ""
        print(f"LEAD {lead['rank']}. {lead['lead']}: {lead['headline']}{points}")
    print(f"  next: write {NARRATIVE_FILE}, then run `bizintel check narrative`")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_check_narrative(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        plan = load_plan(run)
        evidence = load_evidence(run)
    except (RunError, CollectError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    data = _scored(run)
    if data is None:
        return EXIT_ERROR
    spath, npath = run / SUMMARY_FILE, run / NARRATIVE_FILE
    if not spath.exists():
        print("ERROR run `bizintel summary` first")
        return EXIT_ERROR
    if not npath.exists():
        print(f"ERROR {NARRATIVE_FILE} is missing")
        return EXIT_ERROR
    raw = npath.read_text(encoding="utf-8")
    try:
        nar = NarrativeIn.model_validate_json(raw)
    except ValidationError as e:
        _print_validation("narrative", e)
        log_event(run, "check-narrative", "invalid", problems=len(e.errors()))
        return EXIT_ERROR
    summary = json.loads(spath.read_text(encoding="utf-8"))
    signals = data["signals"]
    table = claim_table(nar, signals, _region(run))
    problems = structure_problems(nar, table, summary, {e.id for e in evidence})
    if problems:
        for p in problems:
            print(f"ERROR {p}")
        log_event(run, "check-narrative", "invalid", problems=len(problems))
        return EXIT_ERROR

    results = check_items(nar, table, evidence, known_words_for(plan))
    failed = [r for r in results if r.status == "fail"]
    for r in failed:
        print(f"FAIL {r.claim}: {'; '.join(r.reasons)}")
    if failed and not args.drop:
        log_event(run, "check-narrative", "invalid", problems=len(failed))
        print("  fix these sentences (or run again with --drop to remove them)")
        return EXIT_ERROR

    verdicts: list[Verdict] = []
    vpath = run / NARRATIVE_VERDICTS_FILE
    if vpath.exists():
        if vpath.stat().st_mtime < npath.stat().st_mtime:
            print(f"NOTE {NARRATIVE_VERDICTS_FILE} is older than {NARRATIVE_FILE}; not used")
        else:
            try:
                verdicts = TypeAdapter(list[Verdict]).validate_json(vpath.read_text("utf-8"))
            except ValidationError as e:
                _print_validation("narrative_verdicts", e)
                return EXIT_ERROR
    doc, removed, missing = build_checked(
        nar, table, results, verdicts, summary, signals, narrative_hash(raw), now_date()
    )
    if missing:
        cites = sentence_claims(nar)
        for r in results:
            if r.claim in missing:
                via = f" ({', '.join(cites[r.claim])})" if r.claim in cites else ""
                print(f"READ {r.claim}{via} [{', '.join(r.evidence)}]: {r.text}")
        log_event(run, "check-narrative", "pending", to_read=len(missing))
        print(f"PENDING write {NARRATIVE_VERDICTS_FILE} for the READ items, then run again")
        return EXIT_ERROR
    for r in removed:
        log_event(
            run, "check-narrative", "removed", item=r["item"], reason=r["reason"], text=r["text"]
        )
        print(f"REMOVED {r['item']}: {r['reason']}")
    write_json(run / NARRATIVE_CHECKED_FILE, doc)
    n = sum(
        len(b["sentences"])
        for b in [doc["key_insight"], doc["industry_mood"], *doc["leads"], *doc["trends"]]
    )
    log_event(run, "check-narrative", "ok", sentences=n, removed=len(removed))
    print(f"OK narrative: {n} sentences, each with claims and sources; {len(removed)} removed")
    for lead in doc["leads"]:
        if lead["fallback"]:
            print(f"NOTE lead {lead['lead']} uses its verified claims as text")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_table(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        evidence = load_evidence(run)
        lang = load_config().language
    except (RunError, CollectError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    data = _scored(run)
    if data is None:
        return EXIT_ERROR
    path = run / TABLE_FILE
    if not path.exists():
        print(f"ERROR {TABLE_FILE} is missing")
        return EXIT_ERROR
    try:
        table = TableIn.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as e:
        _print_validation("table", e)
        log_event(run, "table", "invalid", problems=len(e.errors()))
        return EXIT_ERROR
    ad_path = run / "job_ad.json"
    ad_url = json.loads(ad_path.read_text("utf-8")).get("url") if ad_path.exists() else None
    doc, problems, dropped = check_table(
        table, data["signals"], _region(run), evidence, [ad_url] if ad_url else [], lang
    )
    for d in dropped:
        log_event(run, "table", "dropped", what=d["what"], reason=d["reason"])
        print(f"DROPPED {d['what']}: {d['reason']}")
    if doc is None:
        for p in problems:
            print(f"ERROR {p}")
        log_event(run, "table", "invalid", problems=len(problems))
        return EXIT_ERROR
    write_json(run / TABLE_CHECKED_FILE, doc)
    for r in doc["rows"]:
        print(
            f"ROW {r['rank']}. {r['priority']} {r['company']} · {r['label']} · "
            f"{', '.join(r['roles'])} · {r['window']} · {r['action']}"
        )
    log_event(run, "table", "ok", rows=len(doc["rows"]), dropped=len(dropped))
    print(f"OK table: {len(doc['rows'])} rows; sources {', '.join(doc['sources'])}")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_register(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        evidence = load_evidence(run)
        lang = load_config().language
    except (RunError, CollectError, ConfigError) as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    data = _scored(run)
    if data is None:
        return EXIT_ERROR
    missing = [f for f in (NARRATIVE_CHECKED_FILE, TABLE_CHECKED_FILE) if not (run / f).exists()]
    if missing:
        print(f"ERROR missing {', '.join(missing)}; run `check narrative` and `table` first")
        return EXIT_ERROR
    narrative = json.loads((run / NARRATIVE_CHECKED_FILE).read_text(encoding="utf-8"))
    table = json.loads((run / TABLE_CHECKED_FILE).read_text(encoding="utf-8"))
    if narrative.get("language") != lang:
        print(
            f"WARNING narrative is in '{narrative.get('language')}', the report in '{lang}' "
            "(language in the config)"
        )
    blocks = report_blocks(narrative, data["signals"], table)
    register, problems = build_register(blocks, evidence, lang)
    if register is None:
        for p in problems:
            print(f"ERROR {p}")
        log_event(run, "register", "invalid", problems=len(problems))
        return EXIT_ERROR
    problems = register_problems(register, blocks)
    if problems:  # cannot happen by construction; kept as a guard
        for p in problems:
            print(f"ERROR {p}")
        return EXIT_ERROR
    write_json(run / REGISTER_FILE, register)
    unused = len(evidence) - len(register["entries"])
    log_event(run, "register", "ok", sources=len(register["entries"]), not_cited=unused)
    print(
        f"OK register: {len(register['entries'])} sources numbered; "
        f"{unused} collected sources are not cited and stay out"
    )
    print(f"RUN {run}")
    return EXIT_OK


def cmd_add(args: argparse.Namespace) -> int:
    name = " ".join(args.company.split())
    if not name:
        print("ERROR give a company name")
        return EXIT_ERROR
    try:
        cfg = load_config()
        known = cfg.find_watch(name)
        if known:
            print(f"NOTE {name} is already on the watchlist (as {known.company})")
            return EXIT_OK
        entry = WatchlistEntry(company=name, subsidiaries=args.subsidiary, aliases=args.alias)
        updated = cfg.model_copy(update={"watchlist": [*cfg.watchlist, entry]})
        Config.model_validate(updated.model_dump())  # the same rules as a hand-edited file
        path = save_config(updated)
    except ConfigError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    except ValidationError as e:
        _print_validation("watchlist", e)
        return EXIT_ERROR
    extra = entry.names()[1:]
    print(f"OK added {name} to the watchlist{' with ' + ', '.join(extra) if extra else ''}")
    print(f"  watchlist: {', '.join(w.company for w in updated.watchlist)} ({path})")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
    except RunError as e:
        print(f"ERROR {e}")
        return EXIT_ERROR
    rows = pipeline.audit(run)
    for r in rows:
        detail = f" ({r['detail']})" if r["detail"] else ""
        print(f"STEP {r['n']:>2}/{pipeline.SKILL_STEPS} {r['key']:<16} {r['state']}{detail}")
    nxt = pipeline.next_step(rows)
    if nxt:
        print(f"NEXT step {nxt['n']}: {nxt['key']} ({nxt['label']})")
    elif pipeline.nothing_new(rows):
        print("OK no new signals since the last briefing; the run ends without a report")
    else:
        print("OK all steps done")
    print(f"RUN {run}")
    return EXIT_OK


def cmd_list_runs(args: argparse.Namespace) -> int:
    root = runs_dir(args.runs_dir)
    runs = pipeline.list_runs(root)
    for r in runs:
        report = f"; {r['pdf']}" if r["pdf"] else ""
        role = f", {r['role']}" if r["role"] else ""
        print(f"ROW {r['date']} {r['company']}{role}: {r['state']}{report}")
        print(f"  {r['path']}")
    if root.is_dir():
        index = pipeline.write_index(root, datetime.now())
        print(f"OK {len(runs)} runs; overview: {index}")
    else:
        print(f"OK no runs yet ({root} does not exist)")
    return EXIT_OK


def cmd_render(args: argparse.Namespace) -> int:
    try:
        run = require_run(args.run)
        rows = pipeline.audit(run)
        if pipeline.nothing_new(rows):
            raise render.RenderError(
                "no new signals since the last briefing (all were reported before); "
                "nothing to render"
            )
        skipped = pipeline.problems_before(rows, pipeline.RENDER)
        if skipped:
            raise render.RenderError(
                "earlier steps are not done: " + "; ".join(skipped) + " (see `bizintel status`)"
            )
        cfg = load_config()
        inputs = render.load_inputs(run)
        plan = json.loads((run / PLAN_FILE).read_text(encoding="utf-8"))
        evidence = load_evidence(run)
    except (RunError, ConfigError, CollectError, render.RenderError) as e:
        print(f"ERROR {e}")
        if isinstance(e, render.RenderError):
            log_event(run, "render", "refused", reason=str(e))
        return EXIT_ERROR
    except FileNotFoundError:
        print("ERROR plan.json is missing; run `bizintel plan` first")
        return EXIT_ERROR
    today = now_date()
    lang = inputs["register"]["language"]
    facts = run_facts(run, plan, evidence, inputs["register"], inputs["region"])
    methodik = methodik_paragraphs(facts, lang)
    write_json(run / METHODIK_FILE, {"language": lang, "facts": facts, "paragraphs": methodik})
    context = render.build_context(
        inputs,
        plan=plan,
        cfg=cfg.model_dump(mode="json"),
        today=today,
        methodik=methodik,
        left_out=facts["left_out"],
    )
    region = (plan.get("region") or {}).get("name", "")
    name = render.file_name(
        plan.get("sector"), plan["company"], plan.get("function_focus") or [], region, today
    )
    html = render.render_html(context)
    html_path = run / name.replace(".pdf", ".html")
    html_path.write_text(html, encoding="utf-8")
    print(f"OK html: {html_path.name}")
    pdf_path = None
    if not args.no_pdf:
        pdf_path = run / name
        render.write_pdf(html, pdf_path)
        print(f"OK pdf: {pdf_path.name}")
    log_event(
        run,
        "render",
        "ok",
        html=html_path.name,
        pdf=pdf_path.name if pdf_path else None,
        sources=len(inputs["register"]["entries"]),
    )
    reported = [s for s in inputs["signals"]]
    cited = [e["url"] for e in inputs["register"]["entries"] if e.get("url")]
    n_sig, n_src = seen.record(
        plan["company"],
        run.name,
        today.isoformat(),
        reported,
        cited,
        {e.id: e.url for e in evidence},
    )
    print(f"OK seen: {n_sig} signals and {n_src} sources recorded for follow-up runs")
    index = pipeline.write_index(run.parent, datetime.now())
    print(f"OK overview: {index}")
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
        if args.step == "signals":
            return cmd_check_signals(args)
        if args.step == "narrative":
            return cmd_check_narrative(args)
        return cmd_check_intent(args) if args.step == "intent" else cmd_check_job_ad(args)
    if args.command == "evidence":
        return cmd_evidence(args)
    if args.command == "verify":
        return cmd_verify(args)
    if args.command == "register":
        return cmd_register(args)
    if args.command == "render":
        return cmd_render(args)
    if args.command == "table":
        return cmd_table(args)
    if args.command == "summary":
        return cmd_summary(args)
    if args.command == "region":
        return cmd_region(args)
    if args.command == "score":
        return cmd_score(args)
    if args.command == "rank":
        return cmd_rank(args)
    if args.command == "dates":
        return cmd_dates(args)
    if args.command == "plan":
        return cmd_plan(args)
    if args.command == "fetch-ad":
        return cmd_fetch_ad(args)
    if args.command == "add":
        return cmd_add(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "list-runs":
        return cmd_list_runs(args)
    print(f"'{args.command}' is not implemented yet.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
