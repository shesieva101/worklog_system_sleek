"""The Registry — who works here, who manages them, and where their doc is.

This is the only part of the system anyone maintains by hand, and it is only
touched when somebody joins, leaves, or changes manager.

It can live as one tab, or as a TAB PER TEAM — whichever the people keeping
it find easier to read. With a tab per team the script reads every tab it
finds rather than a list it was told about, so creating "Sales" is the whole
of adding the sales team; there is no second place to remember. Tabs that are
not registries (notes, a legend, a template) are named in
sheets.registry_skip_tabs and ignored.

A tab's own name is the team, so the Team column becomes optional: a row on
the "Sales" tab with no team is in Sales. A Team column still wins where it
is filled in, for the person who sits on one tab but belongs to another team.

Expected columns (header row 1, spelling matters):
    Name | Email | Team | Manager | Manager Email | Doc URL | Active

Optional extra column:
    Tab    — the tab inside that person's doc, for the rare doc the script
             cannot work out on its own. Leave it blank for everyone else.
    Format — "rows" if every row carries its own date, "sections" if the date
             sits in a banner above the table. Blank means work it out.
    Date order — DMY or MDY, for the person whose 08/03/2026 means the 3rd of
             August rather than the 8th of March. Blank uses the company
             default in config. Only fill this in for the exceptions.
"""

import csv
import io
import json
import re
from pathlib import Path

from models import Person
from reader import execute_api, norm, resolve_columns

COLUMNS = {
    "name": "Name",
    "email": "Email",
    "team": "Team",
    "manager_name": "Manager",
    "manager_email": "Manager Email",
    "doc_url": "Doc URL",
    "active": "Active",
}

OPTIONAL_COLUMNS = {
    "tab_name": "Tab",       # per-person override; blank for almost everyone
    "layout": "Format",      # "rows" or "sections"; blank means work it out
    "date_order": "Date order",   # DMY or MDY; blank means use the config default
    # Per-person column mapping, for a doc whose headings cannot be matched
    # because they say one thing and hold another. Abhay is in sales and his
    # tab reuses "total talktime" for how long each task took — true for him
    # and for nobody else, so it is stated against his name rather than
    # taught to the matcher and applied to all sixty-odd docs.
    #
    #   hours=total talktime; work=Tickets
    "column_map": "Columns",
    # Per-person year correction, for somebody typing the wrong year into an
    # otherwise correct doc. Zuby joined in 2026 and his worklog runs 17
    # August to 21 September without a gap — but the year reads 2025 on all
    # but five of those days, so the run filed a month of his work a year in
    # the past and chased him for days he had written up.
    #
    #   2025=2026
    "year_fix": "Year fix",
    # "block" — a date banner governs only the FIRST run of rows beneath it,
    # not everything down to the next banner.
    #
    # For a doc that has stopped writing its date headers. Megha wrote
    # "WORKLOG / Date:..." above every day until July and then stopped, so
    # forty-two days of work sit under the single banner at the top of her
    # sheet and add up to 246 hours. Her current day is the first block; the
    # rest carry no date at all and cannot be placed.
    "day_ends": "Day ends",
}


def _year_fix(value) -> dict:
    """'2025=2026' -> {2025: 2026}. Anything unreadable is ignored."""
    out = {}
    for piece in re.split(r"[;,]", str(value or "")):
        if "=" not in piece:
            continue
        wrong, right = piece.split("=", 1)
        try:
            out[int(wrong.strip())] = int(right.strip())
        except ValueError:
            continue
    return out


def _column_map(value) -> dict:
    """'hours=total talktime; work=Tickets' -> {field: that doc's heading}.

    Deliberately forgiving about spacing and separators, and silent about
    anything it cannot read: a typo in this cell must cost one person their
    override, never the whole run.
    """
    out = {}
    for piece in re.split(r"[;,\n]", str(value or "")):
        if "=" not in piece:
            continue
        field, header = piece.split("=", 1)
        field, header = field.strip().lower(), header.strip()
        if field and header:
            out[field] = header
    return out


def _truthy(value) -> bool:
    """Is this person still with the company?

    A BLANK cell means active. Only an explicit "no" takes someone out.
    Silently dropping a person because a cell was left empty is far worse
    than briefly including someone who has left — one is invisible, the
    other is obvious the moment their name appears.
    """
    return str(value).strip().lower() not in ("no", "false", "0", "inactive", "left", "n")


