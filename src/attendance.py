"""Who was actually expected to work today.

The attendance sheet is a month grid — people down one side, dates across the
top — and the state of each day is recorded as the cell's FILL COLOUR. Green
is a normal shift, magenta is paid leave, black is an off day, and so on.

Reading colour is the fragile part of this whole system, so it is confined to
this one file and it produces plain words. Everything downstream — the emails,
the boards, the Leave tab — works from "Paid leave", never from "#ff00ff".

Three rules it follows:

  * A colour it does not recognise is NOT leave. Somebody pasting a slightly
    different yellow must never quietly excuse a person from logging; the
    unknown colour is reported instead, so it can be added or corrected.
  * Nothing here decides policy. It reports what the sheet says; main.py
    decides what that means for the digest.
  * A missing attendance sheet is not an error. Leave reading is optional,
    and the evening job must still run without it.
"""

from datetime import date, datetime

from reader import (DocError, execute_api, extract_sheet_id, norm,
                    parse_date)

# The colours as they are actually used in the attendance sheet, and what
# each one means. Overridable from config (leave.colours) without touching
# code, because a company that redecorates its sheet should not need a
# developer.
COLOURS = {
    "#00ff00": ("IST", "IST shift", True),
    "#ff9900": ("PST", "PST shift", True),
    "#00ffff": ("PARTIAL_PST", "Partial PST shift", True),
    "#000000": ("OFF", "Off day", False),
    "#ff00ff": ("PAID_LEAVE", "Paid leave", False),
    "#ff0000": ("UNPAID_LEAVE", "Unpaid leave", False),
    "#ffff00": ("CLUBBED_LEAVE", "Clubbed leave", False),
    "#0000ff": ("MEDICAL_LEAVE", "Medical leave", False),
}

# Sheets stores colour as floats, and a value that survives a copy-paste
# between files can land a shade or two off. Anything within this distance
# of a known colour is treated as that colour; anything further is unknown.
TOLERANCE = 24          # per-channel-ish, in 0..255 space

# White and "no fill" are the same thing to Sheets, and they mean "nothing
# recorded" rather than any kind of day.
BLANK = {"#ffffff", "#000000ff"}


def _hex(colour) -> str:
    if not colour:
        return "#ffffff"
    def channel(key):
        return round(255 * float(colour.get(key, 0)))
    return f"#{channel('red'):02x}{channel('green'):02x}{channel('blue'):02x}"


def _rgb(code: str) -> tuple:
    code = code.lstrip("#")
    return (int(code[0:2], 16), int(code[2:4], 16), int(code[4:6], 16))


def classify(code: str, palette: dict) -> tuple:
    """(key, label, working) for a fill colour, or (None, None, None).

    Exact match first, then the nearest colour within TOLERANCE. Exact-first
    matters: pure red and pure magenta are both bright, and a nearest-match
    that ran first could pick the wrong one on a sheet using both.
    """
    code = code.lower()
    if code in palette:
        return palette[code]

    want = _rgb(code)
    best, best_gap = None, None
    for known, meaning in palette.items():
        have = _rgb(known)
        gap = sum(abs(a - b) for a, b in zip(want, have))
        if best_gap is None or gap < best_gap:
            best, best_gap = meaning, gap
    if best is not None and best_gap <= TOLERANCE:
        return best
    return (None, None, None)


def palette_from(cfg) -> dict:
    """The colour map, with anything in config merged over the defaults.

    Merged, not replaced: a config written before a leave type existed must
    not silently drop the types it does not mention.
    """
    palette = dict(COLOURS)
    for code, meaning in ((cfg.get("leave") or {}).get("colours") or {}).items():
        key = str(code).strip().lower()
        if not key.startswith("#"):
            key = "#" + key
        if isinstance(meaning, dict):
            palette[key] = (meaning.get("key") or meaning.get("label") or key,
                            meaning.get("label") or key,
                            bool(meaning.get("working", False)))
        else:                                    # just a label in the config
            palette[key] = (str(meaning), str(meaning), False)
    return palette


