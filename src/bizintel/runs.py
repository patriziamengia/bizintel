"""Run folders (T-04b).

Every check lives in its own folder under `runs/` (or `BIZINTEL_RUNS_DIR`). Claude Code writes its
hand-over files there; the toolbox validates them and keeps a run log.

A new run starts as `runs/<YYYY-MM-DD>_<HHMMSS>/` because the company isn't known yet. Once
`check intent` knows the company, the folder is renamed once to `runs/<YYYY-MM-DD>_<Company>/`
(with `-2`, `-3`, … if that name is taken) and the new path is printed.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RUNS_ENV_VAR = "BIZINTEL_RUNS_DIR"
REQUEST_FILE = "request.json"
PASTE_FILE = "pasted.txt"
LOG_FILE = "run_log.jsonl"

_TIME_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}(-\d+)?$")


class RunError(Exception):
    """A run folder is missing or incomplete."""


def runs_dir(path: str | os.PathLike[str] | None = None) -> Path:
    return Path(path) if path is not None else Path(os.environ.get(RUNS_ENV_VAR, "runs"))


def slugify(name: str) -> str:
    """`Nestlé S.A.` → `Nestle-S-A`; keeps case, ASCII only, safe as a folder name."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-")
    return slug[:60] or "run"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.name}-{n}")).exists():
        n += 1
    return candidate


def _now() -> datetime:
    return datetime.now(UTC).astimezone()


def new_run(
    request: str,
    *,
    pasted_text: str | None = None,
    lang: str | None = None,
    radius_km: int | None = None,
    base: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> Path:
    """Create a run folder with the request (and pasted ad) and return its path."""
    now = now or _now()
    root = runs_dir(base)
    root.mkdir(parents=True, exist_ok=True)
    run = _unique(root / f"{now:%Y-%m-%d_%H%M%S}")
    run.mkdir()
    pasted_text = (pasted_text or "").strip() or None
    record = {
        "request": (request or "").strip(),
        "has_paste": pasted_text is not None,
        "lang": lang,
        "radius_km": radius_km,
        "created_at": now.isoformat(timespec="seconds"),
    }
    write_json(run / REQUEST_FILE, record)
    if pasted_text:
        (run / PASTE_FILE).write_text(pasted_text + "\n", encoding="utf-8")
    log_event(run, "new-run", "ok", now=now)
    return run


def require_run(run: str | os.PathLike[str]) -> Path:
    path = Path(run)
    if not (path / REQUEST_FILE).is_file():
        raise RunError(f"{path} is not a run folder (no {REQUEST_FILE}); start with `new-run`")
    return path


def load_request(run: Path) -> dict[str, Any]:
    return json.loads((run / REQUEST_FILE).read_text(encoding="utf-8"))


def load_paste(run: Path) -> str | None:
    p = run / PASTE_FILE
    return p.read_text(encoding="utf-8").strip() or None if p.exists() else None


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def log_event(
    run: Path, step: str, status: str, *, now: datetime | None = None, **detail: Any
) -> None:
    """Append one line to the run log. Methodik values are read from here, not from Claude."""
    entry = {"ts": (now or _now()).isoformat(timespec="seconds"), "step": step, "status": status}
    entry.update(detail)
    with (run / LOG_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log(run: Path) -> list[dict[str, Any]]:
    p = run / LOG_FILE
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


def name_after_company(run: Path, company: str) -> Path:
    """Rename a time-named run folder to `<date>_<Company>` once; return the (new) path."""
    if not _TIME_NAME.match(run.name):
        return run  # already named
    target = _unique(run.with_name(f"{run.name[:10]}_{slugify(company)}"))
    run.rename(target)
    return target
