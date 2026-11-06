"""Reading the One Stop Docs.

Two readers with the same interface:

  GoogleReader — talks to the real Google Sheets API (read-only).
  SampleReader — reads sample_data/docs.json, so the whole pipeline can be
                 run and inspected with no credentials and no real docs.

Everything else in the codebase is identical in both modes, so what you see
in a dry run is genuinely what will happen for real.
"""

import json
import re
import time
from difflib import SequenceMatcher
from datetime import date, datetime, timedelta
from pathlib import Path

from models import Entry


class DocError(Exception):
    """The doc could not be read. The message becomes Entry.problem.

    `kind` names WHICH failure it was, for the few that the person themselves
    can fix in a minute: a doc that was never shared, a link to something that
    is not a Google Sheet, a registry row with no link at all. Those three get
    told what to do about it; everything else is somebody else's job and the
    message alone is enough.
    """

    def __init__(self, message, kind=""):
        super().__init__(message)
        self.kind = kind


def describe_api_error(exc) -> str:
    """Turn a Google API exception into something a person can act on.

    Swallowing these into "HttpError" is useless — the status code and
    Google's own message are the whole diagnosis.
    """
    status, detail = None, ""
    try:
        status = getattr(getattr(exc, "resp", None), "status", None)
        content = getattr(exc, "content", b"")
        if content:
            body = json.loads(content.decode("utf-8", "replace"))
            detail = body.get("error", {}).get("message", "")
    except Exception:  # noqa: BLE001
        detail = ""
    if not detail:
        detail = str(exc)[:200]

    low = detail.lower()

    # The big one: an .xlsx uploaded to Drive is NOT a Google Sheet, and the
    # Sheets API cannot read it. The URL looks identical, which is why this
    # catches people out.
    if ("this operation is not supported" in low
            or "not supported for this document" in low
            or "unable to parse" in low and "range" not in low):
        return ("this looks like an EXCEL file (.xlsx) in Drive, not a Google "
                "Sheet — open it and use File > Save as Google Sheets, then put "
                "the new link in the registry")

    if status == 403:
        return f"no access — share it with the service account ({detail[:90]})"
    if status == 404:
        # 404 has two quite different causes and they need different fixes.
        # An .xlsx sitting in Drive gives exactly this: the Sheets API does not
        # recognise the file at all, so it reports "not found" even though the
        # link opens perfectly in a browser.
        return ("not found by the Sheets API. Two possible reasons, in order "
                "of likelihood: (1) it is an EXCEL file (.xlsx) in Drive, not "
                "a Google Sheet — open it and use File > Save as Google "
                "Sheets, then put the NEW link in the registry; (2) the link "
                "is wrong, or the file was moved or deleted")
    if status == 400:
        if "exceeds grid limits" in low:
            return (f"the cell is outside the tab's grid — the tab is smaller "
                    f"than the range asked for ({detail[:80]})")
        return f"Google rejected the request: {detail[:140]}"
    if status == 429:
        return "rate limited — raise read_delay_seconds in config"
    if "timed out" in low or "timeout" in low:
        return ("the read timed out after four tries. Almost always a passing "
                "network problem rather than anything wrong with the doc — the "
                "next run should pick it up. If the same person times out "
                "several evenings running, their doc is probably very large; "
                "raise run.read_delay_seconds so the job is less bunched up")
    if status is None:
        return detail[:180]          # not a Google error at all
    return f"could not open it (HTTP {status}): {detail[:140]}"


# Hosts a real Sheets link can come from. Anything else in the Doc URL column
# is somebody's worklog kept somewhere this script cannot read.
GOOGLE_HOSTS = ("google.com", "google.co.uk", "goo.gl")

# Google's other products live on the same host and use the same /d/ in their
# URLs, so a link to a Form, a Doc or a Deck sails through the ID match below
# — and a Form's is "/forms/d/e/1FAIp…", which yields the sheet ID "e". That
# then 404s, and the person is told their SHEET is missing or private, which
# is no help at all when what they pasted was a form.
_GOOGLE_PRODUCTS = {"forms": "a Google Form", "document": "a Google Doc",
                    "presentation": "Google Slides",
                    "drawings": "a Google Drawing"}
_NOT_A_SHEET = re.compile(
    r"docs\.google\.com/(?:[a-z]{2,3}/)?(forms|document|presentation|drawings)/",
    re.I)


def extract_sheet_id(url_or_id: str) -> str:
    """Accepts a full Sheets URL or a bare ID and returns the ID.

    A link to somewhere that is NOT Google is caught here rather than left to
    fail against the API, because the API's answer is actively misleading. A
    Notion page, a OneDrive workbook and a SharePoint workbook all come back
    404, which describe_api_error reads — correctly, for a Google link — as
    "this is an .xlsx in Drive, use File > Save as Google Sheets". Following
    that advice for a Notion page is impossible, so the person is sent looking
    for a menu that does not exist while their manager is told the doc is
    broken. Naming the host says the one thing that is actually true.
    """
    if not url_or_id:
        raise DocError("no doc link in the registry", kind="no_link")
    product = _NOT_A_SHEET.search(url_or_id)
    if product:
        kind = _GOOGLE_PRODUCTS[product.group(1).lower()]
        raise DocError(
            f"this link is {kind}, not a Google Sheet — the worklog has to "
            f"be a spreadsheet. Put the link to their One Stop Doc in the "
            f"registry instead", kind="not_sheets")
    match = re.search(r"/d/([a-zA-Z0-9-_]+)", url_or_id)
    if match:
        return match.group(1)

    # Only judge things that are actually URLs — a bare ID has no scheme and
    # must still be accepted, which is how several registries are written.
    text = url_or_id.strip()
    if "://" in text:
        host = text.split("://", 1)[1].split("/", 1)[0].split("@")[-1]
        host = host.split(":")[0].lower()
        if not any(host == g or host.endswith("." + g) for g in GOOGLE_HOSTS):
            raise DocError(
                f"this is not a Google Sheets link ({host}) — the script can "
                f"only read Google Sheets. Ask them to move their worklog to "
                f"the One Stop Doc template and put the new link in the "
                f"registry", kind="not_sheets")
    return text


def tab_gid(url_or_id: str) -> str:
    """The gid a doc link points at, or ''.

    A worklog link is almost always copied from the browser with the person
    sitting on their worklog tab, so it carries that tab's gid — which is the
    plainest statement anybody makes about where their worklog is, and was
    being thrown away. Arya's doc has seven tabs; the one her link names has
    her worklog in it and the one the script guessed is a team roster last
    written in 2023, so she was reported as not having logged for sixty-one
    working days while her hours sat in the tab she had linked.
    """
    found = re.search(r"[#?&]gid=(\d+)", str(url_or_id or ""))
    return found.group(1) if found else ""


WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6,
            "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}

# Separators, everything people actually put between the parts of a date.
# Backslash is in here because Windows keyboards and muscle memory put it
# there often enough to matter, and a cell nobody can read is worse than a
# separator nobody intended.
_SEP = r"[-/.\\]"
_NUMERIC_DATE = re.compile(rf"(\d{{1,4}})\s*{_SEP}\s*(\d{{1,2}})\s*{_SEP}\s*(\d{{2,4}})")

_MONTH_NAMES = {m.lower(): i for i, m in enumerate(
    ["January","February","March","April","May","June",
     "July","August","September","October","November","December"], 1)}
_MONTHS = dict(_MONTH_NAMES)
_MONTHS.update({k[:3]: v for k, v in list(_MONTHS.items())})

# "1st", "22nd", "3rd", "24th" — dropped before a date is read, so the rest
# of the parsing never has to know they were there.
_ORDINAL = re.compile(r"(?<=\d)(?:st|nd|rd|th)\b", re.I)

# A month written in words, in each of the three orders it gets written in,
# with any separator between the parts. The lookarounds keep each pattern
# from biting a piece out of a longer number or word: without them
# "2026 Aug 24" reads its own year's last two digits as a day and comes out
# as the 26th of August 2024.
_MSEP = r"[\s./\\\-]+"
_YMD_TEXT = re.compile(rf"(?<!\d)(\d{{4}}){_MSEP}([A-Za-z]{{3,9}}){_MSEP}(\d{{1,2}})(?!\d)")
_DMY_TEXT = re.compile(rf"(?<!\d)(\d{{1,2}}){_MSEP}([A-Za-z]{{3,9}}){_MSEP}(\d{{2,4}})(?!\d)")
_MDY_TEXT = re.compile(rf"(?<![A-Za-z])([A-Za-z]{{3,9}}){_MSEP}(\d{{1,2}}){_MSEP}(\d{{2,4}})(?!\d)")

# "24 08 2026" — spaces where most docs put slashes. Anchored to the start of
# the cell, because searching for it loose in prose reads "PR 1673 12 2026"
# as a date. A trailing time is fine: the anchor only fixes where it begins.
_SPACED_DATE = re.compile(r"^\s*(\d{1,2})\s+(\d{1,2})\s+(\d{2,4})(?!\d)")
_SPACED_YMD = re.compile(r"^\s*(\d{4})\s+(\d{1,2})\s+(\d{1,2})(?!\d)")


def month_number(word: str):
    """The month a word names, or None — 'Sept', 'Aug', 'august', 'Sep.'.

    Any unambiguous shortening counts, so a doc that writes Sept and a doc
    that writes September are both read. Matching on the first three letters
    alone would be shorter, and would also turn "24 Junk 2026" into June.
    """
    word = str(word or "").strip().strip(".").lower()
    if word in _MONTHS:
        return _MONTHS[word]
    if len(word) >= 3:
        for name, number in _MONTH_NAMES.items():
            if name.startswith(word):
                return number
    return None


def _text_date(text: str):
    """A date whose month is a word, in whichever order it was written.

    "24 Aug 2026", "24-Aug-26" (Excel's own default for a date column),
    "Aug 24, 2026", "August 24 2026", "24th August 2026", "2026-Aug-24",
    "Monday, 1st September 2026". None of these are ambiguous, so unlike the
    all-numeric forms there is nothing here for day_first to settle.
    """
    plain = _ORDINAL.sub("", text).replace(",", " ")
    for pattern, order in ((_YMD_TEXT, "ymd"), (_DMY_TEXT, "dmy"),
                           (_MDY_TEXT, "mdy")):
        for found in pattern.finditer(plain):
            if order == "ymd":
                year, word, day = found.groups()
            elif order == "dmy":
                day, word, year = found.groups()
            else:
                word, day, year = found.groups()
            month = month_number(word)
            if month is None:
                continue          # "Sprint 3 2026" is not the 3rd of anything
            year = int(year)
            try:
                return date(year + 2000 if year < 100 else year,
                            month, int(day))
            except ValueError:
                continue
    return _yearless_date(plain)


# "29 Sept", "Sept 29", "Tuesday, 29 Sept" — a day and a month, no year.
# Sharath's whole worklog is banners like "Worklog - Tuesday, 29 Sept", and
# with no pattern for a yearless date not one of his days was found: the doc
# read as a table of hours belonging to nobody and he was reported as never
# having logged at all.
_DM_TEXT = re.compile(r"(?<!\d)(\d{1,2})\s+([A-Za-z]{3,9})(?![A-Za-z])")
_MD_TEXT = re.compile(r"(?<![A-Za-z])([A-Za-z]{3,9})\s+(\d{1,2})(?!\d)")


def _yearless_date(plain, today=None):
    """A day and a month with no year, placed in the likeliest year.

    Tried only after every pattern carrying a year has failed, because a
    guessed year is worse than a stated one and this must never pre-empt a
    real one.

    The year is the one that puts the date nearest to today. Somebody
    writing "29 Sept" means the 29th of September just gone, or the one
    coming — not the same date two years out — and in January a banner
    reading "28 Dec" belongs to the year before, which taking the current
    year blindly would get wrong by twelve months.
    """
    today = today or date.today()
    for pattern, swapped in ((_DM_TEXT, False), (_MD_TEXT, True)):
        for found in pattern.finditer(plain):
            word, day = (found.group(1), found.group(2)) if swapped else (
                found.group(2), found.group(1))
            month = month_number(word)
            if month is None:
                continue
            best = None
            for year in (today.year - 1, today.year, today.year + 1):
                try:
                    when = date(year, month, int(day))
                except ValueError:
                    continue
                if best is None or abs((when - today).days) < abs(
                        (best - today).days):
                    best = when
            if best is not None:
                return best
    return None


# A run of exactly 8 digits (13082026) or 6 (130826) with nothing either side.
_COMPACT_DATE = re.compile(r"(?<!\d)(\d{8}|\d{6})(?!\d)")

# Dates where a separator was missed between day and month: "0511/2026", "0511-2026".
_ONE_SEP_DATE = re.compile(rf"(?<!\d)(\d{{3,4}})\s*{_SEP}\s*(20\d{{2}}|19\d{{2}}|\d{{2}})(?!\d)")
_ONE_SEP_YMD = re.compile(rf"(?<!\d)(20\d{{2}}|19\d{{2}})\s*{_SEP}\s*(\d{{3,4}})(?!\d)")


# A whole cell that is nothing but a numeric date: "04/09/2026", "9-4-26",
# "24 08 2026". Only whole cells count as evidence about how a doc writes
# its dates — "PR #1673, #1674" is not a date and neither is a version
# number in a note. A month written in words is not evidence either: it
# says nothing about the order this doc uses when it writes digits.
_WHOLE_DATE = re.compile(
    rf"^\s*(\d{{1,2}})\s*(?:{_SEP}\s*|\s)(\d{{1,2}})\s*(?:{_SEP}\s*|\s)(\d{{2,4}})\s*$")

# A date banner is a whole cell too, even though it is not only digits. Arya
# writes "Date:09-17-2026 Thursday" above each day, and the strict rule above
# saw a cell that was not purely a date and refused to take evidence from it
# — so her plainly month-first doc offered nothing, the company's day-first
# default stood, and every banner that could be read both ways had to be
# rescued afterwards by resequence(). A leading label and a trailing weekday
# name are the only decoration allowed: both are unmistakably part of writing
# a date down, and neither can turn a sentence into one.
_WEEKDAY_TAIL = "|".join(WEEKDAYS)
_BANNER_DATE = re.compile(
    rf"^\s*(?:[a-z]{{3,10}}\s*[:.-]\s*)?"
    rf"(\d{{1,2}})\s*(?:{_SEP}\s*|\s)(\d{{1,2}})\s*(?:{_SEP}\s*|\s)(\d{{2,4}})"
    rf"\s*(?:[,.]?\s*(?:{_WEEKDAY_TAIL})\.?)?\s*$", re.I)

MIN_DATES_TO_INFER = 6        # below this a doc has not shown its hand


def _wander(pairs, day_first):
    """Read every date one way, and say how far the doc then wanders.

    The number returned is the total distance travelled, in days, stepping
    from each date to the next. A worklog is kept a day at a time, so under
    the right reading it creeps forward and the total is close to the span
    of the doc. Under the wrong one it is flung between months and back, and
    the total is several times larger.

    Distance rather than direction, because plenty of people add each new
    day at the TOP of the sheet. Marching steadily backwards is just as
    orderly as marching forwards and must not be mistaken for chaos.
    """
    seq = []
    for first, second, year in pairs:
        day, month = (first, second) if day_first else (second, first)
        try:
            seq.append(date(year, month, day))
        except ValueError:
            # Only one reading of this cell is a real date — 04/27 cannot be
            # the 4th of month 27 — so it says nothing either way, and taking
            # the reading that works keeps it out of the argument.
            try:
                seq.append(date(year, day, month))
            except ValueError:
                continue
    if len(seq) < 4:
        return None
    return sum(abs((b - a).days) for a, b in zip(seq, seq[1:]))


# How much tidier one reading has to be before it is believed: at least
# twice as tidy, and at least two months of wandering better in absolute
# terms, so a doc with a couple of ragged entries is not flipped on a whim.
CLEARLY_BETTER = 2.0
BY_AT_LEAST_DAYS = 60


def infer_date_order(texts) -> str:
    """'DMY', 'MDY' or '' — how THIS doc writes its dates, from its own order.

    08/03/2026 is the 8th of March to one colleague and the 3rd of August to
    another, and no company-wide setting can be right for both. Prabhas
    writes month first all the way down — 04/27, 05/01, 09/01 — so his 9th of
    April reads "04/09" and the day-first rule filed it under the 4th of
    September, on top of a day he had actually worked. Devika writes day
    first into a sheet whose locale is American, and needs exactly the
    opposite treatment. Both are real docs; neither is going to change.

    So the doc is asked instead of the config. A worklog is kept a day at a
    time, which means the right reading is the one under which the dates
    march steadily in one direction, and the wrong one is the one that
    scatters them across the calendar. Where a doc has too few dates to be
    sure, or is equally tidy read either way, this returns '' and the
    configured default stands — a guess is only worth having when it is
    better than the alternative.
    """
    pairs = []
    for text in texts:
        text = str(text or "")
        found = _WHOLE_DATE.match(text) or _BANNER_DATE.match(text)
        if not found:
            continue
        first, second, year = (int(g) for g in found.groups())
        pairs.append((first, second, year + 2000 if year < 100 else year))

    if len(pairs) < MIN_DATES_TO_INFER:
        return ""
    as_dmy = _wander(pairs, True)
    as_mdy = _wander(pairs, False)
    if as_dmy is None or as_mdy is None:
        return ""

    # A clear win only. Two readings that wander equally mean the doc never
    # wrote a date that could tell them apart — every cell diagonal, 01/01,
    # 02/02 — and inventing a preference there would be worse than leaving
    # the company setting alone.
    def wins(better, worse):
        return (worse >= CLEARLY_BETTER * better
                and worse - better >= BY_AT_LEAST_DAYS)

    if wins(as_dmy, as_mdy):
        return "DMY"
    if wins(as_mdy, as_dmy):
        return "MDY"
    return ""


