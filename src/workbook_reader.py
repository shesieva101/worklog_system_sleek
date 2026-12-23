"""Reading worklogs as spreadsheet FILES, with no Google account at all.

Why this exists. Reading a private Google Sheet needs a credential — a
service-account key or an OAuth token — and both of those mean a Google Cloud
project. Sieva would rather the system leaned on nothing outside the company,
so this reader takes the other road: it reads .xlsx workbooks, which need no
account, no key and no project.

Two places a workbook can come from, and the difference is only where the
bytes arrive from:

  A FOLDER on the company server. Nothing touches Google at all. This is
  where the system ends up if the One Stop Docs ever move to a file share or
  to Zoho — the reader is already waiting.

  A DOWNLOAD, for a Google Sheet whose sharing is set to "anyone with the
  link can view". Google will hand any such sheet to anybody as a real .xlsx
  from its /export endpoint, no sign-in involved. That is exactly what makes
  it work without a key, and exactly what makes it a decision rather than a
  free lunch: the link becomes the credential, it never expires, and nobody
  can see who used it. A doc that is still private comes back as Google's
  sign-in page, and this reader says so in those words rather than failing
  with something cryptic.

Everything AFTER the grid of cells is shared with the Google reader — the
tolerant column matching, the date and hours parsing, the split-tab merging,
the checks, the emails. This class only has to answer one question: what are
the cells?

The one real difference is typing. Google's API is asked for FORMATTED_VALUE
and hands back what a person would SEE — "24/08/2026", "8", "7:30". openpyxl
hands back what is stored: a datetime, a float, a time. Left alone that turns
a date cell into "2026-08-24 00:00:00" and eight hours into "8.0", both of
which the parsers would have to be taught to un-learn. So the cells are
rendered back to their displayed form here, where the knowledge belongs.
"""

import copy
import csv
import io
import re
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from datetime import date, datetime, time as clock
from pathlib import Path

from reader import (BaseReader, DocError, _merge_rows, extract_sheet_id,
                    infer_date_order, is_transient, month_number, parse_date,
                    resolve_columns, tab_gid, tab_matches_alias)

EXPORT = "https://docs.google.com/spreadsheets/d/{}/export?format=xlsx"

# One tab, and only its first few rows, as CSV. A gid names a tab but the
# .xlsx export carries no gids, so the number cannot simply be looked up —
# this fetches the tab it names and the tab is then recognised by its own
# first lines. The range is what makes that affordable: Arya's worklog is
# 211 KB whole and 127 bytes like this.
GID_PROBE = ("https://docs.google.com/spreadsheets/d/{}/export"
             "?format=csv&gid={}&range=A1:E12")

# The other way out of a sheet, for a doc whose owner has ticked "Viewers
# cannot download, print or copy". That setting leaves the doc perfectly
# readable to anyone with the link but refuses /export with a 401 — which
# is indistinguishable, from the outside, from a doc that was never shared.
# Manish was told his doc was private every night for weeks while it sat
# there readable; this is the endpoint that proves it.
#
# It returns one tab as CSV rather than the whole workbook, so it is a
# fallback and never the first choice: no cell formats, no other tabs.
GVIZ = ("https://docs.google.com/spreadsheets/d/{}/gviz/tq?tqx=out:csv")
GVIZ_TAB = GVIZ + "&gid={}"
PROBE_ROWS, PROBE_COLUMNS = 12, 5

_UNSET = object()
TIMEOUT = 60
ATTEMPTS = 3

# Google answers a request for a sheet you cannot see with the sign-in page,
# which is HTML and arrives with a perfectly cheerful 200.
HTML = ("text/html", "application/xhtml")


# A date cell in a spreadsheet is a NUMBER plus a format telling it how to
# show itself. The number is unambiguous; the format is what a person reads.
# When those two disagree — and in a Google Sheet set to a US locale they
# very often do — only the format says what the human meant.
_LOCALE = re.compile(r"\[[^\]]*\]")          # [$-409], [h], [red]
_QUOTED = re.compile(r'"[^"]*"')             # "on" dd "of" mmmm
_DAYNAME = re.compile(r"d{3,4}")             # ddd = Tue, dddd = Tuesday

# What a spreadsheet puts in a cell it could not work out. These are not
# content: "#VALUE!" in the Task column is not a task, and "#REF!" in the
# Duration column is not eight hours. They read as blank.
ERRORS = {"#VALUE!", "#REF!", "#N/A", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!",
          "#GETTING_DATA", "#ERROR!", "#SPILL!", "#CALC!"}

# openpyxl's complaint about a cell formatted as a date whose number is too
# big to BE a date — someone typed a ticket number into a date column. It
# warns per cell, which on a doc with a column of them buries the run log.
_NOT_A_DATE = re.compile(r"marked as a date but the serial value")


def _clean_format(number_format: str) -> str:
    """The date part of a format, with the noise taken out."""
    fmt = _QUOTED.sub("", _LOCALE.sub("", str(number_format or ""))).lower()
    # Everything from the first hour marker on is a time, and the 'm' in
    # "h:mm" is minutes, not a month. Cut it off before looking.
    cut = fmt.find("h")
    return fmt[:cut] if cut != -1 else fmt


def day_name_in(number_format: str) -> str:
    """'%A' for a format showing Tuesday, '%a' for Tue, '' for neither."""
    found = _DAYNAME.search(_clean_format(number_format))
    return ("%A" if len(found.group()) == 4 else "%a") if found else ""


