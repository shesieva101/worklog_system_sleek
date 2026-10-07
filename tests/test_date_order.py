"""Date-order inheritance across a doc's tabs.

A fresh month tab often has only a few all-ambiguous dates (10/01, 10/02, …)
— too few for the tab to tell month-first from day-first on its own, so it
fell back to the company default and read Sourabh's 1st of October as the
10th of January. But the same person's September tab runs past the 12th and
settles it: he writes month-first. A tab that cannot decide should inherit
the order the rest of its doc already shows.
"""
import datetime

from models import Person
from workbook_reader import WorkbookReader, EXPORT, _CsvBook, _CsvSheet
from reader import extract_sheet_id

# September: enough dates, several past the 12th — unambiguously month-first.
SEP_MDY = [
    ["Date", "SL no", "Activity", "Duration"],
    ["09/02/2026", "1", "Content", "7 Hours"],
    ["09/14/2026", "1", "Content", "8 Hours"],
    ["09/15/2026", "1", "Content", "8 Hours"],
    ["09/16/2026", "1", "Content", "7 Hours"],
    ["09/17/2026", "1", "Content", "8 Hours"],
    ["09/18/2026", "1", "Content", "6 Hours"],
]

# October so far: only four dates, all ambiguous (both parts <= 12).
OCT_AMBIG = [
    ["Date", "SL no", "Activity", "Duration"],
    ["10/01/2026", "1", "Content", "7 Hours"],
    ["10/02/2026", "1", "Content", "8 Hours"],
    ["10/05/2026", "1", "Content", "6 Hours"],
    ["10/06/2026", "1", "Content", "8 Hours"],
]


def make_person(sheet_id="TESTID"):
    return Person(
        name="Date Tester", email="d@example.com", team="Programming",
        manager_name="Mgr", manager_email="mgr@example.com",
        doc_url=f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
        date_order="")   # nothing set in the registry, so the doc must decide


def seed(cfg, tabs):
    """A reader with a pre-opened in-memory book, so no network is touched."""
    def no_net(*a, **k):
        raise AssertionError("tests must not reach the network")
    # Downloads "on" so a link resolves to a file key, but the book is already
    # in the cache, so no fetch ever happens (no_net guards that).
    reader = WorkbookReader(cfg, allow_download=True, fetch=no_net)
    person = make_person()
    where = EXPORT.format(extract_sheet_id(person.doc_url))
    reader._books[where] = _CsvBook([_CsvSheet(t, rows) for t, rows in tabs])
    reader._grids[where] = {}
    return reader, person


def test_doc_date_order_reads_the_whole_doc(cfg):
    reader, person = seed(cfg, [("Sep 2026", SEP_MDY), ("Oct 2026", OCT_AMBIG)])
    assert reader.doc_date_order(person) == "MDY"


def test_thin_month_tab_inherits_month_first_from_its_doc(cfg):
    reader, person = seed(cfg, [("Sep 2026", SEP_MDY), ("Oct 2026", OCT_AMBIG)])
    rows = reader.rows_for(person)
    dates = {r["date"] for r in rows if r.get("date")}
    # Month-first: 10/01/2026 is the 1st of October...
    assert datetime.date(2026, 10, 1) in dates
    assert datetime.date(2026, 10, 6) in dates
    # ...not the 10th of January, which is how day-first would read it.
    assert datetime.date(2026, 1, 10) not in dates


def test_a_doc_that_is_ambiguous_everywhere_invents_no_order(cfg):
    """Guard: with nothing in the whole doc to settle it, no order is made up
    — the company default still stands."""
    reader, person = seed(cfg, [("Oct 2026", OCT_AMBIG)])
    assert reader.doc_date_order(person) == ""
