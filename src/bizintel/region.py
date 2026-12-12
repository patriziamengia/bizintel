"""Region and radius logic (T-13).

The skill records what the sources say about the company's sites and about Plan B employers in
`sites.json`:

    {"sites": [{"company": "Roche", "name": "Roche Innovation Center Zurich",
                "place": "Schlieren", "employees": 185, "functions": ["Forschung"],
                "evidence": ["E23"]}],
     "plan_b": [{"company": "Takeda", "place": "Glattpark", "roles": ["Finance", "FP&A"],
                 "evidence": ["E25"]}]}

`bizintel region <run>` checks every entry against its sources (the place, the employee count
and each function or role must be in the cited title or excerpt; what is not is dropped), measures
approximate distances to the target region (`geo.py`), keeps Plan B employers only when they are
inside the radius and not on the watchlist, and writes `region.json` with the "Key insight for
the target region" as sourced sentences in English and German.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from bizintel.evidence import Evidence
from bizintel.geo import all_names, locate
from bizintel.job_ad import same_company
from bizintel.verify import _same_number, extract_numbers, fold

SITES_FILE = "sites.json"
REGION_FILE = "region.json"
MAX_INSIGHT_SOURCES = 3


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("evidence", check_fields=False)
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(x.strip() for x in v if x.strip()))


class SiteIn(_In):
    company: str = Field(min_length=1)
    name: str = Field(min_length=2, max_length=150)
    place: str = Field(min_length=2, max_length=80)
    employees: int | None = Field(default=None, ge=1)
    functions: list[str] = Field(default_factory=list, max_length=6)
    evidence: list[str] = Field(min_length=1)


class PlanBIn(_In):
    company: str = Field(min_length=1)
    place: str = Field(min_length=2, max_length=80)
    roles: list[str] = Field(min_length=1, max_length=6)
    evidence: list[str] = Field(min_length=1)


class SitesIn(_In):
    sites: list[SiteIn] = Field(default_factory=list)
    plan_b: list[PlanBIn] = Field(default_factory=list)


def unknown_ids(data: SitesIn, evidence_ids: set[str]) -> list[str]:
    problems = []
    for kind, items in (("sites", data.sites), ("plan_b", data.plan_b)):
        for n, item in enumerate(items):
            missing = [e for e in item.evidence if e not in evidence_ids]
            if missing:
                problems.append(f"{kind}[{n}]: unknown evidence ids: {', '.join(missing)}")
    return problems


def _cited_text(ids: list[str], by_id: dict[str, Evidence]) -> str:
    return " ".join(f"{by_id[i].publisher}: {by_id[i].title}. {by_id[i].excerpt}" for i in ids)


def _mentions(text: str, term: str) -> bool:
    return fold(term) in fold(text)


def _place_cited(place: str, text: str) -> bool:
    return any(_mentions(text, n) for n in [place, *all_names(place)])


def _number_cited(value: int, text: str) -> bool:
    return any(_same_number((float(value), "num"), n) for _, n in extract_numbers(text))


def hint(company: str) -> dict[str, str]:
    return {
        "en": f"Not on the watchlist. Add it with: /bizintel add {company}",
        "de": f"Nicht auf der Watchlist. Mit '/bizintel add {company}' aufnehmen.",
    }


def check_sites(
    data: SitesIn,
    evidence: list[Evidence],
    target: dict[str, Any],
    company_names: list[str],
    on_watchlist: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    """Returns (sites, plan B employers, dropped items with reasons)."""
    by_id = {e.id: e for e in evidence}
    dropped: list[dict[str, str]] = []
    sites: list[dict[str, Any]] = []
    for n, s in enumerate(data.sites):
        what = f"sites[{n}] {s.name}"
        text = _cited_text(s.evidence, by_id)
        if not any(same_company(s.company, c) for c in company_names):
            dropped.append({"what": what, "reason": f"{s.company} is not the company of this run"})
            continue
        if not _place_cited(s.place, text):
            dropped.append({"what": what, "reason": f"place '{s.place}' is not in the sources"})
            continue
        site = s.model_dump()
        if s.employees and not _number_cited(s.employees, text):
            dropped.append(
                {"what": f"{what} employees", "reason": f"{s.employees} is not in the sources"}
            )
            site["employees"] = None
        kept = [f for f in s.functions if _mentions(text, f)]
        for f in s.functions:
            if f not in kept:
                dropped.append(
                    {"what": f"{what} function", "reason": f"'{f}' is not in the sources"}
                )
        site["functions"] = kept
        site.update(locate(s.place, target))
        sites.append(site)

    plan_b: list[dict[str, Any]] = []
    for n, b in enumerate(data.plan_b):
        what = f"plan_b[{n}] {b.company}"
        text = _cited_text(b.evidence, by_id)
        if any(same_company(b.company, c) for c in company_names):
            dropped.append({"what": what, "reason": "this is the company of the run, not Plan B"})
            continue
        if on_watchlist(b.company):
            dropped.append({"what": what, "reason": "already on the watchlist, not Plan B"})
            continue
        if not _mentions(text, b.company):
            dropped.append({"what": what, "reason": f"{b.company} is not named in the sources"})
            continue
        if not _place_cited(b.place, text):
            dropped.append({"what": what, "reason": f"place '{b.place}' is not in the sources"})
            continue
        where = locate(b.place, target)
        if "within_radius" not in where:
            dropped.append(
                {"what": what, "reason": f"no distance for '{b.place}' (place not listed)"}
            )
            continue
        if not where["within_radius"]:
            dropped.append(
                {
                    "what": what,
                    "reason": f"{b.place} is approx. {where['approx_km']} km away, "
                    f"outside the {target['radius_km']} km radius",
                }
            )
            continue
        roles = [r for r in b.roles if _mentions(text, r)]
        for r in b.roles:
            if r not in roles:
                dropped.append({"what": f"{what} role", "reason": f"'{r}' is not in the sources"})
        if not roles:
            dropped.append({"what": what, "reason": "none of its roles is in the sources"})
            continue
        plan_b.append(
            {
                **b.model_dump(),
                "roles": roles,
                **where,
                "on_watchlist": False,
                "hint": hint(b.company),
            }
        )
    return sites, plan_b, dropped


# --------------------------------------------------------------------------- key insight


def _join(items: list[str], lang: str) -> str:
    if len(items) <= 1:
        return "".join(items)
    word = " und " if lang == "de" else " and "
    return ", ".join(items[:-1]) + word + items[-1]


def _first_sources(ids: list[str]) -> list[str]:
    return list(dict.fromkeys(ids))[:MAX_INSIGHT_SOURCES]


def signal_places(signals: list[dict[str, Any]], target: dict[str, Any], remote_markers: Any):
    """Each place named by a HOCH or MITTEL signal, measured."""
    out = []
    for s in signals:
        if s.get("priority") not in ("HOCH", "MITTEL"):
            continue
        for place in s.get("locations", []):
            info = {"signal": s["id"], "priority": s["priority"], **locate(place, target)}
            info["remote"] = bool(remote_markers(place))
            out.append(info)
    return out


def key_insight(
    company: str,
    target: dict[str, Any],
    sites: list[dict[str, Any]],
    signals: list[dict[str, Any]],
    places: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Sourced sentences for the "Key insight for the target region", in English and German."""
    region, radius = target["name"], target["radius_km"]
    en: list[dict[str, Any]] = []
    de: list[dict[str, Any]] = []
    measured = [s for s in sites if "approx_km" in s]
    inside = sorted((s for s in measured if s["within_radius"]), key=lambda s: s["distance_km"])

    def site_text(s: dict[str, Any], lang: str) -> str:
        approx = "ca." if lang == "de" else "approx."
        extra = ""
        if s.get("employees"):
            count = f"{s['employees']:,}".replace(",", "'")
            extra = (
                f", rund {count} Mitarbeitende" if lang == "de" else f", about {count} employees"
            )
        return f"{s['name']} in {s['place']} ({approx} {s['approx_km']} km{extra})"

    if inside:
        n = len(inside)
        ids = _first_sources([e for s in inside for e in s["evidence"]])
        en.append(
            {
                "text": f"Within {radius} km of {region}, {company} has "
                f"{'one site' if n == 1 else f'{n} sites'}: "
                f"{_join([site_text(s, 'en') for s in inside], 'en')}.",
                "evidence": ids,
            }
        )
        de.append(
            {
                "text": f"Im Radius von {radius} km um {region} betreibt {company} "
                f"{'nur einen Standort' if n == 1 else f'{n} Standorte'}: "
                f"{_join([site_text(s, 'de') for s in inside], 'de')}.",
                "evidence": ids,
            }
        )
    elif measured:
        near = min(measured, key=lambda s: s["distance_km"])
        en.append(
            {
                "text": f"No {company} site in the sources lies within {radius} km of {region}; "
                f"the nearest is {site_text(near, 'en')}.",
                "evidence": _first_sources(near["evidence"]),
            }
        )
        de.append(
            {
                "text": f"Im Radius von {radius} km um {region} ist kein Standort von {company} "
                f"belegt; am nächsten liegt {site_text(near, 'de')}.",
                "evidence": _first_sources(near["evidence"]),
            }
        )

    by_id = {s["id"]: s for s in signals}
    outside: dict[str, dict[str, Any]] = {}
    for p in places:
        if p.get("remote") or "within_radius" not in p or p["within_radius"]:
            continue
        if p.get("country") != "CH":
            continue
        entry = outside.setdefault(p["listed"], {"km": p["approx_km"], "signals": []})
        entry["signals"].append(p["signal"])
    if outside:
        ordered = sorted(outside.items(), key=lambda kv: kv[1]["km"])
        sig_ids = list(dict.fromkeys(s for _, v in ordered for s in v["signals"]))
        ids = _first_sources([e for s in sig_ids for e in by_id[s]["job_implication"]["evidence"]])
        en.append(
            {
                "text": "Roles from the HOCH and MITTEL signals are mainly in "
                f"{_join([f'{n} (approx. {v["km"]} km)' for n, v in ordered], 'en')}, "
                "outside the radius.",
                "evidence": ids,
            }
        )
        de.append(
            {
                "text": "Die Stellen aus den HOCH und MITTEL Signalen liegen vor allem in "
                f"{_join([f'{n} (ca. {v["km"]} km)' for n, v in ordered], 'de')}, "
                "ausserhalb des Radius.",
                "evidence": ids,
            }
        )

    remote = list(dict.fromkeys(p["signal"] for p in places if p.get("remote")))
    if remote:
        heads = [by_id[s]["headline"].split(":")[0] for s in remote]
        ids = _first_sources([e for s in remote for c in by_id[s]["facts"] for e in c["evidence"]])
        en.append(
            {
                "text": "Location-independent roles are a realistic path "
                f"(e.g. {_join(heads, 'en')}).",
                "evidence": ids,
            }
        )
        de.append(
            {
                "text": "Ortsunabhängig ausgeschriebene Rollen sind ein realistischer Weg "
                f"(z.B. {_join(heads, 'de')}).",
                "evidence": ids,
            }
        )
    return {"en": en, "de": de}
