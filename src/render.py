"""Building the Today tab rows and the HTML emails.

Kept separate from everything else so the wording and layout can be changed
without touching any logic.
"""

import re
import html as _html   # renamed: 'html' is used as a local below
from datetime import date

from checks import _clip, similarity

# ---------------------------------------------------------------- Today tab

TODAY_HEADERS = ["Name", "Team", "Hours", "Today in one line", "Flags", "Full entry"]


def today_rows(entries) -> list[list]:
    """One row per person, anything needing attention sorted to the top."""
    ordered = sorted(
        entries,
        key=lambda e: (-e.worst_severity, e.person.team.lower(), e.person.name.lower()),
    )
    rows = []
    for e in ordered:
        rows.append([
            e.person.name,
            e.person.team,
            e.hours,
            e.summary_line,
            " · ".join(f.label for f in e.flags),
            e.person.doc_url,
        ])
    return rows


def archive_rows(entries) -> list[list]:
    """Append-only history. One row per person per day, everything kept."""
    rows = []
    for e in entries:
        rows.append([
            e.day.isoformat(),
            e.person.name,
            e.person.email,
            e.person.team,
            e.person.manager_email,
            e.state,
            e.project,
            e.one_liner,
            e.work,
            e.hours,
            e.status,
            " · ".join(f.code for f in e.flags),
            e.person.doc_url,
        ])
    return rows


ARCHIVE_HEADERS = ["Date", "Name", "Email", "Team", "Manager", "State", "Project",
                   "One line", "What was done", "Hours", "Status", "Flags", "Doc URL"]


# ------------------------------------------------------------------- emails
#
# Design rules these follow, all of them learned from the first version being
# hard to read:
#
#   1. Answer the reader's question in the first two seconds. A manager wants
#      "is anything wrong?"; HR wants "which teams need me?". So both emails
#      open with a count and lead with the exceptions.
#   2. Never mix "needs attention" in with "fine". Sorting by severity still
#      leaves the reader scanning every row to find the boundary; separate
#      headed sections put it in one place.
#   3. A day's work is a LIST of tasks, so show a list. Nine tasks joined by
#      slashes is a wall of text that nobody reads to the end of.
#   4. Reasons come after the thing they explain, never before it.
#
# Styles are inline rather than in a stylesheet. Some mail clients drop a
# <style> block entirely, and a layout that collapses in Outlook is worse
# than a plain one that holds everywhere.

INK = "#16232b"
MUTED = "#6b7a88"
FAINT = "#8b98a5"
LINE = "#e3e9ee"
PAGE = "#f4f6f8"
LINK = "#1a5fa8"

RED, RED_BG, RED_LINE = "#a3271d", "#fdeceb", "#f0cdc9"
AMBER, AMBER_BG, AMBER_LINE = "#8a5a00", "#fdf4e3", "#efdcb4"
GREEN, GREEN_BG = "#0d6b52", "#e9f5f1"

FONT = ("-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
        "'Helvetica Neue',Arial,sans-serif")


def esc(value) -> str:
    """Worklog text is user input and goes straight into HTML.

    One person writing "fixed the <div> overflow" or "Tom & Jerry migration"
    is enough to mangle the whole email, so nothing reaches the page without
    passing through here.
    """
    return _html.escape(str(value or ""), quote=True)


def _link(url, text, colour=LINK, bold=False) -> str:
    """A link, or plain text when there is no usable URL behind it."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return esc(text)
    weight = "600" if bold else "400"
    return (f'<a href="{esc(url)}" target="_blank" style="color:{colour};'
            f'text-decoration:none;font-weight:{weight}">{esc(text)}</a>')


def _chip(text, tone="amber") -> str:
    fg, bg, br = {
        "red": (RED, RED_BG, RED_LINE),
        "amber": (AMBER, AMBER_BG, AMBER_LINE),
        "green": (GREEN, GREEN_BG, GREEN_BG),
    }[tone]
    return (f'<span style="display:inline-block;font-size:11px;line-height:16px;'
            f'padding:2px 9px;border-radius:10px;background:{bg};color:{fg};'
            f'border:1px solid {br};margin:0 6px 4px 0;white-space:nowrap">'
            f'{esc(text)}</span>')


_MORE = re.compile(r"\s*\(\+\d+\s+more\)\s*$")
MAX_BULLETS = 6


def _tasks(entry) -> list:
    """The day's work as separate items, because that is what it is."""
    raw = (entry.work or "").split(" / ")
    return [t.strip() for t in raw if t.strip()]


def _section(title, note="") -> str:
    """Plain uppercase section label. Used by the HR board, which reads well
    as it is — the manager email needs more structure, so it uses the ruled
    variant below."""
    sub = (f'<span style="font-weight:400;color:{FAINT};font-size:12px;'
           f'letter-spacing:0;text-transform:none;margin-left:8px">'
           f'{esc(note)}</span>' if note else "")
    return (f'<tr><td style="padding:22px 0 2px;font-size:11px;font-weight:700;'
            f'letter-spacing:.09em;text-transform:uppercase;color:{FAINT}">'
            f'{esc(title)}{sub}</td></tr>')


def _rule_heading(title, note="", colour=None) -> str:
    """A section label, coloured by how urgent the section is.

    An earlier version drew a hairline out to the right of the label. It did
    not render reliably even in Chromium, and anything that fragile in a
    browser has no chance in Outlook — so the colour does the work instead:
    amber for "needs a look", red for "not logged", grey for the rest.
    """
    colour = colour or FAINT
    sub = (f'<span style="font-weight:400;color:{FAINT};font-size:12px;'
           f'letter-spacing:0;text-transform:none;padding-left:8px">'
           f'{esc(note)}</span>' if note else "")
    return (f'<tr><td style="padding:22px 2px 6px;font-size:11px;font-weight:700;'
            f'letter-spacing:.11em;text-transform:uppercase;color:{colour}">'
            f'{esc(title)}{sub}</td></tr>')


def _stat(number, label, tone="ink") -> str:
    colour = {"ink": INK, "red": RED, "amber": AMBER, "green": GREEN}[tone]
    return (f'<td style="padding:0 22px 0 0">'
            f'<div style="font-size:22px;font-weight:700;color:{colour};'
            f'line-height:26px">{esc(number)}</div>'
            f'<div style="font-size:11px;color:{FAINT};letter-spacing:.04em;'
            f'text-transform:uppercase;padding-top:2px">{esc(label)}</div></td>')


def _bar(done, total) -> str:
    """A progress bar built from table cells, because divs with percentage
    widths are unreliable in Outlook and this has to be right at a glance."""
    total = max(total, 1)
    pct = int(round(100 * done / total))
    fill = GREEN if done == total else (AMBER if done else RED)
    empty = f'<td style="background:{LINE};height:6px;font-size:0">&nbsp;</td>'
    filled = f'<td width="{pct}%" style="background:{fill};height:6px;font-size:0">&nbsp;</td>'
    cells = filled if pct >= 100 else (filled + empty if pct else empty)
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="border-radius:3px;overflow:hidden;margin:6px 0 0">'
            f'<tr>{cells}</tr></table>')


def _shell(title, subtitle, stats, body, footer, eyebrow="") -> str:
    stat_row = (f'<table cellpadding="0" cellspacing="0" border="0" '
                f'style="margin:16px 0 0"><tr>{stats}</tr></table>'
                if stats else "")
    # A small label above the title, so the email announces what it is before
    # it announces whose it is. Only the manager mail uses one — HR's title
    # already says "Worklog board".
    brow = (f'<div style="font-size:10px;font-weight:700;letter-spacing:.14em;'
            f'text-transform:uppercase;color:{FAINT};padding:0 0 6px">'
            f'{esc(eyebrow)}</div>' if eyebrow else "")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:{PAGE};font-family:{FONT}">
<table cellpadding="0" cellspacing="0" border="0" width="100%"
       style="background:{PAGE};padding:24px 12px">
 <tr><td align="center">
  <table cellpadding="0" cellspacing="0" border="0" width="640"
         style="max-width:640px;width:100%;background:#fff;border:1px solid {LINE};
                border-radius:12px;overflow:hidden">
    <tr><td style="height:4px;background:{INK};font-size:0;line-height:0">&nbsp;</td></tr>
    <tr><td style="padding:20px 26px;border-bottom:1px solid {LINE}">
      {brow}
      <div style="font-size:21px;font-weight:700;color:{INK};letter-spacing:-.3px">
        {title}</div>
      <div style="font-size:13px;color:{MUTED};padding-top:3px">{subtitle}</div>
      {stat_row}
    </td></tr>
    <tr><td style="padding:0 26px 24px">
      <table cellpadding="0" cellspacing="0" border="0" width="100%">{body}</table>
    </td></tr>
    <tr><td style="padding:14px 26px;background:#fafbfc;border-top:1px solid {LINE};
                   font-size:11px;line-height:17px;color:{FAINT}">{footer}</td></tr>
  </table>
 </td></tr>
