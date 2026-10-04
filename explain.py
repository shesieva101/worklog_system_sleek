"""Show exactly what was read from one person's doc, cell by cell.

    py explain.py Devika
    py explain.py Devika --date 2026-08-24
    py explain.py "Toufeeq Shaik" --date 2026-08-24

Nothing is written and no email is sent. Use this whenever a number on the
board looks wrong: it prints the tab it used, the header row it found, which
of your columns it took for each field, and then every row for that date with
the RAW cell beside the value it was read as.

A figure like "59.25h in a day" is almost always one of three things, and
this tells you which within about ten seconds:

  * the hours column is a running or per-day TOTAL repeated on every row,
    so summing the rows multiplies it
  * the column matched is not the one you think it is
  * several days are being read as one, because the date banner above them
    was not recognised
"""

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import yaml

import checks
import registry
from main import google_service, load_config
from reader import GoogleReader, parse_hours
from workbook_reader import WorkbookReader


def heading(text):
    print(f"\n{text}\n" + "-" * len(text))


def _dump_raw(service, reader, person, cfg, limit=30, around=None):
    """Print the sheet exactly as it is, cell by cell.

    When dates come from banner rows, the only way to see why one was missed
    is to look at the actual cells — how the banner is worded, which column
    it sits in, whether it is merged. Describing a sheet over chat loses
    precisely the details that matter, so print it verbatim.

    `around` narrows it to the part of the sheet near a date you care about,
    because the interesting rows are rarely in the first thirty.
    """
    from reader import extract_sheet_id, parse_date

    # Whichever reader is in use, what is wanted here is the same thing: the
    # raw grid. The workbook reader already has it in hand; the Google one
    # has to be asked again.
    try:
        if hasattr(reader, "_book"):                     # WorkbookReader
            book, where = reader._book(person)
            tabs = reader._choose_tabs(book, where, person)
            values = reader._grid(book, where, tabs[0])
        else:                                            # GoogleReader
            sheet_id = extract_sheet_id(person.doc_url)
            tabs = reader._choose_tabs(sheet_id, person)
            values = service.spreadsheets().values().get(
                spreadsheetId=sheet_id, range=f"'{tabs[0]}'",
                valueRenderOption="FORMATTED_VALUE").execute().get("values", [])
    except Exception as exc:  # noqa: BLE001
        print(f"     (could not re-read the sheet: {exc})")
        return

    day_first = str(cfg["doc"].get("date_order", "DMY")).upper() != "MDY"

    start, end = 0, min(limit, len(values))
    if around:
        # Find the rows whose text mentions that day number and month, and
        # show the neighbourhood. A banner that was NOT recognised will not
        # be in the parsed dates, so it can only be found by looking.
        needles = [f"{around.day:02d}", str(around.day)]
        month = [around.strftime("%b").lower(), around.strftime("%B").lower(),
                 f"{around.month:02d}"]
        hits = [i for i, row in enumerate(values)
                if any(n in " ".join(str(c) for c in row) for n in needles)
                and any(m in " ".join(str(c) for c in row).lower() for m in month)]
        if hits:
            start = max(0, hits[0] - 4)
            end = min(len(values), hits[-1] + 12)
            print(f"\n  Rows near {around} in '{tabs[0]}', exactly as they are.")
        else:
            print(f"\n  Nothing in '{tabs[0]}' even MENTIONS {around}. "
                  f"Showing the first {limit} rows instead.")
    else:
        print(f"\n  The first {limit} rows of '{tabs[0]}', exactly as they are.")

    print("  A row marked DATE? is one the script read a date out of.\n")
    for i in range(start, end):
        cells = [str(c) for c in values[i]]
        filled = [c for c in cells if c.strip()]
        mark = "      "
        if filled and len(filled) <= 3 and parse_date(filled[0], day_first):
            mark = "DATE? "
        line = " | ".join(c[:22] for c in cells[:7])
        print(f"  {mark}{i + 1:>3}  {line[:150]}")
    print("\n  Paste that whole block back to me and I can fix the matching.")


