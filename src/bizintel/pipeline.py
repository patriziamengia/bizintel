"""The pipeline's steps and the audit of a run (T-19).

`audit(run)` answers, from the run log and the run folder only: which steps are done, which is
next, and whether a step was skipped or is out of date. A step counts as done when its file
exists and its latest log entry has a passing status, and it passed after the step before it
(a step re-run later makes every following step out of date).

`bizintel status <run>` prints the audit; `bizintel render` refuses while any earlier step is
not done, so the skill cannot skip a check. `list-runs` and `runs/index.html` use the same
audit for each run's state.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from bizintel.runs import REQUEST_FILE, read_log

INDEX_FILE = "index.html"


@dataclass(frozen=True)
class Step:
    n: int  # the step's number in SKILL.md
    key: str  # log step name
    label: str
    files: tuple[str, ...]  # all must exist ("*.pdf" = a glob)
    ok: tuple[str, ...] = ("ok",)  # passing log statuses
    first: bool = False  # order by the first passing entry (evidence may grow later)


STEPS: list[Step] = [
    Step(1, "check-intent", "request", ("intent.json",), ("ok", "answer")),
    Step(2, "check-job-ad", "job ad and region", ("target.json",), ("ok", "answer")),
    Step(3, "plan", "research plan", ("plan.json",)),
    Step(4, "evidence-add", "evidence", ("evidence.jsonl",), first=True),
    Step(5, "dates", "publication dates", ("evidence.jsonl",)),
    Step(6, "check-signals", "signals", ("signals.json",)),
    Step(7, "verify", "claim verification", ("signals.json",)),
    Step(8, "rank", "source ranking", ("signals.json",)),
    Step(9, "score", "priorities", ("signals.json",)),
    Step(10, "region", "sites and Plan B", ("region.json",)),
    Step(11, "summary", "summary and leads", ("summary.json",)),
    Step(11, "check-narrative", "narrative", ("narrative_checked.json",)),
    Step(12, "table", "opportunity table", ("table_checked.json",)),
    Step(13, "register", "source register", ("register.json",)),
    Step(14, "render", "briefing", ("BizIntel_*.html",)),
]
SKILL_STEPS = 15  # step 15 of the skill is `bizintel status`
RENDER = len(STEPS) - 1


def _exists(run: Path, pattern: str) -> bool:
    return any(run.glob(pattern)) if "*" in pattern else (run / pattern).exists()


def audit(run: Path) -> list[dict[str, Any]]:
    """One row per step: key, label, n, state (done / missing / failed / stale / skipped),
    when, detail. After a follow-up run's `check signals` left no new signal (all were reported
    before), the later steps are `skipped`: the run ends without a report."""
    log = read_log(run)
    rows: list[dict[str, Any]] = []
    before: datetime | None = None  # time the previous step passed
    blocked = False
    no_news = False
    for step in STEPS:
        entries = [e for e in log if e["step"] == step.key]
        passed = [e for e in entries if e["status"] in step.ok]
        row = {"n": step.n, "key": step.key, "label": step.label, "when": None, "detail": ""}
        if no_news:
            row["state"] = "skipped"
            row["detail"] = "no new signals"
            rows.append(row)
            continue
        if blocked:
            row["state"] = "missing"
        elif not passed:
            row["state"] = "failed" if entries else "missing"
            if entries:
                row["detail"] = f"last status: {entries[-1]['status']}"
        elif entries[-1]["status"] not in step.ok and not step.first:
            row["state"] = "failed"
            row["detail"] = f"last status: {entries[-1]['status']}"
        else:
            missing = [f for f in step.files if not _exists(run, f)]
            when = datetime.fromisoformat((passed[0] if step.first else passed[-1])["ts"])
            row["when"] = when.isoformat()
            if missing:
                row["state"] = "missing"
                row["detail"] = f"missing {', '.join(missing)}"
            elif before is not None and when < before:
                row["state"] = "stale"
                row["detail"] = "an earlier step was run again after it"
            else:
                row["state"] = "done"
        if row["state"] != "done":
            blocked = True
        else:
            before = datetime.fromisoformat(row["when"])
            if step.key == "check-signals":
                last = passed[-1]
                no_news = last.get("signals") == 0 and last.get("seen", 0) > 0
        rows.append(row)
    return rows


def nothing_new(rows: list[dict[str, Any]]) -> bool:
    return any(r["state"] == "skipped" for r in rows)


def problems_before(rows: list[dict[str, Any]], index: int) -> list[str]:
    """Steps before `index` (0-based) that are not done, as messages."""
    out = []
    for row in rows[:index]:
        if row["state"] != "done":
            detail = f" ({row['detail']})" if row["detail"] else ""
            out.append(f"step {row['n']} {row['key']} is {row['state']}{detail}")
    return out


def next_step(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((r for r in rows if r["state"] not in ("done", "skipped")), None)


# --------------------------------------------------------------------------- runs overview


def _json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def run_overview(run: Path) -> dict[str, Any]:
    rows = audit(run)
    nxt = next_step(rows)
    intent = _json(run / "intent.json")
    target = _json(run / "target.json")
    request = _json(run / REQUEST_FILE)
    summary = _json(run / "summary.json")
    log = read_log(run)
    question = next(
        (e for e in reversed(log) if e["status"] == "question"),
        None,
    )
    if nxt is None:
        state = "no new signals" if nothing_new(rows) else "rendered"
    elif question and nxt["key"] == question["step"]:
        state = "waiting for an answer"
    else:
        state = f"at step {nxt['n']} ({nxt['label']}, {nxt['state']})"
    pdf = sorted(run.glob("BizIntel_*.pdf"))
    page = sorted(run.glob("BizIntel_*.html"))
    return {
        "run": run.name,
        "path": str(run),
        "date": run.name[:10],
        "company": intent.get("company") or "?",
        "role": intent.get("role_title"),
        "region": target.get("name") or intent.get("region"),
        "request": request.get("request", ""),
        "state": state,
        "done": sum(r["state"] == "done" for r in rows),
        "steps": len(rows),
        "counters": summary.get("counters"),
        "pdf": pdf[-1].name if pdf else None,
        "html": page[-1].name if page else None,
    }


def list_runs(root: Path) -> list[dict[str, Any]]:
    """Every run folder under `root`, newest first."""
    if not root.is_dir():
        return []
    runs = [p for p in root.iterdir() if p.is_dir() and (p / REQUEST_FILE).is_file()]
    return [run_overview(p) for p in sorted(runs, key=lambda p: p.name, reverse=True)]


def write_index(root: Path, generated: datetime) -> Path:
    """`runs/index.html`: one row per run with links to its report."""
    rows = []
    for r in list_runs(root):
        links = []
        for kind in ("pdf", "html"):
            if r[kind]:
                href = html.escape(f"{r['run']}/{r[kind]}", quote=True)
                links.append(f'<a href="{href}">{kind.upper()}</a>')
        c = r["counters"]
        counts = f"{c['HOCH']} / {c['MITTEL']} / {c['TIEF']}" if c else ""
        what = r["company"] + (f" · {r['role']}" if r["role"] else "")
        rows.append(
            "<tr>"
            f"<td>{html.escape(r['date'])}</td>"
            f"<td>{html.escape(what)}</td>"
            f"<td>{html.escape(r['region'] or '')}</td>"
            f"<td>{html.escape(counts)}</td>"
            f"<td>{html.escape(r['state'])}</td>"
            f"<td>{' '.join(links)}</td>"
            "</tr>"
        )
    body = "\n".join(rows) or '<tr><td colspan="6">No runs yet.</td></tr>'
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BizIntel runs</title>
<style>
body {{ font-family: Montserrat, Helvetica, Arial, sans-serif; color: #1a1a1a; margin: 2em; }}
h1 span {{ background: #f7f749; padding: 0 0.2em; }}
table {{ border-collapse: collapse; width: 100%; font-size: 0.9em; }}
th {{ background: #f7f749; text-align: left; padding: 0.4em; }}
td {{ padding: 0.4em; border-bottom: 1px solid #ddd; vertical-align: top; }}
a {{ color: #1565c0; margin-right: 0.6em; }}
</style>
</head>
<body>
<h1><span>BizIntel runs</span></h1>
<p>Updated {generated:%d.%m.%Y %H:%M}. HOCH / MITTEL / TIEF = signals per priority.</p>
<table>
<thead><tr><th>Date</th><th>Company</th><th>Region</th><th>HOCH / MITTEL / TIEF</th>
<th>State</th><th>Report</th></tr></thead>
<tbody>
{body}
</tbody>
</table>
</body>
</html>
"""
    path = root / INDEX_FILE
    path.write_text(page, encoding="utf-8")
    return path
