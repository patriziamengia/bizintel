"""T-14: executive summary, industry mood and trends."""

import json
import os
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.geo import resolve_target
from bizintel.narrative import summarize
from bizintel.runs import read_log, write_json
from bizintel.scoring import load_rules, score_signals

FX = Path(__file__).parent / "fixtures"
DAY = date(2026, 12, 6)
ZURICH = {"name": "Zürich", "origin": "request", "lat": None, "lon": None, "radius_km": 10}


def reference_scored(rules=None):
    doc = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))
    signals = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    return score_signals(
        signals, ["IT", "Finance"], "Zürich", DAY, rules or load_rules(), resolve_target(ZURICH)
    )


# --------------------------------------------------------------------------- summary


def test_counters_and_top_leads_match_the_sample():
    plan_b = {"plan_b": [{"company": "Takeda", "place": "Glattpark", "evidence": ["E25"]}]}
    summary = summarize(reference_scored(), plan_b, load_rules())
    assert summary["counters"] == {"HOCH": 3, "MITTEL": 5, "TIEF": 7, "total": 15}
    assert [lead["lead"] for lead in summary["leads"]] == ["G9", "G6", "G1", "G11", "plan_b"]
    assert [lead["rank"] for lead in summary["leads"]] == [1, 2, 3, 4, 5]


def test_top_leads_are_the_highest_scored():
    rules = load_rules()
    scored = reference_scored(rules)
    rules.leads.plan_b_last = False  # no Plan B slot: the five highest-scored signals
    summary = summarize(scored, {"plan_b": [{"company": "X", "place": "Zug"}]}, rules)
    best = sorted(
        (s for s in scored if s["priority"] in ("HOCH", "MITTEL")),
        key=lambda s: -s["score"]["points"],
    )[:5]
    assert [lead["lead"] for lead in summary["leads"]] == [s["id"] for s in best]
    assert all(s["priority"] != "TIEF" for s in best)


def test_without_plan_b_five_signals():
    summary = summarize(reference_scored(), None, load_rules())
    assert [lead["lead"] for lead in summary["leads"]] == ["G9", "G6", "G1", "G11", "G2"]


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    cfg = tmp_path / "cfg.json"
    write_json(cfg, {"watchlist": [{"company": "Roche"}, {"company": "Novartis"}]})
    monkeypatch.setenv("BIZINTEL_CONFIG", str(cfg))
    monkeypatch.setattr(cli, "now_date", lambda: DAY)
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
    evidence = (FX / "region" / "evidence.jsonl").read_text("utf-8")
    evidence += (FX / "narrative" / "evidence_extra.jsonl").read_text("utf-8")
    (path / "evidence.jsonl").write_text(evidence, encoding="utf-8")
    shutil.copy(FX / "region" / "sites.json", path / "sites.json")
    write_json(
        path / "signals.json",
        {
            "verified": {"hash": "x"},
            "ranked": {"merged": 0},
            "scored": {"HOCH": 3},
            "signals": reference_scored(),
        },
    )
    assert main(["region", str(path)]) == EXIT_OK
    capsys.readouterr()
    return path


def narrative(run, change=None):
    data = json.loads((FX / "narrative" / "narrative.json").read_text("utf-8"))
    if change:
        change(data)
    write_json(run / "narrative.json", data)


def verdicts(run, items):
    path = run / "narrative_verdicts.json"
    write_json(path, items)
    later = (run / "narrative.json").stat().st_mtime + 1
    os.utime(path, (later, later))


ALL_SUPPORTED = [
    {"claim": "leads.G6[0]", "verdict": "supported", "reason": "facts and implication of G6"},
    {"claim": "industry_mood[0]", "verdict": "supported", "reason": "growth plus savings"},
    {"claim": "trends[0][0]", "verdict": "supported", "reason": "three programmes in the claims"},
]


def checked(run):
    return json.loads((run / "narrative_checked.json").read_text("utf-8"))


