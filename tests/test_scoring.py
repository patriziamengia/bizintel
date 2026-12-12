"""T-12: priority scoring and time windows. Rules come from a file; the sample's split holds."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.runs import read_log, write_json
from bizintel.scoring import (
    classify_place,
    find_terms,
    load_rules,
    score_signal,
    score_signals,
)

FX = Path(__file__).parent / "fixtures" / "scoring"
REPORT_DAY = date(2026, 12, 6)
FOCUS = ["IT", "Finance"]


def reference():
    doc = json.loads((FX / "reference_signals.json").read_text("utf-8"))
    expected = {s["id"]: s["expected"] for s in doc["signals"]}
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    return signals, expected


def by_headline(scored, start):
    return next(s for s in scored if s["headline"].startswith(start))


# --------------------------------------------------------------------------- sample split


def test_reference_split_is_reproduced():
    signals, expected = reference()
    scored = score_signals(signals, FOCUS, "Zürich", REPORT_DAY, load_rules())
    assert {s["id"]: s["priority"] for s in scored} == expected
    counts = [sum(s["priority"] == p for s in scored) for p in ("HOCH", "MITTEL", "TIEF")]
    assert counts == [3, 5, 7]  # "15 neue Signale · 3 HOCH · 5 MITTEL · 7 TIEF"


def test_named_examples_from_the_backlog():
    signals, _ = reference()
    scored = score_signals(signals, FOCUS, "Zürich", REPORT_DAY, load_rules())
    aspire = by_headline(scored, "ASPIRE")
    assert aspire["priority"] == "HOCH"
    assert "location-independent role possible" in aspire["score"]["reasons"]
    us_ceo = by_headline(scored, "Neuer CEO Roche Diagnostics North America")
    assert us_ceo["priority"] == "TIEF"
    assert "abroad only: USA (at most TIEF)" in us_ceo["score"]["reasons"]


def test_sorted_hoch_first_then_newest():
    signals, _ = reference()
    scored = score_signals(signals, FOCUS, "Zürich", REPORT_DAY, load_rules())
    assert [s["priority"] for s in scored[:4]] == ["HOCH", "HOCH", "HOCH", "MITTEL"]
    assert [s["id"] for s in scored[:3]] == ["G6", "G9", "G1"]  # 10.2026, 10.08., 07.05.


def test_reasons_are_stored():
    signals, _ = reference()
    score = score_signal(signals[0], FOCUS, "Zürich", REPORT_DAY, load_rules())
    assert score["reasons"][0] == "window 30–90 days → HOCH"
    assert "Integrationscontrolling" in score["focus_hits"]
    assert score["reasons"][-1] == "Swiss location, not Zürich: Rotkreuz, Basel"


# --------------------------------------------------------------------------- single rules


def sig(**change):
    signals, _ = reference()
    base = signals[8]  # ASPIRE, HOCH
    return {**base, **change}


def level(s, focus=FOCUS, region="Zürich", today=REPORT_DAY, rules=None):
    return score_signal(s, focus, region, today, rules or load_rules())["priority"]


@pytest.mark.parametrize(
    ("window", "expected"),
    [((0, 90), "HOCH"), ((0, 91), "MITTEL"), ((90, 180), "MITTEL"), ((180, 365), "TIEF")],
)
def test_window_sets_the_starting_level(window, expected):
    assert level(sig(window_days={"min_days": window[0], "max_days": window[1]})) == expected


def test_focus_caps():
    assert level(sig(), focus=["Quality"]) == "TIEF"  # no quality keyword at all
    weak = sig(
        headline="New site opening",
        facts=[{"text": "Roche opens a new site.", "evidence": ["E1"]}],
        job_implication={"text": "Finance roles will follow the opening.", "evidence": ["E1"]},
    )
    assert level(weak) == "MITTEL"  # one hit only


def test_unknown_focus_uses_its_own_words():
    score = score_signal(sig(), ["Change Management"], "Zürich", REPORT_DAY, load_rules())
    assert "no keyword list for focus 'Change Management'; using its own words" in score["reasons"]
    assert score["focus_hits"] == ["Change Management", "Change", "Management"]


def test_abroad_only_and_unknown_places():
    assert level(sig(locations=["USA", "Hillsboro"])) == "TIEF"
    assert level(sig(locations=["USA", "remote"])) == "HOCH"
    assert level(sig(locations=["USA", "Grenzach"])) == "HOCH"  # unknown place: no cap
    assert level(sig(locations=[])) == "HOCH"


def test_recency_and_single_voice():
    assert level(sig(), today=date(2027, 6, 1)) == "MITTEL"  # 295 days after 10.08.2026
    voices = [{**f, "single_voice": True} for f in sig()["facts"]]
    assert level(sig(facts=voices)) == "MITTEL"


def test_rules_from_a_file_change_the_result(tmp_path):
    rules = json.loads((Path(cli.__file__).parent / "scoring_rules.json").read_text("utf-8"))
    rules["location"]["home_country_cap"] = "MITTEL"
    path = tmp_path / "rules.json"
    write_json(path, rules)
    signals, _ = reference()
    rdt = signals[5]
    assert level(rdt) == "HOCH"
    assert level(rdt, rules=load_rules(path)) == "MITTEL"  # Basel is outside Zürich


def test_matching():
    assert find_terms("it will take time", ["IT"]) == []
    assert find_terms("Das IT Team wächst", ["IT"]) == ["IT"]
    assert find_terms("Anlagenbuchhaltung und Projektcontrolling", ["Buchhaltung", "controlling"])
    assert find_terms("Datenplattformen", ["Daten"]) == ["Daten"]
    assert find_terms("Zürich", ["Zurich"]) == ["Zurich"]
    rules = load_rules().location
    assert classify_place("Basel", rules)[0] == "home"
    assert classify_place("ortsunabhängig (EMEA)", rules)[0] == "remote"
    assert classify_place("South San Francisco", rules)[0] == "abroad"
    assert classify_place("Grenzach", rules)[0] == "unknown"


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    """A ranked run (the T-11 fixture), focus Supply Chain Planning, region Basel."""
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: date(2026, 12, 12))
    rank_fx = Path(__file__).parent / "fixtures" / "rank"
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(
        path / "plan.json",
        {"function_focus": ["Supply Chain Planning"], "region": {"name": "Basel"}, "names": []},
    )
    shutil.copy(rank_fx / "evidence.jsonl", path / "evidence.jsonl")
    signals = json.loads((rank_fx / "signals.json").read_text("utf-8"))["signals"]
    from bizintel.verify import signals_hash

    write_json(
        path / "signals.json",
        {"verified": {"hash": signals_hash(signals)}, "signals": signals},
    )
    assert main(["rank", str(path)]) == EXIT_OK
    capsys.readouterr()
    return path


def test_score_command(run, capsys):
    assert main(["score", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK scored: 3 signals: 0 HOCH, 2 MITTEL, 1 TIEF" in out
    data = json.loads((run / "signals.json").read_text("utf-8"))
    assert [(s["id"], s["priority"]) for s in data["signals"]] == [
        ("G2", "MITTEL"),  # window 30-180 days
        ("G5", "MITTEL"),  # window 0-90, but a single voice
        ("G4", "TIEF"),  # nothing about supply chain planning
    ]
    assert data["scored"]["rules"] == "built-in"
    g5 = next(s for s in data["signals"] if s["id"] == "G5")
    assert g5["priority"] == "MITTEL"
    assert "facts rest on review sites only (single voice) → MITTEL" in g5["score"]["reasons"]
    from bizintel.verify import signals_hash

    assert data["verified"]["hash"] == signals_hash(data["signals"])
    assert [e["status"] for e in read_log(run) if e["step"] == "score"][-1] == "ok"


def test_score_uses_rules_from_config(run, capsys, tmp_path):
    rules = load_rules().model_dump(mode="json")
    rules["window"]["hoch_if_max_days_at_most"] = 10
    write_json(tmp_path / "strict.json", rules)
    write_json(tmp_path / "cfg.json", {"scoring_rules": str(tmp_path / "strict.json")})
    assert main(["score", str(run)]) == EXIT_OK
    assert "0 HOCH" in capsys.readouterr().out


def test_score_needs_ranked_signals(run, capsys):
    data = json.loads((run / "signals.json").read_text("utf-8"))
    del data["ranked"]
    write_json(run / "signals.json", data)
    assert main(["score", str(run)]) == EXIT_ERROR
    assert "not ranked" in capsys.readouterr().out


def test_bad_rules_file(run, capsys, tmp_path):
    write_json(tmp_path / "bad.json", {"version": 1})
    assert main(["score", str(run), "--rules", str(tmp_path / "bad.json")]) == EXIT_ERROR
    assert "scoring rules are invalid" in capsys.readouterr().out
