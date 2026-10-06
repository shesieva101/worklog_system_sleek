# One Stop Worklog

Reads everyone's One Stop Doc each evening, checks it, and sends managers their
team's work and HR a one-row-per-team board. Replaces the daily form.

Nothing here costs money, and **no payment method should ever be attached to any
part of it** — see "Never attach billing" below.

---

## When something looks wrong, run this first

```bash
py src/main.py --dry-run --date 2026-08-24     # does Python + the packages work? (sample data)
py src/main.py --date 2026-10-01 --no-email    # read the real docs, send nothing
```

The second one names every doc it could not read and why. No service
account is used: the docs and the attendance sheet are downloaded through
their "Anyone with the link can view" sharing, and the roster is
`people.csv`.

## Windows

Commands here are written as `python3`, the Mac and Linux name. **On Windows
use `py`** instead — `python3` there hits a Microsoft Store stub and reports
"Python was not found". Same for pip: `py -m pip install -r requirements.txt`.

## Try it right now, with no setup at all

```bash
py -m pip install -r requirements.txt
py src/main.py --dry-run --date 2026-08-24
```

This uses invented people in `sample_data/`. It touches nothing real, sends
nothing, and needs no credentials. It writes:

- `out/today.csv` — what the Today tab will look like
- `out/archive.csv` — what gets kept
- `out/emails/*.html` — every email that would have gone out. **Open these in a
  browser** — they're the best way to see what the system actually does.

The sample data deliberately includes one of each problem: somebody who didn't
log, somebody on their third missed day, somebody blocked three days running,
somebody whose entry repeats yesterday's, somebody who stopped filling in hours,
and one doc that can't be opened at all.

---

## What it does each morning

At 06:00 IST (on GitHub, see "Running it every day") it reports the previous day.

1. Reads **`people.csv`** (the "registry") — who works here, their team, their manager, and
   the link to their doc.
2. Downloads each person's One Stop Doc as an .xlsx, six at a time, through its
   "Anyone with the link can view" sharing, and takes the rows for the day.
   The attendance sheet is downloaded the same way to see who was on leave.
3. Runs the checks — see below.
4. Writes `out/today.csv` and adds the day to `out/archive.csv`.
5. Emails: a nudge to anyone who didn't log, a reminder to anyone who logged
   work but no time, a note to anyone whose doc can't be read, each manager
   their team's entries, and HR the team board. The CEO gets a roll-up once a
   week.

No Google account, service account or Cloud project is involved. Email goes
out through Gmail with an app password.

### The checks

Each has a switch in `config.yaml` under `checks.enabled`, so which of them a
company wants is a decision that can be argued about and changed back without
anyone editing Python.

| Check | Fires when |
|---|---|
| `NOT_LOGGED` / `MISSED_STREAK` | No row for today. Escalates on consecutive misses. |
| `INCOMPLETE` | A required column is blank. |
| `HOURS_IMPLAUSIBLE` | More hours in one day than a day has. |
| `DAY_SPLIT` | Today's rows are in two separate places in the sheet — the date is written twice. |
| `REPEAT` | Today's text is ≥85% identical to that person's own recent entry. |
| `BLOCKED` | Status says blocked, or the text uses a blocking phrase. Escalates by day. |
| `UNREADABLE` | The doc couldn't be opened or didn't match the template. |

`UNREADABLE` is deliberately **not** the same as `NOT_LOGGED`. Somebody whose doc
we couldn't open has not missed a submission and is never reported as if they had.

`DAY_SPLIT` exists because `HOURS_IMPLAUSIBLE` only catches a doubled day when
the doubling happens to cross twenty-four hours. People build next week's
tables in advance and paste the week twice — one doc has **sixteen dates
written more than once** — and a date typed twice means the day is read twice.
One real nine-hour Tuesday came to eighteen, which no ceiling catches and
which a manager reading "Logged · 18h" has no way to question.

When the repeat is **identical** — the same rows, saying the same things, in
the same order — it is counted **once**, because that is a copy-paste and
nothing else. The flag still fires, so nobody is left thinking the sheet is
fine:

```
Sajid Ali
Logged · 9h
[ logged twice? ]
This day is written 2 times in the sheet (lines 5070–5077 and
5135–5142), with the same rows each time — so it is counted once,
and the figure above is for one day. The repeat still wants deleting.
```