def test_summary_command(run, capsys):
    assert main(["summary", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK summary: 3 HOCH, 5 MITTEL, 7 TIEF, 15 total" in out
    assert "LEAD 1. G9: ASPIRE: Hauptsitz live auf SAP S/4HANA (380 points)" in out
    assert "LEAD 5. plan_b: Plan B: Takeda (Glattpark), Novo Nordisk (Zürich)" in out


def test_narrative_needs_reading_check_then_passes(run, capsys):
    main(["summary", str(run)])
    narrative(run)
    capsys.readouterr()
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "READ industry_mood[0] (G2.facts[1], G4.facts[0]) [E1, E5, E6]:" in out
    assert "PENDING write narrative_verdicts.json" in out
    verdicts(run, ALL_SUPPORTED)
    assert main(["check", "narrative", str(run)]) == EXIT_OK
    assert "OK narrative: 12 sentences" in capsys.readouterr().out


def test_every_sentence_maps_to_claims_with_sources(run, capsys):
    main(["summary", str(run)])
    narrative(run)
    verdicts(run, ALL_SUPPORTED)
    assert main(["check", "narrative", str(run)]) == EXIT_OK
    doc = checked(run)
    blocks = [doc["key_insight"], doc["industry_mood"], *doc["leads"], *doc["trends"]]
    sentences = [s for b in blocks for s in b["sentences"]]
    assert len(sentences) == 12
    for s in sentences:
        assert s["claims"], s["text"]
        assert all(c in doc["claims"] for c in s["claims"])
    for b in blocks:  # each paragraph gets its Quelle: line from its claims' sources
        expected = list(
            dict.fromkeys(
                e for s in b["sentences"] for c in s["claims"] for e in doc["claims"][c]["evidence"]
            )
        )
        assert b["sources"] == expected and b["sources"]
    assert doc["industry_mood"]["sources"] == ["E1", "E5", "E6", "E40"]
    assert doc["counters"]["total"] == 15
    assert [lead["lead"] for lead in doc["leads"]] == ["G9", "G6", "G1", "G11", "plan_b"]
    assert doc["verified"]["items_checked"] == 13  # 12 sentences + 1 context claim


def test_wrong_figure_stops_or_is_dropped(run, capsys):
    main(["summary", str(run)])

    def wrong(data):
        data["industry_mood"][1]["text"] = "Roche wächst 2026 um rund 8% zu konstanten Kursen."

    narrative(run, wrong)
    capsys.readouterr()
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    assert "FAIL industry_mood[1]: figure '8%' is not in the cited excerpts" in (
        capsys.readouterr().out
    )
    verdicts(run, ALL_SUPPORTED)
    assert main(["check", "narrative", str(run), "--drop"]) == EXIT_OK
    assert "REMOVED industry_mood[1]: figure '8%'" in capsys.readouterr().out
    assert len(checked(run)["industry_mood"]["sentences"]) == 2
    logged = [e for e in read_log(run) if e["status"] == "removed"]
    assert logged[0]["item"] == "industry_mood[1]"


def test_unsupported_lead_falls_back_to_its_verified_claims(run, capsys):
    main(["summary", str(run)])
    narrative(run)
    items = [v for v in ALL_SUPPORTED if v["claim"] != "leads.G6[0]"]
    verdicts(
        run, [*items, {"claim": "leads.G6[0]", "verdict": "not_supported", "reason": "not in G6"}]
    )
    assert main(["check", "narrative", str(run)]) == EXIT_OK
    assert "NOTE lead G6 uses its verified claims as text" in capsys.readouterr().out
    g6 = checked(run)["leads"][1]
    assert g6["fallback"] is True
    assert [s["claims"] for s in g6["sentences"]] == [["G6.facts[0]"], ["G6.job_implication"]]


def test_context_claim_checked_like_a_fact(run, capsys):
    main(["summary", str(run)])

    def wrong(data):
        data["claims"][0]["text"] = "Novartis meldete für Q3 2026 +9% Umsatz."

    narrative(run, wrong)
    capsys.readouterr()
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "FAIL N1: figure '+9%' is not in the cited excerpts" in out or "FAIL N1:" in out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["key_insight"][0].update(claims=[]), "key_insight[0]: no claim ids"),
        (lambda d: d["industry_mood"][0].update(claims=["G99.facts[0]"]), "unknown claim ids"),
        (lambda d: d["leads"].pop(), "no text for lead plan_b"),
        (
            lambda d: d["leads"].append({"lead": "G2", "sentences": d["leads"][0]["sentences"]}),
            "G2 is not one of the top leads",
        ),
        (lambda d: d["claims"][0].update(evidence=["E999"]), "N1: unknown evidence ids: E999"),
    ],
)
def test_structure_problems(run, capsys, change, message):
    main(["summary", str(run)])
    narrative(run, change)
    capsys.readouterr()
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    assert message in capsys.readouterr().out


def test_stale_verdicts_are_not_used(run, capsys):
    main(["summary", str(run)])
    narrative(run)
    write_json(run / "narrative_verdicts.json", ALL_SUPPORTED)
    os.utime(run / "narrative_verdicts.json", (1, 1))
    capsys.readouterr()
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    assert "older than narrative.json; not used" in capsys.readouterr().out


def test_narrative_needs_summary(run, capsys):
    narrative(run)
    assert main(["check", "narrative", str(run)]) == EXIT_ERROR
    assert "run `bizintel summary` first" in capsys.readouterr().out
