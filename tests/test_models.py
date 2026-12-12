from datetime import date

import pytest
from pydantic import ValidationError

from bizintel.models import (
    Briefing,
    Category,
    Claim,
    ExecutiveSummary,
    Opportunity,
    PartialDate,
    Priority,
    Region,
    RunMeta,
    RunType,
    Signal,
    Source,
    SourceType,
    WatchlistEntry,
    Window,
)

TODAY = date(2026, 12, 6)


def make_source(**kw) -> Source:
    data = {
        "id": "S1",
        "publisher": "Roche",
        "source_type": "press_release",
        "title": "Roche reports results",
        "url": "https://www.roche.com/media/releases/x",
        "published_date": "2026-10-22",
        "retrieved_at": TODAY,
    }
    data.update(kw)
    return Source(**data)


def make_claim(cid="C1", sources=("S1",)) -> Claim:
    return Claim(
        id=cid, text="Roche raised its outlook.", source_ids=list(sources), as_of_date=TODAY
    )


def make_signal(sid="SIG1", source="S1") -> Signal:
    return Signal(
        id=sid,
        category=Category.FUNDING_MA_FINANCE,
        priority=Priority.HOCH,
        headline="Outlook raised",
        facts=[make_claim(f"{sid}-F1", (source,))],
        job_implication=make_claim(f"{sid}-J", (source,)),
        window_days=Window(min_days=0, max_days=90),
        locations=["Basel"],
        company="Roche",
    )


def make_briefing(**kw) -> Briefing:
    data = {
        "sector": "Pharma",
        "company": "Roche",
        "function_focus": ["IT", "Finance"],
        "region": Region(name="Zürich", lat=47.37, lon=8.54, radius_km=10),
        "report_date": TODAY,
        "watchlist": [WatchlistEntry(company="Roche", subsidiaries=["Genentech"])],
        "summary": ExecutiveSummary(
            key_insight=[make_claim("K1")], industry_mood=[make_claim("M1")]
        ),
        "signals": [make_signal()],
        "meta": RunMeta(scan_date=TODAY),
        "sources": [make_source()],
    }
    data.update(kw)
    return Briefing(**data)


# --- acceptance: claim without source -----------------------------------------------------


@pytest.mark.parametrize("source_ids", [[], None])
def test_claim_without_source_fails(source_ids):
    data = {"id": "C1", "text": "x", "as_of_date": TODAY}
    if source_ids is not None:
        data["source_ids"] = source_ids
    with pytest.raises(ValidationError):
        Claim(**data)


def test_claim_with_blank_source_id_fails():
    with pytest.raises(ValidationError):
        Claim(id="C1", text="x", source_ids=["  "], as_of_date=TODAY)


def test_claim_with_source_ok_and_dedupes():
    c = Claim(id="C1", text="x", source_ids=["S1", "S1", "S2"], as_of_date=TODAY)
    assert c.source_ids == ["S1", "S2"]


# --- acceptance: source without any date ---------------------------------------------------


def test_source_without_any_date_fails():
    with pytest.raises(ValidationError, match="neither published_date nor retrieved_at"):
        make_source(published_date=None, retrieved_at=None)


def test_source_with_only_retrieval_date_ok():
    s = make_source(published_date=None, retrieved_at=TODAY)
    assert s.date_label() == "abgerufen 06.12.2026"
    assert s.date_label("en") == "retrieved 06.12.2026"


def test_source_with_only_publication_date_ok():
    s = make_source(published_date="05.2026", retrieved_at=None)
    assert s.date_label() == "05.2026"


def test_source_rejects_non_http_url():
    with pytest.raises(ValidationError):
        make_source(url="ftp://example.com")


def test_review_site_is_single_voice():
    assert make_source(source_type=SourceType.REVIEW_SITE).is_single_voice
    assert not make_source().is_single_voice


# --- partial dates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "precision", "label"),
    [
        ("2026-10-22", "day", "22.10.2026"),
        ("22.10.2026", "day", "22.10.2026"),
        ("2026-05", "month", "05.2026"),
        ("5.2026", "month", "05.2026"),
        ("2026", "year", "2026"),
        (2026, "year", "2026"),
        (date(2026, 1, 3), "day", "03.01.2026"),
    ],
)
def test_partial_date_parsing(raw, precision, label):
    d = PartialDate.model_validate(raw)
    assert d.precision == precision
    assert d.format_ch() == label


@pytest.mark.parametrize("raw", ["31.02.2026", "2026-13", "yesterday", {"year": 2026, "day": 3}])
def test_partial_date_rejects_invalid(raw):
    with pytest.raises(ValidationError):
        PartialDate.model_validate(raw)


def test_partial_date_earliest():
    assert PartialDate.model_validate("2026-05").earliest() == date(2026, 5, 1)


# --- signal / window ------------------------------------------------------------------------


def test_window_order():
    with pytest.raises(ValidationError):
        Window(min_days=90, max_days=0)


def test_signal_needs_facts_and_at_most_three():
    with pytest.raises(ValidationError):
        Signal.model_validate({**make_signal().model_dump(), "facts": []})
    four = [make_claim(f"F{i}").model_dump() for i in range(4)]
    with pytest.raises(ValidationError):
        Signal.model_validate({**make_signal().model_dump(), "facts": four})


def test_follow_up_needs_previous_date():
    with pytest.raises(ValidationError):
        RunMeta(scan_date=TODAY, run_type=RunType.FOLLOW_UP)
    RunMeta(scan_date=TODAY, run_type=RunType.FOLLOW_UP, previous_run_date=date(2026, 11, 1))


# --- briefing integrity -----------------------------------------------------------------------


def test_briefing_valid_and_counts():
    b = make_briefing()
    assert b.priority_counts()[Priority.HOCH] == 1
    assert len(b.all_claims()) == 4


def test_briefing_rejects_claim_citing_unknown_source():
    with pytest.raises(ValidationError, match="unknown sources"):
        make_briefing(signals=[make_signal(source="S99")])


def test_briefing_rejects_duplicate_source_ids():
    with pytest.raises(ValidationError, match="duplicate source ids"):
        make_briefing(sources=[make_source(), make_source()])


def test_briefing_rejects_opportunity_with_unknown_signal():
    opp = Opportunity(
        priority=Priority.HOCH,
        company="Roche",
        signal_ids=["NOPE"],
        signal_summary="x",
        likely_roles=["IT Finance Manager"],
        window_days=Window(min_days=0, max_days=90),
        action="Apply this week",
    )
    with pytest.raises(ValidationError, match="unknown signals"):
        make_briefing(opportunities=[opp])


def test_briefing_json_round_trip():
    b = make_briefing()
    again = Briefing.model_validate_json(b.model_dump_json())
    assert again == b
    assert again.sources[0].published_date.format_ch() == "22.10.2026"


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        Claim(id="C1", text="x", source_ids=["S1"], as_of_date=TODAY, invented="y")
