"""The clickable board — one HTML file, attached to HR's email.

Why a file and not the email itself: a mail client strips JavaScript and
ignores anything that would let a message change what it is showing, so
"click Programming Team and go to their page" cannot happen inside an inbox.
It can happen in a browser. So the evening job builds this one self-contained
file and attaches it: HR opens it, clicks a team, sees that team's people as
cards with their One Stop Doc links, and presses Back to return.

Self-contained is the whole point. No server, no hosting bill, no employee
names or hours sitting on the public internet — the file only ever exists in
the inbox of the people who were sent it, and it works with no connection.

The main page deliberately matches the board in the email itself, so opening
the attachment feels like carrying on rather than arriving somewhere new.
"""

import json
import re
from datetime import date

import insights
from render import (INK, MUTED, FAINT, LINE, PAGE, LINK, FONT,
                    TREND_GOOD, TREND_OK, TREND_BAD,
                    RED, RED_BG, RED_LINE, AMBER, AMBER_BG, AMBER_LINE,
                    GREEN, GREEN_BG, FULL_DAY_HOURS, esc)

# The page paints itself in CSS variables rather than fixed hex, which is
# what lets one attribute on <html> repaint the whole thing for dark mode.
# The real colours are declared once, in the two blocks below; every rule
# and every inline style from here on refers to them by name.
LIGHT = {"page": PAGE, "card": "#ffffff", "edge": LINE, "ink": INK,
         "muted": MUTED, "faint": FAINT, "link": LINK,
         "good": TREND_GOOD, "ok": TREND_OK, "bad": TREND_BAD,
         "track": "#eef1f4", "gap": "#cfd6dc",
         "tint-good": GREEN_BG, "tint-ok": AMBER_BG, "tint-bad": RED_BG,
         "edge-good": "#cfe3da", "edge-ok": AMBER_LINE, "edge-bad": RED_LINE,
         # The manager's own colour. Violet because it has to read as "not
         # one of the others" at a glance: green, amber, red and grey all
         # say how somebody's DAY went, and a manager's card is not a
         # verdict on a day at all — they were never asked to file one.
         "mgr": "#5a3f8c", "tint-mgr": "#f2ecfa", "edge-mgr": "#dcd0ec",
         "pill": INK, "pill-ink": "#ffffff", "pill-accent": "#8fd3bb"}
DARK = {"page": "#10171c", "card": "#18222a", "edge": "#2b3742",
        "ink": "#e6ecf1", "muted": "#9fb0bd", "faint": "#7d8f9d",
        "link": "#7ab6f0", "good": "#4c9e83", "ok": "#d0a04a",
        "bad": "#d4685c", "track": "#222e37", "gap": "#33414c",
        "tint-good": "#1b2c28", "tint-ok": "#2c2822", "tint-bad": "#2e2020",
        "edge-good": "#2f4a41", "edge-ok": "#4a3f2a", "edge-bad": "#4d3029",
        "mgr": "#a99ae0", "tint-mgr": "#252338", "edge-mgr": "#453f6d",
        "pill": "#34434f", "pill-ink": "#ffffff", "pill-accent": "#8fd3bb"}

# Inside this module the names now mean "the variable", not "the colour".
INK, MUTED, FAINT, LINE = ("var(--ink)", "var(--muted)", "var(--faint)",
                           "var(--edge)")
PAGE, LINK = "var(--page)", "var(--link)"
RED, RED_BG, RED_LINE = "var(--bad)", "var(--tint-bad)", "var(--edge-bad)"
AMBER, AMBER_BG, AMBER_LINE = "var(--ok)", "var(--tint-ok)", "var(--edge-ok)"
GREEN, GREEN_BG = "var(--good)", "var(--tint-good)"
MGR, MGR_BG, MGR_LINE = "var(--mgr)", "var(--tint-mgr)", "var(--edge-mgr)"
CARD, TRACK = "var(--card)", "var(--track)"
PILL, PILL_INK = "var(--pill)", "var(--pill-ink)"