</table></body></html>"""



# ═══════════════════════════════════════════════════ the manager's email
#
# "The Ledger". Warm paper, a navy masthead, names and figures set in a serif
# against a sans body — deliberately unlike the grey-and-blue look every other
# automated email has, because a report people actually read is worth more
# than one that is merely correct.
#
# The part that earns its place is the five bars beside each name. A single
# day's hours cannot tell a manager whether it is normal for that person:
# eight hours after a week of eight is nothing, two hours after a week of
# eight is a conversation. The bars put today in context without anyone
# opening a doc — and they are table cells with background colours, so they
# survive clients that block images and strip SVG.

SERIF = "Georgia,'Iowan Old Style','Times New Roman',serif"
NAVY = "#132330"
PAPER = "#f1eee9"          # warm, not the usual cold grey
CARD_LINE = "#e4e1db"

GOLD, GOLD_SOFT, GOLD_TINT = "#8a6414", "#f6efdf", "#fffdf8"
CRIMSON, CRIMSON_SOFT, CRIMSON_TINT = "#9c2f22", "#f9ebe8", "#fffbfa"
FOREST, FOREST_SOFT = "#2c6a51", "#e8f2ed"
STONE, STONE_SOFT = "#7d8892", "#eef0f1"

MAX_TASKS = 6
TRAIL_DAYS = 5
TRAIL_HEIGHT = 24

# A day shorter than this is drawn in red — both today's figure and the bar
# for any earlier day. Overridable from config (checks.full_day_hours) so a
# company with a seven-hour day, or a part-time team, is not painted red
# every evening. It is a reading cue only: nothing is flagged, nobody is
# emailed about it, and the system has no idea who was on approved leave.
FULL_DAY_HOURS = 7.5


def _mono(person, ink, soft) -> str:
    """Initials in a rounded square, tinted to match the person's status."""
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="40">'
            f'<tr><td width="40" height="40" align="center" valign="middle" '
            f'style="width:40px;height:40px;background:{soft};border-radius:9px;'
            f'font-family:{SERIF};font-size:15px;color:{ink};text-align:center">'
            f'{esc(person.initials)}</td></tr></table>')


def _trail(entry, full_day=FULL_DAY_HOURS) -> str:
    """This person's previous working days as small bars.

    Three states, and they are genuinely different things:

        green   a full day
        red     logged, but short of a full day
        grey    nothing logged at all

    Keeping "short" and "nothing" apart matters — one is a person who worked
    a half day, the other is a person who wrote nothing down, and collapsing
    them into one colour would hide which.

    Empty when there is no history to show: a row of grey stubs on the very
    first run would imply five days of nothing, which would be a lie.
    """
    days = (getattr(entry, "history", None) or [])[-TRAIL_DAYS:]
    if not days:
        return ""

    hours = [float(d.get("hours") or 0) for d in days]
    # Scale to the full day, not to the person's own peak — otherwise a week
    # of four-hour days draws five full-height bars and looks like a full week.
    peak = max(hours + [full_day])

    cells = ""
    for value in hours:
        if value > 0:
            bar = max(3, int(round(TRAIL_HEIGHT * value / peak)))
            colour = FOREST if value >= full_day else CRIMSON
        else:
            bar, colour = 3, "#dfdcd6"
        gap = TRAIL_HEIGHT - bar
        cells += (f'<td width="10" valign="bottom" style="width:10px;padding:0 2px">'
                  f'<table cellpadding="0" cellspacing="0" border="0" width="100%">'
                  f'<tr><td height="{gap}" style="height:{gap}px;font-size:0;'
                  f'line-height:0">&nbsp;</td></tr>'
                  f'<tr><td height="{bar}" style="height:{bar}px;background:{colour};'
                  f'border-radius:2px;font-size:0;line-height:0">&nbsp;</td></tr>'
                  f'</table></td>')

    return (f'<table cellpadding="0" cellspacing="0" border="0" align="right" '
            f'style="margin:7px 0 0"><tr>{cells}</tr>'
            f'<tr><td colspan="{len(hours)}" style="padding-top:5px;font-size:9px;'
            f'letter-spacing:.09em;text-transform:uppercase;color:{FAINT};'
            f'text-align:right">prev {len(hours)} days</td></tr></table>')


def _numbered(items, accent, doc_url) -> str:
    """The day's tasks, numbered, capped, with the remainder offered honestly."""
    if not items:
        return ""
    rows = ""
    for i, text in enumerate(items[:MAX_TASKS], 1):
        rows += (f'<tr>'
                 f'<td width="22" valign="top" style="width:22px;font-family:{SERIF};'
                 f'font-size:11px;color:{accent};line-height:21px;padding:0 8px 0 0">'
                 f'{i:02d}</td>'
                 f'<td style="font-size:13.5px;line-height:21px;color:{MUTED};'
                 f'padding-bottom:4px">{esc(text)}</td></tr>')
    rest = len(items) - MAX_TASKS
    if rest > 0:
        rows += (f'<tr><td></td><td style="padding-top:3px;font-size:12px">'
                 f'{_link(doc_url, f"{rest} more in the doc →", accent, bold=True)}'
                 f'</td></tr>')
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="margin:11px 0 0">{rows}</table>')


def _pill(text, ink, soft) -> str:
    return (f'<span style="display:inline-block;font-size:10px;font-weight:700;'
            f'letter-spacing:.1em;text-transform:uppercase;color:{ink};'
            f'background:{soft};border-radius:4px;padding:3px 8px;'
            f'margin:0 5px 4px 0">{esc(text)}</span>')


def _name_link(person) -> str:
    """The person's name, set in the serif, linked to their doc.

    Falls back to plain text when the registry has no URL for them. Writing
    the anchor inline produced href="" for those people — a link that goes
    nowhere, which is worse than no link, and it looks like a fault.
    """
    style = (f'font-family:{SERIF};font-size:18px;color:{INK};'
             f'text-decoration:none;letter-spacing:-.2px')
    url = (getattr(person, "doc_url", "") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return f'<span style="{style}">{esc(person.name)}</span>'
    return (f'<a href="{esc(url)}" target="_blank" style="{style}">'
            f'{esc(person.name)}</a>')


def _hours_value(entry):
    """Today's hours as a number, or None when there isn't one."""
    try:
        return float(entry.hours)
    except (TypeError, ValueError):
        return None


def _ledger_card(entry, ink, soft, tint="#ffffff", full_day=FULL_DAY_HOURS) -> str:
    """One person's day."""
    items = _tasks(entry)

    if entry.hours:
        suffix = (f'<span style="font-size:10px;color:{FAINT}"> est.</span>'
                  if getattr(entry, "hours_are_estimates", False) else "")
        # Red when the day came up short. A colour, not a flag: the system
        # does not know who was on half a day's leave, so it says what it saw
        # and leaves the judgement to the person reading.
        value = _hours_value(entry)
        tone = CRIMSON if (value is not None and value < full_day) else INK
        figure = (f'<div style="font-family:{SERIF};font-size:24px;color:{tone};'
                  f'line-height:26px;text-align:right">{esc(entry.hours)}'
                  f'<span style="font-size:12px;color:{FAINT}">h</span>'
                  f'{suffix}</div>')
    elif entry.is_logged:
        # Logged, but no usable hours. An em dash says "we looked and there
        # was nothing" — a blank space says nothing at all.
        figure = (f'<div style="font-family:{SERIF};font-size:24px;color:{FAINT};'
                  f'line-height:26px;text-align:right">&mdash;</div>')
    else:
        figure = ""

    # A summary the person wrote themselves says something the task list
    # cannot. One that was generated from their first task says it twice.
    lead = _MORE.sub("", entry.one_liner or "")
    if lead and items and similarity(lead, items[0]) > 0.8:
        lead = ""
    lead_html = (f'<div style="padding:9px 0 0;font-size:14px;line-height:21px;'
                 f'color:{INK}">{esc(lead)}</div>' if lead else "")

    chips = "".join(_pill(f.label, ink, soft) for f in entry.flags)
    note = (" ".join(f.detail for f in entry.flags if f.detail)
            or entry.problem or entry.note)
    note_html = (f'<div style="margin:12px 0 0;padding:10px 12px;background:#faf9f7;'
                 f'border-left:2px solid {ink};font-size:12px;line-height:18px;'
                 f'color:{MUTED}">{esc(note)}</div>' if note else "")

    return f"""<tr><td style="padding:0 0 14px">
 <table cellpadding="0" cellspacing="0" border="0" width="100%"
        style="background:{tint};border:1px solid {CARD_LINE};border-radius:3px">
  <tr><td style="padding:18px 20px 19px">
   <table cellpadding="0" cellspacing="0" border="0" width="100%">
    <tr>
     <td width="52" valign="top" style="width:52px;padding:2px 12px 0 0">
       {_mono(entry.person, ink, soft)}</td>
     <td valign="top">
       {_name_link(entry.person)}
       {f'<div style="padding:7px 0 0">{chips}</div>' if chips else ''}
     </td>
     <td width="120" align="right" valign="top" style="width:120px">
       {figure}{_trail(entry, full_day)}</td>
    </tr>
   </table>
   {lead_html}
   {_numbered(items, ink, entry.person.doc_url)}
   {note_html}
  </td></tr>
 </table></td></tr>"""


def _ledger_heading(text, colour, note="") -> str:
    sub = (f'<span style="font-weight:400;letter-spacing:0;text-transform:none;'
           f'font-size:12px;color:{FAINT};padding-left:10px">{esc(note)}</span>'
           if note else "")
    return (f'<tr><td style="padding:12px 2px">'
            f'<span style="font-size:11px;font-weight:700;letter-spacing:.16em;'
            f'text-transform:uppercase;color:{colour}">{esc(text)}</span>{sub}'
            f'</td></tr>')


def _day_bar(clean, flagged, absent) -> str:
    """The whole team's day as one stacked line.

    Widths are worked out so they always add up to 100 — rounding each one
    independently leaves a sliver of background showing at the end, which
    reads as a rendering fault.
    """
    total = clean + flagged + absent
    if total <= 0:
        return ""
    parts = [(clean, FOREST), (flagged, GOLD), (absent, CRIMSON)]
    parts = [(n, c) for n, c in parts if n]

    cells, used = "", 0
    for i, (count, colour) in enumerate(parts):
        width = (100 - used) if i == len(parts) - 1 else round(100 * count / total)
        used += width
        cells += (f'<td width="{width}%" style="background:{colour};height:8px;'
                  f'font-size:0;line-height:0">&nbsp;</td>')
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="border-radius:4px;overflow:hidden;margin:18px 0 0">'
            f'<tr>{cells}</tr></table>')


