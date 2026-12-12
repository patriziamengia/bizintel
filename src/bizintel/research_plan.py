"""Research plan builder (T-06).

`bizintel plan <run>` turns the checked intent, the job ad, the target region and the config into
`plan.json`: a list of search and page-fetch tasks for the skill to work through (T-07).

The plan is built by rules, not by the model, so it is the same for the same input and is tested:

* every signal category is covered, plus an industry scan and a region scan;
* company names include the watchlist subsidiaries and aliases (and the legal name in the ad);
* the time window is the last 12 months, or "since the last finished run" for the same company;
* queries are in German and English, plus French for a French-speaking region or request;
* function-specific queries come from the function focus (e.g. S&OP → planning tools, network);
* the plan stays within the run's search and fetch limits and keeps a reserve for follow-ups.

The skill may add up to `MAX_EXTRA` searches of its own (`plan_extra.json`), e.g. for a product
or programme named in the job ad; they are added only if the limits allow.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bizintel.job_ad import same_company
from bizintel.runs import read_log

PLAN_FILE = "plan.json"
EXTRA_FILE = "plan_extra.json"
MAX_EXTRA = 5
RESERVE_SHARE = 0.2  # share of each limit kept back for follow-up searches and fetches
MAX_SUBSIDIARY_TASKS = 3

Scope = Literal[
    "funding_ma_finance",
    "leadership_hiring",
    "products_expansion",
    "regulatory_market",
    "industry",
    "region",
]
SCOPES: tuple[str, ...] = Scope.__args__  # type: ignore[attr-defined]
Lang = Literal["de", "en", "fr"]


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["search", "fetch"]
    scope: Scope
    query: str = Field(min_length=3)  # search text, or what page to fetch
    language: Lang
    purpose: str
    priority: int = Field(ge=1, le=3)  # 1 = must, 3 = nice to have
    origin: Literal["rules", "skill"] = "rules"


class ExtraTask(BaseModel):
    """One search the skill adds (`plan_extra.json` is a list of these)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scope: Scope
    query: str = Field(min_length=3, max_length=200)
    language: Lang = "en"
    purpose: str = Field(min_length=3)


class PlanError(Exception):
    pass


# --------------------------------------------------------------------------- languages

_FRENCH_PLACES = {
    "geneve",
    "genf",
    "geneva",
    "lausanne",
    "neuchatel",
    "neuenburg",
    "fribourg",
    "freiburg",
    "sion",
    "sitten",
    "vevey",
    "montreux",
    "nyon",
    "morges",
    "yverdon",
    "yverdon les bains",
    "delemont",
    "porrentruy",
    "bulle",
    "monthey",
    "martigny",
    "la chaux de fonds",
    "le locle",
    "renens",
    "gland",
    "rolle",
    "aigle",
    "biel",
    "bienne",
    "biel bienne",
    "plan les ouates",
    "meyrin",
    "vernier",
    "carouge",
    "lancy",
    "romandie",
    "vaud",
    "waadt",
    "valais",
    "wallis",
    "jura",
}


def _plain(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_text.casefold()).strip()


def languages(region: str | None, request_language: str | None, ad_language: str | None) -> list:
    """German and English always (Swiss sources + international press); French when relevant."""
    langs = ["de", "en"]
    french = region is not None and _plain(region) in _FRENCH_PLACES
    if french or "fr" in (request_language, ad_language):
        langs.append("fr")
    return langs


# --------------------------------------------------------------------------- window


def window(today: date, previous_run: date | None) -> dict[str, Any]:
    if previous_run is not None and previous_run < today:
        return {
            "kind": "since_last_run",
            "since": previous_run.isoformat(),
            "until": today.isoformat(),
        }
    since = (
        today.replace(year=today.year - 1)
        if not (today.month == 2 and today.day == 29)
        else today - timedelta(days=365)
    )
    return {"kind": "first_run", "since": since.isoformat(), "until": today.isoformat()}


