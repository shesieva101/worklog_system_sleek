"""Month-tab worklogs: the current month must be read even when its tab has
no column-header row and its tasks happen to contain column-name words.

Regression for Rakesh's "POA and EODS" doc: the October tab is a banner
layout (Work Log / date / numbered rows) with no header, and one task reads
"New changes for Matarck ProRepo from cam" — the word "from" matched the
start-time column, so the tab was judged "headed", the header-less fallback
was skipped, and every October day read as not-logged while the older
(headed) months read fine.
"""
import pytest

from models import Person
from reader import DocError
from workbook_reader import WorkbookReader, _CsvBook, _CsvSheet


# A banner / sections tab with NO column header, mirroring the October tab.
# The second task carries the word "from", which is a start-column alias.
SECTIONS_ROWS = [
    ["Work Log"],
    ["10/01/2026 Thursday"],
    ["7:30 to 16:00(PST)"],
    ["1", "Adding livechat for all real cxs", "2hrs", "9.30hr"],
    ["2", "New changes for Matarck ProRepo from cam", "2 hr"],
    ["3", "Dealepro changes", "2hrs"],
    [],
    ["Work Log"],
    ["10/02/2026 Friday"],
    ["7:30 to 16:00(PST)"],
    ["1", "New chnages for quotes", "2hrs", "8.30hr"],
    ["2", "Shipping page changes", "2 hr"],
    ["3", "Fixing bugs", "1hrs"],
    [],
    ["Work Log"],
    ["10/05/2026 Monday"],
    ["6:30 to 16:30(PST)"],
    ["1", "Service form changes", "5hrs", "10hr"],
    ["2", "Jay changes for quotes", "2hrs"],
    ["3", "Break", "30 Min"],
]

# An older month with a real header row, like the August tab.
HEADED_ROWS = [
    ["Date", "Tasks"],
    [],
    ["08/03/2026", "invoice tool for dealerpro"],
    ["08/04/2026", "Mac address comparison in matrack"],
    ["08/05/2026", "inventory management analytics"],
    ["08/06/2026", "Tax wireup for stripe"],
    ["08/07/2026", "fixing bugs and making live"],
]

# A genuinely headed tab whose headings name no work column (Abhay's doc).
# It must keep being recognised as headed, so it is refused honestly rather
# than having its columns guessed from their shape.
LABELLED_NO_WORK_ROWS = [
    ["Date", "Tickets", "calls", "inbound", "outbound/missed", "total talktime"],
    ["09/01/2026", "12", "40", "20", "20", "5h"],
    ["09/02/2026", "9", "33", "18", "15", "4h"],
    ["09/03/2026", "15", "51", "30", "21", "6h"],
]


def make_person(doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit",
                date_order="MDY"):
    return Person(
        name="Test Person", email="test@example.com", team="Programming",
        manager_name="Mgr", manager_email="mgr@example.com",
        doc_url=doc_url, date_order=date_order)


def make_reader(cfg, allow_download=False):
    def no_network(*a, **k):
        raise AssertionError("tests must not reach the network")
    return WorkbookReader(cfg, allow_download=allow_download, fetch=no_network)


# --- #1: the parsing fix (shared reader logic) -------------------------------

def test_task_sentence_with_a_column_word_is_not_taken_for_a_header(cfg):
    reader = make_reader(cfg)
    assert reader._is_headed_tab(SECTIONS_ROWS, day_first=False) is False


def test_headerless_month_tab_parses_despite_alias_word_in_a_task(cfg):
    reader = make_reader(cfg)
    rows = reader.parse_sheet(SECTIONS_ROWS, make_person(), where="the 'Octo' tab")
    dates = {r["date"] for r in rows if r.get("date")}
    import datetime
    assert dates == {datetime.date(2026, 10, 1),
                     datetime.date(2026, 10, 2),
                     datetime.date(2026, 10, 5)}


def test_a_real_header_with_no_work_column_is_still_headed(cfg):
    """Guard: the fix for the above must not turn Abhay's labelled tab
    into a header-less one, or its columns get guessed and misread."""
    reader = make_reader(cfg)
    assert reader._is_headed_tab(LABELLED_NO_WORK_ROWS, day_first=False) is True


# --- #2 / #3: selecting tabs in a month-tabbed workbook ----------------------

def _book():
    return _CsvBook([_CsvSheet("Octo", SECTIONS_ROWS),
                     _CsvSheet("August", HEADED_ROWS)])


def test_month_merge_includes_the_headerless_current_month(cfg):
    """With no gid to pin a tab, the period-merge must pick up the banner
    (header-less) current month as well as the headed older one."""
    reader = make_reader(cfg, allow_download=False)
    person = make_person(doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit")
    chosen = reader._choose_tabs(_book(), "test://doc", person)
    assert set(chosen) == {"Octo", "August"}


def test_link_gid_does_not_pin_a_single_month_tab(cfg):
    """The link opens Octo, but the doc is one-tab-per-month, so every month
    must still be read — not just the one the gid happens to name."""
    reader = make_reader(cfg, allow_download=True)
    person = make_person(
        doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit?gid=111#gid=111")
    reader._gid_tabs[("TESTID", "111")] = "Octo"   # the gid resolves to Octo
    chosen = reader._choose_tabs(_book(), "test://doc", person)
    assert set(chosen) == {"Octo", "August"}


def test_link_gid_still_pins_a_lone_worklog_tab(cfg):
    """When the link singles out the only worklog tab in a doc that also holds
    other things, that link is still trusted and the other tab is NOT merged
    in (Arya's case). The tab name is deliberately not worklog-like, so this
    exercises the gid short-circuit rather than the name match."""
    reader = make_reader(cfg, allow_download=True)
    book = _CsvBook([_CsvSheet("Tracker", SECTIONS_ROWS),
                     _CsvSheet("Roster", HEADED_ROWS)])
    person = make_person(
        doc_url="https://docs.google.com/spreadsheets/d/TESTID/edit?gid=222#gid=222")
    reader._gid_tabs[("TESTID", "222")] = "Tracker"
    chosen = reader._choose_tabs(book, "test://doc", person)
    assert chosen == ["Tracker"]
