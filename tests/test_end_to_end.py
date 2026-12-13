"""T-19: the whole pipeline, command by command, on the Lonza fixture (synthetic data).

Every step the skill runs is run here through `bizintel` itself; the files Claude Code would
write come from `tests/fixtures/e2e_lonza/`. At the end every step must be done in the run log,
the report must exist, and `list-runs` / `runs/index.html` must show it.
"""

import io
import json
import os
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_OK, main
from bizintel.pipeline import STEPS, audit
from bizintel.runs import read_log, write_json

FX = Path(__file__).parent / "fixtures" / "e2e_lonza"
DAY = date(2026, 12, 6)
REQUEST = "Lonza, Head S&OP Integrated Biologics"


class Run:
    def __init__(self, capsys, monkeypatch, base: Path):
        self.capsys, self.base = capsys, base
        write_json(base / "cfg.json", {"language": "en"})
        monkeypatch.setenv("BIZINTEL_CONFIG", str(base / "cfg.json"))
        monkeypatch.setattr(cli, "now_date", lambda: DAY)
        self.mp = monkeypatch
        self.path: Path | None = None
        self.outputs: dict[str, str] = {}

    def cmd(self, *argv: str, stdin: str | None = None, ok: bool = True) -> str:
        if stdin is not None:
            self.mp.setattr("sys.stdin", io.StringIO(stdin))
        code = main(list(argv))
        out = self.capsys.readouterr().out
        if ok:
            assert code == EXIT_OK, f"{' '.join(argv)}\n{out}"
        if "RUN " in out:
            self.path = Path(out.rsplit("RUN ", 1)[1].split("\n", 1)[0].strip())
        self.outputs[argv[0] if argv[0] != "check" else f"check {argv[1]}"] = out
        return out

    def put(self, name: str, data=None) -> None:
        assert self.path is not None
        if data is None:
            data = json.loads((FX / name).read_text("utf-8"))
        write_json(self.path / name, data)

    def load(self, name: str):
        assert self.path is not None
        return json.loads((self.path / name).read_text("utf-8"))


def later(path: Path, other: Path) -> None:
    """Verdicts must be newer than the file they judge."""
    t = other.stat().st_mtime + 1
    os.utime(path, (t, t))


def read_verdicts(out: str, prefix: str = "READ ") -> list[dict[str, str]]:
    claims = [
        line[len(prefix) :].split(" ", 1)[0].rstrip(":")
        for line in out.splitlines()
        if line.startswith(prefix)
    ]
    return [
        {"claim": c, "verdict": "supported", "reason": "the cited excerpt says this"}
        for c in claims
        if c
    ]


@pytest.fixture
def lonza(tmp_path, capsys, monkeypatch) -> Run:
    r = Run(capsys, monkeypatch, tmp_path)
    run_through(r, upto="render")
    return r


def run_through(r: Run, upto: str = "render") -> Run:
    """Run the skill's commands on the Lonza fixture, from `new-run` to `upto`."""
    pasted = (FX / "pasted.txt").read_text("utf-8")
    runs = str(r.base / "runs")
    # Step 1: request
    r.cmd("new-run", REQUEST, "--runs-dir", runs, "--paste", "-", stdin=pasted)
    r.put("intent.json")
    r.cmd("check", "intent", str(r.path))
    # Step 2: job ad
    r.put("job_ad.json")
    r.cmd("check", "job-ad", str(r.path))
    # Step 3: plan
    r.cmd("plan", str(r.path), "--sector", "Biotech")
    # Step 4: evidence (record each search, then add what it found)
    items = json.loads((FX / "evidence.json").read_text("utf-8"))
    for item in items:
        r.cmd("evidence", "search", str(r.path), item["task_id"])
        r.cmd("evidence", "add", str(r.path), stdin=json.dumps([item]))
    r.cmd("evidence", "fetch", str(r.path), "https://www.kununu.example/lonza", "--task", "F03")
    r.cmd(
        "evidence",
        "unreachable",
        str(r.path),
        "https://www.kununu.example/lonza",
        "HTTP 403",
        "--task",
        "F03",
    )
    r.cmd("evidence", "status", str(r.path))
    # Step 5: dates (no web access in tests)
    r.cmd("dates", str(r.path))
    # Step 6: signals
    r.put("signals.json")
    r.cmd("check", "signals", str(r.path))
    if upto == "check-signals":
        return r
    # Step 7: verify
    out = r.cmd("verify", str(r.path))
    r.put("verdicts.json", read_verdicts(out))
    later(r.path / "verdicts.json", r.path / "signals.json")
    r.cmd("verify", str(r.path), "--apply")
    # Steps 8 and 9
    r.cmd("rank", str(r.path))
    r.cmd("score", str(r.path))
    # Step 10: region
    r.put("sites.json")
    r.cmd("region", str(r.path))
    # Step 11: summary and narrative
    r.cmd("summary", str(r.path))
    r.put("narrative.json")
    out = r.cmd("check", "narrative", str(r.path), ok=False)
    if "PENDING" in out:
        r.put("narrative_verdicts.json", read_verdicts(out))
        later(r.path / "narrative_verdicts.json", r.path / "narrative.json")
        r.cmd("check", "narrative", str(r.path))
    # Step 12 to 14
    r.put("table.json")
    r.cmd("table", str(r.path))
    r.cmd("register", str(r.path))
    r.cmd("render", str(r.path))
    return r