def _pick_date(day, month, year, hint, day_first):
    """Choose between the two readings of an ambiguous numeric date.

    Shared by every date format so they all settle ambiguity the same way:
    a weekday name in the cell wins, then whichever reading is a real date,
    then the configured order.
    """
    if year < 100:
        year += 2000
    candidates = []
    for d, m in ((day, month), (month, day)):
        try:
            candidates.append(date(year, m, d))
        except ValueError:
            pass
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    if hint is not None:
        for candidate in candidates:
            if candidate.weekday() == hint:
                return candidate
    return candidates[0] if day_first else candidates[1]


def _weekday_hint(text: str):
    """A weekday name in the cell settles an otherwise ambiguous date."""
    low = f" {text.lower()} "
    for name, index in WEEKDAYS.items():
        if f" {name} " in low or f" {name}," in low:
            return index
    return None


def parse_date(value, day_first=True):
    """Read a date out of whatever someone typed.

    Handles 2026-08-24, 24/08/2026, 08-24-2026, 25/08/26, "24 Aug 2026", and
    real Sheets date values. Where a date is genuinely ambiguous — 02-01-2025
    is either 2 January or 1 February — it uses, in order:

      1. a weekday name in the same cell, if there is one
      2. whichever reading is actually a valid date
      3. the day_first setting from config

    For a range like "25/08/26 8:00pm - 26/08/26 4:00am" it takes the FIRST
    date, so a night shift is filed under the day it started.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()
    if not text:
        return None

    hint = _weekday_hint(text)

    # A month written in words, in any order: "24 August 2026", "24-Aug-26",
    # "Aug 24, 2026", "2026-Aug-24", "Monday, 1st September 2026".
    written = _text_date(text)
    if written:
        return written

    # "13082026" — a date typed with no separators at all. Common enough in
    # real docs, and it parses as nothing without a rule of its own.
    compact = _COMPACT_DATE.search(text)
    if compact:
        digits = compact.group(1)
        if len(digits) == 8:
            pairs = ((int(digits[0:2]), int(digits[2:4]), int(digits[4:8])),
                     (int(digits[6:8]), int(digits[4:6]), int(digits[0:4])))
        else:                                   # 6 digits: 130826
            year = int(digits[4:6]) + 2000
            pairs = ((int(digits[0:2]), int(digits[2:4]), year),)
        for day, month, year in pairs:
            found = _pick_date(day, month, year, hint, day_first)
            if found:
                return found

    match = _NUMERIC_DATE.search(text)     # .search = the FIRST date in a range
    if not match:
        # "24 08 2026" — the same date with spaces where the slashes go.
        # Tried only once nothing else has matched, and only at the start of
        # the cell, so it cannot reach into a sentence and find a date in it.
        spaced = _SPACED_YMD.match(text)
        if spaced:
            year, month, day = (int(g) for g in spaced.groups())
            try:
                return date(year, month, day)
            except ValueError:
                return None
        spaced = _SPACED_DATE.match(text)
        if spaced:
            first, second, third = (int(g) for g in spaced.groups())
            return _pick_date(first, second, third, hint, day_first)

        # "0511/2026" — a date with only one separator where the slash between
        # day and month was accidentally omitted.
        one_sep = _ONE_SEP_DATE.search(text)
        if one_sep:
            first, second = one_sep.groups()
            y = int(second)
            year = y + 2000 if y < 100 else y
            if len(first) == 4:
                pairs = [(int(first[0:2]), int(first[2:4])),
                         (int(first[2:4]), int(first[0:2]))]
            else:
                pairs = [(int(first[0:1]), int(first[1:3])),
                         (int(first[0:2]), int(first[2:3]))]
            for day, month in pairs:
                found = _pick_date(day, month, year, hint, day_first)
                if found:
                    return found

        one_sep_ymd = _ONE_SEP_YMD.search(text)
        if one_sep_ymd:
            first, second = one_sep_ymd.groups()
            year = int(first)
            if len(second) == 4:
                pairs = [(int(second[0:2]), int(second[2:4])),
                         (int(second[2:4]), int(second[0:2]))]
            else:
                pairs = [(int(second[0:1]), int(second[1:3])),
                         (int(second[0:2]), int(second[2:3]))]
            for day, month in pairs:
                found = _pick_date(day, month, year, hint, day_first)
                if found:
                    return found

        return None

    first, second, third = (int(g) for g in match.groups())

    # Leading four-digit number can only be a year: 2026-08-24
    if len(match.group(1)) == 4:
        try:
            return date(first, second, third)
        except ValueError:
            return None

    year = third + 2000 if third < 100 else third

    candidates = []
    for day, month in ((first, second), (second, first)):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            pass
    candidates = list(dict.fromkeys(candidates))

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]                     # only one reading is even valid
    if hint is not None:
        for candidate in candidates:
            if candidate.weekday() == hint:
                return candidate                 # the weekday settles it
    return candidates[0] if day_first else candidates[1]


# A banner cell is a date with, at most, a label in front of it and the day
# name after it: "09/09/2026", "Date: 09/22/2026 Tuesday", "Work Log /
# 01-15-2026 Thursday". What it is NOT is a sentence with a date in it.
#
# parse_date searches, and rightly so — a range like "25/08 8pm - 26/08 4am"
# has to give up its first date. But a banner test built on searching reads
# Karthika's "RE: Worklog Submission for September 18, 2026-Akshaya" as the
# start of a new day, and everything she wrote on the 21st went into the 18th.
# A label in front of the date: "Date:", "Work Log /", "EOD Report ".
# It has to be followed by the date itself, which is what stops the
# opening words of a sentence being mistaken for one — "RE: Worklog
# Submission for September 18" has prose after the colon, not a date.
_BANNER_LABEL = re.compile(r"^[A-Za-z][A-Za-z ]{0,24}?[-–—:/|\s]\s*(?=\d)")

# The same label, but where a WEEKDAY stands between it and the date:
# "Worklog — Tuesday, 29 Sept". The weekday is left in place — it is what
# settles an ambiguous numeric date — and only the label in front of it is
# taken off. Still anchored to a real weekday, so the opening words of a
# sentence cannot qualify.
_BANNER_LABEL_WEEKDAY = re.compile(
    r"^[A-Za-z][A-Za-z ]{0,24}?[-–—:/|]\s*(?=(?:" + "|".join(WEEKDAYS) + r")\b)",
    re.I)

# Every word that legitimately belongs to WRITING a date or a time down.
# Longest first, so stripping "th" never eats into "thursday".
_DATE_WORDS = sorted(
    set(_MONTHS) | set(WEEKDAYS)
    | {"am", "pm", "to", "date", "ist", "hrs", "hr", "st", "nd", "rd", "th"},
    key=len, reverse=True)
# People sign their own banners: Avinash writes every day of 2026 as
# "EOD - 1/21/2026 - Avinash Kaur". The leading "EOD -" comes off as a
# label, but his name sat there as prose and the whole cell was refused —
# so the reader saw none of his 2026 and stopped at July 2025, and he was
# told to correct a year he had already corrected.
#
# Deliberately narrow: a separator, then at most three words of letters and
# no digits at all, up to 24 characters. A name fits; "- call with customer
# about renewal" does not, and "25/08 8pm - 26/08 4am" is protected by the
# digits it contains, which is the case that matters most — that one is a
# night shift whose second half must never be read as a new day.
_BANNER_SIGNATURE = re.compile(
    r"\s*[-–—|,]\s*[A-Za-z][A-Za-z.']*(?:\s+[A-Za-z.']+){0,2}\s*$")
MAX_SIGNATURE = 24

MAX_BANNER_CELL = 60
BANNER_LINES = 5      # a banner cell's date is near the top of it


def whole_cell_date(text, day_first=True):
    """The date this cell IS, or None — never a date it merely contains.

    parse_date searches, and rightly so: a night shift written
    "24/08/26 8:00pm - 25/08/26 4:00am" has to give up its first date. But a
    banner test built on searching reads Karthika's "RE: Worklog Submission
    for September 18, 2026-Akshaya" as the start of a new day, and everything
    she wrote on the 21st was filed under the 18th.

    So the question is not how long the cell is — that range is 33 characters
    and perfectly good — but whether anything is left once the date has been
    accounted for. Take away the digits, the punctuation, the month and day
    names, am/pm: a banner leaves nothing, a sentence leaves its sentence.

    The weekday is NOT removed before parsing, only before judging. It is
    what settles "09/01/2026 Tuesday" as the 1st of September rather than the
    9th of January, and stripping it first threw that away.
    """
    # A banner is often several LINES in one cell: the date on one, the
    # shift on the next, joined by a newline inside the one cell.
    # Run together those read as prose and the day is lost, so each line is
    # judged on its own and the first that is a date wins.
    for line in str(text or "").splitlines()[:BANNER_LINES]:
        found = _line_is_date(line, day_first)
        if found:
            return found
    return None


def _line_is_date(line, day_first=True):
    """One line of a cell: the date it IS, or None."""
    plain = " ".join(str(line or "").split())
    if not plain or len(plain) > MAX_BANNER_CELL:
        return None
    plain = _BANNER_LABEL.sub("", plain, count=1)
    plain = _BANNER_LABEL_WEEKDAY.sub("", plain, count=1)

    # A trailing signature, taken off only when a date is still left in
    # front of it — never when stripping it is what creates the date.
    trailing = _BANNER_SIGNATURE.search(plain)
    if trailing and len(trailing.group(0)) <= MAX_SIGNATURE:
        without = plain[:trailing.start()].strip()
        if re.search(r"\d", without):
            plain = without

    residue = plain.lower()
    for word in _DATE_WORDS:
        residue = residue.replace(word, " ")
    if len(re.sub(r"[^a-z]", "", residue)) > 3:
        return None                      # prose left over: it is a sentence
    return parse_date(plain, day_first)


MIN_BANNERS_TO_RESEQUENCE = 4   # fewer than this is not yet a diary


def resequence(candidates) -> list:
    """Read each date banner the way that keeps the doc in order.

    `candidates` is one (chosen, other) pair per banner, in sheet order.
    `other` is the same cell read with day and month swapped, or None when
    only one reading is a real date. The answer is one date per banner.

    infer_date_order() asks the whole doc a single question and gets a
    single answer, which is right for a doc written one way throughout.
    Devika's is not. She wrote her first July days as 09/07 and 10/07, and
    from the middle of the month on wrote 07/13, 08/03, 09/04 — so the doc
    as a whole is plainly month-first, and read that way the 9th of July
    becomes the 7th of SEPTEMBER. It then lands on the same day as the real
    7th of September further down the sheet, and one Monday is reported
    carrying two days of work: ten rows and 15.7 hours against an
    eight-hour day, on the manager's board and in HR's attachment.

    No one answer can be right for a doc like that, so the question is
    asked per banner instead, using the one thing a worklog reliably is: a
    diary. Days are added one after another, so of all the ways to read the
    banners, take the one that travels the fewest days in total, stepping
    from each banner to the next. Read correctly a diary creeps forward and
    the total is close to the span of the doc; a misread banner is flung
    into another month and back, and pays the fare twice.

    Distance rather than direction, for the same reason as _wander():
    plenty of people add each new day at the TOP of the sheet, and marching
    steadily backwards is just as orderly as marching forwards.

    Ties go to the reading the doc's own date order already chose, so a doc
    that is written one way is left exactly as it was.
    """
    chosen_only = [chosen for chosen, _ in candidates]
    if len(candidates) < MIN_BANNERS_TO_RESEQUENCE:
        return chosen_only

    options = [[chosen] if not other or other == chosen else [chosen, other]
               for chosen, other in candidates]
    if all(len(row) == 1 for row in options):
        return chosen_only            # nothing to decide

    # For each reading of each banner: the cheapest path that reaches it,
    # scored (days travelled, readings swapped), and which reading of the
    # banner above it came from. Swaps are the tie-breaker, never the goal.
    best = [[(None, None)] * len(row) for row in options]
    for k in range(len(options[0])):
        best[0][k] = ((0, 1 if k else 0), None)
    for i in range(1, len(options)):
        for k, here in enumerate(options[i]):
            for j, there in enumerate(options[i - 1]):
                (miles, swaps), _ = best[i - 1][j]
                step = (miles + abs((here - there).days),
                        swaps + (1 if k else 0))
                if best[i][k][0] is None or step < best[i][k][0]:
                    best[i][k] = (step, j)

    at = min(range(len(options[-1])), key=lambda k: best[-1][k][0])
    picked = []
    for i in range(len(options) - 1, -1, -1):
        picked.append(options[i][at])
        at = best[i][at][1]
    return list(reversed(picked))


def is_ambiguous_date(value) -> bool:
    """True when a date could be read two ways and nothing in the cell says which."""
    text = str(value or "")
    if _weekday_hint(text) is not None:
        return False
    if _text_date(text) is not None:
        return False        # a month written in words can only be read one way
    match = _NUMERIC_DATE.search(text) or _SPACED_DATE.match(text)
    if match and len(match.group(1)) != 4:
        first, second, third = (int(g) for g in match.groups())
        year = third + 2000 if third < 100 else third
        valid = 0
        for day, month in ((first, second), (second, first)):
            try:
                date(year, month, day)
                valid += 1
            except ValueError:
                pass
        return valid > 1

    one_sep = _ONE_SEP_DATE.search(text)
    if one_sep:
        first, second = one_sep.groups()
        y = int(second)
        year = y + 2000 if y < 100 else y
        if len(first) == 4:
            pairs = [(int(first[0:2]), int(first[2:4])),
                     (int(first[2:4]), int(first[0:2]))]
        else:
            pairs = [(int(first[0:1]), int(first[1:3])),
                     (int(first[0:2]), int(first[2:3]))]
        valid = 0
        for day, month in pairs:
            try:
                date(year, month, day)
                valid += 1
            except ValueError:
                pass
        return valid > 1

    one_sep_ymd = _ONE_SEP_YMD.search(text)
    if one_sep_ymd:
        first, second = one_sep_ymd.groups()
        year = int(first)
        if len(second) == 4:
            pairs = [(int(second[0:2]), int(second[2:4])),
                     (int(second[2:4]), int(second[0:2]))]
        else:
            pairs = [(int(second[0:1]), int(second[1:3])),
                     (int(second[0:2]), int(second[2:3]))]
        valid = 0
        for day, month in pairs:
            try:
                date(year, month, day)
                valid += 1
            except ValueError:
                pass
        return valid > 1

    return False


def norm(text: str) -> str:
    """Squash a header down so spelling differences stop mattering:
    lowercase, no punctuation, single spaces. 'Hrs.' and 'HRS' both become 'hrs'."""
    text = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    return " ".join(text.split())


def _match_score(header: str, alias: str) -> float:
    """How well one header matches one alias. 0 means no match at all.

    Matching is by WHOLE WORDS, not raw substrings. A plain substring test
    looks reasonable until you notice that "eta" is inside "detail", so an
    ETA column gets read as a Notes column — which is how the wrong value
    ends up in someone's worklog.
    """
    h, a = norm(header), norm(alias)
    if not h or not a:
        return 0.0
    if h == a:
        return 1.0

    h_words, a_words = set(h.split()), set(a.split())
    if a_words <= h_words:
        # "Hours" inside "Total Hours". How MUCH of the header the alias
        # accounts for breaks the tie between two columns that both contain
        # an alias, which is the whole of the difference between an estimate
        # and the time somebody actually spent:
        #
        #   "ETA (hrs)"               contains "Hrs"                 1 word of 2
        #   "Actual time taken (hrs)" contains "Actual Time Taken"   3 words of 4
        #
        # Flat 0.90 for both left the tie to be broken by which column came
        # first in the sheet, so Nivas's ETA column won and his estimates
        # were reported as hours worked. The config has said "longest, most
        # specific first" since the beginning; this is what makes that true.
        return 0.90 + 0.09 * (len(a_words) / len(h_words))
    if h_words <= a_words:
        return 0.85          # "Time Taken" header, "Actual Time Taken" alias

    # Very short aliases ("Dt", "Hrs") are only ever taken as exact matches —
    # they are too small for fuzzy comparison to mean anything.
    if len(a) < 4 or len(h) < 4:
        return 0.0

    ratio = SequenceMatcher(None, h, a).ratio()
    return ratio if ratio >= 0.85 else 0.0


def looks_like_a_value(text, day_first=True) -> bool:
    """Is this cell a VALUE rather than the name of a column?

    A heading says what a column holds; it is never an instance of it.
    Aravind's rows read "4 | review of combo feature | `=4 hrs", and "`=4
    hrs" contains the word hrs, so it matched the hours field and made the
    whole tab look like it had headings — which refused the tab and left him
    reading as a sixty-one day defaulter with a full sheet.
    """
    t = " ".join(str(text or "").split())
    if not t:
        return False
    if says_duration(t) or parse_date(t, day_first) is not None:
        return True
    return bool(re.fullmatch(r"[\d.,]+", t))       # a bare number, like "4"


def resolve_columns(headers, aliases) -> dict:
    """Work out which of THIS doc's headers is which field.

    Every field is scored against every header, best pairs are taken first,
    and no header is ever used for two fields. Returns {field: header} with
    fields it could not find left out entirely.
    """
    pairs = []
    for field, names in aliases.items():
        for header in headers:
            best = max((_match_score(header, alias) for alias in names), default=0.0)
            if best > 0:
                # An estimate is time somebody INTENDED to spend. It is worth
                # having when it is all there is — a doc with an ETA column
                # and nothing else still says something — but it must never
                # beat a column of time actually spent sitting next to it.
                # "Planned Hours" and "Actual Hours" both simply contain
                # "Hours", so without this they tie and the sheet's column
                # order decides, which is how a day of 4.97 worked hours was
                # once reported as 2.67 hours of plan.
                if field == "hours" and looks_like_estimate(header):
                    best *= 0.9
                pairs.append((best, field, header))

    pairs.sort(key=lambda p: -p[0])
    mapping, used_fields, used_headers = {}, set(), set()
    for score, field, header in pairs:
        if field in used_fields or header in used_headers:
            continue
        mapping[field] = header
        used_fields.add(field)
        used_headers.add(header)
    return mapping


# "1." at the head of a numbered task, and the bullets people use instead.
# Arun numbers every task he writes, so the full stop after his "1." looked
# like the end of the first sentence: the one-line summary on his card came
# out as the single character "1.", the whole of his day replaced by its
# number.
_LIST_MARKER = re.compile(r"^\s*(?:\d{1,2}\s*[.)]|[.)\-•*])\s*")
MIN_SENTENCE = 12        # shorter than this is an enumerator, not a sentence


def _first_sentence(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if not text:
        return ""
    text = _LIST_MARKER.sub("", text, count=1)
    parts = re.split(r"(?<=[.!?])\s", text)
    cut, at = parts[0], 1
    # "5h." and "app2." end in a full stop without ending a sentence. Where
    # the first piece is too short to be one, keep taking pieces until it is.
    while len(cut) < MIN_SENTENCE and at < len(parts):
        cut = f"{cut} {parts[at]}".strip()
        at += 1
    if len(cut) > limit:
        cut = cut[:limit].rsplit(" ", 1)[0] + "…"
    return cut


def _same_thing(work: str, note: str) -> bool:
    """Does the detail column add nothing the task column didn't say?

    Containment on its own is too eager. "Audit sheet" sits inside "Reviewed
    and checked the audit sheet" — but the longer one says who did what, and
    throwing it away loses the only real content in the row. So a note only
    counts as a repeat if it is near enough the same LENGTH as well.
    """
    x, y = norm(work), norm(note)
    if not x or not y:
        return False
    if y in x:
        return True                       # the note is already inside the task
    if x in y and len(y) <= len(x) * 1.35:
        return True                       # same thing, trivially reworded
    return SequenceMatcher(None, x, y).ratio() >= 0.80


def _row_text(row: dict) -> str:
    """One row of a worklog as one readable phrase.

    Most templates carry a short task name AND a longer description. Pairing
    them per row keeps "what" next to "how much of it", instead of listing
    every task twice.
    """
    work = str(row.get("work", "") or "").strip()
    note = str(row.get("notes", "") or "").strip()
    if not work:
        return note
    if not note or _same_thing(work, note):
        return work
    return f"{work} — {note}"


# What people type when they mean "nothing here". Left as-is, a dash in the
# Roadblocks column reads as a real blocker, every day, forever — which is how
# somebody ends up flagged "blocked · 11th day" over a row of hyphens.
_PLACEHOLDERS = {
    # norm() strips punctuation, so a cell of "-", "—" or "..." arrives here
    # as the empty string. That is exactly the case this set exists for.
    "",
    "-", "--", "---", "—", "–", ".", "..", "...", "n a", "na", "nil", "none",
    "nothing", "not applicable", "no blockers", "no roadblocks", "no issues",
    "nothing to report", "nothing", "null", "x",
}


def clean_cell(value) -> str:
    """A cell's real content, with filler treated as empty."""
    text = " ".join(str(value or "").split())
    return "" if norm(text) in _PLACEHOLDERS else text


