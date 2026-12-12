"""T-10: citation verifier. No unverified claim reaches the report."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.evidence import Evidence
from bizintel.research_plan import build_plan
from bizintel.runs import read_log, write_json
from bizintel.verify import check_claim, extract_dates, extract_names, extract_numbers

FX = Path(__file__).parent / "fixtures" / "signals"
TODAY = date(2026, 12, 12)


def ev(excerpt, title="Headline", published="2026-12-09", eid="E1", publisher="cash"):
    return Evidence(
        id=eid,
        url="https://x.ch/a",
        title=title,
        publisher=publisher,
        excerpt=excerpt,
        published_date=published,
        retrieved_at=TODAY,
    )


def status(text, *cited, kind="fact"):
    return check_claim("G1.facts[0]", "G1", kind, text, list(cited), {"roche", "basel"})


# --------------------------------------------------------------------------- figures


def test_wrong_figure_fails():
    r = status(
        "The deal is worth USD 1.54 billion.", ev("the deal's value is upwards of $1.45 billion")
    )
    assert r.status == "fail"
    assert r.reasons == ["figure '1.54 billion' is not in the cited excerpts"]


@pytest.mark.parametrize(
    ("claim", "excerpt"),
    [
        ("The deal is worth USD 1.45 billion.", "upwards of $1.45 billion"),
        ("The deal is worth USD 1,450 million.", "upwards of $1.45 billion"),
        ("Roche investiert CHF 1,45 Mrd.", "Roche invests CHF 1.45 billion"),
        ("Rund 1'000 Stellen fallen weg.", "about 1,000 jobs will go"),
        ("Rund 1000 Stellen fallen weg.", "rund 1.000 Stellen"),
        ("The share rose 24 % in a year.", "Aktie (ROP.SW): +24 % in 12 Monaten"),
        ("Novartis cuts 2000 jobs.", "Novartis streicht 2000 Stellen"),
    ],
)
def test_figures_written_differently_pass(claim, excerpt):
    assert status(claim, ev(excerpt)).status == "pass"


def test_percent_is_not_a_plain_number():
    assert status("Sales rose 24 %.", ev("Sales of 24 million")).status == "fail"


def test_figure_from_a_second_cited_source():
    r = status(
        "Roche buys Progentos for USD 1.45 billion.",
        ev("Roche übernimmt Progentos"),
        ev("$1.45 billion", eid="E2"),
    )
    assert r.status == "pass"


# --------------------------------------------------------------------------- dates


def test_wrong_date_fails():
    r = status(
        "Mr Wright joined the board on 15.11.2026.",
        ev("Neu: Richard John Wright (Mitglied des Verwaltungsrates)", published="2026-11-05"),
    )
    assert r.status == "fail"
    assert "date 15.11.2026 is not in the cited sources" in r.reasons


def test_date_equal_to_publication_date_passes():
    r = status(
        "Roche is acquiring Progentos Therapeutics (09.12.2026).",
        ev("Roche übernimmt Progentos Therapeutics", published="2026-12-09"),
    )
    assert r.status == "pass"


def test_date_in_excerpt_any_format():
    r = status(
        "The plant opens on 4 March 2027.", ev("Eröffnung am 04.03.2027", published="2026-12-01")
    )
    assert r.status == "pass"


def test_month_claim_matches_day_in_source():
    assert (
        status("In December 2026 Roche bought Progentos.", ev("Roche übernimmt Progentos")).status
        == "pass"
    )


def test_year_in_claim_must_be_in_source():
    r = status("Novartis will cut the jobs by 2028.", ev("Novartis streicht bis Ende 2027 Stellen"))
    assert r.status == "fail"


# --------------------------------------------------------------------------- names


def test_unknown_name_needs_reading():
    r = status(
        "Roche agreed to acquire PathAI, with Thomas Schinecker leading the integration.",
        ev("Roche enters into a definitive merger agreement to acquire PathAI"),
    )
    assert r.status == "read"
    assert r.reasons == ["name 'Thomas Schinecker' is not in the cited excerpts"]


def test_names_found_with_hyphen_and_publisher():
    r = status(
        "Richard John Wright joined Hoffmann-La Roche Ltd (SHAB).",
        ev("Neu: Richard John Wright", title="Hoffmann - La Roche Ltd, Basel", publisher="SHAB"),
    )
    assert r.status == "pass"


def test_claim_without_details_needs_reading():
    r = status("Roche wants to grow in diagnostics.", ev("Roche enters diagnostics"))
    assert r.status == "read"


def test_window_days_in_implication_are_not_figures():
    r = status(
        "Planning roles in Basel within 0–90 days, then 6 months later more.",
        ev("Roche in Basel"),
        kind="job_implication",
    )
    assert r.status == "read"


def test_job_implication_always_read():
    r = status("Planning roles in Basel.", ev("Roche in Basel"), kind="job_implication")
    assert r.status == "read"


def test_extractors():
    assert extract_dates("am 9. Dezember 2026 und 12.2026")[0] == [(2026, 12, 9), (2026, 12, None)]
    assert [n for _, n in extract_numbers("CHF 1,45 Mrd. und 3 Mio.")] == [
        (1.45e9, "num"),
        (3e6, "num"),
    ]
    assert extract_names("Roche named Jane Doe as head. The CEO said", {"roche"}) == ["Jane Doe"]


# --------------------------------------------------------------------------- command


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
    shutil.copy(FX / "signals_verify.json", path / "signals.json")
    assert main(["check", "signals", str(path)]) == EXIT_OK
    capsys.readouterr()
    return path


def verdicts(run, items):
    write_json(run / "verdicts.json", items)


ALL_READ = [
    {
        "claim": "G1.job_implication",
        "verdict": "supported",
        "reason": "acquisition of a US biotech",
    },
    {"claim": "G2.job_implication", "verdict": "supported", "reason": "board change only"},
    {"claim": "G3.facts[0]", "verdict": "not_supported", "reason": "no CEO named in E4"},
    {
        "claim": "G3.job_implication",
        "verdict": "not_supported",
        "reason": "E4 says nothing about Basel roles",
    },
]


def test_verify_lists_fail_and_read(run, capsys):
    assert main(["verify", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK verify: 9 claims: 3 pass, 2 fail, 4 to read" in out
    assert "FAIL G1.facts[1]: figure '1.54 billion' is not in the cited excerpts" in out
    assert "FAIL G2.facts[0]: date 15.11.2026 is not in the cited sources" in out
    assert "READ G3.facts[0] [E4]:" in out


def test_wrong_figure_is_removed_and_logged(run, capsys):
    main(["verify", str(run)])
    verdicts(run, ALL_READ)
    assert main(["verify", str(run), "--apply"]) == EXIT_OK
    out = capsys.readouterr().out
    data = json.loads((run / "signals.json").read_text(encoding="utf-8"))
    assert data["verified"]["claims_removed"] == 6
    kept = {s["id"]: s for s in data["signals"]}
    assert list(kept) == ["G1"]  # G2: no fact left; G3: implication not supported
    texts = [f["text"] for f in kept["G1"]["facts"]]
    assert not any("1.54" in t for t in texts)
    assert any("1,450 million" in t for t in texts)  # same amount, written differently
    removed = [e for e in read_log(run) if e["step"] == "verify" and e["status"] == "removed"]
    assert {r["claim"] for r in removed} == {
        "G1.facts[1]",
        "G2.facts[0]",
        "G2",
        "G3.facts[0]",
        "G3.job_implication",
        "G3",
    }
    assert all(r["reason"] for r in removed)
    assert "REMOVED G1.facts[1]: figure '1.54 billion'" in out


def test_apply_refuses_without_every_verdict(run, capsys):
    main(["verify", str(run)])
    verdicts(run, ALL_READ[:2])
    assert main(["verify", str(run), "--apply"]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "no verdict yet for: G3.facts[0], G3.job_implication" in out
    assert "verified" not in json.loads((run / "signals.json").read_text(encoding="utf-8"))


def test_apply_refuses_if_signals_changed(run, capsys):
    main(["verify", str(run)])
    data = json.loads((run / "signals.json").read_text(encoding="utf-8"))
    data["signals"][0]["facts"][0]["text"] = "Roche is buying Progentos for USD 9 billion."
    write_json(run / "signals.json", data)
    verdicts(run, ALL_READ)
    assert main(["verify", str(run), "--apply"]) == EXIT_ERROR
    assert "changed after `bizintel verify`" in capsys.readouterr().out


def test_bad_verdicts(run, capsys):
    main(["verify", str(run)])
    verdicts(run, [{"claim": "G9.facts[0]", "verdict": "supported", "reason": "abc"}])
    assert main(["verify", str(run), "--apply"]) == EXIT_ERROR
    assert "don't exist: G9.facts[0]" in capsys.readouterr().out
    verdicts(run, [{"claim": "G1.facts[0]", "verdict": "maybe", "reason": "abc"}])
    assert main(["verify", str(run), "--apply"]) == EXIT_ERROR


def test_verify_needs_checked_signals(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")])
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(path / "plan.json", {"tasks": [], "limits": {}, "window": {}})
    assert main(["verify", str(path)]) == EXIT_ERROR
    assert "check signals` first" in capsys.readouterr().out


def test_percent_before_space_or_full_stop():
    # T-14 found "8% zu" read as a plain 8: a percentage must only match a percentage
    assert extract_numbers("um rund 8% zu konstanten Kursen.") == [("8%", (8.0, "pct"))]
    assert extract_numbers("wuchs um 6%.") == [("6%", (6.0, "pct"))]
    r = status("Roche grew 8% in 2026.", ev("Roche grew 6% in 2026, with 8 new sites."))
    assert r.status == "fail"
