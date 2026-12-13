"""Methodik section and run metadata (T-18).

The method section describes the run itself, so its values come from files the toolbox wrote:
the run log (searches, page reads, limits, unreachable pages, removed items), `plan.json` (run
type, time window, limits), the evidence store and `register.json` (sources collected, cited,
source hierarchy) and `region.json` (distances). Claude writes none of it.

The facts are stored in `methodik.json` next to the report, so every number can be traced.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bizintel.collect import unreachable, used
from bizintel.evidence import Evidence, SourceType
from bizintel.models import format_date_ch
from bizintel.runs import read_log

METHODIK_FILE = "methodik.json"
SIGNAL_SCOPES = (
    "funding_ma_finance",
    "leadership_hiring",
    "products_expansion",
    "regulatory_market",
)
MAX_NAMES = 3

# Source hierarchy groups, best first (same order as the ranking tiers of T-11).
GROUPS: list[tuple[str, tuple[SourceType, ...]]] = [
    ("company", (SourceType.PRESS_RELEASE, SourceType.AD_HOC, SourceType.COMPANY_PAGE)),
    ("register", (SourceType.COMMERCIAL_REGISTER,)),
    ("trade", (SourceType.TRADE_MEDIA,)),
    ("business", (SourceType.BUSINESS_MEDIA,)),
    ("jobs", (SourceType.JOB_PORTAL, SourceType.OTHER)),
    ("reviews", (SourceType.REVIEW_SITE,)),
]
# Groups that share a level in the hierarchy ("A und B > C").
LEVEL = {"company": 1, "register": 1, "trade": 2, "business": 2, "jobs": 3, "reviews": 4}

LABEL = {
    "de": {
        "company": "Unternehmensquellen",
        "register": "Handelsregister",
        "trade": "Fachmedien",
        "business": "Wirtschaftsmedien",
        "jobs": "Stellenportale und weitere Quellen",
        "reviews": "Bewertungsportale",
    },
    "en": {
        "company": "company sources",
        "register": "commercial register",
        "trade": "trade media",
        "business": "business media",
        "jobs": "job portals and other sources",
        "reviews": "review sites",
    },
}


def _day(ts: str) -> date:
    return datetime.fromisoformat(ts).date()


def _host(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def hierarchy(cited: list[Evidence]) -> list[dict[str, Any]]:
    """Cited sources by group, best first, with up to three publishers each (most cited first)."""
    out = []
    for key, types in GROUPS:
        counts: dict[str, int] = {}
        for ev in cited:
            if ev.source_type in types:
                counts[ev.publisher] = counts.get(ev.publisher, 0) + 1
        if counts:
            names = sorted(counts, key=lambda p: (-counts[p], p))
            out.append({"group": key, "sources": sum(counts.values()), "publishers": names})
    return out


def run_facts(
    run: Path,
    plan: dict[str, Any],
    evidence: list[Evidence],
    register: dict[str, Any],
    region: dict[str, Any] | None,
) -> dict[str, Any]:
    log = read_log(run)
    work = [e for e in log if e["step"] in ("evidence-search", "evidence-fetch", "fetch-ad")]
    days = sorted({_day(e["ts"]) for e in work})
    count = used(run)
    scopes = {e.get("scope") for e in log if e["step"] == "evidence-search" and e["status"] == "ok"}
    by_id = {ev.id: ev for ev in evidence}
    cited = [by_id[e["id"]] for e in register["entries"] if e["id"] in by_id]
    sites = [*(region or {}).get("sites", []), *(region or {}).get("plan_b", [])]
    window = plan.get("window") or {}
    removed = {
        "claims": sum(1 for e in log if e["step"] == "verify" and e["status"] == "removed"),
        "signals": sum(1 for e in log if e["step"] == "check-signals" and e["status"] == "dropped"),
        "narrative": sum(
            1 for e in log if e["step"] == "check-narrative" and e["status"] == "removed"
        ),
    }
    merged = sum(e.get("merged", 0) for e in log if e["step"] == "rank" and e["status"] == "ok")
    checked = [e for e in log if e["step"] == "check-signals" and e["status"] == "ok"]
    left_out = checked[-1].get("seen", 0) if checked else 0
    voices = sum(
        e.get("single_voice", 0) for e in log if e["step"] == "rank" and e["status"] == "ok"
    )
    return {
        "scan_from": days[0].isoformat() if days else None,
        "scan_to": days[-1].isoformat() if days else None,
        "searches": count["searches"],
        "fetches": count["fetches"],
        "limits": plan.get("limits") or {},
        "limit_reached": sorted({e["step"].split("-")[1] for e in log if e["status"] == "limit"}),
        "signal_scopes": sum(1 for s in SIGNAL_SCOPES if s in scopes),
        "industry_scan": "industry" in scopes,
        "region_scan": "region" in scopes,
        "collected": len(evidence),
        "cited": len(register["entries"]),
        "hierarchy": hierarchy(cited),
        "unreachable": [
            {"host": _host(u["url"]), "url": u["url"], "reason": u["reason"]}
            for u in unreachable(run)
        ],
        "run_type": window.get("kind", "first_run"),
        "window": {"since": window.get("since"), "until": window.get("until")},
        "removed": removed,
        "merged": merged,
        "left_out": left_out,
        "single_voice": voices,
        "distances": any(s.get("distance_km") is not None for s in sites),
    }


# --------------------------------------------------------------------------- text

WORDS: dict[str, dict[str, Any]] = {
    "de": {
        "search": ("Websuche", "Websuchen"),
        "fetch": ("Seitenabruf", "Seitenabrufe"),
        "cover": "über {n} Signalkategorien",
        "four": "alle vier",
        "scans": {
            ("industry",): " plus Branchenscan",
            ("region",): " plus Regionalscan",
            ("industry", "region"): " plus Branchen- und Regionalscan",
        },
        "merged": (
            "doppelt gemeldetes Ereignis wurde",
            "doppelt gemeldete Ereignisse wurden",
        ),
    },
    "en": {
        "search": ("web search", "web searches"),
        "fetch": ("page read", "page reads"),
        "cover": "across {n} signal categories",
        "four": "all four",
        "scans": {
            ("industry",): " plus the industry scan",
            ("region",): " plus the region scan",
            ("industry", "region"): " plus the industry and region scans",
        },
        "merged": ("event reported twice was", "events reported twice were"),
    },
}


def _d(iso: str | None) -> str:
    return format_date_ch(date.fromisoformat(iso)) if iso else ""


def _join(items: list[str], word: str) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {word} " + items[-1]


def _hierarchy_text(groups: list[dict[str, Any]], lang: str) -> str:
    word = "und" if lang == "de" else "and"
    levels: dict[int, list[str]] = {}
    for g in groups:
        names = ", ".join(g["publishers"][:MAX_NAMES])
        levels.setdefault(LEVEL[g["group"]], []).append(f"{LABEL[lang][g['group']]} ({names})")
    return " > ".join(_join(parts, word) for _, parts in sorted(levels.items()))


def _fmt(n: int) -> str:
    return f"{n:,}".replace(",", "'")


def _number(n: int, one: str, many: str) -> str:
    return f"{_fmt(n)} {one if n == 1 else many}"


def paragraphs(facts: dict[str, Any], lang: str) -> list[str]:
    de = lang == "de"
    scan = _d(facts["scan_from"])
    if facts["scan_to"] and facts["scan_to"] != facts["scan_from"]:
        scan = f"{scan} – {_d(facts['scan_to'])}"
    words = WORDS[lang]
    searches = _number(facts["searches"], *words["search"])
    fetches = _number(facts["fetches"], *words["fetch"])
    n = facts["signal_scopes"]
    cover = words["cover"].format(n=words["four"] if n == 4 else n)
    scans = [k for k in ("industry", "region") if facts[f"{k}_scan"]]
    if scans:
        cover += words["scans"][tuple(scans)]
    out = []
    if de:
        first = f"Scan vom {scan}: " if scan else ""
        out.append(
            f"{first}{searches} und {fetches} {cover}. Gesammelt wurden "
            f"{_number(facts['collected'], 'Quelle', 'Quellen')}, davon "
            f"{_fmt(facts['cited'])} im Bericht zitiert."
        )
    else:
        first = f"Scan of {scan}: " if scan else ""
        out.append(
            f"{first}{searches} and {fetches} {cover}. "
            f"{_number(facts['collected'], 'source', 'sources')} collected, "
            f"{_fmt(facts['cited'])} of them cited in the report."
        )
    if facts["hierarchy"]:
        lead = "Quellenhierarchie" if de else "Source hierarchy"
        out.append(f"{lead}: {_hierarchy_text(facts['hierarchy'], lang)}.")

    since = _d(facts["window"]["since"])
    if facts["run_type"] == "first_run":
        out.append(
            f"Erster Lauf: alle Signale seit {since} gelten als neu. Folgeläufe berichten nur, "
            "was seit diesem Lauf erschienen ist."
            if de
            else f"First run: all signals since {since} count as new. Follow-up runs report only "
            "what appeared since this run."
        )
    else:
        out.append(
            f"Folgelauf: nur Signale seit dem letzten Lauf vom {since}."
            if de
            else f"Follow-up run: only signals since the previous run of {since}."
        )
    n = facts.get("left_out", 0)
    if n:
        out[-1] += (
            f" {_number(n, 'Signal wurde', 'Signale wurden')} bereits in einem früheren Bericht "
            "gemeldet und ausgelassen."
            if de
            else f" {_number(n, 'signal was', 'signals were')} already reported in an earlier "
            "briefing and left out."
        )

    r = facts["removed"]
    gone = r["claims"] + r["signals"] + r["narrative"]
    if de:
        check = (
            "Jede Aussage trägt mindestens eine nummerierte Quelle [n], jede Quelle ein Datum. "
            "Zahlen, Daten und Namen wurden gegen die zitierten Quellen geprüft"
        )
        check += (
            f"; {_number(gone, 'Aussage wurde', 'Aussagen wurden')} dabei entfernt."
            if gone
            else "; keine Aussage musste entfernt werden."
        )
        if facts["merged"]:
            check += " " + _number(facts["merged"], *words["merged"]) + " zusammengeführt."
        if facts["single_voice"]:
            check += (
                " Aussagen, die nur auf einem Bewertungsportal beruhen, sind als Einzelstimme "
                "markiert."
            )
    else:
        check = (
            "Every statement carries at least one numbered source [n], and every source has a "
            "date. Figures, dates and names were checked against the cited sources"
        )
        check += (
            f"; {_number(gone, 'statement was', 'statements were')} removed."
            if gone
            else "; no statement had to be removed."
        )
        if facts["merged"]:
            check += " " + _number(facts["merged"], *words["merged"]) + " merged."
        if facts["single_voice"]:
            check += " Statements resting only on a review site are marked as a single voice."
    out.append(check)

    notes = []
    if facts["distances"]:
        notes.append(
            "Distanzangaben zu Standorten sind Näherungswerte."
            if de
            else "Distances to sites are approximate."
        )
    hosts = list(dict.fromkeys(u["host"] for u in facts["unreachable"]))
    if hosts:
        notes.append(
            f"Nicht abrufbar: {_join(hosts, 'und')}."
            if de
            else f"Could not be read: {_join(hosts, 'and')}."
        )
    for kind in facts["limit_reached"]:
        limit = facts["limits"].get("searches" if kind == "search" else "fetches")
        if de:
            what = "Suchlimit" if kind == "search" else "Limit für Seitenabrufe"
            notes.append(f"Das {what} von {limit} pro Lauf wurde erreicht.")
        else:
            what = "search limit" if kind == "search" else "page read limit"
            notes.append(f"The {what} of {limit} per run was reached.")
    if notes:
        out.append(" ".join(notes))
    out.append(
        "Recherchiert mit Claude Code; geprüft, bewertet und gesetzt mit der bizintel Toolbox."
        if de
        else "Researched with Claude Code; checked, scored and typeset with the bizintel toolbox."
    )
    return out
