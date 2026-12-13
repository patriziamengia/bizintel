"""Seen signals: what earlier briefings already reported (T-20).

`seen_signals.db` (SQLite, git-ignored) sits next to the config file, or at the path in
`BIZINTEL_SEEN_DB`. `bizintel render` records every reported signal and every cited source of
the run. `bizintel check signals` then leaves out a signal of a later run for the same company
when

* its fingerprint matches a reported one (company, category, event date, the sources of its
  facts), or
* every source its facts cite was already cited in an earlier briefing (the same news,
  written up again).

A run never filters against itself, so checking or rendering a run twice changes nothing.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Any

from bizintel.config import config_path
from bizintel.evidence import normalize_url
from bizintel.runs import slugify

SEEN_ENV_VAR = "BIZINTEL_SEEN_DB"
SEEN_FILE = "seen_signals.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    company TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    run TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    headline TEXT NOT NULL,
    event_date TEXT,
    reported_on TEXT NOT NULL,
    PRIMARY KEY (company, fingerprint)
);
CREATE TABLE IF NOT EXISTS sources (
    company TEXT NOT NULL,
    url TEXT NOT NULL,
    run TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    PRIMARY KEY (company, url)
);
"""


def store_path() -> Path:
    env = os.environ.get(SEEN_ENV_VAR)
    return Path(env) if env else config_path().parent / SEEN_FILE


_LEGAL = {"ag", "sa", "gmbh", "group", "holding", "ltd", "inc", "plc", "se", "nv", "co"}


def company_key(company: str) -> str:
    """`Lonza Group AG` and `Lonza` share a key: case, accents and legal suffixes don't count."""
    parts = slugify(company).casefold().split("-")
    while len(parts) > 1 and parts[-1] in _LEGAL:
        parts.pop()
    return "-".join(parts)


def _connect(path: Path | None = None) -> sqlite3.Connection:
    p = path or store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.executescript(_SCHEMA)
    return con


def fact_sources(signal: dict[str, Any], urls: dict[str, str]) -> list[str]:
    """Normalised URLs of the sources the signal's facts cite."""
    ids = [e for f in signal["facts"] for e in f["evidence"]]
    return sorted({normalize_url(urls[i]) for i in ids if i in urls})


def fingerprint(company: str, signal: dict[str, Any], urls: dict[str, str]) -> str:
    parts = [
        company_key(company),
        str(signal["category"]),
        str(signal.get("event_date") or ""),
        *fact_sources(signal, urls),
    ]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]


def already_reported(
    company: str,
    signals: Iterable[dict[str, Any]],
    urls: dict[str, str],
    run: str,
    path: Path | None = None,
) -> dict[str, dict[str, str]]:
    """Signal id → {run, reported_on, why} for signals an earlier briefing already reported."""
    p = path or store_path()
    if not p.exists():
        return {}
    key = company_key(company)
    out: dict[str, dict[str, str]] = {}
    with closing(_connect(p)) as con:
        for s in signals:
            fp = fingerprint(company, s, urls)
            row = con.execute(
                "SELECT run, reported_on FROM signals "
                "WHERE company = ? AND fingerprint = ? AND run != ?",
                (key, fp, run),
            ).fetchone()
            if row:
                out[s["id"]] = {"run": row[0], "reported_on": row[1], "why": "same event"}
                continue
            sources = fact_sources(s, urls)
            if not sources:
                continue
            marks = "?" * len(sources)
            rows = con.execute(
                "SELECT url, run, reported_on FROM sources "
                f"WHERE company = ? AND run != ? AND url IN ({','.join(marks)}) "
                "ORDER BY reported_on DESC",
                (key, run, *sources),
            ).fetchall()
            if {r[0] for r in rows} == set(sources):
                out[s["id"]] = {"run": rows[0][1], "reported_on": rows[0][2], "why": "same sources"}
    return out


def record(
    company: str,
    run: str,
    reported_on: str,
    signals: Iterable[dict[str, Any]],
    cited_urls: Iterable[str],
    urls: dict[str, str],
    path: Path | None = None,
) -> tuple[int, int]:
    """Store a rendered run's signals and cited sources; returns (signals, sources) added."""
    key = company_key(company)
    with closing(_connect(path)) as con, con:
        before = con.total_changes
        for s in signals:
            con.execute(
                "INSERT OR IGNORE INTO signals VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    fingerprint(company, s, urls),
                    run,
                    s["id"],
                    s["headline"],
                    str(s.get("event_date") or ""),
                    reported_on,
                ),
            )
        n_signals = con.total_changes - before
        before = con.total_changes
        for url in {normalize_url(u) for u in cited_urls}:
            con.execute(
                "INSERT OR IGNORE INTO sources VALUES (?, ?, ?, ?)", (key, url, run, reported_on)
            )
        return n_signals, con.total_changes - before
