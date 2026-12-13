"""Opportunity priority table (T-15).

The skill writes `table.json`, one row per opportunity:

    {"rows": [{"ref": "G9", "label": "ASPIRE S/4HANA Rollout",
               "roles": ["SAP FI/CO Analyst:in", "Finance Process Lead"],
               "action": "Auf careers.roche.com nach 'ASPIRE' und 'location agnostic' filtern, "
                         "diese Woche bewerben"},
              {"ref": "P1", "label": "Finance Hub Glattpark", "roles": ["Finance", "FP&A"],
               "action": "Direkt im Radius: jobs.takeda.com/zurich prüfen"}]}

`ref` is a scored signal (`G…`) or a Plan B employer from `region.json` (`P1`…). The toolbox
fills in what must not be invented: priority, company, window ("0 bis 90 T." / "0–90 days";
"laufend" for Plan B) and the sources, and checks:

* every HOCH signal has a row; TIEF signals and unknown refs have none; no ref twice;
* each role shares a word with the row's verified claims (roles are inferred, not invented);
* each action is concrete: it names a search term in quotes, a website, a time frame, a place
  or a channel (job alert, careers site, recruiter, intro), and every website in it belongs to a
  source of this run, so no address is made up.

The result, `table_checked.json`, has the rows HOCH first, then MITTEL, then Plan B (by points),
each with its link (`signal` or `plan_b`), its claim ids and sources, and the table's sources for
its `Quelle:` line (the first source of each row).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from bizintel.evidence import Evidence
from bizintel.geo import lookup
from bizintel.scoring import ORDER
from bizintel.verify import fold

TABLE_FILE = "table.json"
TABLE_CHECKED_FILE = "table_checked.json"
PLAN_B_PRIORITY = "MITTEL"
MAX_ROWS = 12

_GENERIC = set(
    [
        "manager",
        "lead",
        "leiter",
        "leiterin",
        "analyst",
        "analystin",
        "analyst:in",
        "partner",
        "partnerin",
        "spezialist",
        "spezialistin",
        "specialist",
        "rolle",
        "rollen",
        "role",
        "roles",
        "stelle",
        "stellen",
        "und",
        "and",
        "der",
        "die",
        "das",
        "the",
        "senior",
        "junior",
        "head",
        "expert",
        "experte",
        "expertin",
    ]
)
_TIME = re.compile(
    r"\b(heute|morgen|diese[rn]? woche|nächste[rn]? woche|this week|next week|today|tomorrow|"
    r"innert|within|bis (zum |ende )?\d|bis ende|vor dem|before|ab sofort|cette semaine|"
    r"\d{1,2}\.\d{1,2}\.(\d{4})?|q[1-4]|januar|februar|märz|april|mai|juni|juli|august|"
    r"september|oktober|november|dezember|january|february|march|june|july|october|december)\b",
    re.IGNORECASE,
)
_CHANNEL = re.compile(
    r"(job ?alert|karriereseite|careers? (site|page)|stellenportal|linkedin|recruiter|"
    r"warm intro|intro über|introduction|empfehlung|referral|netzwerk|network|erstgespräch|"
    r"bewerb|apply|kontakt|contact|filtern|filter)",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"['‘’\"“”„«»][^'‘’\"“”„«»]{2,60}['‘’\"“”„«»]")
_DOMAIN = re.compile(r"\b((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,})(/[^\s,;)]*)?", re.IGNORECASE)


class RowIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ref: str = Field(pattern=r"^(G|P)\d+$")
    label: str = Field(min_length=3, max_length=40)
    roles: list[str] = Field(min_length=1, max_length=4)
    action: str = Field(min_length=10, max_length=200)


class TableIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rows: list[RowIn] = Field(min_length=1, max_length=MAX_ROWS)


def window_label(window: dict[str, int] | None, lang: str) -> str:
    if window is None:
        return "laufend" if lang == "de" else "ongoing"
    lo, hi = window["min_days"], window["max_days"]
    return f"{lo} bis {hi} T." if lang == "de" else f"{lo}–{hi} days"


def _host(domain: str) -> str:
    host = domain.lower().split("://")[-1]
    return host[4:] if host.startswith("www.") else host


def domains_in(text: str) -> list[str]:
    return [_host(m.group(1)) for m in _DOMAIN.finditer(text) if not m.group(1)[0].isdigit()]


def known_hosts(evidence: list[Evidence], extra_urls: list[str]) -> set[str]:
    hosts = {_host(urlparse(e.url).netloc) for e in evidence}
    hosts |= {_host(urlparse(u).netloc) for u in extra_urls if u}
    return hosts


def _host_ok(host: str, hosts: set[str]) -> bool:
    """careers.roche.com is fine when roche.com or careers.roche.com is a source host."""
    return any(host == h or host.endswith("." + h) or h.endswith("." + host) for h in hosts)


def concrete(action: str, places: list[str], companies: list[str]) -> bool:
    if _QUOTED.search(action) or _TIME.search(action) or _CHANNEL.search(action):
        return True
    if domains_in(action):
        return True
    folded = fold(action)
    if any(fold(p) in folded for p in [*places, *companies] if p):
        return True
    return any(lookup(w) for w in re.findall(r"[A-ZÄÖÜ][\wäöüéè-]{2,}", action))


def role_supported(role: str, text: str) -> bool:
    words = [w for w in re.findall(r"[\w/&+]+", fold(role)) if len(w) >= 2]
    distinctive = [w for w in words if w not in _GENERIC] or words
    hay = fold(text)
    for w in distinctive:
        # short words as whole words (IT, ML, M&A); longer ones by their stem, at a word start,
        # so "Integrationscontroller" matches "Integrationscontrolling", "Finance" "Finanz"
        stem = w if len(w) <= 4 else w[: max(4, len(w) - 3)]
        end = r"(?![\w&])" if len(w) <= 4 else ""
        if re.search(rf"(?<![\w&]){re.escape(stem)}{end}", hay):
            return True
    return False


def check_table(
    table: TableIn,
    signals: list[dict[str, Any]],
    region: dict[str, Any] | None,
    evidence: list[Evidence],
    extra_urls: list[str],
    lang: str,
) -> tuple[dict[str, Any] | None, list[str], list[dict[str, str]]]:
    """Returns (table_checked document or None, problems, dropped roles)."""
    by_signal = {s["id"]: s for s in signals}
    plan_b = {f"P{n}": b for n, b in enumerate((region or {}).get("plan_b", []), 1)}
    hosts = known_hosts(evidence, extra_urls)
    problems: list[str] = []
    dropped: list[dict[str, str]] = []
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []

    for n, row in enumerate(table.rows):
        where = f"rows[{n}] {row.ref}"
        if row.ref in seen:
            problems.append(f"{where}: {row.ref} has a row already")
            continue
        seen.add(row.ref)
        if row.ref.startswith("G"):
            sig = by_signal.get(row.ref)
            if sig is None:
                problems.append(f"{where}: no such signal in signals.json")
                continue
            if sig.get("priority") == "TIEF":
                problems.append(f"{where}: TIEF signals are information, not opportunities")
                continue
            claims = [f"{row.ref}.facts[{i}]" for i in range(len(sig["facts"]))]
            claims.append(f"{row.ref}.job_implication")
            texts = [sig["headline"], *(f["text"] for f in sig["facts"])]
            texts.append(sig["job_implication"]["text"])
            sources = list(
                dict.fromkeys(
                    [
                        *sig["job_implication"]["evidence"],
                        *(e for f in sig["facts"] for e in f["evidence"]),
                    ]
                )
            )
            base = {
                "priority": sig["priority"],
                "company": sig["company"],
                "window": window_label(sig["window_days"], lang),
                "link": {"signal": row.ref},
                "points": sig["score"]["points"],
                "places": sig.get("locations", []),
            }
        else:
            b = plan_b.get(row.ref)
            if b is None:
                problems.append(f"{where}: no such Plan B employer in region.json")
                continue
            claims = [row.ref]
            texts = [f"{b['company']} {b['place']}", *b["roles"]]
            sources = list(b["evidence"])
            base = {
                "priority": PLAN_B_PRIORITY,
                "company": b["company"],
                "window": window_label(None, lang),
                "link": {"plan_b": row.ref},
                "points": -1,
                "places": [b["place"]],
            }

        text = " ".join(texts)
        roles = [r for r in row.roles if role_supported(r, text)]
        for r in row.roles:
            if r not in roles:
                dropped.append(
                    {"what": f"{where} role", "reason": f"'{r}' shares no word with its claims"}
                )
        if not roles:
            problems.append(f"{where}: none of its roles is backed by its claims")

        bad_hosts = [h for h in domains_in(row.action) if not _host_ok(h, hosts)]
        if bad_hosts:
            problems.append(
                f"{where}: website {', '.join(bad_hosts)} in the action is not a source of this run"
            )
        if not concrete(row.action, base["places"], [base["company"]]):
            problems.append(
                f"{where}: action is not concrete; name a search term in quotes, a website, "
                "a time frame, a place or a channel"
            )
        rows.append(
            {
                "ref": row.ref,
                **{k: v for k, v in base.items() if k != "places"},
                "label": row.label,
                "roles": roles,
                "action": row.action,
                "claims": claims,
                "sources": sources,
            }
        )

    for sig in signals:
        if sig.get("priority") == "HOCH" and sig["id"] not in seen:
            problems.append(f"{sig['id']}: HOCH signal without a row ({sig['headline']})")
    if problems:
        return None, problems, dropped

    def order(r: dict[str, Any]) -> tuple[int, int, int]:
        is_plan_b = "plan_b" in r["link"]
        return (
            is_plan_b,
            ORDER.index(r["priority"]),
            -r["points"] if not is_plan_b else int(r["ref"][1:]),
        )

    rows.sort(key=order)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    first = [r["sources"][0] for r in rows if r["sources"]]
    return {"language": lang, "rows": rows, "sources": list(dict.fromkeys(first))}, [], dropped
