"""The no-name-match tab fallback must look as far for a header as
_is_headed_tab does, or a real header can fall in the gap between them.

Regression for Kalyani's doc: her current tab has 18 blank rows before its
header ("Task", "Activity", "ETA", "Time Taken"), well past a header-scan
window that used to be hardcoded to 12 rows. _is_headed_tab, which scans the
full max_header_scan_rows (40), still saw the header and called the tab
headed — so the header-less fallback refused it too, and a tab with 1454 rows
and today's work in it scored zero and was dropped. Her three old tabs, whose
headers sit in the first couple of rows, scored fine and were read instead.
"""
from models import Person
from workbook_reader import WorkbookReader, _CsvBook, _CsvSheet


# Mirrors Kalyani's current tab: a real header, 18 blank rows down.
DELAYED_HEADER_ROWS = [[] for _ in range(18)] + [
    ["Date", "Task"],
    ["10/06/2026", "Sievaportal inventory page changes"],
    ["10/05/2026", "Matrackinc dropship cart checking"],
]

# Mirrors one of her old tabs: headed within the first couple of rows.
EARLY_HEADER_ROWS = [
    ["Date", "Task"],
    ["02/01/2025", "last year's work"],
    ["02/02/2025", "more of last year's work"],
]


def make_person(doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit"):
    return Person(
        name="Test Person", email="test@example.com", team="Programming",
        manager_name="Mgr", manager_email="mgr@example.com",
        doc_url=doc_url, date_order="MDY")


def make_reader(cfg):
    def no_network(*a, **k):
        raise AssertionError("tests must not reach the network")
    return WorkbookReader(cfg, allow_download=False, fetch=no_network)


def test_a_header_past_row_12_is_not_dropped(cfg):
    reader = make_reader(cfg)
    book = _CsvBook([_CsvSheet("Jan-Oct 2026", DELAYED_HEADER_ROWS),
                     _CsvSheet("Feb2025", EARLY_HEADER_ROWS)])
    chosen = reader._choose_tabs(book, "test://doc", make_person())
    assert set(chosen) == {"Jan-Oct 2026", "Feb2025"}