def date_order_of(number_format: str) -> str:
    """How this cell shows its date: 'mdy', 'dmy', 'ymd', or '' if it cannot say.

    The day NAME is stripped first. "dddd, mmmm d" starts with a d, but that
    d is Tuesday, not the second of the month — reading it as day-first would
    get every US long date backwards.
    """
    fmt = _DAYNAME.sub("", _clean_format(number_format))
    at_d, at_m, at_y = fmt.find("d"), fmt.find("m"), fmt.find("y")
    if at_d == -1 or at_m == -1:
        return ""
    if at_y != -1 and at_y < at_m and at_y < at_d:
        return "ymd"
    return "mdy" if at_m < at_d else "dmy"


def _cell_text(value, number_format="", order="") -> str:
    """One cell as a person would see it, not as it is stored.

    Dates are the whole reason this function exists.

    A worklog written in a Google Sheet whose locale is US stores "1/9/2026"
    as the NINTH OF JANUARY, while the person typing it meant the first of
    September and reads it back that way every day. The Sheets API hands over
    the string on screen, so the date parser sees "1/9/2026" and — knowing
    this company writes day first — gets it right. openpyxl hands over the
    stored date instead, and printing that as an ISO date bakes the wrong
    reading in before the parser ever gets a look.

    So a date is rendered in the ORDER ITS OWN FORMAT SHOWS IT, which is the
    string the person sees and the same one the API would have returned. The
    parser then applies the company's date order to it exactly as before, and
    both ways of reading a doc agree — which is the entire promise of this
    reader. Where the format says nothing useful, ISO is used: unambiguous,
    and never silently wrong.

    The rest is smaller but not nothing. Whole numbers lose their decimal
    point, so eight hours is "8" rather than "8.0" — the hours parser has to
    tell a duration from a row number, and a Sl.No column full of "8.0" would
    look like a series of very long days.
    """
    if value is None:
        return ""
    if isinstance(value, (datetime, date)) and not isinstance(value, clock):
        when = value if isinstance(value, datetime) else datetime(
            value.year, value.month, value.day)
        # A small whole number typed into a cell that is FORMATTED as a date
        # comes back from openpyxl as a 1900-era datetime: Excel's epoch, where
        # serial 1 is 1900-01-01, 2 is 1900-01-02, and so on. It is almost
        # always an "Sl. No" column — 1, 2, 3 … — whose cells someone formatted
        # as dates by accident. A worklog never records a day in January 1900,
        # and left as a 1900 date it is poison: a whole column of them looks
        # like the sheet's DATE column, so the layout is read as date-per-row
        # and every task row appears to open a new day — which is how a full
        # eight-hour day collapsed to the single five-minute row above it.
        # Rendered as the integer it really is, the column reads as the row
        # numbers it always was, and nothing downstream mistakes it for a date.
        if when.year < 1901:
            try:
                from openpyxl.utils.datetime import to_excel
                return str(int(round(to_excel(when))))
            except Exception:                              # noqa: BLE001
                return str(when.year)
        # The order the DOC uses, not the order this one cell happens to
        # carry. See dominant_order() — a single cell formatted differently
        # from the 250 around it is a formatting accident, not a different
        # way of writing the date, and honouring it moved a day in April to
        # September.
        order = order or date_order_of(number_format)
        if order == "mdy":
            text = when.strftime("%m/%d/%Y")
        elif order == "dmy":
            text = when.strftime("%d/%m/%Y")
        else:
            text = when.strftime("%Y-%m-%d")
        # The weekday, when the format shows one. This is not decoration:
        # "09/01/2026" is genuinely ambiguous and "09/01/2026 Tuesday" is not,
        # because only one of the two readings falls on a Tuesday. Dropping
        # it threw away the one thing that made the date certain — and put a
        # September day into January.
        weekday = day_name_in(number_format)
        if weekday:
            text += " " + when.strftime(weekday)
        if (when.hour, when.minute, when.second) != (0, 0, 0):
            text += when.strftime(" %H:%M")
        return text
    if isinstance(value, clock):
        return value.strftime("%H:%M")
    if isinstance(value, bool):                    # before int: bool IS an int
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:g}"
    text = str(value)
    return "" if text.strip().upper() in ERRORS else text


# How sure the sheet has to be before one convention is imposed on all of
# it. Below this, cells are left to their own formats — a doc genuinely
# written half one way and half the other should not be bulldozed.
DOMINANT_SHARE = 0.7


def dominant_order(formats) -> str:
    """The date order this DOC is written in, from all its date cells.

    A worklog is written one way. Varshini's ran on 254 rows of dd/mm/yyyy
    with a single cell carrying the American mm/dd/yyyy — pasted in, or
    reformatted once by hand. Rendered in its own order that cell read
    "04/09/2026", the day-first rule turned it into the 4th of September,
    and a Thursday in April landed on top of a Friday in September with 7½
    hours of somebody else's work attached.

    The cell's format is evidence about the cell. The other 253 are much
    better evidence about the same thing. So the majority decides, and only
    a clear majority: a doc with no settled convention is left alone.
    """
    counts = {}
    for fmt in formats:
        order = date_order_of(fmt)
        if order:
            counts[order] = counts.get(order, 0) + 1
    if not counts:
        return ""
    best = max(counts, key=counts.get)
    return best if counts[best] >= DOMINANT_SHARE * sum(counts.values()) else ""