# Routing is by #hash, so the browser's own Back button works and nothing
# has to be reimplemented. Escape goes back too, and every team page carries
# a visible back link for people who use neither.
_SCRIPT = r"""
(function () {
  var DATA = JSON.parse(document.getElementById('data').textContent);
  var pages = document.querySelectorAll('.page');
  var RANK = { missing: 0, broken: 1, flagged: 2, clean: 3, off: 4,
               manager: 5 };

  function make(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    // textContent, never innerHTML: worklog text is written by people and
    // must never be able to become markup.
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function statusLine(p) {
    var el = make('p', 'status', '');
    // Two nodes, so a short day can colour its FIGURE and nothing else.
    // Still textContent on both: a status is built here, but the hours came
    // out of somebody's sheet, and nothing from a sheet may become markup.
    if (p.hours && p.statusLabel) {
      el.appendChild(document.createTextNode(p.statusLabel + ' · '));
      el.appendChild(make('span', p.short ? 'hrs short' : 'hrs',
                          p.hours + 'h'));
    } else {
      el.textContent = p.status;
    }
    return el;
  }

  function card(p) {
    var linked = /^https?:\/\//i.test(p.doc);
    var box = make(linked ? 'a' : 'article',
                   'card ' + p.kind + (linked ? ' linked' : ''));
    if (linked) {
      box.href = p.doc;                  // a property, never parsed as HTML
      box.target = '_blank';
      box.rel = 'noopener';
      box.title = 'Open ' + p.name + '’s One Stop Doc';
    }

    var who = make('div', 'who');
    who.appendChild(make('span', 'mono', p.initials));
    var col = make('div', '');
    var head = make('h3', '');
    head.appendChild(document.createTextNode(p.name));
    if (p.manager) head.appendChild(make('span', 'badge', 'Manager'));
    col.appendChild(head);
    col.appendChild(statusLine(p));
    who.appendChild(col);
    box.appendChild(who);

    if (p.chips.length) {
      var chips = make('div', 'chips');
      p.chips.forEach(function (c) { chips.appendChild(make('span', 'chip', c)); });
      box.appendChild(chips);
    }
    if (p.line) box.appendChild(make('p', 'line', p.line));

    // A manager was never asked to keep a worklog, so "no doc link" is not a
    // gap on their card — it is a line of alarm about something nobody wants.
    // And where the status ALREADY says there is no link, saying it again
    // underneath makes one missing cell look like three separate problems:
    // Harsha Vardhan's card carried the same sentence as a heading, as a chip
    // and as a footer.
    if (linked) box.appendChild(make('span', 'doc', 'Open One Stop Doc →'));
    else if (p.kind !== 'manager' && p.status !== 'No doc link in the registry')
      box.appendChild(make('span', 'doc warn', 'No doc link in the registry'));
    return box;
  }

  // Each team page carries its own panel, so each one wires up its own.
  Object.keys(DATA.teams).forEach(function (slug) {
    var page = document.getElementById('page-' + slug);
    if (!page) return;
    var people = DATA.teams[slug];
    var list = page.querySelector('.list');
    var none = page.querySelector('.none');
    var search = page.querySelector('.q');
    var order = page.querySelector('.order');
    var shown = page.querySelector('.shown');
    var tabs = page.querySelectorAll('.tab');
    var filter = 'attention';

    function draw() {
      var q = search.value.trim().toLowerCase();
      var rows = people.filter(function (p) {
        if (filter === 'attention' && (p.kind === 'clean'
            || p.kind === 'manager' || p.kind === 'off')) return false;
        if (filter === 'clear' && p.kind !== 'clean') return false;
        return !q || p.haystack.indexOf(q) !== -1;
      });

      var how = order.value;
      rows.sort(function (a, b) {
        if (how === 'hours') {
          // No hours at all sorts above a two-hour day: an empty day is the
          // emptiest day there is.
          var x = a.hoursValue === null ? -1 : a.hoursValue;
          var y = b.hoursValue === null ? -1 : b.hoursValue;
          if (x !== y) return x - y;
        } else if (how === 'name') {
          return a.name.localeCompare(b.name);
        } else if (RANK[a.kind] !== RANK[b.kind]) {
          return RANK[a.kind] - RANK[b.kind];
        }
        return a.name.localeCompare(b.name);
      });

      list.textContent = '';
      rows.forEach(function (p) { list.appendChild(card(p)); });
      none.hidden = rows.length > 0;
      shown.textContent = rows.length === people.length
        ? people.length + (people.length === 1 ? ' person' : ' people')
        : rows.length + ' of ' + people.length;
    }

    tabs.forEach(function (t) {
      t.addEventListener('click', function () {
        tabs.forEach(function (o) { o.classList.remove('on'); });
        t.classList.add('on');
        filter = t.getAttribute('data-filter');
        draw();
      });
    });
    search.addEventListener('input', draw);
    search.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { search.value = ''; draw(); }
    });
    order.addEventListener('change', draw);
    draw();
  });

  // The board's own search, across the whole company.
  //
  // HR's question is "where is Rohini" or "how is the Programming team
  // doing", and until now both meant knowing which team to open first and
  // scrolling for it. This searches every person and every team at once.
  // Clicking a person opens their team page with that team's own search
  // already filled in, so their card is the one thing on the screen.
  (function () {
    var box = document.querySelector('.findq');
    var out = document.querySelector('.findout');
    var note = document.querySelector('.findnote');
    var wrap = document.querySelector('.boardwrap');
    if (!box || !out || !wrap) return;
    var people = DATA.index || [];
    var teams = DATA.teamIndex || [];

    function hit(title, sub, right, go) {
      var b = document.createElement('button');
      b.className = 'hit';
      var left = document.createElement('div');
      var who = document.createElement('div');
      who.className = 'who';
      who.textContent = title;
      left.appendChild(who);
      if (sub) {
        var s = document.createElement('div');
        s.className = 'sub';
        s.textContent = sub;
        left.appendChild(s);
      }
      b.appendChild(left);
      if (right) {
        var r = document.createElement('div');
        r.className = 'right';
        r.textContent = right;
        b.appendChild(r);
      }
      b.addEventListener('click', go);
      return b;
    }

    function heading(text) {
      var h = document.createElement('div');
      h.className = 'findhead';
      h.textContent = text;
      return h;
    }

    function open(slug, name) {
      // Hand the team page its own search, so the person asked for is the
      // card showing rather than one of fourteen.
      var page = document.getElementById('page-' + slug);
      if (page && name) {
        var inner = page.querySelector('.q');
        if (inner) {
          var all = page.querySelector('[data-filter="all"]');
          if (all) all.click();        // a clean day is still an answer
          inner.value = name;
          inner.dispatchEvent(new Event('input'));
        }
      }
      location.hash = '#' + slug;
    }

    function draw() {
      var q = box.value.trim().toLowerCase();
      out.textContent = '';
      if (!q) {
        out.hidden = true;
        wrap.hidden = false;
        note.textContent = '';
        return;
      }
      var whoHits = people.filter(function (p) {
        return p.haystack.indexOf(q) !== -1;
      });
      var teamHits = teams.filter(function (t) {
        return t.haystack.indexOf(q) !== -1;
      });

      out.hidden = false;
      wrap.hidden = true;

      if (teamHits.length) {
        out.appendChild(heading(teamHits.length === 1 ? '1 team' :
                                teamHits.length + ' teams'));
        teamHits.forEach(function (t) {
          out.appendChild(hit(t.team, t.manager || 'No manager set',
                              t.logged + ' of ' + t.total + ' logged',
                              function () { open(t.slug, ''); }));
        });
      }
      if (whoHits.length) {
        out.appendChild(heading(whoHits.length === 1 ? '1 person' :
                                whoHits.length + ' people'));
        whoHits.forEach(function (p) {
          var right = p.hours ? p.hours : '';
          out.appendChild(hit(p.name, p.team + ' · ' + p.status, right,
                              function () { open(p.slug, p.name); }));
        });
      }
      if (!teamHits.length && !whoHits.length) {
        var none = document.createElement('div');
        none.className = 'empty';
        none.textContent = 'Nobody and no team matches that.';
        out.appendChild(none);
      }
      note.textContent = 'Press Escape to clear.';
    }

    box.addEventListener('input', draw);
    box.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { box.value = ''; draw(); }
    });
    draw();
  })();

  // Routing is by #hash, so the browser's own Back button works and nothing
  // has to be reimplemented. Escape goes back too, and every team page
  // carries a visible back link for people who use neither.
  function show() {
    var id = (location.hash || '#board').slice(1);
    var target = document.getElementById('page-' + id) ||
                 document.getElementById('page-board');
    for (var i = 0; i < pages.length; i++) pages[i].classList.remove('on');
    target.classList.add('on');
    document.title = target.getAttribute('data-title');
    window.scrollTo(0, 0);
  }
  window.addEventListener('hashchange', show);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && location.hash && location.hash !== '#board'
        && e.target.className !== 'q' && e.target.className !== 'findq') {
      history.back();
    }
  });
  show();
})();
"""


