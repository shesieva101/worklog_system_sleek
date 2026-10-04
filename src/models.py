"""Plain data shapes used across the whole script.

Everything downstream (checks, tabs, emails) works with these two objects,
so if the doc template changes you only touch reader.py.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass
class Person:
    """One row of the Registry sheet."""
    name: str
    email: str
    team: str
    manager_name: str
    manager_email: str
    doc_url: str
    active: bool = True
    tab_name: str = ""      # optional override from the Registry's Tab column
    layout: str = ""        # optional override from the Registry's Format column
    # Optional override from the Registry's "Date order" column: DMY or MDY.
    # One global setting cannot be right for everyone — 08/03/2026 is the 3rd
    # of August to one colleague and the 8th of March to the next, and only
    # they know which.
    date_order: str = ""
    # Optional override from the Registry's "Columns" column: {field: heading}
    # for a doc whose headings cannot be matched because they say one thing
    # and hold another. Abhay's sales tab records how long each task took
    # under "total talktime"; that is true of his doc and no other, so it is
    # written against his name instead of being taught to the matcher and
    # applied to all sixty-odd docs — where "total talktime" would start
    # claiming the hours column in any sheet that has one.
    column_map: dict = field(default_factory=dict)
    # Optional override from the Registry's "Year fix" column: {wrong: right}.
    # A blunt instrument, and deliberately per-person and explicit — rewriting
    # what a doc says is not something to infer. It exists because the
    # alternative was a month of somebody's work filed under the wrong year
    # while they were emailed for not having written it.
    year_fix: dict = field(default_factory=dict)
    # Optional override from the Registry's "Day ends" column. "block" means
    # a date banner covers only the first run of rows under it — for a doc
    # whose later days have lost their date headers, where the alternative is
    # every one of them landing on the last date the sheet still names.
    day_ends: str = ""
    # Which registry tab this row came from. Only interesting when the
    # registry is split by team — it is what lets a duplicated row be
    # reported as "on two tabs" rather than just "twice".
    source_tab: str = ""

    @property
    def initials(self) -> str:
        parts = [p for p in self.name.replace(".", " ").split() if p]
        return "".join(p[0].upper() for p in parts[:2]) or "?"

    @property
    def key(self) -> str:
        """A label that stays distinct even when two rows share an email.

        Email alone is NOT safe to key anything on. During testing it is
        completely normal to put one address against several people so the
        mail all lands in one inbox, and anything keyed on email then quietly
        treats those people as the same person.
        """
        return f"{self.name} <{self.email}>" if self.name else self.email


@dataclass
class Entry:
    """One person's worklog for one day, after reading their doc.

    `state` is the single most important field:
      logged      — a row exists for today and could be read
      not_logged  — the doc was read fine, but there is no row for today
      unreadable  — the doc could not be opened or the tab/columns were wrong
      on_leave    — the attendance sheet says they were not working today

    not_logged and unreadable are deliberately different. Someone whose doc
    we could not open has NOT missed a submission, and must never be
    reported as though they had.
    """
    person: Person
    day: date
    state: str = "logged"

    project: str = ""
    work: str = ""
    hours: str = ""
    # What the hours COLUMN actually held, even when it wasn't a number.
    # "blank" and "contains the word Completed" need different fixes, and
    # only one of them is the person's fault.
    hours_raw: str = ""
    status: str = ""
    blockers: str = ""
    one_liner: str = ""

    # Required columns this person's doc does not have at all. Different from
    # a blank cell: one is a template gap, the other is a person forgetting.
    missing_columns: list = field(default_factory=list)
    # True when hours came from an ETA/estimate column rather than a measured
    # one. The number is still worth having; it just isn't the same thing.
    hours_are_estimates: bool = False

    # The person's own recent working days, oldest first. Carried on the entry
    # so the email can show whether today is typical for them — a number with
    # no context ("2h") tells a manager far less than the same number beside
    # the four days before it.
    history: list = field(default_factory=list)

    # What the attendance sheet said about today: {"label": "Paid leave",
    # "key": "PAID_LEAVE", "working": False, ...}. Empty when there is no
    # attendance sheet, or no row for this person.
    leave: dict = field(default_factory=dict)

    # Which lines of the sheet today's rows came from, in order — including
    # any repeat of the day that was read but not counted. Kept so the checks
    # can see that a day's rows are not next to each other, which is what a
    # date written twice looks like from here.
    rows_at: list = field(default_factory=list)
    # The same lines as (first, last) per run, one run per place in the sheet
    # the day appears.
    blocks_at: list = field(default_factory=list)
    # How many of those runs were an exact repeat of one already counted, and
    # so were left out of the hours. Zero for every ordinary day.
    duplicate_blocks: int = 0

    problem: str = ""                     # why it was unreadable, if it was
    # Which KIND of failure, for the three the person can fix themselves:
    # "private", "not_sheets", "no_link". Blank for everything else.
    problem_kind: str = ""
    # The most recent date anywhere in their doc. Used to notice a worklog
    # being written into last year — see the reminder emails.
    latest_in_doc: Optional[date] = None
    # How many distinct days the whole doc holds. One or two, with writing
    # dated after the day being asked about, means the doc is wiped and
    # rewritten each morning rather than kept — P Sabary's EOD sheet holds
    # the current day and nothing else. Every earlier day then reads as a
    # miss, which is not what happened: the work was done and written up,
    # and then the page was cleared.
    days_in_doc: int = 0
    # An observation about today that is NOT a verdict on it. The one that
    # exists so far: the worklog tab has nothing for today, but another tab
    # in the same doc does. That is not a flag — the person may well have
    # missed their worklog — but it is the single most useful thing anyone
    # chasing them could be told, and without it the board says "nothing
    # logged" about somebody whose day is sitting in the next tab along.
    note: str = ""
    flags: list = field(default_factory=list)   # list[Flag]

    @property
    def is_logged(self) -> bool:
        return self.state == "logged"

    @property
    def is_off(self) -> bool:
        """Not working today — leave, or a rostered off day.

        Kept apart from not_logged everywhere: somebody on approved leave has
        not missed anything, and must never be counted, flagged or nudged as
        though they had.
        """
        return self.state == "on_leave"

    @property
    def not_working(self) -> bool:
        """This was not a working day for them — whether or not they wrote.

        `is_off` is the narrower fact: a not-working day with an EMPTY doc.
        Somebody who writes a row on their leave day keeps their entry, and
        rightly so — a half day, a handover note, or simply "ON LEAVE" typed
        into the sheet so their manager can see why the row is blank. Their
        state stays "logged", and every guard that asked `is_off` therefore
        treated them as an ordinary working day: Pooja was on unpaid leave,
        said so in her own sheet, and was emailed to ask where her hours
        were. Leave is leave, and nobody on it is chased for a figure.
        """
        return self.is_off or bool(self.leave)

    @property
    def leave_label(self) -> str:
        """The KIND of leave, and nothing else.

        Deliberately bare, because the run counts leave by this string: put
        the dates in it and every person lands in a bucket of their own and
        the tally becomes a list. Anything shown to a human uses
        leave_detail below.
        """
        return str((self.leave or {}).get("label") or "Not working")

    @property
    def leave_span(self) -> str:
        """"28 Sep – 30 Sep (3 days)", when the absence runs past one day.

        Empty for a single day: "Unpaid leave · 29 Sep – 29 Sep" is noise,
        and the date is already at the top of the page.
        """
        info = self.leave or {}
        first, last = info.get("leave_from"), info.get("leave_to")
        if not first or not last or first == last:
            return ""
        days = info.get("leave_days") or 0
        span = f"{first:%d %b} – {last:%d %b}"
        return f"{span} ({days} days)" if days > 1 else span

    @property
    def leave_detail(self) -> str:
        """What a person reading the board should see.

        The kind of leave either way — that was asked for and it is what
        anyone wants to know first — and the dates as well when the absence
        runs past a single day, so that two blank days read as one absence
        rather than two failures.

        When the run is not all the same kind of leave, the dates are
        introduced by "on leave" instead of carrying the day's own label
        across them: three days that were sick, sick and unpaid are not
        three days of sick leave, and the board must not say they were.
        """
        label = self.leave_label
        span = self.leave_span
        if not span:
            return label
        if (self.leave or {}).get("leave_mixed"):
            return f"{label} · on leave {span}"
        return f"{label} · {span}"

    @property
    def worst_severity(self) -> int:
        """3 = critical, 2 = warning, 1 = fine. Used for sorting."""
        if not self.flags:
            return 1
        return max(f.severity for f in self.flags)

    @property
    def summary_line(self) -> str:
        if self.state == "on_leave":
            return f"Not working — {self.leave_detail}"
        if self.state == "not_logged":
            return "Not logged"
        if self.state == "unreadable":
            return f"Could not read the doc — {self.problem}"
        return self.one_liner or self.work or ""


@dataclass
class Flag:
    code: str          # NOT_LOGGED, INCOMPLETE, REPEAT, BLOCKED, MISSED_STREAK, UNREADABLE
    label: str         # short human text, e.g. "blocked · 3rd day"
    severity: int      # 3 critical, 2 warning
    detail: str = ""   # optional longer explanation

    @property
    def is_critical(self) -> bool:
        return self.severity >= 3