def _people_from_rows(rows: list[dict], default_team="") -> list[Person]:
    """Rows here are already keyed by our field names, not the sheet's headers.

    `default_team` is the tab's name, used when a row does not name a team of
    its own. Everyone ends up with a team either way: "Unassigned" is a real
    answer, but a worse one than "the tab this row was written on".
    """
    people = []
    for row in rows:
        email = str(row.get("email", "")).strip()
        if not email:
            continue
        person = Person(
            name=str(row.get("name", "")).strip() or email,
            email=email,
            team=(str(row.get("team", "")).strip()
                  or str(default_team).strip() or "Unassigned"),
            manager_name=str(row.get("manager_name", "")).strip(),
            manager_email=str(row.get("manager_email", "")).strip(),
            doc_url=str(row.get("doc_url", "")).strip(),
            active=_truthy(row.get("active", "yes")),
            tab_name=str(row.get("tab_name", "")).strip(),
            layout=str(row.get("layout", "")).strip().lower(),
            date_order=str(row.get("date_order", "")).strip().upper(),
            column_map=_column_map(row.get("column_map", "")),
            year_fix=_year_fix(row.get("year_fix", "")),
            day_ends=str(row.get("day_ends", "")).strip().lower(),
        )
        person.source_tab = str(default_team)
        if person.active:
            people.append(person)
        else:
            SKIPPED.append(person.name or email)

    return people


def _note_duplicates(people) -> None:
    """Record rows that share an email or a doc link.

    Neither is fatal and neither is always a mistake — during testing one
    address is often used for everybody so the mail lands in one inbox. But
    sharing a DOC link means two people's worklogs come from one sheet, which
    is nearly always a copy-paste slip in the registry, and it looks exactly
    like the system inventing identical entries for different people.
    """
    DUPLICATES.clear()

    # The same person written on two team tabs is the failure mode a
    # tab-per-team registry invites: cut a row, paste it, forget to delete
    # the original, and from then on they are counted twice, in two
    # managers\' emails, with nothing complaining. So it complains.
    on_tabs: dict[str, list[str]] = {}
    for person in people:
        key = (person.email or person.name or "").strip().lower()
        tab = getattr(person, "source_tab", "") or ""
        if key and tab:
            on_tabs.setdefault(key, []).append(tab)
    for key, tabs in on_tabs.items():
        if len(tabs) > 1:
            DUPLICATES.append(
                f"{key} appears on {len(tabs)} tabs ({', '.join(sorted(tabs))})"
                f" — they will be counted once per row")

    for label, attr in (("email", "email"), ("doc link", "doc_url")):
        seen: dict[str, list[str]] = {}
        for person in people:
            value = (getattr(person, attr) or "").strip().lower()
            if value:
                seen.setdefault(value, []).append(person.name)
        for value, names in seen.items():
            if len(names) > 1:
                DUPLICATES.append(
                    f"{len(names)} people share one {label}: {', '.join(names)}")


# Anyone marked inactive on the last load — reported so it is never a surprise.
SKIPPED: list = []

# Rows that share an email address or a doc link, found on the last load.
DUPLICATES: list = []

REQUIRED_FIELDS = ["name", "email", "team", "manager_name", "manager_email", "doc_url"]


def aliases_from(cfg) -> dict:
    """Alias lists for the Registry's own headers.

    The config's lists are merged OVER the built-in names rather than
    replacing them. A registry_columns block written before a column existed
    would otherwise drop it: somebody upgrades, adds a "Date order" column to
    their registry, and it is quietly ignored because their config predates
    the feature.
    """
    aliases = {f: [h] for f, h in {**COLUMNS, **OPTIONAL_COLUMNS}.items()}
    for field, names in (cfg.get("registry_columns") or {}).items():
        aliases[field] = names if isinstance(names, list) else [names]
    return aliases


