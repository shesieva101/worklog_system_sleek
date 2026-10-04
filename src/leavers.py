"""Deciding that somebody has actually left, not just gone missing for a day.

The attendance sheet is the roster of record, so a name disappearing from it
is the signal that somebody has gone. It is not proof. The sheet is edited by
hand every month: a new tab gets built, a row gets missed, a name gets typed
differently, and for one run a perfectly present person is simply absent from
it. Acting on that immediately would set them inactive and stop reading their
doc, and nobody would notice until they asked why they had stopped being
chased.

So absence is counted across DAYS, not runs. A person has to be missing from
the sheet on several separate days before the registry is touched, and the
count resets the moment they reappear. Several runs on the same day count
once — otherwise a morning of testing would confirm a leaver by lunchtime.
"""
from __future__ import annotations

import datetime as dt
import io
import json
from pathlib import Path


def load(path) -> dict:
    """The saved counts, or an empty one. A damaged file is never fatal."""
    try:
        text = io.open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return {}
    try:
        saved = json.loads(text)
    except ValueError:
        return {}
    return saved if isinstance(saved, dict) else {}


def save(path, state) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    io.open(path, "w", encoding="utf-8").write(
        json.dumps(state, indent=2, sort_keys=True))


def record(state, gone, day, needed=3) -> tuple:
    """Count today's absences and say who that confirms has left.

    `gone` is the registry people the attendance sheet no longer lists.
    Returns (new state, confirmed people, still-counting descriptions).
    """
    day = str(day if isinstance(day, str) else dt.date.fromisoformat(str(day)))
    missing = {p.key: p for p in gone}

    # Anyone back in the sheet loses their count entirely. Two days missing,
    # then present, then missing again is not three days of evidence — it is
    # a sheet being edited, which is the thing this guards against.
    fresh = {k: v for k, v in state.items() if k in missing}

    confirmed, counting = [], []
    for key, person in missing.items():
        seen = fresh.setdefault(key, {"name": person.name,
                                      "email": person.email, "days": []})
        seen["name"] = person.name
        seen["email"] = person.email
        days = [d for d in seen.get("days", []) if isinstance(d, str)]
        if day not in days:
            days.append(day)
        seen["days"] = sorted(set(days))
        if len(seen["days"]) >= max(1, int(needed)):
            confirmed.append(person)
        else:
            counting.append(f"{person.name} — missing on "
                            f"{len(seen['days'])} of {needed} days")
    return fresh, confirmed, counting


def forget(state, people) -> dict:
    """Drop the counts for people already dealt with, so they stop being
    reported every night after the registry has been updated."""
    done = {p.key for p in people}
    return {k: v for k, v in state.items() if k not in done}