# ─────────────────────────────────────────── the digest look, in an email
#
# Warm paper, one white masthead card, then one card per person with a
# coloured edge. The interactive version of this design has a search box,
# filter tabs and a sort menu; none of those can work in an inbox, so the
# email keeps the parts that are just *reading* — the counts, the spotlight,
# the cards — and the attached board keeps the parts you click.

DIGEST_PAPER = "#f7f5f1"
DIGEST_CARD = "#ffffff"
DIGEST_EDGE = "#e2ded6"
DIGEST_TITLE = "#245544"
DIGEST_TEXT = "#22303a"
DIGEST_MUTED = "#5b6b76"
DIGEST_FAINT = "#8b9aa4"

# accent, chip background, card tint, card border, status text
TONE_MISSING = ("#9c2f22", "#d9584a", "#fdeae7", "#f1cec8", "#9c2f22")
TONE_FLAGGED = ("#8a6414", "#d9a83c", "#fdfbf4", "#eadfc4", "#8a6414")
TONE_BROKEN = ("#6c7d88", "#8b9aa4", "#f4f2ee", "#e2ded6", "#5b6b76")
# Leave is grey on purpose. It is not a warning, not an achievement, and not
# a miss: it is a day that was never expected, and the colour should say so.
TONE_OFF = ("#7a8894", "#9aa7b1", "#f6f5f2", "#e6e3dd", "#5b6b76")
TONE_CLEAN = ("#2c6a51", "#3f7d67", "#ffffff", "#e2ded6", "#2c6a51")


def _digest_mono(person, accent) -> str:
    """The initial in a rounded square. A flat colour, not the gradient the
    web version uses — half of the mail clients would drop it."""
    letter = esc((person.name or "?").strip()[:1].upper() or "?")
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="44">'
            f'<tr><td width="44" height="44" align="center" valign="middle" '
            f'style="width:44px;height:44px;background:{accent};'
            f'border-radius:12px;font-size:17px;font-weight:700;color:#ffffff;'
            f'text-align:center">{letter}</td></tr></table>')


def _digest_chip(text, background) -> str:
    return (f'<span style="display:inline-block;font-size:10px;font-weight:700;'
            f'letter-spacing:.09em;text-transform:uppercase;color:#ffffff;'
            f'background:{background};border-radius:6px;padding:3px 9px;'
            f'margin:0 6px 4px 0;white-space:nowrap">{esc(text)}</span>')


def _digest_figure(entry, accent, full_day) -> str:
    """The number on the right: hours, or an honest word when there is none."""
    if entry.hours:
        value = _hours_value(entry)
        short = value is not None and value < full_day
        colour = "#9c2f22" if short else accent
        # An ETA is not time spent. The number is still worth showing; the
        # label is what keeps it from being read as a measurement.
        label = ("est. hours" if getattr(entry, "hours_are_estimates", False)
                 else "hours")
        figure = esc(entry.hours)
    elif getattr(entry, "not_working", False) or getattr(entry, "is_off", False):
        # Before is_logged, not after it. A leave day with a line written on
        # it is still a leave day, and reaching the is_logged branch first
        # labelled it "no data" — which reads as a person who forgot.
        colour, label, figure = DIGEST_FAINT, "not working", "&mdash;"
    elif entry.state == "pending":
        colour, label, figure = DIGEST_FAINT, "not known yet", "&mdash;"
    elif entry.is_logged:
        colour, label, figure = DIGEST_FAINT, "no data", "&mdash;"
    else:
        colour, label, figure = DIGEST_FAINT, "none", "&mdash;"
    return (f'<div style="font-size:27px;font-weight:700;color:{colour};'
            f'line-height:28px;text-align:right">{figure}</div>'
            f'<div style="font-size:9px;font-weight:700;letter-spacing:.11em;'
            f'text-transform:uppercase;color:{DIGEST_FAINT};padding-top:5px;'
            f'text-align:right">{label}</div>')


def _digest_status(entry) -> str:
    """The bold line under the name — what today was, in three words."""
    if getattr(entry, "not_working", False) or getattr(entry, "is_off", False):
        return esc(entry.leave_label)
    if entry.state == "pending":
        # Not "nothing logged today". Nobody knows yet whether anything was
        # owed, and saying they missed a day is a claim the run cannot back.
        return "Attendance not filled in yet"
    if entry.state == "unreadable":
        return "Doc could not be read"
    if not entry.is_logged:
        return "Nothing logged today"
    if not entry.hours:
        return "Logged &middot; hours not recorded"
    value = _hours_value(entry)
    if value is not None and value < FULL_DAY_HOURS:
        return "Logged &middot; short day"
    return "Logged"


def _digest_card(entry, tone, full_day=FULL_DAY_HOURS, note_said=False) -> str:
    """One person's day.

    `note_said` is set for whoever the spotlight above already explained —
    printing their reason twice, six centimetres apart, reads as a fault.
    """
    accent, chip_bg, tint, border, status_fg = tone
    items = _tasks(entry)

    chips = "".join(_digest_chip(f.label, chip_bg) for f in entry.flags)

    # What they did: their own summary if they wrote one, otherwise the tasks.
    lead = _MORE.sub("", entry.one_liner or "")
    if lead and items and similarity(lead, items[0]) > 0.8:
        lead = ""
    body_text = lead or " ".join(items[:MAX_TASKS])
    # A long day is summarised, never silently cut: whatever did not fit is
    # offered as a way into the doc, which is where the rest of it lives.
    rest = ""
    if not lead and len(items) > MAX_TASKS:
        left = len(items) - MAX_TASKS
        rest = (f' <span style="color:{accent};font-weight:700">'
                f'{left} more in the doc &rarr;</span>')
    work = (f'<div style="padding:12px 0 0;font-size:14px;line-height:22px;'
            f'overflow-wrap:anywhere;word-break:break-word;'
            f'color:{DIGEST_MUTED}">{esc(body_text)}{rest}</div>'
            if body_text else "")

    note = (" ".join(f.detail for f in entry.flags if f.detail)
            or entry.problem or entry.note)
    if note_said:
        note = ""
    note_html = (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
                 f'style="margin:13px 0 0;background:#ffffff;border:1px solid '
                 f'{border};border-radius:12px"><tr><td style="padding:12px 15px;'
                 f'font-size:12.5px;line-height:19px;overflow-wrap:anywhere;'
                 f'word-break:break-word;color:{DIGEST_MUTED}">'
                 f'{esc(note)}</td></tr></table>' if note else "")

    count = len(items)
    entries_note = (f'<span style="font-size:11.5px;color:{DIGEST_FAINT};'
                    f'padding-left:12px">{count} '
                    f'{"entry" if count == 1 else "entries"}</span>'
                    if count else "")
    url = (entry.person.doc_url or "").strip()
    linked = url.lower().startswith(("http://", "https://"))
    if linked:
        open_doc = (f'<span style="color:{DIGEST_TITLE};font-weight:700;'
                    f'font-size:12.5px">Open One Stop Doc &rarr;</span>'
                    f'{entries_note}')
    else:
        open_doc = (f'<span style="font-size:12.5px;color:{DIGEST_FAINT}">'
                    f'No doc link in the registry</span>{entries_note}')

    # The whole card is the link — clicking anywhere on a person opens their
    # doc. One anchor wrapping the card, not an anchor per element: nested
    # links are invalid HTML and mail clients unpick them unpredictably.
    # Outlook's Word engine only makes the text inside clickable rather than
    # the whole block, which is why the card still SAYS "Open One Stop Doc".
    open_tag = (f'<a href="{esc(url)}" target="_blank" style="display:block;'
                f'text-decoration:none;color:inherit" title="Open '
                f'{esc(entry.person.name)}&rsquo;s One Stop Doc">'
                if linked else "")
    close_tag = "</a>" if linked else ""

    return f"""<tr><td style="padding:0 0 14px">{open_tag}
 <table cellpadding="0" cellspacing="0" border="0" width="100%"
        style="background:{tint};border:1px solid {border};border-radius:16px">
  <tr>
   <td width="5" style="width:5px;background:{accent};font-size:0;
       border-radius:16px 0 0 16px">&nbsp;</td>
   <td style="padding:18px 20px 19px">
    <table cellpadding="0" cellspacing="0" border="0" width="100%"><tr>
      <td width="56" valign="top" style="width:56px;padding:0 12px 0 0">
        {_digest_mono(entry.person, accent)}</td>
      <td valign="top">
        <span style="font-size:17px;font-weight:700;color:{DIGEST_TEXT}">
          {esc(entry.person.name)}</span>
        <span style="padding-left:8px">{chips}</span>
        <div style="padding:5px 0 0;font-size:13px;font-weight:700;
                    color:{status_fg}">{_digest_status(entry)}</div>
      </td>
      <td width="96" align="right" valign="top" style="width:96px">
        {_digest_figure(entry, accent, full_day)}
        {_trail(entry, full_day)}</td>
    </tr></table>
    {work}
    {note_html}
    <div style="padding:14px 0 0">{open_doc}</div>
   </td>
  </tr>
 </table>{close_tag}</td></tr>"""