def previous_finished_run(run: Path, company: str) -> date | None:
    """Date of the latest earlier run for the same company whose report was rendered (T-17)."""
    best: date | None = None
    for other in run.parent.iterdir():
        if other == run or not other.is_dir() or not re.match(r"^\d{4}-\d{2}-\d{2}_", other.name):
            continue
        intent_path = other / "intent.json"
        if not intent_path.exists():
            continue
        other_company = json.loads(intent_path.read_text(encoding="utf-8")).get("company")
        if not other_company or not same_company(company, other_company):
            continue
        if not any(e["step"] == "render" and e["status"] == "ok" for e in read_log(other)):
            continue
        d = date.fromisoformat(other.name[:10])
        if best is None or d > best:
            best = d
    return best


# --------------------------------------------------------------------------- query library

# (scope, language, template, purpose, priority). {c} = company, {y} = scan year,
# {r} = target region, {s} = sector.
_COMPANY_QUERIES: list[tuple[str, str, str, str, int]] = [
    ("funding_ma_finance", "en", "{c} acquisition OR merger {y}", "M&A in the window", 1),
    ("funding_ma_finance", "de", "{c} Übernahme OR Akquisition {y}", "M&A, Swiss press", 1),
    ("funding_ma_finance", "en", "{c} results guidance {y}", "latest results, outlook", 1),
    ("funding_ma_finance", "de", "{c} Restrukturierung OR Sparprogramm {y}", "cost programmes", 2),
    ("funding_ma_finance", "en", "{c} investment CHF million {y}", "investments with figures", 2),
    ("leadership_hiring", "en", "{c} appoints head OR chief {y}", "new leaders", 1),
    (
        "leadership_hiring",
        "de",
        "{c} Geschäftsleitung OR Verwaltungsrat neu {y}",
        "management and board changes",
        1,
    ),
    ("leadership_hiring", "de", "{c} Stellenabbau OR Stellen {r} {y}", "job cuts or hiring", 1),
    (
        "leadership_hiring",
        "de",
        "{c} moneyhouse Handelsregister",
        "commercial register (SHAB) entries",
        2,
    ),
    ("leadership_hiring", "de", "{c} kununu {r}", "employee reviews (single voices)", 3),
    ("products_expansion", "en", "{c} new site OR plant {r} {y}", "sites in the target region", 1),
    (
        "products_expansion",
        "de",
        "{c} Standort {r} Ausbau OR Investition {y}",
        "site investments, Swiss press",
        1,
    ),
    ("products_expansion", "en", "{c} launch OR approval {y}", "launches and approvals", 2),
    ("products_expansion", "en", "{c} partnership OR collaboration {y}", "partnerships", 3),
    ("regulatory_market", "en", "{c} FDA OR EMA OR Swissmedic {y}", "regulatory events", 1),
    ("regulatory_market", "en", "{c} tariffs OR pricing pressure {y}", "trade and pricing", 2),
    (
        "regulatory_market",
        "de",
        "{c} Zölle OR Medikamentenpreise OR Regulierung {y}",
        "regulation, Swiss view",
        3,
    ),
]
_INDUSTRY_QUERIES = [
    ("industry", "en", "{s} industry outlook Switzerland {y}", "industry mood", 1),
    ("industry", "de", "{s} Branche Schweiz Arbeitsmarkt {y}", "labour market in the sector", 1),
    ("industry", "en", "{s} restructuring layoffs Europe {y}", "industry-wide cuts", 2),
]
_INDUSTRY_NO_SECTOR = [
    ("industry", "en", "{c} competitors market trends {y}", "industry mood via competitors", 1),
    ("industry", "de", "{c} Konkurrenz Markt Schweiz {y}", "competitors, Swiss view", 2),
]
_REGION_QUERIES = [
    ("region", "de", "{r} {s} Arbeitgeber neue Stellen {y}", "employers in the region", 1),
    ("region", "en", "{s} companies {r} expansion {y}", "Plan B employers in the radius", 1),
    ("region", "de", "Wirtschaftsstandort {r} Ansiedlung {y}", "new arrivals in the region", 2),
]
_FRENCH_QUERIES = [
    ("leadership_hiring", "fr", "{c} nomination direction {y}", "leaders, French press", 2),
    ("products_expansion", "fr", "{c} site {r} investissement {y}", "sites, French press", 2),
    ("region", "fr", "{r} {s} emplois entreprises {y}", "employers, French press", 2),
]

