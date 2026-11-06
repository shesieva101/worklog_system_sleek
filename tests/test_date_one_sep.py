import datetime
import pytest
from reader import parse_date, is_ambiguous_date
from models import Person
from workbook_reader import WorkbookReader, EXPORT, _CsvBook, _CsvSheet
from reader import extract_sheet_id


def test_parse_date_missing_first_slash():
    # Day-first default: 0511/2026 -> 5th November 2026
    assert parse_date("0511/2026") == datetime.date(2026, 11, 5)
    assert parse_date("0311/2026") == datetime.date(2026, 11, 3)
    assert parse_date("0411/2026") == datetime.date(2026, 11, 4)
    assert parse_date("2511/2026") == datetime.date(2026, 11, 25)

    # Alternate separators and 2-digit years
    assert parse_date("0511-2026") == datetime.date(2026, 11, 5)
    assert parse_date("0511/26") == datetime.date(2026, 11, 5)
    assert parse_date("511/2026") == datetime.date(2026, 11, 5)

    # Year-first single separator: 2026/0511 -> 5th November 2026
    assert parse_date("2026/0511") == datetime.date(2026, 11, 5)

    # Invalid dates return None
    assert parse_date("1234/5678") is None
    assert parse_date("9999/2026") is None


def test_is_ambiguous_date_one_sep():
    # 0511 could be 5 Nov or 11 May
    assert is_ambiguous_date("0511/2026") is True
    # 2511 can only be 25 Nov (month 25 does not exist)
    assert is_ambiguous_date("2511/2026") is False


def test_reader_parses_one_sep_in_rows(cfg):
    def no_net(*a, **k):
        raise AssertionError("tests must not reach the network")

    reader = WorkbookReader(cfg, allow_download=True, fetch=no_net)
    person = Person(
        name="Aakash Tester", email="a@example.com", team="Programming",
        manager_name="Mgr", manager_email="mgr@example.com",
        doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit",
        date_order=""
    )
    rows_data = [
        ["Date", "Tasks", "ETA (min)"],
        ["02/11/2026", "HT Report changes", "20"],
        ["0311/2026", "Leave", "0"],
        ["0411/2026", "Miles changes", "30"],
        ["", "Sub group bugs fixed", "30"],
        ["0511/2026", "Miles BlueHouse changes", "40"],
        ["", "ai miles task", "30"],
    ]
    where = EXPORT.format(extract_sheet_id(person.doc_url))
    reader._books[where] = _CsvBook([_CsvSheet("August", rows_data)])
    reader._grids[where] = {}

    parsed = reader.rows_for(person)
    by_date = {}
    for r in parsed:
        by_date.setdefault(r["date"], []).append(r)

    assert datetime.date(2026, 11, 2) in by_date
    assert len(by_date[datetime.date(2026, 11, 2)]) == 1

    assert datetime.date(2026, 11, 3) in by_date
    assert len(by_date[datetime.date(2026, 11, 3)]) == 1
    assert by_date[datetime.date(2026, 11, 3)][0]["work"] == "Leave"

    assert datetime.date(2026, 11, 4) in by_date
    assert len(by_date[datetime.date(2026, 11, 4)]) == 2

    assert datetime.date(2026, 11, 5) in by_date
    assert len(by_date[datetime.date(2026, 11, 5)]) == 2
