"""A section header may contain its date banner and column names together."""
import datetime

from models import Person
from reader import extract_sheet_id
from workbook_reader import EXPORT, WorkbookReader, _CsvBook, _CsvSheet


def _person():
    return Person(
        name="Combined Header Tester", email="combined@example.com",
        team="Support", manager_name="Manager",
        manager_email="manager@example.com",
        doc_url="https://docs.google.com/spreadsheets/d/COMBINED/edit",
        date_order="MDY",
    )


def test_date_banner_and_headers_on_same_row(cfg):
    person = _person()
    rows = [
        ["#11/05/2026", "Task", "Key Points", "Time"],
        ["1", "Live calls", "Handled incoming calls", "1h 20m"],
    ]
    reader = WorkbookReader(cfg, allow_download=True,
                            fetch=lambda *args, **kwargs:
                            (_ for _ in ()).throw(
                                AssertionError("tests must not reach network")))
    where = EXPORT.format(extract_sheet_id(person.doc_url))
    reader._books[where] = _CsvBook([_CsvSheet("Work log", rows)])
    reader._grids[where] = {}

    entry = reader.entry_for(person, datetime.date(2026, 11, 5))

    assert entry.is_logged
    assert abs(float(entry.hours) - (1 + 20 / 60)) < 0.01
    assert entry.missing_columns == []