def _cells(row) -> list:
    return row.get("values", []) or []


def _text(cell) -> str:
    return " ".join(str(cell.get("formattedValue", "") or "").split())


def _find_date_row(rows, day_first=True) -> tuple:
    """The header row is whichever row holds the most real dates.

    Looking for "the first row" would be wrong on every attendance sheet I
    have seen — they open with a title, a month name, sometimes a legend.
    """
    best, best_hits, best_dates = None, 0, {}
    for index, row in enumerate(rows[:20]):
        dates, hits = {}, 0
        for column, cell in enumerate(_cells(row)):
            parsed = parse_date(_text(cell), day_first=day_first)
            if parsed:
                dates[column] = parsed
                hits += 1
        if hits > best_hits:
            best, best_hits, best_dates = index, hits, dates
    return (best, best_dates) if best_hits >= 3 else (None, {})


def _find_name_column(rows, start_row, people) -> int:
    """The name column is whichever column holds the most registry names."""
    known = {norm(p.name) for p in people if p.name}
    best, best_hits = 0, 0
    for column in range(0, 6):
        hits = 0
        for row in rows[start_row:]:
            cells = _cells(row)
            if len(cells) > column and norm(_text(cells[column])) in known:
                hits += 1
        if hits > best_hits:
            best, best_hits = column, hits
    return best if best_hits else 0


def read_day(service, cfg, day: date, people) -> dict:
    """What the attendance sheet says about each person for one day.

    Returns {person.key: {...}} for everyone it could find, plus a report of
    anything it could not make sense of. People it cannot find are simply
    absent from the result — that is not the same as "working", and main.py
    treats a person with no attendance row as expected, exactly as before.
    """
    leave_cfg = cfg.get("leave") or {}
    sheet = (leave_cfg.get("sheet_id") or "").strip()
    result = {"people": {}, "unknown": {}, "missing_names": [], "roster": [], "read": False,
              "date_found": False, "tab": leave_cfg.get("tab", "")}
    if not sheet or not leave_cfg.get("enabled", True):
        return result

    palette = palette_from(cfg)
    day_first = str(cfg.get("doc", {}).get("date_order", "DMY")).upper() != "MDY"

    tab = leave_cfg.get("tab", "")
    ranges = [tab] if tab else []
    data = execute_api(service.spreadsheets().get(
        spreadsheetId=extract_sheet_id(sheet),
        ranges=ranges, includeGridData=True,
        fields=("sheets(properties.title,data(rowData(values(formattedValue,"
                "effectiveFormat.backgroundColor))))")))
    sheets = data.get("sheets", [])
    if not sheets:
        return result
    result["tab"] = sheets[0].get("properties", {}).get("title", tab)
    rows = (sheets[0].get("data", [{}])[0] or {}).get("rowData", [])
    if not rows:
        return result
    result["read"] = True

    header_index, dates = _find_date_row(rows, day_first)
    if header_index is None:
        return result

    column = next((c for c, value in dates.items() if value == day), None)
    if column is None:
        return result                      # today is not on this sheet yet
    result["date_found"] = True

    name_column = _find_name_column(rows, header_index + 1, people)
    by_name = {norm(p.name): p for p in people if p.name}
    seen = set()

    for row in rows[header_index + 1:]:
        cells = _cells(row)
        if len(cells) <= name_column:
            continue
        name = _text(cells[name_column])
        person = by_name.get(norm(name))
        if person is None:
            continue
        seen.add(person.key)

        cell = cells[column] if len(cells) > column else {}
        code = _hex((cell.get("effectiveFormat", {}) or {}).get("backgroundColor"))
        key, label, working = classify(code, palette)

        if key is None:
            if code not in BLANK:
                # Reported, never guessed at: an unrecognised colour must not
                # excuse anybody from logging.
                result["unknown"].setdefault(code, []).append(person.name)
            continue

        result["people"][person.key] = {
            "key": key, "label": label, "working": working, "colour": code,
            "note": _text(cell), "name": person.name,
        }

    result["missing_names"] = sorted(p.name for p in people
                                     if p.name and p.key not in seen)
    return result