def grid_of(sheet, odd=None, note=None) -> list[list[str]]:
    """A worksheet as rows of plain strings, trailing blanks trimmed.

    Trimming matters: a sheet somebody has scrolled around in reports a
    thousand columns, and every parser downstream would then be handed a
    thousand empty cells per row to think about.

    `odd` collects the cells this tab formats as dates but fills with
    something that cannot be one — a ticket number typed into a date column,
    usually. openpyxl warns about each of those, once per cell, which on a
    doc with a whole column of them turns the run log into a wall of noise.
    The warning is caught here and counted instead, so the run can mention it
    once and quietly, the way it mentions an unexpected tab.
    """
    # Read once, render second. The order a date is written in is a fact
    # about the whole sheet, so nothing can be rendered until every date
    # cell has been seen.
    seen, formats = [], []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # Cells, not bare values: a date's number format is the only record
        # of which way round the person who typed it reads it.
        for raw in sheet.iter_rows():
            line = []
            for cell in raw:
                fmt = getattr(cell, "number_format", "") or ""
                line.append((cell.value, fmt))
                if isinstance(cell.value, (datetime, date)) and not isinstance(
                        cell.value, clock):
                    formats.append(fmt)
            seen.append(line)

    house = dominant_order(formats)
    if note is not None and house:
        # Cells that disagreed with the rest of the doc. Worth saying out
        # loud: it is a real thing wrong with the sheet, even though the
        # reading is now right in spite of it.
        note["order"] = house
        note["dates"] = len(formats)
        note["odd"] = sum(1 for f in formats
                          if date_order_of(f) and date_order_of(f) != house)
    rows = []
    for line in seen:
        cells = [_cell_text(value, fmt, house) for value, fmt in line]
        while cells and not cells[-1].strip():
            cells.pop()
        rows.append(cells)
    for note in caught:
        if _NOT_A_DATE.search(str(note.message)):
            if odd is not None:
                odd.append(sheet.title)
        else:                                   # anything else still gets said
            warnings.warn_explicit(note.message, note.category,
                                   note.filename, note.lineno)
    while rows and not any(c.strip() for c in rows[-1]):
        rows.pop()
    return rows


