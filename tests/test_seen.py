"""T-20: follow-up runs, seen signals and `bizintel add`."""

import json
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli, seen
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.config import load_config
from bizintel.pipeline import audit
from bizintel.runs import read_log, write_json
from reference_run import build_reference_run
from test_end_to_end import Run, run_through

URLS = {
    "E1": "https://news.example/a",
    "E2": "https://news.example/b?utm_source=x",
    "E3": "https://news.example/c",
}


def signal(sid="G1", evidence=("E1", "E2"), **change):
    s = {
        "id": sid,
        "category": "products_expansion",
        "headline": "New line in Visp",
        "event_date": "2026-10-14",
        "facts": [{"text": "A fact.", "evidence": list(evidence)}],
        "job_implication": {"text": "An implication.", "evidence": ["E1"]},
    }
    return {**s, **change}


@pytest.fixture
def db(tmp_path) -> Path:
    path = tmp_path / "seen.db"
    seen.record("Lonza", "2026-12-06_Lonza", "2026-12-06", [signal()], URLS.values(), URLS, path)
    return path


# --------------------------------------------------------------------------- store


def test_same_event_is_seen(db):
    found = seen.already_reported("Lonza", [signal("G7")], URLS, "2026-12-20_Lonza", db)
    assert found == {
        "G7": {"run": "2026-12-06_Lonza", "reported_on": "2026-12-06", "why": "same event"}
    }


def test_rewritten_signal_with_the_same_sources_is_seen(db):
    rewritten = signal("G2", headline="Visp: CHF 500 million line", event_date="2026-10")
    found = seen.already_reported("Lonza", [rewritten], URLS, "2026-12-20_Lonza", db)
    assert found["G2"]["why"] == "same sources"


def test_signal_with_a_new_source_is_new(db):
    newer = signal("G3", evidence=("E1", "E3"), event_date="2026-12-15")
    urls = {**URLS, "E3": "https://news.example/new"}
    assert seen.already_reported("Lonza", [newer], urls, "2026-12-20_Lonza", db) == {}


def test_a_run_is_never_filtered_against_itself(db):
    assert seen.already_reported("Lonza", [signal()], URLS, "2026-12-06_Lonza", db) == {}


def test_other_company_is_not_affected(db):
    assert seen.already_reported("Lonza Group AG", [signal()], URLS, "x", db)  # same company
    assert seen.already_reported("Roche", [signal()], URLS, "x", db) == {}


def test_recording_twice_adds_nothing(db):
    again = seen.record(
        "Lonza", "2026-12-06_Lonza", "2026-12-06", [signal()], URLS.values(), URLS, db
    )
    assert again == (0, 0)


def test_no_store_no_filter(tmp_path):
    assert seen.already_reported("Lonza", [signal()], URLS, "x", tmp_path / "none.db") == {}


# --------------------------------------------------------------------------- follow-up run


def test_second_run_on_the_same_evidence_has_no_new_signals(tmp_path, capsys, monkeypatch):
    r = Run(capsys, monkeypatch, tmp_path)
    run_through(r)
    first = r.path
    assert "OK seen: 4 signals" in r.outputs["render"]
    assert (tmp_path / "seen_signals.db").exists()  # next to the config file

    run_through(r, upto="check-signals")
    second = r.path
    assert second != first
    out = r.outputs["check signals"]
    for sid in ("G1", "G2", "G3", "G4"):
        assert f"SEEN {sid}: already reported on 06.12.2026" in out
    assert "OK signals: 0 (none)" in out
    assert "NOTE no new signals: all 4 were reported in an earlier briefing." in out
    assert json.loads((second / "signals.json").read_text("utf-8"))["signals"] == []
    seen_log = [e for e in read_log(second) if e["status"] == "seen"]
    assert [e["signal"] for e in seen_log] == ["G1", "G2", "G3", "G4"]

    rows = audit(second)
    assert {r["state"] for r in rows[6:]} == {"skipped"}
    status = r.cmd("status", str(second))
    assert "OK no new signals since the last briefing" in status
    out = r.cmd("render", str(second), ok=False)
    assert "ERROR no new signals since the last briefing" in out
    listing = r.cmd("list-runs", "--runs-dir", str(second.parent))
    assert ": no new signals" in listing and ": rendered" in listing