LEAVE_HEADERS = ["Date", "Name", "Email", "Team", "Type", "Working day",
                 "Colour", "Note", "Source"]


def leave_rows(found: dict, people, day: date) -> list:
    """The day's attendance as rows for the Leave tab.

    Written out in words so the sheet, not the code, is where anyone checks
    what a colour was taken to mean.
    """
    by_key = {p.key: p for p in people}
    rows = []
    for key, item in sorted(found.get("people", {}).items()):
        person = by_key.get(key)
        rows.append([
            day.isoformat(),
            item["name"],
            person.email if person else "",
            person.team if person else "",
            item["label"],
            "yes" if item["working"] else "no",
            item["colour"],
            item["note"],
            "attendance",
        ])
    return rows

# --- The same sheet, read as a FILE, with no account at all ------------------
#
# Everything above talks to the Sheets API through the service account. This
# half does the same job over an ordinary .xlsx download, exactly as
# workbook_reader.py already does for the One Stop Docs, and for the same
# reason: the attendance sheet is shared "anyone with the link can view", so
# Google hands it to anybody as a real file with no sign-in involved.
#
# It reads colour, and colour is the whole point, so the CSV and "publish to
# web" routes are no use here — they carry values and drop every fill. Only
# the .xlsx export keeps the formatting, which is what makes this possible.
#
# Nothing about the sheet's shape is hardcoded, because none of it holds
# still. What the real sheet looks like:
#
#   * the tab is named for its month — "Attendance Sheet_September 26" — and
#     is renamed every month, so the name is a hint and never a requirement
#   * one block per month is stacked DOWN the same tab: May at row 82, June
#     at 155, July at 227, August at 297, September at 370, next month lower
#   * those blocks sit out past column 1000, after a three-year mega-row of
#     dates left over from the old layout
#   * a new joiner shifts every row below them
#
# So the day being asked about is what finds everything: the tab that holds
# it, the block it sits in, and the column it occupies. Rows are found by
# WHO is in them, never by number.

MONTH_BLOCK_MIN_DATES = 3       # a header row this sparse is not a month
NAME_SCAN_COLUMNS = 10          # how far right the name column might be
EMAIL_LABELS = ("email", "email ids", "email id", "email address")


def _argb_to_hex(fill) -> str:
    """'#rrggbb' for an openpyxl fill, '' for a colour that cannot be read.

    openpyxl reports colour as ARGB — 'FFFF00FF' — where the leading pair is
    alpha, not red. Dropping it lines the value up exactly with the palette
    above, so a magenta cell arrives here as the '#ff00ff' that COLOURS
    already knows.

    A theme or indexed colour carries no rgb to give. That comes back empty
    and is reported as unknown rather than guessed at, which is the same rule
    the API reader follows: an unrecognised colour must never quietly excuse
    somebody from logging.
    """
    if fill is None or fill.patternType is None:
        return "#ffffff"
    colour = fill.start_color
    if getattr(colour, "type", "") != "rgb":
        return ""
    code = str(colour.rgb or "")
    if len(code) == 8:                       # ARGB
        code = code[2:]
    return f"#{code.lower()}" if len(code) == 6 else "#ffffff"


