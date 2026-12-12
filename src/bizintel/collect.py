"""Evidence collection (T-07): counting searches and fetches, and recording what was found.

The skill works through `plan.json`. Before each web search it runs `bizintel evidence search`,
before each page fetch `bizintel evidence fetch`; the toolbox counts them in the run log and
refuses once the plan's limit is reached (exit 4, T-24). Each useful result goes in with
`bizintel evidence add` (dated and de-duplicated in `evidence.jsonl`), and pages that could not
be read with `bizintel evidence unreachable` (shown later in Methodik).

All counts are read from the run log, never from the skill's own reporting.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bizintel.evidence import Evidence, add_evidence, load_evidence, normalize_url
from bizintel.models import PartialDate, SourceType
from bizintel.research_plan import PLAN_FILE, SCOPES
from bizintel.runs import log_event, read_log

FOLLOW_UP_PREFIX = "X"


class CollectError(Exception):
    pass


class LimitReached(Exception):
    def __init__(self, what: str, used: int, limit: int):
        self.what, self.used, self.limit = what, used, limit
        super().__init__(f"{what} limit reached ({used}/{limit})")


class EvidenceIn(BaseModel):
    """One `evidence add` item as the skill writes it. The excerpt is quoted, not summarised."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=2)
    url: str = Field(pattern=r"^https?://\S+$")
    title: str = Field(min_length=1, max_length=400)
    publisher: str = Field(min_length=1, max_length=200)
    excerpt: str = Field(min_length=20, max_length=1500)
    published_date: PartialDate | None = None
    source_type: SourceType = SourceType.OTHER
    language: str | None = None
    kind: Literal["news", "commercial_register", "page", "review"] = "page"


# --------------------------------------------------------------------------- plan & budget


def load_plan(run: Path) -> dict[str, Any]:
    path = run / PLAN_FILE
    if not path.exists():
        raise CollectError("plan.json is missing; run `bizintel plan` first")
    return json.loads(path.read_text(encoding="utf-8"))


def _attempts(run: Path, step: str) -> list[dict[str, Any]]:
    return [e for e in read_log(run) if e["step"] == step and e["status"] == "ok"]


def used(run: Path) -> dict[str, int]:
    fetch_ad = [e for e in read_log(run) if e["step"] == "fetch-ad"]  # ok or unreachable
    return {
        "searches": len(_attempts(run, "evidence-search")),
        "fetches": len(_attempts(run, "evidence-fetch")) + len(fetch_ad),
    }


def follow_up_tasks(run: Path) -> dict[str, dict[str, Any]]:
    """Follow-up searches added during collection (`X01`, `X02`, …)."""
    return {
        e["task"]: {"id": e["task"], "kind": "search", "scope": e["scope"], "query": e["query"]}
        for e in _attempts(run, "evidence-search")
        if e["task"].startswith(FOLLOW_UP_PREFIX)
    }