def _digest_spotlight(entry, tone) -> str:
    """One person, called out above the rest.

    A manager reading on a phone sees this and nothing else, so it has to be
    the person who actually needs them — and it has to say why in a sentence,
    not in a code.
    """
    accent, chip_bg, tint, border, status_fg = tone
    why = " ".join(f.detail for f in entry.flags if f.detail)
    if not why:
        why = ("Nothing logged today." if not entry.is_logged
               else "Worth a look before the day closes.")

    url = (entry.person.doc_url or "").strip()
    button = ""
    if url.lower().startswith(("http://", "https://")):
        button = (f'<div style="padding:16px 0 0">'
                  f'<a href="{esc(url)}" target="_blank" '
                  f'style="display:inline-block;background:{accent};color:#ffffff;'
                  f'font-size:13.5px;font-weight:700;text-decoration:none;'
                  f'padding:12px 22px;border-radius:10px">'
                  f'Open their One Stop Doc</a></div>')

    return f"""<tr><td style="padding:0 0 18px">
 <table cellpadding="0" cellspacing="0" border="0" width="100%"
        style="background:{tint};border:1px solid {border};border-radius:16px">
  <tr><td style="padding:18px 22px 20px">
    <div style="font-size:10px;font-weight:700;letter-spacing:.13em;
                text-transform:uppercase;color:{accent}">Needs you today</div>
    <div style="padding:8px 0 0;font-size:21px;font-weight:700;
                color:{DIGEST_TEXT}">{esc(entry.person.name)}</div>
    <div style="padding:8px 0 0;font-size:14px;line-height:22px;
                color:{DIGEST_MUTED}">{esc(why)}</div>
    {button}
  </td></tr>
 </table></td></tr>"""


def _digest_bar(clean, flagged, absent) -> str:
    """The team's day as one line, in three colours. Widths always total 100
    — rounding each one on its own leaves a sliver of background showing."""
    total = clean + flagged + absent
    if total <= 0:
        return ""
    parts = [(clean, "#2c6a51"), (flagged, "#d9a83c"), (absent, "#d9584a")]
    parts = [(n, c) for n, c in parts if n]
    cells, used = "", 0
    for i, (count, colour) in enumerate(parts):
        width = (100 - used) if i == len(parts) - 1 else round(100 * count / total)
        used += width
        cells += (f'<td width="{width}%" style="background:{colour};height:9px;'
                  f'font-size:0;line-height:0">&nbsp;</td>')
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="border-radius:5px;overflow:hidden;margin:20px 0 0">'
            f'<tr>{cells}</tr></table>')


# Kept under its old name: the tests, and anything else that reaches for a
# stacked day bar, should not care which design is current.
_day_bar = _digest_bar



# ---------------------------------------------------- a morning that was missed
#
# The catch-up in main.py repairs the Archive quietly, which is right for the
# record and wrong for the reader: a day nobody was told about is a day
# nobody acts on. So a repaired day is announced at the top of both boards,
# in words, with the names.
#
# The banner is shown however many days were missed. Attaching their boards
# is not: past three, an inbox with eight attachments in it is worse than
# none, because the one that matters gets lost among the ones that do not.
# Beyond the cap the banner points at the chart instead, which already
# carries every one of those days and names everybody behind each bar.

MAX_RECOVERED_NAMES = 8


def _recovered_banner(recovered, paper, card, edge, ink, muted, faint,
                      accent) -> str:
    """"Wednesday was missed, here is what was in it" — for either board."""
    if not recovered:
        return ""

    lines = ""
    for day in recovered:
        names = list(day.get("missing") or [])
        shown = names[:MAX_RECOVERED_NAMES]
        who = ""
        if shown:
            more = (f" and {len(names) - len(shown)} more"
                    if len(names) > len(shown) else "")
            who = (f'<div style="padding:3px 0 0;font-size:12.5px;'
                   f'color:{muted}">Nothing logged: '
                   f'{esc(", ".join(shown))}{more}.</div>')
        elif day.get("expected"):
            who = (f'<div style="padding:3px 0 0;font-size:12.5px;'
                   f'color:{muted}">Everybody logged that day.</div>')

        where = ("its own board is attached" if day.get("attached")
                 else "click that day on the chart in the attached board")
        lines += (f'<tr><td style="padding:7px 0 0">'
                  f'<div style="font-size:13.5px;color:{ink}">'
                  f'<b>{esc(day["date"].strftime("%A %d %B"))}</b> '
                  f'&mdash; {day.get("logged", 0)} of '
                  f'{day.get("expected", 0)} logged '
                  f'<span style="color:{faint}">&middot; {where}</span></div>'
                  f'{who}</td></tr>')

    count = len(recovered)
    headline = (f"{count} day{'s' if count != 1 else ''} "
                f"{'were' if count != 1 else 'was'} missed and "
                f"{'have' if count != 1 else 'has'} now been read")

    return f"""
   <tr><td style="padding:18px 0 0">
     <table cellpadding="0" cellspacing="0" border="0" width="100%"
            style="background:{card};border:1px solid {edge};
                   border-left:4px solid {accent};border-radius:12px;
                   padding:15px 18px">
       <tr><td>
         <div style="font-size:10px;font-weight:700;letter-spacing:.13em;
                     text-transform:uppercase;color:{accent}">
           Catching up</div>
         <div style="padding:6px 0 0;font-size:13.5px;color:{ink}">
           {esc(headline)}. The scheduled run did not happen on
           {'those mornings' if count != 1 else 'that morning'}, so nobody was
           nudged at the time &mdash; the records are complete now.</div>
       </td></tr>
       {lines}
     </table>
   </td></tr>"""