def download(url: str, timeout: int = TIMEOUT, attempts: int = ATTEMPTS,
             expect_zip: bool = True) -> bytes:
    """Fetch a workbook over plain HTTPS, with the failures named properly.

    No credential is sent and none is accepted. The retry is here for the
    same reason it is on every Google call: a network that blinks for two
    seconds must not cost the morning's email.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "Sieva-Worklog/1.0"})
    last = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                kind = (response.headers.get("Content-Type") or "").lower()
                body = response.read()
                if any(kind.startswith(h) for h in HTML):
                    raise DocError(
                        "this doc is not shared — Google returned its sign-in "
                        "page instead of the file. Open the doc, press Share, "
                        "and set 'Anyone with the link' to Viewer.",
                        kind="private")
                if expect_zip and not body[:2] == b"PK":   # .xlsx is a zip
                    raise DocError("what came back is not a spreadsheet file")
                return body
        except DocError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise DocError(
                    "this doc is private — it needs 'Anyone with the link' "
                    "set to Viewer before it can be read without an account.",
                    kind="private"
                ) from exc
            if exc.code == 404:
                raise DocError("no doc at that link — it has been moved, "
                               "renamed, deleted, or the link was mistyped",
                               kind="moved") from exc
            last = exc
        except Exception as exc:                          # noqa: BLE001
            if not is_transient(exc):
                raise DocError(str(exc)) from exc
            last = exc
        if attempt < attempts - 1:
            time.sleep(2.0 * (2 ** attempt))
    raise DocError(f"could not fetch the doc: {last}")


def _carries_pictures(source) -> bool:
    """Does this .xlsx hold any embedded images?

    An .xlsx is a zip, and a pasted picture lands in xl/media/. Reading the
    name list is cheap — no image is decoded and nothing is unpacked — and
    it is the only signal there is that a cell which looks empty has a
    screenshot sitting on top of it.
    """
    try:
        if hasattr(source, "seek"):
            source.seek(0)
        with zipfile.ZipFile(source) as book:
            found = any(name.startswith("xl/media/")
                        for name in book.namelist())
        return found
    except Exception:                                     # noqa: BLE001
        return False
    finally:
        if hasattr(source, "seek"):
            source.seek(0)


class _CsvSheet:
    """One tab that came back as CSV rather than as part of a workbook."""

    def __init__(self, title, rows):
        self.title = title
        self.rows = rows


class _CsvBook:
    """A stand-in for an openpyxl workbook holding CSV-sourced tabs.

    Only the two things the reader asks of a workbook are provided —
    `sheetnames` and `book[title]` — so the whole of the rest of the
    pipeline is unchanged. What it cannot provide is cell FORMATTING, which
    is how a real workbook distinguishes a date cell from the number under
    it, so dates here are read from their text like any other doc's are.
    """

    def __init__(self, sheets):
        self._sheets = {sheet.title: sheet for sheet in sheets}

    @property
    def sheetnames(self):
        return list(self._sheets)

    def __getitem__(self, title):
        return self._sheets[title]


def gviz_rows(sheet_id, gid="", fetch=download) -> list:
    """One tab as rows of strings, via the endpoint export cannot refuse."""
    url = GVIZ_TAB.format(sheet_id, gid) if gid else GVIZ.format(sheet_id)
    body = fetch(url, expect_zip=False)
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    return [list(row) for row in csv.reader(io.StringIO(text))]


def _looks_like_period(title: str) -> bool:
    """Is this tab named after a MONTH or a DATE — 'Octo', 'Sep', 'August',
    'MAY', '23072026' — rather than after what it holds ('Worklog', 'POA',
    'Roster')?

    A doc whose tabs are periods is one worklog split across them, and every
    one of them should be read: the gid on the link only ever names the month
    the person happened to be looking at when they copied it. A doc with a
    single worklog tab beside other things is not that, and the link that
    singles that tab out is worth trusting — which is why the gid short-circuit
    stands for those and steps aside for these.
    """
    t = str(title or "").strip()
    if not t:
        return False
    if month_number(t) is not None:
        return True
    return parse_date(t, True) is not None


class WorkbookReader(BaseReader):
    """Worklogs read from .xlsx files — on disk, or downloaded by link.

    `folder` is looked in first, so a doc that has been saved locally is
    always preferred over fetching it again. With no folder and no local
    match, a Google link is downloaded; anything else is an error that names
    what it looked for.
    """

    def __init__(self, cfg, folder="", allow_download=True, fetch=download):
        super().__init__(cfg)
        self.folder = Path(folder) if folder else None
        self.allow_download = allow_download
        self.fetch = fetch
        self._books: dict[str, object] = {}
        self._grids: dict[str, dict] = {}
        self._cache: dict[str, list] = {}
        # gid -> tab name, so a doc shared by several people, and a
        # gid that turns out to name nothing, are each asked about once.
        self._gid_tabs: dict[tuple, str] = {}
        # file -> the date order read off the WHOLE workbook, computed once.
        self._doc_orders: dict[str, str] = {}
        # (file, tab) -> does it hold any dated rows? See _tab_has_rows.
        self._tab_rows: dict[tuple, bool] = {}
        # person.key -> (the empty tab, the tabs read instead)
        self.month_fallback: dict[str, tuple] = {}
        self.tab_report: dict[str, str] = {}
        self.read_report: dict[str, str] = {}     # person.key -> where it came from
        # tabs holding a cell formatted as a date but filled with a number
        # far too big to be one. Reported once, never fatal.
        self.odd_cells: dict[str, list[str]] = {}
        # Date cells whose format disagrees with the doc's own convention.
        # One of these put a day in April onto a day in September.
        self.mixed_formats: dict[str, list[str]] = {}
        # Which tabs of each workbook were read as the worklog. Keyed by the
        # file rather than the person so that two people sharing a doc — it
        # happens — get the same answer from the one read of it.
        self._tabs_used: dict[str, list[str]] = {}
        # file -> does the workbook contain embedded pictures? Somebody
        # pasting a SCREENSHOT of their hours instead of typing them is
        # invisible to every parser: the cell under the picture is empty,
        # so the day reads as logged with no time against it and the person
        # is asked to add hours they believe they have already given.
        self.has_pictures: dict[str, bool] = {}

    # -- downloading everything at once -------------------------------------

    def prefetch(self, people, workers: int = 6) -> None:
        """Download every doc up front, several at a time.

        Reading one doc after another spends most of the run waiting on
        Google's export, one file at a time. Here the downloads (and the
        small gid probes) run in parallel; the results are kept in memory
        and handed back by self.fetch, so everything after this is
        unchanged. A download that fails keeps its error, which is raised
        at the same point and with the same message as before.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        wanted: dict[str, bool] = {}
        for person in people or []:
            try:
                kind, where = self._source(person)
            except DocError:
                continue
            if kind != "url":
                continue
            wanted.setdefault(where, True)
            gid = tab_gid(getattr(person, "doc_url", ""))
            if gid:
                try:
                    probe = GID_PROBE.format(extract_sheet_id(person.doc_url), gid)
                    wanted.setdefault(probe, False)
                except DocError:
                    pass
        if not wanted:
            return

        original = self.fetch
        store: dict[str, tuple] = {}
        docs = sum(1 for z in wanted.values() if z)
        print(f"  Downloading {docs} docs, {workers} at a time ...", flush=True)
        began = time.time()

        def one(url, expect_zip):
            try:
                return url, original(url, expect_zip=expect_zip), None
            except Exception as exc:                      # noqa: BLE001
                return url, None, exc

        got = 0
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            jobs = [pool.submit(one, u, z) for u, z in wanted.items()]
            for job in as_completed(jobs):
                url, body, exc = job.result()
                store[url] = (body, exc)
                if wanted[url]:
                    got += 1
                    if got % 5 == 0 or got == docs:
                        print(f"    downloaded {got}/{docs}"
                              f"  ({time.time() - began:.0f}s)", flush=True)

        def cached(url, *args, **kwargs):
            if url in store:
                body, exc = store[url]
                if exc is not None:
                    raise exc
                return body
            return original(url, *args, **kwargs)

        self.fetch = cached
        self.prefetched = True
        print(f"  All downloads done in {time.time() - began:.0f}s"
              " — now reading them.\n", flush=True)

    # -- finding the file ----------------------------------------------------

    def _local(self, person):
        """A file in the folder for this person, if there is one.

        Folders filled in by hand never agree with themselves, so several
        spellings are tried in the order somebody would actually use them:
        whatever the Registry's Doc column says, then the email, then the
        part before the @, then the full name, then the first name. Case,
        spaces, dots and dashes are all ignored.

        A first-name match is only accepted when exactly ONE file could be
        meant. With two Devikas in the folder, guessing is worse than saying
        so — reading the wrong person's worklog is the one mistake here that
        would not look like a mistake.
        """
        if not self.folder or not self.folder.is_dir():
            return None

        def key(text):
            return re.sub(r"[^a-z0-9]", "", str(text).lower())

        available = {}
        for path in sorted(self.folder.glob("*.xls*")):
            if path.name.startswith("~$"):        # Excel's own lock files
                continue
            available.setdefault(key(path.stem), path)

        raw = (person.doc_url or "").strip()
        exact = []
        if raw and not raw.lower().startswith(("http://", "https://")):
            exact.append(Path(raw).stem)
        if person.email:
            exact.append(person.email)
            exact.append(person.email.split("@")[0])
        if person.name:
            exact.append(person.name)

        for candidate in exact:
            found = available.get(key(candidate))
            if found:
                return found

        # Last resort: a file whose name is the start of theirs, or theirs
        # the start of the file's — "devika.xlsx" for Devika Sanil.
        for candidate in ([person.name] if person.name else []):
            want = key(candidate)
            near = [path for name, path in available.items()
                    if want.startswith(name) or name.startswith(want)]
            if len(near) == 1:
                return near[0]
        return None

    def _source(self, person) -> tuple[str, str]:
        """Where this person's workbook comes from: ('file'|'url', where)."""
        local = self._local(person)
        if local is not None:
            return "file", str(local)

        raw = (person.doc_url or "").strip()
        if not raw:
            raise DocError("no doc link or filename in the Registry")

        if raw.lower().startswith(("http://", "https://")) or len(raw) > 30:
            if not self.allow_download:
                raise DocError(
                    "this person's worklog is a link, but downloading is "
                    "switched off and no file for them is in the folder")
            return "url", EXPORT.format(extract_sheet_id(raw))

        where = f" in {self.folder}" if self.folder else ""
        raise DocError(f"no workbook called {raw!r} found{where}")

    # -- opening it ----------------------------------------------------------

    def _book(self, person):
        """The workbook, opened once per FILE rather than once per person.

        Two people genuinely sharing a doc — it happens — then cost one read
        between them instead of two.
        """
        kind, where = self._source(person)
        if where in self._books:
            self.read_report[person.key] = where
            return self._books[where], where

        try:
            from openpyxl import load_workbook
        except ImportError as exc:                        # noqa: BLE001
            raise DocError(
                "openpyxl is not installed — run: pip install openpyxl"
            ) from exc

        if kind == "file":
            source = where
        else:
            try:
                source = io.BytesIO(self.fetch(where))
            except DocError as exc:
                # "Viewers cannot download" refuses the export but leaves
                # the doc readable. Worth one more request before telling
                # somebody their doc is private when it is not.
                book = self._csv_book(person, where, exc)
                if book is None:
                    raise
                self._books[where] = book
                self._grids[where] = {}
                self.read_report[person.key] = where
                return book, where

        try:
            # data_only: a formula cell hands back its last calculated value
            # rather than "=SUM(C2:C9)", which is what a person sees.
            # read_only: these files can be large and are never written to.
            book = load_workbook(source, data_only=True, read_only=True)
        except DocError:
            raise
        except Exception as exc:                          # noqa: BLE001
            raise DocError(f"could not open the workbook: {exc}") from exc

        self._books[where] = book
        self._grids[where] = {}
        self.read_report[person.key] = where
        self.has_pictures[where] = _carries_pictures(source)
        return book, where

    def _csv_book(self, person, where, why):
        """A last try at a doc the export endpoint refused, or None.

        Only for the refusal that means "downloads are switched off", never
        for a doc that genuinely is not shared — a doc nobody may read
        returns Google's sign-in page here too, and one unreadable request
        must not become two for every private doc in the company.

        The tab is the one the person's own link points at. Without a gid
        there is no way to ask for a particular tab, so the doc's FIRST tab
        comes back, which for a doc with an index page in front of the
        worklog is the wrong one — accepted only if it parses as a worklog.
        """
        if getattr(why, "kind", "") != "private":
            return None
        sheet_id = extract_sheet_id((person.doc_url or "").strip())
        if not sheet_id:
            return None
        gid = tab_gid(person.doc_url or "")
        try:
            rows = gviz_rows(sheet_id, gid, self.fetch)
        except DocError:
            return None
        except Exception:                                 # noqa: BLE001
            return None
        if not any(any(str(c).strip() for c in row) for row in rows):
            return None
        title = (getattr(person, "tab_name", "") or "").strip() or "Worklog"
        book = _CsvBook([_CsvSheet(title, rows)])
        if not gid and not self._yields_worklog(book, where, title, person):
            # The doc's front page, not their worklog. Saying nothing is
            # better than reading the index as though it were the log.
            return None
        self.read_report[person.key] = where
        self.tab_report[person.key] = (
            f"{title} (read without downloading — this doc has "
            f"'viewers cannot download' switched on)")
        return book

    def _grid(self, book, where, title) -> list[list[str]]:
        cached = self._grids.setdefault(where, {})
        if title not in cached and isinstance(book, _CsvBook):
            # Already plain strings, and with no cell formats there is
            # nothing for grid_of to inspect.
            cached[title] = [list(row) for row in book[title].rows]
        if title not in cached:
            odd: list[str] = []
            note: dict = {}
            cached[title] = grid_of(book[title], odd, note)
            if odd:
                seen = self.odd_cells.setdefault(where, [])
                seen.append(f"{title} ({len(odd)})")
            if note.get("odd"):
                self.mixed_formats.setdefault(where, []).append(
                    f"{title}: {note['odd']} of {note['dates']} date cells are "
                    f"not {note['order']} like the rest — read as {note['order']}")
        return cached[title]

    def doc_has_pictures(self, person) -> bool:
        """Has this person pasted a picture anywhere in their workbook?"""
        where = self.read_report.get(person.key)
        return bool(self.has_pictures.get(where, False))

    def unused_tabs(self, person) -> list[tuple]:
        """Every other tab in the same workbook, for day_in_another_tab.

        The workbook is already open and its grids are already cached, so
        this costs no download and no second read of the file.
        """
        where = self.read_report.get(person.key)
        book = self._books.get(where)
        if book is None:
            return []
        used = {t.lower() for t in self._tabs_used.get(where, [])}
        # grid_of directly rather than _grid: these tabs are not this
        # person's worklog and must not add their odd cells and their date
        # formats to a report about it. The accumulators are thrown away.
        return [(title, grid_of(book[title], [], {}))
                for title in book.sheetnames if title.lower() not in used]

    def doc_date_order(self, person) -> str:
        """The date order read off EVERY tab of this person's workbook, cached.

        A fresh month tab with only 10/01..10/06 in it cannot tell month-first
        from day-first on its own, and used to fall back to the company
        default — reading Sourabh's 1st of October as the 10th of January. But
        the whole workbook is already open here, and his September tab runs
        past the 12th, so asking all of it at once settles the thin new month
        without touching a doc that genuinely has nothing to say.
        """
        try:
            book, where = self._book(person)
        except DocError:
            return ""
        if where not in self._doc_orders:
            cells = (str(cell)
                     for title in book.sheetnames
                     for row in self._grid(book, where, title)
                     for cell in row)
            self._doc_orders[where] = infer_date_order(cells)
        return self._doc_orders[where]

    # -- which tab holds the worklog ----------------------------------------

    @staticmethod
    def _fingerprint(rows) -> list:
        """The first few cells of a tab, as plain text, for comparing tabs.

        Text only, because the two sides come from different renderers: CSV
        gives "1" where openpyxl gives 1.0, and a date arrives formatted one
        way and as a datetime the other. Comparing what is readable in both
        is enough to tell seven tabs apart and does not pretend to more.
        """
        out = []
        for row in list(rows)[:PROBE_ROWS]:
            for cell in list(row)[:PROBE_COLUMNS]:
                text = " ".join(str(cell if cell is not None else "").split())
                if text:
                    out.append(text.lower()[:40])
        return out

    def _tab_for_gid(self, book, where, person) -> str:
        """The tab this person's link actually points at, or ''.

        Never fatal. A doc read from a local folder cannot be probed, the
        network can fail, and two tabs can begin identically — in every one
        of those cases this says nothing and the usual guessing runs, exactly
        as it did before.
        """
        gid = tab_gid(getattr(person, "doc_url", ""))
        if not gid or not getattr(self, "allow_download", True):
            return ""
        try:
            sheet_id = extract_sheet_id(person.doc_url)
        except DocError:
            return ""

        cached = self._gid_tabs.get((sheet_id, gid), _UNSET)
        if cached is not _UNSET:
            return cached                 # docs are shared; ask Google once

        answer = ""
        try:
            body = self.fetch(GID_PROBE.format(sheet_id, gid),
                              expect_zip=False)
            probe = self._fingerprint(
                csv.reader(io.StringIO(body.decode("utf-8", "replace"))))
            if probe:
                scores = {}
                for title in book.sheetnames:
                    have = set(self._fingerprint(
                        self._grid(book, where, title)))
                    scores[title] = sum(1 for cell in probe if cell in have)
                best = max(scores.values())
                winners = [t for t, n in scores.items() if n == best]
                # A clear single winner, matching most of what was probed.
                # Two tabs that start the same way say nothing, and a tab
                # that matches a third of the probe is not the one.
                if best >= max(2, len(probe) * 0.6) and len(winners) == 1:
                    answer = winners[0]
        except Exception:                                     # noqa: BLE001
            answer = ""
        self._gid_tabs[(sheet_id, gid)] = answer
        return answer

    # Reports parse_sheet fills in as a side effect. A trial parse of a tab
    # that then loses must not leave its answers behind in them.
    _REPORTS = ("column_report", "layout_report", "date_order_report",
                "missing_columns", "filled_down", "header_changes")

    def _yields_worklog(self, book, where, title, person) -> bool:
        """Does this tab actually produce dated worklog rows?

        The gid on a registry link is evidence, not proof. People copy the
        link from the address bar while sitting on whichever tab they last
        looked at, so Sreelakshmi's points at her POA and Tania's at her call
        log — neither is a worklog, and believing the gid outright turned two
        people who read perfectly into a doc that could not be read at all.

        Asking whether the tab parses into dated rows is the only test that
        cannot be fooled by either half of the problem. A header row is not
        enough: the POA tab has cells that resolve to a work column and not
        one readable date beneath them. Nor is the absence of a header row
        disqualifying, which is the whole reason Arya's worklog was skipped.
        """
        keep = {name: copy.copy(getattr(self, name)) for name in self._REPORTS}
        marked = person.key in self.headerless
        try:
            rows = self.parse_sheet(self._grid(book, where, title), person,
                                    where)
            return any(r.get("date") for r in rows)
        except DocError:
            return False
        except Exception:                                     # noqa: BLE001
            return False
        finally:
            for name, was in keep.items():
                setattr(self, name, was)
            if not marked:
                self.headerless.discard(person.key)

    def _choose_tabs(self, book, where, person) -> list[str]:
        """The same four steps the Google reader uses, in the same order.

        Deliberately identical: a doc that reads correctly today must read
        identically after the switch, or the change of reader silently
        becomes a change of data.
        """
        titles = list(book.sheetnames)
        if not titles:
            raise DocError("the workbook has no sheets at all")

        lookup = {t.strip().lower(): t for t in titles}

        override = (getattr(person, "tab_name", "") or "").strip()
        if override:
            wanted = [w.strip() for w in re.split(r"[,;|]", override) if w.strip()]
            missing = [w for w in wanted if w.lower() not in lookup]
            if missing:
                raise DocError(
                    f"the Registry says tab {', '.join(repr(m) for m in missing)}, "
                    f"but this doc has: " + ", ".join(titles))
            chosen = [lookup[w.lower()] for w in wanted]
            self.tab_report[person.key] = f"{' + '.join(chosen)} (from the Registry)"
            return chosen

        if len(titles) == 1:
            self.tab_report[person.key] = f"{titles[0]} (only tab)"
            return titles[:1]

        # The tab the person's own link points at. Below the Registry's Tab
        # column, which is somebody deciding on purpose, and above every
        # guess — because it is not a guess. Guessing beat it for Arya: her
        # worklog tab has no header row, so it scored nothing, and a 2023
        # team roster with tidy headings won instead.
        linked = self._tab_for_gid(book, where, person)
        if linked and self._yields_worklog(book, where, linked, person):
            # ...unless the doc is one tab per month and the link merely names
            # the month they were last on. Rakesh's link opens 'Octo', but his
            # worklog is spread across Octo, Sep, August, …; pinning the linked
            # tab alone would read October and silently drop every month before
            # it, and next month would read October while November went
            # missing. When the linked tab is a period and other period tabs
            # hold rows too, fall through to the merge below, which reads them
            # all and lets each row's own date place it.
            period_siblings = [t for t in titles if t != linked
                               and _looks_like_period(t)
                               and self._tab_has_rows(book, where, t, person)]
            if not (_looks_like_period(linked) and period_siblings):
                self.tab_report[person.key] = (
                    f"{linked} (the tab their link opens)")
                return [linked]

        named = [t for t in titles
                 if any(tab_matches_alias(t, alias) for alias in self.tab_names)]
        if named:
            self.tab_report[person.key] = (
                named[0] if len(named) == 1
                else f"{' + '.join(named)} ({len(named)} tabs merged)")
            return named

        # No tab is NAMED like a worklog, so this doc is the other shape:
        # one tab per period, called 23072026, August, Sep, MAY. Every one of
        # them that holds worklog rows is read, and the date on each row
        # decides which day it belongs to — which is the job the row filter
        # does anyway.
        #
        # It used to keep only the tabs matching the MOST columns, and that
        # quietly lost people. Aakash's August tab is Date | Tasks; the two
        # July tabs he made before it also have a Description, so they scored
        # one higher and his August tab was discarded — along with every day
        # he had worked since the 13th of August. He was reported as not
        # logging for thirty-one working days running, and nudged for it,
        # while the work sat in the same file the whole time. Adding or
        # dropping one column when you start a new month should not erase
        # either half of the year.
        #
        # A readable date is required as well as a work column. A tab of
        # headings with nothing under them scores like a worklog and is a
        # template; the dates are what say somebody actually kept it. This
        # is the one place this reader is stricter than the Google one, which
        # has only the header rows in hand at this point and would need an
        # extra call per tab to ask the same question. The difference is
        # cosmetic: an empty template tab contributes no rows either way, so
        # it can only change what the tab report LISTS, never the hours.
        # Must match the window _is_headed_tab looks at. Kalyani's current
        # tab has 18 blank rows before its header; a shorter window here
        # scored it as headerless (nothing found) while _is_headed_tab, with
        # the full window, still called it headed — so the fallback below
        # refused it as unheaded and the headerless path refused it as
        # headed, and a 1454-row tab with real rows for today scored zero.
        # Must match the window _is_headed_tab looks at. Kalyani's current
        # tab has 18 blank rows before its header; a shorter window here
        # scored it as headerless (nothing found) while _is_headed_tab, with
        # the full window, still called it headed — so the fallback below
        # refused it as unheaded and the headerless path refused it as
        # headed, and a 1454-row tab with real rows for today scored zero.
        scan = self.cfg["doc"].get("max_header_scan_rows", 40)
        scores = {}
        for title in titles:
            grid = self._grid(book, where, title)
            best = 0
            for row in grid[:scan]:
                mapping = resolve_columns([str(c) for c in row], self.aliases)
                if "work" in mapping and len(mapping) >= 2:
                    best = max(best, len(mapping))
            if not best and (self.headerless_rows(grid, True)
                             or self.headerless_columns(grid, True)):
                # A month tab the person simply did not head. Scored as two
                # columns, which is what it yields: a date and the work. Both
                # un-headed shapes count — a date on every row, OR Rakesh's
                # October: a date banner above numbered task/duration rows,
                # which headerless_rows cannot see but headerless_columns can.
                best = 2
            if best and any(parse_date(str(cell), True)
                            for row in grid[1:] for cell in row[:3]):
                scores[title] = best
        if scores:
            picked = [t for t in titles if t in scores]
            spread = sorted(set(scores.values()))
            columns = (f"matched {spread[0]} columns" if len(spread) == 1
                       else f"matched {spread[0]}-{spread[-1]} columns")
            self.tab_report[person.key] = (
                f"{picked[0]} ({columns})" if len(picked) == 1
                else f"{' + '.join(picked)} ({len(picked)} tabs merged, "
                     f"{columns})")
            return picked

        raise DocError("could not tell which tab holds the worklog — tabs are: "
                       + ", ".join(titles))

    # -- reading -------------------------------------------------------------

    def _tab_has_rows(self, book, where, tab, person) -> bool:
        """Does this tab yield any dated worklog rows at all?

        Cached, because the fallback asks it of every tab in the doc and the
        answer costs a parse. Report state is snapshotted and restored the
        same way _yields_worklog does it: a tab that loses must leave nothing
        of itself behind in what the run reports.
        """
        seen = self._tab_rows.get((where, tab))
        if seen is not None:
            return seen
        keep = {name: copy.copy(getattr(self, name)) for name in self._REPORTS}
        try:
            values = self._grid(book, where, tab)
            found = self.parse_sheet(values, person, where=f"the '{tab}' tab")
            answer = any(r.get("date") for r in found)
        except Exception:                                     # noqa: BLE001
            answer = False
        finally:
            for name, was in keep.items():
                setattr(self, name, was)
        self._tab_rows[(where, tab)] = answer
        return answer

    def rows_for(self, person) -> list[dict]:
        started = time.time()
        book, where = self._book(person)
        if where in self._cache:
            return self._cache[where]

        tabs = self._choose_tabs(book, where, person)

        # A doc kept one tab per month, where this month's tab is still
        # empty because the person is writing into last month's.
        #
        # This only matters when the tab was PICKED — by their link's gid, by
        # the Registry's Tab column, or by name. A doc whose tabs are simply
        # named after months already has every one of them read and merged,
        # and each row's own date decides the day it belongs to. But when one
        # tab has been chosen and it turns out to hold nothing, the rest of
        # the doc was never looked at: Sharath's September tab is empty and
        # every September day he has written sits in the August one.
        if len(tabs) == 1 and not self._tab_has_rows(book, where, tabs[0], person):
            spare = [t for t in book.sheetnames if t not in tabs
                     and self._tab_has_rows(book, where, t, person)]
            if spare:
                self.month_fallback[person.key] = (tabs[0], list(spare))
                tabs = spare

        self._tabs_used[where] = list(tabs)

        rows, failures, per_tab = [], [], []
        # Every tab's parse overwrites the per-person reports — which columns
        # matched, which required ones are absent. Read left to right, the
        # LAST tab wins them, and that is routinely the wrong tab: Celeste's
        # worklog is 414 rows in 'Raw Data' beside a one-row
        # 'Feedbacksuggestion', whose two columns were reported as his and
        # put a "no Hours column" note in his email for a doc that has one.
        # So each tab's reports are kept aside, and the tab that supplied
        # the most rows gets to keep them.
        reports: list[tuple] = []
        for tab in tabs:
            values = self._grid(book, where, tab)
            if not values:
                failures.append(f"'{tab}' is empty")
                continue
            before = {name: copy.copy(getattr(self, name))
                      for name in self._REPORTS}
            try:
                found = self.parse_sheet(values, person, where=f"the '{tab}' tab")
                for row in found:
                    row["tab"] = tab
            except DocError as exc:
                # One unreadable tab must not lose the others — a doc split by
                # period often has a stray Notes tab beside the real ones.
                for name, was in before.items():
                    setattr(self, name, was)
                failures.append(str(exc))
                continue
            reports.append((len(found), {name: copy.copy(getattr(self, name))
                                         for name in self._REPORTS}))
            per_tab.append(f"{tab}: {len(found)}")
            rows.extend(found)

        if len(reports) > 1:
            best = max(reports, key=lambda pair: pair[0])[1]
            for name, was in best.items():
                setattr(self, name, was)

        if not rows and failures:
            raise DocError("; ".join(failures))

        # The same de-duplication the Google reader does: identical rows are
        # dropped only ACROSS tabs, never within one. A day written as
        # Task / Task / Task / Break is four real rows, and treating them as
        # duplicates is what once turned an eight-hour day into five.
        rows = _merge_rows(rows)
        if len(tabs) > 1:
            self.tab_report[person.key] += f"  [{', '.join(per_tab)} rows]"

        self._cache[where] = rows
        self._done = getattr(self, "_done", 0) + 1
        print(f"    read {self._done:>3}  {getattr(person, 'name', person.key)}"
              f"  ({time.time() - started:.1f}s)", flush=True)
        if where.lower().startswith("http") and not getattr(self, "prefetched", False):
            # Only downloads need pacing. Files on a disk do not, and nor do
            # docs prefetch() has already downloaded.
            time.sleep(self.cfg["run"].get("read_delay_seconds", 2.5))
        return rows