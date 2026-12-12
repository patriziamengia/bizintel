"""T-06: research plan builder (`bizintel plan`)."""

import json
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.config import Config, WatchlistEntry, save_config
from bizintel.research_plan import SCOPES, ExtraTask, PlanError, build_plan, languages, window
from bizintel.runs import log_event, read_log, write_json

TODAY = date(2026, 12, 12)
INTENT = {
    "company": "Roche",
    "role_title": "S&OP",
    "function_focus": ["Supply Chain Planning", "Operations"],
    "region": "Basel",
    "job_ad_source": "none",
    "ad_reference": None,
    "request_language": "en",
    "clarification_question": None,
}
TARGET = {"name": "Basel", "origin": "request", "lat": 47.5596, "lon": 7.5886, "radius_km": 10}
LIMITS = {"searches": 40, "fetches": 20}


def plan(**kw):
    args = dict(
        intent=INTENT,
        job_ad=None,
        target=TARGET,
        names=[],
        sector="Pharma",
        limits=LIMITS,
        today=TODAY,
        previous_run=None,
    )
    args.update(kw)
    return build_plan(**args)


def searches(p):
    return [t for t in p["tasks"] if t["kind"] == "search"]


# --------------------------------------------------------------------------- coverage & limits


def test_all_categories_and_scans_covered():
    p = plan()
    assert {t["scope"] for t in searches(p)} == set(SCOPES)
    assert len(SCOPES) == 6  # four signal categories + industry + region


@pytest.mark.parametrize("max_searches", [6, 8, 12, 20, 40, 200])
def test_stays_within_search_limit_and_keeps_coverage(max_searches):
    p = plan(limits={"searches": max_searches, "fetches": 20})
    assert p["planned"]["searches"] <= max_searches
    assert {t["scope"] for t in searches(p)} == set(SCOPES)


def test_keeps_a_reserve_for_follow_ups():
    p = plan()
    assert p["planned"]["searches"] <= 32  # 80 % of 40
    assert p["planned"]["reserve_searches"] >= 8
    assert 1 <= p["planned"]["fetches"] <= 16


def test_sample_size_like_the_reference_report():
    p = plan()
    assert 25 <= p["planned"]["searches"] <= 32  # reference: about 30 searches + 3 fetches
    assert 3 <= p["planned"]["fetches"] <= 4


def test_small_limit_drops_low_priority_first():
    p = plan(limits={"searches": 10, "fetches": 2})
    assert p["dropped"] > 0
    assert all(t["priority"] == 1 for t in searches(p))
    assert p["planned"]["fetches"] == 1


def test_limit_below_scope_count_is_an_error():
    with pytest.raises(PlanError, match="at least 6"):
        plan(limits={"searches": 5, "fetches": 20})


def test_ids_unique_and_queries_not_repeated():
    p = plan()
    ids = [t["id"] for t in p["tasks"]]
    assert len(ids) == len(set(ids))
    queries = [t["query"].casefold() for t in searches(p)]
    assert len(queries) == len(set(queries))


# --------------------------------------------------------------------------- content


def test_function_specific_queries_for_sop():
    qs = " | ".join(t["query"] for t in searches(plan()))
    assert "supply chain transformation" in qs
    assert "IBP" in qs
    assert "Lieferkette" in qs


def test_finance_focus_gets_finance_queries():
    p = plan(intent={**INTENT, "function_focus": ["Finance"]})
    assert any("CFO" in t["query"] for t in searches(p))


def test_unknown_focus_gets_a_generic_query():
    p = plan(intent={**INTENT, "function_focus": ["Regulatory Affairs"]})
    assert any("Regulatory Affairs" in t["query"] for t in searches(p))


def test_subsidiaries_and_legal_name_are_searched():
    p = plan(
        names=["Roche", "Genentech", "Chugai", "F. Hoffmann-La Roche"],
        job_ad={"company": "F. Hoffmann-La Roche AG", "language": "en"},
    )
    qs = [t["query"] for t in searches(p)]
    assert '"F. Hoffmann-La Roche AG" 2026' in qs
    assert '"Genentech" 2026' in qs
    assert "Genentech" in p["names"]


def test_commercial_register_and_reviews_planned():
    qs = " | ".join(t["query"] for t in plan()["tasks"])
    assert "Handelsregister" in qs
    assert "kununu" in qs


def test_region_used_in_queries():
    p = plan(target={**TARGET, "name": "Visp"})
    assert any("Visp" in t["query"] for t in searches(p) if t["scope"] == "region")


def test_without_sector_still_covers_industry():
    p = plan(sector=None)
    assert {t["scope"] for t in searches(p)} == set(SCOPES)
    assert not any("None" in t["query"] for t in p["tasks"])


# --------------------------------------------------------------------------- languages & window