def manager_email(manager_name, entries, day: date, company: str,
                  full_day=FULL_DAY_HOURS,
                  recovered=None) -> tuple[str, str]:
    """One manager's team for one day."""
    try:
        full_day = float(full_day)
    except (TypeError, ValueError):
        full_day = FULL_DAY_HOURS

    logged = [e for e in entries if e.is_logged]
    off = [e for e in entries if getattr(e, "is_off", False)]
    missing = [e for e in entries if e.state == "not_logged"]
    broken = [e for e in entries if e.state == "unreadable"]
    # Anyone not working today is out of the day's expectation entirely.
    expected = [e for e in entries if not getattr(e, "is_off", False)]

    needs = sorted([e for e in logged if e.flags],
                   key=lambda e: (-e.worst_severity, e.person.name.lower()))
    clean = sorted([e for e in logged if not e.flags],
                   key=lambda e: e.person.name.lower())

    total_hours = 0.0
    for entry in logged:
        try:
            total_hours += float(entry.hours)
        except (TypeError, ValueError):
            pass

    # ---------------------------------------------------------------- body
    body = ""

    if not entries:
        body += (f'<tr><td style="padding:26px 4px;font-size:14.5px;'
                 f'color:{DIGEST_MUTED}">Nobody is listed against you in the '
                 f'registry today.</td></tr>')
    elif not needs and not missing and not broken and logged:
        body += (f'<tr><td style="padding:0 0 18px">'
                 f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
                 f'style="background:#eaf4ef;border:1px solid #cdeadd;'
                 f'border-radius:16px"><tr><td style="padding:18px 22px;'
                 f'font-size:15px;font-weight:700;color:#2c6a51">'
                 f'Everyone logged today, and nothing needs you.</td></tr>'
                 f'</table></td></tr>')

    # The spotlight goes to the person the manager would pick themselves:
    # the longest-running absence, or failing that the worst flag.
    spotlight = None
    if missing:
        spotlight = max(missing, key=lambda e: e.worst_severity)
        body += _digest_spotlight(spotlight, TONE_MISSING)
    elif needs:
        spotlight = needs[0]
        body += _digest_spotlight(spotlight, TONE_FLAGGED)

    def section(title, colour, rows, tone, note=""):
        if not rows:
            return ""
        sub = (f'<span style="font-weight:400;letter-spacing:0;'
               f'text-transform:none;font-size:12px;color:{DIGEST_FAINT};'
               f'padding-left:10px">{esc(note)}</span>' if note else "")
        out = (f'<tr><td style="padding:6px 4px 11px;font-size:11px;'
               f'font-weight:700;letter-spacing:.13em;text-transform:uppercase;'
               f'color:{colour}">{esc(title)}{sub}</td></tr>')
        for entry in rows:
            out += _digest_card(entry, tone, full_day,
                                note_said=entry is spotlight)
        return out

    body += section("Nothing logged", "#9c2f22", missing, TONE_MISSING)
    body += section("Worth a look", "#8a6414", needs, TONE_FLAGGED)
    body += section("Could not be read", "#6c7d88", broken, TONE_BROKEN,
                    "a setup problem, not a missed entry")
    body += section("All clear" if (needs or missing or broken) else "The day",
                    "#2c6a51", clean, TONE_CLEAN)
    body += section("Not working today", "#7a8894", off, TONE_OFF,
                    "leave and off days &mdash; nothing was expected")

    # ------------------------------------------------------------- masthead
    teams = {e.person.team for e in entries if e.person.team}
    if len(teams) == 1:
        title = teams.pop()
    elif manager_name:
        title = f"{manager_name}’s team"
    else:
        title = "Your team"

    facts = [esc(day.strftime("%A %d %B %Y"))]
    if manager_name:
        facts.append(f"managed by {esc(manager_name)}")
    if entries:
        facts.append(f"{len(entries)} "
                     f"{'person' if len(entries) == 1 else 'people'} on the roster")
    if off:
        facts.append(f"{len(off)} not working")
    subline = " &nbsp;&middot;&nbsp; ".join(facts)

    counts = ""
    if expected:
        counts = (f'<td align="right" valign="top" style="padding-left:18px">'
                  f'<div style="font-size:30px;font-weight:700;color:{DIGEST_TITLE};'
                  f'line-height:30px">{len(logged)}'
                  f'<span style="font-size:17px;color:{DIGEST_FAINT}">'
                  f'/{len(expected)}</span></div>'
                  f'<div style="font-size:9px;font-weight:700;letter-spacing:.12em;'
                  f'text-transform:uppercase;color:{DIGEST_FAINT};padding-top:5px">'
                  f'logged today</div></td>')
    if total_hours:
        counts += (f'<td align="right" valign="top" style="padding-left:22px">'
                   f'<div style="font-size:30px;font-weight:700;'
                   f'color:{DIGEST_TEXT};line-height:30px">{total_hours:g}'
                   f'<span style="font-size:16px;color:{DIGEST_FAINT}">h</span>'
                   f'</div>'
                   f'<div style="font-size:9px;font-weight:700;'
                   f'letter-spacing:.12em;text-transform:uppercase;'
                   f'color:{DIGEST_FAINT};padding-top:5px">recorded</div></td>')

    legend_bits = []
    if clean:
        legend_bits.append((f"#2c6a51", f"{len(clean)} all clear"))
    if off:
        legend_bits.append(("#9aa7b1", f"{len(off)} not working"))
    if needs:
        legend_bits.append((f"#d9a83c", f"{len(needs)} worth a look"))
    if missing or broken:
        legend_bits.append((f"#d9584a",
                            f"{len(missing) + len(broken)} nothing logged"))
    legend = ""
    if len(legend_bits) > 1:
        legend = ('<div style="padding:12px 0 0;font-size:12px;color:'
                  + DIGEST_MUTED + '">'
                  + "&nbsp;&nbsp;&nbsp;".join(
                      f'<span style="color:{c}">&#9679;</span>&nbsp;{esc(t)}'
                      for c, t in legend_bits)
                  + "</div>")

    has_trail = any(getattr(e, "history", None) for e in entries)
    trail_note = (f" The bars beside each name are their previous working days"
                  f" &mdash; red is a day under {full_day:g} hours, grey is a"
                  f" day with nothing logged." if has_trail else "")
    manager_note = (f"{esc(manager_name)} manages this team."
                    if manager_name else "")

    subject = (f"Your team's worklog — {day.strftime('%a %d %B')} "
               f"({len(logged)}/{len(expected)} logged)")

    html = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:{DIGEST_PAPER};font-family:{FONT}">
<table cellpadding="0" cellspacing="0" border="0" width="100%"
       style="background:{DIGEST_PAPER};padding:28px 12px">
 <tr><td align="center">
  <table cellpadding="0" cellspacing="0" border="0" width="640"
         style="max-width:640px;width:100%">

   <tr><td style="background:{DIGEST_CARD};border:1px solid {DIGEST_EDGE};
                  border-radius:20px;padding:24px 26px 26px">
     <div style="font-size:10px;font-weight:700;letter-spacing:.16em;
                 text-transform:uppercase;color:{DIGEST_FAINT}">
       <span style="color:{DIGEST_TITLE}">&mdash;</span>&nbsp;
       {esc(company)} &middot; nightly digest</div>
     <table cellpadding="0" cellspacing="0" border="0" width="100%"
            style="margin:12px 0 0"><tr>
       <td valign="top">
         <div style="font-size:30px;font-weight:800;color:{DIGEST_TITLE};
                     line-height:34px;letter-spacing:-.5px">{esc(title)}</div>
         <div style="padding:9px 0 0;font-size:13px;color:{DIGEST_MUTED}">
           {subline}</div>
       </td>
       {counts}
     </tr></table>
     {_digest_bar(len(clean), len(needs), len(missing) + len(broken))}
     {legend}
   </td></tr>
   {_recovered_banner(recovered, DIGEST_PAPER, DIGEST_CARD, DIGEST_EDGE,
                      DIGEST_TEXT, DIGEST_MUTED, DIGEST_FAINT, "#8a6414")}

   <tr><td style="padding:22px 0 0">
     <table cellpadding="0" cellspacing="0" border="0" width="100%">{body}</table>
   </td></tr>

   <tr><td style="padding:6px 6px 0;font-size:11.5px;line-height:19px;
                  color:{DIGEST_FAINT}">
     {manager_note} Every name opens that person&rsquo;s One Stop Doc.
     {trail_note} Built from the docs on
     {esc(day.strftime('%d %B %Y'))} &mdash; raise anything directly with the
     person.</td></tr>
  </table>
 </td></tr></table></body></html>"""
    return subject, html


def _hr_tone(row) -> str:
    """One colour per team, and the same one the attached board uses.

    Red when somebody is missing, amber when everyone logged but something is
    flagged, green when the team is clear. The count, the bar and the link
    all take it — three colours on one card reads as three separate facts
    when it is only one: how this team's day went.
    """
    if row["logged"] < row["total"]:
        return RED
    return AMBER if row.get("critical") else GREEN


def _hr_bar(done, total, colour) -> str:
    """The team's progress, drawn as table cells so Outlook keeps it."""
    total = max(int(total or 0), 1)
    pct = max(0, min(100, int(round(100 * done / total))))
    cells = ""
    if pct:
        cells += (f'<td width="{pct}%" style="background:{colour};height:6px;'
                  f'font-size:0;line-height:0">&nbsp;</td>')
    if pct < 100:
        cells += (f'<td style="background:{LINE};height:6px;font-size:0;'
                  f'line-height:0">&nbsp;</td>')
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="border-radius:4px;overflow:hidden;margin:11px 0 0">'
            f'<tr>{cells}</tr></table>')


def _hr_needs_attention(member) -> bool:
    """Whether this person is something HR has to do something about today.

    Managers were never asked to file, and a leave day was never expected, so
    neither is a gap. Everyone else is attention if they didn't log, if their
    doc couldn't be read, or if they logged but something was flagged.
    """
    if member.get("is_manager"):
        return False
    state = member.get("state")
    if state in ("not_logged", "unreadable"):
        return True
    return state == "logged" and bool(member.get("flags"))