def test_follow_up_plan_starts_at_the_rendered_run(tmp_path, capsys, monkeypatch):
    r = Run(capsys, monkeypatch, tmp_path)
    run_through(r)
    first = r.path.name[:10]  # the folder carries the real date of the first run
    monkeypatch.setattr(cli, "now_date", lambda: date(2027, 1, 10))  # a later run
    run_through(r, upto="check-signals")
    plan = json.loads((r.path / "plan.json").read_text("utf-8"))
    assert plan["window"] == {"kind": "since_last_run", "since": first, "until": "2027-01-10"}
    # The old events are already reported; the seen filter names them, not the window check.
    assert "SEEN G1" in r.outputs["check signals"]


def test_cover_and_methodik_say_what_was_left_out(tmp_path, monkeypatch, capsys):
    run = build_reference_run(tmp_path, monkeypatch, capsys)
    plan = json.loads((run / "plan.json").read_text("utf-8"))
    plan["window"] = {"kind": "since_last_run", "since": "2026-11-29", "until": "2026-12-06"}
    write_json(run / "plan.json", plan)
    lines = (run / "run_log.jsonl").read_text("utf-8").splitlines()
    for i, line in enumerate(lines):
        e = json.loads(line)
        if e["step"] == "check-signals" and e["status"] == "ok":
            lines[i] = json.dumps({**e, "signals": 15, "seen": 2})
    (run / "run_log.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert main(["render", str(run), "--no-pdf"]) == EXIT_OK
    capsys.readouterr()
    page = next(run.glob("BizIntel_*.html")).read_text("utf-8")
    assert (
        "Folgelauf: nur neue Signale seit dem Lauf vom 29.11.2026; "
        "2 bereits gemeldete Signale ausgelassen"
    ) in page
    assert "2 Signale wurden bereits in einem früheren Bericht gemeldet und ausgelassen." in page


# --------------------------------------------------------------------------- add


def add(capsys, *argv) -> tuple[int, str]:
    code = main(["add", *argv])
    return code, capsys.readouterr().out


def test_add_company_to_the_watchlist(tmp_path, capsys, monkeypatch):
    cfg = tmp_path / "cfg.json"
    write_json(cfg, {"language": "de", "watchlist": [{"company": "Roche", "aliases": ["ROG"]}]})
    monkeypatch.setenv("BIZINTEL_CONFIG", str(cfg))
    code, out = add(capsys, "Takeda", "--subsidiary", "Takeda Pharma AG")
    assert code == EXIT_OK
    assert "OK added Takeda to the watchlist with Takeda Pharma AG" in out
    watch = load_config(cfg).watchlist
    assert [w.company for w in watch] == ["Roche", "Takeda"]
    assert watch[1].subsidiaries == ["Takeda Pharma AG"]
    assert load_config(cfg).language == "de"  # the rest of the config is kept

    code, out = add(capsys, "rog")
    assert code == EXIT_OK and "NOTE rog is already on the watchlist (as Roche)" in out
    code, out = add(capsys, "  ")
    assert code == EXIT_ERROR and "ERROR give a company name" in out
    assert len(load_config(cfg).watchlist) == 2


def test_added_company_is_searched_with_its_names(tmp_path, capsys, monkeypatch):
    r = Run(capsys, monkeypatch, tmp_path)
    add(capsys, "Lonza", "--alias", "Lonza Group")
    run_through(r, upto="check-signals")
    plan = json.loads((r.path / "plan.json").read_text("utf-8"))
    assert "Lonza Group" in plan["names"]