def map_rows(header_row, data_rows, cfg, default_team="") -> list[Person]:
    """Turn the sheet's own headers into our field names, tolerantly."""
    headers = [str(h).strip() for h in header_row]
    mapping = resolve_columns(headers, aliases_from(cfg))

    missing = [f for f in REQUIRED_FIELDS if f not in mapping]
    if default_team and missing == ["team"]:
        missing = []          # the tab's name is the team
    if missing:
        labels = {f: aliases_from(cfg)[f][0] for f in missing}
        raise RuntimeError(
            "The registry is missing these columns: "
            + ", ".join(labels.values())
            + f".\n  Headers found: {', '.join(headers)}"
            + "\n  Spelling is flexible (Doc url = Doc URL), but the column must exist.")

    people_rows = []
    for raw in data_rows:
        padded = list(raw) + [""] * (len(headers) - len(raw))
        by_header = dict(zip(headers, padded))
        people_rows.append({f: by_header.get(h, "") for f, h in mapping.items()})
    return _people_from_rows(people_rows, default_team)



def load_from_csv(path, cfg) -> list[Person]:
    """Everyone, from a CSV file on the company's own server.

    The same columns as the Registry sheet and the same tolerant matching, so
    the file is literally the sheet after File > Download > CSV. Nothing here
    touches Google, which is the whole point: with the worklogs fetched by
    link and the roster read off the disk, a morning run needs no account, no
    key and no cloud project of any kind.

    Three things a hand-edited file does that a sheet never did, all of which
    have to be survived rather than crashed on:

      * a UTF-8 BOM at the front, which Excel adds on save and which would
        otherwise turn the first header into "\ufeffName" and match nothing
      * blank rows left behind by deleting somebody
      * ragged rows — a trailing comma dropped, so a row is a field short
    """
    SKIPPED.clear()
    MISSING_TABS.clear()
    TABS_READ.clear()

    file = Path(path)
    if not file.exists():
        raise RuntimeError(
            f"No roster file at {file}.\n"
            "  Export the Registry sheet with File > Download > "
            "Comma-separated values, and save it there.")

    # utf-8-sig strips Excel's byte-order mark if there is one, and is
    # harmless when there is not.
    with file.open(newline="", encoding="utf-8-sig") as handle:
        rows = [row for row in csv.reader(handle) if any(str(c).strip() for c in row)]

    if len(rows) < 2:
        raise RuntimeError(f"{file} has no people in it — only a header row.")

    people = map_rows(rows[0], rows[1:], cfg)
    if not people:
        raise RuntimeError(
            f"{file} has {len(rows) - 1} rows but nobody active in them. "
            "Check the Active column.")

    TABS_READ.append((file.name, len(people)))
    _note_duplicates(people)
    return people


def load_people(cfg, service=None) -> list[Person]:
    """The roster, from wherever config says it lives.

    One door in, so main.py does not have to know or care which. Adding a
    third source later — a link-shared sheet, say — happens here and nowhere
    else.
    """
    source = str(cfg.get("sheets", {}).get("registry_source", "google")).lower()
    if source in ("csv", "file", "local"):
        return load_from_csv(
            cfg["sheets"].get("registry_file", "people.csv"), cfg)
    if service is None:
        raise RuntimeError(
            "registry_source is 'google' but no Google connection was made.")
    return load_from_google(service, cfg)


def load_sample(path="sample_data/registry.json") -> list[Person]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not raw:
        return []
    headers = list(raw[0].keys())
    return map_rows(headers, [[r.get(h, "") for h in headers] for r in raw], {})


DEFAULT_SKIP_TABS = ["notes", "instructions", "readme", "template", "legend",
                     "help", "reference", "archive", "old"]


def registry_tabs(service, cfg) -> list:
    """Which tabs to read.

    Read every tab except the ones named as not-a-registry, rather than only
    the ones we were told to read. The difference matters: with an
    opt-in list, creating a Sales tab and forgetting the config means the
    whole sales team is silently absent from every email, and nothing errors.
    """
    sheets_cfg = cfg.get("sheets", {})
    wanted = sheets_cfg.get("registry_tabs")

    meta = execute_api(service.spreadsheets().get(
        spreadsheetId=sheets_cfg["registry_id"],
        fields="sheets.properties.title"))
    titles = [s["properties"]["title"] for s in meta.get("sheets", [])]

    if isinstance(wanted, list) and wanted:
        names = {t.strip().lower(): t for t in titles}
        chosen, missing = [], []
        for name in wanted:
            found = names.get(str(name).strip().lower())
            (chosen if found else missing).append(found or name)
        if missing:
            MISSING_TABS.extend(missing)
        return chosen

    if not wanted or str(wanted).strip().lower() != "all":
        # No multi-tab setting: behave exactly as before, one named tab.
        single = sheets_cfg.get("registry_tab", "Registry")
        return [single] if single in titles else [single]

    skip = {str(t).strip().lower() for t in
            (sheets_cfg.get("registry_skip_tabs") or DEFAULT_SKIP_TABS)}
    return [t for t in titles if t.strip().lower() not in skip]