def _slug(text) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return out or "team"


def _tone(row) -> tuple:
    """(text colour, background, border) for a team, by how its day went."""
    if row["critical"]:
        return RED, RED_BG, RED_LINE
    return GREEN, CARD, LINE


def _bar(done, total, colour) -> str:
    total = max(int(total or 0), 1)
    pct = max(0, min(100, round(100 * done / total)))
    return (f'<div class="bar"><span style="width:{pct}%;background:{colour}">'
            f'</span></div>')


def _figure(hours: str, full_day=FULL_DAY_HOURS) -> str:
    """The hours as they appear in a status line — red when short of a day.

    The same rule the browser applies in statusLine(), kept here so the two
    ways of drawing a card cannot disagree about which days are short.
    """
    try:
        value = float(hours)
    except ValueError:
        value = None
    figure = f"{esc(hours)}h"
    if value is not None and value < full_day:
        return f'<span class="hrs short">{figure}</span>'
    return f'<span class="hrs">{figure}</span>'


def _broken_status(member) -> str:
    """The bold line on a card whose doc did not produce a day.

    Somebody with no link in the registry at all is not a doc that could not
    be read — there is nothing to read, and saying otherwise sends whoever
    opens the board hunting through a sheet's sharing settings for a sheet
    that was never named. It is a registry row to finish, not a doc to fix,
    and it is fixed by a different person in a different place.
    """
    if not (member.get("doc_url") or "").strip():
        return "No doc link in the registry"
    # A link that no longer opens anything is not the same fault as a doc
    # that was never shared, and it is not fixed the same way: one is a
    # sharing setting, the other is a link HR has to be given again.
    if member.get("problem_kind") == "moved":
        return "Link no longer works — new one needed"
    if member.get("problem_kind") == "private":
        return "Doc is not shared"
    return "Doc could not be read"


def _state(member, full_day=FULL_DAY_HOURS) -> tuple:
    """(colour, background, status text) for one person's day."""
    state = member.get("state", "logged")
    hours = str(member.get("hours") or "").strip()
    # Same order as _people_data: whose card it is decides the colour, and
    # the two must not be able to disagree about it.
    if member.get("is_manager") or state == "no_row":
        return MGR, MGR_BG, (f"Logged &middot; {_figure(hours, full_day)}"
                             if hours else "Manages this team")
    if state == "unreadable":
        return MUTED, TRACK, _broken_status(member)
    if state == "not_logged":
        return RED, RED_BG, "Nothing logged today"
    if member.get("flags"):
        return AMBER, AMBER_BG, (f"Logged &middot; {_figure(hours, full_day)}"
                                 if hours else "Logged")
    return GREEN, GREEN_BG, (f"Logged &middot; {_figure(hours, full_day)}"
                             if hours else "Logged")