# Function focus → (scope, language, template, purpose)
_FOCUS_QUERIES: dict[str, list[tuple[str, str, str, str]]] = {
    "supply chain planning": [
        ("products_expansion", "en", "{c} supply chain transformation {y}", "planning change"),
        (
            "products_expansion",
            "en",
            '{c} S&OP OR IBP OR Kinaxis OR o9 OR OMP OR "SAP IBP"',
            "planning tool roll-outs",
        ),
        ("products_expansion", "de", "{c} Lieferkette Netzwerk {y}", "network changes"),
    ],
    "operations": [
        (
            "products_expansion",
            "en",
            "{c} manufacturing network site closure OR expansion {y}",
            "production network",
        ),
        ("products_expansion", "de", "{c} Produktion {r} {y}", "production in the region"),
    ],
    "operational excellence": [
        (
            "products_expansion",
            "en",
            "{c} operational excellence OR lean programme {y}",
            "OpEx programmes",
        ),
    ],
    "finance": [
        (
            "funding_ma_finance",
            "en",
            "{c} CFO OR finance transformation {y}",
            "finance leadership and change",
        ),
        (
            "funding_ma_finance",
            "en",
            "{c} shared services centre finance {y}",
            "finance shared services",
        ),
    ],
    "it": [
        ("products_expansion", "en", "{c} S/4HANA OR ERP rollout", "ERP projects"),
        ("products_expansion", "en", "{c} digital transformation AI {y}", "digital programmes"),
    ],
    "quality": [
        ("regulatory_market", "en", "{c} warning letter OR inspection {y}", "quality findings"),
    ],
}


def _focus_key(focus: str) -> str:
    return _plain(focus)


# --------------------------------------------------------------------------- build