def _hr_broken_status(member) -> str:
    """Why a doc produced no day — the same words the attached board uses."""
    if not (member.get("doc_url") or "").strip():
        return "No doc link in the registry"
    if member.get("problem_kind") == "moved":
        return "Link no longer works"
    if member.get("problem_kind") == "private":
        return "Doc is not shared"
    return "Doc could not be read"


def _hr_person_line(member) -> str:
    """One person who needs HR, inline in the email.

    This is the whole point of the redesign: the name, what is wrong with
    their day, the one line they wrote, and the way straight into their doc
    are all here in the inbox. Nothing has to be downloaded and no team has to
    be clicked into and backed out of to find out who needs chasing.
    """
    state = member.get("state")
    name = member.get("name") or "—"
    hours = str(member.get("hours") or "").strip()
    flags = member.get("flags") or []

    if state == "not_logged":
        colour, status = RED, "Nothing logged today"
    elif state == "unreadable":
        colour, status = MUTED, _hr_broken_status(member)
    else:                                   # logged, but flagged
        colour = AMBER
        status = f"Logged &middot; {esc(hours)}h" if hours else "Logged"

    chips = ("".join(_chip(f, "amber") for f in flags)
             if state == "logged" else "")

    line = member.get("one_liner") or ""
    if state == "unreadable":
        line = (member.get("problem") or "").strip()
        if not (member.get("doc_url") or "").strip():
            line = ""
    elif state == "not_logged":
        line = (member.get("note") or "").strip()
    line_html = (f'<div style="font-size:12.5px;line-height:18px;color:{MUTED};'
                 f'padding:3px 0 0;overflow-wrap:anywhere;word-break:break-word">'
                 f'{esc(line)}</div>' if line else "")

    url = (member.get("doc_url") or "").strip()
    # A real arrow character, not "&rarr;": _link escapes its text, so an HTML
    # entity would be double-escaped and show up literally.
    doc = (_link(url, "Open doc →", colour, bold=True)
           if url.lower().startswith(("http://", "https://")) else "")
    doc_cell = (f'<td align="right" valign="top" style="padding-left:12px;'
                f'white-space:nowrap;font-size:12px">{doc}</td>' if doc else "")

    # Built as its own string rather than inline in the return: a nested
    # f-string with escaped quotes puts a backslash inside an f-string
    # expression, which Python 3.11 (what the GitHub runner uses) rejects as a
    # SyntaxError even though 3.12+ allows it.
    chips_html = (f'<div style="padding:5px 0 0">{chips}</div>' if chips else "")

    return (
        f'<tr><td style="padding:9px 0 0">'
        f'<table cellpadding="0" cellspacing="0" border="0" width="100%"><tr>'
        f'<td width="3" style="width:3px;background:{colour};font-size:0;'
        f'line-height:0">&nbsp;</td>'
        f'<td style="padding:0 0 0 11px">'
        f'<span style="font-size:13.5px;font-weight:700;color:{INK}">'
        f'{esc(name)}</span>'
        f'<span style="font-size:12.5px;font-weight:600;color:{colour}">'
        f'&nbsp;&middot; {status}</span>'
        f'{chips_html}'
        f'{line_html}</td>'
        f'{doc_cell}'
        f'</tr></table></td></tr>')


def _hr_people_block(row, border) -> str:
    """The attention people on a team, inline under its card.

    Capped so one badly-missed day cannot turn the email into a wall — past
    the cap it points at the full board, which is the one place the inbox
    genuinely cannot reach (search and sort need code an inbox strips).
    """
    members = [m for m in (row.get("members") or []) if _hr_needs_attention(m)]
    if not members:
        return ""
    cap = 10
    shown, extra = members[:cap], max(0, len(members) - cap)
    rows = "".join(_hr_person_line(m) for m in shown)
    if extra:
        rows += (f'<tr><td style="padding:10px 0 0;font-size:12px;'
                 f'color:{FAINT}">+{extra} more &mdash; open the attached board'
                 f' to see everyone.</td></tr>')
    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="margin:13px 0 0;padding-top:12px;'
            f'border-top:1px solid {border}">{rows}</table>')


def _hr_card(row) -> str:
    """One team on the board, with the people who need HR shown inline.

    The team line answers "which teams need me?" and, right under it, the
    people who need chasing answer "who, and what do I do?" — name, what is
    wrong, what they wrote, and a link straight into their doc. A clear team
    stays a single quiet line. The attached board is still there for search
    and sort, but reading the day no longer depends on opening it.
    """
    colour = _hr_tone(row)
    background = RED_BG if row["critical"] else "#ffffff"
    border = RED_LINE if row["critical"] else LINE

    # The people who need HR, inline. This replaces both the old bulleted
    # "needs" list and the "See N people in the attached board" line: the
    # names, reasons, one-liners and doc links are now all here in the inbox.
    people_html = _hr_people_block(row, border)

    away = row.get("off") or 0
    manager = (f'<span style="text-transform:none;letter-spacing:0;'
               f'font-size:12.5px;color:{MUTED};font-weight:600">'
               f'&nbsp;{esc(row["manager"])}</span>' if row.get("manager")
               else f'<span style="text-transform:none;letter-spacing:0;'
                    f'font-size:12.5px;color:{RED}">&nbsp;no manager set</span>')

    return f"""<tr><td style="padding:0 0 12px">
 <table cellpadding="0" cellspacing="0" border="0" width="100%"
        style="background:{background};border:1px solid {border};border-radius:11px">
  <tr><td style="padding:16px 18px 17px">
   <table cellpadding="0" cellspacing="0" border="0" width="100%"><tr>
     <td valign="top">
       <span style="font-size:17px;font-weight:700;color:{INK};
                    letter-spacing:-.2px">{esc(row['team'])}</span>
       <span style="color:{FAINT};font-size:19px;padding-left:7px">&rsaquo;</span>
       <div style="padding:5px 0 0;font-size:11px;letter-spacing:.06em;
                   text-transform:uppercase;color:{FAINT}">MANAGER{manager}</div>
     </td>
     <td width="80" align="right" valign="top" style="width:80px">
       <div style="font-size:21px;font-weight:700;color:{colour};
                   line-height:22px">{row['logged']}<span style="font-size:13px;
                   color:{FAINT}">/{row['total']}</span></div>
       <div style="font-size:9px;font-weight:600;letter-spacing:.1em;
                   text-transform:uppercase;color:{FAINT};padding-top:4px">
         logged{f'<br>{away} away' if away else ''}</div>
     </td>
   </tr></table>
   {_hr_bar(row['logged'], row['total'], colour)}
   {people_html}
  </td></tr>
 </table></td></tr>"""


TREND_HEIGHT = 46          # px, the tallest a bar can be
TREND_TRACK = "#eef1f4"    # the unfilled part, so 40% reads as 40% of what
TREND_GAP = "#cfd6dc"      # the base mark on a day that was never recorded

# Softer than the text colours they belong to. At two hundred square pixels
# each, the full-strength greens read as a warning rather than as "fine".
TREND_GOOD, TREND_OK, TREND_BAD = "#2f7d64", "#bd8628", "#b23a2c"


def trend_strip(series) -> str:
    """A fortnight of logging as bars, drawn with nothing but table cells.

    No image and no chart library, for two reasons that both come from this
    living in an inbox. An <img> is blocked by default in Outlook and most
    corporate Gmail, so a picture of a chart is usually a grey box with a
    cross in it. And a chart generated as a file would have to be hosted
    somewhere, which means a URL, which means the company's logging record
    sitting on somebody's public server.

    Cells always render. Each day is a column: a grey track with a coloured
    block sitting at the bottom of it, sized to the share who logged.
    """
    if not series:
        return ""

    columns, labels = "", ""
    for entry in series:
        share, weekend = entry["share"], entry["weekend"]

        if share is None:
            # Nothing was recorded. Draw a base mark and NO track above it:
            # an empty track is read as a bar of zero, which would say the
            # whole company skipped that day rather than that nobody asked.
            filled, colour, track = 3, TREND_GAP, ""
        else:
            filled = max(3, round(share * TREND_HEIGHT))
            colour = (TREND_GOOD if share >= 0.999
                      else TREND_OK if share >= 0.6 else TREND_BAD)
            track = TREND_TRACK
        empty = max(0, TREND_HEIGHT - filled)

        title = (f'{entry["date"].strftime("%a %d %b")} — '
                 + ("no run" if share is None
                    else f'{entry["logged"]} of {entry["expected"]} logged'))

        paint = f' bgcolor="{track}"' if track else ""
        top = (f'<tr><td height="{empty}"{paint} '
               f'style="height:{empty}px;line-height:1px;font-size:1px">'
               f'&nbsp;</td></tr>' if empty else "")
        columns += (
            f'<td valign="bottom" style="padding:0 2px" title="{esc(title)}">'
            f'<table cellpadding="0" cellspacing="0" border="0" width="100%">'
            f'{top}'
            f'<tr><td height="{filled}" bgcolor="{colour}" '
            f'style="height:{filled}px;line-height:1px;font-size:1px">'
            f'&nbsp;</td></tr></table></td>')

        # One letter under each bar. Mondays carry the date, so a glance can
        # place the fortnight without counting backwards.
        letter = entry["date"].strftime("%a")[0]
        mark = (f'{letter}<br><span style="font-size:9px">'
                f'{entry["date"].day}</span>'
                if entry["date"].weekday() == 0 else letter)
        labels += (f'<td align="center" style="padding:5px 2px 0;font-size:10px;'
                   f'line-height:12px;color:{FAINT if weekend else MUTED}">'
                   f'{mark}</td>')

    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="table-layout:fixed">'
            f'<tr>{columns}</tr><tr>{labels}</tr></table>')


