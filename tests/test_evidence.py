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