_HOURS_RANGE = re.compile(
    r"(\d{1,2})[:.](\d{2})\s*(am|pm)?\s*(?:-|–|—|to)\s*(\d{1,2})[:.](\d{2})\s*(am|pm)?",
    re.I)
# The hours and minutes parts are matched SEPARATELY, because a great many
# entries have only one of them. "5 min" with no hours part at all is the
# common case, and reading its 5 as five hours is how a 9-hour day became 59.
# The lookahead, rather than \b, is what makes "7hr30min" work.
#
# \b needs a non-word character after the unit, and in "7hr30min" the "r" is
# followed by "3" — both word characters, so there is no boundary and the
# hours half simply did not match. The minutes half did, and seven and a half
# hours was read as thirty minutes. "(?![a-z])" asks the real question
# instead: is the unit finished? A digit ends it; another letter does not, so
# "3 March" still cannot be read as three minutes.
#
# The number itself is "\.\d+ first, then \d+\.?\d*", in that order, because
# people write ".5 hrs" as often as "0.5 hrs" and a pattern starting at \d+
# cannot match a leading dot. It does not fail cleanly either: the engine
# steps past the dot and matches the 5 on its own, so half an hour was read
# as five hours. The dot alternative has to come FIRST — offered second it
# never runs, since \d+ already matched at the later position.
_NUMBER = r"(?:\.\d+|\d+(?:\.\d+)?)"
# The unit vocabularies, written once and used by every pattern below, so a
# spelling added here is understood everywhere at once — when a cell is
# parsed, when the trailing unit after "07:30" is allowed, and when a column
# is being judged on its content.
#
# "mnts" is in the minutes list because a whole team writes it that way:
# "10 mnts", "1 hrs 30 mnts", "2 hour 15 mnts". Unrecognised, "10 mnts" fell
# past every unit matcher to the bare-number fallback and came back as TEN
# HOURS, while "40 mnts" came back as nothing at all — over the 24-hour
# ceiling as hours, so silently dropped. One nine-hour day read as thirty-six.
_HOUR_UNIT = r"hrs?|hours?|h"
_MINUTE_UNIT = r"mins?|minutes?|minuts?|mnts?|mints?|mns?|m"
_HOURS_PART = re.compile(rf"({_NUMBER})\s*(?:{_HOUR_UNIT})(?![a-z])", re.I)
_MINUTES_PART = re.compile(rf"({_NUMBER})\s*(?:{_MINUTE_UNIT})(?![a-z])",
                           re.I)
# Every letter in the cell, once the units above are struck out of it. The
# bare-number fallback at the end of parse_hours uses this to tell a cell
# that really is just a number — "2", "0.75", the documented "2" with a
# stray backtick after it, "2.hr" — from one carrying a word we did not
# understand. Guessing on the second kind is what turned "10 mnts" into ten
# hours, and the next unknown spelling would do it again; left unread it is
# merely unread, and the person is asked for the time rather than filed
# under a figure nobody typed.
_UNIT_WORDS = re.compile(rf"(?:{_HOUR_UNIT}|{_MINUTE_UNIT})", re.I)
_A_LETTER = re.compile(r"[a-z]", re.I)
# "1 hr 30", "4 hours 30", "3h 45" — an hours unit, then a bare number and
# nothing else. That number is minutes: nobody writes "1 hr 30" meaning one
# hour and thirty hours. Read as hours-only it came back as 1.0, losing a
# third of the row, and the tail is anchored to the end of the cell so
# "1 hr, 30 tickets closed" cannot be swept in.
_TRAILING_MINUTES = re.compile(r"^[\s,;/&+-]*(\d{1,2})\s*$")
# "1:30", "07:30", "07:30hrs", "7:30 hrs". The trailing unit is optional and
# must be allowed: without it, "07:30hrs" fell through to the hours/minutes
# matcher, which found "30hrs" and read seven and a half hours as thirty.
# The unit after it may be ANY of them, or none. "03:00mins" is three hours
# written by somebody whose column is all hh:mm and who typed the wrong word
# after it — read as minutes it came to zero, so the row went unread, while
# the "00:30mins" two cells below it read as half an hour perfectly well.
# hh:mm is hh:mm whatever is written after it.
# Seconds are optional because a Sheets duration cell hands back the full
# "0:52:00", and without them "1:30:00" fell past this branch to the bare
# number matcher and came back as one hour instead of one and a half.
_HOURS_CLOCK = re.compile(
    rf"^(\d{{1,2}}):([0-5]\d)(?::[0-5]\d)?\s*(?:{_HOUR_UNIT}|{_MINUTE_UNIT})?$",
    re.I)
_TOTALS_CELL = re.compile(r"^\s*(?:grand\s+)?total\b", re.I)


def is_totals_cell(value) -> bool:
    """A "Total = 8 hours 46 minutes" cell at the foot of a day's table.

    That figure is the sum of the rows above it, so counting it as another
    row adds the whole day a second time. An hours cell beginning with the
    word "total" is never a task's duration, which makes this safe to key on.
    """
    return bool(_TOTALS_CELL.match(str(value or "")))


# A totals row whose marker is in the TASK column, not the hours one:
# "Total working hr | 8 hr". The hours cell there is an ordinary duration and
# says nothing, so keying on it alone counted Rohini's daily total as a ninth
# task — her eight tasks came to 6.52 hours, her own total row added 8 more,
# and her manager's card read 14.52.
#
# Tight on purpose. "Total" starts plenty of real tasks: Sreelakshmi logs
# "Total weekly rating" and Avinash writes "Total tickets read - 50". So the
# cell has to be short AND name time, not merely begin with the word.
_TOTALS_WORDS = ("hr", "hrs", "hour", "hours", "time", "working", "duration")
MAX_TOTALS_LABEL = 30


# "Total = 3 hrs" as a TASK's duration, not a day's. Aravind labels every
# row that way, and an hours-cell-only rule threw away his entire 2026 — the
# whole doc read as empty and he was chased for sixty-one days.
_TOTALS_PREFIX = re.compile(r"^\s*(?:grand\s+)?total\b\s*[:=-]?\s*", re.I)


def without_totals_label(value) -> str:
    """'Total = 3 hrs' -> '3 hrs'. Leaves anything else alone."""
    return _TOTALS_PREFIX.sub("", str(value or ""), count=1).strip()


# A cell holding a clock reading: "09:17", "9:00 AM", "23:30". Note this
# tests a VALUE — looks_like_time_of_day tests a HEADING, and using that
# one here quietly rejected every row.
_CLOCK = re.compile(r"^\s*\d{1,2}\s*[:.]\s*[0-5]\d\s*(?:[ap]\.?m\.?)?\s*$", re.I)


def _span_of(row) -> str:
    """'09:17' + '10:45' -> '09:17 - 10:45', or '' when it is not a span.

    Both ends have to be clock times. One alone says nothing — a start with
    no end is a day still in progress, and guessing when it finished would
    put hours against work nobody has done yet.
    """
    start = " ".join(str(row.get("start", "") or "").split())
    end = " ".join(str(row.get("end", "") or "").split())
    if not start or not end:
        return ""
    if not (_CLOCK.match(start) and _CLOCK.match(end)):
        return ""
    return f"{start} - {end}"


# A doc holding no more than this many days is not a diary — it is a page
# that gets wiped and rewritten.
MAX_DAYS_IN_A_CLEARED_DOC = 2


def _cleared_each_day(days, asked) -> str:
    """"This doc is rewritten daily", or "" — a note, never a verdict.

    P Sabary's EOD sheet holds one day: today's, twelve rows of it, filled
    in properly. Yesterday's was there yesterday and has been cleared to
    make room. Every day before the one in the doc therefore reads as a
    miss, and the board said he had logged nothing for nine days running
    while he had in fact written up every one of them.

    The test is deliberately narrow, because "one day in the doc" on its
    own is also what a new joiner looks like, and telling HR a joiner is
    wiping their doc would be worse than saying nothing. What separates
    them is writing dated AFTER the day being asked about: that proves the
    doc was in use on the day in question, so the day's absence is a
    deletion rather than something not yet written.
    """
    if not days or len(days) > MAX_DAYS_IN_A_CLEARED_DOC:
        return ""
    if asked in days or not any(d > asked for d in days):
        return ""
    kept = "one day" if len(days) == 1 else f"{len(days)} days"
    return (f"This doc only ever holds {kept} — the most recent. Earlier "
            f"days are cleared out to make room, so there is nothing here "
            f"for this date. It does not mean the day was not written up.")


def is_totals_row(work, hours="") -> bool:
    """Is this the day's total, rather than another task?"""
    named = " ".join(str(work or "").split())
    # A day's total is the FOOT of a table: it sums the rows above and names
    # no task of its own. A row that names real work and happens to write its
    # duration as "Total = 3 hrs" is that work's duration, and dropping it
    # loses the task as well as the figure.
    if is_totals_cell(hours) and (not named or _TOTALS_CELL.match(named)):
        return True
    text = " ".join(str(work or "").split())
    if not text or len(text) > MAX_TOTALS_LABEL or not _TOTALS_CELL.match(text):
        return False
    words = set(norm(text).split())
    return bool(words & set(_TOTALS_WORDS)) or words <= {"grand", "total"}


# A duration written against each task, the way people annotate a list they
# are typing into one cell:
#
#     Sync api changes on logout  -- 1 hr
#     App regression testing & bugfixes - 3 - 4 hr
#     MT32 issue troubleshooting [ 1 hr ]
#     admin mode ui change - 30 min - 1 hr
#
# NOT anchored to the end of a line, because by the time this is asked the
# cell has been flattened and the newlines that separated the tasks are
# spaces. What marks a duration here is the separator in front of it and
# the unit behind it, and those survive flattening.
#
# The unit is compulsory. Without it "fixing issue 3" reads as three hours,
# and a worklog is full of bare numbers that are ticket counts, device
# counts and version numbers — never durations. "m" alone is not accepted
# either: unanchored, it would match the "m" of any word.
_TRAILING_TIME = re.compile(
    r"""[-–—:\[(]                    # a separator introduces the figure
        \s*
        (\d{1,2}(?:[.:]\d{1,2})?)     # the figure, or the low end of a range
        \s*
        (?:(?:[-–—]|to)\s*\d{1,2}(?:[.:]\d{1,2})?\s*)?   # "3 - 4", "1 to 2"
        (hrs?|hours?|mins?|minutes?)\b""",
    re.I | re.X)

MIN_TIMED_LINES = 2       # one annotated task in a list is a coincidence


def hours_in_text(value, precision=2):
    """Total the durations people write at the end of each line of work.

    For the style above, where the time never gets a column of its own and
    is simply appended to each task inside the same cell. Sandeep's whole
    September is written this way, and without this his days read as logged
    with no time against any of them — which is a reminder email every
    night for a doc that records its hours perfectly well, just not in a
    column.

    A RANGE takes its lower end. "3 - 4 hr" could fairly be read as three,
    four or three and a half, and of those three is the only one that
    cannot overstate what somebody did. Reporting more hours than were
    worked is the worse mistake here: it goes on a manager's board.

    Returns None rather than 0 when the text is not written this way, so a
    caller can tell "no times here" from "times totalling nothing".
    """
    total, timed = 0.0, 0
    for found in _TRAILING_TIME.finditer(str(value or "")):
        figure, unit = found.group(1), found.group(2).lower()
        try:
            number = float(figure.replace(":", "."))
        except ValueError:
            continue
        hours = number / 60 if unit.startswith("m") else number
        if 0 < hours <= 24:
            total += hours
            timed += 1
    if timed < MIN_TIMED_LINES or not 0 < total <= 24:
        return None
    return round(total, precision)


def parse_hours(value, precision=2):
    """Read a number of hours out of whatever someone typed, or None.

    People do not type bare decimals. Real docs contain "3 hr 30 min",
    "5 min", "7.5", "8 hrs", "1:30" and "9:00 AM - 5:30 PM" — all in the
    same column, often on consecutive rows.

    Minutes are the dangerous case. A cell reading "41 min" that falls
    through to "any number in the text" comes back as 41 HOURS, which is
    both wrong and, being over a day, then silently discarded. Hours and
    minutes are therefore matched by their own units, never by position.

    `precision` exists because rounding each row to two decimals and then
    adding them up loses about a minute a day. Callers that are summing pass
    a higher precision and round once, at the end.
    """
    text = clean_cell(value)
    if not text or is_totals_cell(text):
        return None

    low = text.lower().replace(",", ".")

    # 9:00 - 17:30, or 8:00pm - 4:00am for a night shift
    span = _HOURS_RANGE.search(low)
    if span:
        h1, m1, ap1, h2, m2, ap2 = span.groups()
        h1, m1, h2, m2 = int(h1), int(m1), int(h2), int(m2)

        def oclock(hour, minute, meridiem):
            """One end of the range, as hours since midnight.

            An end with am or pm on it is read off a twelve-hour clock;
            without one it is read exactly as typed. Putting the second
            case through "% 12" as well was wrong in one place and it is
            the place people write most: noon. "12:30 - 1:00pm" had its
            12:30 turned into half past midnight, and half an hour became
            twelve and a half.
            """
            if meridiem:
                return hour % 12 + (12 if meridiem == "pm" else 0) + minute / 60
            return hour + minute / 60

        start, end = oclock(h1, m1, ap1), oclock(h2, m2, ap2)
        if end <= start:
            # A range that ends before it starts is short by TWELVE hours or
            # by twenty-four, and the two are a world apart. "12:30-1:00" is
            # half past noon to one o'clock — half an hour, written off the
            # wall clock with the pm left off. "8:00pm-4:00am" is a night
            # shift that really did run past midnight.
            #
            # Twelve is the common case and used to be the wrong one: a row
            # of "12:30-1:00" came back as 12.5 hours, which turned an
            # eight-hour Monday of half-hour rows into twenty and put it on
            # every manager's board. Only two things say a range genuinely
            # crossed midnight — it was written pm to am, or an hour past
            # twelve proves a 24-hour clock, where 1:00 cannot mean the
            # afternoon. Everything else gets the twelve-hour reading.
            #
            # Note this is also right for a night shift typed WITHOUT the
            # meridiem: "9:00-5:00" meant as 9pm to 5am is eight hours, and
            # so is 9am to 5pm. Under twelve hours the two readings agree,
            # which is why preferring the shorter one costs nothing.
            crossed_midnight = ((ap1 == "pm" and ap2 == "am")
                                or h1 > 12 or h2 > 12)
            end += 24 if crossed_midnight or end + 12 <= start else 12
        total = end - start
        return round(total, precision) if 0 < total <= 24 else None

    # 1:30, 07:30, 07:30hrs — one and a half hours, seven and a half hours.
    # Checked BEFORE the unit matcher below, which would otherwise see the
    # "30hrs" inside "07:30hrs" and return thirty.
    clock = _HOURS_CLOCK.match(low)
    if clock:
        total = int(clock.group(1)) + int(clock.group(2)) / 60
        # The same ceiling every other branch applies. Without it this one
        # alone would hand back a figure no day can hold: a real doc has
        # "30:00hrs" in it, which came through as thirty hours for one task.
        return round(total, precision) if 0 < total <= 24 else None

    # "3 hr 30 min", "3 hrs 1 min", "8 hrs", "5 min", "45m", "1h 30m"
    hours_part = _HOURS_PART.search(low)
    minutes_part = _MINUTES_PART.search(low)
    if hours_part or minutes_part:
        total = 0.0
        if hours_part:
            total += float(hours_part.group(1))
        if minutes_part:
            total += float(minutes_part.group(1)) / 60
        elif hours_part:
            # "1 hr 30" — the minutes are there, just without their unit.
            tail = _TRAILING_MINUTES.match(low[hours_part.end():])
            if tail and int(tail.group(1)) < 60:
                total += int(tail.group(1)) / 60
        return round(total, precision) if 0 < total <= 24 else None

    # A plain number with no unit at all is taken as hours — but only if the
    # cell really is a plain number. A cell whose number is followed by a
    # WORD we did not recognise is not a bare number, and reading it as one
    # is a guess with nothing behind it: "10 mnts" came back as ten hours and
    # "8 tickets" as eight. Anything still lettered once the known units are
    # struck out means we do not know what the cell says, and not knowing is
    # reported as "no time recorded" rather than invented.
    number = re.search(_NUMBER, low)
    if number and not _A_LETTER.search(_UNIT_WORDS.sub(" ", low)):
        total = float(number.group())
        return round(total, precision) if 0 < total <= 24 else None
    return None