# Tabs named in config that the sheet does not actually have.
MISSING_TABS: list = []


def load_from_google(service, cfg) -> list[Person]:
    """Everyone, from one tab or from a tab per team."""
    SKIPPED.clear()
    MISSING_TABS.clear()
    TABS_READ.clear()

    by_tab_name = bool(cfg.get("sheets", {}).get("registry_tabs"))
    tabs = registry_tabs(service, cfg)
    if not tabs:
        raise RuntimeError("No registry tabs to read — check sheets.registry_tabs.")

    # One batchGet rather than a call per tab: a registry split across eight
    # teams should not cost eight round trips every evening.
    # Through execute_api, so a 503 from Google — which happens a few times a
    # month and means nothing — does not stop the evening before it starts.
    result = execute_api(service.spreadsheets().values().batchGet(
        spreadsheetId=cfg["sheets"]["registry_id"],
        ranges=[f"'{tab}'" for tab in tabs]))

    people, empty = [], []
    for tab, block in zip(tabs, result.get("valueRanges", [])):
        values = block.get("values", [])
        if len(values) < 2:
            empty.append(tab)
            continue
        # The tab's name is the team, unless a row says otherwise — but only
        # when the registry is deliberately split by tab. On a plain single
        # "Registry" tab that name means nothing, and using it would put
        # everybody in a team called Registry. It is the SETTING that decides
        # this, not how many tabs happen to exist today: a company rolling
        # out team tabs starts with one of them, and that one is still a team.
        default_team = tab if by_tab_name else ""
        found = map_rows(values[0], values[1:], cfg, default_team)
        TABS_READ.append((tab, len(found)))
        people.extend(found)

    if not people:
        raise RuntimeError(
            "The registry has no people in it. Tabs read: "
            + ", ".join(tabs)
            + (f"; empty: {', '.join(empty)}" if empty else ""))

    _note_duplicates(people)
    return people


# (tab, how many active people) for the last load — printed by the run.
TABS_READ: list = []


def group_by_manager(people: list[Person]) -> dict[str, list[Person]]:
    groups: dict[str, list[Person]] = {}
    for person in people:
        if person.manager_email:
            groups.setdefault(person.manager_email, []).append(person)
    return groups


def group_by_team(people: list[Person]) -> dict[str, list[Person]]:
    groups: dict[str, list[Person]] = {}
    for person in people:
        groups.setdefault(person.team, []).append(person)
    return groups

# --- keeping the registry level with the attendance sheet -------------------
#
# The attendance sheet is the only company-wide list the system sees. Until
# now it was asked one question — "is this registry person in it?" — and the
# other direction was invisible: a new joiner was simply never chased, and
# somebody who had left went on being chased for months.
#
# Both answers are REPORTED, never acted on by themselves. A name missing
# from a spreadsheet is not proof that somebody has left: rows get reordered,
# tabs get renamed, names get mistyped, and the cost of believing it wrongly
# is that a real employee silently stops being counted and nobody notices.
# So the run says what it found and a person decides.

def compare_to_attendance(people, roster, also_known=()) -> dict:
    """Who the attendance sheet has that the registry does not, and vice versa.

    Matching is by email first — the only thing that is actually unique —
    then by normalised name, so "P Sabary" and "P  SABARY" are one person.
    """
    def key_of(name, email):
        email = str(email or "").strip().lower()
        return email or norm(name)

    known_emails = {str(p.email).strip().lower() for p in people if p.email}
    known_names = {norm(p.name) for p in people if p.name}
    # Everybody else the system already knows and must NOT offer as new:
    # people deactivated on purpose, and managers, who have no registry row
    # by design. Without this the first run would re-add every person who
    # had been excluded — Salini included, the day after she was removed.
    for extra in also_known or ():
        extra = str(extra or "").strip()
        if not extra:
            continue
        if "@" in extra:
            known_emails.add(extra.lower())
        else:
            known_names.add(norm(extra))

    joined = []
    for row in roster or []:
        name, email = row.get("name", ""), str(row.get("email", "")).strip().lower()
        if email and email in known_emails:
            continue
        if not email and norm(name) in known_names:
            continue
        if email and norm(name) in known_names:
            continue          # same person, the sheet simply carries no email
        # A row with no name is a spacer, a total, or a stray cell — never
        # a person. The attendance sheet has several.
        if not name.strip():
            continue
        joined.append({"name": name, "email": email})

    seen = {key_of(r.get("name", ""), r.get("email", "")) for r in (roster or [])}
    seen |= {norm(r.get("name", "")) for r in (roster or []) if r.get("name")}
    gone = [p for p in people
            if p.email and str(p.email).strip().lower() not in seen
            and norm(p.name) not in seen]
    return {"joined": joined, "gone": gone}


