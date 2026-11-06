"""Minutes-unit hours column conversion.

A column headed "ETA (min)", "Duration (mins)", "Time (minutes)" etc.
holds bare integers in MINUTES, not hours.  "40" is 40 minutes (0.667 hrs),
not 40 hours which the sanity cap would otherwise silently discard.
"""
import datetime
import pytest
from reader import looks_like_minutes_column
from models import Person
from workbook_reader import WorkbookReader, EXPORT, _CsvBook, _CsvSheet
from reader import extract_sheet_id


# ---------------------------------------------------------------------------
# looks_like_minutes_column
# ---------------------------------------------------------------------------
def test_looks_like_minutes_column_positive():
    assert looks_like_minutes_column("ETA (min)") is True
    assert looks_like_minutes_column("Duration (mins)") is True
    assert looks_like_minutes_column("Time (minutes)") is True
    assert looks_like_minutes_column("Min") is True
    assert looks_like_minutes_column("mins") is True


def test_looks_like_minutes_column_negative():
    assert looks_like_minutes_column("Hours") is False
    assert looks_like_minutes_column("Duration (hrs)") is False
    assert looks_like_minutes_column("Time Taken") is False
    assert looks_like_minutes_column("Actual Time (hr)") is False
    assert looks_like_minutes_column("") is False


# ---------------------------------------------------------------------------
# End-to-end: bare minutes are summed correctly
# ---------------------------------------------------------------------------
def _make_person():
    return Person(
        name="Minutes Tester", email="m@example.com", team="Eng",
        manager_name="Mgr", manager_email="mgr@example.com",
        doc_url="https://docs.google.com/spreadsheets/d/MINTEST/edit",
        date_order="",
    )


def _seed(cfg, rows_data):
    def no_net(*a, **k):
        raise AssertionError("tests must not reach the network")

    reader = WorkbookReader(cfg, allow_download=True, fetch=no_net)
    person = _make_person()
    where = EXPORT.format(extract_sheet_id(person.doc_url))
    reader._books[where] = _CsvBook([_CsvSheet("August", rows_data)])
    reader._grids[where] = {}
    return reader, person


def test_bare_minutes_converted_to_hours(cfg):
    """40 min + 120 min + 20 min = 180 min = 3.0 hrs exactly."""
    rows_data = [
        ["Date", "Tasks", "ETA (min)"],
        ["05/11/2026", "Task A", "40"],
        ["05/11/2026", "Task B", "120"],
        ["05/11/2026", "Task C", "20"],
    ]
    reader, person = _seed(cfg, rows_data)
    day = datetime.date(2026, 11, 5)
    entry = reader.entry_for(person, day)
    assert entry.is_logged
    assert abs(float(entry.hours) - 3.0) < 0.01, (
        f"Expected ~3.0 hrs from 180 min, got {entry.hours!r}")


def test_minutes_not_misread_as_hours(cfg):
    """Without the fix, bare '40' > 24 would be discarded; with it, 40 min = 0.667 hrs."""
    rows_data = [
        ["Date", "Tasks", "ETA (min)"],
        ["05/11/2026", "Big task", "40"],
    ]
    reader, person = _seed(cfg, rows_data)
    day = datetime.date(2026, 11, 5)
    entry = reader.entry_for(person, day)
    assert entry.is_logged
    assert abs(float(entry.hours) - 40 / 60) < 0.01, (
        f"Expected ~0.667 hrs from 40 min, got {entry.hours!r}")


def test_explicit_unit_in_cell_not_double_converted(cfg):
    """A cell that ALREADY says '40 min' (has a unit) should NOT be divided by 60 again."""
    rows_data = [
        ["Date", "Tasks", "ETA (min)"],
        ["05/11/2026", "Task with unit", "40 min"],
    ]
    reader, person = _seed(cfg, rows_data)
    day = datetime.date(2026, 11, 5)
    entry = reader.entry_for(person, day)
    assert entry.is_logged
    # 40 min = 0.667 hrs; it should NOT become (40/60)/60 = 0.011 hrs
    assert abs(float(entry.hours) - 40 / 60) < 0.01, (
        f"Cell with explicit 'min' unit was double-converted: {entry.hours!r}")


def test_hours_column_not_converted(cfg):
    """A column headed 'Hours' with bare numbers stays as hours (no /60)."""
    rows_data = [
        ["Date", "Tasks", "Hours"],
        ["05/11/2026", "Normal task", "7"],
        ["05/11/2026", "Another task", "1"],
    ]
    reader, person = _seed(cfg, rows_data)
    day = datetime.date(2026, 11, 5)
    entry = reader.entry_for(person, day)
    assert entry.is_logged
    assert abs(float(entry.hours) - 8.0) < 0.01, (
        f"Hours column should NOT divide by 60; got {entry.hours!r}")