def _chip(text, colour, background, border=None) -> str:
    return (f'<span class="chip" style="color:{colour};background:{background};'
            f'border-color:{border or background}">{esc(text)}</span>')


def _people_data(members, full_day=FULL_DAY_HOURS) -> list:
    """One team's people as plain data.

    HR asked for the same panel the managers got — search, the three tabs,
    a sort. That means the cards are built in the browser rather than here,
    which has a second benefit: worklog text goes in as JSON and reaches the
    page through textContent, so it can never become markup.
    """
    out = []
    for member in members:
        state = member.get("state", "logged")
        # A manager's card is its own kind, whether or not they logged. Given
        # "clean" it came out the same green as the nine people who WERE
        # asked to file, which is the one thing it must not look like: green
        # on this board means a day that met the expectation, and there was
        # no expectation on them. It also has to stay distinct when they DID
        # log, which is exactly when it stopped being distinct before.
        if member.get("is_manager"):
            kind, status = "manager", "Manages this team"
        elif state == "no_row":
            kind, status = "manager", "Manages this team"
        elif state == "on_leave":
            kind, status = "off", (member.get("leave") or "Not working today")
        elif member.get("leave"):
            # Not working, but they wrote something anyway, so their state is
            # "logged". The day is still leave and the card has to say so —
            # left to the branches below it came out amber for a missing
            # figure, on somebody nobody expected a figure from.
            kind, status = "off", member["leave"]
        elif state == "pending":
            # Its own thing, and NOT "missing": nobody knows yet whether a
            # worklog was owed. Drawn in the neutral style the unreadable
            # docs use, because like them it is a gap in what we know rather
            # than a verdict on the person.
            kind, status = "broken", "Attendance not filled in yet"
        elif state == "unreadable":
            kind, status = "broken", _broken_status(member)
        elif state == "not_logged":
            kind, status = "missing", "Nothing logged today"
        elif member.get("flags"):
            kind, status = "flagged", "Logged"
        else:
            kind, status = "clean", "Logged"

        hours = str(member.get("hours") or "").strip()
        # The status line is carried in two pieces as well as whole, because
        # the FIGURE gets coloured on its own and the rest of the line does
        # not. Building it as one string and then colouring the lot would
        # repaint "Logged" too, which says nothing about the length of the
        # day, and on a flagged card would overwrite the amber that does
        # mean something.
        #
        # "manager" is in this list so that a manager who keeps a worklog
        # still shows the figure. The card's COLOUR says whose card it is;
        # the status line says what they did.
        label = ""
        if hours and kind in ("clean", "flagged", "manager"):
            label, status = "Logged", f"Logged · {hours}h"
        try:
            value = float(hours)
        except ValueError:
            value = None

        # A day shorter than a full one. Nothing is FLAGGED by this and
        # nobody is emailed about it — the system cannot know who was on
        # half a day's leave or works part time. It shows what it read, in
        # a colour that says "look at this", and leaves the judgement to
        # whoever opens the board. Strictly BELOW: a day of exactly eight
        # hours is a full day and is not marked.
        short = bool(label) and value is not None and value < full_day

        name = member.get("name") or "—"
        # A card's body is what the person wrote. An unreadable doc has no
        # such text and used to leave the body empty, so the card said "Doc
        # could not be read" and stopped — the same four words whether the
        # registry has no link for them, the link points at a Google Form,
        # or the sheet is private. The reader already knows which; it just
        # was not being carried this far. Search finds it too, so "not
        # shared" pulls up every doc that needs a Share click.
        line = member.get("one_liner") or ""
        if kind == "broken":
            # Not when the status line is already "No doc link in the
            # registry": the reader's words for that say the same thing, and
            # a card that says it twice reads as a glitch.
            line = (member.get("problem") or "").strip()
            if not (member.get("doc_url") or "").strip():
                line = ""
        elif kind == "missing" and member.get("note"):
            # "Nothing logged today" is true and, on its own, was sending
            # somebody to chase a person whose day was in the next tab along.
            line = member["note"]
        out.append({
            "name": name,
            "initials": member.get("initials") or "?",
            "kind": kind,
            "status": status,
            "hours": hours,
            "hoursValue": value,
            "statusLabel": label,
            "short": short,
            "manager": bool(member.get("is_manager")),
            "chips": list(member.get("flags") or []),
            "line": line,
            "doc": (member.get("doc_url") or "").strip(),
            "haystack": f"{name} {line}".lower(),
        })
    return out


