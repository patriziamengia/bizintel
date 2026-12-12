"""T-13: region and radius logic."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.geo import approx_label, distance_km, locate, lookup, resolve_target, rounded_km
from bizintel.runs import read_log, write_json
from bizintel.scoring import load_rules, score_signals

FX = Path(__file__).parent / "fixtures"
REPORT_DAY = date(2026, 12, 6)
ZURICH = {"name": "Zürich", "origin": "request", "lat": None, "lon": None, "radius_km": 10}


# --------------------------------------------------------------------------- places


def test_lookup_variants():
    assert lookup("Zurich").name == "Zürich"
    assert lookup("Basel (Konzern)").name == "Basel"
    assert lookup("Zürich-Altstetten").name == "Zürich"
    assert lookup("Glattpark").name == "Opfikon"
    assert lookup("Grenzach").country == "DE"
    assert lookup("Freiburg") is None  # ambiguous: Fribourg or Freiburg im Breisgau
    assert lookup("USA") is None
    assert lookup("") is None


def test_distances_are_rounded_and_marked_approximate():
    z = resolve_target(ZURICH)
    assert z["coords_from"] == "places"
    basel = locate("Basel", z)
    assert 70 < basel["distance_km"] < 80 and basel["approx_km"] == 75
    assert not basel["within_radius"]
    assert locate("Schlieren", z)["within_radius"]
    assert rounded_km(27.4) == 27 and rounded_km(74.5) == 75 and rounded_km(0.2) == 1
    assert approx_label(74.5, "de") == "ca. 75 km"
    assert approx_label(7.4) == "approx. 7 km"
    assert round(distance_km(47.0, 8.0, 47.0, 8.0)) == 0


def test_cross_border_site_is_in_the_basel_radius():
    basel = resolve_target({"name": "Basel", "lat": 47.5596, "lon": 7.5886, "radius_km": 10})
    assert locate("Grenzach-Wyhlen", basel)["within_radius"]


def test_scoring_uses_distances():
    signals = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))["signals"]
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in signals]
    target = resolve_target(ZURICH)
    scored = score_signals(signals, ["IT", "Finance"], "Zürich", REPORT_DAY, load_rules(), target)
    split = [sum(s["priority"] == p for s in scored) for p in ("HOCH", "MITTEL", "TIEF")]
    assert split == [3, 5, 7]  # the sample's split still holds with distances
    pathai = next(s for s in scored if s["id"] == "G1")
    assert (
        "Swiss location, not Zürich: Rotkreuz (approx. 27 km), Basel (approx. 75 km)"
        in (pathai["score"]["reasons"])
    )
    near = {**signals[8], "locations": ["Grenzach"]}  # abroad, but inside the Basel radius
    basel = resolve_target({"name": "Basel", "lat": 47.5596, "lon": 7.5886, "radius_km": 10})
    reasons = score_signals([near], ["IT"], "Basel", REPORT_DAY, load_rules(), basel)[0]
    assert reasons["priority"] == "HOCH"
    assert "in the target region: Grenzach (approx. 7 km)" in reasons["score"]["reasons"]


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    cfg = tmp_path / "cfg.json"
    write_json(cfg, {"watchlist": [{"company": "Roche"}, {"company": "Novartis"}]})
    monkeypatch.setenv("BIZINTEL_CONFIG", str(cfg))
    monkeypatch.setattr(cli, "now_date", lambda: REPORT_DAY)
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(
        path / "plan.json",
        {
            "company": "Roche",
            "names": ["Roche", "Genentech", "Foundation Medicine"],
            "function_focus": ["IT", "Finance"],
            "region": ZURICH,
        },
    )
    shutil.copy(FX / "region" / "evidence.jsonl", path / "evidence.jsonl")
    shutil.copy(FX / "region" / "sites.json", path / "sites.json")
    doc = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    scored = score_signals(
        signals, ["IT", "Finance"], "Zürich", REPORT_DAY, load_rules(), resolve_target(ZURICH)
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
    return path


def region(run):
    return json.loads((run / "region.json").read_text("utf-8"))


def test_region_command(run, capsys):
    assert main(["region", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK region: 2 sites, 2 Plan B employers, 3 key-insight sentences" in out
    assert "SITE Roche Innovation Center Zurich (Roche Glycart AG), Schlieren: approx. 7 km " in out
    data = region(run)
    assert data["distances_approximate"] is True
    assert data["target"]["lat"] == pytest.approx(47.3769)
    assert [s["place"] for s in data["sites"]] == ["Schlieren", "Rotkreuz"]
    assert data["sites"][0]["within_radius"] and data["sites"][0]["employees"] == 185


def test_key_insight_matches_the_sample(run, capsys):
    main(["region", str(run)])
    insight = region(run)["key_insight"]
    de = [c["text"] for c in insight["de"]]
    assert de[0] == (
        "Im Radius von 10 km um Zürich betreibt Roche nur einen Standort: Roche Innovation "
        "Center Zurich (Roche Glycart AG) in Schlieren (ca. 7 km, rund 185 Mitarbeitende)."
    )
    assert de[1] == (
        "Die Stellen aus den HOCH und MITTEL Signalen liegen vor allem in Rotkreuz (ca. 27 km), "
        "Kaiseraugst (ca. 65 km) und Basel (ca. 75 km), ausserhalb des Radius."
    )
    assert (
        de[2] == "Ortsunabhängig ausgeschriebene Rollen sind ein realistischer Weg (z.B. ASPIRE)."
    )
    en = insight["en"]
    assert en[0]["evidence"] == ["E23"]
    assert en[2]["evidence"] == ["E14", "E15", "E16"]  # ASPIRE's sources
    assert all(c["evidence"] for c in en + insight["de"])  # every sentence is sourced


def test_plan_b_flagged_with_hint(run, capsys):
    main(["region", str(run)])
    plan_b = region(run)["plan_b"]
    assert [(b["company"], b["approx_km"]) for b in plan_b] == [("Takeda", 6), ("Novo Nordisk", 1)]
    takeda = plan_b[0]
    assert takeda["on_watchlist"] is False
    assert takeda["hint"]["en"] == "Not on the watchlist. Add it with: /bizintel add Takeda"
    assert takeda["hint"]["de"] == "Nicht auf der Watchlist. Mit '/bizintel add Takeda' aufnehmen."
    assert takeda["roles"] == ["Finance", "FP&A"]  # "Category Management" is not in the source


def test_unsupported_entries_are_dropped_and_logged(run, capsys):
    main(["region", str(run)])
    out = capsys.readouterr().out
    assert "DROPPED sites[2] Roche Penzberg: place 'Penzberg' is not in the sources" in out
    assert "DROPPED plan_b[2] Lonza: Visp is approx. 130 km away, outside the 10 km radius" in out
    assert "DROPPED plan_b[3] Novartis: already on the watchlist, not Plan B" in out
    assert "DROPPED plan_b[0] Takeda role: 'Category Management' is not in the sources" in out
    assert "DROPPED sites[0] Roche Innovation Center Zurich (Roche Glycart AG) function: " in out
    logged = [e["what"] for e in read_log(run) if e["status"] == "dropped"]
    assert "plan_b[2] Lonza" in logged
    assert "NOTE no distance for 'Schweiz'" not in out  # country names are not places


def test_without_sites_file(run, capsys):
    (run / "sites.json").unlink()
    assert main(["region", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "NOTE no sites.json" in out
    assert len(region(run)["key_insight"]["en"]) == 2  # roles outside the radius, remote roles


def test_bad_sites_file(run, capsys):
    write_json(run / "sites.json", {"sites": [{"company": "Roche", "place": "Basel"}]})
    assert main(["region", str(run)]) == EXIT_ERROR
    data = {"plan_b": [{"company": "X", "place": "Zug", "roles": ["IT"], "evidence": ["E99"]}]}
    write_json(run / "sites.json", data)
    assert main(["region", str(run)]) == EXIT_ERROR
    assert "plan_b[0]: unknown evidence ids: E99" in capsys.readouterr().out


def test_region_needs_scored_signals(run, capsys):
    data = json.loads((run / "signals.json").read_text("utf-8"))
    del data["scored"]
    write_json(run / "signals.json", data)
    assert main(["region", str(run)]) == EXIT_ERROR
    assert "not scored" in capsys.readouterr().out
