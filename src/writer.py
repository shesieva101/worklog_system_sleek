"""Writing the Today and Archive tabs.

Two writers with the same interface, matching the two readers:

  GoogleWriter — writes to the real results sheet.
  FileWriter   — writes CSV files into out/, for dry runs.

Today is cleared and rewritten every evening. Archive is only ever appended
to — nothing is deleted, and today's rows are removed first if the script is
re-run for the same date, so a repeat run is safe.
"""

import csv
from pathlib import Path

from reader import execute_api, extract_sheet_id
from attendance import LEAVE_HEADERS
from render import ARCHIVE_HEADERS, TODAY_HEADERS


class FileWriter:
    def __init__(self, out_dir="out"):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def write_today(self, rows):
        path = self.dir / "today.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(TODAY_HEADERS)
            writer.writerows(rows)
        return path

    def write_leave(self, rows, day):
        """Same rule as the real writer: replace this day's attendance-derived
        rows, keep every other day, and never touch a hand-typed row."""
        path = self.dir / "leave.csv"
        kept = []
        if path.exists():
            with path.open(newline="", encoding="utf-8-sig") as fh:
                existing = list(csv.reader(fh))
            kept = [r for r in existing[1:]
                    if r and not (r[0] == day.isoformat()
                                  and (r[-1] or "").strip().lower() == "attendance")]
        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(LEAVE_HEADERS)
            writer.writerows(kept + rows)
        return path

    def append_archive(self, rows, day):
        """Same re-run behaviour as the real writer: today's rows are replaced,
        every other day is left alone, so running twice is safe."""
        path = self.dir / "archive.csv"
        kept = []
        if path.exists():
            with path.open(newline="", encoding="utf-8-sig") as fh:
                existing = list(csv.reader(fh))
            kept = [r for r in existing[1:] if r and r[0] != day.isoformat()]

        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(ARCHIVE_HEADERS)
            writer.writerows(kept + rows)
        self._archive = kept + rows
        return path

    def archive_history(self):
        """Every archive row, header stripped. Used to draw the trend strip."""
        if getattr(self, "_archive", None) is not None:
            return self._archive
        path = self.dir / "archive.csv"
        if not path.exists():
            return []
        with path.open(newline="", encoding="utf-8-sig") as fh:
            return [r for r in list(csv.reader(fh))[1:] if r]


