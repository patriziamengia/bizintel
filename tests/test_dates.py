"""T-08: publication dates (metadata → URL → text → seen) and how undated sources are shown."""

import io
import json
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_OK, main
from bizintel.dates import date_from_metadata, date_from_text, date_from_url, decide
from bizintel.evidence import load_evidence, to_source
from bizintel.models import PartialDate
from bizintel.research_plan import build_plan
from bizintel.runs import read_log, write_json

FX = Path(__file__).parent / "fixtures" / "dates"
TODAY = date(2026, 12, 12)


def html(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def pd(s: str) -> PartialDate:
    return PartialDate.model_validate(s)


# --------------------------------------------------------------------------- 1. metadata


def test_meta_published_time_in_swiss_time():
    # 23:30 UTC on 08.12. is already 09.12. in Basel
    assert date_from_metadata(html("meta_article.html")) == pd("2026-12-09")


def test_json_ld_date_published_not_modified():
    assert date_from_metadata(html("jsonld.html")) == pd("2026-11-03")


def test_no_metadata():
    assert date_from_metadata(html("text_german.html")) is None


# --------------------------------------------------------------------------- 2. url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.roche.com/media/releases/med-cor-2026-05-07", "2026-05-07"),
        ("https://www.nzz.ch/wirtschaft/2026/12/09/roche-kauft", "2026-12-09"),
        ("https://example.com/news/20261103-lonza-visp", "2026-11-03"),
        ("https://example.com/blog/2026/11/lonza", "2026-11"),
        ("https://example.ch/news/09-12-2026-novartis", "2026-12-09"),
    ],
)
def test_date_in_url(url, expected):
    assert date_from_url(url) == pd(expected)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.cash.ch/news/roche-ubernimmt-us-biotechfirma-991631",
        "https://www.linkedin.com/jobs/view/4497241793/",
        "https://example.com/report-2026",  # a year alone in a name is not a date
        "https://example.com/p/20261399",  # not a valid day
        "https://example.com/a?date=2026-12-01",  # query strings are ignored
    ],
)
def test_no_date_in_url(url):
    assert date_from_url(url) is None


# --------------------------------------------------------------------------- 3. text


def test_german_date_near_headline_not_menu():
    assert date_from_text(html("text_german.html")) == pd("2026-12-09")


def test_english_date_in_byline():
    assert date_from_text(html("text_english.html")) == pd("2026-12-04")


def test_time_tag():
    assert date_from_text(html("time_tag.html")) == pd("2026-10-15")


def test_month_only_keeps_month_precision():
    d = date_from_text(html("month_only.html"))
    assert d == pd("2026-11") and d.precision == "month"


def test_no_date_in_text():
    assert date_from_text(html("no_date.html")) is None


# --------------------------------------------------------------------------- order


def test_metadata_beats_url_and_text():
    d, method, _ = decide("https://x.ch/2026/12/01/a", html("meta_article.html"), None, TODAY)
    assert (d, method) == (pd("2026-12-09"), "metadata")


def test_url_beats_text_and_seen():
    d, method, _ = decide("https://x.ch/2026/12/01/a", html("text_german.html"), None, TODAY)
    assert (d, method) == (pd("2026-12-01"), "url")


def test_text_when_no_metadata_or_url_date():
    d, method, _ = decide("https://x.ch/a", html("text_english.html"), pd("2026-12-04"), TODAY)
    assert (d, method) == (pd("2026-12-04"), "text")


def test_seen_is_the_last_resort():
    d, method, _ = decide("https://x.ch/a", html("no_date.html"), pd("2026-11"), TODAY)
    assert (d, method) == (pd("2026-11"), "seen")


def test_disagreement_is_noted():
    _, method, note = decide("https://x.ch/a", html("jsonld.html"), pd("2026-10-01"), TODAY)
    assert method == "metadata"
    assert note == "Claude saw 01.10.2026, the metadata says 03.11.2026; the metadata is used"


def test_one_day_difference_is_not_a_conflict():  # time zones
    _, _, note = decide("https://x.ch/a", html("meta_article.html"), pd("2026-12-08"), TODAY)
    assert note is None