When the two blocks say **different** things, both are counted, because that
is either a split shift or a day in between that lost its date — and which of
those it is cannot be decided from here. The flag says so in those words, and
the figure is left as the sum it honestly is.

The line is drawn at whole blocks, never at single rows, and it is drawn there
deliberately: a real day can read Task / Task / Task, and dropping those loses
a real morning — which is exactly why `_merge_rows` refuses to de-duplicate
rows within a tab. Eight rows repeating with the same notes and the same
durations cannot happen by accident.

All of them are plain arithmetic and text comparison. **There is no AI anywhere
in this**, and none is needed.

---

## Setup on a computer

1. Install Python 3.11+ (on Windows tick "Add python.exe to PATH").
2. Open this folder (the one with `config.yaml`) in VS Code, then a terminal:

   ```bash
   py -m pip install -r requirements.txt
   ```

3. On the Gmail account that sends the emails: turn on 2-Step Verification,
   then create an **app password** (myaccount.google.com → App passwords).
4. Copy `.env.example` to `.env` and fill in `GMAIL_USER` and
   `GMAIL_APP_PASSWORD`. `.env` is in `.gitignore` and is never committed.
5. Put the history files, if you have them, in `out/`: `archive.csv`,
   `leave.csv`, `leavers.json`. Without them missed-day streaks start at zero.
6. In `config.yaml` set `email.hr_recipients` and `email.ceo_recipients`.
   While testing, set `email.redirect_all_to` to your own address.
7. Test, in this order:

   ```bash
   py src/main.py --dry-run --date 2026-08-24     # sample data, seconds
   py send_test_email.py                          # one email, to yourself
   py src/main.py --date 2026-10-01 --no-email    # real docs, nothing sent
   py src/main.py --date 2026-10-01               # real run
   ```

**Every One Stop Doc and the attendance sheet must be shared "Anyone with the
link → Viewer".** That is the only access the script has. A doc that isn't is
reported as private, and its owner is emailed how to fix it.

---

## Running it every day (GitHub Actions)

1. Create a **private** GitHub repository and push this folder. Never commit
   `.env` or any password. Add the history files with
   `git add -f out/archive.csv out/leave.csv out/leavers.json` (`out/` is
   otherwise ignored).
2. Settings → Secrets and variables → Actions → add two repository secrets:

   | Secret | Value |
   |---|---|
   | `GMAIL_USER` | the sending Gmail address |
   | `GMAIL_APP_PASSWORD` | its app password |

3. Settings → Actions → General → Workflow permissions → **Read and write**.
   The workflow commits `people.csv` and the `out/` history files back after
   each run, so the next morning remembers this one.
4. Actions tab → enable workflows → **Worklog digest** → Run workflow: first
   with *dry run*, then with a date and *no_email*, then plain.

`.github/workflows/daily.yml` runs at 00:30 UTC = 06:00 IST every day and
reports yesterday. GitHub may start it late; nothing depends on the minute.
Re-run a missed day from the Actions tab with its date.

---

## Never attach billing

No part of this needs a payment method. GitHub's free Actions allowance for
private repositories is far more than this uses; don't add a spending limit
or card.

---

## Running it

```bash
py src/main.py --dry-run                 # sample data, nothing sent
py src/main.py --yesterday               # what the daily schedule runs
py src/main.py --date 2026-08-24         # a particular day
py src/main.py --date 2026-08-24 --no-email   # emails to out/emails/ only
py explain.py "<name>" --date 2026-08-24      # how one person's day was read
```

Re-running the same date is safe. That day's rows in the archive are replaced
rather than duplicated, and every other day is left alone.

---

## Handover

Everything is in this repository except two things:

1. **The Gmail app password** — each owner makes their own (`.env` locally,
   repository secrets on GitHub).
2. **The history** — `out/archive.csv`, `out/leave.csv`, `out/leavers.json`,
   committed to the repository by the daily run.

To stop everything: disable the workflow in the Actions tab. The One Stop Docs
are untouched, and everything read out of them is still in the archive.

---

## Files

