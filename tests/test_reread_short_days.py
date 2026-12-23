"""Re-reading a day that logged almost nothing.

A night-shift worker opens the day with a one-line "checking mail" entry of a
few minutes. The morning run reads yesterday while that is still all there is
and files the day as LOGGED with ~0.08h on it. The real seven or eight hours
are written up afterwards — and, because only EMPTY days are repaired, nothing
ever reads them again, so the 0.08h stands for good.

short_logged_days + refresh_short_day fix that: within a window, a day logged
below a threshold is read again and its figure raised if the rest has since
been filled in. It only ever raises, never lowers, and touches no other row.
"""
import datetime

import pytest

import checks
import render
from main import short_logged_days, refresh_short_day
from models import Person
from reader import extract_sheet_id, parse_hours
from workbook_reader import WorkbookReader, EXPORT, _CsvBook, _CsvSheet
from writer import FileWriter

DAY = datetime.date(2026, 12, 1)
NEXT = datetime.date(2026, 12, 2)          # the next morning's run
AT_HOURS = render.ARCHIVE_HEADERS.index("Hours")
AT_NAME = render.ARCHIVE_HEADERS.index("Name")


def _person():
    return Person(
        name="Toufeeq Shaik", email="toufeeq@example.com", team="Programming",
        manager_name="Praneeth", manager_email="praneeth@example.com",
        doc_url="https://docs.google.com/spreadsheets/d/NIGHTSHIFT/edit",
        date_order="DMY",
    )


def _reader(cfg, rows_data):
    def no_net(*a, **k):
        raise AssertionError("tests must not reach the network")

    reader = WorkbookReader(cfg, allow_download=True, fetch=no_net)
    person = _person()
    where = EXPORT.format(extract_sheet_id(person.doc_url))
    reader._books[where] = _CsvBook([_CsvSheet("Worklog", rows_data)])
    reader._grids[where] = {}
    return reader, person


# The opening line only — what the sheet holds when the morning run reads it.
OPENING = [
    ["Date", "Activity", "Hours"],
    ["01/12/2026", "Checking mail/Team msgs", "5 min"],
]
# The same day once the real work has been written up afterwards.
COMPLETED = OPENING + [
    ["01/12/2026", "Break", "17 min"],
    ["01/12/2026", "Worked on Dispatch tracking & ratings", "7 hours 50 min"],
]


def _archive_the_opening(cfg, writer):
    """Seed the Archive exactly as the first run would: logged, ~0.08h."""
    reader, person = _reader(cfg, OPENING)
    entry = reader.entry_for(person, DAY)
    checks.run_all(entry, [], cfg)
    assert entry.is_logged
    assert parse_hours(entry.hours) < 0.5, entry.hours
    writer.append_archive(render.archive_rows([entry]), DAY)
    return person


def _hours_in_archive(writer, name="Toufeeq Shaik"):
    for row in writer.archive_history():
        if row and str(row[AT_NAME]).strip() == name:
            return parse_hours(str(row[AT_HOURS]))
    return None


# ---------------------------------------------------------------------------
# short_logged_days: which days get handed back for a re-read
# ---------------------------------------------------------------------------
def test_short_logged_day_is_selected(cfg, tmp_path):
    writer = FileWriter(out_dir=tmp_path)
    _archive_the_opening(cfg, writer)
    assert short_logged_days(writer.archive_history(), NEXT, cfg) == [DAY]


def test_day_outside_window_is_not_selected(cfg, tmp_path):
    writer = FileWriter(out_dir=tmp_path)
    _archive_the_opening(cfg, writer)
    far = DAY + datetime.timedelta(days=cfg["run"]["reread_days"] + 1)
    assert short_logged_days(writer.archive_history(), far, cfg) == []


def test_full_day_is_not_selected(cfg, tmp_path):
    """A day already logged above the threshold is left alone."""
    writer = FileWriter(out_dir=tmp_path)
    reader, person = _reader(cfg, COMPLETED)
    entry = reader.entry_for(person, DAY)
    checks.run_all(entry, [], cfg)
    writer.append_archive(render.archive_rows([entry]), DAY)
    assert short_logged_days(writer.archive_history(), NEXT, cfg) == []


def test_disabled_selects_nothing(cfg, tmp_path):
    writer = FileWriter(out_dir=tmp_path)
    _archive_the_opening(cfg, writer)
    off = dict(cfg)
    off["run"] = dict(cfg["run"], reread_short_days=False)
    assert short_logged_days(writer.archive_history(), NEXT, off) == []


# ---------------------------------------------------------------------------
# refresh_short_day: the figure is raised once the rest is written up
# ---------------------------------------------------------------------------
def test_figure_is_raised_after_later_writeup(cfg, tmp_path):
    writer = FileWriter(out_dir=tmp_path)
    person = _archive_the_opening(cfg, writer)
    assert _hours_in_archive(writer) < 0.5

    # The next morning's run: the doc now holds the full day.
    reader_next, _ = _reader(cfg, COMPLETED)
    raised = refresh_short_day(DAY, [person], reader_next, writer, cfg)

    assert raised == 1
    assert abs(_hours_in_archive(writer) - 8.2) < 0.05, _hours_in_archive(writer)


def test_no_change_when_still_short(cfg, tmp_path):
    """Re-reading a day that genuinely still holds only the opening line
    changes nothing — and never lowers the figure."""
    writer = FileWriter(out_dir=tmp_path)
    person = _archive_the_opening(cfg, writer)
    before = _hours_in_archive(writer)

    reader_same, _ = _reader(cfg, OPENING)
    raised = refresh_short_day(DAY, [person], reader_same, writer, cfg)

    assert raised == 0
    assert _hours_in_archive(writer) == before


def test_other_rows_for_the_day_are_untouched(cfg, tmp_path):
    """A colleague's row on the same day is left exactly as it was."""
    writer = FileWriter(out_dir=tmp_path)
    person = _archive_the_opening(cfg, writer)
    # A second person, logged normally, written into the same day.
    other = render.ARCHIVE_HEADERS[:]
    mate = ["2026-12-01", "Pranav Krishna U", "pranav@example.com",
            "Programming", "praneeth@example.com", "logged", "",
            "Shipped the picker", "Shipped the picker", "8.0", "", "", ""]
    day_rows = [r for r in writer.archive_history()] + [mate]
    writer.append_archive(day_rows, DAY)

    reader_next, _ = _reader(cfg, COMPLETED)
    refresh_short_day(DAY, [person], reader_next, writer, cfg)

    assert _hours_in_archive(writer, "Pranav Krishna U") == 8.0
    assert _hours_in_archive(writer, "Toufeeq Shaik") > 7.0