# A cell that is unmistakably a length of time: it carries a unit, or it is
# written on a clock. Deliberately NOT satisfied by a bare number — "24" is a
# day of the month, an SL number, a percentage, a ticket count. Bare numbers
# are still READ as hours once a column has been chosen; they just cannot be
# the evidence that chooses it.
_DURATION_UNIT = re.compile(rf"\d\s*(?:{_HOUR_UNIT}|{_MINUTE_UNIT})\b", re.I)
_DURATION_CLOCK = re.compile(rf"^\d{{1,2}}:[0-5]\d\s*(?:{_HOUR_UNIT})?\s*$", re.I)


# Used for `hours` only when no measured time column was found. Defined here
# as well as in config so an older config.yaml still gets the behaviour. Every
# setting this file reads has a working default: nobody should have to paste a
# line into their config to stop a feature silently doing nothing.
DEFAULT_HOURS_FALLBACKS = ["ETA", "Est Time", "Estimated Time", "Estimate",
                           "Planned Hours"]

MAX_HEADING_LENGTH = 40   # a column heading is a label, not a sentence
MAX_HEADING_WORDS = 4     # and a short one — "Actual time taken (hrs)" is four
UNNAMED_COLUMN = "<unnamed column "   # a blank heading, kept distinct while scoring
CONTENT_SAMPLE_ROWS = 80      # how far down a sheet to look when scoring columns


def looks_like_duration(value) -> bool:
    """Is this cell, on its own, obviously an amount of time?"""
    text = clean_cell(value)
    if not text or len(text) > 24 or is_totals_cell(text):
        return False
    if parse_hours(text) is None:
        return False
    return bool(_DURATION_UNIT.search(text) or _DURATION_CLOCK.match(text))


# Headings that mean a moment in the day rather than a length of time. A
# "Timestamp(IST)" column is full of 10:30 and 14:15, every one of which
# passes for a duration on its own — and Prabhas's doc has one sitting two
# columns from his real hours. Read as durations they came to 17 hours in a
# day, which is not a reading error anybody would spot on a card.
_TIME_OF_DAY = re.compile(
    r"\b(time\s*stamp|timestamp|start(ed|ing)?|end(ed|ing)?|finish|"
    r"log\s*(in|out)|login|logout|sign\s*(in|out)|clock\s*(in|out)|"
    r"punch|entry\s*time|exit|arriv\w*|depart\w*|shift\s*(start|end))\b",
    re.I)


def looks_like_time_of_day(header: str) -> bool:
    """Does this heading name a clock reading rather than a length?"""
    return bool(_TIME_OF_DAY.search(str(header or "")))

# Headings that name time somebody EXPECTED to spend rather than time they
# spent. Prabhas's table carries "Planned Hours" and "Actual Hours" side by
# side; both match an hours alias, both are full of "20 min", and the
# planned one happened to win. His day came out as 2.67 hours of estimate
# instead of 4.97 hours of work.
_ESTIMATE_WORDS = re.compile(
    r"\b(planned|plan|eta|estimate[sd]?|estimated|expected|target|"
    r"allotted|allocated|budget(ed)?|forecast|proposed|scheduled)\b", re.I)


# A duration that says so IN THE CELL: a unit, or a clock-style h:mm. Used
# only where there is no heading to lean on, so the cell has to carry its own
# meaning. parse_hours is deliberately generous — it reads "1 609 554 4312"
# as one hour, which is right for a column somebody has labelled Duration and
# catastrophic for a column being chosen BY its contents.
_SAYS_DURATION = re.compile(
    r"\d\s*(?:h|hr|hrs|hour|hours|m|min|mins|minute|minutes)\b"
    r"|\d{1,2}\s*:\s*[0-5]\d(?!\s*:)", re.I)


def says_duration(value) -> bool:
    """True only when the cell itself says it is a length of time."""
    return bool(_SAYS_DURATION.search(str(value or "")))


def looks_like_estimate(header: str) -> bool:
    """Does this heading name intended time rather than spent time?"""
    return bool(_ESTIMATE_WORDS.search(str(header or "")))

# Headings that say the column holds MINUTES rather than hours. A bare number
# in such a column is 40 minutes, not 40 hours — which is otherwise silently
# discarded by the sanity check that rejects anything > 24 hours.
# Examples: "ETA (min)", "Duration (mins)", "Time (minutes)", "Min".
_MINUTES_COLUMN = re.compile(
    r"(?:^|[\s(])\s*(?:min(?:ute)?s?)\s*(?:$|[)\s])", re.I)


def looks_like_minutes_column(header: str) -> bool:
    """Does this heading say the column is in minutes rather than hours?"""
    return bool(_MINUTES_COLUMN.search(str(header or "")))

def looks_like_plain_hours(value) -> bool:
    """A bare number that would be a sensible number of hours.

    Not evidence enough to CHOOSE a column — "8" is also a row number, a
    ticket count, a day of the month. But it is enough to keep one: a
    column of 0.5, 1, 2.5, 3 under a heading that already matched is
    somebody recording their hours without writing "hrs" after each, and
    swapping it out for a column of clock times makes the day worse.
    """
    text = clean_cell(value)
    if not text or is_totals_cell(text):
        return False
    try:
        number = float(text)
    except ValueError:
        return False
    return 0 < number <= 24


def plain_hours_ratio(cells) -> tuple:
    """(how many cells are plausible bare hour figures, how many were filled)."""
    filled = [c for c in cells if clean_cell(c)]
    return (sum(1 for c in filled
                if looks_like_plain_hours(c) or looks_like_duration(c)),
            len(filled))


def duration_ratio(cells) -> tuple:
    """(how many cells look like durations, how many were filled at all)."""
    filled = [c for c in cells if clean_cell(c)]
    return sum(1 for c in filled if looks_like_duration(c)), len(filled)


def tab_matches_alias(title: str, alias: str) -> bool:
    """Is this tab the alias, or the alias plus a part number?

    "worklog-1", "Worklog 2", "Work Log 2025" are all the Worklog tab, split
    by period. "Worklog Summary" and "Call Log" are not, and must not be
    swept in — which is why the leftover has to contain a digit and no real
    extra word. Anything looser starts merging a summary tab into the data
    it summarises, and the hours double.
    """
    t, a = norm(title), norm(alias)
    if not t or not a:
        return False
    if t == a:
        return True
    # "Work Logs" is the Work Log tab. One person's doc had fifteen tabs, one
    # of them called exactly that, and because no alias matched it the doc
    # fell through to scoring tabs by their header row — which her worklog
    # loses, since its headers sit below the top of the sheet. She was
    # reported as an unreadable doc for weeks with the tab in plain sight.
    # A trailing "s" is the whole rule: it cannot turn "Call Log" into a
    # worklog, or sweep in a summary, because the stem still has to match.
    if t == a + "s":
        return True
    if not t.startswith(a + " "):
        return False
    rest = t[len(a):].strip()
    if not any(c.isdigit() for c in rest):
        return False
    # "part 2", "v3", "2025 26" are fine. "summary 2" is not.
    return all(len(word) <= 4 or word.isdigit() for word in rest.split())


# How far apart two of a day's rows can sit and still be the same block.
# A new day in a section layout is announced by five lines — a blank, the
# word WORKLOG, the date, the shift times, the header — so a real break is
# at least six. Inside one day the parser skips the odd blank spacer and the
# occasional repeated header, which is three at the outside. Four is the gap
# that separates those two things and belongs to neither.
SAME_BLOCK_GAP = 4


def day_blocks(rows: list[dict]) -> list[list[dict]]:
    """One day's rows, grouped into the runs they occupy in the sheet.

    A day is normally one run. Two runs mean the date is in the sheet twice,
    or a day between them lost its date and was swept into this one — and
    which of those it is decides whether the day should be counted once or
    twice, so the grouping has to exist before either question is asked.

    A change of TAB also starts a new block: line numbers are counted per
    tab, so row 50 of one tab and row 50 of another are not neighbours and
    the arithmetic below would otherwise treat them as the same row.
    """
    blocks: list[list[dict]] = []
    run: list[dict] = []
    for row in rows:
        line, tab = row.get("_row_no"), row.get("tab")
        if run:
            last = run[-1]
            broken = (tab != last.get("tab")
                      or line is None or last.get("_row_no") is None
                      or line - last["_row_no"] > SAME_BLOCK_GAP)
            if broken:
                blocks.append(run)
                run = []
        run.append(row)
    if run:
        blocks.append(run)
    return blocks


def _block_signature(block: list[dict]) -> tuple:
    """What a block SAYS, with nothing about where it sits in the sheet."""
    def fields(row):
        return tuple(sorted(
            (key, " ".join(str(row.get(key) or "").split()))
            for key in row
            if not key.startswith("_") and key not in ("date", "tab")))
    return tuple(fields(row) for row in block)


def drop_repeated_blocks(blocks: list[list[dict]]) -> tuple[list[dict], int]:
    """(the rows to count, how many blocks were dropped as repeats).

    People build next week's tables in advance and paste the week twice. One
    doc has sixteen dates written more than once and five of them are the
    same week pasted a second time, so a real nine-hour Tuesday reached the
    board as eighteen — a number nobody can question, because it is the
    honest sum of what is in the sheet.

    A block is dropped only when it is IDENTICAL to one already counted:
    the same rows, saying the same things, in the same order. That is a
    copy-paste and nothing else. Two blocks for one date with different work
    in them are a split shift, or a day that lost its date, and both of those
    are counted in full — the flag says the date appears twice either way.

    Deliberately stricter than the row-level dedupe _merge_rows does across
    tabs, and for the same reason it refuses to work within a tab: a day
    really can read Task / Task / Task, and dropping those loses a real
    morning. Eight rows repeating with the same notes and the same durations
    cannot happen by accident.
    """
    kept, seen, repeats = [], set(), 0
    for block in blocks:
        signature = _block_signature(block)
        if signature in seen:
            repeats += 1
            continue
        seen.add(signature)
        kept.extend(block)
    return kept, repeats


def _merge_rows(rows: list[dict]) -> list[dict]:
    """Combine rows gathered from several tabs into one history.

    Sorted by date, with duplicates removed — but only ACROSS tabs.

    The dedupe is here because someone starting a new tab often pastes the
    last few rows of the old one across as a running-start, and counting
    those twice doubles their hours for those days.

    Within a single tab it is wrong, and quietly so. Sowmya's day reads:

        1  Task   01:00hrs
        2  Task   01:00hrs
        3  Task   02:00hrs
        4  Task   01:30hrs
        5  Task   01:00hrs
        6  Break  00:30hrs

    Four of those rows say the same thing in the same words for the same
    length of time, because that is what an hour of work looks like when the
    Activity column holds a category rather than a description. Treating
    them as one copy cost her three hours off an eight-hour day, and nothing
    anywhere said so — the card just read 5.

    So a row is only ever dropped when an identical one was already seen in a
    DIFFERENT tab. Repetition inside one tab is a person doing the same kind
    of thing twice, which is not a duplicate at all.
    """
    seen, out = {}, []
    for row in rows:
        fingerprint = (row.get("date"),
                       norm(str(row.get("work", ""))),
                       str(row.get("hours", "")).strip())
        tab = row.get("tab", "")
        if fingerprint in seen and seen[fingerprint] != tab:
            continue
        seen.setdefault(fingerprint, tab)
        out.append(row)
    out.sort(key=lambda r: (r.get("date") or date.min))
    return out


def _summarise(pieces: list[str], limit: int) -> str:
    """Stand in for a missing one-liner without lying about the day.

    Cutting the joined text at N characters lands mid-word and mid-task, so
    the summary reads as though the person stopped typing. Take the first
    whole task instead and say how many others there were — shorter, true,
    and it never ends in the middle of a word.
    """
    pieces = [p for p in pieces if p and p.strip()]
    if not pieces:
        return ""
    first = _first_sentence(pieces[0], limit)
    rest = len(pieces) - 1
    return f"{first} (+{rest} more)" if rest > 0 else first