def _trend_block(series) -> str:
    """The strip with its heading and its one-line reading, or nothing."""
    if not series or all(d["share"] is None for d in series):
        return ""

    from trend import average, best_and_worst           # noqa: PLC0415

    mean = average(series)
    best, worst = best_and_worst(series)
    reading = f"{round((mean or 0) * 100)}% logged across the fortnight"
    if worst is not None and worst["share"] < 0.999:
        reading += (f" &middot; weakest day "
                    f"{esc(worst['date'].strftime('%a %d %b'))} at "
                    f"{round(worst['share'] * 100)}%")
    elif best is not None:
        reading += " &middot; every day complete"

    return (f'<table cellpadding="0" cellspacing="0" border="0" width="100%" '
            f'style="margin:18px 0 0;border-top:1px solid {LINE}">'
            f'<tr><td style="padding:14px 0 0">'
            f'<div style="font-size:10px;font-weight:700;letter-spacing:.12em;'
            f'text-transform:uppercase;color:{FAINT};padding-bottom:9px">'
            f'Logging, last {len(series)} days</div>'
            f'{trend_strip(series)}'
            f'<div style="font-size:11.5px;color:{MUTED};padding-top:9px">'
            f'{reading}</div>'
            f'</td></tr></table>')


def hr_board_email(team_rows, day: date, totals, company: str,
                   series=None, recovered=None) -> tuple[str, str]:
    """The board, with the teams that need HR at the top.

    This is the same board as the attached file, drawn in email-safe HTML —
    opening the attachment should feel like the email carried on, not like
    arriving somewhere else. The one thing it adds over the attachment-only
    version is that the people who need HR are shown inline under each team, so
    reading the day no longer depends on opening and clicking through the file.
    """
    attention = [r for r in team_rows if r["critical"]]
    fine = [r for r in team_rows if not r["critical"]]

    def label(text, note=""):
        sub = (f'<span style="font-weight:400;color:{FAINT};font-size:12px;'
               f'letter-spacing:0;text-transform:none;padding-left:8px">'
               f'{esc(note)}</span>' if note else "")
        return (f'<tr><td style="padding:6px 2px 9px;font-size:11px;'
                f'font-weight:700;letter-spacing:.09em;text-transform:uppercase;'
                f'color:{FAINT}">{esc(text)}{sub}</td></tr>')

    body = ""
    if attention:
        body += label("Needs you", "teams with someone missing or flagged")
        for row in attention:
            body += _hr_card(row)
    if fine:
        body += label("All clear" if attention else "Teams")
        for row in fine:
            body += _hr_card(row)
    if not team_rows:
        body += (f'<tr><td style="padding:20px 2px;font-size:14px;color:{MUTED}">'
                 f'Nobody in the registry today.</td></tr>')

    done = totals["logged"] == totals["total"]

    def stat(number, text, colour):
        return (f'<td style="padding:0 26px 0 0" valign="top">'
                f'<div style="font-size:22px;font-weight:700;color:{colour};'
                f'line-height:26px">{esc(number)}</div>'
                f'<div style="font-size:11px;color:{FAINT};letter-spacing:.05em;'
                f'text-transform:uppercase;padding-top:2px">{esc(text)}</div></td>')

    stats = (stat(f"{totals['logged']}/{totals['total']}", "logged",
                  GREEN if done else AMBER)
             + stat(str(len(attention)), "teams need you",
                    RED if attention else GREEN)
             + stat(str(totals["teams"]), "team" if totals["teams"] == 1
                    else "teams", INK))

    subject = (f"Worklog board — {day.strftime('%a %d %B')} "
               f"({totals['logged']}/{totals['total']} logged)")

    html = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:{PAGE};font-family:{FONT}">