def main():
    parser = argparse.ArgumentParser(description="Explain one person's worklog")
    parser.add_argument("who", help="name, or part of it, as in the Registry")
    parser.add_argument("--date", help="YYYY-MM-DD (default: their latest day)")
    parser.add_argument("--raw", action="store_true",
                        help="always dump the top of the sheet verbatim")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    cfg["run"]["read_delay_seconds"] = 0

    # Read the docs whichever way the config says the real run reads them.
    # Explaining a doc through a different reader than the one that produced
    # the number you are questioning would be worse than useless.
    how = cfg.get("reading", {}) or {}
    by_download = str(how.get("source", "google")).lower() == "workbook"
    roster = str(cfg["sheets"].get("registry_source", "google")).lower()
    service = None if (by_download and roster != "google") else google_service()
    people = registry.load_people(cfg, service)

    wanted = args.who.strip().lower()
    matches = [p for p in people if wanted in p.name.lower()]
    if not matches:
        print(f"\n  Nobody in the registry matches {args.who!r}.")
        print("  Names loaded: " + ", ".join(p.name for p in people))
        return 1
    if len(matches) > 1:
        print(f"\n  {args.who!r} matches several people: "
              + ", ".join(p.name for p in matches))
        return 1
    person = matches[0]

    if by_download:
        reader = WorkbookReader(cfg, folder=how.get("folder", ""),
                                allow_download=bool(how.get("allow_download",
                                                            True)))
        print("  reading       as a downloaded .xlsx, no Google account")
    else:
        reader = GoogleReader(cfg, service)
    try:
        rows = reader.rows_for(person)
    except Exception as exc:  # noqa: BLE001
        print(f"\n  Could not read {person.name}'s doc: {exc}")
        return 1

    heading(f"{person.name} — {person.doc_url}")
    print(f"  tab(s) used   {reader.tab_report.get(person.key, '?')}")
    print(f"  layout        {reader.layout_report.get(person.key, '?')}")
    print("  columns       " + ", ".join(
        f"{field} <- '{header}'"
        for field, header in sorted(reader.column_report.get(person.key, {}).items())))
    print(f"  rows read     {len(rows)}")
    print(f"  date order    "
          f"{reader.date_order_report.get(person.key, '?')}")
    for where, notes in sorted(getattr(reader, "mixed_formats", {}).items()):
        for line in notes:
            print(f"  date formats  {line}")
    for where, tabs in sorted(getattr(reader, "odd_cells", {}).items()):
        print(f"  odd cells     {', '.join(tabs)} — formatted as dates, "
              f"not dates; read as blank")
    gaps = reader.missing_columns.get(person.key, [])
    if gaps:
        print(f"  missing cols  this doc has no {', '.join(gaps)} column")
    for row_no, mapping in reader.header_changes.get(person.key, []):
        cols = ", ".join(f"{f}<-{h!r}" for f, h in sorted(mapping.items()))
        print(f"  header row    {row_no}: {cols}")
    chosen = reader.hours_by_content.get(person.key)
    if chosen:
        print(f"  hours column  '{chosen}' — chosen by its VALUES, not its heading")
    if person.key in reader.estimated_hours:
        print("  hours source  an ESTIMATE column (no measured time column found)")
    for was, now in getattr(reader, "resequenced", {}).get(person.key, []):
        print(f"  date order    a banner read as {was} is {now} — the "
              f"sheet's own order says so")
    inherited = reader.filled_down.get(person.key, 0)
    if inherited:
        print(f"  merged dates  {inherited} rows took their date from the "
              f"cell above (merged date column)")

    dated = sorted({r["date"] for r in rows if r.get("date")})
    if not dated:
        print("\n  No row had a readable date. That is the problem — check the")
        print("  Date column above is the one you expect.")
        return 1
    print(f"  dates         {dated[0]} to {dated[-1]}  ({len(dated)} distinct days)")

    # A section-layout doc that found far fewer dates than it has rows is the
    # classic cause of a huge hours total: whole days got filed under one date.
    crowded = len(rows) / max(len(dated), 1)
    suspect = args.raw or (crowded > 4 and len(rows) > 5)
    if suspect:
        print(f"\n  !! {len(rows)} rows spread over only {len(dated)} date(s).")
        print("     If this doc really covers more days than that, the date")
        print("     banners above each table are not being recognised, and")
        print("     those days are being added together.")
        _dump_raw(service, reader, person, cfg)

    day = (datetime.strptime(args.date, "%Y-%m-%d").date()
           if args.date else dated[-1])

    heading(f"Rows for {day:%A %d %B %Y}")
    todays = [r for r in rows if r.get("date") == day]
    if not todays:
        near = sorted(dated, key=lambda d: abs((d - day).days))[:8]
        print(f"  Nothing on that date.")
        print(f"  Nearest dates it DID read: "
              + ", ".join(str(d) for d in sorted(near)))
        # The date is missing, so the only way to find out why is to look at
        # the rows that mention it.
        _dump_raw(service, reader, person, cfg, around=day)
        print("\n  Paste that block back and the cause will be plain.")
        return 0

    total = 0.0
    print(f"  {'#':<3} {'sheet':>5} {'date':<6} {'RAW hours':<14} {'read as':>8}   what was done")
    print("  " + "-" * 76)
    inherited_any = False
    for i, row in enumerate(todays, 1):
        raw = str(row.get("hours", "") or "")
        value = parse_hours(raw)
        if value is not None:
            total += value
        shown = f"{value:g}" if value is not None else "—"
        work = " ".join(str(row.get("work", "") or "").split())[:34]
        # Where this row's DATE came from. A row marked "^" had no date of
        # its own and took the one above — which is right for a merged cell
        # and wrong for a new day whose date cell is blank or broken.
        came = "^" if row.get("_inherited") else "typed"
        inherited_any = inherited_any or bool(row.get("_inherited"))
        line_no = row.get("_row_no") or "?"
        print(f"  {i:<3} {line_no:>5} {came:<6} {raw[:14]:<14} {shown:>8}   {work}")

    print("  " + "-" * 76)
    print(f"  {len(todays)} rows, totalling {total:g} hours")
    if inherited_any:
        print("  ^ = no date in its own row; took the date from the row above")
    # Rows for one day should sit together. Scattered ones mean the same
    # date appears in two places in the sheet, or a day in between lost its
    # date cell and its rows were swept into this one.
    lines = [r.get("_row_no") for r in todays if r.get("_row_no")]
    if len(lines) > 1 and max(lines) - min(lines) > len(lines) + 2:
        print(f"\n  !! these rows are NOT next to each other in the sheet "
              f"(lines {min(lines)} to {max(lines)}).")
        print("     One day's work should be one block. Scattered rows mean")
        print("     the date appears twice, or a day between them lost its")
        print("     date cell and was swept into this one.")

    # A day that is merely LONG rather than impossible is the harder case:
    # 15.5 hours is not obviously a fault, but it is very often two days
    # added together because one date cell was blank or unreadable and its
    # rows inherited the day above. The only way to tell is to look at the
    # sheet, so offer that rather than leaving a plausible wrong number.
    full_day = float(cfg["checks"].get("full_day_hours", 7.5) or 7.5)
    if args.raw or (0 < total <= 24 and total > full_day * 1.4):
        if not args.raw:
            print(f"\n  !! {total:g} hours is well over a working day.")
            print("     Often that is two days added together: a date cell")
            print("     left blank or unreadable makes the rows below it")
            print("     inherit the day above. Here is the sheet itself.")
        _dump_raw(service, reader, person, cfg, around=day)

    if total > 24:
        print(f"\n  !! {total:g} hours in one day is impossible.")
        print("     The most likely cause is that the hours column above is a")
        print("     DAILY or RUNNING TOTAL repeated on each row, rather than")
        print("     the time for that row alone. If so, point the `hours`")
        print("     aliases in config.yaml at your per-task column instead —")
        print("     and put the total column's name in NO alias list at all.")

    entry = reader.entry_for(person, day)
    history = reader.history_for(person, before=day,
                                 limit=cfg["checks"]["repeat_lookback_entries"])
    checks.run_all(entry, history, cfg)

    heading("What the board will say")
    print(f"  hours       {entry.hours or '(none)'}")
    print(f"  status      {entry.status or '(none)'}")
    print(f"  roadblocks  {entry.blockers or '(none)'}")
    print(f"  one line    {entry.one_liner or '(none)'}")
    if entry.flags:
        for flag in entry.flags:
            print(f"  flag        {flag.label} — {flag.detail}")
    else:
        print("  flag        none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())