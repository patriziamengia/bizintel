"""T-09: `bizintel check signals` against the schema and the evidence store."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.research_plan import build_plan
from bizintel.runs import read_log, write_json

FX = Path(__file__).parent / "fixtures" / "signals"
TODAY = date(2026, 12, 12)


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: TODAY)
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    intent = {
        "company": "Roche",
        "function_focus": ["Supply Chain Planning"],
        "region": "Basel",
        "job_ad_source": "none",
        "request_language": "en",
    }
    write_json(path / "intent.json", intent)
    plan = build_plan(
        intent=intent,
        job_ad=None,
        names=[],
        sector="Pharma",
        target={"name": "Basel", "origin": "config", "lat": None, "lon": None, "radius_km": 10},
        limits={"searches": 40, "fetches": 20},
        today=TODAY,
        previous_run=None,
    )
    write_json(path / "plan.json", plan)
    shutil.copy(FX / "evidence.jsonl", path / "evidence.jsonl")
    return path


def use(run, name):
    shutil.copy(FX / name, run / "signals.json")


def check(run, capsys):
    code = main(["check", "signals", str(run)])
    return code, capsys.readouterr().out


def stored(run):
    return json.loads((run / "signals.json").read_text(encoding="utf-8"))["signals"]


def test_valid_signals_pass(run, capsys):
    use(run, "signals_valid.json")
    code, out = check(run, capsys)
    assert code == EXIT_OK
    assert "OK signals: 2 (funding_ma_finance 1, leadership_hiring 1)" in out
    assert [s["id"] for s in stored(run)] == ["G1", "G2"]
    assert read_log(run)[-1]["status"] == "ok"


def test_every_problem_is_listed(run, capsys):
    use(run, "signals_problems.json")
    code, out = check(run, capsys)
    assert code == EXIT_ERROR
    errors = [ln for ln in out.splitlines() if ln.startswith("ERROR")]
    expected = [
        "G1 facts[1]: no evidence ids; every claim needs a source",
        "G1 facts[2]: unknown evidence ids: E99",
        "G2 event_date: event 03.2025 is older than the window (since 12.12.2025)",
        "G3 job_implication: no evidence ids",
        "G4 category:",
        "G4 facts:",
        "G1 (2nd) id: duplicate signal id",
    ]
    for text in expected:
        assert any(text in e for e in errors), f"missing: {text}\n{out}"
    # the file is left as written, for the skill to fix
    assert len(stored(run)) == 5


def test_second_failure_drops_and_logs(run, capsys):
    use(run, "signals_problems.json")
    check(run, capsys)
    code, out = check(run, capsys)  # resubmitted without fixing
    assert code == EXIT_OK
    kept = stored(run)
    assert [s["id"] for s in kept] == ["G1"]
    assert len(kept[0]["facts"]) == 1  # only the fact with a valid source is left
    dropped = [e for e in read_log(run) if e["status"] == "dropped"]
    whats = [d["what"] for d in dropped]
    assert {
        "G1 facts[1]",
        "G1 facts[2]",
        "signal G2",
        "signal G3",
        "signal G4",
        "signal G1 (2nd)",
    } <= set(whats)
    assert all(d["reason"] for d in dropped)
    assert "DROPPED signal G2: G2 event_date: event 03.2025 is older than the window" in out
    assert "OK signals: 1" in out


def test_fixing_after_the_first_failure_keeps_everything(run, capsys):
    use(run, "signals_problems.json")
    check(run, capsys)
    use(run, "signals_valid.json")
    code, out = check(run, capsys)
    assert code == EXIT_OK and "DROPPED" not in out
    assert len(stored(run)) == 2


def test_month_precision_inside_window_is_fine(run, capsys):
    data = json.loads((FX / "signals_valid.json").read_text(encoding="utf-8"))
    data["signals"][0]["event_date"] = "2025-12"  # December 2025 overlaps the window
    write_json(run / "signals.json", data)
    assert check(run, capsys)[0] == EXIT_OK


def test_future_event_rejected(run, capsys):
    data = json.loads((FX / "signals_valid.json").read_text(encoding="utf-8"))
    data["signals"][0]["event_date"] = "2027-01"
    write_json(run / "signals.json", data)
    code, out = check(run, capsys)
    assert code == EXIT_ERROR and "is in the future" in out


def test_more_than_three_facts_rejected(run, capsys):
    data = json.loads((FX / "signals_valid.json").read_text(encoding="utf-8"))
    fact = data["signals"][0]["facts"][0]
    data["signals"][0]["facts"] = [fact] * 4
    write_json(run / "signals.json", data)
    code, out = check(run, capsys)
    assert code == EXIT_ERROR and "G1 facts:" in out


@pytest.mark.parametrize(
    ("content", "message"),
    [("{broken", "not valid JSON"), ('[{"id": "G1"}]', 'must be {"signals": [ ... ]}')],
)
def test_bad_file(run, capsys, content, message):
    (run / "signals.json").write_text(content, encoding="utf-8")
    code, out = check(run, capsys)
    assert code == EXIT_ERROR and message in out


def test_missing_file(run, capsys):
    code, out = check(run, capsys)
    assert code == EXIT_ERROR and "signals.json is missing" in out
