"""T-11: source quality ranking and deduplication."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.evidence import Evidence
from bizintel.rank import (
    SINGLE_VOICE_LABEL,
    is_single_voice,
    order_evidence,
    rank_signals,
    same_event,
)
from bizintel.research_plan import build_plan
from bizintel.runs import read_log, write_json

FX = Path(__file__).parent / "fixtures" / "rank"
TODAY = date(2026, 12, 12)
KNOWN = {"roche", "basel", "pharma", "supply", "chain", "planning"}


def load():
    evidence = [
        Evidence.model_validate_json(line)
        for line in (FX / "evidence.jsonl").read_text("utf-8").splitlines()
    ]
    signals = json.loads((FX / "signals.json").read_text("utf-8"))["signals"]
    return evidence, signals


def by_id():
    return {e.id: e for e in load()[0]}


# --------------------------------------------------------------------------- hierarchy


def test_sources_ordered_by_hierarchy():
    # review < portal/other < media < company release; within media: earliest first
    assert order_evidence(["E4", "E6", "E2", "E1", "E3"], by_id()) == [
        "E3",
        "E1",
        "E2",
        "E6",
        "E4",
    ]


def test_unknown_ids_go_last_and_duplicates_once():
    assert order_evidence(["E9", "E1", "E1", "E3"], by_id()) == ["E3", "E1", "E9"]


def test_single_voice_only_when_all_sources_are_reviews():
    ids = by_id()
    assert is_single_voice(["E4"], ids)
    assert not is_single_voice(["E4", "E1"], ids)
    assert not is_single_voice([], ids)
    assert SINGLE_VOICE_LABEL["de"] == "Einzelstimme"


# --------------------------------------------------------------------------- duplicates


def test_same_event_detection():
    _, signals = load()
    g = {s["id"]: s for s in signals}
    assert same_event(g["G1"], g["G2"], KNOWN)[0]
    assert same_event(g["G2"], g["G3"], KNOWN)[0]  # German outlet, same figure
    assert not same_event(g["G1"], g["G4"], KNOWN)[0]  # months apart
    assert not same_event(g["G1"], g["G5"], KNOWN)[0]  # other category
    other = {**g["G2"], "company": "Novartis"}
    assert not same_event(g["G1"], other, KNOWN)[0]


def test_shared_source_means_same_event():
    _, signals = load()
    g = {s["id"]: s for s in signals}
    a = {**g["G4"], "event_date": "2026-12-08", "headline": "Roche deal", "facts": g["G1"]["facts"]}
    b = {**g["G2"], "facts": [{"text": "Something else entirely.", "evidence": ["E1"]}]}
    same, why = same_event(a, b, KNOWN)
    assert same and why == "same sources E1"


def test_duplicate_events_collapse_into_one_signal():
    evidence, signals = load()
    ranked, merges, trimmed = rank_signals(signals, evidence, KNOWN)
    assert [s["id"] for s in ranked] == ["G2", "G4", "G5"]
    merged = ranked[0]
    assert merged["merged_from"] == ["G1", "G3"]
    assert merges == [{"into": "G2", "merged": ["G1", "G3"], "reason": merges[0]["reason"]}]
    # best sourced facts first: company release, then media by date; at most 3
    assert [f["evidence"] for f in merged["facts"]] == [["E3"], ["E1"], ["E2"]]
    assert trimmed == [
        {"signal": "G2", "from": "G3", "text": "Roche kauft Progentos für bis zu 1,45 Mrd. Dollar."}
    ]
    assert merged["headline"] == "Roche to acquire Progentos Therapeutics"
    assert merged["job_implication"]["evidence"] == ["E3"]
    assert merged["locations"] == ["Basel", "USA"]


def test_identical_facts_merge_their_sources():
    evidence, signals = load()
    g1, g2 = signals[0], signals[1]
    g1 = {**g1, "facts": [*g1["facts"], {**g2["facts"][0], "evidence": ["E2"]}]}
    ranked, _, _ = rank_signals([g1, g2], evidence, KNOWN)
    first = ranked[0]["facts"][0]
    assert first["text"] == g2["facts"][0]["text"]
    assert first["evidence"] == ["E3", "E2"]


def test_review_only_claims_are_single_voices():
    evidence, signals = load()
    ranked, _, _ = rank_signals(signals, evidence, KNOWN)
    g5 = ranked[-1]
    assert g5["facts"][0]["single_voice"] is True
    assert g5["job_implication"]["single_voice"] is True
    assert all(not f["single_voice"] for f in ranked[0]["facts"])


def test_ranking_twice_changes_nothing():
    evidence, signals = load()
    once, _, _ = rank_signals(signals, evidence, KNOWN)
    twice, merges, trimmed = rank_signals(once, evidence, KNOWN)
    assert twice == once and merges == [] and trimmed == []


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
    shutil.copy(FX / "signals.json", path / "signals.json")
    assert main(["check", "signals", str(path)]) == EXIT_OK
    assert main(["verify", str(path)]) == EXIT_OK
    results = json.loads((path / "verification.json").read_text("utf-8"))["results"]
    write_json(
        path / "verdicts.json",
        [
            {"claim": r["claim"], "verdict": "supported", "reason": "said in the excerpt"}
            for r in results
            if r["status"] == "read"
        ],
    )
    assert main(["verify", str(path), "--apply"]) == EXIT_OK
    capsys.readouterr()
    return path


def test_rank_command(run, capsys):
    assert main(["rank", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "MERGED G1, G3 into G2:" in out
    assert "TRIMMED G2 (fact from G3" in out
    assert "OK ranked: 3 signals; 2 merged; 2 single-voice claims" in out
    data = json.loads((run / "signals.json").read_text("utf-8"))
    assert [s["id"] for s in data["signals"]] == ["G2", "G4", "G5"]
    assert data["ranked"]["merged"] == 2
    from bizintel.verify import signals_hash

    assert data["verified"]["hash"] == signals_hash(data["signals"])
    log = [e for e in read_log(run) if e["step"] == "rank"]
    assert [e["status"] for e in log] == ["merged", "trimmed", "ok"]
    assert log[0]["merged"] == ["G1", "G3"]


def test_rank_needs_verified_signals(run, capsys):
    data = json.loads((run / "signals.json").read_text("utf-8"))
    write_json(run / "signals.json", {"signals": data["signals"]})
    assert main(["rank", str(run)]) == EXIT_ERROR
    assert "not verified" in capsys.readouterr().out


def test_rank_refuses_edited_signals(run, capsys):
    data = json.loads((run / "signals.json").read_text("utf-8"))
    data["signals"][0]["headline"] = "Edited after verification"
    write_json(run / "signals.json", data)
    assert main(["rank", str(run)]) == EXIT_ERROR
    assert "changed after verification" in capsys.readouterr().out


def test_rank_twice_is_stable(run, capsys):
    main(["rank", str(run)])
    first = json.loads((run / "signals.json").read_text("utf-8"))["signals"]
    assert main(["rank", str(run)]) == EXIT_OK
    assert "0 merged" in capsys.readouterr().out
    assert json.loads((run / "signals.json").read_text("utf-8"))["signals"] == first
