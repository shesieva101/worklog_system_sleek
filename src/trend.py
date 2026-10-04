"""The last fortnight, in one line.

The board answers "what happened today". It cannot answer "is this getting
better or worse", which is the only question worth asking of a habit — and a
habit is what the One Stop Doc is. One bad Tuesday means nothing; four bad
Tuesdays in a row is the whole story, and today's email has never been able
to show it.

Everything here comes out of the Archive tab, which already holds one row per
person per day. Nothing new is recorded and nothing new is asked of anybody.

Two distinctions matter more than they look:

  * a day the script did NOT RUN is not a day when nobody logged. Drawing a
    zero for a Sunday the job never woke up on would say the company
    collapsed at the weekend. Those days come back with share = None and are
    drawn as a gap.
  * somebody on LEAVE is not somebody who missed. They are taken out of both
    halves of the fraction, exactly as they are on the board.
"""

from datetime import date, timedelta

from render import ARCHIVE_HEADERS

DATE_AT = ARCHIVE_HEADERS.index("Date")
TEAM_AT = ARCHIVE_HEADERS.index("Team")
MANAGER_AT = ARCHIVE_HEADERS.index("Manager")
STATE_AT = ARCHIVE_HEADERS.index("State")

# States that mean "this person was expected to log today". Leave and off
# days are not here, so they never count against a day's share.
EXPECTED = {"logged", "not_logged", "unreadable", "no_row"}
AWAY = {"on_leave"}

DEFAULT_DAYS = 14


def _as_date(text):
    try:
        return date.fromisoformat(str(text).strip()[:10])
    except (ValueError, TypeError):
        return None


def _same(a, b) -> bool:
    return str(a or "").strip().lower() == str(b or "").strip().lower()


def summarise(rows, upto: date, days: int = DEFAULT_DAYS,
              manager: str = "", team: str = "", off_days=()) -> list[dict]:
    """One entry per calendar day, oldest first, ending on `upto`.

    `rows` is the Archive tab without its header — a list of lists, exactly
    as it comes back from the sheet. Short rows and junk dates are ignored
    rather than raising: this draws a decoration on an email, and must never
    be the reason the email fails to send.

    Pass `manager` (their email, as the Archive records it) or `team` to get
    that group's own fortnight. A manager's page showing the whole company's
    numbers would be answering a question they did not ask.

    `off_days` are company holidays. The job does not run on one, so the day
    has no rows — which without this would draw as a gap, the same mark the
    graph uses for a night the job broke. A holiday is a day nobody was
    meant to write anything, so it is drawn like a Sunday instead.
    """
    off_days = set(off_days or ())
    counts: dict[date, dict] = {}
    for row in rows or []:
        if not row or len(row) <= STATE_AT:
            continue
        if manager and not _same(row[MANAGER_AT], manager):
            continue
        if team and not _same(row[TEAM_AT], team):
            continue
        when = _as_date(row[DATE_AT])
        if when is None:
            continue
        state = str(row[STATE_AT] or "").strip().lower()
        day_counts = counts.setdefault(when, {"logged": 0, "expected": 0,
                                              "away": 0})
        if state in AWAY:
            day_counts["away"] += 1
            continue
        if state in EXPECTED:
            day_counts["expected"] += 1
            if state == "logged":
                day_counts["logged"] += 1

    series = []
    for step in range(days - 1, -1, -1):
        when = upto - timedelta(days=step)
        found = counts.get(when)
        expected = found["expected"] if found else 0
        logged = found["logged"] if found else 0
        # A day with rows but nobody expected — a public holiday, or everyone
        # on leave — is a real day with nothing to measure, not a gap.
        share = (logged / expected) if expected else None
        series.append({
            "date": when,
            "logged": logged,
            "expected": expected,
            "away": found["away"] if found else 0,
            "share": share,
            "ran": bool(found),
            "weekend": when.weekday() >= 5 or when in off_days,
            "holiday": when in off_days,
        })
    return series


def average(series) -> float | None:
    """The share across the whole stretch — people, not days.

    Averaging the daily percentages would let a Saturday with one person on
    it weigh as much as a Wednesday with sixty. Add the fractions up instead.
    """
    logged = sum(d["logged"] for d in series)
    expected = sum(d["expected"] for d in series)
    return (logged / expected) if expected else None


def best_and_worst(series):
    """The strongest and weakest days that actually ran, for the caption."""
    real = [d for d in series if d["share"] is not None]
    if not real:
        return None, None
    return (max(real, key=lambda d: d["share"]),
            min(real, key=lambda d: d["share"]))


# --------------------------------------------------- what the panel is given
#
# The attachments draw their own chart and their own map in the browser, so
# what they need from here is data, not markup: a fortnight of days with the
# names behind each one, and a person-by-person reading of the same stretch.
#
# It all comes out of the Archive, which already carries the name, the team,
# the manager, the state, the hours and the doc link on every row.