class BaseReader:
    def __init__(self, cfg):
        self.cfg = cfg
        # Each field maps to a LIST of possible header spellings.
        raw = cfg["doc"]["columns"]
        self.aliases = {f: (v if isinstance(v, list) else [v]) for f, v in raw.items()}
        # What to CALL each field in messages. Separate from the alias lists,
        # which are ordered for matching accuracy rather than readability.
        defaults = {f: names[0] for f, names in self.aliases.items()}
        defaults.update(cfg["doc"].get("labels", {}) or {})
        self.labels = defaults
        self.column_report: dict[str, dict] = {}
        self.layout_report: dict[str, str] = {}
        # Which way round each doc writes its dates, and how that was decided.
        self.date_order_report: dict[str, str] = {}
        self.ambiguous_dates: set = set()
        # Docs whose columns were worked out from the shape of the data
        # because the tab carries no headings at all. Worth reporting: it is
        # the one case where the column meanings are inferred rather than read.
        self.headerless: set = set()
        # person.key -> how many rows inherited their date from a merged cell
        self.filled_down: dict[str, int] = {}
        # person.key -> [(as the doc's date order read it, as the sheet's own
        # order settled it), ...] for banners read the other way round
        self.resequenced: dict[str, list] = {}
        # person.key -> required columns their doc simply does not have
        self.missing_columns: dict[str, list] = {}
        # people whose hours came from an ESTIMATE column, not a measured one
        self.estimated_hours: set = set()
        # person.key -> {header row of each block whose hours are estimates}
        self.estimated_blocks: dict[str, set] = {}
        # person.key -> headings refused as hours because they name a clock
        # reading rather than a length of time ("Time stamp(IST)")
        self.clock_columns: dict[str, set] = {}
        # person.key -> the column chosen for hours by reading its VALUES
        # rather than its heading, and what it displaced if anything
        self.hours_by_content: dict[str, str] = {}
        # people whose hours column carries no heading at all
        self.unnamed_hours: set = set()
        # person.key -> the column taken as the date because its
        # CONTENT is dates, its heading having said nothing useful.
        self.date_by_content: dict[str, str] = {}
        # person.key -> rows given the date typed BELOW them, inside
        # the same run of rows. See _carry_date_up.
        self.carried_up: dict[str, int] = {}
        # person.key -> {field: heading} taken from the Registry's
        # Columns cell rather than worked out. Reported, because a
        # mapping somebody stated by hand should be visible.
        self.overridden: dict[str, dict] = {}
        # person.key -> how many rows had their year corrected.
        self.years_fixed: dict[str, int] = {}
        # person.key -> (tasks added up, the total they wrote)
        # when those two disagree by more than a rounding error.
        self.total_differs: dict[str, tuple] = {}
        # person.key -> report-date totals from a roster-selected layout.
        self.layout_totals: dict[str, dict[date, float]] = {}
        # person.key -> {header row of each block whose hours column is in
        # MINUTES rather than hours. A bare "40" there is 40 min, not 40 hrs.}
        self.minutes_blocks: dict[str, set] = {}
        # person.key -> [(sheet row number, mapping)] when a doc's header
        # changes partway down, which means its columns moved
        self.header_changes: dict[str, list] = {}
        # Accept either the old single `tab_name` or the newer `tab_names` list.
        names = cfg["doc"].get("tab_names") or [cfg["doc"].get("tab_name", "Worklog")]
        self.tab_names = [str(n) for n in names]

    def rows_for(self, person) -> list[dict]:
        raise NotImplementedError

    def doc_has_pictures(self, person) -> bool:
        """Has this person pasted an image into their workbook?

        False here, and answered properly by the reader that has the file
        in its hands. A reader that cannot tell must say no: claiming
        somebody pasted a screenshot when they did not is worse than
        missing one who did.
        """
        return False

    def unused_tabs(self, person) -> list[tuple]:
        """[(tab name, its grid of cells)] for tabs NOT read as the worklog.

        Only asked for when somebody's worklog tab has nothing for today, so
        the cost is paid by the few people who look like defaulters rather
        than by all sixty-five. A reader that cannot cheaply answer says so
        by returning nothing, and the check simply does not run.
        """
        return []

    def _reports_for(self, key) -> tuple:
        """Everything this reader has recorded under one person's key.

        Deliberately found by walking the reader's own attributes rather than
        by listing the dozen report dictionaries here: that list grows, and a
        snapshot that quietly stops covering a new one is worse than none.
        Containers that are not keyed by a person are simply never hit.
        """
        holders = list(vars(self).values())
        return ([(d, key in d, d.get(key)) for d in holders
                 if isinstance(d, dict)],
                [(s, key in s) for s in holders if isinstance(s, set)])

    def _restore_reports(self, key, snapshot) -> None:
        dicts, sets = snapshot
        for holder, had, was in dicts:
            if had:
                holder[key] = was
            else:
                holder.pop(key, None)
        for holder, had in sets:
            (holder.add if had else holder.discard)(key)

    def day_in_another_tab(self, person, day: date) -> str:
        """"…but the 'POA' tab has 5 rows dated today", or "".

        One person's day stopped appearing because they had quietly moved
        from their Worklog tab to a tab called POA. The doc opened, the tab
        matched, the columns matched, and the answer — nothing logged, now
        for the fourteenth day — was both perfectly correct and completely
        useless: their work was two tabs away the whole time.

        This does NOT change the verdict. The worklog tab really is empty,
        and whether a POA counts as a worklog is a decision for whoever runs
        this, not for a parser. It just stops the board saying "nothing
        logged" while withholding the one fact that explains it.
        """
        try:
            others = self.unused_tabs(person)
        except Exception:                                 # noqa: BLE001
            return ""
        found = []
        # parse_sheet records what it decided under this person's key — which
        # columns it matched, which way round their dates read, which layout.
        # Those belong to their WORKLOG tab. Reading four more tabs here would
        # overwrite all of it with whatever the last one looked like, and the
        # run report would then describe a tab nobody read. Put back exactly
        # what was there, whatever happens in between.
        keep = self._reports_for(person.key)
        try:
            for title, values in others:
                if not values:
                    continue
                try:
                    rows = self.parse_sheet(values, person,
                                            where=f"the '{title}' tab")
                except Exception:                         # noqa: BLE001
                    continue      # not a worklog — which is the usual answer
                count = sum(1 for r in rows if r.get("date") == day)
                if count:
                    found.append((title, count))
        finally:
            self._restore_reports(person.key, keep)
        if not found:
            return ""
        return "; ".join(
            f"nothing in the worklog tab for today, but the {title!r} tab "
            f"has {count} row{'' if count == 1 else 's'} dated today"
            for title, count in found)

    # -- turning a raw grid of cells into canonical rows --------------------

    def _index_map(self, header_cells, mapping) -> dict:
        """field -> column number, so data rows can be read positionally."""
        indexes = {}
        for field, header in mapping.items():
            for i, cell in enumerate(header_cells):
                if str(cell) == header:
                    indexes[field] = i
                    break
        return indexes

    def _looks_like_headers(self, cells, person=None) -> dict:
        """A header row is one that resolves to several of our fields AND
        names the work column. Data rows contain freeform text and score ~0.

        `person` brings their Registry column mapping into the test, which
        matters before it matters anywhere else: Abhay's heading row names
        no work column that any alias recognises, so without his override
        applied HERE the row is not taken for a header at all, the tab is
        refused, and the override he was given never gets to be used.
        """
        mapping = resolve_columns([str(c) for c in cells], self.aliases)
        if person is not None:
            self._apply_overrides(cells, mapping, person)
        if "work" in mapping and len(mapping) >= 2:
            return mapping
        return {}

    def _is_header_row(self, cells, person=None) -> dict:
        """Strict test, for spotting a header ROW partway down a sheet.

        The loose test is right at the top of a tab, where the best-scoring
        row wins and there is nothing else it could be. Applied to every row
        of a 200-row sheet it is far too generous: one task worded "calls
        regarding tasks" resolves to the work column and, with any cell that
        looks like a duration beside it, passes for a header. Everything after
        that phantom header is then read with the wrong columns.

        So a mid-sheet header has to look like a header: several short cells,
        no dates, and MOST of its cells recognisable as column names. A data
        row has one long free-text cell and little else that matches.
        """
        filled = [str(c).strip() for c in cells if str(c).strip()]
        if len(filled) < 3:
            return {}
        if any(len(c) > 40 for c in filled):
            return {}                     # free text, not a column name
        if any(parse_date(c) for c in filled):
            return {}                     # headers are not dates

        mapping = self._looks_like_headers(cells, person)
        if len(mapping) < 3:
            return {}
        if len(mapping) / len(filled) < 0.5:
            return {}                     # mostly unrecognisable — a data row
        return mapping

    @staticmethod
    def _signature(cells) -> tuple:
        """What a row says, ignoring spacing and capitals.

        Used to recognise a header row by the fact that it is the SAME row
        as one already accepted as a header. Rakesh's doc repeats
        "SL no | Activity | Duration | Total Hours" above every single day.
        The strict test rejects it — only two of its four cells resolve to a
        field — so from the second day on it was read as a task called
        "Activity" that took "Duration" hours. Seven entries for a six-task
        day, and the manager's one-liner read "Activity (+6 more)".

        A row identical to a known header is a header. There is no reading
        of a worklog where that is not true.
        """
        return tuple(norm(c) for c in cells if str(c).strip())

    def _banner_date(self, cells, day_first):
        """A lone date sitting above a table — the 'Work Log / 01-15-2026
        Thursday' pattern. Only a sparse row counts, so a full data row that
        happens to mention a date is never mistaken for one."""
        filled = [str(c).strip() for c in cells if str(c).strip()]
        if not filled or len(filled) > 3:
            return None
        for cell in filled:
            found = whole_cell_date(cell, day_first)
            if found:
                return found
        return None

    # How much shape a headerless tab has to show before it is believed to be
    # a worklog. Deliberately more than a couple of rows: with no headings to
    # check against, the arrangement of the cells is the only evidence there
    # is, and one lucky-looking pair would otherwise invent a worklog out of
    # somebody's notes.
    MIN_HEADERLESS_BANNERS = 3
    MIN_HEADERLESS_ROWS = 6

    def _is_headed_tab(self, values, day_first) -> bool:
        """Does this tab have a heading row, even one we cannot read?

        Abhay's table is headed "Date | Tickets | calls | inbound |
        outbound/missed | total talktime | IB TT | OB TT | AHT". None of that
        names a work column, so the alias matching finds nothing and the tab
        looks headerless — but it plainly is not, and guessing its columns
        from their shape picked the Tickets column as the work and the CALLS
        column as the hours. Every phone number in it became one hour, and
        his day was reported as nine hours of work he had not done.

        A tab that labels its columns at all is a tab to refuse honestly.
        Only a tab with no headings anywhere is a candidate for having them
        inferred.

        Date BANNERS do not count as headings. Arya writes "Date:09-18-2026
        Friday" above each day, which resolves to the date field and would
        otherwise disqualify the one doc this was written for.
        """
        for raw in values[:self.cfg["doc"].get("max_header_scan_rows", 40)]:
            cells = [str(c if c is not None else "").strip() for c in raw]
            if not any(cells):
                continue
            if self._banner_date(cells, day_first):
                continue
            filled = [c for c in cells if c]
            # A heading row looks like headings: several of them, all short,
            # and at least one recognisable. Abhay's passes on nine short
            # cells of which "Date" resolves. Karthika's two-column sheet
            # cannot: her widest row is a label beside a sentence, and one of
            # her labels is "Work log Report (10th Sept)", which contains the
            # word Work and on a looser test made her whole tab look headed —
            # so the tab was refused and she read as a sixty-one day
            # defaulter while writing up every day.
            if len(filled) < 3 or any(len(c) > MAX_HEADING_LENGTH
                                      for c in filled):
                continue
            # Judge only the cells that could BE headings. A data row whose
            # duration cell says "hrs" otherwise resolves to the hours field
            # and passes for a header row.
            #
            # A long task sentence is a value too, for the same reason. Rakesh
            # wrote "New changes for Matarck ProRepo from cam" in his October
            # tab, and "from" matched the start-time column — so a header-less
            # month looked headed, the section reader was skipped, and every
            # October day read as not-logged while his headed months read
            # fine. A heading is a short label, never a sentence, so a cell of
            # too many words is blanked before the match like a date would be.
            labels = ["" if looks_like_a_value(c, day_first)
                      or len(c.split()) > MAX_HEADING_WORDS else c
                      for c in cells]
            if resolve_columns(labels, self.aliases):
                return True
        return False

    def headerless_columns(self, values, day_first) -> dict:
        """field -> column, for a section log that never had a header row.

        Arya's worklog is a date banner and then task | duration, all the way
        down, with no headings anywhere. There is nothing for the alias
        matching to bite on, so the tab was refused outright — and because
        the refusal named the tab rather than the whole doc, she was reported
        as not having logged for sixty-one working days while three years of
        work sat in the file.

        Only the SHAPE can say what the columns are here, so the shape has to
        be unmistakable: several date banners, several rows beneath them, and
        the same two columns doing the same two jobs each time — one holding
        text that is neither a date nor a duration, the other holding a
        duration. Anything less definite returns nothing, and the tab is
        refused exactly as it was before.
        """
        if self._is_headed_tab(values, day_first):
            return {}
        banners, rows_seen = 0, 0
        text_at, hours_at = {}, {}
        started = False
        for raw in values:
            cells = [str(c if c is not None else "").strip() for c in raw]
            if not any(cells):
                continue
            if self._banner_date(cells, day_first):
                banners += 1
                started = True
                continue
            if not started:
                continue            # a title or a link above the first day
            timed = [i for i, c in enumerate(cells)
                     if c and says_duration(c) and parse_hours(c) is not None]
            worded = [i for i, c in enumerate(cells)
                      if c and not looks_like_a_value(c, day_first)]
            if not worded:
                continue
            rows_seen += 1
            text_at[worded[0]] = text_at.get(worded[0], 0) + 1
            if timed:
                hours_at[timed[0]] = hours_at.get(timed[0], 0) + 1

        if (banners < self.MIN_HEADERLESS_BANNERS
                or rows_seen < self.MIN_HEADERLESS_ROWS
                or not text_at):
            return {}
        work = max(text_at, key=text_at.get)
        # The work column has to be the same one nearly every time. A tab
        # where the text wanders between columns is not this shape.
        if text_at[work] < rows_seen * 0.7:
            return {}
        found = {"work": work}

        # Hours are OPTIONAL. Karthika keeps a perfectly good daily record
        # with no durations in it at all — a date, then what she did — and
        # insisting on a duration column refused the tab outright, which
        # reported her as never having logged rather than as having logged
        # without hours. Those are different facts and only one is true.
        if hours_at:
            hours = max(hours_at, key=hours_at.get)
            if hours != work and hours_at[hours] >= rows_seen * 0.7:
                found["hours"] = hours
        return found

    MIN_HEADERLESS_DATED_ROWS = 4

    def headerless_rows(self, values, day_first) -> dict:
        """field -> column, for a ROWS log that never had a header row.

        The sibling of headerless_columns, for the other layout. That one
        wants a date BANNER above a table; this one wants the date on every
        row, which is what Sandeep's September tab is:

            02/09/2026 | checking recent discussion | checking recent discussion
            03/09/2026 | checking cx issue          | checking cx issue

        He heads his August and July tabs DATE | POA | UPDATE and simply did
        not bother on the new month. Without this the tab matched no columns,
        scored nothing, and was dropped — so every September day he had
        written was invisible while the older months read perfectly.

        The shape has to be unmistakable, same as the sections case: several
        rows, a real date in the SAME column each time, and a text column
        that is neither a date nor a duration holding something on nearly
        every one of them.
        """
        if self._is_headed_tab(values, day_first):
            return {}
        date_at: dict = {}
        text_at: dict = {}
        hours_at: dict = {}
        dated = 0
        for raw in values:
            cells = [str(c if c is not None else "").strip() for c in raw]
            if not any(cells):
                continue
            found = [i for i, c in enumerate(cells)
                     if c and whole_cell_date(c, day_first)]
            if not found:
                continue
            at = found[0]
            dated += 1
            date_at[at] = date_at.get(at, 0) + 1
            worded = [i for i, c in enumerate(cells)
                      if i != at and c and not looks_like_a_value(c, day_first)]
            if worded:
                text_at[worded[0]] = text_at.get(worded[0], 0) + 1
            timed = [i for i, c in enumerate(cells)
                     if i != at and c and says_duration(c)
                     and parse_hours(c) is not None]
            if timed:
                hours_at[timed[0]] = hours_at.get(timed[0], 0) + 1

        if dated < self.MIN_HEADERLESS_DATED_ROWS or not text_at:
            return {}
        date_col = max(date_at, key=date_at.get)
        work = max(text_at, key=text_at.get)
        # Both columns have to hold still. A grid where the date or the text
        # wanders from row to row is some other kind of table.
        if date_at[date_col] < dated * 0.7 or text_at[work] < dated * 0.7:
            return {}
        found = {"date": date_col, "work": work}
        if hours_at:
            best = max(hours_at, key=hours_at.get)
            if hours_at[best] >= dated * 0.5 and best != work:
                found["hours"] = best
        return found

    def doc_date_order(self, person) -> str:
        """The date order inferred from the person's WHOLE doc, or ''.

        A tab consults this only when its own dates are too few or too even to
        tell month-first from day-first. The base reader has one tab in hand
        at a time and so cannot answer; a reader that holds the whole workbook
        overrides this to read the order off every tab at once.
        """
        return ""

    def parse_sheet(self, values, person, where="") -> list[dict]:
        """Read a whole tab, whichever of the two layouts it uses.

            rows      Date | Task | Hours     — every row carries its date
            sections  a date banner above the table, rows below belong to it

        Both end up as the same canonical rows, so nothing downstream cares.
        """
        doc_cfg = self.cfg["doc"]
        # The Registry's "Date order" column, if that person filled it in,
        # otherwise the company default. 08/03/2026 means different months to
        # different colleagues and no global setting can be right for both.
        order = (getattr(person, "date_order", "") or "").strip().upper()
        if order in ("DMY", "MDY"):
            self.date_order_report[person.key] = f"{order} (set in the registry)"
        else:
            # Nothing set for this person, so ask the doc rather than the
            # config. Reading a month-first doc day-first does not fail — it
            # silently files the 9th of April as the 4th of September.
            guessed = infer_date_order(
                str(cell) for row in values for cell in row)
            if guessed:
                order = guessed
                self.date_order_report[person.key] = (
                    f"{order} (worked out from the doc's own dates)")
            elif self.doc_date_order(person):
                # This tab has too few dates of its own to tell — a fresh
                # month with only 10/01..10/06 in it, every one ambiguous —
                # but a person writes dates one way throughout their doc, and
                # another tab may run past the 12th and settle it. Sourabh's
                # September makes him month-first; his October inherits that
                # rather than defaulting to day-first and reading his 1st of
                # October as the 10th of January.
                order = self.doc_date_order(person)
                self.date_order_report[person.key] = (
                    f"{order} (worked out from the doc's other tabs)")
            else:
                order = str(doc_cfg.get("date_order", "DMY")).upper()
                self.date_order_report[person.key] = f"{order} (company default)"
        day_first = order != "MDY"
        max_scan = doc_cfg.get("max_header_scan_rows", 40)

        # find the best header row anywhere near the top — not just row 1
        best_at, best_map, best_score = None, {}, 0
        for i, row in enumerate(values[:max_scan]):
            # A row carrying an actual DATE is data, never headings. Sandeep
            # writes the same sentence into both his POA and UPDATE columns,
            # and a row of two long identical sentences matches two aliases
            # by content — enough to be taken for the header row of a tab
            # that has none. The whole September tab then read as a section
            # layout with no dates in it and yielded nothing, while the
            # months he HAD headed read perfectly.
            mapping = self._looks_like_headers(row, person)
            # Some section-style worklogs put the date banner and the table
            # headings on the same row, e.g. "#11/05/2026 | Task | ... |
            # Time". It is still a header when several cells clearly map to
            # fields; only reject date-bearing rows that do not look like
            # headings at all.
            if (any(whole_cell_date(str(c), day_first) for c in row if c)
                    and len(mapping) < 2):
                continue
            if len(mapping) > best_score:
                best_at, best_map, best_score = i, mapping, len(mapping)

        if best_at is None:
            # No headings anywhere — but a tab can still be plainly a worklog
            # from its shape alone. If it is, the columns it never labelled
            # are written out here as the header row it never had, and the
            # section reader below carries on as though it had been there.
            found = self.headerless_columns(values, day_first)
            # The sections shape is tried first because it is the stricter
            # of the two — it insists on date banners, which a rows grid
            # does not have, so it cannot claim one by mistake.
            shape = "sections"
            if not found:
                found = self.headerless_rows(values, day_first)
                if found:
                    shape = "rows"
            if found:
                width = max(found.values()) + 1
                header = [""] * width
                for field, at in found.items():
                    header[at] = self.labels[field]
                mapping = self._looks_like_headers(header) or {
                    field: self.labels[field] for field in found}
                self.column_report[person.key] = dict(mapping)
                self.layout_report[person.key] = shape
                self.headerless.add(person.key)
                absent = [self.labels[f] for f in doc_cfg["required"]
                          if f != "date" and f not in mapping]
                if absent:
                    self.missing_columns[person.key] = absent
                if shape == "rows":
                    # The rows parser reads its column positions off a header
                    # row in the grid, so the one worked out above is put
                    # where it would have been. Everything downstream then
                    # behaves as though the person had typed it themselves.
                    rows = self._parse_rows([header] + list(values),
                                            [(0, mapping)], day_first, person)
                else:
                    rows = self._parse_sections(values, 0, mapping, day_first,
                                                person, header_row=header)
                if any(r.pop("_ambiguous", False) for r in rows):
                    self.ambiguous_dates.add(person.key)
                # The tab has no hours COLUMN, but if the times were written
                # into the work itself they are not missing, and telling the
                # person to add a column they do not need is noise.
                if any(str(r.get("hours", "")).strip() for r in rows):
                    left = [c for c in self.missing_columns.get(person.key, [])
                            if c != self.labels["hours"]]
                    if left:
                        self.missing_columns[person.key] = left
                    else:
                        self.missing_columns.pop(person.key, None)
                self._capture_layout_totals(values, person, day_first)
                return self._fix_years(rows, person)

            # A tab is only recognised as a worklog by having a column that
            # describes the work. Saying "no header row" leaves you hunting;
            # saying which column is missing is the actual fix.
            preview = ", ".join(str(c) for c in (values[0] if values else []))[:120]
            wanted = ", ".join(self.aliases["work"][:4])
            raise DocError(
                f"no worklog header row in {where or 'the tab'} — nothing looks "
                f"like a '{self.labels['work']}' column, and without one there "
                f"is nothing to read. Expected something like: {wanted}. "
                f"First row reads: {preview or 'empty'}")

        forced = (getattr(person, "layout", "") or doc_cfg.get("layout", "auto")).lower()

        # A worklog kept for months is not one table — it is several. People
        # add a column, drop one, and paste a fresh header row where the
        # change starts. Reading only the first header row then applies the
        # OLD column positions to the NEW rows, so every field silently shifts
        # by one: the Status column gets read as hours, the Productivity
        # column as roadblocks. Nothing errors; the numbers are just wrong.
        # So the sheet is split at every header row and each block is mapped
        # on its own.
        blocks = self._column_blocks(values, best_at, person, doc_cfg)
        best_map = blocks[-1][1]          # the mapping in force for recent rows

        # Decided AFTER the blocks, not before: _column_blocks is where a date
        # column gets found by its content when its heading did not say. Asked
        # a moment earlier, Nivas's doc looked like it had no date column, was
        # read as a section layout, and none of the dates his rows carry were
        # ever looked at.
        # A workbook may change layout over time. Prefer the earliest block
        # with an explicit date column, because that is normally the current
        # template at the top of the sheet; falling back to the last block
        # would let an old banner-style section hide newer dated rows.
        if "date" not in best_map:
            dated = next((m for _, m in blocks if "date" in m), None)
            if dated is not None:
                best_map = dated

        if forced in ("rows", "sections"):
            layout = forced
        else:
            layout = "rows" if "date" in best_map else "sections"

        # a section layout has no date column, so it cannot be required there
        required = [f for f in doc_cfg["required"]
                    if not (f == "date" and layout == "sections")]
        optional = set(doc_cfg.get("optional_fields", []))

        # Structure vs content. A doc with no `work` column is not a worklog
        # and there is nothing to read. A doc with no HOURS column is still a
        # perfectly good record of what someone did — refusing the whole thing
        # throws away every task they wrote to punish a column they never had.
        # So only must_have failures are fatal; the rest become a note.
        must_have = doc_cfg.get("must_have_columns", ["work"])
        fatal = [self.labels[f] for f in required
                 if f in must_have and f not in best_map]
        if fatal:
            found = ", ".join(str(c) for c in values[best_at] if str(c).strip())
            raise DocError(f"couldn't find {', '.join(fatal)} in {where or 'the tab'} — "
                           f"headers are: {found or 'none'}")

        absent = [self.labels[f] for f in required if f not in best_map]
        if absent:
            self.missing_columns[person.key] = absent

        self.column_report[person.key] = dict(best_map)
        self.layout_report[person.key] = layout

        if len(blocks) > 1:
            self.header_changes[person.key] = [
                (row + 1, dict(m)) for row, m in blocks]

        if layout == "rows" and "date" in best_map:
            self._carry_date_up(values, blocks, day_first, person, doc_cfg)

        rows = (self._parse_rows(values, blocks, day_first, person)
                if layout == "rows"
                else self._parse_sections(values, best_at, best_map,
                                          day_first, person))

        if any(r.pop("_ambiguous", False) for r in rows):
            self.ambiguous_dates.add(person.key)
        self._capture_layout_totals(values, person, day_first)
        return self._fix_years(rows, person)

    def _capture_layout_totals(self, values, person, day_first) -> None:
        """Read explicit totals from a roster-selected productivity layout."""
        if getattr(person, "layout", "") != "productivity-summary":
            return

        totals = {}
        current_date = None
        for raw in values:
            cells = [str(cell or "").strip() for cell in raw]
            for cell in cells:
                parsed = parse_date(cell, day_first)
                if parsed is not None:
                    current_date = parsed
                    break
            if current_date is None:
                continue
            labels = [cell.lower() for cell in cells]
            if not any("total time tracked" in label for label in labels):
                continue
            values_after_label = cells[
                next(i for i, label in enumerate(labels)
                     if "total time tracked" in label) + 1:]
            candidates = [
                parse_hours(cell, precision=6)
                for cell in values_after_label
            ]
            candidates = [value for value in candidates if value is not None]
            if candidates:
                # A zero summary is a placeholder in this layout; retain a
                # real non-zero total when the activity summary provides one.
                value = max(candidates)
                if value > 0 or current_date not in totals:
                    totals[current_date] = value
        if totals:
            self.layout_totals[person.key] = totals

    def _fix_years(self, rows, person):
        """Move a person's dates out of a year they did not mean.

        The last thing done to a row, and only ever for somebody the Registry
        names. Zuby joined in 2026 and wrote his worklog straight through from
        17 August to 21 September — but typed 2025 on all but five of those
        days, so a month of his work was filed a year in the past while he was
        chased for days sitting in the sheet.

        Nothing here is inferred. The unbroken run of day-and-month across a
        year boundary is what gives the mistake away to a person reading it,
        and a rule built on that would eventually move somebody's real
        history. So the correction is stated against his name, applied to his
        doc alone, and counted, so the run can say how many rows it touched.
        """
        wanted = getattr(person, "year_fix", None)
        if not wanted:
            return rows
        moved = 0
        for row in rows:
            when = row.get("date")
            if when is None or when.year not in wanted:
                continue
            try:
                row["date"] = when.replace(year=wanted[when.year])
                moved += 1
            except ValueError:
                continue          # 29 February, into a year without one
        if moved:
            self.years_fixed[person.key] = moved
        return rows

    def _apply_overrides(self, header_row, mapping, person) -> None:
        """Honour the Registry's per-person column mapping for this block.

        For the docs nothing can be inferred from, because their headings
        are not wrong so much as reused. Abhay is in sales: his tab records
        each task's length under "total talktime", beside a column of call
        durations that means the same words literally. No rule can tell
        those apart, and teaching the matcher that "total talktime" means
        hours would hand it the hours column in every other sales doc too.

        Matched the same tolerant way as everything else — case, spacing and
        punctuation are ignored — so the Registry cell does not have to
        reproduce a heading's exact spelling, including its typos.
        """
        wanted = getattr(person, "column_map", None)
        if not wanted:
            return
        headings = {norm(str(c)): str(c) for c in header_row if str(c).strip()}
        for field, asked in wanted.items():
            actual = headings.get(norm(asked))
            if actual is None:
                continue
            # Whatever else claimed this heading loses it: two fields reading
            # one column is how a doc ends up with its notes as its hours.
            for other, header in list(mapping.items()):
                if header == actual and other != field:
                    del mapping[other]
            mapping[field] = actual
            self.overridden.setdefault(person.key, {})[field] = actual

    def _column_blocks(self, values, first_header, person, doc_cfg):
        """Split the sheet at every header row. [(row index, mapping), ...]

        A header repeated halfway down almost always means the columns
        changed there — someone added a Productivity column, or dropped
        Subtask. Each block therefore gets its own mapping, worked out from
        its own header and its own rows.
        """
        # Every row that says the same thing as a header already accepted is
        # a header too, however few of its cells happen to resolve to fields.
        known = {self._signature(values[first_header])}
        known.discard(())

        starts, repeats = [first_header], set()
        for i in range(first_header + 1, len(values)):
            if self._signature(values[i]) in known:
                starts.append(i)
                repeats.add(i)
            elif self._is_header_row(values[i]):
                starts.append(i)
                known.add(self._signature(values[i]))

        blocks = []
        for n, start in enumerate(starts):
            end = starts[n + 1] if n + 1 < len(starts) else len(values)
            mapping = (self._looks_like_headers(values[start], person)
                       if n == 0 or start in repeats
                       else self._is_header_row(values[start]))
            if not mapping:
                continue
            # The Registry's own answer, applied before anything is worked
            # out, so that neither the alias matching nor the content
            # matching can talk it out of a mapping somebody stated on
            # purpose. Only headings this block actually has are taken:
            # a doc that changes shape partway down keeps the override
            # wherever it still fits and behaves normally where it does not.
            self._apply_overrides(values[start], mapping, person)
            self._resolve_hours(values, start, end, mapping, person, doc_cfg)
            blocks.append((start, mapping))
        return blocks or [(first_header,
                           self._looks_like_headers(values[first_header],
                                                    person))]

    def _resolve_hours(self, values, start, end, mapping, person, doc_cfg):
        """Settle which column holds the hours, for one block of the sheet.

        Run per block rather than once for the whole tab, because the answer
        genuinely differs between blocks — and because scoring a column over
        the whole sheet averages the old layout together with the new one,
        which is how a column that has been wrong since May goes on looking
        fine.
        """
        # A heading that names a MOMENT in the day is never the hours, no
        # matter how well it matched. `looks_like_time_of_day` already kept
        # such a column from being adopted by its CONTENT, but nothing
        # stopped it being chosen by its NAME — and "Time stamp(IST)" scores
        # 0.90 against the plain alias "Time", because every word of the
        # alias is in the heading.
        #
        # Found in a real doc: Prabhas's blocks were reading his 20:10,
        # 21:00 and 23:15 shift-start times as durations, so rows of his
        # history came to twenty and twenty-three HOURS apiece. A clock
        # reading is not a length of time, and the fallback and content
        # matching below can find the column that is.
        chosen = mapping.get("hours")
        if chosen and looks_like_time_of_day(chosen):
            del mapping["hours"]
            self.clock_columns.setdefault(person.key, set()).add(str(chosen))
        
                # A column the person filled in BEFORE doing the work is a last
        # resort, whether it was matched by an alias or by the fallback
        # list. Either way it stops competing the moment anything else in
        # the table looks like time.
        estimate = ""
        matched = mapping.get("hours")
        if matched and looks_like_estimate(matched):
            estimate = matched
            self.estimated_hours.add(person.key)
            self.estimated_blocks.setdefault(person.key, set()).add(start)
        
        if "hours" not in mapping:
            spare = [str(c) for c in values[start]
                     if str(c).strip() and str(c) not in mapping.values()]
            for candidate in (doc_cfg.get("hours_fallback_columns")
                              or DEFAULT_HOURS_FALLBACKS):
                hit = next((h for h in spare if _match_score(h, candidate) >= 0.85),
                           None)
                if hit:
                    mapping["hours"] = hit
                    estimate = hit
                    self.estimated_hours.add(person.key)
                    # Which BLOCK this happened in, not just which person.
                    # Rakesh's doc is four monthly tabs stapled together and
                    # only one of them lacks a Duration column; flagging the
                    # whole person put "est. hours" on days he had measured
                    # to the half hour.
                    self.estimated_blocks.setdefault(person.key, set()).add(start)
                    break

        # If the chosen hours column header explicitly says "minutes" (e.g.
        # "ETA (min)", "Duration (mins)"), bare numbers in it are minutes, not
        # hours. Track which blocks this applies to so _parse_rows and
        # _parse_sections can convert at read time.
        final_hours_col = mapping.get("hours")
        if final_hours_col and looks_like_minutes_column(final_hours_col):
            self.minutes_blocks.setdefault(person.key, set()).add(start)

        # Deliberately NOT stopped at the block. Which column holds the dates
        # is a property of the sheet, not of one table in it — and a doc that
        # repeats its header above every day gives each block exactly ONE
        # date, which is below any sane threshold for "this column is full of
        # dates". Kalyani's does precisely that: her 25 September sits in an
        # unheaded first column, alone in its block, and she read as missing
        # for twenty-one days with a full sheet.
        self._match_date_by_content(values, start, mapping, person, doc_cfg)
        self._match_hours_by_content(values, start, mapping, person, doc_cfg,
                                     stop=end, estimate=estimate)

    def _carry_date_up(self, values, blocks, day_first, person, doc_cfg):
        """Give the rows ABOVE a day's date cell that day's date.

        Filling a merged date downwards is the common case and has been
        handled for a long time. Nivas's doc is the same idea written the
        other way up: his days are separated by blank rows, and inside a day
        the date is typed into whichever row he happened to be on — the
        third one, often, because he adds the first couple of lines before
        he fills the date in. Nothing is merged; the cells above are simply
        empty.

        Carrying downwards alone, those rows have no date above them to
        inherit — the blank rows that ended the previous day cleared it — so
        they were dropped in silence. 122 of his task rows, two of them on
        the day he is looking at while being told he logged nothing.

        Only a run of rows that holds exactly ONE date is treated this way.
        A run with several dates in it is an ordinary table where every row
        carries its own, and inventing a date for a row in the middle of one
        would be guessing. A run with none is left alone as before.
        """
        if not doc_cfg.get("carry_date_up", True):
            return
        gap = doc_cfg.get("blank_rows_end_day", 3)
        bounds = [start for start, _ in blocks] + [len(values)]

        filled = 0
        for (start, mapping), end in zip(blocks, bounds[1:]):
            if "date" not in mapping:
                continue
            header = values[start]
            at = next((i for i, c in enumerate(header)
                       if str(c) == mapping["date"]), None)
            work_at = next((i for i, c in enumerate(header)
                            if str(c) == mapping.get("work")), None)
            if at is None:
                continue

            run, blanks = [], 0
            for position in range(start + 1, end):
                raw = values[position]
                if not any(str(c).strip() for c in raw):
                    blanks += 1
                    if blanks >= gap:
                        filled += self._fill_run(values, run, at,
                                                 work_at, day_first)
                        run = []
                    continue
                blanks = 0
                run.append(position)
            filled += self._fill_run(values, run, at, work_at, day_first)

        if filled:
            self.carried_up[person.key] = filled

    def _fill_run(self, values, run, at, work_at, day_first) -> int:
        """One run of rows between blank gaps. Returns how many were filled."""
        if len(run) < 2:
            return 0
        seen = []
        for position in run:
            row = values[position]
            cell = row[at] if at < len(row) else ""
            if not str(cell).strip():
                continue
            found = parse_date(cell, day_first)
            if found:
                seen.append((position, found, cell))
        if len(seen) != 1 or len({d for _, d, _ in seen}) != 1:
            return 0
        where, _, cell = seen[0]

        filled = 0
        for position in run:
            if position >= where:
                break                      # below it; carrying down covers those
            row = values[position]
            if at < len(row) and str(row[at]).strip():
                continue
            if work_at is not None and not (
                    work_at < len(row) and str(row[work_at]).strip()):
                continue                   # nothing on the row worth dating
            if self._is_header_row(row):
                continue
            while len(row) <= at:
                row.append("")
            row[at] = cell
            filled += 1
        return filled

    def _match_date_by_content(self, values, header_at, mapping, person,
                               doc_cfg, stop=None):
        """Find the date column by reading it, when its heading does not say.

        Nivas's table is headed "2 | Task | Assigned By | ETA (hrs) | Actual
        time taken (hrs) | Comments". The first column holds his dates and is
        headed "2" — a leftover from a numbered column, or a cell somebody
        typed over. Nothing there matches a date alias, so the doc came out
        with no date column at all; with no date column the reader treats the
        tab as a section layout and looks for date BANNERS, and his dates are
        not banners — they sit in the first cell of an ordinary data row. So
        1,549 rows collapsed onto 3 dates and he was reported as not having
        logged for sixty-one working days.

        The same reasoning as _match_hours_by_content, and deliberately just
        as reluctant: this only ever fills a gap. A date column matched by
        its heading is never second-guessed, because a heading that says Date
        is better evidence than a column that happens to hold some.
        """
        if "date" in mapping:
            return
        headers = [str(c) for c in values[header_at]]
        limit = min(stop if stop is not None else len(values),
                    header_at + 1 + CONTENT_SAMPLE_ROWS)
        sample = values[header_at + 1:limit]
        if not sample:
            return
        floor = doc_cfg.get("date_content_min_rows", 3)
        adopt_at = doc_cfg.get("date_content_adopt_ratio", 0.8)

        min_share = doc_cfg.get("date_content_min_rows_share", 0.05)
        live = sum(1 for row in sample if any(str(c).strip() for c in row))

        taken = {h for h in mapping.values()}
        best, best_score = None, 0.0
        for index, header in enumerate(headers):
            if header in taken:
                continue
            cells = [row[index] if index < len(row) else "" for row in sample]
            filled = [c for c in cells if str(c).strip()]
            if len(filled) < floor:
                continue
            found = [parse_date(c) for c in filled]
            dates = [d for d in found if d is not None]
            share = len(dates) / len(filled)
            # Most of what is IN it has to be a date. A Comments column with
            # three dates mentioned in it is not the date column, and taking
            # it would scatter the whole doc across the calendar.
            if share < adopt_at:
                continue
            # ...and it has to say something about the sheet as a WHOLE.
            # Sreelakshmi's POA is a calendar: a column of month markers —
            # 2026-09-01, 2026-08-01 — beside a grid of days. Every cell in
            # it is a date, so it passed the test above with full marks, and
            # adopting it dated six hundred rows to the first of the month.
            #
            # Two things give it away, and both are checked because either
            # alone is thin. Nineteen dates against six hundred rows is not a
            # date column; and dates that ALL land on the same day of the
            # month are labelling months, not recording days worked.
            if live and len(dates) / live < min_share:
                continue
            if len(dates) >= 3 and len({d.day for d in dates}) == 1:
                continue
            if share > best_score:
                best, best_score = header, share

        if best is None:
            return
        # A column with no heading at all is still the date column; it just
        # cannot be named in a mapping keyed by heading. Give it the label
        # the doc should have used, and put that in the header row so the
        # positional lookup downstream finds it where it actually is.
        if not str(best).strip():
            best = self.labels["date"]
            values[header_at][headers.index("")] = best
        mapping["date"] = best
        self.date_by_content[person.key] = best

    def _match_hours_by_content(self, values, header_at, mapping, person, doc_cfg,
                                stop=None, estimate=""):
        """Choose the hours column by reading it, not by reading its heading.

        Two jobs, and the second is the one that matters most in practice:

          * no header matched at all — find the column full of durations
          * a header DID match but holds something else entirely. Bhoomika's
            sheet has a column headed "Time Spent" containing the word
            "Completed", while her real durations sit elsewhere. Trusting the
            heading there produces "hours missing" for a person who recorded
            their hours perfectly well.

        The swap is deliberately hard to trigger: the matched column has to be
        almost entirely non-durations AND another column almost entirely
        durations. Anything looser and a sparse but correct column gets
        replaced by a coincidence.
        """
        headers = [str(c) for c in values[header_at]]
        # A duration column with no heading is still a duration column.
        # Ambili added one and left the header cell empty; unnamed columns
        # were skipped outright, so hers was never a candidate and all eight
        # of her tasks read with no time against them at all.
        #
        # Named here rather than anywhere earlier because a sheet usually
        # has SEVERAL blank columns — hers has the durations and the day's
        # total side by side — and they have to stay apart to be scored
        # against one another.
        # The header row is often SHORTER than the rows under it, which is
        # the same problem again and easy to miss: Ambili's reads "Sl No |
        # Work | Notes" and stops, while her durations sit in the fourth
        # column. There is no blank cell there to notice — the cell does not
        # exist — so the loop below never reached the column at all.
        reach = max([len(headers)]
                    + [len(row) for row in
                       values[header_at + 1:header_at + 1 + CONTENT_SAMPLE_ROWS]]
                    or [len(headers)])
        while len(values[header_at]) < reach:
            values[header_at].append("")
        headers = [str(c) for c in values[header_at]]

        names, unnamed = list(headers), {}
        for at, head in enumerate(names):
            if not head.strip():
                placeholder = f"{UNNAMED_COLUMN}{at}"
                names[at], unnamed[placeholder] = placeholder, at

        def adopt(chosen):
            """Give a chosen but unnamed column the heading it never had."""
            at = unnamed.get(chosen)
            if at is None:
                return chosen
            values[header_at][at] = self.labels["hours"]
            self.unnamed_hours.add(person.key)
            return self.labels["hours"]

        limit = min(stop if stop is not None else len(values),
                    header_at + 1 + CONTENT_SAMPLE_ROWS)
        sample = values[header_at + 1:limit]
        if not sample:
            return
        floor = doc_cfg.get("hours_content_min_rows", 3)
        adopt_at = doc_cfg.get("hours_content_adopt_ratio", 0.5)
        swap_at = doc_cfg.get("hours_content_swap_ratio", 0.7)
        swap_below = doc_cfg.get("hours_content_swap_below", 0.2)

        taken = {h for f, h in mapping.items() if f != "hours"}
        scores, columns = {}, {}
        for index, header in enumerate(names):
            if header in taken:
                continue
            # A clock reading is not a length of time. Left in, the column
            # that records when somebody started work wins on every count.
            if looks_like_time_of_day(header):
                continue
            columns[header] = [row[index] if index < len(row) else ""
                               for row in sample]
            hits, filled = duration_ratio(columns[header])
            if filled >= floor:
                scores[header] = (hits / filled, filled)

        if not scores:
            return
        
        # An ESTIMATE column is a last resort, never a winner. Prabhas's
        # table carries "Planned Hours" and "Actual Hours" side by side;
        # both are full of "20 min", so the estimate — matched first because
        # it is in the fallback list — held the column and his day came out
        # as 2.67 hours of plan instead of 4.97 hours of work. So once a
        # fallback has been used, it stops competing: any other column that
        # looks like time at all takes it.
        if estimate:
            rivals = {h: v for h, v in scores.items() if h != estimate}
            if rivals:
                header, (ratio, _) = max(rivals.items(), key=lambda kv: kv[1][0])
                if ratio >= adopt_at:
                    mapping["hours"] = adopt(header)
                    self.estimated_hours.discard(person.key)
                    self.estimated_blocks.get(person.key, set()).discard(header_at)
                    self.hours_by_content[person.key] = (
                        f"{header} (measured, not the estimate in '{estimate}')")
                    return
            return
        best_header, (best_ratio, _) = max(scores.items(), key=lambda kv: kv[1][0])

        current = mapping.get("hours")
        if current is None:
            if best_ratio >= adopt_at:
                mapping["hours"] = adopt(best_header)
                self.hours_by_content[person.key] = mapping["hours"]
            return

        if current == best_header:
            return
        current_ratio = scores.get(current, (None, 0))[0]
        if current_ratio is None:            # the matched column wasn't scored
            return
        # A matched column full of bare numbers — 0.5, 1, 2.5 — scores zero
        # for durations because a bare number carries no unit, and without
        # this it would be thrown over for any column of clock times. It is
        # a perfectly good hours column; the person simply did not type
        # "hrs" sixty times.
        plain_hits, plain_filled = plain_hours_ratio(
            columns.get(current, [row[headers.index(current)]
                                  if current in headers
                                  and headers.index(current) < len(row) else ""
                                  for row in sample]))
        keeps_its_own = plain_filled >= floor and plain_hits / plain_filled >= swap_at
        if keeps_its_own:
            return

        if current_ratio < swap_below and best_ratio >= swap_at:
            mapping["hours"] = best_header
            self.estimated_hours.discard(person.key)
            self.hours_by_content[person.key] = f"{best_header} (not '{current}')"

    def _parse_rows(self, values, blocks, day_first, person=None):
        """Date-per-row layout, including the very common merged-cell version.

        A person with six tasks on Monday usually writes the date ONCE, in a
        cell merged down the six rows. The Sheets API returns that value only
        in the first row of the merge; the rest arrive blank. Skipping blank
        dates therefore keeps task one and silently discards tasks two to six
        — the day looks real, the hours look plausible, and five-sixths of
        the person's work has vanished. Nothing about the output says so.

        So a blank date inherits the last one seen, provided the row actually
        describes work. How many rows that affected is reported afterwards.
        """
        fill_down = self.cfg["doc"].get("fill_down_dates", True)

        # blocks: [(row index of a header, mapping)], in order. The mapping
        # switches as the walk passes each header, so rows written after
        # somebody added or removed a column are read with THAT column layout
        # rather than the one from the top of the sheet.
        # A single blank row does NOT end a day. People leave a gap under the
        # date before the first task, and between tasks, and treating that as
        # the end of the merge threw away every row beneath it — the day
        # appeared to have one entry, or none. A real break between blocks is
        # several blank rows, and a new date or header ends it properly anyway.
        gap_ends_day = self.cfg["doc"].get("blank_rows_end_day", 3)

        estimated = (self.estimated_blocks.get(person.key, set())
                     if person is not None else set())
        in_minutes = (self.minutes_blocks.get(person.key, set())
                      if person is not None else set())
        upcoming = list(blocks)
        start, mapping = upcoming.pop(0)
        indexes = self._index_map(values[start], mapping)
        out, carried, filled, blanks = [], None, 0, 0

        for position in range(start + 1, len(values)):
            if upcoming and position == upcoming[0][0]:
                start, mapping = upcoming.pop(0)
                indexes = self._index_map(values[start], mapping)
                carried, blanks = None, 0   # a new table starts a new merge
                continue                    # the header row itself is not data

            raw = values[position]
            if not any(str(c).strip() for c in raw):
                blanks += 1
                if blanks >= gap_ends_day:
                    carried = None
                continue
            blanks = 0
            row = {f: clean_cell(raw[i] if i < len(raw) else "")
                   for f, i in indexes.items()}
            # If the hours column explicitly says "(min)", bare numbers are
            # minutes. Convert to hours before the rest of the pipeline sees
            # them, so "40" becomes "0.6667 hrs" rather than 40 hours which
            # would exceed the 24-hour sanity cap and be silently dropped.
            if start in in_minutes and row.get("hours"):
                raw_h = row["hours"]
                val = parse_hours(raw_h, precision=6)
                if val is None:
                    # Try reading as a plain integer/float of minutes.
                    try:
                        mins = float(raw_h)
                        row["hours"] = str(round(mins / 60, 6))
                    except ValueError:
                        pass
                elif not says_duration(raw_h):
                    # Already parsed as hours (had a unit like "2h") — keep as-is.
                    # But a bare number like "40" parsed as 40 hours is wrong here.
                    try:
                        mins = float(raw_h)
                        row["hours"] = str(round(mins / 60, 6))
                    except ValueError:
                        pass
            if is_totals_row(row.get("work", ""), row.get("hours", "")):
                # Not counted as a task, but not thrown away either: the
                # figure a person writes on their own totals line is their
                # statement of the day, and it is often larger than the tasks
                # add up to because not everything got itemised. Rohini's
                # eight tasks come to 6.52 hours under a row reading
                # "Total working hr | 8 hr" — and 8 is the answer she and her
                # manager would both give.
                said = parse_hours(without_totals_label(row.get("hours", "")),
                                   precision=6)
                if said is not None and carried is not None:
                    out.append({"date": carried, "work": "", "hours": "",
                                "_day_total": said, "_ambiguous": False})
                continue
            # The row survived, so a leading "Total =" is this task's own
            # label and the figure after it is real. parse_hours refuses a
            # cell beginning with "total", so take the label off first.
            if row.get("hours"):
                row["hours"] = without_totals_label(row["hours"])
            # No duration, but a start and an end: the span IS the duration.
            # parse_hours already reads "9:00 AM - 5:30 PM" out of one cell,
            # so the two are simply put back together and it does the rest.
            # Some layouts export a zero duration for every activity while
            # still providing reliable start/end times. A roster-level
            # layout override lets those docs use the actual spans without
            # changing the global hours-column matching.
            if (getattr(person, "layout", "") == "start-end-hours"
                    and _span_of(row)):
                row["hours"] = _span_of(row)
            elif parse_hours(row.get("hours", "")) is None:
                span = _span_of(row)
                if span:
                    row["hours"] = span
            # Still nothing, but the work itself is a list of tasks each
            # carrying its own time. Only consulted when the hours column
            # gave nothing, so a real column always wins.
            if parse_hours(row.get("hours", "")) is None:
                inline = hours_in_text(row.get("work", ""))
                if inline is not None:
                    row["hours"] = str(inline)

            raw_date = row.get("date", "")
            parsed = parse_date(raw_date, day_first)
            inherited = False
            if parsed is not None:
                carried, ambiguous = parsed, is_ambiguous_date(raw_date)
            elif (fill_down and carried is not None
                    and str(row.get("work", "")).strip()):
                parsed, ambiguous, filled = carried, False, filled + 1
                inherited = True
            else:
                continue                      # not a dated row — skip quietly

            # A date sitting alone on its own row is a banner announcing the
            # day, not a task. It sets the date for what follows and is not
            # an entry itself — otherwise every such day gains a blank task.
            if not str(row.get("work", "")).strip():
                continue

            row["date"] = parsed
            row["_ambiguous"] = ambiguous
            # Whether this row said the date itself or took it from the cell
            # above. A day whose hours look too big is nearly always one
            # dated row plus a run of inherited ones that belong to the next
            # day, so `explain` needs to be able to point at them.
            row["_inherited"] = inherited
            # The line number in the sheet, so a wrong figure can be traced
            # to the cell that caused it without hunting through 250 rows.
            row["_row_no"] = position + 1
            # Whether THIS row's hours came from an estimate column. A doc
            # can be measured in one month and estimated in another, and a
            # card that says "est. hours" over a real duration is a lie
            # about a number somebody typed carefully.
            row["_estimated"] = start in estimated
            out.append(row)

        if filled and person is not None:
            self.filled_down[person.key] = filled
        return out

    def _parse_sections(self, values, header_at, mapping, day_first,
                        person=None, header_row=None) -> list[dict]:
        """Walk the whole sheet keeping track of the date banner in force.

        Headers may repeat once per section, so they are re-read whenever a
        header row appears rather than assumed from the first one.

        `header_row` is for a tab that HAS no header row — see
        headerless_columns(). The columns were worked out from the shape of
        the data instead, and arrive here as the header row the doc never
        wrote, so that everything below this line behaves identically.
        """
        head = values[header_at] if header_row is None else header_row
        indexes = self._index_map(head, mapping)
        # A section header can carry its date banner in the same row as the
        # column names. That row was already selected as the header, so its
        # date is safe to use as the section's opening date.
        current_date = next(
            (whole_cell_date(str(cell), day_first)
             for cell in head if str(cell).strip()
             and whole_cell_date(str(cell), day_first)),
            None)
        ambiguous, out = False, []
        in_minutes = (self.minutes_blocks.get(person.key, set())
                      if person is not None else set())
        # Every banner as it is met, with the same cell read the other way
        # round beside it, so the order of the whole sheet can settle any
        # banner that could be read two ways. See resequence().
        banners, at_banner = [], None

        # See _signature. Rakesh repeats his column header above every day,
        # and only two of its four cells resolve to a field, so the strict
        # test rejects every copy after the first — leaving a task called
        # "Activity" at the top of each day.
        known = {self._signature(head)}
        known.discard(())

        # "Day ends: block" in the Registry. A banner then covers only the
        # first run of rows beneath it, and a blank line AFTER that run has
        # started closes the day. Leading blanks — between the banner, the
        # header row and the first task — are not the end of anything, which
        # is why this waits for a row to have been taken first.
        one_block = (getattr(person, "day_ends", "") or "").strip() == "block"
        taking = False

        for line_no, raw in enumerate(values, 1):
            if not any(str(c).strip() for c in raw):
                if one_block and taking:
                    current_date, taking = None, False
                continue

            header_date = next(
                (whole_cell_date(str(cell), day_first)
                 for cell in raw if str(cell).strip()
                 and whole_cell_date(str(cell), day_first)),
                None)
            if self._signature(raw) in known:
                indexes = self._index_map(
                    raw, self._looks_like_headers(raw, person))
                if header_date:
                    current_date = header_date
                    taking = False
                continue
            headers_here = self._is_header_row(raw, person)
            if not headers_here and header_date:
                candidate = self._looks_like_headers(raw, person)
                if len(candidate) >= 2:
                    headers_here = candidate
            if headers_here:
                known.add(self._signature(raw))
                indexes = self._index_map(raw, headers_here)
                if header_date:
                    current_date = header_date
                    taking = False
                continue

            banner = self._banner_date(raw, day_first)
            if banner:
                current_date = banner
                taking = False            # a new day, not yet under way
                at_banner = len(banners)
                banners.append((banner, self._banner_date(raw, not day_first)))
                ambiguous = is_ambiguous_date(
                    next((str(c) for c in raw if str(c).strip()), ""))
                continue

            if current_date is None or not indexes:
                continue                      # preamble before the first date

            row = {f: clean_cell(raw[i] if i < len(raw) else "")
                   for f, i in indexes.items()}
            # Convert bare minutes to hours when the column header says "(min)".
            if header_at in in_minutes and row.get("hours") and not says_duration(row["hours"]):
                try:
                    row["hours"] = str(round(float(row["hours"]) / 60, 6))
                except ValueError:
                    pass
            if is_totals_row(row.get("work", ""), row.get("hours", "")):
                # Not counted as a task, but not thrown away either: the
                # figure a person writes on their own totals line is their
                # statement of the day, and it is often larger than the tasks
                # add up to because not everything got itemised. Rohini's
                # eight tasks come to 6.52 hours under a row reading
                # "Total working hr | 8 hr" — and 8 is the answer she and her
                # manager would both give.
                said = parse_hours(without_totals_label(row.get("hours", "")),
                                   precision=6)
                if said is not None and current_date is not None:
                    out.append({"date": current_date, "work": "", "hours": "",
                                "_day_total": said, "_ambiguous": False})
                continue
            # The row survived, so a leading "Total =" is this task's own
            # label and the figure after it is real. parse_hours refuses a
            # cell beginning with "total", so take the label off first.
            if row.get("hours"):
                row["hours"] = without_totals_label(row["hours"])
            # No duration, but a start and an end: the span IS the duration.
            # parse_hours already reads "9:00 AM - 5:30 PM" out of one cell,
            # so the two are simply put back together and it does the rest.
            if parse_hours(row.get("hours", "")) is None:
                span = _span_of(row)
                if span:
                    row["hours"] = span
            # Still nothing, but the work itself is a list of tasks each
            # carrying its own time. Only consulted when the hours column
            # gave nothing, so a real column always wins.
            if parse_hours(row.get("hours", "")) is None:
                inline = hours_in_text(row.get("work", ""))
                if inline is not None:
                    row["hours"] = str(inline)
            if not str(row.get("work", "")).strip():
                continue                      # spacer row
            row["date"] = current_date
            row["_ambiguous"] = ambiguous
            row["_inherited"] = True          # sections: the banner sets the day
            row["_row_no"] = line_no
            row["_banner"] = at_banner
            out.append(row)
            taking = True                 # this day's run of rows has begun

        # One pass over the banners now that all of them are known: a doc
        # that mixes the two date orders cannot be read a banner at a time.
        settled = resequence(banners)
        changed = {i: settled[i] for i, (was, _) in enumerate(banners)
                   if settled[i] != was}
        for row in out:
            fixed = changed.get(row.pop("_banner", None))
            if fixed is not None:
                row["date"] = fixed
                row["_ambiguous"] = False   # the sheet's own order settled it
        if changed and person is not None:
            self.resequenced[person.key] = [
                (banners[i][0], settled[i]) for i in sorted(changed)]
        return out

    def entry_for(self, person, day: date) -> Entry:
        """Turn one person's doc into one Entry for the given day."""
        try:
            rows = self.rows_for(person)
        except DocError as exc:
            return Entry(person=person, day=day, state="unreadable",
                         problem=str(exc), problem_kind=getattr(exc, "kind", ""))
        except Exception as exc:  # noqa: BLE001 - any failure must not stop the run
            return Entry(person=person, day=day, state="unreadable",
                         problem=f"unexpected error: {type(exc).__name__}")

        # The newest date anywhere in their doc. A worklog whose latest entry
        # is in a previous year is nearly always somebody still typing last
        # year's number, and that is worth saying to them in as many words.
        seen = [r["date"] for r in rows if r.get("date")]
        newest = max(seen) if seen else None

        found_today = [r for r in rows if r.get("date") == day]
        if not found_today:
            return Entry(person=person, day=day, state="not_logged",
                         latest_in_doc=newest,
                         days_in_doc=len(set(seen)),
                         note=self.day_in_another_tab(person, day)
                         or _cleared_each_day(set(seen), day))

        blocks = day_blocks(found_today)
        todays, repeats = drop_repeated_blocks(blocks)

        # If somebody logged several rows today, join them into one entry.
        def joined(key):
            """Join a column across the day's rows, without repeating itself.

            Five tasks each marked "Completed" is one fact, not five. Joining
            them literally gives "Completed / Completed / Completed / Completed
            / Completed", which is what ends up in the Archive and on the
            board — noise that makes a real mixed status ("Done / In progress")
            harder to spot, not easier.
            """
            seen, parts = set(), []
            for row in todays:
                value = str(row.get(key, "") or "").strip()
                if not value or norm(value) in seen:
                    continue
                seen.add(norm(value))
                parts.append(value)
            return " / ".join(parts)

        hours_total = 0.0
        any_hours = False
        for r in todays:
            found = parse_hours(r.get("hours", ""), precision=6)
            if found is not None:
                hours_total += found
                any_hours = True
        hours_total = round(hours_total, 2)

        # A total the person wrote themselves wins over the sum of their
        # tasks. The two disagree whenever something was not itemised —
        # Rohini's tasks come to 6.52 against her own "Total working hr | 8
        # hr" — and hers is the figure she would give if asked. The
        # difference is reported rather than hidden, because a total that
        # drifts far from the tasks under it is worth somebody seeing.
        stated = [r["_day_total"] for r in todays if r.get("_day_total")]
        if stated and self.cfg["doc"].get("prefer_stated_total", True):
            said = round(max(stated), 2)
            if any_hours and abs(said - hours_total) >= 0.25:
                self.total_differs[person.key] = (hours_total, said)
            hours_total, any_hours = said, True

        layout_total = self.layout_totals.get(person.key, {}).get(day)
        if (getattr(person, "layout", "") == "productivity-summary"
                and layout_total is not None):
            hours_total, any_hours = round(layout_total, 2), True

        # Build the day's text ROW BY ROW, not column by column.
        #
        # Joining the whole work column and then bolting the whole notes
        # column on the end produces the same nine tasks twice over — once as
        # short titles, once as full sentences — in one unreadable wall. Pair
        # each row's title with its own detail instead, and drop the detail
        # when it is just the title again.
        pieces = [_row_text(r) for r in todays]
        pieces = [p for p in pieces if p]
        work = " / ".join(pieces)

        one_liner = joined("one_liner")
        if not one_liner and self.cfg["doc"].get("fallback_one_liner", True):
            one_liner = _summarise(
                pieces, self.cfg["doc"].get("fallback_max_chars", 110))

        return Entry(
            person=person,
            day=day,
            state="logged",
            project=joined("project"),
            work=work,
            hours=(f"{hours_total:g}" if any_hours else ""),
            hours_raw=(
                f"{layout_total:g}" if layout_total is not None else
                next((str(r.get("hours", "")).strip() for r in todays
                      if str(r.get("hours", "")).strip()), "")
            ),
            missing_columns=list(self.missing_columns.get(person.key, [])),
            # Only if THESE rows came from an estimate column. A person
            # whose doc estimates in one month and measures in another
            # gets the truth for each day rather than the worse of the two.
            latest_in_doc=newest,
            days_in_doc=len(set(seen)),
            hours_are_estimates=(any(r.get("_estimated") for r in todays)
                                 if any("_estimated" in r for r in todays)
                                 else person.key in self.estimated_hours),
            status=joined("status"),
            blockers=joined("blockers"),
            one_liner=one_liner,
            # Every line the day occupies, INCLUDING any repeat that was not
            # counted. What was read and what is in the sheet are different
            # facts, and the flag has to be able to name the second one.
            rows_at=sorted(r["_row_no"] for r in found_today if r.get("_row_no")),
            blocks_at=[(b[0]["_row_no"], b[-1]["_row_no"]) for b in blocks
                       if b and b[0].get("_row_no") and b[-1].get("_row_no")],
            duplicate_blocks=repeats,
        )

    def history_for(self, person, before: date, limit: int = 10) -> list[dict]:
        """One record per recent WORKING DAY, oldest first.

        This has to be a day-by-day series rather than a list of the rows that
        happen to exist, because a missed day leaves no row behind — and the
        missed-streak check needs to see those gaps. Days with no row come
        back with state "not_logged".
        """
        try:
            rows = self.rows_for(person)
        except Exception:  # noqa: BLE001
            return []

        # Aggregate per DAY, not per row. Assigning row by row keeps only the
        # last task of each day, so a nine-task Tuesday came back looking like
        # one line of work — which quietly broke the repeat check (it compared
        # a whole day against a single leftover row) and made any per-day
        # total impossible.
        by_day: dict[date, dict] = {}
        for r in rows:
            d = r.get("date")
            if not d or d >= before:
                continue
            day_record = by_day.setdefault(d, {
                "date": d.isoformat(), "state": "logged",
                "work": "", "one_liner": "", "status": "", "blockers": "",
                "hours": 0.0, "tasks": 0,
            })
            piece = _row_text(r)
            if piece:
                day_record["work"] = (f"{day_record['work']} / {piece}"
                                      if day_record["work"] else piece)
                day_record["tasks"] += 1
            for field in ("one_liner", "status", "blockers"):
                if not day_record[field]:
                    day_record[field] = str(r.get(field, "") or "")
            found = parse_hours(r.get("hours", ""), precision=6)
            if found is not None:
                day_record["hours"] += found

        for record in by_day.values():
            record["hours"] = round(record["hours"], 2)

        # Nothing before a person's FIRST row is a miss. Their doc starts
        # when they joined, or when they moved to a new tab — and looking
        # back sixty days at someone who started three weeks ago would
        # otherwise report them as a forty-day defaulter on their first
        # Monday. Those days are "unknown": not logged, not missed.
        earliest = min(by_day) if by_day else None

        series, cursor = [], before
        while len(series) < limit:
            cursor -= timedelta(days=1)
            if cursor.weekday() >= 5:          # skip weekends
                continue
            known = by_day.get(cursor)
            if known is None and earliest is not None and cursor < earliest:
                known = {"date": cursor.isoformat(), "state": "unknown",
                         "work": "", "one_liner": "", "status": "",
                         "blockers": "", "hours": 0.0, "tasks": 0}
            series.append(known or {
                "date": cursor.isoformat(), "state": "not_logged",
                "work": "", "one_liner": "", "status": "", "blockers": "",
                "hours": 0.0, "tasks": 0,
            })
        return list(reversed(series))