def test_every_step_passes_and_is_logged(lonza):
    rows = audit(lonza.path)
    assert [r["key"] for r in rows] == [s.key for s in STEPS]
    assert all(r["state"] == "done" for r in rows), rows
    assert lonza.path.name.endswith("_Lonza")
    pdf = lonza.path / "BizIntel_Biotech_Lonza_Supply_Chain_Planning_Operations_Visp_2026-12-06.pdf"
    assert pdf.read_bytes().startswith(b"%PDF")
    out = lonza.cmd("status", str(lonza.path))
    steps = [line for line in out.splitlines() if line.startswith("STEP")]
    assert len(steps) == len(STEPS) and all(line.endswith(" done") for line in steps)
    assert "OK all steps done" in out


def test_report_content(lonza):
    page = next(lonza.path.glob("BizIntel_*.html")).read_text("utf-8")
    assert "Biotech Switzerland: Lonza" in page
    assert "Focus Supply Chain Planning and Operations · target region Visp, radius 10 km" in page
    assert "Lonza: Signals in Detail" in page
    assert "Watchlist: empty (only this run&#39;s company)" in page
    assert "Note: Alpenbio AG is not on the watchlist. It is listed as an alternative" in page
    assert "Could not be read: kununu.example." in page
    assert "Distances to sites are approximate." in page
    register = lonza.load("register.json")
    for q in register["quelle"].values():
        assert q["line"].replace("'", "&#39;") in page


def test_list_runs_and_index(lonza):
    out = lonza.cmd("list-runs", "--runs-dir", str(lonza.path.parent))
    row = f"ROW {lonza.path.name[:10]} Lonza, Head S&OP Integrated Biologics: rendered; "
    assert row in out
    index = (lonza.path.parent / "index.html").read_text("utf-8")
    pdf = next(lonza.path.glob("BizIntel_*.pdf")).name
    assert f'href="{lonza.path.name}/{pdf}"' in index
    assert "Lonza · Head S&amp;OP Integrated Biologics" in index


def test_render_refuses_a_skipped_step(lonza):
    log = lonza.path / "run_log.jsonl"
    lines = [e for e in read_log(lonza.path) if e["step"] != "dates"]
    log.write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")
    out = lonza.cmd("render", str(lonza.path), ok=False)
    assert "ERROR earlier steps are not done: step 5 dates is missing" in out
    status = lonza.cmd("status", str(lonza.path))
    assert "NEXT step 5: dates" in status


def test_a_step_run_again_makes_later_steps_stale(lonza):
    lonza.cmd("region", str(lonza.path))
    rows = {r["key"]: r for r in audit(lonza.path)}
    assert rows["region"]["state"] == "done"
    assert rows["summary"]["state"] == "stale"
    out = lonza.cmd("render", str(lonza.path), ok=False)
    assert "step 11 summary is stale" in out


def test_list_runs_shows_a_run_waiting_for_an_answer(tmp_path, capsys, monkeypatch):
    r = Run(capsys, monkeypatch, tmp_path)
    runs = tmp_path / "runs"
    r.cmd("new-run", "a pharma company in Basel", "--runs-dir", str(runs))
    r.put(
        "intent.json",
        {
            "company": None,
            "role_title": None,
            "function_focus": [],
            "region": "Basel",
            "job_ad_source": "none",
            "ad_reference": None,
            "request_language": "en",
            "clarification_question": "Which company do you mean?",
        },
    )
    out = r.cmd("check", "intent", str(r.path), ok=False)
    assert "QUESTION Which company do you mean?" in out
    out = r.cmd("list-runs", "--runs-dir", str(runs))
    assert ": waiting for an answer" in out
    status = r.cmd("status", str(r.path))
    assert "STEP  1/15 check-intent     failed (last status: question)" in status
    assert "NEXT step 1: check-intent (request)" in status
    assert "waiting for an answer" in (runs / "index.html").read_text("utf-8")


def test_list_runs_without_runs(tmp_path, capsys, monkeypatch):
    r = Run(capsys, monkeypatch, tmp_path)
    out = r.cmd("list-runs", "--runs-dir", str(tmp_path / "none"))
    assert "OK no runs yet" in out