NAME_AT = ARCHIVE_HEADERS.index("Name")
HOURS_AT = ARCHIVE_HEADERS.index("Hours")
DOC_AT = ARCHIVE_HEADERS.index("Doc URL")

MAP_WINDOW = 10          # working days behind the across-axis of the map


def _hours(text):
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if 0 < value < 24 else None


def _initials(name):
    parts = [p for p in str(name or "").replace(".", " ").split() if p]
    return "".join(p[0].upper() for p in parts[:2]) or "?"


def _keep(row, manager, team):
    if not row or len(row) <= STATE_AT:
        return False
    if manager and not _same(row[MANAGER_AT], manager):
        return False
    if team and not _same(row[TEAM_AT], team):
        return False
    return True


def insight(rows, upto: date, days: int = DEFAULT_DAYS,
            manager: str = "", team: str = "", off_days=()) -> dict:
    """Everything the panel draws, in one JSON-ready dictionary.

    Two halves, both from the same rows:

      days   — the fortnight, each with the NAMES behind its number, so that
               clicking a bar can answer "who?" instead of only "how many".
      people — one entry per person: how many of the last ten working days
               they logged, and what they average on the days they do. That
               pair is the map's two axes.

    A person who was on leave is missing from neither list and counted in
    neither: they are recorded as away, which is the honest third answer.
    """
    series = summarise(rows, upto, days, manager, team, off_days)
    earliest = series[0]["date"] if series else upto

    who: dict[date, dict] = {}
    for row in rows or []:
        if not _keep(row, manager, team):
            continue
        when = _as_date(row[DATE_AT])
        if when is None or when < earliest or when > upto:
            continue
        state = str(row[STATE_AT] or "").strip().lower()
        bucket = {"logged": "logged", "not_logged": "missed",
                  "no_row": "missed", "unreadable": "broken",
                  "on_leave": "away"}.get(state)
        if not bucket:
            continue
        lists = who.setdefault(when, {"logged": [], "missed": [],
                                      "broken": [], "away": []})
        name = str(row[NAME_AT] or "").strip()
        if name:
            lists[bucket].append(name)

    days_out = []
    for entry in series:
        lists = who.get(entry["date"], {})
        days_out.append({
            "date": entry["date"].isoformat(),
            "label": entry["date"].strftime("%a %d %b"),
            "share": entry["share"],
            "logged": entry["logged"],
            "expected": entry["expected"],
            "away": entry["away"],
            "ran": entry["ran"],
            "weekend": entry["weekend"],
            "who": {key: sorted(lists.get(key, []))
                    for key in ("logged", "missed", "broken", "away")},
        })

    return {"days": days_out, "span": days,
            "people": _people(rows, upto, manager, team),
            "window": MAP_WINDOW}


def _people(rows, upto: date, manager: str, team: str) -> list[dict]:
    """One reading per person over the last MAP_WINDOW working days.

    Weekends are skipped rather than counted as misses — a five-day week
    would otherwise put everybody who does not work Saturdays in the corner
    reserved for people who have stopped logging.
    """
    window, cursor = [], upto + timedelta(days=1)
    while len(window) < MAP_WINDOW:
        cursor -= timedelta(days=1)
        if cursor.weekday() < 5:
            window.append(cursor)
    span = set(window)

    found: dict[str, dict] = {}
    for row in rows or []:
        if not _keep(row, manager, team):
            continue
        when = _as_date(row[DATE_AT])
        name = str(row[NAME_AT] or "").strip()
        if when is None or not name or when not in span:
            continue
        person = found.setdefault(name, {
            "name": name, "initials": _initials(name),
            "team": str(row[TEAM_AT] or "").strip(),
            "doc": str(row[DOC_AT] or "").strip() if len(row) > DOC_AT else "",
            "logged": 0, "possible": 0, "hours": 0.0, "hoursDays": 0,
            "today": "",
        })
        state = str(row[STATE_AT] or "").strip().lower()
        if when == upto:
            person["today"] = state
        if state in AWAY:
            continue
        if state in EXPECTED:
            person["possible"] += 1
            if state == "logged":
                person["logged"] += 1
                hours = _hours(row[HOURS_AT]) if len(row) > HOURS_AT else None
                if hours is not None:
                    person["hours"] += hours
                    person["hoursDays"] += 1

    out = []
    for person in found.values():
        person["avgHours"] = (round(person["hours"] / person["hoursDays"], 2)
                              if person["hoursDays"] else None)
        person["rate"] = (person["logged"] / person["possible"]
                          if person["possible"] else None)
        del person["hours"], person["hoursDays"]
        # Somebody whose every day in the window was leave has no reading,
        # and putting them at the origin would libel them.
        if person["possible"]:
            out.append(person)
    return sorted(out, key=lambda p: p["name"])