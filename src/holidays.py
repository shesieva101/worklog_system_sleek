"""Company holidays — days nobody is expected to write a worklog.

The attendance sheet records who took leave. A public holiday is different:
nobody asked for it, nobody marks it, and there is nothing in anybody's doc
to read. Left alone, the evening job treats a holiday as sixty-five people
who all forgot, and sends every manager a page of red.

So holidays are kept in a plain file next to people.csv, edited the same
way, with no Google account and no code change:

    Date,Holiday,Applies to,Except
    2026-09-07,Labor Day (US),,Riya; Arjun
    2026-10-02,Gandhi Jayanti,India,
    2026-12-25,Christmas,Programming; Aakash,

`Applies to` and `Except` are the useful part, and they work from opposite
ends. `Applies to` left empty means everybody; filled in, it is a list —
separated by semicolons or commas — of TEAM names or PERSON names, matched
loosely enough that "programming" finds the Programming team and a first
name finds the person. `Except` names whoever is working THROUGH the day,
which is usually the shorter list: a holiday for the full-time staff with
two interns still on shift is one cell, where writing out the other sixty
names would be a maintenance job forever.

Two things follow from a day being a holiday:

  * the people it covers are marked as not working, exactly as leave does,
    so they are not counted, flagged or chased
  * if it covers EVERYONE, the run stops before a single doc is opened —
    same as a weekend

Nothing here decides policy; it reports what the file says. main.py decides
what that means for the evening.
"""

import csv
from datetime import date, datetime
from pathlib import Path

from reader import norm, parse_date

DEFAULT_FILE = "holidays.csv"

# Column headings, matched loosely: people rename these.
DATE_NAMES = ("date", "day", "when")
NAME_NAMES = ("holiday", "name", "occasion", "reason", "description")
WHO_NAMES = ("applies to", "appliesto", "who", "teams", "team", "people",
             "applies", "for")
# The other way round, for the far more common shape: everyone is off EXCEPT
# the few still on shift. "Labor Day, except the interns" is one cell; the
# same thing written out as sixty names is a maintenance job forever.
EXCEPT_NAMES = ("except", "excluding", "not", "still working", "exceptions",
                "but not")


class Holiday:
    """One row of the file."""

    def __init__(self, when: date, name: str, who: list, unless=()):
        self.when = when
        self.name = name or "Company holiday"
        # Empty means everybody. Kept normalised so matching is not a
        # question of who typed a capital letter.
        self.who = [norm(w) for w in who if norm(w)]
        # Named here, a person or team is working THROUGH the holiday.
        self.unless = [norm(w) for w in unless if norm(w)]

    @property
    def everyone(self) -> bool:
        return not self.who

    def _names(self, person) -> set:
        found = {norm(getattr(person, "team", "")),
                 norm(getattr(person, "name", "")),
                 norm(str(getattr(person, "name", "")).split()[0])
                 if getattr(person, "name", "") else ""}
        found.discard("")
        return found

    def covers(self, person) -> bool:
        """Is this person off on this holiday?"""
        names = self._names(person)
        if self.unless and (names & set(self.unless)):
            return False              # working through it
        if self.everyone:
            return True
        return bool(names & set(self.who))

    def __repr__(self):                                   # pragma: no cover
        return f"<Holiday {self.when} {self.name!r} {self.who or 'everyone'}>"


def _pick(headers, wanted):
    for i, cell in enumerate(headers):
        if norm(cell) in wanted:
            return i
    return None


def load(path=DEFAULT_FILE, day_first=True) -> list:
    """Read the holidays file. A missing file is not an error.

    Holidays are optional. A company that keeps no list simply has no
    holidays as far as this job is concerned, and the evening runs exactly
    as it did before the file existed.
    """
    source = Path(path)
    if not source.exists():
        return []

    # utf-8-sig: Excel writes a byte-order mark, and without this the first
    # heading comes back as "﻿Date" and matches nothing.
    with source.open(newline="", encoding="utf-8-sig") as handle:
        rows = [r for r in csv.reader(handle) if any(str(c).strip() for c in r)]
    if not rows:
        return []

    headers = rows[0]
    at_date = _pick(headers, DATE_NAMES)
    if at_date is None:
        raise RuntimeError(
            f"{source} has no Date column. The first row should read: "
            f"Date,Holiday,Applies to")
    at_name = _pick(headers, NAME_NAMES)
    at_who = _pick(headers, WHO_NAMES)
    at_unless = _pick(headers, EXCEPT_NAMES)

    out = []
    for row in rows[1:]:
        def cell(index):
            return (str(row[index]).strip()
                    if index is not None and index < len(row) else "")

        raw = cell(at_date)
        when = parse_date(raw, day_first)
        if when is None:
            # A row nobody can read is worse than no row, because it looks
            # like the holiday is covered when it is not.
            raise RuntimeError(
                f"{source}: {raw!r} is not a date I can read. Use "
                f"2026-09-07, or the way your docs write dates.")
        def listed(index):
            return [part for chunk in cell(index).replace(";", ",").split(",")
                    for part in [chunk.strip()] if part]

        out.append(Holiday(when, cell(at_name), listed(at_who),
                           listed(at_unless)))
    return out


def on(day: date, holidays) -> list:
    """Every holiday falling on this day."""
    return [h for h in holidays or [] if h.when == day]


def who_is_off(day: date, people, holidays) -> dict:
    """{person.key: {"working": False, "label": ...}} for those off today.

    Shaped exactly like the attendance sheet's own answer, so main.py can
    treat a holiday and a day of leave the same way and nothing downstream
    needs to learn a new word.
    """
    today = on(day, holidays)
    if not today:
        return {}
    off = {}
    for person in people or []:
        for holiday in today:
            if holiday.covers(person):
                off[person.key] = {"working": False,
                                   "label": holiday.name,
                                   "holiday": True}
                break
    return off


def everybody_off(day: date, people, holidays):
    """The holiday covering the WHOLE roster today, or None.

    Used to stop the run before any doc is opened. A holiday that covers
    only part of the company is not this: the rest are working and their
    managers still want their evening.
    """
    today = on(day, holidays)
    if not today or not people:
        return None
    off = who_is_off(day, people, holidays)
    if len(off) < len(people):
        return None
    return " and ".join(dict.fromkeys(h.name for h in today))


def describe(day: date, holidays) -> str:
    """'Labor Day (US)' or '' — for printing and for the email footer."""
    return " and ".join(dict.fromkeys(h.name for h in on(day, holidays)))


def dates(holidays) -> set:
    """Just the days, for the graphs — a holiday should look like a
    weekend on the trend, not like a day the whole company forgot."""
    return {h.when for h in holidays or []}


def starter(path=DEFAULT_FILE) -> Path:                   # pragma: no cover
    """Write an example file, so the first one never has to be typed blind."""
    source = Path(path)
    if source.exists():
        return source
    source.write_text(
        "Date,Holiday,Applies to\n"
        f"{date.today().isoformat()},Example — delete this row,\n",
        encoding="utf-8")
    return source