"""A complete run folder built from the sample briefing's content (T-17, used again by T-22).

Every step runs through the real commands (`rank`, `score`, `region`, `summary`,
`check narrative`, `table`, `register`), so the renderer sees exactly what a real run hands it.
Evidence: the sample's register (`reference/`), with the region fixture's site pages for
E23–E28 and the extra Novartis release E40 used by the narrative fixture.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from bizintel import cli
from bizintel.cli import EXIT_OK, main
from bizintel.research_plan import SCOPES
from bizintel.runs import log_event, write_json
from bizintel.verify import signals_hash

FX = Path(__file__).parent / "fixtures"
DAY = date(2026, 12, 6)
ZURICH = {"name": "Zürich", "origin": "request", "lat": None, "lon": None, "radius_km": 10}
VERDICTS = [
    {"claim": "leads.G6[0]", "verdict": "supported", "reason": "facts and implication of G6"},
    {"claim": "industry_mood[0]", "verdict": "supported", "reason": "growth plus savings"},
    {"claim": "trends[0][0]", "verdict": "supported", "reason": "three programmes in the claims"},
]
WATCHLIST = [
    {"company": "Roche", "subsidiaries": ["Genentech", "Foundation Medicine"]},
    {"company": "Novartis"},
]


def _evidence() -> str:
    region = (FX / "region" / "evidence.jsonl").read_text("utf-8").splitlines()
    own = {json.loads(line)["id"] for line in region}
    ref = [
        line
        for line in (FX / "reference" / "evidence.jsonl").read_text("utf-8").splitlines()
        if json.loads(line)["id"] not in own
    ]
    extra = (FX / "narrative" / "evidence_extra.jsonl").read_text("utf-8").splitlines()
    return "\n".join([*ref, *region, *extra]) + "\n"


def log_research(run: Path) -> None:
    """The research part of the run log, as the sample's Methodik describes it: about 30 web
    searches across all scopes, 3 page reads, kununu not readable."""
    at = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
    scopes = [*SCOPES * 5][:30]
    for i, scope in enumerate(scopes):
        log_event(run, "evidence-search", "ok", now=at, task=f"S{i + 1:02d}", scope=scope)
    for i in range(3):
        log_event(run, "evidence-fetch", "ok", now=at, task=f"F{i + 1:02d}", url=f"https://x/{i}")
    log_event(
        run,
        "evidence-unreachable",
        "ok",
        now=at,
        task="F04",
        url="https://www.kununu.com/ch/roche",
        reason="HTTP 403",
    )


def _step(capsys, *argv: str) -> str:
    code = main(list(argv))
    out = capsys.readouterr().out
    assert code == EXIT_OK, out
    return out


def build_reference_run(
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    *,
    language: str = "de",
    issuer: dict[str, Any] | None = None,
    render: bool = False,
) -> Path:
    cfg: dict[str, Any] = {"language": language, "watchlist": WATCHLIST}
    if issuer:
        cfg["issuer"] = issuer
    write_json(base / "cfg.json", cfg)
    monkeypatch.setenv("BIZINTEL_CONFIG", str(base / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: DAY)
    out = _step(capsys, "new-run", "Roche", "--runs-dir", str(base / "runs"))
    run = Path(out.split("RUN ", 1)[1].strip())
    write_json(
        run / "plan.json",
        {
            "company": "Roche",
            "names": ["Roche", "Genentech", "Foundation Medicine"],
            "sector": "Pharma",
            "function_focus": ["IT", "Finance"],
            "region": ZURICH,
            "window": {"kind": "first_run", "since": "2025-12-06", "until": "2026-12-06"},
            "limits": {"searches": 40, "fetches": 20},
        },
    )
    write_json(run / "intent.json", {"company": "Roche", "role_title": None})
    write_json(run / "target.json", ZURICH)
    log_research(run)
    (run / "evidence.jsonl").write_text(_evidence(), encoding="utf-8")
    shutil.copy(FX / "region" / "sites.json", run / "sites.json")
    doc = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    write_json(
        run / "signals.json",
        {"verified": {"date": DAY.isoformat(), "hash": signals_hash(signals)}, "signals": signals},
    )
    # The fixture starts from checked files (the sample's signals, verified by hand), so the
    # steps before `rank` are recorded as done. The Lonza end-to-end test runs them for real.
    for step in ("check-intent", "check-job-ad", "plan", "evidence-add", "dates"):
        log_event(run, step, "ok", fixture=True)
    for step in ("check-signals", "verify"):
        log_event(run, step, "ok", fixture=True)
    for step in ("rank", "score", "region", "summary"):
        _step(capsys, step, str(run))
    shutil.copy(FX / "narrative" / "narrative.json", run / "narrative.json")
    write_json(run / "narrative_verdicts.json", VERDICTS)
    later = (run / "narrative.json").stat().st_mtime + 1
    os.utime(run / "narrative_verdicts.json", (later, later))
    _step(capsys, "check", "narrative", str(run))
    shutil.copy(FX / "table" / "table.json", run / "table.json")
    _step(capsys, "table", str(run))
    _step(capsys, "register", str(run))
    if render:
        _step(capsys, "render", str(run))
    return run
