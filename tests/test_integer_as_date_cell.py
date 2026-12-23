"""Small integers formatted as dates ("Sl. No" column) read as integers.

Google Sheets lets a cell holding 1, 2, 3 … be *formatted* as a date. The
.xlsx export then hands openpyxl a 1900-era datetime — Excel's epoch, where
serial 1 is 1900-01-01, 2 is 1900-01-02, and so on. One worklog's row-number
column was formatted this way; left as 1900 dates the whole column looked like
the sheet's DATE column, the layout was read as date-per-row, and every task
row appeared to open a new day — collapsing a full 8-hour day to the single
5-minute row at the top of it.

_cell_text must render such a cell as the integer it really is.
"""
import datetime

from workbook_reader import _cell_text


def test_epoch_dates_become_their_integer():
    assert _cell_text(datetime.datetime(1900, 1, 1)) == "1"
    assert _cell_text(datetime.datetime(1900, 1, 2)) == "2"
    assert _cell_text(datetime.datetime(1900, 1, 3)) == "3"
    # A date-typed value (not datetime) from the same column.
    assert _cell_text(datetime.date(1900, 1, 10)) == "10"


def test_real_recent_dates_are_untouched():
    """The fix must not disturb genuine worklog dates."""
    assert _cell_text(datetime.datetime(2026, 12, 22),
                      number_format="dd/mm/yyyy", order="dmy") == "22/12/2026"
    assert _cell_text(datetime.datetime(2026, 1, 9),
                      number_format="mm/dd/yyyy", order="mdy") == "01/09/2026"
    # No format hint falls back to ISO, as before.
    assert _cell_text(datetime.datetime(2026, 8, 24)) == "2026-08-24"


def test_plain_numbers_and_text_still_work():
    assert _cell_text(8.0) == "8"
    assert _cell_text(7.5) == "7.5"
    assert _cell_text("Checking mail/Team msgs") == "Checking mail/Team msgs"
