"""The five checks.

All of them are ordinary arithmetic and text comparison. There is no AI here
and the script does not need any to work.

Every check is identical for every team, which is only possible because every
One Stop Doc uses the same columns: "complete" means the required columns are
filled, not that the writing looks a certain way.
"""

import re
from difflib import SequenceMatcher

from models import Flag


def _normalise(text: str) -> str:
    """Lowercase, collapse whitespace, drop punctuation — so that
    'Worked on tooling.' and 'worked on tooling' compare as identical."""
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# --- leave, declared in the person's own doc --------------------------------
#
# The attendance sheet is the company's record, but it is not always written
# yet. A new month's table is filled in on the 1st and locked on the 2nd, so
# on the evening of the 1st a blank cell means "nobody has coloured this in"
# just as often as it means "off" — and somebody genuinely on leave gets
# chased for a worklog they were never going to write.
#
# Plenty of people say so in the doc itself, which is the most cooperative
# thing they could do and was until now completely ignored. Pooja typed "ON
# LEAVE" into her One Stop Doc and was emailed to ask where her hours were.
#
# Two lists, because they carry different risks. A phrase of two or more
# words is unmistakable and may be followed by a reason ("on leave —
# personal"). A single word is not: "leave" is the first word of "leave
# management feature", so those only count when they are the ENTIRE cell.
LEAVE_PHRASES = (
    "on leave", "sick leave", "casual leave", "paid leave", "unpaid leave",
    "medical leave", "annual leave", "clubbed leave", "maternity leave",
    "paternity leave", "half day leave", "public holiday", "comp off",
    "compensatory off", "week off", "day off", "on holiday", "on vacation",
)
LEAVE_WORDS = ("leave", "off", "holiday", "vacation", "pto", "absent",
               "leaves", "holidays")

MAX_LEAVE_EXTRA_WORDS = 4      # "on leave personal emergency" is still leave


def looks_like_leave(text) -> str:
    """The leave this cell declares, tidied for display — or ''.

    Deliberately narrow. Saying nothing is cheap: the attendance sheet
    usually answers instead, and a false positive here excuses somebody from
    a day they actually worked, which is the one mistake nobody would spot.
    """
    plain = _normalise(text)
    if not plain:
        return ""
    for phrase in LEAVE_PHRASES:
        if plain == phrase:
            return phrase.capitalize()
        if plain.startswith(phrase + " "):
            extra = plain[len(phrase):].split()
            if len(extra) <= MAX_LEAVE_EXTRA_WORDS:
                return phrase.capitalize()
    if plain in LEAVE_WORDS:
        if plain.startswith("leave"):
            return "On leave"
        # "PTO" is an abbreviation and .capitalize() renders it "Pto", which
        # then goes on somebody's card in their manager's email.
        return plain.upper() if len(plain) <= 3 else plain.capitalize()
    return ""


def leave_declared_in_doc(work: str) -> str:
    """The leave a whole DAY declares, or ''.

    Every piece of the day has to say it. A day that was half leave and half
    real work is a worked day — the hours belong to somebody, and excusing
    the whole day because one row said "half day leave" would lose them.
    """
    pieces = [p for p in str(work or "").split(" / ") if p.strip()]
    if not pieces:
        return ""
    said = [looks_like_leave(p) for p in pieces]
    return said[0] if all(said) else ""


