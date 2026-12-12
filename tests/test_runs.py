from datetime import datetime

from bizintel.runs import (
    load_paste,
    load_request,
    name_after_company,
    new_run,
    read_log,
    slugify,
)

NOW = datetime(2026, 12, 12, 14, 30, 5)


def test_new_run_creates_folder_and_files(tmp_path):
    run = new_run("Lonza S&OP", pasted_text="  Head S&OP\n", lang="en", base=tmp_path, now=NOW)
    assert run.name == "2026-12-12_143005"
    req = load_request(run)
    assert req["request"] == "Lonza S&OP" and req["has_paste"] and req["lang"] == "en"
    assert load_paste(run) == "Head S&OP"
    assert read_log(run)[0]["step"] == "new-run"


def test_same_second_gets_unique_name(tmp_path):
    a = new_run("x", base=tmp_path, now=NOW)
    b = new_run("y", base=tmp_path, now=NOW)
    assert (a.name, b.name) == ("2026-12-12_143005", "2026-12-12_143005-2")


def test_no_paste_file_when_empty(tmp_path):
    run = new_run("x", pasted_text="   ", base=tmp_path, now=NOW)
    assert load_paste(run) is None and not load_request(run)["has_paste"]


def test_rename_once_and_unique(tmp_path):
    first = name_after_company(new_run("a", base=tmp_path, now=NOW), "Roche")
    assert first.name == "2026-12-12_Roche"
    assert name_after_company(first, "Other") == first  # already named, stays
    second = name_after_company(new_run("b", base=tmp_path, now=NOW), "Roche")
    assert second.name == "2026-12-12_Roche-2"


def test_slugify():
    assert slugify("Nestlé S.A.") == "Nestle-S-A"
    assert slugify("F. Hoffmann-La Roche AG") == "F-Hoffmann-La-Roche-AG"
    assert slugify("///") == "run"