def build_plan(
    *,
    intent: dict[str, Any],
    job_ad: dict[str, Any] | None,
    target: dict[str, Any],
    names: list[str],
    sector: str | None,
    limits: dict[str, int],
    today: date,
    previous_run: date | None,
    extras: list[ExtraTask] | None = None,
) -> dict[str, Any]:
    company = intent.get("company")
    if not company:
        raise PlanError("intent.json has no company; check the intent and job ad first")
    max_searches, max_fetches = limits["searches"], limits["fetches"]
    if max_searches < len(SCOPES):
        raise PlanError(
            f"max_searches_per_run is {max_searches}; a plan needs at least "
            f"{len(SCOPES)} (one per category and scan)"
        )

    region = target["name"]
    year = str(today.year)
    langs = languages(region, intent.get("request_language"), (job_ad or {}).get("language"))
    fill = {"c": company, "y": year, "r": region, "s": sector or company}

    raw: list[tuple[str, str, str, str, int, str]] = []  # scope, lang, query, purpose, prio, origin
    for scope, lang, tmpl, purpose, prio in _COMPANY_QUERIES:
        raw.append((scope, lang, tmpl.format(**fill), purpose, prio, "rules"))
    if sector:
        for scope, lang, tmpl, purpose, prio in _INDUSTRY_QUERIES + _REGION_QUERIES:
            raw.append((scope, lang, tmpl.format(**fill), purpose, prio, "rules"))
    else:
        for scope, lang, tmpl, purpose, prio in _INDUSTRY_NO_SECTOR:
            raw.append((scope, lang, tmpl.format(**fill), purpose, prio, "rules"))
        for scope, lang, tmpl, purpose, prio in _REGION_QUERIES:
            q = tmpl.replace("{s} ", "").replace(" {s}", "").format(**fill)
            raw.append((scope, lang, q, purpose, prio, "rules"))
    if "fr" in langs:
        for scope, lang, tmpl, purpose, prio in _FRENCH_QUERIES:
            q = tmpl.format(**fill) if sector else tmpl.replace(" {s}", "").format(**fill)
            raw.append((scope, lang, q, purpose, prio, "rules"))

    for focus in intent.get("function_focus") or []:
        for scope, lang, tmpl, purpose in _FOCUS_QUERIES.get(_focus_key(focus), []):
            raw.append((scope, lang, tmpl.format(**fill), f"{focus}: {purpose}", 1, "rules"))
        if _focus_key(focus) not in _FOCUS_QUERIES:
            raw.append(
                (
                    "leadership_hiring",
                    "en",
                    f"{company} {focus} {year}",
                    f"{focus}: news for the function",
                    2,
                    "rules",
                )
            )

    legal = (job_ad or {}).get("company")
    others = [n for n in names if _plain(n) != _plain(company)]
    if legal and _plain(legal) != _plain(company) and legal not in others:
        others.insert(0, legal)
    for name in others[:MAX_SUBSIDIARY_TASKS]:
        raw.append(
            (
                "funding_ma_finance",
                "de",
                f'"{name}" {year}',
                f"news under the name {name}",
                2,
                "rules",
            )
        )

    for extra in extras or []:
        raw.append((extra.scope, extra.language, extra.query, extra.purpose, 2, "skill"))

    # de-duplicate, drop languages not in use
    seen: set[str] = set()
    tasks: list[tuple[str, str, str, str, int, str]] = []
    for t in raw:
        key = _plain(t[2])
        if t[1] in langs and key not in seen:
            seen.add(key)
            tasks.append(t)

    search_cap = max(len(SCOPES), int(max_searches * (1 - RESERVE_SHARE)))
    chosen = _fit(tasks, search_cap)

    fetch_cap = max(1, int(max_fetches * (1 - RESERVE_SHARE)))
    fetches = [
        (
            "leadership_hiring",
            "en",
            f"{company} newsroom / media releases page",
            "latest releases with dates",
            1,
        ),
        (
            "products_expansion",
            "en",
            f"{company} careers page filtered to {region}",
            "open roles in the region now",
            1,
        ),
        (
            "leadership_hiring",
            "de",
            f"{company} kununu page",
            "employee reviews (single voices); record as unreachable if blocked",
            2,
        ),
        (
            "funding_ma_finance",
            "en",
            f"{company} investor relations: latest results",
            "figures with dates",
            2,
        ),
    ][:fetch_cap]

    task_list: list[Task] = []
    for i, (scope, lang, query, purpose, prio, origin) in enumerate(chosen, 1):
        task_list.append(
            Task(
                id=f"S{i:02d}",
                kind="search",
                scope=scope,
                query=query,
                language=lang,
                purpose=purpose,
                priority=prio,
                origin=origin,
            )
        )
    for i, (scope, lang, query, purpose, prio) in enumerate(fetches, 1):
        task_list.append(
            Task(
                id=f"F{i:02d}",
                kind="fetch",
                scope=scope,
                query=query,
                language=lang,
                purpose=purpose,
                priority=prio,
            )
        )

    n_search = sum(t.kind == "search" for t in task_list)
    n_fetch = len(task_list) - n_search
    return {
        "company": company,
        "names": [company, *others],
        "sector": sector,
        "function_focus": intent.get("function_focus") or [],
        "region": target,
        "languages": langs,
        "window": window(today, previous_run),
        "limits": {"searches": max_searches, "fetches": max_fetches},
        "planned": {
            "searches": n_search,
            "fetches": n_fetch,
            "reserve_searches": max_searches - n_search,
            "reserve_fetches": max_fetches - n_fetch,
        },
        "dropped": len(tasks) - len(chosen),
        "tasks": [t.model_dump() for t in task_list],
    }


def _fit(tasks: list, cap: int) -> list:
    """Keep at most `cap` tasks: first the best task of each scope, then by priority, in order."""
    if len(tasks) <= cap:
        return tasks
    keep: set[int] = set()
    for scope in SCOPES:
        best = min(
            (i for i, t in enumerate(tasks) if t[0] == scope),
            key=lambda i: (tasks[i][4], i),
            default=None,
        )
        if best is not None:
            keep.add(best)
    for i in sorted(range(len(tasks)), key=lambda i: (tasks[i][4], i)):
        if len(keep) >= cap:
            break
        keep.add(i)
    return [t for i, t in enumerate(tasks) if i in keep]