def similarity(a: str, b: str) -> float:
    a, b = _normalise(a), _normalise(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# --- the individual checks --------------------------------------------------

def check_not_logged(entry, history, cfg) -> list:
    """Nothing logged today, plus how long the streak of misses is."""
    if entry.state != "not_logged":
        return []

    streak = 1 + _trailing_miss_streak(history)

    # If EVERY day we can see was a miss, the real streak is longer than the
    # window and the number is a floor, not a count. Saying "11th day" for a
    # fortnight is worse than saying nothing: it reads as a precise fact,
    # and the person reading it stops believing the number.
    ran_out = bool(history) and _trailing_miss_streak(history) == len(history)
    label = (f"missing · {streak}+ days" if ran_out
             else f"missing · {_ordinal(streak)} day")
    said = f"{streak} or more" if ran_out else str(streak)

    if streak >= cfg["checks"]["missed_alert_hr_after"]:
        return [Flag("MISSED_STREAK", label, 3,
                     f"{entry.person.name} has not logged for {said} working days running.")]
    if streak >= cfg["checks"]["missed_notify_manager_after"]:
        # NOT "manager copied": nobody is copied on anything. Every reminder
        # goes to one address, the person's own. What actually happens at
        # this point is that the day turns severity 3 and the person moves
        # into "Needs you today" on their manager's summary — which is the
        # very card this sentence appears on, so telling Praneeth that
        # Praneeth has been copied was both untrue and circular.
        #
        # The ordinal rather than the word "Second", because the threshold is
        # a config setting and moving it used to leave the text behind.
        return [Flag("MISSED_STREAK", label, 3,
                     f"{_ordinal(streak)} day in a row with nothing logged.")]
    return [Flag("NOT_LOGGED", "not logged", 3, "First miss. Nudged.")]


def check_unreadable(entry, history, cfg) -> list:
    """The doc could not be opened or did not match the template.

    Severity 2, not 3 — this is a fault to fix, not a person who failed to
    submit, and the wording keeps that distinction visible.
    """
    if entry.state != "unreadable":
        return []
    # "doc unreadable" is wrong for somebody with no link in the registry:
    # there is no doc, so nothing failed to read, and the chip sent whoever
    # saw it into a sheet's sharing settings for a sheet nobody ever named.
    # Same distinction the card's status line makes, and they have to agree.
    label = ("doc unreadable" if (entry.person.doc_url or "").strip()
             else "no doc link")
    return [Flag("UNREADABLE", label, 2,
                 f"{entry.problem}. Not counted as a missed submission.")]


def check_incomplete(entry, history, cfg) -> list:
    """Required columns left empty."""
    if not entry.is_logged:
        return []

    missing = []
    for field in cfg["doc"]["required"]:
        # `date` is special: the row was found *by* its date, so if we have a
        # logged entry at all the date was necessarily present.
        value = entry.day if field == "date" else getattr(entry, field, "")
        if not str(value or "").strip():
            names = cfg["doc"]["columns"][field]
            fallback = names[0] if isinstance(names, list) else names
            missing.append(cfg["doc"].get("labels", {}).get(field, fallback))
    if not missing:
        return []

    # Three quite different situations arrive here looking identical, and
    # they need three different people to do something about them:
    #
    #   the doc HAS NO SUCH COLUMN   -> the template needs a column adding
    #   the column holds junk        -> the columns are mismatched
    #   the cell is genuinely blank  -> the person forgot to fill it in
    #
    # Only the last is the employee's to fix, so the flag has to distinguish.
    absent = [c for c in getattr(entry, "missing_columns", []) or []]
    blank = [c for c in missing if c not in absent]

    parts, labels = [], []
    if absent:
        labels.append("no " + "/".join(a.lower() for a in absent) + " column")
        parts.append(f"This doc has no {', '.join(absent)} column at all — "
                     f"nothing was left blank. Add the column to their sheet, "
                     f"or drop the field from `required` in config.")
    if blank:
        labels.append(", ".join(b.lower() for b in blank) + " missing")
        parts.append(f"Left blank: {', '.join(blank)}.")

    raw = str(getattr(entry, "hours_raw", "") or "").strip()
    if "Hours" in blank and raw:
        parts.append(f'The hours column is not empty — it contains '
                     f'"{_clip(raw, 40)}", which is not a duration, so the '
                     f'column matched as hours is probably the wrong one. '
                     f'Run: py explain.py "{entry.person.name}" --raw')

    return [Flag("INCOMPLETE", " · ".join(labels), 2, " ".join(parts))]


def check_hours_sane(entry, history, cfg) -> list:
    """More hours in a day than a day has.

    Worth its own check because the number is not merely odd, it is evidence
    of a reading fault: an hours column that holds a running total, or
    several days collapsed onto one date. Printing "59.25h" as though it were
    a fact makes the whole board untrustworthy — better to say plainly that
    it cannot be right.
    """
    if not entry.is_logged or not entry.hours:
        return []
    try:
        hours = float(entry.hours)
    except ValueError:
        return []

    limit = cfg["checks"].get("max_hours_per_day", 24)
    if hours <= limit:
        return []
    return [Flag("HOURS_IMPLAUSIBLE", f"{hours:g}h — cannot be right", 2,
                 f"{hours:g} hours logged for one day. Usually means the hours "
                 f"column is a running total, or several days were read as "
                 f"one. Run: py explain.py \"{entry.person.name}\" "
                 f"--date {entry.day}")]


def check_day_split(entry, history, cfg) -> list:
    """Today's rows are in two separate places in the sheet.

    One day's work is one block. Rows for the same date sitting in two blocks
    means one of two things, and both of them double the day: the date has
    been written twice — people build next week's tables in advance and then
    fill one of the copies in — or a day between them lost its date banner
    and its rows were swept into this one.

    This exists because `hours_sane` only catches the case where the doubling
    happens to cross twenty-four hours. A real nine-hour Tuesday written
    twice comes to eighteen, which no ceiling catches and which a manager
    reading "Logged · 18h" has no way to question. The cause is visible in
    the sheet either way, so it is named rather than inferred from the size
    of the number.
    """
    if not entry.is_logged:
        return []
    blocks = list(entry.blocks_at or [])
    if len(blocks) < 2:
        return []

    where = " and ".join(f"{first}–{last}" if last > first else str(first)
                         for first, last in blocks)
    run_it = (f"Run: py explain.py \"{entry.person.name}\" --date {entry.day}")

    # Two shapes, and they need opposite things done to them. An exact repeat
    # has already been left out of the figure, so the number above is right
    # and the sheet is what needs tidying. Two DIFFERENT blocks are both
    # counted, because they might be a split shift — and if they are not,
    # the figure above is too big and somebody has to look.
    if entry.duplicate_blocks:
        times = len(blocks)
        return [Flag("DAY_SPLIT", "logged twice?", 2,
                     f"This day is written {times} times in the sheet (lines "
                     f"{where}), with the same rows each time — so it is "
                     f"counted once, and the figure above is for one day. "
                     f"The repeat still wants deleting. {run_it}")]
    return [Flag("DAY_SPLIT", "logged twice?", 2,
                 f"Today's rows are in {len(blocks)} separate places in the "
                 f"sheet (lines {where}), and they do not say the same thing, "
                 f"so both are counted. Either it is a split shift, or a day "
                 f"in between lost its date and was read as this one. "
                 f"{run_it}")]


def check_repeat(entry, history, cfg) -> list:
    """Today's text is near-identical to something this person wrote recently.

    This is the check that answers 'some people might take advantage', and it
    does it without anyone having to remember what was written yesterday.
    """
    if not entry.is_logged:
        return []

    today_text = f"{entry.one_liner} {entry.work}".strip()
    if len(_normalise(today_text)) < 12:
        return []

    lookback = cfg["checks"]["repeat_lookback_entries"]
    threshold = cfg["checks"]["repeat_similarity"]

    best, best_day = 0.0, None
    for past in history[-lookback:]:
        past_text = f"{past.get('one_liner','')} {past.get('work','')}".strip()
        score = similarity(today_text, past_text)
        if score > best:
            best, best_day = score, past.get("date")

    if best >= threshold:
        pct = int(round(best * 100))
        when = f" as {best_day}" if best_day else " as a recent entry"
        return [Flag("REPEAT", f"{pct}% same as before", 2,
                     f"Today's entry is {pct}% identical to the same person's entry{when}.")]
    return []


def _blocked_reason(status: str, text: str, cfg):
    """Why this looks blocked, or None. The REASON, not just a yes/no.

    A flag that says "blocked" and nothing else sends whoever reads it off to
    open the person's doc and hunt for the cause — which is the manual work
    this whole system exists to remove. So every blocked flag has to carry
    the evidence that produced it.

    The Status field is matched as a whole value and the text only against
    phrases — never the bare word "blocked", or an entry like "cleared the
    blocked items on the board" would be flagged as a blocker.
    """
    status_norm = _normalise(status)
    if status_norm and status_norm in [_normalise(v)
                                       for v in cfg["checks"]["blocked_status_values"]]:
        return f'the Status column says "{status.strip()}"'

    text_norm = _normalise(text)
    for phrase in cfg["checks"]["blocked_phrases"]:
        if _normalise(phrase) in text_norm:
            return f'the entry contains the phrase "{phrase}"'
    return None


def _looks_blocked(status: str, text: str, cfg) -> bool:
    return _blocked_reason(status, text, cfg) is not None


def check_blocked(entry, history, cfg) -> list:
    """Marked blocked, and how many days running."""
    if not entry.is_logged:
        return []

    # A filled-in Roadblocks/Blockers column is the strongest signal there is —
    # the person has explicitly said they are stuck. Trust it over any keyword.
    stated = str(getattr(entry, "blockers", "") or "").strip()
    if stated:
        why = f'the Roadblocks column says "{_clip(stated)}"'
    else:
        why = _blocked_reason(entry.status,
                              f"{entry.one_liner} {entry.work}", cfg)
        if not why:
            return []

    days = 1 + _trailing_blocked_streak(history, cfg)

    if days >= cfg["checks"]["blocked_alert_after_days"]:
        sev, note = 3, f"Blocked {days} working days running — on HR's board."
    elif days >= cfg["checks"]["blocked_escalate_after_days"]:
        # Same correction as the missed-day streak above: no one is copied.
        sev, note = 2, f"Blocked {days} days running."
    else:
        sev, note = 2, "Raised a blocker today."

    return [Flag("BLOCKED", f"blocked · {_ordinal(days)} day", sev,
                 f"{note} Flagged because {why}.")]


# Each check has a switch name so it can be turned off in config without
# anyone editing this file. Which checks a company wants is a judgement about
# how it manages people, not a technical decision — so it belongs in
# config.yaml where it can be argued about and changed back.
ALL_CHECKS = [
    ("unreadable", check_unreadable),
    ("not_logged", check_not_logged),
    ("incomplete", check_incomplete),
    ("hours_sane", check_hours_sane),
    ("day_split", check_day_split),
    ("repeat", check_repeat),
    ("blocked", check_blocked),
]


def enabled_checks(cfg) -> list:
    """The checks this company has switched on. Anything not mentioned is on."""
    switches = (cfg.get("checks", {}) or {}).get("enabled", {}) or {}
    return [(name, fn) for name, fn in ALL_CHECKS if switches.get(name, True)]


def run_all(entry, history, cfg) -> None:
    """Apply every enabled check to one entry, newest-first by severity.

    A day the person was not working carries no flags at all. Running the
    checks and then hiding the flags would be worse than not running them:
    the streak counter would still see a gap, and someone back from a week
    of leave would be greeted with "missing · 5th day".

    "Not working" here has to mean the day, not the emptiness of the doc.
    Asking `is_off` alone let anybody who typed a line on their leave day
    back into the checks, and the first thing the checks noticed was that
    their leave day had no hours on it.
    """
    if getattr(entry, "not_working", False) or getattr(entry, "is_off", False):
        entry.flags = []
        return

    flags = []
    for _name, check in enabled_checks(cfg):
        flags.extend(check(entry, history, cfg))
    entry.flags = sorted(flags, key=lambda f: -f.severity)


# --- small helpers ----------------------------------------------------------

def _trailing_miss_streak(history) -> int:
    """How many of the most recent past days were misses."""
    streak = 0
    for past in reversed(history):
        if past.get("state") == "not_logged":
            streak += 1
        else:
            break
    return streak


def _trailing_blocked_streak(history, cfg) -> int:
    streak = 0
    for past in reversed(history):
        if past.get("state") != "logged":
            break
        text = f"{past.get('one_liner','')} {past.get('work','')}"
        if str(past.get("blockers", "") or "").strip() or _looks_blocked(
                past.get("status", ""), text, cfg):
            streak += 1
        else:
            break
    return streak


def _clip(text: str, limit: int = 70) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"