def test_dates_after_retrieval_are_ignored():
    d, method, _ = decide("https://x.ch/2027/01/05/a", None, None, TODAY)
    assert (d, method) == (None, None)


def test_nothing_found():
    assert decide("https://x.ch/a", html("no_date.html"), None, TODAY) == (None, None, None)


# --------------------------------------------------------------------------- undated sources


def test_undated_source_rendered_as_abgerufen(run, capsys, monkeypatch):
    add(run, monkeypatch, [item("https://www.example.com/careers", published_date=None)])
    main(["dates", str(run)])
    out = capsys.readouterr().out
    assert "E1 has no publication date; shown as retrieved 12.12.2026" in out
    src = to_source(load_evidence(run)[0], "3")
    assert src.date_label("de") == "abgerufen 12.12.2026"
    assert src.date_label("en") == "retrieved 12.12.2026"
    assert src.retrieved_at == TODAY


def test_dated_source_keeps_its_precision(run, capsys, monkeypatch):
    add(run, monkeypatch, [item("https://example.com/a", published_date="2026-11")])
    main(["dates", str(run)])
    assert to_source(load_evidence(run)[0], "1").date_label("de") == "11.2026"


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: TODAY)
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    intent = {
        "company": "Roche",
        "function_focus": [],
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
    main(["evidence", "search", str(path), "S01"])
    capsys.readouterr()
    return path


def item(url, **kw):
    base = {
        "task_id": "S01",
        "url": url,
        "title": "A headline",
        "publisher": "Example",
        "excerpt": "Twenty characters or more of quoted text.",
        "published_date": "2026-12-01",
    }
    return {**base, **kw}


def add(run, monkeypatch, items):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(items)))
    assert main(["evidence", "add", str(run)]) == EXIT_OK


def test_without_fetch_url_beats_seen(run, capsys, monkeypatch):
    add(
        run,
        monkeypatch,
        [
            item(
                "https://www.roche.com/media/releases/med-cor-2026-05-07",
                published_date="2026-05-06",
            )
        ],
    )
    capsys.readouterr()
    assert main(["dates", str(run)]) == EXIT_OK
    ev = load_evidence(run)[0]
    assert (ev.published_date, ev.date_method) == (pd("2026-05-07"), "url")
    assert ev.published_date_seen == pd("2026-05-06")
    assert "OK dates: 1 sources (url 1)" in capsys.readouterr().out


def test_fetch_reads_metadata(run, capsys, monkeypatch):
    add(
        run,
        monkeypatch,
        [
            item("https://www.cash.ch/news/roche-991631", published_date=None),
            item("https://blocked.example.com/a", published_date="2026-11-30"),
        ],
    )
    pages = {"https://www.cash.ch/news/roche-991631": html("meta_article.html")}

    def fake_fetch(url, timeout=20):
        if url not in pages:
            raise OSError("HTTP Error 403: Forbidden")
        return url, pages[url]

    monkeypatch.setattr(cli, "fetch_html", fake_fetch)
    capsys.readouterr()
    assert main(["dates", str(run), "--fetch"]) == EXIT_OK
    out = capsys.readouterr().out
    e1, e2 = load_evidence(run)
    assert (e1.published_date, e1.date_method) == (pd("2026-12-09"), "metadata")
    assert (e2.published_date, e2.date_method) == (pd("2026-11-30"), "seen")
    assert "pages read: 1, could not read: 1" in out
    assert [e["status"] for e in read_log(run) if e["step"] == "dates"] == ["page-not-read", "ok"]

    # a later run without the page keeps the metadata date
    monkeypatch.setattr(
        cli, "fetch_html", lambda url, timeout=20: (_ for _ in ()).throw(OSError("offline"))
    )
    main(["dates", str(run), "--fetch"])
    assert load_evidence(run)[0].date_method == "metadata"


def test_dates_needs_evidence(run, capsys):
    assert main(["dates", str(run)]) == 1
    assert "no evidence yet" in capsys.readouterr().out