# --------------------------------------------------- calling Google safely


def is_transient(exc) -> bool:
    """Is this the kind of failure that is worth trying again?

    Google answers 503 "The service is currently unavailable" a few times a
    month for no reason at all, and 429 whenever the day's calls bunch up.
    Neither says anything about the sheet — asking again a moment later
    normally works. A 404 or a 403 does say something, and repeating it just
    wastes the evening, so those come straight back.

    The status code decides it whenever there is one. Reading the text was
    the obvious way to do this and it is quietly wrong: every error message
    carries the request URL, a sheet ID is forty-four random characters, and
    sooner or later one of them contains "503" — at which point a genuine
    404 gets retried four times and the real problem is eight seconds later
    and less clear. Text matching is only the fallback for errors that carry
    no status at all, like a socket timeout.
    """
    status = getattr(getattr(exc, "resp", None), "status", None)
    if isinstance(status, int):
        return status in (408, 429, 500, 502, 503, 504)

    message = str(exc).lower()
    return bool(
        "429" in message or "quota exceeded" in message
        or "ratelimit" in message or "rate limit" in message
        or "503" in message or "500" in message
        or "502" in message or "504" in message
        or "currently unavailable" in message or "backenderror" in message
        or "internal error" in message
        or "timed out" in message or "timeout" in message
        or "connection reset" in message or "connection aborted" in message
        or "broken pipe" in message or "ssl" in message
        or "remote end closed" in message
        or isinstance(exc, (TimeoutError, ConnectionError))
    )


