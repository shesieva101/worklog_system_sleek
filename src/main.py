"""One Stop Worklog — the evening job.

    python src/main.py --dry-run              # sample data, no Google, no email
    python src/main.py --no-email             # real sheets, but write emails to a file
    python src/main.py                        # the real thing
    python src/main.py --date 2026-08-24      # re-run a missed night

A dry run reads sample_data/ and writes everything to out/ instead of
sending it, so you can see exactly what would happen before it happens.
"""

import argparse
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

# Windows consoles still default to a code page that has no arrow or en dash,
# and a print() is a poor place to discover that. Ask for UTF-8 and carry on
# if the platform doesn't offer it.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import attendance as attendance_sheet
import board_page
import checks
import digest_page
import holidays as holiday_list
import reader as reader_module
import leavers
import registry
import render
import trend
from mailer import FileMailer, Redirector, SendOnlyTo, SmtpMailer
from models import Person
from reader import GoogleReader, SampleReader
from workbook_reader import WorkbookReader
from writer import FileWriter, GoogleWriter


def load_config(path="config.yaml"):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def load_env(path=".env"):
    """Read a local .env file into the environment, if one exists.

    Only used when running on your own machine. On GitHub the same values
    arrive as encrypted repository Secrets, and there is no .env file at all.

    Anything already set in the real environment wins, so an exported variable
    always beats the file.
    """
    env_file = Path(path)
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def google_service():
    """Read/write access for the ops account. No billing account is attached
    to the Cloud project, so this cannot generate a charge."""
    import socket

    # Without a ceiling a single stalled connection can hold up the whole
    # evening's run. Ninety seconds is far longer than any healthy request
    # and still short enough that the retry in reader._execute gets its turn.
    socket.setdefaulttimeout(90)

    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    creds = service_account.Credentials.from_service_account_file(
        "credentials.json",
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def _initials(name: str) -> str:
    parts = [p for p in (name or "").replace(".", " ").split() if p]
    return "".join(p[0].upper() for p in parts[:2]) or "?"


def manager_profiles(cfg) -> dict:
    """What config knows about the managers: {email or name: {name, doc}}.

    `manager_docs` used to be email -> URL, and a bare URL still means
    exactly that. A mapping in its place adds the manager's real NAME, which
    nothing else in the system has:

        manager_docs:
          praneeth@sievanetworks2.com:
            name: "Pittu Sai Praneeth"
            doc: "https://docs.google.com/..."

    The registry cannot supply it. Its Manager column holds whatever each
    person typed into their own row — "Praneeth" — and that shorthand is
    fine for matching a team to its manager but wrong on HR's board, which
    is a record and should carry the person's full name.

    Keyed by lowercased email AND by lowercased name, because a registry's
    Manager Email column is not always filled in.
    """
    out = {}
    for key, value in ((cfg or {}).get("manager_docs") or {}).items():
        key = str(key or "").strip().lower()
        if not key:
            continue
        if isinstance(value, dict):
            doc = str(value.get("doc") or value.get("url")
                      or value.get("doc_url") or "").strip()
            name = str(value.get("name") or "").strip()
        else:
            doc, name = str(value or "").strip(), ""
        out[key] = {"name": name, "doc": doc}
        # A profile given under the email is reachable by name too, so a
        # registry with no Manager Email column still finds it.
        if name and name.lower() not in out:
            out[name.lower()] = out[key]
    return out


def _member(entry) -> dict:
    """One person, flattened for the email.

    The email is given plain dictionaries rather than Entry objects on
    purpose: HR's card needs a person's doc link and today's state and
    nothing else, and a flat shape is far easier to test and to change.
    """
    return {
        "name": entry.person.name,
        "initials": entry.person.initials,
        "doc_url": entry.person.doc_url,
        "hours": entry.hours,
        "one_liner": entry.one_liner if entry.is_logged else "",
        "state": entry.state,   # logged | not_logged | unreadable | on_leave
        # Set whenever the day was not a working one, INCLUDING for somebody
        # who wrote a line on it anyway — that is the only thing that tells
        # HR's card the difference between a blank day and a leave day.
        "leave": entry.leave_detail if entry.not_working else "",
        "flags": [f.label for f in entry.flags],
        # WHY the doc could not be read. The manager's email has carried this
        # from the start; HR's board did not, so twenty-five cards all said
        # "Doc could not be read" and every one of them looked like the same
        # fault. They are not: some people have no link in the registry at
        # all, some links are a Form or a OneDrive file rather than a sheet,
        # and some sheets are simply not shared. Those are three different
        # afternoons' work, and the board is where somebody decides which to
        # spend, so it has to say which is which.
        "problem": entry.problem,
        # WHICH failure, so the board can say "the link no longer works" —
        # a different job, for a different person, from "it is not shared".
        "problem_kind": getattr(entry, "problem_kind", ""),
        # An observation that is not a verdict — so far, "their worklog tab
        # is empty today but another tab in the doc has today's rows".
        "note": entry.note,
        "is_manager": False,
    }


def build_team_rows(entries, people, cfg=None, manager_entries=None):
    """Collapse everyone into one row per team — HR's whole daily view.

    Each row also carries the team's people, so the board can open out into a
    card per member. The manager belongs on that list too, and often has no
    worklog row of their own, so they are looked up in the registry by email
    (falling back to name) and added if they are not already there.

    A manager who keeps a worklog anyway has nowhere to declare it — being in
    the registry would mean being expected to file a row here, which they are
    not. So config's manager_docs supplies the link and their full name, and
    `manager_entries` carries what was actually read out of that doc, so
    their card shows a real figure instead of a link and a blank.

    A manager who wrote nothing still reads "Manages this team", never
    "nothing logged": they were not asked to file, so there is no miss.
    """
    by_team = {}
    profiles = manager_profiles(cfg)
    read = {str(k).strip().lower(): v
            for k, v in (manager_entries or {}).items()}
    for entry in entries:
        by_team.setdefault(entry.person.team, []).append(entry)

    registry_by_email, registry_by_name = {}, {}
    for person in people or []:
        if person.email:
            registry_by_email.setdefault(person.email.strip().lower(), person)
        if person.name:
            registry_by_name.setdefault(person.name.strip().lower(), person)

    rows = []
    for team in sorted(by_team):
        team_entries = by_team[team]
        logged = sum(1 for e in team_entries if e.is_logged)
        # People who were not working are not part of the day's expectation.
        # Counting them in the denominator would show a full team as 8/9 and
        # send HR looking for a miss that never happened.
        off = sum(1 for e in team_entries if e.is_off)
        expected = len(team_entries) - off

        # Everything worth HR's attention, kept as a LIST. Joining it into one
        # string here would leave the email no way to put each item on its own
        # line, which is most of what made the old board hard to read.
        needs, critical, named = [], False, set()
        for e in sorted(team_entries, key=lambda e: -e.worst_severity):
            for flag in e.flags:
                if flag.is_critical:
                    critical = True
                    named.add(e.person.key)
                    needs.append(f"{e.person.name} — {flag.label}")
        # A team can be short of a full house without anyone carrying a
        # critical flag — an unreadable doc is a setup problem, not a miss.
        # The card still says the team needs HR, so it has to say why.
        for e in sorted(team_entries, key=lambda e: e.person.name.lower()):
            if e.is_logged or e.is_off or e.person.key in named:
                continue
            why = ("doc could not be read" if e.state == "unreadable"
                   else "nothing logged")
            needs.append(f"{e.person.name} — {why}")
        if len(needs) > 4:
            needs = needs[:4] + [f"+{len(needs) - 4} more"]

        def full_name(name, email):
            """A manager's name as HR should see it, not as the registry has it."""
            profile = (profiles.get((email or "").strip().lower())
                       or profiles.get((name or "").strip().lower()) or {})
            return profile.get("name") or name

        managers = {full_name(e.person.manager_name, e.person.manager_email)
                    for e in team_entries if e.person.manager_name}

        # --- the people, for the card view -----------------------------------
        members = [_member(e) for e in
                   sorted(team_entries, key=lambda e: e.person.name.lower())]
        by_name = {m["name"].strip().lower(): m for m in members}

        seen = set()
        for entry in team_entries:
            email = (entry.person.manager_email or "").strip().lower()
            name = (entry.person.manager_name or "").strip()
            if not name and not email:
                continue
            if (name.lower(), email) in seen:
                continue
            seen.add((name.lower(), email))

            # Already on the team as one of its own rows — mark, don't repeat.
            existing = by_name.get(name.lower())
            if existing is None and email:
                person = registry_by_email.get(email)
                if person and person.name.strip().lower() in by_name:
                    existing = by_name[person.name.strip().lower()]
            if existing is not None:
                existing["is_manager"] = True
                continue

            person = registry_by_email.get(email) or registry_by_name.get(name.lower())
            profile = (profiles.get(email) or profiles.get(name.lower()) or {})
            # The registry's own row wins, then config's full name, then the
            # shorthand in somebody's Manager column — which is all we have
            # for a manager nobody has written down properly anywhere.
            shown = (person.name if person else "") or profile.get("name") or name

            # What their own doc said today, if it was read at all. Only a
            # day they actually logged puts a figure on the card: an empty
            # day, an unreadable doc and a manager with no doc at all are
            # one thing here — somebody who was never expected to file.
            got = read.get(email) or read.get(name.lower())
            logged_today = got is not None and got.is_logged
            members.append({
                "name": shown,
                "initials": _initials(shown),
                "doc_url": ((person.doc_url if person else "")
                            or profile.get("doc") or ""),
                "hours": got.hours if logged_today else "",
                "one_liner": got.one_liner if logged_today else "",
                # Not "not_logged": the manager was never expected to file a
                # row here, and showing them as a miss would be a lie.
                "state": "logged" if logged_today else "no_row",
                "flags": [],
                "is_manager": True,
            })

        # Anyone who needs chasing comes first, worst first, exactly as in
        # the manager's email: nothing logged, then a doc that could not be
        # read, then a day worth a look, then the people who are fine. The
        # manager is only pinned to the front of whichever group they land
        # in — HR opens a team to find a problem, not to admire the roster.
        order = {"not_logged": 0, "unreadable": 1}

        def rank(member):
            state = member["state"]
            if state in order:
                return order[state]
            if state == "logged" and member["flags"]:
                return 2
            return 3 if state == "logged" else 4      # 4 = manager, no row
        members.sort(key=lambda m: (rank(m), not m["is_manager"],
                                    m["name"].lower()))

        rows.append({
            "team": team,
            "logged": logged,
            "total": expected,
            "off": off,
            "manager": ", ".join(sorted(managers)),
            "needs_list": needs,
            "needs": "; ".join(needs),      # kept for the CSV/dry-run output
            "critical": critical or logged < expected,
            "members": members,
        })
    return rows



def missing_days(history, day: date, cfg, window: int, off_days=()) -> list:
    """Days inside the window that the Archive has no rows for at all.

    A day is only "missed" if the job was supposed to run and did not. Four
    things are therefore left alone:

      * weekends, when the config skips them outright. On a QUIET weekend
        they are repaired like any other day: the Archive row is what says
        whether anybody worked that Saturday, and it is written whether or
        not an email went out
      * company holidays, which are weekends with a name — chasing one is
        exactly the mistake the holidays file exists to prevent, and it
        would be a worse one three days later
      * anything before the Archive's own first date — the system did not
        exist yet, and backfilling to the dawn of the company would open
        sixty docs a hundred times over
      * today, which is about to be done properly anyway
    """
    off_days = set(off_days or ())
    if window <= 0:
        return []

    seen, earliest = set(), None
    for row in history or []:
        if not row:
            continue
        stamp = str(row[0]).strip()[:10]
        try:
            when = date.fromisoformat(stamp)
        except ValueError:
            continue
        seen.add(when)
        earliest = when if earliest is None else min(earliest, when)

    # Nothing in the Archive means a first run, not a hundred missed days.
    if earliest is None:
        return []

    # The window counts days the job SHOULD have run, not calendar days.
    # Otherwise a Monday looking back five days only reaches Wednesday, and
    # a Friday missed over a long weekend is never noticed.
    skip_weekends = weekend_mode(cfg) == "skip"
    out, step, checked = [], 0, 0
    while checked < window and step < window * 3 + 7:
        step += 1
        when = day - timedelta(days=step)
        if skip_weekends and when.weekday() >= 5:
            continue
        if when in off_days:
            continue
        checked += 1
        if when < earliest or when in seen:
            continue
        out.append(when)
    return sorted(out)


def read_attendance(cfg, when: date, people, service) -> dict:
    """The attendance sheet for one day, by whichever route is configured.

    Split out because the catch-up used to ask Google directly and give up
    when there was no account — which is the normal setup here. Every day it
    repaired therefore went into the Archive with nobody on leave, and the
    settling of a pending day, which is ENTIRELY about what the sheet says,
    would have had nothing to read.
    """
    empty = {"people": {}, "unknown": {}, "missing_names": [], "read": False,
             "date_found": False, "tab": ""}
    leave_cfg = cfg.get("leave") or {}
    by_download = str(leave_cfg.get("source", "google")).lower() == "workbook"
    try:
        if by_download:
            return attendance_sheet.read_day_workbook(cfg, when, people)
        if service is not None:
            return attendance_sheet.read_day(service, cfg, when, people)
    except Exception:                                         # noqa: BLE001
        return empty
    return empty


def fill_in(when: date, people, reader, writer, service, cfg,
            holidays=()) -> list:
    """Read one missed day, write it to the Archive, and hand back the day.

    Two deliberate omissions. No nudge is sent: telling somebody off on
    Thursday for a Tuesday is worse than saying nothing. And the Today tab is
    not touched — Today means today, and overwriting it with a day from last
    week would be a bigger fault than the one being repaired.

    What IS reported is the day itself, at the top of the next morning's
    boards. A repaired record nobody was told about is a record nobody acts
    on, and the whole reason a day went missing is that no email arrived.
    """
    leave = read_attendance(cfg, when, people, service)

    lookback = max(cfg["checks"]["repeat_lookback_entries"],
                   cfg["checks"].get("streak_lookback_days", 60))
    entries = []
    for person in people:
        entry = reader.entry_for(person, when)
        # Leave first, then a named holiday, then the plain fact that it
        # was a Saturday — least specific last. Without the weekend here, a
        # quiet Saturday repaired on Tuesday would go into the Archive as
        # sixty people who all forgot.
        mark_not_working(entry, leave["people"].get(person.key)
                         or holiday_list.who_is_off(when, [person], holidays)
                         .get(person.key)
                         or weekend_off(when, [person], cfg).get(person.key))
        checks.run_all(entry, reader.history_for(person, before=when,
                                                 limit=lookback), cfg)
        entries.append(entry)

    writer.append_archive(render.archive_rows(entries), when)
    if leave.get("read") and hasattr(writer, "write_leave"):
        try:
            rows = attendance_sheet.leave_rows(leave, people, when)
            if rows:
                writer.write_leave(rows, when)
        except Exception:                                     # noqa: BLE001
            pass
    return entries


def pending_days(history, day: date, cfg) -> list:
    """Past days the Archive is still holding open, waiting on attendance.

    A day is written as `pending` for anybody the attendance sheet had no
    colour for on the 1st or 2nd of a month. That sheet gets filled in over
    the following day or two — later when the deadline falls on a weekend and
    is extended — so the answer arrives after the run that needed it.

    Rather than model the deadline, which changes, this simply looks for the
    days still waiting and tries them again. When the sheet has been filled
    in they settle; when it has not, they stay open and are tried once more
    tomorrow. Nothing has to know when the deadline actually was.
    """
    window = int((cfg.get("leave") or {}).get("settle_lookback_days", 7) or 0)
    if window <= 0:
        return []
    at_date = render.ARCHIVE_HEADERS.index("Date")
    at_state = render.ARCHIVE_HEADERS.index("State")
    found = set()
    for row in history or []:
        if not row or len(row) <= at_state:
            continue
        if str(row[at_state]).strip().lower() != PENDING:
            continue
        try:
            when = date.fromisoformat(str(row[at_date]).strip()[:10])
        except ValueError:
            continue
        if when >= day or (day - when).days > window:
            continue
        found.add(when)
    return sorted(found)


def settle_day(when: date, people, reader, writer, service, cfg,
               holidays=(), mailer=None, company="") -> tuple:
    """Try a pending day again, now the attendance sheet may have been filled.

    Returns (entries, settled, still_pending). `settled` is the people whose
    day finally has an answer — and, for whoever turns out to have been
    WORKING and to have written nothing, this is the moment they are chased.
    That email is late by a day or two and says so; the alternative was to
    send it on the night to everybody, including the people on leave, which
    is the whole reason the day was held open.
    """
    entries = fill_in(when, people, reader, writer, service, cfg, holidays)
    attendance = read_attendance(cfg, when, people, service)
    still = mark_attendance_pending(entries, when, attendance, cfg)
    held = {e.person.key for e in still}

    settled = [e for e in entries
               if e.state == "not_logged" and e.person.key not in held]
    if mailer is not None and cfg["email"].get("send_settled_reminders", True):
        for entry in settled:
            subject, html = render.nudge_email(
                entry.person, when, company, late=True,
                notices=render.doc_notices(entry, today=when))
            mailer.send([entry.person.email], subject, html)
    return entries, settled, still


def short_logged_days(history, day: date, cfg) -> list:
    """Past days archived as `logged` but with barely any hours on them.

    The catch-up above only repairs days the Archive has NO rows for; a day
    that already has a row is taken as done. That leaves the doc written up
    late uncorrected. A night-shift worker opens the day with a one-line
    "checking mail" entry of a few minutes; the morning run reads yesterday
    while that is all there is and files the day as logged with 0.08h; the
    real hours are written up afterwards and never read, because the day is
    no longer empty.

    So a day logged with less than `reread_below_hours` against anyone, inside
    the window, is handed back to be read again. Like pending_days this simply
    keeps trying within the window rather than modelling when a doc is
    "finished" — a day that genuinely only held a few minutes is read a few
    more times and then falls out of the window, which costs a read and
    changes nothing.
    """
    run = cfg.get("run") or {}
    if not run.get("reread_short_days", True):
        return []
    window = int(run.get("reread_days", 7) or 0)
    if window <= 0:
        return []
    below = float(run.get("reread_below_hours", 1.0) or 0)
    at_date = render.ARCHIVE_HEADERS.index("Date")
    at_state = render.ARCHIVE_HEADERS.index("State")
    at_hours = render.ARCHIVE_HEADERS.index("Hours")
    found = set()
    for row in history or []:
        if not row or len(row) <= at_hours:
            continue
        if str(row[at_state]).strip().lower() != "logged":
            continue
        try:
            when = date.fromisoformat(str(row[at_date]).strip()[:10])
        except ValueError:
            continue
        if when >= day or (day - when).days > window:
            continue
        hrs = reader_module.parse_hours(str(row[at_hours]))
        if hrs is not None and hrs < below:
            found.add(when)
    return sorted(found)


def refresh_short_day(when: date, people, reader, writer, cfg) -> int:
    """Re-read a day that logged almost nothing; raise anyone who has grown.

    Returns how many people's figures were raised. Surgical on purpose: it
    reads only the people whose row is below the threshold, swaps in a fresh
    row ONLY when the new reading is both logged and larger, and leaves every
    other row of that day exactly as it was. A re-read that comes back the
    same or smaller is ignored, so a day is never quietly reduced by a doc
    that was edited down afterwards. No nudge is sent — a day read once is not
    chased again for being read a second time.
    """
    below = float((cfg.get("run") or {}).get("reread_below_hours", 1.0) or 0)
    at_name = render.ARCHIVE_HEADERS.index("Name")
    at_state = render.ARCHIVE_HEADERS.index("State")
    at_hours = render.ARCHIVE_HEADERS.index("Hours")
    stamp = when.isoformat()

    # This day's rows, in order, kept as a working copy to splice into.
    day_rows = [list(r) for r in writer.archive_history()
                if r and str(r[0]).strip()[:10] == stamp]
    if not day_rows:
        return 0
    by_name = {}
    for row in day_rows:
        if len(row) > at_hours:
            by_name.setdefault(str(row[at_name]).strip(), row)

    lookback = max(cfg["checks"]["repeat_lookback_entries"],
                   cfg["checks"].get("streak_lookback_days", 60))
    raised = 0
    for person in people:
        row = by_name.get(person.name.strip())
        if row is None or str(row[at_state]).strip().lower() != "logged":
            continue
        old = reader_module.parse_hours(str(row[at_hours]))
        if old is None or old >= below:
            continue
        entry = reader.entry_for(person, when)
        checks.run_all(entry, reader.history_for(person, before=when,
                                                 limit=lookback), cfg)
        new = reader_module.parse_hours(str(entry.hours))
        if not entry.is_logged or new is None or new <= old:
            continue
        day_rows[day_rows.index(row)] = render.archive_rows([entry])[0]
        raised += 1

    if raised:
        writer.append_archive(day_rows, when)
    return raised


def recovered_note(when: date, entries, attached: bool) -> dict:
    """One repaired day, in the shape both boards draw their banner from."""
    expected = [e for e in entries if not e.is_off]
    return {
        "date": when,
        "logged": sum(1 for e in expected if e.is_logged),
        "expected": len(expected),
        "missing": sorted(e.person.name for e in expected
                          if not e.is_logged),
        "attached": attached,
    }


WEEKEND_MODES = ("skip", "quiet", "normal")


def weekend_mode(cfg) -> str:
    """How this company treats a Saturday or a Sunday: skip, quiet, normal.

      skip     the day is not read at all
      quiet    the docs are read, but nobody is EXPECTED to have written.
               Whoever did is reported to their manager as usual; nobody
               else is chased, and if nobody wrote, no email goes out
      normal   a seven-day company — Saturday is a working day like any
               other, and a missing worklog is a missing worklog

    "quiet" is the middle ground the Programming team needs and the older
    setting could not express. Read as weekdays-only, a Sunday returned
    "nothing to do" before a single doc was opened, so the people from other
    teams who spend Sunday on client calls were invisible, and so was anybody
    here who came in for a busy weekend. Read as a normal working day
    instead, sixty-odd people who were rightly at home became defaulters
    every Monday. Neither is the truth about a weekend, which is that hardly
    anyone works one and the few who do should still be read.

    `weekdays_only` is still honoured when `weekends` is not set, so a config
    written before this existed behaves exactly as it did.
    """
    setting = str((cfg.get("run") or {}).get("weekends", "")).strip().lower()
    if setting in WEEKEND_MODES:
        return setting
    return "skip" if (cfg.get("run") or {}).get("weekdays_only", True) else "normal"


def weekend_off(day: date, people, cfg) -> dict:
    """{person.key: {"working": False, ...}} for a quiet weekend.

    Shaped exactly like the attendance sheet's answer and like a holiday's,
    so main.py can treat all three the same way and nothing downstream needs
    to learn a third word. Empty on a weekday, and empty in the other two
    modes, where the calendar already settles the question.
    """
    if day.weekday() < 5 or weekend_mode(cfg) != "quiet":
        return {}
    return {person.key: {"working": False, "label": day.strftime("%A")}
            for person in people or []}


def mark_not_working(entry, state) -> None:
    """Apply one not-working answer — leave, holiday or weekend — to an entry.

    Somebody who logged anyway keeps their entry: a half day, catching up on
    Saturday, a Sunday spent on client calls. Only an EMPTY day becomes "not
    working", and then it is not a miss, so nothing counts, flags or nudges
    it. Shared by the evening run and the catch-up, so a day repaired three
    days late reads exactly like a day done on the night.
    """
    if not state or state.get("working"):
        return
    if entry.leave:
        # An answer is already in hand and it came from further up the
        # order: recorded leave, then a named holiday, then the plain fact
        # that it was a Saturday. The specific one wins, so a weekend never
        # relabels somebody's approved leave as "Sunday".
        return
    entry.leave = state
    if not entry.is_logged:
        entry.state = "on_leave"


def mark_leave_from_doc(entry, cfg) -> bool:
    """Believe the doc when the person wrote that they were on leave.

    Only when the attendance sheet has said nothing about them. That sheet is
    the company's record and outranks a line typed in a worklog — but on the
    1st of a month it is usually still blank, and a blank is not an answer.
    Somebody who wrote "ON LEAVE" in their own doc has told us plainly, and
    that is worth more than the silence of a sheet nobody has filled in yet.

    Returns True when the doc DISAGREES with a sheet that did answer, so the
    run can say so. That disagreement is never resolved here: one of the two
    is wrong and only a person can say which.
    """
    if not (cfg.get("doc", {}) or {}).get("trust_leave_in_doc", True):
        return False
    said = checks.leave_declared_in_doc(getattr(entry, "work", ""))
    if not said or entry.hours:
        # Hours against the day mean work happened, whatever the text says.
        return False
    if entry.leave:
        return False                     # the sheet already agreed — nothing to do
    if getattr(entry, "_attendance_says_working", False):
        # A real disagreement, and it is not this function's to settle. HR
        # adds leave to the sheet through the month, so the sheet is often
        # simply behind; equally the person may have left a stale row in
        # their doc. Both readings are live.
        #
        # So: the PERSON is not emailed, because they have already told us
        # what they think the day was and an email would be arguing with
        # them. Everything else is left exactly as the sheet has it — the day
        # still counts, the manager still sees the gap, and the run prints
        # the disagreement so that somebody corrects whichever is wrong.
        # Marking it as leave here would quietly drop the day out of the
        # counts on the strength of one line of text.
        entry._doc_says_leave = said
        return True
    entry.leave = {"key": "DOC_LEAVE", "label": said, "working": False,
                   "colour": "", "note": "", "source": "doc"}
    if not entry.is_logged:
        entry.state = "on_leave"
    return False


PENDING = "pending"


def mark_attendance_pending(entries, day, attendance, cfg) -> list:
    """Month-start days: a blank cell is not yet an answer.

    The attendance sheet gets a new table on the 31st, everybody colours
    their own row on the 1st, and it locks on the 2nd — later still when the
    1st and 2nd fall on a weekend and the deadline is extended. Until it is
    filled in, a blank cell means "not written yet" exactly as often as it
    means "off", and the run cannot tell one from the other.

    So it stops pretending it can. Somebody with no worklog, no colour and
    nothing in their doc either is held as `pending` rather than called a
    miss: not chased, not flagged, and shown on both boards as a day nobody
    can yet account for. The day settles itself later, when the sheet has
    been filled in and a re-run can finally tell which it was.

    Held to the first few days of the month on purpose. A blank cell on the
    18th is an oversight, not a deadline that has not passed yet, and should
    go on being chased exactly as it always was.
    """
    window = int((cfg.get("leave") or {}).get("provisional_days", 2) or 0)
    if window <= 0 or day.day > window:
        return []
    # No sheet read means no evidence either way, and the existing behaviour
    # — everybody is expected to log — already says so out loud.
    if not attendance.get("read") or not attendance.get("date_found"):
        return []

    held = []
    for entry in entries:
        if entry.state != "not_logged" or entry.leave:
            continue
        if entry.person.key in attendance.get("people", {}):
            continue                     # the sheet HAS an answer for them
        entry.state = PENDING
        entry.flags = []
        held.append(entry)
    return held


def run(day: date, dry_run: bool, cfg, no_email: bool = False,
        catch_up: bool = True, resend_manager_digest: str | None = None) -> int:
    company = cfg["company"]["name"]
    resend_manager_digest = (resend_manager_digest or "").strip().lower()
    resend_only = bool(resend_manager_digest)

    if day.weekday() >= 5 and weekend_mode(cfg) == "skip":
        print(f"{day} is a weekend — nothing to do.")
        return 0

    # Company holidays, from a plain file next to people.csv. Read before
    # anything else because a day the whole company is off should not open
    # sixty docs to discover that nobody wrote in them.
    day_first = str(cfg["doc"].get("date_order", "DMY")).upper() != "MDY"
    holidays_file = (cfg.get("run") or {}).get(
        "holidays_file", holiday_list.DEFAULT_FILE)
    try:
        holidays = holiday_list.load(holidays_file, day_first)
    except RuntimeError as exc:
        print(f"  !! {exc}")
        print("     Carrying on with no holidays — check that file.")
        holidays = []

    # --- set up the right readers and writers for this mode -----------------
    if dry_run:
        people = registry.load_sample()
        reader = SampleReader(cfg)
        writer = FileWriter()
        mailer = FileMailer()
        print(f"DRY RUN — sample data, nothing sent, output in out/\n")
    else:
        # Google is only reached for the parts that actually need it. With
        # the roster in a CSV and the docs fetched as downloads, a run needs
        # no account, no key and no cloud project — and then there is nothing
        # to authenticate with, so the results are written as files here
        # rather than into a Google sheet.
        how = cfg.get("reading", {}) or {}
        by_download = str(how.get("source", "google")).lower() == "workbook"
        roster_source = str(cfg["sheets"].get("registry_source", "google")).lower()
        # Leave only needs Google when it is being read THROUGH Google. Read
        # as a downloaded file it needs nothing, and must not be the one
        # thing that drags a service account back into an account-free run.
        leave_cfg = cfg.get("leave") or {}
        leave_by_download = str(leave_cfg.get("source", "google")).lower() == "workbook"
        wants_leave = bool(leave_cfg.get("sheet_id") or leave_cfg.get("folder"))
        need_google = ((not by_download) or roster_source == "google"
                       or (wants_leave and not leave_by_download))

        service = google_service() if need_google else None
        people = registry.load_people(cfg, service)

        if day.weekday() >= 5 and weekend_mode(cfg) == "quiet":
            # Same reasoning as a holiday, one paragraph down: a day nobody
            # is expected to log is not a day nobody worked.
            print(f"  {day} is a {day.strftime('%A')} — reading anyway, "
                  f"to find who worked.")

        shut = holiday_list.describe(day, holidays)
        if shut:
            # NOT a reason to stop. A holiday is a day nobody is expected to
            # log, which is different from a day nobody worked: interns work
            # through Labor Day, a few full-timers cover it, and somebody is
            # always on call at Christmas. Those people wrote a worklog and
            # deserve to be read.
            #
            # So the docs are read exactly as usual. Everyone the holiday
            # covers is marked not working, so nobody is chased and nobody
            # counts against the team. Whoever DID write is reported
            # normally — and if that turns out to be nobody, the run finds
            # that out for itself further down and sends nothing.
            print(f"  {day} is {shut} — reading anyway, to find who worked.")

        if by_download:
            reader = WorkbookReader(
                cfg, folder=how.get("folder", ""),
                allow_download=bool(how.get("allow_download", True)))
            # Download every doc up front, several at once, instead of one
            # after another with a pause between each.
            reader.prefetch(people, workers=int(
                cfg["run"].get("download_workers", 6)))
        else:
            reader = GoogleReader(cfg, service)

        if service is not None:
            writer = GoogleWriter(service, cfg)
        else:
            writer = FileWriter()
            print("  NO GOOGLE ACCOUNT — worklogs read as downloads,")
            print("  results written to out/ as CSV files.\n")

        # --no-email: read and write for real, but put the emails in
        # out/emails/ instead of sending them. The SMTP mailer is only built
        # when we are genuinely sending — otherwise this flag would still
        # demand GMAIL_USER, which defeats the whole point of it.
        if no_email:
            mailer = FileMailer()
            print("  NO-EMAIL MODE — reading real sheets, "
                  "emails written to out/emails/\n")
        else:
            try:
                mailer = SmtpMailer(cfg["email"]["from_name"])
            except KeyError as missing:
                print(f"\n  Cannot send email: {missing} is not set.\n"
                      "  Either put GMAIL_USER and GMAIL_APP_PASSWORD in a .env file,\n"
                      "  or add --no-email to skip sending entirely:\n"
                      "      py src/main.py --no-email\n")
                return 1

    # A rollout in progress: one person live, everybody else still being read
    # in a browser. Every email is still BUILT and still written to
    # out/emails/ — only the ones addressed to a listed recipient are
    # actually sent. Suppressing the rest, which is what this did first,
    # left a single file in out/emails/ and nothing to review.
    live_to = [a for a in (cfg["email"].get("send_only_to") or [])
               if str(a).strip()]
    if live_to and not no_email:
        mailer = SendOnlyTo(mailer, FileMailer(), live_to)
        print(f"  SENDING ONLY TO {', '.join(live_to)}")
        print("  Every other email is written to out/emails/, not sent.\n")

    # Safety net: while redirect_all_to is set, nothing reaches a real colleague.
    redirect = (cfg["email"].get("redirect_all_to") or "").strip()
    if redirect:
        mailer = Redirector(mailer, redirect)
        print(f"  !! ALL EMAIL REDIRECTED TO {redirect}")
        print("     Nothing will reach anyone else. Clear 'redirect_all_to' to go live.\n")

    # --- repair anything the schedule missed --------------------------------
    #
    # A morning with no email has several causes and they all look the same
    # from an inbox: GitHub delayed the run, Google was unavailable for a
    # minute, the laptop was asleep. Rather than depend on any one of those
    # never happening, every run looks back over the last few days and fills
    # in any date the Archive knows nothing about. A missed Tuesday quietly
    # repairs itself on Wednesday.
    recovered_days = []
    if catch_up and not dry_run:
        window = cfg["run"].get("catch_up_days", 5)
        try:
            behind = missing_days(writer.archive_history(), day, cfg, window,
                                  holiday_list.dates(holidays))
        except Exception as exc:                              # noqa: BLE001
            print(f"  (could not check for missed days — {exc})\n")
            behind = []
        if behind:
            print(f"  {len(behind)} day(s) the Archive never got. "
                  f"Reading them now — no email is sent for these:")
            # Past the cap the banner still names every day; only the extra
            # attachments stop. Eight files in one email means the one that
            # matters gets lost among seven nobody asked for.
            cap = cfg["run"].get("attach_recovered_days", 3)
            for when in behind:
                try:
                    day_entries = fill_in(when, people, reader, writer,
                                          None if dry_run else service, cfg,
                                          holidays)
                    note = recovered_note(when, day_entries,
                                          attached=len(behind) <= cap)
                    note["entries"] = day_entries
                    recovered_days.append(note)
                    # Flagged so it can be found in a run log weeks later,
                    # when somebody is working out what happened that week.
                    print(f"    !! CATCH-UP  {when} recovered — "
                          f"{note['logged']} of {note['expected']} logged"
                          + (f", missing: {', '.join(note['missing'][:6])}"
                             if note["missing"] else ""))
                except Exception as exc:                      # noqa: BLE001
                    # One bad day must not cost the day that matters.
                    print(f"    !! CATCH-UP  {when} could not be recovered — "
                          f"{reader_module.describe_api_error(exc)}")
            print()

    # --- days held open for the attendance sheet, tried again ---------------
    #
    # Separate from the catch-up above, which repairs days the Archive never
    # got at all. These days WERE run; they are simply waiting on a sheet
    # that had not been filled in yet, and are re-read until it has been.
    if catch_up and not dry_run:
        try:
            waiting = pending_days(writer.archive_history(), day, cfg)
        except Exception as exc:                              # noqa: BLE001
            print(f"  (could not check for days awaiting attendance — {exc})\n")
            waiting = []
        for when in waiting:
            try:
                _, settled, still = settle_day(
                    when, people, reader, writer,
                    None if dry_run else service, cfg, holidays,
                    mailer=mailer, company=company)
                if still:
                    print(f"    .. {when} still waiting on the attendance "
                          f"sheet for {len(still)} people")
                else:
                    print(f"    !! SETTLED  {when} — the attendance sheet is "
                          f"filled in now")
                if settled:
                    print(f"       genuinely missing, chased now: "
                          f"{', '.join(e.person.name for e in settled[:6])}")
            except Exception as exc:                          # noqa: BLE001
                print(f"    !! {when} could not be settled — "
                      f"{reader_module.describe_api_error(exc)}")
        if waiting:
            print()

    # --- days that logged almost nothing, re-read in case the rest was -------
    #     written up after the run that first read them -----------------------
    #
    # Separate again from both loops above: these days WERE run and are NOT
    # empty — they hold a row with a few minutes on it, the opening line of a
    # doc whose real hours were written up later (a night shift ending after
    # the morning run, a doc filled in at the end of the day). Nothing else
    # would ever read them again, so the 0.08h first snapshot would stand for
    # good. No email is sent, and a figure is only ever raised.
    if catch_up and not dry_run:
        try:
            short = short_logged_days(writer.archive_history(), day, cfg)
        except Exception as exc:                              # noqa: BLE001
            print(f"  (could not check for short days to re-read — {exc})\n")
            short = []
        for when in short:
            try:
                raised = refresh_short_day(when, people, reader, writer, cfg)
                if raised:
                    print(f"    !! RE-READ  {when} — {raised} short day(s) "
                          f"raised, the rest now written up")
            except Exception as exc:                          # noqa: BLE001
                print(f"    !! {when} could not be re-read — "
                      f"{reader_module.describe_api_error(exc)}")
        if short:
            print()

    print(f"{company} — worklog for {day.strftime('%A %d %B %Y')}")
    print(f"{len(people)} active people in the registry")
    if len(registry.TABS_READ) > 1:
        # With a tab per team, the run has to say what it found. A tab nobody
        # notices is missing is the whole risk of splitting the registry up.
        print("  tabs read: " + ", ".join(f"{tab} ({n})"
                                          for tab, n in registry.TABS_READ))
    for tab in registry.MISSING_TABS:
        print(f"  !! config names a registry tab that does not exist: {tab}")
    if registry.SKIPPED:
        print(f"  ({len(registry.SKIPPED)} marked inactive and skipped: "
              f"{', '.join(registry.SKIPPED)})")
    for note in registry.DUPLICATES:
        print(f"  !! {note}")
    print()

    # --- who was even working today ------------------------------------------
    #
    # Read before the docs are judged, never after: a person on approved
    # leave has not missed anything, and the difference has to be known
    # before any flag is raised or any nudge is written.
    attendance_today = {"people": {}, "unknown": {}, "read": False,
                        "date_found": False}
    # No Google connection means no attendance sheet either. That is not a
    # failure: leave reading has always been optional, and everybody is
    # simply treated as expected to log.
    leave_cfg = cfg.get("leave") or {}
    leave_by_download = str(leave_cfg.get("source", "google")).lower() == "workbook"
    can_read_leave = leave_by_download or service is not None
    if not dry_run and can_read_leave:
        try:
            if leave_by_download:
                attendance_today = attendance_sheet.read_day_workbook(
                    cfg, day, people)
            else:
                attendance_today = attendance_sheet.read_day(
                    service, cfg, day, people)
        except Exception as exc:                              # noqa: BLE001
            # Attendance is a nice-to-have. Losing it must not lose the
            # evening — but it must say so, because silently treating
            # everyone as working is how people get chased on their day off.
            print(f"  !! could not read the attendance sheet: "
                  f"{reader_module.describe_api_error(exc)}")
            print("     Everyone is treated as expected to log today.\n")

    # --- the registry against the attendance sheet -------------------------
    #
    # The attendance sheet is the company's own list of who is here. Comparing
    # the registry against it answers the two questions nothing else could: who
    # has joined, and whose name has gone.
    #
    # A joiner is ADDED, because a row with a name and an email is harmless and
    # the alternative is that nobody chases them at all. It is added
    # incomplete — no doc link, no manager — and named every night until
    # somebody fills those in, so a half-finished row cannot pass for a
    # finished one.
    #
    # Somebody whose name has GONE is only reported. A name missing from a
    # spreadsheet is not proof that a person has left: rows get reordered,
    # tabs renamed, names mistyped. Acting on it would quietly stop a real
    # employee being counted, and nobody would notice for weeks.
    roster = attendance_today.get("roster") or []
    if roster and not dry_run:
        # Everybody the system already knows but who is not in `people`:
        # those deactivated on purpose, and managers, who have no registry
        # row by design. Without them the first run would offer to re-add
        # every person who had been excluded — Salini the day after she was.
        known = list(registry.SKIPPED)
        for person in people:
            known += [person.manager_name, person.manager_email]
        known += list(manager_profiles(cfg))
        change = registry.compare_to_attendance(people, roster, also_known=known)
        if change["joined"]:
            print(f"\n  !! {len(change['joined'])} name(s) in the attendance "
                  f"sheet but not in the registry:")
            for row in change["joined"]:
                print(f"    + {row['name']:<28} {row['email']}")
            if cfg["sheets"].get("add_new_people", True):
                where_csv = cfg["sheets"].get("registry_file", "people.csv")
                try:
                    added = registry.append_people(where_csv, change["joined"])
                    print(f"     added to {where_csv} — fill in their doc link "
                          f"and manager, then they are chased like anyone else.")
                except Exception as exc:                      # noqa: BLE001
                    print(f"     could not update {where_csv}: {exc}")
        if change["gone"]:
            print(f"\n  !! {len(change['gone'])} person(s) in the registry but "
                  f"NOT in the attendance sheet — check whether they have left:")
            for person in change["gone"]:
                print(f"    - {person.name:<28} {person.email}")

        # Absence is counted over days before anything is written. See
        # src/leavers.py for why one run's absence is not evidence.
        where_state = Path(cfg["run"].get("out_folder", "out")) / "leavers.json"
        needed = int(cfg["sheets"].get("leaver_confirmations", 3) or 3)
        state = leavers.load(where_state)
        state, confirmed, counting = leavers.record(
            state, change["gone"], day, needed)
        for note in counting:
            print(f"     waiting — {note}")
        if confirmed and cfg["sheets"].get("remove_leavers", True):
            where_csv = cfg["sheets"].get("registry_file", "people.csv")
            try:
                done = registry.deactivate_people(where_csv, confirmed)
                if done:
                    print(f"     set Active=No in {where_csv} for "
                          f"{', '.join(done)} — missing from the attendance "
                          f"sheet on {needed} separate days. Their row is "
                          f"kept; set Active back to Yes to undo it.")
                state = leavers.forget(state, confirmed)
            except Exception as exc:                          # noqa: BLE001
                print(f"     could not update {where_csv}: {exc}")
        elif confirmed:
            print(f"     {len(confirmed)} confirmed leaver(s) — set Active to "
                  f"'No' in the registry to stop reading their doc.")
        leavers.save(where_state, state)

    on_leave_note = attendance_today["people"]

    # A holiday covering part of the company — the US half on Labor Day,
    # say. Those people are marked not working exactly as leave does, so
    # they drop out of the count instead of turning up as a page of misses.
    # It does NOT overrule the attendance sheet: somebody already recorded
    # as on paid leave keeps that, which is the more specific fact.
    on_holiday = holiday_list.who_is_off(day, people, holidays)
    for key, state in on_holiday.items():
        on_leave_note.setdefault(key, state)
    if on_holiday:
        print(f"  holiday     {holiday_list.describe(day, holidays)} — "
              f"{len(on_holiday)} of {len(people)} people are off")

    # A quiet weekend, last because it is the least specific of the three:
    # recorded leave and a named holiday both say something about the person,
    # where this only says what day of the week it is. Anybody who wrote a
    # worklog keeps their entry regardless — see just below.
    for key, state in weekend_off(day, people, cfg).items():
        on_leave_note.setdefault(key, state)

    # --- read every doc and run the checks ----------------------------------
    entries = []
    disagreed = []          # doc says leave, the attendance sheet says working
    for person in people:
        entry = reader.entry_for(person, day)
        # Two different questions want two different windows. The repeat
        # check compares today against the last few days; the missed-streak
        # check needs to see as far back as the streak actually goes, or it
        # reports the size of the window instead of the size of the problem.
        lookback = max(cfg["checks"]["repeat_lookback_entries"],
                       cfg["checks"].get("streak_lookback_days", 60))
        history = reader.history_for(person, before=day, limit=lookback)

        state = on_leave_note.get(person.key)
        entry._attendance_says_working = bool(state and state.get("working"))
        mark_not_working(entry, state)
        if mark_leave_from_doc(entry, cfg):
            disagreed.append(entry)

        checks.run_all(entry, history, cfg)
        entry.history = history
        entries.append(entry)

    # --- the managers' own worklogs -----------------------------------------
    #
    # Read after everybody else, and kept apart from `entries` for the whole
    # rest of the run. A manager has no registry row and must not have one:
    # the registry is the list of people expected to file here. So they are
    # never counted, flagged, chased or nudged, and they cannot change a
    # team's "3 of 4 logged".
    #
    # What they were missing was the figure. HR's board showed the manager's
    # card with a name, a doc link and nothing else — the one card on the
    # page that looked broken, on the only person whose doc HR is most
    # likely to want. Reading the doc named in config's manager_docs fixes
    # that and changes nothing else.
    manager_entries = {}
    profiles = manager_profiles(cfg)
    if profiles:
        registry_keys = {(p.email or "").strip().lower() for p in people}
        registry_keys |= {(p.name or "").strip().lower() for p in people}
        registry_keys.discard("")

        wanted = {}
        for person in people:
            email = (person.manager_email or "").strip().lower()
            name = (person.manager_name or "").strip()
            for key in (email, name.lower()):
                # A manager who IS in the registry is read as themselves, by
                # the loop above. Reading their doc twice would be a wasted
                # API call and a second chance to disagree with itself.
                if (key and key in profiles and profiles[key].get("doc")
                        and key not in registry_keys):
                    wanted.setdefault(key, (name, email))

        for key, (name, email) in wanted.items():
            profile = profiles[key]
            shown = profile.get("name") or name or email
            entry = reader.entry_for(
                Person(name=shown, email=email or key, team="",
                       manager_name="", manager_email="",
                       doc_url=profile["doc"]),
                day)
            manager_entries[key] = entry
            if entry.state == "unreadable":
                # Said out loud, because a manager's doc that stopped opening
                # would otherwise look exactly like a manager who has no doc.
                # Not a defaulter and not a failure — just worth knowing.
                print(f"  !! {shown}'s own worklog could not be read: "
                      f"{entry.problem}")
        if manager_entries:
            filed = sum(1 for e in manager_entries.values() if e.is_logged)
            print(f"  managers    {filed} of {len(manager_entries)} kept their "
                  f"own worklog today   (never counted as submissions)")

    # Held before the counts are taken, so somebody the sheet has not
    # answered for yet is never counted as a miss and never reaches `missing`,
    # which is the list the nudges are sent from.
    pending = mark_attendance_pending(entries, day, attendance_today, cfg)

    logged = [e for e in entries if e.is_logged]
    off = [e for e in entries if e.is_off]
    missing = [e for e in entries if e.state == "not_logged"]
    broken = [e for e in entries if e.state == "unreadable"]

    print(f"  logged      {len(logged)}")
    if attendance_today.get("read"):
        kinds = {}
        for entry in off:
            kinds[entry.leave_label] = kinds.get(entry.leave_label, 0) + 1
        detail = ", ".join(f"{n} {label.lower()}"
                           for label, n in sorted(kinds.items()))
        print(f"  not working {len(off)}"
              + (f"   ({detail})" if detail else "")
              + "   (never counted as a missed submission)")
    print(f"  not logged  {len(missing)}")
    if pending:
        print(f"  cannot tell {len(pending)}   (no worklog, and the attendance "
              f"sheet has no colour for them yet —")
        print(f"                  not chased; the day settles when the sheet "
              f"is filled in)")
    print(f"  unreadable  {len(broken)}   (never counted as a missed submission)")
    if disagreed:
        print(f"\n  !! Doc says leave, attendance sheet says working — "
              f"one of the two needs correcting:")
        for entry in disagreed:
            print(f"    {entry.person.name:<24} doc: "
                  f"{checks.leave_declared_in_doc(entry.work)!r}, "
                  f"sheet: {entry.leave_label if entry.leave else 'working'}")
    flagged = [e for e in logged if e.flags]
    print(f"  flagged     {len(flagged)}\n")

    for entry in sorted(entries, key=lambda e: -e.worst_severity):
        if entry.flags:
            labels = " · ".join(f.label for f in entry.flags)
            print(f"    {entry.person.name:<14} {labels}")
            # The label alone ("blocked · 2nd day") tells you nothing about
            # why, and chasing that down means opening the person's doc —
            # exactly the manual work this replaces. So print the reason.
            for flag in entry.flags:
                if flag.detail:
                    print(f"                   {flag.detail}")
    print()

    # "Nobody logged today" has two very different causes, and confusing them
    # wastes an evening: either people genuinely didn't write anything, or the
    # doc was read perfectly and simply has no row for THIS date — which is
    # what happens on every test run against copies made last week. So say
    # which, per person, by naming the most recent date actually found.
    if missing and not logged:
        print("  Nobody has an entry for this date. What the docs DO contain:")
        latest_seen = []
        for entry in missing:
            try:
                rows = reader.rows_for(entry.person)
            except Exception:  # noqa: BLE001
                continue
            dates = sorted({r["date"] for r in rows if r.get("date")})
            if dates:
                latest_seen.append(dates[-1])
                print(f"    {entry.person.name:<16} {len(rows)} rows, "
                      f"{dates[0]} to {dates[-1]}")
            else:
                print(f"    {entry.person.name:<16} {len(rows)} rows, "
                      f"but no readable date in any of them")
        if latest_seen:
            print("\n    If those dates look right, the docs simply have nothing")
            print("    for today. Re-run against a date they do cover:")
            print(f"        py src/main.py --no-email --date {max(latest_seen)}")
        else:
            print("\n    No dates were readable at all. Check the Date column")
            print("    was matched correctly — run: py check_setup.py")
        print()

    # --- write the tabs -----------------------------------------------------
    if not resend_only:
        writer.write_today(render.today_rows(entries))
        writer.append_archive(render.archive_rows(entries), day)
        print("  Today tab rewritten, Archive appended")
    else:
        print("  RESEND MODE — results and archive left unchanged")

    # Show any doc whose worklog tab wasn't one of the expected names, so you
    # can add the spelling to config or set a Tab override in the Registry.
    report = getattr(reader, "tab_report", {})
    unusual = {e: t for e, t in report.items() if "(" in t}
    if unusual:
        print("\n  Tabs found by guessing — worth a look:")
        for email, where in sorted(unusual.items()):
            print(f"    {email:<34} {where}")

    # People whose worklog tab is empty today while another tab in the same
    # doc holds today's rows. Printed together because the answer is usually
    # one thing done to a whole team — they all moved to a tab called POA —
    # and a Tab column in the registry settles it in a line each.
    elsewhere = [e for e in entries
                 if e.state == "not_logged" and getattr(e, "note", "")]
    if elsewhere:
        print("\n  Logged nothing in their worklog tab, but another tab in the"
              "\n  same doc has today's rows — check which one is the worklog:")
        for entry in sorted(elsewhere, key=lambda e: e.person.name.lower()):
            print(f"    {entry.person.name:<34} {entry.note}")

    # A cell formatted as a date holding a number too big to be one — a
    # ticket number typed into a date column, nearly always. Harmless: the
    # cell reads as blank. Said once so it can be tidied, not once per cell.
    # Date cells formatted differently from the rest of their own doc. The
    # reading is right anyway — the doc's own convention wins — but a cell
    # that shows 04/09 where its neighbours show 09/04 will confuse whoever
    # reads the sheet, so it is worth tidying.
    # Docs that turned out to write their dates the other way round from
    # the company setting. Not a fault — but it decides which month half
    # their days land in, so it is worth being able to see it.
    orders = getattr(reader, "date_order_report", {})
    against = {k: v for k, v in orders.items() if "worked out" in v}
    if against:
        print("\n  Date order read from the doc itself:")
        for key, how in sorted(against.items()):
            print(f"    {key:<40} {how}")

    # These two are keyed by the FILE the workbook came from, not by person,
    # because one doc can be shared by two people. A truncated Google URL
    # names nobody, so it is turned back into whoever owns it.
    def owners(where):
        found = [key for key, source in
                 getattr(reader, "read_report", {}).items() if source == where]
        return ", ".join(sorted(k.split("<")[0].strip() or k for k in found)) \
            or str(where)[:44]

    mixed = getattr(reader, "mixed_formats", {})
    if mixed:
        print("\n  Date cells formatted differently from the rest of their doc:")
        for where, notes in sorted(mixed.items()):
            for line in notes:
                print(f"    {owners(where):<40} {line}")

    odd = getattr(reader, "odd_cells", {})
    if odd:
        print("\n  Cells formatted as dates but not holding dates (read as blank):")
        for where, tabs in sorted(odd.items()):
            print(f"    {owners(where):<40} {', '.join(tabs)}")

    absent = getattr(reader, "missing_columns", {})
    if absent:
        print("\n  Docs with a required column missing entirely:")
        for key, cols in sorted(absent.items()):
            print(f"    {key:<40} no {', '.join(cols)} column")

    changed = getattr(reader, "header_changes", {})
    if changed:
        print("\n  Docs whose column layout changes partway down:")
        for key, blocks in sorted(changed.items()):
            where = ", ".join(f"row {r}" for r, _ in blocks)
            print(f"    {key:<40} {len(blocks)} layouts ({where})")

    by_content = getattr(reader, "hours_by_content", {})
    if by_content:
        print("\n  Hours column identified by its CONTENTS, not its heading:")
        for key, col in sorted(by_content.items()):
            print(f"    {key:<40} {col}")


    # A heading refused as the hours because it names a moment in the day
    # rather than a length of it. Said out loud because the reading it
    # replaced was badly wrong and silently plausible: rows of 20:10 and
    # 23:15 read as durations put twenty-hour days on a real board.
    clocks = getattr(reader, "clock_columns", {})
    if clocks:
        print("\n  Headings refused as hours — a clock reading is not a "
              "length of time:")
        for key, headers in sorted(clocks.items()):
            print(f"    {key:<40} {', '.join(sorted(headers))}")

    if attendance_today.get("unknown"):
        print("\n  !! attendance colours nobody has explained — these people "
              "were NOT excused:")
        for code, names in sorted(attendance_today["unknown"].items()):
            print(f"    {code}   {', '.join(sorted(set(names)))}")
        print("     Add the colour to leave.colours in config.yaml if it "
              "means a kind of leave.")
    elif attendance_today.get("read") and not attendance_today.get("date_found"):
        print(f"\n  !! the attendance sheet has no column for {day.isoformat()} "
              f"yet — everyone is treated as expected to log.")

    # A name that fits two rows on the attendance sheet — a second Rakesh
    # joining, say. Neither row is used, because picking one would be a coin
    # toss over whether somebody gets chased on their day off. Reported so
    # the registry can be given the full name and settle it.
    if attendance_today.get("ambiguous"):
        print("\n  !! these names match more than one row on the "
              "attendance sheet, so their leave was NOT read:")
        for name, matches in sorted(attendance_today["ambiguous"].items()):
            print(f"    {name:<30} could be {', '.join(matches)}")
        print("     Put the full name in people.csv to tell them apart.")

    estimates = getattr(reader, "estimated_hours", set())
    if estimates:
        print("\n  Hours taken from an ESTIMATE column, not a measured one:")
        for key in sorted(estimates):
            print(f"    {key}")

    filled = getattr(reader, "filled_down", {})
    if filled:
        print(f"\n  Rows that inherited their date from a merged cell: "
              f"{sum(filled.values())}")
        for key, count in sorted(filled.items()):
            print(f"    {key:<40} {count}")

    # Which docs used the banner-date layout rather than a date column.
    sectioned = [e for e, l in getattr(reader, "layout_report", {}).items()
                 if l == "sections"]
    if sectioned:
        print(f"\n  Read as section layouts (date in a banner, not a column): "
              f"{len(sectioned)}")
        for email in sorted(sectioned):
            print(f"    {email}")

    # Dates that could be read two ways. This one matters — a misread date
    # files someone's work in the wrong month.
    ambiguous = getattr(reader, "ambiguous_dates", set())
    if ambiguous:
        # Group by the order each doc was ACTUALLY read with. The order is
        # settled per person — the registry's column, else the doc's own
        # dates, else the company default — so printing the config default
        # here announced "read as DMY" over ten docs that had been read MDY,
        # and the advice under it would have broken the very docs it named.
        reports = getattr(reader, "date_order_report", {})
        default = str(cfg["doc"].get("date_order", "DMY")).upper()
        by_order = {}
        for key in ambiguous:
            told = reports.get(key, "")
            head = told.strip().upper()[:3]
            order = head if head in ("DMY", "MDY") else default
            by_order.setdefault(order, []).append((key, told))

        for order in sorted(by_order):
            print(f"\n  !! Ambiguous dates — read as {order} (e.g. 02-01 = "
                  f"{'1 Feb' if order == 'MDY' else '2 Jan'}):")
            for key, told in sorted(by_order[order]):
                print(f"    {key}" + (f"  [{told}]" if told else ""))
        # Naming the per-person column first: the default is right for most
        # docs, and changing it to suit one of them moves the problem.
        print("     If that's wrong for a doc, set that person's 'Date order'")
        print("     in the registry, or ask them to add the weekday or use")
        print("     YYYY-MM-DD.")

    # Show any doc whose column headers aren't the preferred spelling, so you
    # can see what the script decided each one meant.
    labels = getattr(reader, "labels", {})
    odd = {}
    for email, mapping in getattr(reader, "column_report", {}).items():
        differences = {f: h for f, h in mapping.items()
                       if h.strip().lower() != labels.get(f, "").strip().lower()}
        if differences:
            odd[email] = differences
    if odd:
        print("\n  Columns matched to different headings — check these are right:")
        for email, differences in sorted(odd.items()):
            pairs = ", ".join(f"{labels.get(f, f)} = '{h}'" for f, h in sorted(differences.items()))
            print(f"    {email:<34} {pairs}")

    # --- send the emails ----------------------------------------------------
    if not anyone_expected(entries, cfg):
        # Everybody was off — a rostered day of rest for the whole company.
        # Today and Archive are still written, so the record is complete;
        # there is simply nobody to write to about it.
        why = holiday_list.describe(day, holidays)
        print(f"\n  Nobody was rostered on {day.isoformat()}"
              + (f" — {why}" if why else "")
              + f": {len(entries)} people, all marked not working.")
        print("  Results written; no email sent.\n")
        return 0

    # The fortnight behind today, read once and shared by every email and
    # attachment that draws it. Never worth failing a send over: if the
    # Archive cannot be read, everything goes out as it did before.
    trend_days = cfg["email"].get("trend_days", 14)
    try:
        history = (writer.archive_history()
                   if hasattr(writer, "archive_history") else [])
    except Exception as exc:                                  # noqa: BLE001
        print(f"  (no trend strip — {exc})")
        history = []

    # Holidays draw like Sundays on the graphs rather than like a night the
    # job broke — the shape of the last fortnight is most of what these
    # pictures are for, and a false dip in it is worse than no picture.
    off_days = holiday_list.dates(holidays)

    def fortnight(**whose):
        """The strip for an email: just the numbers."""
        try:
            return trend.summarise(history, day, trend_days,
                                   off_days=off_days, **whose)
        except Exception:                                     # noqa: BLE001
            return None

    def panel(**whose):
        """Everything the attachment's graphs need: days, names, people."""
        try:
            found = trend.insight(history, day, trend_days,
                                  off_days=off_days, **whose)
            return found if found["days"] else None
        except Exception:                                     # noqa: BLE001
            return None

    if not resend_only and cfg["email"]["send_nudges"]:
        # off days are not misses, so they are not nudged. This is the whole
        # point of reading attendance at all.
        for entry in missing:
            subject, html = render.nudge_email(
                entry.person, day, company,
                notices=render.doc_notices(entry, today=day))
            mailer.send([entry.person.email], subject, html)

    if not resend_only and cfg["email"].get("send_hours_reminders", True):
        # Somebody who wrote their tasks and left the time column empty is
        # not a missed submission and must not get the nudge, which says
        # nothing was logged. It is its own email, asking for the one thing
        # that is actually missing.
        #
        # `entry.hours` is empty only when NOT ONE row of the day carried a
        # readable duration — a day with time on some rows and not others is
        # left to the manager's summary rather than emailed about, because
        # the system cannot tell a forgotten row from a task that genuinely
        # took no time worth recording.
        hours_label = cfg["doc"].get("labels", {}).get("hours", "Hours")
        for entry in logged:
            if entry.hours:
                continue
            # A day somebody was not working is not a day with a figure
            # missing from it. They kept their entry because they wrote
            # something — often the words "ON LEAVE", put there so their
            # manager can see why the row is empty — and asking how long
            # that took is the one email guaranteed to teach people that
            # these are not worth opening.
            if entry.not_working:
                continue
            # They wrote that they were on leave and the attendance sheet
            # disagrees. The run reports that clash for somebody to settle;
            # what it does not do is email the person to argue with them.
            if getattr(entry, "_doc_says_leave", ""):
                continue
            subject, html = render.hours_reminder_email(
                entry.person, day, company,
                no_column=hours_label in (entry.missing_columns or []),
                wrote=str(getattr(entry, "hours_raw", "") or "").strip(),
                tasks=entry.work.count(" / ") + 1 if entry.work else 0,
                notices=render.doc_notices(
                    entry, today=day,
                    pictures=reader.doc_has_pictures(entry.person)))
            mailer.send([entry.person.email], subject, html)

    if not resend_only and cfg["email"].get("send_doc_problem_reminders", True):
        # The people the run has always been careful NOT to chase, and so has
        # never written to at all: a doc nobody shared, a link to a OneDrive
        # file, a registry row with no link. None of that is a missed
        # submission and none of it is their manager's to fix — it is one
        # setting, held by the person themselves, and until now the only
        # people told about it were HR.
        for entry in broken:
            notices = render.doc_notices(entry, today=day)
            if not notices:
                continue          # a fault nobody can fix from their end
            subject, html = render.doc_problem_email(
                entry.person, day, company, notices=notices)
            mailer.send([entry.person.email], subject, html)

    skipped_managers = []
    if cfg["email"]["send_manager_emails"]:
        # Some organisations centralise review with one person rather than
        # sending every team digest to its individual manager.  When set, the
        # configured recipients receive every team's digest; otherwise the
        # original manager-by-manager delivery is retained.
        digest_recipients = [str(address).strip()
                             for address in (cfg["email"].get(
                                 "manager_digest_recipients") or [])
                             if str(address).strip()]
        digest_cc_by_manager = {
            str(manager).strip().lower(): [str(address).strip()
                                            for address in (recipients or [])
                                            if str(address).strip()]
            for manager, recipients in (cfg["email"].get(
                "manager_digest_cc") or {}).items()
            if str(manager).strip()
        }
        # A temporary rollout can restrict manager digests to just one or a
        # few teams. The team is still assessed and included in the HR board;
        # only its separate manager digest is held back.
        digest_only_for = {str(address).strip().lower()
                           for address in (cfg["email"].get(
                               "manager_digest_only_for") or [])
                           if str(address).strip()}
        by_manager = {}
        for entry in entries:
            if entry.person.manager_email:
                by_manager.setdefault(entry.person.manager_email, []).append(entry)
        # Managers who have asked not to receive the summary. Their team is
        # read, checked and reported exactly as everyone else's — they are
        # on HR's board and their people are still nudged — the one thing
        # that does not happen is the email landing in this person's inbox.
        no_digest = {str(a).strip().lower()
                     for a in (cfg["email"].get("no_manager_email") or [])
                     if str(a).strip()}
        for manager_email, team_entries in by_manager.items():
            if (resend_only and
                    str(manager_email).strip().lower() != resend_manager_digest):
                continue
            if (digest_only_for and
                    str(manager_email).strip().lower() not in digest_only_for):
                skipped_managers.append(
                    f"{team_entries[0].person.manager_name or manager_email} "
                    f"({len(team_entries)} people; rollout paused)")
                continue
            if str(manager_email).strip().lower() in no_digest:
                skipped_managers.append(
                    f"{team_entries[0].person.manager_name or manager_email} "
                    f"({len(team_entries)} people)")
                continue
            # A manager whose whole team was off hears nothing. On Christmas
            # that is most of them, and an email saying "0 of 6 logged, all
            # on holiday" is the kind of noise that teaches people to stop
            # opening these.
            if not anyone_expected(team_entries, cfg):
                continue
            name = team_entries[0].person.manager_name
            full_day = cfg["checks"].get("full_day_hours", 7.5)

            # A manager hears about the days THEIR team was not reported on,
            # counted over their own people — the company's numbers for a
            # missed Wednesday are not their business and not their problem.
            mine = []
            for note in recovered_days:
                theirs = [e for e in note["entries"]
                          if e.person.manager_email == manager_email]
                if theirs:
                    mine.append(recovered_note(note["date"], theirs,
                                               note["attached"]))

            subject, html = render.manager_email(
                name, team_entries, day, company, full_day=full_day,
                recovered=None)
            recipients = digest_recipients or [manager_email]
            cc = digest_cc_by_manager.get(
                str(manager_email).strip().lower(), [])
            # Do not put a primary recipient in their own CC field.
            cc = [address for address in cc
                  if address.strip().lower() not in
                  {address.strip().lower() for address in recipients}]
            mailer.send(recipients, subject, html, None, cc)

            if mine:
                recovered_day = mine[0]["date"]
                recovered_record = next(
                    r for r in recovered_days if r["date"] == recovered_day)
                recovered_entries = [
                    e for e in recovered_record["entries"]
                    if e.person.manager_email == manager_email
                ]
                recovered_subject, recovered_html = render.manager_email(
                    name, recovered_entries, recovered_day, company,
                    full_day=full_day, recovered=mine)
                recovered_subject = f"Recovered worklog — {recovered_subject}"
                mailer.send(recipients, recovered_subject, recovered_html,
                            None, cc)

    if skipped_managers:
        # Said out loud every run. A manager who stops getting an email
        # they used to get, with nothing anywhere saying why, looks exactly
        # like a system that has quietly broken.
        names = ", ".join(sorted(skipped_managers))
        print()
        print(f"  no manager email (set in config): {names}")

    if not resend_only and cfg["email"]["send_hr_board"]:
        team_rows = build_team_rows(entries, people, cfg, manager_entries)
        totals = {"logged": len(logged), "total": len(entries) - len(off),
                  "off": len(off), "teams": len(team_rows)}
        series = fortnight()
        hr_recovered = [{k: v for k, v in note.items() if k != "entries"}
                        for note in recovered_days]
        subject, html = render.hr_board_email(team_rows, day, totals, company,
                                              series, hr_recovered)
        recipients = list(cfg["email"]["hr_recipients"])
        if day.weekday() == cfg["email"].get("ceo_rollup_weekday", 0):
            recipients += cfg["email"]["ceo_recipients"]
        # A central reviewer may need every daily HR board, not only the
        # weekly CEO rollup that happens to include them on Mondays.
        recipients += cfg["email"].get("hr_board_copy_recipients") or []
        # One address can legitimately appear in both lists — a small company
        # where HR and the CEO are the same person, or a test setup pointing
        # everything at you. Sending twice to the same inbox is just noise,
        # and the doubled address in the To line looks like a fault.
        recipients = list(dict.fromkeys(a.strip() for a in recipients if a.strip()))

        hr_board_cc = [
            str(address).strip()
            for address in (cfg["email"].get("hr_board_cc_recipients") or [])
            if str(address).strip()
        ]
        hr_board_cc = [
            address for address in hr_board_cc
            if address.lower() not in {recipient.lower() for recipient in recipients}
        ]
        mailer.send(recipients, subject, html, None, hr_board_cc)

    if (not resend_only and attendance_today.get("read") and
            hasattr(writer, "write_leave")):
        rows = attendance_sheet.leave_rows(attendance_today, people, day)
        if rows:
            try:
                writer.write_leave(rows, day)
            except Exception as exc:                          # noqa: BLE001
                print(f"  !! could not write the Leave tab: {exc}")

    to_file = dry_run or no_email
    # With SendOnlyTo in play, "sent" and "written" are both true and mean
    # different things: everything is on disk, a named few actually went out.
    out = getattr(mailer, "delivered", None)
    if out is not None:
        print(f"  {len(mailer.sent)} emails written to out/emails/, "
              f"of which {len(out)} actually sent:\n")
        for item in out:
            print(f"    SENT → {', '.join(item['to'])}   {item['subject']}")
        print()
    else:
        print(f"  {len(mailer.sent)} emails "
              f"{'written to out/emails/' if to_file else 'sent'}\n")

    if to_file:
        for item in mailer.sent:
            print(f"    → {item['to'][0]:<26} {item['subject']}")
        print("\n  Open out/emails/*.html in a browser to see them.")

    return 0


def anyone_expected(entries, cfg) -> bool:
    """Was anybody supposed to log on the day being reported?

    Running seven days a week means running on days most of the company was
    off. On such a day everyone is "not working" — reading the attendance
    sheet says so — and an email reporting 0/0 is noise that teaches people
    to ignore the ones that matter. So there is nothing to send.

    This is deliberately about the ATTENDANCE, not the calendar: a Sunday
    when two people were rostered is a real working day for those two, and
    their manager should hear about it.
    """
    if not entries:
        return False
    if not (cfg.get("run") or {}).get("skip_when_nobody_expected", True):
        return True
    return any(not getattr(e, "is_off", False) for e in entries)


def report_day(cfg, wanted=None, yesterday=False, today=None) -> date:
    """Which day the run is reporting on.

    An evening run reports the day it is running. A MORNING run cannot: at
    6am nobody has written anything yet, so "today" would be a page of empty
    rows and sixty-five nudges for work that has not happened. A morning run
    reports the day before.

    Which day that is depends on the weekend setting. Skipping weekends, a
    morning run walks back over them, so Monday reports Friday. Reading them
    quietly or normally, it reports plain yesterday — so Monday reports
    Sunday, Saturday reports Friday, and every day is reported by the next
    morning's run instead of Sunday's work never being reported at all.
    """
    if wanted:
        return datetime.strptime(wanted, "%Y-%m-%d").date()

    today = today or date.today()
    mode = "previous" if yesterday else str(
        (cfg.get("run") or {}).get("reports", "today")).strip().lower()
    if mode not in ("previous", "yesterday", "previous_working_day"):
        return today

    day = today - timedelta(days=1)
    if weekend_mode(cfg) == "skip":
        while day.weekday() >= 5:            # 5 = Saturday, 6 = Sunday
            day -= timedelta(days=1)
    return day


def main():
    parser = argparse.ArgumentParser(description="One Stop Worklog evening job")
    parser.add_argument("--dry-run", action="store_true",
                        help="use sample data, send nothing, write to out/")
    parser.add_argument("--no-email", action="store_true",
                        help="use the real sheets, but write emails to out/ instead of sending")
    parser.add_argument("--date", help="YYYY-MM-DD, to re-run a missed night")
    parser.add_argument("--yesterday", action="store_true",
                        help="report the previous working day — for a morning run")
    parser.add_argument("--resend-manager-digest", metavar="EMAIL",
                        help="send only this manager's digest; do not change records")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()

    load_env()

    cfg = load_config(args.config)
    day = report_day(cfg, args.date, args.yesterday)
    try:
        # An explicit --date is somebody repairing one day on purpose;
        # it should do exactly that and nothing else.
        return run(day, args.dry_run, cfg, args.no_email,
                   catch_up=not args.date,
                   resend_manager_digest=args.resend_manager_digest)
    except Exception as exc:                                   # noqa: BLE001
        # Every API call retries four times on its own. Reaching here with a
        # transient error means Google was down for the best part of a minute,
        # which is nothing to do with this script or with anyone's sheet — so
        # say that, instead of printing a traceback that looks like a bug.
        if not reader_module.is_transient(exc):
            raise
        print("\n  Google's Sheets service was unavailable — this is their side,")
        print("  not your setup, and nothing was half-written.")
        print(f"  ({reader_module.describe_api_error(exc)})")
        print(f"\n  Try again in a few minutes:")
        print(f"    py src\\main.py --date {day.isoformat()}"
              f"{' --no-email' if args.no_email else ''}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