def append_people(path, joined) -> int:
    """Add new joiners to the registry with their name and email only.

    Deliberately incomplete. The doc link and the manager are somebody's
    decision, not something to invent, and a row with neither must not look
    finished — so it is written with those cells empty and Active left blank,
    which reads as active, and the run names them every night until they are
    filled in.
    """
    if not joined:
        return 0
    existing = io.open(path, encoding="utf-8-sig", newline="").read()
    lines = existing.split("\n")
    # A file ending in a newline splits to a trailing "", which would put a
    # blank row between the roster and every joiner appended after it.
    trailed = bool(lines) and lines[-1].strip() == ""
    while lines and lines[-1].strip() == "":
        lines.pop()
    head = lines[0].rstrip("\r")
    width = len(head.split(","))
    crlf = lines[0].endswith("\r")
    added = 0
    for row in joined:
        if not row.get("name") and not row.get("email"):
            continue
        cells = [""] * width
        cells[0] = row.get("name", "")
        if width > 1:
            cells[1] = row.get("email", "")
        lines.append(",".join(cells) + ("\r" if crlf else ""))
        added += 1
    if trailed:
        lines.append("")          # keep the file's own trailing newline
    io.open(path, "w", encoding="utf-8-sig", newline="").write("\n".join(lines))
    return added


def deactivate_people(path, leavers) -> list:
    """Set Active to 'No' for people who have left. Returns the names done.

    Deactivated, never deleted. The row is the only record that the person
    was ever read — their doc link, their manager, the overrides somebody
    worked out for their date format. Deleting it throws all of that away
    for a mistake that takes one HR edit to make and cannot be undone, and
    a leaver who turns out to be on long leave then comes back as a brand
    new joiner with an empty row.

    Matched by email where there is one, by normalised name otherwise, and
    the rest of the line is rewritten byte for byte — a registry carrying
    hand-written overrides must come out of this unchanged except for the
    one cell.
    """
    wanted_emails = {str(getattr(p, "email", "") or "").strip().lower()
                     for p in leavers}
    wanted_emails.discard("")
    wanted_names = {norm(getattr(p, "name", "")) for p in leavers}
    wanted_names.discard("")
    if not wanted_emails and not wanted_names:
        return []

    text = io.open(path, encoding="utf-8-sig", newline="").read()
    lines = text.split("\n")
    if not lines:
        return []
    head = next(csv.reader([lines[0]]))
    lower = [c.strip().lower() for c in head]
    try:
        name_at = lower.index("name")
        email_at = lower.index("email")
        active_at = lower.index("active")
    except ValueError:
        # No Active column to write into. Saying so beats half-doing it.
        raise ValueError(f"{path} has no Name/Email/Active columns to edit")

    done = []
    for i, line in enumerate(lines[1:], 1):
        bare = line.rstrip("\r")
        if not bare.strip():
            continue
        cells = next(csv.reader([bare]))
        if len(cells) <= active_at:
            cells += [""] * (active_at + 1 - len(cells))
        email = cells[email_at].strip().lower() if len(cells) > email_at else ""
        name = cells[name_at] if len(cells) > name_at else ""
        hit = (email and email in wanted_emails) or norm(name) in wanted_names
        if not hit or not _truthy(cells[active_at] or "yes"):
            continue
        cells[active_at] = "No"
        out = io.StringIO()
        csv.writer(out, lineterminator="").writerow(cells)
        lines[i] = out.getvalue() + ("\r" if line.endswith("\r") else "")
        done.append(name.strip() or email)

    if done:
        io.open(path, "w", encoding="utf-8-sig", newline="").write("\n".join(lines))
    return done