def execute_api(request, attempts=4, on_retry=None):
    """Run one Google API request, retrying what deserves a retry.

    Every call the script makes goes through here — reading a worklog,
    reading the Registry, writing Today and Archive. It used to guard only
    the reading, which put the two most annoying failures outside it: a 503
    on the Registry, which stops the evening before it starts, and a 503 on
    the write, which throws away a run that had already read sixty docs.

    Four goes with a widening gap (2s, 4s, 8s). Anything permanent is raised
    at once, because retrying a 404 helps nobody.
    """
    delay = 2.0
    for attempt in range(attempts):
        try:
            # No num_retries: the library's own retry is silent and narrower
            # than this loop, and passing it would force every test double to
            # accept the argument.
            return request.execute()
        except Exception as exc:  # noqa: BLE001
            if not (is_transient(exc) and attempt < attempts - 1):
                raise
            if on_retry:
                on_retry(exc, attempt + 1, delay)
            time.sleep(delay)
            delay *= 2


class SampleReader(BaseReader):
    """Reads sample_data/docs.json instead of Google. No credentials needed."""

    def __init__(self, cfg, path="sample_data/docs.json"):
        super().__init__(cfg)
        self.data = json.loads(Path(path).read_text(encoding="utf-8"))

    def rows_for(self, person) -> list[dict]:
        record = self.data.get(person.email)
        if record is None:
            raise DocError("no doc found for this person")
        if record.get("unreadable"):
            raise DocError(record.get("reason", "permission denied"))
        if "grid" in record:                 # already a raw sheet of cells
            return self.parse_sheet(record["grid"], person, where="the sample doc")

        raw = record.get("rows", [])
        if not raw:
            return []
        headers = list(raw[0].keys())
        grid = [headers] + [[row.get(h, "") for h in headers] for row in raw]
        return self.parse_sheet(grid, person, where="the sample doc")