def _card(member) -> str:
    """One person: who they are, how today went, and the way into their doc."""
    colour, background, status = _state(member)
    name = member.get("name") or "—"
    url = (member.get("doc_url") or "").strip()
    linked = url.lower().startswith(("http://", "https://"))

    badge = ('<span class="badge">Manager</span>'
             if member.get("is_manager") else "")
    chips = "".join(_chip(f, AMBER, AMBER_BG, AMBER_LINE)
                    for f in (member.get("flags") or []))
    # Same as _people_data: on an unreadable doc the body carries the reason,
    # because "Doc could not be read" on its own tells nobody what to do next.
    line = member.get("one_liner") or ""
    if (member.get("state") == "unreadable" and not member.get("is_manager")
            and url):
        line = (member.get("problem") or "").strip()
    elif (member.get("state") == "not_logged" and not member.get("is_manager")
            and member.get("note")):
        line = member["note"]
    line_html = f'<p class="line">{esc(line)}</p>' if line else ""

    if linked:
        action = '<span class="doc">Open One Stop Doc &rarr;</span>'
    elif member.get("is_manager") or member.get("state") == "no_row":
        # A manager was never asked to keep a worklog, so the absence of a
        # link is not a gap on their card — just nothing to link to.
        action = ""
    elif status == "No doc link in the registry":
        action = ""          # the status line above already says exactly this
    else:
        action = '<span class="doc warn">No doc link in the registry</span>' 

    # The whole card opens that person's doc — clicking a name and clicking
    # the card should not be two different things.
    tag = (f'<a class="card linked" href="{esc(url)}" target="_blank" '
           f'rel="noopener" title="Open {esc(name)}&rsquo;s One Stop Doc">'
           if linked else '<article class="card">')
    end = "</a>" if linked else "</article>"

    return f"""{tag}
  <div class="who">
    <span class="mono" style="color:{colour};background:{background}">
      {esc(member.get('initials') or '?')}</span>
    <div>
      <h3>{esc(name)}{badge}</h3>
      <p class="status" style="color:{colour}">{status}</p>
    </div>
  </div>
  {f'<div class="chips">{chips}</div>' if chips else ''}
  {line_html}
  {action}
{end}"""


def _team_block(row) -> str:
    """A team on the board. The name is the way in."""
    colour, background, border = _tone(row)
    anchor = _slug(row["team"])
    people = len(row.get("members") or [])

    needs = row.get("needs_list") or ([row["needs"]] if row.get("needs") else [])
    items = "".join(f'<li>{esc(n)}</li>' for n in needs)
    manager = (esc(row["manager"]) if row.get("manager")
               else f'<span style="color:{RED}">no manager set</span>')

    return f"""<a class="team" href="#{anchor}"
   style="background:{background};border-color:{border}">
  <div class="team-top">
    <div>
      <h2>{esc(row['team'])}<span class="go">&rsaquo;</span></h2>
      <p class="meta">MANAGER <b>{manager}</b></p>
    </div>
    <div class="count" style="color:{colour}">
      {row['logged']}<small>/{row['total']}</small>
      <span>logged</span>
    </div>
  </div>
  {_bar(row['logged'], row['total'], colour)}
  {f'<ul class="needs">{items}</ul>' if items else ''}
  <p class="enter">See {people} {"person" if people == 1 else "people"} &rarr;</p>
</a>"""


def _team_page(row, day: date, company: str,
               full_day=FULL_DAY_HOURS) -> str:
    """One team's people, with the same panel the managers get."""
    anchor = _slug(row["team"])
    colour, _, _ = _tone(row)
    people = _people_data(row.get("members") or [], full_day)

    attention = sum(1 for p in people if p["kind"] in
                    ("missing", "broken", "flagged"))
    clear = sum(1 for p in people if p["kind"] == "clean")

    return f"""<section class="page" id="page-{anchor}" data-team="{anchor}"
   data-title="{esc(row['team'])} — worklog {esc(day.isoformat())}">
  <a class="back" href="#board">&larr; Back to the board</a>
  <header class="page-head">
    <h1>{esc(row['team'])}</h1>
    <p class="meta">{esc(row.get('manager') or 'No manager set')} &middot;
       {row['logged']} of {row['total']} logged on
       {esc(day.strftime('%A %d %B %Y'))}</p>
    {_bar(row['logged'], row['total'], colour)}
  </header>

  <div class="cols">
    <aside class="panel">
      <input class="q" type="search" placeholder="Search people or work"
             autocomplete="off">
      <button class="tab on" data-filter="attention">Needs a look
        <b>{attention}</b></button>
      <button class="tab" data-filter="all">Everyone
        <b>{len(people)}</b></button>
      <button class="tab" data-filter="clear">All clear
        <b>{clear}</b></button>
      <div class="ord">Sort the list by</div>
      <select class="order">
        <option value="attention">Status &mdash; worst first</option>
        <option value="hours">Hours &mdash; fewest first</option>
        <option value="name">Name &mdash; A to Z</option>
      </select>
      <div class="shown"></div>
    </aside>
    <main>
      <div class="grid list"></div>
      <div class="none" hidden>Nobody matches that.</div>
    </main>
  </div>

  <a class="back bottom" href="#board">&larr; Back to the board</a>
</section>"""


