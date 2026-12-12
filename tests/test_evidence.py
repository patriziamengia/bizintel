"""Evidence store (`evidence.jsonl`): dated records, one per URL."""

import pytest

from bizintel.evidence import add_evidence, load_evidence


def item(url, **kw):
    base = {
        "url": url,
        "title": "t",
        "publisher": "cash",
        "excerpt": "e",
        "published_date": "2026-12-09",
        "retrieved_at": "2026-12-12",
    }
    return {**base, **kw}


def test_ids_and_deduplication(tmp_path):
    added, skipped = add_evidence(tmp_path, [item("https://a.ch/x"), item("https://a.ch/x/")])
    assert [e.id for e in added] == ["E1"] and skipped == 1
    added, skipped = add_evidence(tmp_path, [item("https://a.ch/x#top"), item("https://b.ch/y")])
    assert [e.id for e in added] == ["E2"] and skipped == 1
    assert [e.id for e in load_evidence(tmp_path)] == ["E1", "E2"]


def test_publication_after_retrieval_rejected(tmp_path):
    with pytest.raises(ValueError, match="after retrieval"):
        add_evidence(tmp_path, [item("https://a.ch/x", published_date="2026-12-20")])


@pytest.mark.parametrize(
    "variant",
    [
        "https://www.roche.com/media/releases/med-cor-2026-05-07.htm",
        "http://roche.com/media/releases/med-cor-2026-05-07/",
        "https://www.roche.com/media/releases/med-cor-2026-05-07?utm_source=x&utm_medium=y",
        "https://www.roche.com/media/releases/med-cor-2026-05-07#top",
    ],
)
def test_url_variants_are_duplicates(variant):
    from bizintel.evidence import normalize_url

    assert normalize_url(variant) == normalize_url(
        "https://www.roche.com/media/releases/med-cor-2026-05-07"
    )


def test_different_pages_stay_different():
    from bizintel.evidence import normalize_url

    a = "https://www.shab.ch/#!/search/publications/detail/81a7"
    b = "https://www.shab.ch/#!/search/publications/detail/ee1c"
    assert normalize_url(a) != normalize_url(b)
    assert normalize_url("https://x.ch/a?id=1") != normalize_url("https://x.ch/a?id=2")