class GoogleWriter:
    def __init__(self, service, cfg):
        self.service = service
        self.cfg = cfg
        # Accepts a bare ID or the whole URL pasted from the address bar.
        self.book = extract_sheet_id(cfg["sheets"]["results_id"])

    def _values(self):
        return self.service.spreadsheets().values()

    def _ensure_size(self, tab, rows_needed, cols_needed):
        """Grow the tab if what we're about to write won't fit.

        A Google Sheets tab has a fixed grid — 1000 rows by 26 columns when
        it's new — and writing past the edge fails with "exceeds grid limits"
        rather than growing it for you. Archive passes 1000 rows within the
        first few months, so this has to be handled, not hoped about.
        """
        # Every call here goes through execute_api. The writes happen at the
        # very end of the evening, after every doc has been read — losing the
        # run to one bad second is the most expensive failure in the script.
        meta = execute_api(self.service.spreadsheets().get(
            spreadsheetId=self.book,
            fields="sheets.properties(sheetId,title,gridProperties)"))
        for sheet in meta.get("sheets", []):
            props = sheet["properties"]
            if props["title"] != tab:
                continue
            grid = props.get("gridProperties", {})
            rows = grid.get("rowCount", 0)
            cols = grid.get("columnCount", 0)
            if rows >= rows_needed and cols >= cols_needed:
                return
            execute_api(self.service.spreadsheets().batchUpdate(
                spreadsheetId=self.book,
                body={"requests": [{"updateSheetProperties": {
                    "properties": {
                        "sheetId": props["sheetId"],
                        # A little headroom so we're not resizing every night.
                        "gridProperties": {
                            "rowCount": max(rows, rows_needed + 500),
                            "columnCount": max(cols, cols_needed),
                        },
                    },
                    "fields": "gridProperties(rowCount,columnCount)"}}]}
            ))
            return
        raise RuntimeError(
            f"the results sheet has no tab called '{tab}' — create it, or "
            f"correct the name in config.yaml")

    def write_today(self, rows):
        tab = self.cfg["sheets"]["today_tab"]
        self._ensure_size(tab, len(rows) + 1, len(TODAY_HEADERS))
        # Clear the whole tab, then write the header and today's rows.
        execute_api(self._values().clear(spreadsheetId=self.book,
                                         range=f"'{tab}'"))
        execute_api(self._values().update(
            spreadsheetId=self.book,
            range=f"'{tab}'!A1",
            valueInputOption="RAW",
            body={"values": [TODAY_HEADERS] + rows},
        ))

    def write_leave(self, rows, day):
        """Write what the attendance sheet said, in words.

        Two kinds of row live in this tab. Rows this script wrote are marked
        'attendance' and are rewritten every evening. Rows a person typed are
        marked anything else — usually 'manual' — and are never touched, so
        HR can correct a mis-read colour, or record leave that was approved
        after the fact, and the correction survives the next run.
        """
        tab = self.cfg["sheets"].get("leave_tab", "Leave")
        try:
            existing = execute_api(self._values().get(
                spreadsheetId=self.book, range=f"'{tab}'"
            )).get("values", [])
        except Exception as exc:                              # noqa: BLE001
            # No Leave tab is not a failure — leave reading is optional, and
            # the rest of the evening's work is already done by this point.
            if "unable to parse range" in str(exc).lower() or "not found" in str(exc).lower():
                return None
            raise

        stamp = day.isoformat()
        kept = []
        for row in existing[1:]:
            if not row:
                continue
            source = (row[-1] if len(row) >= len(LEAVE_HEADERS) else "").strip().lower()
            if row[0] == stamp and source == "attendance":
                continue                      # ours, from an earlier run today
            kept.append(row)

        self._ensure_size(tab, len(kept) + len(rows) + 1, len(LEAVE_HEADERS))
        execute_api(self._values().clear(spreadsheetId=self.book,
                                         range=f"'{tab}'"))
        execute_api(self._values().update(
            spreadsheetId=self.book,
            range=f"'{tab}'!A1",
            valueInputOption="RAW",
            body={"values": [LEAVE_HEADERS] + kept + rows},
        ))
        return len(rows)

    def append_archive(self, rows, day):
        tab = self.cfg["sheets"]["archive_tab"]

        existing = execute_api(self._values().get(
            spreadsheetId=self.book, range=f"'{tab}'"
        )).get("values", [])

        if not existing:
            execute_api(self._values().update(
                spreadsheetId=self.book,
                range=f"'{tab}'!A1",
                valueInputOption="RAW",
                body={"values": [ARCHIVE_HEADERS]},
            ))
            existing = [ARCHIVE_HEADERS]

        # Re-running for the same day must not double up. Drop today's rows
        # and rewrite them, keeping every other day untouched.
        stamp = day.isoformat()
        kept = [r for r in existing[1:] if not (r and r[0] == stamp)]

        self._ensure_size(tab, len(kept) + len(rows) + 1, len(ARCHIVE_HEADERS))
        execute_api(self._values().clear(spreadsheetId=self.book,
                                         range=f"'{tab}'"))
        execute_api(self._values().update(
            spreadsheetId=self.book,
            range=f"'{tab}'!A1",
            valueInputOption="RAW",
            body={"values": [ARCHIVE_HEADERS] + kept + rows},
        ))
        # Kept for the trend strip. The rows have just been in our hands, so
        # asking Google for them again a second later would be one more call
        # to fail on for no new information.
        self._archive = kept + rows

    def archive_history(self):
        """Every archive row, header stripped, for the trend strip.

        A drawing on an email is never worth stopping the run for, so a
        failure here comes back empty and the email goes out without it.
        """
        if getattr(self, "_archive", None) is not None:
            return self._archive
        tab = self.cfg["sheets"].get("archive_tab", "Archive")
        try:
            values = execute_api(self._values().get(
                spreadsheetId=self.book, range=f"'{tab}'"
            )).get("values", [])
        except Exception:                                     # noqa: BLE001
            return []
        return [r for r in values[1:] if r]