<table cellpadding="0" cellspacing="0" border="0" width="100%"
       style="background:{PAGE};padding:26px 12px">
 <tr><td align="center">
  <table cellpadding="0" cellspacing="0" border="0" width="640"
         style="max-width:640px;width:100%">

   <tr><td style="background:#ffffff;border:1px solid {LINE};border-radius:12px;
                  padding:20px 24px">
     <div style="font-size:10px;font-weight:700;letter-spacing:.14em;
                 text-transform:uppercase;color:{FAINT}">{esc(company)}</div>
     <div style="font-size:22px;font-weight:700;color:{INK};padding:6px 0 2px;
                 letter-spacing:-.3px">Worklog board</div>
     <div style="font-size:13px;color:{MUTED}">
       {esc(day.strftime('%A %d %B %Y'))}</div>
     <table cellpadding="0" cellspacing="0" border="0"
            style="margin:16px 0 0"><tr>{stats}</tr></table>
     {_trend_block(series)}
   </td></tr>
   {_recovered_banner(recovered, PAGE, "#ffffff", LINE, INK, MUTED, FAINT,
                      AMBER)}

   <tr><td style="padding:20px 0 0">
     <table cellpadding="0" cellspacing="0" border="0" width="100%">{body}</table>
   </td></tr>

   <tr><td style="padding:10px 4px 0;text-align:center;font-size:11.5px;
                  line-height:18px;color:{FAINT}">
     <b style="color:{MUTED}">Open the attached board</b> to click a team and
     see its people with their One Stop Doc links.<br>
     {esc(company)} &middot; the <b>Today</b> tab has every one-line summary,
     <b>Look up</b> has any person or date.</td></tr>
  </table>
 </td></tr></table></body></html>"""
    return subject, html


# --- the three things a person can fix about their own doc ------------------
#
# Added to whichever reminder they are already getting, and only when it
# actually applies to them. A standing paragraph everybody receives every
# night is read once and never again; a line that appears the week their doc
# stops being readable is the one that gets acted on.

def _notice(title: str, body: str) -> str:
    """One piece of advice, in the same boxed style as the time formats."""
    return (f'<tr><td style="padding:14px 0 0"><div '
            f'style="border:1px solid {AMBER_LINE};border-radius:8px;'
            f'background:{AMBER_BG};padding:12px 14px;font-size:13px;'
            f'line-height:21px;color:{INK}">'
            f'<b>{title}</b><br>{body}</div></td></tr>')


def doc_notices(entry=None, kind: str = "", latest=None, today=None,
                pictures: bool = False) -> str:
    """Whichever of the three apply to this person, in order of urgency.

    `kind` is the reading failure, where there was one: a doc nobody shared,
    a link to something that is not a Google Sheet, a registry row with no
    link. `latest` is the newest date in their doc, which catches the person
    still typing last year's number into this year's worklog.
    """
    kind = kind or getattr(entry, "problem_kind", "") or ""
    latest = latest or getattr(entry, "latest_in_doc", None)
    out = ""

    if kind == "private":
        out += _notice(
            "Your doc is not shared, so nothing in it can be read.",
            "Open your One Stop Doc, press <b>Share</b>, and under "
            "<b>General access</b> change <i>Restricted</i> to "
            "<b>Anyone with the link</b> — leave the role as <b>Viewer</b>. "
            "Nothing you write counts until that is set, however carefully "
            "you fill it in.")

    if kind == "not_sheets":
        out += _notice(
            "Your One Stop Doc has to be a Google Sheet.",
            "The link on record points somewhere else — OneDrive, SharePoint, "
            "Notion or similar — and none of those can be read. Please keep "
            "your worklog in a <b>Google Sheet</b> and send HR that link, the "
            "one from your browser's address bar beginning "
            "<i>https://docs.google.com/spreadsheets/</i>.")

    if kind == "moved":
        out += _notice(
            "The link on record no longer opens your One Stop Doc.",
            "Google says there is nothing at that address — the doc has been "
            "moved, renamed, deleted, or replaced by a new one. Nothing you "
            "write is being counted until HR has the current link. Please "
            "open your worklog, copy the address from your browser, and send "
            "that to HR.")

    if kind == "no_link":
        out += _notice(
            "There is no link to your One Stop Doc on record.",
            "Nothing can be read until there is one. Please send HR the "
            "<b>Google Sheets</b> link to your worklog — the address from "
            "your browser, beginning "
            "<i>https://docs.google.com/spreadsheets/</i>.")

    # A screenshot where the hours should be. Only said to somebody whose
    # time is actually missing — plenty of docs carry a logo or a chart, and
    # a picture on its own is nobody's business.
    if pictures:
        out += _notice(
            "Your time has to be typed, not pasted as a picture.",
            "There is an image in your One Stop Doc where the time against "
            "your tasks should be. Nothing inside a picture can be read — to "
            "the system that cell is simply empty, so the day looks like it "
            "has no time on it however clear the screenshot is. Please "
            "<b>type</b> the figure into the time column as text, for "
            "example <i>1 hr 20 mins</i>. Keep the screenshot too if it is "
            "useful to you; just put the number in the cell as well.")

    # Last year's number typed into this year's worklog. Only said when the
    # WHOLE doc is behind: one stray old date is a typo in one cell, and
    # chasing that would be noise.
    if latest is not None and today is not None and latest.year < today.year:
        out += _notice(
            f"Your worklog dates say {latest.year}, not {today.year}.",
            f"The most recent entry in your doc is dated "
            f"<b>{esc(latest.strftime('%d %B %Y'))}</b>. Everything written "
            f"with last year's number is filed under last year, so it does "
            f"not show against the day you did it. Please correct the year "
            f"on those rows and use <b>{today.year}</b> from now on.")
    return out


def nudge_email(person, day: date, company: str,
                late: bool = False, notices: str = "") -> tuple[str, str]:
    """The only email an ordinary employee ever gets. Short, and not a telling-off.

    `late` is for a day held open until the attendance sheet had been filled
    in. The wording has to change: "there is no worklog entry for you today"
    is simply untrue on Thursday about Tuesday, and the person deserves to
    know which day is being asked about and why it took until now to ask.
    """
    # Their whole name, not just the first word: plenty of people here are
    # listed family-name-first, so "Hi Shaik," reads as a stranger addressing
    # the wrong half of them.
    who = esc(" ".join(person.name.split())) if person.name else "there"
    button = ""
    url = (person.doc_url or "").strip()
    if url.lower().startswith(("http://", "https://")):
        button = (f'<tr><td style="padding:18px 0 0">'
                  f'<a href="{esc(url)}" target="_blank" '
                  f'style="display:inline-block;background:{LINK};color:#fff;'
                  f'font-size:14px;font-weight:600;text-decoration:none;'
                  f'padding:11px 20px;border-radius:8px">'
                  f'Open your One Stop Doc</a></td></tr>')

    if late:
        said = (f'There is no worklog entry for you for '
                f'<b>{esc(day.strftime("%A %d %B"))}</b>. This is reaching '
                f'you a day or two late on purpose: the attendance sheet had '
                f'not been filled in yet, so there was no way to tell whether '
                f'you were working that day or on leave. Now there is, and it '
                f'says you were working. If that is right, adding the row '
                f'takes a minute.')
        title = "A worklog day still missing"
        foot = (f"{esc(company)} · held back until the attendance sheet was "
                f"filled in, so that nobody on leave was chased.")
    else:
        said = ('There is no worklog entry for you today. Adding today\'s '
                'row takes a minute, and it means your work shows up in '
                'your manager\'s summary.')
        title = "Your worklog for today"
        foot = (f"{esc(company)} · you only get this on days when nothing "
                f"has been logged.")

    body = (f'<tr><td style="padding:20px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">Hi {who},</td></tr>'
            f'<tr><td style="padding:10px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">{said}</td></tr>' + notices + button)

    subject = f"Worklog not filled — {day.strftime('%a %d %B')}"
    html = _shell(title, esc(day.strftime("%A %d %B %Y")), "", body, foot)
    return subject, html


def doc_problem_email(person, day: date, company: str,
                      notices: str = "") -> tuple[str, str]:
    """"Your doc cannot be read" — to the one person who can fix it.

    Somebody whose doc will not open has NOT missed a submission, and the run
    has always been careful not to count them as one. The cost of that care
    was that nothing reached them at all: nine people had a doc nobody had
    shared, and every night the board said so to HR while the nine people who
    could fix it in a minute heard nothing.

    So this is not a chase. It says what is wrong with the doc, and how to
    put it right, and it goes to the person holding the Share button.
    """
    who = esc(" ".join(person.name.split())) if person.name else "there"
    button = ""
    url = (person.doc_url or "").strip()
    if url.lower().startswith(("http://", "https://")):
        button = (f'<tr><td style="padding:18px 0 0">'
                  f'<a href="{esc(url)}" target="_blank" '
                  f'style="display:inline-block;background:{LINK};color:#fff;'
                  f'font-size:14px;font-weight:600;text-decoration:none;'
                  f'padding:11px 20px;border-radius:8px">'
                  f'Open your One Stop Doc</a></td></tr>')

    body = (f'<tr><td style="padding:20px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">Hi {who},</td></tr>'
            f'<tr><td style="padding:10px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">Your One Stop Doc could not be read, so none of '
            f'the work you have written in it is reaching your '
            f'manager&rsquo;s summary. This is not about a missed day — it '
            f'is one setting, and you are the only person who can change '
            f'it.</td></tr>'
            + notices + button)

    subject = "Your One Stop Doc cannot be read"
    html = _shell("Your One Stop Doc cannot be read",
                  esc(day.strftime("%A %d %B %Y")), "", body,
                  f"{esc(company)} · sent while your doc cannot be opened. "
                  f"It stops as soon as it can.")
    return subject, html


def hours_reminder_email(person, day: date, company: str,
                         no_column: bool = False, wrote: str = "",
                         tasks: int = 0, notices: str = "") -> tuple[str, str]:
    """"You logged today, but there is no time against it."

    A separate email from the nudge, because it is a separate thing to fix
    and the nudge would be a lie: this person DID write their worklog. Only
    sent when the whole day has no readable time on it — somebody who timed
    four rows of six is not chased, since guessing which of the two they
    meant is worse than leaving the manager's board to say so.

    Three quite different reasons arrive here looking identical, and only one
    of them is the person's to fix:

      the doc has no time column   -> the sheet needs a column adding
      the column holds words       -> what is in it is not a duration
      the cells are simply blank   -> they forgot

    So the email says which, rather than sending everybody the same nag and
    leaving them to work out whether it applies.
    """
    # Their whole name, not just the first word: plenty of people here are
    # listed family-name-first, so "Hi Shaik," reads as a stranger addressing
    # the wrong half of them.
    who = esc(" ".join(person.name.split())) if person.name else "there"
    button = ""
    url = (person.doc_url or "").strip()
    if url.lower().startswith(("http://", "https://")):
        button = (f'<tr><td style="padding:18px 0 0">'
                  f'<a href="{esc(url)}" target="_blank" '
                  f'style="display:inline-block;background:{LINK};color:#fff;'
                  f'font-size:14px;font-weight:600;text-decoration:none;'
                  f'padding:11px 20px;border-radius:8px">'
                  f'Open your One Stop Doc</a></td></tr>')

    counted = (f"{tasks} task{'s' if tasks != 1 else ''}" if tasks
               else "today's work")

    if no_column:
        why = (f'Your doc has no time column, so there is nowhere for the '
               f'figure to go. Add one headed <b>Actual Time Taken</b> next '
               f'to your tasks, then fill in the time each task took and the '
               f'total for the day.')
    elif wrote:
        why = (f'The time column has "{esc(_clip(wrote, 40))}" in it, which '
               f'is not an amount of time, so nothing could be read from it. '
               f'Please put the time each task took in that column, and the '
               f'total for the day.')
    else:
        why = (f'You logged {counted} today, but the time column is empty. '
               f'Please fill in the time taken for each task and the total '
               f'for the day — without it your work shows on your manager\'s '
               f'summary with no hours against it.')

    # The formats are listed because the commonest reason a filled-in column
    # reads as empty is somebody assuming only one shape is allowed and
    # leaving it blank when their day does not fit it. Any of these work.
    formats = (f'<tr><td style="padding:16px 0 0"><div '
               f'style="border:1px solid {LINE};border-radius:8px;'
               f'background:#fafbfc;padding:12px 14px;font-size:13px;'
               f'line-height:21px;color:{MUTED}">'
               f'<b style="color:{INK}">Write it however you like.</b> '
               f'All of these are read correctly:<br>'
               f'<span style="color:{INK}">1 hr</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">1 hour</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">30 min</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">45m</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">1h 30m</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">1:30</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">0.25</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">0.75</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">2</span> &nbsp;·&nbsp; '
               f'<span style="color:{INK}">9:00 AM - 5:30 PM</span>'
               f'</div></td></tr>')

    body = (f'<tr><td style="padding:20px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">Hi {who},</td></tr>'
            f'<tr><td style="padding:10px 0 0;font-size:15px;line-height:23px;'
            f'color:{INK}">{why}</td></tr>'
            + formats + notices + button)

    subject = f"Worklog time not filled in — {day.strftime('%a %d %B')}"
    html = _shell("Time taken is missing",
                  esc(day.strftime("%A %d %B %Y")), "", body,
                  f"{esc(company)} · you only get this on days when your "
                  f"worklog has no time recorded against it at all.")
    return subject, html