class GoogleReader(BaseReader):
    """Reads the real docs through the Google Sheets API, read-only."""

    def __init__(self, cfg, service):
        super().__init__(cfg)
        self.service = service
        self._cache: dict[str, list[dict]] = {}
        self.tab_report: dict[str, str] = {}   # email -> which tab was used, and how
        # doc -> the tabs read as its worklog, for day_in_another_tab.
        self._tabs_used: dict[str, list[str]] = {}

    # -- calling the API safely ---------------------------------------------

    def _execute(self, request, attempts=4):
        return execute_api(request, attempts)

    # -- working out which tab holds the worklog ----------------------------

    def _titles(self, sheet_id) -> list[str]:
        meta = self._execute(self.service.spreadsheets().get(
            spreadsheetId=sheet_id, fields="sheets.properties.title"))
        return [s["properties"]["title"] for s in meta.get("sheets", [])]

    def _score_tabs(self, sheet_id, titles) -> tuple[str | None, int]:
        """Read every tab's header row in one call and pick the best match.

        The winner is whichever tab's headers overlap most with the columns in
        config — and it must at least have the date column, or it isn't a
        worklog.
        """
        # Headers are not always on row 1 — grab the top few rows of each tab
        # and score the best header row found in them.
        scan = min(self.cfg["doc"].get("max_header_scan_rows", 40), 12)
        ranges = [f"'{t}'!1:{scan}" for t in titles]
        result = self._execute(self.service.spreadsheets().values().batchGet(
            spreadsheetId=sheet_id, ranges=ranges))

        best, best_score = None, 0
        for title, block in zip(titles, result.get("valueRanges", [])):
            for row in (block.get("values") or []):
                # Same matching the real read uses, so a tab is judged on
                # whether it *looks* like a worklog, not on its spelling.
                mapping = resolve_columns([str(c) for c in row], self.aliases)
                # A worklog tab names the work; the date may be in a banner
                # instead of a column, so it cannot be required here.
                if "work" not in mapping or len(mapping) < 2:
                    continue
                if len(mapping) > best_score:
                    best, best_score = title, len(mapping)
        return best, best_score

    def _all_scores(self, sheet_id, titles) -> dict:
        """Score EVERY tab, not just find the winner. {title: fields matched}"""
        scan = min(self.cfg["doc"].get("max_header_scan_rows", 40), 12)
        result = self._execute(self.service.spreadsheets().values().batchGet(
            spreadsheetId=sheet_id, ranges=[f"'{t}'!1:{scan}" for t in titles]))

        scores = {}
        for title, block in zip(titles, result.get("valueRanges", [])):
            best = 0
            for row in (block.get("values") or []):
                mapping = resolve_columns([str(c) for c in row], self.aliases)
                # A worklog tab names the work. The date may sit in a banner
                # rather than a column, so it cannot be required here.
                if "work" in mapping and len(mapping) >= 2:
                    best = max(best, len(mapping))
            if best:
                scores[title] = best
        return scores

    def _choose_tabs(self, sheet_id, person) -> list[str]:
        """Which tab — or tabs — hold this person's worklog.

        Returning a LIST rather than one name, because people split a long
        worklog across tabs all the time: "worklog-1" up to May and
        "worklog-2" from May onwards, or one tab per year. Picking a single
        tab quietly reads only half of someone's history, and the half it
        misses is usually the recent half — so the person looks like they
        stopped logging months ago.
        """
        titles = self._titles(sheet_id)
        if not titles:
            raise DocError("the doc has no tabs at all")

        lookup = {t.strip().lower(): t for t in titles}

        # 1. an explicit override in the Registry always wins. It may name
        #    several tabs, separated by commas, for a doc split across them.
        override = (getattr(person, "tab_name", "") or "").strip()
        if override:
            wanted = [w.strip() for w in re.split(r"[,;|]", override) if w.strip()]
            missing = [w for w in wanted if w.lower() not in lookup]
            if missing:
                raise DocError(
                    f"the Registry says tab {', '.join(repr(m) for m in missing)}, "
                    f"but this doc has: " + ", ".join(titles))
            chosen = [lookup[w.lower()] for w in wanted]
            self.tab_report[person.key] = (
                f"{' + '.join(chosen)} (from the Registry)")
            return chosen

        # 2. only one tab in the whole doc — it can only be that
        if len(titles) == 1:
            self.tab_report[person.key] = f"{titles[0]} (only tab)"
            return titles[0:1]

        # 3. every tab whose name we recognise. Matched the same tolerant way
        #    as column headers, so "worklog-1" and "Worklog 2025" both count
        #    as a Worklog tab rather than having to be listed in config.
        named = [t for t in titles
                 if any(tab_matches_alias(t, alias) for alias in self.tab_names)]
        if named:
            self.tab_report[person.key] = (
                named[0] if len(named) == 1
                else f"{' + '.join(named)} ({len(named)} tabs merged)")
            return named

        # 4. work it out from the headers. No tab is NAMED like a worklog, so
        #    this doc is the other shape: one tab per period, called
        #    23072026, August, Sep, MAY. Take EVERY tab that holds worklog
        #    rows and let the date on each row decide which day it belongs
        #    to — which is what the row filter does anyway.
        #
        #    This used to keep only the tabs matching the most columns, on
        #    the assumption that the parts of a split doc have matching
        #    headers and therefore tie. They do not always. Aakash's August
        #    tab is Date | Tasks; the two July tabs he made before it also
        #    have a Description, so they scored one higher and his August tab
        #    was thrown away — with every day he had worked since the 13th of
        #    August in it. He was reported as not logging for thirty-one
        #    working days running, and nudged for it, while the work sat in
        #    the same file the whole time.
        #
        #    What still keeps a Plan of Action or a Sample Worklog tab out of
        #    somebody's hours is step 3 above: a doc with a tab actually
        #    NAMED like a worklog never reaches this step, and those are the
        #    docs that carry other things beside the log.
        scores = self._all_scores(sheet_id, titles)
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

    def unused_tabs(self, person) -> list[tuple]:
        """Every other tab in the same doc, for day_in_another_tab.

        Two API calls, and only for somebody who looks like they did not log
        — which is the one moment it is worth knowing whether their day is
        simply in a tab nobody thought to read.
        """
        try:
            sheet_id = extract_sheet_id(person.doc_url)
        except DocError:
            return []
        used = {t.lower() for t in self._tabs_used.get(sheet_id, [])}
        try:
            titles = [t for t in self._titles(sheet_id) if t.lower() not in used]
            if not titles:
                return []
            result = self._execute(self.service.spreadsheets().values().batchGet(
                spreadsheetId=sheet_id,
                ranges=[f"'{t}'" for t in titles],
                valueRenderOption="FORMATTED_VALUE"))
        except Exception:                                 # noqa: BLE001
            return []       # a nicety; never worth failing somebody's day for
        return [(title, block.get("values") or [])
                for title, block in zip(titles, result.get("valueRanges", []))]

    # -- reading -------------------------------------------------------------

    def rows_for(self, person) -> list[dict]:
        # Keyed on the DOC, not the person.
        #
        # This was keyed on person.email, which is wrong twice over. During
        # testing it is normal for several registry rows to carry one address
        # so all the mail lands in one inbox — and then the first person read
        # would be served back for everyone, so four different docs came out
        # looking identical. Keying on the doc also means two people who
        # genuinely share a sheet cost one read instead of two.
        sheet_id = extract_sheet_id(person.doc_url)
        if sheet_id in self._cache:
            return self._cache[sheet_id]

        try:
            tabs = self._choose_tabs(sheet_id, person)
        except DocError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DocError(describe_api_error(exc)) from exc
        self._tabs_used[sheet_id] = list(tabs)

        # One batchGet for however many tabs, so a doc split across four tabs
        # still costs a single API call.
        try:
            result = self._execute(self.service.spreadsheets().values().batchGet(
                spreadsheetId=sheet_id,
                ranges=[f"'{t}'" for t in tabs],
                valueRenderOption="FORMATTED_VALUE",
            ))
        except Exception as exc:  # noqa: BLE001
            raise DocError(f"reading {', '.join(repr(t) for t in tabs)}: "
                           f"{describe_api_error(exc)}") from exc

        blocks = result.get("valueRanges", [])
        rows, failures, per_tab = [], [], []
        for tab, block in zip(tabs, blocks):
            values = block.get("values") or []
            if not values:
                failures.append(f"'{tab}' is empty")
                continue
            try:
                found = self.parse_sheet(values, person, where=f"the '{tab}' tab")
                for row in found:
                    row["tab"] = tab
            except DocError as exc:
                # One unreadable tab must not lose the others. A doc split by
                # period often has a stray "Notes" or "Template" tab beside
                # the real ones; skipping it is right, but silently skipping
                # ALL of them is not — hence the failures list below.
                failures.append(str(exc))
                continue
            per_tab.append(f"{tab}: {len(found)}")
            rows.extend(found)

        if not rows and failures:
            raise DocError("; ".join(failures))

        rows = _merge_rows(rows)
        if len(tabs) > 1:
            self.tab_report[person.key] += f"  [{', '.join(per_tab)} rows]"

        self._cache[sheet_id] = rows
        time.sleep(self.cfg["run"].get("read_delay_seconds", 2.5))
        return rows