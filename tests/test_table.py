"""T-15: opportunity priority table."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.geo import resolve_target
from bizintel.runs import read_log, write_json
from bizintel.scoring import load_rules, score_signals
from bizintel.table import concrete, domains_in, role_supported, window_label

FX = Path(__file__).parent / "fixtures"
DAY = date(2026, 12, 6)
ZURICH = {"name": "Zürich", "origin": "request", "lat": None, "lon": None, "radius_km": 10}


def test_window_labels():
    assert window_label({"min_days": 0, "max_days": 90}, "de") == "0 bis 90 T."
    assert window_label({"min_days": 90, "max_days": 180}, "en") == "90–180 days"
    assert window_label(None, "de") == "laufend"


def test_roles_must_share_a_word_with_the_claims():
    assert role_supported("Integrationscontroller:in", "Integrationscontrolling, Konsolidierung")
    assert role_supported("Finance Process Lead", "Finance Process Leads")
    assert role_supported("M&A Finance", "Konzern M&A, Group Reporting")
    assert not role_supported("IT Integration Lead", "Mitarbeitende")  # no "IT" hidden in words
    assert not role_supported("Tax Manager", "Steuerabteilung")


@pytest.mark.parametrize(
    ("action", "ok"),
    [
        ("Auf careers.roche.com nach 'ASPIRE' filtern", True),
        ("Diese Woche bewerben", True),
        ("Job Alert setzen", True),
        ("Stellen in Rotkreuz beobachten", True),
        ("Group Tax und Treasury Basel im Blick behalten", True),
        ("Pharma Finance Business Partnering Rollen beobachten", False),
        ("Keep an eye on developments", False),
    ],
)
def test_actions_must_be_concrete(action, ok):
    assert concrete(action, [], ["Roche"]) is ok


def test_domains():
    assert domains_in("Auf careers.roche.com und https://jobs.takeda.com/zurich prüfen") == [
        "careers.roche.com",
        "jobs.takeda.com",
    ]
    assert domains_in("Bau 51, CHF 1,4 Mrd.") == []


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    cfg = tmp_path / "cfg.json"
    write_json(cfg, {"language": "de", "watchlist": [{"company": "Roche"}]})
    monkeypatch.setenv("BIZINTEL_CONFIG", str(cfg))
    monkeypatch.setattr(cli, "now_date", lambda: DAY)
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(
        path / "plan.json",
        {
            "company": "Roche",
            "names": ["Roche"],
            "function_focus": ["IT", "Finance"],
            "region": ZURICH,
        },
    )
    shutil.copy(FX / "region" / "evidence.jsonl", path / "evidence.jsonl")
    shutil.copy(FX / "region" / "sites.json", path / "sites.json")
    doc = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    scored = score_signals(
        signals, ["IT", "Finance"], "Zürich", DAY, load_rules(), resolve_target(ZURICH)
    )
    write_json(
        path / "signals.json",
        {
            "verified": {"hash": "x"},
            "ranked": {"merged": 0},
            "scored": {"HOCH": 3},
            "signals": scored,
        },
    )
    assert main(["region", str(path)]) == EXIT_OK
    capsys.readouterr()
    return path


def table(run, change=None):
    data = json.loads((FX / "table" / "table.json").read_text("utf-8"))
    if change:
        change(data)
    write_json(run / "table.json", data)


def checked(run):
    return json.loads((run / "table_checked.json").read_text("utf-8"))


def test_table_rows_link_to_signals_and_sources(run, capsys):
    table(run)
    assert main(["table", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK table: 8 rows" in out
    doc = checked(run)
    rows = doc["rows"]
    assert [r["ref"] for r in rows] == ["G9", "G6", "G1", "G11", "G10", "G13", "P1", "P2"]
    for r in rows:  # every row links back to a signal (or its Plan B entry) and its sources
        assert r["link"] and r["claims"] and r["sources"]
        if r["ref"].startswith("G"):
            assert r["link"] == {"signal": r["ref"]}
            assert f"{r['ref']}.job_implication" in r["claims"]
    aspire = rows[0]
    assert (aspire["priority"], aspire["company"], aspire["window"]) == (
        "HOCH",
        "Roche",
        "0 bis 90 T.",
    )
    assert aspire["sources"][:2] == ["E14", "E16"]
    assert rows[-1]["window"] == "laufend" and rows[-1]["priority"] == "MITTEL"
    # the table's Quelle: line: the first source of each row
    assert doc["sources"] == list(dict.fromkeys(r["sources"][0] for r in rows))


def test_unbacked_roles_are_dropped(run, capsys):
    table(run)
    main(["table", str(run)])
    out = capsys.readouterr().out
    assert "DROPPED rows[2] G1 role: 'M&A Finance' shares no word with its claims" in out
    assert "DROPPED rows[6] P1 role: 'Category Management' shares no word with its claims" in out
    g1 = next(r for r in checked(run)["rows"] if r["ref"] == "G1")
    assert g1["roles"] == ["Integrationscontroller:in", "IT Integration Lead (Diagnostics)"]
    assert any(e["status"] == "dropped" for e in read_log(run) if e["step"] == "table")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["rows"].pop(0), "G9: HOCH signal without a row"),
        (lambda d: d["rows"].append({**d["rows"][0], "ref": "G8"}), "TIEF signals are information"),
        (lambda d: d["rows"].append(d["rows"][0]), "G9 has a row already"),
        (lambda d: d["rows"][0].update(ref="G99"), "no such signal"),
        (lambda d: d["rows"][6].update(ref="P9"), "no such Plan B employer"),
        (
            lambda d: d["rows"][4].update(
                action="Pharma Finance Business Partnering Rollen beobachten"
            ),
            "rows[4] G11: action is not concrete",
        ),
        (
            lambda d: d["rows"][0].update(action="Auf jobs.example-pharma.ch bewerben"),
            "website jobs.example-pharma.ch in the action is not a source of this run",
        ),
        (lambda d: d["rows"][5].update(roles=["Marketing"]), "none of its roles is backed"),
    ],
)
def test_table_problems(run, capsys, change, message):
    table(run, change)
    assert main(["table", str(run)]) == EXIT_ERROR
    assert message in capsys.readouterr().out
    assert not (run / "table_checked.json").exists()


def test_english_windows(run, capsys, tmp_path):
    write_json(tmp_path / "cfg.json", {"language": "en"})
    table(run)
    assert main(["table", str(run)]) == EXIT_OK
    rows = checked(run)["rows"]
    assert rows[0]["window"] == "0–90 days" and rows[-1]["window"] == "ongoing"