def all_tasks(run: Path, plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tasks = {t["id"]: t for t in plan["tasks"]}
    tasks.update(follow_up_tasks(run))
    return tasks


def record_search(
    run: Path, task_id: str, query: str | None = None, scope: str | None = None
) -> tuple[str, str, int, int]:
    """Count one search; returns (task id, query, used, limit). `new` starts a follow-up task."""
    plan = load_plan(run)
    limit = plan["limits"]["searches"]
    count = used(run)["searches"]
    if count >= limit:
        log_event(run, "evidence-search", "limit", task=task_id, used=count)
        raise LimitReached("search", count, limit)

    if task_id == "new":
        if not query or not scope:
            raise CollectError("a follow-up search needs --query and --scope")
        if scope not in SCOPES:
            raise CollectError(f"--scope must be one of {', '.join(SCOPES)}")
        n = len(follow_up_tasks(run)) + 1
        task_id = f"{FOLLOW_UP_PREFIX}{n:02d}"
    else:
        task = all_tasks(run, plan).get(task_id)
        if task is None:
            raise CollectError(f"task {task_id} is not in plan.json (use `new` for a follow-up)")
        if task["kind"] != "search":
            raise CollectError(f"task {task_id} is a page fetch; use `bizintel evidence fetch`")
        query = query or task["query"]
        scope = task["scope"]
    log_event(run, "evidence-search", "ok", task=task_id, scope=scope, query=query)
    return task_id, query, count + 1, limit


def record_fetch(run: Path, url: str, task_id: str | None) -> tuple[int, int]:
    plan = load_plan(run)
    limit = plan["limits"]["fetches"]
    count = used(run)["fetches"]
    if not url.startswith(("http://", "https://")):
        raise CollectError(f"not an http(s) URL: {url}")
    if task_id is not None and task_id not in all_tasks(run, plan):
        raise CollectError(f"task {task_id} is not in plan.json")
    if count >= limit:
        log_event(run, "evidence-fetch", "limit", task=task_id, url=url, used=count)
        raise LimitReached("page fetch", count, limit)
    log_event(run, "evidence-fetch", "ok", task=task_id, url=url)
    return count + 1, limit


def record_unreachable(run: Path, url: str, reason: str, task_id: str | None) -> None:
    if not reason.strip():
        raise CollectError("give a reason (e.g. 'HTTP 403', 'login wall', 'timeout')")
    log_event(run, "evidence-unreachable", "ok", task=task_id, url=url, reason=reason.strip())


def unreachable(run: Path) -> list[dict[str, Any]]:
    """Pages that could not be read, for Methodik (latest reason per URL)."""
    out: dict[str, dict[str, Any]] = {}
    for e in read_log(run):
        if e["step"] in ("evidence-unreachable",) or (
            e["step"] == "fetch-ad" and e["status"] == "unreachable"
        ):
            out[normalize_url(e["url"])] = {"url": e["url"], "reason": e.get("reason", "")}
    return list(out.values())


# --------------------------------------------------------------------------- add


def add_items(
    run: Path, items: list[dict[str, Any]], today: date
) -> tuple[list[Evidence], int, list[str]]:
    """Validate and store; returns (added, duplicates, notes). Raises `CollectError`."""
    plan = load_plan(run)
    tasks = all_tasks(run, plan)
    worked = {
        e.get("task")
        for e in read_log(run)
        if e["step"] in ("evidence-search", "evidence-fetch") and e["status"] == "ok"
    }
    job_ad_url = _job_ad_url(run)
    since = date.fromisoformat(plan["window"]["since"])

    parsed: list[EvidenceIn] = [EvidenceIn.model_validate(x) for x in items]
    problems: list[str] = []
    for i, item in enumerate(parsed):
        if item.task_id not in tasks:
            problems.append(f"item {i}: task {item.task_id} is not in the plan")
        elif item.task_id not in worked:
            problems.append(
                f"item {i}: no search or fetch was recorded for task {item.task_id}; "
                "run `bizintel evidence search|fetch` before using its results"
            )
        if item.published_date and item.published_date.earliest() > today:
            problems.append(f"item {i}: published_date {item.published_date} is in the future")
    if problems:
        raise CollectError("; ".join(problems))

    records, notes, skipped_job_ad = [], [], 0
    for item in parsed:
        if job_ad_url and normalize_url(item.url) == job_ad_url:
            skipped_job_ad += 1  # already source [0]
            continue
        data = item.model_dump(mode="json", exclude_none=True)
        data["scope"] = tasks[item.task_id]["scope"]
        if item.published_date is not None:
            data["published_date_seen"] = data["published_date"]
            data["date_method"] = "seen"
        data["retrieved_at"] = today.isoformat()
        if item.source_type is SourceType.REVIEW_SITE:
            data["kind"] = "review"
        records.append(data)

    added, dupes = add_evidence(run, records)
    for ev in added:
        if ev.published_date and _latest(ev.published_date) < since:
            notes.append(
                f"{ev.id} was published {ev.published_date}, before the window "
                f"({since:%d.%m.%Y}); use it as background only"
            )
    return added, dupes + skipped_job_ad, notes


def _latest(d: PartialDate) -> date:
    if d.day:
        return d.earliest()
    if d.month:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        return date.fromordinal(nxt.toordinal() - 1)
    return date(d.year, 12, 31)


def _job_ad_url(run: Path) -> str | None:
    path = run / "job_ad.json"
    if not path.exists():
        return None
    url = json.loads(path.read_text(encoding="utf-8")).get("url")
    return normalize_url(url) if url else None


# --------------------------------------------------------------------------- status


def status(run: Path) -> dict[str, Any]:
    plan = load_plan(run)
    tasks = all_tasks(run, plan)
    worked = {
        e.get("task")
        for e in read_log(run)
        if e["step"] in ("evidence-search", "evidence-fetch") and e["status"] == "ok"
    }
    evidence = load_evidence(run)
    per_scope = {s: 0 for s in SCOPES}
    for ev in evidence:
        if ev.scope in per_scope:
            per_scope[ev.scope] += 1
    open_tasks = [t["id"] for t in plan["tasks"] if t["id"] not in worked]
    u = used(run)
    return {
        "searches": f"{u['searches']}/{plan['limits']['searches']}",
        "fetches": f"{u['fetches']}/{plan['limits']['fetches']}",
        "evidence": len(evidence),
        "per_scope": per_scope,
        "open_tasks": open_tasks,
        "follow_ups": sorted(t for t in tasks if t.startswith(FOLLOW_UP_PREFIX)),
        "unreachable": unreachable(run),
    }