```
config.yaml              every setting you'd normally want to change
people.csv               the roster: who logs, their team, manager, doc link
holidays.csv             company holidays
.env.example             template for .env (Gmail address + app password)
src/main.py              the daily job
src/workbook_reader.py   downloads and reads the docs
src/reader.py            tab, column, date and time matching
src/registry.py          reads people.csv
src/attendance.py        reads the attendance sheet (leave)
src/checks.py            the checks
src/writer.py            writes out/today.csv and out/archive.csv
src/render.py, board_page.py, digest_page.py   the emails and the board
src/mailer.py            sends, or writes to out/emails/
explain.py               shows how one person's day was read
send_test_email.py       sends one test email to yourself
sample_data/             invented people and docs for the dry run
.github/workflows/daily.yml   the daily schedule
```

The script never writes to anyone's One Stop Doc. It only downloads a copy.

---

## Managers on HR's board

A manager has **no row in the registry**, and should not have one: the registry
is the list of people expected to file a worklog here, and showing a manager as
a miss would be a lie. But they still get a card on HR's board, and plenty of
them keep a worklog anyway — so `manager_docs` in config is where the two
things the registry cannot supply come from:

```yaml
manager_docs:
  praneeth@sievanetworks2.com:
    name: "Pittu Sai Praneeth"
    doc: "https://docs.google.com/spreadsheets/d/.../edit"
```

- **`doc`** is read like anybody else's, so the card carries their real hours
  instead of a link and a blank.
- **`name`** is their full name. Nothing else in the system has it: the
  registry's Manager column holds whatever each person typed into their own
  row — usually a first name — which is fine for matching a team to its
  manager and wrong on a record HR keeps.

Key it by their address exactly as the registry's Manager Email column has it;
their name works too. A bare URL in place of the two lines still means the doc
only, as it always did.

None of this makes a manager a defaulter. Their entry is kept apart from
everyone else's for the whole run: **never counted** in a team's total, never
flagged, never chased, never nudged. A manager who wrote nothing reads
"Manages this team", exactly as one with no doc at all does — the board never
says "nothing logged" about somebody who was not asked to log. A manager who
*is* on the registry is read as themselves and keeps their own row's name and
doc; config cannot override that by accident.

Their hours are their own card's figure and are **not** added to the team
total, since they are not in the team's denominator either.

Their card is drawn in its **own colour** — violet, where everyone else's is
green, amber, red or grey. Those four say how somebody's day went against
what was expected of them; a manager's card is not a verdict on a day at all,
so it must not borrow their colour. In particular a manager who logged used
to come out the same green as the nine people who were actually asked to
file. The colour says whose card it is; the status line (`Logged · 7.5h`, or
`Manages this team`) says what they did.

---

## Known gap: nobody records that a manager actually reviewed

HR's board shows each team's **manager**, not a tick saying they reviewed it.
That's deliberate. Nothing in the system currently knows whether a manager read
their team's entries, and a green tick that only means "this person exists in
the registry" is worse than no column at all — it would tell HR everything is
handled when it might not be.

Real review tracking needs somewhere a manager can mark it, which needs the
per-manager sheets (each manager gets their own small results sheet scoped to
their team, with a "reviewed" cell the script reads back). That's the next piece
of work, not something in this version.

---

## Testing against real docs without emailing real people

Set `email.redirect_all_to` in `config.yaml` to your own address. While it has a
value, **every** email — nudges, manager summaries, the HR board — goes to you
instead, with the intended recipient at the front of the subject line.

Clear it to `""` only when you are genuinely going live.

## Two completely different layouts

Real worklogs come in two shapes and the script handles both, deciding per doc:

**rows** — every row carries its own date.

```
Date | Task | Subtask | Time Spent | Status | Roadblocks | ETA
```

**sections** — there is no date column at all. The date sits in a banner above
the table, one section per day, and the headers are not on row 1.

```
Work Log
01-15-2026 Thursday          <- the date lives here
9:00 PM to 5:00 AM (IST)
SL no | Activity | Notes | Duration | Total Hours
1     | Firewall audit | 40 of 120 | 4 | 4
```

Detection is automatic: a header row naming the work but with no date column
means a section layout. Set a person's **Format** column in `people.csv` to
`rows` or `sections` to override it.

### Dates

`parse_date` takes a date in whatever shape somebody typed it:

| Shape | Examples |
| --- | --- |
| ISO | `2026-08-24`, `2026/08/24`, `2026.08.24`, `2026-08-24T09:30:00` |
| all numeric | `24/08/2026`, `08-24-2026`, `25/08/26`, `24.08.26`, `24