def _note_of(value) -> str:
    """The cell's own text — usually the hours worked, sometimes nothing."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def _tabs_by_likelihood(book, day: date) -> list:
    """Every tab, the ones named for this month first.

    The name only decides what to LOOK AT first. What settles it is whether
    the tab actually holds a column for the day, so a tab renamed, misspelled
    or left as "Attendance Sheet_Sept 26" still works, and January 2027 needs
    no code change.
    """
    month, short = day.strftime("%B").lower(), day.strftime("%b").lower()
    year_long, year_short = str(day.year), day.strftime("%y")

    def score(title: str) -> int:
        words = norm(title).split()
        text = " ".join(words)
        points = 0
        if month in text or short in words:
            points += 2
        if year_long in words or year_short in words:
            points += 1
        return points

    return sorted(book.sheetnames, key=lambda title: -score(title))


def _date_header_rows(sheet, day_first: bool) -> list:
    """Every row that reads like a row of dates: [(row number, {col: date})].

    All of them, deliberately. "The first row" misses September by 370 rows,
    and "the row with the most dates" picks the old mega-row of 1035 dates at
    the top of the sheet and never looks at a month block again.
    """
    found = []
    for index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
        dates = {}
        for column, value in enumerate(row, start=1):
            if value is None:
                continue
            if isinstance(value, (datetime, date)):
                parsed = parse_date(value, day_first=day_first)
            elif isinstance(value, str) and any(c.isdigit() for c in value):
                parsed = parse_date(value, day_first=day_first)
            else:
                continue                     # a number of hours is not a date
            if parsed:
                dates[column] = parsed
        if len(dates) >= MONTH_BLOCK_MIN_DATES:
            found.append((index, dates))
    return found


def _block_for(headers: list, day: date):
    """(header row, {col: date}, last row) for the block holding the day.

    Where two blocks both claim the day — a month duplicated during a tidy-up
    — the LOWER one wins, because new months are added at the bottom and the
    newest copy is the one anybody is still maintaining.
    """
    holding = [item for item in headers if day in item[1].values()]
    if not holding:
        return None
    row, dates = holding[-1]
    below = [r for r, _ in headers if r > row]
    return row, dates, (min(below) - 1 if below else None)


def _email_column_near(sheet, header_row: int, first_date_column: int) -> int:
    """The 'Email ids' column for one block, or 0 if it has none.

    It is not at a fixed column: the label is repeated immediately to the
    left of every month block, so it is looked for beside THIS block rather
    than once for the whole sheet.
    """
    lowest = max(first_date_column - 12, 1)
    for row in (header_row + 1, header_row, header_row + 2):
        for column in range(first_date_column - 1, lowest - 1, -1):
            if norm(sheet.cell(row, column).value) in EMAIL_LABELS:
                return column
    return 0


def _name_column_in(sheet, first_row: int, last_row: int, people) -> int:
    """Whichever early column holds the most names we recognise."""
    wanted = [set(norm(p.name).split()) for p in people if p.name]
    best, best_hits = 1, 0
    for column in range(1, NAME_SCAN_COLUMNS + 1):
        hits = 0
        for row in range(first_row, last_row + 1):
            words = set(norm(sheet.cell(row, column).value).split())
            if words and any(want and want <= words for want in wanted):
                hits += 1
        if hits > best_hits:
            best, best_hits = column, hits
    return best if best_hits else 1


def _rows_for(person, candidates: list, email_is_useful: bool) -> list:
    """Every row in the block that could be this person.

    Two ways in, and the order matters.

    EMAIL, when it can be trusted. It is exact, and it survives somebody
    being written down differently in two places.

    Otherwise the NAME, matched as a set of words rather than as a string.
    The registry holds the short name people are called by and the attendance
    sheet holds the full legal one — "Sowmya" against "Gannamaneni Sowmya",
    "Bhoomika" against "M Bhoomika" — and every one of those pairs fails a
    straight comparison while being completely unambiguous to a person.
    Requiring the registry's words to be a SUBSET of the sheet's matches all
    of them, and a match landing on two people is reported, never guessed at.
    """
    if email_is_useful and person.email:
        wanted = person.email.strip().lower()
        hit = [row for row in candidates if row["email"] == wanted]
        if hit:
            return hit
    words = set(norm(person.name).split())
    if not words:
        return []
    return [row for row in candidates if words <= row["words"]]


def read_day_workbook(cfg, day: date, people) -> dict:
    """What the attendance sheet says about each person, read with no account.

    The same answer as read_day, in the same shape, so main.py neither knows
    nor cares which of the two ran.
    """
    from io import BytesIO
    from pathlib import Path

    from openpyxl import load_workbook

    from workbook_reader import EXPORT, download

    leave_cfg = cfg.get("leave") or {}
    result = {"people": {}, "unknown": {}, "missing_names": [], "roster": [], "ambiguous": {},
              "read": False, "date_found": False, "tab": ""}
    if not leave_cfg.get("enabled", True):
        return result

    folder = (leave_cfg.get("folder") or "").strip()
    source = None
    if folder and Path(folder).is_dir():
        files = sorted(Path(folder).glob("*.xls*"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if files:
            source = files[0]
    if source is None:
        sheet_id = (leave_cfg.get("sheet_id") or "").strip()
        if not sheet_id:
            return result
        if not leave_cfg.get("allow_download", True):
            raise DocError("attendance downloads are switched off and there "
                           "is no attendance file in the folder")
        source = BytesIO(download(EXPORT.format(extract_sheet_id(sheet_id))))

    book = load_workbook(source, data_only=True)
    result["read"] = True

    palette = palette_from(cfg)
    day_first = str(cfg.get("doc", {}).get("date_order", "DMY")).upper() != "MDY"
    wanted_tab = (leave_cfg.get("tab") or "").strip()
    titles = ([wanted_tab] if wanted_tab in book.sheetnames
              else _tabs_by_likelihood(book, day))

    for title in titles:
        sheet = book[title]
        block = _block_for(_date_header_rows(sheet, day_first), day)
        if block is None:
            continue                       # not this tab — try the next one
        result["tab"], result["date_found"] = title, True
        _read_block(sheet, block, day, people, palette, result)
        return result

    result["tab"] = titles[0] if titles else ""
    return result


# A day off that is not leave: the weekend, a rostered off day. It belongs
# to neither side — somebody is not absent BECAUSE it is Sunday.
OFF_KEYS = {"OFF"}


def _leave_span(sheet, row, dates, day, palette):
    """(first leave day, last leave day, mixed?) around `day`.

    Somebody who takes Monday to Wednesday off writes nothing for three
    days. Read on the Monday that is correctly "on leave"; read on the
    Thursday and the two days behind it are counted as misses, and the
    board tells their manager they have not logged for two days. They were
    on leave, the sheet says so, and nobody did anything wrong.

    A weekend BRIDGES a run without belonging to it. Leave on Friday and
    again on Monday is one absence, not two — but it is not four days of
    leave either, and the span must not start on the Saturday. Karthika
    was the case that proved it: counting every non-working day made her
    three days of paid leave read as five, beginning on a Saturday nobody
    had taken off.

    So off days are walked THROUGH, and only real leave moves the ends or
    adds to the count. `mixed` is likewise judged on the leave days alone:
    a weekend in the middle does not make a run of paid leave "mixed".

    Bounded by the month block, which is all this sheet shows at once.
    Leave running past the end of a month is reported up to the last day
    of the block — less than the whole truth, rather than a guess at a
    month nobody has read.
    """
    ordered = sorted(dates.items(), key=lambda pair: pair[1])
    at = next((i for i, (_, when) in enumerate(ordered) if when == day), None)
    if at is None:
        return day, day, False

    def state_of(column):
        code = _argb_to_hex(sheet.cell(row, column).fill)
        if not code:
            return None
        key, _, working = classify(code, palette)
        return None if key is None else (key, working)

    here = state_of(ordered[at][0])
    # Only a day of actual LEAVE has a span. An off day is not an absence
    # to be explained, and a span starting on somebody's rostered Sunday
    # would be an odd thing to tell their manager.
    if here is None or here[1] or here[0] in OFF_KEYS:
        return day, day, False

    kinds = {here[0]}
    first = last = day

    def walk(steps):
        nonlocal first, last
        for i in steps:
            state = state_of(ordered[i][0])
            if state is None or state[1]:
                return                      # working, or nothing recorded
            if state[0] in OFF_KEYS:
                continue                    # a weekend: step over it
            kinds.add(state[0])
            when = ordered[i][1]
            first = min(first, when)
            last = max(last, when)

    walk(range(at - 1, -1, -1))
    walk(range(at + 1, len(ordered)))
    return first, last, len(kinds) > 1


def _days_between(dates, first, last, sheet=None, row=None, palette=None) -> int:
    """How many days of LEAVE the run covers.

    Counted from the sheet's own columns rather than by subtracting dates,
    and skipping the off days walked over above, so Friday-to-Monday leave
    across a weekend is two days and not four.
    """
    inside = [column for column, when in dates.items() if first <= when <= last]
    if sheet is None or row is None or palette is None:
        return len(inside)
    days = 0
    for column in inside:
        code = _argb_to_hex(sheet.cell(row, column).fill)
        if not code:
            continue
        key, _, working = classify(code, palette)
        if key is None or working or key in OFF_KEYS:
            continue
        days += 1
    return days


def _read_block(sheet, block, day: date, people, palette, result: dict) -> None:
    """One month block, once the day's column has been found inside it."""
    header_row, dates, last_row = block
    column = next(c for c, value in dates.items() if value == day)
    last_row = last_row or sheet.max_row
    first_row = header_row + 1

    name_column = _name_column_in(sheet, first_row, last_row, people)
    email_column = _email_column_near(sheet, header_row, min(dates))

    candidates = []
    for row in range(first_row, last_row + 1):
        name = " ".join(str(sheet.cell(row, name_column).value or "").split())
        email = (str(sheet.cell(row, email_column).value or "").strip().lower()
                 if email_column else "")
        if not name and not email:
            continue
        candidates.append({"row": row, "name": name, "email": email,
                           "words": set(norm(name).split())})

    # Everybody the SHEET knows about, whether or not the registry does.
    # This is the only company-wide list the system sees, and until now it
    # was only ever asked the one question — "is this registry person here?"
    # Asked the other way round it answers two more: who has joined, and
    # whose name has gone.
    result["roster"] = [{"name": c["name"], "email": c["email"]}
                        for c in candidates if c["name"] or c["email"]]

    # An address shared by two registry rows is a testing convenience, not an
    # identity — see Person.key. Matching on it would quietly merge those
    # people, so it is used only when it actually tells them apart.
    addresses = [p.email.strip().lower() for p in people if p.email]
    email_is_useful = bool(email_column) and len(set(addresses)) == len(addresses)

    for person in people:
        rows = _rows_for(person, candidates, email_is_useful)
        if len(rows) > 1:
            result["ambiguous"][person.name] = sorted(r["name"] for r in rows)
            continue
        if not rows:
            result["missing_names"].append(person.name)
            continue

        cell = sheet.cell(rows[0]["row"], column)
        code = _argb_to_hex(cell.fill)
        if not code:
            result["unknown"].setdefault("a theme colour", []).append(person.name)
            continue
        key, label, working = classify(code, palette)
        if key is None:
            if code not in BLANK:
                result["unknown"].setdefault(code, []).append(person.name)
            continue

        found = {
            "key": key, "label": label, "working": working, "colour": code,
            "note": _note_of(cell.value), "name": person.name,
        }
        if not working:
            # How long this absence runs. See _leave_span.
            first, last, mixed = _leave_span(sheet, rows[0]["row"], dates,
                                             day, palette)
            if first != last:
                found["leave_from"], found["leave_to"] = first, last
                found["leave_days"] = _days_between(
                    dates, first, last, sheet, rows[0]["row"], palette)
                found["leave_mixed"] = mixed
        result["people"][person.key] = found

    result["missing_names"].sort()