@pytest.mark.parametrize(
    ("region", "req", "ad", "expected"),
    [
        ("Basel", "en", None, ["de", "en"]),
        ("Lausanne", "en", None, ["de", "en", "fr"]),
        ("Genève", "en", None, ["de", "en", "fr"]),
        ("Zürich", "fr", None, ["de", "en", "fr"]),
        ("Basel", "en", "fr", ["de", "en", "fr"]),
    ],
)
def test_languages(region, req, ad, expected):
    assert languages(region, req, ad) == expected


def test_french_queries_only_when_relevant():
    assert not [t for t in plan()["tasks"] if t["language"] == "fr"]
    p = plan(target={**TARGET, "name": "Lausanne"})
    assert [t for t in searches(p) if t["language"] == "fr"]


def test_first_run_window_is_twelve_months():
    assert window(TODAY, None) == {
        "kind": "first_run",
        "since": "2025-12-12",
        "until": "2026-12-12",
    }
    assert window(date(2028, 2, 29), None)["since"] == "2027-03-01"


def test_follow_up_window_since_last_run():
    w = window(TODAY, date(2026, 11, 1))
    assert w == {"kind": "since_last_run", "since": "2026-11-01", "until": "2026-12-12"}


# --------------------------------------------------------------------------- extras from the skill


def test_extras_from_the_skill_are_added_and_marked():
    extra = ExtraTask(
        scope="products_expansion",
        query="Roche OMP planning rollout",
        language="en",
        purpose="planning tool named in the ad",
    )
    p = plan(extras=[extra])
    added = [t for t in p["tasks"] if t["origin"] == "skill"]
    assert [t["query"] for t in added] == ["Roche OMP planning rollout"]


def test_extras_never_break_the_limit():
    extras = [
        ExtraTask(scope="industry", query=f"extra query {i}", purpose="test") for i in range(5)
    ]
    p = plan(limits={"searches": 10, "fetches": 5}, extras=extras)
    assert p["planned"]["searches"] <= 10


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def run(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: TODAY)
    assert main(["new-run", "background check on Roche", "--runs-dir", str(tmp_path / "runs")]) == 0
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(path / "intent.json", INTENT)
    write_json(path / "target.json", TARGET)
    return path


def test_plan_is_saved_in_the_run_folder(run, capsys):
    assert main(["plan", str(run), "--sector", "Pharma"]) == EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("OK plan:")
    p = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    assert p["planned"]["searches"] <= 40
    assert {t["scope"] for t in searches(p)} == set(SCOPES)
    entry = read_log(run)[-1]
    assert (entry["step"], entry["status"]) == ("plan", "ok")
    assert entry["searches"] == p["planned"]["searches"]


def test_plan_uses_config_limit_and_watchlist(run, capsys, tmp_path):
    cfg = Config(
        max_searches_per_run=12,
        max_fetches_per_run=3,
        watchlist=[WatchlistEntry(company="Roche", subsidiaries=["Genentech"])],
    )
    save_config(cfg, tmp_path / "cfg.json")
    assert main(["plan", str(run)]) == EXIT_OK
    p = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    assert p["planned"]["searches"] <= 12 and p["planned"]["fetches"] <= 3
    assert "Genentech" in p["names"]


def test_plan_reads_extras_file(run, capsys):
    write_json(
        run / "plan_extra.json",
        [
            {
                "scope": "products_expansion",
                "query": "Roche Kaiseraugst OMP",
                "language": "en",
                "purpose": "named in the ad",
            }
        ],
    )
    assert main(["plan", str(run)]) == EXIT_OK
    p = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    assert any(t["origin"] == "skill" for t in p["tasks"])


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ([{"scope": "gossip", "query": "abc", "purpose": "test"}], "plan_extra.0.scope"),
        ([{"scope": "industry", "query": "abc", "purpose": "test"}] * 6, "at most 5"),
    ],
)
def test_bad_extras_rejected(run, capsys, content, message):
    write_json(run / "plan_extra.json", content)
    assert main(["plan", str(run)]) == EXIT_ERROR
    assert message in capsys.readouterr().out


def test_plan_needs_the_job_ad_check_first(run, capsys):
    (run / "target.json").unlink()
    assert main(["plan", str(run)]) == EXIT_ERROR
    assert "check job-ad" in capsys.readouterr().out


def test_follow_up_run_detected(run, capsys):
    earlier = run.parent / "2026-11-01_Roche"
    earlier.mkdir()
    write_json(earlier / "intent.json", {"company": "F. Hoffmann-La Roche AG"})
    log_event(earlier, "render", "ok")
    unfinished = run.parent / "2026-12-01_Roche"
    unfinished.mkdir()
    write_json(unfinished / "intent.json", {"company": "Roche"})  # never rendered: ignored
    assert main(["plan", str(run)]) == EXIT_OK
    p = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    assert p["window"] == {"kind": "since_last_run", "since": "2026-11-01", "until": "2026-12-12"}