def board_page(team_rows, day: date, totals, company: str,
               insight=None, full_day=FULL_DAY_HOURS) -> str:
    """The whole board as one file: a page for the board, one per team."""
    attention = [r for r in team_rows if r["critical"]]
    fine = [r for r in team_rows if not r["critical"]]

    def section(title, note, rows):
        if not rows:
            return ""
        sub = f'<span>{esc(note)}</span>' if note else ""
        return (f'<h2 class="sec">{esc(title)}{sub}</h2>'
                + "".join(_team_block(r) for r in rows))

    board = (section("Needs you", "teams with someone missing or flagged",
                     attention)
             + section("All clear" if attention else "Teams", "", fine))
    if not team_rows:
        board = '<p class="empty">Nobody in the registry today.</p>'

    done = totals["logged"] == totals["total"]
    pages = "".join(_team_page(r, day, company, full_day)
                    for r in team_rows)

    # The people go in as JSON, with the two characters that could close the
    # script tag early escaped. Nothing here is ever treated as HTML.
    # full_day has to be passed HERE as well as to _team_page. The cards are
    # built in the browser from this payload; _team_page's copy only feeds
    # the tab counts beside them. Left off, every card was measured against
    # the default rather than the company's own full day, and the two agreed
    # only because the default happens to be eight.
    # "index" is what the board's own search looks through: every person in
    # the company with the team they belong to, so HR can type a name
    # without first knowing whose team they are on, and a team name without
    # scrolling for it. The per-team lists above stay exactly as they were —
    # this is an extra view of the same people, not a second copy of them.
    index = []
    for row in team_rows:
        slug = _slug(row["team"])
        for one in _people_data(row.get("members") or [], full_day):
            index.append({
                "name": one["name"], "initials": one["initials"],
                "kind": one["kind"], "status": one["status"],
                "hours": one["hours"], "line": one.get("line", ""),
                "doc": one.get("doc", ""),
                "team": row["team"], "slug": slug,
                "manager": row.get("manager") or "",
                "haystack": " ".join([
                    one["name"], row["team"], row.get("manager") or "",
                    one["status"], one.get("line", "")]).lower(),
            })
    teams_index = [{"team": r["team"], "slug": _slug(r["team"]),
                    "manager": r.get("manager") or "",
                    "logged": r["logged"], "total": r["total"],
                    "haystack": f"{r['team']} {r.get('manager') or ''}".lower()}
                   for r in team_rows]
    payload = json.dumps({"teams": {_slug(r["team"]):
                                    _people_data(r.get("members") or [],
                                                 full_day)
                                    for r in team_rows},
                          "index": index, "teamIndex": teams_index},
                         ensure_ascii=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")
    title = f"Worklog board — {day.strftime('%d %B %Y')}"

    # The graphs are not drawn here. They are drawn in the browser, on
    # demand, from this payload — which is also why they cost nothing on the
    # mornings nobody opens them.
    insight_json = json.dumps(insight or {"days": [], "people": []},
                              ensure_ascii=False)
    insight_json = (insight_json.replace("<", "\\u003c")
                    .replace(">", "\\u003e"))
    frame = insights.FRAME if insight else ""
    tools = insights.html("the company", graphs=bool(insight))
    palette = insights.root_block(LIGHT, DARK)

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<style>
{palette}
  *{{box-sizing:border-box}}
  body{{margin:0;background:{PAGE};font-family:{FONT};color:{INK};
       -webkit-font-smoothing:antialiased}}
  .wrap{{max-width:1000px;margin:0 auto;padding:26px 16px 40px}}
  .mast{{background:{CARD};border:1px solid {LINE};border-radius:12px;
         padding:20px 24px;margin-bottom:20px}}
  .mast .eyebrow{{font-size:10px;font-weight:700;letter-spacing:.14em;
         text-transform:uppercase;color:{FAINT}}}
  .mast h1{{margin:6px 0 2px;font-size:22px;letter-spacing:-.3px}}
  .mast p{{margin:0;font-size:13px;color:{MUTED}}}
  .stats{{display:flex;gap:26px;margin-top:16px}}
  .stats b{{display:block;font-size:22px;line-height:26px}}
  .stats span{{font-size:11px;letter-spacing:.05em;text-transform:uppercase;
         color:{FAINT}}}
  .page{{display:none}} .page.on{{display:block}}
  .sec{{margin:24px 0 8px;font-size:11px;font-weight:700;letter-spacing:.09em;
        text-transform:uppercase;color:{FAINT}}}
  .sec span{{font-weight:400;letter-spacing:0;text-transform:none;
        font-size:12px;margin-left:8px}}
  .team{{display:block;text-decoration:none;color:inherit;border:1px solid;
        border-radius:11px;padding:16px 18px;margin-bottom:12px;
        transition:transform .12s ease,box-shadow .12s ease}}
  .team:hover{{transform:translateY(-2px);
        box-shadow:0 6px 18px rgba(22,35,43,.09)}}
  .team-top{{display:flex;justify-content:space-between;align-items:flex-start;
        gap:14px}}
  .team h2{{margin:0;font-size:17px;letter-spacing:-.2px}}
  .team .go{{color:{FAINT};font-size:20px;padding-left:7px;vertical-align:-1px}}
  .team:hover .go{{color:{LINK}}}
  .meta{{margin:5px 0 0;font-size:11px;letter-spacing:.05em;color:{FAINT}}}
  .meta b{{font-weight:600;font-size:12.5px;letter-spacing:0;color:{MUTED}}}
  .count{{text-align:right;font-size:21px;font-weight:700;line-height:22px;
        white-space:nowrap}}
  .count small{{font-size:13px;color:{FAINT};font-weight:600}}
  .count span{{display:block;font-size:9px;font-weight:600;letter-spacing:.1em;
        text-transform:uppercase;color:{FAINT};padding-top:4px}}
  .bar{{height:6px;border-radius:4px;background:{LINE};overflow:hidden;
        margin:12px 0 0}}
  .bar span{{display:block;height:6px;border-radius:4px}}
  .needs{{margin:12px 0 0;padding:11px 0 0 18px;border-top:1px solid {LINE};
        font-size:13px;line-height:20px;color:{MUTED}}}
  .enter{{margin:12px 0 0;font-size:12px;font-weight:700;color:{LINK}}}
  .back{{display:inline-block;font-size:12.5px;font-weight:600;color:{LINK};
        text-decoration:none;margin-bottom:14px}}
  .back:hover{{text-decoration:underline}}
  .back.bottom{{margin:18px 0 0}}
  .page-head{{background:{CARD};border:1px solid {LINE};border-radius:12px;
        padding:18px 22px;margin-bottom:16px}}
  .page-head h1{{margin:0;font-size:21px;letter-spacing:-.3px}}
  /* align-items:start so a card is only as tall as its own contents —
     stretched cards leave a manager with no tasks looking like a hole. */
  .cols{{display:grid;grid-template-columns:280px 1fr;gap:18px;
         align-items:start}}
  .panel{{background:{CARD};border:1px solid {LINE};border-radius:14px;
          padding:15px}}
  .q{{width:100%;font:14px/1.4 inherit;color:{INK};padding:10px 12px;
      border:1px solid {LINE};border-radius:10px;background:{TRACK}}}
  .q:focus{{outline:2px solid {LINK};outline-offset:1px}}
  /* The board's own search, across every team at once. */
  .find{{margin:0 0 14px}}
  .findq{{width:100%;font:15px/1.4 inherit;color:{INK};padding:13px 15px;
          border:1px solid {LINE};border-radius:12px;background:{CARD};
          box-sizing:border-box}}
  .findq:focus{{outline:2px solid {LINK};outline-offset:1px}}
  .findnote{{margin-top:7px;font-size:12.5px;color:{FAINT}}}
  .findout{{margin:0 0 20px}}
  .findhead{{margin:16px 0 9px;font-size:12px;font-weight:700;
             letter-spacing:.07em;text-transform:uppercase;color:{FAINT}}}
  .hit{{display:flex;align-items:center;gap:12px;width:100%;text-align:left;
        background:{CARD};border:1px solid {LINE};border-radius:12px;
        padding:12px 14px;margin-bottom:8px;cursor:pointer;
        font:inherit;color:{INK}}}
  .hit:hover{{border-color:{LINK}}}
  .hit .who{{font-weight:700;font-size:14.5px}}
  .hit .sub{{font-size:12.5px;color:{MUTED};margin-top:2px}}
  .hit .right{{margin-left:auto;text-align:right;font-size:12.5px;
               color:{MUTED};white-space:nowrap}}
  .tab{{display:flex;justify-content:space-between;width:100%;margin-top:8px;
        font:600 14px/1.2 inherit;color:{INK};background:{TRACK};
        border:1px solid transparent;border-radius:10px;padding:11px 13px;
        cursor:pointer;text-align:left}}
  .tab:hover{{border-color:{LINE}}}
  .tab.on{{background:{PILL};color:{PILL_INK}}}
  .tab b{{font-weight:700;color:{FAINT}}}
  .tab.on b{{color:var(--pill-accent)}}
  .ord{{margin-top:15px;font-size:10px;font-weight:700;letter-spacing:.11em;
        text-transform:uppercase;color:{FAINT}}}
  .panel select{{width:100%;margin-top:6px;font:14px/1.2 inherit;color:{INK};
        padding:10px 12px;border:1px solid {LINE};border-radius:10px;
        background:{TRACK}}}
  .shown{{margin-top:11px;font-size:11.5px;color:{FAINT}}}
  .none{{background:{CARD};border:1px dashed {LINE};border-radius:14px;
         padding:26px;text-align:center;font-size:14px;color:{MUTED}}}
  .grid{{display:grid;gap:12px;align-items:start;
        grid-template-columns:repeat(auto-fill,minmax(250px,1fr))}}
  .card{{min-width:0;overflow-wrap:anywhere;background:{CARD};border:1px solid {LINE};border-radius:11px;
        padding:15px 16px 16px;display:flex;flex-direction:column;
        color:inherit;text-decoration:none}}
  /* The card's state does the colouring now that the cards are built in
     the browser — one rule per state rather than inline styles per card. */
  .card{{border-left:4px solid {GREEN}}}
  .card.missing{{background:{RED_BG};border-color:{RED_LINE};
                 border-left-color:{RED}}}
  .card.flagged{{background:{AMBER_BG};border-color:{AMBER_LINE};
                 border-left-color:{AMBER}}}
  .card.broken{{background:{TRACK};border-left-color:{MUTED}}}
  /* The manager's card, in its own colour. Not a verdict on a day like the
     other four — just "this is the person who runs this team". */
  .card.manager{{background:{MGR_BG};border-color:{MGR_LINE};
                 border-left-color:{MGR}}}
  /* Leave is grey: a day nobody expected, not a warning and not a win. */
  .card.off{{background:{TRACK};border-left-color:{FAINT}}}
  .off .mono{{color:{MUTED};background:{LINE}}}
  .off .status{{color:{MUTED}}}
  .mono{{color:{GREEN};background:{GREEN_BG}}}
  .missing .mono{{color:{RED};background:{RED_LINE}}}
  .flagged .mono{{color:{AMBER};background:{AMBER_LINE}}}
  .broken .mono{{color:{MUTED};background:{LINE}}}
  .manager .mono{{color:{MGR};background:{MGR_LINE}}}
  .status{{color:{GREEN}}}
  .missing .status{{color:{RED}}} .flagged .status{{color:{AMBER}}}
  .broken .status{{color:{MUTED}}}
  .manager .status{{color:{MGR}}}
  /* A day under a full one, in red — the FIGURE only. Written as
     `span.short` so it outranks every `.state .status` rule above on
     specificity rather than on source order. */
  .status span.short{{color:{RED};font-weight:700}}
  /* The badge takes the same colour, so the card reads as one thing. */
  .manager .badge{{background:{MGR}}}
  .manager .doc{{color:{MGR}}}
  .chip{{color:{AMBER};background:{AMBER_BG};border-color:{AMBER_LINE}}}
  .missing .chip{{color:{RED};background:{RED_BG};border-color:{RED_LINE}}}
  .card.linked{{cursor:pointer;transition:transform .12s ease,
                box-shadow .12s ease}}
  .card.linked:hover{{transform:translateY(-2px);
                      box-shadow:0 6px 18px rgba(22,35,43,.09)}}
  .card.linked:focus-visible{{outline:2px solid {LINK};outline-offset:2px}}
  .who{{display:flex;gap:11px;align-items:flex-start}}
  .mono{{flex:0 0 38px;height:38px;border-radius:9px;display:flex;
        align-items:center;justify-content:center;font-size:13px;
        font-weight:700;letter-spacing:.02em}}
  .card h3{{margin:1px 0 0;font-size:15px;letter-spacing:-.1px}}
  .badge{{display:inline-block;margin-left:7px;font-size:9px;font-weight:700;
        letter-spacing:.1em;text-transform:uppercase;color:{PILL_INK};
        background:{PILL};border-radius:3px;padding:2px 6px;vertical-align:2px}}
  .status{{margin:4px 0 0;font-size:12px;font-weight:600}}
  .chips{{margin-top:10px}}
  .chip{{display:inline-block;font-size:11px;line-height:16px;padding:2px 9px;
        border:1px solid;border-radius:10px;margin:0 5px 4px 0}}
  /* Worklog text is written by people and routinely contains a bare
     Zendesk URL. With nowhere to break, one of those runs straight
     out through the side of the card. */
  .line{{margin:10px 0 0;font-size:13px;line-height:19px;color:{MUTED};
        overflow-wrap:anywhere;word-break:break-word}}
  .doc{{margin-top:auto;padding-top:12px;font-size:12.5px;font-weight:700;
        color:{LINK};text-decoration:none}}
  .doc:hover{{text-decoration:underline}}
  .doc.muted{{color:{FAINT};font-weight:400}}
  .doc.warn{{color:{RED};font-weight:400}}
  .empty{{font-size:14px;color:{MUTED}}}
  footer{{margin-top:26px;font-size:11.5px;line-height:18px;color:{FAINT};
        text-align:center}}
  @media (max-width:820px){{ .cols{{grid-template-columns:1fr}} }}
  @media (max-width:520px){{ .grid{{grid-template-columns:1fr}} }}
  .mast-top{{display:flex;justify-content:space-between;
             align-items:flex-start;gap:16px}}
{insights.CSS}
</style></head>
<body>
<div class="wrap">

  <header class="mast">
    <div class="mast-top">
      <div>
        <div class="eyebrow">{esc(company)}</div>
        <h1>Worklog board</h1>
        <p>{esc(day.strftime('%A %d %B %Y'))}</p>
      </div>
      {tools}
    </div>
    <div class="stats">
      <div><b style="color:{GREEN if done else AMBER}">{totals['logged']}/{totals['total']}</b>
           <span>logged</span></div>
      <div><b style="color:{RED if attention else GREEN}">{len(attention)}</b>
           <span>teams need you</span></div>
      <div><b>{totals['teams']}</b><span>teams</span></div>
    </div>
  </header>

  <section class="page" id="page-board" data-title="{esc(title)}">
    <div class="find">
      <input class="findq" type="search" autocomplete="off"
             placeholder="Search anyone or any team — name, team or manager">
      <div class="findnote"></div>
    </div>
    <div class="findout" hidden></div>
    <div class="boardwrap">
      {frame}
      {board}
    </div>
  </section>
  {pages}

  <footer>
    Click a team to see its people and open their One Stop Docs.<br>
    {esc(company)} &middot; built from the worklog docs on
    {esc(day.strftime('%d %B %Y'))} &middot; this file works offline and is
    only as private as the inbox it came in.
  </footer>
</div>
<script type="application/json" id="data">{payload}</script>
<script type="application/json" id="insight">{insight_json}</script>
<script>{_SCRIPT}</script>
<script>{insights.SCRIPT}</script>
</body></html>"""